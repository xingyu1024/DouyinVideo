# -*- coding: utf-8 -*-
"""
基于 SQLite 的配置存储层，替代 config.ini / config/config.json。

设计要点：
- 所有路径基于 core.paths 的数据根解析，不依赖当前工作目录；打包态由 DY_DATA_ROOT 指定。
- cookie 结构化存储，对外仍以 Playwright 需要的 JSON 字符串形式提供，
  因此 InitBrowser 无需改动。
- 下载列表统一为 download_list 表（list_type 区分 home/like/collection），
  修掉原先 UpdateDownloadList 写 download_list、MultipleDownload 读 download_lists
  两边字段不一致的问题。
- 只创建和维护当前 SQLite schema，不再读取 config.ini / config/config.json。
- v3 起新增 author 表（主页档案）与 author_nickname_history 表（改名履历）：
  昵称可能被作者改掉，只有留下履历并把旧目录同步改名，历史文件才不会被当成新人
  重复下载。download_list 通过 author_id 关联档案。

实现按职责拆在 constants / connection / db / settings / cookies / download_list /
authors / records；本模块只保留稳定导入门面。
"""

from __future__ import annotations

import os
from typing import Optional

from .constants import (
    CONFIG_DIR,
    DEFAULT_DB_PATH,
    DEFAULT_DOWNLOAD_SETTINGS,
    DEFAULT_NAME_RULE,
    DEFAULT_NAME_RULE_SPECS,
    EXTRA_COLUMNS,
    LIST_TYPES,
    LOG_LEVELS,
    LOGIN_COOKIE_NAMES,
    NAME_RULE_EXTS,
    NAME_RULE_HINTS,
    NAME_RULE_LABELS,
    NAME_RULE_ORDER,
    POST_MIGRATE_SQL,
    RECORD_MEDIA_TYPES,
    RECORD_STATUSES,
    RUN_STATUSES,
    SCHEMA_SQL,
    SCHEMA_VERSION,
    SETTING_GROUPS,
    SETTING_SPECS,
    setting_error,
    setting_label,
)
from .db import ConfigDB

__all__ = [
    "CONFIG_DIR",
    "DEFAULT_DB_PATH",
    "DEFAULT_DOWNLOAD_SETTINGS",
    "DEFAULT_NAME_RULE",
    "DEFAULT_NAME_RULE_SPECS",
    "EXTRA_COLUMNS",
    "LIST_TYPES",
    "LOG_LEVELS",
    "LOGIN_COOKIE_NAMES",
    "NAME_RULE_EXTS",
    "NAME_RULE_HINTS",
    "NAME_RULE_LABELS",
    "NAME_RULE_ORDER",
    "POST_MIGRATE_SQL",
    "RECORD_MEDIA_TYPES",
    "RECORD_STATUSES",
    "RUN_STATUSES",
    "SCHEMA_SQL",
    "SCHEMA_VERSION",
    "SETTING_GROUPS",
    "SETTING_SPECS",
    "setting_error",
    "setting_label",
    "ConfigDB",
    "get_db",
    "close_db",
]

_DB: Optional[ConfigDB] = None


def get_db(db_path: Optional[os.PathLike | str] = None) -> ConfigDB:
    """进程内共享的单例。"""
    global _DB
    if _DB is None:
        _DB = ConfigDB(db_path)
        _DB.init_schema()
    return _DB


def close_db() -> None:
    """显式关闭并清空进程单例（退出时调用，触发 WAL checkpoint）。"""
    global _DB
    db = _DB
    _DB = None
    if db is not None:
        db.close()


if __name__ == "__main__":
    db = get_db()
    print(f"数据库：{db.db_path}")
    print(f"结构版本：{db.get_meta('schema_version')}")
    print("\n[命名规则]")
    for k, v in db.get_name_rule().items():
        print(f"  {k:<18}{v}")
    print("\n[下载设置]")
    for k, v in db.get_download_settings().items():
        print(f"  {k:<22}{v}")
    print(f"\ncookie 条数：{db.cookie_count()}")
    rows = db.get_download_list()
    print(f"下载列表：{len(rows)} 条")
    for r in rows:
        flag = f"  上次错误：{r['last_error']}" if r["last_error"] else ""
        print(f"  [{r['list_type']:<10}] {r['url']}{flag}")
