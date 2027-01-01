# -*- coding: utf-8 -*-
"""浏览器适配器测试：自拉浏览器时到底选中了哪一个，以及日志首屏怎么报它。

打包设计稿 r2 决定不往包里放 Playwright Chromium（打包态永远走 CDP 接管
Electron 自带的那一个），于是 `_launch_own()` 只剩 CLI 与诊断工具在用。
它按三级回退找浏览器，这里逐档验选择逻辑，并守住"不翻 PATH"那条约束——
WindowsApps 里的 chrome.exe 是商店存根，执行了不启动浏览器而是弹商店。
最后一节管日志首屏：接管模式若照旧只查内置 Chromium，会写出误导人的「未找到」。
第 7 节管 `_bootstrap` 的收尾：登录成功后个人页自己还会跳一次，那一次打断曾经
把整次初始化判成失败，于是界面横幅永远停在「等待登录」而账号卡已经显示已登录。

不起真浏览器：launch 的参数用一个假 playwright 截下来看。

运行：.venv/Scripts/python.exe tests/test_browser.py
"""

from __future__ import annotations

import inspect
import json
import os
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import adapters.browser as browser_mod  # noqa: E402

from tests.testkit import check, finish, section  # noqa: E402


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

section("【1】find_chromium：项目内 browsers/ 的取法")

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

section("【2】system_browser_channel：系统浏览器的查找范围")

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

section("【3】默认查找根来自 Program Files / LOCALAPPDATA，而不是 PATH")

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

section("【4】_launch_own：内置 → 系统 channel → Playwright registry")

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

section("【5】日志「浏览器」一行跟着实际会走的那条路")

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
section("【6】冻结内核缺 cdp_endpoint：明确报错，不去自拉浏览器（打包设计稿 M3）")

_LAUNCHED: List[bool] = []


def _spy_launch(self) -> None:
    _LAUNCHED.append(True)
    self.page = "stub"


# 存下真身：这两个是**类属性**，不还原会一直污染后面所有用例（包括别的套件里
# 那些以为拿到的是真实现的断言）。
_saved_launch_own = browser_mod.PlaywrightBrowser._launch_own
_saved_attach_remote = browser_mod.PlaywrightBrowser._attach_remote
browser_mod.PlaywrightBrowser._launch_own = _spy_launch

_saved_frozen = browser_mod.IS_FROZEN
try:
    browser_mod.IS_FROZEN = True
    _LAUNCHED.clear()
    frozen_error = None
    try:
        browser_mod.PlaywrightBrowser().ensure_ready()
    except RuntimeError as exc:
        frozen_error = exc
    msg = str(frozen_error) if frozen_error else ""
    check("报错而不是静默失败", frozen_error is not None, "没抛异常")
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
    browser_mod.PlaywrightBrowser._launch_own = _saved_launch_own
    browser_mod.PlaywrightBrowser._attach_remote = _saved_attach_remote

# ============================================================ 【7】
section("【7】_bootstrap 收尾：页面自己在跳时不许把登录成功的会话判成失败")

_REAL_PARK_ERROR = (
    'Page.goto: Navigation to "about:blank" is interrupted by another '
    'navigation to "https://www.douyin.com/user/self"\n'
    "Call log:\n  - navigating to \"about:blank\", waiting until \"load\""
)


class ParkInterruptPage:
    """假页面：登录完成后抖音的个人页自己发生一次客户端跳转，
    于是"把视图停回空白页"那次 goto 被 Playwright 看成被打断。

    报错文本取自 2026-09-25 打包版真机日志（portable，扫码登录后 4 秒）。
    """

    def __init__(self) -> None:
        self.url = "https://www.douyin.com/user/self"
        self.visited: List[str] = []

    def _park(self, url: str) -> bool:
        return url == "about:blank"

    def goto(self, url: str, **kwargs: Any) -> None:
        self.visited.append(url)
        if self._park(url):
            raise browser_mod.PlaywrightError(_REAL_PARK_ERROR)
        self.url = url

    def wait_for_function(self, *args: Any, **kwargs: Any) -> None:
        pass


class CleanParkPage(ParkInterruptPage):
    """对照：空白页停得进去（没有并发跳转）。"""

    def _park(self, url: str) -> bool:
        return False


class StateCtx:
    """只记状态流转，够看清"横幅最后停在哪一格"。"""

    def __init__(self) -> None:
        self.states: List[str] = []
        self.logs: List[Any] = []

    def state(self, name: str, label: str = "") -> None:
        self.states.append(name)

    def log(self, message: str, level: str = "info") -> None:
        self.logs.append((level, message))

    def is_stopped(self) -> bool:
        return False


class NoSleep:
    """_bootstrap 里有两处 sleep(2)；测试不等真秒，但要知道它睡过几次。"""

    def __init__(self) -> None:
        self.count = 0

    def __enter__(self) -> "NoSleep":
        import time as _time

        class Shim:
            time = staticmethod(_time.time)

            def sleep(_self, seconds):  # noqa: N805
                self.count += 1

        self._saved = browser_mod.time
        browser_mod.time = Shim()
        return self

    def __exit__(self, *exc: Any) -> None:
        browser_mod.time = self._saved


def run_bootstrap(page: ParkInterruptPage, logged_in: bool = True) -> StateCtx:
    ctx = StateCtx()
    browser = browser_mod.PlaywrightBrowser(settings={}, context=ctx)
    browser._attached = True
    browser.page = page
    browser._store_has_login = lambda: logged_in
    browser.read_self_profile = lambda: None
    browser.refresh_cookies = lambda quiet=False: 0
    with NoSleep():
        try:
            browser._bootstrap()
        except Exception as exc:  # noqa: BLE001
            ctx.states.append(f"raised:{type(exc).__name__}")
    return ctx


parked = ParkInterruptPage()
ctx = run_bootstrap(parked)
check("登录已同步后，parking 被页面自己的跳转打断不该让整次初始化失败",
      not any(s.startswith("raised:") for s in ctx.states), str(ctx.states))
check("横幅最终落到 idle（停在 waiting_login 就是用户看到的'明明登录了却还等登录'）",
      ctx.states[-1] == "idle", str(ctx.states))
check("仍然尝试过把视图停回空白页（不是靠删掉这一步蒙过去）",
      "about:blank" in parked.visited, str(parked.visited))

ok_page = ParkInterruptPage()
ok_page.url = "about:blank"

ctx_ok = run_bootstrap(CleanParkPage())
check("没有打断时照常走到 idle 并停在空白页",
      ctx_ok.states[-1] == "idle", str(ctx_ok.states))

# 受限环境里的 E2E 要跳过外站导航，但仍必须走完接管后的收尾并进入 idle。
_saved_bootstrap_mode = os.environ.get(browser_mod.BOOTSTRAP_MODE_ENV)
try:
    os.environ[browser_mod.BOOTSTRAP_MODE_ENV] = browser_mod.BOOTSTRAP_SKIP
    offline_page = ParkInterruptPage()
    offline_ctx = run_bootstrap(offline_page)
    check("离线引导开关跳过所有页面导航",
          offline_page.visited == [], str(offline_page.visited))
    check("离线引导仍把状态推进到 idle",
          offline_ctx.states[-1] == "idle", str(offline_ctx.states))
finally:
    if _saved_bootstrap_mode is None:
        os.environ.pop(browser_mod.BOOTSTRAP_MODE_ENV, None)
    else:
        os.environ[browser_mod.BOOTSTRAP_MODE_ENV] = _saved_bootstrap_mode

# 同类问题的护栏：_bootstrap 里再来一次裸 page.goto 就会再犯同一个错。
# 这条不扫源码就守不住——运行时看不出少了哪一次导航。
_bootstrap_src = inspect.getsource(browser_mod.PlaywrightBrowser._bootstrap)
check("_bootstrap 里不许出现裸 page.goto（打断一律走 _safe_goto / home）",
      "self.page.goto(" not in _bootstrap_src,
      [ln.strip() for ln in _bootstrap_src.splitlines() if "self.page.goto(" in ln])

# ============================================================ 【8】
section("【8】初始化半途失败要回滚：不留半死状态、不泄漏驱动")

_ABORT_STOPS: List[str] = []
# 每次真的走进 _attach_remote 记一笔端点：这样"失败后重试有没有再走一遍初始化"
# 有实测对象，不用靠"又抛了一次异常"倒推。
_ATTACH_TRIES: List[str] = []


class _FakePlaywright:
    """只实现 _abort_init 会用到的那一个方法。"""

    def stop(self) -> None:
        _ABORT_STOPS.append("stopped")


def _attach_then_fail(self) -> None:
    # 真机现场：connect_over_cdp 成功、self.browser 已经有值，但列表里找不到
    # 带标记的页面（Electron 还没把内嵌视图的占位页加载出来就会这样）。
    # 这里记下每次被调用的端点，【8】末尾那条"重试真的再走一次初始化"就靠它判。
    _ATTACH_TRIES.append(self._cdp_endpoint)
    self.playwright = _FakePlaywright()
    self.browser = "cdp-browser"
    raise RuntimeError("内嵌浏览器里没有找到标记页面")


_saved_attach2 = browser_mod.PlaywrightBrowser._attach_remote
try:
    browser_mod.PlaywrightBrowser._attach_remote = _attach_then_fail
    probe = browser_mod.PlaywrightBrowser(cdp_endpoint="http://127.0.0.1:9333")
    raised = False
    try:
        probe.ensure_ready()
    except RuntimeError:
        raised = True
    check("半途失败会抛出去", raised, "没抛异常")
    check("失败后没有留下 browser/page 残值",
          probe.browser is None and probe.page is None,
          f"browser={probe.browser!r} page={probe.page!r}")
    check("失败后停掉了 Playwright 驱动（不泄漏连接）",
          _ABORT_STOPS == ["stopped"], str(_ABORT_STOPS))
    check("失败后不算就绪（下一次还能重来）", probe._ready is False)

    # 关键回归：以前 ensure_ready 用 `browser is not None` 早返回，于是重试时
    # 看着"已就绪"直接返回，而 set_cdp_endpoint 又以"已就绪"为由拒绝重连——
    # 用户被卡到只能重启内核。现在两个判据都改看 _ready / 真连接。
    try:
        probe.set_cdp_endpoint("http://127.0.0.1:9334")
        check("失败后还能重新指定接管目标", probe._cdp_endpoint.endswith(":9334"),
              probe._cdp_endpoint)
    except RuntimeError as exc:
        check("失败后还能重新指定接管目标", False, str(exc))
    tries_before = len(_ATTACH_TRIES)
    try:
        probe.ensure_ready()
    except RuntimeError:
        pass  # 桩每次都失败，这里要判的是"有没有真的再走一遍初始化"，不是抛没抛
    check("失败后重试会真的再走一次初始化",
          len(_ATTACH_TRIES) == tries_before + 1,
          f"attach 尝试次数 {tries_before} → {len(_ATTACH_TRIES)}")
finally:
    browser_mod.PlaywrightBrowser._attach_remote = _saved_attach2

section("【9】响应缓冲只留可能是接口数据的那些")


class _FakeResponse:
    def __init__(self, url: str, status: int = 200, content_type: str = "") -> None:
        self.url = url
        self.status = status
        self.headers = {"content-type": content_type} if content_type else {}

    def body(self) -> str:
        return "{}"


_resp_browser = browser_mod.PlaywrightBrowser()
for _fake in (
    _FakeResponse("https://www.douyin.com/aweme/v1/web/aweme/post/", 200,
                  "application/json; charset=utf-8"),
    _FakeResponse("https://p3.douyinpic.com/a.jpeg", 200, "image/jpeg"),
    _FakeResponse("https://sf.douyin.com/app.js", 200, "text/javascript"),
    _FakeResponse("https://sf.douyin.com/site.css", 200, "text/css"),
    _FakeResponse("https://www.douyin.com/no-content-type", 200),
    _FakeResponse("https://www.douyin.com/aweme/v1/web/aweme/post/", 403,
                  "application/json"),
):
    _resp_browser._on_response(_fake)

_kept = [r.url for r in _resp_browser._responses]
check("JSON 接口响应被留下", any("aweme/post" in u for u in _kept), str(_kept))
# 图片/JS/CSS 是页面上数量最多的响应，留它们只是把我们自己的列表撑大几千项
# （长会话内存的账在订阅上，不在这里 —— 见【16】与 `_set_response_capture`）
check("图片/JS/CSS 不再留存", not any(
    u.endswith((".jpeg", ".js", ".css")) for u in _kept), str(_kept))
check("拿不到 content-type 时照旧留存（宁可多留不改行为）",
      any("no-content-type" in u for u in _kept), str(_kept))
check("非 200 不留", len(_kept) == 2, str(_kept))
_taken_json = _resp_browser.take_responses("aweme/post")
check("取走匹配项后只移除匹配项", len(_taken_json) == 1
      and len(_resp_browser._responses) == 1
      and "no-content-type" in _resp_browser._responses[0].url,
      str([r.url for r in _resp_browser._responses]))
_taken_other = _resp_browser.take_responses("no-content-type")
check("未匹配响应保留到下次取走，取完后缓冲清空",
      len(_taken_other) == 1 and _resp_browser._responses == [],
      str(_resp_browser._responses))

# ============================================================ 账号个人页取数

section("adapters/self_profile：用库里那份 cookie 读账号的昵称与头像")

import json as _json  # noqa: E402
import urllib.parse as _urlparse  # noqa: E402

from adapters.self_profile import extract_ssr_data, fetch_self_profile  # noqa: E402

_SELF_USER = {"userInfo": {"user": {
    "nickname": "小明", "secUid": "sec-1",
    "avatarThumb": "//p3.douyinpic.com/a.jpeg"}}}


def _self_page(script_id: str, payload, urlencoded: bool = True) -> str:
    body = _urlparse.quote(_json.dumps(payload)) if urlencoded else _json.dumps(payload)
    return (f'<html><head><script id="{script_id}" type="application/json">'
            f"{body}</script></head></html>")


check("RENDER_DATA（URL 编码过）能取出来",
      extract_ssr_data(_self_page("RENDER_DATA", _SELF_USER)) == _SELF_USER)
check("_ROUTER_DATA（没编码）也能取出来",
      extract_ssr_data(_self_page("_ROUTER_DATA", _SELF_USER, urlencoded=False))
      == _SELF_USER)
check("别的 script 不算数", extract_ssr_data(_self_page("OTHER_DATA", _SELF_USER)) is None)
check("空页 / 不是 JSON 都给 None 而不是抛",
      extract_ssr_data("") is None
      and extract_ssr_data('<script id="RENDER_DATA">not json</script>') is None)
check("库里没 cookie 时根本不该发请求", fetch_self_profile("") is None)


class _SelfOpener:
    """假 requests：只记调用，返回一整页 HTML。"""

    def __init__(self, html):
        self.html = html
        self.calls: list = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = type("_Resp", (), {"encoding": "utf-8"})()
        response.text = self.html
        return response


class _BoomOpener:
    def get(self, url, **kwargs):
        raise RuntimeError("连接被重置")


_opener = _SelfOpener(_self_page("RENDER_DATA", _SELF_USER))
_profile = fetch_self_profile("sessionid=x; ttwid=y", opener=_opener)
check("读到昵称，斜杠开头的头像补成 https",
      bool(_profile) and _profile["nickname"] == "小明"
      and _profile["avatar_url"] == "https://p3.douyinpic.com/a.jpeg", str(_profile))
check("请求打的是个人页、带上了 cookie 头",
      len(_opener.calls) == 1
      and _opener.calls[0][0].endswith("/user/self")
      and _opener.calls[0][1]["headers"].get("cookie") == "sessionid=x; ttwid=y",
      str(_opener.calls))
check("登录墙（SSR 里没有本人节点）给 None 而不是抛",
      fetch_self_profile("a=b", opener=_SelfOpener("<html></html>")) is None)
check("网络异常也吞成 None（读不到头像不是故障）",
      fetch_self_profile("a=b", opener=_BoomOpener()) is None)

# ---- PlaywrightBrowser.read_self_profile：页面停在个人页时那条老路径
#    这里钉的是一个**静默失效**：方法名一度写成 AuthorInfo.from_ssr（不存在），
#    AttributeError 被方法里那个裸 except 吞掉，于是昵称从来没同步成功过。


class _SelfLocation:
    def __init__(self, url):
        self.url = url


_self_probe = browser_mod.PlaywrightBrowser()
_self_probe.front_page_data = lambda: _SELF_USER
_self_probe.page = _SelfLocation("https://www.douyin.com/user/self")
check("个人页在场时读出昵称与头像（不再是被吞掉的 AttributeError）",
      _self_probe.read_self_profile()
      == {"nickname": "小明", "avatar_url": "https://p3.douyinpic.com/a.jpeg"},
      str(_self_probe.read_self_profile()))
_self_probe.page = _SelfLocation("https://www.douyin.com/")
check("页面不在个人页时不给数据", _self_probe.read_self_profile() is None)

# ============================================================ 【13】
section("【13】detect_captcha：认不出就当真没有，绝不让探测本身把任务带崩")

# 这条判据没有真机验证样本可量（要撞上一次风控才算数），所以能钉的只有它的**姿势**：
# 命中→True、没有→False、页面不在→False、评估抛异常→False。
# 误报会把用户凭空叫到屏幕前，漏报只是回到老路（重试到超时报错），所以默认必须保守。


class _CaptchaHandle:
    def __init__(self, result):
        self.result = result
        self.disposed = False

    def json_value(self):
        return {"value": self.result}

    def dispose(self):
        self.disposed = True


class _CaptchaPage:
    def __init__(self, result=None, boom=False, url=""):
        self.result = result
        self.boom = boom
        self.url = url
        self.calls = 0
        self.timeouts: List[Optional[int]] = []
        self.handles: List[_CaptchaHandle] = []

    def wait_for_function(self, expression, timeout=None):
        self.calls += 1
        self.timeouts.append(timeout)
        if self.boom:
            raise RuntimeError("页面在跳转，wait_for_function 没接上")
        handle = _CaptchaHandle(self.result)
        self.handles.append(handle)
        return handle


_probe = browser_mod.PlaywrightBrowser()
_probe.page = None
check("没有页面时回 False（不抛）", _probe.detect_captcha() is False)

_captcha_page = _CaptchaPage(True)
_probe.page = _captcha_page
check("探测命中时报 True", _probe.detect_captcha() is True)
check("detect_captcha 的页面求值带超时上界",
      _captcha_page.timeouts == [browser_mod.PAGE_EVAL_TIMEOUT_MS]
      and _captcha_page.handles[-1].disposed is True,
      str((_captcha_page.timeouts, _captcha_page.handles[-1].disposed)))

_probe.page = _CaptchaPage(False)
check("探测没命中时报 False", _probe.detect_captcha() is False)

_probe.page = _CaptchaPage(boom=True)
check("评估抛异常（页面正在跳、被导航打断）也只当没有验证",
      _probe.detect_captcha() is False)

# 第 ⓪ 类特征：地址本身就是验证页。这条是纯 Python 判据，能拿真地址形状钉，
# 不像 DOM 那三条只能钉姿势 —— 风控接管时验证组件常藏在影子节点里，DOM 三条
# 一条都不命中，只有地址骗不了人。
_probe.page = _CaptchaPage(False, url="https://verify.zijieapi.com/captcha/home")
check("地址被风控跳到验证域时报 True（DOM 三条都没命中的那种）",
      _probe.detect_captcha() is True)
_probe.page = _CaptchaPage(False, url="https://www.douyin.com/captcha/_____tmd_____/punish")
check("路径里那一段 /captcha/ 同样算", _probe.detect_captcha() is True)
# 误报的代价是把用户凭空叫到屏幕前，所以正常页面必须一条都不碰：
# 作品页 / 主页 / 带 verify 字样的**查询串**（抖音自己的参数）都不算。
for _u in ("https://www.douyin.com/user/MS4wLjABAAAA",
           "https://www.douyin.com/video/7001?previous_page=app_code_link",
           "https://www.douyin.com/hot?verify_token=abc123",
           "https://sf1-cdn-tos.douyinstatic.com/obj/verify-lib.js",
           ""):
    _probe.page = _CaptchaPage(False, url=_u)
    check(f"正常地址不误报：{_u[:52] or '(空)'}", _probe.detect_captcha() is False)

# ============================================================ 【14】
section("【14】接管目标认页面：只认环回上那张占位页，url 里带过这段串的不算")

# 原来是 `marker in page.url` 的子串判定。接管拿到的那个上下文是**带着登录态的**，
# 认错页面等于把登录态交给一个不相干的站点，所以路径要逐字对、域必须是环回。
_view_probe = browser_mod.PlaywrightBrowser()
_MARKED = [
    ("http://127.0.0.1:53124/__browser_view", True),
    ("http://127.0.0.1:53124/__browser_view?from=shell", True),
    ("http://127.0.0.1:53124/__browser_view/", True),
    ("http://localhost:5173/__browser_view", True),
    ("http://[::1]:8000/__browser_view", True),
    # 下面这些是子串判定会认错的那些
    ("https://www.douyin.com/user/x?back=__browser_view", False),
    ("https://www.douyin.com/__browser_view", False),
    ("http://127.0.0.1:53124/__browser_view_evil", False),
    ("http://127.0.0.1:53124/other", False),
    ("file:///C:/x/__browser_view", False),
    ("javascript:alert(1)//__browser_view", False),
    ("", False),
]
for _url, _want in _MARKED:
    check(f"标记页判定{'认' if _want else '不认'}：{_url[:52] or '(空)'}",
          _view_probe._is_marker_page(_url) is _want, _url)

_custom = browser_mod.PlaywrightBrowser(attach_marker="my_view")
check("自定义标记（诊断工具 --marker）跟着自己的值走，不写死那一个",
      _custom._is_marker_page("http://127.0.0.1:9/my_view") is True
      and _custom._is_marker_page("http://127.0.0.1:9/__browser_view") is False)

# ============================================================ 【15】
section("【15】惰性建连上锁：几个线程同时要浏览器，只建一次")

# 内核里靠"所有碰 Playwright 的操作都排在那颗单线程 executor 上"挡住了并发，
# CLI 与诊断工具不走那条队。没有这把锁时，两个线程各自 connect_over_cdp，
# 后一次把前一次的驱动句柄盖掉，留下一个没人负责停的 Playwright 驱动。
_saved_bootstrap_env = os.environ.get(browser_mod.BOOTSTRAP_MODE_ENV)
os.environ[browser_mod.BOOTSTRAP_MODE_ENV] = browser_mod.BOOTSTRAP_SKIP
_saved_attach3 = browser_mod.PlaywrightBrowser._attach_remote
_CONNECTS: List[str] = []


class _StubViewPage:
    def on(self, *args: Any, **kwargs: Any) -> None:
        pass


def _slow_attach(self) -> None:
    _CONNECTS.append(self._cdp_endpoint)
    time.sleep(0.3)          # 留出"其余线程也在等建连"的窗口
    self.page = _StubViewPage()
    self._attached = True


browser_mod.PlaywrightBrowser._attach_remote = _slow_attach
try:
    _CONNECTS.clear()
    _locked = browser_mod.PlaywrightBrowser(cdp_endpoint="http://127.0.0.1:9400")
    _threads = [threading.Thread(target=_locked.ensure_ready) for _ in range(4)]
    for _t in _threads:
        _t.start()
    for _t in _threads:
        _t.join(timeout=15)
    check("四个线程同时要浏览器，只建连一次", len(_CONNECTS) == 1, str(_CONNECTS))
    check("等到后面的那几个拿到的是同一份就绪状态", _locked._ready is True)

    # 半途失败的回滚不能被锁吃掉：第一次没连上，下一次还得真的重连
    _CONNECTS.clear()
    _failed = browser_mod.PlaywrightBrowser(cdp_endpoint="http://127.0.0.1:9401")
    _boom = [True]

    def _attach_once(self) -> None:
        _CONNECTS.append(self._cdp_endpoint)
        if _boom[0]:
            raise RuntimeError("第一次连不上")
        self.page = _StubViewPage()
        self._attached = True

    browser_mod.PlaywrightBrowser._attach_remote = _attach_once
    try:
        for _ in range(2):
            try:
                _failed.ensure_ready()
            except RuntimeError:
                pass
        check("建连失败后下一次会重连（锁没有把失败态留成就绪）",
              len(_CONNECTS) == 2 and _failed._ready is False, str(_CONNECTS))
        _boom[0] = False
        _CONNECTS.clear()
        _failed.ensure_ready()
        check("重连成功才算就绪", _failed._ready is True and len(_CONNECTS) == 1,
              str(_CONNECTS))
    finally:
        browser_mod.PlaywrightBrowser._attach_remote = _slow_attach
finally:
    browser_mod.PlaywrightBrowser._attach_remote = _saved_attach3
    if _saved_bootstrap_env is None:
        os.environ.pop(browser_mod.BOOTSTRAP_MODE_ENV, None)
    else:
        os.environ[browser_mod.BOOTSTRAP_MODE_ENV] = _saved_bootstrap_env

# ============================================================ 【16】
section("【16】响应订阅按任务开关：不取数的一趟，一条网络对象都不该搬进内核")


class _SubPage:
    """只记订阅账的假页面。

    Playwright 是**订阅制**的：页面上有了第一个 response 监听器，驱动侧才发
    `updateSubscription`，从此每条网络请求都建一对 Request/Response 搬进内核，
    且只有驱动发 `__dispose__` 才摘牌（页面活着就不发）。所以"有没有监听器"
    不是效率问题，而是这条搬运线开不开着 —— 检测更新那种只读 SSR 的一趟
    压根不调用 `take_responses`，却为每位主播几百条子资源付了对象钱。
    """

    def __init__(self) -> None:
        self.handlers: List[Any] = []
        self.subscribes = 0
        self.unsubscribes = 0

    def on(self, event: str, handler: Any) -> None:
        self.handlers.append(handler)
        self.subscribes += 1

    def remove_listener(self, event: str, handler: Any) -> None:
        if handler in self.handlers:
            self.handlers.remove(handler)
            self.unsubscribes += 1


_pages: List[_SubPage] = []
_saved_attach16 = browser_mod.PlaywrightBrowser._attach_remote
_saved_bootstrap16 = browser_mod.PlaywrightBrowser._bootstrap


def _fake_attach16(self) -> None:
    """每次建连都给一张全新的空白页（重接换的就是整个 page）。"""
    page = _SubPage()
    _pages.append(page)
    self.page = page
    self._attached = True


browser_mod.PlaywrightBrowser._attach_remote = _fake_attach16
browser_mod.PlaywrightBrowser._bootstrap = lambda self: None
try:
    _cap = browser_mod.PlaywrightBrowser(cdp_endpoint="http://127.0.0.1:9600")
    _cap.ensure_ready()
    _p0 = _pages[-1]
    check("没暂停时一建连就挂着监听器（老行为）", _p0.subscribes == 1 and bool(_p0.handlers),
          str(_p0.subscribes))
    _cap._responses = ["建连期间攒下的占位响应"]
    _cap.suspend_response_capture()
    check("摘订阅：监听器从页面上取下", _p0.unsubscribes == 1 and not _p0.handlers,
          str((_p0.subscribes, _p0.unsubscribes, _p0.handlers)))
    check("摘订阅：顺手丢掉已攒的缓冲（没人会在这趟里取它）", _cap._responses == [],
          str(_cap._responses))
    _cap.suspend_response_capture()
    check("再摘一次不多发（幂等）", _p0.unsubscribes == 1, str(_p0.unsubscribes))
    _cap.resume_response_capture()
    check("挂回订阅：监听器重新在页面上", _p0.subscribes == 2 and bool(_p0.handlers),
          str((_p0.subscribes, len(_p0.handlers))))
    _cap.resume_response_capture()
    check("再挂一次不多挂（幂等）", _p0.subscribes == 2, str(_p0.subscribes))

    _no_page = browser_mod.PlaywrightBrowser()
    _no_page.suspend_response_capture()      # 还没建连就摘：只能记标志，不能碰页面
    _no_page.resume_response_capture()
    check("没有页面时开关也不炸", _no_page.page is None and not _no_page._responses)

    # ② 断连重接会重新走一遍 `ensure_ready`，而暂停态必须跟着新页面继续：
    #    半批偷偷开始发货，就又涨回每批一百多 MB
    _paused = browser_mod.PlaywrightBrowser(cdp_endpoint="http://127.0.0.1:9601")
    _paused.suspend_response_capture()
    _paused.ensure_ready()
    _p1 = _pages[-1]
    check("暂停中建起来的连接不挂监听器", _p1.subscribes == 0 and not _p1.handlers,
          str(_p1.subscribes))
    _paused.resume_response_capture()
    check("恢复时在当下这张页面上补挂", _p1.subscribes == 1 and bool(_p1.handlers),
          str(_p1.subscribes))

    # ③ 换掉的是一张空白页：留着"上次已经挂过了"的印象，重接回来的页面就没人挂
    #    监听器，而采集那条路的症状是静默取不到数
    _live = browser_mod.PlaywrightBrowser(cdp_endpoint="http://127.0.0.1:9602")
    _live.ensure_ready()
    _live._abort_init()                    # 断连复位：页面没了、_ready 也清了
    _live.resume_response_capture()        # 此刻没连接，只该把暂停标志解掉
    _live.ensure_ready()                   # 重接
    _p2 = _pages[-1]
    check("重接回来的新页面按当下状态挂回监听器",
          _p2.subscribes == 1 and bool(_p2.handlers), str(_p2.subscribes))
finally:
    browser_mod.PlaywrightBrowser._attach_remote = _saved_attach16
    browser_mod.PlaywrightBrowser._bootstrap = _saved_bootstrap16

# ============================================================ 【17】
section("【17】页面求值有超时、is_alive 探 page、page 失效后真正重连")


class _EvalHandle:
    def __init__(self, payload: Any) -> None:
        self.payload = payload
        self.disposed = False

    def json_value(self) -> Any:
        return {"value": self.payload}

    def dispose(self) -> None:
        self.disposed = True


class _EvalPage:
    """只实现有界求值所需接口的假页面。"""

    def __init__(self, result: Any = None, *, values: Optional[List[Any]] = None,
                 closed: bool = False, error: Optional[BaseException] = None) -> None:
        self.result = result
        self.values = list(values) if values is not None else None
        self.closed = closed
        self.error = error
        self.url = "https://www.douyin.com/user/self"
        self.calls: List[Any] = []
        self.handles: List[_EvalHandle] = []

    def is_closed(self) -> bool:
        return self.closed

    def wait_for_function(self, expression: str, timeout: Optional[int] = None) -> _EvalHandle:
        self.calls.append((expression, timeout))
        if self.error is not None:
            raise self.error
        value = self.values.pop(0) if self.values else self.result
        handle = _EvalHandle(value)
        self.handles.append(handle)
        return handle


class _EvalBrowser:
    def __init__(self, connected: bool = True) -> None:
        self.connected = connected

    def is_connected(self) -> bool:
        return self.connected


_eval_probe = browser_mod.PlaywrightBrowser()
_eval_probe.page = _EvalPage({"ok": 1})
check("_evaluate_page 走 wait_for_function、带超时并释放句柄",
      _eval_probe._evaluate_page("() => ({ok: 1})") == {"ok": 1}
      and _eval_probe.page.calls[-1][1] == browser_mod.PAGE_EVAL_TIMEOUT_MS
      and "value" in _eval_probe.page.calls[-1][0]
      and _eval_probe.page.handles[-1].disposed is True,
      str(_eval_probe.page.calls))

_timeout_err = browser_mod.PlaywrightTimeoutError("Timeout 5000ms exceeded")
_eval_probe.page = _EvalPage(error=_timeout_err)
try:
    _eval_probe._evaluate_page("() => true", timeout_ms=123)
    _eval_raised: Optional[BaseException] = None
except BaseException as exc:  # noqa: BLE001
    _eval_raised = exc
check("_evaluate_page 超时会抛出而不是无限挂起", _eval_raised is _timeout_err)

_front_timeout = browser_mod.PlaywrightBrowser()
_front_timeout.page = _EvalPage(error=_timeout_err)
try:
    _front_timeout.front_page_data()
    _front_raised: Optional[BaseException] = None
except BaseException as exc:  # noqa: BLE001
    _front_raised = exc
check("front_page_data 遇到页面无响应会抛出超时（交给断连恢复）",
      _front_raised is _timeout_err)

_front_err_page = _EvalPage({"errorText": "账号已被封禁", "raw": None})
_front_err = browser_mod.PlaywrightBrowser()
_front_err.page = _front_err_page
check("front_page_data 通过一次有界求值识别错误页",
      _front_err.front_page_data() == {"_error": "账号已被封禁"}
      and _front_err_page.calls[-1][1] == browser_mod.PAGE_EVAL_TIMEOUT_MS,
      str(_front_err_page.calls))

_front_data_page = _EvalPage(values=[
    {"errorText": "", "raw": None},
    urllib.parse.quote(json.dumps({"user": {"nickname": "小明"}})),
])
_front_data = browser_mod.PlaywrightBrowser()
_front_data.page = _front_data_page
check("front_page_data 的 RENDER_DATA 兜底仍能解析",
      _front_data.front_page_data() == {"user": {"nickname": "小明"}},
      str(_front_data_page.calls))

_alive = browser_mod.PlaywrightBrowser()
_alive._ready = True
_alive.browser = _EvalBrowser(True)
_alive.page = _EvalPage(True)
check("is_alive 探活页面成功返回 True 且带超时",
      _alive.is_alive() is True
      and _alive.page.calls[-1][1] == browser_mod.PAGE_PROBE_TIMEOUT_MS,
      str(_alive.page.calls))

_alive.page = _EvalPage(True, closed=True)
check("page 已关闭时 is_alive 返回 False（即使 browser 仍显示已连接）",
      _alive.browser.is_connected() is True and _alive.is_alive() is False)

_alive.page = _EvalPage(error=_timeout_err)
check("page 探活超时时 is_alive 返回 False", _alive.is_alive() is False)

_alive.browser = _EvalBrowser(False)
_alive.page = _EvalPage(True)
check("browser 断开时 is_alive 返回 False", _alive.is_alive() is False)

_alive._ready = False
_alive.browser = _EvalBrowser(True)
check("未就绪时 is_alive 返回 False", _alive.is_alive() is False)

_old_page = _EvalPage(True, closed=True)
_reconnect_browser = browser_mod.PlaywrightBrowser(cdp_endpoint="http://127.0.0.1:9700")
_reconnect_browser._ready = True
_reconnect_browser.browser = _EvalBrowser(True)
_reconnect_browser.page = _old_page
_connects17: List[str] = []
_saved_attach17 = browser_mod.PlaywrightBrowser._attach_remote
_saved_bootstrap17 = browser_mod.PlaywrightBrowser._bootstrap


def _fake_attach17(self) -> None:
    _connects17.append(self._cdp_endpoint)
    self.browser = _EvalBrowser(True)
    self.page = _EvalPage(True)
    self._attached = True


browser_mod.PlaywrightBrowser._attach_remote = _fake_attach17
browser_mod.PlaywrightBrowser._bootstrap = lambda self: None
try:
    _alive_before = _reconnect_browser.is_alive()
    _reconnected = _reconnect_browser.reconnect()
    check("page 失效时 is_alive 为 False，reconnect 真正重建 CDP 连接",
          _alive_before is False and _reconnected is True
          and _connects17 == ["http://127.0.0.1:9700"]
          and _reconnect_browser.page is not _old_page
          and _reconnect_browser.is_alive() is True,
          str((_alive_before, _reconnected, _connects17)))
finally:
    browser_mod.PlaywrightBrowser._attach_remote = _saved_attach17
    browser_mod.PlaywrightBrowser._bootstrap = _saved_bootstrap17

# ============================================================ 汇总

finish()
