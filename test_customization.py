"""Run each phase in a separate process with the same temporary profile."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import unittest
from unittest.mock import patch


class CustomizationTests(unittest.TestCase):
    def test_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            for phase in ("edit", "reload", "reset"):
                subprocess.run([sys.executable, __file__, phase, str(Path(folder)/"settings.json")],
                               check=True, timeout=30, env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))


def check(phase, path):
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtCore import QTimer
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    spec = importlib.util.spec_from_file_location("player", next(Path(__file__).parent.glob("*2.0.py")))
    ui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ui)
    ui.CONFIG_FILE = path
    ui.CONFIG_BAK_FILE = path+".bak"
    ui.app_dir = lambda: str(Path(path).parent)
    ui.initialize_config()
    from ui_customization import NAMES, STYLES, HANDLES, ICONS
    from locales import ENGLISH
    assert set(NAMES + tuple(STYLES.values()) + tuple(HANDLES.values()) + tuple(ICONS.values())) <= ENGLISH.keys()
    with patch.object(ui.MusicPlayer, "_build_tray"), patch.object(ui.MusicPlayer, "start_hotkey_listener"):
        player = ui.MusicPlayer()
        player.show()
        app.processEvents()
        if phase == "reset":
            assert player.btn_wave.text() == ui.tr("Моя волна")
            assert player.title_bar.logo.isVisible()
            assert player.title_bar.tinker_badge.isVisible()
            assert not player.vol_slider._handle.isNull()
            assert not player.seek_slider._handle.isNull()
            assert player.btn_play.preferences == dict(style="round", seek="seek", vol="vol")
        else:
            dialog = ui.SettingsDialog(player)
            dialog.show()
            app.processEvents()
            editor = dialog.customization
            fields = editor.fields
            if phase == "edit":
                fields["logo"].setText("🎧")
                fields["badge"].setText("(≧▽≦)")
                fields["name.Моя волна"].setText("Мой вайб")
                fields["name.Библиотека"].setText("Имба")
                fields["name.Найти"].setText("Go")
                fields["icon.play"].setText("▶")
                for key, value in (("seek","heart"), ("vol","custom"), ("style","outline")):
                    fields[key].setCurrentIndex(fields[key].findData(value))
                fields["vol_symbol"].setText("♫")
                editor.set_color("seek", "#123456")
                dialog.language_buttons["en"].click()
                for key in ui.THEMES:
                    dialog._select_theme(key)
                    app.processEvents()
                    player.grab()
                print("themes",len(ui.THEMES), flush=True)
            assert player.title_bar.logo_text.text() == "🎧"
            assert player.title_bar.badge_text.text() == "(≧▽≦)"
            assert player.btn_wave.text() == "Мой вайб"
            assert player.btn_library.text().startswith("Имба")
            assert player.btn_search.text() == "Go"
            assert player.seek_slider.symbol == "♥" and player.seek_slider.accent == "#123456"
            assert player.vol_slider.symbol == "♫" and not player.vol_slider.accent
            assert player.btn_play.preferences["icon.play"] == "▶"
            assert player.btn_play.preferences["style"] == "outline"
            if phase == "reload":
                QTimer.singleShot(300, lambda: app.activeModalWidget()._ok_btn.click())
                editor.reset.click()
                assert player.btn_wave.text() == "My Wave"
            dialog.save_and_close()
            assert dialog.result() == 1
        player.close()
        print(phase, "ok", flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 3:
        check(*sys.argv[1:])
    else:
        unittest.main()
