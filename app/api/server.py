# -*- coding: utf-8 -*-
"""本地 API 的 HTTP 服务器。"""

from __future__ import annotations

import select
import socket
import sys
import threading
import time
from http.server import ThreadingHTTPServer

from app.api.app import ApiApp
from app.api.handler import ApiHandler

# 同时在途的请求上限。`ThreadingHTTPServer` 是"每来一条连接起一条线程"，
# 默认没有上限 —— 而它只听 127.0.0.1，也就是说同机任意进程都能连上它，
# 不限名额就等于让谁都有一手把它顶成几百条线程的能力。
# 64 是照着真实用量放的：常驻事件流 1 条 + 界面 3 秒轮询 1 条 + 缩略图队列
# 那几路 + 预览视频的几个 Range 并发，正常用不到这个数的一半。
MAX_INFLIGHT = 64

# 超上限时的响应。不用 _send 那条路是因为这时候根本没有 handler 对象 ——
# 名额是在起线程之前抢的，连请求行都还没解析。
_REJECT = (b"HTTP/1.1 503 Service Unavailable\r\n"
           b"Content-Type: text/plain; charset=utf-8\r\n"
           b"Connection: close\r\n"
           b"Content-Length: 0\r\n\r\n")

# 拒答收尾：把对端的请求读干净才关，读多久由这两个数钉。
# 25ms 是实测出来的地板，不是估的：本机 loopback 上"读到一个完整请求头"平均就要
# ~5ms、p95 ~11ms，所以 10ms 会把三分之一的**合法**请求也读成半截，照样退化成 RST
# （100 次只送到 68 次）；25ms 起，空载 / 8 条 CPU 负载 / 请求分两次写出，三种情况
# 都是 100/100。再往上（50ms、250ms）送达率没有好处，只有顶人的代价：64 条只发半截
# 请求的连接会把 accept 循环按期限这么久挨个堵住（实测 25ms→1.3s、250ms→15.8s）。
# 字节上限防的是"一条脏连接把内核内存灌满"，和 MAX_BODY_BYTES 同一个理由。
REJECT_DRAIN_SECONDS = 0.025
REJECT_DRAIN_BYTES = 64 * 1024


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, app: ApiApp) -> None:
        super().__init__((app.host, app.port), ApiHandler)
        self.app = app
        self.app.port = int(self.server_address[1])  # port=0 时回写真实端口
        self._slots = threading.BoundedSemaphore(MAX_INFLIGHT)

    def process_request(self, request, client_address) -> None:
        """抢不到名额就地回 503，一条线程都不起。

        刻意不排队：排在后面的既是攻击流量也是界面自己的请求，而界面正在等的
        往往就是这一次轮询 —— 快速失败让它下一轮重试，比一起堵着有用。
        抢到就交回父类：线程记账（daemon 标记、`server_close()` 要 join 的那份
        名单）是它管的，自己起线程会悄悄把优雅关闭等不到人。
        """
        if not self._slots.acquire(blocking=False):
            self._reject(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            # 线程没起来（Windows 上到线程数上限时是真会发生的）就得把名额还回去，
            # 否则每漏一次就少一格，漏够 64 次这个服务等于自己把自己关死了。
            self._slots.release()
            raise

    def _reject(self, request: socket.socket) -> None:
        """回 503，并且保证对面真能读到它。

        Windows 上 close() 一条接收缓冲里还有未读字节的套接字，发出去的是 RST 而不是
        FIN，而 RST 会把对面尚未取走的响应一起丢掉 —— 现象就是调用方拿到
        `ConnectionAbortedError [WinError 10053]` 而不是 503。原来的写法（`sendall`
        完直接 `shutdown_request`）一个请求字节都不读，探针实测 120 次里 42 次把
        503 吞成了 10053，`test_server` 抢满名额那一条是每三轮必红。

        收尾顺序按这条不变：写出 503 → 只关写方向（FIN 让守规矩的客户端读完就收）→
        在 REJECT_DRAIN_SECONDS 内读到完整请求头或 EOF → 非阻塞再扫一遍兜住尾巴 →
        才 close()。读到完整请求头就收手，是因为正常客户端欠我们的就只有这一截；
        死等 EOF 会把"读完 503 但连接还留着"的合法客户端也按期限一条条堵在 accept
        循环外（64 条实测 1.2s，而提前收手是 0.7ms）。
        """
        try:
            request.sendall(_REJECT)
        except OSError:
            pass  # 对面已经走了，那就没什么可拒绝的
        try:
            request.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        self._drain_for_close(request)
        try:
            request.close()
        except OSError:
            pass

    def _drain_for_close(self, request: socket.socket) -> None:
        """在期限内把对端已经发来的字节读走，让 close() 无从发 RST。

        只读到"一个完整请求头"就收手（正常客户端欠我们的就只有这一截），但收手
        之后一定再非阻塞扫一遍 —— 判据是"关的那一刻缓冲里没有未读字节"，
        不是"请求头读全了"。
        """
        seen = 0
        tail = b""  # 上一块的最后 3 字节：请求头的结束符可能正好跨在两块之间
        deadline = time.monotonic() + REJECT_DRAIN_SECONDS
        while seen < REJECT_DRAIN_BYTES:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                readable, _, _ = select.select([request], [], [], remaining)
            except (OSError, ValueError):
                break
            if not readable:
                break
            try:
                chunk = request.recv(4096)
            except OSError:
                break  # 含非阻塞下的 BlockingIOError：此刻没有待读的字节
            if not chunk:
                break  # EOF：缓冲区的定义就是空了
            seen += len(chunk)
            if b"\r\n\r\n" in tail + chunk:
                break
            tail = (tail + chunk)[-3:]
        request.setblocking(False)
        try:
            while seen < REJECT_DRAIN_BYTES:
                try:
                    chunk = request.recv(4096)
                except OSError:
                    break
                if not chunk:
                    break
                seen += len(chunk)
        finally:
            request.setblocking(True)

    def finish_request(self, request, client_address) -> None:
        try:
            super().finish_request(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address) -> None:
        """对端在请求途中走掉只说一句，其余异常照旧打整段 traceback。

        这条路是 `ThreadingMixIn.process_request_thread` 兜异常时走的：线程里冒出
        任何异常都到这里，默认处置是 stderr 上一整段 traceback。而最常见的来源
        根本不是故障 —— 刷新界面、关窗口、外壳被杀，连接被中途中止
        （WinError 10053 本机中止 / 10054 远端强关，Python 都归在 `ConnectionError`
        一家），栈顶那句是 stdlib 的 `readline` 读不动一个已经没了的 socket。
        外壳把 stderr 原样收进统一日志（每行还只留前 500 字），于是日志页里满是
        「看着像内核坏了」的段落，真的故障混在里面反而看不出来 —— 与 N65 是同一种
        现象的两半。`ApiHandler` 里会写出的那几路（`_send` / `_media` /
        `_stream_events`）自己已经分辨过，剩下的都落在 stdlib 手里，只能在终点分。
        """
        exc = sys.exc_info()[1]
        if isinstance(exc, ConnectionError):
            self.app.bus.publish(
                "log",
                message=f"连接在请求中途断开，对端已离开：{exc}",
                level="warn",
            )
            return
        super().handle_error(request, client_address)

    def serve_background(self) -> threading.Thread:
        thread = threading.Thread(target=self.serve_forever, name="api", daemon=True)
        thread.start()
        return thread
