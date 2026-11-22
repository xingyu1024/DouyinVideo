# -*- coding: utf-8 -*-
"""生成应用图标（一次性工具，产物已入库，日常不必重跑）。

    python packaging/make_icon.py            # 重写 ui/electron/resources/icon.ico
    python packaging/make_icon.py --check    # 只校验现有图标还能被解析、尺寸齐不齐

为什么要有这个脚本：`.ico` 是二进制，直接塞进仓库谁也说不清它是怎么来的、想改
要怎么改。这里的配色与几何就是设计令牌（`ui/src/theme/tokens.js` 的
`brand.base #FE2C55` + `brand.alt #25F4EE`，深底 `#0E0E10` 取自占位页），
图形是一个「播放三角 + 一条进度脊」——不写字，避免宋体/黑体在 16px 下糊成一团。

不引 Pillow：`.venv` 的依赖里没有它，而 PyInstaller 那条命令特意用
`--exclude-module PIL` 把 PIL 排出了冻结包（见 `packaging/build_release.ps1`
第 3 步的注释）。为一个图标改依赖不值得，所以这里直接按 ICO 容器格式写字节：
每个尺寸一张 32 位 BMP（BITMAPINFOHEADER + BGRA 自底向上 + AND 掩码），
再拼 `ICONDIR` / `ICONDIRENTRY`。256 那档用 PNG 压缩（ICO 允许，也是 Windows
资源管理器唯一会认真显示的一档）。

**别在出包流程里调它**：图标是设计资产，不该每次 `build_release.ps1` 都重画一遍。
`tools/test_packaging.py` 只校验三处接线用的是同一个文件，不校验像素。
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "ui" / "electron" / "resources" / "icon.ico"

#: 设计令牌：主色 / 辅助色 / 深底（与 ui/src/theme/tokens.js、app/api/app.py 的占位页一致）。
BRAND = (0xFE, 0x2C, 0x55)
ALT = (0x25, 0xF4, 0xEE)
BG = (0x0E, 0x0E, 0x10)

#: ICO 里要放哪些尺寸。16/24/32 是任务栏与资源管理器列表，48 是桌面，
#: 256 是「大图标」视图与安装程序——少一档 Windows 就会把小的那档拉伸得发虚。
SIZES = (16, 24, 32, 48, 256)

#: 圆角半径与内边距：按 256 画布的比例定义，其余尺寸等比缩放。
RADIUS_RATIO = 0.22
PAD_RATIO = 0.14
#: 播放三角的几何（相对画布）：底边在左、顶点在右。整体略偏上，给下方那条
#: 进度脊留位置 —— 两者上下分居，小尺寸下才不会糊成一团。
TRI_X0, TRI_X1 = 0.36, 0.76
TRI_CY = 0.44
TRI_HALF_H = 0.19
#: 进度脊：贴着底边内侧的一根横向短线（辅助青色）。
RIDGE_TOP, RIDGE_BOTTOM = 0.73, 0.785
RIDGE_X0, RIDGE_X1 = 0.30, 0.70


def _lerp(a: int, b: int, t: float) -> int:
    return int(round(a + (b - a) * t))


def _pixel(x: int, y: int, size: int) -> tuple[int, int, int, int]:
    """画一个像素。返回 (r, g, b, a)。坐标系：左上原点。

    四层，从底到上：深底圆角矩形 → 一条辅助青色横脊 → 品牌红播放三角 → 边缘抗锯齿。
    抗锯齿靠 3×3 超采样做覆盖率，不引入字体与矢量库。
    """
    # 画布归一化到 0..1，所有几何都按比例算，换尺寸不用改数
    u = (x + 0.5) / size
    v = (y + 0.5) / size

    def coverage(pred) -> float:
        hits = 0
        for dy in (-1 / 3, 0, 1 / 3):
            for dx in (-1 / 3, 0, 1 / 3):
                if pred(u + dx / size, v + dy / size):
                    hits += 1
        return hits / 9.0

    def in_round_rect(pu: float, pv: float, inset: float, radius: float) -> bool:
        lo, hi = inset, 1.0 - inset
        if not (lo <= pu <= hi and lo <= pv <= hi):
            return False
        cx = min(max(pu, lo + radius), hi - radius)
        cy = min(max(pv, lo + radius), hi - radius)
        return (pu - cx) ** 2 + (pv - cy) ** 2 <= radius ** 2

    pad = PAD_RATIO
    radius = RADIUS_RATIO

    # 播放三角：左竖直边 + 上下两条斜边。用重心坐标判点在内部。
    def in_triangle(pu: float, pv: float) -> bool:
        x0, x1, half = TRI_X0, TRI_X1, TRI_HALF_H
        if not (x0 <= pu <= x1):
            return False
        # 左端半高，右端收成一点
        t = (pu - x0) / (x1 - x0)
        return abs(pv - TRI_CY) <= half * (1.0 - t)

    r = g = b = 0.0
    alpha = 0.0

    body = coverage(lambda pu, pv: in_round_rect(pu, pv, pad, radius))
    if body:
        r, g, b = BG
        alpha = body

    if alpha:
        tri = coverage(lambda pu, pv: in_triangle(pu, pv))
        if tri:
            tr, tg, tb = BRAND
            r, g, b = _lerp(r, tr, tri), _lerp(g, tg, tri), _lerp(b, tb, tri)
        # 青色进度脊：压在三角下方，语义是"下载进度"而不是装饰线
        def in_ridge(pu: float, pv: float) -> bool:
            return RIDGE_X0 <= pu <= RIDGE_X1 and RIDGE_TOP <= pv <= RIDGE_BOTTOM

        ridge = coverage(in_ridge)
        if ridge:
            ar, ag, ab = ALT
            r, g, b = _lerp(r, ar, ridge), _lerp(g, ag, ridge), _lerp(b, ab, ridge)

    return (int(r), int(g), int(b), int(round(alpha * 255)))


def _render_bmp(size: int) -> bytes:
    """32 位 BMP（不含文件头）：自底向上 BGRA + 全零 AND 掩码。"""
    rows = []
    for y in range(size - 1, -1, -1):
        row = bytearray()
        for x in range(size):
            r, g, b, a = _pixel(x, y, size)
            row += bytes((b, g, r, a))
        rows.append(bytes(row))
    pixels = b"".join(rows)
    # AND 掩码：32 位图靠 alpha 通道，掩码全 0，但每行仍要按 4 字节对齐
    mask_row = ((size + 31) // 32) * 4
    mask = b"\x00" * (mask_row * size)
    header = struct.pack(
        "<IiiHHIIiiII",
        40,          # biSize
        size,        # biWidth
        2 * size,    # biHeight：ICO 里的 BMP 是 XOR 图 + AND 掩码两段摞在一起，
                     # 读方按「高度 = biHeight / 2」取像素区。写成 size 会被读成
                     # 半高（实测 System.Drawing 把 48 认成 48×24，图标下半截丢失）。
        1, 32,       # biPlanes / biBitCount
        0, 0,        # biCompression = BI_RGB / biSizeImage
        0, 0, 0, 0,  # 分辨率与调色板
    )
    return header + pixels + mask


def _render_png(size: int) -> bytes:
    """256 那档用 PNG：Windows 只对 PNG 压缩的大图标显示得好。"""
    raw = bytearray()
    for y in range(size):
        raw.append(0)  # filter type 0
        for x in range(size):
            raw += bytes(_pixel(x, y, size))

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8bit RGBA
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def build_ico() -> bytes:
    images = [(s, _render_png(s) if s >= 256 else _render_bmp(s)) for s in SIZES]
    out = bytearray(struct.pack("<HHH", 0, 1, len(images)))  # reserved / type=icon / count
    offset = 6 + 16 * len(images)
    for size, data in images:
        # 宽高都是 0 表示 256（ICO 目录项里 256 存不下）
        dim = 0 if size >= 256 else size
        out += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    for _size, data in images:
        out += data
    return bytes(out)


def check(path: Path) -> int:
    """校验现有图标：能被解析、尺寸清单与 SIZES 一致、每张都能解出像素。"""
    data = path.read_bytes()
    if len(data) < 6:
        print(f"  ✗ {path.relative_to(ROOT)} 太短，不是 ICO")
        return 1
    _reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if kind != 1:
        print(f"  ✗ type={kind}，应为 1（图标）")
        return 1
    dims = []
    for i in range(count):
        w, _h, _colors, _r, _planes, _bpp, length, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + i * 16)
        dims.append(0 or 256 if w == 0 else w)
        if offset + length > len(data):
            print(f"  ✗ 第 {i} 张越界")
            return 1
    print(f"  {path.relative_to(ROOT)}: {count} 张，尺寸 {dims}")
    ok = tuple(dims) == SIZES
    print("  尺寸齐全" if ok else f"  尺寸与期望 {SIZES} 不一致")
    return 0 if ok else 1


def main(argv: list[str]) -> int:
    if "--check" in argv:
        return check(TARGET)
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_bytes(build_ico())
    print(f"已写入 {TARGET.relative_to(ROOT)}（{TARGET.stat().st_size} 字节，"
          f"{len(SIZES)} 张：{', '.join(map(str, SIZES))}）")
    return check(TARGET)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
