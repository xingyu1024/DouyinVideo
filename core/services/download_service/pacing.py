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


def monotonic() -> float:
    """单调时钟，用来算"还要等多久"。

    时间也统一从这里取：轮询等待的超时判定若自己 import time，测试里替换
    `pacing.time` 就只影响 sleep，算出来的 deadline 仍是真实时钟，
    于是一条本该秒过的用例会真的等满两秒。
    """
    return time.monotonic()


def format_ts(timestamp: Any, pattern: str) -> str:
    return time.strftime(pattern, time.localtime(int(timestamp)))


__all__ = ["sleep", "monotonic", "format_ts"]
