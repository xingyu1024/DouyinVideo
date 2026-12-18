# -*- coding: utf-8 -*-
"""敏感字段静态保护：Windows 上用 DPAPI 加密，其他平台保持可读回退。"""

from __future__ import annotations

import base64
import ctypes
import sys
from ctypes import wintypes
from typing import Optional

_PREFIX = "dpapi:"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _is_windows() -> bool:
    return sys.platform == "win32"


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    in_blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    func = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = func(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        1,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"DPAPI {'protect' if protect else 'unprotect'} failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def protect_secret(value: str) -> str:
    """加密单个敏感字符串；空串与已有密文原样返回。"""
    if not value or value.startswith(_PREFIX) or not _is_windows():
        return value
    try:
        raw = _dpapi(value.encode("utf-8"), True)
    except Exception:  # noqa: BLE001 - 非 Windows 或 DPAPI 不可用时保持可运行
        return value
    return _PREFIX + base64.b64encode(raw).decode("ascii")


def unprotect_secret(value: Optional[str]) -> str:
    """解密；历史明文与无前缀值原样返回。"""
    if not value:
        return ""
    if not value.startswith(_PREFIX) or not _is_windows():
        return value
    try:
        raw = base64.b64decode(value[len(_PREFIX):])
        return _dpapi(raw, False).decode("utf-8")
    except Exception:  # noqa: BLE001 - 损坏密文不让整个读取流程崩掉
        return ""
