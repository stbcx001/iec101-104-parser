# -*- coding: utf-8 -*-
"""时标（CP56Time2a / CP24Time2a / CP16Time2a）与累计量 BCR 解码。"""

from __future__ import annotations

_MONTH_DAYS = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _valid(year, month, day, hour, minute):
    if not (1 <= month <= 12):
        return False
    if not (0 <= hour <= 23) or not (0 <= minute <= 59):
        return False
    if not (1 <= day <= 31):
        return False
    days = _MONTH_DAYS[month - 1]
    if month == 2 and not (year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)):
        days = 28
    return day <= days


def cp56_time2a(data, with_quality_flags=False):
    """7 字节 CP56Time2a -> (时间字符串, 是否有效)。

    返回示例: '2026-03-31 05:26:01.477'
    无效时返回 '时标无效(原始: ..)'，避免出现 2000-00-00 这类假时间。
    """
    if len(data) < 7:
        return "", False
    if not any(data[:7]):
        # 全 0 表示装置未填时标（常见于未接电能表的累计量），不显示更清爽
        return "", False
    # 毫秒高字节 bit6/bit7 是 IV/SU 标志，取毫秒时须屏蔽，否则会被算成 >60000。
    ms = data[0] | ((data[1] & 0x3F) << 8)
    minute = data[2] & 0x3F
    hour = data[3] & 0x1F
    day = data[4] & 0x1F
    month = data[5] & 0x0F
    year = 2000 + (data[6] & 0x7F)
    # IV 标志只在分钟字节 bit7（IEC 60870-5-4）。
    # 小时字节 bit7 是 SU（夏令时），日字节 bit5-7 是星期，
    # 都不能当无效标志——否则周四~周日的报文会被误判成“时标无效”。
    invalid = bool(data[2] & 0x80)
    ok = _valid(year, month, day, hour, minute) and ms < 60000
    if not ok or invalid:
        return "时标无效(%s)" % " ".join("%02X" % b for b in data[:7]), False
    text = "%04d-%02d-%02d %02d:%02d:%02d.%03d" % (
        year, month, day, hour, minute, ms // 1000, ms % 1000)
    return text, True


def cp24_time2a(data):
    """3 字节 CP24Time2a -> (时间字符串, 是否有效)。"""
    if len(data) < 3:
        return "", False
    if not any(data[:3]):
        return "", False
    ms = data[0] | (data[1] << 8)
    minute = data[2] & 0x3F
    invalid = bool(data[2] & 0x80)
    ok = ms < 60000 and not invalid
    return "%02d:%02d:%02d.%03d" % (minute, 0, ms // 1000, ms % 1000), ok


def cp16_time2a(data):
    """2 字节 CP16Time2a（毫秒）-> (字符串, 是否有效)。

    这 2 字节表示的是持续时间/计时值（0~65535 ms），不是时钟，
    因此不做“小于 1 分钟”的校验，否则长时间计时会被判成无效。
    """
    if len(data) < 2:
        return "", False
    ms = data[0] | (data[1] << 8)
    return "%d ms" % ms, True


def bcr(data):
    """5 字节二进制计数器读数 -> dict(值, 顺序号, 有效标志, 调整标志, 进位标志)。"""
    counter = data[0] | (data[1] << 8) | (data[2] << 16) | (data[3] << 24)
    if counter >= 0x80000000:
        counter -= 0x100000000
    flags = data[4] if len(data) > 4 else 0
    return {
        "value": counter,
        "seq": (flags >> 0) & 0x1F,
        "cy": bool(flags & 0x20),
        "ca": bool(flags & 0x40),
        "iv": bool(flags & 0x80),
    }


def bcr_text(info):
    parts = ["累计值=%d" % info["value"], "顺序号=%d" % info["seq"]]
    if info["cy"]:
        parts.append("进位")
    if info["ca"]:
        parts.append("计数器被调整")
    if info["iv"]:
        parts.append("无效")
    return ",".join(parts)


def fallback_time(raw, base_year=None):
    """无法可靠解码时的兜底显示。"""
    return " ".join("%02X" % b for b in raw)
