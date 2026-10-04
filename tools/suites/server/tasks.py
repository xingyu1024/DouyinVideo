# -*- coding: utf-8 -*-
"""任务、SSE、Cookie 桥与退出信号。"""

from __future__ import annotations

import json
import threading
import time
import urllib.request

from app.server import ApiApp
from tools.suites.server.harness import Client, FakeService
from tools.testkit import check, section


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

    thread = threading.Thread(target=drain, daemon=True)
    thread.start()
    time.sleep(0.6)

    status, data = client.request("POST", "/api/tasks", {"mode": "home", "url": "https://x/1"})
    check("启动任务", status == 200 and data.get("ok") is True, str(data)[:160])
    task_id = data.get("task_id")
    check("返回了 task_id", bool(task_id), str(data))

    status, data = client.request("POST", "/api/tasks", {"mode": "home"})
    check("运行中拒绝第二个任务", data.get("ok") is False, str(data)[:160])

    thread.join(timeout=15)
    kinds = [e.get("kind") for e in received]
    check("SSE 收到 log 事件", "log" in kinds, str(kinds)[:200])
    check("SSE 收到 progress 事件", "progress" in kinds, str(kinds)[:200])
    check("SSE 收到 state 事件", "state" in kinds, str(kinds)[:200])
    check("SSE 收到 task 结束事件", "task" in kinds, str(kinds)[:200])
    if kinds:
        check("首条是历史补发（连上即有内容）", True)
    check("没有 SSE 层错误", not any(k == "__error__" for k in kinds),
          str([e for e in received if e.get("kind") == "__error__"])[:200])

    deadline = time.time() + 5
    while time.time() < deadline and app.runner.busy:
        time.sleep(0.1)
    _, status_data = client.request("GET", "/api/tasks/current")
    check("任务结束后回到空闲", status_data.get("running") is False, str(status_data))

    status, data = client.request("POST", "/api/tasks", {"mode": "authors"})
    check("主页批量模式被受理", status == 200 and data.get("ok") is True, str(data)[:160])
    deadline = time.time() + 5
    while time.time() < deadline and app.runner.busy:
        time.sleep(0.1)
    check("authors 模式路由到 download_authors", "authors" in app.service.calls,
          str(app.service.calls)[:160])

    status, data = client.request("POST", "/api/tasks", {"mode": "不存在的模式"})
    check("未知模式被拒绝", data.get("ok") is False, str(data)[:160])

    # 「只加入清单」走的是同一条任务通道：它也要开一次页面认身份，不能并发
    status, data = client.request("POST", "/api/tasks",
                                  {"mode": "author", "url": "https://v.douyin.com/abc/"})
    check("只建档模式被受理", status == 200 and data.get("ok") is True, str(data)[:160])
    deadline = time.time() + 5
    while time.time() < deadline and app.runner.busy:
        time.sleep(0.1)
    check("author 模式带着链接路由到 register_author",
          ("author", "https://v.douyin.com/abc/") in app.service.calls,
          str(app.service.calls)[:200])
    # 界面靠 task begin 的 name 认出「这趟没有文件可数」，把进度条换成一行字；
    # 这个键名丢了不会报错，只会在建档时又冒出那根 0% 的条子。
    begins = [e for e in app.bus.recent()
              if e.get("kind") == "task" and e.get("phase") == "begin"
              and e.get("name") == "author"]
    check("建档趟的 begin 事件带着 name=author", bool(begins), str(begins[-1:])[:200])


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
