"""Live interface preferences. The editor keeps drafts separate from disk saves."""
from pathlib import Path
from PyQt6.QtCore import Qt, QSignalBlocker, QSize, QObject
from PyQt6.QtGui import QColor, QMovie, QImageReader, QPixmap
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QGridLayout,
    QLineEdit, QComboBox, QLabel, QPushButton, QCheckBox, QFileDialog, QSizePolicy, QMessageBox,
    QScrollArea, QColorDialog)
from locales import tr
from translation_ui import bind, events, set_names
from styles import current_theme

NAMES = (
    "Моя волна", "Стоп", "Фильтры волны", "Автомиксы", "Миксы дня",
    "Найти", "Результаты поиска", "Добавить", "Библиотека", "Треки со звёздочкой",
    "Треки плейлиста", "Текущий плейлист", "Создать плейлист",
    "Удалить плейлист (кроме Default)", "Сменить обложку", "← Назад",
    "← Назад в Библиотеку", "Текст", "Текст песни (караоке)", "Настройки",
    "Мини-режим", "Свернуть", "Развернуть", "Закрыть", "Воспроизведение / пауза",
    "Предыдущий трек", "Следующий трек", "Перемешать", "Повтор: выкл",
    "Повтор: весь список", "Повтор: один трек", "В избранное и скачать",
    "Убрать из избранного", "Больше не предлагать", "Громкость", "Перемотка трека",
    "Открыть / Скрыть", "Пауза / Продолжить", "Следующий", "Предыдущий",
    "Темы", "Внешний вид", "Цвет и прозрачность", "Фон окна", "Сеть / Подключение",
    "Горячие клавиши", "Выбрать видео или картинку", "Убрать фон", "Выбрать папку",
    "Скачать треки", "Остановить", "Открыть папку", "Сохранить", "Отмена",
    "Любимое и похожее", "Новые открытия", "Вайб дня", "Текст песни", "Закрыть текст",
    "Добавить в текущий плейлист", "Убрать только из текущего плейлиста",
    "Развернуть трек на главный экран", "Убрать только из плейлиста", "Эквалайзер")
ICONS = dict(play="Воспроизвести", pause="Пауза", prev="Предыдущий трек",
             next="Следующий трек", favorite="Звезда", broken_star="Разбитая звезда",
             shuffle="Перемешать", repeat="Повтор")
HANDLES = dict(circle="Круг", seek="Огненный череп", vol="Обычный череп",
               square="Квадрат", heart="Сердце", star="Звезда", custom="Свой символ")
STYLES = dict(round="Скруглённые", square="Квадратные", minimal="Без рамки", outline="С обводкой")
RESET = "Сбросить кастомизацию по умолчанию"


def read_options(data):
    raw = data.get("ui_customization")
    result = {}
    if isinstance(raw, dict):
        result = {k: v for k, v in raw.items() if isinstance(v, str) and v}
    elif not data.get("custom_sliders", True):
        result.update(seek="circle", vol="circle")
    return result


class Artwork(QObject):
    """Own a single decoder for the lifetime of a header label or slider."""
    def __init__(self, target, side):
        super().__init__(target)
        self.side = side
        self.path = ""
        self.movie = None
        self.ready = False

    def show_frame(self, pixmap):
        target = self.parent()
        scale = target.devicePixelRatioF()
        size = round(self.side * scale)
        pixmap = pixmap.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
        pixmap.setDevicePixelRatio(scale)
        self.ready = not pixmap.isNull()
        if isinstance(target, QLabel):
            target.setAlignment(Qt.AlignmentFlag.AlignCenter)
            target.setPixmap(pixmap)
        else:
            target.set_artwork(pixmap)

    def advance(self, index):
        self.show_frame(self.movie.currentPixmap())

    def load(self, path):
        if path == self.path:
            return self.ready
        if self.movie:
            self.movie.stop()
            self.movie.deleteLater()
            self.movie = None
        self.path = path
        self.ready = False
        if not path:
            return False
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        if not reader.canRead():
            return False
        if reader.format() == b"gif":
            self.movie = QMovie(path, parent=self)
            self.movie.frameChanged.connect(self.advance)
            self.movie.start()
        else:
            self.show_frame(QPixmap.fromImage(reader.read()))
        return self.ready


def artwork(target, path, side):
    if not hasattr(target, "artwork"):
        target.artwork = Artwork(target, side)
    return target.artwork.load(path)


def apply_ui(player, options):
    player.ui_options = options
    names = {key: options["name."+key] for key in NAMES if "name."+key in options}
    if "Библиотека" in names:
        names["Библиотека  →"] = names["Библиотека"] + "  →"
    set_names(names)
    bar = player.title_bar
    for key, original in (("logo", bar.logo), ("badge", bar.tinker_badge)):
        label = getattr(bar, key+"_text")
        text = options.get(key, "")
        hidden = bool(options.get(key+"_hidden"))
        image = artwork(label, "" if hidden else options.get(key+"_file", ""), 36)
        if not image:
            label.setText(text)
        original.setVisible(not hidden and not (image or text))
        label.setVisible(not hidden and bool(image or text))
    for key, slider in (("seek", player.seek_slider), ("vol", player.vol_slider)):
        style = options.get(key, key)
        symbol = {"square": "■", "heart": "♥", "star": "★",
                  "custom": options.get(key+"_symbol", "")}.get(style, "")
        accent = QColor(options.get(key+"_color", ""))
        slider.accent = accent.name() if accent.isValid() else None
        slider.symbol = symbol
        path = options.get(key+"_symbol_file", "") if style == "custom" else ""
        if not artwork(slider, path, 18):
            slider.set_handle_icon(current_theme()["skull_"+style] if style in ("seek", "vol") else None)
        slider.update()
    for name in ("play", "prev", "next", "favorite", "block", "shuffle", "repeat"):
        button = getattr(player, "btn_"+name)
        button.preferences = options
        button.update()


class Editor(QWidget):
    def __init__(self, player, confirm):
        super().__init__()
        self.player = player
        self.confirm = confirm
        self.fields = {}
        self.paths = {}
        self.file_buttons = {}
        self.clear_buttons = {}
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.combos = []
        self.colors = {}
        self.symbols = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        tabs = self.combo(dict(header="Верхний угол", names="Названия и меню",
                               sliders="Ползунки", buttons="Кнопки плеера"))
        root.addWidget(tabs)
        self.pages = []
        self.tabs = tabs
        tabs.currentIndexChanged.connect(self.select_page)

        def page():
            box = QWidget()
            layout = QGridLayout(box)
            layout.setColumnStretch(1, 1)
            layout.setAlignment(Qt.AlignmentFlag.AlignTop)
            layout.setContentsMargins(0, 3, 0, 3)
            box.setVisible(not self.pages)
            self.pages.append(box)
            root.addWidget(box)
            return layout

        header = page()
        for row, (key, title) in enumerate((("logo", "Логотип"), ("badge", "Персонаж"))):
            header.addWidget(bind(QLabel(), tr(title)), row, 0)
            field = self.line(key, "Смайлик или текст", 28)
            header.addWidget(field, row, 1)
            presets = QComboBox()
            presets.addItems(["✧", "🎵", "🌙", "✨", "(≧▽≦)", "ʕ•ᴥ•ʔ", "♡"])
            presets.textActivated.connect(lambda text, k=key: self.set_file(k, "", text))
            header.addWidget(presets, row, 2)
            hide = bind(QCheckBox(), tr("Скрыть"))
            hide.toggled.connect(self.preview)
            self.fields[key+"_hidden"] = hide
            self.add_file(header, key, row, 3)
            header.addWidget(hide, row, 5)

        names = page()
        search = bind(QLineEdit(), tr("Поиск по названиям"), "setPlaceholderText")
        names.addWidget(search, 0, 0, 1, 2)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        table = QWidget()
        grid = QGridLayout(table)
        grid.setColumnStretch(1, 1)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.rows = []
        for i, key in enumerate(NAMES):
            label = QLabel()
            label.setWordWrap(True)
            label.setMaximumWidth(230)
            edit = self.line("name."+key, "", 42)
            self.rows.append((key, label, edit))
            grid.addWidget(label, i, 0)
            grid.addWidget(edit, i, 1)
        scroll.setWidget(table)
        names.addWidget(scroll, 1, 0, 1, 2)
        self.search = search
        search.textChanged.connect(self.filter_rows)

        sliders = page()
        for i, (key, title) in enumerate((("seek", "Перемотка трека"), ("vol", "Громкость"))):
            sliders.addWidget(bind(QLabel(), tr(title)), 2*i, 0)
            sliders.addWidget(self.combo(HANDLES, key), 2*i, 1)
            symbol = self.line(key+"_symbol", "Свой символ", 12)
            self.symbols[key] = symbol
            sliders.addWidget(symbol, 2*i, 2)
            self.add_file(sliders, key+"_symbol", 2*i, 3)
            color = bind(QPushButton(), tr("Цвет акцента"))
            self.colors[key] = color
            color.clicked.connect(lambda _, k=key: self.pick(k))
            sliders.addWidget(color, 2*i+1, 1)
            clear = bind(QPushButton(), tr("Как в теме"))
            clear.clicked.connect(lambda _, k=key: self.set_color(k, ""))
            sliders.addWidget(clear, 2*i+1, 2)

        buttons = page()
        buttons.addWidget(bind(QLabel(), tr("Стиль кнопок")), 0, 0)
        buttons.addWidget(self.combo(STYLES, "style"), 0, 1, 1, 3)
        buttons.setColumnStretch(3, 1)
        for i, (key, title) in enumerate(ICONS.items()):
            row, col = 1+i//2, 2*(i%2)
            buttons.addWidget(bind(QLabel(), tr(title)), row, col)
            buttons.addWidget(self.line("icon."+key, "Вектор", 12), row, col+1)
        hint = bind(QLabel(), tr("Очистите поле, чтобы вернуть исходное значение."))
        hint.setWordWrap(True)
        root.addWidget(hint)
        self.reset = bind(QPushButton(), tr(RESET))
        self.reset.clicked.connect(self.restore)
        root.addWidget(self.reset)
        events.changed.connect(self.translate)
        self.translate()
        self.load(player.ui_options)

    def select_page(self, index):
        for i, page in enumerate(self.pages):
            page.setVisible(i == index)
        self.updateGeometry()

    def add_file(self, layout, key, row, column):
        button = bind(QPushButton(), tr("Файл…"))
        bind(button, tr("Выбрать изображение или GIF"), "setToolTip")
        button.clicked.connect(lambda: self.pick_file(key))
        self.file_buttons[key] = button
        layout.addWidget(button, row, column)
        clear = QPushButton("×")
        bind(clear, tr("Убрать изображение"), "setToolTip")
        bind(clear, tr("Убрать изображение"), "setAccessibleName")
        clear.clicked.connect(lambda: self.set_file(key, ""))
        self.clear_buttons[key] = clear
        layout.addWidget(clear, row, column+1)

    def set_file(self, key, path, text="", refresh=True):
        field = self.fields[key]
        self.paths[key] = path
        with QSignalBlocker(field):
            field.setReadOnly(bool(path))
            field.setClearButtonEnabled(not path)
            field.setMaxLength(255 if path else (12 if key.endswith("_symbol") else 28))
            field.setText(Path(path).name if path else text)
            field.setToolTip(path)
            field.setCursorPosition(0)
        self.clear_buttons[key].setVisible(bool(path))
        if refresh:
            if key.endswith("_symbol"):
                box = self.fields[key.removesuffix("_symbol")]
                with QSignalBlocker(box):
                    box.setCurrentIndex(box.findData("custom" if path else key.removesuffix("_symbol")))
            elif path or text:
                self.fields[key+"_hidden"].setChecked(False)
            self.preview()

    def pick_file(self, key):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Выбрать изображение или GIF"), self.paths[key],
            tr("Изображения (*.png *.jpg *.jpeg *.webp *.gif)"))
        if not path:
            return
        if QImageReader(path).read().isNull():
            QMessageBox.warning(self, tr("Файл недоступен"), tr("Не удалось открыть изображение."))
            return
        self.set_file(key, path)

    def combo(self, items, key=None):
        box = QComboBox()
        for value, title in items.items():
            box.addItem(tr(title), value)
        self.combos.append((box, items))
        if key:
            self.fields[key] = box
            box.currentIndexChanged.connect(self.preview)
        return box

    def line(self, key, placeholder, limit):
        field = QLineEdit()
        field.setMaxLength(limit)
        field.setClearButtonEnabled(True)
        if placeholder:
            bind(field, tr(placeholder), "setPlaceholderText")
        self.fields[key] = field
        field.textChanged.connect(self.preview)
        return field

    def translate(self):
        for box, items in self.combos:
            with QSignalBlocker(box):
                for i, title in enumerate(items.values()):
                    box.setItemText(i, tr(title))
        for key, label, edit in self.rows:
            label.setText(tr(key))
            edit.setPlaceholderText(tr(key))
        self.filter_rows()

    def filter_rows(self):
        query = self.search.text().strip().casefold()
        for key, label, edit in self.rows:
            found = query in (key+" "+label.text()+" "+edit.text()).casefold()
            label.setVisible(found)
            edit.setVisible(found)

    def load(self, values):
        for key, field in self.fields.items():
            value = values.get(key, "")
            if key in self.file_buttons:
                self.set_file(key, values.get(key+"_file", ""), value, refresh=False)
                continue
            with QSignalBlocker(field):
                if isinstance(field, QComboBox):
                    index = field.findData(value)
                    field.setCurrentIndex(index if index >= 0 else field.findData(
                        key if key in ("seek", "vol") else "round"))
                elif isinstance(field, QCheckBox):
                    field.setChecked(bool(value))
                else:
                    field.setText(value)
        for key in self.colors:
            self.set_color(key, values.get(key+"_color", ""), False)
        self.preview()

    def pick(self, key):
        start = self.colors[key].property("accent") or current_theme()["accent"]
        color = QColorDialog.getColor(QColor(start), self, tr("Цвет акцента"))
        if color.isValid():
            self.set_color(key, color.name())

    def set_color(self, key, value, refresh=True):
        color = QColor(value)
        button = self.colors[key]
        button.setProperty("accent", color.name() if color.isValid() else "")
        button.setStyleSheet("border-left: 14px solid "+color.name() if color.isValid() else "")
        if refresh:
            self.preview()

    def preview(self):
        values = {}
        for key, field in self.fields.items():
            if self.paths.get(key):
                values[key+"_file"] = self.paths[key]
                continue
            if isinstance(field, QComboBox):
                value = field.currentData()
            elif isinstance(field, QCheckBox):
                value = "1" if field.isChecked() else ""
            else:
                value = field.text().strip()
            if value:
                values[key] = value
        for key, button in self.colors.items():
            self.symbols[key].setEnabled(values[key] == "custom")
            if button.property("accent"):
                values[key+"_color"] = button.property("accent")
        apply_ui(self.player, values)

    def restore(self):
        if self.confirm(self, tr(RESET), tr("Вернуть исходные названия, значки и стили?")):
            self.search.clear()
            self.load({})
