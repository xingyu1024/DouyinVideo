# -*- coding: utf-8 -*-
"""链接解析测试。用法：python tools/test_url_parser.py"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.url_parser import (  # noqa: E402
    LinkKind,
    canonical_url,
    classify_url,
    clean_url,
    describe,
    extract_urls,
    parse_share_text,
    with_query_param,
)

from tools.testkit import check, finish, section  # noqa: E402


def test_share_text():
    section("[1] 抖音分享文案全文（用户实际场景）")
    text = "长按复制此条消息，打开抖音搜索，查看TA的更多作品。 https://v.douyin.com/Arg0O9617Rg/"
    links = parse_share_text(text)
    check("识别出 1 个链接", len(links) == 1, links)
    check("URL 正确", links[0].url == "https://v.douyin.com/Arg0O9617Rg/", links[0].url)
    check("类型为短链", links[0].kind == LinkKind.SHORT, links[0].kind)

    section("[2] 链接后紧跟中文（旧正则会吞掉中文，此处必须干净）")
    links = parse_share_text("https://v.douyin.com/Arg0O9617Rg/长按复制此条消息")
    check("不含中文", "长按" not in links[0].url, links[0].url)
    check("URL 正确", links[0].url == "https://v.douyin.com/Arg0O9617Rg/", links[0].url)

    section("[3] 链接在文案中间 + 中文句号结尾")
    links = parse_share_text("打开抖音 https://v.douyin.com/AbCdEf/。 查看更多")
    check("去掉中文句号", links[0].url == "https://v.douyin.com/AbCdEf/", links[0].url)

    section("[4] Markdown 链接不能被当成 URL 正文")
    text = ("分享 [https://v.douyin.com/DjIdgmhyQDM/]"
            "(https://v.douyin.com/DjIdgmhyQDM/) 复制此链接")
    links = parse_share_text(text)
    check("Markdown 链接只识别一次", len(links) == 1, links)
    check("Markdown 目标地址不带尾部括号",
          links[0].url == "https://v.douyin.com/DjIdgmhyQDM/", links[0].url)

    section("[4b] 混排时按出现顺序返回（Markdown 与纯 URL 各自排位）")
    md_first = ("[作品甲](https://www.douyin.com/video/111) "
                "https://www.douyin.com/video/222")
    check("Markdown 在前，纯 URL 在后",
          extract_urls(md_first)
          == ["https://www.douyin.com/video/111", "https://www.douyin.com/video/222"],
          extract_urls(md_first))
    plain_first = ("https://www.douyin.com/video/222 "
                   "[作品甲](https://www.douyin.com/video/111)")
    check("纯 URL 在前，Markdown 在后",
          extract_urls(plain_first)
          == ["https://www.douyin.com/video/222", "https://www.douyin.com/video/111"],
          extract_urls(plain_first))

    section("[4c] 混排里三种形式一起按位置排序")
    mixed = ("[甲](https://www.douyin.com/video/111) "
             "v.douyin.com/BBB/ "
             "https://www.douyin.com/video/222")
    check("Markdown / 裸域名 / scheme 保持正文顺序",
          extract_urls(mixed) == ["https://www.douyin.com/video/111",
                                  "https://v.douyin.com/BBB/",
                                  "https://www.douyin.com/video/222"],
          extract_urls(mixed))


def test_kinds():
    section("[5] 各类型识别")
    cases = [
        ("https://www.douyin.com/user/MS4wLjABAAAA1234", LinkKind.HOME),
        ("https://www.douyin.com/user/MS4wLjABAAAA1234?showTab=like", LinkKind.LIKE),
        ("https://www.douyin.com/collection/7123456789", LinkKind.COLLECTION),
        ("https://www.douyin.com/user/self?showTab=favorite_collection", LinkKind.FAVORITE),
        ("https://www.douyin.com/video/7123456789", LinkKind.VIDEO),
        ("https://v.douyin.com/Arg0O9617Rg/", LinkKind.SHORT),
    ]
    for url, expect in cases:
        got = classify_url(url)
        check(f"{url[:52]} → {expect.value}", got == expect, got.value)


def test_edge():
    section("[6] 边界情况")
    check("空串", extract_urls("") == [])
    check("无链接文本", extract_urls("这里没有链接") == [])
    check("多个链接去重", len(extract_urls("https://v.douyin.com/A/ https://v.douyin.com/A/")) == 1)
    check("多链接全部提取", len(extract_urls("https://v.douyin.com/A/ 和 https://v.douyin.com/B/")) == 2)
    check("缺 scheme 可识别",
          extract_urls("v.douyin.com/Arg0O9617Rg/") == ["https://v.douyin.com/Arg0O9617Rg/"],
          extract_urls("v.douyin.com/Arg0O9617Rg/"))
    check("尾部英文句号被清理",
          clean_url("https://v.douyin.com/A/.", ) == "https://v.douyin.com/A/",
          clean_url("https://v.douyin.com/A/."))
    check("结尾斜杠保留", clean_url("https://v.douyin.com/A/") == "https://v.douyin.com/A/")
    check("describe 无链接", describe("无") == "未识别到链接")


def test_query_param():
    section("[7] 查询参数拼接（修复 Like 的双 ? 问题）")
    check("无参数时加 ?",
          with_query_param("https://www.douyin.com/user/X", showTab="like")
          == "https://www.douyin.com/user/X?showTab=like")
    check("已有参数时用 &",
          with_query_param("https://www.douyin.com/user/X?a=1", showTab="like")
          == "https://www.douyin.com/user/X?a=1&showTab=like")
    check("同名参数覆盖",
          with_query_param("https://www.douyin.com/user/X?showTab=home", showTab="like")
          == "https://www.douyin.com/user/X?showTab=like")


def test_iesdouyin():
    """老分享域 www.iesdouyin.com。

    主页短链展开后就落在这里（2026-09-24 真机：v.douyin.com/t3h15QUtauI/ →
    https://www.iesdouyin.com/share/user/MS4wLjABAAAA...）。当初 classify_url
    只认 /user/ 开头，/share/user/ 判成 UNKNOWN，界面随即把主页当"单条作品"
    去下载并解析失败 —— 用户看到的现象是"主页链接识别不出来"。
    """
    section("[8] 老分享域 iesdouyin.com（短链展开后的实际形态）")

    SEC = "MS4wLjABAAAA4tkXh3WTtgEwSB9WEdGQndFL0nvF"
    cases = [
        (f"https://www.iesdouyin.com/share/user/{SEC}", LinkKind.HOME),
        (f"https://www.iesdouyin.com/share/user/{SEC}?u_code=abc", LinkKind.HOME),
        (f"https://www.iesdouyin.com/share/user/{SEC}?showTab=like", LinkKind.LIKE),
        ("https://www.iesdouyin.com/share/video/7688662851338952827", LinkKind.VIDEO),
        ("https://www.iesdouyin.com/share/slide/7688662851338952827", LinkKind.VIDEO),
        ("https://www.iesdouyin.com/share/mix/7123456789", LinkKind.COLLECTION),
    ]
    for url, expect in cases:
        got = classify_url(url)
        check(f"认出 {url.split('?')[0][-34:]}", got == expect, f"{got} != {expect}")

    # 带 sec_uid 的非标准路径也当主页，好过判成 unknown
    check("只有 sec_uid 参数时也认作主页",
          classify_url(f"https://www.iesdouyin.com/web/im?sec_uid={SEC}") == LinkKind.HOME,
          classify_url(f"https://www.iesdouyin.com/web/im?sec_uid={SEC}"))
    check("认不出的老分享域仍是 unknown",
          classify_url("https://www.iesdouyin.com/share/whatever/123") == LinkKind.UNKNOWN,
          classify_url("https://www.iesdouyin.com/share/whatever/123"))

    section("[9] 规范化：老分享域 → www.douyin.com 标准形式")
    check("share/user 换成 /user/",
          canonical_url(f"https://www.iesdouyin.com/share/user/{SEC}?u_code=abc")
          == f"https://www.douyin.com/user/{SEC}",
          canonical_url(f"https://www.iesdouyin.com/share/user/{SEC}?u_code=abc"))
    check("share/video 换成 /video/",
          canonical_url("https://www.iesdouyin.com/share/video/7688662851338952827")
          == "https://www.douyin.com/video/7688662851338952827")
    check("已经是标准域名的不动",
          canonical_url(f"https://www.douyin.com/user/{SEC}")
          == f"https://www.douyin.com/user/{SEC}")
    check("认不出的原样返回", canonical_url("https://example.com/a/b") == "https://example.com/a/b")


if __name__ == "__main__":
    print("=" * 60)
    print("链接解析测试")
    print("=" * 60)
    test_share_text()
    test_kinds()
    test_edge()
    test_query_param()
    test_iesdouyin()
    finish()
