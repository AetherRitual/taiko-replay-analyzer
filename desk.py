#!/usr/bin/env python3
"""
Data for the replay desk on Hyprland workspace 15 (a Quickshell desk in the
author's ~/.config/quickshell/dashboard). Each command prints one JSON object.

    desk.py recent --profile NAME [--limit N]   recent replays, new ones in the osu! folders, weak spots
    desk.py issues REPLAY.osr                    a replay's issues (as the viewer's Issues tab lists them)
    desk.py practice REPLAY.osr START END        a practice diff of the part START–END ms (docs/practice-diffs.md)
    desk.py watch REPLAY.osr [--at MS]           open the replay in the app, at the issue starting at MS
"""
import os

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")   # stdout is the JSON

import argparse
import datetime
import json
import subprocess
import sys
from pathlib import Path

import config as cfg
from app import load_replay, new_replays, watch_folders
from osr_parser import parse_osr
from osu_parser import detect_lazer_folder, detect_songs_folder
from pattern_stats import describe, find_pattern_weakness
from practice import can_practice, import_into_osu, write_practice_diff
from problems import find_weak_zones
from profile import ProfileManager, playstyle_for
from viewer import WHOLE_REPLAY_KINDS, Viewer, replay_issues

ROOT = Path(__file__).parent
RECENT_LIMIT = 30
PATTERN_LIMIT = 8      # weak patterns shown


def _folders() -> tuple[Path | None, Path | None]:
    """The stable Songs folder and lazer's files folder, as the app finds them."""
    return (cfg.get_songs_folder() or detect_songs_folder(),
            cfg.get_lazer_folder() or detect_lazer_folder())


def _map_folders() -> list[Path]:
    return [f for f in _folders() if f is not None and f.is_dir()]


def _date(filetime: int) -> str:
    """A replay's Windows FILETIME as YYYY-MM-DD."""
    try:
        unix = (filetime - 621_355_968_000_000_000) / 10_000_000
        return datetime.datetime.fromtimestamp(unix, datetime.UTC).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return ""


def _mtime(path: str | None) -> float:
    try:
        return os.stat(path).st_mtime if path else 0.0
    except OSError:
        return 0.0


def _title_from_file(path: Path, player: str) -> str:
    """A map title from a replay's file name: stable's 'Player - Map (date) Taiko', lazer's 'Player playing Map (date)'."""
    stem = path.stem
    for prefix in (f"{player} - ", f"{player} playing "):
        if stem.startswith(prefix):
            stem = stem[len(prefix):]
    return stem.rsplit(" (", 1)[0] if " (" in stem else stem


def recent(profile_name: str, limit: int = RECENT_LIMIT) -> dict:
    pm = ProfileManager()
    profile = pm.find_profile(profile_name)
    if profile is None:
        return {"error": f"No profile named {profile_name}"}
    names = {n.lower() for n in [profile["display_name"], *profile.get("aliases", [])]}

    # Replays in the osu! folders that no profile has yet: just played, not added
    found, _ = new_replays(watch_folders(*_folders()), 0.0, pm.replay_md5s())
    inbox = [{
        "osr": str(p), "md5": r.replay_md5, "date": _date(r.timestamp),
        "title": _title_from_file(p, r.player_name), "mods": r.mod_string,
        "acc": round(r.accuracy, 2), "n100": r.n100, "nmiss": r.nmiss, "ur": None,
        "new": True, "t": _mtime(str(p)),
    } for p, r in found if r.player_name.lower() in names]

    records = sorted(profile["replays"], key=lambda r: r.get("date", ""), reverse=True)[:limit * 2]
    saved = [{
        "osr": r.get("osr_path", ""), "md5": r["replay_md5"], "date": r.get("date", ""),
        "title": r.get("beatmap_title", "?"), "mods": r.get("mods") or "NM",
        "acc": round(r.get("accuracy", 0.0), 2), "n100": r.get("n100", 0), "nmiss": r.get("nmiss", 0),
        "ur": r.get("ur"), "new": False, "t": _mtime(r.get("osr_path")),
    } for r in records if r.get("osr_path")]
    replays = sorted(inbox + saved, key=lambda e: (e["date"], e["t"]), reverse=True)[:limit]

    own, peers = playstyle_for(profile["display_name"])
    weak_zones, patterns = [], []
    if own is not None:
        weak_zones = [{"text": f.description, "zone": list(f.evidence["zone_ms"])}
                      for f in find_weak_zones(own.profile, {n: e.profile for n, e in peers.items()})]
        if own.patterns is not None:
            pattern_peers = {n: e.patterns for n, e in peers.items() if e.patterns is not None}
            patterns = [{"text": describe(f.breakdown, f.key), "kind": f.breakdown.value, "n": f.cell.n,
                         "ratio": round(f.cell.ratio, 2), "peers": round(f.peer_ratio, 2) if f.peer_ratio else None}
                        for f in find_pattern_weakness(own.patterns, pattern_peers)[:PATTERN_LIMIT]]
    return {
        "profile": profile["display_name"],
        "replay_count": profile["replay_count"],
        "built": own.built if own is not None else None,
        "built_from": own.profile.replay_count if own is not None else 0,
        "replays": replays,
        "weak_zones": weak_zones,
        "patterns": patterns,
    }


def issues(osr: Path) -> dict:
    loaded = load_replay(osr, _map_folders())
    replay = loaded.replay
    head = {"osr": str(osr), "player": replay.player_name, "mods": replay.mod_string,
            "acc": round(replay.accuracy, 2), "n300": replay.n300, "n100": replay.n100, "nmiss": replay.nmiss}
    if replay.mode != 1:
        return head | {"error": "Not an osu!taiko replay"}
    if loaded.beatmap is None:
        return head | {"error": "The map isn't in your beatmap folders"}
    b = loaded.beatmap
    listed, _ = replay_issues(loaded.analysis, loaded.playstyle)
    practicable = can_practice(loaded.osu_path)
    return head | {
        "title": f"{b.artist} - {b.title} [{b.version}]",
        "ur": round(loaded.analysis.ur / replay.mod_rate, 1),
        "length_ms": b.hit_objects[-1].time if b.hit_objects else 0,
        "can_practice": practicable,
        "issues": [{
            "start": p.start_ms, "end": p.end_ms, "kind": p.kind,
            "label": Viewer.ISSUE_KINDS.get(p.kind, (p.kind,))[0],
            "text": p.description, "severity": round(p.severity, 2),
            "whole": p.kind in WHOLE_REPLAY_KINDS,
            "practice": practicable and p.kind not in WHOLE_REPLAY_KINDS,
        } for p in listed],
    }


def practice(osr: Path, start_ms: float, end_ms: float) -> dict:
    loaded = load_replay(osr, _map_folders())
    if loaded.osu_path is None:
        return {"error": "The map isn't in your beatmap folders"}
    if not can_practice(loaded.osu_path):
        return {"error": "Only maps in the osu!stable Songs folder can get practice diffs"}
    rate = loaded.replay.mod_rate
    diff = write_practice_diff(loaded.osu_path, start_ms, end_ms, rate)
    return {"ok": True, "version": diff.version, "notes": diff.notes, "path": str(diff.path),
            "importing": import_into_osu(diff.path),
            "speed": None if rate == 1.0 else "DT" if rate > 1 else "HT"}


def watch(osr: Path, at_ms: float | None) -> dict:
    """Start the app with this replay; the window manager places it (workspace 15)."""
    cmd = [sys.executable, str(ROOT / "main.py"), str(osr)]
    if at_ms is not None:
        cmd += ["--at", str(at_ms)]
    subprocess.Popen(cmd, cwd=ROOT, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JSON for the replay desk (workspace 15)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("recent")
    p.add_argument("--profile", required=True)
    p.add_argument("--limit", type=int, default=RECENT_LIMIT)
    p = sub.add_parser("issues")
    p.add_argument("osr", type=Path)
    p = sub.add_parser("practice")
    p.add_argument("osr", type=Path)
    p.add_argument("start", type=float)
    p.add_argument("end", type=float)
    p = sub.add_parser("watch")
    p.add_argument("osr", type=Path)
    p.add_argument("--at", type=float)
    args = parser.parse_args(argv)

    try:
        if args.cmd == "recent":
            out = recent(args.profile, args.limit)
        elif args.cmd == "issues":
            out = issues(args.osr)
        elif args.cmd == "practice":
            out = practice(args.osr, args.start, args.end)
        else:
            out = watch(args.osr, args.at)
    except Exception as e:   # the desk shows it instead of going blank
        out = {"error": f"{type(e).__name__}: {e}"}
    print(json.dumps(out))
    return 1 if "error" in out else 0


if __name__ == "__main__":
    sys.exit(main())
