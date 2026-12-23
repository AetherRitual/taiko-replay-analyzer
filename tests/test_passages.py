"""Tech maps woven from passages of real ones (docs/nightmare-maps.md §5, §7)."""
import random
from pathlib import Path

import pytest

from mapping import Library, build_library
from nightmare import Mapper, backbones
from osu_parser import parse_osu
import passages
from passages import (COMMON_COLOURS, FINE, PAIR, Bar, Passages, Place, Weaver, fine_tick, groups, is_offbeat, is_tech, is_whole,
                      local_stars, plainer, runs_of_bars)
from stars import star_rating
from test_nightmare import _chart, _weakness

BEAT = 300.0
THEME = (0, 80, 160, 240, 360, 480, 720, 960, 1200, 1440, 1680)        # 1/6, 1/4 and rests
OTHER = (0, 240, 480, 560, 640, 720, 840, 960, 1200, 1440, 1680)        # the same, elsewhere
PLAIN = tuple(range(0, 4 * FINE, 240))


def _tech_song(name="Oni", measures=32) -> str:
    """Measures that alternate between two places for a group of 1/6."""
    return _chart([round((i * 4 + t / FINE) * BEAT) for i in range(measures) for t in (OTHER if i % 2 else THEME)], version=name)


def _bars(*rhythms, source=0, beat=BEAT):
    return [Bar(source, beat, 4, t, ("DK" * len(t))[:len(t)], "D") for t in rhythms]


def _weaver(*runs, fastest=lambda n: 20.0):
    sources = [f"map {i}" for i in range(1 + max(b.source for run in runs for b in run))]
    return Weaver(Passages(sources, runs), fastest, lambda ticks, colours, beat: 0.0)


def _song(n, ticks=PLAIN, busy=1.0):
    return [Place(ticks, BEAT, 4, busy, 0.0) for _ in range(n)]


@pytest.mark.parametrize("part, tick", [(1 / 4, 120), (1 / 6, 80), (1 / 12, 40), (1 / 5, 96), (1 / 7, 69), (3 / 8, 180), (5 / 12, 200)])
def test_ticks_hold_every_common_snapping(part, tick):
    assert fine_tick(part * 311 + 0.6, 311) == tick


def test_tech_maps_are_told_by_their_rhythms(tmp_path):
    def tech(text):
        (tmp_path / "x.osu").write_bytes(text.encode())
        return is_tech(parse_osu(tmp_path / "x.osu"))

    assert tech(_tech_song(measures=40))
    assert not tech(_tech_song(measures=8))                                              # too short to tell
    assert not tech(_chart([i * 75 for i in range(600)]))                                # a 1/4 stream
    doubled = [b * 300 + t for b in range(400) for t in ((0, 37, 75, 112, 150, 187, 225, 262) if b % 4 < 2 else (0, 75, 150, 225) if b % 4 == 2 else (0, 150))]
    assert not tech(_chart(doubled))                                                     # an ordinary map at half its BPM
    assert not is_tech(parse_osu(Path(__file__).parent / "fixtures" / "map.osu"))


def test_groups_that_fill_a_fourth_are_whole():
    assert groups([120, 80, 80, 80, 120, 60, 60, 240, 60, 60, 180, 120]) == [(80, 3), (60, 2), (60, 2), (180, 1)]
    assert groups([180, 60, 120, 80, 160, 240]) == [PAIR, PAIR] and is_whole(PAIR)         # 3/8 and 1/8 fill a half-beat
    assert groups([40, 80, 120, 200, 40, 120]) == [(40, 1), (80, 1), (200, 1), (40, 1)]    # but 1/12 is a lone double
    assert groups([150, 90, 240, 150]) == []                                               # swung 1/4s
    assert all(map(is_whole, [(80, 3), (60, 2), (96, 5), (160, 3), (69, 7), (40, 3)]))
    assert not any(map(is_whole, [(40, 1), (80, 1), (60, 1), (180, 1), (160, 1), (80, 2)]))        # a lone double and the like


def test_a_map_of_lone_doubles_isnt_tech(tmp_path):
    """Like BUZZ CUTZ's 1/12 double and 1/6 after it, in every beat."""
    (tmp_path / "x.osu").write_bytes(_chart([round(b * BEAT + t) for b in range(200) for t in (0, 75, 100, 150, 225)]).encode())
    assert not is_tech(parse_osu(tmp_path / "x.osu"))


def test_whole_groups_are_chosen_over_lone_doubles():
    whole = (0, 240, 480, 560, 640, 720, 840, 960, 1200, 1440, 1680)
    doubles = (0, 240, 280, 480, 720, 760, 960, 1200, 1240, 1440, 1680)
    got = _weaver(_bars(*[doubles] * 8, source=0), _bars(*[whole] * 8, source=1)).weave(_song(8), 0.0, random.Random(1))
    assert {b.ticks for b in got if b} == {whole}


def test_odd_snaps_weave_counts_thirds_as_interest():
    runs = (_bars((0, 240, 480), source=0),)
    plain = _weaver(*runs)
    more = Weaver(Passages(["map 0"], runs), lambda n: 20.0, lambda ticks, colours, beat: 0.0, thirds=0.5)
    for ticks, n in [((0, 160, 240, 480), 1), ((0, 160, 320, 480, 640, 800, 960), 3), ((0, 160, 320, 480, 640, 800, 960, 1120), 3), ((0, 120, 240), 0)]:
        assert more.interest(ticks, 4 * FINE, False) - plain.interest(ticks, 4 * FINE, False) == pytest.approx(0.5 * n)


def test_offbeat_eighths_are_told():
    on = [(0, 120, 240, 300, 360, 480), (0, 60, 120, 180, 240), (0, 60, 240), (240, 320, 400, 480)]
    off = [(0, 120, 180, 240, 360), (0, 180, 240), (0, 120, 240, 360, 420), (120, 160, 200, 240)]
    assert not any(map(is_offbeat, on)) and all(map(is_offbeat, off))
    assert is_offbeat((0, 240, 420), 480) and not is_offbeat((0, 240, 420))        # the next downbeat can make it one


def test_offbeat_eighths_are_never_written_and_sixths_come_before_eighths():
    offbeat = (0, 120, 180, 240, 480, 720, 960, 1200, 1440, 1680)
    assert not any(_weaver(_bars(*[offbeat] * 8)).weave(_song(8), 5.0, random.Random(1)))
    eighths = tuple(sorted({*PLAIN, 300, 360, 1260, 1320}))
    sixths = tuple(sorted({*PLAIN, 320, 400, 1280, 1360}))
    got = _weaver(_bars(*[eighths] * 8, source=0), _bars(*[sixths] * 8, source=1)).weave(_song(8), 6.0, random.Random(1))
    assert {b.ticks for b in got if b} == {sixths}


def test_measures_are_as_hard_as_asked():
    """Of two that fit, the one nearer the stars wanted."""
    light = (0, 240, 480, 560, 640, 720, 960, 1200, 1440, 1680)
    dense = (0, 80, 160, 240, 360, 480, 560, 640, 720, 840, 960, 1040, 1120, 1200, 1320, 1440, 1520, 1600, 1680, 1800)
    weaver = _weaver(_bars(*[dense] * 8, source=0), _bars(*[light] * 8, source=1))
    for wanted in (light, dense):
        got = weaver.weave(_song(8), local_stars(wanted, BEAT, 4), random.Random(1))
        assert {b.ticks for b in got if b} == {wanted}


def test_local_stars_are_near_the_real_ones(tmp_path):
    for ticks in (THEME, PLAIN, tuple(range(0, 1920, 120))):
        (tmp_path / "x.osu").write_bytes(_chart([round((i * 4 + t / FINE) * BEAT) for i in range(40) for t in ticks]).encode())
        assert local_stars(ticks, BEAT, 4) == pytest.approx(star_rating(parse_osu(tmp_path / "x.osu"), 1.8), abs=0.8)


def test_swing_goes_with_swing():
    swung = (0, 150, 240, 480, 560, 640, 720, 870, 960, 1200, 1350, 1440, 1680)
    weaver = _weaver(_bars(*[swung] * 8, source=0), _bars(*[THEME, tuple(range(0, 1920, 120))] * 4, source=1))
    goal = local_stars(swung, BEAT, 4)
    for song, used in ((False, {1}), (True, {0})):
        got = weaver.weave([Place(swung if song else PLAIN, BEAT, 4, 1.0, 0.0, song) for _ in range(8)], goal, random.Random(1))
        assert {b.source for b in got if b} == used


def test_a_passage_that_repeats_itself_wears_out():
    weaver = _weaver(_bars(*[THEME] * 6, *[PLAIN] * 3))
    assert weaver.worn[:3] == [0, 0, 0] and 0 < weaver.worn[3] < weaver.worn[5] and weaver.worn[-1] == 0


def test_bars_know_what_comes_after_them(tmp_path):
    (tmp_path / "x.osu").write_bytes(_tech_song().encode())
    (run,) = runs_of_bars(parse_osu(tmp_path / "x.osu"))
    assert len(run) == 32 and run[0].ticks == THEME and run[0].closes == run[1].colours[0] and run[-1].closes == ""
    p = Passages(["x"], [run, run[:3]])
    assert p.following[0] == 1 and p.following[31] == -1 and p.following[34] == -1
    assert [len(r) for r in p.runs()] == [32, 3]


def test_a_passage_is_followed(tmp_path):
    """Bars that fit equally well come from one map in its own order, not from here and there."""
    a = [(0, 66 + i, *PLAIN[1:]) for i in range(1, 9)]
    weaver = _weaver(_bars(*a, source=0), _bars(*a[::-1], source=1))
    got = weaver.weave(_song(8), 0.0, random.Random(1))
    assert len({b.source for b in got}) == 1
    assert [b.ticks for b in got] in (a, a[::-1])


def test_what_doesnt_fit_the_song_isnt_used():
    off_beat = tuple(t + 60 for t in PLAIN)
    assert _weaver(_bars(*[off_beat] * 8)).weave(_song(8), 0.0, random.Random(1)) == [None] * 8
    quiet = _weaver(_bars(*[THEME] * 8)).weave(_song(8, ticks=(0,), busy=0.1), 0.0, random.Random(1))
    assert quiet == [None] * 8


def test_nothing_faster_than_they_play():
    runs = _bars(*[THEME] * 8)
    assert any(_weaver(runs).weave(_song(8), 0.0, random.Random(1)))
    assert not any(_weaver(runs, fastest=lambda n: 55.0).weave(_song(8), 0.0, random.Random(1)))       # its 1/6s are 50 ms


def test_the_songs_own_maps_and_unchangeable_measures_are_left_alone():
    passages = Passages(["this song"], [_bars(*[THEME] * 8)])
    weaver = Weaver(passages, lambda n: 20.0, lambda *a: 0.0, without="this song")
    assert weaver.weave(_song(8), 0.0, random.Random(1)) == [None] * 8
    song = _song(8)
    song[2] = None
    got = _weaver(_bars(*[THEME, OTHER] * 4)).weave(song, 0.0, random.Random(1))
    assert got[2] is None and got[0] is not None
    assert [b is None for b in _weaver(_bars(*[THEME, OTHER] * 4)).weave([None, *_song(4)], 0.0, random.Random(1))] == [True] + [False] * 4


def test_a_tech_nightmare_map(tmp_path):
    for name in ("a", "b"):
        (tmp_path / "lib" / name).mkdir(parents=True)
        (tmp_path / "lib" / name / "x.osu").write_bytes(_tech_song(measures=40).encode())
    built = build_library(tmp_path / "lib")
    built.save(tmp_path / "measures.gz")
    library = Library.load(tmp_path / "measures.gz")
    assert library.tech.sources == built.tech.sources and library.tech.bars == built.tech.bars and library.tech.following == built.tech.following
    (tmp_path / "song").mkdir()
    times = [i * 150 for i in range(32 * 8)]
    (tmp_path / "song" / "x.osu").write_bytes(_chart(times).encode())
    weak = _weakness()
    options = backbones(tmp_path / "song")
    m = Mapper(options, weak, library).make("tech", 5.0)
    got = [o.time for o in m.beatmap.hit_objects]
    assert got == sorted(set(got)) and 1.1 * len(times) < len(got) < 1.4 * len(times)
    assert set(range(0, times[-1], 300)) <= set(got)                                     # every beat is still there
    assert {round((b - a) / 300, 2) for a, b in zip(got, got[1:])} >= {0.17, 0.25, 0.5}
    again = Mapper(options, weak, library).make("tech", 5.0)
    assert again.beatmap.hit_objects == m.beatmap.hit_objects


def test_rare_colours_in_groups_get_less_common(monkeypatch):
    ticks = (0, 80, 160, 240, 360, 480, 1200, 1260)           # a 1/6 quad, 1/4s, a 1/8 double
    monkeypatch.setattr(passages, "RECOLOUR", 1.0)
    got = plainer(ticks, "KKDDKDKD", 4 * FINE, "", random.Random(1))
    assert got[:4] in COMMON_COLOURS[80, 4] and got[0] == "K" and got[4:] == "KDKK"        # the 1/4s stay, the double is KK
    assert plainer((0, 80, 160, 240), "KKKD", 4 * FINE, "", random.Random(1)) == "KKKD"                # common already
    assert plainer((0, 1800, 1860), "DKD", 4 * FINE, "K", random.Random(1)) == "DKD"                    # a triple into the next downbeat
    monkeypatch.setattr(passages, "RECOLOUR", 0.5)
    rng = random.Random(2)
    changed = sum(plainer(ticks, "KKDDKDKD", 4 * FINE, "", rng)[:4] != "KKDD" for _ in range(1000))
    assert 400 < changed < 600
