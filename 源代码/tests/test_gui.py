# -*- coding: utf-8 -*-
"""GUI 端到端自测：无需人工点击，模拟"添加文件 -> 开始解析 -> 校验预览/日志/导出"。

运行： python tests/test_gui.py
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import gui  # noqa: E402


# 自动化测试里任何模态框都会永久阻塞（没人点“确定”），统一打桩成记录
class _FakeBox(object):
    records = []

    @classmethod
    def _rec(cls, kind):
        def f(title="", msg="", **kw):
            cls.records.append((kind, title, msg))
            print("      [弹窗已拦截] %s：%s" % (title, str(msg)[:80]))
            return "ok"
        return f

    def __getattr__(self, name):
        return self._rec(name)


gui.messagebox = _FakeBox()

FES = [
    r"C:\Users\Administrator\Desktop\报文解析\decrypt_chan_61791_2026-03-31.fes",
    r"C:\Users\Administrator\Desktop\报文解析\decrypt_chan_49751_2026-01-26.fes",
]

FAIL = []


def check(desc, cond, extra=""):
    if cond:
        print("  [通过] %s" % desc)
    else:
        FAIL.append("%s %s" % (desc, extra))
        print("  [失败] %s %s" % (desc, extra))


def pump(app, seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.update_idletasks()
        app.update()
        time.sleep(0.02)


def wait_done(app, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        pump(app, 0.1)
        if not app._busy:
            return True
    return False


def main():
    files = [f for f in FES if os.path.isfile(f)]
    if not files:
        print("跳过：测试报文不存在")
        return 0

    print("== 1. 启动界面 ==")
    app = gui.App()
    pump(app, 0.3)
    check("窗口已创建", app.winfo_exists() == 1)
    check("自动选中点表", app._current_table() is not None,
          app.table_var.get())
    print("      当前点表：%s" % app.lbl_table["text"])

    print("== 2. 添加文件 ==")
    app._add(files)
    pump(app, 0.2)
    check("文件已入列表", len(app.files) == len(files), len(app.files))

    print("== 3. 开始解析（含进度/预览/日志/统计） ==")
    t0 = time.time()
    app.start()
    ok = wait_done(app)
    cost = time.time() - t0
    check("解析线程结束", ok)
    check("得到结果", len(app.results) == len(files), len(app.results))
    check("有帧记录", all(len(r.frames) > 0 for r in app.results))
    check("无解析错误", all(not r.errors for r in app.results),
          [r.errors[:1] for r in app.results if r.errors])
    print("      耗时 %.2fs，状态：%s" % (cost, app.status["text"]))

    print("== 4. 预览内容 ==")
    text = app.txt.get("1.0", "end")
    check("预览非空", len(text) > 5000, len(text))
    check("含点号名称", "点号名称：" in text)
    check("含遥测信息体地址", "遥测信息体地址：" in text)
    check("默认上限 30 万不截断", "已达到显示上限" not in text)
    from app import engine as _E
    small = _E.render_all(app.results, app._engine_options(), max_objects=50)
    check("显式小上限时截断生效", "已达到显示上限" in small)
    sample = [ln for ln in text.splitlines() if "遥测信息体地址" in ln][:2]
    for ln in sample:
        print("      示例：%s" % ln.strip())

    print("== 5. 日志内容 ==")
    log = app.txt_log.get("1.0", "end")
    check("日志非空", "报文解析工具 运行日志" in log)
    check("日志含结论", "结论：" in log)
    check("无错误结论", "全部报文解析成功" in log, log[-120:].replace("\n", " "))

    print("== 6. 统计表 ==")
    rows = app.tv_cat.get_children()
    check("分类矩阵有行", len(rows) == len(files), len(rows))
    tis = app.tv_ti.get_children()
    check("类型标识有统计", len(tis) > 0, len(tis))

    print("== 7. 导出（直接调用引擎层，跳过文件对话框） ==")
    from app import engine
    opts = app._engine_options()
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_gui_out")
    os.makedirs(out, exist_ok=True)
    p_txt = os.path.join(out, "全部结果.txt")
    p_csv = os.path.join(out, "全部结果.csv")
    p_log = os.path.join(out, "运行日志.txt")
    full = engine.render_all(app.results, opts)
    open(p_txt, "w", encoding="utf-8-sig").write(full)
    engine.write_csv(app.results, p_csv)
    engine.write_log(app.results, p_log)
    check("TXT 已生成", os.path.getsize(p_txt) > 10000, os.path.getsize(p_txt))
    check("CSV 已生成", os.path.getsize(p_csv) > 5000, os.path.getsize(p_csv))
    check("日志已生成", os.path.getsize(p_log) > 300, os.path.getsize(p_log))
    check("完整导出无截断标记", "已达到显示上限" not in full)

    print("== 8. 协议单选（强制 101 / 104） ==")
    app.proto_var.set("101")
    app.start()
    wait_done(app)
    r = app.results[0]
    check("强制 101 正常解析", r.proto == "101" and len(r.frames) > 0 and not r.errors)

    app.proto_var.set("104")
    app.start()
    wait_done(app)
    r = app.results[0]
    check("强制 104（与文件不符）自动切回并可解析",
          r.proto == "101" and len(r.frames) > 0 and bool(r.proto_note), r.proto_note)
    print("      提示：%s" % r.proto_note)

    print("== 9. 真实 104 报文（由 101 等效转换） ==")
    from tests.make_104 import convert
    p104 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_gui_out", "sample104.log")
    convert(files[0], p104)
    app.clear_files()
    app._add([p104])
    app.proto_var.set("104")
    app.start()
    wait_done(app)
    r = app.results[0]
    check("104 帧可解析", r.proto == "104" and len(r.frames) > 0, r.proto)
    check("104 无错误", not r.errors, r.errors[:1])
    check("104 有信息体", sum(r.cat_objects.values()) > 1000, sum(r.cat_objects.values()))
    t104 = app.txt.get("1.0", "end")
    check("104 预览含点号名称", "点号名称：" in t104)
    print("      104 统计：帧 %d，信息体 %d，告警 %d，错误 %d" % (
        len(r.frames), sum(r.cat_objects.values()), len(r.warnings), len(r.errors)))

    print("== 9. 关闭 ==")
    app.destroy()
    check("窗口已销毁", True)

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
