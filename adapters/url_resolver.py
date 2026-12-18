# -*- coding: utf-8 -*-
"""短链展开适配器：唯一允许在链接识别链路里发 HTTP 的地方。"""

from __future__ import annotations

from typing import Optional

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def resolve_short(url: str, headers: Optional[dict] = None, timeout: int = 10) -> str:
    """把 v.douyin.com 短链解析成最终 URL；失败时原样返回。"""
    try:
        import requests

        resp = requests.get(
            url,
            headers=headers or {"User-Agent": _DEFAULT_UA},
            timeout=timeout,
            allow_redirects=True,
        )
        return resp.url or url
    except Exception:  # noqa: BLE001 - 展开失败不阻断调用方
        return url
