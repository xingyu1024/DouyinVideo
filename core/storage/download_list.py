# -*- coding: utf-8 -*-
"""下载清单增删改查与错误标记 mixin。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .constants import LIST_TYPES, _now


class DownloadListMixin:
    """ConfigDB 的下载清单读写能力。"""

    def get_download_list(self, list_type: Optional[str] = None,
                          only_enabled: bool = True) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM download_list"
        conds, args = [], []
        if list_type:
            conds.append("list_type = ?")
            args.append(list_type)
        if only_enabled:
            conds.append("enabled = 1")
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY list_type, sort_order, id"
        rows = self.conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def add_download_item(self, list_type: str, url: str, remark: str = "") -> bool:
        if list_type not in LIST_TYPES:
            raise ValueError(f"list_type 必须是 {LIST_TYPES} 之一，收到 {list_type!r}")
        with self.tx() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO download_list (list_type, url, remark, created_at) "
                "VALUES (?, ?, ?, ?)",
                (list_type, url, remark, _now()),
            )
        return cur.rowcount > 0

    def remove_download_item(self, item_id: int) -> None:
        with self.tx() as conn:
            conn.execute("DELETE FROM download_list WHERE id = ?", (item_id,))

    def set_download_enabled(self, item_id: int, enabled: bool) -> None:
        with self.tx() as conn:
            conn.execute(
                "UPDATE download_list SET enabled = ? WHERE id = ?", (int(enabled), item_id)
            )

    def set_download_remark(self, item_id: int, remark: str) -> None:
        with self.tx() as conn:
            conn.execute(
                "UPDATE download_list SET remark = ? WHERE id = ?", (remark, item_id)
            )

    def reorder_download_item(self, item_id: int, step: int) -> bool:
        """把清单项在**同类型内**移动一位（step: -1 上移 / +1 下移）。

        先把同类型的顺序按 (sort_order, id) 铺平成 0..n-1 再交换：
        老数据的 sort_order 可能全是同一个默认值，不铺平的话交换等于没换。
        """
        row = self.conn.execute(
            "SELECT list_type FROM download_list WHERE id = ?", (item_id,)
        ).fetchone()
        if row is None:
            return False
        siblings = self.conn.execute(
            "SELECT id FROM download_list WHERE list_type = ? ORDER BY sort_order, id",
            (row["list_type"],),
        ).fetchall()
        ids = [r["id"] for r in siblings]
        if item_id not in ids:
            return False

        position = ids.index(item_id)
        target = position + step
        if not 0 <= target < len(ids):
            return False
        ids[position], ids[target] = ids[target], ids[position]

        with self.tx() as conn:
            for order, row_id in enumerate(ids):
                conn.execute(
                    "UPDATE download_list SET sort_order = ? WHERE id = ?",
                    (order, row_id),
                )
        return True

    def mark_download_error(self, url: str, error_text: str) -> bool:
        """给下载列表里的地址打上错误信息；不存在则按未知类型新增一条。"""
        with self.tx() as conn:
            cur = conn.execute(
                "UPDATE download_list SET last_error = ? WHERE url = ?", (error_text, url)
            )
            if cur.rowcount == 0:
                conn.execute(
                    "INSERT INTO download_list (list_type, url, remark, last_error, created_at) "
                    "VALUES ('home', ?, '未知类型（自动补录）', ?, ?)",
                    (url, error_text, _now()),
                )
            return True

    def clear_download_error(self, url: str) -> None:
        with self.tx() as conn:
            conn.execute(
                "UPDATE download_list SET last_error = NULL WHERE url = ?", (url,)
            )

    def download_list_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM download_list").fetchone()[0]
