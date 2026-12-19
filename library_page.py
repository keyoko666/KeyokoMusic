# -*- coding: utf-8 -*-
"""library_page.py — Библиотека плеера: QStackedWidget с двумя страницами.

Страница 0 (overview_page): заголовок «Библиотека» + кнопка «Закрыть»,
стеклянная плашка «Треки со звёздочкой» и сетка карточек плейлистов.
Страница 1 (tracks_page): «← Назад в Библиотеку», название списка, поиск
и список треков. Строки — обычные QWidget + setItemWidget, БЕЗ делегатов.
Переключение — строго через setCurrentIndex(0/1); фон страниц прозрачный.
Подсветка играющего трека обновляется НА МЕСТЕ (без пересборки списка),
а при любой пересборке позиция скролла сохраняется и восстанавливается.
"""

from locales import tr
from translation_ui import bind
from PyQt6.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                             QLineEdit, QListWidget, QListWidgetItem,
                             QPushButton, QScrollArea, QStackedWidget,
                             QVBoxLayout, QWidget)
from common import detect_url_source, get_config, starred_tracks

from widgets import RowButton, StarButton, Artwork, GlassCard, SongCard, short_label

ROW_H = 68
GRID_STEP = 216


def _label(text, name, align=None):
    """QLabel с objectName (для QSS из styles.py)."""
    w = bind(QLabel(), text)
    w.setObjectName(name)
    if align is not None:
        w.setAlignment(align)
    return w


def _button(text, name, tip=None):
    """QPushButton с objectName (для QSS из styles.py)."""
    if name == "RowAction":
        return RowButton(text, tip)
    b = bind(QPushButton(), text)
    b.setObjectName(name)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if tip:
        bind(b, tip, 'setToolTip')
    return b


class _ClickFrame(GlassCard):
    """Стеклянная рамка, клик по которой посылает сигнал (без делегатов)."""
    clicked = pyqtSignal()

    def __init__(self, name="SubGlass", parent=None):
        super().__init__(parent)
        self.setObjectName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class TrackRow(SongCard):
    """Одна строка трека: №, обложка, название+подпись, ⤢, ★, ✕."""

    def __init__(self, owner, item, index, track, parent=None):
        super().__init__(parent)
        self.owner, self.item = owner, item
        self.setObjectName("LibraryTrackRow")
        track = track if isinstance(track, dict) else {}
        url = str(track.get("url") or "")
        from catalog import details
        self.data = {
            **details(track),
            "index": index,
            "id": str(track.get("id") or ""),
            "title": track.get("title") or tr("Без названия"),
            "url": url,
            "uploader": track.get("uploader", ""),
            "source": detect_url_source(url, track.get("source", "youtube")),
            "duration": track.get("duration", ""),
            "thumbnail": str(track.get("thumbnail") or ""),
            "playing": bool(url) and url == getattr(owner, "_playing_url", ""),
            "playlist": "",
        }
        item.setData(Qt.ItemDataRole.UserRole, self.data)

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = self.build_row(owner._thumb_for_track(track))

        self.btn_expand = _button("⤢", "RowAction", tr("Развернуть обложку на весь экран"))
        self.btn_expand.setFixedSize(34, 34)
        self.btn_expand.clicked.connect(
            lambda: owner.on_library_expand(self.data))
        lay.addWidget(self.btn_expand)

        self.btn_star = StarButton(owner, self.data)
        self.btn_star.setFixedSize(34, 34)
        self.btn_star.clicked.connect(lambda: owner.on_library_unstar(self.data))
        lay.addWidget(self.btn_star)

        self.btn_delete = _button("✕", "RowAction", tr("Убрать только из плейлиста"))
        self.btn_delete.setFixedSize(30, 34)
        self.btn_delete.clicked.connect(lambda: owner.on_library_delete(self.data))
        lay.addWidget(self.btn_delete)

    def mousePressEvent(self, event):
        """Одиночный клик по строке запускает трек (или паузу/снятие паузы)."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.owner.play_from_tracks_page(self.item)
            event.accept()
            return
        super().mousePressEvent(event)


class PlaylistCoverCard(_ClickFrame):
    """Карточка плейлиста: обложка, название, счётчик, «Сменить обложку»."""

    card_clicked = pyqtSignal(str)
    cover_change = pyqtSignal(str)

    def __init__(self, name, count, cover_path="", parent=None):
        super().__init__(parent=parent)
        self._name = name
        self.setFixedWidth(202)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        self.cover = Artwork(176, QPixmap(cover_path) if cover_path else None, name)
        lay.addWidget(self.cover)
        lay.addWidget(short_label(name, "TrackTitle"))
        lay.addWidget(_label(tr("Треков · {}", count), "Tiny"))

        btn_cover = _button(tr("Сменить обложку"), "Source")
        btn_cover.clicked.connect(lambda: self.cover_change.emit(self._name))
        lay.addWidget(btn_cover)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.card_clicked.emit(self._name)
            event.accept()
            return
        super().mousePressEvent(event)


class LibraryContainer(QStackedWidget):
    """Библиотека: две изолированные страницы, переключение setCurrentIndex."""

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.setObjectName("LibraryContainer")
        self.setAutoFillBackground(False)
        self._tracks_mode = "starred"
        self._tracks_data = []

        self.overview_page = self._build_overview_page()
        self.tracks_page = self._build_tracks_page()
        self.addWidget(self.overview_page)   # 0 — обзор
        self.addWidget(self.tracks_page)     # 1 — список треков

    # ---------------- Страница 0: обзор Библиотеки ----------------
    def _build_overview_page(self):
        page = QWidget()
        page.setObjectName("LibraryPage")

        head = QHBoxLayout()
        head.addWidget(_label(tr("Библиотека"), "H1"))
        head.addStretch(1)
        btn_close = _button(tr("Закрыть"), "Source")
        btn_close.clicked.connect(self.owner.close_library)
        head.addWidget(btn_close)

        self.starred_hero = _ClickFrame()
        self.starred_hero.setFixedHeight(76)
        self.starred_hero.clicked.connect(lambda: self.show_tracks("starred"))
        hero_lay = QHBoxLayout(self.starred_hero)
        hero_lay.setContentsMargins(14, 8, 14, 8)
        hero_lay.setSpacing(10)
        hero_lay.addWidget(_label("★", "Star"))
        hero_text = QVBoxLayout()
        hero_text.setSpacing(0)
        hero_text.addWidget(_label(tr("Треки со звёздочкой"), "H2"))
        self.starred_count = _label(tr("0 отмеченных треков"), "Tiny")
        hero_text.addWidget(self.starred_count)
        hero_lay.addLayout(hero_text, 1)

        self.library_grid = QWidget()
        self.library_grid.setObjectName("LibraryGrid")
        self.library_grid_layout = QGridLayout(self.library_grid)
        self.library_grid_layout.setContentsMargins(0, 0, 0, 0)
        self.library_grid_layout.setSpacing(14)
        self.library_grid_layout.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)

        self.overview_scroll = scroll = QScrollArea()
        scroll.setObjectName("LibraryScroll")
        scroll.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(16)
        content_layout.addWidget(_label(tr("Миксы дня"), "H2"))
        daily = QHBoxLayout()
        daily.setSpacing(10)
        self.daily_cards = []
        for i, caption in enumerate(("Любимое и похожее", "Новые открытия", "Вайб дня")):
            card = _ClickFrame()
            card.clicked.connect(lambda index=i: self.owner.open_daily(index))
            layout = QVBoxLayout(card)
            layout.setContentsMargins(15, 12, 15, 12)
            layout.addWidget(_label(tr("Микс дня №{}", i + 1), "H2"))
            text = _label(tr(caption), "TrackTitle")
            text.setWordWrap(True)
            layout.addWidget(text)
            status = _label(tr("Собираю микс…"), "Tiny")
            layout.addWidget(status)
            self.daily_cards.append(status)
            daily.addWidget(card, 1)
        content_layout.addLayout(daily)
        content_layout.addWidget(self.starred_hero)
        content_layout.addWidget(self.library_grid)
        content_layout.addStretch(1)
        content.setObjectName("LibraryContent")
        scroll.setWidget(content)
        # setWidget() включает заливку палитрой у содержимого QScrollArea.
        content.setAutoFillBackground(False)
        scroll.viewport().setObjectName("LibraryViewport")
        scroll.viewport().setAutoFillBackground(False)

        outer = QVBoxLayout(page)
        outer.setContentsMargins(16, 4, 16, 4)
        outer.setSpacing(12)
        outer.addLayout(head)
        outer.addWidget(scroll, 1)
        return page

    # ---------------- Страница 1: список треков ----------------
    def _build_tracks_page(self):
        page = QWidget()
        page.setObjectName("TracksPage")

        head = QHBoxLayout()
        self.btn_back = _button(tr("← Назад в Библиотеку"), "Source")
        self.btn_back.clicked.connect(self.show_overview)
        head.addWidget(self.btn_back)
        self.tracks_title = _label(tr("Треки со звёздочкой"), "H1")
        head.addWidget(self.tracks_title)
        head.addStretch(1)
        self.btn_close_tracks = _button(tr("Закрыть"), "Source")
        self.btn_close_tracks.clicked.connect(self.owner.close_library)
        head.addWidget(self.btn_close_tracks)

        self.tracks_subtitle = _label("", "Muted")

        self.tracks_filter = QLineEdit()
        self.tracks_filter.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        bind(self.tracks_filter, tr("Поиск / фильтр по списку…"), 'setPlaceholderText')
        self.tracks_filter.setClearButtonEnabled(True)
        self.tracks_filter.textChanged.connect(self._apply_filter)

        self.track_list = QListWidget()
        self.track_list.setSpacing(3)
        self.track_list.setObjectName("LibraryTracks")
        self.track_list.setFrameShape(QFrame.Shape.NoFrame)
        self.track_list.viewport().setObjectName("LibraryViewport")
        self.track_list.viewport().setAutoFillBackground(False)
        self.track_list.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        outer = QVBoxLayout(page)
        outer.setContentsMargins(16, 4, 16, 4)
        outer.setSpacing(10)
        outer.addLayout(head)
        outer.addWidget(self.tracks_subtitle)
        outer.addWidget(self.tracks_filter)
        outer.addWidget(self.track_list, 1)
        return page

    # ---------------- Навигация и данные ----------------
    def show_overview(self):
        self.setCurrentIndex(0)
        self.overview_scroll.setFocus(Qt.FocusReason.OtherFocusReason)

    def show_tracks(self, mode):
        """Страница 1: mode='starred' или имя плейлиста."""
        self._tracks_mode = mode
        if mode == "starred":
            self.owner.sync_starred()
        self.tracks_filter.blockSignals(True)
        self.tracks_filter.clear()
        self.tracks_filter.blockSignals(False)
        self._populate_tracks(keep_scroll=False)   # новый список — наверх
        self.setCurrentIndex(1)
        self.track_list.setFocus(Qt.FocusReason.OtherFocusReason)

    def refresh_overview(self):
        if not hasattr(self, "library_grid_layout"):
            return
        while self.library_grid_layout.count():
            widget = self.library_grid_layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        cfg = get_config()
        bind(self.starred_count, tr("{} отмеченных треков", len(starred_tracks())))
        covers = cfg.data.setdefault("playlist_covers", {})
        names = list((cfg.data.get("playlists") or {}).keys())
        width = max(0, self.width())
        cols = max(2, min(6, (width - 32) // GRID_STEP)) if width > 0 else 4
        row = col = 0
        for name in names:
            playlist = (cfg.data.get("playlists") or {}).get(name, [])
            card = PlaylistCoverCard(name, len(playlist), covers.get(name, ""))
            card.card_clicked.connect(self.show_tracks)
            card.cover_change.connect(self.owner.pick_playlist_cover)
            self.library_grid_layout.addWidget(
                card, row, col,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            col += 1
            if col >= cols:
                col = 0
                row += 1

    def refresh_tracks(self):
        self._populate_tracks(keep_scroll=True)

    def refresh_all(self):
        self.refresh_overview()
        self._populate_tracks(keep_scroll=True)

    def _restore_scroll(self, bar, value):
        """После пересборки держит список на том же месте: восстанавливаем
        позицию сразу и ещё раз после первой отрисовки (singleShot(0))."""
        if bar is None or value <= 0:
            return
        bar.setValue(min(value, bar.maximum()))
        QTimer.singleShot(0, lambda: bar.setValue(min(value, bar.maximum())))

    def _populate_tracks(self, keep_scroll=True):
        cfg = get_config()
        mode = self._tracks_mode
        if mode == "starred":
            tracks = starred_tracks()
            title = tr("Треки со звёздочкой")
            subtitle = tr("{} отмеченных треков", len(tracks))
        else:
            tracks = (cfg.data.get("playlists") or {}).get(mode, []) or []
            title = mode
            subtitle = tr("Треков · {}", len(tracks))
        self._tracks_data = tracks
        bind(self.tracks_title, title)
        bind(self.tracks_subtitle, subtitle)
        bar = self.track_list.verticalScrollBar()
        saved_scroll = bar.value() if (keep_scroll and bar is not None) else 0
        self.track_list.clear()
        for index, track in enumerate(tracks):
            if not isinstance(track, dict):
                continue
            item = QListWidgetItem()
            item.setSizeHint(QSize(240, ROW_H))
            self.track_list.addItem(item)
            self.track_list.setItemWidget(
                item, TrackRow(self.owner, item, index, track))
        self._apply_filter()
        self._restore_scroll(bar, saved_scroll)

    def update_playing_highlight(self):
        """Обновляет иконку Play/Pause у СУЩЕСТВУЮЩИХ строк списка — без
        пересборки QListWidget, поэтому скролл не сбрасывается."""
        playing_url = getattr(self.owner, "_playing_url", "") or ""
        for row in range(self.track_list.count()):
            widget = self.track_list.itemWidget(self.track_list.item(row))
            if widget is not None and hasattr(widget, "refresh_playing"):
                widget.refresh_playing(playing_url)

    def _apply_filter(self):
        query = self.tracks_filter.text().strip().lower()
        for row in range(self.track_list.count()):
            item = self.track_list.item(row)
            data = item.data(Qt.ItemDataRole.UserRole) or {}
            hay = " ".join([str(data.get("title") or ""),
                            str(data.get("uploader") or ""),
                            str(data.get("url") or "")]).lower()
            item.setHidden(bool(query) and query not in hay)
