# -*- coding: utf-8 -*-
"""测试套件的公共计数与收尾。

各 `tools/test_*.py` 原先自己抄一份 `check()`、计数全局和收尾打印，实测有 6 种
变体、4 种收尾文案，聚合器 `tools/run_tests.py` 只能靠正则兼容其中三种。
这里把它收成一处：逐项标记、跳过语义、收尾行与退出码都只有一个来源。

命名约束：`run_tests.py` 用 `TOOLS.glob("test_*.py")` 发现套件，
`testkit.py` 第 5 个字符是 `k` 不是 `_`，不会匹配，因此不会被当成第 22 个套件。
反过来，任何 `test_*.py` 形状的新文件都会被收进套件列表。

计数是模块级状态：21 个套件都是平铺脚本、没有并发，不做类实例化。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import NoReturn

passed = 0
failed = 0
skipped = 0
failed_names: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    """记一项检查。失败时把名字收进 `failed_names`，供收尾逐行列出。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [OK]   {name}")
    else:
        failed += 1
        failed_names.append(name)
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def skip(name: str, reason: str = "") -> None:
    """数据不在场时的显式跳过：计入跳过数，不计入通过。"""
    global skipped
    skipped += 1
    print(f"  [跳过] {name}" + (f"：{reason}" if reason else ""))


def section(title: str) -> None:
    """打印分节标题。编号与文案由调用方原样给出，不参与计数。"""
    print(f"\n{title}")


def find_spellcheck_shells(root: Path) -> list[Path]:
    """返回 `root` 一级子目录下遗留的拼写检查空树。

    Chromium 在 Windows 上可能按进程 CWD 落下
    `<随机目录>/Microsoft/Spelling/neutral`。只查一级子目录，避免递归扫
    `node_modules` 与 `.venv`；只把整棵树都没有文件的目录认作空壳。
    """
    found: list[Path] = []
    try:
        children = list(Path(root).iterdir())
    except OSError:
        return found

    for child in children:
        if not child.is_dir():
            continue
        candidates = [child / "Microsoft" / "Spelling" / "neutral"]
        if child.name.casefold() == "microsoft":
            candidates.append(child / "Spelling" / "neutral")
        for target in candidates:
            try:
                if target.is_dir() and not any(path.is_file() for path in target.rglob("*")):
                    found.append(target)
            except OSError:
                continue
    return sorted(set(found))


def summary() -> int:
    """打印唯一规范收尾行并返回退出码。有失败时逐行列失败名。"""
    print("\n" + "=" * 60)
    line = f"结果：通过 {passed}，失败 {failed}"
    if skipped:
        line += f"，跳过 {skipped}"
    print(line)
    if failed_names:
        for name in failed_names:
            print(f"  - {name}")
    print("=" * 60)
    return 0 if failed == 0 else 1


def finish() -> NoReturn:
    """套件末尾用：打印收尾行并带着退出码结束进程。"""
    sys.exit(summary())


def unavailable(reason: str) -> NoReturn:
    """环境不具备（缺 node、被测模块缺失）时用：原因加失败收尾，退出 1。

    今天这些分支有的打印一行说明就 `return 0`，聚合器却按「认不出结果行」
    判红，两边不一致。这里统一成失败，要整套跳过请用 `run_tests.py --skip-node`。
    """
    global failed
    print(reason)
    failed += 1
    finish()


def abort(reason: str) -> NoReturn:
    """中途无法继续时用：打印中止原因，按一项失败收尾并退出 1。"""
    global failed
    print(f"\n[中止] {reason}")
    failed += 1
    finish()
