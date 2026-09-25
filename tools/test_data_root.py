# -*- coding: utf-8 -*-
"""数据根判定测试：ui/electron/data-root.js（打包设计稿 M2c）。

外壳要在 Electron ready 之前决定"数据写在哪"，并把结论同时喂给
`app.setPath('userData')` 和内核的 `DY_DATA_ROOT`。判定用 **PORTABLE 标记文件**，
不用"exe 目录可写"——NSIS 默认装在 `%LOCALAPPDATA%\\Programs`，那本来就可写，
光看可写性会把安装版判成 portable，卸载时连配置和下载产物一起删。

主进程代码不在 Python 进程里，所以这里按项目惯例用 node 跑被测模块：
每个用例起一次 `node -e`，把返回值 JSON 打回来给 Python 断言。
`decide()` 是纯函数（探测结果当参数注入），所以"只读目录"这一档不必真造一个。

运行：.venv/Scripts/python.exe tools/test_data_root.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "ui" / "electron" / "data-root.js"
MAIN_JS = (ROOT / "ui" / "electron" / "main.js").read_text(encoding="utf-8")

NODE = shutil.which("node") or ""

PASSED = 0
FAILED = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if ok:
        PASSED += 1
        print(f"  [OK]   {name}")
    else:
        FAILED += 1
        print(f"  [FAIL] {name}" + (f" —— {detail}" if detail else ""))


def call(fn: str, arg):
    """调 data-root.js 的导出函数；arg 传 JSON 可序列化的值。"""
    script = (
        "const m=require(process.argv[1]);"
        "const a=JSON.parse(process.argv[3]);"
        'process.stdout.write(JSON.stringify(m[process.argv[2]](a))||"undefined");'
    )
    proc = subprocess.run(
        [NODE, "-e", script, str(MODULE), fn, json.dumps(arg)],
        capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"node 报错：{proc.stderr.strip()[:300]}")
    text = proc.stdout
    return json.loads(text) if text and text != "undefined" else None


def read_export(name: str):
    """读模块导出的常量——M4 的打包脚本要按这两个名字放文件。"""
    script = ("const m=require(process.argv[1]);"
              "process.stdout.write(JSON.stringify(m[process.argv[2]]));")
    proc = subprocess.run([NODE, "-e", script, str(MODULE), name],
                          capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"node 报错：{proc.stderr.strip()[:300]}")
    return json.loads(proc.stdout)


def touch_marker(exe_dir: Path) -> Path:
    marker = exe_dir / "PORTABLE"
    marker.write_text("", encoding="utf-8")
    return marker


# ============================================================ 判定四走法


def test_decide_branches():
    print("\n【1】decide()：四种走法各归各位")
    exe = r"D:\App"
    user = r"C:\Users\x\AppData\Roaming\DouyinVideo"

    dev = call("decide", {"isPackaged": False, "exeDir": exe, "userDataDir": user})
    check("开发态不注入（交回内核按仓库根）", dev["root"] == "", str(dev))
    check("开发态标 source=dev", dev["source"] == "dev", str(dev))
    check("开发态不算 warn（不是异常）", not dev.get("warn"))

    installed = call("decide", {"isPackaged": True, "exeDir": exe,
                                "userDataDir": user, "marker": False, "writable": True})
    check("无标记 → 用户目录，哪怕 exe 旁边可写",
          installed["root"] == user, str(installed))
    check("安装版标 source=installed", installed["source"] == "installed", str(installed))
    check("安装版不报警", not installed.get("warn"))

    portable = call("decide", {"isPackaged": True, "exeDir": exe,
                               "userDataDir": user, "marker": True, "writable": True})
    check("有标记且可写 → exe 旁 data/", portable["root"] == os.path.join(exe, "data"),
          str(portable))
    check("portable 标 source=portable", portable["source"] == "portable", str(portable))

    fallback = call("decide", {"isPackaged": True, "exeDir": exe,
                               "userDataDir": user, "marker": True, "writable": False})
    check("有标记但不可写 → 回落用户目录", fallback["root"] == user, str(fallback))
    check("回落必须报 warn（用户以为数据跟着文件夹走，其实没有）",
          fallback.get("warn") is True, str(fallback))
    check("回落理由里带上 exe 目录，便于排查",
          exe in fallback["why"], fallback["why"])

    dev_marker = call("decide", {"isPackaged": False, "exeDir": exe,
                                 "userDataDir": user, "marker": True, "writable": True})
    check("开发态优先于标记（仓库里误放 PORTABLE 也不会改路向）",
          dev_marker["root"] == "", str(dev_marker))


# ============================================================ 真实探测


def test_fs_probes():
    print("\n【2】markerPresent / canWrite：真目录上的探测")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        exe = tmp / "App"
        exe.mkdir()

        check("空目录里没有标记", call("markerPresent", str(exe)) is False)
        touch_marker(exe)
        check("放一个 PORTABLE 就认", call("markerPresent", str(exe)) is True)
        check("读的是 exe 旁边那一个文件，名字由模块导出给 M4 用",
              read_export("MARKER_FILE") == "PORTABLE", str(read_export("MARKER_FILE")))
        check("portable 子目录名也导出（文档与打包脚本要对得上）",
              read_export("DATA_SUBDIR") == "data", str(read_export("DATA_SUBDIR")))
        (exe / "PORTABLE").unlink()
        check("标记删掉后立刻不认（判定不缓存）", call("markerPresent", str(exe)) is False)

        check("可写目录探测为真", call("canWrite", str(exe)) is True)
        check("探测不留残骸", not any(p.name.startswith(".write-test") for p in exe.iterdir()),
              str([p.name for p in exe.iterdir()]))
        check("不存在的目录算不可写", call("canWrite", str(tmp / "nope")) is False)
        check("探测不顺手把目录建出来", not (tmp / "nope").exists())
        check("读不到的目录当没标记（不抛异常）",
              call("markerPresent", str(tmp / "nope")) is False)


def test_resolve_end_to_end():
    print("\n【3】resolveDataRoot：探测 + 判定串起来")
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        exe = tmp / "App"
        exe.mkdir()
        user = tmp / "Roaming" / "DouyinVideo"

        dev = call("resolveDataRoot", {"isPackaged": False, "exeDir": str(exe),
                                       "userDataDir": str(user)})
        check("开发态不碰文件系统", dev["root"] == "" and not exe.joinpath("data").exists(),
              str(dev))

        installed = call("resolveDataRoot", {"isPackaged": True, "exeDir": str(exe),
                                            "userDataDir": str(user)})
        check("没标记走用户目录", installed["root"] == str(user), str(installed))

        touch_marker(exe)
        portable = call("resolveDataRoot", {"isPackaged": True, "exeDir": str(exe),
                                           "userDataDir": str(user)})
        check("标记 + 可写 → <exe>\\data",
              portable["root"] == str(exe / "data"), str(portable))
        check("resolveDataRoot 只算路径不建目录（建目录归 main.js）",
              not (exe / "data").exists())

        missing = call("resolveDataRoot", {"isPackaged": True,
                                           "exeDir": str(tmp / "nowhere"),
                                           "userDataDir": str(user)})
        # exe 目录读不到时按"没标记"处理：宁可回落到用户目录，也不许抛出去把外壳弄崩。
        # （真机上 exe 目录必然存在，"存在但不可写"那一档由【1】的纯判定覆盖）
        check("探测失败的目录不炸，按安装版处理",
              missing["root"] == str(user) and missing["source"] == "installed",
              str(missing))


# ============================================================ 接线检查


def test_main_wiring():
    print("\n【4】main.js 接线：判一次、注入到位、排在 ready 之前")
    check("引了 data-root 模块", 'require("./data-root")' in MAIN_JS)
    check("打包态用 app.isPackaged 分流", "isPackaged: app.isPackaged" in MAIN_JS)
    check("exe 目录取的是 exe 所在位置", 'app.getPath("exe")' in MAIN_JS)
    check("结论喂给 userData", 'app.setPath("userData", dataRootInfo.root)' in MAIN_JS)
    check("结论喂给内核", "spawnEnv.DY_DATA_ROOT = dataRootInfo.root" in MAIN_JS)
    check("开发态不注入（root 空串时跳过）",
          "if (dataRootInfo && dataRootInfo.root) spawnEnv.DY_DATA_ROOT" in MAIN_JS)
    check("判定排在 whenReady 之前（setPath 过了这点就失效）",
          MAIN_JS.index("dataRootInfo = resolveDataRoot")
          < MAIN_JS.index("await app.whenReady()"))
    check("注入排在 spawn 之前",
          MAIN_JS.index("spawnEnv.DY_DATA_ROOT") < MAIN_JS.index("const child = spawn("))
    check("判定结果进了统一日志", "dataRootInfo.why" in MAIN_JS and "kernelNote(" in MAIN_JS)
    check("回落那一档报成 warn", 'dataRootInfo.warn ? "warn" : "info"' in MAIN_JS)


def main() -> int:
    print("=" * 60)
    print("数据根判定测试（M2c）")
    print("=" * 60)
    if not NODE:
        print("PATH 上没有 node，跳过（外壳逻辑属可选验证）")
        return 0
    if not MODULE.is_file():
        check(f"被测模块存在：{MODULE}", False)
        return 1
    test_decide_branches()
    test_fs_probes()
    test_resolve_end_to_end()
    test_main_wiring()
    print("\n" + "=" * 60)
    print(f"结果：通过 {PASSED}，失败 {FAILED}")
    print("=" * 60)
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
