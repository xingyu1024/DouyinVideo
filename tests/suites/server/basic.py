# -*- coding: utf-8 -*-
"""基础接口、设置、清单与读路径护栏。"""

from __future__ import annotations

import contextlib
import inspect
import io
import json
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from app.api import app as api_app_module
from app.api import handler as api_handler_module
from app import server as server_module
from core.services import MODE_LABELS
from core.services.download_service import MODE_DIRS
from app.server import ApiApp, _token_from_stdin
from app.server import main as server_main
from tools.netutil import safe_url
from tests.suites.server.harness import Client
from tests.testkit import check, section


@contextlib.contextmanager
def _stdin(text):
    """换掉 sys.stdin 喂一行。

    `contextlib.redirect_stdin` 并不存在（只有 stdout/stderr 有），而 `_token_from_stdin`
    是每次调用现取 `sys.stdin`，所以直接换属性就能测到，不必起子进程。
    """
    saved = sys.stdin
    sys.stdin = io.StringIO(text)
    try:
        yield
    finally:
        sys.stdin = saved


def scenario_bootstrap(client: Client) -> None:
    section("【1】首屏与健康检查")
    status, data = client.request("GET", "/api/health")
    check("健康检查 200", status == 200, str(status))
    check("内核已就绪", data.get("ok") is True, json.dumps(data, ensure_ascii=False))
    check("返回了配置库路径", bool(data.get("db")), str(data))

    status, data = client.request("GET", "/api/bootstrap")
    check("bootstrap 200", status == 200)
    check("含设置分组", bool(data.get("settings", {}).get("groups")), str(data)[:120])
    check("含命名规则", bool(data.get("name_rule", {}).get("items")))
    check("含清单", isinstance(data.get("list", {}).get("rows"), list))
    check("含作者档案", isinstance(data.get("authors", {}).get("rows"), list))
    check("含任务模式", len(data.get("modes", [])) >= 5, str(data.get("modes")))
    # 词表单源（D142）：`modes` 是界面记录页「类型」列的全部依据，所以它必须
    # 与 core 的 `MODE_LABELS` 逐字相同，而且键要覆盖 `task_run.task_type` 全集 ——
    # 少一个键，记录页就会给那条历史显示原始英文 key。
    modes = data.get("modes", [])
    check("modes 与 core 的 MODE_LABELS 逐字一致（同一张表，不各抄一份）",
          {item.get("key"): item.get("label") for item in modes} == dict(MODE_LABELS),
          json.dumps(modes, ensure_ascii=False)[:300])
    check("modes 覆盖全部可写进 task_run 的模式（含 refresh / authors）",
          {"home", "like", "my_like", "favorite", "collection", "single",
           "batch", "authors", "author", "refresh"} <= set(MODE_LABELS),
          str(sorted(MODE_LABELS)))
    check("app 层不再自带第二份 MODE_LABELS",
          api_app_module.MODE_LABELS is MODE_LABELS)
    check("目录名与显示名分开（MODE_DIRS 仍是磁盘上的四个老名字）",
          MODE_DIRS["home"] == "主页" and MODE_DIRS["like"] == "喜欢"
          and MODE_DIRS["collection"] == "合集" and MODE_DIRS["favorite"] == "收藏",
          str(MODE_DIRS))

    status, data = client.request("GET", "/api/health", token=False)
    check("缺 token 的请求被拒绝", status == 401, f"{status} {data}")
    status, data = client.request("GET", "/api/health")
    check("带 token 的请求放行", status == 200, f"{status} {data}")


class _StubHandler(api_handler_module.ApiHandler):
    """只填 `_auth_ok` 要看的三个字段，不建 socket。

    `BaseHTTPRequestHandler.__init__` 一进来就开始读连接，所以这里绕过它。
    "空 token 一律拒"这条只有在这儿测得到 —— 真服务要起来就得整套换一个 ApiApp，
    而那条闸的意义恰恰是"忘了配 token 的时候不要变成免鉴权"。
    """

    def __init__(self, token, headers, path="/api/health"):
        self.server = types.SimpleNamespace(app=types.SimpleNamespace(token=token))
        self.headers = headers
        self.path = path


def scenario_auth_and_cors(client: Client) -> None:
    """token 与跨源这两道闸的边界（P23 里 P1 那一档）。

    下面每一条都是"改回宽松版照样全绿"的性质，所以逐条钉住：
      ① 空 token 以前等于整个 /api 免鉴权；
      ② `==` 比 token 有逐字节时间差，同机进程可据此把令牌猜出来；
      ③ `?token=` 以前对每个 /api 都认，而查询串会留在访问日志和浏览器历史里；
      ④ `Access-Control-Allow-Origin` 以前无条件写 `*`，任意公网页面都能来读响应体。
    """
    section("【鉴权与跨源】token 与 CORS 的边界")
    dev_origin = "http://127.0.0.1:5173"

    def raw(path, headers=None, query=None):
        """绕过 Client 自己发：那条通道 header 和查询串是绑在一起加的。"""
        url = client.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(safe_url(url), headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers)

    auth = {"X-Auth-Token": client.token}
    status, _ = raw("/api/health", auth)
    check("只带 X-Auth-Token 就够（界面不再需要往查询串塞 token）",
          status == 200, str(status))
    status, _ = raw("/api/health", query={"token": client.token})
    check("普通接口不再认查询串 token（401）", status == 401, str(status))
    status, _ = raw("/api/health", {"X-Auth-Token": client.token + "x"})
    check("token 差一个字符就拒（401）", status == 401, str(status))
    status, _ = raw("/api/media", query={"token": client.token})
    check("/api/media 仍认查询串 token（<img>/<video> 带不了 header）",
          status == 400, f"{status}（400 = 过了鉴权、只差 path 参数）")
    status, _ = raw("/api/media", query={"token": "wrong-one"})
    check("/api/media 的查询串 token 错了照样 401", status == 401, str(status))
    status, sse_headers = raw("/api/events", {"Origin": dev_origin},
                              {"token": client.token})
    check("/api/events 仍认查询串 token（EventSource 同理）", status == 200, str(status))
    # 这条以前是真坏的：SSE 自己发头，不走 _send，于是跨源时没有 ACAO，
    # Chromium 把整条流拒掉 —— 开发态表现为"日志页永远空白，其它一切正常"。
    check("SSE 响应带环回来源的 CORS 头（开发态日志不再被整条拒掉）",
          sse_headers.get("Access-Control-Allow-Origin") == dev_origin
          and sse_headers.get("Vary") == "Origin", str(sse_headers))

    check("空 token 一律拒，连查询串白名单也不放（以前是直接放行）",
          not _StubHandler("", {"X-Auth-Token": ""})._auth_ok(allow_query=True))
    check("header 命中即放行", _StubHandler("tk", {"X-Auth-Token": "tk"})._auth_ok())
    check("非白名单路径不认查询串",
          not _StubHandler("tk", {}, "/api/records?token=tk")._auth_ok())
    check("白名单路径认查询串",
          _StubHandler("tk", {}, "/api/media?token=tk")._auth_ok(allow_query=True))
    try:
        ascii_ok = not _StubHandler("tk", {"X-Auth-Token": "令牌"})._auth_ok()
        crashed = ""
    except Exception as exc:  # noqa: BLE001 - 这条要钉的就是"不许抛"
        ascii_ok, crashed = False, repr(exc)
    check("header 里带非 ASCII 不会把校验打成异常（比较前先编码成 bytes）",
          ascii_ok, crashed)
    check("token 比较落在常量时间的 hmac.compare_digest，且两处都走它",
          "compare_digest" in inspect.getsource(api_handler_module._same_token)
          and inspect.getsource(api_handler_module.ApiHandler._auth_ok)
          .count("_same_token") == 2)

    # 空 token 的第二道闸：不让内核带着"免鉴权"的默认值起来
    for label, argv, stdin_text in (
            ("不带 --token", ["--port", "0"], ""),
            ("带一个空的 --token", ["--port", "0", "--token", ""], ""),
            ("要求从 stdin 读但 stdin 是空的", ["--port", "0", "--token-stdin"], "")):
        stderr = io.StringIO()
        code = None
        try:
            with contextlib.redirect_stderr(stderr), _stdin(stdin_text):
                server_main(argv)
        except SystemExit as exc:
            code = exc.code
        check(f"{label} 时内核拒绝启动（退出码 2）", code == 2, str(code))
        check("拒绝时把原因说清楚了（要带 --token）",
              "--token" in stderr.getvalue(), stderr.getvalue()[-160:])

    # 没写 --token-stdin 就不许碰 stdin：老脚本里那些 `main(["--port", "0"])`
    # 要是被改成"缺 token 就顺手读一行"，会在别人的管道上挂住。
    # 这里把 ApiApp 换成只记参数的桩 —— 真起来就得等退出信号，测不到终点。
    reads, handed, seen = [], {}, []

    class _StopHere(Exception):
        pass

    class _StubApiApp:
        def __init__(self, **kwargs):
            handed.update(kwargs)
            raise _StopHere()

    real_api_app, real_helper = server_module.ApiApp, server_module._token_from_stdin
    try:
        server_module.ApiApp = _StubApiApp
        server_module._token_from_stdin = lambda: (reads.append("stdin"), "from-stdin")[1]
        for argv in (["--port", "0", "--token", "argv-token"],
                     ["--port", "0", "--token-stdin"]):
            reads.clear()
            handed.clear()
            try:
                with _stdin("不该被读\n"):
                    server_main(argv)
            except _StopHere:
                pass
            seen.append((list(reads), handed.get("token")))
        check("只给 --token 时不读 stdin（令牌从命令行走，管道不会挂住启动）",
              seen[0] == ([], "argv-token"), str(seen[0]))
        check("给了 --token-stdin 就把读到的那一行交给内核鉴权",
              seen[1] == (["stdin"], "from-stdin"), str(seen[1]))
    finally:
        server_module.ApiApp, server_module._token_from_stdin = real_api_app, real_helper

    # 令牌的正路：外壳用管道喂一行，argv 里一个字都不留。
    # `tasklist /v`、WMI、资源监视器都能枚举同机进程的命令行，而这份令牌背后
    # 是能读明文会话 cookie 的配置库 —— 所以这里钉的是"读法"而不只是"写法"。
    with _stdin("  a1b2c3d4  \n"):
        from_stdin = _token_from_stdin()
    check("--token-stdin 读到的就是那一行（首尾空白去掉、换行不留）",
          from_stdin == "a1b2c3d4", repr(from_stdin))
    with _stdin(""):
        at_eof = _token_from_stdin()
    check("stdin 里没有令牌时回空串，由启动那道闸拒掉（不是挂住也不是抛）",
          at_eof == "", repr(at_eof))
    # 打包态是 --noconsole 冻结的 exe，PyInstaller 可能把 sys.stdin 置成 None。
    # 真管道 + sys.stdin=None 跑子进程，才算测到了 os.fdopen(0) 那条退路。
    probe = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.stdin = None;"
         "from app.server import _token_from_stdin;"
         "sys.stdout.write(_token_from_stdin())"],
        input="fd0-token-line\n", capture_output=True, text=True, errors="replace",
        cwd=str(Path(__file__).resolve().parents[3]), timeout=60,
    )
    check("sys.stdin 被置成 None 也能从裸 fd 0 读到令牌（打包态那条退路）",
          probe.stdout == "fd0-token-line", f"{probe.stdout!r} {probe.stderr[-200:]}")

    status, headers = raw("/api/health", {**auth, "Origin": dev_origin})
    check("环回来源被回显（开发界面的跨源请求）",
          headers.get("Access-Control-Allow-Origin") == dev_origin, str(headers))
    check("同时带 Vary: Origin（不然缓存会把响应串给别的来源）",
          headers.get("Vary") == "Origin", str(headers))
    status, headers = raw("/api/health", {**auth, "Origin": "http://localhost:3000"})
    check("环回按端口放开：vite 换端口/改用 localhost 不该把界面挡死",
          headers.get("Access-Control-Allow-Origin") == "http://localhost:3000",
          str(headers))
    for bad in ("https://evil.example", "null", "http://evil.127.0.0.1.example"):
        status, headers = raw("/api/health", {**auth, "Origin": bad})
        check(f"来源 {bad} 拿不到 CORS 头",
              "Access-Control-Allow-Origin" not in headers, str(headers))
    check("整个 /api 不再有任何一处把 ACAO 写成 *",
          inspect.getsource(api_handler_module).count(
              "Access-Control-Allow-Origin") == 1)

    def preflight(origin):
        req = urllib.request.Request(client.base + "/api/health", method="OPTIONS",
                                     headers={"Origin": origin})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers)

    status, headers = preflight(dev_origin)
    check("预检：环回来源回显，并允许带 X-Auth-Token",
          status == 204
          and headers.get("Access-Control-Allow-Origin") == dev_origin
          and "X-Auth-Token" in (headers.get("Access-Control-Allow-Headers") or ""),
          f"{status} {headers}")
    status, headers = preflight("https://evil.example")
    check("预检：非环回来源同样不给 ACAO",
          "Access-Control-Allow-Origin" not in headers, str(headers))


def scenario_settings(client: Client) -> None:
    section("【2】设置读写与校验")
    _, before = client.request("GET", "/api/settings")
    all_items = [i for g in before["groups"] for i in g["items"]]
    check("设置项读出来了", len(all_items) >= 20, str(len(all_items)))

    target = next((i for i in all_items if i["type"] == "integer"), None)
    if target:
        key, old = target["key"], target["value"]
        status, data = client.request("POST", "/api/settings",
                                      {"key": key, "value": old})
        check(f"改数字型设置 {key}", status == 200 and data.get("ok"), str(data)[:120])
        client.request("POST", "/api/settings", {"key": key, "value": old})

    status, data = client.request("POST", "/api/settings",
                                  {"key": "thread_count", "value": 6})
    check("改 thread_count", status == 200 and data.get("value") == 6, str(data)[:120])

    status, data = client.request("POST", "/api/settings",
                                  {"key": "thread_count", "value": 9999})
    check("超范围被拒绝", status == 200 and data.get("ok") is False, str(data)[:120])

    status, data = client.request("POST", "/api/settings",
                                  {"key": "不存在的键", "value": 1})
    check("未知键被拒绝", data.get("ok") is False, str(data)[:120])


def scenario_name_rule(client: Client) -> None:
    section("【3】文件名规则")
    _, data = client.request("GET", "/api/name-rule")
    items = {i["key"]: i for i in data["items"]}
    check("规则项齐全", len(items) >= 4, str(list(items)))
    check("有预览样例", bool(items.get("video_name", {}).get("preview")),
          str(items.get("video_name")))
    check("占位符列表非空", len(data.get("placeholders", [])) > 0)

    status, data = client.request("POST", "/api/name-rule",
                                  {"key": "video_name", "value": "%authorName_%desc"})
    check("缺唯一占位符时给警告", status == 200 and bool(data.get("warning")),
          str(data)[:160])

    status, data = client.request("POST", "/api/name-rule",
                                  {"key": "video_name", "value": "固定名字"})
    check("无占位符被硬拒绝", status == 200 and data.get("ok") is False, str(data)[:160])

    status, data = client.request("POST", "/api/name-rule",
                                  {"key": "video_name", "value": "%authorName_%desc_%id"})
    check("合法模板保存成功", status == 200 and data.get("ok") is True, str(data)[:160])

    status, data = client.request("POST", "/api/name-rule",
                                  {"key": "avatar_name", "value": "avatar"})
    check("头像允许固定名（目录内天然唯一）", data.get("ok") is True, str(data)[:160])


def scenario_list(client: Client) -> None:
    section("【4】下载清单")
    _, data = client.request("POST", "/api/list", {
        "items": ["3.45 abc:/ 测试分享文案 https://v.douyin.com/test1/ 复制此链接",
                  "https://v.douyin.com/test2/",
                  "https://v.douyin.com/test1/"],
        "list_type": "home",
    })
    check("批量导入（去重后 2 条）", data.get("added") == 2, str(data)[:200])
    rows = data["rows"]
    check("粘贴的分享文案被提取成链接",
          any("v.douyin.com/test1" in r["url"] and "测试分享文案" not in r["url"]
              for r in rows), str([r["url"] for r in rows]))

    item = next(r for r in rows if "test1" in r["url"])
    _, data = client.request("POST", f"/api/list/{item['id']}",
                             {"remark": "备注测试", "enabled": False})
    check("改备注/禁用", data.get("ok") is True)
    updated = next(r for r in data["rows"] if r["id"] == item["id"])
    check("备注已生效", updated["remark"] == "备注测试", str(updated))
    check("禁用已生效", updated["enabled"] == 0, str(updated["enabled"]))

    _, first = client.request("GET", "/api/list")
    before = [r["id"] for r in first["rows"]]
    _, data = client.request("POST", "/api/list/move", {"id": before[0], "step": 1})
    after = [r["id"] for r in data["rows"]]
    check("下移改变了顺序", after.index(before[0]) == 1, f"{before} -> {after}")

    _, data = client.request("DELETE", f"/api/list/{item['id']}")
    check("删除生效", all(r["id"] != item["id"] for r in data["rows"]))


def scenario_misc(client: Client, app: ApiApp) -> None:
    section("【6】日志、鉴权与其它")
    _, data = client.request("GET", "/api/logs")
    check("能列出日志文件", isinstance(data.get("rows"), list), str(data)[:160])
    if data.get("rows"):
        name = data["rows"][0]["name"]
        _, detail = client.request("GET", f"/api/logs/{name}")
        check("能读取日志内容", detail.get("ok") is True and "lines" in detail,
              str(detail)[:160])

    _, data = client.request("GET", "/api/nonexistent")
    check("未知接口 404", data.get("ok") is False, f"{data}")
    status, _ = client.request("HEAD", "/api/health")
    check("HEAD 走鉴权/路由且回 200", status == 200, str(status))
    status, _ = client.request("HEAD", "/api/nonexistent")
    check("HEAD 未知接口回 404（不再无条件 200）", status == 404, str(status))
    status, _ = client.request("HEAD", "/api/events")
    check("HEAD 不支持事件流（405）", status == 405, str(status))
    original_health = app.health
    app.health = lambda: (_ for _ in ()).throw(RuntimeError("INTERNAL-SECRET"))
    try:
        status, data = client.request("GET", "/api/health")
    finally:
        app.health = original_health
    check("内部异常回 500 且不回显内部文本",
          status == 500 and data.get("ok") is False
          and "INTERNAL-SECRET" not in str(data)
          and "请求号" in str(data.get("error", "")),
          f"{status} {data}")
    gate = threading.Event()
    called = []
    try:
        app.executor.submit(gate.wait, 5)
        timeout_result = app.in_kernel_thread(lambda: called.append(1), timeout=0.05)
    finally:
        gate.set()
    time.sleep(0.1)
    check("排队超时后过期操作不会稍后悄悄执行",
          isinstance(timeout_result, dict) and timeout_result.get("ok") is False
          and not called, f"{timeout_result} {called}")
    ask_result = []
    ask_thread = threading.Thread(
        target=lambda: ask_result.append(
            app.ask_channel.ask("测试提问", timeout=5, token=app.runtime.token)
        ),
        daemon=True,
    )
    ask_thread.start()
    for _ in range(100):
        if app.ask_channel._pending:
            break
        time.sleep(0.01)
    app.runner.cancel()
    ask_thread.join(2.0)
    check("取消任务会打断等待中的 ask", not ask_thread.is_alive() and ask_result == [""],
          f"alive={ask_thread.is_alive()} result={ask_result}")
    app.runtime.token.reset()

    _, data = client.request("GET", "/api/authors")
    check("作者档案接口可用", isinstance(data.get("rows"), list), str(data)[:160])

    status, body = client.request("GET", "/__browser_view", token=False, raw=True)
    check("浏览器视图占位页免 token 可访问", status == 200 and "浏览器视图" in body,
          f"{status} {body[:60]}")

    # 外壳（Electron）的日志要能落到内核日志里，否则界面日志页看不到它们
    before_id = app.bus.recent()[-1]["id"] if app.bus.recent() else 0
    _, data = client.request("POST", "/api/system/note",
                             {"message": "已拦截外部协议跳转：douyin://x", "level": "warn"})
    check("外壳消息可以写进内核日志", data.get("ok") is True, str(data)[:160])
    latest = app.bus.recent()[-1] if app.bus.recent() else {}
    check("外壳消息以 log 事件广播出去",
          latest.get("kind") == "log" and "[外壳]" in str(latest.get("message", "")),
          str(latest)[:160])
    check("外壳消息确实产生了新事件", int(latest.get("id", 0)) > before_id)
    _, data = client.request("POST", "/api/system/note", {"message": "   "})
    check("空消息被拒绝", data.get("ok") is False, str(data)[:160])

    # P2 数据层：下载记录与任务历史
    _, data = client.request("GET", "/api/records")
    check("下载记录接口可用", isinstance(data.get("rows"), list), str(data)[:160])
    _, data = client.request("GET", "/api/runs")
    check("任务历史接口可用", isinstance(data.get("rows"), list), str(data)[:160])
    _, data = client.request("POST", "/api/records/clear")
    check("可以清空下载记录", data.get("ok") is True, str(data)[:160])

    # 媒体库：按类型筛。参数是**一组**类型（界面上「图片」一档要同时盖
    # image_album 与 image），白名单外的值丢掉、一个不剩就等于不筛；
    # 页面靠回显的 media_type 才能在翻页后保住选中的档。
    for aweme_id, kind in (("API-MT-1", "video"), ("API-MT-2", "image_album"),
                           ("API-MT-3", "music")):
        app.db.add_download_record(aweme_id=aweme_id, media_type=kind,
                                   file_path=f"video/x/{aweme_id}.bin")
    _, data = client.request("GET", "/api/records?media_type=image_album,image")
    check("按一组类型筛只出那一档",
          [r.get("aweme_id") for r in data.get("rows", [])] == ["API-MT-2"],
          str(data)[:200])
    check("选中的类型档回显给界面（翻页不丢）",
          data.get("media_type") == "image_album,image", repr(data.get("media_type")))
    check("筛选后 count 跟着变",
          data.get("count") == 1, str(data.get("count")))
    _, data = client.request("GET", "/api/records?media_type=exe,%20/")
    check("非法类型回落成不筛（不报错、也不是空表）",
          data.get("media_type") == "" and len(data.get("rows", [])) == 3,
          str(data)[:200])
    _, data = client.request("GET", "/api/records/filters")
    check("类型总览是全库计数，不跟着筛走",
          data.get("types", {}).get("video") == 1
          and data.get("types", {}).get("image_album") == 1
          and data.get("types", {}).get("music") == 1, str(data)[:200])
    client.request("POST", "/api/records/clear")


def scenario_path_guard(client: Client, app: ApiApp, tmp: Path) -> None:
    """三条读接口的路径护栏：越界一律拒绝，兄弟目录不能靠字符串前缀蒙混过关。

    回归的是「字符串前缀当包含判断」：`C:\\...\\Log` 是 `C:\\...\\Log_evil` 的
    字符串前缀，旧写法于是把 Log 的兄弟目录当成了自家文件。静态、媒体、日志
    三处共用 `app/api/app.py::_within()`，这里既测判断本身，也测两条真接口——
    媒体的 DATA_ROOT 与日志的运行日志路径都临时指到临时目录，不碰真实数据。
    """
    section("【路径护栏】越界读一律拒绝")

    guard = tmp / "guard"
    root = guard / "root"
    (root / "ok").mkdir(parents=True)
    (root / "ok" / "fine.mp4").write_bytes(b"fine")
    evil = guard / "root_evil"
    evil.mkdir(parents=True)
    (evil / "secret.txt").write_text("top secret", encoding="utf-8")

    check("_within 认根内的文件", api_app_module._within(root / "ok" / "fine.mp4", root))
    check("_within 拒绝字符串前缀相同的兄弟目录",
          not api_app_module._within(evil / "secret.txt", root))

    # 媒体接口与业务层各持一份 DATA_ROOT 引用，测试期间一起临时指到 root
    old_data_root = api_app_module.DATA_ROOT
    old_handler_data_root = api_handler_module.DATA_ROOT
    api_app_module.DATA_ROOT = root
    api_handler_module.DATA_ROOT = root
    # 根是临时改指的，缓存里那份名单还按老根收着 —— 真实写入路径（设置接口）
    # 存完会自己作废，这里绕过它改了模块变量，就得自己补一声。
    app.invalidate_save_roots()
    old_save_dir = app.db.get_download_settings().get("save_dir")
    record_id = None
    try:
        status, data = client.request("GET", "/api/media?path=ok/fine.mp4")
        check("媒体接口能读数据根内的文件", status == 200, f"{status} {data}")
        status, data = client.request(
            "GET", "/api/media?path=..%2Froot_evil%2Fsecret.txt")
        check("媒体接口拒绝兄弟目录（403）", status == 403, f"{status} {data}")

        # 根以内不等于能读：数据根里除了作品还躺着 config\config.db（会话 cookie
        # 明文）与 Log\，所以媒体后缀白名单是这条接口的第二道闸，跟 _within 各管一头。
        (root / "config").mkdir(parents=True)
        (root / "config" / "config.db").write_text("CANARY-DB-BYTES", encoding="utf-8")
        status, data = client.request("GET", "/api/media?path=config/config.db")
        check("媒体接口拒绝非媒体文件（库文件在根以内也不给读）",
              status == 403 and "CANARY" not in str(data), f"{status} {data}")
        _, data = client.request(
            "POST", "/api/system/open-dir",
            {"path": str(root / "config" / "config.db"), "select": False})
        check("直接打开也拒绝非媒体（select=False 是真启动外部程序）",
              data.get("ok") is False, str(data)[:160])
        # 写入侧收口：这两个根由设置决定，盘根与程序/数据目录的上级都不许存。
        # 注意校验用的是 core.paths 里那份真 DATA_ROOT（上面临时改指的两份只影响
        # 接口自己），所以这里比的是改指之前的 old_data_root。
        anchor = str(Path(tmp).anchor)
        _, data = client.request("POST", "/api/settings/batch",
                                 {"items": {"save_dir": anchor}})
        check("保存位置不能设成盘根", data.get("ok") is False,
              f"{anchor} -> {str(data)[:160]}")
        _, data = client.request("POST", "/api/settings/batch",
                                 {"items": {"save_dir": str(old_data_root.parent)}})
        check("保存位置不能是数据根的上级", data.get("ok") is False,
              str(data)[:160])
        _, data = client.request("POST", "/api/settings/batch",
                                 {"items": {"save_dir": str(guard)}})
        check("普通目录照样存得下（白名单没把正当用法一起挡掉）",
              data.get("ok") is True, str(data)[:160])
        _, data = client.request("POST", "/api/settings/batch",
                                 {"items": {"log_dir": str(old_data_root)}})
        check("日志目录不能直接指向数据根", data.get("ok") is False,
              str(data)[:160])

        # ---- P15：媒体响应要能被浏览器复用。
        #      这条守的是一个**只在真机上量得出来**的回归：一律 `no-store` 时，
        #      媒体库每滚一行、每开一次预览都把同一个文件重读一遍（实测一轮来回
        #      94 次请求、19MB）。改成 ETag + 短 max-age 之后回滚过线 0KB。
        #      Client.request 不回头给响应头，所以这里直接拿 urllib 走一遍。
        def media(headers=None):
            url = (f"{client.base}/api/media?"
                   + urllib.parse.urlencode({"path": "ok/fine.mp4", "token": client.token}))
            req = urllib.request.Request(safe_url(url), headers=headers or {})
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    return resp.status, dict(resp.headers), resp.read()
            except urllib.error.HTTPError as exc:      # 304 也走这一路
                return exc.code, dict(exc.headers), exc.read()

        st, hd, body = media()
        check("媒体响应带 ETag，且不再一律 no-store",
              bool(hd.get("ETag")) and "no-store" not in (hd.get("Cache-Control") or "")
              and body == b"fine", f"{st} {hd} {body!r}")
        st, hd, body = media({"Range": "bytes=0-1"})
        check("缓存头没碰坏 Range（206 与 Content-Range 照旧）",
              st == 206 and hd.get("Content-Range") == "bytes 0-1/4" and body == b"fi",
              f"{st} {hd.get('Content-Range')} {body!r}")
        st, _, body = media({"If-None-Match": hd.get("ETag", "")})
        check("If-None-Match 命中回 304，一个字节都不重传",
              st == 304 and body == b"", f"{st} {body!r}")
        st, _, body = media({"If-None-Match": hd.get("ETag", ""), "Range": "bytes=2-3"})
        check("带 Range 的条件请求同样回 304（它问的是“这份变了吗”，不是“给我哪段”）",
              st == 304 and body == b"", f"{st} {body!r}")
        st, _, body = media({"If-None-Match": '"m0-0"'})
        check("ETag 对不上时照常回 200 全量（文件被覆盖过就得重取）",
              st == 200 and body == b"fine", f"{st} {body!r}")

        # save_dir 可以落在 DATA_ROOT 之外；预览接口和 file_exists 必须用同一套
        # 根目录，否则记录显示“文件在”，点开却被 403 拒绝。
        allowed = guard / "allowed"
        allowed_evil = guard / "allowed_evil"
        allowed.mkdir(parents=True)
        allowed_evil.mkdir(parents=True)
        allowed_file = allowed / "preview.mp4"
        allowed_file.write_bytes(b"preview")
        evil_file = allowed_evil / "secret.txt"
        evil_file.write_text("top secret", encoding="utf-8")

        app.db.save_download_settings(save_dir=str(allowed))
        # 绕过 HTTP 直接写库，就得自己把 _save_roots() 的缓存作废：真实入口
        # （/api/settings）在写完库里之后会调这一步，见 app/api/handler.py。
        app.invalidate_save_roots()
        record_id = app.db.add_download_record(
            aweme_id="PG-MEDIA-1",
            file_path=str(allowed_file),
            title="save_dir 预览",
        )
        _, records = client.request("GET", "/api/records")
        row = next((r for r in records.get("rows", [])
                    if r.get("aweme_id") == "PG-MEDIA-1"), {})
        check("save_dir 内的记录标记为文件存在", row.get("file_exists") is True,
              str(row)[:200])

        media_path = urllib.parse.urlencode({"path": str(allowed_file)})
        status, data = client.request("GET", f"/api/media?{media_path}")
        check("媒体接口能读 save_dir 内的文件", status == 200, f"{status} {data}")

        media_path = urllib.parse.urlencode({"path": str(evil_file)})
        status, data = client.request("GET", f"/api/media?{media_path}")
        check("媒体接口仍拒绝 save_dir 的兄弟目录（403）",
              status == 403, f"{status} {data}")
    finally:
        app.db.save_download_settings(save_dir=old_save_dir)
        if record_id is not None:
            app.db.delete_download_record(record_id)
        api_app_module.DATA_ROOT = old_data_root
        api_handler_module.DATA_ROOT = old_handler_data_root
        app.invalidate_save_roots()

    # 打开目录接口：这是唯一会**启动外部程序**的接口（select=False 时用系统
    # 默认程序打开文件），同样必须拒绝数据根以外的路径。只测拒绝那一路 ——
    # 接受那一路会真的调 os.startfile 弹出资源管理器窗口。
    api_app_module.DATA_ROOT = root
    api_handler_module.DATA_ROOT = root
    app.invalidate_save_roots()
    try:
        _, data = client.request(
            "POST", "/api/system/open-dir",
            {"path": str(evil / "secret.txt"), "select": False})
        check("打开目录拒绝数据根以外的绝对路径", data.get("ok") is False,
              str(data)[:160])
        _, data = client.request(
            "POST", "/api/system/open-dir",
            {"path": "../root_evil/secret.txt", "select": False})
        check("打开目录拒绝相对路径穿越", data.get("ok") is False, str(data)[:160])
        # 数据根内的路径必须仍然放行（这里只验判定，不真去打开）
        check("打开目录放行数据根内的路径",
              any(api_app_module._within(root / "ok", r) for r in app._open_roots()),
              str(app._open_roots()))
    finally:
        api_app_module.DATA_ROOT = old_data_root
        api_handler_module.DATA_ROOT = old_handler_data_root
        app.invalidate_save_roots()

    # 日志接口：把运行日志指到临时目录，免得在真实日志目录旁边造兄弟目录
    real_log_path = app.runtime.log.path
    logs = guard / "logs"
    logs.mkdir(parents=True)
    (logs / "app.log").write_text("hello log", encoding="utf-8")
    (logs / "many.log").write_text(
        "\n".join(f"line-{i}" for i in range(10)), encoding="utf-8")
    (logs / "config.db").write_text("CANARY-DB-BYTES", encoding="utf-8")
    logs_evil = guard / "logs_evil"
    logs_evil.mkdir(parents=True)
    (logs_evil / "secret.log").write_text("top secret log", encoding="utf-8")
    app.runtime.log.path = logs / "app.log"
    try:
        status, data = client.request("GET", "/api/logs/app.log")
        check("日志接口能读日志目录内的文件",
              status == 200 and data.get("ok") is True
              and "hello log" in "".join(data.get("lines", [])), f"{status} {data}")
        status, data = client.request(
            "GET", "/api/logs/..%2Flogs_evil%2Fsecret.log")
        check("日志接口拒绝兄弟目录",
              status == 200 and data.get("ok") is False, f"{status} {data}")
        status, data = client.request("GET", "/api/logs/config.db")
        check("日志接口拒绝日志目录里的非 .log 文件（如 config.db）",
              data.get("ok") is False, f"{status} {data}")
        status, data = client.request("GET", "/api/logs/many.log?tail=3")
        check("日志接口尊重 tail 参数",
              data.get("ok") is True and data.get("lines") == ["line-7", "line-8", "line-9"],
              f"{status} {data}")
    finally:
        app.runtime.log.path = real_log_path
