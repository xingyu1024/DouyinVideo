# -*- coding: utf-8 -*-
"""ConfigDB 基类与各职责 mixin 的组合。"""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import List, Optional, Union

from .authors import AuthorsMixin
from .connection import _GuardedConnection
from .constants import (
    DEFAULT_DB_PATH,
    DEFAULT_NAME_RULE_SPECS,
    EXTRA_COLUMNS,
    POST_MIGRATE_SQL,
    SCHEMA_SQL,
    SCHEMA_VERSION,
    SETTING_SPECS,
    _column_ddl,
    _now,
)
from .cookies import CookiesMixin
from .download_list import DownloadListMixin
from .legacy import LegacyImportMixin
from .records import RecordsMixin
from .settings import SettingsMixin


class StorageBase:
    """连接、事务与结构迁移。"""

    def __init__(self, db_path: Optional[os.PathLike | str] = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None
        self._guarded: Optional[_GuardedConnection] = None
        # 读与写共用一把可重入锁：tx 允许嵌套，且读不会被自己锁死
        self._write_lock = threading.RLock()

    # ---------- 连接管理 ----------

    @property
    def conn(self):
        """对外一律给包过的连接（见 `_GuardedConnection`）。

        别直接拿 `self._conn` 去查询：那样绕开了锁，会在并发下踩到
        "execute 与 fetchone 之间被别的线程插队"的坑。
        """
        if self._conn is None:
            # check_same_thread=False：本地 API 服务是多 HTTP 线程共享一个 Runtime 的，
            # 连接在 io 线程创建、却在 handler 线程被调用，不放开就会报
            # "SQLite objects created in a thread can only be used in that same thread"。
            # 跨线程的安全由 _GuardedConnection 保证——光靠 libsqlite3 的 serialized
            # 模式不够，它挡不住 Python 层 cursor 被另一个线程覆盖。
            self._conn = sqlite3.connect(
                str(self.db_path), timeout=10, check_same_thread=False
            )
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=10000")
            self._conn.execute("PRAGMA foreign_keys=ON")
        if self._guarded is None:
            self._guarded = _GuardedConnection(self._conn, self._write_lock)
        return self._guarded

    @contextmanager
    def tx(self):
        """事务上下文：正常提交，异常回滚。写操作带锁，避免并发写撞锁。"""
        conn = self.conn
        with self._write_lock:
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def close(self) -> None:
        if self._conn is not None:
            # 库跑在 WAL 模式下：已提交的数据可能还留在 -wal 文件里，
            # 主文件只是个旧快照。不 checkpoint 就关闭，别人 `cp config.db`
            # 备份到的会是过时内容（实测：52 条 cookie 全在 WAL 里，主文件是空的）。
            try:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:  # noqa: BLE001 - 收尾失败不该阻断退出
                pass
            self._conn.close()
            self._conn = None
            self._guarded = None

    def backup_to(self, target: Union[str, Path]) -> str:
        """把配置库完整备份到 target。

        用 SQLite 自己的 backup API，而不是复制文件：WAL 模式下主文件不含
        最新提交，直接 cp 会丢数据（-wal / -shm 也容易漏）。
        """
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        dest = sqlite3.connect(str(target))
        try:
            self.conn.backup(dest)
            dest.commit()
        finally:
            dest.close()
        return str(target)

    # ---------- 初始化 ----------

    def init_schema(self, auto_migrate: bool = True) -> None:
        """建表并写入默认行；若库是空的且存在旧配置文件，自动导入。"""
        with self.tx() as conn:
            conn.executescript(SCHEMA_SQL)
            conn.execute(
                "INSERT OR IGNORE INTO name_rule (id, updated_at) VALUES (1, ?)", (_now(),)
            )
            conn.execute(
                "INSERT OR IGNORE INTO download_settings (id, updated_at) VALUES (1, ?)",
                (_now(),),
            )
            conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
                (SCHEMA_VERSION,),
            )
            conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES ('created_at', ?)", (_now(),)
            )

        # 旧库补齐新增列（幂等）：v1 -> v2 增加并发/网络/路径相关设置，
        # v2 -> v3 增加 author 表与 download_list.author_id
        self._ensure_columns()
        self.conn.executescript(POST_MIGRATE_SQL)
        self.conn.commit()
        if self.get_meta("schema_version") != SCHEMA_VERSION:
            self.set_meta("schema_version", SCHEMA_VERSION)
            self.set_meta("schema_upgraded_at", _now())

        if auto_migrate and not self.get_meta("migrated_from"):
            source = self.import_legacy()
            if source:
                self.set_meta("migrated_from", source)
                self.set_meta("migrated_at", _now())

    # ---------- 结构迁移 ----------

    def _ensure_columns(self) -> List[str]:
        """补齐缺失列，返回新增列名。

        两类来源：SETTING_SPECS / NAME_RULE_SPECS（列 → 规格），
        以及 EXTRA_COLUMNS（表 → 列 → 完整 DDL）。统一摊平成 (表, 列, DDL) 再执行。
        """
        plan: List[tuple] = []
        for key, spec in SETTING_SPECS.items():
            plan.append(("download_settings", key, _column_ddl(key, spec[0], spec[1])))
        for key, spec in DEFAULT_NAME_RULE_SPECS.items():
            plan.append(("name_rule", key, _column_ddl(key, spec[0], spec[1])))
        for table, columns in EXTRA_COLUMNS.items():
            for column, ddl in columns.items():
                plan.append((table, column, ddl))

        existing = {
            table: {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for table in {t for t, _, _ in plan}
        }

        added: List[str] = []
        with self.tx() as conn:
            for table, column, ddl in plan:
                if column in existing.get(table, set()):
                    continue
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                added.append(f"{table}.{column}")
        return added

    # ---------- meta ----------

    def get_meta(self, key: str) -> Optional[str]:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.conn.commit()


class ConfigDB(
    StorageBase,
    SettingsMixin,
    CookiesMixin,
    DownloadListMixin,
    AuthorsMixin,
    RecordsMixin,
    LegacyImportMixin,
):
    """SQLite 配置库。所有读写都走这里，业务代码不再直接碰 ini/json。"""
