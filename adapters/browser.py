# -*- coding: utf-8 -*-
"""
浏览器适配器：Playwright 实现 BrowserPort。

业务代码（core/services）只认识 BrowserPort 里那几个方法，
因此将来想换成 DrissionPage、Selenium 或纯接口抓取，只要再写一个适配器。

相比旧代码的改进：
- 自拉浏览器（仅 CLI 与诊断工具用）按三级回退找：项目内 `browsers/` → 系统
  Edge/Chrome（Playwright channel）→ Playwright 自己的 registry。
  **打包态不走这条路**：Electron 外壳无条件传 `--cdp-port`，内核总是接管它自带的
  Chromium，所以包里不再放 `browsers/`（见打包设计稿 r2）。
- cookie 读写交给注入的 cookie_store（当前是 ConfigDB），适配器不关心存到哪。
- headless 变成可配置项（默认关闭，扫码登录需要可见窗口）。
- 支持**接管已有浏览器**（cdp_endpoint）：UI 模式下 Electron 提供一个内嵌页面，
  由本适配器 connect_over_cdp 接管。此时 close() 只断开连接，绝不关闭对方的浏览器。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.domain import AuthorInfo
from core.env import clear_proxy_env
from core.paths import APP_ROOT, IS_FROZEN
from core.ports import BrowserPort, NullContext, TaskContext
from core.protocol import BROWSER_VIEW_MARKER

# 仅端到端测试使用：受限环境可能禁止访问外网，但仍要验收 CDP 接管与标记页识别。
# 生产路径不设置这个变量，仍会打开个人页完成登录检测与账号昵称同步。
BOOTSTRAP_MODE_ENV = "DY_BROWSER_BOOTSTRAP"
BOOTSTRAP_SKIP = "skip"

# 登录检测相关的等待：_bootstrap 里导航后给页面留出落 cookie / 跳转的时间；
# _wait_for_login 用轮询而非长睡，登录一同步进库就立刻返回。
BOOTSTRAP_SETTLE = 2.0
LOGIN_POLL_INTERVAL = 1.0

# 页面 JS 求值/探活的上界（毫秒）。Playwright 的 Page.evaluate 没有 timeout 参数，
# 渲染进程无响应时会无限挂起（2027-01-01 检测更新静默 22 分钟就是这么来的）；
# wait_for_function 的超时由驱动侧 progress.race 控制，不依赖渲染进程响应。
PAGE_EVAL_TIMEOUT_MS = 5000
PAGE_PROBE_TIMEOUT_MS = 3000

try:  # 延迟到使用时再报缺失，方便单元测试导入本模块
    from playwright.sync_api import (
        Error as PlaywrightError,
        TimeoutError as PlaywrightTimeoutError,
        sync_playwright,
    )
except ImportError:  # pragma: no cover
    sync_playwright = None

    class PlaywrightError(Exception):  # type: ignore[no-redef]
        pass

    class PlaywrightTimeoutError(PlaywrightError):  # type: ignore[no-redef]
        pass


def _chromium_version(path: Path) -> int:
    """从 `.../chromium-1148/chrome-win64/chrome.exe` 里取出 1148。

    不能直接按路径字符串排序：字典序下 `chromium-1148` < `chromium-998`，
    两个版本并存时会选中更旧的那个。取不到数字给 -1，排在所有真版本前面。
    """
    for part in path.parts:
        if part.startswith("chromium-"):
            tail = part[len("chromium-"):]
            return int(tail) if tail.isdigit() else -1
    return -1


def find_chromium(root: Path = APP_ROOT) -> Optional[str]:
    """在 browsers/ 下找 chromium 可执行文件，取版本号最大的一个。"""
    candidates = sorted(
        (root / "browsers").glob("chromium-*/chrome-win64/chrome.exe"),
        key=_chromium_version,
    )
    if candidates:
        return str(candidates[-1])
    legacy = root / "Chrome" / "chrome.exe"
    return str(legacy) if legacy.exists() else None


# 系统里现成的 Chromium 内核浏览器，顺序即优先级。
# Edge 排前面：Windows 10/11 必带且删不掉，Chrome 得看用户装没装。
_SYSTEM_BROWSERS = (
    ("msedge", ("Microsoft/Edge/Application/msedge.exe",)),
    ("chrome", ("Google/Chrome/Application/chrome.exe",
                "Google/Chrome SxS/Application/chrome.exe")),
)


def system_browser_channel(roots: Optional[List[str]] = None) -> Optional[str]:
    """在系统标准安装位里找 Edge / Chrome，返回 Playwright 的 channel 名。

    channel 让 Playwright 直接驱动厂商装好的浏览器，不必 `playwright install`，
    也不必往仓库里放那几百 MB 的 browsers/。

    只查 Program Files 系列与用户 LOCALAPPDATA，**故意不去翻 PATH**：
    WindowsApps 里的 python.exe / chrome.exe 是「应用执行别名」存根，
    执行了不启动程序而是弹微软商店（findPython 那边踩过同一个坑）。
    """
    if roots is None:
        roots = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
    for channel, rel_paths in _SYSTEM_BROWSERS:
        for rel in rel_paths:
            for root in roots:
                if root and os.path.isfile(os.path.join(root, rel)):
                    return channel
    return None


def _is_verify_url(url: str) -> bool:
    """当前地址是不是被风控跳去了验证页（`detect_captcha` 的第 ⓪ 类特征）。

    只看**主机名与路径**，不看查询串：抖音自己的页面参数里可能出现 verify 字样，
    而真接管时地址一定长成 `verify.zijieapi.com/...` 或 `/captcha/...` 这样。
    """
    if not url:
        return False
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if any(seg in host for seg in ("captcha", "verify", "challenge")):
        return True
    return bool(re.search(r"/(captcha|verify|challenge)(/|$)", parts.path.lower()))


class PlaywrightBrowser(BrowserPort):
    """Playwright 浏览器封装，进程内复用同一个实例。"""

    def __init__(
        self,
        settings: Optional[Dict[str, Any]] = None,
        cookie_store: Any = None,
        context: Optional[TaskContext] = None,
        headless: Optional[bool] = None,
        cdp_endpoint: Optional[str] = None,
        attach_marker: str = "",
    ) -> None:
        self.settings = dict(settings or {})
        self.store = cookie_store
        self.ctx = context or NullContext()
        self._headless = bool(headless) if headless is not None else bool(
            int(self.settings.get("headless", 0) or 0)
        )
        # 接管模式：浏览器由外部（Electron）持有，本类只连线
        self._cdp_endpoint = cdp_endpoint or ""
        self._attach_marker = attach_marker or BROWSER_VIEW_MARKER
        self._attached = False

        self.playwright = None
        self.browser = None
        self.context = None
        self.page = None
        self._responses: List[Any] = []
        self._response_times: List[float] = []
        # 响应订阅的两枚状态：`_capturing` 是"页面上现在挂着监听器吗"，
        # `_capture_paused` 是"这一趟任务要不要订阅"。断线重接会换掉整个 page，
        # 建连时得照着后者决定挂不挂，否则半批偷偷开始发货。
        self._capturing = False
        self._capture_paused = False
        # 只有走完 _bootstrap 才算真就绪。不能用 `browser is not None` 当判据：
        # 连接/启动半途失败时 browser 已经有值，那样会看着"就绪"其实什么都不能用。
        self._ready = False
        # 建连那把锁（可重入：_bootstrap 会再走 _safe_goto → 回到 ensure_ready）
        self._init_lock = threading.RLock()

    @property
    def is_attached(self) -> bool:
        """True 表示浏览器是别人的，close 时不能真关。"""
        return self._attached

    def set_cdp_endpoint(self, endpoint: str) -> None:
        """切换到接管模式。只能在 ensure_ready 之前调用。"""
        if self.browser is not None:
            raise RuntimeError("浏览器已就绪，不能再切换接管目标")
        self._cdp_endpoint = endpoint or ""

    # ---------- 生命周期 ----------

    def ensure_ready(self) -> None:
        if self._ready:
            return
        if sync_playwright is None:
            raise RuntimeError("未安装 playwright，请先 pip install playwright")

        # 建连要上锁。此前只靠"所有会碰 Playwright 的操作都排到那颗单线程
        # executor 上"这条约定，但 CLI 与诊断工具（tools/diagnose_frontpage.py）
        # 不走那条队：两个线程同时进来就是两次 connect_over_cdp，后一次把前一次的
        # 驱动句柄盖掉，留下一个没人负责停的 Playwright 驱动线程。
        # 用可重入锁：_bootstrap 里还会再走 _safe_goto，那条路可能回到本方法。
        with self._init_lock:
            if self._ready:  # 排队期间别人已经建好了
                return
            try:
                if self._cdp_endpoint:
                    self._attach_remote()
                else:
                    self._reject_headless_launch()
                    self._launch_own()
            except BaseException:
                # 连接/启动没成功就回滚。不回滚会留下"self.browser 有值、self.page 为
                # None"的半死状态：下一次 ensure_ready 看着就绪直接返回，而
                # set_cdp_endpoint 又以"已就绪"为由拒绝重连 —— 用户只能重启内核，
                # 那条 CDP 连接和 Playwright 驱动也一直挂着。
                self._abort_init()
                raise

            # 新建/重接回来的是一张**全新页面**，上面还没有任何监听器：
            # 先把状态归零再按暂停标志决定挂不挂，否则上次连接留下的 True
            # 会让这里以为"已经挂过了"，采集那条路静默取不到数。
            self._capturing = False
            self._set_response_capture(not self._capture_paused)
            self._bootstrap()
            self._ready = True

    def _set_response_capture(self, enabled: bool) -> None:
        """挂上/摘掉 `response` 监听器 —— 这条订阅就是驱动发不发货的开关。

        Playwright 是按需搬运的：第一个监听器让驱动侧发 `updateSubscription`，
        从此**每一条**网络请求都在内核里建成一对 Request/Response 对象、把整段
        协议消息存进它们的初值，并登记在 `Connection._objects` 上；那份登记只有
        驱动发 `__dispose__` 才解除，而页面活着它就不发。实测「检测更新」14 位
        主播一批约 4,962 条，内核活对象 +131MB、驱动 +140MB；把监听器摘掉之后
        同一批只 +3.5MB。取不取数据是 `_responses` 那张列表的事，而**订阅本身就值
        这么多钱**，所以我们这边的过滤与排空都动不到它。

        失败只说明这条连接已经不行了：订阅状态按"没挂上"记，任务该由断连那条路
        去处理，不该让一次内存洁癖盖掉原始异常。
        """
        if self.page is None or enabled == self._capturing:
            return
        try:
            if enabled:
                self.page.on("response", self._on_response)
            else:
                self.page.remove_listener("response", self._on_response)
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"响应订阅{'挂上' if enabled else '摘掉'}失败：{exc}", "warn")
            return
        self._capturing = enabled

    def suspend_response_capture(self) -> None:
        """这一趟不取接口响应：连订阅一起摘掉，别让整页子资源搬进内核。

        给「检测更新」与「加入主页清单」用——它们只读页面 SSR，一次
        `take_responses` 都不调用。暂停态要记在标志上而不是只动页面：
        区间里若断了线重接，`ensure_ready` 会照标志决定新页面挂不挂。
        """
        self._capture_paused = True
        self._set_response_capture(False)
        self._responses = []
        self._response_times = []

    def resume_response_capture(self) -> None:
        """恢复订阅。调用方必须 `try/finally` 包住暂停区间（见 `BrowserPort`）。"""
        self._capture_paused = False
        if self._ready:
            self._set_response_capture(True)

    def _abort_init(self) -> None:
        """初始化中途失败的回滚：停掉 Playwright 驱动、把字段复位。

        **不能直接调 close()**：接管模式下 self.browser 是 Electron 的浏览器，
        close() 会连它一起关掉（整个内嵌视图黑掉）。playwright.stop() 只断开
        连接、不关远端浏览器，正好是要的效果；自己拉起的那种浏览器由驱动一并收走。
        """
        try:
            if self.playwright:
                self.playwright.stop()
        except Exception:  # noqa: BLE001 - 收尾失败不该盖住原始异常
            pass
        self.context = self.browser = self.page = self.playwright = None
        self._attached = False
        self._ready = False

    def is_alive(self) -> bool:
        """驱动 ↔ 浏览器连接和当前页面都还活着吗。

        为什么不能只信 `_ready`：它一旦置真就没人清 —— 渲染进程崩了、驱动被
        系统收走，`ensure_ready()` 照样原地返回，下一次 `goto` 才炸
        （2026-10-08 批量检测 24/120 起整批 `Connection closed while reading
        from the driver`，就是这么 0.2 秒刷完剩下 96 位的）。

        为什么也不能只信 `browser.is_connected()`：CDP 连的是 Electron 浏览器
        进程，页面 target 已关闭或渲染进程卡死时它照样返回 True。2027-01-01
        检测更新卡了 22 分钟后，剩余 97 位全部 `Target page, context or browser
        has been closed` 秒败，就是因为这里误报存活、跳过了 reconnect。现在同时
        检查 page 未关闭，并用带超时的 JS 求值探活页面本身。探针失败就是断了。
        """
        if not self._ready or self.browser is None or self.page is None:
            return False
        try:
            if not self.browser.is_connected() or self.page.is_closed():
                return False
            self._evaluate_page("() => true", timeout_ms=PAGE_PROBE_TIMEOUT_MS)
            return True
        except Exception:  # noqa: BLE001 - 问法本身失败就是断了
            return False

    def reconnect(self) -> bool:
        """断线重接：复位后重新走一遍 `ensure_ready`（接管模式即再连一次 CDP）。

        给 8 秒的等待窗口不是保守 —— 外壳那边渲染进程崩了会自动重载，视图页面
        重新加载要一两秒；不等就接，多半赶上「页面还没回来」的失败。重连成功
        后 `_bootstrap` 会重新注入 cookie、认登录态，与首次接管同一条路。
        """
        with self._init_lock:
            self._abort_init()
        deadline = time.monotonic() + 8.0
        last: Optional[BaseException] = None
        while True:
            try:
                self.ensure_ready()
                return True
            except BaseException as exc:  # noqa: BLE001 - 接不上由调用方定夺
                last = exc
                if time.monotonic() >= deadline:
                    self.ctx.log(f"重连内嵌浏览器失败：{last}", "error")
                    return False
                time.sleep(0.8)

    def _reject_headless_launch(self) -> None:
        """冻结内核没有"自己拉浏览器"这条路，缺 cdp_endpoint 就直接说清楚。

        打包态浏览器只有一个：Electron 自带的那份 Chromium，登录态也存在它的
        `persist:douyin` 分区里（决策记录 D23）。这里若真去 `_launch_own()`，
        成功与否都错——拉起一个空白浏览器只会让用户看到"明明扫过码却显示未登录"，
        而报错文案再把人往"装个 Playwright 浏览器"的方向带。所以宁可停下。
        """
        if IS_FROZEN:
            raise RuntimeError(
                "内核缺少接管目标：打包版必须由界面外壳带 --cdp-port 启动，"
                "接管 Electron 自带的浏览器。\n"
                "请从 DouyinVideo 界面启动程序，不要直接运行 douyin-kernel.exe。"
            )

    def _launch_own(self) -> None:
        """自己拉起一个浏览器：内置 Chromium → 系统 Edge/Chrome → Playwright registry。

        打包态不走这里——外壳无条件传 --cdp-port，内核总是接管 Electron 自带的
        Chromium（见 _attach_remote 与打包设计稿 r2）。这条路径服务的是 CLI 与诊断工具。
        """
        self.ctx.state("starting", "初始化浏览器")
        # 必须在 launch() **之前**清：Chromium 启动时就把 HTTP(S)_PROXY 读进去了，
        # 启动后再清对它没用（接管那条路是在 connect 之前清的，两条路要一致）。
        cleared = clear_proxy_env()
        if cleared:
            self.ctx.log(f"已临时清理代理变量：{', '.join(cleared)}")
        self.playwright = sync_playwright().start()

        executable_path = find_chromium()
        channel = None if executable_path else system_browser_channel()
        if executable_path:
            self.ctx.log(f"使用浏览器：{executable_path}")
        elif channel:
            self.ctx.log(f"未找到内置 Chromium，改用系统浏览器：{channel}")
        else:
            self.ctx.log("内置与系统浏览器都没有，回退到 Playwright 默认 registry", "warn")

        self.browser = self.playwright.chromium.launch(
            headless=self._headless,
            executable_path=executable_path,
            channel=channel,
            args=["--disable-blink-features=AutomationControlled"],
        )

        user_agent = (self.settings.get("user_agent")
                      or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/108.0.0.0 Safari/537.36")
        self.context = self.browser.new_context(
            user_agent=user_agent,
            viewport={"width": 1280, "height": 800},
        )

        cookies = self._load_cookies()
        if cookies:
            try:
                self.context.add_cookies(cookies)
                self.ctx.log(f"已加载 {len(cookies)} 条 cookie，尝试免登录", "success")
            except Exception as exc:
                self.ctx.log(f"cookie 加载失败：{exc}", "warn")
        else:
            self.ctx.state("waiting_login", "请在浏览器窗口中扫码登录")

        self.page = self.context.new_page()
        self.page.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', { get: () => undefined });"
        )

    def _is_marker_page(self, url: str) -> bool:
        """这一页是不是外壳那块浏览器视图。

        路径逐字比，不再用「url 里含 marker」判定：视图加载的就是
        `http://127.0.0.1:<端口>/__browser_view`，而子串判定允许任何一个 URL 里
        出现这段串的页面冒充接管目标（抖音页面里的一个链接、一个
        `?x=__browser_view` 的分享页都算）。接管拿到的是**带着登录态的那个
        上下文**，认错页面等于把它交给了一个不相干的站点。
        """
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            return False
        if parts.scheme not in ("http", "https"):
            return False
        host = (parts.hostname or "").lower().rstrip(".")
        if host not in ("127.0.0.1", "localhost", "::1"):
            return False
        marker = str(self._attach_marker or BROWSER_VIEW_MARKER).strip("/")
        return parts.path.rstrip("/") == f"/{marker}"

    def _attach_remote(self) -> None:
        """接管 Electron 内的浏览器视图。

        难点是「认出哪个页面」：Electron 一旦开了 remote-debugging-port，
        UI 主窗口和其它窗口都会出现在 target 列表里。约定扮演浏览器视图的那个页面
        先加载本地占位页 `/__browser_view`，这里按它逐字筛选（见 _is_marker_page）。
        """
        self.ctx.state("starting", "连接内嵌浏览器")
        cleared = clear_proxy_env()
        if cleared:
            self.ctx.log(f"已临时清理代理变量：{', '.join(cleared)}")

        self.playwright = sync_playwright().start()
        try:
            self.browser = self.playwright.chromium.connect_over_cdp(
                self._cdp_endpoint, timeout=45000
            )
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"连接内嵌浏览器失败：{exc}", "error")
            raise RuntimeError(
                f"无法连接到 {self._cdp_endpoint}，请确认 Electron 外壳已正常启动"
                "（默认不需要 remote-allow-origins；只有外部 DevTools 调试才需要显式开启）"
            ) from exc

        pages: List[Any] = []
        for context in self.browser.contexts:
            pages.extend(context.pages)
        target = None
        for page in pages:
            if self._is_marker_page(page.url or ""):
                target = page
                break
        if target is None:
            urls = ", ".join((p.url or "(空)")[:60] for p in pages[:5]) or "无"
            raise RuntimeError(
                f"内嵌浏览器里没有找到标记为「{self._attach_marker}」的页面"
                f"（共 {len(pages)} 个页面：{urls}）"
            )

        self.page = target
        self.context = target.context
        self._attached = True
        self.ctx.log(f"已接管内嵌浏览器视图：{target.url[:60]}", "success")

        # 接管模式下 cookie **不归内核管**：connect_over_cdp 之后 Playwright 看到的
        # 是默认上下文（主窗口那份），不是 persist:douyin 分区 —— 实测那里 0 条，
        # 而真实分区里有 50 条（含 sessionid）。往这边 add_cookies 等于写进
        # 一个没人用的会话，读也永远读不到。登录态统一由外壳推给内核
        # （ui/electron/main.js 的 cookie 桥 → /api/cookies/import）。
        if self._store_has_login():
            self.ctx.log(f"内嵌浏览器已是登录态（{len(self._load_cookies())} 条 cookie）",
                         "success")
        else:
            self.ctx.state("waiting_login", "请在右侧浏览器里扫码登录")

    def _bootstrap(self) -> None:
        """打开个人页完成登录检测，然后停留到空白页等待任务。"""
        try:
            if os.environ.get(BOOTSTRAP_MODE_ENV) == BOOTSTRAP_SKIP:
                self.ctx.log("已跳过浏览器联网引导（仅用于离线端到端测试）", "info")
                self.refresh_cookies()
                self.ctx.state("idle", "浏览器准备完毕")
                return

            # 每一步都用 _safe_goto：抖音页面里的 JS 跳转很常见，
            # 用裸 goto 的话任何一次跳转都会把整个接管流程打断。
            self._safe_goto("https://www.douyin.com/user/self", timeout=45)
            time.sleep(BOOTSTRAP_SETTLE)
            if not self._store_has_login():
                self.ctx.log("请在 60 秒内完成扫码登录与人机验证", "warn")
                self._wait_for_login(60)

            # 这时页面正好停在 /user/self，顺手把昵称记下来 —— 界面侧栏的账号卡
            # 显示它。以前这条靠前端轮询个人页，现在接管模式下轮询没了，
            # 不在这里记的话账号卡就永远是"已登录"三个字。
            profile = self.read_self_profile() or {}
            nickname = profile.get("nickname")
            if nickname and self.store is not None:
                setter = getattr(self.store, "set_meta", None)
                if callable(setter):
                    try:
                        setter("account_nickname", nickname)
                    except Exception:  # noqa: BLE001 - 记不上昵称不影响主流程
                        pass

            init_url = (self.settings.get("init_url") or "").strip()
            if init_url:
                self._safe_goto(init_url, timeout=60)
                time.sleep(BOOTSTRAP_SETTLE)
                try:
                    self.page.wait_for_function(
                        "document.title.includes('- 抖音')", timeout=60000
                    )
                except PlaywrightTimeoutError:
                    self.ctx.log("初始页面等待超时，继续执行", "warn")

            self.refresh_cookies()
            # 这一步也必须容错：个人页在登录后**自己还会跳一次**（/user/self 跳到带
            # sec_uid 的真地址），裸 goto 会被 Playwright 看成"导航被打断"而抛出，
            # 于是整次初始化失败、状态永远停在 waiting_login —— 用户看到的就是
            # "明明扫过码、账号卡也显示已登录，横幅却一直等登录"（2026-09-25 打包版实测）。
            self._safe_goto("about:blank")
            self.ctx.state("idle", "浏览器准备完毕")
        except Exception as exc:
            self.ctx.log(f"浏览器初始化失败：{exc}", "error")
            raise

    def _wait_for_login(self, timeout: float = 60.0) -> bool:
        """等用户在内嵌浏览器里登录，登录一到立刻返回。

        判定依据是**配置库里出现登录凭据**，不是页面标题 —— 抖音登录页的标题
        也是「登录 - 抖音」，拿标题当信号会立刻误判成"已经登录好了"，
        实测就是这么把 60 秒等待跳过去的（日志里"请在 60 秒内…"后面 4 秒
        就 idle 了）。登录凭据由外壳监听 session 变化后推给内核，所以这里
        只要盯着库就行。
        """
        deadline = time.time() + max(1.0, timeout)
        while time.time() < deadline:
            if self._store_has_login():
                self.ctx.log("登录已同步，继续", "success")
                return True
            if self.ctx.is_stopped():
                raise TimeoutError("已取消等待登录")
            time.sleep(LOGIN_POLL_INTERVAL)
        raise TimeoutError("登录或人机校验超时，请重试")

    def close(self) -> None:
        """释放资源。

        接管模式下浏览器是 Electron 的，这里**只断开连接**；
        一旦误关，整个 UI 的黑窗口都没了。
        """
        if self._attached:
            try:
                if self.playwright:
                    self.playwright.stop()
            except Exception:
                pass
            self.context = self.browser = self.page = self.playwright = None
            self._attached = False
            self._ready = False
            return

        for closer in (self.context, self.browser):
            try:
                if closer:
                    closer.close()
            except Exception:
                pass
        try:
            if self.playwright:
                self.playwright.stop()
        except Exception:
            pass
        self.context = self.browser = self.page = self.playwright = None
        self._ready = False

    # ---------- 页面操作 ----------

    def goto(self, url: str, wait_keyword: str = "抖音", timeout: int = 30) -> None:
        self.ensure_ready()
        self._safe_goto(url, timeout=timeout)
        if wait_keyword:
            try:
                self.page.wait_for_function(
                    f"document.title.includes('{wait_keyword}')", timeout=timeout * 1000
                )
            except PlaywrightTimeoutError:
                self.ctx.log(f"超过 {timeout} 秒未识别到页面关键字「{wait_keyword}」", "warn")

    def _safe_goto(self, url: str, timeout: float = 30.0) -> str:
        """打开地址，容忍「跳转把导航打断」，返回当前地址。

        抖音的分享短链（v.douyin.com/xxx）不是 302，而是**页面内用 JS 跳转**。
        Playwright 会把它看成一次新的导航，于是 goto() 抛
        "Navigation to ... is interrupted by another navigation to ..."。
        页面其实已经跳过去了，把它当失败处理会让「接管浏览器」整个失败——
        实测就是这么被 init_url 里的一条短链搞挂的。
        """
        try:
            self.page.goto(url, wait_until="domcontentloaded",
                           timeout=int(timeout * 1000))
        except PlaywrightTimeoutError:
            self.ctx.log(f"打开 {url} 超时（{timeout:.0f} 秒），继续往下走", "warn")
        except PlaywrightError as exc:
            text = str(exc)
            if "interrupted by another navigation" not in text and "ERR_ABORTED" not in text:
                raise
            self.ctx.log(f"地址发生跳转，导航被中断（正常现象）：{self.page.url[:80]}", "warn")
        return self.page.url

    def _evaluate_page(self, script: str, timeout_ms: int = PAGE_EVAL_TIMEOUT_MS) -> Any:
        """在页面里执行一个 JS 函数并返回值，带超时上界。

        Playwright 的 `Page.evaluate` 没有 timeout 参数；渲染进程无响应时会无限
        挂起。这里改用 `wait_for_function`：它的超时由驱动侧 `progress.race`
        执行，即使渲染进程卡住也能按时抛出。返回值包一层对象，避免脚本返回
        `null`/`false` 时被 wait_for_function 当成“条件还没满足”而反复重试。
        """
        if self.page is None:
            raise RuntimeError("浏览器页面未就绪")
        handle = self.page.wait_for_function(
            f"() => ({{ value: ({script})() }})",
            timeout=int(timeout_ms),
        )
        try:
            payload = handle.json_value()
        finally:
            try:
                handle.dispose()
            except Exception:  # noqa: BLE001 - 句柄释放失败不影响取值
                pass
        if isinstance(payload, dict) and "value" in payload:
            return payload["value"]
        return payload

    def current_url(self) -> str:
        return self.page.url if self.page else ""

    def home(self) -> None:
        if self.page:
            try:
                self.page.goto("about:blank")
            except Exception:
                pass

    def scroll(self, wait_seconds: int = 5) -> None:
        """滚动触发下一批数据：先回到用户信息，再滚到底部。"""
        if not self.page:
            return
        try:
            self._evaluate_page(
                """() => {
                    const el = document.querySelector("[data-e2e='user-info']");
                    if (el) { el.scrollIntoView(true); return true; }
                    window.scrollTo(0, 0);
                    return false;
                }"""
            )
        except Exception:
            pass
        self.page.wait_for_timeout(1000)

        try:
            self._evaluate_page(
                """() => {
                    const el = document.querySelector(".user-page-footer");
                    if (el) { el.scrollIntoView(true); return true; }
                    window.scrollTo(0, document.body.scrollHeight);
                    return false;
                }"""
            )
        except Exception:
            pass
        self.page.wait_for_timeout(int(wait_seconds) * 1000)

    def detect_captcha(self) -> bool:
        """页面上是否正压着一次人机验证（滑块 / 点选 / 图形码）。

        **判据刻意保守，宁可漏报也不误报**：这一条没有真机样本可量（要撞上一次
        抖音风控才算数），所以只用四类强特征：
          ⓪ **当前地址本身就是验证页**（`verify.*` 这类域、或路径里一段
             `/captcha` `/verify`）—— 风控接管最省事的写法就是把页面跳走，
             这时页面上的 DOM 特征可能一条都不命中（验证组件在影子节点里），
             但地址骗不了人；
          ① 盖在页面上的**大块** iframe，src 里带 captcha / verify / challenge；
          ② id/class 里带 captcha 且**尺寸够大**（≥200×120）的元素；
          ③ 页面正文里同时出现「验证」与「拖动 / 滑块 / 图形 / 请完成」这类动作词。
        为什么不认 `[class*="verify"]`：抖音自己就有一堆带 verify 字样的元素
        （官方认证、实名标），拿它当验证会把用户叫到屏幕前而根本没验证。
        漏报的兜底是现成的：采集拿不到数据会按老路重试，最终报
        「连续 N 次未获取到数据」，那句文案现在会指向内嵌浏览器让人去看。
        """
        if not self.page:
            return False
        if _is_verify_url(self.page.url or ""):
            return True
        try:
            return bool(self._evaluate_page(
                """() => {
                    const big = (el) => {
                        const r = el.getBoundingClientRect();
                        return r.width >= 200 && r.height >= 120;
                    };
                    for (const f of document.querySelectorAll('iframe')) {
                        const src = `${f.getAttribute('src') || ''} ${f.getAttribute('data-src') || ''}`;
                        if (/captcha|verify|challenge/i.test(src) && big(f)) return true;
                    }
                    for (const el of document.querySelectorAll('[id*="captcha" i], [class*="captcha" i]')) {
                        if (big(el)) return true;
                    }
                    const text = (document.body && document.body.innerText) || '';
                    if (/验证/.test(text)
                        && /拖动|滑块|图形|请完成|点击验证/.test(text)) return true;
                    return false;
                }"""
            ))
        except Exception:  # noqa: BLE001 - 认不出就当没有，不能因为探测本身把任务带崩
            return False

    # ---------- 数据抓取 ----------

    def _on_response(self, response: Any) -> None:
        """只留下"可能是要解析的接口数据"的响应。

        这里过去是「status == 200 就 append」，于是页面上每一张图、每一个 JS/CSS
        分片都进了我们这张列表。抖音主页是无限滚动 + 懒加载图片，采一轮下来列表
        能塞几千项，而真正会被 `take_responses` 取走解析的只有那几个 JSON 接口。

        **但这条过滤不是内存的账**：原先这里写着"Response 会把 body 缓存在 driver
        进程里"，实测不成立 —— 对留存下来的响应逐条试 `.body()`，报的全是
        `No resource with given identifier`，驱动侧早就不认这些正文了。每条响应
        值多少钱由**订阅**决定（见 `_set_response_capture`），不在这张列表上；
        列表只决定我们这边多攥着几个对象、多试几次注定失败的解析。

        过滤条件刻意保守：只在 content-type **明确不是 JSON** 时丢弃。
        拿不到 content-type（个别接口不给）时照旧留存，宁可多留也不改变行为。
        """
        try:
            if response.status != 200:
                return
            content_type = (response.headers.get("content-type") or "").lower()
            if content_type and "json" not in content_type:
                return
            now = time.monotonic()
            kept = [
                (item, at) for item, at in zip(self._responses, self._response_times)
                if now - at <= 120.0
            ]
            self._responses = [item for item, _ in kept][-199:]
            self._response_times = [at for _, at in kept][-199:]
            self._responses.append(response)
            self._response_times.append(now)
        except Exception:
            pass

    def take_responses(self, url_contains: str) -> List[Dict[str, Any]]:
        """取出匹配 url 的响应并解析；未匹配的响应保留（带 TTL 与条数上限）。"""
        now = time.monotonic()
        matched: List[Any] = []
        kept_responses: List[Any] = []
        kept_times: List[float] = []
        for response, at in zip(self._responses, self._response_times):
            if now - at > 120.0:
                continue
            if url_contains in response.url:
                matched.append(response)
            else:
                kept_responses.append(response)
                kept_times.append(at)
        self._responses = kept_responses[-200:]
        self._response_times = kept_times[-200:]
        parsed: List[Dict[str, Any]] = []
        for response in matched:
            try:
                parsed.append(json.loads(response.body()))
            except Exception as exc:
                self.ctx.log(f"响应解析失败，已跳过：{exc}", "warn")
        return parsed

    def front_page_data(self) -> Optional[Dict[str, Any]]:
        """解析首页 SSR 数据。

        抖音把首屏数据放在 script[crossorigin="anonymous"] 里，结构会随版本变化，
        这里保留原有的切片解析，并追加两种兜底（RENDER_DATA 与通用 _ROUTER_DATA）。
        """
        if not self.page:
            return None
        snapshot = self._evaluate_page(
            """() => {
                const error = document.querySelector('div[data-e2e="error-page"]');
                const errorText = error ? (error.innerText || error.textContent || '') : '';
                const scripts = document.querySelectorAll('script[crossorigin="anonymous"]');
                const raw = scripts.length >= 2 ? scripts[scripts.length - 2].innerText : null;
                return { errorText, raw };
            }"""
        ) or {}
        error_text = str(snapshot.get("errorText") or "")
        for keyword in ("账号已被封禁", "用户不存在", "内容不存在"):
            if keyword in error_text:
                self.ctx.log(f"页面提示：{keyword}", "error")
                return {"_error": keyword}

        raw = snapshot.get("raw")
        if raw:
            try:
                inner = json.loads(raw[19:-1])
                return json.loads(inner[1][18:-2])
            except Exception as exc:
                self.ctx.log(f"SSR 数据切片解析失败（{exc}），尝试其它结构", "warn")

        for script_id in ("RENDER_DATA", "_ROUTER_DATA"):
            try:
                text = self._evaluate_page(
                    f"() => document.getElementById('{script_id}') ? "
                    f"document.getElementById('{script_id}').innerText : null"
                )
                if text:
                    return json.loads(urllib.parse.unquote(text))
            except Exception:
                continue

        self.ctx.log("首页数据加载异常", "warn")
        return None

    # ---------- cookie ----------

    def _load_cookies(self) -> List[Dict[str, Any]]:
        if not self.store:
            return []
        try:
            return list(self.store.get_cookies())
        except Exception as exc:
            self.ctx.log(f"读取 cookie 失败：{exc}", "warn")
            return []

    def _store_has_login(self) -> bool:
        """配置库里有没有登录凭据（sessionid / sid_tt …）。

        匿名访问抖音也会拿到几十条 cookie，所以"有几条"完全不能代表登录态 ——
        判定一律以存储层的 has_login 为准（ConfigDB.has_login）。
        """
        if not self.store:
            return False
        check = getattr(self.store, "has_login", None)
        if callable(check):
            try:
                return bool(check())
            except Exception:  # noqa: BLE001 - 判不出来就按未登录走，让流程继续提示
                return False
        names = {"sessionid", "sessionid_ss", "sid_tt", "sid_guard", "uid_tt"}
        return any(c.get("name") in names and str(c.get("value", "")).strip()
                   for c in self._load_cookies())

    def clear_cookies(self) -> int:
        """清掉当前浏览器上下文里的 cookie，返回清掉的条数。

        接管模式下这个上下文不是 Electron 的持久化 session（连上 CDP 后
        Playwright 只认默认上下文），清它没意义 —— 内嵌浏览器那份由外壳的
        `browser:clear-cookies` 清，清完会触发同步把库也清干净。
        """
        if self.context is None or self._attached:
            return 0
        try:
            count = len(self.context.cookies())
            self.context.clear_cookies()
            return count
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"清空浏览器 cookie 失败：{exc}", "warn")
            return 0

    def refresh_cookies(self, quiet: bool = False) -> int:
        """把当前会话 cookie 写回存储，返回条数。

        quiet=True 给前端轮询用（浏览器面板打开期间每隔几秒同步一次）——
        那种高频调用不该每次都往实时日志里塞一行。

        **接管模式下直接回报库里现状，不写库**（2026-09-24 实测）：
        `connect_over_cdp` 之后 `context.cookies()` 拿到的是默认上下文的 0 条，
        而 `save_cookies` 是「全量替换」语义 —— 老老实实写回去，等于用空列表
        把库里刚同步好的登录态抹掉（任务一跑，界面就变回"未登录"）。
        """
        if not self.store or not self.context:
            return 0
        if self._attached:
            try:
                return int(self.store.cookie_count())
            except Exception:  # noqa: BLE001 - 存储不可用就当 0 条，不影响主流程
                return 0
        try:
            cookies = self.context.cookies()
        except Exception as exc:
            self.ctx.log(f"获取 cookie 失败：{exc}", "warn")
            return 0
        for cookie in cookies:
            cookie.setdefault("domain", ".douyin.com")
            cookie.setdefault("path", "/")
        try:
            count = self.store.save_cookies(cookies)
            if not quiet:
                self.ctx.log(f"Cookie 已更新（{count} 条）", "success")
            return count
        except Exception as exc:
            self.ctx.log(f"保存 cookie 失败：{exc}", "error")
            return 0

    def read_self_profile(self) -> Optional[Dict[str, str]]:
        """读当前登录账号的昵称与头像，只在页面停在个人页时有效。

        登录流程里浏览器恰好停在 /user/self，而这一页的 SSR 数据描述的就是账号本人 ——
        直接复用主页那套解析（`AuthorInfo.from_front_page`），不另写一份脆弱的 DOM 选择器。

        读不到就返回 None：页面不在个人页、抖音改版、没登录都会走到这里，
        调用方不该把它当错误（界面上只是"还没有昵称可显示"）。

        这条方法名一度写成 `AuthorInfo.from_ssr`（不存在），于是每次调用都抛
        `AttributeError` 并被下面那个裸 `except` 吞掉 —— 昵称从来没同步成功过，
        而界面看上去只是"没拿到昵称"。Electron 接管模式下这条本来也不会跑
        （内核连不到那个持久化分区），账号信息现在另有 `adapters/self_profile.py`
        那条路，见 N49。
        """
        if not self.page:
            return None
        try:
            if "/user/self" not in (self.page.url or ""):
                return None
            author = AuthorInfo.from_front_page(self.front_page_data() or {})
        except Exception:
            return None
        if author is None or not author.nickname or author.nickname == "Unknown":
            return None
        return {"nickname": author.nickname, "avatar_url": author.avatar_url or ""}
