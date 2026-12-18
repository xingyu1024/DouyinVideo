# -*- coding: utf-8 -*-
"""
下载服务：主页 / 喜欢 / 合集 / 收藏 / 单条 / 批量 / 主页批量，外加只建档不采集的「加入主页清单」。

与旧实现（demo.py）的行为对照：
- 监听的接口路径、目录结构、命名模板、快速下载与只下载主页的判断都保持不变；
- print 换成 TaskContext，串行下载换成线程池；
- 原来共用的 ini.error 计数（既表示无数据轮次又表示下载失败）拆成两个独立计数；
- 原来声明但未使用的 stopFlag 换成真正的取消令牌。
"""

from __future__ import annotations

import functools
from typing import Any, Dict, List, Optional

from core.cancel import CancellationToken, CancellationTokenPort
from core.domain import (
    DEFAULT_REFERER,
    AuthorInfo,
    TaskStats,
)
from core.downloader import DownloadPool, PoolConfig
from core.errors import NoneDataError
from core.naming import sanitize, truncate_desc
from core.ports import (
    BrowserPort,
    DownloadObserver,
    FetcherPort,
    NullObserver,
    TaskContext,
)
from core.services.author_service import MODE_DIRS as AUTHOR_MODE_DIRS
from core.services.author_service import AuthorRegistry
from core.url_parser import extract_sec_uid, parse_share_text

from ._constants import (LISTEN_PATHS, MODE_LABELS, SELF_URL, SETTLE_AFTER_GOTO,
                         SINGLE_DETAIL_WAIT, SSR_POLL_INTERVAL)
from .authors import AuthorTasksMixin
from .collect import CollectMixin
from .jobs import JobsMixin
from .pacing import monotonic, sleep
from .records import RecordMixin
from .task import TaskHistoryMixin


def _task_boundary(method):
    """公开任务入口：只在任务边界刷新一次配置快照，任务中改动不生效。"""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        first = getattr(self, "_task_depth", 0) == 0
        if first:
            self.apply_settings()
        self._task_depth = getattr(self, "_task_depth", 0) + 1
        try:
            return method(self, *args, **kwargs)
        finally:
            self._task_depth = max(0, getattr(self, "_task_depth", 1) - 1)
    return wrapper


class DownloadService(
    AuthorTasksMixin,
    TaskHistoryMixin,
    RecordMixin,
    CollectMixin,
    JobsMixin,
):
    """用例编排：把「采集 → 解析 → 生成下载任务 → 并发下载」串起来。"""

    def __init__(
        self,
        browser: BrowserPort,
        fetcher: FetcherPort,
        db: Any,
        context: TaskContext,
        token: Optional[CancellationTokenPort] = None,
        observer: Optional[DownloadObserver] = None,
        worker_override: Optional[int] = None,
    ) -> None:
        # 命令行 --threads 只影响本次运行，不写回数据库
        self.worker_override = worker_override
        self.browser = browser
        self.fetcher = fetcher
        self.db = db
        self.ctx = context
        self.token = token or CancellationToken()
        self.observer = observer or NullObserver()

        self.settings: Dict[str, Any] = {}
        self.name_rule: Dict[str, Any] = {}
        self.pool: Optional[DownloadPool] = None
        # 最近一次任务的失败原因（None 表示成功）。批量下载据此决定
        # 是清除清单里的错误标记还是保留，避免把刚记录的错误又清掉。
        self.last_error: Optional[str] = None
        # 最近一次任务对应的主页档案（UI / 批量清单据此做关联）
        self.last_author_record: Optional[Dict[str, Any]] = None
        self.author_registry: Optional[AuthorRegistry] = None
        # 当前任务的作者展示名：优先取主页档案里的昵称（改名后旧作品数据里带的还是旧名）
        self.author_display_name: str = ""
        # 单次任务的采集统计：作品构成，以及本次新下载成功的作品 ID
        self._media_counts: Dict[str, int] = {"video": 0, "image": 0}
        self._downloaded_ids: set = set()
        # 本次任务在 task_run 里的记录 id（写下载记录时带上，便于回溯）
        self._current_run_id: Optional[int] = None
        # 因命中下载记录而整体跳过的作品数（作品粒度，不计进文件级统计）
        self._skipped_aweme_count: int = 0
        # 任务开始时的统计快照：pool.stats 是累计的，靠它算本次增量
        self._stats_baseline: Dict[str, int] = {}
        # 整批任务的汇总：每段（每位主播）跑完累加一次，收尾打印后归 None
        self._task_summary: Optional[Dict[str, int]] = None
        # 任务来源：manual（界面/终端）/ cli，写进 task_run.trigger
        self.trigger: str = "manual"
        # ---- 断点续传（2026-10-17）----
        # resume_of：入口一次性注入的"这次要续哪条 run"（app 层闭包设置、
        #   finally 清除）；_begin_task_run 消费它并定型成 _resumed_from。
        # last_run：当前 run 的 {"id", "status"}，由 _begin/_end_task_run
        #   维护，供 TaskRunner 的 run_status 回调读 —— TaskRunner 自己
        #   不碰数据库。空字典 = 这一场没有落库身份（桩 / 无库 / 写失败）。
        # _resumed_from：本次 run"我是续谁的"（None = 原生任务），采集循环
        #   据此抑制 quick_download 的早停（否则续跑第一轮就收工，C6）。
        self.resume_of: Optional[int] = None
        self.last_run: Dict[str, Any] = {}
        self._resumed_from: Optional[int] = None
        self._task_depth = 0
        self.apply_settings()

    # ---------- 配置 ----------

    def _request_headers(self) -> Dict[str, str]:
        """媒体下载请求头。

        Referer 是抖音 CDN 防盗链的硬门槛：缺失就是 403（实测确认）。
        媒体下载**不带 cookie**：CDN 不需要登录态，避免凭据发给第三方域名。
        """
        referer = DEFAULT_REFERER
        try:
            current = self.browser.current_url()
            if current and current.startswith("http"):
                referer = current
        except Exception:  # noqa: BLE001
            pass
        return {"referer": referer}

    def _api_headers(self, url: str) -> Dict[str, str]:
        """接口请求头：按目标 URL host 精确选择 cookie。"""
        return {"cookie": self.db.get_cookie_header(url)}

    def apply_settings(self) -> None:
        """（重新）读取数据库设置并应用到下载池与下载器。

        任务进行中（_task_depth > 0）拒绝刷新：配置是不可变快照，只在任务边界
        生效，避免同一次任务的新文件落到不同目录或 headers 交错。
        """
        if getattr(self, "_task_depth", 0) > 0:
            return
        self.settings = self.db.get_download_settings()
        self.name_rule = self.db.get_name_rule()

        config = PoolConfig.from_settings(self.settings)
        if self.worker_override:
            config.workers = min(32, max(1, int(self.worker_override)))
        try:
            self.fetcher.configure(
                timeout=config.timeout,
                retries=config.retries,
                chunk_size=config.chunk_size,
                skip_existing=config.skip_existing,
            )
            self.fetcher.set_headers(self._request_headers())
        except AttributeError:  # 兼容未实现端口方法的旧下载器
            pass

        # 主页档案需要知道保存根目录从哪里开始（变更 save_dir 后要跟着变）
        self.author_registry = AuthorRegistry(
            db=self.db,
            save_dir=self.settings.get("save_dir") or "video",
            mode_dirs=AUTHOR_MODE_DIRS,
            log=self.ctx.log,
        )

        self._rebuild_pool_if_needed(config)

    def _rebuild_pool_if_needed(self, config: PoolConfig) -> None:
        """按线程数决定要不要换一个下载池。

        换池（= 重建 ThreadPoolExecutor 与槽位队列）只在**池子空着**的时候做。
        下载途中换池会同时坏两件事：旧池的线程还在跑，而它们的 `_record()` 记进
        那份被丢弃的 stats —— 任务历史的差值计数就少这一截；`shutdown(wait=False)`
        也不会等它们。线程数改在下载途中是常见操作（界面上改完立即写入库，
        每个任务入口都会再 apply_settings 一次），所以推迟到下一次入口即可，
        不需要在这里强行生效。
        """
        pool = self.pool
        if pool is not None and pool.config.workers != config.workers:
            if getattr(pool, "busy", False):
                self.ctx.log(
                    f"下载线程数 {config.workers} 将在下次任务生效（当前仍有下载在跑）",
                    "info",
                )
                return
        if pool is None or pool.config.workers != config.workers:
            self.pool = DownloadPool(
                fetcher=self.fetcher,
                context=self.ctx,
                config=config,
                observer=self.observer,
                token=self.token,
            )
            if pool is not None:
                self.pool.stats.merge(pool.stats)
                self.pool.carry_baseline_from(pool)
                pool.shutdown(wait=False)
            self.ctx.log(f"下载线程数：{config.workers}", "info")
        else:
            pool.config = config

    @property
    def stats(self) -> TaskStats:
        return self.pool.stats if self.pool else TaskStats()

    # ---------- 五个入口 ----------

    def download_home(self, url: Optional[str] = None, summarize: bool = True) -> TaskStats:
        """主页作品。"""
        return self._author_task("home", url, summarize)

    def download_like(self, url: Optional[str] = None, summarize: bool = True) -> TaskStats:
        """喜欢列表。输入仍是主页链接，程序自己跳到喜欢页。"""
        return self._author_task("like", url, summarize)

    def download_favorite(self, summarize: bool = True) -> TaskStats:
        """自己的收藏，无需输入链接。"""
        return self._author_task("favorite", SELF_URL, summarize)

    def download_my_like(self, summarize: bool = True) -> TaskStats:
        """登录账号自己的喜欢列表，无需输入链接。

        与 `download_like` 的差别：那个要用户给一个**别人的**主页链接，
        这个直接走 /user/self 再切到喜欢页 —— 界面上是免链接的快捷标签。
        """
        return self._author_task("like", SELF_URL, summarize)

    # ---------- 单条作品 ----------

    @staticmethod
    def _extract_single(data: Any) -> Dict[str, Any]:
        """从作品页的数据里取出这一条作品。

        页面结构会随抖音版本变化，所以按「最可能 → 兜底」的顺序试几条路径，
        全都拿不到才返回空 dict；调用方据此报「解析失败」而不是静默什么都不做。

        同一份逻辑要能吃下两种形状：早期 SSR 里的 `aweme.detail`，以及现在详情
        接口 `/aweme/v1/web/aweme/detail/` 返回的 `aweme_detail`（顶层，对齐 end6）。
        """
        if not isinstance(data, dict):
            return {}
        aweme = data.get("aweme")
        aweme = aweme if isinstance(aweme, dict) else {}
        candidates: List[Any] = [aweme.get("detail")]
        detail_list = aweme.get("detailList")
        if isinstance(detail_list, list) and detail_list:
            candidates.append(detail_list[0])
        candidates.append(data.get("aweme_detail"))
        for item in candidates:
            if isinstance(item, dict) and item.get("aweme_id"):
                return item
        return {}

    def _await_single_detail(self) -> Dict[str, Any]:
        """等作品详情接口把这一条送上来，返回空 dict 表示没等到。

        抖音把单条作品的数据从 SSR 里挪走了：作品页的 RENDER_DATA 如今只剩
        `app`，这一条的正文（作者/描述/下载地址）由页面加载后请求的
        `/aweme/v1/web/aweme/detail/` 返回。`_on_response` 已经把 JSON 响应缓存
        下来，所以这里只是把它接住。

        多数情况下这份响应早在 `SETTLE_AFTER_GOTO` 期间就到了，轮询第一次即命中；
        多给的这点上限只是兜底，**不在列表页那种尽快车道上**，所以适度即可。
        """
        deadline = monotonic() + SINGLE_DETAIL_WAIT
        while True:
            for payload in self.browser.take_responses(LISTEN_PATHS["single"]):
                detail = self._extract_single(payload)
                if detail:
                    return detail
            if monotonic() >= deadline:
                return {}
            sleep(SSR_POLL_INTERVAL)

    def download_single(self, url: Optional[str] = None,
                        summarize: bool = True) -> TaskStats:
        """单条作品：打开作品页，只下载这一条。

        与其它入口的差别是没有采集循环——作品页这一次请求就有这一条的完整信息，
        滚动反而会触发推荐流把数据搅乱，所以刻意不调用 `_collect_loop`。
        """
        self.apply_settings()
        target = self._resolve_url(url, "请输入作品链接（可直接粘贴整段分享文案）：")
        self.ctx.state("starting", f"单条作品：{target}")
        self.last_error = None
        self._current_mode = "single"
        self.browser.ensure_ready()
        self.browser.goto(target)
        sleep(SETTLE_AFTER_GOTO)
        self.browser.refresh_cookies()

        data = self.browser.front_page_data() or {}
        if data.get("_error"):
            self.last_error = data["_error"]
            self.ctx.log(f"页面提示：{self.last_error}", "error")
            self._mark_error(target, self.last_error)
            self._finish(summarize, MODE_LABELS["single"])
            return self.stats

        detail = self._extract_single(data)
        if not detail:
            # SSR 里已经没有这一条了（见 `_await_single_detail`），去接详情接口
            detail = self._await_single_detail()
        if not detail and self._handle_page_captcha():
            # 与主页那条路同一个病灶：验证压在作品页第一屏时，SSR 与详情接口
            # 都回不来，原实现直接判"链接可能失效"。解了把同一个链接重开一次。
            self.browser.goto(target)
            sleep(SETTLE_AFTER_GOTO)
            self.browser.refresh_cookies()
            data = self.browser.front_page_data() or {}
            detail = self._extract_single(data)
            if not detail:
                detail = self._await_single_detail()
        if not detail:
            self.last_error = "作品数据解析失败（链接可能失效，或页面结构已变化）"
            self.ctx.log(self.last_error, "error")
            self._log_page_context()
            self._mark_error(target, self.last_error)
            self._finish(summarize, MODE_LABELS["single"])
            return self.stats

        # 作者跟着作品走：详情接口返回的 `author` 才是这一条的作者，SSR 里那份
        # 现在是空的（连顶层 `user` 都没有）。SSR 仍留作兜底，接口没有 author 时
        # 不至于连作者都不认。
        author = AuthorInfo.from_aweme(detail)
        if not author.sec_uid or not author.nickname:
            # 兜底解析**不带身份闸**：作品页地址里是 /video/<id>，本来就没有
            # "这一趟要开谁"的答案（`extract_sec_uid("/video/…")` 是空串），
            # 传给 `expected_sec_uid` 反而会把所有凭 SSR 认作者的老流程打死。
            # 这条链也不建档，认错了最多是一条记录的 author_name 写错。
            author = AuthorInfo.from_front_page(
                data, fallback_sec_uid=extract_sec_uid(target)
            ) or author
        self._reset_run_stats()
        # 单条作品不是主页采集：`/video/...` 不能写进 author.homepage_url，否则会
        # 在主页清单里长出一位“作品数为空”的伪主播。已有档案时只借用它的目录名、
        # save_dir 与记录关联；完全不认识的作者不建档。提交统计前会清空这份临时引用。
        known = None
        if author is not None and author.sec_uid:
            known = self.db.get_author_by_sec_uid(author.sec_uid)
        self.last_author_record = known
        if author is not None:
            display = (known or {}).get("folder_name") or author.safe_name
        else:
            display = (known or {}).get("folder_name") or "Unknown"
        self.author_display_name = display

        label = truncate_desc(str(detail.get("desc") or ""), 24) or str(
            detail.get("aweme_id") or ""
        )
        self.ctx.log(f"作品：{label}（作者：{display}）", "info")
        self._begin_task_run("single", target, label)
        try:
            directory = self._directory("single", display)
            if author is not None:
                self._download_avatar(author, directory)
            self._download_items([detail], directory)
        except Exception as exc:  # noqa: BLE001 - 建目录/下载任何一步都可能抛
            # 任务历史已经开了头，异常时不能就这么往上抛，否则这条 task_run
            # 永远停在 running。先落 failed 再原样抛出，TaskRunner 也会带 ok=false。
            self._abort_task_run(f"单条作品下载失败：{exc}")
            raise
        # 单条作品不是主页采集：清掉临时档案引用后再提交统计（此时 record 为
        # None，_commit_author_stats 是空操作，不会用单条的数字覆盖主页统计）。
        self.last_author_record = None
        self._commit_author_stats()
        self._finish(summarize, MODE_LABELS["single"])
        return self.stats

    def download_collection(self, url: Optional[str] = None,
                            summarize: bool = True) -> TaskStats:
        """合集：走 mix 接口分页，不走浏览器响应捕获。"""
        self.apply_settings()
        target = self._resolve_url(url, "请输入视频合集链接（可直接粘贴整段分享文案）：")
        self.ctx.state("starting", f"合集：{target}")
        self.last_error = None
        self._current_mode = "collection"
        self.browser.ensure_ready()
        self.browser.goto(target)
        self.browser.refresh_cookies()

        data = self.browser.front_page_data() or {}
        if data.get("_error"):
            self.last_error = data["_error"]
            self._mark_error(target, self.last_error)
            self._finish(summarize, MODE_LABELS["collection"])
            return self.stats

        detail = (data.get("aweme") or {}).get("detail") or {}
        mix_info = detail.get("mixInfo") or {}
        author = AuthorInfo.from_front_page(
            data, fallback_sec_uid=extract_sec_uid(target)
        ) or AuthorInfo(nickname="Unknown")
        mix_id = mix_info.get("mixId") or ""
        album = sanitize(mix_info.get("mixName", "")) or "未命名合集"
        if not mix_id:
            self.last_error = "合集信息解析失败"
            self.ctx.log("未解析到合集 ID，跳过", "error")
            self._mark_error(target, self.last_error)
            self._finish(summarize, MODE_LABELS["collection"])
            return self.stats

        self.ctx.log(f"合集：{album}（{author.safe_name}）", "info")
        self._reset_run_stats()
        record = self._sync_author(author, target)
        self.last_author_record = record
        display = (record or {}).get("folder_name") or author.safe_name
        self.author_display_name = display
        directory = self._directory("collection", display, album)
        self._begin_task_run("collection", target, f"{display} · {album}")
        try:
            self._download_avatar(author, directory)
            self._download_from_api(mix_id, directory)
        except Exception as exc:  # noqa: BLE001 - 建目录以外的下载步骤抛异常
            self._abort_task_run(f"合集下载失败：{exc}")
            raise
        self._commit_author_stats()
        self._finish(summarize, f"{MODE_LABELS['collection']} {album}")
        return self.stats

    def download_batch(self) -> TaskStats:
        """批量下载：清单来自数据库，为空时回退旧的 DownloadList.txt。"""
        self.apply_settings()
        items = self.db.get_download_list()
        if not items:
            items = self._legacy_txt_list()
        if not items:
            self.ctx.log("下载列表为空，请先用 tools/config_cli.py list-add 添加条目", "warn")
            return self.stats

        self.ctx.log(f"读取下载清单，共 {len(items)} 条", "info")
        for index, item in enumerate(items, start=1):
            if self.token.is_cancelled():
                self.ctx.log("已停止，剩余清单未继续", "warn")
                break
            url = item["url"]
            mode = item.get("list_type", "home")
            self.last_author_record = None
            self.ctx.progress(index, len(items), "下载清单")
            self.ctx.log(f"[{index}/{len(items)}] {url} 的{MODE_LABELS.get(mode, mode)}", "info")
            try:
                if mode == "collection":
                    self.download_collection(url, summarize=False)
                elif mode == "like":
                    self.download_like(url, summarize=False)
                else:
                    self.download_home(url, summarize=False)
                self._clear_error(url)
                self._link_author(item)
            except NoneDataError:
                self.ctx.log("连续未获取到数据，重试一次", "warn")
                try:
                    if mode == "collection":
                        self.download_collection(url, summarize=False)
                    elif mode == "like":
                        self.download_like(url, summarize=False)
                    else:
                        self.download_home(url, summarize=False)
                    self._clear_error(url)
                except NoneDataError:
                    self.ctx.log("重试仍失败，跳过该地址", "error")
                    self._mark_error(url, "连续未获取到数据")
            except Exception as exc:  # noqa: BLE001 - 单个地址失败不影响整批
                self.ctx.log(f"下载 {url} 出错：{exc}", "error")
                self._mark_error(url, str(exc))
            finally:
                self.apply_settings()

        self._finish(True, MODE_LABELS["batch"])
        return self.stats

    # ---------- 辅助 ----------

    def _ask_url(self, prompt: str) -> str:
        """向用户索取链接，支持直接粘贴整段分享文案。"""
        text = self.ctx.ask(prompt)
        if not (text or "").strip():
            raise NoneDataError("未输入链接")
        return self._resolve_url(text)

    def _resolve_url(self, text: Optional[str], prompt: str = "") -> str:
        """
        把任意输入统一成可访问的 URL。

        无论是命令行 --url、数据库清单还是交互输入，都可能是抖音的分享文案
        （"长按复制此条消息…https://v.douyin.com/xxx/"），必须在这里提取，
        否则浏览器会拿到整段中文去跳转。已经是纯 URL 时原样返回。
        """
        raw = (text or "").strip()
        if not raw:
            if prompt:
                return self._ask_url(prompt)
            raise NoneDataError("未识别到链接：输入为空")

        links = parse_share_text(raw)
        if not links:
            raise NoneDataError(
                f"未从输入中识别到链接，请检查后重试：{raw[:60]}"
            )
        link = links[0]
        if link.url != raw:
            self.ctx.log(f"已识别链接：{link.url}（{link.label}）", "success")
        if len(links) > 1:
            self.ctx.log(f"提示：输入中共有 {len(links)} 个链接，默认取第一个", "warn")
        return link.url

    def _mark_error(self, url: str, message: str) -> None:
        try:
            self.db.mark_download_error(url, message)
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"记录错误失败：{exc}", "warn")

    def _clear_error(self, url: str) -> None:
        """任务内部已经记过错误时不要清掉，否则错误标记会被立刻抹掉。"""
        if self.last_error:
            return
        try:
            self.db.clear_download_error(url)
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"清除错误标记失败：{exc}", "warn")

    def close(self) -> None:
        if self.pool:
            try:
                self.token.cancel("程序退出")
            except Exception:  # noqa: BLE001
                pass
            self.pool.shutdown(wait=True)

    @staticmethod
    def _legacy_txt_list() -> List[Dict[str, Any]]:
        """兼容旧的 DownloadList.txt（数据库为空时使用）。"""
        from core.paths import APP_ROOT

        txt = APP_ROOT / "DownloadList.txt"
        items: List[Dict[str, Any]] = []
        if not txt.exists():
            return items
        mapping = {"主页": "home", "喜欢": "like", "合集": "collection"}
        with open(txt, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split(" ", 1)
                if len(parts) < 2:
                    continue
                links = parse_share_text(parts[1])
                if not links:
                    continue
                items.append(
                    {
                        "id": None,
                        "list_type": mapping.get(parts[0].strip(), "home"),
                        "url": links[0].url,
                        "remark": parts[0].strip(),
                        "last_error": None,
                    }
                )
        return items


# 公开任务入口统一在任务边界取配置快照（内层调用不会重复刷新）。
for _task_method in (
    "download_home", "download_like", "download_favorite", "download_my_like",
    "download_single", "download_collection", "download_batch",
    "download_authors", "register_author", "check_authors",
):
    setattr(DownloadService, _task_method,
            _task_boundary(getattr(DownloadService, _task_method)))
