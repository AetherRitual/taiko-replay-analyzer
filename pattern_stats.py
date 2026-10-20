"""
Pattern weakness — §8.1 of docs/playstyle-detection.md.

Every stream note is judged once, in up to three breakdowns: the colour pattern
it ends, its position in the stream, and the speed change into it. Each note's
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
from pattern_reader import NoteRecord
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
HAND_MIN_SHARE            = 0.05

START = "|"   # prefix of a colour pattern that reaches back to the stream start


class Breakdown(str, Enum):
    COLOUR   = "colour"
    POSITION = "position"
    CHANGE   = "change"


@dataclass(frozen=True)
class Cell:
    """Notes in one breakdown key, their non-300s, and the non-300s speed predicts."""
    n: int
    observed: int
    expected: float

    @property
    def ratio(self) -> float | None:
        return self.observed / self.expected if self.expected > 0 else None

    @property
    def excess(self) -> float:
        return self.observed - self.expected


@dataclass(frozen=True)
class PatternStats:
    cells: dict[tuple[Breakdown, str], Cell]
    # Full-length colour pattern → lead-in hand sequence (e.g. "R-L-R") → Cell
    hands: dict[str, dict[str, Cell]]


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


_CHANGE_TEXT = {"faster": "stream speeds up", "slower": "stream slows down", "even": "even stream"}


def describe(breakdown: Breakdown, key: str) -> str:
    """Plain-language name of a breakdown key."""
    if breakdown == Breakdown.POSITION:
        n = int(key.rstrip("+")) + 1
        nth = f"{n}{'st' if n == 1 else 'nd' if n == 2 else 'rd' if n == 3 else 'th'}"
        return f"{nth}{'+' if key.endswith('+') else ''} note of a stream"
    if breakdown == Breakdown.CHANGE:
        return _CHANGE_TEXT[key]
    lead, judged = key.removeprefix(START)[:-1], key[-1]
    return (f"stream start, {lead} → {judged}" if key.startswith(START) and lead
            else f"stream start → {judged}" if key.startswith(START)
            else f"{lead} → {judged}")


def _lead_in_hands(records: Sequence[NoteRecord], i: int) -> str:
    return "-".join(r.hand.value if r.hand else "?" for r in records[i - PATTERN_NOTES + 1:i])


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------

def _bump(d: dict, bin_ms: int, bad: bool) -> None:
    cell = d.setdefault(bin_ms, [0, 0])
    cell[0] += 1
    cell[1] += bad


@dataclass
class PatternCounts:
    """
    Stream notes per breakdown key and per real-gap bin: (notes, non-300s). The
    expected non-300s need the finished speed curve, so they're computed in
    stats(); counts of different replays add up (merge).
    """
    cells: dict[tuple[Breakdown, str], dict[int, list[int]]] = field(default_factory=dict)
    # full-length colour pattern → lead-in hand sequence → bin → (notes, non-300s)
    hands: dict[str, dict[str, dict[int, list[int]]]] = field(default_factory=dict)

    def add_replay(self, records: Sequence[NoteRecord], mod_rate: float) -> "PatternCounts":
        for i in range(1, len(records)):
            r = records[i]
            if not r.in_stream:
                continue
            gap = (r.time_ms - records[i - 1].time_ms) / mod_rate
            bin_ms = int(gap // ALT_CURVE_BIN_MS * ALT_CURVE_BIN_MS)
            bad = r.hit_quality != "300"
            colour = colour_key(records, i)
            keys = [(Breakdown.COLOUR, colour), (Breakdown.POSITION, position_key(r))]
            if (change := change_key(records, i)) is not None:
                keys.append((Breakdown.CHANGE, change))
            for k in keys:
                _bump(self.cells.setdefault(k, {}), bin_ms, bad)
            if not colour.startswith(START):
                _bump(self.hands.setdefault(colour, {}).setdefault(_lead_in_hands(records, i), {}), bin_ms, bad)
        return self

    def merge(self, other: "PatternCounts") -> "PatternCounts":
        def add(mine, theirs):
            for b, (n, bad) in theirs.items():
                cell = mine.setdefault(b, [0, 0])
                cell[0] += n
                cell[1] += bad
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

    def stats(self, non300_curve: Mapping[int, tuple[int, int]]) -> PatternStats:
        """Cells with the non-300s the curve predicts at each note's speed; notes at speeds it lacks are left out."""
        def cell(bins: dict[int, list[int]]) -> Cell:
            n = observed = 0
            expected = 0.0
            for b, (notes, bad) in bins.items():
                c_notes, c_bad = non300_curve.get(b, (0, 0))
                if c_notes:
                    n += notes
                    observed += bad
                    expected += notes * c_bad / c_notes
            return Cell(n, observed, expected)
        cells = {k: c for k, bins in self.cells.items() if (c := cell(bins)).n}
        hands = {colour: {h: c for h, bins in seqs.items() if (c := cell(bins)).n}
                 for colour, seqs in self.hands.items()}
        return PatternStats(cells=cells, hands={c: h for c, h in hands.items() if h})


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
) -> list[PatternFinding]:
    """Flagged breakdown keys (§8.1), largest excess first."""
    findings = []
    for key, cell in stats.cells.items():
        if cell.excess < PATTERN_MIN_EXCESS or poisson_sf(cell.observed, cell.expected) >= PATTERN_ALPHA:
            continue
        med = peer_ratio(key, peers.values())
        if med is not None and cell.ratio is not None and cell.ratio < PATTERN_PEER_RATIO * med:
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
                          own_replays if own is not None else None)


def hand_breakdown(stats: PatternStats, colour: str) -> list[tuple[str, float, Cell]]:
    """(lead-in hand sequence, share of the pattern's notes, cell), most common first."""
    seqs = stats.hands.get(colour, {})
    total = sum(c.n for c in seqs.values())
    return sorted(((h, c.n / total, c) for h, c in seqs.items() if c.n / total >= HAND_MIN_SHARE),
                  key=lambda x: -x[1])


# ---------------------------------------------------------------------------
# Serialisation — stored with the playstyle profile
# ---------------------------------------------------------------------------

def _cell_json(c: Cell) -> list:
    return [c.n, c.observed, c.expected]


def stats_to_dict(s: PatternStats) -> dict:
    return {
        "cells": {f"{b.value}:{k}": _cell_json(c) for (b, k), c in sorted(s.cells.items())},
        "hands": {col: {h: _cell_json(c) for h, c in sorted(seqs.items())}
                  for col, seqs in sorted(s.hands.items())},
    }


def stats_from_dict(d: dict) -> PatternStats:
    cells = {}
    for name, (n, obs, exp) in d["cells"].items():
        b, k = name.split(":", 1)
        cells[(Breakdown(b), k)] = Cell(n, obs, exp)
    return PatternStats(
        cells = cells,
        hands = {col: {h: Cell(*v) for h, v in seqs.items()} for col, seqs in d["hands"].items()},
    )
