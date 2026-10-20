"""Tests for stream links (§3.2) and stream segmentation (§3.3)."""
import pytest
from pattern_reader import (
    segment_streams, is_stream_link,
    ALWAYS_STREAM_GAP_MS, NEVER_STREAM_GAP_MS,
)


def _beat(bpm: float) -> float:
    return 60000.0 / bpm


# ---------------------------------------------------------------------------
# is_stream_link — real-gap bounds
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bpm,divisor", [(250, 4), (180, 4), (155, 8), (320, 4)])
def test_fast_gaps_always_link(bpm, divisor):
    # Anything at or under ALWAYS_STREAM_GAP_MS links regardless of BPM or snap.
    gap = _beat(bpm) / divisor
    assert gap <= ALWAYS_STREAM_GAP_MS
    assert is_stream_link(gap, gap, _beat(bpm))


def test_gap_exactly_at_always_bound_links_even_as_half():
    # 1/2 at ~353 BPM is exactly 85ms — speed wins, snap is ignored.
    beat = ALWAYS_STREAM_GAP_MS * 2
    assert is_stream_link(ALWAYS_STREAM_GAP_MS, ALWAYS_STREAM_GAP_MS, beat)


def test_gaps_over_never_bound_never_link():
    # A 1/4 at 130 BPM (~115ms) is a 1/4 rhythm but too slow to be a stream.
    gap = _beat(130) / 4
    assert gap > NEVER_STREAM_GAP_MS
    assert not is_stream_link(gap, gap, _beat(130))


# ---------------------------------------------------------------------------
# is_stream_link — transition zone decided by snap
# ---------------------------------------------------------------------------

def test_transition_zone_quarter_links():
    # 1/4 at 160 BPM = 93.75ms
    gap = _beat(160) / 4
    assert ALWAYS_STREAM_GAP_MS < gap <= NEVER_STREAM_GAP_MS
    assert is_stream_link(gap, gap, _beat(160))


def test_transition_zone_third_links():
    # 1/3 at 200 BPM = 100ms
    gap = _beat(200) / 3
    assert is_stream_link(gap, gap, _beat(200))


def test_transition_zone_half_does_not_link():
    # 1/2 at 320 BPM = 93.75ms — same speed as the 1/4 above, but a 1/2 rhythm
    gap = _beat(320) / 2
    assert not is_stream_link(gap, gap, _beat(320))


def test_transition_zone_half_at_exactly_300bpm():
    # 1/2 at 300 BPM = 100ms (Gomitaro / God-ish case)
    gap = _beat(300) / 2
    assert not is_stream_link(gap, gap, _beat(300))


def test_double_time_uses_real_gap_and_chart_snap():
    # Chart: 1/2 at 210 BPM (~142.9ms). Under DT the real gap is ~95.2ms —
    # inside the transition zone, and still a 1/2 rhythm → no link.
    chart_gap = _beat(210) / 2
    assert not is_stream_link(chart_gap / 1.5, chart_gap, _beat(210))
    # Chart: 1/4 at 210 BPM under DT → ~47.6ms real → always a link.
    chart_gap = _beat(210) / 4
    assert is_stream_link(chart_gap / 1.5, chart_gap, _beat(210))


# ---------------------------------------------------------------------------
# segment_streams — minimum-length rule
# ---------------------------------------------------------------------------

def test_no_notes_or_single_note():
    assert segment_streams([]) == []


def test_two_notes_not_a_stream():
    assert segment_streams([True]) == []


def test_three_notes_is_a_stream():
    assert segment_streams([True, True]) == [[0, 1, 2]]


# ---------------------------------------------------------------------------
# segment_streams — breaks and multiple streams
# ---------------------------------------------------------------------------

def test_unlinked_pair_breaks_stream():
    # 3 linked notes | break | linked pair (not a stream)
    assert segment_streams([True, True, False, True]) == [[0, 1, 2]]


def test_two_separate_streams():
    links = [True] * 3 + [False] + [True] * 4
    assert segment_streams(links) == [[0, 1, 2, 3], [4, 5, 6, 7, 8]]


def test_isolated_pair_between_streams_excluded():
    # stream (4) | pair (2) | stream (3)
    links = [True] * 3 + [False] + [True] + [False] + [True] * 2
    assert segment_streams(links) == [[0, 1, 2, 3], [6, 7, 8]]


def test_all_unlinked():
    assert segment_streams([False] * 5) == []


# ---------------------------------------------------------------------------
# Fixture smoke test
# ---------------------------------------------------------------------------

def test_fixture_has_streams(fixture_beatmap):
    from osu_parser import NOTE_DON, NOTE_KAT
    from pattern_reader import _beat_grid_at
    times = [o.time for o in fixture_beatmap.hit_objects if o.kind in (NOTE_DON, NOTE_KAT)]
    links = [
        is_stream_link(b - a, b - a, _beat_grid_at(a, fixture_beatmap)[1])
        for a, b in zip(times, times[1:])
    ]
    streams = segment_streams(links)
    # The fixture is a real Inner Oni map — it must have at least one stream
    assert len(streams) >= 1
    assert all(len(s) >= 3 for s in streams)
    assert all(0 <= idx < len(times) for s in streams for idx in s)
