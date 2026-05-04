"""Tests for stream segmentation — §3.3."""
import pytest
from unittest.mock import MagicMock
from pattern_reader import segment_streams


def _beatmap_at_bpm(bpm: float):
    """Return a minimal mock beatmap with constant BPM."""
    bm = MagicMock()
    bm.bpm_at.return_value = bpm
    return bm


def _quarter_gap(bpm: float) -> float:
    return 60000.0 / bpm / 4.0


def _stream_of(bpm: float, n: int, start: int = 0) -> list[int]:
    """Generate n note times exactly on the 1/4 grid at given BPM."""
    gap = round(_quarter_gap(bpm))
    return [start + i * gap for i in range(n)]


# ---------------------------------------------------------------------------
# Minimum-length rule
# ---------------------------------------------------------------------------

def test_two_notes_not_a_stream():
    bm = _beatmap_at_bpm(180)
    notes = _stream_of(180, 2)
    assert segment_streams(notes, bm) == []


def test_three_notes_is_a_stream():
    bm = _beatmap_at_bpm(180)
    notes = _stream_of(180, 3)
    streams = segment_streams(notes, bm)
    assert len(streams) == 1
    assert len(streams[0]) == 3


def test_empty_input():
    bm = _beatmap_at_bpm(180)
    assert segment_streams([], bm) == []


def test_single_note():
    bm = _beatmap_at_bpm(180)
    assert segment_streams([0], bm) == []


# ---------------------------------------------------------------------------
# Gap threshold — include vs exclude
# ---------------------------------------------------------------------------

def test_note_just_inside_threshold_stays_in_stream():
    bpm = 180.0
    bm = _beatmap_at_bpm(bpm)
    threshold = _quarter_gap(bpm) + 5.0  # exactly at the limit
    # gap = threshold (<=) → should still be in stream
    notes = [0, int(threshold), int(threshold) * 2]
    streams = segment_streams(notes, bm)
    assert len(streams) == 1
    assert len(streams[0]) == 3


def test_note_just_outside_threshold_breaks_stream():
    bpm = 180.0
    bm = _beatmap_at_bpm(bpm)
    threshold = _quarter_gap(bpm) + 5.0
    gap_in  = int(threshold) - 1   # inside threshold → stays in stream
    gap_out = int(threshold) + 1   # outside threshold → breaks stream
    # Three notes on grid, then a gap_out break, then two more (not a stream)
    notes = [0, gap_in, gap_in * 2, gap_in * 2 + gap_out, gap_in * 2 + gap_out + gap_in]
    streams = segment_streams(notes, bm)
    assert len(streams) == 1
    assert streams[0] == [0, 1, 2]


# ---------------------------------------------------------------------------
# Multiple streams
# ---------------------------------------------------------------------------

def test_two_separate_streams():
    bpm = 180.0
    bm = _beatmap_at_bpm(bpm)
    s1 = _stream_of(bpm, 4, start=0)
    # Large gap between streams
    s2 = _stream_of(bpm, 5, start=s1[-1] + 5000)
    notes = s1 + s2
    streams = segment_streams(notes, bm)
    assert len(streams) == 2
    assert len(streams[0]) == 4
    assert len(streams[1]) == 5


def test_isolated_pair_between_streams_excluded():
    bpm = 180.0
    bm = _beatmap_at_bpm(bpm)
    gap = round(_quarter_gap(bpm))
    big_gap = 5000
    # stream (4) | big gap | pair (2) | big gap | stream (3)
    s1 = list(range(0, gap * 4, gap))
    pair = [s1[-1] + big_gap, s1[-1] + big_gap + gap]
    s2 = [pair[-1] + big_gap + i * gap for i in range(3)]
    notes = s1 + pair + s2
    streams = segment_streams(notes, bm)
    assert len(streams) == 2
    assert len(streams[0]) == 4
    assert len(streams[1]) == 3


# ---------------------------------------------------------------------------
# Index correctness
# ---------------------------------------------------------------------------

def test_returned_indices_are_into_full_list():
    bpm = 180.0
    bm = _beatmap_at_bpm(bpm)
    gap = round(_quarter_gap(bpm))
    big_gap = 5000
    s1 = list(range(0, gap * 3, gap))
    s2 = [s1[-1] + big_gap + i * gap for i in range(3)]
    notes = s1 + s2
    streams = segment_streams(notes, bm)
    assert streams[0] == [0, 1, 2]
    assert streams[1] == [3, 4, 5]


# ---------------------------------------------------------------------------
# Fixture smoke test
# ---------------------------------------------------------------------------

def test_fixture_has_streams(fixture_beatmap):
    from osu_parser import NOTE_DON, NOTE_KAT
    note_times = [
        o.time for o in fixture_beatmap.hit_objects if o.kind in (NOTE_DON, NOTE_KAT)
    ]
    streams = segment_streams(note_times, fixture_beatmap)
    # The fixture is a real Inner Oni map — it must have at least one stream
    assert len(streams) >= 1
    # Every stream has at least 3 notes
    assert all(len(s) >= 3 for s in streams)
    # All stream indices are valid
    assert all(0 <= idx < len(note_times) for s in streams for idx in s)
