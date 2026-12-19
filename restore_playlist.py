# -*- coding: utf-8 -*-
"""restore_playlist.py — разовое восстановление плейлиста Default.

Собирает «найденные» треки из history конфига, сверяет их с загрузками
в папке загрузок (.soundcloud_downloads.txt + файлы .m4a/.mp3)
и возвращает их в плейлист Default, не трогая логику работы
с онлайн-ссылками. Сохраняет конфиг атомарно (tmp -> os.replace)
и делает бэкап, если в конфиге есть треки.
"""

import json
import os
import sys

from common import downloads_dir

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "music_player_config.json")
CONFIG_BAK_FILE = CONFIG_FILE + ".bak"
CONFIG_TMP_FILE = CONFIG_FILE + ".tmp"



def load_config():
    if not os.path.exists(CONFIG_FILE):
        return None
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, dict) else None


def save_config(data):
    from library_store import save_config as persist
    persist(CONFIG_FILE, data)


def detect_source(url, fallback="youtube"):
    if isinstance(url, str):
        low = url.lower()
        if "soundcloud.com" in low:
            return "soundcloud"
        if "vk.ru/" in low or "vk.com/" in low:
            return "vk"
    return fallback or "youtube"


def normalize(entry):
    """Приводит запись history/плейлиста к виду трека плейлиста."""
    if not isinstance(entry, dict):
        return None
    url = str(entry.get("url") or "").strip()
    if not url:
        return None
    title = str(entry.get("title") or "").strip() or "Без названия"
    track = {
        "title": title,
        "url": url,
        "source": detect_source(url, entry.get("source") or "youtube"),
    }
    for key in ("uploader", "duration"):
        value = entry.get(key)
        if value:
            track[key] = str(value)
    return track


def scanned_downloads(folder):
    """Возвращает (ids, files): id из .soundcloud_downloads.txt и список имён файлов."""
    ids = set()
    files = []
    try:
        archive = os.path.join(folder, ".soundcloud_downloads.txt")
        if os.path.exists(archive):
            with open(archive, "r", encoding="utf-8") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) == 2:
                        ids.add(parts[1])
    except OSError:
        pass
    try:
        for name in os.listdir(folder):
            if name.lower().endswith((".m4a", ".mp3", ".webm", ".ogg", ".opus")):
                files.append(name)
    except OSError:
        pass
    return ids, files


def main():
    config = load_config()
    if config is None:
        print("Конфиг не найден:", CONFIG_FILE)
        return 1

    playlists = config.get("playlists")
    if not isinstance(playlists, dict):
        playlists = {}
        config["playlists"] = playlists

    # 1. Собираем «найденные» треки из history (хронологически).
    history = config.get("history")
    history_entries = [e for e in (history or []) if isinstance(e, dict)]
    # history хранится «новые сверху» (ts убывает) — сортируем по возрастанию ts.
    history_entries.sort(key=lambda e: e.get("ts") or 0)

    found = []          # итоговый список в порядке добавления
    seen = set()        # url, уже добавленные

    for entry in history_entries:
        track = normalize(entry)
        if track is None or track["url"] in seen:
            continue
        seen.add(track["url"])
        found.append(track)

    current = playlists.get("Default") or []
    existing = {t["url"] for t in current}
    playlists["Default"] = current + [t for t in found if t["url"] not in existing]
    if "current_playlist" not in config or config.get("current_playlist") not in playlists:
        config["current_playlist"] = "Default"

    # 2. Сверка с загрузками (для отчёта).
    folder = downloads_dir(config)
    ids, files = scanned_downloads(folder)
    matched = 0
    for track in found:
        title = track.get("title", "").lower()
        uploader = track.get("uploader", "").lower()
        for name in files:
            low = name.lower()
            if title and title in low:
                matched += 1
                break
            if uploader and uploader in low:
                matched += 1
                break

    save_config(config)

    print(f"Плейлист Default восстановлен: {len(found)} трек(ов) из history.")
    print(f"Скачано файлов в {folder}: {len(files)} "
          f"(в архиве id: {len(ids)}).")
    print(f"Совпало с загрузками по названию/исполнителю: {matched}.")
    print("Бэкап:", CONFIG_BAK_FILE if os.path.exists(CONFIG_BAK_FILE) else "нет")
    return 0


if __name__ == "__main__":
    sys.exit(main())
