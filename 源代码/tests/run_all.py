# -*- coding: utf-8 -*-
"""汇总运行全部验收测试，并把结果写成 UTF-8 报告。

用法：
    python tests/run_all.py [exe路径]

输出：<项目>/验收报告_测试输出.txt
"""

import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable
sys.path.insert(0, ROOT)

try:
    from app import __version__ as APP_VERSION
except Exception:
    APP_VERSION = "?"

CASES = [
    ("一、协议单元测试（101/104 内核、各类 ASDU、逐帧一致性）", "test_protocol.py", []),
    ("二、图形界面端到端测试（选文件→选点表→解析→预览→导出）", "test_gui.py", []),
    ("三、新功能验收（勾选样式 √ / 预览 30 万 / HTML 导出 / 时间筛选）", "test_features.py", []),
    ("四、打包 exe 冒烟测试（exe 启动/101/104/协议纠正/CSV）", "test_exe.py", []),
]


def run(script, args):
    cmd = [PY, "-X", "utf8", os.path.join(HERE, script)] + list(args)
    t0 = time.time()
    # 加超时：万一被测程序弹出模态框（没人点确定）会永久阻塞，这里必须能兜住
    try:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=600)
    except subprocess.TimeoutExpired:
        dt = time.time() - t0
        return ("[超时] 超过 600 秒未结束，可能被模态对话框阻塞（脚本：%s）\n" % script,
                "", 99, dt)
    dt = time.time() - t0
    out = p.stdout.decode("utf-8", "replace")
    err = p.stderr.decode("utf-8", "replace")
    return out, err, p.returncode, dt


def main():
    exe = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "build", "报文解析工具.exe")
    lines = []
    lines.append("IEC 60870-5-101/104 报文解析工具 v%s  验收测试输出" % APP_VERSION)
    lines.append("测试时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    lines.append("Python：%s" % sys.version.split()[0])
    lines.append("被测 exe：%s" % exe)
    lines.append("=" * 74)
    lines.append("")

    all_ok = True
    for title, script, extra in CASES:
        args = list(extra)
        if script == "test_exe.py":
            args = [exe]
        lines.append("【%s】%s" % (title, script))
        lines.append("-" * 74)
        out, err, rc, dt = run(script, args)
        lines.append(out.rstrip())
        if err.strip():
            lines.append("--- stderr ---")
            lines.append(err.rstrip())
        ok = (rc == 0) and ("全部通过" in out)
        all_ok = all_ok and ok
        lines.append("")
        lines.append(">>> 结论：%s（耗时 %.1fs）" % ("通过" if ok else "未通过", dt))
        lines.append("")
        lines.append("")

    lines.append("=" * 74)
    lines.append("总体结论：%s" % ("全部测试通过，可以交付。" if all_ok else "存在未通过项，需修正后交付。"))

    target = os.path.join(ROOT, "验收报告_测试输出.txt")
    with open(target, "w", encoding="utf-8-sig") as f:
        f.write("\n".join(lines) + "\n")
    print("已写入：%s" % target)
    print("总体结论：%s" % ("全部通过" if all_ok else "存在失败项"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
