# -*- coding: utf-8 -*-
"""
文件命名：非法字符清理 + 模板渲染。

原先这段逻辑散落在 demo.py 的 VideoInit.replace 与各处 .replace('%xxx', ...)，
这里抽出来单独管理，服务层只负责传入变量字典。
"""

from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, Mapping, Optional, Tuple

# Windows / macOS 都不允许的字符
ILLEGAL_CHARS = r'[\\/:*?"<>|\r\n\t]'
_ILLEGAL_RE = re.compile(ILLEGAL_CHARS)

# 模板里支持的占位符（顺序即渲染顺序，长的在前避免前缀冲突）
PLACEHOLDERS = (
    "%authorName",
    "%desc",
    "%createTime",
    "%resolutionWidth",
    "%resolutionHeight",
    "%ratio",
    "%basename",
    "%id",
)


def sanitize(text: Any, replacement: str = "") -> str:
    """清理文件名。

    与旧实现（VideoInit.replace）保持一致：删除非法字符，同时删除空格与句点。
    保持行为一致很重要——下载去重依赖文件名，若改名会导致已下载过的作品被重复下载。
    """
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    value = _ILLEGAL_RE.sub(replacement, text)
    value = value.replace(" ", "").replace(".", "")
    value = value.strip()
    # Windows 保留设备名
    if value.upper() in {"CON", "PRN", "AUX", "NUL"}:
        value = "_" + value
    return value


def render(template: str, variables: Mapping[str, Any]) -> str:
    """把命名模板渲染成文件名（不含扩展名）。

    未知占位符保持原样，方便用户发现拼写错误。
    """
    result = template or ""
    result = result.replace("%authorName", str(variables.get("authorName", "")))
    result = result.replace("%desc", str(variables.get("desc", "")))
    result = result.replace("%createTime", str(variables.get("createTime", "")))
    result = result.replace("%id", str(variables.get("id", "")))
    result = result.replace("%basename", str(variables.get("basename", "")))
    result = result.replace("%ratio", str(variables.get("ratio", "")))
    result = result.replace("%resolutionWidth", str(variables.get("resolutionWidth", "")))
    result = result.replace("%resolutionHeight", str(variables.get("resolutionHeight", "")))
    return sanitize(result)


def truncate_desc(desc: Any, length: int) -> str:
    """按配置长度裁剪描述，用于文件名（描述原文另外单独保存）。"""
    text = sanitize(desc)
    if length and length > 0:
        return text[:length]
    return text


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


# ---------------- 模板校验与预览 ----------------

# 能区分不同作品的占位符。文件名模板若一个都不含，同一目录下的作品
# 容易渲染出相同名字，后来的会把先前的覆盖掉。
UNIQUE_PLACEHOLDERS = ("%id", "%createTime", "%basename")

# key -> (中文名, 说明, 默认值, 是否需要区分不同作品)
# 第 4 位为 True 时，模板必须含占位符，且建议含 %id/%createTime/%basename 之一；
# 为 False 的项（如头像）在一个目录里天然只有一份，允许写成固定名。
TEMPLATE_SPECS: Dict[str, Tuple[str, str, str, bool]] = {
    "video_name": (
        "视频文件名",
        "视频、封面、描述 txt 共用这个名字（扩展名不同）",
        "%authorName_%desc_%id",
        True,
    ),
    "image_album_name": (
        "图文作品目录名",
        "每个图集一个子目录，下面的图文文件都在这个目录里",
        "%authorName_%desc_%id",
        True,
    ),
    "image_name": (
        "图文文件名",
        "图集目录内的单张图片文件名",
        "%basename",
        True,
    ),
    "avatar_name": (
        "作者头像文件名",
        "保存在作者目录下的头像文件名；昵称改了也不会回头改它，"
        "介意的话可写成固定名（如 avatar）避免重复下载",
        "%authorName",
        False,
    ),
}

SAMPLE_VARIABLES: Dict[str, str] = {
    "authorName": "抖音用户",
    "desc": "今天的天空特别好看",
    "id": "7351234567890123456",
    "createTime": "20240901123000",
    "resolutionWidth": "1080",
    "resolutionHeight": "1920",
    "ratio": "9:16",
    "basename": "01",
}


def check_template(key: str, template: str) -> Tuple[Optional[str], str]:
    """校验文件名模板，返回 (错误, 警告)。

    错误：不接受这个模板（调用方应拒绝保存）。
    警告：可以用，但有风险（调用方应提示用户）。
    """
    spec = TEMPLATE_SPECS.get(key)
    if spec is None:
        return f"未知的命名模板项：{key}", ""

    text = (template or "").strip()
    if not text:
        return "模板不能为空", ""

    # 渲染后必须还剩点东西，否则文件名会退化成 ".mp4" 这种隐藏文件
    if not render(text, SAMPLE_VARIABLES):
        return "模板渲染后为空（占位符都被清理掉了）", ""

    placeholder_count = sum(text.count(p) for p in PLACEHOLDERS)
    unique_count = sum(text.count(p) for p in UNIQUE_PLACEHOLDERS)
    if placeholder_count == 0 and spec[3]:
        # 要求区分作品的模板若一个占位符都没有，就是所有作品共用一个名字，
        # 后来的会把先前的覆盖掉。头像之类的目录内唯一文件不受此限。
        return f"模板里没有任何占位符，所有文件都会叫「{text}」，会互相覆盖", ""
    if spec[3] and unique_count == 0:
        return "", (
            f"模板不含 {'/'.join(UNIQUE_PLACEHOLDERS)}，"
            "标题相近的作品可能互相覆盖，建议至少保留一个"
        )
    return "", ""


def preview_template(key: str, template: str, ext: str = "") -> str:
    """用样例数据渲染模板，给用户在保存前看一眼效果。"""
    spec = TEMPLATE_SPECS.get(key)
    text = (template or "").strip() or (spec[2] if spec else "")
    name = render(text, SAMPLE_VARIABLES) or "未命名"
    return f"{name}{ext}" if ext else name


def check_datetime_format(fmt: str) -> Tuple[Optional[str], str]:
    """时间格式串校验：能渲染出非空且不含非法字符的结果才放行。"""
    text = (fmt or "").strip()
    if not text:
        return "时间格式不能为空", ""
    try:
        sample = time.strftime(text, time.localtime(1756704600))
    except Exception:  # noqa: BLE001 - strftime 在奇怪的格式串上会抛
        return f"时间格式无法渲染：{text}", ""
    if not sample or sanitize(sample) != sample:
        return f"时间格式渲染结果不能用于文件名：{sample!r}", ""
    return "", ""


def unique_path(path: str) -> str:
    """目标文件已存在且需要覆盖时返回原名；这里提供 -1/-2 后缀的备选名。"""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    index = 1
    while True:
        candidate = f"{root}-{index}{ext}"
        if not os.path.exists(candidate):
            return candidate
        index += 1


def format_size(size: Any) -> str:
    """人类可读的文件大小。"""
    if size is None:
        return "???"
    try:
        num = float(size)
    except (TypeError, ValueError):
        return "???"
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024.0:
            return f"{num:.1f}{unit}"
        num /= 1024.0
    return f"{num:.1f}TB"


def template_variables(author: str = "", desc: str = "", aweme_id: str = "",
                       create_time: str = "", width: Any = "", height: Any = "",
                       ratio: str = "", basename: str = "") -> Dict[str, Any]:
    """构造渲染变量字典，键名与 PLACEHOLDERS 对应。"""
    return {
        "authorName": author,
        "desc": desc,
        "id": aweme_id,
        "createTime": create_time,
        "resolutionWidth": width,
        "resolutionHeight": height,
        "ratio": ratio,
        "basename": basename,
    }
