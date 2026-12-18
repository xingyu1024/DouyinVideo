# -*- coding: utf-8 -*-
"""
应用入口。

交互模式：  python app/main.py
命令行模式：python app/main.py home --url "https://v.douyin.com/xxxx/"
            python app/main.py batch --threads 8
            python app/main.py set thread_count 8
            python app/main.py show
            python app/main.py authors

所有可配置项都保存在 config/config.db，不再有 ini / json 配置文件。
"""

from __future__ import annotations

import argparse
import signal
import sys
from pathlib import Path
from typing import Any, List, Optional

# 先于一切：修 Windows 控制台编码 + 清代理
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.bootstrap import fix_windows_encoding  # noqa: E402
from core.env import clear_proxy_env  # noqa: E402
fix_windows_encoding()
clear_proxy_env()

# 允许以脚本方式直接运行：python app/main.py
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "app"

from app.container import build_runtime  # noqa: E402
from core.errors import NoneDataError, write_error_log  # noqa: E402
from core.naming import PLACEHOLDERS, preview_template  # noqa: E402
from core.storage import (  # noqa: E402
    NAME_RULE_EXTS,
    NAME_RULE_HINTS,
    NAME_RULE_LABELS,
    NAME_RULE_ORDER,
    SETTING_GROUPS,
    SETTING_SPECS,
    ConfigDB,
    setting_label,
)

MODES = ("home", "like", "collection", "favorite", "batch")
# 只查看/设置配置，不需要启动浏览器与日志会话
CONFIG_MODES = ("set", "show", "logs", "authors")

BANNER = """=====================================================
        抖音作品下载工具
        配置与清单保存在 config/config.db
====================================================="""

MENU = """-----------------------------------------------------
1. 下载用户主页作品\t\t2. 下载用户喜欢作品
3. 下载用户作品合集\t\t4. 下载自己收藏作品
5. 批量下载用户作品\t\t6. 设置
7. 查看设置\t\t\t8. 查看主页档案
0. 退出程序
-----------------------------------------------------"""


# ---------------- 命令行 ----------------


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="app.main",
        description="抖音作品下载工具（配置保存在 SQLite）",
    )
    parser.add_argument("mode", nargs="?",
                        choices=(*MODES, *CONFIG_MODES),
                        help="任务类型（home/like/collection/favorite/batch）、"
                             "set/show 改配置、logs 看日志；省略则进入交互菜单")
    parser.add_argument("extra", nargs="*",
                        help="set 模式下为 键 值；logs 模式下为子命令")
    parser.add_argument("--url", help="目标链接，可直接粘贴整段分享文案（不加引号也行）")
    parser.add_argument("--threads", type=int, help="下载线程数（覆盖数据库设置）")
    parser.add_argument("--headless", action="store_true", help="无头模式（需先登录过）")
    parser.add_argument("--db", help="指定配置库路径")
    parser.add_argument("--lines", type=int, default=200,
                        help="logs 模式显示的行数（默认 200）")
    return parser.parse_args(argv)


# ---------------- 设置 ----------------


def print_name_rule(db: ConfigDB) -> None:
    """下载文件名模板一览：当前值 + 样例文件名。"""
    rule = db.get_name_rule()
    print("\n[下载文件名]")
    for key in NAME_RULE_ORDER:
        value = rule.get(key)
        print(f"  {key:<18}{NAME_RULE_LABELS.get(key, key):<12}{value}")
        print(f"      {NAME_RULE_HINTS.get(key, '')}")
    print("  样例：")
    print(f"    视频：{preview_template('video_name', rule['video_name'], '.mp4')}")
    print(f"    图集目录：{preview_template('image_album_name', rule['image_album_name'])}/")
    print(f"    图集内图片：{preview_template('image_name', rule['image_name'], '.jpeg')}")
    print(f"    头像：{preview_template('avatar_name', rule['avatar_name'], '.jpeg')}")
    print("  占位符：" + "  ".join(PLACEHOLDERS))
    print('  修改示例：video_name=%authorName_%desc_%id')


def print_settings(db: ConfigDB) -> None:
    values = db.get_download_settings()
    print(f"\n配置库：{db.db_path}")
    print_name_rule(db)
    for group, keys in SETTING_GROUPS.items():
        print(f"\n[{group}]")
        for key in keys:
            label = setting_label(key)
            spec = SETTING_SPECS[key]
            hint = ""
            if spec[0] == "INTEGER" and (spec[2], spec[3]) != (0, 1):
                hint = f"（{spec[2]}~{spec[3]}）"
            print(f"  {key:<22}{label:<14}{values.get(key)}{hint}")
    print(f"\nCookie：{db.cookie_count()} 条")
    print(f"下载清单：{db.download_list_count()} 条")
    print(f"主页档案：{db.author_count()} 条")


def print_authors(db: ConfigDB) -> None:
    """主页档案一览：作者、作品构成与已下载数。"""
    rows = db.get_authors(only_enabled=False)
    print(f"\n主页档案：{len(rows)} 条（跑一次主页下载会自动建档）")
    if not rows:
        return
    print("  #    昵称                作品   视频   图文   已下载")
    for r in rows:
        nickname = r["nickname"] + ("" if r["enabled"] else "（停用）")
        err = f"   错误：{r['last_error']}" if r["last_error"] else ""
        print(f"  {r['id']:<5}{nickname:<20}{r['total_works']:>5}"
              f"{r['video_count']:>7}{r['image_count']:>7}"
              f"{r['downloaded_count']:>8}{err}")


def resolve_url_arg(args: argparse.Namespace) -> Optional[str]:
    """
    组装命令行里的链接输入。

    用户在 cmd / bash 里直接粘贴分享文案又没加引号时，shell 会按空格把它
    拆成多个参数：--url 只拿到第一段中文，网址落进 extra。这里把 --url 与
    后面的位置参数拼回一整段，交给服务层的 parse_share_text 去提取，
    因此加不加引号都能用。
    """
    parts: List[str] = []
    if args.url:
        parts.append(args.url)
    parts.extend(args.extra or [])
    text = " ".join(parts).strip()
    return text or None


def apply_setting(db: ConfigDB, key: str, raw: str) -> Any:
    if key in db.get_name_rule():  # 下载文件名（命名规则）
        value = db.save_name_rule(**{key: raw}).get(key)
        print(f"已保存 {key} = {value}")
        if key in NAME_RULE_EXTS or key == "image_album_name":
            print(f"  样例：{preview_template(key, value, NAME_RULE_EXTS.get(key, ''))}"
                  f"{'/' if key == 'image_album_name' else ''}")
        return value
    if key not in SETTING_SPECS:
        raise KeyError(f"未知设置项：{key}（可用 python app/main.py show 查看）")
    value = db.set_setting(key, raw)
    print(f"已保存 {key} = {value}")
    return value


def settings_loop(db: ConfigDB, service: Any = None) -> None:
    """交互式改设置：输入 键=值，直接回车返回上级。"""
    while True:
        print("\n输入「键=值」修改，例如 thread_count=8")
        print("  下载文件名输入 name 查看、video_name=模板 修改；直接回车返回")
        raw = input("> ").strip()
        if not raw:
            return
        if raw.lower() in ("name", "文件名", "文件名模板"):
            print_name_rule(db)
            continue
        if "=" not in raw:
            print("格式应为 键=值，例如 thread_count=8")
            continue
        key, _, value = raw.partition("=")
        key, value = key.strip(), value.strip()
        try:
            apply_setting(db, key, value)
        except KeyError as exc:
            print(exc)
            continue
        except ValueError as exc:  # 命名规则校验失败
            print(f"× {exc}")
            continue
        if service is not None:
            service.apply_settings()
            if key == "thread_count":
                print("提示：进度条行数在下次启动后按新线程数显示")


# ---------------- 执行 ----------------


def run_mode(runtime: Any, mode: str, url: Optional[str] = None) -> None:
    service = runtime.service
    if mode == "home":
        service.download_home(url)
    elif mode == "like":
        service.download_like(url)
    elif mode == "collection":
        service.download_collection(url)
    elif mode == "favorite":
        service.download_favorite()
    elif mode == "batch":
        service.download_batch()
    else:
        raise ValueError(f"未知任务类型：{mode}")


def interactive(runtime: Any) -> None:
    db = runtime.db
    print(BANNER)
    print(f"当前下载线程数：{db.get_setting('thread_count')}　"
          f"保存目录：{db.get_setting('save_dir')}")
    print(f"本次运行日志：{runtime.log_path}")
    while True:
        print(MENU)
        choice = input("请输入序号选择类型：").strip()
        if choice == "1":
            run_mode(runtime, "home")
        elif choice == "2":
            run_mode(runtime, "like")
        elif choice == "3":
            run_mode(runtime, "collection")
        elif choice == "4":
            run_mode(runtime, "favorite")
        elif choice == "5":
            run_mode(runtime, "batch")
        elif choice == "6":
            settings_loop(db, runtime.service)
        elif choice == "7":
            print_settings(db)
        elif choice == "8":
            print_authors(db)
        elif choice == "0":
            print("再见")
            return
        else:
            print("输入错误，请重新输入！")


def install_signal_handler(token: Any, on_log: Any = None) -> None:
    """Ctrl+C 时先通知任务优雅停止，而不是硬杀进程。"""

    def handler(signum, frame):  # noqa: ANN001
        message = "收到停止信号，正在等待当前批次结束…（再按一次 Ctrl+C 强制退出）"
        print(f"\n{message}")
        if on_log:
            try:
                on_log(message, "warn")
            except Exception:  # noqa: BLE001
                pass
        token.cancel("用户中断")
        signal.signal(signal.SIGINT, signal.SIG_DFL)

    try:
        signal.signal(signal.SIGINT, handler)
    except ValueError:  # 非主线程
        pass


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)

    # 日志查看：不需要启动浏览器与数据库会话
    if args.mode == "logs":
        from tools.log_cli import main as log_main

        rest: List[str] = list(args.extra)
        if args.lines != 200:
            rest += ["--lines", str(args.lines)]
        return log_main(rest)

    if args.mode in ("show", "set", "authors"):
        db = ConfigDB(args.db) if args.db else None
        from core.storage import get_db

        db = db or get_db()
        db.init_schema()
        if args.mode == "authors":
            print_authors(db)
            return 0
        if args.mode == "show":
            print_settings(db)
            return 0
        if len(args.extra) < 2:
            print("用法：python app/main.py set <键> <值>")
            return 1
        try:
            apply_setting(db, args.extra[0], args.extra[1])
        except ValueError as exc:  # 例如日志级别写错
            print(f"✘ {exc}")
            return 1
        return 0

    url_text = resolve_url_arg(args)
    runtime = build_runtime(
        db_path=args.db,
        workers=args.threads,
        headless=args.headless or None,
        with_ui=True,
        run_name=args.mode or "menu",
    )
    install_signal_handler(runtime.token, runtime.context.log)
    try:
        if args.mode:
            run_mode(runtime, args.mode, url_text)
        else:
            interactive(runtime)
    except KeyboardInterrupt:
        print("\n已中断")
    except NoneDataError as exc:
        # 链接没识别出来属于用户输入问题，走普通日志（终端 + 文件），不写错误报告
        runtime.context.log(str(exc), "error")
        return 1
    except Exception as exc:  # noqa: BLE001
        context = {
            "任务类型": args.mode or "交互菜单",
            "输入链接": url_text or "-",
            "下载线程数": runtime.workers,
        }
        try:
            runtime.report_error(exc, **context)
        except Exception:  # noqa: BLE001
            pass
        log_dir = "video/Log"
        try:
            log_dir = runtime.db.get_setting("log_dir") or log_dir
        except Exception:  # noqa: BLE001
            pass
        path = write_error_log(exc, log_dir, context)
        print(f"程序出现错误：{exc}")
        print(f"本次运行日志：{runtime.log_path}")
        print(f"错误报告：{path}")
        return 1
    finally:
        runtime.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
