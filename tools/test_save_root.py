# -*- coding: utf-8 -*-
"""保存根目录锚定测试：写下来的文件必须落在数据根里（打包设计稿 M2b）。

拆根（M2a）之后，读取侧一律按 DATA_ROOT 还原相对路径，但写入侧一直把相对串
直接交给 OS —— 真正的根是 **CWD**。源码态 CWD 恰好等于仓库根，两边看不出来；
冻结态 exe 的工作目录是用户点开它的地方，下载产物就会散到数据根以外，
于是「下载记录里的文件」和「下载的文件」不再是同一个东西。

这里守三件事：
1. 相对 save_dir 的产物落在数据根下，且绝不落在 CWD；
2. 落库的 `file_path` 仍是相对数据根的串（格式不变，历史记录才不失效）；
3. CWD 恰好等于数据根时，`data_path()` 与改造前的相对解析逐字相同。

运行：.venv/Scripts/python.exe tools/test_save_root.py
"""

from __future__ import annotations

import contextlib
import importlib
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import core.paths as paths  # noqa: E402
import tools.test_service as ts  # noqa: E402
from core.services.author_service import AuthorRegistry  # noqa: E402
from core.storage import ConfigDB  # noqa: E402

URL = "https://www.douyin.com/user/MS4wLjABAAAA"

PASSED = 0
FAILED = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if ok:
        PASSED += 1
        print(f"  [OK]   {name}")
    else:
        FAILED += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


@contextlib.contextmanager
def data_root_at(target: Path, cwd: str = ""):
    """把数据根指到 target（可选地把 CWD 挪到别处），退出时还原。

    必须走 reload：core.paths 在导入时就把根算成模块级常量。
    用 reload 而不是改模块属性，是因为 _data_root 里 DY_DATA_ROOT 优先级
    本身也是被测行为之一。
    """
    saved_env = os.environ.get("DY_DATA_ROOT")
    saved_cwd = os.getcwd()
    try:
        os.environ["DY_DATA_ROOT"] = str(target)
        module = importlib.reload(paths)
        if cwd:
            os.chdir(cwd)
        yield module
    finally:
        os.chdir(saved_cwd)
        if saved_env is None:
            os.environ.pop("DY_DATA_ROOT", None)
        else:
            os.environ["DY_DATA_ROOT"] = saved_env
        importlib.reload(paths)


def make_service(db_dir: Path, save_dir: str):
    """save_dir 故意传相对串：这正是过去按 CWD 解析的那条路。"""
    browser = ts.FakeBrowser(payloads=[ts.payload([ts.video_aweme()])])
    fetcher = ts.FakeFetcher()
    db = ConfigDB(db_dir / "test.db")
    db.init_schema(auto_migrate=False)
    db.save_download_settings(save_dir=save_dir, thread_count=1)
    service = ts.DownloadService(browser=browser, fetcher=fetcher, db=db,
                                context=ts.CallbackContext())
    return service, fetcher


# ============================================================ 锚点函数


def test_anchor_helpers():
    print("\n【1】data_path / to_data_relative：锚点的两条方向")
    with tempfile.TemporaryDirectory() as raw:
        target = Path(raw) / "data"
        target.mkdir()
        with data_root_at(target):
            rel = os.path.join("video", "主页", "测试作者")
            check("相对路径补上数据根",
                  paths.data_path(rel) == str(target / rel), paths.data_path(rel))
            check("绝对路径原样返回（覆写过的保存位置不受影响）",
                  paths.data_path(r"D:\Elsewhere\video") == r"D:\Elsewhere\video")
            check("锚定是幂等的", paths.data_path(paths.data_path(rel)) == paths.data_path(rel))

            inside = str(target / rel)
            check("数据根以内转回相对串",
                  paths.to_data_relative(inside) == rel, paths.to_data_relative(inside))
            check("数据根以外保留绝对路径",
                  paths.to_data_relative(r"D:\Elsewhere\a.mp4") == r"D:\Elsewhere\a.mp4")
            check("本来就是相对串时不动它",
                  paths.to_data_relative(rel) == rel, paths.to_data_relative(rel))
            check("两个方向互为逆运算",
                  paths.to_data_relative(paths.data_path(rel)) == rel)


def test_source_mode_equivalence():
    print("\n【2】源码态回归：CWD 就是数据根时，锚定等于没锚")
    with tempfile.TemporaryDirectory() as raw:
        target = Path(raw) / "repo"
        target.mkdir()
        with data_root_at(target, cwd=str(target)):
            rel = os.path.join("video", "主页", "测试作者")
            check("data_path 与旧的 CWD 相对解析逐字相同",
                  paths.data_path(rel) == os.path.join(os.getcwd(), rel),
                  paths.data_path(rel))
            check("落库串与改造前一致", paths.to_data_relative(rel) == rel)


# ============================================================ 写入侧


def test_download_lands_in_data_root():
    print("\n【3】下载落点：CWD 与数据根分开时，产物只进数据根")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        data = tmp / "data"
        outside = tmp / "elsewhere"
        data.mkdir()
        outside.mkdir()
        with data_root_at(data, cwd=str(outside)):
            service, fetcher = make_service(tmp, "video")
            try:
                stats = service.download_home(URL)
            finally:
                service.close()
                service.db.close()

            check("确实下成了一个文件", stats.success == 1, str(stats.as_dict()))
            dest = fetcher.jobs[0].dest if fetcher.jobs else ""
            check("下载目标是绝对路径", os.path.isabs(dest), dest)
            expected = data / "video" / "主页" / "测试作者" / "测试作者_测试作品_1001.mp4"
            check("文件落在数据根下", os.path.exists(str(expected)), dest)
            stray = list(outside.rglob("*"))
            check("CWD 里什么都没留下", not stray, str(stray[:3]))


def test_record_format_unchanged():
    print("\n【4】落库格式：file_path 仍是相对数据根的串")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        data = tmp / "data"
        outside = tmp / "elsewhere"
        data.mkdir()
        outside.mkdir()
        with data_root_at(data, cwd=str(outside)):
            service, fetcher = make_service(tmp, "video")
            try:
                service.download_home(URL)
                rows = service.db.get_download_records()
                fp = str(rows[0].get("file_path")) if rows else ""
                check("产生了记录", len(rows) == 1, str(rows))
                check("记录里没有绝对路径（数据根搬走就不失效）",
                      bool(fp) and not os.path.isabs(fp), fp)
                check("记录格式和改造前一样：video/模式/作者/文件",
                      fp == os.path.join("video", "主页", "测试作者",
                                         "测试作者_测试作品_1001.mp4"), fp)
                # 这就是读取侧 app/server.py _media 的还原方式
                restored = data / fp
                check("按数据根还原能得到真实文件（读写闭环）", restored.is_file(), str(restored))

                # 第二次跑同一个作品：去重靠 aweme_id，与路径无关。
                # stats 是跨任务累计的，所以这里数的是"有没有又多下一个文件"。
                jobs_before = len(fetcher.jobs)
                service.browser = ts.FakeBrowser(
                    payloads=[ts.payload([ts.video_aweme()])])
                service.download_home(URL)
                rows2 = service.db.get_download_records()
                check("重跑同一作品没有再下一遍", len(fetcher.jobs) == jobs_before,
                      f"{jobs_before} -> {len(fetcher.jobs)}")
                check("记录没有变成两行（UNIQUE 键格式稳定）",
                      len(rows2) == 1, f"{len(rows2)} 条")
            finally:
                service.close()
                service.db.close()


def test_absolute_override_still_wins():
    print("\n【5】档案里显式指定的绝对保存位置不受锚定影响")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        data = tmp / "data"
        elsewhere = tmp / "elsewhere" / "video"
        data.mkdir()
        elsewhere.mkdir(parents=True)
        with data_root_at(data, cwd=str(tmp)):
            service, fetcher = make_service(tmp, "video")
            try:
                service.download_home(URL)          # 先建出作者档案
                author = service.db.get_author_by_sec_uid("MS4wLjABAAAA") or {}
                service.db.update_author(author.get("id"), save_dir=str(elsewhere))
                service.browser = ts.FakeBrowser(
                    payloads=[ts.payload([ts.video_aweme(aweme_id="1002",
                                                         desc="第二个作品")])])
                service.download_home(URL)

                dests = [j.dest for j in fetcher.jobs if "1002" in j.dest]
                check("覆写目录优先于数据根",
                      dests and dests[0].startswith(str(elsewhere)), str(dests[:1]))
                rows = [r for r in service.db.get_download_records()
                        if "1002" in str(r.get("file_path"))]
                fp = str(rows[0].get("file_path")) if rows else ""
                check("覆写出去的绝对路径原样落库（不硬拗成相对串）",
                      fp == (dests[0] if dests else ""), fp)
                check("第一次下载仍按数据根，没有被覆写波及",
                      (data / "video" / "主页" / "测试作者" /
                       "测试作者_测试作品_1001.mp4").is_file())
            finally:
                service.close()
                service.db.close()


# ============================================================ 目录改名


def test_rename_uses_data_root():
    print("\n【6】改名：按数据根找目录，而不是按 CWD")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        data = tmp / "data"
        outside = tmp / "elsewhere"
        old_dir = data / "video" / "主页" / "旧昵称"
        old_dir.mkdir(parents=True)
        (old_dir / "a.mp4").write_bytes(b"x" * 8)
        outside.mkdir()
        with data_root_at(data, cwd=str(outside)):
            db = ConfigDB(tmp / "reg.db")
            db.init_schema(auto_migrate=False)
            reg = AuthorRegistry(db, save_dir="video")
            check("相对根下确实有旧目录", old_dir.is_dir())
            moved = reg.rename_author_dirs("旧昵称", "新昵称")
            check("改名成功（CWD 里没有这个目录也照样搬）", moved is True)
            check("新目录在数据根下", (data / "video" / "主页" / "新昵称" / "a.mp4").is_file())
            check("旧目录已清掉", not old_dir.exists())
            check("CWD 里没长出目录", not (outside / "video").exists(),
                  str(list(outside.iterdir())))
            db.close()


# ============================================================ 真实库兼容


def test_real_history_compatible():
    print("\n【7】真实库只读核对：250 条历史记录的格式没被换掉")
    db_path = ROOT / "config" / "config.db"
    if not db_path.is_file():
        check("（无真实库，跳过）", True)
        return
    con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT file_path FROM download_record").fetchall()
    finally:
        con.close()
    if not rows:
        check("（真实库里没有下载记录，跳过）", True)
        return
    absolute = [r[0] for r in rows if os.path.isabs(str(r[0]))]
    check("历史 file_path 全是相对串（to_data_relative 不会改写它们）",
          not absolute, f"{len(absolute)}/{len(rows)} 条绝对：{absolute[:2]}")
    rewritten = [r[0] for r in rows
                 if not absolute and paths.to_data_relative(str(r[0])) != str(r[0])]
    check("拿现值过一遍 to_data_relative 逐字不变", not rewritten, str(rewritten[:2]))
    missing = [r[0] for r in rows if not (paths.DATA_ROOT / str(r[0])).is_file()]
    check("按数据根还原，历史记录基本都指向真实文件",
          len(missing) <= max(1, len(rows) // 10),
          f"{len(missing)}/{len(rows)} 缺失，如 {missing[:2]}")
    print(f"       （读到的记录数：{len(rows)}）")


def main() -> int:
    print("=" * 60)
    print("保存根目录锚定测试（M2b）")
    print("=" * 60)
    test_anchor_helpers()
    test_source_mode_equivalence()
    test_download_lands_in_data_root()
    test_record_format_unchanged()
    test_absolute_override_still_wins()
    test_rename_uses_data_root()
    test_real_history_compatible()
    print("\n" + "=" * 60)
    print(f"结果：通过 {PASSED}，失败 {FAILED}")
    print("=" * 60)
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
