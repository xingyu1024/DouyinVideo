# -*- coding: utf-8 -*-
"""API 层的路径护栏与媒体类型白名单。"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

# 预览接口按后缀猜 Content-Type。没列进来的一律 octet-stream ——
# <img>/<video> 认不出来时自己会报错，界面那边有兜底提示。
MEDIA_TYPES: Dict[str, str] = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
    ".webm": "video/webm", ".mkv": "video/x-matroska",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp",
    ".avif": "image/avif", ".heic": "image/heic",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac",
    ".wav": "audio/wav", ".flac": "audio/flac", ".ogg": "audio/ogg",
}

# 同一张表兼作放行名单：`/api/media` 与「用系统程序打开」只认这些后缀。
# 数据根里躺着 config\config.db（会话 cookie 明文）与 Log\，只按"落在某个根以内"
# 判定的话，一个 token 就能把库整份下载走（实测确实回 200 带正文）。
PREVIEW_SUFFIXES = frozenset(MEDIA_TYPES)


def previewable(path: Path) -> bool:
    """这个文件允不允许被 `/api/media` 读出来，或交给系统默认程序打开。"""
    return path.suffix.lower() in PREVIEW_SUFFIXES


def _resolve_fast(path: Path) -> Optional[Path]:
    """解析真实路径（跟随符号链接），尽量只做一次系统调用。"""
    if os.name == "nt":
        try:
            import nt
            raw = nt._getfinalpathname(str(path))
        except (ImportError, AttributeError, OSError, ValueError):
            pass
        else:
            if raw.startswith("\\\\?\\UNC\\"):
                raw = "\\\\" + raw[8:]
            elif raw.startswith("\\\\?\\"):
                raw = raw[4:]
            return Path(raw)
    try:
        return Path(path).resolve()
    except OSError:
        return None


@lru_cache(maxsize=256)
def _resolved_root(text: str) -> Optional[Path]:
    """根目录的解析结果缓存。"""
    return _resolve_fast(Path(text))


def _within(path: Path, root: Path) -> bool:
    """path 是否落在 root 之内（含 root 自身），必须按路径语义判断。"""
    resolved = _resolve_fast(Path(path))
    base = _resolved_root(str(root))
    return resolved is not None and base is not None and resolved.is_relative_to(base)


def _within_any(path: Path, roots: List[Path]) -> bool:
    """`any(_within(path, root) for root in roots)`，待判路径只 resolve 一次。"""
    resolved = _resolve_fast(Path(path))
    if resolved is None:
        return False
    for root in roots:
        base = _resolved_root(str(root))
        if base is not None and resolved.is_relative_to(base):
            return True
    return False
