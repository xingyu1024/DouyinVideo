# -*- coding: utf-8 -*-
"""
预览类型守卫：界面「能不能预览」只允许有一处判断。

问题现象（用户真机反馈 2026-10-03）：主页「最近下载」点图集的首图
（`f3699de...~tplv-dy-aweme-imagesq75.jpeg`）不弹预览，而是打开资源管理器。
根因：`image_album` 被当成"一个目录"划进了不可预览类型，但它其实是图集的
**代表行** —— 落库的是图集目录里第一张图片文件（`download_service.py` 里
`is_primary=(index == 1)`）。同一图集第 2 张起是 `image`，一点就预览，
于是出现"首图开文件夹、后面的能预览"这种自相矛盾的表现。

为什么会矛盾到今天：这条白名单在三个地方各抄了一遍（主页点击分流、弹窗渲染分支、
作品记录页预览按钮的置灰条件），抄写处一旦按"图集是目录"的错误假设落地，
修一处剩两处照旧错。所以本套件测两件事：
  【1】类型表   用 node 真读 `ui/src/utils/media.js`，对 `core.storage.RECORD_MEDIA_TYPES`
                的每个取值都算得出渲染标签（单源，两侧口径要对得上）
  【2】源码守卫 白名单不许在 utils/media.js 以外再出现一份字面量；三处调用点必须引它

用法：python tools/test_preview.py
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
UI_SRC = ROOT / "ui" / "src"
MEDIA_MODULE = UI_SRC / "utils" / "media.js"
# 弹窗自己的样式也归本套件管：它决定的正是「这条记录能不能在弹窗里显示出来」。
PREVIEW_COMPONENT = UI_SRC / "components" / "MediaPreview.vue"
# 会拿共用模块做「能不能预览 / 显示成什么类型」判断的地方，一个都不能漏。
# 2026-10-07（P8）换过一轮：主页原先画一条封面横带、自己是第一处调用点；横带搬进
# 「媒体库」页之后主页**一帧画面都不画**，判断权交给共用的渲染器 components/MediaGrid.vue
# （记录页封面视图与媒体库同吃这一份），两个页面级按钮各在 RecordsView / MediaView。
CALL_SITES = (
    UI_SRC / "components" / "MediaGrid.vue",
    UI_SRC / "components" / "MediaPreview.vue",
    UI_SRC / "views" / "RecordsView.vue",
    UI_SRC / "views" / "MediaView.vue",
)

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.storage import RECORD_MEDIA_TYPES  # noqa: E402
from tools.test_ui_style import node_exe  # noqa: E402 - 复用样式守卫的 node 寻址

from tools.testkit import abort, check, finish, section, skip  # noqa: E402


# ---------------------------------------------------------------- 【1】类型表

def load_preview_table() -> Dict[str, Any]:
    """用 node 把 media.js 跑起来：类型表→标签、以及 canPreview 的真值。

    不在 Python 里正则扒源码：`canPreview` 判的是"类型认得 且 有文件路径"两个条件，
    正则只能看到字面量，测不出这两个条件的与关系。
    """
    script = (
        "import * as m from " + json.dumps(MEDIA_MODULE.as_uri()) + ";"
        "const row = (t, p) => ({ media_type: t, file_path: p });"
        "const withFlag = (t, p, e) => ({ media_type: t, file_path: p, file_exists: e });"
        "const tags = {}; const labels = {};"
        "for (const t of process.env.DY_TYPES.split(',')) {"
        "  tags[t] = m.previewTag(row(t, 'a.jpg'));"
        "  labels[t] = m.mediaLabel(row(t, ''));"
        "}"
        "console.log(JSON.stringify({"
        "  tags, labels,"
        "  noPath: m.canPreview(row('image', '')),"
        "  unknown: m.canPreview(row('other', 'a.bin')),"
        "  known: m.canPreview(row('image', 'a.jpg')),"
        "  album: m.canPreview(row('image_album', 'a.jpeg')),"
        "  noType: m.previewTag(null),"
        "  unknownLabel: m.mediaLabel(row('other', '')),"
        "  nullLabel: m.mediaLabel(null),"
        "  gone: m.canPreview(withFlag('video', 'a.mp4', false)),"
        "  present: m.canPreview(withFlag('video', 'a.mp4', true)),"
        "}));"
    )
    proc = subprocess.run(
        [node_exe(), "--input-type=module", "--no-warnings", "-e", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT), timeout=60,
        env={**os.environ, "DY_TYPES": ",".join(RECORD_MEDIA_TYPES)},
    )
    if proc.returncode != 0:
        raise RuntimeError(f"读取 media.js 失败：{proc.stderr.strip()[:400]}")
    return json.loads(proc.stdout)


def guard_type_table() -> None:
    section("【1】类型表（每个落库的 media_type 都要能渲染）")

    exists = MEDIA_MODULE.is_file()
    check("预览类型表有单源文件（ui/src/utils/media.js）", exists,
          "文件不存在：三处调用点仍在各抄一份白名单")
    if not exists:
        return

    try:
        table = load_preview_table()
    except Exception as exc:  # noqa: BLE001 - node 缺失或语法不合都要显式报出来
        check("类型表可被 node 读出", False, str(exc)[:300])
        return

    tags = table["tags"]
    missing = [t for t in RECORD_MEDIA_TYPES if not tags.get(t)]
    check("库里每个 media_type 都能算出渲染标签（含 image_album）",
          not missing, f"这些类型没有归属标签：{missing}")
    check("图集代表行按图片渲染（点它不该开资源管理器）",
          tags.get("image_album") == "img", f"实际标签：{tags.get('image_album')}")
    check("视频用 <video>、音乐用 <audio>",
          tags.get("video") == "video" and tags.get("music") == "audio",
          f"实际：video={tags.get('video')} music={tags.get('music')}")
    check("封面/头像/图集内单图按图片渲染",
          tags.get("cover") == "img" and tags.get("avatar") == "img"
          and tags.get("image") == "img",
          f"实际：{ {k: tags.get(k) for k in ('cover', 'avatar', 'image')} }")
    check("有路径且类型认得才给预览", table["known"] is True and table["album"] is True)
    check("没有文件路径不给预览（否则弹窗只能开在空地址上）",
          table["noPath"] is False)
    check("类型表以外的 media_type（如 other）不预览", table["unknown"] is False)
    check("空行不炸（预览入口拿到的可能是 null）", table["noType"] == "")
    # 文件被搬走（file_exists=false）时不发 /api/media：发了只会在控制台留 404
    check("文件已不在磁盘上时不给预览（预览会打空地址、控制台报 404）",
          table["gone"] is False)
    check("文件还在时照常给预览", table["present"] is True)

    labels = table["labels"]
    missing_labels = [t for t in RECORD_MEDIA_TYPES if not labels.get(t)]
    check("库里每个 media_type 都有中文名", not missing_labels,
          f"这些类型没有名字：{missing_labels}")
    check("中文名互不相同（图集和图片不能都叫一个名字）",
          len(set(labels.values())) == len(RECORD_MEDIA_TYPES), str(labels))
    check("认不出的类型退回「作品」而不是空白",
          table["unknownLabel"] == "作品" and table["nullLabel"] == "作品",
          f"other={table['unknownLabel']!r} null={table['nullLabel']!r}")


# ---------------------------------------------------------------- 【2】源码守卫

def strip_comments(text: str) -> str:
    """去掉 JS/Vue 的注释：守卫文案里本来就写着"图集是目录"这类历史说明，
    不剥掉的话，正确改完的代码会因为注释里提过旧说法而判红。"""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"^\s*//.*$", "", text, flags=re.M)
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


# 白名单的指纹是"枚举媒体类型的字面量列表"。不按 cover/avatar 单词抓：
# 主播列表页有 `class: "avatar"`、`key: "avatar"` 这类头像列，那是 CSS 类名和
# 列键，跟媒体类型无关，按单词抓会把正确代码判红（2026-10-03 实测）。
DUPLICATE_RE = re.compile(
    r"""["']video["']\s*,\s*["'](?:image|cover)["']|["']image["']\s*,\s*["']cover["']"""
)


def guard_single_source() -> None:
    section("【2】源码守卫（白名单只许一处，三处调用点必须引它）")

    if not MEDIA_MODULE.is_file():
        skip("重复白名单检查", "单源文件还没有")
        return

    offenders: List[str] = []
    for pattern in ("*.vue", "*.js"):
        for path in UI_SRC.rglob(pattern):
            if path == MEDIA_MODULE:
                continue
            if DUPLICATE_RE.search(strip_comments(path.read_text(encoding="utf-8"))):
                offenders.append(path.relative_to(ROOT).as_posix())
    check("媒体类型白名单没有第二份字面量（视图里再抄一处就会再错一处）",
          not offenders, f"这些文件里还写着枚举：{sorted(offenders)}")

    # 中文名也必须是单源。主页「最近下载」与下载记录页曾各抄一份，主页那份漏了
    # cover/avatar，同一条封面记录在两边显示不同的名字 —— 与 D48 同一类漂移。
    # 指纹取"两个中文类型名同处一个文件"（现在只有 media.js 同时出现这两个词），
    # 比按单个词抓稳：主页文案里本来就会单独出现「视频」。
    label_offenders: List[str] = []
    for pattern in ("*.vue", "*.js"):
        for path in UI_SRC.rglob(pattern):
            if path == MEDIA_MODULE:
                continue
            text = strip_comments(path.read_text(encoding="utf-8"))
            if "视频" in text and "图集" in text:
                label_offenders.append(path.relative_to(ROOT).as_posix())
    check("媒体类型中文名没有第二份（主页与记录页必须同名）",
          not label_offenders, f"这些文件里还写着标签：{sorted(label_offenders)}")

    not_imported = []
    for path in CALL_SITES:
        text = strip_comments(path.read_text(encoding="utf-8"))
        if "utils/media" not in text:
            not_imported.append(path.name)
    check("封面网格 / 弹窗渲染 / 两个页面的按钮都从共用模块取判断",
          not not_imported, f"没引共用模块：{not_imported}")

    # 旧的错误假设留在文案里会继续误导下一个人：图集不是目录，是首图那个文件
    stale = [
        path.name for path in CALL_SITES
        if re.search(r"图集是(?:一个|个)?(目录|文件夹)",
                     strip_comments(path.read_text(encoding="utf-8")))
    ]
    check("界面不再宣称「图集是一个文件夹/目录」", not stale, f"仍有旧说法：{stale}")

    # 弹窗那格的高度预算只能有一处：井的 max-height 含内距（全局 box-sizing 是
    # border-box），媒体的 max-height 含它自己全部 —— 两处写同一个裸值时，竖屏片必然
    # 比井的内容框高出一截，`overflow: auto` 每次都给一条滚动条（2026-10-16 用户报的
    # 「预览窗口为什么有滚动条」就是这么来的）。守卫钉的是这个形状，不是那 18px 的数。
    style = strip_comments(PREVIEW_COMPONENT.read_text(encoding="utf-8"))
    vh = len(re.findall(r"\d+vh", style))
    media_cap = re.search(r"\.preview-media\s*\{[^}]*max-height:\s*([^;]+);", style)
    check("预览井的高度预算只写一处，媒体按内容框封顶（不再各抄一个 70vh 出滚动条）",
          vh == 1 and media_cap is not None and "calc(" in media_cap.group(1),
          f"vh 字面量 {vh} 处（应为 1），媒体上限「{media_cap.group(1) if media_cap else '没找到'}」")


if __name__ == "__main__":
    print("=" * 62)
    print("预览类型守卫（单源类型表：图集首图走弹窗，不开资源管理器）")
    print("=" * 62)
    try:
        guard_type_table()
        guard_single_source()
    except RuntimeError as exc:
        abort(str(exc))
    finish()
