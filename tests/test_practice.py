"""Practice difficulties — docs/practice-diffs.md."""
import shutil
from pathlib import Path

import pytest

from osu_parser import parse_osu
from practice import (CONTEXT_S, can_practice, cut_practice, practice_version,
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
        "Tags:fast jazz practice", "BeatmapID:0", "BeatmapSetID:45"]


def test_practice_tag_is_added_once_and_added_when_there_are_no_tags():
    again, _ = cut_practice(cut_practice(SMALL, 0, 100000, "v")[0], 0, 100000, "v")
    assert "Tags:fast jazz practice" in _lines(again, "Metadata")
    no_tags = SMALL.replace("Tags:fast jazz\r\n", "")
    assert "Tags:practice" in _lines(cut_practice(no_tags, 0, 100000, "v")[0], "Metadata")


def test_everything_else_is_unchanged_including_line_endings():
    text, _ = cut_practice(SMALL, 0, 100000, "Oni")
    assert text.count("\r\n") == SMALL.count("\r\n") and "\n" not in text.replace("\r\n", "")
    assert _lines(text, "TimingPoints") == _lines(SMALL, "TimingPoints")
    assert text.startswith("osu file format v14\r\n")


def test_version_names_the_problem_part():
    assert practice_version("Inner Oni", 83_400, 101_900) == "Inner Oni (practice 1:23-1:41)"
    assert practice_version("Inner Oni", 27_586, 27_666) == "Inner Oni (practice 0:27)"


def test_written_diff_is_a_playable_map_next_to_the_original(tmp_path):
    folder = tmp_path / "768440 BlackY - Nobodyknows Eden"
    folder.mkdir()
    original = folder / "BlackY - Nobodyknows Eden (namaniku) [Inner Oni].osu"
    shutil.copy(FIXTURES / "map.osu", original)

    diff = write_practice_diff(original, 60000, 65000, 1.0)

    assert diff.path.parent == folder
    assert diff.path.name == "BlackY - Nobodyknows Eden (namaniku) [Inner Oni (practice 100-105)].osu"
    beatmap = parse_osu(diff.path)
    assert beatmap.version == "Inner Oni (practice 1:00-1:05)"
    assert beatmap.beatmap_id == 0
    times = [h.time for h in beatmap.hit_objects]
    assert len(times) == diff.notes > 0
    assert min(times) >= 45000 and max(times) <= 80000
    assert beatmap.timing_points == parse_osu(original).timing_points
    assert original.read_bytes() == (FIXTURES / "map.osu").read_bytes()


def test_making_the_same_part_twice_overwrites_it(tmp_path):
    original = tmp_path / "map.osu"
    shutil.copy(FIXTURES / "map.osu", original)
    a = write_practice_diff(original, 60000, 65000, 1.0)
    b = write_practice_diff(original, 60000, 65000, 1.0)
    assert a.path == b.path and len(list(tmp_path.glob("*.osu"))) == 2


@pytest.mark.parametrize("name, ok", [
    ("Artist - Title (Mapper) [Oni].osu", True),
    ("3f9a" + "0" * 60, False),        # lazer's files folder: named by hash, no .osu
])
def test_only_stable_maps_can_get_practice_diffs(name, ok):
    assert can_practice(Path("/songs") / name) is ok
