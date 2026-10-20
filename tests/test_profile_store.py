"""Player profiles in SQLite: lookup by any username, saving replays, importing the old JSON files."""
import json
import threading

import pytest

import profile as store


@pytest.fixture
def pm(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "PROFILE_DIR", tmp_path / "profiles")
    return store.ProfileManager()


def _rec(md5, date="2026-01-01", **kw):
    return {"replay_md5": md5, "date": date, "beatmap_title": f"Map {md5}", "accuracy": 99.0, **kw}


def test_profiles_are_found_by_any_username_in_any_case(pm):
    p = pm.create_profile("Alpha")
    pm.add_alias(p, "OldName")
    assert pm.find_profile("alpha")["display_name"] == "Alpha"
    assert pm.find_profile("OLDNAME")["aliases"] == ["Alpha", "OldName"]
    assert pm.find_profile("nobody") is None


def test_replays_are_saved_once_and_can_be_removed(pm):
    p = pm.create_profile("Alpha")
    assert pm.add_replay(p, _rec("a")) and pm.add_replay(p, _rec("b"))
    assert not pm.add_replay(p, _rec("a"))                    # already there
    assert [r["replay_md5"] for r in pm.find_profile("Alpha")["replays"]] == ["a", "b"]
    assert pm.remove_replay(p, "a") and not pm.remove_replay(p, "a")
    assert [r["replay_md5"] for r in p["replays"]] == ["b"]
    assert pm.find_profile("Alpha")["replay_count"] == 1


def test_list_profiles_counts_without_loading_replays(pm):
    for name, n in (("Beta", 2), ("alpha", 1)):
        p = pm.create_profile(name)
        for i in range(n):
            pm.add_replay(p, _rec(f"{name}{i}"))
    listed = pm.list_profiles()
    assert [(p["display_name"], p["replay_count"]) for p in listed] == [("alpha", 1), ("Beta", 2)]
    assert all("replays" not in p for p in listed)
    assert pm.replay_md5s() == {"Beta0", "Beta1", "alpha0"}
    light = pm.find_profile("Beta", with_replays=False)
    assert "replays" not in light and pm.add_replay(light, _rec("x")) and light["replay_count"] == 3


def test_deleting_a_profile_deletes_its_usernames_and_replays(pm):
    p = pm.create_profile("Alpha")
    pm.add_alias(p, "Alt")
    pm.add_replay(p, _rec("a"))
    pm.delete_profile(p)
    assert pm.find_profile("Alt") is None and pm.replay_md5s() == set()
    pm.create_profile("Alt")                                   # the name is free again


def test_old_json_profiles_are_imported_once(tmp_path, monkeypatch):
    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "Alpha.json").write_text(json.dumps({
        "display_name": "Alpha", "aliases": ["Alpha", "A2"], "layout": "KDDK", "created": "2025-01-01",
        "replays": [_rec("a", playstyle={"name": "Semi-Alt"}), _rec("b")]}), encoding="utf-8")
    monkeypatch.setattr(store, "PROFILE_DIR", folder)
    pm = store.ProfileManager()
    p = pm.find_profile("a2")
    assert p["display_name"] == "Alpha" and p["created"] == "2025-01-01"
    assert [r["replay_md5"] for r in p["replays"]] == ["a", "b"]
    assert all("playstyle" not in r for r in p["replays"])     # the old classifier's data is dropped
    assert not (folder / "Alpha.json").exists() and (folder / "json-backup" / "Alpha.json").exists()
    store.ProfileManager()                                     # nothing to import the second time
    assert pm.find_profile("Alpha")["replay_count"] == 2


def test_saving_from_several_threads_keeps_every_replay(pm):
    p = pm.create_profile("Alpha")

    def add(prefix):
        own = store.ProfileManager()
        light = own.find_profile("Alpha", with_replays=False)
        for i in range(40):
            own.add_replay(light, _rec(f"{prefix}{i}"))
    threads = [threading.Thread(target=add, args=(c,)) for c in "abcd"]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert pm.find_profile("Alpha")["replay_count"] == 160


def test_playstyle_start_date_is_kept_per_profile(pm):
    p = pm.create_profile("Alpha")
    assert p["since"] == ""
    pm.set_since(p, "2022-01-01")
    assert pm.find_profile("alpha", with_replays=False)["since"] == "2022-01-01"
