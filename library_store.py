"""Persistent favourites, exact offline identities and recoverable settings."""
from locales import tr
import ctypes
import base64
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from urllib.request import url2pathname

log = logging.getLogger("keyoko.storage")
AUDIO = {".m4a",".mp3",".flac",".wav",".ogg",".opus",".aac",".wma",
         ".webm",".mp4",".mkv",".m4v",".avi",".mov"}
ARCHIVE = ".soundcloud_downloads.txt"


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     delete=False) as f:
        try:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            Path(f.name).unlink(missing_ok=True)
            raise
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def valid_config(data):
    return (isinstance(data, dict) and isinstance(data.get("playlists"), dict)
            and all(isinstance(rows, list) and all(
                isinstance(t, dict) and isinstance(t.get("url"), str)
                and t["url"].strip() for t in rows)
                for rows in data["playlists"].values())
            and ("favorites" not in data or isinstance(data["favorites"], list)
                 and all(isinstance(t, dict) and isinstance(t.get("url"), str)
                         and t["url"] for t in data["favorites"])))


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _protect(raw, decrypt=False):
    source = ctypes.create_string_buffer(raw)
    src = _Blob(len(raw), ctypes.addressof(source))
    result = _Blob()
    crypt = ctypes.windll.crypt32
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not operation(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError(tr("Не удалось обработать защищённые настройки Windows"))
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


def secrets_for_disk(data, previous=None):
    result = dict(data)
    for name in ("vk_token", "proxy"):
        if name not in result or not result[name] or not isinstance(result[name], str):
            continue
        value = result[name]
        if value.startswith("dpapi:"):
            continue
        old = (previous or {}).get(name)
        if isinstance(old, str) and old.startswith("dpapi:"):
            try:
                if secrets_for_ui({name:old})[name] == value:
                    result[name] = old
                    continue
            except (OSError, ValueError):
                pass
        result[name] = "dpapi:" + base64.b64encode(_protect(value.encode())).decode()
    return result


def secrets_for_ui(data):
    result = dict(data)
    for name in ("vk_token", "proxy"):
        value = result.get(name)
        if isinstance(value, str) and value.startswith("dpapi:"):
            result[name] = _protect(base64.b64decode(value[6:]), True).decode()
    return result


def save_config(path, data):
    if not valid_config(data):
        raise ValueError(tr("Повреждена структура библиотеки"))
    path = Path(path)
    try:
        last = path.read_text(encoding="utf-8-sig")
        old = json.loads(last)
    except (FileNotFoundError, ValueError):
        old = None
    data = secrets_for_disk(data, old if valid_config(old) else None)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    if valid_config(old):
        last = json.dumps(secrets_for_disk(old), ensure_ascii=False, indent=2)
        if old == data:
            return
        if any(old.get(k) != data.get(k) for k in ("playlists", "favorites")):
            atomic_write(str(path)+".library.bak", last)
        atomic_write(str(path)+".bak", last)
    atomic_write(path, payload)


def migrate(data):
    lists = data["playlists"]
    # Старые версии представляли избранное объединением плейлистов.
    if "favorites" not in data:
        unique = {}
        for rows in lists.values():
            for t in rows:
                unique.setdefault(identity(t["url"]), t.copy())
        data["favorites"] = list(unique.values())
    for rows in [*lists.values(), data["favorites"]]:
        for t in rows:
            for k in ("title", "uploader", "source", "thumbnail", "duration", "id"):
                if k in t and not isinstance(t[k], str):
                    t[k] = str(t[k] or "")
    if not isinstance(data.get("downloads"), dict):
        data["downloads"] = {}
    if not isinstance(data.get("playlist_covers"), dict):
        data["playlist_covers"] = {}


def local_path(url):
    return url2pathname(url[7:]) if url.lower().startswith("file://") else url


def identity(url):
    url = str(url or "").strip()
    if not url.lower().startswith(("https://", "http://")):
        return os.path.normcase(os.path.abspath(local_path(url))) if url else ""
    try:
        p = urlsplit(url)
        host = (p.hostname or "").removeprefix("www.").removeprefix("m.")
    except ValueError:
        return url
    if host in ("vk.ru", "vk.com"):
        m = re.match(r"/audio(-?\d+_\d+)(?:_|$)", p.path)
        if m:
            return "vk:"+m[1]
    if host in ("youtube.com","music.youtube.com","youtu.be"):
        vid = (parse_qs(p.query).get("v") or [p.path.split("/")[-1]])[0]
        if re.fullmatch(r"[\w-]{11}", vid):
            return "youtube:"+vid
    if host in ("soundcloud.com","api.soundcloud.com","api-v2.soundcloud.com"):
        m = re.fullmatch(r"/tracks/(\d+)/?", p.path)
        if m:
            return "soundcloud:"+m[1]
        if host == "soundcloud.com":
            return "sc-url:"+p.path.rstrip("/")
    return url


def archived(root):
    try:
        return {tuple(s.split()) for s in (Path(root)/ARCHIVE).read_text(
            encoding="utf-8-sig").splitlines() if len(s.split()) == 2}
    except (OSError, ValueError):
        return set()


def valid_audio_file(path):
    """Минимальный размер готовой копии, включая найденные в старом архиве."""
    try:
        return os.path.isfile(path) and os.path.getsize(path) > 50 * 1024
    except (OSError, TypeError, ValueError):
        return False


def safe_file(root, path):
    if not path:
        return None
    root, p = Path(root), Path(path)
    try:
        if (not p.is_absolute() or p.suffix.lower() not in AUDIO or
                p.parent != root or p.is_symlink() or not valid_audio_file(p)
                or p.resolve().parent != root.resolve() or ":" in p.name):
            return None
        return p
    except (OSError, ValueError, RuntimeError):
        return None


def fingerprint(root, path):
    p = safe_file(root, path)
    if p:
        try:
            st = p.stat()
        except OSError:
            return None
        return dict(path=str(p), size=st.st_size, modified=st.st_mtime_ns,
                    inode=st.st_ino)


def exact_copy(root, url, downloads, provider_id=""):
    """Никогда не использовать название для выбора файла."""
    key = identity(url)
    entry = downloads.get(key)
    if isinstance(entry, dict) and entry.get("path"):
        path = entry["path"]
        if isinstance(path, str) and valid_audio_file(path):
            # Не присваивать и не удалять файл, подменённый вручную.
            return path if fingerprint(root, path) == entry else ""
    if key.startswith("sc-url:") and str(provider_id).isdigit():
        key = "soundcloud:"+str(provider_id)
    if key.startswith(("soundcloud:", "youtube:", "vk:")):
        provider, tid = key.split(":", 1)
        if (provider, tid) not in archived(root):
            return ""
        try:
            matches = [p for p in Path(root).iterdir()
                       if p.stem.endswith("["+tid+"]") and safe_file(root, p)]
            return str(matches[0]) if len(matches) == 1 else ""
        except OSError:
            return ""
    if not url.lower().startswith(("http://","https://")):
        p = safe_file(root, local_path(url))
        if p:
            return str(p)
    return ""


def remove_copy(root, url, downloads, remaining, provider_id=""):
    path = exact_copy(root, url, downloads, provider_id)
    # Выбор папки не даёт плееру права удалять локальные оригиналы.
    if path and identity(path) == identity(url):
        return False
    if not path:
        return False
    for t in remaining:
        other = exact_copy(root, t["url"], downloads, t.get("id",""))
        if other and Path(other) == Path(path):
            return False
    p = safe_file(root, path)
    if not p:
        return False
    p.unlink()
    return True
