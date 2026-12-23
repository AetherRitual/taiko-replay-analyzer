"""
osu!taiko star rating (docs/nightmare-maps.md §9): a port of osu!'s own calculation, version
20260706 (github.com/ppy/osu, osu.Game.Rulesets.Taiko/Difficulty, MIT licence), for NoMod
taiko maps. No pygame.
"""
import math
from bisect import bisect_right
from collections.abc import Callable, Sequence
from statistics import median

from osu_parser import NOTE_DON, NOTE_KAT, BeatmapInfo, hit_windows_for_od

_ALL = 0.084375
_RHYTHM, _READING, _COLOUR, _STAMINA = 0.770 * _ALL, 0.100 * _ALL, 0.375 * _ALL, 0.445 * _ALL
_SECTION = 400                    # ms
_MARGIN = 5.0                     # ms: gaps this close are the same rhythm
_FAR_BACK = 16                    # patterns looked back on for a repetition
_RATIOS = (1.0, 2.0, 1 / 2, 3.0, 1 / 3, 3 / 2, 2 / 3, 5 / 4, 4 / 5)


def star_rating(bm: BeatmapInfo, slider_multiplier: float = 1.4, rate: float = 1.0) -> float:
    """The map's star rating as osu! shows it; rate is 1.5 with DT, 0.75 with HT."""
    objs = bm.hit_objects
    times = [o.time / rate for o in objs[1:]]          # the first object only starts the clock
    if len(times) < 2:
        return 0.0
    gaps = [b - a for a, b in zip(times, times[1:])]
    del times[0]
    kinds = [o.kind for o in objs[2:]]
    notes = [i for i, k in enumerate(kinds) if k in (NOTE_DON, NOTE_KAT)]
    streaks = _streaks(kinds, notes)
    effort = _effort(times, kinds, notes, streaks)
    window = 2 * (hit_windows_for_od(bm.od)[0] - 0.5) / rate

    rhythm = _decayed([d / (1 + math.exp(50 * (1 / 15 - e))) for d, e in zip(_rhythm(times, gaps, notes, window), effort)], gaps, 0.4)
    reading = _decayed(_reading(bm, slider_multiplier * rate, rate, times, gaps, notes, streaks), gaps, 0.4)
    colour = _decayed([0.12 * c for c in _colour(gaps, len(kinds), streaks)], gaps, 0.8)
    place = [0] * len(kinds)                           # in its run of one colour
    for s in streaks:
        for j, i in enumerate(s):
            place[i] = j
    stamina = _decayed([1.1 * ((0.5 + e) if i is not None else 0.0) * (1 + 0.5 * min(1.0, max(0.0, (p - 5) / 15)))
                        for i, e, p in zip(_only(notes, len(kinds)), effort, place)], gaps, 0.4)

    skills = [(rhythm, 0.4), (reading, 0.4), (colour, 0.8), (stamina, 0.4)]
    peaks = [_peaks(times, strains, decay) for strains, decay in skills]
    total_stamina = _weighted(peaks[3])
    top = total_stamina * 0.1
    many = sum(1.1 / (1 + math.exp(10 * (0.88 - s / top))) for s in stamina) if top else len(stamina)
    pattern = (total_stamina * _STAMINA * _weighted(peaks[2]) * _COLOUR) ** 0.10
    length = 1 + 0.15 * min(1.0, max(0.0, (many - 1000) / 555))
    combined = [math.sqrt(((c * _COLOUR) ** 1.5 + (s * _STAMINA * length) ** 1.5) ** (4 / 3)
                          + (r * _RHYTHM * pattern) ** 2 + (v * _READING) ** 2) for r, v, c, s in zip(*peaks) if c >= 0]        # osu! drops a section whose colour comes out negative
    return stars_of(_weighted(combined) / 10)


def stars_of(peak: float) -> float:
    """The star rating of a map whose every section has this strain."""
    return 10.43 * math.log(peak * 10 * 1.4 / 8 + 1)


def _only(notes: Sequence[int], n: int) -> list[int | None]:
    out: list[int | None] = [None] * n
    for i in notes:
        out[i] = i
    return out


def _weighted(peaks: Sequence[float]) -> float:
    total, weight = 0.0, 1.0
    for p in sorted((p for p in peaks if p > 0), reverse=True):
        total += p * weight
        weight *= 0.9
        if weight < 1e-12:
            break
    return total


def _decayed(values: Sequence[float], gaps: Sequence[float], decay: float) -> list[float]:
    """Strain after each object: what's left of the strain before, and its own."""
    out, now, rate = [], 0.0, math.log(decay) / 1000
    for v, gap in zip(values, gaps):
        now = now * math.exp(rate * gap) + v
        out.append(now)
    return out


def _peaks(times: Sequence[float], strains: Sequence[float], decay: float) -> list[float]:
    """The highest strain in each section."""
    out, peak, rate = [], 0.0, math.log(decay) / 1000
    end = math.ceil(times[0] / _SECTION) * _SECTION
    before = strains[0], times[0]
    for t, s in zip(times, strains):
        while t > end:
            out.append(peak)
            peak = before[0] * math.exp(rate * (end - before[1]))
            end += _SECTION
        peak = max(peak, s)
        before = s, t
    return out + [peak]


def _streaks(kinds: Sequence[str], notes: Sequence[int]) -> list[list[int]]:
    """Runs of one colour."""
    out: list[list[int]] = []
    for a, i in zip([None, *notes], notes):
        if a is None or kinds[a] != kinds[i]:
            out.append([])
        out[-1].append(i)
    return out


def _effort(times: Sequence[float], kinds: Sequence[str], notes: Sequence[int], streaks: Sequence[Sequence[int]]) -> list[float]:
    """How fast each note's finger has to come back."""
    out = [0.0] * len(times)
    mono: dict[str, list[int]] = {NOTE_DON: [], NOTE_KAT: []}
    for s, streak in enumerate(streaks):
        before = times[streaks[s - 1][-1]] if s else None
        after = times[streaks[s + 1][0]] if s + 1 < len(streaks) else None
        same = mono[kinds[streak[0]]]
        for i in streak:
            t = times[i]
            near = (before is not None and t - before < 300) or (after is not None and after - t < 300)
            fingers = 2 if near else 8
            if i >= 2 and len(same) >= fingers:
                out[i] = 20 / max(1.0, t - times[same[-fingers]]) + 10 / max(1.0, t - times[i - 2])
            same.append(i)
    return out


def _fades(n: int) -> float:
    return 1 / (1 + math.exp(math.e * (min(n, 200) - 2)))


def _colour(gaps: Sequence[float], n: int, streaks: Sequence[Sequence[int]]) -> list[float]:
    """Difficulty of the colours, at the first note of each run, of each series of equal runs, and of each pattern of those."""
    out = [0.0] * n
    alike: list[list[int]] = []                        # runs of equal length in a row, by index
    for i, s in enumerate(streaks):
        if i == 0 or len(s) != len(streaks[i - 1]):
            alike.append([])
        alike[-1].append(i)
    sizes = [len(streaks[a[0]]) for a in alike]
    # Runs alternate in colour, so the first runs of two series have the same one when they're an even number apart
    coupled = [i < len(alike) - 2 and sizes[i] == sizes[i + 2] and len(alike[i]) == len(alike[i + 2]) and (alike[i + 2][0] - alike[i][0]) % 2 == 0
               for i in range(len(alike))]
    patterns: list[range] = []
    i = 0
    while i < len(alike):
        first = i
        while coupled[i]:
            i += 1
        i += 1 if i == first else 2
        patterns.append(range(first, i))
    keys = [(len(p), *(sizes[a] for a in p[:2])) for p in patterns]
    for k, p in enumerate(patterns):
        interval = next((d for d in range(1, _FAR_BACK) if d <= k and keys[k - d] == keys[k]), _FAR_BACK + 1)
        whole = 2 * (1 - _fades(interval))
        for j, a in enumerate(p):
            series = whole * _fades(j)
            for m, s in enumerate(alike[a]):
                out[streaks[s][0]] += 0.5 * series * _fades(m) + (series if m == 0 else 0) + (whole if m == j == 0 else 0)
    ratios = [1.0] + [min(_RATIOS, key=lambda r: abs(r - b / a)) if a else 5 / 4 for a, b in zip(gaps, gaps[1:])]
    for i in range(2, n):
        r, before = ratios[i], ratios[i - 2]
        if abs(1 - r / before) > 0.01:
            if i - 2 <= 1:
                continue
            r = before
        out[i] *= 1 - r * 0.4
    return out


def _reading(bm: BeatmapInfo, slider_multiplier: float, rate: float, times: Sequence[float], gaps: Sequence[float],
             notes: Sequence[int], streaks: Sequence[Sequence[int]]) -> list[float]:
    """Difficulty of the scroll speed (already decayed once, as osu! does it)."""
    at, speeds = [-math.inf], [60000 / 500 * slider_multiplier]
    beat, scroll, started = 500.0, 1.0, False
    for tp in sorted(bm.timing_points, key=lambda tp: (tp.time, not tp.uninherited)):
        if tp.uninherited:
            beat, scroll = min(60000.0, max(6.0, tp.beat_len)), 1.0
            if not started:
                started, speeds[0] = True, 60000 / beat * slider_multiplier
        elif tp.beat_len < 0:
            scroll = min(10.0, max(0.1, tp.sv_multiplier))
        at.append(tp.time / rate)
        speeds.append(60000 / beat * scroll * slider_multiplier)
    place = {i: j for s in streaks for j, i in enumerate(s)}
    out, now = [0.0] * len(times), 0.0
    for i in notes:
        bpm = max(1.0, speeds[bisect_right(at, times[i]) - 1])
        dense = 1 / (1 + math.exp(15 * (0.925 - 21000 / bpm / max(1.0, gaps[i]))))
        value = (0.5 / (1 + math.exp((420 - bpm) / 12))
                 + (1 - 0.33 * dense) / (1 + math.exp((1 + 0.5 * dense) / 16 * (560 + 8 * dense - bpm))))
        now = now * (0.5 / (1 + math.exp(-(4 - place[i]) / 25)) + 0.5) * 0.4 + value
        out[i] = now
    return out


# ---------------------------------------------------------------------------
# Rhythm
# ---------------------------------------------------------------------------

def _grouped(n: int, interval: Callable[[int], float]) -> list[range]:
    """Things in a row at the same interval (osu! doesn't compare a group's first two)."""
    out, i = [], 0
    near = lambda a, b: a == b or abs(a - b) <= _MARGIN
    while i < n:
        first = i
        i += 1
        closed = False
        while i < n - 1:
            a, b = interval(i), interval(i + 1)
            if not near(a, b):
                i += b > a + _MARGIN
                closed = True
                break
            i += 1
        if not closed and n > 2 and i < n and near(interval(n - 1), interval(n - 2)):
            i += 1
        out.append(range(first, i))
    return out


def _usual(group: range, note_gaps: Sequence[float]) -> float | None:
    """The group's interval: its first gap, or the middle one of those close to it."""
    if len(group) < 2:
        return None
    first, start, close = note_gaps[group[1]], None, []
    for g in sorted({note_gaps[i] for i in group}):
        if start is None or g - start > _MARGIN:
            if first in close:
                break
            start, close = g, []
        close.append(g)
    return float(round(median(close)))


def ratio_difficulty(ratio: float) -> float:
    total = sum(-math.cos(i * math.pi * ratio) ** 4 for i in range(1, 9)) + 8 / (1 + ratio)
    total += math.exp(-math.e * ((ratio - 1) / 0.5) ** 2) - math.exp(-math.e * ((ratio - 1) / 0.3) ** 2)
    return max(0.0, total) / math.sqrt(8)


def _rhythm(times: Sequence[float], gaps: Sequence[float], notes: Sequence[int], window: float) -> list[float]:
    """Difficulty of the changes of rhythm, at the first note of each group of one."""
    out = [0.0] * len(times)
    t, g = [times[i] for i in notes], [gaps[i] for i in notes]
    groups = _grouped(len(notes), g.__getitem__)
    usual: list[float | None] = []
    for group in groups:
        own = _usual(group, g)
        if own is not None and usual and usual[-1] is not None and abs(own - usual[-1]) <= _MARGIN:
            own = usual[-1]
        usual.append(own)
    since = [math.inf]
    for a, b in zip(groups, groups[1:]):
        d = t[b[0]] - t[a[0]]
        since.append(0.0 if d <= _MARGIN else d)
    series, pattern_ratio = _grouped(len(groups), since.__getitem__), {}
    previous = None
    for s in series:
        own = since[s[1] if len(s) > 1 else s[0]]
        pattern_ratio[s[0]] = 1.0 if previous is None else own / previous if previous else math.inf
        previous = own

    def alike(k: int, count: int) -> bool:
        """Do two of this many groups up to this one have about the same interval?"""
        seen = [u for u in usual[max(0, k - count + 1):k + 1] if u is not None]
        return len(seen) == count and any(b and abs(1 - a / b) <= 0.1 for i, b in enumerate(seen) for a in seen[i + 1:])

    for k, group in enumerate(groups):
        length = t[group[-1]] - t[group[0]]
        penalty = 0.8 if alike(k, 3) or (len(group) < 6 and alike(k, 4)) else 1.0
        penalty *= max(1 - 2 * length / window, 0.5)
        before = usual[k - 1] if k else None
        difficulty = ratio_difficulty(usual[k] / before if before and usual[k] is not None else 1.0 if before != 0 or usual[k] is None else 0.0) * penalty
        if before is not None and len(group) > 1 and (longer := length - before * len(group)) > 0:
            difficulty *= 1 / (1 + math.exp(2 * (0.35 - longer / window)))
        difficulty *= 1 / (1 + math.exp(2 * (0.3 - length / window)))
        value = 10 * difficulty ** 0.75
        if k in pattern_ratio:
            r = pattern_ratio[k]
            value = max(value, 1.15 * ratio_difficulty(r if math.isfinite(r) and r > 0 else 0.0))
        if k:
            last = groups[k - 1]
            gap = g[last[0]]
            ratio = gap / max(before if before is not None else gap, 1)
            value *= 1 - 0.75 / (1 + math.exp(20 * (1.75 - ratio))) * min(1.0, max(0.0, (8 - len(last)) / 6))
        out[notes[group[0]]] = value * penalty
    return out
