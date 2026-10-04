# -*- coding: utf-8 -*-
"""
日志查看工具：把磁盘上的运行日志翻出来给人（和 AI）看。

    python tools/log_cli.py            最近一次运行的日志（末尾 200 行）
    python tools/log_cli.py show 500   最近一次运行的末尾 500 行
    python tools/log_cli.py list       列出所有日志文件
    python tools/log_cli.py last       只打印最近一次运行的日志路径
    python tools/log_cli.py today      今天的汇总日志
    python tools/log_cli.py errors     最近一次运行里的 WARN/ERROR 行
    python tools/log_cli.py find 关键词 在所有日志里搜索
    python tools/log_cli.py clean 7    删除 7 天前的运行日志
    python tools/log_cli.py open       用记事本打开最近一次运行的日志

也可以 `python main.py logs ...`（入口会转发到这里）。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.file_log import (  # noqa: E402
    clean_logs,
    latest_run_log,
    list_logs,
)
from core.paths import DATA_ROOT  # noqa: E402
from core.storage import get_db  # noqa: E402

RUN_PATTERN = re.compile(r"^\d{8}_\d{6}_")
LEVEL_PATTERN = re.compile(r"(DEBUG|INFO|WARN|ERROR)")


def _log_dir() -> str:
    try:
        return str(get_db().get_setting("log_dir") or "video/Log")
    except Exception:  # noqa: BLE001
        return "video/Log"


def _resolve_dir(log_dir: Optional[str]) -> Path:
    directory = Path(log_dir or _log_dir())
    if not directory.is_absolute():
        directory = DATA_ROOT / directory
    return directory


def _tail(path: Path, lines: int) -> List[str]:
    content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return content[-lines:] if lines > 0 else content


def _human_size(size: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f}{unit}"
        size /= 1024
    return f"{size:.0f}TB"


def _open_in_editor(path: Path) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
        print(f"已打开：{path}")
    except Exception as exc:  # noqa: BLE001
        print(f"打开失败：{exc}")


# ---------------- 子命令 ----------------


def cmd_list(args: argparse.Namespace) -> int:
    directory = _resolve_dir(args.dir)
    files = list_logs(str(directory))
    if not files:
        print(f"目录为空：{directory}")
        return 0
    print(f"日志目录：{directory}（共 {len(files)} 个）\n")
    for path in files[: args.limit]:
        stat = path.stat()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime))
        kind = "运行" if RUN_PATTERN.match(path.name) else "汇总"
        print(f"  [{kind}] {stamp}  {_human_size(stat.st_size):>7}  {path.name}")
    return 0


def cmd_last(args: argparse.Namespace) -> int:
    path = latest_run_log(str(_resolve_dir(args.dir)))
    if not path:
        print("还没有任何运行日志")
        return 1
    print(path)
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    directory = _resolve_dir(args.dir)
    path: Optional[Path]
    if args.file:
        path = Path(args.file)
        if not path.is_absolute():
            path = directory / args.file
    else:
        path = latest_run_log(str(directory))
    if not path or not path.exists():
        print(f"找不到日志：{args.file or '(最近一次运行)'}")
        return 1
    lines = _tail(path, args.lines)
    print(f"== {path} （共 {len(_tail(path, 0))} 行，显示末尾 {len(lines)} 行）==")
    print("\n".join(lines))
    return 0


def cmd_today(args: argparse.Namespace) -> int:
    directory = _resolve_dir(args.dir)
    path = directory / f"{time.strftime('%Y-%m-%d')}.log"
    if not path.exists():
        print(f"今天还没有日志：{path}")
        return 1
    lines = _tail(path, args.lines)
    print(f"== {path} （显示末尾 {len(lines)} 行）==")
    print("\n".join(lines))
    return 0


def cmd_errors(args: argparse.Namespace) -> int:
    directory = _resolve_dir(args.dir)
    files = list_logs(str(directory))[: args.files]
    if not files:
        print("还没有日志")
        return 1
    hit = False
    for path in files:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = LEVEL_PATTERN.search(line)
            if match and match.group(1) in ("WARN", "ERROR"):
                if not hit:
                    print(f"== {path} ==")
                print(line)
                hit = True
    if not hit:
        print("最近的运行日志里没有 WARN / ERROR")
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    directory = _resolve_dir(args.dir)
    files = list_logs(str(directory))
    keyword = args.keyword.lower()
    total = 0
    for path in files:
        matched = [
            line for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
            if keyword in line.lower()
        ]
        if matched:
            print(f"== {path} （{len(matched)} 处）==")
            print("\n".join(matched[: args.lines]))
            total += len(matched)
    if not total:
        print(f"没有找到包含「{args.keyword}」的日志行")
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    directory = _resolve_dir(args.dir)
    removed = clean_logs(args.days, str(directory))
    print(f"已删除 {removed} 个 {args.days} 天前的运行日志与按天汇总（目录：{directory}）")
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    path = latest_run_log(str(_resolve_dir(args.dir)))
    if not path:
        print("还没有任何运行日志")
        return 1
    _open_in_editor(path)
    return 0


# ---------------- 入口 ----------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="log_cli", description="运行日志查看与管理")
    parser.add_argument("command", nargs="?",
                        choices=("show", "list", "last", "today", "errors",
                                 "find", "clean", "open"),
                        help="默认 show（最近一次运行的日志）")
    parser.add_argument("target", nargs="*",
                        help="show 的日志文件名 / find 的关键词 / clean 的天数")
    parser.add_argument("--lines", type=int, default=200, help="显示行数，默认 200")
    parser.add_argument("--limit", type=int, default=30, help="list 最多显示多少个文件")
    parser.add_argument("--files", type=int, default=3, help="errors 扫描最近几个日志文件")
    parser.add_argument("--dir", help="日志目录（默认取数据库设置 log_dir）")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    command = args.command or "show"

    # 兼容位置参数写法：log_cli.py show 500 / find 关键词 / clean 7
    if command == "show" and args.target:
        first = args.target[0]
        if first.isdigit():
            args.lines = int(first)
            args.file = None
        else:
            args.file = first
    else:
        args.file = None
    if command == "find" and args.target:
        args.keyword = " ".join(args.target)
    if command == "clean" and args.target and args.target[0].isdigit():
        args.days = int(args.target[0])

    handlers = {
        "list": cmd_list,
        "last": cmd_last,
        "show": cmd_show,
        "today": cmd_today,
        "errors": cmd_errors,
        "find": cmd_find,
        "clean": cmd_clean,
        "open": cmd_open,
    }
    args.days = getattr(args, "days", 7)
    args.keyword = getattr(args, "keyword", "")
    return handlers[command](args)


if __name__ == "__main__":
    sys.exit(main())
