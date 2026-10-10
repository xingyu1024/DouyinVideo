# -*- coding: utf-8 -*-
"""
界面样式守卫：把「设计系统只有一处来源」这条规则变成可执行的检查。

为什么需要它：UI 重构最容易退化的不是功能，而是样式。半年后有人在某个 .vue 里
写一句 `color: #FE2C55`，界面看着没坏，但主题切换、对比度、令牌流转全部悄悄失效，
等到有人发现"浅色主题下这个字看不见"时，已经找不到是哪一处漏的。

六组检查：
  【1】源码守卫   色值字面量 / 字号 / 旧版自研类名 / Tailwind preflight
  【2】令牌流转   深色与浅色键集合必须对齐；tokens 里定义的键必须真的被注入
  【3】对比度     关键前景/背景组合的 WCAG 对比度阈值（浅色主题最容易翻车）
  【4】语义类对齐 Tailwind @theme 里映射的每个 CSS 变量都必须有人注入
  【5】跨进程     Electron 窗口底色必须等于 tokens.dark.bgBase
  【6】分层光效   背景 / 面板 / 元素三层的落点白名单与常驻动画预算

用法：
    python tools/test_ui_style.py
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
SRC = UI / "src"
TOKENS = SRC / "theme" / "tokens.js"
APPLY = SRC / "theme" / "apply.js"
NAIVE = SRC / "theme" / "naive.js"
STYLE_ENTRY = SRC / "styles" / "index.css"
ELECTRON_MAIN = UI / "electron" / "main.js"
# 流水线的"落盘"那一段靠内核发 `downloading` 点亮，所以这一条守卫要读到内核源码
# （不是 ui/ 里的东西）：两者是一件事的两头，分开两处守会各自漂。
COLLECT_PY = ROOT / "core" / "services" / "download_service" / "collect.py"

sys.path.insert(0, str(ROOT))

from tools.testkit import check, section, summary, unwrap_volta  # noqa: E402


# ---------------------------------------------------------------- 源码读取

def strip_css_comments(text: str) -> str:
    """去掉 /* ... */ 注释。注释里会提到 preflight 之类的词，
    不剥掉就会把说明文字当成实际引用。"""
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def vue_style_blocks(text: str) -> List[Tuple[int, str]]:
    """取出 <style> 块，返回 (起始行号, 内容)，用于把违规定位到文件行。"""
    blocks: List[Tuple[int, str]] = []
    for match in re.finditer(r"<style[^>]*>(.*?)</style>", text, re.S):
        line = text[: match.start()].count("\n") + 1
        blocks.append((line, match.group(1)))
    return blocks


def source_files() -> List[Path]:
    files: List[Path] = []
    for pattern in ("*.vue", "*.js", "*.css"):
        files.extend(sorted(SRC.rglob(pattern)))
    return [f for f in files if f != TOKENS]


def strip_all_comments(text: str) -> str:
    """剥掉块注释、HTML 注释和行注释，留给变量引用扫描用。

    行注释要避开 `https://`，所以只认前面不是冒号的 `//`。
    """
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    return re.sub(r"(?<!:)//[^\n]*", "", text)


# var() 引用的三种"有人定义"的写法：CSS 声明、JS 对象的字符串键、
# 模板字面量拼前缀（apply.js 的 `--fs-${key}` 就是这种，登记成前缀）。
VAR_REF = re.compile(r"var\(\s*(--[a-z0-9-]+)")
VAR_DECL = re.compile(r"(--[a-z0-9][a-z0-9-]*)\s*:")
VAR_KEY = re.compile(r"""['"`](--[a-z0-9][a-z0-9-]*)['"`]?""")


def defined_vars(texts: Dict[Path, str]) -> Tuple[set, set]:
    """返回全库自定义属性的 (精确名, 前缀) 两个集合。"""
    names: set = set()
    prefixes: set = set()
    for text in texts.values():
        body = strip_all_comments(text)
        names.update(VAR_DECL.findall(body))
        for name in VAR_KEY.findall(body):
            (prefixes if name.endswith("-") else names).add(name)
    return names, prefixes


# ---------------------------------------------------------------- 【1】源码守卫

# 色值字面量：#rgb / #rrggbb / #rrggbbaa、rgb() / rgba() / hsl() / hsla()
COLOR_LITERAL = re.compile(r"(#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\s*\()")

# 旧的"自研 CSS 体系"类名。这些在重构前的 base.css 时代是活的选择器，
# 现在一律换成 Tailwind 语义类或 data-test 锚点。
LEGACY_NAMES = ("titlebar", "slot", "mode", "muted", "list-row")

# 字号必须走令牌，业务代码里不允许出现像素字号
PX_FONT_SIZE = re.compile(r"font-size\s*:\s*[\d.]+px")

# 行内 style 里的颜色（模板里的 :style / style）
INLINE_COLOR = re.compile(r"""(?:^|[\s"'`{,])color\s*:\s*["']?\s*(?:#|rgba?\(|hsla?\()""")


def css_regions(path: Path, text: str) -> List[str]:
    """只取 CSS 正文：.css 全文，.vue 只取 <style> 块。

    不能拿整个文件当 CSS 找类名 —— `item.slot`（JS 属性访问）长得跟
    `.slot`（选择器）一模一样，按整文件扫会产生一堆假警报。
    """
    if path.suffix == ".css":
        return [text]
    return [block for _, block in vue_style_blocks(text)]


def class_tokens(text: str) -> List[str]:
    """模板里 class="a b c" 的属性值，按空白切开。"""
    values: List[str] = []
    for match in re.finditer(r'\bclass="([^"]*)"', text):
        values.extend(match.group(1).split())
    return values


def guard_sources() -> None:
    section("【1】源码守卫（ui/src 下不得出现色值字面量）")

    offenders: List[str] = []
    for path in source_files():
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(ROOT).as_posix()
        for number, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("*") or stripped.startswith("//"):
                continue  # 注释里出现示例色值不算违规
            if COLOR_LITERAL.search(line):
                offenders.append(f"{rel}:{number}  {stripped[:90]}")
    check("业务代码里没有色值字面量（tokens.js 除外）",
          not offenders, "\n         " + "\n         ".join(offenders[:8]))

    px_fonts: List[str] = []
    for path in source_files():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if PX_FONT_SIZE.search(line):
                px_fonts.append(f"{path.relative_to(ROOT).as_posix()}:{number}  {line.strip()[:80]}")
    check("字号一律用 var(--fs-*)，没有像素字号",
          not px_fonts, "\n         " + "\n         ".join(px_fonts[:8]))

    inline: List[str] = []
    for path in [p for p in source_files() if p.suffix == ".vue"]:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "<style" in line:
                continue
            if INLINE_COLOR.search(line):
                inline.append(f"{path.relative_to(ROOT).as_posix()}:{number}  {line.strip()[:80]}")
    check("行内 style 里没有颜色（必须走语义类或 var()）",
          not inline, "\n         " + "\n         ".join(inline[:8]))

    legacy: List[str] = []
    for path in source_files():
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(ROOT).as_posix()
        for region in css_regions(path, text):
            for name in LEGACY_NAMES:
                if re.search(rf"\.{re.escape(name)}\s*[,{{:.\s]", region):
                    legacy.append(f"{rel}  CSS 选择器 .{name}")
        for token in class_tokens(text):
            base = token.rsplit(":", 1)[-1]
            if base in LEGACY_NAMES:
                legacy.append(f"{rel}  class=\"{token}\"")
    check("没有旧版自研类名残留（" + " / ".join("." + n for n in LEGACY_NAMES) + "）",
          not legacy, "\n         " + "\n         ".join(sorted(set(legacy))[:8]))

    entry = strip_css_comments(STYLE_ENTRY.read_text(encoding="utf-8"))
    check("样式入口没有引 Tailwind preflight（会与 Naive 抢组件外观）",
          "preflight" not in entry and "layer(base)" not in entry,
          "index.css 里仍引了 preflight / base 层")
    check("样式入口只引 theme + utilities 两层",
          "tailwindcss/theme.css" in entry and "tailwindcss/utilities.css" in entry)

    # 浏览器自己画的那几张面（选区、光标、滚动条）不属于任何组件库，
    # 默认值全是平台蓝，主题一切就露馅。三条都必须在样式入口里从令牌取色。
    missing = [name for name, pattern in (
        ("选区 ::selection", r"::selection\s*\{[^}]*background:\s*var\("),
        ("输入光标 caret-color", r"caret-color:\s*var\("),
        ("滚动条滑块悬停", r"scrollbar-thumb:hover\s*\{[^}]*background-clip:\s*content-box"),
    ) if not re.search(pattern, entry)]
    check("浏览器表面（选区 / 光标 / 滚动条悬停）都从令牌取色",
          not missing, "样式入口少了：" + "、".join(missing))

    # 弹窗宽度与表单字段版式各只留一处来源：前者因为 teleport 到 body 只能内联给，
    # 于是三个对话框抄出过三份；后者在两个对话框里抄过两遍，且已经改得不一样了。
    forks: List[str] = []
    for path in source_files():
        if path.suffix != ".vue":
            continue
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(ROOT).as_posix()
        if "--dialog-w" in text:
            forks.append(f"{rel}  又写了一份弹窗宽度（用 ../api 的 dialogStyle）")
        for _, region in vue_style_blocks(text):
            if re.search(r"\.field-(label|hint)\s*\{", strip_css_comments(region)):
                forks.append(f"{rel}  又写了一份 .field-*（用样式入口的共享版式）")
    check("弹窗宽度与字段版式没有第二份副本",
          not forks, "\n         " + "\n         ".join(forks))


# ---------------------------------------------------------------- 【2】令牌流转

def node_exe() -> str:
    """挑一个能把 tokens.js 当 ESM 读的 node。

    ui/package.json 没写 "type": "module"，认不认 .js 里的 `import` 全看 node 的
    模块语法探测（20.19 / 22.6 起才有）：本机 PATH 上是 v20.18.0，拿它读 tokens.js
    直接 `SyntaxError: Unexpected token 'export'`，整套样式守卫跟着全红，
    看着倒像令牌本身坏了（2026-10-03）。
    workbuddy 托管的 22.x 能读，但目录后缀会随升级变（22.22.2-3 → -5），所以跟着
    versions/current 指针找；指针缺失或指向已被清掉的版本时退到目录里最新的那份，
    最后才回落到 PATH。
    """
    root = Path.home() / ".workbuddy" / "binaries" / "node" / "versions"
    pointer = root / "current"
    if pointer.is_file():
        named = root / pointer.read_text(encoding="utf-8").strip() / "node.exe"
        if named.exists():
            return str(named)
    versions = sorted(root.glob("*/node.exe"))
    if versions:
        return str(versions[-1])  # 版本名按字面排序，最后一个当作最新
    found = unwrap_volta(shutil.which("node"))
    if not found:
        raise RuntimeError("找不到 node，无法读取 tokens.js")
    return found


def load_tokens() -> Dict[str, Any]:
    """用 node 把 tokens.js 导出成 JSON。

    为什么不在 Python 里正则解析：tokens.js 里有 `brandBase: brand.base`
    这种引用式赋值，正则解析出来的是字面量 "brand.base" 而不是颜色，
    算对比度时会得到一个毫无意义的数。
    """
    script = (
        "import * as t from " + json.dumps(TOKENS.as_uri()) + ";"
        "console.log(JSON.stringify(t));"
    )
    result = subprocess.run(
        [node_exe(), "--input-type=module", "--no-warnings", "-e", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"读取 tokens.js 失败：{result.stderr[:400]}")
    return json.loads(result.stdout)


def guard_tokens(tokens: Dict[str, Any]) -> None:
    section("【2】令牌流转（深色 / 浅色必须一一对应）")

    themes = tokens["themes"]
    dark_keys = set(themes["dark"])
    light_keys = set(themes["light"])
    missing_light = sorted(dark_keys - light_keys)
    missing_dark = sorted(light_keys - dark_keys)
    check("深色与浅色的键集合完全一致",
          not missing_light and not missing_dark,
          f"浅色缺 {missing_light} / 深色缺 {missing_dark}")

    apply_text = APPLY.read_text(encoding="utf-8")
    naive_text = NAIVE.read_text(encoding="utf-8")
    # 令牌有两条出口：注入成 CSS 变量（界面自绘部分）或翻译成 themeOverrides
    # （Naive 组件）。只要有一条出口用到就不算"定义了没生效"。
    consumed = set(re.findall(r"t\.([A-Za-z_][A-Za-z0-9_]*)", apply_text))
    consumed |= set(re.findall(r"t\.([A-Za-z_][A-Za-z0-9_]*)", naive_text))
    unused = sorted(dark_keys - consumed - {"name"})
    check("每个主题令牌都有出口（CSS 变量或 Naive 覆盖）",
          not unused,
          f"没有出口的键：{unused}（改了值不会生效）")

    # 主题里贴出去的变量名（--xxx）不能重复，否则后者悄悄覆盖前者
    names = re.findall(r'"(--[a-z0-9-]+)"\s*:', apply_text)
    duplicates = sorted({n for n in names if names.count(n) > 1})
    check("注入的 CSS 变量名没有重复",
          not duplicates, f"重复定义：{duplicates}")

    naive_literals = [
        f"{number}  {line.strip()[:80]}"
        for number, line in enumerate(naive_text.splitlines(), 1)
        if COLOR_LITERAL.search(line) and not line.strip().startswith(("*", "//"))
    ]
    check("naive.js 里没有色值字面量（只能从 tokens 取）",
          not naive_literals, "\n         " + "\n         ".join(naive_literals[:8]))


# ---------------------------------------------------------------- 【3】对比度

def parse_color(value: str) -> Tuple[float, float, float, float]:
    """把 #rgb / #rrggbb / #rrggbbaa / rgba(...) 解析成 (r, g, b, a)。"""
    text = value.strip()
    if text.startswith("#"):
        body = text[1:]
        if len(body) == 3:
            body = "".join(c * 2 for c in body)
        if len(body) == 4:
            body = "".join(c * 2 for c in body)
        if len(body) not in (6, 8):
            raise ValueError(f"看不懂的颜色：{value}")
        channels = [int(body[i:i + 2], 16) for i in range(0, len(body), 2)]
        alpha = channels[3] / 255 if len(channels) == 4 else 1.0
        return channels[0], channels[1], channels[2], alpha
    match = re.match(r"rgba?\(([^)]+)\)", text)
    if not match:
        raise ValueError(f"看不懂的颜色：{value}")
    parts = [p.strip() for p in match.group(1).split(",")]
    r, g, b = (float(p) for p in parts[:3])
    a = float(parts[3]) if len(parts) > 3 else 1.0
    return r, g, b, a


def over(fg: Tuple[float, float, float, float],
         bg: Tuple[float, float, float, float]) -> Tuple[float, float, float, float]:
    """把带透明度的颜色合成到不透明底色上（CSS 变量大量使用 rgba）。"""
    a = fg[3]
    return (
        fg[0] * a + bg[0] * (1 - a),
        fg[1] * a + bg[1] * (1 - a),
        fg[2] * a + bg[2] * (1 - a),
        1.0,
    )


def luminance(color: Tuple[float, float, float, float]) -> float:
    def channel(value: float) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return (0.2126 * channel(color[0]) + 0.7152 * channel(color[1])
            + 0.0722 * channel(color[2]))


def contrast(fg: Tuple[float, float, float, float],
             bg: Tuple[float, float, float, float]) -> float:
    front = luminance(over(fg, bg))
    back = luminance(bg)
    lighter, darker = max(front, back), min(front, back)
    return (lighter + 0.05) / (darker + 0.05)


# (前景键, 背景键, 最低对比度, 用途说明)
# 阈值取值依据 WCAG 2.1：正文 4.5:1；弱化文字/占位属非文本或大字，取 3:1；
# 品牌色实心按钮上的白字取 3:1 —— #FE2C55 对白字本来就只有 3.7:1，
# 压暗到 4.5:1 会明显偏离抖音的品牌色，这是一处**有意为之**的取舍。
#
# v2（播控台材质）把背景从三档换成四档，所以井（bgWell）与浮起件（bgElevated）
# 这两档新背景必须各自过一遍正文/次级/弱化三档 —— 表格体现在落在井里，
# 只测 bgSurface 等于把整张表的文字对比度放养。
# 辅助青在 v2 只表「正在运行」，多是进度与短标签，不是正文，故对井取 3:1。
CONTRAST_RULES: Sequence[Tuple[str, str, float, str]] = (
    ("text1", "bgBase", 7.0, "正文 / 外壳底"),
    ("text1", "bgSurface", 7.0, "正文 / 面板"),
    ("text1", "bgElevated", 7.0, "正文 / 浮起件（表头、弹层）"),
    ("text1", "bgWell", 7.0, "正文 / 内凹井（表格体）"),
    ("text1", "inputBg", 7.0, "输入内容 / 输入井"),
    ("text2", "bgSurface", 4.5, "次级文字 / 面板"),
    ("text2", "bgWell", 4.5, "次级文字 / 井"),
    ("text3", "bgSurface", 3.0, "弱化文字与占位 / 面板"),
    ("text3", "bgWell", 3.0, "弱化文字与占位 / 井"),
    ("brandText", "bgSurface", 4.5, "品牌色当文字（导航选中、筛选标签）"),
    ("brandText", "bgElevated", 4.5, "品牌色文字 / 浮起件"),
    ("brandText", "brandSoft::bgSurface", 4.0, "品牌色文字 / 品牌浅底"),
    ("brandAlt", "bgSurface", 4.5, "辅助青当文字 / 面板"),
    ("brandAlt", "bgWell", 3.0, "辅助青 / 井（进度与运行标签，非正文）"),
    ("success", "bgSurface", 4.5, "成功态文字"),
    ("warning", "bgSurface", 4.5, "警告态文字"),
    ("error", "bgSurface", 4.5, "失败态文字"),
    ("info", "bgSurface", 4.5, "信息态文字"),
    ("onBrand", "brandBase", 3.0, "主按钮上的白字（品牌色取舍）"),
)


def resolve_background(spec: str, theme: Dict[str, Any]) -> Tuple[float, float, float, float]:
    """背景支持 `soft::base` 写法，表示"把 soft 叠在 base 上"。"""
    if "::" in spec:
        soft_key, base_key = spec.split("::", 1)
        base = parse_color(theme[base_key])
        return over(parse_color(theme[soft_key]), base)
    return parse_color(theme[spec])


def guard_contrast(tokens: Dict[str, Any]) -> None:
    section("【3】对比度（浅色主题最容易翻车，逐个算）")

    for mode in ("dark", "light"):
        theme = tokens["themes"][mode]
        label = "深色" if mode == "dark" else "浅色"
        bad: List[str] = []
        worst: List[Tuple[float, str]] = []
        for fg_key, bg_spec, threshold, purpose in CONTRAST_RULES:
            ratio = contrast(parse_color(theme[fg_key]), resolve_background(bg_spec, theme))
            worst.append((ratio, f"{fg_key} / {bg_spec}"))
            if ratio + 1e-9 < threshold:
                bad.append(f"{fg_key} on {bg_spec} = {ratio:.2f}:1 < {threshold}（{purpose}）")
        check(f"{label}主题的 {len(CONTRAST_RULES)} 组对比度都达标",
              not bad, "\n         " + "\n         ".join(bad))
        lowest = min(worst)
        print(f"         最低一组：{lowest[1]} = {lowest[0]:.2f}:1")


# ---------------------------------------------------------------- 【4】语义类对齐

def guard_theme_mapping(tokens: Dict[str, Any]) -> None:
    section("【4】语义类对齐（Tailwind @theme 里的变量必须有人注入）")

    entry = STYLE_ENTRY.read_text(encoding="utf-8")
    block = re.search(r"@theme\s+inline\s*\{(.*?)\n\}", entry, re.S)
    check("index.css 里有 @theme inline 映射块", block is not None)
    if not block:
        return

    applied = APPLY.read_text(encoding="utf-8")
    injected = set(re.findall(r'"(--[a-z0-9-]+)"\s*:', applied))
    mapped = re.findall(r"(--color-[a-z0-9-]+)\s*:\s*var\((--[a-z0-9-]+)\)", block.group(1))
    check("每个语义色都指向一个 CSS 变量", len(mapped) >= 15, f"只找到 {len(mapped)} 个")

    dangling = [f"{name} -> {target}" for name, target in mapped if target not in injected]
    check("语义类指向的变量都真的被注入了",
          not dangling, f"悬空引用：{dangling}（类名会解析成空值）")

    # 界面代码实际会用的语义类必须都在：少一个就是一个静默失效的类名
    names = {name[len("--color-"):] for name, _ in mapped}
    required = {
        "brand", "brand-text", "brand-soft", "alt",
        "base", "surface", "elevated", "hover", "active",
        "t1", "t2", "t3", "line", "ok", "warn", "err",
    }
    check("界面用到的语义色一个不少",
          required <= names, f"缺 {sorted(required - names)}")

    # 悬空 var() 是不报错的那种 bug：属性整条作废，元素静默退回继承值。
    # 日志箱写过一句 font-family: var(--font-ui)（令牌其实叫 --font-family），
    # 界面照常渲染，只是那行"非 mono"的说明其实还是 mono —— 截图看不出来。
    texts = {p: p.read_text(encoding="utf-8") for p in source_files()}
    known, prefixes = defined_vars(texts)
    dangling = sorted({
        f"{p.relative_to(ROOT).as_posix()}  var({var})"
        for p, text in texts.items()
        for var in VAR_REF.findall(strip_all_comments(text))
        if var not in known and not any(var.startswith(pre) for pre in prefixes)
    })
    check("没有悬空的 var() 引用（令牌写错一档是静默失效）",
          not dangling, "\n         " + "\n         ".join(dangling[:8]))


def guard_electron_bg(tokens: Dict[str, Any]) -> None:
    section("【5】跨进程一致（Electron 窗口底色 = 深色主题底色）")

    text = ELECTRON_MAIN.read_text(encoding="utf-8")
    match = re.search(r'const\s+WINDOW_BG\s*=\s*"(#[0-9a-fA-F]{6})"', text)
    check("main.js 里用 WINDOW_BG 常量而不是散落的字面量", match is not None)
    if not match:
        return
    expected = tokens["themes"]["dark"]["bgBase"].lower()
    check("窗口底色与 tokens.dark.bgBase 一致（不一致时缩放会闪色）",
          match.group(1).lower() == expected,
          f"main.js={match.group(1)} tokens={expected}")

    loose = re.findall(r'(?:backgroundColor:\s*|setBackgroundColor\()"(#[0-9a-fA-F]{6})"', text)
    check("没有绕过 WINDOW_BG 直接写底色的地方", not loose, f"发现 {loose}")


# ---------------------------------------------------------------- 【6】分层光效

INSPIRA_DIR = SRC / "components" / "inspira"

# 覆盖层组件的公共契约。少一条就不是"装饰层"了：
#   position: absolute + inset: 0  → 贴在宿主上，不参与布局
#   pointer-events: none           → 不吃宿主的点击（漏了整块面板点不动）
#   border-radius: inherit         → 圆角跟宿主，不另起一套
OVERLAY_CONTRACT = ("position: absolute", "inset: 0", "pointer-events: none", "border-radius: inherit")

# 背景层组件是覆盖层的一个子类：它们贴的是**整个窗口**，不是某个宿主，
# 所以 inset / 圆角这两条没有意义。共同点只有一条 —— 绝对定位 + 不吃点击。
BACKDROP_COMPONENTS = {"ParticlesBackground"}
BACKDROP_CONTRACT = ("position: absolute", "pointer-events: none")

# 长在主人身上的两个例外：它们改的是字，不是贴在表面上的膜，必须包内容。
TEXT_COMPONENTS = {"TextShimmer", "NumberTicker"}

# 一眼"营销页"的那一族：它们表的是氛围，不表"这台机器的状态"。
# 方案 §6.2 把极光带请出了背景层，这条守卫负责请柬不再被退回 ——
# 组件文件与挂载点一起查，抄回来又挂着照样红。
#
# P12 从名单里**只摘掉 Particles/Particle**：用户点名要背景层的粒子场
# （「背景不要有静态的方格了，改成用 inspira-ui 的动态背景 Particles Background」）。
# 原名单把它们一起禁掉的理由是"这类组件要 motion-v 或 GSAP，为一层背景不值"
# （D96）—— 那条理由针对的是**装包**，而这里抄的是零依赖的画布直写，不成立。
# 其余照旧禁：极光、流星、霓虹边、3D 卡、dock 表的是另一种东西（"这页很酷"），
# 跟"这台机器通不通"没有关系。
BANNED_EFFECTS = (
    "AuroraBand", "Aurora", "Meteor", "Meteors",
    "NeonBorder", "Card3D", "Dock", "HtmlInCanvas", "Lamp", "WobbleCard",
)

# 每种光允许落在哪些文件 —— 这张表就是"光效预算"本身。
# 分层的意义不是"能多挂几种光"，而是每一层只负责一件事：
#   背景层管坐标系与氛围（P12 起是一片粒子场 + 四周收暗，五页共用，
#                不跟路由重绘；它是**唯一**允许常驻跑帧的装饰，见 AMBIENT_ANIMATION）
#   面板层管轮廓（GlowBorder 给可停留的卡片一圈边光）
#   元素层管动作（BorderBeam 只给走带条、TextShimmer 只给页头标题、
#                NumberTicker 只给会变的计数）
#   仪表层管"这台机器通不通"（AnimatedBeam 的束流只骑在标题栏流水线的当前那一段）
#   发射层管"该按了"（GlowingInput 的边=键盘在这儿、ShimmerButton 的扫光=主操作）
#   空态层管"这儿还没有东西"（Sparkles 撒完就停）
#   影像层管"这一格里有东西"（GlareCard 的镀膜只在封面网格上，表格里不镀膜 ——
#                同一份数据换摆法时，光跟着"能不能点开画面"走，不跟着视图走；
#                AnimatedTooltip 的浮卡补的是紧凑档封面底下写不下的那行字）
# 串层就是失控：走带条的光一旦进了某个页面，那一页和其余页就不是一套皮了。
EFFECT_HOSTS: Dict[str, Tuple[str, ...]] = {
    "ParticlesBackground": ("components/AppBackground.vue",),
    "BorderBeam": ("components/TaskBar.vue",),
    "CardSpotlight": ("layouts/AppShell.vue",),
    # 封面网格抽成了 components/MediaGrid.vue，影像层的落点跟着它走 ——
    # 记录页的「封面」视图与媒体库共用这一份，两个调用点各写一遍必然漂。
    "GlareCard": ("components/MediaGrid.vue",),
    "GlowBorder": (
        "views/AuthorListView.vue",
        "views/RecordsView.vue",
        "views/SettingsView.vue",
    ),
    "TextShimmer": (
        "views/AuthorListView.vue",
        "views/RecordsView.vue",
        "views/SettingsView.vue",
        "views/MediaView.vue",
    ),
    "NumberTicker": (
        "views/AuthorListView.vue",
        "views/RecordsView.vue",
        "views/MediaView.vue",
    ),
    # 流水线从主页搬进标题栏（P8），束流的宿主跟着搬进 StatusPipeline。
    "AnimatedBeam": ("components/StatusPipeline.vue",),
    # 空态星尘跟着"还没有东西"那句走：主页的封面带搬去了媒体库。
    "Sparkles": ("views/MediaView.vue",),
    "GlowingInput": (
        "views/HomeView.vue",
        # 清单页的搜索框也等键盘：追光的边说的是"敲这儿"，不是"这是首页"。
        # 它在那儿只吃 200px 宽、半径收到 90，不会把页头变成第二个命令带。
        "views/AuthorListView.vue",
    ),
    "ShimmerButton": ("views/HomeView.vue",),
    # 浮卡是为"格子底下写不下的那行字"做的：紧凑档的封面不写字，靠它补回来。
    "AnimatedTooltip": ("components/MediaGrid.vue",),
}

# 挂了覆盖层的宿主类名。覆盖层是 position:absolute，宿主没有 position:relative
# 时它会一路找到 fixed 的背景层，边光直接框住整个窗口。
RELATIVE_HOSTS = (
    ("components/TaskBar.vue", ".transport"),
    ("components/StatusPipeline.vue", ".pipeline"),   # AnimatedBeam 贴在流水线上面
    ("views/MediaView.vue", ".media-empty"),          # Sparkles 只在空态那一格里撒
    ("components/inspira/GlowingInput.vue", ".glowing-input"),
    ("components/inspira/AnimatedTooltip.vue", ".tooltip-host"),
    ("components/inspira/GlareCard.vue", ".glare-card"),
    ("views/AuthorListView.vue", ".table-card"),
    ("views/RecordsView.vue", ".table-card"),
    ("views/SettingsView.vue", ".panel"),
)

# 允许"不靠交互就一直跑"的文件。超出这个集合就多烧一份合成帧 ——
# 窗口里还开着数据表和内置浏览器，常驻动画的数量是性能预算，不是审美偏好。
# 名单里这几个都是**声明着 `infinite` 但自己停在 `paused`** 的（主按钮扫光、
# 面板描边），真跑不跑由上面对应的检查逐条验；`TextShimmer` 自 P7 起改成
# "扫一次就停"，连 `infinite` 都没有了，所以不在这里。
#
# 这张表只覆盖 **CSS 的 `animation: … infinite`**（下面那条正则扫的就是它）。
# P12 起背景层有一份**真的常驻跑帧**的动画（粒子场），它是 JS 的 rAF 循环，
# 正则扫不到 —— 所以它由紧跟着的一条源码级检查单独钉（停得住的三条），
# 不在这张表里装样子。
AMBIENT_ANIMATION = {
    "components/inspira/BorderBeam.vue",
    "components/inspira/GlowBorder.vue",
    "components/inspira/ShimmerButton.vue",  # 声明着 infinite，组件自己停在 paused
    "layouts/AppShell.vue",                  # 更新入口那颗呼吸点
}


def src_text(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


def dynamic_mounts(text: str) -> set:
    """`:is="…"` 表达式里出现的组件名（PascalCase）。

    动态挂载（`<component :is="dense ? AnimatedTooltip : GlareCard">`）里没有
    `<GlareCard` 这种字面量，只按静态写法扫会把它误判成"孤儿组件 + 白名单死条目"
    —— 媒体库的紧凑档就是这么挂的（P8 抽 MediaGrid 时踩到）。
    只从 `:is` 的表达式里取 PascalCase 词，调用方再与已知组件名取交集，
    所以这一步不会放过任何一种真实存在的光效组件。
    """
    names: set = set()
    for expr in re.findall(r':is="([^"]+)"', text):
        names |= set(re.findall(r"\b([A-Z][A-Za-z0-9]+)\b", expr))
    return names


def css_rule(text: str, selector: str) -> Optional[str]:
    """取某条 CSS 规则的正文，找不到返回 None。

    只按 `选择器 {` 定位，所以 `.panel` 不会误命中 `.panel.compact` 或
    `.panel-body`（后面紧跟的不是空白也不是花括号）。
    """
    match = re.search(rf"{re.escape(selector)}\s*\{{(.*?)\n\}}", text, re.S)
    return match.group(1) if match else None


def guard_effects() -> None:
    section("【6】分层光效（落点白名单 / 覆盖层契约 / 常驻动画预算）")

    shell = src_text("layouts/AppShell.vue")
    bg = src_text("components/AppBackground.vue")
    entry = strip_css_comments(STYLE_ENTRY.read_text(encoding="utf-8"))

    # ---- 6.1 背景层接线 ----
    check("背景层挂在外壳根上，且根节点建了 stacking context（否则负 z-index 会钻到外壳底色下面）",
          "<AppBackground />" in shell and "isolate" in shell)
    check("背景层不接点击、落在面板底色之下（z-index 为负）",
          "pointer-events: none" in bg and "z-index: -1" in bg)
    check("背景层只剩两层：粒子场 + 四周收暗（极光带与两团光晕已请出去）",
          "<ParticlesBackground" in bg and "app-bg-vignette" in bg
          and "glow-brand" not in bg and "glow-alt" not in bg and "Aurora" not in bg)
    check("背景层只吃令牌变量，不自己调色",
          "var(--vignette)" in bg
          and 'default: "var(--particle)"'
          in src_text("components/inspira/ParticlesBackground.vue"))

    # ---- 6.1b 侧栏账号位：全站唯一一处站外取图，两条契约钉在源码上 ----
    # 这两条都只在真机上看得见（图要么有要么是块破洞），e2e 那边没有账号头像可画，
    # 只能钉源码。理由按 2026-10-07 的实测写：头像直链是**签名地址、约 47 小时后失效**
    # （所以必须有 @error 的退路，还要能带 force 再要一张）；而 Referer 那条防盗链规则
    # 管的是作品 CDN，头像带不带 Referer 都回 200 —— no-referrer 是"不把本机源递给
    # 第三方"的隐私默认，别把它当成绕风控的开关（那样下一个人会不敢删它）。
    check("账号头像带 no-referrer（不把本机源递给第三方 CDN）",
          'referrerpolicy="no-referrer"' in shell and "account-photo" in shell)
    check("直链坏了回落到字母章，并向内核追要一张新的（签名地址约 47 小时过期）",
          "@error=" in shell and "avatarBroken" in shell and "account-avatar" in shell
          and 'force: true' in shell)
    check("账号位不再挂 tooltip（那串读数撤下了图标轨）",
          "accountTip" not in shell)
    # 站外取图只放开"账号自己那张脸"这一处；媒体墙那条禁令照旧由 e2e 的 bad 判据守。
    hardcoded = [p.relative_to(SRC).as_posix() for p in list(SRC.rglob("*.vue"))
                 + list(SRC.rglob("*.js"))
                 if re.search(r'src="https?://(?!127\.0\.0\.1)', p.read_text(encoding="utf-8"))]
    check("界面里不许写死站外图片地址（画面一律走内核或绑定变量）",
          hardcoded == [], str(hardcoded))

    # ---- 6.1c 撞见人机验证：状态要报对名字，还要把浏览器推出来 ----
    # e2e 那侧能验的是"内嵌浏览器自己弹出来 + 原因上了屏"（见 interface.py 的
    # waiting_captcha 两项），但**那颗胶囊的头一个词**在桩里没有真内核，会退成
    # 「内核未连接」（connected 由 health / EventSource 决定，不是 task.state），
    # 所以"waiting_captcha → 等待验证"这条映射只能在源码上钉。
    # 另一半更要紧：这个状态**自己**要触发 openBrowser，否则用户看到验证页面在
    # 等，却不知道去哪儿动手（用户 2026-10-07 点名的就是这个）。
    task_store = src_text("stores/task.js")
    check("waiting_captcha 有中文状态名（不是把内核的英文取值直接画给用户）",
          'waiting_captcha: { text: "等待验证"' in shell)
    check("内核报 waiting_captcha 时界面自己把内嵌浏览器推出来",
          'payload.state === "waiting_captcha"' in task_store
          and 'openBrowser(payload.state === "waiting_captcha" ? "captcha" : "login")'
          in task_store)

    # ---- 6.2 组件契约：抄改 Inspira 时必须守住的三条 ----
    comps = sorted(INSPIRA_DIR.glob("*.vue"))
    check(f"inspira 目录有组件（当前 {len(comps)} 个）", bool(comps))

    # 方案 §6.2 的"明确不用"。写进守卫而不是只写在文档里，是因为这类组件
    # 最好抄 —— registry 上一个 json 就到手，靠自觉守不住第二次。
    banned_files = [p.name for p in comps if p.stem in BANNED_EFFECTS]
    banned_hosts = []
    for path in SRC.rglob("*.vue"):
        if INSPIRA_DIR in path.parents:
            continue
        text = path.read_text(encoding="utf-8")
        dynamic = dynamic_mounts(text)
        for name in BANNED_EFFECTS:
            if f"<{name}" in text or name in dynamic:
                banned_hosts.append(
                    f"{path.relative_to(SRC).as_posix()} 挂了 <{name}>")
    check("禁用名单没有翻案（极光 / 粒子 / 流星 / 霓虹边 / 3D 卡 / dock 表的是营销页）",
          not banned_files and not banned_hosts,
          "；".join(banned_files + banned_hosts))

    ts_offenders = [
        p.name for p in comps
        if 'lang="ts"' in p.read_text(encoding="utf-8")
        or "<script setup>" not in p.read_text(encoding="utf-8")
    ]
    check("全部组件是纯 JS（项目没有 tsconfig，Inspira 原件的 TS 必须剥掉）",
          not ts_offenders, "带 TS 的：" + ", ".join(ts_offenders))

    motion_offenders = [
        p.name for p in comps
        if "@keyframes" in p.read_text(encoding="utf-8")
        and "prefers-reduced-motion" not in p.read_text(encoding="utf-8")
    ]
    check("会自己动的组件都遵守 prefers-reduced-motion",
          not motion_offenders, "漏掉的：" + ", ".join(motion_offenders))

    # 覆盖层 = 贴在宿主上的装饰层。它一旦包了内容，就越过"组件外观只走
    # Naive themeOverrides"那条线去改控件长相；漏了 pointer-events 更狠 ——
    # 一层透明的膜盖住整块面板，底下所有按钮全点不动。
    overlay_offenders = []
    for path in comps:
        text = path.read_text(encoding="utf-8")
        if path.stem in TEXT_COMPONENTS or "<slot" in text:
            continue
        contract = BACKDROP_CONTRACT if path.stem in BACKDROP_COMPONENTS else OVERLAY_CONTRACT
        missing = [k for k in contract if k not in text]
        if missing:
            overlay_offenders.append(f"{path.name} 缺 {' / '.join(missing)}")
    check("覆盖层组件一律不包内容、不吃点击（宿主层还要贴边与跟圆角）",
          not overlay_offenders, "\n         " + "\n         ".join(overlay_offenders))

    # ---- 6.3 落点白名单：每种光只许出现在名单内的文件里 ----
    comp_stems = {p.stem for p in comps}
    used: set = set()
    mounted: set = set()
    stray = []
    for path in SRC.rglob("*.vue"):
        if INSPIRA_DIR in path.parents:
            continue
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(SRC).as_posix()
        # 静态 `<X` 与动态 `:is="… X …"` 都算挂上了（见 dynamic_mounts 的说明）
        here = {stem for stem in comp_stems if f"<{stem}" in text}
        here |= (dynamic_mounts(text) & comp_stems)
        mounted.update(here)
        for name, allowed in EFFECT_HOSTS.items():
            if name not in here:
                continue
            used.add(name)
            if rel not in allowed:
                stray.append(f"{rel} 用了 <{name}>（只许在 {' / '.join(allowed)}）")
    check("光效落点没有越界（背景层不外溢，元素层不铺满四页）",
          not stray, "\n         " + "\n         ".join(stray))

    unwired = sorted(set(EFFECT_HOSTS) - used)
    check("白名单里没有死条目（登记过的光效都真的挂在某处）",
          not unwired, "没人用的：" + ", ".join(unwired))

    # 抄来的组件必须真挂上。目录里躺一个没人用的文件比压根没有更糟 ——
    # 下一个人会以为它是这套皮的一部分，照着它再抄第五处光。
    orphans = sorted(comp_stems - mounted)
    check("inspira 里没有没人挂载的孤儿组件",
          not orphans, "孤儿：" + ", ".join(orphans))

    # 覆盖层靠 position:absolute 贴宿主；宿主漏写 position:relative 时，
    # 绝对定位会一路找到 fixed 的背景层，边光直接框住整个窗口。
    host_offenders = []
    for rel, selector in RELATIVE_HOSTS:
        block = css_rule(src_text(rel), selector)
        if block is None or "position: relative" not in block:
            host_offenders.append(f"{rel} 的 {selector}")
    check("挂覆盖层的宿主都声明了 position: relative",
          not host_offenders, "\n         " + "\n         ".join(host_offenders))

    # ---- 6.4 常驻动画预算 ----
    ambient = []
    for path in source_files():
        text = path.read_text(encoding="utf-8")
        if re.search(r"animation\s*:[^;]*\binfinite\b", text):
            ambient.append(path.relative_to(SRC).as_posix())
    extra = sorted(set(ambient) - AMBIENT_ANIMATION)
    check("无限循环的动画只在预算内那几处（边光 + 主按钮扫光 + 更新呼吸点）",
          not extra, "多出来的：" + ", ".join(extra))

    # P12：背景层那片粒子场是全站**唯一**允许常驻跑帧的装饰（用户点名要）。
    # 它是 rAF 循环，上面那条 CSS 正则扫不到，所以单钉 —— 这一层铺满整个窗口，
    # 只要有一条不成立，它就会在最小化、切后台、"减动效"打开之后接着烧，
    # 或者在 4K 全屏上把 CPU 吃满：
    #   ① 窗口不可见就停（visibilitychange）② 减动效只画一帧
    #   ③ 密度按面积封顶（props.max）④ 内部绘制分辨率封顶（MAX_PIXELS）
    #   ⑤ 帧率封顶（FRAME_GAP）—— ④⑤ 是 P13 加的：账单原本随画布面积走，
    #      而"全屏下更明显"说的就是这件事。
    part = src_text("components/inspira/ParticlesBackground.vue")
    check("粒子背景跑得省也停得住（不可见就停 / 减动效只画一帧 / 密度与分辨率封顶 / 30fps）",
          "visibilitychange" in part and "reducedMotion" in part
          and "props.max" in part and "requestAnimationFrame" in part
          and "MAX_PIXELS" in part and "FRAME_GAP" in part)
    # 常驻动画的预算由各组件自己在 scoped 块里守住：主按钮的扫光默认 paused、
    # 指针经过才 running。旧的全局 `.sheen` 规则已连着 SheenSweep 组件一起删掉
    # —— 全局规则要抢过 scoped 得带 !important，组件自己声明更老实。
    shimmer = src_text("components/inspira/ShimmerButton.vue")
    check("扫光默认停住、只在指针经过时跑（否则每个宿主都在白烧帧）",
          "animation-play-state: paused" in shimmer
          and "animation-play-state: running" in shimmer)

    # 面板描边与标题流光同上（P7 收尾）。这三条合起来才是方案 §6.3 那句
    # "运行前常驻动画 = 0 个"的可执行形态：静态截图验不出来，只能按源码钉。
    glow = src_text("components/inspira/GlowBorder.vue")
    check("面板描边平时不转（GlowBorder 停在 paused，由宿主 hover / 聚焦放行）",
          "animation-play-state: var(--gb-play, paused)" in glow
          and "--gb-play: running" in entry)
    text_shimmer = src_text("components/inspira/TextShimmer.vue")
    check("标题流光只扫一次（扫完摘掉渐变，字回到实色）",
          not re.search(r"animation\s*:[^;]*\binfinite\b", text_shimmer)
          and "animationend" in text_shimmer
          and ".text-shimmer.is-done" in text_shimmer)
    # SFC 的 scoped 样式是**无分层**的独立文件，@layer 里的规则抢不过它，
    # 所以 hover 点亮这种跨文件规则必须带 !important，否则是死代码。
    check("hover 点亮规则带 !important（SFC scoped 样式无分层，抢不过就是死代码）",
          "opacity: var(--gb-hot) !important" in entry)

    # ---- 6.5 主页只剩一行，流水线搬进标题栏 ----
    # 旧口径"三段式主控段"（命令带 + 状态带 + 封面带）于 2026-10-07 拆开：
    # 状态带（三格 + 四节点流水线）搬进**标题栏** —— 那条线说的是"这台机器的通路
    # 通不通"，跟当前在看哪一页无关，塞在主页里等于其余四页全都看不到它；
    # 封面带（刚刚下好）独立成**媒体库**页。主页于是回到一行发射台（D101）。
    home = src_text("views/HomeView.vue")
    home_effects = sorted(n for n in EFFECT_HOSTS if f"<{n}" in home)
    check("主页的光效只剩发射台那一档（输入框追光 + 主按钮扫光）",
          set(home_effects) <= {"GlowingInput", "ShimmerButton"},
          "主页上的光效：" + ", ".join(home_effects))
    check("主页只剩一行（粘贴 / 识别 / 发射），旧的封面带与状态带都不在",
          'data-test="home-command"' in home
          and 'data-test="home-strip"' not in home
          and 'data-test="home-status"' not in home
          and "<AnimatedBeam" not in home and "<Sparkles" not in home)
    check("发射台在窗口里垂直居中（大屏下不留一坨贴顶的内容）",
          "margin: auto" in home and "display: flex" in home)

    pipe = src_text("components/StatusPipeline.vue")
    check("流水线挂在标题栏上（任何一页都看得到这台机器通不通）",
          "<StatusPipeline" in shell and 'data-test="pipeline"' in pipe)
    check("流水线只许一道束流（常驻动画预算：运行中走带条 1 + 流水线 1）",
          pipe.count("<AnimatedBeam") == 1, f"实际 {pipe.count('<AnimatedBeam')} 处")
    check("束流由 leg 决定挂哪一段，不是每段都画",
          'v-if="leg >= 0' in pipe)
    check("三格状态折进了节点（内核 / 浏览器自带状态，登录态归侧栏账号位）",
          "session.connected" in pipe and "browser.attached" in pipe
          and "home-cell-" not in home)
    # 2026-10-07 用户："这里不用文字显示状态，在线和已接管去掉"。
    # 状态只留在点的颜色（tone-ok / tone-err / tone-idle）与原生 title 里 ——
    # 四个节点里只有两个承载状态，写成词就成了"两个带尾巴、两个光秃秃"。
    check("流水线不用文字表状态（状态由点承担，词只留在 title 里）",
          "node-state" not in pipe and 'class="node-label"' in pipe)
    # 「落盘」那一段的输入是 task.state === 'downloading'，而这条状态 2026-10-07
    # 之前内核一次都没发过（只有测试桩在发）→ 束流永远停在第二段。这里钉住
    # 内核真的会发它，别让它再退回"只在桩里存在"。
    check("内核真的会发 downloading（流水线'落盘'那一段靠它亮）",
          'state("downloading"' in COLLECT_PY.read_text(encoding="utf-8"))


def main() -> int:
    print("=" * 62)
    print("界面样式守卫（设计系统唯一来源）")
    print("=" * 62)

    tokens = load_tokens()
    guard_sources()
    guard_tokens(tokens)
    guard_contrast(tokens)
    guard_theme_mapping(tokens)
    guard_electron_bg(tokens)
    guard_effects()

    return summary()


if __name__ == "__main__":
    sys.exit(main())
