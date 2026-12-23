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

from presses import ExtraPress, Press, meant_presses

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
    SLOW = "slow"   # not stream-linked to either neighbour
    MAIN = "main"   # stream-linked, no linked gap under FAST_GAP_MS
    FAST = "fast"   # stream-linked with real gap < FAST_GAP_MS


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
    snapping: int           # divisor: 1 | 2 | 3 | 4 | 6 | 8 | ...  (informational)
    density_bucket: DensityBucket   # from stream links (§3.2), not snapping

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

    # What was really pressed for it, also on a miss — docs/deep-analysis.md §2
    press: Press | None = None

    # Rhythm of the gap from the previous note: 4 = 1/4 of a beat; None if it fits no snapping (§3.2)
    gap_snap: int | None = None


# ---------------------------------------------------------------------------
# Snapping + density bucketing — §3.2
# ---------------------------------------------------------------------------

# §4.6 thresholds, in real (rate-adjusted) milliseconds.
ALWAYS_STREAM_GAP_MS = 85.0    # set from data: ~99% alt below this at every BPM
NEVER_STREAM_GAP_MS  = 110.0   # set from data: ~50% alt and falling above this
FAST_GAP_MS          = 50.0    # placeholder — no behavioural boundary in data yet

_DIVISORS = [1, 2, 3, 4, 6, 8]

GAP_SNAPS = (1, 2, 3, 4, 6, 8, 12, 16)
GAP_SNAP_TOLERANCE = 0.06


def _beat_snap(note_time: float, tp_time: float, beat_len: float) -> int:
    """
    Return the coarsest divisor N such that the note lands on the 1/N beat grid,
    using the beat phase relative to the active timing point.
    """
    if beat_len <= 0:
        return 4
    beat_phase = (note_time - tp_time) % beat_len
    fraction   = beat_phase / beat_len          # 0.0 – <1.0
    best_div, best_err = 1, float('inf')
    for n in _DIVISORS:
        snapped = round(fraction * n) / n
        err     = abs(fraction - snapped)
        if err < best_err - 1e-9:               # prefer coarser on tie
            best_err = err
            best_div = n
    return best_div


def _gap_divisor(gap_ms: float, beat_len: float) -> int:
    """Divisor from the ratio of beat length to gap (cross-check for burst detection)."""
    if gap_ms <= 0 or beat_len <= 0:
        return 4
    ratio = beat_len / gap_ms
    return min(_DIVISORS, key=lambda d: abs(d - ratio))


def gap_snap(gap_ms: float, beat_len: float) -> int | None:
    """The gap as 1/N of a beat (§3.2); None if it's longer than a beat or fits no snapping."""
    if gap_ms <= 0 or beat_len <= 0:
        return None
    snap = min(GAP_SNAPS, key=lambda n: abs(gap_ms * n / beat_len - 1))
    return snap if abs(gap_ms * snap / beat_len - 1) <= GAP_SNAP_TOLERANCE else None


_SNAP_LABEL: dict[int, str] = {
    1: "1/1", 2: "1/2", 3: "1/3", 4: "1/4", 6: "1/6", 8: "1/8",
}


def snap_label(divisor: int) -> str:
    return _SNAP_LABEL.get(divisor, f"1/{divisor}")


def _beat_grid_at(t: float, beatmap: "BeatmapInfo") -> tuple[float, float]:
    """(timing point time, beat length) of the active uninherited timing point."""
    tp = beatmap.timing_point_at(t)
    if tp is not None:
        return tp.time, tp.beat_len
    raw_bpm = beatmap.bpm_at(t)
    return 0.0, (60000.0 / raw_bpm if raw_bpm > 0 else 500.0)


def is_stream_link(real_gap_ms: float, chart_gap_ms: float, beat_len: float) -> bool:
    """
    Whether two consecutive notes are played at stream speed per §3.2.

    Outside the transition zone the real gap decides alone. Inside it, the chart
    gap's snap decides: 1/3 or finer links, 1/2 or coarser does not.
    """
    if real_gap_ms <= ALWAYS_STREAM_GAP_MS:
        return True
    if real_gap_ms > NEVER_STREAM_GAP_MS:
        return False
    return _gap_divisor(chart_gap_ms, beat_len) >= 3


def density_bucket(closest_linked_gap_ms: float | None) -> DensityBucket:
    """
    Map the real gap to a note's closest linked neighbour to its density bucket
    per §3.2. None means the note is not linked to either neighbour.
    """
    if closest_linked_gap_ms is None:
        return DensityBucket.SLOW
    if closest_linked_gap_ms < FAST_GAP_MS:
        return DensityBucket.FAST
    return DensityBucket.MAIN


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
    tp_time, beat_len = _beat_grid_at(note_time, beatmap)
    snaps = [_beat_snap(note_time, tp_time, beat_len)]
    for gap in (prev_gap_ms, next_gap_ms):
        if gap is not None:
            snaps.append(_gap_divisor(gap, beat_len))
    return max(snaps)


# ---------------------------------------------------------------------------
# Stream segmentation — §3.3
# ---------------------------------------------------------------------------

def segment_streams(links: list[bool]) -> list[list[int]]:
    """
    Partition note indices into streams per §3.3.

    links[i] says whether notes i and i+1 are a stream link (see is_stream_link),
    so there are len(links) + 1 notes. Returns a list of streams, each a list of
    note indices in order. Notes not in any stream are omitted.
    Minimum stream length: 3 notes.
    """
    runs: list[list[int]] = []
    current: list[int] = [0]
    for i, linked in enumerate(links):
        if linked:
            current.append(i + 1)
        else:
            runs.append(current)
            current = [i + 1]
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
from analyzer import _match_hits_to_notes, _filter_gameplay_hits, is_lazer_replay, HIT_MISS  # noqa: E402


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
         Density and streams come from stream links (real gap, snap in the
         transition zone); snapping uses chart time.
      3. Return the record list in note order (same order as beatmap hit objects).
    """
    events  = _filter_gameplay_hits(replay.hit_events)
    results = _match_hits_to_notes(events, beatmap, replay.mods, is_lazer_replay(replay))

    # --- Stream links (§3.2) and segmentation (§3.3) ---
    note_times = [r.note.time for r in results]
    chart_gaps = [b - a for a, b in zip(note_times, note_times[1:])]
    links = [
        is_stream_link(gap / replay.mod_rate, gap, _beat_grid_at(t, beatmap)[1])
        for t, gap in zip(note_times, chart_gaps)
    ]
    raw_streams = segment_streams(links)

    # Build index: note_index → (stream_id, position_within_stream)
    stream_map: dict[int, tuple[int, int]] = {}
    for sid, stream in enumerate(raw_streams):
        for pos, note_idx in enumerate(stream):
            stream_map[note_idx] = (sid, pos)

    presses, _ = _meant(results, events, replay, beatmap)

    # --- Build NoteRecords ---
    records: list[NoteRecord] = []
    for idx, nr in enumerate(results):
        note     = nr.note
        key_mask = nr.key_used   # 0 for miss

        # Snapping — use note chart time (not hit time) per §3.2.
        # Pass gap to adjacent notes so downbeat notes in streams are tagged
        # 1/4 rather than 1/1 when their neighbour gap implies the finer snap.
        prev_gap = note_times[idx] - note_times[idx - 1] if idx > 0 else None
        next_gap = note_times[idx + 1] - note_times[idx] if idx < len(note_times) - 1 else None
        snap   = _snapping_for_note(note.time, beatmap, prev_gap, next_gap)

        # Density — real gap to the closest linked neighbour per §3.2
        linked_gaps = [
            gap / replay.mod_rate
            for gap, linked in ((prev_gap, idx > 0 and links[idx - 1]),
                                (next_gap, idx < len(links) and links[idx]))
            if linked
        ]
        bucket = density_bucket(min(linked_gaps) if linked_gaps else None)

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
            press              = presses[idx],
            gap_snap           = gap_snap(prev_gap, _beat_grid_at(note_times[idx - 1], beatmap)[1]) if idx > 0 else None,
        ))

    return records


def extra_presses(replay: "OsrReplay", beatmap: "BeatmapInfo") -> list[ExtraPress]:
    """The presses meant for no note — docs/deep-analysis.md §2."""
    events = _filter_gameplay_hits(replay.hit_events)
    results = _match_hits_to_notes(events, beatmap, replay.mods, is_lazer_replay(replay))
    return _meant(results, events, replay, beatmap)[1]


def _meant(results, events, replay, beatmap) -> tuple[list[Press | None], list[ExtraPress]]:
    spans = [(o.time, o.end_time) for o in beatmap.hit_objects if o.kind not in (NOTE_DON, NOTE_KAT)]
    return meant_presses(results, events, spans, replay.mod_rate, beatmap.hit_windows(replay.mods))


# infer_layout() removed — see §3.5. Layout is a Phase 2 classifier output.
