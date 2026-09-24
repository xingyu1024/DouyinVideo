# -*- coding: utf-8 -*-
"""
服务层集成测试：用假浏览器 + 假下载器跑通五个功能，不需要真实网络与登录。

覆盖：
- 主页 / 喜欢 / 合集 / 收藏 / 批量五个入口各自独立可用
- 目录结构与命名模板
- 分享文案自动识别
- 停止令牌、连续无数据、错误标记

运行：.venv/Scripts/python.exe tools/test_service.py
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
from core.services import DownloadService  # noqa: E402
from core.storage import ConfigDB  # noqa: E402

import core.services.download_service as ds  # noqa: E402

PASSED = 0
FAILED = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"  [OK] {name}")
    else:
        FAILED += 1
        print(f"  [FAIL] {name} {detail}")


class _FastTime:
    """跳过服务层里的等待，测试跑得快一点。"""

    strftime = staticmethod(time.strftime)
    localtime = staticmethod(time.localtime)

    @staticmethod
    def sleep(seconds) -> None:
        pass


ds.time = _FastTime()  # type: ignore[assignment]


# ---------------- 假适配器 ----------------


class FakeBrowser(BrowserPort):
    def __init__(self, front_data: Optional[Dict[str, Any]] = None,
                 payloads: Optional[List[Dict[str, Any]]] = None) -> None:
        self.front_data = front_data if front_data is not None else {
            "user": {"user": {"nickname": "测试作者", "avatar300Url": "//p/a.jpeg",
                              "sec_uid": "MS4wLjABAAAA"}}
        }
        self.payloads: List[Dict[str, Any]] = payloads or []
        self.visited: List[str] = []
        self.scrolls = 0
        self.listened: List[str] = []
        self.ready = False
        self.cookie_calls = 0
        self.self_profile: Optional[Dict[str, str]] = None

    def ensure_ready(self) -> None:
        self.ready = True

    def goto(self, url: str, wait_keyword: str = "抖音", timeout: int = 30) -> None:
        self.visited.append(url)

    def current_url(self) -> str:
        return self.visited[-1] if self.visited else ""

    def front_page_data(self) -> Optional[Dict[str, Any]]:
        return self.front_data

    def refresh_cookies(self, quiet: bool = False) -> int:
        self.cookie_calls += 1
        return 0

    def read_self_profile(self) -> Optional[Dict[str, str]]:
        return self.self_profile

    def take_responses(self, url_contains: str) -> List[Dict[str, Any]]:
        self.listened.append(url_contains)
        if not self.payloads:
            return []
        return [self.payloads.pop(0)]

    def scroll(self, wait_seconds: int = 5) -> None:
        self.scrolls += 1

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

    def fetch_json(self, url: str, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        self.json_calls.append(url)
        return self.api_payload


# ---------------- 测试数据 ----------------


def video_aweme(aweme_id: str = "1001", desc: str = "测试作品",
                nickname: str = "测试作者") -> Dict[str, Any]:
    """视频作品样本。

    nickname 单独作为参数：抖音改昵称后，接口返回的 aweme.author.nickname
    就是新的名字，测试要用它模拟「改名后新下载的作品」。
    """
    return {
        "aweme_id": aweme_id,
        "desc": desc,
        "create_time": 1700000000,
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


def make_service(tmp: Path, browser: FakeBrowser, fetcher: FakeFetcher,
                 ask_text: str = "") -> DownloadService:
    db = ConfigDB(tmp / "test.db")
    db.init_schema(auto_migrate=False)
    db.save_download_settings(save_dir=str(tmp / "video"), thread_count=3)
    logs: List[str] = []
    ctx = CallbackContext(
        on_log=lambda m, l: logs.append(m),
        on_ask=lambda p: ask_text,
    )
    service = DownloadService(browser=browser, fetcher=fetcher, db=db, context=ctx)
    service._logs = logs  # type: ignore[attr-defined]
    return service


# ---------------- 测试 ----------------


def test_home() -> None:
    print("[1] 主页作品")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[payload([video_aweme()])])
        fetcher = FakeFetcher()
        service = make_service(tmp, browser, fetcher)

        stats = service.download_home("https://www.douyin.com/user/MS4wLjABAAAA")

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
    print("\n[2] 粘贴整段分享文案")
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
    print("\n[2b] 命令行 --url 直接传整段分享文案")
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
    print("\n[3] 喜欢列表")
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
    print("\n[4] 合集")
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


def test_favorite() -> None:
    print("\n[5] 收藏")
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
    print("\n[6] 批量下载")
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
    print("\n[7] 批量中的错误标记")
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
    print("\n[8] 停止令牌")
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
    print("\n[9] 连续无数据应抛出 NoneDataError")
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


def test_image_album() -> None:
    print("\n[10] 图集作品")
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
    print("\n[11] 编码选择：最佳画质避开 HEVC")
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

    item = MediaItem.from_aweme(hevc_aweme(), best_quality=True)
    check("最佳画质默认避开 HEVC",
          item.video_url.endswith("h264.mp4"), item.video_url)
    item = MediaItem.from_aweme(hevc_aweme(), best_quality=True, prefer_h264=False)
    check("关闭避开后仍选最高码率（HEVC）",
          item.video_url.endswith("hevc.mp4"), item.video_url)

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


def main() -> int:
    test_home()
    test_share_text()
    test_cli_share_text()
    test_like()
    test_collection()
    test_favorite()
    test_batch()
    test_batch_error_mark()
    test_cancel()
    test_no_data()
    test_image_album()
    test_codec_choice()
    print("\n" + "=" * 60)
    print(f"结果：通过 {PASSED}，失败 {FAILED}")
    print("=" * 60)
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
