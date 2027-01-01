# -*- coding: utf-8 -*-
"""
服务层集成测试：用假浏览器 + 假下载器跑通全部采集模式，不需要真实网络与登录。

覆盖：
- 主页 / 喜欢 / 合集 / 收藏 / 批量五个入口各自独立可用
- 目录结构与命名模板
- 分享文案自动识别
- 停止令牌、连续无数据、错误标记
- 合集分页的游标推进保护（不推进就当场停）
- 主页批量（按 author 表逐位采集）：跳过停用与无链接、单人失败不打断整批、停止信号生效
 - 单条作品：详情接口（`aweme_detail`）解析、作者只用于目录/记录、不写主页清单
- 断点续传（2026-10-17）：停止落 cancelled + 差值计数 + `last_run`；续跑去重跳过
  已下载作品、失败作品自动重试、`resumed_from` 落库；`quick_download` 早停在续跑时
  被抑制（正反两态）；桩 db 没有落库身份时 `last_run` 是空字典

运行：.venv/Scripts/python.exe tests/test_service.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.cancel import CancellationToken  # noqa: E402
from core.domain import DownloadJob, DownloadResult  # noqa: E402
from core.errors import NoneDataError  # noqa: E402
from core.ports import (  # noqa: E402
    BrowserPort,
    CancellationTokenPort,
    CallbackContext,
    DownloadObserver,
    FetcherPort,
    NullObserver,
)
from core.services import DownloadService, MODE_LABELS  # noqa: E402
from core.services.author_service import find_record_by_url  # noqa: E402
from core.services.download_service import MODE_DIRS, SELF_URL  # noqa: E402
from core.storage import ConfigDB  # noqa: E402

import core.services.download_service.authors as authors_mod  # noqa: E402
import core.services.download_service.collect as collect_mod  # noqa: E402
import core.services.download_service.pacing as pacing  # noqa: E402
from core.services.download_service import SSR_POLL_INTERVAL  # noqa: E402

from tests.testkit import check, section, summary  # noqa: E402


class _FastTime:
    """跳过服务层里的等待，测试跑得快一点。

    `monotonic` 必须跟 `sleep` 一起走：轮询等待是"先算 deadline、到点就放弃"，
    只把 sleep 变成空操作而时钟仍走真实时间的话，一条本该秒过的用例会真的空转
    到 deadline（而且每次空转都在读页面）。所以这里用一个自己走字的假时钟，
    `sleep(n)` 就把它往前推 n。`_await_front_page` 的轮询正是照这个测的。
    """

    def __init__(self) -> None:
        self._now = 0.0

    strftime = staticmethod(time.strftime)
    localtime = staticmethod(time.localtime)

    def monotonic(self) -> float:
        return self._now

    def sleep(self, seconds) -> None:
        self._now += seconds


pacing.time = _FastTime()  # type: ignore[assignment]


# ---------------- 假适配器 ----------------


class FakeBrowser(BrowserPort):
    def __init__(self, front_data: Optional[Dict[str, Any]] = None,
                 payloads: Optional[List[Dict[str, Any]]] = None) -> None:
        self.front_data = front_data if front_data is not None else {
            "user": {"user": {"nickname": "测试作者", "avatar300Url": "//p/a.jpeg",
                              "sec_uid": "MS4wLjABAAAA"}}
        }
        self.payloads: List[Dict[str, Any]] = payloads or []
        # 逐次排演的首页数据脚本：None 表示"这一页读不出东西"（验证压屏时就是
        # 这样）。给 `front_page_data()` 用，用完回落到 `front_data`。
        self.front_script: List[Optional[Dict[str, Any]]] = []
        # 逐轮排演的取数脚本：一格 None 表示"这一轮接口什么都没回来"
        # （撞见人机验证时就是这个样子），给了它才能测"空转 → 等验证 → 有数据"这条链。
        self.script: List[Optional[Dict[str, Any]]] = []
        self.visited: List[str] = []
        self.scrolls = 0
        self.listened: List[str] = []
        # 响应订阅开关的调用顺序：只读 SSR 的那两趟要摘掉，采集一条都不许动
        self.capture: List[str] = []
        self.ready = False
        self.cookie_calls = 0
        self.self_profile: Optional[Dict[str, str]] = None
        # 人机验证的探测脚本：每次调用消费一格，用完按"没有验证"（BrowserPort 的默认）
        self.captcha: List[bool] = []
        self.captcha_probes = 0
        # 断连排演（2026-10-08 实拍：批量检查到 24/120 驱动死了，剩余 96 位 0.2 秒刷完）：
        # `dead_at` 是**打开哪个地址时**连接死透（置位 `died`，此后每个调用都抛），
        # 重接成功 = 换了一个新驱动、只清 `died` 不再复发；`reconnect_ok` 是能否接回。
        self.died = False
        self.dead_at = ""
        self.reconnect_ok = True
        self.reconnects = 0
        # 按当前地址演 SSR：昵称与 sec_uid 跟着链接走，一份桩能对上多位主播
        self.per_url_front = False
        self.works = 40

    def ensure_ready(self) -> None:
        self.ready = True

    def goto(self, url: str, wait_keyword: str = "抖音", timeout: int = 30) -> None:
        if self.died:
            raise RuntimeError(
                "Page.goto: Connection closed while reading from the driver")
        if self.dead_at and url == self.dead_at:
            self.died = True
            raise RuntimeError(
                "Page.goto: Connection closed while reading from the driver")
        self.visited.append(url)

    def current_url(self) -> str:
        return self.visited[-1] if self.visited else ""

    def front_page_data(self) -> Optional[Dict[str, Any]]:
        if self.died:
            # 真驱动死了之后，读页面同样砸在断开的管道上 —— 错误口径与 goto 一致
            raise RuntimeError(
                "Page.wait_for_function: Connection closed while reading from the driver")
        if self.per_url_front:
            from core.url_parser import extract_sec_uid
            sec = extract_sec_uid(self.current_url() or "") or ""
            return {"user": {"user": {
                "nickname": f"主播{sec[-2:]}", "sec_uid": sec,
                "aweme_count": self.works}}}
        if self.front_script:
            return self.front_script.pop(0)
        return self.front_data

    def refresh_cookies(self, quiet: bool = False) -> int:
        self.cookie_calls += 1
        return 0

    def read_self_profile(self) -> Optional[Dict[str, str]]:
        return self.self_profile

    def take_responses(self, url_contains: str) -> List[Dict[str, Any]]:
        self.listened.append(url_contains)
        if self.script:
            item = self.script.pop(0)
            return [] if item is None else [item]
        if not self.payloads:
            return []
        return [self.payloads.pop(0)]

    def scroll(self, wait_seconds: int = 5) -> None:
        self.scrolls += 1

    def suspend_response_capture(self) -> None:
        self.capture.append("off")

    def resume_response_capture(self) -> None:
        self.capture.append("on")

    def is_alive(self) -> bool:
        return not self.died

    def reconnect(self) -> bool:
        self.reconnects += 1
        if self.reconnect_ok:
            # 新驱动、新连接：断连现场翻篇（`dead_at` 留着，再开那个地址仍会断，
            # 但服务层不会回头重开已判失败的那一位）
            self.died = False
        return self.reconnect_ok

    def detect_captcha(self) -> bool:
        self.captcha_probes += 1
        return self.captcha.pop(0) if self.captcha else False

    def home(self) -> None:
        pass

    def close(self) -> None:
        pass


class FakeFetcher(FetcherPort):
    """把下载任务记录下来，并在磁盘上留下一个占位文件。"""

    def __init__(self) -> None:
        self.jobs: List[DownloadJob] = []
        self.json_calls: List[str] = []
        self.api_payload: Dict[str, Any] = {}
        self.headers: Dict[str, str] = {}
        self.timeout = 60
        self.retries = 3
        self.chunk_size = 65536
        self.skip_existing = True

    def set_headers(self, headers: Dict[str, str]) -> None:
        self.headers.update(headers or {})

    def configure(self, timeout=None, retries=None, chunk_size=None,
                  skip_existing=None) -> None:
        if timeout is not None:
            self.timeout = timeout
        if retries is not None:
            self.retries = retries
        if chunk_size is not None:
            self.chunk_size = chunk_size
        if skip_existing is not None:
            self.skip_existing = skip_existing

    def download(self, job: DownloadJob, observer: Optional[DownloadObserver] = None,
                 slot: int = 0,
                 token: Optional[CancellationTokenPort] = None) -> DownloadResult:
        self.jobs.append(job)
        os.makedirs(os.path.dirname(job.dest) or ".", exist_ok=True)
        with open(job.dest, "wb") as handle:
            handle.write(b"0" * 4096)
        observer = observer or NullObserver()
        observer.on_start(slot, job, 4096)
        observer.on_progress(slot, 4096)
        result = DownloadResult(job=job, ok=True, size=4096)
        observer.on_finish(slot, result)
        return result

    def fetch_json(self, url: str, headers: Optional[Dict[str, str]] = None,
                   token: Optional[CancellationTokenPort] = None) -> Dict[str, Any]:
        self.json_calls.append(url)
        return self.api_payload


class PagedFetcher(FakeFetcher):
    """fetch_json 按调用次序回吐多页 —— 合集分页只有回吐不同页才测得出来。

    页用完之后回 `has_more: False`：万一推进保护失效，测试也只是"多跑几页"，
    不会把套件挂在死循环里。
    """

    def __init__(self, pages: List[Dict[str, Any]]) -> None:
        super().__init__()
        self.pages = pages

    def fetch_json(self, url: str, headers: Optional[Dict[str, str]] = None,
                   token: Optional[CancellationTokenPort] = None) -> Dict[str, Any]:
        self.json_calls.append(url)
        index = len(self.json_calls) - 1
        if index < len(self.pages):
            return self.pages[index]
        return payload([], has_more=False)


# ---------------- 测试数据 ----------------


def video_aweme(aweme_id: str = "1001", desc: str = "测试作品",
                nickname: str = "测试作者",
                create_time: int = 1700000000) -> Dict[str, Any]:
    """视频作品样本。

    nickname 单独作为参数：抖音改昵称后，接口返回的 aweme.author.nickname
    就是新的名字，测试要用它模拟「改名后新下载的作品」。
    """
    return {
        "aweme_id": aweme_id,
        "desc": desc,
        "create_time": create_time,
        "author": {"nickname": nickname, "sec_uid": "MS4wLjABAAAA"},
        "video": {
            "play_addr": {"url_list": [f"https://cdn.example.com/{aweme_id}.mp4"]},
            "width": 1080,
            "height": 1920,
            "ratio": "1080p",
            "cover": {"url_list": [f"https://cdn.example.com/{aweme_id}.jpeg"]},
        },
        "music": {"title": "背景音乐", "author": "某人",
                  "play_url": {"url_list": ["https://cdn.example.com/m.mp3"]}},
        "images": None,
    }


def image_aweme(aweme_id: str = "2001") -> Dict[str, Any]:
    return {
        "aweme_id": aweme_id,
        "desc": "图集作品",
        "create_time": 1700000001,
        "author": {"nickname": "测试作者", "sec_uid": "MS4wLjABAAAA"},
        "video": {},
        "images": [
            {"url_list": ["https://cdn.example.com/p1.jpeg"], "width": 720, "height": 1280},
            {"url_list": ["https://cdn.example.com/p2.jpeg"], "width": 720, "height": 1280},
        ],
        "music": {"title": "图集音乐", "author": "某人",
                  "play_url": {"url_list": ["https://cdn.example.com/im.mp3"]}},
    }


def payload(items: List[Dict[str, Any]], has_more: bool = False) -> Dict[str, Any]:
    return {"aweme_list": items, "has_more": has_more}


def author_front(sec_uid: str, nickname: str) -> Dict[str, Any]:
    """一份「这位主播」的 SSR 首页数据，供主页批量按地址分发。"""
    return {"user": {"user": {"nickname": nickname, "avatar300Url": "//p/a.jpeg",
                              "sec_uid": sec_uid}}}


class UrlFrontBrowser(FakeBrowser):
    """front_page_data 跟着当前地址走。

    默认的 FakeBrowser 对任何地址都回同一份首页数据，于是「一位主播解析失败、
    其余照常」这种批量里最要紧的行为根本测不出来 —— 主页批量必须要能
    逐位主播各自成败。
    """

    def __init__(self, fronts: Dict[str, Dict[str, Any]],
                 payloads: Optional[List[Dict[str, Any]]] = None) -> None:
        super().__init__(payloads=payloads)
        self.fronts = fronts

    def front_page_data(self) -> Optional[Dict[str, Any]]:
        return self.fronts.get(self.current_url(), self.front_data)


class RedirectBrowser(UrlFrontBrowser):
    """goto 之后浏览器停在**展开后的长链**上——短链在真机就是这个形状。

    FakeBrowser 的 `current_url()` 原样回吐输入地址，短链展开这一环就测不到：
    清单里存的是哪一份地址、失败标记反查不反得到，都取决于跳完之后的当前地址。
    """

    def __init__(self, fronts: Dict[str, Dict[str, Any]], expanded: str,
                 payloads: Optional[List[Dict[str, Any]]] = None) -> None:
        super().__init__(fronts, payloads)
        self.expanded = expanded

    def goto(self, url: str, *args: Any, **kwargs: Any) -> None:
        super().goto(url, *args, **kwargs)
        self.visited[-1] = self.expanded


def make_service(tmp: Path, browser: FakeBrowser, fetcher: FakeFetcher,
                 ask_text: str = "", progress: Optional[List] = None,
                 steps: Optional[List] = None,
                 states: Optional[List] = None,
                 notices: Optional[List] = None,
                 token: Optional[CancellationToken] = None,
                 state_details: Optional[List] = None) -> DownloadService:
    db = ConfigDB(tmp / "test.db")
    db.init_schema()
    db.save_download_settings(save_dir=str(tmp / "video"), thread_count=3)
    logs: List[str] = []

    # states 只记状态名（老用法）；state_details 记 (状态, 说明) 二元组，
    # 用来验「收尾播报用的标题是哪一份词表」（D142）。两者都可单独用。
    def on_state(state: str, detail: str = "") -> None:
        if states is not None:
            states.append(state)
        if state_details is not None:
            state_details.append((state, detail))

    ctx = CallbackContext(
        on_log=lambda m, l: logs.append(m),
        on_ask=lambda p: ask_text,
        on_state=(on_state if states is not None or state_details is not None
                  else None),
        on_progress=(lambda c, t, m: progress.append((c, t))) if progress is not None else None,
        on_step=(lambda c, t, m: steps.append((c, t, m))) if steps is not None else None,
        on_notice=(lambda t, b: notices.append((t, b))) if notices is not None else None,
    )
    # token 显式传入：停止用例要让"假下载器"与"下载池"取消的是同一枚令牌
    service = DownloadService(browser=browser, fetcher=fetcher, db=db, context=ctx,
                              token=token)
    service._logs = logs  # type: ignore[attr-defined]
    return service


# ---------------- 测试 ----------------


def test_home() -> None:
    section("[1] 主页作品")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[payload([video_aweme()])])
        fetcher = FakeFetcher()
        states: List[str] = []
        service = make_service(tmp, browser, fetcher, states=states)

        stats = service.download_home("https://www.douyin.com/user/MS4wLjABAAAA")

        # 界面顶栏那条流水线（StatusPipeline）靠这两个状态把束流从"内核 → 浏览器"
        # 挪到"浏览器 → 落盘"。`downloading` 以前内核一次都没发过（只有测试桩在发），
        # 于是"落盘"那一段从来没亮过（N37 的第二次）。
        check("采集与下载两个阶段各自报了状态（顶栏流水线靠它们翻段）",
              "collecting" in states and "downloading" in states
              and states.index("downloading") > states.index("collecting"),
              str(states))
        check("访问了主页链接", browser.visited and "user/MS4wLjABAAAA" in browser.visited[0])
        check("监听主页接口", browser.listened == ["/aweme/v1/web/aweme/post/"],
              str(browser.listened))
        check("下载了 1 个视频", stats.success == 1, str(stats.as_dict()))
        check("文件落在 主页/测试作者", fetcher.jobs and "主页" in fetcher.jobs[0].dest
              and "测试作者" in fetcher.jobs[0].dest, fetcher.jobs[0].dest if fetcher.jobs else "")
        name = os.path.basename(fetcher.jobs[0].dest) if fetcher.jobs else ""
        check("文件名符合模板 %authorName_%desc_%id", name == "测试作者_测试作品_1001.mp4", name)
        check("文件真实写入", os.path.exists(fetcher.jobs[0].dest))
        service.close()
        service.db.close()


def test_share_text() -> None:
    section("[2] 粘贴整段分享文案")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[payload([video_aweme()])])
        fetcher = FakeFetcher()
        share = "长按复制此条消息，打开抖音搜索，查看TA的更多作品。 https://v.douyin.com/Arg0O9617Rg/"
        service = make_service(tmp, browser, fetcher, ask_text=share)
        service.download_home()
        check("从文案中提取出链接",
              browser.visited and browser.visited[0] == "https://v.douyin.com/Arg0O9617Rg/",
              str(browser.visited))
        service.close()
        service.db.close()


def test_cli_share_text() -> None:
    section("[2b] 命令行 --url 直接传整段分享文案")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[payload([video_aweme()])])
        fetcher = FakeFetcher()
        share = "长按复制此条消息，打开抖音搜索，查看TA的更多作品。 https://v.douyin.com/Arg0O9617Rg/"
        service = make_service(tmp, browser, fetcher)

        # 关键：url 是显式传入的（等价于 python main.py home --url <文案>）
        service.download_home(share)
        check("命令行传入的文案也被提取",
              browser.visited and browser.visited[0] == "https://v.douyin.com/Arg0O9617Rg/",
              str(browser.visited))
        check("没有把中文当 URL 传给浏览器",
              browser.visited and "抖音" not in browser.visited[0],
              browser.visited[0] if browser.visited else "")

        # 合集同样走识别
        browser2 = FakeBrowser(
            payloads=[payload([video_aweme()])],
            front_data={
                "aweme": {"detail": {
                    "mixInfo": {"mixId": "7123456", "mixName": "我的合集"},
                    "author": {"nickname": "合集作者"},
                }}
            },
        )
        service2 = make_service(tmp, browser2, FakeFetcher())
        service2.download_collection("复制此链接 https://www.douyin.com/collection/7123456 打开")
        check("合集文案也被提取",
              browser2.visited and browser2.visited[0] == "https://www.douyin.com/collection/7123456",
              str(browser2.visited))
        service2.close()
        service2.db.close()

        # 纯 URL 原样透传，不改动
        browser3 = FakeBrowser(payloads=[payload([video_aweme()])])
        service3 = make_service(tmp, browser3, FakeFetcher())
        service3.download_home("https://www.douyin.com/user/MS4wLjABAAAA")
        check("纯 URL 原样使用",
              browser3.visited and browser3.visited[0] == "https://www.douyin.com/user/MS4wLjABAAAA",
              str(browser3.visited))
        service3.close()
        service3.db.close()

        # 无链接时明确报错，而不是把中文丢给浏览器
        browser4 = FakeBrowser(payloads=[payload([video_aweme()])])
        service4 = make_service(tmp, browser4, FakeFetcher())
        raised = False
        try:
            service4.download_home("随便打几个字")
        except NoneDataError:
            raised = True
        check("无链接时抛 NoneDataError", raised)
        check("无链接时不启动浏览器", not browser4.ready, "浏览器被启动了")
        service4.close()
        service4.db.close()

        service.close()
        service.db.close()


def test_like() -> None:
    section("[3] 喜欢列表")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[payload([video_aweme("1002", "喜欢的作品")])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        service.download_like("https://www.douyin.com/user/MS4wLjABAAAA")
        check("跳转到喜欢页", any("showTab=like" in u for u in browser.visited),
              str(browser.visited))
        check("监听喜欢接口", browser.listened == ["/aweme/v1/web/aweme/favorite/"],
              str(browser.listened))
        check("目录是 喜欢/测试作者", fetcher.jobs and "喜欢" in fetcher.jobs[0].dest,
              fetcher.jobs[0].dest if fetcher.jobs else "")
        service.close()
        service.db.close()


def test_collection() -> None:
    section("[4] 合集")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        front = {
            "aweme": {"detail": {
                "authorInfo": {"nickname": "合集作者"},
                "mixInfo": {"mixId": "7123456", "mixName": "我的合集"},
            }}
        }
        browser = FakeBrowser(front_data=front)
        fetcher = FakeFetcher()
        fetcher.api_payload = payload([video_aweme("3001", "合集作品")])
        service = make_service(tmp, browser, fetcher)
        service.download_collection("https://www.douyin.com/collection/7123456")
        check("调用了合集接口", any("mix_id=7123456" in u for u in fetcher.json_calls),
              str(fetcher.json_calls))
        check("目录是 合集/合集作者/我的合集",
              fetcher.jobs and os.path.join("合集", "合集作者", "我的合集") in fetcher.jobs[0].dest,
              fetcher.jobs[0].dest if fetcher.jobs else "")
        service.close()
        service.db.close()


COLLECTION_FRONT = {
    "aweme": {"detail": {
        "authorInfo": {"nickname": "合集作者"},
        "mixInfo": {"mixId": "7123456", "mixName": "我的合集"},
    }}
}


def collection_page(aweme_id: str, has_more: bool,
                    cursor: Any = None) -> Dict[str, Any]:
    """一页合集接口响应。cursor 传 None 表示接口**没带**这个字段。"""
    page = payload([video_aweme(aweme_id, f"合集作品 {aweme_id}")], has_more=has_more)
    if cursor is not None:
        page["cursor"] = cursor
    return page


def run_collection(pages: List[Dict[str, Any]],
                   cap: Optional[int] = None) -> Dict[str, Any]:
    """跑一次合集采集，回吐接口调用次序、日志与任务数。cap 把页数上限调小。"""
    with tempfile.TemporaryDirectory() as raw:
        browser = FakeBrowser(front_data=COLLECTION_FRONT)
        fetcher = PagedFetcher(pages)
        service = make_service(Path(raw), browser, fetcher)
        real_cap = collect_mod.MAX_COLLECTION_PAGES
        if cap is not None:
            collect_mod.MAX_COLLECTION_PAGES = cap
        try:
            service.download_collection("https://www.douyin.com/collection/7123456")
        finally:
            collect_mod.MAX_COLLECTION_PAGES = real_cap
            service.close()
            service.db.close()
        return {"calls": list(fetcher.json_calls), "logs": list(service._logs),
                "jobs": len(fetcher.jobs)}


def test_collection_paging() -> None:
    """合集分页的推进保护（P2）：接口说还有下一页，游标必须真的换一个值。

    老写法是 `cursor = payload.get("cursor") or cursor` —— 接口回 has_more=true
    却不给新游标（或给了同一个）时就是原地踏步：任务不报错、不结束，一遍遍重下
    同一批作品，直到用户手动点停止。四种坏形状各测一条，再加页数兜底。
    """
    section("[4b] 合集分页推进保护")

    out = run_collection([collection_page("3101", True, 10),
                          collection_page("3102", False)])
    check("游标推进时继续翻下一页", len(out["calls"]) == 2, str(out["calls"]))
    check("第一页从 cursor=0 开始", "cursor=0" in out["calls"][0], out["calls"][0])
    check("第二页用上接口回的游标", "cursor=10" in out["calls"][1], out["calls"][1])

    # 数字游标换成字符串也算推进：抖音这几个字段类型不稳，别把"变了但换了类型"
    # 误判成原地踏步，那样会把正常的合集在第 1 页就掐掉。
    out = run_collection([collection_page("3111", True, "20"),
                          collection_page("3112", False)])
    check("字符串游标也算推进", len(out["calls"]) == 2 and "cursor=20" in out["calls"][1],
          str(out["calls"]))

    out = run_collection([collection_page("3121", True, 0)])
    check("游标没变时当场停止", len(out["calls"]) == 1, str(out["calls"]))
    check("游标没变要说清楚原因",
          any("没推进翻页游标" in line for line in out["logs"]), str(out["logs"][-2:]))

    out = run_collection([payload([video_aweme("3131", "合集作品")], has_more=True)])
    check("接口不带游标时当场停止", len(out["calls"]) == 1, str(out["calls"]))
    check("接口不带游标也要说清楚",
          any("没推进翻页游标" in line for line in out["logs"]), str(out["logs"][-2:]))

    # 兜底：游标来回晃（0→1→0→1…）时单靠"变了吗"拦不住，得有页数上限。
    pages = [collection_page(f"32{i:02d}", True, i % 2) for i in range(1, 8)]
    out = run_collection(pages, cap=3)
    check("翻页到上限就停", len(out["calls"]) == 3, str(out["calls"]))
    check("到上限要说出来", any("已到上限" in line for line in out["logs"]),
          str(out["logs"][-2:]))


def test_favorite() -> None:
    section("[5] 收藏")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[payload([video_aweme("4001", "收藏作品")])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        service.download_favorite()
        check("访问收藏页", any("showTab=favorite_collection" in u for u in browser.visited),
              str(browser.visited))
        check("监听收藏接口", browser.listened == ["/aweme/v1/web/aweme/listcollection/"],
              str(browser.listened))
        check("目录是 收藏/测试作者", fetcher.jobs and "收藏" in fetcher.jobs[0].dest,
              fetcher.jobs[0].dest if fetcher.jobs else "")
        service.close()
        service.db.close()


def test_batch() -> None:
    section("[6] 批量下载")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[payload([video_aweme("5001", "批量A")]),
                                        payload([video_aweme("5002", "批量B")])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        db = service.db
        db.add_download_item("home", "https://v.douyin.com/AAA/", "作者A")
        db.add_download_item("like", "https://v.douyin.com/BBB/", "作者B")
        db.mark_download_error("https://v.douyin.com/AAA/", "历史错误")

        service.download_batch()

        check("两个地址都被访问", len(browser.visited) >= 2, str(browser.visited))
        check("监听了两个不同接口",
              "/aweme/v1/web/aweme/post/" in browser.listened
              and "/aweme/v1/web/aweme/favorite/" in browser.listened,
              str(browser.listened))
        check("下载了 2 个作品", service.stats.success == 2, str(service.stats.as_dict()))
        items = {i["url"]: i for i in db.get_download_list()}
        check("成功项的错误标记被清除",
              items["https://v.douyin.com/AAA/"]["last_error"] is None,
              str(items["https://v.douyin.com/AAA/"]))
        service.close()
        service.db.close()


def test_batch_error_mark() -> None:
    section("[7] 批量中的错误标记")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(front_data={"_error": "用户不存在"}, payloads=[])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        url = "https://v.douyin.com/BAD/"
        service.db.add_download_item("home", url, "坏地址")
        service.download_batch()
        items = {i["url"]: i for i in service.db.get_download_list()}
        check("失败地址被写入 last_error",
              items[url]["last_error"] == "用户不存在", str(items[url]))
        service.close()
        service.db.close()


def test_cancel() -> None:
    section("[8] 停止令牌")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[payload([video_aweme()])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        service.token.cancel("测试停止")
        service.download_home("https://www.douyin.com/user/MS4wLjABAAAA")
        check("停止后没有发起下载", len(fetcher.jobs) == 0, f"发起了 {len(fetcher.jobs)} 个")
        check("没有滚动页面", browser.scrolls == 0)
        service.close()
        service.db.close()


def test_no_data() -> None:
    section("[9] 连续无数据应抛出 NoneDataError")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        raised = False
        try:
            service.download_home("https://www.douyin.com/user/MS4wLjABAAAA")
        except NoneDataError:
            raised = True
        check("抛出 NoneDataError", raised)
        # 探测 6 次、其中前 5 次各滚动一次，第 6 次判定超限后直接放弃
        check("探测 6 次、滚动 5 次后放弃", browser.scrolls == 5, f"滚动 {browser.scrolls} 次")
        service.close()
        service.db.close()


def test_captcha_wait() -> None:
    section("[9b] 采集撞见人机验证：报出状态、等人解、解完继续")
    url = "https://www.douyin.com/user/MS4wLjABAAAA"
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        # 第一轮空转（页面上压着验证），验证解开的下一轮数据才回来
        browser = FakeBrowser()
        browser.script = [None, payload([video_aweme()])]
        browser.captcha = [True, False]
        fetcher = FakeFetcher()
        states: List[str] = []
        service = make_service(tmp, browser, fetcher, states=states)
        service.download_home(url)
        check("撞见验证时报出 waiting_captcha（界面据此把内嵌浏览器推出来）",
              "waiting_captcha" in states, str(states))
        check("验证过后状态翻回 collecting，那颗黄点自己就灭了",
              "collecting" in states[states.index("waiting_captcha") + 1:], str(states))
        check("验证挡住的那轮不算空转，任务照旧把作品下下来",
              len(fetcher.jobs) == 1, f"下了 {len(fetcher.jobs)} 个")
        check("验证解开会落一句给人的话",
              any("验证已通过" in m for m in service._logs), str(service._logs)[-200:])
        service.close()
        service.db.close()

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        # 一直解不过去：等到超时后按老路走（记空转 → 超限报错），不把任务永远挂住
        browser = FakeBrowser(payloads=[])
        browser.captcha = [True] * 500
        fetcher = FakeFetcher()
        states = []
        service = make_service(tmp, browser, fetcher, states=states)
        raised = False
        err_text = ""
        try:
            service.download_home(url)
        except NoneDataError as exc:
            raised = "验证" in str(exc) or "风控" in str(exc)
            err_text = str(exc)
        check("一直解不过去最终仍按无数据结束（不会永远等在验证上）", raised)
        check("报错文案指向内嵌浏览器（用户知道去哪儿看一眼）",
              "浏览器" in err_text, err_text[:160])
        check("超时会落一句日志",
              any("等待验证超时" in m for m in service._logs), str(service._logs)[-200:])
        check("没检测到验证时一次探测都不多做（默认桩不吃预算）",
              FakeBrowser(payloads=[]).detect_captcha() is False)
        service.close()
        service.db.close()


def test_captcha_page_load() -> None:
    section("[9c] 验证压在**刚打开的页面**上：探测、弹出浏览器、解过重开一次")
    # D111 的探测原来只挂在采集循环的空轮上，而真机的验证多在初始加载：
    # 首页读不出 → 直接判"解析失败"，循环从未进入，浏览器永远不弹。
    # 这一节把三条初始路径各钉一颗桩：主页采集、检测更新、单条作品。
    url = "https://www.douyin.com/user/MS4wLjABAAAA"
    valid_front = {"user": {"user": {"nickname": "测试作者", "avatar300Url": "//p/a.jpeg",
                                     "sec_uid": "MS4wLjABAAAA"}}}

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        # 主页采集：第一屏读不出（验证压屏），解开后重开这一页数据就在
        browser = FakeBrowser(payloads=[payload([video_aweme()])])
        browser.front_script = [None, valid_front]
        browser.captcha = [True, False]
        fetcher = FakeFetcher()
        states: List[str] = []
        service = make_service(tmp, browser, fetcher, states=states)
        service.download_home(url)
        check("验证期间报出 waiting_captcha（面板在这一刻弹出，不是解完才弹）",
              "waiting_captcha" in states, str(states))
        check("解开后同一个链接重开了一次", browser.visited.count(url) == 2,
              str(browser.visited))
        check("任务照常完成，不下成 0 条", len(fetcher.jobs) == 1,
              f"下了 {len(fetcher.jobs)} 个")
        service.close()
        service.db.close()

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        # 检测更新/建档走 `_await_front_page` 的轮询：真机上验证不解，每轮轮询
        # 都读不出。桩照这个形状做——`detect_captcha` 一报 False 就视为解开，
        # 解开之前首页一律回 None。同时钉住"弹浏览器的时机在验证当口"：
        # 探测 True 的下一行就是状态，不是解完才弹。
        browser = FakeBrowser(payloads=[])
        browser.captcha = [True, False]

        def scripted_detect():
            browser.captcha_probes += 1
            v = browser.captcha.pop(0) if browser.captcha else False
            if not v:
                browser.solved = True   # 探测回 False 即"墙已经拆了"，页面能读了
            return v

        browser.solved = False
        browser.detect_captcha = scripted_detect  # type: ignore[method-assign]

        def front_until_solved():
            return None if not browser.solved else valid_front

        browser.front_page_data = front_until_solved
        fetcher = FakeFetcher()
        states = []
        service = make_service(tmp, browser, fetcher, states=states)
        service.register_author(url)
        check("检测/建档路径也认验证：waiting_captcha 报了出来",
              "waiting_captcha" in states, str(states))
        check("验证解开后重开页面，档案建出来了",
              bool(service.db.get_author_by_sec_uid("MS4wLjABAAAA")),
              str(service.db.get_authors()))
        service.close()
        service.db.close()

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        # 单条作品：首轮 SSR 与详情接口都回不来时先问一句是不是验证，再判
        # "链接失效"。详情按访问次数分档：重开这一页之后才把数据送上来。
        browser = FakeBrowser(front_data={"app": {"user": {"isLogin": True}}})
        browser.captcha = [True, False]
        saved = browser.take_responses

        def scripted_take_responses(path: str):
            if len(browser.visited) <= 1:
                browser.listened.append(path)
                return []
            return saved(path)

        browser.take_responses = scripted_take_responses  # type: ignore[method-assign]
        browser.payloads = [single_detail_payload(video_aweme("7001", "单条作品"))]
        fetcher = FakeFetcher()
        states = []
        service = make_service(tmp, browser, fetcher, states=states)
        stats = service.download_single("https://www.douyin.com/video/7001")
        check("单条作品撞见验证同样弹出浏览器",
              "waiting_captcha" in states, str(states))
        check("验证解开后这条下得下来", stats.success == 1, str(stats.as_dict()))
        service.close()
        service.db.close()

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        # 没验证时的成本账：探测只在不多做（False 即回落原失败出口），
        # 且失败日志要留下"页面实际停在"，给签名没命中的下次留出证据
        browser = FakeBrowser(front_data={}, payloads=[])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        service.download_home(url)
        check("无验证时不重试、不多探（一次探测即判失败）",
              browser.captcha_probes == 1, f"探测了 {browser.captcha_probes} 次")
        check("失败日志带上当时的页面地址",
              any("页面实际停在" in m for m in service._logs),
              str(service._logs)[-200:])
        service.close()
        service.db.close()


def test_image_album() -> None:
    section("[10] 图集作品")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[payload([image_aweme()])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        service.db.save_download_settings(image_music_download=1, image_desc_download=1)
        service.download_home("https://www.douyin.com/user/MS4wLjABAAAA")
        dests = [j.dest for j in fetcher.jobs]
        check("下载了 2 张图片", len([d for d in dests if d.endswith(".jpeg")]) == 2,
              str(dests))
        check("图片放在图集子目录", any("测试作者_图集作品_2001" in d for d in dests), str(dests))
        check("下载了图集音乐", any(d.endswith(".mp3") for d in dests), str(dests))
        album_dir = os.path.dirname(dests[0])
        desc_file = os.path.join(album_dir, "测试作者_图集作品_2001.txt")
        check("写入了图集描述 txt", os.path.exists(desc_file), desc_file)
        service.close()
        service.db.close()


def test_codec_choice() -> None:
    section("[11] 编码选择：最佳画质只看分辨率与码率，不再避开 HEVC")
    from core.domain import MediaItem

    def hevc_aweme() -> Dict[str, Any]:
        """同一分辨率给 H.264 / H.265 两路的样本（is_bytevc1=1 是 HEVC）。"""
        base = video_aweme()
        base["video"]["bit_rate"] = [
            {"bit_rate": 2_100_000, "is_bytevc1": 1,
             "play_addr": {"url_list": ["https://cdn.example.com/hevc.mp4"],
                           "width": 1080, "height": 1920}},
            {"bit_rate": 1_900_000, "is_bytevc1": 0,
             "play_addr": {"url_list": ["https://cdn.example.com/h264.mp4"],
                           "width": 1080, "height": 1920}},
        ]
        return base

    # 新策略：同分辨率取码率最高那一路，编码不参与判断。
    item = MediaItem.from_aweme(hevc_aweme(), best_quality=True)
    check("同分辨率取最高码率（HEVC 也收）",
          item.video_url.endswith("hevc.mp4"), item.video_url)

    # 关键回归锁：4K 只有 HEVC、1080 有 H.264 时要拿到 4K。老 prefer_h264
    # 会先把 H.264 从 bit_rate 池里筛出来再比 height，结果 HEVC-only 的 4K
    # 被整条丢掉——就是最初「采不到 4K」的根因。
    def hevc_only_4k_aweme() -> Dict[str, Any]:
        base = video_aweme()
        base["video"]["bit_rate"] = [
            {"bit_rate": 6_000_000, "is_bytevc1": 1,
             "play_addr": {"url_list": ["https://cdn.example.com/hevc_4k.mp4"],
                           "width": 2160, "height": 3840}},
            {"bit_rate": 1_900_000, "is_bytevc1": 0,
             "play_addr": {"url_list": ["https://cdn.example.com/h264_1080.mp4"],
                           "width": 1080, "height": 1920}},
        ]
        return base

    item = MediaItem.from_aweme(hevc_only_4k_aweme(), best_quality=True)
    check("4K HEVC 胜过 1080 H.264（不再避开编码）",
          item.video_url.endswith("hevc_4k.mp4") and item.height == 3840,
          f"{item.video_url} {item.width}x{item.height}")

    only_hevc = video_aweme()
    only_hevc["video"]["bit_rate"] = [
        {"bit_rate": 2_100_000, "is_bytevc1": 1,
         "play_addr": {"url_list": ["https://cdn.example.com/hevc.mp4"],
                       "width": 1080, "height": 1920}},
    ]
    item = MediaItem.from_aweme(only_hevc, best_quality=True)
    check("只有 HEVC 一路时照常下载", item.video_url.endswith("hevc.mp4"), item.video_url)

    no_flag = video_aweme()
    no_flag["video"]["bit_rate"] = [
        {"bit_rate": 2_100_000,
         "play_addr": {"url_list": ["https://cdn.example.com/mystery.mp4"],
                       "width": 1080, "height": 1920}},
    ]
    item = MediaItem.from_aweme(no_flag, best_quality=True)
    check("字段缺席时不丢源", item.video_url.endswith("mystery.mp4"), item.video_url)

    weird = video_aweme()
    weird["video"]["bit_rate"] = [
        {"bit_rate": "2100000", "play_addr": {"url_list": ["https://cdn.example.com/a.mp4"],
                                              "width": "1080", "height": None}},
        {"bit_rate": None, "play_addr": {"url_list": ["https://cdn.example.com/b.mp4"],
                                         "width": 720, "height": "1280"}},
    ]
    item = MediaItem.from_aweme(weird, best_quality=True)
    check("height/bit_rate 为 None 或字符串时不抛错且安全归零",
          item.video_url.endswith("b.mp4") and item.height == 1280,
          f"{item.video_url} {item.width}x{item.height}")


def test_min_file_size_threshold() -> None:
    """min_file_size_kb 的设置范围下界是 0，含义是"关掉这个阈值"。

    作业侧以前写 `or 1`：用户存 0，取出来又被顶回 1KB —— 设置项写着可以关，
    实际关不掉（下载池那边 downloader.py 用的是 `or 0`，两边不一致）。
    """
    section("[11b] 异常阈值：0 是关掉，不是 1KB")
    for kb, want in ((None, 1024), (0, 0), (5, 5 * 1024)):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            fetcher = FakeFetcher()
            service = make_service(tmp, FakeBrowser(
                payloads=[payload([video_aweme()])]), fetcher)
            try:
                if kb is not None:
                    service.db.save_download_settings(min_file_size_kb=kb)
                    service.apply_settings()
                service.download_home("https://www.douyin.com/user/MS4wLjABAAAA")
                got = fetcher.jobs[0].min_size if fetcher.jobs else None
                check(f"min_file_size_kb={'默认' if kb is None else kb} "
                      f"传给作业的是 {want}B", got == want, f"{got} vs {want}")
            finally:
                service.close()
                service.db.close()


def test_collect_authors() -> None:
    section("[12] 主页批量：逐个采集清单里的主播")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url_a = "https://www.douyin.com/user/MS4wLjABAAAA_a"
        url_b = "https://www.douyin.com/user/MS4wLjABAAAA_b"
        url_off = "https://www.douyin.com/user/MS4wLjABAAAA_off"
        browser = UrlFrontBrowser(
            {url_a: author_front("MS4wLjABAAAA_a", "主播甲"),
             url_b: author_front("MS4wLjABAAAA_b", "主播乙"),
             url_off: author_front("MS4wLjABAAAA_off", "停用的主播")},
            payloads=[payload([video_aweme("6001", "甲的作品", "主播甲")]),
                      payload([video_aweme("6002", "乙的作品", "主播乙")])])
        fetcher = FakeFetcher()
        progress: List = []
        steps: List = []
        service = make_service(tmp, browser, fetcher, progress=progress, steps=steps)
        db = service.db
        for sec, name, url in (("MS4wLjABAAAA_a", "主播甲", url_a),
                               ("MS4wLjABAAAA_b", "主播乙", url_b),
                               ("MS4wLjABAAAA_off", "停用的主播", url_off)):
            record = db.upsert_author(sec, name, folder_name=name,
                                      homepage_url=url, canonical_url=url)
            if name == "停用的主播":
                db.set_author_enabled(record["id"], False)

        service.download_authors()

        check("两位启用主播各自被访问", url_a in browser.visited and url_b in browser.visited,
              str(browser.visited))
        check("停用的主播不进批量", url_off not in browser.visited, str(browser.visited))
        check("下载了 2 个作品", service.stats.success == 2, str(service.stats.as_dict()))
        # 两条通道各说各的：progress 只报"第几位主播"，文件级的走到 step 那根条子上。
        # 合成一条时后发的会把先发的盖掉，界面上就只剩一根会跳的条子。
        check("按主播报总进度 1/2、2/2", progress == [(1, 2), (2, 2)], str(progress))
        batch_steps = [s for s in steps if s[2] == "本批下载"]
        check("文件级进度走 step 通道，每段各 1/1",
              batch_steps == [(1, 1, "本批下载")] * 2, str(steps))
        service.close()
        service.db.close()


def test_collect_authors_partial_failure() -> None:
    section("[13] 主页批量的容错")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url_bad = "https://www.douyin.com/user/MS4wLjABAAAA_bad"
        url_ok = "https://www.douyin.com/user/MS4wLjABAAAA_ok"
        browser = UrlFrontBrowser(
            {url_bad: {"_error": "用户不存在"},
             url_ok: author_front("MS4wLjABAAAA_ok", "正常主播")},
            payloads=[payload([video_aweme("6101", "正常作品", "正常主播")])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        db = service.db
        # 一位首页就报错、一位正常，还有一位连链接都没有（早先建档失败的行）
        bad = db.upsert_author("MS4wLjABAAAA_bad", "坏主播", folder_name="坏主播",
                               homepage_url=url_bad, canonical_url=url_bad)
        ok = db.upsert_author("MS4wLjABAAAA_ok", "正常主播", folder_name="正常主播",
                              homepage_url=url_ok, canonical_url=url_ok)
        empty = db.upsert_author("MS4wLjABAAAA_x", "没链接的主播", folder_name="没链接的主播")
        db.mark_author_error(bad["id"], "上一次的错误")
        db.mark_author_error(ok["id"], "上一次的错误")

        service.download_authors()

        check("一位失败不打断整批", url_ok in browser.visited, str(browser.visited))
        check("失败主播写入本次错误",
              db.get_author(bad["id"])["last_error"] == "用户不存在",
              str(db.get_author(bad["id"])["last_error"]))
        check("成功主播的错误标记被清除",
              not db.get_author(ok["id"])["last_error"],
              str(db.get_author(ok["id"])["last_error"]))
        check("没链接的主播被跳过、不报错也不建档",
              not db.get_author(empty["id"])["last_error"],
              str(db.get_author(empty["id"])["last_error"]))
        check("跳过没链接的那位后仍只下到 1 个作品", service.stats.success == 1,
              str(service.stats.as_dict()))
        service.close()
        service.db.close()


def test_abort_task_commits_downloaded_count() -> None:
    section("[13b] 中途异常中止：已成功下载的作品仍计入 downloaded_count，不覆盖其它统计")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA"
        browser = FakeBrowser(payloads=[payload([video_aweme("6301", "abort work", "测试作者")])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        db = service.db

        original_collect = service._collect_downloaded

        def collect_then_fail(results):
            original_collect(results)
            raise RuntimeError("模拟下载完一批后中途异常")

        service._collect_downloaded = collect_then_fail  # type: ignore[method-assign]
        raised = ""
        try:
            service.download_home(url)
        except RuntimeError as exc:
            raised = str(exc)

        author = db.get_author_by_sec_uid("MS4wLjABAAAA")
        check("异常原样抛出", "模拟下载完一批后中途异常" in raised, raised)
        check("已成功落盘的作品计入 downloaded_count",
              bool(author) and author["downloaded_count"] == 1,
              str(author and author["downloaded_count"]))
        check("中止不覆盖 video_count / image_count / last_collect_at",
              bool(author) and author["video_count"] == 0 and author["image_count"] == 0
              and author["last_collect_at"] is None,
              str(author and (author["video_count"], author["image_count"],
                              author["last_collect_at"])))
        runs = db.get_task_runs(limit=5)
        check("任务历史仍落 failed", bool(runs) and runs[0]["status"] == "failed",
              str(runs[:1])[:200])
        check("下载记录已写入", db.download_record_count() == 1,
              str(db.download_record_count()))
        service.close()
        service.db.close()


def test_collect_authors_cancel() -> None:
    section("[14] 主页批量的停止")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA_a"
        browser = UrlFrontBrowser({url: author_front("MS4wLjABAAAA_a", "主播甲")},
                                  payloads=[payload([video_aweme("6201", "甲的作品")])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        service.db.upsert_author("MS4wLjABAAAA_a", "主播甲", folder_name="主播甲",
                                 homepage_url=url, canonical_url=url)
        service.token.cancel("测试停止")
        service.download_authors()
        check("停止信号在位时一位都不采集", not browser.visited, str(browser.visited))
        check("停止后没有发起下载", not fetcher.jobs, str(fetcher.jobs))
        service.close()
        service.db.close()


def summary_of(logs: List[str]) -> Dict[str, int]:
    """把收尾那几行 `* 键：值` 读成字典；只认整数行（总流量是格式化过的，跳过）。"""
    out: Dict[str, int] = {}
    for line in logs:
        if not line.startswith("* "):
            continue
        key, _, value = line[2:].partition("：")
        if value.strip().isdigit():
            out[key] = int(value)
    return out


def test_run_summary() -> None:
    section("[15] 收尾汇总：报的是本次任务的量")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA"
        # 同一个作品喂两次：第二次应当整条命中下载记录被跳过，一个文件都不下
        browser = FakeBrowser(payloads=[payload([video_aweme("7001", "第一条")]),
                                        payload([video_aweme("7001", "第一条")])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)

        service.download_home(url)
        first = summary_of(service._logs)
        check("首跑汇总：本次下到 1 个文件", first.get("成功下载") == 1, str(first))
        check("首跑汇总：没有跳过", first.get("跳过已存在") == 0, str(first))

        service._logs.clear()
        service.download_home(url)
        second = summary_of(service._logs)
        check("二跑汇总：作品级跳过要报出来，不是 0",
              second.get("跳过已存在") == 1, str(second))
        check("二跑汇总：不把首跑的量重复算进来",
              second.get("成功下载") == 0, str(second))
        check("二跑汇总：文件总数同样只算本次",
              second.get("文件总数") == 0, str(second))
        check("二跑确实没再下文件", len(fetcher.jobs) == 1, str(fetcher.jobs))
        service.close()
        service.db.close()


def new_author_front(sec_uid: str = "MS4wLjABAAAA_new",
                     nickname: str = "新主播") -> Dict[str, Any]:
    """带作品数的主页 SSR：只建档这条路要认出身份 + 总数。"""
    return {"user": {"user": {"nickname": nickname, "sec_uid": sec_uid,
                              "avatar300Url": "//p.example.com/a.jpeg",
                              "aweme_count": 37}}}


def test_register_author() -> None:
    section("[16] 只加入主页清单：建了档，但一条作品都不采")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA_new"
        # payloads 里特意放一个作品：走了采集循环就会被下下来，正好用来证明没走
        browser = FakeBrowser(front_data=new_author_front(),
                              payloads=[payload([video_aweme("8001", "不该被下的作品")])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        db = service.db

        service.register_author(url)
        record = db.get_author_by_sec_uid("MS4wLjABAAAA_new")

        check("认出主播并建档", bool(record) and record["nickname"] == "新主播", str(record))
        check("主页链接存进档案", bool(record) and record["homepage_url"] == url,
              str(record and record["homepage_url"]))
        check("作品数从首页取到", bool(record) and record["total_works"] == 37,
              str(record and record["total_works"]))
        check("新档案默认启用，之后「采集全部」会带上", bool(record) and record["enabled"] == 1,
              str(record and record["enabled"]))
        check("没滚动、没向接口要过作品数据",
              not browser.listened and browser.scrolls == 0,
              f"{browser.listened} / scrolls={browser.scrolls}")
        check("一个文件都不下（头像也不算）", not fetcher.jobs, str(fetcher.jobs))
        check("本次确实没有已下载数", bool(record) and record["downloaded_count"] == 0,
              str(record and record["downloaded_count"]))
        check("建档不写任务历史（任务历史只记有产出的采集）",
              not db.get_task_runs(limit=5), str(db.get_task_runs(limit=5)))
        check("加入时间落在档案的 created_at 上",
              bool(record) and bool(record["created_at"]),
              str(record and record["created_at"]))

        service.register_author(url)
        rows = db.get_authors(only_enabled=False)
        check("重复加入只改档案，不多出一行", len(rows) == 1, str(len(rows)))
        check("重复加入不算失败", service.last_error is None, str(service.last_error))
        check("重复加入仍然不下东西", not fetcher.jobs, str(fetcher.jobs))
        service.close()
        service.db.close()


def test_register_author_failure() -> None:
    section("[17] 只加入清单：认不出主播时的行为")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA_ghost"
        browser = FakeBrowser(front_data={"_error": "用户不存在"}, payloads=[])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)

        service.register_author(url)

        check("报错留痕", service.last_error == "用户不存在", str(service.last_error))
        check("认不出就不建档", not service.db.get_authors(only_enabled=False),
              str(service.db.get_authors(only_enabled=False)))
        check("没下载", not fetcher.jobs, str(fetcher.jobs))
        check("认不出主播时同样不留任务历史",
              not service.db.get_task_runs(limit=5), str(service.db.get_task_runs(limit=5)))
        service.close()
        service.db.close()


def test_check_authors() -> None:
    section("[17b] 检测更新：只把作品数刷到当下，不采集、不下载、不留任务历史")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA_new"
        browser = FakeBrowser(front_data=new_author_front())
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        db = service.db

        service.register_author(url)
        before = db.get_author_by_sec_uid("MS4wLjABAAAA_new")
        check("先建档：作品数 37", bool(before) and before["total_works"] == 37,
              str(before and before["total_works"]))

        # 主播又发了几条：主页 SSR 的计数涨到 40。
        # payloads 里放一个作品，走了采集循环就会被下下来，正好用来证明没走。
        browser.front_data = {"user": {"user": {
            "nickname": "新主播", "sec_uid": "MS4wLjABAAAA_new", "aweme_count": 40}}}
        browser.payloads = [payload([video_aweme("8001", "不该被下的作品")])]

        service.check_authors()

        after = db.get_author_by_sec_uid("MS4wLjABAAAA_new")
        check("作品数刷到了当下 40", bool(after) and after["total_works"] == 40,
              str(after and after["total_works"]))
        check("日志说清涨了多少",
              any("作品数 37 → 40" in line for line in service._logs),
              str([line for line in service._logs if "作品数" in line]))
        check("认出「有新作品」并发了结论通知",
              any("有新作品" in line and "条待下载" in line for line in service._logs),
              str([line for line in service._logs if "检测更新" in line]))
        check("没滚动、没向接口要过作品数据",
              not browser.listened and browser.scrolls == 0,
              f"{browser.listened} / scrolls={browser.scrolls}")
        check("一个文件都没下", not fetcher.jobs, str(fetcher.jobs))
        check("不留任务历史（一个文件都没下的活不该进流水账）",
              not db.get_task_runs(limit=5), str(db.get_task_runs(limit=5)))
        service.close()
        service.db.close()


def test_check_authors_single() -> None:
    section("[17c] 检测更新「只查这一位」：开一个人的主页，不许顺带把整批刷一遍")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url_a = "https://www.douyin.com/user/MS4wLjABAAAA_a"
        url_b = "https://www.douyin.com/user/MS4wLjABAAAA_b"
        states: List[str] = []
        browser = FakeBrowser(front_data=new_author_front("MS4wLjABAAAA_a", "主播甲"))
        service = make_service(tmp, browser, FakeFetcher(), states=states)
        db = service.db
        service.register_author(url_a)
        browser.front_data = new_author_front("MS4wLjABAAAA_b", "主播乙")
        service.register_author(url_b)
        check("两位都建了档（都从 37 起算）",
              len(db.get_authors()) == 2
              and db.get_author_by_sec_uid("MS4wLjABAAAA_a")["total_works"] == 37,
              str(len(db.get_authors())))

        browser.front_data = new_author_front("MS4wLjABAAAA_a", "主播甲")
        browser.front_data["user"]["user"]["aweme_count"] = 40
        browser.visited.clear()
        service.check_authors(url_a)

        check("只开了一次主页，而且开的是这一位的",
              browser.visited == [url_a], str(browser.visited))
        a = db.get_author_by_sec_uid("MS4wLjABAAAA_a")
        b = db.get_authors()
        check("甲刷到当下 40", bool(a) and a["total_works"] == 40,
              str(a and a["total_works"]))
        check("乙没被顺带刷（一个页面都没开过，数还是建档时那个）",
              all(row["total_works"] == 37 for row in b
                  if row["sec_uid"] == "MS4wLjABAAAA_b"),
              str([(row["sec_uid"], row["total_works"]) for row in b]))
        check("结论点名到这一位，不是整批口吻的「全部对得上」",
              any("「主播甲」有新作品：37 → 40" in line for line in service._logs),
              str([line for line in service._logs if "检测更新" in line or "作品" in line][-3:]))
        check("状态说的是「检查 主播甲 的更新」",
              "checking" in states
              and any("检查「主播甲」的作品数" in line for line in service._logs),
              str(states) + str([line for line in service._logs if "检查" in line][:3]))

        # 认不出档案：明确说明并结束，绝不能退化成整批扫描。
        browser.visited.clear()
        service.check_authors("https://www.douyin.com/user/MS4wLjABAAAA_ghost")
        check("地址对不上档案时报「没找到这位主播」，一个页面都不开",
              browser.visited == []
              and any("清单里没找到这位主播" in line for line in service._logs),
              f"{browser.visited} / {str([l for l in service._logs if '没找到' in l])}")
        service.close()
        service.db.close()


def test_check_authors_empty() -> None:
    section("[17d] 检测更新：清单为空时给一句话，不是静悄悄什么都没发生")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        service = make_service(tmp, FakeBrowser(), FakeFetcher())

        service.check_authors()

        check("空清单也发通知（否则点完像没点上）",
              any("清单是空的" in line for line in service._logs),
              str(service._logs))
        service.close()
        service.db.close()


def test_check_authors_missing_disables() -> None:
    section("[17d2] 检测更新撞见「用户不存在」：档案停用并留下原因；普通解析失败不停用")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA_gone"
        browser = FakeBrowser(front_data=new_author_front("MS4wLjABAAAA_gone", "失踪主播"))
        service = make_service(tmp, browser, FakeFetcher())
        db = service.db
        service.register_author(url)
        rec = db.get_author_by_sec_uid("MS4wLjABAAAA_gone")
        check("建档默认启用", bool(rec) and int(rec["enabled"]) == 1,
              str(rec and rec.get("enabled")))

        browser.front_data = {"_error": "用户不存在"}
        service.check_authors(url)

        gone = db.get_author_by_sec_uid("MS4wLjABAAAA_gone")
        check("检测更新后用户不存在的主播被标记停用",
              bool(gone) and int(gone["enabled"]) == 0, str(gone and gone.get("enabled")))
        check("停用同时保留原因，详情里看得出为什么",
              gone["last_error"] == "用户不存在", str(gone and gone.get("last_error")))
        check("停用后默认启用清单不再带上它",
              all(row["sec_uid"] != "MS4wLjABAAAA_gone" for row in db.get_authors()),
              str([row["sec_uid"] for row in db.get_authors()]))
        check("日志明确说已标记停用",
              any("已标记为停用" in line for line in service._logs),
              str([line for line in service._logs if "停用" in line]))

        # 停用之后：整批检测更新与采集全部直接跳过（一个页面都不开）
        browser.visited.clear()
        browser.front_data = new_author_front("MS4wLjABAAAA_gone", "失踪主播")
        service.check_authors()
        check("停用主播不进整批检测更新", browser.visited == [], str(browser.visited))
        check("整批检测跳过时日志说清楚",
              any("主播都已停用" in line for line in service._logs),
              str([line for line in service._logs if "停用" in line]))
        browser.visited.clear()
        service.check_authors(url)
        check("停用主播点单独检查也直接跳过", browser.visited == [],
              str(browser.visited))
        browser.visited.clear()
        service.download_authors()
        check("停用主播不进采集全部", browser.visited == [], str(browser.visited))
        check("采集全部全停用时日志说清楚",
              any("采集全部直接跳过" in line for line in service._logs),
              str([line for line in service._logs if "采集全部" in line]))

        # 普通解析失败不是"人没了"的确定结论，不能顺手停用
        db.set_author_enabled(gone["id"], True)
        browser.front_data = {"_error": "首页数据解析失败"}
        service.check_authors(url)
        again = db.get_author_by_sec_uid("MS4wLjABAAAA_gone")
        check("普通解析失败仍保持启用（只记录 last_error）",
              int(again["enabled"]) == 1 and again["last_error"] == "首页数据解析失败",
              str(again and (again.get("enabled"), again.get("last_error"))))
        service.close()
        service.db.close()


def _three_authors(service, urls: list) -> None:
    """给断连那两测铺一张三位主播的清单：逐个建档（计数 40，与桩回的一致，
    所以"检查成功"的标志是不涨也不标错，而不是数字变化）。"""
    for addr in urls:
        service.register_author(addr)


def test_check_authors_reconnect() -> None:
    section("[17f] 批量检测撞上断连：重接成功就继续，而不是把剩下的人刷成一屏红")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        urls = [f"https://www.douyin.com/user/MS4wLjABAAAA_r{i}" for i in (1, 2, 3)]
        browser = FakeBrowser()
        # 桩按地址回 SSR：建档时计数 40，检查前涨到 41，"刷没刷到当下"直接看档案
        browser.per_url_front = True
        notices: List = []
        service = make_service(tmp, browser, FakeFetcher(), notices=notices)
        _three_authors(service, urls)
        check("先建档三位", len(service.db.get_authors()) == 3,
              str(len(service.db.get_authors())))

        # 演的是外壳把视图重载回来了（reconnect_ok=True）：断在第 2 位身上
        browser.works = 41
        browser.dead_at = urls[1]
        browser.reconnect_ok = True
        browser.visited.clear()
        service.check_authors()

        db = service.db
        check("重接恰好一次（不是每位都试一遍）", browser.reconnects == 1,
              str(browser.reconnects))
        check("断连那一位跳过、后面的照常检查（不 0.2 秒刷完剩下 96 位）",
              browser.visited == [urls[0], urls[2]], str(browser.visited))
        check("没断的那两位刷到了当下 41",
              all(db.get_author_by_sec_uid(f"MS4wLjABAAAA_r{i}")["total_works"] == 41
                  for i in (1, 3)),
              str([db.get_author_by_sec_uid(f"MS4wLjABAAAA_r{i}")["total_works"]
                   for i in (1, 3)]))
        check("断连那一位档案上没红点（连接死了不是他的错）",
              db.get_author_by_sec_uid("MS4wLjABAAAA_r2")["last_error"] is None,
              str(db.get_author_by_sec_uid("MS4wLjABAAAA_r2")["last_error"]))
        lost = [line for line in service._logs if "连接已重接" in line]
        check("断连只说一次「已重接」，不是剩下每位各一条", len(lost) == 1, str(lost[:3]))
        check("结论通知照发，并说清有一位没查成",
              any(t == "检测更新" and "1/3 位没检查成功" in b for t, b in notices),
              str(notices))
        service.close()
        service.db.close()


def test_check_authors_disconnect_stops() -> None:
    section("[17g] 批量检测撞上接不回来的断连：一句人话停止整批，不往别人档案上泼红点")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        urls = [f"https://www.douyin.com/user/MS4wLjABAAAA_d{i}" for i in (1, 2, 3)]
        browser = FakeBrowser()
        browser.per_url_front = True
        notices: List = []
        service = make_service(tmp, browser, FakeFetcher(), notices=notices)
        _three_authors(service, urls)

        browser.works = 41
        browser.dead_at = urls[1]
        browser.reconnect_ok = False  # 视图没回来（窗口真被关了）：接不回来
        browser.visited.clear()
        service.check_authors()

        check("试过重接一次就收手", browser.reconnects == 1, str(browser.reconnects))
        check("第 3 位一个页面都不开（整批停在断连这一位）",
              browser.visited == [urls[0]], str(browser.visited))
        lost = [line for line in service._logs if "连接已断开" in line]
        check("只报一句、且说清含这一位共 2 位没检查成",
              len(lost) == 1 and "共 2 位没检查成" in lost[0], str(lost))
        errs = [line for line in service._logs if "出错" in line]
        check("不再逐位刷「检查出错」", errs == [], str(errs[:3]))
        db = service.db
        check("没检查成的两位档案上干干净净（红点留给真出了问题的）",
              all(db.get_author_by_sec_uid(f"MS4wLjABAAAA_d{i}")["last_error"] is None
                  for i in (2, 3)),
              str([db.get_author_by_sec_uid(f"MS4wLjABAAAA_d{i}")["last_error"]
                   for i in (2, 3)]))
        check("通知里说清是断连，不是「全部对得上」",
              any(t == "检测更新" and "断开" in b for t, b in notices), str(notices))
        service.close()
        service.db.close()


def test_check_authors_capture_scope() -> None:
    section("[17h] 只读 SSR 的两趟把响应订阅摘掉；采集那条路一条都不许动")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA_new"
        ghost = "https://www.douyin.com/user/MS4wLjABAAAA_ghost"
        browser = FakeBrowser(front_data=new_author_front())
        service = make_service(tmp, browser, FakeFetcher())

        service.register_author(url)
        check("加入清单这一趟先摘后挂", browser.capture == ["off", "on"], str(browser.capture))
        check("这一趟本来就不取响应", browser.listened == [], str(browser.listened))

        browser.capture.clear()
        service.check_authors()
        check("整批检测只开关一次（不是每位主播来回切）",
              browser.capture == ["off", "on"], str(browser.capture))
        check("检测更新不取响应", browser.listened == [], str(browser.listened))

        browser.capture.clear()
        browser.died = True           # 一开页面就炸，且接不回来：整批提前收手
        browser.reconnect_ok = False
        service.check_authors()
        browser.died = False
        browser.reconnect_ok = True
        check("半路断连收手时订阅照样挂回", browser.capture == ["off", "on"],
              str(browser.capture))

        browser.capture.clear()
        service.check_authors(ghost)  # 查无此人：提前 return，不该留下暂停态
        check("提前结束的分支不碰订阅", browser.capture == [], str(browser.capture))
        service.close()
        service.db.close()

    # 采集这条路**必须**挂着订阅：它的作品数据全靠响应流送来，摘了就静默什么都下不到
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url_a = "https://www.douyin.com/user/MS4wLjABAAAA_a"
        collect = UrlFrontBrowser(
            {url_a: author_front("MS4wLjABAAAA_a", "主播甲")},
            payloads=[payload([video_aweme("7001", "甲的作品", "主播甲")])])
        fetcher = FakeFetcher()
        service = make_service(tmp, collect, fetcher)
        service.db.upsert_author("MS4wLjABAAAA_a", "主播甲", folder_name="主播甲",
                                 homepage_url=url_a, canonical_url=url_a)

        service.download_authors()

        check("采集整趟不碰订阅开关", collect.capture == [], str(collect.capture))
        check("采集照旧从响应流里取数", bool(collect.listened), str(collect.listened))
        check("采集确实下了东西", service.stats.success == 1, str(service.stats.as_dict()))
        service.close()
        service.db.close()


def test_wait_front_page() -> None:
    section("[17e] 等首屏 SSR：数据当场就位就不等，晚到才轮询")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA_new"
        browser = FakeBrowser(front_data=new_author_front())
        service = make_service(tmp, browser, FakeFetcher())

        slept: List[float] = []
        saved = authors_mod.sleep

        def spy_sleep(seconds: float) -> None:
            # 记录的同时**必须**让假时钟跟着走：轮询是"算 deadline、到点放弃"，
            # 只记录不推进的话时钟永远停在原地，一旦读不到数据就会空转到天荒地老
            # （第一版就是这么把整套用例挂死的）。
            slept.append(seconds)
            pacing.sleep(seconds)

        authors_mod.sleep = spy_sleep  # type: ignore[assignment]
        try:
            # ① 第一下就读得到：一次都不该等。这里以前是雷打不动的 sleep(2.0)，
            #    「检测更新」挨个开几十个页面时，省下的就是这一笔。
            record, _ = service._read_author_page(url)
            check("数据当场就位时不再死等两秒", slept == [], str(slept))
            check("照样认得出主播", bool(record) and record["nickname"] == "新主播",
                  str(record and record["nickname"]))

            # ② 数据晚到：轮询到出现就走，而不是一路等满上限
            slept.clear()
            reads: List[int] = []

            def late() -> Optional[Dict[str, Any]]:
                reads.append(1)
                return None if len(reads) < 3 else browser.front_data

            browser.front_page_data = late  # type: ignore[method-assign]
            record2, _ = service._read_author_page(url)
            check("晚到时按间隔轮询，拿到就走",
                  slept == [SSR_POLL_INTERVAL, SSR_POLL_INTERVAL], str(slept))
            check("晚到的数据一样认得出", bool(record2), str(record2))

            # ③ 错误页是确定结论：当场返回，不必陪着等满上限
            slept.clear()
            browser.front_page_data = lambda: {"_error": "用户不存在"}  # type: ignore[method-assign]
            record3, _ = service._read_author_page(url)
            check("错误页当场给结论，也不等", slept == [] and record3 is None,
                  f"{slept} / {record3}")

            # ④ 短链跳转被打断时可能还是上一份文档：读到的不是这一位就当没认出，
            #    宁可少记一位，也不能把上一位的作品数写到这一位头上
            slept.clear()
            browser.front_page_data = lambda: new_author_front(  # type: ignore[method-assign]
                sec_uid="MS4wLjABAAAA_other", nickname="别人")
            record4, _ = service._read_author_page(url)
            check("读到的不是这一位就当没认出（不写错人）", record4 is None, str(record4))
        finally:
            authors_mod.sleep = saved  # type: ignore[assignment]
            service.close()
            service.db.close()


def test_short_link_entry() -> None:
    section("[18] 两个入口都收短链：清单里只存长链，失败也标得起")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        sec = "MS4wLjABAAAA_short"
        long_url = f"https://www.douyin.com/user/{sec}"
        short = "https://v.douyin.com/SHORT001/"

        # 「加入主播」弹窗只做本地识别，交给内核的就是用户粘的那份短链
        browser = RedirectBrowser({long_url: author_front(sec, "短链主播")}, long_url)
        service = make_service(tmp, browser, FakeFetcher())
        db = service.db

        service.register_author(short)
        record = db.get_author_by_sec_uid(sec)
        check("认出了主播", bool(record) and record["nickname"] == "短链主播", str(record))
        check("清单里存的是跳完之后的长链，不是粘进来的短链",
              record and record["homepage_url"] == long_url,
              str(record and record["homepage_url"]))

        # 同一位主播再来一次，这回页面打不开：输入是短链，档案里只有长链
        check("短链本身反查不到档案，标记只能靠跳完之后的地址",
              find_record_by_url(db, short) is None)
        browser.fronts[long_url] = {"_error": "用户不存在"}
        service.register_author(short)
        again = db.get_author_by_sec_uid(sec)
        check("失败仍然标到了那位主播身上",
              again and again["last_error"] == "用户不存在", str(again and again["last_error"]))
        check("标的还是原来那一行，没另建档案", again and again["id"] == record["id"],
              str(again))
        check("清单里只有一行", db.author_count() == 1, str(db.author_count()))
        service.close()
        service.db.close()


def test_bulk_write_fallback() -> None:
    section("[19] 批量写记录失败时降级逐条重写")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[payload([video_aweme("9001", "降级测试")])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        db = service.db

        # 换掉批量入口：模拟磁盘满 / 库被锁 / 约束冲突这类运行时故障。
        # 降级后逐条重写，记录不能整批丢。
        saved_original = db.add_download_records

        def always_fail(rows):
            raise RuntimeError("模拟批量写入失败")

        db.add_download_records = always_fail  # type: ignore[method-assign]
        stats = service.download_home("https://www.douyin.com/user/MS4wLjABAAAA")

        check("降级后记录仍在库里", db.download_record_count() == 1,
              str(db.download_record_count()))
        stored = db.get_download_records(limit=1, aweme_id="9001")
        check("降级写进去的记录内容完整",
              bool(stored) and stored[0]["aweme_id"] == "9001"
              and stored[0]["status"] == "success", str(stored)[:160])
        check("降级动作有日志",
              any("改逐条重写" in line for line in service._logs),
              str([line for line in service._logs if "写下载记录" in line or "降级" in line][:3]))
        check("下载结果本身不受影响", stats.success == 1, str(stats.as_dict()))

        db.add_download_records = saved_original  # type: ignore[method-assign]
        service.close()
        service.db.close()


def single_detail_payload(item: Dict[str, Any]) -> Dict[str, Any]:
    """详情接口 `/aweme/v1/web/aweme/detail/` 的响应形状。

    单条作品的数据现在走这个 XHR（SSR 的 RENDER_DATA 里只剩 `app`），
    作品本体是顶层的 `aweme_detail`。
    """
    return {"aweme_detail": item, "status_code": 0}


def test_single() -> None:
    section("[20] 单条作品：数据走详情接口，SSR 里已没有这一条")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        # 作品页现在的 SSR：只有 app，**没有** aweme/user——正是改版后的真机形状
        browser = FakeBrowser(front_data={"app": {"user": {"isLogin": True}}},
                              payloads=[single_detail_payload(
                                  video_aweme("7001", "单条作品"))])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)

        stats = service.download_single("https://www.douyin.com/video/7001")

        check("监听详情接口", browser.listened == ["/aweme/v1/web/aweme/detail/"],
              str(browser.listened))
        check("下载了 1 个视频", stats.success == 1, str(stats.as_dict()))
        check("文件落在 主页/测试作者",
              fetcher.jobs and os.path.join("主页", "测试作者") in fetcher.jobs[0].dest,
              fetcher.jobs[0].dest if fetcher.jobs else "")
        record = service.db.get_author_by_sec_uid("MS4wLjABAAAA")
        check("单条作品不新增主页档案",
              service.db.author_count() == 0 and record is None, str(record))
        stored = service.db.get_download_records(limit=1, aweme_id="7001")
        check("下载记录仍保留作者展示名，但不伪造档案关联",
              bool(stored) and stored[0]["author_name"] == "测试作者"
              and stored[0]["author_sec_uid"] == "", str(stored)[:200])
        service.close()
        service.db.close()

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        sec_uid = "MS4wLjABAAAA"
        homepage = f"https://www.douyin.com/user/{sec_uid}"
        browser = FakeBrowser(front_data={"app": {"user": {"isLogin": True}}},
                              payloads=[single_detail_payload(
                                  video_aweme("7004", "已有档案作品"))])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        seeded = service.db.upsert_author(
            sec_uid=sec_uid,
            nickname="测试作者",
            folder_name="已有目录",
            homepage_url=homepage,
            canonical_url=homepage,
            total_works=9,
        )
        service.db.update_author(
            seeded["id"],
            video_count=5,
            image_count=2,
            downloaded_count=7,
        )

        stats = service.download_single("https://www.douyin.com/video/7004")

        row = service.db.get_author_by_sec_uid(sec_uid)
        check("已有主页档案时只复用目录，不更新主页统计",
              stats.success == 1 and row
              and row["folder_name"] == "已有目录"
              and row["video_count"] == 5
              and row["image_count"] == 2
              and row["downloaded_count"] == 7
              and row["last_collect_at"] is None,
              f"{stats.as_dict()} / {row}")
        check("已有档案的下载记录仍关联 sec_uid",
              fetcher.jobs and os.path.join("主页", "已有目录") in fetcher.jobs[0].dest
              and service.db.get_download_records(limit=1, aweme_id="7004")[0][
                  "author_sec_uid"] == sec_uid,
              str(service.db.get_download_records(limit=1, aweme_id="7004")))
        service.close()
        service.db.close()


def test_single_failure_closes_run() -> None:
    section("[20b] 单条作品异常：任务历史落 failed，不留在运行中")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(front_data={"app": {"user": {"isLogin": True}}},
                              payloads=[single_detail_payload(
                                  video_aweme("7005", "建目录失败作品"))])
        service = make_service(tmp, browser, FakeFetcher())

        def fail_directory(*_args: Any, **_kwargs: Any) -> str:
            raise OSError("模拟建目录失败")

        service._directory = fail_directory  # type: ignore[method-assign]
        try:
            service.download_single("https://www.douyin.com/video/7005")
        except OSError as exc:
            failed = str(exc)
        else:
            failed = ""

        runs = service.db.get_task_runs(1)
        check("异常仍然向调用方抛出", "模拟建目录失败" in failed, failed)
        check("任务历史收尾为 failed",
              bool(runs) and runs[0].get("status") == "failed",
              str(runs)[:200])
        check("任务历史带上了结束时间",
              bool(runs) and bool(runs[0].get("finished_at")),
              str(runs)[:200])
        service.close()
        service.db.close()


def test_single_no_data() -> None:
    section("[21] 单条作品：详情接口没返回作品数据时报错，不静默结束")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(front_data={"app": {}}, payloads=[])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)

        service.download_single("https://www.douyin.com/video/7002")

        check("没有发起下载", len(fetcher.jobs) == 0, str(len(fetcher.jobs)))
        check("给出了解析失败的结论", service.last_error is not None
              and "作品数据解析失败" in service.last_error, str(service.last_error))
        check("失败写进了清单的错误标记",
              any(i["last_error"] for i in service.db.get_download_list()),
              str(service.db.get_download_list()))
        service.close()
        service.db.close()


def test_single_ssr_legacy() -> None:
    section("[22] 单条作品：老形态 SSR（aweme.detail）仍然认")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        front = {"aweme": {"detail": video_aweme("7003", "老 SSR 作品",
                                                 nickname="老作者")}}
        # SSR 里就有这一条时不必再等接口：这里刻意不放任何 XHR 载荷
        browser = FakeBrowser(front_data=front, payloads=[])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)

        stats = service.download_single("https://www.douyin.com/video/7003")

        check("下载了 1 个视频", stats.success == 1, str(stats.as_dict()))
        check("作者取的是作品里的那位",
              fetcher.jobs and "老作者" in fetcher.jobs[0].dest,
              fetcher.jobs[0].dest if fetcher.jobs else "")
        check("老形态 SSR 单条也不新增主页档案",
              service.db.author_count() == 0, str(service.db.get_download_list()))
        service.close()
        service.db.close()


class FailKeyFetcher(FakeFetcher):
    """命中 fail_key 的下载直接失败，其余照常下载。"""

    def __init__(self, fail_key: str = "") -> None:
        super().__init__()
        self.fail_key = fail_key

    def download(self, job, observer=None, slot: int = 0, token=None):  # type: ignore[override]
        if self.fail_key and self.fail_key in job.dest:
            self.jobs.append(job)
            return DownloadResult(job=job, ok=False, error="模拟下载失败")
        return super().download(job, observer, slot, token)


class StopOnFailFetcher(FakeFetcher):
    """命中 fail_key 的下载失败**并顺手按下停止**。

    用来造"用户中途停止"的那个确定时刻：第一批正常下完，第二件作品失败的
    同时令牌取消 —— 采集循环下一轮见到令牌就收工，这一场于是带着
    success 与 failed 两种计数落成 cancelled。
    """

    def __init__(self, token: CancellationToken, fail_key: str = "") -> None:
        super().__init__()
        self.token = token
        self.fail_key = fail_key

    def download(self, job, observer=None, slot: int = 0, token=None):  # type: ignore[override]
        if self.fail_key and self.fail_key in job.dest:
            self.jobs.append(job)
            self.token.cancel("测试停止")
            return DownloadResult(job=job, ok=False, error="模拟下载失败")
        return super().download(job, observer, slot, token)


class _NoRunDB:
    """包住真库、只藏起任务历史两个方法的桩（老测试桩的形状）。

    `_begin_task_run` / `_end_task_run` 认的是 `hasattr(db, ...)`：藏起来
    之后这一场就没有落库身份，`last_run` 应是空字典 —— end 事件因此一个
    增量字段都不带（老消费者行为不变）。
    """

    def __init__(self, db: ConfigDB) -> None:
        self._db = db

    def __getattr__(self, name: str):
        if name in ("start_task_run", "finish_task_run"):
            raise AttributeError(name)
        return getattr(self._db, name)


def test_stop_lands_cancelled() -> None:
    section("[23] 停止落库：cancelled + 差值计数 + last_run")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA"
        token = CancellationToken()
        fetcher = StopOnFailFetcher(token, fail_key="作品B")
        # 第一批要说"还有更多"，循环才会走到第二批（payload() 默认
        # has_more=False，一轮就收工）
        browser = FakeBrowser(payloads=[payload([video_aweme("1001", "作品A")],
                                                has_more=True),
                                        payload([video_aweme("1002", "作品B")])])
        service = make_service(tmp, browser, fetcher, token=token)
        try:
            service.download_home(url)
            runs = service.db.get_task_runs()
            check("只留下一条任务历史", len(runs) == 1, str(len(runs)))
            run = runs[0] if runs else {}
            check("用户停止后落库 cancelled",
                  run.get("status") == "cancelled", str(run))
            check("成功计数是本次差值（A 下成了）",
                  run.get("success_count") == 1, str(run))
            check("失败计数是本次差值（B 失败了）",
                  run.get("failed_count") == 1, str(run))
            check("last_run 带着 id 与 cancelled（end 事件的增量字段读它）",
                  service.last_run == {"id": run.get("id"), "status": "cancelled"},
                  str(service.last_run))
        finally:
            service.close()
            service.db.close()


def test_resume_dedupe_and_retry() -> None:
    section("[24] 续跑：作品级去重跳过 + 失败作品自动重试")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA"
        items = [video_aweme("1001", "作品A"), video_aweme("1002", "作品B")]

        # 第一场：A 成功、B 失败（失败记录不进"已下载"集合）
        s1 = make_service(tmp, FakeBrowser(payloads=[payload(items)]),
                          FailKeyFetcher(fail_key="作品B"))
        try:
            s1.download_home(url)
            # 读数要在关库之前：close() 之后 conn 会重新开一条连接
            first = s1.db.get_task_runs()[0]
        finally:
            s1.close()
            s1.db.close()
        check("第一场 A 下成、B 失败",
              first["success_count"] == 1 and first["failed_count"] == 1,
              str(first))

        # 第二场 = 续跑：同一批作品重新采集，resume_of 指向第一场
        second = FakeFetcher()
        s2 = make_service(tmp, FakeBrowser(payloads=[payload(items)]), second)
        try:
            s2.resume_of = first["id"]
            s2.download_home(url)
            run = s2.db.get_task_runs()[0]
            check("新行的 resumed_from 指向旧行", run["resumed_from"] == first["id"],
                  str(run))
            check("fetcher 只收到 B（A 被作品级闸门跳过——反向：已下载不重下）",
                  len(second.jobs) == 1 and "作品B" in second.jobs[0].dest,
                  str([j.dest for j in second.jobs]))
            check("B 第二次成功（失败作品自动重试，不需要专门入口）",
                  run["success_count"] == 1 and run["failed_count"] == 0, str(run))
            check("跳过的 A 计入新行的 skipped_count", run["skipped_count"] == 1,
                  str(run))
            check("续跑身份被消费：resume_of 复位、_resumed_from 定型",
                  s2.resume_of is None and s2._resumed_from == first["id"],
                  f"{s2.resume_of} / {s2._resumed_from}")
        finally:
            s2.close()
            s2.db.close()


def test_quick_download_suppressed_on_resume() -> None:
    section("[25] quick_download 早停：续跑时整趟不生效（正反两态）")
    url = "https://www.douyin.com/user/MS4wLjABAAAA"
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        # 先种一条"A 已下载"的成功记录（不真下，直接塞）
        seed = make_service(tmp, FakeBrowser(payloads=[]), FakeFetcher())
        try:
            seed.db.add_download_record(
                aweme_id="1001", media_type="video", status="success",
                file_path="video/主页/测试作者/seed_1001.mp4")
        finally:
            seed.close()
            seed.db.close()

        items_a = [video_aweme("1001", "作品A")]
        items_b = [video_aweme("1002", "作品B")]

        # ① 不带 resume_of：第一批全是已下载 → 循环即返回（既有行为不变）
        plain = FakeFetcher()
        s1 = make_service(tmp, FakeBrowser(payloads=[payload(items_a, has_more=True),
                                                     payload(items_b)]), plain)
        try:
            s1.db.save_download_settings(quick_download=1)
            s1.apply_settings()
            s1.download_home(url)
            check("不带 resume_of：碰到已下载就停（既有行为）",
                  not plain.jobs, str([j.dest for j in plain.jobs]))
            check("早停日志照旧发",
                  any("已下载完最近更新的作品" in m for m in s1._logs),
                  str(s1._logs[-3:]))
        finally:
            s1.close()
            s1.db.close()

        # ② 带 resume_of：早停被抑制，第二批的新作品照下
        resumed = FakeFetcher()
        s2 = make_service(tmp, FakeBrowser(payloads=[payload(items_a, has_more=True),
                                                     payload(items_b)]), resumed)
        try:
            s2.db.save_download_settings(quick_download=1)
            s2.apply_settings()
            s2.resume_of = 1
            s2.download_home(url)
            check("带 resume_of：不早停，第二批的新作品照下",
                  len(resumed.jobs) == 1 and "作品B" in resumed.jobs[0].dest,
                  str([j.dest for j in resumed.jobs]))
            check("带 resume_of：没有早停日志（反向）",
                  not any("已下载完最近更新的作品" in m for m in s2._logs),
                  str([m for m in s2._logs if "停止" in m]))
        finally:
            s2.close()
            s2.db.close()


def test_last_run_lifecycle() -> None:
    section("[26] last_run 生命周期：正常完成记状态，桩 db 没有落库身份")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        url = "https://www.douyin.com/user/MS4wLjABAAAA"

        # ① 正常完成 → {"id", "status": "completed"}
        service = make_service(tmp, FakeBrowser(payloads=[payload([video_aweme()])]),
                               FakeFetcher())
        try:
            service.download_home(url)
            run_id = service.db.get_task_runs()[0]["id"]
            check("正常完成 → last_run 是 {id, completed}",
                  service.last_run == {"id": run_id, "status": "completed"},
                  str(service.last_run))
        finally:
            service.close()
            service.db.close()

        # ② 桩 db（没有 start_task_run）→ {}：end 事件不带 status 的兼容路径
        service = make_service(tmp, FakeBrowser(payloads=[payload([video_aweme()])]),
                               FakeFetcher())
        try:
            service.db = _NoRunDB(service.db)  # type: ignore[assignment]
            before = service.db._db.task_run_count()
            service.download_home(url)
            check("桩 db → last_run 是空字典（一个增量字段都不带）",
                  service.last_run == {}, str(service.last_run))
            check("桩 db 这一场没写进任务历史",
                  service.db._db.task_run_count() == before,
                  f"{before} → {service.db._db.task_run_count()}")
        finally:
            service.close()
            service.db.close()


def test_author_identity_guard() -> None:
    """地址栏里的身份压过页面里的别的节点；对不上就不建档（217/228 事故）。

    真机事故（2026-11-13）：打开的是煜煜丝贝（MTEz）的主页，SSR 主解析失败后
    兜底数据里挑中了另一个用户（🍁，Grq1W），结果建出一份错档案 —— 82 条作品
    挂错主键。这条从服务层钉住：一旦地址与解析结果不一致，任务判失败、库里
    一行都不许多出来。
    """
    section("[17i] 身份闸：地址与页面不是同一个人时不建档")
    MT = "MS4wLjABAAAAMTEzbhQ4EpNzto8e8D7EEee6aZUE-JJqRP2VIq3sxfw"
    GR = "MS4wLjABAAAAGrq1WFRekmO-CfzU6SryOSdkFCCd0KGsy5-eIlpWcQmV4VfPFC9CPdl5u6W43b0m"
    long_url = f"https://www.douyin.com/user/{MT}"

    # ① 事故现场：地址是 MT，页面里只有 GR（🍁）。加入清单与采集两个入口都不许建档。
    mixed = {"user": {"user": {"sec_uid": GR, "nickname": "🍁", "aweme_count": 999}}}
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(front_data=mixed,
                              payloads=[payload([video_aweme("8101", "别人的作品")])])
        service = make_service(tmp, browser, FakeFetcher())
        service.register_author(long_url)
        check("加入清单：身份对不上时一行都不建",
              service.db.author_count() == 0,
              str(service.db.get_authors(only_enabled=False)))
        check("加入清单：明确报失败而不是静默成功",
              bool(service.last_error), str(service.last_error))
        service.close()
        service.db.close()

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(front_data=mixed,
                              payloads=[payload([video_aweme("8102", "别人的作品")])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)
        stats = service.download_home(long_url)
        check("采主页：身份对不上时也不建错档案",
              service.db.author_count() == 0,
              str(service.db.get_authors(only_enabled=False)))
        check("采主页：一个文件都不下", not fetcher.jobs, str(fetcher.jobs))
        check("采主页：本次成功数为 0", getattr(stats, "success", 0) == 0, str(stats))
        check("采主页：错误说明点明是身份不一致",
              "身份" in (service.last_error or ""), str(service.last_error))
        service.close()
        service.db.close()

    # ② 页面里两位都在：必须按地址挑中 MT，昵称也跟着是煜煜丝贝 —— 不能
    #    "主键对了、昵称还是页面里另一个节点的"。
    two = {"user": {"user": {"sec_uid": GR, "nickname": "🍁", "aweme_count": 999}},
           "userInfo": {"user": {"sec_uid": MT, "nickname": "煜煜丝贝",
                                 "aweme_count": 70}}}
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(front_data=two)
        service = make_service(tmp, browser, FakeFetcher())
        service.register_author(long_url)
        rows = service.db.get_authors(only_enabled=False)
        check("多节点：建档身份取自地址那一位",
              len(rows) == 1 and rows[0]["sec_uid"] == MT
              and rows[0]["nickname"] == "煜煜丝贝",
              str(rows))
        check("库里没有页面里另一份身份（🍁）",
              all(r["nickname"] != "🍁" for r in rows), str(rows))
        service.close()
        service.db.close()

    # ③ 短链输入：跳转前 `extract_sec_uid(短链)` 是空串，不能据此判失败；
    #    要用跳转后的长链。这条同时守着"别把正常流程打死"。
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        sec = "MS4wLjABAAAA_short_only"
        long_u = f"https://www.douyin.com/user/{sec}"
        browser = RedirectBrowser({long_u: author_front(sec, "短链主播")}, long_u)
        service = make_service(tmp, browser, FakeFetcher())
        service.register_author("https://v.douyin.com/AbCdEf/")
        check("短链仍能正常建档（身份闸只认跳转后的长链）",
              service.db.author_count() == 1,
              str(service.db.get_authors(only_enabled=False)))
        service.close()
        service.db.close()

    # ④ 本人页 /user/self：那一段是占位不是主键，不能当成"身份对不上"。
    #    收藏页也走这位本人。页面里给的是自己的 sec_uid，与 /user/self 天然不同。
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        me = "MS4wLjABAAAA_myself"
        self_page = {"app": {"user": {"isLogin": True, "statusCode": 0, "info": {
            "secUid": me, "nickname": "我自己", "aweme_count": 12}}}}
        browser = FakeBrowser(front_data=self_page)
        service = make_service(tmp, browser, FakeFetcher())
        service.register_author(SELF_URL)
        check("本人页不会被身份闸误判（/user/self 不是主键）",
              service.db.author_count() == 1 and service.last_error is None,
              f"{service.db.get_authors(only_enabled=False)} / {service.last_error}")
        service.close()
        service.db.close()


def test_mode_labels() -> None:
    """收尾播报的标题必须来自同一份词表（D142）。

    历史包袱：core 的那份 `MODE_LABELS` 只有五个键、且叫「喜欢 / 合集」，
    app 层的另一份叫「喜欢作品 / 作品合集」；于是同一趟任务在任务条是一句话、
    在日志收尾是另一句话，而 `refresh`（检测更新）两处都没登记。这条守卫直取
    `ctx.state("finished", …)` 的说明位 —— 那是任务条上真正显示的那句话。
    """
    section("[27] 收尾标题与界面词表同源")
    check("词表键覆盖 task_run.task_type 全集",
          {"home", "like", "my_like", "favorite", "collection", "single",
           "batch", "authors", "author", "refresh"} <= set(MODE_LABELS),
          str(sorted(MODE_LABELS)))
    check("目录名与显示名分开（磁盘上仍是 主页/喜欢/收藏/合集）",
          MODE_DIRS["like"] == "喜欢" and MODE_DIRS["collection"] == "合集")

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        details: List[Any] = []
        browser = FakeBrowser(payloads=[payload([video_aweme("9001", "一条")])])
        service = make_service(tmp, browser, FakeFetcher(), state_details=details)
        service.download_like("https://www.douyin.com/user/MS4wLjABAAAA")
        finished = [d for s, d in details if s == "finished"]
        check("喜欢任务的收尾标题用词表里那一份（不是 core 的短名）",
              finished and finished[-1] == MODE_LABELS["like"] == "喜欢作品",
              str(details[-3:]))
        service.close()
        service.db.close()


def main() -> int:
    test_home()
    test_share_text()
    test_cli_share_text()
    test_like()
    test_collection()
    test_collection_paging()
    test_favorite()
    test_batch()
    test_batch_error_mark()
    test_cancel()
    test_no_data()
    test_captcha_wait()
    test_captcha_page_load()
    test_image_album()
    test_codec_choice()
    test_min_file_size_threshold()
    test_collect_authors()
    test_collect_authors_partial_failure()
    test_abort_task_commits_downloaded_count()
    test_collect_authors_cancel()
    test_run_summary()
    test_register_author()
    test_register_author_failure()
    test_check_authors()
    test_check_authors_single()
    test_check_authors_empty()
    test_check_authors_missing_disables()
    test_check_authors_reconnect()
    test_check_authors_disconnect_stops()
    test_check_authors_capture_scope()
    test_wait_front_page()
    test_author_identity_guard()
    test_short_link_entry()
    test_bulk_write_fallback()
    test_single()
    test_single_failure_closes_run()
    test_single_no_data()
    test_single_ssr_legacy()
    test_stop_lands_cancelled()
    test_resume_dedupe_and_retry()
    test_quick_download_suppressed_on_resume()
    test_last_run_lifecycle()
    test_mode_labels()
    return summary()


if __name__ == "__main__":
    sys.exit(main())
