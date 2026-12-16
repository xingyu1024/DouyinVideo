# -*- coding: utf-8 -*-
"""本地 API 的业务应用层。"""

from __future__ import annotations

import os
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from adapters.browser import BROWSER_VIEW_MARKER
from adapters.self_profile import fetch_self_profile
from core.naming import PLACEHOLDERS, SAMPLE_VARIABLES, TEMPLATE_SPECS
from core.naming import check_template, preview_template
from core.paths import DATA_ROOT, save_dir_error
from core.services import MODE_LABELS as TASK_MODE_LABELS
from core.services.author_service import effective_dir, find_record_by_url, records_as_rows
from core.services.record_paths import PathResolver
from core.storage import (
    LIST_TYPES,
    RECORD_MEDIA_TYPES,
    SETTING_GROUPS,
    SETTING_LABELS,
    SETTING_SPECS,
)
from core.url_parser import (
    LinkKind,
    canonical_url,
    classify_url,
    extract_sec_uid,
    parse_share_text,
    resolve_short,
)
from core.version import APP_VERSION

from app.api_context import (
    ApiContext,
    ApiObserver,
    AskChannel,
    EventBroadcaster,
    TaskRunner,
)
from app.container import Runtime, build_runtime


VIEW_PAGE_PATH = f"/{BROWSER_VIEW_MARKER}"
VIEW_PAGE_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>浏览器视图</title><style>
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
background:#0e0e10;color:#6b6b74;font:13px/1.8 system-ui,"Microsoft YaHei";
-webkit-user-select:none}
.box{text-align:center;max-width:320px}
.badge{width:44px;height:44px;margin:0 auto 14px;border-radius:50%;display:flex;
align-items:center;justify-content:center;background:rgba(37,244,238,.1);
border:1px solid rgba(37,244,238,.25)}
.dot{width:9px;height:9px;border-radius:50%;background:#25f4ee}
h1{font-size:14px;font-weight:600;color:#e8e8ec;margin:0 0 6px}
p{margin:0;font-size:12px;color:#6b6b74}
</style></head><body><div class="box">
<div class="badge"><span class="dot"></span></div>
<h1>浏览器视图已就绪</h1>
<p>点界面上的「接管浏览器」后，这里就会显示真正的抖音页面。<br>登录、人机验证、采集都在这个区域里完成。</p>
</div></body></html>"""

# 预览接口按后缀猜 Content-Type。没列进来的一律 octet-stream ——
# <img>/<video> 认不出来时自己会报错，界面那边有兜底提示。
MEDIA_TYPES: Dict[str, str] = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
    ".webm": "video/webm", ".mkv": "video/x-matroska",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp",
    ".avif": "image/avif", ".heic": "image/heic",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac",
    ".wav": "audio/wav", ".flac": "audio/flac", ".ogg": "audio/ogg",
}

# 同一张表兼作放行名单：`/api/media` 与「用系统程序打开」只认这些后缀。
# 数据根里躺着 config\config.db（会话 cookie 明文）与 Log\，只按"落在某个根以内"
# 判定的话，一个 token 就能把库整份下载走（实测确实回 200 带正文）。
# 记录那边的 file_exists **不**跟着这条判：它回答的是"文件在不在"，
# 把一个存在的非媒体文件标成"已不在磁盘上"是更坏的假消息。
PREVIEW_SUFFIXES = frozenset(MEDIA_TYPES)


def previewable(path: Path) -> bool:
    """这个文件允不允许被 `/api/media` 读出来，或交给系统默认程序打开。"""
    return path.suffix.lower() in PREVIEW_SUFFIXES

# 任务模式 -> 中文名：**从 core 取，不在这儿再抄一份**。这张表同时经
# `/api/bootstrap` 的 `modes` 字段下发给界面（记录页「类型」列读它），所以
# 在这里抄第二份就等于「同一次任务，任务条一个名字、记录页另一个名字」。
# 见 core/services/download_service/_constants.py 的注释。
MODE_LABELS: Dict[str, str] = TASK_MODE_LABELS

# 允许"排队"的任务模式：忙的时候不拒绝，排进 TaskRunner 的待跑队列，
# 等当前任务收尾再自动开跑（见 app/api_context.TaskRunner）。
#
# 判据不是"活大不大"，而是**它要独占那个 Playwright 页面多久**：凡是"一个目标
# 一件事"的单件任务，排队只是把它往后挪；而 `authors` / `batch` 这类整批任务
# 本身就是几十分钟的长活，再叠一条长队列既没意义，也掩盖了用户真正想跑的是哪一批，
# 所以它们仍然忙则拒绝。
#
# 主页输入框里能粘出来的五类链接（主页 / 喜欢 / 合集 / 收藏 / 单条作品）全在
# 这里。2026-11-01 之前只有 `home` 能排，手上还在采集时再粘一条作品链接会被
# 一句「已有任务在运行」顶回去——而用户想的只是"排着，等它跑完就下"。
QUEUEABLE_MODES = frozenset({
    "home", "like", "collection", "favorite", "my_like", "single",
    "author", "refresh",
})

# 读的是**自己账号**的那两类：没有目标地址，去重键固定。
SELF_MODES = frozenset({"favorite", "my_like"})

# 按"这位主播"认身份的模式：地址里那段 sec_uid 才是它们的身份。
# `like` 与 `home` 可能指向同一位主播，但任务不同（一个读喜欢列表、一个采作品），
# 命名空间分开——合成一个键就是把用户点的另一件事静默吞掉。
AUTHOR_KEYED_MODES = frozenset({"home", "author", "refresh", "like"})

# 作品/合集地址把各自的 id 放在第一段后面：/video/<id>、/note/<id>、
# /slide/<id>、/collection/<id>、/mix/<id>。
_ID_KINDS = frozenset({"video", "note", "slide", "collection", "mix"})


def path_ident(url: str) -> str:
    """从作品/合集地址里抠出那段 id；认不出来返回空串（不做猜测）。

    为什么单条作品不能像主播那样按 sec_uid 认：同一位主播有无数条作品，用主播
    身份当键会把两条不同的作品算成同一件，后粘的那条直接被判成重复而吞掉。
    """
    text = canonical_url(url)
    try:
        parsed = urlparse(text if "://" in text else "https://" + text)
    except Exception:  # noqa: BLE001 - 畸形地址交给调用方的兜底
        return ""
    seg = [s for s in (parsed.path or "/").split("/") if s]
    if len(seg) >= 2 and seg[0] in _ID_KINDS:
        return seg[1]
    # 弹窗类地址（/mix/detail?modal_id=…）把 id 放在查询串里
    query = parse_qs(parsed.query or "")
    for key in ("modal_id", "item_id", "mix_id", "collection_id"):
        value = (query.get(key) or [""])[0]
        if value:
            return value
    return ""


def queue_key(url: str, mode: str, db: Any = None) -> str:
    """排队去重键：同一个目标不排两次、不跑两次。

    键一律按任务类型分命名空间，目标身份则按"这个模式认什么"来取：

    - `home` / `author` / `refresh` / `like` 认 sec_uid（拿不到时先查档，最后
      退回规范化 URL）；
    - `single` / `collection` 认那条内容自己的 id（见 `path_ident`）；
    - `favorite` / `my_like` 读的是自己的账号，固定键。

    抖音的同一个目标有多种地址长相（短链、带 showTab 的主页、iesdouyin 老分享
    域），按原始串算键会把同一件事算成两件、排队跑两遍。
    """
    target = (url or "").strip()
    if mode in SELF_MODES:
        return f"{mode}:self"
    if not target:
        return ""
    ident = ""
    if mode in AUTHOR_KEYED_MODES:
        ident = extract_sec_uid(target)
        if not ident and db is not None:
            try:
                record = find_record_by_url(db, target)
            except Exception:  # noqa: BLE001 - 查档失败不阻断任务提交
                record = None
            if record:
                ident = str(record.get("sec_uid") or "")
    else:
        ident = path_ident(target)
    return f"{mode}:{ident or canonical_url(target).strip().rstrip('/')}"

# 可以「继续」的任务模式（断点续传，2026-10-17）：用户停止过的**单件**任务。
# 批量任务（authors / batch）不产生整流行，历史里每一行本来就是可续的单件
# ——「继续」一个批量 = 重新点对应的批量按钮（R3）。failed 不给继续（R9）：
# 可续状态只有 cancelled 一种，它与"用户主动停止"同权（崩溃结算也落它，C9）。
RESUMABLE_MODES = frozenset({"home", "like", "favorite", "single", "collection"})


def run_resumable(row: Dict[str, Any]) -> bool:
    """这条任务历史能不能「继续」（内核与界面共用的同一判据）。

    `resume_task()` 的校验是权威；`/api/runs` 每行回显的 `resumable` 布尔
    只是它的回声 —— 界面只读，不自带词表。老内核没有这个键 → 前端拿不到
    → 按钮不渲染，向前向后都兼容。
    """
    return (str(row.get("status") or "") == "cancelled"
            and str(row.get("task_type") or "") in RESUMABLE_MODES)


def free_port() -> int:
    """向操作系统要一个空闲端口（port=0 时用）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


LOG_LEVELS = ("DEBUG", "INFO", "WARN", "ERROR")


def setting_error(key: str, value: Any) -> str:
    """写设置前自己先校验一遍。

    不能只靠 ConfigDB.set_setting：它对未知键是静默忽略、对超范围是静默截断，
    终端里无所谓，UI 上用户会以为自己输的 9999 就这么存进去了。
    """
    spec = SETTING_SPECS.get(key)
    if spec is None:
        return f"未知设置项：{key}"
    if spec[0] != "INTEGER":
        if key == "log_level" and str(value).strip().upper() not in LOG_LEVELS:
            return f"日志级别只能是 {' / '.join(LOG_LEVELS)}，收到：{value}"
        label = SETTING_LABELS.get(key, key)
        text = str(value if value is not None else "").strip()
        if key in ("save_dir", "log_dir"):
            if not text:
                return f"{label}不能为空"
            # 这两个根直接决定读取侧（/api/media、打开目录）的放行范围，
            # 所以校验放在写入这一步
            return save_dir_error(text, label)
        if key == "init_url" and text and not text.lower().startswith(("http://", "https://")):
            return f"{label}要以 http:// 或 https:// 开头，不用就留空"
        return ""
    if isinstance(value, bool):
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


def _as_row(row: Any) -> Dict[str, Any]:
    """sqlite3.Row / dict 统一转成可 JSON 序列化的 dict。"""
    if row is None:
        return {}
    if isinstance(row, dict):
        return dict(row)
    try:
        return {k: row[k] for k in row.keys()}
    except Exception:  # pragma: no cover
        return dict(row)


# ---------------- 业务主体 ----------------


class ApiApp:
    """持有运行时与 UI 所需状态，所有 API 逻辑都在这里。"""

    #: 保存根名单缓存的寿命，见 _save_roots。写入侧都会显式失效，这个数只兜
    #: "从另一个进程改了 save_dir"那一种，所以宁短勿长。
    SAVE_ROOTS_TTL = 5.0

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 0,
        token: str = "",
        static_dir: Optional[str] = None,
        db_path: Optional[str] = None,
        cdp_port: int = 0,
    ) -> None:
        self.host = host
        self.port = port or free_port()
        self.token = token
        self.static_dir = Path(static_dir).resolve() if static_dir else None
        self.db_path = db_path
        self.cdp_port = cdp_port
        self.started_at = time.time()
        # 版本只从 pyproject.toml 派生（core/version.py 由 packaging/sync_version.py 刷），
        # 手改这里会让"安装包名 / 界面显示 / 内核自报"三处各说各话。
        self.version = APP_VERSION

        # **唯一的 worker 线程**：所有会碰到 Playwright 的操作都必须排到它上面。
        # 同步 API 绑定在自己那套 greenlet 上，跨线程调用同一个 page 会直接抛
        # "cannot switch to a different thread"，所以这里宁可串行也不能拆。
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="kernel")
        self.bus = EventBroadcaster()
        self.ask_channel = AskChannel(self.bus.publish)
        self.api_context = ApiContext(self.bus, self.ask_channel)
        # run_status 回调：TaskRunner 的 end 事件经它带出落库状态（status /
        # resume），TaskRunner 自己不碰数据库（见 _current_run_info）。
        self.runner = TaskRunner(self.bus, executor=self.executor,
                                 run_status=self._current_run_info)
        self.runtime: Optional[Runtime] = None
        self._lock = threading.Lock()
        # 保存根名单的缓存，见 _save_roots。时间是单调钟，改系统时间不会把它提前失效。
        self._save_roots_cache: Optional[List[Path]] = None
        self._save_roots_at = 0.0
        # 读取侧路径解析器（改名后旧 file_path 的回退），见 resolve_path。
        # 懒构造：boot() 之前 self.db 还是 None，装配完再挂上真库。
        self._path_resolver: Optional[PathResolver] = None
        # 退出信号：/api/system/shutdown 与 Ctrl+C 都汇到这里，主线程据此走收尾。
        # 早先那条接口是起个线程 os._exit(0)，把 main() 的 finally 整个跳过 ——
        # runtime.close() 里的 WAL checkpoint、断开浏览器、日志落盘全没了。
        self.stop_event = threading.Event()
        # 账号信息（昵称 / 头像）那次出站请求的状态，见 refresh_account_profile。
        self._profile_at = 0.0
        self._profile_thread: Optional[threading.Thread] = None
        self._account_known = False

    # ---------- 内核装配 ----------

    @property
    def db(self) -> Any:
        return self.runtime.db if self.runtime else None

    @property
    def service(self) -> Any:
        return self.runtime.service if self.runtime else None

    @property
    def ready(self) -> bool:
        return self.runtime is not None

    def boot(self) -> None:
        """构建组合根。with_ui=False：终端界面与 Electron 二选一。"""
        if self.runtime is not None:
            return
        cdp_endpoint = f"http://127.0.0.1:{self.cdp_port}" if self.cdp_port else None
        runtime = build_runtime(
            db_path=self.db_path,
            with_ui=False,
            run_name="ui",
            extra_contexts=[self.api_context],
            extra_observers=[ApiObserver(self.bus)],
            cdp_endpoint=cdp_endpoint,
        )
        # 取消令牌要等 runtime 建好才有，回填到上下文与任务执行器
        self.api_context._token = runtime.token
        self.runner.token = runtime.token
        self.runtime = runtime
        # 上次崩溃 / 被杀进程留下的 running 行没人收尾：不开工结算，记录页
        # 会永远显示"还在跑"（G4）。结算成 cancelled（可续），与用户主动
        # 停止同权（C9）。幂等：没有遗留行就不出声。
        orphans = self.db.finish_orphan_task_runs()
        if orphans:
            self.api_context.log(
                f"上次 {len(orphans)} 个任务没跑完，已标记为可继续"
                f"（#{'、#'.join(str(i) for i in orphans)}）", "warn")
        self.bus.publish("hello", version=self.version, port=self.port)
        self.api_context.log("内核就绪", "success")

    def shutdown(self) -> None:
        self.bus.publish("bye", reason="服务端退出")
        runtime, self.runtime = self.runtime, None
        if runtime is not None:
            try:
                runtime.close()
            except Exception:  # noqa: BLE001
                pass

    # ---------- 构建 bundle：一次性给 UI 的静态元数据 ----------

    def settings_payload(self) -> Dict[str, Any]:
        values = self.db.get_download_settings()
        groups = []
        for group, keys in SETTING_GROUPS.items():
            items = []
            for key in keys:
                spec = SETTING_SPECS.get(key)
                if not spec:
                    continue
                items.append({
                    "key": key,
                    "label": SETTING_LABELS.get(key, spec[4] if len(spec) > 4 else key),
                    "hint": spec[5] if len(spec) > 5 else "",
                    "type": "bool" if spec[0] == "INTEGER" and spec[2] == 0
                            and spec[3] == 1 else spec[0].lower(),
                    "min": spec[2] if len(spec) > 2 else None,
                    "max": spec[3] if len(spec) > 3 else None,
                    "default": spec[1],
                    "value": values.get(key),
                })
            groups.append({"name": group, "items": items})
        return {"groups": groups, "count": len(values)}

    def name_rule_payload(self) -> Dict[str, Any]:
        rule = self.db.get_name_rule() if self.db else {}
        items = []
        for key, spec in TEMPLATE_SPECS.items():
            value = rule.get(key, spec[2])
            error, warning = check_template(key, str(value))
            items.append({
                "key": key,
                "label": spec[0],
                "hint": spec[1],
                "value": value,
                "default": spec[2],
                "preview": preview_template(key, str(value)),
                "error": error or "",
                "warning": warning or "",
            })
        return {
            "items": items,
            "placeholders": list(PLACEHOLDERS),
            "samples": dict(SAMPLE_VARIABLES),
        }

    def list_payload(self) -> Dict[str, Any]:
        rows = [_as_row(r) for r in self.db.get_download_list(only_enabled=False)]
        # "喜欢"已改为下载登录账号自己的喜欢列表（免链接），清单里再放 like 条目
        # 没有意义，所以新清单不再提供这个类型。老数据仍能读出来，只是不再可选；
        # 数据库里的 CHECK 约束刻意没动（改它要重建表，风险大于收益）。
        types = [t for t in LIST_TYPES if t != "like"]
        return {"types": types, "rows": rows, "count": len(rows)}

    def authors_payload(self, page: int = 1, page_size: int = 20,
                        status: str = "all", keyword: str = "",
                        sort: str = "default") -> Dict[str, Any]:
        """主页清单：分页 + 筛选 + 搜索 + 排序。

        刻意在 SQL 里分页：这张表会随着下载慢慢变长，界面一次拿全量迟早会卡。
        """
        status = status if status in self.db.AUTHOR_FILTERS else "all"
        result = self.db.query_authors(
            page=page, page_size=page_size, status=status, keyword=keyword, sort=sort
        )
        items = records_as_rows(result["rows"])
        registry = getattr(self.service, "author_registry", None) if self.runtime else None
        root = getattr(registry, "save_dir", "video") or "video"
        # 表格用不到的展示字段（头像、实际落盘目录）在这里补上，
        # 免得为了界面好看去动 records_as_rows 的契约。
        extra = {
            r["id"]: {
                "avatar_url": r.get("avatar_url", "") or "",
                "dir": effective_dir(r, root),
            }
            for r in result["rows"]
        }
        for item in items:
            item.update(extra.get(item["id"], {}))
        return {
            "rows": items,
            "count": result["total"],
            "total": result["total"],
            "page": result["page"],
            "pages": result["pages"],
            "page_size": result["page_size"],
            "status": status,
            "keyword": keyword,
            "sort": result["sort"],
            "counts": result["counts"],
        }

    def _save_roots(self) -> List[Path]:
        """下载产物可能落在的本机根目录（与 /api/media 的授权同一份口径）。

        数据根以内的相对路径以 DATA_ROOT 还原；但 save_dir 可以被写成绝对路径
        （全局设置、或主页清单里每个主播的覆写），那种文件本来就落在数据根之外。
        把这些根一并收齐，`file_exists` 与 /api/media 的放行范围就是同一份，不会
        再出现「记录说文件在、点开却是 403」的错位。停用的档案也算：它们的历史
        产物同样要能预览。

        这份名单是缓存的（`SAVE_ROOTS_TTL`），因为它的读法比写法多得多：
        /api/media 每帧都要过一遍，媒体库滚一轮就是几十次 —— 而每次都要读设置项
        再全表扫一遍主播档案。缓存返回的是**新列表**：`_open_roots` 会往上
        append 日志目录，直接把缓存那份交出去等于把日志目录攒进放行名单。
        """
        cached = self._save_roots_cache
        now = time.monotonic()
        if cached is not None and (now - self._save_roots_at) < self.SAVE_ROOTS_TTL:
            return list(cached)
        roots = self._collect_save_roots()
        self._save_roots_cache = roots
        self._save_roots_at = now
        return list(roots)

    def _collect_save_roots(self) -> List[Path]:
        roots: List[Path] = [DATA_ROOT]

        def add(value: Any) -> None:
            text = str(value or "").strip()
            if not text:
                return
            candidate = Path(text)
            roots.append(candidate if candidate.is_absolute() else DATA_ROOT / candidate)

        if self.db:
            try:
                add(self.db.get_download_settings().get("save_dir"))
            except Exception:  # noqa: BLE001 - 读不到设置就只留数据根
                pass
            try:
                for author in self.db.get_authors(only_enabled=False):
                    add(author.get("save_dir"))
            except Exception:  # noqa: BLE001 - 查不到档案就只留已收集的根
                pass
        return roots

    def invalidate_save_roots(self) -> None:
        """改过保存位置（全局或某个主播的覆写）之后叫一声。

        缓存只兜读多写少，兜不住"刚存完就按新目录取文件"这种顺序；写入侧显式
        失效才是确定性的。TTL 只用来兜住从别的进程（命令行、直接改库）动过的
        那一种 —— 那种没人会来叫这一声。
        不加锁：并发最多是各自重算一遍，赋值本身是原子的。
        """
        self._save_roots_cache = None
        _resolved_root.cache_clear()
        # 改名 / 改保存位置之后，救回来的旧路径也跟着变陈：解析缓存一起清。
        # 自动跟随抖音昵称那条路在服务层，不经过这里，由 5 秒 TTL 兜底。
        if self._path_resolver is not None:
            self._path_resolver.invalidate()

    @property
    def path_resolver(self) -> PathResolver:
        """唯一的读取侧路径解析器，三处接口共用。

        `self.db` 在 boot() 之前是 None，装配完换成真 ConfigDB，这里认出来就
        重新挂一次（顺带清掉旧库留下的缓存）。
        """
        if self._path_resolver is None:
            self._path_resolver = PathResolver(db=self.db)
        elif self._path_resolver.db is not self.db:
            self._path_resolver.set_db(self.db)
        return self._path_resolver

    def resolve_path(self, rel: str, sec_uid: str = "", *,
                     guard: str = "", roots: Optional[List[Path]] = None,
                     require_preview: bool = False) -> Optional[Tuple[str, Path]]:
        """把记录里可能过期的路径还原成盘上真实路径。

        为什么要在内核里算一遍而不是等 `<img>/<video>` 报错：浏览器的失败只会
        落到控制台一句 404，界面上那一条就这么空着，用户看不出是文件被搬走了
        还是预览坏了。改名后磁盘目录跟着 `folder_name` 走、记录里的 `file_path`
        却停在下载当时的名字（数据层 §5），按档案当前目录名回退一次就能救回。

        只标状态不删记录：记录是「下过什么」的去重依据，文件不在不等于没下过。

        `roots` 与 `/api/media` 用同一套放行根，绝对路径落在根外一律按「不在」，
        否则记录标着有文件、点开却是 403。`guard` 把三处口径隔开缓存：
        records 只判越界，media 还要媒体后缀，open 用的是含日志目录的另一份根。
        返回 `(落库形式的路径串, 绝对路径)`，前者给界面回显，后者给读文件。
        """
        if roots is None:
            roots = self._save_roots()

        def allowed(path: Path) -> bool:
            if not _within_any(path, roots):
                return False
            return not require_preview or previewable(path)

        return self.path_resolver.resolve(rel, sec_uid, allowed=allowed, guard=guard)

    @staticmethod
    def _media_types(raw: str) -> List[str]:
        """`media_type=video,image_album` → 白名单里那几个。

        与 `authors_payload` 的 `status` 同一套规矩：认不出的值直接丢掉，
        一个都不剩就等于不筛（脏值回落，不报错也不猜）。收的是**一组**而不是
        单值，因为界面把六种类型并成了四档，「图片」一档要同时盖
        `image_album`（图集代表行）与 `image`（图集内第 2 张起）。
        """
        want = [t.strip() for t in str(raw or "").split(",") if t.strip()]
        return [t for t in want if t in RECORD_MEDIA_TYPES]

    def records_payload(self, limit: int = 200,
                        task_run_id: Optional[int] = None,
                        page: int = 1, page_size: int = 0,
                        order: str = "downloaded", direction: str = "desc",
                        author_uid: str = "", author_name: str = "",
                        media_type: str = "") -> Dict[str, Any]:
        """下载记录：哪个作品、下到了哪、多大。

        分页在 SQL 里做（`download_record` 是全局去重表，只会越来越长）；
        `page_size` 为 0 时退回原来的「取最近 limit 条」旧行为，老调用点不受影响。
        `order` / `direction` 是排序档位（白名单见 `ConfigDB.RECORD_SORT_FIELDS`）：
        作品记录页按发布时间倒序，主页「最近下载」按下载时间倒序，脏值一律回落。
        `author_uid` / `author_name` 是「按主播筛选」，与 task_run_id 可以同时生效。
        `media_type` 是媒体库页「按类型筛」用的，逗号分隔的一**组**类型
        （界面上「图片」一档要同时盖 image_album 与 image）。

        分页时把生效中的筛选与排序**回显**出去：界面 store 是整份替换
        `data.records = result` 的，不回显就等于每翻一次页把用户选的档位清掉。

        每行额外给出 `file_exists`：文件还在不在磁盘上。界面据此决定要不要发
        `/api/media` 请求——文件不在了还照发，只会在控制台留一句 404。
        """
        # 一页只解析一次允许预览的根目录：逐行重算会把整张 author 表扫 N 遍。
        roots = self._save_roots()
        kinds = self._media_types(media_type)

        def rows_of(chunk: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            for item in chunk:
                rel = str(item.get("file_path") or "").strip()
                hit = (self.resolve_path(
                    rel, str(item.get("author_sec_uid") or ""),
                    guard="records", roots=roots) if rel else None)
                item["file_exists"] = hit is not None
                if hit is not None:
                    # 回显真实路径：下游 mediaSrc()/openPath() 都拿 row.file_path，
                    # 换成解析后的那一份，三处口径就归到同一个来源。原路径本来就
                    # 存在时 hit[0] 等于原值，界面与老内核行为完全一致。
                    item["file_path"] = hit[0]
            return chunk

        filters = {"task_run_id": task_run_id, "author_uid": author_uid,
                   "author_name": author_name, "media_types": kinds}
        echo = {
            "run_id": task_run_id or 0,
            "author_uid": author_uid or "",
            "author_name": author_name or "",
            "media_type": ",".join(kinds),
            "order": order if order in self.db.RECORD_SORT_FIELDS else "downloaded",
            "dir": direction if (direction or "").lower() in self.db.RECORD_SORT_DIRS else "desc",
        }

        if not page_size:
            rows = [_as_row(r) for r in
                    self.db.get_download_records(limit=limit, order=order,
                                                 direction=direction, **filters)]
            return {"rows": rows_of(rows),
                    "count": self.db.download_record_count(**filters), **echo}

        page = max(1, int(page or 1))
        page_size = max(1, min(int(page_size), 500))
        total = self.db.download_record_count(**filters)
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        rows = rows_of([_as_row(r) for r in self.db.get_download_records(
            limit=page_size, offset=(page - 1) * page_size,
            order=order, direction=direction, **filters)])
        return {
            "rows": rows, "count": total, "total": total,
            "page": page, "pages": pages, "page_size": page_size, **echo,
        }

    def record_filters_payload(self) -> Dict[str, Any]:
        """作品记录页「按主播筛选」下拉的选项，兼媒体库页头的类型总览。

        单独一条接口，不并进 records_payload：选项只在进页面和记录变动后才需要，
        跟着每次翻页重算等于白扫一遍 GROUP BY。

        `types` 是每种媒体类型的条数（媒体库页头那句「共 409 个 · 视频 336…」）。
        与下拉选项同理，它是**全库**计数、不跟着当前筛选走；界面负责把六种类型
        并成「视频 / 图片 / 音频 / 其他」四档再显示。

        `author_total` 是下拉**该有**多少项（T13）：`authors` 有上限
        （`RECORD_AUTHOR_LIMIT`），界面拿两者一比就知道有没有被截断，
        有差额就补一句「还有 N 位未列出」。老内核没这个键 → 界面按"没截断"处理。
        """
        authors, author_total = self.db.record_author_summary()
        return {"authors": authors,
                "author_total": author_total,
                "types": self.db.record_type_counts()}

    def runs_payload(self, limit: int = 50, page: int = 1,
                     page_size: int = 0) -> Dict[str, Any]:
        """任务历史：每次任务的状态与计数。分页约定同 records_payload。

        每行回显 `resumable`（断点续传）：记录页只读这一个布尔决定「继续」
        按钮渲不渲染，词表（哪些模式、哪些状态可续）只在内核这一处
        （`run_resumable`）。老内核没有这个键 → 界面拿不到 → 按钮不渲染。
        """
        if not page_size:
            rows = [_as_row(r) for r in self.db.get_task_runs(limit=limit)]
            for row in rows:
                row["resumable"] = run_resumable(row)
            return {"rows": rows, "count": self.db.task_run_count()}

        page = max(1, int(page or 1))
        page_size = max(1, min(int(page_size), 500))
        total = self.db.task_run_count()
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        rows = [_as_row(r) for r in self.db.get_task_runs(
            limit=page_size, offset=(page - 1) * page_size)]
        for row in rows:
            row["resumable"] = run_resumable(row)
        return {
            "rows": rows, "count": total, "total": total,
            "page": page, "pages": pages, "page_size": page_size,
        }

    # ---------- 线程调度 ----------

    def in_kernel_thread(self, func: Callable[[], Any], timeout: float = 60.0) -> Any:
        """把会碰到 Playwright 的操作排到唯一的 worker 线程上执行。

        HTTP 服务每个请求一个线程，而 Playwright 的同步 API 只认创建它的那个
        线程；直接在 handler 线程里碰 page 会抛
        "cannot switch to a different thread"。这里统一排队解决。
        """
        future = self.executor.submit(func)
        try:
            return future.result(timeout=timeout)
        except FutureTimeout:
            return {"ok": False, "error": f"内核正忙（{timeout:.0f} 秒内没轮到），"
                                          "可能有任务正在跑"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def health(self) -> Dict[str, Any]:
        return {
            "ok": self.ready,
            "version": self.version,
            "port": self.port,
            "uptime": round(time.time() - self.started_at, 1),
            "db": str(self.db.db_path) if self.db else "",
            "schema": self.db.get_meta("schema_version") if self.db else "",
            "cookies": self.db.cookie_count() if self.db else 0,
            # 抖音匿名访问也会发几十条 cookie，条数不能当登录态用 —— 界面要
            # 判断"是否已登录"一律看这个字段（ConfigDB.has_login）。
            "logged_in": bool(self.db.has_login()) if self.db else False,
            "account": self.account(),
            "attached": bool(getattr(self.runtime.browser, "is_attached", False))
                        if self.runtime else False,
        }

    # ---------- 账号信息：昵称与头像 ----------

    #: 读不到时隔多久再试一次。没有这道闸，抖音哪天不给页面就会变成
    #: 每 3 秒（界面的 health 轮询间隔）一次的出站请求。
    ACCOUNT_PROFILE_RETRY = 300.0
    ACCOUNT_PROFILE_TIMEOUT = 10

    def account(self) -> Dict[str, str]:
        """当前登录账号（昵称 + 头像直链）。界面侧栏的账号位用它。

        两个值都是从个人页顺手记下来的，没登录或读不到就是空串 —— 界面据此
        回退成昵称首字 / 「抖」字章，不该当错误。
        """
        if not self.db:
            return {"nickname": "", "avatar_url": ""}
        try:
            return {
                "nickname": self.db.get_meta("account_nickname") or "",
                "avatar_url": self.db.get_meta("account_avatar") or "",
            }
        except Exception:  # noqa: BLE001 - 读账号信息失败不该把 health 整个拖倒
            return {"nickname": "", "avatar_url": ""}

    def refresh_account_profile(self) -> Dict[str, Any]:
        """带库里那份 cookie 读一次个人页，把昵称与头像写进库。

        **同步**方法，会发一次出站 HTTP —— 别在 HTTP 处理线程里直接调它
        （界面轮 health 会跟着卡住），走 `maybe_refresh_account_profile` 那条
        后台线程。也不排 `in_kernel_thread`：那条队列只有**一个** worker，
        一次 10 秒的外网请求会把正在跑的下载任务整个堵住，而这里根本不碰
        Playwright，没必要跟它抢同一个线程。
        """
        db = self.db
        if not db:
            return {"ok": False, "error": "内核未就绪"}
        if not db.has_login():
            return {"ok": False, "reason": "未登录"}
        profile = fetch_self_profile(
            db.get_cookie_header(),
            timeout=self.ACCOUNT_PROFILE_TIMEOUT,
            on_log=self._log_sync,
        )
        if not profile:
            return {"ok": False, "reason": "个人页没读出账号信息"}
        db.set_meta("account_nickname", profile["nickname"])
        db.set_meta("account_avatar", profile.get("avatar_url", ""))
        self._account_known = bool(profile["nickname"] and profile.get("avatar_url"))
        # 界面在轮 health，但"扫完码头像自己浮出来"这件事不该等下一个轮询
        self.bus.publish("health", health=self.health())
        return {"ok": True, **profile}

    def maybe_refresh_account_profile(self, force: bool = False) -> None:
        """后台补一次账号信息，立刻返回（不等网络）。

        只由 `POST /api/account/refresh` 驱动，**不挂在 `health()` 上**：那条是
        界面每 3 秒轮一次的热点，把一次出站 HTTP 埋在里面，测试套件（作者那套会
        真的写进 sessionid）就会在没人要求的情况下去敲抖音一次 —— 慢、飘、而且
        是"没人让它联网它自己联了"。谁需要这张图，谁来要。
        读到过一次就不再发（`_account_known`），头像一年改不了几次。

        `force` 是给"图挂了"留的门：头像直链是带 `x-expires` 的签名地址（实测约
        47 小时有效），过期后库里那条 URL 就画不出来了。渲染端 `@error` 时会带着
        force 再来要一次，拿一张新的；退避与"同一个时刻只跑一个"两道闸门照旧生效。
        """
        if not self.db:
            return
        if self._account_known and not force:
            return
        if self._profile_thread and self._profile_thread.is_alive():
            return
        if time.time() - self._profile_at < self.ACCOUNT_PROFILE_RETRY:
            return
        self._profile_at = time.time()        # 先占坑再发请求：失败也按退避算

        def worker() -> None:
            try:
                outcome = self.refresh_account_profile()
                if not outcome.get("ok") and outcome.get("reason"):
                    self._log_sync(f"账号信息未同步（{outcome['reason']}）", "warn")
            except Exception as exc:  # noqa: BLE001 - 头像读不到不影响任何功能
                self._log_sync(f"账号信息未同步（{exc}）", "warn")

        self._profile_thread = threading.Thread(
            target=worker, name="account-profile", daemon=True)
        self._profile_thread.start()

    def _clear_account_meta(self) -> None:
        """把账号信息清干净（登出 / 清空 cookie）。留着会让界面张冠李戴。"""
        self._account_known = False
        if not self.db:
            return
        for key in ("account_nickname", "account_avatar"):
            try:
                self.db.set_meta(key, "")
            except Exception:  # noqa: BLE001
                pass

    # ---------- cookie：外壳是真实来源 ----------

    def _log_sync(self, message: str, level: str = "info") -> None:
        """同步相关的日志要**同时**进实时日志与当天日志文件。

        `api_context.log` 只往 SSE 推（界面日志面板看得到），不落盘；
        而排查"登录态到底同步了没有"时翻的是 video/Log 里的文件。
        少写这一遍，现场就只剩界面的滚动日志，关掉就没了。
        """
        self.api_context.log(message, level)
        if self.runtime:
            try:
                self.runtime.log.write(message, level.upper(), channel="cookie")
            except Exception:  # noqa: BLE001 - 写日志失败不能影响同步本身
                pass

    def import_cookies(self, cookies: Any, reason: str = "") -> Dict[str, Any]:
        """收下外壳（Electron）从内嵌浏览器 session 里读到的 cookie，写进配置库。

        **为什么必须由外壳来推**：Playwright `connect_over_cdp` 之后看到的只有
        默认上下文（主窗口那份），不是 `persist:douyin` 分区 —— 实测那里 0 条，
        而真正的分区里有 50 条（含 sessionid）。也就是说内核自己根本读不到
        登录态，只能由拥有 session 的外壳送过来（详见 adapters/browser.py
        refresh_cookies 的注释与 docs/notes/踩坑笔记.md N10）。

        登录态发生变化时推一条 `health` 事件：界面侧栏的账号卡、主页的登录引导
        条都靠它自动翻转，不用等用户去点什么。
        """
        if not self.db:
            return {"ok": False, "error": "内核未就绪"}
        rows = [c for c in (cookies or [])
                if isinstance(c, dict) and str(c.get("name", "")).strip()]
        before = (self.db.cookie_count(), self.db.has_login())
        count = self.db.save_cookies(rows)
        after = (self.db.cookie_count(), self.db.has_login())

        changed = before != after
        if changed:
            if after[1] and not before[1]:
                self._log_sync(f"已从内嵌浏览器同步登录态（{count} 条 cookie）", "success")
                # 刚登录：上一任的账号信息（若有）先清掉，再把"读不到"的退避计时
                # 归零 —— 下面那次 publish 会顺手把新账号的昵称与头像要回来。
                self._clear_account_meta()
                self._profile_at = 0.0
            elif before[1] and not after[1]:
                # 登出/凭据失效：上一任账号的昵称与头像也一并清掉，别让界面张冠李戴
                self._clear_account_meta()
                self._log_sync("内嵌浏览器的登录态已失效，需要重新登录", "warn")
            elif before[0] == 0 or after[0] == 0:
                self._log_sync(f"Cookie 已同步（{count} 条）", "info")
            self.bus.publish("health", health=self.health())
        return {"ok": True, "cookies": count, "logged_in": after[1],
                "changed": changed, "health": self.health()}

    def export_cookies(self) -> Dict[str, Any]:
        """把库里的 cookie 交给外壳，注入到内嵌浏览器的 session 里。

        只在浏览器那边确实没登录时才用（换机器、用户手填过 cookie 文本等），
        否则会用库里的旧数据盖掉浏览器里更鲜活的那份。
        """
        if not self.db:
            return {"ok": False, "error": "内核未就绪"}
        return {"ok": True, "cookies": self.db.get_cookies(),
                "logged_in": self.db.has_login()}

    def system_info(self) -> Dict[str, Any]:
        """运行时信息：路径、计数、版本。设置页与「关于」区用它，免得散落各处。"""
        db = self.runtime.db if self.runtime else None
        registry = getattr(self.service, "author_registry", None) if self.runtime else None
        save_path = Path(getattr(registry, "save_dir", "video") or "video")
        if not save_path.is_absolute():
            save_path = DATA_ROOT / save_path

        log_dir = ""
        if self.runtime:
            try:
                log_dir = str(Path(self.runtime.log.path).parent)
            except Exception:  # noqa: BLE001
                log_dir = ""
        return {
            "version": self.version,
            "port": self.port,
            "cdp_port": self.cdp_port,
            "db": str(db.db_path) if db else "",
            "schema": db.get_meta("schema_version") if db else "",
            "save_dir": str(save_path),
            "log_dir": log_dir,
            "records": db.download_record_count() if db else 0,
            "runs": db.task_run_count() if db else 0,
            # 用 COUNT(*) 而不是把整表拉进内存再 len()：这两张表会越用越长，
            # 而这段在每次 bootstrap（界面首屏）与 /api/system/info 上都会跑。
            "authors": db.author_count() if db else 0,
            "list": db.download_list_count() if db else 0,
            "cookies": db.cookie_count() if db else 0,
            "uptime": round(time.time() - self.started_at, 1),
        }

    def bootstrap(self) -> Dict[str, Any]:
        """UI 首屏一次拿全，省得加载时抖动。"""
        return {
            "health": self.health(),
            "system": self.system_info(),
            "settings": self.settings_payload(),
            "name_rule": self.name_rule_payload(),
            "list": self.list_payload(),
            "authors": self.authors_payload(),
            "task": self.runner.status(),
            "modes": [{"key": k, "label": v} for k, v in MODE_LABELS.items()],
        }

    # ---------- 任务 ----------

    def _expand_short_url(self, url: str) -> str:
        """提交前把短链展开成长链，让短链/长链共用一个去重键。

        抖音的分享短链（`v.douyin.com/xxx`）与展开后的 `/user/<sec_uid>`、
        `/video/<id>` 指向同一个目标；若各按各的串算键，同一个目标会被排两遍队、
        跑两次。展开要联网跳一次 302，失败/超时就原样返回 —— 旧行为本就是让后续
        任务自己在浏览器里跳，这条退路保留。非短链一律原样放行，不改变已有行为。
        """
        target = (url or "").strip()
        if not target:
            return target
        candidate = target
        if classify_url(candidate) == LinkKind.UNKNOWN:
            links = parse_share_text(candidate)
            if links:
                candidate = links[0].url
        if classify_url(candidate) != LinkKind.SHORT:
            return target
        try:
            expanded = resolve_short(candidate, timeout=8)
        except Exception:  # noqa: BLE001 - 展开失败不阻断任务提交
            return target
        if expanded and expanded != candidate:
            return canonical_url(expanded)
        return target

    def start_task(self, mode: str, url: str = "", label: str = "",
                   resume_of: Optional[int] = None) -> Dict[str, Any]:
        if not self.ready:
            return {"ok": False, "error": "内核尚未就绪"}
        mode = (mode or "").strip()
        if mode not in MODE_LABELS:
            return {"ok": False, "error": f"未知任务模式：{mode}"}
        service = self.service
        try:
            service.apply_settings()  # 让刚改过的线程数等设置立刻生效
        except Exception:  # noqa: BLE001
            pass

        # 短链先展开成长链再进闭包与去重键：同一个目标不管你粘的是短链还是长链，
        # 队列里只留长链那一份，不会重复排队跑两次。两个整批模式（authors / batch）
        # 没有"当前链接"这个概念 —— 地址从库里取 —— 跳过这一步。
        expandable = mode not in ("authors", "batch")
        target = self._expand_short_url(url) if expandable else url

        def runner() -> Any:
            # 续跑身份一次性注入：_begin_task_run 消费它（定型成 _resumed_from
            # 并写进新 task_run 行的 resumed_from），finally 再清除一道。
            # 与 _begin_task_run 里的消费合成两道保险，防"把上一场的续跑
            # 身份带给下一场"。非续跑时注入的是 None，行为与从前一致。
            service.resume_of = resume_of
            try:
                if mode == "home":
                    return service.download_home(target or None)
                if mode == "like":
                    return service.download_like(target or None)
                if mode == "my_like":
                    return service.download_my_like()
                if mode == "collection":
                    return service.download_collection(target or None)
                if mode == "favorite":
                    return service.download_favorite()
                if mode == "single":
                    return service.download_single(target or None)
                if mode == "authors":
                    # 主页批量没有"当前链接"的概念，整批自己从 author 表取地址
                    return service.download_authors()
                if mode == "author":
                    return service.register_author(target or None)
                if mode == "refresh":
                    # 没有地址就是整批：对着清单里的每一位各开一次主页；
                    # 带了地址就只查那一位（清单行内的「检查这一位」）。
                    return service.check_authors(target or None)
                return service.download_batch()
            finally:
                service.resume_of = None

        # 可排队的模式一律带上去重键：忙时重复粘同一个链接，内核回 duplicate，
        # 而不是"排第二遍、跑第二遍"（同一位主播采两遍要几十分钟）。
        dedupe_key = queue_key(target, mode, self.db) if mode in QUEUEABLE_MODES else ""
        return self.runner.submit(
            mode, (label or "").strip() or MODE_LABELS[mode], runner,
            queue=mode in QUEUEABLE_MODES,
            dedupe_key=dedupe_key,
        )

    def resume_task(self, run_id: Any) -> Dict[str, Any]:
        """继续一条被停止的任务（POST /api/tasks/resume，断点续传入口）。

        四道校验：`run_id` 是正整数 → 行存在 → `status == 'cancelled'` →
        `task_type ∈ RESUMABLE_MODES`。通过后走与 `start_task` **完全相同**
        的提交路径（`resume_of=run_id`），新 run 的 `resumed_from` 指向旧行
        （R5：续跑产生新行，历史可读）。可续的五种模式（home / like / collection /
        favorite / single）都在 `QUEUEABLE_MODES` 里，所以忙时也能排队。

        续跑的诚实定义 = 重新采集 + 作品级去重跳过 + 失败作品自动重试
        （R2）：采集成本重付、下载成本不重付，不做采集游标落库。
        """
        if not self.ready:
            return {"ok": False, "error": "内核尚未就绪"}
        target = self._resolve_run_id(run_id)
        if target is None:
            return {"ok": False, "error": "run_id 要是一个正整数"}
        db = self.db
        row = db.get_task_run(target) if db is not None else None
        if not row:
            return {"ok": False, "error": f"任务 #{target} 不存在，可能已被删除"}
        if str(row.get("status") or "") != "cancelled":
            return {"ok": False,
                    "error": f"任务 #{target} 的状态是「{row.get('status')}」，"
                             "只有已停止的任务可以继续"}
        mode = str(row.get("task_type") or "")
        if mode not in RESUMABLE_MODES:
            return {"ok": False,
                    "error": f"「{MODE_LABELS.get(mode, mode)}」是批量任务，"
                             "不能整条继续；重新点对应的批量按钮即可"}
        # target_url 就是参数（favorite / my_like 存的是 SELF_URL，映射回
        # mode 后行为等价，见 C10）；target_label 原样带回去当任务名。
        outcome = self.start_task(
            mode, str(row.get("target_url") or ""),
            str(row.get("target_label") or ""), resume_of=target,
        )
        if outcome.get("ok"):
            # 续跑必须在日志里留一句：否则翻日志只看到一串「已在下载记录中，跳过」，
            # 分不清这是用户重新点的采集还是「继续」（2026-10-17 真机核对时就卡在这）。
            # 行号是这条路唯一的凭证 —— 新行记在 task_run.resumed_from 里。
            self._log_sync(
                f"继续任务 #{target}（{row.get('target_label') or MODE_LABELS.get(mode, mode)}）："
                "已下载的作品跳过，失败的下次自动重试",
                "info",
            )
        return outcome

    @staticmethod
    def _resolve_run_id(raw: Any) -> Optional[int]:
        """把请求里的 run_id 收敛成正整数；不像的一律 None。

        浮点只认整数值（`1.0` → 1）：`int(1.5)` 会静默截成 1，而"继续哪条"
        必须是一个**准确**的 id —— 截断比拒绝更坏。布尔是 int 的子类，
        `True` 会变成 1，先挡掉。
        """
        if isinstance(raw, bool):
            return None
        if isinstance(raw, int):
            return raw if raw > 0 else None
        if isinstance(raw, float):
            return int(raw) if raw.is_integer() and raw > 0 else None
        if isinstance(raw, str):
            text = raw.strip()
            if text.isdigit():
                value = int(text)
                return value if value > 0 else None
        return None

    def _current_run_info(self) -> Dict[str, Any]:
        """当前（或最近一次）run 的落库身份：`{"id", "status"}`。

        TaskRunner 的 end 事件经 `run_status` 回调读它，把落库状态带给界面
        （断点续传的 `status` / `resume` 增量字段），而 TaskRunner 自己不碰
        数据库。读的是 `service.last_run`（`_begin/_end_task_run` 维护）；
        服务不在场（CLI / 测试桩）或这一场没有落库身份时是空字典 —— end
        事件因此一个字段都不加，老消费者行为不变。
        """
        service = self.service
        if service is None:
            return {}
        info = getattr(service, "last_run", None)
        return dict(info) if isinstance(info, dict) else {}

    def note(self, message: str, level: str = "info") -> Dict[str, Any]:
        """接收外壳（Electron）侧的消息，落到内核日志。

        外壳里发生的事——比如"拦截了外部协议跳转"——如果只打在它自己的 stdout，
        界面日志页里看不到，排查时就会以为程序没反应。统一转到这里两边都有记录。
        """
        text = (message or "").strip()[:500]
        if not text:
            return {"ok": False, "error": "消息为空"}
        level = level if level in ("debug", "info", "warn", "error") else "info"
        self.api_context.log(f"[外壳] {text}", level)
        if self.runtime:
            try:
                self.runtime.log.write(f"[外壳] {text}", level.upper(), channel="shell")
            except Exception:  # noqa: BLE001 - 写日志失败不能影响主流程
                pass
        return {"ok": True}

    def _open_roots(self) -> List[Path]:
        """允许「打开」的根目录 = 保存位置那套根，再加日志目录。

        默认就是数据根。但 save_dir / log_dir 这两个设置项可以被用户写成绝对路径
        （产物存 D 盘、日志放别处），那种情况下文件本来就落在数据根之外，
        不把它们算进来，自己的护栏反而会让「打开目录」按钮失效。
        数量不是三处：`_save_roots` 会按主播档案各带一个覆写目录，所以这里跟着
        清单一起长。正因为根是能被写入侧决定的，收口的地方在写入那一步
        （core.paths.save_dir_error），读取侧再叠一层媒体后缀白名单。
        """
        roots = self._save_roots()
        if self.runtime:
            try:
                settings = self.db.get_download_settings()
            except Exception:  # noqa: BLE001 - 读不到设置就只留数据根
                settings = {}
            value = str(settings.get("log_dir") or "").strip()
            if value:
                candidate = Path(value)
                roots.append(
                    candidate if candidate.is_absolute() else DATA_ROOT / candidate
                )
        return roots

    def open_path(self, target: str, select: bool = True) -> Dict[str, Any]:
        """在资源管理器里打开目录/文件（给 UI 的"打开目录"按钮用）。

        `select` 只对文件有意义：True 是"定位到所在文件夹并选中"（默认，
        适合"看看下到了哪"）；False 是直接用系统默认程序打开文件本身
        （内置播放器解不了 HEVC 时，让用户一键换本地播放器）。
        """
        try:
            path = Path(target)
            if not path.is_absolute():
                path = DATA_ROOT / path
            # 与 _media / _static / read_log 同一套护栏。这里是唯一会**启动外部
            # 程序**的接口（select=False 时用系统默认程序打开文件），没有护栏时，
            # 任何拿到 token 的请求都能 os.startfile("C:\\Windows\\System32\\calc.exe")。
            roots = self._open_roots()
            if not _within_any(path, roots):
                return {"ok": False, "error": "不允许打开数据根以外的路径"}
            if not select and not previewable(path):
                # select=False 是把文件交给系统默认程序，等于真的启动外部程序，
                # 所以它只认媒体后缀（与 /api/media 同一张表）。select=True 只是在
                # 资源管理器里定位，不执行程序，目录与非媒体文件照样能打开。
                return {"ok": False, "error": "只有作品文件（视频/图片/音频）能直接打开"}
            if path.is_dir():
                os.startfile(str(path))  # type: ignore[attr-defined]
                return {"ok": True, "path": str(path)}

            # 改名后旧目录已经被搬走：按档案当前目录名回退一次（见 PathResolver）。
            # 回退只换目录段、后缀不变，所以上面那道 previewable 仍然成立。
            final = path if path.is_file() else None
            if final is None:
                hit = self.resolve_path(target, guard="open", roots=roots,
                                        require_preview=not select)
                if hit is not None:
                    final = hit[1]
            if final is None:
                return {"ok": False, "error": f"路径不存在：{path}"}
            if not _within_any(final, roots):
                return {"ok": False, "error": "不允许打开数据根以外的路径"}
            if not select and not previewable(final):
                return {"ok": False, "error": "只有作品文件（视频/图片/音频）能直接打开"}
            if select:
                subprocess.Popen(["explorer", "/select,", str(final)])
            else:
                os.startfile(str(final))  # type: ignore[attr-defined]
            return {"ok": True, "path": str(final)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def log_files(self) -> Dict[str, Any]:
        if not self.runtime:
            return {"rows": []}
        log_dir = Path(self.runtime.log.path).parent
        rows = []
        for path in sorted(log_dir.glob("*.log"), reverse=True)[:60]:
            stat = path.stat()
            rows.append({
                "name": path.name,
                "size": stat.st_size,
                "mtime": time.strftime("%Y-%m-%d %H:%M:%S",
                                       time.localtime(stat.st_mtime)),
            })
        return {"rows": rows, "dir": str(log_dir), "current": self.runtime.log.path.name}

    def read_log(self, name: str, tail: int = 300) -> Dict[str, Any]:
        if not self.runtime:
            return {"ok": False, "error": "内核未就绪"}
        log_dir = Path(self.runtime.log.path).parent
        path = (log_dir / name).resolve()
        if not _within(path, log_dir):
            return {"ok": False, "error": "不允许读取该路径"}
        if not path.exists():
            return {"ok": False, "error": f"日志文件不存在：{name}"}
        text = path.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        return {"ok": True, "name": name, "lines": lines[-tail:], "total": len(lines)}

    def clear_cookies(self) -> Dict[str, Any]:
        """清空配置库里的 cookie。

        浏览器里那份不在内核手里：接管模式下 cookie 住在 Electron 的
        `persist:douyin` 分区里，界面点「清空 Cookie」时由外壳的
        `browser:clear-cookies` 一并清掉（清完会触发 changed 事件，
        再走 /api/cookies/import 把库也清成 0，两边自动对齐）。

        这里只保留对"内核自己拉的浏览器"的处理（那种情形内核确实握着上下文），
        并且清库照旧做两次：第一次立刻清让界面有反馈，等浏览器那份清完再补一次，
        免得队列里排在前面的同步把旧 cookie 又写回来（实测过"清空后冒出 33 条"）。
        """
        if not self.db:
            return {"ok": False, "error": "内核未就绪"}
        before = int(self.db.cookie_count())
        self.db.clear_cookies()
        # 账号卡别留着上一任的昵称与头像；重新登录时会再要一次
        self._clear_account_meta()
        self._profile_at = 0.0

        live = 0
        browser = self.runtime.browser if self.runtime else None
        attached = bool(getattr(browser, "is_attached", False))
        if (not attached and browser is not None
                and getattr(browser, "context", None) is not None):
            result = self.in_kernel_thread(browser.clear_cookies, timeout=5)
            # 任务正在跑时 worker 线程被占着，清空会排队；返回 -1 让界面别说"已清 0 条"
            live = result if isinstance(result, int) else -1
            # 补一次：队列里排在前面那条同步可能已经把 cookie 写回来了
            self.db.clear_cookies()

        detail = f"配置库 {before} 条"
        if live > 0:
            detail += f"，浏览器 {live} 条"
        elif live < 0:
            detail += "，浏览器里那份等当前任务结束后清掉"
        elif attached:
            detail += "，内嵌浏览器那份由外壳清"
        self.api_context.log(f"已清空 Cookie（{detail}），下次需要重新登录", "warn")
        self.bus.publish("health", health=self.health())
        return {"ok": True, "cookies": 0, "cleared": before, "live": live,
                "health": self.health()}

    def sync_cookies(self) -> Dict[str, Any]:
        """回报最新登录态。

        接管模式下内核**读不到**内嵌浏览器的 cookie（Playwright 连上 CDP 后只看到
        默认上下文，实测 0 条），登录态是外壳通过 /api/cookies/import 推过来的，
        所以这里直接回报库里的现状即可 —— 而且绝不能反过来拿空列表覆盖库，
        那会把好不容易同步进来的登录态抹掉（save_cookies 是替换语义）。

        内核自己拉浏览器的模式（CLI / 老界面）才走 Playwright 回写。
        """
        if not self.db:
            return {"ok": False, "error": "内核未就绪"}
        browser = self.runtime.browser if self.runtime else None
        attached = bool(getattr(browser, "is_attached", False))
        if not attached and browser is not None and getattr(browser, "context", None) is not None:
            def action() -> Dict[str, Any]:
                # 两件事都碰 Playwright，必须一起排到内核线程，省一次往返
                count = browser.refresh_cookies(quiet=True)
                profile = browser.read_self_profile() or {}
                if profile.get("nickname"):
                    self.db.set_meta("account_nickname", profile["nickname"])
                    # 头像可能是空串（这一页没给），空着别把已经存好的那张擦掉
                    if profile.get("avatar_url"):
                        self.db.set_meta("account_avatar", profile["avatar_url"])
                return {"cookies": count}

            result = self.in_kernel_thread(action, timeout=8)
            if "cookies" in result:
                return {"ok": True, "cookies": result["cookies"],
                        "logged_in": self.db.has_login(), "source": "browser",
                        "health": self.health()}
            # 内核正忙（任务占着 worker 线程）不是错误，下次轮询再来
            return {"ok": True, "cookies": self.db.cookie_count(), "busy": True,
                    "logged_in": self.db.has_login(), "source": "browser",
                    "health": self.health()}

        return {"ok": True, "cookies": self.db.cookie_count(),
                "logged_in": self.db.has_login(),
                "source": "shell" if attached else "none",
                "health": self.health()}




def _resolve_fast(path: Path) -> Optional[Path]:
    """解析真实路径（跟随符号链接），尽量只做一次系统调用。

    为什么不用 `Path.resolve()`：Windows 上它为了把 `\\\\?\\` 前缀还原成普通
    路径，会对同一个文件调用**两次** `nt._getfinalpathname`（每次约 0.27ms）。
    媒体库一页 60 行、每行都要过根目录护栏，单这一项就占掉整条请求的大头。
    直接取一次 final path（返回 `\\\\?\\` 形式，去前缀与 resolve 结果一致），
    拿不到（非 Windows、文件不存在、权限异常）再退回标准 resolve。
    解析失败返回 None，调用方按越界处理。
    """
    if os.name == "nt":
        try:
            import nt
            raw = nt._getfinalpathname(str(path))
        except (ImportError, AttributeError, OSError, ValueError):
            pass
        else:
            if raw.startswith("\\\\?\\UNC\\"):
                raw = "\\\\" + raw[8:]
            elif raw.startswith("\\\\?\\"):
                raw = raw[4:]
            return Path(raw)
    try:
        return Path(path).resolve()
    except OSError:
        return None


@lru_cache(maxsize=256)
def _resolved_root(text: str) -> Optional[Path]:
    """根目录的解析结果缓存。

    根目录每次请求都要用；Windows 上解析一次约 0.3~0.5ms，而媒体库一页 60 行
    每行都要比对根 —— 不缓存的话同一批根会被反复解析上百次。根的集合只在改
    设置/改主播目录时变化（写入侧会调 `invalidate_save_roots()` 清掉这份缓存），
    缓存它不会让"刚改完目录"读到旧根。解析失败返回 None，调用方按越界处理。
    """
    return _resolve_fast(Path(text))


def _within(path: Path, root: Path) -> bool:
    """path 是否落在 root 之内（含 root 自身）。

    必须用**路径语义**判断包含关系，字符串前缀会让 `C:\\...\\Log_evil` 通过
    `C:\\...\\Log` 的检查——它是兄弟目录，不是子目录。三处读接口
    （静态资源、媒体文件、日志内容）共用这一个判断，别再各写一份。
    解析失败（权限/路径过长等）一律按越界处理。
    """
    resolved = _resolve_fast(Path(path))
    base = _resolved_root(str(root))
    return resolved is not None and base is not None and resolved.is_relative_to(base)


def _within_any(path: Path, roots: List[Path]) -> bool:
    """`any(_within(path, root) for root in roots)`，但待判路径只 resolve 一次。

    媒体记录一页 60 行、每行都要过根目录白名单；逐个根调用 `_within` 会把同一
    条路径反复 resolve（根越多越贵）。根走 `_resolved_root` 缓存，路径只解析一次。
    """
    resolved = _resolve_fast(Path(path))
    if resolved is None:
        return False
    for root in roots:
        base = _resolved_root(str(root))
        if base is not None and resolved.is_relative_to(base):
            return True
    return False
