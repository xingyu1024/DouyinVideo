# -*- coding: utf-8 -*-
"""工具脚本共用的两个小函数。

都来自实际踩过的坑，各自都重复出现过两次以上，所以抽出来：

  strip_proxy_env —— 本机有 HTTP_PROXY=127.0.0.1:1604。Playwright 抓
      `/json/version` 时读它，返回的 webSocketDebuggerUrl 被改写成代理端口，
      表现为 `socket hang up` 连到一个陌生端口（POC 报告里有完整排查过程）。
      任何要连本机端口的脚本在动手前都得先清掉。

  safe_url —— `urllib.request` 只吃 ASCII URL。中文查询词（比如按昵称搜索）
      直接丢进去会抛 `'ascii' codec can't encode`，而且报错信息看着像服务端
      出错。浏览器里的 fetch 会自动编码，所以这是**测试脚本**特有的坑。
"""

from __future__ import annotations

import os
import urllib.parse
from typing import Dict, Optional

from app.bootstrap import PROXY_ENV_KEYS as PROXY_KEYS

# PROXY_KEYS 与进程级实现（app.bootstrap.strip_proxy_env）共用同一份清单，
# 避免两处各写一遍漏改。


def _clean(mapping: Dict[str, str]) -> Dict[str, str]:
    for key in PROXY_KEYS:
        mapping.pop(key, None)
    mapping["NO_PROXY"] = "*"
    return mapping


def clear_proxy_env() -> None:
    """**就地**清掉本进程的代理变量。

    Playwright 直接读 os.environ，所以调它之前必须先清——只清理一份副本
    是没用的。这条铁律在 POC 阶段查了一整轮（见 POC 报告）。
    """
    _clean(os.environ)


def strip_proxy_env(env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """返回一份拍掉代理变量的环境（用于启动子进程，不改自己的环境）。"""
    return _clean(dict(os.environ if env is None else env))


def safe_url(url: str) -> str:
    """把 URL 里的非 ASCII 字符转成百分号编码（query 里的中文、路径里的中文）。"""
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((
        parts.scheme,
        parts.netloc,
        urllib.parse.quote(parts.path, safe="/%"),
        urllib.parse.quote(parts.query, safe="=&%"),
        parts.fragment,
    ))
