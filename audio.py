"""Song playback at any speed, with pitch following speed (like osu!'s Nightcore), and hitsounds."""
import sys
import threading
import time
from bisect import bisect_right
from pathlib import Path

import pygame

BASE_FREQ      = 44100   # the song is decoded at this rate; playback at rate r runs the mixer at r × it
MASTER_VOLUME  = 0.65    # 100% on a volume slider plays at this level
MIXER_CHANNELS = 32      # dense streams overlap many hitsounds
MIXER_BUFFER   = 256     # samples; smaller = less delay before a sound is heard
HIT_POLL_S     = 0.001   # how often the hitsound scheduler checks the song clock
SONG_CHANNEL   = 0       # reserved for the song, so hitsounds never take it

HITSOUND_DIR   = Path(__file__).parent / "hitsound"
HITSOUND_FILES = {"don": "taiko-normal-hitnormal.wav", "kat": "taiko-normal-hitclap.wav"}

_mixer_generation = 0    # bumped on every (re)open by us: Sounds from an older mixer are invalid
_mixer_lock = threading.RLock()   # the hitsound thread never plays while the mixer reopens


def _open_mixer(freq: int, size: int = -16, channels: int = 2) -> None:
    """
    (Re)open the mixer at exactly `freq` with a small buffer; SDL converts to the
    device's rate itself. The first call always reopens, since a mixer opened
    elsewhere may have a larger buffer.
    """
    global _mixer_generation
    with _mixer_lock:
        if _mixer_generation == 0 or pygame.mixer.get_init() != (freq, size, channels):
            pygame.mixer.quit()
            pygame.mixer.init(frequency=freq, size=size, channels=channels,
                              buffer=MIXER_BUFFER, allowedchanges=0)
            _mixer_generation += 1
        pygame.mixer.set_num_channels(MIXER_CHANNELS)
        pygame.mixer.set_reserved(SONG_CHANNEL + 1)


class SongPlayer:
    """
    Decodes the song once, then plays it from any position at any rate by
    reopening the mixer at rate × BASE_FREQ. The same samples played faster are
    higher pitched, exactly like resampling. Positions are song milliseconds.
    """

    def __init__(self, path) -> None:
        _open_mixer(BASE_FREQ)
        _, self._size, self._channels = pygame.mixer.get_init()
        self._pcm = memoryview(pygame.mixer.Sound(str(path)).get_raw())
        self._frame_bytes = abs(self._size) // 8 * self._channels
        self._rate = 1.0
        self._volume = 1.0
        self._sound = None
        self._channel = None
        self._start_ms = 0.0
        self._start_tick = 0

    @property
    def length_ms(self) -> float:
        return len(self._pcm) / self._frame_bytes / BASE_FREQ * 1000.0

    def play(self, pos_ms: float, rate: float) -> None:
        """Play from pos_ms at `rate` (1.0 = normal; 1.5 = DT/NC speed and pitch)."""
        with _mixer_lock:
            self.stop()
            if rate != self._rate:
                _open_mixer(round(BASE_FREQ * rate), self._size, self._channels)
                self._rate = rate
            start = int(pos_ms / 1000.0 * BASE_FREQ) * self._frame_bytes
            if not 0 <= start < len(self._pcm):
                return
            self._sound = pygame.mixer.Sound(buffer=self._pcm[start:])
            self._sound.set_volume(self._volume * MASTER_VOLUME)
            self._channel = pygame.mixer.Channel(SONG_CHANNEL)
            self._channel.play(self._sound)
            self._start_ms = pos_ms
            self._start_tick = pygame.time.get_ticks()

    def stop(self) -> None:
        with _mixer_lock:
            if self._channel is not None:
                self._channel.stop()
            self._channel = None
            self._sound = None

    def busy(self) -> bool:
        return self._channel is not None and self._channel.get_busy()

    def position_ms(self) -> float | None:
        """Current song position, or None when not playing."""
        if not self.busy():
            return None
        return self._start_ms + (pygame.time.get_ticks() - self._start_tick) * self._rate

    def set_volume(self, volume: float) -> None:
        """volume is the slider value, 0–1."""
        self._volume = volume
        if self._sound is not None:
            self._sound.set_volume(volume * MASTER_VOLUME)

    def close(self) -> None:
        """Stop and put the mixer back at its normal rate for whatever plays next."""
        self.stop()
        _open_mixer(BASE_FREQ, self._size, self._channels)
        self._rate = 1.0


class HitSounds:
    """
    Don and kat hitsounds (big notes use their colour's). They're reloaded after
    the mixer reopens at another rate, so they keep their own pitch at any speed.
    Missing files mean no hitsound for that colour.
    """

    def __init__(self, folder: Path = HITSOUND_DIR) -> None:
        self._files = {colour: folder / name for colour, name in HITSOUND_FILES.items()}
        self._sounds: dict[str, pygame.mixer.Sound] = {}
        self._generation = None
        self._volume = 1.0

    def play(self, colour: str) -> None:
        with _mixer_lock:
            if not pygame.mixer.get_init():
                return
            if self._generation != _mixer_generation:
                self._load()
            sound = self._sounds.get(colour)
            if sound is not None:
                sound.play()

    def set_volume(self, volume: float) -> None:
        """volume is the slider value, 0–1."""
        self._volume = volume
        for sound in self._sounds.values():
            sound.set_volume(volume * MASTER_VOLUME)

    def _load(self) -> None:
        self._generation = _mixer_generation
        self._sounds = {}
        for colour, path in self._files.items():
            try:
                self._sounds[colour] = pygame.mixer.Sound(str(path))
            except (pygame.error, FileNotFoundError):
                continue
        self.set_volume(self._volume)


class HitScheduler:
    """
    Plays hitsounds on the song's own clock from a background thread, checking
    about every millisecond. Triggering them from the drawing loop instead would
    make each one late by up to a frame, and by a different amount every time.
    """

    def __init__(self, song: SongPlayer, hitsounds: HitSounds,
                 hits: list[tuple[float, str]]) -> None:
        """hits: (song position in ms, colour) of every hit note, in time order."""
        self._song = song
        self._hitsounds = hitsounds
        self._times = [t for t, _ in hits]
        self._colours = [c for _, c in hits]
        self._next = len(hits)
        self._active = False
        self._closed = False
        self._lock = threading.Lock()   # start/stop never interleave with a check-and-play
        sys.setswitchinterval(HIT_POLL_S)   # let this thread in between drawing work
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def start(self, pos_ms: float) -> None:
        """The song (re)started at pos_ms: hits from there on are due."""
        with self._lock:
            self._next = bisect_right(self._times, pos_ms - 1e-6)
            self._active = True

    def stop(self) -> None:
        with self._lock:
            self._active = False

    def close(self) -> None:
        self._closed = True
        self._thread.join()

    def _run(self) -> None:
        while not self._closed:
            with self._lock:
                pos = self._song.position_ms() if self._active else None
                while (pos is not None and self._next < len(self._times)
                       and self._times[self._next] <= pos):
                    self._hitsounds.play(self._colours[self._next])
                    self._next += 1
            time.sleep(HIT_POLL_S)
