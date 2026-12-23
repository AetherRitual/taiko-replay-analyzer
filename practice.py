"""
Practice difficulties (docs/practice-diffs.md): a problem part of a map, with
context around it, packed as an .osz that osu!stable imports into the map's folder.
"""
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from osu_parser import NOTE_DON, NOTE_KAT, BeatmapInfo, _parse_section

CONTEXT_S = 15.0          # seconds of context each side of the part, real time (§2)
TOOL_TAG = "taiko-replay-analyzer"      # on every difficulty this app makes (§3)
PRACTICE_TAG = "practice"
_UNSAFE_CHARS = re.compile(r'[\\/:*?"<>|]')   # not allowed in Windows file names
_MAX_PATH = 230           # folder + file name; Windows allows 259 with the "D:\\Songs\\" before it
_MADE_HERE = re.compile(rf"^(?:Tags\s*:.*(?<!\S){TOOL_TAG}(?!\S)|Version\s*:(?:.*\(practice \d+:\d\d|Nightmare (?:Speed|Stamina|Tech|Gaps|Everything|Odd snaps) \d+(?:%|\.\d)))", re.MULTILINE)
_RATE_EDIT = re.compile(r"^(?:Tags\s*:.*\bosutrainer\b|Version\s*:.*(?:\b(\d[.,]\d+) ?x|\bx ?(\d[.,]\d+)|\d ?bpm\b|(\d[.,]\d)x? ?rate))",
                        re.MULTILINE | re.IGNORECASE)          # the rate, if any, in a group: "x1.0" is the song's own speed
_RATE_IN_FILE = re.compile(r"\b\d\.\d+x|\bx\d\.\d+", re.IGNORECASE)      # audio 1.200x.mp3
_SAMPLE = 60              # notes compared to tell that two charts are one at two speeds
_BACKGROUND = re.compile(r'^0,0,"?([^",\r\n]+)', re.MULTILINE)


@dataclass(frozen=True)
class PracticeDiff:
    path: Path            # the .osz, in the Songs folder
    version: str
    notes: int            # hit objects kept


def practice_window(start_ms: float, end_ms: float, rate: float) -> tuple[float, float]:
    """The map-time window kept: the part plus CONTEXT_S real seconds each side (§2)."""
    context = CONTEXT_S * 1000.0 * rate
    return max(0.0, start_ms - context), end_ms + context


def practice_version(version: str, start_ms: float, end_ms: float) -> str:
    """The difficulty name: the original's plus the problem part (§3)."""
    clock = lambda ms: f"{int(ms // 60000)}:{int(ms // 1000 % 60):02d}"
    start, end = clock(start_ms), clock(end_ms)
    return f"{version} (practice {start}-{end})" if end != start else f"{version} (practice {start})"


def can_practice(osu_path: Path) -> bool:
    """Only maps in a stable Songs folder (§4); lazer's files are named by hash, without .osu."""
    return osu_path.suffix.lower() == ".osu"


def cut_practice(text: str, lo: float, hi: float, version: str) -> tuple[str, int]:
    """
    The .osu text with only the hit objects and breaks inside [lo, hi] and the
    practice metadata (§3); every other line unchanged. Returns (text, hit objects kept).
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    out: list[str] = []
    section = ""
    tags_seen = False
    metadata_end = None   # where to add Tags if the section has none
    kept = 0

    for line in text.splitlines(keepends=True):
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            if section == "Metadata" and not tags_seen:
                metadata_end = len(out)
            section = s[1:-1]
            out.append(line)
            continue
        ending = line[len(line.rstrip("\r\n")):]

        if section == "Metadata" and ":" in s:
            key, value = s.split(":", 1)
            key = key.strip()
            if key == "Version":
                line = f"Version:{version}{ending}"
            elif key == "BeatmapID":
                line = f"BeatmapID:0{ending}"
            elif key == "Tags":
                tags_seen = True
                line = f"Tags:{with_tags(value, PRACTICE_TAG)}{ending}"
        elif section == "Events" and s and not s.startswith("//"):
            parts = s.split(",")
            if parts[0] in ("2", "Break") and len(parts) >= 3:
                if not (lo <= float(parts[1]) and float(parts[2]) <= hi):
                    continue
        elif section == "HitObjects" and s:
            parts = s.split(",")
            if len(parts) >= 5:
                if not lo <= float(parts[2]) <= hi:
                    continue
                kept += 1
        out.append(line)

    if section == "Metadata" and not tags_seen:
        metadata_end = len(out)
    if metadata_end is not None:
        # after the section's last non-empty line
        i = metadata_end
        while i > 0 and not out[i - 1].strip():
            i -= 1
        out.insert(i, f"Tags:{with_tags('', PRACTICE_TAG)}{newline}")
    return "".join(out), kept


def write_practice_diff(osu_path: Path, start_ms: float, end_ms: float, rate: float) -> PracticeDiff:
    """Pack the practice diff of a problem part as an .osz in the Songs folder (§4)."""
    raw = osu_path.read_bytes().decode("utf-8", "surrogateescape")
    meta = _parse_section(raw, "Metadata")
    version = practice_version(meta.get("Version", ""), start_ms, end_ms)
    lo, hi = practice_window(start_ms, end_ms, rate)
    text, kept = cut_practice(raw, lo, hi, version)
    return PracticeDiff(pack_difficulty(osu_path, raw, version, text), version, kept)


def pack_difficulty(osu_path: Path, raw: str, version: str, text: str, more: Mapping[str, bytes] = {}) -> Path:
    """Pack a new difficulty made from a map's own (osu_path, raw), and the other files it needs, as an .osz in the Songs folder (§4)."""
    meta = _parse_section(raw, "Metadata")
    folder = osu_path.parent
    song = _UNSAFE_CHARS.sub("", f"{meta.get('Artist', '')} - {meta.get('Title', '')} ({meta.get('Creator', '')})")
    diff = _UNSAFE_CHARS.sub("", f" [{version}].osu")
    files = {song[:max(0, _MAX_PATH - len(folder.name) - len(diff))] + diff: text.encode("utf-8", "surrogateescape"), **more}
    if "." in folder.name:   # osu! drops the dots, so this one gets a folder of its own
        names = [_parse_section(raw, "General").get("AudioFilename", ""), *_BACKGROUND.findall(raw)]
        files |= {n: (folder / n).read_bytes() for n in names if n and (folder / n).is_file()}
    archive = folder.parent / f"{folder.name}.osz"
    _add_to_archive(archive, files)
    return archive


def with_tags(tags: str, kind: str) -> str:
    """A map's tags with the app's own added: its kind (PRACTICE_TAG and the like) and TOOL_TAG."""
    return " ".join(dict.fromkeys([*tags.split(), kind, TOOL_TAG]))


def is_made_here(text: str) -> bool:
    """
    Is this .osu one this app made? By TOOL_TAG, which stays when it's renamed, or by name: the ones
    made before 2026-12-20 don't have it. The tags "nightmare" and "practice" are on real maps too.
    """
    return _MADE_HERE.search(text) is not None


def is_rate_edit(text: str) -> bool:
    """Is this .osu a copy of another difficulty at another speed (osu!trainer, or named "1.1x", "(330bpm)")?"""
    for m in _RATE_EDIT.finditer(text):
        rate = next(filter(None, m.groups()), None)
        if rate is None or float(rate.replace(",", ".")) != 1:
            return True
    return False


def rate_edit_songs(maps: Sequence[tuple[BeatmapInfo, bool]]) -> set[str]:
    """
    The song files in a map folder that are another one of it at another speed, for the rate edits that don't
    say so. Known by a rate in the file's name when others have none (alone, it's how the song was uploaded), or by
    a chart that's on both: the original is the one more difficulties use, or the slower.
    maps: every difficulty, and whether is_rate_edit tells it is one.
    """
    uses = Counter(bm.audio_file for bm, edit in maps if not edit)
    songs = {bm.audio_file for bm, _ in maps}
    charts = [(bm.audio_file, [o for o in bm.hit_objects if o.kind in (NOTE_DON, NOTE_KAT)]) for bm, _ in maps]
    if len({audio for audio, _ in charts}) < 2:
        return set()
    colours = ["".join("K" if o.kind == NOTE_KAT else "D" for o in notes) for _, notes in charts]
    rated = {audio for audio in songs if _RATE_IN_FILE.search(audio)}
    slower: dict[str, set[str]] = defaultdict(set)      # the same chart on these, slower
    for i, (audio, notes) in enumerate(charts):
        start = len(notes) // 2 - _SAMPLE // 2
        if start < 0:
            continue
        part, pattern = [o.time - notes[start].time for o in notes[start:start + _SAMPLE]], colours[i][start:start + _SAMPLE]
        gaps = [b - a for a, b in zip(part, part[1:])]
        if len(set(pattern)) < 2 or max(gaps) < 1.5 * min(gaps):      # a plain stream could be any song's
            continue
        for k, (other, theirs) in enumerate(charts):
            at = colours[k].find(pattern) if other != audio else -1
            while at >= 0:
                rate = (theirs[at + _SAMPLE - 1].time - theirs[at].time) / part[-1]
                if abs(rate - 1) > 0.01 and all(abs(t * rate - (o.time - theirs[at].time)) <= 5 for t, o in zip(part, theirs[at:])):
                    a, b = (audio, other) if rate > 1 else (other, audio)
                    slower[a].add(b)
                    break
                at = colours[k].find(pattern, at + 1)
    out = rated if len(rated) < len(songs) else set()        # every difficulty's song counts: an edit's may be the original
    for audio in sorted(uses.keys() - out, key=lambda a: (-uses[a], len(slower[a]), a)):      # the likeliest original first
        if audio not in out:
            out |= slower[audio] | {a for a, others in slower.items() if audio in others}
    return out


def taken_versions(folder: Path) -> set[str]:
    """The difficulty names in a map folder, and in its .osz osu! hasn't imported yet."""
    names = [p.name for p in folder.glob("*.osu")]
    archive = folder.parent / f"{folder.name}.osz"
    if archive.exists():
        with zipfile.ZipFile(archive) as z:
            names += z.namelist()
    return {m[1] for n in names if (m := re.search(r"\[([^\[\]]*)\]\.osu$", n))}


def _add_to_archive(archive: Path, files: dict[str, bytes]):
    """Add files to an .osz, keeping what's in it: diffs osu! hasn't imported yet. osu! never sees it half-written."""
    part = archive.with_name(archive.name + ".part")
    try:
        if archive.exists():
            shutil.copyfile(archive, part)
        with zipfile.ZipFile(part, "a", zipfile.ZIP_DEFLATED) as z:
            for name in files.keys() - set(z.namelist()):
                z.writestr(name, files[name])
        os.replace(part, archive)
    finally:
        part.unlink(missing_ok=True)


def _osu_running() -> bool:
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            if comm.read_text().strip() == "osu!.exe":
                return True
        except OSError:   # the process ended meanwhile
            continue
    return False


def wait_for_import(archive: Path, timeout_s: float = 10.0):
    """Until a running osu! is done with an .osz sent to it: it deletes it then, with whatever was added meanwhile."""
    end = time.monotonic() + timeout_s
    while archive.exists() and time.monotonic() < end and _osu_running():
        time.sleep(0.1)


def import_into_osu(archive: Path) -> bool:
    """
    Have a running osu!stable (osu-winello) import the .osz now. False if it isn't
    running: it then imports the .osz itself, the next time song select opens (§4).
    """
    launcher = shutil.which("osu-wine") or str(Path.home() / ".local/bin/osu-wine")
    if not os.access(launcher, os.X_OK) or not _osu_running():
        return False
    # osu-wine splits its arguments at spaces and so loses double ones, but it resolves
    # symlinks: one with a plain name gets any path through
    link = Path(tempfile.gettempdir()) / "taiko-practice-diff.osz"
    link.unlink(missing_ok=True)
    link.symlink_to(archive)
    subprocess.Popen([launcher, "--osuhandler", str(link)], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True
