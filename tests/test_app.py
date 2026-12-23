"""The app shell: screens, menus, dialogs and jobs, headless (dummy video driver)."""
import os
import shutil
import time
import zipfile
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
import pytest

import app as app_shell
from analyzer import ProblemSection
import config as cfg
import main
import osu_parser
from explain import explain
import profile as store
from app import App, HomeScreen, InputDialog, Job, ListDialog, MessageDialog, NightmareDialog, ProgressDialog
from compare_view import CompareScreen
from nightmare import KINDS
from pattern_reader import read_patterns
from profile_viewer import SEARCH_TAB, ProfileViewer
from viewer import DEEP_TAB, Viewer

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def screen():
    pygame.init()
    yield pygame.display.set_mode((1920, 1080))
    pygame.quit()


@pytest.fixture
def app(screen, tmp_path, monkeypatch):
    """An app with empty profile and playstyle stores, its own config and a Songs folder of the fixtures."""
    monkeypatch.setattr(store, "PROFILE_DIR", tmp_path / "profiles")
    monkeypatch.setattr(store, "PLAYSTYLE_DIR", tmp_path / "playstyle")
    monkeypatch.setattr(cfg, "_CONFIG_PATH", tmp_path / "config.txt")
    monkeypatch.setattr(osu_parser, "_CACHE_PATH", tmp_path / "beatmap_cache.json")
    songs = tmp_path / "Songs"
    songs.mkdir()
    shutil.copy(FIXTURES / "map.osu", songs / "map.osu")
    monkeypatch.setattr(app_shell, "CORPUS", tmp_path / "examples")     # none unless a test makes them
    a = App(screen, songs)
    a.show_home()
    return a


def _settle(app, timeout=20.0):
    """Run frames until every job has finished and been handled."""
    end = time.time() + timeout
    while app.jobs and time.time() < end:
        app.frame(0.01)
        time.sleep(0.01)
    app.frame(0.01)
    assert not app.jobs


def _click(app, rect):
    app.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=rect.center))


def _key(app, key, mod=0):
    app.handle_event(pygame.event.Event(pygame.KEYDOWN, key=key, mod=mod, unicode=""))


def _button(dialog, label):
    return next(b for b in dialog.buttons if b.label.startswith(label))


def test_starts_on_the_home_page_without_profiles(app):
    app.frame(0.01)
    assert isinstance(app.screen, HomeScreen) and app.profile is None


def test_opening_a_new_players_replay_asks_and_creates_their_profile(app):
    app.open_path(str(FIXTURES / "replay.osr"))
    assert isinstance(app.dialogs[-1], ProgressDialog)
    _settle(app)
    ask = app.dialogs[-1]
    assert isinstance(ask, MessageDialog) and ask.title.startswith("New player")
    app.frame(0.01)                                   # lays out the buttons
    _click(app, _button(ask, "Create profile").rect)
    app.frame(0.01)
    assert isinstance(app.screen, Viewer)
    profile = app.pm.find_profile(app.loaded.replay.player_name)
    assert len(profile["replays"]) == 1 and app.profile["display_name"] == profile["display_name"]
    # again: the profile exists now, so it's saved without asking (already there: not twice)
    app.open_path(str(FIXTURES / "replay.osr"))
    _settle(app)
    assert isinstance(app.screen, Viewer) and len(app.pm.find_profile(profile["display_name"])["replays"]) == 1


def test_viewer_p_goes_to_the_profile_and_back(app):
    app.open_path(str(FIXTURES / "replay.osr"))
    _settle(app)
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "Create profile").rect)
    app.frame(0.01)
    _key(app, pygame.K_p)
    assert isinstance(app.screen, ProfileViewer)
    app.back_to_replay()
    assert isinstance(app.screen, Viewer)


def test_an_issue_becomes_a_practice_diff(app):
    app.open_path(str(FIXTURES / "replay.osr"))
    _settle(app)
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "Create profile").rect)
    app.frame(0.01)
    v = app.screen
    v._issues = [ProblemSection(60000, 65000, "miss_cluster", "2 misses in 5.0s", 0.4)]
    v._open_issues(None)
    app.frame(0.01)
    _click(app, v._issue_btns["practice"].move(*v.origin))
    made = app.songs_folder.with_name(app.songs_folder.name + ".osz")   # the test's map sits right in Songs
    with zipfile.ZipFile(made) as z:
        assert "practice 1:00-1:05" in z.read(z.namelist()[0]).decode("utf-8")
    assert app.dialogs[-1].title == "Practice diff ready"


def _profile_with_patterns(app, fixture_replay, fixture_beatmap):
    """The fixture player's profile with stored pattern data, and a Songs folder with the map in a folder of its own."""
    folder = app.songs_folder / "1 BlackY - Eden"
    folder.mkdir()
    shutil.move(app.songs_folder / "map.osu", folder / "map.osu")
    store.save_playstyle(fixture_replay.player_name, [(read_patterns(fixture_replay, fixture_beatmap), 1.0, "a")])
    app.pm.create_profile(fixture_replay.player_name)
    app.show_profile(app.pm.find_profile(fixture_replay.player_name))
    app.frame(0.01)
    return folder


def _written(app, dialog, timeout=60.0):
    end = time.time() + timeout
    while not dialog.job.finished and time.time() < end:
        app.frame(0.01)
        time.sleep(0.01)
    app.frame(0.01)
    assert dialog.job.finished


def test_a_nightmare_map_from_the_profile_screen(app, fixture_replay, fixture_beatmap):
    folder = _profile_with_patterns(app, fixture_replay, fixture_beatmap)
    _click(app, app.screen._nightmare_rect.move(0, app.bar_h))
    _settle(app)
    songs = app.dialogs[-1]
    assert isinstance(songs, ListDialog)
    assert (store.PROFILE_DIR.parent / "measures.gz").exists()      # read once, then kept
    _key(app, pygame.K_RETURN)
    app.frame(0.01)
    d = app.dialogs[-1]
    assert isinstance(d, NightmareDialog) and d.song.folder == folder
    _written(app, d)
    assert d.job.error is None and set(d.maps) == {(k, 0, i) for k in KINDS if k != "speed" for i in range(3)}
    _click(app, next(rect for rect, name, value in d.rects if (name, value) == ("kind", "gaps")))
    _key(app, pygame.K_RIGHT)
    app.frame(0.01)
    assert (d.kind, d.level) == ("gaps", 2)
    d.kind = "snaps"
    assert d._about()[1][0].startswith("Odd snaps: ")          # what the snaps are, not streams
    d.kind = "gaps"
    chosen = d.chosen
    _click(app, _button(d, "Make it").rect)
    app.frame(0.01)
    assert app.dialogs[-1] is d and ("gaps", 0, 2) not in d.maps          # still open, for the next one
    other = d.maps["tech", 0, 2]
    _click(app, next(rect for rect, name, value in d.rects if (name, value) == ("kind", "tech")))
    _click(app, _button(d, "Make it").rect)
    end = time.time() + 60
    while (app.jobs or not d.job.finished or len(d.maps) < 3 * (len(KINDS) - 1)) and time.time() < end:      # another version of both gets written
        app.frame(0.01)
        time.sleep(0.01)
    assert d.status.startswith(f"[{other.name}] is made.")
    names = {m.name for m in d.maps.values()}
    assert not names & {chosen.name, other.name} and chosen.name != other.name
    with zipfile.ZipFile(folder.with_name(folder.name + ".osz")) as z:
        texts = [z.read(n).decode("utf-8") for n in z.namelist()]
    assert len(texts) == 2 and all(any(f"Version:{m.name}\r\n" in t.replace("\r\n", "\n").replace("\n", "\r\n") for t in texts) for m in (chosen, other))


def test_the_dialog_speeds_songs_up(app, fixture_replay, fixture_beatmap, monkeypatch):
    _profile_with_patterns(app, fixture_replay, fixture_beatmap)
    saved = []
    monkeypatch.setattr(app, "make_nightmare", lambda m, tell: saved.append(m))
    app.nightmare_dialog()
    _settle(app)
    _key(app, pygame.K_RETURN)
    app.frame(0.01)
    d = app.dialogs[-1]
    _written(app, d)
    assert d.kind == "speed" and d.chosen.backbone.rate > 1
    for _ in range(2):                                                  # the second time it's there already
        _click(app, _button(d, "Make it").rect)
        app.frame(0.01)
    assert saved == [d.chosen] and "already has" in d.status
    _click(app, next(rect for rect, name, value in d.rects if (name, value) == ("kind", "gaps")))
    app.frame(0.01)
    _click(app, next(rect for rect, name, value in d.rects if (name, value) == ("tempo", 2)))
    app.frame(0.01)
    _written(app, d)
    assert {(k, 2, i) for k in ("stamina", "tech", "gaps", "everything") for i in range(3)} < set(d.maps)
    assert d.chosen.backbone.rate > 1 and " BPM)" in d.chosen.name


def test_closing_the_dialog_stops_the_writing(app, fixture_replay, fixture_beatmap):
    _profile_with_patterns(app, fixture_replay, fixture_beatmap)
    app.nightmare_dialog()
    _settle(app)
    _key(app, pygame.K_RETURN)
    app.frame(0.01)
    d = app.dialogs[-1]
    _key(app, pygame.K_ESCAPE)
    end = time.time() + 20
    while not d.job.finished and time.time() < end:
        time.sleep(0.01)
    assert d.job.finished and d.job.error is None and len(d.maps) < 12


def test_the_song_list_is_kept_until_there_are_new_maps(app, fixture_replay, fixture_beatmap, monkeypatch):
    _profile_with_patterns(app, fixture_replay, fixture_beatmap)
    read = []
    monkeypatch.setattr("app.list_songs", lambda *a: read.append(1) or [])
    for _ in range(2):
        app.nightmare_dialog()
        _settle(app)
        app.dialogs.clear()
    assert len(read) == 1
    (app.songs_folder / "2 New").mkdir()
    app.nightmare_dialog()
    _settle(app)
    assert len(read) == 2


def test_nightmare_maps_wait_for_the_map_and_say_why_one_cant_be_made(app, fixture_replay, fixture_beatmap, monkeypatch):
    folder = _profile_with_patterns(app, fixture_replay, fixture_beatmap)
    (folder / "map.osu").write_text("osu file format v14\n\n[Metadata]\nTitle:Empty\nArtist:Nobody\n")
    app.nightmare_dialog()
    _settle(app)
    _key(app, pygame.K_RETURN)
    app.frame(0.01)
    d = app.dialogs[-1]
    _written(app, d)
    assert "empty, damaged" in d._about()[0][0]
    _key(app, pygame.K_RETURN)                          # nothing to make: stays open
    app.frame(0.01)
    assert app.dialogs[-1] is d
    _click(app, _button(d, "Other song").rect)
    app.frame(0.01)
    assert isinstance(app.dialogs[-1], ListDialog)


def test_nightmare_maps_need_pattern_data_and_songs(app, fixture_replay, fixture_beatmap):
    app.pm.create_profile("Nobody")
    app.show_profile(app.pm.find_profile("Nobody"))
    app.nightmare_dialog()
    assert "pattern data" in app.dialogs.pop().lines[0][0]
    _profile_with_patterns(app, fixture_replay, fixture_beatmap)
    app.songs_folder = None
    app.nightmare_dialog()
    assert "Songs folder" in app.dialogs.pop().lines[0][0]


def test_a_replay_opened_at_an_issue_shows_that_issue(app, monkeypatch):
    issues = [ProblemSection(30000, 31000, "miss_cluster", "2 misses in 1.0s", 0.4),
              ProblemSection(60000, 65000, "hundred_cluster", "5 100s in 5.0s", 0.5)]
    monkeypatch.setattr(Viewer, "_build_issues", lambda self: (issues, []))
    app.pm.create_profile("vodnanen")
    app.open_path(str(FIXTURES / "replay.osr"), at_ms=60000)
    _settle(app)
    v = app.screen
    assert isinstance(v, Viewer) and v._issue_sel == 1 and v.game_time == 58500


def test_maps_outside_a_songs_folder_get_no_practice_button(app):
    app.open_path(str(FIXTURES / "replay.osr"))
    _settle(app)
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "Create profile").rect)
    app.frame(0.01)
    app.loaded.osu_path = Path("/lazer/files/3/3f/3f" + "0" * 62)
    app.show_replay(app.loaded, from_profile=False)
    assert app.screen.on_practice_diff is None


def test_missing_beatmap_offers_the_replay_without_it(app):
    (app.songs_folder / "map.osu").unlink()
    app.open_path(str(FIXTURES / "replay.osr"))
    _settle(app)
    missing = app.dialogs[-1]
    assert missing.title == "Beatmap not found"
    app.frame(0.01)
    _click(app, _button(missing, "Open without the map").rect)
    app.frame(0.01)
    assert isinstance(app.screen, Viewer) and not app.loaded.beatmap.hit_objects
    assert not app.dialogs and app.pm.list_profiles() == []       # shown, not saved


def test_menus_open_run_and_close(app):
    app.frame(0.01)
    profiles_menu = next(r for r, i in app.menu_rects if app.menus[i][0] == "Profiles")
    _click(app, profiles_menu)
    app.frame(0.01)
    assert app.open_menu is not None
    new = next(r for r, item in app.item_rects if item.label == "New profile…")
    _click(app, new)
    assert app.open_menu is None and isinstance(app.dialogs[-1], InputDialog)
    for ch in "Somebody":
        app.handle_event(pygame.event.Event(pygame.TEXTINPUT, text=ch))
    _key(app, pygame.K_RETURN)
    app.frame(0.01)
    assert isinstance(app.screen, ProfileViewer) and app.profile["display_name"] == "Somebody"
    assert cfg.get("last_profile") == "Somebody"
    # disabled items do nothing; Esc closes an open menu
    _click(app, profiles_menu)
    app.frame(0.01)
    _key(app, pygame.K_ESCAPE)
    assert app.open_menu is None


def test_switch_and_delete_profiles(app):
    for name in ("Alpha", "Beta"):
        app.pm.create_profile(name)
    _key(app, pygame.K_p, pygame.KMOD_CTRL)
    pick = app.dialogs[-1]
    assert isinstance(pick, ListDialog) and [it[0] for it in pick.items] == ["Alpha", "Beta"]
    for ch in "bet":
        app.handle_event(pygame.event.Event(pygame.TEXTINPUT, text=ch))
    _key(app, pygame.K_RETURN)
    app.frame(0.01)
    assert app.profile["display_name"] == "Beta" and isinstance(app.screen, ProfileViewer)
    app.delete_profile_dialog()
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "Delete").rect)
    assert app.pm.find_profile("Beta") is None and isinstance(app.screen, HomeScreen)


def test_dropping_a_folder_offers_to_add_its_replays(app, tmp_path):
    folder = tmp_path / "replays"
    folder.mkdir()
    shutil.copy(FIXTURES / "replay.osr", folder / "a.osr")
    app.handle_event(pygame.event.Event(pygame.DROPFILE, file=str(folder)))
    dialog = app.dialogs[-1]
    assert isinstance(dialog, InputDialog) and dialog.field.value == str(folder)
    _key(app, pygame.K_RETURN)
    _settle(app)
    assert app.dialogs[-1].title == "Replays added"
    assert len(app.pm.list_profiles()) == 1


def test_job_errors_are_shown_and_cancel_stops_it(app):
    def fail(job):
        raise ValueError("broken file")
    app.run_job(Job("Testing", fail))
    _settle(app)
    assert app.dialogs[-1].title == "Testing: failed"

    def slow(job):
        for i in range(1000):
            job.progress(i, 1000)
            time.sleep(0.005)
    app.run_job(Job("Slow", slow))
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "Cancel").rect)
    _settle(app)
    assert any(t[0] == "Slow: cancelled" for t in app.toasts)


def test_every_screen_draws_with_the_bar_menus_and_dialogs(app):
    app.pm.create_profile("Alpha")
    for show in (app.show_home, lambda: app.show_profile(app.pm.find_profile("Alpha"))):
        show()
        for i in range(len(app.menus)):
            app.open_menu = i
            app.frame(0.01)
        app.open_menu = None
        for dialog in (app.shortcuts_dialog, app.about_dialog, app.map_folders_dialog,
                       app.open_replay_dialog, app.switch_profile_dialog):
            dialog()
            app.frame(0.01)
            app.dialogs.clear()


def test_the_screen_under_a_dialog_is_drawn_once(app, monkeypatch):
    app.pm.create_profile("Alpha")
    app.show_profile(app.pm.find_profile("Alpha"))
    app.about_dialog()
    app.frame(0.01)
    first = pygame.image.tobytes(app.display, "RGB")
    drawn = []
    monkeypatch.setattr(app.screen, "frame", lambda *a: drawn.append(a))
    for _ in range(3):
        app.frame(0.01)
    assert not drawn and pygame.image.tobytes(app.display, "RGB") == first
    app.dialogs.clear()
    app.frame(0.01)
    assert drawn                                                    # gone: the screen is drawn again


def test_adding_a_folder_hashes_the_songs_folder_once(app, tmp_path, monkeypatch):
    folder = tmp_path / "replays"
    folder.mkdir()
    for name in ("a.osr", "b.osr"):
        shutil.copy(FIXTURES / "replay.osr", folder / name)
    shutil.copy(FIXTURES / "duski.osr", folder / "c.osr")          # its map isn't in the Songs folder

    def no_search(*a, **k):
        raise AssertionError("looked up one replay's map instead of using the batch's index")
    monkeypatch.setattr(app_shell.BeatmapIndex, "find", no_search)
    app.mass_add(str(folder))
    _settle(app)
    done = app.dialogs[-1]
    assert done.title == "Replays added"
    assert any("without a map" in text and " 1 without" in text for text, _ in done.lines)


def test_rebuild_asks_for_the_start_date_and_uses_only_those_replays(app):
    app.open_path(str(FIXTURES / "replay.osr"))
    _settle(app)
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "Create profile").rect)
    app.frame(0.01)
    played = app.profile["replays"][0]["date"]
    app.rebuild_playstyle()
    ask = app.dialogs[-1]
    assert isinstance(ask, InputDialog) and ask.field.value == ""
    later = str(int(played[:4]) + 1)
    ask.field.value = later
    _key(app, pygame.K_RETURN)
    app.frame(0.01)
    assert isinstance(app.dialogs[-1], MessageDialog) and "Nothing to rebuild" in app.dialogs[-1].title
    assert app.pm.find_profile(app.profile["display_name"])["since"] == later
    app.dialogs.clear()
    app.rebuild_playstyle()
    assert app.dialogs[-1].field.value == later                     # remembered
    app.dialogs[-1].field.value = ""
    _key(app, pygame.K_RETURN)
    _settle(app)
    stored = store.load_playstyles()[app.profile["display_name"]]
    assert stored.profile.replay_count == 1


def test_new_replays_are_the_unknown_taiko_ones_after_the_checkpoint(tmp_path):
    folder = tmp_path / "Replays"
    folder.mkdir()
    old, new, known = folder / "old.osr", folder / "new.osr", folder / "known.osr"
    for p in (old, new, known):
        shutil.copy(FIXTURES / "replay.osr", p)
    shutil.copy(FIXTURES / "replay2.osr", new)
    os.utime(old, (1000, 1000))
    found, newest = app_shell.new_replays([folder], since=2000, known=set())
    assert {p.name for p, _ in found} == {"new.osr", "known.osr"} and newest > 2000
    md5_known = next(r for p, r in found if p.name == "known.osr").replay_md5
    found, _ = app_shell.new_replays([folder, tmp_path / "missing"], since=2000, known={md5_known})
    assert [p.name for p, _ in found] == ["new.osr"]


def test_watched_replays_show_in_the_bar_and_can_be_added(app, tmp_path, monkeypatch):
    folder = tmp_path / "Replays"
    folder.mkdir()
    monkeypatch.setattr(app, "watch_folders", lambda: [folder])
    app.check_new_replays(wait=True)                 # first look: a checkpoint, nothing offered
    assert app.inbox == []
    shutil.copy(FIXTURES / "replay.osr", folder / "fresh.osr")
    os.utime(folder / "fresh.osr", None)
    app.check_new_replays(wait=True)
    assert [p.name for p, _ in app.inbox] == ["fresh.osr"]
    app.frame(0.01)
    _click(app, app.inbox_rect)
    dialog = app.dialogs[-1]
    app.frame(0.01)
    _click(app, _button(dialog, "Add all").rect)
    _settle(app)
    assert app.inbox == [] and len(app.pm.list_profiles()) == 1
    app.check_new_replays(wait=True)                 # added: not offered again
    assert app.inbox == []


def test_a_replay_can_be_removed_from_the_viewer_or_the_search_list(app):
    app.open_path(str(FIXTURES / "replay.osr"))
    _settle(app)
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "Create profile").rect)
    app.frame(0.01)
    name = app.profile["display_name"]
    app.remove_current_replay()
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "Remove").rect)
    assert app.pm.find_profile(name)["replay_count"] == 0
    assert (FIXTURES / "replay.osr").exists()                      # the file stays
    # from the profile's Search tab: Delete on the selected row
    app.open_path(str(FIXTURES / "replay.osr"))
    _settle(app)
    app.show_profile(app.pm.find_profile(name))
    pv = app.screen
    pv._active_tab = SEARCH_TAB
    app.frame(0.01)
    pv._hovered = 0
    _key(app, pygame.K_DELETE)
    assert app.dialogs[-1].title == "Remove this replay?"


def test_two_plays_of_a_map_are_compared_and_one_opens_at_a_moment(app, tmp_path):
    for name in ("a.osr", "b.osr"):
        shutil.copy(FIXTURES / "replay.osr", tmp_path / name)
    app.open_path(str(tmp_path / "a.osr"))
    _settle(app)
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "Create profile").rect)
    app.frame(0.01)
    profile = app.profile
    # a second play of the same map (the same file, saved as another replay)
    rec = dict(profile["replays"][0], replay_md5="other", date="2030-01-01", osr_path=str(tmp_path / "b.osr"))
    app.pm.add_replay(profile, rec)
    app.compare_dialog(profile["replays"])
    _settle(app)
    screen = app.screen
    assert isinstance(screen, CompareScreen) and screen.diffs == []      # identical plays
    app.frame(0.01)
    _click(app, screen.strip.move(0, app.bar_h))                          # the content starts below the bar
    assert isinstance(app.screen, Viewer)


def test_a_crash_is_written_to_the_crash_log(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(main, "CRASH_LOG", tmp_path / "crash.log")
    try:
        raise RuntimeError("drawing failed")
    except RuntimeError:
        main._write_crash_log()
    log = (tmp_path / "crash.log").read_text(encoding="utf-8")
    assert "RuntimeError: drawing failed" in log and "pygame" in log
    assert "crash.log" in capsys.readouterr().err



def test_example_players_are_set_up_once_on_first_launch(app, tmp_path):
    player = tmp_path / "examples" / "some player"
    player.mkdir(parents=True)
    shutil.copy(FIXTURES / "replay.osr", player / "a.osr")
    app._first_launch_examples()
    assert app.jobs and not app.dialogs                    # quietly, in the background
    _settle(app)
    profiles = app.pm.list_profiles()
    assert [p["replay_count"] for p in profiles] == [1]
    assert profiles[0]["display_name"] in store.load_playstyles()
    assert cfg.get("examples_built") == "1"
    app._first_launch_examples()                           # only once
    assert not app.jobs


def test_example_players_wait_for_a_songs_folder(app, tmp_path):
    (tmp_path / "examples" / "p").mkdir(parents=True)
    app.songs_folder = None
    app._first_launch_examples()
    assert not app.jobs and cfg.get("examples_built") == ""



def test_the_check_button_looks_for_replays_and_says_when_there_are_none(app, tmp_path, monkeypatch):
    folder = tmp_path / "Replays"
    folder.mkdir()
    monkeypatch.setattr(app, "watch_folders", lambda: [folder])
    app.frame(0.01)
    assert app.inbox_rect is not None                        # always in the bar
    shutil.copy(FIXTURES / "replay.osr", folder / "old.osr")
    app.check_new_replays(wait=True, manual=True)            # manual, before any checkpoint: every replay
    assert [p.name for p, _ in app.inbox] == ["old.osr"]
    app._handled_inbox()
    app.check_new_replays(wait=True, manual=True)
    assert app.inbox == [] and any(t[0].startswith("No new replays") for t in app.toasts)


def test_beatmap_folders_can_be_stable_lazer_or_both(app, tmp_path):
    lazer = tmp_path / "osu" / "files"
    (lazer / "a" / "ab").mkdir(parents=True)
    app.map_folders_dialog()
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "osu!lazer").rect)
    app.dialogs[-1].field.value = str(app.songs_folder)       # a stable folder where lazer's goes
    _key(app, pygame.K_RETURN)
    assert app.dialogs[-1].title == "That doesn't look right" and app.lazer_folder is None
    app.dialogs.clear()
    app._folder_dialog("lazer", None)
    app.dialogs[-1].field.value = str(lazer)
    _key(app, pygame.K_RETURN)
    assert app.lazer_folder == lazer and cfg.get("lazer_folder") == str(lazer)
    assert app.map_folders == [app.songs_folder, lazer]
    app._folder_dialog("stable", app.songs_folder)
    app.dialogs[-1].field.value = ""                         # empty: don't use it
    _key(app, pygame.K_RETURN)
    assert app.map_folders == [lazer]


def test_a_new_window_surface_is_drawn_on_completely(app, monkeypatch):
    # On Wayland a resize leaves the old surface dead: the window stayed black
    app.frame(0.01)
    new = pygame.Surface((1280, 720), 0, 32)
    monkeypatch.setattr(pygame.display, "get_surface", lambda: new)
    drawn = app.frame(0.01)
    assert app.display is new and new.get_rect() in drawn
    bar = pygame.Rect(0, 0, 1280, app.bar_h)
    assert len({tuple(new.get_at((x, bar.centery))) for x in range(1280)}) > 2   # the top bar is there too


def test_a_place_in_the_profile_opens_in_the_replays_deep_tab(app):
    app.open_path(str(FIXTURES / "replay.osr"))
    _settle(app)
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "Create profile").rect)
    app.frame(0.01)
    app.profile_of_replay()
    rec = {**app.profile["replays"][0], "osu_path": str(FIXTURES / "map.osu")}
    app.screen._open_replay(rec, 30000)
    app.handle_event(pygame.event.Event(pygame.MOUSEMOTION, pos=(0, 0), rel=(0, 0), buttons=(0, 0, 0)))
    _settle(app)
    assert isinstance(app.screen, Viewer) and app.screen._active_tab == DEEP_TAB
    assert app.screen.game_time == pytest.approx(28500.0)


def test_the_deep_analysis_uses_the_other_plays_of_the_map(app, monkeypatch):
    app.open_path(str(FIXTURES / "replay.osr"))
    _settle(app)
    app.frame(0.01)
    _click(app, _button(app.dialogs[-1], "Create profile").rect)
    app.frame(0.01)
    profile = app.pm.find_profile(app.loaded.replay.player_name)
    other = {**profile["replays"][0], "replay_md5": "other"}
    gone = {**other, "replay_md5": "gone", "osr_path": "/nowhere.osr"}
    for rec in (other, gone):
        app.pm.add_replay(profile, rec)
    assert len(app.pm.plays_of_map(profile["aliases"][-1].upper(), other["beatmap_md5"], 10)) == 3
    assert app.pm.plays_of_map("nobody", other["beatmap_md5"], 10) == []
    given = {}
    monkeypatch.setattr(app_shell, "explain", lambda *a: given.update(others=a[-1]) or real(*a))
    real = explain
    assert app.loaded.deep().summary == ("No misses.",)
    assert len(given["others"]) == 1      # not this play itself, nor the one without a file
