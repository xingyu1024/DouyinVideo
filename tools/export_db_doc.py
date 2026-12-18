# -*- coding: utf-8 -*-
"""把配置库整理成 markdown 文档。

为什么做成工具而不是手写文档：表结构会随 `_ensure_columns` 原地升级而变，
手写的字段表第二次改库就会过时。这个脚本每次都从**真实库**读
PRAGMA / sqlite_master，字段说明是人工维护的一层注解，两边合并输出。

用法：
    python tools/export_db_doc.py                # 生成 docs/database.md
    python tools/export_db_doc.py --out 其他.md

注意：走 `ConfigDB`（WAL 模式下裸读主文件是旧快照）；cookies 表只输出
统计，不落任何 cookie 值。
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.storage import ConfigDB  # noqa: E402

OUT_DEFAULT = ROOT / "docs" / "database.md"

# ---------------------------------------------------------------- 人工注解层
# table -> (用途, {字段: 说明}, 备注)
# 说明缺失的字段留空即可，生成时会显示为空单元格，不会报错。

TABLES: dict[str, tuple[str, dict[str, str], str]] = {
    "author": (
        "主页档案（作者）。以 `sec_uid` 为主键来源，界面「主页清单」读的就是这张表。",
        {
            "id": "自增主键",
            "sec_uid": "抖音secUid，全局唯一，档案主键",
            "user_id": "数字 uid",
            "short_id": "短号；抖音在无短号时会给字符串 \"0\"，按空处理",
            "nickname": "当前昵称",
            "nickname_prev": "上一个昵称（改名前留痕）",
            "folder_name": "磁盘目录名，改名时随 `rename_author()` 同步挪目录",
            "avatar_url": "头像地址",
            "homepage_url": "主页链接，一律存展开后的长链（www.douyin.com/user/<sec_uid>）；老库里的短链会在下次采集时被替掉",
            "canonical_url": "规范化后的主页链接（www.douyin.com/user/<sec_uid>）",
            "total_works": "抖音主页 SSR 报的作品计数（aweme_count）；建档和昵称未变的同步时覆盖，采集收尾不写它，所以跟实际采到的条数允许对不上",
            "video_count": "最近一次采集中视频的个数（覆盖写）",
            "image_count": "最近一次采集中图集的个数（覆盖写）",
            "downloaded_count": "累计已下载作品数，按 aweme_id 去重；新建档案时按 download_record 回填",
            "last_collect_at": "最近一次采集时间",
            "last_error": "最近一次采集/下载的失败原因，成功时清空",
            "enabled": "是否启用：1 启用 / 0 停用",
            "remark": "备注",
            "sort_order": "手动排序值，小者靠前",
            "save_dir": "保存位置覆写值；非空时优先，为空则按 全局save_dir/模式目录/folder_name 推导。改它不搬已有文件",
            "created_at": "建档时间",
            "updated_at": "最近更新时间",
        },
        "改名必须走 `AuthorRegistry.rename_author()`：先改磁盘目录、再落库、最后写履历。",
    ),
    "author_nickname_history": (
        "昵称改名履历。档案页的「改名履历」读这里。",
        {
            "id": "自增主键",
            "author_id": "关联 author(id)，作者删除时级联删除",
            "old_name": "改名前昵称",
            "new_name": "改名后昵称",
            "old_folder": "改名前磁盘目录名",
            "new_folder": "改名后磁盘目录名",
            "renamed": "是否真的发生了磁盘目录改名：1 是 / 0 仅改昵称",
            "changed_at": "改名时间",
        },
        "",
    ),
    "cookies": (
        "浏览器 Cookie（接管浏览器后同步进来，供下载器带登录态请求）。含登录凭据，"
        "本文档不展示任何 value。",
        {
            "id": "自增主键",
            "name": "cookie 名",
            "value": "cookie 值（敏感，不展示）",
            "domain": "作用域域名",
            "path": "作用域路径",
            "expires": "过期时间（Unix 秒，浮点）",
            "http_only": "HttpOnly 标记",
            "secure": "Secure 标记",
            "same_site": "SameSite 属性",
            "updated_at": "最近写入时间",
        },
        "",
    ),
    "download_list": (
        "主页清单（下载任务列表）。界面「主页清单」页的数据源之一；"
        "建档成功的行通过 author_id 关联到 author。",
        {
            "id": "自增主键",
            "list_type": "清单类型，CHECK 限定 home/like/collection；接口层已不再把 like 作为可选类型返回",
            "url": "主页链接（原样保存，可能是短链）",
            "remark": "备注（自动补录的行会写「未知类型（自动补录）」一类说明）",
            "enabled": "是否启用",
            "last_error": "最近一次失败原因，成功时清空",
            "sort_order": "手动排序值",
            "author_id": "关联 author(id)；作者删除时置空（SET NULL），不随作者删除",
            "created_at": "入清单时间",
        },
        "删除作者档案时 download_list 行保留，仅解除关联。",
    ),
    "download_record": (
        "下载记录（作品级，全局去重表）。「下载记录」页的作品明细读这里；"
        "去重只看「成功的主媒体记录」。",
        {
            "id": "自增主键",
            "aweme_id": "作品 id，去重的主键之一",
            "author_sec_uid": "作者 secUid；早期建档失败那批老数据为空串，此时退化为按昵称匹配",
            "author_name": "作者昵称（作品自带的）",
            "title": "作品描述 / 文件名",
            "media_type": "媒体类型：video/image_album/image/music/cover/avatar",
            "file_path": "落盘相对路径",
            "file_size": "文件字节数",
            "width": "视频宽（图片为 0）",
            "height": "视频高（图片为 0）",
            "status": "success / failed 等状态",
            "error_message": "失败原因",
            "task_run_id": "产生这条记录的任务，关联 task_run(id)",
            "published_at": "作品发布时间（'YYYY-MM-DD HH:MM:SS'，可字典序排序）；空 = 未知，老记录在下次采集命中该作品时回填",
            "downloaded_at": "下载完成时间",
        },
        "UNIQUE (aweme_id, file_path)：同一作品的主媒体只记一条，图集的多张图各记一条。",
    ),
    "download_settings": (
        "全局设置，单行表（id 恒为 1）。设置页的全部项都落在这一行里。",
        {
            "id": "恒为 1（CHECK 约束）",
            "user_avatar_download": "下载作者头像",
            "video_cover_download": "下载视频封面",
            "video_music_download": "下载视频音乐",
            "video_desc_download": "保存视频描述",
            "image_music_download": "下载图集音乐",
            "image_desc_download": "保存图集描述",
            "quick_download": "快速下载",
            "frontpage_only": "仅主页作品",
            "force_best_quality": "强制最高画质",
            "init_url": "接管浏览器时打开的初始链接",
            "skip_existing": "跳过已下载作品（按 download_record 判定）",
            "thread_count": "下载线程数",
            "request_timeout": "请求超时（秒）",
            "retry_count": "失败重试次数",
            "chunk_size_kb": "分块大小（KB）",
            "min_file_size_kb": "小于该大小的文件丢弃（KB）",
            "scroll_wait": "滚动采集每屏等待（秒）",
            "headless": "浏览器无头模式",
            "save_dir": "全局保存目录",
            "log_level": "日志级别",
            "log_dir": "日志目录",
            "log_keep_days": "日志保留天数，0 = 永久",
            "prefer_h264": "**已在 D125 下线**：列留在老库里但不再读写（`SETTING_SPECS` 名单一撤，"
                           "读写两侧都按名单取键，孤儿列自动忽略）；新建库由 spec 决定不再带这一列",
            "updated_at": "最近修改时间",
        },
        "改库时不要重建这张表：新增列走 `_ensure_columns` 原地升级，保住既有设置。",
    ),
    "meta": (
        "元信息键值对：schema 版本、建库时间、迁移来源等。",
        {"key": "键", "value": "值（schema_version 当前为 4）"},
        "",
    ),
    "name_rule": (
        "文件名模板，单行表（id 恒为 1）。改动前必须过 `core/naming.check_template`："
        "错误 = 拒绝保存，警告 = 允许但提示覆盖风险。",
        {
            "id": "恒为 1（CHECK 约束）",
            "datetime_format": "时间戳格式（strftime）",
            "desc_length": "描述截断长度",
            "video_name": "视频文件名模板",
            "image_name": "图集内图片文件名模板",
            "image_album_name": "图集目录名模板",
            "avatar_name": "头像文件名模板",
            "updated_at": "最近修改时间",
        },
        "",
    ),
    "task_run": (
        "任务历史（每次任务一行）。「下载记录」页的任务历史读这里；"
        "计数是基线差值口径（pool.stats 是累计的，不能直接用）。",
        {
            "id": "自增主键",
            "task_type": "任务类型：home/like/my_like/favorite/collection/single/batch",
            "target_url": "任务目标链接",
            "target_label": "目标显示名（作者昵称等）",
            "status": "running/completed/cancelled/failed/partial",
            "total_count": "采集到的作品总数",
            "success_count": "本次成功数",
            "failed_count": "本次失败数",
            "skipped_count": "本次跳过数（已存在等）",
            "total_bytes": "本次下载总字节",
            "started_at": "开始时间",
            "finished_at": "结束时间",
            "trigger": "触发来源：manual（界面）/ ui（界面任务）/ 其他",
        },
        "",
    ),
}

# 哪些表输出样例行、输出几行；cookies 一律不给样例
SAMPLES: dict[str, int] = {
    "author": 3,
    "author_nickname_history": 3,
    "download_list": 5,
    "download_record": 3,
    "task_run": 5,
    "meta": 10,
    "name_rule": 1,
    "download_settings": 1,
}

# 样例里要整体隐掉的列
REDACTED = {"cookies": {"value"}}

# 长文本截断
CELL_MAX = 60


def fmt_cell(value) -> str:
    if value is None:
        return "NULL"
    text = str(value).replace("|", "\\|").replace("\n", " ")
    if len(text) > CELL_MAX:
        text = text[: CELL_MAX - 1] + "…"
    return text or "（空串）"


def table_doc(db: ConfigDB, name: str) -> str:
    purpose, col_desc, note = TABLES.get(name, ("", {}, ""))
    lines = [f"## {name}", "", purpose, ""]

    cols = db.conn.execute(f'PRAGMA table_info("{name}")').fetchall()
    lines += ["| 字段 | 类型 | 约束 | 说明 |", "|---|---|---|---|"]
    for _cid, col, ctype, notnull, dflt, pk in cols:
        cons = []
        if pk:
            cons.append("主键" if pk == 1 else f"主键(复合{pk})")
        if notnull and not pk:
            cons.append("NOT NULL")
        if dflt is not None:
            cons.append(f"默认 `{dflt}`")
        lines.append(f"| `{col}` | {ctype or '—'} | {'；'.join(cons) or '—'} | {col_desc.get(col, '')} |")
    lines.append("")

    # 建表语句里的 UNIQUE / CHECK（PRAGMA 不给这些）
    ddl = db.conn.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()[0] or ""
    extras = [
        ln.strip().rstrip(",")
        for ln in ddl.splitlines()
        if ("UNIQUE" in ln or "CHECK" in ln or "REFERENCES" in ln) and ln.strip().startswith(("UNIQUE", "CHECK"))
    ]
    if extras:
        lines += ["表级约束：", *[f"- `{e}`" for e in extras], ""]

    idx = db.conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL", (name,)).fetchall()
    if idx:
        lines += ["索引：", *[f"- `{s[0]}`" for s in idx], ""]

    cnt = db.conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    lines += [f"当前 **{cnt}** 行。"]
    if note:
        lines += [f"> {note}"]
    lines.append("")

    n = SAMPLES.get(name, 0)
    if n and cnt:
        redact = REDACTED.get(name, set())
        rows = db.conn.execute(f'SELECT * FROM "{name}" LIMIT {n}').fetchall()
        if rows:
            keys = [k for k in rows[0].keys() if k not in redact]
            lines += [f"样例（前 {len(rows)} 行{'，敏感列已隐去' if redact else ''}）：", ""]
            lines += ["| " + " | ".join(keys) + " |", "|" + "---|" * len(keys)]
            for row in rows:
                lines.append("| " + " | ".join(fmt_cell(row[k]) for k in keys) + " |")
            lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=OUT_DEFAULT)
    args = parser.parse_args()

    db = ConfigDB()
    names = [
        r[0]
        for r in db.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    unknown = [n for n in names if n not in TABLES]
    if unknown:
        print(f"警告：这些表没有人工注解，将只输出结构：{', '.join(unknown)}")

    total = {n: db.conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    version = db.conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    version = version[0] if version else "?"

    parts = [
        "<!-- 本文件由 tools/export_db_doc.py 自动生成，不要手改；改库后重新跑一遍即可。 -->",
        "",
        "# 数据库说明",
        "",
        f"- 配置库：`config/config.db`（SQLite，WAL 模式），schema **v{version}**",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"- 共 {len(names)} 张表：{'、'.join(f'`{n}`' for n in names)}",
        "",
        "## 总览",
        "",
        "| 表 | 行数 | 用途 |",
        "|---|---:|---|",
    ]
    for n in names:
        purpose = TABLES.get(n, ("", {}, ""))[0].split("。")[0]
        parts.append(f"| [`{n}`](#{n}) | {total[n]} | {purpose} |")

    parts += [
        "",
        "## 使用约定（改库前必读）",
        "",
        "- 库跑在 **WAL** 模式：备份用 `ConfigDB.backup_to(path)`，不要 `cp` 主文件；"
        "直接读主文件拿到的是未 checkpoint 的旧快照。",
        "- 多线程访问必须走 `ConfigDB.conn`（`_GuardedConnection`），不要持有裸连接："
        "共用连接时 cursor 是惰性的，execute 与 fetchone 之间被别的线程插队会拿到 None。",
        "- 改表结构不要重建库：用 `_ensure_columns` + 新增表原地升级，保住 cookie 与设置。",
        "- `downloaded_count` 是**累计**字段（按 aweme_id 去重），`video_count`/`image_count` 是"
        "**最近一次采集**的覆盖写（界面「采集数」列 = 这两项之和）；`total_works` **不是采集出来的**，"
        "它来自抖音主页 SSR 的 `aweme_count`，只在建档与昵称未变的同步里按计数覆盖，采集收尾不碰它——"
        "所以它跟上面三个字段允许对不上（主页计数会把审核中、仅自己可见、刚删还没回收的作品也算进去）。"
        "任务计数用 `task_run` 的基线差值，不要用 `pool.stats`（那是进程累计值）。",
        "- 删除作者档案只删记录：磁盘文件一律不动，`download_record` 保留（它是全局去重表）。",
        "",
        "---",
        "",
    ]
    parts += [table_doc(db, n) for n in names]

    args.out.write_text("\n".join(parts), encoding="utf-8")
    print(f"已生成 {args.out}（{len(parts)} 段，{args.out.stat().st_size // 1024} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
