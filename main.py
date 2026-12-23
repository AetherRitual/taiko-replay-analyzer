#!/usr/bin/env python3
"""
osu!Taiko Replay Analyzer & Viewer
Usage:
    python main.py                 (opens the app: replays, profiles and tools)
    python main.py <replay.osr>    (opens the app with this replay)
    python main.py --help          (the command-line tools)
"""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()   # the installed app starts itself for each extra process, which ends here: before the imports, to be quick

import ctypes
import os
import sys
import math
import argparse
import datetime
import traceback
from pathlib import Path

import pygame

from app import App
from osr_parser import parse_osr
from osu_install import find_lazer, find_stable
from osu_parser import parse_osu, find_beatmap_by_md5
from pattern_reader import read_patterns, DensityBucket
from classifier import build_profile, label
from mass_add import is_lazer_folder, load_records, md5_index, osr_paths, player_runs
from problems import find_replay_problems, find_weak_zones, compare_to_peers
from profile import ProfileManager, data_dir, playstyle_for, save_playstyle
from version import VERSION
import config as cfg

WINDOW_CLASS = "taiko-replay-analyzer"


def _songs_folder() -> Path | None:
    """osu!stable's Songs folder: the one in the settings, else the one found."""
    if (folder := cfg.get_songs_folder()) is not None:
        return folder
    stable = find_stable()
    return stable.songs if stable is not None else None


# ---------------------------------------------------------------------------
# Profile command handlers (no pygame needed)
# ---------------------------------------------------------------------------

def _cmd_dump_patterns(args) -> None:
    """
    Dump pattern-layer NoteRecords for a replay to stdout. No pygame needed.

    Usage:
        python main.py --dump-patterns replay.osr --osu map.osu
        python main.py --dump-patterns replay.osr [--songs /path]
    """
    osr_path = Path(args.dump_patterns)
    if not osr_path.exists():
        print(f"Error: replay not found: {osr_path}", file=sys.stderr)
        sys.exit(1)

    replay = parse_osr(str(osr_path))
    print(f"Replay:  {replay.player_name}  {replay.mod_string}")

    # --- Locate beatmap ---
    if args.osu:
        osu_path = Path(args.osu)
        if not osu_path.exists():
            print(f"Error: beatmap not found: {osu_path}", file=sys.stderr)
            sys.exit(1)
        beatmap = parse_osu(osu_path)
    else:
        songs_folder = (
            Path(args.songs) if args.songs
            else _songs_folder() or find_lazer()
        )
        if not songs_folder or not songs_folder.exists():
            print("Error: beatmap not found. Provide --osu or --songs.", file=sys.stderr)
            sys.exit(1)
        print(f"Searching for beatmap in {songs_folder} ...")
        osu_path = find_beatmap_by_md5(songs_folder, replay.beatmap_md5)
        if not osu_path:
            print(f"Error: beatmap MD5 {replay.beatmap_md5} not found.", file=sys.stderr)
            sys.exit(1)
        beatmap = parse_osu(osu_path)

    print(f"Beatmap: {beatmap.artist} - {beatmap.title} [{beatmap.version}]")

    # --- Run pipeline ---
    records = read_patterns(replay, beatmap)
    print(f"Notes:   {len(records)}")
    in_stream = sum(1 for r in records if r.in_stream)
    n_streams = len({r.stream_id for r in records if r.stream_id is not None})
    print(f"Streams: {n_streams}  ({in_stream} notes in-stream)")
    print()

    # --- Table header ---
    col_w = {
        "idx":    5, "time":  8, "color":  4, "big":  3,
        "snap":   5, "bucket": 5, "qual":   5, "offset": 7,
        "finger": 7, "hand":   4, "stream": 18,
    }

    def _row(*cells):
        keys = list(col_w)
        return "  ".join(str(c).ljust(col_w[k]) for k, c in zip(keys, cells))

    header = _row(
        "idx", "time", "col", "big", "snap", "bkt",
        "qual", "offset", "finger", "hand", "stream",
    )
    print(header)
    print("-" * len(header))

    bucket_abbrev = {
        DensityBucket.SLOW: "slow",
        DensityBucket.MAIN: "main",
        DensityBucket.FAST: "fast",
    }

    for i, r in enumerate(records):
        offset_str = f"{r.offset_ms:+.1f}" if not math.isnan(r.offset_ms) else "miss"
        finger_str = (
            "+".join(f.value for f in sorted(r.fingers_pressed, key=lambda f: f.value))
            if r.fingers_pressed else "-"
        )
        hand_str   = r.hand.value if r.hand else "-"

        if r.in_stream:
            stream_str = (
                f"s{r.stream_id}[{r.stream_position}]"
                + ("^" if r.is_first_in_stream else "")
                + ("$" if r.is_last_in_stream else "")
            )
        else:
            stream_str = ""

        print(_row(
            i,
            r.time_ms,
            r.color[:3],
            "Y" if r.is_big else "n",
            f"1/{r.snapping}",
            bucket_abbrev[r.density_bucket],
            r.hit_quality,
            offset_str,
            finger_str,
            hand_str,
            stream_str,
        ))


def _fmt_rate(x: float | None) -> str:
    return "  n/a" if x is None else f"{x:5.1%}"


def _beatmap_index(args) -> dict[str, Path]:
    songs_folder = Path(args.songs) if args.songs else _songs_folder()
    if not songs_folder or not songs_folder.exists():
        print("Error: Songs folder not found. Provide --songs.", file=sys.stderr)
        sys.exit(1)
    print(f"Indexing beatmaps in {songs_folder} ...")
    return md5_index(songs_folder)


def _cmd_classify(args) -> None:
    """
    Classify a player from one or more replays (§4). No pygame needed.

    Usage:
        python main.py --classify replay.osr [more.osr ...] [--songs /path]
        python main.py --classify /folder/of/replays [--songs /path]
    """
    paths = osr_paths(args.classify)
    if not paths:
        print("Error: no .osr files given.", file=sys.stderr)
        sys.exit(1)
    index = _beatmap_index(args)

    replays = []
    skipped = 0
    print(f"\n{'replay':60} {'mods':10} label (single replay — indicative)")
    for path in paths:
        loaded = load_records(path, index)
        if loaded is None:
            skipped += 1
            continue
        replay, records = loaded
        replays.append((records, replay.mod_rate))
        one = build_profile([(records, replay.mod_rate)])
        print(f"{path.stem[:60]:60} {replay.mod_string:10} {label(one)}")

    if skipped:
        print(f"\n{skipped} replay(s) skipped — beatmap not found.")
    if not replays:
        sys.exit(1)

    p = build_profile(replays)
    start = (f"{p.start_hand.value} {_fmt_rate(p.start_hand_bias)}"
             if p.start_hand else "n/a")
    print(f"\n{'='*62}")
    print(f"  {len(replays)} replays   →   {label(p)}")
    print(f"{'='*62}")
    print(f"  Colour-change roll rate   {_fmt_rate(p.colour_change_roll_rate)}")
    print(f"  Alternation across gaps   {_fmt_rate(p.gap_alt_rate)}")
    print(f"  Slow-note alternation     {_fmt_rate(p.slow_alt_rate)}")
    print(f"  Alternation at 75–110ms   {_fmt_rate(p.transition_band_alt_rate)}")
    print(f"  Stream start hand         {start}")
    print(f"  Slow notes on right hand  {_fmt_rate(p.slow_right_hand_share)}")
    print(f"  Alt ceiling               "
          f"{f'~{p.alt_ceiling_ms}ms' if p.alt_ceiling_ms is not None else 'none found'}")
    print(f"  Miss rate                 {_fmt_rate(p.miss_rate)}")
    print()
    for bucket in DensityBucket:
        d = p.by_density[bucket]
        usage = " ".join(f"{f.value} {d.finger_usage.get(f, 0):4.0%}"
                         for f in sorted(d.finger_usage, key=lambda f: "M2 M1 K1 K2".index(f.value)))
        print(f"  {bucket.value:5} {d.note_count:6} notes   alt {_fmt_rate(d.hand_alt_rate)}   {usage}")


def _mmss(ms: int) -> str:
    return f"{ms // 60000}:{ms // 1000 % 60:02d}"


def _cmd_save_baseline(args) -> None:
    """
    Build playstyle profiles from batches of replays and store them (§5.2).
    Each folder argument is one player; loose .osr files together form one player.

    Usage:
        python main.py --save-baseline /player/replays [/other/player ...] [--songs /path]
    """
    folders = [Path(p) for p in args.save_baseline if Path(p).is_dir()]
    loose = [Path(p) for p in args.save_baseline if not Path(p).is_dir()]
    batches = [osr_paths([str(f)]) for f in folders] + ([loose] if loose else [])
    index = _beatmap_index(args)

    for paths in batches:
        player, runs = player_runs(paths, index)
        if not runs:
            print(f"  skipped: no replays with beatmaps in {paths[0].parent if paths else '?'}")
            continue
        stored, path = save_playstyle(player, runs)
        print(f"  {player:20} {len(runs):4} replays  →  {label(stored.profile)}")
        print(f"  {'':20} saved to {path}")


def _cmd_problems(args) -> None:
    """
    Find playstyle problems in a replay (§5), judged against the player's stored
    baseline (see --save-baseline). Every other stored profile is a peer.
    No pygame needed.

    Usage:
        python main.py --problems replay.osr [--songs /path]
        python main.py --problems replay.osr --baseline /player/replays   (build in-run)
    """
    index = _beatmap_index(args)
    target = Path(args.problems)
    loaded = load_records(target, index)
    if loaded is None:
        print(f"Error: beatmap for {target.name} not found.", file=sys.stderr)
        sys.exit(1)
    replay, records = loaded

    own, stored_peers = playstyle_for(replay.player_name)
    note = ""
    if args.baseline:
        # Built in-run; excludes the replay under analysis (§5.2)
        paths = [p for p in osr_paths(args.baseline) if p.resolve() != target.resolve()]
        _, runs = player_runs(paths, index)
        baseline = build_profile((recs, rate) for recs, rate, *_ in runs)
    elif own is not None:
        baseline = own.profile
        if replay.replay_md5 in own.replay_md5s:
            note = "  (this replay is part of the stored baseline)"
    else:
        print(f"Error: no stored baseline for {replay.player_name}. "
              f"Run --save-baseline on their replays, or pass --baseline.", file=sys.stderr)
        sys.exit(1)
    peers = {name: e.profile for name, e in stored_peers.items()}

    print(f"\n{'='*62}")
    print(f"  {target.stem}")
    print(f"  Player: {replay.player_name}   Mods: {replay.mod_string}")
    print(f"  Baseline: {baseline.replay_count} replays → {label(baseline)}{note}")
    print(f"{'='*62}")

    problems = find_replay_problems(records, replay.mod_rate, baseline)
    if not problems:
        print("\n  No playstyle problems in this replay.")
    for p in problems:
        span = _mmss(p.start_ms) if p.kind == "alt_break" else "whole replay"
        print(f"  [{p.severity:.1f}] {span:>12}  {p.description}")

    print(f"\n  Compared with {len(peers)} stored peer profile(s):")
    findings = find_weak_zones(baseline, peers) + compare_to_peers(baseline, peers)
    for f in findings:
        print(f"  {f.description}")
    if not findings:
        print("  (none — save more players with --save-baseline)")


def _cmd_create_profile(args) -> None:
    pm   = ProfileManager()
    name = args.create_profile.strip()
    new_aliases = [a.strip() for a in args.aliases.split(",")
                   if a.strip()] if args.aliases else []

    existing = pm.find_profile(name)
    if existing:
        print(f"\n  Profile already exists: '{existing['display_name']}'")
        print(f"  Current aliases: {', '.join(existing['aliases'])}")
        added = []
        for alias in new_aliases:
            if alias not in existing["aliases"]:
                pm.add_alias(existing, alias)
                added.append(alias)
        if added:
            print(f"  Added aliases: {', '.join(added)}")
        else:
            print("  No new aliases to add.")
    else:
        layout  = args.layout.upper() if args.layout else "KDDK"
        profile = pm.create_profile(name, layout=layout)
        for alias in new_aliases:
            if alias and alias not in profile["aliases"]:
                pm.add_alias(profile, alias)
        print(f"  Layout:  {profile['layout']}")
        print(f"  Aliases: {', '.join(profile['aliases'])}")


def _cmd_delete_profile(args) -> None:
    pm      = ProfileManager()
    name    = args.delete_profile.strip()
    profile = pm.find_profile(name)
    if not profile:
        print(f"\n  No profile found for '{name}'")
        return
    print(f"\n  Profile:  {profile['display_name']}")
    print(f"  Aliases:  {', '.join(profile['aliases'])}")
    print(f"  Replays:  {len(profile.get('replays', []))}")
    if input("  Delete this profile? [y/N]: ").strip().lower() == "y":
        pm.delete_profile(profile)
        cfg.refresh()
        print("  Deleted.")
    else:
        print("  Cancelled.")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="osu!Taiko Replay Analyzer")
    parser.add_argument("replay",      nargs="?", help="Path to .osr replay file")
    parser.add_argument("--songs",     help="Path to osu! Songs folder")
    parser.add_argument("--at", type=float, metavar="MS",
                        help="With a replay: open it at the issue starting at this map time (ms)")
    parser.add_argument("--mass-add",  action="store_true",
                        help="Open the app at 'Add a folder of replays'")
    parser.add_argument("--profile",   nargs="?", const="",
                        help="Open the app at a player's profile (the last one opened without a name)")
    parser.add_argument("--create-profile", metavar="NAME",
                        help="Create a player profile (no replay needed)")
    parser.add_argument("--aliases", metavar="ALIAS1,ALIAS2,...",
                        help="Comma-separated aliases for --create-profile")
    parser.add_argument("--layout", default=None,
                        help="Player layout for --create-profile: KDDK, DDKK, or KKDD. "
                             "Defaults to KDDK.")
    parser.add_argument("--delete-profile", metavar="NAME",
                        help="Delete a player profile by name or alias")
    parser.add_argument("--portable", action="store_true",
                        help="Open replays without their beatmaps (playstyle from key presses only)")
    parser.add_argument("--dump-patterns", metavar="REPLAY.OSR",
                        help="Dump pattern-layer NoteRecords to stdout (no display needed)")
    parser.add_argument("--osu", metavar="MAP.OSU",
                        help="Explicit .osu path for --dump-patterns (bypasses MD5 search)")
    parser.add_argument("--classify", metavar="PATH", nargs="+",
                        help="Classify playstyle from .osr files and/or folders of them")
    parser.add_argument("--save-baseline", metavar="PATH", nargs="+",
                        help="Build and store playstyle profiles; each folder is one player")
    parser.add_argument("--problems", metavar="REPLAY.OSR",
                        help="Find playstyle problems in a replay against the stored baseline")
    parser.add_argument("--baseline", metavar="PATH", nargs="+",
                        help="Build the --problems baseline from these replays instead of the stored one")
    args = parser.parse_args()

    # --- Create-profile mode (no pygame needed) ---
    if args.create_profile:
        _cmd_create_profile(args)
        return

    # --- Delete-profile mode (no pygame needed) ---
    if args.delete_profile:
        _cmd_delete_profile(args)
        return

    # --- Dump-patterns mode (no pygame needed) ---
    if args.dump_patterns:
        _cmd_dump_patterns(args)
        return

    # --- Classify mode (no pygame needed) ---
    if args.classify:
        _cmd_classify(args)
        return

    # --- Save-baseline mode (no pygame needed) ---
    if args.save_baseline:
        _cmd_save_baseline(args)
        return

    # --- Problems mode (no pygame needed) ---
    if args.problems:
        _cmd_problems(args)
        return

    # Keep config.txt profile list up to date
    cfg.refresh()

    # --- The app: replays, profiles and tools in one window ---
    # The window's class (Wayland app_id / X11 WM_CLASS), so a window manager rule
    # can place it (the author's Hyprland puts it on workspace 15)
    for var in ("SDL_VIDEO_WAYLAND_WMCLASS", "SDL_VIDEO_X11_WMCLASS", "SDL_APP_ID"):
        os.environ.setdefault(var, WINDOW_CLASS)
    os.environ.setdefault("SDL_WINDOWS_DPI_AWARENESS", "permonitorv2")     # sharp on a scaled Windows screen
    pygame.init()
    pygame.mixer.pre_init(44100, -16, 2, 512)
    pygame.mixer.init()
    screen = pygame.display.set_mode(_window_size(), pygame.RESIZABLE | pygame.DOUBLEBUF)
    pygame.display.set_caption("Taiko Replay Analyzer")
    songs_folder = lazer_folder = None
    if not args.portable:
        if args.songs:   # either kind of folder
            given = Path(args.songs)
            if is_lazer_folder(given):
                lazer_folder = given
            else:
                songs_folder = given
        songs_folder = songs_folder or _songs_folder()
        lazer_folder = lazer_folder or cfg.get_lazer_folder() or find_lazer()
    try:
        App(screen, songs_folder, lazer_folder).run(replay=args.replay, profile_name=args.profile or None,
                                                    mass_add=args.mass_add, at_ms=args.at)
    except Exception:
        _write_crash_log()
        raise
    finally:
        pygame.quit()


def _window_size() -> tuple[int, int]:
    """1920×1080, or 90% of a screen that's no bigger than that."""
    w, h = pygame.display.get_desktop_sizes()[0]
    return (1920, 1080) if w > 1920 and h > 1080 else (int(w * 0.9), int(h * 0.9))


CRASH_LOG = data_dir() / "crash.log"


def _write_crash_log() -> None:
    """The error and where it happened, in crash.log with the user's data, to send along with a bug report."""
    CRASH_LOG.parent.mkdir(parents=True, exist_ok=True)
    with CRASH_LOG.open("a", encoding="utf-8") as f:
        f.write(f"\n=== {datetime.datetime.now():%Y-%m-%d %H:%M:%S}  version {VERSION}  Python {sys.version.split()[0]}  "
                f"pygame {pygame.version.ver}  {sys.platform}\n")
        traceback.print_exc(file=f)
    text = f"The app crashed. The details are saved in {CRASH_LOG}: please send that file with a bug report."
    print(f"\n{text}", file=sys.stderr)
    if getattr(sys, "frozen", False):        # the installed app has no console to say it in
        ctypes.windll.user32.MessageBoxW(None, text, "Taiko Replay Analyzer", 0x10)


if __name__ == "__main__":
    main()
