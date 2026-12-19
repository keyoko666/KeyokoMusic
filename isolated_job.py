"""Cancellable boundary for blocking third-party clients. JSON via pipes only."""
from locales import tr, language, set_language
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

_slots = threading.BoundedSemaphore(4)
_playback = threading.BoundedSemaphore(1)


class Cancelled(Exception):
    pass


def run_job(name, args, options=None, *, token="", cancel=lambda: False, timeout=16):
    limit = time.monotonic() + timeout
    slot = _playback if name == "get_stream_url" else _slots

    def check():
        if cancel():
            raise Cancelled()
        if time.monotonic() >= limit:
            raise TimeoutError(tr("Превышено время ожидания ответа"))

    check()
    while not slot.acquire(timeout=.08):
        check()
    try:
        check()
        cmd = ([sys.executable, "--keyoko-job"] if getattr(sys, "frozen", False)
               else [sys.executable, "-B", str(Path(__file__).resolve())])
        data = json.dumps([name, args, options or {}, token, language()]).encode()
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            try:
                while True:
                    check()
                    try:
                        raw, _ = proc.communicate(data, timeout=.12)
                        break
                    except subprocess.TimeoutExpired:
                        data = None
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
        if proc.returncode:
            raise RuntimeError(tr("Сетевой процесс завершился с ошибкой"))
        ok, result = json.loads(raw)
        if not ok:
            raise RuntimeError(result)
        return result
    finally:
        slot.release()


def main():
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    try:
        name, args, options, token, *locale = json.load(sys.stdin.buffer)
        set_language(locale[0] if locale else "ru")
        if name == "lyrics":
            from syncedlyrics import search
            value = search(*args, **options)
        else:
            import network_engine as net
            net.set_vk_token(token)
            operations = {"search_tracks": net.search_tracks, "get_stream_url": net.get_stream_url,
                          "download_audio": net.download_audio, "get_mix_tracks": net.get_mix_tracks}
            value = operations[name](*args, **options)
            # Signed CDN URLs travel only over the private job pipe.
            if isinstance(value, list):
                for row in value:
                    if isinstance(row, dict) and row.get("source") == "vk":
                        ids = net.vk_ids(row.get("url"))
                        if ids and (stream := net._vk_cached_stream(*ids)):
                            row["_vk_direct"] = stream["stream_url"]
            if not value and net.get_last_vk_error():
                raise RuntimeError(net.get_last_vk_error())
        reply = [True, value]
    except Exception as exc:
        reply = [False, str(exc)[:400] or type(exc).__name__]
    output.write(json.dumps(reply).encode())
    output.flush()


if __name__ == "__main__":
    main()
