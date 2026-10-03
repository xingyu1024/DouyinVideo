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

写操作都在临时库与临时目录里，不碰真实数据。
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tools.test_service as ts  # noqa: E402
from core.domain import DOWNLOAD_KINDS, DownloadJob, DownloadResult  # noqa: E402
from core.storage import RECORD_MEDIA_TYPES, RECORD_STATUSES, ConfigDB  # noqa: E402

URL = "https://www.douyin.com/user/MS4wLjABAAAA"

PASSED = 0
FAILED: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASSED
    if ok:
        PASSED += 1
        print(f"  [OK]   {name}")
    else:
        FAILED.append(name)
        print(f"  [失败] {name}{(' -> ' + detail) if detail else ''}")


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
    print("\n[1] 下载后写入记录与任务历史")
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
        finally:
            service.close()
            service.db.close()


def scenario_image_album() -> None:
    print("\n[2] 图集：首图算作品本体，其余是组成文件")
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
        finally:
            service.close()
            service.db.close()


def scenario_dedupe() -> None:
    print("\n[3] 按作品去重（核心价值）")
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
    print("\n[4] 任务历史的计数是「本次」而不是累计")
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
    print("\n[5] 失败也留记录，且不写坏任务状态")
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
    print("\n[6] 取消的任务记成 cancelled")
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
    print("\n[7] 记录查询与清理")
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
    print("\n[8] 作品发布时间：新记录直接写、老记录靠跳过补齐、按它排序")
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
    `adapters/fetcher.py` 自带一份 MEDIA_KINDS，记录侧在 `core/storage.py` 是
    RECORD_MEDIA_TYPES。现在下载侧那份从 `core.domain.DOWNLOAD_KINDS` 派生，
    这里再把两张表互相钉住 —— 谁只改一边就会红。
    """
    print("\n[9] 类型白名单单源与写库校验")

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
    source = (ROOT / "core" / "services" / "download_service.py").read_text(
        encoding="utf-8")
    used = set(re.findall(r'kind="([^"]+)"', source))
    check("下载服务用到的 kind 都在白名单里", used <= set(DOWNLOAD_KINDS),
          f"白名单外的：{sorted(used - set(DOWNLOAD_KINDS))}")
    check("白名单里的每个 kind 都真被用到", used == set(DOWNLOAD_KINDS),
          f"没人用：{sorted(set(DOWNLOAD_KINDS) - used)}")

    with tempfile.TemporaryDirectory() as raw:
        db = ConfigDB(Path(raw) / "c.db")
        db.init_schema(auto_migrate=False)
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


if __name__ == "__main__":
    print("=" * 62)
    print("下载记录与任务历史测试（P2 数据层，写操作都在临时库）")
    print("=" * 62)
    scenario_record_written()
    scenario_image_album()
    scenario_dedupe()
    scenario_task_history_counts()
    scenario_failure_recorded()
    scenario_cancelled_run()
    scenario_record_reads()
    scenario_publish_time()
    scenario_kind_whitelist()

    print("\n" + "=" * 62)
    print(f"结果：通过 {PASSED} 项，失败 {len(FAILED)} 项")
    if FAILED:
        for name in FAILED:
            print(f"  - {name}")
    print("=" * 62)
    sys.exit(1 if FAILED else 0)
