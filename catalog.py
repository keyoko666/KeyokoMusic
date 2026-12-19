"""Shared provider metadata, kept independent of Qt for isolated network jobs."""
import re


def artist_name(value):
    return re.sub(r"\s*[-–—]\s*Topic\s*$", "", str(value or ""), flags=re.I).strip()


def details(track):
    return {k: track[k] for k in ("album", "album_id", "official", "plays", "avatar", "year")
            if track.get(k)}


def metadata(entry):
    user = entry.get("user")
    user = user if isinstance(user, dict) else {}
    album = entry.get("album")
    channel = entry.get("channel") or entry.get("uploader") or ""
    return details(dict(
        album=album.get("title") if isinstance(album, dict) else album,
        official=bool(entry.get("channel_is_verified") or entry.get("is_verified")
                      or entry.get("verified") or entry.get("main_artists")
                      or user.get("verified") or re.search(r"- Topic$|VEVO$", channel, re.I)),
        avatar=user.get("avatar_url") or entry.get("avatar_url"),
        year=entry.get("release_year") or entry.get("year"),
        plays=entry.get("view_count") or entry.get("playback_count") or entry.get("plays")))


def priority(track):
    artist = track.get("uploader") or track.get("artist") or ""
    text = artist + " " + (track.get("title") or "")
    if re.search(r"\b(cover|кавер|nightcore|sped[\s-]*up|slowed|reupload|перезалив|fan(?:page|made)?|unofficial)\b", text, re.I):
        return -1
    if track.get("official") or re.search(r"- Topic$|VEVO$", artist, re.I):
        return 2
    return int(bool(re.search(r"\bofficial\b", artist, re.I)))


def play_count(row):
    raw = str(row.get("plays") or row.get("views") or 0).upper().replace(",", "")
    match = re.search(r"([\d.]+)\s*([KMB]?)", raw)
    try:
        return float(match[1]) * 1000 ** " KMB".index(match[2]) if match else 0
    except ValueError:
        return 0


def image_url(obj):
    return (obj.get("thumbnails") or [{}])[-1].get("url", "")


def music_track(row, name, release=None):
    vid = row.get("videoId")
    album = release or row.get("album") or {}
    return dict(id=vid, title=row["title"], uploader=name, source="youtube",
                url="https://www.youtube.com/watch?v=" + vid, official=True,
                album=album.get("name") or album.get("title") or "",
                album_id=album.get("id") or album.get("browseId") or "",
                thumbnail=image_url(row) or image_url(album),
                duration=row.get("duration") or "", plays=play_count(row))


def music_catalog(name, album, browse_id, proxy, cancelled):
    from functools import partial
    import requests
    from ytmusicapi import YTMusic

    with requests.Session() as session:
        session.request = partial(session.request, timeout=(3, 5))
        api = YTMusic(requests_session=session, proxies=proxy)
        if album:
            if not browse_id:
                hits = api.search(name + " " + album, filter="albums")
                browse_id = next((h["browseId"] for h in hits
                                  if h["title"].casefold() == album.casefold()
                                  and any(a["name"].casefold() == name.casefold()
                                          for a in h.get("artists") or [])), None)
            if not browse_id or cancelled():
                return [], [], ""
            result = api.get_album(browse_id)
            result["browseId"] = browse_id
            return ([music_track(r, name, result) for r in result["tracks"] if r.get("videoId")],
                    [], image_url(result))

        hits = api.search(name, filter="artists")
        channel = next((h["browseId"] for h in hits
                        if artist_name(h.get("artist")).casefold() == name.casefold()), None)
        if not channel or cancelled():
            return [], [], ""
        profile = api.get_artist(channel)
        songs = profile.get("songs") or {}
        rows = songs.get("results", [])
        if songs.get("browseId") and not cancelled():
            try:
                rows = api.get_playlist(songs["browseId"], limit=30)["tracks"][:30] or rows
            except Exception:
                pass  # Keep the artist page preview if the full playlist is private.
        tracks = [music_track(r, name) for r in rows if r.get("videoId")]
        releases = [dict(r, section=key) for key in ("albums", "singles")
                    for r in (profile.get(key) or {}).get("results", []) if r.get("browseId")]
        for row in (profile.get("related") or {}).get("results", []):
            if row.get("title"):
                releases.append(dict(row, section="related"))
        return tracks, releases, image_url(profile)


def unique_artists(rows):
    chosen = {}
    for row in rows:
        name = artist_name(row.get("uploader") or row.get("artist"))
        key = " ".join(name.casefold().split())
        if not key or key in ("unknown artist", "неизвестный исполнитель"):
            continue
        candidate = dict(row, uploader=name)
        if priority(row) == 2:
            candidate["official"] = True
        old = chosen.get(key)
        if old:
            if priority(old) >= priority(candidate):
                old["avatar"] = old.get("avatar") or candidate.get("avatar")
                continue
            candidate["avatar"] = candidate.get("avatar") or old.get("avatar")
        chosen[key] = candidate
    return sorted(chosen.values(), key=priority, reverse=True)
