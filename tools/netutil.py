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

import urllib.parse

from core.env import PROXY_ENV_KEYS, clear_proxy_env, strip_proxy_env  # noqa: F401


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
