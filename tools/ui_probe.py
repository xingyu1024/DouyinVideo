# -*- coding: utf-8 -*-
"""界面探针：用 CDP 连上真实 Electron 窗口，切页、断言、截图。

为什么单独成文件：`test_ui_e2e.py`（测链路）和 `screenshot_ui.py`（看外观）
需要做同一件事——找到主窗口那个 target、切到某个页面、顺便收集控制台报错。
两处各写一份的话，界面一改（比如导航结构变化）就得改两个地方。

约定：界面上的导航项带 `data-view="<key>"`，页面根节点带 `data-page="<key>"`。
这不是为了好看，而是给探针一个稳定的锚点——按文字找按钮会随文案变化而失效。

用法：
    python tools/ui_probe.py            # 逐页截图到 docs/images/
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.netutil import clear_proxy_env  # noqa: E402

# 与 AppShell.vue 的 NAV 对应（四个页面，日志已并入设置的诊断区）
VIEWS: List[Tuple[str, str]] = [
    ("home", "主页"),
    ("authors", "主页清单"),
    ("records", "下载记录"),
    ("settings", "设置"),
]

# 首页是 hash 路由的默认页，切回去要用「点导航」以外的方式时备用
HOME_VIEW = "home"

# 控制台里这些不算问题（Chromium 在 Electron 里常见的噪音）
IGNORED_CONSOLE = (
    "Autofill",
    "DevTools",
    "Electron Security Warning",
    "Download the Vue Devtools",
)


def attach(cdp_port: int, api_base: str):
    """连上 Electron 的调试端口，返回主窗口的 page。"""
    clear_proxy_env()
    from playwright.sync_api import sync_playwright

    playwright = sync_playwright().start()
    browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{cdp_port}")
    wanted = api_base.rstrip("/")
    for context in browser.contexts:
        for page in context.pages:
            url = (page.url or "").rstrip("/")
            if "__browser_view" in url:
                continue
            if url.startswith(wanted):
                return playwright, browser, page
    playwright.stop()
    raise RuntimeError("没有在 CDP targets 里找到主窗口")


def collect_errors(page: Any) -> List[str]:
    """注册控制台监听，返回一个会不断被填充的列表。"""
    errors: List[str] = []

    def on_console(message: Any) -> None:
        if message.type != "error":
            return
        text = message.text or ""
        if any(token in text for token in IGNORED_CONSOLE):
            return
        errors.append(text)

    page.on("console", on_console)
    page.on("pageerror", lambda exc: errors.append(f"[pageerror] {exc}"))
    return errors


def switch(page: Any, key: str, settle: int = 320) -> bool:
    """点导航切页，返回目标页面是否真的挂载出来了。"""
    target = page.locator(f'[data-view="{key}"]')
    if not target.count():
        return False
    target.first.click()
    page.wait_for_timeout(settle)
    return page.locator(f'[data-page="{key}"]').count() > 0


def snapshot(page: Any, path: Path, width: int = 1440, height: int = 900) -> None:
    page.set_viewport_size({"width": width, "height": height})
    page.wait_for_timeout(320)
    path.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(path))


# --------------------------------------------------------------------------
# 关键交互态：只看四个页面的默认样子是不够的，下面这些状态才是容易出问题的地方
# （弹窗在原生浏览器视图之上、筛选后的空行、浅色主题下的对比度……）。
# 每一项都是「做一步 → 截一张 → 还原」，跑完界面状态跟跑之前一致。
# --------------------------------------------------------------------------


def scene(page: Any, out_dir: Path, name: str, label: str, steps: Any) -> bool:
    """执行一段交互并截图；失败只报告，不中断整轮探针。"""
    try:
        steps()
        snapshot(page, out_dir / f"ui-{name}.png")
        size = (out_dir / f"ui-{name}.png").stat().st_size
        print(f"  [OK] {label:<8} ui-{name}.png  {size} bytes")
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"  [跳过] {label} -> {type(exc).__name__}: {exc}")
        return False


def extra_scenes(page: Any, out_dir: Path) -> List[str]:
    """逐页截图之后再补几张「有数据 / 弹窗 / 浅色」的图。"""
    missed: List[str] = []

    def go(key: str) -> None:
        if not switch(page, key, settle=520):
            raise RuntimeError(f'没切到 {key} 页')

    # 主页清单：有数据的一页（链接列截断、操作列三个图标、失败行的小红点）
    def authors_with_rows() -> None:
        go("authors")
        page.wait_for_selector('[data-test="authors-table"] tbody tr', timeout=6000)

    if not scene(page, out_dir, "authors-rows", "清单行", authors_with_rows):
        missed.append("authors-rows")

    # 筛选到「失败」：这是唯一会出现小红点 + 悬停原因的态
    def authors_failed() -> None:
        page.locator('[data-filter="failed"]').first.click()
        page.wait_for_timeout(520)

    if scene(page, out_dir, "authors-failed", "失败筛选", authors_failed):
        scene(page, out_dir, "authors-tip", "失败原因", lambda: (
            page.locator('[data-test="err-dot"]').first.hover(),
            page.wait_for_timeout(760),
        ))
        page.locator('[data-filter="all"]').first.click()
        page.wait_for_timeout(420)

    # 修改对话框：只允许三个字段，且必须盖住原生浏览器视图（靠遮罩计数而不是 z-index）
    def edit_dialog() -> None:
        page.locator('[data-test="row-edit"]').first.click()
        page.wait_for_selector('[data-test="edit-save"]', timeout=5000)
        page.wait_for_timeout(420)

    if scene(page, out_dir, "dialog-edit", "修改弹窗", edit_dialog):
        try:
            page.locator('[data-test="edit-cancel"]').first.click()
            page.wait_for_timeout(420)
        except Exception:  # noqa: BLE001
            page.keyboard.press("Escape")

    # 加入主播弹窗：一个链接框 + 识别结果。填上主页链接才截——空框时「加入」是禁用的，
    # 看不出这条链路的样子（识别出的类型和可点状态都在这张图里）。
    def add_dialog() -> None:
        page.locator('[data-test="authors-add"]').first.click()
        page.wait_for_selector('[data-test="author-add-ok"]', timeout=5000)
        page.locator('[data-test="author-add-url"] input').fill(
            "https://www.douyin.com/user/MS4wLjABAAAAprobe")
        page.wait_for_timeout(420)

    if scene(page, out_dir, "dialog-add", "加入弹窗", add_dialog):
        try:
            page.locator('[data-test="author-add-cancel"]').first.click()
            page.wait_for_timeout(420)
        except Exception:  # noqa: BLE001
            page.keyboard.press("Escape")

    # 下载记录：作品明细标签（默认停在任务历史，明细那张表从没被看过）
    def record_items() -> None:
        go("records")
        page.locator('[data-test="record-tabs"] .n-tabs-tab').nth(1).click()
        page.wait_for_timeout(520)

    if not scene(page, out_dir, "records-items", "作品明细", record_items):
        missed.append("records-items")

    # 设置 → 数据与诊断：出问题时才看的分区，信息密度最高、最容易乱
    def diagnostics_tab() -> None:
        go("settings")
        page.locator('[data-test="nav-diagnostics"]').first.click()
        page.wait_for_timeout(620)

    if not scene(page, out_dir, "settings-diagnostics", "数据与诊断", diagnostics_tab):
        missed.append("settings-diagnostics")

    # 浅色主题：深色是默认，浅色这条路上最容易出现"深底配深字"
    def to_light() -> None:
        go("settings")
        page.locator('[data-test="nav-appearance"]').first.click()
        page.wait_for_timeout(420)
        page.locator('[data-test="theme-select"]').first.click()
        page.wait_for_timeout(360)
        page.locator(".n-base-select-option").last.click()
        page.wait_for_timeout(680)

    def to_dark() -> None:
        page.locator('[data-test="theme-select"]').first.click()
        page.wait_for_timeout(360)
        page.locator(".n-base-select-option").first.click()
        page.wait_for_timeout(560)

    if scene(page, out_dir, "settings-light", "浅色设置", to_light):
        def light_authors() -> None:
            go("authors")
            page.wait_for_timeout(560)

        scene(page, out_dir, "authors-light", "浅色清单", light_authors)
        try:
            go("settings")
            page.locator('[data-test="nav-appearance"]').first.click()
            page.wait_for_timeout(480)
            to_dark()
        except Exception as exc:  # noqa: BLE001
            print(f"  [注意] 没切回深色主题：{exc}")

    return missed


def main() -> int:
    sys.path.insert(0, str(ROOT))
    from tools.test_ui_e2e import Desktop  # noqa: E402

    out_dir = ROOT / "docs" / "images"
    desktop = Desktop()
    print("启动 Electron…")
    desktop.start()
    if not desktop.wait_ready():
        print("外壳启动失败")
        for line in desktop.lines[-20:]:
            print("   ", line)
        desktop.stop()
        return 1

    playwright = browser = None
    try:
        playwright, browser, page = attach(desktop.cdp_port, desktop.api_base)
        errors = collect_errors(page)
        page.wait_for_timeout(2200)  # 等首屏数据到位

        failed = []
        for key, label in VIEWS:
            if not switch(page, key):
                failed.append(f"{label}({key})")
                continue
            snapshot(page, out_dir / f"ui-{key}.png")
            size = (out_dir / f"ui-{key}.png").stat().st_size
            print(f"  [OK] {label:<8} ui-{key}.png  {size} bytes")

        # 顺手截一张整窗（含标题栏），用来核对窗口外观
        snapshot(page, out_dir / "ui-preview.png", width=1440, height=900)

        print("\n关键交互态：")
        missed = extra_scenes(page, out_dir)
        failed.extend(missed)

        if errors:
            print("\n控制台报错：")
            for line in errors[:12]:
                print("   -", line[:200])
        else:
            print("\n控制台无报错")
        if failed:
            print(f"\n以下页面没切过去：{', '.join(failed)}")
            return 1
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"探针失败：{type(exc).__name__}: {exc}")
        return 1
    finally:
        try:
            if browser:
                browser.close()
        except Exception:  # noqa: BLE001
            pass
        if playwright:
            playwright.stop()
        desktop.stop()
        import subprocess

        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/IM", "electron.exe"], capture_output=True)


if __name__ == "__main__":
    sys.exit(main())
