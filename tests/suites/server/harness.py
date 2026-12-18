# -*- coding: utf-8 -*-
"""本地 API 服务回归测试共享的客户端与假服务。"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

from tools.netutil import safe_url


class Client:
    def __init__(self, base: str, token: str) -> None:
        self.base = base
        self.token = token

    def request(self, method: str, path: str, payload=None, token=True, raw=False):
        url = self.base + path
        sep = "&" if "?" in path else "?"
        if token and self.token:
            url += f"{sep}token={self.token}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        # safe_url：查询串里可能带中文（按昵称搜索），urlopen 只吃 ASCII
        req = urllib.request.Request(safe_url(url), data=data, method=method)
        if data:
            req.add_header("Content-Type", "application/json")
        if token and self.token:
            req.add_header("X-Auth-Token", self.token)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = resp.read().decode("utf-8")
                if raw:
                    return resp.status, body
                try:
                    return resp.status, json.loads(body) if body else {}
                except json.JSONDecodeError:
                    # /api/media 回的是媒体本体（文本/二进制），不是 JSON
                    return resp.status, {"raw": body}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8")
            if raw:
                return exc.code, body
            try:
                return exc.code, json.loads(body) if body else {}
            except json.JSONDecodeError:
                return exc.code, {"raw": body}


class FakeResult:
    def __init__(self) -> None:
        self.failed = 0


class FakeService:
    """只实现 API 层会用到的那几个方法。"""

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.author_registry = None
        self.calls: list = []
        # 测试想把任务"卡"在运行中的窗口里时置上它：置空时按各方法自己的睡眠跑，
        # 置上就等它 —— 靠固定 sleep 抢窗口，机器一慢就变成偶发失败。
        self.gate: threading.Event | None = None

    def _hold(self, seconds: float) -> None:
        if self.gate is not None:
            self.gate.wait(10)
        else:
            time.sleep(seconds)

    def apply_settings(self) -> None:
        self.calls.append("apply_settings")

    def download_home(self, url=None, summarize=True):
        self.calls.append(("home", url))
        self.ctx.log("假任务开始", "info")
        self._hold(1.0)  # 留出窗口验证"运行中的互斥"
        self.ctx.progress(1, 2, "一半")
        # 这里发的状态必须是**真内核也会发**的那几个：桩照着"应该是什么"编一条
        # 内核永远不发的状态，界面就会在测试里好端端、在真机上从来不亮
        # （`downloading` 2026-10-07 前就是这个情况，见 N37 / N42）。
        self.ctx.state("downloading", "测试中")
        self.ctx.stats(total=2, done=1)
        return FakeResult()

    def download_like(self, url=None, summarize=True):
        self.calls.append(("like", url))
        self._hold(0.4)
        return FakeResult()

    def download_single(self, url=None, summarize=True):
        self.calls.append(("single", url))
        self._hold(0.4)
        return FakeResult()

    def download_collection(self, url=None, summarize=True):
        self.calls.append(("collection", url))
        self._hold(0.4)
        return FakeResult()

    def download_favorite(self, summarize=True):
        self.calls.append(("favorite", None))
        self._hold(0.4)
        return FakeResult()

    def download_my_like(self, summarize=True):
        self.calls.append(("my_like", None))
        self._hold(0.4)
        return FakeResult()

    def download_authors(self):
        self.calls.append("authors")
        return FakeResult()

    def register_author(self, url=None):
        self.calls.append(("author", url))
        return FakeResult()

    def check_authors(self, url=None):
        # 睡一下是有意的：整批与「只查这一位」共用 mode=refresh，去重要落在
        # "运行中 + 待跑"那一批上，立刻返回就永远撞不到 duplicate。
        self.calls.append(("refresh", url))
        time.sleep(0.8)
        return FakeResult()
