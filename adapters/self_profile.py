# -*- coding: utf-8 -*-
"""账号个人页取数：把"当前登录的是谁"读出来。

为什么单开一个模块：昵称与头像是**账号自己的**信息，跟采集/下载那条链无关，
而它俩此前只有一个来源 —— `PlaywrightBrowser.read_self_profile()`，那条要求
浏览器正停在 `/user/self`，而且只在**内核自己驱动浏览器**（CLI / 诊断）时才跑。
Electron 接管模式下内核连不到那个持久化分区（N10），所以真机界面上
`account_nickname` 一直是空的 —— 侧栏只能显示一个兜底的「抖」字。

这里改成"带库里那份 cookie 裸 GET 一次个人页"：走的是 `adapters/fetcher.py`
同一套浏览器风格头，页面数据仍交给 `AuthorInfo.from_front_page` 解析
（不另写一份 DOM 选择器，抖音改版时只有一处要跟）。

失败一律回 `None`：没登录、被风控、抖音改版、离线都走这里 —— 调用方把它当
"还没有账号信息可显示"，不要当错误。
"""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any, Dict, Optional

from core.domain import AuthorInfo

from .fetcher import DEFAULT_HEADERS

SELF_PROFILE_URL = "https://www.douyin.com/user/self"

# 抖音把首屏数据塞在这两个带 id 的 JSON script 里（与 front_page_data 认的那两个一致）。
SSR_SCRIPT_IDS = ("RENDER_DATA", "_ROUTER_DATA")

_SCRIPT_RE = re.compile(
    r'<script[^>]*\bid="(?P<sid>[^"]+)"[^>]*>(?P<body>.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)


def extract_ssr_data(html: str) -> Optional[Dict[str, Any]]:
    """从整页 HTML 里取出 RENDER_DATA / _ROUTER_DATA。

    `RENDER_DATA` 是 URL 编码过的（浏览器侧那份靠 `unquote` 解），`_ROUTER_DATA`
    不是 —— 所以两种读法都试一遍，先按原文再按解码后。哪个能成用哪个。
    """
    if not html:
        return None
    for match in _SCRIPT_RE.finditer(html):
        if match.group("sid") not in SSR_SCRIPT_IDS:
            continue
        body = (match.group("body") or "").strip()
        if not body:
            continue
        for candidate in (body, urllib.parse.unquote(body)):
            try:
                data = json.loads(candidate)
            except Exception:  # noqa: BLE001 - 换下一种读法
                continue
            if isinstance(data, dict) and data:
                return data
    return None


def fetch_self_profile(cookie_header: str, timeout: int = 10, on_log=None,
                       opener=None) -> Optional[Dict[str, str]]:
    """用 name=value; 形式的 cookie 读一次个人页，回 {nickname, avatar_url, sec_uid}。

    `on_log(message, level)` 只记一句人话，不抛：这条链上任何一步失败都不该影响
    界面 —— 侧栏那枚头像少一张图，不值得让一次 cookie 同步跟着报错。
    `opener` 是给测试留的注入口（默认用 requests 的模块对象）。
    """
    if not cookie_header:
        return None

    def log(message: str, level: str = "info") -> None:
        if on_log:
            try:
                on_log(message, level)
            except Exception:  # noqa: BLE001 - 日志失败不影响取数本身
                pass

    try:
        import requests

        headers = dict(DEFAULT_HEADERS)
        headers["cookie"] = cookie_header
        resp = (opener or requests).get(
            SELF_PROFILE_URL, headers=headers, timeout=timeout, allow_redirects=True)
        # 不显式定编码会 mojibake：响应头里没带 charset，requests 默认按
        # ISO-8859-1 解，昵称就变成一串重音符号 —— 存进库之后更难发现。
        resp.encoding = "utf-8"
        data = extract_ssr_data(resp.text or "")
    except Exception as exc:  # noqa: BLE001 - 网络/解析失败都只是"没读到"
        log(f"读取账号信息失败（{exc}）", "warn")
        return None

    author = AuthorInfo.from_front_page(data or {})
    if author is None or author.nickname in ("", "Unknown"):
        # 未登录时这一页会跳去登录墙，SSR 里没有本人节点 —— 不是故障。
        return None
    return {
        "nickname": author.nickname,
        "avatar_url": author.avatar_url or "",
        "sec_uid": author.sec_uid or "",
    }
