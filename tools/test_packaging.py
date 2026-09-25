# -*- coding: utf-8 -*-
"""出包契约测试：ui/electron-builder.yml + packaging/build_release.ps1（设计稿 M4）。

M4 的完整验收要一台干净 Windows 虚拟机，这里验不了；但**跨文件的约定**现在就能钉住：
builder 写到 `resources/kernel` 的目录名，必须等于外壳 `kernel-launch.js` 里拼的那个；
ps1 放的标记文件名，必须等于 `data-root.js` 判定用的那个。这类名字对不上时，
表现是"包能装、双击没反应"或"portable 版把配置写进 %APPDATA%"，
在真机上极难归因，所以宁可在这里红掉。

顺序契约同理：ps1 必须**先 PyInstaller 再 builder**、**先放标记再压 zip**——
M3 主体验收就被一份旧 dist 存货坑过（旧内核不认 M2b 的数据根锚点）。

运行：.venv/Scripts/python.exe tools/test_packaging.py
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YML = (ROOT / "ui" / "electron-builder.yml").read_text(encoding="utf-8")
PS1 = (ROOT / "packaging" / "build_release.ps1").read_text(encoding="utf-8")
NODE = shutil.which("node") or ""

PASSED = 0
FAILED = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if ok:
        PASSED += 1
        print(f"  [OK]   {name}")
    else:
        FAILED += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def block(text: str, key: str) -> str:
    """取出某个顶层键的正文（到下一个顶格键为止），用于按段判断而不是全文搜。"""
    m = re.search(rf"^{key}:\n((?:[ \t].*\n?)*)", text, re.M)
    return m.group(1) if m else ""


def read_js_export(module: Path, name: str):
    script = ("const m=require(process.argv[1]);"
              "process.stdout.write(JSON.stringify(m[process.argv[2]]));")
    proc = subprocess.run([NODE, "-e", script, str(module), name],
                          capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"node 报错：{proc.stderr.strip()[:300]}")
    return json.loads(proc.stdout)


def main() -> int:
    print("=" * 60)
    print("出包契约测试 electron-builder.yml / build_release.ps1")
    print("=" * 60)

    if not NODE:
        print("跳过：PATH 上没有 node。")
        return 0

    kernel_dir = read_js_export(ROOT / "ui" / "electron" / "kernel-launch.js", "KERNEL_DIR_NAME")
    kernel_exe = read_js_export(ROOT / "ui" / "electron" / "kernel-launch.js", "KERNEL_EXE_NAME")
    ui_dist = read_js_export(ROOT / "ui" / "electron" / "kernel-launch.js", "UI_DIST_DIR_NAME")
    marker = read_js_export(ROOT / "ui" / "electron" / "data-root.js", "MARKER_FILE")
    data_subdir = read_js_export(ROOT / "ui" / "electron" / "data-root.js", "DATA_SUBDIR")

    print("\n【1】asar 里只有外壳，前端与内核都解在外面")
    files = block(YML, "files")
    check("files 收 electron/**", "electron/**" in files, files.strip()[:200])
    check("files 不收 ui/dist（前端不进 asar，决策 D36）",
          "dist" not in files.replace("resources-stage", ""), files.strip()[:200])
    extra = block(YML, "extraResources")
    check(f"extraResources 解出 {kernel_dir}", f"to: {kernel_dir}" in extra, extra.strip()[:200])
    check(f"extraResources 解出 {ui_dist}", f"to: {ui_dist}" in extra, extra.strip()[:200])
    check("解包目标名与外壳拼的路径逐字一致（对不上就是双击没反应）",
          f"to: {kernel_dir}" in extra and f"to: {ui_dist}" in extra, extra.strip()[:160])
    check("r2 决定不打包浏览器：配置里没有 browsers/", "browsers" not in YML)
    check("冻结 exe 文件名与外壳期望一致", kernel_exe == "douyin-kernel.exe", kernel_exe)
    # 外壳的 require 名单里没有任何 npm 包（vue/naive-ui 是 vite 构建期依赖），
    # 不排除 node_modules 就会往 asar 里塞 61.8MB 纯死重（首版实测）。
    check("files 排除 node_modules（外壳零运行期 npm 依赖）",
          "!node_modules/**" in files, files.strip()[:200])

    print("\n【2】两个产物：NSIS 安装包 + dir 载荷，不用 builder 的 portable target")
    win = block(YML, "win")
    check("win.target 含 nsis", "nsis" in win, win.strip()[:200])
    check("win.target 含 dir（portable zip 由它压）", "dir" in win, win.strip()[:200])
    check("明确不用 builder 的 portable target",
          "portable" not in win, win.strip()[:200])
    nsis = block(YML, "nsis")
    check("perMachine: false（装到 %LOCALAPPDATA%，免管理员）",
          "perMachine: false" in nsis, nsis.strip()[:200])
    check("deleteAppDataOnUninstall: false（卸载不许碰用户数据）",
          "deleteAppDataOnUninstall: false" in nsis, nsis.strip()[:200])
    check("暂不签名：forceCodeSigning false", "forceCodeSigning: false" in YML)

    print("\n【3】build_release.ps1 的顺序契约")
    # 必须按**命令行**定位：这些词在头部注释里也出现，用普通 find 会量到注释。
    i_pyinstaller = PS1.find("-m PyInstaller")
    i_builder = PS1.find("yarn dist")
    i_stage = PS1.find('Copy-Item (Join-Path $KernelDir')
    i_marker = PS1.find(f'"{marker}"')
    i_zip = PS1.find("Compress-Archive")
    check("五个步骤都在", i_pyinstaller > 0 and i_builder > 0 and i_marker > 0
          and i_zip > 0 and i_stage > 0)
    check("先 PyInstaller 再 electron-builder（顺序反了包里就是旧内核）",
          i_pyinstaller < i_builder, f"{i_pyinstaller} vs {i_builder}")
    check("先摆 staging 再 builder", i_stage < i_builder, f"{i_stage} vs {i_builder}")
    check("先放标记再压 zip", 0 < i_marker < i_zip, f"{i_marker} vs {i_zip}")
    check(f"标记文件名 = data-root.js 的 MARKER_FILE（{marker}）",
          f'"{marker}"' in PS1, marker)
    check("暂存目录先删后拷，绝不复用存货",
          re.search(r"Remove-Item \$Stage", PS1) is not None)
    check("跳过重打时要确认 exe 真在（-SkipKernel 不能悄悄用旧包）",
          "douyin-kernel.exe" in PS1 and "SkipKernel" in PS1)
    check("凭据红线：载荷里出现 .db 就中止",
          "config.db" in PS1 and "throw" in PS1)
    check("portable zip 名字里带版本号", "portable.zip" in PS1 and "$Version" in PS1)
    check("解压后的 portable 目录名用 data-root 期望的那层（装完直接见 exe）",
          "DouyinVideo-$Version-portable" in PS1 and data_subdir)

    print("\n【4】spec 与忽略项")
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    check("dist/ 被忽略（产物不入库）", re.search(r"^dist/$", ignore, re.M) is not None)
    check("config.db 在忽略清单里", "config/config.db" in ignore)
    check("yarn.lock 例外保留（锁文件必须提交）", "!yarn.lock" in ignore)
    # 暂存目录是"整个载荷"的一份副本，几百 MB 且可能带着 db 文件，绝不能入库
    check("ui/resources-stage/ 被忽略（载荷副本 + 凭据风险）",
          re.search(r"^ui/resources-stage/$", ignore, re.M) is not None)

    # Windows PowerShell 5.1 读 .ps1 用的是**系统 ANSI 代码页**（这台机器是 GBK），
    # 只有开头带 UTF-8 BOM 才按 UTF-8 解。没 BOM 时中文注释里的字节会被拆成
    # 乱码引号，整份文件解析失败——报错还长在别的行上，完全看不出是编码问题。
    # 实测坑过一次：任何编辑器另存为"UTF-8 无 BOM"就复活。
    ps1_bytes = (ROOT / "packaging" / "build_release.ps1").read_bytes()
    check("build_release.ps1 带 UTF-8 BOM（否则 PowerShell 5.1 按 GBK 解，中文注释直接炸解析）",
          ps1_bytes.startswith(b"\xef\xbb\xbf"),
          "前 3 字节 " + ps1_bytes[:3].hex())

    # builder 必须是**声明出来的**依赖：ps1 走 `yarn dist`，靠 npx 现拉一个版本
    # 的话，本机 Node 版本一不合适就会在出包最后一步才炸。
    pkg = json.loads((ROOT / "ui" / "package.json").read_text(encoding="utf-8"))
    check("package.json 有 dist 脚本且真的调 electron-builder",
          "electron-builder" in pkg.get("scripts", {}).get("dist", ""),
          str(pkg.get("scripts", {}).get("dist")))
    check("electron-builder 是 devDependency",
          "electron-builder" in pkg.get("devDependencies", {}),
          str(pkg.get("devDependencies", {}).get("electron-builder")))
    check("ps1 用的就是 package.json 里那个脚本名",
          "yarn dist" in PS1 and "electron-builder" in pkg.get("scripts", {}).get("dist", ""))

    print("\n" + "=" * 60)
    print(f"结果：通过 {PASSED}，失败 {FAILED}")
    print("=" * 60)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
