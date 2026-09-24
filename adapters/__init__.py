# -*- coding: utf-8 -*-
"""
适配器层：具体实现核心层定义的端口。

核心层（core/）不 import playwright / requests / rich / flet，
只有这里的适配器依赖它们。换实现（例如换成 DrissionPage、httpx、Flet UI）
只需要新增一个适配器，核心代码不动。
"""

from .terminal_context import TerminalUI
from .browser import PlaywrightBrowser
from .fetcher import RequestsFetcher, DEFAULT_HEADERS

__all__ = ["TerminalUI", "PlaywrightBrowser", "RequestsFetcher", "DEFAULT_HEADERS"]
