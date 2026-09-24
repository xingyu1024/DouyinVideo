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

from core.domain import DEFAULT_REFERER, DownloadJob, DownloadResult
from core.ports import CancellationTokenPort, DownloadObserver, FetcherPort, NullObserver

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

    def download(
        self,
        job: DownloadJob,
        observer: Optional[DownloadObserver] = None,
        slot: int = 0,
        token: Optional[CancellationTokenPort] = None,
    ) -> DownloadResult:
        observer = observer or NullObserver()
        dest = job.dest

        if self.skip_existing and os.path.exists(dest) and os.path.getsize(dest) > 0:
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
                return DownloadResult(job=job, ok=False, error="已取消")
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
                observer.on_finish(slot, DownloadResult(job=job, ok=True, size=size))
                return DownloadResult(job=job, ok=True, size=size)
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
                    return DownloadResult(job=job, ok=False, error="已取消")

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
            if job.kind in ("video", "music", "image", "cover") \
                    and content_type.startswith("text/html"):
                self._log(
                    f"{job.title} 返回的不是媒体文件而是 HTML（{content_type}）："
                    f"多半是 cookie 失效或触发风控",
                    "warn",
                )
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", 0) or 0)
            observer.on_start(slot, job, total)
            written = 0
            with open(part, "wb") as handle:
                for chunk in resp.iter_content(chunk_size=self.chunk_size):
                    if token and token.is_cancelled():
                        raise RuntimeError("已取消")
                    if not chunk:
                        continue
                    handle.write(chunk)
                    written += len(chunk)
                    observer.on_progress(slot, len(chunk))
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

    def fetch_json(self, url: str, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        merged = dict(self.headers)
        if headers:
            merged.update(headers)
        resp = self._session().get(url, headers=merged, timeout=self.timeout)
        self._log(f"[诊断] 接口 HTTP {resp.status_code} host={self._host(url)}", "debug")
        if resp.status_code >= 400:
            raise RuntimeError(f"接口返回 HTTP {resp.status_code}（{self._host(url)}）")
        return resp.json()
