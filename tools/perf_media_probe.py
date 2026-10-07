# -*- coding: utf-8 -*-
"""媒体库滚动性能探针 —— 改前 / 改后各跑一次，拿同一组数对比。

为什么要这么一张表：媒体库的成本不在 DOM（P12 的虚拟窗口已经把墙上锁成一屏），
而在**每一格是一个活的 `<video>`**：进窗口就建元素 → 发一次 /api/media 的 Range
请求 → 起一个解码器 → 留一个合成层；出窗口连元素一起扔掉，下次进来整套再来一遍。
所以判据不能只看"卡不卡"，要量三件可数的事：

  1. **媒体元素挂载数**（mounts）—— 滚动产生了多少次"造/毁一个媒体元素"；
  2. **/api/media 请求数与字节**（requests / bytes）—— 同一批文件被重复读了几遍；
  3. **渲染进程的主线程耗时**（TaskDuration / ScriptDuration / LayoutDuration）——
     CPU 的直接计量，比 `top` 那种瞬时采样稳定得多（走 CDP `Performance.getMetrics`）。

其中"回滚那一段"是主判据：往下看是新增内容，怎么都免不了要解码；**往回看**才是
缓存该起作用的地方 —— 改后那一段的请求数与挂载数应该塌到接近 0。

用法：
    python tools/perf_media_probe.py                # 用构建产物 ui/dist
    python tools/perf_media_probe.py --json out.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.suites.ui_e2e import Desktop  # noqa: E402
from tools.ui_probe import attach, snapshot, switch  # noqa: E402

# CPU 取整棵 electron 进程树的累计秒数（主 / GPU / 渲染 / utility 全是同名进程），
# 阶段首尾各取一次，差值除以墙上时间 = 这段时间平均吃了几个核。
#
# 为什么不能只看 CDP 的 TaskDuration：`<video>` 的解码发生在媒体线程与别的进程里，
# 渲染主线程反倒几乎不记账（实测改前改后 ScriptDuration 都稳定在 ~40ms）。
# 用户报的是"CPU 占用过高"，那就得量 CPU 本身。
# 只在阶段首尾各起一次 PowerShell，不做轮询 —— 每 0.5 秒起一个 powershell
# 自己就会把被测机器的 CPU 打上去。
CPU_PS = (
  'Get-Process electron -ErrorAction SilentlyContinue '
  '| ForEach-Object { "$($_.Id):$($_.CPU)" }'
)


def cpu_snapshot() -> dict:
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", CPU_PS],
                             capture_output=True, text=True, timeout=20).stdout
    except Exception:  # noqa: BLE001
        return {}
    snap = {}
    for line in out.splitlines():
        pid, sep, seconds = line.strip().partition(":")
        if not sep:
            continue
        try:
            snap[int(pid)] = float(seconds)
        except ValueError:
            pass
    return snap


def cpu_cores(before: dict, after: dict, wall: float):
    """这段时间平均用了几个核（1.0 = 一整核）。"""
    if wall <= 0 or not after:
        return None
    used = sum(max(0.0, value - before.get(pid, 0.0)) for pid, value in after.items())
    return round(used / wall, 2)

# 探针口径：向下滚几行、回滚几行、每步停多久。写成常数是因为改前/改后必须用
# **同一组数**比，调它其中一次就等于废掉另一一次的读数。
SCROLL_ROWS = 20
STEP_MS = 120
SETTLE_MS = 1500

# 装上计数器：MutationObserver 数媒体元素的增删，Resource Timing 数请求。
# Resource Timing 默认只留 250 条，滚动一轮远超这个数，先把缓冲开大。
INSTALL = """
() => {
  const card = document.querySelector('[data-test="media-grid"]');
  if (!card) return { error: '媒体库网格不在场' };
  performance.setResourceTimingBufferSize(20000);
  const state = {
    added: 0, removed: 0,
    // 已计入的请求数：用下标切增量，避免每段都从头再数一遍
    seenMedia: 0,
  };
  window.__perf = state;
  const mediaOf = (node) => (
    node.nodeType === 1 ? (node.matches('video,img') ? [node] : [...node.querySelectorAll('video,img')]) : []
  );
  state.watch = new MutationObserver((muts) => {
    for (const m of muts) {
      for (const n of m.addedNodes) mediaOf(n).forEach(() => { state.added += 1; });
      for (const n of m.removedNodes) mediaOf(n).forEach(() => { state.removed += 1; });
    }
  });
  state.watch.observe(card, { childList: true, subtree: true });
  return { ok: true, live: countLive(card) };

  function countLive(el) {
    return el.querySelectorAll('video,img').length;
  }
}
"""

# 读一个阶段的增量：挂载/卸载、请求数与字节、以及此刻活着的媒体元素数。
# `liveMedia` 是这一轮的主判据：P15 之后墙上不该再有任何 `<video>`/`<img>`，
# 解码用的那些元素住在 `thumbQueue` 的元素池里、不在 DOM 上 —— 所以它应当是 0。
READOUT = """
(tag) => {
  const card = document.querySelector('[data-test="media-grid"]');
  const state = window.__perf;
  if (!card || !state) return { error: '计数器没装上' };
  const entries = performance.getEntriesByType('resource')
    .filter((e) => e.name.indexOf('/api/media') >= 0);
  const fresh = entries.slice(state.seenMedia);
  state.seenMedia = entries.length;
  const canvases = card.querySelectorAll('canvas.tile-media');
  return {
    tag,
    added: state.added,
    removed: state.removed,
    requests: fresh.length,
    bytes: fresh.reduce((n, e) => n + (e.encodedBodySize || 0), 0),
    // transferSize 才是**真的过了线**：命中缓存是 0，304 复核只有一两百字节的头。
    // encodedBodySize 在 304 之后仍然报整份大小，拿它当"读盘量"会把缓存看成没生效。
    wire: fresh.reduce((n, e) => n + (e.transferSize || 0), 0),
    // 传输字节为 0 通常意味着这条是被本地缓存直接供上的（改了缓存头之后才会出现）
    fromCache: fresh.filter((e) => e.encodedBodySize === 0 && e.transferSize === 0).length,
    liveMedia: card.querySelectorAll('video,img').length,
    canvases: canvases.length,
    painted: card.querySelectorAll('canvas.tile-media[data-painted="1"]').length,
    live: card.querySelectorAll('video,img').length,
    tiles: card.querySelectorAll('[data-tile]').length,
    fallbacks: card.querySelectorAll('.tile-fallback').length,
    heapMb: Math.round((performance.memory || {}).usedJSHeapSize / 1048576 || 0),
  };
}
"""

# 几何与滚动：一次调用滚一行，由 Python 这边控制节奏。
STEP = """
(direction) => {
  const card = document.querySelector('[data-test="media-grid"]');
  const wall = card && card.querySelector('[data-test="tile-wall"]');
  const first = wall && wall.querySelector('[data-tile]');
  if (!card || !first) return null;
  const gap = parseFloat(getComputedStyle(wall).rowGap) || 0;
  const stride = first.getBoundingClientRect().height + gap;
  card.scrollTop += direction * stride;
  return { stride: Math.round(stride), top: Math.round(card.scrollTop) };
}
"""


def metrics(session) -> dict:
    """CDP 的主线程耗时累计值（秒）。只取我们关心的四项。"""
    raw = {m["name"]: m["value"] for m in session.send("Performance.getMetrics")["metrics"]}
    keys = ("TaskDuration", "ScriptDuration", "LayoutDuration", "RecalcStyleDuration")
    return {k: round(raw.get(k, 0.0) * 1000) for k in keys}  # 换成毫秒，读数好读


def phase(session, page, tag: str, start_m: dict, cpu_before: dict, direction: int) -> dict:
    """滚 SCROLL_ROWS 行 → 静置 → 收这一阶段的增量。"""
    geo = None
    t0 = time.monotonic()
    for _ in range(SCROLL_ROWS):
        geo = page.evaluate(STEP, direction)
        page.wait_for_timeout(STEP_MS)
    page.wait_for_timeout(SETTLE_MS)
    wall = time.monotonic() - t0
    read = page.evaluate(READOUT, tag)
    end_m = metrics(session)
    row = dict(read or {})
    row.update({k: end_m[k] - start_m[k] for k in start_m if k in end_m})
    row["wall"] = round(wall, 2)
    row["cores"] = cpu_cores(cpu_before, cpu_snapshot(), wall)
    row["geo"] = geo
    print(f"  {tag:<10} 请求 {row.get('requests', '?')}"
          f"  读盘 {round((row.get('bytes', 0) or 0) / 1024)}KB"
          f"  过线 {round((row.get('wire', 0) or 0) / 1024)}KB"
          f"  canvas {row.get('painted', '?')}/{row.get('canvases', '?')}"
          f"  活媒体 {row.get('liveMedia', '?')}"
          f"  CPU {row.get('cores', '?')}核"
          f"  Task {row.get('TaskDuration', '?')}ms"
          f"  Layout {row.get('LayoutDuration', '?')}ms"
          f"  heap {row.get('heapMb', '?')}MB")
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="", help="把这轮读数写成 JSON，供改后对比")
    ap.add_argument("--shot", default="", help="跑完拍一张媒体库，肉眼确认画面上的是封面不是类型符")
    ap.add_argument("--dev", action="store_true", help="走 vite 开发模式")
    args = ap.parse_args()

    desktop = Desktop(dev=args.dev)
    desktop.start()
    if not desktop.wait_ready():
        print("外壳没起来（检查 ui/dist 是否已构建）")
        for line in desktop.lines[-15:]:
            print("   ", line)
        desktop.stop()
        return 1
    print(f"READY {desktop.api_base}  CDP {desktop.cdp_port}")

    playwright = browser = page = session = None
    rows: list = []
    try:
        playwright, browser, page = attach(desktop.cdp_port, desktop.api_base)
        # 首屏那批解码发生在"切进媒体库"到"data-ready"之间，所以 CPU 从这儿开始记
        cpu_enter = cpu_snapshot()
        t_enter = time.monotonic()
        if not switch(page, "media", settle=600):
            print("切到媒体库失败")
            return 1
        page.wait_for_selector('[data-page="media"][data-ready="true"]', timeout=20000)
        page.wait_for_timeout(SETTLE_MS)

        session = page.context.new_cdp_session(page)
        session.send("Performance.enable")
        installed = page.evaluate(INSTALL)
        if installed.get("error"):
            print(installed["error"])
            return 1

        # 静置段的读数：进页面后一次解码就已经发生，先把它单独记下来
        rest = page.evaluate(READOUT, "静置")
        base = metrics(session)
        rest_wall = time.monotonic() - t_enter
        rest["wall"] = round(rest_wall, 2)
        rest["cores"] = cpu_cores(cpu_enter, cpu_snapshot(), rest_wall)
        print(f"  {'静置':<10} canvas {rest.get('painted', '?')}/{rest.get('canvases', '?')}"
              f"  活媒体 {rest.get('liveMedia', '?')}"
              f"  首屏请求 {rest.get('requests', '?')}"
              f"  CPU {rest.get('cores', '?')}核"
              f"  占位 {rest.get('fallbacks', '?')}")

        down = phase(session, page, "下滚", base, cpu_snapshot(), 1)
        up = phase(session, page, "回滚", metrics(session), cpu_snapshot(), -1)
        rows = [{"tag": "rest", **rest}, down, up]
        if args.shot:
            # 回滚之后拍：这一屏是"看过的东西又看一遍"，缓存生效就该看见封面而不是类型符
            snapshot(page, Path(args.shot))
            print(f"已拍 {args.shot}")
    finally:
        if playwright:
            playwright.stop()
        desktop.stop()

    print("\n判据（改后要跟这一行逐字比）：")
    print(f"  下滚：挂载 +{down.get('added')}→请求 {down.get('requests')}  "
          f"Task {down.get('TaskDuration')}ms")
    print(f"  回滚：挂载 +{up.get('added')}→请求 {up.get('requests')}  "
          f"Task {up.get('TaskDuration')}ms   ← 缓存的收益全在这一行")
    if args.json:
        Path(args.json).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写 {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
