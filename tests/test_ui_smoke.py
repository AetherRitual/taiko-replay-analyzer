"""
Headless smoke tests for the replay viewer and profile viewer: every tab renders
with and without stored playstyle data. They check that drawing doesn't crash,
not what it looks like.
"""
import dataclasses
import os
import random
import threading
import time
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
import pytest

import profile as store
import viewer
from analyzer import analyze
from classifier import build_profile
from explain import explain
from pattern_reader import extra_presses, read_patterns
from problems import replay_playstyle, MIN_PEERS
from pattern_stats import (Breakdown, Cell, PatternFinding, PatternStats, ReplayPatterns,
                           build_pattern_stats, replay_patterns)
from profile_viewer import (ProfileViewer, _TABS, SORTS, comfort_extremes, list_rows, mods_summary, nice_step, short_mods,
                            monthly_trend, recent_median, replay_matches, sort_replays,
                            toggle_token)
from viewer import (BG, COL_SPLIT, LINE_COL, HIT_TICK_FADE_S, ISSUES_TAB, SPEEDS, JudgeTimeline, issue_notes, merge_clusters, press_judgements, span_stats, TIMELINE_H, TIMELINE_W, TIMELINE_X, TIMELINE_Y,
                    Viewer, beat_ticks, client_windows, key_presses)
from osu_parser import TimingPoint, hit_windows_for_od, rate_adjusted_od
from osr_parser import KEY_K1, KEY_K2, KEY_M1, KEY_M2, ReplayFrame
from analyzer import HIT_100, HIT_300, NoteResult, ProblemSection
from osu_parser import NOTE_DON, NOTE_KAT, HitObject


@pytest.fixture(scope="module")
def screen():
    pygame.init()
    yield pygame.display.set_mode((1920, 1080))
    pygame.quit()


@pytest.fixture
def stored_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "PLAYSTYLE_DIR", tmp_path)
    return tmp_path


def _profile_dict(fixture_replay):
    return {"display_name": fixture_replay.player_name,
            "aliases": [fixture_replay.player_name], "replays": []}


@pytest.mark.parametrize("with_baseline", [False, True])
def test_replay_viewer_renders(screen, fixture_replay, fixture_beatmap, with_baseline):
    records = read_patterns(fixture_replay, fixture_beatmap)
    baseline = replay_playstyle(records, 1.0, None).profile if with_baseline else None
    playstyle = replay_playstyle(records, fixture_replay.mod_rate, baseline)
    own = build_pattern_stats([(records, 1.0)], baseline.non300_curve) if with_baseline else None
    peers = {f"p{i}": own for i in range(MIN_PEERS)} if with_baseline else {}
    patterns = replay_patterns(records, fixture_replay.mod_rate, playstyle.profile.non300_curve,
                               own, 1 if with_baseline else None, peers)
    v = Viewer(fixture_replay, fixture_beatmap, analyze(fixture_replay, fixture_beatmap),
               existing_screen=screen, playstyle=playstyle, patterns=patterns)
    for tab in range(len(v._TAB_LABELS)):
        v._active_tab = tab
        v.game_time = 30000.0
        v._render()


@pytest.mark.parametrize("with_stored", [False, True])
def test_profile_viewer_renders(screen, stored_dir, fixture_replay, fixture_beatmap, with_stored):
    if with_stored:
        recs = read_patterns(fixture_replay, fixture_beatmap)
        store.save_playstyle(fixture_replay.player_name, [(recs, 1.0, "a")])
        for i in range(3):   # peers, so the comparison sections draw too
            store.save_playstyle(f"peer{i}", [(recs, 1.0 + i * 0.25, f"p{i}")])
    pv = ProfileViewer(_profile_dict(fixture_replay), None, screen)
    for tab in range(len(_TABS)):
        pv._active_tab = tab
        pv._draw(screen)


def test_viewers_follow_window_size(screen, stored_dir, fixture_replay, fixture_beatmap):
    """A resize is picked up from the surface size, whatever event the driver sent."""
    v = Viewer(fixture_replay, fixture_beatmap, analyze(fixture_replay, fixture_beatmap),
               existing_screen=screen)
    pv = ProfileViewer(_profile_dict(fixture_replay), None, screen)
    try:
        screen = pygame.display.set_mode((1258, 1379))
        v.screen = pv.screen = screen
        v._sync_size()
        pv._sync_size()
        assert (v.W, v.H) == (1258, 1379)
        assert (pv.vx(1920), pv.vy(1080)) == (1258, 1379)
        v._render()
        pv._draw(screen)
    finally:
        pygame.display.set_mode((1920, 1080))


def test_pattern_tab_renders_every_row_kind(screen, fixture_replay, fixture_beatmap):
    flagged = Cell(100, 12, 3.0)
    stats = PatternStats({(Breakdown.COLOUR, "KKDKD"): flagged, (Breakdown.POSITION, "8+"): flagged},
                         {"KKDKD": {"R-L-R-L": Cell(70, 10, 2.0), "L-R-L-R": Cell(30, 2, 1.0)}})
    findings = [PatternFinding(Breakdown.COLOUR, "KKDKD", flagged, 1.1),
                PatternFinding(Breakdown.POSITION, "8+", flagged, None)]
    known = [(findings[0], flagged), (PatternFinding(Breakdown.CHANGE, "slower", flagged, 2.0), None)]
    v = Viewer(fixture_replay, fixture_beatmap, analyze(fixture_replay, fixture_beatmap),
               existing_screen=screen, patterns=ReplayPatterns(stats, findings, known, 20))
    v._active_tab = 1
    v._render()


def _viewer(screen, fixture_replay, fixture_beatmap, **kw):
    return Viewer(fixture_replay, fixture_beatmap, analyze(fixture_replay, fixture_beatmap),
                  existing_screen=screen, **kw)


def _press(v, key):
    return v._key(pygame.event.Event(pygame.KEYDOWN, key=key, mod=0))


def test_profile_button_opens_profile(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap, profile=_profile_dict(fixture_replay))
    v._render()
    assert v._btn_profile is not None
    assert v._mouse_down(v._btn_profile.center) is False   # stops the viewer...
    assert v._open_profile                                  # ...to show the profile


def test_no_profile_button_without_a_profile(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    v._render()
    assert v._btn_profile is None


@pytest.mark.parametrize("from_profile, esc_opens_profile", [(True, True), (False, False)])
def test_esc_goes_back_to_profile_only_when_opened_from_it(
        screen, fixture_replay, fixture_beatmap, from_profile, esc_opens_profile):
    v = _viewer(screen, fixture_replay, fixture_beatmap,
                profile=_profile_dict(fixture_replay), esc_to_profile=from_profile)
    assert _press(v, pygame.K_ESCAPE) is False
    assert v._open_profile == esc_opens_profile


def test_q_always_quits(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap,
                profile=_profile_dict(fixture_replay), esc_to_profile=True)
    assert _press(v, pygame.K_q) is False
    assert not v._open_profile


def _scan_state(v, t):
    """The original linear-scan seek: (frame cursor, keys, flash index) at time t."""
    cursor, keys = 0, 0
    for i, f in enumerate(v.replay.frames):
        if f.t > t:
            break
        cursor, keys = i + 1, f.keys
    flash = 0
    for i, r in enumerate(v.analysis.note_results):
        if r.note.kind in (NOTE_DON, NOTE_KAT):
            if (r.note.time if r.is_miss else r.hit_time) > t:
                break
        flash = i + 1
    return cursor, keys, flash


def test_seek_matches_a_linear_scan(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    for t in [-2000, 0, 1234.5, 30000, 61000.7, 120000, 10**7]:
        v._jump_to(t)
        assert (v._frame_cursor, v.current_keys, v._flash_idx) == _scan_state(v, t), t


def test_wheel_glides_forward_and_settles(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    v._seek(30000.0)
    v._wheel(-2)                      # two notches down
    target = v._wheel_target
    assert target > 30000
    v._advance(1 / 60)
    assert 30000 < v.game_time < target   # gliding, not jumping
    for _ in range(120):
        v._advance(1 / 60)
    assert v._wheel_target is None and v.game_time == target


def test_hit_notes_play_their_colour_hitsound(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    played = []
    v._hitsounds.play = played.append
    hits = [r for r in v.analysis.note_results if r.note.kind in (NOTE_DON, NOTE_KAT) and not r.is_miss]
    v._seek(hits[0].hit_time - 100.0)
    v.playing = True
    v._start_audio()
    end = time.perf_counter() + 1.5           # real time: the hitsound thread runs on the song clock
    while time.perf_counter() < end:
        v._advance(0.004)
        time.sleep(0.004)
    v._stop_audio()
    assert len(played) >= 3
    assert played == [r.note.kind for r in hits][:len(played)]


def test_volume_sliders_are_independent_and_kept_for_next_time(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    v._render()   # Data tab draws the sliders
    set_to = []
    v._hitsounds.set_volume = set_to.append
    hits = v._vol_rects["hits"]
    assert v._mouse_down((hits.right - v.vs(9), hits.centery))   # drag hits to the right end
    assert v._vol_dragging == "hits"
    assert v._volumes == {"music": 0.5, "hits": 1.0}
    assert set_to[-1] == 1.0
    v.handle_event(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=hits.center))
    _press(v, pygame.K_RIGHTBRACKET)                             # scroll speed 1.5 → 1.75
    again = _viewer(screen, fixture_replay, fixture_beatmap)
    assert again._volumes == {"music": 0.5, "hits": 1.0} and again._scroll_speed == 1.75


def test_cached_graphs_look_the_same_as_drawing_them(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    v._jump_to(30000.0)
    v._render()
    cached = screen.copy()
    screen.fill(BG)
    v._draw_gameplay(screen)
    v._draw_tabs(screen)
    for draw in (v._draw_hit_error_bar, v._draw_local_ur_graph, v._draw_combo_graph,
                 v._draw_timeline, v._draw_hit_ticks, v._draw_timeline_cursor, v._draw_controls,
                 v._draw_stats_panel):
        draw(screen)
    pygame.draw.line(screen, LINE_COL, (v.vx(COL_SPLIT), 0), (v.vx(COL_SPLIT), v.H))
    assert pygame.image.tobytes(cached, "RGB") == pygame.image.tobytes(screen, "RGB")


def test_redrawing_only_what_changed_looks_like_redrawing_everything(screen, fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    v = _viewer(screen, fixture_replay, fixture_beatmap,
                playstyle=replay_playstyle(records, fixture_replay.mod_rate, None))
    v._issues = [ProblemSection(30000 + i * 5000, 31000 + i * 5000, "miss_cluster", "2 misses in 1.0s", 0.4)
                 for i in range(30)]
    v.deep.data = explain(records, fixture_replay.mod_rate)
    rng = random.Random(1)
    v._seek(29000.0)
    v.playing = True
    v._audio_ms = lambda: -1.0   # the clock runs on the frame times
    steps = [lambda: setattr(v, "_active_tab", rng.randrange(5)), lambda: v._seek(rng.uniform(0, 90000)),
             lambda: v._wheel(rng.choice((-2, 1))), lambda: _press(v, pygame.K_l), lambda: _press(v, pygame.K_DOWN),
             lambda: _press(v, pygame.K_PERIOD), lambda: _press(v, pygame.K_LEFTBRACKET),
             lambda: setattr(v, "playing", not v.playing), lambda: setattr(v, "problem_scroll", rng.randrange(9)),
             lambda: v._volumes.update(hits=rng.random())]
    redrawn = 0
    for i in range(250):
        if i % 5 == 0:
            rng.choice(steps)()
        v.frame(0.016)
        redrawn += sum(r.w * r.h for r in v.dirty)
        shown = pygame.image.tobytes(screen, "RGB")
        v.invalidate()
        v._draw_all()
        assert shown == pygame.image.tobytes(screen, "RGB"), f"step {i}, tab {v._active_tab}"
    assert redrawn < 250 * screen.get_width() * screen.get_height() * 0.5


def test_deep_tab(screen, fixture_replay, fixture_beatmap):
    # The fixture has no misses: leave out every 100th press
    fixture_replay = dataclasses.replace(
        fixture_replay, hit_events=[e for i, e in enumerate(fixture_replay.hit_events) if i % 100 != 50])
    records = read_patterns(fixture_replay, fixture_beatmap)
    data = explain(records, fixture_replay.mod_rate, extra_presses(fixture_replay, fixture_beatmap))
    assert data.moments
    v = _viewer(screen, fixture_replay, fixture_beatmap, deep=lambda: data)
    _press(v, pygame.K_d)
    while v.deep.data is None:
        v.frame(0.0)
    made = []
    v.on_practice_diff = made.append
    for i in range(2 + len(data.moments)):          # summary, hands, every moment
        v.deep.select(i)
        v.frame(0.0)
    _press(v, pygame.K_UP)
    v.deep.select(2)
    v.frame(0.0)
    v._mouse_down(v.deep.buttons["practice"].center)
    assert made == [data.moments[0]]
    v._mouse_down(v.deep.buttons["loop"].center)
    assert v.playing and v._loop == (max(0.0, data.moments[0].start_ms - 1500.0), data.moments[0].end_ms + 1000.0)
    v._mouse_down(v.deep.row_rects[0][0].center)
    assert v.deep.moment() is None or v.deep.scroll
    v.close()                                       # it was playing: pygame mustn't quit under it


def test_open_deep_at_waits_for_the_analysis(screen, fixture_replay, fixture_beatmap):
    missed = dataclasses.replace(
        fixture_replay, hit_events=[e for i, e in enumerate(fixture_replay.hit_events) if i % 100 != 50])
    data = explain(read_patterns(missed, fixture_beatmap), missed.mod_rate)
    v = _viewer(screen, missed, fixture_beatmap)
    last = max(data.moments, key=lambda m: m.start_ms)
    v.open_deep_at(last.start_ms + 5)
    v.frame(0.0)                                    # not there yet
    v._deep_result.append(data)
    v.frame(0.0)
    assert v.deep.moment() is last
    assert v.game_time == pytest.approx(last.start_ms + 5 - 1500.0)


def test_profile_deep_tab(screen, fixture_replay, fixture_beatmap):
    missed = dataclasses.replace(
        fixture_replay, hit_events=[e for i, e in enumerate(fixture_replay.hit_events) if i % 100 != 50])
    run = read_patterns(missed, fixture_beatmap), 1.0, extra_presses(missed, fixture_beatmap)
    md5s = [f"r{i}" for i in range(24)]
    dates = {m: f"202{4 + i // 12}-03-{1 + i % 12:02d}" for i, m in enumerate(md5s)}
    store.save_playstyle_from(fixture_replay.player_name, [(m, lambda: run) for m in md5s], dates=dates,
                              maps={m: "map" for m in md5s})
    for peer in range(3):
        store.save_playstyle(f"peer{peer}", [(*run[:2], f"p{peer}", run[2])])
    replays = [{**_rec(m, "Alpha [Oni]", "", dates[m]), "osr_path": __file__, "osu_path": __file__} for m in md5s]
    pv = ProfileViewer({**_profile_dict(fixture_replay), "replays": replays}, None, screen)
    pv._active_tab = _TABS.index("Deep")
    pv.frame(0.0)
    place, rec = pv._deep.places[0]
    assert rec["replay_md5"] == "r23" and (place.missed, place.plays) == (10, 10)
    pv._handle_key(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_DOWN, mod=0))
    pv._handle_key(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_DOWN, mod=0))
    assert pv._deep.selected == 1
    pv._handle_click(pv._deep.row_rects[0][0].center, 1)
    assert pv._result is rec and pv._result_at == place.start_ms and not pv._running
    # a player whose data is from before the tab, and one without data
    pv._stored = dataclasses.replace(pv._stored, mistakes=None)
    pv.on_rebuild = lambda: None
    pv.frame(0.0)
    assert pv._rebuild_rect is not None
    pv._stored = None
    pv.frame(0.0)


def test_pattern_tab_goes_to_what_went_wrong(screen, fixture_replay, fixture_beatmap):
    missed = dataclasses.replace(
        fixture_replay, hit_events=[e for i, e in enumerate(fixture_replay.hit_events) if i % 20 != 10])
    records = read_patterns(missed, fixture_beatmap)
    profile = build_profile([(records, missed.mod_rate)])
    own = build_pattern_stats([(records, missed.mod_rate)], profile.non300_curve)
    v = Viewer(missed, fixture_beatmap, analyze(missed, fixture_beatmap), existing_screen=screen,
               patterns=replay_patterns(records, missed.mod_rate, profile.non300_curve, own, {}, 20))
    v._active_tab = 1
    tab = v.pattern_tab
    for kind, _ in tab.KINDS:
        for snap in (None, *tab.snaps):
            tab.snap, tab.kind = snap, kind
            tab._fill()
            v.frame(0.0)
            assert len(tab.table.rects) == min(len(tab.rows), tab.table.fits)
    tab.snap, tab.kind = None, "patterns"
    tab._fill()
    v.frame(0.0)
    recs = tab.data.records
    assert tab.spots and all(recs[i].hit_quality != "300" for i in tab.spots)
    v._mouse_down(tab.buttons["jump"].center)
    assert tab.spot == 0
    v._mouse_down(tab.table.rects[0][0].center)      # the chosen row again: the next one
    assert tab.spot == 1 % len(tab.spots)
    first = tab.selected
    _press(v, pygame.K_DOWN)
    assert tab.selected != first and tab.spot == -1
    v.frame(0.0)
    v._mouse_down(tab.side_rects[0][0].center)
    assert tab.selected == (tab.side_rects[0][1].breakdown, tab.side_rects[0][1].key)
    v.close()


def test_pattern_tab_without_data_ignores_keys(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    v._active_tab = 1
    for key in (pygame.K_DOWN, pygame.K_RETURN):
        _press(v, key)
        v.frame(0.0)


def test_profile_patterns_tab(screen, fixture_replay, fixture_beatmap):
    missed = dataclasses.replace(
        fixture_replay, hit_events=[e for i, e in enumerate(fixture_replay.hit_events) if i % 20 != 10])
    run = read_patterns(missed, fixture_beatmap), 1.0, extra_presses(missed, fixture_beatmap)
    md5s = [f"r{i}" for i in range(24)]
    store.save_playstyle_from(fixture_replay.player_name, [(m, lambda: run) for m in md5s],
                              dates={m: f"202{4 + i // 12}-03-01" for i, m in enumerate(md5s)}, maps={m: "map" for m in md5s})
    pv = ProfileViewer(_profile_dict(fixture_replay), None, screen)
    pv._active_tab = _TABS.index("Patterns")
    tab = pv._patterns
    for size in (screen.get_size(), (700, 500)):
        pv.screen = pygame.Surface(size)
        pv.frame(0.0)
        for rect, (name, value) in list(tab.chip_rects):
            pv._handle_click(rect.center, 1)
            assert getattr(tab, name) == value
            pv.frame(0.0)
    pv.screen = screen
    tab.kind, tab.snap = "patterns", None
    tab._fill()
    pv.frame(0.0)
    pv._handle_click(tab.table.rects[1][0].center, 1)
    assert tab.selected == (tab.rows[1].breakdown, tab.rows[1].key)
    pv._handle_key(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_DOWN, mod=0))
    assert tab.selected == (tab.rows[2].breakdown, tab.rows[2].key)
    # stored before snappings were counted: asks for a rebuild
    old = dataclasses.replace(pv._stored, patterns=PatternStats(
        {k: c for k, c in pv._stored.patterns.cells.items() if k[0] == Breakdown.COLOUR}, {}))
    tab.load(old, {})
    pv.frame(0.0)
    assert tab.stats is None


def test_deep_tab_says_when_it_failed(screen, fixture_replay, fixture_beatmap, capsys):
    v = _viewer(screen, fixture_replay, fixture_beatmap, deep=lambda: 1 / 0)
    for _ in range(200):
        if "failed" in v.deep.message:
            break
        time.sleep(0.01)
    assert "failed" in v.deep.message
    v._active_tab = 4
    v.frame(0.0)


def test_nothing_is_redrawn_while_paused(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    for tab in range(5):
        v._active_tab = tab
        v.frame(0.01)
        assert v.dirty
        v.frame(0.01)   # what's under the mouse is known now
        v.frame(0.01)
        assert v.dirty == []


def test_profile_pages_say_when_a_mouse_move_changes_them(screen, fixture_replay):
    base = _profile_dict(fixture_replay)
    replays = [{**_rec(str(i), f"Map {i % 12}", "DT", f"2026-{1 + i % 9:02d}-11"), "accuracy": 90.0 + i % 10, "ur": 100.0,
                "osr_path": __file__, "osu_path": __file__,
                "bpm_acc": [{"bpm": 150 + 10 * (i % 9), "acc": 95.0, "total": 100, "n300": 90, "n100": 8, "nmiss": 2}]}
               for i in range(60)]
    pv = ProfileViewer({**base, "replays": replays}, None, screen)
    rng = random.Random(3)
    w, h = screen.get_size()
    for tab in range(len(_TABS)):
        pv._active_tab = tab
        pv.frame(0)
        changes = 0
        for _ in range(150):
            before = pygame.image.tobytes(screen, "RGB")
            pv.handle_event(pygame.event.Event(pygame.MOUSEMOTION, pos=(rng.randrange(w), rng.randrange(h)),
                                               rel=(0, 0), buttons=(0, 0, 0)))
            said = pv.hover_changed
            pv.frame(0)
            changes += said
            assert said or before == pygame.image.tobytes(screen, "RGB"), f"tab {tab}"
        assert changes < 150
        assert changes > 0 or _TABS[tab] not in ("Overview", "Search")


def test_the_song_joins_once_it_is_decoded(screen, fixture_replay, fixture_beatmap, monkeypatch, tmp_path):
    song = tmp_path / "song.mp3"
    song.write_bytes(b"x")
    go = threading.Event()

    class Song(viewer.SilentSong):
        def __init__(self, path):
            go.wait(5)
            super().__init__(60000)

    monkeypatch.setattr(viewer, "SongPlayer", Song)
    v = _viewer(screen, fixture_replay, dataclasses.replace(fixture_beatmap, folder=tmp_path, audio_file=song.name))
    v.frame(0.01)
    assert not v.audio_loaded and not v.music_missing
    go.set()
    v._song_loader.join(5)
    v.frame(0.01)
    assert v.audio_loaded and not v.music_missing
    v.close()


def test_graph_cache_is_opaque(screen, fixture_replay, fixture_beatmap):
    # On Wayland the display format has alpha; the cache must not inherit it
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    v._render()
    for _, img in v._graphs_cache[1]:
        assert img.get_masks()[3] == 0 and not img.get_flags() & pygame.SRCALPHA



def _ticks_drawn(v, t):
    """Alpha of every hit error tick drawn at game time t."""
    alphas = []
    real_box = pygame.gfxdraw.box
    pygame.gfxdraw.box = lambda surf, rect, col: alphas.append(col[3])
    try:
        v.game_time = t
        v._draw_hit_ticks(pygame.Surface((10, 10)))
    finally:
        pygame.gfxdraw.box = real_box
    return alphas


def test_hit_ticks_appear_when_judged_and_fade_out(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    v._mark_times, v._marks = [10000.0], [(5.0, HIT_300)]   # one hit, judged at 10 s
    life = HIT_TICK_FADE_S * 1000
    assert _ticks_drawn(v, 9999.0) == []                       # not yet
    assert _ticks_drawn(v, 10000.0) == [255]                   # appears at full strength
    assert _ticks_drawn(v, 10000.0 + life / 2) == [127]        # halfway faded
    assert _ticks_drawn(v, 10000.0 + life + 1) == []           # gone
    v.speed_idx = SPEEDS.index(2.0)                            # the fade is in real time:
    assert _ticks_drawn(v, 10000.0 + life * 1.5) == [63]       # at 2× it lasts 2× the song time


def _frame(t, keys):
    return ReplayFrame(t, 0.0, 0.0, keys)


def test_key_presses_from_held_key_frames():
    frames = [_frame(0, 0), _frame(10, KEY_M1), _frame(26, KEY_M1 | KEY_K2), _frame(42, KEY_K2),
              _frame(58, 0), _frame(74, KEY_M2), _frame(90, 0), _frame(100, KEY_K1)]
    p = key_presses(frames)
    assert p[KEY_M1] == [(10, 42)]       # down at 10, first frame without it at 42
    assert p[KEY_K2] == [(26, 58)]       # overlapping presses on another key are separate
    assert p[KEY_M2] == [(74, 90)]
    assert p[KEY_K1] == [(100, 100)]     # still held at the end: released at the last frame


def test_key_overlay_matches_the_replay(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    total = sum(len(p) for p in v._presses.values())
    events = sum(bin(e.new_keys & 0xF).count("1") for e in fixture_replay.hit_events)
    assert total == events               # every key press in the replay, once
    v._active_tab = 2
    v._jump_to(30000.0)
    v._render()


@pytest.mark.parametrize("tab", [0, 1, 2])
def test_timeline_is_at_the_bottom_on_every_tab(screen, fixture_replay, fixture_beatmap, tab):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    v._active_tab = tab
    v._render()
    shift = v._timeline_shift()
    assert shift > 0
    assert v.H - v.vs(80) <= v._btn_play.bottom <= v.H   # controls at the bottom, still on screen
    # clicking the middle of the moved timeline seeks to the middle of the song
    mid = (v.vx(TIMELINE_X) + v.vx(TIMELINE_W) // 2, v.vy(TIMELINE_Y) + shift + v.vs(TIMELINE_H) // 2)
    v._mouse_down(mid)
    assert v.game_time == pytest.approx(v.song_end_ms / 2, rel=0.01)


def test_data_graphs_fill_the_tab_down_to_the_timeline(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    rects = v._graph_rects()
    assert all(a[1] + a[3] < b[1] for a, b in zip(rects, rects[1:]))     # no overlap
    last = rects[-1]
    assert v._timeline_top() - v.vs(40) < last[1] + last[3] < v._timeline_top()


def _tp(t, bpm, meter=4, red=True):
    return TimingPoint(t, 60000 / bpm if red else -100.0, meter, red)


def test_beat_ticks_positions_and_spacing():
    ticks = beat_ticks([_tp(0, 120)], 0, 2001)            # 500ms beats, 125ms quarters
    assert [t for t, _ in ticks][:5] == [0, 125, 250, 375, 500]
    pos = dict(ticks)
    assert (pos[0], pos[125], pos[250], pos[375], pos[500]) == (0, 1, 2, 3, 0)   # on the beat = 0


def test_beat_ticks_restart_at_a_bpm_change_and_ignore_sv_points():
    tps = [_tp(0, 120), _tp(300, 100, red=False), _tp(1000, 150, meter=3)]
    ticks = dict(beat_ticks(tps, 900, 1500))
    assert 875 not in ticks and 1000 in ticks              # within range only; new section at 1000
    assert (ticks[1000], ticks[1100], ticks[1400]) == (0, 1, 0)   # counted from the new point
    assert all(abs((t - 1000) % 100) < 1e-6 for t in ticks if t >= 1000)   # 400ms beats at 150 BPM


def test_no_beat_ticks_without_timing():
    assert beat_ticks([], 0, 10000) == []


class _Rep:
    def __init__(self, mods, rate):
        self.mods, self.mod_rate = mods, rate


class _Od:
    def __init__(self, od):
        self.od = od

    def hit_windows(self, mods=0):
        return hit_windows_for_od(self.od)


def test_client_windows_match_the_osu_difficulty_tables():
    # values from "osu! - Difficulty Value Tables - OD osu!taiko"
    assert client_windows(_Od(7), _Rep(0, 1.0)) == (28.5, 67.5)       # what the client shows at OD 7
    assert client_windows(_Od(0), _Rep(0, 1.0)) == (49.5, 119.5)
    assert client_windows(_Od(0), _Rep(0, 1.5)) == (33.33, 80.0)       # DT: real ms, no half ms
    assert client_windows(_Od(0), _Rep(0, 0.75)) == (66.67, 160.0)     # HT


def test_rate_adjusted_od():
    assert rate_adjusted_od(7.2, 1.5) == pytest.approx(10.356, abs=0.001)   # 7.2 + DT ≈ 10.36
    assert rate_adjusted_od(7.2, 0.75) == pytest.approx(4.044, abs=0.001)   # HT
    assert rate_adjusted_od(5.0, 1.0) == pytest.approx(5.0)
    # the equivalent OD's 300 window equals the play's real-time window
    od = rate_adjusted_od(8.0, 1.5)
    assert 50 - 3 * od == pytest.approx((50 - 3 * 8.0) / 1.5)


@pytest.mark.parametrize("rate, mods", [(1.0, 0), (1.5, 64)])
def test_hit_error_ticks_fall_in_their_zones(screen, fixture_replay, fixture_beatmap, rate, mods):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    v.replay = _Rep(mods, rate)                  # the bar only reads mods and rate
    gx, gy, gw, gh, off_to_x = v._hit_error_geometry()
    great, good = client_windows(v.beatmap, v.replay)
    centre = off_to_x(0)
    grt_px = off_to_x(great * rate) - centre      # zone half-widths in px
    good_px = off_to_x(good * rate) - centre
    for r in v.analysis.note_results:
        if r.result == HIT_300:
            assert abs(off_to_x(r.offset) - centre) <= grt_px
        elif r.result == HIT_100:
            assert grt_px - 1 <= abs(off_to_x(r.offset) - centre) <= good_px


def test_replay_matches_every_word_in_title_mods_or_date():
    rec = {"beatmap_title": "Camellia - Blackmagik Blazing [Astral Sorcery]", "mods": "DT", "date": "2026-01-17"}
    assert replay_matches(rec, "")
    assert replay_matches(rec, "camellia dt")
    assert replay_matches(rec, "BLAZING 2026-01")
    assert not replay_matches(rec, "camellia hr")


def test_search_filters_numbers_fc_mods_and_style():
    rec = {"beatmap_title": "Tano*C - HD Song [Oni]", "mods": "HD+DT+NC", "date": "2026-01-17",
           "accuracy": 99.2, "ur": 95.0, "nmiss": 0, "max_combo": 1500}
    assert replay_matches(rec, "acc>99 ur<100 fc")
    assert replay_matches(rec, "acc>=99.2") and replay_matches(rec, "acc<=99.2")
    assert not replay_matches(rec, "acc>99.5") and not replay_matches(rec, "combo<1000")
    assert replay_matches(rec, "dt") and replay_matches(rec, "nc") and not replay_matches(rec, "hr")
    assert replay_matches({**rec, "mods": "HD+NC"}, "dt")             # NC is DT
    nomod = {**rec, "mods": ""}
    assert replay_matches(nomod, "nm") and not replay_matches(nomod, "hd")   # "HD" in the title isn't the mod
    assert not replay_matches({**rec, "nmiss": 2}, "fc") and replay_matches({**rec, "nmiss": 2}, "miss>1")
    assert replay_matches(rec, "off", off=True) and not replay_matches(rec, "off")
    assert replay_matches(rec, "roll", style="Roll") and not replay_matches(rec, "roll", style="Semi-alt")
    assert replay_matches(rec, "acc>") and replay_matches(rec, "ur<abc")   # unfinished filters: ignored


def test_toggle_token_adds_or_removes_a_word():
    assert toggle_token("camellia", "dt") == "camellia dt"
    assert toggle_token("camellia DT acc>99", "dt") == "camellia acc>99"
    assert toggle_token("", "fc") == "fc"


def test_sort_by_accuracy_ur_and_misses_and_reverse():
    recs = [{"replay_md5": m, "date": d, "accuracy": a, "ur": u, "nmiss": ms}
            for m, d, a, u, ms in (("a", "1", 98.0, 90.0, 2), ("b", "2", 99.5, 0.0, 0), ("c", "3", 97.0, 80.0, 1))]
    order = lambda sort, rev=False: [r["replay_md5"] for r in sort_replays(recs, sort, {}, rev)]
    assert order("Accuracy") == ["b", "a", "c"]
    assert order("UR") == ["c", "a", "b"]                 # lowest first; no UR last
    assert order("Misses") == ["b", "c", "a"]             # fewest first; 0 misses is a value
    assert order("Date", rev=True) == ["a", "b", "c"]
    assert order("UR", rev=True) == ["a", "c", "b"]        # reversed, still no UR last


def _key(v, key, mod=0):
    v._handle_key(pygame.event.Event(pygame.KEYDOWN, key=key, mod=mod))


def test_profile_search_tab_holds_the_replay_list(screen, stored_dir, fixture_replay):
    fixtures = Path(__file__).parent / "fixtures"
    osr, osu = str(fixtures / "replay.osr"), str(fixtures / "map.osu")
    replays = [{"beatmap_title": t, "mods": m, "date": d, "osr_path": osr, "osu_path": osu,
                "replay_md5": t} for t, m, d in (("Alpha - Song [Oni]", "DT", "2026-01-01"),
                                                  ("Beta - Tune [Inner Oni]", "HR", "2026-02-01"),
                                                  ("Alpha - Other [Oni]", "", "2026-03-01"))]
    profile = {**_profile_dict(fixture_replay), "replays": replays}
    pv = ProfileViewer(profile, None, screen)
    rebuilds = []
    pv.on_rebuild = lambda: rebuilds.append(1)
    pv._draw(screen)                           # Overview: no replay list, nothing to hover
    pv._handle_mouse_move((screen.get_width() - 50, 300))
    assert pv._hovered == -1
    _key(pv, pygame.K_SLASH)                   # "/" opens the Search tab, box focused
    assert _TABS[pv._active_tab] == "Search" and pv._search_active
    pv._draw(screen)                           # empty search: every replay is listed
    assert len(pv._shown) == 3 and pv._list_area is not None
    pv._type("/")                              # the "/" that opened the search isn't typed
    for ch in "alpha":
        pv._type(ch)
    assert pv._search == "alpha" and [r["mods"] for r in pv._shown] == ["", "DT"]   # newest first
    _key(pv, pygame.K_b)                       # a letter key while typing isn't a shortcut
    assert rebuilds == []
    pv._draw(screen)
    _key(pv, pygame.K_RETURN)                  # Enter opens the top result
    assert pv._result is pv._shown[0]
    _key(pv, pygame.K_ESCAPE)                  # Esc clears…
    assert pv._search == "" and len(pv._shown) == 3 and pv._search_active
    _key(pv, pygame.K_ESCAPE)                  # …then leaves the box
    assert not pv._search_active


def _rec(md5, title, mods, date):
    return {"replay_md5": md5, "beatmap_md5": title, "beatmap_title": title, "mods": mods, "date": date}


def test_sort_replays_by_playstyle_or_mods_keeps_newest_first_inside():
    recs = [_rec("a", "A", "NM", "2026-01-01"), _rec("b", "A", "HD+DT", "2026-02-01"),
            _rec("c", "B", "DT", "2026-03-01"), _rec("d", "B", "NM", "2026-04-01")]
    styles = {"a": "Semi-alt", "b": "Roll", "c": "Semi-alt"}
    assert [r["replay_md5"] for r in sort_replays(recs, "Date", styles)] == ["d", "c", "b", "a"]
    assert [r["replay_md5"] for r in sort_replays(recs, "Playstyle", styles)] == ["b", "c", "a", "d"]
    assert [r["replay_md5"] for r in sort_replays(recs, "Mods", styles)] == ["d", "a", "c", "b"]


def test_list_rows_group_maps_played_more_than_once():
    recs = [_rec("a", "A", "", "3"), _rec("b", "B", "", "2"), _rec("c", "A", "", "1")]
    rows = list_rows(recs, set())
    assert [(r.key, len(r.replays)) if r.rec is None else r.rec["replay_md5"] for r in rows] \
        == [("A", 2), "b"]                     # map A in the place of its first replay; B ungrouped
    rows = list_rows(recs, {"A"})
    assert [(r.rec or {}).get("replay_md5") for r in rows] == [None, "a", "c", "b"]
    assert [r.nested for r in rows] == [False, True, True, False]


def test_profile_map_groups_open_and_close_and_sort_cycles(screen, stored_dir, fixture_replay):
    fixtures = Path(__file__).parent / "fixtures"
    osr, osu = str(fixtures / "replay.osr"), str(fixtures / "map.osu")
    replays = [{**_rec(md5, t, m, d), "osr_path": osr, "osu_path": osu}
               for md5, t, m, d in (("a", "Alpha [Oni]", "DT", "2026-01-01"),
                                    ("b", "Beta [Oni]", "NM", "2026-02-01"),
                                    ("c", "Alpha [Oni]", "NM", "2026-03-01"))]
    pv = ProfileViewer({**_profile_dict(fixture_replay), "replays": replays}, None, screen)
    assert [r.key for r in pv._rows] == ["Alpha [Oni]", ""]
    pv._hovered = 0
    _key(pv, pygame.K_RETURN)                  # Enter on a map header opens the group…
    assert [(r.rec or {}).get("replay_md5") for r in pv._rows] == [None, "c", "a", "b"]
    for sort in SORTS:
        assert SORTS[pv._sort] == sort
        pv._draw(screen)
        _key(pv, pygame.K_s)
    assert pv._sort == 0 and pv._result is None and pv._hovered == -1   # sorting resets hover
    pv._hovered = 0
    _key(pv, pygame.K_RETURN)                  # …and closes it again
    assert len(pv._rows) == 2
    pv._hovered = 1
    _key(pv, pygame.K_RETURN)                  # Enter on a replay row opens the replay
    assert pv._result["replay_md5"] == "b"


def test_gimmick_timing_has_no_grid_and_does_not_hang():
    gimmick = TimingPoint(1000, 1.14515e-319, 4, True)       # infinite BPM, as in Misfortune_Star
    ticks = beat_ticks([_tp(0, 120), gimmick, _tp(1200, 120)], 0, 2000)
    assert ticks and all(not 1000 <= t < 1200 for t, _ in ticks)   # nothing in the gimmick section


def test_monthly_trend_takes_medians_and_skips_missing_values():
    reps = [{"date": "2024-01-03", "accuracy": 98.0}, {"date": "2024-01-20", "accuracy": 96.0},
            {"date": "2024-01-25", "accuracy": 99.0}, {"date": "2024-03-01", "accuracy": 99.0},
            {"date": "2024-03-02", "accuracy": None}, {"date": "", "accuracy": 90.0},
            {"date": "2024-02-01", "ur": 0.0, "accuracy": 97.0}]
    assert monthly_trend(reps, "accuracy", min_replays=1) == [
        ("2024-01", 98.0, 3), ("2024-02", 97.0, 1), ("2024-03", 99.0, 1)]
    assert monthly_trend(reps, "accuracy", min_replays=2) == [("2024-01", 98.0, 3)]
    assert monthly_trend(reps, "ur", min_replays=1) == []          # UR 0 means not measured


def test_recent_median_uses_the_newest_replays():
    reps = [{"date": f"2024-01-{d:02d}", "ur": float(d)} for d in range(1, 11)] + [{"date": "2024-02-01", "ur": 0}]
    assert recent_median(reps, "ur", 3) == 9.0
    assert recent_median([], "ur", 3) is None


def test_comfort_extremes_ignore_small_samples():
    data = [{"bpm": 100 + i * 10, "comfort": c, "total": t}
            for i, (c, t) in enumerate([(99, 5000), (95, 5000), (80, 10), (90, 5000), (99.5, 20)])]
    best, worst = comfort_extremes(data, n=2, min_total=1000)
    assert [d["bpm"] for d in best] == [100, 110]
    assert [d["bpm"] for d in worst] == [130]      # 110 is already among the best


def test_mods_summary_counts_and_median_accuracy():
    reps = [{"mods": "", "accuracy": 98.0}, {"mods": "HD", "accuracy": 97.0}, {"mods": "", "accuracy": 96.0},
            {"mods": "HD", "accuracy": 99.0}, {"mods": "HD", "accuracy": 95.0}]
    assert mods_summary(reps) == [("HD", 3, 97.0), ("NM", 2, 97.0)]


def test_nice_step_rounds_up_to_1_2_25_5():
    assert [nice_step(v) for v in (0.7, 1.3, 2.2, 3.1, 7, 0.042)] == [1, 2, 2.5, 5, 10, 0.05]


def test_short_mods():
    assert [short_mods(m) for m in ("", "HD+DT+NC", "SD+PF+HR", "HD")] == ["NM", "HDNC", "PFHR", "HD"]


def test_search_chips_headings_and_keyboard_selection(screen, stored_dir, fixture_replay):
    fixtures = Path(__file__).parent / "fixtures"
    osr, osu = str(fixtures / "replay.osr"), str(fixtures / "map.osu")
    replays = [{**_rec(md5, t, m, d), "accuracy": a, "ur": 100.0, "osr_path": osr, "osu_path": osu}
               for md5, t, m, d, a in (("a", "Alpha [Oni]", "HD+DT", "2026-01-01", 97.0),
                                       ("b", "Beta [Oni]", "", "2026-02-01", 99.0),
                                       ("c", "Gamma [Oni]", "HR", "2026-03-01", 98.0))]
    pv = ProfileViewer({**_profile_dict(fixture_replay), "replays": replays}, None, screen)
    _key(pv, pygame.K_SLASH)
    pv._draw(screen)
    chip = next(r for r, word in pv._chip_rects if word == "dt")
    pv._handle_click(chip.center, 1)
    assert pv._search == "dt" and [r["replay_md5"] for r in pv._shown] == ["a"]
    pv._draw(screen)
    pv._handle_click(chip.center, 1)                    # clicking again removes it
    assert pv._search == "" and len(pv._shown) == 3
    pv._draw(screen)
    acc = next(r for r, sort in pv._header_rects if sort == "Accuracy")
    pv._handle_click(acc.center, 1)
    assert [r["replay_md5"] for r in pv._shown] == ["b", "c", "a"]
    pv._draw(screen)
    pv._handle_click(acc.center, 1)                     # same heading again: reversed
    assert [r["replay_md5"] for r in pv._shown] == ["a", "c", "b"]
    pv._draw(screen)
    _key(pv, pygame.K_DOWN)
    _key(pv, pygame.K_DOWN)
    assert pv._hovered == 1
    _key(pv, pygame.K_END)
    assert pv._hovered == 2
    _key(pv, pygame.K_RETURN)
    assert pv._result["replay_md5"] == "b"



def _result(t, result, hit_time=-1, keys=0):
    return NoteResult(HitObject(t, NOTE_DON, False), result, float("nan") if hit_time < 0 else hit_time - t,
                      hit_time, keys, 0)


def test_press_judgements_link_presses_to_the_note_they_hit():
    results = [_result(1000, HIT_300, 1003, KEY_M1), _result(1200, HIT_100, 1240, KEY_K1 | KEY_M1),
               _result(1400, "miss")]
    j = press_judgements(results)
    assert j == {(KEY_M1, 1003): HIT_300, (KEY_K1, 1240): HIT_100, (KEY_M1, 1240): HIT_100}


def test_judge_timeline_counts_and_combo_up_to_a_time():
    results = [_result(1000, HIT_300, 1003, KEY_M1), _result(1200, HIT_100, 1240, KEY_K1),
               _result(1400, "miss"), _result(1600, HIT_300, 1590, KEY_M1)]
    tl = JudgeTimeline(results)
    assert tl.at(999) == (0, 0, 0, 0)
    assert tl.at(1240) == (1, 1, 0, 2)
    assert tl.at(1500) == (1, 1, 1, 0)           # the miss broke the combo
    assert tl.at(5000) == (2, 1, 1, 1)
    assert [r.result for r in tl.last(1500, 2)] == [HIT_100, "miss"]
    assert tl.timing(1500) is None                    # one 300 so far
    ur, mean = tl.timing(5000)                        # 300s at +3 and -10
    assert mean == pytest.approx(-3.5) and ur == pytest.approx(65.0)


def test_judge_timeline_ur_matches_the_analyzer(fixture_replay, fixture_beatmap):
    an = analyze(fixture_replay, fixture_beatmap)
    ur, mean = JudgeTimeline(an.note_results).timing(float("inf"))
    assert ur == pytest.approx(an.ur, rel=1e-6) and mean == pytest.approx(an.mean_offset, abs=1e-6)



def test_issue_notes_split_the_span_and_its_context():
    results = [_result(t, HIT_300, t, KEY_M1) for t in range(0, 1000, 100)]
    before, inside, after = issue_notes(results, 300, 500, context=2)
    assert [r.note.time for r in before] == [100, 200]
    assert [r.note.time for r in inside] == [300, 400, 500]
    assert [r.note.time for r in after] == [600, 700]


def test_span_stats_in_real_ms():
    results = [_result(0, HIT_300, 6, KEY_M1), _result(100, HIT_300, 94, KEY_M1),
               _result(200, HIT_100, 230, KEY_M1), _result(300, "miss")]
    st = span_stats(results, 1.5)
    assert (st["n300"], st["n100"], st["nmiss"]) == (2, 1, 1)
    assert st["acc"] == pytest.approx(62.5)
    assert st["mean"] == pytest.approx(0.0)                   # +6 and -6 among the 300s
    assert st["late"] == 2 and st["early"] == 1               # every hit, the 100 too
    assert st["ur"] == pytest.approx(6 / 1.5 * 10)            # real ms
    assert span_stats([], 1.0) is None


def test_issues_tab_filters_selects_and_jumps(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    v._issues = [ProblemSection(10000, 12000, "miss_cluster", "2 misses in 2.0s", 0.4),
                 ProblemSection(20000, 20100, "alt_break", "Alternation break", 0.8),
                 ProblemSection(0, 60000, "timing_drift", "Consistently late", 0.3)]
    v._minor_breaks = [ProblemSection(30000, 30100, "alt_break", "Alternation break", 0.3)]
    v._render()                                          # side panel: one row per kind
    row = next(r for r, kind in v._issue_rects if kind == "alt_break")
    v._mouse_down(row.center)
    assert v._active_tab == ISSUES_TAB and v._issue_filter == "alt_break"
    assert [p.start_ms for p in v._issue_list()] == [20000, 30000]     # minor breaks only here
    v._render()
    v._mouse_down(next(r for r, k in v._issue_chip_rects if k is None).center)   # "All"
    assert v._issue_filter is None and len(v._issue_list()) == 3
    v._render()
    v._mouse_down(next(r for r, i in v._issue_list_rects if i == 0).center)
    assert v._issue_sel == 0 and v.game_time == pytest.approx(8500)
    _press(v, pygame.K_DOWN)
    assert v._issue_sel == 1 and v.game_time == pytest.approx(8500)   # arrows select only
    _press(v, pygame.K_RETURN)
    assert v.game_time == pytest.approx(18500)                        # Enter jumps
    for i in range(3):                                                # every kind's details draw
        v._issue_sel = i
        v._render()



def test_overlapping_clusters_merge_and_are_recounted():
    results = [_result(t, HIT_100, t + 30, KEY_M1) for t in (1000, 1500, 2000, 2600, 9000, 9500, 9900)]
    problems = [ProblemSection(1000, 2000, "hundred_cluster", "3 100s in 1.0s - timing issues", 0.5),
                ProblemSection(1500, 2600, "hundred_cluster", "3 100s in 1.1s - timing issues", 0.5),
                ProblemSection(1800, 1900, "alt_break", "break", 0.8),
                ProblemSection(9000, 9900, "hundred_cluster", "3 100s in 0.9s - timing issues", 0.5)]
    merged = merge_clusters(problems, results)
    assert [(p.kind, p.start_ms, p.end_ms) for p in merged] == [
        ("hundred_cluster", 1000, 2600), ("alt_break", 1800, 1900), ("hundred_cluster", 9000, 9900)]
    assert merged[0].description == "4 100s in 1.6s"
    assert merged[2].description == "3 100s in 0.9s"


def test_profile_shows_new_replays_since_the_build_and_rebuilds_on_click(screen, fixture_replay, fixture_beatmap):
    fixtures = Path(__file__).parent / "fixtures"
    recs = read_patterns(fixture_replay, fixture_beatmap)
    store.save_playstyle(fixture_replay.player_name, [(recs, 1.0, "a")])
    replays = [{**_rec(md5, "Alpha [Oni]", "", "2026-01-0" + md5[-1]), "osr_path": str(fixtures / "replay.osr"),
                "osu_path": str(fixtures / "map.osu")} for md5 in ("a", "b2", "c3")]
    pv = ProfileViewer({**_profile_dict(fixture_replay), "replays": replays}, None, screen)
    assert pv._stale == (2, 0)                    # b2 and c3 came after the build
    rebuilds = []
    pv.on_rebuild = lambda: rebuilds.append(1)
    pv._active_tab = 2
    pv._draw(screen)
    pv._handle_click(pv._rebuild_rect.center, 1)
    assert rebuilds == [1]


def test_l_sets_an_a_b_loop_that_playback_returns_to(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)
    v._jump_to(10000.0)
    _press(v, pygame.K_l)
    v._jump_to(12000.0)
    _press(v, pygame.K_l)
    assert v._loop == (10000.0, 12000.0)
    v._render()                                  # the loop on the timeline
    v.playing, v.audio_loaded = True, False      # no audio: the clock runs on frame time
    v._jump_to(11990.0)
    v._advance(0.05)
    assert v.game_time == pytest.approx(10000.0)
    _press(v, pygame.K_l)
    assert v._loop is None


def test_progress_tab_draws_the_history(screen, fixture_replay, fixture_beatmap):
    recs = read_patterns(fixture_replay, fixture_beatmap)
    dates = {f"r{i}": f"202{i // 10}-03-01" for i in range(30)}
    store.save_playstyle_from(fixture_replay.player_name, [(m, lambda: (recs, 1.0)) for m in dates], dates=dates)
    for peer in range(3):
        store.save_playstyle(f"peer{peer}", [(recs, 1.0, f"p{peer}")])
    pv = ProfileViewer(_profile_dict(fixture_replay), None, screen)
    assert len(pv._stored.history) == 3
    pv._active_tab = _TABS.index("Progress")
    pv._draw(screen)


def test_a_map_without_its_song_file_still_plays_hitsounds(screen, fixture_replay, fixture_beatmap):
    v = _viewer(screen, fixture_replay, fixture_beatmap)       # the fixture map has no audio file
    assert v.music_missing and v._scheduler is not None
    v._render()                                               # the header says why there's no music
