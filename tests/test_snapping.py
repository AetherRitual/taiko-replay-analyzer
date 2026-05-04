"""Tests for snapping detection and density bucketing — §3.2."""
import pytest
from pattern_reader import DensityBucket, density_bucket, snap_label, _beat_snap


# ---------------------------------------------------------------------------
# density_bucket
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("divisor,expected", [
    (1, DensityBucket.SLOW),
    (2, DensityBucket.SLOW),
    (3, DensityBucket.MAIN),
    (4, DensityBucket.MAIN),
    (6, DensityBucket.FAST),
    (8, DensityBucket.FAST),
    (12, DensityBucket.FAST),
    (16, DensityBucket.FAST),
])
def test_density_bucket(divisor, expected):
    assert density_bucket(divisor) == expected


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
