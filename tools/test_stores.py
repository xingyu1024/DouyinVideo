# -*- coding: utf-8 -*-
"""前端 store 源码守卫：把「重连放弃后用户有路回来」这类关键行为钉住。

为什么需要它：stores/task.js 的重连、stores/session.js 的聚焦复位都在
Electron 主进程之外，纯 Python 套件只能读源码断言。真跑行为的部分归
test_ui_e2e（需要图形环境），这里守的是**结构性前提**——重建 UI 或重构
store 时，如果断线放弃这条路被写丢，CI 能立刻指出来，而不是等真机时才发现
界面永久停在「内核未连接」。

运行：.venv/Scripts/python.exe tools/test_stores.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.testkit import check, finish, section  # noqa: E402

TASK_JS = (ROOT / "ui" / "src" / "stores" / "task.js").read_text(encoding="utf-8")
SESSION_JS = (ROOT / "ui" / "src" / "stores" / "session.js").read_text(encoding="utf-8")
AUTHOR_LIST_VUE = (ROOT / "ui" / "src" / "views" / "AuthorListView.vue").read_text(
    encoding="utf-8"
)


def scenario_reconnect_guard() -> None:
    """断线重连必须有「到顶放弃」与「聚焦复位再试」两条路。"""
    section("[1] SSE 重连：放弃上限与聚焦复位")
    check("task.js 定义了重连上限（RECONNECT_MAX_ATTEMPTS）",
          "RECONNECT_MAX_ATTEMPTS" in TASK_JS)
    check("scheduleReconnect 检查上限后退出",
          bool(re.search(r"function scheduleReconnect\(\)[\s\S]{0,200}"
                         r"RECONNECT_MAX_ATTEMPTS", TASK_JS)))
    check("task.js 导出 resetReconnect", "export function resetReconnect" in TASK_JS)
    check("session.js 引入 resetReconnect", "resetReconnect" in SESSION_JS)
    check("session.js 在窗口 focus 时触发复位重试",
          bool(re.search(r"addEventListener\(\s*[\"']focus[\"']", SESSION_JS)))
    check("resetReconnect 在连接健康时不触发重连",
          bool(re.search(r"export function resetReconnect\(\)\s*\{[^}]*"
                         r"if \(session_\.connected\) return;", TASK_JS)))


def scenario_log_buffer() -> None:
    """日志批量入队 + markRaw 的两条既有约定也不能丢。"""
    section("[2] 日志批量入队与 markRaw")
    check("日志缓冲有批量间隔（LOG_FLUSH_MS）", "LOG_FLUSH_MS" in TASK_JS)
    check("日志行用 markRaw 包裹（避免深层响应式代理）",
          bool(re.search(r"logBuffer\.push\(markRaw\(entry\)\)", TASK_JS)))
    check("清空日志时连缓冲一起清", bool(re.search(
        r"export function clearLogs\(\)\s*\{[\s\S]*?logBuffer = \[\]", TASK_JS)))


def scenario_author_collect_queue() -> None:
    """行内「采集这一位」必须能在有任务运行时排进队列，而不是被前端挡住。"""
    section("[3] 主页清单：单个主播采集可排队")
    check("collect 不再因 task.running 提前返回",
          not re.search(
              r"async function collect\(row\)[\s\S]{0,180}?if \(task\.running\) return;",
              AUTHOR_LIST_VUE,
          ))
    check("行内采集按钮不再随任务运行禁用",
          not re.search(r'"row-collect"\s*,\s*task\.running', AUTHOR_LIST_VUE))
    check("排队任务带主播昵称标签",
          "采集 ${row.nickname" in AUTHOR_LIST_VUE)


if __name__ == "__main__":
    print("=" * 60)
    print("前端 store 源码守卫（不依赖 node 与 Electron）")
    print("=" * 60)
    scenario_reconnect_guard()
    scenario_log_buffer()
    scenario_author_collect_queue()
    finish()
