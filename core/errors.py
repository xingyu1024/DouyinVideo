# -*- coding: utf-8 -*-
"""领域异常与错误日志文件。"""

from __future__ import annotations

import os
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class BaseError(ValueError):
    """所有业务异常的基类。"""


class NoneDataError(BaseError):
    """连续多次未采集到数据。上层可据此重试。"""


class TimeoutException(BaseError):
    """登录或人机验证超时。"""


class CancelledByUser(BaseError):
    """用户主动停止。"""


def format_error_report(
    error: Any,
    context: Optional[Dict[str, Any]] = None,
    include_traceback: bool = True,
) -> str:
    """
    生成一份「能直接看懂」的错误报告。

    除了异常本身，还带上任务上下文（模式、链接、线程数等）——排查线上问题时
    最缺的往往不是堆栈，而是「当时在干什么」。
    """
    lines: List[str] = []
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(error, BaseException):
        head = f"{type(error).__name__}: {error}"
    else:
        head = str(error)

    lines.append(f"[{stamp}] {head}")

    if context:
        for key, value in context.items():
            lines.append(f"    · {key}：{value}")

    if isinstance(error, BaseException) and include_traceback:
        text = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        if text.strip():
            lines.append("    ---- 调用栈 ----")
            lines.extend("    " + line.rstrip() for line in text.splitlines())
    return "\n".join(lines)


def write_error_log(
    error: Any,
    log_dir: str = "video/Log",
    context: Optional[Dict[str, Any]] = None,
) -> Path:
    """
    把异常写入当天日志文件，返回文件路径。

    兼容旧行为：调用方拿到返回值后自行决定是否打印。
    """
    directory = Path(log_dir)
    if not directory.is_absolute():
        directory = PROJECT_ROOT / log_dir
    directory.mkdir(parents=True, exist_ok=True)

    day = time.strftime("%Y-%m-%d")
    report = format_error_report(error, context)
    content = (
        "=" * 70 + "\n"
        + "运行出错\n"
        + "-" * 70 + "\n"
        + report + "\n"
        + "=" * 70 + "\n"
    )
    path = directory / f"{day}.log"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(content)
    return path
