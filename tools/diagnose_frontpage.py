# -*- coding: utf-8 -*-
"""主页建档诊断：把「粘贴主页链接 → 主页清单里应该多一行」这条链路单独跑一遍。

背景：真机上曾出现「跑完主页任务，主页清单还是空的」，日志只有一句
「作者信息不完整，未建档」，看不出到底缺什么。根因是抖音 SSR 给的是驼峰字段
（`secUid`）而代码只认蛇形（`sec_uid`），昵称取到了、主键取空了。

这个脚本按**和任务完全相同的顺序**走一遍：
    真实浏览器取 SSR → AuthorInfo.from_front_page → AuthorRegistry.sync

但**不碰真实库**：先把 config.db 备份成临时副本，在副本上建档，
跑完删掉。所以可以随便跑，不会往主页清单里塞测试数据。

用法：
    .venv/Scripts/python.exe tools/diagnose_frontpage.py https://v.douyin.com/xxx/
    .venv/Scripts/python.exe tools/diagnose_frontpage.py <链接> --show-raw
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters.browser import PlaywrightBrowser  # noqa: E402
from core.domain import AuthorInfo  # noqa: E402
from core.env import clear_proxy_env  # noqa: E402
from core.services.author_service import AuthorRegistry, records_as_rows  # noqa: E402
from core.storage import ConfigDB  # noqa: E402
from core.url_parser import classify_url, extract_sec_uid  # noqa: E402


def _dump_raw_keys(data: dict, limit: int = 3) -> None:
    """把 SSR 里所有可能装着作者信息的节点打出来，便于对照驼峰/蛇形。"""
    print("\n[原始数据] 疑似作者节点（按是否带主键排序）：")

    def walk(node, path="", depth=0, hits=None):
        if hits is None:
            hits = []
        if depth > 6 or len(hits) >= limit:
            return hits
        if isinstance(node, dict):
            keys = set(node)
            if keys & {"secUid", "sec_uid", "awemeCount", "aweme_count", "nickname"}:
                hits.append((path or "$", node))
                if len(hits) >= limit:
                    return hits
            for key, value in node.items():
                walk(value, f"{path}.{key}", depth + 1, hits)
        elif isinstance(node, list):
            for index, value in enumerate(node[:2]):
                walk(value, f"{path}[{index}]", depth + 1, hits)
        return hits

    for path, node in walk(data):
        keys = [k for k in node if k in (
            "secUid", "sec_uid", "nickname", "uid", "shortId", "short_id",
            "awemeCount", "aweme_count", "uniqueId", "unique_id",
        )]
        print(f"  {path}")
        for key in keys:
            print(f"      {key} = {node[key]!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description="主页建档诊断（只读真实库，不写）")
    parser.add_argument("url", help="主页链接，短链/整段分享文案都行")
    parser.add_argument("--show-raw", action="store_true", help="打印 SSR 里的原始字段")
    parser.add_argument("--db", default=str(ROOT / "config" / "config.db"),
                        help="配置库路径（默认 config/config.db）")
    args = parser.parse_args()

    removed = clear_proxy_env()
    if removed:
        print(f"已清理代理变量：{', '.join(removed)}（本机代理会让 Playwright 连不上浏览器）")

    if not Path(args.db).exists():
        print(f"配置库不存在：{args.db}")
        return 1

    # 只读地取出设置与 cookie；真实库全程不加写锁、不改内容
    source = ConfigDB(args.db)
    settings = source.get_download_settings()
    cookies = source.get_cookies()
    print(f"配置库：{args.db}")
    print(f"cookie：{len(cookies)} 条    保存目录：{settings.get('save_dir')}")

    temp_dir = tempfile.mkdtemp(prefix="dy_frontpage_")
    temp_db_path = os.path.join(temp_dir, "probe.db")
    source.backup_to(temp_db_path)
    source.close()

    browser = PlaywrightBrowser(
        settings={**settings, "init_url": "", "headless": 1},
        cookie_store=source,
        headless=True,
    )
    browser.store = source  # close 后 store 仍可读（get_cookies 只查库）

    try:
        print("\n启动浏览器（headless）…")
        browser.ensure_ready()
        print(f"打开：{args.url}")
        browser.goto(args.url, timeout=45)
        time.sleep(3)
        page_url = browser.current_url() or ""

        data = browser.front_page_data()
        if not data:
            print("\n结果：拿不到 SSR 数据 —— 页面上没有可解析的 script，任务也会在这里失败")
            return 2
        if data.get("_error"):
            print(f"\n结果：页面报错 —— {data['_error']}")
            return 2

        if args.show_raw:
            _dump_raw_keys(data)

        fallback = extract_sec_uid(page_url or args.url)
        author = AuthorInfo.from_front_page(data, fallback_sec_uid=fallback)

        print("\n" + "=" * 62)
        print("解析结果")
        print("=" * 62)
        print(f"  输入地址：{args.url}")
        print(f"  落地页面：{page_url}")
        print(f"  地址兜底 sec_uid：{fallback or '（取不到）'}")
        if author is None:
            print("  AuthorInfo：解析失败（返回 None），任务会记「首页数据解析失败」")
            return 2
        print(f"  sec_uid ：{author.sec_uid or '（空 —— 会导致不建档！）'}")
        print(f"  昵称    ：{author.nickname or '（空 —— 会导致不建档！）'}")
        print(f"  抖音号  ：{author.short_id or '—'}")
        print(f"  作品数  ：{author.aweme_count}")
        print(f"  目录名  ：{author.safe_name}")
        print(f"  链接类型：{classify_url(args.url).value}")

        # 在临时副本上真跑一次建档，证明「主页清单里会多一行」
        probe = ConfigDB(temp_db_path)
        registry = AuthorRegistry(
            probe, save_dir=str(settings.get("save_dir") or "video"),
            log=lambda message, level="info": print(f"  [registry/{level}] {message}"),
        )
        before = len(probe.get_authors(only_enabled=False))
        print(f"\n临时副本上的建档试跑（原档案 {before} 条）：")
        registry.sync(author, homepage_url=args.url, referer_page=page_url)
        after = probe.get_authors(only_enabled=False)
        probe.close()

        print("\n" + "=" * 62)
        if len(after) > before:
            row = records_as_rows(after)[0]
            print("结论：**会建档**。真机上重跑一次这个主页，主页清单就会多一行：")
            print(f"  昵称={row['nickname']}  作品数={row['total_works']}  "
                  f"已下载数={row['downloaded_count']}")
        else:
            print("结论：**不会新建档案**（作者信息不完整，或副本里已存在同一 sec_uid）")
        print("=" * 62)
        return 0
    finally:
        try:
            browser.close()
        except Exception:  # noqa: BLE001
            pass
        source.close()
        try:
            os.remove(temp_db_path)
            os.rmdir(temp_dir)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
