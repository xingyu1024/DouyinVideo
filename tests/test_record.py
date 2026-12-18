# -*- coding: utf-8 -*-
"""
下载记录与任务历史测试（P2 数据层）。

三件事要守住：

1. **按作品去重**。以前判断「下过没有」靠 `os.path.exists(文件名)`，
   只要改了文件名模板或保存目录，同一个作品就会被重新下一遍。
   现在改成查 `download_record`，去重与文件名、路径彻底解耦。
2. **任务历史**。每次任务留下一条 `task_run`，记录状态与计数。
   注意 pool 的统计是跨任务累计的，必须靠基线差值算「本次」的量，
   否则第二条历史会把第一条的量也算进去。
3. **发布时间**。`download_record.published_at` 是后加的一列：新下载的作品写记录时
   直接带上，已有的老记录只能靠「重新采集时命中跳过」补齐。界面按它倒序，
   空值必须排到最后。
4. **类型白名单**。下载任务的 kind（`core.domain.DOWNLOAD_KINDS`）与记录的
   media_type（`core.storage.RECORD_MEDIA_TYPES`）是两张相关的表，写库时
   不在白名单里要报错，不能静默改写成 video（见 [9]）。
5. **筛选与排序**。作品记录页要能按主播筛、按「发布时间/下载时间 × 正序/倒序」
   四档排。两个维度都得走白名单（界面传来的键绝不进 SQL 拼接），且主播筛选
   要能与任务维度叠加（见 [10]）。
6. **断点续传原语**（2026-10-17）。`task_run.resumed_from` 记录"这条 run 续自谁"；
   启动时 `finish_orphan_task_runs()` 把崩溃留下的 `running` 结算成 `cancelled`（可续）；
   删父行时子的 `resumed_from` 置空；老库没有这一列时 `_ensure_columns` 原地补齐（见 [12]）。

写操作都在临时库与临时目录里，不碰真实数据。
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tests.test_service as ts  # noqa: E402
from core.domain import DOWNLOAD_KINDS, DownloadJob, DownloadResult  # noqa: E402
from core.storage import RECORD_MEDIA_TYPES, RECORD_STATUSES, ConfigDB  # noqa: E402

URL = "https://www.douyin.com/user/MS4wLjABAAAA"

from tests.testkit import check, finish, section  # noqa: E402


class FlakyFetcher(ts.FakeFetcher):
    """命中 fail_key 的任务直接失败，其余照常下载。"""

    def __init__(self, fail_key: str = "") -> None:
        super().__init__()
        self.fail_key = fail_key

    def download(self, job, observer=None, slot: int = 0, token=None):  # type: ignore[override]
        if self.fail_key and self.fail_key in job.dest:
            self.jobs.append(job)
            return DownloadResult(job=job, ok=False, error="模拟下载失败")
        return super().download(job, observer, slot, token)


def make(tmp: Path, browser, fetcher):
    return ts.make_service(tmp, browser, fetcher)


# ---------------------------------------------------------------- 场景


def scenario_record_written() -> None:
    section("[1] 下载后写入记录与任务历史")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme()])])
        fetcher = ts.FakeFetcher()
        service = make(tmp, browser, fetcher)
        try:
            service.download_home(URL)
            db = service.db

            rows = db.get_download_records()
            check("下载后产生了记录", len(rows) == 1, f"{len(rows)} 条：{rows}")
            row = rows[0] if rows else {}
            check("记录带作品 ID", row.get("aweme_id") == "1001", str(row))
            check("媒体类型是 video", row.get("media_type") == "video", str(row))
            check("状态是 success", row.get("status") == "success", str(row))
            check("文件大小已记录", row.get("file_size") == 4096, str(row))
            check("作者 sec_uid 已写入",
                  row.get("author_sec_uid") == "MS4wLjABAAAA", str(row))
            check("作者昵称已写入", row.get("author_name") == "测试作者", str(row))
            check("文件路径指向真实文件",
                  os.path.exists(str(row.get("file_path", ""))),
                  str(row.get("file_path")))

            runs = db.get_task_runs()
            check("产生了任务历史", len(runs) == 1, str(runs))
            run = runs[0] if runs else {}
            check("任务类型是 home", run.get("task_type") == "home", str(run))
            check("任务状态是 completed", run.get("status") == "completed", str(run))
            check("成功计数为 1", run.get("success_count") == 1, str(run))
            check("总计数为 1", run.get("total_count") == 1, str(run))
            check("记录了作者名", run.get("target_label") == "测试作者", str(run))
            check("起止时间都有",
                  bool(run.get("started_at")) and bool(run.get("finished_at")), str(run))
            check("下载记录挂到了这次任务上",
                  row.get("task_run_id") == run.get("id"),
                  f"{row.get('task_run_id')} vs {run.get('id')}")
            run2 = db.start_task_run("home", URL, "二次任务")
            db.add_download_record(aweme_id="1001", media_type="video",
                                   file_path=row.get("file_path", ""),
                                   task_run_id=run2)
            updated = db.get_download_records()[0]
            check("同键二次写入后 task_run_id 跟随最新任务",
                  updated.get("task_run_id") == run2,
                  f"{updated.get('task_run_id')} vs {run2}")
        finally:
            service.close()
            service.db.close()


def scenario_image_album() -> None:
    section("[2] 图集：首图算作品本体，其余是组成文件")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = ts.FakeBrowser(payloads=[ts.payload([ts.image_aweme()])])
        fetcher = ts.FakeFetcher()
        service = make(tmp, browser, fetcher)
        try:
            service.download_home(URL)
            rows = service.db.get_download_records()
            types = sorted(r["media_type"] for r in rows)
            check("两张图都进了记录", len(rows) == 2, f"{types}")
            check("恰好一条 image_album（首图）",
                  types.count("image_album") == 1, f"{types}")
            check("另一条记为 image",
                  types.count("image") == 1, f"{types}")

            # 去重只认主媒体：image 级别的记录不该让作品被当成"下过"
            ids = service.db.downloaded_aweme_ids(["2001"])
            check("主媒体记录让作品进入已下载集合", "2001" in ids, str(ids))

            # 反面对照：一部作品只有附属产物成功时，去重必须认它"没下过"，
            # 否则下一轮采集会把它整条跳过（决策记录 D10 说的就是这个）。
            extras = [service.db.add_download_record(
                aweme_id=f"D10-{kind}", media_type=kind,
                file_path=f"video/x/D10-{kind}.bin") for kind in
                ("image", "cover", "music", "avatar")]
            missed = service.db.downloaded_aweme_ids(
                [f"D10-{kind}" for kind in ("image", "cover", "music", "avatar")])
            check("只有附属产物成功不算下过", missed == set(), str(missed))
            partial = service.db.add_download_record(
                aweme_id="D10-PARTIAL", media_type="video", status="partial",
                file_path="video/x/D10-PARTIAL.mp4")
            check("主媒体但状态不是 success 也不算",
                  service.db.downloaded_aweme_ids(["D10-PARTIAL"]) == set())
            for rid in [*extras, partial]:
                service.db.delete_download_record(rid)
        finally:
            service.close()
            service.db.close()


def scenario_dedupe() -> None:
    section("[3] 按作品去重（核心价值）")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)

        first = ts.FakeFetcher()
        s1 = make(tmp, ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme()])]), first)
        try:
            s1.download_home(URL)
            check("第一次正常下载", len(first.jobs) == 1, f"{len(first.jobs)} 个任务")
        finally:
            s1.close()
            s1.db.close()

        # 第二次：同一批作品，一个字都没改
        second = ts.FakeFetcher()
        s2 = make(tmp, ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme()])]), second)
        try:
            s2.download_home(URL)
            check("第二次完全跳过，不再下载", len(second.jobs) == 0,
                  f"还是下了 {len(second.jobs)} 个：{[j.dest for j in second.jobs]}")
            runs = s2.db.get_task_runs(1)
            check("跳过的作品计入任务历史的 skipped_count",
                  bool(runs) and runs[0]["skipped_count"] >= 1, str(runs))
            check("这次没有成功下载",
                  bool(runs) and runs[0]["success_count"] == 0, str(runs))

            # 关键场景：改文件名模板。以前这样会全量重下一遍，现在应该仍然跳过
            s2.db.save_name_rule(video_name="%id_%desc")
            third = ts.FakeFetcher()
            s2.fetcher = third
            s2.pool = None            # 让下载池用新的 fetcher 重建
            # 换一个新浏览器：上一次采集已经把它的数据取空了
            s2.browser = ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme()])])
            s2.apply_settings()
            s2.download_home(URL)
            check("改了文件名模板后依然不重复下载", len(third.jobs) == 0,
                  f"重下了 {len(third.jobs)} 个：{[j.dest for j in third.jobs]}")
        finally:
            s2.close()
            s2.db.close()


def scenario_task_history_counts() -> None:
    section("[4] 任务历史的计数是「本次」而不是累计")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)

        f1 = ts.FakeFetcher()
        s1 = make(tmp, ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme("3001")])]), f1)
        try:
            s1.download_home(URL)
        finally:
            s1.close()
            s1.db.close()

        f2 = ts.FakeFetcher()
        s2 = make(tmp, ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme("3002")])]), f2)
        try:
            s2.download_home(URL)
            runs = s2.db.get_task_runs()
            check("两条任务历史", len(runs) == 2, str(len(runs)))
            latest, earlier = runs[0], runs[1]
            check("第二条历史只算本次的 1 个文件",
                  latest["success_count"] == 1, str(latest))
            check("第一条历史没有被累加", earlier["success_count"] == 1, str(earlier))
            check("两条历史的文件数不相等（说明没串数据）",
                  latest["total_count"] == 1 and earlier["total_count"] == 1,
                  f"{latest} / {earlier}")
        finally:
            s2.close()
            s2.db.close()


def scenario_failure_recorded() -> None:
    section("[5] 失败也留记录，且不写坏任务状态")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        fetcher = FlakyFetcher(fail_key=".mp4")
        service = make(tmp, ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme()])]),
                       fetcher)
        try:
            service.download_home(URL)
            rows = service.db.get_download_records()
            check("失败也写了记录", len(rows) == 1, str(rows))
            row = rows[0] if rows else {}
            check("状态是 failed", row.get("status") == "failed", str(row))
            check("错误原因已记录", "模拟下载失败" in str(row.get("error_message")),
                  str(row.get("error_message")))

            runs = service.db.get_task_runs(1)
            check("任务状态标记为 failed",
                  bool(runs) and runs[0]["status"] == "failed", str(runs))
            check("只有成功记录才算已下载",
                  service.db.downloaded_aweme_ids(["1001"]) == set())
        finally:
            service.close()
            service.db.close()


def scenario_cancelled_run() -> None:
    section("[6] 取消的任务记成 cancelled")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme()])])
        service = make(tmp, browser, ts.FakeFetcher())
        try:
            # 在任务开始前就按下停止：收尾时应该落成 cancelled
            original = service._begin_task_run

            def begin_then_cancel(mode: str, url: str, label: str) -> None:
                original(mode, url, label)
                service.token.cancel()

            service._begin_task_run = begin_then_cancel  # type: ignore[assignment]
            service.download_home(URL)
            runs = service.db.get_task_runs(1)
            check("取消的任务记为 cancelled",
                  bool(runs) and runs[0]["status"] == "cancelled", str(runs))
        finally:
            service.close()
            service.db.close()


def scenario_record_reads() -> None:
    section("[7] 记录查询与清理")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme()])])
        service = make(tmp, browser, ts.FakeFetcher())
        try:
            service.download_home(URL)
            db = service.db
            check("按作品 ID 查得到", len(db.get_download_records(aweme_id="1001")) == 1)
            check("查不到的返回空", db.get_download_records(aweme_id="9999") == [])
            check("计数正确", db.download_record_count() == 1)
            removed = db.clear_download_records()
            check("清空后条数为 0",
                  removed == 1 and db.download_record_count() == 0, str(removed))
            check("清空后去重集合也空了",
                  db.downloaded_aweme_ids(["1001"]) == set())
        finally:
            service.close()
            service.db.close()


def scenario_publish_time() -> None:
    section("[8] 作品发布时间：新记录直接写、老记录靠跳过补齐、按它排序")
    stamp = 1700000000
    expect = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp))
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)

        # 模拟"这一列是后加的"：先塞一条没有发布时间的记录
        seed = make(tmp, ts.FakeBrowser(payloads=[]), ts.FakeFetcher())
        try:
            seed.db.add_download_record(aweme_id="7001", file_path="video/x/7001.mp4",
                                        title="老记录", author_sec_uid="MS4wLjABAAAA",
                                        author_name="测试作者")
            old = seed.db.get_download_records(aweme_id="7001")[0]
            check("老记录没有发布时间", old["published_at"] == "", str(old))
        finally:
            seed.close()
            seed.db.close()

        # 重新采集：这条作品命中「已下载跳过」，发布时间应当被补进去
        f1 = ts.FakeFetcher()
        s1 = make(tmp, ts.FakeBrowser(
            payloads=[ts.payload([ts.video_aweme("7001", create_time=stamp)])]), f1)
        try:
            s1.download_home(URL)
            row = s1.db.get_download_records(aweme_id="7001")[0]
            check("跳过已下载时也把发布时间补齐", row["published_at"] == expect, str(row))
            check("补时间不算重新下载", not f1.jobs, str(f1.jobs))
        finally:
            s1.close()
            s1.db.close()

        # 新下载的作品：写记录时直接带上发布时间
        s2 = make(tmp, ts.FakeBrowser(
            payloads=[ts.payload([ts.video_aweme("7002", create_time=stamp)])]),
            ts.FakeFetcher())
        try:
            s2.download_home(URL)
            row = s2.db.get_download_records(aweme_id="7002")[0]
            check("新下载的记录自带发布时间", row["published_at"] == expect, str(row))
        finally:
            s2.close()
            s2.db.close()

        # 排序档位
        s3 = make(tmp, ts.FakeBrowser(payloads=[]), ts.FakeFetcher())
        db = s3.db
        try:
            db.add_download_record(aweme_id="8001", file_path="video/x/8001.mp4",
                                   published_at="2024-06-01 10:00:00")
            db.add_download_record(aweme_id="8002", file_path="video/x/8002.mp4",
                                   published_at="2024-01-01 10:00:00")
            db.add_download_record(aweme_id="8003", file_path="video/x/8003.mp4")
            by_pub = [r["aweme_id"] for r in db.get_download_records(order="published")]
            check("作品记录按发布时间倒序", by_pub[:2] == ["8001", "8002"], str(by_pub))
            check("还没发布时间的排最后", by_pub[-1] == "8003", str(by_pub))
            by_dl = [r["aweme_id"] for r in db.get_download_records(order="downloaded")]
            check("下载时间那一档仍是后下的在前", by_dl[:2] == ["8003", "8002"], str(by_dl))
            check("脏排序键回落到默认档（不进 SQL）",
                  [r["aweme_id"] for r in
                   db.get_download_records(order="id; DROP TABLE download_record")] == by_dl)
            check("表还在", db.download_record_count() == len(by_dl))
        finally:
            s3.close()
            s3.db.close()


def scenario_kind_whitelist() -> None:
    """[9] 下载 kind 与记录 media_type 的白名单口径一致，写错值直接报错。

    D48 那类漂移的病根是"同一个枚举抄了两份"：下载侧原来在
    `adapters/fetcher.py` 自带一份 MEDIA_KINDS，记录侧在
    `core/storage/constants.py` 是
    RECORD_MEDIA_TYPES。现在下载侧那份从 `core.domain.DOWNLOAD_KINDS` 派生，
    这里再把两张表互相钉住 —— 谁只改一边就会红。
    """
    section("[9] 类型白名单单源与写库校验")

    check("下载 kind 都在记录白名单里",
          set(DOWNLOAD_KINDS) <= set(RECORD_MEDIA_TYPES),
          f"记录侧没有：{sorted(set(DOWNLOAD_KINDS) - set(RECORD_MEDIA_TYPES))}")
    check("记录白名单只比下载 kind 多 image_album",
          set(RECORD_MEDIA_TYPES) - set(DOWNLOAD_KINDS) == {"image_album"},
          str(sorted(set(RECORD_MEDIA_TYPES) - set(DOWNLOAD_KINDS))))
    check("DownloadJob 默认 kind 合法",
          DownloadJob(url="", dest="x").kind in DOWNLOAD_KINDS,
          DownloadJob(url="", dest="x").kind)

    # 下载服务里出现的 kind 字面量：不能有白名单外的，也不能漏掉白名单里的
    # （漏掉说明那个 kind 已经没人用，白名单该跟着收）
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted((ROOT / "core" / "services" / "download_service").glob("*.py"))
    )
    used = set(re.findall(r'kind="([^"]+)"', source))
    check("下载服务用到的 kind 都在白名单里", used <= set(DOWNLOAD_KINDS),
          f"白名单外的：{sorted(used - set(DOWNLOAD_KINDS))}")
    check("白名单里的每个 kind 都真被用到", used == set(DOWNLOAD_KINDS),
          f"没人用：{sorted(set(DOWNLOAD_KINDS) - used)}")

    with tempfile.TemporaryDirectory() as raw:
        db = ConfigDB(Path(raw) / "c.db")
        db.init_schema()
        try:
            for bad in ("other", "", "mp4", "VIDEO"):
                try:
                    db.add_download_record(aweme_id=f"K-{bad}", media_type=bad)
                    raised = False
                except ValueError:
                    raised = True
                check(f"非法 media_type {bad!r} 直接报错", raised, "被静默接受了")

            try:
                db.add_download_record(aweme_id="K-status", status="done")
                raised = False
            except ValueError:
                raised = True
            check("非法 status 直接报错", raised, "被静默接受了")
            check("非法值一条都没落库", db.download_record_count() == 0,
                  str(db.download_record_count()))

            # 合法值照常写：六个记录类型 + 四种状态
            for index, media_type in enumerate(RECORD_MEDIA_TYPES):
                db.add_download_record(aweme_id=f"OK-{index}", media_type=media_type,
                                       file_path=f"video/x/{index}.mp4")
            for index, status in enumerate(RECORD_STATUSES):
                db.add_download_record(aweme_id=f"ST-{index}", status=status,
                                       file_path=f"video/x/st{index}.mp4")
            check("合法值全部照常写入",
                  db.download_record_count() == len(RECORD_MEDIA_TYPES) + len(RECORD_STATUSES),
                  str(db.download_record_count()))
        finally:
            db.close()


def scenario_record_filters() -> None:
    """[10] 作品记录页的排序四档与「按主播筛选」。

    三件事要守住：

    1. 排序是「字段 × 方向」共四档，方向也走白名单 —— 脏值回落，不进 SQL。
    2. 主播筛选能与任务维度**叠加**：界面从任务历史跳进来之后再按主播收窄，
       是这次特意支持的路径，不能被写成互斥分支。
    3. 主播键优先 sec_uid，但早期建档失败那批老数据它是空串，只能退化按昵称。
       两条路必须分开走：uid 为空时若还写成 `author_sec_uid = '' OR …`，
       这一项会把库里**所有**老数据一锅端，而不是只挑出这位主播的。
    """
    section("[10] 作品记录：排序四档 + 按主播筛选")
    with tempfile.TemporaryDirectory() as raw:
        db = ConfigDB(Path(raw) / "c.db")
        db.init_schema()
        try:
            run_a = db.start_task_run("home", URL, "任务A")
            run_b = db.start_task_run("home", URL, "任务B")

            # 甲/乙 有 sec_uid；丙/丁 是「建档失败」那批老数据，uid 为空串。
            # 丙丁必须同时在场：只测一个人的话，"空 uid 一锅端" 这个 bug 看不出来。
            rows = [
                ("F-1", run_a, "UID_X", "甲", "2024-03-01 10:00:00"),
                ("F-2", run_a, "UID_X", "甲", "2024-01-01 10:00:00"),
                ("F-3", run_a, "UID_Y", "乙", "2024-05-01 10:00:00"),
                ("F-4", run_b, "", "丙", "2024-02-01 10:00:00"),
                ("F-5", run_b, "", "丁", "2024-04-01 10:00:00"),
                # 没有作者信息的记录（单条作品下载没带作者）：不进下拉选项，
                # 但仍然算在总数里，也仍然参与排序。
                ("F-6", run_b, "", "", ""),
            ]
            for aweme_id, run, uid, name, published in rows:
                db.add_download_record(aweme_id=aweme_id, task_run_id=run,
                                       author_sec_uid=uid, author_name=name,
                                       published_at=published,
                                       file_path=f"video/x/{aweme_id}.mp4")

            ids = lambda **kw: [r["aweme_id"] for r in db.get_download_records(**kw)]  # noqa: E731

            # 插入顺序即 id 顺序，downloaded_at 同秒时靠 id 兜底 —— 两个方向都可预期
            check("发布时间 · 新到旧",
                  ids(order="published", direction="desc")
                  == ["F-3", "F-5", "F-1", "F-4", "F-2", "F-6"],
                  str(ids(order="published", direction="desc")))
            check("发布时间 · 旧到新（空值沉到最前）",
                  ids(order="published", direction="asc")
                  == ["F-6", "F-2", "F-4", "F-1", "F-5", "F-3"],
                  str(ids(order="published", direction="asc")))
            check("下载时间 · 新到旧",
                  ids(order="downloaded", direction="desc")
                  == ["F-6", "F-5", "F-4", "F-3", "F-2", "F-1"],
                  str(ids(order="downloaded", direction="desc")))
            check("下载时间 · 旧到新",
                  ids(order="downloaded", direction="asc")
                  == ["F-1", "F-2", "F-3", "F-4", "F-5", "F-6"],
                  str(ids(order="downloaded", direction="asc")))

            check("脏方向回落到倒序（不进 SQL）",
                  ids(order="published", direction="asc; DROP TABLE download_record")
                  == ids(order="published", direction="desc"))
            check("脏字段回落到下载时间",
                  ids(order="1=1; --", direction="asc") == ids(order="downloaded", direction="asc"))
            check("表还在", db.download_record_count() == 6, str(db.download_record_count()))

            # —— 按主播筛选 ——
            # 显式带上排序档位：默认档是「下载时间倒序」，不写清楚的话这条断言
            # 读起来像在测顺序，其实要测的是筛没筛对。
            by_uid = ids(author_uid="UID_X", order="published", direction="desc")
            check("按 sec_uid 筛", by_uid == ["F-1", "F-2"], str(by_uid))
            only_bing = ids(author_name="丙")
            check("sec_uid 为空时退化按昵称筛", only_bing == ["F-4"], str(only_bing))
            check("空 uid 不会把别的老数据一锅端", "F-5" not in only_bing and "F-6" not in only_bing,
                  str(only_bing))

            # —— 两个维度叠加 ——
            check("任务 + 主播同时生效",
                  ids(task_run_id=run_a, author_uid="UID_Y") == ["F-3"],
                  str(ids(task_run_id=run_a, author_uid="UID_Y")))
            check("叠加后没交集就是空",
                  ids(task_run_id=run_b, author_uid="UID_X") == [],
                  str(ids(task_run_id=run_b, author_uid="UID_X")))

            # —— 计数必须和行数同一套条件，否则界面算出来的页数是错的 ——
            for label, kw in [("全表", {}), ("按主播", {"author_uid": "UID_X"}),
                              ("按昵称", {"author_name": "丙"}),
                              ("按任务", {"task_run_id": run_b}),
                              ("任务+主播", {"task_run_id": run_a, "author_uid": "UID_X"})]:
                count = db.download_record_count(**kw)
                got = db.get_download_records(limit=100, **kw)
                check(f"计数与行数一致（{label}）", count == len(got), f"{count} vs {len(got)}")

            # —— 筛选下翻页 ——
            page1 = db.get_download_records(limit=1, offset=0, author_uid="UID_X",
                                            order="published", direction="desc")
            page2 = db.get_download_records(limit=1, offset=1, author_uid="UID_X",
                                            order="published", direction="desc")
            check("筛选后翻页不串行",
                  [r["aweme_id"] for r in page1 + page2] == ["F-1", "F-2"],
                  str([r["aweme_id"] for r in page1 + page2]))

            # —— 下拉选项 ——
            options = db.list_record_authors()
            got = {(o["sec_uid"], o["name"]): o["count"] for o in options}
            check("下拉选项按 (uid, 昵称) 归并且带条数",
                  got == {("UID_X", "甲"): 2, ("UID_Y", "乙"): 1,
                          ("", "丙"): 1, ("", "丁"): 1},
                  str(got))
            check("没有昵称的记录不进选项",
                  all(o["name"] for o in options), str(options))
            check("条数多的排前面", options[0]["name"] == "甲", str(options))
            # —— 下拉上限与「该有多少项」（T13）——
            head = db.list_record_authors(limit=2)
            check("下拉限量生效，且顺序与不限量时一致（截断的总是尾部）",
                  len(head) == 2 and head == options[:2],
                  f"{[o['name'] for o in head]} vs {[o['name'] for o in options[:2]]}")
            check("record_author_total 报的是该有的项数，不受 limit 影响",
                  db.record_author_total() == len(options) == 4,
                  f"{db.record_author_total()} / {len(options)}")
            check("limit<=0 表示不限（内部调用与测试用）",
                  len(db.list_record_authors(limit=0)) == 4)
        finally:
            db.close()


def scenario_media_types() -> None:
    """[11] 媒体库：按类型筛（参数是一组）与类型总览计数。

    三件事要守住：

    1. `media_types` 收的是**一组**而不是一个值。界面把六种类型并成
       「视频 / 图片 / 音频 / 其他」四档，其中「图片」要同时盖 `image_album`
       （图集代表行）与 `image`（图集内第 2 张起）—— 单值参数做不出这件事。
    2. 白名单在**存储层再滤一遍**。接口层已经滤过，但这里拼进 SQL 的只许是
       白名单里的字面量（界面传来的键绝不进拼接）；全部非法时等于不筛，
       与 `authors_payload` 的 `status` 同一套「脏值回落」规矩。
    3. 类型计数是**全库** GROUP BY，不跟着当前筛的那一档走 —— 跟着筛就永远只
       显示选中那一档的数字，页头那句「共 409 个」立刻变成一句废话。
    """
    section("[11] 媒体库：按类型筛（一组值）+ 类型总览")
    with tempfile.TemporaryDirectory() as raw:
        db = ConfigDB(Path(raw) / "c.db")
        db.init_schema()
        try:
            plan = [
                ("M-1", "video"),
                ("M-2", "video"),
                ("M-3", "video"),
                ("M-4", "image_album"),
                ("M-5", "image"),
                ("M-6", "music"),
                ("M-7", "cover"),
            ]
            for aweme_id, kind in plan:
                db.add_download_record(aweme_id=aweme_id, media_type=kind,
                                       file_path=f"video/x/{aweme_id}.bin")

            ids = lambda **kw: sorted(r["aweme_id"] for r in  # noqa: E731
                                      db.get_download_records(limit=100, **kw))

            check("不筛就是全部", len(ids()) == 7, str(ids()))
            check("单类型筛",
                  ids(media_types=["video"]) == ["M-1", "M-2", "M-3"],
                  str(ids(media_types=["video"])))
            check("一组类型并成一个档（图集 = image_album + image）",
                  ids(media_types=["image_album", "image"]) == ["M-4", "M-5"],
                  str(ids(media_types=["image_album", "image"])))
            check("白名单外的值被丢掉，剩一个照样筛",
                  ids(media_types=["music", "exe"]) == ["M-6"],
                  str(ids(media_types=["music", "exe"])))
            check("一个合法值都不剩就等于不筛",
                  len(ids(media_types=["exe", "' OR 1=1 --"])) == 7,
                  str(ids(media_types=["exe", "' OR 1=1 --"])))
            check("空列表等于不筛", len(ids(media_types=[])) == 7, str(ids(media_types=[])))

            # 计数必须跟行数同一套条件，否则界面按它算出来的页数跟实际翻不到
            for label, kw in [("不筛", {}), ("video", {"media_types": ["video"]}),
                              ("图片档", {"media_types": ["image_album", "image"]}),
                              ("非法值", {"media_types": ["exe"]})]:
                check(f"筛选下计数与行数一致（{label}）",
                      db.download_record_count(**kw) == len(ids(**kw)),
                      f"{db.download_record_count(**kw)} vs {len(ids(**kw))}")

            counts = db.record_type_counts()
            check("类型计数是全库 GROUP BY（各档加回总数）",
                  sum(counts.values()) == 7 and counts.get("video") == 3
                  and counts.get("image_album") == 1 and counts.get("image") == 1
                  and counts.get("music") == 1 and counts.get("cover") == 1,
                  str(counts))
        finally:
            db.close()

        # 一条记录都没有时不能抛异常：媒体库页头照样要渲染
        empty = ConfigDB(Path(raw) / "empty.db")
        empty.init_schema()
        try:
            check("空库的类型计数是空字典", empty.record_type_counts() == {},
                  str(empty.record_type_counts()))
        finally:
            empty.close()


def scenario_quality_upgrade() -> None:
    """[3b] 画质升级重采：开最佳画质才能升、关着绝不覆盖（防降级）、图集不升。

    去重原本只认 `aweme_id`（下过就跳），所以 D125 让最佳画质能拿到 4K 之后，
    已下过的老作品并不会被回头升级。这一节钉住新加的那一档：这次解析到的分辨率
    **高于库里已下到的**才放行重下并就地覆盖；同时守住关最佳画质时的降级闸门。
    """
    section("[3b] 画质升级重采（开最佳画质才升、关着不降级）")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)

        # 造一条"以前只下到 1080"的成功记录，模拟历史低画质数据（不下载，直接塞）
        seed = make(tmp, ts.FakeBrowser(payloads=[]), ts.FakeFetcher())
        try:
            seed.db.add_download_record(
                aweme_id="1001", media_type="video", status="success",
                file_path="video/主页/测试作者/low_1001.mp4", width=720, height=1080)
            heights = seed.db.downloaded_video_heights(["1001"])
            check("已下高度读得出来", heights.get("1001") == 1080, str(heights))
        finally:
            seed.close()
            seed.db.close()

        # 开最佳画质重采：video_aweme() 是 1920 > 1080 → 升级，任务带 overwrite
        up = ts.FakeFetcher()
        s = make(tmp, ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme("1001")])]), up)
        try:
            s.db.save_download_settings(force_best_quality=1)
            s.apply_settings()
            s.download_home(URL)
            vids = [j for j in up.jobs if j.kind == "video"]
            check("更高清时确实重下（没被去重跳过）", len(vids) == 1,
                  str([j.dest for j in up.jobs]))
            check("重下的视频任务带覆盖标记",
                  bool(vids) and vids[0].overwrite,
                  str(vids[0].overwrite if vids else None))
            check("升级不计入跳过数", s._skipped_aweme_count == 0,
                  str(s._skipped_aweme_count))
            check("升级后已下高度刷新到 1920",
                  s.db.downloaded_video_heights(["1001"]).get("1001") == 1920,
                  str(s.db.downloaded_video_heights(["1001"])))
        finally:
            s.close()
            s.db.close()

        # 关最佳画质再采：命中纯去重跳过，绝不重下（否则会用默认档盖掉高清 = 降级）
        guard = ts.FakeFetcher()
        g = make(tmp, ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme("1001")])]), guard)
        try:
            g.db.save_download_settings(force_best_quality=0)
            g.apply_settings()
            g.download_home(URL)
            check("关最佳画质时已下过的不重下（防降级）", not guard.jobs,
                  str([j.dest for j in guard.jobs]))
        finally:
            g.close()
            g.db.close()


def scenario_resume_primitives() -> None:
    """[12] 断点续传的数据层原语（T01）。

    四件事各自带反向：

    1. `resumed_from` 读写：续跑落库可读回，不传是 NULL；
    2. 孤儿结算：只把 `running` 收成 `cancelled`（已收尾两行的
       `finished_at` **不被改写** —— 反向），且幂等（二次返回 `[]`）；
    3. 删父行：子的 `resumed_from` 置空、子行与它的作品记录都还在；
    4. 老库升级：没有这一列时 `_ensure_columns` 原地补齐，既有行可读、默认 NULL。
    """
    section("[12] 断点续传原语：resumed_from / 孤儿结算 / 删父置空 / 老库升级")
    with tempfile.TemporaryDirectory() as raw:
        db = ConfigDB(Path(raw) / "c.db")
        db.init_schema()
        try:
            # —— ① resumed_from 读写 ——
            plain = db.start_task_run("home", "https://x/1", "原生任务")
            row = db.get_task_run(plain)
            check("不传 resumed_from 时是 NULL",
                  bool(row) and row["resumed_from"] is None, str(row))
            child = db.start_task_run("home", "https://x/1", "续跑任务",
                                      resumed_from=plain)
            row = db.get_task_run(child)
            check("resumed_from 落库后可读回",
                  bool(row) and row["resumed_from"] == plain, str(row))
            check("get_task_run 查不到时返回 None", db.get_task_run(99999) is None)

            # —— ② 孤儿结算（含反向与幂等）——
            # ① 里那两行先收尾：孤儿结算收的是**全部** running 行，
            # 不先把它们结束掉，判据就分不清"只收该收的那条"没有
            db.finish_task_run(plain, status="completed")
            db.finish_task_run(child, status="completed")
            running = db.start_task_run("home", "https://x/running", "跑着就崩了")
            done = db.start_task_run("home", "https://x/done", "跑完的")
            db.finish_task_run(done, status="completed")
            stopped = db.start_task_run("home", "https://x/stopped", "停过的")
            db.finish_task_run(stopped, status="cancelled")
            done_at = db.get_task_run(done)["finished_at"]
            stopped_at = db.get_task_run(stopped)["finished_at"]

            settled = db.finish_orphan_task_runs()
            check("孤儿结算只收 running 那条", settled == [running], str(settled))
            row = db.get_task_run(running)
            check("running 被结算成 cancelled（可续）",
                  bool(row) and row["status"] == "cancelled", str(row))
            check("结算时补上 finished_at", bool(row) and bool(row["finished_at"]),
                  str(row))
            check("completed 行的 finished_at 不被改写（反向）",
                  db.get_task_run(done)["finished_at"] == done_at,
                  str(db.get_task_run(done)))
            check("cancelled 行的 finished_at 不被改写（反向）",
                  db.get_task_run(stopped)["finished_at"] == stopped_at,
                  str(db.get_task_run(stopped)))
            check("completed 行状态不变（反向）",
                  db.get_task_run(done)["status"] == "completed")
            check("二次调用返回空列表（幂等）", db.finish_orphan_task_runs() == [])
        finally:
            db.close()

    # —— ③ 删父行：子的 resumed_from 置空、子行本身还在 ——
    with tempfile.TemporaryDirectory() as raw:
        db = ConfigDB(Path(raw) / "c.db")
        db.init_schema()
        try:
            parent = db.start_task_run("home", "https://x/p", "父")
            child = db.start_task_run("home", "https://x/p", "子", resumed_from=parent)
            db.add_download_record(aweme_id="R-1", task_run_id=child,
                                   file_path="video/x/R-1.mp4")
            check("删父行返回 True", db.delete_task_run(parent) is True)
            row = db.get_task_run(child)
            check("子行本身还在", row is not None, str(row))
            check("子的 resumed_from 被置空",
                  bool(row) and row["resumed_from"] is None, str(row))
            rec = db.get_download_records(aweme_id="R-1")[0]
            check("子的作品记录关联不动", rec["task_run_id"] == child, str(rec))
            check("删不存在的行返回 False", db.delete_task_run(99999) is False)
        finally:
            db.close()

    # —— ④ 老库没有 resumed_from 列：打开后补齐、既有行可读 ——
    with tempfile.TemporaryDirectory() as raw:
        path = Path(raw) / "old.db"
        db = ConfigDB(path)
        db.init_schema()
        legacy = db.start_task_run("home", "https://x/legacy", "老库里的行")
        db.close()

        # 手工造出"老版本"的样子：把新加的列拿掉（与 test_storage 的
        # author.save_dir 同一手法——DROP COLUMN 只动结构，不动数据）
        bare = sqlite3.connect(path)
        bare.execute("ALTER TABLE task_run DROP COLUMN resumed_from")
        bare.commit()
        stripped = [r[1] for r in bare.execute("PRAGMA table_info(task_run)")]
        bare.close()
        check("造出缺 resumed_from 的老库", "resumed_from" not in stripped,
              str(stripped))

        again = ConfigDB(path)
        again.init_schema()
        try:
            columns = [r[1] for r in again.conn.execute("PRAGMA table_info(task_run)")]
            check("resumed_from 列被自动补回（不重建表）",
                  "resumed_from" in columns, str(columns))
            row = again.get_task_run(legacy)
            check("老行补列后可读，且默认 NULL",
                  row is not None and row["resumed_from"] is None, str(row))
            fresh = again.start_task_run("home", "https://x/fresh", "补列后新开")
            check("补列后新开的行照旧是 NULL",
                  again.get_task_run(fresh)["resumed_from"] is None)
            linked = again.start_task_run("home", "https://x/fresh", "补列后续跑",
                                          resumed_from=legacy)
            check("补列后续跑关系可写可读",
                  again.get_task_run(linked)["resumed_from"] == legacy)
        finally:
            again.close()


if __name__ == "__main__":
    print("=" * 62)
    print("下载记录与任务历史测试（P2 数据层，写操作都在临时库）")
    print("=" * 62)
    scenario_record_written()
    scenario_image_album()
    scenario_dedupe()
    scenario_quality_upgrade()
    scenario_task_history_counts()
    scenario_failure_recorded()
    scenario_cancelled_run()
    scenario_record_reads()
    scenario_publish_time()
    scenario_kind_whitelist()
    scenario_record_filters()
    scenario_media_types()
    scenario_resume_primitives()

    finish()
