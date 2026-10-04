# -*- coding: utf-8 -*-
"""下载服务的等待与时间格式化入口。

测试只替换这里的 ``time``，无需逐个模块打补丁。生产代码也只在本地模块读取
时间，避免不同子模块各自持有一份被替换后互不同步的引用。
"""

from __future__ import annotations

import time
from typing import Any


def sleep(seconds: float) -> None:
    time.sleep(seconds)


def format_ts(timestamp: Any, pattern: str) -> str:
    return time.strftime(pattern, time.localtime(int(timestamp)))


__all__ = ["sleep", "format_ts"]
