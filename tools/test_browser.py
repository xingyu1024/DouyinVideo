# -*- coding: utf-8 -*-
"""浏览器适配器测试：自拉浏览器时到底选中了哪一个，以及日志首屏怎么报它。

打包设计稿 r2 决定不往包里放 Playwright Chromium（打包态永远走 CDP 接管
Electron 自带的那一个），于是 `_launch_own()` 只剩 CLI 与诊断工具在用。
它按三级回退找浏览器，这里逐档验选择逻辑，并守住"不翻 PATH"那条约束——
WindowsApps 里的 chrome.exe 是商店存根，执行了不启动浏览器而是弹商店。
最后一节管日志首屏：接管模式若照旧只查内置 Chromium，会写出误导人的「未找到」。

不起真浏览器：launch 的参数用一个假 playwright 截下来看。

运行：.venv/Scripts/python.exe tools/test_browser.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import adapters.browser as browser_mod  # noqa: E402

PASSED = 0
FAILED = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"  [OK]   {name}")
    else:
        FAILED += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    return path


# ---------------------------------------------------------------- 假 playwright


class FakePage:
    def __init__(self) -> None:
        self.init_scripts: List[str] = []

    def add_init_script(self, script: str) -> None:
        self.init_scripts.append(script)


class FakeContext:
    def __init__(self, holder: Dict[str, Any], **kwargs: Any) -> None:
        holder["context"] = kwargs
        self.kwargs = kwargs

    def add_cookies(self, cookies: List[Dict[str, Any]]) -> None:
        pass

    def new_page(self) -> FakePage:
        return FakePage()


class FakeBrowser:
    def __init__(self, launch_kwargs: Dict[str, Any], holder: Dict[str, Any]) -> None:
        self.launch_kwargs = launch_kwargs
        self.holder = holder

    def new_context(self, **kwargs: Any) -> FakeContext:
        return FakeContext(self.holder, **kwargs)


class FakeChromium:
    """把 launch / new_context 的参数都留在 holder 里，供断言取用。"""

    def __init__(self, holder: Dict[str, Any]) -> None:
        self.holder = holder

    def launch(self, **kwargs: Any) -> FakeBrowser:
        self.holder["launch"] = kwargs
        return FakeBrowser(kwargs, self.holder)


class FakePlaywright:
    """假到只够走完 _launch_own：不建页面、不发请求。"""

    def __init__(self, holder: Dict[str, Any]) -> None:
        self.chromium = FakeChromium(holder)


class FakeSync:
    def __init__(self, holder: Dict[str, Any]) -> None:
        self.holder = holder

    def start(self) -> FakePlaywright:
        return FakePlaywright(self.holder)


def capture_launch(
    executable: Optional[str],
    channel: Optional[str],
    settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """在给定 find_chromium / system_browser_channel 结果下跑一遍 _launch_own，
    返回 {"launch": …, "context": …} 两组参数。"""
    holder: Dict[str, Any] = {}
    saved = (browser_mod.sync_playwright, browser_mod.find_chromium,
             browser_mod.system_browser_channel)
    browser_mod.sync_playwright = lambda: FakeSync(holder)
    browser_mod.find_chromium = lambda *a, **kw: executable
    browser_mod.system_browser_channel = lambda *a, **kw: channel
    try:
        browser = browser_mod.PlaywrightBrowser(
            settings=settings or {}, headless=True
        )
        browser._launch_own()
        return holder
    finally:
        (browser_mod.sync_playwright, browser_mod.find_chromium,
         browser_mod.system_browser_channel) = saved


# ---------------------------------------------------------------- 1 find_chromium

print("\n【1】find_chromium：项目内 browsers/ 的取法")

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    check("空目录返回 None", browser_mod.find_chromium(root) is None)

    touch(root / "browsers/chromium-1100/chrome-win64/chrome.exe")
    found = browser_mod.find_chromium(root)
    check("单个版本能命中",
          found is not None and Path(found) == root / "browsers" / "chromium-1100"
          / "chrome-win64" / "chrome.exe", str(found))

    touch(root / "browsers/chromium-1200/chrome-win64/chrome.exe")
    found = browser_mod.find_chromium(root)
    check("多版本取版本号最大的", found is not None and "chromium-1200" in found, str(found))

    (root / "browsers/chromium-1300/chrome-win64").mkdir(parents=True)
    found = browser_mod.find_chromium(root)
    check("只有版本目录没有 exe 不算命中",
          found is not None and "chromium-1200" in found, str(found))

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    legacy = touch(root / "Chrome/chrome.exe")
    check("老布局 Chrome/chrome.exe 仍兼容",
          browser_mod.find_chromium(root) == str(legacy))

# ------------------------------------------------- 2 system_browser_channel

print("\n【2】system_browser_channel：系统浏览器的查找范围")

with tempfile.TemporaryDirectory() as tmp:
    empty = str(Path(tmp) / "nothing")
    check("哪儿都没有时返回 None",
          browser_mod.system_browser_channel([empty]) is None)

with tempfile.TemporaryDirectory() as tmp:
    pf = Path(tmp)
    touch(pf / "Microsoft/Edge/Application/msedge.exe")
    check("装了 Edge 返回 msedge",
          browser_mod.system_browser_channel([str(pf)]) == "msedge")

with tempfile.TemporaryDirectory() as tmp:
    pf = Path(tmp)
    touch(pf / "Google/Chrome/Application/chrome.exe")
    check("只装 Chrome 返回 chrome",
          browser_mod.system_browser_channel([str(pf)]) == "chrome")

with tempfile.TemporaryDirectory() as tmp:
    pf = Path(tmp)
    touch(pf / "Google/Chrome/Application/chrome.exe")
    touch(pf / "Microsoft/Edge/Application/msedge.exe")
    check("两个都有时 Edge 优先（Windows 必带，更稳）",
          browser_mod.system_browser_channel([str(pf)]) == "msedge")

with tempfile.TemporaryDirectory() as tmp:
    pf86, local = Path(tmp) / "pf86", Path(tmp) / "local"
    touch(local / "Google/Chrome/Application/chrome.exe")
    check("用户目录下的 Chrome 也能找到",
          browser_mod.system_browser_channel([str(pf86), str(local)]) == "chrome")

with tempfile.TemporaryDirectory() as tmp:
    pf = Path(tmp)
    (pf / "Microsoft/Edge/Application/msedge.exe").mkdir(parents=True)
    check("同名目录不算可执行文件",
          browser_mod.system_browser_channel([str(pf)]) is None)

with tempfile.TemporaryDirectory() as tmp:
    pf = Path(tmp)
    touch(pf / "Microsoft/Edge/Application/msedge.exe")
    check("空 root 字符串不炸",
          browser_mod.system_browser_channel(["", str(pf)]) == "msedge")

# ------------------------------------------------- 3 默认 roots 取自环境变量

print("\n【3】默认查找根来自 Program Files / LOCALAPPDATA，而不是 PATH")

with tempfile.TemporaryDirectory() as tmp:
    pf = Path(tmp)
    touch(pf / "Microsoft/Edge/Application/msedge.exe")
    saved_env = {k: os.environ.get(k) for k in
                 ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA", "PATH")}
    try:
        os.environ["PROGRAMFILES"] = str(pf)
        os.environ["PROGRAMFILES(X86)"] = str(pf / "nope")
        os.environ["LOCALAPPDATA"] = str(pf / "nope")
        # 往 PATH 上塞一个 chrome.exe：默认实现不该看见它
        bindir = touch(Path(tmp) / "bindir" / "chrome.exe").parent
        os.environ["PATH"] = str(bindir) + os.pathsep + (saved_env.get("PATH") or "")
        check("默认参数会读 PROGRAMFILES",
              browser_mod.system_browser_channel() == "msedge")
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

# ------------------------------------------------- 4 _launch_own 的三级回退

print("\n【4】_launch_own：内置 → 系统 channel → Playwright registry")

kwargs = capture_launch(executable="C:/proj/browsers/chromium-1200/chrome-win64/chrome.exe",
                        channel="msedge")["launch"]
check("有内置 Chromium 时优先用它",
      str(kwargs.get("executable_path", "")).endswith("chrome.exe")
      and kwargs.get("channel") is None, str(kwargs))
check("内置模式下 headless 照旧透传", kwargs.get("headless") is True, str(kwargs))
check("反自动化开关没丢",
      "--disable-blink-features=AutomationControlled" in (kwargs.get("args") or []),
      str(kwargs.get("args")))

kwargs = capture_launch(executable=None, channel="msedge")["launch"]
check("没内置时用系统浏览器的 channel",
      kwargs.get("channel") == "msedge" and kwargs.get("executable_path") is None,
      str(kwargs))

kwargs = capture_launch(executable=None, channel=None)["launch"]
check("两者都没有时两个参数都为空，交给 Playwright registry",
      kwargs.get("channel") is None and kwargs.get("executable_path") is None,
      str(kwargs))

result = capture_launch(executable=None, channel="chrome",
                        settings={"user_agent": "UA-FOR-TEST"})
check("换到系统浏览器后 UA 仍被覆写（Edge/Chrome 的真实 UA 不会泄漏出去）",
      result["launch"].get("channel") == "chrome"
      and result["context"].get("user_agent") == "UA-FOR-TEST", str(result))

# ------------------------------------------------- 5 日志首屏报的是哪台浏览器

print("\n【5】日志「浏览器」一行跟着实际会走的那条路")

import app.container as container_mod  # noqa: E402


def capture_header_line(executable, channel, cdp_endpoint=None) -> str:
    saved = (browser_mod.find_chromium, browser_mod.system_browser_channel)
    browser_mod.find_chromium = lambda *a, **kw: executable
    browser_mod.system_browser_channel = lambda *a, **kw: channel
    try:
        return container_mod._browser_for_log(cdp_endpoint)
    finally:
        (browser_mod.find_chromium, browser_mod.system_browser_channel) = saved


check("接管外部实例时直接说明，不去查内置 Chromium",
      capture_header_line("C:/x/chrome.exe", None, "http://127.0.0.1:9222").startswith(
          "接管外部实例"), capture_header_line(None, None, "http://127.0.0.1:9222"))

check("CLI 命中内置 Chromium 时报路径",
      capture_header_line("C:/proj/chrome.exe", "msedge") == "C:/proj/chrome.exe",
      capture_header_line("C:/proj/chrome.exe", "msedge"))

check("CLI 走系统浏览器时报 channel 而不是「未找到」",
      capture_header_line(None, "msedge") == "系统浏览器 msedge",
      capture_header_line(None, "msedge"))

check("三级都没有才落到「未找到」", "未找到" in capture_header_line(None, None),
      capture_header_line(None, None))

# ============================================================ 【6】
print("\n【6】冻结内核缺 cdp_endpoint：明确报错，不去自拉浏览器（打包设计稿 M3）")

_LAUNCHED: List[bool] = []


def _spy_launch(self) -> None:
    _LAUNCHED.append(True)
    self.page = "stub"


browser_mod.PlaywrightBrowser._launch_own = _spy_launch

_saved_frozen = browser_mod.IS_FROZEN
try:
    browser_mod.IS_FROZEN = True
    _LAUNCHED.clear()
    try:
        browser_mod.PlaywrightBrowser().ensure_ready()
        check("冻结态无接管目标会抛错", False, "没抛异常")
    except RuntimeError as exc:
        msg = str(exc)
        check("报错而不是静默失败", True)
        check("说清要走外壳（提到 --cdp-port）", "--cdp-port" in msg, msg)
        check("指向界面启动，不叫用户去装浏览器",
              "不要直接运行" in msg and "playwright install" not in msg.lower(), msg)
    check("冻结态没有去碰 _launch_own", _LAUNCHED == [], str(_LAUNCHED))

    # 同一份冻结代码，只要给了接管目标就必须放行——否则打包版根本跑不起来
    _ATTACHED: List[str] = []
    browser_mod.PlaywrightBrowser._attach_remote = lambda self: (
        _ATTACHED.append(self._cdp_endpoint) or setattr(self, "page", "stub"))
    _LAUNCHED.clear()
    try:
        browser_mod.PlaywrightBrowser(cdp_endpoint="http://127.0.0.1:9333").ensure_ready()
    except Exception:
        pass  # 假 page 没有 .on()，走到这里已经说明放行成功
    check("冻结态有接管目标时走接管、不拦",
          _ATTACHED == ["http://127.0.0.1:9333"] and _LAUNCHED == [],
          f"attached={_ATTACHED} launched={_LAUNCHED}")

    browser_mod.IS_FROZEN = False
    _LAUNCHED.clear()
    try:
        browser_mod.PlaywrightBrowser().ensure_ready()
    except Exception:
        pass  # 假 page 上没有 .on()，报错无所谓——这里只验有没有走到 _launch_own
    check("源码态照旧走三级回退", _LAUNCHED == [True], str(_LAUNCHED))
finally:
    browser_mod.IS_FROZEN = _saved_frozen

# ============================================================ 汇总

print("\n" + "=" * 60)
print(f"结果：通过 {PASSED}，失败 {FAILED}")
print("=" * 60)
sys.exit(1 if FAILED else 0)
