# -*- coding: utf-8 -*-
"""把下载记录里过期的 file_path 还原成盘上真实路径。

改名只挪磁盘目录、不改 `download_record.file_path`（数据层 §5「只改目录名，
不改已下载文件名」），于是老记录的路径永远停在**下载当时**的目录名：主播一改名，
整批记录就集体指向一个已经不存在的目录。读取侧要按档案当前的 `folder_name`
与改名履历里的历史目录名，把路径里那一段换掉再试一次。

这里只做路径计算，不碰 HTTP、不碰权限：护栏由调用方以 `allowed` 回调注入
（`/api/records`、`/api/media`、`/api/open` 的口径各自不同），免得 core 反过来
依赖 app.api。`tools/repair_record_paths.py` 复用同一份解析结果写回库，
保证「界面看到的」和「落库的」是同一个路径。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.paths import DATA_ROOT

#: 单个档案最多试几个候选目录名。改名几十次的主播不该把候选撑成一条长链。
MAX_FOLDER_CANDIDATES = 8
#: 别名表与解析结果的缓存寿命，与 `ApiApp._save_roots` 的 5 秒对齐。
TTL = 5.0
#: 解析缓存上限。只收失效记录（正常记录一次 stat 就返回，不进缓存），
#: 撑到上限就整份丢掉重来，比逐条淘汰简单，也不会无限涨。
MAX_CACHE = 2000

AliasMap = Dict[str, Dict[str, List[str]]]
Hit = Tuple[str, Path]


def build_aliases(db: Any) -> AliasMap:
    """一次查库建「旧目录名 → 候选目录名」表。

    `by_name` 给只有路径、拿不到档案身份的调用方（`/api/media`、`/api/open`）；
    `by_uid` 给拿得到 `author_sec_uid` 的调用方（`/api/records`），避免两位主播
    曾用过同一个旧目录名时互相串味。两次 SQL 查全表，别逐行查 —— 媒体库一页
    60 行，逐行查等于把 author 表扫 60 遍。

    候选顺序：当前 `folder_name` 优先，然后按履历倒序（最近的改名最可能是
    文件现在的落点）。库没就绪或结构太旧时退化成空表 = 不回退，不抛异常。
    """
    try:
        authors = db.conn.execute(
            "SELECT id, sec_uid, folder_name FROM author"
        ).fetchall()
        history = db.conn.execute(
            "SELECT author_id, old_folder, new_folder "
            "FROM author_nickname_history ORDER BY id DESC"
        ).fetchall()
    except Exception:  # noqa: BLE001 - 读不到就只走原路径
        return {"by_name": {}, "by_uid": {}}

    by_author: Dict[int, List[str]] = {}
    for h in history:
        by_author.setdefault(h["author_id"], [])
        by_author[h["author_id"]].extend([h["new_folder"], h["old_folder"]])

    by_uid: Dict[str, List[str]] = {}
    by_name: Dict[str, List[str]] = {}
    for a in authors:
        ordered: List[str] = []
        for raw in [a["folder_name"]] + by_author.get(a["id"], []):
            name = str(raw or "").strip()
            if name and name not in ordered:
                ordered.append(name)
            if len(ordered) >= MAX_FOLDER_CANDIDATES:
                break
        if not ordered:
            continue
        uid = str(a["sec_uid"] or "")
        if uid:
            by_uid[uid] = ordered
        for key in ordered:
            merged = by_name.setdefault(key, [])
            for name in ordered:
                if name not in merged:
                    merged.append(name)
            del merged[MAX_FOLDER_CANDIDATES:]
    return {"by_name": by_name, "by_uid": by_uid}


def replaced_paths(rel: str, aliases: AliasMap,
                   sec_uid: str = "") -> List[str]:
    """把路径里能对上别名的**目录段**换成候选名，产出待试的路径串。

    只动目录段、不动文件名：视频是 `video\\主页\\作者\\x.mp4`，图集是
    `video\\主页\\作者\\图集\\1.jpg`，作者名都在第 3 段；覆写过 `save_dir`
    的绝对路径同样成立。文件名恰好等于某个旧昵称时不会被误换。
    """
    parts = Path(rel).parts
    if len(parts) < 3:
        return []
    by_name = aliases.get("by_name", {})
    by_uid = aliases.get("by_uid", {})
    preferred = by_uid.get(str(sec_uid or "")) if sec_uid else None
    out: List[str] = []
    seen = set()
    for i in range(len(parts) - 1):
        key = parts[i]
        if key not in by_name:
            continue
        cands = preferred if (preferred and key in preferred) else by_name[key]
        for cand in cands:
            if cand == key:
                continue
            trial = list(parts)
            trial[i] = cand
            text = str(Path(*trial))
            if text in seen:
                continue
            seen.add(text)
            out.append(text)
    return out[:MAX_FOLDER_CANDIDATES]


class PathResolver:
    """读取侧回退解析：原路径 → 当前 folder_name → 历史目录名。

    正常记录一次 `is_file()` 命中就返回，不查库、不进缓存（稳态零开销）；
    只有失效记录才走别名表与解析缓存。返回 `(落库形式的路径串, 绝对路径)`：
    前者给 `/api/records` 回显和修复脚本写库，后者给 `/api/media`、`/api/open`
    读文件 —— 两者口径一致，不会出现「列表显示在、点开 404」。
    """

    def __init__(self, db: Any = None,
                 data_root: Optional[Path] = None,
                 ttl: float = TTL):
        self.db = db
        self.data_root = Path(data_root) if data_root else DATA_ROOT
        self.ttl = ttl
        self._aliases: Optional[AliasMap] = None
        self._aliases_at = 0.0
        self._cache: Dict[Tuple[str, str, str], Tuple[float, Optional[Hit]]] = {}

    def set_db(self, db: Any) -> None:
        self.db = db
        self.invalidate()

    def invalidate(self) -> None:
        """改名 / 改保存位置 / 重新下载后叫一声，别让救回的路径又变陈。"""
        self._aliases = None
        self._cache.clear()

    def _abs(self, text: str) -> Path:
        p = Path(text)
        return p if p.is_absolute() else self.data_root / p

    def _aliases_now(self) -> AliasMap:
        now = time.monotonic()
        if self._aliases is None or now - self._aliases_at >= self.ttl:
            self._aliases = (build_aliases(self.db) if self.db is not None
                             else {"by_name": {}, "by_uid": {}})
            self._aliases_at = now
        return self._aliases

    def resolve(self, rel: str, sec_uid: str = "",
                allowed: Optional[Callable[[Path], bool]] = None,
                guard: str = "") -> Optional[Hit]:
        """找出文件真正所在的位置；找不到（或护栏不放行）返回 None。

        `guard` 把三处口径隔开缓存：`records` 只判越界、`media` 还要媒体后缀、
        `open` 用的是含日志目录的另一份根。缓存里放的是「文件在哪」这个事实，
        但 allowed 每次都要重过，所以它是缓存的**一部分**，不是可省的一步。
        """
        text = str(rel or "").strip()
        if not text:
            return None
        direct = self._abs(text)
        try:
            if direct.is_file():
                return (text, direct) if (allowed is None or allowed(direct)) else None
        except OSError:
            return None

        uid = str(sec_uid or "")
        key = (text, uid, guard)
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached and now - cached[0] < self.ttl:
            hit = cached[1]
            if hit is None or allowed is None or allowed(hit[1]):
                return hit
            return None

        hit = self._resolve_stale(text, uid, allowed)
        if len(self._cache) >= MAX_CACHE:
            self._cache.clear()
        self._cache[key] = (now, hit)
        return hit

    def _resolve_stale(self, text: str, uid: str,
                       allowed: Optional[Callable[[Path], bool]]) -> Optional[Hit]:
        aliases = self._aliases_now()
        for variant in replaced_paths(text, aliases, uid):
            candidate = self._abs(variant)
            try:
                if not candidate.is_file():
                    continue
            except OSError:
                continue
            if allowed is not None and not allowed(candidate):
                continue
            return (variant, candidate)
        return None
