# -*- coding: utf-8 -*-
"""
Keyoko Music 2.0 — плеер для YouTube, SoundCloud и VK.

Стек: PyQt6 + python-vlc + network_engine.

Что внутри:
  * тёмный стеклянный (glassmorphism) интерфейс в духе Spotify;
  * выбор шрифта интерфейса в настройках;
  * живые видео-обои (.mp4/.mkv/.webm/.gif) и картинки (.jpg/.png/.webp)
    на весь фон окна через отдельный vlc.Instance + set_hwnd;
  * обложки треков с YouTube, открытие обложки на весь экран;
  * плейлисты: звёздочка ☆/★ в результатах поиска, удаление треков и плейлистов;
  * полоса перемотки со временем и автопереключение треков;
  * настраиваемые горячие клавиши с защитой от ложных срабатываний.

Сетевой движок вынесен в network_engine.py;
фоновые worker-потоки снабжены идентификаторами запросов и контролем времени жизни.
"""

from locales import tr, join_messages, set_language
import hashlib
import json
import os
import random
import re
import struct
import sys
import threading
import time

try:
    import ctypes
except Exception:
    ctypes = None

if __name__ == "__main__" and "--keyoko-job" in sys.argv:
    from isolated_job import main
    main()
    sys.exit(0)

from ui_customization import apply_ui, read_options
from translation_ui import bind, events, activate_language
from styles import theme_label
import common  # Prepare the DLL path before importing vlc.
import vlc
import logging
from logging.handlers import RotatingFileHandler
from audio_engine import AudioEngine, dispose
from library_store import (save_config, valid_config, migrate, identity, secrets_for_ui,
                           remove_copy, exact_copy)
from blocked_tracks import BlockedTracks, identifiers
from cover_cache import Pixmaps, ExpiringKeys
from pynput import keyboard as pyn_keyboard

from PyQt6.QtCore import (QAbstractAnimation, QEasingCurve, QEvent, QObject,
                          QPoint, QPointF, QPropertyAnimation, QRect, QRectF,
                          QSize, Qt, QThread, QTimer, pyqtProperty, pyqtSignal)
from PyQt6.QtGui import (QColor, QFont, QFontDatabase, QIcon, QImage, QLinearGradient,
                         QPainter, QPainterPath, QPalette, QPen, QPixmap,
                         QRadialGradient, QTextOption)
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
                             QColorDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                             QGraphicsDropShadowEffect,
                             QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QMainWindow,
                             QMenu, QProgressBar, QPushButton, QScrollArea, QSizeGrip, QSizePolicy,
                             QSlider, QSpinBox, QSplitter, QStackedWidget, QStyle,
                             QStyledItemDelegate, QSystemTrayIcon, QVBoxLayout, QWidget)

from network_engine import get_last_vk_error, set_vk_token

from tempfile import TemporaryDirectory
from common import *
from styles import *
from workers import *
from widgets import *
from widgets import link_label
from catalog import artist_name, details, priority
from profile_page import ProfilePage
from widgets import MenuCombo
from lyrics_ui import ClickableElidedLabel, LyricsPanel, clean_track_title
from library_page import LibraryContainer
from search_page import SearchPage

THUMB_SIZE = 96          # размер кэшируемой миниатюры (квадрат 96x96)
VISIBLE_MARGIN = 5       # сколько строк сверху/снизу от viewport догружаем


class ConfigManager:
    def __init__(self):
        self.last_error = ""
        self.data = {
            "playlists": {},
            "current_playlist": "Default",
            "background": None,
            "hotkeys": dict(DEFAULT_HOTKEYS),
            "font_family": "auto",
            "font_size": 10,
            "dim": 35,
            "opacity": 100,
            "panel_transparency": 0,
            "theme": "gothic",
            "accent": "auto",
            "panel_tint": None,
            "panel_borders": True,
            "custom_sliders": True,
            "search_source": "youtube",
            "proxy": "",
            "vk_token": "",
            "history": [],
            "wave_mood": "any",
            "wave_recent": [],
            "wave_artist": "",
            "wave_genre": "",
            "wave_sources": list(ALL_SOURCES),
            "daily_mixes": {},
            "auto_mixes": {},
            "playlist_covers": {},
            "volume": 70,
            "geometry": None,
            "maximized": False,
        }
        self.load()

    @staticmethod
    def _read_config(path):
        """Читает JSON-файл конфига; возвращает dict или None при любой ошибке."""
        if not path or not os.path.exists(path):
            return None
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception as e:
            print(f"Error loading config {os.path.basename(path)}: {e}")
            return None
        return data if isinstance(data, dict) else None

    def load(self):
        data = None
        for path in (CONFIG_FILE, CONFIG_BAK_FILE, CONFIG_FILE + ".library.bak"):
            candidate = self._read_config(path)
            if valid_config(candidate):
                data = candidate
                break
        self.read_only = data is None and any(os.path.exists(p) for p in
            (CONFIG_FILE, CONFIG_BAK_FILE, CONFIG_FILE + ".library.bak"))
        if isinstance(data, dict):
            try:
                self.data.update(secrets_for_ui(data))
            except (OSError, ValueError):
                self.data.update(data)
                self.data.update(vk_token="", proxy="")
                self.read_only = True

        if not isinstance(self.data.get("playlists"), dict):
            self.data["playlists"] = {}
        for name, tracks in list(self.data["playlists"].items()):
            if not isinstance(tracks, list):
                self.data["playlists"][name] = []
        if "Default" not in self.data["playlists"]:
            self.data["playlists"]["Default"] = []
        migrate(self.data)
        # У старых профилей путь был только в индексе сохранённых копий.
        if "downloads_dir" not in self.data:
            folders = {os.path.dirname(item["path"])
                       for item in self.data["downloads"].values()
                       if isinstance(item, dict) and isinstance(item.get("path"), str)
                       and os.path.isabs(item["path"]) and os.path.isfile(item["path"])}
            if len(folders) == 1:
                self.data["downloads_dir"] = folders.pop()
        if self.data.get("current_playlist") not in self.data["playlists"]:
            self.data["current_playlist"] = "Default"

        hotkeys = self.data.get("hotkeys")
        merged = dict(DEFAULT_HOTKEYS)
        if isinstance(hotkeys, dict):
            for key, val in hotkeys.items():
                if key in merged and isinstance(val, str) and val.strip():
                    merged[key] = val.strip().lower()
        self.data["hotkeys"] = merged

        try:
            self.data["font_size"] = max(7, min(20, int(self.data.get("font_size") or 10)))
        except (TypeError, ValueError):
            self.data["font_size"] = 10
        try:
            self.data["dim"] = max(0, min(85, int(self.data.get("dim", 35))))
        except (TypeError, ValueError):
            self.data["dim"] = 35
        try:
            self.data["opacity"] = max(0, min(100, int(self.data.get("opacity", 100))))
        except (TypeError, ValueError):
            self.data["opacity"] = 100
        try:
            self.data["panel_transparency"] = max(
                0, min(100, int(self.data.get("panel_transparency", 0))))
        except (TypeError, ValueError):
            self.data["panel_transparency"] = 0

        # Синхронизируем оба параметра: opacity + panel_transparency == 100
        if self.data["opacity"] < 100 and self.data["panel_transparency"] == 0:
            self.data["panel_transparency"] = 100 - self.data["opacity"]
        else:
            self.data["opacity"] = 100 - self.data["panel_transparency"]
        if self.data.get("theme") not in THEME_ORDER:
            self.data["theme"] = "gothic"
        if not isinstance(self.data.get("accent"), str):
            self.data["accent"] = "auto"
        elif accent_color_for(self.data.get("accent")) is None and self.data.get("accent") != "auto":
            self.data["accent"] = "auto"
        tint = self.data.get("panel_tint")
        if tint is not None and (not isinstance(tint, str) or not QColor(tint).isValid()):
            self.data["panel_tint"] = None
        if not isinstance(self.data.get("panel_borders"), bool):
            self.data["panel_borders"] = False
        if self.data.get("search_source") not in ("youtube", "soundcloud", "vk"):
            self.data["search_source"] = "youtube"
        if not isinstance(self.data.get("proxy"), str):
            self.data["proxy"] = ""
        self.data["proxy"] = self.data["proxy"].strip()
        if not isinstance(self.data.get("vk_token"), str):
            self.data["vk_token"] = ""
        self.data["vk_token"] = self.data["vk_token"].strip()
        set_vk_token(self.data["vk_token"])
        if not isinstance(self.data.get("font_family"), str):
            self.data["font_family"] = DEFAULT_FONT

        if not isinstance(self.data.get("history"), list):
            self.data["history"] = []
        self.data["history"] = [
            entry for entry in self.data["history"] if isinstance(entry, dict)][:200]
        sources = self.data.get("wave_sources")
        self.data["wave_sources"] = [s for s in ALL_SOURCES if isinstance(sources, list) and s in sources] or list(ALL_SOURCES)
        if str(self.data.get("wave_genre")) not in WAVE_GENRES:
            self.data["wave_genre"] = ""
        self.data["wave_artist"] = str(self.data.get("wave_artist") or "")[:100]
        if not isinstance(self.data.get("daily_mixes"), dict):
            self.data["daily_mixes"] = {}
        if not isinstance(self.data.get("wave_recent"), list):
            self.data["wave_recent"] = []
        self.data["wave_recent"] = [
            str(url) for url in self.data["wave_recent"] if url][:150]
        if self.data.get("wave_mood") not in MOODS:
            self.data["wave_mood"] = "any"
        if not isinstance(self.data.get("auto_mixes"), dict):
            self.data["auto_mixes"] = {}
        try:
            self.data["volume"] = max(0, min(100, int(self.data.get("volume", 70))))
        except (TypeError, ValueError):
            self.data["volume"] = 70
        bg = self.data.get("background")
        if not isinstance(bg, str) or not bg.strip():
            self.data["background"] = None
        if not isinstance(self.data.get("geometry"), (list, type(None))):
            self.data["geometry"] = None
        if not isinstance(self.data.get("maximized"), bool):
            self.data["maximized"] = False

    def save_language(self, code, preview=None):
        if code not in ("ru", "en"):
            return False
        # The settings dialog previews appearance changes before Save.
        # Commit only the language, leaving those previews cancellable.
        data = dict(self.data)
        if preview:
            data.update(preview)
        data["language"] = code
        if not self.save(data):
            return False
        self.data["language"] = code
        activate_language(code)
        return True

    def save(self, data=None):
        try:
            if self.read_only:
                raise RuntimeError(tr("Не удалось прочитать библиотеку. Исходные файлы сохранены."))
            save_config(CONFIG_FILE, self.data if data is None else data)

            self.last_error = ""
            return True
        except Exception as e:
            logging.getLogger("keyoko.storage").error("Ошибка записи: %s", type(e).__name__)
            self.last_error = str(e)
            return False


config = None


def initialize_config():
    global config
    config = ConfigManager()
    set_config(config)
    set_language(config.data.get("language"))

class MusicPlayer(QMainWindow):
    hotkey_pressed = pyqtSignal(str)
    copy_status_changed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setMinimumSize(980, 640)
        self.resize(1220, 790)
        self.setMouseTracking(True)
        self.setWindowIcon(QIcon(resource_path("icon.ico")))

        # --- VLC: музыка ---
        self.player = AudioEngine(vlc_proxy_args(), config.data["volume"])
        self.player.failed.connect(self.on_stream_error, Qt.ConnectionType.QueuedConnection)
        self.bg_instance = self.bg_player = None
        self._shutdown_pending = False
        self._shutdown_ready = False
        self._likes_thread = None
        self._download_queue = {}
        self._download_proxy = ""
        self._download_quiet = True
        self._stream_retries = 0
        self._last_position = 0
        self._last_progress = time.monotonic()
        self._resume_at = 0
        self._resume_paused = False
        self._active_thumbs = set()
        self._thumb_batches = []

        # --- состояние ---
        self.current_search_results = []
        self._last_search_query = ""
        self._search_generation = 0
        self._search_in_progress = False
        self._active_search = None
        self._search_thread = None
        self._stream_generation = 0
        self._stream_thread = None
        self._stream_direct_url = None
        self._stream_started_at = 0.0
        self._stream_has_played = False
        self._mix_generations = {}
        self._threads = set()
        self.last_search_item_data = None
        self._pending = None
        self.blocked = BlockedTracks(CONFIG_FILE)
        self._waiting_daily = None
        self._end_handled = False
        self._thumb_lock = threading.Lock()
        self._thumbs = Pixmaps(96*1024*1024)
        self._thumbs_small = Pixmaps(48*1024*1024)
        self._full_thumb_keys = ExpiringKeys(120)
        self._failed_thumbs = ExpiringKeys(60)
        self._thumb_cache_dir = os.path.join(app_dir(), "thumb_cache")
        try:
            os.makedirs(self._thumb_cache_dir, exist_ok=True)
        except OSError:
            pass
        self._thumb_thread = None
        self._search_thumb_thread = None
        self._url_thread = None
        self._playing_url = None
        self._cover_pixmap = None
        self._is_mini = False
        self._left_width = 0
        self._bg_widget = None
        self._bg_video = None
        self._bg_aspect_known = False
        self._chrome_applied = False
        self._cover_viewer = None
        self._mini_anim = None
        self._fade_anim = None
        self._opacity_anim = None
        self._cover_search_thread = None
        self._cover_search_seen = ExpiringKeys(90)
        self._shuffle = False
        self._repeat_mode = "off"
        self._search_queue = []          # очередь «След./Пред.» для страницы поиска
        self._search_queue_active = False
        self._tray = None

        # --- «Моя волна» и авто-миксы ---
        self._played_urls = set()
        self._played_songs = set()
        self._buffer_dir = TemporaryDirectory(prefix="keyoko-wave-", ignore_cleanup_errors=True)
        self._preload_thread = self._preloaded = self._preload_url = None
        self._preload_id = 0
        self._waiting_preload = False
        self._wave_files = set()
        self._daily_thread = self._daily_pending = self._daily_index = None
        self._daily_id = 0
        self._daily_failed = set()
        self._daily_timer = QTimer(self)
        self._daily_timer.timeout.connect(self._check_daily_date)
        self._daily_timer.start(60000)
        self._wave_active = False
        self._wave_queue = []
        self._wave_queries = []
        self._wave_query_index = 0
        self._wave_fetching = False
        self._wave_play_when_ready = False
        self._wave_generation = 0
        self._wave_request_id = 0
        self._wave_retry_count = 0
        self._wave_stream_errors = 0
        self._wave_failed_source = None
        self._wave_recent = set(config.data.get("wave_recent") or [])
        self._wave_history = []
        self._wave_history_pos = -1
        self._wave_thread = None
        self._mix_threads = {}

        self.ui_options = read_options(config.data)
        self.init_ui()
        events.changed.connect(self._language_changed)
        self._setup_thumb_lazy_loading()
        self.restore_geometry()
        self.apply_settings()
        self.start_hotkey_listener()
        self._build_tray()

        self.player_timer = QTimer(self)
        self.player_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.player_timer.setInterval(60)
        self.player_timer.timeout.connect(self.on_player_tick)
        self.player_timer.start()

        self.eq_timer = QTimer(self)
        self.eq_timer.setInterval(33)
        self.eq_timer.timeout.connect(self._eq_tick)
        self.eq_timer.start()

        self.bg_timer = QTimer(self)
        self.bg_timer.setInterval(1000)
        self.bg_timer.timeout.connect(self.on_background_tick)
        self.bg_timer.start()

        self._config_save_timer = QTimer(self)
        self._config_save_timer.setSingleShot(True)
        self._config_save_timer.setInterval(450)
        self._config_save_timer.timeout.connect(config.save)
        self._keep_thread(self.player)
        if config.read_only:
            self.show_toast(tr("Ошибка чтения библиотеки. Сохранение отключено"), 8000)
        else:
            self.sync_starred()

    # ------------------------------------------------------------------
    # Построение интерфейса
    # ------------------------------------------------------------------
    def init_ui(self):
        self.root = QWidget()
        self.root.setObjectName("Root")
        self.root.setAutoFillBackground(False)
        self.setCentralWidget(self.root)

        self.backdrop_host = QWidget(self.root)
        self.backdrop_host.setObjectName("BackdropHost")
        self.backdrop_host.setAutoFillBackground(False)

        self.overlay = OverlayRoot(self.root)
        self.overlay.setObjectName("OverlayRoot")
        self.overlay.setAutoFillBackground(False)

        overlay_layout = QVBoxLayout(self.overlay)
        overlay_layout.setContentsMargins(14, 10, 14, 14)
        overlay_layout.setSpacing(10)

        # --- строка заголовка ---
        self.title_bar = TitleBar(self)
        self.title_bar.btn_settings.clicked.connect(self.open_settings)
        self.title_bar.btn_mini.clicked.connect(self.toggle_mini_mode)
        self.title_bar.btn_min.clicked.connect(self.showMinimized)
        self.title_bar.btn_max.clicked.connect(self.toggle_maximize)
        self.title_bar.btn_close.clicked.connect(self.close)
        overlay_layout.addWidget(self.title_bar)

        self.left_card = self._build_left_card()
        self.right_card = self._build_right_card()

        # Главный экран плеера — общий контейнер (левая + правая колонки).
        self.home_view = QWidget()
        self.home_view.setObjectName("HomeView")
        self.home_view.setAutoFillBackground(False)
        self.home_view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        home_layout = QHBoxLayout(self.home_view)
        home_layout.setContentsMargins(0, 0, 0, 0)
        home_layout.setSpacing(12)
        home_layout.addWidget(self.left_card, 0)
        home_layout.addWidget(self.right_card, 1)

        # Библиотека: отдельный виджет-контейнер (страницы 0/1 внутри него).
        # Экраны НЕ накладываются друг на друга: виден всегда только один.
        self.library_view = LibraryContainer(self)
        self._daily_start = QTimer(self)
        self._daily_start.setSingleShot(True)
        self._daily_start.timeout.connect(self._ensure_daily)
        self._daily_start.start(2000)

        # Алиас списка треков Библиотеки для существующего кода обложек.
        self.library_track_list = self.library_view.track_list

        # Страница «Результаты поиска» — полностью изолированный экран.
        self.search_page = SearchPage(self)
        self.search_page.back_clicked.connect(self.close_search_page)
        self.search_page.search_requested.connect(self.perform_search_from_page)

        # Главный стек страниц: 0 — главный экран, 1 — Библиотека,
        # 2 — результаты поиска. Виден всегда ровно один экран.
        self.root_stack = QStackedWidget()
        self.root_stack.setObjectName("RootStack")
        self.root_stack.setAutoFillBackground(False)
        self.root_stack.addWidget(self.home_view)      # 0 — плеер
        self.root_stack.addWidget(self.library_view)   # 1 — Библиотека
        self.root_stack.addWidget(self.search_page)    # 2 — результаты поиска
        self.profile = ProfilePage(self)
        self.root_stack.addWidget(self.profile)
        overlay_layout.addWidget(self.root_stack, 1)
        self.bottom_bar = self._build_bottom_bar()
        overlay_layout.addWidget(self.bottom_bar)

        # Панель текста песни создаётся в _build_right_card (колонка справа
        # от обложки) — здесь только подключаем её сигналы.
        self.lyrics_panel.seek_requested.connect(self._lyrics_seek)
        self.lyrics_panel.closed.connect(lambda: self._set_lyrics_active(False))

        # --- тост-уведомление ---
        self._toast = QLabel("", self.overlay)
        self._toast.setObjectName("Toast")
        self._toast.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._toast.hide()
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._toast.hide)

        # --- уголок изменения размера ---
        self._grip = QSizeGrip(self.overlay)
        self._grip.setFixedSize(18, 18)
        bind(self._grip, tr("Потяните, чтобы изменить размер"), 'setToolTip')

    def _build_left_card(self):
        card = QFrame()
        card.setObjectName("Glass")
        card.setMinimumWidth(320)
        card.setMaximumWidth(430)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        self.btn_library = bind(QPushButton(), tr("Библиотека  →"))
        self.btn_library.setObjectName("LibraryBtn")
        self.btn_library.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_library.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bind(self.btn_library, tr("Открыть полноэкранную Библиотеку: плейлисты и треки со звёздочкой"), 'setToolTip')
        self.btn_library.clicked.connect(self.open_library)
        layout.addWidget(self.btn_library)

        # «Моя волна» + выбор настроения — компактная полоска в левой панели
        wave_row = QHBoxLayout()
        wave_row.setSpacing(6)
        self.btn_wave = bind(WaveButton(), tr("Моя волна"))
        self.btn_wave.setObjectName("WaveBtn")
        self.btn_wave.setCheckable(True)
        self.btn_wave.setFixedHeight(36)
        self.btn_wave.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_wave.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bind(self.btn_wave, tr("Бесконечный поток похожих треков: анализ истории, сохранённых треков и выбранного настроения"), 'setToolTip')
        self.btn_wave.clicked.connect(self.toggle_wave)
        wave_row.addWidget(self.btn_wave, 0)

        self.btn_wave_filters = IconButton("filters", 36)
        bind(self.btn_wave_filters, tr("Фильтры волны"), "setToolTip")
        bind(self.btn_wave_filters, tr("Фильтры волны"), "setAccessibleName")
        self.btn_wave_filters.clicked.connect(self.open_wave_filters)
        self._update_filters_icon()
        wave_row.addWidget(self.btn_wave_filters)
        self.wave_mood_combo = MenuCombo()
        self.wave_mood_combo.setObjectName("MoodCombo")
        self.wave_mood_combo.setFixedHeight(36)
        self.wave_mood_combo.setMinimumWidth(96)
        for key in MOOD_ORDER:
            self.wave_mood_combo.addItem(tr(MOODS[key]["label"]), key)
        mood_key = config.data.get("wave_mood", "any")
        if mood_key in MOOD_ORDER:
            self.wave_mood_combo.setCurrentIndex(MOOD_ORDER.index(mood_key))
        bind(self.wave_mood_combo, tr("Настроение для «Моей волны»"), 'setToolTip')
        self.wave_mood_combo.currentIndexChanged.connect(self.on_wave_mood_changed)
        wave_row.addWidget(self.wave_mood_combo)
        wave_row.setStretch(2, 1)
        layout.addLayout(wave_row)

        # плейлисты
        pl_row = QHBoxLayout()
        pl_row.setSpacing(8)
        self.pl_combo = MenuCombo()
        self.pl_combo.setMinimumHeight(34)
        bind(self.pl_combo, tr("Текущий плейлист"), 'setToolTip')
        self.pl_combo.currentTextChanged.connect(self.on_playlist_change)
        pl_row.addWidget(self.pl_combo, 1)

        self.btn_new_playlist = IconButton("plus", 34, object_name="IconBtn")
        bind(self.btn_new_playlist, tr("Создать плейлист"), 'setToolTip')
        self.btn_new_playlist.clicked.connect(self.create_playlist)
        pl_row.addWidget(self.btn_new_playlist)

        self.btn_del_playlist = IconButton("trash", 34, object_name="IconBtn")
        bind(self.btn_del_playlist, tr("Удалить плейлист (кроме Default)"), 'setToolTip')
        self.btn_del_playlist.clicked.connect(self.delete_playlist)
        pl_row.addWidget(self.btn_del_playlist)

        # поиск
        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.search_input = QLineEdit()
        bind(self.search_input, tr("Трек или исполнитель"), 'setPlaceholderText')
        self.search_input.returnPressed.connect(self.perform_search)
        self.search_input.textChanged.connect(self._on_search_text_changed)
        search_row.addWidget(self.search_input, 1)

        self.search_indicator = SearchIndicator(card)
        search_row.addWidget(self.search_indicator)

        self.btn_search = bind(QPushButton(), tr("Найти"))
        self.btn_search.setObjectName("Accent")
        self.btn_search.setFixedWidth(104)
        self.btn_search.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_search.clicked.connect(self.perform_search)
        search_row.addWidget(self.btn_search)
        layout.addLayout(search_row)

        # кнопка «Миксы дня» (мульти-режим: YouTube + SoundCloud + VK)
        self.btn_mixes = bind(QPushButton(), tr("Автомиксы"))
        self.btn_mixes.setObjectName("Source")
        bind(self.btn_mixes, tr("Авто-миксы по духу: подборки по истории прослушиваний (YouTube + SoundCloud + VK)"), 'setToolTip')
        self.btn_mixes.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mixes.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_mixes.clicked.connect(self.open_mixes_menu)
        self.btn_mixes.setFixedHeight(36)
        wave_row.addWidget(self.btn_mixes)

        # ссылка
        link_row = QHBoxLayout()
        link_row.setSpacing(8)
        self.link_input = QLineEdit()
        bind(self.link_input, tr("Ссылка на трек"), 'setPlaceholderText')
        self.link_input.returnPressed.connect(self.add_track_by_link)
        link_row.addWidget(self.link_input, 1)
        self.btn_add_link = bind(QPushButton(), tr("Добавить"))
        self.btn_add_link.setFixedWidth(104)
        self.btn_add_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_link.clicked.connect(self.add_track_by_link)
        link_row.addWidget(self.btn_add_link)
        layout.addLayout(link_row)
        layout.addLayout(pl_row)

        # Блок «Треки плейлиста» — вплотную под полем ссылки и на всю
        # оставшуюся высоту колонки. Старый мини-блок «Результаты поиска»
        # удалён: результаты живут на отдельной странице поиска.
        track_box = QWidget()
        track_box_layout = QVBoxLayout(track_box)
        track_box_layout.setContentsMargins(0, 0, 0, 0)
        track_box_layout.setSpacing(4)

        track_head = QHBoxLayout()
        track_head.setSpacing(6)
        self.btn_shuffle = IconButton("shuffle", 30, object_name="Transport")
        bind(self.btn_shuffle, tr("Перемешать"), 'setToolTip')
        self.btn_shuffle.clicked.connect(self.toggle_shuffle)
        self.btn_repeat = IconButton("repeat", 30, object_name="Transport")
        bind(self.btn_repeat, tr("Повтор: выкл"), 'setToolTip')
        self.btn_repeat.clicked.connect(self.cycle_repeat)
        tracks_caption = bind(QLabel(), tr("Треки плейлиста"))
        tracks_caption.setObjectName("H2")
        track_head.addWidget(tracks_caption)
        self.lbl_playlist_count = QLabel("0")
        self.lbl_playlist_count.setObjectName("Tiny")
        track_head.addWidget(self.lbl_playlist_count)
        track_head.addStretch(1)
        track_head.addWidget(self.btn_shuffle)
        track_head.addWidget(self.btn_repeat)
        track_box_layout.addLayout(track_head)

        self.track_list = TrackListWidget()
        self.track_list.setItemDelegate(TrackDelegate(self))
        self.track_list.play_requested.connect(self._play_pressed_row)
        self.track_list.setCursor(Qt.CursorShape.PointingHandCursor)
        self.track_list.delete_requested.connect(self.remove_track)
        track_box_layout.addWidget(self.track_list, 1)

        layout.addWidget(track_box, 1)

        return card

    def _build_right_card(self):
        card = QFrame()
        card.setObjectName("Glass")

        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 16, 20, 18)
        layout.setSpacing(12)

        content_row = QHBoxLayout()
        content_row.setSpacing(14)
        cover_column = QVBoxLayout()
        cover_column.setSpacing(10)
        self.cover_view = CoverView()
        self.cover_view.clicked.connect(self.open_cover_fullscreen)
        cover_column.addWidget(self.cover_view, 1)
        content_row.addLayout(cover_column, 1)
        self.lyrics_panel = LyricsPanel(card, self._lyrics_position)
        policy = self.lyrics_panel.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.lyrics_panel.setSizePolicy(policy)
        content_row.addWidget(self.lyrics_panel, 0)
        layout.addLayout(content_row, 1)

        self.btn_lyrics = IconButton("mic", 36, object_name="IconBtn")
        bind(self.btn_lyrics, tr("Текст песни (караоке)"), 'setToolTip')
        self.btn_lyrics.clicked.connect(self.toggle_lyrics)


        return card

    def _show_home_info(self, index):
        self.lbl_title.setVisible(index == 0)
        self.lbl_album.setVisible(index == 0 and bool(self.lbl_album._full))
        self.lbl_meta.setVisible(index == 0)
        self.lbl_now_playing.setVisible(index != 0 and bool(self.lbl_now_playing._full))

    def _build_bottom_bar(self):
        """Постоянная нижняя панель управления (перемотка + эквалайзер + транспорт)."""
        bar = QFrame()
        bar.setObjectName("Glass")
        bar.setMinimumHeight(128)

        layout = QVBoxLayout(bar)
        layout.setContentsMargins(20, 8, 20, 10)
        layout.setSpacing(5)

        # Равные боковые колонки сохраняют центр при смене шрифта и темы.
        info_row = QGridLayout()
        info_row.setHorizontalSpacing(0)
        info_row.setVerticalSpacing(2)
        info_row.setColumnStretch(1, 1)
        lyrics_actions = QWidget()
        lyrics_actions.setFixedWidth(132)
        extras = QHBoxLayout(lyrics_actions)
        extras.setContentsMargins(0, 0, 0, 0)
        extras.setSpacing(4)
        extras.addStretch()
        extras.addWidget(self.btn_lyrics)
        self.lyrics_link = bind(QPushButton(), tr("Текст"))
        self.lyrics_link.setObjectName("Source")
        self.lyrics_link.setCheckable(True)
        self.lyrics_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lyrics_link.clicked.connect(self.toggle_lyrics)
        extras.addWidget(self.lyrics_link)
        info_row.setColumnMinimumWidth(0, lyrics_actions.width())
        info_row.addWidget(lyrics_actions, 0, 2, 2, 1)
        self.lbl_title = bind(ElidedLabel(), tr("Ничего не играет"), 'set_full_text')
        self.lbl_title.setObjectName("NowTitle")
        self.lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font_title = QFont(self.lbl_title.font())
        font_title.setPointSize(14)
        font_title.setBold(True)
        self.lbl_title.setFont(font_title)
        self.lbl_title.setFixedHeight(30)
        self.lbl_title.setMinimumWidth(200)
        self.lbl_title.setSizePolicy(QSizePolicy.Policy.Expanding,
                                     QSizePolicy.Policy.Fixed)

        self.lbl_meta = bind(ElidedLabel(), tr("Найдите песню или выберите трек в плейлисте"), 'set_full_text')
        self.lbl_meta.setObjectName("NowMeta")
        self.lbl_meta.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_meta.setFixedHeight(20)
        self.lbl_meta.setMinimumWidth(200)
        self.lbl_meta.setSizePolicy(QSizePolicy.Policy.Expanding,
                                    QSizePolicy.Policy.Fixed)

        info_row.addWidget(self.lbl_title, 0, 1)
        self.lbl_album = link_label(ElidedLabel(), lambda: self.open_profile(self._pending, True))
        self.lbl_album.setObjectName("NowMeta")
        self.lbl_album.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_album.setFixedHeight(18)
        self.lbl_album.hide()
        info_row.addWidget(self.lbl_album, 1, 1)
        info_row.addWidget(self.lbl_meta, 2, 1)
        layout.addLayout(info_row)
        # На других страницах остаётся только компактная кликабельная строка.
        self.root_stack.currentChanged.connect(self._show_home_info)

        # Полное название играющего трека — прямо над ползунком перемотки:
        # видно и из «Библиотеки», и из «Поиска», не разворачивая главный экран.
        self.lbl_now_playing = ClickableElidedLabel("")
        self.lbl_now_playing.setObjectName("NowPlayingBar")
        self.lbl_now_playing.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.lbl_now_playing.setAlignment(Qt.AlignmentFlag.AlignCenter)
        np_font = QFont(self.lbl_now_playing.font())
        np_font.setPointSize(10)
        np_font.setBold(True)
        self.lbl_now_playing.setFont(np_font)
        self.lbl_now_playing.setStyleSheet(
            "color: rgba(255, 255, 255, 235); background: transparent;"
            "padding: 0 6px;")
        np_shadow = QGraphicsDropShadowEffect(self.lbl_now_playing)
        np_shadow.setBlurRadius(9)
        np_shadow.setOffset(0, 1)
        np_shadow.setColor(QColor(0, 0, 0, 170))
        self.lbl_now_playing.setGraphicsEffect(np_shadow)
        self.lbl_now_playing.hide()
        policy = self.lbl_now_playing.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.lbl_now_playing.setSizePolicy(policy)
        info_row.addWidget(self.lbl_now_playing, 0, 1)
        # Клик по названию трека открывает главный экран плеера (index 0),
        # где разворачивается большая обложка текущего трека.
        bind(self.lbl_now_playing, tr("Клик — открыть главный экран плеера"), 'setToolTip')
        self.lbl_now_playing.clicked.connect(
            lambda: self.root_stack.setCurrentIndex(0))

        seek_row = QHBoxLayout()
        seek_row.setSpacing(10)
        self.lbl_time_now = QLabel("00:00")
        self.lbl_time_now.setObjectName("Time")
        self.lbl_time_now.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_time_now.setFixedWidth(76)

        self.seek_slider = SeekSlider()
        self.seek_slider.setObjectName("Seek")
        bind(self.seek_slider, tr("Перемотка трека"), 'setToolTip')
        self.seek_slider.seek_from_user.connect(self.on_seek_from_user)

        self.lbl_time_total = QLabel("--:--")
        self.lbl_time_total.setObjectName("Time")
        self.lbl_time_total.setFixedWidth(76)

        seek_row.addWidget(self.lbl_time_now)
        seek_row.addWidget(self.seek_slider, 1)
        seek_row.addWidget(self.lbl_time_total)
        layout.addLayout(seek_row)

        controls = QHBoxLayout()
        controls.setSpacing(10)

        self.btn_prev = IconButton("prev", 44, object_name="Transport")
        bind(self.btn_prev, tr("Предыдущий трек"), 'setToolTip')
        self.btn_prev.clicked.connect(self.prev_track)

        self.btn_play = IconButton("play", 58, object_name="PlayBtn")
        bind(self.btn_play, tr("Воспроизведение / пауза"), 'setToolTip')
        self.btn_play.clicked.connect(self.toggle_play)

        self.btn_next = IconButton("next", 44, object_name="Transport")
        bind(self.btn_next, tr("Следующий трек"), 'setToolTip')
        self.btn_next.clicked.connect(self.next_track)

        volume_box = QHBoxLayout()
        volume_box.setSpacing(8)
        volume_icon = SpeakerIcon(size=18)
        self.vol_slider = SeekSlider()
        self.vol_slider.setPageStep(10)
        bind(self.vol_slider, tr("Громкость"), "setAccessibleName")
        self.vol_slider.setObjectName("Volume")
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(int(config.data.get("volume", 70)))
        self.vol_slider.setFixedWidth(96)
        self.vol_slider.setMinimumHeight(20)
        bind(self.vol_slider, tr("Громкость"), 'setToolTip')
        self.vol_slider.valueChanged.connect(self.set_volume)
        volume_box.addWidget(volume_icon)
        volume_box.addWidget(self.vol_slider)

        ratings = QWidget()
        ratings.setFixedWidth(122)
        row = QHBoxLayout(ratings)
        row.setContentsMargins(0, 0, 0, 0)
        self.btn_favorite = IconButton("favorite", 42, object_name="Transport")
        self.btn_block = IconButton("broken_star", 42, object_name="Transport")
        bind(self.btn_block, tr("Больше не предлагать"), "setToolTip")
        self.btn_favorite.clicked.connect(self._favorite_current)
        self.btn_block.clicked.connect(self.block_current)
        row.addWidget(self.btn_favorite)
        row.addWidget(self.btn_block)
        row.addStretch()
        controls.addWidget(ratings)
        self._refresh_ratings()
        if self.blocked.read_error or self.blocked.artists.read_error:
            QTimer.singleShot(0, lambda: self.show_toast(tr("Не удалось прочитать чёрный список")))
        controls.addStretch(1)
        controls.addWidget(self.btn_prev)
        controls.addWidget(self.btn_play)
        controls.addWidget(self.btn_next)
        controls.addStretch(1)
        controls.addLayout(volume_box)
        layout.addLayout(controls)

        return bar

    # ------------------------------------------------------------------
    # Внешний вид / настройки
    # ------------------------------------------------------------------
    def _language_changed(self):
        combo = self.wave_mood_combo
        blocked = combo.blockSignals(True)
        try:
            for index, key in enumerate(MOOD_ORDER):
                combo.setItemText(index, tr(MOODS[key]["label"]))
        finally:
            combo.blockSignals(blocked)
        self.track_list.viewport().update()
        self.update()

    def apply_settings(self):
        self._apply_settings(refresh_background=True)

    def _apply_settings(self, refresh_background=True):
        app = QApplication.instance()
        available = init_app_fonts()
        family = config.data.get("font_family")
        if not family or family == "auto":
            family = current_theme()["font"]
        if family not in available:
            family = DEFAULT_FONT if DEFAULT_FONT in available else available[0]
        size = int(config.data.get("font_size") or 10)

        theme_key = config.data.get("theme") or "gothic"
        if theme_key not in THEMES:
            theme_key = "gothic"
        config.data["theme"] = theme_key

        if app is not None:
            app.setFont(QFont(family, size))
            app.setStyleSheet(build_stylesheet(
                family,
                size,
                config.data.get("panel_transparency", 0),
                current_theme(),
                panel_opacity=config.data.get("opacity", 100),
                panel_borders=config.data.get("panel_borders", True),
            ))
            palette = app.palette()
            theme = current_theme()
            palette.setColor(QPalette.ColorRole.Window, QColor(theme["bg"]))
            palette.setColor(QPalette.ColorRole.WindowText, QColor(theme["text"]))
            palette.setColor(QPalette.ColorRole.Base, QColor(theme["popup_bg"]))
            palette.setColor(QPalette.ColorRole.AlternateBase, QColor(theme["popup_bg"]))
            palette.setColor(QPalette.ColorRole.Text, QColor(theme["text"]))
            palette.setColor(QPalette.ColorRole.Button, QColor(theme["popup_bg"]))
            palette.setColor(QPalette.ColorRole.ButtonText, QColor(theme["text"]))
            palette.setColor(QPalette.ColorRole.Highlight, QColor(theme["accent"]))
            palette.setColor(QPalette.ColorRole.HighlightedText, QColor(theme["accent_text"]))
            app.setPalette(palette)

        try:
            self.setWindowOpacity(1.0)
        except Exception:
            pass

        self.overlay.set_dim(config.data.get("dim", 35))
        if refresh_background:
            self.apply_background()
        else:
            self.layout_backdrop()
            self._ensure_bg_video_running()
        if not getattr(self, "_initial_lists_loaded", False):
            self.refresh_playlist_combo()
            self.load_playlist_to_ui()
            self._initial_lists_loaded = True
        apply_ui(self, self.ui_options)
        for cls in (QPushButton, SpeakerIcon):
            for w in self.findChildren(cls):
                w.update()
        if hasattr(self, "cover_view"):
            self.cover_view.update()
        if isinstance(self._bg_widget, BackdropDefault):
            self._bg_widget.update()
        if self.lyrics_panel.isVisible():
            self.lyrics_panel._restyle()
        self.overlay.update()
        self.update()

    def set_theme(self, key):
        """Быстрое переключение темы из шапки."""
        if key not in THEMES:
            return
        config.data["theme"] = key
        config.data["font_family"] = "auto"
        config.save()
        self.apply_settings()
        self.show_toast(theme_label(THEMES[key]))

    def open_settings(self):
        dialog = SettingsDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def apply_proxy_settings(self):
        track = self._pending
        pos = max(self._last_position, self.player.get_time())
        paused = self.player.get_state() == vlc.State.Paused
        self.player.reset(self._stream_generation, vlc_proxy_args())
        if track:
            self.play_url(track["url"], track["title"], track["source"],
                          track["thumb_url"], track["uploader"],
                          from_wave=track.get("from_wave", False),
                          resume=pos, paused=paused, daily=track.get("daily"), provider_id=track.get("provider_id", ""))
        self._failed_thumbs.clear()
        self._cover_search_seen.clear()
        self._schedule_visible_thumbs()
    def _keep_thread(self, thread):
        """Retain active QThreads and finish shutdown only after they exit."""
        if self._shutdown_pending:
            thread.deleteLater()
            return
        self._threads.add(thread)
        thread.finished.connect(self._on_worker_finished)
        worker = getattr(thread, "worker", None)
        if worker is not None:
            thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _on_worker_finished(self):
        thread = self.sender()
        if thread is not None:
            self._threads.discard(thread)
            if thread is self._likes_thread:
                self._likes_thread = None
                self._start_downloads()
                if thread.isInterruptionRequested() and not self._shutdown_pending:
                    self.copy_status_changed.emit("")
            # Сбрасываем ссылки на завершённые потоки: иначе вызов isRunning()
            # на уже удалённом (deleteLater) C++ объекте роняет приложение.
            for attr in ("_cover_search_thread", "_thumb_thread", "_search_thread",
                         "_search_thumb_thread", "_stream_thread", "_url_thread",
                         "_wave_thread", "_preload_thread", "_daily_thread"):
                if getattr(self, attr, None) is thread:
                    setattr(self, attr, None)
            mix_threads = getattr(self, "_mix_threads", None)
            if isinstance(mix_threads, dict):
                for name, mix_thread in list(mix_threads.items()):
                    if mix_thread is thread:
                        mix_threads.pop(name, None)
        if self._shutdown_pending and not self._threads:
            self._shutdown_ready = True
            QTimer.singleShot(0, self._finish_shutdown)

    def _finish_shutdown(self):
        self._buffer_dir.cleanup()
        dispose(self.bg_player, self.bg_instance)
        self.bg_player = self.bg_instance = None
        self.close()
        QApplication.instance().quit()

    @staticmethod
    def _thread_is_running(thread):
        if thread is None:
            return False
        try:
            return thread.isRunning()
        except RuntimeError:
            return False

    # ------------------------------------------------------------------
    # Обои: видео и картинки на весь фон
    # ------------------------------------------------------------------
    def _configure_bg_player(self):
        try:
            self.bg_player.video_set_mouse_input(False)
            self.bg_player.video_set_key_input(False)
        except Exception:
            pass

    def apply_background(self):
        previous = getattr(self, "_bg_widget", None)
        if self.bg_player is not None:
            self.bg_player.stop()
        if previous is not None:
            try:
                previous.hide()
                previous.setParent(None)
                previous.deleteLater()
            except Exception:
                pass
        self._bg_widget = None
        self._bg_video = None
        self._bg_aspect_known = False

        path = config.data.get("background")
        widget = None
        if path and os.path.exists(path):
            ext = os.path.splitext(path)[1].lower()
            if ext in VIDEO_EXT:
                widget = BackdropVideo(self.backdrop_host)
                self._bg_video = widget
            elif ext in IMAGE_EXT:
                widget = BackdropImage(self.backdrop_host, path)
        if widget is None:
            widget = BackdropDefault(self.backdrop_host)

        self._bg_widget = widget
        self.overlay.set_video_mode(self._bg_video is not None)
        widget.show()
        self.layout_backdrop()

        if self._bg_video is not None:
            if self.bg_instance is None:
                self.bg_instance = vlc.Instance("--quiet", "--no-audio", "--no-video-title-show",
                                                "--input-repeat=65535")
                self.bg_player = self.bg_instance.media_player_new()
                self._configure_bg_player()
            self._bg_video.attach(self.bg_instance, self.bg_player, path)
            self._bg_video.update_cover_geometry()
            self._bg_video.lower()

        self.backdrop_host.lower()
        self.overlay.raise_()

    def layout_backdrop(self):
        rect = self.root.rect()
        self.backdrop_host.setGeometry(rect)
        self.overlay.setGeometry(rect)

        widget = getattr(self, "_bg_widget", None)
        if widget is not None:
            if isinstance(widget, BackdropVideo):
                widget.update_cover_geometry()
            else:
                widget.setGeometry(self.backdrop_host.rect())
            widget.lower()

        self.backdrop_host.lower()
        self.overlay.raise_()

        if hasattr(self, "_toast") and self._toast.isVisible():
            self._place_toast()
        if hasattr(self, "_grip"):
            self._grip.move(self.overlay.width() - self._grip.width() - 4,
                            self.overlay.height() - self._grip.height() - 2)
            self._grip.raise_()

    def on_background_tick(self):
        if self._shutdown_pending or self._bg_video is None:
            return
        try:
            state = self.bg_player.get_state()
        except Exception:
            return
        if state in (vlc.State.Ended, vlc.State.Error, vlc.State.Stopped):
            try:
                self.bg_player.set_time(0)
                self.bg_player.play()
            except Exception:
                pass
            return
        if not self._bg_aspect_known:
            width = self.bg_player.video_get_width()
            height = self.bg_player.video_get_height()
            if width > 0 and height > 0:
                self._bg_aspect_known = True
                self._bg_video.set_aspect(width / height)

    # ------------------------------------------------------------------
    # Геометрия окна
    # ------------------------------------------------------------------
    def restore_geometry(self):
        geometry = config.data.get("geometry")
        if isinstance(geometry, list) and len(geometry) == 4:
            try:
                x, y, w, h = [int(v) for v in geometry]
                screen = QApplication.primaryScreen()
                if screen is not None:
                    available = screen.availableGeometry()
                    if not available.intersects(QRect(x, y, w, h)):
                        x, y = available.x() + 40, available.y() + 40
                self.setGeometry(x, y, max(980, w), max(640, h))
            except (TypeError, ValueError):
                pass
        if config.data.get("maximized"):
            self.showMaximized()

    def save_geometry(self):
        geometry = self.normalGeometry() if self.isMaximized() else self.geometry()
        config.data["geometry"] = [geometry.x(), geometry.y(),
                                   geometry.width(), geometry.height()]
        config.data["maximized"] = bool(self.isMaximized())

    def toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
            self.title_bar.btn_max.set_mode("maximize")
        else:
            self.showMaximized()
            self.title_bar.btn_max.set_mode("restore")

    def toggle_mini_mode(self):
        if not self._is_mini:
            self._old_geometry = self.geometry()
            self.setMinimumSize(560, 540)
            self.left_card.hide()
            target = QRect(self.geometry().topLeft(), QSize(560, 620))
            self._animate_geometry(target)
            self.title_bar.btn_mini.set_mode("restore")
            self._is_mini = True
        else:
            self.setMinimumSize(980, 640)
            self.left_card.show()
            geometry = getattr(self, "_old_geometry", None)
            if geometry is not None:
                self._animate_geometry(geometry)
            else:
                self._animate_geometry(QRect(self.x(), self.y(), 1220, 790))
            self.title_bar.btn_mini.set_mode("mini")
            self._is_mini = False
        self.adjust_left_width(force=True)

    def _animate_geometry(self, target):
        """Плавно тянем окно к новому размеру (мини-режим)."""
        try:
            anim = QPropertyAnimation(self, b"geometry", self)
            anim.setDuration(240)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.setStartValue(self.geometry())
            anim.setEndValue(target)
            anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
            self._mini_anim = anim
        except Exception:
            self.setGeometry(target)

    def _build_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self._tray = QSystemTrayIcon(QIcon(resource_path("icon.ico")), self)
        self._tray.setToolTip(APP_NAME)
        menu = QMenu()
        act_open = bind(menu.addAction(""), tr("Открыть / Скрыть"))
        act_open.triggered.connect(self.toggle_tray_visibility)
        act_play = bind(menu.addAction(""), tr("Пауза / Продолжить"))
        act_play.triggered.connect(self.toggle_play)
        act_next = bind(menu.addAction(""), tr("Следующий"))
        act_next.triggered.connect(self.next_track)
        act_prev = bind(menu.addAction(""), tr("Предыдущий"))
        act_prev.triggered.connect(self.prev_track)
        menu.addSeparator()
        act_quit = bind(menu.addAction(""), tr("Выход"))
        act_quit.triggered.connect(self.quit_app)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

    def toggle_tray_visibility(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()
            try:
                self.setWindowOpacity(1.0)
            except Exception:
                pass

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.toggle_tray_visibility()

    def quit_app(self):
        try:
            if self._tray is not None:
                self._tray.hide()
        except Exception:
            pass
        self.close()

    def adjust_left_width(self, force=False):
        card = getattr(self, "left_card", None)
        if card is None or self._is_mini:
            return
        compact = self.height() < 700
        card.layout().setSpacing(5 if compact else 8)
        self.bottom_bar.layout().setSpacing(1 if compact else 5)
        width = self.width()
        target = int(max(368, min(444, width * 0.34)))
        if force or abs(target - self._left_width) > 4:
            self._left_width = target
            card.setMinimumWidth(target)
            card.setMaximumWidth(target + 16)

    def _ensure_bg_video_running(self, force_hwnd=False):
        if self._shutdown_pending or self._bg_video is None:
            return
        self.layout_backdrop()
        try:
            if force_hwnd or not self.bg_player.is_playing():
                self.bg_player.set_hwnd(int(self._bg_video.winId()))
                self.bg_player.play()
        except Exception:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        first_show = not self._chrome_applied
        if first_show:
            self._chrome_applied = True
            enable_windows_chrome(self)
        self.layout_backdrop()
        if self._bg_video is not None:
            QTimer.singleShot(50, lambda f=first_show: self._ensure_bg_video_running(force_hwnd=f))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "overlay") and hasattr(self, "backdrop_host"):
            self.adjust_left_width()
            self.layout_backdrop()

    # ------------------------------------------------------------------
    # Плейлисты
    # ------------------------------------------------------------------
    def refresh_playlist_combo(self):
        if not hasattr(self, "pl_combo"):
            return
        self.pl_combo.blockSignals(True)
        self.pl_combo.clear()
        names = list(config.data["playlists"].keys())
        self.pl_combo.addItems(names)
        current = config.data.get("current_playlist")
        if current in config.data["playlists"]:
            self.pl_combo.setCurrentText(current)
        elif names:
            self.pl_combo.setCurrentText(names[0])
        self.pl_combo.blockSignals(False)
        self.btn_del_playlist.setEnabled(self.pl_combo.currentText() != "Default")

    def create_playlist(self):
        name, ok = KeyokoDialog.get_text(
            self,
            tr("Новый плейлист"),
            tr("Введите название:"),
            placeholder=tr("Название плейлиста…"),
        )
        name = (name or "").strip()
        if not ok or not name:
            return
        if name in config.data["playlists"]:
            self.show_toast(tr("Такой плейлист уже есть"))
            return
        config.data["playlists"][name] = []
        config.data["current_playlist"] = name
        config.save()
        self.refresh_playlist_combo()
        self.load_playlist_to_ui()
        self.show_toast(tr("Плейлист «{}» создан", name))

    def delete_playlist(self):
        name = self.pl_combo.currentText()
        if not name:
            return
        if name == "Default":
            self.show_toast(tr("Плейлист Default удалить нельзя"))
            return
        if not KeyokoDialog.confirm(
            self,
            tr("Удалить плейлист"),
            tr("Удалить плейлист «{}»?", name),
            confirm_text=tr("Удалить"),
            cancel_text=tr("Отмена"),
            destructive=True,
        ):
            return
        config.data["playlists"].pop(name, None)
        if config.data.get("current_playlist") == name:
            config.data["current_playlist"] = "Default"
        config.save()
        self.refresh_playlist_combo()
        self.load_playlist_to_ui()
        self.show_toast(tr("Плейлист «{}» удалён", name))

    def on_playlist_change(self, name):
        if not name:
            return
        config.data["current_playlist"] = name
        config.save()
        self.btn_del_playlist.setEnabled(name != "Default")
        self.load_playlist_to_ui()
        self._refresh_search_star_states()

    def load_playlist_to_ui(self):
        if not hasattr(self, "track_list"):
            return
        scroll_bar = self.track_list.verticalScrollBar()
        saved_scroll = scroll_bar.value() if scroll_bar is not None else 0

        self.track_list.clear()
        playlist_name = config.data.get("current_playlist")
        tracks = config.data["playlists"].get(playlist_name, [])
        for index, track in enumerate(tracks):
            url = track.get("url", "")
            data = {
                **details(track),
                "index": index,
                "title": track.get("title", tr("Без названия")),
                "url": url,
                "uploader": track.get("uploader", ""),
                "source": detect_url_source(url, track.get("source", "youtube")),
                "id": track.get("id", ""),
                "thumbnail": str(track.get("thumbnail") or ""),
                "duration": track.get("duration", ""),
                "thumb": self._thumb_for_track(track),
            }
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, data)
            item.setSizeHint(QSize(80, TrackDelegate.ROW_HEIGHT))
            self.track_list.addItem(item)

        QTimer.singleShot(0, self._load_visible_thumbs)
        bind(self.lbl_playlist_count, str(len(tracks)))
        self.restore_playing_row()
        if scroll_bar is not None and saved_scroll > 0:
            scroll_bar.setValue(min(saved_scroll, scroll_bar.maximum()))
            QTimer.singleShot(
                0, lambda: scroll_bar.setValue(
                    min(saved_scroll, scroll_bar.maximum())))

    def restore_playing_row(self):
        if not self._playing_url:
            return
        current = self.track_list.currentItem()
        if current and (current.data(Qt.ItemDataRole.UserRole) or {}).get("url") == self._playing_url:
            return
        for row in range(self.track_list.count()):
            data = self.track_list.item(row).data(Qt.ItemDataRole.UserRole) or {}
            if data.get("url") == self._playing_url:
                self.track_list.setCurrentRow(row)
                return

    def save_track_to_current_playlist(self, title, url, extra=None):
        if not url:
            return
        playlist_name = config.data.get("current_playlist")
        playlist = config.data["playlists"].setdefault(playlist_name, [])
        if any(track.get("url") == url for track in playlist):
            self.show_toast(tr("Этот трек уже есть в плейлисте"))
            return
        entry = {
            "title": title or tr("Без названия"),
            "url": url,
            "source": detect_url_source(url, (extra or {}).get("source", "youtube")),
        }
        if extra:
            for key in ("uploader", "duration", "id", "thumbnail", "album", "album_id"):
                if extra.get(key):
                    entry[key] = extra[key]
        playlist.append(entry)
        config.save()
        self.load_playlist_to_ui()
        self.show_toast(tr("Добавлено в «{}»", playlist_name))

    def is_in_current_playlist(self, url):
        return any(identity(t["url"]) == identity(url) for t in
                   config.data["playlists"].get(config.data["current_playlist"], []))

    def _refresh_ratings(self):
        track = self._pending
        starred = bool(track and self.is_starred(track["url"]))
        self.btn_favorite.setEnabled(bool(track))
        self.btn_favorite.set_active(starred)
        bind(self.btn_favorite, tr("Убрать из избранного") if starred else tr("В избранное и скачать"), "setToolTip")
        hidden = bool(track and self.blocked.track_matches(track))
        self.btn_block.set_active(hidden)
        self.btn_block.setEnabled(bool(track) and not hidden)

    def _favorite_current(self):
        if self._pending:
            t = self._pending
            self.toggle_star(dict(t, id=t["provider_id"], thumbnail=t["thumb_url"]))

    def block_current(self):
        self.block_track(self._pending)

    def block_track(self, track):
        if not track:
            return
        try:
            self.blocked.add(track)
        except OSError:
            self.show_toast(tr("Не удалось сохранить чёрный список"))
            return

        favs = config.data["favorites"]
        hidden_keys = set(identifiers(track))
        for item in list(favs):
            if not hidden_keys.isdisjoint(identifiers(item)):
                favs.remove(item)
                key = identity(item["url"])
                self._download_queue.pop(key, None)
                if self._likes_thread:
                    self._likes_thread.cancelled.add(key)

        self._prune_recommendations("Трек скрыт из рекомендаций")

    def block_artist(self, name):
        try:
            self.blocked.artists.add(name)
        except OSError:
            self.show_toast(tr("Не удалось сохранить чёрный список"))
            return
        self.profile.refresh_block()
        self._prune_recommendations("Исполнитель скрыт из рекомендаций")

    def _prune_recommendations(self, message):
        allowed = self.blocked.allowed
        self._daily_lists()  # Prune cached recommendations before saving.
        current = bool(self._pending and self.blocked.matches(self._pending))
        if self._wave_active:
            pos = self._wave_history_pos
            self._wave_history_pos = len(allowed(self._wave_history[:pos+1])) - 1
            self._wave_history = allowed(self._wave_history)
            self._wave_queue = allowed(self._wave_queue)
            waiting = self._waiting_preload
            if not self._wave_queue or self._wave_queue[0]["url"] != self._preload_url:
                self._cancel_preload()
            if current or (waiting and not self._waiting_preload):
                self.wave_next()
            else:
                self._preload_next()
        elif self._waiting_daily and self.blocked.matches(self._waiting_daily):
            self._skip_hidden_daily()
        elif current and self._pending.get("daily") is not None:
            self._skip_hidden_daily()
        elif self._search_queue and self._search_queue[0].get("daily") is not None:
            self._search_queue[:] = allowed(self._search_queue)
            if self._preload_url and not any(t["url"] == self._preload_url for t in self._search_queue):
                self._cancel_preload()
                self._preload_next()
        shown = self.search_page.track_data()
        if shown and shown[0].get("daily") is not None:
            self.search_page.populate(allowed(shown))
        self._refresh_library()
        self._daily_start.start(150)
        if config.save():
            self.show_toast(tr(message), 1800)
        else:
            self.show_toast(tr("Не удалось сохранить изменения"))

    def is_starred(self, url):
        key = identity(url)
        return any(identity(t["url"]) == key for t in starred_tracks())

    def toggle_membership(self, data):
        name = config.data["current_playlist"]
        if self.is_in_current_playlist(data["url"]):
            self._remove_from_playlist(name, data["url"])
        else:
            self.save_track_to_current_playlist(data["title"], data["url"], data)
            self._refresh_search_star_states()

    def _remove_from_playlist(self, name, url):
        rows = config.data["playlists"].get(name, [])
        previous = rows[:]
        rows[:] = [t for t in rows if identity(t["url"]) != identity(url)]
        if not config.save():
            rows[:] = previous
            self.show_toast(tr("Не удалось сохранить изменения"))
            return
        self._refresh_library()
        self.show_toast(tr("Убрано только из «{}»", name))

    def _refresh_library(self):
        self.load_playlist_to_ui()
        if self.library_view.isVisible():
            self.library_view.refresh_all()
        self._refresh_search_star_states()
        self._refresh_ratings()

    def toggle_star(self, data):
        url = data["url"]
        key = identity(url)
        favs = config.data["favorites"]
        track = next((t for t in favs if identity(t["url"]) == key), None)
        if track is None:
            track = {k: data.get(k, "") for k in
                     ("url","title","uploader","source","duration","thumbnail","id","album","album_id")}
            favs.append(track)
            rows = config.data["playlists"][config.data["current_playlist"]]
            added = not self.is_in_current_playlist(url)
            if added:
                rows.append(track.copy())
            if not config.save():
                favs.remove(track)
                if added:
                    rows.pop()
                self.show_toast(tr("Не удалось сохранить избранное"))
                return
            self.queue_downloads([track], get_proxy_url())
            self.show_toast(tr("Добавлено в избранное"))
        else:
            favs.remove(track)
            if not config.save():
                favs.append(track)
                self.show_toast(tr("Не удалось сохранить избранное"))
                return
            self._download_queue.pop(key, None)
            if self._likes_thread is not None:
                self._likes_thread.cancelled.add(key)
            self._delete_copy(track)
        self._refresh_library()

    def _delete_copy(self, track, attempt=0):
        url = track["url"]
        if self.is_starred(url):
            return
        copies = config.data["downloads"]
        try:
            path = exact_copy(downloads_dir(), url, copies, track.get("id", ""))
            current = self._stream_direct_url
            if path and current and identity(current) == identity(path):
                self.stop_playback()
            removed = remove_copy(downloads_dir(), url, copies, starred_tracks(), track.get("id", ""))
        except OSError:
            if attempt < 6 and not self._shutdown_pending:
                QTimer.singleShot(350, lambda: self._delete_copy(track, attempt+1))
            else:
                self.show_toast(tr("Звезда снята, файл занят или недоступен"))
            return
        if removed:
            copies.pop(identity(url), None)
            if is_local_path(url) and identity(url) == identity(path):
                for rows in config.data["playlists"].values():
                    rows[:] = [t for t in rows if identity(t["url"]) != identity(url)]
            config.save()
            self._refresh_library()
        self.show_toast(tr("Звезда снята, копия удалена") if removed else
                        tr("Звезда снята. Отдельная копия не найдена"))

    def sync_starred(self):
        if not config.read_only:
            self.queue_downloads(starred_tracks(), get_proxy_url(), quiet=True)

    def download_pending(self, key):
        active = self._likes_thread
        return key in self._download_queue or bool(
            active and key in active.keys and key not in active.cancelled)

    def queue_downloads(self, tracks, proxy, *, quiet=False):
        if self._shutdown_pending:
            return None
        active = self._likes_thread
        for t in tracks:
            url = t.get("url")
            if not url:
                continue
            key = identity(url)
            if is_local_path(url) and os.path.dirname(key) == os.path.normcase(downloads_dir()):
                continue
            if active and key in active.keys and key not in active.cancelled:
                continue
            self._download_queue[key] = dict(t)
        if self._download_queue:
            self._download_proxy = proxy
            self._download_quiet &= quiet
        return self._start_downloads()

    def _start_downloads(self):
        if self._shutdown_pending or self._likes_thread is not None or not self._download_queue:
            return self._likes_thread
        thread = LikesDownloadThread(list(self._download_queue.values()), downloads_dir(),
                                     self._download_proxy)
        self._download_queue.clear()
        thread.downloaded.connect(self._download_ready, Qt.ConnectionType.QueuedConnection)
        thread.checked.connect(self.copy_status_changed.emit, Qt.ConnectionType.QueuedConnection)
        if not self._download_quiet:
            thread.finished_ok.connect(self._download_status)
        self._download_quiet = True
        self._likes_thread = thread
        self._keep_thread(thread)
        return thread

    def _download_status(self, ok, message):
        if not ok and not self._shutdown_pending:
            self.show_toast(message + tr(" · Повторить можно в настройках"), 4000)

    def _download_ready(self, url, meta):
        config.data["downloads"][identity(url)] = meta
        if self._shutdown_pending:
            config.save()
        else:
            self._config_save_timer.start()
        if not self.is_starred(url):
            self._delete_copy({"url": url})

    def remove_track(self, row):
        name = config.data["current_playlist"]
        playlist = config.data["playlists"].get(name, [])
        if 0 <= row < len(playlist):
            self._remove_from_playlist(name, playlist[row]["url"])

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Библиотека: переключение главного экрана и Библиотеки
    # ------------------------------------------------------------------
    def open_library(self):
        self._daily_start.start(150)
        # «Библиотека» всегда открывает обзорную страницу (даже если прошлый
        # раз закрыли из списка треков). Главный экран полностью скрывается,
        # показывается ТОЛЬКО Библиотека — экраны не накладываются.
        self.library_view.show_overview()      # Страница 0 — обзор
        self.root_stack.setCurrentIndex(1)     # показана только Библиотека
        self.library_view.overview_scroll.setFocus(Qt.FocusReason.OtherFocusReason)
        # Сетку карточек пересобираем после показа — под реальную ширину окна,
        # а не под устаревшую ширину скрытой страницы.
        QTimer.singleShot(0, self.library_view.refresh_overview)

    def close_library(self):
        self._daily_pending = None
        # Возвращаемся на главный экран: Библиотека полностью скрыта.
        self.root_stack.setCurrentIndex(0)
        self.refresh_playlist_combo()
        self.load_playlist_to_ui()
        self._refresh_search_star_states()

    # ------------------------------------------------------------------
    # Страница «Результаты поиска» (root_stack, индекс 2)
    # ------------------------------------------------------------------
    def open_search_page(self):
        """Полностью скрывает главный экран и показывает страницу поиска."""
        self.root_stack.setCurrentIndex(2)

    def close_search_page(self):
        shown = self.search_page.track_data()
        if shown and shown[0].get("daily") is not None:
            return self.open_library()
        self.root_stack.setCurrentIndex(0)

    def _refresh_search_star_states(self):
        """Пересчитать ★/+ на странице поиска (плейлист мог измениться)."""
        page = getattr(self, "search_page", None)
        if page is not None:
            page.refresh_star_states()

    def pick_playlist_cover(self, name):
        path, _selected = QFileDialog.getOpenFileName(
            self,
            tr("Обложка плейлиста «{}»", name),
            "",
            tr("Изображения (*.jpg *.jpeg *.png *.webp)"),
        )
        if not path:
            return
        covers = config.data.setdefault("playlist_covers", {})
        covers[name] = path
        config.save()
        self.library_view.refresh_overview()
        self.show_toast(tr("Обложка «{}» обновлена", name))

    def play_from_tracks_page(self, item):
        data = item.data(Qt.ItemDataRole.UserRole) or {}
        url = data.get("url")
        if not url:
            return
        # Запуск из Библиотеки: очередь «След./Пред.» больше не поиск.
        self._queue_request = None
        self._search_queue = list(self.library_view._tracks_data)
        self._search_queue_active = bool(self._search_queue)
        # Тот же трек уже грузится — не перезапускаем.
        if (self._pending and self._pending.get("url") == url
                and self.btn_play.mode() == "loading"):
            return
        # Повторный клик по играющему/паузящему треку — переключение паузы.
        if url == self._playing_url:
            try:
                state = self.player.get_state()
            except Exception:
                state = None
            if state in (vlc.State.Playing, vlc.State.Paused, vlc.State.Buffering):
                self.toggle_play()
                return
        self.play_url(url, data.get("title") or tr("Трек"),
                      source=data.get("source", "youtube"),
                      thumb_url=data.get("thumbnail", ""),
                      uploader=data.get("uploader", ""), provider_id=data.get("id", ""))
        for i in range(self.library_track_list.count()):
            it = self.library_track_list.item(i)
            d = it.data(Qt.ItemDataRole.UserRole) or {}
            d["playing"] = d.get("url") == url
            it.setData(Qt.ItemDataRole.UserRole, d)
        self.library_track_list.viewport().update()

    def on_library_unstar(self, data):
        self.toggle_star(data)

    def on_library_delete(self, data):
        mode = self.library_view._tracks_mode
        if mode != "starred":
            self._remove_from_playlist(mode, data["url"])
            return
        menu = QMenu(self)
        for name, rows in config.data["playlists"].items():
            if any(identity(t["url"]) == identity(data["url"]) for t in rows):
                menu.addAction(tr("Убрать из «{}»", name), lambda checked=False, n=name:
                               self._remove_from_playlist(n, data["url"]))
        if menu.isEmpty():
            self.show_toast(tr("Трека нет в плейлистах"))
        else:
            from PyQt6.QtGui import QCursor
            menu.exec(QCursor.pos())
        menu.deleteLater()
    def on_library_expand(self, data):
        data = data or {}
        url = data.get("url")
        if not url:
            return
        self.close_library()
        if url != self._playing_url:
            self._queue_request = None
            self._search_queue = list(self.library_view._tracks_data)
            self._search_queue_active = bool(self._search_queue)
            self.play_url(url, data.get("title") or tr("Трек"),
                          source=data.get("source", "youtube"),
                          thumb_url=data.get("thumbnail", ""),
                          uploader=data.get("uploader", ""), provider_id=data.get("id", ""))
        QTimer.singleShot(300, self._open_fullscreen_cover_view)

    def _open_fullscreen_cover_view(self):
        if not self.cover_view.has_pixmap() and self._pending:
            key = self._thumb_key(self._pending.get("url", ""))
            for cache in (self._thumbs, self._thumbs_small):
                pm = cache.get(key)
                if isinstance(pm, QPixmap) and not pm.isNull():
                    self.set_cover(pm)
                    break
        self.open_cover_fullscreen()

    def _refresh_tracks_page_if_visible(self):
        """Статус играющего трека в Библиотеке: обновляем подсветку строк
        НА МЕСТЕ, без пересборки QListWidget — скролл не сбрасывается."""
        lib = getattr(self, "library_view", None)
        if lib is not None and lib.isVisible() and lib.currentIndex() == 1:
            lib.update_playing_highlight()

    def add_track_by_link(self):
        if not self.btn_add_link.isEnabled():
            return
        url = self.link_input.text().strip()
        if not url:
            return
        if self._url_thread is not None:
            try:
                self._url_thread.requestInterruption()
            except Exception:
                pass
        self.btn_add_link.setEnabled(False)
        bind(self.btn_add_link, "…")
        thread = UrlInfoThread(url)
        thread.worker.info_ready.connect(
            self.on_url_info_ready, Qt.ConnectionType.QueuedConnection)
        thread.worker.info_error.connect(
            self.on_url_info_error, Qt.ConnectionType.QueuedConnection)
        self._url_thread = thread
        self._keep_thread(thread)

    def _reset_link_button(self):
        self.btn_add_link.setEnabled(True)
        bind(self.btn_add_link, tr("Добавить"))

    def on_url_info_ready(self, url, title, uploader):
        self._reset_link_button()
        self.link_input.clear()
        self.save_track_to_current_playlist(
            title, url, {"uploader": uploader, "source": detect_url_source(url)})
        video_id = yt_video_id(url)
        if video_id:
            self.request_thumbnails([video_id])

    def on_url_info_error(self, url, error):
        self._reset_link_button()
        self.link_input.clear()
        fallback = os.path.basename(url.rstrip('/')) or tr("Трек")
        self.save_track_to_current_playlist(
            fallback, url, {"source": detect_url_source(url)})
        self.show_toast(tr("Не удалось получить название, добавлено по ссылке"))

    # ------------------------------------------------------------------
    # Поиск (мульти-режим: YouTube + SoundCloud + VK, до 45 результатов)
    # ------------------------------------------------------------------
    def _on_search_text_changed(self, _text):
        if hasattr(self, "search_indicator") and self.search_indicator.state() == "empty":
            self.search_indicator.set_state("idle")

    def perform_search(self):
        query = self.search_input.text().strip()
        if not query:
            # Пустая строка — подгружаем музыку VK (vk.ru/audio)
            query = "https://vk.ru/audio"
            sources = ("vk",)
        else:
            sources = ALL_SOURCES
        self._last_search_query = query
        self._start_search(query, sources)

    def _start_search(self, query, sources):
        self._mix_generations = {k: v + 1 for k, v in self._mix_generations.items()}
        for thread in self._mix_threads.values():
            thread.requestInterruption()
        self._search_errors = []
        self._search_sources_done = 0
        self._search_in_progress = True
        self._search_generation += 1
        request_id = self._search_generation
        # Discard queued thumbnail batches for old search pages.
        self._thumb_batches = [b for b in self._thumb_batches if b[0] != "search"]
        self._active_thumbs = {v[0] if isinstance(v, tuple) else v
                               for _, batch in self._thumb_batches for v in batch}
        if self._thumb_thread is not None:
            if self._thumb_thread.target == "search":
                self._thumb_thread.requestInterruption()
            else:
                self._active_thumbs.update(v[0] if isinstance(v, tuple) else v
                                           for v in self._thumb_thread.items)
        self._active_search = (request_id, query, sources)

        if self._search_thread is not None:
            try:
                self._search_thread.requestInterruption()
            except Exception:
                pass
        if self._search_thumb_thread is not None:
            try:
                self._search_thumb_thread.requestInterruption()
            except Exception:
                pass

        bind(self.btn_search, tr("Поиск…"))
        self.btn_search.setEnabled(True)
        self.search_indicator.set_state("loading")
        # Любой поиск открывает отдельную страницу результатов
        # (root_stack, индекс 2) — главный экран полностью скрывается.
        self.search_page.start(query, self._search_page_title(query))
        self.open_search_page()
        self.current_search_results = []

        thread = MultiSearchThread(query, sources, request_id)
        thread.worker.partial.connect(self.on_search_partial, Qt.ConnectionType.QueuedConnection)
        thread.worker.search_finished.connect(
            self.on_search_finished, Qt.ConnectionType.QueuedConnection)
        thread.worker.search_error.connect(
            self.on_search_error, Qt.ConnectionType.QueuedConnection)
        self._search_thread = thread
        self._keep_thread(thread)

    def on_search_partial(self, request_id, src, results, error):
        if not self._active_search or request_id != self._active_search[0]:
            return
        self._search_sources_done += 1
        if error:
            self._search_errors.append(src)
            logging.getLogger("keyoko").warning("Источник недоступен: %s", src)
        if results:
            self.current_search_results.extend(results)
            self.current_search_results.sort(key=priority, reverse=True)
            self.search_page.populate(self.current_search_results)
            if self._search_queue_active and getattr(self, "_queue_request", None) == request_id:
                self._search_queue.extend(results)
            items = [yt_video_id(t["url"]) or (t["url"], t.get("thumbnail"))
                     for t in results]
            self.request_thumbnails(items, target="search")
        bind(self.search_page.count_label, tr("{} треков · площадок {}/{}", len(self.current_search_results), self._search_sources_done, len(self._active_search[2])))

    def on_search_finished(self, request_id, results):
        if not self._active_search or request_id != self._active_search[0]:
            return
        self._active_search = None
        self._search_in_progress = False
        bind(self.btn_search, tr("Найти"))
        self.btn_search.setEnabled(True)
        self.search_page.set_searching(False)
        errors = join_messages([tr("Недоступны: "), ", ".join(self._search_errors)], "") if self._search_errors else ""
        if not self.current_search_results:
            self.search_indicator.set_state("empty")
            self.search_page.show_empty(errors or tr("Ничего не найдено"))
        else:
            self.search_indicator.set_state("idle")
            if errors:
                self.show_toast(errors, 4000)
    def _add_placeholder(self, list_widget, text):
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, {"placeholder": True, "text": text})
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setSizeHint(QSize(80, 60))
        list_widget.addItem(item)

    def on_search_error(self, request_id, err_msg):
        active = self._active_search
        if not active or request_id != active[0]:
            return
        _rid, _query, _sources = active
        self._active_search = None
        self._search_in_progress = False
        bind(self.btn_search, tr("Найти"))
        self.btn_search.setEnabled(True)
        self.current_search_results = []
        self.search_indicator.set_state("empty")
        self.search_page.show_empty(tr("Ничего не найдено"))
        short_err = (str(err_msg or "").splitlines() or [""])[0][:80]
        if short_err:
            self.show_toast(tr("Ошибка поиска ({})", short_err))
        else:
            self.show_toast(tr("Ничего не найдено"))

    def _search_page_title(self, query):
        """Заголовок страницы поиска: текст запроса (VK-лента — фикс. текст)."""
        q = (query or "").strip()
        low = q.lower()
        if low.startswith("http"):
            return tr("VK Музыка · лента") if "vk" in low else q
        return f"«{q}»"

    def perform_search_from_page(self, query):
        """Поиск, запущенный прямо со страницы результатов: строка на главном
        экране остаётся синхронной, ответ приходит на ту же страницу."""
        query = (query or "").strip()
        if query:
            self.search_input.blockSignals(True)
            self.search_input.setText(query)
            self.search_input.blockSignals(False)
        self.perform_search()

    def play_from_search(self, data):
        """Клик по строке на странице поиска: запуск трека; повторный клик
        по играющему треку — пауза/снятие паузы."""
        data = data or {}
        url = data.get("url")
        if not url:
            return
        # Тот же трек уже грузится — не перезапускаем.
        if (self._pending and self._pending.get("url") == url
                and self.btn_play.mode() == "loading"):
            return
        if url == self._playing_url:
            try:
                state = self.player.get_state()
            except Exception:
                state = None
            if state in (vlc.State.Playing, vlc.State.Paused, vlc.State.Buffering):
                self.toggle_play()
                return
        self.last_search_item_data = data
        # Очередь воспроизведения = найденные треки: «Следующий/Предыдущий»
        # листают результаты поиска, а не старый плейлист.
        self._queue_request = None if data.get("daily") is not None else self._search_generation
        self._search_queue = self.search_page.track_data()
        self._search_queue_active = bool(self._search_queue)
        if data.get("daily") is not None:
            return self._play_daily_track(data)
        self.play_url(url, data.get("title") or tr("Трек"),
                      source=data.get("source", "youtube"),
                      thumb_url=data.get("thumbnail", ""),
                      uploader=data.get("uploader", ""), provider_id=data.get("id", ""))

    def on_search_expand(self, data):
        """⤢ — развернуть трек на главный экран (по аналогии с Библиотекой)."""
        data = data or {}
        url = data.get("url")
        if not url:
            return
        self.close_search_page()
        if url != self._playing_url:
            self.play_from_search(data)
        QTimer.singleShot(300, self._open_fullscreen_cover_view)

    def _search_thumb(self, url):
        """Миниатюра для строки на странице поиска (малый кэш обложек)."""
        if not url:
            return None
        return self._small_thumb_pixmap(self._thumb_key(url))

    # ------------------------------------------------------------------
    # «Моя волна» и авто-миксы
    # ------------------------------------------------------------------
    def record_history(self, title, url, uploader="", source="youtube"):
        """Пишем историю прослушиваний в конфиг — база для волны и миксов."""
        if not url:
            return
        self._clean_wave_buffers()
        self._played_urls.add(url)
        self._played_songs.add(song_key(dict(title=title, uploader=uploader)))
        history = config.data.setdefault("history", [])
        history[:] = [entry for entry in history if entry.get("url") != url]
        history.insert(0, {
            "title": title or tr("Без названия"),
            "url": url,
            "uploader": uploader or "",
            "source": source or "youtube",
            "ts": int(time.time()),
        })
        del history[200:]
        self._config_save_timer.start()

    def wave_profile(self):
        favorites = starred_tracks()[:100]
        entries = favorites * 2 + list(config.data.get("history") or [])[:150]
        entries = self.blocked.allowed(entries)
        profile = analyze_history(entries, limit=len(entries))
        profile.update(genre=config.data["wave_genre"], artist=config.data["wave_artist"])
        return profile

    def _wave_source(self):
        sources = config.data["wave_sources"]
        return sources[0] if len(sources) == 1 else "multi"

    def _update_filters_icon(self):
        self.btn_wave_filters.set_active(bool(config.data["wave_artist"] or config.data["wave_genre"]
                                              or len(config.data["wave_sources"]) < len(ALL_SOURCES)))

    def _wave_sources_label(self):
        return join_messages([_source_label(s) for s in config.data["wave_sources"]], " + ")

    def open_wave_filters(self):
        panel = QDialog(self)
        panel.setWindowTitle(tr("Фильтры волны"))
        layout = QVBoxLayout(panel)
        layout.setSpacing(10)
        layout.addWidget(QLabel(tr("Жанр / вайб")))
        genre = MenuCombo()
        for key, label in WAVE_GENRES.items():
            genre.addItem(tr(label), key)
        genre.setCurrentIndex(genre.findData(config.data["wave_genre"]))
        layout.addWidget(genre)
        layout.addWidget(QLabel(tr("Волна по исполнителю")))
        artist = QComboBox()
        artist.setEditable(True)
        artist.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        artist.addItems(self.wave_profile()["artists"])
        artist.lineEdit().setMaxLength(100)
        artist.lineEdit().setClearButtonEnabled(True)
        artist.lineEdit().setPlaceholderText(tr("Любой исполнитель"))
        artist.setEditText(config.data["wave_artist"])
        layout.addWidget(artist)
        layout.addWidget(QLabel(tr("Площадки для волны и миксов")))
        row = QHBoxLayout()
        checks = {}
        for src in ALL_SOURCES:
            box = QCheckBox(_source_label(src))
            box.setChecked(src in config.data["wave_sources"])
            checks[src] = box
            row.addWidget(box)
        layout.addLayout(row)
        done = QPushButton(tr("Готово"))
        done.setObjectName("Accent")
        done.clicked.connect(panel.accept)
        layout.addWidget(done)
        debounce = QTimer(panel)
        debounce.setSingleShot(True)

        def apply_filters():
            debounce.stop()
            sources = [src for src, box in checks.items() if box.isChecked()]
            for box in checks.values():
                box.setEnabled(len(sources) > 1 or not box.isChecked())
            updates = dict(wave_genre=genre.currentData(), wave_artist=artist.currentText().strip(),
                           wave_sources=sources)
            if all(config.data.get(k) == v for k, v in updates.items()):
                return
            changed = config.data["wave_sources"] != sources
            config.data.update(updates)
            self._update_filters_icon()
            if changed:
                self._reset_daily()
            self.on_wave_mood_changed(None)

        debounce.timeout.connect(apply_filters)
        artist.editTextChanged.connect(lambda: debounce.start(350))
        artist.activated.connect(apply_filters)
        genre.currentIndexChanged.connect(apply_filters)
        for box in checks.values():
            box.toggled.connect(apply_filters)
        apply_filters()
        panel.exec()
        apply_filters()
        panel.deleteLater()

    def _remember_wave_recent(self, url=None):
        recent = list(config.data.get("wave_recent") or [])
        if url:
            if url in recent:
                recent.remove(url)
            recent.append(url)
        if len(recent) > 150:
            recent = recent[-150:]
        config.data["wave_recent"] = recent
        self._wave_recent = set(recent)
        self._config_save_timer.start()

    def toggle_wave(self):
        if self._wave_active:
            self.stop_wave()
        else:
            self.start_wave()

    def start_wave(self):
        # Invalidate delayed retries and queued stream_ready signals before searching.
        self._cancel_preload()
        self.stop_playback()
        self._wave_generation += 1
        self._wave_retry_count = 0
        self._wave_stream_errors = 0
        self._wave_failed_source = None
        self._wave_request_id += 1
        self._wave_fetching = False
        self._wave_play_when_ready = False
        self._wave_history = []
        self._wave_history_pos = -1
        if self._wave_thread is not None:
            try:
                self._wave_thread.requestInterruption()
            except Exception:
                pass
        mood = self.wave_mood_combo.currentData() or "any"
        source = self._wave_source()
        config.data["wave_mood"] = mood
        config.save()
        profile = self.wave_profile()
        self._wave_queries = build_wave_queries(
            mood, profile, salt=int(time.time()), source=source)
        self._wave_query_index = 0
        self._wave_queue = []
        self._wave_active = True
        self._search_queue_active = False
        self.btn_wave.setChecked(True)
        bind(self.btn_wave, tr("Стоп"))
        src_label = self._wave_sources_label()
        bind(self.lbl_meta, tr("Волна · {} · {}", src_label, tr(MOODS[mood]['label'])), 'set_full_text')
        self.show_toast(tr("Моя волна ({}): {}", src_label, tr(MOODS[mood]['label'])))
        self._wave_fetch(play_when_ready=True)

    def stop_wave(self, notify=True):
        self._cancel_preload()
        self._wave_active = False
        if notify:
            self.stop_playback()
            bind(self.lbl_title, tr("Ничего не играет"), "set_full_text")
        self._wave_generation += 1
        self._wave_request_id += 1
        self._wave_fetching = False
        self._wave_play_when_ready = False
        self._wave_queue = []
        self._wave_history = []
        self._wave_history_pos = -1
        if self._wave_thread is not None:
            try:
                self._wave_thread.requestInterruption()
            except Exception:
                pass
        self.btn_wave.setChecked(False)
        bind(self.btn_wave, tr("Моя волна"))
        if notify:
            self.show_toast(tr("Волна остановлена"))

    def on_wave_mood_changed(self, _index):
        mood = self.wave_mood_combo.currentData() or "any"
        config.data["wave_mood"] = mood
        config.save()
        if self._wave_active:
            self._cancel_preload()
            self._wave_history.clear()
            self._wave_history_pos = -1
            if (self._pending or {}).get("from_wave") and not self._stream_has_played:
                self.stop_playback()
            source = self._wave_source()
            self._wave_generation += 1
            self._wave_failed_source = None
            self._wave_retry_count = 0
            self._wave_request_id += 1
            self._wave_fetching = False
            self._wave_play_when_ready = False
            self._wave_queue = []
            if self._wave_thread is not None:
                try:
                    self._wave_thread.requestInterruption()
                except Exception:
                    pass
            self._wave_queries = build_wave_queries(
                mood, self.wave_profile(), salt=int(time.time()), source=source)
            self._wave_query_index = 0
            if _index is not None:
                self.show_toast(tr("Настроение волны: {}", tr(MOODS[mood]['label'])))
            self._wave_fetch(play_when_ready=not self._pending)

    def _next_wave_queries(self, count=4):
        mood = config.data.get("wave_mood", "any")
        source = self._wave_source()
        if not self._wave_queries:
            self._wave_queries = build_wave_queries(
                mood, self.wave_profile(), salt=self._wave_query_index, source=source)
        total = len(self._wave_queries)
        picked = []
        for offset in range(min(count, total)):
            picked.append(self._wave_queries[(self._wave_query_index + offset) % total])
        self._wave_query_index = (self._wave_query_index + 1) % max(1, total)
        return picked

    def _wave_fetch(self, play_when_ready=False):
        if play_when_ready:
            self.btn_play.set_mode("loading")
            bind(self.lbl_title, tr("Подбираю треки для волны…"), "set_full_text")
            self.set_cover(None)
        if self._wave_fetching:
            self._wave_play_when_ready = self._wave_play_when_ready or play_when_ready
            return
        self._wave_fetching = True
        self._wave_play_when_ready = play_when_ready
        mood = config.data.get("wave_mood", "any")
        profile = self.wave_profile()
        queries = self._next_wave_queries(4)
        sources = config.data["wave_sources"]
        if self._wave_failed_source:
            # Try another enabled provider for one request only.
            sources = [s for s in sources if s != self._wave_failed_source] or sources
            self._wave_failed_source = None
        seeds = []
        if not profile["artist"] and not profile["genre"] and "youtube" in sources:
            seeds = wave_seeds(self.blocked.allowed(starred_tracks() + config.data["history"]), mood=mood)

        # A provider may return the playlist itself, including the seed song.
        # Apply the same exclusions before both fast_start and normal ranking.
        excluded = list(self._wave_queue)
        if not self._wave_history:
            excluded.extend(config.data["playlists"].get(config.data["current_playlist"], []))
        self._wave_request_id += 1
        thread = WaveThread(
            queries=queries,
            source=sources,
            mood=mood,
            seed_urls=seeds,
            recent_urls=self._wave_recent | self._played_urls | {t["url"] for t in excluded},
            excluded_songs=self._played_songs | {song_key(t) for t in excluded},
            preferred_artists=[clean_artist(profile["artist"]), *profile["artists"]]
                              if profile["artist"] else profile["artists"],
            fast_start=play_when_ready, blocked=self.blocked,
            request_id=self._wave_request_id,
        )
        thread.worker.first_ready.connect(self._on_first_wave_track, Qt.ConnectionType.QueuedConnection)
        thread.worker.wave_ready.connect(
            self._on_wave_results, Qt.ConnectionType.QueuedConnection)
        thread.worker.wave_error.connect(
            self._on_wave_error, Qt.ConnectionType.QueuedConnection)
        self._wave_thread = thread
        self._keep_thread(thread)

    def _on_first_wave_track(self, request_id, results):
        if request_id != self._wave_request_id or not self._wave_active or not self._wave_play_when_ready:
            return
        self._wave_play_when_ready = False
        self._wave_queue.extend(self.blocked.allowed(results))
        self.wave_next(auto=True)

    def _on_wave_results(self, request_id, results):
        if request_id != self._wave_request_id:
            return
        self._wave_fetching = False
        play_now = self._wave_play_when_ready
        self._wave_play_when_ready = False
        if not self._wave_active:
            return
        queued_urls = {t.get("url") for t in self._wave_queue if t.get("url")}
        songs = self._played_songs | {song_key(t) for t in self._wave_queue}
        fresh = []
        for track in self.blocked.allowed(results or []):
            key = song_key(track)
            if key in songs or track.get("url") in self._played_urls:
                continue
            songs.add(key)
            url = track.get("url")
            if not url or url in self._wave_recent or url in queued_urls:
                continue
            queued_urls.add(url)
            fresh.append(track)
        self._wave_queue.extend(fresh)
        if not play_now:
            self._preload_next()
        if fresh:
            self._wave_retry_count = 0
        if play_now:
            if self._wave_queue:
                self._wave_retry_count = 0
                self.wave_next(auto=True)
            else:
                self._retry_wave_fetch(play_when_ready=True)
        elif len(self._wave_queue) < 3:
            self._retry_wave_fetch(play_when_ready=False)

    def _retry_wave_fetch(self, play_when_ready):
        if not self._wave_active:
            return
        generation = self._wave_generation
        request_id = self._wave_request_id
        self._wave_retry_count += 1
        if self._wave_retry_count > 3:
            self._wave_retry_count = 0
            if play_when_ready:
                self.stop_wave(notify=False)
                self.stop_playback()
                bind(self.lbl_title, tr("Ничего не играет"), "set_full_text")
                self.btn_play.setEnabled(True)
                bind(self.lbl_meta, tr("Волна остановлена: не удалось подобрать треки"), 'set_full_text')
                self.show_toast(tr("Волна остановлена: не удалось загрузить новые треки"), 3500)
                return
            self.show_toast(tr("Волна: временно нет новых результатов, попробую позже"))
            QTimer.singleShot(12000, lambda: self._wave_fetch(play_when_ready)
                              if (self._wave_active and not self._wave_fetching
                                  and request_id == self._wave_request_id and generation == self._wave_generation) else None)
            return
        QTimer.singleShot(1200, lambda: self._wave_fetch(play_when_ready)
                          if (self._wave_active and not self._wave_fetching
                              and request_id == self._wave_request_id and generation == self._wave_generation) else None)

    def _on_wave_error(self, request_id, err):
        if request_id != self._wave_request_id:
            return
        self._wave_fetching = False
        play_now = self._wave_play_when_ready
        self._wave_play_when_ready = False
        if not self._wave_active:
            return
        if play_now:
            self.show_toast(tr("Волна: не удалось получить треки, пробую снова…"))
            self._retry_wave_fetch(play_when_ready=True)
        else:
            self.show_toast(tr("Волна: сеть недоступна, попробую позже"))
            self._retry_wave_fetch(play_when_ready=False)

    def _clean_wave_buffers(self):
        # Only completed downloads are registered. Never unlink a worker's open file.
        keep = {self._stream_direct_url, self._preloaded[1] if self._preloaded else None}
        for path in self._wave_files - keep:
            try:
                os.remove(path)
            except PermissionError:
                continue  # VLC may still be releasing the previous track.
            except FileNotFoundError:
                pass
            self._wave_files.discard(path)

    def _cancel_preload(self, keep_file=False):
        self._waiting_daily = None
        self._waiting_preload = False
        self._preload_id += 1
        if self._preload_thread:
            self._preload_thread.requestInterruption()
        self._preload_url = self._preloaded = None
        if not keep_file:
            self._clean_wave_buffers()

    def _preload_next(self):
        if self._shutdown_pending:
            return
        if self._wave_active and self._wave_queue:
            track = self._wave_queue[0]
        elif (self._pending or {}).get("daily") is not None and len(self._search_queue) > 1:
            track = self._search_queue[(self._search_queue_index() + 1) % len(self._search_queue)]
        else:
            return
        # Give the initial stream priority until it has been handed to VLC.
        if self._pending and not self._stream_direct_url:
            return
        if self.blocked.matches(track) or self._preload_url == track["url"]:
            return
        self._cancel_preload()
        self._preload_url = track["url"]
        thumb = track.get("thumbnail")
        if thumb:
            self.request_thumbnails([(self._thumb_key(self._preload_url), thumb)])
        thread = PreloadThread(track, self._preload_id, self._buffer_dir.name)
        thread.ready.connect(self._preload_ready, Qt.ConnectionType.QueuedConnection)
        thread.failed.connect(self._preload_failed, Qt.ConnectionType.QueuedConnection)
        self._preload_thread = thread
        self._keep_thread(thread)

    def _preload_ready(self, generation, direct, title, duration, thumb):
        if os.path.dirname(direct) == self._buffer_dir.name:
            self._wave_files.add(direct)
        if generation == self._preload_id and not self._shutdown_pending:
            if thumb and not self._preloaded:
                self.request_thumbnails([(self._thumb_key(self._preload_url), thumb)])
            self._preloaded = (time.monotonic(), direct, title, duration, thumb)
            if self._waiting_daily:
                self._play_daily_track(self._waiting_daily)
            elif self._waiting_preload:
                self._waiting_preload = False
                self.wave_next(auto=True)
        self._clean_wave_buffers()

    def _preload_failed(self, generation, error):
        if generation != self._preload_id or self._shutdown_pending:
            return
        if self._waiting_daily:
            track = self._waiting_daily
            self._cancel_preload()
            self._play_daily_track(track)
            return
        waiting = self._waiting_preload
        if self._wave_queue and self._wave_queue[0]["url"] == self._preload_url:
            self._wave_queue.pop(0)
        self._cancel_preload()
        if waiting:
            self.wave_next(auto=True)
        elif self._wave_queue:
            self._preload_next()
        elif self._wave_active and not self._wave_fetching:
            self._retry_wave_fetch(False)

    def _play_wave_track(self, track):
        url = track.get("url")
        if not url:
            return False
        mood = config.data.get("wave_mood", "any")
        track_source = track.get("source") or detect_url_source(url, "youtube")
        src_label = _source_label(track_source)
        bind(self.lbl_meta, tr("Волна · {} · {}", src_label, tr(MOODS[mood]['label'])), 'set_full_text')
        self.play_url(
            url,
            track.get("title") or tr("Трек"),
            source=track_source,
            thumb_url=track.get("thumbnail", ""),
            uploader=track.get("uploader", ""),
            from_wave=True, provider_id=track.get("id", ""), metadata=track,
        )
        return True

    def wave_next(self, auto=False):
        if not self._wave_active:
            return False
        if -1 <= self._wave_history_pos < len(self._wave_history) - 1:
            self._wave_history_pos += 1
            return self._play_wave_track(self._wave_history[self._wave_history_pos])
        if self._wave_failed_source:
            # The first result can fail before the rest of the batch arrives.
            for i, candidate in enumerate(self._wave_queue):
                if candidate.get("source") != self._wave_failed_source:
                    self._wave_queue.insert(0, self._wave_queue.pop(i))
                    self._wave_failed_source = None
                    break
            else:
                self._wave_queue.clear()
        while self._wave_queue:
            track = self._wave_queue[0]
            url = track.get("url")
            if not url or self.blocked.matches(track) or url in self._wave_recent or url in self._played_urls or song_key(track) in self._played_songs:
                self._wave_queue.pop(0)
                continue
            if url == self._preload_url and not self._preloaded:
                # Keep the head reserved. Repeated skips share the same resolver.
                if not self._waiting_preload:
                    self._waiting_preload = True
                    self.stop_playback()
                    self.btn_play.set_mode("loading")
                    bind(self.lbl_title, tr("Открываю трек…"), "set_full_text")
                return True
            self._wave_queue.pop(0)
            self._remember_wave_recent(url)
            self._wave_history.append(track)
            if len(self._wave_history) > 50:
                self._wave_history = self._wave_history[-50:]
            self._wave_history_pos = len(self._wave_history) - 1
            self._play_wave_track(track)
            if len(self._wave_queue) <= 3:
                self._wave_fetch(play_when_ready=False)
            return True
        if self._pending:
            self.stop_playback()
        self._wave_fetch(play_when_ready=True)
        return True

    def wave_prev(self):
        if not self._wave_active:
            return False
        if self._wave_history_pos > 0:
            self._wave_history_pos -= 1
            return self._play_wave_track(self._wave_history[self._wave_history_pos])
        try:
            if int(self.player.get_time() or 0) > 3000:
                self.player.set_time(0)
                self.lbl_time_now.setText("00:00")
                return True
        except Exception:
            pass
        self.show_toast(tr("Это первый трек в текущей волне"))
        return True

    # --- авто-миксы ---
    def _reset_daily(self):
        self._daily_id += 1
        if self._daily_thread:
            self._daily_thread.requestInterruption()
        self._daily_pending = self._daily_index = None
        self._daily_failed.clear()
        config.data["daily_mixes"] = {}
        self._daily_start.start(500)

    def _check_daily_date(self):
        if config.data["daily_mixes"].get("date") != time.strftime("%Y-%m-%d"):
            self._ensure_daily()

    def _daily_lists(self):
        cache = config.data["daily_mixes"]
        today = time.strftime("%Y-%m-%d")
        sources = config.data["wave_sources"]
        lists = cache.get("tracks")
        if (cache.get("date") != today or cache.get("sources") != sources
                or not isinstance(lists, list) or len(lists) != 3
                or any(not isinstance(rows, list) or any(
                    not isinstance(t, dict) or not t.get("url") or t.get("source") not in sources
                    for t in rows) for rows in lists)):
            self._reset_daily()
            lists = [[], [], []]
            config.data["daily_mixes"] = dict(date=today, sources=list(sources), tracks=lists)
        for rows in lists:
            rows[:] = self.blocked.allowed(rows)
        return lists

    def _ensure_daily(self):
        if self._shutdown_pending:
            return
        lists = self._daily_lists()
        for i, status in enumerate(self.library_view.daily_cards):
            text = tr("▶  {} треков", len(lists[i])) if lists[i] else (
                tr("Повторить") if i in self._daily_failed else tr("Собираю микс…"))
            bind(status, text)
        if self._daily_index is not None:
            return
        index = self._daily_pending
        if index is None:
            index = next((i for i in range(3) if not lists[i] and i not in self._daily_failed), None)
        if index is None:
            return
        self._daily_index = index
        profile = self.wave_profile()
        artists = profile["artists"]
        day = int(time.strftime("%Y%m%d"))
        anchor = artists[day % len(artists)] if artists else ""
        mood = "any"
        if index == 0:
            queries = build_wave_queries(profile={"artists": artists}, salt=day)
        elif index == 1:
            tag = next((w for w in profile["keywords"] if w not in anchor), "")
            queries = [f"{anchor} new releases".strip(), f"{tag} new music".strip(), *MOODS["any"]["tags"]]
        else:
            moods = [key for key, count in profile["moods"].items() if count] or MOOD_ORDER[1:]
            mood = moods[day % len(moods)]
            queries = [f"{anchor} {mood} music", *MOODS[mood]["tags"]]
        excluded = {t["url"] for rows in lists for t in rows}
        if index == 1:
            excluded.update(t.get("url") for t in starred_tracks() + config.data["history"])
        excluded_songs = {song_key(t) for rows in lists for t in rows}
        if index == 1:
            excluded_songs.update(song_key(t) for t in starred_tracks() + config.data["history"])
        self._daily_id += 1
        thread = WaveThread(queries, source=config.data["wave_sources"], mood=mood,
                            recent_urls=excluded, excluded_songs=excluded_songs,
                            preferred_artists=artists if index != 1 else [],
                            request_id=self._daily_id, blocked=self.blocked)
        thread.worker.wave_ready.connect(self._daily_ready, Qt.ConnectionType.QueuedConnection)
        thread.worker.wave_error.connect(self._daily_error, Qt.ConnectionType.QueuedConnection)
        self._daily_thread = thread
        self._keep_thread(thread)

    def _daily_error(self, request_id, message):
        self._daily_ready(request_id, [])

    def _daily_ready(self, request_id, tracks):
        if self._shutdown_pending or request_id != self._daily_id:
            return
        lists = self._daily_lists()
        if request_id != self._daily_id:
            return
        index = self._daily_index
        self._daily_index = None
        lists[index] = self.blocked.allowed(tracks)
        if lists[index]:
            config.save()
        else:
            self._daily_failed.add(index)
        if self._daily_pending == index:
            self._daily_pending = None
            if lists[index] and self.root_stack.currentIndex() == 1 and self.library_view.currentIndex() == 0:
                self.open_daily(index)
            elif not lists[index]:
                self.show_toast(tr("Не удалось собрать подборку"))
        self._ensure_daily()

    def open_daily(self, index):
        tracks = [dict(t, daily=index) for t in self._daily_lists()[index]]
        self._daily_pending = None
        if not tracks:
            self._daily_failed.discard(index)
            self._daily_pending = index
            self.show_toast(tr("Собираю микс…"))
            self._ensure_daily()
            return
        self._active_search = None
        self._search_in_progress = False
        if self._search_thread:
            self._search_thread.requestInterruption()
        self._mix_generations = {k: v + 1 for k, v in self._mix_generations.items()}
        bind(self.btn_search, tr("Найти"))
        self.btn_search.setEnabled(True)
        self.search_indicator.set_state("idle")
        self.search_page.set_query_text("")
        self.search_page.populate(tracks, title=tr("Микс дня №{}", index + 1))
        self.open_search_page()
        self.request_thumbnails([yt_video_id(t["url"]) or (t["url"], t.get("thumbnail")) for t in tracks], "search")

    def _skip_hidden_daily(self):
        url = (self._waiting_daily or self._pending)["url"]
        queue = self._search_queue
        pos = next((i for i, t in enumerate(queue) if t["url"] == url), 0)
        pos = len(self.blocked.allowed(queue[:pos]))
        if self._waiting_daily:
            self._cancel_preload()
        for rows in [queue, *self._daily_lists()]:
            rows[:] = [t for t in rows if t["url"] != url and not self.blocked.matches(t)]
        shown = self.search_page.track_data()
        if shown and shown[0].get("daily") is not None:
            self.search_page.populate([t for t in shown if t["url"] != url and not self.blocked.matches(t)])
        if self._preload_url and not any(t["url"] == self._preload_url for t in queue):
            self._cancel_preload()
        if queue:
            self._play_daily_track(queue[max(0, pos) % len(queue)])
        else:
            self._cancel_preload()
            self.stop_playback()
            self._search_queue_active = False

    def _play_daily_track(self, track):
        if self.blocked.matches(track):
            return
        if self._preload_url == track["url"] and not self._preloaded:
            self.stop_playback()
            self._waiting_daily = track
            self.btn_play.set_mode("loading")
            return
        self.play_url(track["url"], track["title"], source=track["source"],
                      thumb_url=track.get("thumbnail", ""), uploader=track.get("uploader", ""),
                      provider_id=track.get("id", ""), daily=track["daily"])

    def open_mixes_menu(self):
        menu = QMenu(self)
        src_label = self._wave_sources_label()
        bind(menu, tr("Авто-миксы по духу ({})", src_label), 'setToolTip')
        header = menu.addAction(tr("Авто-миксы по духу · {}", src_label))
        header.setEnabled(False)
        menu.addSeparator()
        for name, mood, _icon in MIX_SPECS:
            action = menu.addAction(tr(name))
            action.triggered.connect(
                lambda _checked=False, n=name, m=mood: self.build_mix(n, m))
        menu.addSeparator()
        all_action = menu.addAction(tr("Собрать все миксы"))
        all_action.triggered.connect(self.build_all_mixes)
        menu.exec(self.btn_mixes.mapToGlobal(
            QPoint(0, self.btn_mixes.height())))
        menu.deleteLater()
    def build_mix(self, name, mood, notify=True):
        if self._active_search:
            self._active_search = None
            self._search_in_progress = False
            bind(self.btn_search, tr("Найти"))
            self.search_indicator.set_state("idle")
            if self._search_thread is not None:
                self._search_thread.requestInterruption()
        prev = self._mix_threads.get(name)
        if prev is not None:
            try:
                prev.requestInterruption()
            except Exception:
                pass
        source = self._wave_source()
        queries = build_mix_queries(mood, self.wave_profile(), source=source)
        request_id = self._mix_generations.get(name, 0) + 1
        self._mix_generations[name] = request_id
        thread = MixThread(name, queries, request_id, source=config.data["wave_sources"], blocked=self.blocked)
        thread.worker.mix_ready.connect(
            self.on_mix_ready, Qt.ConnectionType.QueuedConnection)
        thread.worker.mix_failed.connect(
            self.on_mix_failed, Qt.ConnectionType.QueuedConnection)
        self._mix_threads[name] = thread
        self._keep_thread(thread)
        if notify:
            self.search_page.show_message(tr("Микс «{}»", tr(name)), tr("Собираю микс…"))
            self.open_search_page()
            self.show_toast(tr("Собираю «{}»…", tr(name)))

    def build_all_mixes(self):
        for name, mood, _icon in MIX_SPECS:
            self.build_mix(name, mood, notify=False)
        self.search_page.show_message(tr("Авто-миксы"), tr("Собираю все миксы по вайбу…"))
        self.open_search_page()
        self.show_toast(tr("Собираю все миксы по вайбу…"))

    def on_mix_ready(self, request_id, name, tracks):
        if request_id != self._mix_generations.get(name):
            return
        tracks = self.blocked.allowed(tracks)
        if not tracks:
            self.on_mix_failed(request_id, name, tr("пустая подборка"))
            return
        # A generated playlist retains its name after a language switch.
        previous = config.data.get("auto_mixes", {}).get(name)
        playlist_name = previous.get("playlist") if isinstance(previous, dict) else None
        if not playlist_name or playlist_name not in config.data["playlists"]:
            playlist_name = str(tr("Микс · {}", tr(name)))
        config.data["playlists"][playlist_name] = [
            {
                "title": track.get("title") or tr("Без названия"),
                "url": track.get("url"),
                "uploader": track.get("uploader", ""),
                "duration": track.get("duration", ""),
                "source": detect_url_source(
                    track.get("url"), track.get("source") or "youtube"),
            }
            for track in tracks if track.get("url")
        ]
        mixes = config.data.setdefault("auto_mixes", {})
        mixes[name] = {
            "playlist": playlist_name,
            "built_at": int(time.time()),
            "count": len(config.data["playlists"][playlist_name]),
        }
        config.save()
        self.refresh_playlist_combo()
        self.pl_combo.setCurrentText(playlist_name)
        self.show_toast(tr("«{}»: {} треков", tr(name), len(tracks)))
        # Готовый микс сразу показываем на странице результатов поиска.
        self.search_page.populate(tracks, title=tr("Микс «{}»", tr(name)),
                                  subtitle=tr("{} треков", len(tracks)))

    def on_mix_failed(self, request_id, name, error):
        if request_id != self._mix_generations.get(name):
            return
        self.search_page.show_empty(tr("Не удалось собрать микс. Проверьте подключение"))
        self.show_toast(f"«{tr(name)}»: {error}")

    # ------------------------------------------------------------------
    # Обложки
    # ------------------------------------------------------------------
    def request_thumbnails(self, items, target="cover"):
        if not items:
            return
        if self._shutdown_pending:
            return
        wants_full = target == "cover"
        keys = []
        missing = []
        for item in items:
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                key = str(item[0] or "").strip()
                img_url = str(item[1] or "").strip()
                if not key or not img_url:
                    continue
                keys.append(key)
                if wants_full:
                    if self._thumb_needs_full(key):
                        missing.append((key, img_url))
                elif self._thumb_needs_small(key):
                    missing.append((key, img_url))
            elif isinstance(item, str) and item.strip():
                key = item.strip()
                keys.append(key)
                if wants_full:
                    if self._thumb_needs_full(key):
                        missing.append(key)
                elif self._thumb_needs_small(key):
                    missing.append(key)

        if not keys:
            return
        if wants_full:
            self._full_thumb_keys.update(keys)
        missing = [v for v in missing if (v[0] if isinstance(v, tuple) else v)
                   not in self._active_thumbs]
        if not missing:
            return
        self._active_thumbs.update(v[0] if isinstance(v, tuple) else v for v in missing)
        if target == "cover":
            self._thumb_batches.insert(0, (target, missing))
        else:
            self._thumb_batches.append((target, missing))
        self._run_thumbnails()

    def _run_thumbnails(self):
        if self._shutdown_pending or not self._thumb_batches or self._thumb_thread is not None:
            return
        target, items = self._thumb_batches.pop(0)
        thread = ThumbnailThread(items)
        thread.target = target
        thread.thumb_ready.connect(self.on_thumb_ready, Qt.ConnectionType.QueuedConnection)
        thread.thumb_failed.connect(self.on_thumb_failed, Qt.ConnectionType.QueuedConnection)
        self._thumb_thread = thread
        self._keep_thread(thread)
        thread.finished.connect(self._run_thumbnails)

    def _cover_keys_for_track(self, url, title=""):
        """Все ключи, под которыми в кэше может лежать обложка трека:
        ID видео YouTube, ссылка, ID трека и очищенное название."""
        keys = []
        seen = set()

        def _add(key):
            if key and key not in seen:
                seen.add(key)
                keys.append(str(key))

        url = str(url or "")
        _add(yt_video_id(url))
        _add(url)
        for tid in track_ids_from(url, title):
            _add("scid:" + tid)
        tkey = track_title_key(title)
        if tkey and len(tkey) >= 2:
            _add("title:" + tkey)
        return keys

    def _update_cover_for_track(self, url, title="", thumb_url="",
                                source="youtube", local_path=""):
        """Гарантированная обложка центральной CoverView при запуске трека.

        1) полный размер в кэше self._thumbs или в thumb_cache/ (по URL,
           ID трека или ключу названия);
        2) малый кэш/диск — сразу показываем как временную вместо серой ноты;
        3) встроенная ID3/MP4-обложка локального файла на диске (без сети);
        4) если полной картинки нет — ставим её в приоритетную загрузку
           (ThumbnailThread/CoverSearch) и обновляем CoverView по сигналу.
        """
        keys = self._cover_keys_for_track(url, title)

        # 1) полный размер в памяти
        full = None
        with self._thumb_lock:
            for key in keys:
                pm = self._thumbs.get(key)
                if isinstance(pm, QPixmap) and not pm.isNull():
                    full = pm
                    break
        if full is not None:
            self.set_cover(full)
            return

        small = None
        # 2) малый кэш в памяти или файл thumb_cache/<ключ>.jpg
        with self._thumb_lock:
            for key in keys:
                pm = self._thumbs_small.get(key)
                if isinstance(pm, QPixmap) and not pm.isNull():
                    small = pm
                    break
        if small is None:
            for key in keys:
                path = self._thumb_cache_path(key)
                if os.path.exists(path):
                    pm = QPixmap(path)
                    if not pm.isNull():
                        small = pm
                        with self._thumb_lock:
                            self._thumbs_small[key] = pm
                        break
        # сохранённая рядом с треком картинка (thumbnail-путь в данных трека)
        if small is None and thumb_url:
            tpath = str(thumb_url).strip()
            if is_local_path(tpath) and os.path.exists(tpath):
                pm = QPixmap(tpath)
                if not pm.isNull():
                    small = pm
        if small is not None:
            # Показываем малую сразу — это лучше серой ноты; ниже всё равно
            # запросим полную версию в фоне.
            self.set_cover(small)

        # 3) встроенная обложка локального файла (ID3/MP4 теги, без сети)
        if small is None:
            self.set_cover(None)
        if local_path:
            if keys:
                self._full_thumb_keys.add(keys[0])
                self.request_cover_search([(keys[0], local_path, "local")], priority=True)
            return
        vid = yt_video_id(str(url or ""))
        if vid:
            self.request_thumbnails([vid], target="cover")
        elif thumb_url and not is_local_path(str(thumb_url)):
            key = str(url or "") or (keys[0] if keys else "")
            if key:
                self.request_thumbnails([(key, thumb_url)], target="cover")
        else:
            src = source or "soundcloud"
            ref = (title or "").strip() or str(url or "")
            key = keys[0] if keys else str(url or "")
            if key and ref:
                # Полный размер нужен немедленно — помечаем ключ и ищем
                # в приоритетном порядке (встроенная -> поиск по названию).
                self._full_thumb_keys.add(key)
                self.request_cover_search([(key, ref, src)], priority=True)

    def _thumb_key(self, url):
        return yt_video_id(url) or url

    def _thumb_cache_path(self, key):
        name = hashlib.sha1(str(key).encode("utf-8")).hexdigest() + ".jpg"
        return os.path.join(self._thumb_cache_dir, name)

    def _thumb_on_disk(self, key):
        return os.path.exists(self._thumb_cache_path(key))

    def _thumb_needs_full(self, key):
        """Полный размер нужен для поиска/обложки — только память, не диск."""
        return key not in self._thumbs and key not in self._failed_thumbs

    def _thumb_needs_small(self, key):
        """Миниатюра нужна, если её нет ни в памяти, ни на диске, ни в ошибках."""
        if key in self._thumbs_small or key in self._thumbs:
            return False
        if key in self._failed_thumbs:
            return False
        return not self._thumb_on_disk(key)

    def _scale_thumb(self, pixmap):
        """Один раз масштабирует картинку до квадратной миниатюры THUMB_SIZE."""
        if pixmap is None or pixmap.isNull():
            return QPixmap()
        if pixmap.width() == THUMB_SIZE and pixmap.height() == THUMB_SIZE:
            return pixmap
        scaled = pixmap.scaled(QSize(THUMB_SIZE, THUMB_SIZE),
                               Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                               Qt.TransformationMode.SmoothTransformation)
        x = max(0, (scaled.width() - THUMB_SIZE) // 2)
        y = max(0, (scaled.height() - THUMB_SIZE) // 2)
        return scaled.copy(x, y, THUMB_SIZE, THUMB_SIZE)

    def _save_thumb_to_disk(self, key, pixmap):
        try:
            return pixmap.save(self._thumb_cache_path(key), "JPG", 88)
        except Exception:
            return False

    def request_cover_search(self, items, priority=False):
        """Фоновый поиск обложек по названию для треков без прямой картинки.

        priority=True — обложка нужна прямо сейчас (запущен трек): не ждём
        идущего поиска и не даём уже сохранённой миниатюре скрыть полный
        размер, который нужен центральной CoverView.
        """
        if self._shutdown_pending:
            return
        if priority and self._thread_is_running(self._cover_search_thread):
            if all(item[0] in self._cover_search_seen for item in items):
                return
            self._cover_search_thread.requestInterruption()
            self._cover_search_seen.clear()
        elif self._thread_is_running(self._cover_search_thread):
            return
        pending = []
        for it in items or []:
            if not isinstance(it, (tuple, list)) or len(it) < 2:
                continue
            key = str(it[0] or "").strip()
            if not key or key in self._cover_search_seen:
                continue
            if key in self._thumbs:
                continue
            if not priority and (key in self._thumbs_small
                                 or self._thumb_on_disk(key)):
                continue
            title = str(it[1] or "").strip()
            source = str(it[2] or "soundcloud").strip()
            if title:
                pending.append((key, title, source))
        if not pending:
            return
        for key, _title, _source in pending:
            self._cover_search_seen.add(key)
        thread = CoverSearchThread(pending)
        thread.worker.cover_ready.connect(
            self.on_thumb_ready, Qt.ConnectionType.QueuedConnection)
        thread.worker.cover_failed.connect(self.on_thumb_failed, Qt.ConnectionType.QueuedConnection)
        self._cover_search_thread = thread
        self._keep_thread(thread)

    def _thumb_for_track(self, track):
        """QPixmap-миниатюра трека: память -> диск -> сохранённый thumbnail."""
        if not isinstance(track, dict):
            return None
        url = str(track.get("url") or "")
        if not url:
            return None
        return self._small_thumb_pixmap(self._thumb_key(url), track)

    def _small_thumb_pixmap(self, key, track=None):
        pixmap = self._thumbs_small.get(key)
        if isinstance(pixmap, QPixmap) and not pixmap.isNull():
            return pixmap
        path = self._thumb_cache_path(key)
        if os.path.exists(path):
            pixmap = QPixmap(path)
            if not pixmap.isNull():
                self._thumbs_small[key] = pixmap
                return pixmap
        if track is not None and is_local_path(str(track.get("url") or "")):
            thumb_path = str(track.get("thumbnail") or "").strip()
            if thumb_path and os.path.exists(thumb_path):
                pixmap = QPixmap(thumb_path)
                if not pixmap.isNull():
                    pixmap = self._scale_thumb(pixmap)
                    self._thumbs_small[key] = pixmap
                    return pixmap
        return None

    def _setup_thumb_lazy_loading(self):
        """Дебаунс-таймер прокрутки: обложки грузим только для видимых строк."""
        self._thumbs_scroll_timer = QTimer(self)
        self._thumbs_scroll_timer.setSingleShot(True)
        self._thumbs_scroll_timer.setInterval(80)
        self._thumbs_scroll_timer.timeout.connect(self._load_visible_thumbs)
        for widget in (self.track_list, getattr(self, "library_track_list", None)):
            if widget is not None:
                widget.verticalScrollBar().valueChanged.connect(
                    self._schedule_visible_thumbs)

    def _schedule_visible_thumbs(self, _value=None):
        self._thumbs_scroll_timer.start()

    def _load_visible_thumbs(self):
        for widget in (self.track_list, getattr(self, "library_track_list", None)):
            if widget is not None:
                self._request_visible_thumbs(widget)

    def _visible_row_range(self, widget):
        count = widget.count()
        if count == 0:
            return -1, -1
        first, last = 0, count - 1
        viewport = widget.viewport()
        rect = viewport.rect()
        if rect.height() > 6:
            top_index = widget.indexAt(QPoint(rect.center().x(), rect.top() + 2))
            bottom_index = widget.indexAt(QPoint(rect.center().x(), rect.bottom() - 2))
            if top_index.isValid():
                first = top_index.row()
            if bottom_index.isValid():
                last = bottom_index.row()
            else:
                row_h = widget.sizeHintForRow(0)
                if row_h <= 0:
                    row_h = 40
                last = min(count - 1, first + max(0, rect.height() // row_h) + 1)
        else:
            last = min(count - 1, first + 19)
        first = max(0, first - VISIBLE_MARGIN)
        last = min(count - 1, last + VISIBLE_MARGIN)
        return first, last

    def _request_visible_thumbs(self, widget):
        first, last = self._visible_row_range(widget)
        if first < 0:
            return
        items = []
        search_items = []
        for row in range(first, last + 1):
            item = widget.item(row)
            if item is None:
                continue
            data = item.data(Qt.ItemDataRole.UserRole)
            if not isinstance(data, dict):
                continue
            url = data.get("url", "")
            if not url:
                continue
            key = self._thumb_key(url)
            if key in self._thumbs or key in self._thumbs_small:
                continue
            if key in self._failed_thumbs:
                continue
            if self._thumb_on_disk(key):
                continue
            local = find_local_track(url=url, provider_id=data.get("id", ""))
            if local:
                search_items.append((key, local, "local"))
                continue
            video_id = yt_video_id(url)
            if video_id:
                items.append(video_id)
                continue
            thumb_url = str(data.get("thumbnail") or "").strip()
            if thumb_url:
                items.append((url, thumb_url))
            else:
                search_items.append((key, data.get("title", ""), data.get("source", "soundcloud")))
        if items:
            self.request_thumbnails(items, target="tracks")
        if search_items:
            self.request_cover_search(search_items)

    def _apply_cached_thumbs(self, key):
        self.profile.refresh_cover(key, self._thumbs_small.get(key))
        for art in self.search_page.avatars.get(key, []):
            art.setPixmap(self._thumbs_small.get(key))
        pixmap = self._thumbs_small.get(key)
        for widget in (self.track_list, self.library_track_list, self.search_page.result_list):
            for row in range(widget.count()):
                item = widget.item(row)
                data = item.data(Qt.ItemDataRole.UserRole)
                if not isinstance(data, dict) or self._thumb_key(data.get("url")) != key:
                    continue
                view = widget.itemWidget(item)
                if view is not None:
                    view.refresh_cover(pixmap)
                else:
                    data["thumb"] = pixmap
                    item.setData(Qt.ItemDataRole.UserRole, data)
    def on_thumb_ready(self, thumb_key, raw):
        self._active_thumbs.discard(thumb_key)
        if self._shutdown_pending:
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(raw):
            self.on_thumb_failed(thumb_key)
            return
        with self._thumb_lock:
            if thumb_key in self._full_thumb_keys:
                self._thumbs[thumb_key] = pixmap
            small = self._scale_thumb(pixmap)
            self._thumbs_small[thumb_key] = small
        self._save_thumb_to_disk(thumb_key, small)
        self._apply_cached_thumbs(thumb_key)

        if self._pending:
            p_url = self._pending.get("url", "")
            p_title = self._pending.get("title", "")
            if thumb_key in self._cover_keys_for_track(p_url, p_title):
                self.set_cover(pixmap)

    def on_thumb_failed(self, thumb_key):
        self._active_thumbs.discard(thumb_key)
        self._failed_thumbs.add(thumb_key)

    def set_cover(self, pixmap):
        self._cover_pixmap = pixmap
        self.cover_view.set_pixmap(pixmap)

    def _set_now_playing_bar(self, text):
        """Надпись «Исполнитель — Название» над ползунком прогресса.

        Показывает полный заголовок играющего трека, даже когда пользователь
        сидит в «Библиотеке» или «Поиске» и не разворачивает главный экран.
        Пустая строка прячет надпись — когда ничего не играет.
        """
        # Технические ID в скобках в конце названия не показываем.
        text = clean_track_title((text or "").strip())
        bar = getattr(self, "lbl_now_playing", None)
        if bar is None:
            return
        if text:
            bind(bar, text, 'set_full_text')
            bar.setVisible(self.root_stack.currentIndex() != 0)
        else:
            bind(bar, "", 'set_full_text')
            bar.hide()

    def _lyrics_position(self):
        if self._resume_at:
            return self._resume_at
        return self.player.lyrics_time(self.seek_slider.maximum())

    def _lyrics_current_track(self):
        """(название, исполнитель) текущего трека для поиска текста."""
        pending = self._pending or {}
        title = clean_track_title(pending.get("title") or "")
        artist = str(pending.get("uploader") or "").strip()
        return title, artist

    def _lyrics_on_track_change(self, *, cache_only=False):
        """Обновить текст в открытой панели при смене трека."""
        panel = getattr(self, "lyrics_panel", None)
        if panel is not None and panel.isVisible():
            title, artist = self._lyrics_current_track()
            if title:
                panel.search(title, artist, (self._pending or {}).get("url", ""),
                             cache_only=cache_only)

    def _set_lyrics_active(self, active):
        self.btn_lyrics.set_active(active)
        self.lyrics_link.setChecked(active)

    def toggle_lyrics(self):
        """Кнопка «Текст»: показать/скрыть панель текста песни."""
        panel = getattr(self, "lyrics_panel", None)
        if panel is None:
            return
        if panel.isVisible():
            panel.cancel()
            panel.hide()
            self._set_lyrics_active(False)
            return
        title, artist = self._lyrics_current_track()
        if not title:
            self._set_lyrics_active(False)
            self.show_toast(tr("Сначала включите трек"))
            return
        self.root_stack.setCurrentIndex(0)  # колонка текста — на главном экране
        panel.search(title, artist, (self._pending or {}).get("url", ""))
        self._set_lyrics_active(True)

    def _lyrics_seek(self, position_ms):
        """Перемотка трека по клику на строку текста (.lrc)."""
        ms = max(0, int(position_ms))
        if self.seek_slider.maximum() > 0:
            self.on_seek_from_user(ms)
            return
        try:
            self.player.set_time(ms)
        except Exception:
            pass

    def open_cover_fullscreen(self):
        if not self.cover_view.has_pixmap():
            self.show_toast(tr("Обложка ещё не загружена"))
            return
        title = self._pending.get("title") if self._pending else ""
        self._cover_viewer = CoverViewer(self._cover_pixmap, title or "")
        self._cover_viewer.showFullScreen()

    # ------------------------------------------------------------------
    # Воспроизведение
    # ------------------------------------------------------------------
    def open_profile(self, track, album=False):
        if track and artist_name(track.get("uploader")):
            self.profile.open(track, album)

    def _display_metadata(self, local):
        name = artist_name(self._pending.get("uploader"))
        album = self._pending.get("album", "")
        self.lbl_album.set_full_text(album)
        self.lbl_album.setVisible(bool(album) and self.root_stack.currentIndex() == 0)
        parts = [name] if name else []
        parts.append(_source_label("local" if local else self._pending.get("source")))
        if self._wave_active:
            parts.append(tr(MOODS[config.data.get("wave_mood", "any")]["label"]))
        bind(self.lbl_meta, join_messages(parts), 'set_full_text')
        if name:
            link_label(self.lbl_meta, lambda: self.open_profile(self._pending))
        else:
            self.lbl_meta.unsetCursor()
            self.lbl_meta.setStyleSheet("")

    def _stream_tags(self, generation, info):
        if generation == self._stream_generation and self._pending:
            self._pending.update(details(info))
            if info.get("artist"):
                self._pending["uploader"] = info["artist"]
            if self._stream_direct_url:
                self._display_metadata(is_local_path(self._stream_direct_url))

    def play_url(self, url, title, source="youtube", thumb_url="", uploader="",
                 *, from_wave=False, retry=0, resume=0, paused=False, online_only=False,
                 provider_id="", daily=None, metadata=None):
        if not url or self._shutdown_pending:
            return
        if self._wave_active and not from_wave:
            self.stop_wave(notify=False)
        if not from_wave and self._preload_url and (daily is None or url != self._preload_url):
            self._cancel_preload()
        self._waiting_preload = False
        self._stream_generation += 1
        request_id = self._stream_generation
        if self._stream_thread is not None:
            self._stream_thread.requestInterruption()
        self.player.reset(request_id)
        source = detect_url_source(url, source)
        self._stream_retries = retry
        self._resume_at = self._last_position = max(0, resume)
        self._resume_paused = paused
        tags = details(metadata or {}) or next((details(t) for t in [*self._search_queue, self._pending or {},
                    *config.data["playlists"].get(config.data["current_playlist"], []),
                    *config.data["favorites"]] if t.get("url") == url and t.get("album")), {})
        self.lbl_meta.unsetCursor()
        self.lbl_meta.setStyleSheet("")
        self.lbl_meta.mousePressEvent = lambda event: event.ignore()
        self.lbl_album.set_full_text("")
        self.lbl_album.hide()
        self._pending = dict(url=url, original_title=title, daily=daily, title=title or tr("Трек"), source=source, request_id=request_id,
                             thumb_url=thumb_url or "", uploader=uploader or "", from_wave=from_wave,
                             provider_id=provider_id, **tags)
        self._stream_direct_url = None
        self._stream_has_played = False
        self._end_handled = True
        self.track_list.itemDelegate().set_playing(False)
        self._playing_url = url
        self._refresh_ratings()
        self.track_list.viewport().update()
        cached = self._preloaded if (from_wave or daily is not None) and not retry and url == self._preload_url else None
        if url == self._preload_url:
            self._cancel_preload(keep_file=bool(cached))
        if cached and time.monotonic() - cached[0] > 600 and not is_local_path(cached[1]):
            cached = None
        if not cached:
            thread = StreamThread(url, title, request_id, provider_id, online_only)
            thread.worker.folder = self._buffer_dir.name
            thread.worker.artist = uploader
            thread.worker.retry = 0 if online_only and retry == 1 else retry
            thread.worker.tags_ready.connect(self._stream_tags, Qt.ConnectionType.QueuedConnection)
            thread.worker.stream_ready.connect(self.on_stream_ready, Qt.ConnectionType.QueuedConnection)
            thread.worker.duration_ready.connect(self._on_local_duration, Qt.ConnectionType.QueuedConnection)
            thread.worker.stream_error.connect(self.on_stream_error, Qt.ConnectionType.QueuedConnection)
            self._stream_thread = thread
            self._keep_thread(thread)

        self.btn_play.setEnabled(True)
        self.btn_play.set_mode("loading")
        bind(self.lbl_title, clean_track_title(title) or tr("Загрузка…"), 'set_full_text')
        bind(self.lbl_meta, tr("Повторное подключение…") if retry else tr("Открываю трек…"), 'set_full_text')
        self._set_now_playing_bar(title or "")
        self.search_page.refresh_playing()
        for card in self.profile.cards:
            card.refresh_playing(url)
        self.lbl_time_now.setText(fmt_time(self._resume_at))
        self.lbl_time_total.setText("--:--")
        self.seek_slider.setRange(0, 0)
        # До ответа используем только миниатюру из памяти. Диск и полная
        # обложка подождут до передачи потока аудиодвижку.
        key = self._thumb_key(url)
        self.set_cover(self._thumbs.get(key) or self._thumbs_small.get(key))

        if cached:
            self.on_stream_ready(request_id, *cached[1:])

    def _on_local_duration(self, request_id, seconds):
        if self._pending and request_id == self._stream_generation:
            self._pending["duration_sec"] = seconds

    def on_stream_ready(self, request_id, direct_url, real_title, duration_sec=0, thumb_url=""):
        if os.path.dirname(direct_url) == self._buffer_dir.name:
            self._wave_files.add(direct_url)
        if self._pending is None or request_id != self._stream_generation:
            return
        # Some providers return the artist and title only at stream resolution.
        pending = self._pending
        if (pending.get("from_wave") or pending.get("daily") is not None) and self.blocked.matches(
                dict(pending, title=real_title or pending["title"])):
            if pending.get("from_wave"):
                if 0 <= self._wave_history_pos < len(self._wave_history):
                    self._wave_history.pop(self._wave_history_pos)
                    self._wave_history_pos -= 1
                self.wave_next()
            else:
                self._skip_hidden_daily()
            return
        if self._pending.get("from_wave") and duration_sec > WAVE_MAX_DURATION:
            self._handle_wave_track_failure(tr("Трек слишком длинный"))
            return
        if self._pending.get("from_wave") and 0 < duration_sec < WAVE_MIN_DURATION:
            self._handle_wave_track_failure(tr("Трек слишком короткий"))
            return
        if (self._pending.get("source") == "vk" and direct_url.startswith(("https://", "http://"))
                and ".m3u8" in direct_url):
            from network_engine import _VK_WEB_UA
            self.player.open(direct_url, (":http-user-agent=" + _VK_WEB_UA,
                                          ":http-referrer=https://vk.com/", ":network-caching=650"))
        else:
            self.player.open(direct_url)
        buffered = os.path.dirname(direct_url) == self._buffer_dir.name
        local = is_local_path(direct_url) and not buffered
        self._lyrics_on_track_change(cache_only=local)
        self._stream_direct_url = direct_url
        self._clean_wave_buffers()
        if self._pending.get("from_wave") or self._pending.get("daily") is not None:
            self._preload_next()
        self._last_progress = time.monotonic()
        self._stream_started_at = time.monotonic()
        self._stream_has_played = False

        self.btn_play.set_mode("pause")
        self.btn_play.setEnabled(True)
        self._end_handled = False

        if self._pending:
            self._pending["title"] = real_title or self._pending.get("title")
            self._playing_url = self._pending.get("url")
            self._pending["duration_sec"] = max(0, int(duration_sec or 0))
            self._display_metadata(local)

        if duration_sec > 0:
            total_ms = int(round(duration_sec * 1000))
            self.seek_slider.setRange(0, total_ms)
            self.lbl_time_total.setText(fmt_time(total_ms))

        bind(self.lbl_title, clean_track_title(real_title) or tr("Трек"), 'set_full_text')
        pending = self._pending or {}
        shown_title = (real_title or pending.get("title") or tr("Трек")).strip()
        shown_uploader = artist_name(pending.get("uploader"))
        self._set_now_playing_bar(
            f"{shown_uploader} — {shown_title}" if shown_uploader else shown_title)
        self._refresh_ratings()
        self._refresh_playing()
        self._refresh_tracks_page_if_visible()

        playing_url = self._playing_url or ""
        local_path = direct_url if local else ""
        resolved_thumb = thumb_url or pending.get("thumb_url") or ""
        self._update_cover_for_track(
            playing_url, shown_title, resolved_thumb,
            pending.get("source", "youtube"), local_path)

    def _refresh_playing(self):
        self.track_list.viewport().update()
        self.search_page.refresh_playing()
        self.restore_playing_row()

    def _handle_wave_track_failure(self, reason=""):
        if not self._wave_active:
            return
        failed_url = self._pending.get("url") if self._pending else None
        if (failed_url and self._wave_history
                and self._wave_history_pos == len(self._wave_history) - 1
                and self._wave_history[-1].get("url") == failed_url):
            self._wave_history.pop()
            self._wave_history_pos = len(self._wave_history) - 1
        low = (reason or "").lower()
        is_global_block = ("not a bot" in low
                           or "sign in to confirm" in low
                           or "не бот" in low
                           or "cookies" in low)
        self._wave_stream_errors += 1
        max_errors = 5
        if len(config.data["wave_sources"]) > 1:
            self._wave_failed_source = (self._pending or {}).get("source")
            is_global_block = False
        if is_global_block or self._wave_stream_errors >= max_errors:
            self.stop_wave(notify=False)
            self.stop_playback()
            bind(self.lbl_title, tr("Ничего не играет"), "set_full_text")
            self.btn_play.setEnabled(True)
            if is_global_block:
                bind(self.lbl_meta, tr("YouTube требует cookies / вход (проверка «не бот»)"), 'set_full_text')
                self.show_toast(tr("YouTube заблокировал поток (нужен cookies.txt или другой VPN/прокси)"), 4500)
            else:
                bind(self.lbl_meta, tr("Волна остановлена: не удалось загрузить треки"), 'set_full_text')
                self.show_toast(tr("Волна остановлена: не удалось извлечь аудиопоток"), 3500)
            return

        bind(self.lbl_meta, tr("Трек недоступен, подбираю следующий…"), 'set_full_text')
        if self._wave_stream_errors == 1:
            self.show_toast(tr("Трек недоступен, переключаю на следующий…"))
        self.wave_next(auto=True)

    def on_stream_error(self, request_id, err):
        if self._pending is None or request_id != self._stream_generation:
            return
        track = self._pending
        if (track.get("source") != "vk" and self._wave_active and track.get("from_wave") and not self._stream_has_played
                and not self._last_position and not is_local_path(self._stream_direct_url)):
            # Skip an unplayable recommendation. Keep retries for interrupted
            # playback and for a local copy that can be reopened online.
            self._handle_wave_track_failure(str(err))
            return
        if not is_local_path(track["url"]) and self._stream_retries < 2:
            force_online = bool(self._stream_direct_url and is_local_path(self._stream_direct_url)
                                and os.path.dirname(self._stream_direct_url) != self._buffer_dir.name)
            self._stream_generation += 1
            gen = self._stream_generation
            self.player.reset(gen)
            self._stream_direct_url = None
            self._end_handled = True
            self.btn_play.set_mode("loading")
            bind(self.lbl_meta, tr("Нет ответа. Повторяю подключение…"), 'set_full_text')
            def retry():
                if gen == self._stream_generation and not self._shutdown_pending:
                    self.play_url(track["url"], track["title"], track["source"],
                                  track["thumb_url"], track["uploader"],
                                  from_wave=track["from_wave"], retry=self._stream_retries+1,
                                  resume=self._last_position, paused=self._resume_paused,
                                  online_only=force_online, daily=track.get("daily"), provider_id=track.get("provider_id", ""))
            QTimer.singleShot(750*(1+self._stream_retries), retry)
            return
        if self._wave_active:
            self._stream_direct_url = None
            self._handle_wave_track_failure(str(err))
            return
        self.stop_playback()
        self._retry_track = track
        bind(self.lbl_meta, tr("Не удалось открыть трек. Нажмите ▶ для повтора"), 'set_full_text')
        self.show_toast(tr("Файл недоступен") if is_local_path(track["url"]) else
                        tr("Не удалось подключиться к площадке"), 4000)

    def _play_pressed_row(self, row):
        item = self.track_list.item(row)
        if item is None:
            return
        url = (item.data(Qt.ItemDataRole.UserRole) or {}).get("url")
        if url == self._playing_url and self.btn_play.mode() == "loading":
            return
        self.play_selected(item)

    def play_selected(self, item):
        data = item.data(Qt.ItemDataRole.UserRole) or {}
        url = data.get("url")
        if not url:
            return
        # Запуск из плейлиста на главном экране: очередь поиска не активна.
        self._search_queue_active = False
        self.track_list.setCurrentItem(item)
        self.play_url(url, data.get("title") or tr("Трек"),
                      source=detect_url_source(url, data.get("source", "youtube")),
                      thumb_url=data.get("thumbnail", ""),
                      uploader=data.get("uploader", ""), provider_id=data.get("id", ""))

    def toggle_play(self):
        # During Wave lookup only its Stop button cancels the request. Media keys
        # and Play must never fall through to the selected playlist row.
        if self._waiting_daily or (self._wave_active and (not self._pending or self.btn_play.mode() == "loading")):
            return
        if self.btn_play.mode() == "loading":
            self.stop_playback()
            return

        state = None
        try:
            state = self.player.get_state()
        except Exception:
            pass

        if self._wave_active and state not in (vlc.State.Playing, vlc.State.Paused, vlc.State.Buffering):
            if state == vlc.State.Ended:
                self.wave_next()
            return

        if getattr(self, "_retry_track", None) and not self._pending:
            t, self._retry_track = self._retry_track, None
            self.play_url(t["url"], t["title"], t["source"], t["thumb_url"], t["uploader"],
                          provider_id=t.get("provider_id", ""), daily=t.get("daily"))
            return
        if self.player.is_playing():
            self.player.pause()
            self.btn_play.set_mode("play")
            return

        if state in (vlc.State.Paused, vlc.State.Playing, vlc.State.Buffering):
            self.player.play()
            self.btn_play.set_mode("pause")
            return

        if state == vlc.State.Ended and self._pending:
            self.play_url(
                self._pending.get("url", ""),
                self._pending.get("title", ""),
                source=self._pending.get("source", "youtube"),
                thumb_url=self._pending.get("thumb_url", ""),
                uploader=self._pending.get("uploader", ""),
                provider_id=self._pending.get("provider_id", ""), daily=self._pending.get("daily"),
            )
            return

        row = self.track_list.currentRow()
        if row < 0:
            row = 0
        if self.track_list.count() > 0:
            self.play_selected(self.track_list.item(row))

    def play_next_index(self, step, auto=False):
        count = self.track_list.count()
        if count == 0:
            return False
        current = next((i for i in range(count) if
                        (self.track_list.item(i).data(Qt.ItemDataRole.UserRole) or {}).get("url")
                        == self._playing_url), self.track_list.currentRow())

        if self._shuffle and count > 1:
            target = random.randrange(count)
            if target == current:
                target = (target + 1) % count
            item = self.track_list.item(target)
            if item is None:
                return False
            self.track_list.setCurrentRow(target)
            self.play_selected(item)
            return True

        if current < 0:
            target = 0 if step > 0 else count - 1
        else:
            target = current + step
        if target < 0:
            if self._repeat_mode == "all":
                target = count - 1
            elif auto:
                self.stop_playback()
                return False
            else:
                target = count - 1
        if target >= count:
            if self._repeat_mode == "all":
                target = 0
            elif auto:
                self.stop_playback()
                return False
            else:
                target = 0
        item = self.track_list.item(target)
        if item is None:
            return False
        self.track_list.setCurrentRow(target)
        self.play_selected(item)
        return True

    def next_track(self, auto=False):
        if self._waiting_daily:
            return True
        if self._wave_active:
            return self.wave_next(auto=auto)
        if self._search_queue_active and self._search_queue:
            if auto and self._repeat_mode == "one":
                idx = self._search_queue_index()
                if 0 <= idx < len(self._search_queue):
                    track = self._search_queue[idx]
                    self.play_url(track.get("url") or "",
                                  track.get("title") or tr("Трек"),
                                  source=track.get("source", "youtube"),
                                  thumb_url=track.get("thumbnail", ""),
                                  uploader=track.get("uploader", ""), provider_id=track.get("id", ""), daily=track.get("daily"))
                    return True
            return self._play_next_search(1, auto=auto)
        if auto and self._repeat_mode == "one":
            row = self.track_list.currentRow()
            if 0 <= row < self.track_list.count():
                self.play_selected(self.track_list.item(row))
                return True
        return self.play_next_index(1, auto=auto)

    def prev_track(self):
        if self._wave_active:
            return self.wave_prev()
        if self._search_queue_active and self._search_queue:
            return self._play_next_search(-1, auto=False)
        return self.play_next_index(-1, auto=False)

    def _search_queue_index(self):
        """Индекс играющего трека в очереди результатов поиска (-1 если нет)."""
        if not self._search_queue:
            return -1
        url = self._playing_url or (self._pending or {}).get("url") or ""
        for i, track in enumerate(self._search_queue):
            if isinstance(track, dict) and track.get("url") == url:
                return i
        return -1

    def _play_next_search(self, step, auto=False):
        """«Следующий/Предыдущий» по очереди результатов поиска."""
        count = len(self._search_queue)
        if count == 0:
            return False
        current = self._search_queue_index()
        if current < 0:
            # Играет уже не трек из очереди поиска — возвращаемся к плейлисту.
            self._search_queue_active = False
            return False
        if self._shuffle and count > 1:
            target = random.randrange(count)
            if target == current:
                target = (target + 1) % count
        else:
            target = current + step
            if target < 0:
                if auto and self._repeat_mode != "all":
                    self.stop_playback()
                    return False
                target = count - 1
            if target >= count:
                if auto and self._repeat_mode != "all":
                    self.stop_playback()
                    return False
                target = 0
        track = self._search_queue[target]
        if track.get("daily") is not None:
            self._play_daily_track(track)
            return True
        url = str(track.get("url") or "")
        if not url:
            return False
        self.play_url(url, track.get("title") or tr("Трек"),
                      source=track.get("source", "youtube"),
                      thumb_url=track.get("thumbnail", ""), uploader=track.get("uploader", ""),
                      provider_id=track.get("id", ""))
        return True

    def toggle_shuffle(self):
        self._shuffle = not self._shuffle
        self.btn_shuffle.set_active(self._shuffle)
        self.show_toast(tr("Перемешивание включено") if self._shuffle else tr("Перемешивание выключено"))

    def cycle_repeat(self):
        modes = ("off", "all", "one")
        labels = {"off": tr("Повтор: выкл"), "all": tr("Повтор: весь список"), "one": tr("Повтор: один трек")}
        idx = modes.index(self._repeat_mode)
        self._repeat_mode = modes[(idx + 1) % len(modes)]
        self.btn_repeat.set_active(self._repeat_mode != "off")
        self.btn_repeat.set_mode("repeat1" if self._repeat_mode == "one" else "repeat")
        bind(self.btn_repeat, labels[self._repeat_mode], 'setToolTip')
        self.show_toast(labels[self._repeat_mode])

    def stop_playback(self):
        self._stream_generation += 1
        if self._stream_thread is not None:
            try:
                self._stream_thread.requestInterruption()
            except Exception:
                pass
        self._pending = None
        self._stream_direct_url = None
        self._stream_started_at = 0.0
        self._stream_has_played = False
        self._end_handled = False
        self.player.reset(self._stream_generation)
        self.track_list.itemDelegate().set_playing(False)
        self._playing_url = None
        self._refresh_ratings()
        self._retry_track = None
        self._refresh_playing()
        self._refresh_tracks_page_if_visible()
        self.lyrics_panel.cancel()
        self.lyrics_panel.hide()
        self._set_lyrics_active(False)
        self.btn_play.set_mode("play")
        self.lbl_time_now.setText("00:00")
        self.lbl_time_total.setText("--:--")
        self.seek_slider.setRange(0, 0)
        bind(self.lbl_meta, tr("Воспроизведение остановлено"), 'set_full_text')
        self._set_now_playing_bar("")

    def set_volume(self, value):
        try:
            self.player.audio_set_volume(int(value))
        except Exception:
            pass
        config.data["volume"] = int(value)
        timer = getattr(self, "_config_save_timer", None)
        if timer is not None:
            timer.start()

    def change_volume(self, delta):
        value = max(0, min(100, self.vol_slider.value() + delta))
        self.vol_slider.setValue(value)

    def on_seek_from_user(self, value):
        max_val = self.seek_slider.maximum()
        if max_val <= 0:
            return
        ratio = max(0.0, min(1.0, float(value) / float(max_val)))
        try:
            # ratio-перемотка надёжнее set_time для файлов без явной длительности.
            self.player.set_position(ratio)
        except Exception:
            pass
        self.lbl_time_now.setText(fmt_time(value))

    def on_player_tick(self):
        if self._shutdown_pending or not self._stream_direct_url or self._pending is None:
            self.track_list.itemDelegate().set_playing(False)
            return
        state = self.player.get_state()
        self.track_list.itemDelegate().set_playing(state == vlc.State.Playing)
        now = time.monotonic()
        pos = self.player.get_time()
        if state == vlc.State.Playing:
            if self._resume_at:
                self.player.set_time(self._resume_at)
                self._resume_at = 0
                return
            if self._resume_paused:
                self.player.pause()
                self._resume_paused = False
            if pos > 0 and pos != self._last_position:
                self._last_position = pos
                self._last_progress = now
                if not self._stream_has_played:
                    self._stream_has_played = True
                    self._wave_stream_errors = 0
                    t = self._pending
                    self.record_history(t["title"], t["url"], t["uploader"], t["source"])
        elif state == vlc.State.Paused:
            self._last_progress = now
        if state == vlc.State.Ended:
            if self._end_handled:
                return
            self._end_handled = True
            duration = self._pending.get("duration_sec", 0)*1000
            if (not self._stream_has_played and (duration > 2000 or self._pending.get("source") == "vk") or
                    duration > 10000 and self._last_position + 6500 < duration
                    and not is_local_path(self._stream_direct_url)):
                self.on_stream_error(self._stream_generation, tr("Поток прерван"))
            elif not self.next_track(auto=True):
                bind(self.lbl_meta, tr("Плейлист закончился"), 'set_full_text')
            return
        if state == vlc.State.Error or now - self._last_progress > 14:
            self.on_stream_error(self._stream_generation, tr("Воспроизведение прервано"))
            return

        length = 0
        position = 0
        try:
            length = int(self.player.get_length() or 0)
            position = max(0, int(pos or 0))
        except Exception:
            pass

        # Фолбэк: VLC для части файлов не отдаёт get_length() > 0, поэтому
        # берём длительность из метаданных трека (duration_sec).
        if length <= 0 and self._pending:
            dur = self._pending.get("duration_sec")
            if isinstance(dur, (int, float)) and dur > 0:
                length = int(round(dur * 1000))

        # Если позиция ещё нулевая, а длительность известна — оцениваем по
        # относительной позиции VLC (0.0–1.0).
        if position <= 0 and length > 0:
            try:
                rel = self.player.get_position()
                if rel is not None and 0 < rel <= 1.0:
                    position = int(rel * length)
            except Exception:
                pass

        if not self.seek_slider.isSliderDown():
            if length > 0:
                if self.seek_slider.maximum() != length:
                    self.seek_slider.setRange(0, length)
                self.seek_slider.setValue(max(0, min(length, position)))
                self.lbl_time_total.setText(fmt_time(length))
            else:
                self.lbl_time_total.setText("--:--")
            self.lbl_time_now.setText(fmt_time(position))

        if state == vlc.State.Playing:
            if self.btn_play.mode() != "pause":
                self.btn_play.set_mode("pause")
        elif state == vlc.State.Paused:
            if self.btn_play.mode() != "play":
                self.btn_play.set_mode("play")

    def _eq_tick(self):
        bars = getattr(getattr(self, "title_bar", None), "round_eq", None)
        if bars is None:
            return
        playing = False
        try:
            playing = self.player.get_state() == vlc.State.Playing
        except Exception:
            playing = False
        bars.set_playing(playing)
        bars.tick()

    # ------------------------------------------------------------------
    # Горячие клавиши
    # ------------------------------------------------------------------
    def start_hotkey_listener(self):
        def on_press(key):
            try:
                name = pynput_key_to_name(key)
                if name:
                    self.hotkey_pressed.emit(name)
            except Exception:
                pass

        self.hotkey_pressed.connect(self.on_hotkey)
        self._listener = pyn_keyboard.Listener(on_press=on_press)
        self._listener.daemon = True
        self._listener.start()

    def _text_input_focused(self):
        widget = QApplication.focusWidget()
        return isinstance(widget, QLineEdit) or (
            widget is not None and widget.inherits("QLineEdit"))

    def on_hotkey(self, name):
        if self._shutdown_pending:
            return
        hotkeys = config.data["hotkeys"]
        active = self.isActiveWindow() and not self.isMinimized()

        if name == "media_next":
            self.next_track()
            return
        if name == "media_previous":
            self.prev_track()
            return
        if name == "media_play_pause":
            self.toggle_play()
            return

        if not active or self._text_input_focused():
            return
        if name == hotkeys.get("next"):
            self.next_track()
            return
        if name == hotkeys.get("prev"):
            self.prev_track()
            return

        if name == hotkeys.get("play_pause"):
            if self._text_input_focused():
                return
            self.toggle_play()
        elif name == hotkeys.get("volume_up"):
            self.change_volume(5)
        elif name == hotkeys.get("volume_down"):
            self.change_volume(-5)

    # ------------------------------------------------------------------
    # Уведомления
    # ------------------------------------------------------------------
    def show_toast(self, text, duration=2200):
        if not hasattr(self, "_toast"):
            return
        self._toast.setTextFormat(Qt.TextFormat.PlainText)
        bind(self._toast, text)
        self._toast.adjustSize()
        self._place_toast()
        self._toast.show()
        self._toast.raise_()
        self._toast_timer.start(duration)

    def _place_toast(self):
        if not hasattr(self, "_toast"):
            return
        x = max(10, (self.overlay.width() - self._toast.width()) // 2)
        y = max(10, self.bottom_bar.y() - self._toast.height() - 10)
        self._toast.move(x, y)

    # ------------------------------------------------------------------
    # Завершение работы
    # ------------------------------------------------------------------
    def closeEvent(self, event):
        if self._shutdown_ready:
            super().closeEvent(event)
            return
        event.ignore()
        if self._shutdown_pending:
            return
        self._shutdown_pending = True
        for timer in self.findChildren(QTimer):
            timer.stop()
        self.save_geometry()
        config.save()
        if getattr(self, "_listener", None) is not None:
            self._listener.stop()
        if self._tray is not None:
            self._tray.hide()
        self._active_search = None
        self._stream_generation += 1
        self._wave_request_id += 1
        self._wave_active = False
        self._mix_generations.clear()
        self.lyrics_panel.cancel()
        self._download_queue.clear()
        self.hide()
        self.player.shutdown()
        for thread in tuple(self._threads):
            thread.requestInterruption()
        if not self._threads:
            self._shutdown_ready = True
            QTimer.singleShot(0, self._finish_shutdown)

def _apply_window_app_id(hwnd, app_id="KeyokoMusic.Player"):
    """Задаёт окну собственный AppUserModelID, чтобы панель задач Windows
    показывала иконку плеера, а не иконку pythonw.exe."""
    if ctypes is None or sys.platform != "win32":
        return
    try:
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        def _guid(text):
            parts = text.strip("{}").split("-")
            g = _GUID()
            g.Data1 = int(parts[0], 16)
            g.Data2 = int(parts[1], 16)
            g.Data3 = int(parts[2], 16)
            for i, v in enumerate(bytes.fromhex(parts[3] + parts[4])):
                g.Data4[i] = v
            return g

        class _PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", _GUID), ("pid", wintypes.DWORD)]

        shell32 = ctypes.windll.shell32
        iid = _guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")  # IID_IPropertyStore
        store = ctypes.c_void_p()
        if shell32.SHGetPropertyStoreForWindow(
                wintypes.HWND(hwnd), ctypes.byref(iid), ctypes.byref(store)) != 0:
            return
        vtable = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        try:
            key = _PROPERTYKEY(_guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), 5)
            buf = ctypes.create_string_buffer(24)
            struct.pack_into("<H", buf, 0, 31)  # VT_LPWSTR
            wbuf = ctypes.create_unicode_buffer(app_id)
            ctypes.memmove(ctypes.addressof(buf) + 8,
                           ctypes.byref(ctypes.c_void_p(ctypes.addressof(wbuf))), 8)
            set_value = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p,
                ctypes.POINTER(_PROPERTYKEY), ctypes.c_void_p)(vtable[6])
            if set_value(store, ctypes.byref(key), ctypes.byref(buf)) != 0:
                return
            commit = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vtable[7])
            commit(store)
        finally:
            release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])
            release(store)
    except Exception:
        pass

if __name__ == "__main__":
    if "--self-test" in sys.argv:
        from portable_check import check_runtime
        sys.exit(check_runtime())
    if ctypes is not None and sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "KeyokoMusic.Player")
        except Exception:
            pass
    try:
        handler = RotatingFileHandler(os.path.join(app_dir(), "keyoko.log"),
                                     maxBytes=512000, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
        logging.getLogger("keyoko").addHandler(handler)
    except OSError:
        pass
    initialize_config()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setWindowIcon(QIcon(resource_path("icon.ico")))

    init_app_fonts()

    theme = current_theme()
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(theme["bg"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(theme["text"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(theme["popup_bg"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(theme["popup_bg"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(theme["text"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(theme["popup_bg"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(theme["text"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(theme["accent"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(theme["accent_text"]))
    app.setPalette(palette)

    if not choose_initial_language():
        sys.exit(0)
    window = MusicPlayer()
    window.show()
    _apply_window_app_id(int(window.winId()))

    sys.exit(app.exec())
