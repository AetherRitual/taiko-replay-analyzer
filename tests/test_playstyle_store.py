"""Tests for stored playstyle profiles (§5.2) — serialisation and save/load."""
import dataclasses
import json

import profile as store
from analyzer import analyze
from osu_parser import TimingPoint
from classifier import build_profile, main_style, profile_from_dict, profile_to_dict
from pattern_reader import DensityBucket, Finger, Hand, NoteRecord, read_patterns
from problems import MIN_BASELINE_REPLAYS


def test_profile_dict_round_trip(fixture_replay, fixture_beatmap):
    p = build_profile([(read_patterns(fixture_replay, fixture_beatmap), fixture_replay.mod_rate)])
    assert profile_from_dict(profile_to_dict(p)) == p


def test_save_and_load(tmp_path, monkeypatch, fixture_replay, fixture_beatmap):
    monkeypatch.setattr(store, "PLAYSTYLE_DIR", tmp_path)
    recs = read_patterns(fixture_replay, fixture_beatmap)
    saved, path = store.save_playstyle("Some Player/1", [(recs, 1.0, "b"), (recs, 1.5, "a")])
    assert path.parent == tmp_path

    loaded = store.load_playstyles()
    assert list(loaded) == ["Some Player/1"]
    entry = loaded["Some Player/1"]
    assert entry == saved
    assert entry.profile == build_profile([(recs, 1.0), (recs, 1.5)])
    assert entry.replay_md5s == {"a", "b"}
    assert entry.replay_styles["b"] == main_style(build_profile([(recs, 1.0)]))


def test_load_skips_broken_files(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "PLAYSTYLE_DIR", tmp_path)
    (tmp_path / "broken.json").write_text("{not json")
    assert store.load_playstyles() == {}


def test_record_skips_gimmick_infinite_bpm(fixture_replay, fixture_beatmap):
    mid = fixture_beatmap.hit_objects[len(fixture_beatmap.hit_objects) // 2].time
    gimmick = dataclasses.replace(fixture_beatmap, timing_points=sorted(
        fixture_beatmap.timing_points + [TimingPoint(mid, 1.14515e-319, 4, True)], key=lambda tp: tp.time))
    rec = store.ProfileManager.build_record(fixture_replay, gimmick, analyze(fixture_replay, gimmick))
    assert sum(b["total"] for b in rec["bpm_acc"]) > 0                  # the rest still counted


def test_rebuild_reads_each_replay_once_then_uses_its_summary(tmp_path, monkeypatch, fixture_replay,
                                                              fixture_beatmap):
    recs = read_patterns(fixture_replay, fixture_beatmap)
    runs = [(recs, 1.0, "a"), (recs, 1.5, "b")]
    reads = []

    def loader(recs, rate, md5):
        def load():
            reads.append(md5)
            return recs, rate
        return md5, load
    first, _ = store.save_playstyle_from("P", [loader(*r) for r in runs])
    assert reads == ["a", "b"]
    assert (first.profile, first.patterns, first.replay_styles) == \
        (store.save_playstyle("Q", runs)[0].profile, store.load_playstyles()["Q"].patterns,
         store.load_playstyles()["Q"].replay_styles)
    # Again, with a third replay and the first two's files gone: only the new one is read
    gone = [("a", lambda: None), ("b", lambda: None), loader(recs, 1.0, "c")]
    second, _ = store.save_playstyle_from("P", gone)
    assert reads == ["a", "b", "c"] and second.replay_md5s == {"a", "b", "c"}
    assert second.profile.replay_count == 3


def test_summaries_of_older_code_are_made_again(monkeypatch, fixture_replay, fixture_beatmap):
    recs = read_patterns(fixture_replay, fixture_beatmap)
    store.SummaryCache().put("a", store.ReplaySummary.of(recs, 1.0))
    assert store.SummaryCache().has(["a", "b"]) == {"a"}
    monkeypatch.setattr(store, "CODE_VERSION", "changed")
    assert store.SummaryCache().get("a") is None and store.SummaryCache().has(["a"]) == set()


def test_bpm_chart_leaves_out_absurd_bpms():
    bucket = lambda bpm: {"bpm": bpm, "n300": 50, "n100": 0, "nmiss": 0, "total": 50}
    profile = {"replays": [{"diff_weight": 1.0, "bpm_acc": [bucket(0), bucket(200), bucket(store.MAX_CHART_BPM),
                                                            bucket(store.MAX_CHART_BPM + 10), bucket(99990)]}]}
    bpms = [d["bpm"] for d in store.ProfileManager.aggregated_bpm_acc(None, profile, min_total=1)]
    assert bpms == [200, store.MAX_CHART_BPM]


def _streams(hands, colors, streams=40):
    """`streams` identical 60ms streams, 5s apart."""
    finger = {Hand.L: Finger.M1, Hand.R: Finger.K1}
    return [
        NoteRecord(time_ms=st * 5000 + i * 60, color=c, is_big=False, snapping=4,
                   density_bucket=DensityBucket.MAIN, hit_quality="300", offset_ms=0.0,
                   was_hit_double=False, fingers_pressed=frozenset({finger[h]}), finger=finger[h],
                   hand=h, in_stream=True, stream_id=st, stream_position=i,
                   is_first_in_stream=i == 0, is_last_in_stream=i == len(hands) - 1)
        for st in range(streams) for i, (h, c) in enumerate(zip(hands, colors))
    ]


def test_off_style_replays_are_stored(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "PLAYSTYLE_DIR", tmp_path)
    rolled = _streams([Hand.R, Hand.R, Hand.L], ["kat", "don", "don"])        # kd on one hand
    alternated = _streams([Hand.R, Hand.L, Hand.R], ["kat", "don", "kat"])
    runs = [(rolled, 1.0, f"r{i}") for i in range(MIN_BASELINE_REPLAYS)] + [(alternated, 1.0, "alt")]
    saved, _ = store.save_playstyle("P", runs)
    assert main_style(saved.profile) == "Roll"
    assert saved.off_style == {"alt"}
    assert store.load_playstyles()["P"].off_style == {"alt"}


def test_history_keeps_the_profile_per_half_year(fixture_replay, fixture_beatmap):
    recs = read_patterns(fixture_replay, fixture_beatmap)
    items = [(f"r{i}", lambda: (recs, 1.0)) for i in range(25)]
    dates = {f"r{i}": ("2024-03-01" if i < 12 else "2024-09-01" if i < 24 else "2025-01-01") for i in range(25)}
    stored, _ = store.save_playstyle_from("P", items, dates=dates)
    assert [(h.period, h.replays) for h in stored.history] == [("2024 H1", 12), ("2024 H2", 12)]   # 2025: 1, left out
    assert stored.history[0].profile.gap_alt_rate == stored.profile.gap_alt_rate
    loaded = store.load_playstyles()["P"]          # everything but the hands of each half-year's patterns is kept
    assert loaded.history == tuple(
        dataclasses.replace(h, patterns=dataclasses.replace(h.patterns, hands={})) for h in stored.history)
    assert stored.history[0].mistakes.replays == 12
    assert store.period_of("2023-07-15") == "2023 H2" and store.period_of("unknown") is None


def test_data_stored_before_the_deep_analysis_still_loads(tmp_path, monkeypatch, fixture_replay, fixture_beatmap):
    monkeypatch.setattr(store, "PLAYSTYLE_DIR", tmp_path)
    recs = read_patterns(fixture_replay, fixture_beatmap)
    items = [(f"r{i}", lambda: (recs, 1.0)) for i in range(12)]
    _, path = store.save_playstyle_from("P", items, dates={m: "2024-03-01" for m, _ in items})
    old = json.loads(path.read_text())
    for d in (old, *old["history"]):
        for key in ("hands", "mistakes", "places"):
            d.pop(key, None)
    path.write_text(json.dumps(old, indent=2))     # another size: it's read again
    loaded = store.load_playstyles()["P"]
    assert loaded.hands is loaded.mistakes is None and loaded.places == ()
    assert loaded.history[0].hands is loaded.history[0].mistakes is None


def test_the_shipped_players_are_compared_with_unless_theres_a_profile_of_them(tmp_path, monkeypatch, fixture_replay, fixture_beatmap):
    monkeypatch.setattr(store, "PLAYSTYLE_DIR", tmp_path / "playstyle")
    path = tmp_path / "examples.json.gz"
    monkeypatch.setattr(store, "EXAMPLES_PATH", path)
    assert store.playstyle_for("Me") == (None, {})                      # without them the app still works
    runs = [(read_patterns(fixture_replay, fixture_beatmap), 1.0, "a")]
    made = {name: store.build_playstyle(name, [("a", lambda: runs[0][:2])]) for name in ("Shipped", "Renamed", "Both")}
    path.write_bytes(store.pack_examples(made.values()))
    _, peers = store.playstyle_for("Me")
    assert peers.keys() == made.keys() and store.examples_code() == store.CODE_VERSION
    shipped = peers["Shipped"]
    assert shipped.profile == made["Shipped"].profile and shipped.hands == made["Shipped"].hands
    assert shipped.mistakes == made["Shipped"].mistakes
    assert {k: (c.n, c.observed) for k, c in shipped.patterns.cells.items()} == \
           {k: (c.n, c.observed) for k, c in made["Shipped"].patterns.cells.items()}
    assert not shipped.replay_md5s and not shipped.places               # not what they played
    mine, _ = store.save_playstyle("both", runs)                        # the user's own data of a shipped player
    pm = store.ProfileManager()
    pm.add_alias(pm.create_profile("Me"), "renamed")                    # and the user is one of them
    _, peers = store.playstyle_for("Me")
    assert peers.keys() == {"Shipped", "both"} and peers["both"].replay_md5s == mine.replay_md5s
