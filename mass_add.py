"""Batch helpers: find many replays' beatmaps with one scan of the Songs folder."""
import hashlib
from pathlib import Path

from osr_parser import parse_osr
from osu_parser import parse_osu
from pattern_reader import read_patterns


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
    """Load a batch of one player's replays → (dominant player name, [(records, mod_rate, md5)])."""
    runs, names = [], {}
    for p in paths:
        if (x := load_records(p, index)):
            replay, records = x
            runs.append((records, replay.mod_rate, replay.replay_md5))
            names[replay.player_name] = names.get(replay.player_name, 0) + 1
    return (max(names, key=names.get) if names else None), runs
