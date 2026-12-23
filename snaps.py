"""
Odd snaps (docs/nightmare-maps.md §15): a tech map, with more 1/3, and odd groups set into it where the mappers of
the hardest tech maps put them: from a note on the grid back onto the grid, with simple colours. No pygame.
"""
import math
import random
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import replace

from osu_parser import NOTE_DON, NOTE_KAT, BeatmapInfo, HitObject, TimingPoint
from passages import CLUSTER, FINE, fine_tick

ODD_TARGET = 0.12         # of the gaps in patterns, odd snaps: the author's examples have 6-15%, Menstrual blood diffs 6-26%;
                          # less by the share of GROUPS too fast for the player at the song's tempo
_NEAR = 2.0               # ms: a note this close to where a group lands is the one it lands on

# The odd groups 74 hard maps of syaron105, aHTaoN and KawaiiBass have (86% of them), as (from the first note to the
# note back on the grid, the group's gap, in FINE ticks; its notes) -> its colourings, the first note's as D, per 1000
GROUPS: dict[tuple[float, float, int], dict[str, int]] = {
    (FINE / 4, FINE / 16, 2): {"DD": 255, "DK": 41},
    (FINE / 4, FINE / 12, 2): {"DD": 139, "DK": 41},
    (FINE / 2, FINE / 12, 2): {"DD": 45, "DK": 9},
    (FINE / 2, FINE / 12, 3): {"DDD": 8, "DDK": 4},
    (FINE / 2, FINE / 12, 4): {"DDKK": 10, "DDDK": 9, "DDDD": 8, "DKKD": 5},
    (FINE / 3, FINE / 12, 2): {"DD": 44, "DK": 21},
    (FINE / 3, FINE / 12, 3): {"DDK": 7, "DKD": 6, "DDD": 6},
    (FINE / 2, FINE / 16, 2): {"DD": 41},
    (FINE * 3 / 8, FINE / 12, 4): {"DDDK": 25, "DKKD": 6},
    (FINE / 2, FINE * 3 / 16, 3): {"DKD": 23, "DDK": 23},
    (FINE * 2 / 3, FINE * 5 / 12, 2): {"DD": 11, "DK": 7},
    (FINE, FINE / 12, 2): {"DD": 7},
    (FINE * 5 / 8, FINE * 3 / 16, 3): {"DDK": 7, "DKD": 4},
    (FINE / 2, FINE / 5, 2): {"DD": 6},
    (FINE / 3, FINE / 9, 2): {"DK": 6, "DD": 5},
    (FINE, FINE * 3 / 16, 5): {"DKKKD": 5},
    (FINE / 2, FINE / 7, 2): {"DD": 5, "DK": 4},
    (FINE * 3 / 8, FINE / 16, 2): {"DD": 5},
    (FINE / 3, FINE * 2 / 9, 2): {"DK": 5},
    (FINE, FINE / 5, 5): {"DKKDD": 8, "DDDDD": 4},           # 1/5 landing on the next beat
}
THIRDS_INTEREST = 0.3     # what each 1/3 in a measure (up to 3) adds to its interest when weaving odd snaps' tech (§7):
                          # the author asked for more 1/3 (it was 4% of the gaps in patterns); this gives about 7%
NAMES = {FINE / 16: "1/16", FINE / 12: "1/12", FINE * 3 / 16: "3/16", FINE * 5 / 12: "5/12", FINE / 5: "1/5", FINE / 7: "1/7",
         FINE / 9: "1/9", FINE * 2 / 9: "2/9", FINE / 10: "1/10", FINE * 5 / 16: "5/16", FINE * 7 / 16: "7/16", FINE * 2 / 5: "2/5",
         FINE * 3 / 10: "3/10", FINE * 2 / 7: "2/7", FINE * 5 / 14: "5/14"}
_MIRROR = str.maketrans("DK", "KD")

Kind = tuple[float, float, int]


def rewrite(objs: Sequence[HitObject], tempo_at: Callable[[float], TimingPoint | None], fastest: Callable[[int], float],
            rng: random.Random) -> list[HitObject]:
    """The objects with odd groups set into them until ODD_TARGET of the gaps in patterns are odd (§15).
    tempo_at: the red timing point in force, None where the tempo is a scroll trick."""
    times = [o.time for o in objs]
    notes = [o.kind in (NOTE_DON, NOTE_KAT) for o in objs]
    tempo = [tempo_at(t) for t in times]
    quick, odds = [False] * len(objs), [False] * len(objs)          # of the gap after each object
    for i in range(len(objs) - 1):
        if notes[i] and notes[i + 1] and tempo[i] is not None and (gap := fine_tick(times[i + 1] - times[i], tempo[i].beat_len)) < CLUSTER * FINE:
            quick[i], odds[i] = True, is_odd(gap)
    fast, odd = sum(quick), sum(odds)
    kinds = list(GROUPS)
    places = [_places(objs, times, notes, tempo, kind, fastest) for kind in kinds]
    weights = [sum(GROUPS[k].values()) for k in kinds]
    beats = Counter(tp.beat_len for tp, note in zip(tempo, notes) if note and tp is not None)
    beat = beats.most_common(1)[0][0] if beats else 0.0
    target = ODD_TARGET * sum(w for k, w in zip(kinds, weights) if _playable(k, beat / FINE, fastest)) / sum(weights)
    taken = [False] * len(objs)             # a group's first note and the notes it took the place of
    heads: dict[int, float] = {}            # where a group starts: its gap (ms)
    landings: dict[int, float] = {}         # where a group lands: the gap from its last note (ms)
    chosen: list[tuple[int, int, Kind]] = []
    while odd < target * fast and any(weights):
        k = rng.choices(range(len(kinds)), weights)[0]
        if not places[k]:
            weights[k] = 0
            continue
        a, b = places[k].pop(rng.randrange(len(places[k])))
        kind = span, gap, n = kinds[k]
        ms = tempo[a].beat_len / FINE
        back = span - (n - 1) * gap
        if any(taken[a:b]) or landings.get(a, math.inf) <= gap * ms + 1 or back * ms <= heads.get(b, 0.0) + 1:
            continue              # among another's notes, or the note before either group would be in it
        taken[a:b] = [True] * (b - a)
        heads[a], landings[b] = gap * ms, back * ms
        chosen.append((a, b, kind))
        new = [g for g in [gap] * (n - 1) + [back] if g < CLUSTER * FINE]
        fast += len(new) - sum(quick[a:b])
        odd += sum(map(is_odd, new)) - sum(odds[a:b])
    out: list[HitObject] = []
    kept = 0
    for a, b, kind in sorted(chosen):
        out += objs[kept:a]
        out += _group(objs[a], tempo[a].beat_len, kind, rng)
        kept = b
    return out + list(objs[kept:])


def is_odd(gap: float) -> bool:
    """Is a gap (FINE ticks) on neither the 1/8 nor the 1/6 grid?"""
    return gap > 0 and not (_on(gap, FINE / 8) or _on(gap, FINE / 6))


def _is_third(gap: float) -> bool:
    return abs(gap - FINE / 3) <= 1


def _on(tick: float, step: float) -> bool:
    return abs(tick / step - round(tick / step)) * step <= 1


def _places(objs: Sequence[HitObject], times: Sequence[int], notes: Sequence[bool], tempo: Sequence[TimingPoint | None],
            kind: Kind, fastest: Callable[[int], float]) -> list[tuple[int, int]]:
    """Where a kind of group fits: (its first note, the note it lands on)."""
    span, gap, n = kind
    out = []
    for a, o in enumerate(objs):
        tp = tempo[a]
        if not notes[a] or tp is None or not _playable(kind, (ms := tp.beat_len / FINE), fastest):
            continue
        tick = fine_tick(o.time - tp.time, tp.beat_len)
        if not (_on(tick, FINE / 8) or _on(tick, FINE / 6)):
            continue
        land = o.time + span * ms
        b = bisect_left(times, land - _NEAR)
        if b >= len(objs) or abs(times[b] - land) > _NEAR or not all(notes[a:b + 1]) or tempo[b] != tp:
            continue
        if any(_on(fine_tick(times[i] - tp.time, tp.beat_len), FINE) for i in range(a + 1, b)):
            continue                                                # the notes it takes the place of aren't on a beat
        if a > 0 and o.time - times[a - 1] <= gap * ms + 1:
            continue                                                # the note before would be in it
        out.append((a, b))
    return out


def _playable(kind: Kind, ms: float, fastest: Callable[[int], float]) -> bool:
    """Is no gap of the group faster than their fastest for a run of its notes (§6)? ms: per FINE tick."""
    span, gap, n = kind
    back = span - (n - 1) * gap                                     # from its last note to the grid
    run = n + 1 if abs(back - gap) <= 1 else n                      # landing at its own gap, the note is in it
    return min(gap, back) * ms >= max(fastest(k) for k in range(2, run + 1))


def _group(head: HitObject, beat: float, kind: Kind, rng: random.Random) -> list[HitObject]:
    """A group of a kind from head, its colouring drawn by how often mappers write it, head's colour kept."""
    colourings = GROUPS[kind]
    colours = rng.choices(list(colourings), list(colourings.values()))[0]
    if head.kind == NOTE_KAT:
        colours = colours.translate(_MIRROR)
    step = kind[1] * beat / FINE
    out = [replace(head, is_big=False) if head.is_big else head]
    for k, c in enumerate(colours[1:], 1):
        t = round(head.time + k * step)
        out.append(HitObject(t, NOTE_KAT if c == "K" else NOTE_DON, False, t))
    return out


def mix(bm: BeatmapInfo) -> tuple[float, list[tuple[str, float]], float]:
    """Of the gaps in patterns: the share that are odd snaps, each odd snap's share (the most common first), and 1/3's."""
    notes = [o for o in bm.hit_objects if o.kind in (NOTE_DON, NOTE_KAT)]
    fast, found, third = 0, {}, 0
    for a, b in zip(notes, notes[1:]):
        tp = bm.timing_point_at(a.time)
        if tp is None or (gap := fine_tick(b.time - a.time, tp.beat_len)) >= CLUSTER * FINE:
            continue
        fast += 1
        third += _is_third(gap)
        if is_odd(gap):
            name = next((s for g, s in NAMES.items() if abs(g - gap) <= 1.5), "others")
            found[name] = found.get(name, 0) + 1
    fast = max(1, fast)
    return sum(found.values()) / fast, [(s, n / fast) for s, n in sorted(found.items(), key=lambda x: -x[1])], third / fast
