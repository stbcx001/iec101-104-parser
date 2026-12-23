# -*- coding: utf-8 -*-
"""ASDU 解析：类型标识 / 可变结构限定词 / 传送原因 / 公共地址 / 信息体。

101 与 104 的 ASDU 结构完全一致，差别只在链路层，因此本模块被两种协议共用。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from . import constants as C
from . import timetags as T


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
@dataclass
class InfoObject:
    ioa: int
    kind: str
    value: object = None
    text: str = ""            # 值文本
    quality: str = ""         # 品质文本
    time: str = ""            # 时标文本
    extra: dict = field(default_factory=dict)
    raw: bytes = b""

    @property
    def ioa_hex(self):
        return "%04X" % self.ioa


@dataclass
class Asdu:
    ti: int = 0
    vsq: int = 0
    sq: bool = False
    count: int = 0
    cot_raw: int = 0
    cot: int = 0
    pn: bool = False
    test: bool = False
    origin: int = 0
    ca: int = 0
    objects: list = field(default_factory=list)
    data: bytes = b""
    note: str = ""
    note_warn: bool = False
    error: str = ""

    # ---- 便捷属性 ----
    @property
    def ti_name(self):
        return C.type_name(self.ti)[0]

    @property
    def ti_code(self):
        return C.type_name(self.ti)[1]

    @property
    def category(self):
        return C.type_category(self.ti)

    @property
    def cot_name(self):
        return C.cot_text(self.cot)


class AsduError(Exception):
    pass


# ---------------------------------------------------------------------------
# 基础读取
# ---------------------------------------------------------------------------
def _u16(data, pos):
    return data[pos] | (data[pos + 1] << 8)


def _i16(data, pos):
    v = _u16(data, pos)
    return v - 0x10000 if v >= 0x8000 else v


def _f32(data, pos):
    return struct.unpack("<f", bytes(data[pos:pos + 4]))[0]


def _fmt_float(v):
    """浮点值的紧凑显示：整数值不带小数点，其余保留原始精度。"""
    if v != v or v in (float("inf"), float("-inf")):
        return str(v)
    if abs(v - round(v)) < 1e-9:
        return "%d" % round(v)
    return repr(v)


# ---------------------------------------------------------------------------
# 单元素解码
# ---------------------------------------------------------------------------
def _decode_element(ti, kind, raw, obj: InfoObject):
    """按类型解码一个信息元素（不含信息体地址）。"""
    if kind == C.K_SPI:
        obj.quality = C.quality_text(raw[0], C.SIQ_QUALITY)
        obj.text = C.spi_text(raw[0])
        obj.value = raw[0] & 0x01
        if ti in (2, 30):
            t = T.cp24_time2a(raw[1:4]) if ti == 2 else T.cp56_time2a(raw[1:8])
            obj.time = t[0]
            if not t[1] and obj.time:
                obj.extra["时标异常"] = True
        return
    if kind == C.K_DPI:
        obj.quality = C.quality_text(raw[0], C.SIQ_QUALITY)
        obj.text = C.dpi_text(raw[0])
        obj.value = raw[0] & 0x03
        if ti in (4, 31):
            t = T.cp24_time2a(raw[1:4]) if ti == 4 else T.cp56_time2a(raw[1:8])
            obj.time = t[0]
        return
    if kind == C.K_VTI:
        vti = raw[0]
        obj.value = vti & 0x7F
        obj.text = "位置=%d" % (vti & 0x7F)
        if vti & 0x80:
            obj.text += "(瞬变)"
        qds = raw[1]
        obj.quality = C.quality_text(qds)
        base = 2
        if ti == 6:
            obj.time = T.cp24_time2a(raw[base:base + 3])[0]
        elif ti == 32:
            obj.time = T.cp56_time2a(raw[base:base + 7])[0]
        return
    if kind == C.K_BIT32:
        obj.value = int.from_bytes(bytes(raw[0:4]), "little")
        obj.text = "0x%08X" % obj.value
        if ti == 64:
            # C_BO_TA_1：BSC(4) + CP56Time2a(7)，结构中没有 QDS 品质字节
            obj.time = T.cp56_time2a(raw[4:11])[0]
            return
        qds = raw[4] if len(raw) > 4 else 0
        obj.quality = C.quality_text(qds)
        base = 5
        if ti == 8:
            obj.time = T.cp24_time2a(raw[base:base + 3])[0]
        elif ti == 33:
            obj.time = T.cp56_time2a(raw[base:base + 7])[0]
        return
    if kind in (C.K_NVA, C.K_SVA):
        raw_v = _i16(raw, 0)
        if kind == C.K_NVA:
            obj.value = raw_v / 32768.0
            obj.text = "%.6f(归一化 码值%d)" % (obj.value, raw_v)
        else:
            obj.value = raw_v
            obj.text = "%d(标度化)" % raw_v
        pos = 2
        if ti != 21 and len(raw) > pos:
            obj.quality = _quality_by_role(ti, raw[pos])
            pos += 1
        if ti in (10, 12):
            obj.time = T.cp24_time2a(raw[pos:pos + 3])[0]
        elif ti in (34, 35, 61, 62):
            obj.time = T.cp56_time2a(raw[pos:pos + 7])[0]
        return
    if kind == C.K_FLOAT:
        obj.value = _f32(raw, 0)
        obj.text = _fmt_float(obj.value)
        pos = 4
        if len(raw) > pos:
            obj.quality = _quality_by_role(ti, raw[pos])
            pos += 1
        if ti == 14:
            obj.time = T.cp24_time2a(raw[pos:pos + 3])[0]
        elif ti in (36, 63):
            obj.time = T.cp56_time2a(raw[pos:pos + 7])[0]
        return
    if kind == C.K_BCR:
        info = T.bcr(raw)
        obj.value = info["value"]
        obj.text = T.bcr_text(info)
        obj.quality = "无效" if info["iv"] else "有效"
        if ti in (16, 37):
            obj.time = T.cp24_time2a(raw[5:8])[0] if ti == 16 else \
                T.cp56_time2a(raw[5:12])[0]
        return
    if kind == C.K_PEVENT:
        sep = raw[0]
        es = sep & 0x03
        obj.value = es
        obj.text = "事件状态=%d(%s)" % (es, {1: "跳闸", 2: "合闸", 3: "不确定"}.get(es, "中间"))
        flags = []
        if sep & 0x04:
            flags.append("启动")
        if sep & 0x08:
            flags.append("运行")
        if sep & 0x10:
            flags.append("通信/当地")
        if sep & 0x20:
            flags.append("停止")
        if flags:
            obj.text += " " + "/".join(flags)
        pos = 1
        if ti in (17, 18, 19, 38, 39, 40):
            qdp = raw[pos]
            pos += 1
            obj.extra["QDP"] = qdp
        if ti in (17, 18, 19):
            obj.time = T.cp16_time2a(raw[pos:pos + 2])[0]
            pos += 2
            t = T.cp24_time2a(raw[pos:pos + 3])
            obj.extra["事件时间"] = t[0]
            obj.time = t[0]
        else:
            obj.time = T.cp16_time2a(raw[pos:pos + 2])[0]
            pos += 2
            t = T.cp56_time2a(raw[pos:pos + 7])
            obj.extra["事件时间"] = t[0]
            obj.time = t[0]
        return
    if kind == C.K_PSCNA:
        obj.value = int.from_bytes(bytes(raw[0:4]), "little")
        obj.text = "0x%08X" % obj.value
        obj.quality = C.quality_text(raw[4])
        return
    if kind in (C.K_SCO, C.K_DCO, C.K_RCO):
        b = raw[0]
        qu = (b >> 2) & 0x1F
        # S/E 位（bit7）：1=选择(预置)，0=执行（IEC 60870-5-101 7.2.6.26 SCO/DCO）
        se = "选择" if (b & 0x80) else "执行"
        if kind == C.K_SCO:
            st = "合" if b & 0x01 else "分"
        elif kind == C.K_DCO:
            st = C.DPI_TEXT.get(b & 0x03, "?")
        else:
            st = "升" if b & 0x01 else "降"
        obj.value = b
        obj.text = st
        obj.extra["选择/执行"] = se
        if qu:
            obj.quality = "QU=%s" % C.QU_TEXT.get(qu, str(qu))
        if ti in (58, 59, 60):
            obj.time = T.cp56_time2a(raw[1:8])[0]
        return
    if kind == C.K_QOI:
        qoi = raw[0]
        obj.value = qoi
        obj.text = C.QOI_TEXT.get(qoi, "召唤限定词=%d" % qoi)
        return
    if kind == C.K_QCC:
        qcc = raw[0]
        obj.value = qcc
        obj.text = C.QCC_TEXT.get(qcc & 0x3F, "计数量召唤限定词=%d" % (qcc & 0x3F))
        if qcc & 0x40:
            obj.text += " 请求冻结"
        return
    if kind == C.K_EI:
        coi = raw[0]
        obj.value = coi
        obj.text = C.COI_TEXT.get(coi, "初始化原因=%d" % coi)
        return
    if kind == C.K_QRP:
        obj.value = raw[0]
        obj.text = "复位进程限定词=%d" % raw[0]
        return
    if kind == C.K_T56:
        t = T.cp56_time2a(raw[0:7])
        obj.time = t[0]
        obj.text = t[0]
        return
    if kind == C.K_T16:
        obj.time = T.cp16_time2a(raw[0:2])[0]
        obj.text = obj.time
        return
    if kind == C.K_NONE:
        obj.text = "无信息体"
        return
    if kind == C.K_RAW:
        obj.text = " ".join("%02X" % b for b in raw)
        return
    obj.text = " ".join("%02X" % b for b in raw)


def _qos_text(byte):
    ql = byte & 0x7F
    # S/E 位同 SCO/DCO：1=选择，0=执行
    se = "选择" if (byte & 0x80) else "执行"
    return "QL=%d %s" % (ql, se)


def _quality_by_role(ti, byte):
    """按类型判断品质字节含义：品质描述词 QDS / 设定值限定词 QOS / 参数限定词 QPM。"""
    if ti in (48, 49, 50, 61, 62, 63):
        return _qos_text(byte)
    if ti in (110, 111, 112):
        return "参数限定词=%d" % (byte & 0x7F)
    return C.quality_text(byte)


# ---------------------------------------------------------------------------
# ASDU 解析
# ---------------------------------------------------------------------------
def parse_asdu(raw, layout):
    """解析 ASDU 字节串，返回 Asdu 对象（可能带 error 提示而不抛异常）。"""
    asdu = Asdu()
    if len(raw) < 4:
        asdu.error = "ASDU 长度不足(%d字节)" % len(raw)
        return asdu
    pos = 0
    asdu.ti = raw[pos]; pos += 1
    asdu.vsq = raw[pos] if pos < len(raw) else 0; pos += 1
    asdu.sq = bool(asdu.vsq & 0x80)
    asdu.count = asdu.vsq & 0x7F
    if pos + layout.cot_size > len(raw):
        asdu.error = "传送原因字节不足"
        return asdu
    asdu.cot_raw = int.from_bytes(raw[pos:pos + layout.cot_size], "little")
    asdu.cot = asdu.cot_raw & 0x3F
    asdu.pn = bool(asdu.cot_raw & 0x40)
    asdu.test = bool(asdu.cot_raw & 0x80)
    pos += layout.cot_size
    if layout.cot_size >= 2:
        asdu.origin = raw[pos - 1]
    else:
        asdu.origin = 0
    if pos + layout.ca_size > len(raw):
        asdu.error = "公共地址字节不足"
        return asdu
    asdu.ca = int.from_bytes(raw[pos:pos + layout.ca_size], "little")
    pos += layout.ca_size
    asdu.data = raw[pos:]
    if asdu.ti in (0,):
        asdu.error = "类型标识为0，非法报文"
        return asdu
    # 厂商扩展类型交由 vendor 模块处理
    from . import vendor
    if asdu.ti in vendor.HANDLERS:
        vendor.HANDLERS[asdu.ti](asdu, layout)
        return asdu
    kind = C.element_kind(asdu.ti)
    size = C.element_size(asdu.ti)
    if size is None:
        asdu.note = "暂不解析该类型信息体，仅显示原始数据"
        asdu.objects = []
        return asdu
    data = asdu.data
    try:
        if kind == C.K_NONE:
            asdu.objects = [InfoObject(ioa=0, kind=kind, text="无信息体")]
            return asdu
        if asdu.sq:
            if len(data) < layout.ioa_size:
                asdu.error = "顺序信息体缺少起始地址"
                return asdu
            base_ioa = int.from_bytes(data[0:layout.ioa_size], "little")
            pos = layout.ioa_size
            for i in range(asdu.count):
                chunk = data[pos:pos + size]
                if len(chunk) < size:
                    asdu.note = "第%d个信息体数据不完整(需要%d字节，实际%d字节)" % (
                        i + 1, size, len(chunk))
                    asdu.note_warn = True
                    break
                obj = InfoObject(ioa=base_ioa + i, kind=kind, raw=bytes(chunk))
                _decode_element(asdu.ti, kind, chunk, obj)
                asdu.objects.append(obj)
                pos += size
            if pos != len(data) and not asdu.note:
                asdu.note = "数据区有%d字节冗余" % (len(data) - pos)
                asdu.note_warn = True
        else:
            pos = 0
            for i in range(asdu.count):
                if pos + layout.ioa_size + size > len(data):
                    asdu.note = "第%d个信息体数据不完整(剩余%d字节)" % (
                        i + 1, len(data) - pos)
                    asdu.note_warn = True
                    break
                ioa = int.from_bytes(data[pos:pos + layout.ioa_size], "little")
                pos += layout.ioa_size
                chunk = data[pos:pos + size]
                pos += size
                obj = InfoObject(ioa=ioa, kind=kind, raw=bytes(chunk))
                _decode_element(asdu.ti, kind, chunk, obj)
                asdu.objects.append(obj)
            if pos != len(data) and not asdu.note:
                asdu.note = "数据区有%d字节冗余" % (len(data) - pos)
                asdu.note_warn = True
    except Exception as exc:  # 保证单帧异常不影响整体解析
        asdu.error = "解析异常: %s" % exc
    return asdu
