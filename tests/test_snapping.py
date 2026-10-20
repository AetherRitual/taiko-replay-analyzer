"""Tests for snapping detection and density bucketing — §3.2."""
import pytest
from unittest.mock import MagicMock
from pattern_reader import (
    DensityBucket, density_bucket, snap_label, _beat_snap, _snapping_for_note,
    FAST_GAP_MS,
)


def _mock_beatmap(bpm: float, tp_time: float = 0.0):
    """Minimal beatmap mock with a single constant-BPM timing point."""
    beat_len = 60000.0 / bpm
    tp = MagicMock()
    tp.time = tp_time
    tp.beat_len = beat_len
    bm = MagicMock()
    bm.timing_point_at.return_value = tp
    bm.bpm_at.return_value = bpm
    return bm


# ---------------------------------------------------------------------------
# density_bucket
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("gap,expected", [
    (None,                DensityBucket.SLOW),   # not linked to either neighbour
    (105.0,               DensityBucket.MAIN),   # linked in the transition zone
    (75.0,                DensityBucket.MAIN),
    (FAST_GAP_MS,         DensityBucket.MAIN),   # boundary is exclusive for fast
    (FAST_GAP_MS - 0.1,   DensityBucket.FAST),
    (30.0,                DensityBucket.FAST),
])
def test_density_bucket(gap, expected):
    assert density_bucket(gap) == expected


# ---------------------------------------------------------------------------
# snap_label
# ---------------------------------------------------------------------------

def test_snap_label_known():
    assert snap_label(4) == "1/4"
    assert snap_label(6) == "1/6"


def test_snap_label_unknown():
    assert snap_label(12) == "1/12"


# ---------------------------------------------------------------------------
# _beat_snap — boundary cases
# ---------------------------------------------------------------------------

def test_beat_snap_on_beat(tmp_path):
    # Note exactly on a beat → divisor 1
    assert _beat_snap(1000.0, 1000.0, 500.0) == 1


def test_beat_snap_half(tmp_path):
    # Note exactly halfway through the beat → divisor 2
    assert _beat_snap(1250.0, 1000.0, 500.0) == 2


def test_beat_snap_quarter(tmp_path):
    # Note one quarter through → divisor 4
    assert _beat_snap(1125.0, 1000.0, 500.0) == 4


def test_beat_snap_third(tmp_path):
    # Note one third through → divisor 3
    beat_len = 600.0
    tp_time = 0.0
    note_time = beat_len / 3  # 200.0
    assert _beat_snap(note_time, tp_time, beat_len) == 3


def test_beat_snap_sixth(tmp_path):
    # Note one sixth through → divisor 6
    beat_len = 600.0
    tp_time = 0.0
    note_time = beat_len / 6  # 100.0
    assert _beat_snap(note_time, tp_time, beat_len) == 6


def test_beat_snap_prefers_coarser_on_tie():
    # _beat_snap should pick the coarser divisor when two are equally close.
    # A note exactly on the 1/2 grid is also on the 1/4 grid — should return 2.
    assert _beat_snap(1250.0, 1000.0, 500.0) == 2


def test_beat_snap_wraps_beat():
    # Note past one full beat should wrap via modulo
    assert _beat_snap(2000.0, 1000.0, 500.0) == 1  # 2000 - 1000 = 1000 = 2 * 500 → phase 0


def test_beat_snap_fixture(fixture_beatmap):
    # Smoke test against a real timing point from the fixture
    tp = fixture_beatmap.timing_points[0]
    assert tp.uninherited
    # First note in the beatmap
    first_note = next(
        o for o in fixture_beatmap.hit_objects if o.kind in ("don", "kat")
    )
    snap = _beat_snap(first_note.time, tp.time, tp.beat_len)
    assert snap in (1, 2, 3, 4, 6, 8), f"Unexpected snap {snap} for first note"


# ---------------------------------------------------------------------------
# Gap cross-check — §3.2 perceptual model
# ---------------------------------------------------------------------------

def test_downbeat_note_in_quarter_stream_snaps_quarter():
    """
    A 3-note 1/4 stream whose last note lands on the downbeat must snap 1/4 for
    all three notes, not 1/2 or 1/1 for the ones that happen to fall on coarser
    grid positions (§3.2: snapping = subdivision the player perceives).
    """
    bpm = 171.0  # same BPM as the fixture map
    bm  = _mock_beatmap(bpm, tp_time=0.0)
    beat_len = 60000.0 / bpm  # ≈ 350.88ms
    gap = beat_len / 4         # ≈ 87.7ms (1/4 note)

    # Three notes on the 1/4 grid, last one on the downbeat of the next beat.
    # Beat-phase alone gives: 1/2, 1/4, 1/1.
    # With gap cross-check all three should resolve to 1/4.
    t0 = beat_len / 2   # half-beat  → phase snap = 2 (slow)
    t1 = t0 + gap       # 3/4-beat   → phase snap = 4 (main)
    t2 = t1 + gap       # downbeat   → phase snap = 1 (slow)

    snap0 = _snapping_for_note(t0, bm, prev_gap_ms=None,  next_gap_ms=gap)
    snap1 = _snapping_for_note(t1, bm, prev_gap_ms=gap,   next_gap_ms=gap)
    snap2 = _snapping_for_note(t2, bm, prev_gap_ms=gap,   next_gap_ms=None)

    assert (snap0, snap1, snap2) == (4, 4, 4)


def test_truly_isolated_downbeat_stays_whole():
    """
    An isolated note on the downbeat with no close neighbours stays 1/1.
    The gap cross-check should not promote it when neighbours are far away.
    """
    bpm = 171.0
    bm  = _mock_beatmap(bpm, tp_time=0.0)
    beat_len = 60000.0 / bpm

    # Note exactly on the beat, neighbours 2 beats away on each side.
    snap = _snapping_for_note(
        beat_len,
        bm,
        prev_gap_ms=beat_len * 2,
        next_gap_ms=beat_len * 2,
    )
    assert snap == 1
