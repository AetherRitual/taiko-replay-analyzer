"""Practice difficulties — docs/practice-diffs.md."""
import shutil
import zipfile
from pathlib import Path

import pytest

import practice
from osu_parser import parse_osu
from practice import (CONTEXT_S, TOOL_TAG, can_practice, cut_practice, import_into_osu, practice_version,
                      wait_for_import,
                      practice_window, write_practice_diff)

FIXTURES = Path(__file__).parent / "fixtures"

SMALL = (
    "osu file format v14\r\n"
    "\r\n"
    "[Metadata]\r\n"
    "Title:Song\r\n"
    "Artist:Someone\r\n"
    "Creator:Mapper\r\n"
    "Version:Oni\r\n"
    "Tags:fast jazz\r\n"
    "BeatmapID:123\r\n"
    "BeatmapSetID:45\r\n"
    "\r\n"
    "[Events]\r\n"
    "0,0,\"bg.jpg\",0,0\r\n"
    "2,1000,5000\r\n"
    "2,40000,45000\r\n"
    "Break,70000,90000\r\n"
    "\r\n"
    "[TimingPoints]\r\n"
    "0,300,4,1,0,100,1,0\r\n"
    "\r\n"
    "[HitObjects]\r\n"
    "256,192,500,1,0,0:0:0:0:\r\n"
    "256,192,30000,1,0,0:0:0:0:\r\n"
    "256,192,50000,1,8,0:0:0:0:\r\n"
    "256,192,62000,2,0,L|300:192,1,100\r\n"
    "256,192,80000,1,0,0:0:0:0:\r\n"
)


def _lines(text, section):
    out, inside = [], False
    for line in text.splitlines():
        if line.startswith("["):
            inside = line == f"[{section}]"
        elif inside and line:
            out.append(line)
    return out


def test_window_is_the_part_plus_context_in_real_time():
    assert practice_window(60000, 65000, 1.0) == (60000 - CONTEXT_S * 1000, 65000 + CONTEXT_S * 1000)
    # DT: 15 real seconds are 22.5 s of map time
    assert practice_window(60000, 65000, 1.5) == (60000 - 22500, 65000 + 22500)


def test_window_is_clamped_to_the_map_start():
    assert practice_window(4000, 6000, 1.0)[0] == 0


def test_only_hit_objects_starting_inside_the_window_are_kept():
    text, notes = cut_practice(SMALL, 30000, 62000, "Oni (practice)")
    assert notes == 3
    assert [line.split(",")[2] for line in _lines(text, "HitObjects")] == ["30000", "50000", "62000"]


def test_only_breaks_fully_inside_the_window_are_kept():
    text, _ = cut_practice(SMALL, 30000, 80000, "Oni (practice)")
    assert _lines(text, "Events") == ['0,0,"bg.jpg",0,0', "2,40000,45000"]


def test_metadata_gets_the_new_version_no_id_and_the_practice_tag():
    text, _ = cut_practice(SMALL, 0, 100000, "Oni (practice 0:30-0:50)")
    assert _lines(text, "Metadata") == [
        "Title:Song", "Artist:Someone", "Creator:Mapper", "Version:Oni (practice 0:30-0:50)",
        f"Tags:fast jazz practice {TOOL_TAG}", "BeatmapID:0", "BeatmapSetID:45"]


def test_practice_tag_is_added_once_and_added_when_there_are_no_tags():
    again, _ = cut_practice(cut_practice(SMALL, 0, 100000, "v")[0], 0, 100000, "v")
    assert f"Tags:fast jazz practice {TOOL_TAG}" in _lines(again, "Metadata")
    no_tags = SMALL.replace("Tags:fast jazz\r\n", "")
    assert f"Tags:practice {TOOL_TAG}" in _lines(cut_practice(no_tags, 0, 100000, "v")[0], "Metadata")


def test_everything_else_is_unchanged_including_line_endings():
    text, _ = cut_practice(SMALL, 0, 100000, "Oni")
    assert text.count("\r\n") == SMALL.count("\r\n") and "\n" not in text.replace("\r\n", "")
    assert _lines(text, "TimingPoints") == _lines(SMALL, "TimingPoints")
    assert text.startswith("osu file format v14\r\n")


def test_version_names_the_problem_part():
    assert practice_version("Inner Oni", 83_400, 101_900) == "Inner Oni (practice 1:23-1:41)"
    assert practice_version("Inner Oni", 27_586, 27_666) == "Inner Oni (practice 0:27)"


SET = "768440 BlackY - Nobodyknows Eden"


def _map(songs, folder=SET):
    (songs / folder).mkdir()
    original = songs / folder / "BlackY - Nobodyknows Eden (namaniku) [Inner Oni].osu"
    shutil.copy(FIXTURES / "map.osu", original)
    return original


def test_written_diff_is_a_playable_map_packed_for_the_maps_folder(tmp_path):
    original = _map(tmp_path)
    diff = write_practice_diff(original, 60000, 65000, 1.0)

    # stable imports an .osz from Songs into the folder of the same name
    assert diff.path == tmp_path / f"{SET}.osz"
    name = "BlackY - Nobodyknows Eden (namaniku) [Inner Oni (practice 100-105)].osu"
    with zipfile.ZipFile(diff.path) as z:
        assert z.namelist() == [name]
        z.extractall(original.parent)
    beatmap = parse_osu(original.parent / name)
    assert beatmap.version == "Inner Oni (practice 1:00-1:05)"
    assert beatmap.beatmap_id == 0
    times = [h.time for h in beatmap.hit_objects]
    assert len(times) == diff.notes > 0
    assert min(times) >= 45000 and max(times) <= 80000
    assert beatmap.timing_points == parse_osu(original).timing_points
    assert original.read_bytes() == (FIXTURES / "map.osu").read_bytes()
    assert sorted(p.name for p in tmp_path.iterdir()) == [SET, f"{SET}.osz"]   # nothing half-written left


def test_diffs_waiting_for_import_share_the_archive(tmp_path):
    original = _map(tmp_path)
    for start, end in ((60000, 65000), (90000, 95000), (60000, 65000)):
        diff = write_practice_diff(original, start, end, 1.0)
    with zipfile.ZipFile(diff.path) as z:
        assert len(z.namelist()) == len(set(z.namelist())) == 2


def test_a_folder_osu_would_rename_gets_its_song_and_background_along(tmp_path):
    original = _map(tmp_path, "1 Artist - Song feat. Someone")
    text = original.read_text(encoding="utf-8")
    audio = next(line.split(":", 1)[1].strip() for line in text.splitlines() if line.startswith("AudioFilename"))
    background = next(line.split('"')[1] for line in text.splitlines() if line.startswith("0,0,"))
    for name in (audio, background):
        (original.parent / name).write_bytes(b"x")
    with zipfile.ZipFile(write_practice_diff(original, 60000, 65000, 1.0).path) as z:
        assert {audio, background} < set(z.namelist()) and len(z.namelist()) == 3


def test_long_names_stay_under_the_windows_path_limit(tmp_path):
    folder = "1 " + "long " * 21 + "x"
    with zipfile.ZipFile(write_practice_diff(_map(tmp_path, folder), 60000, 65000, 1.0).path) as z:
        name = z.namelist()[0]
    assert len(folder) + len(name) <= 230 and name.endswith("[Inner Oni (practice 100-105)].osu")


def test_only_a_running_osu_is_asked_to_import(monkeypatch, tmp_path):
    started = []
    launcher = tmp_path / "osu-wine"
    launcher.touch(mode=0o755)
    monkeypatch.setattr(practice.shutil, "which", lambda name: str(launcher))
    monkeypatch.setattr(practice.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    assert not import_into_osu(tmp_path / "a.osz") and not started
    monkeypatch.setattr(practice, "_osu_running", lambda: True)
    monkeypatch.setattr(practice.tempfile, "gettempdir", lambda: str(tmp_path))
    assert import_into_osu(tmp_path / "Double  Space.osz")
    (cmd, flag, link), = started   # through a link: osu-wine would lose the double space
    assert (cmd, flag) == (str(launcher), "--osuhandler") and " " not in Path(link).name
    assert Path(link).resolve() == (tmp_path / "Double  Space.osz").resolve()


@pytest.mark.parametrize("name, ok", [
    ("Artist - Title (Mapper) [Oni].osu", True),
    ("3f9a" + "0" * 60, False),        # lazer's files folder: named by hash, no .osu
])
def test_only_stable_maps_can_get_practice_diffs(name, ok):
    assert can_practice(Path("/songs") / name) is ok


def test_the_next_one_waits_until_osu_has_taken_the_last(tmp_path, monkeypatch):
    archive = tmp_path / "a.osz"
    archive.write_bytes(b"")
    looks = []

    def running():
        looks.append(1)
        if len(looks) == 3:
            archive.unlink()         # imported
        return True

    wait_for_import(archive)         # osu! isn't running: no waiting
    monkeypatch.setattr(practice, "_osu_running", running)
    wait_for_import(archive)
    assert not archive.exists() and len(looks) == 3
