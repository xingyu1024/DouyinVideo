# -*- coding: utf-8 -*-
"""任务、SSE、Cookie 桥与退出信号。"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor
from unittest.mock import patch

from app.api import app as api_app_module
from app.api.app import QUEUEABLE_MODES, queue_key
from app.api_context import ApiObserver, EventBroadcaster, TaskRunner
from app.server import ApiApp
from core.cancel import CancellationToken
from core.domain import DownloadJob, DownloadResult
from tests.suites.server.harness import Client, FakeResult, FakeService
from tests.testkit import check, section, skip


def scenario_task_and_events(client: Client, app: ApiApp) -> None:
    section("【5】任务执行与 SSE 事件（用假 service）")
    app.runtime.service = FakeService(app.api_context)
    app.service.apply_settings()

    received: list = []
    stop = threading.Event()

    def drain():
        req = urllib.request.Request(f"{app.base}/api/events?token={app.token}")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                for raw in resp:
                    line = raw.decode("utf-8").strip()
                    if line.startswith("data: "):
                        received.append(json.loads(line[6:]))
                        if received[-1].get("kind") == "task" and \
                                received[-1].get("phase") == "end":
                            break
        except Exception as exc:  # noqa: BLE001
            received.append({"kind": "__error__", "error": str(exc)})

    # subscribe() 先把最近历史塞进新队列（避免界面刚连上时一片空白）。连接前
    # 队列里已有的那批 id 就是判据：首条落在里面，才说明"连上即有内容"是补发
    # 而不是碰巧赶上了一条新事件。
    pre_ids = {int(e.get("id", 0)) for e in app.bus.recent()}
    thread = threading.Thread(target=drain, daemon=True)
    thread.start()
    time.sleep(0.6)

    status, data = client.request("POST", "/api/tasks", {"mode": "home", "url": "https://x/1"})
    check("启动任务", status == 200 and data.get("ok") is True, str(data)[:160])
    task_id = data.get("task_id")
    check("返回了 task_id", bool(task_id), str(data))

    status, duplicate = client.request(
        "POST", "/api/tasks", {"mode": "home", "url": "https://x/1"}
    )
    check("同一主播运行中再次提交返回 duplicate",
          status == 200 and duplicate.get("ok") is True
          and duplicate.get("duplicate") is True
          and duplicate.get("running") is True,
          str(duplicate)[:160])
    check("重复提交没有新增待跑项",
          app.runner.status().get("queued") == 0,
          str(app.runner.status()))

    status, data = client.request(
        "POST", "/api/tasks",
        {"mode": "home", "url": "https://x/2", "label": "采集 二号主播"},
    )
    check("运行中再点一位主播不拒绝、进队列",
          status == 200 and data.get("ok") is True and data.get("queued") is True,
          str(data)[:160])
    queued_events = [
        e for e in app.bus.recent()
        if e.get("kind") == "task" and e.get("phase") == "queued"
    ]
    check("排队事件带主播标签（队列角标能分辨哪一位）",
          any(e.get("label") == "采集 二号主播" for e in queued_events),
          str(queued_events[-2:])[:200])
    check("排队事件带 name=home（界面据此识别排队主播）",
          any(e.get("name") == "home" for e in queued_events),
          str(queued_events[-2:])[:200])
    batch_progress = [
        e for e in app.bus.recent()
        if e.get("kind") == "progress" and e.get("message") == "主播"
    ]
    check("排队后沿标准 progress 通道发布主播批次",
          bool(batch_progress)
          and batch_progress[-1].get("completed") == 1
          and batch_progress[-1].get("total") == 2,
          str(batch_progress[-2:])[:200])

    thread.join(timeout=15)
    kinds = [e.get("kind") for e in received]
    check("SSE 收到 log 事件", "log" in kinds, str(kinds)[:200])
    check("SSE 收到 progress 事件", "progress" in kinds, str(kinds)[:200])
    check("SSE 收到 state 事件", "state" in kinds, str(kinds)[:200])
    check("SSE 收到 task 结束事件", "task" in kinds, str(kinds)[:200])
    if pre_ids and received and "id" in received[0]:
        check("首条是历史补发（连上即有内容）",
              int(received[0]["id"]) in pre_ids,
              f"首条 id={received[0].get('id')}，连接前的历史里有 {sorted(pre_ids)[:3]}…")
        ids = [int(e.get("id", 0)) for e in received if "id" in e]
        check("事件按 id 递增（旧事件与重复不会再来一遍）",
              all(b > a for a, b in zip(ids, ids[1:])), str(ids[:6]))
    else:
        skip("历史补发与 id 递增", "连接前没有历史事件，或一条都没收到")
    check("没有 SSE 层错误", not any(k == "__error__" for k in kinds),
          str([e for e in received if e.get("kind") == "__error__"])[:200])

    deadline = time.time() + 5
    while time.time() < deadline and app.runner.busy:
        time.sleep(0.1)
    _, status_data = client.request("GET", "/api/tasks/current")
    check("任务结束后回到空闲", status_data.get("running") is False, str(status_data))

    # 短链展开后与长链共用一个主播键：同一位主播先短链、再长链时，第二次必须
    # 命中去重，而且真正执行的是展开后的长链。
    short_url = "https://v.douyin.com/abc/"
    long_url = "https://www.douyin.com/user/MS4wLjABAAAATaskTest"
    original_resolve_short = api_app_module.resolve_short
    api_app_module.resolve_short = lambda url, timeout=10: long_url
    try:
        app.service.calls.clear()
        status, short_data = client.request(
            "POST", "/api/tasks", {"mode": "home", "url": short_url}
        )
        check("短链主页任务被受理", status == 200 and short_data.get("ok") is True,
              str(short_data)[:160])
        status, long_data = client.request(
            "POST", "/api/tasks", {"mode": "home", "url": long_url}
        )
        check("短链与长链指向同一主播时第二次去重",
              status == 200 and long_data.get("ok") is True
              and long_data.get("duplicate") is True,
              str(long_data)[:160])
        deadline = time.time() + 5
        while time.time() < deadline and app.runner.busy:
            time.sleep(0.1)
        check("同主播只跑一次且使用长链",
              app.service.calls.count(("home", long_url)) == 1
              and ("home", short_url) not in app.service.calls,
              str(app.service.calls)[:200])
    finally:
        api_app_module.resolve_short = original_resolve_short

    status, data = client.request("POST", "/api/tasks", {"mode": "authors"})
    check("主页批量模式被受理", status == 200 and data.get("ok") is True, str(data)[:160])
    deadline = time.time() + 5
    while time.time() < deadline and app.runner.busy:
        time.sleep(0.1)
    check("authors 模式路由到 download_authors", "authors" in app.service.calls,
          str(app.service.calls)[:160])

    # 「检测更新」有两条路：不带地址 = 整批挨个开主页；带地址 = 只查这一位
    # （清单行内那枚按钮）。同一条 mode=refresh，所以地址必须原样送到内核手里，
    # 而且同一位主播的两次点击只排一次队。
    def wait_idle(limit: float = 6.0) -> None:
        deadline = time.time() + limit
        while time.time() < deadline and (app.runner.busy or app.runner.status()["queued"]):
            time.sleep(0.05)

    app.service.calls.clear()
    status, data = client.request("POST", "/api/tasks", {"mode": "refresh"})
    check("整批检测更新被受理", status == 200 and data.get("ok") is True, str(data)[:160])
    wait_idle()
    check("整批那次不带地址（内核才会去数整张清单）",
          ("refresh", None) in app.service.calls, str(app.service.calls)[:200])

    check_url = "https://www.douyin.com/user/MS4wLjABAAAACheckOne"
    app.service.calls.clear()
    status, first = client.request(
        "POST", "/api/tasks", {"mode": "refresh", "url": check_url}
    )
    check("单人检测更新被受理", status == 200 and first.get("ok") is True, str(first)[:160])
    status, again = client.request(
        "POST", "/api/tasks", {"mode": "refresh", "url": check_url}
    )
    check("同一位主播的第二次点击不去排第二趟检查",
          status == 200 and again.get("duplicate") is True, str(again)[:160])
    wait_idle()
    check("交给内核的就是这一位的地址，而且只跑了一次",
          app.service.calls.count(("refresh", check_url)) == 1,
          str(app.service.calls)[:220])

    status, data = client.request("POST", "/api/tasks", {"mode": "不存在的模式"})
    check("未知模式被拒绝", data.get("ok") is False, str(data)[:160])

    # 「只加入清单」走的是同一条任务通道：它也要开一次页面认身份，不能并发。
    # 短链同样先展开，保证短链/长链不会把同一位主播建档两次。
    original_resolve_short = api_app_module.resolve_short
    original_register_author = app.service.register_author
    author_entered = threading.Event()
    author_release = threading.Event()

    def blocking_register_author(url=None):
        author_entered.set()
        if not author_release.wait(5):
            raise TimeoutError("author 测试没有及时放行")
        return original_register_author(url)

    api_app_module.resolve_short = lambda url, timeout=10: long_url
    app.service.register_author = blocking_register_author
    try:
        app.service.calls.clear()
        status, first = client.request(
            "POST", "/api/tasks", {"mode": "author", "url": short_url}
        )
        check("只建档模式被受理", status == 200 and first.get("ok") is True, str(first)[:160])
        check("建档任务已进入运行窗口", author_entered.wait(2), "register_author 未开跑")
        status, second = client.request(
            "POST", "/api/tasks", {"mode": "author", "url": long_url}
        )
        check("同一主播的建档短链与长链第二次去重",
              status == 200 and second.get("duplicate") is True,
              str(second)[:160])
        author_release.set()
        deadline = time.time() + 5
        while time.time() < deadline and app.runner.busy:
            time.sleep(0.1)
        check("author 模式只跑一次且使用展开后的长链",
              app.service.calls.count(("author", long_url)) == 1
              and ("author", short_url) not in app.service.calls,
              str(app.service.calls)[:200])
    finally:
        author_release.set()
        app.service.register_author = original_register_author
        api_app_module.resolve_short = original_resolve_short
    # 界面靠 task begin 的 name 认出「这趟没有文件可数」，把进度条换成一行字；
    # 这个键名丢了不会报错，只会在建档时又冒出那根 0% 的条子。
    begins = [e for e in app.bus.recent()
              if e.get("kind") == "task" and e.get("phase") == "begin"
              and e.get("name") == "author"]
    check("建档趟的 begin 事件带着 name=author", bool(begins), str(begins[-1:])[:200])


class _ResumeFakeService(FakeService):
    """把 `resume_of` 原样落进库的假服务。

    真内核是 `_begin_task_run` 消费 `resume_of` 并写进新 `task_run` 行；
    这里照那个形状演一遍，从而能在不起真浏览器的情况下验整条链：
    路由 → 四道校验 → start_task(resume_of) → 闭包注入 → 服务手里拿到 →
    新行 `resumed_from` 指向旧行。
    """

    def __init__(self, ctx, db) -> None:
        super().__init__(ctx)
        self.db = db
        self.resume_of = None
        self.resume_seen: object = "没跑"
        self.last_run: dict = {}

    def download_home(self, url=None, summarize=True):
        self.calls.append(("home", url))
        self.resume_seen = self.resume_of
        run_id = self.db.start_task_run("home", url or "", "续跑落库",
                                        resumed_from=self.resume_of)
        self.db.finish_task_run(run_id, status="completed")
        self.last_run = {"id": run_id, "status": "completed"}
        return FakeResult()


class _StatusFakeService(FakeService):
    """按取消令牌把 `last_run` 落成 cancelled / completed 的假服务。

    end 事件的 `status` / `resume` 增量字段读的就是 `service.last_run`
    （经 ApiApp._current_run_info）。这一场用一枚闸门把任务停在半途，
    好让用例按下停止之后再放行 —— 正是真机上"用户中途点停止"的形状。
    """

    def __init__(self, ctx, token) -> None:
        super().__init__(ctx)
        self.token = token
        self.last_run: dict = {}
        self.entered = threading.Event()
        self.gate = threading.Event()
        self.run_id = 4242

    def download_home(self, url=None, summarize=True):
        self.calls.append(("home", url))
        self.entered.set()
        self.gate.wait(6)
        if self.token is not None and self.token.is_cancelled():
            self.last_run = {"id": self.run_id, "status": "cancelled"}
        else:
            self.last_run = {"id": self.run_id, "status": "completed"}
        return FakeResult()


def _wait_idle(app: ApiApp, limit: float = 6.0) -> None:
    deadline = time.time() + limit
    while time.time() < deadline and (app.runner.busy or app.runner.status()["queued"]):
        time.sleep(0.05)


def scenario_resume_and_end_fields(client: Client, app: ApiApp) -> None:
    """【5e】断点续传：resume 路由四道校验 / end 事件增量字段 / state stopped / /api/runs 回显。

    五组各带反向：

    1. resume 全链：cancelled 的 home 行 → ok；FakeService 收到对的 mode/url；
       新行 `resumed_from` 指向旧行；
    2. 四分支校验：run_id 不存在 / 行是 completed / 行是批量模式 / run_id 非正整数
       → 全部 `ok:false` 且 error 说清原因，且**不提交任何任务**；
    3. end 事件字段：cancel 后 `status='cancelled'` + `resume.run_id`、最后一条
       state 是 `stopped`；自然结束 `status='completed'` 且**无** resume 键、
       最后一条 state 是 `idle`（反向）；
    4. 老桩兼容：没有 `last_run` 的 FakeService → end 事件一个字段都不加；
    5. `/api/runs` 回显：cancelled 的 home 行 `resumable=true`，completed 行
       与批量行 `false`（反向）。
    """
    section("【5e】断点续传：resume 校验 / end 事件 status·resume / state stopped / runs 回显")
    previous = app.runtime.service
    try:
        # —— ① resume 全链 ——
        old_run = app.db.start_task_run("home", "https://x/resume-1", "续跑主播")
        app.db.finish_task_run(old_run, status="cancelled", total_count=3,
                               success_count=2, failed_count=1, skipped_count=0,
                               total_bytes=4096)
        fake = _ResumeFakeService(app.api_context, app.db)
        app.runtime.service = fake
        try:
            status, data = client.request("POST", "/api/tasks/resume",
                                          {"run_id": old_run})
            check("resume 被受理", status == 200 and data.get("ok") is True,
                  str(data)[:200])
            _wait_idle(app)
            check("FakeService 收到对的 mode/url",
                  ("home", "https://x/resume-1") in fake.calls,
                  str(fake.calls)[:200])
            check("闭包把 resume_of 注入进了服务（_begin_task_run 消费的那枚）",
                  fake.resume_seen == old_run, str(fake.resume_seen))
            # 续跑要在日志里留一句：不然翻日志只看到一串「已在下载记录中，跳过」，
            # 分不清这一趟是用户重新点的采集还是「继续」（真机核对时卡在这）
            resume_logs = [e for e in app.bus.recent()
                           if e.get("kind") == "log"
                           and f"继续任务 #{old_run}" in str(e.get("message") or "")]
            check("续跑在日志里留一句（翻日志能分清「继续」与重新采集）",
                  len(resume_logs) == 1, str(resume_logs)[:200])
            # 干净收尾也要钉：假服务内部抛异常会被 TaskRunner 吞成 ok=false，
            # 只查 calls / 落库行会漏掉那种"跑了一半就炸"的形状
            chain_ends = [e for e in app.bus.recent()
                          if e.get("kind") == "task" and e.get("phase") == "end"
                          and e.get("task_id") == data.get("task_id")]
            check("续跑任务干净收尾（end 事件 ok=true）",
                  bool(chain_ends) and chain_ends[-1].get("ok") is True,
                  str(chain_ends[-1:])[:200])
            new_rows = [r for r in app.db.get_task_runs(limit=10)
                        if r.get("resumed_from") == old_run]
            check("新行 resumed_from 指向旧行", len(new_rows) == 1,
                  str(new_rows)[:300])
            check("resume 提交后 finally 把 resume_of 清除（不带给下一场）",
                  fake.resume_of is None, str(fake.resume_of))
        finally:
            _wait_idle(app)

        # —— ② 四分支校验（全部 ok:false 且不提交任务）——
        calls_before = len(fake.calls)
        status, data = client.request("POST", "/api/tasks/resume",
                                      {"run_id": 10 ** 9})
        check("run_id 不存在 → 拒绝且说清原因",
              status == 200 and data.get("ok") is False
              and "不存在" in str(data.get("error")), str(data)[:200])

        done_run = app.db.start_task_run("home", "https://x/done", "跑完的")
        app.db.finish_task_run(done_run, status="completed")
        status, data = client.request("POST", "/api/tasks/resume",
                                      {"run_id": done_run})
        check("completed 行不给继续且说清状态",
              status == 200 and data.get("ok") is False
              and "completed" in str(data.get("error")), str(data)[:200])

        authors_run = app.db.start_task_run("authors", "", "主页批量")
        app.db.finish_task_run(authors_run, status="cancelled")
        status, data = client.request("POST", "/api/tasks/resume",
                                      {"run_id": authors_run})
        check("批量模式不给整条继续且说清原因",
              status == 200 and data.get("ok") is False
              and "批量" in str(data.get("error")), str(data)[:200])

        for bad in ("abc", 0, -1, None, 1.5, True):
            status, data = client.request("POST", "/api/tasks/resume",
                                          {"run_id": bad})
            check(f"run_id={bad!r} → 拒绝且要正整数",
                  status == 200 and data.get("ok") is False
                  and "正整数" in str(data.get("error")), str(data)[:200])
        check("四道校验一个都没提交任务", len(fake.calls) == calls_before,
              str(fake.calls[-3:]))

        # —— ③ end 事件字段：cancel 后 / 自然结束（正反两侧）——
        seen: list = []
        original_publish = app.bus.publish

        def spy(kind, **payload):
            seen.append((kind, payload))
            return original_publish(kind, **payload)

        app.bus.publish = spy  # TaskRunner 与 ApiContext 拿的是同一个对象
        status_fake = _StatusFakeService(app.api_context, app.runner.token)
        app.runtime.service = status_fake
        try:
            status, data = client.request(
                "POST", "/api/tasks", {"mode": "home", "url": "https://x/stop"})
            check("停止用例的任务启动", status == 200 and data.get("ok") is True,
                  str(data)[:160])
            check("假任务已开跑", status_fake.entered.wait(2), "没有进入任务")
            _, cancelled = client.request("POST", "/api/tasks/cancel", {})
            check("停止被受理（令牌进入取消态）",
                  cancelled.get("cancel_requested") is True, str(cancelled)[:160])
            status_fake.gate.set()
            _wait_idle(app)
            ends = [p for k, p in seen if k == "task" and p.get("phase") == "end"]
            check("收到了 end 事件", bool(ends), str(len(ends)))
            end = ends[-1] if ends else {}
            check("end 事件 ok=true（假服务干净返回）", end.get("ok") is True,
                  str(end)[:200])
            check("cancel 后 end 事件带 status=cancelled",
                  end.get("status") == "cancelled", str(end)[:200])
            check("cancel 后 end 事件带 resume.run_id（界面据此出「继续」）",
                  end.get("resume", {}).get("run_id") == status_fake.run_id,
                  str(end)[:200])
            states = [p.get("state") for k, p in seen if k == "state"]
            check("最后一条 state 是 stopped（用户停止后）",
                  bool(states) and states[-1] == "stopped", str(states[-3:]))
            stopped = [p for k, p in seen
                       if k == "state" and p.get("state") == "stopped"]
            check("stopped 的 detail 说清可以继续",
                  bool(stopped) and "可以继续" in str(stopped[-1].get("detail")),
                  str(stopped[-1:])[:200])

            # —— 反向：自然结束 ——
            seen.clear()
            status_fake.gate.clear()
            status_fake.entered.clear()
            status, data = client.request(
                "POST", "/api/tasks", {"mode": "home", "url": "https://x/done2"})
            check("自然结束用例的任务启动（令牌已复位）",
                  status == 200 and data.get("ok") is True, str(data)[:160])
            status_fake.entered.wait(2)
            status_fake.gate.set()
            _wait_idle(app)
            ends = [p for k, p in seen if k == "task" and p.get("phase") == "end"]
            end = ends[-1] if ends else {}
            check("自然结束的 end 事件 ok=true", end.get("ok") is True, str(end)[:200])
            check("自然结束 end 事件带 status=completed",
                  end.get("status") == "completed", str(end)[:200])
            check("自然结束 end 事件不带 resume 键（反向）",
                  "resume" not in end, str(end)[:200])
            states = [p.get("state") for k, p in seen if k == "state"]
            check("自然结束最后一条 state 是 idle（反向）",
                  bool(states) and states[-1] == "idle", str(states[-3:]))

            # —— ④ 老桩兼容：没有 last_run 的服务，end 事件一个字段都不加 ——
            # 与 ③ 共用同一个 spy：老桩这一场的 end 事件也要能看见
            seen.clear()
            plain = FakeService(app.api_context)
            app.runtime.service = plain
            status, data = client.request(
                "POST", "/api/tasks", {"mode": "home", "url": "https://x/legacy-stub"})
            check("老桩任务启动", status == 200 and data.get("ok") is True,
                  str(data)[:160])
            _wait_idle(app)
            ends = [p for k, p in seen if k == "task" and p.get("phase") == "end"]
            check("老桩收到了 end 事件", bool(ends), str(ends[-1:])[:200])
            check("老桩的 end 事件 ok=true", bool(ends) and ends[-1].get("ok") is True,
                  str(ends[-1:])[:200])
            check("老桩的 end 事件不带 status（老消费者行为不变）",
                  bool(ends) and "status" not in ends[-1], str(ends[-1:])[:200])
            check("老桩的 end 事件不带 resume",
                  bool(ends) and "resume" not in ends[-1], str(ends[-1:])[:200])
        finally:
            status_fake.gate.set()
            app.bus.publish = original_publish
            _wait_idle(app)

        # —— ⑤ /api/runs 回显 resumable（正反两侧）——
        status, data = client.request("GET", "/api/runs?limit=200")
        rows = {r.get("id"): r for r in data.get("rows", [])}
        check("cancelled 的 home 行 resumable=true",
              rows.get(old_run, {}).get("resumable") is True,
              str(rows.get(old_run))[:200])
        check("completed 的行 resumable=false（反向）",
              rows.get(done_run, {}).get("resumable") is False,
              str(rows.get(done_run))[:200])
        check("批量模式的 cancelled 行也不可续（反向）",
              rows.get(authors_run, {}).get("resumable") is False,
              str(rows.get(authors_run))[:200])
    finally:
        app.runtime.service = previous


def scenario_task_queue() -> None:
    """任务队列本身（不走 HTTP，直接对着 TaskRunner）。

    两件事必须钉住，都是"看不见的错"：
      ① 排队的那件要在当前任务收尾后**真的开跑**——_drain 里若顺手判一下
         self.busy 就永远排不动（那时上一个 future 还没 done），而且症状只是
         "点了没反应"，冒烟测试根本看不出来；
      ② 取消过之后，下一个任务必须能跑。CancellationToken.__bool__ 是
         "**没**取消才为真"，所以 `if self.token: reset()` 恰好在需要复位的
         时候判为假，复位被跳过 —— 表现是"点过一次停止，之后再点开始就立刻
         失败，只能重启内核"。
    """
    section("【5b】任务队列：单件任务可排队、整批任务仍忙则拒绝")
    check("主页能粘的五类链接都在可排队集合里",
          {"home", "like", "collection", "favorite", "single"} <= QUEUEABLE_MODES,
          str(sorted(QUEUEABLE_MODES)))
    check("整批采集不在可排队集合里", "authors" not in QUEUEABLE_MODES,
          str(sorted(QUEUEABLE_MODES)))
    check("清单批量不在可排队集合里", "batch" not in QUEUEABLE_MODES,
          str(sorted(QUEUEABLE_MODES)))

    # 去重键：同一个目标的**不同地址长相**要算出同一个键（短链、老分享域、
    # 带参数的弹窗地址），而不同目标绝不能撞键。撞键的后果是静默吞掉一次点击，
    # 屏幕上什么错都没有——所以正反两侧都要钉。
    video = "https://www.douyin.com/video/7300000000000000001"
    check("同一作品的短链/老分享域/长链算出同一个键",
          queue_key("https://www.iesdouyin.com/share/video/7300000000000000001/", "single")
          == queue_key(video, "single")
          == queue_key("https://www.douyin.com/video/7300000000000000001?modal_id=1", "single"),
          queue_key(video, "single"))
    check("同一位主播的两条不同作品不会撞键",
          queue_key(video, "single")
          != queue_key("https://www.douyin.com/video/7300000000000000002", "single"),
          queue_key(video, "single"))
    check("同一主播的「作品」与「喜欢」分属不同命名空间",
          queue_key("https://www.douyin.com/user/MS4wLjABAAAAx", "home")
          != queue_key("https://www.douyin.com/user/MS4wLjABAAAAx", "like"),
          queue_key("https://www.douyin.com/user/MS4wLjABAAAAx", "home"))
    check("收藏没有地址也有固定键", queue_key("", "favorite") == "favorite:self",
          queue_key("", "favorite"))
    bus = EventBroadcaster()
    token = CancellationToken()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="queue-test")
    runner = TaskRunner(bus, cancel_token=token, executor=executor)

    seen: list = []
    original = bus.publish

    def spy(kind, **payload):
        seen.append((kind, payload))
        return original(kind, **payload)

    bus.publish = spy          # TaskRunner 拿的是同一个对象，实例属性即可拦住

    done: list = []
    gate = threading.Event()

    def work(name: str) -> None:
        gate.wait(6)           # 卡住第一件，好让第二件有机会排进去
        done.append(name)

    try:
        first = runner.submit("home", "主页作品", lambda: work("A"))
        check("不忙时直接开跑", bool(first.get("ok")) and not first.get("queued"),
              str(first))
        time.sleep(0.3)
        check("跑起来之后 busy 为真", runner.busy)

        second = runner.submit("author", "加入主页清单", lambda: work("B"), queue=True)
        check("短任务忙时不拒绝、进队列",
              bool(second.get("ok")) and bool(second.get("queued")), str(second))
        queued = [p for k, p in seen if k == "task" and p.get("phase") == "queued"]
        check("排队时广播 queued 事件（界面靠它亮角标）",
              len(queued) == 1 and queued[0].get("label") == "加入主页清单",
              str(queued))
        check("status 报出队列长度", runner.status().get("queued") == 1,
              str(runner.status()))

        third = runner.submit("authors", "主页批量", lambda: work("C"))
        check("整批任务仍然忙则拒绝（不默默排队）", not third.get("ok"), str(third))

        gate.set()
        deadline = time.time() + 8
        while time.time() < deadline and "B" not in done:
            time.sleep(0.1)
        check("当前任务收尾后，排队的那件自动开跑", done[:2] == ["A", "B"], str(done))

        runner.cancel()
        check("停止后令牌处于已取消态", token.is_cancelled())
        runner.submit("author", "停止之后再加一位", lambda: work("D"))
        check("新任务启动时复位了取消令牌（否则它一上来就看见「已取消」）",
              not token.is_cancelled())
    finally:
        gate.set()
        executor.shutdown(wait=True)


def scenario_home_queue_batch_and_dedupe() -> None:
    """排队主播沿标准 progress 通道共享批次，并按主播键拦截重复提交。"""
    section("【5c】主播队列：复用批次进度并按主播去重")
    bus = EventBroadcaster()
    token = CancellationToken()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="home-queue-test")
    runner = TaskRunner(bus, cancel_token=token, executor=executor)

    seen: list = []
    original = bus.publish

    def spy(kind, **payload):
        seen.append((kind, payload))
        return original(kind, **payload)

    bus.publish = spy

    done: list = []
    gate = threading.Event()

    def work(name: str, own_gate: threading.Event | None = None) -> None:
        (own_gate or gate).wait(6)
        done.append(name)

    try:
        first = runner.submit(
            "home", "采集 A", lambda: work("A"), dedupe_key="author:A"
        )
        check("第一位主播直接开跑",
              bool(first.get("ok")) and not first.get("queued"), str(first))
        time.sleep(0.2)

        duplicate_active = runner.submit(
            "home", "采集 A", lambda: work("A2"),
            queue=True, dedupe_key="author:A",
        )
        check("运行中的同一主播返回 duplicate(running)",
              duplicate_active.get("duplicate") is True
              and duplicate_active.get("running") is True
              and duplicate_active.get("queued") is False,
              str(duplicate_active))
        check("运行中重复提交没有新增待跑项",
              runner.status().get("queued") == 0, str(runner.status()))

        second = runner.submit(
            "home", "采集 B", lambda: work("B"),
            queue=True, dedupe_key="author:B",
        )
        check("不同主播可进入待跑队列",
              second.get("ok") is True and second.get("queued") is True, str(second))
        duplicate_pending = runner.submit(
            "home", "采集 B", lambda: work("B2"),
            queue=True, dedupe_key="author:B",
        )
        check("待跑中的同一主播返回 duplicate(queued)",
              duplicate_pending.get("duplicate") is True
              and duplicate_pending.get("running") is False
              and duplicate_pending.get("queued") is True,
              str(duplicate_pending))
        check("待跑中重复提交没有新增队列长度",
              runner.status().get("queued") == 1, str(runner.status()))

        runner.submit(
            "home", "采集 C", lambda: work("C"),
            queue=True, dedupe_key="author:C",
        )
        check("第三位主播进入同一批",
              runner.status().get("queued") == 2, str(runner.status()))
        batch_progress = [
            payload for kind, payload in seen
            if kind == "progress" and payload.get("message") == "主播"
        ]
        check("排队时沿标准 progress 通道发 1 / 3",
              bool(batch_progress)
              and batch_progress[-1].get("completed") == 1
              and batch_progress[-1].get("total") == 3,
              str(batch_progress[-2:])[:200])

        gate.set()
        deadline = time.time() + 8
        while time.time() < deadline and (len(done) < 3 or runner.busy):
            time.sleep(0.05)
        check("待跑主播按加入顺序依次执行", done[:3] == ["A", "B", "C"], str(done))
        batch_progress = [
            payload for kind, payload in seen
            if kind == "progress" and payload.get("message") == "主播"
        ]
        check("最后一位开跑时标准批次进度收束到 3 / 3",
              bool(batch_progress)
              and batch_progress[-1].get("completed") == 3
              and batch_progress[-1].get("total") == 3,
              str(batch_progress[-2:])[:200])

        again = runner.submit(
            "home", "再次采集 A", lambda: work("A-again"),
            queue=True, dedupe_key="author:A",
        )
        check("上一批结束后同一主播可重新提交",
              again.get("ok") is True and not again.get("duplicate"), str(again))
        deadline = time.time() + 8
        while time.time() < deadline and (len(done) < 4 or runner.busy):
            time.sleep(0.05)

        cancel_gate = threading.Event()
        before_cancel = len(done)
        runner.submit(
            "home", "采集 X", lambda: work("X", cancel_gate),
            dedupe_key="author:X",
        )
        time.sleep(0.2)
        runner.submit(
            "home", "采集 Y", lambda: work("Y", cancel_gate),
            queue=True, dedupe_key="author:Y",
        )
        cancelled = runner.cancel()
        check("停止时清掉待跑主播并回报数量",
              cancelled.get("ok") is True and cancelled.get("dropped") == 1,
              str(cancelled))

        runner.submit(
            "home", "采集 Z", lambda: work("Z", cancel_gate),
            queue=True, dedupe_key="author:Z",
        )
        batch_progress = [
            payload for kind, payload in seen
            if kind == "progress" and payload.get("message") == "主播"
        ]
        check("取消待跑项后批次总数同步回落（1 / 2，不是 1 / 3）",
              bool(batch_progress)
              and batch_progress[-1].get("completed") == 1
              and batch_progress[-1].get("total") == 2,
              str(batch_progress[-2:])[:200])

        cancel_gate.set()
        deadline = time.time() + 8
        while time.time() < deadline and (len(done) < before_cancel + 2 or runner.busy):
            time.sleep(0.05)
        check("取消后重新排入的主播仍会执行",
              done[before_cancel:] == ["X", "Z"], str(done))
    finally:
        gate.set()
        executor.shutdown(wait=True)


class _WindowExecutor:
    """把「收尾排空已经跑过、future 却还没 done」这一瞬间钉住不动。

    真实窗口只有几微秒（_run 的 finally 放掉锁，到工作线程把 future 标记完成之间），
    靠 sleep 去撞既不稳也不诚实。这个替身不自己跑任务：submit 只记下调用的参数，
    回一个永远 pending 的 future，由用例决定何时把 _run 真的执行一次。
    """

    def __init__(self) -> None:
        self.calls: list = []

    def submit(self, fn, *args) -> Future:
        self.calls.append((fn, args))
        return Future()

    def run_next(self) -> None:
        """跑掉最早那次提交的任务。队里没有就什么都不做 ——
        让用例的 check 去报"这件根本没被安排上"，而不是把套件撞崩。
        """
        if not self.calls:
            return
        fn, args = self.calls.pop(0)
        fn(*args)


def scenario_drain_window() -> None:
    """【5d】收尾排空之后提交的任务，不能永远躺在队列里。

    `busy` 看的是 future.done()，而 _run 的 finally 只有**一次**排空机会。落在
    「排空已跑完、future 还没 done」这段窗口里的 submit 看见 busy=True，于是把任务
    塞进待跑队列、回一句"已排入队列"，而负责排空的人已经走了 —— 界面挂着"排队 1 项"、
    内核却永远不开跑，只能重启内核。修法：收尾时把 _future 交出去（见
    `TaskRunner._drain`）；串行照旧由单 worker 的 executor 兜着，不会因为 busy
    提前转假而并发起两件。
    """
    section("【5d】收尾排空窗口：排空之后再提交，不能滞留")
    bus = EventBroadcaster()
    executor = _WindowExecutor()
    runner = TaskRunner(bus, executor=executor)

    started: list = []
    first = runner.submit("author", "第一位", lambda: started.append("A"))
    check("不忙时直接开跑", bool(first.get("ok")) and not first.get("queued"),
          str(first))
    executor.run_next()          # 第一件跑到底，含 finally 里的那次排空

    check("收尾排空后 busy 转假（future 还挂着也不算在跑）", not runner.busy,
          str(runner.status()))

    second = runner.submit("author", "第二位", lambda: started.append("B"), queue=True)
    check("窗口里提交的任务当场开跑，而不是被一句『已排入队列』挂住",
          bool(second.get("ok")) and not second.get("queued"), str(second))
    executor.run_next()
    check("排空之后提交的那件真的执行了", started == ["A", "B"], str(started))


def _spy_progress(bus: EventBroadcaster, sink: list):
    """把 bus.publish 换成"记下进度事件再转发"的版本。

    必须先取出原来的 publish 再替换：直接调 `bus.publish(...)` 会调到替身自己，
    无限递归（这个坑本用例第一版就踩了）。
    """
    original = bus.publish

    def spy(kind, **payload):
        if kind == "download":
            sink.append(payload)
        return original(kind, **payload)

    bus.publish = spy
    return sink


def scenario_observer_throttle() -> None:
    """【11】字节级进度按间隔节流，但界面看到的字节数一个都不能少。

    字节级回调是每 chunk（默认 64KB）一次：一个 100MB 的视频就是 1600 次
    publish，每次都要拿广播器的锁、给每个 SSE 订阅者入队，再由 handler 逐条
    序列化写 socket —— 而人眼一秒能看清的刷新就几十次。这里钉住四件事：
      ① 一个间隔内只广播一次（降频确实发生）；
      ② `on_start` 后**第一次**回调立刻放行，进度条不会先卡住两秒；
      ③ 间隔内被合并的字节不会丢：收尾的 finish 事件带权威体积，界面按它对齐；
      ④ 槽位之间互不吞并，收尾后状态清干净。
    """
    section("【11】下载进度节流（降频不丢字节）")
    job = DownloadJob(url="https://x/1.mp4", dest="1.mp4", title="节流样本")

    # ① 大间隔：整段只广播一次。把 monotonic 固定在一个很小的基准上，
    # 专门覆盖 CI runner 系统 uptime 小于节流间隔时的边界。
    with patch("app.api_context.time.monotonic", return_value=0.1):
        bus = EventBroadcaster()
        published = _spy_progress(bus, [])
        slow = ApiObserver(bus, flush_seconds=600.0)
        slow.on_start(0, job, total=1000)
        for _ in range(50):
            slow.on_progress(0, 10)
        progress = [e for e in published if e.get("phase") == "progress"]
        check("一个间隔内只广播一次进度", len(progress) == 1, str(len(progress)))
        check("on_start 后第一次回调立刻放行（进度条不先卡住）",
              progress and progress[0].get("delta") == 10, str(progress))
        check("start / progress 都发出去了",
              len([e for e in published if e.get("phase") == "start"]) == 1,
              str([e.get("phase") for e in published]))

    # ③ 被合并掉的 490 字节由 finish 的权威体积兜住：界面按 size 对齐，不会少
    slow.on_finish(0, DownloadResult(job=job, ok=True, size=500))
    finish = [e for e in published if e.get("phase") == "finish"]
    check("on_finish 不受节流影响，且带权威体积（界面据此对齐）",
          len(finish) == 1 and finish[0].get("size") == 500, str(finish))

    # ② 间隔为 0 时逐次广播，总量精确对上
    bus2 = EventBroadcaster()
    fresh = _spy_progress(bus2, [])
    fast = ApiObserver(bus2, flush_seconds=0.0)
    fast.on_start(1, job, total=1000)
    for _ in range(20):
        fast.on_progress(1, 7)
    deltas = [e.get("delta") for e in fresh if e.get("phase") == "progress"]
    check("间隔为 0 时逐次广播", len(deltas) == 20, str(len(deltas)))
    check("逐次广播的总字节数与回调总量一致", sum(deltas) == 140, str(sum(deltas)))

    # ④ 槽位隔离 + 收尾清状态
    with patch("app.api_context.time.monotonic", return_value=0.1):
        bus3 = EventBroadcaster()
        both = _spy_progress(bus3, [])
        two = ApiObserver(bus3, flush_seconds=600.0)
        two.on_start(0, job, total=1000)
        two.on_start(1, job, total=1000)
        two.on_progress(0, 5)
        two.on_progress(1, 9)
        pairs = [(e.get("slot"), e.get("delta")) for e in both
                 if e.get("phase") == "progress"]
        check("每个槽位各自享有一次广播（互不吞并）",
              sorted(pairs) == [(0, 5), (1, 9)], str(pairs))

        two.on_finish(0, DownloadResult(job=job, ok=True, size=5))
        two.on_start(0, job, total=1000)
        two.on_progress(0, 3)
        progress0 = [
            e.get("delta") for e in both
            if e.get("phase") == "progress" and e.get("slot") == 0
        ]
        check("槽位 0 产生了进度事件", bool(progress0), str(progress0))
        last0 = progress0[-1] if progress0 else None
        check("on_finish 清掉了该槽位的累积量（新一次只有 3，不是 5+3）",
              last0 == 3, str(last0))


def scenario_cookie_bridge(client: Client, app: ApiApp) -> None:
    """【10】Cookie 桥：外壳推 cookie → 登录态 → 导出回浏览器。

    2026-09-24 的真机事故：Playwright 接管内嵌浏览器后拿到的是**默认上下文**
    （0 条 cookie），而真实的 `persist:douyin` 分区里有 50 条含 sessionid。
    于是"浏览器里登录了、界面显示未登录"，而且任务里每次同步还会用空列表
    把库全量覆盖掉（save_cookies 是替换语义）。改法：登录态由拥有 session
    的外壳推给内核，内核只在登录态变化时广播 health 给界面。
    """
    section("【10】Cookie 桥（外壳 → 内核 → 界面）")
    db = app.db
    anonymous = [
        {"name": "ttwid", "value": "abc", "domain": ".douyin.com", "path": "/"},
        {"name": "odin_tt", "value": "def", "domain": ".douyin.com", "path": "/"},
    ]
    logged = anonymous + [
        {"name": "sessionid", "value": "xyz", "domain": ".douyin.com", "path": "/"},
    ]

    _, data = client.request("POST", "/api/cookies/import", {"cookies": anonymous})
    check("导入匿名 cookie", data.get("ok") is True and data.get("cookies") == 2,
          str(data)[:160])
    check("匿名 cookie 不算已登录", data.get("logged_in") is False, str(data)[:160])

    _, data = client.request("POST", "/api/cookies/import", {"cookies": logged})
    check("出现 sessionid 后判定已登录", data.get("logged_in") is True, str(data)[:160])
    check("登录态变化被标记", data.get("changed") is True, str(data)[:160])

    _, health = client.request("GET", "/api/health")
    check("health 带 logged_in", health.get("logged_in") is True, str(health)[:160])

    # 登录态变了必须广播给界面：侧栏账号卡、主页引导条都靠它自动翻转
    check("登录态变化广播了 health 事件",
          any(e.get("kind") == "health" for e in app.bus.recent()),
          str([e.get("kind") for e in app.bus.recent()][-6:]))

    status, exported = client.request("GET", "/api/cookies/export")
    check("导出接口可用", status == 200 and len(exported.get("cookies", [])) == 3,
          str(exported)[:160])
    check("导出带登录态标记", exported.get("logged_in") is True, str(exported)[:160])

    _, data = client.request("POST", "/api/cookies/import", {"cookies": anonymous})
    check("凭据消失后回到未登录", data.get("logged_in") is False, str(data)[:160])
    check("未登录状态回到 health",
          client.request("GET", "/api/health")[1].get("logged_in") is False)

    # 外壳清了浏览器之后会推一个空数组过来：这时库必须是干净的
    client.request("POST", "/api/cookies/import", {"cookies": []})
    check("空推送把库清空", db.cookie_count() == 0, str(db.cookie_count()))

    # 同步接口只回报现状，绝不能反过来把库覆盖空（这就是原来的事故）
    client.request("POST", "/api/cookies/import", {"cookies": logged})
    _, synced = client.request("POST", "/api/cookies/sync")
    check("同步回报登录态", synced.get("logged_in") is True, str(synced)[:160])
    check("同步不会把库清掉", db.cookie_count() == 3, str(db.cookie_count()))

    db.clear_cookies()


def scenario_link_queue(client: Client, app: ApiApp) -> None:
    """主页输入框那几类链接：忙时排队，同一个目标不排两遍。

    2026-11-01 之前 `QUEUEABLE_MODES` 里只有 home / author / refresh：手上还在
    采集时再粘一条**作品**链接，内核直接回「已有任务在运行，请先停止或等待完成」，
    主页上就是一条红条 —— 而用户想的是"排着，等它跑完就下"。这个场景钉两件事：

      ① 四类单件链接（single / like / collection / favorite）忙时都进队列；
      ② 去重键按目标分命名空间 —— 同一作品重复粘只排一次，同一主播的「作品」
         与「喜欢」不能互相吞并，整批仍然忙则拒绝。
    """
    section("【5d】主页链接排队：单件任务忙时可排、同目标不排两遍")
    previous = app.runtime.service
    fake = FakeService(app.api_context)
    # 挡住第一件，把"运行中"这个窗口拉长：靠固定 sleep 抢窗口在慢机器上会偶发失败
    gate = threading.Event()
    fake.gate = gate
    video_a = "https://www.douyin.com/video/7300000000000000001"
    video_b = "https://www.douyin.com/video/7300000000000000002"
    person = "https://www.douyin.com/user/MS4wLjABAAAALinkQueueTest"
    try:
        app.runtime.service = fake
        _, first = client.request("POST", "/api/tasks", {"mode": "single", "url": video_a})
        check("单条作品在不忙时直接开跑",
              first.get("ok") is True and not first.get("queued")
              and not first.get("duplicate"), str(first)[:160])
        time.sleep(0.3)
        check("跑起来之后 busy 为真", app.runner.busy, str(app.runner.status()))

        _, second = client.request("POST", "/api/tasks", {"mode": "single", "url": video_b})
        check("采集中再粘另一条作品：进队列，不拒绝",
              second.get("ok") is True and second.get("queued") is True, str(second)[:160])

        _, again = client.request("POST", "/api/tasks", {"mode": "single", "url": video_a})
        check("同一条作品重复粘：命中去重（运行中）",
              again.get("duplicate") is True and again.get("running") is True,
              str(again)[:160])

        _, dup_b = client.request("POST", "/api/tasks", {"mode": "single", "url": video_b})
        check("待跑项重复粘：命中去重（排队中）",
              dup_b.get("duplicate") is True and dup_b.get("queued") is True,
              str(dup_b)[:160])
        check("重复粘没有把待跑项排成两条",
              app.runner.status().get("queued") == 1, str(app.runner.status()))

        _, liked = client.request("POST", "/api/tasks", {"mode": "like", "url": person})
        check("同一主播的「喜欢」可以排进队列",
              liked.get("ok") is True and liked.get("queued") is True, str(liked)[:160])
        _, home_same = client.request("POST", "/api/tasks", {"mode": "home", "url": person})
        check("同一主播的「作品」与「喜欢」不互相吞并（各自排一条）",
              home_same.get("ok") is True and home_same.get("queued") is True
              and not home_same.get("duplicate"), str(home_same)[:160])

        _, fav = client.request("POST", "/api/tasks", {"mode": "favorite", "url": ""})
        check("收藏（没有地址）也能排队",
              fav.get("ok") is True and fav.get("queued") is True, str(fav)[:160])
        _, fav_again = client.request("POST", "/api/tasks", {"mode": "favorite", "url": ""})
        check("收藏重复提交命中去重", fav_again.get("duplicate") is True,
              str(fav_again)[:160])

        status, bulk = client.request("POST", "/api/tasks", {"mode": "authors"})
        check("整批仍然忙则拒绝（不默默排队）",
              status == 200 and bulk.get("ok") is False, str(bulk)[:160])
        check("拒绝时给的是准话", "已有任务" in str(bulk.get("error") or ""),
              str(bulk)[:160])
        check("队列里正好四件（作品 B / 喜欢 / 作品 / 收藏）",
              app.runner.status().get("queued") == 4, str(app.runner.status()))

        gate.set()
        _wait_idle(app, limit=20)
        ran = [call for call in fake.calls if isinstance(call, tuple)]
        check("排队的四件按提交顺序跑完，每条只跑一次",
              ran == [("single", video_a), ("single", video_b),
                      ("like", person), ("home", person), ("favorite", None)],
              str(fake.calls)[:300])
    finally:
        gate.set()
        app.runtime.service = previous
        # 队列里若还剩东西（中途失败），先清掉再交给下一个场景，否则它会替这个
        # 场景"接着跑"，后面的断言就都错位了
        app.runner.cancel()
        _wait_idle(app)


def scenario_shutdown(client: Client, app: ApiApp) -> None:
    """退出接口：必须叫醒主线程去收尾，而不是直接 os._exit(0)。

    早先的写法是起个线程 0.8 秒后 os._exit(0)，把 main() 的 finally 整个跳过——
    runtime.close() 里的 WAL checkpoint、断开浏览器、日志落盘全都没跑，用户退出后
    手工 cp 出来的 config.db 是旧快照（storage.py close() 的注释专门解释过）。
    这里只验「信号确实发出去了」，真正的收尾在 main() 里。放在最后跑。
    """
    section("【退出】收尾信号")
    _, data = client.request("POST", "/api/system/shutdown", {})
    check("退出接口接受请求", data.get("ok") is True, str(data)[:160])
    check("退出接口叫醒主线程（不是 os._exit 一走了之）",
          app.stop_event.wait(3.0), "stop_event 在 3 秒内没有置位")
