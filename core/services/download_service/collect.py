# -*- coding: utf-8 -*-
"""采集循环与作品批次下载。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from core.cancel import CancelledError
from core.domain import DownloadJob, MediaItem
from core.downloader import BatchOutcome
from core.errors import NoneDataError
from core.naming import truncate_desc

from ._constants import MAX_EMPTY_ROUNDS


class CollectMixin:
    def _collect_loop(self, listen_path: str) -> None:
        """滚动采集 → 解析 → 并发下载，直到没有更多数据或被停止。"""
        empty_rounds = 0
        while True:
            # 「在采集」每一轮都要重新声明，不能只在整个循环开头发一次：
            # 下面 `_download_items` 会把状态改成 `downloading`，一批下完之后要
            # 回到采集，状态得跟着翻回来，否则第一次下载之后的全部时间都会停在
            # `downloading`。这两个状态是界面顶栏那条流水线的输入（"内核 → 浏览器"
            # 那一段 vs "浏览器 → 落盘"那一段）。
            self.ctx.state("collecting", "滚动采集中")
            if self.token.is_cancelled():
                self.ctx.log("收到停止信号，结束采集", "warn")
                return

            responses = self.browser.take_responses(listen_path)
            if not responses:
                empty_rounds += 1
                if empty_rounds >= MAX_EMPTY_ROUNDS:
                    raise NoneDataError(f"连续 {empty_rounds} 次未获取到数据")
                self.ctx.log(f"未获取到数据，滚动页面重试（{empty_rounds}/{MAX_EMPTY_ROUNDS}）")
                self.browser.scroll(int(self.settings.get("scroll_wait", 5) or 5))
                continue

            empty_rounds = 0
            self.ctx.log(f"获取到 {len(responses)} 组数据，解析中", "info")
            stop = False
            for payload in responses:
                aweme_list = payload.get("aweme_list") or []
                if not aweme_list:
                    continue
                outcome = self._download_items(payload.get("aweme_list") or [])
                if self.settings.get("frontpage_only"):
                    self.ctx.log("已配置只下载主页首屏作品，停止", "info")
                    stop = True
                    break
                if self.settings.get("quick_download") and outcome.any_skipped:
                    self.ctx.log("已下载完最近更新的作品，停止", "info")
                    stop = True
                    break
                if not payload.get("has_more"):
                    self.ctx.log("没有更多作品了", "info")
                    stop = True
                    break
            if stop:
                return

    def _download_from_api(self, mix_id: str, directory: str) -> None:
        """合集列表接口分页下载。"""
        cursor = 0
        while True:
            if self.token.is_cancelled():
                self.ctx.log("收到停止信号，结束合集下载", "warn")
                return
            url = (
                "https://www.douyin.com/web/api/mix/item/list/"
                f"?reflow_source=reflow_page&mix_id={mix_id}&count=10&cursor={cursor}"
            )
            try:
                payload = self.fetcher.fetch_json(url, token=self.token)
            except CancelledError:
                # 用户在退避等待里点了停止：这不是接口失败，别再报一条"请求失败"
                self.ctx.log("收到停止信号，结束合集下载", "warn")
                return
            except Exception as exc:  # noqa: BLE001
                self.ctx.log(f"合集接口请求失败：{exc}", "error")
                return
            aweme_list = payload.get("aweme_list") or []
            outcome = self._download_items(aweme_list, directory)
            if self.settings.get("quick_download") and outcome.any_skipped:
                self.ctx.log("已下载完最近更新的作品，停止", "info")
                return
            if payload.get("has_more"):
                cursor = payload.get("cursor") or cursor
            else:
                return

    # ---------- 作品解析与下载 ----------

    def _download_items(self, aweme_list: Sequence[Dict[str, Any]],
                        directory: Optional[str] = None) -> BatchOutcome:
        """把一批作品转成下载任务并并发下载。"""
        items: List[MediaItem] = []
        for aweme in aweme_list:
            try:
                item = MediaItem.from_aweme(
                    aweme, bool(self.settings.get("force_best_quality")),
                    prefer_h264=bool(self.settings.get("prefer_h264", 1)),
                )
            except Exception as exc:  # noqa: BLE001
                self.ctx.log(f"作品解析失败，跳过：{exc}", "warn")
                continue
            if not item.aweme_id:
                continue
            self._media_counts["video" if item.is_video else "image"] += 1
            items.append(item)

        # 按作品去重：下载记录里成功下过的不再重复下。
        # 这是「改了文件名模板 / 改了保存目录之后不重复下载」的关键——
        # 靠 os.path.exists 判断会随着改名失效，靠记录不会（见设计文档 5.3）。
        done: set = set()
        if self.settings.get("skip_existing"):
            done = self._recorded_aweme_ids([i.aweme_id for i in items])

        jobs: List[DownloadJob] = []
        skipped_publish: List[tuple] = []
        for item in items:
            if item.aweme_id in done:
                self._skipped_aweme_count += 1
                if item.create_time:
                    # 这一条不再下载，但页面刚把它的发布时间读出来了：老记录是在
                    # 没有这一列的年代写的，就靠这一步补齐。
                    skipped_publish.append(
                        (item.aweme_id, self._published_text(item.create_time))
                    )
                label = truncate_desc(item.desc, 18) or item.aweme_id
                self.ctx.log(f"《{label}》已在下载记录中，跳过", "info")
                continue
            jobs.extend(self._build_jobs(item, directory))

        self._backfill_published(skipped_publish)

        if not jobs:
            if self._skipped_aweme_count:
                self.ctx.log(f"本批 {len(items)} 个作品都已有下载记录，跳过", "info")
            else:
                self.ctx.log(f"本批 {len(aweme_list)} 个作品没有可下载的内容", "warn")
            return BatchOutcome(record_skipped=self._skipped_aweme_count)

        self.ctx.log(f"本批 {len(aweme_list)} 个作品 → {len(jobs)} 个下载任务", "info")
        if self.pool:
            # 真开始写盘了。这条状态是 2026-10-07 补的：状态表（`core/ports.py`）
            # 与终端文案（`adapters/terminal_context.py`）里一直有 `downloading`，
            # 但**没有任何一处真的发过它** —— 只有测试桩在发（`suites/server/harness.py`），
            # 于是界面顶栏那条流水线的"浏览器 → 落盘"一段从来没有亮过
            # （用户报的"流水线落盘没有显示"）。桩比被测代码乐观，正是 N37。
            self.ctx.state("downloading", "下载中")
            results = self.pool.run(jobs, message="本批下载")
        else:
            results = []
        self._collect_downloaded(results)
        outcome = BatchOutcome(results=results)
        outcome.record_skipped = self._skipped_aweme_count
        return outcome

    def _collect_downloaded(self, results: Sequence[Any]) -> None:
        """记录本次结果：新下载成功的作品 ID（供统计）与每个文件的下载记录。

        逐条结果先摊成字段、再**整批落库**：一批几十个文件过去就是几十次
        COMMIT（见 `_write_records`）。单个作品解析不出类型只影响它自己，
        记一条 warn 继续。
        """
        rows: List[Dict[str, Any]] = []
        for result in results:
            job = getattr(result, "job", None)
            if job is None:      # 兼容只返回 dict 的极简下载器
                continue
            try:
                if result.ok and not result.skipped and job.aweme_id:
                    self._downloaded_ids.add(job.aweme_id)
            except AttributeError:  # pragma: no cover - 防御性
                pass
            try:
                row = self._record_row(job, result)
            except Exception as exc:  # noqa: BLE001 - 记不下来不影响下载结果
                self.ctx.log(f"写下载记录失败：{exc}", "warn")
                continue
            if row is not None:
                rows.append(row)
        self._write_records(rows)
