"""Exercise the wave queue with real Qt threads and VLC, offline."""
import importlib.util
import json
from blocked_tracks import BlockedTracks
import os
import tempfile
import time
import unittest
import wave
from pathlib import Path
from threading import Event
from unittest.mock import patch, MagicMock


class WaveTests(unittest.TestCase):
    def test_artist_exclusions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            store = BlockedTracks(path)
            store.artists.add("  Тест   BAND - Topic ")
            store.artists.add("Second")
            loaded = BlockedTracks(path)
            self.assertEqual(loaded.artists.rows, {"тест band", "second"})
            self.assertTrue(loaded.matches(dict(uploader="Тест Band feat. Guest")))
            self.assertTrue(loaded.matches(dict(title="ТЕСТ Band — Song")))
            self.assertFalse(loaded.matches(dict(uploader="Тест Band Plus")))
            loaded.artists.remove("Тест Band")
            self.assertEqual(BlockedTracks(path).artists.rows, {"second"})

    def test_cross_provider(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            store = BlockedTracks(path)
            store.add(dict(url="https://youtu.be/123456789ab", source="youtube",
                           title="Артист — Песня (Official Video)", uploader="Label"))
            loaded = BlockedTracks(path)
            self.assertTrue(loaded.matches(dict(url="https://youtube.com/watch?v=123456789ab")))
            other = dict(url="https://vk.com/audio-1_2", source="vk", uploader="АРТИСТ", title="Песня [HD]")
            self.assertTrue(loaded.matches(other))
            self.assertFalse(loaded.matches(dict(other, uploader="Другой")))
            import workers
            worker = workers.WaveWorker()
            ready = []
            worker.wave_ready.connect(lambda _, rows: ready.extend(rows))
            entry = dict(other, source="soundcloud", url="https://soundcloud.com/test/alias", duration=180)
            alternative = dict(entry, title="Another song", url="https://soundcloud.com/test/another")
            with patch.object(workers, "network_call", return_value=[entry, alternative]):
                worker.run(["query"], source="soundcloud", blocked=loaded)
            self.assertEqual([t["url"] for t in ready], [alternative["url"]])
            loaded.add(other)
            self.assertEqual(len(loaded.rows), 1)
            loaded.clear()
            self.assertFalse(BlockedTracks(path).matches(other))

    def test_transitions(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication
        import workers, common
        self.addCleanup(common.set_config, common.get_config())
        app = QApplication.instance() or QApplication([])
        self.__class__.app = app
        app.setQuitOnLastWindowClosed(False)
        spec = importlib.util.spec_from_file_location("wave_ui", next(Path(__file__).parent.glob("*2.0.py")))
        ui = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ui)

        def until(predicate, seconds=6):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                app.processEvents()
                if predicate():
                    return
                time.sleep(.01)
            self.fail(f"Timeout: {predicate}, searches={searches}, resolved={resolved}, pending={win._pending}")

        searches, resolved = [], []
        release = Event()

        def network(func, url, *args, **kwargs):
            if func is workers.search_tracks:
                searches.append(args[0])
                return [dict(url=f"https://soundcloud.com/test/{name}", title=name,
                             uploader=name, duration=180, source="soundcloud")
                        for name in "Amber Blue Copper Diamond Emerald Fire Gold Hazel Indigo Jade".split()]
            if func is workers.get_stream_url:
                resolved.append(url)
                if len(resolved) == 3:
                    release.wait(5)
                if len(resolved) == 5:
                    return dict(stream_url="https://example.invalid/audio.wav", duration=180)
                return dict(stream_url=str(song), duration=180)
            return {}

        with tempfile.TemporaryDirectory() as folder, patch.object(workers, "network_call", network), \
                patch.object(ui.MusicPlayer, "start_hotkey_listener"), patch.object(ui.MusicPlayer, "_build_tray"), \
                patch.object(ui.MusicPlayer, "_update_cover_for_track"), patch.object(ui.MusicPlayer, "_lyrics_on_track_change"):
            ui.CONFIG_FILE = str(Path(folder)/"test.json")
            ui.CONFIG_BAK_FILE = ui.CONFIG_FILE+".bak"
            ui.app_dir = lambda: folder
            ui.initialize_config()
            ui.config.data.update(downloads_dir=folder, wave_sources=["soundcloud"])
            song = Path(folder)/"silence.wav"
            with wave.open(str(song), "wb") as stream:
                stream.setparams((1, 2, 44100, 0, "NONE", "PCM"))
                stream.writeframes(bytes(44100*2*2))
            response = MagicMock(status_code=200, headers={"Content-Length": str(song.stat().st_size)})
            response.iter_content.return_value = [song.read_bytes()]
            get = self.enterContext(patch.object(workers.requests, "get"))
            get.return_value.__enter__.return_value = response
            win = ui.MusicPlayer()
            win._daily_start.stop()
            try:
                win.start_wave()
                until(lambda: win._stream_has_played and win._preloaded)
                second = win._preload_url
                until(lambda: win._playing_url == second and win._stream_has_played)
                until(lambda: len(resolved) == 3)
                third = win._preload_url
                win.btn_next.click()
                win.btn_next.click()
                self.assertTrue(win._waiting_preload)
                release.set()
                until(lambda: win._playing_url == third and win._preloaded)
                fourth = win._preload_url
                hidden = dict(win._pending)
                ui.config.data["favorites"].append(hidden)
                win._refresh_ratings()
                self.assertTrue(win.btn_favorite.is_active())
                win.btn_block.click()
                self.assertFalse(win.btn_favorite.is_active())
                self.assertFalse(win.is_starred(third))
                self.assertTrue(BlockedTracks(ui.CONFIG_FILE).matches(hidden))
                self.assertNotIn(third, [t["url"] for t in win._wave_history])
                self.assertEqual(win._playing_url, fourth)
                self.assertEqual(win._stream_direct_url, str(song))
                self.assertEqual(searches, ["soundcloud"])
                self.assertEqual(len(resolved), len(set(resolved)))
                until(lambda: win._preloaded and win._preloaded[1] in win._wave_files)
                buffered = Path(win._preloaded[1])
                self.assertEqual(buffered.read_bytes(), song.read_bytes())
                old = win._preload_id
                ui.config.data["wave_sources"] = ["youtube"]
                win.on_wave_mood_changed(None)
                win._preload_ready(old, "stale", "", 180, "")
                self.assertIsNone(win._preloaded)
                self.assertFalse(buffered.exists())
                until(lambda: "youtube" in searches)
                win.stop_wave()
                win._daily_start.stop()
                ui.config.data["wave_sources"] = ["soundcloud"]
                rows = win._daily_lists()
                rows[0] = [hidden] + [dict(url="https://soundcloud.com/test/"+name, title=name,
                                          uploader="Band", duration_sec=180, source="soundcloud")
                                      for name in ("North", "South", "West")]
                previous = win._playing_url
                win.open_daily(0)
                self.assertEqual(win._playing_url, previous)
                win.play_from_search(win.search_page.track_data()[0])
                until(lambda: win._stream_has_played and win._preloaded)
                self.assertTrue(win._playing_url.endswith("North"))
                rows[1] = [dict(rows[0][0], title="East", url="https://soundcloud.com/test/East")]
                queue = win._search_queue
                win.close_search_page()
                win.open_daily(1)
                self.assertIs(queue, win._search_queue)
                self.assertTrue(win._playing_url.endswith("North"))
                win.open_daily(0)
                win.btn_block.click()
                self.assertTrue(win._playing_url.endswith("South"))
                self.assertEqual(len(win._daily_lists()[0]), 2)
                self.assertEqual(len(win.search_page.track_data()), 2)
                until(lambda: win._preloaded)
                win._preloaded = (time.monotonic(), str(song), "Band — North", 180, "")
                win.btn_next.click()
                self.assertTrue(win._playing_url.endswith("South"))
                self.assertEqual(len(win._search_queue), 1)
                self.assertEqual(len(json.loads(win.blocked.path.read_text("utf8"))), 2)
                win._daily_start.stop()
                from catalog import metadata, priority
                for flag in (dict(channel_is_verified=True), dict(user={"verified":True}), dict(main_artists=[{"id":1}])):
                    self.assertGreater(priority(metadata(flag)), priority({"title":"cover"}))
                artist = dict(uploader="Band - Topic", source="youtube", title="Example",
                              album="Studio", url="https://www.youtube.com/watch?v=ABCDEFGHIJK")
                tracks = [dict(artist, url=artist["url"][:-1]+str(i), title=str(i), plays=i) for i in range(10)]
                profile = win.profile
                expiry = time.monotonic()+120
                profile.cache["Band", "", "youtube"] = expiry, (tracks, [], "")
                profile.cache["Band", "Studio", "youtube"] = expiry, (tracks, [], "")
                win._pending.update(artist)
                win._display_metadata(False)
                self.assertEqual(win.lbl_album._full, "Studio")
                self.assertIn("Band", win.lbl_meta._full)
                self.assertNotIn("Topic", win.lbl_meta._full)
                win.open_profile(artist)
                self.assertEqual(len(profile.cards), 9)
                self.assertEqual(profile.cards[0].data["title"], "9")
                win.open_profile(artist, True)
                self.assertEqual(len(profile.cards), 10)
                self.assertEqual(profile.cards[0].data["title"], "0")
                profile.back()
                self.assertEqual(profile.key[1], "")
                for key in ui.THEME_ORDER:
                    win.set_theme(key)
                    self.assertFalse(win.btn_block.grab().isNull())
                    self.assertFalse(profile.grab().isNull())
                profile.dislike.click()
                self.assertIn("band", BlockedTracks(ui.CONFIG_FILE).artists.rows)
                self.assertFalse(profile.dislike.isEnabled())
                dialog = ui.SettingsDialog(win)
                for code, tooltip, label in (("en", "Never play again", "Clear blocked tracks (2)"),
                                              ("ru", "Больше не предлагать", "Очистить чёрный список треков (2)")):
                    dialog.language_buttons[code].click()
                    self.assertEqual(win.btn_block.toolTip(), tooltip)
                    self.assertEqual(dialog.clear_blocked.text(), label)
                    self.assertEqual(dialog.browse_blocked.text(), "Blocked tracks" if code=="en" else "Заблокированные треки")
                profile.back()
                self.assertEqual(win.root_stack.currentIndex(), 2)
                from widgets import RowButton
                def unblock():
                    popup = app.activeModalWidget()
                    popup.findChildren(RowButton)[0].click()
                    popup.accept()
                ui.QTimer.singleShot(0, unblock)
                dialog.browse_artists.click()
                self.assertFalse(BlockedTracks(ui.CONFIG_FILE).artists.rows)
                self.assertTrue(profile.dislike.isEnabled())
                ui.QTimer.singleShot(0, unblock)
                dialog.browse_blocked.click()
                self.assertEqual(len(BlockedTracks(ui.CONFIG_FILE).rows), 1)
                with patch.object(ui.KeyokoDialog, "confirm", side_effect=[False, True]):
                    dialog.clear_blocked.click()
                    self.assertEqual(len(win.blocked.rows), 1)
                    dialog.clear_blocked.click()
                    self.assertFalse(BlockedTracks(ui.CONFIG_FILE).rows)
                    self.assertFalse(dialog.clear_blocked.isEnabled())
                dialog.reject()
            finally:
                release.set()
                win.close()
                until(lambda: win._shutdown_ready)
                self.assertFalse(win._threads)
