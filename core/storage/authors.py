# -*- coding: utf-8 -*-
"""主页档案与改名履历 mixin。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .constants import _now


class AuthorsMixin:
    """ConfigDB 的 author 表读写能力。"""

    # 可写字段白名单（含 END 内所有业务列，id/sec_uid/时间戳除外）
    AUTHOR_WRITABLE = (
        "user_id", "short_id", "nickname", "nickname_prev", "folder_name", "avatar_url",
        "homepage_url", "canonical_url", "total_works", "video_count", "image_count",
        "downloaded_count", "last_collect_at", "last_error", "enabled", "remark",
        "sort_order", "save_dir",
    )

    def get_author(self, author_id: int) -> Optional[Dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM author WHERE id = ?", (author_id,)).fetchone()
        return dict(row) if row else None

    def get_author_by_sec_uid(self, sec_uid: str) -> Optional[Dict[str, Any]]:
        if not sec_uid:
            return None
        row = self.conn.execute(
            "SELECT * FROM author WHERE sec_uid = ?", (sec_uid,)
        ).fetchone()
        return dict(row) if row else None

    def get_authors(self, only_enabled: bool = True) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM author"
        if only_enabled:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY sort_order, id"
        return [dict(r) for r in self.conn.execute(sql).fetchall()]

    # 主页清单的筛选档位。取值刻意与界面标签一一对应，
    # 界面不再自己造词，避免"标签叫下载中、实际查的是别的"这类错位。
    AUTHOR_FILTERS: Dict[str, str] = {
        "all": "",
        "incomplete": "(downloaded_count < total_works OR total_works = 0)",
        "complete": "total_works > 0 AND downloaded_count >= total_works",
        # 失败档只收仍启用的：检测更新判「用户不存在」会同时写 last_error 与
        # enabled=0，若这里不排掉停用行，同一人会在失败与已停用两档各出现一次。
        "failed": "enabled = 1 AND COALESCE(last_error, '') <> ''",
        "disabled": "enabled = 0",
    }

    def author_filter_counts(self) -> Dict[str, int]:
        """各筛选档位的条数，供界面标签上的角标直接用。

        一条 SQL 出全部档位（SUM(CASE WHEN …)），不是每个档位各扫一次表：
        `/api/authors` 每翻一页、每换一次筛选都会调它，5 次全表扫描是白烧的。
        条件片段仍取自 AUTHOR_FILTERS —— 不在这里另抄一份，否则筛选与角标会漂移。
        """
        parts = [
            f"SUM(CASE WHEN {where or '1'} THEN 1 ELSE 0 END) AS n_{key}"
            for key, where in self.AUTHOR_FILTERS.items()
        ]
        row = self.conn.execute(f"SELECT {', '.join(parts)} FROM author").fetchone()
        return {key: int(row[f"n_{key}"] or 0) for key in self.AUTHOR_FILTERS}

    # 排序档位。值直接是 ORDER BY 片段，所以只允许这张表里出现过的键 —— 界面传什么都进不来。
    AUTHOR_SORTS: Dict[str, str] = {
        "default": "sort_order, id",
        "works": "total_works DESC, id",
        "downloaded": "downloaded_count DESC, id",
        "nickname": "nickname COLLATE NOCASE, id",
    }

    def query_authors(
        self,
        page: int = 1,
        page_size: int = 20,
        status: str = "all",
        keyword: str = "",
        sort: str = "default",
    ) -> Dict[str, Any]:
        """分页查询主页清单。

        为什么在 SQL 里分页而不是全量发给界面：author 表会随着用户下载慢慢变长，
        界面上还有筛选与搜索，全量传输迟早会拖慢首屏。
        """
        page = max(1, int(page or 1))
        page_size = max(1, min(200, int(page_size or 20)))
        clauses: List[str] = []
        params: Dict[str, Any] = {}

        where = self.AUTHOR_FILTERS.get(status or "all", "")
        if where:
            clauses.append(where)

        text = (keyword or "").strip()
        if text:
            clauses.append("(nickname LIKE :kw OR homepage_url LIKE :kw "
                           "OR canonical_url LIKE :kw OR sec_uid LIKE :kw)")
            params["kw"] = f"%{text}%"

        tail = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        order = self.AUTHOR_SORTS.get(sort or "default", self.AUTHOR_SORTS["default"])
        total = int(self.conn.execute(
            f"SELECT COUNT(*) AS n FROM author{tail}", params
        ).fetchone()["n"])

        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        offset = (page - 1) * page_size
        rows = self.conn.execute(
            f"SELECT * FROM author{tail} ORDER BY {order} "
            "LIMIT :limit OFFSET :offset",
            {**params, "limit": page_size, "offset": offset},
        ).fetchall()
        return {
            "rows": [dict(r) for r in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": pages,
            "sort": sort if sort in self.AUTHOR_SORTS else "default",
            "counts": self.author_filter_counts(),
        }

    def upsert_author(self, sec_uid: str, nickname: str, folder_name: str = "",
                      homepage_url: str = "", canonical_url: str = "",
                      avatar_url: str = "", user_id: str = "", short_id: str = "",
                      total_works: Optional[int] = None,
                      ) -> Optional[Dict[str, Any]]:
        """按 sec_uid 建/改档案。

        只更新「容许变化」的信息，**不动昵称与 folder_name**
        （改名要走 `apply_nickname_change`，因为它必须连同磁盘目录一起处理）。
        sec_uid 与 nickname 任一为空时不建档——无法稳定追踪的作者没有档案价值。
        """
        if not sec_uid or not nickname:
            return None
        now = _now()
        row = self.get_author_by_sec_uid(sec_uid)
        with self.tx() as conn:
            if row is None:
                cur = conn.execute(
                    "INSERT INTO author (sec_uid, user_id, short_id, nickname, folder_name, "
                    "avatar_url, homepage_url, canonical_url, total_works, created_at, "
                    "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (sec_uid, user_id, short_id, nickname, folder_name or nickname, avatar_url,
                     homepage_url, canonical_url, total_works or 0, now, now),
                )
                author_id = cur.lastrowid
            else:
                author_id = row["id"]
                fields = {
                    "avatar_url": avatar_url or row["avatar_url"],
                    "homepage_url": homepage_url or row["homepage_url"],
                    "canonical_url": canonical_url or row["canonical_url"],
                    "user_id": user_id or row["user_id"],
                    "short_id": short_id or row["short_id"],
                }
                if total_works is not None:
                    fields["total_works"] = total_works
                fields["updated_at"] = now
                conn.execute(
                    "UPDATE author SET " + ", ".join(f"{k} = :{k}" for k in fields)
                    + " WHERE id = :id",
                    {**fields, "id": author_id},
                )
        return self.get_author(author_id)

    def update_author(self, author_id: int, **fields) -> Optional[Dict[str, Any]]:
        """白名单内字段更新，自动维护 updated_at。"""
        data = {k: v for k, v in fields.items() if k in self.AUTHOR_WRITABLE}
        if not data:
            return self.get_author(author_id)
        data["updated_at"] = _now()
        with self.tx() as conn:
            conn.execute(
                "UPDATE author SET " + ", ".join(f"{k} = :{k}" for k in data)
                + " WHERE id = :id",
                {**data, "id": author_id},
            )
        return self.get_author(author_id)

    def apply_nickname_change(self, author_id: int, nickname: str, folder_name: str,
                              renamed: bool = False) -> Optional[Dict[str, Any]]:
        """昵称改名落库：旧昵称进 nickname_prev，写改名履历并同步记录里的主播名。

        下载记录里的 `author_name` 也一并改名：它是显示与「按主播筛选」的来源，
        不同步的话主页清单已经是新名字、记录页与筛选却还停在旧名字上。
        """
        row = self.get_author(author_id)
        if not row:
            return None
        old_name, old_folder = row["nickname"], row["folder_name"]
        now = _now()
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO author_nickname_history (author_id, old_name, new_name, "
                "old_folder, new_folder, renamed, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (author_id, old_name, nickname, old_folder, folder_name, int(renamed), now),
            )
            conn.execute(
                "UPDATE author SET nickname = ?, nickname_prev = ?, folder_name = ?, "
                "updated_at = ? WHERE id = ?",
                (nickname, old_name, folder_name, now, author_id),
            )
            sec_uid = row["sec_uid"] or ""
            if sec_uid:
                conn.execute(
                    "UPDATE download_record SET author_name = ? "
                    "WHERE author_sec_uid = ? AND author_name <> ?",
                    (nickname, sec_uid, nickname),
                )
        return self.get_author(author_id)

    def bump_author_downloaded(self, author_id: int, delta: int) -> int:
        """累加已下载作品数，返回累加后的值。"""
        with self.tx() as conn:
            conn.execute(
                "UPDATE author SET downloaded_count = downloaded_count + ?, updated_at = ? "
                "WHERE id = ?",
                (int(delta), _now(), author_id),
            )
        row = self.get_author(author_id)
        return row["downloaded_count"] if row else 0

    def count_records_for_author(self, nickname: str, sec_uid: str = "") -> int:
        """按作者统计「已下载过」的作品数（去重到 aweme_id，排除失败）。

        用来在**新建档案**时回填 `downloaded_count`。不做这一步的话会出一个很怪的
        现象：磁盘上明明有 101 个文件、下载记录里也一条条都在，但界面刚建好的档案
        显示「已下载 0」—— 因为 `downloaded_count` 是增量字段，只在本次真下载时增长，
        而重跑采集时作品全被 `skip_existing` 跳过，增量为 0。

        匹配规则（按记录逐条判断，不是全局二选一）：
        - 记录里**有** sec_uid → 只认 sec_uid，同名不同人不会串；
        - 记录里**没有** sec_uid（建档一直失败的那批老数据）→ 退化成按昵称认。

        老数据没有 sec_uid 是既成事实：早期建档因字段命名问题一直没成功，
        `_record_row` 拿不到 `last_author_record` 就写不进 sec_uid。所以只按
        sec_uid 匹配会一条都回填不到 —— 那这个回填就等于没做。
        """
        uid = (sec_uid or "").strip()
        name = (nickname or "").strip()
        if not uid and not name:
            return 0
        sql = ("SELECT COUNT(DISTINCT aweme_id) FROM download_record "
               "WHERE status <> 'failed' AND ("
               "  (author_sec_uid <> '' AND author_sec_uid = ?)"
               "  OR (author_sec_uid = '' AND author_name = ?)"
               ")")
        row = self.conn.execute(sql, (uid, name)).fetchone()
        return int(row[0]) if row else 0

    def mark_author_error(self, author_id: int, message: str) -> None:
        with self.tx() as conn:
            conn.execute(
                "UPDATE author SET last_error = ?, updated_at = ? WHERE id = ?",
                (message, _now(), author_id),
            )

    def clear_author_error(self, author_id: int) -> None:
        with self.tx() as conn:
            conn.execute(
                "UPDATE author SET last_error = NULL, updated_at = ? WHERE id = ?",
                (_now(), author_id),
            )

    def set_author_enabled(self, author_id: int, enabled: bool) -> None:
        with self.tx() as conn:
            conn.execute(
                "UPDATE author SET enabled = ?, updated_at = ? WHERE id = ?",
                (int(enabled), _now(), author_id),
            )

    def remove_author(self, author_id: int) -> None:
        """删除档案。download_list.author_id 由 ON DELETE SET NULL 自动置空。"""
        with self.tx() as conn:
            conn.execute("DELETE FROM author WHERE id = ?", (author_id,))

    def get_author_nickname_history(self, author_id: int,
                                    limit: int = 20) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM author_nickname_history WHERE author_id = ? "
            "ORDER BY id DESC LIMIT ?", (author_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]

    def author_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM author").fetchone()[0]
