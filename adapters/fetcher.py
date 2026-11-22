# -*- coding: utf-8 -*-
"""
网络适配器：基于 requests 的文件下载。

- 先写 .part 临时文件再原子改名，避免中断留下半截文件被当成已下载。
- 指数退避重试，等待期间可被取消令牌打断。
- 每个线程独享一个 Session（requests 的 Session 不是线程安全的）。
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, Optional

import requests

from core.cancel import CancelledError
from core.domain import DEFAULT_REFERER, DOWNLOAD_KINDS, DownloadJob, DownloadResult
from core.ports import CancellationTokenPort, DownloadObserver, FetcherPort, NullObserver

# 这些 kind 下载的都是磁盘上的媒体文件。它们收到 text/html 一定是风控/登录页，
# 见 _stream_to_file 里的判定。集合来自 core.domain 的单一来源，不再本地抄一份。
MEDIA_KINDS = frozenset(DOWNLOAD_KINDS)

# 抖音 CDN 靠 Referer 做防盗链：不带就是 403（实测确认）。
# 反过来，带上"浏览器导航风格"的完整头（authority / sec-fetch-dest: document 等）
# 反而更容易被判定为异常——authority 是 HTTP/2 伪头，requests 走 HTTP/1.1 会把它
# 当普通头发给 CDN，语义是错的。所以媒体下载只保留最小必要头。
DEFAULT_HEADERS = {
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "accept": "*/*",
    "accept-language": "zh-CN,zh;q=0.9",
    "referer": DEFAULT_REFERER,
}

# 视频文件的"能不能播"由容器里的 sample entry 决定，与扩展名无关。
# 这四个是 Electron/Chromium 认识的：hvc1/hev1 = HEVC，avc1 = H.264，av01 = AV1。
PLAYABLE_VIDEO_CODECS = ("hvc1", "hev1", "avc1", "av01")
# 抖音会发、但 Chromium 没有解码器的：bvc2 = ByteVC2（2026-10-17 真机遇到）。
# 这类流**不报错**：容器读得完、尺寸也对，只是解不出画面 —— 用户看到的是
# "只有声音没有视频"。存下来还会被 skip_existing 永久保活，所以必须在落盘时判掉。
UNPLAYABLE_VIDEO_CODECS = ("bvc2",)


class UnplayableCodecError(RuntimeError):
    """视频流本身能下完，但编码解不了（如 ByteVC2）：不值得重试。"""


class RequestsFetcher(FetcherPort):
    """requests 实现的下载器。"""

    def __init__(
        self,
        headers: Optional[Dict[str, str]] = None,
        timeout: int = 60,
        retries: int = 3,
        chunk_size: int = 64 * 1024,
        skip_existing: bool = True,
        on_log=None,
    ) -> None:
        self.headers = dict(headers or DEFAULT_HEADERS)
        self.timeout = max(5, int(timeout))
        self.retries = max(0, int(retries))
        self.chunk_size = max(1024, int(chunk_size))
        self.skip_existing = skip_existing
        self._on_log = on_log
        self._local = threading.local()

    # ---------- 内部 ----------

    def _session(self) -> requests.Session:
        """每线程一个 Session；每次取用都同步一次 headers（cookie 会刷新）。"""
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            self._local.session = session
        session.headers.update(self.headers)
        return session

    def _log(self, message: str, level: str = "warn") -> None:
        if not self._on_log:
            return
        try:
            self._on_log(message, level)
        except TypeError:  # 兼容只接受一个参数的旧回调
            self._on_log(message)

    @staticmethod
    def _sleep(token: Optional[CancellationTokenPort], seconds: float) -> bool:
        """可中断 sleep，返回 True 表示被取消。"""
        if seconds <= 0:
            return bool(token and token.is_cancelled())
        if token is not None and hasattr(token, "wait"):
            return bool(token.wait(seconds))
        time.sleep(seconds)
        return bool(token and token.is_cancelled())

    # ---------- FetcherPort ----------

    def set_headers(self, headers: Dict[str, str]) -> None:
        self.headers.update(headers or {})

    def configure(
        self,
        timeout: Optional[int] = None,
        retries: Optional[int] = None,
        chunk_size: Optional[int] = None,
        skip_existing: Optional[bool] = None,
    ) -> None:
        if timeout is not None:
            self.timeout = max(5, int(timeout))
        if retries is not None:
            self.retries = max(0, int(retries))
        if chunk_size is not None:
            self.chunk_size = max(1024, int(chunk_size))
        if skip_existing is not None:
            self.skip_existing = bool(skip_existing)

    @staticmethod
    def sniff_video_codec(path: str) -> str:
        """读文件头认视频编码（fourcc）。认不出返回空串。

        只读前 64KB：抖音的 mp4 都是 moov 在前（实测），`stsd` 里的 sample entry
        四个字母就在开头这段。认不出时**当没事**——判"能不能播"只在拿到确定证据
        时才下结论，不能因为布局不同就把正常文件拒了。
        """
        try:
            with open(path, "rb") as handle:
                head = handle.read(65536)
        except OSError:
            return ""
        for codec in UNPLAYABLE_VIDEO_CODECS + PLAYABLE_VIDEO_CODECS:
            if codec.encode("ascii") in head:
                return codec
        return ""

    def download(
        self,
        job: DownloadJob,
        observer: Optional[DownloadObserver] = None,
        slot: int = 0,
        token: Optional[CancellationTokenPort] = None,
    ) -> DownloadResult:
        observer = observer or NullObserver()
        dest = job.dest

        # 画质升级任务（job.overwrite）要就地换掉同名旧文件：跳过只判"文件在不在"，
        # 而升级恰恰是"文件在、但要覆盖"。落盘仍是 .part→成功后 os.replace，
        # 中途失败只清 .part、旧文件原封不动，所以不预先删旧文件。
        if (self.skip_existing and not job.overwrite
                and os.path.exists(dest) and os.path.getsize(dest) > 0):
            return DownloadResult(job=job, ok=True, skipped=True,
                                  size=os.path.getsize(dest))

        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
        part = dest + ".part"
        headers = dict(self.headers)
        if job.headers:
            headers.update(job.headers)

        last_error = ""
        next_url = job.url_for_attempt(1)
        for attempt in range(self.retries + 1):
            if token and token.is_cancelled():
                self._remove(part)
                return DownloadResult(job=job, ok=False, error="已取消", cancelled=True)
            # 重试换一个 CDN 节点：抖音偶发对某个节点返回 403，换一个常常立刻成功
            current = job.url_for_attempt(attempt)
            try:
                size = self._stream_to_file(current, job, part, headers,
                                            observer, slot, token)
                if size < job.min_size:
                    self._remove(part)
                    last_error = f"文件异常，仅 {size} 字节"
                    raise ValueError(last_error)
                os.replace(part, dest)
                if job.kind == "video":
                    codec = self.sniff_video_codec(dest)
                    if codec in UNPLAYABLE_VIDEO_CODECS:
                        # 下完了也播不了：删掉并直接失败，别让它长成"下好了"的记录。
                        # 不重试 —— 字节已经完整，重试只会拿到同一种流。
                        self._remove(dest)
                        raise UnplayableCodecError(
                            f"这段视频是 {codec} 编码（ByteVC2），内置播放器解不了，"
                            "已丢弃；换一条作品或稍后重试"
                        )
                observer.on_finish(slot, DownloadResult(job=job, ok=True, size=size))
                return DownloadResult(job=job, ok=True, size=size)
            except UnplayableCodecError as exc:
                last_error = str(exc)
                self._remove(part)
                result = DownloadResult(job=job, ok=False, error=last_error)
                observer.on_finish(slot, result)
                return result
            except CancelledError:
                # 用户点了停止：立刻收工，别把它当成一次可重试的失败
                self._remove(part)
                return DownloadResult(job=job, ok=False, error="已取消", cancelled=True)
            except Exception as exc:  # noqa: BLE001 - 统一转成失败结果
                last_error = str(exc) or exc.__class__.__name__
                self._remove(part)
                if attempt >= self.retries:
                    break
                wait_seconds = 5 + 10 * attempt  # 5s / 15s / 25s ...
                tip = ""
                if len(job.urls) > 1:
                    tip = f"，下次换节点（{self._host(next_url)}）"
                    next_url = job.url_for_attempt(attempt + 2)
                self._log(f"{job.title} 第 {attempt + 1} 次失败（{last_error}）"
                          f"{tip}，{wait_seconds}s 后重试")
                if self._sleep(token, wait_seconds):
                    return DownloadResult(job=job, ok=False, error="已取消",
                                          cancelled=True)

        result = DownloadResult(job=job, ok=False, error=last_error or "下载失败")
        observer.on_finish(slot, result)
        return result

    def _stream_to_file(
        self,
        url: str,
        job: DownloadJob,
        part: str,
        headers: Dict[str, str],
        observer: DownloadObserver,
        slot: int,
        token: Optional[CancellationTokenPort],
    ) -> int:
        session = self._session()
        with session.get(url, headers=headers, stream=True, timeout=self.timeout) as resp:
            content_type = (resp.headers.get("content-type") or "").split(";")[0].strip()
            length = resp.headers.get("content-length") or "-"
            self._log(
                f"[诊断] {job.kind} HTTP {resp.status_code} type={content_type or '未知'} "
                f"len={length} host={self._host(url)}",
                "debug",
            )
            if resp.status_code >= 400:
                # 带上状态码与响应类型，日志里一眼能看出是 403 风控还是 404 失效
                raise RuntimeError(
                    f"HTTP {resp.status_code}"
                    f"（{content_type or '无 content-type'}，{self._host(url)}）"
                )
            if job.kind in MEDIA_KINDS and content_type.startswith("text/html"):
                # 必须失败，不能只 warn：抖音的登录/验证页有几十 KB，能过
                # min_file_size 那道闸（图片/封面/音乐的阈值是 0），于是整页 HTML
                # 会被写成 .mp4/.jpeg 并记为成功 —— 而且 skip_existing 让它永远
                # 不会重下。抛出去才会走重试/换节点，最后如实报错。
                raise RuntimeError(
                    f"返回的是 HTML 页面而不是媒体文件（{content_type}，"
                    f"{self._host(url)}）：多半是 cookie 失效或触发风控"
                )
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", 0) or 0)
            # 声明长度与实际字节数要对上（缺了这道闸，一个被中途截断的响应
            # 也能"原子改名成功"：文件在、记录成功，其实尾巴没了，而
            # skip_existing 会让它永远不重下 —— 与 ByteVC2 同一种事故形状）。
            # `requests` 自己会在 IncompleteRead 时抛，但它只认"没压缩、没分块"的
            # 那一路；这里补的是**内核自己的账**，与它是否抛无关。
            # `Content-Encoding` 非 identity 时声明的是压缩后长度、写的是解压后
            # 字节，两者本来就对不上，跳过（那一档交给 requests 的 IncompleteRead）。
            encoded = (resp.headers.get("content-encoding") or "").strip().lower()
            encodable = encoded not in ("", "identity")
            observer.on_start(slot, job, total)
            written = 0
            with open(part, "wb") as handle:
                try:
                    for chunk in resp.iter_content(chunk_size=self.chunk_size):
                        if token and token.is_cancelled():
                            # 用 CancelledError 而不是普通异常：download() 里它走"立刻
                            # 收工"分支，不会被当成一次可重试的失败
                            raise CancelledError("已取消")
                        if not chunk:
                            continue
                        handle.write(chunk)
                        written += len(chunk)
                        observer.on_progress(slot, len(chunk))
                except requests.exceptions.ChunkedEncodingError as exc:
                    # urllib3 2.x 默认核对 Content-Length，截断在这里就会炸成
                    # `Connection broken: IncompleteRead(...)`。语义没错，但它会原样
                    # 进日志与重试提示（"第 1 次失败（Connection broken: …）"），
                    # 用户看不懂是哪一边的问题。统一翻成一句人话，附带已收字节数。
                    raise RuntimeError(
                        f"传输被截断：{written} 字节后连接断开"
                        + (f"（对端声明 {total} 字节）" if total else "")
                        + f"，{self._host(url)}"
                    ) from exc
            if total and not encodable and written != total:
                raise RuntimeError(
                    f"传输被截断：收到 {written} 字节，对端声明 {total} 字节"
                    f"（{self._host(url)}）"
                )
            return written

    @staticmethod
    def _host(url: str) -> str:
        try:
            from urllib.parse import urlparse

            return urlparse(url).hostname or "?"
        except Exception:  # noqa: BLE001
            return "?"

    @staticmethod
    def _remove(path: str) -> None:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    def fetch_json(self, url: str, headers: Optional[Dict[str, str]] = None,
                   token: Optional[CancellationTokenPort] = None) -> Dict[str, Any]:
        """请求接口并返回 dict（合集列表用）。

        带重试：合集分页循环一遇到异常就整趟收工（见 download_service
        `_download_from_api`），单发一次太脆 —— 一次瞬时 403 / 连接重置就废掉
        整个合集。退避节奏与 download() 一致。

        `token` 与 download() 同义：退避等待走可中断的 `_sleep`，
        用户点了停止不必等这 5/15/25 秒走完。被取消时抛 CancelledError，
        由调用方按"停止"处理（不是一次可重试的失败）。
        """
        merged = dict(self.headers)
        if headers:
            merged.update(headers)
        last_error = ""
        for attempt in range(self.retries + 1):
            if token is not None and token.is_cancelled():
                raise CancelledError("已取消")
            try:
                resp = self._session().get(url, headers=merged, timeout=self.timeout)
                self._log(f"[诊断] 接口 HTTP {resp.status_code} host={self._host(url)}",
                          "debug")
                # 4xx 是"再发一次也是同样结果"的错（频控/下架/cookie 失效），
                # 退避 5/15/25 秒只是白等。立即退出，把真实原因摆给调用方；
                # 5xx 与网络异常才值得走重试。
                if 400 <= resp.status_code < 500:
                    raise _FatalStatusError(
                        f"接口返回 HTTP {resp.status_code}（{self._host(url)}）"
                    )
                if resp.status_code >= 500:
                    raise RuntimeError(
                        f"接口返回 HTTP {resp.status_code}（{self._host(url)}）"
                    )
                return resp.json()
            except CancelledError:
                raise
            except _FatalStatusError as exc:
                last_error = str(exc)
                break
            except Exception as exc:  # noqa: BLE001 - 统一转成重试/最终失败
                last_error = str(exc) or exc.__class__.__name__
                if attempt >= self.retries:
                    break
                wait_seconds = 5 + 10 * attempt  # 5s / 15s / 25s ...
                self._log(f"接口请求失败（{last_error}），{wait_seconds}s 后重试")
                if self._sleep(token, wait_seconds):
                    raise CancelledError("已取消")
        raise RuntimeError(last_error or "接口请求失败")


class _FatalStatusError(Exception):
    """HTTP 4xx 专用的"不要重试"标记（内部用，不外抛）。"""
