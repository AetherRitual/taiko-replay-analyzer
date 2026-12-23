"""Scroll speed changes kept out of patterns, and made as mappers do — docs/nightmare-maps.md §10, §16."""
import math
import random

import pytest

import scroll

from osu_parser import NOTE_DON, NOTE_ROLL, HitObject, TimingPoint
from scroll import even_scroll, has_own_changes, held_lengths, kiai_flags, mapped_scroll, own_speed, scroll_lines

BEAT = 400.0                      # 1/4 is 100 ms


def _notes(*times):
    return [HitObject(t, NOTE_DON, False, t) for t in times]


def _points(*changes):
    """A red line at 0 and scroll speed multipliers at times."""
    return [TimingPoint(0, BEAT, 4, True)] + [TimingPoint(t, -100 / sv, 4, False) for t, sv in changes]


def _speeds(points, objs):
    out = []
    for o in objs:
        sv = 1.0
        for tp in points:
            if tp.time <= o.time:
                sv = 1.0 if tp.uninherited else tp.sv_multiplier
        out.append(round(sv, 3))
    return out


def test_a_change_between_patterns_stays():
    objs, points = _notes(0, 100, 200, 400, 500, 600), _points((400, 1.5))
    assert even_scroll(points, objs) == points


@pytest.mark.parametrize("change, speeds", [
    (600, [1, 1, 1, 1, 1, 1.5]),              # on the pattern's last note: after it
    (500, [1, 1.5, 1.5, 1.5, 1.5, 1.5]),      # half and half: the new one
    (400, [1, 1.5, 1.5, 1.5, 1.5, 1.5])])     # on its second one: all of it
def test_a_pattern_has_the_speed_most_of_it_had(change, speeds):
    objs = _notes(0, 300, 400, 500, 600, 1000)
    assert _speeds(_points((change, 1.5)), objs) != speeds
    assert _speeds(even_scroll(_points((change, 1.5)), objs), objs) == speeds


def test_a_long_stream_has_one_speed_too():
    objs = _notes(*range(0, 4001, 100), 4400)
    assert _speeds(even_scroll(_points((1500, 1.6)), objs), objs) == [1.6] * 42
    assert _speeds(even_scroll(_points((2500, 1.6)), objs), objs) == [1.0] * 41 + [1.6]


def test_a_new_tempo_inside_a_pattern_doesnt_change_its_speed():
    points = [TimingPoint(0, BEAT, 4, True), TimingPoint(300, 2 * BEAT, 4, True)]
    objs = _notes(0, 100, 200, 300, 1000)
    got = even_scroll(points, objs)
    assert [tp for tp in got if tp.uninherited] == points
    assert _speeds(got, objs) == [1, 1, 1, 2, 1]                         # twice the multiplier at half the BPM; then the map's own


def test_drumrolls_keep_their_speed():
    """Their length depends on it."""
    objs = [*_notes(0, 100, 200), HitObject(300, NOTE_ROLL, False, 700), *_notes(800)]
    assert _speeds(even_scroll(_points((200, 1.5), (800, 1)), objs), objs)[3:] == [1.5, 1]


def test_scroll_tricks_are_left_alone():
    points = [TimingPoint(0, BEAT, 4, True), TimingPoint(150, float("inf"), 4, True), TimingPoint(160, BEAT, 4, True)]
    assert even_scroll(points, _notes(0, 100, 200)) == points


def test_lines_keep_volume_samples_and_kiai():
    before = _points((200, 1.5))
    lines = ["0,400,4,1,0,60,1,8", "200,-66.6666666666667,4,2,3,70,0,1"]
    after = even_scroll(before, _notes(0, 100, 200, 600))
    assert scroll_lines(before, lines, before) == lines
    assert scroll_lines(before, lines, after) == ["0,400,4,1,0,60,1,8", "200,-100,4,2,3,70,0,1", "600,-66.66666667,4,2,3,70,0,1"]


def _song(bars, notes_in, kiai_bars=()):
    """bars measures of 4 beats; notes_in(i): the 1/4s of measure i, in patterns of 4 with a 1/4 rest between."""
    objs, size = [], 4 * BEAT
    for i in range(bars):
        objs += _notes(*(round(i * size + k * BEAT / 4) for k in range(15) if k % 5 != 4 and k < notes_in(i)))
    points = [TimingPoint(0, BEAT, 4, True)] + [TimingPoint(i * size, -100, 4, False) for i in range(bars)]
    kiai = [False] + [i in kiai_bars for i in range(bars)]
    return objs, points, kiai, [(i * size, (i + 1) * size) for i in range(bars)]


def _changes_inside_patterns(points, objs):
    speeds = _speeds(points, objs)
    return sum(b.time - a.time < 0.46 * BEAT and x != y for a, b, x, y in zip(objs, objs[1:], speeds, speeds[1:]))


def test_kiai_is_faster_and_calm_parts_slower(monkeypatch):
    monkeypatch.setattr(scroll, "WOBBLE", 0.0)
    monkeypatch.setattr(scroll, "RAMP", 0.0)
    monkeypatch.setattr(scroll, "ACCENT", 0.0)
    objs, points, kiai, bars = _song(24, lambda i: 4 if i < 8 else 16, kiai_bars=range(16, 24))
    got = mapped_scroll(points, kiai, objs, bars, 1.1, BEAT, 1.0, random.Random(1))
    speeds = _speeds(got, objs)
    first = lambda bar: speeds[next(k for k, o in enumerate(objs) if o.time >= bar * 4 * BEAT)]
    assert (first(0), first(8), first(16)) == (0.95, 1.1, 1.15)          # calm, busy, kiai: rounded to 0.05
    assert _changes_inside_patterns(got, objs) == 0


def test_speed_changes_only_where_a_pattern_begins():
    objs = _notes(*range(0, 40 * 4 * int(BEAT), 100))                    # one stream through it all
    _, points, kiai, bars = _song(40, lambda i: 0, kiai_bars=range(8, 16))
    got = mapped_scroll(points, kiai, objs, bars, 1.0, BEAT, 1.0, random.Random(2))
    assert len(set(_speeds(got, objs))) == 1


def test_build_ups_and_accents_into_a_kiai(monkeypatch):
    monkeypatch.setattr(scroll, "WOBBLE", 0.0)
    monkeypatch.setattr(scroll, "RAMP", 1.0)
    monkeypatch.setattr(scroll, "ACCENT", 1.0)
    objs, points, kiai, bars = _song(16, lambda i: 12, kiai_bars=range(8, 16))
    got = mapped_scroll(points, kiai, objs, bars, 1.0, BEAT, 1.0, random.Random(3))
    speeds = _speeds(got, objs)
    at = lambda t: speeds[next(k for k, o in enumerate(objs) if o.time >= t)]
    rise = [at(t) for t in range(4 * 4 * int(BEAT), 7 * 4 * int(BEAT), int(BEAT))]
    assert rise == sorted(rise) and rise[0] == 1.0 and len(set(rise)) > 2                    # step by step, pattern by pattern
    last = max(k for k, o in enumerate(objs) if o.time < 8 * 4 * BEAT)
    assert speeds[last] >= 1.1 * 1.05 - 0.01 and at(8 * 4 * BEAT) == 1.05                   # an accent, then the kiai's
    assert _changes_inside_patterns(got, objs) == 0


def test_made_speeds_follow_the_tempo_and_keep_the_lines():
    points = [TimingPoint(0, 400.0, 4, True), TimingPoint(0, -50.0, 4, False), TimingPoint(800, -200.0, 4, False),
              TimingPoint(1600, 200.0, 4, True), TimingPoint(2400, 1e-3, 4, True)]
    objs = _notes(0, 800, 1600)
    got = mapped_scroll(points, [False] * 5, objs, [(0, 1600), (1600, 2400)], 1.1, 400.0, 1.0, random.Random(4))
    assert [(tp.time, tp.uninherited) for tp in got] == [(0, True), (0, False), (800, False), (1600, True), (1600, False), (2400, True)]
    speeds = _speeds(got, objs)
    assert speeds[1] == speeds[0] and speeds[2] == pytest.approx(speeds[0] / 2, abs=0.01)     # twice the tempo: the same on screen
    assert held_lengths(points, got, 0) == pytest.approx(speeds[0] / 2) and held_lengths(points, got, 900) == pytest.approx(speeds[0] * 2)


def test_own_changes_and_tricks():
    objs = _notes(*range(0, 4000, 100))
    assert not has_own_changes(_points((0, 1.2)), objs) and own_speed(_points((0, 1.2)), objs)[0] == pytest.approx(1.2 / BEAT)
    assert has_own_changes(_points((0, 1.0), (3000, 1.2)), objs)
    assert not has_own_changes(_points((0, 1.0), (3900, 1.2)), objs)                         # one note isn't a section
    assert own_speed(_points((0, 1.0), (3900, 5.0)), objs)[1] == math.inf


def test_kiai_is_read_from_the_file():
    text = "[General]\r\nMode: 1\r\n\r\n[TimingPoints]\r\n0,400,4,1,0,60,1,0\r\n// x\r\n800,-100,4,1,0,60,0,1\r\n1600,-100,4,1,0,60,0,9\r\n1700,-100\r\n\r\n[HitObjects]\r\n"
    assert kiai_flags(text) == [False, True, True, False]
