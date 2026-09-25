# -*- coding: utf-8 -*-
"""版本号单源同步（打包设计稿 §5 M5）。

    python packaging/sync_version.py           # 把 pyproject.toml 的版本刷到派生文件
    python packaging/sync_version.py --check    # 只比对，漂了退出码 1（测试/CI 用）

为什么需要它：一次发版要动三个地方 —— 内核自报版本、Electron 的
`app.getVersion()`、electron-builder 拼产物名用的 `${version}`。手工改必然漏，
而"安装包叫 1.0.1、界面里显示 1.0.0"这种错，用户只会理解成程序坏了。
所以真源只认 `pyproject.toml`，其余两处由这里生成。

替换是**定点正则**而不是 JSON 重序列化：`ConvertTo-Json` / `json.dump` 都会顺手
把整个文件的缩进和键序改掉，一次版本同步顶着一屏无关 diff。
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "pyproject.toml"

# 派生目标 -> 定位版本那一行的正则。命名组 pre/ver/post 是有讲究的：
# ver 用来读当前值，sub 时用 \g<pre>/<post> 原样回填，只有中间的版本号被换掉。
TARGETS: dict[Path, re.Pattern[str]] = {
    ROOT / "ui" / "package.json": re.compile(
        r'(?m)^(?P<pre>\s*"version"\s*:\s*")(?P<ver>[^"]*)(?P<post>",)'
    ),
    ROOT / "core" / "version.py": re.compile(
        r'(?m)^(?P<pre>APP_VERSION\s*=\s*")(?P<ver>[^"]*)(?P<post>")'
    ),
}


def source_version() -> str:
    with SOURCE.open("rb") as fh:
        return tomllib.load(fh)["project"]["version"]


def current_in(path: Path, pattern: re.Pattern[str]) -> str:
    matches = list(pattern.finditer(path.read_text(encoding="utf-8")))
    if len(matches) != 1:
        raise SystemExit(
            f"{path.relative_to(ROOT)} 里版本行命中 {len(matches)} 处（应为 1 处），"
            "说明正则失效或文件被改出了第二个版本号 —— 看 packaging/sync_version.py"
        )
    return matches[0].group("ver")


def sync(write: bool = True) -> int:
    """把版本源刷到派生文件，返回不一致（或被刷掉）的处数。write=False 只报告。"""
    version = source_version()
    drift = 0
    for path, pattern in TARGETS.items():
        rel = path.relative_to(ROOT).as_posix()
        have = current_in(path, pattern)
        if have == version:
            print(f"  一致  {rel}  {have}")
            continue
        drift += 1
        if not write:
            print(f"  漂了  {rel}  {have} != {version}（--check 不写文件）")
            continue
        text = path.read_text(encoding="utf-8")
        path.write_text(
            pattern.sub(rf"\g<pre>{version}\g<post>", text, count=1), encoding="utf-8"
        )
        print(f"  已刷  {rel}  {have} -> {version}")
    print(f"版本源 pyproject.toml = {version}，派生文件不一致 {drift} 处")
    return drift


if __name__ == "__main__":
    check_only = "--check" in sys.argv[1:]
    if not check_only:
        sync(write=True)
        sys.exit(0)     # 同步模式下"刷了几处"是常态，不是失败；只有比对模式才用退出码表达漂移
    sys.exit(1 if sync(write=False) else 0)
