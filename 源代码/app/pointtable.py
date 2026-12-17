# -*- coding: utf-8 -*-
"""点表加载与信息体地址 -> 点号/点号名称 映射。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from . import xlsx

# 点表组别 -> 信息体地址基址（IOA 高字节）
GROUP_BASE = {
    "遥信": 0x0000,
    "遥测": 0x4000,
    "遥控": 0x6000,
    "电能量": 0x6400,
    "电度": 0x6400,
    "参数": 0x8000,
    "定值": 0x8800,
}

CATEGORY_BASE = {
    "yx": 0x0000,
    "yc": 0x4000,
    "yk": 0x6000,
    "dz": 0x6400,
    "dze": 0x8800,
}


@dataclass
class Point:
    ioa: int
    index: str          # 序号（点表中的序号列）
    group: str          # 组别，如 遥信/遥测/遥控/运行参数
    gtype: str          # 组类型
    desc: str           # 点描述
    alias: str          # 别名
    dtype: str          # 数据类型
    unit: str           # 单位
    coef: str           # 系数/步长

    @property
    def display(self):
        return self.desc or self.alias or "未命名"


class PointTable:
    """一份点表。key 为 (组类别, IOA)，另保留纯 IOA 索引。"""

    def __init__(self, path):
        self.path = path
        self.name = os.path.splitext(os.path.basename(path))[0]
        self.points = {}          # (cat, ioa) -> Point
        self.by_ioa = {}          # ioa -> [Point, ...]
        self.device = {}
        self.loaded = False
        self.error = ""
        self.count = 0
        self._load()

    # -- 加载 -------------------------------------------------------------
    def _load(self):
        try:
            found = xlsx.find_table_rows(self.path, required=("IOA", "点描述"))
        except Exception as exc:
            self.error = "读取点表失败: %s" % exc
            return
        if not found:
            self.error = "未找到点表明细（需要包含 IOA 和 点描述 列）"
            return
        sheet, header, rows = found
        col = {}
        for i, h in enumerate(header):
            h = str(h).strip()
            if not h:
                continue
            if "序号" in h and "序号" not in col:
                col["index"] = i
            elif h.startswith("组别"):
                col["group"] = i
            elif h.startswith("组类型"):
                col["gtype"] = i
            elif h.startswith("点描述"):
                col["desc"] = i
            elif h.startswith("别名"):
                col["alias"] = i
            elif h.startswith("数据类型"):
                col["dtype"] = i
            elif h.upper().startswith("IOA"):
                col["ioa"] = i
            elif h.startswith("单位"):
                col["unit"] = i
            elif h.startswith("系数"):
                col["coef"] = i
        if "ioa" not in col:
            self.error = "点表缺少 IOA 列"
            return

        def get(row, key):
            i = col.get(key)
            if i is None or i >= len(row):
                return ""
            return str(row[i]).strip()

        for row in rows:
            if not row:
                continue
            ioa = xlsx.parse_hex_or_int(get(row, "ioa"))
            if ioa is None:
                continue
            pt = Point(ioa=ioa, index=get(row, "index"), group=get(row, "group"),
                       gtype=get(row, "gtype"), desc=get(row, "desc"),
                       alias=get(row, "alias"), dtype=get(row, "dtype"),
                       unit=get(row, "unit"), coef=get(row, "coef"))
            cat = self._cat_of(pt.group)
            self.points[(cat, ioa)] = pt
            self.by_ioa.setdefault(ioa, []).append(pt)
            self.count += 1
        self.device = self._read_device_sheet()
        self.loaded = self.count > 0
        if not self.loaded:
            self.error = "点表为空"

    @staticmethod
    def _cat_of(group):
        g = group or ""
        if "遥信" in g:
            return "yx"
        if "遥测" in g:
            return "yc"
        if "遥控" in g:
            return "yk"
        if "电" in g and ("能" in g or "度" in g):
            return "dz"
        return "dze"

    def _read_device_sheet(self):
        info = {}
        try:
            for name, rows in xlsx.read_sheets(self.path):
                for row in rows:
                    if len(row) >= 2 and row[0]:
                        key = str(row[0])
                        if "(" in key and ")" in key:
                            info[key[key.index("(") + 1:key.rindex(")")]] = str(row[1]).strip()
        except Exception:
            pass
        return info

    # -- 查询 -------------------------------------------------------------
    def lookup(self, ioa, category=None):
        """按信息体地址查点；category 用于区分同地址不同组。"""
        cands = []
        if category:
            pt = self.points.get((category, ioa))
            if pt:
                cands.append(pt)
            # 定值/参数共用 0x88xx / 0x80xx 段，互相兜底
            if category == "dze":
                for alt in ("dze", "yc", "yx"):
                    pt = self.points.get((alt, ioa))
                    if pt and pt not in cands:
                        cands.append(pt)
            if category == "dz":
                pt = self.points.get(("dz", ioa))
                if pt and pt not in cands:
                    cands.append(pt)
        if not cands:
            cands = list(self.by_ioa.get(ioa, []))
        return cands[0] if cands else None

    def lookup_setting(self, seq, base=None):
        """定值记录的序号 -> 0x8800/0x8000 段点。

        base 为信息体地址段基址（0x8800 定值段 / 0x8000 参数段）；
        传 None 时按 0x8800 优先、再 0x8000 的顺序找。
        """
        bases = (base,) if base in (0x8800, 0x8000) else (0x8800, 0x8000)
        for b in bases:
            pt = self.points.get(("dze", b + seq))
            if pt:
                return pt
        return None

    def point_no(self, ioa, category=None):
        """推算点号：优先生成组内基址偏移，保证与主站点号一致。"""
        if category == "dze":
            base = 0x8800 if ioa >= 0x8800 else 0x8000
            return ioa - base
        base = CATEGORY_BASE.get(category)
        if base is None:
            base = self.base_of(ioa)
        return ioa - base

    @staticmethod
    def base_of(ioa):
        """按信息体地址段推断所属组的基址。"""
        if ioa >= 0x8800:
            return 0x8800
        if ioa >= 0x8000:
            return 0x8000
        if ioa >= 0x6400:
            return 0x6400
        if ioa >= 0x6000:
            return 0x6000
        if ioa >= 0x4000:
            return 0x4000
        return 0

    def describe(self):
        dev = ""
        if self.device.get("Model"):
            dev = " 型号=%s" % self.device["Model"]
        return "%s（%d 点%s）" % (self.name, self.count, dev)


# ---------------------------------------------------------------------------
# 点表发现
# ---------------------------------------------------------------------------
def discover_tables(dirs):
    """在若干目录中查找候选点表文件。"""
    found = []
    seen = set()
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        for root, subdirs, files in os.walk(d):
            depth = root[len(d):].count(os.sep)
            if depth > 2:
                subdirs[:] = []
                continue
            for fn in files:
                if not fn.lower().endswith((".xlsx", ".xlsm")):
                    continue
                if fn.startswith("~$"):
                    continue
                low = fn.lower()
                if "点表" not in fn and "point" not in low:
                    continue
                p = os.path.join(root, fn)
                key = os.path.normcase(os.path.abspath(p))
                if key in seen:
                    continue
                seen.add(key)
                found.append(p)
    found.sort(key=lambda p: (("点表" not in os.path.basename(p)), os.path.basename(p)))
    return found
