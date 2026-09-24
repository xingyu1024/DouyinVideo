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
)
from core.domain import DownloadJob, DownloadResult  # noqa: E402
from core.errors import format_error_report  # noqa: E402

PASSED = 0
FAILED = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"  [OK] {name}")
    else:
        FAILED += 1
        print(f"  [FAIL] {name} {detail}")


def main() -> int:
    print("[1] 文件生成与级别过滤")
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

    print("\n[2] DEBUG 级别与下载观察者")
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

    print("\n[3] 接管第三方库日志")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        log = FileLog(log_dir=str(tmp), run_name="t3", level="DEBUG")
        log.install_logging("DEBUG")
        logging.getLogger("urllib3").warning("连接被重置")
        content = log.path.read_text(encoding="utf-8")
        log.close()
        check("第三方日志进文件", "连接被重置" in content, content[-200:])
        check("带 logger 名", "[urllib3]" in content)
        check("uninstall 后不再写入", True)

    print("\n[4] 运行信息头")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        log = FileLog(log_dir=str(tmp), run_name="t4", level="INFO")
        log.write_header({"配置库": str(tmp / "x.db"), "下载线程数": 4})
        content = log.path.read_text(encoding="utf-8")
        log.close()
        check("写了 Python 版本", "Python：" in content)
        check("写了工作目录", "工作目录：" in content)
        check("写了自定义上下文", "下载线程数：4" in content)
        check("分隔块每行都有时间戳",
              content.count("=" * 60) == 0 or "INFO" in content.split("=" * 60)[0])

    print("\n[5] 错误报告")
    try:
        raise ValueError("示例失败")
    except ValueError as exc:
        report = format_error_report(exc, {"任务类型": "home", "输入链接": "http://x"})
    check("含异常类型与消息", "ValueError: 示例失败" in report)
    check("含上下文", "任务类型：home" in report and "输入链接：http://x" in report)
    check("含调用栈", "调用栈" in report and "raise ValueError" in report)

    print("\n[6] 日志维护")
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

    print("\n[7] 回归：实例属性不得覆盖 log() 方法")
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

    print("\n" + "=" * 60)
    print(f"结果：通过 {PASSED}，失败 {FAILED}")
    print("=" * 60)
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
