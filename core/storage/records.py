# -*- coding: utf-8 -*-
"""下载记录、任务历史与清单关联 mixin。"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from .constants import (
    RECORD_MEDIA_TYPES,
    RECORD_STATUSES,
    RUN_STATUSES,
    _now,
)


class RecordsMixin:
    """ConfigDB 的 download_record / task_run 读写能力。"""

    # ---------- 下载记录（download_record）----------
    #
    # 这张表是「按作品去重」的基石：以前判断"下过没有"靠 os.path.exists，
    # 一旦改了文件名模板或保存目录，同一个作品就会被重新下一遍。
    # 改成查记录后，去重与文件名、路径彻底解耦。
    #
    # media_type / status 的合法值放在 Python 侧校验，**不写进 CHECK 约束**：
    # 清单的 list_type 已经吃过一次亏（改 CHECK 要重建表），这里不再重复。

    # 写入语句只此一份：单条与批量共用，免得两处 SQL 各自漂移。
    _INSERT_RECORD_SQL = """
                INSERT INTO download_record
                    (aweme_id, author_sec_uid, author_name, title, media_type,
                     file_path, file_size, width, height, status, error_message,
                     task_run_id, downloaded_at, published_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (aweme_id, file_path) DO UPDATE SET
                    title = excluded.title,
                    media_type = excluded.media_type,
                    file_size = excluded.file_size,
                    width = excluded.width,
                    height = excluded.height,
                    status = excluded.status,
                    error_message = excluded.error_message,
                    downloaded_at = excluded.downloaded_at,
                    published_at = CASE WHEN excluded.published_at <> ''
                                        THEN excluded.published_at
                                        ELSE download_record.published_at END
                """

    @staticmethod
    def record_params(aweme_id: str, media_type: str = "video", file_path: str = "",
                      file_size: int = 0, title: str = "", author_sec_uid: str = "",
                      author_name: str = "", width: int = 0, height: int = 0,
                      status: str = "success", error_message: str = "",
                      task_run_id: Optional[int] = None,
                      published_at: str = "") -> Optional[tuple]:
        """校验一条下载记录并摊平成 SQL 参数元组；aweme_id 为空时返回 None。

        aweme_id 为空没有作品 ID，无法用于去重，直接丢弃（沿用旧行为）。
        media_type / status 不在白名单里**直接报错**，不再静默改写成
        video / success：那样写出来的错数据看着一切正常，查起来只能靠猜
        （调用方是 download_service，它把异常记成一条 warn，不影响下载结果本身）。
        """
        aweme_id = str(aweme_id or "").strip()
        if not aweme_id:
            return None
        media_type = str(media_type or "").strip()
        if media_type not in RECORD_MEDIA_TYPES:
            raise ValueError(
                f"未知的媒体类型：{media_type!r}（合法值：{'/'.join(RECORD_MEDIA_TYPES)}）"
            )
        status = str(status or "").strip()
        if status not in RECORD_STATUSES:
            raise ValueError(
                f"未知的记录状态：{status!r}（合法值：{'/'.join(RECORD_STATUSES)}）"
            )
        return (
            aweme_id, author_sec_uid, author_name, title, media_type, file_path,
            int(file_size or 0), int(width or 0), int(height or 0),
            status, error_message, task_run_id, _now(), published_at or "",
        )

    def add_download_record(
        self,
        aweme_id: str,
        media_type: str = "video",
        file_path: str = "",
        file_size: int = 0,
        title: str = "",
        author_sec_uid: str = "",
        author_name: str = "",
        width: int = 0,
        height: int = 0,
        status: str = "success",
        error_message: str = "",
        task_run_id: Optional[int] = None,
        published_at: str = "",
    ) -> Optional[int]:
        """写一条下载记录；同一 (作品, 文件) 重复写会覆盖。

        返回记录 id；aweme_id 为空时返回 None（没有作品 ID 的记录无法用于去重）。
        """
        params = self.record_params(
            aweme_id, media_type, file_path, file_size, title, author_sec_uid,
            author_name, width, height, status, error_message, task_run_id,
            published_at,
        )
        if params is None:
            return None
        with self.tx() as conn:
            cursor = conn.execute(self._INSERT_RECORD_SQL, params)
            return cursor.lastrowid

    def add_download_records(self, records: Iterable[Dict[str, Any]]) -> int:
        """一次事务写多条下载记录，返回写入条数。

        为什么需要它：采集一批几十个文件时，逐条调 `add_download_record`
        就是逐条 COMMIT —— WAL 模式下每一次都要落盘。调用方
        （download_service._collect_downloaded）手上本来就有整批结果，
        合成一个事务写，往返次数从 N 降到 1。

        每行独立校验：`record_params` 抛错的行会**中断整批**（与单条版一致，
        因为白名单违规意味着调用方有 bug，不该被静默跳过）。
        """
        params = [self.record_params(**row) for row in records]
        params = [item for item in params if item is not None]
        if not params:
            return 0
        with self.tx() as conn:
            conn.executemany(self._INSERT_RECORD_SQL, params)
        return len(params)

    def fill_missing_published_at(self, pairs: Iterable[tuple]) -> int:
        """按作品 ID 补上还没有发布时间的记录，返回补了多少条。

        给「跳过已下载作品」那一步用：老记录是在没有这一列的年代写下的，
        只有重新采集时才再从 aweme 上认一次发布时间。
        数量用 UPDATE 前先数一次得来 —— `executemany` 的 rowcount 口径不可靠，
        而这条数字要进日志，不能虚报。
        """
        rows = [(str(ts or ""), str(aweme_id or "").strip())
                for aweme_id, ts in pairs
                if str(aweme_id or "").strip() and ts]
        if not rows:
            return 0
        missing = "(published_at = '' OR published_at IS NULL)"
        ids = list(dict.fromkeys(aweme_id for _, aweme_id in rows))
        with self.tx() as conn:
            filled = 0
            for start in range(0, len(ids), 500):     # 避开 SQLite 变量个数上限
                chunk = ids[start:start + 500]
                filled += int(conn.execute(
                    f"SELECT COUNT(*) FROM download_record WHERE {missing} "
                    f"AND aweme_id IN ({','.join('?' * len(chunk))})",
                    chunk,
                ).fetchone()[0])
            conn.executemany(
                f"UPDATE download_record SET published_at = ? "
                f"WHERE aweme_id = ? AND {missing}",
                rows,
            )
            return filled

    def downloaded_aweme_ids(self, aweme_ids: Iterable[str]) -> set:
        """这批作品里哪些**成功下载过**。供去重使用（一次查完，别在循环里查）。"""
        ids = [str(i).strip() for i in aweme_ids if str(i or "").strip()]
        if not ids:
            return set()
        found: set = set()
        # 分批查，避开 SQLite 的变量个数上限（默认 999）
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            placeholders = ",".join("?" * len(chunk))
            rows = self.conn.execute(
                f"SELECT DISTINCT aweme_id FROM download_record "
                f"WHERE status = 'success' AND aweme_id IN ({placeholders})",
                chunk,
            ).fetchall()
            found.update(r["aweme_id"] for r in rows)
        return found

    # 排序档位，规则同 AUTHOR_SORTS：值直接是 ORDER BY 片段，只认这张表里的键。
    # published 给作品记录页（按发布时间倒序，还没补上发布时间的老记录自然沉底）；
    # downloaded 给主页「最近下载」——那一栏说的就是刚下下来的东西。
    RECORD_SORTS: Dict[str, str] = {
        "published": "published_at DESC, id DESC",
        "downloaded": "downloaded_at DESC, id DESC",
    }

    def get_download_records(self, limit: int = 200,
                             aweme_id: str = "",
                             task_run_id: Optional[int] = None,
                             offset: int = 0,
                             order: str = "downloaded") -> List[Dict[str, Any]]:
        """下载记录。task_run_id 是给界面「从任务历史跳到该次明细」用的。

        offset 是界面分页翻页用的：只取当页那几行，别把几百上千条一次拉进内存。
        """
        tail = " LIMIT ? OFFSET ?" if offset else " LIMIT ?"
        sort_sql = self.RECORD_SORTS.get(order) or self.RECORD_SORTS["downloaded"]
        if aweme_id:
            args: tuple = (aweme_id, limit, offset) if offset else (aweme_id, limit)
            rows = self.conn.execute(
                "SELECT * FROM download_record WHERE aweme_id = ? "
                "ORDER BY downloaded_at DESC" + tail, args
            ).fetchall()
        elif task_run_id:
            args = (int(task_run_id), limit, offset) if offset else (int(task_run_id), limit)
            rows = self.conn.execute(
                f"SELECT * FROM download_record WHERE task_run_id = ? "
                f"ORDER BY {sort_sql}" + tail, args
            ).fetchall()
        else:
            args = (limit, offset) if offset else (limit,)
            rows = self.conn.execute(
                f"SELECT * FROM download_record ORDER BY {sort_sql}" + tail, args
            ).fetchall()
        return [dict(r) for r in rows]

    def download_record_count(self, task_run_id: Optional[int] = None) -> int:
        """记录总数。传 task_run_id 时只数该次任务下的作品，分页才算得准。"""
        if task_run_id:
            return self.conn.execute(
                "SELECT COUNT(*) FROM download_record WHERE task_run_id = ?",
                (int(task_run_id),)
            ).fetchone()[0]
        return self.conn.execute("SELECT COUNT(*) FROM download_record").fetchone()[0]

    def delete_download_record(self, record_id: int) -> bool:
        """删一条下载记录。只删记录，磁盘文件一律不动（界面提示也是这么写的）。"""
        with self.tx() as conn:
            cursor = conn.execute(
                "DELETE FROM download_record WHERE id = ?", (int(record_id),)
            )
            return bool(cursor.rowcount)

    def clear_download_records(self) -> int:
        """清空下载记录（用于"强制重新下载一遍"）。"""
        with self.tx() as conn:
            cursor = conn.execute("DELETE FROM download_record")
            return cursor.rowcount or 0

    # ---------- 任务历史（task_run）----------

    def start_task_run(self, task_type: str, target_url: str = "",
                       target_label: str = "", trigger: str = "manual") -> int:
        with self.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO task_run (task_type, target_url, target_label, status, "
                "started_at, trigger) VALUES (?, ?, ?, 'running', ?, ?)",
                (task_type, target_url, target_label, _now(), trigger),
            )
            return int(cursor.lastrowid)

    def finish_task_run(self, run_id: Optional[int], status: str = "completed",
                        total_count: int = 0, success_count: int = 0,
                        failed_count: int = 0, skipped_count: int = 0,
                        total_bytes: int = 0) -> None:
        if not run_id:
            return
        status = status if status in RUN_STATUSES else "completed"
        with self.tx() as conn:
            conn.execute(
                "UPDATE task_run SET status = ?, total_count = ?, success_count = ?, "
                "failed_count = ?, skipped_count = ?, total_bytes = ?, finished_at = ? "
                "WHERE id = ?",
                (status, int(total_count), int(success_count), int(failed_count),
                 int(skipped_count), int(total_bytes), _now(), int(run_id)),
            )

    def get_task_runs(self, limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        if offset:
            rows = self.conn.execute(
                "SELECT * FROM task_run ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM task_run ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def task_run_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM task_run").fetchone()[0]

    def delete_task_run(self, run_id: int) -> bool:
        """删一条任务历史。download_record 的 task_run_id 会置空，作品记录本身保留。"""
        with self.tx() as conn:
            conn.execute(
                "UPDATE download_record SET task_run_id = NULL WHERE task_run_id = ?",
                (int(run_id),)
            )
            cursor = conn.execute("DELETE FROM task_run WHERE id = ?", (int(run_id),))
            return bool(cursor.rowcount)

    def clear_task_runs(self) -> int:
        """清空任务历史（只清 task_run，作品记录不动）。"""
        with self.tx() as conn:
            conn.execute("UPDATE download_record SET task_run_id = NULL")
            cursor = conn.execute("DELETE FROM task_run")
            return cursor.rowcount or 0

    def link_list_author(self, item_id: int, author_id: Optional[int]) -> None:
        """把下载清单条目挂到主页档案上（档案删除时自动置空）。"""
        with self.tx() as conn:
            conn.execute(
                "UPDATE download_list SET author_id = ? WHERE id = ?", (author_id, item_id)
            )
