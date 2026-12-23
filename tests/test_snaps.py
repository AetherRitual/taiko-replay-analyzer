"""Odd snaps — docs/nightmare-maps.md §15."""
import random

import snaps
from mapping import Library, build_library
from nightmare import Mapper, backbones
from osu_parser import NOTE_DON, NOTE_KAT, HitObject, TimingPoint
from passages import CLUSTER, FINE
from practice import is_made_here
from stars import star_rating
from test_nightmare import _chart, _weakness
from test_passages import _tech_song

FAST = {2: 20.0, 3: 25.0}       # doubles and triples they can play faster than anything longer
fastest = lambda n: FAST.get(n, 40.0)
# A measure at 125 BPM, where a ms is a FINE tick: 1/4s, a rest, a 1/6 triple and 1/4s again
BODY = (0, 120, 240, 360, 480, 600, 720, 840, 1200, 1280, 1360, 1440, 1560, 1680)


def _tech(measures=100, beat=480.0, rng=None):
    rng, k = rng or random.Random(5), beat / 480
    return [HitObject(round((m * 1920 + t) * k), rng.choice((NOTE_DON, NOTE_KAT)), t == 0, round((m * 1920 + t) * k))
            for m in range(measures) for t in BODY]


def _rewritten(seed, beat=480.0):
    objs, tp = _tech(beat=beat), TimingPoint(0, beat, 4, True)
    return objs, snaps.rewrite(objs, lambda t: tp, fastest, random.Random(seed))


def _groups(objs, got, beat=480.0):
    """Each new group: its notes from the one it starts on, and the note it lands on."""
    old = {o.time for o in objs}
    out, i = [], 0
    while i + 1 < len(got):
        if got[i].time in old and got[i + 1].time not in old:
            kind = _kind(got[i:], beat)
            out.append((got[i:i + kind[2]], got[i + kind[2]]))
            i += kind[2]
        else:
            i += 1
    return out


def _kind(notes, beat=480.0):
    """The kind of group notes start with."""
    ms = beat / FINE
    return next(kind for kind in snaps.GROUPS if len(notes) > kind[2]
                and all(abs(notes[k].time - notes[0].time - k * kind[1] * ms) <= 1 for k in range(kind[2]))
                and abs(notes[kind[2]].time - notes[0].time - kind[0] * ms) <= 1)


def _share(got, beat=480.0):
    gaps = [(b.time - a.time) * FINE / beat for a, b in zip(got, got[1:])]
    fast = [g for g in gaps if g < CLUSTER * FINE]
    return sum(snaps.is_odd(round(g)) for g in fast) / len(fast)


def test_groups_start_and_land_on_the_grid_and_nothing_else_changes():
    for seed in range(10):
        objs, got = _rewritten(seed)
        times = [o.time for o in got]
        assert times == sorted(set(times))
        groups = _groups(objs, got)
        assert len(groups) > 20
        for notes, landing in groups:
            for o in (notes[0], landing):
                assert o.time % 60 == 0 or o.time % 80 == 0              # the 1/8 or the 1/6 grid
            assert _kind([*notes, landing]) in snaps.GROUPS              # one the mappers write
        gone = {o.time for o in objs} - set(times)
        assert all(any(notes[0].time < t < landing.time for notes, landing in groups) for t in gone)
        assert not any(t % 480 == 0 for t in gone)                       # every beat stays


def test_about_the_target_share_of_gaps_is_odd_less_when_some_are_too_fast():
    weights = {k: sum(c.values()) for k, c in snaps.GROUPS.items()}
    playable = sum(w for k, w in weights.items() if snaps._playable(k, 300 / FINE, fastest)) / sum(weights.values())
    assert 0.2 < playable < 0.8                                  # at 200 BPM, 1/16 and the longer 1/12s are too fast
    for seed in range(5):
        objs, got = _rewritten(seed)
        assert _share(objs) == 0
        assert snaps.ODD_TARGET <= _share(got) < snaps.ODD_TARGET + 0.04
        objs, got = _rewritten(seed, beat=300.0)
        assert snaps.ODD_TARGET * playable <= _share(got, 300.0) < snaps.ODD_TARGET * playable + 0.04


def test_no_group_is_faster_than_they_play():
    for seed in range(10):
        objs, got = _rewritten(seed, beat=300.0)             # 200 BPM: a 1/16 is 19 ms, a 1/12 25
        for notes, landing in _groups(objs, got, 300.0):
            gap, back = notes[1].time - notes[0].time, landing.time - notes[-1].time
            run = len(notes) + (abs(back - gap) <= 1)        # landing at its own gap, the note is in it
            assert min(gap, back) >= max(fastest(k) for k in range(2, run + 1)) - 1
            assert not (len(notes) >= 4 and gap < 30)        # no 1/12 quads: 25 ms is under their fastest for 4


def test_colours_are_the_mappers_and_the_first_note_keeps_its_own():
    seen = set()
    for seed in range(10):
        objs, got = _rewritten(seed)
        old = {o.time: o for o in objs}
        for notes, landing in _groups(objs, got):
            colours = "".join("K" if o.kind == NOTE_KAT else "D" for o in notes)
            assert notes[0].kind == old[notes[0].time].kind and not notes[0].is_big
            assert landing.kind == old[landing.time].kind                 # (made small when another group starts on it)
            kind = _kind([*notes, landing])
            assert (colours if colours[0] == "D" else colours.translate(snaps._MIRROR)) in snaps.GROUPS[kind]
            seen.add(kind)
    assert len(seen) >= 6


def test_the_kind_is_tech_with_odd_snaps_and_hits_its_stars(tmp_path):
    for name in ("a", "b"):
        (tmp_path / "lib" / name).mkdir(parents=True)
        (tmp_path / "lib" / name / "x.osu").write_bytes(_tech_song(measures=40).encode())
    build_library(tmp_path / "lib").save(tmp_path / "measures.gz")
    library = Library.load(tmp_path / "measures.gz")
    (tmp_path / "song").mkdir()
    times = [i * 150 for i in range(32 * 8)]
    (tmp_path / "song" / "x.osu").write_bytes(_chart(times).encode())
    mapper = Mapper(backbones(tmp_path / "song"), _weakness(), library)
    easiest, hardest = (mapper.write(mapper.options[0], "snaps", s) for s in (0.0, 20.0))
    assert easiest.stars < hardest.stars
    m = mapper.make("snaps", (easiest.stars + hardest.stars) / 2)
    got = [o.time for o in m.beatmap.hit_objects]
    assert got == sorted(set(got)) and set(range(0, times[-1], 1200)) <= set(got)        # every downbeat
    share, top, third = m.snap_mix
    assert share >= 0.05 and top and abs(sum(x for _, x in top) - share) < 1e-9 and 0 <= third <= 1
    assert m.stars == star_rating(m.beatmap, 1.8)
    assert m.name.startswith("Nightmare Odd snaps ") and is_made_here(f"[Metadata]\r\nVersion:{m.name}\r\n")
