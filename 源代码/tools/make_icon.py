# -*- coding: utf-8 -*-
"""生成程序图标 app.ico（纯标准库：4 倍超采样绘制 + PNG 编码）。

图形含义：深蓝底 + 通信波形（遥测曲线）+ 二进制位柱（报文），
配色沿用界面主色 #12467e / #0b5fa5。
"""

from __future__ import annotations

import os
import struct
import zlib

SS = 4                      # 超采样倍数
SIZES = (16, 24, 32, 48, 64, 128, 256)

TOP = (18, 70, 126)         # #12467e
BOTTOM = (11, 95, 165)      # #0b5fa5
WAVE = (255, 255, 255)
BAR = (140, 220, 255)
ACCENT = (76, 217, 140)


def _rounded_rect(x, y, w, h, r, px, py):
    """点 (px,py) 是否落在圆角矩形内（像素坐标为归一化 0..1）。"""
    if px < x or px > x + w or py < y or py > y + h:
        return False
    for cx, cy in ((x + r, y + r), (x + w - r, y + r),
                   (x + r, y + h - r), (x + w - r, y + h - r)):
        if ((px < x + r and py < y + r and (cx, cy) == (x + r, y + r)) or
                (px > x + w - r and py < y + r and (cx, cy) == (x + w - r, y + r)) or
                (px < x + r and py > y + h - r and (cx, cy) == (x + r, y + h - r)) or
                (px > x + w - r and py > y + h - r and (cx, cy) == (x + w - r, y + h - r))):
            return (px - cx) ** 2 + (py - cy) ** 2 <= r * r
    return True


def _seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return ((px - x1) ** 2 + (py - y1) ** 2) ** 0.5
    t = ((px - x1) * dx + (py - y1) * dy) / float(dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return ((px - (x1 + t * dx)) ** 2 + (py - (y1 + t * dy)) ** 2) ** 0.5


def render(size):
    """返回 RGBA 像素列表（size x size）。归一化坐标下绘制，再超采样。"""
    n = size * SS
    acc = [[(0.0, 0.0, 0.0, 0.0)] * size for _ in range(size)]

    wave = [(0.18, 0.60), (0.32, 0.60), (0.40, 0.36), (0.50, 0.72),
            (0.60, 0.44), (0.70, 0.56), (0.82, 0.56)]
    bars = [(0.30, 0.80), (0.40, 0.83), (0.50, 0.78), (0.60, 0.84), (0.70, 0.80)]
    thick = 0.062
    bar_w = 0.052

    # 先在超采样分辨率上画大图
    big = []
    for j in range(n):
        py = (j + 0.5) / n
        row = []
        for i in range(n):
            px = (i + 0.5) / n
            if not _rounded_rect(0.04, 0.04, 0.92, 0.92, 0.20, px, py):
                row.append((0.0, 0.0, 0.0, 0.0))
                continue
            # 渐变底
            t = (py - 0.04) / 0.92
            t = max(0.0, min(1.0, t))
            col = tuple(TOP[k] + (BOTTOM[k] - TOP[k]) * t for k in range(3))
            alpha = 1.0
            # 二进制位柱
            for bx, bh in bars:
                if abs(px - bx) <= bar_w / 2 and 0.90 - bh <= py <= 0.90:
                    col = tuple(BAR[k] * 0.55 + col[k] * 0.45 for k in range(3))
            # 波形
            d = min(_seg_dist(px, py, wave[k][0], wave[k][1], wave[k + 1][0], wave[k + 1][1])
                    for k in range(len(wave) - 1))
            if d <= thick / 2:
                col = WAVE
            # 起点圆点
            if (px - 0.18) ** 2 + (py - 0.60) ** 2 <= (thick * 0.9) ** 2:
                col = ACCENT
            row.append((col[0], col[1], col[2], alpha * 255))
        big.append(row)

    # 降采样
    for y in range(size):
        for x in range(size):
            r = g = b = a = 0.0
            for j in range(SS):
                for i in range(SS):
                    pr, pg, pb, pa = big[y * SS + j][x * SS + i]
                    w = pa / 255.0
                    r += pr * w
                    g += pg * w
                    b += pb * w
                    a += pa
            a /= SS * SS
            if a <= 0.5:
                acc[y][x] = (0, 0, 0, 0)
            else:
                wsum = sum(big[y * SS + j][x * SS + i][3] / 255.0
                           for j in range(SS) for i in range(SS))
                wsum = wsum or 1.0
                acc[y][x] = (int(r / wsum), int(g / wsum), int(b / wsum), int(a))
    return acc


def to_png(size, pixels):
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            r, g, b, a = pixels[y][x]
            raw.extend((r, g, b, a))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def build(path):
    pngs = []
    for s in SIZES:
        pngs.append((s, to_png(s, render(s))))
    count = len(pngs)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries = b""
    data = b""
    for s, png in pngs:
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32,
                               len(png), offset)
        offset += len(png)
        data += png
    with open(path, "wb") as f:
        f.write(header + entries + data)
    return path


if __name__ == "__main__":
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.ico")
    build(out)
    print("已生成 %s（%d 字节）" % (out, os.path.getsize(out)))
