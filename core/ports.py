# -*- coding: utf-8 -*-
"""
端口（抽象接口）。

核心层只依赖这些抽象：不 import flet / rich / playwright / requests。
换 UI 框架、换浏览器引擎、换网络库，只要实现同样的端口即可。
"""

from __future__ import annotations

import abc
from typing import Any, Callable, Dict, List, Optional, Sequence

from .domain import DownloadJob, DownloadResult

# 字节级进度（on_progress）的节流间隔，秒。
#
# 下载是每 chunk_size（默认 64KB）回调一次，一个 100MB 的视频就是 1600 次。
# 每个观察者都要为这一次回调干活——写日志、发 SSE、刷新终端进度条——而人眼
# 与界面一秒能看清楚的刷新本来就只有几十次。放在 core 里是**单一来源**：
# 文件日志（adapters/file_log.py）与内核 API（app/api_context.py）都用它，
# 别在各自那边再抄一个数。
PROGRESS_FLUSH_SECONDS = 2.0


# ---------------- 任务上下文：日志 / 状态 / 进度 / 统计 / 交互 ----------------


class TaskContext(abc.ABC):
    """服务层与外界沟通的唯一通道（替代原先散落的 86 处 print）。"""

    # ---- 日志 ----
    @abc.abstractmethod
    def log(self, message: str, level: str = "info") -> None:
        """level: info / warn / error / success"""

    # ---- 状态 ----
    @abc.abstractmethod
    def state(self, state: str, detail: str = "") -> None:
        """state: idle / starting / waiting_login / collecting / downloading /
        paused / finished / failed / stopped（stopped 是用户停止后的收尾态：
        由 app/api_context.TaskRunner 在取消令牌已取消时发，detail
        「进度已保留，可以继续」，取代该场景下的 idle；任务内核不发它）"""

    # ---- 整体进度（第 N 个 / 共 M 个，非字节级）----
    @abc.abstractmethod
    def progress(self, completed: int, total: int = 0, message: str = "") -> None:
        ...

    # ---- 当前这一步的进度（下载池正在跑的那一批文件）----
    # 跟 progress 分成两条是必要的：批量任务里「第几位主播」和「这一位的第几个
    # 文件」是两种粒度，共用一个通道就会互相覆盖（界面只能看见最后发的那一个）。
    @abc.abstractmethod
    def step(self, completed: int, total: int = 0, message: str = "") -> None:
        ...

    # ---- 统计 ----
    @abc.abstractmethod
    def stats(self, **kwargs: Any) -> None:
        ...

    # ---- 正式通知（不是日志）----
    # 有些结论用户必须当场看到，而不是埋在日志里翻：「检测更新」跑完报出
    # 哪几位主播有新作品就属于这种。刻意**不是** abstractmethod：终端与文件
    # 两个适配器没有"弹通知"这个概念，退化成一行 log 就是它们该有的行为，
    # 没必要为它们各写一份空实现。
    def notice(self, title: str, body: str = "") -> None:
        self.log(" ".join(part for part in (title, body) if part).strip(), "info")

    # ---- 交互 ----
    @abc.abstractmethod
    def ask(self, prompt: str) -> str:
        """向用户索取一段文本（终端 input / UI 输入框）。"""

    @abc.abstractmethod
    def is_stopped(self) -> bool:
        """用户是否请求停止。"""


class NullContext(TaskContext):
    """什么都不做的实现，用于测试与「静默模式」。"""

    def log(self, message: str, level: str = "info") -> None:
        pass

    def state(self, state: str, detail: str = "") -> None:
        pass

    def progress(self, completed: int, total: int = 0, message: str = "") -> None:
        pass

    def step(self, completed: int, total: int = 0, message: str = "") -> None:
        pass

    def stats(self, **kwargs: Any) -> None:
        pass

    def ask(self, prompt: str) -> str:
        return ""

    def is_stopped(self) -> bool:
        return False


class CallbackContext(TaskContext):
    """把回调塞进去即可用的轻量实现，便于测试与 UI 快速接线。"""

    def __init__(
        self,
        on_log: Optional[Callable[[str, str], None]] = None,
        on_state: Optional[Callable[[str, str], None]] = None,
        on_progress: Optional[Callable[[int, int, str], None]] = None,
        on_step: Optional[Callable[[int, int, str], None]] = None,
        on_stats: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_ask: Optional[Callable[[str], str]] = None,
        on_notice: Optional[Callable[[str, str], None]] = None,
        is_stopped: Optional[Callable[[], bool]] = None,
    ) -> None:
        self._on_log = on_log
        self._on_state = on_state
        self._on_progress = on_progress
        self._on_step = on_step
        self._on_stats = on_stats
        self._on_ask = on_ask
        self._on_notice = on_notice
        self._is_stopped = is_stopped

    def log(self, message: str, level: str = "info") -> None:
        if self._on_log:
            self._on_log(message, level)

    def state(self, state: str, detail: str = "") -> None:
        if self._on_state:
            self._on_state(state, detail)

    def progress(self, completed: int, total: int = 0, message: str = "") -> None:
        if self._on_progress:
            self._on_progress(completed, total, message)

    def step(self, completed: int, total: int = 0, message: str = "") -> None:
        if self._on_step:
            self._on_step(completed, total, message)

    def stats(self, **kwargs: Any) -> None:
        if self._on_stats:
            self._on_stats(kwargs)

    def ask(self, prompt: str) -> str:
        return self._on_ask(prompt) if self._on_ask else ""

    def notice(self, title: str, body: str = "") -> None:
        # 没给回调就退回基类行为（当一条 log 发）：通知与日志同源，不静默吞掉
        if self._on_notice:
            self._on_notice(title, body)
            return
        super().notice(title, body)

    def is_stopped(self) -> bool:
        return bool(self._is_stopped and self._is_stopped())


class MulticastContext(TaskContext):
    """同时喂给多个上下文：例如「终端输出 + 文件日志」，未来加 UI 只要多挂一个。"""

    def __init__(self, *contexts: TaskContext) -> None:
        self.contexts: List[TaskContext] = list(contexts)

    def log(self, message: str, level: str = "info") -> None:
        for ctx in self.contexts:
            ctx.log(message, level)

    def state(self, state: str, detail: str = "") -> None:
        for ctx in self.contexts:
            ctx.state(state, detail)

    def progress(self, completed: int, total: int = 0, message: str = "") -> None:
        for ctx in self.contexts:
            ctx.progress(completed, total, message)

    def step(self, completed: int, total: int = 0, message: str = "") -> None:
        for ctx in self.contexts:
            ctx.step(completed, total, message)

    def stats(self, **kwargs: Any) -> None:
        for ctx in self.contexts:
            ctx.stats(**kwargs)

    def notice(self, title: str, body: str = "") -> None:
        for ctx in self.contexts:
            ctx.notice(title, body)

    def ask(self, prompt: str) -> str:
        for ctx in self.contexts:
            text = ctx.ask(prompt)
            if text:
                return text
        return ""

    def is_stopped(self) -> bool:
        return any(ctx.is_stopped() for ctx in self.contexts)


# ---------------- 下载进度观察者 ----------------


class DownloadObserver(abc.ABC):
    """字节级下载进度。slot 是并发槽位下标（0..workers-1），用于固定显示行。"""

    @abc.abstractmethod
    def on_start(self, slot: int, job: DownloadJob, total: int) -> None:
        ...

    @abc.abstractmethod
    def on_progress(self, slot: int, delta: int) -> None:
        ...

    @abc.abstractmethod
    def on_finish(self, slot: int, result: DownloadResult) -> None:
        ...


class NullObserver(DownloadObserver):
    def on_start(self, slot: int, job: DownloadJob, total: int) -> None:
        pass

    def on_progress(self, slot: int, delta: int) -> None:
        pass

    def on_finish(self, slot: int, result: DownloadResult) -> None:
        pass


class MulticastObserver(DownloadObserver):
    """把下载进度同时喂给多个观察者（终端进度条 + 文件日志 + 内核 API）。"""

    def __init__(self, *observers: DownloadObserver) -> None:
        self.observers: List[DownloadObserver] = list(observers)

    def on_start(self, slot: int, job: DownloadJob, total: int) -> None:
        for observer in self.observers:
            observer.on_start(slot, job, total)

    def on_progress(self, slot: int, delta: int) -> None:
        for observer in self.observers:
            observer.on_progress(slot, delta)

    def on_finish(self, slot: int, result: DownloadResult) -> None:
        for observer in self.observers:
            observer.on_finish(slot, result)


# ---------------- 取消令牌 ----------------


class CancellationTokenPort(abc.ABC):
    """停止信号。旧实现有 stopFlag 字段但从未使用，这里正式接上。"""

    @abc.abstractmethod
    def is_cancelled(self) -> bool:
        ...

    @abc.abstractmethod
    def cancel(self) -> None:
        ...

    @abc.abstractmethod
    def reset(self) -> None:
        ...


# ---------------- 浏览器 ----------------


class BrowserPort(abc.ABC):
    """浏览器能力抽象：Playwright 只是当前的一种实现。"""

    @abc.abstractmethod
    def ensure_ready(self) -> None:
        """首次调用时启动浏览器、注入 cookie、完成登录检测。"""

    @abc.abstractmethod
    def goto(self, url: str, wait_keyword: str = "抖音", timeout: int = 30) -> None:
        ...

    @abc.abstractmethod
    def current_url(self) -> str:
        ...

    @abc.abstractmethod
    def front_page_data(self) -> Optional[Dict[str, Any]]:
        """解析首页 SSR 数据（作者信息等）。"""

    @abc.abstractmethod
    def refresh_cookies(self, quiet: bool = False) -> int:
        """把当前会话 cookie 写回配置库，返回条数。quiet 见实现说明。"""

    @abc.abstractmethod
    def read_self_profile(self) -> Optional[Dict[str, str]]:
        """读当前登录账号的昵称与头像（只在个人页有效），读不到返回 None。"""

    @abc.abstractmethod
    def take_responses(self, url_contains: str) -> List[Dict[str, Any]]:
        """取出并清空已捕获的接口响应（已解析成 dict）。"""

    @abc.abstractmethod
    def scroll(self, wait_seconds: int = 5) -> None:
        """滚动页面触发下一批数据。"""

    def detect_captcha(self) -> bool:
        """页面上是否正压着一次人机验证（滑块 / 点选）。

        **不是抽象方法**：能答的只有真浏览器实现，其余实现（CLI 桩、测试桩）
        一律按"没有"处理 —— 认不出就当没有，宁可让采集按老路重试到超时报错，
        也不能凭一个猜的选择器把用户叫到屏幕前。默认值 False 因此是刻意的保守。
        """
        return False

    def is_alive(self) -> bool:
        """接管连接（Playwright 驱动 ↔ 浏览器）是否还活着。

        **不是抽象方法**：只有真实现答得出，桩一律按"活着"处理 —— 批量任务
        拿它当每轮一次的廉价探针，桩要默认 False 就等于每轮白重接一次。
        判"死"的权威信号在实现那边：驱动进程没了 / `is_connected()` 为假。
        """
        return True

    def reconnect(self) -> bool:
        """连接断了就重接一次，接回真页面返回 True、接不上返回 False。

        默认 False（不接）：CLI 与测试桩没有"断"这回事；只有接管 Electron
        浏览器的实现需要真的重连（见 `PlaywrightBrowser.reconnect`）。
        """
        return False

    def suspend_response_capture(self) -> None:
        """这一趟不打算取接口响应：把响应订阅摘掉。

        **不是抽象方法**：订阅是 Playwright 那种实现的细节，桩没有"订阅"可言，
        默认什么都不做。真实现里这条很重要 —— 页面上有了第一个 `response`
        监听器，驱动才开始**逐条**把网络请求建成对象搬进内核，而且页面活着
        就一直挂在登记表上；只读 SSR 的那些任务（检测更新、加入清单）一次
        `take_responses` 都不调用，却要为每位主播的几百条子资源付这份钱。
        """

    def resume_response_capture(self) -> None:
        """恢复响应订阅（默认不做，理由与 `suspend_response_capture` 相同）。

        调用方要用 `try/finally` 包住暂停区间：采集、单条作品这些路靠
        `take_responses` 取数，订阅没挂回来就是**静默下不到东西**。
        """

    @abc.abstractmethod
    def home(self) -> None:
        """回到空白页，一次任务结束后调用。"""

    @abc.abstractmethod
    def close(self) -> None:
        ...


# ---------------- 网络 ----------------


class FetcherPort(abc.ABC):
    """文件下载能力抽象。"""

    @abc.abstractmethod
    def set_headers(self, headers: Dict[str, str]) -> None:
        """更新请求头（cookie 每次任务开始时会刷新）。"""

    @abc.abstractmethod
    def configure(
        self,
        timeout: Optional[int] = None,
        retries: Optional[int] = None,
        chunk_size: Optional[int] = None,
        skip_existing: Optional[bool] = None,
    ) -> None:
        """更新下载参数（都来自数据库设置，省略的项保持不变）。"""

    @abc.abstractmethod
    def download(
        self,
        job: DownloadJob,
        observer: Optional[DownloadObserver] = None,
        slot: int = 0,
        token: Optional[CancellationTokenPort] = None,
    ) -> DownloadResult:
        ...

    @abc.abstractmethod
    def fetch_json(self, url: str, headers: Optional[Dict[str, str]] = None,
                   token: Optional[CancellationTokenPort] = None) -> Dict[str, Any]:
        """请求接口并返回 dict（合集列表用）。

        `token` 用于让重试退避可被取消：合集分页连着失败时要等 5/15/25 秒，
        不能取消的话用户点了停止还得干等。被取消时抛 `CancelledError`。
        """


__all__ = [
    "TaskContext",
    "NullContext",
    "CallbackContext",
    "MulticastContext",
    "DownloadObserver",
    "NullObserver",
    "MulticastObserver",
    "CancellationTokenPort",
    "BrowserPort",
    "FetcherPort",
    "Sequence",
]
