# -*- coding: utf-8 -*-
"""
本地 API 服务：Electron 通过这个进程调用 Python 内核。

为什么是 HTTP + SSE，而不是 WebSocket：
- 控制面（启动任务、改配置、改清单）本来就是请求-响应模型，HTTP 足够；
- 数据流（日志、进度）只需要**单向推送**，SSE 是浏览器原生支持的（EventSource），
  不用引入 websockets 依赖，断线还能自动重连。

进程只监听 127.0.0.1，并带一个由 Electron 生成、经命令行传入的 token，
避免同一台机器上的其它程序误调用。

    python app/server.py --port 0 --token <随机串> --cdp-port 9222 --static ui/dist
    就绪后向 stdout 打印一行 READY http://127.0.0.1:<port>，供宿主进程解析。
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 仅为引导 app.* 可导入

from core.paths import DATA_ROOT  # noqa: E402
from core.version import APP_VERSION  # noqa: E402

from app.api_context import (  # noqa: E402
    ApiContext,
    ApiObserver,
    AskChannel,
    EventBroadcaster,
    TaskRunner,
)
from app.container import Runtime, build_runtime  # noqa: E402
from adapters.browser import BROWSER_VIEW_MARKER  # noqa: E402
from core.naming import PLACEHOLDERS, SAMPLE_VARIABLES, TEMPLATE_SPECS  # noqa: E402
from core.naming import check_template, preview_template  # noqa: E402
from core.services.author_service import effective_dir, records_as_rows  # noqa: E402
from core.storage import (  # noqa: E402
    DEFAULT_DOWNLOAD_SETTINGS,
    LIST_TYPES,
    SETTING_GROUPS,
    SETTING_LABELS,
    SETTING_SPECS,
)

# 浏览器视图的占位页：Electron 的内嵌视图先加载它，
# Python 据此在众多 CDP target 里认出哪一个才是"浏览器"（UI 窗口也在列表里）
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

# 任务模式 -> 中文名
MODE_LABELS: Dict[str, str] = {
    "home": "主页作品",
    "like": "喜欢作品",
    "my_like": "我的喜欢",
    "favorite": "我的收藏",
    "collection": "作品合集",
    "single": "单条作品",
    "batch": "清单批量",
    # 两个"批量"是两张表：batch 读 download_list（命令行手加的待办地址），
    # authors 读 author（界面「主页清单」里已建档的主播）。
    "authors": "主页批量",
    # author 不下载任何东西：开一次页面认出身份就收工，作品留到以后采
    "author": "加入主页清单",
}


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
        if key in ("save_dir", "log_dir") and not text:
            return f"{label}不能为空"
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
        self.runner = TaskRunner(self.bus, executor=self.executor)
        self.runtime: Optional[Runtime] = None
        self._lock = threading.Lock()
        # 退出信号：/api/system/shutdown 与 Ctrl+C 都汇到这里，主线程据此走收尾。
        # 早先那条接口是起个线程 os._exit(0)，把 main() 的 finally 整个跳过 ——
        # runtime.close() 里的 WAL checkpoint、断开浏览器、日志落盘全没了。
        self.stop_event = threading.Event()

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

    def records_payload(self, limit: int = 200,
                        task_run_id: Optional[int] = None,
                        page: int = 1, page_size: int = 0,
                        order: str = "downloaded") -> Dict[str, Any]:
        """下载记录：哪个作品、下到了哪、多大。

        分页在 SQL 里做（`download_record` 是全局去重表，只会越来越长）；
        `page_size` 为 0 时退回原来的「取最近 limit 条」旧行为，老调用点不受影响。
        `order` 是排序档位（见 `ConfigDB.RECORD_SORTS`）：作品记录页按发布时间倒序，
        主页「最近下载」按下载时间倒序，脏值一律回落到下载时间。
        """
        if not page_size:
            rows = [_as_row(r) for r in
                    self.db.get_download_records(limit=limit, task_run_id=task_run_id,
                                                 order=order)]
            return {"rows": rows, "count": self.db.download_record_count(task_run_id)}

        page = max(1, int(page or 1))
        page_size = max(1, min(int(page_size), 500))
        total = self.db.download_record_count(task_run_id)
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        rows = [_as_row(r) for r in self.db.get_download_records(
            limit=page_size, task_run_id=task_run_id, offset=(page - 1) * page_size,
            order=order)]
        return {
            "rows": rows, "count": total, "total": total,
            "page": page, "pages": pages, "page_size": page_size,
            "run_id": task_run_id or 0,
        }

    def runs_payload(self, limit: int = 50, page: int = 1,
                     page_size: int = 0) -> Dict[str, Any]:
        """任务历史：每次任务的状态与计数。分页约定同 records_payload。"""
        if not page_size:
            rows = [_as_row(r) for r in self.db.get_task_runs(limit=limit)]
            return {"rows": rows, "count": self.db.task_run_count()}

        page = max(1, int(page or 1))
        page_size = max(1, min(int(page_size), 500))
        total = self.db.task_run_count()
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        rows = [_as_row(r) for r in self.db.get_task_runs(
            limit=page_size, offset=(page - 1) * page_size)]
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

    def account(self) -> Dict[str, str]:
        """当前登录账号（目前只有昵称）。界面侧栏的账号卡用它。

        昵称是登录时从个人页顺手记下来的 —— 没登录或读不到就是空串，
        界面据此显示"未登录"，不该当错误。
        """
        if not self.db:
            return {"nickname": ""}
        return {"nickname": self.db.get_meta("account_nickname") or ""}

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
            elif before[1] and not after[1]:
                # 登出/凭据失效：上一任账号的昵称也一并清掉，别让界面张冠李戴
                try:
                    self.db.set_meta("account_nickname", "")
                except Exception:  # noqa: BLE001
                    pass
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

    def start_task(self, mode: str, url: str = "") -> Dict[str, Any]:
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

        def runner() -> Any:
            if mode == "home":
                return service.download_home(url or None)
            if mode == "like":
                return service.download_like(url or None)
            if mode == "my_like":
                return service.download_my_like()
            if mode == "collection":
                return service.download_collection(url or None)
            if mode == "favorite":
                return service.download_favorite()
            if mode == "single":
                return service.download_single(url or None)
            if mode == "authors":
                # 主页批量没有"当前链接"的概念，整批自己从 author 表取地址
                return service.download_authors()
            if mode == "author":
                return service.register_author(url or None)
            return service.download_batch()

        return self.runner.submit(mode, MODE_LABELS[mode], runner)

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
        """允许「打开」的根目录。

        默认就是数据根。但 save_dir / log_dir 这两个设置项可以被用户写成绝对路径
        （产物存 D 盘、日志放别处），那种情况下文件本来就落在数据根之外，
        不把它们算进来，自己的护栏反而会让「打开目录」按钮失效。
        最多三处，且都来自本机配置，不构成新的越界面。
        """
        roots: List[Path] = [DATA_ROOT]
        if self.runtime:
            try:
                settings = self.db.get_download_settings()
            except Exception:  # noqa: BLE001 - 读不到设置就只留数据根
                settings = {}
            for key in ("save_dir", "log_dir"):
                value = str(settings.get(key) or "").strip()
                if not value:
                    continue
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
            if not any(_within(path, root) for root in self._open_roots()):
                return {"ok": False, "error": "不允许打开数据根以外的路径"}
            if path.is_dir():
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif path.is_file():
                if select:
                    subprocess.Popen(["explorer", "/select,", str(path)])
                else:
                    os.startfile(str(path))  # type: ignore[attr-defined]
            else:
                return {"ok": False, "error": f"路径不存在：{path}"}
            return {"ok": True, "path": str(path)}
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
        # 账号卡别留着上一任的昵称
        try:
            self.db.set_meta("account_nickname", "")
        except Exception:  # noqa: BLE001
            pass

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


# ---------------- HTTP 层 ----------------


def _within(path: Path, root: Path) -> bool:
    """path 是否落在 root 之内（含 root 自身）。

    必须用**路径语义**判断包含关系，字符串前缀会让 `C:\\...\\Log_evil` 通过
    `C:\\...\\Log` 的检查——它是兄弟目录，不是子目录。三处读接口
    （静态资源、媒体文件、日志内容）共用这一个判断，别再各写一份。
    解析失败（权限/路径过长等）一律按越界处理。
    """
    try:
        return Path(path).resolve().is_relative_to(Path(root).resolve())
    except OSError:
        return False


class ApiHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "DouyinKernel/1.0"

    # ---- 基础工具 ----

    def log_message(self, fmt: str, *args: Any) -> None:
        """静音默认访问日志：它们混在 stdout 里会干扰宿主的 READY 解析。"""

    @property
    def app(self) -> ApiApp:
        return self.server.app  # type: ignore[attr-defined]

    def _auth_ok(self) -> bool:
        token = self.app.token
        if not token:
            return True
        provided = self.headers.get("X-Auth-Token", "")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        return provided == token or query.get("token", [""])[0] == token

    def _send(self, status: int, body: bytes, ctype: str,
              extra: Optional[Dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError):
                pass

    def _json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8",
                   {"Access-Control-Allow-Origin": "*"})

    def _fail(self, message: str, status: int = 400) -> None:
        self._json({"ok": False, "error": message}, status)

    def _body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            self.app.bus.publish("log", message=f"请求体解析失败：{exc}", level="error")
            return {}

    @staticmethod
    def _tail_int(path: str) -> int:
        """取路径最后一段当 id。非数字返回 0，别让 int() 直接把请求打成 500。"""
        try:
            return int(path.rsplit("/", 1)[-1])
        except (TypeError, ValueError):
            return 0

    def _query_int(self, key: str, default: int, minimum: int = 1) -> int:
        """读一个整数查询参数。界面里改「看多少条」不该因为传了个脏值就 500。

        minimum 默认 1（页码、条数都没有 0）；像 run_id 这种「0 = 不过滤」的
        参数必须显式传 minimum=0，否则 0 会被钳成 1，界面就被悄悄按上了筛选。
        """
        raw = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query
        ).get(key, [""])[0]
        try:
            return max(minimum, int(raw))
        except (TypeError, ValueError):
            return default

    def _query_text(self, key: str, default: str = "") -> str:
        raw = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query
        ).get(key, [""])[0]
        return raw.strip() or default

    def _static(self, rel: str) -> None:
        """托管 ui/dist。找不到时回落到 index.html（Vue 的 history 路由需要）。"""
        root = self.app.static_dir
        if root is None:
            self._fail("未提供静态目录", 404)
            return
        safe = rel.split("?")[0].lstrip("/")
        if not safe:
            safe = "index.html"
        target = (root / safe).resolve()
        if not _within(target, root):
            self._fail("非法路径", 403)
            return
        if target.is_dir() or not target.exists():
            target = root / "index.html"
        if not target.exists():
            self._fail("未找到前端资源，请先构建 ui/dist", 404)
            return
        ctype = {
            ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
            ".woff2": "font/woff2", ".map": "application/json",
        }.get(target.suffix.lower(), "application/octet-stream")
        self._send(200, target.read_bytes(), ctype)

    def _media(self) -> None:
        """把磁盘上的作品文件回给界面，供 <img>/<video> 直接加载。

        为什么要绕内核而不是 file://：界面是 http 页面（webSecurity 开着），
        Chromium 一律拒绝它加载 file:// 资源，只在控制台留一句
        "Not allowed to load local resource"，界面上就是一片空白。
        记录里的 file_path 是**相对数据根**存的，这里按同一个基准还原。

        支持 Range：<video> 拖进度条要靠它，没有 Range 就只能从头播到尾。
        """
        raw = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query
        ).get("path", [""])[0]
        rel = urllib.parse.unquote(raw).strip()
        if not rel:
            return self._fail("缺少 path 参数", 400)

        target = Path(rel)
        if not target.is_absolute():
            target = DATA_ROOT / rel
        target = target.resolve()
        # 与 _static 同一套护栏：只允许读数据根以内的文件
        if not _within(target, DATA_ROOT):
            return self._fail("非法路径", 403)
        if not target.is_file():
            return self._fail("文件已不在磁盘上（可能被移动或删除）", 404)

        ctype = MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream")
        size = target.stat().st_size
        start, end, status = 0, max(0, size - 1), 200
        extra: Dict[str, str] = {"Accept-Ranges": "bytes"}

        spec = self.headers.get("Range", "")
        if size and spec.startswith("bytes="):
            first, _, last = spec[len("bytes="):].split(",")[0].strip().partition("-")
            try:
                if first:
                    start = int(first)
                    end = int(last) if last else size - 1
                else:  # bytes=-N：只要最后 N 个字节
                    start = max(0, size - int(last))
            except ValueError:
                start, end = 0, size - 1
            end = min(end, size - 1)
            if start >= size or start > end:
                self._send(416, b"", ctype,
                           {"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"})
                return
            status = 206
            extra["Content-Range"] = f"bytes {start}-{end}/{size}"

        length = end - start + 1 if size else 0
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        for key, value in extra.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command == "HEAD" or not length:
            return
        # 分块写：视频动辄上百 MB，一次性 read_bytes 会把内存顶起来
        try:
            with open(target, "rb") as handle:
                handle.seek(start)
                remain = length
                while remain > 0:
                    chunk = handle.read(min(256 * 1024, remain))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remain -= len(chunk)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    # ---- 路由 ----

    def do_HEAD(self) -> None:  # noqa: N802
        self._send(200, b"", "text/plain")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(204, b"", "text/plain", {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Content-Type, X-Auth-Token",
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
        })

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        try:
            # 静态资源与浏览器视图占位页**不做 token 校验**：
            # 它们只是前端代码和一张占位 HTML，不含任何用户数据；
            # 而浏览器加载它们时带不上自定义 header，先校验只会把整个界面挡成 401。
            if path == VIEW_PAGE_PATH:
                return self._send(200, VIEW_PAGE_HTML.encode("utf-8"),
                                  "text/html; charset=utf-8")
            if not path.startswith("/api/"):
                return self._static(path)

            if not self._auth_ok():
                return self._fail("token 无效", 401)

            if path == "/api/events":
                return self._stream_events()

            # 预览媒体走查询串带 token：<img>/<video> 的 src 带不了自定义 header
            if path == "/api/media":
                return self._media()

            routes: Dict[str, Callable[[], Dict[str, Any]]] = {
                "/api/health": self.app.health,
                "/api/bootstrap": self.app.bootstrap,
                "/api/settings": self.app.settings_payload,
                "/api/name-rule": self.app.name_rule_payload,
                "/api/list": self.app.list_payload,
                "/api/tasks/current": self.app.runner.status,
                "/api/logs": self.app.log_files,
                "/api/system/info": self.app.system_info,
                "/api/system/logs": self.app.log_files,
                # 外壳要从库里取 cookie 注入内嵌浏览器（浏览器那边没登录时才用）
                "/api/cookies/export": self.app.export_cookies,
            }
            if path in routes:
                return self._json(routes[path]())

            # 这两张表会随时间无限增长，界面上要能调「看最近多少条」
            if path == "/api/records":
                return self._json(self.app.records_payload(
                    self._query_int("limit", 200),
                    self._query_int("run_id", 0, minimum=0) or None,
                    page=self._query_int("page", 1),
                    page_size=self._query_int("page_size", 0),
                    order=self._query_text("order", "downloaded"),
                ))
            if path == "/api/runs":
                return self._json(self.app.runs_payload(
                    self._query_int("limit", 50),
                    page=self._query_int("page", 1),
                    page_size=self._query_int("page_size", 0),
                ))
            # 主页清单要分页、筛选、搜索，参数多，单独走一条分支
            if path == "/api/authors":
                return self._json(self.app.authors_payload(
                    page=self._query_int("page", 1),
                    page_size=self._query_int("page_size", 20),
                    status=self._query_text("status", "all"),
                    keyword=self._query_text("q", ""),
                    sort=self._query_text("sort", "default"),
                ))

            if path.startswith("/api/logs/"):
                name = urllib.parse.unquote(path[len("/api/logs/"):])
                return self._json(self.app.read_log(name))
            if path.startswith("/api/authors/"):
                return self._json(self._author_detail(path.rsplit("/", 1)[-1]))
            return self._fail(f"未知接口：{path}", 404)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._fail(str(exc), 500)

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if not self._auth_ok():
            return self._fail("token 无效", 401)
        payload = self._body()
        try:
            result = self._dispatch_post(path, payload)
            self._json(result if result is not None else {"ok": True})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._fail(str(exc), 500)

    def do_DELETE(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if not self._auth_ok():
            return self._fail("token 无效", 401)
        try:
            if path.startswith("/api/list/"):
                self.app.db.remove_download_item(int(path.rsplit("/", 1)[-1]))
                return self._json(self.app.list_payload())
            if path.startswith("/api/authors/"):
                self.app.db.remove_author(int(path.rsplit("/", 1)[-1]))
                return self._json(self.app.authors_payload())

            # 下载记录：只删记录，磁盘文件不动 —— 这是既定约定，接口层不提供删文件
            if path.startswith("/api/records/"):
                record_id = self._tail_int(path)
                if not record_id:
                    return self._fail("记录 id 不合法", 400)
                return self._json(
                    {"ok": self.app.db.delete_download_record(record_id)}
                )

            # 任务历史：DELETE /api/runs 是清空全部，/api/runs/<id> 是删一条
            if path == "/api/runs":
                removed = self.app.db.clear_task_runs()
                self.app.api_context.log(f"已清空任务历史（{removed} 条）", "warn")
                return self._json({"ok": True, "removed": removed})
            if path.startswith("/api/runs/"):
                run_id = self._tail_int(path)
                if not run_id:
                    return self._fail("任务 id 不合法", 400)
                return self._json({"ok": self.app.db.delete_task_run(run_id)})

            if path == "/api/cookies":
                return self._json(self.app.clear_cookies())
            return self._fail(f"未知接口：{path}", 404)
        except Exception as exc:  # noqa: BLE001
            self._fail(str(exc), 500)

    def _dispatch_post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        app, db = self.app, self.app.db
        if not app.ready:
            return {"ok": False, "error": "内核尚未就绪"}

        if path == "/api/settings/batch":
            # 整组一次提交：任何一项非法就全批拒绝，避免出现"存了一半"的状态
            items = payload.get("items")
            if not isinstance(items, dict) or not items:
                return {"ok": False, "error": "items 要是一个非空的 {键: 值} 字典"}
            problems = [msg for key, value in items.items()
                        if (msg := setting_error(key, value))]
            if problems:
                return {"ok": False, "error": "；".join(problems)}
            try:
                db.save_download_settings(**items)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            app.service.apply_settings()
            return {"ok": True, "saved": len(items),
                    "settings": app.settings_payload()}

        if path == "/api/settings":
            key, value = payload.get("key", ""), payload.get("value")
            problem = setting_error(key, value)
            if problem:
                return {"ok": False, "error": problem}
            saved = db.set_setting(key, value)
            app.service.apply_settings()
            return {"ok": True, "key": key, "value": saved,
                    "settings": app.settings_payload()}

        if path == "/api/name-rule":
            key, value = payload.get("key", ""), str(payload.get("value", ""))
            error, warning = check_template(key, value)
            if error:
                return {"ok": False, "error": error}
            try:
                saved = db.save_name_rule(**{key: value})
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            app.service.apply_settings()
            return {"ok": True, "key": key, "value": saved.get(key),
                    "warning": warning, "name_rule": app.name_rule_payload()}

        if path == "/api/list":
            return self._list_create(payload)
        if path == "/api/list/clear-error":
            db.clear_download_error(payload.get("url", ""))
            return app.list_payload()
        if path == "/api/list/move":
            item_id, step = int(payload.get("id", 0)), int(payload.get("step", 0))
            db.reorder_download_item(item_id, step)
            return app.list_payload()
        if path.startswith("/api/list/"):
            item_id = int(path.rsplit("/", 1)[-1])
            if "enabled" in payload:
                db.set_download_enabled(item_id, bool(payload["enabled"]))
            if "remark" in payload:
                db.set_download_remark(item_id, str(payload["remark"]))
            if "author_id" in payload:
                db.link_list_author(item_id, payload["author_id"] or None)
            return {"ok": True, **app.list_payload()}

        if path.startswith("/api/authors/") and path.endswith("/sync"):
            return self._author_sync(int(path.split("/")[-2]))
        if path.startswith("/api/authors/"):
            return self._author_update(int(path.rsplit("/", 1)[-1]), payload)

        if path == "/api/tasks":
            return app.start_task(payload.get("mode", ""), payload.get("url", ""))
        if path == "/api/resolve":
            return self._resolve_url(str(payload.get("url", "")))
        if path == "/api/tasks/cancel":
            app.runner.cancel()
            app.api_context.log("正在停止，等待当前步骤退出…", "warn")
            return app.runner.status()
        if path == "/api/tasks/answer":
            key, text = payload.get("key", ""), payload.get("text", "")
            return {"ok": app.ask_channel.answer(key, text)}

        if path == "/api/browser/attach":
            return self._attach_browser(int(payload.get("port", 0) or 0))
        if path == "/api/browser/open":
            return self._browser_open(str(payload.get("url", "")))
        if path == "/api/browser/init":
            return self._browser_init()

        if path == "/api/cookies/sync":
            return app.sync_cookies()

        # 外壳（Electron）把内嵌浏览器 session 里的 cookie 推过来 —— 登录态的入口
        if path == "/api/cookies/import":
            return app.import_cookies(payload.get("cookies"),
                                      str(payload.get("reason", "")))

        if path == "/api/cookies":
            text = str(payload.get("text", ""))
            cookies = db.parse_cookie_text(text)
            count = db.save_cookies(cookies) if cookies else 0
            return {"ok": True, "count": count, "saved": len(cookies)}

        if path == "/api/records/clear":
            removed = db.clear_download_records()
            app.api_context.log(
                f"已清空下载记录（{removed} 条），下次任务会重新下载", "warn"
            )
            return {"ok": True, "removed": removed, **app.records_payload()}

        if path == "/api/system/open-dir":
            return app.open_path(str(payload.get("path", "")),
                                 select=bool(payload.get("select", True)))
        if path == "/api/system/backup":
            return self._backup_db()
        if path == "/api/system/logs":
            return app.log_files()
        if path == "/api/system/note":
            return app.note(str(payload.get("message", "")), str(payload.get("level", "info")))
        if path == "/api/system/shutdown":
            # Electron 退出时调用：给内核一个收尾的机会（落日志、断开浏览器、
            # checkpoint WAL）。延迟一下是为了让这个响应先发出去。
            app.api_context.log("收到退出指令，正在收尾…", "info")
            threading.Thread(target=self._delayed_shutdown, daemon=True).start()
            return {"ok": True, "shutting_down": True}
        return {"ok": False, "error": f"未知接口：{path}"}

    def _delayed_shutdown(self, delay: float = 0.8) -> None:
        """稍等片刻再叫醒主线程去收尾。

        只设事件、不 os._exit：真正的清理在 main() 的 finally 里（app.shutdown()
        → runtime.close()），必须让它跑完。
        """
        time.sleep(delay)
        self.app.stop_event.set()

    # ---- 具体动作 ----

    def _list_create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        db = self.app.db
        raw_items = payload.get("items")
        if isinstance(raw_items, list):
            from core.url_parser import parse_share_text

            added, skipped = 0, []
            list_type = payload.get("list_type", "home")
            for raw in raw_items:
                text = str(raw).strip()
                if not text:
                    continue
                # 清单里允许直接粘贴整段分享文案，交给与服务层同一套的识别逻辑。
                # 注意 parse_share_text 返回的是 ParsedLink 列表，不是单个字符串。
                links = parse_share_text(text)
                # 一行文案只认第一条链接，多余的忽略（避免整段文字被塞进 url 列）
                url = links[0].url if links else text
                if db.add_download_item(
                    list_type, url, str(payload.get("remark", ""))
                ):
                    added += 1
                else:
                    skipped.append(url[:40])
            return {"ok": True, "added": added, "skipped": skipped,
                    **self.app.list_payload()}
        if db.add_download_item(payload.get("list_type", "home"),
                                str(payload.get("url", "")),
                                str(payload.get("remark", ""))):
            return {"ok": True, **self.app.list_payload()}
        return {"ok": False, "error": "链接已存在或格式不正确",
                **self.app.list_payload()}

    def _author_detail(self, raw_id: str) -> Dict[str, Any]:
        author_id = int(raw_id)
        record = _as_row(self.app.db.get_author(author_id))
        return {"record": record,
                "history": [_as_row(r) for r in
                            self.app.db.get_author_nickname_history(author_id)]}

    def _author_sync(self, author_id: int) -> Dict[str, Any]:
        record = _as_row(self.app.db.get_author(author_id))
        if not record:
            return {"ok": False, "error": "档案不存在"}
        registry = self.app.service.author_registry
        moved = registry.rename_author_dirs(
            record.get("folder_name") or record.get("nickname", ""),
            record.get("nickname", ""),
        )
        self.app.api_context.log(
            f"同步目录：{record.get('nickname')}（{'有变动' if moved else '无变化'}）",
            "info" if moved else "warn",
        )
        return {"ok": True, "moved": moved, **self.app.authors_payload()}

    def _author_update(self, author_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        """修改主页清单里的一条档案。

        允许改的只有三项（用户明确"其他的都不要"）：主播名称 / 链接地址 / 保存位置。
        名称必须走档案服务——它会同步磁盘目录名，且顺序是「先改盘、再落库」，
        否则会留下"库说叫新名、盘上还是旧名"的分裂状态。
        """
        app = self.app
        record = _as_row(app.db.get_author(author_id))
        if not record:
            return {"ok": False, "error": "档案不存在"}

        result: Dict[str, Any] = {"ok": True, "id": author_id}
        if "nickname" in payload:
            outcome = self._author_rename(author_id, str(payload["nickname"]))
            if not outcome.get("ok"):
                return outcome
            result["moved"] = bool(outcome.get("moved"))
            result["changed"] = bool(outcome.get("changed"))
            record = _as_row(app.db.get_author(author_id))

        fields: Dict[str, Any] = {}
        if "homepage_url" in payload:
            fields["homepage_url"] = str(payload["homepage_url"]).strip()
        if "save_dir" in payload:
            fields["save_dir"] = str(payload["save_dir"]).strip()
        if "enabled" in payload:
            fields["enabled"] = 1 if payload["enabled"] else 0
        if fields:
            app.db.update_author(author_id, **fields)
            if "save_dir" in fields:
                # 这点必须在日志里说清楚：改的只是"以后的落点"，已有文件不搬
                app.api_context.log(
                    f"{record.get('nickname')} 的保存位置已改为 "
                    f"{fields['save_dir'] or '（按默认规则推导）'}，已有文件保持原位",
                    "info",
                )
        result["record"] = _as_row(app.db.get_author(author_id))
        return result

    def _resolve_url(self, raw: str) -> Dict[str, Any]:
        """识别一段分享文案/链接属于哪种任务，必要时把短链展开。

        只做识别，不采集、不下载，因此可以直接跑在请求线程里。
        短链要联网跳一次（抖音的分享链是 302 到 www.douyin.com），
        失败就原样返回 SHORT，让后续任务自己去浏览器里跳。
        """
        from core.url_parser import KIND_LABEL, LinkKind
        from core.url_parser import (
            canonical_url,
            classify_url,
            clean_url,
            parse_share_text,
            resolve_short,
        )

        text = (raw or "").strip()
        if not text:
            return {"ok": False, "error": "链接为空"}
        links = parse_share_text(text)
        url = links[0].url if links else clean_url(text)
        kind = classify_url(url)
        resolved = url
        if kind == LinkKind.SHORT:
            expanded = resolve_short(url, timeout=8)
            if expanded and expanded != url:
                # 展开结果多半是 iesdouyin.com 的老分享形式，换成标准域名再判类型
                resolved = canonical_url(expanded)
                kind = classify_url(resolved)
        elif kind == LinkKind.UNKNOWN:
            # 直接粘了老分享域的长链时，换域名后可能就认得出来了
            canonical = canonical_url(url)
            if canonical != url:
                resolved, kind = canonical, classify_url(canonical)
        if kind == LinkKind.UNKNOWN:
            return {"ok": False, "error": "没识别出抖音链接", "url": url, "kind": "unknown"}
        return {
            "ok": True,
            "input": url,
            "url": resolved,
            "kind": kind.value,
            "label": KIND_LABEL[kind],
        }

    def _author_rename(self, author_id: int, nickname: str) -> Dict[str, Any]:
        """改档案昵称：**先改磁盘目录再落库**（规则见 AuthorRegistry.rename_author）。

        之前这里直接写库、把 folder_name 置空，导致两个后果：
        目录不会被重命名，而且档案失去「原来的目录叫什么」这个信息，
        下次任务只会在新名字下建一个空目录。现在统一交给档案服务处理。
        """
        app = self.app
        record = _as_row(app.db.get_author(author_id))
        if not record:
            return {"ok": False, "error": "档案不存在"}
        registry = getattr(app.service, "author_registry", None)
        if registry is None:
            return {"ok": False, "error": "档案服务未就绪"}
        outcome = registry.rename_author(record, nickname)
        if not outcome.get("ok"):
            return {"ok": False, "error": outcome.get("error", "改名失败")}
        return {"ok": True, "changed": bool(outcome.get("changed")),
                "moved": bool(outcome.get("moved")),
                "folder_name": outcome.get("folder_name", ""),
                "record": _as_row(app.db.get_author(author_id))}

    def _backup_db(self) -> Dict[str, Any]:
        """备份配置库。必须用 SQLite 的 backup API——库跑在 WAL 模式，
        直接 `cp` 主文件只会拿到旧快照（实测备份出来的副本 cookie 是 0 条）。
        """
        app = self.app
        db = app.db
        if db is None:
            return {"ok": False, "error": "内核尚未就绪"}
        source = Path(db.db_path)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target = source.parent / f"{source.stem}.bak.{stamp}"
        try:
            db.backup_to(str(target))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"备份失败：{exc}"}
        app.api_context.log(f"配置库已备份：{target.name}", "success")
        return {"ok": True, "path": str(target),
                "size": target.stat().st_size if target.exists() else 0}

    def _attach_browser(self, port: int) -> Dict[str, Any]:
        """接管 Electron 的内嵌浏览器视图。"""
        def action() -> Dict[str, Any]:
            browser = self.app.runtime.browser
            if browser.is_attached:
                return {"ok": True, "attached": True, "detail": "已经连接"}
            endpoint = f"http://127.0.0.1:{port or self.app.cdp_port}"
            try:
                browser.set_cdp_endpoint(endpoint)
                browser.ensure_ready()
            except Exception as exc:  # noqa: BLE001
                self.app.api_context.log(f"接管浏览器失败：{exc}", "error")
                return {"ok": False, "error": str(exc)}
            return {"ok": True, "attached": True, "health": self.app.health()}

        return self.app.in_kernel_thread(action, timeout=90)

    def _browser_open(self, url: str) -> Dict[str, Any]:
        def action() -> Dict[str, Any]:
            browser = self.app.runtime.browser
            if not getattr(browser, "page", None):
                return {"ok": False, "error": "浏览器尚未连接，请先点「接管浏览器」"}
            try:
                browser.goto(url, wait_keyword="", timeout=15)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}
            return {"ok": True, "url": browser.current_url()}

        return self.app.in_kernel_thread(action, timeout=45)

    def _browser_init(self) -> Dict[str, Any]:
        def action() -> Dict[str, Any]:
            try:
                self.app.runtime.browser.ensure_ready()
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}
            return {"ok": True, "health": self.app.health()}

        return self.app.in_kernel_thread(action, timeout=90)

    # ---- SSE ----

    def _stream_events(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        queue_ = self.app.bus.subscribe()
        last = 0
        try:
            while True:
                try:
                    event = queue_.get(timeout=15)
                except Exception:  # queue.Empty
                    self._write_raw(": ping\n\n")
                    continue
                if int(event.get("id", 0)) <= last:
                    continue
                last = int(event["id"])
                self._write_event(event)
                if event.get("kind") == "bye":
                    break
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass
        finally:
            self.app.bus.unsubscribe(queue_)

    def _write_event(self, event: Dict[str, Any]) -> None:
        self._write_raw(f"id: {event.get('id')}\n"
                        f"event: {event.get('kind', 'message')}\n"
                        f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n")

    def _write_raw(self, text: str) -> None:
        try:
            self.wfile.write(text.encode("utf-8"))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            raise


# ---------------- 服务器 ----------------


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, app: ApiApp) -> None:
        super().__init__((app.host, app.port), ApiHandler)
        self.app = app
        self.app.port = int(self.server_address[1])  # port=0 时回写真实端口

    def serve_background(self) -> threading.Thread:
        thread = threading.Thread(target=self.serve_forever, name="api", daemon=True)
        thread.start()
        return thread


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="抖音下载器 - 本地内核服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0, help="0 表示随机端口")
    parser.add_argument("--token", default="", help="访问令牌，Electron 生成后传入")
    parser.add_argument("--db", default="", help="配置库路径")
    parser.add_argument("--cdp-port", type=int, default=0,
                        help="Electron 的 remote-debugging-port，用于接管浏览器视图")
    parser.add_argument("--static", default="", help="前端静态资源目录（ui/dist）")
    args = parser.parse_args(argv)

    app = ApiApp(host=args.host, port=args.port, token=args.token,
                 static_dir=args.static or None, db_path=args.db or None,
                 cdp_port=args.cdp_port)
    server = ApiServer(app)
    server.serve_background()

    # 先把内核真正拉起来再宣告 READY：宿主一看到这行就会加载界面，而界面首屏的
    # /api/bootstrap 要求内核已就绪（未就绪会回 500，界面拿到就静默放弃，首屏成空壳）。
    # 抢在 boot 前打印 READY 是个掷硬币的竞态 —— boot 实测不到 0.1 秒，宿主多半赢，
    # 但机器一忙就会输。Electron 的等待超时是 15 秒，同步 boot 完全来得及。
    app.boot()
    print(f"READY http://{app.host}:{app.port}", flush=True)
    try:
        # 等退出信号：Ctrl+C，或外壳调 /api/system/shutdown 后由 _delayed_shutdown
        # 设起 stop_event。主线程必须醒着走到 finally，收尾才不会被跳过。
        app.stop_event.wait()
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
        server.shutdown()
        try:
            server.server_close()
        except Exception:  # noqa: BLE001 - 已经关掉了就别再报错
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
