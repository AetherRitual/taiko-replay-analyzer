"""Analyze a Taiko replay: match hits to notes (spec §2.1), timing stats and accuracy problems (§5.3)."""
import bisect
import math
from dataclasses import dataclass
from typing import List, Optional, Dict, Tuple

from osr_parser import OsrReplay, HitEvent, KEY_M1, KEY_M2, KEY_K1, KEY_K2, DON_MASK, KAT_MASK
from osu_parser import BeatmapInfo, HitObject, NOTE_DON, NOTE_KAT, NOTE_ROLL, NOTE_SPIN

# ---------------------------------------------------------------------------
# Hit results
# ---------------------------------------------------------------------------

HIT_300  = "300"
HIT_100  = "100"
HIT_MISS = "miss"

# A big note's second key must come less than this many ms after the first (osu! wiki)
BIG_NOTE_WINDOW = 30
LAZER_REPLAY_VERSION = 30000000   # osu!lazer writes replay versions from here up


@dataclass
class NoteResult:
    note: HitObject
    result: str            # HIT_300, HIT_100, HIT_MISS
    offset: float          # hit_time - note_time in ms (+ = late, - = early); NaN for miss
    hit_time: int          # actual hit time; -1 for miss
    key_used: int          # new_keys bitmask of the triggering hit event; 0 for miss
    note_index: int        # index in the hit_objects list

    @property
    def is_miss(self):
        return self.result == HIT_MISS

    @property
    def is_good(self):
        return self.result == HIT_100

    @property
    def is_great(self):
        return self.result == HIT_300


@dataclass
class ProblemSection:
    start_ms: int
    end_ms: int
    kind: str              # "miss_cluster", "hundred_cluster", "high_ur", "timing_drift",
                           # "alt_break", "off_style"
    description: str
    severity: float        # 0-1


@dataclass
class AnalysisResult:
    note_results: List[NoteResult]
    ur: float                       # unstable rate (std_dev * 10), frame-resolution
    ur_corrected: float             # UR with frame-quantization noise removed (estimate)
    mean_offset: float              # average offset of 300s in ms
    early_rate: float               # fraction of 300s that are early
    local_ur: List[Tuple[int, float]]  # (note_index, running_ur over last 30 hits)
    problems: List[ProblemSection]
    section_stats: List[Dict]       # per-section breakdown


# ---------------------------------------------------------------------------
# Core analysis
# ---------------------------------------------------------------------------

def _is_don_key(k: int) -> bool:
    return bool(k & DON_MASK)   # M1 or K1

def _is_kat_key(k: int) -> bool:
    return bool(k & KAT_MASK)   # M2 or K2

def _key_side(k: int) -> str:
    """
    'L', 'R', or 'LR' for big notes.
    Layout (KDDK-family, left → right):
      Left side  = M2 (outer-left Kat) | M1 (inner-left Don)
      Right side = K1 (inner-right Don) | K2 (outer-right Kat)
    """
    left  = bool(k & (KEY_M1 | KEY_M2))
    right = bool(k & (KEY_K1 | KEY_K2))
    if left and right:
        return "LR"
    if left:
        return "L"
    return "R"

def _key_type(k: int) -> str:
    """'don', 'kat', 'mixed', or 'big_don'/'big_kat'."""
    has_don = bool(k & DON_MASK)
    has_kat = bool(k & KAT_MASK)
    if has_don and has_kat:
        return "mixed"
    if has_don:
        both = bool(k & KEY_M1) and bool(k & KEY_K1)
        return "big_don" if both else "don"
    if has_kat:
        both = bool(k & KEY_M2) and bool(k & KEY_K2)
        return "big_kat" if both else "kat"
    return "none"


def _filter_gameplay_hits(events: List[HitEvent]) -> List[HitEvent]:
    """Keep only hit events at t>=0 (actual gameplay, not warm-up)."""
    # Also merge near-simultaneous same-type presses for big note detection
    gameplay = [e for e in events if e.t >= -200]  # small margin for early starts
    return gameplay


def is_lazer_replay(replay: OsrReplay) -> bool:
    """Recorded by osu!lazer, which judges a little differently (spec §2.1)."""
    return replay.version >= LAZER_REPLAY_VERSION


def _match_hits_to_notes(events: List[HitEvent], beatmap: BeatmapInfo,
                         mods: int = 0, lazer: bool = False) -> List[NoteResult]:
    """
    Judge the replay as osu!stable taiko does (spec §2.1). Presses go, in time order,
    to the earliest note not yet judged: a wrong colour is a miss, and so is a press
    inside the miss window but outside the 100 window, early or late. A note still
    waiting when its late miss window passes is a miss. Don + kat in one frame does
    nothing, presses during drumrolls/dendens go to them, and a big note's second
    key less than BIG_NOTE_WINDOW ms later belongs to that note.

    `lazer` judges as osu!lazer does: a note is missed once its late 100 window
    passes, so a later press goes on to the next note, and only the first press in
    a frame (same ms) hits a note.
    """
    great_ms, good_ms, miss_ms = beatmap.hit_windows(mods)
    notes = [n for n in beatmap.hit_objects if n.kind in (NOTE_DON, NOTE_KAT)]
    spans = [(o.time, o.end_time) for o in beatmap.hit_objects if o.kind in (NOTE_ROLL, NOTE_SPIN)]
    span_starts = [a for a, _ in spans]
    judged: List[Optional[tuple]] = [None] * len(notes)   # (result, event) per note
    nxt = 0
    big_hit: Optional[tuple] = None   # (time, colour) of a big note hit with one key
    last_hit_t = None                 # time of the last press that judged a note

    for ev in events:  # chronological
        kt = _key_type(ev.new_keys)
        if kt in ("none", "mixed"):
            continue   # don + kat in one frame does nothing
        colour = NOTE_DON if kt in ("don", "big_don") else NOTE_KAT

        # Notes whose late miss window (lazer: 100 window) has passed are misses
        while nxt < len(notes) and (ev.t - notes[nxt].time > miss_ms
                                    or lazer and ev.t - notes[nxt].time >= good_ms):
            if judged[nxt] is None:
                judged[nxt] = (HIT_MISS, None)
            nxt += 1

        if big_hit is not None and ev.t - big_hit[0] < BIG_NOTE_WINDOW and colour == big_hit[1]:
            big_hit = None
            continue   # the big note's second key
        if lazer and ev.t == last_hit_t:
            continue   # the note hit in this frame takes it
        k = bisect.bisect_right(span_starts, ev.t) - 1
        if k >= 0 and ev.t <= spans[k][1]:
            continue   # a drumroll or denden takes it
        if nxt >= len(notes):
            continue
        note = notes[nxt]
        offset = ev.t - note.time
        if offset < -miss_ms:
            continue   # too early to count for anything

        if colour != note.kind:
            result = HIT_MISS
        elif abs(offset) < great_ms:
            result = HIT_300
        elif abs(offset) < good_ms:
            result = HIT_100
        else:
            result = HIT_MISS
        judged[nxt] = (result, ev)
        last_hit_t = ev.t
        if note.is_big and result != HIT_MISS and kt in ("don", "kat"):
            big_hit = (ev.t, colour)
        nxt += 1

    results = []
    for idx, note in enumerate(notes):
        result, ev = judged[idx] or (HIT_MISS, None)
        if result == HIT_MISS:
            results.append(NoteResult(note, HIT_MISS, float("nan"), -1, 0, idx))
        else:
            results.append(NoteResult(note, result, ev.t - note.time, ev.t, ev.new_keys, idx))
    return results


def _compute_ur(results: List[NoteResult]) -> Tuple[float, float]:
    """Return (ur, mean_offset) from all hit 300s."""
    offsets = [r.offset for r in results if r.result == HIT_300 and not math.isnan(r.offset)]
    if len(offsets) < 2:
        return 0.0, 0.0
    mean = sum(offsets) / len(offsets)
    variance = sum((x - mean) ** 2 for x in offsets) / len(offsets)
    return math.sqrt(variance) * 10.0, mean


def _compute_local_ur(results: List[NoteResult], window: int = 30) -> List[Tuple[int, float]]:
    """Running UR over a sliding window of `window` 300 hits."""
    great_offsets = [(r.note_index, r.offset) for r in results
                     if r.result == HIT_300 and not math.isnan(r.offset)]
    if len(great_offsets) < 2:
        return []

    local_ur = []
    for i in range(len(great_offsets)):
        start = max(0, i - window + 1)
        window_data = [o for _, o in great_offsets[start:i + 1]]
        if len(window_data) < 2:
            local_ur.append((great_offsets[i][0], 0.0))
            continue
        mean = sum(window_data) / len(window_data)
        var = sum((x - mean) ** 2 for x in window_data) / len(window_data)
        local_ur.append((great_offsets[i][0], math.sqrt(var) * 10.0))
    return local_ur


# ---------------------------------------------------------------------------
# Accuracy problems (spec §5.3)
# ---------------------------------------------------------------------------

def _find_problems(results: List[NoteResult], ur: float, mean_offset: float) -> List[ProblemSection]:
    problems = []

    # 1. Miss clusters (2+ misses within 4 seconds)
    misses = [r for r in results if r.is_miss]
    for i in range(len(misses)):
        cluster = [misses[i]]
        for j in range(i + 1, len(misses)):
            if misses[j].note.time - misses[i].note.time <= 4000:
                cluster.append(misses[j])
            else:
                break
        if len(cluster) >= 2:
            start = cluster[0].note.time
            end = cluster[-1].note.time
            if not any(p.start_ms == start for p in problems):
                problems.append(ProblemSection(
                    start, end, "miss_cluster",
                    f"{len(cluster)} misses in {(end-start)/1000:.1f}s",
                    min(1.0, len(cluster) / 5.0)
                ))

    # 2. 100-clusters (3+ goods within 2 seconds)
    goods = [r for r in results if r.is_good]
    for i in range(len(goods)):
        cluster = [goods[i]]
        for j in range(i + 1, len(goods)):
            if goods[j].note.time - goods[i].note.time <= 2000:
                cluster.append(goods[j])
            else:
                break
        if len(cluster) >= 3:
            start = cluster[0].note.time
            end = cluster[-1].note.time
            if not any(p.start_ms == start for p in problems):
                problems.append(ProblemSection(
                    start, end, "hundred_cluster",
                    f"{len(cluster)} 100s in {(end-start)/1000:.1f}s - timing issues",
                    0.5
                ))

    # 3. High local UR spikes (detected during local_ur computation)
    local_ur = _compute_local_ur(results)
    if local_ur:
        avg_ur = sum(u for _, u in local_ur) / len(local_ur)
        spike_threshold = max(ur * 1.8, avg_ur * 2.2, 12.0)
        i = 0
        while i < len(local_ur):
            ni, u = local_ur[i]
            if u > spike_threshold:
                # Find extent of spike
                j = i
                while j < len(local_ur) and local_ur[j][1] > spike_threshold:
                    j += 1
                start_note = results[local_ur[i][0]].note.time
                end_note = results[local_ur[min(j, len(local_ur)-1)][0]].note.time
                problems.append(ProblemSection(
                    start_note, end_note, "high_ur",
                    f"UR spike: {u:.1f} (avg {avg_ur:.1f})",
                    min(1.0, u / (spike_threshold * 2))
                ))
                i = j + 1
            else:
                i += 1

    # 4. Consistent timing offset
    if abs(mean_offset) > 8:
        direction = "late" if mean_offset > 0 else "early"
        problems.append(ProblemSection(
            0, results[-1].note.time if results else 0,
            "timing_drift",
            f"Consistently hitting {direction} by {abs(mean_offset):.1f}ms avg",
            min(1.0, abs(mean_offset) / 30.0)
        ))

    # Sort by time
    problems.sort(key=lambda p: p.start_ms)
    return problems


# ---------------------------------------------------------------------------
# Section stats
# ---------------------------------------------------------------------------

def _compute_section_stats(results: List[NoteResult], beatmap: BeatmapInfo, n_sections: int = 8):
    if not results:
        return []
    start_t = results[0].note.time
    end_t = results[-1].note.time
    if end_t == start_t:
        return []
    section_len = (end_t - start_t) / n_sections
    stats = []
    for i in range(n_sections):
        s = start_t + i * section_len
        e = s + section_len
        sect = [r for r in results if s <= r.note.time < e]
        if not sect:
            continue
        hits_300 = sum(1 for r in sect if r.is_great)
        hits_100 = sum(1 for r in sect if r.is_good)
        misses   = sum(1 for r in sect if r.is_miss)
        offsets  = [r.offset for r in sect if r.is_great and not math.isnan(r.offset)]
        sec_ur = 0.0
        if len(offsets) >= 2:
            mean = sum(offsets) / len(offsets)
            sec_ur = math.sqrt(sum((x-mean)**2 for x in offsets)/len(offsets)) * 10
        stats.append({
            "start": s, "end": e,
            "n300": hits_300, "n100": hits_100, "nmiss": misses,
            "ur": sec_ur,
            "acc": (hits_300 + 0.5*hits_100) / max(1, len(sect)) * 100,
        })
    return stats


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def analyze(replay: OsrReplay, beatmap: BeatmapInfo) -> AnalysisResult:
    events = _filter_gameplay_hits(replay.hit_events)
    results = _match_hits_to_notes(events, beatmap, replay.mods, is_lazer_replay(replay))
    ur, mean_offset = _compute_ur(results)
    local_ur = _compute_local_ur(results)
    early_rate = sum(1 for r in results if r.is_great and r.offset < 0) / max(1, len([r for r in results if r.is_great]))
    problems = _find_problems(results, ur, mean_offset)
    section_stats = _compute_section_stats(results, beatmap)

    # Corrected UR: subtract frame-quantization noise (~4.8ms sd @ 60fps) in quadrature
    quant_sd = 16.67 / math.sqrt(12)
    measured_sd = ur / 10.0
    corr_sd = math.sqrt(max(0.0, measured_sd**2 - quant_sd**2))
    ur_corrected = corr_sd * 10.0

    return AnalysisResult(
        note_results=results,
        ur=ur,
        ur_corrected=ur_corrected,
        mean_offset=mean_offset,
        early_rate=early_rate,
        local_ur=local_ur,
        problems=problems,
        section_stats=section_stats,
    )


def analyze_portable(replay: OsrReplay) -> AnalysisResult:
    """
    A replay without its beatmap (portable mode): nothing is judged. The viewer
    still shows the key presses (Key Overlay, key usage).
    """
    return AnalysisResult(note_results=[], ur=0.0, ur_corrected=0.0, mean_offset=0.0, early_rate=0.0,
                          local_ur=[], problems=[], section_stats=[])
