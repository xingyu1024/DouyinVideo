# -*- coding: utf-8 -*-
"""SQLite 连接的并发保护包装。"""

from __future__ import annotations

import sqlite3

# 单条查询默认最多预取多少行。所有业务查询都应带分页/上限；这个上限兜住
# 未来误加的无界 SELECT，避免一次把整库结果搬进内存。真正的大导出走 fetch_batches。
MAX_PREFETCH_ROWS = 5000


class _PrefetchedCursor:
    """结果已取完的游标替身，接口与 sqlite3.Cursor 一致。

    sqlite3 的 cursor 是**惰性**的：`execute()` 只是把语句挂到连接上，要等
    `fetchone()` 才真正去取。多线程共用一个连接时（本地 API 服务就是多 HTTP
    线程共享一个 Runtime），后一个 `execute()` 会覆盖前一个还没取完的
    statement —— 表现为 `fetchone()` 莫名返回 `None`，调用方拿到的是
    `TypeError: 'NoneType' object is not subscriptable`，看着像数据坏了。

    真机现场（2026-09-24）：切到下载记录页时 `task_run_count()` 抛这个错。
    修法是 execute 之后立刻把结果取完，且这两步必须在同一把锁里。
    """

    def __init__(self, rows: list, lastrowid, rowcount: int):
        self._rows = rows
        self._pos = 0
        self.lastrowid = lastrowid
        self.rowcount = rowcount

    def fetchone(self):
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchmany(self, size: int = 1):
        chunk = self._rows[self._pos:self._pos + size]
        self._pos += len(chunk)
        return chunk

    def fetchall(self):
        rest = self._rows[self._pos:]
        self._pos = len(self._rows)
        return rest

    def __iter__(self):
        # 从当前读取位置继续，别从头重放：`fetchone()` 已经推进过 `_pos`，
        # 返回 `iter(self._rows)` 会让"取一行再 for 一下"静默拿到重复数据。
        return iter(self._rows[self._pos:])


class _GuardedConnection:
    """把 sqlite3 连接包一层：每次 `execute()` 都在锁内把结果取完。

    只转发本类真正用到的成员，不加魔法。锁用 ConfigDB 那把可重入锁，
    这样 `with db.tx() as conn:` 里的调用不会自己把自己锁死。
    """

    def __init__(self, conn: sqlite3.Connection, lock, db_path=None):
        self._conn = conn
        self._lock = lock
        self._db_path = db_path

    def execute(self, sql, args=(), max_rows=MAX_PREFETCH_ROWS):
        with self._lock:
            cur = self._conn.execute(sql, args)
            if cur.description is None:
                rows = []                  # DML：确实没有结果集
            elif max_rows is None:
                rows = cur.fetchall()
            else:
                rows = cur.fetchmany(max_rows + 1)
                if len(rows) > max_rows:
                    raise RuntimeError(
                        f"查询结果超过 {max_rows} 行；请为查询加分页/上限，"
                        "或显式传入 max_rows=None 做流式导出"
                    )
            return _PrefetchedCursor(rows, getattr(cur, "lastrowid", None), cur.rowcount)

    def fetch_batches(self, sql, args=(), batch_size: int = 1000):
        """流式导出专用：独立连接分批 fetchmany，不占共享连接的 statement 状态。"""
        batch_size = max(1, int(batch_size))
        path = str(self._db_path) if self._db_path is not None else ""
        if not path or path == ":memory:":
            rows = self.execute(sql, args, max_rows=None).fetchall()
            for index in range(0, len(rows), batch_size):
                yield rows[index:index + batch_size]
            return
        conn = sqlite3.connect(path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.execute(sql, args)
            while True:
                rows = cur.fetchmany(batch_size)
                if not rows:
                    break
                yield rows
        finally:
            conn.close()

    def executemany(self, sql, seq):
        with self._lock:
            return self._conn.executemany(sql, seq)

    def executescript(self, sql):
        with self._lock:
            return self._conn.executescript(sql)

    @property
    def in_transaction(self) -> bool:
        with self._lock:
            return bool(self._conn.in_transaction)

    def commit(self):
        """内部专用：写操作统一通过 ConfigDB.tx() 提交。"""
        with self._lock:
            return self._conn.commit()

    def rollback(self):
        with self._lock:
            return self._conn.rollback()

    def backup(self, target, **kwargs):
        with self._lock:
            return self._conn.backup(target, **kwargs)
