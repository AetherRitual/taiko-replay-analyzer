"""Player profile system — stores per-player replay stats across sessions."""
import gzip
import hashlib
import json
import math
import os
import sqlite3
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
import datetime
import sys
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

import analyzer
import classifier
import deep_stats
import explain
import hands
import osr_parser
import osu_parser
import pattern_reader
import pattern_stats
import presses
from classifier import PlaystyleProfile, ProfileCounts, main_style, profile_from_dict, profile_to_dict
from deep_stats import MistakeStats, Place, PlayMistakes, add_up
from hands import HandCounts
from osr_parser import parse_osr
from osu_parser import NOTE_DON, NOTE_KAT, parse_osu
from pattern_reader import NoteRecord, extra_presses, read_patterns
from pattern_stats import PatternCounts, PatternStats, stats_from_dict, stats_to_dict
from presses import ExtraPress
from problems import off_style

if sys.platform == "win32":
    PROFILE_DIR = Path(os.environ.get("APPDATA", Path.home())) / "taiko-replay-analyzer" / "profiles"
else:
    PROFILE_DIR = Path.home() / ".local" / "share" / "taiko-replay-analyzer" / "profiles"

# BPM charts leave out effective BPMs outside this range: gimmick timing, not a playable speed
MIN_CHART_BPM = 10
MAX_CHART_BPM = 500

# Playstyle profiles (spec §4/§5): one JSON per player, built from a batch of replays.
# Kept apart from PROFILE_DIR so peers don't need an app profile.
PLAYSTYLE_DIR = PROFILE_DIR.parent / "playstyle"


def data_dir() -> Path:
    """Everything the app keeps for its user (docs/app.md §6)."""
    return PROFILE_DIR.parent



_SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    name    TEXT PRIMARY KEY,
    layout  TEXT NOT NULL DEFAULT 'KDDK',
    created TEXT NOT NULL,
    since   TEXT NOT NULL DEFAULT ''   -- playstyle data uses replays from this date on ('' = all)
);
CREATE TABLE IF NOT EXISTS aliases (
    alias   TEXT PRIMARY KEY COLLATE NOCASE,
    profile TEXT NOT NULL REFERENCES profiles(name) ON DELETE CASCADE ON UPDATE CASCADE
);
CREATE TABLE IF NOT EXISTS replays (
    profile    TEXT NOT NULL REFERENCES profiles(name) ON DELETE CASCADE ON UPDATE CASCADE,
    replay_md5 TEXT NOT NULL,
    date       TEXT NOT NULL DEFAULT '',
    record     TEXT NOT NULL,          -- the replay record as JSON
    PRIMARY KEY (profile, replay_md5)
);
"""


def _records(rows) -> list[dict]:
    """Replay records from their JSON column, decoded in one go: much faster for thousands."""
    return json.loads("[" + ",".join(r for (r,) in rows) + "]")


def _lean(record: dict) -> dict:
    """A record without what's no longer used (the old classifier's playstyle)."""
    return {k: v for k, v in record.items() if k != "playstyle"}


class ProfileManager:
    """
    Player profiles in one SQLite database (PROFILE_DIR/profiles.db): a name,
    other usernames (aliases) and the replay records. Profiles are handed out
    as dicts; "replays" is only filled when asked for. Every call uses its own
    connection, so background jobs can save while the app reads.
    """

    def __init__(self):
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        self.db_path = PROFILE_DIR / "profiles.db"
        with self._db() as con:
            con.executescript(_SCHEMA)
            if "since" not in {c[1] for c in con.execute("PRAGMA table_info(profiles)")}:
                con.execute("ALTER TABLE profiles ADD COLUMN since TEXT NOT NULL DEFAULT ''")
        self._import_json_profiles()

    @contextmanager
    def _db(self):
        con = sqlite3.connect(self.db_path, timeout=30)
        try:
            con.execute("PRAGMA foreign_keys = ON")
            con.execute("PRAGMA journal_mode = WAL")
            yield con
            con.commit()
        finally:
            con.close()

    def _import_json_profiles(self) -> None:
        """Profiles from before the database (one JSON file each) are imported once, then moved to json-backup/."""
        old = sorted(PROFILE_DIR.glob("*.json"))
        if not old:
            return
        backup = PROFILE_DIR / "json-backup"
        backup.mkdir(exist_ok=True)
        for path in old:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            name = data["display_name"]
            with self._db() as con:
                con.execute("INSERT OR IGNORE INTO profiles (name, layout, created) VALUES (?, ?, ?)",
                            (name, data.get("layout", "KDDK"), data.get("created", "")))
                con.executemany("INSERT OR IGNORE INTO aliases VALUES (?, ?)",
                                [(a, name) for a in data.get("aliases", [name])])
                con.executemany("INSERT OR IGNORE INTO replays VALUES (?, ?, ?, ?)",
                                [(name, r.get("replay_md5", ""), r.get("date", ""), json.dumps(_lean(r)))
                                 for r in data.get("replays", [])])
            path.rename(backup / path.name)

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    def _profile(self, con, name: str, with_replays: bool) -> dict:
        layout, created, since = con.execute("SELECT layout, created, since FROM profiles WHERE name = ?",
                                             (name,)).fetchone()
        aliases = [a for (a,) in con.execute("SELECT alias FROM aliases WHERE profile = ? ORDER BY rowid", (name,))]
        out = {"display_name": name, "aliases": aliases, "layout": layout, "created": created, "since": since}
        if with_replays:
            out["replays"] = _records(con.execute(
                "SELECT record FROM replays WHERE profile = ? ORDER BY rowid", (name,)))
            out["replay_count"] = len(out["replays"])
        else:
            out["replay_count"] = con.execute("SELECT COUNT(*) FROM replays WHERE profile = ?", (name,)).fetchone()[0]
        return out

    def find_profile(self, player_name: str, with_replays: bool = True) -> dict | None:
        """The profile whose name or any alias is player_name (any case); its replays only if asked for."""
        with self._db() as con:
            row = con.execute("SELECT profile FROM aliases WHERE alias = ?", (player_name,)).fetchone()
            return self._profile(con, row[0], with_replays) if row else None

    def latest_replays(self, profile: dict, limit: int) -> list[dict]:
        """The profile's newest replays, without reading all of them."""
        with self._db() as con:
            return _records(con.execute("SELECT record FROM replays WHERE profile = ? ORDER BY date DESC, rowid LIMIT ?",
                                        (profile["display_name"], limit)))

    def plays_of_map(self, player_name: str, beatmap_md5: str, limit: int) -> list[dict]:
        """The player's newest replays of one map (the profile is found by any alias)."""
        with self._db() as con:
            row = con.execute("SELECT profile FROM aliases WHERE alias = ?", (player_name,)).fetchone()
            if row is None or not beatmap_md5:
                return []
            return _records(con.execute("SELECT record FROM replays WHERE profile = ? AND instr(record, ?) "
                                        "ORDER BY date DESC, rowid DESC LIMIT ?", (row[0], beatmap_md5, limit)))

    def list_profiles(self) -> list[dict]:
        """Every profile with its replay_count (no replays), by name."""
        with self._db() as con:
            names = [n for (n,) in con.execute("SELECT name FROM profiles ORDER BY name COLLATE NOCASE")]
            return [self._profile(con, n, False) for n in names]

    def replay_md5s(self) -> set[str]:
        """Every replay saved in any profile."""
        with self._db() as con:
            return {m for (m,) in con.execute("SELECT replay_md5 FROM replays")}

    def saved_replays(self) -> set[tuple[str, str]]:
        """Every (profile name, replay MD5)."""
        with self._db() as con:
            return set(con.execute("SELECT profile, replay_md5 FROM replays"))

    def usernames(self) -> dict[str, str]:
        """Every username that has a profile, in lower case → the profile's name."""
        with self._db() as con:
            return {alias.lower(): name for alias, name in con.execute("SELECT alias, profile FROM aliases")}

    # ------------------------------------------------------------------
    # Create / modify
    # ------------------------------------------------------------------

    def create_profile(self, display_name: str, layout: str = "KDDK") -> dict:
        with self._db() as con:
            con.execute("INSERT INTO profiles (name, layout, created) VALUES (?, ?, ?)",
                        (display_name, layout, datetime.date.today().isoformat()))
            con.execute("INSERT OR REPLACE INTO aliases VALUES (?, ?)", (display_name, display_name))
        return self.find_profile(display_name)

    def add_alias(self, profile: dict, alias: str) -> None:
        if alias.lower() in (a.lower() for a in profile["aliases"]):
            return
        with self._db() as con:
            con.execute("INSERT OR REPLACE INTO aliases VALUES (?, ?)", (alias, profile["display_name"]))
        profile["aliases"].append(alias)

    def set_since(self, profile: dict, since: str) -> None:
        """Playstyle data is built from replays played on or after since (YYYY-MM-DD, '' = all)."""
        with self._db() as con:
            con.execute("UPDATE profiles SET since = ? WHERE name = ?", (since, profile["display_name"]))
        profile["since"] = since

    def delete_profile(self, profile: dict) -> None:
        with self._db() as con:
            con.execute("DELETE FROM profiles WHERE name = ?", (profile["display_name"],))

    def add_replay(self, profile: dict, record: dict) -> bool:
        """Save record to the profile; False if it's already there (by replay_md5)."""
        added = self.add_replays([(profile["display_name"], record)]) == 1
        if added:
            if "replays" in profile:
                profile["replays"].append(record)
            profile["replay_count"] = profile.get("replay_count", 0) + 1
        return added

    def add_replays(self, records: Iterable[tuple[str, dict]]) -> int:
        """Save (profile name, record) pairs in one go; how many weren't there yet."""
        with self._db() as con:
            return con.executemany("INSERT OR IGNORE INTO replays VALUES (?, ?, ?, ?)", [
                (name, r.get("replay_md5", ""), r.get("date", ""), json.dumps(r)) for name, r in records]).rowcount

    def remove_replay(self, profile: dict, replay_md5: str) -> bool:
        """Take a replay out of the profile (the .osr file stays); False if it wasn't there."""
        with self._db() as con:
            cur = con.execute("DELETE FROM replays WHERE profile = ? AND replay_md5 = ?",
                              (profile["display_name"], replay_md5))
        removed = cur.rowcount == 1
        if removed:
            if "replays" in profile:
                profile["replays"] = [r for r in profile["replays"] if r.get("replay_md5") != replay_md5]
            profile["replay_count"] = max(0, profile.get("replay_count", 1) - 1)
        return removed

    # ------------------------------------------------------------------
    # Build a replay record from parsed objects
    # ------------------------------------------------------------------

    @staticmethod
    def build_record(replay, beatmap, analysis,
                     osr_path=None, osu_path=None) -> dict:
        mod_rate = replay.mod_rate   # 1.5 for DT, 0.75 for HT, 1.0 otherwise

        # BPM accuracy buckets — stored as *effective* BPM (raw × mod_rate)
        notes = [r for r in analysis.note_results
                 if r.note.kind in (NOTE_DON, NOTE_KAT)]
        buckets: dict = {}
        for r in notes:
            raw_bpm = beatmap.bpm_at(r.note.time)
            if not math.isfinite(raw_bpm):
                continue   # gimmick timing (beat length ~0): no meaningful BPM
            eff_bpm = round(raw_bpm * mod_rate / 10) * 10
            if eff_bpm not in buckets:
                buckets[eff_bpm] = {"n300": 0, "n100": 0, "nmiss": 0}
            b = buckets[eff_bpm]
            if r.is_great:   b["n300"] += 1
            elif r.is_good:  b["n100"] += 1
            else:            b["nmiss"] += 1

        bpm_acc = []
        for bpm, d in sorted(buckets.items()):
            total = d["n300"] + d["n100"] + d["nmiss"]
            if total >= 3:
                acc = (d["n300"] + 0.5 * d["n100"]) / total * 100
                bpm_acc.append({"bpm": bpm, "acc": round(acc, 2), "total": total,
                                "n300": d["n300"], "n100": d["n100"], "nmiss": d["nmiss"]})

        # Difficulty weight — use OD as proxy for map difficulty.
        # Higher OD = higher expected skill → more weight in aggregations.
        od     = getattr(beatmap, "od", 5.0)
        weight = round(max(0.1, od / 10.0), 3)   # 0.0–1.0

        # Replay date from Windows FILETIME
        try:
            unix_ts  = (replay.timestamp - 621_355_968_000_000_000) / 10_000_000
            date_str = datetime.datetime.fromtimestamp(unix_ts, datetime.UTC).strftime("%Y-%m-%d")
        except Exception:
            date_str = "unknown"

        record = {
            "replay_md5":    replay.replay_md5,
            "date":          date_str,
            "beatmap_md5":   replay.beatmap_md5,
            "beatmap_title": f"{beatmap.artist} - {beatmap.title} [{beatmap.version}]",
            "mods":          replay.mod_string,
            "score":         replay.score,
            "accuracy":      round(replay.accuracy, 4),
            "max_combo":     replay.max_combo,
            "n300":          replay.n300,
            "n100":          replay.n100,
            "nmiss":         replay.nmiss,
            "ur":            round(analysis.ur, 2),
            "ur_corrected":  round(analysis.ur_corrected, 2),
            "mean_offset":   round(analysis.mean_offset, 2),
            "bpm_acc":       bpm_acc,
            "diff_weight":   weight,
        }
        if osr_path:
            record["osr_path"] = str(osr_path)
        if osu_path:
            record["osu_path"] = str(osu_path)
        return record

    # ------------------------------------------------------------------
    # Aggregation helpers (used by viewer)
    # ------------------------------------------------------------------

    def aggregated_bpm_acc(self, profile: dict, min_total: int = 20) -> list[dict]:
        """
        Merge BPM comfortability buckets across all replays, weighted by
        diff_weight (OD-based difficulty proxy: 0.0–1.0).
        BPM values are already stored as effective BPM (DT applied per replay).

        Comfortability — strict formula:
            only 300s count positively; 100s are near-neutral; misses penalise hard.
            comfort = (n300 - 2 × nmiss) / total × 100, clamped [0, 100]
        """
        merged: dict = {}
        for rep in profile.get("replays", []):
            w = max(0.1, rep.get("diff_weight", 0.5))
            for b in rep.get("bpm_acc", []):
                bpm = b["bpm"]
                if not MIN_CHART_BPM <= bpm <= MAX_CHART_BPM:
                    continue
                if bpm not in merged:
                    merged[bpm] = {"w_n300": 0.0, "w_n100": 0.0,
                                   "w_nmiss": 0.0, "w_total": 0.0}
                m = merged[bpm]
                m["w_n300"]  += b["n300"]  * w
                m["w_n100"]  += b["n100"]  * w
                m["w_nmiss"] += b["nmiss"] * w
                m["w_total"] += (b["n300"] + b["n100"] + b["nmiss"]) * w

        result = []
        for bpm, m in sorted(merged.items()):
            if m["w_total"] < min_total:
                continue
            # Comfortability: only greats count; misses penalise ×2
            comfort = max(0.0, (m["w_n300"] - 2.0 * m["w_nmiss"]) / m["w_total"] * 100)
            # Raw acc for reference
            acc     = (m["w_n300"] + 0.5 * m["w_n100"]) / m["w_total"] * 100
            total   = int(m["w_total"])
            result.append({
                "bpm":       bpm,
                "acc":       acc,
                "comfort":   round(comfort, 2),
                "total":     total,
                "n300":      int(m["w_n300"]),
                "n100":      int(m["w_n100"]),
                "nmiss":     int(m["w_nmiss"]),
            })
        return result


# ---------------------------------------------------------------------------
# Playstyle profiles — stored baselines and peers (spec §5.2)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class StoredPlaystyle:
    player: str
    built: str                   # ISO date
    replay_styles: dict[str, str | None]  # replay md5 → that replay's own main style
    profile: PlaystyleProfile
    patterns: PatternStats | None  # §8.1; None in profiles stored before it existed
    off_style: frozenset[str]    # replay md5s that are off-style against this profile (§5.5)
    history: tuple["PeriodStats", ...] = ()   # the same per half-year, oldest first
    hands: HandCounts | None = None   # docs/deep-analysis.md §5; None in profiles stored before it existed
    mistakes: MistakeStats | None = None   # docs/deep-analysis.md §9; None in profiles stored before it existed
    places: tuple[Place, ...] = ()         # the places they keep missing (§9)

    @property
    def replay_md5s(self) -> frozenset[str]:
        """Replays the profile was built from."""
        return frozenset(self.replay_styles)


HISTORY_MIN_REPLAYS = 10   # half-years with fewer replays are left out of the history


@dataclass(frozen=True)
class PeriodStats:
    """A player's playstyle profile and pattern stats over the replays of one half-year."""
    period: str                  # "2024 H1"
    replays: int
    profile: PlaystyleProfile
    patterns: PatternStats
    hands: HandCounts | None = None
    mistakes: MistakeStats | None = None


def period_of(date: str) -> str | None:
    """The half-year of a YYYY-MM-DD date, e.g. "2024 H2"; None for anything else."""
    if len(date) < 7 or not date[:4].isdigit() or not date[5:7].isdigit():
        return None
    return f"{date[:4]} H{1 if int(date[5:7]) <= 6 else 2}"


def _playstyle_path(player: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in player)
    return PLAYSTYLE_DIR / f"{safe}.json"


# ---------------------------------------------------------------------------
# Replay summaries — the per-replay counts a stored playstyle is merged from
# ---------------------------------------------------------------------------

def _code_version() -> str:
    """Fingerprint of the analysis code: summaries made by other code are made again."""
    if getattr(sys, "frozen", False):        # the installed app has no source files: written when it was built (windows/)
        return (Path(__file__).parent / "code_version.txt").read_text().strip()
    h = hashlib.sha1()
    for mod in (analyzer, classifier, deep_stats, explain, hands, osr_parser, osu_parser, pattern_reader, pattern_stats, presses):
        h.update(Path(mod.__file__).read_bytes().replace(b"\r\n", b"\n"))      # the same on Windows
    return h.hexdigest()[:16]


CODE_VERSION = _code_version()


@dataclass
class ReplaySummary:
    """One replay's playstyle counts (§4.2), pattern counts (§8.1), hand counts and mistakes (docs/deep-analysis.md §5, §9)."""
    counts: ProfileCounts
    patterns: PatternCounts
    hands: HandCounts
    mistakes: PlayMistakes

    @classmethod
    def of(cls, records: list[NoteRecord], mod_rate: float, extra: Sequence[ExtraPress] = ()) -> "ReplaySummary":
        return cls(ProfileCounts().add_replay(records, mod_rate), PatternCounts().add_replay(records, mod_rate),
                   HandCounts().add_replay(records, mod_rate), PlayMistakes.of(records, mod_rate, extra))

    def packed(self) -> bytes:
        """As it's kept in the SummaryCache."""
        return zlib.compress(json.dumps({"counts": self.counts.to_dict(), "patterns": self.patterns.to_dict(),
                                         "hands": self.hands.to_dict(), "mistakes": self.mistakes.to_list()}).encode())


class SummaryCache:
    """Replay summaries by replay MD5, in PROFILE_DIR/../cache.db; summaries of older code don't count."""

    def __init__(self):
        self.path = PROFILE_DIR.parent / "cache.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as con:
            con.execute("CREATE TABLE IF NOT EXISTS summaries "
                        "(replay_md5 TEXT PRIMARY KEY, version TEXT NOT NULL, data BLOB NOT NULL)")

    @contextmanager
    def _db(self):
        con = sqlite3.connect(self.path, timeout=30)
        try:
            con.execute("PRAGMA journal_mode = WAL")
            yield con
            con.commit()
        finally:
            con.close()

    def get(self, replay_md5: str) -> ReplaySummary | None:
        with self._db() as con:
            row = con.execute("SELECT data FROM summaries WHERE replay_md5 = ? AND version = ?",
                              (replay_md5, CODE_VERSION)).fetchone()
        if row is None:
            return None
        d = json.loads(zlib.decompress(row[0]))
        return ReplaySummary(ProfileCounts.from_dict(d["counts"]), PatternCounts.from_dict(d["patterns"]),
                             HandCounts.from_dict(d["hands"]), PlayMistakes.from_list(d["mistakes"]))

    def has(self, replay_md5s: Iterable[str]) -> set[str]:
        """Which of these replays have a current summary."""
        with self._db() as con:
            done = {m for (m,) in con.execute("SELECT replay_md5 FROM summaries WHERE version = ?", (CODE_VERSION,))}
        return done & set(replay_md5s)

    def put(self, replay_md5: str, summary: ReplaySummary) -> None:
        self.put_packed([(replay_md5, summary.packed())])

    def put_packed(self, summaries: Iterable[tuple[str, bytes]]) -> None:
        """Keep many (replay MD5, ReplaySummary.packed()) in one go."""
        with self._db() as con:
            con.executemany("INSERT OR REPLACE INTO summaries VALUES (?, ?, ?)",
                            [(md5, CODE_VERSION, data) for md5, data in summaries])


def playstyle_items(records: list[dict]) -> list:
    """
    (replay MD5, loader) for a profile's replays, for save_playstyle_from. A replay
    already summarised is used even if its files are gone; one that isn't and has
    no files is left out.
    """
    md5s = [r["replay_md5"] for r in records if r.get("replay_md5")]
    cached = SummaryCache().has(md5s)
    items = []
    for r in records:
        osr, osu = r.get("osr_path"), r.get("osu_path")
        if r.get("replay_md5") in cached or _have_files(osr, osu):
            items.append((r["replay_md5"], lambda osr=osr, osu=osu: _read_run(osr, osu)))
    return items


def _have_files(osr: str | None, osu: str | None) -> bool:
    return bool(osr and osu and os.path.exists(osr) and os.path.exists(osu))


def _read_run(osr: str | None, osu: str | None):
    if not _have_files(osr, osu):
        return None
    replay = parse_osr(osr)
    beatmap = parse_osu(Path(osu))
    return read_patterns(replay, beatmap), replay.mod_rate, extra_presses(replay, beatmap)


def save_playstyle(
    player: str,
    replays: list[tuple],
) -> tuple[StoredPlaystyle, Path]:
    """
    Build the player's playstyle profile and pattern stats (§8.1) from a batch of
    replays and store them. Each item is (records, mod_rate, replay_md5), and
    optionally the extra presses. Each
    replay's own main style is kept too, and which replays are off-style (§5.5), so
    they can be marked in the replay list.
    """
    return save_playstyle_from(player, [(md5, lambda run=(recs, rate, *extra): run) for recs, rate, md5, *extra in replays])


def save_playstyle_from(
    player: str,
    replays: list[tuple[str, Callable[[], tuple | None]]],
    progress: Callable[[int, int], None] | None = None,
    dates: dict[str, str] | None = None,
    maps: dict[str, str] | None = None,
) -> tuple[StoredPlaystyle, Path]:
    """build_playstyle, and store it."""
    stored = build_playstyle(player, replays, progress, dates, maps)
    PLAYSTYLE_DIR.mkdir(parents=True, exist_ok=True)
    path = _playstyle_path(player)
    path.write_text(json.dumps(_stored_to_dict(stored), separators=(",", ":")), encoding="utf-8")
    return stored, path


def build_playstyle(
    player: str,
    replays: list[tuple[str, Callable[[], tuple | None]]],
    progress: Callable[[int, int], None] | None = None,
    dates: dict[str, str] | None = None,
    maps: dict[str, str] | None = None,
) -> StoredPlaystyle:
    """
    save_playstyle from replay MD5s and loaders: (md5, load), where load() reads
    the replay as (records, mod_rate, extra presses), or None if it can't. A replay summarised
    before isn't read again (SummaryCache), so a rebuild after adding a few
    replays only reads those. progress(done, total) is called per replay.
    With dates (md5 → YYYY-MM-DD) the same is kept per half-year as history.
    With maps (md5 → beatmap MD5) plays of one map are compared (docs/deep-analysis.md §9).
    """
    cache = SummaryCache()
    total, patterns, hands = ProfileCounts(), PatternCounts(), HandCounts()
    periods: dict[str, tuple[ProfileCounts, PatternCounts, HandCounts]] = {}
    styles: dict[str, str | None] = {}
    plays: list[tuple[str, str, str, PlayMistakes]] = []
    for i, (md5, load) in enumerate(replays):
        if progress:
            progress(i, len(replays))
        summary = cache.get(md5)
        if summary is None:
            run = load()
            if run is None:
                continue
            summary = ReplaySummary.of(*run)
            cache.put(md5, summary)
        total.merge(summary.counts)
        patterns.merge(summary.patterns)
        hands.merge(summary.hands)
        plays.append((md5, (maps or {}).get(md5, ""), (dates or {}).get(md5, ""), summary.mistakes))
        styles[md5] = main_style(summary.counts.profile())
        if dates and (period := period_of(dates.get(md5, ""))):
            counts, pats, both = periods.setdefault(period, (ProfileCounts(), PatternCounts(), HandCounts()))
            counts.merge(summary.counts)
            pats.merge(summary.patterns)
            both.merge(summary.hands)
    causes, places = add_up(plays)
    mistakes = MistakeStats()
    period_mistakes = {period: MistakeStats() for period in periods}
    for md5, _, date, play in plays:
        mistakes.add(play, causes[md5])
        if (period := period_of(date)) in period_mistakes:
            period_mistakes[period].add(play, causes[md5])
    profile = total.profile()
    # Off-style needs the finished profile: a second, cheap pass over the summaries
    off = {md5 for md5 in styles if off_style(cache.get(md5).counts.profile(), profile) is not None}
    return StoredPlaystyle(
        player        = player,
        built         = datetime.date.today().isoformat(),
        replay_styles = styles,
        profile       = profile,
        patterns      = patterns.stats(profile.non300_curve, speeds=True),
        off_style     = frozenset(off),
        history       = tuple(
            PeriodStats(period, counts.n_replays, (pp := counts.profile()), pats.stats(pp.non300_curve), both,
                        period_mistakes[period])
            for period, (counts, pats, both) in sorted(periods.items()) if counts.n_replays >= HISTORY_MIN_REPLAYS),
        hands         = hands,
        mistakes      = mistakes,
        places        = tuple(places),
    )


def _stored_to_dict(stored: StoredPlaystyle) -> dict:
    return {
        "player":        stored.player,
        "built":         stored.built,
        "replay_styles": dict(sorted(stored.replay_styles.items())),
        "profile":       profile_to_dict(stored.profile),
        "patterns":      stats_to_dict(stored.patterns),
        "off_style":     sorted(stored.off_style),
        "history":       [{"period": h.period, "replays": h.replays, "profile": profile_to_dict(h.profile),
                           "patterns": stats_to_dict(h.patterns, hands=False), "hands": h.hands.to_dict(),
                           "mistakes": h.mistakes.to_dict()} for h in stored.history],
        "hands":         stored.hands.to_dict(),
        "mistakes":      stored.mistakes.to_dict(),
        "places":        [p.to_list() for p in stored.places],
    }


def _stored_from_dict(d: dict) -> StoredPlaystyle:
    return StoredPlaystyle(
        d["player"], d["built"], d["replay_styles"], profile_from_dict(d["profile"]),
        stats_from_dict(d["patterns"]) if "patterns" in d else None,
        frozenset(d["off_style"]),
        tuple(PeriodStats(h["period"], h["replays"], profile_from_dict(h["profile"]),
                          stats_from_dict(h["patterns"]),
                          HandCounts.from_dict(h["hands"]) if "hands" in h else None,
                          MistakeStats.from_dict(h["mistakes"]) if "mistakes" in h else None)
              for h in d.get("history", [])),
        HandCounts.from_dict(d["hands"]) if "hands" in d else None,
        MistakeStats.from_dict(d["mistakes"]) if "mistakes" in d else None,
        tuple(Place.from_list(p) for p in d.get("places", [])),
    )


_playstyles_read: dict[Path, tuple[tuple, StoredPlaystyle]] = {}   # file → (its time and size, what it holds)


def load_playstyles() -> dict[str, StoredPlaystyle]:
    """All stored playstyle profiles, keyed by player name. A file is read again only after it changed."""
    out = {}
    for path in sorted(PLAYSTYLE_DIR.glob("*.json")):
        try:
            st = path.stat()
            stamp, stored = _playstyles_read.get(path, (None, None))
            if stamp == (st.st_mtime_ns, st.st_size):
                out[stored.player] = stored
                continue
            stored = _stored_from_dict(json.loads(path.read_text(encoding="utf-8")))
            out[stored.player] = stored
            _playstyles_read[path] = ((st.st_mtime_ns, st.st_size), stored)
        except (OSError, ValueError, KeyError):
            continue
    return out


EXAMPLES_PATH = Path(__file__).parent / "examples.json.gz"   # the players to compare with — docs/app.md §5


def pack_examples(players: Iterable[StoredPlaystyle]) -> bytes:
    """What examples.py ships of the example players: only what others are compared with."""
    out = []
    for p in players:
        d = _stored_to_dict(p)
        out.append(d | {"replay_styles": {}, "off_style": [], "history": [], "places": [],
                        "patterns": stats_to_dict(p.patterns, hands=False)})
    return gzip.compress(json.dumps({"code": CODE_VERSION, "players": out}, separators=(",", ":")).encode(), mtime=0)


@lru_cache(1)
def _read_examples(path: Path) -> tuple[str, dict[str, StoredPlaystyle]]:
    d = json.loads(gzip.decompress(path.read_bytes()))
    return d["code"], {p["player"]: _stored_from_dict(p) for p in d["players"]}


def example_players() -> dict[str, StoredPlaystyle]:
    """The example players shipped with the app, by name."""
    return _read_examples(EXAMPLES_PATH)[1] if EXAMPLES_PATH.exists() else {}


def examples_code() -> str:
    """The CODE_VERSION the shipped example players were made with."""
    return _read_examples(EXAMPLES_PATH)[0]


def playstyle_for(player_name: str) -> tuple[StoredPlaystyle | None, dict[str, StoredPlaystyle]]:
    """
    (the player's stored playstyle or None, every other player's) — the player is
    matched by any alias of their app profile, so renamed accounts still resolve.
    The others are the example players, and any other profile with stored data.
    """
    app = ProfileManager().find_profile(player_name, with_replays=False)
    aliases = {a.lower() for a in (app["aliases"] if app else [player_name])}
    stored = load_playstyles()
    own = next((e for name, e in stored.items() if name.lower() in aliases), None)
    here = aliases | {name.lower() for name in stored}
    peers = {name: e for name, e in stored.items() if name.lower() not in aliases}
    peers |= {name: e for name, e in example_players().items() if name.lower() not in here}
    return own, peers


def buildable_md5s(profile: dict) -> set[str]:
    """The profile's replays a rebuild would use: from its start date on, with files or a summary."""
    since = profile.get("since", "")
    return {md5 for md5, _ in playstyle_items([r for r in profile.get("replays", []) if r.get("date", "") >= since])}
