# -*- coding: utf-8 -*-
"""一次性订正脚本 `tools/fix_author_217.py` 的回归测试。

事故（2026-11-13 / 2026-11-22 定位）：主页 SSR 兜底解析挑了别的用户节点，
「煜煜丝贝的主页」建出一份叫 🍁 的档案，82 条记录与整个磁盘目录都挂错了主键。
代码侧在 `AuthorInfo.from_front_page` 加了身份闸（见 test_author【10b】与
test_service【17i】），这个脚本负责把已经错掉的数据搬回去。

这条测试钉住脚本的四件事：只换目录段不动文件名、演练不写库不搬文件、
执行后记录/文件/统计/错误档案全部归位、再跑一次是空操作（幂等）。

运行：.venv/Scripts/python.exe tests/test_fix_author_217.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.storage import ConfigDB  # noqa: E402
from tools import fix_author_217 as fix  # noqa: E402
from tests.testkit import check, section, summary  # noqa: E402

WRONG = fix.WRONG_SEC_UID
RIGHT = fix.RIGHT_SEC_UID
WRONG_FOLDER = "🍁"
RIGHT_FOLDER = "煜煜丝贝"


def make_fixture(root: Path):
    """复刻事故形状：两条档案、82 条记录缩成几条、磁盘上是旧目录里的文件。"""
    db = ConfigDB(root / "config" / "config.db")
    db.init_schema()
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO author (sec_uid, nickname, folder_name, homepage_url, "
            "canonical_url, video_count, image_count, downloaded_count) "
            "VALUES (?, ?, ?, ?, ?, 58, 10, 68)",
            (WRONG, WRONG_FOLDER, WRONG_FOLDER,
             f"https://www.douyin.com/user/{RIGHT}",
             f"https://www.douyin.com/user/{WRONG}"),
        )
        conn.execute(
            "INSERT INTO author (sec_uid, nickname, folder_name, homepage_url, "
            "canonical_url, video_count, image_count, downloaded_count) "
            "VALUES (?, ?, ?, ?, ?, 59, 11, 2)",
            (RIGHT, RIGHT_FOLDER, RIGHT_FOLDER,
             f"https://www.douyin.com/user/{RIGHT}",
             f"https://www.douyin.com/user/{RIGHT}"),
        )

    # 磁盘：旧目录 3 个文件（含一个图集子目录），新目录 1 个文件
    old_dir = root / "video" / "主页" / WRONG_FOLDER
    old_dir.mkdir(parents=True)
    (old_dir / f"{RIGHT_FOLDER}_a.mp4").write_bytes(b"A")
    (old_dir / f"{RIGHT_FOLDER}_b.mp4").write_bytes(b"B")
    (old_dir / f"{RIGHT_FOLDER}_#图集" / "1.jpg").parent.mkdir()
    (old_dir / f"{RIGHT_FOLDER}_#图集" / "1.jpg").write_bytes(b"I")
    new_dir = root / "video" / "主页" / RIGHT_FOLDER
    new_dir.mkdir(parents=True)
    (new_dir / f"{RIGHT_FOLDER}_c.mp4").write_bytes(b"C")

    db.add_download_record(aweme_id="A1", title="a",
                           file_path=f"video\\主页\\{WRONG_FOLDER}\\{RIGHT_FOLDER}_a.mp4",
                           author_sec_uid=WRONG, author_name=WRONG_FOLDER)
    db.add_download_record(aweme_id="A2", title="b",
                           file_path=f"video\\主页\\{WRONG_FOLDER}\\{RIGHT_FOLDER}_b.mp4",
                           author_sec_uid=WRONG, author_name=WRONG_FOLDER)
    db.add_download_record(aweme_id="A3", title="1.jpg", media_type="image",
                           file_path=f"video\\主页\\{WRONG_FOLDER}\\{RIGHT_FOLDER}_#图集\\1.jpg",
                           author_sec_uid=WRONG, author_name=WRONG_FOLDER)
    db.add_download_record(aweme_id="B1", title="c",
                           file_path=f"video\\主页\\{RIGHT_FOLDER}\\{RIGHT_FOLDER}_c.mp4",
                           author_sec_uid=RIGHT, author_name=RIGHT_FOLDER)
    return db, old_dir, new_dir


def test_rewrite_folder() -> None:
    section("【1】只换目录段，文件名一个字节不动（含图集与斜杠写法）")
    rel = f"video\\主页\\{WRONG_FOLDER}\\{RIGHT_FOLDER}_a.mp4"
    check("反斜杠路径换掉作者目录段",
          fix._rewrite_folder(rel, WRONG_FOLDER, RIGHT_FOLDER)
          == f"video\\主页\\{RIGHT_FOLDER}\\{RIGHT_FOLDER}_a.mp4",
          fix._rewrite_folder(rel, WRONG_FOLDER, RIGHT_FOLDER))
    check("图集子目录原样保留",
          fix._rewrite_folder(
              f"video\\主页\\{WRONG_FOLDER}\\{RIGHT_FOLDER}_#图集\\1.jpg",
              WRONG_FOLDER, RIGHT_FOLDER)
          == f"video\\主页\\{RIGHT_FOLDER}\\{RIGHT_FOLDER}_#图集\\1.jpg")
    check("正斜杠路径沿用正斜杠",
          fix._rewrite_folder(f"video/主页/{WRONG_FOLDER}/x.mp4",
                              WRONG_FOLDER, RIGHT_FOLDER)
          == f"video/主页/{RIGHT_FOLDER}/x.mp4")
    # 文件名恰好等于旧昵称时不能误换（名字在最后一段，必须跳过）
    check("文件名里出现旧目录名时不动它",
          fix._rewrite_folder(f"video\\主页\\{WRONG_FOLDER}\\{WRONG_FOLDER}.mp4",
                              WRONG_FOLDER, RIGHT_FOLDER)
          == f"video\\主页\\{RIGHT_FOLDER}\\{WRONG_FOLDER}.mp4")
    check("路径形状不认识时原样返回",
          fix._rewrite_folder("..\\..\\outside.mp4", WRONG_FOLDER, RIGHT_FOLDER)
          == "..\\..\\outside.mp4")


def test_plan_and_apply() -> None:
    section("【2】演练不写库不搬文件；执行后记录/文件/统计/错误档案全部归位")
    root = Path(tempfile.mkdtemp(prefix="fix217_"))
    db = None
    try:
        db, old_dir, new_dir = make_fixture(root)
        p = fix.plan(db, root)
        check("认出错档案与正确档案",
              p["wrong"] is not None and p["right"] is not None, str(p.keys()))
        check("计划里 3 条记录要改挂", len(p["move"]) == 3, str(len(p["move"])))
        check("磁盘目录只有一项待合并", len(p["dirs"]) == 1, str(p["dirs"]))
        check("已下载数按作品去重（4 个 aweme）",
              p["downloaded_count"] == 4, str(p["downloaded_count"]))
        check("演练不写库", db.get_author_by_sec_uid(WRONG) is not None)
        check("演练不搬文件",
              (old_dir / f"{RIGHT_FOLDER}_a.mp4").is_file(), str(old_dir))

        fix.apply_plan(db, root, p)
        wrong = db.get_author_by_sec_uid(WRONG)
        right = db.get_author_by_sec_uid(RIGHT)
        check("错档案已删除", wrong is None, str(wrong))
        check("正确档案只剩一个", db.author_count() == 1 and right is not None,
              str(db.author_count()))
        rows = db.conn.execute(
            "SELECT aweme_id, author_sec_uid, author_name, file_path "
            "FROM download_record ORDER BY aweme_id").fetchall()
        check("记录全部改挂到正确主键",
              all(r["author_sec_uid"] == RIGHT for r in rows), str([dict(r) for r in rows]))
        check("author_name 一并改成新昵称",
              all(r["author_name"] == RIGHT_FOLDER for r in rows))
        check("记录路径只剩新目录名",
              all(WRONG_FOLDER not in r["file_path"] for r in rows),
              str([r["file_path"] for r in rows]))
        check("文件名没被改（前缀仍是煜煜丝贝）",
              all(RIGHT_FOLDER in r["file_path"] for r in rows))
        check("旧目录已不存在", not old_dir.exists())
        check("文件都并到了新目录（4 个）",
              sorted(p.name for p in new_dir.rglob("*") if p.is_file())
              == sorted([f"{RIGHT_FOLDER}_a.mp4", f"{RIGHT_FOLDER}_b.mp4",
                         f"{RIGHT_FOLDER}_c.mp4", "1.jpg"]),
              str([p.name for p in new_dir.rglob("*") if p.is_file()]))
        check("已下载数按记录重算",
              right["downloaded_count"] == 4, str(right["downloaded_count"]))
        check("视频/图文两列保留采集口径（不被记录数覆盖）",
              right["video_count"] == 59 and right["image_count"] == 11,
              f"{right['video_count']}/{right['image_count']}")

        # 幂等：再跑一次什么也不做
        p2 = fix.plan(db, root)
        check("再跑一次是空操作（查不到错档案就退出）",
              p2["wrong"] is None and not p2.get("move"), str(p2))
        check("verify 通过", fix.verify(db, root) == 0)
    finally:
        if db is not None:
            db.close()
        shutil.rmtree(root, ignore_errors=True)


def test_conflict_and_naming() -> None:
    section("【3】新目录已有同名文件时不覆盖；正确档案缺失时拒绝执行")
    root = Path(tempfile.mkdtemp(prefix="fix217b_"))
    db = None
    try:
        db, old_dir, new_dir = make_fixture(root)
        # 目标侧先放一个同名文件（内容不同），脚本必须保留它
        (new_dir / f"{RIGHT_FOLDER}_a.mp4").write_bytes(b"KEEP")
        p = fix.plan(db, root)
        check("计划里标出同名冲突", p["dirs"][0]["duplicate"] == [f"{RIGHT_FOLDER}_a.mp4"],
              str(p["dirs"][0]["duplicate"]))
        fix.apply_plan(db, root, p)
        check("目标侧同名文件没被覆盖",
              (new_dir / f"{RIGHT_FOLDER}_a.mp4").read_bytes() == b"KEEP")
        check("旧目录里那份被跳过保留、目录没删",
              old_dir.exists() and (old_dir / f"{RIGHT_FOLDER}_a.mp4").is_file(),
              str(old_dir))

        # 正确档案缺失：拒绝执行，不碰任何东西
        db2 = ConfigDB(root / "config" / "second.db")
        db2.init_schema()
        with db2.tx() as conn:
            conn.execute("INSERT INTO author (sec_uid, nickname, folder_name) "
                         "VALUES (?, ?, ?)", (WRONG, WRONG_FOLDER, WRONG_FOLDER))
        try:
            p2 = fix.plan(db2, root)
            check("找不到正确档案时计划标为不可执行", p2["ok"] is False, str(p2))
        finally:
            db2.close()
    finally:
        if db is not None:
            db.close()
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    test_rewrite_folder()
    test_plan_and_apply()
    test_conflict_and_naming()
    return summary()


if __name__ == "__main__":
    sys.exit(main())
