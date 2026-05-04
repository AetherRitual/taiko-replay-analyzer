"""
Pattern layer for osu!Taiko replay analysis — §3 of docs/playstyle-detection.md.

Turns (replay, beatmap, layout) into a list of NoteRecord, one per scoreable note.
No classification, no aggregate metrics — faithful per-note structured records only.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from osr_parser import OsrReplay
    from osu_parser import BeatmapInfo


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class Finger(str, Enum):
    """Physical key position, left-to-right."""
    M2 = "M2"   # outer-left
    M1 = "M1"   # inner-left
    K1 = "K1"   # inner-right
    K2 = "K2"   # outer-right


class Hand(str, Enum):
    L  = "L"
    R  = "R"
    LR = "LR"   # both hands (double-hit)


class DensityBucket(str, Enum):
    SLOW = "slow"   # 1/1, 1/2
    MAIN = "main"   # 1/3, 1/4
    FAST = "fast"   # 1/6, 1/8, finer


class Layout(str, Enum):
    """Key-to-color mapping (physical key order M2/M1/K1/K2 left-to-right)."""
    KDDK = "KDDK"   # Kat Don Don Kat  (most common)
    DDKK = "DDKK"   # Don Don Kat Kat
    KKDD = "KKDD"   # Kat Kat Don Don


# ---------------------------------------------------------------------------
# NoteRecord — §3.1
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class NoteRecord:
    """
    Per-note structured record produced by the pattern layer.

    fingers_pressed is the canonical key record:
      - empty frozenset  → miss
      - single-element   → normal hit
      - two-element      → double-key hit (was_hit_double=True)

    finger is a convenience alias for the single-key case:
      - None on miss
      - None on double-hit (iterate fingers_pressed instead)
      - the single Finger value on normal hits

    Downstream code that must handle double-hits correctly (e.g. finger_usage
    per §4.2) must use fingers_pressed, not finger.
    """
    # Chart position
    time_ms: int
    color: str              # "don" | "kat"
    is_big: bool

    # Rhythm
    snapping: int           # divisor: 1 | 2 | 3 | 4 | 6 | 8 | ...
    density_bucket: DensityBucket

    # Hit result
    hit_quality: str        # "300" | "100" | "miss"
    offset_ms: float        # signed ms (+ = late); float("nan") for miss
    was_hit_double: bool    # both same-color keys fired in one frame

    # Key usage — see class docstring for semantics
    fingers_pressed: frozenset[Finger]
    finger: Finger | None   # convenience; None on miss and double-hit

    # Hand — derived from fingers_pressed + layout per §3.4
    hand: Hand | None       # None on miss

    # Stream membership — §3.3
    in_stream: bool
    stream_id: int | None
    stream_position: int    # 0-indexed within stream; 0 when not in stream
    is_first_in_stream: bool
    is_last_in_stream: bool


# ---------------------------------------------------------------------------
# Snapping + density bucketing — §3.2
# ---------------------------------------------------------------------------

# Reuse the beat-snap implementation from pattern_analysis — it is correct.
from pattern_analysis import _beat_snap  # noqa: E402

_SNAP_LABEL: dict[int, str] = {
    1: "1/1", 2: "1/2", 3: "1/3", 4: "1/4", 6: "1/6", 8: "1/8",
}

_SLOW_DIVISORS = frozenset({1, 2})
_MAIN_DIVISORS = frozenset({3, 4})
# 6, 8, and anything finer → fast


def snap_label(divisor: int) -> str:
    return _SNAP_LABEL.get(divisor, f"1/{divisor}")


def density_bucket(divisor: int) -> DensityBucket:
    """Map a snapping divisor to its density bucket per §3.2."""
    if divisor in _SLOW_DIVISORS:
        return DensityBucket.SLOW
    if divisor in _MAIN_DIVISORS:
        return DensityBucket.MAIN
    return DensityBucket.FAST


def _snapping_for_note(note_time: float, beatmap: "BeatmapInfo") -> int:
    """Return the snapping divisor for a note using its active timing point."""
    tp = beatmap.timing_point_at(note_time)
    if tp is not None:
        return _beat_snap(note_time, tp.time, tp.beat_len)
    # No timing point found — fall back to quarter-note assumption
    raw_bpm = beatmap.bpm_at(note_time)
    beat_len = 60000.0 / raw_bpm if raw_bpm > 0 else 500.0
    return _beat_snap(note_time, 0.0, beat_len)


# ---------------------------------------------------------------------------
# Stream segmentation — §3.3
# ---------------------------------------------------------------------------

def _stream_gap_threshold(note_time: float, beatmap: "BeatmapInfo") -> float:
    """Max allowed gap (ms) between consecutive notes inside a stream."""
    bpm = beatmap.bpm_at(note_time)
    if bpm > 0:
        return 60000.0 / bpm / 4.0 + 5.0
    return 155.0  # ~90 BPM fallback


def segment_streams(note_times_ms: list[int], beatmap: "BeatmapInfo") -> list[list[int]]:
    """
    Partition note indices into streams per §3.3.

    Returns a list of streams, each stream being a list of note indices
    (into note_times_ms) in order. Notes not in any stream are omitted.
    Minimum stream length: 3 notes.
    """
    if len(note_times_ms) < 2:
        return []

    # Build runs: groups of consecutive notes within the gap threshold
    runs: list[list[int]] = []
    current: list[int] = [0]
    for i in range(1, len(note_times_ms)):
        gap = note_times_ms[i] - note_times_ms[i - 1]
        threshold = _stream_gap_threshold(note_times_ms[i - 1], beatmap)
        if gap <= threshold:
            current.append(i)
        else:
            runs.append(current)
            current = [i]
    runs.append(current)

    return [r for r in runs if len(r) >= 3]


# ---------------------------------------------------------------------------
# Hand / finger resolution — §3.4
# ---------------------------------------------------------------------------

from osr_parser import KEY_M1, KEY_M2, KEY_K1, KEY_K2  # noqa: E402

_BIT_TO_FINGER: dict[int, Finger] = {
    KEY_M2: Finger.M2,
    KEY_M1: Finger.M1,
    KEY_K1: Finger.K1,
    KEY_K2: Finger.K2,
}

# Which fingers belong to each hand (layout-independent — purely physical position)
_LEFT_FINGERS  = frozenset({Finger.M2, Finger.M1})
_RIGHT_FINGERS = frozenset({Finger.K1, Finger.K2})


def resolve_fingers(key_mask: int) -> frozenset[Finger]:
    """
    Convert a key bitmask to the set of Fingers pressed.
    Returns empty frozenset for mask 0 (miss).
    """
    return frozenset(f for bit, f in _BIT_TO_FINGER.items() if key_mask & bit)


def resolve_hand(fingers: frozenset[Finger]) -> Hand | None:
    """
    Derive hand from the set of fingers pressed.

    - Empty set (miss) → None
    - Single finger on left  → Hand.L
    - Single finger on right → Hand.R
    - Any two-finger combination → Hand.LR (was_hit_double covers same-color pairs;
      mixed-color simultaneous presses are treated the same way)
    """
    if not fingers:
        return None
    left  = fingers & _LEFT_FINGERS
    right = fingers & _RIGHT_FINGERS
    if left and right:
        return Hand.LR
    if left:
        return Hand.L
    return Hand.R
