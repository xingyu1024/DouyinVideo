# -*- coding: utf-8 -*-
"""采集循环与作品批次下载。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from core.cancel import CancelledError
from core.domain import DownloadJob, MediaItem
from core.downloader import BatchOutcome
from core.errors import NoneDataError
from core.naming import truncate_desc

from ._constants import (
    CAPTCHA_POLL,
    CAPTCHA_WAIT,
    MAX_COLLECTION_PAGES,
    MAX_EMPTY_ROUNDS,
)
from .pacing import monotonic, sleep


class CollectMixin:
    def _wait_for_captcha(self) -> bool:
        """一轮取不到数据时先看是不是被人机验证挡住了；是就等人处理。

        返回 True 表示"这一轮时间花在验证上"（不算空转，调用方直接回到循环顶），
        False 表示没检测到验证、或等到超时/被取消。

        `ctx.state("waiting_captcha", …)` 是这件事在界面上的**唯一出口**：
        stores/task.js 认这个状态，会把内嵌浏览器面板推出来（`openBrowser("captcha")`），
        所以这里只管报状态，不自己碰窗口。状态在**首次探测命中的那一刻**就发，
        不是等验证解完才发 —— 弹浏览器的意义就是让用户伸手去解那道墙，
        解完再弹等于把面板推给一堵已经拆了的墙。验证解完（探测回 False）继续采集，
        状态由循环顶部翻回 `collecting`，那枚"等待验证"的黄点自己就灭了。
        """
        if not self.browser.detect_captcha():
            return False
        self.ctx.state("waiting_captcha", "浏览器里出现了人机验证，请手动完成")
        deadline = monotonic() + CAPTCHA_WAIT
        while monotonic() < deadline:
            if self.token.is_cancelled():
                self.ctx.log("收到停止信号，不再等待验证", "warn")
                return True
            sleep(CAPTCHA_POLL)
            if not self.browser.detect_captcha():
                self.ctx.log("验证已通过，继续采集", "success")
                return True
        self.ctx.log(f"等待验证超时（{int(CAPTCHA_WAIT)} 秒）仍未通过，按无数据继续", "error")
        return False

    def _handle_page_captcha(self) -> bool:
        """页面刚打开就被验证挡住：报状态、等人解。返回 True 值得重开一次页面重试。

        与 `_wait_for_captcha` 的差别只在语义：那边"验证挡住的一轮不算空转"，
        解完回循环顶接着滚；这边没有循环可回——初始加载解析失败要么重开页面
        重试一次，要么落 error，所以把"挡没挡住"原样交回调用方决定。

        调用时机只在**解析失败之后**：探测本身是一次 evaluate，很轻，但只有
        真失败时才值得为它花，正常路径一个探测都不多做。
        """
        if not self.browser.detect_captcha():
            return False
        self.ctx.log("页面被人机验证挡住，已弹出内嵌浏览器，请手动完成验证", "warn")
        self.ctx.state("waiting_captcha", "浏览器里出现了人机验证，请手动完成")
        deadline = monotonic() + CAPTCHA_WAIT
        while monotonic() < deadline:
            if self.token.is_cancelled():
                self.ctx.log("收到停止信号，不再等待验证", "warn")
                return False
            sleep(CAPTCHA_POLL)
            if not self.browser.detect_captcha():
                self.ctx.log("验证已通过，重新打开页面", "success")
                return True
        self.ctx.log(f"等待验证超时（{int(CAPTCHA_WAIT)} 秒）仍未通过", "error")
        return False

    def _log_page_context(self) -> None:
        """解析失败时把浏览器实际停在哪一页落进日志。

        `detect_captcha` 的三条签名至今没有真实样本验证过；下次再被挡，
        这句"页面实际停在 …"就是分辨"风控跳转"与"解析真坏了"的第一手证据。
        取 URL 失败不配有二次失败，整段吞掉。
        """
        try:
            page = self.browser.current_url() or ""
        except Exception:  # noqa: BLE001
            page = ""
        if page:
            self.ctx.log(f"页面实际停在：{page}", "warn")

    def _quick_stop_ok(self) -> bool:
        """quick_download 的「碰到已存在就停」这一趟生不生效。

        续跑时**整趟不生效**（C6）：续跑的第一批大概率全是已下载作品，
        照旧早停等于当场收工，跳过一个文件都不下。`_resumed_from` 非空
        即续跑（由 `_begin_task_run` 从 `resume_of` 定型）。原生任务照旧
        早停——追更场景的本意不变，设置页也不为此加注（R7）。
        """
        return bool(self.settings.get("quick_download")) and not self._resumed_from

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
                # 一轮空转有两种可能：页面还在加载（等一等就有），和**页面上压着一次
                # 人机验证**（等多久都没，只有人伸手过去才能解）。后者必须当场说出来：
                # 状态一翻成 waiting_captcha，界面就会把内嵌浏览器推到人面前，
                # 否则用户只看到"采集卡在 0 条"，根本不知道要去看什么。
                if self._wait_for_captcha():
                    continue
                empty_rounds += 1
                if empty_rounds >= MAX_EMPTY_ROUNDS:
                    raise NoneDataError(
                        f"连续 {empty_rounds} 次未获取到数据"
                        "（可能被风控或人机验证挡住了，看一眼内嵌浏览器里的页面）")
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
                if self._quick_stop_ok() and outcome.any_skipped:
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
        cursor: Any = 0
        pages = 0
        while True:
            if self.token.is_cancelled():
                self.ctx.log("收到停止信号，结束合集下载", "warn")
                return
            url = (
                "https://www.douyin.com/web/api/mix/item/list/"
                f"?reflow_source=reflow_page&mix_id={mix_id}&count=10&cursor={cursor}"
            )
            try:
                payload = self.fetcher.fetch_json(
                    url, headers=self._api_headers(url), token=self.token)
            except CancelledError:
                # 用户在退避等待里点了停止：这不是接口失败，别再报一条"请求失败"
                self.ctx.log("收到停止信号，结束合集下载", "warn")
                return
            except Exception as exc:  # noqa: BLE001
                self.ctx.log(f"合集接口请求失败：{exc}", "error")
                return
            aweme_list = payload.get("aweme_list") or []
            outcome = self._download_items(aweme_list, directory)
            if self._quick_stop_ok() and outcome.any_skipped:
                self.ctx.log("已下载完最近更新的作品，停止", "info")
                return
            if not payload.get("has_more"):
                return
            pages += 1
            if pages >= MAX_COLLECTION_PAGES:
                self.ctx.log(f"合集翻页已到上限（{MAX_COLLECTION_PAGES} 页），停止", "warn")
                return
            # 下一游标必须真的换一个值。`payload.get("cursor") or cursor` 那种写法
            # 在接口回 has_more=true 却不给新游标（或给了同一个）时是原地踏步：
            # 任务不报错、不结束，一遍遍重下同一批作品，直到用户手动停止。
            nxt = payload.get("cursor")
            if nxt is None or nxt == "" or str(nxt) == str(cursor):
                self.ctx.log("合集接口说还有下一页，却没推进翻页游标，停止", "error")
                return
            cursor = nxt

    # ---------- 作品解析与下载 ----------

    def _download_items(self, aweme_list: Sequence[Dict[str, Any]],
                        directory: Optional[str] = None) -> BatchOutcome:
        """把一批作品转成下载任务并并发下载。"""
        items: List[MediaItem] = []
        for aweme in aweme_list:
            try:
                item = MediaItem.from_aweme(
                    aweme, bool(self.settings.get("force_best_quality")),
                )
            except Exception as exc:  # noqa: BLE001
                self.ctx.log(
                    f"作品解析失败，跳过（aweme_id={aweme.get('aweme_id', '?')}）：{exc}",
                    "warn",
                )
                continue
            if not item.aweme_id:
                continue
            self._media_counts["video" if item.is_video else "image"] += 1
            items.append(item)

        # 按作品去重：下载记录里成功下过的不再重复下。
        # 这是「改了文件名模板 / 改了保存目录之后不重复下载」的关键——
        # 靠 os.path.exists 判断会随着改名失效，靠记录不会（见设计文档 5.3）。
        #
        # 开了「最佳画质」时，去重再加一道画质维度：同名作品这次解析到的分辨率
        # 比库里已下的更高，就放行重下并就地覆盖（低画质升 4K）。关着时 can_upgrade
        # 为假，绝不覆盖——否则会用默认档盖掉已经下好的高清，成了降级。
        done: set = set()
        best_h: dict = {}
        can_upgrade = bool(self.settings.get("force_best_quality"))
        if self.settings.get("skip_existing"):
            ids = [i.aweme_id for i in items]
            done = self._recorded_aweme_ids(ids)
            if can_upgrade:
                best_h = self._recorded_video_heights(ids)

        jobs: List[DownloadJob] = []
        skipped_publish: List[tuple] = []
        upgraded_count = 0
        for item in items:
            upgrade = False
            if item.aweme_id in done:
                # 视频且这次更高才升级；其余（含图集、含不更高的）保持跳过。
                if (can_upgrade and item.is_video and item.height
                        and item.height > best_h.get(item.aweme_id, 0)):
                    upgrade = True
                else:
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
            if upgrade:
                upgraded_count += 1
                label = truncate_desc(item.desc, 18) or item.aweme_id
                self.ctx.log(
                    f"《{label}》这次解析到更高画质"
                    f"（{best_h.get(item.aweme_id, 0)}→{item.height}），升级覆盖",
                    "info",
                )
            jobs.extend(self._build_jobs(item, directory, overwrite=upgrade))

        if upgraded_count:
            self.ctx.log(f"本批 {upgraded_count} 个作品画质升级重下", "info")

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
