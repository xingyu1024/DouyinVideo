# -*- coding: utf-8 -*-
"""
终端适配器：把 TaskContext / DownloadObserver 的调用渲染成终端输出。

一个 TerminalUI 同时扮演两个角色（任务上下文 + 下载观察者），
因为它们共用同一个 rich Progress —— rich 的 Live 显示不允许两个实例并行刷新。
"""

from __future__ import annotations

import sys
import time
from typing import Any, Dict, Optional

from core.domain import DownloadJob, DownloadResult
from core.ports import DownloadObserver, TaskContext

try:  # rich 缺失时降级为纯文本，不影响功能
    from rich.console import Console
    from rich.progress import (
        BarColumn,
        DownloadColumn,
        Progress,
        TextColumn,
        TimeRemainingColumn,
        TransferSpeedColumn,
    )

    RICH_AVAILABLE = True
except ImportError:  # pragma: no cover
    RICH_AVAILABLE = False

LEVEL_STYLE = {
    "info": "",
    "success": "[green]✔[/green] ",
    "warn": "[yellow]![/yellow] ",
    "error": "[red]✘[/red] ",
}
LEVEL_PREFIX = {"info": "", "success": "✔ ", "warn": "! ", "error": "✘ "}


class _FallbackProgress:
    """rich 不可用时的空实现。"""

    def add_task(self, *args: Any, **kwargs: Any) -> int:
        return 0

    def update(self, *args: Any, **kwargs: Any) -> None:
        pass

    def reset(self, *args: Any, **kwargs: Any) -> None:
        pass

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


class TerminalUI(TaskContext, DownloadObserver):
    """终端界面：日志 + 总进度 + N 条并发下载进度。"""

    def __init__(self, workers: int = 4, console: Optional[Any] = None,
                 token: Any = None) -> None:
        self.workers = max(1, workers)
        self.console = console or (Console() if RICH_AVAILABLE else None)
        self._token = token
        self._stats: Dict[str, Any] = {}

        if RICH_AVAILABLE:
            self._progress = Progress(
                TextColumn("[bold blue]下载中"),
                BarColumn(bar_width=32),
                DownloadColumn(),
                TransferSpeedColumn(),
                TimeRemainingColumn(),
                TextColumn("{task.fields[filename]}"),
                console=self.console,
                transient=False,
            )
        else:
            self._progress = _FallbackProgress()

        self._overall_task: Optional[int] = None
        self._batch_task: Optional[int] = None
        self._rows: list = []

    # ---------- 生命周期 ----------

    def __enter__(self) -> "TerminalUI":
        self.start()
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.stop()

    def start(self) -> "TerminalUI":
        self._progress.start()
        # 整批（第几位主播 / 第几条清单）一行、当前一步一行，上下排列不互相覆盖
        self._batch_task = self._progress.add_task(
            "", total=None, filename="整批：等待中"
        )
        self._overall_task = self._progress.add_task(
            "", total=None, filename="总进度：等待中"
        )
        for _ in range(self.workers):
            self._rows.append(self._progress.add_task("", total=None, filename="空闲"))
        return self

    def stop(self) -> None:
        try:
            self._progress.stop()
        except Exception:
            pass

    # ---------- TaskContext ----------

    def log(self, message: str, level: str = "info") -> None:
        prefix = LEVEL_STYLE.get(level, "") if RICH_AVAILABLE else LEVEL_PREFIX.get(level, "")
        if RICH_AVAILABLE and self.console:
            self.console.print(f"{prefix}{message}", highlight=False, soft_wrap=True)
        else:
            print(f"{prefix}{message}", flush=True)

    def state(self, state: str, detail: str = "") -> None:
        text = {
            "idle": "待机",
            "starting": "启动中",
            "waiting_login": "等待扫码登录 / 人机验证",
            "collecting": "采集中",
            "downloading": "下载中",
            "paused": "已暂停",
            "finished": "已完成",
            "failed": "失败",
        }.get(state, state)
        if detail:
            text = f"{text}：{detail}"
        self.log(f"──── {text} ────", "info")

    def progress(self, completed: int, total: int = 0, message: str = "") -> None:
        # 整批粒度：只画自己那一行，不去抢"总进度"那根条子
        if self._batch_task is None:
            return
        label = f"整批 {completed}/{total}" if total else f"整批 {completed}"
        if message:
            label = f"{label} · {message}"
        self._progress.update(
            self._batch_task,
            total=total or None,
            completed=completed,
            filename=label,
        )

    def step(self, completed: int, total: int = 0, message: str = "") -> None:
        self._stats["completed"] = completed
        self._stats["total"] = total
        if self._overall_task is None:
            return
        label = f"总进度 {completed}/{total}" if total else f"已处理 {completed}"
        if message:
            label = f"{label} · {message}"
        self._progress.update(
            self._overall_task,
            total=total or None,
            completed=completed,
            filename=label,
        )

    def stats(self, **kwargs: Any) -> None:
        self._stats.update(kwargs)

    def ask(self, prompt: str) -> str:
        try:
            return input(prompt)
        except EOFError:  # 非交互环境
            return ""

    def is_stopped(self) -> bool:
        return self._token is not None and self._token.is_cancelled()

    def summary(self) -> Dict[str, Any]:
        return dict(self._stats)

    # ---------- DownloadObserver ----------

    def on_start(self, slot: int, job: DownloadJob, total: int) -> None:
        if slot >= len(self._rows):
            return
        self._progress.reset(
            self._rows[slot], total=total or None, completed=0,
            filename=f"{job.title}",
        )

    def on_progress(self, slot: int, delta: int) -> None:
        if slot >= len(self._rows):
            return
        self._progress.update(self._rows[slot], advance=delta)

    def on_finish(self, slot: int, result: DownloadResult) -> None:
        if slot >= len(self._rows):
            return
        if result.skipped:
            mark = "跳过"
        elif result.ok:
            mark = "完成"
        else:
            mark = "失败"
        self._progress.update(
            self._rows[slot], completed=None, filename=f"{mark} {result.job.title}"
        )

    def print_summary(self, stats: Dict[str, Any]) -> None:
        """任务结束时的汇总。"""
        from core.naming import format_size

        self.log("=====================================================")
        self.log(f"* 作品总数：{stats.get('total', 0)}")
        self.log(f"* 成功下载：{stats.get('success', 0)}")
        self.log(f"* 跳过已存在：{stats.get('skipped', 0)}")
        self.log(f"* 失败：{stats.get('failed', 0)}")
        self.log(f"* 总流量：{format_size(stats.get('bytes', 0))}")
        self.log("=====================================================")
