"""Tests for the classification layer — §4."""
import dataclasses
import json
import pytest

from pattern_reader import NoteRecord, Hand, Finger, DensityBucket, read_patterns
from classifier import (
    build_profile, main_style, modifiers, label, UNKNOWN_LABEL,
    PlaystyleProfile, DensityProfile, MIN_PAIRS, ROLL_MAX_GAP_MS, ProfileCounts,
)
from pattern_reader import NEVER_STREAM_GAP_MS

_FINGER = {Hand.L: Finger.M1, Hand.R: Finger.K1}


def _rec(t, hand, color="don", bucket=DensityBucket.MAIN, stream=None, pos=0, last=False):
    """Minimal NoteRecord. hand=None is a miss; Hand.LR is a double hit."""
    if hand is None:
        fps = frozenset()
    elif hand == Hand.LR:
        fps = frozenset({Finger.M1, Finger.K1})
    else:
        fps = frozenset({_FINGER[hand]})
    return NoteRecord(
        time_ms=t, color=color, is_big=hand == Hand.LR,
        snapping=4, density_bucket=bucket,
        hit_quality="miss" if hand is None else "300",
        offset_ms=float("nan") if hand is None else 0.0,
        was_hit_double=hand == Hand.LR,
        fingers_pressed=fps, finger=next(iter(fps)) if len(fps) == 1 else None,
        hand=hand,
        in_stream=stream is not None, stream_id=stream, stream_position=pos,
        is_first_in_stream=stream is not None and pos == 0,
        is_last_in_stream=last,
    )


def _stream(start, sid, hands, colors, gap=60, bucket=DensityBucket.MAIN):
    n = len(hands)
    return [
        _rec(start + i * gap, h, c, bucket, sid, i, i == n - 1)
        for i, (h, c) in enumerate(zip(hands, colors))
    ]


def _many_streams(hands, colors, count=MIN_PAIRS, gap=60):
    """`count` identical streams separated by long pauses."""
    recs = []
    for s in range(count):
        recs += _stream(s * 5000, s, hands, colors, gap)
    return recs


# ---------------------------------------------------------------------------
# Pair rules — §4.2, §1a
# ---------------------------------------------------------------------------

def test_alternating_stream_has_no_rolls():
    recs = _many_streams([Hand.L, Hand.R] * 2, list("dkdk"))
    p = build_profile([(recs, 1.0)])
    assert p.colour_change_roll_rate == 0.0
    assert p.by_density[DensityBucket.MAIN].hand_alt_rate == 1.0


def test_colour_change_roll_detected():
    # kddk played RLRR: d→k on R→R is a roll, k→d and d→d alternate
    hands = [Hand.R, Hand.L, Hand.R, Hand.R]
    colors = ["kat", "don", "don", "kat"]
    p = build_profile([(_many_streams(hands, colors), 1.0)])
    # colour changes: k→d (alt), d→k (same hand) → 1 of 2 is a roll
    assert p.colour_change_roll_rate == pytest.approx(0.5)


def test_colour_changes_at_or_above_roll_max_gap_are_not_counted():
    # The same RLRR stream at the max gap: doubling up at that speed is semi-alt or
    # singletap behaviour, so no colour change counts and the metric has no sample
    hands = [Hand.R, Hand.L, Hand.R, Hand.R]
    colors = ["kat", "don", "don", "kat"]
    slow = _many_streams(hands, colors, gap=int(ROLL_MAX_GAP_MS))
    assert build_profile([(slow, 1.0)]).colour_change_roll_rate is None
    fast = _many_streams(hands, colors, gap=int(ROLL_MAX_GAP_MS) - 1)
    assert build_profile([(fast, 1.0)]).colour_change_roll_rate == pytest.approx(0.5)


def test_roll_max_gap_uses_real_gap():
    # 100ms chart gap under DT (1.5×) is 67ms real: counts
    hands = [Hand.R, Hand.L, Hand.R, Hand.R]
    recs = _many_streams(hands, ["kat", "don", "don", "kat"], gap=100)
    assert build_profile([(recs, 1.0)]).colour_change_roll_rate is None
    assert build_profile([(recs, 1.5)]).colour_change_roll_rate == pytest.approx(0.5)


def test_same_colour_same_hand_is_not_a_colour_change_roll():
    p = build_profile([(_many_streams([Hand.R, Hand.R, Hand.L], list("ddk")), 1.0)])
    # d→d same hand doesn't count; d→k alternates
    assert p.colour_change_roll_rate == 0.0


def test_lr_counts_as_alternated_and_never_a_roll():
    # d(R) → big k(LR) → d(R): both colour changes involve LR
    p = build_profile([(_many_streams([Hand.R, Hand.LR, Hand.R], ["don", "kat", "don"]), 1.0)])
    assert p.colour_change_roll_rate == 0.0
    assert p.by_density[DensityBucket.MAIN].hand_alt_rate == 1.0


def test_lr_to_lr_counts_as_alternated():
    p = build_profile([(_many_streams([Hand.LR, Hand.LR, Hand.LR], list("kdk")), 1.0)])
    assert p.by_density[DensityBucket.MAIN].hand_alt_rate == 1.0


def test_stream_starting_with_lr_has_no_start_hand():
    p = build_profile([(_many_streams([Hand.LR, Hand.L, Hand.R], list("dkd")), 1.0)])
    assert p.start_hand is None
    assert p.start_hand_bias is None


def test_miss_breaks_the_pair():
    # R, miss, R would be a same-hand roll if the miss were skipped over
    p = build_profile([(_many_streams([Hand.R, None, Hand.R, Hand.L], ["don", "kat", "kat", "don"]), 1.0)])
    # only k→d at the end is a counted colour change (R→L, alternated)
    assert p.colour_change_roll_rate == 0.0
    assert p.miss_rate == pytest.approx(0.25)


def test_start_hand_bias():
    recs = _many_streams([Hand.L, Hand.R, Hand.L], list("dkd"), count=MIN_PAIRS)
    p = build_profile([(recs, 1.0)])
    assert p.start_hand == Hand.L
    assert p.start_hand_bias == 1.0


# ---------------------------------------------------------------------------
# Real gaps — transition band and alt curve
# ---------------------------------------------------------------------------

def test_transition_band_uses_real_gap():
    # 140ms chart gaps: outside the band at 1.0x, ~93ms (inside) under DT
    recs = [_rec(i * 140, Hand.R, bucket=DensityBucket.SLOW) for i in range(MIN_PAIRS + 1)]
    assert build_profile([(recs, 1.0)]).transition_band_alt_rate is None
    assert build_profile([(recs, 1.5)]).transition_band_alt_rate == 0.0


def test_gap_alt_counts_steps_between_streams():
    # Every stream starts on R and ends on L: the step into the next stream
    # (L → R) alternates, the slow notes don't exist, slow_alt has no sample
    recs = _many_streams([Hand.R, Hand.L, Hand.R, Hand.L], list("dkdk"), count=MIN_PAIRS + 1)
    p = build_profile([(recs, 1.0)])
    assert p.slow_alt_rate is None
    assert p.gap_alt_rate == 1.0
    # Ending on R instead: each new stream restarts on the same hand
    recs = _many_streams([Hand.R, Hand.L, Hand.R], list("dkd"), count=MIN_PAIRS + 1)
    assert build_profile([(recs, 1.0)]).gap_alt_rate == 0.0


def test_gap_alt_only_counts_gaps_over_never_stream():
    # 140ms chart gaps: counted at 1.0x; ~93ms under DT (≤ 110ms): not counted
    hands = [Hand.L if i % 2 else Hand.R for i in range(MIN_PAIRS + 1)]
    recs = [_rec(i * 140, h, bucket=DensityBucket.SLOW) for i, h in enumerate(hands)]
    assert build_profile([(recs, 1.0)]).gap_alt_rate == 1.0
    assert build_profile([(recs, 1.5)]).gap_alt_rate is None
    at_limit = [_rec(i * NEVER_STREAM_GAP_MS, h) for i, h in enumerate(hands)]
    assert build_profile([(at_limit, 1.0)]).gap_alt_rate is None


def test_gap_alt_skips_misses():
    recs = [_rec(i * 200, None if i % 2 else Hand.R) for i in range(2 * MIN_PAIRS)]
    assert build_profile([(recs, 1.0)]).gap_alt_rate is None


def test_roll_curve_counts_colour_changes_by_real_gap():
    # kddk played RLRR: k→d alternates, d→k is a roll; d→d isn't a colour change
    recs = _many_streams([Hand.R, Hand.L, Hand.R, Hand.R], ["kat", "don", "don", "kat"])
    assert build_profile([(recs, 1.0)]).roll_curve == {60: (2 * MIN_PAIRS, MIN_PAIRS)}
    # under DT the same chart is 40ms real
    assert build_profile([(recs, 1.5)]).roll_curve == {40: (2 * MIN_PAIRS, MIN_PAIRS)}


def test_alt_ceiling_finds_first_bin_below_rate():
    # 60ms pairs alternate, 95ms pairs don't
    fast = [_rec(i * 60, Hand.L if i % 2 else Hand.R) for i in range(30)]
    slow = [_rec(10_000 + i * 95, Hand.R) for i in range(30)]
    p = build_profile([(fast + slow, 1.0)])
    assert p.alt_ceiling_ms == 95


def test_metrics_below_min_pairs_are_none():
    recs = _stream(0, 0, [Hand.L, Hand.R, Hand.L], list("dkd"))
    p = build_profile([(recs, 1.0)])
    assert p.colour_change_roll_rate is None
    assert p.start_hand is None
    assert label(p) == UNKNOWN_LABEL


def test_profile_aggregates_replays():
    one = _many_streams([Hand.L, Hand.R], list("dk"), count=MIN_PAIRS // 2)
    # Each replay alone is below MIN_PAIRS colour-change pairs; together they're enough
    assert build_profile([(one, 1.0)]).colour_change_roll_rate is None
    p = build_profile([(one, 1.0), (one, 1.0)])
    assert p.colour_change_roll_rate == 0.0
    assert p.replay_count == 2


def test_non300_curve_counts_every_pair_by_real_gap():
    # 60ms chart gaps under DT → 40ms real; the miss still counts as non-300
    recs = [_rec(0, Hand.L), _rec(60, None), _rec(120, Hand.R)]
    assert build_profile([(recs, 1.5)]).non300_curve == {40: (2, 1)}


def test_finger_usage_counts_both_keys_of_double_hit():
    recs = [_rec(0, Hand.LR), _rec(5000, Hand.L)]
    usage = build_profile([(recs, 1.0)]).by_density[DensityBucket.MAIN].finger_usage
    assert usage == {Finger.M1: pytest.approx(2 / 3), Finger.K1: pytest.approx(1 / 3)}


# ---------------------------------------------------------------------------
# Labels — §4.3
# ---------------------------------------------------------------------------

def _profile(**kw) -> PlaystyleProfile:
    """A semi-alt-looking profile; override fields per test."""
    base = dict(
        colour_change_roll_rate=0.01, gap_alt_rate=0.5, slow_alt_rate=0.5, transition_band_alt_rate=0.8,
        start_hand=Hand.R, start_hand_bias=0.5, slow_right_hand_share=0.5,
        alt_curve={}, roll_curve={}, non300_curve={}, alt_ceiling_ms=110, miss_rate=0.0, replay_count=10,
        by_density={b: DensityProfile(100, None, {}) for b in DensityBucket},
    )
    base.update(kw)
    return PlaystyleProfile(**base)


def _with_alt(p, main, fast):
    bd = dict(p.by_density)
    bd[DensityBucket.MAIN] = DensityProfile(100, main, {})
    bd[DensityBucket.FAST] = DensityProfile(100, fast, {})
    return dataclasses.replace(p, by_density=bd)


@pytest.mark.parametrize("kw,expected", [
    ({}, "Semi-alt"),
    ({"colour_change_roll_rate": 0.05}, "Roll"),
    ({"colour_change_roll_rate": 0.049}, "Semi-alt"),
    ({"gap_alt_rate": 0.85}, "Full-alt"),
    ({"gap_alt_rate": 0.84, "slow_alt_rate": 0.99}, "Semi-alt"),   # slow notes alone don't decide
    ({"transition_band_alt_rate": 0.34}, "Singletap"),
    ({"transition_band_alt_rate": 0.35}, "Semi-alt"),
    # Rule order: Roll beats Full-alt, Full-alt beats Singletap
    ({"colour_change_roll_rate": 0.2, "gap_alt_rate": 0.95}, "Roll"),
    ({"gap_alt_rate": 0.95, "transition_band_alt_rate": 0.1}, "Full-alt"),
    # Missing metrics skip their rule
    ({"colour_change_roll_rate": None}, "Semi-alt"),
    ({"gap_alt_rate": None, "transition_band_alt_rate": 0.1}, "Singletap"),
])
def test_main_style(kw, expected):
    assert main_style(_profile(**kw)) == expected


def test_unknown_when_no_core_metric():
    p = _profile(colour_change_roll_rate=None, gap_alt_rate=None, slow_alt_rate=None,
                 transition_band_alt_rate=None)
    assert main_style(p) is None
    assert label(p) == UNKNOWN_LABEL


def test_start_hand_modifier():
    assert "left-hand start" in modifiers(_profile(start_hand=Hand.L, start_hand_bias=0.65), "Semi-alt")
    assert modifiers(_profile(start_hand=Hand.L, start_hand_bias=0.64), "Semi-alt") == []
    # Full-alt never gets a start-hand modifier
    assert modifiers(_profile(start_hand=Hand.L, start_hand_bias=0.99), "Full-alt") == []


def test_slow_singletap_modifier():
    p = _profile(slow_alt_rate=0.1, slow_right_hand_share=0.9)
    assert "right-hand singletap on slow" in modifiers(p, "Semi-alt")
    assert "right-hand singletap on slow" in modifiers(p, "Roll")
    assert "right-hand singletap on slow" not in modifiers(p, "Singletap")
    p = _profile(slow_alt_rate=0.1, slow_right_hand_share=0.1)
    assert "left-hand singletap on slow" in modifiers(p, "Semi-alt")
    # Mixed hands on slow → no modifier
    assert modifiers(_profile(slow_alt_rate=0.1, slow_right_hand_share=0.6), "Semi-alt") == []


def test_light_roll_modifier():
    p = _profile(colour_change_roll_rate=0.04)
    assert "light roll" in modifiers(p, "Semi-alt")
    assert "light roll" not in modifiers(p, "Roll")


def test_rolls_fast_bursts_modifier():
    assert "rolls fast bursts" in modifiers(_with_alt(_profile(), 0.97, 0.81), "Roll")
    assert "rolls fast bursts" not in modifiers(_with_alt(_profile(), 0.97, 0.90), "Roll")
    assert "rolls fast bursts" not in modifiers(_with_alt(_profile(), 0.97, None), "Roll")


def test_full_label_matches_author_example():
    # §4.4: the project author's profile
    p = _profile(colour_change_roll_rate=0.017, slow_alt_rate=0.12, start_hand=Hand.L,
                 start_hand_bias=0.99, slow_right_hand_share=0.93)
    assert label(p) == "Semi-alt, left-hand start, right-hand singletap on slow"


def test_low_quality_annotation():
    assert label(_profile(miss_rate=0.31)).endswith("[low-quality play]")
    assert "[low-quality play]" not in label(_profile(miss_rate=0.30))



def test_counts_of_separate_replays_merge_into_the_same_profile(fixture_replay, fixture_beatmap):
    from_fixture = read_patterns(fixture_replay, fixture_beatmap)
    runs = [(from_fixture, 1.0), (from_fixture, 1.5),
            (_many_streams([Hand.R, Hand.L, Hand.R, Hand.R], ["kat", "don", "don", "kat"]), 1.0)]
    merged = ProfileCounts()
    for records, rate in runs:
        one = ProfileCounts().add_replay(records, rate)
        merged.merge(ProfileCounts.from_dict(json.loads(json.dumps(one.to_dict()))))   # stored and read back
    assert merged.profile() == build_profile(runs)
