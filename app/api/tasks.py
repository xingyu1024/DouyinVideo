# -*- coding: utf-8 -*-
"""API 层的任务排队键、可续判定与模式集合。"""

from __future__ import annotations

from typing import Any, Dict
from urllib.parse import parse_qs, urlparse

from core.services.author_service import find_record_by_url
from core.url_parser import canonical_url, extract_sec_uid

QUEUEABLE_MODES = frozenset({
    "home", "like", "collection", "favorite", "my_like", "single",
    "author", "refresh",
})

SELF_MODES = frozenset({"favorite", "my_like"})
AUTHOR_KEYED_MODES = frozenset({"home", "author", "refresh", "like"})
_ID_KINDS = frozenset({"video", "note", "slide", "collection", "mix"})
RESUMABLE_MODES = frozenset({"home", "like", "favorite", "single", "collection"})


def path_ident(url: str) -> str:
    """从作品/合集地址里抠出那段 id；认不出来返回空串（不做猜测）。"""
    text = canonical_url(url)
    try:
        parsed = urlparse(text if "://" in text else "https://" + text)
    except Exception:  # noqa: BLE001 - 畸形地址交给调用方的兜底
        return ""
    seg = [s for s in (parsed.path or "/").split("/") if s]
    if len(seg) >= 2 and seg[0] in _ID_KINDS:
        return seg[1]
    query = parse_qs(parsed.query or "")
    for key in ("modal_id", "item_id", "mix_id", "collection_id"):
        value = (query.get(key) or [""])[0]
        if value:
            return value
    return ""


def queue_key(url: str, mode: str, db: Any = None) -> str:
    """排队去重键：同一个目标不排两次、不跑两次。"""
    target = (url or "").strip()
    if mode in SELF_MODES:
        return f"{mode}:self"
    if not target:
        return ""
    ident = ""
    if mode in AUTHOR_KEYED_MODES:
        ident = extract_sec_uid(target)
        if not ident and db is not None:
            try:
                record = find_record_by_url(db, target)
            except Exception:  # noqa: BLE001 - 查档失败不阻断任务提交
                record = None
            if record:
                ident = str(record.get("sec_uid") or "")
    else:
        ident = path_ident(target)
    return f"{mode}:{ident or canonical_url(target).strip().rstrip('/')}"


def run_resumable(row: Dict[str, Any]) -> bool:
    """这条任务历史能不能「继续」（内核与界面共用的同一判据）。"""
    return (str(row.get("status") or "") == "cancelled"
            and str(row.get("task_type") or "") in RESUMABLE_MODES)
