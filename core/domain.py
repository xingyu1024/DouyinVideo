# -*- coding: utf-8 -*-
"""
领域实体：与具体技术无关的数据结构。

服务层在这里组装「要下载什么」，适配器负责「怎么下载」。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .naming import sanitize


@dataclass
class AuthorInfo:
    """作者信息。

    sec_uid 是建档主键：抖音昵称可以随便改，sec_uid 不会变。
    aweme_count 取自主页 SSR，可能拿不到（0 表示未知）。
    """

    sec_uid: str = ""
    user_id: str = ""
    short_id: str = ""
    nickname: str = "Unknown"
    avatar_url: str = ""
    homepage_url: str = ""
    aweme_count: int = 0

    @property
    def safe_name(self) -> str:
        """可用于文件夹名的昵称。"""
        return sanitize(self.nickname) or "Unknown"

    @property
    def canonical_url(self) -> str:
        """规范化主页地址：https://www.douyin.com/user/{sec_uid}。"""
        return f"https://www.douyin.com/user/{self.sec_uid}" if self.sec_uid else ""

    @classmethod
    def from_aweme(cls, aweme: Dict[str, Any]) -> "AuthorInfo":
        author = (aweme or {}).get("author", {}) or {}
        return cls(
            sec_uid=author.get("sec_uid", "") or author.get("uid", "") or "",
            user_id=str(author.get("uid", "") or ""),
            short_id=str(author.get("short_id", "") or author.get("unique_id", "") or ""),
            nickname=author.get("nickname", "") or "Unknown",
            avatar_url=_first_url(author.get("avatar_thumb", {})),
        )

    @classmethod
    def from_front_page(cls, data: Dict[str, Any], fallback_sec_uid: str = "",
                        expected_sec_uid: str = "") -> Optional["AuthorInfo"]:
        """从首页 SSR 数据里提取作者（结构随抖音改版变化，这里做了几层兜底）。

        `fallback_sec_uid` 是页面字段全落空时的最后退路：主页地址 `/user/<sec_uid>`
        里的那一段永远带着主键，比页面结构可靠。

        曾经只认蛇形 `sec_uid`，而命中的节点是驼峰（`secUid`），结果昵称取到了、
        主键丢了 —— `AuthorRegistry.sync` 因为缺 sec_uid 拒绝建档，主页清单一直是空的。
        所以字段一律按「蛇形 + 驼峰」两套名字取。

        `expected_sec_uid` 是**地址栏里那一位**（由调用方从跳转后的长链取）。给了它
        就变成一道身份闸：候选里只留主键和它一致的节点；如果页面给的节点全都带着
        别人的主键，直接返回 None —— 宁可判「解析失败」，也不拿错节点的昵称去建档。

        真机踩过（2026-11-13，档案 217/228）：SSR 主解析失败后走 RENDER_DATA 兜底，
        那份数据里有多个用户节点，`scored()` 挑了另一个用户（🍁），而
        `sec_uid = 页面字段 or fallback` 让页面字段赢过了地址 —— 于是「煜煜丝贝的
        主页」建出了一份叫 🍁 的档案，82 条作品挂到了错的主键上。
        地址里的那一段才是这一趟**确定要开谁**的答案，页面只是它的描述。

        注意：`/user/self` 这类占位不是真主键，调用方必须先把它换成空串再传进来
        （见 `download_service/authors.py::_page_sec_uid`），否则本人页会被误判。
        """
        if not isinstance(data, dict):
            return None

        candidates: List[Dict[str, Any]] = []
        for path in (("user", "user"), ("user",), ("userInfo", "user"), ("userInfo",),
                     # 本人页（/user/self）的 SSR 根是 `{app: {user: {info, isLogin, ...}}}`，
                     # 别人的主页没有这一层。2026-10-07 拿真页面量出来的：整页 82 万字符、
                     # RENDER_DATA 顶层只有 `app` 一个键，此前这些路径一条都不命中，
                     # 于是"读得到页面、读不出人"——头像一直是空的。
                     ("app", "user", "info"), ("app", "user", "user"),
                     ("aweme", "detail", "authorInfo"), ("aweme", "detail", "author")):
            node: Any = data
            for key in path:
                if isinstance(node, dict):
                    node = node.get(key)
                else:
                    node = None
                    break
            if isinstance(node, dict) and node:
                candidates.append(node)
        if not candidates:
            return None

        expected = (expected_sec_uid or "").strip()
        if expected:
            # 主键对得上的节点才可能是"这一趟要开的人"。过滤后一个都不剩时要分清两种
            # 情况：页面里全是别人的主键（身份冲突 → 失败），还是页面压根没给主键
            # （只是结构不认识 → 照旧用地址兜底，别把正常的降级也打死）。
            matched = [c for c in candidates
                       if _first_str(c, "sec_uid", "secUid") == expected]
            if matched:
                candidates = matched
            elif any(_first_str(c, "sec_uid", "secUid") for c in candidates):
                return None

        # 优先挑带身份字段的那个节点：命中了不该命中的层会丢 sec_uid
        def scored(candidate: Dict[str, Any]) -> int:
            score = 0
            if _first_str(candidate, "sec_uid", "secUid"):
                score += 2
            if _first_str(candidate, "nickname"):
                score += 1
            return score

        user = max(candidates, key=scored)

        sec_uid = _first_str(user, "sec_uid", "secUid") or (fallback_sec_uid or "")
        if expected and sec_uid != expected:
            # 兜底也圆不回来（调用方没给 fallback、或给了别的）：宁可失败。
            return None
        # 头像在本人页给的是两个**字符串**直链（avatar300Url / avatarUrl，都是带
        # x-expires 的签名地址），在作品接口里则是 {url_list:[...]} 那种对象，
        # 所以两套名字都要试，且先取大图（300 优先，界面上只有 28px 也够用不糊）。
        avatar = _first_str(user, "avatar300Url", "avatarLarger", "avatarThumb",
                            "avatarUrl", "avatar_url", "avatar_thumb")
        if isinstance(avatar, str) and avatar.startswith("//"):
            avatar = "https:" + avatar
        # 页面在没有短号时给的是字符串 "0"，当真值存进去会在界面上显示 "0"
        short_id = _first_str(user, "short_id", "shortId", "unique_id", "uniqueId")
        if short_id == "0":
            short_id = ""
        return cls(
            sec_uid=sec_uid,
            user_id=_first_str(user, "uid", "userId", "author_id"),
            short_id=short_id,
            nickname=_first_str(user, "nickname") or "Unknown",
            avatar_url=_first_url(avatar) if isinstance(avatar, str) else "",
            aweme_count=_to_count(user, "aweme_count", "awemeCount"),
        )


def _first_str(node: Dict[str, Any], *keys: str) -> str:
    """按「蛇形 + 驼峰」两套名字取第一个非空字符串。

    抖音的 SSR 与 aweme 接口字段命名不统一：同一个值有时 `sec_uid` 有时 `secUid`。
    只认一套就会静默取空 —— 这正是主页档案建不起来（缺 sec_uid）的原因。

    非字符串的值（0、None、dict）一律跳过，避免把嵌套对象当标量返回。
    """
    if not isinstance(node, dict):
        return ""
    for key in keys:
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
    return ""


def _to_count(node: Dict[str, Any], *keys: str) -> int:
    """从不同层级取作品总数：平铺字段、stats 子对象都兼容。"""
    for key in keys:
        value = node.get(key)
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
    stats = node.get("stats") or node.get("status")
    if isinstance(stats, dict):
        for key in keys:
            value = stats.get(key)
            if isinstance(value, (int, float)):
                return int(value)
            if isinstance(value, str) and value.strip().isdigit():
                return int(value.strip())
    return 0


# 抖音 CDN 靠 Referer 防盗链，缺省值在拿不到页面地址时使用。
# 定义在领域层：核心不应依赖 adapters，适配器反而从这里取值。
DEFAULT_REFERER = "https://www.douyin.com/"


def _to_int(value: Any, default: int = 0) -> int:
    """把接口里可能为 None/字符串/浮点的数值安全转成 int。"""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError:
            try:
                return int(float(text))
            except ValueError:
                return default
    return default


def _all_urls(node: Any) -> List[str]:
    """从 {'url_list': [...]} 结构或字符串里取出全部候选地址。

    抖音每个作品会给多个 CDN 节点（v11-weba / v26-web ...），首个节点偶发 403 时
    换下一个往往就成功，所以整条列表都要保留。
    """
    if isinstance(node, str):
        return [node] if node else []
    if isinstance(node, dict):
        for key in ("url_list", "urlList", "download_url_list"):
            urls = node.get(key)
            if isinstance(urls, list) and urls:
                return [u for u in urls if isinstance(u, str) and u]
        for key in ("url", "uri"):
            if node.get(key):
                return [str(node[key])]
    return []


def _first_url(node: Any) -> str:
    """从 {'url_list': [...]} 结构或字符串里取出第一个地址。"""
    urls = _all_urls(node)
    return urls[0] if urls else ""


@dataclass
class ImageRef:
    """图集中的一张图片。"""

    url: str = ""
    width: int = 0
    height: int = 0

    @property
    def basename(self) -> str:
        if not self.url:
            return ""
        tail = self.url.split("?")[0].rstrip("/")
        name = tail.rsplit("/", 1)[-1]
        return name.rsplit(".", 1)[0]


@dataclass
class MediaItem:
    """一个作品：视频或图集。"""

    aweme_id: str = ""
    desc: str = ""
    create_time: int = 0
    author: AuthorInfo = field(default_factory=AuthorInfo)
    is_video: bool = True

    # 视频
    video_url: str = ""
    video_urls: List[str] = field(default_factory=list)  # 备用 CDN 节点
    cover_url: str = ""
    music_url: str = ""
    music_name: str = ""
    width: int = 0
    height: int = 0
    ratio: str = ""

    # 图集
    images: List[ImageRef] = field(default_factory=list)

    @classmethod
    def from_aweme(cls, aweme: Dict[str, Any],
                   best_quality: bool = False) -> "MediaItem":
        """把接口返回的 aweme 字典转成实体，画质选择在这里一次性决定。

        最佳画质先按 play_addr.height 取最高的分辨率，同分辨率内取码率最高的
        一路，**不看编码**（H.264 / HEVC 都收）。抖音的 4K 几乎只发 HEVC
        （bytevc1），一旦避开 HEVC 就等于永远拿不到 4K；内置播放器开着硬件加速
        后已能预览 HEVC（见 ui/electron/main.js 的 GPU 分支），所以不再筛编码。
        """
        item = cls(
            aweme_id=str(aweme.get("aweme_id", "") or ""),
            desc=aweme.get("desc", "") or "",
            create_time=_to_int(aweme.get("create_time", 0), 0),
            author=AuthorInfo.from_aweme(aweme),
        )

        video = aweme.get("video") or {}
        images = aweme.get("images")
        item.is_video = bool(video and (not images or "download_addr" in video))

        music = aweme.get("music") or {}
        play_url = music.get("play_url") or {}
        item.music_url = _first_url(play_url)
        if music.get("title"):
            author = music.get("author", "") or ""
            item.music_name = f"{music['title']}_{author}" if author else str(music["title"])

        if item.is_video:
            bit_rate = video.get("bit_rate") or []
            if best_quality and bit_rate:
                max_height = max(
                    _to_int((b.get("play_addr", {}) or {}).get("height"), 0)
                    for b in bit_rate
                )
                candidates = [
                    b for b in bit_rate
                    if _to_int((b.get("play_addr", {}) or {}).get("height"), 0)
                    == max_height
                ]
                best = max(candidates, key=lambda b: _to_int(b.get("bit_rate"), 0))
                addr = best.get("play_addr", {}) or {}
                item.video_urls = _all_urls(addr)
                item.width = _to_int(addr.get("width"), 0)
                item.height = _to_int(addr.get("height"), 0)
                item.ratio = str(best.get("gear_name", "") or "")
            else:
                addr = video.get("play_addr", {}) or {}
                item.video_urls = _all_urls(addr)
                item.width = _to_int(video.get("width"), 0)
                item.height = _to_int(video.get("height"), 0)
                item.ratio = str(video.get("ratio", "") or "")
            item.video_url = item.video_urls[0] if item.video_urls else ""
            item.cover_url = _first_url(video.get("cover", {})) or _first_url(
                video.get("origin_cover", {})
            )
        else:
            for image in images or []:
                urls = [u for u in (image.get("url_list") or []) if ".jpeg" in u]
                if not urls:
                    urls = image.get("url_list") or []
                if not urls:
                    continue
                item.images.append(
                    ImageRef(
                        url=urls[0],
                        width=_to_int(image.get("width"), 0),
                        height=_to_int(image.get("height"), 0),
                    )
                )
            if not item.images:
                # 既没有 video 也没有 images，按视频处理，后面会因地址为空而失败
                item.is_video = True
        return item


# 下载任务 kind 的合法值（DownloadJob.kind）。放在领域模型里是为了只留一份：
# `adapters/fetcher.py` 拿它判"媒体请求收到 text/html 一定是风控页"，
# `tests/test_record.py` 拿它对照下载服务里的 kind 字面量。
# 注意与 `core/storage/constants.py` 的 RECORD_MEDIA_TYPES 不是同一张表：记录侧多一个
# `image_album`（图集首图那条记录用它标记"这条是作品本体"），那是记录分类，
# 不是下载任务的类型。
DOWNLOAD_KINDS = ("video", "image", "music", "cover", "avatar")


@dataclass
class DownloadJob:
    """一次文件下载任务（一个视频 / 一张图 / 一段音乐）。"""

    url: str
    dest: str
    kind: str = "video"          # 合法值见下面的 DOWNLOAD_KINDS
    title: str = ""              # 用于日志与进度显示
    aweme_id: str = ""
    min_size: int = 1024         # 小于该字节数视为异常
    # 是否是该作品的主媒体文件（视频本体 / 图集首图）。
    # 下载记录按作品去重时以它为准：只下到封面或音乐不算"这个作品下过"。
    is_primary: bool = False
    headers: Optional[Dict[str, str]] = None
    urls: List[str] = field(default_factory=list)  # 备用地址，首个失败时轮换
    width: int = 0                 # 媒体宽高，写下载记录用（0 = 未知）
    height: int = 0
    create_time: int = 0           # 作品发布时间（unix 秒），写下载记录用（0 = 未知）
    overwrite: bool = False        # 画质升级：允许覆盖同名旧文件，绕过下载器的"存在即跳过"

    def __post_init__(self) -> None:
        if not self.title:
            self.title = self.dest.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        # url 始终作为首选，备用列表去重且不含它
        if not self.urls:
            self.urls = [self.url] if self.url else []
        elif self.url and self.url not in self.urls:
            self.urls.insert(0, self.url)

    def url_for_attempt(self, attempt: int) -> str:
        """第 attempt 次尝试（从 0 开始）该用哪个地址，超出则在备用列表里循环。"""
        if not self.urls:
            return self.url
        return self.urls[attempt % len(self.urls)]


@dataclass
class DownloadResult:
    """下载结果。"""

    job: DownloadJob
    ok: bool = False
    skipped: bool = False
    size: int = 0
    error: str = ""
    # 用户按了「停止」而中止，不是下载本身出错。必须与失败分开计：
    # 否则点一次停止，在飞的每个文件都会刷一条红色「下载失败」，
    # 失败计数也跟着虚高（还会写进 task_run 历史）。
    cancelled: bool = False

    @property
    def status(self) -> str:
        if self.skipped:
            return "skip"
        if self.cancelled:
            return "cancel"
        if self.ok:
            return "ok"
        return "fail"


@dataclass
class TaskStats:
    """任务统计。线程安全的计数在 DownloadPool 里做，这里只负责汇总与展示。"""

    total: int = 0
    success: int = 0
    failed: int = 0
    skipped: int = 0
    cancelled: int = 0
    bytes: int = 0
    started_at: float = field(default_factory=time.time)

    def as_dict(self) -> Dict[str, int]:
        return {
            "total": self.total,
            "success": self.success,
            "failed": self.failed,
            "skipped": self.skipped,
            "cancelled": self.cancelled,
            "bytes": self.bytes,
        }

    def merge(self, other: "TaskStats") -> "TaskStats":
        self.total += other.total
        self.success += other.success
        self.failed += other.failed
        self.skipped += other.skipped
        self.cancelled += other.cancelled
        self.bytes += other.bytes
        return self
