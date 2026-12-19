# -*- coding: utf-8 -*-
"""workers.py — фоновые потоки и анализ «Моей волны» Keyoko Music.

Содержит функции настроений/волны (MOODS, detect_mood, analyze_history,
build_wave_queries и т.д.) и все QThread-воркеры: поиск, потоки, обложки,
скачивание, инфо по ссылке, миксы и волну. Доступ к конфигу идёт только
через common (call_network_with_proxy / get_config), чтобы не было циклов.
"""

from locales import tr
import logging
import os
import random
from pathlib import Path
import re
import time
from tempfile import NamedTemporaryFile
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from network_engine import (download_audio, get_last_vk_error, get_mix_tracks,
                            get_stream_url, search_tracks)

from common import (song_key, USER_AGENT, _format_entry_duration,
                    detect_url_source, is_local_path, requests_proxies,
                    search_entry_url, yt_video_id)

from PyQt6.QtCore import QObject, QThread, Qt, pyqtSignal
from common import (get_config, get_proxy_url, find_local_track, local_file_duration_sec,
                    find_downloaded_track)
from isolated_job import run_job
from library_store import AUDIO, fingerprint, identity, local_path, valid_audio_file


def network_call(func, *args, **kwargs):
    thread = QThread.currentThread()
    cancel = kwargs.pop("cancel", thread.isInterruptionRequested)
    timeout = kwargs.pop("timeout", 20)
    kwargs.setdefault("proxy", get_proxy_url())
    import network_engine as net
    if func is get_stream_url and args and ("vk.ru/" in args[0] or "vk.com/" in args[0]):
        # Consume once so a failed playback retries through a fresh resolver.
        cached = net.take_vk_stream(args[0])
        if cached:
            return cached
    result = run_job(func.__name__, args, kwargs, token=get_config().data.get("vk_token", ""),
                   timeout=timeout, cancel=cancel)
    if isinstance(result, list):
        for row in result:
            if isinstance(row, dict) and (direct := row.pop("_vk_direct", None)):
                ids = net.vk_ids(row.get("url"))
                if ids:
                    net._vk_cache_stream(*ids, direct, row)
    return result


from catalog import priority, details

ALL_SOURCES = ("youtube", "soundcloud", "vk")


def interleave_by_source(tracks):
    """Чередует треки по площадкам: 1-й YouTube, 1-й SoundCloud, 1-й VK и т.д."""
    buckets = {"youtube": [], "soundcloud": [], "vk": []}
    for track in tracks or []:
        if not isinstance(track, dict):
            continue
        src = track.get("source") or "youtube"
        if src not in buckets:
            src = "youtube"
        buckets[src].append(track)
    result = []
    index = 0
    while True:
        added = False
        for src in ALL_SOURCES:
            bucket = buckets[src]
            if index < len(bucket):
                result.append(bucket[index])
                added = True
        if not added:
            break
        index += 1
    return result


# --- «МОЯ ВОЛНА»: настроения, анализ истории, авто-миксы ---
MOODS = {
    "any": {
        "label": "Любое",
        "tags": ["new music official audio", "popular song lyrics",
                 "хиты музыки песня", "indie pop song official audio"],
        "sc_tags": ["electronic indie track", "hip hop beat",
                    "pop single", "alternative rock"],
        "vk_tags": ["новинки музыки", "популярная музыка", "инди", "хиты"],
    },
    "sad": {
        "label": "Грустное",
        "tags": ["sad song official audio", "грустная песня",
                 "melancholy indie song", "лирическая песня"],
        "sc_tags": ["sad rap", "emo trap", "sad indie", "грустный рэп"],
        "vk_tags": ["грустная музыка", "лирика", "грустный рэп", "меланхолия"],
    },
    "happy": {
        "label": "Весёлое",
        "tags": ["upbeat pop song official audio", "весёлая песня",
                 "feel good dance track", "энергичный поп трек"],
        "sc_tags": ["upbeat electronic", "dance pop",
                    "funk house", "весёлый поп"],
        "vk_tags": ["танцевальная музыка", "веселые песни", "поп музыка", "лето"],
    },
    "energy": {
        "label": "Энергичное",
        "tags": ["phonk track", "rock workout song official audio",
                 "драйв трек", "electronic bass track"],
        "sc_tags": ["phonk", "hardstyle", "drum and bass", "trap banger"],
        "vk_tags": ["фонк", "рок", "драйв музыка", "рэп энергия"],
    },
    "chill": {
        "label": "Чилл",
        "tags": ["lofi beat track", "chillhop single",
                 "ночной чилл трек", "dreamy ambient track"],
        "sc_tags": ["lofi chill", "ambient chill", "chillwave", "cloud rap chill"],
        "vk_tags": ["чиллаут", "ночная музыка", "lofi", "спокойная музыка"],
    },
}

WAVE_GENRES = {
    "": "Все", "rock metal": "Рок / Метал", "phonk electronic": "Фонк / Электроника",
    "rap hip hop": "Рэп / Хип-хоп", "pop": "Поп", "indie alternative": "Инди / Альтернатива",
    "lofi chill": "Lo-Fi / Чилл",
}
WAVE_MIN_DURATION = 45
WAVE_MAX_DURATION = 600

_WAVE_BAD_TITLE_RE = re.compile(
    r"(?:\b\d+\s*(?:h|hr|hrs|hour|hours|ч|час|часа|часов)\b"
    r"|24\s*/\s*7|live\s*stream|livestream|прямой\s*эфир"
    r"|full\s*album|полный\s*альбом|megamix|мегамикс"
    r"|compilation|сборник|подборка|non[\s-]?stop|нон[\s-]?стоп"
    r"|podcast|подкаст|audiobook|аудиокнига|interview|интервью)",
    re.IGNORECASE,
)


def is_valid_wave_track(entry):
    """Отсеивает плейлисты, стримы и многочасовые видео."""
    if not isinstance(entry, dict):
        return False
    url = str(entry.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return False
    low_url = url.lower()
    if any(bad in low_url for bad in ("/sets/", "/playlist", "/channel/", "/user/")):
        return False

    title = str(entry.get("title") or "").strip()
    if not title or _WAVE_BAD_TITLE_RE.search(title):
        return False

    if entry.get("is_live"):
        return False
    try:
        return WAVE_MIN_DURATION <= float(entry.get("duration") or 0) <= WAVE_MAX_DURATION
    except (ValueError, TypeError):
        return False


def wave_seeds(entries, mood="any", source="youtube", limit=5):
    """Подбирает seed-ссылки из истории и плейлистов под текущий источник и настроение."""
    matched = []
    fallback = []
    seen = set()
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        if not url or url in seen:
            continue
        entry_source = detect_url_source(url, entry.get("source", "youtube"))
        if source != "multi" and entry_source != source:
            continue
        # A seed is a search hint, not a playable result. History has no duration.
        if not url.startswith(("https://", "http://")) or _WAVE_BAD_TITLE_RE.search(str(entry.get("title", ""))):
            continue
        seen.add(url)
        text = f"{entry.get('title') or ''} {entry.get('uploader') or ''}"
        if mood != "any" and detect_mood(text) == mood:
            matched.append(url)
        else:
            fallback.append(url)
    return (matched + fallback)[:limit]
MOOD_ORDER = ["any", "sad", "happy", "energy", "chill"]

MIX_SPECS = [
    ("Грустный вайб", "sad", ""),
    ("Ночной чилл", "chill", ""),
    ("Драйв", "energy", ""),
    ("Похожее на твои треки", None, ""),
]

MOOD_KEYWORDS = {
    "sad": ["sad", "груст", "печал", "слез", "слёз", "tears", "cry", "alone", "один",
            "боль", "pain", "потер", "lost", "miss", "скуч", "depress", "меланх",
            "melanch", "тоск", "прощ", "goodbye", "farewell", "холод"],
    "happy": ["happy", "весел", "радост", "dance", "party", "sun", "smile", "улыб",
              "love", "любов", "celebrat", "праздн", "upbeat", "fun", "лето", "summer"],
    "energy": ["phonk", "hard", "bass", "energy", "drive", "драйв", "speed", "рэп",
               "trap", "rap", "rock", "рок", "metal", "метал", "power", "gym",
               "workout", "nightcore", "battle", "энерг", "мощ", "phonk"],
    "chill": ["chill", "lofi", "lo-fi", "ambient", "calm", "спокой", "relax", "ноч",
              "night", "sleep", "сон", "dream", "jazz", "джаз", "acoustic", "акустик",
              "rain", "дожд", "волна", "wave", "дыш"],
}

MOOD_STRONG = {
    "sad": ["sad", "груст", "печал", "tears", "слез", "слёз", "depress", "меланх",
            "melanch", "боль", "тоск", "прощ"],
    "happy": ["happy", "весел", "радост", "upbeat", "праздн", "smile", "улыб"],
    "energy": ["phonk", "hard bass", "драйв", "metal", "метал", "nightcore", "trap"],
    "chill": ["lofi", "lo-fi", "chill", "ambient", "calm", "спокой", "relax"],
}

STOPWORDS = {
    "official", "video", "lyrics", "lyric", "feat", "ft", "hd", "hq", "audio",
    "music", "song", "songs", "the", "and", "for", "with", "mix", "remix",
    "version", "live", "edit", "extended", "radio", "new", "full", "album",
    "track", "premiere", "visualizer", "topic", "vevo", "prod", "prodby",
    "клип", "песня", "музыка", "видео", "слова", "премьера", "минус",
}


def detect_mood(text):
    """Определяет настроение трека по названию и исполнителю."""
    low = (text or "").lower()
    if not low:
        return None
    scores = {mood: 0 for mood in MOOD_KEYWORDS}
    for mood, words in MOOD_KEYWORDS.items():
        for word in words:
            if word in low:
                scores[mood] += 1
    for mood, words in MOOD_STRONG.items():
        for word in words:
            if word in low:
                scores[mood] += 3
    best = max(scores, key=lambda key: scores[key])
    return best if scores[best] > 0 else None


def clean_artist(name):
    """Убирает из исполнителя служебные хвосты вроде «- Topic» или «VEVO»."""
    if not name:
        return ""
    text = name.lower()
    for junk in ("- topic", "topic", "vevo", "official", "music", "records",
                 "channel", "видео", "клипы", "канал", "музыка", "label"):
        text = text.replace(junk, " ")
    text = re.sub(r"[^\w &]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def analyze_history(entries, limit=150):
    """Профиль вкусов: частые исполнители, ключевые слова и настроения."""
    artists = {}
    keywords = {}
    moods = {mood: 0 for mood in MOOD_KEYWORDS}
    for entry in (entries or [])[:limit]:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "")
        uploader = str(entry.get("uploader") or "")
        mood = detect_mood(title + " " + uploader)
        if mood:
            moods[mood] += 1
        artist = clean_artist(title.split(" - ", 1)[0] if " - " in title else uploader)
        if artist:
            artists[artist] = artists.get(artist, 0) + 1
        for word in re.findall(r"[0-9a-zа-яё]{3,}", title.lower()):
            if word in STOPWORDS:
                continue
            keywords[word] = keywords.get(word, 0) + 1

    top_artists = [name for name, _ in sorted(artists.items(), key=lambda kv: -kv[1])][:5]
    top_keywords = [word for word, _ in sorted(keywords.items(), key=lambda kv: -kv[1])][:8]
    return {"artists": top_artists, "keywords": top_keywords, "moods": moods}


def _tags_for_source(mood_info, source):
    if source == "soundcloud":
        return mood_info["sc_tags"]
    if source == "vk":
        return mood_info["vk_tags"]
    return mood_info["tags"]


def build_wave_queries(mood="any", profile=None, salt=0, source="youtube"):
    """Умные поисковые запросы для «Моей волны» (source='multi' = все площадки)."""
    if source == "multi":
        source = "youtube"
    profile = profile or {"artists": [], "keywords": []}
    mood_info = MOODS.get(mood, MOODS["any"])
    tags = _tags_for_source(mood_info, source)
    focus = profile.get("artist", "")
    genre = profile.get("genre", "")
    artists = list(profile.get("artists") or [])
    random.Random(salt).shuffle(artists)
    vibe = mood if mood != "any" else ""
    base = " ".join(filter(None, (focus, genre, vibe)))
    queries = [base] if focus or (base and not artists) else []
    queries.extend(f"{base} {artist}".strip() for artist in artists if artist != focus.casefold())
    if focus or genre:
        queries.append(base)
        queries.extend(f"{base} {suffix}" for suffix in ("official audio", "new single", "remix"))
    else:
        queries.extend(f"{word} {vibe}".strip() for word in profile.get("keywords", [])[:2])
        queries.extend(tags)
    return list(dict.fromkeys(queries))


def build_mix_queries(mood, profile=None, source="youtube"):
    """Запросы для авто-микса (source='multi' = все площадки)."""
    if source == "multi":
        source = "youtube"
    profile = profile or {"artists": [], "keywords": []}
    mood_info = MOODS.get(mood or "any", MOODS["any"])
    tags = _tags_for_source(mood_info, source)
    if mood:
        queries = list(tags[:2])
        for artist in (profile.get("artists") or [])[:2]:
            queries.append(f"{artist} {tags[0]}")
        return queries
    queries = []
    for artist in (profile.get("artists") or [])[:3]:
        queries.append(artist if source in ("soundcloud", "vk") else f"{artist} official audio")
    if profile.get("keywords"):
        queries.append(" ".join(profile["keywords"][:2]))
    return queries or list(tags[:2])


# --- ПОТОК ПОИСКА (YouTube / SoundCloud, всегда 15 результатов через network_engine) ---
class SearchWorker(QObject):
    search_finished = pyqtSignal(int, list)
    error_occurred = pyqtSignal(int, str)

    def run(self, query, source="youtube", request_id=0):
        thread = QThread.currentThread()
        try:
            if thread.isInterruptionRequested():
                return
            source = (source or "youtube").lower()
            entries = network_call(search_tracks, query, source, limit=15) or []
            if thread.isInterruptionRequested():
                return
            results = []
            for entry in entries:
                if thread.isInterruptionRequested():
                    return
                if not isinstance(entry, dict):
                    continue
                url = search_entry_url(entry, source)
                if not url:
                    continue
                results.append({
                    **details(entry),
                    "title": entry.get("title") or "Unknown",
                    "url": url,
                    "duration": _format_entry_duration(entry),
                    "uploader": entry.get("uploader") or entry.get("channel") or entry.get("artist") or "",
                    "thumbnail": str(entry.get("thumbnail") or "").strip(),
                    "source": entry.get("source") or source,
                })
                if len(results) >= 15:
                    break
            if not thread.isInterruptionRequested():
                if not results and source == "vk" and get_last_vk_error():
                    self.error_occurred.emit(request_id, get_last_vk_error())
                else:
                    self.search_finished.emit(request_id, results[:15])
        except Exception as e:
            if not thread.isInterruptionRequested():
                self.error_occurred.emit(request_id, str(e))


class SearchThread(QThread):
    def __init__(self, query, source="youtube", request_id=0):
        super().__init__()
        self.query = query
        self.source = source
        self.request_id = request_id
        self.worker = SearchWorker()

    def run(self):
        self.worker.run(self.query, self.source, self.request_id)


# --- МУЛЬТИ-ПОИСК (YouTube + SoundCloud + VK параллельно, до 45 результатов) ---
class MultiSearchWorker(QObject):
    search_finished = pyqtSignal(int, list)
    search_error = pyqtSignal(int, str)
    partial = pyqtSignal(int, str, list, str)

    def run(self, query, sources=ALL_SOURCES, request_id=0):
        thread = QThread.currentThread()
        sources = [s for s in (sources or ()) if s in ALL_SOURCES] or list(ALL_SOURCES)

        def fetch(source):
            try:
                entries = network_call(search_tracks, query, source, limit=15,
                                       timeout=15, cancel=thread.isInterruptionRequested)
                return source, entries or [], ""
            except Exception as exc:
                return source, [], str(exc)

        buckets = {src: [] for src in sources}
        try:
            with ThreadPoolExecutor(max_workers=len(sources)) as executor:
                futures = [executor.submit(fetch, src) for src in sources]
                for future in as_completed(futures):
                    src, entries, error = future.result()
                    if thread.isInterruptionRequested():
                        return
                    for entry in entries:
                        if not isinstance(entry, dict):
                            continue
                        url = search_entry_url(entry, src)
                        if not url:
                            continue
                        buckets[src].append({
                            **details(entry),
                            "id": str(entry.get("id") or ""),
                            "title": entry.get("title") or "Unknown",
                            "url": url,
                            "duration": _format_entry_duration(entry),
                            "uploader": (entry.get("uploader") or entry.get("channel")
                                         or entry.get("artist") or ""),
                            "thumbnail": str(entry.get("thumbnail") or "").strip(),
                            "source": entry.get("source") or src,
                        })
                        if len(buckets[src]) >= 15:
                            break
                    if not thread.isInterruptionRequested():
                        self.partial.emit(request_id, src, buckets[src], error)
            if thread.isInterruptionRequested():
                return
            self.search_finished.emit(request_id, sorted([t for rows in buckets.values() for t in rows], key=priority, reverse=True))
        except Exception as exc:
            if not thread.isInterruptionRequested():
                self.search_error.emit(request_id, str(exc))


class MultiSearchThread(QThread):
    def __init__(self, query, sources=ALL_SOURCES, request_id=0):
        super().__init__()
        self.query = query
        self.sources = tuple(sources or ALL_SOURCES)
        self.request_id = request_id
        self.worker = MultiSearchWorker()

    def run(self):
        self.worker.run(self.query, self.sources, self.request_id)


# --- ПОТОК ИЗВЛЕЧЕНИЯ АУДИО (через network_engine) ---
def _buffer_vk(url, folder, cancel):
    from network_engine import _VK_WEB_UA
    headers = {"User-Agent": _VK_WEB_UA, "Referer": "https://vk.com/"}
    path = None
    limit = 64 * 1024 * 1024
    deadline = time.monotonic() + 22
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(url, headers=headers, proxies=requests_proxies(), stream=True,
                             timeout=(4, 5)) as response:
                response.raise_for_status()
                size = int(response.headers.get("Content-Length", 0))
                if size > limit or response.status_code != 200:
                    raise ValueError("Invalid VK response size or status")
                with NamedTemporaryFile(dir=folder, delete=False) as out:
                    path = Path(out.name)
                    for chunk in response.iter_content(65536):
                        if cancel() or time.monotonic() > deadline or out.tell() + len(chunk) > limit:
                            raise TimeoutError("VK buffer interrupted")
                        if not out.tell():
                            if chunk.startswith(b"#EXTM3U"):
                                return url
                            if chunk.lstrip().startswith((b"<", b"{", b"[")):
                                raise ValueError("Non-audio VK response")
                        out.write(chunk)
                    if out.tell() < 1024 or (size and size != out.tell()):
                        raise ValueError("Incomplete VK stream")
                result, path = str(path), None
                return result
    finally:
        if path:
            path.unlink(missing_ok=True)


def _same_recording(row, artist, title, duration):
    def words(value):
        return re.findall(r"\w+", (value or "").casefold())
    candidate = words(row.get("title"))
    credits = words(row.get("artist")) + candidate
    length = row.get("duration") or 0
    variants = {"remix", "cover", "live", "slowed", "sped", "karaoke", "instrumental"}
    return (not row.get("is_live") and bool(words(artist)) and bool(words(title)) and
            set(words(artist)) <= set(credits) and
            (" " + " ".join(words(title)) + " ") in (" " + " ".join(candidate) + " ") and
            not (variants.intersection(candidate) - set(words(title))) and
            (not duration or not length or abs(length - duration) <= 8))


def _vk_playback(url, title, artist, folder, retry, cancel):
    info = {}
    if not retry:
        try:
            info = network_call(get_stream_url, url, timeout=18, cancel=cancel) or {}
            direct = info.get("stream_url")
            if direct and not cancel():
                return dict(info, stream_url=_buffer_vk(direct, folder, cancel))
        except Exception as exc:
            logging.warning("VK playback failed %s HTTP %s", type(exc).__name__,
                            getattr(getattr(exc, "response", None), "status_code", "-"))
    artist = artist or info.get("artist")
    title = info.get("title") or title
    if not artist and " - " in title:
        artist, title = title.split(" - ", 1)
    if artist and title.casefold().startswith(artist.casefold() + " - "):
        title = title[len(artist) + 3:]
    if artist and artist != "Unknown Artist":
        sources = ("youtube", "soundcloud") if retry < 2 else ("soundcloud", "youtube")
        for source in sources:
            if cancel():
                break
            try:
                rows = network_call(search_tracks, f"{artist} - {title}", source=source,
                                    limit=6, timeout=9, cancel=cancel)
                match = next((r for r in rows if _same_recording(r, artist, title, info.get("duration"))), None)
                if match and not cancel():
                    alt = network_call(get_stream_url, match["url"], timeout=12, cancel=cancel)
                    if alt.get("stream_url"):
                        logging.info("VK playback fallback via %s", source)
                        return dict(info, stream_url=alt["stream_url"], title=title, artist=artist,
                                    duration=info.get("duration") or alt.get("duration"), error="")
            except Exception as exc:
                logging.warning("VK fallback %s failed: %s", source, type(exc).__name__)
    return {"error": info.get("error") or tr("Не удалось извлечь аудиопоток")}


class StreamWorker(QObject):
    folder = None
    artist = ""
    retry = 0
    tags_ready = pyqtSignal(int, dict)
    duration_ready = pyqtSignal(int, int)
    stream_ready = pyqtSignal(int, str, str, int, str)  # request id, url, title, duration_sec, thumb_url
    stream_error = pyqtSignal(int, str)

    def run(self, url, title, request_id=0, provider_id="", online_only=False):
        thread = QThread.currentThread()
        try:
            if thread.isInterruptionRequested():
                return
            # Локальный файл: играем сразу с диска, не трогая network_engine.
            path = "" if online_only or self.retry else find_local_track(title, url, provider_id=provider_id)
            if thread.isInterruptionRequested():
                return
            if path:
                # VLC сам сообщит длительность. Не задерживаем старт чтением тегов.
                self.stream_ready.emit(request_id, os.path.abspath(path), title, 0, "")
                try:
                    from mutagen import File
                    tags = File(path, easy=True)
                    if tags:
                        self.tags_ready.emit(request_id, dict(album=tags.get("album", [""])[0],
                                                              artist=tags.get("artist", [""])[0]))
                except Exception:
                    pass
                # Резервная длительность для файлов, где VLC не определит длину.
                duration = local_file_duration_sec(path)
                if duration and not thread.isInterruptionRequested():
                    self.duration_ready.emit(request_id, duration)
                return
            if is_local_path(url):
                self.stream_error.emit(request_id, tr("Файл не найден"))
                return
            if self.folder and detect_url_source(url) == "vk":
                stream_info = _vk_playback(url, title, self.artist, self.folder, self.retry,
                                           thread.isInterruptionRequested)
            else:
                stream_info = network_call(get_stream_url, url, timeout=18,
                                           cancel=thread.isInterruptionRequested)
            if thread.isInterruptionRequested():
                return

            audio_url = ""
            real_title = title or tr("Трек")
            duration_sec = 0
            thumb_url = ""
            err_msg = ""
            if isinstance(stream_info, dict):
                self.tags_ready.emit(request_id, stream_info)
                if "stream_url" in stream_info or "audio_url" in stream_info:
                    for key in ("stream_url", "audio_url"):
                        val = stream_info.get(key)
                        if isinstance(val, str) and val.strip():
                            audio_url = val.strip()
                            break
                else:
                    val = stream_info.get("url")
                    if isinstance(val, str) and val.strip():
                        audio_url = val.strip()

                raw_title = stream_info.get("title")
                if isinstance(raw_title, str) and raw_title.strip():
                    real_title = raw_title.strip()
                try:
                    duration_sec = max(0, int(round(float(stream_info.get("duration") or 0))))
                except (TypeError, ValueError):
                    duration_sec = 0
                raw_thumb = stream_info.get("thumbnail")
                if isinstance(raw_thumb, str) and raw_thumb.strip():
                    thumb_url = raw_thumb.strip()
                raw_err = stream_info.get("error")
                if isinstance(raw_err, str) and raw_err.strip():
                    err_msg = raw_err.strip()
            elif isinstance(stream_info, (tuple, list)):
                if len(stream_info) > 0 and isinstance(stream_info[0], str):
                    audio_url = stream_info[0].strip()
                if len(stream_info) > 1 and isinstance(stream_info[1], str) and stream_info[1].strip():
                    real_title = stream_info[1].strip()
            elif isinstance(stream_info, str):
                audio_url = stream_info.strip()

            if audio_url:
                self.stream_ready.emit(request_id, audio_url, real_title, duration_sec, thumb_url)
            else:
                self.stream_error.emit(request_id, err_msg or tr("Не удалось извлечь аудиопоток"))
        except Exception as e:
            if not thread.isInterruptionRequested():
                self.stream_error.emit(request_id, str(e))


class PreloadThread(QThread):
    """Resolve first, then buffer one bounded progressive stream for VLC."""
    ready = pyqtSignal(int, str, str, int, str)
    failed = pyqtSignal(int, str)

    def __init__(self, track, generation, folder):
        super().__init__()
        self.track, self.generation, self.folder = track, generation, folder

    def run(self):
        worker = StreamWorker()
        worker.folder = self.folder
        worker.artist = self.track.get("uploader", "")
        worker.tags_ready.connect(lambda _, info: self.track.update(details(info)), type=Qt.ConnectionType.DirectConnection)
        worker.stream_error.connect(self.failed, type=Qt.ConnectionType.DirectConnection)
        worker.stream_ready.connect(self._buffer, type=Qt.ConnectionType.DirectConnection)
        worker.run(self.track["url"], self.track["title"], self.generation, self.track.get("id", ""))

    def _buffer(self, generation, url, title, duration, thumb):
        duration = duration or self.track.get("duration_sec", 0)
        self.ready.emit(generation, url, title, duration, thumb)
        if (is_local_path(url) or ".m3u8" in url or self.isInterruptionRequested()
                or not WAVE_MIN_DURATION <= duration <= WAVE_MAX_DURATION):
            return
        path = None
        try:
            with requests.get(url, stream=True, proxies=requests_proxies(), timeout=(4, 5),
                              headers={"User-Agent": USER_AGENT}) as response:
                size = int(response.headers.get("Content-Length", 0))
                if response.status_code != 200 or not 0 < size <= 32*1024*1024:
                    return
                with NamedTemporaryFile(dir=self.folder, delete=False) as out:
                    path = Path(out.name)
                    for block in response.iter_content(65536):
                        if self.isInterruptionRequested() or out.tell() + len(block) > size:
                            return
                        out.write(block)
                if path.stat().st_size == size and not self.isInterruptionRequested():
                    with path.open("rb") as stream:
                        if stream.read(8).startswith((b"#EXTM3U", b"<")):
                            return
                    self.ready.emit(generation, str(path), title, duration, thumb)
                    path = None
        except (OSError, ValueError, requests.RequestException):
            pass
        finally:
            if path:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass


class StreamThread(QThread):
    def __init__(self, url, title, request_id=0, provider_id="", online_only=False):
        super().__init__()
        self.url = url
        self.title = title
        self.request_id = request_id
        self.worker = StreamWorker()
        self.provider_id = provider_id
        self.online_only = online_only

    def run(self):
        self.worker.run(self.url, self.title, self.request_id, self.provider_id, self.online_only)


# --- ПОТОК СКАЧИВАНИЯ ТРЕКОВ, ОТМЕЧЕННЫХ ЗВЁЗДОЧКОЙ ---
class LikesDownloadThread(QThread):
    progress = pyqtSignal(int, int, str, int)
    finished_ok = pyqtSignal(bool, object)
    downloaded = pyqtSignal(str, dict)
    checked = pyqtSignal(str)

    def __init__(self, tracks, target_dir, proxy=""):
        super().__init__()
        self.tracks = [dict(t) for t in tracks]
        self.target_dir = target_dir
        self.proxy = proxy
        self.cancelled = set()
        self.keys = {identity(t["url"]) for t in self.tracks}

    def _copy_local(self, url, stopped):
        source = Path(local_path(url))
        if source.suffix.lower() not in AUDIO or not valid_audio_file(source):
            return ""
        target = Path(self.target_dir) / source.name
        target.parent.mkdir(parents=True, exist_ok=True)
        # До полной записи файл не попадает в индекс аудио. В Windows
        # rename не заменяет уже существующий файл назначения.
        tmp = None
        try:
            with source.open("rb") as src, NamedTemporaryFile(
                    dir=target.parent, suffix=".part", delete=False) as dst:
                tmp = Path(dst.name)
                while chunk := src.read(1024 * 1024):
                    if stopped():
                        return ""
                    dst.write(chunk)
            if stopped() or not valid_audio_file(tmp):
                return ""
            if target.exists():
                target = target.with_name(f"{tmp.stem} - {target.name}")
            tmp.rename(target)
            tmp = None
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        return str(target)

    def run(self):
        total, done = len(self.tracks), 0
        for n, track in enumerate(self.tracks):
            url = track["url"]
            key = identity(url)
            def stopped():
                return self.isInterruptionRequested() or key in self.cancelled
            if self.isInterruptionRequested():
                self.finished_ok.emit(False, tr("Скачивание остановлено"))
                return
            if stopped():
                continue
            self.progress.emit(n, total, track.get("title", ""), 100*n//total)
            try:
                path = find_downloaded_track(url, track.get("id", ""), self.target_dir)
                if not path and not stopped():
                    if is_local_path(url):
                        if os.path.dirname(key) != identity(self.target_dir):
                            path = self._copy_local(url, stopped)
                    else:
                        path = network_call(download_audio, url, self.target_dir, proxy=self.proxy,
                                            cancel=stopped, timeout=240)
                meta = fingerprint(self.target_dir, path)
                if meta:
                    if meta != get_config().data.get("downloads", {}).get(key):
                        self.downloaded.emit(url, meta)
                    done += 1
            except Exception:
                if not stopped():
                    logging.getLogger("keyoko.download").exception("Ошибка загрузки трека")
            finally:
                self.keys.discard(key)
                self.checked.emit(key)
        self.finished_ok.emit(done == total, tr("Скачано {} из {}", done, total))


# --- ПОТОК ЗАГРУЗКИ ОБЛОЖЕК (Thumbnails) ---
class ThumbnailThread(QThread):
    """Многопоточно тянет обложки YouTube и SoundCloud/VK в фоне."""

    thumb_ready = pyqtSignal(str, bytes)   # key (video_id или track_url), байты картинки
    thumb_failed = pyqtSignal(str)         # key, который не удалось скачать

    def __init__(self, items):
        super().__init__()
        seen = set()
        cleaned = []
        for item in items or []:
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                key, image_url = str(item[0] or "").strip(), str(item[1] or "").strip()
                if not key or not image_url or key in seen:
                    continue
                seen.add(key)
                cleaned.append((key, image_url))
            elif isinstance(item, str) and item.strip():
                vid = item.strip()
                if vid in seen:
                    continue
                seen.add(vid)
                cleaned.append(vid)
        self.items = cleaned

    def _fetch_one(self, item):
        """Скачивает одну обложку; возвращает (key, bytes) или None."""
        headers = {'User-Agent': USER_AGENT, 'Accept': 'image/*,*/*;q=0.8'}
        proxies = requests_proxies()
        session = requests.Session()
        try:
            if isinstance(item, tuple):
                key, image_url = item
                urls = [image_url]
                if "sndcdn.com" in image_url and "-large." in image_url:
                    urls.insert(0, image_url.replace("-large.", "-t500x500."))
                min_size = 500
            else:
                key = item
                urls = (
                    f"https://i.ytimg.com/vi/{key}/maxresdefault.jpg",
                    f"https://i.ytimg.com/vi/{key}/hqdefault.jpg",
                )
                min_size = 4000

            for url in urls:
                if self.isInterruptionRequested():
                    return None
                try:
                    with session.get(url, headers=headers, proxies=proxies, timeout=(2, 3),
                                     stream=True) as resp:
                        if resp.status_code != 200 or "image" not in resp.headers.get("content-type", ""):
                            continue
                        data = bytearray()
                        for chunk in resp.iter_content(65536):
                            if self.isInterruptionRequested() or len(data) + len(chunk) > 8388608:
                                return None
                            data.extend(chunk)
                        if len(data) > min_size:
                            return key, bytes(data)
                except Exception:
                    continue
            return None
        finally:
            try:
                session.close()
            except Exception:
                pass

    def run(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(self._fetch_one, item): item for item in self.items}
            for future in as_completed(futures):
                if self.isInterruptionRequested():
                    return
                try:
                    result = future.result()
                except Exception:
                    result = None
                item = futures[future]
                key = item[0] if isinstance(item, tuple) else item
                if result is None:
                    try:
                        self.thumb_failed.emit(key)
                    except RuntimeError:
                        return
                    continue
                try:
                    self.thumb_ready.emit(result[0], result[1])
                except RuntimeError:
                    return


# --- ПОТОК ПОЛУЧЕНИЯ РЕАЛЬНОГО НАЗВАНИЯ ПО ССЫЛКЕ ---
class UrlInfoWorker(QObject):
    info_ready = pyqtSignal(str, str, str)  # url, title, uploader
    info_error = pyqtSignal(str, str)       # url, error

    def run(self, url):
        thread = QThread.currentThread()
        try:
            if thread.isInterruptionRequested():
                return
            title = ""
            uploader = ""
            source = detect_url_source(url)

            stream_info = network_call(get_stream_url, url)
            if thread.isInterruptionRequested():
                return
            if isinstance(stream_info, dict):
                title = stream_info.get("title") or ""
                uploader = (stream_info.get("uploader") or stream_info.get("channel")
                            or stream_info.get("artist") or "")
            elif isinstance(stream_info, (tuple, list)) and len(stream_info) > 1:
                title = str(stream_info[1] or "")

            if not title:
                try:
                    entries = network_call(search_tracks, url, source, limit=1) or []
                    if thread.isInterruptionRequested():
                        return
                    if entries and isinstance(entries[0], dict):
                        title = entries[0].get("title") or ""
                        uploader = uploader or entries[0].get("uploader") or entries[0].get("channel") or ""
                except Exception:
                    pass

            if not title:
                title = os.path.basename(url.rstrip("/")) or tr("Без названия")

            if not thread.isInterruptionRequested():
                self.info_ready.emit(url, title, uploader)
        except Exception as e:
            if not thread.isInterruptionRequested():
                self.info_error.emit(url, str(e))


class UrlInfoThread(QThread):
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.worker = UrlInfoWorker()

    def run(self):
        self.worker.run(self.url)


# --- ПОТОК СБОРКИ АВТО-МИКСОВ (через network_engine) ---
class MixWorker(QObject):
    """Собирает подборку по нескольким умным запросам через network_engine."""

    mix_ready = pyqtSignal(int, str, list)
    mix_failed = pyqtSignal(int, str, str)

    def run(self, name, queries, request_id=0, source="multi", blocked=None):
        thread = QThread.currentThread()
        sources = source if isinstance(source, (tuple, list)) else (
            ALL_SOURCES if source == "multi" else (source,))
        try:
            results = []
            seen = set()
            for query in (queries or [])[:3]:
                for src in sources:
                    if thread.isInterruptionRequested():
                        return
                    try:
                        entries = network_call(get_mix_tracks, query, src, limit=15) or []
                        if thread.isInterruptionRequested():
                            return
                    except Exception:
                        continue
                    for entry in entries:
                        if thread.isInterruptionRequested():
                            return
                        if not isinstance(entry, dict):
                            continue
                        url = search_entry_url(entry, src)
                        if not url or url in seen:
                            continue
                        if blocked and blocked.matches(dict(entry, url=url, source=src)):
                            continue
                        title = str(entry.get("title") or "Unknown").strip()
                        try:
                            dur_sec = max(0, int(round(float(entry.get("duration") or 0))))
                        except (TypeError, ValueError):
                            dur_sec = 0
                        if not is_valid_wave_track({"url": url, "title": title, "duration": dur_sec}):
                            continue
                        seen.add(url)
                        results.append({
                            **details(entry),
                            "title": title,
                            "url": url,
                            "uploader": (entry.get("uploader") or entry.get("channel")
                                         or entry.get("artist") or ""),
                            "duration": _format_entry_duration(entry),
                            "source": entry.get("source") or src,
                        })
                if len(results) >= 20:
                    break
            if thread.isInterruptionRequested():
                return
            if results:
                self.mix_ready.emit(request_id, name, interleave_by_source(results)[:20])
            else:
                self.mix_failed.emit(request_id, name, tr("Не удалось собрать подборку"))
        except Exception as e:
            if not thread.isInterruptionRequested():
                self.mix_failed.emit(request_id, name, str(e))


class MixThread(QThread):
    def __init__(self, name, queries, request_id=0, source="youtube", blocked=None):
        super().__init__()
        self.name = name
        self.queries = queries
        self.request_id = request_id
        self.source = source
        self.worker = MixWorker()
        self.blocked = blocked

    def run(self):
        self.worker.run(self.name, self.queries, self.request_id, self.source, self.blocked)


# --- ПОТОК «МОЕЙ ВОЛНЫ» (YouTube + SoundCloud + VK, фильтр длительности, ранжирование) ---
class WaveWorker(QObject):
    first_ready = pyqtSignal(int, list)
    wave_ready = pyqtSignal(int, list)
    wave_error = pyqtSignal(int, str)

    def run(self, queries, source="multi", mood="any", seed_urls=None,
            recent_urls=None, preferred_artists=None, request_id=0, excluded_songs=None,
            fast_start=False, blocked=None):
        thread = QThread.currentThread()
        sources = source if isinstance(source, (tuple, list)) else (
            ALL_SOURCES if source == "multi" else (source,))
        seen = {identity(url) for url in (recent_urls or ()) if url}
        songs = set(excluded_songs or ())
        preferred = set(preferred_artists or ())
        candidates = []

        def collect(entries, src):
            for entry in entries or []:
                if thread.isInterruptionRequested():
                    return
                if not isinstance(entry, dict):
                    continue
                url = search_entry_url(entry, src)
                url_key = identity(url)
                if not url_key or url_key in seen or entry.get("is_live") or not entry.get("title"):
                    continue
                if blocked and blocked.matches(dict(entry, url=url, source=src)):
                    continue
                artist = (entry.get("uploader") or entry.get("channel")
                          or entry.get("artist") or "").strip()
                title = str(entry.get("title") or "Unknown").strip()
                try:
                    dur_sec = max(0, int(round(float(entry.get("duration") or 0))))
                except (TypeError, ValueError):
                    dur_sec = 0

                if not is_valid_wave_track({"url": url, "title": title, "duration": dur_sec}):
                    continue
                key = song_key({"title": title, "uploader": artist})
                if key in songs or detect_url_source(url, entry.get("source") or src) != src:
                    continue
                songs.add(key)
                seen.add(url_key)
                candidates.append({
                    **details(entry),
                    "id": str(entry.get("id") or ""),
                    "title": title,
                    "url": url,
                    "uploader": artist,
                    "duration": _format_entry_duration(entry),
                    "duration_sec": dur_sec,
                    "thumbnail": str(entry.get("thumbnail") or "").strip(),
                    "source": entry.get("source") or src,
                })

        try:
            def fetch(src, query, func=search_tracks):
                if thread.isInterruptionRequested():
                    return []
                try:
                    return network_call(func, query, src, limit=15,
                                        timeout=9, cancel=thread.isInterruptionRequested)
                except Exception:
                    return None

            started = False
            unavailable = set()
            with ThreadPoolExecutor(max_workers=len(sources) + int(bool(seed_urls))) as pool:
                for offset in range(min(4, len(queries))):
                    jobs = {pool.submit(fetch, src, queries[(offset + i) % len(queries)]): src
                            for i, src in enumerate(sources) if src not in unavailable}
                    if not jobs:
                        break
                    related = None
                    if not offset and seed_urls and "youtube" in sources:
                        related = pool.submit(fetch, "youtube", random.choice(seed_urls), get_mix_tracks)
                        jobs[related] = "youtube"
                    for job in as_completed(jobs):
                        if thread.isInterruptionRequested():
                            return
                        if job.result() is None and job is not related:
                            unavailable.add(jobs[job])
                            continue
                        collect(job.result(), jobs[job])
                        if fast_start and not started and candidates and (len(jobs) > 1 or len(candidates) < 4):
                            # Start playback without waiting for a slow provider. The
                            # remaining results still go through scoring and interleaving.
                            head = next((i for i, t in enumerate(candidates)
                                         if clean_artist(t["uploader"]) in preferred), 0)
                            initial = [candidates.pop(head)]
                            if candidates:
                                initial.append(candidates.pop(0))
                            self.first_ready.emit(request_id, initial)
                            started = True
                    if len(candidates) >= 4 or (started and len(candidates) >= 2):
                        break
            if not candidates and not started:
                self.wave_error.emit(request_id, tr("Не удалось подобрать подходящие треки"))
                return

            scored = []
            for item in candidates:
                score = random.uniform(0.0, 2.5)
                detected = detect_mood(f"{item['title']} {item['uploader']}")
                if mood != "any":
                    if detected == mood:
                        score += 5.0
                    elif detected is not None:
                        score -= 3.0
                artist_key = clean_artist(item["uploader"])
                if artist_key and artist_key in preferred:
                    score += 2.5
                if WAVE_MIN_DURATION <= item["duration_sec"] <= 420:
                    score += 2.0
                scored.append((score, artist_key, item))

            scored.sort(key=lambda row: row[0], reverse=True)
            diverse = []
            overflow = []
            artist_counts = {}
            for _score, artist_key, item in scored:
                if artist_key:
                    cnt = artist_counts.get(artist_key, 0)
                    if cnt >= 2:
                        overflow.append(item)
                        continue
                    artist_counts[artist_key] = cnt + 1
                diverse.append(item)

            self.wave_ready.emit(request_id, interleave_by_source(diverse + overflow)[:15])
        except Exception as e:
            if not thread.isInterruptionRequested():
                self.wave_error.emit(request_id, str(e))


class WaveThread(QThread):
    def __init__(self, queries, source="youtube", mood="any", seed_urls=None,
                 recent_urls=None, preferred_artists=None, request_id=0, excluded_songs=None,
                 fast_start=False, blocked=None):
        super().__init__()
        self.blocked = blocked
        self.queries = list(queries or [])
        self.source = source
        self.mood = mood
        self.seed_urls = list(seed_urls or [])
        self.excluded_songs = set(excluded_songs or ())
        self.fast_start = fast_start
        self.recent_urls = list(recent_urls or [])
        self.preferred_artists = list(preferred_artists or [])
        self.request_id = request_id
        self.worker = WaveWorker()

    def run(self):
        self.worker.run(
            self.queries,
            self.source,
            self.mood,
            self.seed_urls,
            self.recent_urls,
            self.preferred_artists,
            self.request_id,
            self.excluded_songs,
            self.fast_start, self.blocked,
        )


# --- ОБЛОЖКИ: извлечение встроенной картинки и поиск по названию ---
def extract_embedded_cover(path):
    """Извлекает встроенную обложку из тегов аудиофайла (mutagen).

    Возвращает байты картинки или None. Поддержка MP4 (m4a: 'covr') и ID3
    (mp3: APIC:*).
    """
    if not path or not os.path.exists(path):
        return None
    try:
        from mutagen import File as MutagenFile
    except Exception:
        return None
    try:
        mf = MutagenFile(path)
        tags = getattr(mf, "tags", None)
        if not tags:
            return None
        for key in tags.keys():
            sk = str(key).lower()
            if sk.startswith("apic"):
                apic = tags[key]
                data = getattr(apic, "data", None)
                if data:
                    return bytes(data)
            elif sk == "covr":
                covr = tags[key]
                if isinstance(covr, (list, tuple)) and covr:
                    item = covr[0]
                    if isinstance(item, (bytes, bytearray)):
                        return bytes(item)
                    data = getattr(item, "data", None) if not isinstance(item, (bytes, bytearray)) else item
                    if data:
                        return bytes(data)
    except Exception:
        return None
    return None


class CoverSearchWorker(QObject):
    """Ищет обложку по названию трека (SoundCloud/YouTube) и скачивает её."""

    cover_ready = pyqtSignal(str, bytes)   # key, байты картинки
    cover_failed = pyqtSignal(str)         # key

    def run(self, items):
        thread = QThread.currentThread()
        headers = {"User-Agent": USER_AGENT, "Accept": "image/*,*/*;q=0.8"}
        proxies = requests_proxies()
        for key, ref, source in items:
            if thread.isInterruptionRequested():
                return
            src = (source or "soundcloud").lower()
            if src == "local":
                data = extract_embedded_cover(ref) if os.path.isfile(ref) else None
                if data:
                    self.cover_ready.emit(key, data)
                else:
                    self.cover_failed.emit(key)
                continue
            if src not in ALL_SOURCES:
                src = "soundcloud"
            query = re.sub(r"\[[^\]]*\]", "", ref or "").strip()
            if not query:
                continue
            try:
                entries = network_call(search_tracks, query, src, limit=3) or []
            except Exception:
                entries = []
            found = None
            for entry in entries:
                if thread.isInterruptionRequested():
                    return
                if not isinstance(entry, dict):
                    continue
                image_url = str(entry.get("thumbnail") or "").strip()
                if not image_url:
                    continue
                try:
                    with requests.get(image_url, headers=headers, proxies=proxies,
                                      timeout=(2, 3), stream=True) as resp:
                        if resp.status_code != 200 or "image" not in resp.headers.get("content-type",""):
                            continue
                        raw = bytearray()
                        for chunk in resp.iter_content(65536):
                            if thread.isInterruptionRequested():
                                return
                            if len(raw)+len(chunk) > 8388608:
                                raw.clear()
                                break
                            raw.extend(chunk)
                except Exception:
                    continue
                ctype = (resp.headers.get("content-type") or "image").lower()
                if resp.status_code == 200 and len(raw) > 500 and "image" in ctype:
                    found = bytes(raw)
                    break
            if found:
                self.cover_ready.emit(key, found)
            else:
                self.cover_failed.emit(key)


class CoverSearchThread(QThread):
    def __init__(self, items):
        super().__init__()
        self.worker = CoverSearchWorker()
        self.items = list(items or [])

    def run(self):
        self.worker.run(self.items)


__all__ = [
    "ALL_SOURCES", "interleave_by_source", "WAVE_GENRES",
    "MOODS", "WAVE_MIN_DURATION", "WAVE_MAX_DURATION", "MOOD_ORDER", "MIX_SPECS",
    "MOOD_KEYWORDS", "MOOD_STRONG", "STOPWORDS",
    "is_valid_wave_track", "wave_seeds", "detect_mood", "clean_artist",
    "analyze_history", "build_wave_queries", "build_mix_queries",
    "SearchWorker", "SearchThread", "MultiSearchWorker", "MultiSearchThread",
    "StreamWorker", "StreamThread", "PreloadThread",
    "LikesDownloadThread", "ThumbnailThread", "UrlInfoWorker", "UrlInfoThread",
    "MixWorker", "MixThread", "WaveWorker", "WaveThread",
    "extract_embedded_cover", "CoverSearchWorker", "CoverSearchThread",
]
