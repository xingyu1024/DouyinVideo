# -*- coding: utf-8 -*-
"""基础接口、设置、清单与读路径护栏。"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from app.api import app as api_app_module
from app.api import handler as api_handler_module
from app.server import ApiApp
from tools.netutil import safe_url
from tools.suites.server.harness import Client
from tools.testkit import check, section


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

    status, data = client.request("GET", "/api/health", token=False)
    check("缺 token 的请求被拒绝", status == 401, f"{status} {data}")
    status, data = client.request("GET", "/api/health")
    check("带 token 的请求放行", status == 200, f"{status} {data}")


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

    # 打开目录接口：这是唯一会**启动外部程序**的接口（select=False 时用系统
    # 默认程序打开文件），同样必须拒绝数据根以外的路径。只测拒绝那一路 ——
    # 接受那一路会真的调 os.startfile 弹出资源管理器窗口。
    api_app_module.DATA_ROOT = root
    api_handler_module.DATA_ROOT = root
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
