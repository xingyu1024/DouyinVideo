# -*- coding: utf-8 -*-
"""
内嵌浏览器 CDP 诊断：确认 Playwright 接管后看到的是不是真的登录分区。

**为什么要有这个脚本**（2026-09-24 的真实事故）：
Electron 的浏览器视图跑在 `persist:douyin` 分区里，登录态就住在
`%APPDATA%/<app>/Partitions/douyin/Network/Cookies`。用户明明扫码登录成功了
（那个文件里 sessionid 在），界面却显示"未登录"，内核日志写着
"Cookie 已更新（0 条）"。要判断是"内核读错了上下文"还是"浏览器真没 cookie"，
只能连上去亲眼看 —— 猜是猜不出来的。

用法：
    python tools/diagnose_browser_cdp.py --port 9635

只做只读操作：连上去数一数每个上下文里有多少 cookie、有没有登录凭据。
不改任何文件、不写用户的配置库。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.netutil import clear_proxy_env  # noqa: E402

# 抖音的登录凭据：有这几个才算真登录（ttwid/odin_tt 之类是匿名也会发的）
LOGIN_KEYS = ("sessionid", "sessionid_ss", "sid_tt", "sid_guard", "uid_tt",
              "passport_csrf_token")


def describe(context, index: int) -> None:
    try:
        cookies = context.cookies()
    except Exception as exc:  # noqa: BLE001
        print(f"  上下文 #{index}: 读 cookie 失败 -> {exc}")
        return
    names = sorted({c.get("name", "") for c in cookies})
    hits = [n for n in names if n in LOGIN_KEYS]
    print(f"  上下文 #{index}: {len(cookies)} 条 cookie，页面 {len(context.pages)} 个")
    for page in context.pages:
        print(f"      - {page.url[:90]}")
    print(f"      登录凭据：{hits or '无'}")
    if names:
        print(f"      全部字段：{', '.join(names[:20])}{' …' if len(names) > 20 else ''}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="内嵌浏览器 CDP cookie 诊断")
    parser.add_argument("--port", type=int, required=True, help="Electron 的 CDP 端口")
    parser.add_argument("--marker", default="__browser_view",
                        help="浏览器视图页面地址的标记")
    args = parser.parse_args(argv)

    clear_proxy_env()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("未安装 playwright，请先 pip install playwright")
        return 2

    endpoint = f"http://127.0.0.1:{args.port}"
    print(f"连接 {endpoint} …")
    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(endpoint, timeout=30000)
        contexts = browser.contexts
        print(f"共 {len(contexts)} 个上下文")
        for index, context in enumerate(contexts):
            describe(context, index)

        pages = [p for c in contexts for p in c.pages]
        target = next((p for p in pages if args.marker in (p.url or "")), None)
        print()
        if target is None:
            print(f"未找到带标记「{args.marker}」的页面（共 {len(pages)} 个页面）")
            for page in pages[:8]:
                print(f"   - {page.url[:90]}")
        else:
            print(f"浏览器视图页面：{target.url[:90]}")
            try:
                got = target.context.cookies()
            except Exception as exc:  # noqa: BLE001
                print(f"  该页面所在上下文读 cookie 失败：{exc}")
                got = []
            names = sorted({c.get("name", "") for c in got})
            hits = [n for n in names if n in LOGIN_KEYS]
            print(f"  该上下文 cookie {len(got)} 条，登录凭据：{hits or '无'}")
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
