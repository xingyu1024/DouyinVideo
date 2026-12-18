# -*- coding: utf-8 -*-
"""
配置管理命令行工具（配置已迁移到 SQLite，不再手改 ini/json）。

用法示例：
    python tools/config_cli.py show                      查看全部配置
    python tools/config_cli.py set force_best_quality 1  修改下载设置
    python tools/config_cli.py name                      查看下载文件名模板
    python tools/config_cli.py name video_name "%desc_%id"  修改文件名模板（自动预览）
    python tools/config_cli.py set desc_length 30        也可以用 set 修改命名规则
    python tools/config_cli.py cookie                    查看 cookie 概况
    python tools/config_cli.py cookie --clear            清空 cookie（需重新扫码）
    python tools/config_cli.py list                      查看下载列表
    python tools/config_cli.py list-add home https://... 添加下载项
    python tools/config_cli.py list-rm 3                 删除下载项
    python tools/config_cli.py list-toggle 3             启用/禁用
    python tools/config_cli.py export backup.json        导出为 JSON（备份用）
    python tools/config_cli.py authors                   查看主页档案（作者列表）
    python tools/config_cli.py author 3                  查看单个档案详情
    python tools/config_cli.py author-toggle 3           启停档案
    python tools/config_cli.py author-rm 3               删除档案
    python tools/config_cli.py author-rename 3 新昵称     手动改昵称（同步目录）
"""

import argparse
import json
import sys
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.naming import PLACEHOLDERS, preview_template  # noqa: E402
from core.services.author_service import AuthorRegistry  # noqa: E402
from core.storage import (  # noqa: E402
    DEFAULT_DOWNLOAD_SETTINGS,
    DEFAULT_NAME_RULE,
    LIST_TYPES,
    NAME_RULE_EXTS,
    NAME_RULE_HINTS,
    NAME_RULE_LABELS,
    NAME_RULE_ORDER,
    SETTING_GROUPS,
    SETTING_SPECS,
    get_db,
    setting_label,
)


def cmd_show(db, args):
    print("数据库：", db.db_path)
    print("迁移来源：", db.get_meta("migrated_from") or "新建")
    print("\n[命名规则]")
    for k, v in db.get_name_rule().items():
        print(f"  {k:<18} {v}")
    print("\n[下载设置]")
    values = db.get_download_settings()
    for group, keys in SETTING_GROUPS.items():
        print(f"  ── {group}")
        for key in keys:
            spec = SETTING_SPECS[key]
            hint = ""
            if spec[0] == "INTEGER" and (spec[2], spec[3]) != (0, 1):
                hint = f"（{spec[2]}~{spec[3]}）"
            print(f"    {key:<22}{setting_label(key):<14}{values.get(key)}{hint}")
    print("\n[cookie]")
    print(f"  条数：{db.cookie_count()}")
    print("\n[下载列表]")
    rows = db.get_download_list(only_enabled=False)
    if not rows:
        print("  （空）")
    for r in rows:
        state = "启用" if r["enabled"] else "停用"
        err = f"  错误：{r['last_error']}" if r["last_error"] else ""
        print(f"  #{r['id']:<3} [{r['list_type']:<10}] {state}  {r['url']}{err}")

    print("\n[主页档案]")
    authors = db.get_authors(only_enabled=False)
    if not authors:
        print("  （空）跑一次主页下载即会自动建档")
    for a in authors:
        state = "启用" if a["enabled"] else "停用"
        err = f"  错误：{a['last_error']}" if a["last_error"] else ""
        print(f"  #{a['id']:<3} {a['nickname']:<18} 作品 {a['total_works']} / "
              f"视频 {a['video_count']} / 图文 {a['image_count']} / "
              f"已下载 {a['downloaded_count']}  {state}{err}")


def cmd_set(db, args):
    key, value = args.key, args.value
    if key in DEFAULT_DOWNLOAD_SETTINGS:
        db.save_download_settings(**{key: value})
        print(f"已更新 download_settings.{key} = {db.get_download_settings()[key]}")
    elif key in DEFAULT_NAME_RULE:
        cmd_name(db, Namespace(key=key, value=value))
    else:
        print(f"未知配置项：{key}")
        print("下载设置可选：" + ", ".join(DEFAULT_DOWNLOAD_SETTINGS))
        print("命名规则可选：" + ", ".join(NAME_RULE_ORDER))
        sys.exit(1)


def cmd_name(db, args):
    """下载文件名：不带参数是查看+预览，带 键 值 是修改。"""
    rule = db.get_name_rule()
    key = getattr(args, "key", None)
    if not key:
        print("[下载文件名]")
        for item in NAME_RULE_ORDER:
            value = rule.get(item)
            print(f"  {item:<18}{NAME_RULE_LABELS.get(item, item):<12}{value}")
            print(f"      说明：{NAME_RULE_HINTS.get(item, '')}")
            if item in NAME_RULE_EXTS or item == "image_album_name":
                print(f"      示例：{preview_template(item, value, NAME_RULE_EXTS.get(item, ''))}"
                      f"{'/' if item == 'image_album_name' else ''}")
        print("  可用占位符：" + "  ".join(PLACEHOLDERS))
        print('  修改：python tools/config_cli.py name video_name "%desc_%id"')
        return

    if key not in DEFAULT_NAME_RULE:
        print(f"未知命名规则项：{key}")
        print("可选：" + ", ".join(NAME_RULE_ORDER))
        sys.exit(1)
    value = getattr(args, "value", None)
    if value is None:
        print(f"{key} = {rule.get(key)}")
        print(f"示例：{preview_template(key, rule.get(key), NAME_RULE_EXTS.get(key, ''))}")
        return

    # 统一走 ConfigDB 的校验模板/数值两条路径各有规则，别在这里再判断一遍
    error, warning = db.check_name_rule(key, value)
    if error:
        print(f"× {error}")
        sys.exit(1)
    saved = db.save_name_rule(**{key: value})
    if key in NAME_RULE_EXTS or key == "image_album_name":
        sample = preview_template(key, saved.get(key), NAME_RULE_EXTS.get(key, ""))
        print(f"示例：{sample}")
    if warning:
        print(f"！{warning}")


def cmd_cookie(db, args):
    if args.clear:
        db.clear_cookies()
        print("cookie 已清空，下次运行需要重新扫码登录")
        return
    cookies = db.get_cookies()
    print(f"cookie 条数：{len(cookies)}")
    if not cookies:
        return
    domains = {}
    for c in cookies:
        domains[c.get("domain", "?")] = domains.get(c.get("domain", "?"), 0) + 1
    for d, n in sorted(domains.items(), key=lambda x: -x[1]):
        print(f"  {d}: {n} 条")
    # 只显示名称与过期时间，不打印 value
    print("\n主要字段（值已隐藏）：")
    for c in cookies[:10]:
        exp = c.get("expires")
        exp_s = "持久化" if not exp else f"{int(exp)}"
        print(f"  {c['name']:<32} expires={exp_s}")
    if len(cookies) > 10:
        print(f"  ... 其余 {len(cookies) - 10} 条")


def cmd_list(db, args):
    rows = db.get_download_list(args.type, only_enabled=False)
    if not rows:
        print("（空）")
        return
    for r in rows:
        state = "启用" if r["enabled"] else "停用"
        err = f"  错误：{r['last_error']}" if r["last_error"] else ""
        print(f"#{r['id']:<3} [{r['list_type']:<10}] {state}  {r['url']}{err}")


def cmd_list_add(db, args):
    ok = db.add_download_item(args.type, args.url, args.remark or "")
    print("已添加" if ok else "已存在（忽略）")


def cmd_list_rm(db, args):
    db.remove_download_item(args.id)
    print(f"已删除 #{args.id}")


def cmd_list_toggle(db, args):
    row = None
    for r in db.get_download_list(only_enabled=False):
        if r["id"] == args.id:
            row = r
            break
    if not row:
        print(f"未找到 #{args.id}")
        sys.exit(1)
    db.set_download_enabled(args.id, not row["enabled"])
    print(f"#{args.id} 已{'启用' if not row['enabled'] else '停用'}")


def _author_registry(db):
    return AuthorRegistry(
        db=db,
        save_dir=db.get_download_settings().get("save_dir") or "video",
        log=lambda message, level="info": None,
    )


def cmd_authors(db, args):
    rows = db.get_authors(only_enabled=not args.all)
    if not rows:
        print("（空）还没有主页档案，跑一次主页下载即会自动建档")
        return
    print(f"{'#':<4}{'昵称':<20}{'作品':>6}{'视频':>6}{'图文':>6}{'已下载':>7}  状态")
    for r in rows:
        state = "启用" if r["enabled"] else "停用"
        err = f"  错误：{r['last_error']}" if r["last_error"] else ""
        print(f"{r['id']:<4}{r['nickname']:<20}{r['total_works']:>6}{r['video_count']:>6}"
              f"{r['image_count']:>6}{r['downloaded_count']:>7}  {state}{err}")


def cmd_author(db, args):
    row = db.get_author(args.id)
    if not row:
        print(f"未找到 #{args.id}")
        sys.exit(1)
    print(f"档案 #{row['id']}  {row['nickname']}")
    print(f"  用户 id(sec_uid)：{row['sec_uid']}")
    if row["user_id"]:
        print(f"  数字 uid：{row['user_id']}")
    if row["short_id"]:
        print(f"  抖音号：{row['short_id']}")
    print(f"  主页链接：{row['homepage_url'] or row['canonical_url'] or '（无）'}")
    if row["canonical_url"]:
        print(f"  规范链接：{row['canonical_url']}")
    print(f"  作品数：{row['total_works']}  视频：{row['video_count']}  "
          f"图文：{row['image_count']}  已下载：{row['downloaded_count']}")
    print(f"  保存目录名：{row['folder_name'] or '（未设）'}")
    print(f"  最近采集：{row['last_collect_at'] or '从未'}")
    if row["last_error"]:
        print(f"  上次错误：{row['last_error']}")
    history = db.get_author_nickname_history(row["id"])
    if history:
        print("  改名履历：")
        for h in history:
            flag = "已改目录" if h["renamed"] else "未改目录"
            print(f"    {h['changed_at']}  {h['old_name']} → {h['new_name']}（{flag}）")


def cmd_author_toggle(db, args):
    row = db.get_author(args.id)
    if not row:
        print(f"未找到 #{args.id}")
        sys.exit(1)
    db.set_author_enabled(args.id, not row["enabled"])
    print(f"#{args.id} 已{'启用' if not row['enabled'] else '停用'}")


def cmd_author_rm(db, args):
    if not db.get_author(args.id):
        print(f"未找到 #{args.id}")
        sys.exit(1)
    db.remove_author(args.id)
    print(f"已删除 #{args.id}（下载清单里的关联会自动置空，磁盘文件不动）")


def cmd_author_rename(db, args):
    """手动改昵称：主要用于事后校正目录名，会同步把磁盘目录改名。"""
    row = db.get_author(args.id)
    if not row:
        print(f"未找到 #{args.id}")
        sys.exit(1)
    registry = _author_registry(db)
    updated = registry.rename_author_dirs(row["folder_name"] or row["nickname"], args.nickname)
    record = db.apply_nickname_change(args.id, args.nickname, args.nickname, renamed=updated)
    print(f"#{args.id} {record['nickname_prev']} → {record['nickname']}"
          f"（目录{'已同步改名' if updated else '无需改动或不存在'}）")


def cmd_export(db, args):
    data = {
        "name_rule": db.get_name_rule(),
        "download_settings": db.get_download_settings(),
        "cookies": db.get_cookies(),
        "download_list": [
            {k: v for k, v in r.items() if k != "id"}
            for r in db.get_download_list(only_enabled=False)
        ],
        "authors": [
            {k: v for k, v in r.items() if k != "id"}
            for r in db.get_authors(only_enabled=False)
        ],
    }
    Path(args.path).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"已导出到 {args.path}（含 cookie，请妥善保管）")


def main():
    parser = argparse.ArgumentParser(description="DouyinVideo 配置管理")
    parser.add_argument("--db", help="指定数据库路径，默认 config/config.db")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("show", help="显示全部配置").set_defaults(func=cmd_show)

    p = sub.add_parser("set", help="修改配置项")
    p.add_argument("key")
    p.add_argument("value")
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("name", help="查看或修改下载文件名模板")
    p.add_argument("key", nargs="?", help="模板项，如 video_name；省略则显示全部")
    p.add_argument("value", nargs="?", help="新的模板；省略则只看当前值")
    p.set_defaults(func=cmd_name)

    p = sub.add_parser("cookie", help="查看或清空 cookie")
    p.add_argument("--clear", action="store_true")
    p.set_defaults(func=cmd_cookie)

    p = sub.add_parser("list", help="查看下载列表")
    p.add_argument("--type", choices=LIST_TYPES, help="按类型过滤")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("list-add", help="添加下载项")
    p.add_argument("type", choices=LIST_TYPES)
    p.add_argument("url")
    p.add_argument("--remark", help="备注")
    p.set_defaults(func=cmd_list_add)

    p = sub.add_parser("list-rm", help="删除下载项")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_list_rm)

    p = sub.add_parser("list-toggle", help="切换启用状态")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_list_toggle)

    p = sub.add_parser("export", help="导出为 JSON")
    p.add_argument("path")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("authors", help="查看主页档案")
    p.add_argument("--all", action="store_true", help="包含已停用的档案")
    p.set_defaults(func=cmd_authors)

    p = sub.add_parser("author", help="查看单个档案详情")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_author)

    p = sub.add_parser("author-toggle", help="启用/停用档案")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_author_toggle)

    p = sub.add_parser("author-rm", help="删除档案")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_author_rm)

    p = sub.add_parser("author-rename", help="手动改昵称并同步目录")
    p.add_argument("id", type=int)
    p.add_argument("nickname")
    p.set_defaults(func=cmd_author_rename)

    args = parser.parse_args()
    db = get_db(args.db)
    try:
        args.func(db, args)
    except ValueError as exc:
        print(f"错误：{exc}")
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
