"""The beatmap index: MD5 → .osu file, for osu!stable's Songs folder and lazer's files folder."""
import hashlib
import os
import shutil
from pathlib import Path

import pytest

from mass_add import BeatmapIndex, is_lazer_folder

FIXTURES = Path(__file__).parent / "fixtures"
MAP_MD5 = hashlib.md5((FIXTURES / "map.osu").read_bytes()).hexdigest()


@pytest.fixture
def stable(tmp_path):
    songs = tmp_path / "Songs"
    (songs / "123 Some Set").mkdir(parents=True)
    shutil.copy(FIXTURES / "map.osu", songs / "123 Some Set" / "map.osu")
    (songs / "123 Some Set" / "audio.mp3").write_bytes(b"ID3 not a map")
    return songs


@pytest.fixture
def lazer(tmp_path):
    files = tmp_path / "osu" / "files"
    blob = hashlib.sha256((FIXTURES / "map2.osu").read_bytes()).hexdigest()
    for name, data in ((blob, (FIXTURES / "map2.osu").read_bytes()), ("ab" * 32, b"\xff\xfb audio")):
        (files / name[0] / name[:2]).mkdir(parents=True, exist_ok=True)
        (files / name[0] / name[:2] / name).write_bytes(data)
    return files


def test_finds_maps_in_a_stable_songs_folder(stable):
    index = BeatmapIndex()
    assert not is_lazer_folder(stable)
    assert index.find([stable], MAP_MD5) == stable / "123 Some Set" / "map.osu"
    assert index.find([stable], "0" * 32) is None


def test_finds_maps_among_lazer_blobs(lazer):
    md5 = hashlib.md5((FIXTURES / "map2.osu").read_bytes()).hexdigest()
    assert is_lazer_folder(lazer)
    found = BeatmapIndex().find([lazer], md5)
    assert found is not None and found.parent.parent.parent == lazer


def test_only_new_or_changed_files_are_read_again(stable, monkeypatch):
    index = BeatmapIndex()
    index.refresh(stable)
    reads = []
    real_read = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: reads.append(self.name) or real_read(self))
    index.refresh(stable, force=True)
    assert reads == []                                   # nothing changed
    new = stable / "456 Other" / "other.osu"
    new.parent.mkdir()
    shutil.copy(FIXTURES / "map2.osu", new)
    index.refresh(stable, force=True)
    assert reads == ["other.osu"]


def test_removed_files_leave_the_index(stable):
    index = BeatmapIndex()
    assert index.find([stable], MAP_MD5) is not None
    shutil.rmtree(stable / "123 Some Set")
    index.refresh(stable, force=True)
    assert index.find([stable], MAP_MD5) is None


def test_batches_get_every_map_of_every_folder(stable, lazer):
    md5_2 = hashlib.md5((FIXTURES / "map2.osu").read_bytes()).hexdigest()
    maps = BeatmapIndex().all([stable, lazer])
    assert set(maps) == {MAP_MD5, md5_2}


def test_a_map_in_both_comes_from_the_first_folder(stable, tmp_path):
    lazer = tmp_path / "osu" / "files"
    (lazer / "c" / "cd").mkdir(parents=True)
    shutil.copy(FIXTURES / "map.osu", lazer / "c" / "cd" / ("cd" * 32))
    index = BeatmapIndex()
    for folder in (stable, lazer):
        index.refresh(folder)
    assert index.find([stable, lazer], MAP_MD5).parent.parent == stable
    assert index.find([lazer, stable], MAP_MD5).parent.parent.parent == lazer
    assert index.all([stable, lazer])[MAP_MD5].parent.parent == stable
