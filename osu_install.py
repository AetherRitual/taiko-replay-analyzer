"""Where osu! is installed, and who is signed in — docs/app.md §3."""
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from mass_add import is_lazer_folder
from osu_parser import detect_lazer_folder, detect_songs_folder

try:
    import winreg
except ImportError:        # not Windows
    winreg = None

# What osu!stable registers itself for; the command has the path of osu!.exe
_REGISTERED = ("osustable.File.osr", "osustable.File.osz", "osustable.Uri.osu", "osu!", "osu")
_EXE = re.compile(r'"?([^"]+)[\\/]osu!\.exe', re.IGNORECASE)


@dataclass(frozen=True)
class Stable:
    folder: Path      # with osu!.exe, Replays and Data
    songs: Path


def _registered_folders() -> list[Path]:
    """The folders of the osu!.exe that Windows opens osu!'s files and links with."""
    if winreg is None:
        return []
    found = []
    for name in _REGISTERED:
        try:
            command = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, rf"{name}\shell\open\command")
        except OSError:
            continue
        if (m := _EXE.search(command)) and (folder := Path(m[1])) not in found:
            found.append(folder)
    return found


def _settings(path: Path) -> dict[str, str]:
    """osu!'s own "Key = value" files."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    return {k.strip(): v.strip() for k, eq, v in (line.partition("=") for line in lines) if eq}


def _stable_settings(folder: Path) -> dict[str, str]:
    """osu!.<windows user>.cfg; the one used last if there are several."""
    files = sorted(folder.glob("osu!.*.cfg"), key=lambda p: p.stat().st_mtime)
    return _settings(files[-1]) if files else {}


def stable_in(folder: Path) -> Stable | None:
    """osu!stable, if this is its folder. (lazer's program is called osu!.exe too.)"""
    if not folder.is_dir():
        return None
    songs = folder / _stable_settings(folder).get("BeatmapDirectory", "Songs")      # an absolute one replaces the folder
    if not songs.is_dir():
        songs = folder / "Songs"
    return Stable(folder, songs) if songs.is_dir() else None


def find_stable() -> Stable | None:
    """osu!stable in its usual place, or where Windows opens its files."""
    usual = detect_songs_folder()
    folders = ([usual.parent] if usual is not None else []) + _registered_folders()
    return next((s for f in folders if (s := stable_in(f)) is not None), None)


def stable_of(songs: Path) -> Stable:
    """The osu!stable a Songs folder belongs to: it can be on another drive than osu! itself."""
    if not (songs.parent / "Replays").is_dir() and not (songs.parent / "Data").is_dir():
        found = find_stable()
        if found is not None and found.songs == songs:
            return found
    return Stable(songs.parent, songs)


def lazer_in(folder: Path) -> Path | None:
    """The files folder, if this is lazer's data folder or says where that was moved to."""
    moved = _settings(folder / "storage.ini").get("FullPath")
    for data in ([Path(moved)] if moved else []) + [folder]:
        if (data / "files").is_dir() and (data / "client.realm").exists():
            return data / "files"
    return None


def find_lazer() -> Path | None:
    """osu!lazer's files folder."""
    usual = detect_lazer_folder()
    if usual is not None:
        return lazer_in(usual.parent) or usual
    if sys.platform == "win32":        # moved: only storage.ini is left in the usual place
        return lazer_in(Path.home() / "AppData" / "Roaming" / "osu")
    return lazer_in(Path.home() / ".local" / "share" / "osu")


def recognise(folder: Path) -> tuple[str, Path] | None:
    """Which osu! a folder picked by hand is: ("stable", its Songs folder) or ("lazer", its files folder)."""
    if (files := lazer_in(folder)) is not None:
        return "lazer", files
    if folder.name == "files" and (files := lazer_in(folder.parent)) is not None:
        return "lazer", files
    if (stable := stable_in(folder)) is not None:
        return "stable", stable.songs
    if is_lazer_folder(folder):                    # files on its own, such as a copy of it
        return "lazer", folder
    if folder.is_dir() and (folder.name.lower() == "songs" or next(folder.glob("*/*.osu"), None) is not None):
        return "stable", folder
    return None


def signed_in(songs: Path | None, lazer: Path | None) -> list[str]:
    """The names osu! is signed in with, stable's first."""
    names = []
    if songs is not None:
        names.append(_stable_settings(stable_of(songs).folder).get("Username", ""))
    if lazer is not None:
        names.append(_settings(lazer.parent / "game.ini").get("Username", ""))
    return list(dict.fromkeys(n for n in names if n))
