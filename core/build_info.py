# -*- coding: utf-8 -*-
"""读回出包时钉下的溯源（`packaging/write_build_info.py` 写的那份 JSON）。

为什么放内核这边：包里的 `resources\\build-info.json` 只有内核能在启动时把它写进
日志首屏 —— 排查"这个包是哪次提交打的"时，人手里的东西就是那份日志，不是解包。

**源码态没有这个文件，这是预期**：返回空串、日志里那一行不写，而不是写一行
「构建：未知」让人以为打包版丢了溯源。找不到文件的三种情况（源码跑、老包、
手工 `yarn dist`）都归为"不知道"，不报错也不刷屏。

`DY_BUILD_INFO` 是给测试和非常规目录留的口子：显式指到某份 JSON 就按那份读。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from core.paths import IS_FROZEN

BUILD_INFO_NAME = "build-info.json"
BUILD_INFO_ENV = "DY_BUILD_INFO"


def candidate() -> Optional[Path]:
    """这份 JSON 应该在哪：环境变量优先，其次冻结态的 exe 上两级（resources\\）。"""
    override = os.environ.get(BUILD_INFO_ENV, "").strip()
    if override:
        return Path(override)
    if not IS_FROZEN:
        return None
    # 冻结内核在 resources\kernel\douyin-kernel.exe，extraResources 解在
    # resources\ 下，所以是 parent.parent。
    return Path(sys.executable).resolve().parent.parent / BUILD_INFO_NAME


def load() -> Optional[Dict[str, Any]]:
    """读不到（文件不在、不是 JSON、形状不对）一律返回 None。"""
    path = candidate()
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def describe() -> str:
    """一行话：版本 @ commit（分支、工作树、构建时间、谁打的）。源码态返回空串。"""
    info = load()
    if info is None:
        return ""
    commit = str(info.get("commit_short") or info.get("commit") or "") or "未知 commit"
    bits = []
    branch = str(info.get("branch") or "")
    if branch and branch != "HEAD":
        bits.append(f"分支 {branch}")
    if info.get("dirty"):
        count = info.get("dirty_files")
        bits.append(f"工作树有 {count} 处未提交改动" if count else "工作树不干净")
    built = str(info.get("built_at") or "")
    if built:
        bits.append(f"建于 {built}")
    ci = info.get("ci") if isinstance(info.get("ci"), dict) else {}
    run_id = str((ci or {}).get("GITHUB_RUN_ID") or "")
    bits.append(f"GitHub run {run_id}" if run_id else "本机构建")
    version = str(info.get("version") or "")
    head = f"{version} @ {commit}" if version else commit
    return f"{head}（{'，'.join(bits)}）"
