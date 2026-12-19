"""Run with python -B -m unittest test_keyoko. No requests to music services."""
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from library_store import identity, fingerprint, exact_copy, remove_copy, save_config, migrate


class LibraryTests(unittest.TestCase):
    def test_lyrics_clock(self):
        from audio_engine import PlaybackClock
        clock = PlaybackClock().sample(1000, 1, 10)
        clock = clock.sample(1000, 1, 10.125)
        self.assertEqual(clock.at(10.25), 1250)
        paused = clock.sample(1000, 0, 10.25)
        self.assertEqual(paused.at(20), 1250)
        resumed = paused.sample(1000, 1.5, 20)
        self.assertEqual(resumed.at(20.125), 1437.5)
        updated = resumed.sample(1440, 1.5, 20.125)
        self.assertEqual(updated.at(20.25), 1627.5)
        sought = updated.sample(1440, 1.5, 20.25, seek=True)
        self.assertEqual(sought.at(20.25), 1440)
        self.assertEqual(sought.sample(150, 0, 21, seek=True).at(22), 150)

    def test_collision(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a = root / "Song [12345].m4a"
            b = root / "Song [54321].m4a"
            a.write_bytes(b"a" * 51201)
            b.write_bytes(b"b" * 51201)
            (root/".soundcloud_downloads.txt").write_text("soundcloud 12345\n")
            self.assertFalse(remove_copy(root, "https://soundcloud.com/a/song", {}, []))
            self.assertFalse(remove_copy(root, "https://api.soundcloud.com/tracks/54321", {}, []))
            url = "https://api.soundcloud.com/tracks/12345"
            self.assertFalse(remove_copy(root, url, {}, [{"url":str(a)}]))
            self.assertTrue(remove_copy(root, url, {}, []))
            self.assertTrue(b.exists())
            self.assertFalse(a.exists())

    def test_download_validation(self):
        from library_store import valid_audio_file
        from workers import LikesDownloadThread
        import common, workers
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            url = "https://soundcloud.com/test/item"
            path = root / "Song.mp3"
            path.write_bytes(b"x" * 51201)
            meta = fingerprint(root, path)
            copies = {identity(url): meta}
            cfg = SimpleNamespace(data={"downloads": copies})
            track = dict(url=url, title="Song")
            with patch.object(common, "get_config", return_value=cfg), \
                 patch.object(workers, "get_config", return_value=cfg), \
                 patch.object(workers, "network_call", return_value=str(path)) as fetch:
                for size in (0, 1, 51200):
                    path.write_bytes(bytes(size))
                    self.assertFalse(valid_audio_file(path))
                    self.assertFalse(exact_copy(root, url, copies))
                    worker = LikesDownloadThread([track], td)
                    saved = []
                    worker.downloaded.connect(lambda *args: saved.append(args))
                    worker.run()
                    self.assertFalse(saved)
                self.assertEqual(fetch.call_count, 3)
                path.write_bytes(bytes(51201))
                self.assertTrue(valid_audio_file(path))
                self.assertFalse(exact_copy(root, url, {}))
                self.assertFalse(exact_copy(root / "other", url, copies))

    def test_copy_interruption(self):
        from workers import LikesDownloadThread
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "song.mp3"
            source.write_bytes(b"x" * 51201)
            target = root / "downloads"
            worker = LikesDownloadThread([], str(target))
            self.assertFalse(worker._copy_local(str(source), lambda: True))
            self.assertEqual(list(target.iterdir()), [])
            self.assertEqual(source.read_bytes(), b"x" * 51201)

    def test_replaced(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a = root / "x.mp3"
            a.write_bytes(b"1" * 51201)
            key = "https://soundcloud.com/test/item"
            copies = {identity(key):fingerprint(root, a)}
            self.assertEqual(exact_copy(root, key, copies), str(a))
            a.write_bytes(b"2" * 51202)
            self.assertFalse(remove_copy(root, key, copies, []))
            self.assertFalse(remove_copy(root/"subfolder", str(a), {}, []))
            self.assertTrue(a.exists())

    def test_config(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"test.json"
            data = {"playlists":{"Default":[{"url":"a"}], "more":[{"url":"a"}]}}
            migrate(data)
            self.assertEqual(len(data["favorites"]), 1)
            save_config(p,data)
            data["playlists"] = {}
            save_config(p,data)
            save_config(p,data)
            self.assertIn("Default",json.loads(Path(str(p)+".bak").read_text())["playlists"])
            self.assertFalse(json.loads(p.read_text())["playlists"])

    def test_secrets(self):
        from library_store import secrets_for_ui
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/"profile.json"
            data = {"playlists":{}, "proxy":"test-proxy", "vk_token":"example-token"}
            save_config(path, data)
            data["volume"] = 20
            save_config(path, data)
            for p in (path, Path(str(path)+".bak")):
                self.assertNotIn("example-token", p.read_text())
                self.assertNotIn("test-proxy", p.read_text())
            self.assertEqual(secrets_for_ui(json.loads(path.read_text())), data)

    def test_job(self):
        import isolated_job
        self.assertEqual(isolated_job.run_job("search_tracks", ["", "youtube"]), [])
        with self.assertRaises(TimeoutError):
            isolated_job.run_job("search_tracks", ["", "youtube"], timeout=.001)

    def test_ui(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        import common, workers, lyrics_ui
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QPoint, Qt, QThread
        from PyQt6.QtTest import QTest
        self.__class__.app = app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        spec = importlib.util.spec_from_file_location("main_ui",next(Path(__file__).parent.glob("*2.0.py")))
        ui = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ui)
        errors = []
        def fail(t,e,tb):
            errors.append(e)
            sys.__excepthook__(t,e,tb)
        def wait_for(pred, timeout=4):
            start = time.monotonic()
            while time.monotonic()-start < timeout:
                app.processEvents()
                if errors:
                    raise errors.pop()
                if pred():
                    return
                time.sleep(.015)
            self.fail("Timed out: "+str(pred))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ui.CONFIG_FILE = str(root/"test.json")
            ui.CONFIG_BAK_FILE = ui.CONFIG_FILE+".bak"
            ui.app_dir = lambda:td
            ui.initialize_config()
            self.assertEqual(common.downloads_dir(), os.path.join(common.app_dir(), "downloads"))
            ui.config.data["downloads_dir"] = td
            self.assertEqual(common.downloads_dir(), td)
            self.assertTrue(ui.config.save())
            ui.initialize_config()
            self.assertEqual(common.downloads_dir(), td)
            track = dict(url="https://soundcloud.com/a/song", title="Song",source="soundcloud")
            song = root/"Тест #1.wav"
            with wave.open(str(song),"wb") as w:
                w.setparams((1,2,44100,0,"NONE","not compressed"))
                w.writeframes(bytes(44100*2*6))
            # Проверка запуска на отдельной библиотеке без обращений к сети.
            existing = dict(track, url=track["url"]+"-existing", title="Already here")
            by_id = dict(track, url=track["url"]+"-id", title="Renamed", id="123456")
            missing = dict(track, url=track["url"]+"-missing", title="Missing")
            known = root/"Already here.mp3"
            known.write_bytes(song.read_bytes())
            ui.config.data["downloads"][identity(existing["url"])] = fingerprint(root, known)
            (root/"Other [123456].m4a").write_bytes(song.read_bytes())
            (root/".soundcloud_downloads.txt").write_text("soundcloud 123456\n")
            # Совпадение названий не подтверждает, что это нужная запись.
            (root/"Missing.mp3").write_bytes(song.read_bytes())
            ui.config.data["favorites"] = [existing, by_id, missing]
            downloads = []
            cancelled = []
            resolving = []
            def fake(func,*args,**kwargs):
                if func is workers.download_audio:
                    self.assertEqual(args[1],td)
                    downloads.append(args[0])
                    if args[0] == missing["url"]:
                        out = root/"Missing [99].wav"
                        out.write_bytes(song.read_bytes())
                        return str(out)
                    return str(song)
                if func is workers.get_stream_url:
                    resolving.append(args[0])
                    if args[0] == track["url"]+"-slow":
                        deadline = time.monotonic() + 2
                        while not kwargs["cancel"]() and time.monotonic() < deadline:
                            time.sleep(.01)
                        if QThread.currentThread().isInterruptionRequested():
                            cancelled.append(args[0])
                    return {"stream_url":str(song), "title":"Ready"}
                if func is workers.search_tracks:
                    if args[1]=="vk":
                        time.sleep(.45)
                    return [dict(track, url=track["url"]+args[1])]
                return {}
            with patch.object(common,"DOWNLOADS_DIR",td), patch.object(workers,"network_call",fake), \
                 patch.object(lyrics_ui,"CACHE_DIR",td), patch.object(sys,"excepthook",fail), \
                 patch.object(ui.MusicPlayer,"start_hotkey_listener"), patch.object(ui.MusicPlayer,"_build_tray"):
                win = ui.MusicPlayer()
                win.show()
                try:
                    wait_for(lambda:win._likes_thread is None)
                    self.assertEqual(downloads, [missing["url"]])
                    external = root / "external" / "Original.wav"
                    external.parent.mkdir()
                    external.write_bytes(song.read_bytes())
                    local = dict(url=str(external), title="Original", source="local")
                    win.toggle_star(local)
                    wait_for(lambda:win._likes_thread is None)
                    self.assertEqual((root/external.name).read_bytes(), external.read_bytes())
                    win.toggle_star(local)
                    self.assertFalse((root/external.name).exists())
                    self.assertTrue(external.exists())
                    self.assertTrue(win.is_in_current_playlist(str(external)))
                    win.toggle_membership(local)
                    self.assertEqual(downloads, [missing["url"]])
                    win.open_library()
                    lib = win.library_view
                    wait_for(lib.overview_scroll.hasFocus)
                    def check_wallpaper(area):
                        # Пробный цвет под страницей должен быть виден на пустом месте.
                        win.root_stack.setStyleSheet("#RootStack { background: #319b65; }")
                        app.processEvents()
                        vp = area.viewport()
                        pixel = vp.mapTo(win.root_stack, QPoint(vp.width()-12, vp.height()-12))
                        image = win.root_stack.grab().toImage()
                        color = image.pixelColor(pixel * image.devicePixelRatio())
                        self.assertEqual(color.name(), "#319b65")
                        win.root_stack.setStyleSheet("")
                    check_wallpaper(lib.overview_scroll)
                    self.assertFalse(lib.overview_scroll.widget().autoFillBackground())
                    self.assertFalse(lib.overview_scroll.viewport().autoFillBackground())
                    lib.show_tracks("starred")
                    wait_for(lib.track_list.hasFocus)
                    wait_for(lambda:win._likes_thread is None)
                    self.assertEqual(downloads, [missing["url"]])
                    btn = lib.track_list.itemWidget(lib.track_list.item(2)).btn_star
                    self.assertIn("Локальная копия скачана", btn.toolTip())
                    (root/"Missing [99].wav").unlink()
                    btn.refresh()
                    self.assertIn("не скачан", btn.toolTip())
                    lib.show_tracks("starred")
                    wait_for(lambda:win._likes_thread is None)
                    btn = lib.track_list.itemWidget(lib.track_list.item(2)).btn_star
                    self.assertIn("Локальная копия скачана", btn.toolTip())
                    self.assertEqual(downloads, [missing["url"]] * 2)
                    self.assertEqual(ui.config.data["downloads"][identity(missing["url"])]["path"],
                                     str(root/"Missing [99].wav"))
                    check_wallpaper(lib.track_list)
                    self.assertFalse(lib.track_list.viewport().autoFillBackground())
                    QTest.mouseClick(lib.tracks_filter, Qt.MouseButton.LeftButton)
                    self.assertTrue(lib.tracks_filter.hasFocus())
                    lib.show_overview()
                    lib.show_tracks("starred")
                    self.assertTrue(lib.track_list.hasFocus())
                    win.close_library()
                    win.toggle_star(track)
                    dialog = ui.SettingsDialog(win)
                    start = time.monotonic()
                    dialog.reject()
                    self.assertLess(time.monotonic()-start, 1)
                    dialog.deleteLater()
                    wait_for(lambda:win._likes_thread is None)
                    self.assertTrue(win.is_starred(track["url"]))
                    self.assertIn(identity(track["url"]),ui.config.data["downloads"])
                    self.assertEqual(downloads, [missing["url"],missing["url"],track["url"]])

                    playlist = ui.config.data["playlists"][ui.config.data["current_playlist"]]
                    slow = track["url"]+"-slow"
                    playlist.extend([dict(track,url=slow),dict(track,url=track["url"]+"-fast")])
                    win.load_playlist_to_ui()
                    app.processEvents()
                    view = win.track_list
                    def press(row, x):
                        rect = view.visualItemRect(view.item(row))
                        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton,
                                         pos=QPoint(x, rect.center().y()))
                    press(1, 3)
                    self.assertEqual(win._playing_url, slow)
                    self.assertEqual(win.btn_play.mode(), "loading")
                    wait_for(lambda:slow in resolving)
                    generation = win._stream_generation
                    press(1, 45)
                    self.assertEqual(generation, win._stream_generation)
                    press(2, view.viewport().width()-2)
                    self.assertEqual(win._playing_url, track["url"]+"-fast")
                    wait_for(lambda:cancelled and win._stream_direct_url == str(song))
                    win.on_stream_ready(generation, "stale", "Old")
                    self.assertEqual(win._stream_direct_url, str(song))
                    for visible in (False, True, False):
                        win.lyrics_panel.setVisible(visible)
                        app.processEvents()
                        centers = [w.mapTo(win, w.rect().center()).x() for w in
                                   (win.lbl_title, win.lbl_meta, win.lbl_now_playing, win.seek_slider)]
                        self.assertLessEqual(max(centers)-min(centers),1)
                    win.stop_playback()
                    generation = win._stream_generation
                    rect = view.visualItemRect(view.item(2))
                    press(2, ui.close_rect_for(rect).center().x())
                    self.assertEqual(win._stream_generation, generation)
                    self.assertEqual(view.count(), 2)
                    del playlist[-1:]
                    win.toggle_membership(track)
                    self.assertFalse(win.is_in_current_playlist(track["url"]))
                    self.assertTrue(song.exists())
                    self.assertTrue(win.is_starred(track["url"]))
                    win.library_view.show_tracks("starred")
                    win._start_search("test", workers.ALL_SOURCES)
                    wait_for(lambda:bool(win.current_search_results))
                    self.assertTrue(win._search_in_progress)
                    wait_for(lambda:not win._search_in_progress)
                    self.assertEqual(len(win.current_search_results),3)
                    win._search_queue_active = True
                    win._search_queue = [track]
                    win.play_url(track["url"],"Song")
                    wait_for(lambda:win.player.get_time()>100)
                    self.assertNotIn(track["url"], resolving)
                    self.assertIn("Локальный файл", win.lbl_meta._full)
                    self.assertEqual(win._search_queue_index(),0)
                    self.assertEqual(win._stream_direct_url,str(song))
                    for _ in range(8):
                        win.play_url(track["url"],"Song")
                    wait_for(lambda:win._stream_direct_url == str(song) and win.player.is_playing())
                    win.on_stream_error(win._stream_generation, "offline")
                    wait_for(lambda:win._stream_retries == 1)
                    win.play_url(track["url"],"Song")
                    wait_for(lambda:win._stream_direct_url == str(song))
                    win.toggle_star(track)
                    wait_for(lambda:not song.exists())
                    self.assertFalse(win.is_starred(track["url"]))
                    win._start_search("closing", workers.ALL_SOURCES)
                    win.root_stack.setCurrentIndex(0)
                    (root/"Test.lrc").write_text(
                        "[00:01.00] One\n[00:01.10] Two\n[00:01.20] Three", encoding="utf-8")
                    panel = win.lyrics_panel
                    panel.search("Test")
                    wait_for(lambda:panel._kind == "lrc")
                    self.assertEqual(panel._sync_timer.interval(), 25)
                    with patch.object(panel, "_position_ms", return_value=880) as position:
                        wait_for(lambda:panel._idx == 0)
                        win.activateWindow()
                        wait_for(win.isActiveWindow)
                        QTest.keyClick(win, Qt.Key.Key_F8)
                        self.assertEqual(panel._idx, 1)
                        QTest.keyClick(win, Qt.Key.Key_F7)
                        self.assertEqual(panel._idx, 0)
                        panel._later.click()
                        self.assertEqual(panel._idx, -1)
                        panel._reset.click()
                        self.assertEqual(panel._idx, 0)
                        position.return_value = 1080
                        wait_for(lambda:panel._idx == 2)
                        position.return_value = 879
                        wait_for(lambda:panel._idx == -1)
                    panel.hide()
                    self.assertFalse(panel._sync_timer.isActive())
                    with patch.object(lyrics_ui, "run_job", lambda *a,**k:time.sleep(.15)):
                        win.lyrics_panel.search("Missing lyrics")
                        win.close()
                        wait_for(lambda: win._shutdown_ready)
                finally:
                    if not win._shutdown_pending:
                        win.close()
                    wait_for(lambda:win._shutdown_ready)
                    app.processEvents()
                    self.assertFalse(win._threads)


if __name__ == "__main__":
    unittest.main()
