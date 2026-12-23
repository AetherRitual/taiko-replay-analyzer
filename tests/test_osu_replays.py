"""The replays osu! keeps — docs/app.md §4."""
import hashlib
import os
import shutil
import struct
import time
from pathlib import Path

import pytest

import mass_add
from mass_add import BeatmapIndex, read_lazer_file, read_replays
from osr_header import read_osr_header
from osu_replays import copy_replay, is_osus_copy, kept_replays, new_in_store, new_replays, players

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def walk_every_time(monkeypatch):
    monkeypatch.setattr(mass_add, "INDEX_FRESH_S", 0)


def _osu_string(s: str) -> bytes:
    return b"\x0b" + bytes([len(s)]) + s.encode()


def _replay(path: Path, player: str, md5: str, mode: int = 1, map_md5: str = "m" * 32) -> Path:
    """A replay file with nothing pressed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Bi", mode, 20260101) + _osu_string(map_md5) + _osu_string(player) + _osu_string(md5)
                     + struct.pack("<6HiHBi", 1, 0, 0, 0, 0, 0, 100, 1, 1, 0) + b"\x00" + struct.pack("<qi", 0, 0))
    return path


def _stored(lazer: Path, source: bytes) -> Path:
    """A file as lazer keeps it: named after its hash, in folders of its first letters."""
    name = hashlib.sha256(source).hexdigest()
    path = lazer / name[0] / name[:2] / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(source)
    return path


@pytest.fixture
def osu(tmp_path):
    """(stable's Songs folder, lazer's files folder), empty."""
    songs, lazer = tmp_path / "osu!" / "Songs", tmp_path / "lazer" / "files"
    for folder in (songs, songs.parent / "Replays", songs.parent / "Data" / "r", lazer, lazer.parent / "exports"):
        folder.mkdir(parents=True)
    return songs, lazer


def test_lazers_files_are_told_apart_by_how_they_start(osu, tmp_path):
    _, lazer = osu
    beatmap = _stored(lazer, (FIXTURES / "map.osu").read_bytes())
    replay = _stored(lazer, (FIXTURES / "replay.osr").read_bytes())
    mania = _stored(lazer, _replay(tmp_path / "m.osr", "me", "x", mode=3).read_bytes())
    song = _stored(lazer, b"ID3\x04" + bytes(500))
    tiny = _stored(lazer, b"\x01")
    damaged = _stored(lazer, (FIXTURES / "replay.osr").read_bytes()[:80])
    assert read_lazer_file(beatmap) == (hashlib.md5(beatmap.read_bytes()).hexdigest(), None)
    md5, header = read_lazer_file(replay)
    assert md5 is None and header == read_osr_header(FIXTURES / "replay.osr")
    assert [read_lazer_file(p) for p in (mania, song, tiny, damaged, lazer / "gone")] == [(None, None)] * 5


def test_every_taiko_replay_is_found_once(osu):
    songs, lazer = osu
    saved = _replay(songs.parent / "Replays" / "me - song.osr", "me", "a")
    _replay(songs.parent / "Data" / "r" / "0123-1.osr", "me", "a")            # the same play, as osu! keeps it
    _replay(songs.parent / "Data" / "r" / "0123-2.osr", "me", "b")
    _replay(songs.parent / "Data" / "r" / "0123-3.osr", "me", "std", mode=0)
    (songs.parent / "Data" / "r" / "0123-2.osg").write_bytes(b"graph")
    _stored(lazer, _replay(lazer.parent / "exports" / "me playing.osr", "ME", "c").read_bytes())
    found = {r.replay_md5: r for r in kept_replays(songs, lazer)}
    assert found.keys() == {"a", "b", "c"} and found["a"].path == saved


def test_replays_in_lazer_are_forgotten_with_their_file(osu, tmp_path):
    _, lazer = osu
    path = _stored(lazer, _replay(tmp_path / "x.osr", "me", "a").read_bytes())
    assert [r.replay_md5 for r in kept_replays(None, lazer)] == ["a"]
    path.unlink()
    assert kept_replays(None, lazer) == []


def test_an_index_from_before_replays_counted_is_looked_through_again(osu, tmp_path):
    _, lazer = osu
    path = _stored(lazer, _replay(tmp_path / "x.osr", "me", "a").read_bytes())
    index = BeatmapIndex()
    with index._db() as con:                                                  # as the last version left it
        con.execute("DROP TABLE taiko_replays")
        con.execute("INSERT INTO beatmaps VALUES (?, ?, NULL)", (str(path), path.stat().st_mtime))
    assert [r.replay_md5 for r in kept_replays(None, lazer)] == ["a"]


def test_names_in_different_cases_are_one_player(osu):
    songs, _ = osu
    for i, name in enumerate(["Me", "Me", "me", "friend", ""]):
        _replay(songs.parent / "Data" / "r" / f"{i}.osr", name, str(i))
    assert players(kept_replays(songs, None)) == [("Me", 3), ("friend", 1)]


def test_new_plays_of_known_players_are_offered_without_saving_them(osu, tmp_path):
    songs, lazer = osu
    before = time.time() - 100
    old = _replay(songs.parent / "Data" / "r" / "old.osr", "Me", "old")
    os.utime(old, (before - 50, before - 50))
    _replay(songs.parent / "Data" / "r" / "1.osr", "Me", "stable play")
    _replay(songs.parent / "Data" / "r" / "2.osr", "stranger", "watched")
    _stored(lazer, _replay(tmp_path / "x.osr", "Me", "lazer play").read_bytes())
    _replay(songs.parent / "Replays" / "s.osr", "stranger", "saved on purpose")
    _replay(songs.parent / "Replays" / "m.osr", "Me", "stable play")          # F2 on the same play
    found, newest = new_replays([songs.parent / "Replays"], before, {"known"}, new_in_store(songs, lazer, before), {"me"})
    assert sorted(r.replay_md5 for _, r in found) == ["lazer play", "saved on purpose", "stable play"]
    assert newest > before
    assert new_replays([songs.parent / "Replays"], newest, set(), new_in_store(songs, lazer, newest), {"me"}) == ([], newest)


def test_copies_have_readable_names_and_are_made_once(osu, tmp_path):
    songs, lazer = osu
    source = _replay(songs.parent / "Data" / "r" / "1.osr", "a/b", "0123456789abcdef")
    copy = copy_replay(source, "a/b", 'Artist - What? [x: "y"]' + "z" * 300, "2026-12-23", "0123456789abcdef")
    assert copy.read_bytes() == source.read_bytes() and copy.parent.name == "a_b"
    assert copy.name.startswith("Artist - What_ [x_ _y_]") and copy.name.endswith(" 01234567.osr") and len(copy.name) < 150
    source.unlink()                                                           # osu! deleted the score
    assert copy_replay(source, "a/b", 'Artist - What? [x: "y"]' + "z" * 300, "2026-12-23", "0123456789abcdef") == copy
    assert is_osus_copy(source, songs, lazer) and is_osus_copy(lazer / "a" / "ab" / "abc", songs, lazer)
    assert not is_osus_copy(songs.parent / "Replays" / "m.osr", songs, lazer) and not is_osus_copy(copy, songs, lazer)


def test_many_replays_are_read_as_one_by_one(tmp_path, monkeypatch):
    jobs = []
    for i in range(6):
        jobs.append((shutil.copy(FIXTURES / ("replay.osr" if i % 2 else "replay2.osr"), tmp_path / f"{i}.osr"), FIXTURES / "map.osu"))
    jobs.append((_replay(tmp_path / "broken.osr", "me", "x"), tmp_path / "no map.osu"))
    one_by_one = list(read_replays(jobs))
    assert one_by_one[-1] is None and None not in one_by_one[:-1]
    monkeypatch.setattr(mass_add, "POOL_FROM", 1)
    assert list(read_replays(jobs)) == one_by_one
