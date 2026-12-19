# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 单目录双入口构建脚本：
- GarbageCan.exe     (console=True)  专供 --mcp 与 cli 管道
- GarbageCanGUI.exe  (console=False) 无黑框桌面图形界面 App
两者共享同一个 _internal/ 运行时目录，零重复体积。
"""

import os
from PyInstaller.utils.hooks import collect_all, collect_data_files

BASE_DIR = os.path.abspath(SPECPATH)
jieba_datas = collect_data_files("jieba")
web_datas = [(os.path.join(BASE_DIR, "src", "garbage_can", "web"), r"garbage_can\web")]
icon_path = os.path.join(BASE_DIR, "src", "garbage_can", "web", "icon.ico")

wv_datas, wv_bins, wv_hidden = collect_all("webview")
cl_datas, cl_bins, cl_hidden = collect_all("clr_loader")
pn_datas, pn_bins, pn_hidden = collect_all("pythonnet")

a = Analysis(
    [os.path.join(BASE_DIR, "run_entry.py")],
    pathex=[os.path.join(BASE_DIR, "src")],
    binaries=wv_bins + cl_bins + pn_bins,
    datas=jieba_datas + web_datas + wv_datas + cl_datas + pn_datas,
    hiddenimports=[
        "mcp.server.mcpserver",
        "mcp.server.stdio",
        "pymupdf",
        "pptx",
        "docx",
        "openpyxl",
        "sqlite3",
        "tomllib",
        "bottle",
        "proxy_tools",
        "tkinter",
        "tkinter.filedialog",
    ] + wv_hidden + cl_hidden + pn_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe_cli = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GarbageCan",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    icon=icon_path,
)

exe_gui = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GarbageCanGUI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon=icon_path,
)

coll = COLLECT(
    exe_cli,
    exe_gui,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="GarbageCan",
)
