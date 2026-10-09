# -*- coding: utf-8 -*-
"""把"这个包出自哪次提交"钉成一份随包走的 JSON（打包设计稿 §5 M4 的补项）。

为什么需要它：一次出包要过 PyInstaller、electron-builder、压 zip 三道，产物落在
`dist\\app\\`，而仓库接着往前走。几天后"1.0.9 那个包不对"这种话回来时，
手上只有一个 exe —— 没有 commit 号就分不清它带没带上某次修复，而 `-SkipKernel`
用旧内核打出来的包**从文件本身完全看不出来**（这条坑在设计稿 §5 M3 记过）。

写它的时机是出包第一步、动任何产物之前：那时候工作树还没被构建改过，`dirty`
这一项才有意义（构建过程本身会往 `dist\\`、`ui\\dist\\` 写东西，那些都被 .gitignore
挡着，不会污染判定）。

`--out` 而不是写死路径：同一份内容要放两处（进包的 `resources-stage\\` 与放在产物
旁边的 `dist\\app\\`），由 `build_release.ps1` 决定拷到哪，这里只管生成。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent

# CI 上真正有意义的四个标识：run_id 能点回那次工作流，run_attempt 分辨重跑，
# ref_name 在 tag 上就是版本号（与 pyproject 的一致性由 tests.yml 校验）。
CI_KEYS = ("GITHUB_SHA", "GITHUB_REF", "GITHUB_REF_NAME", "GITHUB_RUN_ID",
           "GITHUB_RUN_ATTEMPT", "GITHUB_ACTOR", "CI")


def git(*args: str) -> Optional[str]:
    """跑一条 git 命令，拿不到就返回 None（源码包被人手工下载下来时就是这种）。"""
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def git_lines(*args: str) -> List[str]:
    out = git(*args)
    return [line for line in (out or "").splitlines() if line.strip()]


def source_version() -> str:
    """版本真源在 pyproject.toml（与 packaging/sync_version.py 同一处读法）。"""
    with (ROOT / "pyproject.toml").open("rb") as fh:
        return str(tomllib.load(fh)["project"]["version"])


def collect() -> Dict[str, object]:
    commit = git("rev-parse", "HEAD") or ""
    pending = git_lines("status", "--porcelain")
    ci = {key: os.environ[key] for key in CI_KEYS if os.environ.get(key)}
    # CI 上 checkout tag 是分离头指针，`--abbrev-ref HEAD` 只会回 "HEAD"；
    # 那种时候 GITHUB_REF_NAME（tag 名或分支名）才是人要看的那一个。
    branch = git("rev-parse", "--abbrev-ref", "HEAD") or ""
    if branch in ("", "HEAD"):
        branch = ci.get("GITHUB_REF_NAME") or branch
    return {
        "version": source_version(),
        "commit": commit,
        "commit_short": commit[:7],
        "branch": branch,
        # 未提交的改动进包 = 这个包在别处复现不出来，必须看得见
        "dirty_files": len(pending),
        "dirty": bool(pending),
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "tool": {
            "python": sys.version.split()[0],
            "platform": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
        },
        # 本地跑时这个键是空字典：一眼分得清"谁打的包"
        "ci": ci,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="生成出包溯源文件")
    parser.add_argument("--out", required=True, help="写到哪里（父目录不存在就建）")
    parser.add_argument("--print", action="store_true", dest="show",
                        help="顺手打到 stdout，出包日志里直接看得见")
    args = parser.parse_args()

    info = collect()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    if args.show:
        print(json.dumps(info, ensure_ascii=False))
    print(f"  溯源已写入 {out}：commit={info['commit_short'] or '未知'} "
          f"分支={info['branch'] or '未知'} 未提交改动={info['dirty']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
