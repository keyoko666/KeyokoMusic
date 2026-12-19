"""Offscreen localization tests using a temporary profile and no network."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class LanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        spec = importlib.util.spec_from_file_location(
            "localized_player", next(Path(__file__).parent.glob("*2.0.py")))
        cls.ui = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.ui)

    def setUp(self):
        import common
        from translation_ui import activate_language
        from locales import language
        ui = self.ui
        self.addCleanup(activate_language, language())
        self.addCleanup(common.set_config, common.get_config())
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "settings.json"
        self.enterContext(patch.multiple(ui, CONFIG_FILE=str(self.path),
                                        CONFIG_BAK_FILE=str(self.path) + ".bak",
                                        app_dir=lambda: folder))
        ui.initialize_config()

    def test_first_run(self):
        from PyQt6.QtCore import QTimer
        ui = self.ui
        self.assertNotIn("language", ui.config.data)
        QTimer.singleShot(30, lambda: self.app.activeModalWidget().buttons["en"].click())
        self.assertTrue(ui.choose_initial_language())
        self.assertEqual(json.loads(self.path.read_text("utf-8"))["language"], "en")
        ui.initialize_config()
        with patch.object(ui, "LanguageDialog", side_effect=AssertionError):
            self.assertTrue(ui.choose_initial_language())
        self.assertEqual(ui.tr("Настройки"), "Settings")

    def test_switch_while_open(self):
        ui = self.ui
        ui.config.data["playlists"]["Настройки"] = []
        ui.config.save()
        with patch.object(ui.MusicPlayer, "_build_tray"), \
                patch.object(ui.MusicPlayer, "start_hotkey_listener"):
            player = ui.MusicPlayer()
            player.show()
            self.addCleanup(player.close)
            self.app.processEvents()
            player.open_library()
            player.library_view.show_tracks("starred")
            player.search_page.start("Моя волна", "«Моя волна»")
            player.lyrics_panel._show_status(ui.tr("Ищем текст песни…"))
            player.cycle_repeat()
            player.search_page.append_results([
                dict(title="Настройки", url="example.wav", source="local")
            ])
            row = player.search_page.result_list
            action = row.itemWidget(row.item(0)).btn_list
            dialog = ui.SettingsDialog(player)
            dialog.show()
            self.addCleanup(dialog.reject)
            self.app.processEvents()
            old_theme = ui.config.data["theme"]
            dialog._select_theme("sakura")
            dialog._on_likes_progress(2, 4, "Моя волна", 50)
            for code in ("en", "ru", "en"):
                dialog.language_buttons[code].click()
                self.app.processEvents()
                en = code == "en"
                saved = json.loads(self.path.read_text("utf-8"))
                self.assertEqual(saved["language"], code)
                self.assertEqual(saved["theme"], old_theme)
                self.assertIn("Настройки", saved["playlists"])
                self.assertEqual(dialog.windowTitle(), "Settings" if en else "Настройки")
                self.assertEqual(player.btn_wave.text(), "My Wave" if en else "Моя волна")
                self.assertEqual(player.library_view.tracks_title.text(),
                                 "Starred Tracks" if en else "Треки со звёздочкой")
                self.assertEqual(player.search_page.input.text(), "Моя волна")
                self.assertEqual(action.accessibleName(), action.toolTip())
                self.assertEqual(action.toolTip(), "Add to current playlist" if en
                                 else "Добавить в текущий плейлист")
                self.assertEqual(player.search_page.btn_find.text(),
                                 "Searching…" if en else "Поиск…")
                self.assertEqual(player.lyrics_panel._status.text(),
                                 "Looking for lyrics…" if en else "Ищем текст песни…")
                self.assertEqual(player.wave_mood_combo.itemText(0), "Any" if en else "Любое")
                self.assertTrue(dialog.font_combo.itemText(0).startswith("Auto" if en else "Авто"))
                self.assertEqual(dialog.likes_status.text(),
                                 "2 of 4 · Моя волна" if en else "2 из 4 · Моя волна")
                self.assertEqual(player.btn_repeat.toolTip(),
                                 "Repeat: all" if en else "Повтор: весь список")
            dialog.reject()
            ui.initialize_config()
            self.assertEqual(ui.config.data["language"], "en")
            self.assertEqual(ui.config.data["theme"], old_theme)

    def test_invalid_language_and_write_failure(self):
        ui = self.ui
        ui.config.data["language"] = "invalid"
        ui.config.save()
        ui.initialize_config()
        self.assertEqual(ui.tr("Настройки"), "Настройки")
        ui.config.read_only = True
        with self.assertLogs("keyoko.storage", level="ERROR"):
            self.assertFalse(ui.config.save_language("en"))
        self.assertEqual(ui.tr("Настройки"), "Настройки")
        self.assertEqual(json.loads(self.path.read_text("utf-8"))["language"], "invalid")
