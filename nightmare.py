"""
Nightmare maps (docs/nightmare-maps.md): a new difficulty of a song, written from
what a player is worst at.
"""
import copy
import heapq
import math
import os
import random
import re
import zlib
from bisect import bisect_right
from collections import Counter, deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path

import snaps
from classifier import PlaystyleProfile
from osu_parser import NOTE_DON, NOTE_KAT, NOTE_ROLL, BeatmapInfo, HitObject, TimingPoint, hit_windows_for_od, parse_osu
from mapping import TICKS, Library, Measure, Rhythm, band, common, measures
from pattern_reader import NEVER_STREAM_GAP_MS, gap_snap, is_stream_link, segment_streams
from passages import FINE, Bar, Place, Weaver, fine_tick, is_tempo, plainer
from pattern_stats import EMPTY, PATTERN_SNAPS, POSITION_CAP, Breakdown, PatternStats, find_pattern_weakness, note_keys
from practice import PracticeDiff, is_made_here, is_rate_edit, pack_difficulty, rate_edit_songs, taken_versions, with_tags
from scroll import even_scroll, has_own_changes, held_lengths, kiai_flags, mapped_scroll, own_speed, scroll_lines
from speedup import sped_beatmap, sped_song, sped_text
from stars import star_rating

NIGHTMARE_TAG = "nightmare"
# How hard to make them (§2): the share of the player's last plays that had fewer stars
LEVELS = (("Like your usual maps", 0.5), ("Hard for you", 0.67), ("Nightmare", 0.8))
PLAYS = 200
NO_PLAYS = 5.0, 6.0, 7.0  # without any plays to go by

# Expected accuracy (§3)
BASE = 0.91
EXPONENTS = {Breakdown.SNAPPED: 0.67, Breakdown.POSITION: 0.65, Breakdown.SWITCH: 0.93, Breakdown.GAP: 0.39}
WINDOW_MS, WINDOW_EXPONENT = 29.0, -0.55
MAX_RATE = 0.9
LONG_STREAM, LONG_FAST_MS, LONG_FACTOR = 128, 50.0, 1.5     # very long streams at their fastest speeds
RATE_MIN_NOTES = 2000
SHRINK = 10               # added to observed and expected, so rare patterns stay near 1
BIN_MS = 5

# Writing (§6, §9)
FASTEST_MIN_NOTES = 200
FASTEST_MAX_RATE = 1 / 3
LONG_SHARE = 0.0075       # and this share of the notes in long streams: a few bursts in 100 replays aren't a speed they play
SEARCH_STEPS = 5
MAX_FORCE = 4.0
FIRST_FORCE, STARS_PER_FORCE = 1.3, 1.1      # where the search starts, and how far it steps (§9)
RISE, RISE_BPM = 1.0, (180.0, 300.0)         # stars the levels go up between these song speeds (§2)
FALL, FALL_BPM = (1.2, 0.9, 0.6), (130.0, 230.0)       # and down, by level: the hardest least
FULL_CHANGE = 6.0         # stars: below it both get smaller with the level, so a beginner isn't asked for 0 stars
# How fast to test their speed (§14): shares of the fastest they've really played long streams at
TESTS = (("Fast for you", 0.8), ("Near your limit", 0.9), ("Your limit", 1.0))
NO_LIMIT = (("A bit faster", 0.8), ("Faster", 0.9), ("Faster still", 1.0))        # the same for someone who hasn't played long streams
TOP_SPEED, SPEED_STEP = 1.5, 0.05          # the other kinds' song speed goes to their limit, or this if that's more (§14)
COPY = 0.05               # with less of its notes changed, a map is only a copy of its backbone (§11)
FASTER = 1.05             # at least this much faster than the song, and than the test before
TEST_STREAMS, TEST_FASTEST = 0.1, 0.2      # share of the notes in streams; a map's speed is that of its fastest fifth of those
SCROLL, SCROLL_BPM = (1.15, 1.05), (160.0, 260.0)       # tech's scroll speed, on a slider multiplier of 1.4, between these speeds (§10)
CLOSE_ENOUGH = 0.15       # stars
TRIES = 2                 # random draws searched while none is within OFF of the stars wanted
OFF = 0.2                 # stars; this far over, an easier backbone is tried
GOAL, GOAL_FORCE = 0.5, 0.25      # tech's busiest measures aim for (GOAL + GOAL_FORCE × force) × the stars wanted (§7)
SWUNG = 0.25              # swung 1/4s for each straight one: from here the song is swung
SECTION = 4               # measures
MAX_OPTIONS = 1200        # rhythms looked at for a measure
MAX_COLOURINGS = 120      # of a rhythm, the most common first
MAX_RUN = 4               # notes of one colour in a row; more are rare (§5)
RECENT, AGAIN = 16, 1.5    # measures looked back on; against each time the same colours were in them
SHORTLIST = 40            # the best few rhythms or colourings, one of which is drawn
MIN_SPAN = 0.8            # a backbone covers this much of the song's longest difficulty
# What mappers do when they write a harder version of a map (§5): −ln(odds) of adding a note there, and of dropping one
ADD_BEAT, ADD_HALF, ADD_JOINED, ADD_ALONE, ADD_FINE = 0.7, 0.8, 1.1, 2.7, 0.6
DROP_HALF, DROP_FAST = 3.1, 1.6
SILENCE, ADD_SILENT = 72, 1.6      # ticks from the nearest note; what each note there costs, at every level


@dataclass(frozen=True)
class Kind:
    name: str
    text: str
    fine: float = 0.0         # against notes between the 1/4s that the backbone doesn't have
    link: float = 0.0         # against a stream running on into the next measure


KINDS = {
    "speed": Kind("Speed", "the song as it is, sped up to test how fast you can go"),
    "stamina": Kind("Stamina", "long streams with few rests", 2.5, -2.5),
    "tech": Kind("Tech", "odd rhythms on a 1/4 body, from real tech maps"),
    "gaps": Kind("Gaps", "short patterns with a gap between them", 2.0, 4.0),
    "everything": Kind("Everything", "each section of the song is stamina, tech or gaps"),
    "snaps": Kind("Odd snaps", "tech with odd snaps set in: 1/12, 1/16, 3/16, 1/5…"),
}
_MIXED = ("stamina", "tech", "gaps")


@dataclass(frozen=True)
class ChartNote:
    """A note of a map without a play: what pattern_stats' keys need of a NoteRecord."""
    time_ms: int
    color: str
    gap_snap: int | None = None
    in_stream: bool = False
    stream_id: int | None = None
    stream_position: int = 0
    press: None = None


def chart_notes(bm: BeatmapInfo) -> list[ChartNote]:
    """The map's notes with their streams and snappings, as read_patterns gives them for a NoMod play."""
    objs = [o for o in bm.hit_objects if o.kind in (NOTE_DON, NOTE_KAT)]
    beats = [(tp.beat_len if (tp := bm.timing_point_at(o.time)) is not None else 500.0) for o in objs]
    gaps = [b.time - a.time for a, b in zip(objs, objs[1:])]
    where = {i: (sid, pos) for sid, stream in
             enumerate(segment_streams([is_stream_link(g, g, b) for g, b in zip(gaps, beats)]))
             for pos, i in enumerate(stream)}
    return [ChartNote(o.time, o.kind, gap_snap(gaps[i - 1], beats[i - 1]) if i else None, i in where,
                      *where.get(i, (None, 0))) for i, o in enumerate(objs)]


class Weakness:
    """A player's stored data as a difficulty model (§3)."""

    def __init__(self, profile: PlaystyleProfile, stats: PatternStats, peers: Mapping[str, PatternStats] = {}):
        self.curve, self.stats, self.peers = profile.non300_curve, stats, peers
        snaps = [c for (b, _), c in stats.cells.items() if b == Breakdown.SNAP]
        bad = sum(c.observed for c in snaps)
        self.miss_share = sum(c.misses for c in snaps) / bad if bad else 0.3
        self._rates: dict[int, float] = {}
        self._ratios: dict[tuple[Breakdown, str], float] = {}
        self._fastest: dict[int, float] = {}
        self._stings: dict[tuple, float] = {}

    def rate(self, gap_ms: float) -> float:
        """Their non-300 rate at a real gap."""
        b = int(gap_ms // BIN_MS) * BIN_MS
        if b not in self._rates:
            n = bad = 0
            for step in range(100):
                for x in {b - step * BIN_MS, b + step * BIN_MS}:
                    got = self.curve.get(x, (0, 0))
                    n, bad = n + got[0], bad + got[1]
                if n >= RATE_MIN_NOTES:
                    break
            self._rates[b] = bad / n if n else 0.05
        return self._rates[b]

    def ratio(self, breakdown: Breakdown, key: str) -> float:
        k = breakdown, key
        if k not in self._ratios:
            c = self.stats.cells.get(k)
            self._ratios[k] = (c.observed + SHRINK) / (c.expected + SHRINK) if c is not None else 1.0
        return self._ratios[k]

    def expected(self, notes: Sequence[ChartNote], od: float) -> list[float]:
        """Each note's chance of not being a 300 (the first has no gap and isn't in it)."""
        scale = BASE * (hit_windows_for_od(od)[0] / WINDOW_MS) ** WINDOW_EXPONENT
        out = []
        for i in range(1, len(notes)):
            gap = notes[i].time_ms - notes[i - 1].time_ms
            p = scale * self.rate(gap)
            if notes[i].stream_position >= LONG_STREAM and gap < LONG_FAST_MS:
                p *= LONG_FACTOR
            for breakdown, key in dict(note_keys(notes, i, 1.0)).items():   # a gap's key comes after the pattern's
                if breakdown in EXPONENTS:
                    p *= self.ratio(breakdown, key) ** EXPONENTS[breakdown]
            out.append(min(MAX_RATE, p))
        return out

    def sting(self, ticks: Sequence[int], colours: str, beat: float) -> float:
        """How much worse than its speeds alone a measure is for them, for its patterns and changes: ln (ticks in FINE per beat)."""
        key = ticks, colours, round(beat)
        if key not in self._stings:
            times = [round(t * beat / FINE) for t in ticks]
            links = [is_stream_link(b - a, b - a, beat) for a, b in zip(times, times[1:])]
            where = {i: (sid, pos) for sid, stream in enumerate(segment_streams(links)) for pos, i in enumerate(stream)}
            notes = [ChartNote(t, NOTE_KAT if c == "K" else NOTE_DON, gap_snap(t - times[i - 1], beat) if i else None, i in where,
                               *where.get(i, (None, 0))) for i, (t, c) in enumerate(zip(times, colours))]
            total = plain = 0.0
            for i in range(1, len(notes)):
                p = rate = self.rate(times[i] - times[i - 1])
                for breakdown, k in dict(note_keys(notes, i, 1.0)).items():
                    if breakdown in EXPONENTS and breakdown != Breakdown.POSITION:
                        p *= self.ratio(breakdown, k) ** EXPONENTS[breakdown]
                total, plain = total + p, plain + rate
            self._stings[key] = math.log(total / plain) if plain else 0.0
        return self._stings[key]

    def accuracy(self, notes: Sequence[ChartNote], od: float) -> float:
        p = self.expected(notes, od)
        return 1.0 - (sum(p) / len(p) if p else 0.0) * (self.miss_share + (1 - self.miss_share) / 2)

    def fastest(self, n: int) -> float:
        """The smallest real gap they've really played a run of n notes at (§6); a long stream's counts for shorter runs too."""
        pos = min(max(n - 1, 1), POSITION_CAP)
        if pos not in self._fastest:
            speeds = self.stats.speeds.get((Breakdown.POSITION, f"{pos}+" if pos == POSITION_CAP else str(pos)), {})
            played = {b: v for b, v in speeds.items() if 0 < b < NEVER_STREAM_GAP_MS}
            least = max(FASTEST_MIN_NOTES, LONG_SHARE * sum(n for n, _ in played.values()) if pos == POSITION_CAP else 0)
            best = NEVER_STREAM_GAP_MS
            # From the speed they play most: with few replays there are holes between the speeds of their songs
            for b in range(max(played, key=lambda b: played[b][0], default=0), 0, -BIN_MS):
                notes, bad = played.get(b, (0, 0))
                if notes < least or bad > FASTEST_MAX_RATE * notes:
                    break
                best = b
            self._fastest[pos] = min(float(best), self.fastest(POSITION_CAP + 1)) if pos < POSITION_CAP else float(best)
        return self._fastest[pos]

    @property
    def limit(self) -> float:
        """The smallest real gap they've really played long streams at, in the middle of its bin."""
        return self.fastest(POSITION_CAP + 1) + BIN_MS / 2

    @property
    def plays_streams(self) -> bool:
        """Whether they've played enough long streams to tell their limit."""
        return self.fastest(POSITION_CAP + 1) < NEVER_STREAM_GAP_MS

    @cached_property
    def weak_keys(self) -> set[tuple[Breakdown, str]]:
        """The patterns and gaps flagged as their weak spots (playstyle-detection.md §8.1), at any snapping."""
        return {(f.breakdown, f.key) for snap in (None, *PATTERN_SNAPS)
                for f in find_pattern_weakness(self.stats, self.peers, snap)
                if f.breakdown in (Breakdown.COLOUR, Breakdown.GAP)}

    def spots(self, notes: Sequence[ChartNote]) -> Counter[str]:
        """How often each of their weak patterns and gaps comes up."""
        return Counter(k for i in range(1, len(notes)) for b, k in note_keys(notes, i, 1.0)
                       if b in (Breakdown.COLOUR, Breakdown.GAP) and (b, k) in self.weak_keys)


# ---------------------------------------------------------------------------
# Choosing measures (§6)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Shape:
    """A rhythm of the library as bits (a bit is 2 ticks), to compare with a backbone's quickly."""
    rhythm: Rhythm
    natural: float            # how common it is around this tempo
    bits: int
    near: int                 # everything less than a 1/4 from a note


@dataclass(frozen=True)
class _Option:
    """A rhythm that could replace a backbone measure."""
    rhythm: Rhythm
    natural: float            # how common it is, less what it puts where the song is silent
    cost: float               # of what it changes in the backbone
    fine: int                 # notes it adds between the 1/4s
    hardness: float           # ln of the chance of a non-300 per note
    wants: dict[str, float]   # what each kind of map wants of it
    opens: bool               # starts with a stream's notes
    closes: bool              # ends in one


def _bits(ticks: Sequence[int]) -> int:
    return sum(1 << t // 2 for t in ticks)


def _quick(step: int, beat: float) -> bool:
    """Is a gap of this many ticks part of a stream?"""
    return step <= 16 and step * beat / TICKS <= NEVER_STREAM_GAP_MS


def _runs(ticks: Sequence[int], beat: float) -> list[tuple[int, int, int]]:
    """The measure's stream patterns: (notes, ticks between them, index of the first). One snapping each."""
    out, start = [], 0
    for i in range(1, len(ticks) + 1):
        step = ticks[i] - ticks[i - 1] if i < len(ticks) else 0
        prev = ticks[i - 1] - ticks[i - 2] if i - start > 1 else step
        if i == len(ticks) or step != prev or not _quick(step, beat):
            if i - start > 1:
                out.append((i - start, ticks[start + 1] - ticks[start], start))
                start = i - 1 if _quick(step, beat) else i
            else:
                start = i
    return out


class _Writer:
    """Finds measures mappers have written that fit a backbone's and hold this player's weak spots."""

    def __init__(self, weak: Weakness, library: Library):
        self.weak, self.library = weak, library
        self._near: dict[tuple[int, int], dict[int, list[_Shape]]] = {}
        self._options: dict[tuple, list[_Option]] = {}
        self._stats: dict[tuple, tuple] = {}
        self._colours: dict[tuple, list[tuple[str, float, float, float]]] = {}

    def _groups(self, m: Measure) -> dict[int, list[_Shape]]:
        """The rhythms used around this tempo, by which beats and half-beats have a note (as bits)."""
        key = m.meter, band(m.beat)
        if key not in self._near:
            groups: dict[int, list] = {}
            for r, n in self.library.near(m.meter, m.beat):
                bits = _bits(r.ticks)
                near = bits
                for d in range(1, 6):
                    near |= bits << d | bits >> d
                groups.setdefault(_half_bits(r.ticks), []).append(_Shape(r, 0.8 * math.log(n + 0.5), bits, near))
            self._near[key] = groups
        return self._near[key]

    def options(self, m: Measure) -> list[_Option]:
        """The rhythms that could take this measure's place, the backbone's own among them."""
        key = m.ticks, m.meter, round(m.beat)
        if key not in self._options:
            self._options[key] = self._find(m)
        return self._options[key]

    def _find(self, m: Measure) -> list[_Option]:
        own, beats = _half_bits(m.ticks), sum(1 << i for i in range(0, 2 * m.meter + 1, 2))
        have = _bits(m.ticks)
        halves = sum(1 << i for i in range(0, m.length // 2 + 1, 12))
        fourths = halves << 6
        joined = (have << 6 | have >> 6) & fourths
        silent = sum(1 << t // 2 for t in range(0, m.length, 2) if min(abs(t - x) for x in m.ticks) >= SILENCE)
        found = []
        for half_bits, shapes in self._groups(m).items():
            lost, new = own & ~half_bits, half_bits & ~own
            if lost & beats or lost.bit_count() > 1 or (new & 1) or new >> (2 * m.meter):
                continue           # main beats stay, and the downbeats are as they were: others' measures join there
            base = DROP_HALF * lost.bit_count() + ADD_BEAT * (new & beats).bit_count() + ADD_HALF * (new & ~beats).bit_count()
            for x in shapes:
                added = x.bits & ~have & ~halves
                cost = (base + ADD_JOINED * (added & joined).bit_count() + ADD_ALONE * (added & fourths & ~joined).bit_count()
                        + DROP_FAST * (have & ~halves & ~x.near).bit_count())
                fine = (added & ~fourths).bit_count()
                fixed = x.natural - ADD_SILENT * (x.bits & silent).bit_count()
                found.append((fixed - cost - ADD_FINE * fine, fixed, cost, fine, x))
        found = heapq.nlargest(MAX_OPTIONS, found, key=lambda f: f[0])
        out = [_Option(x.rhythm, fixed, cost, fine, *about[1:]) for _, fixed, cost, fine, x in found
               if (about := self._about(x.rhythm.ticks, m.beat))[0]]
        if not any(o.rhythm.ticks == m.ticks for o in out):
            out.append(_Option(Rhythm(m.ticks, {}, ""), 0.0, 0.0, 0, *self._about(m.ticks, m.beat)[1:]))
        return out

    def _about(self, ticks: tuple[int, ...], beat: float) -> tuple[bool, float, dict[str, float], bool, bool]:
        """(has this player ever played it, then _Option's fields from hardness on)"""
        key = ticks, round(beat)
        if key in self._stats:
            return self._stats[key]
        ms = beat / TICKS
        runs = _runs(ticks, beat)
        last = len(ticks) - 1
        possible = all(step * ms >= self.weak.fastest(POSITION_CAP + 1 if i == 0 and i + n - 1 == last else n)
                       for n, step, i in runs)
        bad, pos = 0.0, 0
        for a, b in zip(ticks, ticks[1:]):
            pos = pos + 1 if _quick(b - a, beat) else 0
            place = f"{POSITION_CAP}+" if pos >= POSITION_CAP else str(pos)
            bad += self.weak.rate((b - a) * ms) * (self.weak.ratio(Breakdown.POSITION, place) ** EXPONENTS[Breakdown.POSITION] if pos else 1)
        steps = [b - a for a, b in zip(ticks, ticks[1:])]
        quick = [_quick(s, beat) for s in steps]
        changes = sum(x != y and p and q for x, y, p, q in zip(steps, steps[1:], quick, quick[1:]))
        gaps = sum(p and not q and s * ms <= 2.5 * NEVER_STREAM_GAP_MS for p, q, s in zip(quick, quick[1:], steps[1:]))
        longest = max((n for n, _, _ in runs), default=0)
        wants = {
            "stamina": 5.0 * (sum(s for s, q in zip(steps, quick) if q) / (ticks[-1] - ticks[0])) ** 2 - 1.5 * changes,
            "gaps": 1.6 * min(4, gaps) - 0.5 * max(0, longest - 5),
        }
        self._stats[key] = possible, math.log(bad / len(ticks) + 0.005), wants, quick[0], quick[-1]
        return self._stats[key]

    def colourings(self, r: Rhythm, m: Measure) -> list[tuple[str, float, float, float]]:
        """The rhythm's colourings around this tempo: (colours, how common, ln of how weak the player is at it, its gaps' part of that)."""
        key = r.ticks, round(m.beat)
        if key not in self._colours:
            mid = band(m.beat)
            weights = {mid + d: 1 / (1 + abs(d)) for d in range(-4, 5)}
            found = sorted(((c, n) for c, songs in r.colourings if (n := common(songs, weights))), key=lambda x: -x[1])[:MAX_COLOURINGS]
            ms = m.beat / TICKS
            times = [round(t * ms) for t in r.ticks]
            snaps = [None] + [gap_snap(b - a, m.beat) for a, b in zip(times, times[1:])]
            quick = [False] + [_quick(b - a, m.beat) for a, b in zip(r.ticks, r.ticks[1:])] + [False]
            where, sid, pos = [], 0, 0
            for i in range(len(times)):
                pos = pos + 1 if quick[i] else 0
                sid += not quick[i]
                where.append((quick[i] or quick[i + 1], sid, pos))
            out = []
            for colours, n in found:
                notes = [ChartNote(t, NOTE_KAT if c == "K" else NOTE_DON, s, *w) for t, c, s, w in zip(times, colours, snaps, where)]
                found_keys = Counter(k for i in range(1, len(notes)) for k in dict(note_keys(notes, i, 1.0)).items()
                                     if k[0] in (Breakdown.SNAPPED, Breakdown.GAP))
                # A pattern again in the same measure adds less, or the map would be that pattern over and over
                worth = {k: math.log(self.weak.ratio(*k)) * EXPONENTS[k[0]] * (1 + 0.3 * math.log(x)) for k, x in found_keys.items()}
                bad = sum(worth.values())
                gap_bad = sum(x for (b, k), x in worth.items() if EMPTY in k)
                out.append((colours, n, bad, gap_bad))
            self._colours[key] = out
        return self._colours[key]


def _half_bits(ticks: Sequence[int]) -> int:
    return sum(1 << t // 24 for t in ticks if t % 24 == 0)


def _score(o: _Option, kind: str, calm: float, force: float) -> float:
    """How likely this rhythm is picked, as a log."""
    k = KINDS[kind]
    return (o.natural + o.wants[kind] - o.cost * (1 + calm) * max(0.3, 1.2 - 0.3 * force)
            - o.fine * k.fine + (2.0 * force - 0.5) * o.hardness)


# ---------------------------------------------------------------------------
# The map
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Backbone:
    path: Path
    beatmap: BeatmapInfo          # its notes, as taiko
    taiko: bool
    slider_multiplier: float
    stars: float
    rate: float = 1.0             # how much faster than the file in path it is
    kiai: tuple[bool, ...] = ()   # of each of its timing points

    def sped(self, rate: float) -> "Backbone":
        bm = sped_beatmap(self.beatmap, rate)
        return replace(self, beatmap=bm, stars=star_rating(bm, self.slider_multiplier), rate=rate)

    @property
    def raw(self) -> str:
        """The .osu text of it."""
        text = self.path.read_bytes().decode("utf-8", "surrogateescape")
        return text if self.rate == 1 else sped_text(text, self.rate)


@dataclass(frozen=True)
class NightmareMap:
    backbone: Backbone
    kind: str
    number: int                   # 1, or which other version of the same map this is
    beatmap: BeatmapInfo
    stars: float
    drills: tuple[tuple[str, int, int], ...]     # the weak spots it adds most of: (key, how many, how many in the backbone)

    @property
    def name(self) -> str:
        """The difficulty name, with its stars (it can't always reach those wanted)."""
        again = f" ({self.number})" if self.number > 1 else ""
        bpm = f" ({main_bpm(self.backbone):.0f} BPM)" if self.backbone.rate != 1 else ""
        if self.kind == "speed":
            return f"Nightmare Speed {self.backbone.rate:.2f}x{bpm} [{self.backbone.beatmap.version}]".replace("[", "").replace("]", "")
        return f"Nightmare {KINDS[self.kind].name} {self.stars:.1f}{bpm}{again}"

    @cached_property
    def notes(self) -> list[ChartNote]:
        return chart_notes(self.beatmap)

    @cached_property
    def is_copy(self) -> bool:
        """Whether hardly anything in it differs from its backbone."""
        now, was = ({(o.time, o.kind) for o in bm.hit_objects} for bm in (self.beatmap, self.backbone.beatmap))
        return len(now ^ was) < COPY * len(now | was)

    @cached_property
    def longest_stream(self) -> int:
        return max(Counter(n.stream_id for n in self.notes if n.in_stream).values(), default=0)

    @cached_property
    def snap_mix(self) -> tuple[float, list[tuple[str, float]], float]:
        """Odd snaps (§15): the share of gaps in patterns that are odd snaps, of each, and of 1/3."""
        return snaps.mix(self.beatmap)

    @cached_property
    def stream_speeds(self) -> list[tuple[int, float, float]]:
        """(snapping, real gap, share of the stream notes), the most common first."""
        gaps: dict[int, list[int]] = {}
        for a, b in zip(self.notes, self.notes[1:]):
            if b.in_stream and b.stream_position and b.gap_snap:
                gaps.setdefault(b.gap_snap, []).append(b.time_ms - a.time_ms)
        total = sum(map(len, gaps.values()))
        return sorted(((s, sum(g) / len(g), len(g) / total) for s, g in gaps.items()), key=lambda x: -x[2])


def _as_taiko(bm: BeatmapInfo) -> BeatmapInfo:
    """Another mode's map as taiko notes: each object's start, and the end of a slider (§4)."""
    kinds = {}
    for o in bm.hit_objects:
        if o.kind in (NOTE_DON, NOTE_KAT):
            kinds.setdefault(o.time, o.kind)
        elif o.kind == NOTE_ROLL:
            kinds.setdefault(o.time, NOTE_DON)
            kinds.setdefault(o.end_time, NOTE_DON)
    return replace(bm, hit_objects=[HitObject(t, k, False, t) for t, k in sorted(kinds.items())],
                   timing_points=[tp for tp in bm.timing_points if tp.uninherited])


_MODE = re.compile(r"^Mode\s*:\s*(\d)", re.MULTILINE)
_SLIDER_MULTIPLIER = re.compile(r"^SliderMultiplier\s*:\s*([\d.]+)", re.MULTILINE)
PLAIN_MULTIPLIER = 1.4            # what a map made from another mode gets (§10)


def _slider_multiplier(text: str) -> float:
    return float(m[1]) if (m := _SLIDER_MULTIPLIER.search(text)) else PLAIN_MULTIPLIER


def usual_stars(replays: Iterable[dict], progress: Callable[[int, int], None] = lambda done, total: None) -> list[float]:
    """
    The star ratings of a player's last PLAYS plays at the speed they were played, the lowest first. Without those on
    rate edits and difficulties made here: playing nightmare maps mustn't make the next ones harder.
    """
    plays = []
    for r in sorted((r for r in replays if r.get("osu_path")), key=lambda r: r.get("date", ""), reverse=True):
        mods = r.get("mods", "")
        plays.append((r["osu_path"], 1.5 if "DT" in mods or "NC" in mods else 0.75 if "HT" in mods else 1.0))
    known: dict[tuple[str, float], float] = {}
    out: list[float] = []
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) - 2)) as pool:
        done = 0
        while len(out) < PLAYS and done < len(plays):          # those rated 0 don't count: rate more until there are enough
            progress(len(out), PLAYS)
            batch = plays[done:done + PLAYS - len(out)]
            new = list(dict.fromkeys(k for k in batch if k not in known))
            known.update(zip(new, pool.map(_rated, new, chunksize=4)))
            out += [known[k] for k in batch if known[k]]
            done += len(batch)
    return sorted(out)


def _rated(play: tuple[str, float]) -> float:
    """The stars of one play's map at its speed; 0 for maps that don't count, are gone or are damaged."""
    path, rate = play
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        return (0.0 if is_made_here(text) or is_rate_edit(text) else
                star_rating(parse_osu(Path(path)), _slider_multiplier(text), rate))
    except (OSError, ValueError, IndexError, ZeroDivisionError, OverflowError):
        return 0.0


def star_levels(stars: Sequence[float]) -> list[float]:
    """The stars each of LEVELS aims for."""
    return [round(stars[int(share * len(stars))], 1) for _, share in LEVELS] if stars else list(NO_PLAYS)


def main_bpm(backbone: Backbone) -> float:
    """The speed most of the map is at."""
    bm = backbone.beatmap
    time: Counter = Counter()
    for a, b in zip(bm.hit_objects, bm.hit_objects[1:]):
        tp = bm.timing_point_at(a.time)
        if tp is not None and is_tempo(tp, backbone.rate):
            time[round(60000 / tp.beat_len, 1)] += min(2000, b.time - a.time)       # a long break isn't much of the map
    return max(time, key=time.__getitem__, default=0.0)


def tech_sv(backbone: Backbone) -> float:
    """Tech's main scroll speed on a slider multiplier of 1.4: a bit lower for a fast song (§10)."""
    (slow, fast), (low, high) = SCROLL, SCROLL_BPM
    return round(slow + (fast - slow) * max(0.0, min(1.0, (main_bpm(backbone) - low) / (high - low))), 2)


def scroll_speeds(backbone: Backbone, kind: str, objs: Sequence[HitObject], plan: Sequence[Measure], seed: int) -> list[TimingPoint]:
    """The map's timing points: the backbone's speed changes kept out of patterns, or a mapper's made (§10, §16)."""
    bm = backbone.beatmap
    bpm = main_bpm(backbone)
    if not backbone.taiko or not bpm:
        return bm.timing_points
    beat, scale = 60000 / bpm, PLAIN_MULTIPLIER / backbone.slider_multiplier
    if kind in ("tech", "snaps"):
        sv = tech_sv(backbone)
    elif has_own_changes(bm.timing_points, bm.hit_objects):
        return even_scroll(bm.timing_points, objs)
    else:
        sv = own_speed(bm.timing_points, bm.hit_objects)[0] * beat / scale
    bars = [(m.start, m.start + m.meter * m.beat) for m in plan]
    return mapped_scroll(bm.timing_points, backbone.kiai, objs, bars, sv, beat, scale, random.Random(seed))


def stream_gap(notes: Sequence[ChartNote]) -> float | None:
    """The gap in a map's faster streams (§14), None when it hardly has any."""
    gaps = sorted(b.time_ms - a.time_ms for a, b in zip(notes, notes[1:]) if b.in_stream and b.stream_position)
    return gaps[int(len(gaps) * TEST_FASTEST)] if gaps and len(gaps) >= TEST_STREAMS * len(notes) else None


def test_rates(gap_ms: float, weak: Weakness) -> list[float]:
    """How much to speed up a map with streams at this gap for each of the TESTS."""
    rates = [1.0]
    for _, share in TESTS:
        rates.append(round(max(gap_ms * share / weak.limit, FASTER * rates[-1]), 2))
    return rates[1:]


def top_rate(gap_ms: float, weak: Weakness) -> float:
    """How far a song with 1/4s of this length can be sped up for the other kinds."""
    return max(TOP_SPEED, math.floor(gap_ms / weak.limit / SPEED_STEP) * SPEED_STEP)


def speed_tests(options: Sequence[Backbone], weak: Weakness, stars: Sequence[float]) -> tuple[list[list[NightmareMap]], int]:
    """
    The difficulties with streams, the hardest first, each at the speed of every test; and which to start with: the
    hardest whose slowest test isn't over the player's highest level (stars, before song_levels) at that speed.
    """
    found = []
    for b in sorted(options, key=lambda b: -b.stars):
        if gap := stream_gap(chart_notes(b.beatmap)):
            sped = [b.sped(rate) for rate in test_rates(gap, weak)]
            found.append([NightmareMap(x, "speed", 1, x.beatmap, x.stars, ()) for x in sped])
    fits = (i for i, tests in enumerate(found) if tests[0].stars <= song_levels(stars, main_bpm(tests[0].backbone))[-1])
    return found, next(fits, max(0, len(found) - 1))


def song_levels(stars: Sequence[float], bpm: float) -> list[float]:
    """The star levels for a song of this speed: higher for a fast one, lower for a slow one."""
    share = lambda low, high: max(0.0, min(1.0, (bpm - low) / (high - low)))
    return [round(s + min(1.0, s / FULL_CHANGE) * (RISE * share(*RISE_BPM) - fall * (1 - share(*FALL_BPM))), 1) for s, fall in zip(stars, FALL)]


def backbones(folder: Path) -> list[Backbone]:
    """The song's usable difficulties (§4), the most notes first; only the best mode there is."""
    maps: list[tuple[Path, str, BeatmapInfo, int, bool]] = []
    for path in sorted(folder.glob("*.osu")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if is_made_here(text):
            continue
        mode = int(m[1]) if (m := _MODE.search(text)) else 0
        try:
            bm = parse_osu(path)
        except (ValueError, IndexError, ZeroDivisionError):     # a damaged difficulty: use the others
            continue
        maps.append((path, text, bm if mode == 1 else _as_taiko(bm), mode, is_rate_edit(text)))
    other_speed = rate_edit_songs([(bm, edit) for _, _, bm, _, edit in maps])
    found: list[tuple[int, Backbone]] = []
    for path, text, bm, mode, edit in maps:
        if edit or bm.audio_file in other_speed:
            continue
        if len(chart_notes(bm)) > 2 and any(m.ticks for m in measures(bm)):
            multiplier = _slider_multiplier(text) if mode == 1 else PLAIN_MULTIPLIER
            found.append((mode, Backbone(path, bm, mode == 1, multiplier, star_rating(bm, multiplier), kiai=tuple(kiai_flags(text)))))
    if not found:
        return []
    span = lambda b: b.beatmap.hit_objects[-1].time - b.beatmap.hit_objects[0].time
    longest = max(span(b) for _, b in found)
    found = [(mode, b) for mode, b in found if span(b) >= MIN_SPAN * longest]       # not one that's a part of the song
    best = next(m for m in (1, 0, 3, 2) if any(mode == m for mode, _ in found))
    return sorted((b for mode, b in found if mode == best), key=lambda b: (-len(b.beatmap.hit_objects), b.stars))


class Mapper:
    """Writes nightmare maps of one song for one player."""

    def __init__(self, options: Sequence[Backbone], weak: Weakness, library: Library, check: Callable[[], None] = lambda: None):
        self.options, self.weak, self.writer = options, weak, _Writer(weak, library)
        self.check = check        # called often while writing; raises to stop it
        self.weaver = Weaver(library.tech, weak.fastest, weak.sting, without=options[0].path.parent.name, check=check)
        self.snaps_weaver = Weaver(library.tech, weak.fastest, weak.sting, without=options[0].path.parent.name, check=check,
                                   thirds=snaps.THIRDS_INTEREST)        # odd snaps' tech has more 1/3 (§15)
        self._woven: dict[tuple, list[Bar | None]] = {}
        self.taken = taken_versions(options[0].path.parent)        # names the song has; add one when it's saved

    def at(self, rate: float) -> "Mapper":
        """The same for the song at another speed."""
        other = copy.copy(self)
        other.options, other._woven = [b.sped(rate) for b in self.options], {}
        return other

    def make(self, kind: str, stars: float) -> NightmareMap:
        """The map of a kind with about this many stars (§9); another version when the song already has that one."""
        number = 1
        while (m := self._on_best_backbone(kind, stars, number)).name in self.taken:
            number += 1
        return m

    def _on_best_backbone(self, kind: str, stars: float, number: int) -> NightmareMap:
        easiest = min(self.options, key=lambda b: b.stars)
        fits = [b for b in self.options if b.stars <= stars] or [easiest]
        for b in fits:
            m = self.write(b, kind, stars, number)
            if m.stars <= stars + OFF:
                break
        return m

    def write(self, backbone: Backbone, kind: str, stars: float, number: int = 1) -> NightmareMap:
        """The nightmare map of a backbone, as close to the stars wanted as it gets."""
        bm = backbone.beatmap
        plan = measures(bm, backbone.rate)

        def attempt(seed: int, force: float) -> tuple[float, BeatmapInfo]:
            self.check()
            objs = self._rewrite(backbone, plan, kind, force, stars, seed)
            made = replace(bm, hit_objects=objs, timing_points=scroll_speeds(backbone, kind, objs, plan, seed))
            return star_rating(made, backbone.slider_multiplier), made

        off = lambda got: abs(got[0] - stars)
        best = None
        for draw in range(TRIES):
            seed = zlib.crc32(f"{bm.artist}|{bm.title}|{bm.version}|{kind}|{stars}|{number}|{draw}".encode())
            lo, hi = None, None                # (force, stars) known to be too easy, too hard
            force = FIRST_FORCE
            for _ in range(SEARCH_STEPS):
                got = attempt(seed, force)
                best = min(best or got, got, key=off)
                if off(got) < CLOSE_ENOUGH or (force == MAX_FORCE and got[0] < stars) or (force == 0 and got[0] > stars):
                    break
                if got[0] < stars:
                    lo = force, got[0]
                else:
                    hi = force, got[0]
                if hi is None or lo is None:
                    force = max(0.0, min(MAX_FORCE, force + 1.3 * (stars - got[0]) / STARS_PER_FORCE))
                else:                          # where a line between them crosses, but not right beside either
                    share = (stars - lo[1]) / (hi[1] - lo[1])
                    force = lo[0] + min(0.85, max(0.15, share)) * (hi[0] - lo[0])
            if off(best) <= OFF:
                break
        got, made = best
        notes = chart_notes(made)
        return NightmareMap(backbone, kind, number, made, got, self._drills(notes, chart_notes(bm)))

    def _drills(self, notes: Sequence[ChartNote], before: Sequence[ChartNote]) -> tuple[tuple[str, int, int], ...]:
        """The weak spots the map has the most more of, for its length (§11)."""
        now, then = self.weak.spots(notes), self.weak.spots(before)
        scale = len(notes) / len(before)
        more = sorted(((n - then[k] * scale, k) for k, n in now.items() if n >= 1.5 * max(1, then[k] * scale)), reverse=True)
        return tuple((k, now[k], then[k]) for _, k in more[:3])

    def _weave(self, backbone: Backbone, plan: list[Measure], busy: list[float], goal: float, seed: int, weaver: Weaver) -> list[Bar | None]:
        """Tech for every measure of the backbone (§7)."""
        key = backbone.path, goal, seed, weaver.thirds
        if key not in self._woven:
            objs, song = backbone.beatmap.hit_objects, []
            swung = _swings(backbone)
            for m, b in zip(plan, busy):
                if m.ticks is None and (m.held or not swung):       # swung notes are off measures()' grid
                    song.append(None)
                    continue
                notes = objs[m.first:m.last]
                ticks = tuple(fine_tick(o.time - m.start, m.beat) for o in notes)
                colours = "".join("K" if o.kind == NOTE_KAT else "D" for o in notes)
                song.append(Place(ticks, m.beat, m.meter, b, self.weak.sting(ticks, colours, m.beat), swung))
            self._woven[key] = weaver.weave(song, goal, random.Random(seed))
        return self._woven[key]

    def _rewrite(self, backbone: Backbone, plan: list[Measure], kind: str, force: float, stars: float, seed: int,
                 weaver: Weaver | None = None) -> list[HitObject]:
        """The backbone's objects with its measures rewritten (§6, §7). force: 0 mildest … MAX_FORCE hardest."""
        objs = backbone.beatmap.hit_objects
        rng = random.Random(seed)
        busy = _busy(plan)
        if kind == "snaps":
            tech = self._rewrite(backbone, plan, "tech", force, stars, seed, self.snaps_weaver)
            return snaps.rewrite(tech, _tempo_at(backbone), self.weak.fastest, rng)
        woven = (self._weave(backbone, plan, busy, (GOAL + GOAL_FORCE * force) * stars, seed, weaver or self.weaver)
                 if kind in ("tech", "everything") else [])
        out, kept = [], 0
        written: dict[int, tuple[Rhythm, str]] = {}
        joint = ""                # the colour the last written measure gave the next downbeat
        recent: deque[str] = deque(maxlen=RECENT)
        streaming = False         # and whether a stream runs into it
        section_kind = kind
        for i, m in enumerate(plan):
            if i % SECTION == 0 and kind == "everything":
                section_kind = rng.choice(_MIXED)
            follows = i > 0 and plan[i - 1].part == m.part and (i - 1) in written
            start = joint if follows else ""
            if section_kind == "tech" and (bar := woven[i]) is not None:
                out += objs[kept:m.first]
                kept = m.last
                own = {fine_tick(o.time - m.start, m.beat): o for o in objs[m.first:m.last]}
                colours = start + bar.colours[1:] if start and i % SECTION == 0 and kind == "everything" and bar.ticks[:1] == (0,) else bar.colours
                colours = plainer(bar.ticks, colours, m.meter * FINE, bar.closes, rng)
                out += _placed(zip(bar.ticks, colours), own, m, FINE, (m.meter + (0 if bar.closes else 0.5)) * FINE)
                written[i] = Rhythm((), {}, ""), colours
                joint, streaming = bar.closes, False
                continue
            if section_kind == "tech":
                joint = ""
                continue
            if not m.ticks or len(m.ticks) < 2:
                if start and m.last > m.first and objs[m.first].time <= m.start + 2:
                    out += objs[kept:m.first] + [_coloured(objs[m.first], start)]
                    kept = m.first + 1
                continue
            start = start or (m.colours[0] if m.ticks[0] == 0 else "")
            after = plan[i + 1] if i + 1 < len(plan) else None
            fixed_end = m.ticks[-1] == m.length and (after is None or after.part != m.part)
            echo = next((written[j] for j in (i - 4, i - 2, i - 8, i - 1)
                         if j in written and plan[j].part == m.part and plan[j].ticks == m.ticks), None)
            pick = self._pick(m, section_kind, 1 - busy[i], force, start, m.colours[-1] if fixed_end else "", echo,
                              backbone.taiko, follows and streaming, Counter(recent), rng)
            if pick is None:
                ticks, colours = m.ticks, start + m.colours[1:] if start else m.colours
            else:
                written[i] = pick
                ticks, colours = pick[0].ticks, pick[1]
                recent.append(colours)
            if i not in written:
                written[i] = Rhythm(ticks, {}, ""), colours
            joint = colours[-1] if ticks[-1] == m.length else ""
            streaming = bool(joint) and len(ticks) > 1 and _quick(ticks[-1] - ticks[-2], m.beat)
            out += objs[kept:m.first]
            kept = m.last
            own = {t: o for t, o in zip(m.ticks, objs[m.first:m.last])}
            out += _placed(((t, c) for t, c in zip(ticks, colours) if t < m.length), own, m, TICKS, m.length + (0 if ticks[-1] == m.length else TICKS / 2))
        return out + objs[kept:]

    def _pick(self, m: Measure, kind: str, calm: float, force: float, start: str, end: str,
              echo: tuple[Rhythm, str] | None, keep_colours: bool, streaming: bool, recent: Counter[str], rng: random.Random) -> tuple[Rhythm, str] | None:
        """The measure to write in place of m: its rhythm, then its colours."""
        options = self.writer.options(m)
        if echo is not None and rng.random() < 0.8:          # the song repeats here, so the map does
            same = [o for o in options if o.rhythm.ticks == echo[0].ticks]
            options = same or options
        link = -KINDS[kind].link if streaming else 0.0
        ranked = heapq.nlargest(SHORTLIST, ((_score(o, kind, calm, force) + (link if o.opens else 0.0), o) for o in options),
                                key=lambda x: x[0])
        while ranked:
            at = _draw([w for w, _ in ranked], rng)
            rhythm = ranked.pop(at)[1].rhythm
            own = dict(zip(m.ticks, m.colours)) if keep_colours else {}
            scored = []
            for colours, n, bad, gap_bad in self.writer.colourings(rhythm, m) or [(start + m.colours[len(start):], 1.0, 0.0, 0.0)]:
                if (start and colours[0] != start) or (end and colours[-1] != end):
                    continue
                other = sum(own.get(t, c) != c for t, c in zip(rhythm.ticks, colours))
                plain = sum(len(x) - MAX_RUN for x in _RUNS.findall(colours) if len(x) > MAX_RUN)
                if kind == "gaps":
                    bad += 2.0 * gap_bad
                scored.append((0.7 * math.log(n + 0.5) + (2.0 + force) * bad - max(0.1, 0.5 - 0.2 * force) * other - plain - AGAIN * recent[colours], colours))
            if scored:
                scored = sorted(scored, reverse=True)[:SHORTLIST]
                return rhythm, scored[_draw([w for w, _ in scored], rng)][1]
        return None


_RUNS = re.compile("D+|K+")


def _draw(logs: Sequence[float], rng: random.Random) -> int:
    top = max(logs)
    return rng.choices(range(len(logs)), [math.exp(x - top) for x in logs])[0]


def _coloured(o: HitObject, colour: str) -> HitObject:
    """The note in this colour; the same object when it already is."""
    kind = NOTE_KAT if colour == "K" else NOTE_DON
    return o if o.kind == kind else replace(o, kind=kind)


def _placed(notes: Iterable[tuple[int, str]], own: Mapping[int, HitObject], m: Measure, beat_ticks: int, end: float) -> list[HitObject]:
    """The measure's notes: the backbone's own objects where they are, with no finisher right before a fast note."""
    notes, out = list(notes), []
    for (t, c), following in zip(notes, [*(t for t, _ in notes[1:]), end]):
        if t in own:
            o = _coloured(own[t], c)
            out.append(replace(o, is_big=False) if o.is_big and following - t < beat_ticks / 2 else o)
        else:
            time = round(m.start + t * m.beat / beat_ticks)
            out.append(HitObject(time, NOTE_KAT if c == "K" else NOTE_DON, False, time))
    return out


def _tempo_at(backbone: Backbone) -> Callable[[float], TimingPoint | None]:
    """The red timing point at a time, None where the tempo is a scroll trick."""
    reds = [tp for tp in backbone.beatmap.timing_points if tp.uninherited]
    times = [tp.time for tp in reds]

    def at(time: float) -> TimingPoint | None:
        k = bisect_right(times, time) - 1
        return reds[k] if k >= 0 and is_tempo(reds[k], backbone.rate) else None
    return at


def _swings(backbone: Backbone) -> bool:
    """Are the song's 1/4s swung (5/16 and 3/16)?"""
    bm, gaps = backbone.beatmap, Counter()
    for a, b in zip(bm.hit_objects, bm.hit_objects[1:]):
        if (tp := bm.timing_point_at(a.time)) is not None and is_tempo(tp, backbone.rate):
            gaps[fine_tick(b.time - a.time, tp.beat_len)] += 1
    return gaps[5 * FINE // 16] > SWUNG * gaps[FINE // 4]


def _busy(plan: Sequence[Measure]) -> list[float]:
    """How busy the song is around each measure, 0–1 (its notes with the neighbours', against the busiest tenth)."""
    notes = [(m.last - m.first) / (m.meter * m.beat) for m in plan]
    around = [sum(notes[max(0, i - 1):i + 2]) / len(notes[max(0, i - 1):i + 2]) for i in range(len(notes))]
    top = sorted(around)[len(around) * 9 // 10] if around else 0
    return [min(1.0, x / top) if top else 0.0 for x in around]


# ---------------------------------------------------------------------------
# The file (§10)
# ---------------------------------------------------------------------------

def osu_text(raw: str, m: NightmareMap) -> str:
    """The backbone's .osu text with the map's notes."""
    newline = "\r\n" if "\r\n" in raw else "\n"
    taiko = m.backbone.taiko
    own = {}
    points: list[str] = []
    out, section, seen = [], "", set()

    def finish(section):
        """Lines the section should have had."""
        if section == "General" and "Mode" not in seen:
            out.append(f"Mode: 1{newline}")
        elif section == "Metadata" and "Tags" not in seen:
            out.append(f"Tags:{with_tags('', NIGHTMARE_TAG)}{newline}")

    for line in raw.splitlines(keepends=True):
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            gap = []
            while out and not out[-1].strip():
                gap.append(out.pop())
            finish(section)
            out += gap
            section = s[1:-1]
        elif section == "HitObjects":
            parts = s.split(",")
            if taiko and len(parts) >= 5:
                own.setdefault(int(parts[2]), []).append(s)
            continue
        elif section in ("General", "Metadata", "Difficulty") and ":" in s:
            key = s.split(":", 1)[0].strip()
            seen.add(key)
            new = {"Version": f"Version:{m.name}", "BeatmapID": "BeatmapID:0",
                   "Tags": f"Tags:{with_tags(s.split(':', 1)[1], NIGHTMARE_TAG)}"}.get(key)
            if not taiko:
                new = {"Mode": "Mode: 1", "SliderMultiplier": f"SliderMultiplier:{PLAIN_MULTIPLIER}"}.get(key, new)
            line = line if new is None else new + newline
        elif section == "TimingPoints" and taiko and s:
            if s.startswith("//") or len(s.split(",")) < 2:
                continue
            points.append(s)
            if len(points) == len(m.backbone.beatmap.timing_points):
                out += [x + newline for x in scroll_lines(m.backbone.beatmap.timing_points, points, m.beatmap.timing_points)]
            continue
        elif section == "TimingPoints" and not taiko and len(parts := s.split(",")) > 6 and parts[6].strip() == "0":
            line = ",".join([parts[0], "-100", *parts[2:]]) + newline
        out.append(line)
    finish(section)
    if "HitObjects" not in raw:
        out.append(f"[HitObjects]{newline}")

    kept = {id(o) for o in m.backbone.beatmap.hit_objects} if taiko else set()
    lines = []
    for o in m.beatmap.hit_objects:
        if id(o) in kept:
            line = own[o.time].pop(0)
            if o.kind == NOTE_ROLL and len(parts := line.split(",")) > 7:
                longer = held_lengths(m.backbone.beatmap.timing_points, m.beatmap.timing_points, o.time)
                if abs(longer - 1) > 1e-6:
                    line = ",".join([*parts[:7], f"{float(parts[7]) * longer:.10g}", *parts[8:]])
            lines.append(line)
        else:
            sound = (8 if o.kind == NOTE_KAT else 0) + (4 if o.is_big else 0)
            lines.append(f"256,192,{o.time},1,{sound},0:0:0:0:")
    i = max(i for i, line in enumerate(out) if line.strip() == "[HitObjects]") + 1
    out[i:i] = [line + newline for line in lines]
    return "".join(out)


def save_map(m: NightmareMap) -> PracticeDiff:
    """Pack the map as an .osz in the Songs folder, for osu! to import."""
    b, raw = m.backbone, m.backbone.raw
    song = b.beatmap.audio_file
    more = {}
    if b.rate != 1 and not (b.path.parent / song).is_file():
        own = parse_osu(b.path).audio_file
        more[song] = sped_song(b.path.parent / own, b.rate)
    return PracticeDiff(pack_difficulty(b.path, raw, m.name, osu_text(raw, m), more), m.name, len(m.notes))


# ---------------------------------------------------------------------------
# Songs to pick from (§2)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Song:
    folder: Path
    title: str                # "Artist - Title"
    creator: str
    diffs: int
    plays: int                # of this profile


_META = {key: re.compile(rf"^{key}\s*:(.*)$", re.MULTILINE) for key in ("Artist", "Title", "Creator")}
_HEAD_BYTES = 4096            # the metadata is near the top


def list_songs(songs_folder: Path, replays: Iterable[dict],
               progress: Callable[[int, int], None] = lambda done, total: None) -> list[Song]:
    """Every map folder with a difficulty to build on, the most played by this profile first."""
    plays = Counter(str(Path(r["osu_path"]).parent) for r in replays if r.get("osu_path"))
    folders: dict[Path, list[Path]] = {}
    for p in songs_folder.glob("*/*.osu"):
        name = "Version:" + p.stem.rpartition("[")[2].rstrip("]")
        if not is_made_here(name) and not is_rate_edit(name):       # by the file's name: reading them all takes too long
            folders.setdefault(p.parent, []).append(p)
    out = []
    for i, (folder, files) in enumerate(folders.items()):
        if i % 200 == 0:
            progress(i, len(folders))
        try:
            with open(files[0], "rb") as f:
                head = f.read(_HEAD_BYTES).decode("utf-8", "replace")
        except OSError:
            continue
        artist, title, creator = (m[1].strip() if (m := _META[k].search(head)) else "" for k in ("Artist", "Title", "Creator"))
        out.append(Song(folder, f"{artist} - {title}" if title else folder.name, creator, len(files), plays[str(folder)]))
    return sorted(out, key=lambda s: (-s.plays, s.title.lower()))
