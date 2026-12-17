# -*- coding: utf-8 -*-
"""Electron 主窗口的 CDP 界面探针检查。"""

from __future__ import annotations

import json
import re
from urllib.parse import parse_qs, urlparse

from tools.testkit import check, section, skip
from tools.test_ui_style import load_tokens


# 主页 = 一行发射台。旧口径"三段式主控段（命令带 + 状态带 + 封面带）"于
# 2026-10-07 拆开（用户："主页还是保持简洁吧，只需要粘贴链接的那一行就行"）：
#   状态带（三格 + 四节点流水线）→ **标题栏**（那条线说的是"这台机器的通路通不通"，
#       跟当前在哪一页无关，塞在主页里等于其余四页全都看不到它）；
#   封面带（刚刚下好）→ 独立的**媒体库**页（它要分页、要按类型收窄、要大屏铺开）。
# 仍然不许的：假标题、表格、免链接入口、以及去站外取图 —— 主页现在一帧画面都不画，
# 流水线也不许留一份在这里。
HOME_CONSOLE_JS = """
() => {
  const home = document.querySelector('[data-page="home"]');
  if (!home) return { error: '主页没挂载' };
  const box = home.querySelector('[data-test="home-command"]');
  const hr = home.getBoundingClientRect();
  const br = box ? box.getBoundingClientRect() : null;
  return {
    launchers: home.querySelectorAll('[data-test="home-command"]').length,
    leftovers: ['home-status', 'home-strip']
      .filter((n) => home.querySelector('[data-test="' + n + '"]')),
    inputs: home.querySelectorAll('input').length,
    headings: home.querySelectorAll('h1,h2,h3').length,
    tables: home.querySelectorAll('table').length,
    chips: home.querySelectorAll('[data-test="chip-like"],[data-test="chip-favorite"]').length,
    tiles: home.querySelectorAll('[data-test="tile-wall"],[data-test="media-item"]').length,
    // 流水线搬去了标题栏，主页里连一个节点都不该剩
    nodes: home.querySelectorAll('[data-test="pipeline"]').length,
    // 发射台居中：中心偏差（px），左右与上下各一条
    offsetX: br ? Math.round(br.left + br.width / 2 - (hr.left + hr.width / 2)) : 999,
    offsetY: br ? Math.round(br.top + br.height / 2 - (hr.top + hr.height / 2)) : 999,
    // 发射台的实宽（px）：它是"一行"，铺满窗口就是又摊成了一整块
    width: br ? Math.round(br.width) : -1,
  };
}
"""

# 顶栏整机仪表条：四个节点恒在，跑起来时只亮当前那一段（束流也只有一个）。
# 它挂在标题栏上、在所有页面之上，所以这里从 document 取，不从某一页里取。
PIPELINE_JS = """
() => {
  const pipe = document.querySelector('[data-test="pipeline"]');
  if (!pipe) return { error: '标题栏里没有流水线' };
  const nodes = [...pipe.querySelectorAll('[data-test^="pipe-node-"]')];
  return {
    nodes: nodes.length,
    keys: nodes.map((el) => el.dataset.test.replace('pipe-node-', '')),
    running: pipe.dataset.running,
    leg: Number(pipe.dataset.leg),
    beams: pipe.querySelectorAll('.beam').length,
    // 被标成"正在走"的节点数：应当恰好是这一段的两头
    now: pipe.querySelectorAll('.node.now').length,
    inPage: document.querySelector('[data-page] [data-test="pipeline"]') ? 1 : 0,
    inTitlebar: document.querySelector('[data-test="titlebar"] [data-test="pipeline"]')
      ? 1 : 0,
  };
}
"""


# 表格卡片是否真的兜住了内容（2026-09-25：清单与记录页的表格都要包卡片）。
# 判据四条：表格里没有任何**画出来的**元素越过卡片底边、卡片没越过页面底边、
# 页面自身不产生滚动（滚动只允许发生在卡片内部），以及**表格没滚到底时最后一行
# 必须整行落在卡片内**。
# 注意"越过"要减去被滚动容器裁掉的部分：n-scrollbar-content 天生比容器高，
# 它是被 overflow:scroll 裁掉的，视觉上不会越界，直接量矩形会误判。
# 但这条豁免恰好会放过另一种毛病：卡片是 flex 项，内容太高时它会**收缩**去就内容，
# 于是溢出全被自己的 overflow:hidden 裁掉，前三条反而全绿（2026-10-06 P3 就这么
# 假通过了一次：表体上限给大了 28px，底下那几行被齐齐切掉半行却量不出来）。
# 所以 lastRow 不看盒子而看**最后一行**：表格没在纵向滚的时候，最后一行的底边
# 就该落在卡片的内容框里。盒子自己的 scrollHeight 不能用 —— naive 给横向滚动条
# 预留的那 37px 是空的，量它会把一张健康的页面报成红。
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
  const view = card.querySelector('.v-vl') || card.querySelector('.n-scrollbar-container');
  const rows = card.querySelectorAll('tbody tr');
  const last = rows.length ? rows[rows.length - 1] : null;
  const cs = getComputedStyle(card);
  const contentBottom = pr.bottom
    - (parseFloat(cs.paddingBottom) || 0) - (parseFloat(cs.borderBottomWidth) || 0);
  const vScroll = view ? view.scrollHeight - view.clientHeight > 1 : false;
  return {
    fits: Math.round(maxBottom - pr.bottom) <= 1,
    cardInPage: Math.round(pr.bottom - pgr.bottom) <= 1,
    pageOverflow: pageEl.scrollHeight - pageEl.clientHeight,
    lastRow: !last || vScroll ? 0
      : Math.round(last.getBoundingClientRect().bottom - contentBottom),
    cardH: Math.round(pr.height),
  };
}
"""

# 媒体库：库里所有文件的一面墙。它取代了主页那条「刚刚下好」的横带 ——
# 横带只露最近 20 格，"翻翻我都下过什么"却有分页、类型收窄、大屏铺开三件事要做。
# 量四件事：
#   items    —— 一页不超过 MEDIA_PAGE_SIZE(60)；
#   over / overflowX —— 格子不许越出网格卡片自己的左右边界，也不许横向溢出；
#   pageOverflow —— 整页不滚（滚动只发生在网格卡片里，卡片通高）；
#   dense    —— 紧凑档是多列（一列说明网格没铺开，等于大屏下又留了一条空）。
MEDIA_WALL_JS = """
() => {
  const page = document.querySelector('[data-page="media"]');
  if (!page) return { error: '媒体库没挂载' };
  const card = page.querySelector('[data-test="media-grid"]');
  const wall = page.querySelector('[data-test="tile-wall"]');
  const items = [...page.querySelectorAll('[data-test="media-item"]')];
  const media = [...page.querySelectorAll('.tile-media')];
  const kinds = [...page.querySelectorAll('[data-test="media-kinds"] .seg-item')];
  const cr = card ? card.getBoundingClientRect() : null;
  // ---- P12 虚拟窗口的三个数：一屏能放几行、墙上画了几个、离屏还剩几份媒体 ----
  const first = items[0];
  const gap = wall ? parseFloat(getComputedStyle(wall).rowGap) || 0 : 0;
  const stride = first ? first.getBoundingClientRect().height + gap : 0;
  const cols = wall ? getComputedStyle(wall).gridTemplateColumns.split(' ').length : 0;
  const visibleRows = (stride && card) ? Math.ceil(card.clientHeight / stride) : 0;
  // 离屏还挂着画面的格子（离得比 MediaGrid 那条 720px 的滞回线还远）——
  // 这个数必须是 0，否则"出屏幕的要释放掉"就没做到。P15 之后"挂着"看的是
  // 那一格还有没有 canvas：位图归缓存管，格子本身出预算就该整个撤掉。
  const stranded = cr ? items.filter((el) => {
    const r = el.getBoundingClientRect();
    const far = r.bottom < cr.top - 720 || r.top > cr.bottom + 720;
    return far && el.querySelector('.tile-media');
  }).length : -1;
  // 真正看得见的格子数（与卡片盒子交叠）。MediaGrid 的挂载预算是"看得见的全部
  // + 屏外最近 12 格"，所以这个数是那条预算的比较基准（P13）。
  const visItems = cr ? items.filter((el) => {
    const r = el.getBoundingClientRect();
    return r.bottom > cr.top && r.top < cr.bottom;
  }).length : -1;
  // 循环接回来的直接证据：同一件作品在第二轮会带 `#1` 后缀（MediaView 的槽位 key）。
  // 这个不依赖滚动位置有没有跟上 —— 只要墙铺到了第二轮，就一定有。
  const lapKeys = [...new Set(items
    .map((el) => (el.dataset.tile || '').split('#')[1])
    .filter((s) => s !== undefined && s !== ''))];
  const hint = (page.querySelector('[data-test="media-hint"]') || {}).textContent || '';
  const loaded = (hint.match(/已加载\\s*(\\d+)/) || [])[1] || '';
  const count = (hint.match(/共\\s*(\\d+)\\s*个/) || [])[1] || '';
  const lap = (hint.match(/第\\s*(\\d+)\\s*轮/) || [])[1] || '1';
  return {
    card: card ? 1 : 0,
    empty: page.querySelector('[data-test="media-empty"]') ? 1 : 0,
    kinds: kinds.map((el) => el.dataset.kind),
    active: kinds.filter((el) => el.getAttribute('aria-pressed') === 'true')
      .map((el) => el.dataset.kind),
    total: (page.querySelector('[data-test="media-total"]') || {}).textContent || '',
    hint,
    loaded,
    count,
    lap,
    items: items.length,
    cols: cols,
    stride,
    visibleRows,
    maxTiles: cols * (visibleRows + 6),
    mediaCount: media.length,
    visItems,
    stranded,
    lapKeys,
    scrollTop: card ? Math.round(card.scrollTop) : -1,
    scrollH: card ? Math.round(card.scrollHeight) : -1,
    clientH: card ? Math.round(card.clientHeight) : -1,
    fallbacks: page.querySelectorAll('.tile-fallback').length,
    bad: media.filter((el) => !String(el.dataset.src || '').includes('/api/media?'))
      .map((el) => String(el.dataset.src || el.tagName).slice(0, 60)),
    // P15：墙上不再挂活的媒体元素，画面是 canvas 上的一张位图。
    // `liveMedia` 必须是 0 —— 它是"每格一个 <video>"那一版唯一的残留信号。
    liveMedia: page.querySelectorAll('video,img').length,
    over: cr ? items.filter((el) => {
      const r = el.getBoundingClientRect();
      return r.left < cr.left - 1 || r.right > cr.right + 1;
    }).length : -1,
    overflowX: card ? Math.round(card.scrollWidth - card.clientWidth) : -1,
    pageOverflow: Math.round(page.scrollHeight - page.clientHeight),
    pageW: Math.round(page.getBoundingClientRect().width),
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

# 任务历史改成了流水（Timeline）+ 右侧常驻详情列，所以这里量的不是行高而是这几件事：
#   nodes / singleActive —— 节点数等于这一页的任务数，且永远只有一枚选中；
#   allButtons / nested —— **整行是一个 button**（组件自己的口径），里面不能再套
#     链接或按钮，否则键盘 Tab 会在一条任务里跳出三个焦点；
#   tonesOk —— 每颗点必须落在五种语气之一（ok/err/warn/live/idle），写错一档就是
#     一颗没有样式的透明点；
#   activeId ↔ sideId —— 主从同屏成立与否就看这两处是不是同一个编号；
#   animation —— 走带条已经在表"正在跑"，流水里的点不许再自己呼吸（常驻动画预算）。
RECORDS_RUNS_JS = """
() => {
  const tl = document.querySelector('[data-test="timeline"]');
  const side = document.querySelector('[data-test="run-detail"]');
  const split = document.querySelector('[data-test="runs-split"]');
  if (!tl) return { error: 'no timeline' };
  const rows = [...tl.querySelectorAll('.tl-row')];
  const tones = ['ok', 'err', 'warn', 'live', 'idle'];
  const active = rows.find((r) => r.classList.contains('active'));
  const dot = rows.length ? rows[0].querySelector('.tl-dot') : tl;
  return {
    nodes: rows.length,
    allButtons: rows.every((r) => r.tagName === 'BUTTON'),
    nested: tl.querySelectorAll('a,button').length - rows.length,
    singleActive: rows.filter((r) => r.classList.contains('active')).length,
    tonesOk: rows.every((r) => tones.includes(r.dataset.tone)),
    pressed: rows.filter((r) => r.getAttribute('aria-pressed') === 'true').length,
    activeId: active ? active.dataset.test.replace('tl-', '') : '',
    animation: getComputedStyle(dot).animationName,
    rail: !!tl.querySelector('.tl-rail'),
    cols: split ? getComputedStyle(split).gridTemplateColumns.split(' ').length : 0,
    solo: split ? split.classList.contains('is-solo') : null,
    sideId: side ? (side.querySelector('.side-id') || {}).textContent || '' : null,
    sideTone: side ? !!side.querySelector('.side-tone') : false,
    sideRows: side ? [...side.querySelectorAll('.side-row dt')].map((e) => e.textContent.trim()) : [],
    viewBtn: side ? side.querySelectorAll('[data-test="run-view-records"]').length : 0,
    delBtn: side ? side.querySelectorAll('[data-test="run-delete"]').length : 0,
  };
}
"""

# 封面网格：切的只是"怎么摆"，取数与表格同一份，所以第一判据是**格子数 == 表格行数**。
# 另外三件是这个视图特有的风险：
#   bad —— 画面只能来自本地 /api/media（file:// 被 CSP 拦、站外地址等于让界面联网）；
#   opsRest / sheetCount —— 操作是 hover 才浮出来的，静止时透明度必须是 0，
#     而每格都得真的包在 GlareCard 里（漏了就是 20 枚没有镀膜高光、也不跟手的方片）；
#   overflowX / pageOverflow —— 井底自己滚，整页不滚（与清单页同一条口径）。
RECORDS_GRID_JS = """
() => {
  const grid = document.querySelector('[data-test="records-grid"]');
  const pageEl = document.querySelector('[data-page]');
  if (!grid) return { error: 'no grid' };
  const items = [...grid.querySelectorAll('[data-test="grid-item"]')];
  const media = [...grid.querySelectorAll('.tile-media')];
  const ops = items.length ? items[0].querySelector('.tile-ops') : null;
  const gr = grid.getBoundingClientRect();
  return {
    items: items.length,
    tableGone: !document.querySelector('[data-test="records-table"]'),
    mediaCount: media.length,
    fallbacks: grid.querySelectorAll('.tile-fallback').length,
    bad: media.filter((el) => !String(el.dataset.src || '').includes('/api/media?'))
      .map((el) => String(el.dataset.src || el.tagName).slice(0, 60)),
    sheets: grid.querySelectorAll('.glare-card').length,
    titles: items.filter((el) => el.querySelector('.tile-title')).length,
    opsRest: ops ? parseFloat(getComputedStyle(ops).opacity) : -1,
    delBtns: grid.querySelectorAll('[data-test="grid-delete"]').length,
    overflowX: Math.round(grid.scrollWidth - grid.clientWidth),
    over: items.filter((el) => {
      const r = el.getBoundingClientRect();
      return r.left < gr.left - 1 || r.right > gr.right + 1;
    }).length,
    gridH: Math.round(gr.height),
    pageOverflow: pageEl ? Math.round(pageEl.scrollHeight - pageEl.clientHeight) : -1,
  };
}
"""


def _check_shell_and_home(page, views, switch):
    check("Vue 应用已挂载", page.locator("#app").count() > 0)

    # 外壳那侧 `app:info` 现在认来源（只把令牌交给界面自己那一页）。这条量的是
    # **别把自己人挡掉**：挡错了的表现是界面连不上内核、整页空，而不是一行报错。
    info = page.evaluate("""async () => {
      const got = await window.desktopAPI.info();
      return { base: got.apiBase || '', token: got.token || '', here: location.origin };
    }""") or {}
    check("app:info 仍然把内核地址与令牌交给界面这一页",
          bool(info.get("base")) and len(str(info.get("token"))) >= 32,
          str(info)[:200])

    # ---- 导航：五项，且锚点与路由表一致
    actual_views = page.eval_on_selector_all(
        "[data-view]", "els => els.map(e => e.dataset.view)"
    )
    check("导航只有五项", len(actual_views) == 5, f"实际 {actual_views}")
    check("导航项与约定一致（主页 / 媒体库 / 主页清单 / 下载记录 / 设置）",
          sorted(actual_views) == sorted(key for key, _ in views), f"实际 {actual_views}")
    check("导航里没有独立的「下载」或「日志」页",
          "download" not in actual_views and "logs" not in actual_views, f"实际 {actual_views}")

    # ---- 顶栏整机仪表条：流水线从主页搬上来了（P8）
    pipe = page.evaluate(PIPELINE_JS) or {}
    check("流水线挂在标题栏上（任何一页都看得到这台机器通不通）",
          pipe.get("inTitlebar") == 1, str(pipe))
    check("主页里不再留一份流水线（同一件事只有一个出处）",
          pipe.get("inPage") == 0, str(pipe))
    check("流水线四节点恒在（链接 / 内核 / 浏览器 / 落盘）",
          pipe.get("keys") == ["link", "kernel", "browser", "disk"], str(pipe))
    check("没在跑的时候流水线上一道束流都没有（常驻动画预算 0）",
          pipe.get("running") == "false" and pipe.get("beams") == 0
          and pipe.get("leg") == -1, str(pipe))
    # 主页原来那三格（内核 / 浏览器 / 登录态）折进了节点与侧栏账号位：
    # 前两个由节点自带状态，登录态交给侧栏底部那枚头像。
    check("内核 / 浏览器的状态挂在节点自己身上（不再是主页里那三格）",
          page.locator('[data-test="pipe-node-kernel"][data-state]').count() == 1
          and page.locator('[data-test="pipe-node-browser"][data-state]').count() == 1
          and page.locator('[data-test="account-card"]').count() == 1)

    # ---- 侧栏账号位：tooltip 撤了，换成"悬停浮出标签 + 真头像"
    account = page.locator('[data-test="account-card"]')
    idle_label = account.locator(".nav-label").evaluate(
        "el => getComputedStyle(el).opacity")
    account.hover()
    page.wait_for_timeout(220)
    shown_label = account.locator(".nav-label").evaluate(
        "el => getComputedStyle(el).opacity")
    check("账号位静止时不常驻文字、悬停才浮出「账号」（与导航那几枚同一套标签）",
          float(idle_label) == 0 and float(shown_label) > 0.9
          and account.locator(".nav-label").inner_text().strip() == "账号",
          f"静止 {idle_label} / 悬浮 {shown_label}")
    check("账号位没有 tooltip 弹层（那串读数撤下了图标轨）",
          page.locator(".n-tooltip").count() == 0)
    check("账号位有可读名字（撤了 tooltip 不等于读屏也没名字）",
          (account.get_attribute("aria-label") or "").startswith("账号"),
          str(account.get_attribute("aria-label")))
    check("头像位恰好一枚：有直链画直链，没有就退回字母章",
          account.locator(".account-photo").count()
          + account.locator(".account-avatar").count() == 1)
    page.wait_for_timeout(120)          # 让指针离开这枚，后面的主页检查不受悬停态影响

    # ---- 主页：一行发射台（取代旧的"三段式主控段"）
    check("默认落在主页", page.locator('[data-page="home"]').count() == 1)
    console = page.evaluate(HOME_CONSOLE_JS) or {}
    check("主页只剩一行（旧的封面带与状态带都不在）",
          console.get("launchers") == 1 and console.get("leftovers") == []
          and console.get("nodes") == 0 and console.get("tiles") == 0, str(console))
    check("主页只有一个输入口", console.get("inputs") == 1, str(console))
    check("发射台不写假标题、不摆表格",
          console.get("headings") == 0 and console.get("tables") == 0, str(console))
    # 2026-09-25 用户要求撤掉「我的喜欢 / 我的收藏」两个免链接入口
    check("主页不再有免链接入口（喜欢 / 收藏已撤）", console.get("chips") == 0, str(console))
    # 用户 2026-10-07 点名要的两条：「主页还是保持简洁吧」+ 大屏下不要一坨贴在顶上。
    # 注意别写 `x or 999`：offset 正好为 0（完全居中）时会被当成"没测到"——
    # 与 N36 同族（真值有业务含义时用 `is None` 判缺失，不用 `or`）。
    off_x, off_y = console.get("offsetX"), console.get("offsetY")
    check("发射台在窗口里水平垂直都居中",
          isinstance(off_x, (int, float)) and abs(off_x) <= 2
          and isinstance(off_y, (int, float)) and abs(off_y) <= 2, str(console))
    check("发射台仍是一行（不铺满窗口、不摊成一整块面板）",
          0 < (console.get("width") or -1) <= 720, str(console))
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
    check("深色主题下文字用品牌色抬亮一档（浮起件底色上 #FE2C55 只剩 4.4:1）",
          nested == "#ff4a6b", f"实际 {nested}")

    # ---- 逐页切换
    for key, label in views:
        check(f"能切到「{label}」页", switch(page, key),
              f'data-page="{key}" 没出现')

    return home_input


def _check_authors(page, switch):
    # ---- 主页清单的骨架
    switch(page, "authors")
    page.wait_for_timeout(600)
    headers = page.eval_on_selector_all(
        '[data-test="authors-table"] th',
        "els => els.map(e => e.innerText.trim())",
    )
    expected_cols = ["编号", "昵称", "链接", "作品数", "采集数", "已下载", "操作"]
    check("清单表头就是约定的七列（头像并入昵称格，没有次级信息列）",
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
        check("每一行都有单独的「检查这一位有没有更新」按钮",
              page.locator('[data-test="row-check"]').count() == row_count,
              f"{row_count} 行 / {page.locator('[data-test=\"row-check\"]').count()} 个按钮")
    else:
        skip("行内采集按钮的检查", "清单里没有数据")

    # ---- 档案详情抽屉（T8）：行尾「详情」钮 → 右侧抽屉。
    #      反向先行：抽屉**不在 DOM 里**，不是"隐藏着"—— 否则"出现了"这句话
    #      没有对照（e2e 按可见性做增量必须同时验反向）。
    #      数据不拦桩：GET /api/authors/{id} 打本地内核，沙箱种子库里就有主播
    #      （folder_name = 昵称、没有改名履历），与既有 get 类断言同手法。
    if row_count:
        check("详情抽屉初始不存在（不是隐藏着，是没有）",
              page.locator('[data-test="author-detail-drawer"]').count() == 0)
        check("每一行都有「详情」钮（抽屉入口）",
              page.locator('[data-test="author-detail"]').count() == row_count,
              f"{row_count} 行 / {page.locator('[data-test=\"author-detail\"]').count()} 个按钮")

        def read_detail() -> dict:
            """抽屉里的名字、目录、时间行数、履历形态，一次读全。"""
            return page.evaluate(
                "() => {"
                "  const d = document.querySelector('[data-test=\"author-detail-drawer\"]');"
                "  if (!d) return { open: false };"
                "  const q = (sel) => d.querySelector(sel);"
                "  const name = q('[data-test=\"detail-name\"]');"
                "  const folder = q('[data-test=\"detail-folder\"]');"
                "  return {"
                "    open: true,"
                "    name: name ? name.innerText.trim() : '',"
                "    folder: folder ? folder.innerText.trim() : '',"
                "    times: d.querySelectorAll('[data-test=\"detail-times\"] .detail-row').length,"
                "    hist: q('[data-test=\"detail-history\"]') ? 'list'"
                "          : q('[data-test=\"detail-history-empty\"]') ? 'empty' : 'none',"
                "  };"
                "}")

        # 表格第一行的昵称（列序由上面的表头检查钉住：编号/昵称/…；头像与昵称同格，
        # 所以读昵称那一格里的 .name-text，不能读整格 innerText —— 那会把头像字也拼进去）
        first_nick = page.evaluate(
            "() => {"
            "  const tr = document.querySelector('[data-test=\"authors-table\"] tbody tr');"
            "  const el = tr ? tr.querySelector('.name-text') : null;"
            "  return el ? el.innerText.trim() : '';"
            "}")
        page.locator('[data-test="author-detail"]').first.click()
        page.wait_for_selector('[data-test="author-detail-drawer"]', timeout=8000)
        # 等档案数据落进抽屉再读：只等外壳会读到"正在读取档案…"那个占位
        page.wait_for_selector(
            '[data-test="author-detail-drawer"] [data-test="detail-folder"]', timeout=8000)
        page.wait_for_timeout(300)
        detail = read_detail()
        check("点「详情」抽屉打开，且档案昵称就是这一行",
              detail.get("open") is True and detail.get("name") == first_nick
              and bool(first_nick), str(detail))
        # 种子里 folder_name 与昵称同值，所以目录格应该也是这个名字
        check("抽屉带着磁盘目录（folder_name）",
              detail.get("folder") == first_nick and bool(first_nick), str(detail))
        check("抽屉带着三个时间字段（上次采集 / 建档 / 更新）",
              detail.get("times") == 3, str(detail))
        check("没有改名履历时明说空态（不留一片空白）",
              detail.get("hist") == "empty", str(detail))
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        check("抽屉关得掉（Esc 之后不在 DOM 里）",
              page.locator('[data-test="author-detail-drawer"]').count() == 0)
        # 切行要重新拉：另一位主播的抽屉内容不能还是上一位的
        if row_count > 1:
            page.locator('[data-test="author-detail"]').nth(1).click()
            page.wait_for_selector('[data-test="author-detail-drawer"]', timeout=8000)
            page.wait_for_selector(
                '[data-test="author-detail-drawer"] [data-test="detail-folder"]', timeout=8000)
            page.wait_for_timeout(300)
            moved = read_detail()
            check("点另一行的详情，抽屉换成那一位（数据不跨行缓存）",
                  moved.get("open") is True and moved.get("name")
                  and moved.get("name") != detail.get("name"), str(moved))
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
    else:
        skip("详情抽屉的检查", "清单里没有数据")

    # 表格必须被卡片包住：滚动只发生在卡片内，窗口收窄时不顶破页面边界
    fit = page.evaluate(TABLE_CARD_FIT, '[data-test="authors-table"]') or {}
    check("清单表格包在卡片里、内容不越出卡片", fit.get("fits") is True, str(fit))
    check("清单卡片不越出页面", fit.get("cardInPage") is True, str(fit))
    check("清单页不产生整页滚动", (fit.get("pageOverflow") or 0) <= 1, str(fit))
    # 卡片一收缩，上面三条会一起变绿，而底下那几行是被切掉的 —— 直接量最后一行
    check("清单表格没滚到底时，最后一行整行落在卡片内（卡片没靠收缩裁内容）",
          (fit.get("lastRow") or 0) <= 1, str(fit))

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

    # ---- 空态：筛到 0 条不能念「还没有主页档案」（清单里明明有 30 位）。
    #      开发库这一档恰好是空的，真库里未必，所以两种空态各拿桩演一次；
    #      演完必须退回真数据，后面「修改弹窗」那一段要靠真行里的按钮。
    #      桩的形状照后端来：total 跟着 WHERE 走，所以失败这一档是 0，
    #      整张清单的人数只在 counts.all 里（第一版把 total 写成 30，
    #      于是这条检查在真数据下是绿的 —— 桩比被测代码乐观就等于没测）。
    empty_cases = {
        "failed": {
            "rows": [], "count": 0, "total": 0, "page": 1, "pages": 1,
            "page_size": 20, "status": "failed", "keyword": "", "sort": "default",
            "counts": {"all": 30, "complete": 3, "incomplete": 27,
                       "failed": 0, "disabled": 0},
        },
        "novel": {
            "rows": [], "count": 0, "total": 0, "page": 1, "pages": 1,
            "page_size": 20, "status": "all", "keyword": "", "sort": "default",
            "counts": {"all": 0, "complete": 0, "incomplete": 0,
                       "failed": 0, "disabled": 0},
        },
    }
    empty_holder = {"body": empty_cases["failed"]}
    empty_route = re.compile(r"/api/authors\?")
    page.route(empty_route, lambda route: route.fulfill(
        status=200, content_type="application/json",
        body=json.dumps(empty_holder["body"], ensure_ascii=False)))
    try:
        empty_title = '[data-test="authors-empty"] .empty-title'
        empty_body = '[data-test="authors-empty"]'
        page.click('[data-filter="failed"]')
        page.wait_for_timeout(900)
        title = (page.text_content(empty_title) or "").strip()
        check("筛到 0 条时，空态说的是这一档而不是整张清单",
              "失败" in title and "还没有" not in title, f"实际「{title}」")
        # 页头那个「共 N 位」以前吃的是 total（跟着 WHERE 走），一筛就掉到 0，
        # 和段控件上的「全部 30」当面对撞。等一拍再读，NumberTicker 还在滚数。
        page.wait_for_timeout(700)
        head = (page.text_content(".head-count") or "").strip()
        digits = re.search(r"\d+", head)
        check("筛到 0 条时，页头的人数仍是整张清单的 30 位",
              bool(digits) and digits.group() == "30", f"实际「{head}」")
        # 卡片按内容收，空态本来只有一小截；它得占住量出来的那条带，
        # 否则窗口下半截是一片空洞（方案 §2 问题 2 的空态版本）。
        band = page.eval_on_selector(empty_body, "el => el.getBoundingClientRect().height")
        check("空态占住整条表格带，卡片不缩成一小块", band >= 160, f"实际 {band:.0f}px")
        empty_holder["body"] = empty_cases["novel"]
        page.click('[data-filter="all"]')
        page.wait_for_timeout(900)
        title = (page.text_content(empty_title) or "").strip()
        check("清单真的为空时，空态回到「还没有主页档案」",
              "还没有主页档案" in title, f"实际「{title}」")
    finally:
        page.unroute(empty_route)
        # 点两下才回得去：status 已经是 all 时再点「全部」会被 setStatus 吃掉，
        # 不发请求，界面就永远停在桩上。
        page.click('[data-filter="incomplete"]')
        page.wait_for_timeout(700)
        page.click('[data-filter="all"]')
        page.wait_for_timeout(900)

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
        skip("修改弹窗的检查", "清单里没有数据")

    return row_count


def _check_records(page, switch):
    # ---- 下载记录：两个标签
    switch(page, "records")
    page.wait_for_timeout(600)
    tabs = page.eval_on_selector_all(
        '[data-test="record-tabs"] .n-tabs-tab',
        "els => els.map(e => e.innerText.trim())",
    )
    check("下载记录分成「任务历史 / 作品记录」两栏",
          len(tabs) == 2, f"实际 {tabs}")
    check("记录页没有分页条 / 每页条数下拉（分页已换成无限滚动）",
          page.locator('[data-page="records"] [data-test="pager"]').count() == 0
          and page.locator('[data-test="page-size"]').count() == 0)
    # 清空按钮各归各的标签页：用 data-test 定位，别按文案找（文案一改测试就废）
    # 注意：清空按钮只在有记录时渲染（count==0 显示空态提示）—— 用户清过
    # 任务历史后这里没有按钮是正常的，两种状态都算通过。
    check("任务历史有清空入口（无记录时为空态提示）",
          page.locator('[data-test="runs-clear"]').count() == 1
          or page.locator("text=还没有任务记录").count() >= 1)

    # ---- 任务历史：流水 + 右侧常驻详情（P4 把表格换成了 Timeline，明细不再藏抽屉）
    if page.locator('[data-test="timeline"]').count():
        digits = re.search(r"\d+", tabs[0] or "")
        run_count = int(digits.group()) if digits else -1
        runs = page.evaluate(RECORDS_RUNS_JS) or {}
        # 首批最多 page_size(20) 条（沙箱只有两条任务，到底了就是全部），
        # 条数对得上才是"画的就是取回来的那份"
        check("流水的节点数与已加载任务数一致（首批最多 20 条）",
              runs.get("nodes") == min(run_count, 20) and runs.get("nodes") > 0,
              f"{runs.get('nodes')} 个节点 / 标签 {run_count} 条")
        check("流水的整行是一颗按钮，里面不再套链接或按钮",
              runs.get("allButtons") is True and runs.get("nested") == 0, str(runs))
        check("任何时候只有一颗节点是选中态（aria-pressed 跟着走）",
              runs.get("singleActive") == 1 and runs.get("pressed") == 1, str(runs))
        check("每颗节点都落在五种语气之一，轨道也在",
              runs.get("tonesOk") is True and runs.get("rail") is True, str(runs))
        # 走带条已经在表"正在跑"，这里再呼吸一次就是两处常驻动画抢注意力
        check("流水里的点没有常驻动画",
              runs.get("animation") == "none", f"实际 {runs.get('animation')}")
        check("宽窗时明细常驻在右边一列（主从同屏，不藏进抽屉）",
              runs.get("cols") == 2 and runs.get("solo") is False, str(runs))
        check("详情列说的就是选中的那条任务",
              runs.get("sideId", "").strip() == f"#{runs.get('activeId')}", str(runs))
        # 六个字段是**恒定**的那一套；「续自」只在续跑行上多出来一行（R5：续跑
        # 产生新行、resumed_from 指向旧行）。这里只钉前六个的字面与顺序 ——
        # 用整份列表相等去断言，本机库里最新一条正好是续跑（2026-10-17 的 #33）
        # 时就假红，而界面对那一行本来就是对的。
        check("详情列把六个字段摊开，两个动作各一枚",
              (runs.get("sideRows") or [])[:6]
              == ["开始", "结束", "耗时", "结果", "体积", "来源"]
              and set(runs.get("sideRows") or []) - {"续自"} == {
                  "开始", "结束", "耗时", "结果", "体积", "来源"}
              and runs.get("viewBtn") == 1 and runs.get("delBtn") == 1
              and runs.get("sideTone") is True, str(runs))
        if runs.get("nodes", 0) > 1:
            # 点第二条：选中态与详情列必须一起跟过去，这是"主从同屏"唯一的实凭据
            page.locator('[data-test^="tl-"]').nth(1).click()
            page.wait_for_timeout(360)
            moved = page.evaluate(RECORDS_RUNS_JS) or {}
            check("点另一条任务，选中态和详情列一起跟过去",
                  moved.get("singleActive") == 1
                  and moved.get("sideId", "").strip() == f"#{moved.get('activeId')}"
                  and moved.get("activeId") != runs.get("activeId"),
                  f"{runs.get('activeId')} → {moved.get('activeId')}")
            page.locator('[data-test^="tl-"]').nth(0).click()
            page.wait_for_timeout(300)
    else:
        skip("流水与详情列的检查", "任务历史为空")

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
    check("作品记录把「发布」与「下载」两个时间分成两列",
          "发布" in record_heads and "下载" in record_heads,
          str(record_heads))
    # 行内删除按钮：每行操作列都有（有数据才查得到行）
    row_delete = page.locator('[data-test="record-delete"]').count()
    check("作品记录每行有删除按钮",
          row_delete == page.locator('[data-test="records-table"] tbody tr').count(),
          f"{row_delete} 个删除按钮")

    def loaded_count():
        text = page.text_content('[data-test="records-foot-note"]') or ""
        m = re.search(r"已加载\s*(\d+)", text)
        return int(m.group(1)) if m else -1
    fit = page.evaluate(TABLE_CARD_FIT, '[data-test="records-table"]') or {}
    check("作品记录表格包在卡片里、内容不越出卡片", fit.get("fits") is True, str(fit))
    check("作品记录卡片不越出页面", fit.get("cardInPage") is True, str(fit))
    check("记录页不产生整页滚动", (fit.get("pageOverflow") or 0) <= 1, str(fit))
    check("作品记录表格没滚到底时，最后一行整行落在卡片内（卡片没靠收缩裁内容）",
          (fit.get("lastRow") or 0) <= 1, str(fit))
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
        skip("固定列底色与横向溢出的检查", "作品记录没有数据")

    # 表尾钉在内容区下沿：卡片按内容收之后，清空与分页贴着窗口底（清单页一直是这么写的，
    # 记录页 2026-10-07 才对齐）。判据 = 表尾底边离页面内容框底边不超过 2px ——
    # 漏了 `margin-top: auto` 时它会紧贴表格、在一张大屏上留出上千像素的空。
    foot = page.evaluate("""() => {
      const pageEl = document.querySelector('[data-page="records"]');
      const footEl = document.querySelector('[data-test="records-foot"]');
      if (!pageEl || !footEl) return { error: 'no foot' };
      const cs = getComputedStyle(pageEl);
      const pr = pageEl.getBoundingClientRect();
      const fr = footEl.getBoundingClientRect();
      return { gap: Math.round(pr.bottom
        - (parseFloat(cs.paddingBottom) || 0) - fr.bottom) };
    }""") or {}
    check("表尾（清空 + 已加载读数）钉在内容区下沿，不跟着表格缩到中间",
          isinstance(foot.get("gap"), int) and abs(foot["gap"]) <= 2, str(foot))

    # ---- 视图切换：表格 / 封面切的是"怎么摆"，不是"取哪些"
    seg = page.eval_on_selector_all(
        '[data-test="record-views"] .seg-item',
        "els => els.map(e => [e.dataset.view, e.getAttribute('aria-pressed')])",
    )
    check("作品记录有「表格 / 封面」两档，默认落在表格",
          [s[0] for s in seg] == ["table", "grid"] and seg and seg[0][1] == "true",
          str(seg))
    if row_delete:
        page.locator('[data-view="grid"]').click()
        # 首屏格子由 IntersectionObserver 放行，等一帧以上再看画面
        page.wait_for_timeout(900)
        grid = page.evaluate(RECORDS_GRID_JS) or {}
        table_loaded = loaded_count()
        check("封面视图与表格取的是同一份已加载数据，表格同时退场",
              grid.get("items") > 0 and grid.get("tableGone") is True
              and grid.get("items") <= table_loaded,
              f"{grid.get('items')} 格（窗口）/ 已加载 {table_loaded} 条")
        check("每格都真的裹在镀膜卡里，标题与行内操作各一份",
              grid.get("sheets") == grid.get("items")
              and grid.get("titles") == grid.get("items")
              and grid.get("delBtns") == grid.get("items"), str(grid))
        check("封面格的画面只来自本地 /api/media（不许 file:// 与站外地址）",
              grid.get("bad") == [], str(grid.get("bad")))
        check("封面井底自己滚：格子不越界、整页不滚、井底吃满剩下那段",
              grid.get("overflowX") == 0 and grid.get("over") == 0
              and (grid.get("pageOverflow") or 0) <= 1
              and (grid.get("gridH") or 0) >= 200, str(grid))
        rest = grid.get("opsRest")
        check("行内操作静止时不占视线（透明度为 0，靠悬浮揭示）",
              isinstance(rest, (int, float)) and 0 <= rest < 0.05, f"实际 {rest}")
        # 悬浮揭示：格子由 IntersectionObserver 逐帧放行，第一次 hover 之后画面
        # 到位还可能把这一格往下顶半行 —— 指针就落到邻格上了（`.tile:hover` 于是
        # 不成立）。这是布局稳定前的窗口，实测会抖动，所以给有限次重试而不是靠
        # 一次赌中；读的始终是"这一枚自己的操作层"，不是文档里的第一枚。
        tile = page.locator('[data-test="grid-item"]').first
        hover_ops = 0.0
        for _ in range(4):
            tile.hover()
            page.wait_for_timeout(320)
            hover_ops = tile.locator(".tile-ops").evaluate(
                "el => parseFloat(getComputedStyle(el).opacity)")
            if isinstance(hover_ops, (int, float)) and hover_ops > 0.95:
                break
        check("悬浮到那一格时操作真的浮出来（不是一层点不到的透明壳）",
              isinstance(hover_ops, (int, float)) and hover_ops > 0.95, f"实际 {hover_ops}")

        tile = page.locator(
            '[data-test="grid-item"][data-media="video"][data-file-exists="true"]')
        if tile.count():
            tile.first.hover()
            page.wait_for_timeout(260)
            tile.first.locator('[data-test="grid-preview"]').click()
            page.wait_for_timeout(700)
            check("封面格的操作钮点开预览弹窗",
                  page.locator('[data-test="preview-modal"]').count() == 1)
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
        else:
            skip("封面格预览检查", "这一页没有文件仍在的视频")

        page.locator('[data-view="table"]').click()
        page.wait_for_timeout(500)
        check("切回表格又是原来那张表，网格同时退场",
              page.locator('[data-test="records-table"]').count() == 1
              and page.locator('[data-test="records-grid"]').count() == 0)
    else:
        skip("封面网格的检查", "作品记录没有数据")

    # ---- 按类型筛选（2026-10-08 用户：「下载记录里还要再加一个按作品类型分类的下拉框」）
    #      判据三件：请求真带了 media_type（服务端筛，不是这一页在前端滤）、
    #      换档回到第 1 页、表里只剩那一档的类型。撤销走芯片的叉。
    type_queries: list = []
    type_route = re.compile(r"/api/records\?")

    def count_type(route):
        type_queries.append(parse_qs(urlparse(route.request.url).query))
        route.continue_()

    page.route(type_route, count_type)
    try:
        type_sel = page.locator('[data-test="record-type"]')
        check("作品记录有「按类型筛选」下拉（档位与媒体库同一套词汇）",
              type_sel.count() == 1)
        type_sel.click()
        page.wait_for_timeout(360)
        opts = page.eval_on_selector_all(
            ".n-base-select-option", "els => els.map(e => e.innerText.trim())")
        check("下拉五档齐（全部 / 视频 / 图片 / 音频 / 其他），每档带计数",
              [o.split("（")[0] for o in opts] == ["全部", "视频", "图片", "音频", "其他"],
              str(opts))
        page.locator(".n-base-select-option").nth(1).click()   # 视频
        page.wait_for_timeout(900)
        picked = type_queries[-1] if type_queries else {}
        check("选「视频」把 media_type 发给了内核（服务端筛，不是前端滤这一页）",
              (picked.get("media_type") or [""])[0] == "video", str(picked)[:200])
        check("换类型档时回到第 1 页（不接着上一档的页码）",
              (picked.get("page") or [""])[0] == "1", str(picked)[:200])
        cells = page.eval_on_selector_all(
            '[data-test="records-table"] tbody tr td:nth-child(3)',
            "els => [...new Set(els.map(e => e.innerText.trim()))]")
        check("收窄之后表里只剩「视频」那一档（类型列说真话）",
              cells == ["视频"], f"类型列实际 {cells}")
        chip = page.locator('[data-test="type-filter"]')
        check("生效中的类型筛选在控制带挂出芯片", chip.count() == 1)
        chip.locator(".chip-x").click()
        page.wait_for_timeout(900)
        cleared = type_queries[-1] if type_queries else {}
        check("点芯片的叉撤掉类型筛选（请求回到不带 media_type）",
                (cleared.get("media_type") or [""]) == [""]
                and page.locator('[data-test="type-filter"]').count() == 0,
                str(cleared)[:200])
    finally:
        page.unroute(type_route)

    # ---- 按任务筛到零条：空态必须说清是"哪一批"下没有作品
    #
    # 桩照 `records_payload` 的整份形状给（rows/count/total/page/pages/page_size
    # + 回显的 run_id/author_uid/author_name/media_type/order/dir）：store 是
    # `data.records = result` 整份替换，少回显一个 run_id 就等于把筛选态本身
    # 测没了 —— N37 那次假绿正是"桩比真接口宽容"。
    def stub_zero_records(route):
        query = parse_qs(urlparse(route.request.url).query)
        page_size = int((query.get("page_size") or ["10"])[0] or 10)
        route.fulfill(status=200, content_type="application/json", body=json.dumps({
            "rows": [], "count": 0, "total": 0, "page": 1, "pages": 1,
            "page_size": page_size,
            "run_id": int((query.get("run_id") or ["0"])[0] or 0),
            "author_uid": (query.get("author_uid") or [""])[0],
            "author_name": (query.get("author_name") or [""])[0],
            "media_type": (query.get("media_type") or [""])[0],
            "order": (query.get("order") or ["published"])[0],
            "dir": (query.get("dir") or ["desc"])[0],
        }, ensure_ascii=False))

    zero_route = re.compile(r"/api/records\?")
    page.route(zero_route, stub_zero_records)
    try:
        page.locator('[data-test="record-tabs"] .n-tabs-tab').nth(0).click()
        page.wait_for_timeout(420)
        if page.locator('[data-test="run-view-records"]').count():
            run_id = (page.text_content('[data-test="run-detail"] .side-id') or "").strip()
            page.locator('[data-test="run-view-records"]').first.click()
            page.wait_for_timeout(700)
            bar = (page.text_content('[data-test="run-filter"]') or "").strip()
            check("「看这批作品」落到作品记录标签并挂上任务筛选",
                  page.locator('[data-test="run-filter"]').count() == 1 and run_id in bar,
                  f"筛选条「{bar}」")
            labels = page.eval_on_selector_all(
                '[data-test="record-tabs"] .n-tabs-tab',
                "els => els.map(e => e.innerText.trim())",
            )
            check("挂上筛选后标签写的是「筛出」，不是整库条数",
                  "筛出" in (labels[1] if len(labels) > 1 else ""), str(labels))
            title = (page.text_content('[data-test="records-empty"] .empty-title') or "").strip()
            check("按任务筛到零条时空态点名是哪一批（不是「还没有作品记录」）",
                  f"{run_id} 下没有作品" in title, f"实际「{title}」")
            # P9 把筛选条从"带边框的提示条 + n-button"换成了一枚**芯片**，
            # 撤销动作是芯片尾巴那颗原生 `.chip-x`（不再是 Naive 按钮）。
            clear = page.locator('[data-test="run-filter"] .chip-x')
            check("任务筛选条带着一键「显示全部」", clear.count() == 1)
        else:
            skip("「看这批作品」链路的检查", "任务历史为空")
    finally:
        page.unroute(zero_route)
        if page.locator('[data-test="run-filter"]').count():
            page.locator('[data-test="run-filter"] .chip-x').first.click()
            page.wait_for_timeout(800)
        back = loaded_count()
        left = page.locator('[data-test="run-filter"]').count()
        check("清掉任务筛选后筛选条退场，真数据又回到原来已加载的条数",
              left == 0 and back == 20,
              f"残留筛选条 {left} 条 / 已加载 {back} 条")

    # ---- 只按类型筛到零条：空态必须点名那一档，不能剩一句空的「下没有作品」
    page.route(zero_route, stub_zero_records)
    try:
        page.locator('[data-test="record-tabs"] .n-tabs-tab').nth(1).click()
        page.wait_for_timeout(420)
        page.locator('[data-test="record-type"]').click()
        page.wait_for_timeout(360)
        page.locator(".n-base-select-option").nth(3).click()   # 音频
        page.wait_for_timeout(800)
        title = (page.text_content('[data-test="records-empty"] .empty-title') or "").strip()
        check("只按类型筛到零条时，空态点名是哪一档",
              "音频" in title and "下没有作品" in title, f"实际「{title}」")
        if page.locator('[data-test="type-filter"] .chip-x').count():
            page.locator('[data-test="type-filter"] .chip-x').first.click()
            page.wait_for_timeout(600)
    finally:
        page.unroute(zero_route)
        # 桩把那两次取数都答成零条，撤销后要点一次重载把真数据填回来，
        # 否则后面「清掉筛选又是原来那几行」那类断言会读到一个空表。
        page.locator('[data-test="records-reload"]').click()
        page.wait_for_timeout(800)

    # ---- 无限滚动：分页条退场，滚到底自动追加下一批（作品记录 / 封面 / 任务历史）
    page.locator('[data-test="record-tabs"] .n-tabs-tab').nth(1).click()
    page.wait_for_timeout(500)
    if page.locator('[data-test="records-table"] tbody tr').count():
        table_first = loaded_count()
        dom_first = page.locator('[data-test="records-table"] tbody tr').count()
        page.evaluate(
            "() => { const t = document.querySelector('[data-test=\"records-table\"]');"
            " const el = t && (t.querySelector('.v-vl') || t.querySelector('.n-scrollbar-container'));"
            " if (el) el.scrollTop = el.scrollHeight; }")
        page.wait_for_timeout(900)
        table_second = loaded_count()
        dom_second = page.locator('[data-test="records-table"] tbody tr').count()
        check("作品记录滚到底自动加载下一批，虚拟滚动只保留可视行",
              table_second > table_first and dom_second <= 24,
              f"已加载 {table_first} → {table_second} / DOM {dom_first} → {dom_second} 行")
        page.locator('[data-view="grid"]').click()
        page.wait_for_timeout(800)
        grid_first = loaded_count()
        grid_dom_first = page.locator('[data-test="grid-item"]').count()
        page.eval_on_selector(
            ".grid-card", "el => { el.scrollTop = el.scrollHeight; }")
        page.wait_for_timeout(900)
        grid_second = loaded_count()
        grid_dom_second = page.locator('[data-test="grid-item"]').count()
        struts = page.locator(".grid-card .v-strut").count()
        check("封面视图滚到底自动追加，虚拟窗口只挂可视 ±2 行",
              grid_second > grid_first and struts == 2
              and grid_dom_second < grid_second,
              f"已加载 {grid_first} → {grid_second} / DOM {grid_dom_first} → {grid_dom_second} 格")
        page.locator('[data-view="table"]').click()
        page.wait_for_timeout(500)
    else:
        skip("作品记录无限滚动检查", "作品记录为空")

    # 任务历史无限滚动：沙箱只有两条任务，用桩造 25 条（两页）验"滚到底追加"。
    def stub_many_runs(route):
        query = parse_qs(urlparse(route.request.url).query)
        page_size = int((query.get("page_size") or ["20"])[0] or 20)
        page_no = int((query.get("page") or ["1"])[0] or 1)
        total = 25
        pages = max(1, (total + page_size - 1) // page_size)
        page_no = min(max(1, page_no), pages)
        start = (page_no - 1) * page_size
        end = min(start + page_size, total)
        rows = [{
            "id": 9000 + i,
            "task_type": "download",
            "target_label": f"桩任务 {i}",
            "target_url": "",
            "status": "completed",
            "started_at": "2026-12-16 10:00:00",
            "finished_at": "2026-12-16 10:00:10",
            "total_count": 1, "success_count": 1,
            "failed_count": 0, "skipped_count": 0,
            "total_bytes": 1024, "trigger": "manual", "resumable": False,
        } for i in range(start, end)]
        route.fulfill(status=200, content_type="application/json", body=json.dumps({
            "rows": rows, "count": total, "total": total,
            "page": page_no, "pages": pages, "page_size": page_size,
        }, ensure_ascii=False))

    runs_route = re.compile(r"/api/runs\?")
    page.route(runs_route, stub_many_runs)
    try:
        page.locator('[data-test="records-reload"]').click()
        page.wait_for_timeout(900)
        page.locator('[data-test="record-tabs"] .n-tabs-tab').nth(0).click()
        page.wait_for_timeout(500)
        runs_first = page.locator('[data-test="timeline"] .tl-row').count()
        note = (page.text_content('[data-test="runs-foot-note"]') or "").strip()
        check("任务历史首屏只取一批（20 条），脚注写已加载/总数",
              runs_first == 20 and "已加载 20 / 25 条" in note,
              f"{runs_first} 个节点 / 脚注「{note}」")
        page.eval_on_selector(
            ".tl-card", "el => { el.scrollTop = el.scrollHeight; }")
        page.wait_for_timeout(900)
        runs_second = page.locator('[data-test="timeline"] .tl-row').count()
        more = (page.text_content('[data-test="runs-more"]') or "").strip()
        check("任务历史滚到底自动追加下一批并停在全量",
              runs_second == 25 and "已全部加载" in more,
              f"{runs_first} → {runs_second} 个节点 / 状态「{more}」")
    finally:
        page.unroute(runs_route)
        page.locator('[data-test="records-reload"]').click()
        page.wait_for_timeout(800)

    page.locator('[data-test="record-tabs"] .n-tabs-tab').nth(0).click()
    page.wait_for_timeout(420)


def _check_media(page, switch):
    # ---- 媒体库：库里所有文件的一面墙（取代主页那条「刚刚下好」的横带） ----
    check("能切到「媒体库」页", switch(page, "media"))
    # 切过去的第一时间读一次页头：这一页要取 60 行、每行还要算 file_exists，
    # 是本项目里最慢的一条请求，store 的初值又是 0 条 —— 不挡一下就会先闪一句
    # 「共 0 个文件 / 媒体库还是空的」，读起来像后端返回了空库。
    flash = page.evaluate(
        "() => { const el = document.querySelector('[data-test=\"media-total\"]');"
        " return el ? el.textContent.trim() : null; }")
    # 等它自己报"数据到位"（MediaView 的 ready），别拿固定时长赌
    page.wait_for_selector('[data-page="media"][data-ready="true"]', timeout=8000)
    page.wait_for_timeout(700)
    wall = page.evaluate(MEDIA_WALL_JS) or {}
    check("取数没回来之前页头一个数字都不报（不许闪一个假的「共 0 个文件」）",
          not flash or not flash.startswith("共 0 个文件"), str(flash))
    check("媒体库挂出了网格卡片（滚动发生在卡片里，整页不滚）",
          wall.get("card") == 1 and (wall.get("pageOverflow") or 0) <= 1, str(wall))
    check("类型档五档齐（全部 / 视频 / 图片 / 音频 / 其他），默认停在「全部」",
          wall.get("kinds") == ["all", "video", "image", "audio", "other"]
          and wall.get("active") == ["all"], str(wall))
    check("媒体库有排序控件", page.locator('[data-test="media-sort"]').count() == 1)
    # P10：翻页条退场（改无限滚动），主播筛选进场
    check("媒体库不再有翻页条（P10 起是无限滚动）",
          page.locator('[data-page="media"] .n-pagination').count() == 0)
    check("媒体库有「按主播筛选」下拉",
          page.locator('[data-test="media-author"]').count() == 1)

    if not wall.get("items"):
        check("库空着时给的是空态（不是一片白）", wall.get("empty") == 1, str(wall))
        skip("媒体库网格的量测", "库里没有下载记录")
        return

    # P12：墙是**虚拟窗口**，DOM 里的格子数由"一屏放得下几行"决定，与总条数无关。
    # 所以这条不再钉"一页不超过 60"—— 窗口化之后那个数既不随页走（库大时窗口里会
    # 多过 60），也不是内存敞口的指标了。改成钉"不超过一屏 + 上下各两行"：
    # 多出来那几行是滚动与媒体挂载的余量，再多就说明窗口没在起作用。
    check("墙上一屏的格子数不超过一屏 + 上下各两行（虚拟窗口没把整库铺出来）",
          0 < (wall.get("items") or 0) <= (wall.get("maxTiles") or 0) + 2,
          f"格子 {wall.get('items')} / 上限 {wall.get('maxTiles')}"
          f"（{wall.get('cols')} 列 × 约 {wall.get('visibleRows')} 行可见）")
    check("紧凑档是多列的墙（只有一列就等于大屏下又留了一条空）",
          (wall.get("cols") or 0) >= 3, str(wall))
    check("封面格不越出网格卡片自己的左右边界，也不横向溢出",
          wall.get("over") == 0 and wall.get("overflowX") == 0, str(wall))
    check("封面画面全部来自本地 /api/media（不出现 file:// 与站外地址）",
          wall.get("bad") == [], str(wall.get("bad")))
    # P15：这一页不再往 DOM 里放 `<video>`/`<img>` —— 解码用的元素住在 thumbQueue
    # 的元素池里（不在文档内），墙上只有画好的一张张 canvas。
    # 这条钉住"别退回每格一个活媒体"：那一版每滚一行就要造/毁几十个解码器。
    check("墙上一个活的媒体元素都没有（画面走 canvas + ImageBitmap）",
          wall.get("liveMedia") == 0, f"活媒体 {wall.get('liveMedia')} 个")

    def open_and_close(target) -> bool:
        """点一格，看预览弹窗有没有起来，起来后用 Esc 收掉。"""
        target.first.click()
        page.wait_for_timeout(900)
        opened = page.locator('[data-test="preview-modal"]').count() == 1
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)
        return opened

    # 文件已不在的记录不许落进旧兜底（打开资源管理器）。把接口拦下来，
    # 只数有没有请求，不真让外壳去开外部程序。
    open_calls: list = []

    def stub_open_dir(route):
        open_calls.append(route.request.post_data)
        route.fulfill(status=200, content_type="application/json", body='{"ok":true}')

    open_pattern = re.compile(r"/api/system/open-dir$")
    page.route(open_pattern, stub_open_dir)
    try:
        missing = page.locator(
            '[data-test="media-item"][data-file-exists="false"]')
        if missing.count():
            missing.first.click()
            page.wait_for_timeout(450)
            check("文件已不在时点封面不打开外部程序", not open_calls, str(open_calls))
            check("文件已不在时也不弹空预览",
                  page.locator('[data-test="preview-modal"]').count() == 0)
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
        else:
            skip("缺失文件点击检查", "媒体库里没有文件已丢失的记录")
    finally:
        page.unroute(open_pattern)

    video = page.locator(
        '[data-test="media-item"][data-media="video"][data-file-exists="true"]')
    if video.count() == 0:
        skip("预览检查", "媒体库里没有文件仍在的视频")
    else:
        check("点封面会打开预览弹窗", open_and_close(video))
        closed = page.evaluate(
            "() => { const el = document.querySelector('[data-test=\"preview-modal\"]');"
            " return !el || !el.getClientRects().length; }"
        )
        check("预览弹窗能关掉（Esc）", closed is True)

    # 图集的代表行是首图那个文件、不是目录，所以点它应当进弹窗（2026-10-03 用户报过
    # 一次分流写错：一下去就弹资源管理器）。
    album = page.locator(
        '[data-test="media-item"][data-media="image_album"][data-file-exists="true"]')
    if album.count() == 0:
        skip("图集预览检查", "媒体库里没有文件仍在的图集")
    else:
        check("点图集首图进预览弹窗（不是打开资源管理器）", open_and_close(album))

    # ---- 类型收窄：必须把类型发给内核，而不是把一页 60 条在前端滤一遍。
    #      前端滤会让"这一档里到底有多少"永远是错的（第 2 页的图片翻不到）。
    queries: list = []
    records_pattern = re.compile(r"/api/records\?")

    def record_query(route):
        queries.append(parse_qs(urlparse(route.request.url).query))
        route.continue_()

    page.route(records_pattern, record_query)
    try:
        page.locator('[data-test="media-kinds"] [data-kind="image"]').click()
        page.wait_for_timeout(900)
        last = queries[-1] if queries else {}
        check("点「图片」档把类型收窄发给了内核（image_album + image 一起）",
              (last.get("media_type") or [""])[0] == "image_album,image",
              str(last)[:200])
        check("排序也进了同一条请求（不是只在界面上摆了个下拉）",
              (last.get("order") or [""])[0] == "published"
              and (last.get("dir") or [""])[0] == "desc", str(last)[:200])
        kinds = page.eval_on_selector_all(
            '[data-test="media-item"]',
            "els => [...new Set(els.map((e) => e.dataset.media))]")
        check("收窄之后墙上只剩这一档的类型",
              set(kinds) <= {"image", "image_album"}, f"实际 {kinds}")
        after = page.evaluate(MEDIA_WALL_JS) or {}
        check("段控件的选中态跟着切到「图片」", after.get("active") == ["image"], str(after))

        # ---- 按主播筛选（P10 新加）：选项来自 /api/records/filters，
        #      选中后要带着 key 去内核，而不是把这一页在前端滤一遍。
        author = page.locator('[data-test="media-author"]')
        author.click()
        page.wait_for_timeout(400)
        options = page.locator(".n-base-select-option")
        if options.count() >= 2:
            options.nth(1).click()          # 第 0 项是「全部主播」
            page.wait_for_timeout(1000)
            picked = queries[-1] if queries else {}
            key = ((picked.get("author_uid") or [""])[0]
                   or (picked.get("author_name") or [""])[0])
            check("选主播后把 author_uid / author_name 带给了内核", bool(key),
                  str(picked)[:200])
            check("换主播筛选时回到第 1 页（不接着上一档的页码）",
                  (picked.get("page") or [""])[0] == "1", str(picked)[:200])
            # 回到「全部主播」：后面那条无限滚动的检查要在一张完整的墙上做
            author.click()
            page.wait_for_timeout(300)
            page.locator(".n-base-select-option").nth(0).click()
            page.wait_for_timeout(900)
        else:
            skip("「按主播筛选」检查", "记录里只有一个主播")
    finally:
        page.unroute(records_pattern)
        page.locator('[data-test="media-kinds"] [data-kind="all"]').click()
        page.wait_for_timeout(800)

    # ---- 窗口化 + 循环（P12）。
    #      旧口径是"滚到底自动续下一页、墙上的格子变多"—— 窗口化之后那两条都不成立：
    #      格子数是**恒定**的（这正是不爆内存的原因），增长的是已加载条数与滚动空间。
    #      所以这里钉三件事：
    #        ① 滚多远，DOM 里的格子数都还是一屏那么些；
    #        ② 离屏超过 MediaGrid 那条 720px 滞回线的格子，不再挂着 <video>/<img>；
    #        ③ 全库取完之后继续触底，墙接着往下长（回到开头），而且不多打一次接口。
    sentinel = page.locator('[data-test="media-sentinel"]')

    def wall_now():
        return page.evaluate(MEDIA_WALL_JS) or {}

    def scroll_to_bottom():
        page.eval_on_selector(
            '[data-test="media-grid"]',
            "el => { el.scrollTop = el.scrollHeight; }")
        page.wait_for_timeout(1100)

    head = wall_now()
    if not head.get("items"):
        skip("窗口化检查", "墙上没有格子")
    else:
        scroll_to_bottom()
        mid = wall_now()
        check("滚到中段，DOM 里的格子数还是「一屏那么多」（窗口没跟着滚动距离长）",
              (mid.get("items") or 0) <= (mid.get("maxTiles") or 0) + 2,
              f"{head.get('items')} → {mid.get('items')}（上限 {mid.get('maxTiles')}）")
        # P13：旧口径是"挂着的媒体 ≤ 墙上的格子数"—— 那条**永远是绿的**，
        # 因为修复前每一格都挂着媒体（顺带把占位符的存在也掩盖了）。真正要钉的是
        # **屏外预挂的量**：预算按格子数算（看得见的全挂 + 屏外最近 12 格），
        # 所以"挂着的媒体 - 看得见的格子"不该超过两三行。窗口越大越能看出差别：
        # 修复前 2200×1300 下是 110 格全挂。
        media_n, vis_n = mid.get("mediaCount") or 0, mid.get("visItems") or 0
        check("挂着的媒体只比看得见的多两三行（屏外不再整排预挂 <video>）",
              0 < media_n <= vis_n + (mid.get("cols") or 0) * 3,
              f"媒体 {media_n} / 看得见 {vis_n} / 格子 {mid.get('items')}"
              f" / 列 {mid.get('cols')}")
        check("离屏超过 720px 的格子已经把画面交还（出屏幕的要释放掉）",
              mid.get("stranded") == 0, f"滞留在外的：{mid.get('stranded')}")

        # ---- P14：拖窗口不许连锁取数、也不许把用户挪走。
        #      用户口径：「缩放窗口会导致疯狂滚动进而导致疯狂加载」。修复前实测
        #      （贴底拖一轮）：位置被甩回顶部、期间连发 4~7 个请求。
        #      现场必须挑「贴底 + 还没取完」—— 只有 hasMore 为真时触底才会真的去
        #      取下一页，取完之后触底只是加轮，"疯狂"也就无从体现了。
        zoom_hits: list = []

        def count_zoom(route):
            zoom_hits.append(route.request.url)
            route.continue_()

        zoom_pattern = re.compile(r"/api/records\?")
        origin = page.evaluate("() => [window.innerWidth, window.innerHeight]")
        page.route(zoom_pattern, count_zoom)
        try:
            page.set_viewport_size({"width": origin[0], "height": origin[1]})
            page.wait_for_timeout(600)
            scroll_to_bottom()
            page.wait_for_timeout(1000)
            before = wall_now()
            hits0 = len(zoom_hits)
            for w in (origin[0] - 280, origin[0] + 120,
                      origin[0] - 160, origin[0]):
                page.set_viewport_size({"width": w, "height": origin[1]})
            page.wait_for_timeout(1500)
            after = wall_now()
        finally:
            page.unroute(zoom_pattern)
            page.set_viewport_size({"width": origin[0], "height": origin[1]})
            page.wait_for_timeout(500)

        moved = abs((after.get("scrollTop") or 0) - (before.get("scrollTop") or 0))
        drift = max((after.get("stride") or 0) * 6, 200)
        check("缩放窗口不再连锁取数（拖窗口不等于往下滚）",
              len(zoom_hits) - hits0 <= 1,
              f"缩放期间新发 {len(zoom_hits) - hits0} 个 /api/records"
              f"（已加载 {before.get('loaded')} → {after.get('loaded')}）")
        check("缩放窗口不把用户挪走（拖完还在他看的那一段）",
              (after.get("scrollTop") or 0) > 0 and moved <= drift,
              f"scrollTop {before.get('scrollTop')} → {after.get('scrollTop')}"
              f"（容差 {round(drift)}，行距 {after.get('stride')}）")

        # 触底直到全库取完（哨兵不再说"还有更多"），再触一次看它是不是接着长
        for _ in range(16):
            label = (sentinel.inner_text() if sentinel.count() else "").strip()
            if "还有更多" not in label:
                break
            scroll_to_bottom()
        end = wall_now()
        loaded, total_n = end.get("loaded") or "", end.get("count") or ""
        if not loaded or not total_n or int(loaded) < int(total_n):
            skip("「到底回到开头」检查", f"还没取完（{loaded}/{total_n}）")
        else:
            before_h, before_loaded = end.get("scrollH") or 0, int(loaded)
            # 「循环往下接」只对**一屏装不下**的库成立。整库矮于一屏时（1 件的库
            # 把窗口拉大就是这个形状），触底根本不用滚、哨兵常驻视野 —— 放任加轮
            # 就是无限复制（2026-10-08 用户报的现场：1 件的库长满一屏复制品，
            # 页脚报到"第 15 轮"）。所以这里按形状分岔检查，而 1 件的库恰是守卫那条。
            fits = (end.get("scrollH") or 0) <= (end.get("clientH") or 0) + 40
            scroll_to_bottom()
            page.wait_for_timeout(800)
            scroll_to_bottom()
            lap = wall_now()
            if fits:
                check("整库一屏装得下：反复触底不再加轮（不再长出一墙复制品）",
                      (lap.get("scrollH") or 0) <= before_h + 40,
                      f"滚动高度 {before_h} → {lap.get('scrollH')}"
                      f"（可视高 {end.get('clientH')}，格子 {lap.get('items')}）")
                check("页脚不再报轮次，哨兵改口说『就这些』",
                      int(lap.get("lap") or 1) == 1
                      and "就这些" in (lap.get("hint") or "")
                      + (sentinel.inner_text() if sentinel.count() else ""),
                      f"轮次 {lap.get('lap')}｜页脚「{lap.get('hint')}」")
            else:
                check("全库看完后再触底，墙接着往下长（回到开头，不是「到这儿就没了」）",
                      (lap.get("scrollH") or 0) > before_h + 100,
                      f"滚动高度 {before_h} → {lap.get('scrollH')}")
                check("接着长出来的那一轮不多打接口（复用同一份行，不是把库再拉一遍）",
                      int(lap.get("loaded") or 0) == before_loaded,
                      f"已加载 {before_loaded} → {lap.get('loaded')}")
                check("接回来的那段墙上真有格子，且没有滞留的媒体",
                      (lap.get("items") or 0) > 0 and lap.get("stranded") == 0,
                      f"格子 {lap.get('items')} / 滞留 {lap.get('stranded')}")
                # 这条钉的是**行为**（接回来的那段墙上真的是第二轮的行），不是页脚文案 ——
                # 文案依赖滚动位置跟没跟上，而"触底接下一轮"是异步的、位置不会自己跟上去。
                check("接回来的那段墙上真的是第二轮的行（槽位带轮次后缀，复用同一份数据）",
                      bool(set(lap.get("lapKeys") or []) - {"0"}),
                      f"轮次后缀 {lap.get('lapKeys')}（0 = 第一轮）")
                check("页脚报出当前是第几轮（循环对用户是明说的，不是「怎么又是这些」）",
                      int(lap.get("lap") or 1) >= 2,
                      f"轮次 {lap.get('lap')}｜页脚「{lap.get('hint')}」｜"
                      f"scrollTop {lap.get('scrollTop')} / scrollH {lap.get('scrollH')} /"
                      f" 格子 {lap.get('items')} / 行距 {lap.get('stride')} /"
                      f" 可见行 {lap.get('visibleRows')}")
            # 收回顶部：后面的检查（切页、外观）都从默认位置开始
            page.eval_on_selector(
                '[data-test="media-grid"]', "el => { el.scrollTop = 0; }")
            page.wait_for_timeout(400)

    switch(page, "home")
    page.wait_for_timeout(1200)

    # 离场收口：这一页的内存几乎都在 JS 堆之外 —— ImageBitmap 的位图、池位
    # <video> 的解码缓冲，放下引用不等于还给系统，得主动 close() / 断源 / 摘 DOM。
    # 池位住在 document.body 的那个离屏宿主里，媒体卡片早就没了它还在，所以
    # 上面那条「墙上一个活的媒体元素都没有」根本看不见它 —— 这一条专钉宿主。
    leftover = page.evaluate("""
        () => {
          const hosts = [...document.querySelectorAll('[aria-hidden]')]
            .filter((d) => d.style.position === 'fixed');
          const n = (sel) => hosts.reduce((a, h) => a + h.querySelectorAll(sel).length, 0);
          // 剩了要能说出是谁造的：src 指向哪条记录、readyState 走到哪一步、
          // 这一页还在不在（在=没拆，不在=拆完之后被谁复活了）。
          const vids = [...document.querySelectorAll('video')].map((v) => ({
            src: decodeURIComponent(v.currentSrc || v.src || '').split('/').slice(-1)[0],
            inHost: !!v.closest('[aria-hidden]'),
            readyState: v.readyState,
          }));
          return {
            videos: n('video'), imgs: n('img'), hosts: hosts.length, vids,
            page: document.querySelector('[data-page]')?.dataset.page || '?',
          };
        }
    """) or {}
    check("离开媒体库之后解码器池位已拆掉（堆外那截由卸载主动归还）",
          leftover.get("videos") == 0 and leftover.get("imgs") == 0,
          f"离场仍剩 <video> {leftover.get('videos')} / <img> {leftover.get('imgs')}"
          f"（宿主 {leftover.get('hosts')} 个｜当前页 {leftover.get('page')}｜"
          f"{leftover.get('vids')}）")


def _check_settings_and_tasks(page, home_input, row_count, switch):
    # ---- 设置：外观三档真的会改变令牌
    #
    # 期望值现读 tokens.js，不写死十六进制。这几条量的是"令牌 → apply.js →
    # :root 变量"这条链在运行时通不通，写死色值等于把链路检查降级成
    # "改主题时记得同步改测试"（D97 把深色底调成深空蓝黑时，#101014 就漏在这红过一次）。
    tokens = load_tokens()
    themes = tokens["themes"]
    dens = tokens["density"]

    switch(page, "settings")
    page.wait_for_timeout(700)

    # 导航列是一张**内嵌卡片**（P11）。旧版是负外距出血的贴边色带：左沿顶到内容区
    # 左沿、只剩右侧一道发丝线 —— 与右边那张卡片不是一层东西，读起来是"一条侧栏
    # 贴着一条内容"（用户原话「这块要用卡片包起来」）。现在钉三件事：左沿内缩、
    # 四边各 1px 边框、有圆角。**不钉具体颜色**：材质改档时这条不该跟着红。
    rail_card = page.evaluate(
        "() => { const el = document.querySelector('[data-test=\"settings-menu\"]');"
        " const shell = document.querySelector('[data-test=\"sidenav\"]');"
        " const s = getComputedStyle(el); const r = el.getBoundingClientRect();"
        " return { inset: Math.round(r.x - shell.getBoundingClientRect().right),"
        "  borders: [s.borderTopWidth, s.borderRightWidth,"
        "   s.borderBottomWidth, s.borderLeftWidth],"
        "  radius: s.borderTopLeftRadius, w: Math.round(r.width) }; }"
    )
    check("分区导航是一张内嵌卡片（左沿内缩 + 四边 1px 边框 + 圆角）",
          rail_card["inset"] >= 8 and rail_card["borders"] == ["1px"] * 4
          and rail_card["radius"] != "0px",
          str(rail_card))

    # 面板宽度**铺满**内容区（P10）。旧口径是"常规窗口收 940 的阅读宽度、
    # ≥1800px 才放宽到 1420" —— 那条在 1440 下就留了右边一条空，随 P10 一起退场。
    # 现在钉的是"面板比 940 宽"（右沿对齐与通高在同一次量里另有断言）。
    panel = page.locator('[data-test="settings-panel"]').bounding_box()
    check("面板不再收 940（P10 起铺满内容区）",
          bool(panel) and panel["width"] > 941, str(panel and round(panel["width"])))
    cols = page.evaluate(
        "() => { const el = document.querySelector('.items');"
        " return el ? getComputedStyle(el).gridTemplateColumns.split(' ').length : -1; }")
    check("开关组是单列高密度参数行", cols == 1, f"实际 {cols} 列")

    page.locator('[data-test="nav-appearance"]').first.click()
    page.wait_for_timeout(500)
    check("外观有主题 / 密度 / 动效三控",
          page.locator('[data-test="theme-seg"]').count() == 1
          and page.locator('[data-test="density-seg"]').count() == 1
          and page.locator('[data-test="motion-seg"]').count() == 1)

    page.locator('[data-test="theme-seg"] [data-theme="light"]').click()
    page.wait_for_timeout(700)
    light_text = page.evaluate(
        "getComputedStyle(document.documentElement)"
        ".getPropertyValue('--brand-text').trim()"
    ).lower()
    check("切浅色后文字用品牌色换成压暗的一档",
          light_text == themes["light"]["brandText"].lower(), f"实际 {light_text}")
    light_bg = page.evaluate(
        "getComputedStyle(document.documentElement)"
        ".getPropertyValue('--bg-surface').trim()"
    ).lower()
    check("浅色主题底色也跟着换",
          light_bg == themes["light"]["bgSurface"].lower(), f"实际 {light_bg}")

    # 密度：行高令牌与 Naive 的表体都跟着走，所以量 :root 上的 --row-h
    page.locator('[data-test="density-seg"] [data-density="comfortable"]').click()
    page.wait_for_timeout(500)
    row_h = page.evaluate(
        "getComputedStyle(document.documentElement).getPropertyValue('--row-h').trim()"
    )
    check("切舒适后行高令牌换成舒适档",
          row_h == dens["comfortable"]["row"], f"实际 {row_h}")

    # 减动效：偏好落在 html[data-motion]，CSS 那条把过渡压到 0.01ms。
    # 量的是真实控件的计算值 —— 只查属性的话，规则写错选择器也能过。
    page.locator('[data-test="motion-seg"] [data-motion="reduce"]').click()
    page.wait_for_timeout(400)
    motion_state = page.evaluate("document.documentElement.dataset.motion")
    seg_time = page.evaluate(
        "() => getComputedStyle(document.querySelector('[data-test=\"theme-seg\"] .seg-item'))"
        ".transitionDuration"
    )

    def to_ms(value: str) -> float:
        value = value.strip()
        return float(value[:-2]) if value.endswith("ms") else float(value[:-1]) * 1000

    ms = max((to_ms(x) for x in seg_time.split(",")), default=999)
    check("减动效落到 html[data-motion] 并把过渡压平",
          motion_state == "reduced" and ms <= 1, f"{motion_state} / {seg_time}")
    prefs = page.evaluate(
        "() => window.desktopAPI && window.desktopAPI.getUiPrefs ? window.desktopAPI.getUiPrefs() : null"
    ) or {}
    check("主题 / 密度 / 动效偏好写进数据根的 ui-prefs（跨重启保留，不再随随机端口丢）",
          prefs.get("theme") == "light" and prefs.get("density") == "comfortable"
          and prefs.get("motion") == "reduce", str(prefs))

    # 逐项切回默认，免得把偏好留在"浅色 + 舒适 + 减动效"影响后面的截图
    page.locator('[data-test="motion-seg"] [data-motion="full"]').click()
    page.locator('[data-test="density-seg"] [data-density="compact"]').click()
    page.locator('[data-test="theme-seg"] [data-theme="dark"]').click()
    page.wait_for_timeout(600)
    back = page.evaluate(
        "getComputedStyle(document.documentElement).getPropertyValue('--bg-base').trim()"
    ).lower()
    check("切回深色主题", back == themes["dark"]["bgBase"].lower(), f"实际 {back}")

    # ---- 诊断区的进程内存读数（T12）：走外壳桥 app:metrics（getAppMetrics 只在
    #      主进程拿得到，内核看不见渲染进程与 GPU 的账）。真起 Electron 才有这条
    #      通道，所以这里量的是真读数：行数、单位、合计与采样时刻。
    page.locator('[data-test="nav-diagnostics"]').first.click()
    page.wait_for_timeout(1400)   # 首次采样 + 一次渲染
    mem = page.evaluate(
        "() => { const box = document.querySelector('[data-test=\"mem-readout\"]');"
        " if (!box) return null;"
        " const rows = [...box.querySelectorAll('.mem-row')];"
        " const foot = box.querySelector('.mem-foot');"
        " return { rows: rows.length,"
        "          labels: rows.map((r) => r.querySelector('.mem-label').innerText.trim()),"
        "          values: rows.map((r) => r.querySelector('.mem-value').innerText.trim()),"
        "          foot: foot ? foot.innerText.trim() : '',"
        "          empty: box.querySelectorAll('.mem-empty').length }; }")
    check("诊断区把进程内存读出来（主进程 / 界面 / GPU 至少三行）",
          bool(mem) and mem["rows"] >= 3 and mem["empty"] == 0, str(mem)[:240])
    check("读数带单位（不是一串裸数字）",
          bool(mem) and all(any(u in v for u in ("B", "MB", "GB"))
                            for v in mem["values"]),
          str(mem and mem["values"])[:200])
    check("合计与采样时刻都写在块尾",
          bool(mem) and "合计" in mem["foot"] and "采样于" in mem["foot"],
          str(mem and mem["foot"])[:160])
    # ---- 诊断区版式：上半区放性能数据（摘要 + 内存），下半区通栏日志（用户
    #      2026-12-16：「性能数据放到上半部分，日志显示也优化一下放到下半部分」）。
    geom = page.evaluate(
        "() => { const d = document.querySelector('[data-test=\"diag-panel\"]');"
        " if (!d) return null;"
        " const perf = d.querySelector('[data-test=\"diag-perf\"]');"
        " const log = d.querySelector('[data-test=\"diag-log\"]');"
        " const panel = log ? log.querySelector('[data-test=\"settings-log-panel\"]') : null;"
        " const mem = d.querySelector('[data-test=\"mem-readout\"]');"
        " if (!perf || !log || !panel || !mem) return null;"
        " const r = (el) => el.getBoundingClientRect();"
        " const dr = r(d);"
        " return { diagH: Math.round(dr.height), diagW: Math.round(dr.width),"
        "          perfTop: Math.round(r(perf).top - dr.top),"
        "          perfBottom: Math.round(r(perf).bottom - dr.top),"
        "          logTop: Math.round(r(log).top - dr.top),"
        "          logH: Math.round(r(log).height),"
        "          logW: Math.round(r(log).width),"
        "          panelH: Math.round(r(panel).height),"
        "          memInPerf: perf.contains(mem) }; }")
    check("诊断区上半区是性能数据（运行摘要 + 进程内存），下半区是日志",
          bool(geom) and geom["memInPerf"]
          and geom["perfTop"] < geom["perfBottom"] <= geom["logTop"]
          and geom["logTop"] >= geom["diagH"] * 0.4,
          str(geom)[:240])
    check("下半区日志通栏铺满并撑满剩余高度（文件列表 + 正文）",
          bool(geom) and geom["logW"] >= geom["diagW"] * 0.85
          and geom["panelH"] >= 180 and geom["logH"] >= 240,
          str(geom)[:240])

    # 反向：这块只属于诊断页 —— 切到外观就不该还在（那会变成常驻读数）。
    page.locator('[data-test="nav-appearance"]').first.click()
    page.wait_for_timeout(420)
    check("离开诊断页后读数块整块退场（不常驻）",
          page.locator('[data-test="mem-readout"]').count() == 0)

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
    # Bento 的立证：前两项同一行、第三项已经换行。旧版一列排下来 6 个开关要吃
    # 600px，面板下半截整块空底（方案 §4.4 量的就是这一处）。
    tops = page.evaluate(
        "() => [...document.querySelectorAll('[data-page=\"settings\"] .item')]"
        ".slice(0, 3).map((el) => Math.round(el.getBoundingClientRect().top))"
    )
    check("开关逐行竖排",
          len(tops) == 3 and tops[0] < tops[1] < tops[2], str(tops))

    # 面板按内容收高、宽度**铺满**内容区：内容少的开关组下面留出页面底，
    # 不再硬撑成一块通高空壳（原版精修口径）。
    pane = page.evaluate(
        "() => { const q = (s) => document.querySelector(`[data-page=\"settings\"] ${s}`)"
        ".getBoundingClientRect(); const b = q('.body'), p = q('.panel'), r = q('.rail');"
        "return [Math.round(p.height), Math.round(b.height), Math.round(p.width),"
        " Math.round(b.right - p.right), Math.round(r.height), Math.round(r.top - p.top)]; }"
    )
    check("面板按内容收高（不再硬撑通高）", pane[0] < pane[1], str(pane))
    check("面板宽度铺满内容区（右沿对齐，不再收 940）",
          pane[3] <= 1, str(pane))
    # 两栏各按内容收高、顶边对齐：左边导航卡与右边面板在同一水平带。
    check("导航卡与面板顶边同带（两张并排的卡）",
          abs(pane[5]) <= 1 and pane[4] < pane[1], str(pane))
    # 设置项是发丝线隔开的单列高密度行，不是一张张带圆角的卡片。
    check("设置项是发丝线参数行（无卡片底与圆角）",
          page.evaluate(
              "() => [...document.querySelectorAll('[data-page=\"settings\"] .item')]"
              ".slice(0, 5).every((el) => {"
              " const s = getComputedStyle(el);"
              " return parseFloat(s.borderTopLeftRadius) === 0"
              " && parseFloat(s.borderBottomWidth) > 0"
              " && s.backgroundColor === 'rgba(0, 0, 0, 0)'; })"))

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

            page.locator('[data-test="row-check"]').first.click()
            page.wait_for_timeout(500)
            last = calls[-1] if calls else {}
            check("行内「检查这一位」发的是带地址的 refresh（不是整批、也不是采集）",
                  last.get("mode") == "refresh"
                  and str(last.get("url", "")).startswith("https://"),
                  str(last)[:160])
            check("任务标签点名到这一位（任务条上看的是一句人话）",
                  str(last.get("label", "")).startswith("检查 "),
                  repr(last.get("label")))
        finally:
            page.unroute(re.compile(r"/api/tasks$"))
    else:
        skip("采集入口的请求验证", "清单里没有数据")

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


def _check_overlays(page, switch) -> None:
    """P6 弹层与残件：验的是"弹层共用同一套材质与令牌"，不是像素。

    运行态那几层只能桩事件流演出来：源码态探针不会真起任务，而日志、槽位、
    统计全是内核从 /api/events 推的。桩形状照 task.js 的 handleEvent 给，
    少一个键就是白测（同 N37 的教训）。
    """
    from tools.ui_probe import EVENTS_API, LOG_LINES, RUN_EVENTS, sse_body

    switch(page, "home")
    page.wait_for_timeout(400)
    hits: list = []
    page.route(EVENTS_API, lambda route: (
        hits.append(route.request.url[-40:]),
        route.fulfill(status=200,
                      content_type="text/event-stream; charset=utf-8",
                      body=sse_body(RUN_EVENTS)))[0])
    # 必须先接线再重载：EventSource 是外壳一起来就建好的长连接，route 装在那之后
    # 拦不到已经开着的那条 —— 拦不到就验到的是真内核的静默流，桩白写。
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("[data-page]", timeout=10000)
    try:
        # 桩是"读完即断"的响应：EventSource 会重连并再命中这条桩，等一拍让第一段落地
        page.wait_for_timeout(2500)
        check("桩出的事件流把界面推进了运行态",
              page.locator('[data-test="taskbar"]').count() == 1,
              f"桩命中 {len(hits)} 次：{hits[:2]}")

        # 整机仪表条：跑起来时只亮"正在走"的那一段，且只画一道束流。
        # 这两条合起来就是常驻动画预算那一条（运行中 2 个：走带条 + 流水线束流）。
        pipe = page.evaluate(PIPELINE_JS) or {}
        # `leg` 为 0 是合法值（"链接 → 内核"那一段），别用 `or -1` 把 0 当缺失。
        leg = pipe.get("leg")
        check("跑起来时流水线报自己在跑，并指出骑在哪一段",
              pipe.get("running") == "true"
              and isinstance(leg, int) and 0 <= leg <= 2, str(pipe))
        check("流水线只画一道束流（不是三段同时亮）",
              pipe.get("beams") == 1, str(pipe))
        check("正在走的那一段两头被点亮（其它节点各归各位）",
              pipe.get("now") == 2 and pipe.get("nodes") == 4, str(pipe))

        page.locator('[data-test="open-detail"]').first.click()
        page.wait_for_selector('[data-test="detail-drawer"]', timeout=8000)
        page.wait_for_timeout(420)
        slots = page.locator('[data-test="detail-drawer"] .slot-row').count()
        # 下界是 2 而不是桩里的 4 个槽位：finish 那两档（一档成功、一档失败）会在
        # 2.5s 后自行退场（stores/task.js），而这儿先等的是流落地、再开抽屉，
        # 时间点落在退场之后。判"没退场的还在"才是稳定的，退场本身不该由这条验。
        # 重连会再演一遍 begin（它清空 slots），所以给一次重读的机会。
        slots = page.locator('[data-test="detail-drawer"] .slot-row').count()
        if slots < 2:
            page.wait_for_timeout(900)
            slots = page.locator('[data-test="detail-drawer"] .slot-row').count()
        check("任务详情抽屉从标题栏点开，槽位真的排出来了",
              slots >= 2, f"槽位 {slots} 行")

        page.locator('[data-test="detail-drawer"] .n-tabs-tab').nth(1).click()
        page.wait_for_timeout(420)
        metrics = page.evaluate(
            "() => {"
            "  const cell = document.querySelector('.metric');"
            "  if (!cell) return null;"
            "  const cs = getComputedStyle(cell);"
            "  const value = cell.querySelector('.metric-value');"
            "  return { border: parseFloat(cs.borderTopWidth) || 0,"
            "           family: getComputedStyle(value).fontFamily,"
            "           numeric: getComputedStyle(value).fontVariantNumeric };"
            "}")
        check("计量格是软底不是卡中卡（描边为 0）",
              metrics is not None and metrics["border"] == 0, str(metrics)[:160])
        check("统计数字用 display 字族并开 tabular-nums",
              metrics is not None and "Bahnschrift" in metrics["family"]
              and "tabular-nums" in metrics["numeric"], str(metrics)[:200])

        page.locator('[data-test="detail-drawer"] .n-tabs-tab').nth(2).click()
        page.wait_for_selector('[data-test="log-stream"]', timeout=8000)
        page.wait_for_timeout(520)
        logs = page.evaluate(
            "() => {"
            "  const to = (v) => { const d = document.createElement('i');"
            "    d.style.cssText = 'position:fixed;left:-9999px;background-color:' + v;"
            "    document.body.appendChild(d);"
            "    const out = getComputedStyle(d).backgroundColor; d.remove(); return out; };"
            "  const cs = getComputedStyle(document.documentElement);"
            "  const box = document.querySelector('[data-test=\"log-stream\"]');"
            "  return { lines: box.querySelectorAll('.log-line').length,"
            "           bg: getComputedStyle(box).backgroundColor,"
            "           well: to(cs.getPropertyValue('--bg-well')),"
            "           sample: [...box.querySelectorAll('.log-tx')].slice(0, 3)"
            "                    .map((e) => e.textContent.slice(0, 24)),"
            "           errs: box.querySelectorAll('.lv-error').length };"
            "}")
        # 桩是"读完即断"的响应，EventSource 重连会把同一段再演一遍，所以判下界
        check("日志流把桩出来的行都画上了（含错误那一档）",
              logs["lines"] >= len(LOG_LINES) and logs["errs"] >= 1,
              f"桩命中 {len(hits)} 次 " + str(logs)[:200])
        check("日志箱是「井」那一档材质，不是外壳底色",
              logs["bg"] == logs["well"], f"{logs['bg']} vs {logs['well']}")

        # 采集撞见人机验证（用户 2026-10-07 点名：过验证时界面一声不响，人不知道该
        # 看哪儿）。内核那条现在会报 waiting_captcha，界面认这个状态自己把浏览器推出来。
        page.unroute(EVENTS_API)
        page.route(EVENTS_API, lambda route: route.fulfill(
            status=200, content_type="text/event-stream; charset=utf-8",
            body=sse_body([("state", {"state": "waiting_captcha",
                                      "detail": "浏览器里出现了人机验证，请手动完成"})])))
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector('[data-test="browser-dock"]', timeout=8000)
        page.wait_for_timeout(600)
        check("内核报 waiting_captcha 时内嵌浏览器自己弹出来（不该让用户去找按钮）",
              page.locator('[data-test="browser-dock"]').count() == 1)
        # 报"为什么多了半屏"的是 dock 自己那条头（BrowserDock 的 REASONS.captcha）：
        # 下沿走带条 `v-if="task.running"`，卡住时恰恰没进度可画；标题栏那颗胶囊的
        # 头一个词在桩里又会退成「内核未连接」（connected 由真 health / EventSource 决定），
        # 所以「waiting_captcha → 等待验证」这条映射由守卫【6.1c】在源码上钉，
        # 这侧只验"原因真上了屏"。
        head = ""
        if page.locator('[data-test="browser-dock"] .dock-head').count():
            head = page.locator('[data-test="browser-dock"] .dock-head') \
                .inner_text().replace("\n", " ")
        check("弹出来的同时 dock 那条头把原因写在脸上（人知道要动手干什么）",
              "人机验证" in head, head[:200])
        pill = ""
        if page.locator('[data-test="status-pill"]').count():
            pill = page.locator('[data-test="status-pill"]').inner_text().replace("\n", " ")
        check("标题栏那颗胶囊也带上内核那句原文（状态与原因同一个出处）",
              "人机验证" in pill, pill[:200])
    finally:
        page.unroute(EVENTS_API)
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
        except Exception:  # noqa: BLE001
            pass
        # 桩出来的 running 没人收尾，重载把 store 归零再往下验
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("[data-page]", timeout=10000)
        page.wait_for_timeout(1600)

    # 弹窗宽度只有一个来源：内容 teleport 到 body，scoped 里的宽度是死代码，
    # 这类"写了不生效"的坑必须用真渲染结果来堵。
    switch(page, "authors")
    page.wait_for_timeout(500)
    page.locator('[data-test="row-edit"]').first.click()
    page.wait_for_selector('[data-test="edit-save"]', timeout=6000)
    page.wait_for_timeout(420)
    widths = page.evaluate(
        "() => {"
        "  const card = document.querySelector('[data-test=\"author-edit-modal\"]');"
        "  const cs = getComputedStyle(document.documentElement);"
        "  const px = (v) => Math.round(parseFloat(v));"
        "  const probe = (sel) => { const el = card.querySelector(sel);"
        "    if (!el) return null; const s = getComputedStyle(el);"
        "    return { size: px(s.fontSize), lh: px(s.lineHeight) }; };"
        "  return { w: Math.round(card.getBoundingClientRect().width),"
        "           want: px(cs.getPropertyValue('--dialog-w')),"
        "           card: px(getComputedStyle(card).fontSize),"
        "           label: probe('.field-label'), hint: probe('.field-hint'),"
        "           aux: { size: px(cs.getPropertyValue('--fs-aux')),"
        "                  lh: px(cs.getPropertyValue('--lh-aux')) },"
        "           note: { size: px(cs.getPropertyValue('--fs-note')),"
        "                   lh: px(cs.getPropertyValue('--lh-note')) } };"
        "}")
    check("卡片式模态吃的就是 --dialog-w 这一档宽度",
          abs(widths["w"] - widths["want"]) <= 1, str(widths))
    # 光看字号不够：卡片自己若是同一档，继承下来照样"通过"。所以先要求卡片字号
    # 与标签不同档，再连行高一起对着令牌判 —— 这组值只可能是那条共享类给的。
    check("弹层字段版式来自共享类（标签 fs-aux/lh-aux、注脚 fs-note/lh-note）",
          widths["card"] != widths["label"]["size"]
          and widths["label"] == widths["aux"]
          and widths["hint"] == widths["note"], str(widths))
    page.locator('[data-test="edit-cancel"]').first.click()
    page.wait_for_timeout(420)

    surfaces = page.evaluate(
        "() => {"
        "  const cs = getComputedStyle(document.documentElement);"
        "  const to = (prop) => { const d = document.createElement('i');"
        "    d.style.cssText = 'position:fixed;left:-9999px;background-color:'"
        "      + cs.getPropertyValue(prop);"
        "    document.body.appendChild(d);"
        "    const out = getComputedStyle(d).backgroundColor; d.remove(); return out; };"
        "  const input = document.querySelector('input:not([disabled])');"
        "  return { sel: getComputedStyle(document.body, '::selection').backgroundColor,"
        "           selWant: to('--brand-soft'),"
        "           caret: getComputedStyle(input).caretColor, caretWant: to('--brand') };"
        "}")
    check("选区底色从令牌取（不是系统那套蓝）",
          surfaces["sel"] == surfaces["selWant"], str(surfaces)[:200])
    check("输入光标跟着品牌色走",
          surfaces["caret"] == surfaces["caretWant"], str(surfaces)[:200])


AUTHOR_FILTERS_STUB = json.dumps({
    "authors": [{"sec_uid": "UID_A", "name": "沙箱甲作者", "count": 12},
                {"sec_uid": "UID_B", "name": "沙箱乙作者", "count": 3}],
    "author_total": 250,
    "types": {"video": 10, "image_album": 2},
}, ensure_ascii=False)

AUTHOR_OPTIONS_JS = """
() => [...document.querySelectorAll('.n-base-select-option')].map((e) => ({
  text: e.innerText.trim(),
  off: e.classList.contains('n-base-select-option--disabled')
       || e.getAttribute('aria-disabled') === 'true',
}))
"""


def _check_author_limit(page, switch) -> None:
    """主播下拉的 200 上限与「还有 N 位未列出」（T13）。

    真数据凑不出 250 位主播，所以靠桩：内核回 2 个选项 + author_total=250，
    界面必须补一行**不可选**的第 4 项。反向那半条用真实数据验 —— 没截断时
    一个 disabled 项都不许有，否则"永远补一行"这种错也会绿。
    """
    filters_api = re.compile(r"/api/records/filters")

    def stub(route):
        route.fulfill(status=200, content_type="application/json",
                      body=AUTHOR_FILTERS_STUB)

    page.route(filters_api, stub)
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("[data-page]", timeout=10000)
    try:
        switch(page, "media")
        page.wait_for_timeout(800)
        page.locator('[data-test="media-author"]').click()
        page.wait_for_timeout(460)
        rows = page.evaluate(AUTHOR_OPTIONS_JS) or []
        check("截断时下拉补一行「还有 N 位未列出」且不可选",
              len(rows) == 4 and rows[-1]["off"] is True
              and "248" in rows[-1]["text"], str(rows)[:240])
    finally:
        page.unroute(filters_api)
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
        except Exception:  # noqa: BLE001
            pass
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("[data-page]", timeout=10000)
        page.wait_for_timeout(1600)

    # 反向：真实数据远不到上限，不许冒出不可选项
    switch(page, "media")
    page.wait_for_timeout(1000)
    page.locator('[data-test="media-author"]').click()
    page.wait_for_timeout(460)
    rows = page.evaluate(AUTHOR_OPTIONS_JS) or []
    check("没截断时一个不可选项都没有（防「永远补一行」的假绿）",
          bool(rows) and all(not r["off"] for r in rows), str(rows)[:240])
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
    except Exception:  # noqa: BLE001
        pass


def _check_slot_linger(page, switch) -> None:
    """下载收尾的那一行必须真的退场（「下载中」不是一张永久清单）。

    2026-10-17 真机抓到的：任务 19:33:19 就 completed 了，19:39 的界面上「下载中」
    还挂着四条绿条。根因在 `stores/task.js` 的 `scheduleSlotCleanup` —— `task.slots`
    是 `reactive`，写进去的原对象读回来是 Vue 的 Proxy，`task.slots[slot] === entry`
    恒假，那个"删掉这一行"的定时器一个都没删成。**源码级守卫（test_stores [5]）当时
    是绿的**：它断言的是字符串形状，拦不住语义错的判据。所以这里补一条真行为的。

    桩必须**只演一遍**：ui_probe 的 RUN_EVENTS 是"读完即断"的响应，EventSource 重连
    会把 begin 再演一次（begin 清 slots，finish 再补回来），行就永远退不掉 ——
    在那个桩上验退场必然白测。所以首包给事件，之后每包给空流。
    """
    from tools.ui_probe import EVENTS_API, sse_body

    events = [
        ("task", {"phase": "begin", "task_id": "probe-linger", "name": "home",
                  "label": "采集 黑色闪光✨"}),
        ("download", {"slot": 1, "phase": "start",
                      "title": "2026-10-06_第3期.mp4", "size": 20971520}),
        ("download", {"slot": 1, "phase": "finish",
                      "title": "2026-10-06_第3期.mp4", "size": 20971520, "ok": True}),
        ("download", {"slot": 2, "phase": "start", "title": "第 8 个文件.mp4",
                      "size": 9437184}),
        ("download", {"slot": 2, "phase": "finish", "title": "第 8 个文件.mp4",
                      "size": 9437184, "ok": False, "error": "连接被重置"}),
    ]
    hits: list = []

    def once(route):
        hits.append(1)
        route.fulfill(status=200, content_type="text/event-stream; charset=utf-8",
                      body=sse_body(events) if len(hits) == 1 else "")

    switch(page, "home")
    page.route(EVENTS_API, once)
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("[data-page]", timeout=10000)
    try:
        page.wait_for_timeout(1200)
        check("桩把任务推进运行态（事件确实落地，退场不是「压根没来过」的假绿）",
              page.locator('[data-test="taskbar"]').count() == 1,
              f"桩命中 {len(hits)} 次")
        page.locator('[data-test="open-detail"]').first.click()
        page.wait_for_selector('[data-test="detail-drawer"]', timeout=8000)
        page.wait_for_timeout(420)
        early = page.locator('[data-test="detail-drawer"] .slot-row').count()
        # 收尾的行只多留 SLOT_LINGER_MS（2.5s）。等过这一档再看：
        # 还在就是没删掉（修复前的表现，六分钟都挂着）。
        page.wait_for_timeout(3200)
        late = page.locator('[data-test="detail-drawer"] .slot-row').count()
        check("下载收尾的行 2.5 秒后自己退场（不会一直挂在下载中）",
              late == 0, f"滞留窗口前后：{early} → {late} 行")
    finally:
        page.unroute(EVENTS_API)
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(360)
        except Exception:  # noqa: BLE001
            pass
        # 桩出来的运行态没人收尾，重载把 store 归零再往下验
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("[data-page]", timeout=10000)
        page.wait_for_timeout(1600)


def _check_queue_hint(page, switch) -> None:
    """事前排队预告：跑任务时两页 + 弹窗同一条，任务停下后一条都不留。

    源码守卫（test_stores [9]）能证明三处挂的是同一个组件，证明不了 teleport 到
    body 的弹窗里那条真的显示、也证明不了「同一套皮」。这里用一段 task begin 桩把
    task.running 推成 true，再逐处读文案与计算样式；**反向那半更重要** —— 桩撤掉
    重载后必须一条都不剩，否则「有提示」这种断言在提示全挂时同样成立。
    """
    from tools.ui_probe import EVENTS_API, sse_body

    events = [("task", {"phase": "begin", "task_id": "probe-queue-hint",
                        "name": "authors", "label": "采集清单里全部主播"})]
    hits: list = []

    def once(route):
        hits.append(1)
        route.fulfill(status=200, content_type="text/event-stream; charset=utf-8",
                      body=sse_body(events) if len(hits) == 1 else "")

    def skin(anchor):
        return page.evaluate(
            "sel => { const host = document.querySelector(sel);"
            "  if (!host) return null;"
            "  const text = host.querySelector('.field-hint');"
            "  if (!text) return null;"
            "  const s = getComputedStyle(text);"
            "  return { text: text.textContent.trim(), size: s.fontSize,"
            "           color: s.color, icon: !!host.querySelector('.queue-icon') }; }",
            f'[data-test="{anchor}"]')

    switch(page, "home")
    page.route(EVENTS_API, once)
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("[data-page]", timeout=10000)
    try:
        page.wait_for_timeout(1200)
        check("桩把任务推进运行态（预告不是压根没触发的假绿）",
              page.locator('[data-test="taskbar"]').count() == 1,
              f"桩命中 {len(hits)} 次")
        check("主页按按钮之前就有排队预告",
              page.locator('[data-test="home-queue-hint"]').count() == 1)
        home_skin = skin("home-queue-hint")

        switch(page, "authors")
        page.wait_for_timeout(500)
        check("主页清单也有同一条排队预告",
              page.locator('[data-test="authors-queue-hint"]').count() == 1)
        authors_skin = skin("authors-queue-hint")
        check("两页的文案/字号/颜色/图标完全一致（不是两套皮）",
              bool(home_skin) and home_skin == authors_skin,
              f"主页 {home_skin} / 清单 {authors_skin}")

        # 弹窗内容 teleport 到 body，页面那条被遮罩盖住，弹窗里得自己有一条。
        # 全局 .field-hint 在这里选不选得中，只有真渲染能验（scoped 版式会失效）。
        page.locator('[data-test="authors-add"]').first.click()
        page.wait_for_selector('[data-test="author-add-ok"]', timeout=6000)
        page.wait_for_timeout(360)
        check("加入主播弹窗里也有同一条（遮罩下的页面提示看不见）",
              page.locator('[data-test="author-add-queued"]').count() == 1)
        dialog_skin = skin("author-add-queued")
        check("弹窗那条与页面同文案同版式",
              bool(dialog_skin) and dialog_skin == home_skin, f"弹窗 {dialog_skin}")
        page.locator('[data-test="author-add-cancel"]').first.click()
        page.wait_for_timeout(360)
    finally:
        page.unroute(EVENTS_API)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("[data-page]", timeout=10000)
        page.wait_for_timeout(1600)

    switch(page, "home")
    page.wait_for_timeout(360)
    check("任务停下后主页不再挂排队预告（反向）",
          page.locator('[data-test="home-queue-hint"]').count() == 0)
    switch(page, "authors")
    page.wait_for_timeout(360)
    check("任务停下后主页清单也不再挂排队预告（反向）",
          page.locator('[data-test="authors-queue-hint"]').count() == 0)


def check_interface(desktop: "Desktop") -> None:
    section("【5】界面渲染（CDP 探针）")

    from tools.ui_probe import VIEWS, attach as probe_attach, collect_errors, switch

    playwright = browser = None
    try:
        playwright, browser, page = probe_attach(desktop.cdp_port, desktop.api_base)
        errors = collect_errors(page)
        page.wait_for_timeout(2200)   # 等首屏数据到位

        home_input = _check_shell_and_home(page, VIEWS, switch)
        row_count = _check_authors(page, switch)
        _check_records(page, switch)
        _check_media(page, switch)
        _check_settings_and_tasks(page, home_input, row_count, switch)
        _check_overlays(page, switch)
        _check_slot_linger(page, switch)
        _check_author_limit(page, switch)
        _check_queue_hint(page, switch)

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
