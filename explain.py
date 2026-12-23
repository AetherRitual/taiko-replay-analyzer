"""
Deep analysis: what went wrong in a play and why, in words — docs/deep-analysis.md.

Input: the play's note records (with the press meant for each note), its extra
presses, the player's stored playstyle and hands, and their other plays of the
map. No pygame here.
"""
import math
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from statistics import fmean, median

from analyzer import HIT_100, HIT_300, HIT_MISS
from classifier import PlaystyleProfile
from hands import HEAVY_NPS, HandCounts, note_loads
from pattern_reader import ALWAYS_STREAM_GAP_MS, NoteRecord
from presses import OFF_TIME, WRONG, ExtraPress

CHAIN_MS       = 3000.0
MOMENT_GAP_MS  = 1000.0
TIMING_100S    = 4
TIMING_SPAN_MS = 2000.0
PATTERN_NOTES  = 5
SIGN_MS        = 5000.0
SIGN_HITS      = 10
LATE_BOTH_MS   = 6.0
LATE_HAND_MS   = 8.0
HAND_GAP       = 0.10
HARD_SPEED     = 1.5
ONE_SIDED      = 0.75
OTHER_PLAYS    = 10
HAND_Z         = 2.0
HARD_MIN_NOTES = 1000   # notes the speed curve needs in a bin for "a speed you struggle with"

HAND_NAMES = {"L": "left", "R": "right"}


class Cause(str, Enum):
    MISREAD = "misread"
    STAMINA = "stamina"
    TOO_SLOW = "too slow"
    HAND_ORDER = "hand order"
    SLIP = "slip"
    TIMING = "timing"


CAUSE_NAMES = {
    Cause.MISREAD: "Misread", Cause.STAMINA: "Stamina", Cause.TOO_SLOW: "Finger too slow",
    Cause.HAND_ORDER: "Hands out of order", Cause.SLIP: "Finger slip", Cause.TIMING: "Timing",
}

ADVICE = {
    Cause.MISREAD: "Reading: loop this part slowed down and follow the colours until you see the pattern, "
                   "then play the practice diff at full speed.",
    Cause.STAMINA: "Stamina: play the practice diff with its full run-up, a few times with short breaks. "
                   "Stay loose; once you tense up, stop.",
    Cause.TOO_SLOW: "Finger speed: practise this rhythm in short bursts, a little slower first, every tap even.",
    Cause.HAND_ORDER: "Hand order: play it slowly with strict alternation, so it always starts on the same hand.",
    Cause.SLIP: "A one-off: no need to drill it unless it comes back. A wrong key doesn't shift the notes after it, "
                "so keep going at the same rhythm.",
    Cause.TIMING: "Timing: play it with the hitsounds up and listen for the gap between your hit and the song.",
}


@dataclass(frozen=True)
class Mistake:
    kind: str                   # WRONG | OFF_TIME | "swapped" | "skipped" | "extra press"
    index: int                  # the note (for an extra press: the next note)
    hand: str | None            # "L" / "R": the hand at fault, where the presses show it
    misses: tuple[int, ...]     # the notes missed because of it, knock-on misses included


@dataclass(frozen=True)
class Moment:
    """One thing that went wrong: where, why, and what shows it."""
    first: int                  # note indices
    last: int
    start_ms: int               # song time
    end_ms: int
    cause: Cause
    what: str                   # what the keys did
    why: str                    # the reading of it
    evidence: tuple[str, ...]
    advice: str
    misses: int
    hundreds: int
    mistakes: tuple[Mistake, ...] = ()


@dataclass(frozen=True)
class Shortcoming:
    title: str
    text: str
    advice: str
    misses: int = 0


@dataclass(frozen=True)
class DeepAnalysis:
    summary: tuple[str, ...]
    shortcomings: tuple[Shortcoming, ...]
    moments: tuple[Moment, ...]           # the costliest first
    hands: HandCounts                     # this play
    hands_usual: HandCounts | None        # the player's stored ones
    hands_text: tuple[str, ...]           # what they say
    records: Sequence[NoteRecord] = ()
    knock_on: int = 0
    causes: Mapping[Cause, int] = field(default_factory=dict)   # misses per cause


def _s(n: int, word: str) -> str:
    return f"{n} {word if n == 1 else word + ('es' if word.endswith('s') else 's')}"


def _late(ms: float) -> str:
    return f"{abs(ms):.0f} ms {'later' if ms > 0 else 'earlier'}"


class _Play:
    """One play's records with the numbers the causes need."""

    def __init__(self, records: Sequence[NoteRecord], mod_rate: float, extra: Sequence[ExtraPress]):
        self.records = records
        self.rate = mod_rate
        self.extra = extra
        self.t = [r.time_ms / mod_rate for r in records]      # real ms
        self.loads = note_loads(records, mod_rate)
        self.normal = {hand: self._mean(range(len(records)), hand, light=True) for hand in "LR"}

    def gap(self, i: int) -> float:
        return self.t[i] - self.t[i - 1] if i > 0 else float("inf")

    def _offsets(self, idx, hand: str, light: bool = False) -> list[float]:
        return [p.offset_ms for i in idx if (p := self.records[i].press) is not None and p.hand == hand
                and p.result in (HIT_300, HIT_100) and not (light and self.loads[i] >= HEAVY_NPS)]

    def _mean(self, idx, hand: str, light: bool = False) -> float | None:
        offs = self._offsets(idx, hand, light)
        return fmean(offs) if len(offs) >= SIGN_HITS else None

    def stamina_signs(self, i: int) -> list[str]:
        """What shows tiredness in the SIGN_MS up to note i (§4.2); empty without load."""
        if self.loads[i] < HEAVY_NPS:
            return []
        idx = range(bisect_left(self.t, self.t[i] - SIGN_MS), i)
        shift, bad = {}, {}
        for hand in "LR":
            offs = self._offsets(idx, hand)
            if len(offs) < SIGN_HITS:
                return []
            pressed = [p for k in idx if (p := self.records[k].press) is not None and p.hand == hand]
            bad[hand] = sum(p.result != HIT_300 for p in pressed) / len(pressed)
            if self.normal[hand] is not None:
                shift[hand] = (fmean(offs) - self.normal[hand], len(offs))
        signs = []
        if len(shift) == 2:
            both = sum(s * n for s, n in shift.values()) / sum(n for _, n in shift.values())
            later = max(shift, key=lambda h: shift[h][0])
            if both >= LATE_BOTH_MS:
                signs.append(f"your hits had slipped {both:.0f} ms later than in the rest of the play")
            elif shift[later][0] >= LATE_HAND_MS:
                signs.append(f"your {HAND_NAMES[later]} hand had slipped {shift[later][0]:.0f} ms later than its normal")
        worse = max(bad, key=bad.get)
        other = "R" if worse == "L" else "L"
        if bad[worse] - bad[other] >= HAND_GAP:
            signs.append(f"your {HAND_NAMES[worse]} hand was giving up: {bad[worse]:.0%} of its hits weren't 300s, "
                         f"{HAND_NAMES[other]} {bad[other]:.0%}")
        return signs

    def alternated(self, a: int, b: int) -> bool:
        """Every note from a to b has a press and no hand pressed twice in a row."""
        hands = [p.hand if (p := self.records[i].press) is not None else None
                 for i in range(max(0, a), min(len(self.records), b + 1))]
        return None not in hands and all(x != y for x, y in zip(hands, hands[1:]))

    def same_hand_pair(self, i: int) -> int | None:
        """A note up to 2 before i (or i itself) hit by the same hand as the one before it, at stream speed."""
        for k in range(i, max(0, i - 3), -1):
            a, b = self.records[k - 1].press, self.records[k].press
            if k > 0 and a is not None and b is not None and a.hand == b.hand and self.gap(k) <= ALWAYS_STREAM_GAP_MS:
                return k
        return None


def _wrong(r: NoteRecord) -> bool:
    return r.press is not None and r.press.result == WRONG


def find_mistakes(play: _Play) -> tuple[list[Mistake], int]:
    """The mistakes that cost misses, in order, and the number of knock-on misses (§3)."""
    recs, t = play.records, play.t
    found: list[list] = []      # [real time, kind, index, hand]
    i = 0
    while i < len(recs):
        p = recs[i].press
        if p is None:
            before = recs[i - 1].press if i > 0 else None
            after = recs[i + 1].press if i + 1 < len(recs) else None
            hand = None
            if (before and after and before.hand == after.hand and play.gap(i) <= ALWAYS_STREAM_GAP_MS
                    and play.gap(i + 1) <= ALWAYS_STREAM_GAP_MS):
                hand = "L" if before.hand == "R" else "R"
            found.append([t[i], "skipped", i, hand])
        elif p.result == WRONG:
            swap = (i + 1 < len(recs) and _wrong(recs[i + 1]) and recs[i + 1].color != recs[i].color)
            found.append([t[i], "swapped" if swap else WRONG, i, p.hand])
            i += swap
        elif p.result == OFF_TIME:
            found.append([t[i], OFF_TIME, i, p.hand])
        i += 1
    for e in play.extra:
        at = e.time_ms / play.rate
        k = bisect_right(t, at)
        if k < len(recs):
            found.append([at, "extra press", k, None])
    found.sort(key=lambda f: f[0])

    times = [f[0] for f in found]
    owned = {f[2] + d: k for k, f in enumerate(found) if f[1] != "extra press"
             for d in ((0, 1) if f[1] == "swapped" else (0,))}
    lost: dict[int, list[int]] = {}
    knock_on = 0
    for i, r in enumerate(recs):
        if r.hit_quality != HIT_MISS:
            continue
        k = owned.get(i)
        if k is None:
            knock_on += 1
            k = bisect_right(times, t[i] + abs(r.press.offset_ms)) - 1
            if k < 0 or t[i] - times[k] > CHAIN_MS:
                continue
        lost.setdefault(k, []).append(i)
    return [Mistake(kind, i, hand, tuple(lost[k])) for k, (_, kind, i, hand) in enumerate(found) if k in lost], knock_on


def _count(words: Sequence[str]) -> str:
    out = [w if n == 1 else f"{n}× {w}" for w, n in Counter(words).items()]
    return out[0] if len(out) == 1 else ", ".join(out[:-1]) + " and " + out[-1]


def _what(play: _Play, mistakes: Sequence[Mistake], misses: int) -> str:
    """What the keys did, from the first mistake on."""
    m = mistakes[0]
    r = play.records[m.index]
    colour = r.color
    where = f" {play.gap(m.index):.0f} ms after the note before" if play.gap(m.index) < 400 else ""
    if m.kind == "skipped":
        text = f"No key was pressed for a {colour}{where}."
    elif m.kind == WRONG:
        pressed = "kat" if colour == "don" else "don"
        text = f"You pressed {pressed} on a {colour}, {HAND_NAMES[m.hand]} hand, {r.press.offset_ms:+.0f} ms."
    elif m.kind == "swapped":
        a, b = colour, play.records[m.index + 1].color
        text = f"You played {a}–{b} as {b}–{a}."
    elif m.kind == OFF_TIME:
        text = (f"The right key for a {colour}, but {abs(r.press.offset_ms):.0f} ms "
                f"{'late' if r.press.offset_ms > 0 else 'early'}.")
    else:
        text = f"An extra key press just before a {colour}" + (" used that note up." if m.index in m.misses else ".")
    own = {m.index, m.index + 1} if m.kind == "swapped" else {m.index}
    knocked = len(set(m.misses) - own)
    if knocked:
        more = "more " if own & set(m.misses) else ""
        text += (f" It put the next presses one note off: {_s(knocked, more + 'miss')}, though you pressed "
                 f"the right {'key' if knocked == 1 else 'keys'} in time.")
    if len(mistakes) > 1:
        names = {WRONG: "wrong colour", "swapped": "swapped pair", "skipped": "skipped note",
                 OFF_TIME: "badly timed press", "extra press": "extra press"}
        text += f" Then: {_count([names[x.kind] for x in mistakes[1:]])}."
    return text


def _misread(play: _Play, mistakes: Sequence[Mistake], others: Sequence[Sequence[NoteRecord]]) -> str | None:
    """Why this is a misread, or None (§4.1): judged in the pattern where it started."""
    mistakes = [m for m in mistakes if m.index < mistakes[0].index + PATTERN_NOTES]
    wrong = []
    for m in mistakes:
        if m.kind == WRONG:
            wrong.append(m.index)
        elif m.kind == "swapped" and play.alternated(m.index - 1, m.index + 2):
            wrong += [m.index, m.index + 1]
    for m in mistakes:
        if m.kind in (WRONG, "swapped"):
            again = sum(_wrong(o[m.index]) for o in others)
            if again:
                return (f"You pressed the wrong colour on this same note in {again} of your {len(others)} other "
                        f"{'play' if len(others) == 1 else 'plays'}, so it isn't a random slip.")
    for a, b in zip(wrong, wrong[1:]):
        if b - a < PATTERN_NOTES:
            return "Several colours of one pattern were wrong while your hands kept their rhythm: you played another pattern."
    return None


def _causes(play: _Play, mistakes: Sequence[Mistake],
            others: Sequence[Sequence[NoteRecord]]) -> tuple[Cause, str, list[str]]:
    """The main cause, why, and what else was true (§4)."""
    m = mistakes[0]
    fits: list[tuple[Cause, str]] = []
    if (why := _misread(play, mistakes, others)) is not None:
        fits.append((Cause.MISREAD, why))
    if signs := play.stamina_signs(m.index):
        fits.append((Cause.STAMINA, f"After {play.loads[m.index]:.0f} notes per second for 10 s, {', and '.join(signs)}."))
    if m.kind == "skipped":
        if m.hand is not None:
            other = "left" if m.hand == "R" else "right"
            fits.append((Cause.TOO_SLOW, f"Your {HAND_NAMES[m.hand]} hand didn't fire: the {other} hand played the notes "
                                         "on both sides of the gap."))
        else:
            fits.append((Cause.TOO_SLOW, "The finger didn't make it in time; the notes around it were played."))
    pair = play.same_hand_pair(m.index)
    if m.kind == "swapped" and not play.alternated(m.index - 1, m.index + 2):
        fits.append((Cause.HAND_ORDER, "The hands fired in the wrong order: both notes were played, the wrong way round."))
    elif pair is not None:
        fits.append((Cause.HAND_ORDER, f"Your {HAND_NAMES[play.records[pair].press.hand]} hand had to hit twice in a row "
                                       f"({play.gap(pair):.0f} ms apart), so the alternation was broken."))
    if m.kind == WRONG:
        why = ("One wrong key started it, then you lost the pattern." if len(mistakes) > 1
               else "One wrong key in an otherwise right pattern" +
                    (", and not one you press here on other plays." if others else "."))
        fits.append((Cause.SLIP, why))
    if not fits:
        off = play.records[m.index].press.offset_ms if m.kind == OFF_TIME else None
        fits.append((Cause.TIMING, "You pressed one time too many." if off is None
                     else "You were behind the music." if off > 0 else "You were ahead of the music."))
    (cause, why), rest = fits[0], fits[1:]
    return cause, why, [w for c, w in rest if c not in (Cause.SLIP, Cause.TIMING)]


def _hard_speed(gap: float, profile: PlaystyleProfile | None) -> str | None:
    """Whether the player is clearly worse at this gap than in their streams overall."""
    if profile is None or math.isinf(gap):      # the first note has no gap before it
        return None
    n, bad = profile.non300_curve.get(int(gap // 5 * 5), (0, 0))
    stream = [c for b, c in profile.non300_curve.items() if b < ALWAYS_STREAM_GAP_MS]
    total = sum(c[0] for c in stream)
    if n < HARD_MIN_NOTES or not total:
        return None
    usual = sum(c[1] for c in stream) / total
    if bad / n < HARD_SPEED * usual:
        return None
    return f"{gap:.0f} ms is a hard speed for you: {bad / n:.0%} of such notes aren't 300s, {usual:.0%} in your streams overall."


def _one_hand(play: _Play, mistakes: Sequence[Mistake]) -> str | None:
    """All of several wrong keys pressed by one hand: it may be its fingers rather than the reading."""
    wrong = [i for m in mistakes for i in ((m.index, m.index + 1) if m.kind == "swapped" else (m.index,))
             if _wrong(play.records[i])]
    hands = {play.records[i].press.hand for i in wrong}
    if len(wrong) < 2 or len(hands) != 1:
        return None
    return (f"{'Both' if len(wrong) == 2 else f'All {len(wrong)}'} wrong keys were your {HAND_NAMES[hands.pop()]} hand's, "
            "so it could be that hand's fingers rather than your reading.")


def _repeated(first: int, last: int, others: Sequence[Sequence[NoteRecord]]) -> str | None:
    again = sum(any(r.hit_quality == HIT_MISS for r in o[first:last + 1]) for o in others)
    if not others or not again:
        return None
    return f"You also missed here in {again} of your {len(others)} other {'play' if len(others) == 1 else 'plays'}."


def _hundreds(recs: Sequence[NoteRecord]) -> int:
    return sum(r.hit_quality == HIT_100 for r in recs)


def _miss_moments(play: _Play, mistakes: Sequence[Mistake], profile: PlaystyleProfile | None,
                  others: Sequence[Sequence[NoteRecord]]) -> list[Moment]:
    groups: list[list[Mistake]] = []
    for m in mistakes:
        if groups and play.t[min(m.index, *m.misses)] - play.t[max(i for g in groups[-1] for i in g.misses)] < MOMENT_GAP_MS:
            groups[-1].append(m)
        else:
            groups.append([m])
    out = []
    for group in groups:
        lost = sorted({i for m in group for i in m.misses})
        first, last = min(group[0].index, lost[0]), lost[-1]
        cause, why, evidence = _causes(play, group, others)
        evidence += [e for e in (_one_hand(play, group), _hard_speed(play.gap(group[0].index), profile),
                                _repeated(first, last, others))
                     if e is not None]
        out.append(Moment(first, last, play.records[first].time_ms, play.records[last].time_ms, cause,
                          _what(play, group, len(lost)), why, tuple(evidence), ADVICE[cause], len(lost),
                          _hundreds(play.records[first:last + 1]), tuple(group)))
    return out


def _timing_moments(play: _Play, taken: Sequence[Moment], profile: PlaystyleProfile | None) -> list[Moment]:
    """Runs of 100s away from the misses."""
    recs, t = play.records, play.t
    spans = [(t[m.first] - MOMENT_GAP_MS, t[m.last] + MOMENT_GAP_MS) for m in taken]
    goods = [i for i, r in enumerate(recs) if r.hit_quality == HIT_100 and r.press is not None
             and not any(a <= t[i] <= b for a, b in spans)]
    runs: list[list[int]] = []
    for k, i in enumerate(goods):
        j = bisect_right(goods, i + len(recs), k)
        near = [g for g in goods[k:j] if t[g] - t[i] <= TIMING_SPAN_MS]
        if len(near) < TIMING_100S:
            continue
        if runs and near[0] <= runs[-1][-1]:
            runs[-1] = sorted(set(runs[-1]) | set(near))
        else:
            runs.append(near)
    out = []
    for run in runs:
        offs = [recs[i].press.offset_ms for i in run]
        late = sum(o > 0 for o in offs) / len(offs)
        side = "late" if late >= ONE_SIDED else "early" if late <= 1 - ONE_SIDED else None
        hands = Counter(recs[i].press.hand for i in run)
        hand, n = hands.most_common(1)[0]
        what = (f"{_s(len(run), '100')} in {(t[run[-1]] - t[run[0]]) / 1000:.1f} s, "
                + (f"{'all' if late in (0, 1) else 'mostly'} {side}, about {abs(median(offs)):.0f} ms."
                   if side else "some early, some late."))
        evidence = []
        if signs := play.stamina_signs(run[-1]):
            cause, why = Cause.STAMINA, f"After {play.loads[run[-1]]:.0f} notes per second for 10 s, {', and '.join(signs)}."
        else:
            cause = Cause.TIMING
            why = ("You fell behind the music." if side == "late" else "You rushed ahead of the music." if side == "early"
                   else "The rhythm was uneven: the hits scattered around the beat instead of drifting one way.")
        if n / len(run) >= ONE_SIDED:
            evidence.append(f"{'All' if n == len(run) else f'{n} of the {len(run)}'} were hit by your "
                            f"{HAND_NAMES[hand]} hand.")
        if hard := _hard_speed(median(play.gap(i) for i in run), profile):
            evidence.append(hard)
        out.append(Moment(run[0], run[-1], recs[run[0]].time_ms, recs[run[-1]].time_ms, cause, what, why,
                          tuple(evidence), ADVICE[cause], 0, len(run)))
    return out


def hand_comparison(now: HandCounts, usual: HandCounts | None, peers: Sequence[HandCounts],
                    history: Sequence[tuple[str, HandCounts]]) -> list[str]:
    """What the two hands' numbers say (§5), most general first."""
    out = []
    base = usual if usual is not None else now
    weak = base.weaker()
    if weak is None:
        return ["Not enough streams to compare your hands."]
    strong = "R" if weak == "L" else "L"
    a, b = base.hand(weak), base.hand(strong)
    if abs(base.z()) >= HAND_Z:
        whose = "Over all your plays, your" if usual is not None else "In this play, your"
        lag = (f" It also lands {_late(a.mean_offset - b.mean_offset)}." if a.mean_offset is not None
               and b.mean_offset is not None and abs(a.mean_offset - b.mean_offset) >= 1 else "")
        out.append(f"{whose} {HAND_NAMES[weak]} hand is weaker: {a.bad_rate:.1%} of its stream notes aren't 300s, "
                   f"the {HAND_NAMES[strong]} hand's {b.bad_rate:.1%} " + (f"({r:.2f}×)" if (r := base.ratio(weak)) else "") + f".{lag}")
        if a.silent >= 10 and a.silent > 1.5 * b.silent:
            out.append(f"It's also the one that stays silent: {a.silent:,} skipped notes against {b.silent:,}.")
        light, heavy = base.ratio(weak, False), base.ratio(weak, True)
        if light and heavy and base.hand(weak, True).n >= 1000:
            grows = heavy > light * 1.05
            out.append(f"When it gets dense the gap {'grows' if grows else 'stays about the same'}: "
                       f"{light:.2f}× normally, {heavy:.2f}× after 10 s at {HEAVY_NPS:.0f}+ notes per second."
                       + (" That points to stamina in that hand." if grows else ""))
    else:
        out.append("Your hands are about equal.")
    theirs = [r for p in peers if (w := p.weaker()) is not None and (r := p.ratio(w))]
    if usual is not None and len(theirs) >= 3 and (mine := base.ratio(weak)):
        out.append(f"Other players have a weaker hand too: {min(theirs):.2f}–{max(theirs):.2f}×, median "
                   f"{median(theirs):.2f}×. Yours is {'normal' if mine <= sorted(theirs)[-1 - len(theirs) // 4] else 'larger than most'}.")
    trend = [(p, r) for p, h in history if min(h.hand("L").n, h.hand("R").n) >= 5000 and (r := h.ratio(weak))]
    if len(trend) >= 3 and abs(trend[-1][1] - trend[0][1]) >= 0.1:
        out.append(f"It has {'grown' if trend[-1][1] > trend[0][1] else 'shrunk'}: {trend[0][1]:.2f}× in {trend[0][0]}, "
                   f"{trend[-1][1]:.2f}× in {trend[-1][0]}.")
    if usual is not None and (r := now.ratio(weak)) and (often := base.ratio(weak)) and min(now.hand("L").n, now.hand("R").n) >= 100:
        out.append(f"In this play: {r:.2f}×, " + ("more than usual." if r > often * 1.25 else
                                                 "less than usual." if r < often / 1.25 else "as usual."))
    return out


_CAUSE_TEXT = {
    Cause.MISREAD: "you played a pattern that wasn't there, or the same wrong colour as before",
    Cause.STAMINA: "it happened under load, with your hits already late or one hand giving up",
    Cause.TOO_SLOW: "a note got no press at all",
    Cause.HAND_ORDER: "the hands got in each other's way",
    Cause.SLIP: "a single wrong key",
    Cause.TIMING: "right keys at the wrong time, or a press too many",
}


def explain(records: Sequence[NoteRecord], mod_rate: float, extra: Sequence[ExtraPress] = (),
            profile: PlaystyleProfile | None = None, hands_usual: HandCounts | None = None,
            peer_hands: Sequence[HandCounts] = (), history: Sequence[tuple[str, HandCounts]] = (),
            others: Sequence[Sequence[NoteRecord]] = ()) -> DeepAnalysis:
    """Explain one play. `others` are the records of the player's other plays of the same map."""
    others = [o for o in others if len(o) == len(records)]
    play = _Play(records, mod_rate, extra)
    mistakes, knock_on = find_mistakes(play)
    moments = _miss_moments(play, mistakes, profile, others)
    moments += _timing_moments(play, moments, profile)
    moments.sort(key=lambda m: (-m.misses, -m.hundreds, m.start_ms))

    n_miss = sum(r.hit_quality == HIT_MISS for r in records)
    cost: Counter[Cause] = Counter()
    for m in moments:
        cost[m.cause] += m.misses
    if n_miss:
        summary = [f"{_s(n_miss, 'miss')} from {_s(len(mistakes), 'mistake')}."]
        if knock_on:
            summary.append(f"{knock_on} of the misses {'was' if knock_on == 1 else 'were'} knock-on: the right key in time, "
                           "but an earlier mistake had put you one note off.")
    else:
        summary = ["No misses." if _hundreds(records) else "Every note a 300."]

    shortcomings = []
    for cause, n in cost.most_common():
        if n < 2 or len(shortcomings) == 3:
            break
        where = sum(m.cause is cause and m.misses > 0 for m in moments)
        shortcomings.append(Shortcoming(CAUSE_NAMES[cause], f"{_s(n, 'miss')} in {_s(where, 'place')}: "
                                                            f"{_CAUSE_TEXT[cause]}.", ADVICE[cause], n))
    if knock_on >= 3 and knock_on >= 0.3 * n_miss:
        shortcomings.append(Shortcoming(
            "Recovering", f"{_s(knock_on, 'miss')} came after the mistake, not from it.",
            "After a skipped note you stay one note behind until a longer gap; one extra tap puts you back on. "
            "After a press too many, leave one note out.", knock_on))
    now = HandCounts().add_replay(records, mod_rate)
    weak = now.weaker()
    if weak is not None and abs(now.z()) >= HAND_Z:
        strong = "R" if weak == "L" else "L"
        name = HAND_NAMES[weak]
        shortcomings.append(Shortcoming(
            f"{name.capitalize()} hand", f"{now.hand(weak).bad_rate:.1%} of its stream notes weren't 300s in this play, "
                                         f"{now.hand(strong).bad_rate:.1%} of the {HAND_NAMES[strong]} hand's.",
            f"Play streams with only the {name} hand, every other note, so it does the same work as in the stream."))
    return DeepAnalysis(tuple(summary), tuple(shortcomings), tuple(moments), now, hands_usual,
                        tuple(hand_comparison(now, hands_usual, peer_hands, history)), records, knock_on, dict(cost))
