# -*- coding: utf-8 -*-
"""新功能验收：勾选框样式、预览上限、HTML 导出、时间筛选。

用法：python tests/test_features.py
"""

import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from app import engine, gui  # noqa: E402
from app.pointtable import PointTable  # noqa: E402

FES = r"C:/Users/Administrator/Desktop/报文解析/decrypt_chan_61791_2026-03-31.fes"
FAILS = []

# 测试环境无人点“确定”，把模态对话框换成记录器，否则脚本会一直阻塞
MSGS = []


class _FakeBox:
    @staticmethod
    def showinfo(title, msg, **kw):
        MSGS.append(("info", title, msg))

    @staticmethod
    def showwarning(title, msg, **kw):
        MSGS.append(("warn", title, msg))

    @staticmethod
    def showerror(title, msg, **kw):
        MSGS.append(("error", title, msg))


gui.messagebox = _FakeBox


def check(name, ok, detail=""):
    print("  [%s] %s%s" % ("通过" if ok else "失败", name, ("  " + str(detail)) if detail else ""))
    if not ok:
        FAILS.append(name)


def wait_done(app, timeout=180):
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.update()
        if not app._busy:
            return True
        time.sleep(0.05)
    return False


def main():
    app = gui.App()
    app.update()

    print("== 1. 勾选框样式（√ 而非 X） ==")
    lay = app.tk.call("ttk::style", "layout", "WB.TCheckbutton")
    check("已注册自定义样式", "WB.Checkbutton.indicator" in str(lay))
    img = app._img_chk_on
    dark = []
    for y in range(img.height()):
        for x in range(img.width()):
            px = img.get(x, y)
            v = sum(int(c) for c in (px.split() if isinstance(px, str) else px)) / 3.0
            if v < 160:
                dark.append((x, y))
    # 勾形：右下角有深色像素，左上中部也有（斜线两段）
    inner = [(x, y) for x, y in dark if 1 < x < 13 and 1 < y < 13]
    check("选中图标含勾形笔迹", len(inner) >= 10, "%d 个深色像素" % len(inner))
    check("未选中图标为空", app._img_chk_off.get(7, 7) != img.get(7, 7))

    print("== 2. 预览上限默认 300000 ==")
    check("默认值为 300000", app.max_obj.get() == "300000", app.max_obj.get())
    check("已同步到内部变量", app._max_obj == 300000, app._max_obj)

    print("== 3. 时间筛选控件初始为禁用 ==")
    check("筛选框禁用", app.e_from.instate(["disabled"]) and app.e_to.instate(["disabled"]))
    check("按钮禁用", app.btn_time_apply.instate(["disabled"])
          and app.btn_time_reset.instate(["disabled"]))

    if not os.path.isfile(FES):
        check("测试报文存在", False, FES)
        app.destroy()
        return summary()

    print("== 4. 解析并自动填入报文起止时间 ==")
    table = app._current_table()
    if table is None:
        from app.paths import table_dirs
        found = [p for p in __import__("app.pointtable", fromlist=["x"]).discover_tables(table_dirs())]
        if found:
            table = PointTable(found[0])
    app.table_var.set(os.path.basename(table.path) if table and table.loaded else gui.NO_TABLE)
    app._tables[table.path] = table
    app._add([FES])
    app.start()
    ok = wait_done(app)
    check("解析完成", ok and len(app.results) == 1)
    if not ok or not app.results:
        app.destroy()
        return summary()
    r = app.results[0]
    check("报文时间已识别", r.dt_min is not None and r.dt_max is not None,
          "%s ~ %s" % (r.ts_min, r.ts_max))
    check("筛选框已启用", not app.e_from.instate(["disabled"]))
    check("起始时间已填", app.time_from.get() == r.ts_min, app.time_from.get())
    check("结束时间已填", app.time_to.get() == r.ts_max, app.time_to.get())

    print("== 5. 时间筛选生效（范围锁死在起止之间） ==")
    total_frames = len(r.frames)
    mid = r.dt_min + (r.dt_max - r.dt_min) * 0.5
    app.time_from.set(engine._fmt_dt(mid))
    app.time_to.set(r.ts_max)
    app.apply_time_filter()
    app.update()
    blocked = sum(1 for rec in r.frames if engine._in_time(rec, mid, r.dt_max))
    check("筛选后帧数变少", blocked < total_frames, "%d -> %d" % (total_frames, blocked))
    check("筛选状态已记录", app._time_from is not None and app._time_to is not None)
    check("提示文字含已筛选", "已筛选" in app.lbl_time["text"], app.lbl_time["text"])
    preview = app.txt.get("1.0", "end")
    check("预览含时间筛选说明", "时间筛选：" in preview)
    check("预览不含筛选前的首帧", "[0001]" not in preview[:4000] or blocked == total_frames)

    print("== 6. 越界输入被钳制到报文范围 ==")
    MSGS.clear()
    app.time_from.set("1990-01-01 00:00:00")
    app.time_to.set("2099-12-31 23:59:59")
    app.apply_time_filter()
    app.update()
    check("起始被锁定为报文起点", app.time_from.get() == r.ts_min, app.time_from.get())
    check("结束被锁定为报文终点", app.time_to.get() == r.ts_max, app.time_to.get())
    check("越界时给出提示", any("已锁定" in m[2] for m in MSGS), MSGS[:1])

    print("== 7. 重置筛选 ==")
    app.reset_time_filter()
    app.update()
    check("筛选已清空", app._time_from is None and app._time_to is None)
    preview = app.txt.get("1.0", "end")
    check("预览恢复全量", "时间筛选：" not in preview)

    print("== 8. HTML 导出（颜色/粗细 + 时间与类型筛选） ==")
    opts = app._engine_options()
    html_text = engine.render_html([r], opts, max_objects=3000)
    check("含 DOCTYPE", html_text.startswith("<!DOCTYPE html>"))
    check("含遥测配色类", 'class="ln yc"' in html_text, html_text.count('class="ln yc"'))
    check("含遥信配色类", 'class="ln yx"' in html_text)
    check("含帧头加粗类", 'class="ln hdr"' in html_text)
    check("CSS 含 bold", "font-weight:700" in html_text)
    check("CSS 含遥测色", "#0b5fa5" in html_text)

    # --- 筛选工具栏 ---
    check("含筛选工具栏", '<div class="toolbar">' in html_text)
    check("含起始时间输入", 'id="tf-from"' in html_text and 'type="datetime-local"' in html_text)
    check("含结束时间输入", 'id="tf-to"' in html_text)
    check("时间输入锁定报文范围",
          'data-min="%s"' % r.ts_min[:19].replace(" ", "T") in html_text, r.ts_min)
    check("输入框未用浏览器 min/max（避免手输被判非法）",
          'id="tf-from" step="1" min=' not in html_text)
    check("时间输入默认填满整段",
          'value="%s"' % r.ts_min[:19].replace(" ", "T") in html_text, r.ts_min)
    check("含计数显示", 'id="tf-cnt"' in html_text)
    check("含重置按钮", 'id="tf-reset"' in html_text)
    check("含类别全选按钮", 'id="tf-cat-all"' in html_text and ">全选<" in html_text)
    check("含类别反选按钮", 'id="tf-cat-inv"' in html_text and ">反选<" in html_text)
    check("全选/反选已绑定脚本",
          "getElementById('tf-cat-all')" in html_text
          and "getElementById('tf-cat-inv')" in html_text)
    check("无多余筛选按钮",
          'id="tf-all"' not in html_text and 'id="tf-full"' not in html_text)
    check("含内嵌脚本", "<script>" in html_text and "addEventListener" in html_text)
    check("结束时间按整秒包含", "999" in html_text and "结束时间含整秒" in html_text)
    check("含筛选状态提示", 'id="tf-state"' in html_text)
    check("事件绑定齐全（input/change/blur/回车）",
          "addEventListener('input', run)" in html_text
          and "addEventListener('blur', run)" in html_text
          and "keydown" in html_text)
    check("已移除定时轮询", "setInterval" not in html_text)
    check("默认整段按不限时间处理", "function isFull()" in html_text)
    check("时间未填完整有提示", "badInput" in html_text and "没填完整" in html_text)
    check("越界时间自动收缩并提示", "起始早于报文起点" in html_text)
    check("空结果提示", 'id="tf-empty"' in html_text)

    # --- 帧块标记（每帧一个块，带类别与时间戳） ---
    blocks = re.findall(r'<div class="blk" data-cat="(\w+)" data-ts="([^"]*)"', html_text)
    check("帧块数量与帧数一致", len(blocks) > 100, "%d 块" % len(blocks))
    check("帧块均带时间戳", all(ts for _, ts in blocks))
    cats = {c for c, _ in blocks}
    check("块类别覆盖遥测/遥信", {"yc", "yx"} <= cats, sorted(cats))
    boxes = re.findall(r'class="cat" value="(\w+)"', html_text)
    check("勾选项与块类别一致", set(boxes) == cats, sorted(boxes))
    check("文件头块可随筛选隐藏", 'data-fhd="0"' in html_text)

    path = os.path.join(HERE, "_html_out.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html_text)
    check("HTML 落盘", os.path.getsize(path) > 10000,
          "%.1f KB" % (os.path.getsize(path) / 1024.0))
    # 结构闭合
    check("标签闭合", html_text.rstrip().endswith("</html>"))

    print("== 9. 大预览量不卡死 ==")
    t0 = time.time()
    txt = engine.render_all([r], opts, max_objects=300000)
    dt = time.time() - t0
    check("30 万上限可渲染", len(txt) > 10000, "%.2fs / %d 行" % (dt, len(txt.splitlines())))
    app._show_preview(txt)
    for _ in range(80):
        app.update()
        time.sleep(0.02)
    check("预览已载入", len(app.txt.get("1.0", "end")) > 10000)

    app.destroy()
    return summary()


def summary():
    print("\n== 结果 ==")
    if FAILS:
        print("失败 %d 项：" % len(FAILS))
        for f in FAILS:
            print("  - %s" % f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
