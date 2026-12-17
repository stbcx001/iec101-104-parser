# -*- coding: utf-8 -*-
"""运行目录定位：兼容源码运行与 Nuitka 打包后的 exe。"""

from __future__ import annotations

import os
import sys


def _is_bundled():
    """是否为打包后的 exe（Nuitka / PyInstaller 均适用）。"""
    if "__compiled__" in globals() or getattr(sys, "frozen", False):
        return True
    # 兜底：命令行第一个参数是 .exe 本体（源码运行时是 main.py）
    exe = os.path.abspath(sys.argv[0] or "")
    return exe.lower().endswith(".exe") and os.path.exists(exe)


def app_dir():
    """程序所在目录（exe 或 main.py 所在目录）。"""
    if _is_bundled():
        return os.path.dirname(os.path.abspath(sys.argv[0]))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def bundle_dir():
    """随程序打包的数据目录（Nuitka onefile 时为解包临时目录）。"""
    return os.path.dirname(os.path.abspath(__file__))


def table_dirs():
    """候选点表目录：程序目录、程序目录/点表、打包内置点表、当前工作目录。"""
    dirs = []
    cands = [app_dir(), os.path.join(app_dir(), "点表"),
             os.path.join(bundle_dir(), "点表"), os.getcwd(),
             os.path.join(os.getcwd(), "点表")]
    for d in cands:
        if os.path.isdir(d) and os.path.normcase(d) not in [os.path.normcase(x) for x in dirs]:
            dirs.append(d)
    return dirs
