# -*- coding: utf-8 -*-
"""本地 API 的 HTTP 请求处理器。"""

from __future__ import annotations

import hmac
import json
import re
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core.naming import check_template
from core.paths import DATA_ROOT, save_dir_error

from app.api.app import (
    MEDIA_TYPES,
    VIEW_PAGE_HTML,
    VIEW_PAGE_PATH,
    ApiApp,
    _as_row,
    _within,
    _within_any,
    previewable,
    setting_error,
)


# 查询串里带 token 的接口只有这两个，而且是**技术上没别的办法**的那两个：
# EventSource 与 <img>/<video> 的 src 都设不了自定义 header。其余 /api/* 一律
# 只认 X-Auth-Token —— 查询串会进各级访问日志、也会留在浏览器历史里。
QUERY_TOKEN_PATHS = ("/api/events", "/api/media")

# 只回显环回 http 来源。打包态界面由内核自己发（同源，不需要 CORS）；开发态
# 界面跑在 vite（http://127.0.0.1:5173，端口可由 VITE_DEV_URL 改），跨来源取
# 接口才需要它，所以按端口放开、不按具体端口写死 —— 写死了会在换端口时把
# 开发界面静默挡成 CORS 失败。以前无条件回 `*`，等于允许任意公网页面对本地
# 接口发跨源请求并读到响应体（token 仍是硬门槛，但没必要再送一层便利）。
_LOOPBACK_ORIGIN = re.compile(r"^http://(?:127\.0\.0\.1|localhost)(?::\d{1,5})?$")

# 请求体上限。真实最大的一路是外壳推 cookie（/api/cookies/import），量级几十 KB；
# 2 MB 是几十倍余量。定这个数不是为了挡大包，是为了让"Content-Length 说多少就
# 读多少"这条到此为止 —— 那个长度是对端给的，读之前先按它分配内存，一个失手或
# 恶意的客户端就能把内核顶爆。
MAX_BODY_BYTES = 2 * 1024 * 1024

# 一次最多取回多少行。界面自己的档位最大 100 条/页、媒体库一页 60 张，这两个上限
# 给的是"接口允许被传多大的数"，不是"界面会取多少"：limit 会原样进 SQL 的 LIMIT，
# 一个 8 位数就是一次全表拉取 + 全表序列化。
MAX_ROWS = 2000
MAX_PAGE_SIZE = 200

# /api/browser/open 的落点白名单。内嵌浏览器是"登录态所在的那个 Chromium"，
# 让它 goto 任意站点等于把这份登录态送到对方眼前（对方能种 cookie、能读跳转）。
# 递进来的地址不只是清单行那个 homepage_url，还有浏览器停靠条的地址框（默认值
# 是抖音主页，用户想填什么填什么），所以这道闸要按"什么都可能进来"读。判据只有
# **协议 + 主机**两层：协议只认 http/https（file: 让登录态去读本地磁盘，
# javascript:/data: 是现成的自造页面手法），主机限这两个域及其全部子域；路径与
# "具体是哪一页"更管不到，主播主页、作品页、验证页只是恰好都在这两个域里。
# 因此它也不管落地：goto 会跟着 302 与页面内的 JS 跳转走（_safe_goto 记的就是这种
# 跳转），白名单页把自己带去站外不会复查。要收"哪一页"与"落在哪儿"得在导航之后再
# 判一次 current_url()，改这张表解决不了。
OPEN_URL_HOSTS = ("douyin.com", "iesdouyin.com")

# 白名单里的第二档：内核自己的那张占位页。它是 http://127.0.0.1:<本端口> 上的一个
# 固定路径，除了"验一次导航真的可用"没有别的用途 —— 离线端到端测试就靠它
# （外网不可达时仍能验收 CDP 接管与导航），所以放行，但只放行这一个路径。
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")

# 每条连接的 socket 超时（读与写都受它管）。默认值是 None —— 也就是永不超时，
# 于是"连上来不发请求"可以无限占着连接和线程（Slowloris 就是这么打的），
# SSE 那边则是"客户端不再读、内核一直往一个没人收的 socket 里写"。
# 20 秒比界面 SSE 的心跳间隔（15 秒）长，正常连接永远不会被它掐掉。
SOCKET_TIMEOUT = 20.0

# SSE 空闲多久发一次注释行心跳。EventSource 与中间代理都可能按空闲时间掐连接，
# 而且有了心跳才能把"客户端已经走了"写成一次可观测的失败，而不是一直挂着。
SSE_PING_INTERVAL = 15.0


class _BodyTooLarge(Exception):
    """请求体超过 MAX_BODY_BYTES。由 do_POST 翻成 413，不在 _body 里直接回响应 ——
    正文还没读，先响应会把这条连接的下一个请求读歪。
    """

    def __init__(self, length: int) -> None:
        super().__init__(f"请求体 {length} 字节，超过 {MAX_BODY_BYTES} 上限")
        self.length = length


def _open_url_ok(url: str) -> bool:
    """URL 是否可以交给内嵌浏览器导航。解析不出来一律否。"""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        return False
    if any(host == domain or host.endswith("." + domain) for domain in OPEN_URL_HOSTS):
        return True
    if host in _LOOPBACK_HOSTS and parts.path.rstrip("/") == VIEW_PAGE_PATH:
        return True
    return False


def _same_token(provided: str, expected: str) -> bool:
    """常量时间比 token。先编码成 bytes 有两层意义：compare_digest 对 str 只
    认 ASCII（带非 ASCII 会直接 TypeError 把请求打成 500），而 bytes 版逐字节
    比到底、不提前返回 —— header 与查询串都是外部输入。
    """
    return hmac.compare_digest((provided or "").encode("utf-8"),
                               (expected or "").encode("utf-8"))


def _etag_matches(header: str, etag: str) -> bool:
    """`If-None-Match` 的弱比较：认 `*`、认逗号分隔的一串、认 `W/` 前缀。

    写成弱比较是因为客户端回传的正是我们发出去的那个，本来就该逐字相等；但
    Chromium 在部分路径上会加 `W/`，逐字比就会永远不命中 —— 那等于悄悄退回
    "每次都重传整个文件"，而这条只在真机上量得出来，单测很容易写成自证的。
    """
    text = (header or "").strip()
    if not text:
        return False
    wanted = etag.removeprefix("W/").strip('"')
    for item in text.split(","):
        if item.strip().removeprefix("W/").strip('"') == wanted:
            return True
    return False


class ApiHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "DouyinKernel/1.0"
    # StreamRequestHandler 的默认值是 None（永不超时）；这里给一个数，
    # 让"挂着不读"的连接自己到期，而不是靠线程陪着它挂。
    timeout = SOCKET_TIMEOUT

    # ---- 基础工具 ----

    def log_message(self, fmt: str, *args: Any) -> None:
        """静音默认访问日志：它们混在 stdout 里会干扰宿主的 READY 解析。"""

    @property
    def app(self) -> ApiApp:
        return self.server.app  # type: ignore[attr-defined]

    def _auth_ok(self, allow_query: bool = False) -> bool:
        """token 校验。三处收窄各挡一类问题，别再改回宽松版：

        - **空 token 不再等于放行**：以前 `if not token: return True`，于是
          "忘了传 --token"这个失误会把整个 /api 变成免鉴权 —— 而界面能读到
          明文会话 cookie 的配置库、能改保存目录、能起下载任务。现在空 token
          一律拒（`app/server.py` 那边也会拒绝不带 token 启动，两道都留）。
        - **常量时间比较**：`==` 在第一个不相等的字节就返回，逐字节的时间差
          足够在同机把 48 位十六进制 token 猜出来（本进程只听 127.0.0.1，但
          "只听环回"正是这套鉴权唯一的前提）。
        - **查询串只在两条路上认**：见 QUERY_TOKEN_PATHS。
        """
        token = self.app.token
        if not token:
            return False
        provided = self.headers.get("X-Auth-Token", "")
        if _same_token(provided, token):
            return True
        if not allow_query:
            return False
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        return _same_token(query.get("token", [""])[0], token)

    def _cors_headers(self) -> Dict[str, str]:
        """需要时回显 CORS 来源；来源不是环回 http 就一个 CORS 头都不给。"""
        origin = self.headers.get("Origin", "")
        if not _LOOPBACK_ORIGIN.match(origin):
            return {}
        # Vary 是必须的：加了它中间缓存才不会把"给 5173 的响应"喂给别的来源。
        # 本服务只听环回、不过中间代理，但少了这一行就是个隐性错误。
        return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}

    def _send(self, status: int, body: bytes, ctype: str,
              extra: Optional[Dict[str, str]] = None) -> None:
        # 头合在一张表里再写：以前先无条件写一条 Cache-Control: no-store，再由
        # extra 写第二条 —— 静态资源想给缓存头时会变成两条互相打架的响应头。
        headers = {
            "Content-Type": ctype,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
        }
        headers.update(self._cors_headers())
        headers.update(extra or {})
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD" and body:
            try:
                self.wfile.write(body)
            except OSError:
                # 包含写出超时。对面已经不读了，这里再抛只会把一个正常关闭
                # 记成一次内核异常
                pass

    def _json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _fail(self, message: str, status: int = 400) -> None:
        self._json({"ok": False, "error": message}, status)

    def _content_length(self) -> int:
        """Content-Length 取非负整数；脏值按 0 处理。

        脏值不能再往外抛：`do_POST` 原来是在 `_body()` 之后才进 try 的，一个
        `Content-Length: abc` 就能让 `int()` 在 try 外面炸掉，连接被留在半句话上。
        """
        try:
            return max(0, int(self.headers.get("Content-Length") or 0))
        except (TypeError, ValueError):
            return 0

    def _body(self) -> Dict[str, Any]:
        length = self._content_length()
        if length > MAX_BODY_BYTES:
            raise _BodyTooLarge(length)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            self.app.bus.publish("log", message=f"请求体解析失败：{exc}", level="error")
            return {}

    @staticmethod
    def _tail_int(path: str) -> int:
        """取路径最后一段当 id。非数字返回 0，别让 int() 直接把请求打成 500。"""
        try:
            return int(path.rsplit("/", 1)[-1])
        except (TypeError, ValueError):
            return 0

    def _query_int(self, key: str, default: int, minimum: int = 1,
                   maximum: Optional[int] = None) -> int:
        """读一个整数查询参数。界面里改「看多少条」不该因为传了个脏值就 500。

        minimum 默认 1（页码、条数都没有 0）；像 run_id 这种「0 = 不过滤」的
        参数必须显式传 minimum=0，否则 0 会被钳成 1，界面就被悄悄按上了筛选。
        maximum 是「这个参数会被原样送进 SQL 的 LIMIT」那类才需要 —— 下界挡的是
        脏值，上界挡的是量：只钳下界的接口等于把「一次取多少」交给对端决定。
        """
        raw = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query
        ).get(key, [""])[0]
        try:
            value = max(minimum, int(raw))
        except (TypeError, ValueError):
            return default
        return min(value, maximum) if maximum is not None else value

    def _query_text(self, key: str, default: str = "") -> str:
        raw = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query
        ).get(key, [""])[0]
        return raw.strip() or default

    def _static(self, rel: str) -> None:
        """托管 ui/dist。找不到时回落到 index.html（Vue 的 history 路由需要）。"""
        root = self.app.static_dir
        if root is None:
            self._fail("未提供静态目录", 404)
            return
        safe = rel.split("?")[0].lstrip("/")
        if not safe:
            safe = "index.html"
        target = (root / safe).resolve()
        if not _within(target, root):
            self._fail("非法路径", 403)
            return
        if target.is_dir() or not target.exists():
            target = root / "index.html"
        if not target.exists():
            self._fail("未找到前端资源，请先构建 ui/dist", 404)
            return
        ctype = {
            ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
            ".woff2": "font/woff2", ".map": "application/json",
        }.get(target.suffix.lower(), "application/octet-stream")
        # 构建产物里 assets/ 下是带内容哈希的文件名：内容一变文件名就变，可以
        # 永久缓存；index.html 必须每次复核（它指向新的哈希文件）。以前一律
        # no-store，每次刷新/重开窗口都要把 ~1MB 的入口 JS 重新读盘 + 重传。
        info = target.stat()
        etag = f'"s{info.st_size:x}-{info.st_mtime_ns:x}"'
        is_asset = safe.startswith("assets/")
        cache = "public, max-age=31536000, immutable" if is_asset else "no-cache"
        headers = {"ETag": etag, "Cache-Control": cache}
        if _etag_matches(self.headers.get("If-None-Match", ""), etag):
            return self._send(304, b"", ctype, headers)
        self._send(200, target.read_bytes(), ctype, headers)

    def _media(self) -> None:
        """把磁盘上的作品文件回给界面，供 <img>/<video> 直接加载。

        为什么要绕内核而不是 file://：界面是 http 页面（webSecurity 开着），
        Chromium 一律拒绝它加载 file:// 资源，只在控制台留一句
        "Not allowed to load local resource"，界面上就是一片空白。
        记录里的 file_path 是**相对数据根**存的，这里按同一个基准还原。

        支持 Range：<video> 拖进度条要靠它，没有 Range 就只能从头播到尾。

        允许缓存（P15）：这条曾经一律 `no-store`，于是同一件作品每挂一次格子、
        每开一次预览都重新读一遍盘 —— 媒体库一轮来回滚动能有 90 多次请求、
        20MB 读盘，全花在**同一个文件**上。改成 `max-age=60 + ETag`：一屏之内
        来回滚、点开预览都命中浏览器自己的缓存，一次请求都不发到我们这儿；
        60 秒之后拿 `If-None-Match` 复核，代价是一次 stat。
        上限刻意压得很短：重新下载会就地覆盖同一个路径，而 ETag 里的 mtime
        只有过期复核时才用得上，60 秒就是"文件换了内容最多一分钟后面自己恢复"
        与"浏览期间一次都不必复核"之间的折中。
        """
        raw = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query
        ).get("path", [""])[0]
        rel = urllib.parse.unquote(raw).strip()
        if not rel:
            return self._fail("缺少 path 参数", 400)

        target = Path(rel)
        if not target.is_absolute():
            target = DATA_ROOT / rel
        target = target.resolve()
        # 与 /api/records 的 file_exists 同一套根（数据根 + save_dir 覆写），
        # 否则记录标着有文件、这里却因越界 403。
        if not _within_any(target, self.app._save_roots()):
            return self._fail("非法路径", 403)
        if not previewable(target):
            # 根以内不等于能读：数据根里除了作品还有 config\config.db（会话 cookie
            # 明文）与 Log\，所以这张后缀表白名单同时是这条接口的读权限边界。
            return self._fail("这个接口只提供作品文件（视频/图片/音频）", 403)
        if not target.is_file():
            # 记录里的 file_path 可能还停在改名前的旧目录（数据层 §5），界面若
            # 从缓存里拿到旧路径、或直接用旧 URL 访问，这里按档案当前目录名
            # 回退一次。护栏在 resolve_path 的 allowed 里同样过一遍，别让回退
            # 变成绕过 _save_roots / previewable 的口子。
            hit = self.app.resolve_path(rel, guard="media", require_preview=True)
            if hit is None:
                return self._fail("文件已不在磁盘上（可能被移动或删除）", 404)
            target = hit[1]

        ctype = MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream")
        info = target.stat()
        size = info.st_size
        # 体积 + 修改时间：文件被重新下载覆盖过一次，这两个数就一起变了，
        # 不用另做一套失效通知。
        etag = f'"m{size:x}-{info.st_mtime_ns:x}"'
        start, end, status = 0, max(0, size - 1), 200
        extra: Dict[str, str] = {
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, max-age=60, must-revalidate",
            "ETag": etag,
            **self._cors_headers(),
        }

        # 条件请求排在 Range 之前：客户端说"这一份我有了"，那就一个字都不发。
        # 带着 Range 一起来也要照回 304 —— 它问的是"表示变了吗"，不是"给我哪一段"。
        if _etag_matches(self.headers.get("If-None-Match", ""), etag):
            self.send_response(304)
            for key, value in extra.items():
                self.send_header(key, value)
            self.end_headers()
            return

        spec = self.headers.get("Range", "")
        if size and spec.startswith("bytes="):
            first, _, last = spec[len("bytes="):].split(",")[0].strip().partition("-")
            try:
                if first:
                    start = int(first)
                    end = int(last) if last else size - 1
                else:  # bytes=-N：只要最后 N 个字节
                    start = max(0, size - int(last))
            except ValueError:
                start, end = 0, size - 1
            end = min(end, size - 1)
            if start >= size or start > end:
                self._send(416, b"", ctype,
                           {"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"})
                return
            status = 206
            extra["Content-Range"] = f"bytes {start}-{end}/{size}"

        length = end - start + 1 if size else 0
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        for key, value in extra.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command == "HEAD" or not length:
            return
        # 分块写：视频动辄上百 MB，一次性 read_bytes 会把内存顶起来
        try:
            with open(target, "rb") as handle:
                handle.seek(start)
                remain = length
                while remain > 0:
                    chunk = handle.read(min(256 * 1024, remain))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remain -= len(chunk)
        except OSError:
            # 拖进度条拖到一半关掉预览、写出超时（SOCKET_TIMEOUT）都走这里。
            # 头部已经发出去了，异常冒到 do_GET 的兜底还会再 `_fail` 一次 ——
            # 那是一次发不出去也发不出去的响应。
            pass

    # ---- 路由 ----

    def do_HEAD(self) -> None:  # noqa: N802
        self._send(200, b"", "text/plain")

    def do_OPTIONS(self) -> None:  # noqa: N802
        # 预检不带 token（浏览器自己发的），所以这里只做来源判定，不校验 ——
        # 它回的是"允许带什么头/方法"，不含任何用户数据。
        self._send(204, b"", "text/plain", {
            "Access-Control-Allow-Headers": "Content-Type, X-Auth-Token",
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
        })

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        try:
            # 静态资源与浏览器视图占位页**不做 token 校验**：
            # 它们只是前端代码和一张占位 HTML，不含任何用户数据；
            # 而浏览器加载它们时带不上自定义 header，先校验只会把整个界面挡成 401。
            if path == VIEW_PAGE_PATH:
                return self._send(200, VIEW_PAGE_HTML.encode("utf-8"),
                                  "text/html; charset=utf-8")
            if not path.startswith("/api/"):
                return self._static(path)

            if not self._auth_ok(path in QUERY_TOKEN_PATHS):
                return self._fail("token 无效", 401)

            if path == "/api/events":
                return self._stream_events()

            # 预览媒体走查询串带 token：<img>/<video> 的 src 带不了自定义 header
            if path == "/api/media":
                return self._media()

            routes: Dict[str, Callable[[], Dict[str, Any]]] = {
                "/api/health": self.app.health,
                "/api/bootstrap": self.app.bootstrap,
                "/api/settings": self.app.settings_payload,
                "/api/name-rule": self.app.name_rule_payload,
                "/api/list": self.app.list_payload,
                "/api/tasks/current": self.app.runner.status,
                "/api/logs": self.app.log_files,
                "/api/system/info": self.app.system_info,
                "/api/system/logs": self.app.log_files,
                # 外壳要从库里取 cookie 注入内嵌浏览器（浏览器那边没登录时才用）
                "/api/cookies/export": self.app.export_cookies,
            }
            if path in routes:
                return self._json(routes[path]())

            # 这两张表会随时间无限增长，界面上要能调「看最近多少条」
            if path == "/api/records":
                return self._json(self.app.records_payload(
                    self._query_int("limit", 200, maximum=MAX_ROWS),
                    self._query_int("run_id", 0, minimum=0) or None,
                    page=self._query_int("page", 1),
                    page_size=self._query_int("page_size", 0, minimum=0,
                                              maximum=MAX_PAGE_SIZE),
                    order=self._query_text("order", "downloaded"),
                    direction=self._query_text("dir", "desc"),
                    author_uid=self._query_text("author_uid", ""),
                    author_name=self._query_text("author_name", ""),
                    media_type=self._query_text("media_type", ""),
                ))
            # 「按主播筛选」下拉的选项。放在 /api/records 旁边免得被当成子资源找不着
            if path == "/api/records/filters":
                return self._json(self.app.record_filters_payload())
            if path == "/api/runs":
                return self._json(self.app.runs_payload(
                    self._query_int("limit", 50, maximum=MAX_ROWS),
                    page=self._query_int("page", 1),
                    page_size=self._query_int("page_size", 0, minimum=0,
                                              maximum=MAX_PAGE_SIZE),
                ))
            # 主页清单要分页、筛选、搜索，参数多，单独走一条分支
            if path == "/api/authors":
                return self._json(self.app.authors_payload(
                    page=self._query_int("page", 1),
                    page_size=self._query_int("page_size", 20, maximum=MAX_PAGE_SIZE),
                    status=self._query_text("status", "all"),
                    keyword=self._query_text("q", ""),
                    sort=self._query_text("sort", "default"),
                ))

            if path.startswith("/api/logs/"):
                name = urllib.parse.unquote(path[len("/api/logs/"):])
                return self._json(self.app.read_log(name))
            if path.startswith("/api/authors/"):
                return self._json(self._author_detail(path.rsplit("/", 1)[-1]))
            return self._fail(f"未知接口：{path}", 404)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._fail(str(exc), 500)

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if not self._auth_ok():
            return self._fail("token 无效", 401)
        try:
            payload = self._body()
        except _BodyTooLarge as exc:
            # 超限就一个字节都不读，同时关掉 keep-alive：正文留在 socket 里，
            # 下一条请求会把剩下的字节当请求行解析。
            self.close_connection = True
            self.app.bus.publish(
                "log",
                message=f"已拒绝超大请求体：{path} 声明 {exc.length // 1024} KB，"
                        f"上限 {MAX_BODY_BYTES // 1024} KB",
                level="warn",
            )
            return self._fail(
                f"请求体过大（{exc.length // 1024} KB，上限 {MAX_BODY_BYTES // 1024} KB）", 413)
        try:
            result = self._dispatch_post(path, payload)
            self._json(result if result is not None else {"ok": True})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._fail(str(exc), 500)

    def do_DELETE(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if not self._auth_ok():
            return self._fail("token 无效", 401)
        try:
            if path.startswith("/api/list/"):
                self.app.db.remove_download_item(int(path.rsplit("/", 1)[-1]))
                return self._json(self.app.list_payload())
            if path.startswith("/api/authors/"):
                self.app.db.remove_author(int(path.rsplit("/", 1)[-1]))
                return self._json(self.app.authors_payload())

            # 下载记录：只删记录，磁盘文件不动 —— 这是既定约定，接口层不提供删文件
            if path.startswith("/api/records/"):
                record_id = self._tail_int(path)
                if not record_id:
                    return self._fail("记录 id 不合法", 400)
                return self._json(
                    {"ok": self.app.db.delete_download_record(record_id)}
                )

            # 任务历史：DELETE /api/runs 是清空全部，/api/runs/<id> 是删一条
            if path == "/api/runs":
                removed = self.app.db.clear_task_runs()
                self.app.api_context.log(f"已清空任务历史（{removed} 条）", "warn")
                return self._json({"ok": True, "removed": removed})
            if path.startswith("/api/runs/"):
                run_id = self._tail_int(path)
                if not run_id:
                    return self._fail("任务 id 不合法", 400)
                return self._json({"ok": self.app.db.delete_task_run(run_id)})

            if path == "/api/cookies":
                return self._json(self.app.clear_cookies())
            return self._fail(f"未知接口：{path}", 404)
        except Exception as exc:  # noqa: BLE001
            self._fail(str(exc), 500)

    def _dispatch_post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        app, db = self.app, self.app.db
        if not app.ready:
            return {"ok": False, "error": "内核尚未就绪"}

        if path == "/api/settings/batch":
            # 整组一次提交：任何一项非法就全批拒绝，避免出现"存了一半"的状态
            items = payload.get("items")
            if not isinstance(items, dict) or not items:
                return {"ok": False, "error": "items 要是一个非空的 {键: 值} 字典"}
            problems = [msg for key, value in items.items()
                        if (msg := setting_error(key, value))]
            if problems:
                return {"ok": False, "error": "；".join(problems)}
            try:
                db.save_download_settings(**items)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            app.invalidate_save_roots()
            app.service.apply_settings()
            return {"ok": True, "saved": len(items),
                    "settings": app.settings_payload()}

        if path == "/api/settings":
            key, value = payload.get("key", ""), payload.get("value")
            problem = setting_error(key, value)
            if problem:
                return {"ok": False, "error": problem}
            saved = db.set_setting(key, value)
            app.invalidate_save_roots()
            app.service.apply_settings()
            return {"ok": True, "key": key, "value": saved,
                    "settings": app.settings_payload()}

        if path == "/api/name-rule/batch":
            # 整批一次提交，与 /api/settings/batch 同一套路：任何一项非法就全批
            # 拒绝。逐条 POST 时改三个模板要往返三次，中途失败还会留下
            # "改了一半"的状态，用户看不出到底存进去几个。
            items = payload.get("items")
            if not isinstance(items, dict) or not items:
                return {"ok": False, "error": "items 要是一个非空的 {键: 值} 字典"}
            problems: List[str] = []
            warnings: List[str] = []
            for key, raw in items.items():
                error, warning = check_template(key, str(raw if raw is not None else ""))
                if error:
                    problems.append(f"{key}：{error}")
                elif warning:
                    warnings.append(str(warning))
            if problems:
                return {"ok": False, "error": "；".join(problems)}
            try:
                db.save_name_rule(
                    **{key: str(value if value is not None else "")
                       for key, value in items.items()}
                )
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            app.service.apply_settings()
            return {"ok": True, "saved": len(items),
                    "warning": "；".join(warnings),
                    "name_rule": app.name_rule_payload()}

        if path == "/api/name-rule":
            key, value = payload.get("key", ""), str(payload.get("value", ""))
            error, warning = check_template(key, value)
            if error:
                return {"ok": False, "error": error}
            try:
                saved = db.save_name_rule(**{key: value})
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            app.service.apply_settings()
            return {"ok": True, "key": key, "value": saved.get(key),
                    "warning": warning, "name_rule": app.name_rule_payload()}

        if path == "/api/list":
            return self._list_create(payload)
        if path == "/api/list/clear-error":
            db.clear_download_error(payload.get("url", ""))
            return app.list_payload()
        if path == "/api/list/move":
            item_id, step = int(payload.get("id", 0)), int(payload.get("step", 0))
            db.reorder_download_item(item_id, step)
            return app.list_payload()
        if path.startswith("/api/list/"):
            item_id = int(path.rsplit("/", 1)[-1])
            if "enabled" in payload:
                db.set_download_enabled(item_id, bool(payload["enabled"]))
            if "remark" in payload:
                db.set_download_remark(item_id, str(payload["remark"]))
            if "author_id" in payload:
                db.link_list_author(item_id, payload["author_id"] or None)
            return {"ok": True, **app.list_payload()}

        if path.startswith("/api/authors/") and path.endswith("/sync"):
            return self._author_sync(int(path.split("/")[-2]))
        if path.startswith("/api/authors/"):
            return self._author_update(int(path.rsplit("/", 1)[-1]), payload)

        if path == "/api/tasks":
            return app.start_task(
                payload.get("mode", ""),
                payload.get("url", ""),
                payload.get("label", ""),
            )
        # 断点续传：继续一条被停止的任务。四道校验与提交路径都在
        # resume_task 里（走与 /api/tasks 相同的 start_task）。
        if path == "/api/tasks/resume":
            return app.resume_task(payload.get("run_id"))
        if path == "/api/resolve":
            return self._resolve_url(str(payload.get("url", "")))
        if path == "/api/tasks/cancel":
            outcome = app.runner.cancel() or {}
            dropped = int(outcome.get("dropped", 0) or 0)
            app.api_context.log(
                "正在停止，等待当前步骤退出…"
                + (f"（排队中的 {dropped} 项也一并取消）" if dropped else ""),
                "warn",
            )
            # dropped 要单独带回去：status() 里那个 queued 已经被清成 0 了，
            # 界面拿不到它就说不出"还有一项排队也取消了"
            return {**app.runner.status(), "dropped": dropped}
        if path == "/api/tasks/answer":
            key, text = payload.get("key", ""), payload.get("text", "")
            return {"ok": app.ask_channel.answer(key, text)}

        if path == "/api/browser/attach":
            return self._attach_browser(payload.get("port"))
        if path == "/api/browser/open":
            return self._browser_open(str(payload.get("url", "")))
        if path == "/api/browser/init":
            return self._browser_init()

        # 账号信息（昵称 / 头像）：界面缺这张图时自己来问一次。
        # 刻意不挂在 /api/health 上顺手做 —— 那条每 3 秒轮一次，把一次外网请求埋在
        # 热点里，等于"没人让它联网它自己联了"（见 ApiApp.maybe_refresh_account_profile）。
        # force 由渲染端在 @error（签名直链过期，实测约 47 小时）时带上。
        if path == "/api/account/refresh":
            app.maybe_refresh_account_profile(force=bool(payload.get("force")))
            return {"ok": True, "account": app.account()}

        if path == "/api/cookies/sync":
            return app.sync_cookies()

        # 外壳（Electron）把内嵌浏览器 session 里的 cookie 推过来 —— 登录态的入口
        if path == "/api/cookies/import":
            return app.import_cookies(payload.get("cookies"),
                                      str(payload.get("reason", "")))

        if path == "/api/cookies":
            text = str(payload.get("text", ""))
            cookies = db.parse_cookie_text(text)
            count = db.save_cookies(cookies) if cookies else 0
            return {"ok": True, "count": count, "saved": len(cookies)}

        if path == "/api/records/clear":
            removed = db.clear_download_records()
            app.api_context.log(
                f"已清空下载记录（{removed} 条），下次任务会重新下载", "warn"
            )
            return {"ok": True, "removed": removed, **app.records_payload()}

        if path == "/api/system/open-dir":
            return app.open_path(str(payload.get("path", "")),
                                 select=bool(payload.get("select", True)))
        if path == "/api/system/backup":
            return self._backup_db()
        if path == "/api/system/logs":
            return app.log_files()
        if path == "/api/system/note":
            return app.note(str(payload.get("message", "")), str(payload.get("level", "info")))
        if path == "/api/system/shutdown":
            # Electron 退出时调用：给内核一个收尾的机会（落日志、断开浏览器、
            # checkpoint WAL）。延迟一下是为了让这个响应先发出去。
            app.api_context.log("收到退出指令，正在收尾…", "info")
            threading.Thread(target=self._delayed_shutdown, daemon=True).start()
            return {"ok": True, "shutting_down": True}
        return {"ok": False, "error": f"未知接口：{path}"}

    def _delayed_shutdown(self, delay: float = 0.8) -> None:
        """稍等片刻再叫醒主线程去收尾。

        只设事件、不 os._exit：真正的清理在 main() 的 finally 里（app.shutdown()
        → runtime.close()），必须让它跑完。
        """
        time.sleep(delay)
        self.app.stop_event.set()

    # ---- 具体动作 ----

    def _list_create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        db = self.app.db
        raw_items = payload.get("items")
        if isinstance(raw_items, list):
            from core.url_parser import parse_share_text

            added, skipped = 0, []
            list_type = payload.get("list_type", "home")
            for raw in raw_items:
                text = str(raw).strip()
                if not text:
                    continue
                # 清单里允许直接粘贴整段分享文案，交给与服务层同一套的识别逻辑。
                # 注意 parse_share_text 返回的是 ParsedLink 列表，不是单个字符串。
                links = parse_share_text(text)
                # 一行文案只认第一条链接，多余的忽略（避免整段文字被塞进 url 列）
                url = links[0].url if links else text
                if db.add_download_item(
                    list_type, url, str(payload.get("remark", ""))
                ):
                    added += 1
                else:
                    skipped.append(url[:40])
            return {"ok": True, "added": added, "skipped": skipped,
                    **self.app.list_payload()}
        if db.add_download_item(payload.get("list_type", "home"),
                                str(payload.get("url", "")),
                                str(payload.get("remark", ""))):
            return {"ok": True, **self.app.list_payload()}
        return {"ok": False, "error": "链接已存在或格式不正确",
                **self.app.list_payload()}

    def _author_detail(self, raw_id: str) -> Dict[str, Any]:
        author_id = int(raw_id)
        record = _as_row(self.app.db.get_author(author_id))
        return {"record": record,
                "history": [_as_row(r) for r in
                            self.app.db.get_author_nickname_history(author_id)]}

    def _author_sync(self, author_id: int) -> Dict[str, Any]:
        record = _as_row(self.app.db.get_author(author_id))
        if not record:
            return {"ok": False, "error": "档案不存在"}
        registry = self.app.service.author_registry
        moved = registry.rename_author_dirs(
            record.get("folder_name") or record.get("nickname", ""),
            record.get("nickname", ""),
        )
        self.app.api_context.log(
            f"同步目录：{record.get('nickname')}（{'有变动' if moved else '无变化'}）",
            "info" if moved else "warn",
        )
        return {"ok": True, "moved": moved, **self.app.authors_payload()}

    def _author_update(self, author_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        """修改主页清单里的一条档案。

        允许改的只有三项（用户明确"其他的都不要"）：主播名称 / 链接地址 / 保存位置。
        名称必须走档案服务——它会同步磁盘目录名，且顺序是「先改盘、再落库」，
        否则会留下"库说叫新名、盘上还是旧名"的分裂状态。
        """
        app = self.app
        record = _as_row(app.db.get_author(author_id))
        if not record:
            return {"ok": False, "error": "档案不存在"}

        result: Dict[str, Any] = {"ok": True, "id": author_id}
        if "nickname" in payload:
            outcome = self._author_rename(author_id, str(payload["nickname"]))
            if not outcome.get("ok"):
                return outcome
            result["moved"] = bool(outcome.get("moved"))
            result["changed"] = bool(outcome.get("changed"))
            record = _as_row(app.db.get_author(author_id))

        fields: Dict[str, Any] = {}
        if "homepage_url" in payload:
            fields["homepage_url"] = str(payload["homepage_url"]).strip()
        if "save_dir" in payload:
            value = str(payload["save_dir"]).strip()
            # 每个主播的覆写目录都会变成一个可预览的根（_save_roots 按档案收），
            # 所以写入侧用与全局设置同一套校验；空串是"跟随全局"，放行。
            problem = save_dir_error(value, "保存位置")
            if problem:
                return {"ok": False, "error": problem}
            fields["save_dir"] = value
        if "enabled" in payload:
            fields["enabled"] = 1 if payload["enabled"] else 0
        if fields:
            app.db.update_author(author_id, **fields)
            app.invalidate_save_roots()
            if "save_dir" in fields:
                # 这点必须在日志里说清楚：改的只是"以后的落点"，已有文件不搬
                app.api_context.log(
                    f"{record.get('nickname')} 的保存位置已改为 "
                    f"{fields['save_dir'] or '（按默认规则推导）'}，已有文件保持原位",
                    "info",
                )
        result["record"] = _as_row(app.db.get_author(author_id))
        return result

    def _resolve_url(self, raw: str) -> Dict[str, Any]:
        """识别一段分享文案/链接属于哪种任务，必要时把短链展开。

        只做识别，不采集、不下载，因此可以直接跑在请求线程里。
        短链要联网跳一次（抖音的分享链是 302 到 www.douyin.com），
        失败就原样返回 SHORT，让后续任务自己去浏览器里跳。
        """
        from core.url_parser import KIND_LABEL, LinkKind
        from core.url_parser import (
            canonical_url,
            classify_url,
            clean_url,
            parse_share_text,
            resolve_short,
        )

        text = (raw or "").strip()
        if not text:
            return {"ok": False, "error": "链接为空"}
        links = parse_share_text(text)
        url = links[0].url if links else clean_url(text)
        kind = classify_url(url)
        resolved = url
        if kind == LinkKind.SHORT:
            expanded = resolve_short(url, timeout=8)
            if expanded and expanded != url:
                # 展开结果多半是 iesdouyin.com 的老分享形式，换成标准域名再判类型
                resolved = canonical_url(expanded)
                kind = classify_url(resolved)
        elif kind == LinkKind.UNKNOWN:
            # 直接粘了老分享域的长链时，换域名后可能就认得出来了
            canonical = canonical_url(url)
            if canonical != url:
                resolved, kind = canonical, classify_url(canonical)
        if kind == LinkKind.UNKNOWN:
            return {"ok": False, "error": "没识别出抖音链接", "url": url, "kind": "unknown"}
        return {
            "ok": True,
            "input": url,
            "url": resolved,
            "kind": kind.value,
            "label": KIND_LABEL[kind],
        }

    def _author_rename(self, author_id: int, nickname: str) -> Dict[str, Any]:
        """改档案昵称：**先改磁盘目录再落库**（规则见 AuthorRegistry.rename_author）。

        之前这里直接写库、把 folder_name 置空，导致两个后果：
        目录不会被重命名，而且档案失去「原来的目录叫什么」这个信息，
        下次任务只会在新名字下建一个空目录。现在统一交给档案服务处理。
        """
        app = self.app
        record = _as_row(app.db.get_author(author_id))
        if not record:
            return {"ok": False, "error": "档案不存在"}
        registry = getattr(app.service, "author_registry", None)
        if registry is None:
            return {"ok": False, "error": "档案服务未就绪"}
        outcome = registry.rename_author(record, nickname)
        if not outcome.get("ok"):
            return {"ok": False, "error": outcome.get("error", "改名失败")}
        # 目录刚被挪走，解析缓存里那份「旧路径 -> 旧落点」已经不成立了。
        # 主动改名走得到这里，得显式清；抖音上昵称自己变了那种走服务层，
        # 由解析器的 5 秒 TTL 兜底。
        app.invalidate_save_roots()
        return {"ok": True, "changed": bool(outcome.get("changed")),
                "moved": bool(outcome.get("moved")),
                "folder_name": outcome.get("folder_name", ""),
                "record": _as_row(app.db.get_author(author_id))}

    def _backup_db(self) -> Dict[str, Any]:
        """备份配置库。必须用 SQLite 的 backup API——库跑在 WAL 模式，
        直接 `cp` 主文件只会拿到旧快照（实测备份出来的副本 cookie 是 0 条）。
        """
        app = self.app
        db = app.db
        if db is None:
            return {"ok": False, "error": "内核尚未就绪"}
        source = Path(db.db_path)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target = source.parent / f"{source.stem}.bak.{stamp}"
        try:
            db.backup_to(str(target))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"备份失败：{exc}"}
        app.api_context.log(f"配置库已备份：{target.name}", "success")
        return {"ok": True, "path": str(target),
                "size": target.stat().st_size if target.exists() else 0}

    def _attach_browser(self, raw_port: Any) -> Dict[str, Any]:
        """接管 Electron 的内嵌浏览器视图。

        端口先校验再接管：0 表示「用启动时带的那个」，其余必须是真实 TCP 端口。
        这个数会原样拼进 connect_over_cdp 的目标串，不校验的话 `port=99999` 拼出
        一个非法 endpoint，失败信息落在 Playwright 那句里，看不出是自己传错了。
        """
        try:
            port = int(raw_port or 0)
        except (TypeError, ValueError):
            return {"ok": False, "error": "CDP 端口不合法：要是一个整数"}
        if port and not 1 <= port <= 65535:
            return {"ok": False, "error": f"CDP 端口 {port} 不在 1–65535 之内"}

        def action() -> Dict[str, Any]:
            browser = self.app.runtime.browser
            if browser.is_attached:
                return {"ok": True, "attached": True, "detail": "已经连接"}
            endpoint = f"http://127.0.0.1:{port or self.app.cdp_port}"
            try:
                browser.set_cdp_endpoint(endpoint)
                browser.ensure_ready()
            except Exception as exc:  # noqa: BLE001
                self.app.api_context.log(f"接管浏览器失败：{exc}", "error")
                return {"ok": False, "error": str(exc)}
            return {"ok": True, "attached": True, "health": self.app.health()}

        return self.app.in_kernel_thread(action, timeout=90)

    def _browser_open(self, url: str) -> Dict[str, Any]:
        url = (url or "").strip()
        # 挡在内核线程之外：这是一次导航目的地的问题，不该占着排队执行的位置才被发现
        if not _open_url_ok(url):
            self.app.api_context.log(f"已拒绝导航到白名单之外的地址：{url[:120]}", "warn")
            return {"ok": False, "error": "只允许打开抖音页面（或内核自己的浏览器视图占位页）"}

        def action() -> Dict[str, Any]:
            browser = self.app.runtime.browser
            if not getattr(browser, "page", None):
                return {"ok": False, "error": "浏览器尚未连接，请先点「接管浏览器」"}
            try:
                browser.goto(url, wait_keyword="", timeout=15)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}
            return {"ok": True, "url": browser.current_url()}

        return self.app.in_kernel_thread(action, timeout=45)

    def _browser_init(self) -> Dict[str, Any]:
        def action() -> Dict[str, Any]:
            try:
                self.app.runtime.browser.ensure_ready()
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}
            return {"ok": True, "health": self.app.health()}

        return self.app.in_kernel_thread(action, timeout=90)

    # ---- SSE ----

    def _stream_events(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        # EventSource 走的是严格 CORS：跨源时没有这个头，浏览器直接拒掉整条流，
        # 界面表现为"日志一片空白、其它都正常"（开发态就是跨源的那一方）。
        for key, value in self._cors_headers().items():
            self.send_header(key, value)
        self.end_headers()

        queue_ = self.app.bus.subscribe()
        last = 0
        try:
            while True:
                try:
                    event = queue_.get(timeout=SSE_PING_INTERVAL)
                except Exception:  # queue.Empty
                    self._write_raw(": ping\n\n")
                    continue
                if int(event.get("id", 0)) <= last:
                    continue
                last = int(event["id"])
                self._write_event(event)
                if event.get("kind") == "bye":
                    break
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass  # 客户端正常离开（刷新界面、关窗口），每一次重连都会走这里一遍
        except OSError as exc:
            # 剩下的 OSError 里最常见的是写出超时。原来 socket.timeout 会一路冒到
            # handle_one_request，被记成一句「Request timed out」—— 现象是 stderr 里
            # 莫名其妙出现超时，其实只是一个不再读的客户端，这里把它说清楚。
            self.app.bus.publish(
                "log", message=f"事件流写出超时，已断开：{exc}", level="warn")
        finally:
            self.app.bus.unsubscribe(queue_)

    def _write_event(self, event: Dict[str, Any]) -> None:
        self._write_raw(f"id: {event.get('id')}\n"
                        f"event: {event.get('kind', 'message')}\n"
                        f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n")

    def _write_raw(self, text: str) -> None:
        """直接写一条 SSE 帧。异常一律往上抛，由 `_stream_events` 分辨
        「正常离开」与「写出超时」—— 这里吞掉就分不出这两种了。
        """
        self.wfile.write(text.encode("utf-8"))
        self.wfile.flush()
