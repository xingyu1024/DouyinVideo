# -*- coding: utf-8 -*-
"""
组合根：唯一知道全部具体实现的地方。

把「配置库 + 终端界面 + 浏览器 + 下载器」装配成一个可运行的整体。
将来换成 Flet UI，只需要在这里把 TerminalUI 换成 FletUI（同样实现
TaskContext / DownloadObserver），服务层与核心层一行都不用改。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Sequence

from adapters.browser import PlaywrightBrowser
from adapters.fetcher import DEFAULT_HEADERS, RequestsFetcher
from adapters.file_log import FileContext, FileLog, FileObserver, clean_logs
from adapters.self_profile import fetch_self_profile
from adapters.terminal_context import TerminalUI
from adapters.url_resolver import resolve_short
from core.build_info import describe as describe_build
from core.cancel import CancellationToken
from core.errors import format_error_report
from core.ports import DownloadObserver, MulticastContext, MulticastObserver, TaskContext
from core.services import DownloadService
from core.storage import ConfigDB, close_db, get_db


@dataclass
class Runtime:
    """一次运行所需的全部对象，统一关闭避免资源泄漏。"""

    db: ConfigDB
    token: CancellationToken
    ui: TerminalUI
    context: MulticastContext
    browser: PlaywrightBrowser
    fetcher: RequestsFetcher
    service: DownloadService
    log: FileLog
    workers: int = 4
    ui_started: bool = True
    profile_fetcher: Any = None
    url_resolver: Any = None
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def log_path(self) -> str:
        return str(self.log.path)

    def report_error(self, error: Any, **context: Any) -> str:
        """把异常连同上下文写进本次运行的日志文件。"""
        text = format_error_report(error, context or None)
        try:
            self.log.write(f"运行出错\n{text}", "ERROR")
        except Exception:  # noqa: BLE001
            pass
        return text

    def close(self) -> None:
        try:
            self.service.close()
        except Exception:
            pass
        try:
            self.browser.close()
        except Exception:
            pass
        try:
            if self.ui_started:
                self.ui.stop()
        except Exception:
            pass
        try:
            self.log.close()
        except Exception:
            pass
        try:
            # 显式收尾：WAL checkpoint + 关闭连接，并清理 get_db() 单例。
            self.db.close()
            close_db()
        except Exception:
            pass


def _browser_for_log(cdp_endpoint: Optional[str]) -> str:
    """日志首屏「浏览器」一行的取值，按 ensure_ready 实际会走的那条路报。

    直接调 find_chromium() 会在打包态误报「未找到」——那条路根本不会被走
    （外壳传了 --cdp-port，内核接管 Electron 自带的 Chromium）。
    """
    if cdp_endpoint:
        return f"接管外部实例（CDP {cdp_endpoint}）"
    from adapters.browser import find_chromium, system_browser_channel

    executable = find_chromium()
    if executable:
        return executable
    channel = system_browser_channel()
    return f"系统浏览器 {channel}" if channel else "未找到（回退 Playwright registry）"


def build_runtime(
    db_path: Optional[str] = None,
    workers: Optional[int] = None,
    headless: Optional[bool] = None,
    with_ui: bool = True,
    run_name: str = "run",
    extra_contexts: Sequence[TaskContext] = (),
    extra_observers: Sequence[DownloadObserver] = (),
    cdp_endpoint: Optional[str] = None,
    attach_marker: str = "",
) -> Runtime:
    """装配运行时。workers 为空时取数据库里的 thread_count。

    extra_contexts / extra_observers 是给 UI 留的接入点：本地 API 层把自己的
    ApiContext / ApiObserver 挂进来，就能在不改动 core/ 的前提下接收全部事件。
    cdp_endpoint 非空时浏览器改为接管外部实例（Electron 内嵌视图），不自己启动。
    """
    db = get_db(db_path)
    settings = db.get_download_settings()
    if workers is None:
        workers = int(settings.get("thread_count", 4) or 4)

    token = CancellationToken()

    # 文件日志：一次运行一个文件，同时追加到当天日志
    log = FileLog(
        log_dir=settings.get("log_dir") or "video/Log",
        run_name=run_name or "run",
        level=settings.get("log_level") or "INFO",
    )
    log.install_logging(settings.get("log_level") or "INFO")

    ui = TerminalUI(workers=workers, token=token)
    file_ctx = FileContext(log)
    parts: list = []
    if with_ui:
        parts.append(ui)
    parts.append(file_ctx)
    parts.extend(extra_contexts)
    context = MulticastContext(*parts)

    observer_parts: list = []
    if with_ui:
        observer_parts.append(ui)
    observer_parts.append(FileObserver(log))
    observer_parts.extend(extra_observers)
    observer = MulticastObserver(*observer_parts)

    headers = dict(DEFAULT_HEADERS)

    fetcher = RequestsFetcher(
        headers=headers,
        timeout=int(settings.get("request_timeout", 60) or 60),
        retries=int(settings.get("retry_count", 3) or 3),
        chunk_size=int(settings.get("chunk_size_kb", 64) or 64) * 1024,
        skip_existing=bool(int(settings.get("skip_existing", 1) or 0)),
        on_log=lambda message, level="warn": context.log(message, level),
    )

    browser = PlaywrightBrowser(
        settings=settings,
        cookie_store=db,
        context=context,
        headless=headless,
        cdp_endpoint=cdp_endpoint,
        attach_marker=attach_marker,
    )

    service = DownloadService(
        browser=browser,
        fetcher=fetcher,
        db=db,
        context=context,
        token=token,
        observer=observer,
        worker_override=workers,
    )

    # 日志开头写清「这次跑的是什么、用什么配置」——排查时最先要看的就是这些
    try:
        chromium = _browser_for_log(cdp_endpoint)
    except Exception:  # noqa: BLE001
        chromium = "未知"
    header = {
        "配置库": str(db.db_path),
        "下载线程数": workers,
        "Cookie 条数": db.cookie_count(),
        "清单条数": db.download_list_count(),
        "保存目录": settings.get("save_dir"),
        "浏览器": chromium,
        "全部设置": ", ".join(
            f"{k}={settings.get(k)}" for k in sorted(settings)
        ),
    }
    built = describe_build()
    if built:
        # 只有打包态才有这一行（源码态根本没有 build-info.json）。它答的是
        # "这个包出自哪次提交"，专门用来接"装出去的那个包带没带上那次修复"。
        header["构建"] = built
    log.write_header(header)

    keep_days = int(settings.get("log_keep_days", 0) or 0)
    if keep_days > 0:
        removed = clean_logs(keep_days, settings.get("log_dir") or "video/Log")
        if removed:
            log.write(f"清理了 {removed} 个 {keep_days} 天前的日志"
                      f"（运行日志与按天汇总）", "INFO")

    if with_ui:
        ui.start()
        ui.log(f"日志文件：{log.path}", "info")

    return Runtime(
        db=db,
        token=token,
        ui=ui,
        context=context,
        browser=browser,
        fetcher=fetcher,
        service=service,
        log=log,
        workers=workers,
        ui_started=with_ui,
        profile_fetcher=fetch_self_profile,
        url_resolver=resolve_short,
    )
