"""
Scroll speeds that don't change in the middle of a pattern (docs/nightmare-maps.md §10), and
speed changes as mappers make them (§16). A mapper places the speed changes between the notes
of their own difficulty; in one with other notes, the same changes cut through patterns.
No pygame.
"""
import math
import random
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace

from osu_parser import NOTE_DON, NOTE_KAT, HitObject, TimingPoint
from passages import CLUSTER

_SAME = 1.001                     # speeds this close (as a ratio) are one
_LIMITS = 0.1, 10.0               # what osu! allows of a scroll speed multiplier

# A mapper's speed changes (§16)
OWN_SHARE, OWN_OFF = 0.05, 1.02   # a map has changes of its own when this share of its notes is this much off most notes' speed
TRICKS = 3.0                      # and scroll tricks when any are this many times off it
BLOCK = 4                         # measures: a section's amount of notes is looked at this often
BUSY, MIDDLE = 0.75, 0.4          # notes in a measure, of the busiest tenth's: busy from the first, calm under the second
SECTION_SPEEDS = {"kiai": 1.05, "busy": 1.0, "middle": 0.93, "calm": 0.87}      # of the main speed
WOBBLE = 0.03                     # each kind of section's speed is drawn this much (as a log) around it, once for the map
STEP = 0.05                       # speeds are rounded to this, on a slider multiplier of 1.4
LEAD = 4                          # measures without kiai before one, for a build-up or an accent
RAMP, RAMP_BARS = 0.25, (2, 4)    # how often the speed rises into a kiai, and over how many measures
ACCENT, ACCENT_SIZE = 0.11, (1.1, 1.35)     # how often the measure before is faster, and by how much (of the kiai's)


def even_scroll(points: Sequence[TimingPoint], objs: Sequence[HitObject]) -> list[TimingPoint]:
    """The timing points with speed changes moved to where patterns begin."""
    points = sorted(points, key=lambda tp: (tp.time, not tp.uninherited))
    speeds, beats = _speeds(points)
    if not objs or not all(0 < s < math.inf for s in speeds) or all(_alike(s, speeds[0]) for s in speeds):
        return points
    last, at = [], 0                                   # the point in force at each object
    for o in objs:
        while at + 1 < len(points) and points[at + 1].time <= o.time + 1:
            at += 1
        last.append(at)
    beat = [beats[k] for k in last]
    linked = [False] + [a.kind in (NOTE_DON, NOTE_KAT) and b.kind in (NOTE_DON, NOTE_KAT) and b.time - a.time < CLUSTER * x
                        for a, b, x in zip(objs, objs[1:], beat[1:])]       # to the note before
    wanted = _wanted([speeds[k] for k in last], linked)

    out, now, at = [], speeds[0], 0
    for i, o in enumerate(objs):
        while at < len(points) and points[at].time <= o.time + 1:
            tp, k = points[at], at
            at += 1
            if not linked[i]:
                out.append(tp)
                now = speeds[k]
                continue
            held = _line(tp.time, now, beats[k])       # inside a pattern: it goes on as it was
            if tp.uninherited:
                out.append(tp)
                if held is not None and not _alike(now, speeds[k]):
                    out.append(held)
            else:
                out.append(tp if held is None or _alike(now, speeds[k]) else held)
            if held is None:
                now = speeds[k]
        if not _alike(now, wanted[i]) and (new := _line(o.time, wanted[i], beat[i])) is not None:
            if out and not out[-1].uninherited and abs(out[-1].time - o.time) <= 1:
                new = replace(new, time=min(out.pop().time, o.time))
            out.append(new)
            now = wanted[i]
    return out + points[at:]


def kiai_flags(text: str) -> list[bool]:
    """Whether each timing point of an .osu's text has kiai on, in the file's order (osu_parser doesn't read it)."""
    out, section = [], ""
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1]
        elif section == "TimingPoints" and s and not s.startswith("//") and len(parts := s.split(",")) >= 2:
            out.append(len(parts) > 7 and parts[7].strip().isdigit() and int(parts[7]) & 1 == 1)
    return out


def own_speed(points: Sequence[TimingPoint], objs: Sequence[HitObject]) -> tuple[float, float]:
    """The speed most notes move at (per ms of beat), and the share of them at another; inf for scroll tricks."""
    points = sorted(points, key=lambda tp: (tp.time, not tp.uninherited))
    speeds, _ = _speeds(points)
    if not points or not objs:
        return 0.0, 0.0
    times = [tp.time for tp in points]
    per = [speeds[max(0, bisect_right(times, o.time + 1) - 1)] for o in objs]
    common = Counter(round(x, 9) for x in per).most_common(1)[0][0]
    if not all(0 < x < math.inf for x in per) or any(not common / TRICKS <= x <= common * TRICKS for x in per):
        return common, math.inf
    return common, sum(max(x, common) > OWN_OFF * min(x, common) for x in per) / len(per)


def has_own_changes(points: Sequence[TimingPoint], objs: Sequence[HitObject]) -> bool:
    """Does the map change its notes' speed between sections, or play tricks with it? Then it keeps its own (§16)."""
    return own_speed(points, objs)[1] >= OWN_SHARE


def mapped_scroll(points: Sequence[TimingPoint], kiai: Sequence[bool], objs: Sequence[HitObject],
                  bars: Sequence[tuple[float, float]], sv: float, beat: float, scale: float, rng: random.Random) -> list[TimingPoint]:
    """
    The timing points with speed changes as a mapper makes them (§16), at the starts of the objects' patterns.
    kiai: of each point; bars: the measures (start, end); sv: the main speed on a slider multiplier of 1.4, at
    this beat; scale: 1.4 over the map's slider multiplier.
    """
    order = sorted(range(len(points)), key=lambda k: (points[k].time, not points[k].uninherited))
    kiai = [kiai[k] for k in order] if len(kiai) == len(points) else [False] * len(points)
    points = [points[k] for k in order]
    times = [tp.time for tp in points]
    reds = [tp for tp in points if tp.uninherited]
    if not reds or not objs:
        return points
    lively = lambda t: (k := bisect_right(times, t + 1) - 1) >= 0 and kiai[k]
    beat_at = lambda t: reds[max(0, bisect_right([tp.time for tp in reds], t + 1) - 1)].beat_len

    speed = _sections(objs, bars, [lively((a + b) / 2) for a, b in bars], sv, rng)
    ramps, accents = [], []
    for i in range(LEAD, len(bars)):
        calm_before = not any(lively((a + b) / 2) for a, b in bars[i - LEAD:i])
        if lively(sum(bars[i]) / 2) and calm_before:
            if rng.random() < RAMP and speed[i] > speed[i - 1]:
                n = rng.randint(*RAMP_BARS)
                ramps.append((bars[i - n][0], bars[i][0], speed[i - n], speed[i]))
            if rng.random() < ACCENT:
                accents.append((bars[i - 1][0], bars[i][0], _rounded(speed[i] * rng.uniform(*ACCENT_SIZE))))

    starts = [i for i, o in enumerate(objs)
              if i == 0 or not (o.kind in (NOTE_DON, NOTE_KAT) and objs[i - 1].kind in (NOTE_DON, NOTE_KAT)
                                and o.time - objs[i - 1].time < CLUSTER * beat_at(objs[i - 1].time))]
    bar_starts = [a for a, _ in bars]
    wanted = []
    for i in starts:
        t = objs[i].time
        x = speed[min(len(bars) - 1, max(0, bisect_right(bar_starts, t + 2) - 1))] if bars else sv
        for a, b, s0, s1 in ramps:
            if a - 2 <= t < b - 2:
                x = round(s0 + (s1 - s0) * (t - a) / (b - a), 2)
        wanted.append(x)
    for a, b, x in accents:
        if inside := [k for k, i in enumerate(starts) if a - 2 <= objs[i].time < b - 2]:
            wanted[inside[-1]] = x
    changes = [(objs[i].time, x * scale / beat) for k, (i, x) in enumerate(zip(starts, wanted)) if k == 0 or x != wanted[k - 1]]
    at = [t for t, _ in changes]
    speed_at = lambda t: changes[max(0, bisect_right(at, t + 1) - 1)][1]

    out: list[TimingPoint] = []
    now = reds[0].beat_len
    for tp in points:
        if tp.uninherited:
            now = tp.beat_len
            out.append(tp)
            if (line := _line(tp.time, speed_at(tp.time), now)) is not None:
                out.append(line)
        else:                     # the mapper's own lines stay for their volume and kiai, at the speed there is there
            out.append(_line(tp.time, speed_at(tp.time), now) or tp)
    have = {round(tp.time) for tp in out if not tp.uninherited}
    out += [line for t, x in changes if round(t) not in have and (line := _line(t, x, beat_at(t))) is not None]
    out.sort(key=lambda tp: (tp.time, not tp.uninherited))
    return [tp for k, tp in enumerate(out)       # of two lines at one time, the later is the mapper's
            if tp.uninherited or k + 1 == len(out) or out[k + 1].uninherited or abs(out[k + 1].time - tp.time) >= 1]


def _sections(objs: Sequence[HitObject], bars: Sequence[tuple[float, float]], lively: Sequence[bool], sv: float,
              rng: random.Random) -> list[float]:
    """The speed of each measure: kiai faster, calm parts slower, in sections (§16)."""
    notes = [o.time for o in objs if o.kind in (NOTE_DON, NOTE_KAT)]
    counts = [bisect_left(notes, b - 2) - bisect_left(notes, a - 2) for a, b in bars]
    top = sorted(counts)[len(counts) * 9 // 10] if counts else 0
    drawn, low = {}, 0.0          # each kind of section has one speed in the map, the calmer no faster
    for level in ("calm", "middle", "busy", "kiai"):
        low = drawn[level] = max(low, _rounded(sv * SECTION_SPEEDS[level] * math.exp(rng.gauss(0, WOBBLE))))
    out, now, start = [], sv, 0
    for i in range(len(bars)):
        if i == 0 or lively[i] != lively[i - 1]:
            start = i
        if (i - start) % BLOCK == 0:
            end = i
            while end < min(len(bars), i + BLOCK) and lively[end] == lively[i]:
                end += 1
            share = sum(counts[i:end]) / (end - i) / top if top else 1.0
            now = drawn["kiai" if lively[i] else "busy" if share >= BUSY else "middle" if share >= MIDDLE else "calm"]
        out.append(now)
    return out


def _rounded(sv: float) -> float:
    return max(STEP, round(round(sv / STEP) * STEP, 2))


def held_lengths(before: Sequence[TimingPoint], after: Sequence[TimingPoint], time: float) -> float:
    """How much longer a drumroll at this time has to be drawn to last as long as it did."""
    (a, b) = (_speeds(points)[0][max(0, sum(tp.time <= time + 1 for tp in points) - 1)] for points in (before, after))
    return b / a


def _speeds(points: Sequence[TimingPoint]) -> tuple[list[float], list[float]]:
    """How fast notes move after each point (its multiplier per ms of beat), and the beat there."""
    speeds, beats, beat = [], [], next((tp.beat_len for tp in points if tp.uninherited), 500.0)
    for tp in points:
        beat = tp.beat_len if tp.uninherited else beat
        speeds.append((1.0 if tp.uninherited else min(_LIMITS[1], max(_LIMITS[0], tp.sv_multiplier))) / beat)
        beats.append(beat)
    return speeds, beats


def _wanted(own: Sequence[float], linked: Sequence[bool]) -> list[float]:
    """The speed for each object: one for a pattern, the one most of its notes had (of two, the later)."""
    out = list(own)
    start = 0
    for end in range(1, len(own) + 1):
        if end < len(own) and linked[end]:
            continue
        speeds = [round(s, 9) for s in own[start:end]]
        counts = Counter(speeds)
        most = max(range(len(speeds)), key=lambda i: (counts[speeds[i]], i))
        out[start:end] = [own[start + most]] * (end - start)
        start = end
    return out


def _alike(a: float, b: float) -> bool:
    return max(a, b) <= _SAME * min(a, b)


def _line(time: float, speed: float, beat: float) -> TimingPoint | None:
    """An inherited point for this speed; None when osu! can't have it."""
    multiplier = speed * beat
    return TimingPoint(time, -100 / multiplier, 4, False) if _LIMITS[0] <= multiplier <= _LIMITS[1] else None


def scroll_lines(before: Sequence[TimingPoint], lines: Sequence[str], after: Sequence[TimingPoint]) -> list[str]:
    """The .osu lines of the points after, from those before and their lines: volume, samples and kiai stay as they were."""
    own = {id(tp): line for tp, line in zip(before, lines)}
    in_order = sorted(zip(before, lines), key=lambda x: (x[0].time, not x[0].uninherited))
    out, at = [], 0
    for tp in after:
        while at + 1 < len(in_order) and in_order[at + 1][0].time <= tp.time:
            at += 1
        line = own.get(id(tp))
        if line is None:
            fields = in_order[at][1].split(",") if in_order else []
            meter, sample, index, volume = (fields[2:6] + ["4", "2", "0", "100"][len(fields[2:6]):])
            effects = int(fields[7]) & 1 if len(fields) > 7 and fields[7].strip().isdigit() else 0      # kiai
            line = f"{tp.time:.10g},{tp.beat_len:.10g},{meter},{sample},{index},{volume},0,{effects}"
        out.append(line)
    return out
