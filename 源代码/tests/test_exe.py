# -*- coding: utf-8 -*-
"""打包后的 exe 冒烟测试：验证 exe 能启动、能解析 101/104、能找到点表、能出日志。

用法：
    python tests/test_exe.py "build/报文解析工具.exe"
"""

import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FAILS = []

FES101 = r"C:/Users/Administrator/Desktop/报文解析/decrypt_chan_61791_2026-03-31.fes"
LOG104 = os.path.join(ROOT, "samples", "test_104.log")


def check(name, ok, detail=""):
    print("  [%s] %s%s" % ("通过" if ok else "失败", name, ("  " + str(detail)) if detail else ""))
    if not ok:
        FAILS.append(name)


def run(exe, args, timeout=300):
    """运行 exe 并收集输出（GUI 子系统的 exe 需要重定向才能拿到 stdout）。"""
    try:
        p = subprocess.run([exe] + args, capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        # 弹了模态框没人点会卡住，这里兜住并当作失败，不让整个测试永久挂起
        return 99, "", "[超时] %d 秒未结束，疑似被对话框阻塞：%s" % (timeout, " ".join(args))
    out = (p.stdout or b"").decode("utf-8", "replace")
    err = (p.stderr or b"").decode("utf-8", "replace")
    return p.returncode, out, err


def main():
    exe = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "build", "报文解析工具.exe")
    exe = os.path.abspath(exe)
    print("== 0. exe 基本信息 ==")
    check("exe 存在", os.path.isfile(exe), exe)
    if not os.path.isfile(exe):
        return summary()
    size = os.path.getsize(exe)
    check("体积合理（>5MB）", size > 5 * 1024 * 1024, "%.1f MB" % (size / 1048576.0))

    print("== 1. --version ==")
    rc, out, err = run(exe, ["--version"])
    # 有的机器上 exe 会在 stderr 混入运行时提示（如 ANOMALY: ...），
    # 所以只从输出里挑出版本那一行再判断，不能直接取整体末尾
    lines = [ln.strip() for ln in ((out or "") + "\n" + (err or "")).splitlines()]
    ver = next((ln for ln in lines if "报文解析工具" in ln), "")
    check("版本号输出", ver.split()[-1].startswith("2") if ver else False, ver[:80])

    tmp = tempfile.mkdtemp(prefix="exe_test_")

    print("== 2. 101 报文（自动识别 + 自动找点表） ==")
    if os.path.isfile(FES101):
        rc, out, err = run(exe, ["--cli", FES101, "--out", tmp])
        txt = os.path.join(tmp, os.path.splitext(os.path.basename(FES101))[0] + "_解析结果.txt")
        check("生成结果文件", os.path.isfile(txt), os.path.basename(txt))
        if os.path.isfile(txt):
            body = open(txt, encoding="utf-8-sig", errors="replace").read()
            check("识别为 IEC101", "IEC 60870-5-101" in body)
            check("含点号名称", "点号名称：" in body)
            check("点表已加载", "点表中未找到" not in body[:4000], body[:120].replace("\n", " "))
            check("无错误", "错误 0" in body, [l for l in body.splitlines() if "错误" in l][:1])
        log = os.path.join(tmp, "解析日志.txt")
        check("生成日志文件", os.path.isfile(log))
        if os.path.isfile(log):
            lb = open(log, encoding="utf-8-sig", errors="replace").read()
            check("日志结论为成功", "无错误" in lb, lb.strip().splitlines()[-1][:60])
    else:
        check("101 样本存在", False, FES101)

    print("== 3. 104 报文 ==")
    if os.path.isfile(LOG104):
        rc, out, err = run(exe, ["--cli", LOG104, "--proto", "104", "--out", tmp])
        txt = os.path.join(tmp, "test_104_解析结果.txt")
        check("104 结果文件", os.path.isfile(txt))
        if os.path.isfile(txt):
            body = open(txt, encoding="utf-8-sig", errors="replace").read()
            check("识别为 IEC104", "IEC 60870-5-104" in body)
            check("104 含点号名称", "点号名称：" in body)
            check("104 无错误", "错误 0" in body)
    else:
        check("104 样本存在", False, LOG104)

    print("== 4. 手动指定错误协议时能纠正 ==")
    if os.path.isfile(FES101):
        rc, out, err = run(exe, ["--cli", FES101, "--proto", "104", "--out", tmp])
        txt = os.path.join(tmp, os.path.splitext(os.path.basename(FES101))[0] + "_解析结果.txt")
        if os.path.isfile(txt):
            body = open(txt, encoding="utf-8-sig", errors="replace").read()
            check("纠正提示出现", "已自动切换" in body,
                  [l for l in body.splitlines() if "自动切换" in l][:1])
            check("仍能正常解析", "点号名称：" in body)

    print("== 5. CSV 导出 ==")
    if os.path.isfile(LOG104):
        rc, out, err = run(exe, ["--cli", LOG104, "--out", tmp, "--csv"])
        csv_files = [f for f in os.listdir(tmp) if f.endswith(".csv")]
        check("生成 CSV", bool(csv_files), csv_files[:2])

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
