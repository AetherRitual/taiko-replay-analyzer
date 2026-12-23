#!/usr/bin/env python3
"""
Makes examples.json.gz, the players the app compares with — docs/app.md §5.

    python examples.py

Reads `player profile replays/` (one folder of replays per player); the maps must be in
your beatmap folders. Run it after any change to the analysis.
"""
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import config as cfg
from mass_add import BeatmapIndex
from osr_header import read_osr_header
from osr_parser import parse_osr
from osu_install import find_lazer, find_stable
from osu_parser import parse_osu
from pattern_reader import extra_presses, read_patterns
from profile import EXAMPLES_PATH, StoredPlaystyle, build_playstyle, pack_examples

REPLAYS = Path(__file__).parent / "player profile replays"


def build_player(folder: Path, index: dict[str, Path]) -> StoredPlaystyle:
    """One folder's player, named as in most of its replays."""
    replays, names, maps = [], Counter(), {}
    for path in sorted(folder.glob("*.osr")):
        header = read_osr_header(path)
        names[header.player_name] += 1
        if header.beatmap_md5 in index:
            replays.append((header.replay_md5, lambda p=path, osu=index[header.beatmap_md5]: _run(p, osu)))
            maps[header.replay_md5] = header.beatmap_md5
    return build_playstyle(names.most_common(1)[0][0], replays, maps=maps)


def _run(path: Path, osu: Path):
    replay, beatmap = parse_osr(str(path)), parse_osu(osu)
    return read_patterns(replay, beatmap), replay.mod_rate, extra_presses(replay, beatmap)


def main() -> None:
    stable = find_stable()
    songs = cfg.get_songs_folder() or (stable.songs if stable is not None else None)
    folders = [f for f in (songs, cfg.get_lazer_folder() or find_lazer()) if f is not None]
    if not folders:
        sys.exit("osu! wasn't found: set songs_folder in config.txt.")
    index = BeatmapIndex().all(folders)
    of_players = sorted(d for d in REPLAYS.iterdir() if d.is_dir())
    with ProcessPoolExecutor() as pool:
        players = list(pool.map(build_player, of_players, [index] * len(of_players)))
    EXAMPLES_PATH.write_bytes(pack_examples(players))
    for p in players:
        print(f"{p.player:<20} {p.profile.replay_count:>4} replays")
    print(f"{EXAMPLES_PATH.name}: {EXAMPLES_PATH.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
