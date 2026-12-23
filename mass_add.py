"""
Reading many replays at once, and the index of osu!'s folders: beatmap MD5 → .osu
file for osu!stable's Songs folder and lazer's files folder, and the replays in the
latter. Kept in cache.db and updated incrementally, so finding a replay's map never
means hashing every map again.
"""
import hashlib
import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import profile

from analyzer import analyze
from osr_header import read_osr_header
from osr_parser import OsrReplay, parse_osr
from osu_parser import parse_osu
from pattern_reader import extra_presses, read_patterns


def md5_index(songs_folder: Path) -> dict[str, Path]:
    """Hash every .osu under songs_folder once, so a batch of replays needs one scan."""
    index = {}
    for f in songs_folder.rglob("*.osu"):
        try:
            index[hashlib.md5(f.read_bytes()).hexdigest()] = f
        except OSError:
            pass
    return index


def osr_paths(paths: list[str]) -> list[Path]:
    """Expand a mix of .osr files and folders of them."""
    out: list[Path] = []
    for p in map(Path, paths):
        out += sorted(p.glob("*.osr")) if p.is_dir() else [p]
    return out


def load_records(path: Path, index: dict[str, Path]):
    """(replay, records) for one .osr, or None if its beatmap isn't in the index."""
    replay = parse_osr(str(path))
    osu = index.get(replay.beatmap_md5)
    if osu is None:
        return None
    return replay, read_patterns(replay, parse_osu(osu))


def player_runs(paths: list[Path], index: dict[str, Path]):
    """Load a batch of one player's replays → (dominant player name, [(records, mod_rate, md5, extra presses)])."""
    runs, names = [], {}
    for p in paths:
        if (x := load_records(p, index)):
            replay, records = x
            runs.append((records, replay.mod_rate, replay.replay_md5,
                         extra_presses(replay, parse_osu(index[replay.beatmap_md5]))))
            names[replay.player_name] = names.get(replay.player_name, 0) + 1
    return (max(names, key=names.get) if names else None), runs


INDEX_FRESH_S = 60   # a folder updated this recently isn't walked again for a lookup
_HEX = set("0123456789abcdef")


def is_lazer_folder(folder: Path) -> bool:
    """lazer's files/ folder: files named by their hash in 0/…/f/ subfolders, no .osu names."""
    try:
        return any(d.is_dir() and d.name in _HEX for d in folder.iterdir())
    except OSError:
        return False


def _map_md5(path: Path) -> str | None:
    try:
        return hashlib.md5(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _starts_like_a_replay(head: bytes) -> bool:
    """A game mode, a version date and a string (docs/app.md §4)."""
    return len(head) >= 6 and head[0] <= 3 and 2007_00_00 < int.from_bytes(head[1:5], "little") < 2100_00_00 and head[5] == 0x0B


def read_lazer_file(path: Path) -> tuple[str | None, OsrReplay | None]:
    """(MD5, None) of a beatmap, (None, header) of a taiko replay, else (None, None): lazer keeps everything in one folder."""
    try:
        with path.open("rb") as f:
            head = f.read(64)
        if b"osu file format" in head:
            return _map_md5(path), None
        if _starts_like_a_replay(head) and (replay := read_osr_header(path)).mode == 1:
            return None, replay
    except Exception:       # gone meanwhile, or damaged
        pass
    return None, None


READERS = 8     # files read at once: most of the time goes to waiting for the disk


class BeatmapIndex:
    """Beatmap MD5 → path for any number of folders (stable Songs, lazer files), and lazer's replays, in cache.db."""
    _updated: dict[str, float] = {}   # folder → when it was last walked, this session

    def __init__(self):
        self.path = profile.PROFILE_DIR.parent / "cache.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as con:
            con.execute("CREATE TABLE IF NOT EXISTS beatmaps (path TEXT PRIMARY KEY, mtime REAL NOT NULL, md5 TEXT)")
            con.execute("CREATE INDEX IF NOT EXISTS beatmaps_md5 ON beatmaps (md5)")
            if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'taiko_replays'").fetchone():
                con.execute("CREATE TABLE taiko_replays (path TEXT PRIMARY KEY, player TEXT NOT NULL, "
                            "beatmap_md5 TEXT NOT NULL, replay_md5 TEXT NOT NULL)")
                con.execute("DELETE FROM beatmaps WHERE md5 IS NULL")     # looked at before replays counted

    @contextmanager
    def _db(self):
        con = sqlite3.connect(self.path, timeout=30)
        try:
            con.execute("PRAGMA journal_mode = WAL")
            yield con
            con.commit()
        finally:
            con.close()

    def refresh(self, folder: Path, progress: Callable[[int, int], None] | None = None,
                force: bool = False) -> None:
        """Read the folder's new and changed files, and forget removed ones."""
        key = str(folder)
        if not force and time.time() - self._updated.get(key, 0.0) < INDEX_FRESH_S:
            return
        lazer = is_lazer_folder(folder)
        prefix = key.rstrip(os.sep) + os.sep
        with self._db() as con:
            known = dict(con.execute("SELECT path, mtime FROM beatmaps WHERE path >= ? AND path < ?",
                                     (prefix, prefix + "\uffff")))
        if lazer:
            paths = [Path(d, f) for d, _, files in os.walk(folder) for f in files]
        else:
            paths = list(folder.rglob("*.osu"))

        def read(p: Path) -> tuple[float, str | None, OsrReplay | None] | None:
            """The file's time and what it is; None if it's as before or gone."""
            try:
                mtime = p.stat().st_mtime
            except OSError:
                return None
            if known.get(str(p)) == mtime:
                return None
            return mtime, *(read_lazer_file(p) if lazer else (_map_md5(p), None))

        changed, replays = [], []
        with ThreadPoolExecutor(READERS) as pool:
            for at in range(0, len(paths), 500):         # in parts, so that it can be cancelled
                if progress:
                    progress(at, len(paths))
                part = paths[at:at + 500]
                for p, new in zip(part, pool.map(read, part)):
                    if new is not None:
                        mtime, md5, replay = new
                        changed.append((str(p), mtime, md5))
                        if replay is not None:
                            replays.append((str(p), replay.player_name, replay.beatmap_md5, replay.replay_md5))
        gone = [(p,) for p in known.keys() - {str(p) for p in paths}]
        with self._db() as con:
            con.executemany("INSERT OR REPLACE INTO beatmaps VALUES (?, ?, ?)", changed)
            con.executemany("INSERT OR REPLACE INTO taiko_replays VALUES (?, ?, ?, ?)", replays)
            con.executemany("DELETE FROM beatmaps WHERE path = ?", gone)
            con.executemany("DELETE FROM taiko_replays WHERE path = ?", gone)
        self._updated[key] = time.time()

    def taiko_replays(self, lazer: Path) -> list[tuple[Path, str, str, str]]:
        """(path, player, beatmap MD5, replay MD5) of the replays in lazer's files folder, as of the last refresh."""
        prefix = str(lazer).rstrip(os.sep) + os.sep
        with self._db() as con:
            rows = con.execute("SELECT * FROM taiko_replays WHERE path >= ? AND path < ?", (prefix, prefix + "\uffff")).fetchall()
        return [(Path(path), *rest) for path, *rest in rows]

    def _lookup(self, folders: list[Path], md5: str) -> Path | None:
        """The map's file in the first folder that has it (stable before lazer: its music is next to it)."""
        with self._db() as con:
            paths = [p for (p,) in con.execute("SELECT path FROM beatmaps WHERE md5 = ?", (md5,))]
        for folder in folders:
            prefix = str(folder).rstrip(os.sep) + os.sep
            for path in paths:
                if path.startswith(prefix) and Path(path).exists():
                    return Path(path)
        return None

    def find(self, folders: list[Path], md5: str,
             progress: Callable[[int, int], None] | None = None) -> Path | None:
        """The map with this MD5 in the folders; folders are only walked if it isn't indexed yet."""
        found = self._lookup(folders, md5)
        for folder in folders:
            if found is not None:
                break
            self.refresh(folder, progress)
            found = self._lookup(folders, md5)
        return found

    def all(self, folders: list[Path], progress: Callable[[int, int], None] | None = None) -> dict[str, Path]:
        """Every map in the folders, by MD5 (brought up to date first)."""
        for folder in folders:
            self.refresh(folder, progress)
        out: dict[str, Path] = {}
        with self._db() as con:
            rows = con.execute("SELECT path, md5 FROM beatmaps WHERE md5 IS NOT NULL").fetchall()
        for folder in reversed(folders):   # earlier folders win
            prefix = str(folder).rstrip(os.sep) + os.sep
            out.update({md5: Path(path) for path, md5 in rows if path.startswith(prefix)})
        return out


# ---------------------------------------------------------------------------
# Reading replays into records and summaries, on several cores
# ---------------------------------------------------------------------------

POOL_FROM = 20        # replays; fewer are read faster without starting processes
_CHUNK = 8


@dataclass(frozen=True)
class ReadReplay:
    """What a profile keeps of a replay, made in another process."""
    record: dict
    summary: bytes      # ReplaySummary.packed()


def read_replay(job: tuple[Path, Path]) -> ReadReplay | None:
    """(replay, its map) → its record and summary; None if one of them is damaged."""
    path, osu_path = job
    try:
        replay, beatmap = parse_osr(str(path)), parse_osu(osu_path)
        record = profile.ProfileManager.build_record(replay, beatmap, analyze(replay, beatmap),
                                                     osr_path=path, osu_path=osu_path)
        summary = profile.ReplaySummary.of(read_patterns(replay, beatmap), replay.mod_rate, extra_presses(replay, beatmap))
    except Exception:
        return None
    return ReadReplay(record, summary.packed())


def read_replays(jobs: list[tuple[Path, Path]]) -> Iterator[ReadReplay | None]:
    """read_replay of each, in order."""
    if len(jobs) < POOL_FROM:
        yield from map(read_replay, jobs)
        return
    pool = ProcessPoolExecutor(max(1, (os.cpu_count() or 2) - 2))
    try:
        yield from pool.map(read_replay, jobs, chunksize=_CHUNK)
    finally:                                                    # cancelled: what hasn't begun isn't done
        pool.shutdown(cancel_futures=True)
