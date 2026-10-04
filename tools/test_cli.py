# -*- coding: utf-8 -*-
"""
命令行参数测试：验证链接输入在「加引号 / 不加引号」两种情况下都能被正确组装。

背景：用户在 cmd 里直接粘贴分享文案且不加引号时，shell 按空格拆分参数，
--url 只会拿到第一段中文，网址落进位置参数 extra。这里统一拼回一整段。

运行：.venv/Scripts/python.exe tools/test_cli.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.main import parse_args, resolve_url_arg  # noqa: E402

from tools.testkit import check, section, summary  # noqa: E402

SHARE = "长按复制此条消息，打开抖音搜索，查看TA的更多作品。 https://v.douyin.com/Arg0O9617Rg/"
SHORT = "https://v.douyin.com/Arg0O9617Rg/"


def main() -> int:
    section("[1] 加了引号：--url 拿到整段")
    args = parse_args(["home", "--url", SHARE])
    check("mode 正确", args.mode == "home", str(args.mode))
    check("整段文案取回", resolve_url_arg(args) == SHARE, repr(resolve_url_arg(args)))

    section("[2] 没加引号：shell 把文案拆成两个参数")
    args = parse_args(["home", "--url", "长按复制此条消息，打开抖音搜索，查看TA的更多作品。",
                       SHORT])
    check("mode 仍是 home", args.mode == "home", str(args.mode))
    joined = resolve_url_arg(args)
    check("网址落进了 extra", SHORT in (args.extra or []), str(args.extra))
    check("拼回完整文案", joined == SHARE, repr(joined))

    section("[3] 完全不用 --url，直接跟在模式后面")
    args = parse_args(["home", "长按复制此条消息，打开抖音搜索，查看TA的更多作品。", SHORT])
    check("拼回完整文案", resolve_url_arg(args) == SHARE, repr(resolve_url_arg(args)))

    section("[4] 只有网址")
    args = parse_args(["home", "--url", SHORT])
    check("返回原网址", resolve_url_arg(args) == SHORT, repr(resolve_url_arg(args)))

    section("[5] 不带链接的模式")
    args = parse_args(["batch", "--threads", "8"])
    check("batch 无 url", resolve_url_arg(args) is None, repr(resolve_url_arg(args)))
    args = parse_args(["favorite"])
    check("favorite 无 url", resolve_url_arg(args) is None, repr(resolve_url_arg(args)))

    section("[6] 端到端：拼出来的文案能被服务层提取")
    from core.url_parser import parse_share_text

    args = parse_args(["home", "--url", "长按复制此条消息，打开抖音搜索，查看TA的更多作品。",
                       SHORT])
    links = parse_share_text(resolve_url_arg(args) or "")
    check("提取到 1 个链接", len(links) == 1, str(links))
    check("提取结果是短链", links and links[0].url == SHORT, str(links[0] if links else None))

    return summary()


if __name__ == "__main__":
    sys.exit(main())
