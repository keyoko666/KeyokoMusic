"""Persistent recommendation exclusions. Workers read immutable index snapshots."""
import json
import re
import unicodedata
from pathlib import Path

from library_store import atomic_write, identity


def clean(text):
    text = unicodedata.normalize("NFKC", str(text or "")).casefold()
    text = re.sub(r"\([^()]*\)|\[[^\]]*\]|\{[^}]*\}|#\w+", " ", text)
    text = re.sub(r"\b(?:official\s+)?(?:music video|video clip|video|lyrics?|audio|клип|текст песни)\s*$", "", text)
    return " ".join(re.findall(r"[^\W_]+", text))


def pair(track, title):
    artist = track.get("artist") or track.get("uploader") or track.get("channel") or ""
    parts = re.split(r"\s+[-–—|]\s+|[–—]", str(title or ""), maxsplit=1)
    if len(parts) == 2 and clean(parts[1]):
        artist, title = parts
    artist = re.sub(r"(?i)(?:\s*-\s*topic|\s*vevo|\s+official)$", "", str(artist).strip())
    return clean(artist), clean(title)


def identifiers(track):
    url = identity(track.get("url"))
    if url:
        yield ("url", url)
    provider = track.get("source")
    number = track.get("id") or track.get("provider_id")
    if provider and number:
        yield ("id", provider, str(number))
    for title in (track.get("title"), track.get("original_title")):
        if title:
            artist, name = pair(track, title)
            if artist and name:
                yield ("song", artist, name)


def artist_key(value):
    name = unicodedata.normalize("NFKC", str(value or "")).casefold()
    name = re.sub(r"(?:\s*[-–—]\s*topic|\s+official)$", "", name.strip())
    return " ".join(name.split())


class BlockedArtists:
    def __init__(self, config_path):
        self.path = Path(config_path).with_name("blocked_artists.json")
        self.read_error = False
        self.rows = frozenset()
        try:
            rows = json.loads(self.path.read_text("utf-8-sig"))
            if not isinstance(rows, list) or not all(isinstance(r, str) for r in rows):
                raise ValueError
            self.rows = frozenset(map(artist_key, rows)) - {""}
        except FileNotFoundError:
            pass
        except (ValueError, OSError):
            self.read_error = True

    def _save(self, names):
        if self.read_error:
            raise OSError("Unreadable blocked_artists.json")
        atomic_write(self.path, json.dumps(sorted(names), ensure_ascii=False, indent=2))
        self.rows = names

    def add(self, name):
        key = artist_key(name)
        if key and key not in self.rows:
            self._save(self.rows | {key})

    def remove(self, name):
        self._save(self.rows - {artist_key(name)})

    def matches(self, track):
        names = self.rows
        if not names:
            return False
        credits = [track.get(k) for k in ("artist", "uploader", "channel")]
        for field in ("title", "original_title"):
            parts = re.split(r"\s+[-–—|]\s+", str(track.get(field) or ""), maxsplit=1)
            if len(parts) == 2:
                credits.append(parts[0])
        for credit in credits:
            key = artist_key(credit)
            if key in names or (key.endswith("vevo") and key[:-4].strip() in names):
                return True
            if any(part in names for part in re.split(r"\s+(?:feat\.?|ft\.?|featuring|&|x)\s+|,\s+", key)):
                return True
        return False


class BlockedTracks:
    def __init__(self, config_path):
        self.artists = BlockedArtists(config_path)
        self.path = Path(config_path).with_name("blocked_tracks.json")
        self.read_error = False
        try:
            rows = json.loads(self.path.read_text("utf-8-sig"))
            if not isinstance(rows, list) or not all(isinstance(t, dict) and isinstance(t.get("url"), str) for t in rows):
                raise ValueError
            self._set(rows)
        except FileNotFoundError:
            self._set([])
        except (ValueError, TypeError, OSError):
            self.read_error = True
            self._set([])

    def _set(self, rows):
        self.keys = frozenset(key for row in rows for key in identifiers(row))
        self.rows = rows

    def matches(self, track):
        return self.artists.matches(track) or self.track_matches(track)

    def track_matches(self, track):
        keys = self.keys
        return bool(keys) and any(key in keys for key in identifiers(track))

    def allowed(self, tracks):
        return [t for t in tracks if isinstance(t, dict) and not self.matches(t)]

    def _save(self, rows):
        atomic_write(self.path, json.dumps(rows, ensure_ascii=False, indent=2))
        self._set(rows)
        self.read_error = False

    def add(self, track):
        if self.read_error:
            raise OSError("Unreadable blocked_tracks.json")
        if self.track_matches(track):
            return
        artist, title = pair(track, track.get("title"))
        row = dict(url=track["url"], source=track.get("source"), artist=artist, title=title,
                   id=track.get("provider_id") or track.get("id") or "",
                   original_title=track.get("original_title") or track.get("title"))
        self._save([*self.rows, row])

    def remove(self, row):
        if row in self.rows:
            rows = self.rows.copy()
            rows.remove(row)
            self._save(rows)

    def clear(self):
        self._save([])
