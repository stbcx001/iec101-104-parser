# -*- coding: utf-8 -*-
"""厂商扩展报文解析（国内配电自动化终端常见实现）。

说明：以下类型标识不在 IEC 60870-5-101/104 标准内，是终端厂家在标准 ASDU 外层
套用的私有类型，本模块按"结构自校验"的方式解析——只有长度、标记、时标全部对得上
才展开，否则退回原码显示，绝不臆造数据。
"""

from __future__ import annotations

from . import constants as C
from . import timetags as T

_EPOCH_YEAR = 2000


def _decode(asdu, ti, raw):
    """复用 asdu 模块的元素解码器。"""
    from . import asdu as A
    obj = A.InfoObject(ioa=0, kind=C.element_kind(ti), raw=bytes(raw))
    A._decode_element(ti, C.element_kind(ti), raw, obj)
    return obj


def _read_records(data, pos, count, ti, ioa_size):
    """读取 count 条 [信息体地址 + 信息元素] 记录。返回 (objects, pos, ok)。"""
    from .asdu import InfoObject
    size = C.ELEMENT_SIZE.get(ti)
    if size is None:
        return [], pos, False
    objs = []
    for _ in range(count):
        if pos + ioa_size + size > len(data):
            return objs, pos, False
        ioa = int.from_bytes(data[pos:pos + ioa_size], "little")
        pos += ioa_size
        chunk = data[pos:pos + size]
        pos += size
        obj = _decode(None, ti, chunk)
        obj.ioa = ioa
        obj.raw = bytes(chunk)
        objs.append(obj)
    return objs, pos, True


# ---------------------------------------------------------------------------
# 0x2A 故障事件：遥信(带时标) + 遥测 组合上报
# ---------------------------------------------------------------------------
def _parse_fault_event(asdu, layout):
    """故障事件：遥信(带 CP56 时标) 与遥测 两段组合上报。

    实测结构（某厂家 DTU/FTU）：
        遥信数量(1) 遥信类型标识(1) 遥信记录…  遥测数量(1) 遥测类型标识(1) 遥测记录…
    其中遥信记录 = 信息体地址 + SIQ + CP56Time2a，
    遥测记录 = 信息体地址 + 短浮点值（不带品质字节）。
    为避免不同厂家在品质字节上存在差异，这里按"长度自洽"确定元素长度。
    """
    data = asdu.data
    ioa_size = layout.ioa_size
    if len(data) < 2:
        asdu.note = "故障事件报文长度不足"
        return
    pos = 0
    objects = []
    ok = True
    blocks = []
    for idx in range(2):
        if pos + 2 > len(data):
            ok = False
            break
        count = data[pos]
        sub_ti = data[pos + 1]
        pos += 2
        if sub_ti not in C.ELEMENT_SIZE:
            ok = False
            break
        remain = len(data) - pos
        if idx == 1 and count > 0 and remain % count == 0:
            payload = remain // count - ioa_size
        elif count > 0:
            payload = C.ELEMENT_SIZE[sub_ti]
        else:
            payload = C.ELEMENT_SIZE[sub_ti]
        if count and (payload <= 0 or pos + count * (ioa_size + payload) > len(data)):
            ok = False
            break
        objs = []
        for i in range(count):
            ioa = int.from_bytes(data[pos:pos + ioa_size], "little")
            pos += ioa_size
            chunk = data[pos:pos + payload]
            pos += payload
            obj = _decode(None, sub_ti, chunk)
            obj.ioa = ioa
            obj.raw = bytes(chunk)
            objs.append(obj)
        objects.extend(objs)
        blocks.append((sub_ti, count))
        if pos >= len(data):
            break
    if objects and ok and pos == len(data):
        asdu.objects = objects
        names = "、".join("%s×%d" % (C.type_name(t)[0], c) for t, c in blocks)
        asdu.note = "故障事件组合上报：%s" % names
        return
    asdu.objects = objects
    asdu.note = "故障事件结构未按预期对齐，已尽量解析 %d 个信息体，请核对原始报文" % len(objects)
    asdu.note_warn = True


# ---------------------------------------------------------------------------
# 0xC9 / 0xCA / 0xCB 定值（参数）读写
# ---------------------------------------------------------------------------
# 参数/定值的"数据类型标识"（厂家约定，与国标 TypeID 无关）
#   0x01 布尔(1B)  0x02 单字节  0x04 字符串(UTF-8/GBK，以 0 结尾)
#   0x20 无符号8位(1B)  0x23 无符号32位(4B)  0x26 短浮点(4B)
#   0x27 双精度(8B)  0x2D 无符号16位(2B)
_PARAM_TYPES = {
    0x01: ("布尔", 1),
    0x02: ("单字节", 1),
    0x04: ("字符串", None),
    0x20: ("无符号8位", 1),
    0x23: ("无符号32位", 4),
    0x26: ("短浮点", 4),
    0x27: ("双精度", 8),
    0x2D: ("无符号16位", 2),
}
_DTYPE_TEXT = {k: v[0] for k, v in _PARAM_TYPES.items()}

# 定值帧头里的"特征标识"
_PARAM_FLAG = {0x00: "最后一帧", 0x01: "有后续帧", 0x80: "预置", 0x40: "取消预置"}


def _param_value(tag, chunk):
    """参数值字节 -> (value, text)。"""
    import struct
    name, _fixed = _PARAM_TYPES[tag]
    if tag == 0x04:
        raw = bytes(chunk).rstrip(b"\x00")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("gbk", "replace")
        return text, text
    if tag == 0x26:
        v = struct.unpack("<f", bytes(chunk))[0]
        return v, ("%d" % round(v)) if abs(v - round(v)) < 1e-9 else repr(v)
    if tag == 0x27:
        v = struct.unpack("<d", bytes(chunk))[0]
        return v, ("%d" % round(v)) if abs(v - round(v)) < 1e-9 else repr(v)
    if tag == 0x01:
        return chunk[0], "%d" % chunk[0]
    v = int.from_bytes(bytes(chunk), "little")
    if len(chunk) == 1:
        return v, "%d" % v
    return v, "%d" % v


def _try_param_records(data, head, ioa_size):
    """按 [IOA(ioa_size) + 类型(1) + 长度(1) + 值(长度)] 逐条解析，必须恰好读到末尾。"""
    pos = head
    recs = []
    while pos < len(data):
        if pos + ioa_size + 2 > len(data):
            return None
        ioa = int.from_bytes(data[pos:pos + ioa_size], "little")
        tag = data[pos + ioa_size]
        ln = data[pos + ioa_size + 1]
        pos += ioa_size + 2
        if tag not in _PARAM_TYPES:
            return None
        fixed = _PARAM_TYPES[tag][1]
        if fixed is not None and ln != fixed:
            return None
        if fixed is None and ln > 200:
            return None
        if pos + ln > len(data):
            return None
        recs.append((ioa, tag, data[pos:pos + ln]))
        pos += ln
    return recs


def _try_ioa_list(data, head, ioa_size):
    """只读请求：[区号] + N×IOA，没有参数值。"""
    body = data[head:]
    if not body or len(body) % ioa_size:
        return None
    return [int.from_bytes(body[i * ioa_size:(i + 1) * ioa_size], "little")
            for i in range(len(body) // ioa_size)]


def _parse_setting(asdu, layout):
    """定值/参数读写（0xC9/0xCA/0xCB，等价国标 201/202/203）。

    帧体结构（同一厂家不同代际略有差异，这里按长度自校验自适应）：
      · 读参数请求(202/COT=6)：区号(2) + N×IOA
      · 读参数响应(202/COT=7)、写参数(203)：
            区号(2) + 特征标识(1) + N×[IOA(2或3) + 类型(1) + 长度(1) + 值]
        —— 老 FTU 用 2 字节信息体地址（0x88xx），新终端按 104 标准用 3 字节。
    """
    from .asdu import InfoObject

    data = asdu.data
    ti = asdu.ti
    cot = asdu.cot
    pref = getattr(layout, "ioa_size", 0) or 3
    sizes = [pref] + [x for x in (3, 2, 1) if x != pref]

    if asdu.count == 0:
        head_text = " ".join("%02X" % b for b in data[:4]) or "-"
        asdu.objects = []
        asdu.note = "定值报文：不含定值项（头=%s，多为写入固化/取消预置确认）" % head_text
        return

    # ---- 只读请求：202 + 激活(6)，只有地址没有值 ----
    if ti == 0xCA and cot == 6:
        best = None
        for head in (2, 3, 0):
            for isz in sizes:
                ios = _try_ioa_list(data, head, isz)
                if not ios:
                    continue
                score = 0
                if len(ios) == asdu.count:
                    score += 100
                if isz == pref:
                    score += 20
                if head == 2:
                    score += 10
                if best is None or score > best[0]:
                    best = (score, head, isz, ios)
        if best is not None and best[0] >= 100:
            _score, head, isz, ios = best
            section = int.from_bytes(data[0:2], "little") if head >= 2 else 0
            asdu.objects = [InfoObject(ioa=ioa, kind="setting") for ioa in ios]
            asdu.note = "读取参数请求：区号=%d，请求%d个点（本帧无参数值）" % (section, len(ios))
            return
        # 落空则继续按"带值记录"尝试

    # ---- 带值的记录：202 响应 / 203 预置、固化 ----
    best = None
    for head in (3, 2, 0):
        for isz in sizes:
            recs = _try_param_records(data, head, isz)
            if not recs:
                continue
            score = 0
            if len(recs) == asdu.count:
                score += 100
            if isz == pref:
                score += 20
            if head == 3:
                score += 10
            score += min(len(recs), 30)
            if best is None or score > best[0]:
                best = (score, head, isz, recs)

    if best is None:
        head_text = " ".join("%02X" % b for b in data[:4]) or "-"
        asdu.objects = []
        asdu.note = "定值报文结构未识别（头=%s，共%d字节），仅显示原始数据" % (head_text, len(data))
        asdu.note_warn = True
        return

    _score, head, isz, recs = best
    section = int.from_bytes(data[0:2], "little") if head >= 2 else 0
    flag = data[2] if head == 3 else None
    objects = []
    for ioa, tag, chunk in recs:
        value, text = _param_value(tag, chunk)
        obj = InfoObject(ioa=ioa, kind="setting", raw=bytes(chunk))
        obj.value = value
        obj.text = text
        obj.extra["数据类型"] = _PARAM_TYPES[tag][0]
        objects.append(obj)
    asdu.objects = objects

    parts = ["定值区号=%d" % section]
    if flag is not None:
        parts.append("特征=%s" % _PARAM_FLAG.get(flag, "0x%02X" % flag))
    parts.append("共%d项（地址%d字节）" % (len(objects), isz))
    asdu.note = "，".join(parts)
    if len(objects) != asdu.count:
        asdu.note += "；与 VSQ 声明的 %d 项不一致，请核对原始报文" % asdu.count
        asdu.note_warn = True


def _parse_setting_ack(asdu, layout):
    asdu.note = "定值操作确认（原码：%s）" % " ".join("%02X" % b for b in asdu.data)


# ---------------------------------------------------------------------------
# 0xCE / 0xCF 电能量
# ---------------------------------------------------------------------------
def _parse_energy(asdu, layout):
    from .asdu import InfoObject
    data = asdu.data
    ioa_size = layout.ioa_size
    count = asdu.count
    elem = C.ELEMENT_SIZE.get(15) if asdu.ti == 0xCE else C.ELEMENT_SIZE.get(37)
    if not count or len(data) < ioa_size:
        asdu.note = "电能量报文无信息体"
        return
    need = ioa_size + count * elem
    sq = asdu.sq
    if not sq:
        need = count * (ioa_size + elem)
    if len(data) < need:
        asdu.note = "电能量报文长度不足(需要%d字节，实际%d字节)" % (need, len(data))
    objects = []
    if sq:
        base = int.from_bytes(data[0:ioa_size], "little")
        pos = ioa_size
        for i in range(count):
            if pos + elem > len(data):
                break
            obj = _decode(None, 37 if asdu.ti == 0xCF else 15, data[pos:pos + elem])
            obj.ioa = base + i
            objects.append(obj)
            pos += elem
    else:
        pos = 0
        for _ in range(count):
            if pos + ioa_size + elem > len(data):
                break
            ioa = int.from_bytes(data[pos:pos + ioa_size], "little")
            pos += ioa_size
            obj = _decode(None, 37 if asdu.ti == 0xCF else 15, data[pos:pos + elem])
            obj.ioa = ioa
            objects.append(obj)
            pos += elem
    asdu.objects = objects
    asdu.note = "电能量%s" % ("（带 CP56 时标）" if asdu.ti == 0xCF else "")


# ---------------------------------------------------------------------------
# 0xD2 文件目录
# ---------------------------------------------------------------------------
def _parse_file_dir(asdu, layout):
    from .asdu import InfoObject
    data = asdu.data
    best = None
    for off in range(0, min(20, len(data))):
        pos = off
        items = []
        ok = True
        while pos < len(data):
            name_len = data[pos]
            if not (1 <= name_len <= 120) or pos + 1 + name_len + 1 > len(data):
                ok = False
                break
            name_bytes = data[pos + 1:pos + 1 + name_len]
            if not all(32 <= b < 127 for b in name_bytes):
                ok = False
                break
            pos += 1 + name_len
            if data[pos] == 0:
                pos += 1
            if pos + 4 + 7 > len(data):
                ok = False
                break
            size = int.from_bytes(data[pos:pos + 4], "little")
            pos += 4
            t = T.cp56_time2a(data[pos:pos + 7])
            pos += 7
            obj = InfoObject(ioa=len(items) + 1, kind="file")
            obj.text = "文件名=%s 大小=%d字节 时间=%s" % (
                name_bytes.decode("ascii", "replace"), size, t[0])
            obj.extra["文件名"] = name_bytes.decode("ascii", "replace")
            obj.extra["文件大小"] = size
            obj.time = t[0]
            items.append(obj)
        if ok and pos == len(data) and items:
            if best is None or len(items) > len(best[1]):
                best = (off, items)
    if best:
        asdu.objects = best[1]
        asdu.note = "文件目录：共%d个文件" % len(best[1])
    else:
        asdu.note = "文件目录结构未识别，仅显示原始数据"


# ---------------------------------------------------------------------------
# 0xC8 切换定值区 / 0xCC 召唤任务 / 0xCD 召唤点 / 0xD0 召唤事件
# ---------------------------------------------------------------------------
def _parse_switch_zone(asdu, layout):
    """0xC8 切换定值区：信息体地址 + 2 字节区号（小端）。"""
    from .asdu import InfoObject
    data = asdu.data
    ioa_size = layout.ioa_size
    need = ioa_size + 2
    if len(data) < need:
        asdu.note = "切换定值区报文长度不足(需要%d字节，实际%d字节)" % (need, len(data))
        asdu.note_warn = True
        return
    ioa = int.from_bytes(data[:ioa_size], "little")
    zone = int.from_bytes(data[ioa_size:ioa_size + 2], "little")
    obj = InfoObject(ioa=ioa, kind="raw", raw=bytes(data[:need]))
    obj.value = zone
    obj.text = "区号=%d" % zone
    asdu.objects = [obj]
    asdu.note = "切换定值区：区号=%d" % zone


def _parse_call_task(asdu, layout):
    """0xCC 召唤任务：IOA + 参数(1) + 起始 CP56Time2a + 结束 CP56Time2a。"""
    from .asdu import InfoObject
    from . import timetags as T
    data = asdu.data
    ioa_size = layout.ioa_size
    need = ioa_size + 1 + 14
    if len(data) < need:
        asdu.note = "召唤任务报文长度不足(需要%d字节，实际%d字节)" % (need, len(data))
        asdu.note_warn = True
        return
    ioa = int.from_bytes(data[:ioa_size], "little")
    param = data[ioa_size]
    t_start = T.cp56_time2a(data[ioa_size + 1:ioa_size + 8])[0]
    t_end = T.cp56_time2a(data[ioa_size + 8:ioa_size + 15])[0]
    obj = InfoObject(ioa=ioa, kind="raw", raw=bytes(data[:need]))
    obj.value = param
    obj.time = t_start
    obj.text = "任务类型=%d 起始=%s 结束=%s" % (param, t_start or "-", t_end or "-")
    asdu.objects = [obj]
    asdu.note = "召唤任务请求"


def _parse_call_point(asdu, layout):
    """0xCD 召唤点：count 个信息体地址（无前导 IOA，count 取自 VSQ 低 7 位）。"""
    from .asdu import InfoObject
    data = asdu.data
    ioa_size = layout.ioa_size
    count = asdu.count
    need = count * ioa_size
    if count == 0 or len(data) < need:
        asdu.note = "召唤点报文长度不足(需要%d字节，实际%d字节)" % (need, len(data))
        asdu.note_warn = True
        return
    objects = []
    for i in range(count):
        start = i * ioa_size
        ioa = int.from_bytes(data[start:start + ioa_size], "little")
        objects.append(InfoObject(ioa=ioa, kind="raw",
                                  raw=bytes(data[start:start + ioa_size])))
    asdu.objects = objects
    asdu.note = "召唤点：共%d个" % count


def _parse_call_event(asdu, layout):
    """0xD0 召唤事件：IOA + 参数(2) + 起始 CP56Time2a + 结束 CP56Time2a。"""
    from .asdu import InfoObject
    from . import timetags as T
    data = asdu.data
    ioa_size = layout.ioa_size
    need = ioa_size + 2 + 14
    if len(data) < need:
        asdu.note = "召唤事件报文长度不足(需要%d字节，实际%d字节)" % (need, len(data))
        asdu.note_warn = True
        return
    ioa = int.from_bytes(data[:ioa_size], "little")
    param = int.from_bytes(data[ioa_size:ioa_size + 2], "little")
    t_start = T.cp56_time2a(data[ioa_size + 2:ioa_size + 9])[0]
    t_end = T.cp56_time2a(data[ioa_size + 9:ioa_size + 16])[0]
    obj = InfoObject(ioa=ioa, kind="raw", raw=bytes(data[:need]))
    obj.value = param
    obj.time = t_start
    obj.text = "事件类型=%d 起始=%s 结束=%s" % (param, t_start or "-", t_end or "-")
    asdu.objects = [obj]
    asdu.note = "召唤事件请求"


HANDLERS = {
    0x2A: _parse_fault_event,
    0xC8: _parse_switch_zone,
    0xC9: _parse_setting_ack,
    0xCA: _parse_setting,
    0xCB: _parse_setting,
    0xCC: _parse_call_task,
    0xCD: _parse_call_point,
    0xCE: _parse_energy,
    0xCF: _parse_energy,
    0xD0: _parse_call_event,
    0xD2: _parse_file_dir,
}
