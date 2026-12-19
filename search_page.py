# -*- coding: utf-8 -*-
"""search_page.py — страница «Результаты поиска» (root_stack, индекс 2).

Полностью изолированный экран главного окна (по аналогии с Библиотекой):
сверху кнопка «← Назад», строка поиска и заголовок с текстом запроса;
ниже — прозрачный список найденных треков на всю высоту страницы.

Строки — обычные QWidget + setItemWidget, БЕЗ кастомных делегатов:
обложка, название, исполнитель, бейдж площадки (YouTube / SoundCloud /
VK Музыка), кнопка ⤢ (развернуть трек на главный экран) и кнопка ★/+
(добавить в плейлист / снять). Одиночный клик по строке запускает трек,
повторный клик по играющему треку — пауза.
"""

from locales import tr
from translation_ui import bind
from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QPushButton, QStackedWidget,
                             QVBoxLayout, QWidget)


from profile_page import Tile, _source_label
from catalog import unique_artists
from widgets import RowButton, SongCard, StarButton

ROW_H = 68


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


class SearchRow(SongCard):
    """Одна строка результата поиска: обложка, название, исполнитель,
    площадка, кнопки ⤢ и ★/+. Кликом по строке трек запускается."""

    def __init__(self, owner, item, index, track, parent=None):
        super().__init__(parent)
        self.owner, self.item = owner, item
        track = track if isinstance(track, dict) else {}
        url = str(track.get("url") or "")
        from catalog import details
        self.data = {
            **details(track),
            "id": str(track.get("id") or ""),
            "index": index,
            "daily": track.get("daily"),
            "duration_sec": track.get("duration_sec", 0),
            "title": track.get("title") or tr("Без названия"),
            "url": url,
            "uploader": track.get("uploader", ""),
            "source": track.get("source", "youtube"),
            "duration": track.get("duration", ""),
            "thumbnail": str(track.get("thumbnail") or ""),
        }
        item.setData(Qt.ItemDataRole.UserRole, self.data)

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = self.build_row(self.owner._search_thumb(url))

        self.btn_expand = _button("⤢", "RowAction",
                                  tr("Развернуть трек на главный экран"))
        self.btn_expand.setFixedSize(34, 34)
        self.btn_expand.clicked.connect(
            lambda: owner.on_search_expand(self.data))
        lay.addWidget(self.btn_expand)

        self.btn_list = _button("+", "RowAction")
        self.btn_list.setFixedSize(34, 34)
        self.btn_list.clicked.connect(lambda: owner.toggle_membership(self.data))
        lay.addWidget(self.btn_list)
        self.btn_star = StarButton(owner, self.data)
        self.btn_star.setFixedSize(34, 34)
        self.btn_star.clicked.connect(lambda: owner.toggle_star(self.data))
        lay.addWidget(self.btn_star)
        self.refresh_star_state()

    def refresh_star_state(self):
        url = self.data["url"]
        member = self.owner.is_in_current_playlist(url)
        self.btn_list.setText("−" if member else "+")
        tip = (tr("Убрать только из текущего плейлиста") if member
               else tr("Добавить в текущий плейлист"))
        bind(self.btn_list, tip, "setToolTip")
        bind(self.btn_list, tip, "setAccessibleName")
        self.btn_star.refresh()

    def mousePressEvent(self, event):
        """Одиночный клик запускает трек; повторный клик — пауза/снятие паузы."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.owner.play_from_search(self.data)
            event.accept()
            return
        super().mousePressEvent(event)


class SearchPage(QWidget):
    """Полноэкранная страница «Результаты поиска» — индекс 2 в root_stack.

    Главный экран при этом полностью скрыт: наложений нет, видна только
    эта страница (плюс постоянные шапка и нижняя панель плеера).
    """

    back_clicked = pyqtSignal()
    search_requested = pyqtSignal(str)

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.setObjectName("SearchPage")
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet("SearchPage { background: transparent;"
                           " border: none; }")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 4, 16, 4)
        outer.setSpacing(10)

        # --- шапка: «← Назад» + заголовок с текстом запроса ---
        head = QHBoxLayout()
        head.setSpacing(10)
        self.btn_back = _button(tr("← Назад"), "Source",
                                tr("Вернуться на главный экран"))
        self.btn_back.clicked.connect(self.back_clicked)
        head.addWidget(self.btn_back)
        self.title_label = _label(tr("Результаты поиска"), "H1")
        head.addWidget(self.title_label)
        self.count_label = _label("", "Tiny")
        head.addWidget(self.count_label)
        head.addStretch(1)
        outer.addLayout(head)

        # --- строка поиска прямо на странице (искать, не выходя со страницы) ---
        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.input = QLineEdit()
        bind(self.input, tr("Найти трек (YouTube · SoundCloud · VK)…"), 'setPlaceholderText')
        self.input.setClearButtonEnabled(True)
        self.input.returnPressed.connect(self._emit_search)
        search_row.addWidget(self.input, 1)
        self.btn_find = _button(tr("Найти"), "Accent",
                                tr("Искать по всем площадкам (Enter)"))
        self.btn_find.setMinimumWidth(88)
        self.btn_find.clicked.connect(self._emit_search)
        search_row.addWidget(self.btn_find)
        outer.addLayout(search_row)

        # --- тело: список результатов (0) или строка-статус (1) ---
        tabs = QHBoxLayout()
        self.tabs = []
        for label in ("Треки", "Исполнители"):
            button = _button(tr(label), "Source")
            button.setCheckable(True)
            button.clicked.connect(lambda _, b=button: self.select_tab(b))
            tabs.addWidget(button)
            self.tabs.append(button)
        tabs.addStretch()
        self.tabs[0].setChecked(True)
        outer.addLayout(tabs)
        self.stack = QStackedWidget()
        self.result_list = QListWidget()
        self.result_list.setSpacing(3)
        self.result_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.stack.addWidget(self.result_list)      # 0 — список
        self.message = _label("", "Muted", Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.message)           # 1 — статус/пусто
        outer.addWidget(self.stack, 1)
        self.artists = QListWidget()
        self.stack.addWidget(self.artists)
        self.avatars = {}

    def select_tab(self, selected):
        for button in self.tabs:
            button.setChecked(button is selected)
        if self.result_list.count():
            self.display_results()

    def display_results(self):
        if not self.tabs[1].isChecked():
            self.stack.setCurrentIndex(0)
            return
        self.avatars.clear()
        self.artists.clear()
        for artist in unique_artists(self.track_data()):
            item = QListWidgetItem()
            item.setSizeHint(QSize(240, 78))
            self.artists.addItem(item)
            tile = Tile(artist["uploader"], _source_label(artist["source"]), 54,
                        lambda a=artist: self.owner.open_profile(a), avatar=True, horizontal=True)
            self.artists.setItemWidget(item, tile)
            if artist.get("avatar"):
                key = "profile:" + artist["avatar"]
                self.avatars.setdefault(key, []).append(tile.art)
                tile.art.setPixmap(self.owner._small_thumb_pixmap(key))
        if not self.artists.count():
            self._set_message(tr("Нет исполнителей"))
            return
        self.stack.setCurrentIndex(2)
        self.owner.request_thumbnails([(key, key[8:]) for key in self.avatars], "profile")

    # ------------------------------------------------------------------
    # Внутреннее
    # ------------------------------------------------------------------
    def _emit_search(self):
        self.search_requested.emit(self.input.text().strip())

    def _set_message(self, text):
        bind(self.message, text)
        self.stack.setCurrentIndex(1)

    # ------------------------------------------------------------------
    # Публичное API (вызывается из главного окна)
    # ------------------------------------------------------------------
    def set_query_text(self, query):
        """Синхронизирует строку поиска страницы с запросом (без сигнала)."""
        self.input.blockSignals(True)
        self.input.setText(query or "")
        self.input.blockSignals(False)

    def start(self, query, title):
        """Поиск запущен: показываем запрос, статус «Ищу…», чистим список."""
        self.set_query_text(query)
        bind(self.title_label, title or tr("Результаты поиска"))
        bind(self.count_label, "")
        bind(self.btn_find, tr("Поиск…"))
        self.btn_find.setEnabled(True)
        self.result_list.clear()
        self._set_message(tr("Ищу…"))

    def show_empty(self, text):
        """Поиск ничего не нашёл (или упал) — показываем статус."""
        bind(self.count_label, "")
        self.set_searching(False)
        self.result_list.clear()
        self._set_message(text or tr("Ничего не найдено"))

    def set_searching(self, busy):
        bind(self.btn_find, tr("Поиск…") if busy else tr("Найти"))
        self.btn_find.setEnabled(not busy)

    def show_message(self, title, message):
        """Статус-экран без результатов (используется авто-миксами)."""
        bind(self.title_label, title)
        bind(self.count_label, "")
        self.set_searching(False)
        self.result_list.clear()
        self._set_message(message)

    def append_results(self, tracks):
        for track in tracks:
            index = self.result_list.count()
            item = QListWidgetItem()
            item.setSizeHint(QSize(240, ROW_H))
            self.result_list.addItem(item)
            self.result_list.setItemWidget(item, SearchRow(self.owner, item, index, track))
        self.display_results()
    def populate(self, tracks, title=None, subtitle=None):
        """Строит строки результатов: обычные QWidget, БЕЗ делегатов."""
        self.result_list.clear()
        tracks = [t for t in (tracks or [])
                  if isinstance(t, dict) and t.get("url")]
        for index, track in enumerate(tracks):
            item = QListWidgetItem()
            item.setSizeHint(QSize(240, ROW_H))
            self.result_list.addItem(item)
            self.result_list.setItemWidget(
                item, SearchRow(self.owner, item, index, track))
        if title:
            bind(self.title_label, title)
        bind(self.count_label, subtitle or tr("Треков · {}", len(tracks)))
        self.set_searching(False)
        if tracks:
            self.display_results()
        else:
            self._set_message(tr("Ничего не найдено"))

    def refresh_playing(self):
        for row in range(self.result_list.count()):
            widget = self.result_list.itemWidget(self.result_list.item(row))
            if widget:
                widget.refresh_playing(self.owner._playing_url)

    def refresh_star_states(self):
        """Пересчитывает ★/+ во всех строках (плейлист мог измениться)."""
        for row in range(self.result_list.count()):
            widget = self.result_list.itemWidget(self.result_list.item(row))
            if widget is not None:
                widget.refresh_star_state()

    def refresh_covers(self):
        """Подтягивает обложки в строки, когда миниатюры пришли из потока."""
        for row in range(self.result_list.count()):
            widget = self.result_list.itemWidget(self.result_list.item(row))
            if widget is None:
                continue
            widget.refresh_cover(self.owner._search_thumb(widget.data.get("url")))

    def track_data(self):
        """Данные всех строк страницы — это очередь воспроизведения поиска
        (кнопки «Следующий/Предыдущий» листают именно эти треки)."""
        tracks = []
        for row in range(self.result_list.count()):
            widget = self.result_list.itemWidget(self.result_list.item(row))
            if widget is not None and widget.data.get("url"):
                tracks.append(widget.data)
        return tracks
