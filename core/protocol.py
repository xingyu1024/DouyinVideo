# -*- coding: utf-8 -*-
"""跨进程协议常量（Electron 外壳与 Python 内核共用）。"""

from __future__ import annotations

# Electron 内嵌浏览器视图先加载的本地占位页路径标记；内核按它从 CDP target 中认页面。
BROWSER_VIEW_MARKER = "__browser_view"
VIEW_PAGE_PATH = f"/{BROWSER_VIEW_MARKER}"
