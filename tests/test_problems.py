"""Tests for problem detection — §5."""
import pytest

from pattern_reader import NoteRecord, Hand, Finger, DensityBucket
from classifier import PlaystyleProfile, DensityProfile, build_profile
from problems import (
    find_alt_breaks, find_off_style, find_replay_problems, find_weak_zones,
    compare_to_peers, similarity_vector, replay_playstyle, speed_expected_profile,
    BREAK_SEVERITY_COSTLY, BREAK_SEVERITY_CLEAN, OFF_STYLE_SEVERITY, OFF_STYLE_MIN_BIN_PAIRS,
    MIN_BASELINE_REPLAYS,
)

_FINGER = {Hand.L: Finger.M1, Hand.R: Finger.K1}


def _rec(t, hand, color="don", quality="300", stream=None, pos=0):
    fps = frozenset() if hand is None else (
        frozenset({Finger.M1, Finger.K1}) if hand == Hand.LR else frozenset({_FINGER[hand]}))
    return NoteRecord(
        time_ms=t, color=color, is_big=hand == Hand.LR, snapping=4,
        density_bucket=DensityBucket.MAIN,
        hit_quality="miss" if hand is None else quality,
        offset_ms=float("nan") if hand is None else 0.0,
        was_hit_double=hand == Hand.LR, fingers_pressed=fps,
        finger=next(iter(fps)) if len(fps) == 1 else None, hand=hand,
        in_stream=stream is not None, stream_id=stream, stream_position=pos,
        is_first_in_stream=stream is not None and pos == 0, is_last_in_stream=False,
    )


def _profile(**kw) -> PlaystyleProfile:
    base = dict(
        colour_change_roll_rate=0.01, gap_alt_rate=0.5, slow_alt_rate=0.5, transition_band_alt_rate=0.8,
        start_hand=Hand.R, start_hand_bias=0.9, slow_right_hand_share=0.5,
        alt_curve={}, roll_curve={}, non300_curve={}, alt_ceiling_ms=110, miss_rate=0.0,
        replay_count=MIN_BASELINE_REPLAYS,
        by_density={b: DensityProfile(100, None, {}) for b in DensityBucket},
    )
    base.update(kw)
    return PlaystyleProfile(**base)


# Baseline that always alternates at 60–65ms and never at 100–105ms
_ALT_BASELINE = _profile(alt_curve={60: (1000, 990), 100: (1000, 100)})


def _alternating(start, n, gap=60, quality="300"):
    return [_rec(start + i * gap, Hand.L if i % 2 else Hand.R, quality=quality) for i in range(n)]


# ---------------------------------------------------------------------------
# Alternation breaks — §5.4
# ---------------------------------------------------------------------------

def test_no_breaks_in_clean_alternation():
    assert find_alt_breaks(_alternating(0, 20), 1.0, _ALT_BASELINE) == []


def test_same_hand_at_expected_speed_is_a_break():
    recs = _alternating(0, 4) + [_rec(240, Hand.L)]   # notes 3 and 4 both L at 60ms
    [p] = find_alt_breaks(recs, 1.0, _ALT_BASELINE)
    assert (p.start_ms, p.end_ms, p.kind) == (180, 240, "alt_break")
    assert p.severity == BREAK_SEVERITY_CLEAN


def test_same_hand_where_player_doesnt_alternate_is_not_a_break():
    recs = [_rec(0, Hand.R), _rec(100, Hand.R)]
    assert find_alt_breaks(recs, 1.0, _ALT_BASELINE) == []


def test_break_speed_uses_real_gap():
    # 90ms chart gap under DT is 60ms real → expected alternation → break
    recs = [_rec(0, Hand.R), _rec(90, Hand.R)]
    assert find_alt_breaks(recs, 1.0, _ALT_BASELINE) == []
    assert len(find_alt_breaks(recs, 1.5, _ALT_BASELINE)) == 1


def test_lr_is_never_a_break():
    recs = [_rec(0, Hand.R), _rec(60, Hand.LR), _rec(120, Hand.R)]
    assert find_alt_breaks(recs, 1.0, _ALT_BASELINE) == []


def test_costly_break_has_higher_severity_and_says_so():
    recs = [_rec(0, Hand.R), _rec(60, Hand.R), _rec(120, Hand.L, quality="100"), _rec(180, Hand.R)]
    [p] = find_alt_breaks(recs, 1.0, _ALT_BASELINE)
    assert p.severity == BREAK_SEVERITY_COSTLY
    assert "followed by 1 non-300" in p.description


def test_breaks_close_together_merge():
    recs = [_rec(0, Hand.R), _rec(60, Hand.R), _rec(1000, Hand.L), _rec(1060, Hand.L),
            _rec(9000, Hand.R), _rec(9060, Hand.R)]
    problems = find_alt_breaks(recs, 1.0, _ALT_BASELINE)
    assert [(p.start_ms, p.end_ms) for p in problems] == [(0, 1060), (9000, 9060)]
    assert problems[0].description.startswith("2 alternation breaks")


def test_no_breaks_without_any_expected_alternation():
    roller = _profile(alt_curve={60: (1000, 600), 100: (1000, 500)})
    recs = [_rec(0, Hand.R), _rec(60, Hand.R)]
    assert find_alt_breaks(recs, 1.0, roller) == []


def test_no_breaks_with_too_small_baseline():
    small = _profile(alt_curve=_ALT_BASELINE.alt_curve, replay_count=MIN_BASELINE_REPLAYS - 1)
    assert find_alt_breaks([_rec(0, Hand.R), _rec(60, Hand.R)], 1.0, small) == []


# ---------------------------------------------------------------------------
# Off-style — §5.5
# ---------------------------------------------------------------------------

def _rolling_replay(streams=40):
    """kd played RR in every stream → colour-change roll rate 100%."""
    recs = []
    for s in range(streams):
        recs += [_rec(s * 5000, Hand.R, "kat", stream=s, pos=0),
                 _rec(s * 5000 + 60, Hand.R, "don", stream=s, pos=1),
                 _rec(s * 5000 + 120, Hand.L, "don", stream=s, pos=2)]
    return recs


def test_off_style_replay_flagged_with_driving_metric():
    p = find_off_style(_rolling_replay(), 1.0, _profile(colour_change_roll_rate=0.01))
    assert p.kind == "off_style"
    assert p.severity == OFF_STYLE_SEVERITY
    assert p.description.startswith("Played like Roll, usually Semi-alt")
    assert "colour-change roll rate" in p.description
    assert (p.start_ms, p.end_ms) == (0, 39 * 5000 + 120)


def test_off_style_from_full_alt_names_gap_alternation():
    # Every stream restarts on R after a long gap: a full-alt player's habit is gone
    recs = []
    for s in range(40):
        recs += [_rec(s * 5000 + i * 60, h, stream=s, pos=i) for i, h in enumerate([Hand.R, Hand.L, Hand.R])]
    p = find_off_style(recs, 1.0, _profile(gap_alt_rate=0.95))
    assert p.description == "Played like Semi-alt, usually Full-alt (alternation across gaps 0% vs your usual 95%)"


def _three_note_streams(gap, streams=40, start=0):
    """kdk played RLR: alternated, and every stream restarts on R."""
    recs = []
    for s in range(streams):
        recs += [_rec(start + s * 5000 + i * gap, h, c, stream=start + s, pos=i)
                 for i, (h, c) in enumerate(zip([Hand.R, Hand.L, Hand.R], ["kat", "don", "kat"]))]
    return recs


def test_off_style_not_flagged_when_the_replays_speeds_explain_it():
    # A roller who rolls 50ms bursts but alternates 70ms streams
    roller = _profile(colour_change_roll_rate=0.15, roll_curve={50: (1000, 300), 70: (1000, 0)})
    assert find_off_style(_three_note_streams(70), 1.0, roller) is None
    p = find_off_style(_three_note_streams(50), 1.0, roller)
    assert p.description == "Played like Semi-alt, usually Roll (colour-change roll rate 0% vs your usual 15%)"


def test_off_style_small_baseline_bins_use_the_overall_rate():
    roller = _profile(colour_change_roll_rate=0.15,
                      roll_curve={70: (OFF_STYLE_MIN_BIN_PAIRS - 1, 0)})
    assert find_off_style(_three_note_streams(70), 1.0, roller) is not None


def test_speed_expected_profile():
    replay = build_profile([(_three_note_streams(70) + _three_note_streams(95, start=300_000), 1.0)])
    baseline = _profile(colour_change_roll_rate=0.1, gap_alt_rate=0.6, transition_band_alt_rate=0.5,
                        roll_curve={70: (1000, 200)}, alt_curve={95: (1000, 900), 4860: (1000, 0)})
    e = speed_expected_profile(replay, baseline)
    assert e.colour_change_roll_rate == pytest.approx(0.2)    # the 95ms colour changes are too slow to count
    assert e.transition_band_alt_rate == pytest.approx(0.9)   # only the 95ms pairs are in the band
    # 39 gaps of 4860ms (baseline 0%), 1 of 295_000ms and 39 of 4810ms (no baseline bin: overall 60%)
    assert e.gap_alt_rate == pytest.approx(40 * 0.6 / 79)


def test_matching_style_is_not_off_style():
    roller = _profile(colour_change_roll_rate=0.3)
    assert find_off_style(_rolling_replay(), 1.0, roller) is None


def test_replay_problems_combines_and_sorts():
    recs = _rolling_replay()
    baseline = _profile(alt_curve=_ALT_BASELINE.alt_curve)
    problems = find_replay_problems(recs, 1.0, baseline)
    assert {p.kind for p in problems} == {"off_style", "alt_break"}
    assert [p.start_ms for p in problems] == sorted(p.start_ms for p in problems)


# ---------------------------------------------------------------------------
# Weak speed zones — §5.6
# ---------------------------------------------------------------------------

def _acc(rates: dict[int, float], n=1000):
    """non300_curve with n notes per 5ms bin at the given non-300 rates (default 2%)."""
    return {b: (n, round(n * rates.get(b, 0.02))) for b in range(0, 200, 5)}


_PEERS = {f"peer{i}": _profile(non300_curve=_acc({})) for i in range(4)}


def test_weak_zone_found_and_merged():
    me = _profile(non300_curve=_acc({75: 0.06, 80: 0.06}), alt_ceiling_ms=85)
    [f] = find_weak_zones(me, _PEERS)
    assert f.kind == "weak_zone"
    assert f.evidence["zone_ms"] == (70, 90)    # windows 70–80, 75–85, 80–90 merge
    assert "near your alt ceiling (~85ms)" in f.description


def test_hard_for_everyone_is_not_a_weak_zone():
    everyone = _acc({40: 0.10, 45: 0.10})
    peers = {n: _profile(non300_curve=everyone) for n in _PEERS}
    assert find_weak_zones(_profile(non300_curve=everyone), peers) == []


def test_small_absolute_difference_is_not_a_weak_zone():
    peers = {n: _profile(non300_curve=_acc({}, n=1000) | {80: (1000, 2)}) for n in _PEERS}
    me = _profile(non300_curve=_acc({}) | {80: (1000, 6)})   # 0.6% vs 0.2%: 3x but tiny
    assert find_weak_zones(me, peers) == []


def test_weak_zone_needs_enough_notes_and_peers():
    me = _profile(non300_curve=_acc({80: 0.1}, n=100))
    assert find_weak_zones(me, _PEERS) == []
    me = _profile(non300_curve=_acc({80: 0.1}))
    assert find_weak_zones(me, dict(list(_PEERS.items())[:2])) == []


# ---------------------------------------------------------------------------
# Peer comparison — §5.7
# ---------------------------------------------------------------------------

def test_similarity_ignores_handedness():
    left = _profile(start_hand=Hand.L, start_hand_bias=0.99, slow_right_hand_share=0.07)
    right = _profile(start_hand=Hand.R, start_hand_bias=0.99, slow_right_hand_share=0.93)
    assert similarity_vector(left) == pytest.approx(similarity_vector(right))


def test_nearest_peer_and_no_close_peer():
    me = _profile(colour_change_roll_rate=0.02, slow_alt_rate=0.1, transition_band_alt_rate=0.5)
    peers = {
        "close": _profile(colour_change_roll_rate=0.02, slow_alt_rate=0.12, transition_band_alt_rate=0.55),
        "far1": _profile(slow_alt_rate=0.9),
        "far2": _profile(slow_alt_rate=0.8),
    }
    [f, *_] = compare_to_peers(me, peers)
    assert f.kind == "peer_comparison"
    assert f.evidence["nearest"][0][0] == "close"
    assert "no close peer" not in f.description

    del peers["close"]
    peers["far3"] = _profile(slow_alt_rate=0.7)
    [f, *_] = compare_to_peers(me, peers)
    assert "no close peer" in f.description
    assert "biggest difference: slow alternation" in f.description


def test_unusual_metric_outside_peer_range():
    peers = {f"p{i}": _profile(alt_ceiling_ms=c) for i, c in enumerate((105, 115, 125))}
    findings = compare_to_peers(_profile(alt_ceiling_ms=85), peers)
    unusual = [f for f in findings if f.kind == "unusual_metric"]
    assert [f.evidence["metric"] for f in unusual] == ["alt ceiling"]
    assert unusual[0].description == "Unusual alt ceiling: ~85ms (other players ~105ms–~125ms)"


def test_peer_comparison_skipped_without_enough_peers():
    assert compare_to_peers(_profile(), {"a": _profile(), "b": _profile()}) == []
    assert compare_to_peers(_profile(slow_alt_rate=None), dict.fromkeys("abc", _profile())) == []


def test_roll_pairs_are_same_hand_colour_changes_in_a_stream():
    recs = [_rec(0, Hand.R, "don", stream=0, pos=0), _rec(60, Hand.R, "kat", stream=0, pos=1),
            _rec(120, Hand.L, "kat", stream=0, pos=2), _rec(180, Hand.L, "kat", stream=0, pos=3),
            _rec(1000, Hand.L, "don"), _rec(1100, Hand.L, "kat")]   # same hand, not a stream
    ps = replay_playstyle(recs, 1.0, None)
    assert ps.roll_pairs == {(0, 60)}   # R don → R kat; L kat → L kat is the same colour
