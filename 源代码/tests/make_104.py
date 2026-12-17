# -*- coding: utf-8 -*-
"""由 101 报文生成等效的 104 报文日志，用于验证两种协议的解析结果一致。

用法：python tests/make_104.py <源.fes> [输出.log]
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import engine
from app.protocol import frame as F


def build_104_i(asdu, send_seq, recv_seq):
    ctrl = bytes([
        (send_seq << 1) & 0xFE, ((send_seq << 1) >> 8) & 0xFF,
        (recv_seq << 1) & 0xFE, ((recv_seq << 1) >> 8) & 0xFF,
    ])
    body = ctrl + asdu
    return bytes([0x68, len(body)]) + body


def build_104_s(recv_seq):
    return bytes([0x68, 4, 0x01, 0x00,
                  (recv_seq << 1) & 0xFE, ((recv_seq << 1) >> 8) & 0xFF])


def build_104_u(func):
    return bytes([0x68, 4, 0x03, 0x00, func, 0x00])


def convert(src, dst):
    text, _ = engine.decode_file(src)
    records = []
    all_frames = []
    for line in text.splitlines():
        parsed = engine.split_log_line(line)
        if not parsed:
            continue
        ts, direction, data = parsed
        frames, _left = F.extract_frames(data, "101")
        frames = [f for f in frames if f.proto == "101"]
        if not frames:
            continue
        records.append((ts, direction, frames))
        all_frames.extend(frames)

    layout = F.detect_layout(all_frames, "101")
    lines = []
    ns = nr = 0
    for ts, direction, frames in records:
        out = []
        for fr in frames:
            asdu = F.split_asdu(fr, layout)
            if not asdu:
                out.append(build_104_u(0x43 if direction == "TX" else 0x83))
                continue
            out.append(build_104_i(asdu, ns, nr))
            ns = (ns + 1) & 0x7FFF
        if not out:
            continue
        if ns and ns % 20 == 0:
            out.append(build_104_s(nr))
            nr = (nr + 1) & 0x7FFF
        blob = b"".join(out)
        hexs = " ".join("%02X" % b for b in blob)
        lines.append("%s  %s_%03d :  %s" % (ts, direction or "RX", len(blob), hexs))
    with open(dst, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return len(lines)


if __name__ == "__main__":
    src = sys.argv[1]
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.splitext(src)[0] + "_104.log"
    n = convert(src, dst)
    print("已生成 %s（%d 行）" % (dst, n))
