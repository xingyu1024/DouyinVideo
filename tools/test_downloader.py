# -*- coding: utf-8 -*-
"""
多线程下载池测试：起一个本地 HTTP 服务，真实下载，验证并发数、跳过、取消、重试。

运行：.venv/Scripts/python.exe tools/test_downloader.py
"""

from __future__ import annotations

import functools
import http.server
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.fetcher import RequestsFetcher  # noqa: E402
from core.cancel import CancelledError, CancellationToken  # noqa: E402
from core.domain import DownloadJob  # noqa: E402
from core.downloader import DownloadPool, PoolConfig  # noqa: E402
from core.ports import DownloadObserver, NullContext  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

from tools.testkit import check, section, summary  # noqa: E402


class PeakObserver(DownloadObserver):
    """记录并发峰值：on_start 加一，on_finish 减一。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.starts = 0
        self.slots: set = set()

    def on_start(self, slot, job, total) -> None:
        with self._lock:
            self.active += 1
            self.starts += 1
            self.slots.add(slot)
            self.peak = max(self.peak, self.active)

    def on_progress(self, slot, delta) -> None:
        pass

    def on_finish(self, slot, result) -> None:
        with self._lock:
            self.active -= 1


class SlowHandler(http.server.SimpleHTTPRequestHandler):
    """带延迟的静态文件服务，让并发可被观测到。

    并发峰值在**服务端**统计，而不是只看下载观察者的 on_start：延迟发生在响应头
    之前，几个线程几乎同时被唤醒、又几乎同时把 50KB 读完，谁先谁后全看 GIL 调度
    ——观察者的 on_start 偶尔只记到 1（实测），那是观察点太靠后，不是真串行。
    """

    _lock = threading.Lock()
    _active = 0
    _peak = 0

    @classmethod
    def reset_peak(cls) -> None:
        with cls._lock:
            cls._active = 0
            cls._peak = 0

    @classmethod
    def peak(cls) -> int:
        with cls._lock:
            return cls._peak

    def do_GET(self) -> None:
        cls = type(self)
        with cls._lock:
            cls._active += 1
            cls._peak = max(cls._peak, cls._active)
        try:
            if "guard_html" in self.path:
                # 冒充风控/登录页：状态 200、类型 text/html、体积过得了
                # min_file_size。下载器必须判失败，不能把这一页写成 .mp4。
                body = b"<html><body>" + b"x" * 40000 + b"</body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if "truncated" in self.path:
                # 声明 50 KB、只发 10 KB 就断开：模拟 CDN 中途截断。
                # 以前它会被写成"完整的" .mp4 并原子改名成功，然后 skip_existing
                # 让这条残缺文件永远不重下（D142）。
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(50000))
                self.end_headers()
                self.wfile.write(b"t" * 10000)
                self.wfile.flush()
                self.close_connection = True
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return
            if "chunked_truncated" in self.path:
                # 没有 Content-Length，靠 chunked 收尾；中途断掉 → requests 抛
                # ChunkedEncodingError。这条守的是"两道闸里至少有一道响"。
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.wfile.write(b"1000\r\n" + b"c" * 0x1000 + b"\r\n")
                self.wfile.flush()
                self.close_connection = True
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return
            if "slow" in self.path:
                time.sleep(0.4)
            super().do_GET()
        finally:
            with cls._lock:
                cls._active -= 1

    def do_HEAD(self) -> None:
        super().do_HEAD()

    def log_message(self, *args) -> None:  # 静音
        pass


def start_server(root: Path):
    handler = functools.partial(SlowHandler, directory=str(root))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_port}"


class StatsSpy(NullContext):
    """记下每一次 stats() 推送 —— 在途推送的口径要靠它验。"""

    def __init__(self) -> None:
        self.pushes: list = []

    def stats(self, **values) -> None:
        self.pushes.append(values)


def make_jobs(base_url: str, dest_dir: str, count: int = 10, slow: bool = True,
              size: int = 50000) -> List[DownloadJob]:
    jobs = []
    for i in range(count):
        name = f"file_{i:03d}.bin"
        jobs.append(
            DownloadJob(
                url=f"{base_url}/{'slow/' if slow else ''}{name}",
                dest=os.path.join(dest_dir, name),
                kind="video",
                title=name,
                min_size=1024,
            )
        )
    return jobs


def main() -> int:
    workspace = Path(tempfile.mkdtemp(prefix="dltest_"))
    source = workspace / "www"
    (source / "slow").mkdir(parents=True)
    dest = workspace / "out"
    dest.mkdir()

    for i in range(10):
        data = b"x" * 50000
        (source / f"file_{i:03d}.bin").write_bytes(data)
        (source / "slow" / f"file_{i:03d}.bin").write_bytes(data)

    # 假 mp4：只在文件头放一个 sample entry 的 fourcc，够 sniff_video_codec 认。
    (source / "bvc2_sample.mp4").write_bytes(
        b"\x00\x00\x00\x20ftypisom" + b"\x00" * 48 + b"bvc2" + b"\x00" * 5000)
    (source / "hvc1_sample.mp4").write_bytes(
        b"\x00\x00\x00\x20ftypisom" + b"\x00" * 48 + b"hvc1" + b"\x00" * 5000)

    httpd, base_url = start_server(source)
    print(f"本地测试服务：{base_url}\n")

    try:
        # 1. 并发下载
        section("[1] 并发下载 10 个文件（workers=4）")
        observer = PeakObserver()
        fetcher = RequestsFetcher(timeout=20, retries=1, chunk_size=8192,
                                  skip_existing=True)
        pool = DownloadPool(fetcher, NullContext(),
                            PoolConfig(workers=4, timeout=20, retries=1),
                            observer)
        jobs = make_jobs(base_url, str(dest))
        SlowHandler.reset_peak()
        started = time.time()
        results = pool.run(jobs)
        elapsed = time.time() - started
        ok_count = sum(1 for r in results if r.ok)
        check("全部下载成功", ok_count == 10, f"实际 {ok_count}")
        check("文件确实落盘", len(list(dest.glob('*.bin'))) == 10)
        # 并行与否看服务端同时在处理的请求数，不看观察者回调的先后（见 SlowHandler）
        check("服务端并发峰值 > 1（确实并行）", SlowHandler.peak() > 1,
              f"峰值 {SlowHandler.peak()}")
        check("并发峰值 <= 线程数 4", observer.peak <= 4, f"峰值 {observer.peak}")
        check("槽位复用（未超过 4 个）", len(observer.slots) <= 4,
              f"用到槽位 {sorted(observer.slots)}")
        check(f"并发耗时应明显短于串行（实测 {elapsed:.2f}s）", elapsed < 3.0)
        check("统计正确", pool.stats.success == 10 and pool.stats.failed == 0,
              str(pool.stats.as_dict()))
        pool.shutdown()

        # 2. 跳过已存在
        section("[2] 重复下载同一批（skip_existing）")
        pool2 = DownloadPool(RequestsFetcher(retries=0), NullContext(),
                             PoolConfig(workers=4), PeakObserver())
        results2 = pool2.run(make_jobs(base_url, str(dest)))
        skipped = sum(1 for r in results2 if r.skipped)
        check("全部跳过", skipped == 10, f"实际跳过 {skipped}")
        check("统计记为 skipped", pool2.stats.skipped == 10, str(pool2.stats.as_dict()))
        pool2.shutdown()

        # 2b. 画质升级：同名文件已存在，带 overwrite 的任务要绕过"存在即跳过"重下覆盖
        section("[2b] overwrite 绕过文件层跳过（画质升级）")
        base_job = make_jobs(base_url, str(dest), count=1)[0]
        check("前置：同名旧文件确实存在",
              os.path.exists(base_job.dest) and os.path.getsize(base_job.dest) > 0,
              base_job.dest)
        pool2b = DownloadPool(RequestsFetcher(retries=0), NullContext(),
                              PoolConfig(workers=1), PeakObserver())
        plain = pool2b.run([make_jobs(base_url, str(dest), count=1)[0]])
        check("同名普通任务仍被跳过（对照）",
              bool(plain) and plain[0].skipped, str([r.status for r in plain]))
        pool2b.shutdown()

        over_job = make_jobs(base_url, str(dest), count=1)[0]
        over_job.overwrite = True
        pool2c = DownloadPool(RequestsFetcher(retries=0), NullContext(),
                              PoolConfig(workers=1), PeakObserver())
        up = pool2c.run([over_job])
        check("overwrite 任务不被跳过、重下成功",
              bool(up) and up[0].ok and not up[0].skipped, str([r.status for r in up]))
        check("覆盖后没留下 .part 临时文件",
              not os.path.exists(over_job.dest + ".part"), over_job.dest + ".part")
        pool2c.shutdown()

        # 3. 取消
        section("[3] 取消令牌")
        token = CancellationToken()
        pool3 = DownloadPool(RequestsFetcher(retries=0), NullContext(),
                             PoolConfig(workers=2), PeakObserver(), token)
        futures = pool3.submit_many(make_jobs(base_url, str(dest / "cancel"), slow=False))
        token.cancel("测试取消")
        results3 = pool3.wait()
        cancelled = sum(1 for r in results3 if "取消" in (r.error or ""))
        check("取消后有任务被中止", cancelled > 0, f"取消 {cancelled} / 共 {len(results3)}")
        check("已取消的文件没有落盘",
              not (dest / "cancel").exists() or len(list((dest / "cancel").glob("*.bin"))) < 10,
              f"落盘 {len(list((dest / 'cancel').glob('*.bin')))} 个")
        # 取消不是失败：以前 fetcher 返回 ok=False/"已取消"，池子把它算进 failed，
        # 于是点一次停止就刷一串红色「下载失败：已取消」，失败计数还写进任务历史。
        check("取消不计入失败、也不计入文件总数（总数仍等于成功+失败+跳过）",
              pool3.stats.failed == 0 and pool3.stats.cancelled > 0
              and pool3.stats.total == (pool3.stats.success + pool3.stats.failed
                                        + pool3.stats.skipped),
              str(pool3.stats.as_dict()))
        check("取消的结果带 cancelled 标记",
              all(r.cancelled for r in results3 if "取消" in (r.error or "")),
              str([r.status for r in results3]))
        pool3.shutdown()

        # 4. 失败与重试
        section("[4] 404 地址应记为失败")
        pool4 = DownloadPool(RequestsFetcher(timeout=10, retries=0), NullContext(),
                             PoolConfig(workers=2, retries=0), PeakObserver())
        bad = [DownloadJob(url=f"{base_url}/not_exists.bin",
                           dest=str(dest / "bad.bin"), title="bad.bin")]
        results4 = pool4.run(bad)
        check("返回失败结果", results4 and not results4[0].ok and not results4[0].skipped)
        check("失败原因非空", bool(results4[0].error), results4[0].error)
        check("失败计数 +1", pool4.stats.failed == 1, str(pool4.stats.as_dict()))
        pool4.shutdown()

        # 4b. 风控/登录页：状态 200、类型 text/html、体积过得了 min_file_size。
        # 必须判失败 —— 以前只记一条 warn 就放行，整页 HTML 被写成 .mp4 并记为
        # 成功，skip_existing 还让它永远不会重下。
        section("[4b] 风控页不能被当成媒体文件存下来")
        pool4b = DownloadPool(RequestsFetcher(timeout=10, retries=0), NullContext(),
                              PoolConfig(workers=1, retries=0), PeakObserver())
        risk_dest = dest / "risk.bin"
        risk = [DownloadJob(url=f"{base_url}/guard_html.bin", dest=str(risk_dest),
                            title="risk.bin", kind="video", min_size=1024)]
        results4b = pool4b.run(risk)
        check("HTML 响应判为失败", bool(results4b) and not results4b[0].ok,
              str(results4b[:1]))
        check("失败原因点明是 HTML 页面",
              "HTML" in (results4b[0].error or ""), results4b[0].error)
        check("风控页没有被写成媒体文件", not risk_dest.exists())
        pool4b.shutdown()

        # 4c. ByteVC2：抖音会给部分作品只发这种流，Chromium 没有解码器 ——
        #     容器读得完、尺寸也对、不报错，用户只听到声音。存下来还会被
        #     skip_existing 永久保活，所以必须在落盘那一刻判掉。
        section("[4c] ByteVC2 流下完了也必须判失败")
        pool4c = DownloadPool(RequestsFetcher(timeout=10, retries=0), NullContext(),
                              PoolConfig(workers=1, retries=0), PeakObserver())
        bv_dest = dest / "bvc2.mp4"
        bv = [DownloadJob(url=f"{base_url}/bvc2_sample.mp4", dest=str(bv_dest),
                          title="bvc2.mp4", kind="video", min_size=1024)]
        results4c = pool4c.run(bv)
        check("bvc2 判失败（不是「下好了」）",
              bool(results4c) and not results4c[0].ok, str(results4c[:1]))
        check("失败原因点明编码解不了",
              "bvc2" in (results4c[0].error or "")
              and "解不了" in (results4c[0].error or ""), results4c[0].error)
        check("不留下解不了的文件（否则会被 skip_existing 保活）",
              not bv_dest.exists())
        # 反向：正常编码照常成功 —— 否则"一律失败"也能让上面三条全绿
        ok_dest = dest / "hvc1.mp4"
        results4d = pool4c.run([DownloadJob(url=f"{base_url}/hvc1_sample.mp4",
                                            dest=str(ok_dest), title="hvc1.mp4",
                                            kind="video", min_size=1024)])
        check("HEVC 文件照常下完（反向）",
              bool(results4d) and results4d[0].ok and ok_dest.exists(),
              str(results4d[:1]))
        pool4c.shutdown()

        # 4d. 截断的响应不能被记成"下好了"（D142）：声明 50 KB、实际只来了
        #     10 KB。以前 .part 会原子改名成功 —— 文件在、记录成功，尾巴没了，
        #     而 skip_existing 让这条残缺文件永远不重下。
        section("[4d] 传输截断必须判失败（不能被 skip_existing 永久保活）")
        pool4e = DownloadPool(RequestsFetcher(timeout=10, retries=0), NullContext(),
                              PoolConfig(workers=1, retries=0), PeakObserver())
        tr_dest = dest / "truncated.mp4"
        tr = [DownloadJob(url=f"{base_url}/truncated.mp4", dest=str(tr_dest),
                          title="truncated.mp4", kind="video", min_size=1024)]
        results4e = pool4e.run(tr)
        check("声明长度没读满 → 判失败", bool(results4e) and not results4e[0].ok,
              str(results4e[:1]))
        check("失败原因点明是截断（不是笼统的网络错误）",
              "截断" in (results4e[0].error or ""), results4e[0].error)
        check("没留下半截文件、也没留下 .part",
              not tr_dest.exists() and not (dest / "truncated.mp4.part").exists())
        pool4e.shutdown()

        # 4e. 没有 Content-Length 的分块响应被截断：requests 自己抛
        #     ChunkedEncodingError。这一条守的是"两道闸至少响一道"，免得有人
        #     觉得 4d 那道 content-length 闸可以删。
        section("[4e] 分块响应截断同样判失败")
        pool4f = DownloadPool(RequestsFetcher(timeout=10, retries=0), NullContext(),
                              PoolConfig(workers=1, retries=0), PeakObserver())
        ck_dest = dest / "chunked_truncated.mp4"
        ck = [DownloadJob(url=f"{base_url}/chunked_truncated.mp4", dest=str(ck_dest),
                          title="chunked_truncated.mp4", kind="video", min_size=1024)]
        results4f = pool4f.run(ck)
        check("分块截断判失败", bool(results4f) and not results4f[0].ok,
              str(results4f[:1]))
        check("分块截断不留文件", not ck_dest.exists())
        pool4f.shutdown()

        # 5. 过小文件视为异常
        section("[5] 小于阈值视为异常文件")
        pool5 = DownloadPool(RequestsFetcher(timeout=10, retries=0), NullContext(),
                             PoolConfig(workers=1, retries=0), PeakObserver())
        tiny = [DownloadJob(url=f"{base_url}/file_000.bin", dest=str(dest / "tiny.bin"),
                            title="tiny.bin", min_size=10 * 1024 * 1024)]
        results5 = pool5.run(tiny)
        check("判定为失败", results5 and not results5[0].ok)
        check("提示文件异常", "文件异常" in (results5[0].error or ""), results5[0].error)
        check("未留下 .part 残留", not (dest / "tiny.bin.part").exists())
        pool5.shutdown()

        # 6. 配置来自数据库设置
        section("[6] PoolConfig 从设置读取")
        settings: Dict[str, object] = {
            "thread_count": 8,
            "request_timeout": 30,
            "retry_count": 2,
            "chunk_size_kb": 128,
            "min_file_size_kb": 2,
            "skip_existing": 1,
        }
        cfg = PoolConfig.from_settings(settings)
        check("线程数 = 8", cfg.workers == 8, str(cfg.workers))
        check("超时 = 30", cfg.timeout == 30)
        check("分块 = 128KB", cfg.chunk_size == 128 * 1024)
        check("最小体积 = 2KB", cfg.min_file_size == 2 * 1024)
        check("跳过已存在 = True", cfg.skip_existing is True)
        cfg2 = PoolConfig.from_settings({"thread_count": 999})
        check("线程数上限 32", cfg2.workers == 32, str(cfg2.workers))

        # 7. 防盗链请求头（曾因缺失 Referer 导致全部 403）
        section("[7] 请求头与备用地址")
        from adapters.fetcher import DEFAULT_HEADERS
        from core.domain import DEFAULT_REFERER

        check("默认头带 Referer", DEFAULT_HEADERS.get("referer") == DEFAULT_REFERER,
              str(DEFAULT_HEADERS.get("referer")))
        check("默认头不再发 authority（HTTP/2 伪头）",
              "authority" not in DEFAULT_HEADERS, str(list(DEFAULT_HEADERS)))
        check("不再伪装成页面导航（sec-fetch-dest: document）",
              DEFAULT_HEADERS.get("sec-fetch-dest") != "document")

        job = DownloadJob(url="https://a/1.mp4", dest="1.mp4",
                          urls=["https://a/1.mp4", "https://b/1.mp4", "https://c/1.mp4"])
        check("第 1 次用首选地址", job.url_for_attempt(0) == "https://a/1.mp4")
        check("第 2 次换备用节点", job.url_for_attempt(1) == "https://b/1.mp4")
        check("第 3 次继续换", job.url_for_attempt(2) == "https://c/1.mp4")
        check("超出后循环回第一个", job.url_for_attempt(3) == "https://a/1.mp4")
        single = DownloadJob(url="https://only/1.mp4", dest="1.mp4")
        check("无备用地址时始终用唯一地址",
              single.url_for_attempt(5) == "https://only/1.mp4")

        # 8. 架构边界：核心层零外部依赖
        section("[8] 架构边界")
        import ast
        import pathlib

        # core/ 只允许依赖标准库（以及 core 内部模块）。外部库必须留在适配器层，
        # 需要时用函数内延迟 import（如 core/url_parser.py 里的 requests），
        # 因此这里只查**模块顶层**的 import：函数内的延迟 import 不算违规。
        forbidden_roots = {"adapters", "app", "playwright", "requests", "rich", "selenium"}
        top_violations: List[str] = []
        lazy_imports: List[str] = []
        for path in pathlib.Path(ROOT / "core").rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in tree.body:  # 只看模块顶层
                if isinstance(node, ast.Import):
                    names = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [(node.module or "").split(".")[0]]
                else:
                    continue
                for name in names:
                    if name in forbidden_roots:
                        top_violations.append(f"{path.name}: {name}")
            # 记录（不判违规）函数内的延迟 import，方便日后 review
            top_nodes = set(id(n) for n in tree.body)
            for sub in ast.walk(tree):
                if id(sub) in top_nodes:
                    continue
                if isinstance(sub, ast.Import):
                    lazy_imports.extend(
                        a.name.split(".")[0] for a in sub.names
                        if a.name.split(".")[0] in forbidden_roots
                    )
                elif isinstance(sub, ast.ImportFrom):
                    root = (sub.module or "").split(".")[0]
                    if root in forbidden_roots:
                        lazy_imports.append(root)
        check("core/ 顶层不 import adapters/app/外部库", not top_violations,
              str(top_violations))
        print(f"  （core/ 内的延迟 import：{sorted(set(lazy_imports)) or '无'}）")

        # 9. 导航容错：抖音短链是页面内 JS 跳转，Playwright 会把它报成
        #    「被另一个导航打断」。这条回归锁住的是：这种情况不能再让
        #    「接管浏览器」整体失败（真机上被 init_url 里的一条短链搞挂过）。
        section("[9] 导航容错")
        from adapters.browser import (  # noqa: E402
            PlaywrightBrowser, PlaywrightError, PlaywrightTimeoutError,
        )

        class FakePage:
            def __init__(self, error=None) -> None:
                self.url = "about:blank"
                self._error = error
                self.calls: List[dict] = []

            def goto(self, url, **kwargs):
                self.calls.append({"url": url, **kwargs})
                if self._error:
                    raise self._error
                self.url = url

        class LogCtx:
            def __init__(self) -> None:
                self.lines: List[tuple] = []

            def log(self, message, level="info"):
                self.lines.append((level, message))

            def state(self, *_a, **_kw):
                pass

        browser = PlaywrightBrowser(context=LogCtx())
        browser.page = FakePage()
        browser._safe_goto("https://www.douyin.com/user/self")
        check("正常地址能打开", browser.page.url == "https://www.douyin.com/user/self")
        check("用 domcontentloaded 等（不等 load 就不容易被跳转打断）",
              browser.page.calls[0].get("wait_until") == "domcontentloaded",
              str(browser.page.calls[0]))

        interrupted = PlaywrightError(
            'Page.goto: Navigation to "https://v.douyin.com/x/" is interrupted by '
            'another navigation to "https://www.douyin.com/user/self"'
        )
        browser.page = FakePage(interrupted)
        survived = True
        try:
            browser._safe_goto("https://v.douyin.com/x/")
        except Exception:  # noqa: BLE001
            survived = False
        check("短链跳转打断被容忍，不再抛出", survived)
        check("并且留下了警告日志",
              any(level == "warn" for level, _ in browser.ctx.lines),
              str(browser.ctx.lines))

        browser.page = FakePage(PlaywrightTimeoutError("Timeout 30000ms exceeded"))
        survived = True
        try:
            browser._safe_goto("https://slow.example/")
        except Exception:  # noqa: BLE001
            survived = False
        check("导航超时不再中断整个流程", survived)

        browser.page = FakePage(PlaywrightError("net::ERR_NAME_NOT_RESOLVED"))
        raised = False
        try:
            browser._safe_goto("https://nope.invalid/")
        except PlaywrightError:
            raised = True
        check("其它类型的导航错误照旧抛出（不掩盖真故障）", raised)

        # 10. 下载池空闲态与接口重试的取消
        section("[10] 池子空闲态与接口重试可取消")
        idle_pool = DownloadPool(RequestsFetcher(retries=0), NullContext(),
                                 PoolConfig(workers=2), PeakObserver())
        # 重建下载池前要问这一句：池子非空时换池会把在途结果记进被丢弃的 stats
        check("新建的池子是空闲的", idle_pool.busy is False)
        # 不取消令牌，靠服务端延迟让任务留在在途状态
        idle_pool.submit_many(make_jobs(base_url, str(dest / "busy")))
        busy_now = idle_pool.busy
        idle_pool.wait()          # 收尾，并清掉已完成的 future
        check("提交后在途任务让它变成非空闲", busy_now is True, str(busy_now))
        check("wait() 收尾后又回到空闲", idle_pool.busy is False)
        idle_pool.shutdown()

        # fetch_json 的退避等待必须可取消：合集分页连着失败要等 5/15/25 秒，
        # 点了停止不能还让人干等（过去用的是裸 time.sleep）。
        cancelled_token = CancellationToken()
        cancelled_token.cancel("测试取消")
        raised_cancel = False
        started_wait = time.time()
        try:
            RequestsFetcher(retries=2).fetch_json(
                f"{base_url}/not_exists.json", token=cancelled_token
            )
        except CancelledError:
            raised_cancel = True
        except Exception as exc:  # noqa: BLE001 - 其它异常说明没走取消分支
            print(f"     意外异常：{exc}")
        check("已取消的 token 让 fetch_json 立刻抛 CancelledError", raised_cancel)
        check("且不是等满退避才返回（< 2 秒）", time.time() - started_wait < 2.0,
              f"{time.time() - started_wait:.2f}s")

        # 4xx（403 频控 / cookie 失效这类）不该陪着重试白等 5/15/25 秒：
        # 这个请求再发一次也是同样结果。5xx 与网络异常才走退避（原有行为）。
        section("[11] 接口 4xx 不重试")
        started_wait = time.time()
        raised_404 = False
        try:
            RequestsFetcher(retries=2).fetch_json(f"{base_url}/not_exists.json")
        except RuntimeError as exc:
            raised_404 = "HTTP 404" in str(exc)
        except Exception as exc:  # noqa: BLE001 - 其它异常说明没走到这条分支
            print(f"     意外异常：{exc}")
        check("404 直接报真实状态码", raised_404, f"耗时 {time.time() - started_wait:.2f}s")
        check("4xx 不等退避（< 2 秒）", time.time() - started_wait < 2.0,
              f"{time.time() - started_wait:.2f}s")

        # 12. 在途推送的口径。pool.stats 跨任务累计，而界面那一栏写的是「本次统计」：
        #     以前直接推累计值，跑第二批时屏上显示的是这台机器一共下过多少。
        section("[12] 在途 stats 推本次差值")
        spy = StatsSpy()
        live = DownloadPool(RequestsFetcher(retries=0), spy,
                            PoolConfig(workers=2), PeakObserver())
        live.mark_baseline()
        live.run(make_jobs(base_url, str(dest / "live1"), count=2, slow=False))
        live.mark_baseline()
        spy.pushes.clear()
        live.run(make_jobs(base_url, str(dest / "live2"), count=3, slow=False))
        check("池子的累计值带着上一批（对照用）",
              live.stats.total == 5, str(live.stats.total))
        check("最后一次推送只算这一批", spy.pushes[-1]["total"] == 3,
              str(spy.pushes[-1]))
        # 批与批之间换池（池子空着时改线程数就会换）基线要跟着搬，
        # 不然新池 merge 了累计值却没有基线，在途数字当场跳回全局累计。
        moved = DownloadPool(RequestsFetcher(retries=0), spy,
                             PoolConfig(workers=3), PeakObserver())
        moved.stats.merge(live.stats)
        moved.carry_baseline_from(live)
        check("换池后本次量不跳回累计值", moved.session_stats["total"] == 3,
              str(moved.session_stats))
        live.shutdown()
        moved.shutdown()

    finally:
        httpd.shutdown()
        httpd.server_close()
        shutil.rmtree(workspace, ignore_errors=True)

    return summary()


if __name__ == "__main__":
    sys.exit(main())
