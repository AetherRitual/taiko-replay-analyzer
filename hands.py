"""
The two hands compared on the same work — docs/deep-analysis.md §5.

Only alternated stream notes count: both hands then play the same speeds, turn
by turn. Judged by the press meant for each note, so a hand isn't blamed for
misses an earlier mistake caused.
"""
import math
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, field

from analyzer import HIT_100, HIT_300
from pattern_reader import ALWAYS_STREAM_GAP_MS, NoteRecord

HEAVY_NPS = 13.0       # notes per second over the last LOAD_MS that count as load
LOAD_MS   = 10_000.0   # real ms


def note_loads(records: Sequence[NoteRecord], mod_rate: float) -> list[float]:
    """Notes per second (real time) over the LOAD_MS before each note."""
    times = [r.time_ms / mod_rate for r in records]
    return [(i - bisect_left(times, t - LOAD_MS)) / (LOAD_MS / 1000) for i, t in enumerate(times)]


@dataclass
class HandTally:
    n: int = 0            # notes
    bad: int = 0          # of them not pressed as a 300
    timed: int = 0        # pressed in the right colour inside the 100 window
    offset: float = 0.0   # sum of those presses' offsets (real ms)
    silent: int = 0       # times it didn't fire: no press, the other hand before and after

    @property
    def bad_rate(self) -> float | None:
        return self.bad / self.n if self.n else None

    @property
    def mean_offset(self) -> float | None:
        return self.offset / self.timed if self.timed else None

    def add(self, o: "HandTally") -> None:
        self.n += o.n
        self.bad += o.bad
        self.timed += o.timed
        self.offset += o.offset
        self.silent += o.silent


@dataclass
class HandCounts:
    """Tallies per hand, apart under load and otherwise. Counts of several replays add up (merge)."""
    tallies: dict[tuple[str, bool], HandTally] = field(
        default_factory=lambda: {(h, heavy): HandTally() for h in "LR" for heavy in (False, True)})

    def add_replay(self, records: Sequence[NoteRecord], mod_rate: float) -> "HandCounts":
        loads = note_loads(records, mod_rate)
        for i in range(1, len(records)):
            r, before = records[i], records[i - 1]
            if not r.in_stream or r.stream_position == 0 or before.press is None:
                continue
            if (r.time_ms - before.time_ms) / mod_rate > ALWAYS_STREAM_GAP_MS:
                continue
            heavy = loads[i] >= HEAVY_NPS
            if r.press is None:
                after = records[i + 1].press if i + 1 < len(records) and not r.is_last_in_stream else None
                if after is not None and after.hand == before.press.hand:
                    self.tallies["L" if after.hand == "R" else "R", heavy].silent += 1
                continue
            if r.press.hand == before.press.hand:
                continue
            t = self.tallies[r.press.hand, heavy]
            t.n += 1
            t.bad += r.press.result != HIT_300
            if r.press.result in (HIT_300, HIT_100):
                t.timed += 1
                t.offset += r.press.offset_ms
        return self

    def merge(self, other: "HandCounts") -> None:
        for key, t in other.tallies.items():
            self.tallies[key].add(t)

    def hand(self, hand: str, heavy: bool | None = None) -> HandTally:
        """One hand's tally: under load, otherwise, or (None) both together."""
        out = HandTally()
        for (h, load), t in self.tallies.items():
            if h == hand and heavy in (None, load):
                out.add(t)
        return out

    def weaker(self) -> str | None:
        """The hand with the higher share of non-300s."""
        left, right = self.hand("L").bad_rate, self.hand("R").bad_rate
        if left is None or right is None or left == right:
            return None
        return "L" if left > right else "R"

    def ratio(self, hand: str, heavy: bool | None = None) -> float | None:
        """This hand's non-300 rate ÷ the other's."""
        mine, other = self.hand(hand, heavy).bad_rate, self.hand("R" if hand == "L" else "L", heavy).bad_rate
        return mine / other if mine is not None and other else None

    def z(self) -> float:
        """How many standard errors apart the hands' non-300 rates are (+ = the left is worse)."""
        a, b = self.hand("L"), self.hand("R")
        if not a.n or not b.n:
            return 0.0
        p = (a.bad + b.bad) / (a.n + b.n)
        se = math.sqrt(p * (1 - p) * (1 / a.n + 1 / b.n))
        return (a.bad / a.n - b.bad / b.n) / se if se else 0.0

    def to_dict(self) -> dict:
        return {f"{h}{'+' if heavy else ''}": [t.n, t.bad, t.timed, round(t.offset, 3), t.silent]
                for (h, heavy), t in self.tallies.items()}

    @classmethod
    def from_dict(cls, d: dict) -> "HandCounts":
        return cls({(k[0], k.endswith("+")): HandTally(*v) for k, v in d.items()})
