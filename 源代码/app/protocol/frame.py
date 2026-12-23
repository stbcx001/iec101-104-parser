# -*- coding: utf-8 -*-
"""报文帧提取与链路层解析（IEC 60870-5-101 / 104）。

设计要点
--------
1. 站端导出的 .fes/.log 往往在 101 报文外面再套一层传输封装（如 eb 00 xx eb ...），
   因此这里不做"整行即一帧"的假设，而是按启动字符扫描 + 结构校验 + 校验和验证，
   允许一行包含多帧、也允许帧前有任意封装字节。
2. 101 与 104 的帧结构不同，但上层 ASDU 完全一致；协议可自动识别，也可强制指定。
3. 不同厂家 101 的链路地址、传送原因、公共地址、信息体地址长度并不统一，
   这里通过"长度精确匹配打分"自动校准帧头布局，无需人工配置。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from . import constants as C

# ---------------------------------------------------------------------------
# 链路地址/公共地址/信息体地址长度候选（字节）
# ---------------------------------------------------------------------------
_LA_CANDIDATES = (1, 2)
_COT_CANDIDATES = (1, 2)
_CA_CANDIDATES = (1, 2)
_IOA_CANDIDATES = (2, 3)

# 除标准类型外，本工具还识别以下厂商扩展类型（定义见 constants.VENDOR_TYPES）
VENDOR_TYPES = C.VENDOR_TYPES


def known_type(ti):
    return ti in C.TYPE_INFO or ti in VENDOR_TYPES


# ---------------------------------------------------------------------------
# 帧结构
# ---------------------------------------------------------------------------
@dataclass
class RawFrame:
    data: bytes
    proto: str                 # '101' / '104'
    kind: str                  # variable/fixed/i/s/u
    offset: int = 0
    checksum_ok: bool | None = None
    link_addr: int | None = None
    link_addr_size: int = 0
    control: bytes = b""
    asdu: bytes = b""
    problem: str = ""

    @property
    def hex(self):
        return self.data.hex(" ").upper()


@dataclass
class LinkInfo:
    frame_type: str = ""       # I帧 / S帧 / U帧 / 可变帧 / 固定帧
    detail: str = ""           # 控制域解释
    link_addr: int | None = None
    send_seq: int | None = None
    recv_seq: int | None = None
    accept: bool | None = None
    checksum_ok: bool | None = None


@dataclass
class Layout:
    proto: str = "101"
    la_size: int = 1
    cot_size: int = 2
    ca_size: int = 2
    ioa_size: int = 3
    score: float = 0.0

    @property
    def header_len(self):
        """启动字符到信息体地址之前的长度（不含 68/长度域）。"""
        if self.proto == "104":
            return C.APCI_LEN_104
        return 1 + self.la_size   # 控制域(1) + 链路地址

    def describe(self):
        if self.proto == "104":
            return "IEC104 传送原因%d字节 公共地址%d字节 信息体地址%d字节" % (
                self.cot_size, self.ca_size, self.ioa_size)
        return "IEC101 链路地址%d字节 传送原因%d字节 公共地址%d字节 信息体地址%d字节" % (
            self.la_size, self.cot_size, self.ca_size, self.ioa_size)


# ---------------------------------------------------------------------------
# 帧提取
# ---------------------------------------------------------------------------
def _try_101_variable(data, i):
    """尝试在 i 处解析 101 可变帧（68 L L 68 ... CS 16）。"""
    n = len(data)
    if i + 4 > n or data[i] != C.START_BYTE:
        return None
    L = data[i + 1]
    if L < 4 or data[i + 2] != L or data[i + 3] != C.START_BYTE:
        return None
    end = i + 4 + L + 2
    if end > n or data[end - 1] != C.END_BYTE:
        return None
    body = data[i + 4:end - 2]
    checksum = sum(body) & 0xFF
    ok = checksum == data[end - 2]
    return RawFrame(data=data[i:end], proto="101", kind="variable", offset=i,
                    checksum_ok=ok,
                    problem="" if ok else "校验和错误(计算%02X 报文%02X)" % (checksum, data[end - 2]))


def _try_101_fixed(data, i):
    """尝试在 i 处解析 101 固定帧（10 C A.. CS 16）。"""
    n = len(data)
    if i + 5 > n or data[i] != C.START_FIXED:
        return None
    for la_size in (1, 2):
        total = 1 + 1 + la_size + 1 + 1
        if i + total > n or data[i + total - 1] != C.END_BYTE:
            continue
        body = data[i + 1:i + total - 2]
        checksum = sum(body) & 0xFF
        if checksum == data[i + total - 2]:
            return RawFrame(data=data[i:i + total], proto="101", kind="fixed",
                            offset=i, checksum_ok=True, link_addr_size=la_size,
                            control=data[i + 1:i + 2])
    return None


def _try_104(data, i):
    n = len(data)
    if i + 2 > n or data[i] != C.START_BYTE:
        return None
    L = data[i + 1]
    if not (4 <= L <= 253) or i + 2 + L > n:
        return None
    ctrl = data[i + 2:i + 6]
    if len(ctrl) < 4:
        return None
    if ctrl[0] & 0x01 == 0:
        kind = "i"
        # I 帧至少包含 4 字节 APCI + 2 字节 ASDU（TI/VSQ），L<6 属畸形帧
        if L < 6:
            return None
    elif ctrl[0] & 0x03 == 1:
        kind = "s"
        if L != 4:
            return None
    elif ctrl[0] & 0x03 == 3:
        kind = "u"
        if L != 4:
            return None
    else:
        return None
    return RawFrame(data=data[i:i + 2 + L], proto="104", kind=kind, offset=i,
                    checksum_ok=None, control=ctrl)


def extract_frames(data, proto_hint="auto"):
    """从字节流中提取全部链路帧。

    返回 (frames, leftovers) —— leftovers 为未能识别的字节数。
    扫描时直接跳到下一个可能的启动字符（0x68 / 0x10），避免逐字节 Python 循环。
    """
    frames = []
    i = 0
    n = len(data)
    consumed = 0
    allow_101 = proto_hint in ("auto", "101")
    allow_104 = proto_hint in ("auto", "104")
    allow_fixed = proto_hint != "104"
    while i < n:
        if data[i] != C.START_BYTE and not (allow_fixed and data[i] == C.START_FIXED):
            j68 = data.find(b"\x68", i + 1)
            j10 = data.find(b"\x10", i + 1) if allow_fixed else -1
            if j68 < 0:
                i = j10
            elif j10 < 0:
                i = j68
            else:
                i = j68 if j68 < j10 else j10
            if i < 0:
                break
            continue
        fr = None
        if allow_101:
            fr = _try_101_variable(data, i)
            if fr is None:
                fr = _try_101_fixed(data, i)
        if fr is None and allow_104:
            fr = _try_104(data, i)
        if fr is None and proto_hint == "104":
            # 强制 104 时也允许 101 帧混入（部分主站日志会混装）
            fr = _try_101_variable(data, i)
        if fr is None and proto_hint == "101":
            fr = _try_104(data, i)
        if fr is not None:
            frames.append(fr)
            consumed += len(fr.data)
            i += len(fr.data)
        else:
            i += 1
    leftovers = n - consumed
    # 若一个 104 帧都没提到、而 101 帧很多，说明是 101 日志中碰巧出现的 68 字节
    if proto_hint == "auto" and frames:
        n101 = sum(1 for f in frames if f.proto == "101")
        n104 = len(frames) - n101
        if n104 and n101 > n104 * 10:
            frames = [f for f in frames if f.proto == "101"]
        elif n101 and n104 > n101 * 10:
            frames = [f for f in frames if f.proto == "104"]
    return frames, leftovers


# ---------------------------------------------------------------------------
# 布局校准
# ---------------------------------------------------------------------------
def _expected_data_len(ti, count, sq, ioa_size):
    """按类型计算 ASDU 数据区（信息体地址+元素）应有的长度，无法确定时返回 None。"""
    elem = C.ELEMENT_SIZE.get(ti)
    if elem is None:
        return None
    if sq:
        return ioa_size + count * elem
    return count * (ioa_size + elem)


def _frame_score(fr, layout):
    """给某一帧在给定布局下的合理程度打分。

    判据依次为：类型标识是否合法、传送原因是否合法、数据长度能否精确对齐、
    公共地址是否与链路地址一致、信息体地址是否落在配电自动化常用范围内。
    """
    body = fr.data
    if layout.proto == "101":
        start = 4 + layout.header_len
    else:
        start = 2 + layout.header_len
    end = len(body) - (2 if layout.proto == "101" else 0)
    if start <= 4 or start + 2 > end:
        return 0.0
    ti = body[start]
    if not known_type(ti):
        return 0.0
    score = 1.0
    vsq = body[start + 1]
    cot_pos = start + 2
    if cot_pos + layout.cot_size > end:
        return 0.0
    cot_raw = int.from_bytes(body[cot_pos:cot_pos + layout.cot_size], "little")
    cot = cot_raw & 0x3F
    if cot <= 48 or cot in C.COT_NAME_VENDOR:
        score += 1.0
    else:
        score -= 1.0
    ca_pos = cot_pos + layout.cot_size
    data_start = ca_pos + layout.ca_size
    if data_start > end:
        return 0.0
    ca = int.from_bytes(body[ca_pos:data_start], "little")
    if ca <= 0x3FFF:
        score += 0.3
    if layout.proto == "101" and layout.la_size:
        la = int.from_bytes(body[5:5 + layout.la_size], "little")
        if ca == la:
            score += 2.0
        elif ca > 0x3FFF:
            score -= 1.0
    data_len = end - data_start
    count = vsq & 0x7F
    sq = bool(vsq & 0x80)
    expect = _expected_data_len(ti, count, sq, layout.ioa_size)
    if layout.proto == "104" and layout.ioa_size != 3:
        # 104 标准固定为 3 字节信息体地址，2 字节属非标用法，需明显更吻合才采用
        score -= 1.0
    if expect is None:
        score += 0.5
    elif expect == data_len:
        score += 6.0
    else:
        score -= 2.0
    # 信息体地址合理性：3 字节地址在本领域通常不超过 0xFFFF
    if data_len >= layout.ioa_size and count:
        ioa = int.from_bytes(body[data_start:data_start + layout.ioa_size], "little")
        if layout.ioa_size == 3 and ioa >= 0x10000:
            score -= 1.5
        elif ioa == 0 and ti not in (70, 100, 101, 103):
            score -= 0.3
    return score


def detect_layout(frames, proto):
    """在候选布局中挑出与全部帧最吻合的一组。"""
    if not frames:
        return Layout(proto=proto)
    best = None
    cands = []
    cot_list = _COT_CANDIDATES
    ca_list = _CA_CANDIDATES
    ioa_list = _IOA_CANDIDATES
    if proto == "104":
        for cot in cot_list:
            for ca in ca_list:
                for ioa in ioa_list:
                    cands.append(Layout(proto="104", la_size=0, cot_size=cot,
                                        ca_size=ca, ioa_size=ioa))
    else:
        for la in _LA_CANDIDATES:
            for cot in cot_list:
                for ca in ca_list:
                    for ioa in ioa_list:
                        cands.append(Layout(proto="101", la_size=la, cot_size=cot,
                                            ca_size=ca, ioa_size=ioa))
    # 只用"带 ASDU"的帧打分：固定帧 / S 帧 / U 帧没有类型标识，参与打分会让所有候选
    # 一律得 0 分，结果退化成候选表里的第一个（现场日志常是几万帧固定帧、几十帧可变帧，
    # 前 400 帧很可能全是 101 固定帧，正是这种情形）。
    usable = [f for f in frames if f.kind == ("variable" if proto == "101" else "i")]
    if not usable:
        return Layout(proto=proto)
    if len(usable) > 400:
        step = len(usable) / 400.0
        sample = [usable[int(i * step)] for i in range(400)]
    else:
        sample = usable
    for cand in cands:
        total = 0.0
        for fr in sample:
            total += _frame_score(fr, cand)
        # 轻微偏好标称布局（国内 101 一般为 2 字节传送原因，104 一般为 2/2/3）
        if cand.cot_size == 2:
            total += 0.05 * min(len(sample), 20)
        if proto == "104" and (cand.ca_size, cand.ioa_size) == (2, 3):
            total += 0.05 * min(len(sample), 20)
        cand.score = total
        if best is None or total > best.score:
            best = cand
    assert best is not None
    return best


def detect_protocol(frames):
    """判定报文文件所属协议。

    101 帧带校验和，可以逐帧验证；104 帧没有校验，只能靠结构判定。
    因此优先采信"校验和正确的 101 帧"数量，避免 101 日志中的随机字节被误判成 104。
    """
    n101_ok = sum(1 for f in frames if f.proto == "101" and f.checksum_ok)
    n101 = sum(1 for f in frames if f.proto == "101")
    n104_i = sum(1 for f in frames if f.proto == "104" and f.kind == "i")
    if n101_ok >= 10 and n101_ok >= n104_i:
        return "101"
    if n104_i > n101_ok:
        return "104"
    if n101 >= n104_i:
        return "101"
    return "104" if n104_i else "101"


# ---------------------------------------------------------------------------
# 链路层解析
# ---------------------------------------------------------------------------
_FUNC_PRM1 = {
    0: "复位远方链路",
    1: "复位用户进程",
    2: "测试链路",
    3: "用户数据",
    4: "请求链路状态",
    9: "请求链路数据(1级)",
    10: "请求链路数据(2级)",
    11: "请求用户数据(1级)",
}
_FUNC_PRM0 = {
    0: "确认(ACK)",
    1: "链路忙(NACK)",
    8: "用户数据确认",
    9: "无所请求数据",
    11: "链路服务未激活",
}

_U_FUNC = {
    0x07: "STARTDT 激活",
    0x0B: "STARTDT 确认",
    0x13: "STOPDT 激活",
    0x23: "STOPDT 确认",
    0x43: "TESTFR 激活",
    0x83: "TESTFR 确认",
}


def parse_link(fr: RawFrame, layout: Layout) -> LinkInfo:
    info = LinkInfo()
    body = fr.data
    if fr.proto == "104":
        ctrl = body[2:6]
        if not ctrl:
            return info
        if fr.kind == "i":
            send = ((ctrl[0] | (ctrl[1] << 8)) >> 1) & 0x7FFF
            recv = ((ctrl[2] | (ctrl[3] << 8)) >> 1) & 0x7FFF
            info.frame_type = "I帧(信息帧)"
            info.send_seq = send
            info.recv_seq = recv
            info.detail = "发送序号N(S)=%d 接收序号N(R)=%d" % (send, recv)
        elif fr.kind == "s":
            recv = ((ctrl[2] | (ctrl[3] << 8)) >> 1) & 0x7FFF
            info.frame_type = "S帧(监视帧)"
            info.recv_seq = recv
            info.detail = "接收序号N(R)=%d" % recv
        else:
            # U 帧功能码位于控制域第 1 字节（ctrl[0]：0x07/0x0B/0x13/0x23/0x43/0x83）
            func = ctrl[0]
            info.frame_type = "U帧(控制帧)"
            info.detail = _U_FUNC.get(func, "未定义功能 %02X" % func)
        return info

    # ---- 101 ----
    if fr.kind == "fixed":
        ctrl = body[1]
        la_size = fr.link_addr_size or layout.la_size
        addr = int.from_bytes(body[2:2 + la_size], "little")
        info.frame_type = "固定帧"
        info.link_addr = addr
        info.checksum_ok = fr.checksum_ok
        if ctrl == 0xC7:
            # 101 厂商登录帧：10 C7 ID-lo ID-hi CS 16（后两字节为 16 位设备编号，不是链路地址）
            info.link_addr = None
            info.detail = "PRM=1 厂商登录(0xC7) 设备ID=%d(0x%04X)" % (addr, addr)
            return info
        prm = bool(ctrl & 0x40)
        func = ctrl & 0x0F
        if prm:
            info.detail = "PRM=1 %s%s" % (
                _FUNC_PRM1.get(func, "功能%d" % func),
                (" FCB=%d FCV=1" % ((ctrl >> 5) & 1)) if ctrl & 0x10 else "")
        else:
            info.detail = "PRM=0 %s%s" % (
                _FUNC_PRM0.get(func, "功能%d" % func),
                (" ACD=1" if ctrl & 0x20 else ""))
        return info

    # 可变帧
    ctrl = body[4]
    la_size = layout.la_size
    addr = int.from_bytes(body[5:5 + la_size], "little")
    info.frame_type = "可变帧"
    info.link_addr = addr
    info.checksum_ok = fr.checksum_ok
    prm = bool(ctrl & 0x40)
    func = ctrl & 0x0F
    text = "PRM=1 %s" % _FUNC_PRM1.get(func, "功能%d" % func) if prm else \
        "PRM=0 %s" % _FUNC_PRM0.get(func, "功能%d" % func)
    if ctrl & 0x10:
        text += " FCB=%d FCV=1" % ((ctrl >> 5) & 1)
    if not prm and (ctrl & 0x20):
        text += " ACD=1"
    info.detail = text
    return info


def split_asdu(fr: RawFrame, layout: Layout):
    """从链路帧中切出 ASDU 字节；失败返回空。"""
    if fr.proto == "101":
        if fr.kind != "variable":
            return b""
        start = 4 + layout.header_len
        end = len(fr.data) - 2
    else:
        if fr.kind != "i":
            return b""
        start = 2 + C.APCI_LEN_104
        end = len(fr.data)
    if start >= end:
        return b""
    return fr.data[start:end]


def layout_defaults(proto):
    if proto == "104":
        return Layout(proto="104", la_size=0, cot_size=2, ca_size=2, ioa_size=3)
    return Layout(proto="101", la_size=1, cot_size=2, ca_size=2, ioa_size=3)
