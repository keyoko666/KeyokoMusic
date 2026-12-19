from __future__ import annotations

from locales import tr
import html
import http.cookiejar
import json
import logging
import os
import re
import sys
import sysconfig
import threading
import tempfile
from pathlib import Path
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from typing import Any, Optional
from urllib.parse import parse_qs, urlencode, urlparse

import requests

logger = logging.getLogger("keyoko.network_engine")
if not logger.handlers:
    logger.addHandler(logging.NullHandler())

_YT_ID_RE = re.compile(r"(?:v=|youtu\.be/|/shorts/)([A-Za-z0-9_-]{11})")


_CACHED_EXTRA_OPTS: Optional[dict[str, Any]] = None


def _ensure_js_runtime_in_path() -> None:
    candidates = [
        sysconfig.get_path("scripts"),
        sysconfig.get_path("scripts", "nt_user"),
        os.path.dirname(sys.executable),
    ]
    current_path = os.environ.get("PATH", "")
    parts = [p for p in current_path.split(os.pathsep) if p]
    added = [c for c in candidates if c and os.path.isdir(c) and c not in parts]
    if added:
        os.environ["PATH"] = os.pathsep.join(added + parts)


_ensure_js_runtime_in_path()


def _find_cookie_file() -> str:
    candidates = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "cookies.txt"),
        os.path.join(os.getcwd(), "cookies.txt"),
    ]
    for path in candidates:
        try:
            if os.path.isfile(path) and os.path.getsize(path) > 0:
                return path
        except OSError:
            continue
    return ""


def _is_bot_check_error(msg: str) -> bool:
    low = (msg or "").lower()
    return ("sign in to confirm" in low
            or "not a bot" in low
            or "login_required" in low)


def get_local_proxy_url() -> str:
    return ""


def _build_ydl_opts(base_opts: dict[str, Any], proxy: str = "") -> dict[str, Any]:
    _ensure_js_runtime_in_path()
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 6,
        "retries": 1,
        **base_opts,
    }
    if getattr(sys, "frozen", False):
        deno = Path(sys._MEIPASS) / "deno" / "deno.exe"
        opts["js_runtimes"] = {"deno": {"path": str(deno)}}
    cookie_file = _find_cookie_file()
    if cookie_file and "cookiefile" not in opts:
        opts["cookiefile"] = cookie_file
    clean_proxy = (proxy or get_local_proxy_url() or "").strip()
    if clean_proxy:
        opts["proxy"] = clean_proxy
    return opts


def _extract_info(target: str, base_opts: dict[str, Any], proxy: str = "") -> dict[str, Any]:
    opts = _build_ydl_opts(base_opts, proxy=proxy)
    import yt_dlp
    with yt_dlp.YoutubeDL(opts) as ydl:
        if target.startswith("scsearch"):
            from yt_dlp.extractor.soundcloud import SoundcloudSearchIE

            class ArtistSearchIE(SoundcloudSearchIE):
                @classmethod
                def ie_key(cls):
                    return SoundcloudSearchIE.ie_key()

                def _extract_info_dict(self, info, *args, **kwargs):
                    result = super()._extract_info_dict(info, *args, **kwargs)
                    user = info.get("user") or {}
                    result["is_verified"] = bool(user.get("verified"))
                    result["user"] = {"avatar_url": user.get("avatar_url")}
                    return result

            ydl.add_info_extractor(ArtistSearchIE())
        info = ydl.extract_info(target, download=False)
        return info if isinstance(info, dict) else {}


def _parse_duration(value: Any) -> int:
    if value is None:
        return 0
    try:
        return max(0, int(round(float(value))))
    except (TypeError, ValueError):
        return 0


def _pick_artist(entry: dict[str, Any]) -> str:
    for key in ("artist", "creator", "uploader", "channel", "uploader_id"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return "Unknown Artist"


def _pick_thumbnail(entry: dict[str, Any], source: str = "") -> str:
    thumb = entry.get("thumbnail")
    if isinstance(thumb, str) and thumb.strip():
        return thumb.strip()

    thumbs = entry.get("thumbnails")
    if isinstance(thumbs, list):
        best_url = ""
        best_score = -1
        for item in thumbs:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            score = int(item.get("width") or 0) * int(item.get("height") or 0)
            if score >= best_score:
                best_score = score
                best_url = url
        if best_url:
            return best_url

    vid = str(entry.get("id") or "").strip()
    if source == "youtube" and len(vid) == 11:
        return f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
    return ""


def _extract_youtube_id(text: str) -> str:
    match = _YT_ID_RE.search(text or "")
    return match.group(1) if match else ""


from catalog import metadata, priority


def _normalize_track_entry(entry: Any, source: str) -> Optional[dict[str, Any]]:
    if not isinstance(entry, dict):
        return None

    ie_key = str(entry.get("ie_key") or "").lower()
    raw_url = str(entry.get("webpage_url") or entry.get("url") or "").strip()
    vid_id = str(entry.get("id") or "").strip()

    if source == "youtube":
        if ie_key == "youtubetab" or "/channel/" in raw_url or "/playlist?" in raw_url:
            return None
        if raw_url and not raw_url.startswith(("http://", "https://")):
            track_url = f"https://www.youtube.com/watch?v={raw_url}"
        elif not raw_url and vid_id:
            track_url = f"https://www.youtube.com/watch?v={vid_id}"
        else:
            track_url = raw_url
    else:
        if not raw_url:
            raw_url = str(entry.get("permalink_url") or "").strip()
        if ie_key in ("soundcloudset", "soundclouduser") or "/sets/" in raw_url.lower():
            return None
        track_url = raw_url

    if not track_url or not track_url.startswith(("http://", "https://")):
        return None

    title = str(entry.get("title") or "").strip()
    if not title or title.lower() in ("[deleted video]", "[private video]", "[unavailable video]"):
        return None

    return {
        **metadata(entry),
        "id": vid_id,
        "title": title,
        "artist": _pick_artist(entry),
        "is_live": bool(entry.get("is_live") or entry.get("live_status") in ("is_live", "is_upcoming")),
        "duration": _parse_duration(entry.get("duration")),
        "url": track_url,
        "thumbnail": _pick_thumbnail(entry, source=source),
        "source": source,
    }


def search_tracks(
    query: str,
    source: str = "youtube",
    limit: int = 15,
    proxy: str = "",
) -> list[dict]:
    clean_query = (query or "").strip()
    clean_source = (source or "youtube").strip().lower()
    if not clean_query or limit <= 0:
        return []

    if clean_source == "youtube":
        search_target = f"ytsearch{limit}:{clean_query}"
    elif clean_source == "soundcloud":
        search_target = f"scsearch{limit}:{clean_query}"
    elif clean_source == "vk":
        return sorted(_vk_search_tracks(clean_query, limit=limit, proxy=proxy), key=priority, reverse=True)
    else:
        return []

    try:
        info = _extract_info(
            search_target,
            {
                "extract_flat": True,
                "noplaylist": True,
                "ignoreerrors": False,
            },
            proxy=proxy,
        )
        entries = info.get("entries") or []
        results: list[dict] = []
        for entry in entries:
            normalized = _normalize_track_entry(entry, clean_source)
            if normalized is not None:
                results.append(normalized)
            if len(results) >= limit:
                break
        return sorted(results, key=priority, reverse=True)
    except Exception as exc:
        logger.debug("search_tracks error (%s): %s", clean_source, type(exc).__name__)
        raise


def get_stream_url(track_url: str, proxy: str = "") -> dict:
    empty_result = {
        "stream_url": "",
        "title": "",
        "artist": "",
        "duration": 0,
        "thumbnail": "",
    }
    clean_url = (track_url or "").strip()
    if not clean_url:
        return empty_result
    if "vk.ru/" in clean_url.lower() or "vk.com/" in clean_url.lower():
        return _vk_get_stream_url(clean_url, proxy=proxy)

    global _CACHED_EXTRA_OPTS
    source = "soundcloud" if "soundcloud.com" in clean_url.lower() else "youtube"
    base_opts: dict[str, Any] = {
        "format": "bestaudio/bestaudio*/best",
        "noplaylist": True,
        "ignoreerrors": False,
    }

    try:
        try:
            opts_try = {**base_opts, **(_CACHED_EXTRA_OPTS or {})}
            info = _extract_info(clean_url, opts_try, proxy=proxy)
        except Exception as first_exc:
            if source != "youtube" or not _is_bot_check_error(str(first_exc)):
                raise
            _CACHED_EXTRA_OPTS = None
            info = {}
            last_exc = first_exc
            fallbacks: list[dict[str, Any]] = [
                {"extractor_args": {"youtube": {"player_client": ["web_safari"]}}},
                {"extractor_args": {"youtube": {"player_client": ["mweb"]}}},
                {"extractor_args": {"youtube": {"player_client": ["tv"]}}},
            ]
            if not _find_cookie_file():
                for browser in ("firefox", "edge", "chrome", "brave", "opera", "vivaldi"):
                    fallbacks.append({"cookiesfrombrowser": (browser,)})
            for extra in fallbacks:
                try:
                    info = _extract_info(clean_url, {**base_opts, **extra}, proxy=proxy)
                    if info:
                        _CACHED_EXTRA_OPTS = extra
                        break
                except Exception as fb_exc:
                    last_exc = fb_exc
            if not info:
                if _is_bot_check_error(str(last_exc)):
                    return {
                        **empty_result,
                        "error": (
                            tr("YouTube заблокировал запрос проверкой «не бот». Положите cookies.txt в папку с плеером или смените VPN/прокси.")
                        ),
                    }
                raise last_exc

        if not info:
            return empty_result

        if "entries" in info and not info.get("url"):
            entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
            if not entries:
                return empty_result
            info = entries[0]

        raw_stream_url = str(info.get("url") or "").strip()
        if not raw_stream_url and isinstance(info.get("requested_formats"), list):
            for fmt in info["requested_formats"]:
                if isinstance(fmt, dict) and fmt.get("url") and fmt.get("acodec") != "none":
                    raw_stream_url = str(fmt["url"]).strip()
                    break
        if not raw_stream_url and isinstance(info.get("formats"), list):
            for fmt in reversed(info["formats"]):
                if isinstance(fmt, dict) and fmt.get("url") and fmt.get("acodec") != "none":
                    raw_stream_url = str(fmt["url"]).strip()
                    break

        if not raw_stream_url:
            return empty_result

        source = "soundcloud" if "soundcloud.com" in clean_url.lower() else "youtube"
        return {
            **metadata(info),
            "stream_url": raw_stream_url,
            "title": str(info.get("title") or "").strip(),
            "artist": _pick_artist(info),
            "duration": _parse_duration(info.get("duration")),
            "thumbnail": _pick_thumbnail(info, source=source),
        }
    except Exception as exc:
        logger.debug("get_stream_url error: %s", exc)
        return {**empty_result, "error": str(exc)}


def get_mix_tracks(
    seed_query: str,
    source: str = "youtube",
    limit: int = 15,
    proxy: str = "",
) -> list[dict]:
    clean_seed = (seed_query or "").strip()
    clean_source = (source or "youtube").strip().lower()
    if not clean_seed or limit <= 0 or clean_source not in ("youtube", "soundcloud", "vk"):
        return []
    if clean_source == "vk":
        return _vk_get_mix_tracks(clean_seed, limit=limit, proxy=proxy)

    if clean_source == "youtube":
        seed_vid = ""
        if clean_seed.startswith(("http://", "https://")):
            seed_vid = _extract_youtube_id(clean_seed)
        else:
            seed_hits = search_tracks(clean_seed, source="youtube", limit=1, proxy=proxy)
            if seed_hits:
                seed_vid = _extract_youtube_id(str(seed_hits[0].get("url") or ""))

        if seed_vid:
            try:
                mix_url = f"https://www.youtube.com/watch?v={seed_vid}&list=RD{seed_vid}"
                info = _extract_info(
                    mix_url,
                    {
                        "extract_flat": True,
                        "noplaylist": False,
                        "playlistend": limit,
                        "ignoreerrors": True,
                    },
                    proxy=proxy,
                )
                results: list[dict] = []
                for entry in info.get("entries") or []:
                    normalized = _normalize_track_entry(entry, "youtube")
                    if normalized is not None:
                        results.append(normalized)
                    if len(results) >= limit:
                        break
                if len(results) >= 2:
                    return results
            except Exception as exc:
                logger.debug("YouTube RD mix fallback triggered: %s", exc)

        fallback_query = (
            clean_seed
            if clean_seed.startswith(("http://", "https://"))
            else f"{clean_seed} mix"
        )
        tracks = search_tracks(fallback_query, source="youtube", limit=limit, proxy=proxy)
        if tracks:
            return tracks
        return search_tracks(clean_seed, source="youtube", limit=limit, proxy=proxy)

    tracks = search_tracks(clean_seed, source="soundcloud", limit=limit, proxy=proxy)
    if tracks:
        return tracks
    return search_tracks(f"{clean_seed} mix", source="soundcloud", limit=limit, proxy=proxy)



# ---------------------------------------------------------
# VK Музыка (vk.ru/audio): токен, cookies браузера, al_audio
# ---------------------------------------------------------
_VK_TOKEN = ""
_LAST_VK_ERROR = ""
_VK_COOKIE_CACHE: dict[str, Any] = {"ts": 0.0, "cookies": None}
_VK_COOKIE_LOCK = threading.RLock()
_VK_STREAM_LOCK = threading.RLock()
_VK_STREAM_CACHE: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_VK_STREAM_CACHE_LIMIT = 500

_VK_WEB_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_VK_API_UA = (
    "KateMobileAndroid/56 lite-460 "
    "(Android 4.4.2; SDK 19; x86; unknown Android SDK built for x86; en)"
)
_VK_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMN0PQRSTUVWXYZO123456789+/"
_VK_AUDIO_URL_RE = re.compile(r"audio(-?\d+)_(\d+)(?:_([A-Za-z0-9_-]+))?")
_VK_HTTP_TIMEOUT = 6
_VK_AUTH_HINT = (
    "VK: нужна авторизация. Войдите на vk.com в Firefox/Chrome/Edge "
    "или укажите VK-токен (либо cookies remixsid и p) в Настройках."
)


def set_vk_token(token: str) -> None:
    global _VK_TOKEN, _LAST_VK_ERROR
    _VK_TOKEN = (token or "").strip()
    _LAST_VK_ERROR = ""
    with _VK_COOKIE_LOCK:
        _VK_COOKIE_CACHE.update({"ts": 0.0, "cookies": None})
    with _VK_STREAM_LOCK:
        _VK_STREAM_CACHE.clear()


def get_last_vk_error() -> str:
    return _LAST_VK_ERROR


def _get_vk_token() -> str:
    if _VK_TOKEN:
        return _VK_TOKEN
    return ""


def _mirror_vk_cookies(jar: http.cookiejar.CookieJar) -> http.cookiejar.CookieJar:
    out = http.cookiejar.CookieJar()
    for c in jar:
        dom = (c.domain or "").lower()
        if "vk.ru" not in dom and "vk.com" not in dom:
            continue
        out.set_cookie(c)
        alt_dom = dom.replace("vk.com", "vk.ru") if "vk.com" in dom else dom.replace("vk.ru", "vk.com")
        if alt_dom != dom:
            cloned = http.cookiejar.Cookie(
                version=c.version, name=c.name, value=c.value,
                port=c.port, port_specified=c.port_specified,
                domain=alt_dom, domain_specified=c.domain_specified,
                domain_initial_dot=c.domain_initial_dot,
                path=c.path, path_specified=c.path_specified,
                secure=c.secure, expires=c.expires, discard=c.discard,
                comment=c.comment, comment_url=c.comment_url,
                rest=c._rest, rfc2109=c.rfc2109,
            )
            out.set_cookie(cloned)
    return out


def _vk_make_cookie_jar(cookie_text: str = "", remixsid: str = "") -> Optional[http.cookiejar.CookieJar]:
    """Создаёт jar из строки cookie (``remixsid=...; p=...``) или одного remixsid."""
    pairs: list[tuple[str, str]] = []
    clean = (cookie_text or "").strip()
    if clean.lower().startswith("cookie:"):
        clean = clean[7:].strip()
    if clean:
        for pair in clean.split(";"):
            if "=" not in pair:
                continue
            name, value = pair.split("=", 1)
            name, value = name.strip(), value.strip()
            if name and value:
                pairs.append((name, value))
    if remixsid and remixsid.strip():
        pairs.append(("remixsid", remixsid.strip()))
    if not pairs:
        return None

    jar = http.cookiejar.CookieJar()
    for name, value in pairs:
        if name.lower() in ("p", "login"):
            domains = (".login.vk.ru", ".login.vk.com")
        else:
            domains = (".vk.ru", ".vk.com")
        for dom in domains:
            jar.set_cookie(http.cookiejar.Cookie(
                version=0, name=name, value=value, port=None, port_specified=False,
                domain=dom, domain_specified=True, domain_initial_dot=True,
                path="/", path_specified=True, secure=True, expires=None,
                discard=True, comment=None, comment_url=None, rest={}, rfc2109=False,
            ))
    return jar if len(jar) else None


def _vk_merge_missing_cookies(
    base: http.cookiejar.CookieJar, extra: http.cookiejar.CookieJar
) -> http.cookiejar.CookieJar:
    """Дополняет jar недостающими cookies (например, ``p``) из браузера."""
    existing_names = {c.name for c in base}
    existing_pairs = {(c.name, (c.domain or "").lower()) for c in base}
    for c in extra:
        dom = (c.domain or "").lower()
        if "vk.ru" not in dom and "vk.com" not in dom:
            continue
        if (c.name, dom) in existing_pairs:
            continue
        if c.name == "remixsid" and "remixsid" in existing_names:
            continue
        base.set_cookie(http.cookiejar.Cookie(
            version=c.version, name=c.name, value=c.value,
            port=c.port, port_specified=c.port_specified,
            domain=c.domain, domain_specified=c.domain_specified,
            domain_initial_dot=c.domain_initial_dot,
            path=c.path, path_specified=c.path_specified,
            secure=c.secure, expires=c.expires, discard=c.discard,
            comment=c.comment, comment_url=c.comment_url,
            rest=c._rest, rfc2109=c.rfc2109,
        ))
        existing_names.add(c.name)
        existing_pairs.add((c.name, dom))
    return base


def _load_browser_vk_cookies() -> Optional[http.cookiejar.CookieJar]:
    """VK cookies из vk_cookies.txt/cookies.txt или Firefox/Chrome/Edge."""

    now = time.monotonic()
    with _VK_COOKIE_LOCK:
        cached = _VK_COOKIE_CACHE.get("cookies")
        if cached is not None and (now - float(_VK_COOKIE_CACHE.get("ts", 0.0))) < 180.0:
            return cached

    base = os.path.dirname(os.path.abspath(__file__))
    for name in ("vk_cookies.txt", "cookies.txt"):
        for root in (base, os.getcwd()):
            path = os.path.join(root, name)
            try:
                if os.path.isfile(path) and os.path.getsize(path) > 0:
                    jar = http.cookiejar.MozillaCookieJar(path)
                    jar.load(ignore_discard=True, ignore_expires=True)
                    mirrored = _mirror_vk_cookies(jar)
                    if any(c.name == "remixsid" for c in mirrored):
                        with _VK_COOKIE_LOCK:
                            _VK_COOKIE_CACHE.update({"ts": now, "cookies": mirrored})
                        return mirrored
            except Exception:
                continue

    try:
        from yt_dlp.cookies import extract_cookies_from_browser
        for browser in ("firefox", "chrome", "edge", "brave", "opera", "vivaldi"):
            try:
                jar = extract_cookies_from_browser(browser)
                mirrored = _mirror_vk_cookies(jar)
                if any(c.name == "remixsid" for c in mirrored):
                    with _VK_COOKIE_LOCK:
                        _VK_COOKIE_CACHE.update({"ts": now, "cookies": mirrored})
                    return mirrored
            except Exception:
                continue
    except Exception:
        pass
    return None


def _load_vk_cookies() -> Optional[http.cookiejar.CookieJar]:
    token_or_cookie = _get_vk_token()
    if "remixsid=" in token_or_cookie:
        jar = _vk_make_cookie_jar(cookie_text=token_or_cookie)
        if jar is not None:
            extra = _load_browser_vk_cookies()
            if extra is not None:
                _vk_merge_missing_cookies(jar, extra)
            return jar
    return _load_browser_vk_cookies()


def _vk_decode_str(s: str) -> str:
    if not s or len(s) % 4 == 1:
        return ""
    res: list[str] = []
    e = t = 0
    for ch in s:
        if ch == "=":
            break
        idx = _VK_CHARS.find(ch)
        if idx == -1:
            continue
        t = (t * 64 + idx) if (e % 4) else idx
        if e % 4:
            val = 255 & (t >> (-2 * (e + 1) & 6))
            if val:
                res.append(chr(val))
        e += 1
    return "".join(res)


def _vk_shuffle_idx(length: int, seed: int) -> list[int]:
    order: list[int] = []
    if length <= 0:
        return order
    s = abs(int(seed))
    cur = list(range(length))
    for idx in range(length - 1, -1, -1):
        s = (length * (idx + 1) ^ s + idx) % length
        order.append(s)
    # обратный проход
    res = [0] * length
    for idx in range(length):
        pos = order[length - 1 - idx]
        res[idx] = cur[pos]
        cur[pos] = cur[idx]
    return res


def _vk_unmask_url(url: str, user_id: int = 0) -> str:
    if not url:
        return ""
    if "audio_api_unavailable" not in url:
        return url
    try:
        extra = parse_qs(urlparse(url).query).get("extra", [""])[0]
        if "#" not in extra:
            return ""
        raw_val, raw_ops = extra.split("#", 1)
        ops_str = _vk_decode_str(raw_ops)
        val = _vk_decode_str(raw_val)
        if not val or not ops_str:
            return ""
        for op_line in reversed(ops_str.split(chr(11))):
            parts = op_line.split(chr(9))
            cmd = parts[0]
            arg = parts[1] if len(parts) > 1 else ""
            if cmd == "v":
                val = val[::-1]
            elif cmd == "r" and arg:
                shift = int(arg)
                dbl = _VK_CHARS + _VK_CHARS
                out = []
                for ch in val:
                    pos = dbl.find(ch)
                    out.append(dbl[pos - shift] if pos != -1 else ch)
                val = "".join(out)
            elif cmd == "s" and arg:
                idxs = _vk_shuffle_idx(len(val), int(arg))
                arr = list(val)
                for i, j in enumerate(idxs):
                    arr[i], arr[j] = arr[j], arr[i]
                val = "".join(arr)
            elif cmd == "i" and arg and user_id:
                idxs = _vk_shuffle_idx(len(val), int(arg) ^ int(user_id))
                arr = list(val)
                for i, j in enumerate(idxs):
                    arr[i], arr[j] = arr[j], arr[i]
                val = "".join(arr)
            elif cmd == "x" and arg:
                key = ord(arg[0])
                val = "".join(chr(ord(c) ^ key) for c in val)
        return val if val.startswith(("http://", "https://")) else ""
    except Exception:
        return ""


class _VKHTTPError(RuntimeError):
    """Сетевая ошибка VK или неожиданный ответ сервиса."""


class _VKAuthError(RuntimeError):
    """VK не увидел авторизацию в cookies/сессии."""


class _VKResponse:
    def __init__(self, raw: bytes, status: int, headers: Any, url: str):
        self.raw = raw or b""
        self.status = int(status or 0)
        self.headers = headers
        self.url = url or ""
        self._text: Optional[str] = None

    @property
    def text(self) -> str:
        if self._text is not None:
            return self._text
        charset = ""
        try:
            charset = self.headers.get_content_charset() or ""
        except Exception:
            charset = ""
        if not charset:
            ctype = ""
            try:
                ctype = str(self.headers.get("Content-Type") or "")
            except Exception:
                ctype = ""
            m = re.search(r"charset=([\w.-]+)", ctype, re.I)
            if m:
                charset = m.group(1)
        for enc in (charset, "utf-8", "cp1251"):
            if not enc:
                continue
            try:
                self._text = self.raw.decode(enc)
                return self._text
            except (LookupError, UnicodeDecodeError):
                continue
        self._text = self.raw.decode("utf-8", "replace")
        return self._text

    def json(self) -> Any:
        return _vk_parse_json_lenient(self.text)


class _VKHttpClient:
    """Небольшой клиент VK на urllib с cookie jar и системным хранилищем CA.

    ``requests`` на Windows использует certifi, который не доверяет цепочке
    сертификатов VK и зависает на TLS-рукопожатии. ``urllib`` берёт системные
    сертификаты Windows, поэтому VK открывается без отключения проверки TLS.
    """

    def __init__(self, proxy: str = "", jar: Optional[http.cookiejar.CookieJar] = None):
        self.proxy = (proxy or get_local_proxy_url() or "").strip()
        if jar is None:
            jar = _load_vk_cookies()
        if jar is None:
            raise _VKAuthError(tr(_VK_AUTH_HINT))
        self.cookies = _mirror_vk_cookies(jar)
        handlers: list[Any] = [urllib.request.HTTPCookieProcessor(self.cookies)]
        if not self.proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        if self.proxy:
            handlers.append(urllib.request.ProxyHandler(
                {"http": self.proxy, "https": self.proxy}))
        self.opener = urllib.request.build_opener(*handlers)
        self.headers = {
            "User-Agent": _VK_WEB_UA,
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            "Accept": "*/*",
        }
        self.vk_host = "https://vk.com"

    def request(
        self,
        method: str,
        url: str,
        params: Optional[dict[str, Any]] = None,
        data: Any = None,
        headers: Optional[dict[str, str]] = None,
        timeout: int = _VK_HTTP_TIMEOUT,
    ) -> _VKResponse:
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params)
        body: Optional[bytes] = None
        if data is not None:
            if isinstance(data, dict):
                body = urlencode(data).encode("utf-8")
            elif isinstance(data, str):
                body = data.encode("utf-8")
            else:
                body = data
        merged = dict(self.headers)
        if headers:
            merged.update(headers)
        req = urllib.request.Request(
            url, data=body, headers=merged, method=method.upper())
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                return _VKResponse(
                    resp.read(), getattr(resp, "status", 200), resp.headers, resp.geturl())
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read()
            except Exception:
                raw = b""
            return _VKResponse(raw, exc.code, exc.headers, exc.geturl())
        except Exception as exc:
            raise _VKHTTPError(f"{type(exc).__name__}: {exc}") from exc

    def get(
        self,
        url: str,
        params: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        timeout: int = _VK_HTTP_TIMEOUT,
    ) -> _VKResponse:
        return self.request("GET", url, params=params, headers=headers, timeout=timeout)

    def post(
        self,
        url: str,
        data: Any = None,
        headers: Optional[dict[str, str]] = None,
        timeout: int = _VK_HTTP_TIMEOUT,
    ) -> _VKResponse:
        return self.request("POST", url, data=data, headers=headers, timeout=timeout)


def _vk_parse_json_lenient(raw_text: str) -> Any:
    text = (raw_text or "").lstrip("\ufeff").strip()
    if text.startswith("<!--"):
        text = text[4:].lstrip()
    if not text or text[0] not in "[{":
        return None
    try:
        return json.loads(text)
    except Exception:
        return None


def _vk_is_audio_tuple(obj: Any) -> bool:
    if not isinstance(obj, list) or len(obj) < 6:
        return False
    if isinstance(obj[0], bool) or isinstance(obj[1], bool):
        return False
    try:
        int(obj[0])
        int(obj[1])
    except (TypeError, ValueError):
        return False
    return isinstance(obj[3], str)


def _vk_collect_tuples(obj: Any, out: Optional[list[list[Any]]] = None) -> list[list[Any]]:
    if out is None:
        out = []
    if isinstance(obj, list):
        if _vk_is_audio_tuple(obj):
            out.append(obj)
        else:
            for item in obj:
                _vk_collect_tuples(item, out)
    elif isinstance(obj, dict):
        for item in obj.values():
            _vk_collect_tuples(item, out)
    return out


def _vk_find_tuple_in_obj(
    obj: Any, owner_id: int, audio_id: int
) -> Optional[list[Any]]:
    for item in _vk_collect_tuples(obj):
        try:
            if int(item[0]) == int(audio_id) and int(item[1]) == int(owner_id):
                return item
        except (TypeError, ValueError, IndexError):
            continue
    return None


def _vk_stream_from_extra(extra: Any) -> str:
    if isinstance(extra, str) and extra.strip():
        try:
            extra = json.loads(html.unescape(extra))
        except Exception:
            return ""
    if not isinstance(extra, dict):
        return ""
    streams = extra.get("audio_streams")
    if isinstance(streams, dict):
        streams = [dict(value, type=key) if isinstance(value, dict) else {"type": key, "url": value}
                   for key, value in streams.items()]
    if not isinstance(streams, list):
        return ""
    by_type: dict[str, str] = {}
    first = ""
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        url = str(stream.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        if "audio_api_unavailable" in url:
            continue
        if not first:
            first = url
        stype = str(stream.get("type") or "").strip().lower()
        if stype and stype not in by_type:
            by_type[stype] = url
    for stype in ("mp3", "aac", "aac_low", "hls_ts", "hls_range", "dash"):
        if stype in by_type:
            return by_type[stype]
    return first


def _vk_stream_from_tuple(item: list[Any], user_id: int = 0) -> str:
    if len(item) > 12:
        stream = _vk_stream_from_extra(item[12])
        if stream:
            return stream
    raw = str(item[2] or "").strip() if len(item) > 2 else ""
    if not raw.startswith(("http://", "https://")):
        return ""
    if "audio_api_unavailable" not in raw:
        return raw
    return _vk_unmask_url(raw, user_id=user_id)


def _vk_stream_cache_key(owner_id: int, audio_id: int) -> str:
    return f"{int(owner_id)}_{int(audio_id)}"


def _vk_stream_expiry(stream_url: str) -> float:
    now = time.time()
    default = now + 600.0
    try:
        values = parse_qs(urlparse(stream_url).query).get("expires", [""])
        if values:
            expires = float(values[0])
            if expires > 1_000_000_000_000:
                expires /= 1000.0
            if expires > 0:
                return min(expires - 20, now + 1800)
    except (TypeError, ValueError):
        pass
    return default


def _vk_cache_stream(
    owner_id: int, audio_id: int, stream_url: str, meta: Optional[dict[str, Any]] = None
) -> None:
    clean_url = (stream_url or "").strip()
    if not clean_url.startswith(("http://", "https://")):
        return
    meta = meta or {}
    entry = {
        "stream_url": clean_url,
        "title": str(meta.get("title") or ""),
        "artist": str(meta.get("artist") or "Unknown Artist"),
        "duration": _parse_duration(meta.get("duration")),
        "thumbnail": str(meta.get("thumbnail") or ""),
        "expires_at": _vk_stream_expiry(clean_url),
    }
    key = _vk_stream_cache_key(owner_id, audio_id)
    with _VK_STREAM_LOCK:
        _VK_STREAM_CACHE[key] = entry
        _VK_STREAM_CACHE.move_to_end(key)
        while len(_VK_STREAM_CACHE) > _VK_STREAM_CACHE_LIMIT:
            _VK_STREAM_CACHE.popitem(last=False)


def _vk_cached_stream(owner_id: int, audio_id: int) -> Optional[dict[str, Any]]:
    key = _vk_stream_cache_key(owner_id, audio_id)
    with _VK_STREAM_LOCK:
        entry = _VK_STREAM_CACHE.get(key)
        if not entry:
            return None
        if float(entry.get("expires_at") or 0.0) <= time.time() + 15.0:
            _VK_STREAM_CACHE.pop(key, None)
            return None
        _VK_STREAM_CACHE.move_to_end(key)
        return {
            "stream_url": entry["stream_url"],
            "title": entry.get("title") or "",
            "artist": entry.get("artist") or "Unknown Artist",
            "duration": entry.get("duration") or 0,
            "thumbnail": entry.get("thumbnail") or "",
        }


def _vk_extract_user_id(page: str) -> int:
    for pattern in (
        r'"user_id"\s*:\s*(\d+)',
        r'"viewer_id"\s*:\s*(\d+)',
        r'window\.vk\.id\s*=\s*(\d+)',
        r'vk\.id\s*=\s*(\d+)',
    ):
        match = re.search(pattern, page or "")
        if match:
            try:
                value = int(match.group(1))
            except (TypeError, ValueError):
                continue
            if value > 0:
                return value
    return 0


def _vk_ajax_headers(host: str) -> dict[str, str]:
    base = host.rstrip("/")
    return {
        "Referer": f"{base}/audio",
        "Origin": base,
        "X-Requested-With": "XMLHttpRequest",
    }


def _vk_host_order(client: _VKHttpClient) -> tuple[str, str]:
    first = (client.vk_host or "https://vk.com").rstrip("/")
    second = "https://vk.ru" if first == "https://vk.com" else "https://vk.com"
    return first, second


def _vk_cookie_jars(token: str = "") -> list[http.cookiejar.CookieJar]:
    jars: list[http.cookiejar.CookieJar] = []
    base = _load_vk_cookies()
    if base is not None:
        jars.append(base)
    if token and "remixsid=" not in token:
        raw = _vk_make_cookie_jar(remixsid=token)
        if raw is not None:
            browser = _load_browser_vk_cookies()
            if browser is not None:
                _vk_merge_missing_cookies(raw, browser)
            jars.append(raw)
    return jars


def _vk_session(
    proxy: str = "", jar: Optional[http.cookiejar.CookieJar] = None
) -> tuple[_VKHttpClient, int]:
    if jar is None:
        jar = _load_vk_cookies()
    if jar is None:
        raise _VKAuthError(tr(_VK_AUTH_HINT))
    client = _VKHttpClient(proxy=proxy, jar=jar)
    last_error: Optional[Exception] = None
    for host in ("https://vk.com", "https://vk.ru"):
        try:
            resp = client.get(f"{host}/audio", timeout=_VK_HTTP_TIMEOUT)
        except _VKHTTPError as exc:
            last_error = exc
            continue
        if resp.status >= 400:
            last_error = _VKHTTPError(f"HTTP {resp.status}")
            continue
        user_id = _vk_extract_user_id(resp.text)
        if user_id > 0:
            client.vk_host = host
            return client, user_id
        last_error = _VKAuthError(tr(_VK_AUTH_HINT))
    if isinstance(last_error, _VKAuthError):
        raise last_error
    if last_error is not None:
        raise last_error
    raise _VKAuthError(tr(_VK_AUTH_HINT))


def _vk_api_call(method: str, params: dict[str, Any], token: str, proxy: str = "") -> dict[str, Any]:
    clean_proxy = (proxy or get_local_proxy_url() or "").strip()
    payload = urlencode({**params, "access_token": token, "v": "5.131"}).encode("utf-8")
    handlers: list[Any] = [] if clean_proxy else [urllib.request.ProxyHandler({})]
    if clean_proxy:
        handlers.append(urllib.request.ProxyHandler(
            {"http": clean_proxy, "https": clean_proxy}))
    opener = urllib.request.build_opener(*handlers)
    errors: list[str] = []
    for host in ("api.vk.com", "api.vk.ru"):
        try:
            req = urllib.request.Request(
                f"https://{host}/method/{method}",
                data=payload,
                headers={
                    "User-Agent": _VK_API_UA,
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                method="POST",
            )
            with opener.open(req, timeout=_VK_HTTP_TIMEOUT) as resp:
                raw = resp.read()
            data = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(data, dict):
                return data
            errors.append(tr("некорректный ответ VK API"))
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
    detail = "; ".join(errors[-2:]) or tr("сервис недоступен")
    return {"error": {"error_code": -1, "error_msg": detail}}


def _vk_item_to_dict(item: dict[str, Any]) -> Optional[dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    owner_id = item.get("owner_id")
    audio_id = item.get("id")
    title = str(item.get("title") or "").strip()
    artist = str(item.get("artist") or "Unknown Artist").strip()
    if not title or owner_id is None or audio_id is None:
        return None
    access_key = str(item.get("access_key") or "").strip()
    url = f"https://vk.ru/audio{owner_id}_{audio_id}"
    if access_key:
        url += f"_{access_key}"
    thumb = ""
    album = item.get("album")
    if isinstance(album, dict) and isinstance(album.get("thumb"), dict):
        t = album["thumb"]
        thumb = str(t.get("photo_600") or t.get("photo_300") or t.get("photo_270") or t.get("photo_135") or "")
    direct = str(item.get("url") or "").strip()
    if direct and "audio_api_unavailable" not in direct:
        _vk_cache_stream(owner_id, audio_id, direct, item)
    return {
        "title": title,
        "artist": artist,
        **metadata(item),
        "duration": _parse_duration(item.get("duration")),
        "url": url,
        "thumbnail": thumb,
        "source": "vk",
    }


def _vk_tuple_to_dict(item: Any) -> Optional[dict[str, Any]]:
    if not _vk_is_audio_tuple(item):
        return None
    try:
        audio_id = int(item[0])
        owner_id = int(item[1])
    except (TypeError, ValueError):
        return None
    title = html.unescape(str(item[3] or "")).strip()
    artist = html.unescape(str(item[4] or "Unknown Artist")).strip()
    if not title:
        return None
    duration = _parse_duration(item[5])
    hashes = str(item[13] or "") if len(item) > 13 else ""
    h_parts = hashes.split("/")
    add_h = h_parts[2] if len(h_parts) > 2 else ""
    url_h = h_parts[5] if len(h_parts) > 5 else (h_parts[3] if len(h_parts) > 3 else "")
    reload_hash = "_".join(part for part in (add_h, url_h) if part)
    thumb = ""
    if len(item) > 14 and isinstance(item[14], str) and item[14].strip():
        pics = [p.strip() for p in item[14].split(",") if p.strip().startswith("http")]
        if pics:
            thumb = pics[-1]
    base_url = f"https://vk.ru/audio{owner_id}_{audio_id}"
    full_url = f"{base_url}?hash={reload_hash}" if reload_hash else base_url
    result = {
        "title": title,
        "artist": artist,
        "duration": duration,
        "url": full_url,
        "thumbnail": thumb,
        "source": "vk",
    }
    stream = _vk_stream_from_tuple(item)
    if stream:
        _vk_cache_stream(owner_id, audio_id, stream, result)
    return result


def _vk_parse_audio_tuples(raw_html: str, limit: int = 0) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_tuple(arr: Any) -> None:
        if limit > 0 and len(results) >= limit:
            return
        item = _vk_tuple_to_dict(arr)
        if item is None:
            return
        key = item["url"].split("?", 1)[0]
        if key in seen:
            return
        seen.add(key)
        results.append(item)

    for match in re.finditer(r'data-audio=(?:"([^"]*)"|\'([^\']*)\')', raw_html or ""):
        raw_attr = match.group(1) or match.group(2) or ""
        try:
            parsed = json.loads(html.unescape(raw_attr))
        except Exception:
            continue
        add_tuple(parsed)

    obj = _vk_parse_json_lenient(raw_html)
    if obj is not None:
        for arr in _vk_collect_tuples(obj):
            add_tuple(arr)
            if limit > 0 and len(results) >= limit:
                break
    return results


def _vk_tracks_from_payload(payload: Any, limit: int) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for arr in _vk_collect_tuples(payload):
        item = _vk_tuple_to_dict(arr)
        if item is None:
            continue
        key = item["url"].split("?", 1)[0]
        if key in seen:
            continue
        seen.add(key)
        results.append(item)
        if len(results) >= limit:
            break
    return results


def _vk_tuple_is_main_result(item: list[Any]) -> bool:
    context = str(item[11]) if len(item) > 11 else ""
    return "search_global_audios" in context and "lyrics" not in context


def _vk_tracks_from_search_payload(payload: Any, limit: int) -> list[dict[str, Any]]:
    """Берёт основные результаты поиска VK, а не блок «Найдено в тексте»."""
    root = payload[1] if isinstance(payload, list) and len(payload) > 1 else None
    data = root
    if isinstance(root, list):
        data = next((item for item in root if isinstance(item, dict)), None)
    if not isinstance(data, dict):
        return _vk_tracks_from_payload(payload, limit)

    blocks: list[dict[str, Any]] = []
    playlist = data.get("playlist")
    if isinstance(playlist, dict):
        blocks.append(playlist)
    playlists = data.get("playlists")
    if isinstance(playlists, list):
        blocks.extend(item for item in playlists if isinstance(item, dict))

    main_tracks: list[dict[str, Any]] = []
    other_tracks: list[dict[str, Any]] = []
    seen_main: set[str] = set()
    seen_other: set[str] = set()
    for block in blocks:
        entries = block.get("list")
        if not isinstance(entries, list):
            continue
        for arr in entries:
            if not _vk_is_audio_tuple(arr):
                continue
            item = _vk_tuple_to_dict(arr)
            if item is None:
                continue
            key = item["url"].split("?", 1)[0]
            if _vk_tuple_is_main_result(arr):
                if key in seen_main:
                    continue
                seen_main.add(key)
                main_tracks.append(item)
            else:
                if key in seen_other:
                    continue
                seen_other.add(key)
                other_tracks.append(item)

    if main_tracks:
        result = list(main_tracks)
        result_keys = {item["url"].split("?", 1)[0] for item in result}
        for item in other_tracks:
            key = item["url"].split("?", 1)[0]
            if key in result_keys:
                continue
            result_keys.add(key)
            result.append(item)
            if len(result) >= limit:
                break
        return result[:limit]
    return other_tracks[:limit]


def _vk_parse_search_response(
    raw_text: str, limit: int
) -> tuple[list[dict[str, Any]], bool]:
    obj = _vk_parse_json_lenient(raw_text)
    if isinstance(obj, dict) and "payload" in obj:
        payload = obj.get("payload")
        if not isinstance(payload, list) or not payload:
            return [], False
        if str(payload[0]) != "0":
            return [], False
        return _vk_tracks_from_search_payload(payload, limit), True
    tracks = _vk_parse_audio_tuples(raw_text, limit=limit)
    return tracks, bool(tracks)


def _vk_short_network_error(exc: Exception) -> str:
    msg = str(exc or "").strip() or type(exc).__name__
    low = msg.lower()
    if "captcha" in low:
        return tr("VK требует проверку (captcha). Войдите на vk.com в браузере заново.")
    if "timed out" in low or "timeout" in low:
        return tr("VK не отвечает (таймаут). Проверьте интернет, VPN или прокси.")
    return tr("VK недоступен: {}", msg[:180])


def _vk_search_web(
    clean_q: str,
    is_home: bool,
    limit: int,
    proxy: str,
    jar: http.cookiejar.CookieJar,
) -> list[dict[str, Any]]:
    client, user_id = _vk_session(proxy=proxy, jar=jar)
    hosts = _vk_host_order(client)

    if is_home:
        for host in hosts:
            try:
                resp = client.get(f"{host}/audio", timeout=_VK_HTTP_TIMEOUT)
                tracks = _vk_parse_audio_tuples(resp.text, limit=limit)
                if tracks:
                    return tracks[:limit]
            except _VKHTTPError:
                pass
            for section in ("music", "my_audios"):
                try:
                    resp = client.post(
                        f"{host}/al_audio.php",
                        data={
                            "act": "section",
                            "section": section,
                            "owner_id": user_id,
                            "is_layer": 0,
                            "claim": 0,
                            "al": 1,
                        },
                        headers=_vk_ajax_headers(host),
                        timeout=_VK_HTTP_TIMEOUT,
                    )
                    tracks = _vk_parse_audio_tuples(resp.text, limit=limit)
                    if tracks:
                        return tracks[:limit]
                except _VKHTTPError:
                    continue
        return []

    errors: list[str] = []
    search_data = {
        "act": "section",
        "section": "search",
        "owner_id": user_id,
        "is_layer": 0,
        "claim": 0,
        "q": clean_q,
        "query_id": str(time.time_ns() // 1000),
        "al": 1,
    }
    for host in hosts:
        try:
            resp = client.post(
                f"{host}/al_audio.php",
                data=search_data,
                headers=_vk_ajax_headers(host),
                timeout=_VK_HTTP_TIMEOUT,
            )
        except _VKHTTPError as exc:
            errors.append(str(exc))
            continue
        if resp.status >= 400:
            errors.append(f"HTTP {resp.status}")
            continue
        text = resp.text
        tracks, ok = _vk_parse_search_response(text, limit)
        if tracks:
            return tracks[:limit]
        if ok:
            return []
        low = text.lower()
        if "captcha" in low:
            errors.append(tr("VK требует проверку (captcha)"))
        elif "login" in (resp.url or "").lower() or "login.vk" in low:
            errors.append(tr("сессия VK не авторизована"))
        else:
            errors.append(tr("VK вернул неожиданный ответ"))

    # Старый мобильный веб-поиск как запасной вариант.
    for host in ("https://m.vk.com", "https://m.vk.ru"):
        try:
            resp = client.get(
                f"{host}/audio",
                params={"act": "search", "q": clean_q},
                timeout=_VK_HTTP_TIMEOUT,
            )
        except _VKHTTPError:
            continue
        tracks = _vk_parse_audio_tuples(resp.text, limit=limit)
        if tracks:
            return tracks[:limit]
    if errors:
        raise _VKHTTPError("; ".join(errors[-2:]))
    return []


def _vk_reload_tuple(
    client: _VKHttpClient,
    owner_id: int,
    audio_id: int,
    hash_value: str = "",
    user_id: int = 0,
) -> Optional[list[Any]]:
    full_id = f"{int(owner_id)}_{int(audio_id)}"
    last_error: Optional[Exception] = None
    for host in _vk_host_order(client):
        attempts = [{
            "act": "reload_audios",
            "al": 1,
            "audio_ids": full_id,
        }]
        if hash_value:
            attempts.insert(0, {
                "act": "reload_audio",
                "al": 1,
                "ids": f"{full_id}_{hash_value}",
            })
        for data in attempts:
            try:
                resp = client.post(
                    f"{host}/al_audio.php",
                    data=data,
                    headers=_vk_ajax_headers(host),
                    timeout=_VK_HTTP_TIMEOUT,
                )
            except _VKHTTPError as exc:
                last_error = exc
                break
            if resp.status >= 400:
                last_error = _VKHTTPError(f"HTTP {resp.status}")
                continue
            obj = _vk_parse_json_lenient(resp.text)
            if obj is None:
                continue
            found = _vk_find_tuple_in_obj(obj, owner_id, audio_id)
            if found is not None:
                return found
    if last_error is not None:
        raise last_error
    return None


def _vk_search_tracks(query: str, limit: int = 15, proxy: str = "") -> list[dict]:
    global _LAST_VK_ERROR
    _LAST_VK_ERROR = ""
    clean_q = (query or "").strip()
    token = _get_vk_token()
    is_home = (
        not clean_q
        or clean_q.lower() in ("*", "моя музыка", "my", "vk", "audio")
        or clean_q.lower().rstrip("/") in ("https://vk.ru/audio", "https://vk.com/audio")
    )

    api_error = ""
    if token and "remixsid=" not in token:
        if is_home:
            data = _vk_api_call("audio.get", {"count": limit}, token, proxy=proxy)
        else:
            data = _vk_api_call("audio.search", {"q": clean_q, "count": limit, "auto_complete": 1}, token, proxy=proxy)
        if "error" in data:
            api_error = str(data["error"].get("error_msg") or tr("Ошибка VK API"))
        else:
            response = data.get("response")
            if isinstance(response, dict):
                items = response.get("items") or []
            elif isinstance(response, list):
                items = response
            else:
                items = []
            out = [d for d in (_vk_item_to_dict(it) for it in items) if d is not None]
            return out[:limit]

    last_exc: Optional[Exception] = None
    for jar in _vk_cookie_jars(token):
        try:
            return _vk_search_web(clean_q, is_home, limit, proxy, jar)
        except _VKAuthError:
            continue
        except Exception as exc:
            last_exc = exc
            continue

    if last_exc is not None:
        _LAST_VK_ERROR = _vk_short_network_error(last_exc)
        if api_error:
            _LAST_VK_ERROR = f"VK API: {api_error}. {_LAST_VK_ERROR}"[:500]
        return []
    if api_error:
        _LAST_VK_ERROR = f"VK API: {api_error}. {tr(_VK_AUTH_HINT)}"[:500]
    else:
        _LAST_VK_ERROR = tr(_VK_AUTH_HINT)
    return []


def vk_ids(url):
    from urllib.parse import unquote
    match = _VK_AUDIO_URL_RE.search(unquote(url or ""))
    return (int(match[1]), int(match[2])) if match else None


def take_vk_stream(url):
    ids = vk_ids(url)
    if ids:
        with _VK_STREAM_LOCK:
            stream = _vk_cached_stream(*ids)
            _VK_STREAM_CACHE.pop(_vk_stream_cache_key(*ids), None)
            return stream


def _vk_get_stream_url(track_url: str, proxy: str = "") -> dict:
    global _LAST_VK_ERROR
    _LAST_VK_ERROR = ""
    empty_result = {
        "stream_url": "",
        "title": "",
        "artist": "",
        "duration": 0,
        "thumbnail": "",
    }
    from urllib.parse import unquote
    m = _VK_AUDIO_URL_RE.search(unquote(track_url or ""))
    if not m:
        return {**empty_result, "error": tr("Неверная ссылка на трек VK")}
    owner_id, audio_id, access_key = m.group(1), m.group(2), m.group(3) or ""
    try:
        owner_int, audio_int = int(owner_id), int(audio_id)
    except (TypeError, ValueError):
        return {**empty_result, "error": tr("Неверная ссылка на трек VK")}
    query_hash = parse_qs(urlparse(track_url).query).get("hash", [""])[0]
    hash_value = (query_hash or access_key or "").strip()

    cached = _vk_cached_stream(owner_int, audio_int)
    if cached:
        return cached

    token = _get_vk_token()
    api_error = ""

    if token and "remixsid=" not in token:
        full_id = f"{owner_id}_{audio_id}_{access_key}" if access_key else f"{owner_id}_{audio_id}"
        data = _vk_api_call("audio.getById", {"audios": full_id}, token, proxy=proxy)
        if "error" in data:
            api_error = str(data["error"].get("error_msg") or tr("Ошибка VK API"))
        else:
            resp_list = data.get("response") or []
            item = resp_list[0] if isinstance(resp_list, list) and resp_list else None
            if not isinstance(item, dict):
                api_error = tr("трек VK не найден")
            else:
                stream = str(item.get("url") or "").strip()
                if not stream.startswith(("http://", "https://")) or "audio_api_unavailable" in stream:
                    api_error = tr("VK не вернул ссылку на аудио")
                else:
                    d = _vk_item_to_dict(item) or {}
                    result = {
                        "stream_url": stream,
                        "title": d.get("title") or "",
                        "artist": d.get("artist") or "Unknown Artist",
                        "duration": d.get("duration") or 0,
                        "thumbnail": d.get("thumbnail") or "",
                    }
                    _vk_cache_stream(owner_int, audio_int, stream, result)
                    return result

    last_exc: Optional[Exception] = None
    found_tuple: Optional[list[Any]] = None
    user_id = 0
    for jar in _vk_cookie_jars(token):
        try:
            client, user_id = _vk_session(proxy=proxy, jar=jar)
            found_tuple = _vk_reload_tuple(
                client, owner_int, audio_int, hash_value=hash_value, user_id=user_id)
        except _VKAuthError:
            continue
        except Exception as exc:
            last_exc = exc
            continue
        if found_tuple is None:
            last_exc = _VKHTTPError(tr("VK не вернул аудиоданные трека"))
            continue
        stream = _vk_stream_from_tuple(found_tuple, user_id=user_id)
        if not stream:
            last_exc = _VKHTTPError(tr("VK не отдал ссылку на аудио (трек может быть недоступен)"))
            continue
        d = _vk_tuple_to_dict(found_tuple) or {}
        result = {
            "stream_url": stream,
            "title": d.get("title") or "",
            "artist": d.get("artist") or "Unknown Artist",
            "duration": d.get("duration") or 0,
            "thumbnail": d.get("thumbnail") or "",
        }
        _vk_cache_stream(owner_int, audio_int, stream, result)
        return result

    if last_exc is not None:
        msg = _vk_short_network_error(last_exc)
        if api_error:
            msg = f"VK API: {api_error}. {msg}"
    elif api_error:
        msg = f"VK API: {api_error}. {tr(_VK_AUTH_HINT)}"
    else:
        msg = tr(_VK_AUTH_HINT)
    _LAST_VK_ERROR = msg[:500]
    return {**empty_result, "error": msg}


def _vk_get_mix_tracks(seed_query: str, limit: int = 15, proxy: str = "") -> list[dict]:
    tracks = _vk_search_tracks(seed_query, limit=limit, proxy=proxy)
    if tracks:
        return tracks
    return _vk_search_tracks("https://vk.ru/audio", limit=limit, proxy=proxy)


# ---------------------------------------------------------------- ЗАГРУЗКИ


class _DownloadCancelled(Exception):
    """Пользователь остановил скачивание."""


def soundcloud_likes_url(profile_or_likes: str) -> str:
    """Приводит ссылку на профиль SoundCloud к странице лайков."""
    raw = (profile_or_likes or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw.lstrip("/")
    parsed = urlparse(raw)
    if (parsed.netloc or "").lower() not in (
            "soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"):
        return ""
    parts = [part for part in (parsed.path or "").split("/") if part]
    if not parts:
        return ""
    user = parts[0]
    if len(parts) == 1 or (len(parts) == 2 and parts[1].lower() == "likes"):
        return f"https://soundcloud.com/{user}/likes"
    return ""


def get_soundcloud_likes(profile_or_likes: str, proxy: str = "") -> list[dict]:
    """Все лайкнутые треки SoundCloud со страницы профиля.

    Возвращает список словарей в том же формате, что и search_tracks
    (плюс ключ ``id``), либо пустой список при любой ошибке.
    """
    likes_url = soundcloud_likes_url(profile_or_likes)
    if not likes_url:
        return []
    try:
        info = _extract_info(
            likes_url,
            {
                "extract_flat": "in_playlist",
                "ignoreerrors": True,
                "noplaylist": False,
            },
            proxy=proxy,
        )
    except Exception as exc:
        logger.debug("get_soundcloud_likes error: %s", exc)
        return []

    results: list[dict] = []
    seen: set[str] = set()
    for entry in info.get("entries") or []:
        normalized = _normalize_track_entry(entry, "soundcloud")
        if normalized is None:
            continue
        track_id = str(entry.get("id") or "").strip()
        if track_id:
            normalized["id"] = track_id
        if normalized["url"] in seen:
            continue
        seen.add(normalized["url"])
        results.append(normalized)
    return results


def download_audio(
    track_url: str,
    target_dir: str,
    proxy: str = "",
    progress_cb=None,
    should_stop=None,
) -> str:
    """Скачивает один трек в target_dir, возвращает путь к файлу.

    ``progress_cb`` получает словари yt-dlp (downloading/finished).
    ``should_stop`` — функция без аргументов; True прерывает загрузку.
    Пустая строка — скачать не удалось.
    """
    clean_url = (track_url or "").strip()
    if not clean_url:
        return ""
    folder = os.path.abspath(target_dir or "")
    if not folder:
        return ""
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        logger.debug("download_audio mkdir error: %s", exc)
        return ""

    from library_store import ARCHIVE, archived, safe_file

    def hook(status):
        if should_stop is not None and should_stop():
            raise _DownloadCancelled()
        if progress_cb is not None:
            try:
                progress_cb(status)
            except Exception:
                pass

    options = {
        "format": "bestaudio/best",
        "noplaylist": True,
        "windowsfilenames": True,
        "noprogress": True,
        "skip_unavailable_fragments": False,
        "overwrites": False,
        "progress_hooks": [hook],
    }

    try:
        import yt_dlp
        # yt-dlp считает существующий файл готовым даже при размере 0 байт.
        # Загружаем в отдельную папку на том же диске, затем публикуем целиком.
        with tempfile.TemporaryDirectory(dir=folder, prefix=".keyoko-") as staging:
            options["outtmpl"] = os.path.join(
                staging, "%(uploader,artist|Unknown Artist)s - %(title)s [%(id)s].%(ext)s")
            with yt_dlp.YoutubeDL(_build_ydl_opts(options, proxy=proxy)) as ydl:
                info = ydl.extract_info(clean_url, download=True)
                if not isinstance(info, dict):
                    return ""
                paths = [item.get("filepath") for item in info.get("requested_downloads") or []]
                paths.append(ydl.prepare_filename(info))
            source = next((p for path in paths if (p := safe_file(staging, path))), None)
            if not source or (should_stop and should_stop()):
                return ""
            target = Path(folder) / source.name
            if target.exists():
                target = target.with_name(f"{Path(staging).name.removeprefix('.keyoko-')} - {source.name}")
            source.rename(target)
    except _DownloadCancelled:
        raise
    except Exception as exc:
        logger.debug("download_audio error (%s): %s", clean_url, exc)
        return ""
    if not safe_file(folder, target):
        return ""
    tid = str(info.get("id") or "")
    provider = str(info.get("extractor_key") or "").lower()
    if tid and provider and not any(c.isspace() for c in tid+provider):
        try:
            if (provider, tid) not in archived(folder):
                with open(Path(folder) / ARCHIVE, "a", encoding="utf-8") as handle:
                    handle.write(f"{provider} {tid}\n")
        except OSError as exc:
            logger.warning("Не удалось обновить архив загрузок: %s", exc)
    return str(target)


if __name__ == "__main__":
    test_query = "lofi beats"
    print(f"=== network_engine self-test (query={test_query!r}) ===")
    print(f"local_proxy: {get_local_proxy_url() or 'NONE'}")

    for src in ("youtube", "soundcloud"):
        t0 = time.perf_counter()
        found = search_tracks(test_query, source=src, limit=5)
        dt = time.perf_counter() - t0
        print(f"\n[{src}] search time={dt:.2f}s | found={len(found)}")
        for idx, tr in enumerate(found, 1):
            print(
                f"  {idx}. {tr['title']} - {tr['artist']} "
                f"({tr['duration']}s) | {tr['url']}"
            )
        if found:
            t1 = time.perf_counter()
            stream_info = get_stream_url(found[0]["url"])
            dt_stream = time.perf_counter() - t1
            has_url = bool(stream_info.get("stream_url"))
            print(
                f"[{src}] stream time={dt_stream:.2f}s | ok={has_url} | "
                f"title={stream_info.get('title')!r}"
            )
