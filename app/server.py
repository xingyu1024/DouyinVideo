# -*- coding: utf-8 -*-
"""
本地 API 服务入口：Electron 通过这个进程调用 Python 内核。

为什么是 HTTP + SSE，而不是 WebSocket：
- 控制面（启动任务、改配置、改清单）本来就是请求-响应模型，HTTP 足够；
- 数据流（日志、进度）只需要**单向推送**，SSE 是浏览器原生支持的（EventSource），
  不用引入 websockets 依赖，断线还能自动重连。

进程只监听 127.0.0.1，并带一个由 Electron 生成的 token，
避免同一台机器上的其它程序误调用。令牌经 **stdin** 交给内核（`--token-stdin`）：
argv 是同机任何进程都能枚举的（`tasklist /v`、WMI、资源监视器都读得到），
而这份令牌背后是能读明文会话 cookie 的配置库。

    python app/server.py --port 0 --token-stdin --cdp-port 9222 --static ui/dist   # 令牌从标准输入读一行
    python app/server.py --port 0 --token <随机串>                                 # 手工调试
    就绪后向 stdout 打印一行 READY http://127.0.0.1:<port>，供宿主进程解析。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 仅为引导 app.* 可导入

from app.api import ApiApp, ApiServer  # noqa: E402
from app.api.app import DATA_ROOT, _within  # noqa: E402,F401

__all__ = ["ApiApp", "ApiServer", "_within", "DATA_ROOT", "main"]


def _token_from_stdin() -> str:
    """读一行令牌。

    打包态是 `--noconsole` 冻结的 exe，PyInstaller 可能把 `sys.stdin` 置成 None，
    所以退回裸 fd 0 —— 外壳那根管道就在那儿。读不到就回空串，由调用方拒绝启动，
    而不是在这里抛：抛出去的栈对排查没有任何额外信息。
    """
    stream = sys.stdin
    if stream is None:
        try:
            stream = os.fdopen(0, "r", encoding="utf-8", closefd=False)
        except OSError:
            return ""
    try:
        return (stream.readline() or "").strip()
    except (OSError, ValueError):
        return ""


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="抖音下载器 - 本地内核服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0, help="0 表示随机端口")
    parser.add_argument("--token", default="",
                        help="访问令牌（手工调试用；外壳走 --token-stdin，令牌不进 argv）")
    parser.add_argument("--token-stdin", dest="token_stdin", action="store_true",
                        help="从标准输入读一行令牌")
    parser.add_argument("--db", default="", help="配置库路径")
    parser.add_argument("--cdp-port", type=int, default=0,
                        help="Electron 的 remote-debugging-port，用于接管浏览器视图")
    parser.add_argument("--static", default="", help="前端静态资源目录（ui/dist）")
    args = parser.parse_args(argv)

    # 空 token 直接拒绝启动，而不是"起来但没人管"：进程只听 127.0.0.1，同机任何
    # 程序都能连，而接口背后是能读明文会话 cookie 的配置库、改保存目录、起下载
    # 任务。以前 handler 里 `if not token: return True` 把"忘了传"变成了"整个
    # /api 免鉴权"，所以现在两道都收：这里挡住不带 token 的启动，处理器里空
    # token 一律 401。
    token = _token_from_stdin() if args.token_stdin else args.token
    if not token:
        parser.error(
            "必须用 --token 传入访问令牌，或用 --token-stdin 从标准输入读一行"
            "（内核的 /api 全部按它校验）。临时自己起内核调试时可以用 "
            'python -c "import secrets;print(secrets.token_hex(24))" 现生成一个。'
        )

    app = ApiApp(host=args.host, port=args.port, token=token,
                 static_dir=args.static or None, db_path=args.db or None,
                 cdp_port=args.cdp_port)
    server = ApiServer(app)
    server.serve_background()

    # 先把内核真正拉起来再宣告 READY：宿主一看到这行就会加载界面，而界面首屏的
    # /api/bootstrap 要求内核已就绪（未就绪会回 500，界面拿到就静默放弃，首屏成空壳）。
    # 抢在 boot 前打印 READY 是个掷硬币的竞态 —— boot 实测不到 0.1 秒，宿主多半赢，
    # 但机器一忙就会输。Electron 的等待超时是 15 秒，同步 boot 完全来得及。
    app.boot()
    print(f"READY http://{app.host}:{app.port}", flush=True)
    try:
        # 等退出信号：Ctrl+C，或外壳调 /api/system/shutdown 后由 _delayed_shutdown
        # 设起 stop_event。主线程必须醒着走到 finally，收尾才不会被跳过。
        app.stop_event.wait()
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
        server.shutdown()
        try:
            server.server_close()
        except Exception:  # noqa: BLE001 - 已经关掉了就别再报错
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
