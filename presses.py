"""
Which key press was meant for which note — docs/deep-analysis.md §2.

The game judges presses in order, so one skipped note can turn the next right
presses into misses. This lines the presses up with the notes as they were
meant instead, so every note gets what was really done for it: a press (right or
wrong colour, on time or not) or none.
"""
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

from analyzer import DON_MASK, HIT_100, HIT_300, NoteResult
from osr_parser import KEY_K1, KEY_K2, KEY_M1, KEY_M2, HitEvent
from osu_parser import NOTE_DON, NOTE_KAT

WRONG, OFF_TIME = "wrong colour", "off time"

REACH_MS      = 130.0   # real ms: a press further from a note than this isn't for it
TIME_SCALE_MS = 60.0    # real ms of error that costs as much as a wrong colour
UNPAIRED_COST = 1.3     # a note without a press, or a press without a note
SECOND_KEY_MS = 30      # song ms: a big note's second key (as analyzer.BIG_NOTE_WINDOW)
ANCHOR_NOTES  = 4       # notes hit 300 on each side of a doubtful part that tie it to the rest


@dataclass(frozen=True)
class Press:
    """The press meant for a note."""
    key: int           # KEY_M1, KEY_M2, KEY_K1 or KEY_K2
    offset_ms: float   # real ms, + = late
    result: str        # HIT_300 | HIT_100 by its timing alone, or WRONG | OFF_TIME

    @property
    def hand(self) -> str:
        return "L" if self.key & (KEY_M1 | KEY_M2) else "R"


@dataclass(frozen=True)
class ExtraPress:
    """A press no note was there for."""
    time_ms: float     # song time
    key: int


def _single_presses(events: Sequence[HitEvent], spans: Sequence[tuple[float, float]],
                    big_times: Sequence[float], rate: float) -> list[tuple[float, str, int]]:
    """(time, colour, key) of every press outside drumrolls and dendens, without big notes' second keys."""
    out: list[tuple[float, str, int]] = []
    starts = [a for a, _ in spans]
    reach = REACH_MS * rate
    for e in events:
        k = bisect_right(starts, e.t) - 1
        if k >= 0 and e.t <= spans[k][1]:
            continue
        for bit in (KEY_M2, KEY_M1, KEY_K1, KEY_K2):
            if not e.new_keys & bit:
                continue
            colour = NOTE_DON if bit & DON_MASK else NOTE_KAT
            if out and out[-1][1] == colour and e.t - out[-1][0] < SECOND_KEY_MS:
                j = bisect_left(big_times, e.t - reach)
                if j < len(big_times) and big_times[j] <= e.t + reach:
                    continue
            out.append((e.t, colour, bit))
    return out


def _align(notes: Sequence[tuple[float, str]], presses: Sequence[tuple[float, str, int]],
           rate: float) -> list[int | None]:
    """
    The press index for each note (None: no press), in order, at the least total
    cost: |time error| / TIME_SCALE_MS, + 1 for a wrong colour, UNPAIRED_COST for
    every note or press left over.
    """
    reach, scale = REACH_MS * rate, TIME_SCALE_MS * rate
    times = [p[0] for p in presses]
    n, m = len(notes), len(presses)
    inf = float("inf")
    # cost[j]: the cheapest way to have dealt with the notes so far and j presses
    cost = {j: j * UNPAIRED_COST for j in range((bisect_right(times, notes[0][0] + reach) if n else m) + 1)}
    steps: list[dict[int, int]] = [{}]        # per note: 0 paired, 1 note left over, 2 press left over
    for i, (t, colour) in enumerate(notes):
        lo = min(bisect_left(times, t - reach), max(cost))
        hi = m if i == n - 1 else max(lo, bisect_right(times, notes[i + 1][0] + reach))
        new: dict[int, float] = {}
        step: dict[int, int] = {}
        for j in range(lo, hi + 1):
            best, how = cost.get(j, inf) + UNPAIRED_COST, 1
            if j > 0:
                error = abs(times[j - 1] - t)
                if error <= reach:
                    c = cost.get(j - 1, inf) + error / scale + (presses[j - 1][1] != colour)
                    if c < best:
                        best, how = c, 0
                c = new.get(j - 1, inf) + UNPAIRED_COST
                if c < best:
                    best, how = c, 2
            new[j], step[j] = best, how
        cost = new
        steps.append(step)
    out: list[int | None] = [None] * n
    i, j = n, m
    while i > 0:
        how = steps[i].get(j, 1)
        if how == 2:
            j -= 1
            continue
        if how == 0:
            j -= 1
            out[i - 1] = j
        i -= 1
    return out


def meant_presses(results: Sequence[NoteResult], events: Sequence[HitEvent], spans: Sequence[tuple[float, float]],
                  rate: float, windows: tuple[float, float, float]) -> tuple[list[Press | None], list[ExtraPress]]:
    """
    The press meant for each judged note (None: no press) and the presses between
    the first and last note that were meant for none. Only parts with a 100 or a
    miss are lined up: elsewhere the game's own pairing is right.
    """
    great, good, _ = windows
    presses = _single_presses(events, spans, [r.note.time for r in results if r.note.is_big], rate)
    index = {(t, key): i for i, (t, _, key) in enumerate(presses)}

    def game_press(r: NoteResult) -> int | None:
        if r.result != HIT_300:
            return None
        return next((i for bit in (KEY_M2, KEY_M1, KEY_K1, KEY_K2)
                     if r.key_used & bit and (i := index.get((r.hit_time, bit))) is not None), None)

    pairs = [game_press(r) for r in results]
    n = len(results)
    doubtful = [i for i in range(n) if pairs[i] is None]
    parts: list[list[int]] = []   # [first, last] notes to line up again
    for i in doubtful:
        a, b = max(0, i - ANCHOR_NOTES), min(n - 1, i + ANCHOR_NOTES)
        if parts and a <= parts[-1][1] + 1:
            parts[-1][1] = b
        else:
            parts.append([a, b])
    for a, b in parts:
        lo = pairs[a - 1] + 1 if a > 0 else bisect_left(presses, (results[a].note.time - REACH_MS * rate,))
        hi = pairs[b + 1] if b + 1 < n else bisect_right(presses, (results[b].note.time + REACH_MS * rate, "~"))
        found = _align([(r.note.time, r.note.kind) for r in results[a:b + 1]], presses[lo:hi], rate)
        pairs[a:b + 1] = [None if k is None else lo + k for k in found]

    out: list[Press | None] = []
    for r, k in zip(results, pairs):
        if k is None:
            out.append(None)
            continue
        t, colour, key = presses[k]
        off = t - r.note.time
        result = (WRONG if colour != r.note.kind else HIT_300 if abs(off) < great
                  else HIT_100 if abs(off) < good else OFF_TIME)
        out.append(Press(key, off / rate, result))
    used = {k for k in pairs if k is not None}
    first, last = (results[0].note.time, results[-1].note.time) if results else (0, -1)
    extra = [ExtraPress(t, key) for k, (t, _, key) in enumerate(presses) if k not in used and first <= t <= last]
    return out, extra
