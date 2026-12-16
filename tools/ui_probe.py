# -*- coding: utf-8 -*-
"""界面探针：用 CDP 连上真实 Electron 窗口，切页、断言、截图。

为什么单独成文件：`test_ui_e2e.py`（测链路）和 `screenshot_ui.py`（看外观）
需要做同一件事——找到主窗口那个 target、切到某个页面、顺便收集控制台报错。
两处各写一份的话，界面一改（比如导航结构变化）就得改两个地方。

约定：界面上的导航项带 `data-view="<key>"`，页面根节点带 `data-page="<key>"`。
这不是为了好看，而是给探针一个稳定的锚点——按文字找按钮会随文案变化而失效。

用法：
    python tools/ui_probe.py            # 逐页截图到 docs/images/
    DY_PROBE_WIN=1080x700 python tools/ui_probe.py
                                        # 窄窗那一轮：截到 build/probe-narrow/（不进 git）
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.netutil import clear_proxy_env  # noqa: E402

# 截图尺寸。**默认那一轮是正式产物**（1440×900 → docs/images，随提交进 git）；
# 窄窗那一轮（`DY_PROBE_WIN=1080x700`）落到 gitignore 的 build/probe-narrow/ ——
# 它验的是"最小窗口下有没有元素溢出"，是复核工件不是文档附件，塞 27 张进仓库不值得。
DEFAULT_WIN: Tuple[int, int] = (1440, 900)
PROBE_WIN: List[int] = list(DEFAULT_WIN)

# 与 AppShell.vue 的 NAV 对应（五个页面，日志已并入设置的诊断区）
VIEWS: List[Tuple[str, str]] = [
    ("home", "主页"),
    ("media", "媒体库"),
    ("authors", "主页清单"),
    ("records", "下载记录"),
    ("settings", "设置"),
]

# 首页是 hash 路由的默认页，切回去要用「点导航」以外的方式时备用
HOME_VIEW = "home"

# 每页一个"数据到位"的信号。切页只等固定时长的话，媒体库那一页会翻车 ——
# 它一次要取 60 行、每行还要算 file_exists，是本项目里最慢的一条请求，
# 320ms 常常不够，截出来就是一张"共 0 个文件 + 空态"的假图（2026-10-07 真踩到）。
# MediaView 为此在根上给了 `data-ready`（它本来也需要这一位，否则每次进页面
# 都先闪一下空态），这里等它；其余四页的数据轻，固定时长够用。
READY_SELECTOR: Dict[str, str] = {
    "media": '[data-page="media"][data-ready="true"]',
}

# 控制台里这些不算问题（Chromium 在 Electron 里常见的噪音）
IGNORED_CONSOLE = (
    "Autofill",
    "DevTools",
    "Electron Security Warning",
    "Download the Vue Devtools",
)

# 失败行的小红点只能桩出来：开发库这批主播没一个报过错（`last_error` 全 NULL），
# 所以「失败原因」这一步永远在 30s 超时里被跳过 —— 那颗点从没进过一张图。
# 形状照 `/api/authors?` 的真响应（`total` 跟着 WHERE 走、人数在 counts.all）。
def _author(rid, nickname, **kw):
    base = {
        "id": rid, "nickname": nickname, "sec_uid": f"S{rid}", "user_id": "",
        "homepage_url": f"https://www.douyin.com/user/MS4wLjABAAAA{rid}",
        "total_works": 100, "video_count": 100, "image_count": 0,
        "downloaded_count": 100, "last_collect_at": "2026-10-06 12:00:00",
        "enabled": 1, "last_error": None, "remark": "", "save_dir": "",
        "folder_name": nickname, "avatar_url": "", "dir": f"video/主页/{nickname}",
    }
    base.update(kw)
    return base


ERR_ROWS = [
    _author(901, "请你吃西瓜", total_works=22, video_count=21, downloaded_count=22,
            last_error="主页翻页时浏览器被风控拦下：等待 30s 后重试仍失败"),
    _author(902, "土豆（重生版）", total_works=82, video_count=40, image_count=40,
            downloaded_count=40, enabled=0),
]
AUTHORS_API = re.compile(r"/api/authors\?")
AUTHORS_ERR_BODY = json.dumps({
    "rows": ERR_ROWS, "count": len(ERR_ROWS), "total": len(ERR_ROWS),
    "page": 1, "pages": 1, "page_size": 20, "status": "all",
    "keyword": "", "sort": "default",
    "counts": {"all": 2, "complete": 0, "incomplete": 2, "failed": 1, "disabled": 1},
}, ensure_ascii=False)

# 事件流也要能桩：/api/events。日志、内核提问、运行态都是内核从这条流推的，
# 而探针不会真起一个采集任务，于是「实时日志」「需要输入」这两类弹层从来没进过
# 一张图。桩一段流就能把它们演出来 —— 不碰库、不联网、也不真的下载。
EVENTS_API = re.compile(r"/api/events")

# T15：媒体库格子的实际尺寸（CSS）与 dpr。缩略图缓存按 MAX_EDGE=480 封顶，
# 480 到底咬不咬得住只有量了才知道 —— 探针顺手打印一行，改 CSS / 改封顶前后
# 各跑一次就能对照（2026-10-17 实测：dpr=1 下物理长边 305~329，封顶从未触发；D135）。
TILE_METRICS_JS = """
() => {
  const wall = document.querySelector('[data-test="tile-wall"]');
  if (!wall) return { error: '没有 tile-wall' };
  const box = wall.querySelector('.tile-stage') || wall.querySelector('.tile');
  if (!box) return { error: '没有格子' };
  const r = box.getBoundingClientRect();
  const cs = getComputedStyle(wall);
  return { w: Math.round(r.width), h: Math.round(r.height),
           dpr: window.devicePixelRatio || 1,
           cols: cs.gridTemplateColumns.split(' ').filter(Boolean).length };
}"""

# 作品预览那张图的两条桩：/api/records（把一行的 file_exists 抹真、标成图片）
# 与 /api/media（回一张画得出来的 SVG）。见 media_preview 的说明。
# 用 `/api/records?` 精确匹配，别把 /api/records/filters、/api/records/clear 也吃进来。
RECORDS_API = re.compile(r"/api/records\?")
RECORDS_FILTERS_API = re.compile(r"/api/records/filters")
MEDIA_API = re.compile(r"/api/media\?")
RUNS_API = re.compile(r"/api/runs\?")

# 预览弹窗里那份"文件"：一张画得出来的 SVG。取数、行渲染、弹窗、按钮态全走真内核，
# 只有磁盘上那份文件是假的 —— 开发库里近期记录的文件都在旧数据根里（file_exists=false），
# 不换掉这一环就永远只能截到"预览按钮全禁用"。
PREVIEW_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="540" viewBox="0 0 960 540">'
    '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0" stop-color="#1D2128"/><stop offset="1" stop-color="#0B0D10"/>'
    '</linearGradient></defs>'
    '<rect width="960" height="540" fill="url(#g)"/>'
    '<circle cx="480" cy="238" r="92" fill="#FE2C55" opacity="0.9"/>'
    '<circle cx="480" cy="238" r="92" fill="none" stroke="#25F4EE" stroke-width="6" opacity="0.65"/>'
    '<rect x="170" y="392" width="620" height="14" rx="7" fill="#25F4EE" opacity="0.45"/>'
    '<text x="480" y="256" text-anchor="middle" font-family="Segoe UI, sans-serif"'
    ' font-size="42" fill="#F5F7FA">预览样张</text></svg>'
)

LOG_LINES = [
    ("info", "开始采集「黑色闪光✨」的主页作品列表"),
    ("debug", "翻页游标 max_cursor=1759000000000，本页 32 条"),
    ("info", "第 1 页读到 32 条作品，其中图集 6 条"),
    ("warn", "作品 7588000000000000000 已在库里，跳过下载"),
    ("info", "视频下载完成 12.4 MB → video/主页/黑色闪光✨/2026-10-06_第3期.mp4"),
    ("error", "主页翻页时浏览器被风控拦下：等待 30s 后重试仍失败"),
    ("info", "改用已登录会话重试第 2 页"),
    ("info", "第 2 页读到 18 条作品"),
    ("warn", "图集第 4 张落盘重名，自动加后缀 _2"),
    ("info", "主播档案更新：作品数 82 → 100"),
    ("debug", "释放浏览器槽位 slot=2"),
    ("info", "本轮结束：成功 3、失败 1、跳过 5"),
]

RUN_EVENTS = [
    ("task", {"phase": "begin", "task_id": "probe-run", "name": "authors",
              "label": "采集清单里全部主播"}),
    ("state", {"state": "running", "detail": "正在读取主页作品列表"}),
    *[("log", {"level": level, "message": text}) for level, text in LOG_LINES],
    ("stats", {"success": 3, "failed": 1, "skipped": 5, "total": 9,
               "bytes": 38797312}),
    ("progress", {"completed": 3, "total": 12, "message": "第 3 位 / 共 12 位"}),
    ("step", {"completed": 7, "total": 40, "message": "这一位第 7 个文件"}),
    ("download", {"slot": 1, "phase": "start", "title": "2026-10-06_第3期.mp4",
                  "size": 20971520}),
    ("download", {"slot": 1, "phase": "progress", "delta": 8421376}),
    ("download", {"slot": 2, "phase": "start", "title": "图集封面.jpg",
                  "size": 4194304}),
    ("download", {"slot": 3, "phase": "start", "title": "BGM.mp3", "size": 5242880}),
    ("download", {"slot": 3, "phase": "progress", "delta": 5242880}),
    ("download", {"slot": 3, "phase": "finish", "title": "BGM.mp3",
                  "size": 5242880, "ok": True}),
    ("download", {"slot": 4, "phase": "start", "title": "第 8 个文件.mp4",
                  "size": 9437184}),
    ("download", {"slot": 4, "phase": "finish", "title": "第 8 个文件.mp4",
                  "size": 9437184, "ok": False,
                  "error": "连接被重置，重试 2 次后放弃"}),
]

# 断点续传的 stopped 序列（T03）：begin → state → end{status:cancelled, resume}
# → state stopped。end 事件带 status/resume 是内核 _outcome_extra 的增量字段
# （只有 cancelled 才带 resume），state=stopped 的 detail 就是说明位那句
# "进度已保留，可以继续"——界面据此出走带条 stopped 态与「继续」入口。
STOPPED_EVENTS = [
    ("task", {"phase": "begin", "task_id": "probe-stop", "name": "home",
              "label": "采集 黑色闪光✨"}),
    ("state", {"state": "collecting", "detail": "正在读取主页作品列表"}),
    ("task", {"phase": "end", "task_id": "probe-stop", "name": "home",
              "label": "采集 黑色闪光✨", "ok": True, "status": "cancelled",
              "resume": {"run_id": 41}}),
    ("state", {"state": "stopped", "detail": "进度已保留，可以继续"}),
]

# 记录页「继续下载」入口（T04）的桩：选中一条 cancelled 的 home run 时详情列
# 才出那枚按钮（resumable 由内核每行回显，界面只读），续跑行另显示「续自 #N」。
# 形状照 runs_payload 的整份（rows/count/total/page/pages/page_size + 每行回显）。
RESUME_RUNS_BODY = json.dumps({
    "rows": [
        {"id": 41, "task_type": "home",
         "target_url": "https://www.douyin.com/user/MS4wLjABAAAAprobe",
         "target_label": "沙箱甲作者", "status": "cancelled",
         "started_at": "2026-10-17 21:41:12", "finished_at": "2026-10-17 21:58:03",
         "total_count": 30, "success_count": 18, "failed_count": 1,
         "skipped_count": 11, "total_bytes": 38797312,
         "trigger": "manual", "resumable": True, "resumed_from": 39},
        {"id": 39, "task_type": "home",
         "target_url": "https://www.douyin.com/user/MS4wLjABAAAAprobe",
         "target_label": "沙箱甲作者", "status": "completed",
         "started_at": "2026-10-16 20:02:44", "finished_at": "2026-10-16 20:31:57",
         "total_count": 30, "success_count": 29, "failed_count": 0,
         "skipped_count": 1, "total_bytes": 62914560,
         "trigger": "manual", "resumable": False, "resumed_from": None},
        {"id": 12, "task_type": "download",
         "target_url": "", "target_label": "清单批量这一批", "status": "completed",
         "started_at": "2026-10-15 09:12:00", "finished_at": "2026-10-15 09:40:21",
         "total_count": 90, "success_count": 90, "failed_count": 0,
         "skipped_count": 0, "total_bytes": 377487360,
         "trigger": "manual", "resumable": False, "resumed_from": None},
    ],
    "count": 3, "total": 3, "page": 1, "pages": 1, "page_size": 10,
}, ensure_ascii=False)


def sse_body(events: List[Tuple[str, dict]]) -> str:
    """把 (事件名, 负载) 拼成一段 SSE 文本。

    必须写成 `event: <名字>` 具名事件：界面是按 addEventListener(kind) 收的，
    只发 `data:` 会被当成 message 整条丢掉，桩上去一片空白。
    """
    now = int(time.time())
    parts: List[str] = []
    for index, (kind, payload) in enumerate(events):
        body = dict(payload)
        body.setdefault("id", index + 1)
        body.setdefault("ts", now - (len(events) - index))
        parts.append(f"event: {kind}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n")
    return "".join(parts)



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


def snapshot(page: Any, path: Path, width: Optional[int] = None,
             height: Optional[int] = None) -> None:
    width = width or PROBE_WIN[0]
    height = height or PROBE_WIN[1]
    # 尺寸没变就别重设：set_viewport_size 会逼一次重排，把悬停出来的 tooltip 关掉
    # （「失败原因」那张图第一次就是这么拍空的）。
    if tuple(page.evaluate("() => [innerWidth, innerHeight]")) != (width, height):
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(320)
    path.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(path))


# --------------------------------------------------------------------------
# 关键交互态：只看五个页面的默认样子是不够的，下面这些状态才是容易出问题的地方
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

    # 筛选到「失败」：真库里这一档通常是空的，看到的正是"这一档没有"那句空态
    def authors_failed() -> None:
        page.locator('[data-filter="failed"]').first.click()
        page.wait_for_timeout(520)

    scene(page, out_dir, "authors-failed", "失败筛选", authors_failed)

    # 失败行编号前那颗小红点 + 悬停出来的原因全文：桩一行带 last_error 的数据演。
    # 桩上先点「全部」再截图 —— 上一档已经是「失败」时 setStatus 会直接 return，
    # 不发请求，桩就永远套不到真页面上（这一步原来因此一直超时）。
    def authors_tip() -> None:
        page.route(AUTHORS_API, lambda route: route.fulfill(
            status=200, content_type="application/json", body=AUTHORS_ERR_BODY))
        try:
            page.locator('[data-filter="all"]').first.click()
            page.wait_for_timeout(620)
            page.locator('[data-test="err-dot"]').first.hover()
            page.wait_for_timeout(760)
        finally:
            page.unroute(AUTHORS_API)

    scene(page, out_dir, "authors-tip", "失败原因", authors_tip)

    # 桩撤了之后要真发一次请求把表刷回来，否则后面几张图还站在桩上
    try:
        page.locator('[data-filter="incomplete"]').first.click()
        page.wait_for_timeout(420)
        page.locator('[data-filter="all"]').first.click()
        page.wait_for_timeout(420)
    except Exception as exc:  # noqa: BLE001
        print(f"  [注意] 没清掉失败原因那一步的桩：{exc}")

    # 档案详情抽屉（T8）：行尾第五枚圆钮「详情」→ 右侧 620px 抽屉。
    # 内容走真内核的 GET /api/authors/{id}（目录 / 时间 / 改名履历 / 备注），
    # 不桩 —— 这张图要看的正是"真数据落进抽屉"的排版与履历空态。
    def author_detail() -> None:
        go("authors")
        page.wait_for_selector('[data-test="authors-table"] tbody tr', timeout=6000)
        page.locator('[data-test="author-detail"]').first.click()
        page.wait_for_selector('[data-test="author-detail-drawer"]', timeout=8000)
        # 履历落出来才算数据到位：有改名是清单、没改名是那句"无改名记录"，
        # 两种都算齐（只等抽屉外壳会截到一片"正在读取档案…"）。
        page.wait_for_selector(
            '[data-test="author-detail-drawer"] [data-test="detail-history"],'
            ' [data-test="author-detail-drawer"] [data-test="detail-history-empty"]',
            timeout=8000)
        page.wait_for_timeout(420)

    if scene(page, out_dir, "author-detail", "主播详情", author_detail):
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(420)
        except Exception:  # noqa: BLE001
            pass
    else:
        missed.append("author-detail")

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

    # 确认框（n-dialog）：与上面两个卡片式对话框不是同一件组件，材质得单独看一张。
    # 收尾只许点「取消」—— 点「开始采集」会真起任务，后面每张图都拖着一条走带条。
    def confirm_dialog() -> None:
        go("authors")
        page.locator('[data-test="authors-collect-all"]').first.click()
        page.wait_for_selector(".n-dialog", timeout=5000)
        page.wait_for_timeout(380)

    if scene(page, out_dir, "dialog-confirm", "确认框", confirm_dialog):
        try:
            page.locator(".n-dialog .n-button", has_text="取消").first.click()
            page.wait_for_timeout(380)
        except Exception:  # noqa: BLE001
            page.keyboard.press("Escape")
    else:
        missed.append("dialog-confirm")

    # 下载记录：作品明细标签（默认停在任务历史，明细那张表从没被看过）
    def record_items() -> None:
        go("records")
        page.locator('[data-test="record-tabs"] .n-tabs-tab').nth(1).click()
        page.wait_for_timeout(520)

    if not scene(page, out_dir, "records-items", "作品明细", record_items):
        missed.append("records-items")

    # 作品预览弹窗：开发库近期那批记录的文件都在旧数据根里（`file_exists=false`），
    # 预览按钮整列禁用 —— 直接点只会截到一张"没打开"的图，戳禁用按钮还会抛异常跳过。
    # 改法：**取数、行渲染、弹窗、按钮态全走真内核，只有"文件"这一环是假的** ——
    # `/api/records` 用 route.fetch() 拿到真响应，只把第一行的 file_exists 抹真、
    # 标成图片，`/api/media` 回一张画得出来的 SVG。
    def media_preview() -> None:
        def patch_records(route: Any) -> None:
            response = route.fetch()
            body = response.json()
            rows = body.get("rows") or []
            if not rows:
                route.fulfill(response=response)
                return
            row = rows[0]
            row["file_exists"] = True
            row["media_type"] = "image"
            # file_path 空的记录即使抹了 file_exists 也点不开（canPreview 要求两者都有）
            row["file_path"] = row.get("file_path") or "video/主页/预览样张.jpg"
            route.fulfill(
                status=200, content_type="application/json; charset=utf-8",
                headers={"cache-control": "no-store"},
                body=json.dumps(body, ensure_ascii=False))

        def svg_media(route: Any) -> None:
            # no-store 不是可选项：这张 SVG 的地址与真记录算出来的 `mediaSrc()` 完全一致，
            # 一旦进了 Chromium 的启发式缓存，后面每一张图都会照着它画那个红圈
            # （封面网格那张图第一版就中过招——屏幕上多出一张只有探针见过的"预览样张"）。
            route.fulfill(status=200, content_type="image/svg+xml; charset=utf-8",
                          headers={"cache-control": "no-store"}, body=PREVIEW_SVG)

        page.route(RECORDS_API, patch_records)
        page.route(MEDIA_API, svg_media)
        try:
            # **先接线、再重载**：同一个标签页重复点不会重发 /api/records ——
            # 上面 record_items 那张图已经进过记录页，这条桩就永远套不到已有那份数据上
            # （第一版就是这么跳过整张图的，同 EventSource 那条教训：长命/已完成的
            # 请求拦不到，得让页面重来一次再建它）。
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector('[data-page]', timeout=10000)
            page.wait_for_timeout(1200)
            go("records")
            page.locator('[data-test="record-tabs"] .n-tabs-tab').nth(1).click()
            page.wait_for_timeout(620)
            button = page.locator('[data-test="record-preview"]:not([disabled])')
            if not button.count():
                raise RuntimeError("抹真之后仍然没有可点的预览按钮")
            button.first.click()
            page.wait_for_selector('[data-test="preview-modal"]', timeout=6000)
            # 等首帧：图片要解码，早截是一片空白
            page.wait_for_timeout(1100)
        finally:
            page.unroute(RECORDS_API)
            page.unroute(MEDIA_API)

    if scene(page, out_dir, "dialog-preview", "作品预览", media_preview):
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(380)
        except Exception:  # noqa: BLE001
            pass
        # 撤桩还不够：这一页的 store 里还压着那行被抹真过的记录（`file_exists=true`、
        # `media_type=image`），后面封面网格那张图会照着它去要 `/api/media` —— 屏幕上
        # 于是多出一张只有探针见过的"预览样张"，而真机这里应该是一枚安静的文件夹图标。
        # 重载一次让 store 从真内核重新取数（"先接线再重载"的同一招，反向用）。
        try:
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector('[data-page]', timeout=10000)
            page.wait_for_timeout(1200)
        except Exception as exc:  # noqa: BLE001
            print(f"  [注意] 预览那一步的桩没清干净：{exc}")

    # 作品记录的封面视图（P4）：切的只是摆法，取数与表格同一份。
    # 默认停在表格，所以这张图不补，网格这一支就永远没人看过；最后一格悬停，
    # 为的是把"镀膜高光 + 悬停才浮出来的三枚操作"演一遍 —— 静止时那层是透明的。
    def record_grid() -> None:
        go("records")
        page.locator('[data-test="record-tabs"] .n-tabs-tab').nth(1).click()
        page.wait_for_timeout(460)
        page.locator('[data-view="grid"]').click()
        # 首屏格子由 IntersectionObserver 放行，等一帧以上才有画面，不是一排占位符
        page.wait_for_timeout(950)

    if not scene(page, out_dir, "records-grid", "封面网格", record_grid):
        missed.append("records-grid")

    def record_tile() -> None:
        tile = page.locator('[data-test="grid-item"]').first
        if not tile.count():
            raise RuntimeError("封面网格里没有格子（这一页没有作品记录）")
        tile.hover()
        page.wait_for_timeout(320)

    scene(page, out_dir, "records-tile", "封面格悬停", record_tile)

    # 还原成默认摆法：后面的浅色图与探针收尾都按表格这一份对
    def back_to_table() -> None:
        page.locator('[data-view="table"]').click()
        page.wait_for_timeout(420)

    try:
        back_to_table()
    except Exception as exc:  # noqa: BLE001
        print(f"  [注意] 没把作品记录切回表格：{exc}")

    # 断点续传（T04）：记录页任务历史的「继续下载」入口 +「续自 #N」行。
    # 选中一条 cancelled 的 run 时详情列才出那枚按钮（不可续的行不渲染），
    # 续跑产生的行在详情列多一行「续自」。开发库里不一定有 cancelled 的行，
    # 所以桩 /api/runs（形状照 runs_payload 整份给）——先接线再重载，
    # 否则这一页已经取过数，桩套不到已有那份数据上（同 EventSource 的教训）。
    def records_resume() -> None:
        page.route(RUNS_API, lambda route: route.fulfill(
            status=200, content_type="application/json; charset=utf-8",
            headers={"cache-control": "no-store"}, body=RESUME_RUNS_BODY))
        try:
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector('[data-page]', timeout=10000)
            page.wait_for_timeout(1200)
            go("records")
            # 默认选中的就是最新一条（桩里最新的 #41 是 cancelled 的 home run）
            page.wait_for_selector('[data-test="run-resume"]', timeout=6000)
            page.wait_for_timeout(520)
        finally:
            page.unroute(RUNS_API)

    if not scene(page, out_dir, "records-resume", "继续下载", records_resume):
        missed.append("records-resume")
    # 桩撤了 store 里还压着那三行，重载一次让真数据回来（后面浅色图照真库画）
    try:
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector('[data-page]', timeout=10000)
        page.wait_for_timeout(1200)
    except Exception as exc:  # noqa: BLE001
        print(f"  [注意] 继续下载那一步的桩没清干净：{exc}")

    # ---- 媒体库（P8）：库里所有文件的一面墙 ----
    # 默认那一张由 VIEWS 循环拍（ui-media.png）。这里补两种"走一步才看得到"的状态：
    # 按类型收窄之后的样子、以及库空着的时候。
    def media_kinds() -> None:
        go("media")
        page.wait_for_selector(READY_SELECTOR["media"], timeout=8000)
        page.wait_for_timeout(760)
        # 段控件里挑一个**有东西**的档 —— 不按文案找（文案会改），
        # 按"这一档带着计数"找；空档点下去只是同一张空态，读不出筛过之后是什么样。
        picked = page.evaluate("""() => {
          const items = [...document.querySelectorAll('[data-test="media-kinds"] .seg-item')]
            .filter((el) => el.querySelector('.seg-count'));
          const target = items.find((el) => el.dataset.kind !== 'all') || items[0];
          if (!target) return '';
          target.click();
          return target.dataset.kind || '';
        }""")
        if not picked:
            raise RuntimeError("类型段控件里没有一个带计数的档")
        page.wait_for_timeout(820)

    if not scene(page, out_dir, "media-kinds", "媒体库分类", media_kinds):
        missed.append("media-kinds")

    # 库空着的样子。开发库里总有记录，只能把两条接口都桩空；桩上有 store 会缓存，
    # 所以照老规矩 **先接线、再重载**（这一页刚取过数，直接切过去不会重发请求）。
    def media_empty() -> None:
        empty = json.dumps({"rows": [], "count": 0, "total": 0, "page": 1, "pages": 1,
                            "page_size": 60, "media_type": "all",
                            "sort": "published:desc"}, ensure_ascii=False)
        filters = json.dumps({"authors": [], "types": {}}, ensure_ascii=False)

        def wire() -> None:
            page.route(RECORDS_API, lambda route: route.fulfill(
                status=200, content_type="application/json; charset=utf-8", body=empty))
            page.route(RECORDS_FILTERS_API, lambda route: route.fulfill(
                status=200, content_type="application/json; charset=utf-8", body=filters))

        def unwire() -> None:
            page.unroute(RECORDS_API)
            page.unroute(RECORDS_FILTERS_API)

        wire()
        try:
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector("[data-page]", timeout=10000)
            page.wait_for_timeout(1300)
            go("media")
            page.wait_for_timeout(900)
        finally:
            unwire()

    if not scene(page, out_dir, "media-empty", "媒体库空态", media_empty):
        missed.append("media-empty")
    # 桩撤了还不够：store 里还压着那份空数据，后面几张图会照着它画空态。
    # 重载一次让 store 从真内核重新取（"先接线再重载"的同一招，反向用）。
    try:
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("[data-page]", timeout=10000)
        page.wait_for_timeout(1300)
    except Exception as exc:  # noqa: BLE001
        print(f"  [注意] 媒体库空态的桩没清干净：{exc}")

    # 设置 → 数据与诊断：出问题时才看的分区，信息密度最高、最容易乱
    def diagnostics_tab() -> None:
        go("settings")
        page.locator('[data-test="nav-diagnostics"]').first.click()
        page.wait_for_timeout(620)

    if not scene(page, out_dir, "settings-diagnostics", "数据与诊断", diagnostics_tab):
        missed.append("settings-diagnostics")

    # P5 验收：七个分区逐组一张。贴边导航列 + Bento 的读法必须一组一组看 ——
    # 「6 个开关两列排」「输入项跨满一行」「面板按内容收、诊断通高」这三条
    # 只有逐组截图才看得出来，默认那张只拍到第一组。
    for target, name, label in (
        ("nav-group-1", "settings-collect", "采集策略"),
        ("nav-group-2", "settings-concurrent", "并发网络"),
        ("nav-group-3", "settings-path", "路径浏览器"),
        ("nav-group-4", "settings-log", "日志"),
        ("nav-naming", "settings-naming", "文件名模板"),
        ("nav-appearance", "settings-appearance", "外观"),
    ):
        def pick(key: str = target) -> None:
            go("settings")
            page.locator(f'[data-test="{key}"]').first.click()
            page.wait_for_timeout(520)

        if not scene(page, out_dir, name, label, pick):
            missed.append(name)

    # ---- P6 剩下的三类：只有内核推事件才出现的弹层，桩一段 /api/events 演出来
    # 每类都要 reload 收尾：提问框只能靠"答一句"关掉，而答话会 POST 给真内核
    # （它并没在等，会回一句错）；运行态也一样，留着下一条图就拖着走带条。
    def pump(events: List[Tuple[str, dict]]):
        body = sse_body(events)
        return lambda route: route.fulfill(
            status=200, content_type="text/event-stream; charset=utf-8", body=body)

    def restart() -> None:
        """重载窗口，让新建的 EventSource 命中当前这条桩。

        route 装晚是没用的：EventSource 是外壳一起来就建好的长连接，已经开着的那条
        拦不到。所以桩场景一律"先接线、再重载"，页面重来一次才会走到桩上。
        桩是"读完就断"的响应，重连会把同一批事件再演几轮 —— 截图只要第一段到位。
        """
        page.reload(wait_until="domcontentloaded")
        # 重载后停在哪个页面由 hash 决定，不假设一定回主页
        page.wait_for_selector('[data-page]', timeout=10000)
        page.wait_for_timeout(2000)

    def close_overlays() -> None:
        # 停靠面板没有 Esc 关闭（它不是模态），点遮罩收起；抽屉与弹框交给 Esc。
        # 按两下是因为一次可能有一层没接住，多按一下不会多关一样东西。
        try:
            mask = page.locator(".dock-mask").first
            if mask.count():
                mask.click()
                page.wait_for_timeout(420)
        except Exception:  # noqa: BLE001
            pass
        for _ in range(2):
            try:
                page.keyboard.press("Escape")
                page.wait_for_timeout(360)
            except Exception:  # noqa: BLE001
                break

    def drop_stub() -> None:
        page.unroute(EVENTS_API)
        restart()

    page.route(EVENTS_API, pump(RUN_EVENTS))
    try:
        restart()

        def detail_drawer() -> None:
            page.locator('[data-test="open-detail"]').first.click()
            page.wait_for_selector('[data-test="detail-drawer"]', timeout=8000)
            page.wait_for_timeout(420)

        if scene(page, out_dir, "drawer-slots", "任务抽屉", detail_drawer):
            def detail_logs() -> None:
                page.locator('[data-test="detail-drawer"] .n-tabs-tab').nth(2).click()
                page.wait_for_selector('[data-test="log-stream"]', timeout=8000)
                page.wait_for_timeout(420)

            if not scene(page, out_dir, "drawer-logs", "实时日志", detail_logs):
                missed.append("drawer-logs")
        else:
            missed.append("drawer-slots")

        close_overlays()
    finally:
        drop_stub()

    # 停靠面板：内核进入 waiting_login 时浏览器自己弹出来，那一条 warn 提示带
    # 也就只有这一档看得到
    page.route(EVENTS_API, pump([
        ("state", {"state": "waiting_login", "detail": "登录状态已失效，请扫码"})]))
    try:
        restart()

        def browser_dock() -> None:
            page.wait_for_selector('[data-test="browser-dock"]', timeout=8000)
            page.wait_for_timeout(900)

        if scene(page, out_dir, "dock-login", "停靠面板", browser_dock):
            close_overlays()
        else:
            missed.append("dock-login")
    finally:
        drop_stub()

    # 内核提问框：现场只有"采集读不到主页链接"这类情况会发，探针只能桩
    page.route(EVENTS_API, pump([
        ("ask", {"key": "probe_homepage",
                 "prompt": "这一位的主页链接读不到了，把新的链接贴进来；"
                           "留空提交表示跳过这一位。"})]))
    try:
        restart()

        def ask_modal() -> None:
            page.wait_for_selector('[data-test="ask-modal"]', timeout=8000)
            page.locator('[data-test="ask-input"] input').fill(
                "https://www.douyin.com/user/MS4wLjABAAAAprobe")
            page.wait_for_timeout(380)

        scene(page, out_dir, "modal-ask", "内核提问", ask_modal)
    finally:
        drop_stub()

    # 断点续传（T03）：停止后的走带条 stopped 态。end 事件带 status=cancelled
    # + resume，state 事件随后报 stopped —— 条子不消失，进度轨/仪表/BorderBeam
    # 全不画，动作区换成「继续 / 知道了」。与 RUN_EVENTS 同一手法：桩流 + 重载。
    page.route(EVENTS_API, pump(STOPPED_EVENTS))
    try:
        restart()

        def taskbar_stopped() -> None:
            page.wait_for_selector('[data-test="taskbar-resume"]', timeout=8000)
            page.wait_for_timeout(420)

        scene(page, out_dir, "taskbar-stopped", "停止后续跑", taskbar_stopped)
    finally:
        drop_stub()

    # 事前排队预告：只在「有任务在跑」时才出现，逐页默认截图一张都拍不到。
    # 主页 / 清单页 / 加入弹窗三处共用一条 QueueHint，各留一张用来肉眼核对
    # 它们是不是同一套皮（文案、字号、图标、离命令栏的距离）。
    page.route(EVENTS_API, pump([
        ("task", {"phase": "begin", "task_id": "probe-queue-hint",
                  "name": "authors", "label": "采集清单里全部主播"})]))
    try:
        restart()

        def queue_home() -> None:
            go("home")
            page.wait_for_selector('[data-test="home-queue-hint"]', timeout=8000)
            page.wait_for_timeout(420)

        if not scene(page, out_dir, "queue-hint-home", "主页排队预告", queue_home):
            missed.append("queue-hint-home")

        def queue_authors() -> None:
            go("authors")
            page.wait_for_selector('[data-test="authors-queue-hint"]', timeout=8000)
            page.wait_for_timeout(420)

        if not scene(page, out_dir, "queue-hint-authors", "清单排队预告", queue_authors):
            missed.append("queue-hint-authors")

        def queue_dialog() -> None:
            page.locator('[data-test="authors-add"]').first.click()
            page.wait_for_selector('[data-test="author-add-queued"]', timeout=8000)
            page.wait_for_timeout(420)

        if scene(page, out_dir, "queue-hint-dialog", "弹窗排队预告", queue_dialog):
            try:
                page.locator('[data-test="author-add-cancel"]').first.click()
                page.wait_for_timeout(380)
            except Exception:  # noqa: BLE001
                page.keyboard.press("Escape")
        else:
            missed.append("queue-hint-dialog")
    finally:
        drop_stub()

    # 更新弹框：源码态 updater 的 mode 是 off，两个入口都是禁用的，
    # 这一张只有安装版/通知版出得来 —— 拿不到就如实报一句，不算探针失败。
    def update_dialog() -> None:
        go("settings")
        page.locator('[data-test="nav-diagnostics"]').first.click()
        page.wait_for_timeout(520)
        opener = page.locator('[data-test="update-open"]')
        if opener.count():
            opener.first.click()
        else:
            check_btn = page.locator('[data-test="update-check"]:not([disabled])')
            if not check_btn.count():
                raise RuntimeError("源码态 updater.mode=off，「检查更新」是禁用的")
            check_btn.first.click()
        page.wait_for_selector('[data-test="update-modal"]', timeout=6000)
        page.wait_for_timeout(420)

    if scene(page, out_dir, "dialog-update", "更新弹框", update_dialog):
        try:
            page.locator('[data-test="update-later"]').first.click()
            page.wait_for_timeout(380)
        except Exception:  # noqa: BLE001
            page.keyboard.press("Escape")
    else:
        print("  [注意] 更新弹框没拍到：源码态 updater.mode=off，两个入口都禁用")

    # 浅色主题：深色是默认，浅色这条路上最容易出现"深底配深字"
    def pick_theme(value: str) -> None:
        page.locator(f'[data-test="theme-seg"] [data-theme="{value}"]').first.click()
        page.wait_for_timeout(680)

    def to_light() -> None:
        go("settings")
        page.locator('[data-test="nav-appearance"]').first.click()
        page.wait_for_timeout(420)
        pick_theme("light")

    def to_dark() -> None:
        pick_theme("dark")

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

    # 窄窗那一轮：`DY_PROBE_WIN=WxH`。尺寸改了就把产物挪到 build/ 下 ——
    # 正式那套（1440×900 到 docs/images）必须来自同一条命令、同一个尺寸，
    # 否则"哪张图是哪一版"要翻日志才知道。
    win_env = os.environ.get("DY_PROBE_WIN", "").strip()
    narrow = False
    if win_env:
        match = re.fullmatch(r"(\d{3,4})x(\d{3,4})", win_env)
        if not match:
            print(f"DY_PROBE_WIN 要写成 WxH（收到 {win_env!r}）")
            return 2
        PROBE_WIN[:] = [int(match.group(1)), int(match.group(2))]
        narrow = True
    out_dir = ROOT / "build" / "probe-narrow" if narrow else ROOT / "docs" / "images"
    print(f"截图尺寸：{PROBE_WIN[0]}×{PROBE_WIN[1]}  →  {out_dir.relative_to(ROOT).as_posix()}")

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
            # 媒体库要等它自己报"数据到位"，别拿固定时长赌（见 READY_SELECTOR）
            wait_for = READY_SELECTOR.get(key)
            if wait_for:
                try:
                    page.wait_for_selector(wait_for, timeout=8000)
                    page.wait_for_timeout(420)  # 等计数动画落地（NumberTicker 从 0 滚上去）
                except Exception as exc:  # noqa: BLE001
                    print(f"  [注意] {label}没等到数据到位：{type(exc).__name__}")
            snapshot(page, out_dir / f"ui-{key}.png")
            size = (out_dir / f"ui-{key}.png").stat().st_size
            print(f"  [OK] {label:<8} ui-{key}.png  {size} bytes")

        # 顺手截一张整窗（含标题栏），用来核对窗口外观
        snapshot(page, out_dir / "ui-preview.png",
                 width=PROBE_WIN[0], height=PROBE_WIN[1])

        print("\n关键交互态：")
        missed = extra_scenes(page, out_dir)
        failed.extend(missed)

        # T15：格子尺寸（只打印，不截图），与缩略图缓存的 MAX_EDGE 封顶对照着看。
        if switch(page, "media"):
            page.wait_for_timeout(900)
            tile = page.evaluate(TILE_METRICS_JS) or {}
            if tile and not tile.get("error"):
                edge = max(tile["w"], tile["h"]) * tile["dpr"]
                print(f"\n格子尺寸：{tile['w']}×{tile['h']} CSS @dpr{tile['dpr']}，"
                      f"{tile.get('cols')} 列 —— 物理长边 {edge:.0f}px，"
                      f"MAX_EDGE 480 {'已封顶' if edge > 480 else '未触发'}")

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


if __name__ == "__main__":
    sys.exit(main())
