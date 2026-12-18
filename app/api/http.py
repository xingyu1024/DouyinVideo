# -*- coding: utf-8 -*-
"""本地 API 的 HTTP 协议常量与纯函数工具。"""

from __future__ import annotations

import hmac
import re
import urllib.parse

from core.protocol import VIEW_PAGE_PATH

# 查询串里带 token 的接口只有这两个：EventSource 与 <img>/<video> 的 src
# 设不了自定义 header；其余 /api/* 只认 X-Auth-Token。
QUERY_TOKEN_PATHS = ("/api/events", "/api/media")

# 只回显环回 http 来源（开发态 vite 跨源需要；生产态同源不需要 CORS）。
_LOOPBACK_ORIGIN = re.compile(r"^http://(?:127\.0\.0\.1|localhost)(?::\d{1,5})?$")

# 请求体上限（/api/cookies/import 量级几十 KB，2 MB 留足余量）。
MAX_BODY_BYTES = 2 * 1024 * 1024

# 单次查询最多取回的行数上限。
MAX_ROWS = 2000
MAX_PAGE_SIZE = 200

# /api/browser/open 的落点白名单（协议 + 主机两层）。
OPEN_URL_HOSTS = ("douyin.com", "iesdouyin.com")
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")

# 连接与 SSE 的超时/心跳。
SOCKET_TIMEOUT = 20.0
SSE_PING_INTERVAL = 15.0


class _BodyTooLarge(Exception):
    """请求体超过 MAX_BODY_BYTES，由 do_POST 翻成 413。"""

    def __init__(self, length: int) -> None:
        super().__init__(f"请求体 {length} 字节，超过 {MAX_BODY_BYTES} 上限")
        self.length = length


def _open_url_ok(url: str) -> bool:
    """URL 是否可以交给内嵌浏览器导航。解析不出来一律否。"""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        return False
    if any(host == domain or host.endswith("." + domain) for domain in OPEN_URL_HOSTS):
        return True
    if host in _LOOPBACK_HOSTS and parts.path.rstrip("/") == VIEW_PAGE_PATH:
        return True
    return False


def _same_token(provided: str, expected: str) -> bool:
    """常量时间比 token（bytes 版，逐字节比到底，不提前返回）。"""
    return hmac.compare_digest((provided or "").encode("utf-8"),
                               (expected or "").encode("utf-8"))


def _etag_matches(header: str, etag: str) -> bool:
    """`If-None-Match` 的弱比较：认 `*`、逗号分隔与 `W/` 前缀。"""
    text = (header or "").strip()
    if not text:
        return False
    wanted = etag.removeprefix("W/").strip('"')
    for item in text.split(","):
        if item.strip().removeprefix("W/").strip('"') == wanted:
            return True
    return False
