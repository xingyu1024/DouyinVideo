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

import os
import time
from typing import Any, Dict, List, Optional, Sequence

from core.cancel import CancellationToken, CancellationTokenPort
from core.domain import (
    DEFAULT_REFERER,
    DOWNLOAD_KINDS,
    AuthorInfo,
    DownloadJob,
    MediaItem,
    TaskStats,
)
from core.downloader import BatchOutcome, DownloadPool, PoolConfig
from core.errors import NoneDataError
from core.naming import ensure_dir, format_size, render, sanitize, truncate_desc
from core.paths import data_path, to_data_relative
from core.ports import (
    BrowserPort,
    DownloadObserver,
    FetcherPort,
    NullObserver,
    TaskContext,
)
from core.services.author_service import MODE_DIRS as AUTHOR_MODE_DIRS
from core.services.author_service import AuthorRegistry
from core.url_parser import extract_sec_uid, parse_share_text, with_query_param

MODE_LABELS = {
    "home": "主页作品",
    "like": "喜欢",
    "collection": "合集",
    "favorite": "收藏",
    "single": "单条作品",
}

MODE_DIRS = {
    "home": "主页",
    "like": "喜欢",
    "collection": "合集",
    "favorite": "收藏",
    # 单条作品落在主页目录下：它本来就属于某个作者的主页
    "single": "主页",
}

# 各模式要监听的接口路径
LISTEN_PATHS = {
    "home": "/aweme/v1/web/aweme/post/",
    "like": "/aweme/v1/web/aweme/favorite/",
    "favorite": "/aweme/v1/web/aweme/listcollection/",
}

MAX_EMPTY_ROUNDS = 6
SELF_URL = "https://www.douyin.com/user/self"
FAVORITE_URL = "https://www.douyin.com/user/self?showTab=favorite_collection"

# 导航后的等待时长。BrowserPort.goto() 只等 DOMContentLoaded，而抖音的作品
# 数据是页面加载后再由 XHR 填进来的；立刻取 front_page_data() 会拿到空壳。
# 这里刻意用固定等待而不是 wait_for_function：接口路径与渲染时机随版本变化，
# 绑死选择器/接口反而更脆。数值是实测够用的下限，抽成常量便于统一调整。
SETTLE_AFTER_GOTO = 2.0       # 主页/作品页：等 SSR 数据就位
SETTLE_AFTER_TAB_SWITCH = 5.0  # 切到「喜欢/收藏」标签：等新一页 XHR 回来


class DownloadService:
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
        self.apply_settings()

    # ---------- 配置 ----------

    def _request_headers(self) -> Dict[str, str]:
        """下载请求头。

        Referer 是抖音 CDN 防盗链的硬门槛：缺失就是 403（实测确认）。
        优先用浏览器当前页面地址，拿不到时回落到站点根域。
        """
        headers = {"cookie": self.db.get_cookie_header()}
        referer = DEFAULT_REFERER
        try:
            current = self.browser.current_url()
            if current and current.startswith("http"):
                referer = current
        except Exception:  # noqa: BLE001
            pass
        headers["referer"] = referer
        return headers

    def apply_settings(self) -> None:
        """（重新）读取数据库设置并应用到下载池与下载器。"""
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

        if self.pool is None or self.pool.config.workers != config.workers:
            previous = self.pool
            self.pool = DownloadPool(
                fetcher=self.fetcher,
                context=self.ctx,
                config=config,
                observer=self.observer,
                token=self.token,
            )
            if previous is not None:
                self.pool.stats.merge(previous.stats)
                previous.shutdown(wait=False)
            self.ctx.log(f"下载线程数：{config.workers}", "info")
        else:
            self.pool.config = config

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
        """从作品页的 SSR 数据里取出这一条作品。

        页面结构会随抖音版本变化，所以按「最可能 → 兜底」的顺序试几条路径，
        全都拿不到才返回空 dict；调用方据此报「解析失败」而不是静默什么都不做。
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

    def download_single(self, url: Optional[str] = None,
                        summarize: bool = True) -> TaskStats:
        """单条作品：打开作品页，只下载这一条。

        与其它入口的差别是没有采集循环——作品页的 SSR 数据里就有这一条的完整信息，
        滚动反而会触发推荐流把数据搅乱，所以刻意不调用 `_collect_loop`。
        """
        self.apply_settings()
        target = self._resolve_url(url, "请输入作品链接（可直接粘贴整段分享文案）：")
        self.ctx.state("starting", f"单条作品：{target}")
        self.last_error = None
        self._current_mode = "single"
        self.browser.ensure_ready()
        self.browser.goto(target)
        time.sleep(SETTLE_AFTER_GOTO)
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
            self.last_error = "作品数据解析失败（链接可能失效，或页面结构已变化）"
            self.ctx.log(self.last_error, "error")
            self._mark_error(target, self.last_error)
            self._finish(summarize, MODE_LABELS["single"])
            return self.stats

        author = AuthorInfo.from_front_page(
            data, fallback_sec_uid=extract_sec_uid(target)
        )
        self._reset_run_stats()
        record = self._sync_author(author, target) if author else None
        self.last_author_record = record
        if author is not None:
            display = (record or {}).get("folder_name") or author.safe_name
        else:
            display = (record or {}).get("folder_name") or "Unknown"
        self.author_display_name = display

        label = truncate_desc(str(detail.get("desc") or ""), 24) or str(
            detail.get("aweme_id") or ""
        )
        self.ctx.log(f"作品：{label}（作者：{display}）", "info")
        self._begin_task_run("single", target, label)
        directory = self._directory("single", display)
        if author is not None:
            self._download_avatar(author, directory)
        self._download_items([detail], directory)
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
            self._finish(summarize, "合集")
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
            self._finish(summarize, "合集")
            return self.stats

        self.ctx.log(f"合集：{album}（{author.safe_name}）", "info")
        self._reset_run_stats()
        record = self._sync_author(author, target)
        self.last_author_record = record
        display = (record or {}).get("folder_name") or author.safe_name
        self.author_display_name = display
        directory = self._directory("collection", display, album)
        self._begin_task_run("collection", target, f"{display} · {album}")
        self._download_avatar(author, directory)
        self._download_from_api(mix_id, directory)
        self._commit_author_stats()
        self._finish(summarize, f"合集 {album}")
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

        self._finish(True, "批量下载")
        return self.stats

    def download_authors(self) -> TaskStats:
        """主页批量：逐个采集「主页清单」里已建档的主播。

        和 `download_batch` 的差别只在数据源：那边读 `download_list`（命令行手加的
        待办地址），这里读 `author`（界面上看得见的主播档案）。

        为什么必须是一个任务而不让界面连发 N 次 `home`：`TaskRunner` 是「忙则拒绝」
        的串行单槽（同一个 Playwright 页面不能并发），连发只会从第二条开始全被拒。
        """
        self.apply_settings()
        rows = self.db.get_authors()
        if not rows:
            self.ctx.log("主页清单为空，先去主页采集一个主播", "warn")
            return self.stats

        # 档案里没有地址的行直接跳过：采集主页必须靠地址重新打开页面，
        # 这种时候去问用户要链接会把整批卡在第一位主播上。
        targets = []
        for row in rows:
            url = row["canonical_url"] or row["homepage_url"]
            if not url:
                self.ctx.log(f"跳过「{row['nickname']}」：档案里没有主页链接", "warn")
                continue
            targets.append((row, url))
        if not targets:
            self.ctx.log("主页清单里没有可采集的地址", "warn")
            return self.stats

        total = len(targets)
        self.ctx.log(f"读取主页清单，共 {total} 位主播", "info")
        for index, (row, url) in enumerate(targets, start=1):
            if self.token.is_cancelled():
                self.ctx.log("已停止，剩余主播未继续", "warn")
                break
            self.last_author_record = None
            self.ctx.progress(index, total, "主播")
            self.ctx.log(f"[{index}/{total}] {row['nickname']} 的主页作品", "info")
            try:
                self.download_home(url, summarize=False)
            except NoneDataError:
                self.ctx.log("连续未获取到数据，重试一次", "warn")
                try:
                    self.download_home(url, summarize=False)
                except NoneDataError:
                    self.ctx.log("重试仍失败，跳过该主播", "error")
            except Exception as exc:  # noqa: BLE001 - 单个主播失败不影响整批
                self.ctx.log(f"采集「{row['nickname']}」出错：{exc}", "error")
            finally:
                self.apply_settings()

        self._finish(True, "主页批量")
        return self.stats

    # ---------- 只建档、不采集 ----------

    def register_author(self, url: Optional[str] = None) -> TaskStats:
        """把主播加进主页清单：认出身份就收工，不滚作品、不下一个文件。

        识别路径与 `download_home` 同源（打开页面 → 读 SSR → 建档），省掉的是建档
        之后的采集循环与下载。为什么浏览器省不掉：昵称与 sec_uid 只活在页面的
        RENDER_DATA 里，`/user/<sec_uid>` 地址本身不含昵称，而没有昵称就推不出
        目录名（`upsert_author` 也会直接拒建）。

        不留任务历史：任务历史是「一次采集一行」的流水账，这一趟一个文件都不下，
        记下来只有满屏的 0；「什么时候加进清单的」看 `author.created_at`。
        """
        self.apply_settings()
        target = self._resolve_url(url, "请输入主页链接（可直接粘贴整段分享文案）：")
        self.ctx.state("starting", f"加入主页清单：{target}")
        self.last_error = None
        self.browser.ensure_ready()
        self.browser.goto(target)
        time.sleep(SETTLE_AFTER_GOTO)
        self.browser.refresh_cookies()

        data = self.browser.front_page_data() or {}
        author = None if data.get("_error") else AuthorInfo.from_front_page(
            data, fallback_sec_uid=extract_sec_uid(target))
        if author is None:
            self.last_error = data.get("_error") or "首页数据解析失败"
            self._mark_author_error(target, self.last_error)
            self.ctx.log(f"没能认出这位主播：{self.last_error}", "error")
            self._finish(False, "加入主页清单")
            return self.stats

        known = bool(self.db.get_author_by_sec_uid(author.sec_uid))
        record = self._sync_author(author, target)
        self.last_author_record = record
        if not record:
            self.last_error = "主播信息不完整，未建档"
            self.ctx.log(f"{self.last_error}（缺昵称或 sec_uid）", "error")
            self._finish(False, "加入主页清单")
            return self.stats

        display = record.get("nickname") or author.safe_name
        works = int(record.get("total_works") or 0)
        if known:
            self.ctx.log(f"「{display}」已经在清单里，档案已更新；本次没有采集作品", "info")
        else:
            self.ctx.log(
                f"已加入主页清单：{display}"
                + (f"（共 {works} 条作品）" if works else "")
                + "——还没采集，要下载请点「采集这一位」或「采集全部」",
                "info",
            )
        # 上一趟若半路崩了会留下没收尾的 run，别让这次建档去补写它的计数
        self._current_run_id = None
        self._finish(True, "加入主页清单")
        return self.stats

    # ---------- 通用作者任务 ----------

    def _author_task(self, mode: str, url: Optional[str], summarize: bool) -> TaskStats:
        self.apply_settings()
        if url is None:
            prompt = {
                "home": "请输入主页链接（可直接粘贴整段分享文案）：",
                "like": "请输入用户主页链接（可直接粘贴整段分享文案）：",
            }.get(mode, "请输入链接：")
            url = self._ask_url(prompt)
        else:
            # 命令行 / 清单里传进来的可能是整段分享文案，统一识别
            url = self._resolve_url(url)
        if mode == "favorite":
            url = SELF_URL

        self.ctx.state("starting", f"{MODE_LABELS[mode]}：{url}")
        self.last_error = None
        self._current_mode = mode
        self.browser.ensure_ready()
        self.browser.goto(url)
        time.sleep(SETTLE_AFTER_GOTO)
        self.browser.refresh_cookies()

        data = self.browser.front_page_data() or {}
        if data.get("_error"):
            self.last_error = data["_error"]
            self._mark_error(url, self.last_error)
            self._mark_author_error(url, self.last_error)
            self._finish(summarize, MODE_LABELS[mode])
            return self.stats
        author = AuthorInfo.from_front_page(data, fallback_sec_uid=extract_sec_uid(url))
        if author is None:
            self.last_error = "首页数据解析失败"
            self.ctx.log(f"{self.last_error}，跳过", "error")
            self._mark_error(url, self.last_error)
            self._mark_author_error(url, self.last_error)
            self._finish(summarize, MODE_LABELS[mode])
            return self.stats

        self._reset_run_stats()
        record = self._sync_author(author, url)
        self.last_author_record = record
        display = (record or {}).get("folder_name") or author.safe_name
        self.author_display_name = display
        self.ctx.log(f"作者：{display}", "info")
        self._begin_task_run(mode, url, display)
        directory = self._directory(mode, display)
        self._download_avatar(author, directory)

        if mode == "like":
            target = with_query_param(self.browser.current_url() or url, showTab="like")
            self.ctx.log("跳转到喜欢页", "info")
            self.browser.goto(target)
            time.sleep(SETTLE_AFTER_TAB_SWITCH)
        elif mode == "favorite":
            self.browser.goto(FAVORITE_URL)
            time.sleep(SETTLE_AFTER_TAB_SWITCH)

        self._collect_loop(LISTEN_PATHS[mode])
        self._commit_author_stats()
        self._finish(summarize, MODE_LABELS[mode])
        return self.stats

    # ---------- 主页档案同步 ----------

    def _sync_author(self, author: AuthorInfo, url: str) -> Optional[Dict[str, Any]]:
        """解析出作者后立刻建档：昵称改了会顺带同步旧目录名。"""
        if self.author_registry is None:
            return None
        page = ""
        try:
            page = self.browser.current_url() or ""
        except Exception:  # noqa: BLE001 - 取不到页面地址就用输入链接
            page = url
        return self.author_registry.sync(author, homepage_url=url, referer_page=page)

    def _link_author(self, item: Dict[str, Any]) -> None:
        """把清单条目挂到主页档案上，UI 就能显示「这条链接属于哪位作者」。"""
        record = self.last_author_record
        if not record or not item.get("id"):
            return
        try:
            self.db.link_list_author(item["id"], record["id"])
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"关联清单与作者失败：{exc}", "warn")

    def _mark_author_error(self, url: str, message: str) -> None:
        """失败时给已建档的作者打标记（没建过档就跳过，不做补录）。"""
        if self.author_registry is None:
            return
        try:
            from core.services.author_service import find_record_by_url

            # 清单里只存展开后的长链，粘进来的短链查不到，
            # 就用浏览器跳完之后的地址再找一次（走到这里页面早就打开了）。
            record = find_record_by_url(self.db, url) or \
                find_record_by_url(self.db, self.browser.current_url() or "")
            self.author_registry.mark_error(record, message)
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"记录作者错误失败：{exc}", "warn")

    def _reset_run_stats(self) -> None:
        self._media_counts = {"video": 0, "image": 0}
        self._downloaded_ids = set()
        self._skipped_aweme_count = 0

    # ---------- 任务历史（task_run） ----------

    def _begin_task_run(self, mode: str, url: str, label: str) -> None:
        """开一条任务历史。写不进去也不影响下载，只是少一条记录。"""
        self._current_run_id = None
        # pool.stats 是跨任务累计的（重建下载池时还会 merge），
        # 所以这里先拍一张基线，收尾时用差值算出「本次」的量。
        self._stats_baseline = self.stats.as_dict()
        db = self.db
        if db is None or not hasattr(db, "start_task_run"):
            return       # 极简替身（测试桩）没有这套接口，静默跳过
        try:
            self._current_run_id = db.start_task_run(
                mode, target_url=url or "", target_label=label or "",
                trigger=self.trigger,
            )
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"写入任务历史失败：{exc}", "warn")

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

    def _end_task_run(self) -> None:
        """收尾任务历史：状态与计数一次写回。"""
        run_id = self._current_run_id
        if run_id is None:
            return
        self._current_run_id = None
        db = self.db
        if db is None or not hasattr(db, "finish_task_run"):
            return
        stats = self._run_stats_delta()
        # 作品级去重跳过不进 pool.stats（它只数文件），这里跟写库口径一起补上
        skipped_works = stats["skipped"] + self._skipped_aweme_count
        self._accumulate_run_stats({**stats, "skipped": skipped_works})
        if self.token is not None and self.token.is_cancelled():
            status = "cancelled"
        elif stats["total"] and not stats["success"] and stats["failed"] == stats["total"]:
            status = "failed"        # 一个文件都没下来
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

    # ---------- 下载记录（download_record） ----------

    @staticmethod
    def _media_type_of(job: DownloadJob) -> str:
        """把下载任务的 kind 映射成记录里的 media_type。

        kind 与记录侧同名，只有 image 要分档：图集首图记 image_album（作品本体），
        其余几张记 image。认不出的 kind 直接报错而不是回落成某个值 ——
        `_write_record` 会把异常记成一条 warn，而原来那句 `or "other"` 造出来的
        "other" 并不在记录白名单里，只会被存储层静默改写成 video。
        """
        if job.kind == "video":
            return "video"
        if job.kind == "image":
            return "image_album" if job.is_primary else "image"
        if job.kind in DOWNLOAD_KINDS:
            return job.kind
        raise ValueError(f"未知的下载类型：{job.kind!r}")

    def _recorded_aweme_ids(self, aweme_ids: Sequence[str]) -> set:
        """这批作品里哪些已经在下载记录中（去重依据）。"""
        db = self.db
        if db is None or not hasattr(db, "downloaded_aweme_ids"):
            return set()
        try:
            return db.downloaded_aweme_ids(aweme_ids)
        except Exception as exc:  # noqa: BLE001 - 查记录失败就退回"都没下过"
            self.ctx.log(f"读取下载记录失败：{exc}", "warn")
            return set()

    @staticmethod
    def _published_text(create_time: Any) -> str:
        """作品发布时间（unix 秒）→ 'YYYY-MM-DD HH:MM:SS'，未知给空串。

        刻意不借 name_rule 的 datetime_format：那是文件名模板，用户把它改成
        '%Y%m%d' 就会把发布时间写成没法排序的样子。
        """
        if not create_time:
            return ""
        try:
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(create_time)))
        except (TypeError, ValueError, OSError):
            return ""

    def _backfill_published(self, pairs: Sequence[tuple]) -> None:
        """把这次认到的发布时间补进还没有它的老记录（只在跳过分支里攒出来）。"""
        db = self.db
        if db is None or not pairs or not hasattr(db, "fill_missing_published_at"):
            return
        try:
            filled = db.fill_missing_published_at(pairs)
            if filled:
                self.ctx.log(f"补上了 {filled} 条老记录的发布时间", "info")
        except Exception as exc:  # noqa: BLE001 - 补时间失败不该影响采集
            self.ctx.log(f"回填发布时间失败：{exc}", "warn")

    def _write_record(self, job: DownloadJob, result: Any) -> None:
        """把一个文件的结果写进下载记录。

        失败也记：一来能回答"哪个作品没下来"，二来重试时能看出上次错在哪。

        file_path 存的是**相对数据根**的串（历史库里 250 条全是这个格式）：
        写入侧现在拿到的是绝对路径，这里转回去，否则整个数据根一搬走记录就全废，
        `UNIQUE (aweme_id, file_path)` 也会把同一条作品记成两行。
        """
        db = self.db
        if db is None or not hasattr(db, "add_download_record"):
            return
        if not getattr(job, "aweme_id", ""):
            return
        try:
            record = self.last_author_record or {}
            size = int(getattr(result, "size", 0) or 0)
            ok = bool(getattr(result, "ok", False))
            skipped = bool(getattr(result, "skipped", False))
            db.add_download_record(
                aweme_id=job.aweme_id,
                media_type=self._media_type_of(job),
                file_path=to_data_relative(job.dest),
                file_size=size,
                width=int(getattr(job, "width", 0) or 0),
                height=int(getattr(job, "height", 0) or 0),
                title=getattr(job, "title", "") or "",
                author_sec_uid=str(record.get("sec_uid", "") or ""),
                author_name=self.author_display_name or "",
                status="success" if ok else ("skipped" if skipped else "failed"),
                error_message=str(getattr(result, "error", "") or ""),
                task_run_id=self._current_run_id,
                published_at=self._published_text(getattr(job, "create_time", 0) or 0),
            )
        except Exception as exc:  # noqa: BLE001 - 记录失败不能影响下载结果
            self.ctx.log(f"写下载记录失败：{exc}", "warn")

    def _commit_author_stats(self) -> None:
        """任务收尾：回填本次采集的作品构成与新增下载数。"""
        record = self.last_author_record
        if record is None or self.author_registry is None:
            return
        try:
            self.last_author_record = self.author_registry.update_stats(
                record,
                video_count=self._media_counts.get("video", 0),
                image_count=self._media_counts.get("image", 0),
                downloaded_delta=len(self._downloaded_ids),
            )
            # 这次没出错就把上次的失败标记摘掉，否则清单上的小红点会一直挂着，
            # 明明已经跑成功了还显示"上次失败"。有错时保留，清理由 _clear_error 负责。
            latest = self.last_author_record or {}
            if not self.last_error and latest.get("last_error"):
                self.author_registry.clear_error(latest)
                self.last_author_record = self.db.get_author(latest["id"]) or latest
        except Exception as exc:  # noqa: BLE001 - 统计失败不影响已下载的文件
            self.ctx.log(f"回填作者统计失败：{exc}", "warn")

    def _collect_loop(self, listen_path: str) -> None:
        """滚动采集 → 解析 → 并发下载，直到没有更多数据或被停止。"""
        self.ctx.state("collecting", "滚动采集中")
        empty_rounds = 0
        while True:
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
                payload = self.fetcher.fetch_json(url)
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
        results = self.pool.run(jobs, message="本批下载") if self.pool else []
        self._collect_downloaded(results)
        outcome = BatchOutcome(results=results)
        outcome.record_skipped = self._skipped_aweme_count
        return outcome

    def _collect_downloaded(self, results: Sequence[Any]) -> None:
        """记录本次结果：新下载成功的作品 ID（供统计）与每个文件的下载记录。"""
        for result in results:
            job = getattr(result, "job", None)
            if job is None:      # 兼容只返回 dict 的极简下载器
                continue
            try:
                if result.ok and not result.skipped and job.aweme_id:
                    self._downloaded_ids.add(job.aweme_id)
            except AttributeError:  # pragma: no cover - 防御性
                pass
            self._write_record(job, result)

    def _build_jobs(self, item: MediaItem, directory: Optional[str] = None) -> List[DownloadJob]:
        """一个作品 → 若干下载任务（主文件 + 封面/音乐）。描述文本另外单独写。"""
        jobs: List[DownloadJob] = []
        base_dir = directory or self._directory_for_item(item)
        ensure_dir(base_dir)
        # 文件名一律用作品数据自带的昵称（即下载当时看到的名字），不用档案里的
        # 当前昵称：昵称改了只同步目录名，磁盘上已下载的文件不做重命名。
        author_name = item.author.safe_name

        desc_short = truncate_desc(item.desc, int(self.name_rule.get("desc_length", 50) or 50))
        create_time = ""
        if item.create_time:
            try:
                create_time = time.strftime(
                    self.name_rule.get("datetime_format") or "%Y%m%d%H%M%S",
                    time.localtime(item.create_time),
                )
            except Exception:
                create_time = ""
        variables = {
            "authorName": author_name,
            "desc": desc_short,
            "id": item.aweme_id,
            "createTime": create_time,
        }

        if item.is_video:
            variables.update(
                {
                    "resolutionWidth": item.width,
                    "resolutionHeight": item.height,
                    "ratio": item.ratio,
                }
            )
            title = render(self.name_rule.get("video_name") or "%authorName_%desc_%id",
                           variables)
            if item.video_url:
                jobs.append(
                    DownloadJob(
                        url=item.video_url,
                        urls=list(item.video_urls),
                        dest=os.path.join(base_dir, f"{title}.mp4"),
                        kind="video",
                        title=f"{title}.mp4",
                        aweme_id=item.aweme_id,
                        is_primary=True,     # 视频本体：下载记录以它为准
                        min_size=int(self.settings.get("min_file_size_kb", 1) or 1) * 1024,
                        width=item.width,
                        height=item.height,
                        create_time=item.create_time,
                    )
                )
            if self.settings.get("video_cover_download") and item.cover_url:
                jobs.append(
                    DownloadJob(url=item.cover_url,
                                dest=os.path.join(base_dir, f"{title}.jpeg"),
                                kind="cover", title=f"{title}.jpeg",
                                aweme_id=item.aweme_id, min_size=0,
                                create_time=item.create_time)
                )
            if self.settings.get("video_music_download") and item.music_url:
                music_name = f"{title}_{sanitize(item.music_name)}.mp3"
                jobs.append(
                    DownloadJob(url=item.music_url,
                                dest=os.path.join(base_dir, music_name),
                                kind="music", title=music_name,
                                aweme_id=item.aweme_id, min_size=0,
                                create_time=item.create_time)
                )
            if self.settings.get("video_desc_download") and item.desc:
                self._write_text(os.path.join(base_dir, f"{title}.txt"), item.desc)
        else:
            album = render(
                self.name_rule.get("image_album_name") or "%authorName_%desc_%id", variables
            )
            album_dir = os.path.join(base_dir, album)
            ensure_dir(album_dir)
            for index, image in enumerate(item.images, start=1):
                image_vars = dict(variables)
                image_vars.update(
                    {
                        "basename": sanitize(image.basename) or f"{index:02d}",
                        "resolutionWidth": image.width,
                        "resolutionHeight": image.height,
                    }
                )
                name = render(self.name_rule.get("image_name") or "%basename", image_vars)
                jobs.append(
                    DownloadJob(url=image.url,
                                dest=os.path.join(album_dir, f"{name}.jpeg"),
                                kind="image", title=f"{name}.jpeg",
                                aweme_id=item.aweme_id,
                                is_primary=(index == 1),  # 首图代表整个图集
                                min_size=0,
                                width=image.width,
                                height=image.height,
                                create_time=item.create_time)
                )
            if self.settings.get("image_music_download") and item.music_url:
                music_name = f"{sanitize(item.music_name)}.mp3"
                jobs.append(
                    DownloadJob(url=item.music_url,
                                dest=os.path.join(album_dir, music_name),
                                kind="music", title=music_name,
                                aweme_id=item.aweme_id, min_size=0,
                                create_time=item.create_time)
                )
            if self.settings.get("image_desc_download") and item.desc:
                self._write_text(os.path.join(album_dir, f"{album}.txt"), item.desc)
        return jobs

    def _directory_for_item(self, item: MediaItem) -> str:
        """按当前任务模式推断保存目录（合集由调用方直接指定）。

        作品数据里的昵称可能是改名前的旧值，这里统一用本次任务认定的作者名，
        否则会出现「目录已经改成新昵称、但新下载的文件又被塞回旧目录」的裂缝。
        """
        mode = getattr(self, "_current_mode", "home")
        return self._directory(mode, self.author_display_name or item.author.safe_name)

    def _directory(self, mode: str, author: str, album: str = "") -> str:
        """拼出保存目录：根目录 / 模式目录 / 作者目录 [/ 合集名]。

        根目录优先取档案自己的覆写值（主页清单里「修改 → 保存位置」写进去的），
        没有覆写才回落到全局 save_dir。覆写只影响**后续**下载写到哪里，
        已经下好的文件不会被搬动（见 docs/界面.md §2「修改对话框」与 docs/数据层.md §5）。

        最后一步补成绝对路径：save_dir 可以是相对串，直接交给 OS 就按 **CWD** 解析，
        而读取侧（/api/media、打开目录）按数据根还原。源码态两者重合看不出问题，
        冻结态 exe 的工作目录是用户点开的地方，产物会散到数据根以外（打包设计稿 M2b）。
        """
        record = self.last_author_record
        override = ""
        if isinstance(record, dict):
            override = str(record.get("save_dir") or "").strip()
        save_dir = override or (self.settings.get("save_dir") or "video").strip() or "video"
        parts = [save_dir, MODE_DIRS.get(mode, "主页")]
        if mode == "collection":
            parts.append(author)
            if album:
                parts.append(album)
        else:
            parts.append(author)
        return ensure_dir(data_path(os.path.join(*parts)))

    def _download_avatar(self, author: AuthorInfo, directory: str) -> None:
        if not self.settings.get("user_avatar_download") or not author.avatar_url:
            return
        ext = os.path.splitext(author.avatar_url.split("?")[0])[-1] or ".jpeg"
        # 头像文件名也走模板（默认 %authorName），与作品文件一样不随改名追溯修改
        name = render(
            self.name_rule.get("avatar_name") or "%authorName",
            {"authorName": author.safe_name},
        ) or author.safe_name
        job = DownloadJob(
            url=author.avatar_url,
            dest=os.path.join(directory, f"{name}{ext}"),
            kind="avatar",
            title=f"{name}{ext}",
            min_size=0,
        )
        if self.pool:
            self.pool.run([job], message="头像")

    @staticmethod
    def _write_text(path: str, content: str) -> None:
        try:
            if os.path.exists(path):
                return
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
        except OSError:
            pass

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

    def close(self) -> None:
        if self.pool:
            self.pool.shutdown(wait=False)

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
