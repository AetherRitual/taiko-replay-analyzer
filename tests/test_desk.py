"""desk.py: JSON for the replay desk on workspace 15."""
import json
import shutil
from pathlib import Path

import pytest

import desk
from analyzer import ProblemSection
from app import load_replay
from viewer import replay_issues
from profile import ProfileManager

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def folders(tmp_path, monkeypatch):
    """A stable osu! folder with the fixture map in Songs and an empty Replays folder."""
    songs = tmp_path / "osu!" / "Songs"
    (songs / "768440 BlackY - Nobodyknows Eden").mkdir(parents=True)
    (tmp_path / "osu!" / "Replays").mkdir()
    shutil.copy(FIXTURES / "map.osu", songs / "768440 BlackY - Nobodyknows Eden" / "map.osu")
    monkeypatch.setattr(desk, "_folders", lambda: (songs, None))
    return songs


def _run(capsys, *argv):
    code = desk.main([str(a) for a in argv])
    return code, json.loads(capsys.readouterr().out)


def test_issues_lists_what_the_viewer_lists(folders, capsys):
    code, out = _run(capsys, "issues", FIXTURES / "replay.osr")
    assert code == 0 and out["player"] == "vodnanen" and out["can_practice"]
    assert out["title"].startswith("BlackY - Nobodyknows Eden")
    loaded = load_replay(FIXTURES / "replay.osr", [folders])
    listed, _ = replay_issues(loaded.analysis, loaded.playstyle)
    assert [(i["start"], i["end"], i["kind"]) for i in out["issues"]] == [(p.start_ms, p.end_ms, p.kind) for p in listed]


def test_issues_can_be_practised_unless_they_are_about_the_whole_replay(folders, capsys, monkeypatch):
    monkeypatch.setattr(desk, "replay_issues", lambda analysis, playstyle: ([
        ProblemSection(1000, 2000, "miss_cluster", "2 misses in 1.0s", 0.4),
        ProblemSection(0, 90000, "off_style", "Played like Roll", 0.5)], []))
    code, out = _run(capsys, "issues", FIXTURES / "replay.osr")
    assert [(i["label"], i["whole"], i["practice"]) for i in out["issues"]] == [
        ("Miss clusters", False, True), ("Off-style", True, False)]


def test_practice_packs_the_diff_for_osu_to_import(folders, capsys):
    code, out = _run(capsys, "practice", FIXTURES / "replay.osr", 60000, 65000)
    assert code == 0 and out["speed"] is None and out["notes"] > 0
    assert Path(out["path"]) == folders / "768440 BlackY - Nobodyknows Eden.osz" and out["importing"] is False
    assert "(practice 1:00-1:05)" in out["version"]


def test_a_missing_map_is_an_error_not_a_crash(folders, capsys):
    (folders / "768440 BlackY - Nobodyknows Eden" / "map.osu").unlink()
    code, out = _run(capsys, "practice", FIXTURES / "replay.osr", 60000, 65000)
    assert code == 1 and "isn't in your beatmap folders" in out["error"]


def test_recent_merges_saved_and_unsaved_replays_of_the_player_newest_first(folders, capsys):
    pm = ProfileManager()
    profile = pm.create_profile("Me")
    pm.add_alias(profile, "vodnanen")
    pm.add_replay(profile, {"replay_md5": "old", "date": "2020-01-01", "beatmap_title": "Old map",
                            "mods": "", "accuracy": 97.5, "n100": 3, "nmiss": 1, "ur": 120.0,
                            "osr_path": str(FIXTURES / "replay2.osr")})
    replays = folders.parent / "Replays"
    shutil.copy(FIXTURES / "replay.osr", replays / "vodnanen - BlackY - Nobodyknows Eden [Inner Oni] (2022-07-22) Taiko.osr")
    shutil.copy(FIXTURES / "nurend.osr", replays / "someone else.osr")

    code, out = _run(capsys, "recent", "--profile", "Me")

    assert code == 0 and out["profile"] == "Me" and out["built"] is None
    assert [(r["title"], r["new"]) for r in out["replays"]] == [
        ("BlackY - Nobodyknows Eden [Inner Oni]", True), ("Old map", False)]
    assert out["replays"][1]["mods"] == "NM"


def test_recent_for_an_unknown_profile_is_an_error(folders, capsys):
    code, out = _run(capsys, "recent", "--profile", "Nobody")
    assert code == 1 and "Nobody" in out["error"]


@pytest.mark.parametrize("name, player, title", [
    ("vodnanen - BlackY - Nobodyknows Eden [Inner Oni] (2022-07-22) Taiko.osr", "vodnanen",
     "BlackY - Nobodyknows Eden [Inner Oni]"),
    ("BFKB113PBK playing DJ Raisei - Song (Mapper) [Frenzy 1.25x] (2026-01-31_15-45).osr", "BFKB113PBK",
     "DJ Raisei - Song (Mapper) [Frenzy 1.25x]"),
])
def test_unsaved_replays_are_titled_from_their_file_name(name, player, title):
    assert desk._title_from_file(Path(name), player) == title


def test_watch_starts_the_app_at_the_issue(monkeypatch, capsys):
    started = []
    monkeypatch.setattr(desk.subprocess, "Popen", lambda cmd, **kw: started.append((cmd, kw)))
    code, out = _run(capsys, "watch", "/r/x.osr", "--at", 1234)
    [(cmd, kw)] = started
    assert code == 0 and cmd[1:] == [str(desk.ROOT / "main.py"), str(Path("/r/x.osr")), "--at", "1234.0"]
    assert kw["start_new_session"]
