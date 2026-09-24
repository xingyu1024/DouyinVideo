# -*- coding: utf-8 -*-
"""给 Electron 界面拍一张截图（调整样式后肉眼复核用）。

原理：主窗口也是一个 CDP target，先按 API 地址认出它，再用 Playwright 截图。
顺带能验证「界面真的渲染出来了」而不是白屏。

逐页截图请用 tools/ui_probe.py。

用法：
    python tools/screenshot_ui.py [输出路径]
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.test_ui_e2e import Desktop  # noqa: E402
from tools.ui_probe import attach, collect_errors, snapshot  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "images" / "ui-preview.png"

    desktop = Desktop()
    print("启动 Electron…")
    desktop.start()
    if not desktop.wait_ready():
        print("外壳启动失败")
        for line in desktop.lines[-15:]:
            print("   ", line)
        desktop.stop()
        return 1

    playwright = browser = None
    try:
        playwright, browser, page = attach(desktop.cdp_port, desktop.api_base)
        errors = collect_errors(page)
        page.wait_for_timeout(2500)  # 等 Vue 首屏数据到位
        snapshot(page, out)
        print(f"已截图：{out}  ({out.stat().st_size} bytes)")
        if errors:
            print("控制台报错：")
            for line in errors[:10]:
                print("   -", line[:200])
        return 0
    except ImportError:
        print("需要 playwright 才能截图")
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"截图失败：{type(exc).__name__}: {exc}")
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
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/IM", "electron.exe"], capture_output=True)


if __name__ == "__main__":
    sys.exit(main())
