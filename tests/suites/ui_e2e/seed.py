# -*- coding: utf-8 -*-
"""沙箱数据根的种子数据。

界面 e2e 里有一批用例的前提是"库里真有行"（媒体库与作品记录那两段按空库只会走到
「共 0 个文件」，行内编辑 / 行内采集 / 行内检查那三段至少要主页清单有一行）。
以前这列靠外部脚本把数据种进临时目录，收据就多一步没人复核的隐藏前提；现在套件自带。

**只在 `DY_DATA_ROOT` 显式指到某个目录、且解析出来的 `config.db` 确实落在它里面时种**：
真库里塞 90 条假作品是破坏数据，而"设了变量但库在别处"正是需要防住的那一类误配。
"""

from __future__ import annotations

import os
from pathlib import Path

SEC_UIDS = [f"MS4wLjABAAAA000000000000000000000000000000000{i}" for i in (1, 2, 3)]
NAMES = ["沙箱甲作者", "沙箱乙作者", "沙箱丙作者"]
PER_AUTHOR = 30          # 90 件：够媒体库翻几轮，又不至于让一次 e2e 变成磁盘测试


def sandbox_root() -> Path | None:
    """判定"这是一次沙箱运行"，是则返回那个根，否则 None。

    认的是两件事：变量给了根，且内核实际用的库路径就在那个根里 —— 后者挡掉
    "设了变量但库不跟着走"的误配（那种情况下种数据会写进真实库）。
    """
    raw = (os.environ.get("DY_DATA_ROOT") or "").strip()
    if not raw:
        return None
    from core.storage.constants import DEFAULT_DB_PATH

    root = Path(raw).resolve()
    db = Path(DEFAULT_DB_PATH).resolve()
    return root if root in db.parents else None


def seed() -> str:
    """种一份可复现的最小数据，回一句给人看的说明；不是沙箱就什么都不做。"""
    root = sandbox_root()
    if root is None:
        return ""

    from core.storage.constants import DEFAULT_DB_PATH
    from core.storage.db import ConfigDB

    db = ConfigDB(DEFAULT_DB_PATH)
    db.init_schema()
    if db.conn.execute("select count(*) from author").fetchone()[0]:
        db.close()
        return "已有数据，未重复种"

    for sec_uid, name in zip(SEC_UIDS, NAMES):
        db.upsert_author(
            sec_uid=sec_uid,
            nickname=name,
            folder_name=name,
            homepage_url=f"https://www.douyin.com/user/{sec_uid}",
        )

    # 一件作品 = 一行记录 + 磁盘上真有一个文件：记录行的 file_exists、媒体库的
    # 取图（走 core.paths.previewable 那道后缀白名单）判的都是"文件在不在"。
    # 内容不是真视频，解码失败只会让墙上退化成占位格，不影响这些断言。
    run_id = db.start_task_run("download", target_label="沙箱这一批")
    rows = []
    index = 0
    for sec_uid, name in zip(SEC_UIDS, NAMES):
        media_dir = root / "media" / name
        media_dir.mkdir(parents=True, exist_ok=True)
        for _ in range(PER_AUTHOR):
            index += 1
            aweme_id = f"74100000000000{index:04d}"
            (media_dir / f"{aweme_id}.mp4").write_bytes(b"\x00" * 4096)
            rows.append({
                "aweme_id": aweme_id,
                "media_type": "video",
                "file_path": f"media/{name}/{aweme_id}.mp4",
                "file_size": 4096,
                "title": f"{name}的作品 {index}",
                "author_sec_uid": sec_uid,
                "author_name": name,
                "task_run_id": run_id,
                "published_at": f"2026-10-{(index % 28) + 1:02d}",
            })
    db.add_download_records(rows)
    db.finish_task_run(run_id, total_count=len(rows), success_count=len(rows))

    # 断点续传：再种一条**被停止**的 home run（cancelled + 可续类型）。
    # 记录页选中它时详情列才出「继续下载」——界面 e2e 的正反两组断言
    # （选中它：按钮在；选中上面那条 completed 的 download run：按钮不在）
    # 都要这份数据。它不带作品记录：续跑入口只认 run 行本身。
    stop_id = db.start_task_run(
        "home",
        target_url=f"https://www.douyin.com/user/{SEC_UIDS[0]}",
        target_label=f"{NAMES[0]}（已停止）",
    )
    db.finish_task_run(stop_id, status="cancelled",
                       total_count=PER_AUTHOR, success_count=PER_AUTHOR // 2)
    db.close()
    return (f"{len(SEC_UIDS)} 位主播 / {len(rows)} 条视频记录 / "
            f"task_run={run_id} / stopped_run={stop_id}")
