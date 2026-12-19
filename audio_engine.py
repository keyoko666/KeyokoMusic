"""LibVLC calls run serially on one thread. GUI reads immutable snapshots."""
from locales import tr
import logging
import queue
import time
from dataclasses import dataclass
from PyQt6.QtCore import QThread, pyqtSignal
import vlc

log = logging.getLogger("keyoko.audio")


def attach_media(instance, player, source, options=()):
    media = instance.media_new(source)
    if media is None:
        raise RuntimeError(tr("VLC не смог открыть источник"))
    try:
        for option in options:
            media.add_option(option)
        player.set_media(media)
    finally:
        media.release()


def dispose(player, instance):
    for obj, method in ((player,"stop"), (player,"release"), (instance,"release")):
        if obj is not None:
            try:
                getattr(obj, method)()
            except Exception:
                log.exception("VLC %s", method)


@dataclass(frozen=True)
class PlaybackClock:
    """Immutable VLC sample. Only the lyrics UI extrapolates playback time."""
    raw_ms: int = 0
    anchor_ms: float = 0
    stamp: float = 0
    rate: float = 0
    floor_ms: float = 0

    def at(self, now):
        # Stop extrapolating if a stream stalls without reporting Buffering.
        elapsed = min(0.6, max(0, now - self.stamp))
        return max(self.floor_ms, self.anchor_ms + elapsed * 1000 * self.rate)

    def sample(self, raw_ms, rate, now, *, seek=False):
        if not seek and raw_ms == self.raw_ms:
            if rate == self.rate:
                return self
            # Pause, resume or rate change between two VLC time updates.
            return PlaybackClock(raw_ms, self.at(now), now, rate)
        # A slightly late poll must not briefly highlight the previous line.
        previous = self.at(now)
        floor = previous if not seek and 0 < previous - raw_ms < 100 else 0
        return PlaybackClock(raw_ms, raw_ms, now, rate, floor)


class AudioEngine(QThread):
    failed = pyqtSignal(int, str)

    def __init__(self, args, volume):
        super().__init__()
        self.args = tuple(args)
        self.volume = volume
        self.commands = queue.Queue()
        self.generation = 0
        self.snapshot = (0, vlc.State.Stopped, 0, 0, 0., PlaybackClock())

    def reset(self, generation, args=None):
        self.generation = generation
        self.commands.put((generation, "reset", None if args is None else tuple(args)))

    def open(self, url, options=()):
        self.commands.put((self.generation, "open", (url, tuple(options))))

    def _call(self, name, *args):
        self.commands.put((self.generation, name, args))

    def audio_set_volume(self, value):
        self.volume = value
        self._call("audio_set_volume", value)

    def pause(self):
        self._call("set_pause", 1)

    def play(self):
        self._call("set_pause", 0)

    def set_time(self, value):
        self._call("set_time", value)

    def set_position(self, value):
        self._call("set_position", value)

    def get_state(self):
        return self.snapshot[1] if self.generation == self.snapshot[0] else vlc.State.Opening

    def is_playing(self):
        return self.get_state() == vlc.State.Playing

    def get_time(self):
        return self.snapshot[2]

    def lyrics_time(self, fallback_length=0):
        gen, _, raw, length, position, clock = self.snapshot
        if gen != self.generation:
            return 0
        length = length if length > 0 else fallback_length
        ms = clock.at(time.perf_counter())
        if raw <= 0 and 0 < position <= 1 and length > 0:
            ms = max(ms, position * length)
        return min(ms, length) if length > 0 else ms

    def get_length(self):
        return self.snapshot[3]

    def get_position(self):
        return self.snapshot[4]

    def shutdown(self):
        self.requestInterruption()
        self.commands.put((0, "quit", None))

    def run(self):
        instance = player = None
        active = -1
        try:
            while not self.isInterruptionRequested():
                try:
                    polling = active >= 0 and self.snapshot[1] not in (
                        vlc.State.Paused, vlc.State.Ended, vlc.State.Error)
                    gen, action, args = self.commands.get(timeout=.025 if polling else .12)
                except queue.Empty:
                    gen, action, args = active, "poll", None
                if action == "quit":
                    break
                if action == "reset" and args is not None and args != self.args:
                    self.args = args
                    dispose(player, instance)
                    player = instance = None
                    active = -1
                if gen != self.generation:
                    continue
                try:
                    if action == "reset":
                        active = -1
                        if player is not None:
                            player.stop()
                            player.set_media(None)
                        self.snapshot = (gen, vlc.State.Stopped, 0, 0, 0., PlaybackClock())
                    elif action == "open":
                        if instance is None:
                            instance = vlc.Instance("--quiet", "--no-video", *self.args)
                        if player is None:
                            player = instance.media_player_new()
                        attach_media(instance, player, *args)
                        player.audio_set_volume(self.volume)
                        if gen != self.generation:
                            continue
                        if player.play() == -1:
                            raise RuntimeError(tr("VLC отклонил аудиопоток"))
                        active = gen
                    elif active == gen and action != "poll":
                        getattr(player, action)(*args)
                    if active == gen:
                        state = player.get_state()
                        raw = player.get_time()
                        now = time.perf_counter()
                        rate = player.get_rate() if state == vlc.State.Playing else 0
                        clock = self.snapshot[5].sample(
                            max(0, raw), rate, now,
                            seek=action in ("open", "set_time", "set_position"))
                        self.snapshot = (gen, state, raw, player.get_length(),
                                         player.get_position(), clock)
                except Exception:
                    active = -1
                    log.exception("VLC %s", action)
                    self.failed.emit(gen, tr("Ошибка аудиодвижка VLC"))
        finally:
            dispose(player, instance)
