"""The deep analysis: meant presses (§2), mistakes and causes (§3/§4), hands (§5)."""
import dataclasses
import json

import pytest

from analyzer import HIT_300, HIT_MISS
from classifier import build_profile
from deep_stats import MistakeStats, PlayMistakes, add_up, habits
from explain import Cause, explain
from hands import HandCounts
from osr_parser import KEY_K1, KEY_K2, KEY_M1, KEY_M2, HitEvent
from osu_parser import HitObject
from pattern_reader import extra_presses, read_patterns
from presses import OFF_TIME, WRONG, meant_presses

KEYS = {("D", "L"): KEY_M1, ("D", "R"): KEY_K1, ("K", "L"): KEY_M2, ("K", "R"): KEY_K2}


def play(beatmap, replay, chart: str, pressed: str, gap: int = 60, shift=lambda i: 0, start_hand: str = "L"):
    """
    (records, extra presses) of a stream. chart: D / K per note. pressed: per note D, K
    or - (no press); "." repeats the chart. Hands alternate per press; < before a press
    keeps the hand of the one before.
    """
    notes = [HitObject(1000 + i * gap, "don" if c == "D" else "kat", False, 0) for i, c in enumerate(chart)]
    events, hand, i, stay = [], "R" if start_hand == "L" else "L", 0, False
    for c in pressed:
        if c == "<":
            stay = True
            continue
        if c != "-":
            hand = hand if stay else "L" if hand == "R" else "R"
            key = KEYS[chart[i] if c == "." else c, hand]
            events.append(HitEvent(notes[i].time + shift(i), key, key))
        stay = False
        i += 1
    bm = dataclasses.replace(beatmap, hit_objects=notes)
    rp = dataclasses.replace(replay, hit_events=events, mods=0, version=20260412)
    return read_patterns(rp, bm), extra_presses(rp, bm)


@pytest.fixture
def stream(fixture_beatmap, fixture_replay):
    return lambda *a, **k: play(fixture_beatmap, fixture_replay, *a, **k)


CHART = "DKDKKDDK" * 4


def test_a_skip_is_one_mistake_and_the_rest_is_knock_on(stream):
    chart = "DKDKDKDKDKDK" + "D" * 4
    recs, extra = stream(chart, "...." + "-" + "." * 11)
    assert recs[4].press is None
    assert all(r.press.result == HIT_300 for i, r in enumerate(recs) if i != 4)   # nothing else was done wrong
    missed = sum(r.hit_quality == HIT_MISS for r in recs)
    assert missed > 3                                                             # but the game saw a chain
    d = explain(recs, 1.0, extra)
    assert len(d.moments) == 1 and len(d.moments[0].mistakes) == 1
    m = d.moments[0]
    assert (m.cause, m.misses) == (Cause.TOO_SLOW, missed)
    assert d.knock_on >= missed - 1
    assert "No key was pressed for a don" in m.what and "one note off" in m.what
    assert any(s.title == "Recovering" for s in d.shortcomings)


def test_the_silent_hand_is_the_one_between_two_presses_of_the_other(stream):
    recs, extra = stream(CHART, "." * 9 + "-" + "<" + "." * 22)
    assert recs[8].press.hand == recs[10].press.hand == "L"
    d = explain(recs, 1.0, extra)
    assert "Your right hand didn't fire" in d.moments[0].why
    assert d.hands.hand("R").silent == 1 and d.hands.hand("L").silent == 0


def test_a_lone_wrong_key_is_a_slip_unless_it_was_wrong_there_before(stream):
    wrong = "." * 10 + ("D" if CHART[10] == "K" else "K") + "." * 21
    recs, extra = stream(CHART, wrong)
    clean, _ = stream(CHART, "." * 32)
    assert recs[10].press.result == WRONG
    assert explain(recs, 1.0, extra, others=[clean]).moments[0].cause is Cause.SLIP
    again = explain(recs, 1.0, extra, others=[clean, recs]).moments[0]
    assert again.cause is Cause.MISREAD and "1 of your 2 other plays" in again.why


def test_swapped_colours_with_alternating_hands_are_a_misread(stream):
    recs, extra = stream("KKKKDKKKKKKK", "....KD" + "......")
    m = explain(recs, 1.0, extra).moments[0]
    assert m.cause is Cause.MISREAD
    assert "don–kat as kat–don" in m.what


def test_off_time_and_extra_presses(stream):
    recs, extra = stream("D" * 6, "......", gap=400, shift=lambda i: 90 if i == 3 else 0)
    assert recs[3].press.result == OFF_TIME
    m = explain(recs, 1.0, extra).moments[0]
    assert m.cause is Cause.TIMING and "late" in m.what


def test_hits_drifting_late_under_load_are_stamina(stream):
    chart = "DK" * 130                              # 60 ms apart: 16.7 notes per second
    drift = lambda i: 0 if i < 170 else 14
    recs, extra = stream(chart, "." * 230 + "-" + "." * 29, shift=drift)
    m = explain(recs, 1.0, extra).moments[0]
    assert m.cause is Cause.STAMINA and "ms later" in m.why
    steady, extra = stream(chart, "." * 230 + "-" + "." * 29)
    assert explain(steady, 1.0, extra).moments[0].cause is Cause.TOO_SLOW


def test_a_mistake_on_the_first_note_is_explained_too(stream, fixture_replay, fixture_beatmap):
    profile = build_profile([(read_patterns(fixture_replay, fixture_beatmap), 1.0)])
    for first in ("D" if CHART[0] == "K" else "K", "-"):
        recs, extra = stream(CHART, first + "." * 31)
        assert explain(recs, 1.0, extra, profile=profile).moments[0].first == 0


def test_a_clean_play_has_nothing_to_explain(stream):
    recs, extra = stream(CHART, "." * 32)
    d = explain(recs, 1.0, extra)
    assert d.moments == () and d.shortcomings == () and d.summary == ("Every note a 300.",)


def test_the_weaker_hand_and_its_lateness(stream):
    # The left hand plays the even notes, 12 ms late and every 5th of them a 100
    recs, _ = stream("DK" * 100, "." * 200, shift=lambda i: 0 if i % 2 else 40 if i % 10 == 0 else 12)
    h = HandCounts().add_replay(recs, 1.0)
    assert h.weaker() == "L" and h.hand("R").bad == 0 and h.z() > 2
    assert h.hand("L").mean_offset - h.hand("R").mean_offset > 10
    assert h.ratio("L") is None                   # the other hand had none: no ratio
    both = HandCounts.from_dict(h.to_dict())
    both.merge(h)
    assert both.hand("L").n == 2 * h.hand("L").n and both.hand("L").bad == 2 * h.hand("L").bad
    d = explain(recs, 1.0, hands_usual=h)
    assert "left hand is weaker" in d.hands_text[0]
    assert any(s.title == "Left hand" for s in d.shortcomings)


def test_same_hand_pairs_dont_count_for_the_hands(stream):
    recs, _ = stream("D" * 10, "." + "<." * 9)
    h = HandCounts().add_replay(recs, 1.0)
    assert h.hand("L").n == h.hand("R").n == 0
    assert h.weaker() is None


def test_lining_up_only_the_doubtful_parts_changes_nothing_else(fixture_replay, fixture_beatmap):
    recs = read_patterns(fixture_replay, fixture_beatmap)
    for r in recs:
        if r.hit_quality == HIT_300:
            assert r.press is not None
            if r.press.result == HIT_300 and r.finger is not None:
                assert r.press.offset_ms == pytest.approx(r.offset_ms / fixture_replay.mod_rate)
    d = explain(recs, fixture_replay.mod_rate, extra_presses(fixture_replay, fixture_beatmap))
    explained = {i for m in d.moments for k in m.mistakes for i in k.misses}
    assert explained <= {i for i, r in enumerate(recs) if r.hit_quality == HIT_MISS}


def test_no_notes_no_presses():
    assert meant_presses([], [], [], 1.0, (30, 70, 90)) == ([], [])


# ── over all plays (§9) ──────────────────────────────────────────────

def _mistakes(stream, pressed: str) -> PlayMistakes:
    recs, extra = stream(CHART, pressed)
    return PlayMistakes.of(recs, 1.0, extra)


def _wrong_at(i: int) -> str:
    return "." * i + ("D" if CHART[i] == "K" else "K") + "." * (31 - i)


def test_play_mistakes_round_trip_and_add_up_to_the_plays_misses(stream):
    play = _mistakes(stream, "." * 12 + "-" + "." * 19)
    assert PlayMistakes.from_list(json.loads(json.dumps(play.to_list()))) == play
    assert sum(m.misses for m in play.moments) == len(play.missed) > 0
    stats = MistakeStats()
    stats.add(play, [m.cause for m in play.moments])
    stats.add(_mistakes(stream, "." * 32), [])
    assert (stats.replays, stats.notes, stats.misses) == (2, 64, len(play.missed))
    assert stats.share(Cause.TOO_SLOW) == 1.0 and stats.share(Cause.SLIP) == 0.0
    assert MistakeStats.from_dict(json.loads(json.dumps(stats.to_dict()))) == stats
    assert MistakeStats().share(Cause.SLIP) is None and MistakeStats().per_1000 is None


def test_the_profile_gives_a_play_the_same_causes_as_the_viewer(stream):
    runs = [stream(CHART, p) for p in (_wrong_at(10), _wrong_at(20), _wrong_at(10), "." * 12 + "-" + "." * 19)]
    plays = [(f"p{i}", "map", f"2026-01-0{i + 1}", PlayMistakes.of(r, 1.0, x)) for i, (r, x) in enumerate(runs)]
    causes, _ = add_up(plays)
    for i, (recs, extra) in enumerate(runs):
        d = explain(recs, 1.0, extra, others=[r for j, (r, _) in enumerate(runs) if j != i])
        assert causes[f"p{i}"] == [m.cause for m in sorted(d.moments, key=lambda m: m.start_ms)]
    assert causes["p0"] == [Cause.MISREAD] and causes["p1"] == [Cause.SLIP]
    # the same plays on different maps know nothing of each other
    assert add_up([(a, a, c, d) for a, _, c, d in plays])[0]["p0"] == [Cause.SLIP]


def test_places_are_what_is_still_missed_in_half_of_the_latest_plays(stream):
    miss, clean = _mistakes(stream, _wrong_at(10)), _mistakes(stream, "." * 32)

    def places(*oldest_first):
        return add_up([(f"p{i}", "map", f"2026-01-{i + 1:02d}", p) for i, p in enumerate(oldest_first)])[1]
    assert places(miss, miss) == []                              # twice isn't a habit
    [p] = places(miss, miss, miss, clean)
    assert (p.start_ms, p.missed, p.plays, p.misses) == (1600, 3, 4, 3)
    assert (p.replay_md5, p.cause, p.date) == ("p2", Cause.MISREAD, "2026-01-04")   # the latest play that missed it
    assert places(miss, miss, miss, clean, clean) == []          # got through it twice since
    assert places(miss, miss, miss, clean, clean, clean, miss, clean, clean, clean, clean) == []


def test_habits_rank_the_causes_and_compare_with_enough_players():
    mine = MistakeStats(10, 1000, 100, 45, {Cause.MISREAD: 60, Cause.SLIP: 40}, {Cause.MISREAD: 9, Cause.SLIP: 1})
    peer = MistakeStats(10, 1000, 10, 1, {Cause.MISREAD: 2}, {Cause.MISREAD: 1})
    first, second, recovering = habits(mine, [peer] * 3)
    assert first.title == "Misread" and "60% of your misses, in 9 moments" in first.text
    assert first.text.endswith("Other players: 20% of theirs.") and "in 1 moment." in second.text
    assert recovering.title == "Recovering"
    assert "Other players" not in habits(mine, [peer] * 2)[0].text
    assert habits(MistakeStats(), []) == []
