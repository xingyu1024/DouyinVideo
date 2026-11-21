# -*- coding: utf-8 -*-
"""一次性修复：把改名后失效的 `download_record.file_path` 回写到盘上真实路径。

改名只挪磁盘目录、不回写记录路径（数据层 §5），于是老记录集体指向已经不存在
的旧目录。读取侧的回退解析（core/services/record_paths.py）能显示正确，但历史上
已经坏掉的路径仍在库里；这个脚本按**同一份解析结果**批量写回，让旧版本内核、
以及任何不经过回退解析的工具也能读到文件。

只改目录段，不改文件名、不改 title、不动 aweme_id —— 去重表的主键之一含
file_path，乱改会撞唯一约束（脚本会先查冲突并跳过）。

用法（默认只读演练，加 --apply 才写）：
    .venv/Scripts/python.exe tools/repair_record_paths.py --db <config.db>
    .venv/Scripts/python.exe tools/repair_record_paths.py --db <config.db> --apply

数据根默认取库文件的上两级（config/config.db → 仓库根，data/config/config.db →
便携版 data/），不对就用 --data-root 指定。写之前一定先 ConfigDB.backup_to()
备份：库跑在 WAL 模式下，直接 cp 主文件会拿到旧快照。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.services.record_paths import PathResolver  # noqa: E402
from core.storage import ConfigDB  # noqa: E402

Repair = Tuple[int, str, str]


def collect_plan(db: Any, resolver: PathResolver) -> Dict[str, Any]:
    """扫全表，列出「原路径已失效、但能按档案当前目录名找回」的记录。

    只读，不写库。返回 plan / conflicts / still_missing，供 dry-run 与 apply 共用。
    """
    rows = db.conn.execute(
        "SELECT id, aweme_id, file_path, author_sec_uid FROM download_record "
        "WHERE file_path IS NOT NULL AND file_path <> '' ORDER BY id"
    ).fetchall()
    plan: List[Repair] = []
    conflicts: List[Repair] = []
    still_missing = 0
    already_ok = 0

    for row in rows:
        rel = str(row["file_path"] or "").strip()
        if not rel:
            continue
        direct = Path(rel)
        if not direct.is_absolute():
            direct = resolver.data_root / direct
        if direct.is_file():
            already_ok += 1
            continue

        hit = resolver.resolve(rel, str(row["author_sec_uid"] or ""),
                               guard="repair")
        if hit is None:
            still_missing += 1
            continue
        new_rel = hit[0]
        if new_rel == rel:
            already_ok += 1
            continue
        # 去重表对 (aweme_id, file_path) 有唯一约束：改名后若同一作品又下过一次，
        # 新记录已经占了目标路径，那条旧记录不能挤过去，跳过并如实报出来。
        dup = db.conn.execute(
            "SELECT 1 FROM download_record WHERE aweme_id = ? AND file_path = ? "
            "AND id <> ? LIMIT 1",
            (row["aweme_id"], new_rel, row["id"]),
        ).fetchone()
        if dup:
            conflicts.append((row["id"], rel, new_rel))
            continue
        plan.append((row["id"], rel, new_rel))

    return {"scanned": len(rows), "already_ok": already_ok,
            "plan": plan, "conflicts": conflicts,
            "still_missing": still_missing}


def apply_plan(db: Any, plan: List[Repair]) -> int:
    """按 id 逐条回写，返回真正更新的行数。

    `UPDATE OR IGNORE` 是第二道保险：即便 collect_plan 之后有别的进程插进来
    写了同名记录，也只是这一条不生效，不会让整批事务回滚。
    """
    fixed = 0
    with db.tx() as conn:
        for rid, _old, new_rel in plan:
            cur = conn.execute(
                "UPDATE OR IGNORE download_record SET file_path = ? WHERE id = ?",
                (new_rel, rid),
            )
            fixed += max(0, cur.rowcount or 0)
    return fixed


def count_missing(db: Any, resolver: PathResolver) -> int:
    """复查：不做回退、直接按落库路径判存在，数还有多少条读不到文件。"""
    missing = 0
    for row in db.conn.execute(
        "SELECT file_path FROM download_record "
        "WHERE file_path IS NOT NULL AND file_path <> ''"
    ).fetchall():
        p = Path(str(row["file_path"] or ""))
        if not p.is_absolute():
            p = resolver.data_root / p
        if not p.is_file():
            missing += 1
    return missing


def main() -> int:
    parser = argparse.ArgumentParser(description="修复改名后失效的下载记录路径")
    parser.add_argument("--db", required=True, help="config.db 路径")
    parser.add_argument("--data-root", default="", help="数据根（默认取库的上两级）")
    parser.add_argument("--apply", action="store_true", help="真正写库（默认只演练）")
    parser.add_argument("--examples", type=int, default=5, help="演练时展示几条样例")
    args = parser.parse_args()

    db_path = Path(args.db).resolve()
    if not db_path.is_file():
        print(f"库不存在：{db_path}")
        return 2
    data_root = (Path(args.data_root).resolve() if args.data_root
                 else db_path.parent.parent)

    db = ConfigDB(db_path)
    resolver = PathResolver(db=db, data_root=data_root)
    try:
        report = collect_plan(db, resolver)
        print(f"库：{db_path}")
        print(f"数据根：{data_root}")
        print(f"扫描 {report['scanned']} 条记录；路径正常 {report['already_ok']} 条；"
              f"待修 {len(report['plan'])} 条；"
              f"唯一约束冲突跳过 {len(report['conflicts'])} 条；"
              f"盘上确实找不到 {report['still_missing']} 条")
        for rid, old, new in report["plan"][:max(0, args.examples)]:
            print(f"  #{rid}  {old}  ->  {new}")

        if not args.apply:
            print("\n演练结束（未写库）。确认无误后加 --apply 执行。")
            return 0
        if not report["plan"]:
            print("\n没有需要修复的记录，未写库。")
            return 0

        stamp = time.strftime("%Y%m%d_%H%M%S")
        backup = db_path.parent / f"{db_path.stem}.bak.{stamp}.db"
        print(f"\n先备份：{db.backup_to(backup)}")
        fixed = apply_plan(db, report["plan"])
        left = count_missing(db, resolver)
        print(f"已回写 {fixed} 条；复查仍有 {left} 条读不到文件"
              f"（其中 {report['still_missing']} 条本来就盘上找不到）")
        print("库已更新；正在运行的程序请重启一次，让它重新读记录。")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
