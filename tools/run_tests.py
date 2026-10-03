# -*- coding: utf-8 -*-
"""
批量跑 tools/test_*.py 的入口。

每个套件都是独立脚本（自带 main、自己 sys.exit），所以这里逐个起子进程跑，
再把各家的「通过/失败」汇总成一张表。这样做的原因：

- 单跑某个套件仍然可以 `python tools/test_storage.py`，不改变既有用法；
- 子进程互相隔离，某个套件崩了不会把整批拖下水；
- CI 里只要一条命令就能全跑，并靠退出码判断红绿。

用法：
    python tools/run_tests.py                 # 全部套件
    python tools/run_tests.py storage server  # 只跑名字里带这些关键词的
    python tools/run_tests.py --skip-node     # 跳过依赖 node/Electron 的套件

注意：`test_ui_e2e.py` 会真起 Electron，耗时且需要图形环境；只想验证内核时
用 `--skip-node`，或单独带 `--skip-browser` 跑它。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"

# 需要 node / Electron 的套件：--skip-node 时跳过。名字与 test_*.py 对应。
NODE_SUITES = {
    "test_data_root.py",
    "test_kernel_launch.py",
    "test_packaging.py",
    "test_preview.py",
    "test_protocol_guard.py",
    "test_updater.py",
    "test_ui_e2e.py",
    "test_ui_style.py",
}

# 从各套件的收尾行里抠出通过/失败数，兼容三种写法：
#   「结果：通过 84，失败 0」/「结果：通过 84 项，失败 0 项」/「结果：13 项通过，0 项失败」
_PASS_PATTERNS = (
    re.compile(r"通过\s*(\d+)\s*项?[，,].*?失败\s*(\d+)\s*项?"),
    re.compile(r"(\d+)\s*项通过[，,].*?(\d+)\s*项失败"),
)


def _parse_counts(output: str) -> Optional[Tuple[int, int]]:
    for pattern in _PASS_PATTERNS:
        matches = pattern.findall(output)
        if matches:
            passed, failed = matches[-1]
            return int(passed), int(failed)
    return None


def _discover(keywords: List[str]) -> List[Path]:
    suites = sorted(TOOLS.glob("test_*.py"))
    if keywords:
        suites = [s for s in suites if any(k in s.name for k in keywords)]
    return suites


def main() -> int:
    parser = argparse.ArgumentParser(description="批量运行 tools/test_*.py")
    parser.add_argument("keywords", nargs="*", help="只跑文件名包含这些关键词的套件")
    parser.add_argument("--skip-node", action="store_true",
                        help="跳过依赖 node/Electron 的套件")
    args = parser.parse_args()

    # 回放失败套件的输出时，里面可能有本控制台编码装不下的字符（GBK 控制台
    # 遇到生僻字/替换符会直接抛 UnicodeEncodeError，把整批汇总带走）。降级替换，
    # 别让"打印一行日志"把测试跑挂。
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:  # noqa: BLE001 - 老解释器没有 reconfigure 就算了
        pass

    suites = _discover(args.keywords)
    if args.skip_node:
        suites = [s for s in suites if s.name not in NODE_SUITES]
    if not suites:
        print("没有匹配到任何测试套件")
        return 1

    total_pass = total_fail = 0
    failed_suites: List[str] = []
    print("=" * 64)
    print(f"批量测试：{len(suites)} 个套件（解释器：{sys.executable}）")
    print("=" * 64)

    # 子进程一律按 UTF-8 输出。默认在中文 Windows 上它们会按 cp936 写管道，
    # 而这里按 UTF-8 解，于是收尾行「结果：通过 N，失败 M」整个变成乱码、
    # 一条都解析不出来 —— 之前每个套件都被记成「0 项通过」却仍显示 OK，
    # 汇总恒为 0/0，整套聚合等于空转。
    child_env = dict(os.environ)
    child_env["PYTHONUTF8"] = "1"
    child_env.setdefault("PYTHONIOENCODING", "utf-8")

    for suite in suites:
        proc = subprocess.run(
            [sys.executable, str(suite)],
            cwd=str(ROOT),
            env=child_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        counts = _parse_counts(output)
        if counts:
            passed, failed = counts
            total_pass += passed
            total_fail += failed
            detail = f"通过 {passed} / 失败 {failed}"
        else:
            # 认不出结果行不能算绿：某个套件改了收尾格式，就会静默变成「0 项通过」
            # 却仍显示 OK —— 看着全绿，其实什么都没验。按失败处理，逼着收尾行
            # 保持 _PASS_PATTERNS 能解析的形状。
            passed = failed = 0
            detail = "未识别到结果行（按失败处理）"

        ok = proc.returncode == 0 and failed == 0 and counts is not None
        if not ok:
            failed_suites.append(suite.name)
        print(f"  [{'OK ' if ok else 'FAIL'}] {suite.name:<28} {detail}"
              f"  (exit={proc.returncode})")
        if not ok:
            # 只回放失败套件的最后几行，避免整批输出太长
            tail = [ln for ln in output.splitlines() if ln.strip()][-6:]
            for line in tail:
                print(f"        | {line}")

    print("=" * 64)
    print(f"汇总：通过 {total_pass}，失败 {total_fail}，"
          f"红 {len(failed_suites)}/{len(suites)} 个套件")
    if failed_suites:
        print("失败套件：" + "，".join(failed_suites))
    print("=" * 64)
    return 1 if failed_suites else 0


if __name__ == "__main__":
    sys.exit(main())
