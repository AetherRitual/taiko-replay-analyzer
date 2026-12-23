"""The replays osu! keeps by itself, and the app's own copies of them — docs/app.md §4."""
import os
import re
import shutil
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import profile
from mass_add import BeatmapIndex, read_lazer_file
from osr_header import read_osr_header
from osr_parser import OsrReplay
from osu_install import stable_of

_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')     # not allowed in Windows file names
_NAME_MAX = 120                                     # characters; Windows allows 259 for the whole path


@dataclass(frozen=True)
class KeptReplay:
    """A taiko replay somewhere in osu!'s folders."""
    path: Path
    player: str
    beatmap_md5: str
    replay_md5: str


def own_store(songs: Path | None) -> Path | None:
    """Where stable keeps the replays of local scores."""
    return stable_of(songs).folder / "Data" / "r" if songs is not None else None


def saved_folders(songs: Path | None, lazer: Path | None) -> list[Path]:
    """Where the player's own saved replays are: stable's Replays (F2) and lazer's exports."""
    folders = [stable_of(songs).folder / "Replays"] if songs is not None else []
    if lazer is not None:
        folders.append(lazer.parent / "exports")
    return [f for f in folders if f.is_dir()]


def is_osus_copy(path: Path, songs: Path | None, lazer: Path | None) -> bool:
    """Is this a replay osu! keeps for itself, and deletes with its score?"""
    stores = [f for f in (own_store(songs), lazer) if f is not None]
    return any(f in path.parents for f in stores)


def _headers(folder: Path, since: float = 0.0) -> list[tuple[float, Path, OsrReplay]]:
    """(file time, path, header) of the .osr files in a folder that are newer than since."""
    out = []
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return []
    for entry in entries:
        if not entry.name.lower().endswith(".osr") or not entry.is_file():
            continue
        mtime = entry.stat().st_mtime
        if mtime <= since:
            continue
        try:
            out.append((mtime, Path(entry.path), read_osr_header(entry.path)))
        except Exception:   # still being written, or not a replay
            continue
    return out


def kept_replays(songs: Path | None, lazer: Path | None,
                 progress: Callable[[int, int], None] | None = None) -> list[KeptReplay]:
    """Every osu!taiko replay in osu!'s folders, each once."""
    found = [KeptReplay(path, r.player_name, r.beatmap_md5, r.replay_md5)
             for folder in [*saved_folders(songs, lazer), own_store(songs)] if folder is not None
             for _, path, r in _headers(folder) if r.mode == 1]
    if lazer is not None:
        index = BeatmapIndex()
        index.refresh(lazer, progress)
        found += [KeptReplay(*row) for row in index.taiko_replays(lazer)]
    return list({r.replay_md5: r for r in reversed(found)}.values())       # the saved ones win


def players(replays: Iterable[KeptReplay]) -> list[tuple[str, int]]:
    """(name, replays) of each player with a name, the most first. Stable and lazer can write one in different cases."""
    spellings: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in replays:
        if r.player.strip():
            spellings[r.player.lower()][r.player] += 1
    out = [(max(names, key=lambda n: (names[n], n)), sum(names.values())) for names in spellings.values()]
    return sorted(out, key=lambda p: (-p[1], p[0].lower()))


def new_in_store(songs: Path | None, lazer: Path | None, since: float) -> list[tuple[float, Path, OsrReplay]]:
    """What came into osu!'s own stores after since. In lazer's only the folders that changed are looked into."""
    store = own_store(songs)
    out = _headers(store, since) if store is not None else []
    if lazer is None:
        return out
    for top in _subfolders(lazer):
        for sub in _subfolders(top.path):
            if sub.stat().st_mtime <= since:
                continue
            for entry in os.scandir(sub.path):
                mtime = entry.stat().st_mtime
                if mtime > since and entry.is_file() and (r := read_lazer_file(Path(entry.path))[1]) is not None:
                    out.append((mtime, Path(entry.path), r))
    return out


def new_replays(folders: Iterable[Path], since: float, known: set[str], kept: Iterable[tuple[float, Path, OsrReplay]] = (),
                usernames: Iterable[str] = ()) -> tuple[list[tuple[Path, OsrReplay]], float]:
    """
    osu!taiko replays (without their key presses) in the folders written after `since` (a file time) that no
    profile has yet, oldest first, and the newest file time seen. kept: those of new_in_store, of which only the
    plays of a username that has a profile count (lower case): the other people's in there were only watched.
    """
    saved = [f for folder in folders for f in _headers(folder, since)]
    kept = list(kept)
    mine = set(usernames)
    new = {}
    for mtime, path, r in sorted(saved + [f for f in kept if f[2].player_name.lower() in mine], key=lambda f: f[0]):
        if r.mode == 1 and r.replay_md5 not in known:
            new.setdefault(r.replay_md5, (path, r))
    return list(new.values()), max([since, *(f[0] for f in saved + kept)])


def _subfolders(folder: str | Path) -> list[os.DirEntry]:
    try:
        return [e for e in os.scandir(folder) if e.is_dir()]
    except OSError:
        return []


def copies_folder() -> Path:
    return profile.data_dir() / "replays"


def copy_replay(source: Path, player: str, title: str, date: str, replay_md5: str) -> Path:
    """The app's own copy of a replay, named after its map; the one that's there already if it was copied before."""
    name = _UNSAFE.sub("_", f"{title} ({date})")[:_NAME_MAX].strip()
    folder = copies_folder() / (_UNSAFE.sub("_", player).strip(" .") or "_")
    target = folder / f"{name} {replay_md5[:8]}.osr"
    if not target.exists():
        folder.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(".part")
        shutil.copyfile(source, part)
        part.replace(target)            # never half a replay under its name
    return target
