# -*- coding: utf-8 -*-
"""
取消令牌：让「停止」按钮能真正生效。

demo.py 里 VideoInit.stopFlag 声明了却从未被读取，这里补上实现：
任务各个环节（滚动采集、批量清单、下载循环）都会检查令牌。
"""

from __future__ import annotations

import threading
from typing import Optional

from .ports import CancellationTokenPort


class CancellationToken(CancellationTokenPort):
    """可跨线程共享的停止信号。"""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._reason: Optional[str] = None

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self, reason: str = "用户取消") -> None:
        self._reason = reason
        self._event.set()

    def reset(self) -> None:
        self._reason = None
        self._event.clear()

    @property
    def reason(self) -> Optional[str]:
        return self._reason

    def wait(self, timeout: float) -> bool:
        """可被中断的 sleep：返回 True 表示在等待期间被取消。"""
        return self._event.wait(timeout)

    def raise_if_cancelled(self, message: str = "任务已取消") -> None:
        if self.is_cancelled():
            raise CancelledError(self._reason or message)

    def __bool__(self) -> bool:
        """`if token:` 表示未取消，读起来更自然。"""
        return not self.is_cancelled()


class CancelledError(RuntimeError):
    """任务被用户取消时抛出，服务层捕获后做收尾并正常返回。"""

    def __init__(self, reason: str = "任务已取消") -> None:
        super().__init__(reason)
        self.reason = reason


class NeverCancel(CancellationTokenPort):
    """测试或无人值守场景下的空实现。"""

    def is_cancelled(self) -> bool:
        return False

    def cancel(self) -> None:
        pass

    def reset(self) -> None:
        pass
