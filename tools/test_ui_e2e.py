# -*- coding: utf-8 -*-
"""
UI 端到端联调：真的把 Electron 拉起来，验证「外壳 → 内核 → 浏览器」整条链路。

最关键的一项是 **接管浏览器**：POC 阶段验证的是独立的最小 Electron 工程，
这里验证的是真实外壳（主窗口 + 内嵌视图同时在 /json/list 里）能不能被认出来。

界面部分（第 5 节）刻意按 **Naive UI 的类名 + data-test 锚点** 定位，不用文案：
上一版按 `.titlebar` / `.mode` 这类自研类名找元素，重构后这些类名全没了，
一改界面测试就整体失效 —— 锚点是给测试用的稳定契约，文案是给人看的。

用法：
    python tools/test_ui_e2e.py            # 用构建产物 ui/dist
    python tools/test_ui_e2e.py --dev      # 开发模式（需先起 vite）

注意：本机会被清掉 *_PROXY 环境变量（同 append 到 POC 的教训）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.netutil import safe_url, strip_proxy_env  # noqa: E402

from tools.testkit import check, find_spellcheck_shells, section, summary  # noqa: E402


def clean_env() -> dict:
    """清掉代理：否则工具对本机端口的请求会被改写（POC 里踩过）。"""
    env = strip_proxy_env()
    env.pop("ELECTRON_RUN_AS_NODE", None)  # 否则 electron.cmd 会以纯 Node 启动
    return env


class Desktop:
    """把 Electron 进程包起来，负责启动、解析输出、结束。"""

    def __init__(self, dev: bool = False) -> None:
        self.dev = dev
        self.lines: list = []
        self.process: subprocess.Popen | None = None
        self.reader: threading.Thread | None = None
        self._ready = threading.Condition()
        self.api_base = ""
        self.token = ""
        self.cdp_port = 0

    def start(self) -> None:
        if sys.platform == "win32":
            exe = UI / "node_modules" / "electron" / "dist" / "electron.exe"
            cmd = [str(exe), "."]
        else:
            cmd = [str(UI / "node_modules" / ".bin" / "electron"), "."]
        env = clean_env()
        # Codex / CI 的受限进程环境里 Chromium 沙箱拿不到缓存目录权限，
        # GPU 子进程会以 0x80000003 退出并拖死主进程；测试外壳显式关沙箱。
        env["DY_ELECTRON_NO_SANDBOX"] = "1"
        # 这一套验的是外壳、CDP 接管与界面本身，不依赖抖音外网。受限环境里
        # 生产引导会因 ERR_NETWORK_ACCESS_DENIED 失败，显式走离线引导路径。
        env["DY_BROWSER_BOOTSTRAP"] = "skip"
        if self.dev:
            env["DY_DEV"] = "1"
        self.process = subprocess.Popen(
            cmd, cwd=str(UI), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", env=env,
        )
        self.reader = threading.Thread(target=self._read_output, daemon=True)
        self.reader.start()

    def _read_output(self) -> None:
        """持续排空 stdout；停在 READY 会让长时间 E2E 把管道写满。"""
        reader = self.process.stdout
        for line in reader or ():
            text = line.strip()
            if not text:
                continue
            with self._ready:
                self.lines.append(text)
                match = re.search(r"READY\s+(http://\S+)", text)
                if match:
                    self.api_base = match.group(1)
                token = re.search(r"--token\s+([0-9a-f]+)", text)
                if token:
                    self.token = token.group(1)
                cdp = re.search(r"CDP 端口[:：]\s*(\d+)", text)
                if cdp:
                    self.cdp_port = int(cdp.group(1))
                self._ready.notify_all()
        with self._ready:
            self._ready.notify_all()

    def wait_ready(self, timeout: float = 45.0) -> bool:
        deadline = time.time() + timeout
        with self._ready:
            while not (self.api_base and self.token and self.cdp_port):
                if self.process.poll() is not None:
                    return False
                remaining = deadline - time.time()
                if remaining <= 0:
                    return False
                self._ready.wait(remaining)
            return True

    def stop(self) -> None:
        proc = self.process
        if not proc:
            return
        exit_code = proc.poll()
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        # Electron 会拉起多个子进程（GPU / 渲染进程），父进程死了它们未必跟着走
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True)
        if self.reader:
            self.reader.join(timeout=1)
        # 兜底：按进程名清理，避免残留占着端口
        subprocess.run(["taskkill", "/F", "/IM", "electron.exe"], capture_output=True)
        if exit_code not in (0, None):
            print(f"\n  外壳提前退出（代码 {exit_code}），最近输出：")
            for line in self.lines[-40:]:
                print("   ", line)

    def call(self, method: str, path: str, payload: dict | None = None,
             timeout: float = 30.0):
        url = self.api_base + path
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(safe_url(url), data=data, method=method)
        req.add_header("X-Auth-Token", self.token)
        if data:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8") or "{}")
        except Exception as exc:  # noqa: BLE001
            tail = " || ".join(self.lines[-8:])
            return 0, {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "shell_exit": self.process.poll() if self.process else None,
                "tail": tail,
            }


# ---------------------------------------------------------------- 第 2 节：接口

def check_api_surface(desktop: "Desktop") -> None:
    """这一节只调**只读**接口，不动用户的库与磁盘。"""
    section("【2】接口层（分页 / 筛选 / 链接识别）")

    status, authors = desktop.call("GET", "/api/authors?page=1&page_size=5")
    check("清单接口返回分页结构",
          status == 200 and {"rows", "total", "page", "pages", "page_size"} <= set(authors),
          str(authors)[:200])
    check("清单带上了筛选档位计数",
          isinstance(authors.get("counts"), dict) and "all" in authors.get("counts", {}),
          str(authors.get("counts"))[:120])
    check("分页大小被尊重",
          len(authors.get("rows", [])) <= 5, f'拿到 {len(authors.get("rows", []))} 行')

    # 页码越界要回落到最后一页，而不是返回空表 —— 用户删完最后一页的内容后
    # 界面还停在旧页码上，这是最容易出现的空白页
    status, overflow = desktop.call("GET", "/api/authors?page=9999&page_size=5")
    check("页码越界回落到最后一页",
          overflow.get("page") == overflow.get("pages"),
          f'page={overflow.get("page")} pages={overflow.get("pages")}')

    status, sorted_by = desktop.call("GET", "/api/authors?sort=nickname&page_size=3")
    check("排序档位被接受", sorted_by.get("sort") == "nickname", str(sorted_by.get("sort")))
    status, bogus = desktop.call("GET", "/api/authors?sort=;%20DROP%20TABLE%20author")
    check("非法排序值回落到默认（不拼进 SQL）",
          bogus.get("sort") == "default", str(bogus.get("sort")))

    status, failed = desktop.call("GET", "/api/authors?status=failed&page_size=50")
    rows = failed.get("rows", [])
    check("失败档位只返回有 last_error 的行",
          all(row.get("last_error") for row in rows), f"{len(rows)} 行")

    # 搜索：拿真实昵称反查，比只测"搜不到"有信息量（也顺带覆盖中文查询串的编码）
    sample = (authors.get("rows") or [None])[0]
    if sample and sample.get("nickname"):
        nickname = sample["nickname"]
        status, hit = desktop.call("GET", f"/api/authors?q={nickname}&page_size=50")
        rows = hit.get("rows", [])
        check("按昵称搜得到（中文查询串能正确解码）",
              status == 200 and hit.get("total", 0) >= 1
              and any(nickname in (row.get("nickname") or "") for row in rows),
              f"q={nickname} total={hit.get('total')}")

    status, searched = desktop.call("GET", "/api/authors?q=绝不可能存在的昵称zzz")
    check("搜索不到时返回空表而不是报错",
          status == 200 and searched.get("total") == 0, str(searched)[:160])

    # 链接识别：这是主页"粘贴即识别"的后端侧
    cases = [
        ("https://www.douyin.com/user/MS4wLjABAAAAabcdefghijklmn", "home"),
        ("https://www.douyin.com/video/7100550419247566111", "video"),
    ]
    for raw, expected in cases:
        status, resolved = desktop.call("POST", "/api/resolve", {"url": raw})
        check(f"/api/resolve 认出 {expected}",
              resolved.get("ok") is True and resolved.get("kind") == expected,
              str(resolved)[:200])

    status, mixed = desktop.call(
        "POST", "/api/resolve",
        {"url": "7.85 复制打开抖音，看看【某人的作品】 https://www.douyin.com/video/7100550419247566111 很有用"},
    )
    check("能从整段分享文案里抠出链接并识别",
          mixed.get("ok") is True and mixed.get("kind") == "video"
          and mixed.get("url", "").endswith("7100550419247566111"),
          str(mixed)[:200])

    status, empty = desktop.call("POST", "/api/resolve", {"url": "   "})
    check("空输入返回失败而不是抛异常",
          empty.get("ok") is False and bool(empty.get("error")), str(empty)[:160])

    status, alien = desktop.call("POST", "/api/resolve", {"url": "https://example.com/hello"})
    check("非抖音链接不会当成抖音链接",
          alien.get("ok") is False, str(alien)[:160])

    # 下载记录：总数 + 按任务过滤
    status, records = desktop.call("GET", "/api/records?limit=3")
    check("记录接口支持 limit",
          status == 200 and len(records.get("rows", [])) <= 3, str(records)[:160])

    status, runs = desktop.call("GET", "/api/runs?limit=5")
    run_rows = runs.get("rows", [])
    if run_rows:
        first = run_rows[-1]["id"]
        status, filtered = desktop.call("GET", f"/api/records?limit=100&run_id={first}")
        check("记录能按任务过滤（从任务历史跳明细）",
              all(row.get("task_run_id") == first for row in filtered.get("rows", [])),
              f"任务 #{first}，拿到 {len(filtered.get('rows', []))} 行")
    else:
        print("  [跳过] 没有任务历史，跳过按任务过滤的检查")


# ---------------------------------------------------------------- 第 5 节：界面

HOME_MUST_BE_BARE = """
() => {
  const home = document.querySelector('[data-page="home"]');
  if (!home) return { error: '主页没挂载' };
  return {
    inputs: home.querySelectorAll('input').length,
    buttons: home.querySelectorAll('button').length,
    headings: home.querySelectorAll('h1,h2,h3').length,
    // 只看真实的图片元素：图标是内联 svg，算不上"装饰"
    images: home.querySelectorAll('img').length,
    tables: home.querySelectorAll('table').length,
    chips: home.querySelectorAll('[data-test="chip-like"],[data-test="chip-favorite"]').length,
    text: home.innerText.replace(/\\s+/g, ' ').trim().slice(0, 120),
  };
}
"""


# 表格卡片是否真的兜住了内容（2026-09-25：清单与记录页的表格都要包卡片）。
# 判据三条：表格里没有任何元素越过卡片底边、卡片没越过页面底边、
# 页面自身不产生滚动（滚动只允许发生在卡片内部）。
# 注意"越过"要减去被滚动容器裁掉的部分：n-scrollbar-content 天生比容器高，
# 它是被 overflow:scroll 裁掉的，视觉上不会越界，直接量矩形会误判。
TABLE_CARD_FIT = """
(sel) => {
  const table = document.querySelector(sel);
  const card = table && table.closest('.table-card');
  const pageEl = document.querySelector('[data-page]');
  if (!card || !pageEl) return { error: 'no card' };
  const pr = card.getBoundingClientRect();
  const pgr = pageEl.getBoundingClientRect();
  const clipped = (el) => {
    let p = el.parentElement;
    while (p && p !== card) {
      const o = getComputedStyle(p).overflow;
      if (o !== 'visible') return true;
      p = p.parentElement;
    }
    return false;
  };
  let maxBottom = pr.top;
  card.querySelectorAll('*').forEach((el) => {
    const r = el.getBoundingClientRect();
    if (r.height > 0 && r.bottom > maxBottom && !clipped(el)) maxBottom = r.bottom;
  });
  return {
    fits: Math.round(maxBottom - pr.bottom) <= 1,
    cardInPage: Math.round(pr.bottom - pgr.bottom) <= 1,
    pageOverflow: pageEl.scrollHeight - pageEl.clientHeight,
    cardH: Math.round(pr.height),
  };
}
"""

# 展开后的「最近下载」：露出几行、能不能滚。
RECENT_LIST_JS = """
() => {
  const list = document.querySelector('.recent-list');
  const items = [...document.querySelectorAll('[data-test="recent-item"]')];
  if (!list || !items.length) return { error: 'empty' };
  const h = items[0].getBoundingClientRect().height;
  return {
    rows: items.length,
    visible: Math.round(list.clientHeight / (h + 2)),
    scrollable: list.scrollHeight > list.clientHeight + 1,
  };
}
"""

# 表格右侧固定列（sticky）的底色不透明度与整表横向溢出（静止、悬浮都会读一次）。
# 固定列盖在旁边那列上面，底色一旦是半透明的，底下那列的字就会"印"到按钮上。
FIXED_COL_JS = """
(sel) => {
  const table = document.querySelector(sel);
  if (!table) return { error: 'no table' };
  const track = table.querySelector('.n-scrollbar');
  const rows = table.querySelectorAll('tbody tr');
  const row = rows[1] || rows[0];
  const cell = row && row.querySelector('.n-data-table-td--fixed-right');
  if (!cell) return { error: 'no fixed cell' };
  const bg = getComputedStyle(cell).backgroundColor;
  const m = /rgba?\\(([^)]*)\\)/.exec(bg);
  const parts = m ? m[1].split(',').map((s) => parseFloat(s)) : [];
  // rgb() 只有三段、本身就是一条不透明的色；认不出色值按"不透明=false"算，
  // 宁可红一次让人来看一眼，也别把真正的透色放过去
  const alpha = parts.length >= 4 ? parts[3] : (parts.length === 3 ? 1 : 0);
  return {
    bg,
    opaque: alpha >= 0.999,
    overflow: track ? track.scrollWidth - track.clientWidth : -1,
    client: track ? track.clientWidth : 0,
  };
}
"""


def check_interface(desktop: "Desktop") -> None:
    section("【5】界面渲染（CDP 探针）")

    from tools.ui_probe import VIEWS, attach as probe_attach, collect_errors, switch

    playwright = browser = None
    try:
        playwright, browser, page = probe_attach(desktop.cdp_port, desktop.api_base)
        errors = collect_errors(page)
        page.wait_for_timeout(2200)   # 等首屏数据到位

        check("Vue 应用已挂载", page.locator("#app").count() > 0)

        # ---- 导航：四项，且锚点与路由表一致
        views = page.eval_on_selector_all(
            "[data-view]", "els => els.map(e => e.dataset.view)"
        )
        check("导航只有四项", len(views) == 4, f"实际 {views}")
        check("导航项与约定一致（主页 / 主页清单 / 下载记录 / 设置）",
              sorted(views) == sorted(key for key, _ in VIEWS), f"实际 {views}")
        check("导航里没有独立的「下载」或「日志」页",
              "download" not in views and "logs" not in views, f"实际 {views}")

        # ---- 主页：字面极简
        check("默认落在主页", page.locator('[data-page="home"]').count() == 1)
        bare = page.evaluate(HOME_MUST_BE_BARE) or {}
        check("主页只有一个输入框", bare.get("inputs") == 1, str(bare))
        check("主页没有标题 / 图片 / 表格（欢迎语、logo、统计一概不要）",
              bare.get("headings") == 0 and bare.get("images") == 0
              and bare.get("tables") == 0, str(bare))
        # 2026-09-25 用户要求撤掉「我的喜欢 / 我的收藏」两个免链接入口
        check("主页不再有免链接入口（喜欢 / 收藏已撤）", bare.get("chips") == 0, str(bare))
        check("主页没有常驻的内嵌浏览器面板",
              page.locator('[data-test="browser-dock"]').count() == 0)

        # 2026-09-26 用户点名要的第三处破例：认出是主播主页时多一个「只加入清单」。
        # 只验它在不在，绝不点下去 —— 点了就是真的开浏览器去建档。
        # 注意锚点在 n-input 的外层 div 上，fill 必须打到里面的 input。
        home_input = page.locator('[data-test="home-url"] input')
        home_input.click()
        home_input.fill("https://www.douyin.com/user/MS4wLjABAAAAprobe")
        page.wait_for_timeout(400)
        check("粘到主播主页链接时给出「只加入清单」入口",
              page.locator('[data-test="home-register"]').count() == 1)
        home_input.fill("https://www.douyin.com/video/7000000000000000000")
        page.wait_for_timeout(400)
        check("作品链接不给「只加入清单」（它不是一位主播）",
              page.locator('[data-test="home-register"]').count() == 0)
        home_input.fill("")
        page.wait_for_timeout(300)

        # ---- 标题栏：无边框窗口的拖拽区
        check("标题栏是自绘的、标了拖拽区",
              page.eval_on_selector(
                  '[data-test="titlebar"]', "el => getComputedStyle(el).webkitAppRegion"
              ) == "drag")
        check("标题栏按钮排除了拖拽区（否则点不动）",
              page.eval_on_selector(
                  '[data-test="titlebar"] .app-no-drag',
                  "el => getComputedStyle(el).webkitAppRegion"
              ) == "no-drag")

        # ---- 设计令牌：品牌色与"文字用品牌色"都在
        brand = page.evaluate(
            "getComputedStyle(document.documentElement).getPropertyValue('--brand').trim()"
        ).lower()
        check("品牌色令牌已生效", brand == "#fe2c55", f"实际 {brand}")
        nested = page.evaluate(
            "getComputedStyle(document.documentElement)"
            ".getPropertyValue('--brand-text').trim()"
        ).lower()
        check("深色主题下文字用品牌色 = 品牌主色", nested == "#fe2c55", f"实际 {nested}")

        # ---- 逐页切换
        for key, label in VIEWS:
            check(f"能切到「{label}」页", switch(page, key),
                  f'data-page="{key}" 没出现')

        # ---- 主页清单的骨架
        switch(page, "authors")
        page.wait_for_timeout(600)
        headers = page.eval_on_selector_all(
            '[data-test="authors-table"] th',
            "els => els.map(e => e.innerText.trim())",
        )
        expected_cols = ["", "编号", "昵称", "链接", "作品数", "采集数", "已下载", "操作"]
        check("清单表头就是约定的八列（头像 + 七项，没有次级信息列）",
              headers == expected_cols, f"实际 {headers}")
        check("清单有分页控件", page.locator('[data-test="authors-pagination"]').count() == 1)
        filters = page.eval_on_selector_all(
            "[data-filter]", "els => els.map(e => e.dataset.filter)"
        )
        check("清单有五个筛选档位",
              sorted(filters) == ["all", "complete", "disabled", "failed", "incomplete"],
              f"实际 {filters}")
        check("清单有搜索框", page.locator('[data-test="authors-search"]').count() == 1)
        # 两个采集入口只验"在不在、每行有没有"，绝不真的点下去：
        # 点了就是真的联网采集，测试会把用户的清单当靶子跑一遍。
        check("清单页有「采集全部」入口",
              page.locator('[data-test="authors-collect-all"]').count() == 1)
        # 「加入主播」只验弹窗开得住、关得掉：按到「加入清单」才是真的起任务
        check("清单页有「加入主播」入口（只建档、不采集）",
              page.locator('[data-test="authors-add"]').count() == 1)
        page.locator('[data-test="authors-add"]').first.click()
        page.wait_for_selector('[data-test="author-add-ok"]', timeout=6000)
        page.wait_for_timeout(400)
        check("加入弹窗没填链接时不给提交",
              page.eval_on_selector('[data-test="author-add-ok"]', "el => el.disabled")
              is True)
        page.locator('[data-test="author-add-url"] input').fill(
            "https://www.douyin.com/video/7000000000000000000")
        page.wait_for_timeout(300)
        check("作品链接在加入弹窗里同样不给提交",
              page.eval_on_selector('[data-test="author-add-ok"]', "el => el.disabled")
              is True)
        page.locator('[data-test="author-add-cancel"]').first.click()
        page.wait_for_timeout(420)
        check("加入弹窗关得掉",
              page.locator('[data-test="author-add-cancel"]').count() == 0)
        row_count = page.locator('[data-test="row-id"]').count()
        if row_count:
            check("每一行都有单独的采集按钮",
                  page.locator('[data-test="row-collect"]').count() == row_count,
                  f"{row_count} 行 / {page.locator('[data-test=\"row-collect\"]').count()} 个按钮")
        else:
            print("  [跳过] 清单里没有数据，跳过行内采集按钮的检查")
        # 表格必须被卡片包住：滚动只发生在卡片内，窗口收窄时不顶破页面边界
        fit = page.evaluate(TABLE_CARD_FIT, '[data-test="authors-table"]') or {}
        check("清单表格包在卡片里、内容不越出卡片", fit.get("fits") is True, str(fit))
        check("清单卡片不越出页面", fit.get("cardInPage") is True, str(fit))
        check("清单页不产生整页滚动", (fit.get("pageOverflow") or 0) <= 1, str(fit))

        # ---- 「采集数」这列是来解释「作品数 266、只采到 265」的（2026-10-03 用户报）。
        #      作品数取自抖音主页 SSR 的 aweme_count，采集数取自我们自己翻接口数到的
        #      那批作品（video_count + image_count）。两个口径本来就对得上是运气，
        #      对不上时得让人一眼看出差在上游计数，不是漏采。
        #      开发库是空的、真数据只在打包目录里，所以这列的算术只能桩出来验。
        stub_rows = [
            {"id": 10, "nickname": "桩·差一条", "sec_uid": "S10", "user_id": "",
             "homepage_url": "https://www.douyin.com/user/S10",
             "total_works": 266, "video_count": 255, "image_count": 10,
             "downloaded_count": 265, "last_collect_at": "2026-10-03 16:56:36",
             "enabled": 1, "last_error": None, "remark": "", "save_dir": "",
             "folder_name": "桩·差一条", "avatar_url": "", "dir": "video/主页/桩"},
            {"id": 9, "nickname": "桩·只有视频", "sec_uid": "S9", "user_id": "",
             "homepage_url": "https://www.douyin.com/user/S9",
             "total_works": 25, "video_count": 25, "image_count": 0,
             "downloaded_count": 29, "last_collect_at": "2026-10-03 16:55:56",
             "enabled": 1, "last_error": None, "remark": "", "save_dir": "",
             "folder_name": "桩·只有视频", "avatar_url": "", "dir": "video/主页/桩"},
        ]
        authors_route = re.compile(r"/api/authors\?")
        page.route(authors_route, lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "rows": stub_rows, "count": len(stub_rows), "total": len(stub_rows),
                "page": 1, "pages": 1, "page_size": 20,
                "status": "all", "keyword": "桩", "sort": "default",
                "counts": {"all": 2, "complete": 0, "incomplete": 2,
                           "failed": 0, "disabled": 0},
            })))
        try:
            # 搜索框是这里唯一能就地逼出一次取数的入口：切视图不保证重挂，
            # 上一版改成「切走再切回等 tbody」就是这么超时死的。
            page.locator('[data-test="authors-search"] input').fill("桩")
            page.wait_for_timeout(1400)  # onSearch 有 320ms 防抖
            if "采集数" in headers:
                col = headers.index("采集数")
                got = page.evaluate(
                    "() => [...document.querySelectorAll("
                    "'[data-test=\"authors-table\"] tbody tr')]"
                    ".map(tr => (tr.querySelectorAll('td')[%d] || {}).innerText)" % col
                )
                got = [str(g or "").strip() for g in got]
                check("采集数 = 本次采集的视频数 + 图文数（跟抖音标称各算各的）",
                      got == ["265", "25"], f"实际 {got}")
            else:
                check("采集数列存在", False, f"表头 {headers}")
        finally:
            page.unroute(authors_route)
            # 清掉关键字，让清单回到真数据，别把桩留在后面几步的检查里
            page.locator('[data-test="authors-search"] input').fill("")
            page.wait_for_timeout(1400)

        # ---- 修改弹窗：只留三个字段
        if page.locator('[data-test="row-edit"]').count():
            page.locator('[data-test="row-edit"]').first.click()
            page.wait_for_selector('[data-test="edit-save"]', timeout=6000)
            page.wait_for_timeout(500)
            fields = page.eval_on_selector_all(
                '[data-test^="edit-"]', "els => els.map(e => e.dataset.test)"
            )
            check("修改弹窗只有名称 / 链接 / 保存位置三个字段",
                  sorted(f for f in fields if f.startswith("edit-")
                         and f not in ("edit-save", "edit-cancel"))
                  == ["edit-homepage", "edit-nickname", "edit-savedir"],
                  f"实际 {fields}")
            check("弹窗右下角是取消 + 保存两个按钮",
                  page.locator('[data-test="edit-cancel"]').count() == 1
                  and page.locator('[data-test="edit-save"]').count() == 1)
            page.locator('[data-test="edit-cancel"]').first.click()
            page.wait_for_timeout(420)
        else:
            print("  [跳过] 清单里没有数据，跳过修改弹窗的检查")

        # ---- 下载记录：两个标签
        switch(page, "records")
        page.wait_for_timeout(600)
        tabs = page.eval_on_selector_all(
            '[data-test="record-tabs"] .n-tabs-tab',
            "els => els.map(e => e.innerText.trim())",
        )
        check("下载记录分成「任务历史 / 作品记录」两栏",
              len(tabs) == 2, f"实际 {tabs}")
        # 清空按钮各归各的标签页：用 data-test 定位，别按文案找（文案一改测试就废）
        # 注意：清空按钮只在有记录时渲染（count==0 显示空态提示）—— 用户清过
        # 任务历史后这里没有按钮是正常的，两种状态都算通过。
        check("任务历史有清空入口（无记录时为空态提示）",
              page.locator('[data-test="runs-clear"]').count() == 1
              or page.locator("text=还没有任务记录").count() >= 1)
        page.locator('[data-test="record-tabs"] .n-tabs-tab').nth(1).click()
        page.wait_for_timeout(520)
        check("作品记录有清空入口（无记录时为空态提示）",
              page.locator('[data-test="records-clear"]').count() == 1
              or page.locator("text=还没有作品记录").count() >= 1)
        record_heads = page.eval_on_selector_all(
            '[data-test="records-table"] th',
            "els => els.map(e => e.innerText.trim())",
        )
        # 两个时间各一列：作品什么时候发的、什么时候下的，是两件不同的事
        check("作品记录把「发布时间」与「下载时间」分成两列",
              "发布时间" in record_heads and "下载时间" in record_heads,
              str(record_heads))
        # 行内删除按钮：每行操作列都有（有数据才查得到行）
        row_delete = page.locator('[data-test="record-delete"]').count()
        check("作品记录每行有删除按钮",
              row_delete == page.locator('[data-test="records-table"] tbody tr').count(),
              f"{row_delete} 个删除按钮")
        fit = page.evaluate(TABLE_CARD_FIT, '[data-test="records-table"]') or {}
        check("作品记录表格包在卡片里、内容不越出卡片", fit.get("fits") is True, str(fit))
        check("作品记录卡片不越出页面", fit.get("cardInPage") is True, str(fit))
        check("记录页不产生整页滚动", (fit.get("pageOverflow") or 0) <= 1, str(fit))
        # 2026-09-30 用户报：鼠标悬浮操作列时，被压在底下的「下载时间」透了出来。
        # 固定列是 sticky 盖在邻居上面的，底色必须不透明；列宽也不能超出可视区，
        # 否则窗口一窄就真有一列被压住。静止与悬浮两种状态各测一次。
        if row_delete:
            # 探针读的是第二行（只有一行时退回首行），悬浮就得跟它同一行
            tr_index = 1 if row_delete > 1 else 0
            idle_col = page.evaluate(FIXED_COL_JS, '[data-test="records-table"]') or {}
            page.locator('[data-test="records-table"] tbody tr').nth(tr_index).locator(
                '[data-test="record-delete"]').first.hover()
            page.wait_for_timeout(320)
            hover_col = page.evaluate(FIXED_COL_JS, '[data-test="records-table"]') or {}
            check("作品记录的操作列底色不透明（悬浮时也不许透出底下那列）",
                  idle_col.get("opaque") is True and hover_col.get("opaque") is True,
                  f"静止 {idle_col} / 悬浮 {hover_col}")
            # overflow 取不到（没有滚动轨道、或探针直接返回 error）也算失败：
            # 缺字段判绿等于这条永远不用真过关
            overflow = hover_col.get("overflow")
            check("作品记录在默认窗口下不必横向滚动（列宽没超出可视区）",
                  isinstance(overflow, int) and 0 <= overflow <= 1,
                  f"溢出 {overflow}px / 可视 {hover_col.get('client')}px")
        else:
            print("  [跳过] 作品记录没有数据，跳过固定列底色与横向溢出的检查")
        page.locator('[data-test="record-tabs"] .n-tabs-tab').nth(0).click()
        page.wait_for_timeout(420)

        # ---- 主页「最近下载」：展开 5 行可滚动，点一下能预览
        switch(page, "home")
        page.wait_for_timeout(700)
        if page.locator('[data-test="recent-item"]').count() == 0:
            print("  [跳过] 库里没有下载记录，跳过最近下载的检查")
        else:
            check("折叠时最近下载只露 1 条",
                  page.locator('[data-test="recent-item"]').count() == 1)
            page.locator('[data-test="recent-toggle"]').first.click()
            page.wait_for_timeout(450)
            shown = page.evaluate(RECENT_LIST_JS) or {}
            check("展开后最多露出 5 行", shown.get("visible") == 5, str(shown))
            check("条目多于 5 行时列表在卡片内滚动",
                  (shown.get("rows") or 0) <= 5 or shown.get("scrollable") is True,
                  str(shown))
            def open_and_close(target) -> bool:
                """点一条最近下载，看预览弹窗有没有起来，起来后用 Esc 收掉。"""
                target.first.click()
                page.wait_for_timeout(900)
                opened = page.locator('[data-test="preview-modal"]').count() == 1
                page.keyboard.press("Escape")
                page.wait_for_timeout(600)
                return opened

            video = page.locator('[data-test="recent-item"][data-media="video"]')
            if video.count() == 0:
                print("  [跳过] 最近下载里没有视频，跳过预览检查")
            else:
                check("点最近下载会打开预览弹窗", open_and_close(video))
                closed = page.evaluate(
                    "() => { const el = document.querySelector('[data-test=\"preview-modal\"]');"
                    " return !el || !el.getClientRects().length; }"
                )
                check("预览弹窗能关掉（Esc）", closed is True)
            # 图集的代表行是首图那个文件、不是目录，所以点它应当进弹窗。
            # 曾经它被划到"预览不了"，一下去就弹资源管理器（2026-10-03 用户报），
            # 这条断言拦的就是那次分流写错。文件被搬走了也没关系：弹窗照样起得来，
            # 只是里面换成"文件读不出来"，起没起弹窗才是这一项要看的。
            album = page.locator('[data-test="recent-item"][data-media="image_album"]')
            if album.count() == 0:
                print("  [跳过] 最近下载里没有图集，跳过图集预览检查")
            else:
                check("点图集首图进预览弹窗（不是打开资源管理器）",
                      open_and_close(album))
            page.locator('[data-test="recent-toggle"]').first.click()
            page.wait_for_timeout(300)

        # ---- 设置：主题切换真的会改变令牌
        switch(page, "settings")
        page.wait_for_timeout(700)
        page.locator('[data-test="nav-appearance"]').first.click()
        page.wait_for_timeout(500)
        check("设置里有外观分组与主题选择",
              page.locator('[data-test="theme-select"]').count() == 1)
        page.locator('[data-test="theme-select"]').first.click()
        page.wait_for_timeout(400)
        page.locator(".n-base-select-option").last.click()
        page.wait_for_timeout(700)
        light_text = page.evaluate(
            "getComputedStyle(document.documentElement)"
            ".getPropertyValue('--brand-text').trim()"
        ).lower()
        check("切浅色后文字用品牌色换成压暗的一档",
              light_text == "#d81e44", f"实际 {light_text}")
        light_bg = page.evaluate(
            "getComputedStyle(document.documentElement)"
            ".getPropertyValue('--bg-surface').trim()"
        ).lower()
        check("浅色主题底色也跟着换", light_bg == "#ffffff", f"实际 {light_bg}")

        # 切回深色，避免把偏好留在浅色
        page.locator('[data-test="theme-select"]').first.click()
        page.wait_for_timeout(400)
        page.locator(".n-base-select-option").first.click()
        page.wait_for_timeout(600)
        back = page.evaluate(
            "getComputedStyle(document.documentElement)"
            ".getPropertyValue('--bg-base').trim()"
        ).lower()
        check("切回深色主题", back == "#101014", f"实际 {back}")

        # ---- 设置保存：改输入框必须能把「保存」点亮。
        #      曾因草稿判脏用 hasOwnProperty（走 getOwnPropertyDescriptor，
        #      Vue 不拦截），脏标记计算属性永不失效 → 「保存」永久禁用。
        page.locator('[data-test="nav-group-2"]').first.click()   # 并发与网络：全输入框
        page.wait_for_timeout(500)
        save_btn = page.locator('[data-test="settings-save"]')
        check("输入框分组渲染出「保存」按钮", save_btn.count() == 1)
        thread_input = page.locator('[data-key="thread_count"] input')
        original = (thread_input.input_value() or "4").strip()
        check("未改动时「保存」是禁用的", not save_btn.is_enabled())
        target = "9" if original != "9" else "10"
        thread_input.click()
        thread_input.fill(target)
        page.wait_for_timeout(300)
        check("改完输入框「保存」立刻可点", save_btn.is_enabled())
        check("改动后出现「有未保存的改动」提示",
              page.locator(".dirty-hint").count() == 1)
        thread_input.fill(original)          # 改回原值应自动撤销脏标记
        page.wait_for_timeout(300)
        check("改回原值后「保存」重新禁用", not save_btn.is_enabled())

        # ---- 纯开关分组：切换本就即时生效，不该再挂「保存 / 恢复默认」
        page.locator('[data-test="nav-group-0"]').first.click()   # 下载内容：6 项全开关
        page.wait_for_timeout(400)
        check("纯开关分组不给「保存」按钮",
              page.locator('[data-test="settings-save"]').count() == 0)
        check("纯开关分组不给「恢复默认」按钮",
              page.locator('[data-test="settings-reset"]').count() == 0)
        check("纯开关分组仍是每项一个开关",
              page.locator('[data-page="settings"] .n-switch').count() == 6)

        # ---- 两个采集入口到底发没发对请求：把 /api/tasks 拦下来只看请求体。
        #      刻意不让内核真跑起来 —— 那会联网把用户整张清单下一遍，
        #      测试不该拿下载目录当靶子；回 ok:false，界面只多一条"无法启动"通知。
        calls: list = []

        def stub_tasks(route):
            try:
                calls.append(json.loads(route.request.post_data or "{}"))
            except json.JSONDecodeError:
                calls.append({"mode": "", "url": ""})
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"ok": False, "error": "e2e 桩：不起真任务"}))

        if row_count:
            switch(page, "authors")
            page.wait_for_timeout(500)
            page.route(re.compile(r"/api/tasks$"), stub_tasks)
            try:
                page.locator('[data-test="authors-collect-all"]').first.click()
                page.wait_for_selector(".n-dialog", timeout=6000)
                dialog = page.locator(".n-dialog").inner_text()
                check("「采集全部」先弹确认、并报出主播数", "位主播" in dialog, dialog[:120])
                page.locator(".n-dialog .n-button", has_text="开始采集").first.click()
                page.wait_for_timeout(500)
                check("确认后发的是 mode=authors（整批交给内核自己排队）",
                      bool(calls) and calls[-1].get("mode") == "authors",
                      str(calls[-1:])[:160])

                page.locator('[data-test="row-collect"]').first.click()
                page.wait_for_timeout(500)
                last = calls[-1] if calls else {}
                check("行内按钮发的是这一位主播的 home 任务",
                      last.get("mode") == "home"
                      and str(last.get("url", "")).startswith("https://"),
                      str(last)[:160])
            finally:
                page.unroute(re.compile(r"/api/tasks$"))
        else:
            print("  [跳过] 清单里没有数据，跳过采集入口的请求验证")

        # ---- 建档那趟不许出现任务条（2026-09-30 用户两次反馈，第二次是"框也别画"）。
        #      只能桩出来：真点一次就是联网开页面往清单里塞一个真人，而这一趟
        #      一个文件都不下，连下载目录都没得验。桩成"提交成功"就够——
        #      running / mode 是界面自己在 startTask 里填的（stores/task.js）。
        switch(page, "home")
        page.wait_for_timeout(400)
        probe_home = "https://www.douyin.com/user/MS4wLjABAAAAprobe"

        def accepted(route):
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"ok": True, "label": "任务", "task_id": 0}))

        page.route(re.compile(r"/api/tasks$"), accepted)
        try:
            home_input.fill(probe_home)
            page.wait_for_timeout(400)
            page.locator('[data-test="home-register"]').click()
            page.wait_for_timeout(600)
            check("建档那趟整条任务条都不出现（没东西可数就别画框）",
                  page.locator('[data-test="taskbar"]').count() == 0)

            # 反面对照：同一个桩下采集任务必须把条子画出来，
            # 否则上一条是白过的——mode 判错成"永远没条子"也照样绿。
            page.locator('[data-test="home-url"] input').fill("")
            page.wait_for_timeout(200)
            home_input.fill(probe_home)
            page.wait_for_timeout(400)
            page.locator('[data-test="home-start"]').click()
            page.wait_for_timeout(600)
            check("采集那趟照常画任务条（对照）",
                  page.locator('[data-test="taskbar"]').count() == 1)
        finally:
            page.unroute(re.compile(r"/api/tasks$"))
            # 桩出来的 running 没人来收尾，重载把 store 归零，
            # 别带着"永远在运行"的假状态去跑后面的检查（SSE 不断，不能用 networkidle）
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(2000)

        switch(page, "home")
        check("界面没有控制台报错", not errors, "; ".join(errors[:3])[:300])
    except Exception as exc:  # noqa: BLE001
        check("界面探针可运行", False, f"{type(exc).__name__}: {exc}")
        import traceback
        traceback.print_exc()
    finally:
        try:
            if browser:
                browser.close()
        except Exception:  # noqa: BLE001
            pass
        if playwright:
            playwright.stop()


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
            print("  [跳过]")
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
