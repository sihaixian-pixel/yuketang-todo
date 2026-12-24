# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve()
pw_datas, pw_binaries, pw_hiddenimports = collect_all("playwright")

datas = [
    (str(ROOT / "src" / "yuketang_todo" / "static"), "yuketang_todo/static"),
    *pw_datas,
]

hiddenimports = [
    "yuketang_todo",
    "yuketang_todo.cli",
    "yuketang_todo.server",
    "yuketang_todo.browser",
    "yuketang_todo.models",
    "yuketang_todo.storage",
    "yuketang_todo.sync_engine",
    "yuketang_todo.collector_yuketang",
    *pw_hiddenimports,
]

a = Analysis(
    [str(ROOT / "src" / "yuketang_todo" / "app_entry.py")],
    pathex=[str(ROOT / "src")],
    binaries=pw_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "unittest", "tkinter", "matplotlib", "numpy", "pandas"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="雨课堂学习待办",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "assets" / "app.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="雨课堂学习待办",
)
