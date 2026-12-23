"""
Batch helpers, and the beatmap index: beatmap MD5 → .osu file for osu!stable's
Songs folder and lazer's files folder, kept in cache.db and updated
incrementally, so finding a replay's map never means hashing every map again.
"""
import hashlib
import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

import profile

from osr_parser import parse_osr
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


def _map_md5(path: Path, lazer: bool) -> str | None:
    """MD5 of a beatmap file; None for anything else (lazer keeps audio and images in the same folder)."""
    try:
        if lazer:
            with path.open("rb") as f:
                if b"osu file format" not in f.read(64):
                    return None
        return hashlib.md5(path.read_bytes()).hexdigest()
    except OSError:
        return None


class BeatmapIndex:
    """Beatmap MD5 → path for any number of folders (stable Songs, lazer files), in cache.db."""
    _updated: dict[str, float] = {}   # folder → when it was last walked, this session

    def __init__(self):
        self.path = profile.PROFILE_DIR.parent / "cache.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as con:
            con.execute("CREATE TABLE IF NOT EXISTS beatmaps (path TEXT PRIMARY KEY, mtime REAL NOT NULL, md5 TEXT)")
            con.execute("CREATE INDEX IF NOT EXISTS beatmaps_md5 ON beatmaps (md5)")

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
        changed, seen = [], set()
        for i, p in enumerate(paths):
            if progress and i % 500 == 0:
                progress(i, len(paths))
            s = str(p)
            seen.add(s)
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            if known.get(s) != mtime:
                changed.append((s, mtime, _map_md5(p, lazer)))
        with self._db() as con:
            con.executemany("INSERT OR REPLACE INTO beatmaps VALUES (?, ?, ?)", changed)
            con.executemany("DELETE FROM beatmaps WHERE path = ?", [(p,) for p in known.keys() - seen])
        self._updated[key] = time.time()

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
