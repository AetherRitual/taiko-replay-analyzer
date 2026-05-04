"""
Pattern layer for osu!Taiko replay analysis — §3 of docs/playstyle-detection.md.

Turns (replay, beatmap) into a list of NoteRecord, one per scoreable note.
No classification, no aggregate metrics — faithful per-note structured records only.
Layout is not an input: hand assignment is purely physical; layout is a classifier output.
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
from pattern_analysis import _beat_snap, _gap_divisor  # noqa: E402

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


def _snapping_for_note(
    note_time: float,
    beatmap: "BeatmapInfo",
    prev_gap_ms: float | None = None,
    next_gap_ms: float | None = None,
) -> int:
    """
    Return the snapping divisor for a note per §3.2.

    The snapping is the finest subdivision implied by either the note's beat-phase
    or the gap to an adjacent note. Gap context is included unconditionally: for
    large gaps _gap_divisor returns 1, which never overrides a meaningful phase snap.
    """
    tp = beatmap.timing_point_at(note_time)
    if tp is not None:
        beat_len   = tp.beat_len
        phase_snap = _beat_snap(note_time, tp.time, beat_len)
    else:
        raw_bpm    = beatmap.bpm_at(note_time)
        beat_len   = 60000.0 / raw_bpm if raw_bpm > 0 else 500.0
        phase_snap = _beat_snap(note_time, 0.0, beat_len)

    snaps = [phase_snap]
    for gap in (prev_gap_ms, next_gap_ms):
        if gap is not None:
            snaps.append(_gap_divisor(gap, beat_len))
    return max(snaps)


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
    - Fingers only on left side → Hand.L
    - Fingers only on right side → Hand.R
    - Fingers on both sides → Hand.LR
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


# ---------------------------------------------------------------------------
# was_hit_double detection
# ---------------------------------------------------------------------------

# Same-color key pairs per the osr format's KDDK-anchored definitions.
# [PENDING §1a] Two-frame near-simultaneous presses (within 30ms) are not
# detected here — only single-frame simultaneous presses (both bits set in
# one event's new_keys). Covers the vast majority of big-note hits in practice.
_DON_DOUBLE_MASK = KEY_M1 | KEY_K1   # both Don keys in one event
_KAT_DOUBLE_MASK = KEY_M2 | KEY_K2   # both Kat keys in one event


def _was_hit_double(note_kind: str, key_mask: int) -> bool:
    if note_kind == "don":
        return (key_mask & _DON_DOUBLE_MASK) == _DON_DOUBLE_MASK
    if note_kind == "kat":
        return (key_mask & _KAT_DOUBLE_MASK) == _KAT_DOUBLE_MASK
    return False


# ---------------------------------------------------------------------------
# Full pipeline — read_patterns()
# ---------------------------------------------------------------------------

from osu_parser import NOTE_DON, NOTE_KAT  # noqa: E402
from analyzer import _match_hits_to_notes, _filter_gameplay_hits, HIT_MISS  # noqa: E402


def read_patterns(
    replay: "OsrReplay",
    beatmap: "BeatmapInfo",
) -> list[NoteRecord]:
    """
    Turn (replay, beatmap) into a NoteRecord per scoreable note — §3.

    Layout is not a parameter: hand assignment is purely physical (M2/M1→L, K1/K2→R)
    and requires no knowledge of the player's layout. The layout label is a classifier
    output (§4), not a pattern-layer input.

    Steps:
      1. Match hit events to notes via the existing (correct) matcher in analyzer.
      2. For each note: compute snapping, density bucket, finger/hand, stream membership.
      3. Return the record list in note order (same order as beatmap hit objects).
    """
    events  = _filter_gameplay_hits(replay.hit_events)
    results = _match_hits_to_notes(events, beatmap, replay.mods)

    # --- Stream segmentation ---
    note_times = [r.note.time for r in results]
    raw_streams = segment_streams(note_times, beatmap)

    # Build index: note_index → (stream_id, position_within_stream)
    stream_map: dict[int, tuple[int, int]] = {}
    for sid, stream in enumerate(raw_streams):
        for pos, note_idx in enumerate(stream):
            stream_map[note_idx] = (sid, pos)

    # --- Build NoteRecords ---
    records: list[NoteRecord] = []
    for idx, nr in enumerate(results):
        note     = nr.note
        key_mask = nr.key_used   # 0 for miss

        # Snapping — use note chart time (not hit time) per §3.2.
        # Pass gap to adjacent notes so downbeat notes in streams are not
        # mis-labelled as 1/1 slow when their neighbour gap implies 1/4 main.
        prev_gap = note_times[idx] - note_times[idx - 1] if idx > 0 else None
        next_gap = note_times[idx + 1] - note_times[idx] if idx < len(note_times) - 1 else None
        snap   = _snapping_for_note(note.time, beatmap, prev_gap, next_gap)
        bucket = density_bucket(snap)

        # Finger / hand / double
        fps    = resolve_fingers(key_mask)
        double = _was_hit_double(note.kind, key_mask)
        hand   = resolve_hand(fps) if fps else None

        # convenience alias: None on miss and on double-hit
        finger_alias: Finger | None = None
        if len(fps) == 1:
            finger_alias = next(iter(fps))

        # Stream membership
        if idx in stream_map:
            sid, pos    = stream_map[idx]
            stream_len  = len(raw_streams[sid])
            in_stream   = True
            stream_id   = sid
            stream_pos  = pos
            is_first    = (pos == 0)
            is_last     = (pos == stream_len - 1)
        else:
            in_stream   = False
            stream_id   = None
            stream_pos  = 0
            is_first    = False
            is_last     = False

        records.append(NoteRecord(
            time_ms          = note.time,
            color            = note.kind,
            is_big           = note.is_big,
            snapping         = snap,
            density_bucket   = bucket,
            hit_quality      = nr.result,
            offset_ms        = nr.offset,
            was_hit_double   = double,
            fingers_pressed  = fps,
            finger           = finger_alias,
            hand             = hand,
            in_stream        = in_stream,
            stream_id        = stream_id,
            stream_position  = stream_pos,
            is_first_in_stream = is_first,
            is_last_in_stream  = is_last,
        ))

    return records


# ---------------------------------------------------------------------------
# Layout inference — §3.5
# ---------------------------------------------------------------------------

# Confidence threshold for hand-color dominance.
# If one hand hits a given color > this fraction of the time, that's conclusive.
# [PENDING §3.5] This is a starting guess; needs validation against labeled replays.
_LAYOUT_CONFIDENCE = 0.80


def infer_layout(records: list[NoteRecord]) -> Layout:
    """
    [BROKEN — see Phase 2 and §3.5 of docs/playstyle-detection.md]

    This implementation uses hand-color dominance across all hits. It fails for
    non-KDDK players who singletap slow sections with one finger per color: their
    signal is identical to KDDK regardless of true layout.

    Phase 2 will replace this with stream-only finger-usage analysis, where DDKK
    vs KDDK is unambiguous (DDKK Don hits stay on one hand even in streams).

    Do NOT use the return value for layout-label decisions until Phase 2.
    """
    don_l = don_r = kat_l = kat_r = 0
    for rec in records:
        if rec.hand in (None, Hand.LR):
            continue  # skip misses and double-hits [PENDING §1a]
        if rec.color == NOTE_DON:
            if rec.hand == Hand.L:
                don_l += 1
            else:
                don_r += 1
        else:  # kat
            if rec.hand == Hand.L:
                kat_l += 1
            else:
                kat_r += 1

    don_total = don_l + don_r
    kat_total = kat_l + kat_r

    if don_total < 20 or kat_total < 20:
        return Layout.KDDK  # insufficient data

    don_l_frac = don_l / don_total
    kat_r_frac = kat_r / kat_total
    don_r_frac = don_r / don_total
    kat_l_frac = kat_l / kat_total

    if don_l_frac >= _LAYOUT_CONFIDENCE and kat_r_frac >= _LAYOUT_CONFIDENCE:
        return Layout.DDKK
    if don_r_frac >= _LAYOUT_CONFIDENCE and kat_l_frac >= _LAYOUT_CONFIDENCE:
        return Layout.KKDD
    return Layout.KDDK
