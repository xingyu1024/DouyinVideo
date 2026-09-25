# -*- coding: utf-8 -*-
"""
UI 适配层：把 TaskContext / DownloadObserver 的调用转成可推送的事件。

这里是「跨进程」改造的核心。原先 TaskContext 的实现是 TerminalUI，直接往
终端写；现在 UI 在另一个进程（Electron），所以改成往事件管道里写，
由 app/server.py 通过 SSE 推给浏览器。

设计要点：
- **不依赖任何 Web 框架**。只依赖一个「广播器」抽象，测试里塞一个列表即可，
  因此这个文件放在 app/ 而不是 adapters/ 也更方便被 tools/ 复用。
- **慢客户端会被丢弃**。SSE 客户端如果卡住不消费，队列满了就把它踢掉，
  绝不能反过来把下载任务拖住——这是 push 模型最容易踩的坑。
- **ask 是阻塞的**。核心层有些流程要用户输入（例如等待超时后索取链接），
  这里用「发事件 + 等回话」的方式实现，带超时避免永久挂住。
"""

from __future__ import annotations

import queue
import threading
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

from core.ports import DownloadJob, DownloadObserver, DownloadResult, TaskContext


class EventBroadcaster:
    """多消费者事件广播，每个 SSE 客户端一个队列。"""

    def __init__(self, backlog: int = 1000, keep_recent: int = 300) -> None:
        self._queues: List[queue.Queue] = []
        self._recent: deque = deque(maxlen=keep_recent)
        self._lock = threading.RLock()
        self._backlog = backlog
        self._seq = 0

    def subscribe(self) -> queue.Queue:
        """订阅。返回前先把最近的历史塞进队列，避免 UI 刚连上时一片空白。"""
        q: queue.Queue = queue.Queue(maxsize=self._backlog)
        with self._lock:
            for event in self._recent:
                q.put_nowait(event)
            self._queues.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._queues:
                self._queues.remove(q)

    def publish(self, kind: str, **payload: Any) -> Dict[str, Any]:
        with self._lock:
            self._seq += 1
            event = {"id": self._seq, "kind": kind, "ts": time.time()}
            event.update(payload)
            self._recent.append(event)
            stalled: List[queue.Queue] = []
            for q in self._queues:
                try:
                    q.put_nowait(event)
                except queue.Full:
                    # 客户端不消费就先记下来，循环结束后统一剔除
                    stalled.append(q)
            for q in stalled:
                self._queues.remove(q)
        return event

    def recent(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._recent)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._queues)


class AskChannel:
    """核心层向 UI 索取输入：发 ask 事件 → 阻塞等待 UI 回话。

    终端模式下由 TerminalUI 的 input() 接管，这里只需在无 UI 应答时超时返回空串。
    """

    def __init__(self, publish: Callable[..., Any], timeout: float = 600.0) -> None:
        self._publish = publish
        self._timeout = timeout
        self._pending: Dict[str, queue.Queue] = {}
        self._lock = threading.Lock()

    def ask(self, prompt: str, timeout: Optional[float] = None) -> str:
        key = uuid.uuid4().hex
        box: queue.Queue = queue.Queue(maxsize=1)
        with self._lock:
            self._pending[key] = box
        self._publish("ask", key=key, prompt=prompt,
                      timeout=timeout or self._timeout)
        try:
            return str(box.get(timeout=timeout or self._timeout))
        except queue.Empty:
            return ""
        finally:
            with self._lock:
                self._pending.pop(key, None)

    def answer(self, key: str, text: str) -> bool:
        with self._lock:
            box = self._pending.get(key)
        if box is None:  # 来得晚了，超时已经把这次提问撤了
            return False
        try:
            box.put_nowait(text)
            return True
        except queue.Full:
            return False

    def cancel(self, key: str) -> bool:
        return self.answer(key, "")


class ApiContext(TaskContext):
    """把日志 / 状态 / 进度 / 统计广播出去。"""

    def __init__(
        self,
        bus: EventBroadcaster,
        ask_channel: Optional[AskChannel] = None,
        cancel_token: Any = None,
    ) -> None:
        self.bus = bus
        self.ask_channel = ask_channel
        self._token = cancel_token

    def log(self, message: str, level: str = "info") -> None:
        self.bus.publish("log", message=message, level=level)

    def state(self, state: str, detail: str = "") -> None:
        self.bus.publish("state", state=state, detail=detail)

    def progress(self, completed: int, total: int = 0, message: str = "") -> None:
        self.bus.publish("progress", completed=completed, total=total, message=message)

    def step(self, completed: int, total: int = 0, message: str = "") -> None:
        self.bus.publish("step", completed=completed, total=total, message=message)

    def stats(self, **kwargs: Any) -> None:
        self.bus.publish("stats", **kwargs)

    def ask(self, prompt: str) -> str:
        if self.ask_channel is None:
            return ""
        return self.ask_channel.ask(prompt)

    def is_stopped(self) -> bool:
        return bool(self._token and self._token.is_cancelled())


class ApiObserver(DownloadObserver):
    """字节级下载进度：阶段 start / progress / finish 全部推给 UI。"""

    def __init__(self, bus: EventBroadcaster) -> None:
        self.bus = bus

    def on_start(self, slot: int, job: DownloadJob, total: int) -> None:
        self.bus.publish(
            "download", phase="start", slot=slot, title=job.title,
            media_kind=job.kind, size=total,
        )

    def on_progress(self, slot: int, delta: int) -> None:
        self.bus.publish("download", phase="progress", slot=slot, delta=delta)

    def on_finish(self, slot: int, result: DownloadResult) -> None:
        self.bus.publish(
            "download", phase="finish", slot=slot, title=result.job.title,
            ok=result.ok, skipped=result.skipped, size=result.size,
            error=result.error,
        )


class TaskRunner:
    """串行任务队列：同一时刻只允许一个任务在跑，避免两个 Playwright 互相抢页面。

    核心层的 DownloadService 本身不是线程安全的（共享同一个 page），
    所以这里用单工作线程 + 「忙则拒绝」的策略，而不是靠锁去猜。

    **为什么必须复用同一个 executor**：Playwright 的同步 API 绑定在自己那套
    greenlet 上，从别的线程碰同一个 page/browser 会直接抛
    "cannot switch to a different thread"。因此浏览器初始化、导航、
    下载任务必须都排在**同一个常驻线程**上——这个 executor 由 ApiApp 持有。
    """

    def __init__(
        self,
        bus: EventBroadcaster,
        cancel_token: Any = None,
        executor: Optional[Any] = None,
    ) -> None:
        self.bus = bus
        self.token = cancel_token
        self._executor = executor or ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="kernel"
        )
        self._future: Optional[Any] = None
        self._lock = threading.Lock()
        self._task_id = ""
        self._label = ""
        self._started_at = 0.0

    @property
    def busy(self) -> bool:
        future = self._future
        return bool(future is not None and not future.done())

    def status(self) -> Dict[str, Any]:
        future = self._future
        running = self.busy
        return {
            "running": running,
            "task_id": self._task_id if running else "",
            "label": self._label if running else "",
            "elapsed": round(time.time() - self._started_at, 1) if running else 0,
            "cancel_requested": bool(self.token and self.token.is_cancelled()),
        }

    def submit(self, name: str, label: str, func: Callable[[], Any]) -> Dict[str, Any]:
        with self._lock:
            if self.busy:
                return {"ok": False, "error": "已有任务在运行，请先停止或等待完成"}
            if self.token:
                self.token.reset()
            task_id = uuid.uuid4().hex[:12]
            self._task_id = task_id
            self._label = label
            self._started_at = time.time()
            self._future = self._executor.submit(
                self._run, task_id, name, label, func
            )
        return {"ok": True, "task_id": task_id, "label": label}

    def _run(self, task_id: str, name: str, label: str, func: Callable[[], Any]) -> None:
        self.bus.publish("task", phase="begin", task_id=task_id,
                         name=name, label=label)
        try:
            outcome = func()
            error = getattr(outcome, "failed", None)
            self.bus.publish("task", phase="end", task_id=task_id,
                             name=name, label=label, ok=True, error=error or "")
        except BaseException as exc:  # noqa: BLE001 - 必须兜住，否则 UI 永远停在"运行中"
            self.bus.publish("task", phase="end", task_id=task_id,
                             name=name, label=label, ok=False, error=str(exc))
        finally:
            self.bus.publish("state", state="idle", detail="空闲")

    def cancel(self) -> bool:
        if self.token:
            self.token.cancel()
            return True
        return False
