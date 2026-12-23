"""Finding osu!, and who is signed in — docs/app.md §3."""
from pathlib import Path

import pytest

import osu_install
from osu_install import Stable, find_lazer, find_stable, lazer_in, recognise, signed_in, stable_in, stable_of


@pytest.fixture(autouse=True)
def nothing_found(monkeypatch):
    """No osu! in the usual places or the registry, whatever is on this computer."""
    monkeypatch.setattr(osu_install, "detect_songs_folder", lambda: None)
    monkeypatch.setattr(osu_install, "detect_lazer_folder", lambda: None)
    monkeypatch.setattr(osu_install, "_registered_folders", lambda: [])


def _stable(folder: Path, songs: str = "Songs", name: str = "someone") -> Path:
    for sub in ("Songs", "Replays", "Data/r"):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    (folder / "osu!.pc user.cfg").write_text(f"# osu! configuration\r\nBeatmapDirectory = {songs}\r\nUsername = {name}\r\n")
    return folder


def _lazer(folder: Path, name: str = "someone") -> Path:
    (folder / "files").mkdir(parents=True)
    (folder / "client.realm").touch()
    (folder / "game.ini").write_text(f"Ruleset = 1\nUsername = {name}\n")
    return folder


def test_stable_is_found_where_windows_opens_its_files(tmp_path, monkeypatch):
    lazers_program = tmp_path / "osulazer" / "current"            # osu!.exe too, but no Songs
    lazers_program.mkdir(parents=True)
    osu = _stable(tmp_path / "Games" / "osu!")
    monkeypatch.setattr(osu_install, "_registered_folders", lambda: [lazers_program, osu])
    assert find_stable() == Stable(osu, osu / "Songs")


@pytest.mark.parametrize("command, folder", [
    (r'"D:\Games\osu!\osu!.exe" "%1"', r"D:\Games\osu!"),
    (r'C:\osu!\osu!.exe "%1"', r"C:\osu!"),
])
def test_the_folder_in_a_registered_command(command, folder):
    assert osu_install._EXE.search(command)[1] == folder


def test_songs_can_be_on_another_drive(tmp_path, monkeypatch):
    far = tmp_path / "other drive" / "Beatmaps"
    far.mkdir(parents=True)
    osu = _stable(tmp_path / "osu!", songs=str(far))
    assert stable_in(osu) == Stable(osu, far)
    monkeypatch.setattr(osu_install, "_registered_folders", lambda: [osu])
    assert stable_of(far).folder == osu                           # Replays and Data are in osu!'s folder, not next to it
    assert stable_of(osu / "Songs").folder == osu


def test_a_songs_folder_that_is_gone_falls_back_to_the_usual_one(tmp_path):
    osu = _stable(tmp_path / "osu!", songs=r"E:\gone")
    assert stable_in(osu).songs == osu / "Songs"


def test_lazer_is_found_where_it_was_moved_to(tmp_path, monkeypatch):
    usual, moved = tmp_path / "Roaming" / "osu", _lazer(tmp_path / "big drive" / "osu")
    usual.mkdir(parents=True)
    (usual / "storage.ini").write_text(f"FullPath = {moved}\n")
    assert lazer_in(usual) == moved / "files"
    (usual / "files").mkdir()                                     # left behind by the move
    monkeypatch.setattr(osu_install, "detect_lazer_folder", lambda: usual / "files")
    assert find_lazer() == moved / "files"


def test_folders_picked_by_hand(tmp_path):
    osu, lazer = _stable(tmp_path / "osu!"), _lazer(tmp_path / "lazer")
    assert recognise(osu) == recognise(osu / "Songs") == ("stable", osu / "Songs")
    assert recognise(lazer) == recognise(lazer / "files") == ("lazer", lazer / "files")
    assert recognise(tmp_path) is None and recognise(tmp_path / "missing") is None
    maps, copy = tmp_path / "x" / "Beatmaps", tmp_path / "copy of files"       # neither is in an osu! folder
    (maps / "1 a song").mkdir(parents=True)
    (maps / "1 a song" / "a.osu").touch()
    (copy / "a" / "ab").mkdir(parents=True)
    assert recognise(maps) == ("stable", maps) and recognise(copy) == ("lazer", copy)


def test_who_is_signed_in(tmp_path):
    osu, lazer = _stable(tmp_path / "osu!", name="Old Name"), _lazer(tmp_path / "lazer", name="New Name")
    assert signed_in(osu / "Songs", lazer / "files") == ["Old Name", "New Name"]
    assert signed_in(None, lazer / "files") == ["New Name"] and signed_in(None, None) == []
