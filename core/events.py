# -*- coding: utf-8 -*-
"""
事件总线：核心层往外抛事件，谁订阅、怎么用，核心层不关心。

现在只有终端消费者；将来 UI 只要 subscribe 同几个频道即可，
也可以再挂一个消费者把日志落库或推系统通知，都不需要改核心代码。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .ports import DownloadJob, DownloadObserver, DownloadResult, TaskContext

# 事件频道
EV_LOG = "log"
EV_STATE = "state"
EV_PROGRESS = "progress"
EV_STEP = "step"
EV_STATS = "stats"
EV_DOWNLOAD = "download"

logger = logging.getLogger(__name__)


@dataclass
class Event:
    kind: str
    payload: Dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)


class EventBus:
    """同步事件总线。回调里抛异常不会影响发布方。"""

    def __init__(self) -> None:
        self._subs: Dict[str, List[Callable[[Event], None]]] = {}

    def subscribe(self, kind: str, handler: Callable[[Event], None]) -> Callable[[], None]:
        self._subs.setdefault(kind, []).append(handler)

        def unsubscribe() -> None:
            handlers = self._subs.get(kind, [])
            if handler in handlers:
                handlers.remove(handler)

        return unsubscribe

    def publish(self, kind: str, **payload: Any) -> None:
        event = Event(kind=kind, payload=payload)
        for handler in list(self._subs.get(kind, [])):
            try:
                handler(event)
            except Exception as exc:  # 订阅者的错误不能拖垮任务
                logger.debug("事件处理失败 [%s]: %s", kind, exc)

    def clear(self) -> None:
        self._subs.clear()

    def subscriber_count(self, kind: Optional[str] = None) -> int:
        if kind:
            return len(self._subs.get(kind, []))
        return sum(len(v) for v in self._subs.values())


class BusContext(TaskContext):
    """把 TaskContext 的调用转成事件发布，供 UI 层订阅。"""

    def __init__(self, bus: EventBus) -> None:
        self.bus = bus

    def log(self, message: str, level: str = "info") -> None:
        self.bus.publish(EV_LOG, message=message, level=level)

    def state(self, state: str, detail: str = "") -> None:
        self.bus.publish(EV_STATE, state=state, detail=detail)

    def progress(self, completed: int, total: int = 0, message: str = "") -> None:
        self.bus.publish(EV_PROGRESS, completed=completed, total=total, message=message)

    def step(self, completed: int, total: int = 0, message: str = "") -> None:
        self.bus.publish(EV_STEP, completed=completed, total=total, message=message)

    def stats(self, **kwargs: Any) -> None:
        self.bus.publish(EV_STATS, **kwargs)

    def ask(self, prompt: str) -> str:
        """事件总线是单向的，无法回传用户输入；返回空串让其它上下文接管。"""
        return ""

    def is_stopped(self) -> bool:
        return False


class BusObserver(DownloadObserver):
    """把下载进度转成事件，供 UI 渲染多条进度条。"""

    def __init__(self, bus: EventBus) -> None:
        self.bus = bus

    def on_start(self, slot: int, job: DownloadJob, total: int) -> None:
        # 注意：负载里不能再用 "kind"，它与 publish(kind, ...) 的形参同名会冲突
        self.bus.publish(
            EV_DOWNLOAD, phase="start", slot=slot, title=job.title,
            media_kind=job.kind, total=total,
        )

    def on_progress(self, slot: int, delta: int) -> None:
        self.bus.publish(EV_DOWNLOAD, phase="progress", slot=slot, delta=delta)

    def on_finish(self, slot: int, result: DownloadResult) -> None:
        self.bus.publish(
            EV_DOWNLOAD, phase="finish", slot=slot, title=result.job.title,
            ok=result.ok, skipped=result.skipped, size=result.size, error=result.error,
        )
