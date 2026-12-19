# -*- coding: utf-8 -*-
"""widgets.py — кастомные виджеты и диалоги Keyoko Music.

Все Qt-виджеты (обложки, фон, слайдеры, списки, кнопки, заголовок) и диалоги
(KeyokoDialog, SettingsDialog). Доступ к конфигу идёт через common.get_config,
темы/цвета — через styles, поток скачивания — из workers.
"""

from locales import tr
from translation_ui import bind, activate_language
from locales import language
import copy
import math
import os
import random

from network_engine import set_vk_token

from common import (_format_entry_duration, APP_NAME, APP_SUBTITLE, DEFAULT_FONT, DEFAULT_HOTKEYS,
                    downloads_dir, HOTKEY_TITLES, _source_label, close_rect_for,
                    detect_url_source, font_label, get_config, icon_path,
                    init_app_fonts, is_local_path, key_display, qt_key_to_name,
                    resource_path, safe_paint, star_rect_for, starred_tracks)

from styles import (theme_label, theme_hint, ACCENT_PALETTE, CURRENT_THEME_KEY, THEMES, THEME_ORDER,
                    _luminance, accent_color_for, current_theme)



from PyQt6.QtCore import (QModelIndex, QPersistentModelIndex, QVariantAnimation, QEvent, QAbstractAnimation, QEasingCurve, QPoint, QPointF,
                          QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer,
                          pyqtProperty, pyqtSignal)
from PyQt6.QtGui import (QConicalGradient, QColor, QFont, QIcon, QImage, QLinearGradient,
                         QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
                         QTextOption)
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QColorDialog,
                             QCheckBox, QComboBox, QDialog, QFileDialog, QFrame,
                             QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QProgressBar, QPushButton,
                             QScrollArea, QSizePolicy, QSlider, QSpinBox,
                             QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)


# --- ВИДЖЕТЫ ИНТЕРФЕЙСА ---
class ElidedLabel(QLabel):
    """QLabel с аккуратным «…» при нехватке места."""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self._full = text or ""
        self._last_w = -1
        super().setText(self._full)

    def set_full_text(self, text):
        self._full = text or ""
        self._last_w = -1
        self._apply()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, "_full"):
            self._last_w = -1
            self._apply()

    def _apply(self):
        width = self.width() - 6
        if width == self._last_w:
            return
        self._last_w = width
        if width <= 10:
            super().setText(self._full)
            return
        super().setText(self.fontMetrics().elidedText(
            self._full, Qt.TextElideMode.ElideRight, width))


class CoverView(QWidget):
    """Квадратная обложка с красивыми скруглениями и кликом."""

    clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(180, 180)
        self.setMaximumSize(1200, 1200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAutoFillBackground(False)
        self.setStyleSheet("background: transparent;")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        bind(self, tr("Клик — открыть обложку на весь экран"), 'setToolTip')
        self._pm = None
        self._hover = 0.0
        self._radius = 18.0
        self._hover_anim = QPropertyAnimation(self, b"hoverLevel", self)
        self._hover_anim.setDuration(180)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def get_hover_level(self):
        return self._hover

    def set_hover_level(self, value):
        self._hover = float(value)
        self.update()

    hoverLevel = pyqtProperty(float, get_hover_level, set_hover_level)

    def _animate_hover(self, target):
        self._hover_anim.stop()
        self._hover_anim.setStartValue(float(self._hover))
        self._hover_anim.setEndValue(float(target))
        self._hover_anim.start()

    def sizeHint(self):
        return QSize(360, 360)

    def square_rect(self):
        """Квадрат обложки, вписанный в доступную область."""
        side = max(1, min(self.width(), self.height()))
        return QRect((self.width() - side) // 2, (self.height() - side) // 2, side, side)

    def set_pixmap(self, pixmap):
        self._pm = pixmap
        self.update()

    def has_pixmap(self):
        return self._pm is not None and not self._pm.isNull()

    def enterEvent(self, event):
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        inside = self.square_rect().contains(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and inside:
            self.clicked.emit()
        super().mousePressEvent(event)

    @safe_paint
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        target = self.square_rect()
        radius = max(14.0, min(30.0, target.width() * 0.045))

        path = QPainterPath()
        path.addRoundedRect(QRectF(target), radius, radius)
        painter.setClipPath(path)

        if self.has_pixmap():
            scaled = self._pm.scaled(
                target.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation)
            src = QRect(max(0, (scaled.width() - target.width()) // 2),
                        max(0, (scaled.height() - target.height()) // 2),
                        target.width(), target.height())
            painter.drawPixmap(target, scaled, src)
        else:
            cfg = get_config()
            if cfg and cfg.data.get("background"):
                painter.setOpacity(.38 + .62 * cfg.data.get("opacity", 100) / 100)
            draw_record(painter, QRectF(target), current_theme())
            painter.setOpacity(1.0)

        painter.setClipping(False)
        cfg = get_config()
        show_borders = bool(cfg.data.get("panel_borders", True)) if cfg is not None else True
        if show_borders:
            accent = QColor(current_theme()["accent"])
            level = max(0.0, min(1.0, self._hover))
            border = QColor(
                int(255 + (accent.red() - 255) * level),
                int(255 + (accent.green() - 255) * level),
                int(255 + (accent.blue() - 255) * level))
            border.setAlpha(int(30 + 140 * level))
            pen = QPen(border)
            pen.setWidthF(1.6)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(target).adjusted(0.8, 0.8, -0.8, -0.8), radius, radius)
        painter.end()


class CoverViewer(QWidget):
    """Обложка на весь экран: закрывается кликом или Esc."""

    def __init__(self, pixmap, title=""):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pm = pixmap
        self._title = title or ""
        self._closing = False
        self._fade_anim = None
        bind(self, self._title or tr("Обложка"), 'setWindowTitle')

    def _fade(self, start, end, on_finished=None):
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(220)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.setStartValue(float(start))
        anim.setEndValue(float(end))
        if on_finished is not None:
            anim.finished.connect(on_finished)
        anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
        self._fade_anim = anim

    def _close_animated(self):
        if self._closing:
            return
        self._closing = True
        self._fade(self.windowOpacity(), 0.0, self.close)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        theme = current_theme()
        painter.fillRect(self.rect(), QColor(theme["bg"]))

        if self._pm is not None and not self._pm.isNull():
            area = self.rect().adjusted(48, 40, -48, -92)
            if area.width() > 20 and area.height() > 20:
                scaled = self._pm.scaled(
                    area.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)
                x = area.x() + (area.width() - scaled.width()) // 2
                y = area.y() + (area.height() - scaled.height()) // 2
                painter.drawPixmap(x, y, scaled)

        if self._title:
            title_font = QFont(self.font())
            title_font.setPointSize(13)
            title_font.setBold(True)
            painter.setFont(title_font)
            painter.setPen(QColor(theme["text"]))
            painter.drawText(self.rect().adjusted(60, 0, -60, -52),
                             Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                             self._title)

        hint_font = QFont(self.font())
        hint_font.setPointSize(9)
        painter.setFont(hint_font)
        hint_color = QColor(theme["text"])
        hint_color.setAlpha(110)
        painter.setPen(hint_color)
        painter.drawText(self.rect().adjusted(0, 0, 0, -22),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                         tr("Клик или Esc — закрыть"))
        painter.end()

    def mousePressEvent(self, event):
        self._close_animated()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._close_animated()
        else:
            super().keyPressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self.setWindowOpacity(0.0)
        self._fade(0.0, 1.0)


def translucent(color, alpha):
    result = QColor(color)
    result.setAlpha(max(0, min(255, int(alpha))))
    return result


def atmosphere(p, rect, theme):
    """Рисуем в локальных координатах, чтобы превью повторяло фон."""
    p.save()
    p.translate(rect.topLeft())
    w, h = rect.width(), rect.height()
    area = QRectF(0, 0, w, h)
    p.fillRect(area, QColor(theme["bg"]))
    a, b, edge = theme["lights"]
    for x, y, radius, color, opacity in (
        (.08, -.1, .79, a, 220), (.98, .72, .74, b, 205),
        (.73, -.23, .51, edge, 124), (.28, 1.23, .57, a, 128)
    ):
        glow = QRadialGradient(w*x, h*y, max(w, h)*radius)
        glow.setColorAt(0, translucent(color, opacity))
        glow.setColorAt(.52, translucent(color, opacity * .37))
        glow.setColorAt(1, translucent(color, 0))
        p.fillRect(area, glow)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for i in range(3):
        y = (.38 + i * .12) * h
        path = QPainterPath(QPointF(0, y))
        path.cubicTo(.36*w, y-.55*h, .49*w, y+.73*h, w, y-.22*h)
        path.lineTo(w, h)
        path.lineTo(0, h)
        sheen = QLinearGradient(0, y-.13*h, 0, y+.35*h)
        sheen.setColorAt(0, translucent(edge, 25-i*4))
        sheen.setColorAt(1, translucent(edge, 0))
        p.fillPath(path, sheen)
    p.restore()


def draw_record(p, rect, theme, angle=0):
    """Винил с концентрическими дорожками и цветной этикеткой."""
    p.save()
    atmosphere(p, rect, theme)
    p.translate(rect.center())
    side = rect.width() / 200
    p.scale(side, side)
    center = QPointF(0, 0)
    accent = theme["accent"]
    p.setPen(Qt.PenStyle.NoPen)
    shadow = QRadialGradient(0, 5, 94)
    shadow.setColorAt(.76, QColor(0, 0, 0, 145))
    shadow.setColorAt(1, QColor(0, 0, 0, 0))
    p.setBrush(shadow)
    p.drawEllipse(QPointF(0, 5), 94, 94)
    vinyl = QConicalGradient(center, 32 + angle)
    for pos, color in ((0, "#090910"), (.17, "#14141E"), (.24, "#414250"),
                       (.32, "#161622"), (.5, "#090910"), (.67, "#191923"),
                       (.74, "#383944"), (.82, "#12121B"), (1, "#090910")):
        vinyl.setColorAt(pos, QColor(color))
    p.setBrush(vinyl)
    p.setPen(QPen(translucent(accent, 95), .55))
    p.drawEllipse(center, 78, 78)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for r in range(31, 77, 2):
        p.setPen(QPen(QColor(255, 255, 255, 35 if r % 10 == 5 else 17), .4))
        p.drawEllipse(center, r, r)
    label = QLinearGradient(-22, -22, 22, 22)
    label.setColorAt(0, QColor(theme["accent_hi"]))
    label.setColorAt(1, QColor(accent).darker(133))
    p.setBrush(label)
    p.drawEllipse(center, 26, 26)
    p.setBrush(QColor(theme["bg"]))
    p.drawEllipse(center, 3, 3)
    p.restore()


class BackdropDefault(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self._cache_key = None

    @safe_paint
    def paintEvent(self, event):
        theme = current_theme()
        dpr = self.devicePixelRatioF()
        key = (self.size(), dpr, theme["lights"], theme["bg"])
        if self._cache_key != key:
            self._sky = QPixmap(self.size() * dpr)
            self._sky.setDevicePixelRatio(dpr)
            p = QPainter(self._sky)
            atmosphere(p, QRectF(self.rect()), theme)
            p.end()
            self._cache_key = key
        p = QPainter(self)
        p.drawPixmap(0, 0, self._sky)
        p.end()


class BackdropImage(QWidget):
    """Картинка-обои: масштабируется как background-size: cover."""

    def __init__(self, parent, path):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self._source = QPixmap(path)
        self._cache = None
        self._cache_size = QSize()

    @safe_paint
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.fillRect(self.rect(), QColor(6, 6, 10))
        if self._source.isNull():
            painter.end()
            return
        if self._cache is None or self._cache_size != self.size():
            self._cache = self._source.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation)
            self._cache_size = self.size()
        pm = self._cache
        src = QRect(max(0, (pm.width() - self.width()) // 2),
                    max(0, (pm.height() - self.height()) // 2),
                    min(pm.width(), self.width()),
                    min(pm.height(), self.height()))
        painter.drawPixmap(self.rect(), pm, src)
        painter.end()


class BackdropVideo(QWidget):
    """Видео-обои: VLC рисует в этот HWND, виджет обрезается «по cover»."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setStyleSheet("background: #06060A;")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.aspect = 16.0 / 9.0
        self._player = None

    def attach(self, instance, player, path):
        self._player = player
        from audio_engine import attach_media
        attach_media(instance, player, path,
                     (":input-repeat=65535", ":no-audio", ":no-video-title-show"))
        player.set_hwnd(int(self.winId()))
        player.play()

    def set_aspect(self, aspect):
        try:
            aspect = float(aspect)
        except (TypeError, ValueError):
            return
        if aspect > 0.05:
            self.aspect = aspect
            self.update_cover_geometry()

    def update_cover_geometry(self):
        host = self.parentWidget()
        if host is None:
            return
        host_w, host_h = host.width(), host.height()
        if host_w <= 0 or host_h <= 0:
            return

        aspect = self.aspect if self.aspect > 0.05 else (host_w / max(1, host_h))
        if host_w / max(1, host_h) >= aspect:
            width = host_w
            height = int(round(host_w / aspect))
        else:
            height = host_h
            width = int(round(host_h * aspect))
        width = max(width, 2)
        height = max(height, 2)

        self.setGeometry((host_w - width) // 2, (host_h - height) // 2, width, height)
        if self._player is not None:
            try:
                self._player.video_set_aspect_ratio(f"{width}:{height}")
            except Exception:
                pass


class OverlayRoot(QWidget):
    """Слой поверх обоев: мягкое затемнение + место для панелей."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dim = 35
        self._clear_mode = False
        self.setAutoFillBackground(False)

    def set_video_mode(self, enabled):
        enabled = bool(enabled)
        self._clear_mode = enabled
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, enabled)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, enabled)
        self.update()

    def set_dim(self, value):
        try:
            self.dim = max(0, min(85, int(value)))
        except (TypeError, ValueError):
            self.dim = 35
        self.update()

    @safe_paint
    def paintEvent(self, event):
        alpha = int(self.dim * 2.55)
        dim = current_theme()["Dim"]
        painter = QPainter(self)
        if self._clear_mode:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        gradient = QLinearGradient(0, 0, 0, max(1, self.height()))
        gradient.setColorAt(0.0, QColor(dim[0][0], dim[0][1], dim[0][2], max(0, alpha - 25)))
        gradient.setColorAt(0.55, QColor(dim[1][0], dim[1][1], dim[1][2], alpha))
        gradient.setColorAt(1.0, QColor(dim[2][0], dim[2][1], dim[2][2], min(255, alpha + 45)))
        painter.fillRect(event.rect(), gradient)
        painter.end()


class HoverMotion:
    """Анимация создаётся только при первом наведении."""
    hover = 0.0
    _motion = None

    def fade(self, target):
        if self._motion is None:
            self._motion = QVariantAnimation(self)
            self._motion.setDuration(170)
            self._motion.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._motion.valueChanged.connect(self._frame)
        self._motion.stop()
        self._motion.setStartValue(self.hover)
        self._motion.setEndValue(float(target))
        self._motion.start()

    def _frame(self, value):
        self.hover = value
        self.update()

    def enterEvent(self, event):
        self.fade(1.)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.fade(0.)
        super().leaveEvent(event)


def draw_symbol(painter, rect, text, pixels):
    font = painter.font()
    font.setPixelSize(int(pixels))
    painter.setFont(font)
    width = painter.fontMetrics().horizontalAdvance(text)
    if width > rect.width():
        font.setPixelSize(max(7, int(pixels * rect.width() / width)))
        painter.setFont(font)
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


class SeekSlider(HoverMotion, QSlider):
    """Полоса перемотки: клик по любому месту + перетаскивание."""

    seek_from_user = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setRange(0, 0)
        self.setPageStep(5000)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(24)
        bind(self, tr("Перемотка"), 'setAccessibleName')
        self._display = float(self.value())
        self._progress = QVariantAnimation(self)
        self.symbol = ""
        self.accent = None
        self._handle = QPixmap()
        self._progress.setDuration(60)
        self._progress.valueChanged.connect(self._show_value)
        self.valueChanged.connect(self._smooth)
        self.rangeChanged.connect(self._reset_progress)

    def set_handle_icon(self, name):
        if getattr(self, "_handle_name", None) != name:
            self._handle_name = name
            self._handle = QPixmap(icon_path(name)) if name else QPixmap()
        self.update()

    def set_artwork(self, pixmap):
        self._handle_name = "custom"
        self._handle = pixmap
        self.update()

    def _inset(self):
        return 11 if self.symbol else max(8, round(self._handle.deviceIndependentSize().width() / 2))

    def _reset_progress(self, low, high):
        self._progress.stop()
        self._show_value(float(max(low, min(high, self.value()))))

    def _show_value(self, value):
        self._display = value
        self.update()

    def _smooth(self, value):
        self._progress.stop()
        if self.isSliderDown() or not 0 < value - self._display < 1000:
            self._show_value(float(value))
            return
        self._progress.setStartValue(self._display)
        self._progress.setEndValue(float(value))
        self._progress.start()

    def paintEvent(self, event):
        theme = current_theme()
        if self.accent:
            theme = dict(theme, accent=self.accent, accent_hi=self.accent)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        inset = self._inset()
        w, y = max(1, self.width()-2*inset), self.height()/2
        progress = (self._display-self.minimum())/max(1, self.maximum()-self.minimum())
        x = inset + w*max(0, min(progress, 1))
        t = 1. if self.isSliderDown() else self.hover
        r = 2 + t
        p.setBrush(QColor(255, 255, 255, 46))
        p.drawRoundedRect(QRectF(inset, y-r, w, 2*r), r, r)
        fill = QLinearGradient(inset, y, x, y)
        fill.setColorAt(0, QColor(theme["accent"]).darker(122))
        fill.setColorAt(1, QColor(theme["accent_hi"]))
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(inset, y-r, x-inset, 2*r), r, r)
        if self.symbol:
            p.setPen(QColor(theme["accent_hi"]))
            draw_symbol(p, QRectF(x-11, y-11, 22, 22), self.symbol, 17)
        elif self._handle.isNull():
            p.setBrush(translucent(theme["accent"], 64*t))
            p.drawEllipse(QPointF(x,y), 8, 8)
            p.setBrush(QColor(theme["accent_hi"]))
            p.drawEllipse(QPointF(x,y), 5+t, 5+t)
        else:
            p.drawPixmap(round(x-inset), round(y-self._handle.deviceIndependentSize().height()/2), self._handle)
        p.end()

    def _value_from_x(self, x):
        inset = self._inset()
        span = max(1, self.width()-2*inset)
        return QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), int(x)-inset, span, False)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            value = self._value_from_x(event.position().x())
            self.setSliderDown(True)
            self.setValue(value)
            self.seek_from_user.emit(value)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown() and self.maximum() > self.minimum():
            value = self._value_from_x(event.position().x())
            self.setValue(value)
            self.seek_from_user.emit(value)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.isSliderDown():
            self.setSliderDown(False)
            self.seek_from_user.emit(self.value())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if self.objectName() == "Volume":
            return super().wheelEvent(event)
        # колесом мышь не должны случайно перематывать трек
        event.ignore()


class SearchIndicator(QWidget):
    """Плавный индикатор состояния поиска: спиннер во время запроса и ✕ при 0 результатах."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._state = "idle"  # "idle" | "loading" | "empty"
        self._angle = 0.0
        self._cross_progress = 0.0
        self._width_anim = QPropertyAnimation(self, b"maximumWidth", self)
        self._width_anim.setDuration(180)
        self._width_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._cross_anim = QPropertyAnimation(self, b"crossProgress", self)
        self._cross_anim.setDuration(220)
        self._cross_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(24)
        self._spin_timer.timeout.connect(self._tick)
        self.setFixedHeight(28)
        self.setMinimumWidth(0)
        self.setMaximumWidth(0)

    def state(self):
        return self._state

    def get_cross_progress(self):
        return self._cross_progress

    def set_cross_progress(self, value):
        self._cross_progress = float(value)
        self.update()

    crossProgress = pyqtProperty(float, get_cross_progress, set_cross_progress)

    def _animate_width(self, target_w):
        self._width_anim.stop()
        self._width_anim.setStartValue(self.width())
        self._width_anim.setEndValue(int(target_w))
        self._width_anim.start()

    def set_state(self, state):
        if state == self._state:
            return
        self._state = state
        if state == "loading":
            self._cross_anim.stop()
            self._cross_progress = 0.0
            bind(self, tr("Выполняется поиск…"), 'setToolTip')
            self._animate_width(28)
            self._spin_timer.start()
        elif state == "empty":
            self._spin_timer.stop()
            bind(self, tr("Ничего не найдено"), 'setToolTip')
            self._animate_width(28)
            self._cross_anim.stop()
            self._cross_anim.setStartValue(0.0)
            self._cross_anim.setEndValue(1.0)
            self._cross_anim.start()
        else:
            self._spin_timer.stop()
            self._cross_anim.stop()
            self._cross_progress = 0.0
            bind(self, "", 'setToolTip')
            self._animate_width(0)
        self.update()

    def _tick(self):
        self._angle = (self._angle + 11.0) % 360.0
        self.update()

    @safe_paint
    def paintEvent(self, event):
        if self.width() <= 2:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self.width() / 2.0
        cy = self.height() / 2.0

        if self._state == "loading":
            radius = 8.5
            rect = QRectF(cx - radius, cy - radius, radius * 2.0, radius * 2.0)
            track_color = QColor(255, 255, 255, 34)
            painter.setPen(QPen(track_color, 2.2))
            painter.drawEllipse(rect)

            accent = QColor(current_theme()["accent"])
            pen = QPen(accent, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(rect, int(-self._angle * 16), 240 * 16)
        elif self._state == "empty":
            p = max(0.0, min(1.0, self._cross_progress))
            if p > 0.01:
                r = 6.2 * (0.7 + 0.3 * p)
                color = QColor("#FF6B8B")
                color.setAlpha(int(230 * p))
                bg = QColor(255, 107, 139, int(34 * p))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(bg)
                painter.drawEllipse(QPointF(cx, cy), 11.0, 11.0)

                pen = QPen(color, 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.drawLine(QPointF(cx - r, cy - r), QPointF(cx + r, cy + r))
                painter.drawLine(QPointF(cx + r, cy - r), QPointF(cx - r, cy + r))
        painter.end()


class SearchDelegate(QStyledItemDelegate):
    """Строка результата поиска: превью + название + звёздочка."""

    ROW_HEIGHT = 64

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner

    def sizeHint(self, option, index):
        return QSize(80, self.ROW_HEIGHT)

    @safe_paint
    def paint(self, painter, option, index):
        data = index.data(Qt.ItemDataRole.UserRole) or {}
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if data.get("placeholder"):
            painter.setPen(QColor(233, 233, 242, 110))
            font = QFont(painter.font())
            font.setPointSize(9)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter,
                             data.get("text") or tr("Пусто"))
            painter.restore()
            return

        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if hovered or selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 26 if hovered else 16))
            painter.drawRoundedRect(QRectF(rect.adjusted(2, 3, -6, -3)), 12, 12)

        thumb_w, thumb_h = 84, 46
        inner_left = rect.left() + 10
        thumb_rect = QRect(inner_left, rect.center().y() - thumb_h // 2, thumb_w, thumb_h)

        thumb = data.get("thumb")
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(thumb_rect), 8, 8)
        painter.save()
        painter.setClipPath(clip)
        if isinstance(thumb, QPixmap) and not thumb.isNull():
            scaled = thumb.scaled(thumb_rect.size(),
                                  Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                  Qt.TransformationMode.SmoothTransformation)
            src = QRect(max(0, (scaled.width() - thumb_rect.width()) // 2),
                        max(0, (scaled.height() - thumb_rect.height()) // 2),
                        thumb_rect.width(), thumb_rect.height())
            painter.drawPixmap(thumb_rect, scaled, src)
        else:
            painter.fillRect(thumb_rect, QColor(255, 255, 255, 16))
            note = QFont(painter.font())
            note.setPointSize(13)
            painter.setFont(note)
            painter.setPen(QColor(255, 255, 255, 80))
            painter.drawText(thumb_rect, Qt.AlignmentFlag.AlignCenter, "♪")
        painter.restore()

        star_zone = star_rect_for(rect)
        text_right = star_zone.left() - 8
        text_width = max(20, text_right - (thumb_rect.right() + 12))

        title_font = QFont(painter.font())
        title_font.setPointSize(10)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor(240, 240, 248, 240))
        title = data.get("title") or tr("Без названия")
        metrics = painter.fontMetrics()
        painter.drawText(QRect(thumb_rect.right() + 12, rect.center().y() - 20, text_width, 22),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText(title, Qt.TextElideMode.ElideRight, text_width))

        meta_font = QFont(painter.font())
        meta_font.setPointSize(8)
        meta_font.setBold(False)
        painter.setFont(meta_font)
        painter.setPen(QColor(233, 233, 242, 115))
        parts = []
        if data.get("uploader"):
            parts.append(data["uploader"])
        if data.get("duration"):
            parts.append(data["duration"])
        parts.append(_source_label(data.get("source")))
        meta = " · ".join(parts)
        meta_metrics = painter.fontMetrics()
        painter.drawText(QRect(thumb_rect.right() + 12, rect.center().y() + 1, text_width, 18),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         meta_metrics.elidedText(meta, Qt.TextElideMode.ElideRight, text_width))

        in_playlist = False
        try:
            in_playlist = self.owner.is_in_current_playlist(data.get("url", ""))
        except Exception:
            in_playlist = False

        star_font = QFont(painter.font())
        star_font.setPointSize(15)
        painter.setFont(star_font)
        star_color = QColor(current_theme()["accent"])
        if in_playlist:
            star_color.setAlpha(240)
            painter.setPen(star_color)
        else:
            painter.setPen(QColor(220, 220, 232, 130))
        painter.drawText(star_zone, Qt.AlignmentFlag.AlignCenter, "★" if in_playlist else "☆")
        painter.restore()


def _draw_mini_cover(painter, rect, thumb):
    """Квадратная мини-обложка со скруглением; заглушка ♪ при отсутствии."""
    if rect.width() <= 2 or rect.height() <= 2:
        return
    rectf = QRectF(rect)
    clip = QPainterPath()
    clip.addRoundedRect(rectf, 8, 8)
    painter.save()
    painter.setClipPath(clip)
    if isinstance(thumb, QPixmap) and not thumb.isNull():
        # Пиксмап уже предварительно уменьшен до миниатюры — просто рисуем.
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(rect, thumb)
    else:
        theme = current_theme()
        cover = theme.get("cover") or ((46, 48, 55), (27, 28, 34), (14, 15, 18))
        grad = QLinearGradient(rectf.topLeft(), rectf.bottomRight())
        grad.setColorAt(0.0, QColor(*cover[0]))
        grad.setColorAt(0.55, QColor(*cover[1]))
        grad.setColorAt(1.0, QColor(*cover[2]))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawRect(rect)
        accent = QColor(theme["accent"])
        accent.setAlpha(200)
        painter.setBrush(accent)
        painter.translate(rectf.center())
        painter.drawEllipse(QPointF(-6, 5), 3.8, 2.9)
        painter.drawEllipse(QPointF(4, 3), 3.8, 2.9)
        painter.setPen(QPen(accent, 2))
        painter.drawLine(-3, 5, -3, -6)
        painter.drawLine(7, 3, 7, -8)
        painter.setPen(QPen(accent, 3))
        painter.drawLine(-3, -6, 7, -8)
    painter.restore()


def paint_card(p, rect, hover, playing=False, selected=False, theme_tint=False):
    theme = current_theme()
    cfg = get_config()
    borders = cfg is None or cfg.data.get("panel_borders", True)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = QRectF(rect).adjusted(.5, .5, -.5, -.5)
    color = theme["accent"] if playing or theme_tint else "#ffffff"
    alpha = 44 if playing else 24 if selected else 12
    brush = QLinearGradient(r.topLeft(), r.bottomRight())
    brush.setColorAt(0, translucent(color, alpha+hover*24))
    brush.setColorAt(1, translucent(color, alpha*.55+hover*17))
    p.setBrush(brush)
    p.setPen(QPen(translucent(color, (102 if playing else 20)+hover*38), 1)
             if borders else Qt.PenStyle.NoPen)
    p.drawRoundedRect(r, 14, 14)
    if playing:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(r.left()+2, r.center().y()-12, 3, 24), 1.5, 1.5)


class GlassCard(HoverMotion, QWidget):
    playing = False

    def paintEvent(self, event):
        p = QPainter(self)
        paint_card(p, self.rect(), self.hover, self.playing, theme_tint=getattr(self, "theme_tint", False))
        p.end()


class Artwork(QWidget):
    def __init__(self, side, pixmap=None, name=""):
        super().__init__()
        self.setFixedSize(side, side)
        self.name = name
        self.setPixmap(pixmap)

    def setPixmap(self, pixmap):
        self._pix = pixmap
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(self.rect())
        clip = QPainterPath()
        if self.property("avatar"):
            clip.addEllipse(r)
        else:
            clip.addRoundedRect(r, 12, 12)
        p.setClipPath(clip)
        if self._pix and not self._pix.isNull():
            side = min(self._pix.width(), self._pix.height())
            source = QRectF(0, 0, side, side)
            source.moveCenter(QRectF(self._pix.rect()).center())
            p.drawPixmap(r, self._pix, source)
        elif self.name:
            draw_record(p, r, current_theme(), sum(map(ord, self.name)) % 180)
        else:
            _draw_mini_cover(p, self.rect(), None)
        p.end()


def short_label(text, role):
    label = bind(ElidedLabel(), text, 'set_full_text')
    label.setObjectName(role)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    bind(label, text, 'setToolTip')
    return label


class RowButton(HoverMotion, QPushButton):
    """Символы действий не зависят от набора глифов выбранного шрифта."""
    def __init__(self, symbol, tip=None):
        super().__init__(symbol)
        self.setObjectName("RowAction")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tip:
            bind(self, tip, 'setToolTip')
            bind(self, tip, 'setAccessibleName')

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(self.width()/2, self.height()/2)
        theme = current_theme()
        symbol = self.text()
        active = symbol == "★"
        color = theme["accent_hi"] if self.underMouse() else theme["accent"]
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(translucent(color, 82 if self.isDown() else (34 if active else 0) + 40*self.hover))
        p.drawRoundedRect(QRectF(-15,-15,30,30), 10, 10)
        p.setPen(QPen(translucent(color, 255 if active else 175+80*self.hover),
                      1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        if symbol in ("★", "☆"):
            p.setBrush(QColor(color) if active else Qt.BrushStyle.NoBrush)
            star = QPainterPath(QPointF(0, -8))
            for i in range(1, 10):
                r = 3.9 if i%2 else 8
                star.lineTo(r*math.sin(i*math.pi/5), -r*math.cos(i*math.pi/5))
            star.closeSubpath()
            p.drawPath(star)
        elif symbol == "⤢":
            for angle in (0, 180):
                p.rotate(angle)
                p.drawLine(2, -2, 7, -7)
                p.drawLine(1, -7, 7, -7)
                p.drawLine(7, -1, 7, -7)
        else:
            if symbol == "✕":
                p.rotate(45)
            p.drawLine(-6, 0, 6, 0)
            if symbol != "−":
                p.drawLine(0, -6, 0, 6)
        p.end()


class StarButton(RowButton):
    """Перепроверяет диск при наведении, в том числе после внешнего удаления."""
    def __init__(self, owner, track):
        super().__init__("☆")
        from library_store import identity
        self.owner = owner
        self.track = track
        self.key = identity(track["url"])
        owner.copy_status_changed.connect(self.refresh)
        self.refresh()

    def refresh(self, key=""):
        if key and key != self.key:
            return
        from common import find_downloaded_track
        url = self.track["url"]
        starred = self.owner.is_starred(url)
        self.setText("★" if starred else "☆")
        if not starred:
            tip = tr("В избранное и скачать")
        elif find_downloaded_track(url, self.track.get("id", "")):
            tip = tr("Локальная копия скачана\nСнять звезду и удалить скачанную копию")
        elif self.owner.download_pending(self.key):
            tip = tr("В избранном (скачивается...)")
        else:
            tip = tr("В избранном (не скачан)")
        bind(self, tip, 'setToolTip')
        bind(self, tip, 'setAccessibleName')

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            self.refresh()
        return super().event(event)


class MenuCombo(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(translucent(current_theme()["text"], 185), 1.5,
                      Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.translate(self.width()-14, self.height()/2)
        p.drawLine(-4, -2, 0, 2)
        p.drawLine(0, 2, 4, -2)
        p.end()


from catalog import artist_name


def link_label(label, action):
    label.setCursor(Qt.CursorShape.PointingHandCursor)
    label.setStyleSheet("QLabel:hover { text-decoration: underline; }")

    def press(event):
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            action()

    label.mousePressEvent = press
    return label


class SongCard(GlassCard):
    def build_row(self, pixmap):
        data = self.data
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(12)
        self.number = QLabel()
        self.number.setFixedWidth(32)
        self.number.setObjectName("Tiny")
        self.number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.number)
        self.cover = Artwork(48, pixmap)
        lay.addWidget(self.cover)
        text = QVBoxLayout()
        text.setSpacing(1)
        text.addWidget(short_label(data["title"], "TrackTitle"))
        name = artist_name(data["uploader"])
        artist = short_label(name or tr("Неизвестный исполнитель"), "TrackArtist")
        if name:
            link_label(artist, lambda: self.owner.open_profile(data))
        text.addWidget(artist)
        lay.addLayout(text, 1)
        source = bind(QLabel(), _source_label(data["source"]))
        source.setObjectName("SourceBadge")
        source.setAlignment(Qt.AlignmentFlag.AlignCenter)
        source.setFixedHeight(26)
        lay.addWidget(source)
        duration = QLabel(_format_entry_duration(data) or "—")
        duration.setObjectName("Time")
        duration.setFixedWidth(76)
        duration.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(duration)
        self.refresh_playing(self.owner._playing_url)
        return lay

    def refresh_playing(self, playing_url):
        status = bool(playing_url and self.data["url"] == playing_url)
        if self.number.text() and self.playing == status:
            return
        self.playing = self.data["playing"] = status
        self.item.setData(Qt.ItemDataRole.UserRole, self.data)
        bind(self.number, "▶" if status else str(self.data["index"]+1))
        self.number.setObjectName("PlayingNumber" if status else "Tiny")
        self.number.style().polish(self.number)
        self.update()

    def refresh_cover(self, pm):
        self.cover.setPixmap(pm)


class TrackDelegate(QStyledItemDelegate):
    ROW_HEIGHT = 66

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self._active_index = None
        self._bars = QVariantAnimation(self)
        self._bars.setStartValue(0.)
        self._bars.setEndValue(math.tau)
        self._bars.setDuration(6000)
        self._bars.setLoopCount(-1)
        self._bars.valueChanged.connect(self._update_cover)

    def set_playing(self, playing):
        state = self._bars.state()
        if playing:
            if state == QAbstractAnimation.State.Paused:
                self._bars.resume()
            elif state == QAbstractAnimation.State.Stopped:
                self._bars.start()
        elif state == QAbstractAnimation.State.Running:
            self._bars.pause()

    @staticmethod
    def _art_rect(rect):
        return QRect(rect.left()+10, rect.top()+(rect.height()-42)//2, 42, 42)

    def _update_cover(self, phase):
        view = self.owner.track_list
        index = self._active_index
        if (not view.isVisible() or index is None or not index.isValid()
                or (index.data(Qt.ItemDataRole.UserRole) or {}).get("url") != self.owner._playing_url):
            return
        art = self._art_rect(view.visualRect(QModelIndex(index)))
        view.viewport().update(art.adjusted(-1, -1, 1, 1))

    def sizeHint(self, option, index):
        return QSize(80, self.ROW_HEIGHT)

    @safe_paint
    def paint(self, painter, option, index):
        data = index.data(Qt.ItemDataRole.UserRole) or {}
        rect = option.rect
        theme = current_theme()
        playing = bool(data.get("url")) and data["url"] == self.owner._playing_url
        view = self.owner.track_list
        hover = view.level(index.row())
        painter.save()
        paint_card(painter, rect.adjusted(0, 3, -4, -3), hover, playing,
                   bool(option.state & QStyle.StateFlag.State_Selected))
        art = self._art_rect(rect)
        _draw_mini_cover(painter, art, data.get("thumb"))
        if playing:
            if self._active_index != index:
                self._active_index = QPersistentModelIndex(index)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(translucent(theme["bg"], 210))
            painter.drawRoundedRect(QRectF(art), 8, 8)
            painter.setBrush(QColor(theme["accent"]))
            center = QRectF(art).center()
            phase = self._bars.currentValue()
            # Целые частоты замыкают цикл без скачка высоты.
            for i, frequency in enumerate((8, 11, 9, 7)):
                h = 14 + 6*math.sin(frequency*phase + 2*i) + 3*math.sin(13*phase + i)
                x = center.x() + (i-1.5)*6
                painter.drawRoundedRect(QRectF(x-1.5, center.y()-h/2, 3, h), 1.5, 1.5)

        close = close_rect_for(rect)
        align = Qt.AlignmentFlag.AlignVCenter
        font = QFont(option.font)
        font.setPointSizeF(9)
        painter.setFont(font)
        painter.setPen(translucent(theme["text"], 175))
        duration = _format_entry_duration(data)
        end = close.left()
        if duration:
            width = painter.fontMetrics().horizontalAdvance(duration)+8
            painter.drawText(QRect(end-width, rect.y(), width, rect.height()),
                             align | Qt.AlignmentFlag.AlignRight, duration)
            end -= width
        for line, value in enumerate((data.get("title") or tr("Без названия"),
                                      artist_name(data.get("uploader")) or _source_label(data.get("source")))):
            font.setPointSizeF(10 if not line else 9)
            font.setBold(not line)
            painter.setFont(font)
            painter.setPen(translucent(theme["accent"] if playing and not line else theme["text"],
                                       255 if not line else 176))
            box = QRect(art.right()+12, rect.top()+10+line*22, max(1,end-art.right()-18), 22)
            painter.drawText(box, align | Qt.AlignmentFlag.AlignLeft,
                             painter.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, box.width()))
        painter.setPen(QPen(translucent(theme["text"], 100+hover*130), 1.6))
        for flip in (-1, 1):
            painter.drawLine(close.center()+QPoint(-4, -4*flip), close.center()+QPoint(4, 4*flip))
        painter.restore()


class BaseListWidget(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.viewport().setAutoFillBackground(False)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setUniformItemSizes(True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    def wheelEvent(self, event):
        """Плавная прокрутка колёсиком; не перехватывается дочерними виджетами."""
        bar = self.verticalScrollBar()
        if bar is not None and bar.maximum() > 0:
            super().wheelEvent(event)
            event.accept()
        else:
            event.ignore()


class SearchListWidget(BaseListWidget):
    star_clicked = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._star_row = -1
        self._empty_text = ""

    def set_empty_text(self, text=""):
        self._empty_text = text or ""
        self.viewport().update()

    @safe_paint
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.count() == 0 and self._empty_text:
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            color = QColor(current_theme()["text"])
            color.setAlpha(135)
            painter.setPen(color)
            font = QFont(self.font())
            font.setPointSize(11)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            opt = QTextOption(Qt.AlignmentFlag.AlignCenter)
            opt.setWrapMode(QTextOption.WrapMode.WordWrap)
            painter.drawText(
                QRectF(self.viewport().rect().adjusted(16, 16, -16, -16)),
                self._empty_text,
                opt,
            )
            painter.end()

    def _star_hit(self, event):
        """Возвращает (index, data), если нажатие пришлось по звёздочке."""
        if event.button() != Qt.MouseButton.LeftButton:
            return None
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        if not index.isValid():
            return None
        data = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, dict) or not data.get("url"):
            return None
        if not star_rect_for(self.visualRect(index)).contains(pos):
            return None
        return index, data

    def mousePressEvent(self, event):
        hit = self._star_hit(event)
        if hit is not None:
            index, data = hit
            self._star_row = index.row()
            self.star_clicked.emit(data)
            event.accept()
            return
        self._star_row = -1
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._star_row >= 0:
            self._star_row = -1
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self._star_hit(event) is not None:
            self._star_row = -1
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def focusOutEvent(self, event):
        self._star_row = -1
        super().focusOutEvent(event)

    def mouseMoveEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        over_star = False
        if index.isValid():
            data = index.data(Qt.ItemDataRole.UserRole)
            if isinstance(data, dict) and data.get("url"):
                over_star = star_rect_for(self.visualRect(index)).contains(event.position().toPoint())
        self.viewport().setCursor(
            Qt.CursorShape.PointingHandCursor if over_star else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)


class TrackListWidget(BaseListWidget):
    play_requested = pyqtSignal(int)
    delete_requested = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current_hover = self._last_hover = -1
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(150)
        self._fade.setStartValue(0.)
        self._fade.setEndValue(1.)
        self._fade.valueChanged.connect(lambda _: self.viewport().update())
        self.entered.connect(lambda index: self._hover_row(index.row()))
        self.viewportEntered.connect(lambda: self._hover_row(-1))
        self.verticalScrollBar().valueChanged.connect(lambda _: self._hover_row(-1))

    def _hover_row(self, row):
        if row != self._current_hover:
            self._last_hover, self._current_hover = self._current_hover, row
            self._fade.stop()
            self._fade.start()

    def level(self, row):
        if row == self._current_hover:
            return self._fade.currentValue()
        return 1-self._fade.currentValue() if row == self._last_hover else 0

    def leaveEvent(self, event):
        self._hover_row(-1)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        if index.isValid() and event.button() == Qt.MouseButton.LeftButton:
            if close_rect_for(self.visualRect(index)).contains(event.position().toPoint()):
                self.delete_requested.emit(index.row())
                event.accept()
                return
            data = index.data(Qt.ItemDataRole.UserRole)
            rect = self.visualRect(index)
            point = event.position().toPoint()
            if (data and data.get("uploader") and rect.top()+32 <= point.y() < rect.top()+54
                    and self.itemDelegate()._art_rect(rect).right()+12 <= point.x() < rect.right()-85):
                event.accept()
                self.window().open_profile(data)
                return
            super().mousePressEvent(event)
            self.play_requested.emit(index.row())
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            row = self.currentRow()
            if row >= 0:
                self.delete_requested.emit(row)
                return
        super().keyPressEvent(event)


class HotkeyCapture(QPushButton):
    """Кнопка-перехватчик: кликнул и нажал нужную клавишу."""

    def __init__(self, value, parent=None):
        super().__init__(parent)
        self.setObjectName("Hotkey")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(150)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._value = value or ""
        self._capturing = False
        bind(self, key_display(self._value))
        self.setProperty("capturing", "False")
        self.clicked.connect(self.start_capture)

    def value(self):
        return self._value

    def set_value(self, value):
        self._value = value or ""
        bind(self, key_display(self._value))

    def _set_capturing(self, state):
        self._capturing = state
        self.setProperty("capturing", "True" if state else "False")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def start_capture(self):
        self._set_capturing(True)
        bind(self, tr("Нажмите клавишу…"))
        self.setFocus()

    def keyPressEvent(self, event):
        if not self._capturing:
            super().keyPressEvent(event)
            return
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Shift, Qt.Key.Key_Control,
                           Qt.Key.Key_Alt, Qt.Key.Key_Meta):
            self._set_capturing(False)
            bind(self, key_display(self._value))
            return
        name = qt_key_to_name(event)
        if name:
            self._value = name
            self._set_capturing(False)
            bind(self, key_display(name))
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        if self._capturing:
            self._set_capturing(False)
            bind(self, key_display(self._value))
        super().focusOutEvent(event)


class WaveButton(QPushButton):
    """Кнопка «Моя волна» в чистом стиле Velvet Minimal."""
    pass


class IconButton(QPushButton):
    """
    Кнопка с чистой векторной графикой (Velvet Minimal + сатанинский круг на закрытии).
    """

    def __init__(self, kind, size=30, parent=None, object_name="IconBtn",
                 icon_color=None, stroke=1.6):
        super().__init__(parent)
        self._kind = kind
        self._icon_color = icon_color
        self._stroke = stroke
        self._spinner_angle = 0
        self._hover_level = 0.0
        self._active = False
        self._hover_anim = QPropertyAnimation(self, b"hoverLevel", self)
        self._hover_anim.setDuration(150)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._spinner_timer = QTimer(self)
        self._spinner_timer.setInterval(70)
        self._spinner_timer.timeout.connect(self._tick_spinner)
        self._close_angle = 0.0
        self._close_timer = QTimer(self)
        self._close_timer.setInterval(16)
        self._close_timer.timeout.connect(self._tick_close_spin)
        self._close_reset_anim = QPropertyAnimation(self, b"closeAngle", self)
        self._close_reset_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.setObjectName(object_name)
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def get_hover_level(self):
        return self._hover_level

    def set_hover_level(self, value):
        self._hover_level = float(value)
        self.update()

    hoverLevel = pyqtProperty(float, get_hover_level, set_hover_level)

    def _animate_hover(self, target):
        self._hover_anim.stop()
        self._hover_anim.setStartValue(float(self._hover_level))
        self._hover_anim.setEndValue(float(target))
        self._hover_anim.start()

    def get_close_angle(self):
        return self._close_angle

    def set_close_angle(self, value):
        self._close_angle = float(value) % 360.0
        self.update()

    closeAngle = pyqtProperty(float, get_close_angle, set_close_angle)

    def _tick_close_spin(self):
        self._close_angle = (self._close_angle + 4.5) % 360.0
        self.update()

    def enterEvent(self, event):
        self._animate_hover(1.0)
        if self._kind == "close":
            self._close_reset_anim.stop()
            if not self._close_timer.isActive():
                self._close_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_hover(0.0)
        if self._kind == "close":
            self._close_timer.stop()
            rem = (360.0 - self._close_angle) % 360.0
            if rem > 0.5:
                self._close_reset_anim.stop()
                self._close_reset_anim.setDuration(max(120, min(420, int(rem * 1.4))))
                self._close_reset_anim.setStartValue(float(self._close_angle))
                self._close_reset_anim.setEndValue(360.0)
                self._close_reset_anim.start()
            else:
                self._close_angle = 0.0
                self.update()
        super().leaveEvent(event)

    def mode(self):
        return self._kind

    def set_mode(self, mode):
        if mode == self._kind:
            return
        self._kind = mode
        if mode == "loading":
            self._spinner_timer.start()
        else:
            self._spinner_timer.stop()
            self._spinner_angle = 0
        self.update()

    def _tick_spinner(self):
        self._spinner_angle = (self._spinner_angle + 30) % 360
        self.update()

    def set_active(self, active):
        self._active = bool(active)
        self.update()

    def is_active(self):
        return self._active

    @safe_paint
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        theme = current_theme()
        level = max(0.0, min(1.0, self._hover_level))
        w, h = float(self.width()), float(self.height())
        cx, cy = w / 2.0, h / 2.0
        size = float(max(1, min(self.width(), self.height())))

        prefs = getattr(self, "preferences", {})
        style = prefs.get("style", "round")
        if style in ("minimal", "outline"):
            painter.setBrush(translucent(theme["accent"], 70 if self.isDown() else
                                         (35 if self._active else 0) + 32*level))
            painter.setPen(QPen(QColor(theme["accent_hi"]), 1.5)
                           if style == "outline" else Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRectF(1, 1, w-2, h-2), 9, 9)
        elif self.objectName() == "PlayBtn":
            r = min(w, h) / 2.0 - 1.5
            base = QColor(theme["accent"])
            hi = QColor(theme["accent_hi"])
            fill = QColor(
                int(base.red() + (hi.red() - base.red()) * 0.45 * level),
                int(base.green() + (hi.green() - base.green()) * 0.45 * level),
                int(base.blue() + (hi.blue() - base.blue()) * 0.45 * level),
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill.darker(112) if self.isDown() else fill)
            if style == "square":
                painter.drawRect(QRectF(1, 1, w-2, h-2))
            else:
                painter.drawEllipse(QPointF(cx, cy), r, r)
        elif self.isEnabled():
            radius = min(w, h) / 2.0 if self.objectName() == "Transport" else 9.0
            if style == "square":
                radius = 0
            alpha = 95 if self.isDown() else (54 if self._active else 15) + 32*level
            painter.setBrush(translucent(theme["accent"], alpha))
            cfg = get_config()
            borders = cfg is None or cfg.data.get("panel_borders", True)
            painter.setPen(QPen(translucent(theme["accent_hi"], alpha), 1)
                           if borders else Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRectF(.5, .5, w-1, h-1), radius, radius)

        if self._icon_color:
            color = QColor(self._icon_color)
        elif self.objectName() == "PlayBtn" and style not in ("minimal", "outline"):
            color = QColor(theme["accent_text"])
        else:
            color = QColor(theme["accent_hi"] if self._active or level > .1 else theme["accent"])
        if not self.isEnabled():
            color.setAlpha(80)

        painter.setPen(QPen(color, self._stroke, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)

        kind = self._kind
        symbol = prefs.get("icon."+("repeat" if kind == "repeat1" else kind))
        if symbol:
            if not self.isEnabled():
                painter.setOpacity(.4)
            draw_symbol(painter, self.rect().adjusted(3, 2, -3, -2), symbol, size*.54)
            if kind == "repeat1":
                draw_symbol(painter, QRectF(w-12, h-13, 11, 12), "1", 10)
        elif kind in ("favorite", "broken_star"):
            painter.translate(cx, cy)
            star = QPainterPath(QPointF(0, -12))
            for i in range(1, 10):
                r = 5.7 if i % 2 else 12
                star.lineTo(r * math.sin(i * math.pi / 5), -r * math.cos(i * math.pi / 5))
            star.closeSubpath()
            if kind == "broken_star":
                crack = QPainterPath(QPointF(2, -13))
                for x, y in ((-2, 0), (1, 0), (-3, 12), (0, 12), (4, -2), (1, -2), (5, -13)):
                    crack.lineTo(x, y)
                crack.closeSubpath()
                painter.fillPath(star.subtracted(crack), color)
            else:
                if self._active:
                    painter.setBrush(color)
                painter.drawPath(star)
        elif kind == "play":
            self._draw_play(painter, cx, cy, size, color)
        elif kind == "pause":
            self._draw_pause(painter, cx, cy, size, color)
        elif kind == "prev":
            self._draw_skip(painter, cx, cy, size, color, backward=True)
        elif kind == "next":
            self._draw_skip(painter, cx, cy, size, color, backward=False)
        elif kind == "loading":
            self._draw_spinner(painter, cx, cy, size, color)
        elif kind == "filters":
            for y, x in ((-6, -3), (0, 4), (6, -1)):
                painter.drawLine(QPointF(cx - 9, cy + y), QPointF(cx + x - 2, cy + y))
                painter.drawLine(QPointF(cx + x + 2, cy + y), QPointF(cx + 9, cy + y))
                painter.drawEllipse(QPointF(cx + x, cy + y), 2, 2)
        elif kind == "gear":
            self._draw_gear(painter, cx, cy, size, color)
        elif kind == "trash":
            self._draw_trash(painter, cx, cy, size, color)
        elif kind == "plus":
            r = size * 0.16
            painter.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))
            painter.drawLine(QPointF(cx, cy - r), QPointF(cx, cy + r))
        elif kind == "close":
            self._draw_close(painter, cx, cy, size, color, self._close_angle)
        elif kind == "minimize":
            painter.drawLine(QPointF(cx - size * 0.15, cy), QPointF(cx + size * 0.15, cy))
        elif kind == "maximize":
            painter.drawRoundedRect(QRectF(cx - size * 0.14, cy - size * 0.14,
                                           size * 0.28, size * 0.28), 2.5, 2.5)
        elif kind == "restore":
            painter.drawRoundedRect(QRectF(cx - size * 0.17, cy - size * 0.09,
                                           size * 0.21, size * 0.21), 2.0, 2.0)
            painter.drawLine(QPointF(cx - size * 0.08, cy - size * 0.17),
                             QPointF(cx + size * 0.15, cy - size * 0.17))
            painter.drawLine(QPointF(cx + size * 0.15, cy - size * 0.17),
                             QPointF(cx + size * 0.15, cy + size * 0.06))
        elif kind == "mini":
            painter.drawRoundedRect(QRectF(cx - size * 0.19, cy - size * 0.15,
                                           size * 0.38, size * 0.30), 3, 3)
            painter.drawRoundedRect(QRectF(cx + size * 0.00, cy + size * 0.01,
                                           size * 0.17, size * 0.12), 1.5, 1.5)
        elif kind == "shuffle":
            self._draw_shuffle(painter, cx, cy, size, color)
        elif kind == "repeat":
            self._draw_repeat(painter, cx, cy, size, color, one=False)
        elif kind == "repeat1":
            self._draw_repeat(painter, cx, cy, size, color, one=True)
        elif kind == "mic":
            self._draw_mic(painter, cx, cy, size, color)
        painter.end()

    @staticmethod
    def _draw_play(painter, cx, cy, size, color):
        half_h = size * 0.17
        width = size * 0.29
        half_w = width * 0.5
        path = QPainterPath()
        path.moveTo(cx - half_w, cy - half_h)
        path.lineTo(cx - half_w, cy + half_h)
        path.lineTo(cx + half_w, cy)
        path.closeSubpath()
        painter.save()
        painter.setPen(QPen(color, 2.4, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(color)
        painter.drawPath(path)
        painter.restore()

    @staticmethod
    def _draw_pause(painter, cx, cy, size, color):
        bar_w = max(3.4, size * 0.095)
        gap = size * 0.10
        half_h = size * 0.19
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(cx - gap / 2 - bar_w, cy - half_h, bar_w, half_h * 2),
                                bar_w / 2, bar_w / 2)
        painter.drawRoundedRect(QRectF(cx + gap / 2, cy - half_h, bar_w, half_h * 2),
                                bar_w / 2, bar_w / 2)
        painter.restore()

    @staticmethod
    def _draw_skip(painter, cx, cy, size, color, backward):
        half_h = size * 0.145
        width = size * 0.16
        bar_w = size * 0.07
        gap = size * 0.06
        total = width + gap + bar_w
        left = cx - total / 2
        path = QPainterPath()
        if backward:
            bar_x = left
            path.moveTo(left + total, cy - half_h)
            path.lineTo(left + total, cy + half_h)
            path.lineTo(left + bar_w + gap, cy)
        else:
            bar_x = left + total - bar_w
            path.moveTo(left, cy - half_h)
            path.lineTo(left, cy + half_h)
            path.lineTo(left + width, cy)
        path.closeSubpath()
        painter.save()
        painter.setPen(QPen(color, 1.8, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(color)
        painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(bar_x, cy - half_h * 1.1, bar_w, half_h * 2.2),
                                bar_w / 2, bar_w / 2)
        painter.restore()

    def _draw_spinner(self, painter, cx, cy, size, color):
        radius = size * 0.20
        rect = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
        pen = QPen(color, max(2.2, self._stroke * 1.4),
                   Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.save()
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(rect, -self._spinner_angle * 16, 260 * 16)
        painter.restore()

    @staticmethod
    def _draw_gear(painter, cx, cy, size, color):
        painter.save()
        pen = QPen(color, 1.45, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        w = size * 0.20
        dy = size * 0.14
        dots = (-w * 0.45, w * 0.45, -w * 0.05)
        for row_idx, y_off in enumerate((-dy, 0.0, dy)):
            y = cy + y_off
            kx = cx + dots[row_idx]
            kr = 1.9
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if kx - kr - 1.2 > cx - w:
                painter.drawLine(QPointF(cx - w, y), QPointF(kx - kr - 1.2, y))
            if kx + kr + 1.2 < cx + w:
                painter.drawLine(QPointF(kx + kr + 1.2, y), QPointF(cx + w, y))
            painter.setBrush(color)
            painter.drawEllipse(QPointF(kx, y), kr, kr)
        painter.restore()

    @staticmethod
    def _draw_trash(painter, cx, cy, size, color):
        painter.save()
        r = size * 0.145
        pen = QPen(color, 1.65, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(QPointF(cx - r, cy - r), QPointF(cx + r, cy + r))
        painter.drawLine(QPointF(cx + r, cy - r), QPointF(cx - r, cy + r))
        painter.restore()

    @staticmethod
    def _draw_mic(painter, cx, cy, size, color):
        """Векторный микрофон для кнопки «Текст песни»."""
        painter.save()
        pen = QPen(color, 1.6, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        w = size * 0.13
        painter.drawRoundedRect(
            QRectF(cx - w, cy - size * 0.30, w * 2, size * 0.30), w, w)
        r = size * 0.17
        arc_cy = cy - size * 0.11
        painter.drawArc(QRectF(cx - r, arc_cy - r, r * 2, r * 2), 0, 180 * 16)
        painter.drawLine(QPointF(cx, arc_cy + r), QPointF(cx, cy + size * 0.24))
        painter.drawLine(QPointF(cx - w, cy + size * 0.24),
                         QPointF(cx + w, cy + size * 0.24))
        painter.restore()

    @staticmethod
    def _draw_close(painter, cx, cy, size, color, angle=0.0):
        # Сатанинский круг (перевёрнутая пентаграмма в круге, крутится при наведении)
        painter.save()
        r = size * 0.30
        pen = QPen(color, 1.35, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), r, r)

        pts = []
        for i in range(5):
            ang = math.radians(90.0 + angle + i * 72.0)
            pts.append(QPointF(cx + math.cos(ang) * r, cy + math.sin(ang) * r))
        star = QPainterPath()
        order = (0, 2, 4, 1, 3, 0)
        star.moveTo(pts[order[0]])
        for idx in order[1:]:
            star.lineTo(pts[idx])
        painter.drawPath(star)
        painter.restore()

    @staticmethod
    def _draw_shuffle(painter, cx, cy, size, color):
        painter.save()
        pen = QPen(color, 1.8, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        r = size * 0.20
        painter.drawLine(QPointF(cx - r, cy - r), QPointF(cx + r, cy - r))
        painter.drawLine(QPointF(cx + r, cy + r), QPointF(cx - r, cy + r))
        painter.drawLine(QPointF(cx + r, cy - r), QPointF(cx - r, cy + r))
        painter.drawLine(QPointF(cx - r, cy - r), QPointF(cx + r, cy + r))
        ah = size * 0.07
        painter.drawLine(QPointF(cx + r, cy - r), QPointF(cx + r - ah, cy - r - ah))
        painter.drawLine(QPointF(cx + r, cy - r), QPointF(cx + r - ah, cy - r + ah))
        painter.drawLine(QPointF(cx - r, cy + r), QPointF(cx - r + ah, cy + r - ah))
        painter.drawLine(QPointF(cx - r, cy + r), QPointF(cx - r + ah, cy + r + ah))
        painter.restore()

    @staticmethod
    def _draw_repeat(painter, cx, cy, size, color, one=False):
        painter.save()
        pen = QPen(color, 1.8, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        r = size * 0.20
        rect = QRectF(cx - r, cy - r - size * 0.05, r * 2, r * 2)
        painter.drawArc(rect, 35 * 16, 290 * 16)
        ang = math.radians(35)
        px = cx + math.cos(ang) * r
        py = cy - size * 0.05 + math.sin(ang) * r
        ah = size * 0.09
        painter.drawLine(QPointF(px, py), QPointF(px + ah, py - ah * 0.6))
        painter.drawLine(QPointF(px, py), QPointF(px - ah * 0.4, py - ah))
        if one:
            f = QFont(painter.font())
            f.setPointSizeF(size * 0.20)
            f.setBold(True)
            painter.setFont(f)
            painter.drawText(QRectF(cx - size * 0.18, cy - size * 0.18,
                                    size * 0.36, size * 0.36),
                             Qt.AlignmentFlag.AlignCenter, "1")
        painter.restore()


class SpeakerIcon(QWidget):
    """Минималистичная векторная иконка динамика."""

    def __init__(self, parent=None, size=18):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    @safe_paint
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = QColor(current_theme()["text"])
        color.setAlpha(165)
        painter.setPen(QPen(color, 1.4, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        w = float(self.width())
        h = float(self.height())

        body = QPainterPath()
        body.moveTo(w * 0.16, h * 0.37)
        body.lineTo(w * 0.32, h * 0.37)
        body.lineTo(w * 0.50, h * 0.18)
        body.lineTo(w * 0.50, h * 0.82)
        body.lineTo(w * 0.32, h * 0.63)
        body.lineTo(w * 0.16, h * 0.63)
        body.closeSubpath()
        painter.drawPath(body)
        painter.drawArc(QRectF(w * 0.48, h * 0.32, w * 0.28, h * 0.36), -60 * 16, 120 * 16)
        painter.drawArc(QRectF(w * 0.54, h * 0.22, w * 0.38, h * 0.56), -55 * 16, 110 * 16)
        painter.end()


class TinkerBadge(QWidget):
    """Пиксельный Тинкер с шевелящейся трубкой и поднимающимся дымом."""

    _PALETTE = {
        ".": (0, 0, 0, 0),
        "K": (20, 12, 10, 255),
        "R": (96, 38, 12, 255),
        "O": (176, 82, 22, 255),
        "L": (226, 124, 38, 255),
        "Y": (245, 162, 66, 255),
        "E": (20, 42, 46, 255),
        "T": (44, 86, 92, 255),
        "C": (12, 152, 184, 255),
        "B": (54, 236, 255, 255),
        "W": (190, 255, 255, 255),
        "N": (42, 46, 82, 255),
        "S": (86, 90, 138, 255),
        "M": (142, 146, 194, 255),
        "H": (210, 210, 242, 255),
        "P": (48, 26, 14, 255),
    }

    _HEAD_SPRITE = [
        "..........KKKK..........",
        ".........KROORK.........",
        "........KROLLORK........",
        ".......KROLYYLORK.......",
        "......KROLLYYLLORK......",
        ".....KROLOOYYOOLORK.....",
        "....KRLOOLLLLLLOOLRK....",
        ".KE.ROOLLOOLLOOLLOOR.EK.",
        "KETTLCBBBCOLLOCBBBCLTTEK",
        "KETTLBWWBCOOOOCBWWBLTTEK",
        "KETTLBWWBCOOOOCBWWBLTTEK",
        "KETTOCBBBCOOOOCBBBCOTTEK",
        "KEETROOLLOORROOLLOORTEEK",
        "..K..ROOOOHHHHOOOOR..K..",
        "....KSSHHHHHHHHHHSSK....",
        "...KSMMMHHHHHHHHMMMSK...",
        "..KSMMMMMHHHHHHMMK......",
        "..NSMMMMNSMMMMSNMK......",
        "..NSMMNNSMMMMSNNK.......",
        "...NSN..NSMMSN..N.......",
        "...NN....NSSN...........",
        "..........NN............",
    ]

    _PIPE_SPRITE = [
        "PK.....",
        ".PPKRLK",
        "..PKLLK",
        "...KOOK",
        "...KRRK",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(40, 34)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._head_pm = self._build_pixmap(self._HEAD_SPRITE)
        self._pipe_pm = self._build_pixmap(self._PIPE_SPRITE)
        self._phase = 0.0
        self._tick = 0
        self._smoke = [
            {"x": 27.5, "y": 19.0, "vx": 0.14, "vy": -0.36, "life": 0.25, "sway": 0.4},
            {"x": 29.0, "y": 12.0, "vx": 0.16, "vy": -0.34, "life": 0.60, "sway": 2.1},
        ]
        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._step)
        self._timer.start()

    @classmethod
    def _build_pixmap(cls, rows):
        w, h = len(rows[0]), len(rows)
        img = QImage(w, h, QImage.Format.Format_RGBA8888)
        img.fill(Qt.GlobalColor.transparent)
        for y, row in enumerate(rows):
            for x, ch in enumerate(row):
                r, g, b, a = cls._PALETTE[ch]
                img.setPixelColor(x, y, QColor(r, g, b, a))
        return QPixmap.fromImage(img)

    def _step(self):
        self._phase += 0.11
        self._tick += 1

        scale = 1.1
        ox, oy = 2.0, 8.0
        mx = ox + 15.5 * scale
        my = oy + 16.0 * scale
        pipe_dy = math.sin(self._phase) * 1.1

        if self._tick % 14 == 0:
            self._smoke.append({
                "x": mx + 5.2 * scale + random.uniform(-0.6, 0.6),
                "y": my + pipe_dy + 0.4 * scale,
                "vx": random.uniform(0.11, 0.19),
                "vy": random.uniform(-0.40, -0.31),
                "life": 0.0,
                "sway": random.uniform(0.0, 6.28),
            })

        alive = []
        for p in self._smoke:
            p["life"] += 0.028
            if p["life"] < 1.0:
                p["y"] += p["vy"]
                p["x"] += p["vx"] + math.sin(p["life"] * 8.0 + p["sway"]) * 0.20
                alive.append(p)
        self._smoke = alive[-10:]
        self.update()

    @safe_paint
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)

        scale = 1.1
        ox, oy = 2.0, 8.0
        head_w = self._head_pm.width() * scale
        head_h = self._head_pm.height() * scale
        painter.drawPixmap(QRectF(ox, oy, head_w, head_h), self._head_pm, QRectF(self._head_pm.rect()))

        # Трубка шевелится и слегка наклоняется от уголка рта
        mx = ox + 15.5 * scale
        my = oy + 16.0 * scale
        pipe_dy = math.sin(self._phase) * 1.1
        pipe_rot = math.sin(self._phase) * 5.0

        painter.save()
        painter.translate(mx, my + pipe_dy)
        painter.rotate(pipe_rot)
        pw = self._pipe_pm.width() * scale
        ph = self._pipe_pm.height() * scale
        painter.drawPixmap(QRectF(0.0, 0.0, pw, ph), self._pipe_pm, QRectF(self._pipe_pm.rect()))

        # Пульсирующий уголёк в чаше трубки
        glow = 0.5 + 0.5 * math.sin(self._phase)
        ember = QColor(255, 165, 55, int(130 + 115 * glow))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ember)
        painter.drawRect(QRectF(4.1 * scale, 0.7 * scale, 1.8 * scale, 0.9 * scale))
        painter.restore()

        # Поднимающийся дымок
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        for p in self._smoke:
            life = p["life"]
            fade = min(1.0, life / 0.16) * max(0.0, 1.0 - life)
            alpha = int(205 * fade)
            if alpha <= 4:
                continue
            sz = 2.2 + 2.4 * life
            smoke_col = QColor(218, 228, 245, alpha)
            painter.setBrush(smoke_col)
            painter.drawRoundedRect(QRectF(p["x"] - sz / 2.0, p["y"] - sz / 2.0, sz, sz),
                                    sz * 0.35, sz * 0.35)
        painter.end()


class TitleBar(QWidget):
    """Своя строка заголовка для безрамочного окна."""

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._drag_offset = None
        self.setFixedHeight(46)
        self.setObjectName("TitleBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#TitleBar { background: transparent; }")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(8)

        self.logo = QLabel()
        self.logo.setFixedSize(36, 36)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Чиби-Рей 36x36: берём исходный PNG (прозрачность + чёткие пиксели),
        # масштабируем под DPR экрана, чтобы не было «мыла».
        logo_pixmap = QPixmap(resource_path("icons", "rei_chibi.png"))
        if not logo_pixmap.isNull():
            dpr = self.devicePixelRatioF() or 1.0
            side = max(1, round(36 * dpr))
            logo_pixmap = logo_pixmap.scaled(
                side, side,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation)
            logo_pixmap.setDevicePixelRatio(dpr)
            self.logo.setPixmap(logo_pixmap)
        else:
            icon_pixmap = QIcon(resource_path("icon.ico")).pixmap(36, 36)
            if not icon_pixmap.isNull():
                self.logo.setPixmap(icon_pixmap)
            else:
                self.logo.setText("♪")
        self.logo.setToolTip(APP_NAME)
        layout.addWidget(self.logo)
        self.logo_text = QLabel()
        self.logo_text.setTextFormat(Qt.TextFormat.PlainText)
        self.logo_text.setMaximumWidth(195)
        self.logo_text.setObjectName("AppTitle")
        layout.addWidget(self.logo_text)

        self.round_eq = RoundEqualizer(5)
        bind(self.round_eq, tr("Эквалайзер"), 'setToolTip')
        layout.addWidget(self.round_eq)

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(0)
        title = QLabel(APP_NAME)
        title.setObjectName("AppTitle")
        subtitle = QLabel(APP_SUBTITLE)
        subtitle.setObjectName("AppSub")
        text_column.addWidget(title)
        text_column.addWidget(subtitle)
        layout.addLayout(text_column)

        self.tinker_badge = TinkerBadge(self)
        self.tinker_badge.setToolTip(APP_NAME)
        layout.addWidget(self.tinker_badge)
        self.badge_text = QLabel()
        self.badge_text.setTextFormat(Qt.TextFormat.PlainText)
        self.badge_text.setMaximumWidth(195)
        self.badge_text.setObjectName("AppTitle")
        layout.addWidget(self.badge_text)

        layout.addStretch(1)

        self.btn_settings = IconButton("gear", 30, object_name="IconBtn")
        bind(self.btn_settings, tr("Настройки"), 'setToolTip')
        self.btn_mini = IconButton("mini", 30, object_name="IconBtn")
        bind(self.btn_mini, tr("Мини-режим"), 'setToolTip')
        layout.addWidget(self.btn_settings)

        self.btn_min = IconButton("minimize", 30, object_name="WinBtn")
        bind(self.btn_min, tr("Свернуть"), 'setToolTip')
        self.btn_max = IconButton("maximize", 30, object_name="WinBtn")
        bind(self.btn_max, tr("Развернуть"), 'setToolTip')
        self.btn_close = IconButton("close", 30, object_name="CloseBtn")
        bind(self.btn_close, tr("Закрыть"), 'setToolTip')
        layout.addWidget(self.btn_min)
        layout.addWidget(self.btn_max)
        layout.addWidget(self.btn_close)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = (event.globalPosition().toPoint()
                                 - self._window.frameGeometry().topLeft())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if self._window.isMaximized():
                self._window.showNormal()
                self._drag_offset = QPoint(self._window.width() // 2, 22)
            self._window.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        self._window.toggle_maximize()
        super().mouseDoubleClickEvent(event)


def _build_dialog_artwork(kind="info", size=56):
    """Возвращает иллюстрацию для диалога: из icons/dialog_art.png или программно через QPainter."""
    dpr = 2.0
    pixel_size = int(size * dpr)

    art_file = resource_path("icons", "dialog_art.png")
    if os.path.exists(art_file):
        try:
            loaded = QPixmap(art_file)
            if not loaded.isNull():
                scaled = loaded.scaled(
                    pixel_size, pixel_size,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                out = QPixmap(pixel_size, pixel_size)
                out.fill(Qt.GlobalColor.transparent)
                out.setDevicePixelRatio(dpr)
                painter = QPainter(out)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                clip = QPainterPath()
                clip.addRoundedRect(QRectF(0, 0, size, size), 14, 14)
                painter.setClipPath(clip)
                src = QRect(
                    max(0, (scaled.width() - pixel_size) // 2),
                    max(0, (scaled.height() - pixel_size) // 2),
                    pixel_size,
                    pixel_size,
                )
                painter.drawPixmap(QRect(0, 0, size, size), scaled, src)
                painter.end()
                return out
        except Exception:
            pass

    theme = current_theme()
    accent = QColor(theme.get("accent", "#B46BFF"))
    accent_hi = QColor(theme.get("accent_hi", "#E3B8FF"))
    danger = QColor("#FF6B8B")

    pixmap = QPixmap(pixel_size, pixel_size)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(dpr)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    box = QRectF(1.0, 1.0, size - 2.0, size - 2.0)

    bg_grad = QLinearGradient(box.topLeft(), box.bottomRight())
    bg_grad.setColorAt(0.0, QColor("#25153A"))
    bg_grad.setColorAt(0.55, QColor("#170E27"))
    bg_grad.setColorAt(1.0, QColor("#0E0817"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(bg_grad)
    painter.drawRoundedRect(box, 14, 14)

    glow_color = QColor(danger if kind == "error" else accent)
    glow_color.setAlpha(95)
    aura = QRadialGradient(QPointF(size * 0.5, size * 0.48), size * 0.48)
    aura.setColorAt(0.0, glow_color)
    aura.setColorAt(1.0, QColor(0, 0, 0, 0))
    painter.setBrush(aura)
    painter.drawRoundedRect(box, 14, 14)

    sparkle_color = QColor(accent_hi)
    sparkle_color.setAlpha(170)
    painter.setBrush(sparkle_color)
    painter.drawEllipse(QPointF(size * 0.22, size * 0.24), 1.4, 1.4)
    painter.drawEllipse(QPointF(size * 0.80, size * 0.22), 1.8, 1.8)
    painter.drawEllipse(QPointF(size * 0.77, size * 0.78), 1.2, 1.2)

    cx = size / 2.0
    cy = size / 2.0

    ring_color = QColor(danger if kind in ("error", "confirm") else accent)
    ring_color.setAlpha(130)
    painter.setPen(QPen(ring_color, 1.6))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QPointF(cx, cy), size * 0.31, size * 0.31)

    fg_grad = QLinearGradient(QPointF(cx - 12, cy - 12), QPointF(cx + 12, cy + 12))
    if kind == "error":
        fg_grad.setColorAt(0.0, QColor("#FF8FA8"))
        fg_grad.setColorAt(1.0, danger)
    elif kind == "confirm":
        fg_grad.setColorAt(0.0, accent_hi)
        fg_grad.setColorAt(1.0, danger)
    else:
        fg_grad.setColorAt(0.0, accent_hi)
        fg_grad.setColorAt(1.0, accent)

    if kind == "error":
        pen = QPen(fg_grad, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(cx, cy - 8.0), QPointF(cx, cy + 2.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fg_grad)
        painter.drawEllipse(QPointF(cx, cy + 7.5), 1.8, 1.8)
    elif kind == "confirm":
        pen = QPen(fg_grad, 2.2, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(cx - 6.5, cy - 5.0, 13.0, 13.5), 2.5, 2.5)
        painter.drawLine(QPointF(cx - 9.0, cy - 5.0), QPointF(cx + 9.0, cy - 5.0))
        painter.drawLine(QPointF(cx - 3.2, cy - 8.0), QPointF(cx + 3.2, cy - 8.0))
        painter.drawLine(QPointF(cx - 2.3, cy - 1.5), QPointF(cx - 2.3, cy + 5.0))
        painter.drawLine(QPointF(cx + 2.3, cy - 1.5), QPointF(cx + 2.3, cy + 5.0))
    else:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fg_grad)
        painter.drawEllipse(QPointF(cx - 5.5, cy + 6.5), 3.6, 2.8)
        painter.drawEllipse(QPointF(cx + 5.5, cy + 4.5), 3.6, 2.8)
        pen = QPen(fg_grad, 2.2, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(QPointF(cx - 2.3, cy + 6.0), QPointF(cx - 2.3, cy - 7.5))
        painter.drawLine(QPointF(cx + 8.7, cy + 4.0), QPointF(cx + 8.7, cy - 9.5))
        painter.drawLine(QPointF(cx - 2.3, cy - 7.5), QPointF(cx + 8.7, cy - 9.5))

    border = QColor(danger if kind == "error" else accent)
    border.setAlpha(155)
    painter.setPen(QPen(border, 1.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(box, 14, 14)

    painter.end()
    return pixmap


class KeyokoDialog(QDialog):
    """Кастомное всплывающее окно в стиле тёмно-фиолетового интерфейса Keyoko Music."""

    def __init__(self, parent=None, title="", message="", kind="info",
                 placeholder="", initial_text="",
                 confirm_text="ОК", cancel_text="Отмена", destructive=False):
        super().__init__(parent)
        self.setObjectName("KeyokoDialog")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)

        self._kind = kind
        self._drag_offset = None
        self._centered = False
        self._input = None

        theme = current_theme()
        accent = QColor(theme.get("accent", "#B46BFF"))
        accent_hi = QColor(theme.get("accent_hi", "#E3B8FF"))
        accent_text = theme.get("accent_text", "#0D0617")
        popup_bg = theme.get("popup_bg", "#171021")
        text_color = theme.get("text", "#F1E8FF")
        text_dim = theme.get("text_dim", "rgba(241, 232, 255, 0.70)")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(0)

        self._card = QFrame(self)
        self._card.setObjectName("DialogCard")
        outer.addWidget(self._card)

        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(0, 0, 0, 16)
        card_layout.setSpacing(14)

        self._header = QWidget(self._card)
        self._header.setObjectName("DialogHeader")
        self._header.setFixedHeight(44)
        header_layout = QHBoxLayout(self._header)
        header_layout.setContentsMargins(18, 0, 10, 0)
        header_layout.setSpacing(8)

        self._title_lbl = QLabel(title or APP_NAME, self._header)
        self._title_lbl.setObjectName("DialogTitle")
        header_layout.addWidget(self._title_lbl, 1)

        self.btn_close = QPushButton("×", self._header)
        self.btn_close.setObjectName("DialogClose")
        self.btn_close.setFixedSize(28, 28)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bind(self.btn_close, tr("Закрыть"), 'setToolTip')
        self.btn_close.clicked.connect(self.reject)
        header_layout.addWidget(self.btn_close)

        card_layout.addWidget(self._header)

        body = QHBoxLayout()
        body.setContentsMargins(18, 2, 18, 0)
        body.setSpacing(14)

        art_label = QLabel(self._card)
        art_label.setFixedSize(56, 56)
        art_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        art_label.setPixmap(_build_dialog_artwork(kind=kind, size=56))
        body.addWidget(art_label, 0, Qt.AlignmentFlag.AlignTop)

        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(10)

        msg_lbl = QLabel(message, self._card)
        msg_lbl.setObjectName("DialogMessage")
        msg_lbl.setWordWrap(True)
        msg_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        right_col.addWidget(msg_lbl)

        if kind == "input":
            self._input = QLineEdit(self._card)
            self._input.setObjectName("DialogInput")
            bind(self._input, placeholder or tr("Введите текст…"), 'setPlaceholderText')
            if initial_text:
                self._input.setText(initial_text)
            self._input.setMinimumWidth(260)
            self._input.returnPressed.connect(self.accept)
            right_col.addWidget(self._input)

        body.addLayout(right_col, 1)
        card_layout.addLayout(body)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(18, 2, 18, 0)
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        self._cancel_btn = None
        if kind in ("input", "confirm"):
            self._cancel_btn = bind(QPushButton(self._card), tr(cancel_text or "Отмена"))
            self._cancel_btn.setObjectName("DialogSecondaryBtn")
            self._cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._cancel_btn.setMinimumWidth(96)
            self._cancel_btn.clicked.connect(self.reject)
            btn_row.addWidget(self._cancel_btn)

        self._ok_btn = bind(QPushButton(self._card), tr(confirm_text or "ОК"))
        self._ok_btn.setObjectName(
            "DialogDangerBtn" if destructive else "DialogPrimaryBtn")
        self._ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ok_btn.setMinimumWidth(96)
        self._ok_btn.setDefault(True)
        self._ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(self._ok_btn)

        card_layout.addLayout(btn_row)

        if kind == "input":
            self.setMinimumWidth(410)
            self.setMaximumWidth(470)
        else:
            self.setMinimumWidth(390)
            self.setMaximumWidth(500)

        border_rgb = "%d, %d, %d" % (accent.red(), accent.green(), accent.blue())
        self.setStyleSheet(f"""
            QDialog#KeyokoDialog {{
                background: transparent;
            }}
            QFrame#DialogCard {{
                background: {popup_bg};
                border: 1px solid rgba({border_rgb}, 0.45);
                border-radius: 16px;
            }}
            QWidget#DialogHeader {{
                background: rgba(255, 255, 255, 0.03);
                border-bottom: 1px solid rgba(255, 255, 255, 0.07);
                border-top-left-radius: 16px;
                border-top-right-radius: 16px;
            }}
            QLabel#DialogTitle {{
                color: {text_color};
                font-size: 10.5pt;
                font-weight: 700;
            }}
            QLabel#DialogMessage {{
                color: {text_dim};
                font-size: 9.5pt;
            }}
            QPushButton#DialogClose {{
                background: transparent;
                border: none;
                border-radius: 8px;
                color: {text_dim};
                font-size: 14pt;
                font-weight: 600;
                padding: 0px 0px 2px 0px;
            }}
            QPushButton#DialogClose:hover {{
                background: {accent_hi.name()};
                color: {accent_text};
            }}
            QLineEdit#DialogInput {{
                background: rgba(255, 255, 255, 0.06);
                border: 1px solid rgba({border_rgb}, 0.38);
                border-radius: 12px;
                padding: 9px 12px;
                color: {text_color};
            }}
            QLineEdit#DialogInput:focus {{
                background: rgba(255, 255, 255, 0.10);
                border: 1px solid rgba({border_rgb}, 0.85);
            }}
            QPushButton#DialogPrimaryBtn, QPushButton#DialogDangerBtn {{
                background: {accent.name()};
                border: 1px solid {accent.name()};
                border-radius: 12px;
                padding: 8px 16px;
                color: {accent_text};
                font-weight: 700;
            }}
            QPushButton#DialogPrimaryBtn:hover, QPushButton#DialogDangerBtn:hover {{
                background: {accent_hi.name()};
                border: 1px solid {accent_hi.name()};
            }}
            QPushButton#DialogSecondaryBtn {{
                background: rgba({border_rgb}, 0.12);
                border: 1px solid rgba({border_rgb}, 0.30);
                border-radius: 12px;
                padding: 8px 16px;
                color: {text_color};
            }}
            QPushButton#DialogSecondaryBtn:hover {{
                background: rgba({border_rgb}, 0.24);
                color: {accent_hi.name()};
            }}
            QPushButton#DialogPrimaryBtn:pressed, QPushButton#DialogDangerBtn:pressed,
            QPushButton#DialogSecondaryBtn:pressed, QPushButton#DialogClose:pressed {{
                background: {accent.name()};
                color: {accent_text};
            }}
        """)

    def input_text(self):
        return self._input.text() if self._input is not None else ""

    def _center_on_parent(self):
        self.adjustSize()
        anchor = self.parentWidget()
        if anchor is not None:
            anchor = anchor.window()
        if anchor is not None and anchor.isVisible():
            ref = anchor.frameGeometry()
        else:
            screen = QApplication.primaryScreen()
            ref = screen.availableGeometry() if screen else QRect(0, 0, 1280, 720)
        x = ref.center().x() - self.width() // 2
        y = ref.center().y() - self.height() // 2
        screen = QApplication.screenAt(ref.center()) or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = max(avail.left() + 8, min(x, avail.right() - self.width() - 8))
            y = max(avail.top() + 8, min(y, avail.bottom() - self.height() - 8))
        self.move(x, y)

    def _focus_input(self):
        if self._input is not None:
            self._input.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
            self._input.selectAll()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._centered:
            self._centered = True
            self._center_on_parent()
        self.raise_()
        self.activateWindow()
        if self._input is not None:
            QTimer.singleShot(0, self._focus_input)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._cancel_btn is not None and self._cancel_btn.hasFocus():
                self.reject()
            else:
                self.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            header_rect = QRect(self._header.mapTo(self, QPoint(0, 0)), self._header.size())
            if header_rect.contains(pos) and self.childAt(pos) is not self.btn_close:
                self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    @safe_paint
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        base = QRectF(self._card.geometry())
        if base.isValid():
            for step, alpha in ((6, 18), (4, 28), (2, 42)):
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(0, 0, 0, alpha))
                painter.drawRoundedRect(base.adjusted(-step, -step + 2, step, step + 2),
                                        16 + step * 0.5, 16 + step * 0.5)
        painter.end()

    @classmethod
    def get_text(cls, parent, title, message, placeholder="", initial_text=""):
        dlg = cls(
            parent=parent,
            title=title,
            message=message,
            kind="input",
            placeholder=placeholder,
            initial_text=initial_text,
            confirm_text=tr("ОК"),
            cancel_text=tr("Отмена"),
        )
        ok = dlg.exec() == QDialog.DialogCode.Accepted
        return dlg.input_text(), ok

    @classmethod
    def confirm(cls, parent, title, message, confirm_text="Да",
                cancel_text="Отмена", destructive=False):
        dlg = cls(
            parent=parent,
            title=title,
            message=message,
            kind="confirm",
            confirm_text=confirm_text,
            cancel_text=cancel_text,
            destructive=destructive,
        )
        return dlg.exec() == QDialog.DialogCode.Accepted

    @classmethod
    def show_message(cls, parent, title, message, kind="info", button_text="Понятно"):
        dlg = cls(
            parent=parent,
            title=title,
            message=message,
            kind=kind,
            confirm_text=button_text,
        )
        dlg.exec()


class ThemeCard(HoverMotion, QPushButton):
    def __init__(self, key):
        super().__init__()
        self.theme = THEMES[key]
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setFixedHeight(92)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        bind(self, tr("{}, {}", theme_label(self.theme), self.theme["font"]), 'setAccessibleName')
        bind(self, theme_hint(self.theme), 'setToolTip')

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        clip = QPainterPath()
        clip.addRoundedRect(r, 14, 14)
        p.setClipPath(clip)
        theme = self.theme
        atmosphere(p, r, theme)
        p.fillRect(r, QColor(0, 0, 0, int(72 - self.hover*38)))
        p.setPen(Qt.PenStyle.NoPen)
        for i, color in enumerate((*theme["lights"][:2], theme["accent"])):
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(19+i*16, 19), 6, 6)
        if self.isChecked():
            p.setBrush(QColor(theme["accent"]))
            x = self.width()-20
            p.drawEllipse(QPointF(x, 19), 9, 9)
            p.setPen(QPen(QColor(theme["accent_text"]), 2))
            p.drawLine(x-4, 19, x-1, 22)
            p.drawLine(x-1, 22, x+4, 16)
        for i, value in enumerate((theme_label(theme), theme["font"])):
            font = QFont(theme["font"])
            font.setPixelSize(14 if not i else 12)
            font.setBold(not i)
            p.setFont(font)
            p.setPen(translucent("#ffffff", 255 if not i else 200))
            box = QRect(13, 34+i*23, self.width()-24, 22)
            p.drawText(box, Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, box.width()))
        p.setClipping(False)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self.isChecked() or self.hasFocus():
            p.setPen(QPen(QColor(theme["accent"]), 2))
        else:
            p.setPen(QPen(translucent("#ffffff", 38+105*self.hover), 1))
        p.drawPath(clip)
        p.end()


class LanguageChoice(HoverMotion, QPushButton):
    """Keyboard-accessible buttons shared by onboarding and Settings."""

    def __init__(self, code, compact=False):
        super().__init__(code.upper() if compact else
                         {"ru": "RU (Русский)", "en": "EN (English)"}[code])
        self.setObjectName("LanguageChoice")
        self.setCheckable(compact)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoDefault(False)
        self.setAccessibleName({"ru": "Русский", "en": "English"}[code])
        width, height = (56, 34) if compact else (206, 78)
        self.setMinimumSize(width, height)
        self.compact = compact

    def paintEvent(self, event):
        theme = current_theme()
        active = self.isChecked() or self.isDown()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        radius = 10 if self.compact else 18
        p.setBrush(QColor(theme["accent"]) if active else
                   translucent(theme["accent"], 25 + self.hover * 49))
        p.setPen(QPen(translucent(theme["accent"], 255 if self.hasFocus()
                                  else 70 + 160 * self.hover), 2 if self.hasFocus() else 1))
        p.drawRoundedRect(r, radius, radius)
        font = QFont(theme["font"])
        font.setPixelSize(14 if self.compact else 20)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(theme["accent_text"] if active else theme["text"]))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())
        p.end()


class LanguageDialog(QDialog):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Выберите язык / Choose your language")
        self.setModal(True)
        self.setFixedWidth(572)
        theme = current_theme()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(34, 30, 34, 36)
        layout.setSpacing(18)
        for text, size, color in ((APP_NAME, 15, theme["accent"]),
                                  (self.windowTitle(), 21, theme["text"])):
            label = QLabel(text)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setStyleSheet(f"background: transparent; color: {color}; "
                                f"font: bold {size}px '{theme['font']}';")
            layout.addWidget(label)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.buttons = {}
        for code in ("ru", "en"):
            button = LanguageChoice(code)
            self.buttons[code] = button
            button.clicked.connect(lambda _, lang=code: self.choose(lang))
            row.addWidget(button)
        layout.addLayout(row)
        self.adjustSize()
        area = self.screen().availableGeometry()
        self.move(area.center() - self.rect().center())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        theme = current_theme()
        path = QPainterPath()
        path.addRoundedRect(rect, 24, 24)
        p.setClipPath(path)
        p.setOpacity(.90)
        atmosphere(p, rect, theme)
        p.setClipping(False)
        p.setPen(QPen(translucent(theme["accent"], 135), 1.5))
        p.drawPath(path)
        p.end()

    def choose(self, code):
        if not get_config().save_language(code):
            # A damaged or read-only library should still be usable.
            activate_language(code)
            KeyokoDialog.show_message(
                self, tr("Ошибка сохранения"),
                tr("Не удалось сохранить язык. Проверьте права на запись."), kind="error")
        self.accept()


def choose_initial_language():
    if get_config().data.get("language") in ("ru", "en"):
        return True
    return LanguageDialog().exec() == QDialog.DialogCode.Accepted


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        if parent is not None:
            timer = getattr(parent, "_config_save_timer", None)
            if timer is not None and timer.isActive():
                timer.stop()
                get_config().save()

        self.setObjectName("SettingsDialog")
        bind(self, tr("Настройки"), 'setWindowTitle')
        self.setModal(True)
        self.resize(848, min(780, self.screen().availableGeometry().height()-64))
        self.setMinimumSize(680, 530)
        self._theme_key = get_config().data.get("theme") or CURRENT_THEME_KEY
        self._bg_path = get_config().data.get("background")
        self._accent_key = get_config().data.get("accent", "auto") or "auto"
        self._panel_tint = get_config().data.get("panel_tint")
        self._panel_borders = bool(get_config().data.get("panel_borders", True))
        self._build_ui()
        self._original_appearance = {key: copy.deepcopy(get_config().data.get(key)) for key in (
            "background", "font_family", "font_size", "theme", "accent", "panel_tint",
            "panel_borders", "panel_transparency", "opacity", "dim")}
        self._original_proxy = get_config().data.get("proxy", "")
        self._preview_background = get_config().data.get("background")
        self._preview_proxy = self._original_proxy
        self._likes_thread = getattr(parent, "_likes_thread", None)
        if self._likes_thread is not None:
            self._watch_download(self._likes_thread)
        for signal in (self.font_combo.currentIndexChanged, self.size_spin.valueChanged,
                       self.dim_slider.valueChanged):
            signal.connect(self._preview_settings)
        self.opacity_slider.valueChanged.connect(self._on_opacity_slider_changed)
        self.panel_slider.valueChanged.connect(self._on_panel_slider_changed)

    def _preview_settings(self, *_):
        if not hasattr(self, "_original_appearance"):
            return
        get_config().data.update({
            "background": self._bg_path,
            "font_family": self.font_combo.currentData() or DEFAULT_FONT,
            "font_size": self.size_spin.value(),
            "theme": self._theme_key,
            "accent": self._accent_key,
            "panel_tint": self._panel_tint,
            "panel_borders": self._panel_borders,
            "panel_transparency": self.panel_slider.value(),
            "opacity": self.opacity_slider.value(),
            "dim": self.dim_slider.value(),
        })
        parent = self.parent()
        if hasattr(parent, "_apply_settings"):
            refresh = self._preview_background != self._bg_path
            parent._apply_settings(refresh_background=refresh)
            self._preview_background = self._bg_path

    def _on_opacity_slider_changed(self, value):
        self.opacity_value.setText(f"{value}%")
        if hasattr(self, "panel_slider"):
            target = 100 - int(value)
            if self.panel_slider.value() != target:
                self.panel_slider.blockSignals(True)
                self.panel_slider.setValue(target)
                self.panel_slider.blockSignals(False)
                self.panel_value.setText(f"{target}%")
        self._preview_settings()

    def _on_panel_slider_changed(self, value):
        self.panel_value.setText(f"{value}%")
        if hasattr(self, "opacity_slider"):
            target = 100 - int(value)
            if self.opacity_slider.value() != target:
                self.opacity_slider.blockSignals(True)
                self.opacity_slider.setValue(target)
                self.opacity_slider.blockSignals(False)
                self.opacity_value.setText(f"{target}%")
        self._preview_settings()

    def reject(self):
        if hasattr(self, "_original_appearance"):
            if hasattr(self, "customization"):
                from ui_customization import read_options
                self.parent().ui_options = read_options(get_config().data)
            get_config().data.update(copy.deepcopy(self._original_appearance))
            parent = self.parent()
            if hasattr(parent, "_apply_settings"):
                parent._apply_settings(refresh_background=(
                    self._preview_background != self._original_appearance.get("background")))
            if get_config().data.get("proxy", "") != self._original_proxy:
                get_config().data["proxy"] = self._original_proxy
                if hasattr(parent, "apply_proxy_settings"):
                    parent.apply_proxy_settings()
        super().reject()

    def _choose_language(self, code):
        if code != language() and not get_config().save_language(code, self._original_appearance):
            KeyokoDialog.show_message(self, tr("Ошибка сохранения"),
                                      tr("Не удалось сохранить язык. Проверьте права на запись."),
                                      kind="error")
        self._refresh_language()

    def _refresh_language(self):
        for code, button in self.language_buttons.items():
            button.setChecked(language() == code)
        blocked = self.font_combo.blockSignals(True)
        try:
            self.font_combo.setItemText(0, tr("Авто · ") + THEMES[self._theme_key]["font"])
            for index in range(1, self.font_combo.count()):
                self.font_combo.setItemText(index, font_label(self.font_combo.itemData(index)))
        finally:
            self.font_combo.blockSignals(blocked)
        for card in self.theme_cards.values():
            card.update()

    def _section(self, title):
        frame = QFrame()
        frame.setObjectName("Glass")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)
        label = bind(QLabel(), title)
        label.setObjectName("H2")
        layout.addWidget(label)
        return frame, layout

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(12)

        header = QHBoxLayout()
        title = bind(QLabel(), tr("Настройки"))
        title.setObjectName("H1")
        header.addWidget(title)
        header.addStretch(1)
        hint = bind(QLabel(), tr("Выбор темы меняет шрифт. Отмена вернёт прежний вид."))
        hint.setObjectName("Tiny")
        header.addWidget(hint)
        outer.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        scroll.setWidget(content)
        content.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 6, 0)
        column.setSpacing(12)

        language_panel = QFrame()
        language_panel.setObjectName("Glass")
        language_row = QHBoxLayout(language_panel)
        language_row.setContentsMargins(16, 10, 16, 10)
        caption = QLabel("Язык / Language")
        caption.setObjectName("H2")
        language_row.addWidget(caption)
        language_row.addStretch()
        self.language_buttons = {}
        for code in ("ru", "en"):
            button = LanguageChoice(code, compact=True)
            button.setChecked(code == language())
            button.clicked.connect(lambda _, lang=code: self._choose_language(lang))
            self.language_buttons[code] = button
            language_row.addWidget(button)
        column.addWidget(language_panel)

        themes, theme_layout = self._section(tr("Темы"))
        grid = QGridLayout()
        grid.setSpacing(10)
        self.theme_cards = {}
        for i, key in enumerate(THEME_ORDER):
            card = ThemeCard(key)
            self.theme_cards[key] = card
            card.setChecked(key == self._theme_key)
            card.clicked.connect(lambda checked, k=key: self._select_theme(k))
            grid.addWidget(card, i//4, i%4)
        theme_layout.addLayout(grid)
        column.addWidget(themes)

        # --- Внешний вид ---
        appearance, app_layout = self._section(tr("Внешний вид"))

        font_row = QHBoxLayout()
        font_row.setSpacing(10)
        font_caption = bind(QLabel(), tr("Шрифт интерфейса"))
        font_caption.setObjectName("Muted")
        font_caption.setFixedWidth(184)
        self.font_combo = MenuCombo()
        self.font_combo.addItem(tr("Авто · ") + THEMES[self._theme_key]["font"], "auto")
        self.font_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        families = init_app_fonts()
        for family in families:
            self.font_combo.addItem(font_label(family))
            index = self.font_combo.count() - 1
            self.font_combo.setItemData(index, family, Qt.ItemDataRole.UserRole)
            self.font_combo.setItemData(index, QFont(family, 11), Qt.ItemDataRole.FontRole)
        current_family = get_config().data.get("font_family") or DEFAULT_FONT
        if current_family in families:
            self.font_combo.setCurrentIndex(self.font_combo.findData(current_family))
        self.font_combo.currentTextChanged.connect(self._update_preview)
        font_row.addWidget(font_caption)
        font_row.addWidget(self.font_combo, 1)
        app_layout.addLayout(font_row)

        size_row = QHBoxLayout()
        size_row.setSpacing(10)
        size_label = bind(QLabel(), tr("Размер шрифта"))
        size_label.setObjectName("Muted")
        size_label.setFixedWidth(184)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(7, 20)
        self.size_spin.setValue(int(get_config().data.get("font_size", 10)))
        self.size_spin.setSuffix(" pt")
        self.size_spin.setFixedWidth(110)
        size_row.addWidget(size_label)
        size_row.addWidget(self.size_spin)
        size_row.addStretch(1)
        app_layout.addLayout(size_row)

        opacity_row = QHBoxLayout()
        opacity_row.setSpacing(10)
        opacity_label = bind(QLabel(), tr("Плотность панелей"))
        opacity_label.setObjectName("Muted")
        opacity_label.setFixedWidth(184)
        bind(opacity_label, tr("Управляет плотностью подложек и панелей поверх обоев"), 'setToolTip')
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(0, 100)
        self.opacity_slider.setValue(int(get_config().data.get("opacity", 100)))
        self.opacity_value = QLabel(f"{self.opacity_slider.value()}%")
        self.opacity_value.setObjectName("Tiny")
        self.opacity_value.setFixedWidth(44)
        opacity_row.addWidget(opacity_label)
        opacity_row.addWidget(self.opacity_slider, 1)
        opacity_row.addWidget(self.opacity_value)
        app_layout.addLayout(opacity_row)

        dim_row = QHBoxLayout()
        dim_row.setSpacing(10)
        dim_label = bind(QLabel(), tr("Затемнение обоев"))
        dim_label.setObjectName("Muted")
        dim_label.setFixedWidth(184)
        self.dim_slider = QSlider(Qt.Orientation.Horizontal)
        self.dim_slider.setRange(0, 85)
        self.dim_slider.setValue(int(get_config().data.get("dim", 35)))
        self.dim_value = QLabel(f"{self.dim_slider.value()}%")
        self.dim_value.setObjectName("Tiny")
        self.dim_value.setFixedWidth(44)
        self.dim_slider.valueChanged.connect(lambda v: self.dim_value.setText(f"{v}%"))
        dim_row.addWidget(dim_label)
        dim_row.addWidget(self.dim_slider, 1)
        dim_row.addWidget(self.dim_value)
        app_layout.addLayout(dim_row)

        borders_row = QHBoxLayout()
        borders_row.setSpacing(8)
        borders_caption = bind(QLabel(), tr("Рамки панелей"))
        borders_caption.setObjectName("Muted")
        borders_caption.setFixedWidth(184)
        bind(borders_caption, tr("Тонкие полупрозрачные рамки вокруг панелей, обложки и кнопок"), 'setToolTip')
        self.btn_borders_on = bind(QPushButton(), tr("Показывать"))
        self.btn_borders_on.setObjectName("Source")
        self.btn_borders_on.setCheckable(True)
        self.btn_borders_on.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_borders_on.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_borders_off = bind(QPushButton(), tr("Убрать"))
        self.btn_borders_off.setObjectName("Source")
        self.btn_borders_off.setCheckable(True)
        self.btn_borders_off.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_borders_off.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_borders_on.clicked.connect(lambda: self._set_panel_borders(True))
        self.btn_borders_off.clicked.connect(lambda: self._set_panel_borders(False))
        borders_row.addWidget(borders_caption)
        borders_row.addWidget(self.btn_borders_on)
        borders_row.addWidget(self.btn_borders_off)
        borders_row.addStretch(1)
        app_layout.addLayout(borders_row)

        self._sync_borders_buttons()

        self.preview = bind(QLabel(), tr("Keyoko Music    ·    Любимые треки    01:24 / 03:45"))
        self.preview.setWordWrap(True)
        self.preview.setObjectName("SubGlass")
        self.preview.setMargin(0)
        self.preview.setStyleSheet(
            "background: rgba(255,255,255,0.05); border-radius: 12px; padding: 12px;")
        app_layout.addWidget(self.preview)
        self._update_preview(self.font_combo.currentText())
        self.size_spin.valueChanged.connect(self._update_preview)

        column.addWidget(appearance)
        if hasattr(self.parent(), "ui_options"):
            from ui_customization import Editor
            section, layout = self._section(tr("Кастомизация интерфейса"))
            self.customization = Editor(self.parent(), KeyokoDialog.confirm)
            layout.addWidget(self.customization)
            column.addWidget(section)

        # --- Цвет и прозрачность ---
        look, look_layout = self._section(tr("Цвет и прозрачность"))

        current_theme_key = self._theme_key
        accent_row = QHBoxLayout()
        accent_row.setSpacing(8)
        accent_caption = bind(QLabel(), tr("Акцентный цвет"))
        accent_caption.setObjectName("Muted")
        accent_caption.setFixedWidth(184)
        accent_row.addWidget(accent_caption)
        self.accent_buttons = {}
        current_accent = get_config().data.get("accent", "auto") or "auto"
        for key, color, tooltip in ACCENT_PALETTE:
            dot = QPushButton()
            dot.setObjectName("AccentDot")
            dot.setFixedSize(26, 26)
            dot.setCheckable(True)
            dot.setCursor(Qt.CursorShape.PointingHandCursor)
            dot.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            bind(dot, tr(tooltip), 'setToolTip')
            dot.setProperty("accent_fill", color or "")
            fill = color or THEMES.get(current_theme_key, THEMES["gothic"])["accent"]
            self._style_accent_dot(dot, fill, current_theme_key)
            dot.clicked.connect(lambda _checked=False, k=key: self._select_accent(k))
            self.accent_buttons[key] = dot
            accent_row.addWidget(dot)
        accent_row.addStretch(1)
        look_layout.addLayout(accent_row)
        self._select_accent(current_accent)

        tint_row = QHBoxLayout()
        tint_row.setSpacing(10)
        tint_caption = bind(QLabel(), tr("Базовый цвет панелей"))
        tint_caption.setObjectName("Muted")
        tint_caption.setFixedWidth(184)
        self.btn_tint = QPushButton()
        self.btn_tint.setMinimumWidth(150)
        self.btn_tint.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tint.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bind(self.btn_tint, tr("Свой базовый цвет фона и стеклянных панелей"), 'setToolTip')
        self.btn_tint.clicked.connect(self.pick_panel_color)
        self.btn_tint_reset = bind(QPushButton(), tr("Как в теме"))
        self.btn_tint_reset.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_tint_reset.clicked.connect(self.reset_panel_color)
        tint_row.addWidget(tint_caption)
        tint_row.addWidget(self.btn_tint)
        tint_row.addWidget(self.btn_tint_reset)
        tint_row.addStretch(1)
        look_layout.addLayout(tint_row)
        self._update_tint_button()

        panel_row = QHBoxLayout()
        panel_row.setSpacing(10)
        panel_label = bind(QLabel(), tr("Прозрачность панелей"))
        panel_label.setObjectName("Muted")
        panel_label.setFixedWidth(184)
        bind(panel_label, tr("Чем выше значение, тем заметнее обои; тёмная подложка сохраняется для читаемости"), 'setToolTip')
        self.panel_slider = QSlider(Qt.Orientation.Horizontal)
        self.panel_slider.setRange(0, 100)
        self.panel_slider.setValue(int(get_config().data.get("panel_transparency", 0)))
        bind(self.panel_slider, tr("0% — плотные панели, 100% — максимальная стеклянность"), 'setToolTip')
        self.panel_value = QLabel(f"{self.panel_slider.value()}%")
        self.panel_value.setObjectName("Tiny")
        self.panel_value.setFixedWidth(44)
        panel_row.addWidget(panel_label)
        panel_row.addWidget(self.panel_slider, 1)
        panel_row.addWidget(self.panel_value)
        look_layout.addLayout(panel_row)

        panel_hint = bind(QLabel(), tr("100% — полностью прозрачные панели без прямоугольных подложек; 0% — плотная подложка."))
        panel_hint.setObjectName("Tiny")
        panel_hint.setWordWrap(True)
        look_layout.addWidget(panel_hint)

        column.addWidget(look)

        # --- Фон ---
        background, bg_layout = self._section(tr("Фон окна"))
        self.bg_label = bind(QLabel(), self._bg_display())
        self.bg_label.setObjectName("Muted")
        self.bg_label.setWordWrap(True)
        bg_layout.addWidget(self.bg_label)

        bg_buttons = QHBoxLayout()
        bg_buttons.setSpacing(8)
        btn_pick = bind(QPushButton(), tr("Выбрать видео или картинку"))
        btn_pick.clicked.connect(self.pick_background)
        btn_clear = bind(QPushButton(), tr("Убрать фон"))
        btn_clear.clicked.connect(self.clear_background)
        bg_buttons.addWidget(btn_pick)
        bg_buttons.addWidget(btn_clear)
        bg_buttons.addStretch(1)
        bg_layout.addLayout(bg_buttons)

        formats = bind(QLabel(), tr("Видео: mp4, mkv, webm, gif · Картинки: jpg, png, webp. Видео играет без звука и зациклено на весь фон окна."))
        formats.setObjectName("Tiny")
        formats.setWordWrap(True)
        bg_layout.addWidget(formats)
        column.addWidget(background)

        # --- Сеть / Подключение ---
        network, network_layout = self._section(tr("Сеть / Подключение"))
        proxy_row = QHBoxLayout()
        proxy_row.setSpacing(10)
        proxy_caption = bind(QLabel(), tr("Прокси-сервер"))
        proxy_caption.setObjectName("Muted")
        proxy_caption.setFixedWidth(184)
        self.proxy_input = QLineEdit()
        bind(self.proxy_input, tr("http://127.0.0.1:10808 или socks5://127.0.0.1:1080"), 'setPlaceholderText')
        self.proxy_input.setText(get_config().data.get("proxy") or "")
        self.proxy_input.setClearButtonEnabled(True)
        bind(self.proxy_input, tr("Необязательно. Пустое поле — работать без прокси."), 'setToolTip')
        proxy_row.addWidget(proxy_caption)
        proxy_row.addWidget(self.proxy_input, 1)
        network_layout.addLayout(proxy_row)

        proxy_hint = bind(QLabel(), tr("Необязательно. Прокси используется для загрузки обложек и для VLC (--http-proxy / --socks). При сохранении VLC-подключение пересоздаётся, текущий трек продолжится по возможности."))
        proxy_hint.setObjectName("Tiny")
        proxy_hint.setWordWrap(True)
        network_layout.addWidget(proxy_hint)

        vk_row = QHBoxLayout()
        vk_row.setSpacing(10)
        vk_caption = bind(QLabel(), tr("VK токен / cookie"))
        vk_caption.setObjectName("Muted")
        vk_caption.setFixedWidth(184)
        self.vk_token_input = QLineEdit()
        bind(self.vk_token_input, tr("Токен VK API или remixsid=... (необязательно)"), 'setPlaceholderText')
        self.vk_token_input.setText(get_config().data.get("vk_token") or "")
        self.vk_token_input.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        self.vk_token_input.setClearButtonEnabled(True)
        bind(self.vk_token_input, tr("Если не заполнено — плеер сам попробует взять cookies vk.ru из браузера или vk_cookies.txt"), 'setToolTip')
        vk_row.addWidget(vk_caption)
        vk_row.addWidget(self.vk_token_input, 1)
        network_layout.addLayout(vk_row)

        vk_hint = bind(QLabel(), tr("Для музыки с vk.ru/audio: можно просто войти на vk.ru в браузере (Firefox/Chrome/Edge), положить vk_cookies.txt в папку с плеером или вставить сюда VK-токен / cookie remixsid=..."))
        vk_hint.setObjectName("Tiny")
        vk_hint.setWordWrap(True)
        network_layout.addWidget(vk_hint)
        column.addWidget(network)

        # --- Треки со звёздочкой ---
        likes, likes_layout = self._section(tr("Треки со звёздочкой"))
        likes_hint = bind(QLabel(), tr("Звезда автоматически сохраняет трек. Выберите отдельную папку для копий. Новый путь применяется после сохранения настроек. Старые файлы останутся на месте."))
        likes_hint.setObjectName("Tiny")
        likes_hint.setWordWrap(True)
        likes_layout.addWidget(likes_hint)

        folder_row = QHBoxLayout()
        self.download_folder = QLineEdit(downloads_dir())
        self.download_folder.setReadOnly(True)
        folder_row.addWidget(self.download_folder, 1)
        choose_folder = bind(QPushButton(), tr("Выбрать папку"))
        choose_folder.clicked.connect(self._choose_downloads_folder)
        folder_row.addWidget(choose_folder)
        likes_layout.addLayout(folder_row)

        likes_actions = QHBoxLayout()
        likes_actions.setSpacing(8)
        self.btn_download_likes = bind(QPushButton(), tr("Скачать треки"))
        self.btn_download_likes.setObjectName("Accent")
        self.btn_download_likes.clicked.connect(self._start_likes_download)
        self.btn_stop_likes = bind(QPushButton(), tr("Остановить"))
        self.btn_stop_likes.setEnabled(False)
        self.btn_stop_likes.clicked.connect(self._stop_likes_download)
        self.btn_open_likes = bind(QPushButton(), tr("Открыть папку"))
        self.btn_open_likes.clicked.connect(self._open_downloads_folder)
        likes_actions.addWidget(self.btn_download_likes)
        likes_actions.addWidget(self.btn_stop_likes)
        likes_actions.addWidget(self.btn_open_likes)
        likes_actions.addStretch(1)
        likes_layout.addLayout(likes_actions)

        self.likes_progress = QProgressBar()
        self.likes_progress.setRange(0, 100)
        self.likes_progress.setValue(0)
        self.likes_progress.setTextVisible(False)
        likes_layout.addWidget(self.likes_progress)

        self.likes_status = bind(QLabel(), tr("{} со звёздочкой", len(starred_tracks())))
        self.likes_status.setObjectName("Tiny")
        self.likes_status.setWordWrap(True)
        self.likes_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        likes_layout.addWidget(self.likes_status)
        column.addWidget(likes)
        if hasattr(self.parent(), "blocked"):
            self.browse_blocked = bind(QPushButton(), tr("Заблокированные треки"))
            self.browse_blocked.clicked.connect(self._browse_blocked)
            column.addWidget(self.browse_blocked)
            self.browse_artists = bind(QPushButton(), tr("Заблокированные исполнители"))
            self.browse_artists.clicked.connect(lambda: self._browse_blocked(artists=True))
            column.addWidget(self.browse_artists)
            self.clear_blocked = QPushButton()
            self.clear_blocked.clicked.connect(self._clear_blocked)
            self._update_blocked_count()
            column.addWidget(self.clear_blocked)

        # --- Горячие клавиши ---
        hotkeys, hk_layout = self._section(tr("Горячие клавиши"))
        note = bind(QLabel(), tr("Пауза и громкость работают только когда окно плеера активно. Переключение треков (вперёд/назад) работает всегда, даже если плеер свёрнут. Нажмите на кнопку и введите новую клавишу."))
        note.setObjectName("Tiny")
        note.setWordWrap(True)
        hk_layout.addWidget(note)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.hk_captures = {}
        for row, (key, label_text) in enumerate(HOTKEY_TITLES):
            label = bind(QLabel(), tr(label_text))
            label.setObjectName("Muted")
            capture = HotkeyCapture(get_config().data["hotkeys"].get(key, DEFAULT_HOTKEYS[key]))
            self.hk_captures[key] = capture
            grid.addWidget(label, row, 0)
            grid.addWidget(capture, row, 1)
        grid.setColumnStretch(1, 1)
        hk_layout.addLayout(grid)

        reset_row = QHBoxLayout()
        btn_reset = bind(QPushButton(), tr("Сбросить по умолчанию"))
        btn_reset.clicked.connect(self.reset_hotkeys)
        reset_row.addWidget(btn_reset)
        reset_row.addStretch(1)
        hk_layout.addLayout(reset_row)
        column.addWidget(hotkeys)

        credits, credits_layout = self._section(tr("Создатели:"))
        credits_layout.addWidget(bind(QLabel(), tr("Автор и создатель проекта: Keyoko\nАрт и иконка: Varya")))
        credits_layout.addSpacing(6)
        models_title = bind(QLabel(), tr("ИИ-модели:"))
        models_title.setObjectName("H2")
        credits_layout.addWidget(models_title)
        credits_layout.addWidget(bind(QLabel(), tr("GPT-6.3 Astra\nz-ai/glm-5.3 & DeepSeek-V4.1-Flash-1214\nDeepSeek-V4-Pro-0813 & DeepSeek-V4.1-Flash-1214\nGemini (главный помощник Keyoko)\nQwen 3.7 Plus")))
        column.addWidget(credits)

        column.addStretch(1)
        outer.addWidget(scroll, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        btn_cancel = bind(QPushButton(), tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btn_save = bind(QPushButton(), tr("Сохранить"))
        btn_save.setObjectName("Accent")
        btn_save.clicked.connect(self.save_and_close)
        btn_save.setMinimumWidth(130)
        buttons.addWidget(btn_cancel)
        buttons.addWidget(btn_save)
        outer.addLayout(buttons)

    def _bg_display(self):
        if self._bg_path and os.path.exists(self._bg_path):
            return tr("Текущий фон: {}", os.path.basename(self._bg_path))
        return tr("Фон не выбран — используется градиент по умолчанию.")

    def _update_preview(self, _text=None):
        family = self.font_combo.currentData() or DEFAULT_FONT
        if family == "auto":
            family = THEMES[self._theme_key]["font"]
        font = QFont(family, int(self.size_spin.value()))
        self.preview.setFont(font)

    def _style_accent_dot(self, dot, color, tkey="gothic"):
        theme = THEMES[tkey]
        dot.setStyleSheet(
            f"QPushButton#AccentDot {{ background: {color}; border-radius: 13px;"
            f" border: 1px solid {theme['popup_bg']}; padding: 0px; }}"
            f"QPushButton#AccentDot:hover {{ border: 2px solid {theme['accent_hi']}; }}"
            f"QPushButton#AccentDot:checked {{ border: 3px solid {theme['text']}; }}")

    def _select_accent(self, key):
        self._accent_key = key
        for name, button in getattr(self, "accent_buttons", {}).items():
            button.setChecked(name == key)
        self._update_theme_swatch()
        self._preview_settings()

    def _select_theme(self, key):
        self._theme_key = key
        for name, card in self.theme_cards.items():
            card.setChecked(key == name)
        self.font_combo.blockSignals(True)
        self.font_combo.setItemText(0, tr("Авто · ") + THEMES[key]["font"])
        self.font_combo.setCurrentIndex(0)
        self.font_combo.blockSignals(False)
        self._update_preview()
        self._update_theme_swatch()
        self._preview_settings()
        self._update_tint_button()

    def _update_theme_swatch(self, _index=None):
        key = self._theme_key
        theme = THEMES.get(key, THEMES["gothic"])
        for name, dot in getattr(self, "accent_buttons", {}).items():
            fill = dot.property("accent_fill") or theme["accent"]
            self._style_accent_dot(dot, fill, key)

    def _sync_borders_buttons(self):
        self.btn_borders_on.setChecked(bool(self._panel_borders))
        self.btn_borders_off.setChecked(not bool(self._panel_borders))

    def _set_panel_borders(self, enabled):
        self._panel_borders = bool(enabled)
        self._sync_borders_buttons()
        self._preview_settings()

    def _update_tint_button(self):
        tint = getattr(self, "_panel_tint", None)
        if tint:
            color = QColor(tint)
            bind(self.btn_tint, tint.upper())
            swatch = QPixmap(16, 16)
            swatch.fill(color)
            self.btn_tint.setIcon(QIcon(swatch))
        else:
            bind(self.btn_tint, tr("Как в теме"))
            self.btn_tint.setIcon(QIcon())

    def pick_panel_color(self):
        try:
            parts = [int(part) for part in current_theme()["panel_rgb"].split(",")]
            start = QColor(*parts)
        except Exception:
            start = QColor(18, 19, 23)
        if getattr(self, "_panel_tint", None):
            candidate = QColor(self._panel_tint)
            if candidate.isValid():
                start = candidate
        color = QColorDialog.getColor(start, self, tr("Базовый цвет фона и панелей"))
        if color.isValid():
            self._panel_tint = color.name()
            self._update_tint_button()
            self._preview_settings()

    def reset_panel_color(self):
        self._panel_tint = None
        self._update_tint_button()
        self._preview_settings()

    def pick_background(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Выберите видео или картинку"), "",
            tr("Медиа (*.mp4 *.mkv *.webm *.gif *.avi *.mov *.jpg *.jpeg *.png *.webp *.bmp);;Все файлы (*)"))
        if path:
            self._bg_path = path
            bind(self.bg_label, self._bg_display())
            self._preview_settings()

    def clear_background(self):
        self._bg_path = None
        bind(self.bg_label, self._bg_display())
        self._preview_settings()

    def _update_blocked_count(self):
        store = self.parent().blocked
        bind(self.clear_blocked, tr("Очистить чёрный список треков ({})", len(store.rows)))
        self.browse_artists.setEnabled(bool(store.artists.rows))
        self.browse_blocked.setEnabled(bool(store.rows))
        self.clear_blocked.setEnabled(bool(store.rows) or store.read_error)

    def _browse_blocked(self, *, artists=False):
        from PyQt6.QtWidgets import QDialog, QListWidget, QListWidgetItem
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("Заблокированные исполнители" if artists else "Заблокированные треки"))
        dialog.resize(540, 410)
        listing = QListWidget()
        QVBoxLayout(dialog).addWidget(listing)
        store = self.parent().blocked

        if artists:
            store = store.artists

        def remove(item, row):
            try:
                store.remove(row)
            except OSError:
                KeyokoDialog.show_message(dialog, tr("Настройки"), tr("Не удалось сохранить чёрный список"), "error")
                return
            listing.takeItem(listing.row(item))
            if artists:
                self.parent().profile.refresh_block()
            self._update_blocked_count()
            self.parent()._refresh_ratings()
            if not store.rows:
                dialog.accept()

        for row in (sorted(store.rows) if artists else store.rows):
            item = QListWidgetItem(listing)
            panel = QWidget()
            layout = QHBoxLayout(panel)
            if artists:
                label = row
            else:
                title = row.get("original_title") or row.get("title") or row["url"]
                label = " · ".join(filter(None, (title, row.get("artist"))))
            layout.addWidget(short_label(label, "TrackTitle"), 1)
            button = RowButton("×", tr("Разблокировать исполнителя" if artists else "Разблокировать трек"))
            button.clicked.connect(lambda _, i=item, r=row: remove(i, r))
            layout.addWidget(button)
            item.setSizeHint(panel.sizeHint())
            listing.setItemWidget(item, panel)
        dialog.exec()

    def _clear_blocked(self):
        if KeyokoDialog.confirm(self, tr("Очистить чёрный список?"),
                               tr("Скрытые треки снова смогут появляться в рекомендациях."),
                               confirm_text="Очистить", destructive=True):
            try:
                self.parent().blocked.clear()
            except OSError:
                KeyokoDialog.show_message(self, tr("Настройки"), tr("Не удалось сохранить чёрный список"), "error")
            self._update_blocked_count()
            self.parent()._refresh_ratings()

    def _start_likes_download(self):
        thread = getattr(self, "_likes_thread", None)
        if thread is not None and thread.isRunning():
            return
        tracks = [t for t in starred_tracks() if not is_local_path(t.get("url", ""))]
        if not tracks:
            KeyokoDialog.show_message(
                self,
                tr("Нет треков"),
                tr("Отметьте треки звёздочкой в поиске — потом их можно скачать отсюда."),
                kind="info",
            )
            return
        try:
            os.makedirs(downloads_dir(), exist_ok=True)
        except OSError as exc:
            KeyokoDialog.show_message(
                self,
                tr("Папка"),
                tr("Не удалось создать папку для музыки:\n{}", exc),
                kind="error",
            )
            return
        self.btn_download_likes.setEnabled(False)
        self.btn_stop_likes.setEnabled(True)
        self.likes_progress.setValue(0)
        bind(self.likes_status, tr("Скачиваю {} треков…", len(tracks)))
        self._watch_download(self.parent().queue_downloads(tracks, self.proxy_input.text().strip()))

    def _watch_download(self, thread):
        self.btn_download_likes.setEnabled(False)
        self.btn_stop_likes.setEnabled(True)
        thread.progress.connect(self._on_likes_progress)
        thread.finished_ok.connect(self._on_likes_finished)
        thread.finished.connect(self._on_likes_thread_done)
        self._likes_thread = thread

    def _stop_likes_download(self):
        thread = getattr(self, "_likes_thread", None)
        if thread is not None and thread.isRunning():
            self.parent()._download_queue.clear()
            thread.requestInterruption()
            bind(self.likes_status, tr("Останавливаю…"))
            self.btn_stop_likes.setEnabled(False)

    def _on_likes_progress(self, done, total, title, percent):
        self.likes_progress.setValue(max(0, min(100, int(percent))))
        bind(self.likes_status, tr("{} из {} · {}", done, total, title or tr("трек")))

    def _on_likes_finished(self, ok, message):
        bind(self.likes_status, message)
        if ok:
            self.likes_progress.setValue(100)
        self.btn_download_likes.setEnabled(True)
        self.btn_stop_likes.setEnabled(False)

    def _on_likes_thread_done(self):
        self.btn_download_likes.setEnabled(self.download_folder.text() == downloads_dir())
        self.btn_stop_likes.setEnabled(False)
        self._likes_thread = None

    def _choose_downloads_folder(self):
        path = QFileDialog.getExistingDirectory(
            self, tr("Папка для скачанных треков"), self.download_folder.text())
        if path:
            self.download_folder.setText(os.path.normpath(path))
            self.btn_download_likes.setEnabled(
                not getattr(self, "_likes_thread", None) and self.download_folder.text() == downloads_dir())

    def _open_downloads_folder(self):
        try:
            folder = self.download_folder.text()
            os.makedirs(folder, exist_ok=True)
            os.startfile(folder)
        except OSError as exc:
            KeyokoDialog.show_message(self, tr("Папка"), str(exc), kind="error")

    def reset_hotkeys(self):
        for key, capture in self.hk_captures.items():
            capture.set_value(DEFAULT_HOTKEYS[key])

    def save_and_close(self):
        folder = self.download_folder.text()
        old_folder = downloads_dir()
        if folder != old_folder and getattr(self.parent(), "_likes_thread", None):
            KeyokoDialog.show_message(self, tr("Папка"), tr("Сначала дождитесь окончания загрузки или остановите её."), kind="info")
            return
        previous_proxy = str(getattr(self, "_original_proxy", "") or "").strip()
        get_config().data["background"] = self._bg_path
        get_config().data["proxy"] = self.proxy_input.text().strip()
        get_config().data["vk_token"] = self.vk_token_input.text().strip()
        set_vk_token(get_config().data["vk_token"])
        get_config().data["font_family"] = self.font_combo.currentData() or DEFAULT_FONT
        get_config().data["font_size"] = int(self.size_spin.value())
        get_config().data["theme"] = self._theme_key
        accent = getattr(self, "_accent_key", "auto")
        if accent != "auto" and accent_color_for(accent) is None:
            accent = "auto"
        get_config().data["accent"] = accent
        get_config().data["panel_tint"] = getattr(self, "_panel_tint", None)
        get_config().data["panel_borders"] = bool(getattr(self, "_panel_borders", True))
        get_config().data["panel_transparency"] = int(self.panel_slider.value())
        get_config().data["opacity"] = int(self.opacity_slider.value())
        get_config().data["dim"] = int(self.dim_slider.value())
        for key, capture in self.hk_captures.items():
            value = capture.value().strip().lower()
            get_config().data["hotkeys"][key] = value or DEFAULT_HOTKEYS[key]
        if folder != old_folder:
            get_config().data["downloads_dir"] = folder
        committed = get_config().data.copy()
        if hasattr(self, "customization"):
            committed["ui_customization"] = self.parent().ui_options
        if not get_config().save(committed):
            if folder != old_folder:
                get_config().data["downloads_dir"] = old_folder
            KeyokoDialog.show_message(
                self,
                tr("Ошибка сохранения"),
                tr("Не удалось сохранить настройки:\n{}", getattr(get_config(), 'last_error', '')),
                kind="error",
                button_text=tr("Понятно"),
            )
            return

        if hasattr(self, "customization"):
            get_config().data["ui_customization"] = committed["ui_customization"]
        parent = self.parent()
        refresh_bg = (self._preview_background != self._bg_path)
        if hasattr(parent, "_apply_settings"):
            parent._apply_settings(refresh_background=refresh_bg)
        if previous_proxy != get_config().data["proxy"] and hasattr(parent, "apply_proxy_settings"):
            parent.apply_proxy_settings()
        self.accept()
class RoundEqualizer(QWidget):
    """Круглый мини-эквалайзер: тёмный полупрозрачный круг с вертикальными полосками."""

    def __init__(self, bars=5, parent=None):
        super().__init__(parent)
        self._bars = max(3, min(9, int(bars)))
        self._playing = False
        self._levels = [0.0] * self._bars
        self._phase = 0.0
        self.setFixedSize(32, 32)

    def set_playing(self, playing):
        self._playing = bool(playing)

    def tick(self):
        for i in range(self._bars):
            if self._playing:
                a = math.sin(self._phase + i * 0.95)
                b = math.sin(self._phase * 1.75 + i * 1.4)
                target = 0.25 + 0.65 * (0.5 + 0.5 * a) * (0.55 + 0.45 * b)
                self._levels[i] += (target - self._levels[i]) * 0.4
            else:
                self._levels[i] *= 0.8
                if self._levels[i] < 0.02:
                    self._levels[i] = 0.0
        self._phase += 0.3
        if self._playing or any(v > 0.02 for v in self._levels):
            self.update()

    @safe_paint
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        cx, cy = w / 2.0, h / 2.0
        r = min(w, h) / 2.0 - 1.5
        painter.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        painter.setBrush(QColor(0, 0, 0, 130))
        painter.drawEllipse(QPointF(cx, cy), r, r)
        accent = QColor(current_theme()["accent"])
        n = self._bars
        bar_area = r * 1.4
        bar_w = bar_area / n
        for i in range(n):
            level = max(0.0, min(1.0, self._levels[i]))
            bh = max(1.5, level * r * 1.2)
            bx = cx - bar_area / 2.0 + i * bar_w + bar_w * 0.28
            by = cy - bh / 2.0
            color = QColor(accent)
            color.setAlpha(235)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(bx, by, bar_w * 0.44, bh), 1.0, 1.0)
        painter.end()


class EqualizerBar(QWidget):
    """Многополосный анимированный эквалайзер; tick() вызывается таймером ~30 FPS."""

    def __init__(self, bars=24, parent=None):
        super().__init__(parent)
        self._bars = max(8, min(32, int(bars)))
        self._playing = False
        self._levels = [0.0] * self._bars
        self._phase = 0.0
        self.setMinimumHeight(18)

    def set_playing(self, playing):
        self._playing = bool(playing)

    def tick(self):
        for i in range(self._bars):
            if self._playing:
                a = math.sin(self._phase + i * 0.55)
                b = math.sin(self._phase * 1.9 + i * 1.13)
                c = math.sin(self._phase * 0.6 + i * 0.31)
                target = 0.20 + 0.65 * (0.5 + 0.5 * a) * (0.55 + 0.45 * b) * (0.7 + 0.3 * c)
                self._levels[i] += (target - self._levels[i]) * 0.4
            else:
                self._levels[i] *= 0.82
                if self._levels[i] < 0.02:
                    self._levels[i] = 0.0
        self._phase += 0.28
        if self._playing or any(v > 0.02 for v in self._levels):
            self.update()

    @safe_paint
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        accent = QColor(current_theme()["accent"])
        w = self.width()
        h = self.height()
        n = self._bars
        gap = 2.0
        bw = max(2.0, (w - gap * (n - 1)) / n)
        for i in range(n):
            level = max(0.0, min(1.0, self._levels[i]))
            bh = max(2.0, level * (h - 2))
            x = i * (bw + gap)
            y = h - bh
            color = QColor(accent)
            color.setAlpha(170)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(x, y, bw, bh), 1.5, 1.5)
        painter.end()


__all__ = [
    "ElidedLabel", "CoverView", "CoverViewer", "BackdropDefault", "BackdropImage",
    "BackdropVideo", "OverlayRoot", "SeekSlider", "SearchIndicator",
    "SearchDelegate", "TrackDelegate", "BaseListWidget", "SearchListWidget",
    "TrackListWidget", "HotkeyCapture", "WaveButton", "IconButton", "SpeakerIcon",
    "LanguageDialog", "choose_initial_language", "TinkerBadge", "TitleBar", "KeyokoDialog", "SettingsDialog",
    "EqualizerBar", "RoundEqualizer",
]
