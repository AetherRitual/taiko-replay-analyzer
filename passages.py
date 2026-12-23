"""
Maps woven from passages of real ones (docs/nightmare-maps.md §7): the tech maps in the
Songs folder measure by measure, and which of their passages fit a song best.
No pygame.
"""
from __future__ import annotations

import heapq
import math
import random
from bisect import bisect_left
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache

from osu_parser import NOTE_DON, NOTE_KAT, BeatmapInfo, TimingPoint
from stars import ratio_difficulty, stars_of

FINE = 480                        # ticks per beat: every common snapping to within 0.4 ms
_GRIDS = (120, 80, 60, 40, 30, 96, 480 / 7, 240 / 7, 480 / 9)      # 1/4, 1/6, 1/8, 1/12, 1/16, 1/5, 1/7, 1/14, 1/9
_SNAP_MS = 2.0
_SLOT = 20                        # fine ticks per bit of a mask: 1/24 beat
_BEAT, _HALF = 24, 12             # in slots
CLUSTER = 0.46                    # beats: notes closer than this are one pattern
_FOURTH, _SIXTH, _SAME = FINE // 4, FINE // 6, 4     # a 1/4 and a 1/6; gaps this close are the same rhythm
_SWUNG = 150, 90                  # a swung song's 1/4s, long and short: 5/16 and 3/16
_FINEST_PAIR = 60                 # two odd gaps that fill a half-beat belong together when neither is finer than 1/8

# A tech map (§5): 1/4 (straight or swung) with whole groups of something else in it
TECH_NOTES, TECH_FOURTHS = 400, 0.4        # notes; the share of 1/4 and pairs among the gaps of patterns
TECH_WHOLE, TECH_BROKEN = 0.03, 0.07       # groups per note: at least, at most
TECH_CHANGES = 0.05                        # changes of rhythm inside patterns, per note
TECH_RESTS = 0.05                          # of all gaps are half a beat or longer
TECH_EIGHTHS = 5                           # in a row: more, and it's an ordinary map at half its BPM

# local_stars: fitted to stars.py on 2,500 measures (correlation 0.98, off by 0.35 stars on average)
_STAR_SPEED, _STAR_CHANGE = 0.0585, 0.0578
_STAR_SAME, _STAR_SLOW = 5.0, 260.0        # ms: gaps that are one rhythm; a change to a slower one than this counts less


@dataclass(frozen=True, slots=True)
class Bar:
    """One measure of a source map."""
    source: int                   # which map
    beat: float                   # ms
    meter: int
    ticks: tuple[int, ...]        # in FINE per beat, without the next downbeat
    colours: str
    closes: str                   # the colour of the note on the next downbeat, "" when there's none


class Passages:
    """Source maps as bars; following[i] is the bar after bar i in the same map, or -1."""

    def __init__(self, sources: Sequence[str], runs: Iterable[Sequence[Bar]]):
        self.sources = sources                # the maps' folder names
        self.bars: list[Bar] = []
        self.following: list[int] = []
        for run in runs:
            for k, bar in enumerate(run):
                self.following.append(len(self.bars) + 1 if k + 1 < len(run) else -1)
                self.bars.append(bar)

    def runs(self) -> Iterator[list[Bar]]:
        run: list[Bar] = []
        for bar, n in zip(self.bars, self.following):
            run.append(bar)
            if n < 0:
                yield run
                run = []


def _near(a: float, b: float) -> bool:
    return abs(a - b) <= _SAME


def _is_fourth(gap: int) -> bool:
    return _near(gap, _FOURTH) or _near(gap, _SWUNG[0]) or _near(gap, _SWUNG[1])


PAIR = 2 * _FOURTH, 1             # two gaps of different length that fill a half-beat, as 3/8 and 1/8


def spans(gaps: Iterable[int]) -> list[tuple[int, int, int]]:
    """Where the groups of odd rhythm are among gaps in fine ticks: (the index of the first gap, how many, the gap); a
    pair is (index, 2, 0). 1/4s and rests aren't odd."""
    gaps, out, i = list(gaps), [], 0
    while i < len(gaps):
        g = gaps[i]
        if g > CLUSTER * FINE or _is_fourth(g):
            i += 1
            continue
        n = 1
        while i + n < len(gaps) and _near(gaps[i + n], gaps[i + n - 1]):
            n += 1
        if (n == 1 and i + 1 < len(gaps) and _near(g + gaps[i + 1], 2 * _FOURTH) and min(g, gaps[i + 1]) >= _FINEST_PAIR - _SAME
                and not (i + 2 < len(gaps) and _near(gaps[i + 1], gaps[i + 2]))):
            out.append((i, 2, 0))
            i += 2
        else:
            out.append((i, n, g))
            i += n
    return out


def groups(gaps: Iterable[int]) -> list[tuple[int, int]]:
    """The groups of odd rhythm among gaps in fine ticks: (the gap, how many of it), or PAIR."""
    return [PAIR if g == 0 else (g, n) for _, n, g in spans(gaps)]


def is_whole(group: tuple[int, int]) -> bool:
    """Does it fill 1/4s exactly, as four notes of 1/6 fill a half-beat? What doesn't is a lone 1/12 double or the like."""
    gap, n = group
    off = gap * n % _FOURTH
    return min(off, _FOURTH - off) <= _SAME


# The common colourings of a group of 2–4 notes (§7: with their mirrors, 80% of the groups in hard maps), by its gap
# in fine ticks and notes, with how common each is (%). Doubles of 1/3, 1/6, 1/12 and 1/16 have all four.
COMMON_COLOURS = {
    (160, 3): {"DKD": 22, "KDK": 20, "DDK": 18, "KKD": 14, "DDD": 8, "KKK": 7},
    (160, 4): {"DDDK": 20, "KKKD": 19, "KDDK": 18, "DKKD": 10, "KKKK": 5, "DDDD": 5, "KKDK": 5, "DDKD": 2},
    (80, 3): {"KKD": 23, "DDK": 22, "DDD": 17, "KKK": 16, "KDK": 7, "DKD": 5},
    (80, 4): {"KKKD": 33, "DDDK": 23, "KDDK": 15, "DKKD": 8, "KKKK": 5, "DDDD": 4},
    (60, 2): {"KK": 51, "DD": 31},
    (60, 3): {"KKD": 28, "DDK": 24, "KKK": 17, "DDD": 14},
    (60, 4): {"KKKD": 12, "DDDK": 11, "KKKK": 11, "DKKD": 9, "KKDD": 9, "DDDD": 8, "KDDK": 8, "KDKD": 7, "DDKK": 5, "DKDK": 5},
    (40, 3): {"KKD": 22, "DDK": 20, "KKK": 20, "DDD": 13, "KDD": 9, "DKK": 6},
    (40, 4): {"KKKD": 30, "DDDK": 18, "KDDK": 11, "DKKD": 8, "KKKK": 8, "DDDD": 7},
}
RECOLOUR = 0.5                    # of the groups with another colouring get a common one: the author likes some (§7)


def plainer(ticks: Sequence[int], colours: str, length: int, closes: str, rng: random.Random) -> str:
    """A bar's colours with fewer rare ones in groups of 2–4 notes (§7). closes: the colour of the next downbeat, at
    length; it stays."""
    ticks = [*ticks, length] if closes else list(ticks)
    whole = colours + closes
    out = list(colours)
    for i, n, g in spans(b - a for a, b in zip(ticks, ticks[1:])):
        common = next((c for (gap, notes), c in COMMON_COLOURS.items() if notes == n + 1 and _near(gap, g)), None) if g else None
        if common is None or i + n >= len(out) or whole[i:i + n + 1] in common or rng.random() >= RECOLOUR:
            continue
        options = {c: w for c, w in common.items() if c[0] == out[i]}
        if options:
            out[i:i + n + 1] = rng.choices(list(options), list(options.values()))[0]
    return "".join(out)


def is_offbeat(ticks: Sequence[int], closing: int | None = None) -> bool:
    """Does a group of 1/8 or finer start off the beats and half-beats? Those can't be read (the author, 2026-12-20)."""
    before = CLUSTER * FINE
    for a, b in zip(ticks, ticks[1:] if closing is None else (*ticks[1:], closing)):
        gap = b - a
        if gap <= _FINEST_PAIR + _SAME and abs(gap - before) > _SAME and min(a % (FINE // 2), -a % (FINE // 2)) > _SAME:
            return True
        before = gap
    return False


def is_swung(ticks: Sequence[int]) -> bool:
    """Does the measure have swung 1/4s?"""
    return any(_near(b - a, _SWUNG[0]) for a, b in zip(ticks, ticks[1:]))


def is_straight(ticks: Sequence[int]) -> bool:
    """Does it have straight 1/4s in a row?"""
    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    return any(_near(a, _FOURTH) and _near(b, _FOURTH) for a, b in zip(gaps, gaps[1:]))


def is_tempo(tp: TimingPoint, rate: float = 1.0) -> bool:
    """Is it a tempo, not a scroll trick? rate: how much the map was sped up."""
    return 150 <= tp.beat_len * rate <= 2000 and 1 <= tp.meter <= 16


def is_tech(bm: BeatmapInfo) -> bool:
    """Is the map 1/4 with other rhythms set into it?"""
    objs = [o for o in bm.hit_objects if o.kind in (NOTE_DON, NOTE_KAT)]
    n = len(objs)
    if n < TECH_NOTES:
        return False
    gaps = []
    for a, b in zip(objs, objs[1:]):
        tp = bm.timing_point_at(a.time)
        gaps.append(fine_tick(b.time - a.time, tp.beat_len) if tp is not None and is_tempo(tp) else FINE)
    quick = [g <= CLUSTER * FINE for g in gaps]
    found = groups(gaps)
    pairs = found.count(PAIR)
    fourths = sum(map(_is_fourth, gaps)) + 2 * pairs
    changes = sum(p and q and abs(a - b) > _SAME for a, b, p, q in zip(gaps, gaps[1:], quick, quick[1:]))
    if fourths < TECH_FOURTHS * sum(quick) or changes < TECH_CHANGES * n or n - 1 - sum(quick) < TECH_RESTS * n:
        return False
    broken = sum(not is_whole(g) for g in found)
    whole = len(found) - broken - pairs
    eighths = [k for g, k in found if abs(g - _FOURTH / 2) <= _SAME]
    return (whole >= TECH_WHOLE * n and broken <= TECH_BROKEN * n
            and sum(k * k for k in eighths) <= TECH_EIGHTHS * sum(eighths))


def fine_tick(ms: float, beat: float) -> int:
    x = ms / beat * FINE
    for q in _GRIDS:
        y = round(x / q) * q
        if abs(y - x) * beat / FINE <= _SNAP_MS:
            return max(0, round(y))
    return max(0, round(x))


def local_stars(ticks: Sequence[int], beat: float, meter: int) -> float:
    """About how many stars a map of this measure over and over would have (§7); its colours aren't looked at."""
    n = len(ticks)
    if n < 2:
        return 0.0
    ms = beat / FINE
    gaps = [(ticks[0] + meter * FINE - ticks[-1]) * ms] + [(b - a) * ms for a, b in zip(ticks, ticks[1:])]
    speed = sum(0.5 + 20 / (gaps[i] + gaps[i - 1] + gaps[i - 2] + gaps[(i - 3) % n] / 2) + 10 / (gaps[i] + gaps[i - 1]) for i in range(n))
    runs: list[float] = []            # the gap of each run of one rhythm
    for g in gaps:
        if not runs or abs(g - runs[-1]) > _STAR_SAME:
            runs.append(g)
    if len(runs) > 1 and abs(runs[0] - runs[-1]) <= _STAR_SAME:
        runs.pop()
    change = sum(_change(round(b / a, 2)) * (1 if b < _STAR_SLOW else 0.3) for a, b in zip([runs[-1], *runs], runs)) if len(runs) > 1 else 0.0
    seconds = meter * beat / 1000
    return stars_of(math.hypot(_STAR_SPEED * speed / seconds, _STAR_CHANGE * change / seconds))


@lru_cache(maxsize=None)
def _change(ratio: float) -> float:
    return (ratio_difficulty(ratio) / 2) ** 0.75


def runs_of_bars(bm: BeatmapInfo, source: int = 0) -> list[list[Bar]]:
    """The map's measures in unbroken runs; a run ends at held notes, a new timing point or 2 empty measures."""
    objs = bm.hit_objects
    reds = [tp for tp in bm.timing_points if tp.uninherited]
    times = [o.time for o in objs]
    out: list[list[Bar]] = [[]]
    for i, tp in enumerate(reds):
        out.append([])
        if not times or not is_tempo(tp):
            continue
        size = tp.beat_len * tp.meter
        end = reds[i + 1].time + 2 if i + 1 < len(reds) else times[-1] + size
        n = max(0, math.floor((times[0] + 2 - tp.time) / size))
        while (start := tp.time + n * size) + size <= end and start <= times[-1] + 2:
            n += 1
            a, b = bisect_left(times, start - 2.5), bisect_left(times, start + size - 2.5)
            notes = objs[a:b]
            ticks = tuple(fine_tick(o.time - start, tp.beat_len) for o in notes)
            if any(o.kind not in (NOTE_DON, NOTE_KAT) for o in notes) or any(y - x < 20 for x, y in zip(ticks, ticks[1:])):
                out.append([])
                continue
            closing = objs[b] if b < len(objs) and times[b] <= start + size + 2.5 else None
            out[-1].append(Bar(source, tp.beat_len, tp.meter, ticks, "".join("K" if o.kind == NOTE_KAT else "D" for o in notes),
                               "" if closing is None else "K" if closing.kind == NOTE_KAT else "D"))
            if len(out[-1]) >= 2 and not out[-1][-1].ticks and not out[-1][-2].ticks:
                out[-1] = out[-1][:-2]
                out.append([])
    return [run for run in out if len(run) > 1]


# ---------------------------------------------------------------------------
# Weaving (§7)
# ---------------------------------------------------------------------------

TEMPO_REACH = 0.3                 # ln: sources from this much slower to this much faster
KEPT, SAME = 60, 2                # rhythms looked at for a measure, the best-fitting first, and bars of each
WINDOW = 16                       # measures planned at a time, so a bar's earlier uses count against it
LOST_BEAT, LOST_HALF, LOST_FAST = 3.0, 1.2, 0.3
ADDED_BEAT, ADDED_HALF, ADDED_FAST, ADDED_SILENT = 1.1, 0.5, 0.12, 1.2
SILENT = 30                       # slots from the nearest note
BUSIER, EMPTIER = 0.1, 0.3        # per note over one more than the song's own, and per note under 0.8 times
EASIER, STRONGER = 0.8, 1.2       # per local star under and over what's wanted of the measure
CALM = 0.45                       # what's wanted of the calmest measures, of the busiest ones'
TEMPO_COST = 3.0                  # per ln of tempo difference
JUMP = (5.0, 7.0, 10.0)           # to another passage: at an 8-measure line, a 4-measure line, elsewhere
CUT = 2.0                         # jumping away from a pattern that needs the next downbeat, to a measure without one
CLASH = 0.5                       # ... to one of the other colour
WHOLE = (0.0, 1.0, 1.2, 1.2, 1.0, 0.5, -0.5, -1.5)      # by a measure's whole groups
PAIRS = 0.3                       # per pair, up to 3
BROKEN = 1.0                      # per group that isn't whole
REST, CHANGE = 0.1, 0.25          # per rest between patterns and per change inside them, up to 4 of each
EIGHTHS, FREE_EIGHTHS = 0.3, 1     # per gap of 1/8 or finer, after so many in a measure
SIXTHS = 0.3                      # per whole group of 1/6, up to 4
INTEREST = 0.55                   # what a measure's tech is worth against all this
STING = 1.6                       # per ln of how much worse than its speeds a bar is for the player
TASTE = 0.4                       # random, per source map: another version is another map
AGAIN = 1.2                       # each time the same bar was used before
OFTEN, WORN = 2, 0.6              # an odd rhythm more often than this in the passage's last 8 bars costs, each time
OWN = 2.0                         # keeping the song's measure as it was


@dataclass(frozen=True, slots=True)
class _Fit:
    mask: int
    near: int                     # the mask, widened
    notes: int
    interest: float
    stars: float                  # local_stars at this tempo
    eighths: int                  # gaps of 1/8 or finer


@dataclass(slots=True)
class _AtTempo:
    """The source bars as they'd be at one tempo."""
    fits: list[_Fit | None]       # by bar; None: another meter, too far off, offbeat 1/8 or faster than they've ever played
    off: list[float]              # by bar, what its own tempo being another costs
    groups: dict[tuple[int, int, float, float], dict[_Fit, list[int]]]   # by beats and half-beats, notes, interest and stars (to a half): the bars of each rhythm


class Weaver:
    """Finds the passages that fit a song, for what a player can play."""

    def __init__(self, passages: Passages, fastest: Callable[[int], float], hardness: Callable[[tuple[int, ...], str, float], float],
                 without: str = "", check: Callable[[], None] = lambda: None, thirds: float = 0.0):
        self.bars, self.following = passages.bars, passages.following
        self.thirds = thirds      # added to a measure's interest for each 1/3 in it, up to 3 (odd snaps, §15)
        self.fastest, self.hardness = fastest, hardness
        self.check = check        # called often while weaving; raises to stop it
        self.skip = {i for i, folder in enumerate(passages.sources) if folder == without}      # the song itself
        self.worn = _worn(passages)
        self._tempos: dict[tuple[int, int, bool], _AtTempo] = {}
        self._hopes: dict[tuple, list[tuple[float, tuple[int, int, float, float]]]] = {}
        self._options: dict[tuple, dict[int, float]] = {}
        self._hard: dict[tuple[int, int], float] = {}

    def interest(self, ticks: tuple[int, ...], length: int, closes: bool) -> float:
        """How much a measure is tech: whole groups of odd rhythms, more than one kind, pairs, and rests between its patterns."""
        gaps = [b - a for a, b in zip(ticks, (*ticks[1:], length) if closes else ticks[1:])]
        found = groups(gaps)
        pairs = found.count(PAIR)
        whole = [g for g in found if g != PAIR and is_whole(g)]
        broken, kinds = len(found) - pairs - len(whole), len({round(g / 10) for g, _ in whole})
        rests = sum(g > CLUSTER * FINE for g in gaps)
        changes = sum(abs(a - b) > _SAME for a, b in zip(gaps, gaps[1:]) if a <= CLUSTER * FINE and b <= CLUSTER * FINE)
        return (self.thirds * min(3, sum(_near(g, FINE // 3) for g in gaps)) + WHOLE[min(len(whole), len(WHOLE) - 1)] + PAIRS * min(3, pairs) + 0.4 * max(0, min(3, kinds) - 1) + REST * min(4, rests) + CHANGE * min(4, changes)
                + SIXTHS * min(4, sum(_near(g, _SIXTH) for g, _ in whole)) - BROKEN * broken - 0.5 * sum(max(0, g * n / FINE - 1) for g, n in whole))

    def _playable(self, bar: Bar, beat: float) -> bool:
        run = 1
        for i in range(1, len(bar.ticks)):
            gap = bar.ticks[i] - bar.ticks[i - 1]
            same = i > 1 and abs(gap - (bar.ticks[i - 1] - bar.ticks[i - 2])) <= 6
            run = run + 1 if same else 2
            if gap <= CLUSTER * FINE and gap * beat / FINE < self.fastest(run):
                return False
        return True

    def _at_tempo(self, beat: float, meter: int, swung: bool) -> _AtTempo:
        key = round(beat), meter, swung
        if key not in self._tempos:
            out = _AtTempo([None] * len(self.bars), [0.0] * len(self.bars), defaultdict(dict))
            known: dict[tuple, _Fit | None] = {}
            main = _every(_HALF, meter)
            for i, bar in enumerate(self.bars):
                off = abs(math.log(bar.beat / beat))
                if bar.meter != meter or off > TEMPO_REACH or bar.source in self.skip:
                    continue
                rhythm = bar.ticks, bool(bar.closes)
                if rhythm not in known:
                    mask = _mask(bar.ticks)
                    known[rhythm] = (_Fit(mask, _spread(mask, 1), len(bar.ticks), self.interest(bar.ticks, meter * FINE, bool(bar.closes)),
                                          local_stars(bar.ticks, beat, meter),
                                          sum(b - a <= _FINEST_PAIR + _SAME for a, b in zip(bar.ticks, bar.ticks[1:])))
                                     if not (is_straight if swung else is_swung)(bar.ticks) and not is_offbeat(bar.ticks, meter * FINE if bar.closes else None)
                                     and self._playable(bar, beat) else None)
                if (fit := known[rhythm]) is not None:
                    out.fits[i], out.off[i] = fit, TEMPO_COST * off
                    out.groups[fit.mask & main, fit.notes, fit.interest, round(2 * fit.stars) / 2].setdefault(fit, []).append(i)
            self._tempos[key] = out
        return self._tempos[key]

    def weave(self, song: Sequence["Place | None"], goal: float, rng: random.Random) -> list[Bar | None]:
        """A bar for each measure of the song, its busiest ones at about goal local stars; None leaves it as it was (and has to where the song has None)."""
        taste = [rng.gauss(0, TASTE) for _ in range(max((b.source for b in self.bars), default=-1) + 1)]
        out: list[int] = [-1] * len(song)
        used: Counter = Counter()
        last, fresh = -1, True    # nothing to follow on from: the start, or after a measure that stays
        i = 0
        while i < len(song):
            if song[i] is None:
                last, fresh = -1, True
                i += 1
                continue
            end = i
            while end < len(song) and end < i + WINDOW and song[end] is not None:
                end += 1
            states = {last: (0.0, -1)}
            steps = []
            for t in range(i, end):
                self.check()
                states = self._step(song[t], goal, 0.0 if fresh else JUMP[0] if t % 8 == 0 else JUMP[1] if t % 4 == 0 else JUMP[2],
                                    states, used, taste)
                fresh = False
                steps.append(states)
            at = max(states, key=lambda k: states[k][0])
            last = at
            for t in range(end - 1, i - 1, -1):
                out[t] = at
                at = steps[t - i][at][1]
            used.update((self.bars[k].ticks, self.bars[k].colours) for k in out[i:end] if k >= 0)
            i = end
        return [self.bars[k] if k >= 0 else None for k in out]

    def _step(self, place: "Place", goal: float, jump: float, states: dict[int, tuple[float, int]], used: Counter,
              taste: Sequence[float]) -> dict[int, tuple[float, int]]:
        """The best way to each bar for this measure: from the bar before it in its map, or by a jump."""
        at = self._at_tempo(place.beat, place.meter, place.swung)
        want = goal * place.share
        options = dict(self._best(place, round(2 * want) / 2))
        after = {n: p for p in states if p >= 0 and (n := self.following[p]) >= 0 and at.fits[n] is not None}
        for n in after:
            if n not in options:
                options[n] = place.fit(at.fits[n]) - at.off[n]
        best: dict[str, tuple[float, int]] = {}         # by the colour the last measure wants on this downbeat
        for p, (score, _) in states.items():
            wants = self.bars[p].closes if p >= 0 else ""
            if wants not in best or score > best[wants][0]:
                best[wants] = score, p
        ways = {first: max((s - jump - (0 if not wants or wants == first else CLASH if first else CUT), p) for wants, (s, p) in best.items())
                for first in ("", "D", "K")}
        out = {}
        for n, fit in options.items():
            bar = self.bars[n]
            here = (fit + taste[bar.source] - AGAIN * used[bar.ticks, bar.colours] - self.worn[n]
                    - _unlike(at.fits[n].stars, want) + STING * self._hardness(n, place.beat))
            score, p = ways[bar.colours[0] if bar.ticks and bar.ticks[0] == 0 else ""]
            if n in after and states[after[n]][0] > score:
                score, p = states[after[n]][0], after[n]
            out[n] = score + here, p
        score, p = max([(s - jump / 2, p) for s, p in best.values()] + ([(states[-1][0], -1)] if -1 in states else []))
        out[-1] = score - OWN - _unlike(place.stars, want) + STING * place.hardness, p
        enough = max(score for score, _ in out.values()) - max(JUMP) - CUT       # what's worse can't catch up with a jump from the best
        return {n: x for n, x in out.items() if x[0] >= enough}

    def _hardness(self, n: int, beat: float) -> float:
        key = n, round(beat)
        if key not in self._hard:
            bar = self.bars[n]
            self._hard[key] = self.hardness(bar.ticks, bar.colours, beat)
        return self._hard[key]

    def _best(self, place: "Place", want: float) -> dict[int, float]:
        """The bars that fit a measure best, for about this many stars; what they're worth without those."""
        where = place.ticks, round(place.beat), place.meter, place.swung, round(place.busy, 1)
        if (where, want) not in self._options:
            at = self._at_tempo(place.beat, place.meter, place.swung)
            if where not in self._hopes:
                self._hopes[where] = sorted(((place.hope(*k[:3]), k) for k in at.groups if place.may_be(k[0])), reverse=True)
            found: list[tuple[float, float, list[int]]] = []
            least = -math.inf         # what the last of the best is worth
            for hope, k in self._hopes[where]:
                if hope <= least:
                    break             # none of the rest can be among them
                off = _unlike(k[3], want)
                if hope - off <= least:
                    continue
                found += [(s - off, s, members) for x, members in at.groups[k].items() for s in (hope - place.harm(x),)]
                if len(found) > KEPT:
                    found.sort(key=lambda x: -x[0])
                    del found[KEPT:]
                    least = found[-1][0]
            self._options[where, want] = {i: s - at.off[i] for _, s, members in found for i in heapq.nsmallest(SAME, members, key=at.off.__getitem__)}
        return self._options[where, want]


def _unlike(stars: float, want: float) -> float:
    """What it costs to be easier or harder than wanted."""
    return EASIER * (want - stars) if stars < want else STRONGER * (stars - want)


def _worn(passages: Passages) -> list[float]:
    """What each bar costs for an odd rhythm its passage has had too often already."""
    out, last = [], deque(maxlen=8)
    for bar, n in zip(passages.bars, passages.following):
        before = last.count(bar.ticks) - OFTEN
        out.append(WORN * before if before > 0 and groups(b - a for a, b in zip(bar.ticks, bar.ticks[1:])) else 0.0)
        last.append(bar.ticks)
        if n < 0:
            last.clear()
    return out


class Place:
    """A measure of the song: what a bar put there does to it."""

    def __init__(self, ticks: tuple[int, ...], beat: float, meter: int, busy: float, hardness: float, swung: bool = False):
        self.ticks, self.beat, self.meter, self.busy, self.hardness, self.swung = ticks, beat, meter, busy, hardness, swung
        self.stars = local_stars(ticks, beat, meter)
        self.share = CALM + (1 - CALM) * busy if len(ticks) > 1 else 0.0      # of the busiest measures' stars
        self.own = _mask(ticks)
        self.beats = _every(_BEAT, meter)
        self.halves = _every(_HALF, meter) & ~self.beats
        self.fast = self.own & ~(self.beats | self.halves)
        self.far = ~_spread(self.own, 3)
        slots = [round(t / _SLOT) for t in ticks]
        self.silent = sum(1 << s for s in range(meter * _BEAT) if min((abs(s - x) for x in slots), default=SILENT) >= SILENT)
        self.lively = 0.35 + 0.65 * busy

    def may_be(self, main: int) -> bool:
        """Is a bar with these beats and half-beats worth a look?"""
        return ((self.own & self.beats & ~main).bit_count() <= 1 and (self.own & self.halves & ~main).bit_count() <= 2
                and (main & ~self.own & self.beats).bit_count() <= 1)

    def fit(self, x: _Fit) -> float:
        """What the bar has to offer, less what it does to the song's notes."""
        return self.hope(x.mask & (self.beats | self.halves), x.notes, x.interest) - self.harm(x)

    def hope(self, main: int, notes: int, interest: float) -> float:
        """The fit as far as these tell it: at most this."""
        lost, added, own = self.own & ~main, main & ~self.own, len(self.ticks)
        return (INTEREST * self.lively * interest
                - LOST_BEAT * (lost & self.beats).bit_count() - LOST_HALF * (lost & self.halves).bit_count()
                - ADDED_BEAT * (added & self.beats).bit_count() - ADDED_HALF * (added & self.halves).bit_count()
                - BUSIER * max(0, notes - own - 1) - EMPTIER * max(0.0, 0.8 * own - notes))

    def harm(self, x: _Fit) -> float:
        """What else it costs: between the half-beats, and where the song is silent."""
        added = x.mask & ~self.own
        return (LOST_FAST * (self.fast & ~x.near).bit_count() + EIGHTHS * max(0, x.eighths - FREE_EIGHTHS)
                + ADDED_FAST * (added & self.far).bit_count() + ADDED_SILENT * (added & self.silent).bit_count())


def _mask(ticks: Sequence[int]) -> int:
    out = 0
    for t in ticks:
        out |= 1 << round(t / _SLOT)
    return out


def _every(step: int, meter: int) -> int:
    return sum(1 << s for s in range(0, meter * _BEAT, step))


def _spread(mask: int, by: int) -> int:
    """The mask with every bit widened."""
    for d in range(1, by + 1):
        mask |= mask << d | mask >> d
    return mask
