"""Tests for pattern weakness — §8.1."""
import json
import math

import pytest

from classifier import build_profile
from pattern_reader import NoteRecord, Hand, Finger, DensityBucket, read_patterns
from pattern_stats import (
    Breakdown, Cell, PatternCounts, PatternStats, build_pattern_stats, colour_key, position_key, change_key,
    find_pattern_weakness, hand_breakdown, poisson_sf, peer_ratio, describe,
    stats_to_dict, stats_from_dict, START, POSITION_CAP, PATTERN_PEER_RATIO,
)
from problems import MIN_PEERS

_FINGER = {Hand.L: Finger.M1, Hand.R: Finger.K1}


def _rec(t, colour="D", hand=Hand.R, quality="300", stream=None, pos=0):
    fps = frozenset() if hand is None else frozenset({_FINGER[hand]})
    return NoteRecord(
        time_ms=t, color="don" if colour == "D" else "kat", is_big=False, snapping=4,
        density_bucket=DensityBucket.MAIN,
        hit_quality="miss" if hand is None else quality,
        offset_ms=float("nan") if hand is None else 0.0,
        was_hit_double=False, fingers_pressed=fps,
        finger=next(iter(fps)) if fps else None, hand=hand,
        in_stream=stream is not None, stream_id=stream, stream_position=pos,
        is_first_in_stream=stream is not None and pos == 0, is_last_in_stream=False,
    )


def _stream(colours, start=0, gap=60, sid=0, hands=None, bad=()):
    """One stream from a colour string; `bad` = positions hit as 100."""
    hands = hands or [Hand.R if i % 2 == 0 else Hand.L for i in range(len(colours))]
    return [_rec(start + i * gap, c, hands[i], "100" if i in bad else "300", sid, i)
            for i, c in enumerate(colours)]


_FLAT = {b: (1000, 10) for b in range(0, 2000, 5)}   # 1% non-300 at every speed


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------

def test_colour_key_is_four_lead_in_notes_and_the_judged_note():
    recs = _stream("KDDKDK")
    assert colour_key(recs, 5) == "DDKDK"
    assert colour_key(recs, 4) == "KDDKD"


def test_colour_key_is_cut_and_marked_at_the_stream_start():
    recs = [_rec(0, "K")] + _stream("DDK", start=200)   # note before the stream is not context
    assert colour_key(recs, 1) == START + "D"
    assert colour_key(recs, 3) == START + "DDK"


def test_position_key_is_capped():
    assert position_key(_rec(0, stream=0, pos=3)) == "3"
    assert position_key(_rec(0, stream=0, pos=POSITION_CAP + 5)) == f"{POSITION_CAP}+"


def test_change_key():
    recs = [_rec(t, stream=0, pos=i) for i, t in enumerate([0, 60, 120, 160, 240])]
    assert change_key(recs, 1) is None          # needs two gaps
    assert change_key(recs, 2) == "even"        # 60 → 60
    assert change_key(recs, 3) == "faster"      # 60 → 40
    assert change_key(recs, 4) == "slower"      # 40 → 80


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------

def test_each_stream_note_is_counted_once_per_breakdown():
    recs = [_rec(0, "D")] + _stream("DKDKD", start=500) + [_rec(2000, "K")]
    s = build_pattern_stats([(recs, 1.0)], _FLAT)
    for b in Breakdown:
        if b != Breakdown.CHANGE:
            assert sum(c.n for (bb, _), c in s.cells.items() if bb == b) == 5
    assert sum(c.n for (bb, _), c in s.cells.items() if bb == Breakdown.CHANGE) == 3


def test_only_the_judged_note_counts():
    recs = _stream("KDDKD", bad=(3,))     # the K is the bad note
    s = build_pattern_stats([(recs, 1.0)], _FLAT)
    assert s.cells[(Breakdown.COLOUR, START + "KDDK")].observed == 1
    assert s.cells[(Breakdown.COLOUR, "KDDKD")].observed == 0


def test_expected_uses_real_gap():
    curve = {40: (100, 50), 60: (100, 0)}   # 50% at 40ms real, 0% at 60ms
    recs = _stream("DDD", gap=60)
    dt = build_pattern_stats([(recs, 1.5)], curve)     # 60ms chart = 40ms real
    nm = build_pattern_stats([(recs, 1.0)], curve)
    assert dt.cells[(Breakdown.POSITION, "1")].expected == pytest.approx(0.5)
    assert nm.cells[(Breakdown.POSITION, "1")].expected == 0


def test_hands_are_the_lead_in_of_full_length_patterns():
    hands = [Hand.R, Hand.L, None, Hand.L, Hand.R, Hand.L]
    recs = _stream("DKDKDK", hands=hands)
    s = build_pattern_stats([(recs, 1.0)], _FLAT)
    assert set(s.hands) == {"DKDKD", "KDKDK"}      # truncated patterns have no hand breakdown
    assert "R-L-?-L" in s.hands["DKDKD"]
    assert "L-?-L-R" in s.hands["KDKDK"]


# ---------------------------------------------------------------------------
# Flagging
# ---------------------------------------------------------------------------

def test_poisson_sf():
    assert poisson_sf(1, 1.0) == pytest.approx(1 - math.exp(-1))
    assert poisson_sf(3, 1.0) == pytest.approx(1 - math.exp(-1) * (1 + 1 + 0.5))
    assert poisson_sf(5, 8.0) > 0.9            # below the mean
    assert 0 < poisson_sf(25000, 20000.0) < 1e-6   # no underflow at large expectations
    assert poisson_sf(3, 0.0) == 0.0


def _stats(**cells):
    return PatternStats({(Breakdown.COLOUR, k): Cell(*v) for k, v in cells.items()}, {})


def test_clear_excess_is_flagged_and_noise_is_not():
    s = _stats(KKDK=(1000, 30, 10.0), DDKD=(1000, 13, 10.0))
    [f] = find_pattern_weakness(s, {})
    assert (f.breakdown, f.key, f.peer_ratio) == (Breakdown.COLOUR, "KKDK", None)


def test_hard_for_everyone_is_not_flagged():
    s = _stats(KKDK=(1000, 30, 10.0))
    peers = {f"p{i}": _stats(KKDK=(1000, 28, 10.0)) for i in range(MIN_PEERS)}
    assert find_pattern_weakness(s, peers) == []


def test_worse_than_peers_is_flagged():
    s = _stats(KKDK=(1000, 30, 10.0))
    peers = {f"p{i}": _stats(KKDK=(1000, 10, 10.0)) for i in range(MIN_PEERS)}
    [f] = find_pattern_weakness(s, peers)
    assert f.peer_ratio == pytest.approx(1.0)
    assert f.cell.ratio >= PATTERN_PEER_RATIO * f.peer_ratio


def test_peer_ratio_needs_enough_peers_with_enough_expectation():
    peers = [_stats(KKDK=(1000, 10, 10.0)) for _ in range(MIN_PEERS - 1)]
    peers.append(_stats(KKDK=(10, 1, 0.1)))      # too little expectation to count
    assert peer_ratio((Breakdown.COLOUR, "KKDK"), peers) is None


def test_findings_are_ordered_by_excess():
    s = _stats(KKDK=(1000, 30, 10.0), DDKD=(5000, 90, 50.0))
    assert [f.key for f in find_pattern_weakness(s, {})] == ["DDKD", "KKDK"]


def test_hand_breakdown_shares_and_minimum():
    s = PatternStats({}, {"KKDK": {"R-L-R": Cell(70, 5, 2.0), "L-R-L": Cell(28, 0, 1.0),
                                   "L-R-R": Cell(2, 1, 0.1)}})
    rows = hand_breakdown(s, "KKDK")
    assert [r[0] for r in rows] == ["R-L-R", "L-R-L"]   # L-R-R is under 5%
    assert rows[0][1] == pytest.approx(0.7)


def test_serialisation_round_trip():
    recs = _stream("DDKDKKDK", bad=(3, 6))
    s = build_pattern_stats([(recs, 1.0)], _FLAT)
    assert stats_from_dict(stats_to_dict(s)) == s


def test_describe():
    assert describe(Breakdown.POSITION, "0") == "1st note of a stream"
    assert describe(Breakdown.POSITION, "7") == "8th note of a stream"
    assert describe(Breakdown.POSITION, f"{POSITION_CAP}+") == f"{POSITION_CAP + 1}th+ note of a stream"
    assert describe(Breakdown.CHANGE, "slower") == "stream slows down"
    assert describe(Breakdown.COLOUR, "KDDKD") == "KDDK → D"
    assert describe(Breakdown.COLOUR, START + "DK") == "stream start, D → K"
    assert describe(Breakdown.COLOUR, START + "D") == "stream start → D"


def test_counts_of_separate_replays_merge_into_the_same_stats(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    runs = [(records, 1.0), (records, 1.5)]
    curve = build_profile(runs).non300_curve
    merged = PatternCounts()
    for recs, rate in runs:
        one = PatternCounts().add_replay(recs, rate)
        merged.merge(PatternCounts.from_dict(json.loads(json.dumps(one.to_dict()))))
    together = build_pattern_stats(runs, curve)
    apart = merged.stats(curve)
    assert apart.cells.keys() == together.cells.keys() and apart.hands.keys() == together.hands.keys()
    for k, c in together.cells.items():
        assert (apart.cells[k].n, apart.cells[k].observed) == (c.n, c.observed)
        assert apart.cells[k].expected == pytest.approx(c.expected)
