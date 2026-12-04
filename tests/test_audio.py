"""Tests for rate-following song playback (dummy audio driver: no sound, real mixer logic)."""
import os
import time
import wave

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
import pytest

import audio
from audio import (BASE_FREQ, CHUNK_MS, HITSOUND_FILES, MASTER_VOLUME, SNAP_MS, SONG_CHANNEL, HitScheduler,
                   HitSounds, SilentSong, SongPlayer, _resync)


@pytest.fixture
def song(tmp_path):
    """Two seconds of silence as a 44.1kHz stereo WAV."""
    path = tmp_path / "song.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(BASE_FREQ)
        w.writeframes(b"\0" * (BASE_FREQ * 2 * 4))
    pygame.mixer.init()
    yield path
    pygame.mixer.quit()


def test_length(song):
    assert SongPlayer(song).length_ms == pytest.approx(2000, abs=1)


@pytest.mark.parametrize("rate", [0.75, 1.0, 1.5, 2.0])
def test_mixer_runs_at_rate_times_base(song, rate):
    player = SongPlayer(song)
    player.play(500, rate)
    assert pygame.mixer.get_init()[0] == round(BASE_FREQ * rate)
    player.close()
    assert pygame.mixer.get_init()[0] == BASE_FREQ


def test_position_starts_at_the_requested_point(song):
    player = SongPlayer(song)
    player.play(800, 1.5)
    assert player.position_ms() == pytest.approx(800, abs=100)


def test_playing_past_the_end_does_nothing(song):
    player = SongPlayer(song)
    player.play(5000, 1.0)
    assert not player.busy()
    assert player.position_ms() is None


def test_volume_is_scaled_by_the_master_volume(song):
    player = SongPlayer(song)
    player.set_volume(1.0)
    player.play(0, 1.0)
    assert player._sound.get_volume() == pytest.approx(MASTER_VOLUME, abs=0.01)


def test_song_uses_its_reserved_channel(song):
    player = SongPlayer(song)
    player.play(0, 1.0)
    assert pygame.mixer.Channel(SONG_CHANNEL).get_sound() is player._sound


def _write_click(path, seconds=0.1):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(BASE_FREQ)
        w.writeframes(b"\x10\x00" * int(BASE_FREQ * seconds))


def test_hitsounds_keep_their_pitch_after_a_rate_change(song, tmp_path):
    for name in HITSOUND_FILES.values():
        _write_click(tmp_path / name)
    hits = HitSounds(tmp_path)
    hits.play("don")
    assert hits._sounds["don"].get_length() == pytest.approx(0.1, abs=0.01)
    player = SongPlayer(song)
    player.play(0, 1.5)              # mixer reopens at 1.5× rate
    hits.play("kat")                 # reloaded for the new mixer…
    assert hits._sounds["kat"].get_length() == pytest.approx(0.1, abs=0.01)   # …same duration


def test_missing_hitsound_files_are_silent(song, tmp_path):
    HitSounds(tmp_path / "nowhere").play("don")   # no error


class _FakeSong:
    """Song clock running in real time from start(); None while stopped."""
    def __init__(self):
        self.t0 = None

    def start(self, pos_ms):
        self.pos0, self.t0 = pos_ms, time.perf_counter()

    def position_ms(self):
        return None if self.t0 is None else self.pos0 + (time.perf_counter() - self.t0) * 1000


class _Recorder:
    def __init__(self, song):
        self.song, self.played = song, []

    def play(self, colour):
        self.played.append((colour, self.song.position_ms()))


def test_hitsounds_fire_on_time_while_the_main_thread_is_busy():
    song = _FakeSong()
    hits = [(20.0 * i, "don" if i % 2 else "kat") for i in range(1, 16)]
    rec = _Recorder(song)
    sched = HitScheduler(song, rec, hits)
    song.start(0.0)
    sched.start(0.0)
    end = time.perf_counter() + 0.4
    while time.perf_counter() < end:          # busy main thread, like drawing
        sum(i * i for i in range(2000))
    sched.close()
    assert [c for c, _ in rec.played] == [c for _, c in hits]
    lateness = [pos - t for (_, pos), (t, _) in zip(rec.played, hits)]
    assert max(lateness) < 8, lateness       # ms; frame-based triggering was up to ~17


def test_restart_skips_earlier_hits_without_a_burst():
    song = _FakeSong()
    hits = [(10.0 * i, "don") for i in range(100)]
    rec = _Recorder(song)
    sched = HitScheduler(song, rec, hits)
    song.start(500.0)
    sched.start(500.0)
    time.sleep(0.05)
    sched.close()
    assert rec.played and all(pos >= 500 for _, pos in rec.played)
    assert len(rec.played) <= 7               # ~50 ms of hits, not the 50 before 500 ms


def test_nothing_plays_after_stop():
    song = _FakeSong()
    rec = _Recorder(song)
    sched = HitScheduler(song, rec, [(30.0, "don")])
    song.start(0.0)
    sched.start(0.0)
    sched.stop()
    time.sleep(0.06)
    sched.close()
    assert rec.played == []


def test_position_resyncs_to_the_audio_at_every_chunk(song, monkeypatch):
    # The clock follows the samples actually played, not the wall clock: a lag in
    # the audio (an underrun, a slower sound card) can't add up over a long song
    monkeypatch.setattr(audio, "CHUNK_MS", 200)
    player = SongPlayer(song)
    player.play(0, 1.0)
    end = time.perf_counter() + 0.75
    while time.perf_counter() < end:      # like frames: the clock is read all the time
        player.position_ms()
        time.sleep(0.002)
    assert player.resyncs >= 2
    # at a chunk start plus the time since it started: within the chunk playing,
    # however far the audio is behind the wall clock (the test driver is ~20% slow)
    pos = player.position_ms()
    assert player.resyncs * 200 <= pos <= (player.resyncs + 1) * 200 + 20
    assert pygame.mixer.Channel(SONG_CHANNEL).get_sound() is player._sound


def test_small_clock_errors_are_absorbed_over_the_next_chunk_not_jumped():
    # The chunk start is only seen once per mixer buffer, so each one is a few ms
    # off: jumping to it would make the notes hitch every chunk
    for error in (-SNAP_MS, -6.0, 0.0, 6.0, SNAP_MS):
        start, speed = _resync(10_000.0, 10_000.0 + error)
        assert start == 10_000.0                                 # no jump
        assert start + CHUNK_MS * speed == pytest.approx(10_000.0 + error + CHUNK_MS)
        assert speed > 0                                         # never backwards


def test_big_clock_errors_are_jumped():
    # an underrun: the audio is far behind, catching up slowly would be wrong for seconds
    assert _resync(10_000.0, 10_000.0 - SNAP_MS - 1) == (10_000.0 - SNAP_MS - 1, 1.0)
    assert _resync(10_000.0, 10_000.0 + SNAP_MS + 1) == (10_000.0 + SNAP_MS + 1, 1.0)


def test_song_plays_to_its_end_across_chunks(song, monkeypatch):
    monkeypatch.setattr(audio, "CHUNK_MS", 300)
    player = SongPlayer(song)
    player.play(1500, 1.0)                # 500 ms left: two chunks
    end = time.perf_counter() + 0.9
    while time.perf_counter() < end and player.busy():
        player.position_ms()
        time.sleep(0.002)
    assert not player.busy()


def test_silent_song_keeps_time_at_any_rate():
    song = SilentSong(1000.0)
    assert not song.busy() and song.position_ms() is None
    song.play(200.0, 1.5)
    time.sleep(0.1)
    assert song.position_ms() == pytest.approx(350, abs=40)
    song.stop()
    assert not song.busy()


def test_stop_silences_the_song_at_once(song, monkeypatch):
    # Stopping a channel starts the chunk queued behind it; that one must stop too
    monkeypatch.setattr(audio, "CHUNK_MS", 300)
    player = SongPlayer(song)
    player.play(0, 1.0)
    time.sleep(0.05)
    player.stop()
    channel = pygame.mixer.Channel(SONG_CHANNEL)
    assert not channel.get_busy()
    time.sleep(0.1)
    assert not channel.get_busy() and player.position_ms() is None
