# -*- coding: utf-8 -*-
"""本地 API 的 HTTP 服务器。"""

from __future__ import annotations

import threading
from http.server import ThreadingHTTPServer

from app.api.app import ApiApp
from app.api.handler import ApiHandler


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, app: ApiApp) -> None:
        super().__init__((app.host, app.port), ApiHandler)
        self.app = app
        self.app.port = int(self.server_address[1])  # port=0 时回写真实端口

    def serve_background(self) -> threading.Thread:
        thread = threading.Thread(target=self.serve_forever, name="api", daemon=True)
        thread.start()
        return thread
