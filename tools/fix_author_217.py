# -*- coding: utf-8 -*-
"""一次性修复：把错挂到「错误档案」下的作品记录与文件并回「正确档案」。

## 事故形状（2026-11-13 建档、2026-11-22 定位）

SSR 主解析失败后走兜底数据，那份数据里有多个用户节点，旧解析挑了另一个用户，
而「sec_uid 优先取页面字段」让错节点的主键赢过了地址栏 —— 于是「正确档案的主页」
建出一份错误档案，作品记录与整个磁盘目录都挂错了主键。代码侧已修
（`AuthorInfo.from_front_page` 的 `expected_sec_uid` 身份闸 + 服务层不建档），
这个脚本只负责把已经错掉的那份数据搬回去。

## 为什么以 228 为准

`author.sec_uid` 是主键：228 的 MTEz… 来自任务 URL + 正常解析，可靠；217 的 Grq1W…
是页面里另一个用户的。所以把 217 的记录/文件并进 228，而不是反过来。

## 这个脚本不做什么

- **不改文件名**（用户名前缀是下载当时的，和改名逻辑口径一致）；
- **不删任何文件**：目标侧已有同名文件就跳过并报出来（实测两边零重名）；
- **不直接累加 217 的旧计数**：`video_count` / `image_count` 是「最近一次采集
  主页给的数」，按数据层 §3 口径保留 228 现有值；`downloaded_count` 按
  `download_record` 里**实际存在的作品（aweme_id 去重）**重算。

## 幂等

查不到 217 就直接退出（说明已经修过）。中途失败的每一步都只做"能重跑"的动作：
记录迁移按 `(aweme_id, file_path)` 唯一键 `UPDATE OR IGNORE`，文件搬运
"目标已存在就跳过"，删档案放在最后。

## 用法（默认演练，加 --apply 才写）

    # 先关掉正在运行的便携版：它开着时库有 WAL 写入、目录文件也可能被占用
    .venv/Scripts/python.exe tools/fix_author_217.py --data-root D:\\Tools\\DouyinVideo-1.1.0-portable\\data
    .venv/Scripts/python.exe tools/fix_author_217.py --data-root D:\\Tools\\DouyinVideo-1.1.0-portable\\data --apply

写库前一定先 `ConfigDB.backup_to()` 备份（WAL 下直接 cp 主文件拿到的是旧快照）。
"""

from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.storage import ConfigDB  # noqa: E402

#: 事故里错档案的主键。脚本只认它，不按昵称找（昵称可能被再次改掉）。
#: 占位主键：真实值不写进仓库，执行时用 --wrong-sec-uid / --right-sec-uid 传入。
WRONG_SEC_UID = "SEC_WRONG_PLACEHOLDER"
#: 正确档案的主键；id 会随库不同而变，所以按主键找。
RIGHT_SEC_UID = "SEC_RIGHT_PLACEHOLDER"


def _author(db: ConfigDB, sec_uid: str) -> Dict[str, Any] | None:
    row = db.conn.execute(
        "SELECT * FROM author WHERE sec_uid = ?", (sec_uid,)
    ).fetchone()
    return dict(row) if row else None


def _records_under(db: ConfigDB, sec_uid: str) -> List[Dict[str, Any]]:
    return [dict(r) for r in db.conn.execute(
        "SELECT id, aweme_id, file_path, media_type, status, author_name "
        "FROM download_record WHERE author_sec_uid = ? ORDER BY id", (sec_uid,)
    ).fetchall()]


def _rewrite_folder(file_path: str, old_folder: str, new_folder: str) -> str:
    """只换路径里的**目录段**，文件名一个字节不动。

    记录里的相对路径长这样：`video\\主页\\旧目录\\新目录_#…\\xxx.jpeg`。
    目录段只有一个（第 3 段），换成新目录后其余原样拼回；万一形状不认识就原样返回，
    由调用方按"这行没改"处理并报出来。分隔符沿用原路径的写法（老库两种都出现过）。
    """
    text = str(file_path or "")
    sep = "/" if "/" in text else "\\"
    parts = text.replace("\\", "/").split("/")
    hits = [i for i, part in enumerate(parts[:-1]) if part == old_folder]
    if not hits:
        return file_path
    parts[hits[0]] = new_folder
    return sep.join(parts)


def _path_subdir(file_path: str) -> str:
    """记录路径里的**磁盘子目录**（主页 / 喜欢 / 合集 / 收藏）。

    记录存的是相对路径 `video\\主页\\旧目录\\…`：第 1 段是 `video`，第 2 段是模式目录。
    按路径取而不是按 `media_type` 猜 —— 同一个作品类型可以从主页下、也可以从
    「喜欢」下，落在哪个目录由**下载当时的任务模式**决定，路径自己记着这件事。
    """
    parts = str(file_path).replace("/", "\\").split("\\")
    return parts[1] if len(parts) >= 3 and parts[0] == "video" else ""


def plan(db: ConfigDB, data_root: Path) -> Dict[str, Any]:
    """只读地算出这一趟要做什么，演练与执行共用同一份计划。"""
    wrong = _author(db, WRONG_SEC_UID)
    right = _author(db, RIGHT_SEC_UID)
    result: Dict[str, Any] = {"wrong": wrong, "right": right, "steps": [],
                              "warnings": [], "ok": True}
    if wrong is None:
        result["steps"].append("库里没有错档案（主键 Grq1W…）：已经修过，什么都不做")
        return result
    if right is None:
        result["ok"] = False
        result["warnings"].append(
            "找不到正确档案（主键 MTEz…）：先跑一次那个主页把 228 建出来，再来修")
        return result

    old_folder = wrong["folder_name"] or wrong["nickname"]
    new_folder = right["folder_name"] or right["nickname"]
    rows = _records_under(db, wrong["sec_uid"])
    result["rows"] = rows
    result["old_folder"], result["new_folder"] = old_folder, new_folder

    # 1) 记录迁移：先看会不会撞(aweme_id, file_path)
    result["move"] = []
    result["conflicts"] = []
    result["kept_own_path"] = []
    for row in rows:
        new_path = _rewrite_folder(row["file_path"] or "", old_folder, new_folder)
        if (row["file_path"] or "") and new_path == row["file_path"]:
            result["kept_own_path"].append(row["id"])
        dup = db.conn.execute(
            "SELECT 1 FROM download_record WHERE aweme_id = ? AND file_path = ? "
            "AND id <> ? LIMIT 1",
            (row["aweme_id"], new_path, row["id"]),
        ).fetchone()
        if dup:
            result["conflicts"].append((row["id"], row["file_path"], new_path))
            continue
        result["move"].append((row["id"], new_path))
    if result["conflicts"]:
        result["ok"] = False
        result["warnings"].append(
            f"{len(result['conflicts'])} 条记录改挂后会撞 (aweme_id, file_path) 唯一键，"
            "先人工确认再跑")

    # 2) 磁盘：把旧目录并进新目录（同名不覆盖）。子目录按记录路径取 ——
    #    同一个作者可能同时有「主页」「喜欢」两个目录（207 那批只在主页）。
    result["dirs"] = []
    subs = {_path_subdir(row["file_path"]) for row in rows}
    subs.discard("")
    for sub in sorted(subs):
        src = data_root / "video" / sub / old_folder
        dst = data_root / "video" / sub / new_folder
        if not src.is_dir():
            continue
        if src == dst:
            result["warnings"].append(f"新旧目录相同（{src}），跳过")
            continue
        duplicate = sorted(
            p.name for p in src.iterdir() if (dst / p.name).exists())
        result["dirs"].append({"src": src, "dst": dst, "duplicate": duplicate,
                               "files": sum(1 for p in src.rglob("*") if p.is_file())})

    # 3) 统计：downloaded_count 按记录里实际存在的作品重算
    #    （video/image 两列保留 228 的值 —— 它们记的是"最近一次采集主页给的数"）
    union = db.conn.execute(
        "SELECT COUNT(DISTINCT aweme_id) FROM download_record "
        "WHERE author_sec_uid IN (?, ?)", (WRONG_SEC_UID, RIGHT_SEC_UID)
    ).fetchone()[0]
    result["downloaded_count"] = int(union or 0)
    return result


def show(db: ConfigDB, data_root: Path, p: Dict[str, Any], apply: bool) -> None:
    print(f"库：{db.db_path}")
    print(f"数据根：{data_root}")
    wrong, right = p.get("wrong"), p.get("right")
    if wrong is None:
        print("\n" + "\n".join(p["steps"]))
        return
    print(f"\n错档案：id={wrong['id']} 昵称={wrong['nickname']!r} 目录={wrong['folder_name']!r} "
          f"记录={len(p.get('rows', []))} 条 已下载数={wrong['downloaded_count']}")
    if right is not None:
        print(f"正确档案：id={right['id']} 昵称={right['nickname']!r} "
              f"目录={right['folder_name']!r} 记录="
              f"{db.conn.execute('SELECT COUNT(*) FROM download_record WHERE author_sec_uid=?', (right['sec_uid'],)).fetchone()[0]}"
              f" 条 已下载数={right['downloaded_count']}")
    print(f"\n计划：")
    print(f"  ① 记录：{len(p.get('move', []))} 条改挂到 {RIGHT_SEC_UID[:20]}…，"
          f"目录段 {p.get('old_folder')!r} -> {p.get('new_folder')!r}；"
          f"原路径里没有旧目录段的 {len(p.get('kept_own_path', []))} 条（只改归属）")
    for d in p.get("dirs", []):
        print(f"  ② 目录：{d['src']} -> {d['dst']}（{d['files']} 个文件）"
              + (f"；目标已存在同名 {len(d['duplicate'])} 个，将跳过"
                 if d["duplicate"] else ""))
    print(f"  ③ 统计：已下载数 -> {p.get('downloaded_count')}（按作品去重）；"
          f"视频/图文两列保留 228 的 {right and right['video_count']}/"
          f"{right and right['image_count']}（最近一次采集口径）")
    print(f"  ④ 删除错档案 id={wrong['id']}（download_list 引用 "
          f"{db.conn.execute('SELECT COUNT(*) FROM download_list WHERE author_id=?', (wrong['id'],)).fetchone()[0]} 条、"
          f"改名履历 "
          f"{db.conn.execute('SELECT COUNT(*) FROM author_nickname_history WHERE author_id=?', (wrong['id'],)).fetchone()[0]} 条）")
    for w in p.get("warnings", []):
        print(f"  ! {w}")
    if not apply:
        print("\n演练结束（未写库、未动文件）。确认无误后加 --apply 执行。")


def apply_plan(db: ConfigDB, data_root: Path, p: Dict[str, Any]) -> None:
    wrong, right = p["wrong"], p["right"]
    stamp = time.strftime("%Y%m%d_%H%M%S")
    backup = Path(db.db_path).parent / f"{Path(db.db_path).stem}.bak.{stamp}.db"
    print(f"\n① 备份：{db.backup_to(backup)}")

    print(f"② 迁移记录：{len(p['move'])} 条")
    with db.tx() as conn:
        for rid, new_path in p["move"]:
            # UPDATE OR IGNORE：唯一键万一被别的进程抢先占住，只跳过这一条，
            # 不让整批事务回滚（与 repair_record_paths.py 同一手法）。
            conn.execute(
                "UPDATE OR IGNORE download_record SET author_sec_uid = ?, "
                "author_name = ?, file_path = ? WHERE id = ?",
                (RIGHT_SEC_UID, right["nickname"], new_path, rid),
            )

    print("③ 合并磁盘目录")
    for d in p.get("dirs", []):
        src, dst = Path(d["src"]), Path(d["dst"])
        dst.mkdir(parents=True, exist_ok=True)
        moved = skipped = 0
        for item in list(src.iterdir()):
            target = dst / item.name
            if target.exists():
                skipped += 1
                continue
            shutil.move(str(item), str(target))
            moved += 1
        print(f"   {src.name} -> {dst.name}：搬 {moved} 项，跳过已存在 {skipped} 项")
        if not any(src.iterdir()):
            src.rmdir()
            print(f"   源目录已空，删除：{src}")
        else:
            print(f"   ! 源目录仍有内容，保留待人工确认：{src}")

    print(f"④ 重算已下载数 -> {p['downloaded_count']}")
    db.update_author(right["id"], downloaded_count=p["downloaded_count"])

    print(f"⑤ 删除错档案 id={wrong['id']}")
    db.remove_author(wrong["id"])


def verify(db: ConfigDB, data_root: Path) -> int:
    """修完复查：错主键是否清干净、目录是否并齐、统计是否对得上。"""
    print("\n复查：")
    bad_rows = db.conn.execute(
        "SELECT COUNT(*) FROM download_record WHERE author_sec_uid = ?",
        (WRONG_SEC_UID,)).fetchone()[0]
    bad_name = db.conn.execute(
        "SELECT COUNT(*) FROM download_record WHERE author_sec_uid = ?",
        (RIGHT_SEC_UID,)).fetchone()[0]
    wrong = _author(db, WRONG_SEC_UID)
    right = _author(db, RIGHT_SEC_UID)
    unique = db.conn.execute(
        "SELECT COUNT(DISTINCT aweme_id) FROM download_record WHERE author_sec_uid = ?",
        (RIGHT_SEC_UID,)).fetchone()[0]
    print(f"  错档案还在吗：{'是' if wrong else '否'}")
    print(f"  错主键下的记录：{bad_rows} 条（应为 0）")
    print(f"  正确档案下的记录：{bad_name} 条；作品去重 {unique} 个")
    print(f"  已下载数：{right['downloaded_count'] if right else '（档案不存在）'}"
          f"（应等于 {unique}）")
    wrong_folder = wrong["folder_name"] if wrong else "旧目录"
    leftover = [p for p in (data_root / "video").glob(f"*/{wrong_folder}")
                if p.is_dir()] if (data_root / "video").is_dir() else []
    print(f"  旧目录残留：{'无' if not leftover else leftover}")
    ok = (wrong is None and bad_rows == 0 and right is not None
          and right["downloaded_count"] == unique and not leftover)
    print("  结论：" + ("OK" if ok else "还有问题，见上面"))
    return 0 if ok else 1


def main() -> int:
    global WRONG_SEC_UID, RIGHT_SEC_UID
    parser = argparse.ArgumentParser(description="订正错挂作者档案（一次性）")
    parser.add_argument("--data-root", required=True,
                        help="便携版数据根（含 config/config.db 与 video/）")
    parser.add_argument("--wrong-sec-uid", default=WRONG_SEC_UID,
                        help="错挂档案的 sec_uid（真实值不入库，执行时传）")
    parser.add_argument("--right-sec-uid", default=RIGHT_SEC_UID,
                        help="正确档案的 sec_uid")
    parser.add_argument("--apply", action="store_true", help="真正写库、搬文件（默认只演练）")
    args = parser.parse_args()
    WRONG_SEC_UID, RIGHT_SEC_UID = args.wrong_sec_uid, args.right_sec_uid

    data_root = Path(args.data_root).resolve()
    db_path = data_root / "config" / "config.db"
    if not db_path.is_file():
        print(f"库不存在：{db_path}")
        return 2

    db = ConfigDB(db_path)
    try:
        p = plan(db, data_root)
        show(db, data_root, p, args.apply)
        if not args.apply:
            return 0
        if not p["ok"]:
            print("\n计划里有需要人工确认的问题，未执行。")
            return 1
        if p.get("wrong") is None:
            return 0
        apply_plan(db, data_root, p)
        db.conn.execute("PRAGMA wal_checkpoint(FULL)")
        return verify(db, data_root)
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
