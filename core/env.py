# -*- coding: utf-8 -*-
"""进程环境辅助：清理代理变量（Electron / Playwright 的本地 CDP 连接会读它）。"""

from __future__ import annotations

import os
from typing import Dict, List, Mapping, MutableMapping, Optional

PROXY_ENV_KEYS = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "all_proxy",
)


def clear_proxy_env(env: Optional[MutableMapping[str, str]] = None) -> List[str]:
    """就地清掉代理变量，返回被删除的键名。

    ``NO_PROXY`` / ``no_proxy`` 使用 ``setdefault``，不覆盖用户显式设置的值。
    这是进程级与子进程环境共用的唯一实现。
    """
    target: MutableMapping[str, str] = os.environ if env is None else env
    removed: List[str] = []
    for key in PROXY_ENV_KEYS:
        if target.pop(key, None) is not None:
            removed.append(key)
    target.setdefault("NO_PROXY", "*")
    target.setdefault("no_proxy", "*")
    return removed


def strip_proxy_env(env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """返回一份清掉代理变量的环境副本（不修改当前进程环境）。"""
    copied = dict(os.environ if env is None else env)
    clear_proxy_env(copied)
    return copied
