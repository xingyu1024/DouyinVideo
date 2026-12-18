# -*- coding: utf-8 -*-
"""
UI 端到端联调：真的把 Electron 拉起来，验证「外壳 → 内核 → 浏览器」整条链路。

最关键的一项是 **接管浏览器**：POC 阶段验证的是独立的最小 Electron 工程，
这里验证的是真实外壳（主窗口 + 内嵌视图同时在 /json/list 里）能不能被认出来。

界面部分（第 5 节）刻意按 **Naive UI 的类名 + data-test 锚点** 定位，不用文案：
上一版按 `.titlebar` / `.mode` 这类自研类名找元素，重构后这些类名全没了，
一改界面测试就整体失效 —— 锚点是给测试用的稳定契约，文案是给人看的。

用法：
    python tests/test_ui_e2e.py            # 用构建产物 ui/dist
    python tests/test_ui_e2e.py --dev      # 开发模式（需先起 vite）

注意：本机会被清掉 *_PROXY 环境变量（同 append 到 POC 的教训）。
`DY_DATA_ROOT` 指到临时目录时，套件先给自己种一份最小数据（见 suites/ui_e2e/seed.py，
真库不种）；不设这个变量连的就是当前数据根里那份 `config.db`，里面有明文会话
cookie —— 所以收据一律在沙箱里取，姿势见 `docs/operations.md` §9。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.suites.ui_e2e import (  # noqa: E402
    Desktop,
    check_api_surface,
    check_interface,
    clean_env,
    seed,
)
from tests.testkit import check, find_spellcheck_shells, section, skip, summary  # noqa: E402


def main() -> int:
    args = argparse.ArgumentParser()
    args.add_argument("--dev", action="store_true", help="开发模式（需先启动 vite）")
    args.add_argument("--skip-browser", action="store_true",
                      help="跳过接管浏览器的验证（CI 里有窗口时可开）")
    args.add_argument("--skip-ui", action="store_true", help="只跑内核接口，不起探针")
    parsed = args.parse_args()

    if not (UI / "node_modules" / "electron").exists():
        print("  Electron 未安装，请先执行：cd ui && yarn install")
        return 1
    if not parsed.dev and not (UI / "dist" / "index.html").exists():
        print("  未找到构建产物，请先执行：cd ui && yarn build")
        return 1

    print("=" * 62)
    print("UI 端到端联调（真实 Electron 外壳 + Python 内核）")
    print("=" * 62)

    # 数据根被 DY_DATA_ROOT 指到别处时，先给自己种一份最小数据：媒体库与作品记录
    # 那两段的断言要"库里真有行"才成立，空库只会走到「共 0 个文件」。
    # 判定与写入都在 seed() 里（真库绝不种），跑法见 docs/operations.md §9。
    seeded = seed()
    if seeded:
        print(f"    沙箱种子：{seeded}")

    desktop = Desktop(dev=parsed.dev)
    desktop.start()
    try:
        if not desktop.wait_ready():
            print("\n  外壳启动失败，输出如下：")
            for line in desktop.lines[-25:]:
                print("   ", line)
            return 1

        print(f"    内核 {desktop.api_base}  CDP {desktop.cdp_port}")

        section("【1】内核与界面")
        # 令牌的去处：只经 stdin 交给内核，argv 与外壳日志里都不该再有它
        # （以前这条就是从那行 argv 里抠出来的，见 harness.py）。
        check("令牌没有出现在外壳的任何输出里",
              desktop.token not in "\n".join(desktop.lines),
              f"{desktop.token[:6]}…出现在输出里")
        status, health = desktop.call("GET", "/api/health")
        check("内核健康检查通过", health.get("ok") is True, f"{status} {health}")
        check("已打开真实配置库", "config.db" in str(health.get("db", "")),
              str(health.get("db")))
        check("Cookie 数量可读", isinstance(health.get("cookies"), int),
              str(health.get("cookies")))

        status, page = desktop.call("GET", "/")
        body = page.decode("utf-8") if isinstance(page, bytes) else ""
        if isinstance(page, bytes) or not isinstance(page, dict):
            body = str(page)
        check("界面由内核托管并返回", status in (200, 0) or '<div id="app">' in body,
              f"status={status}")
        check("dist 静态资源存在", (UI / "dist" / "index.html").exists())

        status, boot = desktop.call("GET", "/api/bootstrap")
        check("bootstrap 返回", status == 200 and bool(boot.get("settings")), str(status))
        check("设置分组齐全", len(boot.get("settings", {}).get("groups", [])) >= 4,
              str([g["name"] for g in boot.get("settings", {}).get("groups", [])]))
        check("每个设置项都带默认值（供「恢复默认」）",
              all("default" in item
                  for group in boot.get("settings", {}).get("groups", [])
                  for item in group.get("items", [])),
              "有设置项缺 default 字段")
        check("文件名规则可读", len(boot.get("name_rule", {}).get("items", [])) >= 4)
        check("bootstrap 带上了系统信息",
              bool(boot.get("system", {}).get("save_dir")),
              str(boot.get("system"))[:160])

        check_api_surface(desktop)

        section("【3】内嵌浏览器（POC 的核心结论）")
        if parsed.skip_browser:
            skip("内嵌浏览器接管与导航", "命令行要了 --skip-browser")
        else:
            status, result = desktop.call("POST", "/api/browser/attach",
                                          {"port": desktop.cdp_port}, timeout=60)
            check("Python 接管了窗口内的浏览器视图",
                  result.get("ok") is True and result.get("attached") is True,
                  str(result)[:300])
            if result.get("ok"):
                _, again = desktop.call("GET", "/api/health")
                check("health 里标记为已接管", again.get("attached") is True, str(again))

                # 打开一个本地可控页面，验证 evaluate / 读响应体能力真的可用
                _, opened = desktop.call("POST", "/api/browser/open",
                                         {"url": (desktop.api_base + "/__browser_view")},
                                         timeout=60)
                check("可以让视图导航到指定页面", opened.get("ok") is True, str(opened)[:200])
                check("导航后 URL 正确", "__browser_view" in str(opened.get("url", "")),
                      str(opened)[:200])

        section("【4】日志与系统信息")
        status, logs = desktop.call("GET", "/api/logs")
        check("能列出日志文件", isinstance(logs.get("rows"), list), str(logs)[:160])

        status, info = desktop.call("GET", "/api/system/info")
        check("系统信息接口可用",
              status == 200 and bool(info.get("save_dir")), str(info)[:200])
        check("系统信息里带了调试端口（诊断区要显示）",
              isinstance(info.get("cdp_port"), int), str(info.get("cdp_port")))

        if parsed.skip_ui:
            section("【5】界面渲染（已按要求跳过）")
        else:
            check_interface(desktop)

        section("【6】退出")
        _, shot = desktop.call("POST", "/api/system/shutdown")
        check("退出指令被接受", shot.get("ok") is True, str(shot)[:160])
    finally:
        desktop.stop()
        shells = find_spellcheck_shells(UI)
        detail = "，".join(
            repr(str(path.relative_to(UI)).encode("unicode_escape").decode("ascii"))
            for path in shells
        )
        check("产品外壳启动后，ui/ 里没有拼写空壳目录", not shells, detail)

    return summary()


if __name__ == "__main__":
    sys.exit(main())
