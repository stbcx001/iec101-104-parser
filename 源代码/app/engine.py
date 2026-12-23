# -*- coding: utf-8 -*-
"""解析引擎：日志读取 -> 帧/ASDU 解析 -> 文本报告 / CSV / 错误日志。"""

from __future__ import annotations

import csv
import datetime
import html
import io
import os
import re
from dataclasses import dataclass, field

from .protocol import asdu as A
from .protocol import constants as C
from .protocol import frame as F

TS_RE = re.compile(
    r"^\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2}[ T]\d{1,2}:\d{2}:\d{2}(?:[.,]\d{1,6})?)"
    r"\s*(.*)$")
HEX_RE = re.compile(r"^(?:[0-9A-Fa-f]{2})$")
# 一次扫描取出所有“恰好两位十六进制”的独立 token（等价于旧版 re.split + HEX_RE 过滤）
_HEX_TOKEN_RE = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?![0-9A-Fa-f])")
DIR_PATTERNS = (
    (re.compile(r"(?<![A-Za-z0-9])RX(?![A-Za-z0-9])|接收|上行|↑"), "RX"),
    (re.compile(r"(?<![A-Za-z0-9])TX(?![A-Za-z0-9])|发送|下行|↓"), "TX"),
)

FILTER_KEYS = ("yx", "yc", "yk", "soe", "gz", "zz", "dz", "dze", "clock", "init", "file", "other")


@dataclass
class Options:
    proto: str = "auto"
    show_raw: bool = True
    show_link: bool = True
    show_quality: bool = True
    show_link_frames: bool = False
    categories: set = field(default_factory=lambda: set(FILTER_KEYS))
    table: object = None
    max_frames: int = 0
    verbose_log: bool = True


@dataclass
class FrameRecord:
    index: int = 0
    line_no: int = 0
    ts: str = ""
    direction: str = ""
    proto: str = ""
    frame_type: str = ""
    length: int = 0
    raw_hex: str = ""
    link_text: str = ""
    checksum_ok: bool = None
    asdu: object = None
    dt: object = None            # 时间戳解析成 datetime，供时间筛选
    problems: list = field(default_factory=list)


@dataclass
class FileResult:
    path: str = ""
    name: str = ""
    proto: str = ""
    layout_text: str = ""
    frames: list = field(default_factory=list)
    total_lines: int = 0
    leftover_bytes: int = 0
    unframed_lines: int = 0
    skipped_frames: int = 0
    link_frames: int = 0
    cat_frames: dict = field(default_factory=dict)
    cat_objects: dict = field(default_factory=dict)
    ti_counter: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    table_name: str = ""
    proto_note: str = ""
    elapsed: float = 0.0
    dt_min: object = None        # 报文最早时间
    dt_max: object = None        # 报文最晚时间

    @property
    def ts_min(self):
        return _fmt_dt(self.dt_min)

    @property
    def ts_max(self):
        return _fmt_dt(self.dt_max)


TS_FORMATS = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M")


def parse_ts(ts):
    """把日志行首的时间戳解析为 datetime；无法解析返回 None。"""
    if not ts:
        return None
    ts = ts.strip()
    # 快速路径：YYYY-MM-DD HH:MM:SS[.ffffff]（现场日志绝大多数是这种格式，
    # 避免 strptime 的格式串解析与 locale 开销，带毫秒的报文可快数倍）
    if (len(ts) >= 19 and ts[4] == "-" and ts[7] == "-"
            and ts[10] in (" ", "T") and ts[13] == ":" and ts[16] == ":"):
        try:
            frac = ts[20:]
            if len(ts) > 19 and (ts[19] != "." or not frac.isdigit() or len(frac) > 6):
                raise ValueError
            return datetime.datetime(
                int(ts[0:4]), int(ts[5:7]), int(ts[8:10]),
                int(ts[11:13]), int(ts[14:16]), int(ts[17:19]),
                int(frac.ljust(6, "0")) if frac else 0)
        except ValueError:
            pass
    for fmt in TS_FORMATS:
        try:
            return datetime.datetime.strptime(ts, fmt)
        except ValueError:
            continue
    return None


def parse_ts_input(text):
    """解析用户输入的时间（宽松：允许 / 分隔、缺省毫秒）。"""
    if not text:
        return None
    text = text.strip().replace("/", "-").replace("T", " ")
    return parse_ts(text)


def _fmt_dt(dt):
    if dt is None:
        return ""
    return dt.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _in_time(rec, t_from, t_to):
    """帧是否落在筛选时间窗内；无时标的帧一律保留，避免筛掉数据。"""
    if t_from is None and t_to is None:
        return True
    if rec.dt is None:
        return True
    if t_from is not None and rec.dt < t_from:
        return False
    if t_to is not None and rec.dt > t_to:
        return False
    return True


def results_time_span(results):
    """返回 (最早, 最晚) datetime；用于把筛选范围锁死在报文起止时间之间。"""
    lows = [r.dt_min for r in results if r.dt_min is not None]
    highs = [r.dt_max for r in results if r.dt_max is not None]
    return (min(lows) if lows else None, max(highs) if highs else None)


# ---------------------------------------------------------------------------
# 读取日志行
# ---------------------------------------------------------------------------
def decode_file(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", "replace"), "latin-1"


def split_log_line(line):
    """返回 (时间戳, 方向, 字节串)；不是报文行时返回 None。"""
    m = TS_RE.match(line)
    ts = ""
    rest = line
    if m:
        ts = m.group(1).replace("/", "-")
        if "T" in ts:
            ts = ts.replace("T", " ")
        rest = m.group(2)
    direction = ""
    for pat, tag in DIR_PATTERNS:
        if pat.search(rest):
            direction = tag
            break
    tokens = _HEX_TOKEN_RE.findall(rest)
    if len(tokens) < 2:
        return None
    return ts, direction, bytes.fromhex("".join(tokens))


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------
def parse_file(path, options: Options, progress=None):
    import time
    t0 = time.time()
    result = FileResult(path=path, name=os.path.basename(path))
    text, _enc = decode_file(path)
    lines = text.splitlines()
    result.total_lines = len(lines)

    # 1) 收集全部字节流（保留每行的起止偏移，便于回溯原始行）
    chunks = []
    for i, line in enumerate(lines):
        parsed = split_log_line(line)
        if not parsed:
            continue
        ts, direction, data = parsed
        chunks.append((i + 1, ts, direction, data))

    if not chunks:
        result.errors.append((0, "", "文件中未找到可识别的报文行", ""))
        result.elapsed = time.time() - t0
        return result

    proto_hint = options.proto
    # 2) 逐行提取帧：逐行处理可保留时间戳与方向
    #    提取阶段固定用 auto（101 优先、失败再试 104），保证手动选错协议时
    #    仍能拿到真实帧，而不是把 101 字节硬解成 104 假帧。
    frames = []
    leftovers = 0
    unframed_lines = 0
    for line_no, ts, direction, data in chunks:
        got, left = F.extract_frames(data, "auto")
        if got:
            leftovers += left if left > 32 else 0   # 少量剩余多为传输封装头/尾
        elif left:
            unframed_lines += 1
            leftovers += left
        dt = parse_ts(ts) if got else None
        for fr in got:
            rec = FrameRecord(line_no=line_no, ts=ts, direction=direction,
                              proto=fr.proto, length=len(fr.data), raw_hex=fr.hex,
                              checksum_ok=fr.checksum_ok, dt=dt)
            rec._frame = fr
            frames.append(rec)
    if not frames:
        result.errors.append((0, "", "未提取到有效的 101/104 报文帧", ""))
        result.elapsed = time.time() - t0
        return result

    # 3) 协议与帧头布局自校准
    raw_frames = [r._frame for r in frames]
    detected = F.detect_protocol(raw_frames)
    if proto_hint in ("101", "104") and detected != proto_hint:
        # 手动指定与实际不符时不能"照错解析"：以实际识别结果为准并明确提示
        result.proto_note = (
            "手动指定 IEC%s 与实际报文不符（实际识别为 IEC%s），已自动切换为 IEC%s 解析"
            % (proto_hint, detected, detected))
    proto_hint = detected
    proto_frames = [f for f in raw_frames if f.proto == proto_hint] or raw_frames
    layout = F.detect_layout(proto_frames, proto_hint)
    result.proto = layout.proto
    result.layout_text = layout.describe()
    result.leftover_bytes = leftovers
    result.unframed_lines = unframed_lines

    # 丢弃与判定协议不一致的"伪帧"（多为封装字节里偶然出现的 68）
    mismatched = [r for r in frames if r._frame.proto != layout.proto]
    if mismatched:
        result.skipped_frames = len(mismatched)
        frames = [r for r in frames if r._frame.proto == layout.proto]

    # 4) 逐帧解析链路层 + ASDU
    cat_frames = {}
    cat_objects = {}
    ti_counter = {}
    keep = []
    for idx, rec in enumerate(frames, 1):
        rec.index = idx
        fr = rec._frame
        link = F.parse_link(fr, layout)
        rec.frame_type = link.frame_type
        if options.show_link:
            parts = []
            if link.link_addr is not None:
                parts.append("链路地址=%d" % link.link_addr)
            if link.detail:
                parts.append(link.detail)
            if link.checksum_ok is True:
                parts.append("校验和正确")
            elif link.checksum_ok is False:
                parts.append("校验和错误")
            rec.link_text = "  ".join(parts)
        if rec.checksum_ok is False:
            rec.problems.append("链路校验和错误")
            result.warnings.append((rec.line_no, rec.ts, "链路校验和错误", rec.raw_hex))

        asdu_bytes = F.split_asdu(fr, layout)
        if not asdu_bytes:
            if fr.proto == "101" and fr.kind == "fixed":
                result.link_frames += 1
            elif fr.proto == "104" and fr.kind in ("s", "u"):
                result.link_frames += 1
            else:
                rec.problems.append("未取到ASDU")
                result.warnings.append((rec.line_no, rec.ts, "帧内未取到ASDU", rec.raw_hex))
            keep.append(rec)
            continue
        asdu = A.parse_asdu(asdu_bytes, layout)
        rec.asdu = asdu
        ti_counter[asdu.ti] = ti_counter.get(asdu.ti, 0) + 1
        cat = asdu.category
        if asdu.ti in F.VENDOR_TYPES:
            cat = F.VENDOR_TYPES[asdu.ti][2]
            if asdu.note and "未识别" in asdu.note:
                rec.problems.append(asdu.note)
        cat_frames[cat] = cat_frames.get(cat, 0) + 1
        cat_objects[cat] = cat_objects.get(cat, 0) + len(asdu.objects)
        if asdu.error:
            rec.problems.append(asdu.error)
            result.errors.append((rec.line_no, rec.ts, "ASDU解析错误: " + asdu.error, rec.raw_hex))
        elif asdu.note and asdu.note_warn:
            result.warnings.append((rec.line_no, rec.ts,
                                    "%s: %s" % (asdu.ti_name, asdu.note), rec.raw_hex))
        keep.append(rec)
        if progress and idx % 200 == 0:
            progress(idx, len(frames))

    result.frames = keep
    result.cat_frames = cat_frames
    result.cat_objects = cat_objects
    result.ti_counter = ti_counter
    if options.table is not None and getattr(options.table, "loaded", False):
        result.table_name = options.table.describe()
    stamps = [r.dt for r in keep if r.dt is not None]
    if stamps:
        result.dt_min = min(stamps)
        result.dt_max = max(stamps)
    result.elapsed = time.time() - t0
    return result


# ---------------------------------------------------------------------------
# 文本渲染
# ---------------------------------------------------------------------------
_PREFIX = {
    "yc": "遥测",
    "yx": "遥信",
    "soe": "SOE",
    "yk": "遥控",
    "dze": "定值",
    "dz": "电能量",
    "gz": "故障事件",
    "zz": "总召唤",
    "clock": "时钟",
    "init": "初始化",
    "file": "文件",
    "other": "信息体",
}

_KIND_CAT = {
    C.K_SPI: "yx",
    C.K_DPI: "yx",
    C.K_VTI: "yx",
    C.K_BIT32: "yx",
    C.K_PSCNA: "yx",
    C.K_FLOAT: "yc",
    C.K_NVA: "yc",
    C.K_SVA: "yc",
    C.K_BCR: "dz",
    C.K_SCO: "yk",
    C.K_DCO: "yk",
    C.K_RCO: "yk",
}


def _cat_for_ioa(cat, ioa):
    """把报文分类映射到点表组别，用于精确查点。"""
    if cat in ("yx", "yc", "yk", "dz", "dze"):
        return cat
    if cat == "soe":
        return "yx"
    if ioa >= 0x8000:
        return "dze"
    if ioa >= 0x6400:
        return "dz"
    if ioa >= 0x6000:
        return "yk"
    if ioa >= 0x4000:
        return "yc"
    return "yx"


def _obj_line(obj, asdu, cat, options):
    table = options.table
    loaded = table is not None and getattr(table, "loaded", False)
    ti = asdu.ti

    # --- 文件目录（0xD2）：地址是文件序号，与四遥点号无关，不做点表映射 ---
    if ti == 0xD2:
        pieces = ["文件信息体地址：%04X(序号%d)" % (obj.ioa, obj.ioa)]
        if obj.text:
            pieces.append("值：%s" % obj.text)
        if obj.time and "时间=" not in obj.text:
            pieces.append("时标：%s" % obj.time)
        return ",".join(pieces)

    # --- 命令/召唤/时钟/初始化等无"四遥地址"语义的类型 ---
    if ti == 100:
        return "总召唤限定词：%s(%d)" % (obj.text, obj.value if obj.value is not None else 0)
    if ti == 101:
        return "电能量召唤限定词：%s" % obj.text
    if ti == 103:
        return "时钟同步时标：%s" % (obj.time or obj.text)
    if ti == 70:
        return "初始化原因：%s" % obj.text
    if ti in (102, 104, 105, 106, 107):
        return "信息体：%s" % (obj.text or "无")
    if ti in (113,):
        return "参数激活信息体：%s" % (obj.text or obj.raw.hex(" "))

    # --- 厂商故障事件里的混合信息体：按元素类别给出遥信/遥测前缀 ---
    if cat == "gz":
        cat = _KIND_CAT.get(obj.kind, "gz")
        prefix = _PREFIX.get(cat, "故障事件")
    else:
        prefix = _PREFIX.get(cat, "信息体")

    cat_key = _cat_for_ioa(cat, obj.ioa)
    point = None
    if obj.kind == "setting":
        if 0x8000 <= obj.ioa < 0x9000:
            base = 0x8800 if obj.ioa >= 0x8800 else 0x8000
            seq = obj.ioa - base
        else:
            base = None
            seq = obj.ioa & 0xFF
        addr_text = "8800+%d(序号%d)" % (seq, seq)
        if loaded:
            point = table.lookup_setting(seq, base)
            if point:
                obj.ioa = point.ioa
                addr_text = "%04X(点号%d)" % (point.ioa, table.point_no(point.ioa, "dze"))
        prefix = "定值"
    elif loaded:
        point = table.lookup(obj.ioa, cat_key)
        addr_text = "%04X(点号%d)" % (obj.ioa, table.point_no(obj.ioa, cat_key))
    else:
        if 0x4000 <= obj.ioa < 0x6000:
            pno = obj.ioa - 0x4000
        elif obj.ioa >= 0x8800:
            pno = obj.ioa - 0x8800
        elif obj.ioa >= 0x8000:
            pno = obj.ioa - 0x8000
        elif obj.ioa >= 0x6000:
            pno = obj.ioa - 0x6000
        else:
            pno = obj.ioa
        addr_text = "%04X(点号%d)" % (obj.ioa, pno)

    pieces = ["%s信息体地址：%s" % (prefix, addr_text)]
    if point is not None:
        pieces.append("点号名称：%s" % point.display)
    if obj.extra.get("命令"):
        pieces.append("命令：%s" % obj.extra["命令"])
    if obj.extra.get("选择/执行"):
        pieces.append("方式：%s" % obj.extra["选择/执行"])
    if obj.text:
        text = obj.text
        numeric = getattr(point, "dtype", "") not in ("Boolean", "String", "") if point else True
        bool_param = obj.extra.get("数据类型") in ("布尔", "字符串")
        if point is not None and point.unit and cat in ("yc", "dz", "dze") \
                and numeric and not bool_param:
            text = "%s %s" % (text, point.unit)
        pieces.append("值：%s" % text)
    if options.show_quality and obj.quality:
        pieces.append("品质：%s" % obj.quality)
    if obj.time:
        pieces.append("时标：%s" % obj.time)
    return ",".join(pieces)


def _file_header_lines(result: FileResult, options: Options, time_from=None, time_to=None):
    """文件头部的说明行（TXT / HTML 共用，保证两处口径一致）。"""
    lines = []
    add = lines.append
    add("=" * 100)
    add("文件：%s" % result.path)
    proto_name = "IEC 60870-5-104" if result.proto == "104" else "IEC 60870-5-101"
    add("协议：%s（%s）  %s" % (
        proto_name, "自动识别" if options.proto == "auto" else "手动指定", result.layout_text))
    if result.proto_note:
        add("提示：%s" % result.proto_note)
    if result.table_name:
        add("点表：%s" % result.table_name)
    total_objects = sum(result.cat_objects.values())
    add("统计：帧 %d（其中链路帧 %d），信息体 %d，告警 %d，错误 %d，耗时 %.2fs" % (
        len(result.frames), result.link_frames, total_objects,
        len(result.warnings), len(result.errors), result.elapsed))
    if result.dt_min is not None:
        add("报文时间：%s ~ %s" % (result.ts_min, result.ts_max))
    if time_from is not None or time_to is not None:
        add("时间筛选：%s ~ %s（仅显示该区间内的帧）" % (
            _fmt_dt(time_from) or "(不限)", _fmt_dt(time_to) or "(不限)"))
    if result.unframed_lines:
        add("提示：有 %d 行、共 %d 字节未构成完整帧（可能被截断或含非报文数据）"
            % (result.unframed_lines, result.leftover_bytes))
    if result.skipped_frames:
        add("提示：另有 %d 个与当前协议不符的疑似帧已被跳过" % result.skipped_frames)
    add("=" * 100)
    return lines


def _frame_cat(rec) -> str:
    """帧的类别键（与分类统计同一套键）；链路帧返回 link。"""
    asdu = rec.asdu
    if asdu is None:
        return "link"
    if asdu.ti in F.VENDOR_TYPES:
        return F.VENDOR_TYPES[asdu.ti][2]
    return asdu.category


def _frame_lines(rec, options: Options, cat: str, remaining: int = 0):
    """单帧的全部输出行。返回 (lines, 信息体数, 是否被显示上限截断)。"""
    asdu = rec.asdu
    lines = []
    add = lines.append
    add("[%04d] %s  %s  %s %s  长度%d" % (
        rec.index, rec.ts or "(无时间戳)", _dir_text(rec.direction),
        "IEC" + rec.proto, rec.frame_type, rec.length))
    if options.show_raw:
        add("  原始报文：%s" % rec.raw_hex)
    if options.show_link and rec.link_text:
        add("  链路信息：%s" % rec.link_text)
    if asdu is None:
        if rec.problems:
            add("  说明：%s" % "；".join(rec.problems))
        return lines, 0, False
    add("  类型标识：%d %s(%s)" % (asdu.ti, asdu.ti_name, asdu.ti_code))
    add("  可变结构限定词：0x%02X 信息体数=%d %s" % (
        asdu.vsq, asdu.count, "顺序(SQ=1)" if asdu.sq else "离散(SQ=0)"))
    add("  传送原因：%d %s%s%s  公共地址：%d(0x%02X)" % (
        asdu.cot, asdu.cot_name, "(否定确认)" if asdu.pn else "",
        "(试验)" if asdu.test else "", asdu.ca, asdu.ca))
    if asdu.note:
        add("  说明：%s" % asdu.note)
    if asdu.error:
        add("  【错误】%s" % asdu.error)
    n = 0
    for obj in asdu.objects:
        add("  " + _obj_line(obj, asdu, cat, options))
        n += 1
        if remaining and n >= remaining:
            add("  ...（已达到显示上限，完整内容见导出文件）")
            return lines, n, True
    return lines, n, False


def render_file(result: FileResult, options: Options, out, max_objects=0,
                time_from=None, time_to=None):
    """把解析结果写入文本流。time_from/time_to 为 datetime，用于时间筛选。"""
    w = out.write
    for line in _file_header_lines(result, options, time_from, time_to):
        w(line + "\n")
    w("\n")

    shown = 0
    for rec in result.frames:
        if not _in_time(rec, time_from, time_to):
            continue
        cat = _frame_cat(rec)
        if rec.asdu is None:
            if not options.show_link_frames:
                continue
        elif cat not in options.categories:
            continue
        lines, n, trunc = _frame_lines(
            rec, options, cat, remaining=(max_objects - shown) if max_objects else 0)
        for line in lines:
            w(line + "\n")
        if trunc:
            return
        shown += n
        w("\n")


def _dir_text(direction):
    if direction == "RX":
        return "RX(上行)"
    if direction == "TX":
        return "TX(下行)"
    return "方向未知"


def _stats_text(result: FileResult):
    lines = []
    lines.append("---- 分类统计 ----\n")
    order = [("yx", "遥信"), ("yc", "遥测"), ("yk", "遥控"), ("soe", "SOE/事件"),
             ("gz", "故障事件"), ("zz", "总召唤"), ("dz", "电能量"),
             ("dze", "定值/参数"), ("clock", "时钟同步"), ("init", "初始化"),
             ("file", "文件传输"), ("other", "其他")]
    for key, name in order:
        f = result.cat_frames.get(key, 0)
        o = result.cat_objects.get(key, 0)
        if f or o:
            lines.append("  %-10s 报文 %5d 帧   信息体 %6d 个\n" % (name, f, o))
    if result.ti_counter:
        lines.append("---- 类型标识统计 ----\n")
        for ti in sorted(result.ti_counter):
            name = C.type_name(ti)[0]
            lines.append("  0x%02X %-28s %6d 帧\n" % (ti, name, result.ti_counter[ti]))
    return "".join(lines)


def render_summary(results, options):
    out = io.StringIO()
    w = out.write
    w("=" * 100 + "\n")
    w("解析汇总\n")
    w("=" * 100 + "\n")
    for r in results:
        w("\n【%s】\n" % r.name)
        w("  协议：IEC%s  %s\n" % (r.proto, r.layout_text))
        w("  帧数：%d  信息体：%d  告警：%d  错误：%d  耗时：%.2fs\n" % (
            len(r.frames), sum(r.cat_objects.values()), len(r.warnings), len(r.errors),
            r.elapsed))
        w(_stats_text(r))
    w("\n" + "=" * 100 + "\n")
    return out.getvalue()


def write_csv(results, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        wr = csv.writer(f)
        wr.writerow(["文件", "时间", "方向", "协议", "帧类型", "类型标识", "类型名称",
                     "传送原因", "公共地址", "信息体地址", "点号", "点号名称",
                     "值", "品质", "时标", "帧序号"])
        for r in results:
            for rec in r.frames:
                a = rec.asdu
                if a is None:
                    continue
                for obj in a.objects:
                    wr.writerow([
                        r.name, rec.ts, rec.direction, "IEC" + rec.proto, rec.frame_type,
                        a.ti, a.ti_name, "%d %s" % (a.cot, a.cot_name), a.ca,
                        "%04X" % obj.ioa, "", "", obj.text, obj.quality, obj.time, rec.index])
    return path


def render_log(results):
    """生成运行日志文本（错误/告警均定位到行号+时间+报文）。"""
    out = io.StringIO()
    f = out
    f.write("报文解析工具 运行日志\n")
    f.write("生成时间：%s\n" % _now())
    f.write("=" * 90 + "\n")
    total_w = total_e = 0
    for r in results:
        f.write("\n【%s】\n" % r.name)
        f.write("  协议：IEC%s  %s\n" % (r.proto, r.layout_text))
        if r.proto_note:
            f.write("  提示：%s\n" % r.proto_note)
        f.write("  总行数：%d  有效帧：%d  未成帧：%d 行/%d 字节  跳过伪帧：%d\n" % (
            r.total_lines, len(r.frames), r.unframed_lines, r.leftover_bytes,
            r.skipped_frames))
        if r.table_name:
            f.write("  点表：%s\n" % r.table_name)
        f.write("  告警 %d 条，错误 %d 条\n" % (len(r.warnings), len(r.errors)))
        total_w += len(r.warnings)
        total_e += len(r.errors)
        for level, items in (("错误", r.errors), ("告警", r.warnings)):
            for line_no, ts, msg, hexstr in items[:500]:
                f.write("  [%s] 第%d行 %s %s\n" % (level, line_no, ts or "", msg))
                if hexstr:
                    f.write("        报文：%s\n" % hexstr)
            if len(items) > 500:
                f.write("  ...（该文件另有 %d 条同类记录未列出）\n" % (len(items) - 500))
    f.write("\n" + "=" * 90 + "\n")
    f.write("合计：告警 %d 条，错误 %d 条\n" % (total_w, total_e))
    f.write("结论：%s\n" % ("全部报文解析成功，无错误。" if total_e == 0 else "存在解析错误，请按上方定位核对报文。"))
    return out.getvalue()


def write_log(results, path):
    text = render_log(results)
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write(text)
    return path


def _now():
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def render_all(results, options, max_objects=0, time_from=None, time_to=None):
    out = io.StringIO()
    for r in results:
        render_file(r, options, out, max_objects=max_objects,
                    time_from=time_from, time_to=time_to)
        out.write("\n" + "-" * 100 + "\n")
        out.write(_stats_text(r))
        out.write("\n")
    out.write(render_summary(results, options))
    return out.getvalue()


# ---------------------------------------------------------------------------
# 行着色 / HTML 导出
# ---------------------------------------------------------------------------
# 顺序敏感：越具体的规则越靠前
LINE_TAG_RULES = (
    ("【错误】", "err"),
    ("校验和错误", "warn"),
    ("故障事件信息体地址", "gz"),
    ("SOE信息体地址", "soe"),
    ("遥测信息体地址", "yc"),
    ("遥信信息体地址", "yx"),
    ("遥控信息体地址", "yk"),
    ("定值信息体地址", "dze"),
    ("电能量信息体地址", "dz"),
    ("文件信息体地址", "file"),
    ("总召唤限定词", "zz"),
    ("电能量召唤限定词", "zz"),
    ("时钟同步时标", "clock"),
    ("初始化原因", "init"),
    ("说明：", "note"),
)

TAG_COLORS = {
    "hdr": "#12467e", "yc": "#0b5fa5", "yx": "#176b37", "yk": "#6b3f9d",
    "gz": "#b03030", "soe": "#9a6400", "dz": "#0f6b6b", "dze": "#8a4b00",
    "err": "#c00000", "warn": "#a05000", "note": "#666666",
    "file": "#2f6f8f", "zz": "#1a6a8a", "clock": "#5a5a9a", "init": "#7a6a1a",
}
TAG_BOLD = {"hdr", "err"}


def classify_line(line):
    """给一行解析文本归类，供界面着色与 HTML 导出共用。"""
    if line.startswith("["):
        return "hdr"
    for needle, tag in LINE_TAG_RULES:
        if needle in line:
            return tag
    return ""


_HTML_CSS = """
* { box-sizing: border-box; }
body { margin:0; background:#eef1f5; color:#1f2328;
       font-family:"Microsoft YaHei UI","微软雅黑","Segoe UI",Arial,sans-serif; }
.wrap { max-width:1560px; margin:0 auto; background:#fff; min-height:100vh;
        padding:20px 26px 70px; box-shadow:0 1px 6px rgba(0,0,0,.10); }
h1 { font-size:19px; margin:0 0 6px; color:#12467e; font-weight:700; }
.meta { font-size:12px; color:#666; margin:0 0 4px; }
.legend { margin:8px 0 12px; font-size:12px; color:#555; }
.legend i { font-style:normal; padding:1px 7px; margin-right:10px; border-radius:3px;
            background:#f6f8fb; border:1px solid #e3e8ef; }
hr { border:0; border-top:1px solid #e3e8ef; margin:14px 0 10px; }
pre { margin:0; font-family:Consolas,"Cascadia Mono","Courier New",monospace;
      font-size:12.5px; line-height:1.62; white-space:pre; overflow-x:auto;
      tab-size:4; }
.body { margin:0; font-family:Consolas,"Cascadia Mono","Courier New",monospace;
        font-size:12.5px; line-height:1.62; overflow-x:auto;
        tab-size:4; border:1px solid #e3e8ef; border-radius:8px; padding:8px 12px; }
.ln { display:block; min-height:1.62em; white-space:pre; }
.ln:hover { background:#f2f7ff; }
.ln.hdr   { color:#12467e; font-weight:700; }
.ln.yc    { color:#0b5fa5; }
.ln.yx    { color:#176b37; }
.ln.yk    { color:#6b3f9d; }
.ln.gz    { color:#b03030; }
.ln.soe   { color:#9a6400; }
.ln.dz    { color:#0f6b6b; }
.ln.dze   { color:#8a4b00; }
.ln.file  { color:#2f6f8f; }
.ln.zz    { color:#1a6a8a; }
.ln.clock { color:#5a5a9a; }
.ln.init  { color:#7a6a1a; }
.ln.err   { color:#c00000; font-weight:700; background:#fff5f5; }
.ln.warn  { color:#a05000; }
.ln.note  { color:#666; }

/* ---- 筛选工具栏 ---- */
.toolbar { position:sticky; top:0; z-index:20; background:#fff;
           border:1px solid #d8e2ee; border-radius:8px; padding:10px 12px;
           margin:6px 0 12px; box-shadow:0 2px 8px rgba(15,40,80,.08);
           font-size:13px; color:#24343f; }
.toolbar .row { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
.toolbar .row + .row { margin-top:8px; padding-top:8px; border-top:1px dashed #eef1f5; }
.toolbar .t { font-weight:700; color:#12467e; }
.toolbar .sep, .toolbar .hint { color:#8a98a8; }
.toolbar .hint { font-size:12px; }
.toolbar input[type=datetime-local] { border:1px solid #cfd8e3; border-radius:5px;
           padding:3px 6px; font-size:12.5px; color:#24343f; background:#fff; width:200px; }
.toolbar input[type=datetime-local]:focus { outline:2px solid #cfe0f7; border-color:#7fa9de; }
.toolbar button { border:1px solid #cfd8e3; background:#f6f8fb; border-radius:5px;
           padding:3px 10px; font-size:12.5px; cursor:pointer; color:#24343f; }
.toolbar button:hover { background:#eaf1fb; border-color:#9fc0e8; }
.toolbar button.mini { padding:2px 8px; font-size:12px; color:#12467e; }
.ck { display:inline-flex; align-items:center; gap:4px; padding:2px 9px;
      border:1px solid #e3e8ef; border-radius:14px; background:#fafbfd;
      cursor:pointer; user-select:none; }
.ck:hover { border-color:#9fc0e8; background:#f2f7ff; }
.ck input { margin:0; }
.ck:has(input:checked) { border-color:#b7cdea; background:#f2f7ff; }
.cnt { margin-left:auto; color:#12467e; font-weight:700; white-space:nowrap; }
.state { font-size:12px; color:#8a98a8; white-space:nowrap; padding:1px 8px;
         border:1px solid #e3e8ef; border-radius:10px; background:#fafbfd; }
.state.on { color:#176b37; border-color:#bfe0cb; background:#f2fbf5; }
.state.warn { color:#a05000; border-color:#f0d6b4; background:#fff8ee; }
.empty { display:none; padding:24px 8px; color:#8a98a8; font-size:13px; text-align:center; }
.blk { display:block; }
.blk[data-cat] { margin-bottom:7px; }
.blk:hover { background:#fcfdff; }
.stats { margin-top:14px; font-family:Consolas,"Cascadia Mono","Courier New",monospace;
         font-size:12.5px; line-height:1.62; overflow-x:auto;
         border:1px solid #e3e8ef; border-radius:8px; padding:8px 12px; background:#fbfcfd; }
"""

# 报文类型（与分类统计同一套类别键）
_CAT_ORDER = (
    ("yx", "遥信"), ("yc", "遥测"), ("yk", "遥控"), ("soe", "SOE/事件"),
    ("gz", "故障事件"), ("zz", "总召唤"), ("dz", "电能量"), ("dze", "定值/参数"),
    ("clock", "时钟同步"), ("init", "初始化"), ("file", "文件传输"),
    ("other", "其他"), ("link", "链路帧"),
)

_HTML_JS = """
(function(){
  var blocks = Array.prototype.slice.call(document.querySelectorAll('.blk[data-cat]'));
  var heads  = Array.prototype.slice.call(document.querySelectorAll('.blk[data-fhd]'));
  var cks    = Array.prototype.slice.call(document.querySelectorAll('.toolbar input.cat'));
  var t1 = document.getElementById('tf-from');
  var t2 = document.getElementById('tf-to');
  var cnt = document.getElementById('tf-cnt');
  var tip = document.getElementById('tf-state');
  var box = document.getElementById('tf-reset');
  var empty = document.getElementById('tf-empty');
  var total = blocks.length;
  var i, k;

  function pad(n){ return (n < 10 ? '0' : '') + n; }
  function mk(y, mo, d, h, mi, s, ms){
    return new Date(y, mo - 1, d, h, mi, s, ms || 0).getTime();
  }
  // 帧时间：'YYYY-MM-DD HH:MM:SS.mmm'
  function parseTs(v){
    if(!v){ return NaN; }
    var m = /^(\\d{4})-(\\d{1,2})-(\\d{1,2})[ T](\\d{1,2}):(\\d{1,2}):(\\d{1,2})(?:[.,](\\d{1,3}))?/.exec(v);
    if(!m){ return NaN; }
    var ms = m[7] ? parseInt((m[7] + '00').substring(0, 3), 10) : 0;
    var t = mk(+m[1], +m[2], +m[3], +m[4], +m[5], +m[6], ms);
    return isNaN(t) ? NaN : t;
  }
  // 输入框值：'YYYY-MM-DDTHH:MM(:SS)'，也容忍 '2026/10/16 08:00' 这类手输格式
  function parseInput(v){
    if(v === null || v === undefined){ return NaN; }
    var s = String(v).replace(/\\//g, '-').replace('T', ' ').replace(/\\s+$/, '').replace(/^\\s+/, '');
    var m = /^(\\d{4})-(\\d{1,2})-(\\d{1,2}) (\\d{1,2}):(\\d{1,2})(?::(\\d{1,2}))?/.exec(s);
    if(m){ var t = mk(+m[1], +m[2], +m[3], +m[4], +m[5], +(m[6] || 0), 0); return isNaN(t) ? NaN : t; }
    var d = new Date(v);
    return isNaN(d.getTime()) ? NaN : d.getTime();
  }
  function fmt(t){
    var d = new Date(t);
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' '
         + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
  }

  var MIN = parseInput(t1 ? t1.getAttribute('data-min') : '');
  var MAX = parseInput(t2 ? t2.getAttribute('data-max') : '');
  var okFrom = MIN, okTo = MAX;                 // 上一次有效的时间
  var tsCache = [];
  for(i = 0; i < blocks.length; i++){ tsCache.push(parseTs(blocks[i].getAttribute('data-ts'))); }

  function badInput(el){
    try { return !!(el && el.validity && el.validity.badInput); } catch(e){ return false; }
  }
  function readBound(el, key){
    if(!el){ return { t: NaN, state: 'none' }; }
    if(badInput(el)){                                  // 时间没填完整
      return { t: (key === 'from' ? okFrom : okTo), state: 'bad' };
    }
    var v = el.value;
    if(!v){ return { t: NaN, state: 'none' }; }        // 清空 = 该侧不限
    var t = parseInput(v);
    if(isNaN(t)){ return { t: (key === 'from' ? okFrom : okTo), state: 'bad' }; }
    if(key === 'from'){ okFrom = t; } else { okTo = t; }
    return { t: t, state: 'ok' };
  }

  var STAT = { on: '筛选已生效', idle: '整段时间（未筛选）' };
  function setTip(text, cls){
    if(!tip){ return; }
    tip.textContent = text;
    tip.className = 'state' + (cls ? ' ' + cls : '');
  }

  function run(){
    var on = {}, vis = 0, seen = {}, notes = [];
    for(i = 0; i < cks.length; i++){ if(cks[i].checked){ on[cks[i].value] = 1; } }

    // 起止仍是报文整段（默认值）时按“不限时间”处理，避免误伤无时间戳的帧
    function isFull(){
      var a = t1 ? (t1.value || '') : '', b = t2 ? (t2.value || '') : '';
      var amin = t1 ? (t1.getAttribute('data-def') || '') : '';
      var bmax = t2 ? (t2.getAttribute('data-def') || '') : '';
      return (a === '' || a === amin) && (b === '' || b === bmax);
    }
    var full = isFull();
    var a = readBound(t1, 'from'), b = readBound(t2, 'to');
    var lo = a.t, hi = b.t;
    if(full){ lo = NaN; hi = NaN; }
    if(a.state === 'bad' || b.state === 'bad'){
      notes.push('时间没填完整，暂按上一次的有效值筛选');
    }
    if(!isNaN(hi)){ hi = hi + 999; }                   // 结束时间含整秒
    if(!isNaN(lo) && !isNaN(MIN) && lo < MIN){ lo = MIN; notes.push('起始早于报文起点，按 ' + fmt(MIN) + ' 处理'); }
    if(!isNaN(hi) && !isNaN(MAX) && hi > MAX + 999){ hi = MAX + 999; notes.push('结束晚于报文终点，按 ' + fmt(MAX) + ' 处理'); }
    if(!isNaN(lo) && !isNaN(hi) && lo > hi){ notes.push('起始晚于结束，已按空结果处理'); }

    var byTime = !isNaN(lo) || !isNaN(hi);
    var hiDisp = hi;
    var nOn = 0;
    for(i = 0; i < cks.length; i++){ if(cks[i].checked){ nOn++; } }
    for(i = 0; i < blocks.length; i++){
      var block = blocks[i];
      var ok = !!on[block.getAttribute('data-cat')];
      if(ok && byTime){
        var t = tsCache[i];
        if(isNaN(t)){ ok = false; }
        else {
          if(!isNaN(lo) && t < lo){ ok = false; }
          if(!isNaN(hi) && t > hi){ ok = false; }
        }
      }
      block.style.display = ok ? '' : 'none';
      if(ok){ vis++; seen[block.getAttribute('data-file')] = 1; }
    }
    for(i = 0; i < heads.length; i++){
      heads[i].style.display = seen[heads[i].getAttribute('data-fhd')] ? '' : 'none';
    }
    if(cnt){ cnt.textContent = '显示 ' + vis + ' / 共 ' + total + ' 帧'; }
    if(empty){ empty.style.display = vis ? 'none' : 'block'; }
    var rangeTxt = (isNaN(lo) ? '不限' : fmt(lo)) + ' ~ ' + (isNaN(hiDisp) ? '不限' : fmt(hiDisp));
    if(notes.length){ setTip(notes[0], 'warn'); }
    else if(vis === 0){ setTip('该条件下没有报文', 'warn'); }
    else if(byTime){ setTip('已筛选 ' + rangeTxt, 'on'); }
    else if(nOn !== cks.length){ setTip('仅按报文类型筛选', 'on'); }
    else { setTip(STAT.idle, ''); }
  }

  // ---- 触发：改完即生效（点选/手输/微调/回车/失焦都命中）----
  if(t1){ t1.addEventListener('change', run); t1.addEventListener('input', run); t1.addEventListener('blur', run); t1.onchange = run; }
  if(t2){ t2.addEventListener('change', run); t2.addEventListener('input', run); t2.addEventListener('blur', run); t2.onchange = run; }
  for(k = 0; k < cks.length; k++){
    cks[k].addEventListener('change', run);
    cks[k].onchange = run;
  }
  if(box){
    box.addEventListener('click', function(){
      if(t1){ t1.value = t1.getAttribute('data-def') || ''; }
      if(t2){ t2.value = t2.getAttribute('data-def') || ''; }
      okFrom = MIN; okTo = MAX;
      for(var m = 0; m < cks.length; m++){ cks[m].checked = true; }
      run();
    });
  }
  var bAll = document.getElementById('tf-cat-all');
  var bInv = document.getElementById('tf-cat-inv');
  if(bAll){ bAll.addEventListener('click', function(){
    for(var m = 0; m < cks.length; m++){ cks[m].checked = true; }
    run();
  }); }
  if(bInv){ bInv.addEventListener('click', function(){
    for(var m = 0; m < cks.length; m++){ cks[m].checked = !cks[m].checked; }
    run();
  }); }
  document.addEventListener('keydown', function(e){
    if(e.keyCode === 13 || e.key === 'Enter'){ setTimeout(run, 0); }
  });
  run();
  window.__wbRun = run;
})();
"""


def _html_block(lines, cat="", ts="", ti="", extra_cls="", fkey=None, fhd=None):
    """把一组行包成一个块；带 data-cat / data-ts 供页面内筛选。

    fkey：帧所属文件序号；fhd：文件头块标记（该文件无可见帧时整块隐藏）。
    """
    cls = "blk" + ((" " + extra_cls) if extra_cls else "")
    attrs = ' class="%s"' % cls
    if cat:
        attrs += ' data-cat="%s"' % cat
    if ts:
        attrs += ' data-ts="%s"' % html.escape(ts)
    if ti != "":
        attrs += ' data-ti="%s"' % ti
    if fkey is not None:
        attrs += ' data-file="%d"' % fkey
    if fhd is not None:
        attrs += ' data-fhd="%d"' % fhd
    out = ["<div%s>" % attrs]
    for line in lines:
        tag = classify_line(line)
        c = ("ln " + tag).strip() if tag else "ln"
        text = html.escape(line) or " "
        out.append('<span class="%s">%s</span>' % (c, text))
    out.append("</div>")
    return "\n".join(out)


def render_html(results, options, max_objects=0, time_from=None, time_to=None):
    """生成可筛选（时间范围 / 报文类型）的彩色 HTML 报告，样式与界面预览一致。

    每帧包成一个 <div class="blk" data-cat data-ts>，页面内脚本按类别与时间
    切换 display，纯离线、无外部依赖；末尾统计为整份报文，不随筛选变化。
    """
    lo, hi = results_time_span(results)
    span = "%s ~ %s" % (_fmt_dt(lo), _fmt_dt(hi)) if lo else "—"
    if time_from is not None or time_to is not None:
        span += "（已筛选：%s ~ %s）" % (_fmt_dt(time_from) or "不限",
                                     _fmt_dt(time_to) or "不限")

    total_frames = sum(len(r.frames) for r in results)
    total_objs = sum(sum(r.cat_objects.values()) for r in results)
    total_err = sum(len(r.errors) for r in results)

    # 收集实际会输出的类别（决定工具栏显示哪些勾选项）与时间范围（用于输入框 min/max）
    seen = set()
    ts_list = []
    n_included = 0
    for r in results:
        for rec in r.frames:
            if not _in_time(rec, time_from, time_to):
                continue
            cat = _frame_cat(rec)
            if rec.asdu is None:
                if not options.show_link_frames:
                    continue
            elif cat not in options.categories:
                continue
            n_included += 1
            seen.add(cat)
            if rec.ts:
                ts_list.append(rec.ts)

    cats = [(k, label) for k, label in _CAT_ORDER if k in seen]
    ts_lo = min(ts_list)[:19].replace(" ", "T") if ts_list else ""
    ts_hi = max(ts_list)[:19].replace(" ", "T") if ts_list else ""

    ck_html = "".join(
        '<label class="ck"><input type="checkbox" class="cat" value="%s" checked>'
        "<span>%s</span></label>" % (k, label) for k, label in cats)

    toolbar = [
        '<div class="toolbar">',
        '  <div class="row">',
        '    <span class="t">时间范围</span>',
        '    <input type="datetime-local" id="tf-from" step="1" data-min="%s" data-max="%s"'
        ' data-def="%s" value="%s" title="可直接键盘输入，如 2026-10-17 08:00:00">'
        % (ts_lo, ts_hi, ts_lo, ts_lo),
        '    <span class="sep">~</span>',
        '    <input type="datetime-local" id="tf-to" step="1" data-min="%s" data-max="%s"'
        ' data-def="%s" value="%s" title="可直接键盘输入，如 2026-10-17 12:00:00">'
        % (ts_lo, ts_hi, ts_hi, ts_hi),
        '    <button type="button" id="tf-reset">重置</button>',
        '    <span class="cnt" id="tf-cnt">显示 %d / 共 %d 帧</span>' % (n_included, n_included),
        '    <span class="state" id="tf-state">正在初始化筛选…</span>',
        "  </div>",
        '  <div class="row">',
        '    <span class="t">报文类型</span>',
        '    <button type="button" class="mini" id="tf-cat-all" title="勾选全部报文类型">全选</button>',
        '    <button type="button" class="mini" id="tf-cat-inv" title="已勾的取消、未勾的勾上">反选</button>',
        "    " + ck_html,
        '    <span class="hint">（默认整段；改动时间或取消勾选即刻生效，'
        "筛选只影响显示，下方统计仍是整份报文）</span>",
        "  </div>",
        "</div>",
    ]

    parts = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="X-UA-Compatible" content="IE=edge">',
        "<title>IEC101/104 报文解析结果</title>",
        "<style>%s</style></head><body><div class=\"wrap\">" % _HTML_CSS,
        "<h1>配电自动化 IEC 60870-5-101/104 报文解析结果</h1>",
        '<p class="meta">生成时间：%s　|　文件 %d 个　|　帧 %d　|　信息体 %d　|　错误 %d</p>'
        % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           len(results), total_frames, total_objs, total_err),
        '<p class="meta">报文时间：%s</p>' % html.escape(span),
        "\n".join(toolbar),
        '<div class="legend">图例：'
        '<i style="color:#0b5fa5">遥测</i><i style="color:#176b37">遥信</i>'
        '<i style="color:#6b3f9d">遥控</i><i style="color:#9a6400">SOE</i>'
        '<i style="color:#b03030">故障事件</i><i style="color:#8a4b00">定值</i>'
        '<i style="color:#0f6b6b">电能量</i><i style="color:#12467e;font-weight:700">帧头</i>'
        '<i style="color:#c00000;font-weight:700">错误</i></div>',
        '<div class="body">',
        '<div class="empty" id="tf-empty">当前筛选条件下没有匹配的报文，请放宽时间范围或重新勾选报文类型。</div>',
    ]

    for i, r in enumerate(results):
        parts.append(_html_block(_file_header_lines(r, options, time_from, time_to),
                                 extra_cls="fhd", fhd=i))
        shown = 0
        for rec in r.frames:
            if not _in_time(rec, time_from, time_to):
                continue
            cat = _frame_cat(rec)
            if rec.asdu is None:
                if not options.show_link_frames:
                    continue
            elif cat not in options.categories:
                continue
            lines, n, trunc = _frame_lines(
                rec, options, cat, remaining=(max_objects - shown) if max_objects else 0)
            parts.append(_html_block(lines, cat=cat, ts=rec.ts or "",
                                     ti=(rec.asdu.ti if rec.asdu else ""), fkey=i))
            shown += n
            if trunc:
                break
        parts.append(_html_block([""], extra_cls="gap"))

    parts.append("</div>")  # .body
    parts.append('<div class="stats">')
    parts.append('<span class="ln note">（以下统计为整份报文，不随上方筛选变化）</span>')
    stats_lines = []
    for r in results:
        stats_lines.extend(_stats_text(r).splitlines())
    stats_lines.extend(render_summary(results, options).splitlines())
    for line in stats_lines:
        tag = classify_line(line)
        cls = ("ln " + tag).strip() if tag else "ln"
        parts.append('<span class="%s">%s</span>' % (cls, html.escape(line) or " "))
    parts.append("</div>")
    parts.append("<script>%s</script>" % _HTML_JS)
    parts.append("</div></body></html>")
    return "\n".join(parts)


def write_html(results, path, options=None, max_objects=0, time_from=None, time_to=None):
    text = render_html(results, options or Options(), max_objects=max_objects,
                       time_from=time_from, time_to=time_to)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path
