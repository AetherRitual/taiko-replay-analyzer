"""
How mappers write taiko (docs/nightmare-maps.md §5): every measure of the hard maps in
the Songs folder, counted by how many songs use it at which tempo.
"""
import gzip
import math
import os
import re
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

from osu_parser import NOTE_DON, NOTE_KAT, BeatmapInfo, parse_osu
from pattern_reader import NEVER_STREAM_GAP_MS
from passages import Bar, Passages, is_tech, runs_of_bars
from practice import is_made_here, is_rate_edit, rate_edit_songs

TICKS = 48                        # per beat: 1/4 is 12, 1/6 is 8, 1/8 is 6, 1/3 is 16
_GRID = (12, 8, 6)                # ticks a note may lie on
_ON_GRID_MS = 2.0
BEAT_RANGE_MS = (150.0, 2000.0)   # timing points outside it are scroll tricks, not tempo
BAND = math.log(1.12)             # a tempo band: 12% in beat length
MIN_NOTES, MIN_FAST = 300, 0.2    # a hard map: this many notes, this share of them in streams
MIN_SONGS = 2                     # a measure only 1/4 and slower counts from this many songs on
_MODE_TAIKO = re.compile(rb"^Mode\s*:\s*1", re.MULTILINE)
_FORMAT = "taiko phrases 5"


@dataclass(frozen=True)
class Measure:
    """One measure of a map, up to and including the next downbeat."""
    start: float                  # ms
    beat: float                   # ms
    meter: int
    first: int                    # its notes are objects[first:last], without the next downbeat's
    last: int
    ticks: tuple[int, ...] | None   # where the notes are, the next downbeat's included; None: off the grid or held notes
    colours: str                  # D and K, one per tick
    part: int                     # the timing point it belongs to
    held: bool = False            # a drumroll or denden touches it

    @property
    def length(self) -> int:
        return self.meter * TICKS


def tick_of(ms: float, beat: float) -> int | None:
    """The tick a note lies on, ms after the measure's start."""
    x = ms / beat * TICKS
    for q in _GRID:
        tick = round(x / q) * q
        if abs(tick - x) * beat / TICKS <= _ON_GRID_MS:
            return tick
    return None


def measures(bm: BeatmapInfo, rate: float = 1.0) -> list[Measure]:
    """The map's whole measures from each timing point, from the first note to the last."""
    objs = bm.hit_objects
    reds = [tp for tp in bm.timing_points if tp.uninherited]
    if not objs or not reds:
        return []
    times = [o.time for o in objs]
    held = [(o.time, o.end_time) for o in objs if o.kind not in (NOTE_DON, NOTE_KAT)]
    out = []
    for i, tp in enumerate(reds):
        if not BEAT_RANGE_MS[0] <= tp.beat_len * rate <= BEAT_RANGE_MS[1] or not 1 <= tp.meter <= 16:
            continue
        size = tp.beat_len * tp.meter
        end = reds[i + 1].time + 2 if i + 1 < len(reds) else times[-1] + size
        n = math.floor((times[0] + 2 - tp.time) / size) if i == 0 else 0
        while (start := tp.time + n * size) + size <= end and start <= times[-1] + 2:
            n += 1
            a, b = bisect_left(times, start - 2), bisect_left(times, start + size - 2)
            close = b + 1 if b < len(objs) and times[b] <= start + size + 2 else b
            usable = not any(s < start + size + 2 and e > start - 2 for s, e in held)
            ticks = tuple(tick_of(t - start, tp.beat_len) for t in times[a:close]) if usable else (None,)
            if None in ticks or any(y <= x for x, y in zip(ticks, ticks[1:])) or (ticks and ticks[0] < 0):
                ticks = None
            out.append(Measure(start, tp.beat_len, tp.meter, a, b, ticks,
                               "".join("K" if o.kind == NOTE_KAT else "D" for o in objs[a:close]) if ticks is not None else "", i, not usable))
    return out


def band(beat: float) -> int:
    return round(math.log(beat / 300) / BAND)


# ---------------------------------------------------------------------------
# The library
# ---------------------------------------------------------------------------

@dataclass
class Rhythm:
    """One rhythm of a measure, with the colourings mappers give it."""
    ticks: tuple[int, ...]
    songs: dict[int, int]         # tempo band → songs using it
    _raw: str = field(repr=False)
    _colourings: list[tuple[str, dict[int, int]]] | None = field(default=None, repr=False)

    @property
    def colourings(self) -> list[tuple[str, dict[int, int]]]:
        """[(colours, tempo band → songs)], read when first asked for: there are a lot of them."""
        if self._colourings is None:
            self._colourings = [(c, _bands(b)) for c, _, b in (x.partition(":") for x in self._raw.split(";") if x)]
        return self._colourings


def _bands(text: str) -> dict[int, int]:
    return {int(b): int(n) for b, _, n in (x.partition("=") for x in text.split(","))}


class Library:
    def __init__(self, rhythms: dict[int, list[Rhythm]], tech: Passages = Passages((), ())):
        self.rhythms = rhythms                                           # by meter
        self.tech = tech

    def near(self, meter: int, beat: float, enough: int = 400) -> list[tuple[Rhythm, float]]:
        """The rhythms used around this tempo with how common each is; from further off when there are few."""
        mid, out = band(beat), []
        for reach in (1, 2, 3, 4):
            weights = {mid + d: 1 / (1 + abs(d)) for d in range(-reach, reach + 1)}
            out = [(r, w) for r in self.rhythms.get(meter, ()) if (w := common(r.songs, weights)) >= 1]
            if len(out) >= enough:
                break
        return out

    def save(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        with gzip.open(part, "wt", encoding="ascii", compresslevel=6) as f:
            f.write(_FORMAT + "\n")
            for meter, rhythms in self.rhythms.items():
                for r in rhythms:
                    f.write(f"{meter}\t{' '.join(map(str, r.ticks))}\t{','.join(f'{b}={n}' for b, n in r.songs.items())}\t{r._raw}\n")
            for run in self.tech.runs():
                f.write(f"{self.tech.sources[run[0].source].encode().hex()}\t{run[0].beat!r}\t{run[0].meter}\t"
                        + ";".join(f"{' '.join(map(str, b.ticks))}:{b.colours}:{b.closes}" for b in run) + "\t\n")
        os.replace(part, path)

    @staticmethod
    def is_stored(path: Path) -> bool:
        """Whether the file holds a library of this version of the code, without reading all of it."""
        try:
            with gzip.open(path, "rt", encoding="ascii") as f:
                return f.readline().rstrip("\n") == _FORMAT
        except (OSError, EOFError, ValueError):
            return False

    @classmethod
    def load(cls, path: Path) -> "Library | None":
        """The stored library; None when there is none, or it's from another version of this code."""
        try:
            with gzip.open(path, "rt", encoding="ascii") as f:
                if f.readline().rstrip("\n") != _FORMAT:
                    return None
                out = defaultdict(list)
                sources: dict[str, int] = {}
                runs = []
                shared: dict[str, tuple[int, ...]] = {}     # most bars share their rhythm and colours with others: one of
                same: dict[str, str] = {}                   # each, read once (2026-12-20: 40% less memory, 30% faster)

                def ticks_of(text: str) -> tuple[int, ...]:
                    if (t := shared.get(text)) is None:
                        t = shared[text] = tuple(map(int, text.split()))
                    return t

                for line in f:
                    meter, ticks, songs, raw, *run = line.rstrip("\n").split("\t")
                    if not run:
                        out[int(meter)].append(Rhythm(tuple(map(int, ticks.split())), _bands(songs), raw))
                        continue
                    source = sources.setdefault(bytes.fromhex(meter).decode(), len(sources))
                    beat, meter = float(ticks), int(songs)
                    runs.append([Bar(source, beat, meter, ticks_of(t), same.setdefault(colours, colours), closes)
                                 for t, colours, closes in (b.split(":") for b in raw.split(";"))])
                return cls(dict(out), Passages(list(sources), runs))
        except (OSError, EOFError, ValueError):
            return None


def common(songs: dict[int, int], weights: dict[int, float]) -> float:
    return sum(n * weights[b] for b, n in songs.items() if b in weights)


def is_hard(bm: BeatmapInfo) -> bool:
    times = [o.time for o in bm.hit_objects if o.kind in (NOTE_DON, NOTE_KAT)]
    return len(times) >= MIN_NOTES and sum(b - a <= NEVER_STREAM_GAP_MS for a, b in zip(times, times[1:])) >= MIN_FAST * len(times)


def _phrases(folder: str) -> tuple[list[tuple[int, int, tuple[int, ...], str]], list[list[Bar]]]:
    """Every measure with fast notes in the song's hard taiko maps, (meter, tempo band, ticks, colours); and its tech maps. In a
    fixed order, so that the same Songs folder gives the same library."""
    out, tech, maps = set(), [], []
    for entry in sorted(os.scandir(folder), key=lambda e: e.name):
        if not entry.name.endswith(".osu"):
            continue
        try:
            raw = Path(entry.path).read_bytes()
            if not _MODE_TAIKO.search(raw):
                continue
            text = raw.decode("utf-8", "replace")
            if not is_made_here(text):
                maps.append((parse_osu(Path(entry.path)), is_rate_edit(text)))
        except (OSError, ValueError, IndexError, ZeroDivisionError):
            continue
    other_speed = rate_edit_songs(maps)
    for bm, edit in maps:
        if edit or bm.audio_file in other_speed:
            continue
        if is_hard(bm):
            out |= {(m.meter, band(m.beat), m.ticks, m.colours) for m in measures(bm)
                    if m.ticks and len(m.ticks) > 3 and min(b - a for a, b in zip(m.ticks, m.ticks[1:])) <= 16}
        if is_tech(bm):
            tech += runs_of_bars(bm)
    return sorted(out), tech


def _chunk(folders: Sequence[str]) -> list[tuple[list, list[list[Bar]]]]:
    return [_phrases(f) for f in folders]


def _results(folders: list[str]) -> Iterator[tuple[list, list[list[Bar]]]]:
    if len(folders) < 50:
        yield from _chunk(folders)
        return
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) - 2)) as pool:
        for found in pool.map(_chunk, [folders[i:i + 50] for i in range(0, len(folders), 50)]):
            yield from found


def build_library(songs_folder: Path, progress: Callable[[int, int], None] = lambda done, total: None) -> Library:
    """Read every taiko map in the Songs folder."""
    folders = sorted(e.path for e in os.scandir(songs_folder) if e.is_dir())
    counts: Counter = Counter()
    songs: Counter = Counter()
    rhythm_songs: Counter = Counter()
    sources, tech = [], []
    for i, (folder, (found, runs)) in enumerate(zip(folders, _results(folders))):
        if i % 50 == 0:
            progress(i, len(folders))
        if runs:
            tech += [[replace(b, source=len(sources)) for b in run] for run in runs]
            sources.append(os.path.basename(folder))
        counts.update(found)
        songs.update(dict.fromkeys((meter, ticks, colours) for meter, _, ticks, colours in found).keys())
        rhythm_songs.update(dict.fromkeys((meter, b, ticks) for meter, b, ticks, _ in found).keys())
    by_rhythm: dict = defaultdict(lambda: defaultdict(list))
    for (meter, b, ticks, colours), n in counts.items():
        if songs[meter, ticks, colours] >= MIN_SONGS or any(t % 12 for t in ticks):
            by_rhythm[meter, ticks][colours].append((b, n))
    used: dict = defaultdict(dict)
    for (meter, b, ticks), n in rhythm_songs.items():
        used[meter, ticks][b] = n
    out = defaultdict(list)
    for (meter, ticks), colourings in by_rhythm.items():
        raw = ";".join(f"{c}:{','.join(f'{b}={n}' for b, n in sorted(bands))}" for c, bands in colourings.items())
        out[meter].append(Rhythm(ticks, used[meter, ticks], raw))
    return Library(dict(out), Passages(sources, tech))
