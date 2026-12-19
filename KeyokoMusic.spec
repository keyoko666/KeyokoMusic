# -*- mode: python ; coding: utf-8 -*-
import os
import struct
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, copy_metadata

root = Path(SPECPATH)
datas = [(str(root / name), name) for name in ("icons", "fonts")]
datas += [(str(root / name), ".") for name in ("icon.ico", "icon_rei_v2.ico", "LICENSE")]
# Keep the signed DLLs and VLC's plugin subdirectories intact. Do not copy
# the desktop player, its user interface, or the machine-specific plugins.dat.
if struct.calcsize("P") != 8:
    raise SystemExit("Build with 64-bit Python")
vlc_root = Path(os.environ["VLC_DIR"]) if os.environ.get("VLC_DIR") else (
    Path(os.environ["ProgramFiles"]) / "VideoLAN" / "VLC")
for name in ("libvlc.dll", "libvlccore.dll", "COPYING.txt", "AUTHORS.txt"):
    datas.append((str(vlc_root / name), "vlc_runtime"))
for dll in sorted((vlc_root / "plugins").glob("*/*_plugin.dll")):
    if dll.parent.name != "gui":
        datas.append((str(dll), "vlc_runtime/plugins/" + dll.parent.name))
for name in ("codec/libavcodec_plugin.dll", "access/libhttp_plugin.dll",
             "audio_output/libadummy_plugin.dll"):
    if not (vlc_root / "plugins" / name).is_file():
        raise SystemExit(f"Missing VLC plugin: {name}")
deno = Path(os.environ.get("DENO_DIR") or root / "build" / "deno")
for name in ("deno.exe", "LICENSE.md"):
    datas.append((str(deno / name), "deno"))
datas.append((str(root / "THIRD_PARTY.md"), "."))
binaries = []
hiddenimports = [
    "pynput.keyboard._win32", "pynput.mouse._win32", "socks", "vlc",
    "PyQt6.QtCore", "PyQt6.QtGui", "PyQt6.QtWidgets", "isolated_job",
]
for package in ("ytmusicapi", "yt_dlp", "yt_dlp_ejs", "mutagen", "syncedlyrics"):
    data, libs, imports = collect_all(package, include_py_files=False)
    datas.extend(data)
    binaries.extend(libs)
    hiddenimports.extend(imports)

for dist in ("ytmusicapi", "PyQt6", "PyQt6-Qt6", "PyQt6-sip", "python-vlc", "pynput",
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
    name="KeyokoMusic_v2.1",
    console=False,
    upx=False,
    icon=[str(root / "icon.ico")],
)
