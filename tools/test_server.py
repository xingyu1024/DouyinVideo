# -*- coding: utf-8 -*-
"""本地 API 服务的回归测试。

要点：
- 全部跑在**临时数据库**上，不碰 config/config.db；
- 服务起在本进程里（后台线程 + 随机端口），不需要 Electron；
- 用一个假 service 代替真的下载服务，从而能在不开浏览器的情况下
  验证「启动任务 → SSE 收到日志 → 任务结束」这条链路。
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.server import ApiApp, ApiServer  # noqa: E402
from tools.suites.server import (  # noqa: E402
    scenario_auth_and_cors,
    scenario_author_and_system,
    scenario_author_paging,
    scenario_bootstrap,
    scenario_browser_guards,
    scenario_client_gone,
    scenario_cookie_bridge,
    scenario_drain_window,
    scenario_home_queue_batch_and_dedupe,
    scenario_link_queue,
    scenario_list,
    scenario_misc,
    scenario_name_rule,
    scenario_observer_throttle,
    scenario_path_guard,
    scenario_records_runs,
    scenario_reject_delivery,
    scenario_request_limits,
    scenario_resume_and_end_fields,
    scenario_save_root_cache,
    scenario_settings,
    scenario_shutdown,
    scenario_slot_ceiling,
    scenario_stream_release,
    scenario_task_and_events,
    scenario_task_queue,
)
from tools.suites.server.harness import Client  # noqa: E402
from tools.testkit import summary  # noqa: E402


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="api_test_"))
    db_path = tmp / "config.db"
    # 空库起跑，不复刻 config/config.db：各 scenario 自己造数据、期望值也从库里
    # 现算（见 scenario_author_paging 的注释），而真实库是 gitignore 的，干净检出
    # （CI / 新机器）上根本不存在——原来这里是无条件 shutil.copy，一推上去就
    # FileNotFoundError 把整个套件带走。ApiApp 会用 init_schema 把空库建起来。

    app = ApiApp(host="127.0.0.1", port=0, token="test-token-local",
                 db_path=str(db_path))
    app.boot()
    server = ApiServer(app)
    app.base = f"http://127.0.0.1:{app.port}"
    server.serve_background()
    client = Client(app.base, app.token)

    print("=" * 62)
    print("本地 API 服务测试（临时库 / 随机端口 / 假下载服务）")
    print("=" * 62)
    print(f"    端口 {app.port}  token {app.token}")

    try:
        scenario_bootstrap(client)
        # 并发名额要抢光 server 的槽位，必须排在任何场景打开事件流之前（事件流
        # 那条连接要等下一次写出才发现对面走了，这期间一格名额一直被占）
        scenario_slot_ceiling(client, app, server)
        # 拒答的 503 光"回得出来"不够，还得每一次真能到对面（Windows 的
        # RST-on-close 会把它吞成 10053，见 scenario_reject_delivery 的文档字符串）
        scenario_reject_delivery(server)
        scenario_request_limits(client, app)
        scenario_auth_and_cors(client)
        scenario_settings(client)
        scenario_name_rule(client)
        scenario_list(client)
        scenario_task_and_events(client, app)
        # 断点续传要紧跟任务场景：它复用同一个 app 与假 service 的替换手法
        scenario_resume_and_end_fields(client, app)
        scenario_task_queue()
        scenario_home_queue_batch_and_dedupe()
        scenario_link_queue(client, app)
        scenario_drain_window()
        scenario_observer_throttle()
        scenario_misc(client, app)
        scenario_path_guard(client, app, tmp)
        scenario_save_root_cache(client, app, tmp)
        scenario_browser_guards(client, app)
        scenario_author_and_system(client, app, tmp)
        scenario_author_paging(client, app, tmp)
        scenario_records_runs(client, app)
        scenario_cookie_bridge(client, app)
        scenario_stream_release(client, app)
        # 真连接那一发要把连接强关在 stdlib 的 readline 上，server 得还活着，
        # 所以排在 scenario_shutdown 之前
        scenario_client_gone(client, app, server)
        scenario_shutdown(client, app)
    finally:
        app.shutdown()
        server.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)

    return summary()


if __name__ == "__main__":
    sys.exit(main())
