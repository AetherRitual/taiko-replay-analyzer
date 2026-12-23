"""
The deep analysis over all of a player's replays — docs/deep-analysis.md §9.

Each replay is boiled down to a PlayMistakes once; add_up() turns a player's
plays into MistakeStats and the places they keep missing. No pygame here.
"""
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from statistics import median

from analyzer import HIT_MISS
from explain import CAUSE_NAMES, MOMENT_GAP_MS, OTHER_PLAYS, PATTERN_NOTES, Cause, Shortcoming, explain
from pattern_reader import NoteRecord
from presses import WRONG, ExtraPress

MIN_CAUSE_PEERS = 3
REPEAT_PLAYS    = 3
REPEAT_SHARE    = 0.5
REPEAT_RECENT   = 2
KNOCK_ON_SHARE  = 0.3    # of the misses, from which recovering is worth working on

_HABITS = {
    Cause.MISREAD: ("You played a pattern that wasn't there, or the same wrong colour again.",
                    "Reading: take a misread place from the list, loop it slowed down until you see the colours, "
                    "then play its practice diff at full speed."),
    Cause.STAMINA: ("It happened under load, with your hits already late or one hand giving up.",
                    "Stamina: play practice diffs of these parts with their full run-up, a few times with short breaks."),
    Cause.TOO_SLOW: ("A note got no press at all.",
                     "Finger speed: short bursts of the rhythms where it happens, a little slower first, every tap even."),
    Cause.HAND_ORDER: ("The hands got in each other's way.",
                       "Hand order: play such parts slowly with strict alternation, starting on the same hand each time."),
    Cause.SLIP: ("Single wrong keys in patterns you otherwise had right.",
                 "Slips are spread out, so there is no part to drill. Keep going at the same rhythm after one: "
                 "a wrong key doesn't shift the notes after it."),
    Cause.TIMING: ("Right keys at the wrong time, or a press too many.",
                   "Timing: play with the hitsounds up and listen for the gap between your hits and the song."),
}


@dataclass(frozen=True)
class PlayMoment:
    start_ms: int                  # song time
    end_ms: int
    cause: Cause                   # judged from this play alone
    misses: int
    wrong: tuple[int, ...] = ()    # times of the wrong colours it started with


@dataclass(frozen=True)
class PlayMistakes:
    """What went wrong in one replay, small enough to keep for thousands of them."""
    notes: int = 0
    knock_on: int = 0
    missed: tuple[int, ...] = ()   # times of the notes missed
    wrong: tuple[int, ...] = ()    # times of the notes pressed in the wrong colour
    moments: tuple[PlayMoment, ...] = ()   # those that cost a miss

    @classmethod
    def of(cls, records: Sequence[NoteRecord], mod_rate: float, extra: Sequence[ExtraPress] = ()) -> "PlayMistakes":
        data = explain(records, mod_rate, extra)
        moments = []
        for m in sorted((m for m in data.moments if m.misses), key=lambda m: m.start_ms):
            start = m.mistakes[0].index
            moments.append(PlayMoment(m.start_ms, m.end_ms, m.cause, m.misses, tuple(
                records[x.index].time_ms for x in m.mistakes
                if x.kind in (WRONG, "swapped") and x.index < start + PATTERN_NOTES)))
        return cls(len(records), data.knock_on,
                   tuple(r.time_ms for r in records if r.hit_quality == HIT_MISS),
                   tuple(r.time_ms for r in records if r.press is not None and r.press.result == WRONG),
                   tuple(moments))

    def to_list(self) -> list:
        return [self.notes, self.knock_on, self.missed, self.wrong,
                [[m.start_ms, m.end_ms, m.cause.value, m.misses, m.wrong] for m in self.moments]]

    @classmethod
    def from_list(cls, d: list) -> "PlayMistakes":
        return cls(d[0], d[1], tuple(d[2]), tuple(d[3]),
                   tuple(PlayMoment(a, b, Cause(c), n, tuple(w)) for a, b, c, n, w in d[4]))


@dataclass
class MistakeStats:
    """Misses by cause over several plays."""
    replays: int = 0
    notes: int = 0
    misses: int = 0
    knock_on: int = 0
    causes: dict[Cause, int] = field(default_factory=dict)   # misses per cause
    moments: dict[Cause, int] = field(default_factory=dict)  # moments per cause

    def add(self, play: PlayMistakes, causes: Sequence[Cause]) -> None:
        """One play, with the cause of each of its moments."""
        self.replays += 1
        self.notes += play.notes
        self.misses += len(play.missed)
        self.knock_on += play.knock_on
        for m, cause in zip(play.moments, causes):
            self.causes[cause] = self.causes.get(cause, 0) + m.misses
            self.moments[cause] = self.moments.get(cause, 0) + 1

    def share(self, cause: Cause) -> float | None:
        """The share of the misses this cause cost."""
        return self.causes.get(cause, 0) / self.misses if self.misses else None

    @property
    def knock_on_share(self) -> float | None:
        return self.knock_on / self.misses if self.misses else None

    @property
    def per_1000(self) -> float | None:
        return 1000 * self.misses / self.notes if self.notes else None

    def to_dict(self) -> dict:
        return {"replays": self.replays, "notes": self.notes, "misses": self.misses, "knock_on": self.knock_on,
                "causes": {c.value: [n, self.moments[c]] for c, n in self.causes.items()}}

    @classmethod
    def from_dict(cls, d: dict) -> "MistakeStats":
        return cls(d["replays"], d["notes"], d["misses"], d["knock_on"],
                   {Cause(c): n for c, (n, _) in d["causes"].items()},
                   {Cause(c): n for c, (_, n) in d["causes"].items()})


@dataclass(frozen=True)
class Place:
    """A place in a map the player keeps missing."""
    replay_md5: str          # the latest play that missed it
    start_ms: int
    end_ms: int
    missed: int              # in this many…
    plays: int               # …of the latest plays
    misses: int
    cause: Cause | None
    date: str                # when the map was last played

    def to_list(self) -> list:
        return [self.replay_md5, self.start_ms, self.end_ms, self.missed, self.plays, self.misses,
                self.cause.value if self.cause else None, self.date]

    @classmethod
    def from_list(cls, d: list) -> "Place":
        return cls(*d[:6], Cause(d[6]) if d[6] else None, d[7])


def judged_causes(play: PlayMistakes, others: Sequence[PlayMistakes]) -> list[Cause]:
    """The causes of a play's moments, with the player's other plays of the map known (§4.1)."""
    wrong_there = {t for o in others for t in o.wrong}
    return [Cause.MISREAD if wrong_there.intersection(m.wrong) else m.cause for m in play.moments]


def _places(plays: Sequence[tuple[str, str, PlayMistakes]], causes: dict[str, list[Cause]]) -> list[Place]:
    """The places kept missing in the plays (replay MD5, date, mistakes) of one map, the newest first."""
    if len(plays) < REPEAT_PLAYS:
        return []
    often = Counter(t for _, _, p in plays for t in set(p.missed))
    runs: list[list[int]] = []
    for t in sorted(t for t, n in often.items() if n >= max(REPEAT_PLAYS, REPEAT_SHARE * len(plays))):
        if runs and t - runs[-1][1] < MOMENT_GAP_MS:
            runs[-1][1] = t
        else:
            runs.append([t, t])
    out = []
    for a, b in runs:
        lost = [sum(a <= t <= b for t in p.missed) for _, _, p in plays]
        if not any(lost[:REPEAT_RECENT]):
            continue
        why = Counter(c for md5, _, p in plays for m, c in zip(p.moments, causes[md5])
                      if m.start_ms <= b and m.end_ms >= a)
        out.append(Place(next(md5 for (md5, _, _), n in zip(plays, lost) if n), a, b, sum(n > 0 for n in lost),
                         len(plays), sum(lost), why.most_common(1)[0][0] if why else None, plays[0][1]))
    return out


def add_up(plays: Sequence[tuple[str, str, str, PlayMistakes]]) -> tuple[dict[str, list[Cause]], list[Place]]:
    """
    From all of a player's plays (replay MD5, beatmap MD5, date, mistakes): the causes
    of each play's moments, and the places they keep missing, latest played first.
    """
    maps: dict[str, list[tuple[str, str, PlayMistakes]]] = defaultdict(list)
    for md5, beatmap, date, play in plays:
        maps[beatmap or md5].append((md5, date, play))       # an unknown map: compared with nothing
    causes: dict[str, list[Cause]] = {}
    places = []
    for same in maps.values():
        same = sorted(reversed(same), key=lambda p: p[1], reverse=True)    # the newest first, the last added first
        for md5, _, play in same:
            others = [p for m, _, p in same[:OTHER_PLAYS + 1] if m != md5][:OTHER_PLAYS]
            causes[md5] = judged_causes(play, others)
        places += _places(same[:OTHER_PLAYS], causes)
    places.sort(key=lambda p: -p.misses)
    places.sort(key=lambda p: p.date, reverse=True)
    return causes, places


def habits(stats: MistakeStats, peers: Sequence[MistakeStats]) -> list[Shortcoming]:
    """What to work on over all plays: the costliest causes, next to other players'."""
    def theirs(get) -> str:
        values = [v for p in peers if (v := get(p)) is not None]
        return f" Other players: {median(values):.0%} of theirs." if len(values) >= MIN_CAUSE_PEERS else ""
    out = []
    for cause, n in sorted(stats.causes.items(), key=lambda c: -c[1])[:3]:
        what, advice = _HABITS[cause]
        out.append(Shortcoming(CAUSE_NAMES[cause], f"{stats.share(cause):.0%} of your misses, in "
                               f"{stats.moments[cause]:,} {'moment' if stats.moments[cause] == 1 else 'moments'}. {what}"
                               + theirs(lambda p: p.share(cause)), advice, n))
    if stats.misses and stats.knock_on_share >= KNOCK_ON_SHARE:
        out.append(Shortcoming(
            "Recovering", f"{stats.knock_on_share:.0%} of your misses came after a mistake, with the right key in time."
                          + theirs(lambda p: p.knock_on_share),
            "After a skipped note you stay one note behind until a longer gap; one extra tap puts you back on. "
            "After a press too many, leave one note out.", stats.knock_on))
    return out
