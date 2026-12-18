# -*- coding: utf-8 -*-
"""配置库的常量、表结构与纯函数助手。"""

from __future__ import annotations

import time
from typing import Any, Dict, Optional, Tuple

from core.naming import TEMPLATE_SPECS, check_datetime_format, check_template
from core.paths import DATA_ROOT, save_dir_error

# 配置库跟着数据根走：源码态它就是仓库根，打包态由 DY_DATA_ROOT 决定
CONFIG_DIR = DATA_ROOT / "config"
DEFAULT_DB_PATH = CONFIG_DIR / "config.db"

SCHEMA_VERSION = "4"

# list_type 合法值，与 MultipleDownload 里的分支保持一致
LIST_TYPES = ("home", "like", "collection")

# 下载记录与任务历史的白名单。
# 刻意不写成 SQL 的 CHECK 约束：约束写进表结构后想扩充就得重建表，
# 而 list_type 已经吃过一次这个亏（见 docs/data-layer.md §3.2、笔记 N21）。
# RECORD_MEDIA_TYPES 是**记录分类**，比下载任务的 kind（core.domain.DOWNLOAD_KINDS）
# 多一个 image_album：图集首图那条记录用它标记"这条是这个作品的本体"。
# 两张表的关系由 tests/test_record.py【9】钉住，别再各改一边。
RECORD_MEDIA_TYPES = ("video", "image_album", "image", "music", "cover", "avatar")
# 「这个作品下到了」只认这两种：视频作品记 video，图集作品记它的首图 image_album
# （records.py 里 is_primary 那一步）。音乐与封面是附属产物 —— 只下到它们不算下过，
# 这是 D10 定的口径，去重查询（downloaded_aweme_ids）照它筛，否则一部作品因为
# 附带下一张封面成功，以后就再也不会被采第二遍。
PRIMARY_MEDIA_TYPES = ("video", "image_album")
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
    "log_keep_days":         ("INTEGER", 30, 0, 365, "日志保留天数",
                              "超过天数的运行日志与按天汇总会被清理，0 表示不清理"),
}

DEFAULT_DOWNLOAD_SETTINGS = {k: v[1] for k, v in SETTING_SPECS.items()}

# 非 0/1 的整数项，save_download_settings 不做布尔化截断
_INT_FIELDS = {k for k, spec in SETTING_SPECS.items() if spec[0] == "INTEGER"}
_RANGE_FIELDS = {k: (spec[2], spec[3]) for k, spec in SETTING_SPECS.items()}

# 日志级别只有这一份：文件日志、设置校验、API 与界面下拉都从这里派生。
LOG_LEVELS = ("DEBUG", "INFO", "WARN", "ERROR")


def setting_label(key: str) -> str:
    """设置项的中文标签；唯一来源是 SETTING_SPECS 的第 5 个元素。"""
    spec = SETTING_SPECS.get(key)
    return str(spec[4]) if spec and len(spec) > 4 else str(key)


def setting_error(key: str, value: Any) -> str:
    """校验单项设置，返回错误消息；空串表示合法。

    这是 API、CLI、tools 共用的唯一校验入口：存储层写入前也会调用它，
    避免只靠 HTTP 层校验时 CLI 把 save_dir/log_dir 写成危险根。
    """
    spec = SETTING_SPECS.get(key)
    if spec is None:
        return f"未知设置项：{key}"
    label = setting_label(key)
    if spec[0] != "INTEGER":
        text = str(value if value is not None else "").strip()
        if key == "log_level":
            if text.upper() not in LOG_LEVELS:
                return f"日志级别只能是 {' / '.join(LOG_LEVELS)}，收到：{value}"
            return ""
        if key in ("save_dir", "log_dir"):
            if not text:
                return f"{label}不能为空"
            return save_dir_error(text, label, forbid_data_root=(key == "log_dir"))
        if key == "init_url" and text and not text.lower().startswith(("http://", "https://")):
            return f"{label}要以 http:// 或 https:// 开头，不用就留空"
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, str) and value.strip().lower() in (
        "true", "false", "yes", "no", "on", "off",
    ):
        return ""
    try:
        num = int(value)
    except (TypeError, ValueError):
        return f"{key} 需要一个数字，收到：{value}"
    low, high = spec[2], spec[3]
    if low is not None and num < low:
        return f"{key} 不能小于 {low}"
    if high is not None and num > high:
        return f"{key} 不能大于 {high}"
    return ""

SETTING_GROUPS = {
    "下载内容": ["user_avatar_download", "video_cover_download", "video_music_download",
               "video_desc_download", "image_music_download", "image_desc_download"],
    "采集策略": ["quick_download", "frontpage_only", "force_best_quality",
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
        # （见 docs/data-layer.md §5 与 docs/ui.md §2）。
        "save_dir": "TEXT DEFAULT ''",
    },
    "download_record": {
        # 作品发布时间（v4 追加），来自 aweme 的 create_time。
        # 固定 'YYYY-MM-DD HH:MM:SS'：界面按它倒序排，字典序必须等于时间序，
        # 所以不能借用文件名那套可配置的 datetime_format。空串 = 还不知道。
        "published_at": "TEXT DEFAULT ''",
    },
    "task_run": {
        # 断点续传（2026-10-17）：这条 run 是继续哪一条 run 的。
        # NULL = 原生任务；非空 = 续跑，界面详情列据此显示「续自 #N」。
        # **不设外键**：ALTER ADD COLUMN 带 REFERENCES 受 SQLite 限制，
        # 且删父行时的处理走代码更直白（见 RecordsMixin.delete_task_run，
        # 与 download_record.task_run_id 置空同一口径，docs/data-layer.md §3.6）。
        "resumed_from": "INTEGER",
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
# download_record 的复合索引同样排在这里：published_at 也是 EXTRA_COLUMNS 补的列，
# 新库与老库都走这一条（init_schema 会先补列再执行本段），不必在 SCHEMA_SQL 再抄一遍。
# 覆盖界面默认的「发布时间/下载时间 × 新到旧/旧到新 + 任务/主播/类型筛选」组合，
# 避免每次翻页都全表扫描 + 临时 B 树排序（记录页/媒体库每翻一页都走这条）。
POST_MIGRATE_SQL = """
CREATE INDEX IF NOT EXISTS idx_download_list_author ON download_list (author_id);
CREATE INDEX IF NOT EXISTS idx_dr_published ON download_record (published_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_dr_downloaded ON download_record (downloaded_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_dr_media_published ON download_record (media_type, published_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_dr_run_published ON download_record (task_run_id, published_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_dr_author_published ON download_record (author_sec_uid, published_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_dr_author_name ON download_record (author_name, published_at DESC, id DESC) WHERE author_sec_uid = '';
CREATE INDEX IF NOT EXISTS idx_dr_author_pair ON download_record (author_sec_uid, author_name) WHERE author_name <> '';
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
