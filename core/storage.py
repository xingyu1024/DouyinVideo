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
- 首次初始化时若存在旧配置文件（config/config.json 或 config.ini），自动导入。
- v3 起新增 author 表（主页档案）与 author_nickname_history 表（改名履历）：
  昵称可能被作者改掉，只有留下履历并把旧目录同步改名，历史文件才不会被当成新人
  重复下载。download_list 通过 author_id 关联档案。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

from core.naming import TEMPLATE_SPECS, check_datetime_format, check_template
from core.paths import APP_ROOT, DATA_ROOT

# 配置库跟着数据根走：源码态它就是仓库根，打包态由 DY_DATA_ROOT 决定
CONFIG_DIR = DATA_ROOT / "config"
DEFAULT_DB_PATH = CONFIG_DIR / "config.db"

# 旧配置只可能躺在源码树里，是迁移期的读取目标，不该跟着数据根跑
LEGACY_JSON = APP_ROOT / "config" / "config.json"
LEGACY_INI = APP_ROOT / "config.ini"

SCHEMA_VERSION = "4"

# list_type 合法值，与 MultipleDownload 里的分支保持一致
LIST_TYPES = ("home", "like", "collection")

# 下载记录与任务历史的白名单。
# 刻意不写成 SQL 的 CHECK 约束：约束写进表结构后想扩充就得重建表，
# 而 list_type 已经吃过一次这个亏（见 docs/数据层.md §3.2、笔记 N21）。
# RECORD_MEDIA_TYPES 是**记录分类**，比下载任务的 kind（core.domain.DOWNLOAD_KINDS）
# 多一个 image_album：图集首图那条记录用它标记"这条是这个作品的本体"。
# 两张表的关系由 tools/test_record.py【9】钉住，别再各改一边。
RECORD_MEDIA_TYPES = ("video", "image_album", "image", "music", "cover", "avatar")
RECORD_STATUSES = ("success", "failed", "partial", "skipped")
RUN_STATUSES = ("running", "completed", "cancelled", "failed")

# 出现其中任意一个（且值非空）即视为已登录。见 ConfigDB.has_login 的说明：
# 匿名访问抖音也会拿到几十条 cookie，条数不能当登录态用。
LOGIN_COOKIE_NAMES = ("sessionid", "sessionid_ss", "sid_tt", "sid_guard", "uid_tt")

DEFAULT_NAME_RULE_SPECS: Dict[str, tuple] = {
    # 键名: (列类型, 默认值)
    "datetime_format": ("TEXT", "%Y%m%d%H%M%S"),
    "desc_length": ("INTEGER", 50),
    "video_name": ("TEXT", "%authorName_%desc_%id"),
    "image_name": ("TEXT", "%basename"),
    "image_album_name": ("TEXT", "%authorName_%desc_%id"),
    "avatar_name": ("TEXT", "%authorName"),
}

DEFAULT_NAME_RULE = {k: v[1] for k, v in DEFAULT_NAME_RULE_SPECS.items()}

# 命名规则展示顺序：先文件名相关的模板，再两个辅助项
NAME_RULE_ORDER: tuple = (
    "video_name",
    "image_album_name",
    "image_name",
    "avatar_name",
    "desc_length",
    "datetime_format",
)

# 每项的中文名与提示，供 UI / CLI 直接复用（naming.TEMPLATE_SPECS 是唯一来源）
NAME_RULE_LABELS: Dict[str, str] = {
    "desc_length": "描述截断长度",
    "datetime_format": "时间格式",
    **{k: v[0] for k, v in TEMPLATE_SPECS.items()},
}
NAME_RULE_HINTS: Dict[str, str] = {
    "desc_length": "%desc 最多取多少个字符（1~200）",
    "datetime_format": "%createTime 的格式，如 %Y%m%d_%H%M%S",
    **{k: v[1] for k, v in TEMPLATE_SPECS.items()},
}
# 预览时补上的扩展名，让用户看到的是完整文件名
NAME_RULE_EXTS: Dict[str, str] = {
    "video_name": ".mp4",
    "image_name": ".jpeg",
    "avatar_name": ".jpeg",
}
# (列类型, 默认值, 最小值, 最大值, 展示名, 说明)
# 说明会被界面直接显示在设置项下方——写成人话，不要写字段名。
SETTING_SPECS: Dict[str, tuple] = {
    # ---- 下载内容开关 ----
    "user_avatar_download":  ("INTEGER", 0, 0, 1, "下载作者头像",
                              "把作者头像存成一张图放进该作者的目录"),
    "video_cover_download":  ("INTEGER", 0, 0, 1, "下载视频封面",
                              "每条视频额外存一张封面图"),
    "video_music_download":  ("INTEGER", 0, 0, 1, "下载视频音乐",
                              "把视频里的背景音乐单独存成 mp3"),
    "video_desc_download":   ("INTEGER", 0, 0, 1, "保存视频描述",
                              "作品文案存成一个同名 txt 文件"),
    "image_music_download":  ("INTEGER", 0, 0, 1, "下载图集音乐",
                              "图集作品的配音单独存成 mp3"),
    "image_desc_download":   ("INTEGER", 0, 0, 1, "保存图集描述",
                              "图集文案存成一个同名 txt 文件"),
    # ---- 采集策略 ----
    "quick_download":        ("INTEGER", 0, 0, 1, "快速下载",
                              "遇到已下载过的作品就停下，适合追更；关掉则会把全部作品扫一遍"),
    "frontpage_only":        ("INTEGER", 0, 0, 1, "只下载主页作品",
                              "只取首屏加载出来的作品，不做滚动加载"),
    "force_best_quality":    ("INTEGER", 0, 0, 1, "最佳画质",
                              "优先挑码率最高的直链，画质更好但文件更大"),
    "prefer_h264":           ("INTEGER", 1, 0, 1, "避开 HEVC 编码",
                              "同样画质下优先 H.264（内置播放器解不了 HEVC，"
                              "关掉后部分视频只能用本地播放器看）"),
    "skip_existing":         ("INTEGER", 1, 0, 1, "跳过已存在文件",
                              "同名文件已存在时直接跳过，不重新下载"),
    # ---- 并发与网络 ----
    "thread_count":          ("INTEGER", 4, 1, 32, "下载线程数",
                              "同时下载的文件数。实测 12 线程稳定，不必为了稳妥调小"),
    "request_timeout":       ("INTEGER", 60, 5, 600, "请求超时（秒）",
                              "单个文件下载的最长等待时间，超时会重试"),
    "retry_count":           ("INTEGER", 3, 0, 10, "失败重试次数",
                              "失败后重试几次，重试时会自动换一个 CDN 节点"),
    "chunk_size_kb":         ("INTEGER", 64, 8, 4096, "分块大小（KB）",
                              "每次从网络读多少 KB 再写盘，一般不用改"),
    "min_file_size_kb":      ("INTEGER", 1, 0, 10240, "异常文件阈值（KB）",
                              "下载结果小于这个大小就当作失败（风控常返回空文件）"),
    # ---- 浏览器 ----
    "scroll_wait":           ("INTEGER", 5, 1, 60, "滚动等待（秒）",
                              "每次滚动后等这么久再读数据，网速慢可以调大"),
    "headless":              ("INTEGER", 0, 0, 1, "无头模式",
                              "不显示浏览器窗口。扫码登录必须关掉它"),
    # ---- 路径 ----
    "save_dir":              ("TEXT", "video", None, None, "保存目录",
                              "作品按「类型/作者」分目录放在这里"),
    "init_url":              ("TEXT", "", None, None, "初始页面",
                              "浏览器启动后先打开这个地址"),
    # ---- 日志 ----
    "log_level":             ("TEXT", "INFO", None, None, "日志级别",
                              "写入文件的最低级别，排查问题时改成 DEBUG"),
    "log_dir":               ("TEXT", "video/Log", None, None, "日志目录",
                              "日志文件的存放位置"),
    "log_keep_days":         ("INTEGER", 0, 0, 365, "日志保留天数",
                              "超过天数的运行日志会被清理，0 表示不清理"),
}

DEFAULT_DOWNLOAD_SETTINGS = {k: v[1] for k, v in SETTING_SPECS.items()}

# 非 0/1 的整数项，save_download_settings 不做布尔化截断
_INT_FIELDS = {k for k, spec in SETTING_SPECS.items() if spec[0] == "INTEGER"}
_RANGE_FIELDS = {k: (spec[2], spec[3]) for k, spec in SETTING_SPECS.items()}

SETTING_LABELS = {
    "user_avatar_download": "下载作者头像",
    "video_cover_download": "下载视频封面",
    "video_music_download": "下载视频音乐",
    "video_desc_download": "保存视频描述",
    "image_music_download": "下载图集音乐",
    "image_desc_download": "保存图集描述",
    "quick_download": "快速下载",
    "frontpage_only": "只下载主页作品",
    "force_best_quality": "最佳画质",
    "prefer_h264": "避开 HEVC 编码",
    "skip_existing": "跳过已存在文件",
    "thread_count": "下载线程数",
    "request_timeout": "请求超时(秒)",
    "retry_count": "失败重试次数",
    "chunk_size_kb": "分块大小(KB)",
    "min_file_size_kb": "异常阈值(KB)",
    "scroll_wait": "滚动等待(秒)",
    "headless": "无头模式",
    "save_dir": "保存目录",
    "init_url": "初始页面",
    "log_level": "日志级别",
    "log_dir": "日志目录",
    "log_keep_days": "日志保留天数",
}

SETTING_GROUPS = {
    "下载内容": ["user_avatar_download", "video_cover_download", "video_music_download",
               "video_desc_download", "image_music_download", "image_desc_download"],
    "采集策略": ["quick_download", "frontpage_only", "force_best_quality", "prefer_h264",
               "skip_existing", "scroll_wait"],
    "并发与网络": ["thread_count", "request_timeout", "retry_count", "chunk_size_kb",
                 "min_file_size_kb"],
    "路径与浏览器": ["save_dir", "init_url", "headless"],
    "日志": ["log_level", "log_dir", "log_keep_days"],
}


def _setting_ddl() -> str:
    cols = ["    id INTEGER PRIMARY KEY CHECK (id = 1)"]
    for key, (typ, default, *_rest) in SETTING_SPECS.items():
        literal = f"'{default}'" if typ == "TEXT" else str(default)
        cols.append(f"    {key:<22}{typ} NOT NULL DEFAULT {literal}")
    cols.append("    updated_at            TEXT")
    return "CREATE TABLE IF NOT EXISTS download_settings (\n" + ",\n".join(cols) + "\n);"


def _name_rule_ddl() -> str:
    cols = ["    id INTEGER PRIMARY KEY CHECK (id = 1)"]
    for key, (typ, default) in DEFAULT_NAME_RULE_SPECS.items():
        literal = f"'{default}'" if typ == "TEXT" else str(default)
        cols.append(f"    {key:<20}{typ} NOT NULL DEFAULT {literal}")
    cols.append("    updated_at           TEXT")
    return "CREATE TABLE IF NOT EXISTS name_rule (\n" + ",\n".join(cols) + "\n);"


def _author_ddl() -> str:
    """主页档案表。

    sec_uid 是唯一主键（昵称会变，它不会）；download_list.author_id 指向这里。
    video_count / image_count 记的是「最近一次采集」的统计值，
    downloaded_count 是「累计成功下载」的作品数（只增不减）。
    """
    return """CREATE TABLE IF NOT EXISTS author (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    sec_uid          TEXT    NOT NULL UNIQUE,
    user_id          TEXT    DEFAULT '',
    short_id         TEXT    DEFAULT '',
    nickname         TEXT    NOT NULL,
    nickname_prev    TEXT    DEFAULT '',
    folder_name      TEXT    DEFAULT '',
    avatar_url       TEXT    DEFAULT '',
    homepage_url     TEXT    DEFAULT '',
    canonical_url    TEXT    DEFAULT '',
    total_works      INTEGER NOT NULL DEFAULT 0,
    video_count      INTEGER NOT NULL DEFAULT 0,
    image_count      INTEGER NOT NULL DEFAULT 0,
    downloaded_count INTEGER NOT NULL DEFAULT 0,
    last_collect_at  TEXT,
    last_error       TEXT,
    enabled          INTEGER NOT NULL DEFAULT 1,
    remark           TEXT    DEFAULT '',
    sort_order       INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT,
    updated_at       TEXT
);"""


# v3 起新增列的登记处：老库升级时由 _ensure_columns 自动补齐。
EXTRA_COLUMNS: Dict[str, Dict[str, str]] = {
    "download_list": {
        "author_id": "INTEGER REFERENCES author(id) ON DELETE SET NULL",
    },
    "author": {
        # 保存位置的覆写值（v4 追加）。
        # 默认空字符串 = 按 save_dir/模式目录/folder_name 推导；
        # 非空时优先用它，只影响**后续**下载的落盘位置，已有文件不动
        # （见 docs/数据层.md §5 与 docs/界面.md §2）。
        "save_dir": "TEXT DEFAULT ''",
    },
    "download_record": {
        # 作品发布时间（v4 追加），来自 aweme 的 create_time。
        # 固定 'YYYY-MM-DD HH:MM:SS'：界面按它倒序排，字典序必须等于时间序，
        # 所以不能借用文件名那套可配置的 datetime_format。空串 = 还不知道。
        "published_at": "TEXT DEFAULT ''",
    },
}

SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

{_name_rule_ddl()}

{_setting_ddl()}

CREATE TABLE IF NOT EXISTS cookies (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    value      TEXT    NOT NULL,
    domain     TEXT,
    path       TEXT    DEFAULT '/',
    expires    REAL,
    http_only  INTEGER DEFAULT 0,
    secure     INTEGER DEFAULT 0,
    same_site  TEXT,
    updated_at TEXT,
    UNIQUE (name, domain, path)
);

CREATE TABLE IF NOT EXISTS download_list (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    list_type  TEXT    NOT NULL CHECK (list_type IN ('home', 'like', 'collection')),
    url        TEXT    NOT NULL,
    remark     TEXT    DEFAULT '',
    enabled    INTEGER NOT NULL DEFAULT 1,
    last_error TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT,
    UNIQUE (list_type, url)
);

CREATE INDEX IF NOT EXISTS idx_download_list_type ON download_list (list_type, sort_order);

{_author_ddl()}

CREATE TABLE IF NOT EXISTS author_nickname_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    author_id  INTEGER NOT NULL REFERENCES author(id) ON DELETE CASCADE,
    old_name   TEXT,
    new_name   TEXT,
    old_folder TEXT,
    new_folder TEXT,
    renamed    INTEGER NOT NULL DEFAULT 0,
    changed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_author_nickname ON author (nickname);
CREATE INDEX IF NOT EXISTS idx_author_sort ON author (sort_order, id);
CREATE INDEX IF NOT EXISTS idx_author_history ON author_nickname_history (author_id, id);

CREATE TABLE IF NOT EXISTS download_record (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    aweme_id       TEXT    NOT NULL,
    author_sec_uid TEXT    DEFAULT '',
    author_name    TEXT    DEFAULT '',
    title          TEXT    NOT NULL DEFAULT '',
    media_type     TEXT    NOT NULL DEFAULT 'video',
    file_path      TEXT    NOT NULL DEFAULT '',
    file_size      INTEGER NOT NULL DEFAULT 0,
    width          INTEGER NOT NULL DEFAULT 0,
    height         INTEGER NOT NULL DEFAULT 0,
    status         TEXT    NOT NULL DEFAULT 'success',
    error_message  TEXT    DEFAULT '',
    task_run_id    INTEGER,
    downloaded_at  TEXT,
    UNIQUE (aweme_id, file_path)
);

CREATE INDEX IF NOT EXISTS idx_dr_aweme  ON download_record (aweme_id);
CREATE INDEX IF NOT EXISTS idx_dr_author ON download_record (author_sec_uid);
CREATE INDEX IF NOT EXISTS idx_dr_time   ON download_record (downloaded_at DESC);
CREATE INDEX IF NOT EXISTS idx_dr_run    ON download_record (task_run_id);

CREATE TABLE IF NOT EXISTS task_run (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    task_type     TEXT    NOT NULL,
    target_url    TEXT    DEFAULT '',
    target_label  TEXT    DEFAULT '',
    status        TEXT    NOT NULL DEFAULT 'running',
    total_count   INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    failed_count  INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    total_bytes   INTEGER NOT NULL DEFAULT 0,
    started_at    TEXT,
    finished_at   TEXT,
    trigger       TEXT    NOT NULL DEFAULT 'manual'
);

CREATE INDEX IF NOT EXISTS idx_run_time ON task_run (started_at DESC);
"""

# download_list.author_id 在老库里是 ALTER 补出来的，依赖它的索引必须排在补列之后。
POST_MIGRATE_SQL = """
CREATE INDEX IF NOT EXISTS idx_download_list_author ON download_list (author_id);
"""


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _check_name_rule(key: str, value: Any) -> Tuple[Optional[str], str]:
    """命名规则校验，返回 (错误, 警告)。

    错误表示这个值是坏的（拒绝保存）；警告表示能用但有风险（提示即可）。
    """
    if key not in DEFAULT_NAME_RULE:
        return f"未知命名规则项：{key}", ""
    if key == "desc_length":
        try:
            number = int(value)
        except (TypeError, ValueError):
            return f"desc_length 需要整数，收到 {value!r}", ""
        if not 1 <= number <= 200:
            return "desc_length 需在 1~200 之间", ""
        return "", ""
    text = "" if value is None else str(value)
    if key == "datetime_format":
        return check_datetime_format(text)
    return check_template(key, text)


def _normalize_name_rule(key: str, value: Any) -> Tuple[Any, Optional[str]]:
    """规范化命名规则的值，返回 (可落库的值, 错误)。"""
    error, _warn = _check_name_rule(key, value)
    if error:
        return None, error
    if key == "desc_length":
        return int(value), None
    return str(value).strip(), None


def _column_ddl(column: str, type_name: str, default: Any) -> str:
    """拼 ADD COLUMN 的 DDL 片段（补列时 SQLite 要求写明默认值）。"""
    literal = f"'{default}'" if type_name == "TEXT" else str(default)
    return f"{type_name} NOT NULL DEFAULT {literal}"


def _to_int(value: Any, default: int = 0) -> int:
    """把 0/1、'0'、'true'、True 等统一转成 int。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().lower()
    if text in ("true", "yes", "on"):
        return 1
    if text in ("false", "no", "off", ""):
        return 0
    try:
        return int(float(text))
    except ValueError:
        return default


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
        return iter(self._rows)


class _GuardedConnection:
    """把 sqlite3 连接包一层：每次 `execute()` 都在锁内把结果取完。

    只转发本类真正用到的成员，不加魔法。锁用 ConfigDB 那把可重入锁，
    这样 `with db.tx() as conn:` 里的调用不会自己把自己锁死。
    """

    def __init__(self, conn: "sqlite3.Connection", lock):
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


class ConfigDB:
    """SQLite 配置库。所有读写都走这里，业务代码不再直接碰 ini/json。"""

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

    # ---------- 命名规则 ----------

    def get_name_rule(self) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM name_rule WHERE id = 1").fetchone()
        if not row:
            return dict(DEFAULT_NAME_RULE)
        # 逐键取值而不是 dict(row)：老库补列之前缺的键要退回默认值，
        # 否则 UI 上会显示 None 模板。
        keys = set(row.keys())
        return {
            k: (row[k] if k in keys and row[k] is not None else DEFAULT_NAME_RULE[k])
            for k in DEFAULT_NAME_RULE
        }

    @staticmethod
    def check_name_rule(key: str, value: Any) -> Tuple[Optional[str], str]:
        """校验单条命名规则，返回 (错误, 警告)。UI 可在写入前先跑一遍。"""
        return _check_name_rule(key, value)

    def save_name_rule(self, **kwargs) -> Dict[str, Any]:
        """写入命名规则，返回实际写入的 {键: 值}。

        模板会先校验，非法值直接抛 ValueError（总比落库后下载出一堆乱名字强）。
        未知键静默忽略，保持与调用方的宽松约定。
        """
        fields: Dict[str, Any] = {}
        for key, value in kwargs.items():
            if key not in DEFAULT_NAME_RULE:
                continue
            clean, error = _normalize_name_rule(key, value)
            if error:
                raise ValueError(error)
            fields[key] = clean
        if not fields:
            return {}
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{k} = :{k}" for k in fields)
        self.conn.execute(f"UPDATE name_rule SET {assignments} WHERE id = 1", fields)
        self.conn.commit()
        return {k: v for k, v in fields.items() if k != "updated_at"}

    # ---------- 下载设置 ----------

    def get_download_settings(self) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM download_settings WHERE id = 1").fetchone()
        if not row:
            return dict(DEFAULT_DOWNLOAD_SETTINGS)
        keys = set(row.keys())
        return {
            k: (row[k] if k in keys else DEFAULT_DOWNLOAD_SETTINGS[k]) for k in SETTING_SPECS
        }

    def get_setting(self, key: str, default: Any = None) -> Any:
        if key not in SETTING_SPECS:
            raise KeyError(f"未知设置项：{key}")
        row = self.conn.execute(
            f"SELECT {key} FROM download_settings WHERE id = 1"
        ).fetchone()
        if row is None or row[0] is None:
            return DEFAULT_DOWNLOAD_SETTINGS[key] if default is None else default
        return row[0]

    def set_setting(self, key: str, value: Any) -> Any:
        """单条设置写入，返回落库后的值（已按类型与范围校验）。"""
        return self.save_download_settings(**{key: value}).get(key)

    def save_download_settings(self, **kwargs) -> Dict[str, Any]:
        """批量写入设置。返回实际写入的 {键: 值}，便于调用方回显。"""
        fields: Dict[str, Any] = {}
        for key, value in kwargs.items():
            if key not in SETTING_SPECS:
                continue
            typ = SETTING_SPECS[key][0]
            if key == "log_level":
                level = str(value).strip().upper()
                if level not in ("DEBUG", "INFO", "WARN", "ERROR"):
                    raise ValueError(
                        f"日志级别只能是 DEBUG / INFO / WARN / ERROR，收到：{value}"
                    )
                fields[key] = level
                continue
            fields[key] = str(value) if typ == "TEXT" else self._clamp_int(key, value)
        if not fields:
            return {}
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{k} = :{k}" for k in fields)
        self.conn.execute(f"UPDATE download_settings SET {assignments} WHERE id = 1", fields)
        self.conn.commit()
        fields.pop("updated_at", None)
        return fields

    @staticmethod
    def _clamp_int(key: str, value: Any) -> int:
        """转成 int 并限制在 SETTING_SPECS 声明的范围内。"""
        num = _to_int(value, DEFAULT_DOWNLOAD_SETTINGS.get(key, 0))
        low, high = _RANGE_FIELDS.get(key, (None, None))
        if low is not None:
            num = max(low, num)
        if high is not None:
            num = min(high, num)
        return num

    # ---------- cookie ----------

    def has_login(self) -> bool:
        """库里有没有能证明「已登录」的凭据。

        不能直接拿 cookie 条数当登录态：抖音在匿名状态下也会发一堆
        （ttwid / odin_tt / __ac_nonce…），几十条里可能一条登录凭据都没有。
        反过来，只要出现下面这几个名字里的任意一个，就说明扫码/登录流程
        真的走完了。界面与内核的「是否已登录」统一以这里为准。
        """
        marks = ",".join("?" for _ in LOGIN_COOKIE_NAMES)
        row = self.conn.execute(
            f"SELECT COUNT(*) FROM cookies WHERE name IN ({marks}) "
            "AND TRIM(COALESCE(value, '')) <> ''",
            tuple(LOGIN_COOKIE_NAMES),
        ).fetchone()
        return bool(row and row[0])

    def get_cookies(self) -> List[Dict[str, Any]]:
        """以 Playwright 需要的结构返回 cookie 列表。"""
        rows = self.conn.execute(
            "SELECT name, value, domain, path, expires, http_only, secure, same_site "
            "FROM cookies ORDER BY id"
        ).fetchall()
        result = []
        for r in rows:
            item = {
                "name": r["name"],
                "value": r["value"],
                "domain": r["domain"] or ".douyin.com",
                "path": r["path"] or "/",
            }
            if r["expires"] is not None:
                item["expires"] = r["expires"]
            item["httpOnly"] = bool(r["http_only"])
            item["secure"] = bool(r["secure"])
            if r["same_site"]:
                item["sameSite"] = r["same_site"]
            result.append(item)
        return result

    def get_cookies_json(self) -> str:
        """供 ini.header['cookie'] 使用，保持 InitBrowser 的 json.loads 行为不变。"""
        return json.dumps(self.get_cookies(), ensure_ascii=False)

    def get_cookie_header(self) -> str:
        """供 requests 使用的 name=value; 形式。"""
        return "".join(f"{c['name']}={c['value']};" for c in self.get_cookies())

    def save_cookies(self, cookies: Iterable[Dict[str, Any]]) -> int:
        """全量替换 cookie 表，返回写入条数。"""
        rows = []
        for c in cookies:
            if not c.get("name"):
                continue
            # Playwright 用 expires，Selenium 导出的旧数据用 expiry
            expires = c.get("expires")
            if expires is None:
                expires = c.get("expiry")
            try:
                expires = float(expires) if expires is not None else None
            except (TypeError, ValueError):
                expires = None
            rows.append(
                (
                    c["name"],
                    c.get("value", ""),
                    c.get("domain"),
                    c.get("path") or "/",
                    expires,
                    _to_int(c.get("httpOnly", c.get("http_only", 0))),
                    _to_int(c.get("secure", 0)),
                    c.get("sameSite") or c.get("same_site"),
                    _now(),
                )
            )
        with self.tx() as conn:
            conn.execute("DELETE FROM cookies")
            conn.executemany(
                "INSERT INTO cookies (name, value, domain, path, expires, http_only, "
                "secure, same_site, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def clear_cookies(self) -> None:
        with self.tx() as conn:
            conn.execute("DELETE FROM cookies")

    def cookie_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM cookies").fetchone()[0]

    @staticmethod
    def parse_cookie_text(raw: str) -> List[Dict[str, Any]]:
        """容错解析：既接受 Playwright 的 JSON 列表，也接受 name=value; 字符串。"""
        if not raw:
            return []
        raw = raw.strip()
        if raw.startswith("["):
            try:
                data = json.loads(raw)
                return [c for c in data if isinstance(c, dict) and c.get("name")]
            except json.JSONDecodeError:
                return []
        cookies = []
        for part in raw.split(";"):
            if "=" not in part:
                continue
            name, _, value = part.partition("=")
            cookies.append(
                {
                    "name": name.strip(),
                    "value": value.strip(),
                    "domain": ".douyin.com",
                    "path": "/",
                }
            )
        return cookies

    # ---------- 下载列表 ----------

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

    # ---------- 主页档案（author） ----------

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
        "failed": "COALESCE(last_error, '') <> ''",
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
        """昵称改名落库：旧昵称进 nickname_prev，并写一条改名履历。"""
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
        `_write_record` 拿不到 `last_author_record` 就写不进 sec_uid。所以只按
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

    # ---------- 下载记录（download_record）----------
    #
    # 这张表是「按作品去重」的基石：以前判断"下过没有"靠 os.path.exists，
    # 一旦改了文件名模板或保存目录，同一个作品就会被重新下一遍。
    # 改成查记录后，去重与文件名、路径彻底解耦。
    #
    # media_type / status 的合法值放在 Python 侧校验，**不写进 CHECK 约束**：
    # 清单的 list_type 已经吃过一次亏（改 CHECK 要重建表），这里不再重复。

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

        media_type / status 不在白名单里**直接报错**，不再静默改写成
        video / success：那样写出来的错数据看着一切正常，查起来只能靠猜
        （调用方是 download_service._write_record，它把异常记成一条 warn，
        不会影响下载结果本身）。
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
        with self.tx() as conn:
            cursor = conn.execute(
                """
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
                """,
                (aweme_id, author_sec_uid, author_name, title, media_type,
                 file_path, int(file_size or 0), int(width or 0), int(height or 0),
                 status, error_message, task_run_id, _now(), published_at or ""),
            )
            return cursor.lastrowid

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

    # ---------- 旧配置导入 ----------

    def import_legacy(self) -> Optional[str]:
        """从 config/config.json 或 config.ini 导入一次，返回来源描述；无可导入返回 None。"""
        if LEGACY_JSON.exists():
            if self._import_json(LEGACY_JSON):
                return str(LEGACY_JSON)
        if LEGACY_INI.exists():
            if self._import_ini(LEGACY_INI):
                return str(LEGACY_INI)
        return None

    def _import_json(self, path: Path) -> bool:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return False

        cfg = data.get("config", {}) or {}
        nr = cfg.get("NameRule", {}) or {}
        ds = cfg.get("DownloadSettings", {}) or {}

        self.save_name_rule(
            datetime_format=nr.get("datetimeformat", DEFAULT_NAME_RULE["datetime_format"]),
            desc_length=_to_int(nr.get("desclength"), 50),
            video_name=nr.get("videoname", DEFAULT_NAME_RULE["video_name"]),
            image_name=nr.get("imagename", DEFAULT_NAME_RULE["image_name"]),
            image_album_name=nr.get("imagealbumname", DEFAULT_NAME_RULE["image_album_name"]),
        )
        self.save_download_settings(
            user_avatar_download=_to_int(ds.get("useravatardownload", 0)),
            video_cover_download=_to_int(ds.get("videocoverdownload", 0)),
            video_music_download=_to_int(ds.get("videomusicdownload", 0)),
            video_desc_download=_to_int(ds.get("videodescdownload", 0)),
            image_music_download=_to_int(ds.get("imagemusicdownload", 0)),
            image_desc_download=_to_int(ds.get("imagedescdownload", 0)),
            quick_download=_to_int(ds.get("quickdownload", 0)),
            frontpage_only=_to_int(ds.get("frontpageonly", 0)),
            force_best_quality=_to_int(ds.get("forcebestquality", 0)),
            init_url=ds.get("initurl", ""),
        )

        cookies = self.parse_cookie_text(ds.get("cookie", "") or "")
        if cookies:
            self.save_cookies(cookies)

        # 兼容两种历史结构：download_lists 字典，或 download_list 扁平数组
        lists = data.get("download_lists")
        if isinstance(lists, dict):
            for list_type in LIST_TYPES:
                for item in lists.get(list_type, []) or []:
                    url = (item or {}).get("url")
                    if url:
                        self.add_download_item(list_type, url, (item or {}).get("remark", ""))
        elif isinstance(lists, list):
            self._import_flat_list(lists)
        flat = data.get("download_list")
        if isinstance(flat, list):
            self._import_flat_list(flat)
        return True

    def _import_flat_list(self, items: List[Dict[str, Any]]) -> None:
        """把 [{type:'主页', url:...}] 这种扁平数组导入，type 里可能带 [ERROR:...] 前缀。"""
        mapping = {"主页": "home", "home": "home", "喜欢": "like", "like": "like",
                   "合集": "collection", "collection": "collection"}
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_type = str(item.get("type", "") or "")
            error = ""
            if raw_type.startswith("[ERROR:"):
                end = raw_type.find("]")
                if end != -1:
                    error = raw_type[6:end]
                    raw_type = raw_type[end + 1:]
            list_type = mapping.get(raw_type.strip(), "home")
            url = item.get("url")
            if not url:
                continue
            self.add_download_item(list_type, url, raw_type.strip())
            if error:
                self.mark_download_error(url, error)

    def _import_ini(self, path: Path) -> bool:
        try:
            import configparser

            raw = path.read_bytes()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                # 老 config.ini 多数是中文 Windows 的 GBK/GB18030。先按 GB18030
                # 硬试（它是 GBK 的超集，能可靠覆盖这些文件），比 chardet 更准：
                # chardet 对短文本经常给出高置信度的错误猜测（实测把 GBK 认成
                # MacRoman），照它解码会静默产出乱码。GB18030 失败再退回 chardet
                # 兜底，最后才用 replace 保证不因编码问题整份导入失败。
                try:
                    text = raw.decode("gb18030")
                except UnicodeDecodeError:
                    import chardet

                    enc = chardet.detect(raw)["encoding"] or "utf-8"
                    text = raw.decode(enc, errors="replace")

            cf = configparser.RawConfigParser()
            cf.read_string(text)

            def get(section, option, default=""):
                try:
                    return cf.get(section, option)
                except Exception:
                    return default

            self.save_name_rule(
                datetime_format=get("NameRule", "dateTimeFormat",
                                    DEFAULT_NAME_RULE["datetime_format"])
                or get("NameRule", "datetimeformat", DEFAULT_NAME_RULE["datetime_format"]),
                desc_length=_to_int(get("NameRule", "descLength", "50")
                                    or get("NameRule", "desclength", "50"), 50),
                video_name=get("NameRule", "videoName") or get("NameRule", "videoname")
                or DEFAULT_NAME_RULE["video_name"],
                image_name=get("NameRule", "imageName") or get("NameRule", "imagename")
                or DEFAULT_NAME_RULE["image_name"],
                image_album_name=get("NameRule", "imageAlbumName")
                or get("NameRule", "imagealbumname")
                or DEFAULT_NAME_RULE["image_album_name"],
            )
            self.save_download_settings(
                user_avatar_download=_to_int(get("DownloadSettings", "userAvatarDownload", "0")),
                video_cover_download=_to_int(get("DownloadSettings", "videoCoverDownload", "0")),
                video_music_download=_to_int(get("DownloadSettings", "videoMusicDownload", "0")),
                video_desc_download=_to_int(get("DownloadSettings", "videoDescDownload", "0")),
                image_music_download=_to_int(get("DownloadSettings", "imageMusicDownload", "0")),
                image_desc_download=_to_int(get("DownloadSettings", "imageDescDownload", "0")),
                quick_download=_to_int(get("DownloadSettings", "quickDownload", "0")),
                frontpage_only=_to_int(get("DownloadSettings", "frontpageOnly", "0")),
                force_best_quality=_to_int(get("DownloadSettings", "forceBestQuality", "0")),
                init_url=get("DownloadSettings", "initURL") or get("DownloadSettings", "initurl", ""),
            )
            cookies = self.parse_cookie_text(get("DownloadSettings", "cookie", ""))
            if cookies:
                self.save_cookies(cookies)
            return True
        except Exception:
            return False


_DB: Optional[ConfigDB] = None


def get_db(db_path: Optional[os.PathLike | str] = None, auto_migrate: bool = True) -> ConfigDB:
    """进程内共享的单例。"""
    global _DB
    if _DB is None:
        _DB = ConfigDB(db_path)
        _DB.init_schema(auto_migrate=auto_migrate)
    return _DB


if __name__ == "__main__":
    db = get_db()
    print(f"数据库：{db.db_path}")
    print(f"来源：{db.get_meta('migrated_from') or '新建'}")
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
