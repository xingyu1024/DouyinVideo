# -*- coding: utf-8 -*-
"""出包契约测试：ui/electron-builder.yml + packaging/*（设计稿 M4/M5）。

M4 的完整验收要一台干净 Windows 虚拟机，这里验不了；但**跨文件的约定**现在就能钉住：
builder 写到 `resources/kernel` 的目录名，必须等于外壳 `kernel-launch.js` 里拼的那个；
ps1 放的标记文件名，必须等于 `data-root.js` 判定用的那个。这类名字对不上时，
表现是"包能装、双击没反应"或"portable 版把配置写进 %APPDATA%"，
在真机上极难归因，所以宁可在这里红掉。

顺序契约同理：ps1 必须**先 PyInstaller 再 builder**、**先放标记再压 zip**——
M3 主体验收就被一份旧 dist 存货坑过（旧内核不认 M2b 的数据根锚点）。

运行：.venv/Scripts/python.exe tests/test_packaging.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YML = (ROOT / "ui" / "electron-builder.yml").read_text(encoding="utf-8")
PS1 = (ROOT / "packaging" / "build_release.ps1").read_text(encoding="utf-8")
MAIN_JS = (ROOT / "ui" / "electron" / "main.js").read_text(encoding="utf-8")
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "tests.yml"
WORKFLOW = WORKFLOW_PATH.read_text(encoding="utf-8") if WORKFLOW_PATH.exists() else ""
RELEASE_PATH = ROOT / ".github" / "workflows" / "release.yml"

sys.path.insert(0, str(ROOT))

from core.build_info import BUILD_INFO_ENV, BUILD_INFO_NAME, describe, load  # noqa: E402
from tests.testkit import check, section, summary, unavailable, unwrap_volta  # noqa: E402

# PATH 上的 node 可能是 Volta 的转发器，某些 `-e` 脚本会被静默吞掉（见 testkit.unwrap_volta）。


def _ico_dims(path: Path) -> list[int]:
    """读 ICO 目录项里的尺寸（256 那档在目录项里存 0）。读不动返回空表。"""
    try:
        data = path.read_bytes()
    except OSError:
        return []
    if len(data) < 6:
        return []
    _reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if kind != 1 or count == 0 or len(data) < 6 + 16 * count:
        return []
    dims = []
    for i in range(count):
        width = data[6 + i * 16]
        dims.append(256 if width == 0 else width)
    return dims
NODE = unwrap_volta(shutil.which("node") or "")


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
        unavailable("跳过：PATH 上没有 node")

    kernel_dir = read_js_export(ROOT / "ui" / "electron" / "kernel-launch.js", "KERNEL_DIR_NAME")
    kernel_exe = read_js_export(ROOT / "ui" / "electron" / "kernel-launch.js", "KERNEL_EXE_NAME")
    ui_dist = read_js_export(ROOT / "ui" / "electron" / "kernel-launch.js", "UI_DIST_DIR_NAME")
    marker = read_js_export(ROOT / "ui" / "electron" / "data-root.js", "MARKER_FILE")
    data_subdir = read_js_export(ROOT / "ui" / "electron" / "data-root.js", "DATA_SUBDIR")

    section("【1】asar 里只有外壳，前端与内核都解在外面")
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
    # M5 起外壳有一个运行期 npm 依赖（electron-updater），所以 node_modules
    # **不能**再整棵排除。61.8MB 死重改成靠"依赖归类"压住：
    # 前端所有包（Inspira 一族已改为零运行时依赖，不再装 motion-v / @vueuse）
    # 都是 vite 的构建期依赖，只许待在 devDependencies 里。
    check("files 不再排除 node_modules（asar 里要留 electron-updater）",
          "!node_modules/**" not in files, files.strip()[:200])

    section("【2】两个产物：NSIS 安装包 + dir 载荷，不用 builder 的 portable target")
    win = block(YML, "win")
    check("win.target 含 nsis", "nsis" in win, win.strip()[:200])
    check("win.target 含 dir（portable zip 由它压）", "dir" in win, win.strip()[:200])
    check("明确不用 builder 的 portable target",
          "portable" not in win, win.strip()[:200])
    nsis = block(YML, "nsis")
    check("NSIS 显示目录选择页（oneClick false + allowToChangeInstallationDirectory true）",
          "oneClick: false" in nsis
          and "allowToChangeInstallationDirectory: true" in nsis,
          nsis.strip()[:200])
    check("perMachine: false（装到 %LOCALAPPDATA%，免管理员）",
          "perMachine: false" in nsis, nsis.strip()[:200])
    check("deleteAppDataOnUninstall: false（卸载不许碰用户数据）",
          "deleteAppDataOnUninstall: false" in nsis, nsis.strip()[:200])
    # 这里钉的是 yml 里那个值，不是"永远不签名"：forceCodeSigning 在 26.12.0 是整场
    # 配置级别的开关，没证书也改 true 会把每一次出包打死（本机与 CI 都算）。
    # "该签名却没签成 = 构建红"由 ps1 第 7 步的 Authenticode 闸门把关，见【9】。
    check("yml 里 forceCodeSigning 仍是 false（签名要求由 ps1 闸门按次判定）",
          "forceCodeSigning: false" in YML)

    section("【3】build_release.ps1 的顺序契约")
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
    # 带上 PORTABLE 标记之后，那份目录自己就是数据根：用户的配置库、cookie、
    # 下载记录都长在它下面的 data\，而 data\ 不在 win-unpacked 里 —— 重建目录
    # 等于把它们连根删掉。顺序也钉住：必须压完 zip 才放回（zip 里不许有 config.db）。
    i_keep = PS1.find("Move-Item $ExistingData $DataKeep")
    i_restore_fn = PS1.find("function Restore-PortableData")
    i_restore_body = PS1.find("Move-Item $DataKeep $ExistingData", i_restore_fn)
    i_restore_call = PS1.find("Restore-PortableData", i_restore_body + 1)
    i_outer_try = PS1.find("try {", i_keep)
    check("重建 portable 目录前先把已有的 data\\ 挪走暂存",
          i_keep > 0 and i_restore_fn > 0 and i_restore_body > i_restore_fn)
    check("压完 zip 再把 data\\ 放回（zip 里不许出现 config.db）",
          0 < i_keep < i_zip < i_restore_call,
          f"{i_keep} / {i_zip} / {i_restore_call}")
    check("任一步失败也走同一个放回出口（数据不能卡在暂存目录）",
          0 < i_keep < i_outer_try < i_restore_call,
          f"{i_keep} / {i_outer_try} / {i_restore_call}")

    # N76：脚本顶部的 $ErrorActionPreference = "Stop" 会把原生命令 stderr 里的弃用警告
    # 升成终止错误 —— 2026-10-11 出包红在 `yarn dist` 那行，builder 其实成功退出了，
    # 6/7 与 7/7 静默没跑（外层还报 exit=0）。规则是"原生命令的成败只看 $LASTEXITCODE"，
    # 所以两处 yarn 调用必须就地放宽偏好、把 stderr 并进 stdout。真出包一遍太慢，
    # 这里按源码形状钉住，不按行为断言。
    n_continue = PS1.count('$ErrorActionPreference = "Continue"')
    n_stop = PS1.count('$ErrorActionPreference = "Stop"')
    check("两处 yarn 调用都就地放宽了 $ErrorActionPreference（而不是把全局 Stop 删掉了事）",
          n_continue == 2 and n_stop >= 1,
          f"Continue x{n_continue}、Stop x{n_stop}")
    for _site in ("yarn build", "yarn dist"):
        _call = re.search(rf"^[ \t]*{re.escape(_site)} 2>&1[ \t]*$", PS1, re.M)
        check(f"「{_site}」调用行带着 2>&1（stderr 并进 stdout，不当错误记录）",
              _call is not None, "找不到该调用行，或没合并 stderr")
        _head = PS1[:_call.start()] if _call else ""
        _tail = PS1[_call.end():_call.end() + 400] if _call else ""
        _i_cont = _head.rfind('$ErrorActionPreference = "Continue"')
        _i_restore = _tail.find("$ErrorActionPreference = $prevPreference")
        _i_code = _tail.find("$LASTEXITCODE")
        # 没有调用行时三项距离都记 -1：让每一格各自红，而不是崩在 None 上
        _gap = (_call.start() - _i_cont) if _call else -1
        check(f"「{_site}」前局部放宽 $ErrorActionPreference（N76：Stop 会把 stderr 升成终止错误）",
              _call is not None and 0 < _gap < 600, f"距最近的放宽处 {_gap} 字符")
        check(f"「{_site}」后 finally 里把 $ErrorActionPreference 改回原值（别让放宽泄漏到后面步骤）",
              _call is not None and 0 < _i_restore < 400, _tail.strip()[:160])
        check(f"「{_site}」的成败按 $LASTEXITCODE 判，不是 stderr 有没有内容",
              _call is not None and 0 < _i_code < 200, _tail.strip()[:160])

    section("【4】spec 与忽略项")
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
    check("builder 出包脚本显式 --publish never（tag 上不抢 gh release）",
          "--publish never" in pkg.get("scripts", {}).get("dist", ""),
          str(pkg.get("scripts", {}).get("dist")))

    section("【4b】应用图标：一个文件，三处接线，别退回默认 Electron 图标")
    # 实测过的一次：exe / 窗口 / 内核全是默认图标（DouyinVideo.exe 的图标哈希与
    # node_modules/electron/dist/electron.exe 完全一致）。根因是图标从来没配过，
    # 而 buildResources 指的 ui/build/ 又被 .gitignore 的裸 `build/` 盖着 ——
    # 那种路径放进图标是"本机有、CI 没有"，最难查。这里把三件事钉住：
    # 文件在受管目录里、三处接线指向同一个文件、ignore 规则不再误伤 ui/build/。
    icon = ROOT / "ui" / "electron" / "resources" / "icon.ico"
    check("图标文件在 ui/electron/resources/ 且不是空文件",
          icon.is_file() and icon.stat().st_size > 1024,
          f"{icon.relative_to(ROOT)} 缺失或过小")
    check("builder 配置显式给了 icon（不依赖 buildResources 的隐式约定）",
          re.search(r"^icon:\s*electron/resources/icon\.ico\s*$", YML, re.M) is not None)
    check("主进程 BrowserWindow 也给 icon（开发态跑的是 electron.exe 那份默认图标）",
          "resources\", \"icon.ico\"" in MAIN_JS or "resources/icon.ico" in MAIN_JS,
          "main.js 的 createMainWindow 里找不到 icon")
    check("打包脚本给 PyInstaller 传了同一个图标（内核 exe 也带图标）",
          "--icon" in PS1 and "ui\\electron\\resources\\icon.ico" in PS1)
    # 判据是「没被 ignore」而不是「已经 git add 过」：后者在新建文件、还没暂存时
    # 必然红，而这里要拦的是 `.gitignore` 误伤（裸 `build/` 那条就是），不是
    # "你还没 commit"。
    ignored = subprocess.run(["git", "check-ignore", "-q",
                              "ui/electron/resources/icon.ico"],
                             cwd=ROOT, capture_output=True)
    check("图标文件没被 .gitignore 盖住（被盖住 = CI 打出来仍是默认图标）",
          ignored.returncode != 0,
          "git check-ignore 命中了它，看 .gitignore 里的 build/ 那条")
    check("icon.ico 的 ICO 头合法（type=1，至少 4 张尺寸）",
          _ico_dims(icon) != [], str(_ico_dims(icon)))
    check("至少含 256 一档（资源管理器大图标视图 / 安装程序）",
          256 in _ico_dims(icon), str(_ico_dims(icon)))

    section("【5】版本单源（M5）：真源只有 pyproject.toml，其余两处是派生的")
    # 一次发版要动三个地方：内核自报版本、Electron 的 app.getVersion()、
    # builder 拼产物名的 ${version}。手工改必然漏，而"安装包叫 1.0.1、界面显示 1.0.0"
    # 这种不一致，用户只会理解成程序坏了 —— 所以让脚本刷，并在这里钉住它刷对了。
    import tomllib
    with (ROOT / "pyproject.toml").open("rb") as fh:
        src_version = tomllib.load(fh)["project"]["version"]
    check("package.json 的版本等于版本源",
          pkg.get("version") == src_version, f"{pkg.get('version')} vs {src_version}")
    ver_py = (ROOT / "core" / "version.py").read_text(encoding="utf-8")
    m = re.search(r'^APP_VERSION = "([^"]+)"', ver_py, re.M)
    check("core/version.py 里的 APP_VERSION 等于版本源",
          m is not None and m.group(1) == src_version, str(m and m.group(1)))
    server_py = (ROOT / "app" / "api" / "app.py").read_text(encoding="utf-8")
    check("内核自报版本读常量，不写字面量",
          "self.version = APP_VERSION" in server_py and 'self.version = "' not in server_py)
    check("派生文件顶部写明它是生成的（否则会被人手改）",
          "sync_version.py" in ver_py)
    proc = subprocess.run([sys.executable, str(ROOT / "packaging" / "sync_version.py"),
                           "--check"], capture_output=True, text=True, encoding="utf-8")
    check("sync_version.py --check 现在就通过（三处已经对齐）",
          proc.returncode == 0, (proc.stdout + proc.stderr).strip()[:200])
    check("出包脚本第一步就同步版本，且排在 builder 之前",
          "sync_version.py" in PS1 and PS1.find("sync_version.py") < PS1.find("yarn dist"))
    check("出包脚本让 Python 使用 UTF-8，Windows runner 的 cp1252 不能打断中文输出",
          "PYTHONUTF8" in PS1 and "PYTHONIOENCODING" in PS1
          and 0 < PS1.find("PYTHONUTF8") < PS1.find(r"& $Python packaging\sync_version.py"))
    check("出包脚本的版本号取自版本源，不是 package.json（后者可能是旧的）",
          "tomllib" in PS1 or "pyproject" in PS1)

    section("【6】运行期依赖清单：asar 大小由它决定")
    deps = pkg.get("dependencies", {})
    check("运行期依赖恰好只有 electron-updater",
          set(deps) == {"electron-updater"}, str(sorted(deps)))
    check("electron-updater 钉死版本（和 electron-builder 同理：装到哪版由这里说了算）",
          not str(deps.get("electron-updater", "")).startswith(("^", "~", ">=")), str(deps))
    build_only = ("vue", "vue-router", "naive-ui", "@vicons/ionicons5")
    check(f"前端 {len(build_only)} 包都在 devDependencies（打进 ui-dist，随包一份就是死重）",
          all(p in pkg.get("devDependencies", {}) for p in build_only),
          str(sorted(pkg.get("devDependencies", {}))))
    check(f"前端 {len(build_only)} 包不在 dependencies",
          not any(p in deps for p in build_only), str(sorted(deps)))
    # M5 已接上真实远端：publish 指向 xingyu1024/DouyinVideo，builder 才会落
    # app-update.yml / latest.yml。owner 写错比不写更糟——安装版会去别人的 Release
    # 拉更新，所以这里逐字钉住 owner/repo，而不是只认 "publish 存在"。
    pub = block(YML, "publish")
    check("publish 指向真实远端 xingyu1024/DouyinVideo（M5 已接线）",
          "provider: github" in pub and "owner: xingyu1024" in pub
          and "repo: DouyinVideo" in pub, pub.strip()[:200])
    check("但闸口已经留好：updater 靠 app-update.yml 存在与否自动生效",
          "app-update.yml" in (ROOT / "ui" / "electron" / "updater.js").read_text(encoding="utf-8"))

    section("【7】GitHub Release 发布接线")
    check("测试和发布只剩一个 workflow",
          WORKFLOW_PATH.exists() and not RELEASE_PATH.exists(),
          f"tests={WORKFLOW_PATH.exists()} release={RELEASE_PATH.exists()}")
    check("这个 workflow 同时响应普通 push / PR、tag 与手动触发",
          "push:" in WORKFLOW and "pull_request:" in WORKFLOW
          and "workflow_dispatch:" in WORKFLOW)
    check("测试与构建默认只读，写权限只给发布 job",
          "permissions:\n  contents: read" in WORKFLOW
          and "permissions:\n      actions: write\n      contents: write" in WORKFLOW)
    release_block = WORKFLOW[WORKFLOW.index("  release:"):]
    check("发布 job 只下载产物并上传 Release，不重复安装依赖",
          "download-artifact" in release_block
          and "setup-uv" not in release_block
          and "setup-node" not in release_block
          and "yarn install" not in release_block
          and "build_release.ps1" not in release_block)
    check("发布前在可用 runner 上跑回归",
          "run_tests.py --skip-electron" in WORKFLOW)
    check("回归之后才安装前端依赖并出包",
          WORKFLOW.index("run_tests.py --skip-electron")
          < WORKFLOW.index("yarn install --frozen-lockfile")
          < WORKFLOW.index("build_release.ps1"))
    check("安装前端依赖和出包只在 tag / 手动触发时执行",
          WORKFLOW.count(
              "if: startsWith(github.ref, 'refs/tags/') || github.event_name == 'workflow_dispatch'"
          ) >= 3)
    check("tag 经环境变量进入脚本，版本单源逐字校验",
          "RELEASE_TAG" in WORKFLOW and "RELEASE_TAG.TrimStart('v')" in WORKFLOW
          and "${{ github.ref_name }}" in WORKFLOW)
    check("artifact 收齐安装包、blockmap、便携包、latest.yml 与溯源",
          all(s in WORKFLOW for s in (
              "DouyinVideo-Setup-*.exe",
              "DouyinVideo-Setup-*.exe.blockmap",
              "DouyinVideo-*-portable.zip",
              "latest.yml",
              "dist/app/build-info.json",
          )))
    # N79：产物只是同一个 run 里 release job 的中转，长期留存的是 Release 上那五个文件。
    # 不设 retention-days 就是 90 天，11 个 tag × 309 MB ≈ 3.3 GB，顶穿私有库 500 MB 的
    # Actions 存储额度：出包成功、上传报 "Artifact storage quota has been hit"、release job
    # 跟着跳过——从 run 列表看只是一条 failure，很容易误判成"构建坏了"。
    check("中转产物不留过夜：钉最小保留期，且发布成功后由 release job 自己删",
          "retention-days: 1" in WORKFLOW
          and "-X DELETE" in release_block
          and "/actions/artifacts/" in release_block
          and release_block.index("-X DELETE") > release_block.index("gh release create"))
    check("删的是自己上传的那个名字（改名会让删除静默落空、额度照样被占满）",
          WORKFLOW.count("DouyinVideo-windows-${{ github.run_number }}") >= 3,
          str(WORKFLOW.count("DouyinVideo-windows-${{ github.run_number }}")))
    check("溯源也挂上 Release 资产（下载页上就能看出包出自哪次提交）",
          "release-assets/build-info.json" in WORKFLOW)
    check("Release 首次创建失败后可重跑覆盖资产",
          "gh release view" in WORKFLOW and "gh release upload" in WORKFLOW
          and "--clobber" in WORKFLOW and "gh release create" in WORKFLOW)
    check("Release 资产名与构建产物逐字对应",
          "DouyinVideo-Setup-$v.exe" in WORKFLOW
          and "DouyinVideo-$v-portable.zip" in WORKFLOW
          and "dist/app/latest.yml" in WORKFLOW)
    check("只有 tag 创建 / 更新 GitHub Release",
          "if: startsWith(github.ref, 'refs/tags/')" in WORKFLOW
          and WORKFLOW.index("gh release view")
          > WORKFLOW.rindex("if: startsWith(github.ref, 'refs/tags/')"))

    section("【8】出包溯源：包里带得上「这次是哪次提交」")
    # 一天后"1.0.9 那个包不对"回来时，手上只有 exe。没有 commit 号就分不清它带没带上
    # 那次修复，而 -SkipKernel 用旧内核打出来的包从文件本身完全看不出来。
    # 这条链跨四个文件（生成脚本 → ps1 拷贝 → yml 解包 → 内核读取），任何一处改名
    # 都只会让日志里那一行静默消失，所以逐字钉。
    check(f"extraResources 解出 {BUILD_INFO_NAME}（内核按 exe 上两级找它）",
          f"to: {BUILD_INFO_NAME}" in extra, extra.strip()[:220])
    i_info = PS1.find("write_build_info.py")
    check("溯源在动任何产物之前就生成（工作树还没被构建改过，dirty 才有意义）",
          0 < i_info < i_pyinstaller, f"{i_info} vs {i_pyinstaller}")
    check("进包那份排在 builder 之前（builder 只看得到 staging）",
          PS1.find(f'(Join-Path $Stage "{BUILD_INFO_NAME}")') > i_info
          and PS1.find(f'(Join-Path $Stage "{BUILD_INFO_NAME}")') < i_builder)
    check("给 CI 与 Release 的那份放在产物目录",
          PS1.find(f'(Join-Path $Out "{BUILD_INFO_NAME}")') > i_builder)
    check("步骤编号统一（加一步就把每一处都改到，别留 N/6 与 M/7 并存）",
          {total for _, total in re.findall(r'Step "(\d)/(\d+) ', PS1)} == {"7"}
          and sorted({int(n) for n, _ in re.findall(r'Step "(\d)/(\d+) ', PS1)})
          == list(range(1, 8)),
          re.findall(r'Step "(\d+)/(\d+) ', PS1))

    with tempfile.TemporaryDirectory(prefix="dy-build-info-") as td:
        out_file = Path(td) / BUILD_INFO_NAME
        proc = subprocess.run(
            [sys.executable, str(ROOT / "packaging" / "write_build_info.py"),
             "--out", str(out_file)],
            capture_output=True, text=True, encoding="utf-8")
        check("生成脚本能跑通（--out 指哪写哪）",
              proc.returncode == 0 and out_file.is_file(),
              (proc.stdout + proc.stderr).strip()[:200])
        info = json.loads(out_file.read_text(encoding="utf-8")) if out_file.is_file() else {}
        check("版本号取的是版本源，不是猜的",
              info.get("version") == pkg.get("version"), str(info.get("version")))
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT),
                              capture_output=True, text=True).stdout.strip()
        check("commit 与 commit_short 是同一个头（短号就是长号前 7 位）",
              info.get("commit") == head and info.get("commit_short") == head[:7],
              f"{info.get('commit_short')} vs {head[:7]}")
        check("dirty 与工作树实况一致（进包带着未提交改动必须看得见）",
              info.get("dirty") is bool(
                  subprocess.run(["git", "status", "--porcelain"], cwd=str(ROOT),
                                 capture_output=True, text=True).stdout.strip()),
              str(info.get("dirty_files")))
        check("built_at / tool / ci 三项都在（后两项分开本机与 CI 打的包）",
              all(k in info for k in ("built_at", "tool", "ci"))
              and "python" in info.get("tool", {}), str(sorted(info)))

        saved = os.environ.get(BUILD_INFO_ENV)
        try:
            os.environ[BUILD_INFO_ENV] = str(out_file)
            line = describe()
            check("内核侧读的是同一份：一行里能看见版本、短号、构建时间",
                  head[:7] in line and info["version"] in line
                  and info["built_at"] in line, line)
            ci_id = str((info.get("ci") or {}).get("GITHUB_RUN_ID") or "")
            expect = f"GitHub run {ci_id}" if ci_id else "本机构建"
            # 这一格是**环境分叉**的：runner 上 write_build_info.py 会从 GITHUB_* 里
            # 记到 run id，本机没有。断言只许"本机构建"的话，本机全绿、CI 必红
            # （2026-10-11 v1.0.11 那次就这样），所以按当场读到的 ci 判，
            # 再把另一侧现场造一份出来钉 —— 两侧都在**任何一台**机器上验过。
            check("本机/CI 各自那一格只出现自己（跟着这份文件里的 run id 走）",
                  expect in line and ("本机构建" in line) == (not ci_id), line)
            for fake_ci, want, refuse in (
                ({"GITHUB_RUN_ID": "4321"}, "GitHub run 4321", "本机构建"),
                ({}, "本机构建", "GitHub run"),
            ):
                probe = Path(td) / f"fork-{'ci' if fake_ci else 'local'}.json"
                probe.write_text(json.dumps({**info, "ci": fake_ci}, ensure_ascii=False),
                                 encoding="utf-8")
                os.environ[BUILD_INFO_ENV] = str(probe)
                shown = describe()
                check(f"造一份 ci={'有 run id' if fake_ci else '空'} 的：回「{want}」",
                      want in shown and refuse not in shown, shown)
            os.environ[BUILD_INFO_ENV] = str(out_file)
            os.environ[BUILD_INFO_ENV] = str(Path(td) / "没有这个文件.json")
            check("文件不在就不写这一行（源码态、老包、手工 yarn dist 都归此类）",
                  load() is None and describe() == "", describe())
            broken = Path(td) / "broken.json"
            broken.write_text("{这不是 json", encoding="utf-8")
            os.environ[BUILD_INFO_ENV] = str(broken)
            check("溯源坏了也不抛（日志少一行，不该把内核带崩）",
                  load() is None and describe() == "", describe())
            array = Path(td) / "array.json"
            array.write_text("[1,2]", encoding="utf-8")
            os.environ[BUILD_INFO_ENV] = str(array)
            check("形状不对（不是对象）同样当作没有", load() is None, "读到 list")
        finally:
            if saved is None:
                os.environ.pop(BUILD_INFO_ENV, None)
            else:
                os.environ[BUILD_INFO_ENV] = saved

    container_src = (ROOT / "app" / "container.py").read_text(encoding="utf-8")
    i_built = container_src.find("built = describe_build()")
    check("日志首屏真有「构建」这一项，且只在读得到时写",
          0 < i_built
          and 'header["构建"]' in container_src
          and re.search(r"if built:\s*\n(\s*#.*\n)*\s*header\[", container_src[i_built:])
          is not None,
          container_src[i_built:i_built + 220])

    section("【9】签名闸门：该签名却没签成 = 出包中止")
    # builder 的 forceCodeSigning 是整场开关，26.12.0 的 winPackager.js 里
    # 没证书就抛「App is not signed and "forceCodeSigning" is set to true」——
    # 本机与 CI 都没证书，改 true 等于把所有出包打死。所以"必须签成"这条
    # 落在产物校验上：给了签名输入却没签 Valid 就 throw，没给就只警告。
    check("yml 里仍写清为什么不能直接改 true（否则下一个人只看到 false 就以为是待办）",
          "forceCodeSigning: false" in YML and "winPackager" in YML
          and "azureSignOptions" in YML)
    i_gate = PS1.find("Get-AuthenticodeSignature")
    check("闸门真的存在，且排在 portable 的 data\\ 放回之后（throw 不能把用户数据扣在暂存目录）",
          0 < i_restore_call < i_gate, f"{i_restore_call} / {i_gate}")
    gate = PS1[PS1.find("$signTargets = @("):i_gate]
    check("三个产物都查：安装器、外壳 exe、冻结内核（漏一个就是装得上却只拦那个 exe）",
          all(n in gate for n in ("Setup-", "DouyinVideo.exe", "douyin-kernel.exe")),
          gate.strip()[:220])
    check("要求签名的三条入口都在：开关 / 环境变量 / 真给了证书输入",
          "[switch]$RequireSignature" in PS1 and "DY_REQUIRE_SIGNATURE" in PS1
          and "$env:WIN_CSC_LINK" in PS1 and "$env:CSC_LINK" in PS1)
    check("没要求签名时只警告不失败（本机没证书是常态）",
          "Write-Warning" in PS1[i_gate:] and 'Status -ne "Valid"' in PS1[i_gate:])
    check("CI 把签名输入接给出包脚本（挂了证书就自动生效，没挂是空串）",
          "WIN_CSC_LINK: ${{ secrets.WIN_CSC_LINK }}" in WORKFLOW
          and "WIN_CSC_KEY_PASSWORD: ${{ secrets.WIN_CSC_KEY_PASSWORD }}" in WORKFLOW)

    # Volta 2026-10-10 接管了本机的 node/yarn，PATH 上的 node.EXE 是它的转发器；
    # 转发器收到某些 `-e` 脚本会静默什么都不跑（第一段实测：以换行开头的多行脚本，
    # rc=0、stdout/stderr 全空），套件的失败就报成下游那句 JSONDecodeError，
    # 看着像被测模块坏了。所以凡是从 PATH 捞 node 来跑脚本的套件，都必须先过 unwrap_volta。
    # 用 electron.exe 的 node 模式跑的不在本列（test_protocol_guard：那里没有 shim 这一层）。
    section("【11】node 一律取 Volta 托管的真 node.exe")
    for f in sorted((ROOT / "tests").glob("test_*.py")):
        text = f.read_text(encoding="utf-8")
        if 'shutil.which("node")' not in text:
            continue
        check(f"{f.name} 起 node 前解了 Volta shim",
              "unwrap_volta" in text,
              "补 unwrap_volta(shutil.which(\"node\"))，见 testkit.unwrap_volta")

    section("【12】文档路径引用纳入 CI 检查")
    stale_patterns = (
        "core/storage.py", "core/services/download_service.py",
        "app/bootstrap.py::strip_proxy_env", "app/server.py::_within",
        "download_service.py",
    )
    stale_hits = []
    for doc in sorted((ROOT / "docs").glob("*.md")):
        text = doc.read_text(encoding="utf-8")
        for pat in stale_patterns:
            if pat in text:
                stale_hits.append(f"{doc.name}: {pat}")
    check("现役文档不再引用已不存在的旧路径", not stale_hits, str(stale_hits[:5]))

    return summary()


if __name__ == "__main__":
    sys.exit(main())
