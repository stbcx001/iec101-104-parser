#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
配电自动化 FTU 公共点表 XML/Excel 双向转换工具 (GUI版)

功能：
    1. 导入 .devtpl (XML格式) → 导出 Excel 点表
    2. 导入 .xlsx 点表 → 导出 .devtpl (XML格式)

特点：
    - 基于 Tkinter 的图形界面，支持拖放和按钮选择
    - 自动识别文件类型并执行相应转换
    - 保留原始 XML 属性顺序，便于 diff 比对
    - 支持列名识别，Excel 列顺序可调

依赖：
    pip install openpyxl
"""

import sys
import os
import xml.etree.ElementTree as ET
import xml.sax.saxutils as saxutils
from datetime import datetime
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
from tkinterdnd2 import DND_FILES, TkinterDnD

# ==================== 核心转换逻辑 ====================

# ------ xml_to_excel 核心 ------
OBJECT_ATTRS = [
    "Desc", "Alias", "Type", "IOA", "Unit0", "Step", "Min",
    "Max", "Val", "Assoc", "Rating", "Scaling", "Ratio",
    "Invert", "Editable", "DisplayMode", "Unit1",
]

OBJECT_HEADERS = [
    "点描述", "别名", "数据类型", "IOA", "单位", "系数/步长", "最小值",
    "最大值", "当前值", "关联(Assoc)", "定值(Rating)", "缩放(Scaling)",
    "变比(Ratio)", "反转(Invert)", "可编辑(Editable)", "显示模式", "备用单位",
]

def parse_objects(group_elem):
    rows = []
    for obj in group_elem.findall("Object"):
        row = {attr: obj.get(attr, "") for attr in OBJECT_ATTRS}
        rows.append(row)
    return rows

def xml_to_excel(xml_path, xlsx_path, progress_callback=None):
    if progress_callback:
        progress_callback(0, "正在解析 XML...")
    
    tree = ET.parse(xml_path)
    root = tree.getroot()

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

    if progress_callback:
        progress_callback(20, f"找到 {len(groups)} 个分组，正在生成 Excel...")

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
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

    ws_sum.cell(row=1, column=1, value="设备信息").font = Font(bold=True, size=12)
    for i, (k, v) in enumerate(device_info.items(), start=2):
        ws_sum.cell(row=i, column=1, value=k).border = border
        ws_sum.cell(row=i, column=2, value=v).border = border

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
    ws_sum.cell(row=rr+2, column=1, value="说明：组类型（0-遥测、1-遥信、2-遥控、3-电量、4-定值）").font = Font(bold=True, size=12)
    ws_sum.cell(row=rr+2, column=1).border = border
    ws_sum.cell(row=rr+3, column=1, value="数据类型（SPI-单点、Float-浮点、Boolean-布尔、Int-整型、String-字符串）").font = Font(bold=True, size=12)
    ws_sum.cell(row=rr+3, column=1).border = border
    ws_sum.cell(row=rr+4, column=1, value="M列-S列如不清楚含义，依次填0x0000-0-0-1-false-true-0").font = Font(bold=True, size=12)    
    ws_sum.cell(row=rr+4, column=1).border = border
    ws_sum.cell(row=rr+5, column=1, value="生成excel请关闭同名excel文件，否则报错").font = Font(bold=True, size=12)    
    ws_sum.cell(row=rr+5, column=1).border = border
    ws_sum.column_dimensions["A"].width = 22
    ws_sum.column_dimensions["B"].width = 16
    ws_sum.column_dimensions["C"].width = 10

    ws = wb.create_sheet("点表明细")
    headers = ["序号", "组别", "组类型"] + OBJECT_HEADERS
    write_header(ws, headers)

    row_idx = 2
    processed = 0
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
            processed += 1
            if progress_callback and processed % 50 == 0:
                progress_callback(20 + int(60 * processed / total), f"处理中... {processed}/{total}")

    col_widths = {
        1: 6, 2: 14, 3: 10, 4: 26, 5: 14, 6: 10, 7: 12,
        8: 10, 9: 10, 10: 10, 11: 16, 12: 10, 13: 10, 14: 8,
        15: 8, 16: 10, 17: 10, 18: 10,
    }
    for c, w in col_widths.items():
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{row_idx - 1}"

    wb.save(xlsx_path)
    if progress_callback:
        progress_callback(100, f"完成！共 {len(groups)} 个分组，{total} 个信息点")
    return len(groups), total

# ------ excel_to_xml 核心 ------
HEADER_TO_ATTR = {
    "序号": None, "组别": None, "组类型": None,
    "点描述": "Desc", "别名": "Alias", "数据类型": "Type",
    "IOA": "IOA", "单位": "Unit0", "系数/步长": "Step",
    "最小值": "Min", "最大值": "Max", "当前值": "Val",
    "关联(Assoc)": "Assoc", "定值(Rating)": "Rating",
    "缩放(Scaling)": "Scaling", "变比(Ratio)": "Ratio",
    "反转(Invert)": "Invert", "可编辑(Editable)": "Editable",
    "显示模式": "DisplayMode", "备用单位": "Unit1",
}

ATTR_ORDER = [
    "Unit1", "Step", "Desc", "Type", "Min", "Unit0", "Alias", "Val",
    "Max", "Assoc", "Rating", "IOA", "Scaling", "DisplayMode",
    "Editable", "Ratio", "Invert",
]

DEVICE_HEADER_MAP = {
    "设备型号(Model)": "Model", "ASDU地址(AsduAddr)": "AsduAddr",
    "链路地址(LinkAddr)": "LinkAddr", "规约类型(Protocol)": "Protocol",
    "物理类型(PhyType)": "PhyType", "编码(Codec)": "Codec",
    "格式版本(FormatVersion)": "FormatVersion",
    "点表版本(Version)": "Version", "生成时间(Date)": "Date",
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
    info = {}
    for row in ws.iter_rows(values_only=True):
        if row and row[0]:
            key = str(row[0]).strip()
            if key in DEVICE_HEADER_MAP and row[1] is not None:
                info[DEVICE_HEADER_MAP[key]] = str(row[1]).strip()
    return info

def _attrs_to_str(attrs, order, include_empty=False):
    parts = []
    for k in order:
        if not include_empty:
            if k in attrs and attrs[k] not in (None, ""):
                parts.append(f"{k}={saxutils.quoteattr(str(attrs[k]))}")
        else:
            v = attrs.get(k)
            parts.append(f"{k}={saxutils.quoteattr('' if v is None else str(v))}")
    return " ".join(parts)

def excel_to_xml(xlsx_path, xml_path, progress_callback=None):
    from openpyxl import load_workbook
    
    if progress_callback:
        progress_callback(0, "正在加载 Excel...")
    
    wb = load_workbook(xlsx_path, data_only=True)
    device = dict(DEFAULT_DEVICE)
    if "汇总" in wb.sheetnames:
        device.update(_read_device_info(wb["汇总"]))

    sheet_name = "点表明细"
    if sheet_name not in wb.sheetnames:
        raise ValueError(f"找不到工作表 '{sheet_name}'，可用: {wb.sheetnames}")
    ws = wb[sheet_name]

    if progress_callback:
        progress_callback(10, "正在解析表头...")

    header_row = None
    header_row_no = None
    for rno, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if row and "点描述" in [str(c or "") for c in row]:
            header_row = row
            header_row_no = rno
            break
    if header_row is None:
        raise ValueError("未找到表头行（需包含 '点描述' 列）")
    
    col_map = {}
    for i, h in enumerate(header_row):
        hstr = str(h or "").strip()
        if hstr in HEADER_TO_ATTR:
            col_map[i] = HEADER_TO_ATTR[hstr]

    group_col = None
    type_col = None
    for i, h in enumerate(header_row):
        hstr = str(h or "").strip()
        if hstr == "组别":
            group_col = i
        elif hstr == "组类型":
            type_col = i

    if progress_callback:
        progress_callback(20, "正在解析数据行...")

    groups = []
    group_index = {}
    data_rows = list(ws.iter_rows(min_row=header_row_no + 1, values_only=True))
    total_rows = len(data_rows)
    
    for row_idx, row in enumerate(data_rows):
        if all(v is None or str(v).strip() == "" for v in row):
            continue
        group_desc = str(row[group_col]).strip() if group_col is not None and row[group_col] is not None else None
        group_type = str(row[type_col]).strip() if type_col is not None and row[type_col] is not None else ""
        obj_attrs = {}
        for i, v in enumerate(row):
            if i not in col_map or col_map[i] is None:
                continue
            obj_attrs[col_map[i]] = "" if v is None else str(v)
        if group_desc is None:
            continue
        key = (group_desc, group_type or "")
        if key not in group_index:
            group_index[key] = len(groups)
            groups.append({"desc": group_desc, "type": group_type or "", "objs": []})
        groups[group_index[key]]["objs"].append(obj_attrs)
        
        if progress_callback and row_idx % 50 == 0:
            progress_callback(20 + int(60 * row_idx / total_rows), f"解析中... {row_idx}/{total_rows}")

    if progress_callback:
        progress_callback(80, "正在生成 XML...")

    ind = "    "
    lines = []
    dev_attrs = _attrs_to_str(device, DEFAULT_DEVICE_ORDER)
    lines.append('<?xml version="1.0" encoding="UTF-8"?>')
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
    if progress_callback:
        progress_callback(100, f"完成！共 {len(groups)} 个分组，{n_objs} 个信息点")
    return len(groups), n_objs

# ==================== GUI 界面 ====================

class ConverterApp:
    def __init__(self, root):
        self.root = root
        root.title("配电自动化 FTU 点表转换工具")
        root.geometry("700x550")
        root.minsize(600, 400)
        
        # 样式
        style = ttk.Style()
        style.theme_use('clam')
        
        # 主框架
        main_frame = ttk.Frame(root, padding="15")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # 标题
        title = ttk.Label(main_frame, text="FTU 公共点表双向转换工具", 
                         font=("微软雅黑", 14, "bold"))
        title.pack(pady=(0, 15))
        
        # 说明
        info_frame = ttk.Frame(main_frame)
        info_frame.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(info_frame, text="📄 拖入文件 或 点击按钮选择", 
                 font=("微软雅黑", 10)).pack()
        ttk.Label(info_frame, text=".devtpl (XML) ↔ .xlsx (Excel)", 
                 font=("微软雅黑", 9), foreground="gray").pack()
        
        # 文件选择区域（拖放）
        drop_frame = ttk.LabelFrame(main_frame, text="文件拖放区域", padding="10")
        drop_frame.pack(fill=tk.X, pady=(0, 10))
        
        self.drop_label = ttk.Label(drop_frame, text="将文件拖放到此处\n\n支持 .devtpl 和 .xlsx 格式",
                                   font=("微软雅黑", 10), justify="center",
                                   background="#f0f0f0", relief="sunken", padding=20)
        self.drop_label.pack(fill=tk.X, ipady=20)
        
        # 绑定拖放事件（使用 tkinterdnd2）
        self.drop_label.drop_target_register(DND_FILES)
        self.drop_label.dnd_bind('<<Drop>>', self.on_drop)
        self.drop_label.dnd_bind('<<DragEnter>>', self.on_drag_enter)
        self.drop_label.dnd_bind('<<DragLeave>>', self.on_drag_leave)
        
        # 按钮行
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=5)
        
        ttk.Button(btn_frame, text="📂 选择文件", 
                  command=self.select_file, width=15).pack(side=tk.LEFT, padx=(0, 10))
        
        self.status_label = ttk.Label(btn_frame, text="就绪", foreground="gray")
        self.status_label.pack(side=tk.LEFT, padx=10)
        
        # 进度条
        self.progress = ttk.Progressbar(main_frame, orient=tk.HORIZONTAL, 
                                       length=100, mode='determinate')
        self.progress.pack(fill=tk.X, pady=(5, 10))
        
        # 日志输出
        log_frame = ttk.LabelFrame(main_frame, text="转换日志", padding="5")
        log_frame.pack(fill=tk.BOTH, expand=True)
        
        self.log_text = scrolledtext.ScrolledText(log_frame, height=12, 
                                                  font=("Consolas", 9),
                                                  wrap=tk.WORD)
        self.log_text.pack(fill=tk.BOTH, expand=True)
        
        # 底部按钮
        bottom_frame = ttk.Frame(main_frame)
        bottom_frame.pack(fill=tk.X, pady=(10, 0))
        
        ttk.Button(bottom_frame, text="清空日志", 
                  command=self.clear_log).pack(side=tk.RIGHT, padx=5)
        ttk.Button(bottom_frame, text="关于", 
                  command=self.show_about).pack(side=tk.RIGHT, padx=5)
        
        # 记录当前处理的文件
        self.current_file = None
        
    def on_drag_enter(self, event):
        self.drop_label.config(background="#d4edda")
        
    def on_drag_leave(self, event):
        self.drop_label.config(background="#f0f0f0")
        
    def on_drop(self, event):
        self.drop_label.config(background="#f0f0f0")
        files = self.root.tk.splitlist(event.data)
        if files:
            self.process_file(files[0])
    
    def select_file(self):
        file_path = filedialog.askopenfilename(
            title="选择点表文件",
            filetypes=[
                ("所有支持的文件", "*.devtpl *.xlsx"),
                ("南瑞点表模板", "*.devtpl"),
                ("Excel 点表", "*.xlsx"),
                ("所有文件", "*.*")
            ]
        )
        if file_path:
            self.process_file(file_path)
    
    def process_file(self, file_path):
        self.current_file = file_path
        ext = os.path.splitext(file_path)[1].lower()
        
        self.log_text.insert(tk.END, f"\n{'='*60}\n")
        self.log_text.insert(tk.END, f"📁 文件: {os.path.basename(file_path)}\n")
        self.log_text.insert(tk.END, f"📂 路径: {file_path}\n")
        self.log_text.see(tk.END)
        
        # 根据扩展名自动选择转换方向
        if ext == '.devtpl':
            self.log_text.insert(tk.END, "🔄 检测到 .devtpl，执行 XML → Excel 转换\n")
            self.status_label.config(text="正在转换...", foreground="blue")
            self.progress['value'] = 0
            self.root.update()
            
            # 生成输出文件名
            out_path = file_path.rsplit('.', 1)[0] + '.xlsx'
            
            def update_progress(value, msg):
                self.progress['value'] = value
                self.status_label.config(text=msg, foreground="blue")
                self.root.update()
            
            try:
                groups, points = xml_to_excel(file_path, out_path, update_progress)
                self.log_text.insert(tk.END, f"✅ 转换成功！\n")
                self.log_text.insert(tk.END, f"   📊 {groups} 个分组，{points} 个信息点\n")
                self.log_text.insert(tk.END, f"   💾 输出: {out_path}\n")
                self.status_label.config(text=f"完成！{groups} 组，{points} 点", foreground="green")
                messagebox.showinfo("转换完成", 
                                   f"XML → Excel 转换完成！\n\n"
                                   f"分组数: {groups}\n"
                                   f"信息点: {points}\n"
                                   f"输出文件:\n{out_path}")
            except Exception as e:
                self.log_text.insert(tk.END, f"❌ 错误: {str(e)}\n")
                self.status_label.config(text="转换失败", foreground="red")
                messagebox.showerror("转换失败", f"错误信息:\n{str(e)}")
                
        elif ext == '.xlsx':
            self.log_text.insert(tk.END, "🔄 检测到 .xlsx，执行 Excel → XML 转换\n")
            self.status_label.config(text="正在转换...", foreground="blue")
            self.progress['value'] = 0
            self.root.update()
            
            out_path = file_path.rsplit('.', 1)[0] + '.devtpl'
            
            def update_progress(value, msg):
                self.progress['value'] = value
                self.status_label.config(text=msg, foreground="blue")
                self.root.update()
            
            try:
                groups, points = excel_to_xml(file_path, out_path, update_progress)
                self.log_text.insert(tk.END, f"✅ 转换成功！\n")
                self.log_text.insert(tk.END, f"   📊 {groups} 个分组，{points} 个信息点\n")
                self.log_text.insert(tk.END, f"   💾 输出: {out_path}\n")
                self.status_label.config(text=f"完成！{groups} 组，{points} 点", foreground="green")
                messagebox.showinfo("转换完成", 
                                   f"Excel → XML 转换完成！\n\n"
                                   f"分组数: {groups}\n"
                                   f"信息点: {points}\n"
                                   f"输出文件:\n{out_path}")
            except Exception as e:
                self.log_text.insert(tk.END, f"❌ 错误: {str(e)}\n")
                self.status_label.config(text="转换失败", foreground="red")
                messagebox.showerror("转换失败", f"错误信息:\n{str(e)}")
        else:
            self.log_text.insert(tk.END, f"⚠️ 不支持的文件格式: {ext}\n")
            self.log_text.insert(tk.END, "   请使用 .devtpl 或 .xlsx 文件\n")
            self.status_label.config(text="不支持的文件格式", foreground="orange")
            messagebox.showwarning("不支持的格式", 
                                  f"文件格式 '{ext}' 不支持。\n\n请使用 .devtpl 或 .xlsx 文件。")
        
        self.log_text.see(tk.END)
        self.progress['value'] = 0
    
    def clear_log(self):
        self.log_text.delete(1.0, tk.END)
        self.status_label.config(text="就绪", foreground="gray")
    
    def show_about(self):
        messagebox.showinfo("关于", 
                           "配电自动化 FTU 公共点表转换工具\n\n"
                           "版本: 1.0.0\n"
                           "功能: .devtpl (XML) ↔ .xlsx (Excel) 双向转换\n\n"
                           "适用于南瑞配电自动化设备点表维护\n\n"
                           "© 2026")

# ==================== 主程序入口 ====================

def main():
    try:
        from tkinterdnd2 import TkinterDnD
    except ImportError:
        print("⚠️ 未安装 tkinterdnd2，拖放功能不可用")
        print("   安装方法: pip install tkinterdnd2")
        # 回退到普通 Tk
        root = tk.Tk()
    else:
        root = TkinterDnD.Tk()
    
    app = ConverterApp(root)
    root.mainloop()

if __name__ == "__main__":
    main()