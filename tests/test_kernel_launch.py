# -*- coding: utf-8 -*-
"""内核启动计划测试：ui/electron/kernel-launch.js（打包设计稿 M3 主体）。

打包态与源码态拉内核的差别只有三处：可执行文件、有没有 `app/server.py` 这个
位置参数、前端静态目录从哪来。协议本身（`--port/--token-stdin/--cdp-port` + READY 行）
两边一致。这段判据若写错，表现是"装出去的包双击没反应"，所以做成纯函数、
由 node 直接喂参数验，而不是等 M4 出真包。

前端静态目录是这块的关键约束：冻结的 Python 内核读不进 `app.asar`，
所以打包态前端必须由 electron-builder 解包到 `resources/ui-dist`（决策记录 D36）。

运行：.venv/Scripts/python.exe tests/test_kernel_launch.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "ui" / "electron" / "kernel-launch.js"
MAIN_JS = (ROOT / "ui" / "electron" / "main.js").read_text(encoding="utf-8")
IPC_GUARD_JS = (ROOT / "ui" / "electron" / "ipc-guard.js").read_text(encoding="utf-8")
LAUNCH_JS = MODULE.read_text(encoding="utf-8")
SERVER_PY = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
HARNESS_PY = (ROOT / "tests" / "suites" / "ui_e2e" / "harness.py").read_text(encoding="utf-8")

sys.path.insert(0, str(ROOT))

from tests.testkit import check, section, summary, unavailable, unwrap_volta  # noqa: E402

# PATH 上的 node 可能是 Volta 的转发器，某些 `-e` 脚本会被静默吞掉（见 testkit.unwrap_volta）。
NODE = unwrap_volta(shutil.which("node") or "")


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
            "uiDist": posix(dist), "devMode": False, "cdpPort": 9333,
        })
        check("source 分支", src["source"] == "source", src["source"])
        check("不指定可执行文件（交给 findPython）", src["command"] == "", src["command"])
        check("带 app/server.py 位置参数",
              flat(src["script"]).endswith("app/server.py"), src["script"])
        check("静态目录 = ui/dist", flat(src["staticDir"]) == posix(dist), src["staticDir"])
        f = flags(src)
        check("协议参数一致：--port 0", f.get("--port") == "0", str(f))
        check("协议参数一致：--cdp-port", f.get("--cdp-port") == "9333", str(f))
        check("令牌走 stdin（argv 里既没有 --token 也没有令牌值）",
              "--token-stdin" in src["args"] and "--token" not in src["args"],
              str(src["args"]))

        dev = call("buildPlan", {
            "isPackaged": False, "projectRoot": posix(proj),
            "devMode": True, "cdpPort": 9333,
        })
        check("开发模式不传静态目录（界面由 vite 提供）", dev["staticDir"] == "", dev["staticDir"])
        check("开发模式 argv 里没有 --static",
              "--static" not in call("buildArgs", dev), str(call("buildArgs", dev)))

        missing = call("buildPlan", {
            "isPackaged": False, "projectRoot": posix(proj),
            "uiDist": posix(tmp / "nope"), "cdpPort": 9333,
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
            "uiDist": "", "cdpPort": 9333,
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
            "cdpPort": 9333,
        })
        check("打包态前端目录缺失 → 不传 --static 而不是指向虚无",
              pkg_nostatic["staticDir"] == "", pkg_nostatic["staticDir"])
        check("此时仍要能拉起内核（command 照旧拼出）",
              pkg_nostatic["command"].endswith("douyin-kernel.exe"), pkg_nostatic["command"])

        override = call("buildPlan", {
            "isPackaged": True,
            "resourcesPath": posix(res),
            "kernelExe": posix(tmp / "custom" / "douyin-kernel.exe"),
            "cdpPort": 9333,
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
    check("视图崩了回到标记页，让内核的 reconnect 等得到标记页",
          "view.webContents.isDestroyed()) {" in MAIN_JS
          and "view.webContents.loadURL(`${apiBase}/__browser_view`);" in MAIN_JS
          and "view.webContents.reload();" not in MAIN_JS)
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
          'if (process.env.DY_CDP_ALLOW_ORIGINS === "1") {' in MAIN_JS[max(0, at - 320):at],
          MAIN_JS[at - 90:at + 60].strip())
    check("调试端口本身照旧无条件开（内核靠它接管浏览器视图，见 D78）",
          'appendSwitch("remote-debugging-port"' in MAIN_JS
          and MAIN_JS.index('appendSwitch("remote-debugging-port"') < at)

    section("【7】外壳那半边：令牌出 argv、IPC 认来源、单实例、退出等收尾")
    # 这一节读源码文本，真机行为由 e2e 那两条配合钉住（令牌不出现在外壳输出里 /
    # app:info 仍把令牌交给界面这一页）。单独看任何一条都只是形状，成对才闭口。
    plan_block = MAIN_JS.split("buildPlan({", 1)[1].split("});", 1)[0]
    check("外壳不再把令牌交给 buildPlan（argv 里从此没有它）",
          "token" not in plan_block, plan_block.strip()[-120:])
    check("kernel-launch 只发 --token-stdin，不再发 --token",
          "--token-stdin" in LAUNCH_JS and '"--token",' not in LAUNCH_JS,
          LAUNCH_JS.split("const args")[1][:70].strip())
    check("stdin 是令牌唯一的去路（写完就关，EPIPE 不外抛）",
          'stdio: ["pipe", "pipe", "pipe"]' in MAIN_JS
          and "child.stdin.end(`${token}\\n`);" in MAIN_JS
          and 'child.stdin.on("error"' in MAIN_JS)
    check("测试侧信道只在 DY_TOKEN_FILE 设了才落盘（生产一个字节都不写）",
          'process.env.DY_TOKEN_FILE' in MAIN_JS and "if (TOKEN_FILE)" in MAIN_JS)
    check("内核认 --token-stdin，且 sys.stdin 不在时退回裸 fd 0（--noconsole 冻结态）",
          '"--token-stdin"' in SERVER_PY and "os.fdopen(0" in SERVER_PY)
    check("e2e 从文件取令牌，不再从外壳输出里抠 argv",
          "DY_TOKEN_FILE" in HARNESS_PY and "--token" not in HARNESS_PY)

    # `app:info` 回的是内核地址 + 令牌 + CDP 端口，以前谁调都给。
    check("app:info 先认来源再给钥匙",
          'ipcMain.handle("app:info", (event) =>' in MAIN_JS
          and "isShellFrame(event, win)" in MAIN_JS)
    check("认的是外壳自己那两页（生产与内核同源、开发是 vite）",
          '[devMode ? devUrl : "", apiBase]' in IPC_GUARD_JS
          and "devMode: DEV_MODE, devUrl: DEV_URL, apiBase" in MAIN_JS)
    check("非外壳来源拿到的是空令牌（什么都开不了）",
          'return { apiBase: "", token: "", cdpPort: 0' in MAIN_JS)
    handlers = re.findall(r'ipcMain\.(?:on|handle)\("([^"]+)"', MAIN_JS)
    guarded = len(re.findall(r"shellOnly\(event\)", MAIN_JS))
    check("所有 IPC handler 都校验外壳来源（不只 app:info / app:metrics）",
          bool(handlers) and len(handlers) == guarded,
          f"handlers={len(handlers)} guarded={guarded}")
    check("主窗口拒绝导航到非外壳 origin",
          'win.webContents.on("will-navigate"' in MAIN_JS
          and 'win.webContents.on("will-redirect"' in MAIN_JS
          and "isShellUrl(targetUrl)" in MAIN_JS)
    guard_js = ROOT / "ui" / "electron" / "ipc-guard.js"
    script = (
        "const g=require(process.argv[1]);"
        "const opts={devMode:false,devUrl:'http://127.0.0.1:5173',"
        "apiBase:'http://127.0.0.1:9999'};"
        "const win={webContents:{}};"
        "const ev=(url,sender=win.webContents)=>({sender,senderFrame:{url}});"
        "console.log(JSON.stringify({"
        "prod:g.isShellUrl('http://127.0.0.1:9999/index.html',opts),"
        "evil:g.isShellUrl('https://evil.example/',opts),"
        "data:g.isShellUrl('data:text/html,x',opts),"
        "file:g.isShellUrl('file:///C:/secret.txt',opts),"
        "blank:g.isShellUrl('about:blank',opts),"
        "dev:g.isShellUrl('http://127.0.0.1:5173/',{...opts,devMode:true}),"
        "devOff:g.isShellUrl('http://127.0.0.1:5173/',opts),"
        "frameOk:g.isShellFrame(ev('http://127.0.0.1:9999/index.html'),win,opts),"
        "frameBad:g.isShellFrame(ev('https://evil.example/'),win,opts),"
        "senderBad:g.isShellFrame(ev('http://127.0.0.1:9999/',{}),win,opts)"
        "}));"
    )
    proc = subprocess.run([NODE, "-e", script, str(guard_js)],
                          capture_output=True, text=True, encoding="utf-8")
    got = json.loads(proc.stdout) if proc.returncode == 0 else {}
    check("IPC/导航来源校验纯函数行为正确（生产/开发/外部/不透明来源）",
          got == {"prod": True, "evil": False, "data": False, "file": False,
                  "blank": True, "dev": True, "devOff": False,
                  "frameOk": True, "frameBad": False, "senderBad": False},
          str(got or proc.stderr)[:300])
    cookie_js = ROOT / "ui" / "electron" / "cookie-bridge.js"
    cookie_script = (
        "const c=require(process.argv[1]);"
        "console.log(JSON.stringify({"
        "douyin:c.isAllowedCookieDomain('.douyin.com'),"
        "sub:c.isAllowedCookieDomain('www.douyin.com'),"
        "ies:c.isAllowedCookieDomain('www.iesdouyin.com'),"
        "evil:c.isAllowedCookieDomain('evil-douyin.com'),"
        "suffix:c.isAllowedCookieDomain('douyin.com.evil.com'),"
        "other:c.isAllowedCookieDomain('example.com')"
        "}));"
    )
    proc2 = subprocess.run([NODE, "-e", cookie_script, str(cookie_js)],
                           capture_output=True, text=True, encoding="utf-8")
    got2 = json.loads(proc2.stdout) if proc2.returncode == 0 else {}
    check("cookie 桥只接受 douyin.com / iesdouyin.com 及其子域",
          got2 == {"douyin": True, "sub": True, "ies": True,
                   "evil": False, "suffix": False, "other": False},
          str(got2 or proc2.stderr)[:300])
    policy_js = ROOT / "ui" / "electron" / "url-policy.js"
    policy_script = (
        "const p=require(process.argv[1]);"
        "const cases=['https://www.douyin.com/user/self',"
        "'http://127.0.0.1:8000/__browser_view','about:blank','douyin://x',"
        "'snssdk1128://feed','ms-windows-store://home','javascript:alert(1)',"
        "'data:text/html,x','blob:https://www.douyin.com/a',''];"
        "console.log(JSON.stringify(cases.map(u=>p.isAllowedUrl(u))));"
    )
    proc3 = subprocess.run([NODE, "-e", policy_script, str(policy_js)],
                           capture_output=True, text=True, encoding="utf-8")
    got3 = json.loads(proc3.stdout) if proc3.returncode == 0 else []
    check("协议白名单纯函数（headless CI 可跑）",
          got3 == [True, True, True, False, False, False, False, False, False, False],
          str(got3 or proc3.stderr)[:300])

    check("同一数据根只许一个实例", "if (!app.requestSingleInstanceLock()) {" in MAIN_JS)
    check("第二实例只把已有窗口叫到眼前，不再起第二个内核",
          'app.on("second-instance"' in MAIN_JS and "mainWindow.focus();" in MAIN_JS)
    check("锁排在 userData 指向数据根之后、whenReady 之前（锁按 userData 分档）",
          MAIN_JS.index('app.setPath("userData"') < MAIN_JS.index("requestSingleInstanceLock")
          < MAIN_JS.index("await app.whenReady()"))

    check("before-quit 拦下这一次，收尾做完再放行",
          "event.preventDefault();" in MAIN_JS and "finishQuit();" in MAIN_JS)
    check("最后一次登录态同步有等待上界（不把退出搭进去）",
          "Promise.race" in MAIN_JS and "QUIT_COOKIE_BUDGET" in MAIN_JS)
    check("等内核收尾用的是 wait: true（强杀与放弃各有定时器）",
          "await stopKernel({ wait: true });" in MAIN_JS)
    check("视图在收尾里关，不在窗口 closed 时抢在前面",
          MAIN_JS.count('win.on("closed"') == 1 and "browserView.webContents.close();" in MAIN_JS)
    check("window-all-closed 不再自己掐表退出（退出流程只有一条）",
          "setTimeout(() => app.quit(), 500)" not in MAIN_JS)

    check("主窗口与内嵌视图都挂了编辑右键菜单（输入框可右键粘贴）",
          "installEditContextMenu(win.webContents" in MAIN_JS
          and "installEditContextMenu(view.webContents" in MAIN_JS
          and 'contents.on("context-menu"' in MAIN_JS
          and "contents.paste()" in MAIN_JS)
    check("内嵌视图后台导航时不抢主窗口焦点（检测更新时输入框可正常打字）",
          'view.webContents.on("focus", scheduleFocusRestore)' in MAIN_JS
          and "browserViewShown = true" in MAIN_JS
          and "if (browserViewShown) return;" in MAIN_JS)

    return summary()


if __name__ == "__main__":
    sys.exit(main())
