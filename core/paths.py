# -*- coding: utf-8 -*-
"""路径锚点：程序装在哪（APP_ROOT）与数据写在哪（DATA_ROOT）。

源码态两者重合，都等于仓库根 —— 所以改用本模块不应改变任何现有行为。
拆开是为了打包：冻结后 ``__file__`` 落在只读 bundle 里，
配置库、日志、下载产物若还按 ``__file__`` 解析，就会写进程序目录
（PyInstaller 下实测踩过：日志落到 ``_internal\\video\\Log\\``）。

DATA_ROOT 优先级：``DY_DATA_ROOT`` > 冻结态回落 ``%APPDATA%\\DouyinVideo`` > APP_ROOT。
内核只认 ``DY_DATA_ROOT`` 这一个变量，不去分辨自己是安装版还是 portable 版 ——
根怎么选由外壳算（打包设计稿 M2c）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

IS_FROZEN = bool(getattr(sys, "frozen", False))


def _app_root() -> Path:
    if not IS_FROZEN:
        return Path(__file__).resolve().parent.parent
    # PyInstaller onedir：exe 与 _internal 同级，随包资源（browsers/）在 exe 旁边
    return Path(sys.executable).resolve().parent


def _data_root(app_root: Path) -> Path:
    override = (os.environ.get("DY_DATA_ROOT") or "").strip()
    if override:
        return Path(override)
    if IS_FROZEN:
        roaming = (os.environ.get("APPDATA") or "").strip()
        if roaming:
            return Path(roaming) / "DouyinVideo"
    return app_root


APP_ROOT = _app_root()
DATA_ROOT = _data_root(APP_ROOT)


def data_path(rel: os.PathLike[str] | str) -> str:
    """把「相对数据根」的路径补成绝对路径；已是绝对路径则原样返回。

    这是写入侧专用的锚点。save_dir / 下载目标过去一直是相对串直接交给 OS 解析，
    于是真正的根是 **CWD**；而读取侧（/api/media、打开目录）按 DATA_ROOT 还原。
    源码态两者重合看不出问题，冻结态就会把产物写到数据根以外
    ——M2b 修的就是这个分裂。
    """
    path = Path(rel)
    return str(path if path.is_absolute() else DATA_ROOT / path)


def to_data_relative(path: os.PathLike[str] | str) -> str:
    """落库形式：数据根以内的转成相对串，根以外的保留绝对路径。

    `download_record.file_path` 历史上存的一直是相对串（真实库里 250 条无一反例），
    保持这个格式整个数据根目录才能被搬走而记录不失效。写入侧现在拿的是绝对路径，
    所以在写记录这一步转回去。
    """
    p = Path(path)
    if not p.is_absolute():
        return str(p)
    try:
        return str(p.relative_to(DATA_ROOT))
    except ValueError:
        return str(p)
