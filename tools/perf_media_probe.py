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

内存口径（后补的，与 CPU 同源）：PowerShell 逐 pid 采整棵 electron 进程树 +
python 内核的 WorkingSet（闲置）与 PeakWorkingSet（峰值），**不用** `performance.memory`
—— 媒体页的大头（ImageBitmap、canvas backing store、解码帧）全在 JS 堆之外，
heapMb 那条读数从没解释过用户报的占用。主判据是「离场多留」：进页前与切回主页后
各取一次树闲置，差值就是这页走了还不还的部分。

用法：
    python tools/perf_media_probe.py                # 用构建产物 ui/dist
    python tools/perf_media_probe.py --json out.json
"""

from __future__ import annotations

import argparse
import json
import re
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

# 内存取的是**进程树的 WorkingSet**（物理内存），不是渲染进程的 JS 堆。
# 口径必须如此：媒体库的大头在堆外——ImageBitmap、canvas backing store、
# 视频解码帧都住在 GPU/合成侧，`performance.memory` 一条都看不见
# （P15 之后探针的 heapMb 读数从未解释过用户报的占用）。
# PeakWorkingSet 是累计峰值：每个阶段各取一次首尾， transient 的涨落（比如
# 一次预览解码出的整帧）关掉窗口也照样记在账上——闲置看不出它，峰值看得出。
# 第二个口径 PrivateMemorySize64（提交内存）是后加的，因为 WorkingSet 会说谎：
# 进程 free 掉一块内存，页只是退回它自己的分配器池子，工作集**不会缩**——Windows
# 只在系统级内存吃紧时才裁。所以「WS 大」可能是真攥着，也可能是用完没还。
# 配合 --trim（EmptyWorkingSet 主动裁一刀）就能把这两种分开。
MEM_PS = (
  'Get-Process | Where-Object { $_.ProcessName -in "electron","python" } '
  '| ForEach-Object { '
  '"$($_.Id):$($_.WorkingSet64):$($_.PeakWorkingSet64):$($_.PrivateMemorySize64):$($_.Path)" }'
)

# Win32_Process 用来给 pid 认身份（同名的 electron 进程树里，主进程没有
# --type=，渲染/GPU/utility 各有一种）。一次 CIM 查询比每个 pid 一次快，
# 且只在阶段首尾起，不轮询——理由同 CPU_PS。
ROLE_PS = (
  'Get-CimInstance Win32_Process '
  "-Filter \"Name='electron.exe' OR Name='python.exe' OR Name='python3.exe'\" "
  '| ForEach-Object { "$($_.ProcessId):$($_.CommandLine)" }'
)


def mem_snapshot() -> dict:
    """pid → {ws, peak, priv, path}；PowerShell 起不来就回空表（读数缺，不算失败）。"""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", MEM_PS],
                             capture_output=True, text=True, timeout=20).stdout
    except Exception:  # noqa: BLE001
        return {}
    snap = {}
    for line in out.splitlines():
        parts = line.strip().split(":", 4)
        if len(parts) < 4:
            continue
        try:
            snap[int(parts[0])] = {"ws": int(parts[1]), "peak": int(parts[2]),
                                   "priv": int(parts[3]),
                                   "path": parts[4] if len(parts) > 4 else ""}
        except ValueError:
            pass
    return snap


# --trim 用的 Windows 调用。EmptyWorkingSet 把「冷但仍常驻」的页裁回 standby：
# 裁得动 = 那笔是没还的冷页（系统要就用得走），裁不动 = 页仍被进程用着。
# 这是把「WorkingSet 大」这一条读数拆成两种性质的唯一硬办法——因为进程自己 free
# 之后工作集并不会缩，前两轮的空结果（摘池 −0.1MB、挤压 −0.9MB）都堵在这里。
TRIM_PS = (
  'Add-Type -Namespace Win32 -Name PsTrim -MemberDefinition '
  '\'[System.Runtime.InteropServices.DllImport("kernel32.dll")] '
  'public static extern IntPtr OpenProcess(uint access, bool inherit, int pid); '
  '[System.Runtime.InteropServices.DllImport("psapi.dll", SetLastError=true)] '
  'public static extern bool EmptyWorkingSet(IntPtr h); '
  '[System.Runtime.InteropServices.DllImport("kernel32.dll")] '
  'public static extern bool CloseHandle(IntPtr h);\' ; '
  '$h=[Win32.PsTrim]::OpenProcess(1296,$false,{pid}) ; '
  'if ($h -eq [IntPtr]::Zero) { "OpenProcess 失败（权限/进程没了）" } else { '
  '$ok=[Win32.PsTrim]::EmptyWorkingSet($h) ; [void][Win32.PsTrim]::CloseHandle($h) ; '
  'if ($ok) { "裁了 {pid}" } else { "EmptyWorkingSet 返回 false" } }'
)


def trim_working_set(pid: int) -> str:
    """对某个 pid 裁一次工作集。返回值原样进日志，失败不炸探针（Add-Type 要 .NET
    编译器，受限环境里可能起不来——那种情况下这一格就是空的，不影响别的读数）。"""
    ps = TRIM_PS.replace("{pid}", str(int(pid)))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=90)
        return ((r.stdout or "") + (r.stderr or "")).strip()[-160:]
    except Exception as exc:  # noqa: BLE001
        return f"trim 调用失败：{exc}"


def proc_roles() -> dict:
    """pid → 角色名。认不出来回 'electron?'，宁可不认识也不给错名字。"""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ROLE_PS],
                             capture_output=True, text=True, timeout=30).stdout
    except Exception:  # noqa: BLE001
        return {}
    roles = {}
    for line in out.splitlines():
        pid, sep, cmd = line.strip().partition(":")
        if not sep:
            continue
        try:
            key = int(pid)
        except ValueError:
            continue
        roles[key] = role_of(cmd)
    return roles


def role_of(command_line: str) -> str:
    low = (command_line or "").lower()
    if "app/server.py" in low or ("python" in low and "server.py" in low):
        return "内核"
    m = re.search(r"--type=([a-z-]+)", low)
    if m:
        return {"gpu-process": "GPU", "utility": "utility",
                "renderer": "renderer"}.get(m.group(1), m.group(1))
    if "--type=" not in low and "electron ." in low:
        return "Main"
    if "electron ." in low:
        return "Main?"
    return "electron?"


def mem_delta(before: dict, after: dict, roles: dict):
    """(闲置 MB, 峰值增量 MB, 明细串)。峰值增量 = 各进程 max(0, peak_after − ws_before)。

    减 `ws_before` 而不是 `peak_before`：要答的是"这一段把谁的地板抬高了"——
    阶段开始前那份常驻不该算进这一段头上。
    """
    if not after:
        return None, None, ""
    idle = round(sum(v["ws"] for v in after.values()) / 1048576, 1)
    bump = 0
    detail = []
    for pid, v in sorted(after.items(), key=lambda kv: -kv[1]["ws"]):
        b = before.get(pid) or {"ws": 0}
        d = max(0, v["peak"] - b["ws"])
        bump += d
        detail.append(f"{roles.get(pid, 'electron?')}/{pid} "
                      f"闲置{round(v['ws'] / 1048576)}MB"
                      f"/私{round((v.get('priv') or 0) / 1048576)}MB "
                      f"峰增{round(d / 1048576)}MB")
    return idle, round(bump / 1048576, 1), "；".join(detail[:4])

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


# CDPSession 只有 on/once/send，没有 off——回调挂上去摘不下来。所以全进程只挂一次，
# 靠这个「谁在收」的开关把碎片路由给当前这一轮快照；上一轮漏投的迟到碎片因此不会串账。
_SNK = {"parts": [], "done": False, "armed": False, "session": None, "count": -1}


def _snk_chunk(payload):        # 回调只收一个参数：事件 payload 本体
    if _SNK["armed"]:
        _SNK["parts"].append(payload.get("chunk", ""))


def _snk_progress(payload):
    if _SNK["armed"] and payload.get("finished"):
        _SNK["done"] = True


def take_heap_snapshot(session, page, out_path: Path) -> dict:
    """CDP 堆快照落盘。快照是**一整个 JSON 句子**流式切成等长碎片发回来的，
    跨回调拼串即可；攒完再落盘，中途不落（碎片对齐这些事后人质低）。

    口径先说死：**这是 JS 堆的账**。它能点名 ImageBitmap / canvas / DOM 节点 /
    记录行这些「JS 侧攥着的东西」各占多少；也能用一个反证收口——若快照总量远小于
    进程多留的那 ~790MB，就说明大头不在 JS 堆（媒体缓存、分配器分区那一类）。
    """
    if _SNK["session"] is not session:
        session.send("HeapProfiler.enable")
        session.on("HeapProfiler.addHeapSnapshotChunk", _snk_chunk)
        session.on("HeapProfiler.reportHeapSnapshotProgress", _snk_progress)
        _SNK["session"] = session
    _SNK.update(parts=[], done=False, count=-1, armed=True)
    try:
        session.send("HeapProfiler.takeHeapSnapshot",
                     {"reportProgress": True, "treatGlobalObjectsAsRoots": True})
        # send 收口不等于碎片落齐：进度事件未必发 finished，用「连续两轮无新碎片」兜底
        deadline = time.monotonic() + 180
        stable = 0
        while time.monotonic() < deadline and not _SNK["done"]:
            page.wait_for_timeout(1000)
            count = len(_SNK["parts"])
            stable = stable + 1 if count == _SNK["count"] else 0
            _SNK["count"] = count
            if stable >= 2:
                break
    finally:
        _SNK["armed"] = False
    if not _SNK["parts"]:
        return {"path": str(out_path), "error": "一片碎片都没收到"}
    text = "".join(_SNK["parts"])
    out_path.write_text(text, encoding="utf-8")
    return {"path": str(out_path), "bytes": len(text.encode("utf-8"))}


MB = 1048576


def _accumulate(flat, fields, type_names, by_type, by_ref,
                n_type=None, n_ref=None) -> int:
    """按 node_fields 的步长走一遍节点表，累计 self_size（可选：同时数个数）。

    名字先按**下标**记着：这份快照里 `nodes` 段排在 `strings` 段前面，
    当场查表只会全查成空串，所以留到最后统一翻译。

    个数这一维是后加的，因为 self_size 会说另一类谎：ImageBitmap 的节点自身只有
    几十字节（位图数据在堆外），按字节排行它永远进不了榜，但它是不是真的放手了
    恰恰要看条数 —— 离场收口那条判据就得用「还剩几个」来说。
    """
    stride = len(fields)
    si = fields.index("self_size")
    ti = fields.index("type") if "type" in fields else 0
    ni = fields.index("name") if "name" in fields else 1
    count = 0
    for base in range(0, len(flat) - stride + 1, stride):
        try:
            size = int(flat[base + si])
        except (ValueError, TypeError):
            continue
        t = flat[base + ti]
        if isinstance(t, int) and 0 <= t < len(type_names):
            t = type_names[t]
        t = str(t)
        count += 1
        by_type[t] = by_type.get(t, 0) + size
        key = (t, flat[base + ni])
        by_ref[key] = by_ref.get(key, 0) + size
        if n_type is not None:
            n_type[t] = n_type.get(t, 0) + 1
        if n_ref is not None:
            n_ref[key] = n_ref.get(key, 0) + 1
    return count


def parse_heap_snapshot(path: Path, top: int = 14) -> dict:
    """读回快照，聚合 self_size：按节点类型、按「类型/名字」各排一张榜。

    CDP 这条路发回来的是**一整个 JSON 句子**：`{snapshot:{meta,node_count}, nodes:[…],
    edges:[…], strings:[…]}`（节点表是扁平数组，步长 = node_fields 的长度）。
    老/流式那种「meta 行 + 裸数组」的形态也留着兜底，按句子切开逐段喂。
    """
    by_type: dict = {}
    by_ref: dict = {}
    n_type: dict = {}
    n_ref: dict = {}
    strings: list = []
    declared = 0

    def meta_of(obj):
        fields = obj.get("node_fields") or []
        if not fields:
            fields = (obj.get("meta") or {}).get("node_fields") or []
        types = (obj.get("node_types") or (obj.get("meta") or {}).get("node_types") or [[]])[0]
        return fields, types

    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        whole = json.loads(text)
    except ValueError:
        whole = None
    if isinstance(whole, dict) and isinstance(whole.get("nodes"), list):
        fields, type_names = meta_of(whole.get("snapshot") or whole)
        strings = whole.get("strings") or []
        declared = (whole.get("snapshot") or {}).get("node_count") or 0
        if "self_size" not in fields:
            return {"error": "node_fields 里没有 self_size"}
        node_count = _accumulate(whole["nodes"], fields, type_names, by_type, by_ref, n_type, n_ref)
    else:
        fields, type_names = [], []
        node_count = 0
        dec = json.JSONDecoder()
        i, n = 0, len(text)
        while i < n:
            while i < n and text[i] in " \n\r\t,":
                i += 1
            if i >= n:
                break
            try:
                obj, i = dec.raw_decode(text, i)
            except ValueError:
                break
            if isinstance(obj, dict):
                if obj.get("snapshot") or obj.get("meta"):
                    fields, type_names = meta_of(obj.get("snapshot") or obj)
                    declared = (obj.get("snapshot") or {}).get("node_count") or declared
                if "nodes" in obj:
                    node_count += _accumulate(obj["nodes"], fields, type_names, by_type, by_ref, n_type, n_ref)
                if "strings" in obj:
                    strings = obj["strings"] or strings
            elif isinstance(obj, list) and obj and fields:
                if isinstance(obj[0], str):        # strings 段（只在裸数组形态里出现）
                    strings = obj
                else:
                    node_count += _accumulate(obj, fields, type_names, by_type, by_ref, n_type, n_ref)

    if not node_count:
        return {"error": "快照里没解析出 nodes（文件可能没收全）"}

    def label(t, r):
        if isinstance(r, int):
            r = strings[r] if 0 <= r < len(strings) else f"#{r}"
        return f"{t} / {str(r)[:64]}"

    out = {
        "nodes": node_count,
        "totalSelfMb": round(sum(by_type.values()) / MB, 1),
        "byTypeTop": [[k, round(v / MB, 1)] for k, v in
                      sorted(by_type.items(), key=lambda kv: -kv[1])[:top]],
        "byNameTop": [[label(t, r), round(v / MB, 1)]
                      for (t, r), v in sorted(by_ref.items(), key=lambda kv: -kv[1])[:top]],
        # 按个数的榜：self_size 会说堆外那一类谎（ImageBitmap / 媒体元素自身近乎 0），
        # 「还剩几个」才是离场收口的判据。name→个数（同名合并各类型），只点媒体相关这几类。
        "counts": {name: sum(v for (t, r), v in n_ref.items()
                              if (strings[r] if isinstance(r, int) and 0 <= r < len(strings) else t) == name)
                   for name in ("ImageBitmap", "HTMLCanvasElement", "HTMLVideoElement", "HTMLImageElement")},
    }
    if declared and node_count != declared:
        out["warn"] = f"节点只收到 {node_count}/{declared}，快照没收全，账偏低"
    return out

# 离场收口的判据：数一数文档里还剩几个池位元素 —— 只看，不摘。
# 为什么不能拿 READOUT 当这一条的证据：它只统计 `[data-test="media-grid"]` 里面的
# 媒体元素，而 thumbQueue 的池位挂在一个离屏宿主 div 上、住在 document.body 里，
# 卡片早就没了它还在（这也是 P15 之后「墙上活媒体 = 0」那句读数一路正常的原因）。
POOL_COUNT = """
() => {
  const hosts = [...document.querySelectorAll('div[aria-hidden="true"]')]
    .filter((d) => d.style.position === 'fixed');
  const inHost = (sel) => hosts.reduce((n, h) => n + h.querySelectorAll(sel).length, 0);
  return {
    hosts: hosts.length,
    videos: inHost('video'),
    imgs: inHost('img'),
    bodyMedia: document.body.querySelectorAll('video,img').length,
  };
}
"""

# 预览弹窗的「放得下吗」：用户报的是弹窗里有滚动条，而这条只能在**真片**上验。
# e2e 的沙箱库里那些 .mp4 是占位文件，解码必失败 → 走的是说明文字那一支，`<video>`
# 根本没挂上，量出来的 `scrolls=false` 是假绿。所以钉在本探针里（跑默认数据根，
# 装的是真下载回来的竖屏片），跟着「预览开合」那一拍一起采。
PREVIEW_FIT = """
() => {
  const well = document.querySelector('.preview-body');
  const media = well && well.querySelector('.preview-media');
  if (!well) return null;
  return {
    // 溢出 1px 就算：竖向滚动条正是「媒体比井的内容框高一点点」的可见形式
    scrolls: well.scrollHeight > well.clientHeight + 1,
    scrollH: well.scrollHeight,
    clientH: well.clientHeight,
    // 井里渲染的到底是哪一支。J 轮就是这么露馅的：scrollH 与 clientH 都是 198
    // （井的 min-height 200 减两道 1px 描边）、media 是 None —— 那一次点到的格子
    // 解码失败、走的是说明文字那一支，「无滚动条」量的根本不是画面。
    kind: media ? media.tagName.toLowerCase() : (well.querySelector('.preview-empty') ? 'empty' : 'none'),
    wellMaxH: getComputedStyle(well).maxHeight,
    mediaH: media ? Math.round(media.getBoundingClientRect().height) : null,
    mediaW: media ? Math.round(media.getBoundingClientRect().width) : null,
    // 画面自身的尺寸（videoWidth / naturalWidth）。没有它，`kind:'video'` 也可能是
    // 一块还没解出首帧的黑框（CSS 给到 300×150 的默认宽高），那条「无滚动条」不算数。
    natW: media ? (media.videoWidth || media.naturalWidth || 0) : 0,
    natH: media ? (media.videoHeight || media.naturalHeight || 0) : 0,
    dpr: window.devicePixelRatio,
  };
}
"""

# 归因用（--drop-pool）：把 thumbQueue 的元素池整宿主摘掉。
# 认法与 `host()` 的写法一一对应（fixed + aria-hidden + 里面住着 video/img）。
# 摘之前先给每台解码器断源卸载——只 remove() 宿主，解码管线未必松手。
# 这不是产品路径，是实验：摘完本轮读数作废，只对「离场多留」那一条做归因。
POOL_DROP = """
() => {
  const hosts = [...document.querySelectorAll('div[aria-hidden="true"]')].filter(
    (d) => d.style.position === 'fixed' && (d.querySelector('video') || d.querySelector('img')));
  const nVid = hosts.reduce((n, h) => n + h.querySelectorAll('video').length, 0);
  const nImg = hosts.reduce((n, h) => n + h.querySelectorAll('img').length, 0);
  for (const h of hosts) {
    for (const v of h.querySelectorAll('video')) {
      try { v.pause(); v.removeAttribute('src'); v.load(); } catch (e) { /* 摘不动就算了 */ }
    }
    for (const i of h.querySelectorAll('img')) { i.removeAttribute('src'); }
    h.remove();
  }
  return { hosts: hosts.length, videos: nVid, imgs: nImg };
}
"""

# 归因用（--squeeze）：在渲染进程里造一次内存压力。Chromium 收到压力信号会把
# 自己那批「缓存类」内存（媒体数据缓存、代码缓存、各种池）主动缩一遍。
# 于是离场多留的那笔有了分界：**压得动 = 没人用了只是没还给系统**（修法在少造峰值），
# **压不动 = 媒体栈还攥着的活缓冲**（修法在离场主动松手）。
# 逐页摸一遍是必要的：只 new 不碰的页可能停在保留的虚拟地址上，压力根本没真发生过。
SQUEEZE = """
async ({ mb, rounds }) => {
  const step = 32 * 1048576;
  const per = Math.max(1, Math.round(mb * 1048576 / step));
  let peakBytes = 0;
  for (let r = 0; r < rounds; r++) {
    const held = [];
    for (let i = 0; i < per; i++) {
      const b = new Uint8Array(step);
      for (let j = 0; j < step; j += 4096) b[j] = 1;
      held.push(b);
    }
    peakBytes = Math.max(peakBytes, held.length * step);
    held.length = 0;
    await new Promise((res) => setTimeout(res, 300));
  }
  return { rounds, mb, peakMb: Math.round(peakBytes / 1048576) };
}
"""


def metrics(session) -> dict:
    """CDP 的主线程耗时累计值（秒）。只取我们关心的四项。"""
    raw = {m["name"]: m["value"] for m in session.send("Performance.getMetrics")["metrics"]}
    keys = ("TaskDuration", "ScriptDuration", "LayoutDuration", "RecalcStyleDuration")
    return {k: round(raw.get(k, 0.0) * 1000) for k in keys}  # 换成毫秒，读数好读


def phase(session, page, tag: str, start_m: dict, cpu_before: dict, direction: int,
          mem_before: dict | None = None, roles: dict | None = None) -> dict:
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
    if mem_before is not None:
        idle, bump, detail = mem_delta(mem_before, mem_snapshot(), roles or {})
        row["memIdleMb"] = idle
        row["memBumpMb"] = bump
        row["memDetail"] = detail
    print(f"  {tag:<10} 请求 {row.get('requests', '?')}"
          f"  读盘 {round((row.get('bytes', 0) or 0) / 1024)}KB"
          f"  过线 {round((row.get('wire', 0) or 0) / 1024)}KB"
          f"  canvas {row.get('painted', '?')}/{row.get('canvases', '?')}"
          f"  活媒体 {row.get('liveMedia', '?')}"
          f"  CPU {row.get('cores', '?')}核"
          f"  Task {row.get('TaskDuration', '?')}ms"
          f"  Layout {row.get('LayoutDuration', '?')}ms"
          f"  heap {row.get('heapMb', '?')}MB"
          f"  树闲置 {row.get('memIdleMb', '?')}MB 峰增 {row.get('memBumpMb', '?')}MB")
    if row.get("memDetail"):
        print(f"  {'':<10} {row['memDetail']}")
    return row


def fit_report(fit) -> str:
    """把 `PREVIEW_FIT` 的读数拼成一行。井里不是解出来的画面就当场说「这条不作数」——
    J 轮那次「无滚动条」的假绿就是因为没把这句话打在读数上。"""
    if not fit:
        return "弹窗内容：没量到（预览没开起来，或这一页上没有井）"
    ok = fit.get("kind") in ("video", "img") and fit.get("natW")
    caveat = "" if ok else "  ← 井里不是解出来的画面，这条不作数"
    return (f"弹窗内容：{'出滚动条' if fit.get('scrolls') else '无滚动条'}"
            f"（井里是「{fit.get('kind')}」，scrollH {fit.get('scrollH')} / "
            f"clientH {fit.get('clientH')}，井上限 {fit.get('wellMaxH')}，"
            f"画面 {fit.get('natW')}×{fit.get('natH')} 摆成 "
            f"{fit.get('mediaW')}×{fit.get('mediaH')}，dpr {fit.get('dpr')}）{caveat}")


def preview_fit_pass(page, max_tiles: int = 12) -> dict:
    """在**解得出画面的真片**上逐个开预览，直到量到一次为止（--preview-fit）。

    为什么单独一段：这一条要反复开合弹窗试格子（HEVC 解不了的那批只画说明文字，
    量不到画面），夹在内存判据之间会把「离场多留」那笔读脏。放在所有判据采完之后，
    折腾的只是这一段自己。
    """
    if not switch(page, "media", settle=600):
        return {"tried": 0, "fit": None, "why": "媒体库没切进去"}
    try:
        page.wait_for_selector('[data-page="media"][data-ready="true"]', timeout=15000)
        page.wait_for_timeout(SETTLE_MS // 2)
    except Exception:  # noqa: BLE001
        return {"tried": 0, "fit": None, "why": "媒体库没就绪"}
    video_tiles = page.locator(
        '[data-page="media"] [data-tile][data-media="video"][data-file-exists="true"]')
    # 视频全都解不出来时退到别的格子：滚动条那一条是几何问题，`<img>` 与 `<video>`
    # 走的是同一个 `.preview-media` 封顶、量的是同一笔高度预算。
    # 这里不按类型枚举挑（那等于在探针里抄第二份白名单）：先点「不是视频」的格子，
    # 再看井里真挂上了哪个标签 —— 认类型的事归 utils/media.js 单源。
    other_tiles = page.locator(
        '[data-page="media"] [data-tile][data-file-exists="true"]:not([data-media="video"])')
    tried = 0
    fallback = None
    for accept, tiles in (("video", video_tiles), ("img", other_tiles)):
        for i in range(min(tiles.count(), max_tiles)):
            tried += 1
            try:
                tiles.nth(i).click(timeout=3000)
                page.wait_for_selector('[data-test="preview-modal"]', timeout=4000)
                # 给解码留时间：首帧没出来时井里只是一块没内容的黑框，量不到画面
                page.wait_for_timeout(2500)
                fit = page.evaluate(PREVIEW_FIT)
                # 关掉再试下一个（弹窗开着点不到别的格子）
                page.mouse.click(6, 6)
                page.wait_for_timeout(800)
            except Exception:  # noqa: BLE001
                continue
            if not (fit and fit.get("natW") and fit.get("kind") == accept):
                continue
            if accept == "video":
                return {"tried": tried, "fit": fit, "why": ""}
            fallback = fallback or fit
    return {"tried": tried, "fit": fallback,
            "why": "" if fallback else f"{tried} 个格子开出来全是解不出画面的那一支"}


def do_heap_pass(session, page, tag: str, out_dir: Path, extras: list) -> None:
    """GC 一次再取快照、聚合、打榜。GC 先行是为了把"等Major就还的"排除在账外。"""
    try:
        session.send("HeapProfiler.enable")
        session.send("HeapProfiler.collectGarbage")
        page.wait_for_timeout(500)
        info = take_heap_snapshot(session, page, out_dir / f"heap-{tag}.heapsnapshot")
        if info.get("error"):
            print(f"  快照[{tag}] 没取成：{info['error']}")
            return
        agg = parse_heap_snapshot(Path(info["path"]))
        agg["tag"] = tag
        agg["file"] = info["path"]
        extras.append(agg)
        if agg.get("error"):
            print(f"  快照[{tag}] 解析失败：{agg['error']}")
            return
        print(f"  快照[{tag}] 文件 {round(info['bytes'] / 1048576)}MB "
              f"节点 {agg['nodes']} self 总量 {agg['totalSelfMb']}MB")
        for k, v in agg["byTypeTop"][:8]:
            print(f"    {k:<22} {v}MB")
        for k, v in agg["byNameTop"][:8]:
            print(f"    {k:<46} {v}MB")
    except Exception as exc:  # noqa: BLE001
        print(f"  快照[{tag}] 翻车：{exc}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="", help="把这轮读数写成 JSON，供改后对比")
    ap.add_argument("--shot", default="", help="跑完拍一张媒体库，肉眼确认画面上的是封面不是类型符")
    ap.add_argument("--dev", action="store_true", help="走 vite 开发模式")
    ap.add_argument("--leave-wait", type=int, default=2,
                    help="离场段静置秒数。**口径**：判内存用的七轮全是 120（2026-10-16 实测："
                         "同一条改动、同一份 dist，2s 读到渲染提交 369.5/383.0MB，"
                         "120s 读到 277.2~287.4MB —— 松手要等，别跨口径比）")
    ap.add_argument("--drop-pool", action="store_true",
                    help="离场静置后把 thumbQueue 元素池整宿主摘掉，再采一次——"
                         "渲染闲置掉多少 = 池位解码缓冲占多少（实验口径，不是产品路径）")
    ap.add_argument("--heap-snapshot", action="store_true",
                    help="在媒体页（回滚后）与离场后各取一份 CDP 堆快照并聚合，"
                         "点名 JS 侧攥着的东西；先 GC 一次，量的是「不靠 GC 还不掉的」")
    ap.add_argument("--trim", action="store_true",
                    help="离场静置后对渲染 pid 调一次 EmptyWorkingSet 再采——"
                         "裁掉多少 = 那笔里有多少是「用完没还的冷页」，裁不动的才是真攥着的")
    ap.add_argument("--squeeze", action="store_true",
                    help="离场静置后在渲染进程里反复大块分配再松手（制造内存压力），"
                         "再采一次——渲染闲置掉多少 = 那笔占用里有多少是「没人用了但没还」的")
    ap.add_argument("--squeeze-mb", type=int, default=512,
                    help="挤压每一轮吃多大（默认 512MB × 3 轮）")
    ap.add_argument("--preview-fit", action="store_true",
                    help="判据全采完之后，单独在解得出画面的真片上开预览量「放不放得下」"
                         "（滚动条那一条只能这样验：e2e 的沙箱 .mp4 是占位文件，"
                         "解不出画面，井里走的是说明文字那一支，断言必假绿）")
    args = ap.parse_args()

    out_dir = Path(args.json).parent if args.json else Path.cwd() / "_shots"
    out_dir.mkdir(parents=True, exist_ok=True)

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
    extras: list = []
    try:
        playwright, browser, page = attach(desktop.cdp_port, desktop.api_base)
        # 进媒体库**之前**的基线：离场回落就是对着这个数比的。
        mem_home = mem_snapshot()
        roles = proc_roles()
        renderer_pid = next((p for p, r in roles.items() if r == "renderer"), None)
        # 首屏那批解码发生在"切进媒体库"到"data-ready"之间，所以 CPU 从这儿记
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
        mem_after_enter = mem_snapshot()
        idle, bump, detail = mem_delta(mem_home, mem_after_enter, roles)
        rest["memIdleMb"] = idle
        rest["memBumpMb"] = bump
        rest["memDetail"] = detail
        print(f"  {'静置':<10} canvas {rest.get('painted', '?')}/{rest.get('canvases', '?')}"
              f"  活媒体 {rest.get('liveMedia', '?')}"
              f"  首屏请求 {rest.get('requests', '?')}"
              f"  CPU {rest.get('cores', '?')}核"
              f"  占位 {rest.get('fallbacks', '?')}")
        print(f"  {'':<10} 进页对比基线：树闲置 {idle}MB 峰增 {bump}MB")
        if detail:
            print(f"  {'':<10} {detail}")

        down = phase(session, page, "下滚", base, cpu_snapshot(), 1,
                     mem_after_enter, roles)
        up = phase(session, page, "回滚", metrics(session), cpu_snapshot(), -1,
                   mem_snapshot(), roles)
        if args.shot:
            # 回滚之后拍：这一屏是"看过的东西又看一遍"，缓存生效就该看见封面而不是类型符
            snapshot(page, Path(args.shot))
            print(f"已拍 {args.shot}")
        if args.heap_snapshot:
            do_heap_pass(session, page, "在页", out_dir, extras)

        # 预览开合：一次 960px 宽的整帧解码是瞬时涨落，闲置读数抓不住它，
        # 所以单独一段、看峰值增量。点不开就跳过，不算失败。
        # 必须点**真视频的格子**：图片/图集那一支不解码，这一拍量的是空气；
        # 解码失败那一支（HEVC 或坏文件）只画说明文字，井里没有媒体 —— 「无滚动条」
        # 那条读数会因此假绿（J 轮实测：scrollH 与 clientH 都是井的 min-height 198）。
        video_tile = page.locator(
            '[data-page="media"] [data-tile][data-media="video"][data-file-exists="true"]')
        tile = video_tile.first if video_tile.count() else page.locator(
            '[data-page="media"] [data-tile]').first
        if tile.count():
            tile.click()
        opened = False
        try:
            page.wait_for_selector('[data-test="preview-modal"]', timeout=4000)
            opened = True
        except Exception:  # noqa: BLE001
            pass
        if opened:
            mem_before_preview = mem_snapshot()
            page.wait_for_timeout(3500)  # 让它 autoplay 几秒，解码管线全速跑一段
            fit = page.evaluate(PREVIEW_FIT)   # 关掉之前量：弹窗一关内容就没了
            page.mouse.click(6, 6)        # 点弹层外的角落关闭（mask 点击即关）
            page.wait_for_timeout(1500)
            idle2, bump2, detail2 = mem_delta(mem_before_preview, mem_snapshot(), roles)
            extras.append({"tag": "preview", "memIdleMb": idle2,
                           "memBumpMb": bump2, "memDetail": detail2, "fit": fit})
            print(f"  {'预览开合':<8} 树闲置 {idle2}MB 峰增 {bump2}MB")
            if detail2:
                print(f"  {'':<10} {detail2}")
            print(f"  {'':<10} {fit_report(fit)}")

        # 离场回落：切回主页静置后，整棵树比基线多留了多少。
        # 多留的就是这页「走了还不还」的部分（LRU 常驻 + 池位 + 抬高的地板）。
        # --leave-wait 拉长静置段，把「晚归还」与「永不还」分开；
        # --drop-pool 再把元素池整宿主摘掉，点名解码缓冲那一截。
        switch(page, "home", settle=600)
        page.wait_for_timeout(args.leave_wait * 1000)
        mem_leave = mem_snapshot()
        tree_home = sum(v["ws"] for v in mem_home.values())
        tree_leave = sum(v["ws"] for v in mem_leave.values())
        # 提交内存（PrivateMemorySize64）才是「走了还不还」的那笔真账：工作集里
        # 有一截是冷页，Windows 不主动往外还（--trim 实测这截能有八九百 MB），
        # 拿闲置工作集当判据会把没还的冷页读成攥着的内存。
        priv_home = sum((v["priv"] or 0) for v in mem_home.values())
        priv_leave = sum((v["priv"] or 0) for v in mem_leave.values())
        r0 = (mem_home.get(renderer_pid) or {}).get("ws", 0)
        r1 = (mem_leave.get(renderer_pid) or {}).get("ws", 0)
        leave = {"tag": "leave", "leaveWaitSec": args.leave_wait,
                 "treeIdleBeforeMb": round(tree_home / 1048576, 1),
                 "treeIdleAfterMb": round(tree_leave / 1048576, 1),
                 "treeRemainMb": round((tree_leave - tree_home) / 1048576, 1),
                 "treePrivHomeMb": round(priv_home / 1048576, 1),
                 "treePrivLeaveMb": round(priv_leave / 1048576, 1),
                 "treePrivRemainMb": round((priv_leave - priv_home) / 1048576, 1),
                 "treePeakMb": round(sum((v["peak"] or 0) for v in mem_leave.values()) / 1048576, 1),
                 "rendererRemainMb": round((r1 - r0) / 1048576, 1),
                 "rendererIdleMb": round(r1 / 1048576, 1),
                 "rendererPrivMb": round(((mem_leave.get(renderer_pid) or {}).get("priv") or 0) / 1048576, 1)}
        # 收口判据：池位是拆掉的还是还留在 body 里（READOUT 看不见它，见 POOL_COUNT 那段）
        leave["pool"] = page.evaluate(POOL_COUNT)
        print(f"  {'离场':<10} 基线树 {leave['treeIdleBeforeMb']}MB → "
              f"离场树 {leave['treeIdleAfterMb']}MB（静置 {args.leave_wait}s） "
              f"多留 {leave['treeRemainMb']}MB  其中渲染进程 {leave['rendererRemainMb']}MB"
              f"（提交 {leave['rendererPrivMb']}MB）")
        print(f"  {'':<10} 提交：树 {leave['treePrivHomeMb']}→{leave['treePrivLeaveMb']}MB"
              f"（多留 {leave['treePrivRemainMb']}MB）  峰值 {leave['treePeakMb']}MB  "
              f"池位余 {leave['pool']}")
        if args.trim:
            # 裁页紧跟离场读数做，且排在挤压之前：裁的是「此刻还常驻但已经冷」的页，
            # 中间任何一次自造压力都会把冷页重新摸热，那条读数就废了。
            res = trim_working_set(renderer_pid)
            page.wait_for_timeout(3000)
            mem_trim = mem_snapshot()
            rt = mem_trim.get(renderer_pid) or {}
            trim = {"tag": "trim", "rendererPid": renderer_pid, "ps": res,
                    "rendererIdleBeforeMb": round(r1 / 1048576, 1),
                    "rendererIdleAfterMb": round((rt.get("ws") or 0) / 1048576, 1),
                    "coldReleaseMb": round((r1 - (rt.get("ws") or 0)) / 1048576, 1),
                    "privBeforeMb": leave["rendererPrivMb"],
                    "privAfterMb": round((rt.get("priv") or 0) / 1048576, 1),
                    "treeIdleAfterMb": round(sum(v["ws"] for v in mem_trim.values()) / 1048576, 1)}
            print(f"  {'裁页':<10} {res} → 渲染闲置 {trim['rendererIdleAfterMb']}MB "
                  f"(裁掉 {trim['coldReleaseMb']}MB 冷页；裁后仍提交 "
                  f"{trim['privAfterMb']}MB＝真攥着的那截)")
            extras.append(trim)
        if args.drop_pool:
            dropped = page.evaluate(POOL_DROP)
            page.wait_for_timeout(4000)
            mem_drop = mem_snapshot()
            r2 = (mem_drop.get(renderer_pid) or {}).get("ws", 0)
            leave["dropped"] = dropped
            leave["treeAfterDropMb"] = round(sum(v["ws"] for v in mem_drop.values()) / 1048576, 1)
            leave["rendererAfterDropMb"] = round(r2 / 1048576, 1)
            leave["rendererDropReleaseMb"] = round((r1 - r2) / 1048576, 1)
            print(f"  {'摘池':<10} 摘掉 {dropped} → 渲染闲置 {leave['rendererAfterDropMb']}MB "
                  f"(比静置后还 {(r1 - r2) / 1048576:+.1f}MB；归零=占用全在池位，"
                  f"≈0=占用与池位无关)")
        extras.append(leave)
        if args.squeeze:
            # 压力测试紧接着离场读数做：压完 GC 一次、静置 8s 再采，
            # 把「V8 松手要等的」和「Chromium 被压力逼着还的」都算进这次复采里。
            sq = page.evaluate(SQUEEZE, {"mb": args.squeeze_mb, "rounds": 3})
            try:
                session.send("HeapProfiler.collectGarbage")
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(8000)
            mem_sq = mem_snapshot()
            r2 = (mem_sq.get(renderer_pid) or {}).get("ws", 0)
            squeeze = {"tag": "squeeze", **sq,
                       "treeIdleMb": round(sum(v["ws"] for v in mem_sq.values()) / 1048576, 1),
                       "rendererIdleMb": round(r2 / 1048576, 1),
                       "rendererReleaseMb": round((r1 - r2) / 1048576, 1),
                       "rendererRemainMb": leave["rendererRemainMb"]}
            print(f"  {'挤压':<10} 每轮 {sq['mb']}MB×{sq['rounds']} 松手后 → "
                  f"渲染闲置 {squeeze['rendererIdleMb']}MB "
                  f"(比离场 {-(squeeze['rendererReleaseMb']):+.1f}MB；"
                  f"大幅回落=那笔是可回收缓存，≈0=媒体栈还攥着活缓冲。"
                  f"注意涨不能当结论，挤压自己也会抬高地板)")
            extras.append(squeeze)
        if args.heap_snapshot:
            # 离场后再一份：与「在页」那份的差就是卸载松手的，剩下的是这页真攥着的
            do_heap_pass(session, page, "离场", out_dir, extras)
        if args.preview_fit:
            # 排在所有内存判据之后：这一段要反复开合弹窗试格子，找解得出画面的那一条，
            # 夹在中间会把「离场多留」那笔读脏。
            pf = preview_fit_pass(page)
            extras.append({"tag": "preview_fit", **pf})
            print(f"  {'弹窗实测':<8} 试到第 {pf['tried']} 个格子"
                  f"{'' if pf.get('fit') else '（' + pf['why'] + '）'}")
            print(f"  {'':<10} {fit_report(pf.get('fit'))}")

        rows = [{"tag": "rest", **rest}, down, up] + extras
    finally:
        if playwright:
            playwright.stop()
        desktop.stop()

    print("\n判据（改后要跟这一行逐字比）：")
    print(f"  下滚：挂载 +{down.get('added')}→请求 {down.get('requests')}  "
          f"Task {down.get('TaskDuration')}ms")
    print(f"  回滚：挂载 +{up.get('added')}→请求 {up.get('requests')}  "
          f"Task {up.get('TaskDuration')}ms   ← 缓存的收益全在这一行")
    leave_row = next((r for r in rows if r.get("tag") == "leave"), {})
    print(f"  离场多留：树 {leave_row.get('treeRemainMb', '?')}MB"
          f"（渲染 {leave_row.get('rendererRemainMb', '?')}MB）  "
          f"← 工作集口径：含「用完了没还给系统」的冷页，别拿它当优化目标")
    print(f"  离场提交：树多留 {leave_row.get('treePrivRemainMb', '?')}MB"
          f"（{leave_row.get('treePrivHomeMb', '?')}→"
          f"{leave_row.get('treePrivLeaveMb', '?')}MB，渲染 "
          f"{leave_row.get('rendererPrivMb', '?')}MB）  峰值 "
          f"{leave_row.get('treePeakMb', '?')}MB  "
          f"← 内存的主判据：只有提交不会被裁页/挤压的假象抬起来")
    pool_row = (leave_row.get("pool") or {})
    print(f"  离场池位：<video> {pool_row.get('videos', '?')} / <img> "
          f"{pool_row.get('imgs', '?')}（宿主 {pool_row.get('hosts', '?')} 个，"
          f"body 内媒体共 {pool_row.get('bodyMedia', '?')}）  "
          f"← 收口判据：disposePools 之后这两个数应当是 0")
    trim_row = next((r for r in rows if r.get("tag") == "trim"), None)
    if trim_row:
        print(f"  裁页冷页：{trim_row.get('coldReleaseMb', '?')}MB "
              f"（渲染闲置 {trim_row.get('rendererIdleBeforeMb')}→"
              f"{trim_row.get('rendererIdleAfterMb')}MB，裁后仍提交 "
              f"{trim_row.get('privAfterMb')}MB）  "
              f"← 归因的分界：裁掉的是没还的冷页，剩下那截才是真攥着的")
    sq_row = next((r for r in rows if r.get("tag") == "squeeze"), None)
    if sq_row:
        print(f"  挤压回落：{sq_row.get('rendererReleaseMb', '?')}MB"
              f"（离场闲置 {leave_row.get('rendererIdleMb', '?')}MB → 挤压后 "
              f"{sq_row.get('rendererIdleMb', '?')}MB）  "
              f"← 归因的分界：回落大 = 可回收缓存没主动还，≈0 = 活缓冲仍被攥着")
    if args.json:
        Path(args.json).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写 {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
