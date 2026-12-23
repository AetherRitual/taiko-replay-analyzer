"""
Corpus validation — hit judging (§2.1), classifier (§4.7), problem detection
(§5.10) and pattern weakness (§8.1).

Runs every labelled player in `player profile replays/` through the full
pipeline. Needs the local replay corpus and an osu! Songs folder, so it only
runs with `-m corpus`.
"""
import dataclasses
import hashlib
import random
from collections import Counter, defaultdict
from pathlib import Path

import pytest

import config as cfg
import profile
from analyzer import HIT_100, HIT_300, HIT_MISS, analyze
from classifier import ALT_CURVE_BIN_MS, build_profile, label, main_style
from osr_parser import parse_osr
from osu_parser import detect_songs_folder, parse_osu
from pattern_reader import read_patterns
from problems import compare_to_peers, find_alt_breaks, find_off_style, find_weak_zones
from pattern_stats import PATTERN_SNAPS, Breakdown, build_pattern_stats, find_pattern_weakness

pytestmark = pytest.mark.corpus

SHIPPED_CODE = profile.examples_code()        # read before the tests' own empty data folder is set up

CORPUS = Path(__file__).parent.parent / "player profile replays"

# Folder-name prefix → expected main style. Plain `kddk` players are semi-alt
# (confirmed by the author, §4.3).
_EXPECTED = [
    ("kddk_full-alt", "Full-alt"),
    ("kddk_semi-alt", "Semi-alt"),
    ("kddk_singletap", "Singletap"),
    ("roll", "Roll"),
    ("kddk", "Semi-alt"),
]

AUTHOR = "kddk_semi-alt 13613362"
SINGLETAP_351 = "kddk_singletap 9511518"
FULL_ALT = "kddk_full-alt 2239480"
EKUMEA = "kddk 9119501"
PIED_WAGTAIL = "roll - pied wagtail - 8484987"

# §4.4: full labels pinned for specific players
_FULL_LABELS = {
    AUTHOR: "Semi-alt, left-hand start, right-hand singletap on slow",
}


def _expected_style(folder: str) -> str:
    return next(style for prefix, style in _EXPECTED if folder.startswith(prefix))


def _player_dirs() -> list[Path]:
    return sorted(d for d in CORPUS.iterdir() if d.is_dir()) if CORPUS.is_dir() else []


@pytest.fixture(scope="session")
def md5_index(request) -> dict[str, str]:
    songs = cfg.get_songs_folder() or detect_songs_folder()
    if not CORPUS.is_dir() or songs is None:
        pytest.skip("replay corpus or Songs folder not available")
    key = f"corpus/md5index/{songs}"
    index = request.config.cache.get(key, None)
    if index is None:
        index = {}
        for f in songs.rglob("*.osu"):
            try:
                index[hashlib.md5(f.read_bytes()).hexdigest()] = str(f)
            except OSError:
                pass
        request.config.cache.set(key, index)
    return index


@pytest.fixture(scope="session")
def corpus(md5_index):
    """folder name → (player name, [(records, mod_rate, replay file stem)])"""
    out = {}
    for d in _player_dirs():
        names = Counter()
        replays = []
        for osr in sorted(d.glob("*.osr")):
            replay = parse_osr(str(osr))
            names[replay.player_name] += 1
            osu = md5_index.get(replay.beatmap_md5)
            if osu:
                replays.append((read_patterns(replay, parse_osu(Path(osu))), replay.mod_rate, osr.stem))
        out[d.name] = (names.most_common(1)[0][0], replays)
    return out


@pytest.fixture(scope="session")
def judged(md5_index):
    """(replay header counts, our counts) for every corpus replay with a beatmap"""
    out = []
    for d in _player_dirs():
        for osr in sorted(d.glob("*.osr")):
            replay = parse_osr(str(osr))
            osu = md5_index.get(replay.beatmap_md5)
            if osu:
                res = analyze(replay, parse_osu(Path(osu))).note_results
                ours = tuple(sum(r.result == k for r in res) for k in (HIT_300, HIT_100, HIT_MISS))
                out.append(((replay.n300, replay.n100, replay.nmiss), ours))
    return out


def test_the_shipped_players_are_made_with_this_code():
    # docs/app.md §5: after a change to the analysis, python examples.py
    assert SHIPPED_CODE == profile.CODE_VERSION


def test_judging_reproduces_the_games_counts(judged):
    # §2.1: 971/988 when written; the rest are each off by a few notes
    exact = sum(header == ours for header, ours in judged)
    assert exact >= 0.97 * len(judged), f"{exact}/{len(judged)}"


@pytest.fixture(scope="session")
def profiles(corpus):
    """folder name → (player name, player-level profile)"""
    return {
        folder: (name, build_profile([(r, m) for r, m, _ in replays]))
        for folder, (name, replays) in corpus.items()
    }


def _peers(profiles, folder):
    return {name: p for f, (name, p) in profiles.items() if f != folder}


def _baseline_without(corpus, folder, stem):
    """Leave-one-out baseline (§5.2): the player's profile without one replay."""
    return build_profile([(r, m) for r, m, s in corpus[folder][1] if s != stem])


# ---------------------------------------------------------------------------
# Classifier — §4.7
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("player_dir", _player_dirs(), ids=lambda d: d.name)
def test_player_label_matches_folder(player_dir, corpus, profiles):
    assert len(corpus[player_dir.name][1]) >= 50, "too few replays with beatmaps found"
    profile = profiles[player_dir.name][1]
    assert main_style(profile) == _expected_style(player_dir.name), label(profile)
    if player_dir.name in _FULL_LABELS:
        assert label(profile) == _FULL_LABELS[player_dir.name]


def test_ceiling_speed_doubling_is_not_roll(corpus):
    # 175 BPM 1/4 (85ms) streams sit at the author's alt ceiling; doubling up there
    # is semi-alt behaviour, not rolling (§4.2 roll speed limit)
    records, rate, _ = next(r for r in corpus[AUTHOR][1] if "Lethal Weapon" in r[2])
    assert main_style(build_profile([(records, rate)])) == "Semi-alt"


def test_semi_alt_dt_half_notes_are_not_full_alt(corpus):
    # §4.2: 1/2 notes at 133ms (DT) alternated, but every stream restarts on the main hand
    records, rate, _ = next(r for r in corpus[EKUMEA][1] if "POISON" in r[2])
    assert main_style(build_profile([(records, rate)])) == "Semi-alt"


def test_per_replay_full_alt_labels(corpus):
    # §4.2: 82/85 and 9 when written
    full_alt, wrong, others = 0, 0, 0
    for folder, (_, replays) in corpus.items():
        styles = [main_style(build_profile([(r, m)])) for r, m, _ in replays]
        if folder == FULL_ALT:
            full_alt = styles.count("Full-alt") / len(styles)
        else:
            wrong += styles.count("Full-alt")
            others += len(styles)
    assert full_alt >= 0.9
    assert wrong <= 0.02 * others


# ---------------------------------------------------------------------------
# Problem detection — §5.10
# ---------------------------------------------------------------------------

def test_pied_wagtail_has_no_alt_breaks(corpus):
    for records, rate, stem in corpus[PIED_WAGTAIL][1][:5]:
        baseline = _baseline_without(corpus, PIED_WAGTAIL, stem)
        assert find_alt_breaks(records, rate, baseline) == []


def test_author_alt_breaks_found(corpus):
    # The author breaks ~4 times per 1000 expected-alt pairs (§5.4 evidence table)
    found = []
    for records, rate, stem in corpus[AUTHOR][1][:5]:
        found += find_alt_breaks(records, rate, _baseline_without(corpus, AUTHOR, stem))
    assert found
    assert all(p.kind == "alt_break" for p in found)


def test_author_camellia_replay_is_off_style(corpus):
    records, rate, stem = next(r for r in corpus[AUTHOR][1] if "Blackmagik Blazing" in r[2])
    p = find_off_style(records, rate, _baseline_without(corpus, AUTHOR, stem))
    assert p is not None
    assert p.description.startswith("Played like Roll, usually Semi-alt")


def test_author_weak_zone_at_alt_ceiling(profiles):
    zones = find_weak_zones(profiles[AUTHOR][1], _peers(profiles, AUTHOR))
    near = [z for z in zones if z.evidence["zone_ms"][0] < 85 and z.evidence["zone_ms"][1] > 75]
    assert near, [z.description for z in zones]
    assert "alt ceiling" in near[0].description


@pytest.mark.parametrize("folder", [
    "kddk 13281473", "kddk 16320311", "kddk 9119501", "kddk_semi-alt 14822582",
])
def test_no_weak_zone(profiles, folder):
    assert find_weak_zones(profiles[folder][1], _peers(profiles, folder)) == []


def test_author_and_351_are_each_others_nearest_peer(profiles):
    author_name, singletap_name = profiles[AUTHOR][0], profiles[SINGLETAP_351][0]
    [mine, *_] = compare_to_peers(profiles[AUTHOR][1], _peers(profiles, AUTHOR))
    [theirs, *_] = compare_to_peers(profiles[SINGLETAP_351][1], _peers(profiles, SINGLETAP_351))
    assert mine.evidence["nearest"][0][0] == singletap_name
    assert theirs.evidence["nearest"][0][0] == author_name
    assert "no close peer" in mine.description


# ---------------------------------------------------------------------------
# Pattern weakness — §8.1
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def pattern_stats(corpus, profiles):
    """folder name → the player's pattern stats"""
    return {
        folder: build_pattern_stats([(r, m) for r, m, _ in replays], profiles[folder][1].non300_curve)
        for folder, (_, replays) in corpus.items()
    }


def _pattern_peers(pattern_stats, folder):
    return {f: s for f, s in pattern_stats.items() if f != folder}


def _flagged_colours(stats, peers):
    return {f.key for f in find_pattern_weakness(stats, peers) if f.breakdown == Breakdown.COLOUR}


def test_singletap_weak_at_kddd(pattern_stats):
    flagged = _flagged_colours(pattern_stats[SINGLETAP_351], _pattern_peers(pattern_stats, SINGLETAP_351))
    assert any(k.endswith("KDDD") for k in flagged), flagged


def test_full_alt_weak_at_kkkk(pattern_stats):
    flagged = _flagged_colours(pattern_stats[FULL_ALT], _pattern_peers(pattern_stats, FULL_ALT))
    assert any(k.endswith("KKKK") for k in flagged), flagged


def _shuffled_within_speed(replays, seed):
    """Hit results shuffled among notes at the same real gap: same speed curve, no pattern effect."""
    slots = defaultdict(list)   # speed bin → [(replay index, note index)]
    for ri, (records, rate, _) in enumerate(replays):
        for i in range(1, len(records)):
            gap = (records[i].time_ms - records[i - 1].time_ms) / rate
            slots[int(gap // ALT_CURVE_BIN_MS)].append((ri, i))
    out = [list(records) for records, _, _ in replays]
    rng = random.Random(seed)
    for cells in slots.values():
        results = [(replays[ri][0][i].hit_quality, replays[ri][0][i].offset_ms) for ri, i in cells]
        rng.shuffle(results)
        for (ri, i), (q, off) in zip(cells, results):
            out[ri][i] = dataclasses.replace(out[ri][i], hit_quality=q, offset_ms=off)
    return [(recs, rate) for recs, (_, rate, _) in zip(out, replays)]


NULL_SHUFFLES = 5
NULL_MAX_FLAGS_PER_PLAYER = 0.1   # §8.1: measured 0.018 over 10 shuffles; real data ~8


def test_almost_no_pattern_flags_without_a_pattern_effect(corpus, profiles, pattern_stats):
    # Thousands of significance tests per shuffle at α = 0.001, so the odd chance flag is expected
    flags = {snap: 0 for snap in (None, *PATTERN_SNAPS)}
    for seed in range(NULL_SHUFFLES):
        for folder, (_, replays) in corpus.items():
            stats = build_pattern_stats(_shuffled_within_speed(replays, seed), profiles[folder][1].non300_curve)
            for snap in flags:
                flags[snap] += len(find_pattern_weakness(stats, _pattern_peers(pattern_stats, folder), snap))
    print("chance flags per player:", {s: n / (NULL_SHUFFLES * len(corpus)) for s, n in flags.items()})
    assert all(n <= NULL_MAX_FLAGS_PER_PLAYER * NULL_SHUFFLES * len(corpus) for n in flags.values()), flags
