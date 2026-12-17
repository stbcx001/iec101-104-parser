# -*- coding: utf-8 -*-
"""控制台挂接：把程序编译成无控制台窗口的 GUI exe 后，
以 --cli 方式运行时自动挂接调用者的命令行窗口，保证 print 输出可见。
"""

from __future__ import annotations

import os
import sys


def attach_parent_console():
    """挂接父进程控制台；没有父控制台时不再新建（避免双击弹黑窗）。

    注意：若调用者把输出重定向到文件或管道，不能把 stdout 换成 CONOUT$，
    否则结果会打到控制台、文件里什么都没有。此时只统一编码。
    """
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        ATTACH_PARENT_PROCESS = -1
        attached = bool(k32.AttachConsole(ATTACH_PARENT_PROCESS))

        # 判断标准输出是否已被重定向（不是控制台）
        stdout_redirected = True
        try:
            handle = k32.GetStdHandle(-11)
            mode = wintypes.DWORD()
            stdout_redirected = not k32.GetConsoleMode(handle, ctypes.byref(mode))
        except Exception:
            pass

        if stdout_redirected:
            # 管道/文件：保持原句柄，只把编码统一成 UTF-8
            for stream in ("stdout", "stderr"):
                try:
                    getattr(sys, stream).reconfigure(encoding="utf-8", errors="replace")
                except Exception:
                    pass
            return attached

        # 直接挂在控制台上：改代码页为 UTF-8 并直写 CONOUT$
        k32.SetConsoleOutputCP(65001)
        k32.SetConsoleCP(65001)
        try:
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1, errors="replace")
            sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1, errors="replace")
            sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
        except OSError:
            return attached
        # 让 Windows 正确识别换行
        try:
            handle = k32.GetStdHandle(-11)
            mode = wintypes.DWORD()
            if k32.GetConsoleMode(handle, ctypes.byref(mode)):
                k32.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            pass
        return attached
    except Exception:
        return False
