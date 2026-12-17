# -*- coding: utf-8 -*-
"""命令行入口：批量解析、便于核对与自动化验证。

用法示例：
    python main.py --cli "D:\\log\\chan.fes" --table "D:\\点表\\2026FTU统一点表.xlsx"
    python main.py --cli a.fes b.fes --proto 104 --out .\\输出
"""

from __future__ import annotations

import argparse
import os
import sys

from . import __version__, engine, paths
from .pointtable import PointTable, discover_tables


def build_parser():
    p = argparse.ArgumentParser(
        prog="报文解析工具",
        description="IEC 60870-5-101/104 配电自动化报文解析（遥测/遥信/遥控/总召/SOE/故障事件/定值）")
    p.add_argument("--cli", action="store_true", help="命令行模式（不加此参数则启动图形界面）")
    p.add_argument("files", nargs="*", help="待解析的 .fes/.log/.txt 文件")
    p.add_argument("--proto", default="auto", choices=("auto", "101", "104"),
                   help="协议类型，默认自动识别")
    p.add_argument("--table", default="", help="点表 xlsx 路径")
    p.add_argument("--out", default="", help="输出目录，默认与输入文件同目录")
    p.add_argument("--csv", action="store_true", help="同时导出 CSV")
    p.add_argument("--html", action="store_true",
                   help="同时导出带配色的 HTML 报告（保留颜色与加粗样式）")
    p.add_argument("--from", dest="time_from", default="",
                   help='时间筛选起点，如 "2026-03-31 08:00:00"（锁定在报文起止时间内）')
    p.add_argument("--to", dest="time_to", default="",
                   help='时间筛选终点，如 "2026-03-31 12:00:00"')
    p.add_argument("--no-raw", action="store_true", help="不输出原始报文行")
    p.add_argument("--no-link", action="store_true", help="不输出链路层信息")
    p.add_argument("--max-objects", type=int, default=0, help="预览时每个文件最多显示的信息体数量")
    p.add_argument("--version", action="version", version="报文解析工具 " + __version__)
    return p


def _table_from_args(path):
    if path:
        return PointTable(path)
    found = discover_tables(paths.table_dirs())
    return PointTable(found[0]) if found else None


def main(argv=None):
    args = build_parser().parse_args(argv)
    files = [f for f in args.files if os.path.isfile(f)]
    if not files:
        print("未找到待解析文件。")
        return 2
    table = _table_from_args(args.table)
    if table is not None and table.error:
        print("点表提示：%s" % table.error)
    options = engine.Options(proto=args.proto, table=table,
                             show_raw=not args.no_raw, show_link=not args.no_link)
    results = []
    for path in files:
        print("解析：%s" % path)
        results.append(engine.parse_file(path, options))

    # 时间筛选：范围锁定在报文起止时间之间
    time_from = engine.parse_ts_input(args.time_from)
    time_to = engine.parse_ts_input(args.time_to)
    lo, hi = engine.results_time_span(results)
    if (time_from or time_to) and lo is None:
        print("提示：报文没有可用时间戳，已忽略时间筛选。")
        time_from = time_to = None
    else:
        if time_from is not None and time_from < lo:
            print("提示：起始时间早于报文起点，已锁定为 %s" % engine._fmt_dt(lo))
            time_from = lo
        if time_to is not None and time_to > hi:
            print("提示：结束时间晚于报文终点，已锁定为 %s" % engine._fmt_dt(hi))
            time_to = hi
        if time_from and time_to and time_from > time_to:
            time_from, time_to = time_to, time_from
            print("提示：起止时间顺序已对调。")
    if lo is not None:
        print("报文时间：%s ~ %s" % (engine._fmt_dt(lo), engine._fmt_dt(hi)))
    if time_from is not None or time_to is not None:
        print("时间筛选：%s ~ %s" % (engine._fmt_dt(time_from) or "不限",
                                 engine._fmt_dt(time_to) or "不限"))

    text = engine.render_all(results, options, max_objects=args.max_objects,
                             time_from=time_from, time_to=time_to)
    out_dir = args.out or os.path.dirname(os.path.abspath(files[0]))
    os.makedirs(out_dir, exist_ok=True)
    if len(results) == 1:
        name = os.path.splitext(os.path.basename(files[0]))[0] + "_解析结果.txt"
    else:
        name = "解析结果_%s.txt" % engine._now().replace("-", "").replace(":", "").replace(" ", "_")
    out_path = os.path.join(out_dir, name)
    with open(out_path, "w", encoding="utf-8-sig") as f:
        f.write(text)
    log_path = engine.write_log(results, os.path.join(out_dir, "解析日志.txt"))
    print("结果：%s" % out_path)
    print("日志：%s" % log_path)
    if args.csv:
        csv_path = engine.write_csv(results, os.path.join(out_dir, "解析结果.csv"))
        print("CSV ：%s" % csv_path)
    if args.html:
        html_path = os.path.join(out_dir, "解析结果.html")
        engine.write_html(results, html_path, options, max_objects=args.max_objects,
                          time_from=time_from, time_to=time_to)
        size = os.path.getsize(html_path)
        print("HTML：%s（%s）" % (
            html_path,
            "%.1f KB" % (size / 1024.0) if size < 1048576 else "%.1f MB" % (size / 1048576.0)))
    for r in results:
        print("  %s -> 帧 %d，信息体 %d，告警 %d，错误 %d" % (
            r.name, len(r.frames), sum(r.cat_objects.values()),
            len(r.warnings), len(r.errors)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
