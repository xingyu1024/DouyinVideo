# -*- coding: utf-8 -*-
"""
启动时的环境引导：编码、Windows 控制台、代理清理。

只做"让程序能正常跑起来"的事，不放业务逻辑。被 main.py 和 server.py
在入口最开头调用，之后各走各的路。
"""

from __future__ import annotations

import os
import sys
from typing import List

# 代理环境变量统一清单：Electron 自起的 Chromium 与 Python 里的 Playwright
# 都会读它们，把本地回环的 CDP WebSocket 地址改写成代理端口。
PROXY_ENV_KEYS = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "all_proxy",
)


def fix_windows_encoding() -> None:
    """
    Windows 控制台中文输出兜底。

    cmd.exe 默认 code page 936 (GBK)，Python 的 stdout 编码会跟着走，
    打印中文就变乱码。三件事一起做：
      1. 强制设置 PYTHONUTF8 / PYTHONIOENCODING 环境变量（影响后续 import 的模块）
      2. 尝试把当前控制台切成 code page 65001 (UTF-8)
      3. 重配置 sys.stdout / sys.stderr 为 UTF-8 并启用 errors='replace'

    三件事都做也不会互相打架 —— 第 2 步可能在重定向场景下静默失败（无控制台），
    try/except 兜住就好。
    """
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

    if sys.platform != "win32":
        return

    # 2. 尝试切控制台 code page —— 只在真实附着控制台时有效
    try:
        import ctypes
        # 65001 = CP_UTF8
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:
        pass  # 无控制台时会炸，静默忽略

    # 3. 重配置 stdout/stderr —— 即使终端不支持 UTF-8，也退化成 replace 而不是乱码
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is None:
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def strip_proxy_env() -> List[str]:
    """
    清掉代理环境变量 —— Electron 自己起的 Chromium 和 Python 里的
    Playwright.connect_over_cdp() 都会读它们，把 CDP 的 WebSocket 地址
    改写成代理端口，表现为 socket hang up。

    POC 阶段已经踩过这个坑（docs/history/POC报告-嵌入浏览器与CDP.md §B.6.1，笔记 N13）：
    CDP 连接是本地回环，不应该走代理。

    返回被清掉的键名，调用方需要时可以提示用户。
    """
    removed: List[str] = []
    for key in PROXY_ENV_KEYS:
        if os.environ.pop(key, None) is not None:
            removed.append(key)
    # 用 setdefault：用户显式设过的 NO_PROXY 不覆盖
    os.environ.setdefault("NO_PROXY", "*")
    os.environ.setdefault("no_proxy", "*")
    return removed
