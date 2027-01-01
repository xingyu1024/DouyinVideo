# -*- coding: utf-8 -*-
"""作者档案、清单分页、下载记录与任务历史。"""

from __future__ import annotations

import time
from pathlib import Path
from urllib.parse import quote

from app.server import ApiApp
from core.paths import DATA_ROOT
from tests.suites.server.harness import Client
from tests.testkit import check, section, skip


def scenario_author_and_system(client: Client, app: ApiApp, tmp: Path) -> None:
    section("【7】档案改名、系统信息与备份")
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
    # **不要写成 `if backup.get("ok"):` 包住下面三条**：备份失败时那三条会悄悄
    # 不执行，收尾只少 3 项通过、一个失败都不报 —— 整套仍然是「0 失败」，
    # 跑批汇总也看着全绿。实测踩过：偶发少 3 项（441→429 那种形状），
    # 追了半天才定位到这里。失败时让这三条明确红掉，红的是同一个原因。
    check("备份返回了路径", bool(backup.get("path")), str(backup)[:200])
    backup_path = Path(backup["path"]) if backup.get("path") else None
    check("备份文件存在且非空",
          backup_path is not None and backup_path.is_file()
          and backup_path.stat().st_size > 0)
    copy = ConfigDB(str(backup_path)) if backup_path is not None else None
    try:
        check("备份里的 Cookie 条数与原库一致",
              copy is not None and copy.cookie_count() == db.cookie_count(),
              "无法读取备份" if copy is None
              else f"{copy.cookie_count()} vs {db.cookie_count()}")
        check("备份里的档案也没丢",
              copy is not None and copy.get_author(record["id"]) is not None)
    finally:
        if copy is not None:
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
    section("【8】清单分页、链接识别与保存位置覆写")
    db = app.db

    seeds = [
        # (sec_uid, 昵称, 作品数, 已下载数, last_error, enabled)
        ("SEC-PG-1", "完整的猫", 10, 10, "", 1),
        ("SEC-PG-2", "没下完的狗", 20, 3, "", 1),
        ("SEC-PG-3", "采集失败的鸟", 5, 1, "作品列表采集超时", 1),
        ("SEC-PG-4", "停用的鱼", 0, 0, "用户不存在", 0),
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
        "failed": sum(1 for r in all_rows
                      if int(r.get("enabled", 1)) == 1 and r.get("last_error")),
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
    check("failed 档位只返回启用且带 last_error 的",
          all(r.get("last_error") and int(r.get("enabled", 1)) == 1
              for r in failed["rows"])
          and ids["SEC-PG-3"] in {r["id"] for r in failed["rows"]},
          str(failed["rows"])[:200])
    check("已停用（哪怕有 last_error）不同时出现在 failed 档",
          ids["SEC-PG-4"] not in {r["id"] for r in failed["rows"]},
          str(failed["rows"])[:200])
    _, disabled = client.request("GET", "/api/authors?status=disabled&page_size=200")
    check("disabled 档位收齐停用行",
          ids["SEC-PG-4"] in {r["id"] for r in disabled["rows"]}
          and all(int(r.get("enabled") or 0) == 0 for r in disabled["rows"]),
          str(disabled["rows"])[:200])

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
        # 断网时这一档**本来就不该验**，所以记成显式跳过而不是少跑：
        # `skip()` 会计进收尾行的「跳过 K」，跑批汇总能看见；写成 `print` 或干脆
        # 不写，则只表现为"总项数少 2"，看上去和"守卫被删掉"一模一样。
        skip("短链展开与原始输入", "断网：短链没展开，本条只验证了降级行为")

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
    """【9】下载记录 / 任务历史：服务端分页、排序档位、主播筛选、单条删除、清空、Cookie 清空。"""
    section("【9】下载记录与任务历史的分页与删除")
    db = app.db

    run_a = db.start_task_run("home", "https://example.test/a", "分页测试甲")
    run_b = db.start_task_run("home", "https://example.test/b", "分页测试乙")
    # 绝对路径那条样本得写在**当前数据根**里：`file_exists` 认的是「落在放行根以内」，
    # 拿本文件自己的绝对路径当样本，只在数据根正好是仓库目录时才成立（DY_DATA_ROOT
    # 一挪就假）。写完当探针用，读完就删。
    abs_sample = DATA_ROOT / "video" / "_abs_probe.mp4"
    abs_sample.parent.mkdir(parents=True, exist_ok=True)
    abs_sample.write_bytes(b"probe")
    for index in range(7):
        db.add_download_record(
            aweme_id=f"PG-REC-{index}",
            file_path=(str(abs_sample) if index == 0
                       else f"video/x/{index}.mp4"),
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
    check("记录行都带 file_exists（界面据此避免预取 404）",
          all("file_exists" in r for r in by_pub["rows"]),
          str(by_pub["rows"])[:160])
    check("绝对路径且文件存在时标记为真",
          by_pub["rows"][0].get("file_exists") is True,
          str(by_pub["rows"][0])[:160])
    check("相对路径找不到文件时标记为假",
          by_pub["rows"][1].get("file_exists") is False,
          str(by_pub["rows"][1])[:160])
    abs_sample.unlink(missing_ok=True)      # 探针用完就删，别在数据根里留垃圾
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

    # ---- 排序方向：dir 参数（界面「发布时间/下载时间 × 正序/逆序」四档）
    _, asc = client.request(
        "GET", "/api/records?page=1&page_size=3&order=published&dir=asc")
    check("dir=asc 把发布时间倒过来",
          [r["aweme_id"] for r in asc.get("rows", [])]
          == ["PG-REC-6", "PG-REC-5", "PG-REC-4"], str(asc)[:160])
    check("档位回显给界面（store 是整份替换 data.records 的，不回显就丢选中态）",
          asc.get("order") == "published" and asc.get("dir") == "asc", str(asc)[:160])
    _, dirty_dir = client.request(
        "GET", "/api/records?page=1&page_size=3&order=published&dir="
               + quote("asc; DROP TABLE download_record"))
    check("脏方向回落倒序，回显的也是回落后的值",
          [r["aweme_id"] for r in dirty_dir.get("rows", [])]
          == [r["aweme_id"] for r in by_pub["rows"]] and dirty_dir.get("dir") == "desc",
          str(dirty_dir)[:160])
    check("脏方向没把表搞没", db.download_record_count() == baseline_records,
          str(db.download_record_count()))

    # ---- 按主播筛选。这批记录的 author_sec_uid 全是空串，走的正是「退化按昵称」
    #      那条分支 —— 早期建档失败的老数据只有这条路筛得动。
    named_total = db.download_record_count(author_name="分页测试甲")
    _, by_author = client.request(
        "GET", "/api/records?page=1&page_size=10&author_name=" + quote("分页测试甲"))
    check("按昵称筛出的条数与库一致", by_author["count"] == named_total,
          f'接口 {by_author["count"]} / 库 {named_total}')
    check("筛出的行确实都是这位主播",
          bool(by_author["rows"])
          and all(r.get("author_name") == "分页测试甲" for r in by_author["rows"]),
          str(by_author["rows"])[:160])
    check("筛选条件回显", by_author.get("author_name") == "分页测试甲",
          str(by_author)[:160])
    _, no_author = client.request(
        "GET", "/api/records?page=1&page_size=3&author_name=nobody")
    check("筛一个不存在的主播得到空表而不是报错",
          no_author["count"] == 0 and no_author["rows"] == [] and no_author["pages"] == 1,
          str(no_author)[:160])

    # ---- 两个维度叠加：从任务历史跳进来之后再按主播收窄
    _, both = client.request(
        "GET", f"/api/records?page=1&page_size=10&run_id={run_a}&author_name="
               + quote("分页测试甲"))
    check("任务 + 主播叠加生效", both["count"] == 5, str(both)[:160])

    # ---- 下拉选项接口
    _, filters = client.request("GET", "/api/records/filters")
    options = {o["name"]: o["count"] for o in filters.get("authors", [])}
    check("选项接口给出主播与条数", options.get("分页测试甲") == named_total,
          str(options)[:160])
    check("选项里没有空昵称项", bool(options) and all(options), str(options)[:160])
    # T13：下拉有 200 上限，界面靠 author_total 与 len(authors) 的差额决定
    # 要不要补「还有 N 位未列出」。这一档数据远不到上限，两者必须相等。
    check("选项接口同时回「该有多少项」（截断差额的唯一来源）",
          filters.get("author_total") == len(filters.get("authors", [])),
          f"{filters.get('author_total')} vs {len(filters.get('authors', []))}")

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

    # ---- 账号信息（昵称 + 头像）：侧栏那枚头像的数据源。
    #      昵称早就有，头像是新加的 —— 两个都从个人页的 SSR 里读，落在 meta 上。
    db.set_meta("account_nickname", "测试昵称")
    db.set_meta("account_avatar", "https://p3.douyinpic.com/a.jpeg")
    _, named = client.request("GET", "/api/health")
    check("health 带上了账号昵称",
          (named.get("account") or {}).get("nickname") == "测试昵称",
          str(named.get("account"))[:160])
    check("health 带上了账号头像",
          (named.get("account") or {}).get("avatar_url") == "https://p3.douyinpic.com/a.jpeg",
          str(named.get("account"))[:160])
    db.set_meta("account_nickname", "")
    db.set_meta("account_avatar", "")
    _, unnamed = client.request("GET", "/api/health")
    check("没昵称 / 没头像时给空串而不是报错",
          (unnamed.get("account") or {}).get("nickname") == ""
          and (unnamed.get("account") or {}).get("avatar_url") == "",
          str(unnamed.get("account"))[:160])

    # 取数那条链：只在**已登录**时才去敲抖音，而且只由界面开口要（/api/account/refresh）。
    # 这里不碰真网络：把适配器整个换掉，钉的是"什么时候调、拿到之后写哪儿"。
    from types import SimpleNamespace  # noqa: PLC0415

    class _FakeDb:
        #: health() 会把它拼进读数，这里只要有个值就行
        db_path = "fake.db"

        def __init__(self, logged_in):
            self.meta = {}
            self.logged_in = logged_in

        def has_login(self):
            return self.logged_in

        def get_cookie_header(self, url=""):
            return "sessionid=fake" if self.logged_in else ""

        def get_meta(self, key):
            return self.meta.get(key)

        def set_meta(self, key, value):
            self.meta[key] = value

        def cookie_count(self):
            return 1 if self.logged_in else 0

    probe = ApiApp()
    try:
        probe.profile_fetcher = lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("未登录时不该发外网请求"))
        probe.runtime = SimpleNamespace(db=_FakeDb(logged_in=False), browser=None)
        offline = probe.refresh_account_profile()
        check("未登录时直接回「未登录」，一次外网请求都不发",
              offline.get("ok") is False and offline.get("reason") == "未登录",
              str(offline)[:160])

        probe.profile_fetcher = lambda *a, **kw: {
            "nickname": "新昵称", "avatar_url": "https://p3.douyinpic.com/b.jpeg",
            "sec_uid": "sec-9"}
        probe.runtime = SimpleNamespace(db=_FakeDb(logged_in=True), browser=None)
        probe._account_known = False
        online = probe.refresh_account_profile()
        check("读到之后昵称与头像一起落库",
              online.get("ok") is True
              and online["nickname"] == "新昵称"
              and probe.account() == {"nickname": "新昵称",
                                      "avatar_url": "https://p3.douyinpic.com/b.jpeg"},
              str(online)[:200])
        check("账号信息齐了以后标记落地（不再反复去要）",
              probe._account_known is True)

        # 头像直链是**签名地址**（实测约 47 小时后失效）。图挂了的时候界面会带 force
        # 再来要一次 —— 那道"读到即止"的闸门得让路，但退避与"同时只跑一个"照旧管着。
        calls = []
        probe.profile_fetcher = lambda *a, **kw: (
            calls.append(1),
            {"nickname": "新昵称", "avatar_url": "https://p3.douyinpic.com/c.jpeg",
             "sec_uid": "sec-9"})[1]
        probe.runtime = SimpleNamespace(db=_FakeDb(logged_in=True), browser=None)

        probe._profile_at = 0.0
        probe.maybe_refresh_account_profile()
        if probe._profile_thread:
            probe._profile_thread.join(timeout=3)
        check("读到过就不再自发（无 force 时闸门关着，一次新请求都不发）",
              calls == [], str(calls))

        probe._profile_at = 0.0
        probe.maybe_refresh_account_profile(force=True)
        if probe._profile_thread:
            probe._profile_thread.join(timeout=3)
        check("图坏了带 force 能追要一张新直链",
              len(calls) == 1
              and probe.account()["avatar_url"] == "https://p3.douyinpic.com/c.jpeg",
              f"{calls} {probe.account()}")

        probe._profile_at = time.time()
        before = len(calls)
        probe.maybe_refresh_account_profile(force=True)
        check("force 也不越过退避（300 秒内反复要也只发一次）",
              len(calls) == before, str(calls))
        probe._profile_at = 0.0
        probe._account_known = False

        probe.profile_fetcher = lambda *a, **kw: None
        probe._account_known = False
        probe._profile_at = 0.0
        probe.runtime = SimpleNamespace(db=_FakeDb(logged_in=True), browser=None)
        missed = probe.refresh_account_profile()
        check("个人页读不出账号信息时回一句原因，不抛",
              missed.get("ok") is False and "个人页" in str(missed.get("reason", "")),
              str(missed)[:160])

        # 登出：昵称与头像必须一起清，否则界面会张冠李戴显示上一任的脸
        probe._clear_account_meta()
        check("清账号信息时昵称与头像一起清",
              probe.account() == {"nickname": "", "avatar_url": ""}
              and probe._account_known is False, str(probe.account())[:160])

        _, refreshed = client.request("POST", "/api/account/refresh")
        check("刷新账号信息的接口立刻回话（不等外网）",
              refreshed.get("ok") is True and isinstance(refreshed.get("account"), dict),
              str(refreshed)[:160])
    finally:
        probe.profile_fetcher = None
