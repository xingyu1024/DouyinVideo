# -*- coding: utf-8 -*-
"""路径锚点测试：core.paths 的 APP_ROOT / DATA_ROOT 在各形态下解析得对不对。

打包链（M2a）把原先散在 storage / errors / browser / file_log / server 五处的
自算根收成一个出口，所以这里守两件事：
- 源码态行为不变（两个根重合、且等于仓库根）；
- 冻结态或设了 DY_DATA_ROOT 时，可写内容（库、日志）不再按 __file__ 落进只读 bundle。

core.paths 在导入时就把根算成模块级常量，测每个分支都要改环境再 reload；
用完必须还原，否则脏常量会留给同进程里其它导入。

运行：.venv/Scripts/python.exe tools/test_paths.py
"""

from __future__ import annotations

import importlib
import os
import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.testkit import check, section, summary  # noqa: E402


@contextmanager
def shape(data_root=None, appdata=None, exe=None):
    """在指定形态下重载 core.paths 并交出来；退出时把进程状态还原成源码态。"""
    saved_executable = sys.executable
    saved_env = {k: os.environ.get(k) for k in ("DY_DATA_ROOT", "APPDATA")}
    try:
        if exe is not None:
            sys.executable = str(exe)          # PyInstaller 下这就是 exe 的路径
            sys.frozen = True
        if data_root is None:
            os.environ.pop("DY_DATA_ROOT", None)
        else:
            os.environ["DY_DATA_ROOT"] = str(data_root)
        if appdata is not None:
            os.environ["APPDATA"] = str(appdata)
        module = sys.modules.get("core.paths")
        yield importlib.reload(module) if module else importlib.import_module("core.paths")
    finally:
        sys.executable = saved_executable
        sys.__dict__.pop("frozen", None)
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        for name in list(sys.modules):
            if name == "core.storage" or name.startswith("core.storage."):
                sys.modules.pop(name, None)
        for module in ("core.paths", "adapters.file_log"):
            sys.modules.pop(module, None)
        importlib.import_module("core.paths")   # 让下游重新拿到源码态的根


def test_source_mode():
    section("【1】源码态：两个根重合，与改造前行为一致")
    with shape() as paths:
        check("APP_ROOT 等于仓库根", paths.APP_ROOT == ROOT, str(paths.APP_ROOT))
        check("DATA_ROOT 等于仓库根", paths.DATA_ROOT == ROOT, str(paths.DATA_ROOT))
        check("IS_FROZEN 为假", paths.IS_FROZEN is False)


def test_env_override():
    section("【2】DY_DATA_ROOT：只挪数据根，程序根不受影响")
    target = ROOT / ".test-data-root"
    with shape(data_root=target) as paths:
        check("DATA_ROOT 跟着变量走", paths.DATA_ROOT == target, str(paths.DATA_ROOT))
        check("APP_ROOT 不变", paths.APP_ROOT == ROOT, str(paths.APP_ROOT))


def test_downstream_wiring():
    section("【3】接线：库与默认日志目录从数据根推导，旧配置仍指程序目录")
    target = ROOT / ".test-data-root"
    with shape(data_root=target) as paths:
        os.environ["DY_DATA_ROOT"] = str(target)
        storage = importlib.reload(importlib.import_module("core.storage"))
        legacy = importlib.reload(importlib.import_module("core.storage.legacy"))
        file_log = importlib.reload(importlib.import_module("adapters.file_log"))

        check("DEFAULT_DB_PATH 落在数据根下",
              storage.DEFAULT_DB_PATH.parent.parent == paths.DATA_ROOT,
              str(storage.DEFAULT_DB_PATH))
        check("默认日志目录落在数据根下",
              Path(file_log._default_log_dir()).parent.parent == paths.DATA_ROOT,
              file_log._default_log_dir())
        # 旧配置是源码树里的历史文件，跟着数据根跑就永远导不进来
        check("LEGACY_JSON 仍指程序目录",
              legacy.LEGACY_JSON.parent.parent == paths.APP_ROOT, str(legacy.LEGACY_JSON))
        check("LEGACY_INI 仍指程序目录",
              legacy.LEGACY_INI.parent == paths.APP_ROOT, str(legacy.LEGACY_INI))


def test_frozen_mode():
    section("【4】冻结态：可写内容不许落在 bundle 里")
    bundle = ROOT / ".test-bundle"
    exe = bundle / "douyin-kernel.exe"
    roaming = ROOT / ".test-appdata"

    with shape(appdata=roaming, exe=exe) as paths:
        check("APP_ROOT 是 exe 所在目录", paths.APP_ROOT == bundle, str(paths.APP_ROOT))
        check("无变量时回落 %APPDATA%\\DouyinVideo",
              paths.DATA_ROOT == roaming / "DouyinVideo", str(paths.DATA_ROOT))
        check("数据根不等于程序目录", paths.DATA_ROOT != paths.APP_ROOT)

    target = ROOT / ".test-data-root"
    with shape(data_root=target, appdata=roaming, exe=exe) as paths:
        check("外壳给了变量时优先于 %APPDATA%",
              paths.DATA_ROOT == target, str(paths.DATA_ROOT))

    with shape(appdata="", exe=exe) as paths:
        check("连 APPDATA 都没有时回落程序目录而不是 _internal",
              paths.DATA_ROOT == bundle, str(paths.DATA_ROOT))


def test_no_stray_project_root():
    section("【5】回归：各模块不再自己算根")
    files = ["core/errors.py", "adapters/browser.py", "adapters/file_log.py",
             "tools/log_cli.py", "app/server.py"]
    files.extend(
        str(path.relative_to(ROOT)).replace("\\", "/")
        for path in sorted((ROOT / "app" / "api").glob("*.py"))
    )
    files.extend(
        str(path.relative_to(ROOT)).replace("\\", "/")
        for path in sorted((ROOT / "core" / "storage").glob("*.py"))
    )
    offenders = [f for f in files
                 if "PROJECT_ROOT" in (ROOT / f).read_text(encoding="utf-8")]
    check("生产代码不再出现 PROJECT_ROOT", not offenders, ", ".join(offenders))

    # 只看"把 __file__ 的上级赋值成根"的写法；sys.path 引导那行是内联表达式，不算
    anchor = "= Path(__file__).resolve().parent.parent"
    selfcomputed = [f for f in files if anchor in (ROOT / f).read_text(encoding="utf-8")]
    check("没有模块再自己算根", not selfcomputed, ", ".join(selfcomputed))

    guard = importlib.import_module("core.paths")
    check("core.paths 不依赖 adapters（协议边界）",
          "adapters" not in Path(guard.__file__).read_text(encoding="utf-8"))


def main() -> int:
    print("=" * 60)
    print("路径锚点测试 core/paths.py")
    print("=" * 60)
    test_source_mode()
    test_env_override()
    test_downstream_wiring()
    test_frozen_mode()
    test_no_stray_project_root()
    return summary()


if __name__ == "__main__":
    sys.exit(main())
