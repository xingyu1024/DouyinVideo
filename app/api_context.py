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
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from core.ports import (
    PROGRESS_FLUSH_SECONDS,
    DownloadJob,
    DownloadObserver,
    DownloadResult,
    TaskContext,
)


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


class AskChannel:
    """核心层向 UI 索取输入：发 ask 事件 → 阻塞等待 UI 回话。

    终端模式下由 TerminalUI 的 input() 接管，这里只需在无 UI 应答时超时返回空串。
    """

    def __init__(self, publish: Callable[..., Any], timeout: float = 120.0) -> None:
        self._publish = publish
        self._timeout = timeout
        self._pending: Dict[str, queue.Queue] = {}
        self._lock = threading.Lock()

    def ask(self, prompt: str, timeout: Optional[float] = None,
            token: Any = None) -> str:
        key = uuid.uuid4().hex
        box: queue.Queue = queue.Queue(maxsize=1)
        wait = float(timeout or self._timeout)
        with self._lock:
            self._pending[key] = box
        self._publish("ask", key=key, prompt=prompt, timeout=wait)
        try:
            deadline = time.monotonic() + wait
            while True:
                if token is not None and token.is_cancelled():
                    return ""
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return ""
                try:
                    return str(box.get(timeout=min(0.2, remaining)))
                except queue.Empty:
                    continue
        finally:
            with self._lock:
                self._pending.pop(key, None)

    def cancel_all(self) -> int:
        """停止任务时唤醒所有等待回话的 ask（返回空串）。"""
        with self._lock:
            boxes = list(self._pending.values())
        count = 0
        for box in boxes:
            try:
                box.put_nowait("")
                count += 1
            except queue.Full:
                pass
        return count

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

    def notice(self, title: str, body: str = "") -> None:
        """弹给用户看的结论（界面 toast），同时照样落一行日志。

        日志是"过程"，通知是"结论"：「检测更新」那趟真正有用的是"哪几位主播
        有新作品"这一句，埋在几百行 [INFO] 里等于没说。
        """
        self.bus.publish("notice", title=title, body=body)
        self.log(" ".join(part for part in (title, body) if part).strip(), "info")

    def ask(self, prompt: str) -> str:
        if self.ask_channel is None:
            return ""
        return self.ask_channel.ask(prompt, token=self._token)

    def is_stopped(self) -> bool:
        return self._token is not None and self._token.is_cancelled()


class ApiObserver(DownloadObserver):
    """字节级下载进度：阶段 start / progress / finish 全部推给 UI。

    **progress 按 `PROGRESS_FLUSH_SECONDS` 节流**，与文件日志观察者同一取舍。
    字节级回调是每 chunk（默认 64KB）一次，一个 100MB 的视频就是 1600 次；
    每次 publish 都要拿 EventBroadcaster 的锁、给每个 SSE 订阅者入队，再由
    handler 逐条 json.dumps + write + flush 到 socket。不节流的话下载线程和
    SSE 线程都在为"界面上看不出来的那点精度"打工，慢消费者还会因此被剔除。
    节流是按**槽位**累积 delta，攒够间隔一次推出去，所以界面拿到的字节总数不变。
    """

    def __init__(self, bus: EventBroadcaster,
                 flush_seconds: float = PROGRESS_FLUSH_SECONDS) -> None:
        self.bus = bus
        self._flush_seconds = max(0.0, float(flush_seconds))
        self._lock = threading.Lock()
        self._pending: Dict[int, int] = {}
        self._flushed_at: Dict[int, float] = {}

    def on_start(self, slot: int, job: DownloadJob, total: int) -> None:
        with self._lock:
            self._pending[slot] = 0
            # 用“没有记录”表示从未刷新；不能拿 0.0 当哨兵——time.monotonic()
            # 的基准不保证大于节流间隔，刚启动的机器（CI runner）会把首次进度
            # 当成仍在节流窗口内而吞掉。
            self._flushed_at.pop(slot, None)
        self.bus.publish(
            "download", phase="start", slot=slot, title=job.title,
            media_kind=job.kind, size=total,
        )

    def on_progress(self, slot: int, delta: int) -> None:
        with self._lock:
            self._pending[slot] = self._pending.get(slot, 0) + delta
            now = time.monotonic()
            last = self._flushed_at.get(slot)
            if last is not None and now - last < self._flush_seconds:
                return
            self._flushed_at[slot] = now
            flushed = self._pending[slot]
            self._pending[slot] = 0
        self.bus.publish("download", phase="progress", slot=slot, delta=flushed)

    def on_finish(self, slot: int, result: DownloadResult) -> None:
        with self._lock:
            self._pending.pop(slot, None)
            self._flushed_at.pop(slot, None)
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

    **可排队的那一类任务**（`queue=True`，目前是主页输入框能粘出来的全部单件
    任务 —— 主页 / 喜欢 / 合集 / 收藏 / 我的喜欢 / 单条作品 —— 加上「加入主页
    清单」与「检测更新」）：忙的时候不拒绝，而是排进 `_pending`，等当前任务
    收尾再自动开跑；排队时立刻广播一条 `task phase=queued`，界面会显示
    "排队 N 项"与具体标签，所以不会是"点了没反应"。
    单个主播的 `home` 还会把"正在跑 + 待跑"的主播当作同一批，继续走现有的
    `progress` 通道发「主播 x / y」；`dedupe_key` 命中运行中或待跑项时直接
    返回 duplicate，不再追加队列。
    整批类下载任务（`authors` / `batch` 等）仍然忙则拒绝：它们本身就是长批次，
    再叠一条长队列没有意义，也掩盖了用户实际想跑的是哪一批。
    """

    def __init__(
        self,
        bus: EventBroadcaster,
        cancel_token: Any = None,
        executor: Optional[Any] = None,
        run_status: Optional[Callable[[], Dict[str, Any]]] = None,
        ask_channel: Optional[AskChannel] = None,
    ) -> None:
        self.bus = bus
        self.token = cancel_token
        self.ask_channel = ask_channel
        self._executor = executor or ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="kernel"
        )
        self._future: Optional[Any] = None
        self._lock = threading.Lock()
        self._task_id = ""
        self._label = ""
        self._started_at = 0.0
        self._active_name = ""
        self._active_key = ""
        self._home_total = 0
        self._home_done = 0
        # 待跑队列。只在 _lock 里动，元素是 (task_id, name, label, func, dedupe_key)。
        self._pending: Deque[Tuple[str, str, str, Callable[[], Any], str]] = deque()
        # 落库状态的回调（由 ApiApp._current_run_info() 提供，读
        # service.last_run）。**TaskRunner 自己不碰数据库**；没有回调时
        # （CLI / 测试桩）end 事件一个增量字段都不加，行为与从前一致。
        self._run_status = run_status

    @property
    def busy(self) -> bool:
        future = self._future
        return bool(future is not None and not future.done())

    def status(self) -> Dict[str, Any]:
        future = self._future
        running = self.busy
        with self._lock:
            queued = len(self._pending)
            queued_label = self._pending[0][2] if self._pending else ""
        return {
            "running": running,
            "task_id": self._task_id if running else "",
            "label": self._label if running else "",
            "elapsed": round(time.time() - self._started_at, 1) if running else 0,
            "cancel_requested": bool(self.token is not None and self.token.is_cancelled()),
            "queued": queued,
            "queued_label": queued_label if not running else "",
        }

    def submit(
        self,
        name: str,
        label: str,
        func: Callable[[], Any],
        queue: bool = False,
        dedupe_key: str = "",
    ) -> Dict[str, Any]:
        task_id = uuid.uuid4().hex[:12]
        key = (dedupe_key or "").strip()
        with self._lock:
            if self.busy:
                if key:
                    if self._active_key == key:
                        return {
                            "ok": True,
                            "task_id": self._task_id,
                            "label": self._label,
                            "duplicate": True,
                            "running": True,
                            "queued": False,
                        }
                    for pending_id, _name, pending_label, _func, pending_key in self._pending:
                        if pending_key == key:
                            return {
                                "ok": True,
                                "task_id": pending_id,
                                "label": pending_label,
                                "duplicate": True,
                                "running": False,
                                "queued": True,
                            }
                if not queue:
                    return {"ok": False, "error": "已有任务在运行，请先停止或等待完成"}
                if name == "home":
                    self._home_total += 1
                self._pending.append((task_id, name, label, func, key))
                self.bus.publish("task", phase="queued", task_id=task_id,
                                 name=name, label=label,
                                 pending=len(self._pending))
                if name == "home":
                    self._publish_home_progress_locked()
                return {"ok": True, "task_id": task_id, "label": label, "queued": True}
            if name == "home":
                self._home_total += 1
            self._start_locked(task_id, name, label, func, key)
        return {"ok": True, "task_id": task_id, "label": label}

    def _publish_home_progress_locked(self) -> None:
        """发布当前主播批次的整批进度。调用方必须已经持有 self._lock。"""
        if self._active_name != "home" or self._home_total <= 1:
            return
        self.bus.publish(
            "progress",
            completed=min(self._home_done, self._home_total),
            total=self._home_total,
            message="主播",
        )

    def _start_locked(
        self,
        task_id: str,
        name: str,
        label: str,
        func: Callable[[], Any],
        dedupe_key: str = "",
    ) -> None:
        """把一件事推到工作线程上。**调用方必须已经持有 self._lock。**"""
        # 必须写 `is not None`：CancellationToken.__bool__ 是"**没**取消才为真"，
        # 所以 `if self.token:` 恰好在需要复位的时候（刚被取消过）判为假 ——
        # 于是复位跳过，下一个任务一启动就看见"已取消"，当场自己收工。
        # 表现是"点过一次停止之后，再点开始下载就立刻失败"，只能重启内核。
        if self.token is not None:
            self.token.reset()
        self._task_id = task_id
        self._label = label
        self._started_at = time.time()
        self._active_name = name
        self._active_key = dedupe_key
        if name == "home":
            self._home_done += 1
        self._future = self._executor.submit(
            self._run, task_id, name, label, func, dedupe_key
        )

    def _drain(self, finished_name: str = "", finished_key: str = "") -> None:
        """当前任务收尾后接着跑排队里的下一件。

        这里**不能**判 self.busy：本函数是在上一件事的 _run 里被调用的，
        那个 future 此刻还没 done，一判就永远排不动。真正保证串行的是
        executor 本身只有一个 worker —— 再 submit 一件，它也得等手上这件
        返回了才轮得到。

        但同一个 `future.done()` 反过来会把排队变成死信箱。_run 的 finally 只有
        这一次排空机会，而从这里放掉锁到工作线程真的把 future 标记完成，中间还有
        一段窗口（func 已跑完、state 已发 idle）。落在窗口里的 submit 看见
        busy=True，于是把任务塞进 _pending 并回一句"已排入队列" —— 而负责排空的
        人已经走了，再没人会回来取。表现是界面上挂着"排队 1 项"、内核却永远不开跑，
        只能重启。所以收尾时主动把 _future 交出去：它表示"手上这件我不再等了"，
        串行仍由单 worker 兜着。
        """
        with self._lock:
            self._future = None
            if self._active_name == finished_name and self._active_key == finished_key:
                self._active_name = ""
                self._active_key = ""
            if not self._pending:
                self._home_total = 0
                self._home_done = 0
                return
            if not any(item[1] == "home" for item in self._pending):
                self._home_total = 0
                self._home_done = 0
            task_id, name, label, func, dedupe_key = self._pending.popleft()
            self._start_locked(task_id, name, label, func, dedupe_key)

    def _outcome_extra(self) -> Dict[str, Any]:
        """end 事件附带的落库状态（断点续传的增量字段，2026-10-17）。

        - `status`：该 run 落库后的状态（`completed` / `cancelled` / `failed`）；
        - `resume`：`{"run_id": N}`，**仅 `cancelled` 时带**，界面据此出
          「继续」入口（记录页按钮与走带条 stopped 态都认它）。

        经 `run_status` 回调读（ApiApp._current_run_info → service.last_run），
        取不到时（没有回调 / 服务不在场 / 这一场没有落库身份）返回空字典 ——
        这两个键是**增量字段**，老消费者没有它们，行为与从前一致。
        """
        if self._run_status is None:
            return {}
        try:
            info = self._run_status() or {}
        except Exception:  # noqa: BLE001 - 读不到状态不该把任务收尾拖倒
            return {}
        status = str(info.get("status") or "")
        if not status:
            return {}
        extra: Dict[str, Any] = {"status": status}
        run_id = info.get("id")
        if status == "cancelled" and run_id:
            extra["resume"] = {"run_id": int(run_id)}
        return extra

    def _run(
        self,
        task_id: str,
        name: str,
        label: str,
        func: Callable[[], Any],
        dedupe_key: str = "",
    ) -> None:
        self.bus.publish("task", phase="begin", task_id=task_id,
                         name=name, label=label)
        if name == "home":
            # begin 会先把界面上的 progress 清零；批次进度必须在它之后发，
            # 否则排队到第二位时会看到刚亮起的「主播 1 / 2」又被清掉。
            with self._lock:
                self._publish_home_progress_locked()
        try:
            outcome = func()
            error = getattr(outcome, "failed", None)
            self.bus.publish("task", phase="end", task_id=task_id,
                             name=name, label=label, ok=True, error=error or "",
                             **self._outcome_extra())
        except BaseException as exc:  # noqa: BLE001 - 必须兜住，否则 UI 永远停在"运行中"
            self.bus.publish("task", phase="end", task_id=task_id,
                             name=name, label=label, ok=False, error=str(exc),
                             **self._outcome_extra())
        finally:
            # 用户按了停止：令牌已取消 → 发 stopped（detail 说清可以继续），
            # 取代这个场景下的 idle；其余收尾照旧 idle。
            # 必须写 `is not None`：CancellationToken.__bool__ 是"**没**取消
            # 才为真"，`if self.token:` 会在刚取消过时判为假（见 _start_locked）。
            if self.token is not None and self.token.is_cancelled():
                self.bus.publish("state", state="stopped",
                                 detail="进度已保留，可以继续")
            else:
                self.bus.publish("state", state="idle", detail="空闲")
            self._drain(name, dedupe_key)

    def cancel(self) -> Dict[str, Any]:
        """停止当前任务，并且**把排队里的一并清掉**。

        排队是"等这件事结束再做"，不是"这件事的下一段"：点了停止之后
        过一会儿又自己开一页，用户只会以为程序没听指令。清掉多少要报给界面，
        否则那个"已排入队列"的通知就成了空头支票。
        """
        dropped = 0
        with self._lock:
            dropped = len(self._pending)
            dropped_home = sum(1 for item in self._pending if item[1] == "home")
            self._pending.clear()
            # 批次总数把“正在跑 + 待跑”算在一起。取消只清待跑项，数字也得跟着退，
            # 否则停在当前主播时再排一位，进度会凭空多出已被取消的主播。
            self._home_total = max(self._home_done, self._home_total - dropped_home)
            if self._active_name != "home":
                self._home_total = 0
                self._home_done = 0
        # 同样得写 `is not None`：`if self.token:` 在"已经取消过"时判为假，
        # 连按两次停止就会得到 ok:False，界面于是弹一句"没能停止"的假警报。
        if self.ask_channel is not None:
            self.ask_channel.cancel_all()
        if self.token is not None:
            self.token.cancel()
            return {"ok": True, "dropped": dropped}
        return {"ok": False, "dropped": dropped}
