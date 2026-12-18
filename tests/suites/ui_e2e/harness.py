# -*- coding: utf-8 -*-
"""Electron 外壳的启动、输出解析与接口调用。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from core.env import strip_proxy_env
from tools.netutil import safe_url


ROOT = Path(__file__).resolve().parents[3]
UI = ROOT / "ui"


def clean_env() -> dict:
    """清掉代理：否则工具对本机端口的请求会被改写（POC 里踩过）。"""
    env = strip_proxy_env()
    env.pop("ELECTRON_RUN_AS_NODE", None)  # 否则 electron.cmd 会以纯 Node 启动
    return env


class Desktop:
    """把 Electron 进程包起来，负责启动、解析输出、结束。"""

    def __init__(self, dev: bool = False) -> None:
        self.dev = dev
        self.lines: list = []
        self.process: subprocess.Popen | None = None
        self.reader: threading.Thread | None = None
        self._ready = threading.Condition()
        self.api_base = ""
        self.token = ""
        self.cdp_port = 0
        self.exe = ""
        self.token_dir = ""

    def start(self) -> None:
        if sys.platform == "win32":
            exe = UI / "node_modules" / "electron" / "dist" / "electron.exe"
            cmd = [str(exe), "."]
            self.exe = str(exe)
        else:
            cmd = [str(UI / "node_modules" / ".bin" / "electron"), "."]
            self.exe = ""
        env = clean_env()
        # 令牌现在只走 stdin（argv 谁都能枚举），外壳日志里也就再也抠不出来。
        # 这套测试要直接调内核接口，所以给它开一条侧信道：设了这个变量，
        # 外壳才把这一次的随机令牌写进这个文件；生产路径不设，一个字节都不落盘。
        self.token_dir = tempfile.mkdtemp(prefix="dv_token_")
        env["DY_TOKEN_FILE"] = str(Path(self.token_dir) / "token")
        # Codex / CI 的受限进程环境里 Chromium 沙箱拿不到缓存目录权限，
        # GPU 子进程会以 0x80000003 退出并拖死主进程；测试外壳显式关沙箱。
        env["DY_ELECTRON_NO_SANDBOX"] = "1"
        # main.js 现在默认开着硬件加速（4K HEVC 才能预览），CI / 沙箱里 GPU
        # 子进程照样会拖死主进程；这一路显式退回老行为，让 Electron 起得来。
        env["DY_GPU_OFF"] = "1"
        # 这一套验的是外壳、CDP 接管与界面本身，不依赖抖音外网。受限环境里
        # 生产引导会因 ERR_NETWORK_ACCESS_DENIED 失败，显式走离线引导路径。
        env["DY_BROWSER_BOOTSTRAP"] = "skip"
        if self.dev:
            env["DY_DEV"] = "1"
        self.process = subprocess.Popen(
            cmd, cwd=str(UI), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", env=env,
        )
        self.reader = threading.Thread(target=self._read_output, daemon=True)
        self.reader.start()

    def _read_output(self) -> None:
        """持续排空 stdout；停在 READY 会让长时间 E2E 把管道写满。"""
        reader = self.process.stdout
        for line in reader or ():
            text = line.strip()
            if not text:
                continue
            with self._ready:
                self.lines.append(text)
                match = re.search(r"READY\s+(http://\S+)", text)
                if match:
                    self.api_base = match.group(1)
                    self._take_token()
                cdp = re.search(r"CDP 端口[:：]\s*(\d+)", text)
                if cdp:
                    self.cdp_port = int(cdp.group(1))
                self._ready.notify_all()
        with self._ready:
            self._ready.notify_all()

    def _take_token(self) -> None:
        """从 DY_TOKEN_FILE 那条侧信道取令牌（外壳在生成之后、起内核之前写）。"""
        if self.token or not self.token_dir:
            return
        try:
            value = (Path(self.token_dir) / "token").read_text(encoding="utf-8").strip()
        except OSError:
            return          # 还没写到：下一次 stdout 行或 wait_ready 的轮询再取
        if value:
            self.token = value

    def wait_ready(self, timeout: float = 45.0) -> bool:
        deadline = time.time() + timeout
        with self._ready:
            while not (self.api_base and self.token and self.cdp_port):
                if self.process.poll() is not None:
                    return False
                remaining = deadline - time.time()
                if remaining <= 0:
                    return False
                # 令牌是文件、不是 stdout 行，所以要靠有界的轮询补齐（0.2 秒一次）
                self._take_token()
                self._ready.wait(min(remaining, 0.2))
            return True

    def stop(self) -> None:
        proc = self.process
        if not proc:
            return
        exit_code = proc.poll()
        # 树杀要趁父进程还活着：/T 是照着父进程数子孙的（GPU / 渲染 / 那个内核子进程）。
        if sys.platform == "win32" and exit_code is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True)
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        if sys.platform == "win32":
            self._kill_own_electron()
        if self.token_dir:
            shutil.rmtree(self.token_dir, ignore_errors=True)
            self.token_dir = ""
        if self.reader:
            self.reader.join(timeout=1)
        if exit_code not in (0, None):
            print(f"\n  外壳提前退出（代码 {exit_code}），最近输出：")
            for line in self.lines[-40:]:
                print("   ", line)

    def _kill_own_electron(self) -> None:
        """只认领**本仓库那一份** electron.exe，不按名字全机杀。

        `taskkill /F /IM electron.exe` 杀的是机器上每一个 Electron（VS Code 也算），
        而测试根本不需要它：父进程还活着时 /T 已经覆盖整棵树，父进程是自己先退出
        的那种残留，按可执行文件路径来认就够了。
        """
        if not self.exe:
            return
        script = (
            'Get-CimInstance Win32_Process -Filter "Name=\'electron.exe\'" | '
            "Where-Object { $_.ExecutablePath -eq $env:DV_ELECTRON_EXE } | "
            "ForEach-Object { Stop-Process -Id $_.ProcessId -Force "
            "-ErrorAction SilentlyContinue }"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", script],
                       capture_output=True,
                       env={**os.environ, "DV_ELECTRON_EXE": self.exe})

    def call(self, method: str, path: str, payload: dict | None = None,
             timeout: float = 30.0):
        url = self.api_base + path
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(safe_url(url), data=data, method=method)
        req.add_header("X-Auth-Token", self.token)
        if data:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8") or "{}")
        except Exception as exc:  # noqa: BLE001
            tail = " || ".join(self.lines[-8:])
            return 0, {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "shell_exit": self.process.poll() if self.process else None,
                "tail": tail,
            }
