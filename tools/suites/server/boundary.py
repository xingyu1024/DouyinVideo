# -*- coding: utf-8 -*-
"""HTTP 边界的「量」与「时间」（P2）：请求体体积、一次取多少条、连接挂多久、
同时在途几个，外加事件流断开与内嵌浏览器的导航目的地。

这些口子过去的共同点是**由对端决定**：Content-Length 写多大就读多大、limit 传
多少就进 SQL 多少、连接默认永不超时、来一条连接就起一条线程。界面自己不会传
这么多，但内核只听 127.0.0.1，同机任意进程都能连 —— 于是一条脏请求就能把内核
拖成几百条线程，或者让它吞下几百兆内存。
"""

from __future__ import annotations

import contextlib
import io
import socket
import struct
import time
import types
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Tuple

from app.api import server as server_module
from app.api import handler as api_handler_module
from app.api.app import VIEW_PAGE_PATH
from app.api.handler import (
    MAX_BODY_BYTES,
    MAX_PAGE_SIZE,
    MAX_ROWS,
    SOCKET_TIMEOUT,
    ApiHandler,
    _BodyTooLarge,
    _open_url_ok,
)
from tools.suites.server.harness import Client
from tools.testkit import check, section


class _Stub(ApiHandler):
    """不建 socket 的 handler，只摆上被测方法要看的那几个字段。

    `BaseHTTPRequestHandler.__init__` 一进来就 `handle()` 开始读连接，所以绕开它
    （同 basic.py 的 `_StubHandler`）。`app` 是只读 property，得从 `server.app` 喂。
    """

    def __init__(self, app=None, headers=None, path="/api/health",
                 wfile=None, rfile=None, request=None) -> None:
        self.server = types.SimpleNamespace(app=app)
        self.headers = headers or {}
        self.path = path
        self.wfile = wfile
        self.rfile = rfile
        self.request = request
        self.client_address = ("127.0.0.1", 54321)
        self.requestline = f"GET {path} HTTP/1.1"
        self.request_version = "HTTP/1.1"
        self.close_connection = True
        self._headers_buffer: List[bytes] = []


class _CountingRfile:
    """读一次记一次：请求体上限要钉的性质是"声明不对就一个字节都不读"。"""

    def __init__(self) -> None:
        self.reads = 0

    def read(self, size: int = -1) -> bytes:
        self.reads += 1
        return b"{}"


class _FlakyWfile:
    """前 `fail_after` 次写照常，之后统一抛 `error`。

    第 1 次写是 `end_headers()` 吐响应头，所以 `fail_after=2` 表示"第一条事件
    发出去之后才断" —— 异常要正好落在 `_stream_events` 的循环里。还没推就断
    测的是 `_send` 那一路，跟这里要分辨的两种形状无关。
    """

    def __init__(self, error: BaseException, fail_after: int = 2) -> None:
        self.error = error
        self.fail_after = fail_after
        self.writes = 0

    def write(self, data: bytes) -> int:
        self.writes += 1
        if self.writes > self.fail_after:
            raise self.error
        return len(data)

    def flush(self) -> None:
        pass


def _raw_roundtrip(app, *chunks: bytes) -> bytes:
    """在**同一条**连接上原样发出若干段，把响应连读到对端关闭。

    有些性质只有真连接才看得到：413 之后这条连接到底关没关、脏 header 会不会
    把服务留在半句话上。绕过 Client 是因为 urllib 会自己算 Content-Length。
    对面提前关掉时 sendall 会炸，那正是要看的一种形状，所以逐段吞掉。
    """
    host, port = app.base.split("://", 1)[1].split(":")
    sock = socket.create_connection((host, int(port)), timeout=8)
    sock.settimeout(8)
    received = bytearray()
    try:
        for chunk in chunks:
            if not chunk:
                continue
            try:
                sock.sendall(chunk)
            except OSError:
                pass
        while True:
            try:
                piece = sock.recv(4096)
            except OSError:
                break
            if not piece:
                break
            received.extend(piece)
    finally:
        sock.close()
    return bytes(received)


def _settle_slots(server, cap: int, times: int = 120) -> int:
    """抢空名额之前先等一步：等在途连接的收尾线程把名额还回来再抢。

    服务端线程是在客户端读完响应**之后**才走 `finish_request` 还名额的
    （`app/api/server.py` 的 `finish_request` finally），两边相差几毫秒。
    不等这一下就抢空，紧挨着的下一个场景只会抓到 63/64，探测路上名额又被
    回收回去，12 发请求就都收到 200 而不是 503 —— 别把"还没还"读成"漏了"。

    返回时名额处于**已抢占**状态（抢到几格由调用方还几格），与原先闭包
    `settle()` 的契约一致。

    预算从 4 秒（40×0.1s）放大到 12 秒：electron 套件跑完留下的 CPU 负载
    会让收尾线程慢过 4 秒，2026-10-17 连跑全量 5 轮复现 2 轮 63/64
    （git stash 原样树同样红，与业务改动无关）。 settle 是"等一个已知
    几毫秒的动作"，不是探测逻辑——放大预算不漂白任何判据：抢满 64 格
    的断言一个字没动，慢的环境只是多等，不会少等。
    """
    for _ in range(times):
        taken = 0
        while server._slots.acquire(blocking=False):
            taken += 1
        if taken >= cap:
            return taken
        for _ in range(taken):
            server._slots.release()
        time.sleep(0.1)
    taken = 0
    while server._slots.acquire(blocking=False):
        taken += 1
    return taken


def scenario_slot_ceiling(client: Client, app, server) -> None:
    """同时在途的请求上限：抢不到名额就地 503，而且名额一格都不许漏。

    这条排在【1】之后、任何场景打开事件流之前：`/api/events` 那条连接在客户端
    走后要等下一次写出（最迟一个心跳）才发现对面已经不读，这期间一格名额一直被
    占着，"抢得到 MAX_INFLIGHT 格"就无从谈起。
    """
    section("【并发上限】名额抢光回 503")
    cap = server_module.MAX_INFLIGHT

    def back(count: int) -> None:
        for _ in range(count):
            server._slots.release()

    held = _settle_slots(server, cap)
    check("名额总数就是 MAX_INFLIGHT", held == cap, f"抢到 {held}/{cap}")
    try:
        status, data = client.request("GET", "/api/health")
        check("抢不到名额时快速失败 503（刻意不排队：界面等的就是这一轮）",
              status == 503, f"{status} {data}")
    finally:
        back(held)

    for _ in range(40):
        client.request("GET", "/api/health")
    settled = _settle_slots(server, cap)
    # 漏一格就永久少一格。`finish_request` 的 finally 没接住的话，漏够 64 次
    # 等于这个服务自己把自己关死，现象是"界面时好时坏的 503"。
    check("跑完一轮流量之后名额一格都没漏", settled == cap, f"{settled}/{cap}")
    back(settled)
    status, _ = client.request("GET", "/api/health")
    check("还回名额之后照常服务", status == 200, str(status))


def scenario_reject_delivery(server) -> None:
    """名额用尽时那记 503 要**每一次都真送到对面**，不是碰运气。

    Windows 上带着未读字节 close() 发出去的是 RST，而 RST 会把对面还没取走的响应
    一起丢掉。这条以前是整个套件里唯一"红得没有理由"的地方：裸 socket 十次能撞上
    三四次 `ConnectionAbortedError [WinError 10053]`，而 `scenario_slot_ceiling`
    只有一个不带 except 的 request —— 撞上就是整套没有结果行，`run_tests.py` 只能
    记「未识别到结果行（按失败处理）」，仓库明明是绿的。
    所以判据从"有一次算一次"换成"一次都不许有"：503 送达本身是界面的依赖（轮询要
    知道现在挤，而不是连接断了）。

    排在 `scenario_slot_ceiling` 之后：那一条会把名额还回去，这里要自己再占一次。
    但"还回去"不等于服务端收尾线程也已经让出名额 —— 客户端读完响应到
    `finish_request` 还名额差几毫秒，所以占满之前要先 `_settle_slots` 等这一步，
    否则抓到 63/64，探测进行中名额被回收，12 发请求全部收到 200（2026-10-17
    连跑复现：63/64 + 0/12，`git stash` 掉全部改动后在原样代码上同样红）。
    """
    section("【并发上限】503 送达是确定的")
    cap = server_module.MAX_INFLIGHT
    port = server.server_address[1]
    probe_request = (b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                     b"Accept-Encoding: identity\r\nConnection: close\r\n\r\n")
    rounds = 12
    delivered = 0
    aborted: List[str] = []

    held = _settle_slots(server, cap)
    try:
        check("先把名额整格占满，才谈得上量拒答的送达", held == cap, f"{held}/{cap}")
        for _ in range(rounds):
            # 裸 socket：urllib 会跟着系统代理走，而这条要量的是内核自己那个套接字
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
                    conn.sendall(probe_request)
                    head = b""
                    while b"\r\n\r\n" not in head:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        head += chunk
                    if head.startswith(b"HTTP/1.1 503"):
                        delivered += 1
            except OSError as exc:
                aborted.append(
                    f"{type(exc).__name__}/{getattr(exc, 'winerror', None) or exc.errno}")
        check(f"占满名额之后 {rounds} 次请求全部真收到 503",
              delivered == rounds, f"{delivered}/{rounds}")
        check("一次都没被 RST 吞成断连", not aborted, "、".join(aborted[:3]) or "无")
    finally:
        for _ in range(held):
            server._slots.release()


def scenario_request_limits(client: Client, app) -> None:
    """请求体体积、一次取多少条、连接挂多久 —— 三处由对端决定的量各钉一颗。"""
    section("【请求边界】体积、条数与超时")

    # ① 体积：要紧的性质是"按声明的体积就地拒绝，一个字节都不读"。读进来才拒
    #    等于让对方用 Content-Length 支配内核内存。
    rfile = _CountingRfile()
    try:
        _Stub(app=app, headers={"Content-Length": str(MAX_BODY_BYTES + 1)},
              rfile=rfile)._body()
        raised = None
    except _BodyTooLarge as exc:
        raised = exc
    check("声明超过上限的请求体就地拒绝", isinstance(raised, _BodyTooLarge), str(raised))
    check("拒绝时一个字节都不读", rfile.reads == 0, f"读了 {rfile.reads} 次")

    # ② 脏的 Content-Length 不能再往外抛：do_POST 原来是在 _body() 之后才进 try 的，
    #    一个 `Content-Length: abc` 就能让 int() 在 try 外面炸掉。
    parsed = [
        _Stub(app=app, headers=({} if raw is None else {"Content-Length": raw}))
        ._content_length()
        for raw in ("abc", "-5", "", None, "12", "3.5")
    ]
    check("脏的 Content-Length 一律按 0 处理（负数、空值、浮点都算脏）",
          parsed == [0, 0, 0, 0, 12, 0], str(parsed))

    auth = f"X-Auth-Token: {app.token}\r\n".encode()
    # 只发请求头、一个 body 字节都不发：这既是"声明 1GB"的真实形状，也避开了
    # 对面提前关连接时还在往上灌的竞态。
    reply = _raw_roundtrip(
        app,
        b"POST /api/settings HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth
        + f"Content-Length: {MAX_BODY_BYTES + 1}\r\n\r\n".encode(),
        # 紧跟着的第二条请求：413 之后若还按 keep-alive 继续解析，就会被留在
        # 半截请求体上，现象是莫名其妙的 4xx/5xx。
        b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth + b"\r\n",
    )
    head = reply.split(b"\r\n\r\n", 1)[0]
    check("真连接上超大请求体回 413", head.startswith(b"HTTP/1.1 413"), repr(reply[:120]))
    check("413 之后这条连接就此结束（不带着半截请求体继续解析）",
          reply.count(b"HTTP/1.1 ") == 1, repr(reply[:200]))

    reply = _raw_roundtrip(
        app,
        b"POST /api/settings HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth
        + b"Content-Length: abc\r\n\r\n{}",
    )
    check("脏 Content-Length 不把请求打成 500",
          bool(reply) and b"500" not in reply.split(b"\r\n", 1)[0], repr(reply[:120]))

    # ③ 条数：上限在 handler 读参数时就钳住，所以钉的是"递进查询层的值已经钳过"。
    #    用替身接参数而不翻响应：limit 不回显，而响应里那几行也说明不了它去哪了。
    methods = {"records": "records_payload", "runs": "runs_payload",
               "authors": "authors_payload"}
    seen: Dict[str, List[Dict[str, Any]]] = {label: [] for label in methods}
    real = {attr: getattr(app, attr) for attr in methods.values()}

    def spy(label: str):
        def call(*args, **kwargs) -> Dict[str, Any]:
            merged: Dict[str, Any] = dict(zip(("limit", "run_id"), args))
            merged.update(kwargs)
            seen[label].append(merged)
            return {"rows": [], "count": 0}
        return call

    try:
        for label, attr in methods.items():
            setattr(app, attr, spy(label))
        client.request("GET", f"/api/records?limit={MAX_ROWS * 99}"
                             f"&page_size={MAX_ROWS * 99}&page=1")
        client.request("GET", f"/api/runs?limit={MAX_ROWS * 99}&page_size={MAX_ROWS * 99}")
        client.request("GET", f"/api/authors?page_size={MAX_ROWS * 99}")
        client.request("GET", "/api/records?limit=abc&page_size=abc")
        client.request("GET", "/api/records?limit=50&page_size=0&page=1")
    finally:
        for attr, fn in real.items():
            setattr(app, attr, fn)

    clamped = seen["records"][0] if seen["records"] else {}
    check("records 的 limit 钳到 MAX_ROWS", clamped.get("limit") == MAX_ROWS, str(clamped))
    check("records 的 page_size 钳到 MAX_PAGE_SIZE",
          clamped.get("page_size") == MAX_PAGE_SIZE, str(clamped))
    runs = seen["runs"][0] if seen["runs"] else {}
    check("runs 的 limit 钳到 MAX_ROWS", runs.get("limit") == MAX_ROWS, str(runs))
    check("runs 的 page_size 钳到 MAX_PAGE_SIZE", runs.get("page_size") == MAX_PAGE_SIZE,
          str(runs))
    authors = seen["authors"][0] if seen["authors"] else {}
    check("authors 的 page_size 钳到 MAX_PAGE_SIZE",
          authors.get("page_size") == MAX_PAGE_SIZE, str(authors))

    dirty = seen["records"][1] if len(seen["records"]) > 1 else {}
    # 脏值回默认值，而不是把默认值也钳一遍；page_size=0 必须原样是 0 ——
    # 那是「不分页、取最近 limit 条」的口径，钳成 1 等于偷偷换了一种查法。
    check("脏的 limit/page_size 回默认值（200 与 0）",
          dirty.get("limit") == 200 and dirty.get("page_size") == 0, str(dirty))
    zero = seen["records"][2] if len(seen["records"]) > 2 else {}
    check("page_size=0 仍原样递下去", zero.get("page_size") == 0
          and zero.get("limit") == 50, str(zero))

    # ④ 超时：StreamRequestHandler 的默认值是 None（永不超时），这里必须是个数。
    left, right = socket.socketpair()
    try:
        stub = _Stub(app=app, request=left)
        stub.setup()
        check("每条连接都设上了 socket 超时（挂着不读的自己到期）",
              stub.connection.gettimeout() == SOCKET_TIMEOUT,
              str(stub.connection.gettimeout()))
        # 事件流空闲时每 SSE_PING_INTERVAL 写一次 ping，所以先撞上的总是"写出"，
        # 落进 _stream_events 那句「事件流写出超时」；ping 比超时还稀的话，
        # 空闲连接会先在 readline 上超时，被记成一句莫名的 "Request timed out"。
        check("心跳比 socket 超时勤（空闲时先有 ping 写出去）",
              api_handler_module.SSE_PING_INTERVAL < SOCKET_TIMEOUT,
              f"{api_handler_module.SSE_PING_INTERVAL} vs {SOCKET_TIMEOUT}")
    finally:
        left.close()
        right.close()


def scenario_save_root_cache(client: Client, app, tmp: Path) -> None:
    """`_save_roots()` 的缓存：读多写少要兜住，改完立刻生效更要兜住。

    媒体库滚一轮就是几十次 `/api/media`，每次都读设置项 + 全表扫主播档案。缓存
    只兜"读多写少"，兜不住"刚存完就按新目录取文件"，所以写入侧显式失效；TTL 只
    用来兜住从别的进程（命令行、直接改库）动过的那一种。
    """
    section("【名单缓存】放行根目录的读多写少")
    calls: List[int] = [0]
    real = app._collect_save_roots

    def counted() -> List[Path]:
        calls[0] += 1
        return real()

    app._collect_save_roots = counted  # type: ignore[assignment]
    app.invalidate_save_roots()
    calls[0] = 0
    try:
        one = app._save_roots()
        two = app._save_roots()
        check("默认 TTL 内连着取两次只收一遍（真的缓存住了）",
              calls[0] == 1, f"收了 {calls[0]} 次")
        check("缓存命中时内容一致", one == two, str(one))
        # `_open_roots` 会往返回的列表里 append 日志目录：把缓存本体交出去，
        # 等于每点一次「打开目录」就多放行一个根。
        marker = Path("Z:/__cache_poison_marker__")
        one.append(marker)
        check("交出去的是新列表，改它不污染缓存",
              marker not in app._save_roots() and calls[0] == 1, str(one[-2:]))
        app.invalidate_save_roots()
        app._save_roots()
        check("显式失效之后重新收一遍", calls[0] == 2, f"收了 {calls[0]} 次")

        # TTL 是留给"别的进程动的"那条路：命令行改了库、没人会来叫这一声，
        # 最多等一个 TTL 就自己跟上。把 TTL 设成 0 就是把这条边界摆到眼前。
        app.SAVE_ROOTS_TTL = 0  # type: ignore[assignment]
        calls[0] = 0
        app._save_roots()
        app._save_roots()
        check("超过 TTL 之后自己过期（直接改库也能等到）", calls[0] == 2,
              f"收了 {calls[0]} 次")
    finally:
        app.__dict__.pop("SAVE_ROOTS_TTL", None)
        app._collect_save_roots = real  # type: ignore[assignment]

    # 写入侧的失效走真接口：先用旧目录把缓存喂上，再通过 HTTP 改 save_dir。
    # 少了 handler 里那声 invalidate，下一个 /api/media 仍按旧名单拒（最长 TTL 秒）。
    target_dir = tmp / "root_cache" / "save"
    target_dir.mkdir(parents=True, exist_ok=True)
    clip = target_dir / "clip.mp4"
    clip.write_bytes(b"clip bytes")
    old_save_dir = app.db.get_download_settings().get("save_dir")
    app._save_roots()
    try:
        _, saved = client.request("POST", "/api/settings/batch",
                                  {"items": {"save_dir": str(target_dir)}})
        check("设置接口接受新的保存目录", saved.get("ok") is True, str(saved)[:200])
        query = urllib.parse.urlencode({"path": str(clip)})
        status, data = client.request("GET", f"/api/media?{query}")
        check("改完保存目录立刻能预览新目录里的文件（写入侧有失效）",
              status == 200, f"{status} {data}")
    finally:
        client.request("POST", "/api/settings/batch", {"items": {"save_dir": old_save_dir}})
        app.invalidate_save_roots()


def scenario_stream_release(client: Client, app) -> None:
    """事件流断开的两种形状：正常离开别刷屏，写出超时要说一句；订阅都得摘掉。"""
    section("【事件流】断开分类与订阅回收")
    base = len(app.bus._queues)
    for label, error, expect_warn in (
        ("对面已经走了（刷新界面、关窗口）", BrokenPipeError("pipe closed"), False),
        ("写出超时（对面挂着不读）", TimeoutError("timed out"), True),
    ):
        for _ in range(3):
            app.bus.publish("log", message=f"边界测试事件：{label}")
        watch = app.bus.subscribe()
        wfile = _FlakyWfile(error)
        stub = _Stub(app=app, wfile=wfile)
        try:
            ApiHandler._stream_events(stub)
            escaped = ""
        except BaseException as exc:  # noqa: BLE001 - 这条要钉的就是"不许抛"
            escaped = repr(exc)
        drained: List[Dict[str, Any]] = []
        while True:
            try:
                drained.append(watch.get_nowait())
            except Exception:  # noqa: BLE001 - 队列被别人取走就罢了
                break
        app.bus.unsubscribe(watch)
        warned = any("事件流写出超时" in str(e.get("message", "")) for e in drained)
        check(f"{label}：异常不往上冒（否则被记成一次内核故障）", escaped == "", escaped)
        check(f"{label}：确实是在推事件的过程中断的", wfile.writes == 3,
              f"写了 {wfile.writes} 次")
        check(f"{label}：{'超时要往日志里说一句' if expect_warn else '正常离开不刷屏'}",
              warned is expect_warn,
              str([e.get("message") for e in drained if "超时" in str(e.get("message", ""))])[:160])
    check("两种断开都把订阅摘掉了（不摘就等于每刷新一次漏一个队列）",
          len(app.bus._queues) == base, f"{len(app.bus._queues)} vs {base}")


def scenario_browser_guards(client: Client, app) -> None:
    """接管浏览器的两道闸：端口要能用，导航目的地要在白名单里。"""
    section("【浏览器闸】接管端口与导航白名单")
    view = f"http://127.0.0.1:{app.port}{VIEW_PAGE_PATH}"
    table = (
        ("https://www.douyin.com/video/71234567890", True),
        ("https://douyin.com", True),
        ("https://iesdouyin.com/share/video/71234567890/", True),
        (view, True),
        ("https://www.douyin.com.evil.com/", False),
        ("https://evil.com/?next=https://www.douyin.com", False),
        ("https://douyin.com@evil.com/", False),
        ("file:///C:/Windows/System32/calc.exe", False),
        ("javascript:alert(document.cookie)", False),
        (f"http://127.0.0.1:{app.port}/", False),
        (view + "/evil", False),
        (f"//127.0.0.1:{app.port}{VIEW_PAGE_PATH}", False),
        ("", False),
    )
    wrong = [(url, _open_url_ok(url)) for url, want in table if _open_url_ok(url) is not want]
    check("导航白名单逐条符合预期（子域名放行，后缀伪装、 userinfo、无协议都拒）",
          not wrong, str(wrong))

    # 内核线程换成替身：这里要钉的是"校验拦在哪一步"，不是真去接管浏览器。
    hops: List[Any] = []
    real_kernel = app.in_kernel_thread

    def fake_kernel(func, timeout: float = 60.0):
        hops.append(timeout)
        return {"ok": True, "attached": True}

    app.in_kernel_thread = fake_kernel  # type: ignore[assignment]
    try:
        _, data = client.request("POST", "/api/browser/attach", {"port": 99999})
        check("接管端口超出 1–65535 当场拒绝",
              data.get("ok") is False and "1–65535" in str(data.get("error")), str(data))
        _, data = client.request("POST", "/api/browser/attach", {"port": "abc"})
        check("接管端口不是数字当场拒绝",
              data.get("ok") is False and "整数" in str(data.get("error")), str(data))
        check("端口不合法时根本不进内核线程", hops == [], str(hops))

        _, data = client.request("POST", "/api/browser/attach", {"port": 9222})
        check("合法端口照常去接管", data.get("ok") is True and len(hops) == 1, str(data))

        hops.clear()
        for url in ("file:///C:/Windows/System32/calc.exe", "https://evil.com/",
                    "https://www.douyin.com.evil.com/"):
            _, data = client.request("POST", "/api/browser/open", {"url": url})
            check(f"白名单之外的地址拒掉：{url[:26]}",
                  data.get("ok") is False and "只允许打开抖音页面" in str(data.get("error")),
                  str(data))
        check("被拦的导航一次都没排进内核线程", hops == [], str(hops))

        _, data = client.request("POST", "/api/browser/open",
                                 {"url": "https://www.douyin.com/video/71234567890"})
        check("抖音页面照常放行（报错来自没连接，不是白名单）",
              "只允许打开抖音页面" not in str(data.get("error")), str(data))
        _, data = client.request("POST", "/api/browser/open", {"url": view})
        check("内核自己的浏览器视图占位页照常放行（离线 e2e 就靠它）",
              "只允许打开抖音页面" not in str(data.get("error")), str(data))
    finally:
        app.in_kernel_thread = real_kernel  # type: ignore[assignment]


GONE_NOTE = "连接在请求中途断开"


def _drain(box) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    while True:
        try:
            out.append(box.get_nowait())
        except Exception:  # noqa: BLE001 - 队列被别人取走就罢了
            return out


def _fired(server, app, exc: BaseException) -> Tuple[str, List[Dict[str, Any]]]:
    """在 except 块里跑一次 `server.handle_error`，收它的两条出口。

    `socketserver` 的默认处置是往 stderr 打一整段 traceback，`ApiServer` 接了这发
    之后分成两种：对面走了 → 统一日志一句；真故障 → 照旧打栈。异常必须由
    `sys.exc_info()` 读得到，所以只能像请求线程那样"抛出来再就地接住"。stderr 用
    redirect 接：`traceback.print_exc()` 与 socketserver 的 print 都是调用时才读
    `sys.stderr`，换成缓冲区就能收下它们。

    `subscribe()` 会先补发最近 300 条历史，这里只交回"这一发之后新增的"那几条 ——
    上一轮那句「对端走了」不能算到这一轮头上。
    """
    watch = app.bus.subscribe()
    seen = {e.get("id") for e in _drain(watch)}
    buf = io.StringIO()
    try:
        try:
            raise exc
        except BaseException:  # noqa: BLE001 - 模拟冒到线程终点的那一发
            with contextlib.redirect_stderr(buf):
                server.handle_error(None, ("127.0.0.1", 54321))
    finally:
        events = [e for e in _drain(watch) if e.get("id") not in seen]
        app.bus.unsubscribe(watch)
    return buf.getvalue(), events


def scenario_client_gone(client: Client, app, server) -> None:
    """对端在请求途中离开的分类：日志页一句就够，stderr 不许再出现整段 traceback。

    现象来自真实连接：界面刷新、关窗口、外壳被杀都会把连接中途中止（WinError
    10053 / 10054，都在 `ConnectionError` 这一家），异常落在 stdlib 的 readline 上，
    只有线程终点的 `handle_error` 接得住。外壳把内核 stderr 原样收进统一日志，
    满屏 traceback 看起来就是"内核坏了"，真故障混在里面反而看不见。
    """
    section("【连接中断】对面走了与内核坏了要分得开")
    gone = (
        ("远端强制关闭（WinError 10054）",
         ConnectionResetError(10054, "远程主机强迫关闭了一个现有的连接")),
        ("本机中止连接（WinError 10053）",
         ConnectionAbortedError(10053, "连接被中止")),
        ("写进没人读的管道", BrokenPipeError(32, "管道正在被关闭")),
    )
    for label, exc in gone:
        err, events = _fired(server, app, exc)
        notes = [e for e in events if GONE_NOTE in str(e.get("message", ""))]
        check(f"{label}：stderr 一个字都不写", err == "", repr(err)[:200])
        check(f"{label}：统一日志里就一句、记成 warn",
              len(notes) == 1 and notes[0].get("level") == "warn",
              str([str(e.get("message"))[:70] for e in events])[:200])
        check(f"{label}：那句话带上了异常本身（10053 与 10054 分得开）",
              len(notes) == 1 and str(exc) in str(notes[0].get("message", "")),
              str(notes)[:200])

    err, events = _fired(server, app, ValueError("这里是真的 bug"))
    check("不是连接问题的异常照旧打整段 traceback",
          "Traceback (most recent call last)" in err and "ValueError: 这里是真的 bug" in err,
          repr(err)[:200])
    check("真故障不伪装成「对端走了」那一句",
          not any(GONE_NOTE in str(e.get("message", "")) for e in events), str(events)[:200])

    # 真连接那一发：只发请求头的开头就把连接强关（SO_LINGER 0 让 Windows 发 RST），
    # 于是异常由 stdlib 的 readline 抛出 —— 单位段的三种异常是照着它写的形状。
    watch = app.bus.subscribe()
    _drain(watch)  # 补发的历史先抽干，下面收到的都是这一发之后新增的
    buf = io.StringIO()
    hit: Dict[str, Any] = {}
    host, port = app.base.split("://", 1)[1].split(":")
    sock = socket.create_connection((host, int(port)), timeout=8)
    try:
        sock.sendall(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\n")
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        sock.close()
        deadline = time.time() + 8.0
        with contextlib.redirect_stderr(buf):
            while time.time() < deadline and not hit:
                try:
                    event = watch.get(timeout=0.2)
                except Exception:  # noqa: BLE001 - 这一发还没到，接着等
                    continue
                if GONE_NOTE in str(event.get("message", "")):
                    hit = event
    finally:
        app.bus.unsubscribe(watch)
    check("真连接中途断开：统一日志收到那一句（带着错误编号，认得出是哪一种）",
          bool(hit) and "1005" in str(hit.get("message", "")), str(hit)[:200])
    check("真连接中途断开：stderr 里没有 traceback 也没有那句分隔线",
          "Traceback" not in buf.getvalue() and "Exception occurred during processing"
          not in buf.getvalue(), repr(buf.getvalue())[:260])

