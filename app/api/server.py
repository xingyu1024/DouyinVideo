# -*- coding: utf-8 -*-
"""本地 API 的 HTTP 服务器。"""

from __future__ import annotations

import sys
import threading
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
            try:
                request.sendall(_REJECT)
            except OSError:
                pass  # 对面已经走了，那就没什么可拒绝的
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            # 线程没起来（Windows 上到线程数上限时是真会发生的）就得把名额还回去，
            # 否则每漏一次就少一格，漏够 64 次这个服务等于自己把自己关死了。
            self._slots.release()
            raise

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
