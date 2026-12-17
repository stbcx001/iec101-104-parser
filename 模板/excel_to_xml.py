#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
配电自动化 FTU 公共点表 Excel → XML 反向转换工具

功能：
    读取点表 Excel（"点表明细"工作表），按"组别"重建 <Group>/<Object> 结构，
    输出与原 xml_to_excel.py 兼容的 DeviceDB 点表 XML。
    同时会读取"汇总"工作表中的设备信息（若存在），尽力还原设备级属性。

特点：
    - 按表头名识别列（非固定列位置），手工调换列顺序也能正确还原。
    - 重建的 XML 属性顺序与原文件一致，便于 diff 比对。

用法：
    python3 excel_to_xml.py <输入.xlsx> [输出.xml]

依赖：
    pip install openpyxl
"""

import sys
import xml.sax.saxutils as saxutils
from datetime import datetime

# 表头中文列名 -> XML Object 属性名（None 表示跳过该列）
HEADER_TO_ATTR = {
    "序号": None,
    "组别": None,      # 用于分组，不写入 Object
    "组类型": None,    # 用于分组 Type，不写入 Object
    "点描述": "Desc",
    "别名": "Alias",
    "数据类型": "Type",
    "IOA": "IOA",
    "单位": "Unit0",
    "系数/步长": "Step",
    "最小值": "Min",
    "最大值": "Max",
    "当前值": "Val",
    "关联(Assoc)": "Assoc",
    "定值(Rating)": "Rating",
    "缩放(Scaling)": "Scaling",
    "变比(Ratio)": "Ratio",
    "反转(Invert)": "Invert",
    "可编辑(Editable)": "Editable",
    "显示模式": "DisplayMode",
    "备用单位": "Unit1",
}

# 输出 Object 时属性书写的顺序（尽量贴近原始 XML）
ATTR_ORDER = [
    "Unit1", "Step", "Desc", "Type", "Min", "Unit0", "Alias", "Val",
    "Max", "Assoc", "Rating", "IOA", "Scaling", "DisplayMode",
    "Editable", "Ratio", "Invert",
]

# 设备信息表头中文名 -> XML DeviceDB 属性名
DEVICE_HEADER_MAP = {
    "设备型号(Model)": "Model",
    "ASDU地址(AsduAddr)": "AsduAddr",
    "链路地址(LinkAddr)": "LinkAddr",
    "规约类型(Protocol)": "Protocol",
    "物理类型(PhyType)": "PhyType",
    "编码(Codec)": "Codec",
    "格式版本(FormatVersion)": "FormatVersion",
    "点表版本(Version)": "Version",
    "生成时间(Date)": "Date",
}

DEFAULT_DEVICE = {
    "Codec": "2", "Version": "1.0.0", "AsduAddr": "1", "Model": "PDZ920",
    "FormatVersion": "0.90", "LinkAddr": "1", "PhyType": "2", "Protocol": "3",
    "Date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
}

DEFAULT_DEVICE_ORDER = [
    "Codec", "Version", "AsduAddr", "Model", "Date", "FormatVersion",
    "LinkAddr", "PhyType", "Protocol",
]


def _read_device_info(ws):
    """从汇总工作表读取设备信息 key(中文) -> value，返回 {xml属性名: 值}。"""
    info = {}
    for row in ws.iter_rows(values_only=True):
        if row and row[0]:
            key = str(row[0]).strip()
            if key in DEVICE_HEADER_MAP and row[1] is not None:
                info[DEVICE_HEADER_MAP[key]] = str(row[1]).strip()
    return info


def _attrs_to_str(attrs, order, include_empty=False):
    """把属性字典拼成 XML 属性字符串。include_empty=True 时空属性也输出为 =""。"""
    parts = []
    for k in order:
        if not include_empty:
            if k in attrs and attrs[k] not in (None, ""):
                parts.append(f"{k}={saxutils.quoteattr(str(attrs[k]))}")
        else:
            # 始终输出全部属性（空值写 =""），保证与源点表格式一致
            v = attrs.get(k)
            parts.append(f"{k}={saxutils.quoteattr('' if v is None else str(v))}")
    return " ".join(parts)


def convert(xlsx_path, xml_path, sheet_name="点表明细"):
    from openpyxl import load_workbook
    wb = load_workbook(xlsx_path, data_only=True)

    # 设备信息（尽量从汇总sheet还原）
    device = dict(DEFAULT_DEVICE)
    if "汇总" in wb.sheetnames:
        device.update(_read_device_info(wb["汇总"]))

    if sheet_name not in wb.sheetnames:
        raise ValueError(f"找不到工作表 '{sheet_name}'，可用: {wb.sheetnames}")
    ws = wb[sheet_name]

    # 读取表头 -> 列索引
    header_row = None
    header_row_no = None
    for rno, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if row and "点描述" in [str(c or "") for c in row]:
            header_row = row
            header_row_no = rno
            break
    if header_row is None:
        raise ValueError("未找到表头行（需包含 '点描述' 列）")
    col_map = {}  # col index(0-based) -> xml attr or None
    for i, h in enumerate(header_row):
        hstr = str(h or "").strip()
        if hstr in HEADER_TO_ATTR:
            col_map[i] = HEADER_TO_ATTR[hstr]

    # 组别 / 组类型 所在列索引
    group_col = None
    type_col = None
    for i, h in enumerate(header_row):
        hstr = str(h or "").strip()
        if hstr == "组别":
            group_col = i
        elif hstr == "组类型":
            type_col = i

    # 解析数据行，按组别分组（保留行顺序）
    groups = []  # [{"desc", "type", "objs": [attrs_dict]}]
    group_index = {}
    for row in ws.iter_rows(min_row=header_row_no + 1, values_only=True):
        if all(v is None or str(v).strip() == "" for v in row):
            continue
        group_desc = str(row[group_col]).strip() if group_col is not None and row[group_col] is not None else None
        group_type = str(row[type_col]).strip() if type_col is not None and row[type_col] is not None else ""
        obj_attrs = {}
        for i, v in enumerate(row):
            if i not in col_map or col_map[i] is None:
                continue
            # 保留单元格原始内容（不 strip，避免丢失值内空白）
            obj_attrs[col_map[i]] = "" if v is None else str(v)
        if group_desc is None:
            continue
        key = (group_desc, group_type or "")
        if key not in group_index:
            group_index[key] = len(groups)
            groups.append({"desc": group_desc, "type": group_type or "", "objs": []})
        groups[group_index[key]]["objs"].append(obj_attrs)

    # ---- 生成 XML 字符串 ----
    ind = "    "
    lines = []
    dev_attrs = _attrs_to_str(device, DEFAULT_DEVICE_ORDER)
    lines.append(f'<?xml version="1.0" encoding="UTF-8"?>')
    lines.append(f"<DeviceDB {dev_attrs}>")
    lines.append(f"{ind}<Data>")
    for g in groups:
        gattrs = f'FixedZoneNum="0" Desc="{saxutils.escape(g["desc"])}" Type="{g["type"]}" Factory="false" FixedZone="false" Independent="false"'
        lines.append(f"{ind}{ind}<Group {gattrs}>")
        for o in g["objs"]:
            oattrs = _attrs_to_str(o, ATTR_ORDER, include_empty=True)
            lines.append(f"{ind}{ind}{ind}<Object {oattrs}/>")
        lines.append(f"{ind}{ind}</Group>")
    lines.append(f"{ind}</Data>")
    lines.append(f"{ind}<Virtual/>")
    lines.append(f"{ind}<Functions>")
    lines.append(f"{ind}{ind}<Fun Desc=\"文件读写\" Type=\"103\"/>")
    lines.append(f"{ind}</Functions>")
    lines.append("</DeviceDB>")

    with open(xml_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    n_objs = sum(len(g["objs"]) for g in groups)
    print(f"转换完成：{xml_path}")
    print(f"共 {len(groups)} 个分组，{n_objs} 个信息点。")
    return xml_path


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    xlsx_path = sys.argv[1]
    xml_path = sys.argv[2] if len(sys.argv) > 2 else xlsx_path.rsplit(".", 1)[0] + "_restored.xml"
    convert(xlsx_path, xml_path)


if __name__ == "__main__":
    main()
