# -*- coding: utf-8 -*-
"""Explore .fes files: extract frames, list type IDs, VSQ, COT, IOA ranges."""
import sys, re, collections

LINE_RE = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\s+(\w+?)_?(\d+)?\s*:\s*(.*)$')


def parse_line(line):
    m = LINE_RE.match(line)
    if not m:
        return None
    ts, direction, num, payload = m.group(1), m.group(2), m.group(3), m.group(4)
    b = re.findall(r'[0-9A-Fa-f]{2}', payload)
    return ts, direction, bytes(int(x, 16) for x in b)


def extract_frames(data):
    """Yield (offset, frame_bytes, kind)."""
    i = 0
    n = len(data)
    while i < n:
        if data[i] == 0x68:
            # 101: 68 L L 68
            if i + 3 < n and data[i + 1] == data[i + 2] and data[i + 3] == 0x68:
                L = data[i + 1]
                end = i + 4 + L + 1 + 1  # ctrl+asdu + cs + 16
                yield i, data[i:end], '101'
                i = end
                continue
            # 104: 68 L (L>=4) 4 ctrl
            L = data[i + 1]
            if 4 <= L <= 253 and i + 2 + L <= n:
                yield i, data[i:i + 2 + L], '104'
                i = i + 2 + L
                continue
        i += 1


def main(path):
    types = collections.Counter()
    kinds = collections.Counter()
    ioa_samples = {}
    with open(path, 'rb') as f:
        raw = f.read()
    text = None
    for enc in ('utf-8', 'gbk', 'latin-1'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    print('decoded with', enc, 'lines', text.count('\n'))
    bad = 0
    for line in text.splitlines():
        p = parse_line(line)
        if not p:
            if line.strip():
                bad += 1
            continue
        ts, d, payload = p
        for off, fr, kind in extract_frames(payload):
            kinds[kind] += 1
            if kind == '101':
                asdu = fr[8:]
            else:
                asdu = fr[6:]
            if len(asdu) < 4:
                continue
            tid = asdu[0]
            vsq = asdu[1]
            cot = asdu[2]
            ca = asdu[3]
            types[(tid, vsq, cot)] += 1
            if tid not in ioa_samples:
                ioa_samples[tid] = (asdu[:24].hex(' '), len(asdu))
    print('bad lines', bad, 'kinds', dict(kinds))
    print('total types', len(types))
    for (tid, vsq, cot), c in sorted(types.items()):
        print(f'TID=0x{tid:02X} VSQ=0x{vsq:02X} COT=0x{cot:02X} count={c} sample={ioa_samples[tid][0]} len={ioa_samples[tid][1]}')


if __name__ == '__main__':
    main(sys.argv[1])
