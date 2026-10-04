# -*- coding: utf-8 -*-
"""下载服务门面：公开入口保持在原模块路径。"""

from ._constants import (
    FAVORITE_URL,
    LISTEN_PATHS,
    MAX_EMPTY_ROUNDS,
    MODE_DIRS,
    MODE_LABELS,
    SELF_URL,
    SETTLE_AFTER_GOTO,
    SETTLE_AFTER_TAB_SWITCH,
    SSR_POLL_INTERVAL,
)
from .service import DownloadService

__all__ = [
    "DownloadService",
    "MODE_LABELS",
    "MODE_DIRS",
    "LISTEN_PATHS",
    "MAX_EMPTY_ROUNDS",
    "SELF_URL",
    "FAVORITE_URL",
    "SETTLE_AFTER_GOTO",
    "SETTLE_AFTER_TAB_SWITCH",
    "SSR_POLL_INTERVAL",
]
