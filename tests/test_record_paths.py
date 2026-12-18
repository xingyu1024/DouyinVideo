# -*- coding: utf-8 -*-
"""改名后记录路径的回退解析、三处接入与批量修复的回归测试。

改名只挪目录、不回写 `download_record.file_path`，所以这条测试要钉住四件事：
纯路径计算（含图集与多次改名）、读取侧只在失效记录上多做一次 stat、
三处接口口径一致（列表显示在 / 封面取得到 / 点开找得到）、
以及修复脚本写回的路径与读取侧解析出来的路径是同一个。

运行：.venv/Scripts/python.exe tests/test_record_paths.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app.api.app as api_app  # noqa: E402
import app.api.handler as api_handler  # noqa: E402
import core.paths  # noqa: E402
from app.api import ApiApp, ApiServer  # noqa: E402
from core.services.record_paths import (  # noqa: E402
    MAX_FOLDER_CANDIDATES,
    PathResolver,
    build_aliases,
    replaced_paths,
)
from core.storage import ConfigDB  # noqa: E402
from tools.repair_record_paths import apply_plan, collect_plan, count_missing  # noqa: E402
from tests.suites.server.harness import Client  # noqa: E402
from tests.testkit import check, section, summary  # noqa: E402

OLD = "旧名A"
MID = "中间名B"
CUR = "当前名C"
UID = "uid-path-1"


def _rel(name: str, folder: str = OLD, extra: str = "") -> str:
    tail = f"{extra}\\{name}" if extra else name
    return f"video\\主页\\{folder}\\{tail}"


def make_fixture(root: Path):
    """建一个「改名两次、文件已搬到当前目录」的最小真实库。"""
    db = ConfigDB(root / "config" / "config.db")
    db.init_schema()
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO author (sec_uid, nickname, folder_name) VALUES (?, ?, ?)",
            (UID, CUR, CUR),
        )
        aid = conn.execute("SELECT id FROM author WHERE sec_uid = ?", (UID,)).fetchone()[0]
        for old, new in ((OLD, MID), (MID, CUR)):
            conn.execute(
                "INSERT INTO author_nickname_history "
                "(author_id, old_name, new_name, old_folder, new_folder, renamed, changed_at) "
                "VALUES (?, ?, ?, ?, ?, 1, '2026-01-01 00:00:00')",
                (aid, old, new, old, new),
            )

    cur_dir = root / "video" / "主页" / CUR
    cur_dir.mkdir(parents=True)
    (cur_dir / "x.mp4").write_bytes(b"VIDEO-X")
    (cur_dir / "y.mp4").write_bytes(b"VIDEO-Y")
    (cur_dir / "z.mp4").write_bytes(b"VIDEO-Z")
    (cur_dir / "图集标题" / "1.jpg").parent.mkdir(exist_ok=True)
    (cur_dir / "图集标题" / "1.jpg").write_bytes(b"IMG")

    db.add_download_record(aweme_id="R1", file_path=_rel("x.mp4"),
                           author_sec_uid=UID, author_name=OLD, title="x.mp4")
    db.add_download_record(aweme_id="R2", file_path=_rel("y.mp4", MID),
                           author_sec_uid=UID, author_name=MID, title="y.mp4")
    db.add_download_record(aweme_id="R3", file_path=_rel("1.jpg", OLD, "图集标题"),
                           media_type="image", author_sec_uid=UID,
                           author_name=OLD, title="1.jpg")
    db.add_download_record(aweme_id="R4", file_path=_rel("z.mp4", CUR),
                           author_sec_uid=UID, author_name=CUR, title="z.mp4")
    db.add_download_record(aweme_id="R5", file_path=_rel("gone.mp4"),
                           author_sec_uid=UID, author_name=OLD, title="gone.mp4")
    db.add_download_record(aweme_id="R6", file_path="..\\..\\outside.mp4",
                           author_sec_uid=UID, author_name=OLD, title="outside.mp4")
    return db, cur_dir


class ExplodingDb:
    """稳态记录根本不该查库；谁碰 conn 就炸。"""

    @property
    def conn(self):
        raise AssertionError("原路径命中时不应访问数据库")


def test_pure_functions(db: Path, root: Path) -> None:
    section("【1】别名表与候选路径：多次改名、图集、绝对路径、封顶")
    aliases = build_aliases(db)
    check("当前 folder_name 排在第一位",
          aliases["by_uid"][UID][0] == CUR, str(aliases["by_uid"][UID]))
    check("两次改名的旧名都进了别名表",
          OLD in aliases["by_name"] and MID in aliases["by_name"],
          str(sorted(aliases["by_name"])))
    check("旧名能映射到当前目录名",
          CUR in aliases["by_name"][OLD], str(aliases["by_name"][OLD]))

    variants = replaced_paths(_rel("x.mp4"), aliases, UID)
    check("视频路径被换成当前目录名",
          _rel("x.mp4", CUR) in variants, str(variants))
    album = replaced_paths(_rel("1.jpg", OLD, "图集标题"), aliases, UID)
    check("图集只换作者目录段，图集目录名保持原样",
          _rel("1.jpg", CUR, "图集标题") in album
          and all("图集标题" in v for v in album), str(album))
    absolute = str(root / _rel("x.mp4"))
    check("覆写 save_dir 的绝对路径同样能解析",
          str(root / _rel("x.mp4", CUR)) in replaced_paths(absolute, aliases, UID),
          str(replaced_paths(absolute, aliases, UID)))
    check("文件名恰好等于旧昵称时不会被换掉",
          all(v.endswith("旧名A") for v in replaced_paths(_rel(OLD), aliases, UID))
          and any(v.startswith(f"video\\主页\\{CUR}") for v in
                  replaced_paths(_rel(OLD), aliases, UID)),
          str(replaced_paths(_rel(OLD), aliases, UID)))
    check("认不出的目录名不产生候选",
          replaced_paths(_rel("x.mp4", "没人叫过"), aliases, UID) == [], "")
    check("空库/库不可读时退化成不回退，不抛异常",
          build_aliases(ExplodingDb()) == {"by_name": {}, "by_uid": {}}, "")

    with db.tx() as conn:
        conn.execute(
            "INSERT INTO author (sec_uid, nickname, folder_name) VALUES (?, ?, ?)",
            ("uid-many", "N20", "N20"),
        )
        many_id = conn.execute(
            "SELECT id FROM author WHERE sec_uid = ?", ("uid-many",)
        ).fetchone()[0]
        for i in range(20):
            conn.execute(
                "INSERT INTO author_nickname_history "
                "(author_id, old_name, new_name, old_folder, new_folder, renamed) "
                "VALUES (?, ?, ?, ?, ?, 1)",
                (many_id, f"N{i}", f"N{i+1}", f"N{i}", f"N{i+1}"),
            )
    many = build_aliases(db)
    check("改名几十次也不撑破候选上限",
          len(many["by_uid"]["uid-many"]) <= MAX_FOLDER_CANDIDATES,
          str(len(many["by_uid"]["uid-many"])))
    check("候选路径数量同样封顶",
          len(replaced_paths(_rel("x.mp4", "N0"), many, "uid-many"))
          <= MAX_FOLDER_CANDIDATES, "")


def test_resolver(db: Path, root: Path, cur_dir: Path) -> None:
    section("【2】PathResolver：稳态零开销、回退命中、护栏与缓存失效")
    resolver = PathResolver(db=db, data_root=root)

    fresh = PathResolver(db=ExplodingDb(), data_root=root)
    ok = fresh.resolve(_rel("z.mp4", CUR), UID)
    check("原路径存在的记录一次 stat 就返回，不查库",
          ok is not None and ok[0] == _rel("z.mp4", CUR), str(ok))
    check("稳态记录不进解析缓存", len(fresh._cache) == 0, str(len(fresh._cache)))

    hit = resolver.resolve(_rel("x.mp4"), UID)
    check("失效记录按当前 folder_name 找回", hit is not None
          and hit[1] == cur_dir / "x.mp4", str(hit))
    check("落库形式的路径仍是相对串（数据根可整体搬走）",
          hit is not None and hit[0] == _rel("x.mp4", CUR), str(hit[0] if hit else ""))
    hit_mid = resolver.resolve(_rel("y.mp4", MID), UID)
    check("中间态旧名（改过两次）也能找回", hit_mid is not None
          and hit_mid[1] == cur_dir / "y.mp4", str(hit_mid))
    hit_album = resolver.resolve(_rel("1.jpg", OLD, "图集标题"), UID)
    check("图集内图片也能找回", hit_album is not None
          and hit_album[1] == cur_dir / "图集标题" / "1.jpg", str(hit_album))
    check("盘上确实没有的文件判为不在",
          resolver.resolve(_rel("gone.mp4"), UID) is None, "")

    check("护栏拒绝时返回 None，不绕过去找别的候选",
          resolver.resolve(_rel("1.jpg", OLD, "图集标题"), UID,
                           allowed=lambda p: p.suffix == ".mp4",
                           guard="jpg") is None, "")
    check("护栏连原路径就存在的文件也照样能拒绝",
          resolver.resolve(_rel("z.mp4", CUR), UID,
                           allowed=lambda p: False, guard="deny") is None, "")
    check("guard 分桶：不同口径不共用同一份缓存",
          resolver.resolve(_rel("1.jpg", OLD, "图集标题"), UID,
                           guard="records") is not None, "")
    check("跳不出数据根的路径判为不在",
          resolver.resolve("..\\..\\outside.mp4", UID, guard="outside") is None, "")

    warm = resolver.resolve(_rel("x.mp4"), UID, guard="cache")
    check("缓存预热命中", warm is not None and warm[1] == cur_dir / "x.mp4", str(warm))
    (cur_dir / "x.mp4").rename(cur_dir / "x-moved.mp4")
    try:
        stale = resolver.resolve(_rel("x.mp4"), UID, guard="cache")
        check("TTL 内命中解析缓存（不重复 stat，返回旧落点）",
              stale is not None and stale[1] == cur_dir / "x.mp4", str(stale))
        resolver.invalidate()
        check("invalidate 之后重新解析，不会拿陈旧的落点",
              resolver.resolve(_rel("x.mp4"), UID, guard="cache") is None, "")
        (cur_dir / "x-moved.mp4").rename(cur_dir / "x.mp4")
        resolver.invalidate()
        again = resolver.resolve(_rel("x.mp4"), UID, guard="cache")
        check("文件回来后再解析能重新命中",
              again is not None and again[1] == cur_dir / "x.mp4", str(again))
    finally:
        if not (cur_dir / "x.mp4").exists() and (cur_dir / "x-moved.mp4").exists():
            (cur_dir / "x-moved.mp4").rename(cur_dir / "x.mp4")


def test_api_integration(db: Path, root: Path, cur_dir: Path) -> None:
    section("【3】三处接入：records / open / media 拿到的是同一个真实路径")
    app = ApiApp(host="127.0.0.1", port=0, token="path-test")
    app.runtime = SimpleNamespace(db=db, service=None, browser=None)
    app._path_resolver = PathResolver(db=db, data_root=root)
    server = None
    try:
        with mock.patch.object(core.paths, "DATA_ROOT", root), \
             mock.patch.object(api_app, "DATA_ROOT", root), \
             mock.patch.object(api_handler, "DATA_ROOT", root):
            payload = app.records_payload(page=1, page_size=20)
            by_id = {r["aweme_id"]: r for r in payload["rows"]}
            check("旧目录的记录被标成文件存在",
                  by_id["R1"]["file_exists"] is True, str(by_id.get("R1")))
            check("回显的 file_path 换成真实路径（下游三处自动一致）",
                  by_id["R1"]["file_path"] == _rel("x.mp4", CUR),
                  str(by_id["R1"]["file_path"]))
            check("原本就正常的记录路径一字不变",
                  by_id["R4"]["file_path"] == _rel("z.mp4", CUR),
                  str(by_id["R4"]["file_path"]))
            check("盘上真没有的记录仍标为不在",
                  by_id["R5"]["file_exists"] is False, str(by_id.get("R5")))
            check("越界记录仍标为不在（护栏没被回退绕过）",
                  by_id["R6"]["file_exists"] is False, str(by_id.get("R6")))

            with mock.patch.object(api_app.subprocess, "Popen") as popen, \
                 mock.patch.object(api_app.os, "startfile", create=True):
                opened = app.open_path(_rel("x.mp4"), select=True)
            check("「打开」旧路径能回退到新目录并成功",
                  opened.get("ok") is True
                  and opened.get("path", "").endswith(f"{CUR}\\x.mp4"), str(opened))
            check("「打开」交给资源管理器的是回退后的真实路径",
                  bool(popen.call_args)
                  and CUR in str(popen.call_args[0][0][-1]), str(popen.call_args))

            server = ApiServer(app)
            app.base = f"http://127.0.0.1:{app.port}"
            server.serve_background()
            client = Client(app.base, app.token)
            status, body = client.request(
                "GET", f"/api/media?path={quote(_rel('x.mp4'), safe='')}", raw=True)
            check("直接用旧 URL 取封面也回退命中（不是 404）",
                  status == 200 and body == "VIDEO-X", f"{status} {body!r}")
            status_bad, _ = client.request(
                "GET", f"/api/media?path={quote(_rel('gone.mp4'), safe='')}", raw=True)
            check("真没有的文件仍是 404", status_bad == 404, str(status_bad))
    finally:
        if server is not None:
            server.shutdown()


def test_repair(db: Path, root: Path) -> None:
    section("【4】批量修复：只读演练、备份、回写、冲突跳过")
    resolver = PathResolver(db=db, data_root=root)
    before = count_missing(db, resolver)
    report = collect_plan(db, resolver)
    check("演练找出所有能救回的旧路径（含图集）",
          len(report["plan"]) >= 3, str(len(report["plan"])))
    check("演练不写库", count_missing(db, resolver) == before, "")
    check("盘上真找不到的记录不进待修名单",
          all("gone.mp4" not in old for _id, old, _new in report["plan"]), "")

    db.add_download_record(aweme_id="R1", file_path=_rel("x.mp4", CUR),
                           author_sec_uid=UID, author_name=CUR, title="x.mp4-new")
    report2 = collect_plan(db, resolver)
    check("目标路径已被同名作品占用时跳过，不撞唯一约束",
          any("x.mp4" in old for _id, old, _new in report2["conflicts"]),
          str(report2["conflicts"]))

    backup = root / "config" / "backup.db"
    db.backup_to(backup)
    check("备份走 SQLite backup API（WAL 下拿到的是最新快照）",
          backup.is_file() and backup.stat().st_size > 0, "")

    fixed = apply_plan(db, report2["plan"])
    check("按 id 回写，返回真正更新的行数", fixed == len(report2["plan"]),
          f"{fixed} vs {len(report2['plan'])}")
    rows = {r["aweme_id"]: r for r in db.conn.execute(
        "SELECT aweme_id, title, file_path FROM download_record").fetchall()}
    check("回写后落库路径就是解析出来的那一份",
          rows["R2"]["file_path"] == _rel("y.mp4", CUR), rows["R2"]["file_path"])
    check("图集记录也只换作者目录段",
          rows["R3"]["file_path"] == _rel("1.jpg", CUR, "图集标题"),
          rows["R3"]["file_path"])
    old_r1 = db.conn.execute(
        "SELECT title, file_path FROM download_record "
        "WHERE aweme_id = 'R1' AND file_path LIKE ?", (f"%\\{OLD}\\%",)
    ).fetchone()
    check("冲突跳过的旧记录 title 与路径都没动",
          old_r1 is not None and old_r1["title"] == "x.mp4",
          str(dict(old_r1) if old_r1 else None))
    check("修复后直接按落库路径读不到的记录变少了",
          count_missing(db, resolver) < before,
          f"{before} -> {count_missing(db, resolver)}")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="record_paths_"))
    db = None
    try:
        db, cur_dir = make_fixture(tmp)
        test_pure_functions(db, tmp)
        test_resolver(db, tmp, cur_dir)
        test_api_integration(db, tmp, cur_dir)
        test_repair(db, tmp)
    finally:
        if db is not None:
            db.close()
        shutil.rmtree(tmp, ignore_errors=True)
    return summary()


if __name__ == "__main__":
    sys.exit(main())
