# -*- coding: utf-8 -*-
"""任务历史与收尾汇总。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from core.naming import format_size


class TaskHistoryMixin:
    def _reset_run_stats(self) -> None:
        self._media_counts = {"video": 0, "image": 0}
        self._downloaded_ids = set()
        self._skipped_aweme_count = 0

    # ---------- 任务历史（task_run） ----------

    def _begin_task_run(self, mode: str, url: str, label: str) -> None:
        """开一条任务历史。写不进去也不影响下载，只是少一条记录。"""
        self._current_run_id = None
        # 续跑身份在这里一次性定型：本次 run 续自谁（None = 原生任务）。
        # 消费完立刻把入口注入的那枚复位 —— 与 app 层闭包的 finally 清除
        # 合成两道保险，防"把上一场的续跑身份带给下一场"（批量任务里每位
        # 主播各开一条 run，只有第一条会带上这个来源）。
        resumed_from = self.resume_of
        self.resume_of = None
        self._resumed_from = resumed_from
        # pool.stats 是跨任务累计的（重建下载池时还会 merge），
        # 所以这里先拍一张基线，收尾时用差值算出「本次」的量。
        self._stats_baseline = self.stats.as_dict()
        # 在途推送那一路用同一时刻的基线，界面「本次统计」才跟库里的数一个口径
        if self.pool:
            self.pool.mark_baseline()
        # 这一场的落库身份从"清零"开始记：桩 / 无库 / 写失败时 last_run 是
        # 空字典，TaskRunner 的 end 事件因此一个增量字段都不加（老消费者
        # 行为不变）。拿到行 id 后再写成 {"id", "status": "running"}。
        self.last_run = {}
        db = self.db
        if db is None or not hasattr(db, "start_task_run"):
            return       # 极简替身（测试桩）没有这套接口，静默跳过
        try:
            self._current_run_id = db.start_task_run(
                mode, target_url=url or "", target_label=label or "",
                trigger=self.trigger, resumed_from=resumed_from,
            )
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"写入任务历史失败：{exc}", "warn")
        if self._current_run_id is not None:
            self.last_run = {"id": self._current_run_id, "status": "running"}

    def _run_stats_delta(self) -> Dict[str, int]:
        """本次这一段的量。`pool.stats` 是跨任务累计的，只能跟基线做差。"""
        now = self.stats.as_dict()
        base = self._stats_baseline or {}
        return {key: max(0, value - int(base.get(key, 0) or 0))
                for key, value in now.items()}

    def _accumulate_run_stats(self, run: Dict[str, int]) -> None:
        """把刚跑完这段的量并进整批汇总，供收尾打印。

        批量任务里每位主播各算一段，所以是累加而不是覆盖——否则整批的汇总
        只剩最后一位的量。
        """
        previous = self._task_summary
        self._task_summary = (
            dict(run) if previous is None
            else {key: value + previous.get(key, 0) for key, value in run.items()}
        )

    def _end_task_run(self, *, accumulate: bool = True,
                      status: Optional[str] = None) -> None:
        """收尾任务历史：状态与计数一次写回。

        `status` 显式给出（异常中止时用）就不再按计数猜；取消令牌优先级最高，
        中途按下停止的仍记 cancelled。

        同时维护 `last_run`（{"id", "status"}）：TaskRunner 的 end 事件经
        run_status 回调读它，把落库状态带给界面（断点续传的增量字段）。
        早退路径（没有开过行的桩 / 批量任务最后那次统一收尾）记空字典；
        写库失败也记空字典 —— 没写进去就没有可信的落库状态可带。
        """
        run_id = self._current_run_id
        if run_id is None:
            self.last_run = {}
            return
        self._current_run_id = None
        db = self.db
        if db is None or not hasattr(db, "finish_task_run"):
            self.last_run = {}
            return
        stats = self._run_stats_delta()
        # 作品级去重跳过不进 pool.stats（它只数文件），这里跟写库口径一起补上
        skipped_works = stats["skipped"] + self._skipped_aweme_count
        if accumulate:
            self._accumulate_run_stats({**stats, "skipped": skipped_works})
        if self.token is not None and self.token.is_cancelled():
            status = "cancelled"
        elif status is None:
            if stats["total"] and not stats["success"] and stats["failed"] == stats["total"]:
                status = "failed"    # 一个文件都没下来
            elif self.last_error and not stats["success"]:
                # 采集/解析阶段就出错了（此时可能连一个任务都没产生）
                status = "failed"
            else:
                # 有成功、或全部是"已存在跳过"，都算正常完成；部分失败不改变整体状态
                status = "completed"
        try:
            self.db.finish_task_run(
                run_id, status=status,
                total_count=stats["total"], success_count=stats["success"],
                failed_count=stats["failed"],
                skipped_count=skipped_works,
                total_bytes=stats["bytes"],
            )
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"写入任务历史失败：{exc}", "warn")
            self.last_run = {}
            return
        self.last_run = {"id": run_id, "status": status}

    def _abort_task_run(self, message: str) -> None:
        """异常路径的收尾：把当前 task_run 落成 failed，别让它永远停在 running。

        不调 `_commit_author_stats`：半途而废的采集里 video/image 计数不完整，
        而 `update_stats` 是覆盖语义 —— 回填只会把主页清单里已经采到的数字
        抹成 0。也不把这一段并进 `_task_summary`：它不是一次完整任务，不该
        混进后续（批量任务的）汇总。
        但已经成功落盘并写进 `download_record` 的作品仍只补记 `downloaded_count`，
        否则一次中途异常会把这一趟下载全漏掉，累计数永远偏低（_commit_downloaded_only）。

        调用方随后应原样把异常抛出去，让 TaskRunner 也把 ok=false 发到界面。
        """
        self._commit_downloaded_only()
        self.last_error = self.last_error or message
        self.last_author_record = None
        self._end_task_run(accumulate=False, status="failed")

    def _finish(self, summarize: bool, title: str = "") -> None:
        self._end_task_run()          # 先落任务历史（顺带把这段的量并进汇总）
        self.browser.home()
        self.ctx.state("finished", title)
        if summarize:
            # 打的是本次任务的量（_end_task_run 里累加的），不是下载池那份
            # 跨任务的累计值——否则同一个程序里跑第二次任务，汇总会把第一次的
            # 也算进来。库里存的也是这个口径，两边对得上。
            stats = self._task_summary or {
                key: 0 for key in ("total", "success", "failed", "skipped",
                                   "cancelled", "bytes")
            }
            self._task_summary = None
            self.ctx.log("=" * 53)
            if title:
                self.ctx.log(f"* {title} 完成")
            self.ctx.log(f"* 文件总数：{stats['total']}")
            self.ctx.log(f"* 成功下载：{stats['success']}")
            self.ctx.log(f"* 跳过已存在：{stats['skipped']}")
            self.ctx.log(f"* 失败：{stats['failed']}")
            if stats.get("cancelled"):
                # 取消不计进文件总数（见 DownloadPool._record），单独说一句，
                # 否则"停了以后什么都没下"看着像出了错
                self.ctx.log(f"* 已取消：{stats['cancelled']}")
            self.ctx.log(f"* 总流量：{format_size(stats['bytes'])}")
            self.ctx.log("=" * 53)
