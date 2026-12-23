# -*- coding: utf-8 -*-
"""协议解析自测：构造标准 101 / 104 报文，校验各类型信息体解码结果，
并验证两种协议对同一 ASDU 的解析结果完全一致。

运行：python tests/test_protocol.py
"""

from __future__ import annotations

import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import engine
from app.protocol import asdu as A
from app.protocol import constants as C
from app.protocol import frame as F
from app.protocol import timetags as T

FAIL = []


def cp56(y, mo, d, h, mi, s, ms=0, dow=2):
    """CP56Time2a：毫秒字段是"分内毫秒"，取值 0..59999，故需 ms + s*1000。"""
    milli = ms + s * 1000
    return bytes([milli & 0xFF, (milli >> 8) & 0xFF, mi, h,
                  (d & 0x1F) | (dow << 5), mo, y - 2000])


IOA_SIZE = 3


def _ioa(v):
    return int(v).to_bytes(IOA_SIZE, "little")


def asdu(ti, objs, cot=3, ca=1, sq=False, count=None):
    """objs: [(ioa, payload_bytes)]，信息体地址按 3 字节（标准 101/104）编码。"""
    if sq:
        payload = _ioa(objs[0][0]) + b"".join(p for _i, p in objs)
    else:
        payload = b"".join(_ioa(ioa) + p for ioa, p in objs)
    n = len(objs) if count is None else count
    vsq = (0x80 if sq else 0) | (n & 0x7F)
    return bytes([ti, vsq, cot, 0]) + struct.pack("<H", ca) + payload


def f104(body, ns=0, nr=0):
    ctrl = bytes([(ns << 1) & 0xFE, ((ns << 1) >> 8) & 0xFF,
                  (nr << 1) & 0xFE, ((nr << 1) >> 8) & 0xFF])
    return bytes([0x68, len(ctrl + body)]) + ctrl + body


def f101(body, la=1, cot2=True):
    c = 0x73
    inner = bytes([c]) + struct.pack("<H", la) + body
    cs = sum(inner) & 0xFF
    L = len(inner)
    return bytes([0x68, L, L, 0x68]) + inner + bytes([cs, 0x16])


def check(desc, cond, extra=""):
    if not cond:
        FAIL.append("%s %s" % (desc, extra))
        print("  [失败] %s %s" % (desc, extra))
    else:
        print("  [通过] %s" % desc)


def decode_one(body, proto="104", layout=None):
    lay = layout or F.detect_layout([F.RawFrame(data=f104(body), proto="104", kind="i")], "104")
    fr = F.RawFrame(data=f104(body), proto="104", kind="i")
    return A.parse_asdu(body, lay), lay


def main():
    print("== 1. 单点遥信 / 双点遥信 ==")
    body = asdu(1, [(0x0001, b"\x01"), (0x0002, b"\x00")])
    a, lay = decode_one(body)
    check("单点遥信对象数", len(a.objects) == 2, len(a.objects))
    check("单点遥信值1", a.objects[0].text == "1(合/动作)", a.objects[0].text)
    check("单点遥信值0", a.objects[1].text == "0(分/复归)", a.objects[1].text)
    check("单点遥信地址", a.objects[1].ioa == 2, a.objects[1].ioa)

    body = asdu(3, [(0x0003, b"\x02")])
    a, _ = decode_one(body)
    check("双点遥信=合", a.objects[0].text == "合", a.objects[0].text)

    print("== 2. 遥测（浮点/归一化/标度化） ==")
    # TI=13 短浮点：4 字节 IEEE754 + 1 字节品质 QDS
    body = asdu(13, [(0x4001, struct.pack("<f", 5.705760955810547) + b"\x00")])
    a, _ = decode_one(body)
    check("短浮点遥测值", abs(a.objects[0].value - 5.705760955810547) < 1e-9, a.objects[0].value)
    check("短浮点遥测文本", a.objects[0].text.startswith("5.70576"), a.objects[0].text)

    body = asdu(9, [(0x4002, struct.pack("<h", 16384) + b"\x00")])
    a, _ = decode_one(body)
    check("归一化遥测 0.5", abs(a.objects[0].value - 0.5) < 1e-9, a.objects[0].value)

    body = asdu(11, [(0x4003, struct.pack("<h", -100) + b"\x00")])
    a, _ = decode_one(body)
    check("标度化遥测 -100", a.objects[0].value == -100, a.objects[0].value)

    print("== 3. 顺序信息体（SQ=1） ==")
    body = asdu(13, [(0x4001, struct.pack("<f", 1.0) + b"\x00"),
                     (0x4002, struct.pack("<f", 2.0) + b"\x00"),
                     (0x4003, struct.pack("<f", 3.0) + b"\x00")], sq=True)
    a, lay = decode_one(body)
    check("SQ 对象数", len(a.objects) == 3, len(a.objects))
    check("SQ 地址递增", [o.ioa for o in a.objects] == [0x4001, 0x4002, 0x4003],
          [o.ioa for o in a.objects])
    check("SQ 值与地址对应", abs(a.objects[2].value - 3.0) < 1e-9, a.objects[2].value)

    print("== 4. SOE（带 CP56 时标） ==")
    t = cp56(2026, 3, 31, 5, 26, 1, 477)
    body = asdu(30, [(0x001C, b"\x01" + t)])
    a, _ = decode_one(body)
    check("SOE 时标", a.objects[0].time == "2026-03-31 05:26:01.477", a.objects[0].time)
    check("SOE 变位", a.objects[0].text == "1(合/动作)", a.objects[0].text)

    body = asdu(31, [(0x0003, b"\x02" + t)])
    a, _ = decode_one(body)
    check("双点SOE=合", a.objects[0].text == "合", a.objects[0].text)

    print("== 5. 累计量（电能量） ==")
    bcr = struct.pack("<i", 12345) + bytes([0x03])
    body = asdu(15, [(0x6401, bcr)])
    a, _ = decode_one(body)
    check("累计量值", a.objects[0].value == 12345, a.objects[0].value)
    check("累计量顺序号", "顺序号=3" in a.objects[0].text, a.objects[0].text)

    print("== 6. 遥控命令 ==")
    # S/E(bit7)：1=选择(预置)，0=执行；SCS: 1=合
    body = asdu(45, [(0x6001, b"\x81")], cot=6)
    a, _ = decode_one(body)
    check("单点遥控合-选择", a.objects[0].text == "合" and a.objects[0].extra["选择/执行"] == "选择",
          a.objects[0].extra["选择/执行"])
    body = asdu(45, [(0x6001, b"\x01")], cot=6)
    a, _ = decode_one(body)
    check("单点遥控合-执行", a.objects[0].text == "合" and a.objects[0].extra["选择/执行"] == "执行",
          a.objects[0].extra["选择/执行"])
    # DCS: 1=分, 2=合；0x82=选择合，0x02=执行合
    body = asdu(46, [(0x6003, b"\x82")], cot=6)
    a, _ = decode_one(body)
    check("双点遥控合-选择", a.objects[0].text == "合" and a.objects[0].extra["选择/执行"] == "选择",
          a.objects[0].extra["选择/执行"])
    body = asdu(46, [(0x6003, b"\x02")], cot=6)
    a, _ = decode_one(body)
    check("双点遥控合-执行", a.objects[0].text == "合" and a.objects[0].extra["选择/执行"] == "执行",
          a.objects[0].extra["选择/执行"])
    body = asdu(46, [(0x6003, b"\x81")], cot=7)
    a, _ = decode_one(body)
    check("双点遥控分-选择确认", a.objects[0].text == "分" and a.objects[0].extra["选择/执行"] == "选择",
          a.objects[0].extra["选择/执行"])
    body = asdu(46, [(0x6003, b"\x01")], cot=10)
    a, _ = decode_one(body)
    check("双点遥控分-执行终止", a.objects[0].text == "分" and a.objects[0].extra["选择/执行"] == "执行",
          a.objects[0].extra["选择/执行"])

    print("== 7. 定值/设定值 ==")
    body = asdu(50, [(0x8801, struct.pack("<f", 12.5) + b"\x00")], cot=6)
    a, _ = decode_one(body)
    check("短浮点设定值", abs(a.objects[0].value - 12.5) < 1e-9, a.objects[0].value)
    body = asdu(112, [(0x8820, struct.pack("<f", 60.0) + b"\x00")])
    a, _ = decode_one(body)
    check("短浮点定值", abs(a.objects[0].value - 60.0) < 1e-9, a.objects[0].value)

    print("== 7b. 厂商定值/参数（2 字节与 3 字节信息体地址） ==")
    # 3 字节地址（104 标准）：区号2 + 特征1 + N×[IOA3 + 类型1 + 长度1 + 值]
    body = bytes.fromhex(
        "CA 03 07 00 01 00 00 00 00 "
        "41 88 00 26 04 00 00 20 41 "
        "42 88 00 26 04 00 00 80 3F "
        "43 88 00 01 01 01")
    lay3 = F.Layout(proto="104", ioa_size=3)
    a, _ = decode_one(body, layout=lay3)
    check("定值(3字节地址)对象数", len(a.objects) == 3, len(a.objects))
    check("定值(3字节地址)首地址", a.objects[0].ioa == 0x8841,
          "%04X" % a.objects[0].ioa)
    check("定值(3字节地址)浮点值", abs(a.objects[0].value - 10.0) < 1e-6,
          a.objects[0].value)
    check("定值(3字节地址)布尔值", a.objects[2].text == "1", a.objects[2].text)
    check("定值(3字节地址)无告警", not getattr(a, "note_warn", False), a.note)

    # 2 字节地址（老 FTU，0x88xx 段）：头 3 字节 + N×[IOA2 + 类型1 + 长度1 + 值]
    body = bytes.fromhex(
        "CA 02 07 00 01 00 00 00 01 "
        "20 88 01 01 01 "
        "21 88 26 04 00 C0 A8 47")
    lay2 = F.Layout(proto="104", ioa_size=2)
    a, _ = decode_one(body, layout=lay2)
    check("定值(2字节地址)对象数", len(a.objects) == 2, len(a.objects))
    check("定值(2字节地址)首地址", a.objects[0].ioa == 0x8820,
          "%04X" % a.objects[0].ioa)
    check("定值(2字节地址)浮点值", abs(a.objects[1].value - 86400.0) < 1.0,
          a.objects[1].value)

    # 读参数请求（COT=6）：区号 + N×IOA，没有值
    body = bytes.fromhex(
        "CA 03 06 00 01 00 00 00 "
        "01 80 00 02 80 00 03 80 00")
    a, _ = decode_one(body, layout=lay3)
    check("读参数请求对象数", len(a.objects) == 3, len(a.objects))
    check("读参数请求地址", [o.ioa for o in a.objects] == [0x8001, 0x8002, 0x8003],
          [hex(o.ioa) for o in a.objects])
    check("读参数请求无值", all(not o.text for o in a.objects))

    print("== 8. 总召唤 / 电能量召唤 / 时钟 / 初始化 ==")
    body = asdu(100, [(0x0000, b"\x14")], cot=6)
    a, _ = decode_one(body)
    check("总召唤 QOI=20", a.objects[0].text == "站总召唤", a.objects[0].text)
    body = asdu(101, [(0x0000, b"\x05")], cot=6)
    a, _ = decode_one(body)
    check("电能量召唤 QCC=5", "总召唤" in a.objects[0].text, a.objects[0].text)
    body = asdu(103, [(0x0000, t)], cot=6)
    a, _ = decode_one(body)
    check("时钟同步时标", a.objects[0].time == "2026-03-31 05:26:01.477", a.objects[0].time)

    # 回归：日字节 bit5-7 是星期，不能当作 IV 无效标志。
    # 2026-10-17 是星期六（dow=6 -> 0xC0），曾整批被判成“时标无效”。
    t_sat = cp56(2026, 10, 17, 0, 11, 2, 116, dow=6)
    check("周六时标有效", T.cp56_time2a(t_sat) == ("2026-10-17 00:11:02.116", True),
          T.cp56_time2a(t_sat))
    for dow in range(1, 8):
        got = T.cp56_time2a(cp56(2026, 10, 17, 0, 11, 2, 116, dow=dow))[0]
        if got != "2026-10-17 00:11:02.116":
            check("星期 %d 时标有效" % dow, False, got)
            break
    else:
        check("周一~周日时标全部有效", True)
    # 分钟字节 bit7 才是 IV；小时字节 bit7 是夏令时（SU），不影响有效性。
    check("分钟字节 IV 判无效",
          T.cp56_time2a(bytes([0, 0, 0x80 | 11, 1, 0xD1, 0x0A, 0x1A]))[1] is False)
    check("小时字节 SU 不影响有效性",
          T.cp56_time2a(bytes([0x44, 0x08, 0x0B, 0x80 | 1, 0xD1, 0x0A, 0x1A]))[0]
          == "2026-10-17 01:11:02.116")
    body = asdu(70, [(0x0000, b"\x02")], cot=4)
    a, _ = decode_one(body)
    check("初始化原因", a.objects[0].text == "远方", a.objects[0].text)

    print("== 9. 未知类型 ==")
    body = asdu(0xE0, [(0x0001, b"\x00")])
    a, _ = decode_one(body)
    check("未知类型不报错且有说明", not a.error and a.note, a.note)

    print("== 9b. 带时标遥测应归入遥测（而非 SOE） ==")
    t36 = cp56(2026, 3, 31, 5, 26, 1, 477)
    body = asdu(36, [(0x4005, struct.pack("<f", 1.25) + b"\x00" + t36)])
    a, _ = decode_one(body)
    check("TI36 分类=yc", a.category == "yc", a.category)
    check("TI36 值", abs(a.objects[0].value - 1.25) < 1e-9, a.objects[0].value)
    check("TI36 时标", a.objects[0].time == "2026-03-31 05:26:01.477", a.objects[0].time)
    check("TI30 分类=soe", F.known_type(30) and C.type_category(30) == "soe",
          C.type_category(30))

    print("== 9c. 全零时标不显示假时间 ==")
    body = asdu(16, [(0x6401, struct.pack("<i", 7) + b"\x00" + b"\x00" * 3)])
    a, _ = decode_one(body)
    check("全零时标为空", a.objects[0].time == "", a.objects[0].time)

    print("== 10. 104 与 101 解析一致性 ==")
    cases = [
        asdu(1, [(0x0001, b"\x01"), (0x0002, b"\x00")]),
        asdu(3, [(0x0003, b"\x02")]),
        asdu(13, [(0x4001, struct.pack("<f", 5.705760955810547) + b"\x00")]),
        asdu(9, [(0x4002, struct.pack("<h", 16384) + b"\x00")]),
        asdu(30, [(0x001C, b"\x01" + t)]),
        asdu(15, [(0x6401, bcr)]),
        asdu(45, [(0x6001, b"\x81")], cot=6),
        asdu(100, [(0x0000, b"\x14")], cot=6),
        asdu(13, [(0x4001, struct.pack("<f", 1.0) + b"\x00"),
                  (0x4002, struct.pack("<f", 2.0) + b"\x00")], sq=True),
    ]
    tmpdir = tempfile.mkdtemp()
    lines104, lines101 = [], []
    for i, body in enumerate(cases):
        lines104.append("2026-03-31 00:00:%02d.000  RX_%03d :  %s" % (
            i, 6 + len(body), " ".join("%02X" % b for b in f104(body, i, i))))
        lines101.append("2026-03-31 00:00:%02d.000  RX_%03d :  %s" % (
            i, 6 + len(body), " ".join("%02X" % b for b in f101(body))))
    p104 = os.path.join(tmpdir, "t104.log")
    p101 = os.path.join(tmpdir, "t101.log")
    open(p104, "w", encoding="utf-8").write("\n".join(lines104) + "\n")
    open(p101, "w", encoding="utf-8").write("\n".join(lines101) + "\n")

    opts = engine.Options(proto="auto")
    r104 = engine.parse_file(p104, opts)
    r101 = engine.parse_file(p101, opts)
    check("104 协议识别", r104.proto == "104", r104.proto)
    check("101 协议识别", r101.proto == "101", r101.proto)
    check("104 无错误", not r104.errors, r104.errors)
    check("101 无错误", not r101.errors, r101.errors)

    def sig(res):
        out = []
        for rec in res.frames:
            a = rec.asdu
            if not a:
                continue
            out.append((a.ti, a.cot, a.ca, tuple(
                (o.ioa, str(o.value), o.text, o.time, o.quality) for o in a.objects)))
        return out

    s104, s101 = sig(r104), sig(r101)
    check("报文条数一致", len(s104) == len(s101), "%d vs %d" % (len(s104), len(s101)))
    check("逐帧解析结果一致", s104 == s101,
          next((i for i, (x, y) in enumerate(zip(s104, s101)) if x != y), "-"))

    print("== 11. v2.3 协议升级（104 U 帧 / 101 TI64 / 厂商扩展 / 性能） ==")
    # 11a. 104 U 帧功能码位于 ctrl[0]
    for func, name in ((0x07, "STARTDT 激活"), (0x0B, "STARTDT 确认"), (0x13, "STOPDT 激活"),
                       (0x23, "STOPDT 确认"), (0x43, "TESTFR 激活"), (0x83, "TESTFR 确认")):
        uf, _ = F.extract_frames(bytes([0x68, 0x04, func, 0x00, 0x00, 0x00]))
        info = F.parse_link(uf[0], F.layout_defaults("104")) if uf else None
        check("104 U帧 " + name,
              info is not None and info.frame_type == "U帧(控制帧)" and info.detail == name,
              info.detail if info else "未识别")
    # 11b. I 帧 L<6 畸形帧不再识别
    fs_bad, left_bad = F.extract_frames(bytes([0x68, 0x04, 0x00, 0x00, 0x00, 0x00]))
    check("104 畸形 I 帧(L=4)不识别", fs_bad == [] and left_bad == 6, (len(fs_bad), left_bad))

    # 11c. TI=64 C_BO_TA_1：BSC(4)+CP56Time2a(7)，长度 11，无 QDS
    lay104 = F.layout_defaults("104")
    t64 = cp56(2026, 12, 23, 0, 30, 5, 123)
    body = asdu(64, [(0x4001, b"\x01\x00\x00\x00" + t64)], cot=6)
    a, _ = decode_one(body, layout=lay104)
    check("TI64 元素长度=11", C.ELEMENT_SIZE.get(64) == 11, C.ELEMENT_SIZE.get(64))
    check("TI64 BSC 值", bool(a.objects) and a.objects[0].text == "0x00000001",
          a.objects[0].text if a.objects else "")
    check("TI64 CP56 时标",
          bool(a.objects) and a.objects[0].time == "2026-12-23 00:30:05.123",
          a.objects[0].time if a.objects else "")
    check("TI64 无品质字节", bool(a.objects) and a.objects[0].quality == "",
          a.objects[0].quality if a.objects else "")

    # 11d. 厂商扩展类型 0xC8/0xCC/0xCD/0xD0（101/104 共用 ASDU 层）
    tt = cp56(2026, 12, 23, 0, 30, 5, 123)
    a, _ = decode_one(asdu(0xC8, [(0x0000, b"\x02\x00")], cot=6), layout=lay104)
    check("0xC8 切换定值区",
          a.note == "切换定值区：区号=2" and bool(a.objects) and a.objects[0].text == "区号=2",
          a.note)
    a, _ = decode_one(asdu(0xCC, [(0x0000, bytes([3]) + tt + tt)], cot=6), layout=lay104)
    check("0xCC 召唤任务",
          a.note == "召唤任务请求" and bool(a.objects) and "任务类型=3" in a.objects[0].text
          and "2026-12-23 00:30:05.123" in a.objects[0].text, a.note)
    a, _ = decode_one(asdu(0xCD, [(0x6001, b""), (0x6002, b""), (0x6003, b"")], cot=6), layout=lay104)
    check("0xCD 召唤点",
          a.note == "召唤点：共3个" and [o.ioa for o in a.objects] == [0x6001, 0x6002, 0x6003],
          a.note)
    a, _ = decode_one(asdu(0xD0, [(0x0000, (0x0102).to_bytes(2, "little") + tt + tt)], cot=6), layout=lay104)
    check("0xD0 召唤事件",
          a.note == "召唤事件请求" and bool(a.objects) and "事件类型=258" in a.objects[0].text,
          a.note)

    # 11e. 101 厂商登录帧 10 C7 IDlo IDhi CS 16
    lb = bytes([0xC7, 0x34, 0x12])
    login = bytes([0x10]) + lb + bytes([sum(lb) & 0xFF, 0x16])
    lf, _ = F.extract_frames(login)
    linfo = F.parse_link(lf[0], F.Layout(proto="101", la_size=2, cot_size=2, ca_size=2, ioa_size=2)) \
        if lf else None
    check("101 厂商登录帧",
          linfo is not None and "厂商登录(0xC7)" in linfo.detail and "0x1234" in linfo.detail,
          linfo.detail if linfo else "未识别")

    # 11f. 快速时间戳解析与旧 strptime 行为一致
    check("快速时间戳解析",
          str(engine.parse_ts("2026-12-02 09:23:11.372")) == "2026-12-02 09:23:11.372000",
          str(engine.parse_ts("2026-12-02 09:23:11.372")))
    check("快速时间戳解析(无毫秒)",
          str(engine.parse_ts("2026-12-02 09:23:11")) == "2026-12-02 09:23:11",
          str(engine.parse_ts("2026-12-02 09:23:11")))
    check("快速时间戳解析(非法返回 None)", engine.parse_ts("not a time") is None)
    parsed = engine.split_log_line("2026-12-02 09:23:11.372  TX_006 :  10 42 f3 00 35 16")
    check("日志行 token 扫描",
          parsed is not None and parsed[1] == "TX" and parsed[2] == bytes.fromhex("1042f3003516"))

    print("\n== 结果 ==")
    if FAIL:
        print("失败 %d 项：" % len(FAIL))
        for f in FAIL:
            print("  - " + f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
