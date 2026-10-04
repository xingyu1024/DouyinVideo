# -*- coding: utf-8 -*-
"""SQLite 连接的并发保护包装。"""

from __future__ import annotations

import sqlite3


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

    def __init__(self, conn: sqlite3.Connection, lock):
        self._conn = conn
        self._lock = lock

    def execute(self, sql, args=()):
        with self._lock:
            cur = self._conn.execute(sql, args)
            try:
                rows = cur.fetchall()      # DML 没有结果集，这里拿到空列表
            except Exception:              # noqa: BLE001 - 取不到就当没有行
                rows = []
            return _PrefetchedCursor(rows, getattr(cur, "lastrowid", None), cur.rowcount)

    def executemany(self, sql, seq):
        with self._lock:
            return self._conn.executemany(sql, seq)

    def executescript(self, sql):
        with self._lock:
            return self._conn.executescript(sql)

    def commit(self):
        with self._lock:
            return self._conn.commit()

    def rollback(self):
        with self._lock:
            return self._conn.rollback()

    def backup(self, target, **kwargs):
        with self._lock:
            return self._conn.backup(target, **kwargs)
