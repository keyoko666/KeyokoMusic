# -*- coding: utf-8 -*-
"""styles.py — темы оформления и стили Keyoko Music.

Содержит THEMES / ACCENT_PALETTE, функции работы с цветами и темами,
а также STATIC_QSS и build_stylesheet. Акцент и базовый цвет панелей
берутся из конфига (через common.get_config), чтобы не было циклических
импортов с главным файлом.
"""

import os
from PyQt6.QtGui import QColor

from locales import tr
from common import DEFAULT_FONT, get_config, icon_path


# --- ТЕМЫ ОФОРМЛЕНИЯ ---
THEMES = {
    "gothic": {
        "label": "Dark / Gothic",
        "hint": "графит, чёрный, холодный серый",
        "dot": "#C9D6E2",
        "bg": "#0A0A0D",
        "panel_rgb": "18, 19, 23",
        "accent": "#C9D6E2",
        "accent_hi": "#EDF4FA",
        "accent_text": "#0A0C10",
        "text": "#EDEFF2",
        "text_dim": "rgba(237, 239, 242, 0.55)",
        "text_faint": "rgba(237, 239, 242, 0.38)",
        "popup_bg": "#14161A",
        "cover": ((46, 48, 55), (27, 28, 34), (14, 15, 18)),
        "Dim": ((8, 9, 12), (6, 7, 10), (3, 4, 6)),
        "skull_vol": "skull_vol_gothic.png",
        "skull_seek": "skull_seek_gothic.png",
    },
    "cyber": {
        "label": "Emo / Cyber-Purple",
        "hint": "черно-фиолетовый неон",
        "dot": "#B46BFF",
        "bg": "#08050E",
        "panel_rgb": "26, 16, 38",
        "accent": "#B46BFF",
        "accent_hi": "#E3B8FF",
        "accent_text": "#0D0617",
        "text": "#F1E8FF",
        "text_dim": "rgba(241, 232, 255, 0.55)",
        "text_faint": "rgba(241, 232, 255, 0.38)",
        "popup_bg": "#171021",
        "cover": ((60, 36, 88), (31, 18, 46), (14, 8, 22)),
        "Dim": ((10, 6, 16), (7, 4, 11), (3, 2, 5)),
        "skull_vol": "skull_vol_cyber.png",
        "skull_seek": "skull_seek_cyber.png",
    },
    "rei": {
        "label": "Rei Ayanami Vibe",
        "hint": "ледяные небесно-голубые акценты",
        "dot": "#7FD8FF",
        "bg": "#050910",
        "panel_rgb": "12, 24, 38",
        "accent": "#7FD8FF",
        "accent_hi": "#D3F1FF",
        "accent_text": "#04202E",
        "text": "#E9F7FF",
        "text_dim": "rgba(233, 247, 255, 0.55)",
        "text_faint": "rgba(233, 247, 255, 0.38)",
        "popup_bg": "#0C1A28",
        "cover": ((30, 58, 82), (15, 34, 50), (8, 17, 27)),
        "Dim": ((4, 9, 16), (3, 7, 13), (2, 4, 9)),
        "skull_vol": "skull_vol_rei.png",
        "skull_seek": "skull_seek_rei.png",
    },
    "amoled": {
        "label": "AMOLED (чёрная)",
        "hint": "глубокий чёрный, минимум свечения",
        "dot": "#E4EAF2",
        "bg": "#000000",
        "panel_rgb": "0, 0, 0",
        "accent": "#D8E6F2",
        "accent_hi": "#FFFFFF",
        "accent_text": "#05070A",
        "text": "#F2F2F5",
        "text_dim": "rgba(242, 242, 245, 0.55)",
        "text_faint": "rgba(242, 242, 245, 0.36)",
        "popup_bg": "#0B0B0C",
        "cover": ((20, 20, 22), (9, 9, 10), (0, 0, 0)),
        "Dim": ((0, 0, 0), (0, 0, 0), (0, 0, 0)),
        "skull_vol": "skull_vol_gothic.png",
        "skull_seek": "skull_seek_gothic.png",
    },
    "glass": {
        "label": "Glass (стеклянная)",
        "hint": "полупрозрачные стеклянные панели",
        "dot": "#9FD9FF",
        "bg": "#070A0F",
        "panel_rgb": "30, 34, 44",
        "alpha_scale": 0.90,
        "accent": "#8FD4FF",
        "accent_hi": "#E6F7FF",
        "accent_text": "#06121B",
        "text": "#EEF6FF",
        "text_dim": "rgba(238, 246, 255, 0.55)",
        "text_faint": "rgba(238, 246, 255, 0.36)",
        "popup_bg": "#0E1620",
        "cover": ((34, 48, 64), (18, 26, 36), (9, 13, 18)),
        "Dim": ((5, 8, 12), (4, 6, 9), (2, 3, 5)),
        "skull_vol": "skull_vol_rei.png",
        "skull_seek": "skull_seek_rei.png",
    },
}
# Наследуются также пути к ресурсам для совместимости со старыми сборками.
THEMES.update({
    "aurora": dict(THEMES["rei"], label="Aurora", hint="бирюза и северное сияние",
                   bg="#041210", popup_bg="#0B2422", panel_rgb="9, 29, 29",
                   dot="#6BECC2", accent="#6BECC2", accent_hi="#C4FFDC", accent_text="#06251E",
                   text="#EBFFF8", cover=((23, 92, 80), (13, 49, 52), (6, 21, 27)),
                   Dim=((3, 15, 15), (2, 12, 12), (1, 8, 9))),
    "sunset": dict(THEMES["cyber"], label="Sunset", hint="медь, янтарь и закат",
                   bg="#180E0E", popup_bg="#28191A", panel_rgb="40, 22, 21",
                   dot="#FFB571", accent="#FFB571", accent_hi="#FFE0AE", accent_text="#321B0C",
                   text="#FFF2E7", cover=((120, 62, 41), (66, 33, 35), (29, 14, 20)),
                   Dim=((19, 10, 7), (13, 8, 6), (8, 4, 4))),
    "sakura": dict(THEMES["cyber"], label="Sakura", hint="цветущая вишня и лиловая дымка",
                   bg="#180C19", popup_bg="#2A152A", panel_rgb="38, 19, 36",
                   dot="#FF9DBC", accent="#FF9DBC", accent_hi="#FFDDEA", accent_text="#321024",
                   text="#FFF1F8", cover=((113, 51, 83), (57, 30, 60), (28, 13, 27)),
                   Dim=((16, 7, 15), (11, 6, 10), (8, 3, 8))),
})

# Два оттенка рассеянного света и цвет кромки волны на фоне.
for key, family, lights in (
    ("gothic", "Manrope", ("#526479", "#443946", "#A1B7D2")),
    ("cyber", "Exo 2", ("#802DD1", "#381F95", "#EC75FF")),
    ("rei", "Nunito Sans", ("#2178A9", "#253A94", "#90EFFC")),
    ("amoled", "Inter", ("#202634", "#15121B", "#515563")),
    ("glass", "Onest", ("#487E97", "#5D538F", "#B6FFFA")),
    ("aurora", "Golos Text", ("#128268", "#104E77", "#83FFC8")),
    ("sunset", "Rubik", ("#B05221", "#7F2340", "#FFD391")),
    ("sakura", "Comfortaa", ("#A2416E", "#56347C", "#FFB5CB")),
):
    THEMES[key].update(font=family, lights=lights)

THEME_ORDER = list(THEMES)


def theme_label(theme):
    """Keep translated display names separate from persistent theme keys."""
    return tr(theme["label"])


def theme_hint(theme):
    return tr(theme["hint"])

CURRENT_THEME_KEY = "gothic"

# Палитра акцентов для переключателя в настройках
ACCENT_PALETTE = [
    ("auto", None, "Авто — акцент из выбранной темы"),
    ("ice", "#7FD8FF", "Ледяной голубой"),
    ("purple", "#B46BFF", "Неоновый фиолетовый"),
    ("emerald", "#3DDC97", "Изумрудный"),
    ("amber", "#FFB84D", "Янтарный"),
    ("rose", "#FF6B8B", "Розовый"),
    ("steel", "#C9D6E2", "Холодный серый"),
    ("white", "#FFFFFF", "Белый"),
]


def _luminance(color):
    return (0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()) / 255.0


def _contrast_text(color):
    return "#05070A" if _luminance(color) > 0.48 else "#FFFFFF"


def accent_color_for(key):
    for entry_key, value, _tooltip in ACCENT_PALETTE:
        if entry_key == key:
            return value
    return None


def _effective_theme_key():
    """Ключ темы из конфига (с фолбэком на CURRENT_THEME_KEY)."""
    cfg = get_config()
    if cfg is not None:
        key = cfg.data.get("theme")
        if key in THEMES:
            return key
    return CURRENT_THEME_KEY


def current_theme():
    """Тема с учётом пользовательского акцента и базового цвета панелей."""
    theme = dict(THEMES.get(_effective_theme_key(), THEMES["gothic"]))
    cfg = get_config()
    settings = getattr(cfg, "data", None) if cfg is not None else None
    if not isinstance(settings, dict):
        return theme

    accent = accent_color_for(settings.get("accent", "auto"))
    if accent:
        base = QColor(accent)
        theme["accent"] = accent
        theme["accent_hi"] = base.lighter(145).name()
        theme["accent_text"] = _contrast_text(base)

    tint = settings.get("panel_tint")
    if isinstance(tint, str) and QColor(tint).isValid():
        color = QColor(tint)
        brightness = _luminance(color)
        if brightness > 0.24:
            color = color.darker(max(100, int(100 * brightness / 0.24)))
        theme["panel_rgb"] = "%d, %d, %d" % (color.red(), color.green(), color.blue())
        theme["bg"] = color.darker(320).name()
        theme["popup_bg"] = color.darker(180).name()
    return theme


def theme_color(key="accent"):
    return QColor(current_theme()[key])


# --- ТЕМА ОФОРМЛЕНИЯ (QSS) ---
STATIC_QSS = """
#Root { background: transparent; }
#BackdropHost { background: transparent; }
#OverlayRoot { background: transparent; }
#RootStack, #LibraryContainer, #LibraryPage, #TracksPage, #HomeView, #SearchPage,
#LibraryScroll, #LibraryViewport, #LibraryContent, #LibraryGrid, #LibraryTracks, #LibraryTrackRow {
    background: transparent;
    border: none;
}
#LibraryContainer QFrame#SubGlass { background: rgba(255, 255, 255, 0.07); }
QStackedWidget { background: transparent; border: none; }

QMainWindow, QDialog { background: __BG__; }

QFrame#Glass {
    background: __GLASS_BG__;
    border: __GLASS_BORDER__;
    border-radius: 16px;
}
QFrame#SubGlass {
    background: __SUB_BG__;
    border: __SUB_BORDER_CSS__;
    border-radius: 14px;
}
QFrame#Separator { background: __SEP_BG__; border: none; max-height: 1px; }

QDialog#SettingsDialog QFrame#Glass {
    background: rgba(255,255,255,0.046);
    border: __SUB_BORDER_CSS__;
}
QLabel#PlayingNumber { font-size: 10pt; color: __ACCENT__; }
QLabel#TrackTitle { font-size: 10.5pt; font-weight: 700; }
QLabel#TrackArtist { font-size: 9pt; color: __TEXT_DIM__; }
QLabel#Star { color: __ACCENT__; font-size: 20pt; }
QPushButton#RowAction {
    background: transparent; border: none; border-radius: 12px;
    padding: 0; font-size: 14pt; color: __TEXT_DIM__;
}
QPushButton#RowAction:hover { color: __ACCENT_HI__; background: __BTN_HOVER__; }
QPushButton#RowAction:checked { color: __ACCENT__; background: rgba(__ACCENT_RGB__,0.12); }
QMenu { background: __POPUP_BG__; padding: 6px; border: __SUB_BORDER_CSS__; }
QMenu::item { padding: 8px 20px; border-radius: 8px; }
QMenu::item:selected { background: rgba(__ACCENT_RGB__,0.18); }
QLabel#H1 { font-size: 15pt; font-weight: 700; color: __TEXT__; }
QLabel#H2 { font-size: 10.5pt; font-weight: 600; color: __TEXT__; }
QLabel#Muted { color: __TEXT_DIM__; }
QLabel#Tiny { color: __TEXT_DIM__; font-size: 9pt; }
QLabel#Time { color: __TEXT_DIM__; font-size: 9pt; }
QLabel#AppTitle { font-size: 10.5pt; font-weight: 700; color: __TEXT__; }
QLabel#AppSub { color: __TEXT_FAINT__; font-size: 8.5pt; }
QLabel#Toast {
    background: rgba(10, 10, 14, 0.94);
    border: __TOAST_BORDER__;
    border-radius: 14px;
    padding: 10px 18px;
    color: __TEXT__;
}
QLabel#NowTitle { font-size: 14pt; font-weight: 700; color: __TEXT__; }
QLabel#NowMeta { color: __TEXT_DIM__; font-size: 9.5pt; }
QLabel#SourceBadge {
    background: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 9px;
    padding: 3px 9px;
    color: __TEXT_DIM__;
    font-size: 8.5pt;
}

QLineEdit {
    background: rgba(255, 255, 255, 0.06);
    border: __CTRL_BORDER_CSS__;
    border-radius: 12px;
    padding: 9px 12px;
    color: __TEXT__;
    selection-background-color: __ACCENT__;
    selection-color: __ACCENT_TEXT__;
    outline: none;
}
QLineEdit:focus {
    background: rgba(255, 255, 255, 0.10);
    border: __FOCUS_BORDER_CSS__;
}

QPushButton {
    background: __BTN_BG__;
    border: __BUTTON_BORDER__;
    border-top-left-radius: __BTN_R_TL__;
    border-top-right-radius: __BTN_R_TR__;
    border-bottom-right-radius: __BTN_R_BR__;
    border-bottom-left-radius: __BTN_R_BL__;
    padding: 8px 14px;
    color: __ACCENT_HI__;
    outline: none;
}
QPushButton:hover { background: __BTN_HOVER__; border: __FOCUS_BORDER_CSS__; }
QPushButton:pressed { background: __BTN_PRESSED__; color: __ACCENT_HI__; }
QPushButton:disabled { color: rgba(__ACCENT_RGB__, 0.30); background: rgba(__ACCENT_RGB__, 0.03); }
QPushButton:focus { outline: none; }

QPushButton#Accent {
    background: __ACCENT_BG__;
    border: __ACCENT_SOLID_BORDER__;
    color: __ACCENT_TEXT__;
    font-weight: 700;
}
QPushButton#Accent:hover { background: __ACCENT_HOVER_BG__; border: __ACCENT_HI_BORDER__; }
QPushButton#Accent:pressed { background: __ACCENT_BG__; border: __ACCENT_SOLID_BORDER__; }
QPushButton#Accent:disabled {
    background: rgba(__ACCENT_RGB__, 0.06);
    border: none;
    color: rgba(__ACCENT_RGB__, 0.30);
}

QPushButton#Source {
    background: __SRC_BG__;
    border: __BUTTON_BORDER__;
    border-top-left-radius: __SRC_R_TL__;
    border-top-right-radius: __SRC_R_TR__;
    border-bottom-right-radius: __SRC_R_BR__;
    border-bottom-left-radius: __SRC_R_BL__;
    padding: 6px 12px;
    font-size: 9pt;
    color: __ACCENT__;
}
QPushButton#Source:hover { background: __SRC_HOVER__; color: __ACCENT_HI__; }
QPushButton#Source:pressed { background: __BTN_PRESSED__; }
QPushButton#Source:checked {
    background: __SRC_CHECKED_BG__;
    border: __ACCENT_BORDER_CSS__;
    color: __ACCENT_TEXT__;
    font-weight: 700;
}

/* «Моя волна» — компактная кнопка в левой панели */
QPushButton#WaveBtn {
    background: __WAVE_BG__;
    border: __WAVE_BORDER_CSS__;
    border-top-left-radius: __WAVE_R_TL__;
    border-top-right-radius: __WAVE_R_TR__;
    border-bottom-right-radius: __WAVE_R_BR__;
    border-bottom-left-radius: __WAVE_R_BL__;
    color: __ACCENT_TEXT__;
    font-weight: 700;
    font-size: 9pt;
    padding: 4px 10px;
}
QPushButton#WaveBtn:hover { background: __ACCENT_HOVER_BG__; border: __WAVE_HOVER_BORDER__; }
QPushButton#WaveBtn:checked {
    background: __WAVE_CHECKED_BG__;
    border: __ACCENT_BORDER_CSS__;
    color: __ACCENT_HI__;
}

QPushButton#Source:checked:hover, QPushButton#WaveBtn:checked:hover {
    background: __ACCENT_HI__; color: __ACCENT_TEXT__;
}
QPushButton#WaveBtn:pressed, QPushButton#Source:checked:pressed, QPushButton#WaveBtn:checked:pressed {
    background: __ACCENT__; color: __ACCENT_TEXT__;
}
QCheckBox { spacing: 10px; color: __TEXT__; padding: 4px 0; }
QCheckBox:hover { color: __ACCENT_HI__; }
QCheckBox::indicator {
    width: 16px; height: 16px; border-radius: 6px;
    background: __BTN_BG__; border: 1px solid __ACCENT__;
}
QCheckBox::indicator:checked { background: __ACCENT__; border: 3px solid __POPUP_BG__; width: 12px; height: 12px; }
QCheckBox::indicator:hover { border-color: __ACCENT_HI__; }
QPushButton#IconBtn {
    background: transparent; border: none;
    border-radius: 10px; padding: 0px;
}
QPushButton#Transport {
    background: transparent; border: none;
    border-radius: 22px; padding: 0px;
}
QPushButton#PlayBtn {
    background: transparent; border: none;
    color: __ACCENT_TEXT__; border-radius: 28px; padding: 0px;
}
QPushButton#WinBtn {
    background: transparent; border: 1px solid transparent;
    border-radius: 9px; padding: 0px;
}
QPushButton#CloseBtn {
    background: transparent; border: 1px solid transparent;
    border-radius: 9px; padding: 0px;
}

QPushButton#LibraryBtn {
    background: rgba(__ACCENT_RGB__, 0.04);
    border: __BUTTON_BORDER__;
    border-radius: 14px;
    padding: 11px 16px;
    color: __ACCENT_HI__;
    font-size: 12pt;
    font-weight: 700;
    text-align: left;
}
QPushButton#LibraryBtn:hover {
    background: rgba(__ACCENT_RGB__, 0.16);
    border: __FOCUS_BORDER_CSS__;
    color: __ACCENT_HI__;
}
QPushButton#LibraryBtn:pressed { background: rgba(__ACCENT_RGB__, 0.26); }

QPushButton#ThemeDot {
    border-radius: 9px;
    border: 1px solid rgba(__ACCENT_RGB__, 0.22);
    background: rgba(__ACCENT_RGB__, 0.05);
    padding: 0px;
}
QPushButton#ThemeDot:hover { border: 1px solid rgba(__ACCENT_RGB__, 0.55); }
QPushButton#ThemeDot:checked { border: 2px solid rgba(__ACCENT_RGB__, 0.85); }

QPushButton#Hotkey {
    background: rgba(__ACCENT_RGB__, 0.06);
    border: 1px dashed rgba(__ACCENT_RGB__, 0.20);
    border-radius: 10px;
    padding: 7px 12px;
    font-weight: 600;
    color: __ACCENT_HI__;
}
QPushButton#Hotkey:hover { background: __BTN_HOVER__; border: 1px dashed rgba(__ACCENT_RGB__, 0.75); }
QPushButton#Hotkey[capturing="true"] {
    border: 1px solid rgba(__ACCENT_RGB__, 0.90);
    background: rgba(__ACCENT_RGB__, 0.16);
    color: __TEXT__;
}

QComboBox {
    background: __BTN_BG__;
    border: __CTRL_BORDER_CSS__;
    border-top-left-radius: __BTN_R_TL__;
    border-top-right-radius: __BTN_R_TR__;
    border-bottom-right-radius: __BTN_R_BR__;
    border-bottom-left-radius: __BTN_R_BL__;
    padding: 7px 12px;
    min-height: 20px;
    color: __TEXT__;
}
QComboBox:hover { background: rgba(255, 255, 255, 0.10); }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: none; width: 0; height: 0; }
QComboBox#MoodCombo {
    padding: 3px 6px;
    min-height: 18px;
    font-size: 9pt;
}
QComboBox#MoodCombo::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView {
    background: __POPUP_BG__;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 12px;
    padding: 4px;
    outline: none;
    color: __TEXT__;
    selection-background-color: rgba(__ACCENT_RGB__, 0.22);
}

QSlider::groove:horizontal {
    height: 6px; background: rgba(255, 255, 255, 0.14); border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                 stop:0 __ACCENT__, stop:1 __ACCENT_HI__);
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: __ACCENT__; width: 12px; height: 12px; margin: -3px 0; border-radius: 6px;
}
QSlider::handle:horizontal:hover { background: __ACCENT_HI__; }
QSlider::add-page:horizontal { background: rgba(255, 255, 255, 0.14); border-radius: 3px; }

QSlider#Volume::groove:horizontal {
    height: 4px; background: rgba(255, 255, 255, 0.16); border-radius: 2px;
}
QSlider#Volume::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                 stop:0 __ACCENT__, stop:1 __ACCENT_HI__);
    border-radius: 2px;
}
QSlider#Volume::handle:horizontal {
    width: 12px; height: 12px; margin: -4px 0; border-radius: 6px;
    background: __ACCENT_HI__; border: none;
}
QSlider#Volume::handle:horizontal:hover { background: __ACCENT__; }

QListWidget { background: transparent; border: none; outline: none; }
QListWidget::item { border: none; }
QListWidget::item:selected { background: transparent; }

QScrollBar:vertical { background: transparent; width: 9px; margin: 4px 0; }
QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.18); border-radius: 4px; min-height: 30px;
}
QScrollBar::handle:vertical:hover { background: rgba(255, 255, 255, 0.34); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 9px; }
QScrollBar::handle:horizontal {
    background: rgba(255, 255, 255, 0.18); border-radius: 4px; min-width: 30px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }

QToolTip {
    background: __POPUP_BG__; color: __TEXT__; border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 8px; padding: 6px 9px;
}

QSpinBox {
    background: rgba(255, 255, 255, 0.06);
    border: __CTRL_BORDER_CSS__;
    border-radius: 10px;
    padding: 6px 8px;
    color: __TEXT__;
}
QSpinBox::up-button, QSpinBox::down-button { width: 16px; border: none; background: transparent; }

QSplitter::handle { background: transparent; }
QSizeGrip { width: 16px; height: 16px; background: transparent; }
QScrollArea { background: transparent; border: none; }
"""


def build_stylesheet(font_family, font_size, panel_transparency=0, theme=None,
                     panel_opacity=None, panel_borders=None):
    theme = theme or current_theme()
    family = (font_family or DEFAULT_FONT).replace("'", "").replace('"', "")
    try:
        size = int(font_size)
    except (TypeError, ValueError):
        size = 10

    try:
        transparency = max(0, min(100, int(panel_transparency)))
    except (TypeError, ValueError):
        transparency = 0

    if panel_opacity is None:
        visible = 1.0 - transparency / 100.0
    else:
        try:
            visible = max(0.0, min(1.0, int(panel_opacity) / 100.0))
        except (TypeError, ValueError):
            visible = 1.0 - transparency / 100.0

    try:
        alpha_scale = max(0.85, min(1.0, float(theme.get("alpha_scale", 1.0))))
    except (TypeError, ValueError):
        alpha_scale = 1.0
    panel_alpha = 0.73 * visible * alpha_scale
    sub_alpha = max(0.0, panel_alpha - 0.06) if panel_alpha > 0.01 else 0.0
    glass_bg = ("rgba(%s, %.3f)" % (theme["panel_rgb"], panel_alpha)
                if panel_alpha > 0.002 else "transparent")
    sub_bg = ("rgba(%s, %.3f)" % (theme["panel_rgb"], sub_alpha)
              if sub_alpha > 0.002 else "transparent")

    if panel_alpha > 0.002:
        glass_bg = (f"qlineargradient(x1:0,y1:0,x2:0.8,y2:1, "
                    f"stop:0 rgba({theme['panel_rgb']}, {panel_alpha * .72:.3f}), "
                    f"stop:1 {glass_bg})")

    if panel_borders is None:
        cfg = get_config()
        panel_borders = bool(cfg.data.get("panel_borders", True)) if cfg is not None else True
    else:
        panel_borders = bool(panel_borders)

    accent = QColor(theme["accent"])
    accent_rgb = "%d, %d, %d" % (accent.red(), accent.green(), accent.blue())

    glass_border = ("1px solid rgba(255, 255, 255, %.3f)" % (0.08 + 0.06 * visible)
                    if panel_borders else "none")
    sub_border_css = ("1px solid rgba(255, 255, 255, %.3f)" % (0.06 + 0.05 * visible)
                      if panel_borders else "none")
    ctrl_border_css = "1px solid rgba(255, 255, 255, 0.090)" if panel_borders else "none"
    toast_border = "1px solid rgba(255, 255, 255, 0.10)" if panel_borders else "none"
    sep_bg = "rgba(255, 255, 255, 0.07)" if panel_borders else "transparent"
    accent_border_css = f"1px solid rgba({accent_rgb}, 0.95)" if panel_borders else "none"
    wave_border_css = f"1px solid rgba({accent_rgb}, 0.85)" if panel_borders else "none"
    focus_border_css = f"1px solid rgba({accent_rgb}, 0.55)" if panel_borders else "none"
    accent_solid_border = f"1px solid {theme['accent']}" if panel_borders else "none"
    accent_hi_border = f"1px solid {theme['accent_hi']}" if panel_borders else "none"
    wave_hover_border = accent_hi_border

    btn_r = ("14px", "14px", "14px", "14px")
    src_r = ("12px", "12px", "12px", "12px")
    wave_r = ("10px", "10px", "10px", "10px")
    btn_bg = f"rgba({accent_rgb}, 0.1)"
    btn_hover = f"rgba({accent_rgb}, 0.21)"
    btn_pressed = f"rgba({accent_rgb}, 0.32)"
    src_bg = f"rgba({accent_rgb}, 0.09)"
    src_hover = f"rgba({accent_rgb}, 0.19)"
    src_checked_bg = f"rgba({accent_rgb}, 0.92)"
    accent_bg = theme["accent"]
    accent_hover_bg = theme["accent_hi"]
    wave_bg = f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {theme['accent']}, stop:1 {theme['accent_hi']})"
    wave_checked_bg = f"rgba({accent_rgb}, 0.23)"

    replacements = {
        "__BG__": theme["bg"],
        "__PANEL_RGB__": theme["panel_rgb"],
        "__GLASS_BG__": glass_bg,
        "__GLASS_BORDER__": glass_border,
        "__SUB_BG__": sub_bg,
        "__SUB_BORDER_CSS__": sub_border_css,
        "__CTRL_BORDER_CSS__": ctrl_border_css,
        "__BUTTON_BORDER__": f"1px solid rgba({accent_rgb}, 0.24)" if panel_borders else "none",
        "__TOAST_BORDER__": toast_border,
        "__SEP_BG__": sep_bg,
        "__ACCENT_BORDER_CSS__": accent_border_css,
        "__WAVE_BORDER_CSS__": wave_border_css,
        "__FOCUS_BORDER_CSS__": focus_border_css,
        "__ACCENT_SOLID_BORDER__": accent_solid_border,
        "__ACCENT_HI_BORDER__": accent_hi_border,
        "__WAVE_HOVER_BORDER__": wave_hover_border,
        "__BTN_BG__": btn_bg,
        "__BTN_HOVER__": btn_hover,
        "__BTN_PRESSED__": btn_pressed,
        "__BTN_R_TL__": btn_r[0],
        "__BTN_R_TR__": btn_r[1],
        "__BTN_R_BR__": btn_r[2],
        "__BTN_R_BL__": btn_r[3],
        "__SRC_BG__": src_bg,
        "__SRC_HOVER__": src_hover,
        "__SRC_CHECKED_BG__": src_checked_bg,
        "__SRC_R_TL__": src_r[0],
        "__SRC_R_TR__": src_r[1],
        "__SRC_R_BR__": src_r[2],
        "__SRC_R_BL__": src_r[3],
        "__WAVE_BG__": wave_bg,
        "__WAVE_CHECKED_BG__": wave_checked_bg,
        "__WAVE_R_TL__": wave_r[0],
        "__WAVE_R_TR__": wave_r[1],
        "__WAVE_R_BR__": wave_r[2],
        "__WAVE_R_BL__": wave_r[3],
        "__ACCENT_BG__": accent_bg,
        "__ACCENT_HOVER_BG__": accent_hover_bg,
        "__LIST_ALPHA__": "0.000",
        "__ACCENT_RGB__": accent_rgb,
        "__ACCENT_HI__": theme["accent_hi"],
        "__ACCENT_TEXT__": theme["accent_text"],
        "__ACCENT__": theme["accent"],
        "__TEXT_DIM__": theme["text_dim"].replace("0.55", "0.73"),
        "__TEXT_FAINT__": theme["text_dim"],
        "__TEXT__": theme["text"],
        "__POPUP_BG__": theme["popup_bg"],
        "__SKULL_VOL__": icon_path(theme["skull_vol"]).replace("\\", "/"),
    }

    sheet = STATIC_QSS
    cfg = get_config()
    if (cfg is None or cfg.data.get("custom_sliders", True)) and os.path.isfile(icon_path(theme["skull_vol"])):
        sheet += """
QSlider#Volume::handle:horizontal, QSlider#Volume::handle:horizontal:hover {
    image: url("__SKULL_VOL__");
    width: 16px; height: 16px; margin: -6px 0;
    background: transparent; border: none; border-radius: 0;
}
"""
    for token, value in replacements.items():
        sheet = sheet.replace(token, value)

    head = ("QWidget { color: %s; font-family: '%s'; font-size: %dpt; }\n"
            % (theme["text"], family, size))
    return head + sheet


__all__ = [
    "THEMES", "THEME_ORDER", "CURRENT_THEME_KEY", "ACCENT_PALETTE",
    "_luminance", "_contrast_text", "accent_color_for", "current_theme",
    "theme_color", "STATIC_QSS", "build_stylesheet",
]
