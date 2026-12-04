"""Tests for hit judging — spec §2.1 (osu!stable taiko rules, and where osu!lazer differs)."""
import math

from analyzer import _match_hits_to_notes, HIT_300, HIT_100, HIT_MISS, BIG_NOTE_WINDOW
from osr_parser import HitEvent, KEY_M1, KEY_M2, KEY_K1, KEY_K2
from osu_parser import HitObject, NOTE_DON, NOTE_KAT, NOTE_ROLL, hit_windows_for_od

GREAT, OK, MISS = hit_windows_for_od(7.0)   # 29, 68, 85


class _Map:
    def __init__(self, *objects):
        self.hit_objects = list(objects)

    def hit_windows(self, mods=0):
        return GREAT, OK, MISS


def _don(t, big=False):
    return HitObject(t, NOTE_DON, big)


def _kat(t):
    return HitObject(t, NOTE_KAT, False)


def _press(t, keys=KEY_M1):
    return HitEvent(t, keys, keys)


def _results(beatmap, *events, lazer=False):
    return [r.result for r in _match_hits_to_notes(list(events), beatmap, lazer=lazer)]


def test_windows_follow_osu_interpolation():
    assert hit_windows_for_od(0) == (50, 120, 135)
    assert hit_windows_for_od(5) == (35, 80, 95)
    assert hit_windows_for_od(10) == (20, 50, 70)
    assert hit_windows_for_od(7) == (29, 68, 85)          # rounded down: 29, 68, 85


def test_300_and_100_windows_exclude_their_edge():
    m = _Map(_don(1000))
    assert _results(m, _press(1000 + GREAT - 1)) == [HIT_300]
    assert _results(m, _press(1000 + GREAT)) == [HIT_100]
    assert _results(m, _press(1000 + OK - 1)) == [HIT_100]
    assert _results(m, _press(1000 + OK)) == [HIT_MISS]   # inside the miss window: a miss


def test_too_early_press_is_ignored_but_early_inside_miss_window_is_a_miss():
    m = _Map(_don(1000))
    assert _results(m, _press(1000 - MISS - 1), _press(1000)) == [HIT_300]   # ignored, then hit
    assert _results(m, _press(1000 - MISS), _press(1000)) == [HIT_MISS]      # edge counts: miss


def test_wrong_colour_is_a_miss_and_the_press_is_used_up():
    m = _Map(_don(1000), _kat(1100))
    assert _results(m, _press(1000, KEY_M2), _press(1100, KEY_M2)) == [HIT_MISS, HIT_300]


def test_presses_go_to_the_earliest_waiting_note_not_the_matching_colour():
    # The old matcher let this don press skip the kat and hit the don after it
    m = _Map(_kat(1000), _don(1050))
    assert _results(m, _press(1010, KEY_M1)) == [HIT_MISS, HIT_MISS]


def test_note_stays_hittable_until_its_late_miss_window():
    m = _Map(_don(1000), _kat(1090))
    # +76: past the 100 window but inside the miss window → this note's miss,
    # the press is used up and doesn't spill onto the kat
    assert _results(m, _press(1076), _press(1092, KEY_M2)) == [HIT_MISS, HIT_300]


def test_unhit_note_is_a_miss_once_its_window_passes():
    m = _Map(_don(1000), _don(1200))
    assert _results(m, _press(1200)) == [HIT_MISS, HIT_300]


def test_don_and_kat_in_one_frame_do_nothing():
    m = _Map(_don(1000))
    assert _results(m, _press(1000, KEY_M1 | KEY_M2), _press(1005)) == [HIT_300]


def test_same_colour_keys_in_one_frame_are_one_press():
    m = _Map(_don(1000), _don(1040))
    assert _results(m, _press(1000, KEY_M1 | KEY_K1), _press(1040)) == [HIT_300, HIT_300]


def test_big_note_second_key_belongs_to_the_big_note():
    m = _Map(_don(1000, big=True), _don(1040))
    second = _press(1000 + BIG_NOTE_WINDOW - 1, KEY_K1)   # less than 30ms later
    assert _results(m, _press(1000), second, _press(1040)) == [HIT_300, HIT_300]
    # without the absorbing, the second key would have hit the next don 10ms early
    late = _press(1000 + BIG_NOTE_WINDOW, KEY_K1)
    res = _match_hits_to_notes([_press(1000), late], m)
    assert res[1].hit_time == late.t


def test_presses_during_a_drumroll_go_to_the_roll():
    m = _Map(HitObject(500, NOTE_ROLL, False, 950), _don(1000))
    assert _results(m, _press(940), _press(1000)) == [HIT_300]   # 940 would be -60: a miss


def test_misses_have_no_offset_or_key():
    m = _Map(_don(1000))
    [r] = _match_hits_to_notes([_press(1000, KEY_M2)], m)
    assert r.result == HIT_MISS and math.isnan(r.offset) and r.hit_time == -1 and r.key_used == 0


def test_lazer_late_press_outside_the_100_window_goes_to_the_next_note():
    m = _Map(_don(1000), _don(1080))
    late = _press(1000 + OK)                  # past the 100 window, inside the miss window
    assert _results(m, late) == [HIT_MISS, HIT_MISS]               # stable: a miss, and 1080 is never hit
    assert _results(m, late, lazer=True) == [HIT_MISS, HIT_300]    # lazer: it hits 1080, 12ms early


def test_lazer_early_press_inside_the_miss_window_is_still_a_miss():
    m = _Map(_don(1000))
    assert _results(m, _press(1000 - OK), lazer=True) == [HIT_MISS]


def test_lazer_only_the_first_press_in_a_frame_hits_a_note():
    m = _Map(_kat(1000), _don(1040))
    kat, don = _press(1020, KEY_M2), _press(1020, KEY_K1)       # two frames with the same time
    assert _results(m, kat, don) == [HIT_300, HIT_300]
    assert _results(m, kat, don, lazer=True) == [HIT_300, HIT_MISS]


def test_lazer_big_note_second_key_in_the_same_frame_still_counts():
    m = _Map(_kat(1000), _don(1100, big=True), _don(1150))
    events = [_press(1000, KEY_K2), _press(1100), _press(1100, KEY_K1), _press(1150)]
    assert _results(m, *events, lazer=True) == [HIT_300, HIT_300, HIT_300]
