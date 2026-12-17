# -*- coding: utf-8 -*-
"""IEC 60870-5-101/104 报文解析工具（配电自动化主站历史报文）。

不带参数运行 -> 图形界面；
执行 main.exe --cli <报文文件> --table <点表.xlsx> -> 命令行模式。
"""

from __future__ import annotations

import os
import sys


def _ensure_path():
    base = os.path.dirname(os.path.abspath(__file__))
    if base not in sys.path:
        sys.path.insert(0, base)


def main():
    _ensure_path()
    argv = sys.argv[1:]
    if "--cli" in argv or "-h" in argv or "--help" in argv or "--version" in argv:
        from app.console import attach_parent_console
        attach_parent_console()
        from app.cli import main as cli_main
        return cli_main(argv)
    try:
        from app.gui import main as gui_main
    except Exception as exc:  # 无图形环境时退化为命令行
        print("图形界面启动失败：%s" % exc)
        print("可使用命令行模式：main.exe --cli <报文文件> --table <点表.xlsx>")
        return 1
    return gui_main(argv)


if __name__ == "__main__":
    sys.exit(main() or 0)
