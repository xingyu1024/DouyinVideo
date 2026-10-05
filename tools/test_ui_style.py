# -*- coding: utf-8 -*-
"""
界面样式守卫：把「设计系统只有一处来源」这条规则变成可执行的检查。

为什么需要它：UI 重构最容易退化的不是功能，而是样式。半年后有人在某个 .vue 里
写一句 `color: #FE2C55`，界面看着没坏，但主题切换、对比度、令牌流转全部悄悄失效，
等到有人发现"浅色主题下这个字看不见"时，已经找不到是哪一处漏的。

四组检查：
  【1】源码守卫   色值字面量 / 字号 / 旧版自研类名 / Tailwind preflight
  【2】令牌流转   深色与浅色键集合必须对齐；tokens 里定义的键必须真的被注入
  【3】对比度     关键前景/背景组合的 WCAG 对比度阈值（浅色主题最容易翻车）
  【4】语义类对齐 Tailwind @theme 里映射的每个 CSS 变量都必须有人注入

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

sys.path.insert(0, str(ROOT))

from tools.testkit import check, section, summary  # noqa: E402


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
    found = shutil.which("node")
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
CONTRAST_RULES: Sequence[Tuple[str, str, float, str]] = (
    ("text1", "bgBase", 7.0, "正文 / 页面底色"),
    ("text1", "bgSurface", 7.0, "正文 / 卡片"),
    ("text2", "bgSurface", 4.5, "次级文字 / 卡片"),
    ("text3", "bgSurface", 3.0, "弱化文字与占位"),
    ("brandText", "bgSurface", 4.5, "品牌色当文字（导航选中、筛选标签）"),
    ("brandText", "brandSoft::bgSurface", 4.0, "品牌色文字 / 品牌浅底"),
    ("brandAlt", "bgSurface", 4.5, "辅助青当文字（进度、成功点缀）"),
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


def guard_skeleton() -> None:
    section("【6】科技感骨架（背景层 / 流光 / 追光的接线与护栏）")
    shell = (SRC / "layouts" / "AppShell.vue").read_text(encoding="utf-8")
    bg = (SRC / "components" / "AppBackground.vue").read_text(encoding="utf-8")
    beam = (SRC / "components" / "inspira" / "BorderBeam.vue").read_text(encoding="utf-8")
    spot = (SRC / "components" / "inspira" / "CardSpotlight.vue").read_text(encoding="utf-8")
    pat = (SRC / "components" / "inspira" / "PatternBackground.vue").read_text(encoding="utf-8")
    check("背景层挂在外壳根上，且根节点建了 stacking context（否则负 z-index 会钻到外壳底色下面）",
          "<AppBackground />" in shell and "isolate" in shell)
    check("背景层不接点击、落在面板底色之下（z-index 为负）",
          "pointer-events: none" in bg and "z-index: -1" in bg)
    check("背景层只吃令牌变量，不自己调色",
          "var(--glow-brand)" in bg and "var(--glow-alt)" in bg
          and "var(--grid-line)" in pat)

    for name, text in (("BorderBeam", beam), ("CardSpotlight", spot), ("PatternBackground", pat)):
        check(f"{name} 是纯 JS 组件（项目没有 tsconfig，Inspira 原件的 TS 必须剥掉）",
              'lang="ts"' not in text and "<script setup>" in text)
    check("会自己动的组件都遵守 prefers-reduced-motion",
          all("prefers-reduced-motion" in text for text in (beam, pat)))
    check("流光只挂在任务条上（正在干活才亮，不做满屏霓虹）",
          "<BorderBeam" in (SRC / "components" / "TaskBar.vue").read_text(encoding="utf-8"))
    check("追光挂在侧栏导航与账号卡上，而不是铺满四页",
          shell.count("<CardSpotlight />") >= 2)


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
    guard_skeleton()

    return summary()


if __name__ == "__main__":
    sys.exit(main())
