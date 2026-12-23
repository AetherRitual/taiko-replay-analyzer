"""
Pattern weakness — §8.1 of docs/playstyle-detection.md.

Every note is judged once per breakdown: the colour pattern it ends, its position
in the stream, the speed change into it, its snapping, the gap before it, and the
finger that plays it. Each note's
expected non-300 rate is the player's own rate at the same real gap to the
previous note (the non300_curve of §4.2), so a breakdown is compared with what
speed alone explains. A breakdown key is flagged only on clear evidence and when
it is also worse than for other players.
"""
from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum

from classifier import ALT_CURVE_BIN_MS
from osr_parser import KEY_K1, KEY_K2, KEY_M1, KEY_M2
from pattern_reader import NEVER_STREAM_GAP_MS, NoteRecord
from problems import MIN_PEERS


# ---------------------------------------------------------------------------
# Thresholds — §8.1
# ---------------------------------------------------------------------------

PATTERN_NOTES             = 5      # colour context length, judged note included
POSITION_CAP              = 8      # positions >= this share one key
CHANGE_FASTER             = 0.85   # gap into the note / previous gap
CHANGE_SLOWER             = 1.18
PATTERN_ALPHA             = 0.001
PATTERN_MIN_EXCESS        = 5
PATTERN_PEER_RATIO        = 1.25
PATTERN_PEER_MIN_EXPECTED = 5
USUAL_MIN_NOTES = 50             # notes at one speed for the player's usual rate there
TREND_MIN_EXPECTED = 10          # a half-year's ratio is shown from this many expected non-300s
HAND_MIN_SHARE            = 0.05
MAX_EMPTY_STEPS           = 3
EMPTY_STEP_TOLERANCE      = 0.12   # of a step
PATTERN_SNAPS             = (2, 3, 4, 6, 8)   # colour patterns and gaps are also kept per snapping
FINGER_EVEN               = 0.15   # gaps this close count as even for the finger breakdown

START = "|"   # prefix of a colour pattern that reaches back to the stream start
EMPTY = "·"   # an empty step in a gap key
OTHER_HANDS = "other"   # hand sequences too rare to show

FINGERS = {KEY_M2: "Lk", KEY_M1: "Ld", KEY_K1: "Rd", KEY_K2: "Rk"}
FINGER_NAMES = {"Lk": "left kat", "Ld": "left don", "Rd": "right don", "Rk": "right kat"}


class Breakdown(str, Enum):
    COLOUR   = "colour"
    POSITION = "position"
    CHANGE   = "change"
    SNAP     = "snap"          # "1/6"
    SWITCH   = "switch"        # "1/4→1/6"
    GAP      = "gap"           # "K·K"
    FINGER   = "finger"        # "Lk Lk": the hand's finger two notes earlier, then this one
    SNAPPED  = "snapped"       # "1/6 KDDKD", "1/4 K·K": a colour pattern or gap at one snapping


@dataclass(frozen=True)
class Cell:
    """Notes in one breakdown key, their non-300s, and the non-300s speed predicts."""
    n: int
    observed: int
    expected: float
    misses: int = 0
    offset: float = 0.0        # sum of the hits' offsets, real ms (+ = late)

    @property
    def rate(self) -> float | None:
        return self.observed / self.n if self.n else None

    @property
    def mean_offset(self) -> float | None:
        hits = self.n - self.misses
        return self.offset / hits if hits else None

    @property
    def ratio(self) -> float | None:
        return self.observed / self.expected if self.expected > 0 else None

    @property
    def excess(self) -> float:
        return self.observed - self.expected


@dataclass(frozen=True)
class PatternStats:
    cells: dict[tuple[Breakdown, str], Cell]
    # Full-length colour pattern → lead-in hand sequence (e.g. "R-L-R") → Cell; gap → "L→R" → Cell
    # (with its snapping in front for the SNAPPED ones)
    hands: dict[str, dict[str, Cell]]
    # key → real-gap bin → (notes, non-300s); only in a player's stored stats
    speeds: dict[tuple[Breakdown, str], dict[int, tuple[int, int]]] = field(default_factory=dict)


@dataclass(frozen=True)
class PatternFinding:
    breakdown: Breakdown
    key: str
    cell: Cell
    peer_ratio: float | None   # median peer ratio; None when too few peers had the key


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------

def _colour(r: NoteRecord) -> str:
    return "D" if r.color == "don" else "K"


def colour_key(records: Sequence[NoteRecord], i: int) -> str:
    """The note's colour and up to PATTERN_NOTES - 1 before it, within its stream."""
    start = i - records[i].stream_position
    lo = max(start, i - PATTERN_NOTES + 1)
    key = "".join(_colour(r) for r in records[lo:i + 1])
    return key if len(key) == PATTERN_NOTES else START + key


def position_key(r: NoteRecord) -> str:
    return f"{POSITION_CAP}+" if r.stream_position >= POSITION_CAP else str(r.stream_position)


def change_key(records: Sequence[NoteRecord], i: int) -> str | None:
    """Speed change into the note; None before the stream's third note."""
    if records[i].stream_position < 2:
        return None
    q = (records[i].time_ms - records[i - 1].time_ms) / (records[i - 1].time_ms - records[i - 2].time_ms)
    return "faster" if q < CHANGE_FASTER else "slower" if q > CHANGE_SLOWER else "even"


def snapped_colour_key(records: Sequence[NoteRecord], i: int) -> str | None:
    """"1/6 KDDKD": the colour pattern of the run of notes with this note's gap snapping."""
    snap = records[i].gap_snap
    if snap not in PATTERN_SNAPS:
        return None
    lo = i - 1
    while lo > i - PATTERN_NOTES + 1 and records[lo].gap_snap == snap:
        lo -= 1
    key = "".join(_colour(r) for r in records[lo:i + 1])
    return f"1/{snap} {key if len(key) == PATTERN_NOTES else START + key}"


def gap_key(records: Sequence[NoteRecord], i: int) -> str | None:
    """"K·K": a burst's last note, 1 to MAX_EMPTY_STEPS empty steps, and the first note of the next burst."""
    if i < 2 or i + 1 >= len(records):
        return None
    step = records[i - 1].time_ms - records[i - 2].time_ms
    if step <= 0:
        return None
    steps = (records[i].time_ms - records[i - 1].time_ms) / step
    if records[i + 1].time_ms - records[i].time_ms > step * (1 + EMPTY_STEP_TOLERANCE):
        return None      # a lone note, not the start of another pattern
    empty = round(steps) - 1
    if not 1 <= empty <= MAX_EMPTY_STEPS or abs(steps - empty - 1) > EMPTY_STEP_TOLERANCE:
        return None
    return _colour(records[i - 1]) + EMPTY * empty + _colour(records[i])


def finger_key(records: Sequence[NoteRecord], i: int) -> str | None:
    """"Lk Ld": the finger this hand used two notes earlier and now, in evenly alternated stream notes."""
    r = records[i]
    if r.stream_position < 2 or any(x.press is None for x in records[i - 2:i + 1]):
        return None
    a, b, c = (FINGERS[x.press.key] for x in records[i - 2:i + 1])
    before, gap = records[i - 1].time_ms - records[i - 2].time_ms, r.time_ms - records[i - 1].time_ms
    if a[0] != c[0] or a[0] == b[0] or abs(before - gap) > FINGER_EVEN * gap:
        return None
    return f"{a} {c}"


def note_keys(records: Sequence[NoteRecord], i: int, mod_rate: float) -> list[tuple[Breakdown, str]]:
    """Every breakdown key note i (not the first) is counted in."""
    r, before = records[i], records[i - 1]
    keys = []
    if r.in_stream:
        keys += [(Breakdown.COLOUR, colour_key(records, i)), (Breakdown.POSITION, position_key(r))]
        if (change := change_key(records, i)) is not None:
            keys.append((Breakdown.CHANGE, change))
            if r.gap_snap and before.gap_snap and r.gap_snap != before.gap_snap:
                keys.append((Breakdown.SWITCH, f"1/{before.gap_snap}→1/{r.gap_snap}"))
        if (finger := finger_key(records, i)) is not None:
            keys.append((Breakdown.FINGER, finger))
    if r.gap_snap is not None:
        keys.append((Breakdown.SNAP, f"1/{r.gap_snap}"))
        if (snapped := snapped_colour_key(records, i)) is not None:
            keys.append((Breakdown.SNAPPED, snapped))
    if (gap := gap_key(records, i)) is not None:
        if (before.time_ms - records[i - 2].time_ms) / mod_rate <= NEVER_STREAM_GAP_MS:
            keys.append((Breakdown.GAP, gap))
        if before.gap_snap in PATTERN_SNAPS:
            keys.append((Breakdown.SNAPPED, f"1/{before.gap_snap} {gap}"))
    return keys


def has_hands(breakdown: Breakdown, key: str) -> bool:
    """Whether the key has a hand breakdown: full-length colour patterns and gaps."""
    return breakdown in (Breakdown.COLOUR, Breakdown.GAP, Breakdown.SNAPPED) and START not in key


_CHANGE_TEXT = {"faster": "stream speeds up", "slower": "stream slows down", "even": "even stream"}


def describe(breakdown: Breakdown, key: str) -> str:
    """Plain-language name of a breakdown key."""
    if breakdown == Breakdown.POSITION:
        n = int(key.rstrip("+")) + 1
        nth = f"{n}{'st' if n == 1 else 'nd' if n == 2 else 'rd' if n == 3 else 'th'}"
        return f"{nth}{'+' if key.endswith('+') else ''} note of a stream"
    if breakdown == Breakdown.CHANGE:
        return _CHANGE_TEXT[key]
    if breakdown == Breakdown.SNAP:
        return f"{key} notes"
    if breakdown == Breakdown.SWITCH:
        return key.replace("→", " to ")
    if breakdown == Breakdown.FINGER:
        before, now = key.split()
        return f"{FINGER_NAMES[now]} twice" if before == now else f"{FINGER_NAMES[now]} after {FINGER_NAMES[before]}"
    if breakdown == Breakdown.SNAPPED:
        snap, pattern = key.split()
        inner = describe(Breakdown.GAP if EMPTY in pattern else Breakdown.COLOUR, pattern)
        return f"{snap}: {inner.replace('stream start', 'start')}"
    if breakdown == Breakdown.GAP:
        empty = key.count(EMPTY)
        return f"{key[0]}, {empty} empty {'step' if empty == 1 else 'steps'}, {key[-1]}"
    lead, judged = key.removeprefix(START)[:-1], key[-1]
    return (f"stream start, {lead} → {judged}" if key.startswith(START) and lead
            else f"stream start → {judged}" if key.startswith(START)
            else f"{lead} → {judged}")


def _lead_in_hands(records: Sequence[NoteRecord], i: int) -> str:
    return "-".join(r.hand.value if r.hand else "?" for r in records[i - PATTERN_NOTES + 1:i])


def _gap_hands(records: Sequence[NoteRecord], i: int) -> str:
    return "→".join(r.press.hand if r.press else "?" for r in records[i - 1:i + 1])


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------

def _bump(d: dict, bin_ms: int, bad: bool, offset: float | None) -> None:
    cell = d.setdefault(bin_ms, [0, 0, 0, 0])
    cell[0] += 1
    cell[1] += bad
    if offset is None:
        cell[2] += 1
    else:
        cell[3] += round(offset * 10)      # tenths of a ms: whole numbers add up exactly


def _common_hands(seqs: dict[str, Cell]) -> dict[str, Cell]:
    """The hand sequences worth showing (HAND_MIN_SHARE of the notes) and the many rare ones as one."""
    total = sum(c.n for c in seqs.values())
    out = {h: c for h, c in seqs.items() if c.n >= HAND_MIN_SHARE * total}
    rare = [c for h, c in seqs.items() if h not in out]
    if rare:
        out[OTHER_HANDS] = Cell(sum(c.n for c in rare), sum(c.observed for c in rare), sum(c.expected for c in rare),
                                sum(c.misses for c in rare), round(sum(c.offset for c in rare), 1))
    return out


@dataclass
class PatternCounts:
    """
    Notes per breakdown key and per real-gap bin: (notes, non-300s, misses, offsets). The
    expected non-300s need the finished speed curve, so they're computed in
    stats(); counts of different replays add up (merge).
    """
    cells: dict[tuple[Breakdown, str], dict[int, list[int]]] = field(default_factory=dict)
    # full-length colour pattern or gap → hand sequence → bin → the same
    hands: dict[str, dict[str, dict[int, list[int]]]] = field(default_factory=dict)

    def add_replay(self, records: Sequence[NoteRecord], mod_rate: float) -> "PatternCounts":
        for i in range(1, len(records)):
            r = records[i]
            gap = (r.time_ms - records[i - 1].time_ms) / mod_rate
            bin_ms = int(gap // ALT_CURVE_BIN_MS * ALT_CURVE_BIN_MS)
            bad = r.hit_quality != "300"
            offset = None if r.hit_quality == "miss" else r.offset_ms / mod_rate
            for k in note_keys(records, i, mod_rate):
                _bump(self.cells.setdefault(k, {}), bin_ms, bad, offset)
                if has_hands(*k):
                    hands = _gap_hands(records, i) if EMPTY in k[1] else _lead_in_hands(records, i)
                    _bump(self.hands.setdefault(k[1], {}).setdefault(hands, {}), bin_ms, bad, offset)
        return self

    def merge(self, other: "PatternCounts") -> "PatternCounts":
        def add(mine, theirs):
            for b, values in theirs.items():
                cell = mine.setdefault(b, [0, 0, 0, 0])
                for j, v in enumerate(values):
                    cell[j] += v
        for k, bins in other.cells.items():
            add(self.cells.setdefault(k, {}), bins)
        for colour, seqs in other.hands.items():
            for h, bins in seqs.items():
                add(self.hands.setdefault(colour, {}).setdefault(h, {}), bins)
        return self

    def to_dict(self) -> dict:
        bins = lambda d: {str(b): v for b, v in d.items()}
        return {"cells": [[b.value, k, bins(v)] for (b, k), v in self.cells.items()],
                "hands": {c: {h: bins(v) for h, v in seqs.items()} for c, seqs in self.hands.items()}}

    @classmethod
    def from_dict(cls, d: dict) -> "PatternCounts":
        bins = lambda d: {int(b): list(v) for b, v in d.items()}
        return cls({(Breakdown(b), k): bins(v) for b, k, v in d["cells"]},
                   {c: {h: bins(v) for h, v in seqs.items()} for c, seqs in d["hands"].items()})

    def stats(self, non300_curve: Mapping[int, tuple[int, int]], speeds: bool = False) -> PatternStats:
        """
        Cells with the non-300s the curve predicts at each note's speed; notes at speeds
        it lacks are left out. speeds: keep the notes and non-300s per speed as well.
        """
        def cell(bins: dict[int, list[int]]) -> Cell:
            n = observed = misses = 0
            expected, offset = 0.0, 0
            for b, (notes, bad, missed, off) in bins.items():
                c_notes, c_bad = non300_curve.get(b, (0, 0))
                if c_notes:
                    n += notes
                    observed += bad
                    expected += notes * c_bad / c_notes
                    misses += missed
                    offset += off
            return Cell(n, observed, expected, misses, offset / 10)
        cells = {k: c for k, bins in self.cells.items() if (c := cell(bins)).n}
        hands = {colour: {h: c for h, bins in seqs.items() if (c := cell(bins)).n}
                 for colour, seqs in self.hands.items()}
        return PatternStats(cells=cells, hands={c: _common_hands(h) for c, h in hands.items() if h},
                            speeds={k: {b: (v[0], v[1]) for b, v in sorted(self.cells[k].items())} for k in cells}
                            if speeds else {})


def build_pattern_stats(
    replays: Iterable[tuple[Sequence[NoteRecord], float]],
    non300_curve: Mapping[int, tuple[int, int]],
) -> PatternStats:
    """
    Pattern breakdowns for a batch of replays (or one). Each item is
    (records, mod_rate). non300_curve is the same batch's §4.2 curve.
    """
    counts = PatternCounts()
    for records, mod_rate in replays:
        counts.add_replay(records, mod_rate)
    return counts.stats(non300_curve)


# ---------------------------------------------------------------------------
# Flagging
# ---------------------------------------------------------------------------

def poisson_sf(k: int, lam: float) -> float:
    """P(X >= k) for X ~ Poisson(lam), summed in log space so large lam doesn't underflow."""
    if k <= 0:
        return 1.0
    if lam <= 0:
        return 0.0

    def pmf(j: int) -> float:
        return math.exp(-lam + j * math.log(lam) - math.lgamma(j + 1))

    if k <= lam:   # the tail is large; 1 − CDF is accurate enough
        return max(0.0, 1.0 - sum(pmf(j) for j in range(k)))
    term = pmf(k)
    total, j = 0.0, k
    while term > total * 1e-12:
        total += term
        j += 1
        term *= lam / j
    return min(1.0, total)


def peer_ratio(key: tuple[Breakdown, str], peers: Iterable[PatternStats]) -> float | None:
    """Median ratio of the key over peers with enough expectation; None below MIN_PEERS."""
    ratios = [c.ratio for p in peers
              if (c := p.cells.get(key)) is not None and c.expected >= PATTERN_PEER_MIN_EXPECTED]
    return statistics.median(ratios) if len(ratios) >= MIN_PEERS else None


def find_pattern_weakness(
    stats: PatternStats,
    peers: Mapping[str, PatternStats],
    snap: int | None = None,
) -> list[PatternFinding]:
    """
    Flagged breakdown keys (§8.1), largest excess first. With snap (4 = 1/4) the
    colour patterns and gaps at that snapping, else everything that isn't split by it.
    """
    findings = []
    for key, cell in stats.cells.items():
        if (key[0] == Breakdown.SNAPPED) != (snap is not None) or (snap and not key[1].startswith(f"1/{snap} ")):
            continue
        if cell.excess < PATTERN_MIN_EXCESS or poisson_sf(cell.observed, cell.expected) >= PATTERN_ALPHA:
            continue
        med = peer_ratio(key, peers.values())
        if cell.ratio is not None and cell.ratio < PATTERN_PEER_RATIO * (1.0 if med is None else med):
            continue
        findings.append(PatternFinding(key[0], key[1], cell, med))
    return sorted(findings, key=lambda f: -f.cell.excess)


@dataclass(frozen=True)
class ReplayPatterns:
    """Everything the replay viewer shows about pattern weakness for one replay."""
    stats: PatternStats                               # this replay, own speed curve
    findings: list[PatternFinding]                    # flagged in this replay
    known: list[tuple[PatternFinding, Cell | None]]   # player's flags (stored) + this replay's cell
    baseline_replays: int | None                      # replays behind `known`; None without one
    records: Sequence[NoteRecord] = ()                # to find a pattern's places
    mod_rate: float = 1.0
    own: PatternStats | None = None                   # the player's stored stats
    peers: Mapping[str, PatternStats] = field(default_factory=dict)


def replay_patterns(
    records: Sequence[NoteRecord],
    mod_rate: float,
    non300_curve: Mapping[int, tuple[int, int]],
    own: PatternStats | None,
    own_replays: int | None,
    peers: Mapping[str, PatternStats],
) -> ReplayPatterns:
    """
    §8.1 replay output. non300_curve is the replay's own, so a hard map doesn't make
    every pattern look weak; own is the player's stored stats, peers everyone else's.
    """
    stats = build_pattern_stats([(records, mod_rate)], non300_curve)
    known = ([(f, stats.cells.get((f.breakdown, f.key))) for f in find_pattern_weakness(own, peers)]
             if own is not None else [])
    return ReplayPatterns(stats, find_pattern_weakness(stats, peers), known,
                          own_replays if own is not None else None, records, mod_rate, own, peers)


def hand_breakdown(stats: PatternStats, colour: str) -> list[tuple[str, float, Cell]]:
    """(lead-in hand sequence, share of the pattern's notes, cell), most common first."""
    seqs = stats.hands.get(colour, {})
    total = sum(c.n for c in seqs.values())
    return sorted(((h, c.n / total, c) for h, c in seqs.items()
                   if h != OTHER_HANDS and c.n / total >= HAND_MIN_SHARE),
                  key=lambda x: -x[1])


# ---------------------------------------------------------------------------
# Serialisation — stored with the playstyle profile
# ---------------------------------------------------------------------------

def _cell_json(c: Cell) -> list:
    return [c.n, c.observed, c.expected, c.misses, c.offset]


def stats_to_dict(s: PatternStats, hands: bool = True) -> dict:
    return {
        "cells": {f"{b.value}:{k}": _cell_json(c) for (b, k), c in sorted(s.cells.items())},
        "hands": {col: {h: _cell_json(c) for h, c in sorted(seqs.items())}
                  for col, seqs in sorted(s.hands.items())} if hands else {},
        **({"speeds": {f"{b.value}:{k}": [[ms, *v] for ms, v in bins.items()] for (b, k), bins in sorted(s.speeds.items())}}
           if s.speeds else {}),
    }


def stats_from_dict(d: dict) -> PatternStats:
    def key(name: str) -> tuple[Breakdown, str]:
        b, k = name.split(":", 1)
        return Breakdown(b), k
    return PatternStats(
        cells = {key(name): Cell(*v) for name, v in d["cells"].items()},
        hands = {col: {h: Cell(*v) for h, v in seqs.items()} for col, seqs in d["hands"].items()},
        speeds = {key(name): {ms: (n, bad) for ms, n, bad in bins} for name, bins in d.get("speeds", {}).items()},
    )


def usual_non300(records: Sequence[NoteRecord], mod_rate: float, own: PatternStats, breakdown: Breakdown, key: str,
                 ) -> float | None:
    """How many of a key's notes in a replay the player usually doesn't hit as 300s, at the same speeds (§8.1 Outputs)."""
    speeds = own.speeds.get((breakdown, key))
    if not speeds:
        return None
    total = 0.0
    for i in occurrences(records, mod_rate, breakdown, key):
        gap = (records[i].time_ms - records[i - 1].time_ms) / mod_rate
        n, bad = speeds.get(int(gap // ALT_CURVE_BIN_MS) * ALT_CURVE_BIN_MS, (0, 0))
        if n < USUAL_MIN_NOTES:          # a speed they hardly ever played: their average at this snapping
            n, bad = (sum(v[k] for v in speeds.values()) for k in (0, 1))
        total += bad / n
    return total


def occurrences(records: Sequence[NoteRecord], mod_rate: float, breakdown: Breakdown, key: str) -> list[int]:
    """The judged notes of a breakdown key in a replay, in order."""
    return [i for i in range(1, len(records)) if (breakdown, key) in note_keys(records, i, mod_rate)]
