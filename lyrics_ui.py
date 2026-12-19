# -*- coding: utf-8 -*-
"""
lyrics_ui.py — живые тексты песен (Lyrics / караоке) для KeyokoMusic.

Поиск синхронизированных текстов (.lrc) без API-ключей через syncedlyrics,
офлайн-кэш в lyrics_cache/, стеклянная панель-оверлей поверх главного экрана,
подсветка активной строки в такт воспроизведению и перемотка по клику.
"""

from locales import tr
from translation_ui import bind
import bisect
import os
import re

from PyQt6.QtCore import QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel,
                             QListWidget, QListWidgetItem, QPushButton, QSizePolicy,
                             QVBoxLayout, QWidget)

from styles import current_theme
from widgets import ElidedLabel, IconButton

from common import app_dir
from isolated_job import run_job
from library_store import atomic_write
import hashlib
import time
CACHE_DIR = os.path.join(app_dir(), "lyrics_cache")

_JUNK_WORDS = {"official", "video", "audio", "lyrics", "lyric", "hd", "hq",
               "4k", "remaster", "remastered", "visualizer", "mv", "prod",
               "slowed", "reverb", "sped", "speed", "up", "nightcore",
               "remix", "edit", "extended", "instrumental", "version",
               "mix", "bootleg", "tagged", "tagless", "clip"}
_DASH_SPLIT_RE = re.compile(r"\s+[-–—]\s+")
PROVIDERS = ["Musixmatch", "Lrclib", "NetEase", "Megalobiz", "Genius"]
_TAIL_GROUP_RE = re.compile(r"(\[[^\[\]]*\]|\([^()]*\))\s*$")
_LRC_LINE_RE = re.compile(r"^\s*((?:\[\d{1,3}:\d{1,2}(?:[.,:]\d{1,3})?\])+)(.*)$")
_LRC_TIME_RE = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.,:](\d{1,3}))?\]")
_OFFSET_RE = re.compile(r"^\s*\[offset:\s*([+-]?\d+)\s*\]",
                        re.IGNORECASE | re.MULTILINE)


def _group_is_technical(content):
    """Похоже ли содержимое скобок в конце названия на технический мусор."""
    c = (content or "").strip()
    if not c:
        return True
    # «(prod. ...)», «(prod by ...)», «(w/ ...)» — продакшн-теги, всегда мусор.
    if re.match(r"(prod\b[\s.]|w/)", c.lower()):
        return True
    if " " not in c:
        # ID вида 2124022829, abc123, HD, 4K — без пробелов внутри.
        return True
    words = [w.strip(" .,-+&/").lower() for w in c.split()]
    words = [w for w in words if w]
    return all(w in _JUNK_WORDS for w in words)


def clean_track_title(raw):
    """Убирает технические ID в скобках в конце («Трек [2124022829]»)."""
    t = re.sub(r"\s+", " ", str(raw or "")).strip()
    for _ in range(8):
        m = _TAIL_GROUP_RE.search(t)
        if not m or not _group_is_technical(m.group(1)[1:-1]):
            break
        t = t[:m.start()].rstrip(" -–—").rstrip()
        if not t:
            break
    return t.strip()


def clean_artist(artist):
    """Чистит исполнителя/канал: «Artist - Topic» → «Artist»."""
    a = re.sub(r"\s+", " ", str(artist or "")).strip()
    a = re.sub(r"\s*[-–—]\s*topic$", "", a, flags=re.IGNORECASE)
    return a.strip()


def build_search_terms(raw_title, artist=""):
    """Каскад запросов для поиска текста (пошаговая деградация).

    1. Очищенное полное название (с исполнителем/каналом, если известен).
    2. Само название — часто уже вида «Исполнитель - Название».
    3. Название без первого сегмента — отбрасываем ник перезаливщика:
       «ник - Исполнитель - Название» → «Исполнитель - Название».
    4. Только имя трека — часть после последнего тире.
    """
    full = clean_track_title(raw_title)
    artist = clean_artist(artist)
    terms = []
    if full:
        terms.append(f"{artist} - {full}" if artist else full)
        if artist:
            terms.append(full)
        segments = [s.strip() for s in _DASH_SPLIT_RE.split(full)
                    if s.strip()]
        if len(segments) >= 3:
            terms.append(" - ".join(segments[1:]))
        if len(segments) >= 2:
            terms.append(segments[-1])
    elif artist:
        terms.append(artist)
    out = []
    for t in terms:
        t = re.sub(r"\s+", " ", t).strip()[:160]
        if t and t not in out:
            out.append(t)
    return out[:5]


def _safe_name(term):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", term).strip()
    return (name[:140].strip() or "lyrics") + ".lrc"


def _cache_path(term):
    return os.path.join(CACHE_DIR, _safe_name(term))


def _frac_ms(frac):
    if not frac:
        return 0
    return int((frac + "000")[:3])


def parse_lrc(text):
    """«[mm:ss.xx] строка» → отсортированный список [(мс, текст)]."""
    offset = 0
    m = _OFFSET_RE.search(str(text))
    if m:
        try:
            offset = int(m.group(1))
        except (TypeError, ValueError):
            offset = 0
    items = []
    for line in str(text).splitlines():
        m = _LRC_LINE_RE.match(line)
        if not m:
            continue
        body = m.group(2).strip()
        if not body:
            continue
        for t in _LRC_TIME_RE.finditer(m.group(1)):
            ms = ((int(t.group(1)) * 60 + int(t.group(2))) * 1000
                  + _frac_ms(t.group(3)))
            items.append((ms + offset, body))
    items.sort(key=lambda p: p[0])
    return items


class LyricsWorker(QThread):
    """Фоновый каскадный поиск текста: lyrics_cache/ → syncedlyrics.

    Пробует по очереди несколько вариантов запроса (полное название,
    без ника перезаливщика, только имя трека) со всеми провайдерами
    syncedlyrics — чтобы текст находился даже у редких треков
    с SoundCloud и YouTube.
    """

    found = pyqtSignal(str, str, list)  # (термин, 'lrc' | 'plain' | 'none', строки)

    def __init__(self, parent, terms, key, *, cache_only=False):
        super().__init__(parent)
        self._terms = terms
        self._cache_only = cache_only
        self._key = key

    def _read_cache(self, term):
        path = _cache_path(term)
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8",
                          errors="replace") as f:
                    cached = f.read()
                if cached.strip():
                    return cached
        except OSError:
            pass
        return None

    def _save_cache(self, term, text):
        try:
            atomic_write(_cache_path(term), text)
        except OSError:
            pass

    def _search_web(self, term, timeout):
        try:
            text = run_job("lyrics", [term], {"providers": PROVIDERS}, timeout=timeout,
                           cancel=self.isInterruptionRequested)
        except Exception:
            text = None
        return str(text).strip() if text else None

    def run(self):
        kind, lines = "none", []
        text = self._read_cache(self._key)
        if not text:
            text = self._read_cache(self._terms[0])
        end = time.monotonic() + 22
        if not text and not self._cache_only:
            for term in self._terms:
                if self.isInterruptionRequested() or time.monotonic() >= end:
                    return self.found.emit(self._key, "none", [])
                text = self._search_web(term, min(11, end - time.monotonic()))
                if text:
                    if not self.isInterruptionRequested():
                        self._save_cache(self._key, text)
                    break
        if text:
            synced = parse_lrc(text)
            if synced:
                kind, lines = "lrc", synced
            else:
                plain = [ln.strip() for ln in text.splitlines()
                         if ln.strip()]
                if plain:
                    kind, lines = "plain", plain
        self.found.emit(self._key, kind, lines)


class ClickableElidedLabel(ElidedLabel):
    """Название трека над ползунком: курсор-рука, подсветка, сигнал clicked."""

    clicked = pyqtSignal()

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hovered = False
        self._base_ss = None

    def _apply_hover(self, hovered):
        if hovered == self._hovered:
            return
        self._hovered = hovered
        if hovered:
            if self._base_ss is None:
                self._base_ss = self.styleSheet() or ""
            self.setStyleSheet(
                self._base_ss + " background: rgba(255,255,255,0.08);"
                " border-radius: 6px;")
        elif self._base_ss is not None:
            self.setStyleSheet(self._base_ss)

    def enterEvent(self, event):
        self._apply_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._apply_hover(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class LyricsPanel(QWidget):
    """Прозрачная стеклянная панель текста песни поверх главного экрана."""

    seek_requested = pyqtSignal(int)
    closed = pyqtSignal()
    BASE_LEAD_MS = 120

    def __init__(self, parent, position_ms):
        super().__init__(parent)
        self.setObjectName("LyricsPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._term = ""
        self._kind = "none"
        self._times = []
        self._idx = -1
        self._workers = []
        self._position_ms = position_ms
        self._offsets = {}
        self._sync_timer = QTimer(self)
        self._sync_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._sync_timer.setInterval(25)
        self._sync_timer.timeout.connect(self._sync_now)
        self._accent = QColor("#7C5CFF")
        self._bright = QColor("#9D86FF")
        self._dim = QColor(235, 235, 240, 150)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 12, 14, 16)
        root.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        self._header = bind(QLabel(), tr("Текст песни"))
        head.addWidget(self._header)
        head.addStretch(1)
        btn_close = IconButton("close", 26, object_name="IconBtn")
        bind(btn_close, tr("Закрыть текст"), 'setToolTip')
        btn_close.clicked.connect(self._close)
        head.addWidget(btn_close)
        root.addLayout(head)

        self._controls = QWidget()
        controls = QHBoxLayout(self._controls)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(6)
        self._later = bind(QPushButton(), tr("−0,1 с  F7"))
        self._reset = QPushButton()
        self._earlier = bind(QPushButton(), tr("+0,1 с  F8"))
        for button in (self._later, self._reset, self._earlier):
            button.setObjectName("Source")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            controls.addWidget(button)
        QShortcut(QKeySequence("F7"), self._controls, self._later.click)
        QShortcut(QKeySequence("F8"), self._controls, self._earlier.click)
        bind(self._later, tr("Подсвечивать на 0,1 с позже (F7)"), 'setToolTip')
        bind(self._earlier, tr("Подсвечивать на 0,1 с раньше (F8)"), 'setToolTip')
        bind(self._reset, tr("Сбросить сдвиг до +120 мс"), 'setToolTip')
        self._later.clicked.connect(lambda: self._adjust(-100))
        self._earlier.clicked.connect(lambda: self._adjust(100))
        self._reset.clicked.connect(lambda: self._adjust(0))
        self._controls.hide()
        root.addWidget(self._controls)

        self._lines = QListWidget()
        self._lines.setObjectName("LyricsLines")
        self._lines.setWordWrap(True)
        self._lines.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._lines.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._lines.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._lines.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._lines.itemClicked.connect(self._on_line_clicked)
        root.addWidget(self._lines, 1)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self._status)

        # Панель живёт в QHBoxLayout рядом с обложкой: скрыта — обложка
        # стоит по центру правой области, открыта — колонка текста справа.
        self.setMinimumSize(320, 240)
        self.setMaximumWidth(560)
        self.setSizePolicy(QSizePolicy.Policy.Preferred,
                           QSizePolicy.Policy.Expanding)
        self._restyle()
        self.hide()

    def _close(self):
        self.cancel()
        self.hide()
        self.closed.emit()

    def sizeHint(self):
        """Комфортная ширина колонки текста рядом с обложкой."""
        return QSize(430, 420)

    # ---- темы и геометрия ----
    def _restyle(self):
        theme = current_theme()
        bg = QColor(theme["bg"])
        text = QColor(theme["text"])
        self._accent = QColor(theme["accent"])
        self._bright = QColor(theme.get("accent_hi") or theme["accent"])
        self._dim = QColor(text)
        self._dim.setAlpha(155)
        self.setStyleSheet(f"""
            QWidget#LyricsPanel {{
                background: rgba({bg.red()}, {bg.green()}, {bg.blue()}, 88);
                border-radius: 16px;
                border: 1px solid rgba(255, 255, 255, 48);
            }}
            QLabel {{ background: transparent; border: none; }}
            QPushButton#Source {{ padding: 5px 6px; }}
            QListWidget#LyricsLines {{
                background: transparent; border: none; outline: none;
            }}
            QListWidget#LyricsLines::item {{ padding: 7px 8px; }}
            QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px; }}
            QScrollBar::handle:vertical {{
                background: rgba(255, 255, 255, 60);
                border-radius: 3px; min-height: 30px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        """)
        f = QFont(self._header.font())
        f.setBold(True)
        self._header.setFont(f)
        lf = QFont(self._lines.font())
        if lf.pointSizeF() > 0:
            lf.setPointSizeF(max(lf.pointSizeF(), 11.0))
        self._lines.setFont(lf)
        active = QFont(lf)
        active.setBold(True)
        active.setPointSizeF(lf.pointSizeF() + 1.5)
        for row in range(self._lines.count()):
            item = self._lines.item(row)
            current = row == self._idx
            item.setFont(active if current else lf)
            item.setForeground(self._bright if current else self._dim)

    def showEvent(self, event):
        self._restyle()
        super().showEvent(event)
        if self._times:
            self._sync_timer.start()
            self._sync_now()

    def hideEvent(self, event):
        self._sync_timer.stop()
        super().hideEvent(event)

    # ---- поиск ----
    def cancel(self):
        self._sync_timer.stop()
        self._controls.hide()
        for worker in self._workers:
            worker.requestInterruption()
        self._term = None

    def search(self, title, artist="", url="", *, cache_only=False):
        terms = build_search_terms(title, artist)
        key = hashlib.sha256((url or repr(terms)).encode()).hexdigest()
        if self._term == key and (self._kind != "none" or any(
                w._key == key and not w.isInterruptionRequested() for w in self._workers)):
            self.show()
            return
        self.cancel()
        self._term = key
        self._kind = "none"
        self._times = []
        self._idx = -1
        self._lines.clear()
        if not terms:
            self._show_status(tr("Текст песни не найден"))
            self.show()
            return
        self._show_status(tr("Ищем текст песни…"))
        self.show()
        worker = LyricsWorker(self, terms, key, cache_only=cache_only)
        worker.found.connect(self._on_found)
        worker.finished.connect(self._prune_worker)
        self._workers.append(worker)
        self.window()._keep_thread(worker)

    def _prune_worker(self):
        worker = self.sender()
        if worker in self._workers:
            self._workers.remove(worker)

    def _show_status(self, text):
        bind(self._status, text)
        self._status.show()
        self._lines.hide()

    def _hide_status(self):
        self._status.hide()
        self._lines.show()

    def _on_found(self, term, kind, lines):
        if term != self._term or (self.sender() and self.sender().isInterruptionRequested()):
            return
        self._kind = kind if lines else "none"
        self._times = []
        self._idx = -1
        self._lines.clear()
        if self._kind == "none":
            self._show_status(tr("Текст песни не найден"))
            return
        self._hide_status()
        for entry in lines:
            if self._kind == "lrc":
                ms, txt = entry
                item = QListWidgetItem(str(txt))
                item.setData(Qt.ItemDataRole.UserRole, int(ms))
                self._times.append(int(ms))
            else:
                item = QListWidgetItem(str(entry))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            item.setForeground(self._dim)
            self._lines.addItem(item)
        self._lines.scrollToTop()
        self._lines.viewport().setCursor(
            Qt.CursorShape.PointingHandCursor
            if self._kind == "lrc" else Qt.CursorShape.ArrowCursor)
        if self._times:
            self._controls.show()
            self._update_offset_label()
            if self.isVisible():
                self._sync_timer.start()
                self._sync_now()

    # ---- караоке-синхронизация ----
    def _lead_ms(self):
        return self._offsets.get(self._term, self.BASE_LEAD_MS)

    def _update_offset_label(self):
        bind(self._reset, tr("{} мс", format(self._lead_ms(), '+d')))

    def _adjust(self, delta):
        if delta:
            self._offsets[self._term] = self._lead_ms() + delta
        else:
            self._offsets.pop(self._term, None)
        self._update_offset_label()
        self._sync_now()

    def _sync_now(self):
        self.sync(self._position_ms())

    def sync(self, position_ms):
        if self._kind != "lrc" or not self._times or not self.isVisible():
            return
        idx = bisect.bisect_right(self._times, position_ms + self._lead_ms()) - 1
        if idx == self._idx:
            return
        previous, self._idx = self._idx, idx
        active_font = QFont(self._lines.font())
        base_pt = active_font.pointSizeF()
        if base_pt <= 0:
            base_pt = 11.0
        active_font.setPointSizeF(base_pt + 1.5)
        active_font.setBold(True)
        normal_font = QFont(self._lines.font())
        dim = QColor(self._dim)
        for i in (previous, idx):
            if i < 0:
                continue
            item = self._lines.item(i)
            if i == idx:
                item.setFont(active_font)
                item.setForeground(self._bright)
            else:
                item.setFont(normal_font)
                item.setForeground(dim)
        if idx >= 0:
            self._lines.scrollToItem(self._lines.item(idx),
                                     QAbstractItemView.ScrollHint.PositionAtCenter)
        else:
            self._lines.scrollToTop()

    def _on_line_clicked(self, item):
        if self._kind != "lrc":
            return
        ms = item.data(Qt.ItemDataRole.UserRole)
        if ms is not None:
            self.seek_requested.emit(max(0, int(ms) - self._lead_ms()))
