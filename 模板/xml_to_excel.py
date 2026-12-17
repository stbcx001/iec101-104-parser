#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
配电自动化 FTU 公共点表 XML → Excel 转换工具

功能：
    解析 DeviceDB 点表 XML（<Group>/<Object> 结构），将每个信息点展开为 Excel 的一行，
    按 Group（遥信/遥测/遥控/固有参数/动作定值/状态监测/电量/运行参数）分组整理，
    并输出一个"汇总"工作表（各组点数统计）与一个"点表明细"工作表（全量点）。

用法：
    python3 xml_to_excel.py <输入.xml> [输出.xlsx]

依赖：
    pip install openpyxl
"""

import sys
import xml.etree.ElementTree as ET

# Object 节点上我们希望导出的属性（列名 = 属性名）
OBJECT_ATTRS = [
    "Desc",     # 点描述（中文名称）
    "Alias",    # 别名 / 短名称
    "Type",     # 数据类型：SPI / Float / Boolean / String / Adaptive ...
    "IOA",      # 信息体地址（十六进制）
    "Unit0",    # 单位
    "Step",     # 系数 / 步长
    "Min",      # 最小值
    "Max",      # 最大值
    "Val",      # 当前值
    "Assoc",    # 关联信息体
    "Rating",   # 定值标记
    "Scaling",  # 缩放
    "Ratio",    # 变比
    "Invert",   # 是否反转
    "Editable", # 是否可编辑
    "DisplayMode",  # 显示模式
    "Unit1",    # 备用单位
]

# 列头中文名（与 OBJECT_ATTRS 一一对应）
OBJECT_HEADERS = [
    "点描述", "别名", "数据类型", "IOA", "单位", "系数/步长", "最小值",
    "最大值", "当前值", "关联(Assoc)", "定值(Rating)", "缩放(Scaling)",
    "变比(Ratio)", "反转(Invert)", "可编辑(Editable)", "显示模式", "备用单位",
]


def parse_objects(group_elem):
    """返回 group 下所有 Object 的属性字典列表。"""
    rows = []
    for obj in group_elem.findall("Object"):
        row = {}
        for attr in OBJECT_ATTRS:
            row[attr] = obj.get(attr, "")
        rows.append(row)
    return rows


def convert(xml_path, xlsx_path):
    tree = ET.parse(xml_path)
    root = tree.getroot()

    # 设备级信息
    device_info = {
        "设备型号(Model)": root.get("Model", ""),
        "ASDU地址(AsduAddr)": root.get("AsduAddr", ""),
        "链路地址(LinkAddr)": root.get("LinkAddr", ""),
        "规约类型(Protocol)": root.get("Protocol", ""),
        "物理类型(PhyType)": root.get("PhyType", ""),
        "编码(Codec)": root.get("Codec", ""),
        "格式版本(FormatVersion)": root.get("FormatVersion", ""),
        "点表版本(Version)": root.get("Version", ""),
        "生成时间(Date)": root.get("Date", ""),
    }

    data_elem = root.find("Data")
    groups = data_elem.findall("Group") if data_elem is not None else []

    # ---- 生成 Excel ----
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()

    # ---------- Sheet1: 汇总 ----------
    ws_sum = wb.active
    ws_sum.title = "汇总"
    header_fill = PatternFill("solid", fgColor="4472C4")
    header_font = Font(color="FFFFFF", bold=True)
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def write_header(ws, headers, start_row=1):
        for c, h in enumerate(headers, start=1):
            cell = ws.cell(row=start_row, column=c, value=h)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = border

    # 设备信息
    ws_sum.cell(row=1, column=1, value="设备信息").font = Font(bold=True, size=12)
    for i, (k, v) in enumerate(device_info.items(), start=2):
        ws_sum.cell(row=i, column=1, value=k).border = border
        ws_sum.cell(row=i, column=2, value=v).border = border

    # 各组统计表
    r0 = len(device_info) + 3
    ws_sum.cell(row=r0, column=1, value="各组点数统计").font = Font(bold=True, size=12)
    write_header(ws_sum, ["组别", "组类型(Type)", "点数"], start_row=r0 + 1)
    total = 0
    rr = r0 + 2
    for g in groups:
        cnt = len(g.findall("Object"))
        total += cnt
        ws_sum.cell(row=rr, column=1, value=g.get("Desc", "")).border = border
        ws_sum.cell(row=rr, column=2, value=g.get("Type", "")).border = border
        ws_sum.cell(row=rr, column=3, value=cnt).border = border
        rr += 1
    ws_sum.cell(row=rr, column=1, value="合计").font = Font(bold=True)
    ws_sum.cell(row=rr, column=2, value="").border = border
    ws_sum.cell(row=rr, column=3, value=total).font = Font(bold=True)
    ws_sum.cell(row=rr, column=3).border = border
    ws_sum.column_dimensions["A"].width = 22
    ws_sum.column_dimensions["B"].width = 16
    ws_sum.column_dimensions["C"].width = 10

    # ---------- Sheet2: 点表明细 ----------
    ws = wb.create_sheet("点表明细")
    headers = ["序号", "组别", "组类型"] + OBJECT_HEADERS
    write_header(ws, headers)

    row_idx = 2
    for g in groups:
        group_desc = g.get("Desc", "")
        group_type = g.get("Type", "")
        for obj_row in parse_objects(g):
            vals = [row_idx - 1, group_desc, group_type]
            for attr in OBJECT_ATTRS:
                vals.append(obj_row[attr])
            for c, v in enumerate(vals, start=1):
                ws.cell(row=row_idx, column=c, value=v).border = border
            row_idx += 1

    # 列宽
    col_widths = {
        1: 6, 2: 14, 3: 10, 4: 26, 5: 14, 6: 10, 7: 12,
        8: 10, 9: 10, 10: 10, 11: 16, 12: 10, 13: 10, 14: 8,
        15: 8, 16: 10, 17: 10, 18: 10,
    }
    for c, w in col_widths.items():
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.freeze_panes = "A2"

    # 自动筛选
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{row_idx - 1}"

    wb.save(xlsx_path)
    print(f"转换完成：{xlsx_path}")
    print(f"共 {len(groups)} 个分组，{total} 个信息点。")
    return xlsx_path


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    xml_path = sys.argv[1]
    xlsx_path = sys.argv[2] if len(sys.argv) > 2 else xml_path.rsplit(".", 1)[0] + ".xlsx"
    convert(xml_path, xlsx_path)


if __name__ == "__main__":
    main()
