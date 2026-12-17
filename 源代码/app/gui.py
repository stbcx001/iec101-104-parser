# -*- coding: utf-8 -*-
"""图形界面（tkinter）：文件多选、101/104 单选、点表下拉、类型过滤、结果预览、日志与导出。

界面分三页：
    解析结果 —— 逐帧逐信息体的解析文本，颜色区分遥测/遥信/遥控/故障等
    运行日志 —— 告警/错误按"行号 + 时间 + 报文"定位，末尾给结论
    统计分析 —— 每个文件的分类矩阵与类型标识统计
"""

from __future__ import annotations

import io
import os
import queue
import threading
import time
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, ttk

from . import engine, paths
from .pointtable import PointTable, discover_tables

APP_TITLE = "配电自动化 IEC 60870-5-101/104 报文解析工具"
NO_TABLE = "（不使用点表，仅按地址推算点号）"
DEFAULT_MAX_OBJECTS = 300000      # 预览默认显示上限（每个文件的信息体数）

# 过滤项：key 与 engine.FILTER_KEYS 对应
CATEGORIES = (
    ("yx", "遥信"), ("yc", "遥测"), ("yk", "遥控"), ("soe", "SOE 变位"),
    ("gz", "故障事件"), ("zz", "总召唤"), ("dz", "电能量"), ("dze", "定值/参数"),
    ("clock", "时钟同步"), ("init", "初始化"), ("file", "文件传输"), ("other", "其他"),
)

# 结果预览着色由 engine.classify_line() 统一提供，界面与 HTML 导出保持一致。


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1280x820")
        self.minsize(1060, 660)

        self.files = []                 # 待解析文件路径
        self.results = []               # engine.FileResult
        self._tables = {}               # path -> PointTable
        self._table_paths = []          # 下拉框对应的路径（与 NO_TABLE 对齐）
        self._q = queue.Queue()
        self._busy = False
        self._cancel = False
        self._auto_selected = False
        self._max_obj = DEFAULT_MAX_OBJECTS
        self._time_from = None          # 时间筛选（datetime 或 None）
        self._time_to = None
        self._time_span = (None, None)  # 报文起止时间
        self._pv_gen = 0                # 预览载入代数，防止旧任务续跑

        self._init_fonts()
        self._build()
        self._refresh_tables()
        self.after(120, self._drain)

    # ------------------------------------------------------------------
    # 样式
    # ------------------------------------------------------------------
    def _init_fonts(self):
        try:
            from tkinter import font as tkfont
            fams = set(tkfont.families())
        except Exception:
            fams = set()
        ui = "Microsoft YaHei UI" if "Microsoft YaHei UI" in fams else (
            "微软雅黑" if "微软雅黑" in fams else "SimHei")
        mono = "Consolas" if "Consolas" in fams else "Courier New"
        self.f_ui = (ui, 9)
        self.f_ui_b = (ui, 9, "bold")
        self.f_mono = (mono, 9)
        self.f_title = (ui, 11, "bold")

        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure(".", font=self.f_ui)
        st.configure("TButton", padding=(10, 4))
        st.configure("Accent.TButton", padding=(16, 6))
        st.configure("Treeview", rowheight=22, font=self.f_ui)
        st.configure("Treeview.Heading", font=self.f_ui_b)
        st.configure("TLabelframe.Label", font=self.f_ui_b, foreground="#1a4f8a")
        st.configure("TNotebook.Tab", padding=(16, 6))
        self._init_check_style()

    # --- 勾选框：clam 主题默认画成"X"，这里改画"√" -------------------
    _CHECK_MASK = (
        "...........",
        ".........#.",
        "........##.",
        ".......##..",
        "..##..##...",
        "..######...",
        "...####....",
        "....##.....",
        "...........",
        "...........",
        "...........",
    )

    def _init_check_style(self):
        st = ttk.Style(self)
        try:
            bg = st.lookup("TLabelframe", "background") or "#dcdad5"
        except Exception:
            bg = "#dcdad5"
        self._chk_bg = bg
        self._img_chk_off = self._draw_check(bg, False)
        self._img_chk_on = self._draw_check(bg, True)
        try:
            st.element_create("WB.Checkbutton.indicator", "image", self._img_chk_off,
                              ("selected", self._img_chk_on), sticky="")
            st.layout("WB.TCheckbutton", [
                ("Checkbutton.padding", {"sticky": "nswe", "children": [
                    ("WB.Checkbutton.indicator", {"side": "left", "sticky": ""}),
                    ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                        ("Checkbutton.label", {"sticky": "nswe"})]}),
                ]}),
            ])
            st.configure("WB.TCheckbutton", background=bg)
            st.map("WB.TCheckbutton", background=[("active", bg)])
        except Exception:
            pass

    def _draw_check(self, bg, checked):
        """画 15x15 的复选框图标：未选中为空框，选中为蓝框 + √。"""
        size = 15
        img = tk.PhotoImage(width=size, height=size)
        img.put(bg, to=(0, 0, size, size))
        border = "#2f6fb5" if checked else "#8f9aa5"
        img.put("#ffffff", to=(1, 1, size - 1, size - 1))
        img.put(border, to=(0, 0, size, 1))
        img.put(border, to=(0, size - 1, size, size))
        img.put(border, to=(0, 0, 1, size))
        img.put(border, to=(size - 1, 0, size, size))
        if checked:
            color = "#1a6fd4"
            for row, mask in enumerate(self._CHECK_MASK):
                for col, ch in enumerate(mask):
                    if ch == "#":
                        x, y = 2 + col, 2 + row
                        img.put(color, to=(x, y, x + 1, y + 1))
        return img

    # ------------------------------------------------------------------
    # 界面搭建
    # ------------------------------------------------------------------
    def _build(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        top = ttk.Frame(self, padding=(10, 8, 10, 4))
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=3)
        top.columnconfigure(1, weight=2)
        self._build_files(top)
        self._build_settings(top)

        self._build_toolbar()

        self.nb = ttk.Notebook(self)
        self.nb.grid(row=2, column=0, sticky="nsew", padx=10, pady=(4, 6))
        self._build_result_tab()
        self._build_log_tab()
        self._build_stats_tab()

        bar = ttk.Frame(self, padding=(10, 0, 10, 8))
        bar.grid(row=3, column=0, sticky="ew")
        bar.columnconfigure(0, weight=1)
        self.status = ttk.Label(bar, text="就绪：请添加报文文件后点击【开始解析】", font=self.f_ui)
        self.status.grid(row=0, column=0, sticky="w")
        self.pbar = ttk.Progressbar(bar, length=240, mode="determinate", maximum=100)
        self.pbar.grid(row=0, column=1, sticky="e")

    def _build_files(self, parent):
        box = ttk.LabelFrame(parent, text=" 报文文件（可多选，支持 .fes / .log / .txt） ", padding=8)
        box.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)

        self.tv_files = ttk.Treeview(box, columns=("name", "size", "status"),
                                     show="headings", height=7, selectmode="extended")
        for col, text, width, anchor in (
                ("name", "文件名", 380, "w"), ("size", "大小", 90, "e"),
                ("status", "状态", 210, "w")):
            self.tv_files.heading(col, text=text)
            self.tv_files.column(col, width=width, anchor=anchor,
                                 stretch=(col == "name"))
        self.tv_files.grid(row=0, column=0, columnspan=4, sticky="nsew")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tv_files.yview)
        sb.grid(row=0, column=4, sticky="ns")
        self.tv_files.configure(yscrollcommand=sb.set)

        btns = ttk.Frame(box)
        btns.grid(row=1, column=0, columnspan=5, sticky="w", pady=(8, 0))
        ttk.Button(btns, text="添加文件", command=self.add_files).pack(side="left")
        ttk.Button(btns, text="添加目录", command=self.add_dir).pack(side="left", padx=6)
        ttk.Button(btns, text="移除所选", command=self.remove_selected).pack(side="left")
        ttk.Button(btns, text="清空", command=self.clear_files).pack(side="left", padx=6)
        self.lbl_count = ttk.Label(btns, text="共 0 个文件", foreground="#666")
        self.lbl_count.pack(side="left", padx=10)

    def _build_settings(self, parent):
        box = ttk.LabelFrame(parent, text=" 解析设置 ", padding=8)
        box.grid(row=0, column=1, sticky="nsew")
        box.columnconfigure(1, weight=1)

        # 协议单选
        ttk.Label(box, text="协议类型：").grid(row=0, column=0, sticky="w")
        pf = ttk.Frame(box)
        pf.grid(row=0, column=1, columnspan=2, sticky="w")
        self.proto_var = tk.StringVar(value="auto")
        for val, text in (("auto", "自动识别"), ("101", "IEC 101"), ("104", "IEC 104")):
            ttk.Radiobutton(pf, text=text, value=val, variable=self.proto_var,
                            command=self._on_proto).pack(side="left", padx=(0, 14))

        # 点表下拉
        ttk.Label(box, text="点表：").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.table_var = tk.StringVar(value=NO_TABLE)
        self.cb_table = ttk.Combobox(box, textvariable=self.table_var, state="readonly",
                                     values=[NO_TABLE], font=self.f_ui)
        self.cb_table.grid(row=1, column=1, sticky="ew", pady=(6, 0))
        self.cb_table.bind("<<ComboboxSelected>>", lambda e: self._on_table())
        tb = ttk.Frame(box)
        tb.grid(row=1, column=2, sticky="e", pady=(6, 0), padx=(6, 0))
        ttk.Button(tb, text="浏览", width=6, command=self.browse_table).pack(side="left")
        ttk.Button(tb, text="刷新", width=6, command=self._refresh_tables).pack(side="left", padx=4)
        self.lbl_table = ttk.Label(box, text="", foreground="#666", wraplength=520,
                                   justify="left")
        self.lbl_table.grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 0))

        # 显示选项
        of = ttk.Frame(box)
        of.grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Label(of, text="显示：").pack(side="left")
        self.opt_raw = tk.BooleanVar(value=True)
        self.opt_link = tk.BooleanVar(value=True)
        self.opt_quality = tk.BooleanVar(value=True)
        self.opt_link_frame = tk.BooleanVar(value=False)
        for var, text in ((self.opt_raw, "原始报文"), (self.opt_link, "链路信息"),
                          (self.opt_quality, "品质位"), (self.opt_link_frame, "仅链路帧")):
            ttk.Checkbutton(of, text=text, variable=var,
                            style="WB.TCheckbutton").pack(side="left", padx=(0, 12))

        # 预览上限
        lf = ttk.Frame(box)
        lf.grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(lf, text="预览：").pack(side="left")
        ttk.Label(lf, text="每个文件最多显示").pack(side="left")
        self.max_obj = tk.StringVar(value=str(DEFAULT_MAX_OBJECTS))
        ttk.Spinbox(lf, from_=1000, to=2000000, increment=10000, width=9,
                    textvariable=self.max_obj).pack(side="left", padx=4)
        ttk.Label(lf, text="个信息体（导出文件始终为完整内容）").pack(side="left")

        # 解析内容
        cf = ttk.LabelFrame(box, text=" 解析内容 ", padding=(6, 4))
        cf.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        self.cat_vars = {}
        for i, (key, text) in enumerate(CATEGORIES):
            var = tk.BooleanVar(value=True)
            self.cat_vars[key] = var
            ttk.Checkbutton(cf, text=text, variable=var,
                            style="WB.TCheckbutton").grid(
                row=i // 6, column=i % 6, sticky="w", padx=(0, 12), pady=1)
        qf = ttk.Frame(cf)
        qf.grid(row=(len(CATEGORIES) + 5) // 6, column=0, columnspan=6, sticky="e")
        ttk.Button(qf, text="全选", width=6,
                   command=lambda: self._set_all_cats(True)).pack(side="left")
        ttk.Button(qf, text="全不选", width=6,
                   command=lambda: self._set_all_cats(False)).pack(side="left", padx=4)

    def _build_toolbar(self):
        bar = ttk.Frame(self, padding=(10, 4))
        bar.grid(row=1, column=0, sticky="ew")
        self.btn_run = ttk.Button(bar, text="▶  开始解析", style="Accent.TButton",
                                  command=self.start)
        self.btn_run.pack(side="left")
        self.btn_stop = ttk.Button(bar, text="■  停止", command=self.stop, state="disabled")
        self.btn_stop.pack(side="left", padx=6)
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=10)
        self.btn_txt = ttk.Button(bar, text="导出 TXT", command=self.export_txt, state="disabled")
        self.btn_txt.pack(side="left")
        self.btn_html = ttk.Button(bar, text="导出 HTML", command=self.export_html,
                                   state="disabled")
        self.btn_html.pack(side="left", padx=6)
        self.btn_csv = ttk.Button(bar, text="导出 CSV", command=self.export_csv, state="disabled")
        self.btn_csv.pack(side="left", padx=6)
        self.btn_log = ttk.Button(bar, text="导出日志", command=self.export_log, state="disabled")
        self.btn_log.pack(side="left")
        ttk.Label(bar, text="（HTML 保留遥测/遥信/遥控等配色与帧头加粗；日志按行号+时间定位告警/错误）",
                  foreground="#888").pack(side="left", padx=12)

    def _build_result_tab(self):
        page = ttk.Frame(self.nb)
        self.nb.add(page, text=" 解析结果 ")
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)

        # 时间筛选条（解析完成后启用，范围锁死在报文起止时间之间）
        bar = ttk.Frame(page, padding=(0, 4))
        bar.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(bar, text="时间筛选：", font=self.f_ui_b).pack(side="left")
        self.time_from = tk.StringVar()
        self.time_to = tk.StringVar()
        self.e_from = ttk.Entry(bar, textvariable=self.time_from, width=23,
                                state="disabled", font=self.f_mono)
        self.e_from.pack(side="left")
        ttk.Label(bar, text=" 至 ").pack(side="left")
        self.e_to = ttk.Entry(bar, textvariable=self.time_to, width=23,
                              state="disabled", font=self.f_mono)
        self.e_to.pack(side="left")
        self.btn_time_apply = ttk.Button(bar, text="应用", width=6, state="disabled",
                                         command=self.apply_time_filter)
        self.btn_time_apply.pack(side="left", padx=(8, 4))
        self.btn_time_reset = ttk.Button(bar, text="重置", width=6, state="disabled",
                                         command=self.reset_time_filter)
        self.btn_time_reset.pack(side="left")
        self.lbl_time = ttk.Label(
            bar, text="（解析完成后可用，范围限定在报文起止时间内）", foreground="#888")
        self.lbl_time.pack(side="left", padx=10)
        for e in (self.e_from, self.e_to):
            e.bind("<Return>", lambda _e: self.apply_time_filter())

        self.txt = tk.Text(page, wrap="none", font=self.f_mono, undo=False,
                           background="#ffffff", foreground="#1f2328",
                           insertbackground="#1f2328", padx=8, pady=6,
                           selectbackground="#cfe3ff")
        self.txt.grid(row=1, column=0, sticky="nsew")
        sy = ttk.Scrollbar(page, orient="vertical", command=self.txt.yview)
        sy.grid(row=1, column=1, sticky="ns")
        sx = ttk.Scrollbar(page, orient="horizontal", command=self.txt.xview)
        sx.grid(row=2, column=0, sticky="ew")
        self.txt.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        for tag, color, *rest in (
                ("hdr", "#12467e"), ("yc", "#0b5fa5"), ("yx", "#176b37"),
                ("yk", "#6b3f9d"), ("gz", "#b03030"), ("soe", "#9a6400"),
                ("dz", "#0f6b6b"), ("dze", "#8a4b00"), ("err", "#c00000"),
                ("warn", "#a05000"), ("note", "#666666"), ("file", "#2f6f8f"),
                ("zz", "#1a6a8a"), ("clock", "#5a5a9a"), ("init", "#7a6a1a")):
            self.txt.tag_configure(tag, foreground=color,
                                   font=(self.f_mono[0], 9, "bold") if tag in ("err", "hdr") else self.f_mono)

    def _build_log_tab(self):
        page = ttk.Frame(self.nb)
        self.nb.add(page, text=" 运行日志 ")
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        top = ttk.Frame(page, padding=(0, 4))
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="告警/错误按【文件 + 行号 + 时间 + 报文】定位，可直接对照原始日志排查。",
                  foreground="#666").pack(side="left")
        self.txt_log = tk.Text(page, wrap="none", font=self.f_mono, background="#fbfbfb",
                               foreground="#1f2328", padx=8, pady=6)
        self.txt_log.grid(row=1, column=0, sticky="nsew")
        sy = ttk.Scrollbar(page, orient="vertical", command=self.txt_log.yview)
        sy.grid(row=1, column=1, sticky="ns")
        self.txt_log.configure(yscrollcommand=sy.set)
        self.txt_log.tag_configure("err", foreground="#c00000", font=(self.f_mono[0], 9, "bold"))
        self.txt_log.tag_configure("ok", foreground="#176b37", font=(self.f_mono[0], 9, "bold"))

    def _build_stats_tab(self):
        page = ttk.Frame(self.nb)
        self.nb.add(page, text=" 统计分析 ")
        page.columnconfigure(0, weight=3)
        page.columnconfigure(1, weight=2)
        page.rowconfigure(0, weight=1)

        left = ttk.Frame(page)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8), pady=4)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        ttk.Label(left, text="各文件分类统计（帧数 / 信息体数）", font=self.f_ui_b).grid(
            row=0, column=0, sticky="w", pady=(0, 4))
        cols = ("file",) + tuple(k for k, _ in CATEGORIES)
        self.tv_cat = ttk.Treeview(left, columns=cols, show="headings", height=8)
        self.tv_cat.heading("file", text="文件")
        self.tv_cat.column("file", width=200, anchor="w")
        for k, text in CATEGORIES:
            self.tv_cat.heading(k, text=text)
            self.tv_cat.column(k, width=62, anchor="center")
        self.tv_cat.grid(row=1, column=0, sticky="nsew")
        sy = ttk.Scrollbar(left, orient="vertical", command=self.tv_cat.yview)
        sy.grid(row=1, column=1, sticky="ns")
        self.tv_cat.configure(yscrollcommand=sy.set)

        right = ttk.Frame(page)
        right.grid(row=0, column=1, sticky="nsew", pady=4)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        ttk.Label(right, text="类型标识统计", font=self.f_ui_b).grid(
            row=0, column=0, sticky="w", pady=(0, 4))
        self.tv_ti = ttk.Treeview(right, columns=("ti", "name", "n"), show="headings", height=8)
        for k, text, w, a in (("ti", "类型标识", 90, "center"),
                              ("name", "类型名称", 240, "w"), ("n", "帧数", 80, "e")):
            self.tv_ti.heading(k, text=text)
            self.tv_ti.column(k, width=w, anchor=a)
        self.tv_ti.grid(row=1, column=0, sticky="nsew")
        sy2 = ttk.Scrollbar(right, orient="vertical", command=self.tv_ti.yview)
        sy2.grid(row=1, column=1, sticky="ns")
        self.tv_ti.configure(yscrollcommand=sy2.set)

    # ------------------------------------------------------------------
    # 文件管理
    # ------------------------------------------------------------------
    def add_files(self):
        fs = filedialog.askopenfilenames(
            title="选择报文文件",
            filetypes=[("报文/日志", "*.fes *.log *.txt *.dat *.bin"),
                       ("全部文件", "*.*")])
        self._add(list(fs))

    def add_dir(self):
        d = filedialog.askdirectory(title="选择报文所在目录")
        if not d:
            return
        exts = (".fes", ".log", ".txt", ".dat", ".bin")
        fs = [os.path.join(d, fn) for fn in sorted(os.listdir(d))
              if os.path.isfile(os.path.join(d, fn)) and fn.lower().endswith(exts)]
        if not fs:
            messagebox.showinfo("提示", "该目录下没有 .fes / .log / .txt 文件。")
            return
        self._add(fs)

    def _add(self, paths_):
        exist = {os.path.normcase(os.path.abspath(p)) for p in self.files}
        added = []
        for p in paths_:
            key = os.path.normcase(os.path.abspath(p))
            if key in exist:
                continue
            exist.add(key)
            self.files.append(p)
            added.append(p)
            self.tv_files.insert("", "end", iid=p, values=(
                os.path.basename(p), self._size(p), "待解析"))
        if added:
            self.status.configure(text="已添加 %d 个文件，共 %d 个" % (len(added), len(self.files)))
            self._update_count()

    def remove_selected(self):
        for iid in self.tv_files.selection():
            if iid in self.files:
                self.files.remove(iid)
            self.tv_files.delete(iid)
        self._update_count()
        self.status.configure(text="已移除所选，剩余 %d 个文件" % len(self.files))

    def clear_files(self):
        self.files = []
        for iid in self.tv_files.get_children():
            self.tv_files.delete(iid)
        self._update_count()

    def _update_count(self):
        self.lbl_count.configure(text="共 %d 个文件" % len(self.files))

    @staticmethod
    def _size(path):
        try:
            n = os.path.getsize(path)
        except OSError:
            return "-"
        return "%.1f KB" % (n / 1024.0) if n < 1024 * 1024 else "%.1f MB" % (n / 1048576.0)

    # ------------------------------------------------------------------
    # 点表
    # ------------------------------------------------------------------
    def _refresh_tables(self):
        found = discover_tables(paths.table_dirs())
        self._table_paths = found
        values = [NO_TABLE] + [os.path.basename(p) for p in found]
        self.cb_table.configure(values=values)
        cur = self.table_var.get()
        if cur not in values:
            cur = values[0]
            self.table_var.set(cur)
        # 首次启动时自动选中第一份点表，开箱即得点号名称
        if found and self.table_var.get() == NO_TABLE and not self._auto_selected:
            self.table_var.set(os.path.basename(found[0]))
            self._auto_selected = True
        if found:
            self.lbl_table.configure(text="共发现 %d 份点表，可下拉切换。" % len(found))
        else:
            self.lbl_table.configure(
                text="未发现点表：可点【浏览】选择 xlsx（需包含 IOA、点描述 列）。")
        self._on_table(silent=True)

    def browse_table(self):
        f = filedialog.askopenfilename(title="选择点表",
                                       filetypes=[("Excel 点表", "*.xlsx *.xlsm"),
                                                  ("全部文件", "*.*")])
        if not f:
            return
        if f not in self._table_paths:
            self._table_paths.append(f)
        vals = [NO_TABLE] + [os.path.basename(p) for p in self._table_paths]
        self.cb_table.configure(values=vals)
        self.table_var.set(os.path.basename(f))
        self._on_table()

    def _on_table(self, silent=False):
        name = self.table_var.get()
        if name == NO_TABLE:
            self.lbl_table.configure(text="未使用点表：仅按信息体地址推算点号，不显示点号名称。")
            return
        idx = [os.path.basename(p) for p in self._table_paths]
        if name not in idx:
            return
        path = self._table_paths[idx.index(name)]
        table = self._tables.get(path)
        if table is None:
            table = PointTable(path)
            self._tables[path] = table
        if table.loaded:
            self.lbl_table.configure(text="已加载：%s" % table.describe())
        else:
            self.lbl_table.configure(text="点表不可用：%s" % (table.error or "未知原因"))
            if not silent:
                messagebox.showwarning("点表", "点表加载失败：%s" % (table.error or "未知原因"))

    def _current_table(self):
        name = self.table_var.get()
        if name == NO_TABLE:
            return None
        idx = [os.path.basename(p) for p in self._table_paths]
        if name not in idx:
            return None
        path = self._table_paths[idx.index(name)]
        return self._tables.get(path)

    def _set_all_cats(self, value):
        for var in self.cat_vars.values():
            var.set(value)

    def _on_proto(self):
        pass

    # ------------------------------------------------------------------
    # 解析
    # ------------------------------------------------------------------
    def start(self):
        if self._busy:
            return
        if not self.files:
            messagebox.showwarning("提示", "请先添加报文文件。")
            return
        cats = {k for k, v in self.cat_vars.items() if v.get()}
        if not cats:
            messagebox.showwarning("提示", "请至少勾选一项解析内容。")
            return
        table = self._current_table()
        try:
            max_obj = max(0, int(self.max_obj.get()))
        except ValueError:
            max_obj = DEFAULT_MAX_OBJECTS
        opts = engine.Options(
            proto=self.proto_var.get(), table=table, categories=cats,
            show_raw=self.opt_raw.get(), show_link=self.opt_link.get(),
            show_quality=self.opt_quality.get(), show_link_frames=self.opt_link_frame.get())
        self._max_obj = max_obj
        # 新一轮解析：清掉上一轮的时间筛选
        self._time_from = self._time_to = None
        self._time_span = (None, None)
        for w in (self.e_from, self.e_to, self.btn_time_apply, self.btn_time_reset):
            w.configure(state="disabled")
        self.time_from.set("")
        self.time_to.set("")
        self.lbl_time.configure(text="（解析完成后可用，范围限定在报文起止时间内）")

        self.results = []
        for iid in self.tv_files.get_children():
            self.tv_files.set(iid, "status", "等待中")
        self._busy = True
        self._cancel = False
        self.btn_run.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        for b in (self.btn_txt, self.btn_csv, self.btn_log):
            b.configure(state="disabled")
        self.pbar.configure(value=0)
        self._clear_texts()
        self.status.configure(text="开始解析…")
        files = list(self.files)
        threading.Thread(target=self._worker, args=(files, opts), daemon=True).start()

    def stop(self):
        self._cancel = True
        self.status.configure(text="正在停止…（当前文件解析完成后中断）")

    def _worker(self, files, opts):
        t0 = time.time()
        try:
            for i, path in enumerate(files):
                if self._cancel:
                    self._post(("status", "已停止"))
                    break
                name = os.path.basename(path)
                self._post(("file_status", path, "解析中…"))
                self._post(("status", "正在解析 (%d/%d)：%s" % (i + 1, len(files), name)))

                def prog(cur, total, i=i):
                    frac = (i + cur / float(max(total, 1))) / max(len(files), 1)
                    self._post(("progress", frac * 88.0))

                res = engine.parse_file(path, opts, progress=prog)
                self.results.append(res)
                tip = "帧 %d / 信息体 %d / 错误 %d" % (
                    len(res.frames), sum(res.cat_objects.values()), len(res.errors))
                self._post(("file_status", path, tip))
            if not self.results:
                self._post(("done", 0.0))
                return
            self._post(("progress", 92.0))
            self._post(("status", "正在生成预览与统计…"))
            lo, hi = engine.results_time_span(self.results)
            preview = engine.render_all(self.results, opts, max_objects=self._max_obj)
            log = engine.render_log(self.results)
            self._post(("time_range", lo, hi))
            self._post(("render", preview, log))
            self._post(("progress", 100.0))
            self._post(("done", time.time() - t0))
        except Exception:
            self._post(("fatal", traceback.format_exc()))

    # ------------------------------------------------------------------
    # 主线程消息泵
    # ------------------------------------------------------------------
    def _post(self, msg):
        self._q.put(msg)

    def _drain(self):
        try:
            while True:
                msg = self._q.get_nowait()
                kind = msg[0]
                if kind == "status":
                    self.status.configure(text=msg[1])
                elif kind == "progress":
                    self.pbar.configure(value=min(100.0, msg[1]))
                elif kind == "file_status":
                    if self.tv_files.exists(msg[1]):
                        self.tv_files.set(msg[1], "status", msg[2])
                elif kind == "render":
                    self._show_preview(msg[1])
                    self._show_log(msg[2])
                    self._fill_stats()
                elif kind == "time_range":
                    self._set_time_span(msg[1], msg[2])
                elif kind == "fatal":
                    self._finish()
                    self.txt.insert("end", "解析失败：\n" + msg[1])
                    messagebox.showerror("解析失败", msg[1][-1200:])
                elif kind == "done":
                    self._finish()
                    total_f = sum(len(r.frames) for r in self.results)
                    total_o = sum(sum(r.cat_objects.values()) for r in self.results)
                    total_e = sum(len(r.errors) for r in self.results)
                    total_w = sum(len(r.warnings) for r in self.results)
                    self.status.configure(
                        text="完成：%d 个文件，帧 %d，信息体 %d，告警 %d，错误 %d，耗时 %.2fs"
                             % (len(self.results), total_f, total_o, total_w, total_e, msg[1]))
                    self.pbar.configure(value=100)
        except queue.Empty:
            pass
        self.after(120, self._drain)

    def _finish(self):
        self._busy = False
        self.btn_run.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        state = "normal" if self.results else "disabled"
        for b in (self.btn_txt, self.btn_html, self.btn_csv, self.btn_log):
            b.configure(state=state)

    # ------------------------------------------------------------------
    # 时间筛选
    # ------------------------------------------------------------------
    def _set_time_span(self, lo, hi):
        """解析完成后把报文起止时间填进筛选框，并锁定可选范围。"""
        self._time_span = (lo, hi)
        self._time_from = None
        self._time_to = None
        widgets = (self.e_from, self.e_to, self.btn_time_apply, self.btn_time_reset)
        if lo is None:
            for w in widgets:
                w.configure(state="disabled")
            self.lbl_time.configure(text="（该批报文无时间戳，无法按时间筛选）")
            return
        self.time_from.set(engine._fmt_dt(lo))
        self.time_to.set(engine._fmt_dt(hi))
        for w in widgets:
            w.configure(state="normal")
        self.lbl_time.configure(
            text="报文范围：%s ~ %s" % (engine._fmt_dt(lo), engine._fmt_dt(hi)))

    def apply_time_filter(self):
        if not self.results:
            return
        lo, hi = self._time_span
        if lo is None or hi is None:
            messagebox.showinfo("时间筛选", "该批报文没有可用时间戳。")
            return
        t_from = engine.parse_ts_input(self.time_from.get()) or lo
        t_to = engine.parse_ts_input(self.time_to.get()) or hi
        notes = []

        # 范围锁死在报文起止时间之间
        if t_from < lo:
            t_from = lo
            notes.append("起始时间早于报文起点，已锁定为 %s" % engine._fmt_dt(lo))
        if t_to > hi:
            t_to = hi
            notes.append("结束时间晚于报文终点，已锁定为 %s" % engine._fmt_dt(hi))
        if t_from > t_to:
            t_from, t_to = t_to, t_from
            notes.append("起止时间顺序已对调")

        self.time_from.set(engine._fmt_dt(t_from))
        self.time_to.set(engine._fmt_dt(t_to))
        self._time_from, self._time_to = t_from, t_to

        n_frames, n_objs = self._refresh_preview()
        self.lbl_time.configure(
            text="已筛选：%s ~ %s（%d 帧 / %d 信息体）" % (
                engine._fmt_dt(t_from), engine._fmt_dt(t_to), n_frames, n_objs))
        if notes:
            messagebox.showinfo("时间筛选", "\n".join(notes))

    def reset_time_filter(self):
        if not self.results:
            return
        self._time_from = self._time_to = None
        lo, hi = self._time_span
        if lo is not None:
            self.time_from.set(engine._fmt_dt(lo))
            self.time_to.set(engine._fmt_dt(hi))
            self.lbl_time.configure(
                text="报文范围：%s ~ %s（未筛选）" % (engine._fmt_dt(lo), engine._fmt_dt(hi)))
        self._refresh_preview()
        self.status.configure(text="已清除时间筛选，显示全部报文")

    def _refresh_preview(self):
        """按当前筛选条件重新渲染预览，返回 (帧数, 信息体数)。"""
        opts = self._engine_options()
        text = engine.render_all(self.results, opts, max_objects=self._max_obj,
                                 time_from=self._time_from, time_to=self._time_to)
        self._show_preview(text)
        n_frames = sum(1 for r in self.results for rec in r.frames
                       if engine._in_time(rec, self._time_from, self._time_to))
        n_objs = sum(len(rec.asdu.objects) for r in self.results
                     for rec in r.frames
                     if engine._in_time(rec, self._time_from, self._time_to)
                     and rec.asdu is not None)
        return n_frames, n_objs

    # ------------------------------------------------------------------
    # 结果展示
    # ------------------------------------------------------------------
    def _clear_texts(self):
        for w in (self.txt, self.txt_log):
            w.delete("1.0", "end")
        self.tv_cat.delete(*self.tv_cat.get_children())
        self.tv_ti.delete(*self.tv_ti.get_children())

    def _show_preview(self, text):
        """分块载入预览：信息体可达数十万，一次性插入会长时间卡住界面。"""
        self._pv_gen += 1
        gen = self._pv_gen
        self.txt.delete("1.0", "end")
        self._pv_lines = text.splitlines(keepends=True)
        self._pv_pos = 0
        if not self._pv_lines:
            return
        self.nb.select(0)
        self._pv_step(gen)

    def _pv_step(self, gen):
        if gen != self._pv_gen:
            return
        lines = self._pv_lines
        end = min(self._pv_pos + 4000, len(lines))
        for line in lines[self._pv_pos:end]:
            tag = engine.classify_line(line)
            self.txt.insert("end", line, tag or ())
        self._pv_pos = end
        if end < len(lines):
            pct = end * 100 // len(lines)
            self.status.configure(text="正在载入预览… %d%%（共 %d 行）" % (pct, len(lines)))
            self.after(1, lambda: self._pv_step(gen))
        else:
            self.txt.see("1.0")

    def _show_log(self, text):
        self.txt_log.delete("1.0", "end")
        for line in text.splitlines(keepends=True):
            tag = ""
            if "[错误]" in line:
                tag = "err"
            elif line.startswith("结论：") and "无错误" in line:
                tag = "ok"
            self.txt_log.insert("end", line, tag or ())

    def _fill_stats(self):
        self.tv_cat.delete(*self.tv_cat.get_children())
        for r in self.results:
            row = [r.name]
            for key, _ in CATEGORIES:
                f = r.cat_frames.get(key, 0)
                o = r.cat_objects.get(key, 0)
                row.append("%d / %d" % (f, o) if (f or o) else "-")
            self.tv_cat.insert("", "end", values=row)

        self.tv_ti.delete(*self.tv_ti.get_children())
        counter = {}
        for r in self.results:
            for ti, n in r.ti_counter.items():
                counter[ti] = counter.get(ti, 0) + n
        from .protocol import constants as C
        for ti in sorted(counter):
            self.tv_ti.insert("", "end", values=(
                "0x%02X" % ti, C.type_name(ti)[0], counter[ti]))

    # ------------------------------------------------------------------
    # 导出
    # ------------------------------------------------------------------
    def _default_name(self, ext):
        base = os.path.splitext(os.path.basename(self.files[0]))[0] if self.files else "解析结果"
        if len(self.results) > 1:
            base = "解析结果_" + time.strftime("%Y%m%d_%H%M%S")
        return base + ext

    def _ask_save(self, ext, kind):
        return filedialog.asksaveasfilename(
            title="导出%s" % kind, defaultextension=ext,
            initialfile=self._default_name(ext),
            filetypes=[(kind, "*" + ext), ("全部文件", "*.*")])

    def _engine_options(self):
        return engine.Options(
            proto=self.proto_var.get(), table=self._current_table(),
            show_raw=self.opt_raw.get(), show_link=self.opt_link.get(),
            show_quality=self.opt_quality.get(),
            show_link_frames=self.opt_link_frame.get())

    def export_txt(self):
        if not self.results:
            return
        path = self._ask_save(".txt", "解析结果")
        if not path:
            return
        try:
            text = engine.render_all(self.results, self._engine_options(),
                                     time_from=self._time_from, time_to=self._time_to)
            with open(path, "w", encoding="utf-8-sig") as f:
                f.write(text)
            self.status.configure(text="已导出：%s（%.1f KB）" % (path, len(text) / 1024.0))
            messagebox.showinfo("导出成功", "解析结果已保存到：\n%s" % path)
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc))

    def export_html(self):
        if not self.results:
            return
        path = self._ask_save(".html", "HTML 报告")
        if not path:
            return
        self.status.configure(text="正在生成 HTML 报告…")
        self.update_idletasks()
        try:
            text = engine.render_html(self.results, self._engine_options(),
                                      max_objects=0,
                                      time_from=self._time_from, time_to=self._time_to)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            size = len(text.encode("utf-8")) / 1048576.0
            self.status.configure(text="已导出 HTML：%s（%.1f MB）" % (path, size))
            messagebox.showinfo(
                "导出成功",
                "HTML 报告已保存到：\n%s\n\n可直接双击用浏览器打开，保留遥测/遥信/遥控等配色"
                "和帧头加粗样式，也可直接打印或发给同事查看。" % path)
        except Exception as exc:
            self.status.configure(text="HTML 导出失败")
            messagebox.showerror("导出失败", str(exc))

    def export_csv(self):
        if not self.results:
            return
        path = self._ask_save(".csv", "CSV")
        if not path:
            return
        try:
            engine.write_csv(self.results, path)
            self.status.configure(text="已导出：%s" % path)
            messagebox.showinfo("导出成功", "CSV 已保存到：\n%s" % path)
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc))

    def export_log(self):
        if not self.results:
            return
        path = self._ask_save(".txt", "运行日志")
        if not path:
            return
        try:
            engine.write_log(self.results, path)
            self.status.configure(text="已导出：%s" % path)
            messagebox.showinfo("导出成功", "运行日志已保存到：\n%s" % path)
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc))


def _enable_dpi():
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def main(argv=None):
    _enable_dpi()
    app = App()
    if argv:
        files = [a for a in argv if os.path.isfile(a)]
        if files:
            app._add(files)
    app.mainloop()
    return 0


if __name__ == "__main__":
    main()
