# -*- coding: utf-8 -*-
"""
下载 403 诊断工具。

用途：抖音 CDN 对请求头敏感，一旦被拒就是 HTTP 403（返回 text/html）。
本工具用真实的浏览器会话抓到一个视频直链，然后用多组候选请求头各试一次，
直接打印哪一组能通过——不用反复跑完整下载去猜。

用法：
    python tools/diagnose_download.py
    python tools/diagnose_download.py --url "https://v.douyin.com/xxxxx/"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from adapters.browser import PlaywrightBrowser  # noqa: E402
from app.container import build_runtime  # noqa: E402
from core.domain import MediaItem  # noqa: E402
from core.url_parser import parse_share_text  # noqa: E402

# 浏览器真实 UA（chromium-1200 ≈ Chrome 120）
UA_CHROME120 = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
UA_CHROME108 = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/108.0.0.0 Safari/537.36"
)


def candidate_header_sets(cookie: str, referer: str) -> List[Tuple[str, Dict[str, str]]]:
    """待测试的候选请求头组合，按「最可能成功」排序。"""
    return [
        ("A. 仅 UA + Referer（最干净）", {
            "user-agent": UA_CHROME120,
            "referer": referer,
            "accept": "*/*",
        }),
        ("B. 当前实现（有 authority，无 Referer）", {
            "authority": "www.douyin.com",
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,"
                      "image/avif,image/webp,image/apng,*/*;q=0.8",
            "accept-language": "zh-CN,zh;q=0.9",
            "cache-control": "max-age=0",
            "sec-fetch-dest": "document",
            "sec-fetch-mode": "navigate",
            "sec-fetch-site": "same-origin",
            "upgrade-insecure-requests": "1",
            "user-agent": UA_CHROME108,
        }),
        ("C. Chrome108 + Referer", {
            "user-agent": UA_CHROME108,
            "referer": referer,
            "accept": "*/*",
        }),
        ("D. UA + Referer + Cookie", {
            "user-agent": UA_CHROME120,
            "referer": referer,
            "accept": "*/*",
            "cookie": cookie,
        }),
        ("E. 完整浏览器头（含 sec-ch-ua）", {
            "user-agent": UA_CHROME120,
            "referer": referer,
            "accept": "video/webm,video/ogg,video/*;q=0.9,*/*;q=0.5",
            "accept-language": "zh-CN,zh;q=0.9",
            "range": "bytes=0-1023",
            "sec-ch-ua": '"Chromium";v="120", "Not(A:Brand";v="24", "Google Chrome";v="120"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-fetch-dest": "video",
            "sec-fetch-mode": "no-cors",
            "sec-fetch-site": "cross-site",
        }),
        ("F. 无任何自定义头（裸请求）", {}),
    ]


def probe(url: str, headers: Dict[str, str], timeout: int = 20) -> str:
    """发起一次只取前 1KB 的请求，返回人类可读的结果。"""
    try:
        with requests.get(url, headers=headers, stream=True, timeout=timeout) as resp:
            ctype = (resp.headers.get("content-type") or "?").split(";")[0]
            length = resp.headers.get("content-length") or "?"
            chunk = next(resp.iter_content(1024), b"") if resp.status_code < 400 else b""
            return (f"HTTP {resp.status_code}  type={ctype}  len={length}  "
                    f"首字节={len(chunk)}B")
    except Exception as exc:  # noqa: BLE001
        return f"请求异常：{type(exc).__name__}: {exc}"


def collect_one_video(runtime: Any, url: str) -> Tuple[Optional[str], str]:
    """走真实的 download_home 流程采集，但把「下载」换成只记录任务。

    这样拿到的直链与线上完全一致（同样的页面、同样的解析、同样的画质选择），
    而不是另写一套采集逻辑——避免诊断结论和实际情况对不上。
    """
    service = runtime.service
    captured: List[Any] = []

    # 拦截下载池：只记任务，不真正发起请求
    if service.pool is not None:
        service.pool.run = lambda jobs, message="": captured.extend(jobs) or []

    # 只采一批就停，别把整个主页滚完
    service.settings["frontpage_only"] = 1

    try:
        service.download_home(url=url, summarize=False)
    except Exception as exc:  # noqa: BLE001
        print(f"（采集已中断：{type(exc).__name__}: {exc}）")

    page_url = "https://www.douyin.com/"
    try:
        page_url = service.browser.current_url() or page_url
    except Exception:  # noqa: BLE001
        pass

    for job in captured:
        if job.url:
            return job.url, page_url
    return None, page_url


def collect_videos(runtime: Any, url: str) -> List[str]:
    """走真实采集路径拿到全部直链（不下载）。"""
    service = runtime.service
    captured: List[Any] = []

    if service.pool is not None:
        service.pool.run = lambda jobs, message="": captured.extend(jobs) or []

    try:
        service.download_home(url=url, summarize=False)
    except Exception as exc:  # noqa: BLE001
        print(f"（采集已中断：{type(exc).__name__}: {exc}）")

    return [j.url for j in captured if j.url]


def run_header_test(urls: List[str], cookie: str) -> None:
    """第一组实验：同一条直链，试不同请求头。"""
    target = urls[0]
    print()
    print(f"视频直链  ：{target[:100]}")
    print(f"Cookie 长度：{len(cookie)}")
    print()
    print("=" * 78)
    print("【实验一】同一条直链 · 不同请求头")
    print("=" * 78)
    for name, headers in candidate_header_sets(cookie, "https://www.douyin.com/"):
        print(f"  {name}")
        print(f"      → {probe(target, headers)}")


def run_concurrency_test(urls: List[str]) -> None:
    """第二组实验：串行 vs 并发，验证是否并发触发风控。"""
    from concurrent.futures import ThreadPoolExecutor

    headers = {"user-agent": UA_CHROME120, "referer": "https://www.douyin.com/",
               "accept": "*/*"}
    pool = urls[:12]
    if len(pool) < 4:
        print("\n样本不足，跳过并发实验")
        return

    print()
    print("=" * 78)
    print(f"【实验二】串行 vs 并发（样本 {len(pool)} 条，无 cookie）")
    print("=" * 78)

    print("\n  · 串行：")
    ok = 0
    for i, u in enumerate(pool):
        r = probe(u, headers)
        if "200" in r or "206" in r:
            ok += 1
        print(f"      [{i + 1:>2}] {r}")
    print(f"      → 串行成功 {ok}/{len(pool)}")

    print("\n  · 4 线程并发：")
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(lambda u: probe(u, headers), pool))
    ok = 0
    for i, r in enumerate(results):
        if "200" in r or "206" in r:
            ok += 1
        print(f"      [{i + 1:>2}] {r}")
    print(f"      → 并发成功 {ok}/{len(pool)}")

    print("\n  · 同一条直链重复 4 次并发（测单 URL 限流）：")
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(lambda _: probe(pool[0], headers), range(4)))
    for i, r in enumerate(results):
        print(f"      [{i + 1:>2}] {r}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="诊断抖音 CDN 下载 403")
    parser.add_argument("--url", help="作者主页链接或分享文案")
    parser.add_argument("--db", help="指定配置库")
    parser.add_argument("--no-concurrency", action="store_true", help="跳过并发实验")
    args = parser.parse_args(argv)

    url = args.url
    if not url:
        url = input("请输入作者主页链接（可粘贴整段分享文案）：").strip()
    links = parse_share_text(url)
    if not links:
        print("未识别到链接")
        return 1

    runtime = build_runtime(db_path=args.db, with_ui=False, run_name="diagnose")
    try:
        urls = collect_videos(runtime, links[0].url)
        if not urls:
            print("未抓到任何作品直链（可能页面解析失败或需要登录）")
            return 1

        print(f"\n共抓到 {len(urls)} 条直链")
        run_header_test(urls, runtime.db.get_cookie_header())
        if not args.no_concurrency:
            run_concurrency_test(urls)

        print()
        print("=" * 78)
        print("判读：200/206 且 type=video/mp4 即可用；403 + text/html 为风控拒绝。")
        return 0
    finally:
        runtime.close()


if __name__ == "__main__":
    raise SystemExit(main())
