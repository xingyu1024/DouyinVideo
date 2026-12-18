# -*- coding: utf-8 -*-
"""
外部协议守卫测试：验证「接管浏览器时弹 Microsoft Store」已被根除。

问题现象（用户真机反馈）：点「接管浏览器」后弹出 Microsoft Store。
根因：抖音网页会主动尝试唤起手机 App（`douyin://`、`snssdk1128://` 等），
Chromium 对**未注册**的自定义协议不自己处理，而是交给操作系统去找关联程序；
Windows 上没有关联程序，就会弹「你需要新的应用来打开此链接」并跳转商店。
接管前视图是本地占位页所以不弹，接管后一切换到真实抖音页面立刻弹——完全吻合。

本测试用真实 Electron 加载一个会发起这类跳转的页面，验证守卫确实拦下了：
    1. 顶层 `location.href = "douyin://..."` 被拦（will-navigate）
    2. `window.open("snssdk1128://...")` 被拦（setWindowOpenHandler）
    3. 页面没有被导航走
    4. 普通 https 导航不受影响（守卫不能误伤）

用法：python tests/test_protocol_guard.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
sys.path.insert(0, str(ROOT))

from app.bootstrap import PROXY_ENV_KEYS  # noqa: E402

from tests.testkit import check, find_spellcheck_shells, finish, section, skip  # noqa: E402


# 模拟抖音页面的两种常见写法：直接改 location，以及 window.open 拉起 App
PROBE_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>protocol probe</title></head>
<body>
<h1>probe</h1>
<script>
  setTimeout(function () {
    window.location.href = "douyin://minis/webview?url=https%3A%2F%2Fwww.douyin.com";
  }, 500);
  setTimeout(function () {
    window.open("snssdk1128://feed?enter_from=webview");
  }, 900);
</script>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # 静音访问日志
        pass

    def do_GET(self):  # noqa: N802
        body = PROBE_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def clean_env() -> dict:
    env = dict(os.environ)
    for key in PROXY_ENV_KEYS:
        env.pop(key, None)
    env.pop("ELECTRON_RUN_AS_NODE", None)   # 否则会以纯 Node 模式启动
    env["NO_PROXY"] = "*"
    return env


def start_probe_server() -> tuple:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def run_probe(url: str, timeout: float = 90.0) -> dict:
    """跑一次 Electron 探测，返回它打印的 RESULT。"""
    exe = UI / "node_modules" / "electron" / "dist" / "electron.exe"
    if not exe.exists():
        return {"error": f"未找到 Electron 可执行文件：{exe}"}

    proc = subprocess.Popen(
        [str(exe), str(ROOT / "tools" / "protocol_guard_app.js"), url],
        cwd=str(ROOT),
        env=clean_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    lines: list = []

    def reader() -> None:
        try:
            for line in proc.stdout:
                lines.append(line.rstrip("\n"))
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=reader, daemon=True).start()

    result: dict = {}
    deadline = time.time() + timeout
    while time.time() < deadline:
        for line in list(lines):
            if line.startswith("RESULT "):
                try:
                    result = json.loads(line[len("RESULT "):])
                except json.JSONDecodeError:
                    result = {}
                break
        if result:
            break
        if proc.poll() is not None:
            time.sleep(0.3)     # 给读线程一点时间收尾
            for line in list(lines):
                if line.startswith("RESULT "):
                    result = json.loads(line[len("RESULT "):])
            break
        time.sleep(0.2)

    try:
        proc.kill()
    except Exception:  # noqa: BLE001
        pass

    if not result and lines:
        result = {"error": "未拿到 RESULT", "output": lines[-6:]}
    return result


def scenario_guard() -> None:
    section("[1] 接管浏览器时的外部协议跳转")

    server, port = start_probe_server()
    probe_url = f"http://127.0.0.1:{port}/probe"
    try:
        result = run_probe(probe_url)
    finally:
        server.shutdown()

    if "error" in result:
        check("探测程序正常退出并返回结果", False, str(result)[:200])
        return

    check("探测程序正常退出并返回结果", "blocked" in result, str(result)[:160])

    blocked = result.get("blocked") or []
    urls = [item.get("url", "") for item in blocked]
    kinds = {item.get("kind", "") for item in blocked}

    check(
        "douyin:// 跳转被拦下（不再交给系统 → 不弹商店）",
        any(u.startswith("douyin://") for u in urls),
        f"实际拦截：{urls}",
    )
    check(
        "snssdk1128://（window.open 拉起 App）被拦下",
        any(u.startswith("snssdk1128://") for u in urls),
        f"实际拦截：{urls}",
    )
    check(
        "拦截发生在导航阶段（will-navigate / popup）",
        bool(kinds & {"navigate", "popup", "frame", "redirect"}),
        f"实际类型：{kinds}",
    )
    check(
        "页面没有被跳到自定义协议上",
        str(result.get("finalUrl", "")).startswith("http://127.0.0.1"),
        f"最终 URL：{result.get('finalUrl')}",
    )


def scenario_allowlist() -> None:
    section("[2] 白名单本身：不能误伤正常地址")

    sys.path.insert(0, str(UI / "electron"))
    # security.js 依赖 electron 模块，这里只测纯函数，用 node 跑更直接
    node = UI / "node_modules" / "electron" / "dist" / "electron.exe"
    script = (
        "const {isAllowedUrl} = require(process.argv[1]);"
        "const cases = process.argv.slice(2);"
        "console.log('RESULT ' + JSON.stringify(cases.map("
        "u => [u, isAllowedUrl(u)])));"
    )
    cases = [
        "https://www.douyin.com/user/self",
        "http://127.0.0.1:8000/__browser_view",
        "about:blank",
        "douyin://minis/webview",
        "snssdk1128://feed",
        "ms-windows-store://home",
        "javascript:alert(1)",
        "data:text/html,<h1>hi</h1>",
        "blob:https://www.douyin.com/abc",
        "",
    ]
    exe = UI / "node_modules" / "electron" / "dist" / "electron.exe"
    if not exe.exists():
        skip("白名单单测（security.js 的 isAllowedUrl）", "Electron 未安装")
        return

    env = clean_env()
    env["ELECTRON_RUN_AS_NODE"] = "1"   # 这一项就是要以 Node 模式跑纯函数
    proc = subprocess.run(
        [str(exe), "-e", script, str(UI / "electron" / "security.js"), *cases],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, cwd=str(ROOT), timeout=60,
    )
    line = ""
    for raw in (proc.stdout or "").splitlines():
        if raw.startswith("RESULT "):
            line = raw[len("RESULT "):]
    if not line:
        check("白名单函数可独立运行", False, (proc.stdout or proc.stderr)[:200])
        return

    table = dict(json.loads(line))
    check("https 放行", table.get("https://www.douyin.com/user/self") is True)
    check("本机 http 放行（内嵌视图占位页要用）",
          table.get("http://127.0.0.1:8000/__browser_view") is True)
    check("about:blank 放行（任务间会停在这里）", table.get("about:blank") is True)
    check("douyin:// 拦截", table.get("douyin://minis/webview") is False)
    check("snssdk1128:// 拦截", table.get("snssdk1128://feed") is False)
    check("ms-windows-store:// 拦截", table.get("ms-windows-store://home") is False)
    check("javascript: 拦截", table.get("javascript:alert(1)") is False)
    check("data: 顶层导航拦截（远程页面换壳钓鱼的手法）",
          table.get("data:text/html,<h1>hi</h1>") is False)
    check("blob: 导航拦截（本项目没有一处靠它导航）",
          table.get("blob:https://www.douyin.com/abc") is False)
    check("空地址拦截", table.get("") is False)


def scenario_no_spellcheck_shells() -> None:
    section("[3] Windows 启动后不落拼写空壳目录")
    shells = find_spellcheck_shells(ROOT)
    detail = "，".join(
        repr(str(path.relative_to(ROOT)).encode("unicode_escape").decode("ascii"))
        for path in shells
    )
    check("协议守卫启动真实 Electron 后，仓库根没有拼写空壳目录", not shells, detail)


if __name__ == "__main__":
    print("=" * 62)
    print("外部协议守卫测试（真实 Electron 加载主动唤起 App 的页面）")
    print("=" * 62)
    scenario_allowlist()
    scenario_guard()
    scenario_no_spellcheck_shells()
    finish()
