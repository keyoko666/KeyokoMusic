# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, copy_metadata

root = Path(SPECPATH)
datas = [(str(root / name), name) for name in ("icons", "fonts")]
datas += [(str(root / name), ".") for name in ("icon.ico", "icon_rei_v2.ico", "LICENSE")]
binaries = []
hiddenimports = [
    "pynput.keyboard._win32", "pynput.mouse._win32", "socks", "vlc",
    "PyQt6.QtCore", "PyQt6.QtGui", "PyQt6.QtWidgets", "isolated_job",
]
for package in ("yt_dlp", "yt_dlp_ejs", "mutagen", "syncedlyrics"):
    data, libs, imports = collect_all(package, include_py_files=False)
    datas.extend(data)
    binaries.extend(libs)
    hiddenimports.extend(imports)

for dist in ("PyQt6", "PyQt6-Qt6", "PyQt6-sip", "python-vlc", "pynput",
             "requests", "PySocks", "syncedlyrics", "mutagen", "yt-dlp", "yt-dlp-ejs"):
    datas += copy_metadata(dist)

a = Analysis(
    [str(root / "код для плеера2.0.py")],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="KeyokoMusic_v2.0",
    console=False,
    upx=False,
    icon=[str(root / "icon.ico")],
)
