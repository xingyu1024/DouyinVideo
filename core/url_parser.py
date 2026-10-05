# -*- coding: utf-8 -*-
r"""
抖音链接解析：从任意文本中提取网址并识别类型。

背景：用户直接粘贴的是抖音的分享文案，例如
    "长按复制此条消息，打开抖音搜索，查看TA的更多作品。 https://v.douyin.com/Arg0O9617Rg/"
旧代码用 re.findall(r"https?://[\S]+/[\S]*", text)，其中 \\S 会匹配中文，
链接后面没有空格时会把中文一起吞进 URL。这里改用 URL 合法字符集，
遇到中文或全角标点立即停止，并做尾部标点清理。

用法：
    from core.url_parser import parse_share_text
    links = parse_share_text("长按复制此条消息... https://v.douyin.com/Arg0O9617Rg/")
    links[0].url    # https://v.douyin.com/Arg0O9617Rg/
    links[0].kind   # LinkKind.SHORT
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse


class LinkKind(str, Enum):
    """链接类型。SHORT 需要跳转后才知道真实类型。"""

    SHORT = "short"            # v.douyin.com 短链
    HOME = "home"              # 用户主页作品
    LIKE = "like"              # 用户喜欢
    COLLECTION = "collection"  # 视频合集
    FAVORITE = "favorite"      # 自己的收藏
    VIDEO = "video"            # 单个作品
    UNKNOWN = "unknown"


KIND_LABEL = {
    LinkKind.SHORT: "短链（需跳转）",
    LinkKind.HOME: "主页作品",
    LinkKind.LIKE: "喜欢",
    LinkKind.COLLECTION: "合集",
    LinkKind.FAVORITE: "收藏",
    LinkKind.VIDEO: "单个作品",
    LinkKind.UNKNOWN: "未知类型",
}

# URL 合法字符集：不含中文与全角标点，因此天然不会吞掉后面的中文
_URL_BODY = r"A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%"

# ① 完整 scheme 形式
_SCHEME_RE = re.compile(rf"https?://[{_URL_BODY}]+")
# ② 无 scheme 的 douyin 域名（用户少复制了前缀的情况）
_BARE_RE = re.compile(rf"(?<![A-Za-z0-9.\-])(?:www\.)?(?:v\.)?douyin\.com/[{_URL_BODY}]*")
# ③ Markdown 链接 `[标题](https://...)`：先取出括号里的目标地址，再把整段
# Markdown 从普通链接正文里拿掉。否则 `]`、`(`、`)` 都在 URL 合法字符集里，
# 会把 `](https://...` 一起吞进去。
_MD_LINK_RE = re.compile(r"\[[^\]]*\]\((https?://[^)\s]+)\)", re.IGNORECASE)

# 尾部可能误吞的标点（只清尾部，且不影响以 / 结尾的短链）
_TAIL_PUNCT = ".,;:!?'\"、。，；：！？）)】]}"


def clean_url(url: str) -> str:
    """去掉尾部误吞的标点，并补全 scheme。"""
    url = (url or "").strip()
    while url and url[-1] in _TAIL_PUNCT:
        url = url[:-1]
    if url and not url.lower().startswith(("http://", "https://")):
        url = "https://" + url.lstrip("/")
    return url


def extract_urls(text: str, *, allow_bare_domain: bool = True) -> List[str]:
    """
    从任意文本中提取所有网址，按出现顺序去重返回。

    allow_bare_domain=True 时，也识别 "v.douyin.com/xxx" 这种没有 https:// 前缀的写法。

    三种形式（scheme / Markdown 目标 / 无 scheme 域名）各扫一遍，最后按命中位置
    排序再收尾 —— 早先是「先收全部 scheme、再收 Markdown、最后收裸域名」，
    混排时顺序会漂：`[甲](https://…/111) https://…/222` 会把后面的纯链接
    排到前面的 Markdown 链接之前，界面就认错了要下载的那条。
    """
    if not text:
        return []
    # Markdown 整段遮掉再找 scheme/bare，避免 `](https://…)` 被当成 URL 正文。
    # 遮罩用等长空格，索引与原文一致，位置才能跨三种形式一起排序。
    md_matches = list(_MD_LINK_RE.finditer(text))
    masked = _mask_spans(text, [m.span() for m in md_matches])

    hits: List[tuple] = []
    for match in _SCHEME_RE.finditer(masked):
        hits.append((match.start(), match.group(0)))
    for match in md_matches:
        hits.append((match.start(1), match.group(1)))
    if allow_bare_domain:
        # 去掉已被 scheme 形式覆盖的部分，避免重复
        stripped = _mask_spans(masked, [m.span() for m in _SCHEME_RE.finditer(masked)])
        for match in _BARE_RE.finditer(stripped):
            hits.append((match.start(), match.group(0)))

    hits.sort(key=lambda pair: pair[0])  # 稳定排序：同位置时保留原有先后
    result, seen = [], set()
    for _, raw in hits:
        url = clean_url(raw)
        if not url or url in seen:
            continue
        seen.add(url)
        result.append(url)
    return result


def _mask_spans(text: str, spans: List[tuple]) -> str:
    """把若干 (start, end) 区间替换成等长空格，其余字符原地不动。

    等长是为了让遮罩后的字符索引与原文一一对应 —— 三种形式的命中位置要能
    放在同一个坐标系里排序。
    """
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        for index in range(start, end):
            chars[index] = " "
    return "".join(chars)


def _query(url: str) -> dict:
    try:
        return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    except Exception:
        return {}


def classify_url(url: str) -> LinkKind:
    """判断链接类型。短链无法直接判断，返回 SHORT。"""
    if not url:
        return LinkKind.UNKNOWN
    try:
        p = urlparse(url if "://" in url else "https://" + url)
    except Exception:
        return LinkKind.UNKNOWN

    host = (p.hostname or "").lower()
    path = p.path or "/"

    if host.endswith("v.douyin.com"):
        return LinkKind.SHORT

    q = _query(url)
    tab = (q.get("showTab") or "").lower()

    # 老分享域 www.iesdouyin.com：短链展开后常常落在这里。
    # 实测（2026-09-24）主页短链 v.douyin.com/t3h15QUtauI/ 展开后是
    # https://www.iesdouyin.com/share/user/MS4wLjABAAAA... ，路径是 /share/user/
    # 而不是 /user/ —— 漏掉这条规则就判成 UNKNOWN，界面随即把主页当"单条作品"
    # 去下载，表现为"识别不出主页、下载解析失败"。
    if host.endswith("iesdouyin.com"):
        if path.startswith(("/share/user/", "/user/")):
            if tab == "like":
                return LinkKind.LIKE
            if "favorite" in tab:
                return LinkKind.FAVORITE
            return LinkKind.HOME
        if path.startswith(("/share/video/", "/share/slide/", "/share/note/")):
            return LinkKind.VIDEO
        if path.startswith(("/share/mix/", "/share/collection/")):
            return LinkKind.COLLECTION
        # 其余老分享路径里带 sec_uid 的一律当主页
        if q.get("sec_uid"):
            return LinkKind.HOME

    if path.startswith("/user/self"):
        # 自己的主页固定是「我的收藏」入口；「我的喜欢」由调用方显式传 like 模式，
        # 不靠这里判（早先写的是 `FAVORITE if "favorite" in tab else FAVORITE`，
        # 两个分支一样，等于没判）。
        return LinkKind.FAVORITE
    if path.startswith("/user/"):
        if tab == "like":
            return LinkKind.LIKE
        if "favorite" in tab:
            return LinkKind.FAVORITE
        return LinkKind.HOME
    if path.startswith("/collection/") or path.startswith("/mix/"):
        return LinkKind.COLLECTION
    if path.startswith("/video/") or path.startswith("/note/") or path.startswith("/slide/"):
        return LinkKind.VIDEO
    if host.endswith("douyin.com"):
        return LinkKind.UNKNOWN
    return LinkKind.UNKNOWN


def canonical_url(url: str) -> str:
    """把老分享域（www.iesdouyin.com）的链接换成 www.douyin.com 的标准写法。

    短链展开后常常落在这里：`/share/user/<sec_uid>`、`/share/video/<id>`。
    下游（采集、档案的 sec_uid 提取、清单入库）都是按 www.douyin.com 的写法
    处理的，这里统一换一次，省得每处各自兼容一套域名。

    认不出来就原样返回，不做猜测。
    """
    if not url:
        return url
    try:
        p = urlparse(url if "://" in url else "https://" + url)
    except Exception:
        return url
    host = (p.hostname or "").lower()
    if not host.endswith("iesdouyin.com"):
        return url

    seg = [s for s in (p.path or "/").split("/") if s]
    # /share/<类型>/<id>，也容忍少一层的情况（/<类型>/<id>）
    if len(seg) >= 2 and seg[0] == "share":
        kind, ident = seg[1], (seg[2] if len(seg) > 2 else "")
    elif len(seg) >= 2:
        kind, ident = seg[0], seg[1]
    else:
        return url
    if not ident:
        return url

    mapping = {
        "user": "user",
        "video": "video",
        "note": "note",
        "slide": "slide",
        "mix": "mix",
        "collection": "collection",
    }
    target = mapping.get(kind)
    if not target:
        return url
    return f"https://www.douyin.com/{target}/{ident}"


def extract_sec_uid(url: str) -> str:
    """从主页地址里抠出 sec_uid。

    这是主页档案的主键，页面 SSR 里不一定给（抖音改版后常见驼峰字段，
    老规则只认蛇形就取空了）。但地址栏里的 `/user/<sec_uid>` 永远带着它，
    所以拿不到页面字段时用它兜底 —— 比猜更可靠。

    不是主页地址就返回空串，交给调用方决定怎么办。
    """
    if not url:
        return ""
    text = canonical_url(url)
    try:
        p = urlparse(text if "://" in text else "https://" + text)
    except Exception:
        return ""
    seg = [s for s in (p.path or "/").split("/") if s]
    if len(seg) >= 2 and seg[0] == "user":
        return seg[1]
    # 少数分享链接把 sec_uid 放在查询串里
    q = parse_qs(p.query or "")
    for key in ("sec_uid", "secUid", "sec_user_id"):
        value = (q.get(key) or [""])[0]
        if value:
            return value
    return ""


@dataclass
class ParsedLink:
    raw: str
    url: str
    kind: LinkKind

    @property
    def label(self) -> str:
        return KIND_LABEL[self.kind]

    def __str__(self) -> str:
        return f"{self.url}（{self.label}）"


def parse_share_text(text: str) -> List[ParsedLink]:
    """解析一段分享文案，返回所有识别出的链接及其类型。"""
    return [ParsedLink(raw=u, url=u, kind=classify_url(u)) for u in extract_urls(text)]


def with_query_param(url: str, **params) -> str:
    """
    给 URL 追加查询参数，正确处理已有 ? 的情况。

    修复 Like 里 `ini.page.url + '?showTab=like'` 在 URL 已带参数时
    生成 `...?a=1?showTab=like` 的问题。
    """
    if not params:
        return url
    p = urlparse(url)
    merged = {**_query(url), **{k: str(v) for k, v in params.items()}}
    return urlunparse(p._replace(query=urlencode(merged)))


def resolve_short(url: str, headers: Optional[dict] = None, timeout: int = 10) -> str:
    """
    把 v.douyin.com 短链解析成最终 URL（需要联网）。

    失败时原样返回，调用方不应因解析失败而中断。
    """
    try:
        import requests

        # 带一个浏览器 UA：裸请求没有 UA 时抖音更容易不给 302（直接回中间页），
        # 拿不到最终 URL 就判不出主页还是作品。
        default_ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        resp = requests.get(
            url,
            headers=headers or {"User-Agent": default_ua},
            timeout=timeout,
            allow_redirects=True,
        )
        return resp.url or url
    except Exception:
        return url


def describe(text: str) -> str:
    """给一段文案生成人类可读的识别结果，便于日志与命令行输出。"""
    links = parse_share_text(text)
    if not links:
        return "未识别到链接"
    return "；".join(f"{i + 1}. {link}" for i, link in enumerate(links))


if __name__ == "__main__":
    samples = [
        "长按复制此条消息，打开抖音搜索，查看TA的更多作品。 https://v.douyin.com/Arg0O9617Rg/",
        "https://v.douyin.com/Arg0O9617Rg/长按复制此条消息",
        "https://www.douyin.com/user/MS4wLjABAAAA1234?showTab=like",
        "https://www.douyin.com/collection/7123456789",
        "https://www.douyin.com/user/self?showTab=favorite_collection",
        "https://www.douyin.com/video/7123456789",
        "v.douyin.com/Arg0O9617Rg/",
        "这里没有链接",
    ]
    for s in samples:
        print(f"输入：{s}")
        print(f"  → {describe(s)}")
