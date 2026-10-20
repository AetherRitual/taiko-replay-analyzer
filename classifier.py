"""
Classification layer for osu!Taiko replay analysis — §4 of docs/playstyle-detection.md.

Consumes pattern-layer NoteRecords (one list per replay) and produces a
PlaystyleProfile (§4.2) plus a label string (§4.3). The unit of classification
is the player: pass all of a player's replays to build_profile(). A profile over
a single replay works the same way but its label is only indicative (§4.1).
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from pattern_reader import NEVER_STREAM_GAP_MS, DensityBucket, Finger, Hand, NoteRecord


# ---------------------------------------------------------------------------
# Thresholds — §4.6
# ---------------------------------------------------------------------------

ROLL_RATE          = 0.05
ROLL_MAX_GAP_MS    = 80.0   # colour changes slower than this aren't roll evidence
LIGHT_ROLL_RATE    = 0.03
FULL_ALT_GAP_ALT   = 0.85
SINGLETAP_BAND_ALT = 0.35
BAND_LOW_MS        = 75.0
BAND_HIGH_MS       = 110.0
MAIN_HAND_BIAS     = 0.65
SLOW_SINGLETAP_ALT = 0.30
SLOW_HAND_SHARE    = 0.85
BURST_DEGRADATION  = 0.15
CEILING_ALT_RATE   = 0.75
CEILING_MIN_PAIRS_REPLAY = 20
CEILING_MIN_PAIRS_PLAYER = 100
CEILING_MIN_GAP_MS = 40
MIN_PAIRS          = 30    # per core metric; streams for start-hand bias
LOW_QUALITY_MISS_RATE = 0.30   # §7

ALT_CURVE_BIN_MS = 5

_SINGLE = (Hand.L, Hand.R)


# ---------------------------------------------------------------------------
# Profile — §4.2
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DensityProfile:
    note_count: int
    hand_alt_rate: float | None          # None below MIN_PAIRS
    finger_usage: dict[Finger, float]    # share of key presses; empty if no hits


@dataclass(frozen=True)
class PlaystyleProfile:
    # Core — drive the label
    colour_change_roll_rate: float | None
    gap_alt_rate: float | None           # pairs with real gap > NEVER_STREAM_GAP_MS
    slow_alt_rate: float | None
    transition_band_alt_rate: float | None
    start_hand: Hand | None
    start_hand_bias: float | None
    slow_right_hand_share: float | None

    # Descriptive
    alt_curve: dict[int, tuple[int, int]]   # bin lower edge (ms) → (pairs, alternated)
    roll_curve: dict[int, tuple[int, int]]  # bin lower edge (ms) → (colour-change pairs,
                                            #   same-hand), in-stream, < ROLL_MAX_GAP_MS
    non300_curve: dict[int, tuple[int, int]]  # bin lower edge (ms) → (notes, non-300s),
                                              #   by real gap to the previous note
    alt_ceiling_ms: int | None
    by_density: dict[DensityBucket, DensityProfile]
    miss_rate: float
    replay_count: int


def _alternated(a: NoteRecord, b: NoteRecord) -> bool:
    """Same-hand only when both are single-hand on the same side; LR counts as both (§1a)."""
    return not (a.hand in _SINGLE and a.hand == b.hand)


def _same_stream(a: NoteRecord, b: NoteRecord) -> bool:
    return a.in_stream and b.in_stream and a.stream_id == b.stream_id


def is_colour_change_roll(a: NoteRecord, b: NoteRecord) -> bool:
    """
    Consecutive notes in one stream, different colours, same single hand: a roll
    pair. Any speed; colour_change_roll_rate only counts those under ROLL_MAX_GAP_MS.
    """
    return _same_stream(a, b) and a.color != b.color and not _alternated(a, b)


_RATES = ("roll", "gap_alt", "slow_alt", "band", "main_alt", "fast_alt")
_BUCKET_ALT = {DensityBucket.MAIN: "main_alt", DensityBucket.FAST: "fast_alt"}


def _bump(d: dict, key, hit: bool) -> None:
    cell = d.setdefault(key, [0, 0])
    cell[0] += 1
    cell[1] += hit


@dataclass
class ProfileCounts:
    """
    The counts a PlaystyleProfile is computed from. Counts of different replays
    add up (merge), so a player's profile can be built from per-replay counts
    kept from earlier, without reading the replays again.
    """
    rates: dict[str, list[int]] = field(default_factory=lambda: {k: [0, 0] for k in _RATES})  # (pairs, hits)
    alt_curve: dict[int, list[int]] = field(default_factory=dict)     # bin → (pairs, alternated)
    roll_curve: dict[int, list[int]] = field(default_factory=dict)    # bin → (colour changes, same-hand)
    acc_curve: dict[int, list[int]] = field(default_factory=dict)     # bin → (notes, non-300s)
    starts: dict[str, int] = field(default_factory=dict)              # stream start hand → streams
    slow_hands: dict[str, int] = field(default_factory=dict)          # hand → single-hand slow notes
    notes: dict[str, int] = field(default_factory=dict)               # density bucket → notes
    fingers: dict[str, dict[str, int]] = field(default_factory=dict)  # bucket → finger → presses
    n_notes: int = 0
    n_miss: int = 0
    n_replays: int = 0

    def add_replay(self, records: Sequence[NoteRecord], mod_rate: float) -> "ProfileCounts":
        self.n_replays += 1
        rates = self.rates
        for r in records:
            self.n_notes += 1
            bucket = r.density_bucket.value
            self.notes[bucket] = self.notes.get(bucket, 0) + 1
            if r.hand is None:
                self.n_miss += 1
                continue
            fingers = self.fingers.setdefault(bucket, {})
            for f in r.fingers_pressed:
                fingers[f.value] = fingers.get(f.value, 0) + 1
            if r.is_first_in_stream and r.hand in _SINGLE:
                self.starts[r.hand.value] = self.starts.get(r.hand.value, 0) + 1
            if r.density_bucket == DensityBucket.SLOW and r.hand in _SINGLE:
                self.slow_hands[r.hand.value] = self.slow_hands.get(r.hand.value, 0) + 1

        for a, b in zip(records, records[1:]):
            gap = (b.time_ms - a.time_ms) / mod_rate
            bin_ms = int(gap // ALT_CURVE_BIN_MS * ALT_CURVE_BIN_MS)
            _bump(self.acc_curve, bin_ms, b.hit_quality != "300")

            if a.hand is None or b.hand is None:
                continue   # a miss breaks the pair
            alt = _alternated(a, b)
            _bump(self.alt_curve, bin_ms, alt)
            if BAND_LOW_MS <= gap <= BAND_HIGH_MS:
                _bump(rates, "band", alt)
            if gap > NEVER_STREAM_GAP_MS:
                _bump(rates, "gap_alt", alt)
            if a.density_bucket == DensityBucket.SLOW and b.density_bucket == DensityBucket.SLOW:
                _bump(rates, "slow_alt", alt)
            if _same_stream(a, b):
                if a.color != b.color and gap < ROLL_MAX_GAP_MS:
                    _bump(rates, "roll", not alt)
                    _bump(self.roll_curve, bin_ms, not alt)
                if b.density_bucket in _BUCKET_ALT:
                    _bump(rates, _BUCKET_ALT[b.density_bucket], alt)
        return self

    def merge(self, other: "ProfileCounts") -> "ProfileCounts":
        for k, (n, h) in other.rates.items():
            self.rates[k][0] += n
            self.rates[k][1] += h
        for mine, theirs in ((self.alt_curve, other.alt_curve), (self.roll_curve, other.roll_curve),
                             (self.acc_curve, other.acc_curve)):
            for b, (n, h) in theirs.items():
                cell = mine.setdefault(b, [0, 0])
                cell[0] += n
                cell[1] += h
        for mine, theirs in ((self.starts, other.starts), (self.slow_hands, other.slow_hands),
                             (self.notes, other.notes)):
            for k, n in theirs.items():
                mine[k] = mine.get(k, 0) + n
        for bucket, fs in other.fingers.items():
            mine = self.fingers.setdefault(bucket, {})
            for f, n in fs.items():
                mine[f] = mine.get(f, 0) + n
        self.n_notes += other.n_notes
        self.n_miss += other.n_miss
        self.n_replays += other.n_replays
        return self

    def to_dict(self) -> dict:
        curve = lambda c: {str(b): v for b, v in c.items()}
        return {"rates": self.rates, "alt_curve": curve(self.alt_curve), "roll_curve": curve(self.roll_curve),
                "acc_curve": curve(self.acc_curve), "starts": self.starts, "slow_hands": self.slow_hands,
                "notes": self.notes, "fingers": self.fingers,
                "n": [self.n_notes, self.n_miss, self.n_replays]}

    @classmethod
    def from_dict(cls, d: dict) -> "ProfileCounts":
        curve = lambda c: {int(b): list(v) for b, v in c.items()}
        return cls({k: list(v) for k, v in d["rates"].items()}, curve(d["alt_curve"]), curve(d["roll_curve"]),
                   curve(d["acc_curve"]), dict(d["starts"]), dict(d["slow_hands"]), dict(d["notes"]),
                   {b: dict(f) for b, f in d["fingers"].items()}, *d["n"])

    def profile(self) -> PlaystyleProfile:
        def rate(key: str) -> float | None:
            n, k = self.rates[key]
            return k / n if n >= MIN_PAIRS else None

        n_starts = sum(self.starts.values())
        if n_starts >= MIN_PAIRS:   # a tie goes to the left hand
            hand, top = min(self.starts.items(), key=lambda kv: (-kv[1], kv[0]))
            start_hand, start_bias = Hand(hand), top / n_starts
        else:
            start_hand, start_bias = None, None

        n_slow = sum(self.slow_hands.values())
        slow_right = self.slow_hands.get(Hand.R.value, 0) / n_slow if n_slow >= MIN_PAIRS else None

        min_bin_pairs = CEILING_MIN_PAIRS_PLAYER if self.n_replays > 1 else CEILING_MIN_PAIRS_REPLAY
        curve = self.alt_curve
        ceiling = next(
            (b for b in sorted(curve)
             if b >= CEILING_MIN_GAP_MS and curve[b][0] >= min_bin_pairs
             and curve[b][1] / curve[b][0] < CEILING_ALT_RATE),
            None,
        )

        by_density = {}
        for bucket in DensityBucket:
            fingers = self.fingers.get(bucket.value, {})
            presses = sum(fingers.values())
            # main/fast: in-stream pairs ending in the bucket; slow: slow→slow pairs
            by_density[bucket] = DensityProfile(
                note_count    = self.notes.get(bucket.value, 0),
                hand_alt_rate = rate(_BUCKET_ALT.get(bucket, "slow_alt")),
                finger_usage  = {Finger(f): c / presses for f, c in fingers.items()} if presses else {},
            )

        return PlaystyleProfile(
            colour_change_roll_rate  = rate("roll"),
            gap_alt_rate             = rate("gap_alt"),
            slow_alt_rate            = rate("slow_alt"),
            transition_band_alt_rate = rate("band"),
            start_hand               = start_hand,
            start_hand_bias          = start_bias,
            slow_right_hand_share    = slow_right,
            alt_curve                = {b: (c[0], c[1]) for b, c in sorted(self.alt_curve.items())},
            roll_curve               = {b: (c[0], c[1]) for b, c in sorted(self.roll_curve.items())},
            non300_curve             = {b: (c[0], c[1]) for b, c in sorted(self.acc_curve.items())},
            alt_ceiling_ms           = ceiling,
            by_density               = by_density,
            miss_rate                = self.n_miss / self.n_notes if self.n_notes else 0.0,
            replay_count             = self.n_replays,
        )


def build_profile(replays: Iterable[tuple[Sequence[NoteRecord], float]]) -> PlaystyleProfile:
    """
    Build a PlaystyleProfile from one or more replays.

    Each item is (records, mod_rate): the pattern layer output for one replay and
    that replay's mod rate, needed to turn chart gaps into real gaps.
    """
    counts = ProfileCounts()
    for records, mod_rate in replays:
        counts.add_replay(records, mod_rate)
    return counts.profile()


# ---------------------------------------------------------------------------
# Serialisation — JSON-safe dict round trip for stored profiles
# ---------------------------------------------------------------------------

def _curve_to_json(curve: dict[int, tuple[int, int]]) -> dict[str, list[int]]:
    return {str(b): list(v) for b, v in curve.items()}


def _curve_from_json(curve: dict[str, list[int]]) -> dict[int, tuple[int, int]]:
    return {int(b): (v[0], v[1]) for b, v in curve.items()}


def profile_to_dict(p: PlaystyleProfile) -> dict:
    return {
        "colour_change_roll_rate":  p.colour_change_roll_rate,
        "gap_alt_rate":             p.gap_alt_rate,
        "slow_alt_rate":            p.slow_alt_rate,
        "transition_band_alt_rate": p.transition_band_alt_rate,
        "start_hand":               p.start_hand.value if p.start_hand else None,
        "start_hand_bias":          p.start_hand_bias,
        "slow_right_hand_share":    p.slow_right_hand_share,
        "alt_curve":                _curve_to_json(p.alt_curve),
        "roll_curve":               _curve_to_json(p.roll_curve),
        "non300_curve":             _curve_to_json(p.non300_curve),
        "alt_ceiling_ms":           p.alt_ceiling_ms,
        "by_density": {
            b.value: {
                "note_count":    d.note_count,
                "hand_alt_rate": d.hand_alt_rate,
                "finger_usage":  {f.value: u for f, u in d.finger_usage.items()},
            }
            for b, d in p.by_density.items()
        },
        "miss_rate":                p.miss_rate,
        "replay_count":             p.replay_count,
    }


def profile_from_dict(d: dict) -> PlaystyleProfile:
    return PlaystyleProfile(
        colour_change_roll_rate  = d["colour_change_roll_rate"],
        gap_alt_rate             = d["gap_alt_rate"],
        slow_alt_rate            = d["slow_alt_rate"],
        transition_band_alt_rate = d["transition_band_alt_rate"],
        start_hand               = Hand(d["start_hand"]) if d["start_hand"] else None,
        start_hand_bias          = d["start_hand_bias"],
        slow_right_hand_share    = d["slow_right_hand_share"],
        alt_curve                = _curve_from_json(d["alt_curve"]),
        roll_curve               = _curve_from_json(d["roll_curve"]),
        non300_curve             = _curve_from_json(d["non300_curve"]),
        alt_ceiling_ms           = d["alt_ceiling_ms"],
        by_density = {
            DensityBucket(b): DensityProfile(
                note_count    = v["note_count"],
                hand_alt_rate = v["hand_alt_rate"],
                finger_usage  = {Finger(f): u for f, u in v["finger_usage"].items()},
            )
            for b, v in d["by_density"].items()
        },
        miss_rate                = d["miss_rate"],
        replay_count             = d["replay_count"],
    )


# ---------------------------------------------------------------------------
# Label — §4.3
# ---------------------------------------------------------------------------

UNKNOWN_LABEL = "Unknown — insufficient data"


def main_style(p: PlaystyleProfile) -> str | None:
    """Main style per §4.3, first matching rule wins. None if no core metric is available."""
    if (p.colour_change_roll_rate is None and p.gap_alt_rate is None
            and p.transition_band_alt_rate is None):
        return None
    if p.colour_change_roll_rate is not None and p.colour_change_roll_rate >= ROLL_RATE:
        return "Roll"
    if p.gap_alt_rate is not None and p.gap_alt_rate >= FULL_ALT_GAP_ALT:
        return "Full-alt"
    if p.transition_band_alt_rate is not None and p.transition_band_alt_rate < SINGLETAP_BAND_ALT:
        return "Singletap"
    return "Semi-alt"


def _side(hand: Hand) -> str:
    return "left" if hand == Hand.L else "right"


def modifiers(p: PlaystyleProfile, style: str) -> list[str]:
    """Label modifiers per §4.3, in spec order."""
    mods = []

    if (style != "Full-alt" and p.start_hand is not None
            and p.start_hand_bias is not None and p.start_hand_bias >= MAIN_HAND_BIAS):
        mods.append(f"{_side(p.start_hand)}-hand start")

    if (style in ("Semi-alt", "Roll")
            and p.slow_alt_rate is not None and p.slow_alt_rate < SLOW_SINGLETAP_ALT
            and p.slow_right_hand_share is not None):
        if p.slow_right_hand_share >= SLOW_HAND_SHARE:
            mods.append("right-hand singletap on slow")
        elif 1 - p.slow_right_hand_share >= SLOW_HAND_SHARE:
            mods.append("left-hand singletap on slow")

    if (style != "Roll" and p.colour_change_roll_rate is not None
            and p.colour_change_roll_rate >= LIGHT_ROLL_RATE):
        mods.append("light roll")

    main_alt = p.by_density[DensityBucket.MAIN].hand_alt_rate
    fast_alt = p.by_density[DensityBucket.FAST].hand_alt_rate
    if main_alt is not None and fast_alt is not None and main_alt - fast_alt > BURST_DEGRADATION:
        mods.append("rolls fast bursts")

    return mods


def label(p: PlaystyleProfile) -> str:
    """Full label string per §4.3, with the §7 low-quality annotation."""
    style = main_style(p)
    if style is None:
        return UNKNOWN_LABEL
    text = ", ".join([style, *modifiers(p, style)])
    if p.miss_rate > LOW_QUALITY_MISS_RATE:
        text += " [low-quality play]"
    return text
