"""
Practice difficulties (docs/practice-diffs.md): a problem part of a map, with
context around it, packed as an .osz that osu!stable imports into the map's folder.
"""
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from osu_parser import _parse_section

CONTEXT_S = 15.0          # seconds of context each side of the part, real time (§2)
PRACTICE_TAG = "practice"
_UNSAFE_CHARS = re.compile(r'[\\/:*?"<>|]')   # not allowed in Windows file names
_MAX_PATH = 230           # folder + file name; Windows allows 259 with the "D:\\Songs\\" before it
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
                tags = value.split()
                if PRACTICE_TAG not in tags:
                    tags.append(PRACTICE_TAG)
                line = f"Tags:{' '.join(tags)}{ending}"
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
        out.insert(i, f"Tags:{PRACTICE_TAG}{newline}")
    return "".join(out), kept


def write_practice_diff(osu_path: Path, start_ms: float, end_ms: float, rate: float) -> PracticeDiff:
    """Pack the practice diff of a problem part as an .osz in the Songs folder (§4)."""
    raw = osu_path.read_bytes().decode("utf-8", "surrogateescape")
    meta = _parse_section(raw, "Metadata")
    version = practice_version(meta.get("Version", ""), start_ms, end_ms)
    lo, hi = practice_window(start_ms, end_ms, rate)
    text, kept = cut_practice(raw, lo, hi, version)

    folder = osu_path.parent
    song = _UNSAFE_CHARS.sub("", f"{meta.get('Artist', '')} - {meta.get('Title', '')} ({meta.get('Creator', '')})")
    diff = _UNSAFE_CHARS.sub("", f" [{version}].osu")
    files = {song[:max(0, _MAX_PATH - len(folder.name) - len(diff))] + diff: text.encode("utf-8", "surrogateescape")}
    if "." in folder.name:   # osu! drops the dots, so this one gets a folder of its own
        names = [_parse_section(raw, "General").get("AudioFilename", ""), *_BACKGROUND.findall(raw)]
        files |= {n: (folder / n).read_bytes() for n in names if n and (folder / n).is_file()}
    archive = folder.parent / f"{folder.name}.osz"
    _add_to_archive(archive, files)
    return PracticeDiff(archive, version, kept)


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
