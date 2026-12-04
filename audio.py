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
CHUNK_MS       = 2000    # the song plays in chunks this long; the clock resyncs to each one's start
SNAP_MS        = 30      # a clock error up to this is absorbed over the next chunk, a bigger one jumped

HITSOUND_DIR   = Path(__file__).parent / "hitsound"
HITSOUND_FILES = {"don": "taiko-normal-hitnormal.wav", "kat": "taiko-normal-hitclap.wav"}

_mixer_generation = 0    # bumped on every (re)open by us: Sounds from an older mixer are invalid
_mixer_lock = threading.RLock()   # the hitsound thread never plays while the mixer reopens


def _resync(clock_ms: float, audio_ms: float) -> tuple[float, float]:
    """
    (clock start, speed factor) when a chunk starts at audio_ms and the clock reads
    clock_ms. The start is only seen once per mixer buffer, so the error is a few ms
    either way: jumping by it would make the notes hitch at every chunk. Instead the
    clock runs that much faster or slower until the next chunk starts. A big error
    (an underrun) is jumped.
    """
    error = audio_ms - clock_ms
    if abs(error) > SNAP_MS:
        return audio_ms, 1.0
    return clock_ms, 1.0 + error / CHUNK_MS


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

    The song plays as chunks queued back to back (seamless). When the next chunk
    starts, the clock is brought to that chunk's first sample (gradually, see
    _resync), so it follows the audio actually played: lags (underruns, a sound
    card slower than the system clock) can't add up over a long song.
    """

    def __init__(self, path) -> None:
        _open_mixer(BASE_FREQ)
        _, self._size, self._channels = pygame.mixer.get_init()
        self._pcm = memoryview(pygame.mixer.Sound(str(path)).get_raw())
        self._frame_bytes = abs(self._size) // 8 * self._channels
        self._rate = 1.0
        self._volume = 1.0
        self._sound = None           # the chunk playing
        self._queued = None          # the chunk after it
        self._queued_ms = 0.0        # … and the song position where it starts
        self._next_byte = 0          # where the chunk after that starts
        self._channel = None
        self._start_ms = 0.0
        self._start_t = 0.0          # perf_counter() at _start_ms
        self._speed = 1.0            # clock speed factor, absorbing the last chunk's error
        self.resyncs = 0             # chunk starts the clock was brought to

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
            self._next_byte = start
            self._channel = pygame.mixer.Channel(SONG_CHANNEL)
            _, self._sound = self._chunk()
            self._channel.play(self._sound)
            self._start_ms, self._start_t, self._speed = pos_ms, time.perf_counter(), 1.0
            self._queue_next()

    def _chunk(self):
        """(song ms, Sound) of the next chunk, from _next_byte on."""
        start = self._next_byte
        size = int(CHUNK_MS / 1000.0 * BASE_FREQ) * self._frame_bytes
        self._next_byte = min(len(self._pcm), start + size)
        sound = pygame.mixer.Sound(buffer=self._pcm[start:self._next_byte])
        sound.set_volume(self._volume * MASTER_VOLUME)
        return start / self._frame_bytes / BASE_FREQ * 1000.0, sound

    def _queue_next(self) -> None:
        if self._next_byte >= len(self._pcm):
            self._queued = None
            return
        self._queued_ms, self._queued = self._chunk()
        self._channel.queue(self._queued)

    def stop(self) -> None:
        with _mixer_lock:
            if self._channel is not None:
                # Stopping a channel starts the sound queued on it (the next chunk):
                # stop again until it's silent
                for _ in range(3):
                    self._channel.stop()
                    if not self._channel.get_busy():
                        break
            self._channel = None
            self._sound = self._queued = None

    def busy(self) -> bool:
        return self._channel is not None and self._channel.get_busy()

    def position_ms(self) -> float | None:
        """Current song position, or None when not playing."""
        with _mixer_lock:
            if not self.busy():
                return None
            now = time.perf_counter()
            if self._queued is not None and self._channel.get_queue() is None:
                # the queued chunk just started: the audio is at its first sample
                self._start_ms, self._speed = _resync(self._clock(now), self._queued_ms)
                self._start_t = now
                self._sound = self._queued
                self.resyncs += 1
                self._queue_next()
            return self._clock(now)

    def _clock(self, now: float) -> float:
        return self._start_ms + (now - self._start_t) * 1000.0 * self._rate * self._speed

    def set_volume(self, volume: float) -> None:
        """volume is the slider value, 0–1."""
        self._volume = volume
        for sound in (self._sound, self._queued):
            if sound is not None:
                sound.set_volume(volume * MASTER_VOLUME)

    def close(self) -> None:
        """Stop and put the mixer back at its normal rate for whatever plays next."""
        self.stop()
        _open_mixer(BASE_FREQ, self._size, self._channels)
        self._rate = 1.0


class SilentSong:
    """
    A SongPlayer for a map whose song file is missing (e.g. a map only lazer has):
    no sound, but the same clock, so notes and hitsounds still play in time.
    """

    def __init__(self, length_ms: float) -> None:
        self.length_ms = length_ms
        self._rate = 1.0
        self._start_ms = 0.0
        self._start = None

    def play(self, pos_ms: float, rate: float) -> None:
        self._start_ms, self._rate, self._start = pos_ms, rate, time.perf_counter()

    def stop(self) -> None:
        self._start = None

    def busy(self) -> bool:
        return self._start is not None and self._now() < self.length_ms

    def _now(self) -> float:
        return self._start_ms + (time.perf_counter() - self._start) * 1000.0 * self._rate

    def position_ms(self) -> float | None:
        return self._now() if self.busy() else None

    def set_volume(self, volume: float) -> None:
        pass

    def close(self) -> None:
        self.stop()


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
        self._wake = threading.Event()  # set when playback starts or the scheduler closes
        sys.setswitchinterval(HIT_POLL_S)   # let this thread in between drawing work
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def start(self, pos_ms: float) -> None:
        """The song (re)started at pos_ms: hits from there on are due."""
        with self._lock:
            self._next = bisect_right(self._times, pos_ms - 1e-6)
            self._active = True
        self._wake.set()

    def stop(self) -> None:
        with self._lock:
            self._active = False

    def close(self) -> None:
        self._closed = True
        self._wake.set()
        self._thread.join()

    def _run(self) -> None:
        while not self._closed:
            if not self._active:            # paused: sleep until playback starts
                self._wake.wait()
                self._wake.clear()
                continue
            with self._lock:
                pos = self._song.position_ms() if self._active else None
                while (pos is not None and self._next < len(self._times)
                       and self._times[self._next] <= pos):
                    self._hitsounds.play(self._colours[self._next])
                    self._next += 1
            time.sleep(HIT_POLL_S)
