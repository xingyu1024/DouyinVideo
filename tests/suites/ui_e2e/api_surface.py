# -*- coding: utf-8 -*-
"""Electron 内核只读接口的端到端检查。"""

from __future__ import annotations

from tests.suites.ui_e2e.harness import Desktop
from tests.testkit import check, section, skip


def check_api_surface(desktop: Desktop) -> None:
    """这一节只调**只读**接口，不动用户的库与磁盘。"""
    section("【2】接口层（分页 / 筛选 / 链接识别）")

    status, authors = desktop.call("GET", "/api/authors?page=1&page_size=5")
    check("清单接口返回分页结构",
          status == 200 and {"rows", "total", "page", "pages", "page_size"} <= set(authors),
          str(authors)[:200])
    check("清单带上了筛选档位计数",
          isinstance(authors.get("counts"), dict) and "all" in authors.get("counts", {}),
          str(authors.get("counts"))[:120])
    check("分页大小被尊重",
          len(authors.get("rows", [])) <= 5, f'拿到 {len(authors.get("rows", []))} 行')

    # 页码越界要回落到最后一页，而不是返回空表 —— 用户删完最后一页的内容后
    # 界面还停在旧页码上，这是最容易出现的空白页
    status, overflow = desktop.call("GET", "/api/authors?page=9999&page_size=5")
    check("页码越界回落到最后一页",
          overflow.get("page") == overflow.get("pages"),
          f'page={overflow.get("page")} pages={overflow.get("pages")}')

    status, sorted_by = desktop.call("GET", "/api/authors?sort=nickname&page_size=3")
    check("排序档位被接受", sorted_by.get("sort") == "nickname", str(sorted_by.get("sort")))
    status, bogus = desktop.call("GET", "/api/authors?sort=;%20DROP%20TABLE%20author")
    check("非法排序值回落到默认（不拼进 SQL）",
          bogus.get("sort") == "default", str(bogus.get("sort")))

    status, failed = desktop.call("GET", "/api/authors?status=failed&page_size=50")
    rows = failed.get("rows", [])
    check("失败档位只返回启用且有 last_error 的行",
          all(row.get("last_error") and int(row.get("enabled", 1)) == 1 for row in rows),
          f"{len(rows)} 行")

    # 搜索：拿真实昵称反查，比只测"搜不到"有信息量（也顺带覆盖中文查询串的编码）
    sample = (authors.get("rows") or [None])[0]
    if sample and sample.get("nickname"):
        nickname = sample["nickname"]
        status, hit = desktop.call("GET", f"/api/authors?q={nickname}&page_size=50")
        rows = hit.get("rows", [])
        check("按昵称搜得到（中文查询串能正确解码）",
              status == 200 and hit.get("total", 0) >= 1
              and any(nickname in (row.get("nickname") or "") for row in rows),
              f"q={nickname} total={hit.get('total')}")

    status, searched = desktop.call("GET", "/api/authors?q=绝不可能存在的昵称zzz")
    check("搜索不到时返回空表而不是报错",
          status == 200 and searched.get("total") == 0, str(searched)[:160])

    # 链接识别：这是主页"粘贴即识别"的后端侧
    cases = [
        ("https://www.douyin.com/user/MS4wLjABAAAAabcdefghijklmn", "home"),
        ("https://www.douyin.com/video/7100550419247566111", "video"),
    ]
    for raw, expected in cases:
        status, resolved = desktop.call("POST", "/api/resolve", {"url": raw})
        check(f"/api/resolve 认出 {expected}",
              resolved.get("ok") is True and resolved.get("kind") == expected,
              str(resolved)[:200])

    status, mixed = desktop.call(
        "POST", "/api/resolve",
        {"url": "7.85 复制打开抖音，看看【某人的作品】 https://www.douyin.com/video/7100550419247566111 很有用"},
    )
    check("能从整段分享文案里抠出链接并识别",
          mixed.get("ok") is True and mixed.get("kind") == "video"
          and mixed.get("url", "").endswith("7100550419247566111"),
          str(mixed)[:200])

    status, empty = desktop.call("POST", "/api/resolve", {"url": "   "})
    check("空输入返回失败而不是抛异常",
          empty.get("ok") is False and bool(empty.get("error")), str(empty)[:160])

    status, alien = desktop.call("POST", "/api/resolve", {"url": "https://example.com/hello"})
    check("非抖音链接不会当成抖音链接",
          alien.get("ok") is False, str(alien)[:160])

    # 下载记录：总数 + 按任务过滤
    status, records = desktop.call("GET", "/api/records?limit=3")
    check("记录接口支持 limit",
          status == 200 and len(records.get("rows", [])) <= 3, str(records)[:160])

    status, runs = desktop.call("GET", "/api/runs?limit=5")
    run_rows = runs.get("rows", [])
    if run_rows:
        first = run_rows[-1]["id"]
        status, filtered = desktop.call("GET", f"/api/records?limit=100&run_id={first}")
        check("记录能按任务过滤（从任务历史跳明细）",
              all(row.get("task_run_id") == first for row in filtered.get("rows", [])),
              f"任务 #{first}，拿到 {len(filtered.get('rows', []))} 行")
    else:
        skip("按任务过滤的检查", "没有任务历史")
