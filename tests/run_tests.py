# -*- coding: utf-8 -*-
"""
批量跑 tests/test_*.py 的入口。

每个套件都是独立脚本（自带 main、自己 sys.exit），所以这里逐个起子进程跑，
再把各家的「通过/失败」汇总成一张表。这样做的原因：

- 单跑某个套件仍然可以 `python tests/test_storage.py`，不改变既有用法；
- 子进程互相隔离，某个套件崩了不会把整批拖下水；
- CI 里只要一条命令就能全跑，并靠退出码判断红绿。

用法：
    python tests/run_tests.py                 # 全部套件
    python tests/run_tests.py storage server  # 只跑名字里带这些关键词的
    python tests/run_tests.py --skip-node     # 跳过所有要 node 的套件（CI 用）
    python tests/run_tests.py --skip-electron # 只跳过真起 Electron 的两个（剩 22 个）
    python tests/run_tests.py --jobs 4        # 并行跑（默认串行）

两个"跳过"开关的区别（**别把 NODE_SUITES 拆掉**）：
- `--skip-node` 跳过全部 8 个要 node 的套件，是干净检出/CI 上的那条线；
- `--skip-electron` 只跳过**真会拉起 electron.exe** 的两个（协议守卫、界面 e2e）。
  另外 6 个（data_root / kernel_launch / packaging / preview / updater / ui_style）
  只用 `node` 读源码文件，不碰 node_modules、不开窗口，所以 CI 上跑得动 ——
  它们守的是出包契约、版本单源、PS1 的 BOM、数据根判定、更新器分档、预览口径
  与样式守卫，过去因为跟 Electron 混在一档而完全没进 CI。

两个口径（都是本机实测，别拿一个当另一个用）：
- 本机全量 24 套（2026-11-22 起，新增 `test_fix_author_217.py` 后；此前 23 套），
  沙箱数据根下全绿；
- CI 基线 = `--skip-electron` 的 22 套 —— 那两套要图形环境，还要一个干净的
  DY_DATA_ROOT，在 runner 上跑不稳，所以 CI 覆盖不到它们。README 与工作流里
  写的数要对得上哪一条命令，不能把 24 套的数贴在 CI 那行下面。

**具体项数只在 `docs/testing.md` 维护一份**（README、`docs/ci-release.md`、本文件都别再抄第二遍，
抄了就会像 2026-11-21 之前那样跟着套件数量一起烂掉）。

收尾行的「跳过」也汇总（来自 testkit.skip()，数据不在场时的显式跳过）：
只数到就显示，不影响红绿 —— 但它必须显示，否则"通过 209"里混着 2 项没验，
看的人以为全覆盖了。

注意：`test_ui_e2e.py` 会真起 Electron，耗时且需要图形环境。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent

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

# 上面 8 个里**真正会拉起 electron.exe** 的只有这两个（其余只调 node 跑纯函数）。
# `--skip-electron` 按这一档排除，好让 CI 能收下另外 6 个。
ELECTRON_SUITES = {
    "test_protocol_guard.py",
    "test_ui_e2e.py",
}

# 内核侧套件在 import 阶段就要这些包；缺了的话每个套件都直接退出，
# 聚合器只能看到一堆认不出收尾行的输出（见 _preflight_warning）。
_RUNTIME_IMPORTS = "import requests, playwright, rich"

# 从各套件的收尾行里抠出通过/失败数，兼容三种写法：
#   「结果：通过 84，失败 0」/「结果：通过 84 项，失败 0 项」/「结果：13 项通过，0 项失败」
_PASS_PATTERNS = (
    re.compile(r"通过\s*(\d+)\s*项?[，,].*?失败\s*(\d+)\s*项?"),
    re.compile(r"(\d+)\s*项通过[，,].*?(\d+)\s*项失败"),
)

# 「跳过」是可选的第三项（testkit.skip() 打的）：数据不在场时套件会明说"这项没验"。
# 这里要把它汇总出来，否则一个套件跳了 20 项、汇总仍显示「通过 187」，
# 看的人以为覆盖了。
_SKIP_RE = re.compile(r"跳过\s*(\d+)")


def _parse_counts(output: str) -> Optional[Tuple[int, int]]:
    for pattern in _PASS_PATTERNS:
        matches = pattern.findall(output)
        if matches:
            passed, failed = matches[-1]
            return int(passed), int(failed)
    return None


def _parse_skips(output: str) -> int:
    """只从收尾那一行读：日志样本里也会出现「跳过 5」，按全文搜会凭空多出几十项。"""
    for line in reversed(output.splitlines()):
        if "通过" in line and "失败" in line:
            match = _SKIP_RE.search(line)
            return int(match.group(1)) if match else 0
    return 0


def _discover(keywords: List[str]) -> List[Path]:
    suites = sorted(TESTS.glob("test_*.py"))
    if keywords:
        suites = [s for s in suites if any(k in s.name for k in keywords)]
    return suites


def _preflight_warning(python: str) -> Optional[str]:
    """起跑前确认这个解释器装没装内核依赖，装了返回 None。

    真实现场：PATH 上的裸 `python` 是系统解释器（没装 requests / playwright），
    于是每个套件都在 import 阶段就退出、一个字的结果行都打不出来，而聚合器只能
    把这种情况记成「未识别到结果行（按失败处理）」—— 报错方向完全指错了：
    看着像"套件改坏了收尾格式"，其实是"你用错解释器了"。
    这里提前探一次，把真正的原因摆在最前面（不中止，照旧把整套跑完）。
    """
    try:
        proc = subprocess.run(
            [python, "-c", _RUNTIME_IMPORTS],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
    except Exception as exc:  # noqa: BLE001 - 探不出来不该拦住测试
        return f"依赖预检没能执行：{exc}"
    if proc.returncode == 0:
        return None
    detail = (proc.stderr or proc.stdout or "").strip().splitlines()
    reason = detail[-1] if detail else "未知错误"
    venv = ROOT / ".venv" / "Scripts" / "python.exe"
    return (
        f"当前解释器缺内核依赖：{reason}\n"
        f"    解释器：{python}\n"
        f"    项目虚拟环境：{venv}"
        f"（存在：{'是' if venv.exists() else '否'}）\n"
        f"    改法：用 `{venv} tests/run_tests.py`，或先激活 .venv；"
        f"也可以设 DY_PYTHON 指定解释器。\n"
        f"    （下面这些失败多半都是这一个原因，不是套件坏了）"
    )


def _run_suite(python: str, suite: Path, env: Dict[str, str],
               coverage: bool = False) -> Dict[str, object]:
    started = time.time()
    command = [python, str(suite)]
    if coverage:
        command = [python, "-m", "coverage", "run", "--parallel-mode",
                   "--source=core,adapters", str(suite)]
    proc = subprocess.run(
        command,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return {
        "returncode": proc.returncode,
        "output": (proc.stdout or "") + (proc.stderr or ""),
        "elapsed": time.time() - started,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="批量运行 tests/test_*.py")
    parser.add_argument("keywords", nargs="*", help="只跑文件名包含这些关键词的套件")
    parser.add_argument("--skip-node", action="store_true",
                        help="跳过所有依赖 node 的套件")
    parser.add_argument("--skip-electron", action="store_true",
                        help="只跳过真起 Electron 的套件（2 个，剩下 22 个）")
    parser.add_argument("--jobs", type=int, default=1,
                        help="并行跑几个套件，默认 1（串行）。各套件互相隔离，"
                             "但会一起抢 CPU 与磁盘，按机器情况调。")
    parser.add_argument("--json-summary", action="store_true",
                        help="在汇总末尾输出一行 JSON（供文档/CI 生成项数表）")
    parser.add_argument("--coverage", action="store_true",
                        help="让每个套件在 coverage run 下执行（需已安装 coverage；"
                             "之后运行 coverage combine 再 report）")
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
    if args.skip_electron:
        suites = [s for s in suites if s.name not in ELECTRON_SUITES]
    if not suites:
        print("没有匹配到任何测试套件")
        return 1

    jobs = max(1, int(args.jobs))

    total_pass = total_fail = total_skip = 0
    failed_suites: List[str] = []
    slowest: List[Tuple[float, str]] = []
    json_rows: List[Dict[str, object]] = []
    print("=" * 64)
    print(f"批量测试：{len(suites)} 个套件（解释器：{sys.executable}）")
    if jobs > 1:
        print(f"并行度：{jobs}")
    print("=" * 64)

    warning = _preflight_warning(sys.executable)
    if warning:
        print("!! 依赖预检未通过")
        print(f"    {warning}")
        print("=" * 64)

    # 子进程一律按 UTF-8 输出。默认在中文 Windows 上它们会按 cp936 写管道，
    # 而这里按 UTF-8 解，于是收尾行「结果：通过 N，失败 M」整个变成乱码、
    # 一条都解析不出来 —— 之前每个套件都被记成「0 项通过」却仍显示 OK，
    # 汇总恒为 0/0，整套聚合等于空转。
    child_env = dict(os.environ)
    child_env["PYTHONUTF8"] = "1"
    child_env.setdefault("PYTHONIOENCODING", "utf-8")

    started_all = time.time()
    runs: Dict[str, Dict[str, object]] = {}
    if jobs > 1:
        with ThreadPoolExecutor(max_workers=jobs, thread_name_prefix="suite") as pool:
            futures = {pool.submit(_run_suite, sys.executable, suite, child_env,
                                   args.coverage): suite
                       for suite in suites}
            for future in as_completed(futures):
                suite = futures[future]
                try:
                    runs[suite.name] = future.result()
                except Exception as exc:  # noqa: BLE001 - 单个套件起不来不该带走整批
                    runs[suite.name] = {"returncode": -1, "output": str(exc),
                                        "elapsed": 0.0}
    else:
        for suite in suites:
            runs[suite.name] = _run_suite(sys.executable, suite, child_env,
                                          args.coverage)

    # 输出按套件顺序，与串行时逐行一致（并行也不打乱可读性）
    for suite in suites:
        run = runs.get(suite.name) or {"returncode": -1, "output": "", "elapsed": 0.0}
        returncode = int(run["returncode"])           # type: ignore[arg-type]
        output = str(run["output"])
        elapsed = float(run["elapsed"])               # type: ignore[arg-type]
        slowest.append((elapsed, suite.name))

        counts = _parse_counts(output)
        skipped = _parse_skips(output)
        if counts:
            passed, failed = counts
            total_pass += passed
            total_fail += failed
            total_skip += skipped
            detail = f"通过 {passed} / 失败 {failed}"
            if skipped:
                detail += f" / 跳过 {skipped}"
        else:
            # 认不出结果行不能算绿：某个套件改了收尾格式，就会静默变成「0 项通过」
            # 却仍显示 OK —— 看着全绿，其实什么都没验。按失败处理，逼着收尾行
            # 保持 _PASS_PATTERNS 能解析的形状。
            passed = failed = 0
            detail = "未识别到结果行（按失败处理）"

        ok = returncode == 0 and failed == 0 and counts is not None
        json_rows.append({
            "suite": suite.name, "passed": passed, "failed": failed,
            "skipped": skipped, "ok": ok, "elapsed": round(elapsed, 2),
            "returncode": returncode,
        })
        if not ok:
            failed_suites.append(suite.name)
        print(f"  [{'OK ' if ok else 'FAIL'}] {suite.name:<28} {detail}"
              f"  ({elapsed:5.1f}s, exit={returncode})")
        if not ok:
            # 回放失败套件的**证据**，而不是只给它最后几行。
            # 实测踩过：`test_ui_e2e` 偶发崩在一次 evaluate 上，整套提前收尾，
            # 而 `[FAIL] xxx` 那几行早被"最后 6 行"的 traceback 挤出窗口 ——
            # 于是汇总只说"红 1 个套件"，到底哪一项红要靠单独重跑猜。
            # 这里优先把 `[FAIL]` 行全捞出来（它们是套件自己的结论），再补结尾几行
            # （异常与 traceback 在那儿）。去重保序，正常失败时不会翻倍。
            lines = [ln for ln in output.splitlines() if ln.strip()]
            fails = [ln for ln in lines if "[FAIL]" in ln]
            picked = fails + lines[-6:]
            seen = set()
            for line in picked:
                if line in seen:
                    continue
                seen.add(line)
                print(f"        | {line}")

    total_elapsed = time.time() - started_all
    print("=" * 64)
    print(f"汇总：通过 {total_pass}，失败 {total_fail}"
          + (f"，跳过 {total_skip}" if total_skip else "")
          + f"，红 {len(failed_suites)}/{len(suites)} 个套件")
    # 耗时按倒序给前三：想知道"从哪儿省时间"就看这三行，不必自己掐表
    ranked = sorted(slowest, reverse=True)[:3]
    if ranked:
        print("最慢：" + "，".join(f"{name} {elapsed:.1f}s" for elapsed, name in ranked))
    print(f"总耗时：{total_elapsed:.1f}s")
    if failed_suites:
        print("失败套件：" + "，".join(failed_suites))
    print("=" * 64)
    if args.json_summary:
        import json as _json
        print("JSON_SUMMARY " + _json.dumps({
            "suites": json_rows,
            "total": {"passed": total_pass, "failed": total_fail,
                      "skipped": total_skip, "failed_suites": failed_suites},
        }, ensure_ascii=False))
    return 1 if failed_suites else 0


if __name__ == "__main__":
    sys.exit(main())
