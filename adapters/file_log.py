# -*- coding: utf-8 -*-
"""
文件日志适配器：把 TaskContext / DownloadObserver / Python logging 全部落到磁盘。

设计要点：
- 一次运行一个日志文件（video/Log/20260923_190015_home.log），同时**追加**到当天日志
  （video/Log/2026-09-23.log）。既便于单独回看某次运行，也保证「今天发生了什么」一览无余。
- 逐行落盘（buffering=1）并在写入后 flush：进程崩溃或被强杀时日志不丢。
- 日志本身绝不能拖垮任务：所有写入都吞异常。
- 进度回调是字节级的（每 64KB 一次），默认按 2 秒节流写 DEBUG，避免日志爆炸。

用法（由 app/container.py 装配，业务代码不直接接触）：
    log = FileLog(level="INFO")
    ctx  = MulticastContext(terminal, FileContext(log), bus_ctx)
    obs  = MulticastObserver(terminal, FileObserver(log), bus_obs)
    log.install_logging()      # 接管 requests / urllib3 / playwright 的日志
"""

from __future__ import annotations

import logging
import os
import platform
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.domain import DownloadJob, DownloadResult
from core.paths import APP_ROOT, DATA_ROOT, IS_FROZEN
from core.ports import PROGRESS_FLUSH_SECONDS, DownloadObserver, TaskContext
from core.storage.constants import LOG_LEVELS

LEVELS = {name: (index + 1) * 10 for index, name in enumerate(LOG_LEVELS)}
_LEVEL_NAME = {10: "DEBUG", 20: "INFO", 30: "WARN", 40: "ERROR", 50: "ERROR"}

# 服务层用的 level 与文件 level 的映射
CTX_LEVEL = {"debug": "DEBUG", "info": "INFO", "warn": "WARN",
             "error": "ERROR", "success": "INFO"}

# 字节级进度的节流间隔（单一来源在 core.ports），这里只做本模块的别名
_PROGRESS_FLUSH_SECONDS = PROGRESS_FLUSH_SECONDS


def _default_log_dir() -> str:
    return str(DATA_ROOT / "video" / "Log")


def redact_argv(argv: List[str], placeholder: str = "***") -> str:
    """把命令行拼成一行准备写进日志，同时**抹掉 `--token` 的值**。

    为什么要抹：日志是明文文件，落在数据根的 video\\Log\\ 下，而界面的日志页会
    把整份文件回给渲染进程（/api/logs/<name>）—— 原来那行 `" ".join(sys.argv)`
    等于每次运行都把内核访问令牌永久存一份到磁盘上（打包目录里的历史日志实测
    就带着）。同机任何进程读到它，就等于拿到全部 /api。
    排查只需要知道"这次带了 token、命令行长什么样"，不需要知道它的值。
    """
    out: List[str] = []
    redact_next = False
    for item in argv:
        if redact_next:
            out.append(placeholder)
            redact_next = False
            continue
        if item == "--token":
            out.append(item)
            redact_next = True
            continue
        if item.startswith("--token="):
            out.append(f"--token={placeholder}")
            continue
        out.append(item)
    return " ".join(out)


class FileLog:
    """一次运行的日志文件 + 当天日志。"""

    def __init__(
        self,
        log_dir: Optional[str] = None,
        run_name: str = "run",
        level: str = "INFO",
        mirror_daily: bool = True,
    ) -> None:
        self.level = LEVELS.get((level or "INFO").upper(), 20)
        directory = Path(log_dir) if log_dir else Path(_default_log_dir())
        if not directory.is_absolute():
            directory = DATA_ROOT / directory
        directory.mkdir(parents=True, exist_ok=True)
        self.dir = directory

        stamp = time.strftime("%Y%m%d_%H%M%S")
        safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in run_name)
        self.path = directory / f"{stamp}_{safe_name}.log"
        self.daily_path = directory / f"{time.strftime('%Y-%m-%d')}.log"

        self._lock = threading.Lock()
        self._closed = False
        # buffering=1：行缓冲，配合 flush 保证崩溃时也不丢内容
        self._handle = open(self.path, "w", encoding="utf-8", buffering=1)
        self._daily = open(self.daily_path, "a", encoding="utf-8", buffering=1) \
            if mirror_daily else None
        self._handler: Optional[logging.Handler] = None

        self.write(f"日志文件：{self.path}", "INFO")
        if self._daily:
            self.write(f"当天日志：{self.daily_path}", "INFO")

    # ---------- 写入 ----------

    def enabled(self, level: str) -> bool:
        return LEVELS.get(level.upper(), 20) >= self.level

    def write(self, message: str, level: str = "INFO", channel: str = "") -> None:
        if not self.enabled(level):
            return
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        thread = threading.current_thread().name.replace("ThreadPoolExecutor-", "pool")
        tag = f"{level:<5}"
        prefix = f"[{channel}] " if channel else ""
        line = f"{stamp} {tag} [{thread}] {prefix}{message}"
        with self._lock:
            if self._closed:
                return
            try:
                self._handle.write(line + "\n")
                self._handle.flush()
                if self._daily:
                    self._daily.write(line + "\n")
                    self._daily.flush()
            except Exception:  # noqa: BLE001 - 日志永不拖垮任务
                pass

    def section(self, title: str) -> None:
        """分隔块：逐行写入，保证每行都带时间戳（便于按时间排序查看）。"""
        bar = "=" * 60
        self.write(bar, "INFO")
        self.write(title, "INFO")
        self.write(bar, "INFO")

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for handle in (self._handle, self._daily):
                if handle:
                    try:
                        handle.close()
                    except Exception:  # noqa: BLE001
                        pass
        self.uninstall_logging()

    # ---------- 运行开头的信息头 ----------

    def write_header(self, context: Optional[Dict[str, Any]] = None) -> None:
        """把环境、设置、命令行写进日志开头——排查时最需要的就是这些。"""
        self.section("运行开始")
        info = {
            "启动时间": time.strftime("%Y-%m-%d %H:%M:%S"),
            "命令行": redact_argv(sys.argv),
            "工作目录": os.getcwd(),
            "Python": sys.version.split()[0],
            "系统": f"{platform.system()} {platform.release()}",
            "冻结": "是" if IS_FROZEN else "否",
            # 源码态这两个根重合；打包态分开了，排查"东西写哪去了"全靠这两行
            "程序目录": str(APP_ROOT),
            "数据目录": str(DATA_ROOT),
        }
        for key, value in info.items():
            self.write(f"{key}：{value}", "INFO")
        for key, value in (context or {}).items():
            self.write(f"{key}：{value}", "INFO")
        self.section("运行日志")

    # ---------- 接管 Python 标准 logging ----------

    def install_logging(self, root_level: Optional[str] = None) -> None:
        """把 requests / urllib3 / playwright 等库的日志也收进文件。"""
        if self._handler is not None:
            return
        handler = _FileLogHandler(self)
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(logging.Formatter("%(message)s"))
        root = logging.getLogger()
        root.addHandler(handler)
        # 第三方库默认安静点，只有开 DEBUG 才全量输出
        root.setLevel(LEVELS.get((root_level or "INFO").upper(), 20))
        for noisy in ("urllib3", "asyncio", "websockets", "charset_normalizer"):
            logging.getLogger(noisy).setLevel(
                logging.DEBUG if self.level <= 10 else logging.WARNING
            )
        self._handler = handler

    def uninstall_logging(self) -> None:
        if self._handler is None:
            return
        try:
            logging.getLogger().removeHandler(self._handler)
        except Exception:  # noqa: BLE001
            pass
        self._handler = None

    def __enter__(self) -> "FileLog":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()


class _FileLogHandler(logging.Handler):
    """把标准 logging 记录转发到 FileLog，并带上 logger 名。"""

    def __init__(self, log: FileLog) -> None:
        super().__init__()
        self.log = log

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            level = _LEVEL_NAME.get(record.levelno, "INFO")
            channel = record.name if record.name != "root" else ""
            if record.exc_info:
                message = f"{message}\n{self.formatException(record.exc_info)}"
            self.log.write(message, level, channel)
        except Exception:  # noqa: BLE001
            pass


# ---------------- 适配器：把端口调用转成日志行 ----------------


class FileContext(TaskContext):
    """任务日志 → 文件。ask 返回空串，交互仍由终端/UI 负责。"""

    def __init__(self, log: FileLog) -> None:
        # 注意：不能叫 self.log —— 会覆盖 TaskContext.log() 方法本身
        self._log = log

    def log(self, message: str, level: str = "info") -> None:
        self._log.write(message, CTX_LEVEL.get(level, "INFO"))

    def state(self, state: str, detail: str = "") -> None:
        text = f"状态 → {state}"
        if detail:
            text = f"{text}：{detail}"
        self._log.write(text, "INFO")

    def progress(self, completed: int, total: int = 0, message: str = "") -> None:
        text = f"进度 {completed}/{total}" if total else f"进度 {completed}"
        if message:
            text = f"{text} · {message}"
        self._log.write(text, "INFO")

    def step(self, completed: int, total: int = 0, message: str = "") -> None:
        text = f"本步 {completed}/{total}" if total else f"本步 {completed}"
        if message:
            text = f"{text} · {message}"
        self._log.write(text, "DEBUG")

    def stats(self, **kwargs: Any) -> None:
        if kwargs:
            self._log.write(f"统计 {kwargs}", "DEBUG")

    def ask(self, prompt: str) -> str:
        self._log.write(f"等待用户输入：{prompt}", "DEBUG")
        return ""

    def is_stopped(self) -> bool:
        return False


class FileObserver(DownloadObserver):
    """下载进度 → 文件。字节级进度按 2 秒节流写 DEBUG，避免刷屏。"""

    def __init__(self, log: FileLog) -> None:
        self._log = log
        self._lock = threading.Lock()
        self._bytes: Dict[int, int] = {}
        self._flushed_at: Dict[int, float] = {}
        self._started_at: Dict[int, float] = {}

    def on_start(self, slot: int, job: DownloadJob, total: int) -> None:
        size = f"{total / 1024:.0f}KB" if total else "未知大小"
        self._log.write(f"开始下载 [{slot}] {job.title}（{size}，{job.kind}）", "INFO")
        self._log.write(f"  URL {job.url[:120]}", "DEBUG")
        self._log.write(f"  保存至 {job.dest}", "DEBUG")
        with self._lock:
            self._bytes[slot] = 0
            self._flushed_at[slot] = 0.0
            self._started_at[slot] = time.time()

    def on_progress(self, slot: int, delta: int) -> None:
        with self._lock:
            self._bytes[slot] = self._bytes.get(slot, 0) + delta
            total = self._bytes[slot]
            last = self._flushed_at.get(slot, 0.0)
            now = time.time()
            if now - last < _PROGRESS_FLUSH_SECONDS:
                return
            self._flushed_at[slot] = now
        self._log.write(f"下载中 [{slot}] 已接收 {total / 1024:.0f}KB", "DEBUG")

    def on_finish(self, slot: int, result: DownloadResult) -> None:
        elapsed = ""
        with self._lock:
            start = self._started_at.pop(slot, None)
            self._bytes.pop(slot, None)
            self._flushed_at.pop(slot, None)
        if start:
            elapsed = f"，耗时 {time.time() - start:.1f}s"
        if result.skipped:
            self._log.write(f"跳过已存在 [{slot}] {result.job.title}", "INFO")
            return
        if result.ok:
            self._log.write(
                f"下载完成 [{slot}] {result.job.title}"
                f"（{result.size / 1024:.0f}KB{elapsed}）", "INFO"
            )
            return
        self._log.write(
            f"下载失败 [{slot}] {result.job.title}：{result.error}{elapsed}", "ERROR"
        )
        self._log.write(f"  URL {result.job.url[:160]}", "DEBUG")


# ---------------- 日志维护 ----------------


def list_logs(log_dir: Optional[str] = None) -> List[Path]:
    """列出日志文件，新的在前。"""
    directory = Path(log_dir) if log_dir else Path(_default_log_dir())
    if not directory.is_absolute():
        directory = DATA_ROOT / directory
    if not directory.exists():
        return []
    files = [p for p in directory.glob("*.log") if p.is_file()]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def latest_run_log(log_dir: Optional[str] = None) -> Optional[Path]:
    """最近一次运行的日志文件（排除按天汇总的那个）。"""
    import re

    pattern = re.compile(r"^\d{8}_\d{6}_")
    for path in list_logs(log_dir):
        if pattern.match(path.name):
            return path
    return list_logs(log_dir)[0] if list_logs(log_dir) else None


def clean_logs(keep_days: int, log_dir: Optional[str] = None) -> int:
    """删除 keep_days 天之前的**运行日志与按天汇总**，返回删除数量。

    两类都要清：`20260925_014815_home.log` 是一次运行一份（数量最多，
    界面上的日志列表就是它撑起来的），`2026-09-25.log` 是当天所有运行的汇总。
    过去只认前者，于是即便用户设了保留天数，按天汇总仍会无限增长。
    """
    if keep_days <= 0:
        return 0
    import re

    run_pattern = re.compile(r"^\d{8}_\d{6}_")
    daily_pattern = re.compile(r"^\d{4}-\d{2}-\d{2}\.log$")
    deadline = time.time() - keep_days * 86400
    removed = 0
    for path in list_logs(log_dir):
        if not (run_pattern.match(path.name) or daily_pattern.match(path.name)):
            continue
        try:
            if path.stat().st_mtime < deadline:
                path.unlink()
                removed += 1
        except OSError:
            pass
    return removed
