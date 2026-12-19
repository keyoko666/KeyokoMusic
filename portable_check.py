"""Offline smoke test for the packaged player. Never opens a real profile."""
import ctypes
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import wave

from PyQt6.QtWidgets import QApplication
from audio_engine import AudioEngine
from common import init_app_fonts
from network_engine import _build_ydl_opts


def check_runtime():
    if not getattr(sys, "frozen", False):
        return 2
    app = QApplication([])
    root = Path(sys._MEIPASS)
    if len(init_app_fonts()) != 15:
        return 3
    for name in ("libvlc.dll", "libvlccore.dll"):
        path = ctypes.create_unicode_buffer(32768)
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetModuleHandleW.restype = ctypes.c_void_p
        handle = kernel.GetModuleHandleW(name)
        kernel.GetModuleFileNameW(ctypes.c_void_p(handle), path, len(path))
        if not handle or Path(path.value) != root / "vlc_runtime" / name:
            return 4
    deno = _build_ydl_opts({})["js_runtimes"]["deno"]["path"]
    result = subprocess.run([deno, "--version"], capture_output=True, timeout=12,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or b"deno " not in result.stdout:
        return 5
    with tempfile.TemporaryDirectory() as folder:
        song = Path(folder) / "Тест.wav"
        with wave.open(str(song), "wb") as stream:
            stream.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
            stream.writeframes(bytes(44100 * 2 * 4))
        engine = AudioEngine(["--aout=dummy"], 0)
        engine.start()
        try:
            engine.reset(1)
            engine.open(str(song))
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                app.processEvents()
                if engine.is_playing() and engine.get_time() > 200:
                    return 0
                time.sleep(.04)
            return 6
        finally:
            engine.shutdown()
            engine.wait()
