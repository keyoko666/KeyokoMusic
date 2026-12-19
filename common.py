# -*- coding: utf-8 -*-
"""common.py — общий фундамент Keyoko Music.

Сюда вынесены пути/ресурсы, константы, подключение шрифтов, мелкие хелперы,
реестр конфига (set_config/get_config) и сетевой «клей» для прокси.
Импортируется первым; не зависит от styles/workers/widgets и главного файла.
"""

from locales import tr
import ctypes
import functools
import inspect
import json
import os
import re
import sys

from pynput import keyboard as pyn_keyboard
from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QFontDatabase


def _prepare_vlc_runtime():
    """Use only the bundled engine in the EXE, or a local VLC for source runs."""
    bundled = getattr(sys, "frozen", False)
    if bundled:
        candidates = [os.path.join(sys._MEIPASS, "vlc_runtime")]
    else:
        candidates = [
            os.environ.get("VLC_DIR", ""),
            *(os.path.join(os.environ[key], "VideoLAN", "VLC")
              for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")
              if os.environ.get(key)),
        ]
    for path in candidates:
        if not path or not os.path.isdir(path):
            continue
        lib = os.path.join(path, "libvlc.dll")
        if not os.path.exists(lib):
            continue
        if bundled:
            plugins = os.path.join(path, "plugins")
            os.environ["VLC_PLUGIN_PATH"] = plugins
            os.environ["PYTHON_VLC_MODULE_PATH"] = plugins
        os.environ["PYTHON_VLC_LIB_PATH"] = lib
        os.environ["PATH"] = path + os.pathsep + os.environ.get("PATH", "")
        try:
            global _vlc_dll_dir
            _vlc_dll_dir = os.add_dll_directory(path)
        except Exception:
            pass
        return
    if bundled:
        raise FileNotFoundError("Bundled libVLC is missing")


_prepare_vlc_runtime()


# --- ПУТИ (корректно работают и внутри собранного .exe) ---
def resource_dir():
    """Папка ресурсов: в .exe это распакованный PyInstaller-каталог _MEIPASS."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def app_dir():
    """Папка рядом с исполняемым файлом — конфиг храним именно там."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def resource_path(*parts):
    return os.path.join(resource_dir(), *parts)


def icon_path(name):
    return resource_path("icons", name)


DOWNLOADS_DIR = os.path.join(app_dir(), "downloads")


def downloads_dir(data=None):
    """Путь из настроек или папка рядом с приложением."""
    if data is None:
        cfg = get_config()
        data = cfg.data if cfg else {}
    path = data.get("downloads_dir")
    if isinstance(path, str) and "\x00" not in path and os.path.isabs(path):
        return os.path.normpath(path)
    return DOWNLOADS_DIR


def detect_soundcloud_profile_url():
    """Ищет профиль SoundCloud в кэше официального приложения (если получится)."""
    packages_dir = os.path.join(os.environ.get("LOCALAPPDATA") or "", "Packages")
    try:
        packages = [name for name in os.listdir(packages_dir)
                    if name.lower().startswith("soundcloud")]
    except OSError:
        return ""
    for package in packages:
        cache_root = os.path.join(packages_dir, package, "AC", "INetCache")
        if not os.path.isdir(cache_root):
            continue
        for root, _dirs, files in os.walk(cache_root):
            for name in files:
                if not (name.startswith("me[") and name.endswith(".json")):
                    continue
                try:
                    with open(os.path.join(root, name), "r", encoding="utf-8") as handle:
                        payload = json.load(handle)
                except (OSError, ValueError):
                    continue
                permalink = str(payload.get("permalink_url") or "").strip()
                if permalink.startswith("https://soundcloud.com/"):
                    return permalink.rstrip("/")
    return ""


# --- КОНФИГУРАЦИЯ / КОНСТАНТЫ ---
CONFIG_FILE = os.path.join(app_dir(), "music_player_config.json")
CONFIG_BAK_FILE = CONFIG_FILE + ".bak"
CONFIG_TMP_FILE = CONFIG_FILE + ".tmp"

APP_NAME = "Keyoko Music"
APP_SUBTITLE = "YouTube · SoundCloud · VK · VLC"

VIDEO_EXT = {'.mp4', '.mkv', '.webm', '.avi', '.mov', '.m4v', '.gif', '.flv', '.ts', '.wmv'}
IMAGE_EXT = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

DEFAULT_HOTKEYS = {
    "play_pause": "space",
    "next": "right",
    "prev": "left",
    "volume_up": "up",
    "volume_down": "down",
}

HOTKEY_TITLES = [
    ("play_pause", "Пауза / Воспроизведение"),
    ("next", "Следующий трек"),
    ("prev", "Предыдущий трек"),
    ("volume_up", "Громкость +"),
    ("volume_down", "Громкость −"),
]

# --- СВОИ ШРИФТЫ (только из папки fonts/, никаких системных) ---
FONT_FILES = [
    ("Manrope-Variable.ttf", "Manrope", "геометрический"),
    ("Exo2-Variable.ttf", "Exo 2", "технологичный"),
    ("NunitoSans-Variable.ttf", "Nunito Sans", "мягкий гротеск"),
    ("Inter-Variable.ttf", "Inter", "минималистичный"),
    ("Onest-Variable.ttf", "Onest", "лаконичный"),
    ("GolosText-Variable.ttf", "Golos Text", "нейтральный"),
    ("Rubik-Variable.ttf", "Rubik", "выразительный"),
    ("Comfortaa-Variable.ttf", "Comfortaa", "округлый"),
    ("Montserrat-Variable.ttf", "Montserrat", "современный"),
    ("JetBrainsMono-Variable.ttf", "JetBrains Mono", "футуристичный моноширинный"),
    ("YesevaOne-Regular.ttf", "Yeseva One", "кириллическая готика / антиква"),
    ("Forum-Regular.ttf", "Forum", "мрачная классика, антиква"),
    ("PirataOne-Regular.ttf", "Pirata One", "готический / пиратский"),
    ("PressStart2P-Regular.ttf", "Press Start 2P", "пиксельное ретро"),
    ("MarckScript-Regular.ttf", "Marck Script", "рукописный / каллиграфия"),
]
DEFAULT_FONT = "Montserrat"
APP_FONTS = []  # заполняется в init_app_fonts()


def init_app_fonts():
    """Подключает шрифты из fonts/ через addApplicationFont и возвращает семейства."""
    global APP_FONTS
    if APP_FONTS:
        return APP_FONTS
    loaded = []
    for filename, expected, _label in FONT_FILES:
        path = resource_path("fonts", filename)
        if not os.path.exists(path):
            continue
        try:
            font_id = QFontDatabase.addApplicationFont(path)
        except Exception:
            continue
        if font_id < 0:
            continue
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            family = families[0]
            if family == "Nunito Sans Normal":
                from PyQt6.QtGui import QFont
                QFont.insertSubstitution(expected, family)
                family = expected
            if family not in loaded:
                loaded.append(family)
    APP_FONTS = loaded or [DEFAULT_FONT]
    return APP_FONTS


def font_label(family):
    for _filename, name, label in FONT_FILES:
        if name == family:
            return tr("{} — {}", name, tr(label))
    return family


# --- РЕЕСТР КОНФИГА (создаётся в главном файле, здесь только ссылка) ---
_config = None


def set_config(cfg):
    global _config
    _config = cfg


def get_config():
    return _config


# --- СЕТЕВЫЕ НАСТРОЙКИ (прокси для обложек и VLC) ---
def get_proxy_url():
    """Прокси из конфига; пустая строка — работать без прокси."""
    try:
        return str(get_config().data.get("proxy") or "").strip()
    except Exception:
        return ""


def requests_proxies():
    """Словарь прокси для requests или None."""
    proxy = get_proxy_url()
    if not proxy:
        return None
    return {"http": proxy, "https": proxy}


def vlc_proxy_args():
    """Аргументы VLC для работы через прокси (socks5 или http)."""
    proxy = get_proxy_url()
    if not proxy:
        return []
    if proxy.lower().startswith("socks"):
        return [f"--socks={proxy}"]
    return [f"--http-proxy={proxy}"]


def call_network_with_proxy(func, *args, **kwargs):
    """Передаёт proxy из конфига в функции network_engine."""
    proxy = get_proxy_url()
    try:
        params = inspect.signature(func).parameters
        if "proxy" in params or any(
            par.kind == inspect.Parameter.VAR_KEYWORD for par in params.values()
        ):
            kwargs.setdefault("proxy", proxy)
    except (TypeError, ValueError):
        pass
    return func(*args, **kwargs)


# --- КЛЮЧЕВЫЕ СЛОВА / МЕЛКИЕ ХЕЛПЕРЫ ---
KEY_LABELS = {
    "space": "Пробел",
    "right": "→",
    "left": "←",
    "up": "↑",
    "down": "↓",
    "esc": "Esc",
    "enter": "Enter",
    "tab": "Tab",
    "delete": "Delete",
    "backspace": "Backspace",
    "home": "Home",
    "end": "End",
    "page_up": "Page Up",
    "page_down": "Page Down",
    "insert": "Insert",
    "media_play_pause": "Медиа: play / pause",
    "media_next": "Медиа: следующий",
    "media_previous": "Медиа: предыдущий",
    "media_volume_up": "Медиа: громкость +",
    "media_volume_down": "Медиа: громкость −",
    "media_stop": "Медиа: стоп",
}


def safe_paint(func):
    """Qt аварийно завершает процесс при исключении внутри paintEvent — глушим их."""

    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        try:
            return func(self, *args, **kwargs)
        except Exception:
            return None

    return wrapper


def fmt_time(ms):
    """Миллисекунды -> 01:24 / 1:02:03."""
    try:
        ms = int(ms)
    except (TypeError, ValueError):
        ms = 0
    if ms < 0:
        ms = 0
    total = ms // 1000
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def yt_video_id(url):
    """Достаёт id видео YouTube из ссылки любого вида."""
    if not url or not isinstance(url, str):
        return ""
    m = re.search(r"(?:v=|/vi/|/embed/|youtu\.be/|/shorts/|/v/)([A-Za-z0-9_-]{11})", url)
    return m.group(1) if m else ""


def detect_url_source(url, default="youtube"):
    if isinstance(url, str):
        low = url.lower()
        if "soundcloud.com" in low:
            return "soundcloud"
        if "vk.ru/" in low or "vk.com/" in low:
            return "vk"
        if is_local_path(url):
            return "local"
    return default or "youtube"


def is_local_path(url):
    """True, если url — локальный файл или путь к нему, а не адрес в интернете."""
    if not isinstance(url, str):
        return False
    u = url.strip()
    if not u:
        return False
    low = u.lower()
    if low.startswith(("http://", "https://", "rtmp://", "rtsp://", "mms://")):
        return False
    if low.startswith("file://"):
        return True
    if re.match(r"^[A-Za-z]:[\\/]", u):
        return True
    if u.startswith(("\\\\", "/")):
        return True
    return bool(os.path.splitext(u)[1])


def _source_label(source):
    if source == "soundcloud":
        return "SoundCloud"
    if source == "vk":
        return tr("VK Музыка")
    if source == "multi":
        return tr("Все площадки")
    if source == "local":
        return tr("Локальный файл")
    return "YouTube"


def key_display(name):
    """Человекочитаемое имя клавиши."""
    if not name:
        return "—"
    low = str(name).lower()
    if low in KEY_LABELS:
        return tr(KEY_LABELS[low])
    if len(low) == 1:
        return low.upper()
    return low.replace("_", " ").title()


def pynput_key_to_name(key):
    """pynput-клавиша -> нормализованное имя вида 'space' / 'right' / 'a'."""
    try:
        if isinstance(key, pyn_keyboard.Key):
            return key.name
        char = getattr(key, "char", None)
        if char:
            return char.lower()
    except Exception:
        pass
    return ""


def qt_key_to_name(event):
    """Qt-событие клавиши -> то же нормализованное имя."""
    key = event.key()
    table = {
        Qt.Key.Key_Space: "space",
        Qt.Key.Key_Left: "left",
        Qt.Key.Key_Right: "right",
        Qt.Key.Key_Up: "up",
        Qt.Key.Key_Down: "down",
        Qt.Key.Key_Escape: "esc",
        Qt.Key.Key_Return: "enter",
        Qt.Key.Key_Enter: "enter",
        Qt.Key.Key_Tab: "tab",
        Qt.Key.Key_Delete: "delete",
        Qt.Key.Key_Backspace: "backspace",
        Qt.Key.Key_Home: "home",
        Qt.Key.Key_End: "end",
        Qt.Key.Key_PageUp: "page_up",
        Qt.Key.Key_PageDown: "page_down",
        Qt.Key.Key_Insert: "insert",
        Qt.Key.Key_MediaPlay: "media_play_pause",
        Qt.Key.Key_MediaTogglePlayPause: "media_play_pause",
        Qt.Key.Key_MediaPause: "media_play_pause",
        Qt.Key.Key_MediaNext: "media_next",
        Qt.Key.Key_MediaPrevious: "media_previous",
        Qt.Key.Key_MediaStop: "media_stop",
        Qt.Key.Key_VolumeUp: "media_volume_up",
        Qt.Key.Key_VolumeDown: "media_volume_down",
    }
    if key in table:
        return table[key]
    text = event.text()
    if text and text.strip():
        return text.strip().lower()
    return ""


def star_rect_for(row_rect):
    """Зона клика по звёздочке в строке поиска."""
    r = QRect(row_rect)
    return QRect(r.right() - 48, r.center().y() - 17, 36, 34)


def close_rect_for(row_rect):
    """Зона клика по крестику удаления в строке плейлиста."""
    r = QRect(row_rect)
    return QRect(r.right() - 42, r.center().y() - 14, 30, 28)


def enable_windows_chrome(window):
    """Тёмный заголовок/скругления окна на Windows (аккуратно, без падений)."""
    try:
        hwnd = ctypes.windll.user32.GetParent(int(window.winId())) or int(window.winId())
        dwm = ctypes.windll.dwmapi
        dark = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        corner = ctypes.c_int(2)
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner))
    except Exception:
        pass


# --- ХЕЛПЕРЫ РАБОТЫ С РЕЗУЛЬТАТАМИ ПОИСКА ---
def search_entry_url(entry, source):
    """Return a real page URL from a search result entry."""
    preferred = ("webpage_url", "original_url", "permalink_url", "url")
    for key in preferred:
        value = entry.get(key)
        if isinstance(value, str) and value.startswith(("https://", "http://")):
            return value
    video_id = entry.get("id")
    if (source == "youtube" and isinstance(video_id, str)
            and re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id)):
        return f"https://www.youtube.com/watch?v={video_id}"
    return ""


def _format_entry_duration(entry):
    dur = entry.get("duration_string") or ""
    if not dur and entry.get("duration") is not None:
        raw_dur = entry.get("duration")
        if isinstance(raw_dur, (int, float)):
            try:
                dur = fmt_time(float(raw_dur) * 1000)
            except (TypeError, ValueError):
                dur = ""
        else:
            dur = str(raw_dur)
    return dur


def starred_tracks():
    cfg = get_config()
    return list(cfg.data.get("favorites", [])) if cfg else []


def _downloaded_archive_ids():
    """ID треков, отмеченных в .soundcloud_downloads.txt (архив yt-dlp)."""
    ids = set()
    try:
        archive = os.path.join(downloads_dir(), ".soundcloud_downloads.txt")
        with open(archive, "r", encoding="utf-8") as handle:
            for line in handle:
                parts = line.split()
                if len(parts) == 2 and parts[1].isdigit():
                    ids.add(parts[1])
    except OSError:
        pass
    return ids


def track_ids_from(url="", title=""):
    """Числовые ID трека из ссылки и/или названия.

    Понимает api.soundcloud.com/tracks/<id>, tracks%2F<id>, soundcloud:<id>
    и пометку [1322389168] в квадратных скобках — ту же, что yt-dlp
    ставит в имена скачанных файлов.
    """
    ids = []
    seen = set()

    def _add(value):
        if value and value not in seen:
            seen.add(value)
            ids.append(value)

    for text in (url or "", title or ""):
        if not isinstance(text, str):
            continue
        for m in re.finditer(r"tracks(?:/|%2F)(\d{3,})", text, re.IGNORECASE):
            _add(m.group(1))
        for m in re.finditer(r"soundcloud[:=](\d{3,})", text, re.IGNORECASE):
            _add(m.group(1))
        for m in re.finditer(r"\[(\d{5,})\]", text):
            _add(m.group(1))
    return ids


def song_key(track):
    """Match the same recording across providers and common upload titles."""
    title = str(track.get("title") or "").casefold()
    title = re.sub(r"[\[(]?\s*(?:official\s+)?(?:music video|video|audio|lyrics|клип|текст песни)\s*[\])]?$", "", title)
    artist = re.sub(r"(?i)(?:\s*-\s*topic|vevo| official)$", "", str(track.get("uploader") or "")).casefold()
    norm = lambda value: re.sub(r"[\W_]+", "", value)
    name, by = norm(title), norm(artist)
    if re.search(r"\s[-–—]\s", title) or name.startswith(by):
        return name
    return by + name


def track_title_key(title=""):
    """Ключ кэша обложек по очищенному названию трека."""
    return re.sub(r"\s+", " ", str(title or "").casefold()).strip()


def local_file_duration_sec(path):
    """Длительность локального аудиофайла из его метаданных (без сети)."""
    try:
        from mutagen import File as MutagenFile
        mf = MutagenFile(path)
        info = getattr(mf, "info", None) if mf is not None else None
        if info is not None:
            try:
                dur = float(getattr(info, "length", 0) or 0)
                if dur > 0:
                    return int(round(dur))
            except (TypeError, ValueError):
                pass
            bitrate = getattr(info, "bitrate", 0) or 0
            if bitrate > 0:
                try:
                    size = os.path.getsize(path)
                except OSError:
                    size = 0
                if size > 0:
                    # fMP4 без длительности в метаданных: оцениваем по битрейту.
                    return int(round(size * 8.0 / bitrate))
    except Exception:
        pass
    return 0


def find_downloaded_track(url, provider_id="", root=None):
    """Только подтверждённые копии в папке загрузок, независимо от звезды."""
    from library_store import exact_copy, identity
    cfg = get_config()
    copies = cfg.data.get("downloads", {}) if cfg else {}
    key = identity(url)
    if not provider_id and key.startswith("sc-url:") and key not in copies:
        provider_id = next((t["id"] for t in starred_tracks()
                            if t.get("id") and identity(t["url"]) == key), "")
    return exact_copy(root or downloads_dir(), url, copies, provider_id)


def find_local_track(title="", url="", uploader="", provider_id=""):
    from library_store import local_path, identity
    path = find_downloaded_track(url, provider_id)
    if path or not is_local_path(url):
        return path
    # Обычный локальный оригинал вне папки загрузок может быть коротким.
    path = local_path(str(url).strip())
    if os.path.dirname(identity(path)) != identity(downloads_dir()) and os.path.isfile(path):
        return path
    return ""



__all__ = [
    "app_dir", "resource_dir", "resource_path", "icon_path",
    "DOWNLOADS_DIR", "downloads_dir", "detect_soundcloud_profile_url",
    "CONFIG_FILE", "CONFIG_BAK_FILE", "CONFIG_TMP_FILE",
    "APP_NAME", "APP_SUBTITLE", "VIDEO_EXT", "IMAGE_EXT",
    "USER_AGENT", "DEFAULT_HOTKEYS", "HOTKEY_TITLES",
    "FONT_FILES", "DEFAULT_FONT", "APP_FONTS", "init_app_fonts", "font_label",
    "set_config", "get_config",
    "get_proxy_url", "requests_proxies", "vlc_proxy_args", "call_network_with_proxy",
    "KEY_LABELS", "safe_paint", "fmt_time", "yt_video_id",
    "detect_url_source", "is_local_path", "_source_label", "key_display",
    "pynput_key_to_name", "qt_key_to_name", "star_rect_for", "close_rect_for",
    "enable_windows_chrome", "search_entry_url", "_format_entry_duration",
    "starred_tracks", "find_local_track", "track_ids_from", "track_title_key", "song_key",
    "local_file_duration_sec",
]
