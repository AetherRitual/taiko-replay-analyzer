"""Simple key=value config file, kept with the user's profiles (docs/app.md §6)."""
from pathlib import Path

import profile

_CONFIG_PATH = profile.data_dir() / "config.txt"
_OLD_PATH = Path(__file__).parent / "config.txt"      # where it was until 2026-12: read until the first change

_DEFAULTS = {
    "songs_folder": "",
    "lazer_folder": "",
    "last_profile": "",
    "replays_checked": "",
    "music_volume": "0.5",
    "hit_volume": "0.3",
    "scroll_speed": "1.5",
}

_COMMENTS = {
    "songs_folder": "Path to your osu!stable Songs folder (empty: found automatically)",
    "lazer_folder": "Path to osu!lazer's files folder (empty: found automatically)",
    "last_profile": "Profile the app opens with",
    "replays_checked": "New replays in the osu! folders are looked for after this time (seconds since 1970)",
    "music_volume": "Replay viewer: song and hitsound volume (0–1), note scroll speed",
}


def _parse() -> dict:
    path = _CONFIG_PATH if _CONFIG_PATH.exists() else _OLD_PATH
    result = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, _, val = line.partition("=")
                result[key.strip()] = val.strip()
    except FileNotFoundError:
        pass
    return result


def _profile_lines() -> list[str]:
    """Return comment lines listing current profiles."""
    try:
        lines = [
            "# ── Profiles " + "─" * 54,
            f"# Stored at: {profile.PROFILE_DIR}",
            "# To delete:  python3 main.py --delete-profile \"PlayerName\"",
            "#",
        ]
        profiles = profile.ProfileManager().list_profiles()
        if profiles:
            for p in sorted(profiles, key=lambda x: x["display_name"].lower()):
                n = p["replay_count"]
                lines.append(f"#   {p['display_name']:<24} ({n} replay{'s' if n != 1 else ''})")
        else:
            lines.append("#   (no profiles yet)")
        lines.append("")
    except Exception:
        lines = []
    return lines


def _write(data: dict) -> None:
    lines = []
    for key, val in data.items():
        if key in _COMMENTS:
            lines.append(f"# {_COMMENTS[key]}")
        lines.append(f"{key} = {val}")
        lines.append("")
    lines += _profile_lines()
    text = "\n".join(lines)
    _CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    _CONFIG_PATH.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))


def get(key: str) -> str:
    """Return config value, or empty string if not set."""
    data = _parse()
    return data.get(key, _DEFAULTS.get(key, ""))


def set(key: str, value: str) -> None:
    """Write a single key to the config file, preserving other keys."""
    data = {**_DEFAULTS, **{k: v for k, v in _parse().items() if k in _DEFAULTS}}
    data[key] = value
    _write(data)


def get_lazer_folder() -> Path | None:
    """The configured lazer files folder, or None if not set / doesn't exist."""
    val = get("lazer_folder")
    return Path(val) if val and Path(val).is_dir() else None


def get_float(key: str) -> float:
    """A number setting; its default if missing or not a number."""
    try:
        return float(get(key))
    except ValueError:
        return float(_DEFAULTS[key])


def update(values: dict[str, str]) -> None:
    """Write several keys at once, preserving the others."""
    data = {**_DEFAULTS, **{k: v for k, v in _parse().items() if k in _DEFAULTS}}
    data.update(values)
    _write(data)


def refresh() -> None:
    """Rewrite config.txt to update the profiles list without changing settings."""
    data = {**_DEFAULTS, **{k: v for k, v in _parse().items() if k in _DEFAULTS}}
    _write(data)


def get_songs_folder() -> Path | None:
    """Return the configured Songs folder, or None if not set / doesn't exist."""
    val = get("songs_folder")
    if val:
        p = Path(val)
        if p.exists():
            return p
    return None
