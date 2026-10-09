# -*- coding: utf-8 -*-
"""
日志系统测试：验证日志确实落到磁盘、内容够排查问题、且不会拖垮任务。

覆盖：
- 一次运行生成一个日志文件，同时追加到当天日志
- 级别过滤（INFO 下不写 DEBUG）
- TaskContext / DownloadObserver / Python logging 三类来源都进文件
- 字节级进度按 2 秒节流，不刷屏
- 错误报告带上下文与调用栈
- 日志维护：列出、取最近、按天清理
- 运行信息头照记命令行，但 --token 的值打码（日志明文落盘还给界面读）
- 回归：FileContext 的实例属性不能覆盖 log() 方法

运行：.venv/Scripts/python.exe tools/test_logging.py
"""

from __future__ import annotations

import logging
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.file_log import (  # noqa: E402
    FileContext,
    FileLog,
    FileObserver,
    clean_logs,
    latest_run_log,
    list_logs,
    redact_argv,
)
from core.domain import DownloadJob, DownloadResult  # noqa: E402
from core.errors import format_error_report  # noqa: E402

from tools.testkit import check, section, summary  # noqa: E402


def main() -> int:
    section("[1] 文件生成与级别过滤")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        log = FileLog(log_dir=str(tmp), run_name="t1", level="INFO")
        log.write("普通信息", "INFO")
        log.write("调试细节", "DEBUG")
        log.write("出错啦", "ERROR")
        ctx = FileContext(log)
        ctx.log("来自上下文", "warn")
        ctx.state("collecting", "采集中")
        ctx.progress(2, 5, "清单")
        content = log.path.read_text(encoding="utf-8")
        log.close()

        check("生成了运行日志文件", log.path.exists() and log.path.name.endswith("_t1.log"),
              log.path.name)
        check("也追加了当天日志",
              (tmp / f"{time.strftime('%Y-%m-%d')}.log").exists())
        check(" INFO 已写入", "普通信息" in content)
        check(" ERROR 已写入", "出错啦" in content)
        check("INFO 级别下 DEBUG 被过滤", "调试细节" not in content)
        check("warn 映射成 WARN", "WARN" in content and "来自上下文" in content)
        check("状态与进度都落盘", "状态 → collecting" in content and "进度 2/5" in content)
        check("带时间戳", content[:4].isdigit() and "-" in content[:10], content[:20])

    section("[2] DEBUG 级别与下载观察者")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        log = FileLog(log_dir=str(tmp), run_name="t2", level="DEBUG")
        observer = FileObserver(log)
        job = DownloadJob(url="http://cdn/a.mp4", dest=str(tmp / "a.mp4"),
                          title="a.mp4", kind="video")
        observer.on_start(0, job, 1024)
        observer.on_progress(0, 512)
        observer.on_progress(0, 512)   # 2 秒内，应被节流
        observer.on_finish(0, DownloadResult(job=job, ok=True, size=1024))
        bad = DownloadJob(url="http://cdn/b.mp4", dest=str(tmp / "b.mp4"),
                          title="b.mp4", kind="video")
        observer.on_finish(1, DownloadResult(job=bad, ok=False, error="HTTP 403"))
        content = log.path.read_text(encoding="utf-8")
        log.close()

        check("开始下载有记录", "开始下载 [0] a.mp4" in content)
        check("URL 与保存路径记入 DEBUG", "http://cdn/a.mp4" in content)
        check("下载完成记入", "下载完成 [0]" in content)
        check("失败记 ERROR 并带原因", "下载失败 [1] b.mp4：HTTP 403" in content
              and "ERROR" in content)
        check("重复进度被节流（只记 1 次）",
              content.count("下载中 [0]") == 1, f"记了 {content.count('下载中 [0]')} 次")

    section("[3] 接管第三方库日志")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        log = FileLog(log_dir=str(tmp), run_name="t3", level="DEBUG")
        log.install_logging("DEBUG")
        logging.getLogger("urllib3").warning("连接被重置")
        content = log.path.read_text(encoding="utf-8")
        log.close()
        check("第三方日志进文件", "连接被重置" in content, content[-200:])
        check("带 logger 名", "[urllib3]" in content)
        # close() 里带着 uninstall_logging，这条判的就是"卸载之后标准 logging 真的
        # 不再往这个文件写"。挂一个 NullHandler 只为让 root 有 handler 接住，
        # 否则 lastResort 会把这行写到 stderr，看着像测试自己在报警。
        before = log.path.read_text(encoding="utf-8")
        probe = logging.getLogger("urllib3")
        sink = logging.NullHandler()
        probe.addHandler(sink)
        probe.warning("卸载之后的写入")
        check("uninstall 后不再写入", log.path.read_text(encoding="utf-8") == before,
              "close() 之后仍有内容落盘")
        probe.removeHandler(sink)

    section("[4] 运行信息头")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        log = FileLog(log_dir=str(tmp), run_name="t4", level="INFO")
        # 信息头这行命令行是最容易漏凭据的地方：内核的 --token 是访问令牌，
        # 而日志明文落盘、还会整份回给界面的日志页（/api/logs/<name>）。
        fake = ["python", "app/server.py", "--port", "0",
                "--token", "SECRET-SPACED", "--token=SECRET-EQUAL",
                "--static", "ui/dist"]
        old_argv = sys.argv
        try:
            sys.argv = fake
            log.write_header({"配置库": str(tmp / "x.db"), "下载线程数": 4})
        finally:
            sys.argv = old_argv
        content = log.path.read_text(encoding="utf-8")
        log.close()
        check("写了 Python 版本", "Python：" in content)
        check("写了工作目录", "工作目录：" in content)
        check("写了自定义上下文", "下载线程数：4" in content)
        check("命令行照记（排查要看的是形状，不是令牌值）",
              "--static ui/dist" in content and "--port 0" in content,
              content.splitlines()[3] if len(content.splitlines()) > 3 else content[:120])
        check("--token 的值不落盘（空格形式打码）",
              "SECRET-SPACED" not in content and "--token ***" in content,
              [line for line in content.splitlines() if "命令行" in line])
        check("--token 的值不落盘（等号形式打码）",
              "SECRET-EQUAL" not in content and "--token=***" in content)
        check("打码只动 token，其它参数一个不丢",
              redact_argv(fake) == "python app/server.py --port 0 --token *** "
                                   "--token=*** --static ui/dist",
              redact_argv(fake))
        check("不带 token 的命令行原样",
              redact_argv(["main.py", "home", "--url", "http://x"]) ==
              "main.py home --url http://x")
        check("分隔块每行都有时间戳",
              content.count("=" * 60) == 0 or "INFO" in content.split("=" * 60)[0])

    section("[5] 错误报告")
    try:
        raise ValueError("示例失败")
    except ValueError as exc:
        report = format_error_report(exc, {"任务类型": "home", "输入链接": "http://x"})
    check("含异常类型与消息", "ValueError: 示例失败" in report)
    check("含上下文", "任务类型：home" in report and "输入链接：http://x" in report)
    check("含调用栈", "调用栈" in report and "raise ValueError" in report)

    section("[6] 日志维护")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        old = tmp / "20200101_120000_run.log"
        old.write_text("旧日志", encoding="utf-8")
        import os

        old_time = time.time() - 30 * 86400
        os.utime(old, (old_time, old_time))
        recent = FileLog(log_dir=str(tmp), run_name="t6")
        recent.write("新的")
        recent.close()
        files = list_logs(str(tmp))
        check("能列出日志文件", len(files) >= 2, str([f.name for f in files]))
        check("最新的是刚生成的", latest_run_log(str(tmp)) == recent.path,
              str(latest_run_log(str(tmp))))
        removed = clean_logs(7, str(tmp))
        check("清理了过期日志", removed == 1 and not old.exists(), f"删除了 {removed} 个")
        check("保留了新的", recent.path.exists())

    # 按天汇总是另一类文件（2026-09-25.log），过去不在清理范围内，
    # 于是"设了保留天数"也挡不住它一直涨。
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        import os

        old_daily = tmp / "2020-01-01.log"
        old_daily.write_text("旧的当天汇总", encoding="utf-8")
        fresh_daily = tmp / "2099-01-01.log"
        fresh_daily.write_text("新的当天汇总", encoding="utf-8")
        old_time = time.time() - 30 * 86400
        os.utime(old_daily, (old_time, old_time))
        removed = clean_logs(7, str(tmp))
        check("按天汇总也在清理范围内", not old_daily.exists() and removed == 1,
              f"删除了 {removed} 个")
        check("没到期的按天汇总保留", fresh_daily.exists())
        check("0 天（永久）时一个都不删", clean_logs(0, str(tmp)) == 0)

    section("[7] 回归：实例属性不得覆盖 log() 方法")
    with tempfile.TemporaryDirectory() as raw:
        log = FileLog(log_dir=str(raw), run_name="t7")
        ctx = FileContext(log)
        check("FileContext.log 仍是可调用方法", callable(ctx.log))
        try:
            ctx.log("调用不应报错", "info")
            ok = True
        except TypeError as exc:
            ok = False
            print(f"     {exc}")
        check("log() 调用成功", ok)
        log.close()

    return summary()


if __name__ == "__main__":
    sys.exit(main())
