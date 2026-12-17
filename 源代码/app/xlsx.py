# -*- coding: utf-8 -*-
"""极简 XLSX 读取器（仅依赖标准库）。

点表是终端厂家导出的 xlsx，只需读取单元格文本，因此不必引入 openpyxl 之类的
重依赖，这样打包体积小、也不受第三方库版本影响。
支持：共享字符串、内联字符串、数值、布尔、公式缓存值；
兼容 sheet 目标路径写成绝对路径（/xl/worksheets/sheet1.xml）的文件。
"""

from __future__ import annotations

import re
import zipfile
import xml.etree.ElementTree as ET

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _col_index(ref):
    m = re.match(r"([A-Za-z]+)", ref or "")
    if not m:
        return -1
    n = 0
    for ch in m.group(1).upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _sheet_path(target, names):
    """把 workbook.xml.rels 中的 Target 归一化为 zip 内路径。"""
    target = (target or "").replace("\\", "/").lstrip("/")
    if target in names:
        return target
    if ("xl/" + target) in names:
        return "xl/" + target
    # 绝对路径形如 xl/worksheets/sheet1.xml 已被上面的判断覆盖
    if target in ("", None):
        return None
    base = target.split("/")[-1]
    for n in names:
        if n.endswith("/" + base):
            return n
    return None


def read_sheets(path):
    """返回 [(sheet_name, rows)]，rows 为二维字符串列表（缺失单元格为空串）。"""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root:
                if _local(si.tag) != "si":
                    continue
                texts = []
                for node in si.iter():
                    if _local(node.tag) == "t" and node.text:
                        texts.append(node.text)
                shared.append("".join(texts))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rroot = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            for rel in rroot:
                rels[rel.get("Id")] = rel.get("Target")
        sheets = []
        for node in wb.iter():
            if _local(node.tag) != "sheet":
                continue
            name = node.get("name") or ""
            rid = node.get("{%s}id" % _NS_REL) or node.get("id")
            target = _sheet_path(rels.get(rid, ""), names)
            if not target:
                continue
            sheets.append((name, target))
        result = []
        for name, target in sheets:
            try:
                root = ET.fromstring(z.read(target))
            except Exception:
                continue
            rows = []
            for row in root.iter():
                if _local(row.tag) != "row":
                    continue
                cells = {}
                auto = 0
                for c in row:
                    if _local(c.tag) != "c":
                        continue
                    ref = c.get("r")
                    idx = _col_index(ref) if ref else auto
                    if idx < 0:
                        idx = auto
                    auto = idx + 1
                    ctype = c.get("t")
                    value = ""
                    for child in c:
                        lt = _local(child.tag)
                        if lt == "v":
                            value = child.text or ""
                        elif lt == "is":
                            parts = []
                            for t in child.iter():
                                if _local(t.tag) == "t" and t.text:
                                    parts.append(t.text)
                            value = "".join(parts)
                    if ctype == "s" and value != "":
                        try:
                            value = shared[int(value)]
                        except (ValueError, IndexError):
                            value = ""
                    cells[idx] = value
                if cells:
                    width = max(cells) + 1
                    rows.append([cells.get(i, "") for i in range(width)])
                else:
                    rows.append([])
            result.append((name, rows))
        return result


def find_table_rows(path, required=("IOA", "点描述")):
    """在 xlsx 中定位点表明细，返回 (sheet_name, header, rows)。"""
    best = None
    for name, rows in read_sheets(path):
        for i, row in enumerate(rows[:200]):
            flat = [str(x).strip() for x in row]
            hits = sum(1 for req in required if any(req in x for x in flat))
            if hits == len(required):
                if best is None or len(rows) > len(best[2]):
                    best = (name, i, rows, flat)
    if not best:
        return None
    name, hidx, rows, header = best
    return name, header, rows[hidx + 1:]


def parse_hex_or_int(text):
    """把 '0x4002' / '16386' / '4002 '(十进制) 统一解析成整数，失败返回 None。"""
    if text is None:
        return None
    s = str(text).strip().replace(" ", "")
    if not s:
        return None
    try:
        if s.lower().startswith("0x"):
            return int(s, 16)
        if s.endswith("H") or s.endswith("h"):
            return int(s[:-1], 16)
        # 含 A-F 的按十六进制理解，否则按十进制
        if re.fullmatch(r"[0-9]+", s):
            return int(s, 10)
        if re.fullmatch(r"[0-9A-Fa-f]+", s):
            return int(s, 16)
    except ValueError:
        return None
    return None
