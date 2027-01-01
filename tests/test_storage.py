# -*- coding: utf-8 -*-
"""
配置存储层测试。

用法：python tests/test_storage.py

注意：所有写操作都在临时数据库上进行，不会动真实的 config/config.db。
"""

import os
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import core.storage as storage  # noqa: E402
from core.paths import DATA_ROOT  # noqa: E402
from core.storage import ConfigDB, get_db  # noqa: E402

from tests.testkit import check, finish, section, skip  # noqa: E402


def test_temp_db():
    section("[1] 临时库：建表与默认值")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "t.db")
        db.init_schema()
        nr = db.get_name_rule()
        check("命名规则默认值", nr["video_name"] == "%authorName_%desc_%id", nr)
        ds = db.get_download_settings()
        check("下载设置默认值", ds["force_best_quality"] == 0, ds)

        section("[2] 临时库：设置读写")
        db.save_name_rule(desc_length=30, video_name="%id")
        db.save_download_settings(force_best_quality=1, init_url="https://x/")
        check("desc_length 写入", db.get_name_rule()["desc_length"] == 30)
        check("force_best_quality 写入", db.get_download_settings()["force_best_quality"] == 1)
        check("init_url 写入", db.get_download_settings()["init_url"] == "https://x/")

        section("[2b] 临时库：设置校验下沉到存储层（CLI / tools 不能绕过）")
        bad_settings = [
            ("save_dir", str(Path(DATA_ROOT).anchor)),
            ("log_dir", str(DATA_ROOT)),
            ("log_dir", str(Path(DATA_ROOT).parent)),
            ("log_level", "TRACE"),
            ("init_url", "ftp://example.com"),
            ("thread_count", 9999),
        ]
        for key, bad in bad_settings:
            raised = False
            try:
                db.set_setting(key, bad)
            except ValueError:
                raised = True
            check(f"非法设置被存储层拒绝：{key}={str(bad)[:40]}", raised,
                  "没有抛 ValueError")
        check("被拒后原值不被污染",
              db.get_download_settings()["init_url"] == "https://x/"
              and db.get_download_settings()["log_level"] == "INFO",
              str(db.get_download_settings())[:200])
        capped = False
        try:
            db.conn.execute("SELECT 1 UNION SELECT 2", (), max_rows=1)
        except RuntimeError:
            capped = True
        check("查询结果超过预取上限时显式报错（防止未来无界 SELECT 顶爆内存）", capped)
        check("流式导出可按批取回（不触发预取上限）",
              [len(batch) for batch in db.conn.fetch_batches(
                  "SELECT 1 UNION SELECT 2 UNION SELECT 3", batch_size=2)] == [2, 1],
              str(list(db.conn.fetch_batches(
                  "SELECT 1 UNION SELECT 2 UNION SELECT 3", batch_size=2))))
        query_error = False
        try:
            db.conn.execute("SELECT * FROM table_that_does_not_exist")
        except sqlite3.OperationalError:
            query_error = True
        check("查询错误原样抛出（不再被当空结果集吞掉）", query_error)

        section("[3] 临时库：cookie 往返")
        cookies = [
            {"name": "odin_tt", "value": "abc", "domain": ".douyin.com", "path": "/",
             "expires": 1797277455.0, "httpOnly": True, "secure": False, "sameSite": "Lax"},
            {"name": "fpk1", "value": "d==e", "domain": "www.douyin.com", "path": "/",
             "httpOnly": False, "secure": True, "sameSite": "None"},
        ]
        n = db.save_cookies(cookies)
        check("写入条数", n == 2, n)
        got = db.get_cookies()
        check("读回条数", len(got) == 2, len(got))
        check("Playwright 字段 httpOnly", got[0].get("httpOnly") is True, got[0])
        check("Playwright 字段 sameSite", got[0].get("sameSite") == "Lax", got[0])
        check("expires 保留", got[0].get("expires") == 1797277455.0, got[0])
        check("无 expires 的不补字段", "expires" not in got[1], got[1])
        check("JSON 可被 json.loads", isinstance(__import__("json").loads(db.get_cookies_json()), list))
        check("header 字符串形式", db.get_cookie_header().startswith("odin_tt=abc;"),
              db.get_cookie_header()[:40])
        check("按目标 host 精确选择：douyin.com 命中",
              "odin_tt=abc;" in db.get_cookie_header("https://www.douyin.com/"),
              db.get_cookie_header("https://www.douyin.com/")[:60])
        check("负向：evil-douyin.com 不携带任何 cookie",
              db.get_cookie_header("https://evil-douyin.com/") == "",
              db.get_cookie_header("https://evil-douyin.com/"))
        check("负向：douyin.com.evil.com 不携带任何 cookie",
              db.get_cookie_header("https://douyin.com.evil.com/") == "",
              db.get_cookie_header("https://douyin.com.evil.com/"))
        if os.name == "nt":
            raw_value = db.conn.execute(
                "SELECT value FROM cookies WHERE name = 'odin_tt'").fetchone()["value"]
            check("Windows 下 cookie 值以 DPAPI 密文落库",
                  str(raw_value).startswith("dpapi:"), str(raw_value)[:30])
        dup_n = db.save_cookies([
            {"name": "odin_tt", "value": "old", "domain": ".douyin.com", "path": "/"},
            {"name": "odin_tt", "value": "new", "domain": ".douyin.com", "path": "/"},
            {"name": "other", "value": "x", "domain": ".evil.com", "path": "/"},
        ])
        got_dup = db.get_cookies()
        check("重复 (name,domain,path) 去重且保留最后值",
              dup_n == 2 and [c["value"] for c in got_dup if c["name"] == "odin_tt"] == ["new"],
              f"n={dup_n} {got_dup}")
        check("导出给外壳的 cookie 只含抖音域",
              all("evil.com" not in c["domain"] for c in db.get_cookies_for_shell()),
              str(db.get_cookies_for_shell()))

        section("[4] 临时库：cookie 容错解析")
        check("name=value; 形式", len(ConfigDB.parse_cookie_text("a=1; b=2;")) == 2)
        check("空串", ConfigDB.parse_cookie_text("") == [])
        check("非法 JSON", ConfigDB.parse_cookie_text("[not json") == [])
        check("Selenium expiry 兼容",
              db.save_cookies([{"name": "x", "value": "1", "expiry": 100}]) == 1)

        section("[4b] 临时库：登录态判定（条数 ≠ 登录）")
        # 抖音匿名访问也会发一堆 cookie，条数不能当登录态 —— 这是 2026-09-24
        # "浏览器里明明登录了、界面却显示未登录"的根因之一。
        db.save_cookies([
            {"name": "ttwid", "value": "a", "domain": ".douyin.com"},
            {"name": "odin_tt", "value": "b", "domain": ".douyin.com"},
            {"name": "__ac_nonce", "value": "c", "domain": "www.douyin.com"},
        ])
        check("只有匿名 cookie 时不算登录", db.has_login() is False)
        db.save_cookies([{"name": "sessionid", "value": "s", "domain": ".douyin.com"},
                         {"name": "ttwid", "value": "a", "domain": ".douyin.com"}])
        check("出现 sessionid 判定为已登录", db.has_login() is True)
        db.save_cookies([{"name": "sid_tt", "value": "s", "domain": ".douyin.com"}])
        check("sid_tt 也能判定为已登录", db.has_login() is True)
        db.save_cookies([{"name": "sessionid", "value": "", "domain": ".douyin.com"}])
        check("凭据值为空不算登录", db.has_login() is False)
        db.clear_cookies()
        check("没有 cookie 时 has_login 为 False", db.has_login() is False)

        section("[5] 临时库：下载列表")
        db.add_download_item("home", "https://a/")
        db.add_download_item("home", "https://a/")  # 重复应被忽略
        db.add_download_item("like", "https://b/")
        check("去重后条数", db.download_list_count() == 2, db.download_list_count())
        check("按类型过滤", len(db.get_download_list("home")) == 1)
        rejected = False
        try:
            db.add_download_item("bad", "https://c/")
        except ValueError:
            rejected = True
        check("非法类型抛错", rejected, "没有抛错")

        section("[6] 临时库：错误标记与清除")
        db.mark_download_error("https://a/", "数据加载异常")
        row = [r for r in db.get_download_list() if r["url"] == "https://a/"][0]
        check("标记写入", row["last_error"] == "数据加载异常", row)
        db.clear_download_error("https://a/")
        row = [r for r in db.get_download_list() if r["url"] == "https://a/"][0]
        check("标记清除", row["last_error"] is None, row)
        db.mark_download_error("https://unknown/", "超时")
        check("未知地址自动补录",
              any(r["url"] == "https://unknown/" for r in db.get_download_list()))
        db.close()


def test_real_db():
    """真实库：只读检查。

    这台机器上真的跑过程序、登录并采集过，库里才有可校验的数据；干净检出
    （CI、新机器）上 `get_db()` 会现建一个空库。空库时**跳过**而不是断言失败——
    「真实库有 cookie」是开发机的既有事实，不是这套代码要保证的行为。原来写成
    `check(..., db.cookie_count() > 0)`，CI 上必然红（见 README「测试」节的
    `--skip-node` 一节）。
    """
    section("[7] 真实库：只读检查（不写入）")
    db = get_db()
    print(f"  数据库：{db.db_path}")
    check("数据库文件存在", db.db_path.exists())
    cookies = db.cookie_count()
    if cookies > 0:
        check("cookie 已存在", True, cookies)
    else:
        skip("cookie 已存在", "空库（干净检出），没有可校验的历史数据")
    ds = db.get_download_settings()
    print(f"  init_url = {ds['init_url']}")
    print(f"  force_best_quality = {ds['force_best_quality']}")
    print(f"  cookie 条数 = {db.cookie_count()}，下载列表 = {db.download_list_count()} 条")


def test_schema_rollback_and_wal():
    """迁移中途失败整体回滚；正常 close() 触发 WAL checkpoint。"""
    section("[9] 迁移原子性与退出 WAL checkpoint")
    import sqlite3
    import core.storage.db as storage_db

    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "rollback.db"
        original = storage_db.POST_MIGRATE_SQL
        storage_db.POST_MIGRATE_SQL = original + "\nCREATE TABLE broken (;"
        failed = False
        db = ConfigDB(path)
        try:
            db.init_schema()
        except sqlite3.Error:
            failed = True
        finally:
            storage_db.POST_MIGRATE_SQL = original
            db.close()
        check("迁移中途抛错", failed)
        raw = sqlite3.connect(path)
        try:
            tables = {r[0] for r in raw.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            raw.close()
        check("失败后建表整体回滚（不留半套结构）",
              "meta" not in tables and "cookies" not in tables, str(sorted(tables)))

        path2 = Path(td) / "wal.db"
        db2 = ConfigDB(path2)
        db2.init_schema()
        db2.save_download_settings(init_url="https://wal/")
        db2.close()
        wal = Path(str(path2) + "-wal")
        check("close() 后 WAL 被截断/清理",
              (not wal.exists()) or wal.stat().st_size == 0,
              f"exists={wal.exists()} size={wal.stat().st_size if wal.exists() else 0}")


def test_inplace_upgrade():
    """老库原地升级：补列不能重建表，cookie 与设置必须原样保留。

    为什么单独测：项目约定"改数据库时不要重建库"（会丢 cookie 与设置），
    所有新列都得靠 `_ensure_columns` 补。这里模拟一个**缺列的老库**
    （把 author.save_dir 拿掉），再打开一次，检查列补回来了、数据没丢。
    """
    section("[8] 老库原地升级：补列不重建表")
    import sqlite3

    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "old.db"
        db = ConfigDB(path)
        db.init_schema()
        db.save_cookies([{"name": "sessionid", "value": "keep-me",
                          "domain": ".douyin.com", "path": "/"}])
        db.save_download_settings(force_best_quality=1, init_url="https://keep/")
        record = db.upsert_author(sec_uid="SEC-UPGRADE", nickname="老档案",
                                  folder_name="老档案")
        author_id = record["id"]
        db.close()

        # 手工造出"老版本"的样子：把新加的列去掉
        raw = sqlite3.connect(path)
        columns = [row[1] for row in raw.execute("PRAGMA table_info(author)")]
        if "save_dir" in columns:
            raw.execute("ALTER TABLE author DROP COLUMN save_dir")
        # task_run.resumed_from（断点续传，2026-10-17）同走这条路：
        # 老库没有这一列时也必须能原地补回来
        run_columns = [row[1] for row in raw.execute("PRAGMA table_info(task_run)")]
        if "resumed_from" in run_columns:
            raw.execute("ALTER TABLE task_run DROP COLUMN resumed_from")
        raw.commit()
        stripped = [row[1] for row in raw.execute("PRAGMA table_info(author)")]
        stripped_runs = [row[1] for row in raw.execute("PRAGMA table_info(task_run)")]
        raw.close()
        check("造出缺 save_dir 的老库", "save_dir" not in stripped, str(stripped))
        check("造出缺 resumed_from 的老库", "resumed_from" not in stripped_runs,
              str(stripped_runs))

        # 再打开：这一步应当原地补列
        again = ConfigDB(path)
        again.init_schema()
        now_columns = [r[1] for r in again.conn.execute("PRAGMA table_info(author)")]
        now_run_columns = [r[1] for r in again.conn.execute("PRAGMA table_info(task_run)")]
        check("save_dir 列被自动补回", "save_dir" in now_columns, str(now_columns))
        check("resumed_from 列被自动补回", "resumed_from" in now_run_columns,
              str(now_run_columns))
        check("cookie 没丢", again.cookie_count() == 1, again.cookie_count())
        check("设置没丢",
              again.get_download_settings()["init_url"] == "https://keep/",
              again.get_download_settings()["init_url"])
        row = again.get_author(author_id)
        check("老档案还在", bool(row) and row["nickname"] == "老档案", str(row)[:160])
        check("补出来的 save_dir 是空串而不是 NULL",
              (row or {}).get("save_dir") == "", repr((row or {}).get("save_dir")))

        # 补列之后写覆写值要能正常落库
        again.update_author(author_id, save_dir=str(Path(td) / "别处"))
        check("补列后能写入覆写值",
              again.get_author(author_id)["save_dir"] == str(Path(td) / "别处"),
              again.get_author(author_id)["save_dir"])
        again.close()


def test_query_authors():
    section("[9] 主页清单查询：分页 / 筛选 / 搜索 / 排序")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "q.db")
        db.init_schema()

        seeds = [
            ("SEC-Q-1", "会飞的猪", 12, 12, "", 1),
            ("SEC-Q-2", "慢慢爬的蜗牛", 30, 4, "", 1),
            ("SEC-Q-3", "掉线的鸽子", 6, 2, "采集失败", 1),
            # 停用行也带着 last_error（检测更新判「用户不存在」），它只能留在停用档
            ("SEC-Q-4", "退休的猫", 0, 0, "用户不存在", 0),
        ]
        for sec, nickname, total, done, error, enabled in seeds:
            row = db.upsert_author(sec_uid=sec, nickname=nickname, folder_name=nickname,
                                   homepage_url=f"https://www.douyin.com/user/{sec}")
            db.update_author(row["id"], total_works=total, downloaded_count=done,
                             last_error=error, enabled=enabled, sort_order=row["id"])

        page = db.query_authors(page=1, page_size=2)
        check("分页切得开", len(page["rows"]) == 2 and page["total"] == 4, str(page["total"]))
        check("页数算对", page["pages"] == 2, str(page["pages"]))
        check("越界页码回落到最后一页", db.query_authors(page=9, page_size=2)["page"] == 2)
        # 0 被当成"没传"→ 回落默认 20；负数才是"传了个非法值"→ 钳到 1
        check("page_size=0 回落默认值",
              db.query_authors(page=1, page_size=0)["page_size"] == 20,
              str(db.query_authors(page=1, page_size=0)["page_size"]))
        check("负数 page_size 被钳到 1",
              db.query_authors(page=1, page_size=-5)["page_size"] == 1,
              str(db.query_authors(page=1, page_size=-5)["page_size"]))
        check("page_size 上限被钳住",
              db.query_authors(page=1, page_size=9999)["page_size"] == 200)

        counts = db.query_authors()["counts"]
        check("档位计数：all", counts["all"] == 4, str(counts))
        check("档位计数：failed", counts["failed"] == 1, str(counts))
        check("档位计数：disabled", counts["disabled"] == 1, str(counts))
        check("档位计数：complete",
              counts["complete"] == sum(1 for s in seeds if s[2] > 0 and s[3] >= s[2]),
              str(counts))
        check("档位计数：incomplete",
              counts["complete"] + counts["incomplete"] == counts["all"], str(counts))

        failed = db.query_authors(status="failed")["rows"]
        check("failed 档位只出带错误的行",
              [r["sec_uid"] for r in failed] == ["SEC-Q-3"], str(failed))
        check("已停用的带错误行不同时出现在失败档",
              all(r["sec_uid"] != "SEC-Q-4" for r in failed), str(failed))
        disabled = db.query_authors(status="disabled")["rows"]
        check("disabled 档位收齐停用行（含带 last_error 的）",
              [r["sec_uid"] for r in disabled] == ["SEC-Q-4"], str(disabled))

        hit = db.query_authors(keyword="蜗牛")
        check("中文关键词能搜到", hit["total"] == 1, str(hit)[:160])
        check("搜不到时是空表", db.query_authors(keyword="没有这个作者")["rows"] == [])
        check("搜索覆盖 sec_uid",
              db.query_authors(keyword="SEC-Q-4")["total"] == 1)

        works = [r["total_works"] for r in db.query_authors(sort="works")["rows"]]
        check("按作品数降序", works == sorted(works, reverse=True), str(works))
        names = [r["nickname"] for r in db.query_authors(sort="nickname")["rows"]]
        check("按昵称排序是排好序的", names == sorted(names), str(names))
        check("非法排序值回落到默认",
              db.query_authors(sort="id; DROP TABLE author")["sort"] == "default")
        check("注入式排序值不会删表",
              db.query_authors(sort="id; DROP TABLE author")["total"] == 4)
        db.close()


def test_concurrent_read():
    """多线程共用一个库。

    本地 API 服务（app/server.py）是多 HTTP 线程共享一个 Runtime 的，读写都
    落在同一个 sqlite 连接上。sqlite3 的 cursor 是惰性的：execute() 之后要等
    fetchone() 才真正取，中间被另一个线程 execute 插队，前一个 cursor 就被覆盖，
    fetchone() 返回 None —— 真机表现为切到下载记录页时
    `task_run_count()` 抛 `TypeError: 'NoneType' object is not subscriptable`。
    """
    section("[10] 多线程并发读（本地 API 服务的实际形态）")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "c.db")
        db.init_schema()
        for i in range(5):
            db.start_task_run("home", f"https://x/{i}", f"任务{i}")

        errors: list = []
        results: list = []

        def reader():
            try:
                for _ in range(120):
                    n = db.task_run_count()
                    assert n == 5, f"count 变成了 {n}"
                    assert len(db.get_task_runs(limit=10)) == 5
                    assert db.download_record_count() == 0
                results.append(True)
            except Exception as exc:  # noqa: BLE001 - 任何异常都算失败
                errors.append(f"{type(exc).__name__}: {exc}")

        def writer():
            try:
                for i in range(30):
                    row = db.upsert_author(
                        sec_uid=f"SEC-C-{threading.get_ident()}-{i}",
                        nickname=f"并发{i}", folder_name=f"并发{i}",
                        homepage_url=f"https://www.douyin.com/user/{i}")
                    db.update_author(row["id"], total_works=i)
                results.append(True)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=reader) for _ in range(6)]
        threads += [threading.Thread(target=writer) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)

        check("并发读写没有抛异常", not errors, " / ".join(errors[:3]))
        check("所有线程都跑完", len(results) == 8, f"{len(results)}/8")
        check("并发后计数仍然正确", db.task_run_count() == 5, str(db.task_run_count()))
        db.close()


def test_records_runs_paging_and_delete():
    """下载记录 / 任务历史的分页与删除（界面的「下载记录」页）。

    这些方法是为服务端分页加的：offset 翻页、按 task_run_id 计数、
    单条删除、清空任务历史。约定「删任务不删作品记录」在这里钉死。
    """
    section("[11] 记录与任务的分页与删除")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "c.db")
        db.init_schema()

        run_a = db.start_task_run("home", "https://x/a", "任务甲")
        run_b = db.start_task_run("home", "https://x/b", "任务乙")
        for i in range(7):
            db.add_download_record(
                aweme_id=f"P-{i}", file_path=f"video/x/{i}.mp4",
                title=f"样例{i}", author_name="甲",
                task_run_id=run_a if i < 5 else run_b,
            )

        check("记录总数", db.download_record_count() == 7, str(db.download_record_count()))
        check("按任务计记录数", db.download_record_count(run_a) == 5,
              str(db.download_record_count(run_a)))

        page1 = db.get_download_records(limit=3)
        page2 = db.get_download_records(limit=3, offset=3)
        check("offset 翻页不重叠",
              {r["id"] for r in page1} & {r["id"] for r in page2} == set(),
              "两页出现了同一条记录")
        check("offset 翻页连续",
              page1[0]["id"] > page2[0]["id"] > page2[-1]["id"],
              "翻页顺序乱了")
        runs_page2 = db.get_task_runs(limit=1, offset=1)
        check("任务历史 offset 翻页", len(runs_page2) == 1 and runs_page2[0]["id"] == run_a,
              str(runs_page2))

        check("删除单条记录", db.delete_download_record(page1[0]["id"]) is True)
        check("删除不存在的记录返回 False", db.delete_download_record(99999) is False)
        check("删除后总数减一", db.download_record_count() == 6,
              str(db.download_record_count()))

        check("删除单条任务", db.delete_task_run(run_b) is True)
        check("删任务后作品记录仍在", db.download_record_count() == 6,
              str(db.download_record_count()))
        orphan = db.get_download_records(limit=10, aweme_id="P-5")
        check("被删任务的作品记录解除关联",
              orphan and orphan[0]["task_run_id"] is None, str(orphan)[:120])

        check("清空任务历史", db.clear_task_runs() == 1, "清空返回值不对")
        check("任务历史清零", db.task_run_count() == 0, str(db.task_run_count()))
        check("清任务历史不动作品记录", db.download_record_count() == 6,
              str(db.download_record_count()))
        db.close()


def test_bulk_records_and_cursor() -> None:
    """[13] 批量写记录 + 游标迭代位置。

    批量写是把「一批文件 = 一批 COMMIT」收成一次事务（见
    `ConfigDB.add_download_records`）；游标那条守的是"取过一行之后再迭代"
    不能从头重放（`_PrefetchedCursor` 自称接口与 sqlite3.Cursor 一致）。
    """
    section("[12] 批量写记录与游标迭代位置")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "c.db")
        db.init_schema()

        rows = [
            {"aweme_id": f"B-{i}", "media_type": "video",
             "file_path": f"video/b/{i}.mp4", "title": f"批量{i}",
             "author_name": "乙", "status": "success"}
            for i in range(20)
        ]
        written = db.add_download_records(rows)
        check("批量写入返回条数", written == 20, str(written))
        check("批量写入后记录总数", db.download_record_count() == 20,
              str(db.download_record_count()))

        # 同一 (作品, 文件) 再写一次是覆盖而不是新增，与单条版语义一致
        written = db.add_download_records([{**rows[0], "status": "failed"}])
        check("批量里的重复写是覆盖", written == 1 and db.download_record_count() == 20,
              str(db.download_record_count()))
        stored = db.get_download_records(limit=1, aweme_id="B-0")
        check("覆盖后状态跟着变", bool(stored) and stored[0]["status"] == "failed",
              str(stored)[:120])

        check("空批次直接返回 0", db.add_download_records([]) == 0)
        check("没有 aweme_id 的行被丢弃",
              db.add_download_records([{"aweme_id": "   "}]) == 0)

        raised = False
        try:
            db.add_download_records([{"aweme_id": "B-x", "media_type": "nope"}])
        except ValueError:
            raised = True
        check("批量里的非法媒体类型照样报错（不静默跳过）", raised)

        # 游标：fetchone 已经推进了读取位置，之后的迭代必须从那里继续
        cursor = db.conn.execute("SELECT aweme_id FROM download_record ORDER BY id")
        first = cursor.fetchone()["aweme_id"]
        rest = [row["aweme_id"] for row in cursor]
        check("fetchone 之后迭代不重放已取走的那行",
              first not in rest, f"first={first} 又出现在迭代结果里")
        check("迭代拿到剩余全部", len(rest) == 19, str(len(rest)))
        db.close()


if __name__ == "__main__":
    print("=" * 60)
    print("配置存储层测试（写操作均在临时库，不影响真实配置）")
    print("=" * 60)
    test_temp_db()
    test_real_db()
    test_schema_rollback_and_wal()
    test_inplace_upgrade()
    test_query_authors()
    test_concurrent_read()
    test_records_runs_paging_and_delete()
    test_bulk_records_and_cursor()
    finish()
