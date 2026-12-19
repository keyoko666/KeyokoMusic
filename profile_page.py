"""Artist and album browser with independent navigation and playback queues."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
import time

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import (QHBoxLayout, QListWidgetItem, QPushButton, QScrollArea,
                             QVBoxLayout, QWidget)
from blocked_tracks import artist_key
from catalog import artist_name, music_catalog, play_count, priority
from common import requests_proxies, yt_video_id
from locales import tr
from translation_ui import bind
from widgets import Artwork, IconButton, SongCard, StarButton, short_label
from common import get_config
from catalog import image_url
from widgets import GlassCard, _source_label
import workers


class Tile(GlassCard):
    theme_tint = True
    def __init__(self, title, caption, side, activate, avatar=False, horizontal=False):
        super().__init__()
        self.activate = activate
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QHBoxLayout(self) if horizontal else QVBoxLayout(self)
        self.art = Artwork(side, name=title)
        self.art.setProperty("avatar", avatar)
        layout.addWidget(self.art, 0, Qt.AlignmentFlag.AlignCenter)
        text = QVBoxLayout()
        text.addWidget(short_label(title, "TrackTitle"))
        if caption:
            text.addWidget(short_label(caption, "TrackArtist"))
        layout.addLayout(text, 1)
        if not horizontal:
            self.setFixedWidth(side + 24)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.pos()):
            self.activate()


class ProfileScroll(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.viewport().setAutoFillBackground(False)

    def setWidget(self, panel):
        super().setWidget(panel)
        # QScrollArea.setWidget enables palette filling on each new panel.
        panel.setAutoFillBackground(False)
        panel.setStyleSheet("QWidget#profileContent { background: transparent; }")
        panel.setObjectName("profileContent")


def strip(layout, tiles, side):
    area = ProfileScroll()
    area.setFixedHeight(side + 104)
    panel = QWidget()
    row = QHBoxLayout(panel)
    row.setContentsMargins(0, 0, 0, 0)
    for tile in tiles:
        row.addWidget(tile)
    row.addStretch()
    area.setWidget(panel)
    layout.addWidget(area)



class Lookup(QThread):
    ready = pyqtSignal(int, object)

    def __init__(self, generation, key, album_id):
        super().__init__()
        self.generation, self.key, self.album_id = generation, key, album_id

    def provider(self, name, album, source):
        hits = workers.network_call(workers.search_tracks, (name+" "+album).strip(), source,
                                    limit=30, timeout=9, cancel=self.isInterruptionRequested)
        tracks = []
        for hit in hits or []:
            artist = hit.get("artist") or hit.get("uploader")
            if artist_name(artist).casefold() != name.casefold():
                continue
            if album and (hit.get("album") or "").casefold() != album.casefold():
                continue
            tracks.append(dict(hit, uploader=artist))
        return tracks, [], next((t["avatar"] for t in tracks if t.get("avatar") and priority(t)>0), "")

    def run(self):
        name, album, source = self.key
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(music_catalog, name, album, self.album_id,
                                requests_proxies(), self.isInterruptionRequested)]
            if not self.album_id and source in workers.ALL_SOURCES:
                jobs.append(pool.submit(self.provider, name, album, source))
            results = {}
            for completed, future in enumerate(as_completed(jobs), 1):
                if self.isInterruptionRequested():
                    return
                try:
                    results[jobs.index(future)] = future.result()
                except Exception as exc:
                    logging.getLogger("keyoko").debug("Catalog: %s", type(exc).__name__)
                ordered = [results[i] for i in sorted(results)]
                rows = [t for tracks, _, _ in ordered for t in tracks]
                if album and results.get(0, ([],))[0]:
                    rows = results[0][0]
                self.ready.emit(self.generation, (rows, [r for _, rs, _ in ordered for r in rs],
                                next((pic for _, _, pic in ordered if pic), ""), completed == len(jobs)))


class Song(SongCard):
    theme_tint = True
    def __init__(self, page, track, index):
        super().__init__()
        self.page, self.owner = page, page.owner
        self.item = QListWidgetItem()
        self.data = dict(track, index=index)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = self.build_row(self.owner._search_thumb(track["url"]))
        layout.setSpacing(5)
        layout.itemAt(3).widget().hide()
        layout.itemAt(4).widget().setFixedWidth(54)
        star = StarButton(self.owner, self.data)
        star.clicked.connect(lambda: (self.owner.toggle_star(self.data), star.refresh()))
        layout.addWidget(star)
        block = IconButton("broken_star", 34, object_name="Transport")
        bind(block, tr("Больше не предлагать"), "setToolTip")
        block.clicked.connect(lambda: page.block(self.data))
        layout.addWidget(block)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.page.play(self.data)


class ProfilePage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.history = []
        self.cache = {}
        self.generation = 0
        self.cards = []
        self.key = None
        self.lookup = None
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        back = bind(QPushButton(), tr("← Назад"))
        back.clicked.connect(self.back)
        back.setObjectName("Source")
        layout.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        self.picture = Artwork(154)
        header.addWidget(self.picture)
        info = QVBoxLayout()
        header.addLayout(info, 1)
        self.kind = short_label(tr("Исполнитель"), "Tiny")
        self.title = short_label("", "NowTitle")
        self.stats = short_label("", "TrackArtist")
        for label in (self.kind, self.title, self.stats):
            info.addWidget(label)
        actions = QHBoxLayout()
        info.addLayout(actions)
        self.listen, self.wave, self.follow = QPushButton(), QPushButton(), QPushButton()
        for button, label in ((self.listen, "Слушать"), (self.wave, "В волну"), (self.follow, "Подписаться")):
            button.setObjectName("Accent" if button == self.listen else "Source")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            actions.addWidget(bind(button, tr(label)))
        self.dislike = IconButton("broken_star", 38, object_name="Transport")
        bind(self.dislike, tr("Не рекомендовать исполнителя"), "setToolTip")
        self.dislike.clicked.connect(lambda: self.owner.block_artist(self.key[0]))
        actions.addWidget(self.dislike)
        actions.addStretch()
        self.listen.clicked.connect(lambda: self.play(self.tracks[0]))
        self.wave.clicked.connect(self.start_radio)
        self.follow.clicked.connect(self.toggle_follow)
        self.artwork = {}
        layout.addLayout(header)
        self.scroll = ProfileScroll()
        layout.addWidget(self.scroll)

    def refresh_block(self):
        if self.key:
            name, album, _ = self.key
            hidden = artist_key(name) in self.owner.blocked.artists.rows
            self.dislike.setVisible(not album)
            self.dislike.set_active(hidden)
            self.dislike.setEnabled(bool(name) and not hidden)
            self.wave.setEnabled(not hidden)

    def start_radio(self):
        get_config().data["wave_artist"] = self.key[0]
        self.owner.start_wave()

    def toggle_follow(self):
        cfg = get_config()
        followed = cfg.data.setdefault("followed_artists", {})
        key = self.key[0].casefold()
        if key in followed:
            del followed[key]
        else:
            followed[key] = dict(uploader=self.key[0], source=self.key[2])
        cfg.save()
        self.update_follow()

    def update_follow(self):
        active = self.key[0].casefold() in get_config().data.get("followed_artists", {})
        bind(self.follow, tr("Вы подписаны" if active else "Подписаться"))

    def open(self, track, album=False, returning=False):
        name = artist_name(track.get("uploader"))
        key = (name, track.get("album", "") if album else "", track.get("source", "youtube"))
        stack = self.owner.root_stack
        if stack.currentWidget() != self:
            self.history.clear()
            self.previous = stack.currentIndex()
        elif not returning:
            if key == self.key:
                return
            self.history.append((self.seed, bool(self.key[1]), self.scroll.verticalScrollBar().value()))
        self.generation += 1
        if self.lookup in self.owner._threads:
            self.lookup.requestInterruption()
        self.scroll.verticalScrollBar().setValue(0)
        self.key, self.seed = key, track
        self.refresh_block()
        self.kind.setVisible(not album)
        self.picture.setProperty("avatar", not album)
        self.update_follow()
        self.picture.name = name
        self.picture.setPixmap(None)
        bind(self.title, " · ".join(filter(None, (key[1], name))), "set_full_text")
        stack.setCurrentWidget(self)
        expiry, data = self.cache.get(key, (0, None))
        if expiry > time.monotonic():
            self.render(data)
            return
        self.render(([], [], ""), loading=True)
        self.lookup = Lookup(self.generation, key, track.get("album_id") if album else "")
        self.lookup.ready.connect(self.receive, Qt.ConnectionType.QueuedConnection)
        self.owner._keep_thread(self.lookup)

    def receive(self, generation, result):
        if generation != self.generation or self.owner._shutdown_pending:
            return
        data = result[:3]
        if not result[3] and not data[0]:
            return
        if result[3] and (data[0] or data[1]):
            if len(self.cache) >= 64:
                self.cache.pop(next(iter(self.cache)))
            self.cache[self.key] = (time.monotonic()+1800, data)
        self.render(data)

    def back(self):
        if self.history:
            seed, album, offset = self.history.pop()
            self.open(seed, album, returning=True)
            self.scroll.verticalScrollBar().setValue(offset)
        else:
            self.generation += 1
            if self.lookup in self.owner._threads:
                self.lookup.requestInterruption()
            self.owner.root_stack.setCurrentIndex(self.previous)

    def play(self, track):
        self.owner._search_queue = list(self.tracks)
        self.owner._search_queue_active = True
        self.owner._queue_request = None
        self.owner.play_url(track["url"], track["title"], track["source"],
                            track.get("thumbnail", ""), track["uploader"], provider_id=track.get("id", ""))

    def block(self, track):
        self.owner.block_track(track)
        if self.owner.blocked.track_matches(track):
            queue = self.owner._search_queue
            queue[:] = [t for t in queue if not self.owner.blocked.track_matches(t)]
            self.render(self.data)

    def refresh_cover(self, key, pixmap):
        for art in self.artwork.get(key, []):
            art.setPixmap(pixmap)
        for card in self.cards:
            if self.owner._thumb_key(card.data["url"]) == key:
                card.refresh_cover(pixmap)

    def render(self, data, loading=False):
        self.data = data
        rows, albums, picture = data
        name, album, source = self.key
        local = [self.seed, *self.owner.search_page.track_data(), *self.owner._search_queue]
        if album:
            local.extend(self.cache.get((name, "", source), (0, ([],)))[1][0])
        candidates = list(rows)
        if not album or not rows:
            candidates.extend(dict(t, daily=None) for t in local if t.get("url")
                              and artist_name(t.get("uploader")).casefold() == name.casefold()
                              and (not album or t.get("album") == album))
        if not album:
            candidates.sort(key=lambda t: (priority(t) >= 0, priority(t) == 2, play_count(t)), reverse=True)
        unique = {}
        for t in candidates:
            if self.owner.blocked.track_matches(t):
                continue
            unique.setdefault(t["url"], t)
        self.tracks = list(unique.values())
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.cards = []
        images = []
        self.artwork = {}
        self.listen.setEnabled(bool(self.tracks))
        bind(self.stats, tr("{} · треков: {}", _source_label(source), len(self.tracks)), "set_full_text")

        def load(art, url):
            if url:
                key = "profile:" + url
                self.artwork.setdefault(key, []).append(art)
                art.setPixmap(self.owner._small_thumb_pixmap(key))
                images.append((key, url))

        load(self.picture, picture or self.seed.get("thumbnail" if album else "avatar"))

        def heading(value, parent=layout):
            label = short_label(tr(value), "TrackTitle")
            label.setMinimumHeight(30)
            parent.addWidget(label)

        def songs(tracks, parent=layout, start=0):
            for i, t in enumerate(tracks, start):
                card = Song(self, t, i)
                parent.addWidget(card)
                self.cards.append(card)
                images.append(yt_video_id(t["url"]) or (t["url"], t.get("thumbnail")))

        if loading:
            heading("Загрузка…")
        elif not rows:
            heading("Доступны только сохранённые треки")
        if album:
            heading("Треклист")
            songs(self.tracks)
        else:
            if self.tracks:
                columns = QHBoxLayout()
                layout.addLayout(columns)
                left, right = QVBoxLayout(), QVBoxLayout()
                columns.addLayout(left, 5)
                columns.addLayout(right, 3)
                heading("Популярные треки", left)
                songs(self.tracks[:9], left)
                heading("Главный хит", right)
                hit = self.tracks[0]
                caption = " · ".join(filter(None, (tr("Трек"), str(hit.get("year") or ""))))
                tile = Tile(hit["title"], caption, 210, lambda: self.play(hit))
                load(tile.art, hit.get("thumbnail"))
                right.addWidget(tile, 0, Qt.AlignmentFlag.AlignHCenter)
                right.addStretch()
            related = {}
            releases = {}
            for r in albums:
                title = r["title"]
                if r.get("section") == "related":
                    if title.casefold() != name.casefold():
                        related.setdefault(title.casefold(), r)
                else:
                    releases.setdefault(title, r)
            for t in self.tracks:
                if t.get("album"):
                    releases.setdefault(t["album"], dict(title=t["album"], browseId=t.get("album_id"),
                                                          thumbnail=t.get("thumbnail"), year=t.get("year")))
            for section, label in (("albums", "Популярные альбомы"), ("singles", "Синглы / Релизы")):
                tiles = []
                for title, r in releases.items():
                    if r.get("section", "singles") != section:
                        continue
                    cover = image_url(r) or r.get("thumbnail")
                    target = dict(uploader=name, album=title, album_id=r.get("browseId"),
                                  source=source, thumbnail=cover)
                    caption = " · ".join(filter(None, (name, str(r.get("year") or ""))))
                    tile = Tile(title, caption, 142, lambda t=target: self.open(t, True))
                    load(tile.art, cover)
                    tiles.append(tile)
                if tiles:
                    heading(label)
                    strip(layout, tiles, 142)
            if not releases and len(self.tracks) > 9:
                heading("Ещё треки")
                songs(self.tracks[9:], start=9)
            if related:
                heading("Похожие исполнители")
                tiles = []
                for r in related.values():
                    target = dict(uploader=artist_name(r["title"]), source="youtube", avatar=image_url(r))
                    tile = Tile(target["uploader"], "", 110, lambda t=target: self.open(t), avatar=True)
                    load(tile.art, target["avatar"])
                    tiles.append(tile)
                strip(layout, tiles, 110)
        layout.addStretch()
        offset = self.scroll.verticalScrollBar().value()
        self.scroll.setWidget(panel)
        self.scroll.verticalScrollBar().setValue(offset)
        self.owner.request_thumbnails(images, "profile")
