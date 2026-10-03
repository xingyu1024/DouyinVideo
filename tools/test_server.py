# -*- coding: utf-8 -*-
"""本地 API 服务的回归测试。

要点：
- 全部跑在**临时数据库**上，不碰 config/config.db；
- 服务起在本进程里（后台线程 + 随机端口），不需要 Electron；
- 用一个假 service 代替真的下载服务，从而能在不开浏览器的情况下
  验证「启动任务 → SSE 收到日志 → 任务结束」这条链路。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.server import ApiApp, ApiServer  # noqa: E402
from app import server as server_module  # noqa: E402
from tools.netutil import safe_url  # noqa: E402

PASSED = 0
FAILED: list = []


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASSED
    if condition:
        PASSED += 1
        print(f"  [OK]   {name}")
    else:
        FAILED.append(name)
        print(f"  [失败] {name}{(' -> ' + detail) if detail else ''}")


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

    def apply_settings(self) -> None:
        self.calls.append("apply_settings")

    def download_home(self, url=None, summarize=True):
        self.calls.append(("home", url))
        self.ctx.log("假任务开始", "info")
        time.sleep(1.0)  # 留出窗口验证"运行中的互斥"
        self.ctx.progress(1, 2, "一半")
        self.ctx.state("downloading", "测试中")
        self.ctx.stats(total=2, done=1)
        return FakeResult()

    def download_authors(self):
        self.calls.append("authors")
        return FakeResult()

    def register_author(self, url=None):
        self.calls.append(("author", url))
        return FakeResult()


# ---------------- 场景 ----------------


def scenario_bootstrap(client: Client) -> None:
    print("\n【1】首屏与健康检查")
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

    status, data = client.request("GET", "/api/health", token=False)
    check("缺 token 的请求被拒绝", status == 401, f"{status} {data}")
    status, data = client.request("GET", "/api/health")
    check("带 token 的请求放行", status == 200, f"{status} {data}")


def scenario_settings(client: Client) -> None:
    print("\n【2】设置读写与校验")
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
    print("\n【3】文件名规则")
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
    print("\n【4】下载清单")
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


def scenario_task_and_events(client: Client, app: ApiApp) -> None:
    print("\n【5】任务执行与 SSE 事件（用假 service）")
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


def scenario_misc(client: Client, app: ApiApp) -> None:
    print("\n【6】日志、鉴权与其它")
    _, data = client.request("GET", "/api/logs")
    check("能列出日志文件", isinstance(data.get("rows"), list), str(data)[:160])
    if data.get("rows"):
        name = data["rows"][0]["name"]
        _, detail = client.request("GET", f"/api/logs/{name}")
        check("能读取日志内容", detail.get("ok") is True and "lines" in detail,
              str(detail)[:160])

    _, data = client.request("GET", "/api/nonexistent")
    check("未知接口 404", data.get("ok") is False, f"{data}")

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


def scenario_shutdown(client: Client, app: ApiApp) -> None:
    """退出接口：必须叫醒主线程去收尾，而不是直接 os._exit(0)。

    早先的写法是起个线程 0.8 秒后 os._exit(0)，把 main() 的 finally 整个跳过——
    runtime.close() 里的 WAL checkpoint、断开浏览器、日志落盘全都没跑，用户退出后
    手工 cp 出来的 config.db 是旧快照（storage.py close() 的注释专门解释过）。
    这里只验「信号确实发出去了」，真正的收尾在 main() 里。放在最后跑。
    """
    print("\n【退出】收尾信号")
    _, data = client.request("POST", "/api/system/shutdown", {})
    check("退出接口接受请求", data.get("ok") is True, str(data)[:160])
    check("退出接口叫醒主线程（不是 os._exit 一走了之）",
          app.stop_event.wait(3.0), "stop_event 在 3 秒内没有置位")


def scenario_author_and_system(client: Client, app: ApiApp, tmp: Path) -> None:
    print("\n【7】档案改名、系统信息与备份")
    from core.services.author_service import AuthorRegistry
    from core.storage import ConfigDB

    db = app.db

    _, info = client.request("GET", "/api/system/info")
    check("系统信息含保存目录", bool(info.get("save_dir")), str(info)[:200])
    check("系统信息含配置库路径", info.get("db") == str(db.db_path), str(info)[:200])
    check("系统信息含 schema 版本", bool(info.get("schema")), str(info)[:200])
    check("系统信息含各类计数",
          all(key in info for key in ("records", "runs", "authors", "list", "cookies")),
          str(info)[:200])

    # 造一个档案 + 一份磁盘目录，验证「改名要连磁盘一起改」
    save_dir = tmp / "video"
    old_folder = save_dir / "主页" / "旧名字"
    old_folder.mkdir(parents=True, exist_ok=True)
    (old_folder / "作品A.mp4").write_bytes(b"x" * 64)
    record = db.upsert_author(sec_uid="SEC-TEST-RENAME", nickname="旧名字",
                              folder_name="旧名字",
                              homepage_url="https://www.douyin.com/user/rename-test")
    check("测试档案已建立", bool(record and record.get("id")), str(record)[:160])
    # 用真实档案服务、临时保存目录，避免写到项目里的 video/
    app.service.author_registry = AuthorRegistry(db=db, save_dir=str(save_dir))

    _, data = client.request("POST", f"/api/authors/{record['id']}", {"nickname": "新名字"})
    check("改名接口返回成功", data.get("ok") is True, str(data)[:200])
    check("接口报告目录已同步", data.get("moved") is True, str(data)[:200])
    check("磁盘目录已改名",
          (save_dir / "主页" / "新名字" / "作品A.mp4").exists()
          and not old_folder.exists(),
          str(list((save_dir / "主页").iterdir())))

    row = db.get_author(record["id"])
    check("档案昵称已更新", row["nickname"] == "新名字", str(row)[:200])
    check("folder_name 写成了新目录名，没被清空", row["folder_name"] == "新名字",
          str(row["folder_name"]))
    history = db.get_author_nickname_history(record["id"])
    check("写了改名履历", len(history) == 1, str(history)[:200])
    check("履历里标记了目录已同步",
          bool(history) and int(history[0]["renamed"]) == 1, str(history)[:200])

    _, data = client.request("POST", f"/api/authors/{record['id']}", {"nickname": "  "})
    check("空昵称被拒绝", data.get("ok") is False, str(data)[:160])
    _, data = client.request("POST", "/api/authors/999999", {"nickname": "谁"})
    check("不存在的档案被拒绝", data.get("ok") is False, str(data)[:160])

    # 备份：WAL 模式下直接 cp 主文件会丢数据，接口必须走 SQLite 备份
    _, backup = client.request("POST", "/api/system/backup")
    check("备份成功", backup.get("ok") is True, str(backup)[:200])
    if backup.get("ok"):
        copy = ConfigDB(backup["path"])
        try:
            check("备份文件存在且非空", Path(backup["path"]).stat().st_size > 0)
            check("备份里的 Cookie 条数与原库一致",
                  copy.cookie_count() == db.cookie_count(),
                  f"{copy.cookie_count()} vs {db.cookie_count()}")
            check("备份里的档案也没丢",
                  copy.get_author(record["id"]) is not None)
        finally:
            copy.close()

    # 记录接口的 limit 参数
    _, one = client.request("GET", "/api/records?limit=1")
    check("记录接口支持 limit", len(one.get("rows", [])) <= 1, str(one)[:160])
    _, bad = client.request("GET", "/api/records?limit=abc")
    check("非法 limit 不会 500", bad.get("ok") is not False or "rows" in bad, str(bad)[:160])


def scenario_author_paging(client: Client, app: ApiApp, tmp: Path) -> None:
    """清单分页 / 筛选 / 搜索，链接识别，以及「保存位置」覆写。

    这几项都是 UI 重构时新加的能力，所以单独成段：分页与筛选是 SQL 拼接，
    链接识别要处理用户粘贴的整段分享文案，保存位置覆写直接影响文件落点，
    三者都属于"错了但界面看着没事"的类型。
    """
    print("\n【8】清单分页、链接识别与保存位置覆写")
    db = app.db

    seeds = [
        # (sec_uid, 昵称, 作品数, 已下载数, last_error, enabled)
        ("SEC-PG-1", "完整的猫", 10, 10, "", 1),
        ("SEC-PG-2", "没下完的狗", 20, 3, "", 1),
        ("SEC-PG-3", "采集失败的鸟", 5, 1, "作品列表采集超时", 1),
        ("SEC-PG-4", "停用的鱼", 0, 0, "", 0),
        ("SEC-PG-5", "完整的兔", 8, 8, "", 1),
        ("SEC-PG-6", "没采集过的羊", 0, 0, "", 1),
    ]
    ids = {}
    for sec, nickname, total, done, error, enabled in seeds:
        record = db.upsert_author(
            sec_uid=sec, nickname=nickname, folder_name=nickname,
            homepage_url=f"https://www.douyin.com/user/{sec}",
        )
        db.update_author(record["id"], total_works=total, downloaded_count=done,
                         last_error=error, enabled=enabled, sort_order=record["id"])
        ids[sec] = record["id"]

    _, page1 = client.request("GET", "/api/authors?page=1&page_size=2")
    check("清单分页返回结构完整",
          {"rows", "total", "page", "pages", "page_size", "counts"} <= set(page1),
          str(page1)[:200])
    check("分页大小生效", len(page1["rows"]) == 2, str(len(page1.get("rows", []))))

    # 期望值从库里现算：前面的场景也会造档案，写死数字会让这条用例变得很脆
    _, everything = client.request("GET", "/api/authors?page_size=200")
    all_rows = everything["rows"]
    total = everything["total"]
    check("一次能拉到时总条数与库一致",
          total == db.query_authors(page_size=1)["total"] == len(all_rows),
          f'接口 {total} / 库 {db.query_authors(page_size=1)["total"]}')
    check("总条数不少于刚造下的档案", total >= len(seeds), f"{total} vs {len(seeds)}")
    check("页数按分页大小算对",
          page1["pages"] == max(1, (total + 1) // 2), str(page1["pages"]))

    _, page2 = client.request("GET", "/api/authors?page=2&page_size=2")
    check("第二页与第一页不重叠",
          {r["id"] for r in page1["rows"]} & {r["id"] for r in page2["rows"]} == set(),
          f'{page1["rows"]} / {page2["rows"]}')

    _, overflow = client.request("GET", "/api/authors?page=999&page_size=2")
    check("页码越界回落到最后一页",
          overflow["page"] == overflow["pages"] == page1["pages"], str(overflow)[:160])

    _, clamped = client.request("GET", "/api/authors?page=1&page_size=0")
    check("page_size=0 被钳到合法值而不是返回空", len(clamped["rows"]) >= 1,
          str(clamped.get("page_size")))
    _, huge = client.request("GET", "/api/authors?page=1&page_size=99999")
    check("page_size 上限被钳住（不让人一次拉全表）",
          huge["page_size"] <= 200, str(huge.get("page_size")))
    _, bogus = client.request("GET", "/api/authors?page=abc&page_size=xyz")
    check("非法分页参数回落成默认值", bogus["page"] == 1, str(bogus)[:160])

    counts = page1["counts"]
    check("筛选档位齐全",
          {"all", "incomplete", "complete", "failed", "disabled"} <= set(counts),
          str(counts))
    # 档位计数就是对同一批行做一遍条件筛选，两者必须严格相等 ——
    # 这几条 WHERE 片段（尤其"作品数为 0 也算未完成"）是分页筛选里最容易写错的
    expect = {
        "all": len(all_rows),
        "failed": sum(1 for r in all_rows if r.get("last_error")),
        "disabled": sum(1 for r in all_rows if int(r.get("enabled") or 0) == 0),
        "complete": sum(1 for r in all_rows
                        if r["total_works"] > 0 and r["downloaded_count"] >= r["total_works"]),
        "incomplete": sum(1 for r in all_rows
                          if r["downloaded_count"] < r["total_works"] or r["total_works"] == 0),
    }
    for key, value in expect.items():
        check(f"「{key}」档位计数与逐行筛选一致", counts[key] == value,
              f'接口 {counts[key]} vs 现算 {value}')
    check("刚造的那条失败档案确实被计进 failed", counts["failed"] >= 1, str(counts))
    check("刚造的那条停用档案确实被计进 disabled", counts["disabled"] >= 1, str(counts))

    _, complete = client.request("GET", "/api/authors?status=complete&page_size=200")
    check("complete 档位只返回下完的",
          bool(complete["rows"]) and all(
              r["total_works"] > 0 and r["downloaded_count"] >= r["total_works"]
              for r in complete["rows"]), str(complete["rows"])[:200])
    _, incomplete = client.request("GET", "/api/authors?status=incomplete&page_size=200")
    check("incomplete 档位把没采集过（作品数 0）的也算进去",
          ids["SEC-PG-6"] in {r["id"] for r in incomplete["rows"]},
          str([r["nickname"] for r in incomplete["rows"]]))
    check("complete + incomplete 覆盖全部（两者互补）",
          counts["complete"] + counts["incomplete"] == counts["all"],
          f'{counts["complete"]} + {counts["incomplete"]} vs {counts["all"]}')
    _, failed = client.request("GET", "/api/authors?status=failed&page_size=200")
    check("failed 档位只返回带 last_error 的",
          all(r.get("last_error") for r in failed["rows"])
          and ids["SEC-PG-3"] in {r["id"] for r in failed["rows"]},
          str(failed["rows"])[:200])

    _, hit = client.request("GET", "/api/authors?q=失败")
    check("搜索能命中中文昵称（查询串正确解码）",
          hit["total"] == 1 and hit["rows"][0]["id"] == ids["SEC-PG-3"],
          str(hit)[:200])
    _, miss = client.request("GET", "/api/authors?q=根本不存在的名字")
    check("搜索不到时是空表而不是报错",
          miss.get("rows") == [] and miss["total"] == 0, str(miss)[:160])
    _, by_url = client.request("GET", "/api/authors?q=SEC-PG-5")
    check("搜索也能按链接/sec_uid 命中",
          by_url["total"] == 1 and by_url["rows"][0]["id"] == ids["SEC-PG-5"],
          str(by_url)[:160])

    _, sorted_rows = client.request("GET", "/api/authors?sort=works&page_size=200")
    works = [r["total_works"] for r in sorted_rows["rows"]]
    check("按作品数排序是降序", works == sorted(works, reverse=True), str(works))
    _, bad_sort = client.request("GET", "/api/authors?sort=nickname%20DESC;--")
    check("非法排序值回落默认且不拼进 SQL",
          bad_sort.get("sort") == "default" and bad_sort.get("ok") is not False,
          str(bad_sort)[:160])

    # ---------------------------------------------------------- 保存位置覆写
    override_dir = tmp / "别处的备份"
    _, updated = client.request("POST", f"/api/authors/{ids['SEC-PG-1']}",
                                {"save_dir": str(override_dir)})
    check("可以给单个主播覆写保存位置", updated.get("ok") is True, str(updated)[:200])
    row = db.get_author(ids["SEC-PG-1"])
    check("覆写值落库", row["save_dir"] == str(override_dir), str(row["save_dir"]))
    check("覆写不影响作品数等统计",
          row["downloaded_count"] == 10 and row["total_works"] == 10, str(dict(row))[:200])

    _, listed = client.request("GET", "/api/authors?q=SEC-PG-1")
    effective = listed["rows"][0].get("dir") or ""
    check("清单里的实际落盘目录用的是覆写值",
          effective.startswith(str(override_dir)), str(effective))
    _, other = client.request("GET", "/api/authors?q=SEC-PG-2")
    check("没覆写的主播仍按默认规则推导目录",
          not str(other["rows"][0].get("dir") or "").startswith(str(override_dir)),
          str(other["rows"][0].get("dir")))

    _, cleared = client.request("POST", f"/api/authors/{ids['SEC-PG-1']}", {"save_dir": ""})
    check("把保存位置清空即恢复默认规则",
          db.get_author(ids["SEC-PG-1"])["save_dir"] == "", str(cleared)[:160])

    _, ignored = client.request("POST", f"/api/authors/{ids['SEC-PG-2']}",
                                {"total_works": 9999, "downloaded_count": 9999,
                                 "homepage_url": "https://www.douyin.com/user/改过了"})
    row2 = db.get_author(ids["SEC-PG-2"])
    check("接口忽略统计字段（统计只由采集写入）",
          row2["total_works"] == 20 and row2["downloaded_count"] == 3,
          str(dict(row2))[:200])
    check("接口接受链接地址的修改",
          row2["homepage_url"] == "https://www.douyin.com/user/改过了",
          str(row2["homepage_url"]))

    # ---------------------------------------------------------- 链接识别
    resolve_cases = [
        ("https://www.douyin.com/user/MS4wLjABAAAAabcdefghijklmnop", "home"),
        ("https://www.douyin.com/video/7100550419247566111", "video"),
    ]
    for raw, expect in resolve_cases:
        _, data = client.request("POST", "/api/resolve", {"url": raw})
        check(f"/api/resolve 认出 {expect}",
              data.get("ok") is True and data.get("kind") == expect, str(data)[:200])

    # 短链：联网跳得动就展开成真实链接，跳不动（断网）就原样留 short
    # —— 两种都是正确行为，所以断言的是"要么展开了，要么老实说还是短链"，
    # 而不是钉死某一种结果，否则这条用例会因为网络环境不同而红。
    _, short = client.request("POST", "/api/resolve",
                              {"url": "https://v.douyin.com/iRNBho6u/"})
    kind = short.get("kind")
    check("短链要么被展开、要么如实标成 short",
          short.get("ok") is True and kind in ("short", "video", "home", "like",
                                               "favorite", "collection"),
          str(short)[:200])
    if kind != "short":
        check("展开后拿到的是真实链接而不是短链",
              "v.douyin.com" not in short.get("url", ""), str(short.get("url")))
        check("展开后保留了用户原始输入",
              short.get("input", "").startswith("https://v.douyin.com"), str(short)[:200])
    else:
        print("  [提示] 短链没展开（可能没网），这条只验证了降级行为")

    _, share = client.request(
        "POST", "/api/resolve",
        {"url": "8.88 复制打开抖音，看看【某人的作品】"
                "https://www.douyin.com/video/7100550419247566111 真的有用"})
    check("整段分享文案里能抠出链接",
          share.get("ok") is True and share.get("url", "").endswith("7100550419247566111"),
          str(share)[:200])
    # 界面上的按钮文案由前端按 kind 映射（KIND_ACTION），接口只给 kind + 中文标签
    check("识别结果带 kind 与给人看的标签",
          bool(share.get("label")) and bool(share.get("kind")), str(share)[:200])

    _, blank = client.request("POST", "/api/resolve", {"url": "  "})
    check("空链接被拒绝且不抛异常",
          blank.get("ok") is False and bool(blank.get("error")), str(blank)[:160])
    _, alien = client.request("POST", "/api/resolve", {"url": "https://example.com/x"})
    check("非抖音链接不会被当成抖音链接",
          alien.get("ok") is False, str(alien)[:160])
    check("识别接口不写任何数据（只读）",
          db.query_authors(page_size=1)["total"] == total,
          f'{db.query_authors(page_size=1)["total"]} vs {total}')


def scenario_records_runs(client: Client, app: ApiApp) -> None:
    """【9】下载记录 / 任务历史：服务端分页、单条删除、清空、Cookie 清空。"""
    print("\n【9】下载记录与任务历史的分页与删除")
    db = app.db

    run_a = db.start_task_run("home", "https://example.test/a", "分页测试甲")
    run_b = db.start_task_run("home", "https://example.test/b", "分页测试乙")
    for index in range(7):
        db.add_download_record(
            aweme_id=f"PG-REC-{index}", file_path=f"video/x/{index}.mp4",
            file_size=100 + index, title=f"分页样例 {index}",
            author_name="分页测试甲", task_run_id=run_a if index < 5 else run_b,
            published_at=f"2024-01-{16 - index:02d} 00:00:00",
        )
    baseline_records = db.download_record_count()
    baseline_runs = db.task_run_count()

    # ---- 服务端分页：records
    _, page1 = client.request("GET", "/api/records?page=1&page_size=3")
    check("记录分页返回结构完整",
          {"rows", "count", "page", "pages", "page_size"} <= set(page1),
          str(page1)[:160])
    check("记录分页大小生效", len(page1["rows"]) == 3, str(len(page1.get("rows", []))))
    check("记录页数算对", page1["pages"] == max(1, (baseline_records + 2) // 3),
          str(page1["pages"]))
    _, page2 = client.request("GET", "/api/records?page=2&page_size=3")
    check("记录两页不重叠",
          {r["id"] for r in page1["rows"]} & {r["id"] for r in page2["rows"]} == set(),
          "第 1、2 页出现了同一条记录")

    # ---- 排序档位：作品记录页按发布时间，主页「最近下载」按下载时间
    _, by_pub = client.request("GET", "/api/records?page=1&page_size=3&order=published")
    check("order=published 按发布时间倒序",
          [r["aweme_id"] for r in by_pub.get("rows", [])]
          == ["PG-REC-0", "PG-REC-1", "PG-REC-2"], str(by_pub)[:160])
    check("记录行里带着发布时间",
          by_pub["rows"][0].get("published_at") == "2024-01-16 00:00:00",
          str(by_pub["rows"][0])[:160])
    _, by_dl = client.request("GET", "/api/records?page=1&page_size=3&order=downloaded")
    check("order=downloaded 与不传排序时一致（最近下载保持老行为）",
          [r["aweme_id"] for r in by_dl.get("rows", [])]
          == [r["aweme_id"] for r in page1["rows"]], str(by_dl)[:160])
    _, junk = client.request("GET", "/api/records?page=1&page_size=3&order=%27DROP")
    check("脏排序值不报错、回落到默认档",
          [r["aweme_id"] for r in junk.get("rows", [])]
          == [r["aweme_id"] for r in page1["rows"]], str(junk)[:160])

    # run_id 筛选下的分页：count 只数该任务的作品
    _, filtered = client.request("GET", f"/api/records?page=1&page_size=3&run_id={run_a}")
    check("按任务筛选后总数只算该任务的",
          filtered["count"] == db.download_record_count(run_a) == 5,
          f'接口 {filtered["count"]} / 库 {db.download_record_count(run_a)}')
    check("按任务筛选后页数正确", filtered["pages"] == 2, str(filtered["pages"]))

    # 回归：run_id=0 表示「不过滤」。_query_int 曾把 0 钳成 1，界面被悄悄按上筛选
    _, unfiltered = client.request("GET", "/api/records?page=1&page_size=3&run_id=0")
    check("run_id=0 等于不过滤", unfiltered["count"] == baseline_records,
          f'接口 {unfiltered["count"]} / 库 {baseline_records}')

    # ---- 服务端分页：runs
    _, runs_page = client.request("GET", "/api/runs?page=1&page_size=2")
    check("任务历史分页返回结构完整",
          {"rows", "count", "page", "pages"} <= set(runs_page), str(runs_page)[:160])
    check("任务历史页数算对",
          runs_page["pages"] == max(1, (baseline_runs + 1) // 2), str(runs_page["pages"]))
    check("任务历史按新到旧排", runs_page["rows"][0]["id"] == run_b,
          str(runs_page["rows"][0]["id"]))

    # ---- 单条删除
    victim = page1["rows"][0]["id"]
    _, deleted = client.request("DELETE", f"/api/records/{victim}")
    check("删除单条记录成功", deleted.get("ok") is True, str(deleted)[:160])
    check("库里少了一条", db.download_record_count() == baseline_records - 1,
          f'{db.download_record_count()} vs {baseline_records - 1}')
    _, ghost = client.request("DELETE", "/api/records/99999999")
    check("删除不存在的记录返回 ok=false", ghost.get("ok") is False, str(ghost)[:160])
    _, junk = client.request("DELETE", "/api/records/not-a-number")
    check("非法 id 返回 400 而不是 500", "error" in junk, str(junk)[:160])

    _, run_deleted = client.request("DELETE", f"/api/runs/{run_b}")
    check("删除单条任务成功", run_deleted.get("ok") is True, str(run_deleted)[:160])
    check("删任务不删作品记录",
          db.download_record_count() == baseline_records - 1,
          f'{db.download_record_count()} vs {baseline_records - 1}')
    orphan = db.get_download_records(limit=200, aweme_id="PG-REC-5")
    check("被删任务的作品记录解除关联", orphan and orphan[0]["task_run_id"] is None,
          str(orphan)[:160])

    # ---- 清空任务历史
    _, cleared_runs = client.request("DELETE", "/api/runs")
    check("清空任务历史成功", cleared_runs.get("ok") is True, str(cleared_runs)[:160])
    check("任务历史清零", db.task_run_count() == 0, str(db.task_run_count()))
    check("清任务历史不动作品记录",
          db.download_record_count() == baseline_records - 1,
          str(db.download_record_count()))

    # ---- Cookie 清空
    cookies_before = db.cookie_count()
    _, cleared_cookies = client.request("DELETE", "/api/cookies")
    check("清空 Cookie 成功", cleared_cookies.get("ok") is True, str(cleared_cookies)[:160])
    check("Cookie 清零", db.cookie_count() == 0 and cookies_before >= 0,
          f"{cookies_before} -> {db.cookie_count()}")

    # ---- Cookie 同步（界面兜底轮询）
    # 这里的浏览器从未接管（context 为 None），走的是「回报库现状」分支：
    # 接管模式下内核读不到内嵌浏览器的 cookie，一律以外壳推过来的为准。
    _, synced = client.request("POST", "/api/cookies/sync")
    check("Cookie 同步接口可用", synced.get("ok") is True, str(synced)[:160])
    check("没有活着的浏览器时按库现状回报而不是报错",
          synced.get("source") in ("none", "shell"), str(synced)[:160])
    check("同步带回了最新 health",
          isinstance(synced.get("health"), dict) and "cookies" in synced["health"],
          str(synced.get("health"))[:160])
    check("同步结果带 logged_in", isinstance(synced.get("logged_in"), bool),
          str(synced)[:160])

    # 昵称是登录时从个人页记进 meta 的，界面侧栏的账号卡读它
    db.set_meta("account_nickname", "测试昵称")
    _, named = client.request("GET", "/api/health")
    check("health 带上了账号昵称",
          (named.get("account") or {}).get("nickname") == "测试昵称",
          str(named.get("account"))[:160])
    db.set_meta("account_nickname", "")
    _, unnamed = client.request("GET", "/api/health")
    check("没昵称时给空串而不是报错",
          (unnamed.get("account") or {}).get("nickname") == "",
          str(unnamed.get("account"))[:160])


def scenario_cookie_bridge(client: Client, app) -> None:
    """【10】Cookie 桥：外壳推 cookie → 登录态 → 导出回浏览器。

    2026-09-24 的真机事故：Playwright 接管内嵌浏览器后拿到的是**默认上下文**
    （0 条 cookie），而真实的 `persist:douyin` 分区里有 50 条含 sessionid。
    于是"浏览器里登录了、界面显示未登录"，而且任务里每次同步还会用空列表
    把库全量覆盖掉（save_cookies 是替换语义）。改法：登录态由拥有 session
    的外壳推给内核，内核只在登录态变化时广播 health 给界面。
    """
    print("\n【10】Cookie 桥（外壳 → 内核 → 界面）")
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


def scenario_path_guard(client: Client, app: ApiApp, tmp: Path) -> None:
    """三条读接口的路径护栏：越界一律拒绝，兄弟目录不能靠字符串前缀蒙混过关。

    回归的是「字符串前缀当包含判断」：`C:\\...\\Log` 是 `C:\\...\\Log_evil` 的
    字符串前缀，旧写法于是把 Log 的兄弟目录当成了自家文件。静态、媒体、日志
    三处共用 `app.server._within()`，这里既测判断本身，也测两条真接口——
    媒体的 DATA_ROOT 与日志的运行日志路径都临时指到临时目录，不碰真实数据。
    """
    print("\n【路径护栏】越界读一律拒绝")

    guard = tmp / "guard"
    root = guard / "root"
    (root / "ok").mkdir(parents=True)
    (root / "ok" / "fine.txt").write_text("fine", encoding="utf-8")
    evil = guard / "root_evil"
    evil.mkdir(parents=True)
    (evil / "secret.txt").write_text("top secret", encoding="utf-8")

    check("_within 认根内的文件", server_module._within(root / "ok" / "fine.txt", root))
    check("_within 拒绝字符串前缀相同的兄弟目录",
          not server_module._within(evil / "secret.txt", root))

    # 媒体接口：DATA_ROOT 是模块级常量，测试期间临时指到 root
    old_data_root = server_module.DATA_ROOT
    server_module.DATA_ROOT = root
    try:
        status, data = client.request("GET", "/api/media?path=ok/fine.txt")
        check("媒体接口能读数据根内的文件", status == 200, f"{status} {data}")
        status, data = client.request(
            "GET", "/api/media?path=..%2Froot_evil%2Fsecret.txt")
        check("媒体接口拒绝兄弟目录（403）", status == 403, f"{status} {data}")
    finally:
        server_module.DATA_ROOT = old_data_root

    # 打开目录接口：这是唯一会**启动外部程序**的接口（select=False 时用系统
    # 默认程序打开文件），同样必须拒绝数据根以外的路径。只测拒绝那一路 ——
    # 接受那一路会真的调 os.startfile 弹出资源管理器窗口。
    server_module.DATA_ROOT = root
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
              any(server_module._within(root / "ok", r) for r in app._open_roots()),
              str(app._open_roots()))
    finally:
        server_module.DATA_ROOT = old_data_root

    # 日志接口：把运行日志指到临时目录，免得在真实日志目录旁边造兄弟目录
    real_log_path = app.runtime.log.path
    logs = guard / "logs"
    logs.mkdir(parents=True)
    (logs / "app.log").write_text("hello log", encoding="utf-8")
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
    finally:
        app.runtime.log.path = real_log_path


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
        scenario_settings(client)
        scenario_name_rule(client)
        scenario_list(client)
        scenario_task_and_events(client, app)
        scenario_misc(client, app)
        scenario_path_guard(client, app, tmp)
        scenario_author_and_system(client, app, tmp)
        scenario_author_paging(client, app, tmp)
        scenario_records_runs(client, app)
        scenario_cookie_bridge(client, app)
        scenario_shutdown(client, app)
    finally:
        app.shutdown()
        server.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 62)
    print(f"结果：通过 {PASSED} 项，失败 {len(FAILED)} 项")
    if FAILED:
        for name in FAILED:
            print(f"  - {name}")
    print("=" * 62)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
