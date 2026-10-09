# -*- coding: utf-8 -*-
"""内核启动计划测试：ui/electron/kernel-launch.js（打包设计稿 M3 主体）。

打包态与源码态拉内核的差别只有三处：可执行文件、有没有 `app/server.py` 这个
位置参数、前端静态目录从哪来。协议本身（`--port/--token/--cdp-port` + READY 行）
两边一致。这段判据若写错，表现是"装出去的包双击没反应"，所以做成纯函数、
由 node 直接喂参数验，而不是等 M4 出真包。

前端静态目录是这块的关键约束：冻结的 Python 内核读不进 `app.asar`，
所以打包态前端必须由 electron-builder 解包到 `resources/ui-dist`（决策记录 D36）。

运行：.venv/Scripts/python.exe tools/test_kernel_launch.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "ui" / "electron" / "kernel-launch.js"
MAIN_JS = (ROOT / "ui" / "electron" / "main.js").read_text(encoding="utf-8")

NODE = shutil.which("node") or ""

sys.path.insert(0, str(ROOT))

from tools.testkit import check, section, summary, unavailable  # noqa: E402


def call(fn: str, arg):
    """调 kernel-launch.js 的导出函数；arg 传 JSON 可序列化的值。"""
    script = (
        "const m=require(process.argv[1]);"
        "const a=JSON.parse(process.argv[3]);"
        'process.stdout.write(JSON.stringify(m[process.argv[2]](a))||"undefined");'
    )
    proc = subprocess.run(
        [NODE, "-e", script, str(MODULE), fn, json.dumps(arg)],
        capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"node 报错：{proc.stderr.strip()[:300]}")
    text = proc.stdout
    return json.loads(text) if text and text != "undefined" else None


def read_export(name: str):
    script = ("const m=require(process.argv[1]);"
              "process.stdout.write(JSON.stringify(m[process.argv[2]]));")
    proc = subprocess.run([NODE, "-e", script, str(MODULE), name],
                          capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"node 报错：{proc.stderr.strip()[:300]}")
    return json.loads(proc.stdout)


def posix(p: Path) -> str:
    """路径统一成正斜杠：node 里的 path.join 会按被测参数原样拼接比较。"""
    return p.as_posix()


def flat(s: str) -> str:
    """node 的 path.join 会把正斜杠根和反斜杠分段混着拼，比较前统一掉。"""
    return (s or "").replace("\\", "/")


def flags(plan: dict) -> dict:
    """把 args 里的成对参数摊平成字典，省去按位置取值。"""
    args = plan["args"]
    out = {}
    for i, a in enumerate(args):
        if a.startswith("--") and i + 1 < len(args):
            out[a] = args[i + 1]
    out["positional"] = [a for a in args if not a.startswith("--")]
    # 去掉成对参数的值，剩下的就是位置参数
    keys = [k for k in out if k != "positional"]
    pos = []
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        if a.startswith("--"):
            skip = True
            continue
        pos.append(a)
    out["positional"] = pos
    return out


def main() -> int:
    print("=" * 60)
    print("内核启动计划测试 kernel-launch.js")
    print("=" * 60)

    if not NODE:
        unavailable("跳过：PATH 上没有 node")

    section("【1】导出面：M4 的打包脚本要按这些名字摆文件")
    check("KERNEL_DIR_NAME = kernel", read_export("KERNEL_DIR_NAME") == "kernel")
    check("KERNEL_EXE_NAME = douyin-kernel.exe",
          read_export("KERNEL_EXE_NAME") == "douyin-kernel.exe")
    check("UI_DIST_DIR_NAME = ui-dist", read_export("UI_DIST_DIR_NAME") == "ui-dist")

    section("【2】源码态：与改造前逐字一致")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        proj = tmp / "proj"
        server = proj / "app" / "server.py"
        server.parent.mkdir(parents=True)
        server.write_text("# stub\n", encoding="utf-8")
        dist = proj / "ui" / "dist"
        dist.mkdir(parents=True)

        src = call("buildPlan", {
            "isPackaged": False, "projectRoot": posix(proj),
            "uiDist": posix(dist), "devMode": False, "cdpPort": 9333, "token": "tk",
        })
        check("source 分支", src["source"] == "source", src["source"])
        check("不指定可执行文件（交给 findPython）", src["command"] == "", src["command"])
        check("带 app/server.py 位置参数",
              flat(src["script"]).endswith("app/server.py"), src["script"])
        check("静态目录 = ui/dist", flat(src["staticDir"]) == posix(dist), src["staticDir"])
        f = flags(src)
        check("协议参数一致：--port 0", f.get("--port") == "0", str(f))
        check("协议参数一致：--token 传进去的令牌", f.get("--token") == "tk", str(f))
        check("协议参数一致：--cdp-port", f.get("--cdp-port") == "9333", str(f))

        dev = call("buildPlan", {
            "isPackaged": False, "projectRoot": posix(proj),
            "devMode": True, "cdpPort": 9333, "token": "tk",
        })
        check("开发模式不传静态目录（界面由 vite 提供）", dev["staticDir"] == "", dev["staticDir"])
        check("开发模式 argv 里没有 --static",
              "--static" not in call("buildArgs", dev), str(call("buildArgs", dev)))

        missing = call("buildPlan", {
            "isPackaged": False, "projectRoot": posix(proj),
            "uiDist": posix(tmp / "nope"), "cdpPort": 9333, "token": "tk",
        })
        check("静态目录不存在则不传（不把空目录喂给内核）", missing["staticDir"] == "",
              missing["staticDir"])

    section("【3】打包态：冻结 exe + 解包出来的前端")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        res = tmp / "resources"
        (res / "kernel").mkdir(parents=True)
        ui_dist = res / "ui-dist"
        ui_dist.mkdir()

        pkg = call("buildPlan", {
            "isPackaged": True, "resourcesPath": posix(res),
            "uiDist": "", "cdpPort": 9333, "token": "tk",
        })
        check("packaged 分支", pkg["source"] == "packaged", pkg["source"])
        check("command 指向 resources/kernel/douyin-kernel.exe",
              pkg["command"].replace("\\", "/").endswith("resources/kernel/douyin-kernel.exe"),
              pkg["command"])
        check("没有 app/server.py 位置参数", "script" not in pkg or not pkg.get("script"),
              str(pkg.get("script")))
        check("静态目录 = resources/ui-dist", flat(pkg["staticDir"]) == posix(ui_dist),
              pkg["staticDir"])
        argv = call("buildArgs", pkg)
        check("argv 首个就是 --port（没有脚本路径挡在前面）", argv[0] == "--port", str(argv))
        check("argv 带 --static", "--static" in argv, str(argv))
        check("why 里报出冻结内核路径（日志要能看出走了哪条路）",
              "douyin-kernel.exe" in pkg["why"], pkg["why"])

        pkg_nostatic = call("buildPlan", {
            "isPackaged": True, "resourcesPath": posix(tmp / "empty-resources"),
            "cdpPort": 9333, "token": "tk",
        })
        check("打包态前端目录缺失 → 不传 --static 而不是指向虚无",
              pkg_nostatic["staticDir"] == "", pkg_nostatic["staticDir"])
        check("此时仍要能拉起内核（command 照旧拼出）",
              pkg_nostatic["command"].endswith("douyin-kernel.exe"), pkg_nostatic["command"])

        override = call("buildPlan", {
            "isPackaged": True,
            "resourcesPath": posix(res),
            "kernelExe": posix(tmp / "custom" / "douyin-kernel.exe"),
            "cdpPort": 9333, "token": "tk",
        })
        check("kernelExe 注入优先（验收开关 DY_KERNEL_DIR 用的就是它）",
              override["command"].replace("\\", "/") == posix(tmp / "custom" / "douyin-kernel.exe"),
              override["command"])

    section("【4】main.js 接线：两条路共存，用 app.isPackaged 判定")
    check("引入 kernel-launch", 'require("./kernel-launch")' in MAIN_JS)
    check("startKernel 走 buildPlan", "buildPlan({" in MAIN_JS)
    check("打包判定取 app.isPackaged", "isPackaged: app.isPackaged" in MAIN_JS)
    check("源码态才 findPython（打包态不该找 .venv）",
          "plan.command || findPython()" in MAIN_JS)
    check("打包态不传仓库 ui/dist，按 resourcesPath 取",
          'uiDist: app.isPackaged ? "" : DIST_DIR' in MAIN_JS)
    check("开发期验收开关 DY_KERNEL_DIR 存在", "DY_KERNEL_DIR" in MAIN_JS)
    check("日志里带分支名", "启动内核（${plan.source}）" in MAIN_JS)
    check("不再注入 PLAYWRIGHT_BROWSERS_PATH（r2 删掉）",
          "PLAYWRIGHT_BROWSERS_PATH" not in MAIN_JS)
    check("数据根判定仍排在 whenReady 之前",
          MAIN_JS.index("dataRootInfo = resolveDataRoot") < MAIN_JS.index("await app.whenReady()"))

    section("【5】渲染进程崩了的兜底（2026-10-08 白屏 + 批量检测整批秒败）")
    # 白屏不是样式问题，是**没人接 render-process-gone**：崩了就一直白着，
    # 内核那侧还对着已死的 Playwright 驱动跑完剩下的主播。
    check("主窗口接了 render-process-gone",
          'win.webContents.on("render-process-gone"' in MAIN_JS)
    check("界面崩了自动重载",
          "if (reason !== \"clean-exit\" && !win.isDestroyed()) win.webContents.reload();" in MAIN_JS)
    check("浏览器视图也接了 render-process-gone（内核接管的正是这一页）",
          'view.webContents.on("render-process-gone"' in MAIN_JS)
    check("视图崩了重载，让内核的 reconnect 等得到标记页",
          "view.webContents.isDestroyed()) {" in MAIN_JS
          and "view.webContents.reload();" in MAIN_JS)
    check("视图加载失败会重试（内核刚起来时可能取不到）",
          'view.webContents.on("did-fail-load"' in MAIN_JS
          and "view.webContents.loadURL(`${apiBase}/__browser_view`)" in MAIN_JS)
    check("崩因写进内核统一日志（排查只看一处）",
          MAIN_JS.count("kernelNote(`") >= 2)

    section("【6】CDP 来源开关：`remote-allow-origins` 只能在守卫里")
    # K2（决策记录 D118）把 `remote-allow-origins="*"` 从无条件改成只在
    # DY_CDP_ALLOW_ORIGINS=1 时加：Chromium 111+ 对 CDP 的 WebSocket 握手做来源
    # 校验，"不带 Origin 放行、带了就按名单比"，而 Playwright 走的正是前者。
    # 于是 `*` 换来的只有"放行真实网页"这一条 —— 浏览器里那页坐着用户登录态。
    # 协议守卫那套（test_protocol_guard.py）量的是真机行为，改回无条件也能全绿；
    # 这条源码守卫钉的是"别悄悄加回去"。
    origins = 'appendSwitch("remote-allow-origins"'
    check("全仓只有一处开 remote-allow-origins", MAIN_JS.count(origins) == 1,
          f"{MAIN_JS.count(origins)} 处")
    at = MAIN_JS.index(origins)
    check("那一处就在 DY_CDP_ALLOW_ORIGINS 守卫里面（没有无条件开的路径）",
          'if (process.env.DY_CDP_ALLOW_ORIGINS === "1") {' in MAIN_JS[at - 200:at],
          MAIN_JS[at - 90:at + 60].strip())
    check("调试端口本身照旧无条件开（内核靠它接管浏览器视图，见 D78）",
          'appendSwitch("remote-debugging-port"' in MAIN_JS
          and MAIN_JS.index('appendSwitch("remote-debugging-port"') < at)

    return summary()


if __name__ == "__main__":
    sys.exit(main())
