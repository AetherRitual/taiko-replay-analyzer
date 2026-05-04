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
