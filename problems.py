"""
Problem detection — §5 of docs/playstyle-detection.md.

Two kinds of output:
  - replay problems (ProblemSection, located in time): alternation breaks (§5.4)
    and off-style replays (§5.5), judged against the player's stored baseline
  - player findings (PlayerFinding): weak speed zones (§5.6) and peer
    comparison (§5.7), judged against peer profiles

Playstyle itself is never a problem (§5.1). The baseline is built beforehand
from a batch of the player's replays and never includes the replay under
analysis (§5.2).
"""
from __future__ import annotations

import dataclasses
import math
import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from analyzer import ProblemSection
from classifier import (BAND_HIGH_MS, BAND_LOW_MS, PlaystyleProfile, build_profile,
                        is_colour_change_roll, main_style)
from pattern_reader import NEVER_STREAM_GAP_MS, Hand, NoteRecord


# ---------------------------------------------------------------------------
# Thresholds — §5.8
# ---------------------------------------------------------------------------

MIN_BASELINE_REPLAYS  = 20
MIN_PEERS             = 3
BREAK_EXPECTED_ALT    = 0.95
BREAK_MIN_BIN_PAIRS   = 100
BREAK_MERGE_MS        = 2000
BREAK_SEVERITY_COSTLY = 0.8
BREAK_SEVERITY_CLEAN  = 0.3
BREAK_COST_LOOKAHEAD  = 3      # notes after the break's second note
OFF_STYLE_SEVERITY    = 0.5
OFF_STYLE_MIN_BIN_PAIRS = 20
WEAK_RATIO            = 2.0
WEAK_MIN_DIFF         = 0.01
WEAK_MIN_NOTES        = 300
WEAK_CEILING_NEAR_MS  = 10
WEAK_WINDOW_MS        = 10
WEAK_STEP_MS          = 5
WEAK_FIRST_MS         = 30
WEAK_LAST_MS          = 145    # last window start → windows cover 30–155ms
ROLL_SCALE            = 0.2
NO_CLOSE_PEER_DIST    = 0.35

_SINGLE = (Hand.L, Hand.R)


@dataclass(frozen=True)
class PlayerFinding:
    kind: str           # "weak_zone" | "peer_comparison" | "unusual_metric"
    description: str
    evidence: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Alternation breaks — §5.4
# ---------------------------------------------------------------------------

def _expected_alt_bins(baseline: PlaystyleProfile) -> set[int]:
    return {
        b for b, (n, k) in baseline.alt_curve.items()
        if n >= BREAK_MIN_BIN_PAIRS and k / n >= BREAK_EXPECTED_ALT
    }


def break_pairs(
    records: Sequence[NoteRecord],
    mod_rate: float,
    baseline: PlaystyleProfile,
) -> list[tuple[int, int, float, int]]:
    """
    Individual alternation breaks (§5.4), unmerged:
    (first note time, second note time, real gap ms, non-300s from the second note on).
    """
    if baseline.replay_count < MIN_BASELINE_REPLAYS:
        return []
    expected = _expected_alt_bins(baseline)
    if not expected:
        return []   # e.g. heavy rollers: no speed with reliable alternation

    breaks = []
    for i, (a, b) in enumerate(zip(records, records[1:])):
        if not (a.hand in _SINGLE and a.hand == b.hand):
            continue
        gap = (b.time_ms - a.time_ms) / mod_rate
        if int(gap // 5 * 5) not in expected:
            continue
        after = records[i + 1 : i + 2 + BREAK_COST_LOOKAHEAD]
        breaks.append((a.time_ms, b.time_ms, gap, sum(r.hit_quality != "300" for r in after)))
    return breaks


def find_alt_breaks(
    records: Sequence[NoteRecord],
    mod_rate: float,
    baseline: PlaystyleProfile,
) -> list[ProblemSection]:
    """Same-hand pairs at speeds where the player normally alternates, merged by time."""
    breaks = break_pairs(records, mod_rate, baseline)

    groups: list[list[tuple[int, int, float, int]]] = []
    for br in breaks:
        if groups and br[0] - groups[-1][-1][1] <= BREAK_MERGE_MS:
            groups[-1].append(br)
        else:
            groups.append([br])

    problems = []
    for g in groups:
        cost = sum(br[3] for br in g)
        if len(g) == 1:
            what = f"Alternation break (same hand at {g[0][2]:.0f}ms)"
        else:
            what = f"{len(g)} alternation breaks"
        tail = f", followed by {cost} non-300{'s' if cost != 1 else ''}" if cost else ""
        problems.append(ProblemSection(
            g[0][0], g[-1][1], "alt_break", what + tail,
            BREAK_SEVERITY_COSTLY if cost else BREAK_SEVERITY_CLEAN,
        ))
    return problems


# ---------------------------------------------------------------------------
# Off-style replay — §5.5
# ---------------------------------------------------------------------------

# Which metric decides each main style (§4.3), for the description
_STYLE_METRIC = {
    "Roll":      ("colour_change_roll_rate", "colour-change roll rate"),
    "Full-alt":  ("gap_alt_rate", "alternation across gaps"),
    "Singletap": ("transition_band_alt_rate", "alternation at 75–110ms"),
}


def _expected_rate(
    replay_curve: dict[int, tuple[int, int]],
    baseline_curve: dict[int, tuple[int, int]],
    overall: float,
    in_metric: Callable[[int], bool],
) -> float | None:
    """The baseline's rate per bin, weighted by the replay's pairs per bin (§5.5)."""
    pairs = expected = 0.0
    for b, (n, _) in replay_curve.items():
        if not in_metric(b):
            continue
        bn, bk = baseline_curve.get(b, (0, 0))
        expected += n * (bk / bn if bn >= OFF_STYLE_MIN_BIN_PAIRS else overall)
        pairs += n
    return expected / pairs if pairs else None


def speed_expected_profile(replay: PlaystyleProfile, baseline: PlaystyleProfile) -> PlaystyleProfile:
    """
    §5.5: the replay's profile with its label-driving rates replaced by what the
    player's baseline habits give at the replay's own speeds. A rate the replay or
    the baseline has no sample for stays as the replay's.
    """
    metrics = (
        ("colour_change_roll_rate", replay.roll_curve, baseline.roll_curve, lambda b: True),
        ("gap_alt_rate", replay.alt_curve, baseline.alt_curve, lambda b: b >= NEVER_STREAM_GAP_MS),
        ("transition_band_alt_rate", replay.alt_curve, baseline.alt_curve,
         lambda b: BAND_LOW_MS <= b < BAND_HIGH_MS),
    )
    expected = {}
    for attr, mine, theirs, in_metric in metrics:
        overall = getattr(baseline, attr)
        if getattr(replay, attr) is not None and overall is not None:
            expected[attr] = _expected_rate(mine, theirs, overall, in_metric)
    return dataclasses.replace(replay, **expected)


def off_style(replay: PlaystyleProfile, baseline: PlaystyleProfile) -> str | None:
    """
    The replay's main style if it differs from the baseline's and the player's
    usual habits at the replay's speeds wouldn't have played like it (§5.5).
    """
    if baseline.replay_count < MIN_BASELINE_REPLAYS:
        return None
    usual, style = main_style(baseline), main_style(replay)
    if usual is None or style is None or style == usual:
        return None
    if main_style(speed_expected_profile(replay, baseline)) == style:
        return None   # the map's speeds explain it
    return style


def find_off_style(
    records: Sequence[NoteRecord],
    mod_rate: float,
    baseline: PlaystyleProfile,
) -> ProblemSection | None:
    """The off-style problem (§5.5) for a replay, or None."""
    if not records:
        return None
    replay = build_profile([(records, mod_rate)])
    style = off_style(replay, baseline)
    if style is None:
        return None
    usual = main_style(baseline)

    # The rule that fired for the replay, or — if it fell through to Semi-alt —
    # the rule that defines the player's usual style and no longer holds.
    attr, name = _STYLE_METRIC.get(style) or _STYLE_METRIC[usual]
    mine, theirs = getattr(replay, attr), getattr(baseline, attr)
    detail = f" ({name} {mine:.0%} vs your usual {theirs:.0%})" if mine is not None and theirs is not None else ""
    return ProblemSection(
        records[0].time_ms, records[-1].time_ms, "off_style",
        f"Played like {style}, usually {usual}{detail}", OFF_STYLE_SEVERITY,
    )


@dataclass(frozen=True)
class ReplayPlaystyle:
    """Everything the replay viewer shows about playstyle for one replay."""
    records: list[NoteRecord]
    profile: PlaystyleProfile            # this replay alone (§4.1: indicative)
    baseline: PlaystyleProfile | None    # the player's stored profile, if any
    problems: list[ProblemSection]       # §5.4 + §5.5; empty without a baseline
    break_notes: frozenset[int]          # note times (ms) of both notes of every break
    roll_pairs: frozenset[tuple[int, int]]  # (first, second) note times of every colour-change roll


def replay_playstyle(
    records: list[NoteRecord],
    mod_rate: float,
    baseline: PlaystyleProfile | None,
) -> ReplayPlaystyle:
    breaks = break_pairs(records, mod_rate, baseline) if baseline else []
    return ReplayPlaystyle(
        records     = records,
        profile     = build_profile([(records, mod_rate)]),
        baseline    = baseline,
        problems    = find_replay_problems(records, mod_rate, baseline) if baseline else [],
        break_notes = frozenset(t for a, b, _, _ in breaks for t in (a, b)),
        roll_pairs  = frozenset((a.time_ms, b.time_ms) for a, b in zip(records, records[1:])
                                if is_colour_change_roll(a, b)),
    )


def find_replay_problems(
    records: Sequence[NoteRecord],
    mod_rate: float,
    baseline: PlaystyleProfile,
) -> list[ProblemSection]:
    """All baseline-dependent replay problems (§5.4, §5.5), sorted by time."""
    problems = find_alt_breaks(records, mod_rate, baseline)
    off = find_off_style(records, mod_rate, baseline)
    if off is not None:
        problems.append(off)
    return sorted(problems, key=lambda p: p.start_ms)


# ---------------------------------------------------------------------------
# Weak speed zones — §5.6
# ---------------------------------------------------------------------------

def window_non300_rate(p: PlaystyleProfile, lo: int) -> tuple[int, float] | None:
    """(notes, non-300 rate) for the window [lo, lo + WEAK_WINDOW_MS)."""
    n = bad = 0
    for b in range(lo, lo + WEAK_WINDOW_MS, 5):
        cn, cb = p.non300_curve.get(b, (0, 0))
        n += cn
        bad += cb
    return (n, bad / n) if n >= WEAK_MIN_NOTES else None


def find_weak_zones(
    player: PlaystyleProfile,
    peers: Mapping[str, PlaystyleProfile],
) -> list[PlayerFinding]:
    """Speeds where the player's accuracy is far worse than peers' at the same speed."""
    if len(peers) < MIN_PEERS:
        return []

    weak: list[tuple[int, float, float]] = []   # (window start, player rate, peer median)
    for lo in range(WEAK_FIRST_MS, WEAK_LAST_MS + 1, WEAK_STEP_MS):
        mine = window_non300_rate(player, lo)
        if mine is None:
            continue
        others = [w[1] for p in peers.values() if (w := window_non300_rate(p, lo)) is not None]
        if len(others) < MIN_PEERS:
            continue
        median = statistics.median(others)
        if mine[1] >= WEAK_RATIO * median and mine[1] - median >= WEAK_MIN_DIFF:
            weak.append((lo, mine[1], median))

    # Merge overlapping windows into zones
    zones: list[list[tuple[int, float, float]]] = []
    for w in weak:
        if zones and w[0] < zones[-1][-1][0] + WEAK_WINDOW_MS:
            zones[-1].append(w)
        else:
            zones.append([w])

    findings = []
    for z in zones:
        lo, hi = z[0][0], z[-1][0] + WEAK_WINDOW_MS
        worst = max(z, key=lambda w: w[1] - w[2])
        text = (f"Accuracy drops at {lo}–{hi}ms: {worst[1]:.1%} non-300 "
                f"vs {worst[2]:.1%} for other players")
        c = player.alt_ceiling_ms
        if c is not None and lo - WEAK_CEILING_NEAR_MS <= c <= hi + WEAK_CEILING_NEAR_MS:
            text += f" — near your alt ceiling (~{c}ms)"
        findings.append(PlayerFinding("weak_zone", text, {
            "zone_ms": (lo, hi), "player_rate": worst[1], "peer_median": worst[2],
            "alt_ceiling_ms": c,
        }))
    return findings


# ---------------------------------------------------------------------------
# Peer comparison — §5.7
# ---------------------------------------------------------------------------

_COMPONENTS = ("roll", "slow alternation", "alternation at 75–110ms",
               "start-hand consistency", "slow single-hand share")


def similarity_vector(p: PlaystyleProfile) -> tuple[float, ...] | None:
    """§5.7 similarity space — handedness ignored. None if any component is missing."""
    parts = (p.colour_change_roll_rate, p.slow_alt_rate, p.transition_band_alt_rate,
             p.start_hand_bias, p.slow_right_hand_share)
    if any(x is None for x in parts):
        return None
    roll, slow, band, start, slow_r = parts
    return (min(roll / ROLL_SCALE, 1.0), slow, band, start, max(slow_r, 1 - slow_r))


# Metrics shown against the all-peer range: (label, getter, format)
_RANGE_METRICS = (
    ("colour-change roll rate", lambda p: p.colour_change_roll_rate, "{:.1%}"),
    ("alternation across gaps", lambda p: p.gap_alt_rate, "{:.0%}"),
    ("slow-note alternation", lambda p: p.slow_alt_rate, "{:.0%}"),
    ("alternation at 75–110ms", lambda p: p.transition_band_alt_rate, "{:.0%}"),
    ("start-hand consistency", lambda p: p.start_hand_bias, "{:.0%}"),
    ("slow single-hand share",
     lambda p: None if p.slow_right_hand_share is None
     else max(p.slow_right_hand_share, 1 - p.slow_right_hand_share), "{:.0%}"),
    ("alt ceiling", lambda p: p.alt_ceiling_ms, "~{}ms"),
)


def compare_to_peers(
    player: PlaystyleProfile,
    peers: Mapping[str, PlaystyleProfile],
) -> list[PlayerFinding]:
    """Nearest peers by profile similarity, plus metrics outside the peer range."""
    me = similarity_vector(player)
    vectors = {name: v for name, p in peers.items() if (v := similarity_vector(p)) is not None}
    if me is None or len(vectors) < MIN_PEERS:
        return []

    ranked = sorted((math.dist(me, v), name) for name, v in vectors.items())
    dist, nearest = ranked[0]
    diffs = sorted(
        ((abs(a - b), c) for a, b, c in zip(me, vectors[nearest], _COMPONENTS)),
        reverse=True,
    )
    text = f"Closest playstyle: {nearest} (distance {dist:.2f})"
    if dist > NO_CLOSE_PEER_DIST:
        text += " — no close peer"
    text += f"; biggest difference: {diffs[0][1]}"

    ranges = {}
    unusual = []
    for name, get, fmt in _RANGE_METRICS:
        mine = get(player)
        others = [v for p in peers.values() if (v := get(p)) is not None]
        if mine is None or len(others) < MIN_PEERS:
            continue
        ranges[name] = {"player": mine, "median": statistics.median(others),
                        "min": min(others), "max": max(others)}
        if not min(others) <= mine <= max(others):
            unusual.append(PlayerFinding("unusual_metric", (
                f"Unusual {name}: {fmt.format(mine)} "
                f"(other players {fmt.format(min(others))}–{fmt.format(max(others))})"
            ), {"metric": name, **ranges[name]}))

    return [PlayerFinding("peer_comparison", text, {
        "nearest": [(n, d) for d, n in ranked[:3]],
        "differences": [(c, d) for d, c in diffs],
        "ranges": ranges,
    }), *unusual]
