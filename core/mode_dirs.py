# -*- coding: utf-8 -*-
"""下载模式与磁盘目录名的唯一来源。

显示名（MODE_LABELS）与磁盘目录名（MODE_DIRS）刻意分开：改显示名不该让老目录
变成孤儿，但目录映射本身只能在这里定义一次。
"""

from __future__ import annotations

MODE_DIRS = {
    "home": "主页",
    "like": "喜欢",
    "collection": "合集",
    "favorite": "收藏",
    # 单条作品落在主页目录下：它本来就属于某个作者的主页
    "single": "主页",
}

# 作者目录可能出现在这些模式目录下（去重后的权威集合，供 AuthorRegistry 使用）
MODE_DIR_NAMES = tuple(dict.fromkeys(MODE_DIRS.values()))
