"""
The app shell: one window with a top bar (menus, profile switcher) above the
current screen — the profile view, the replay viewer, or a start page — plus
dialogs and background jobs, so everything works without the terminal.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
import zipfile
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pygame

try:   # file pickers; the in-app path box and drag-and-drop work without them
    import tkinter
    from tkinter import filedialog
except ImportError:
    tkinter = None

import config as cfg
import ffmpeg
from analyzer import analyze, analyze_portable
from classifier import label as playstyle_label
from compare_view import CompareScreen
from explain import OTHER_PLAYS, DeepAnalysis, explain
from mass_add import BeatmapIndex, read_replays
from mapping import Library, build_library
from nightmare import (KINDS, LEVELS, NO_LIMIT, OFF, SPEED_STEP, TESTS, Mapper, NightmareMap, Song, Weakness, backbones, list_songs, main_bpm, save_map, song_levels,
                       speed_tests, star_levels, top_rate, usual_stars)
from osr_header import read_osr_header
from osr_parser import parse_osr
from osu_install import find_lazer, find_stable, recognise, signed_in
from osu_parser import NullBeatmap, parse_osu
from osu_replays import (KeptReplay, copies_folder, copy_replay, is_osus_copy, kept_replays, new_in_store, new_replays, players,
                         saved_folders)
from pattern_reader import extra_presses, read_patterns
from pattern_stats import Breakdown, replay_patterns
from practice import CONTEXT_S, TOOL_TAG, can_practice, import_into_osu, wait_for_import, write_practice_diff
from problems import replay_playstyle
from profile import (ProfileManager, SummaryCache, buildable_md5s, data_dir, load_playstyles,
                     playstyle_for, playstyle_items, save_playstyle_from)
from profile_viewer import (ACCENT, BG, DIM_TEXT, GOLD, H300_COL, LINE_COL, MISS_COL, PANEL_BG,
                            TEXT_COL, ProfileViewer)
from ui_common import FONT_PREF, sysfont, wrap
from version import VERSION
from viewer import OPAQUE_MASKS, Viewer

WEBSITE = "https://github.com/AetherRitual/taiko-replay-analyzer"
BASE_W, BASE_H = 1920, 1080
BAR_H = 34                       # top bar height, virtual px
FPS = 300                       # the cap: the author's fastest monitor; only what changed is drawn
IDLE_REDRAW_MS = 500            # screens that don't move are redrawn this often, besides after every input
# The window may have lost what was on it: everything is redrawn
REPAINT_EVENTS = {pygame.VIDEOEXPOSE, pygame.VIDEORESIZE, pygame.WINDOWEXPOSED, pygame.WINDOWSHOWN,
                  pygame.WINDOWRESTORED, pygame.WINDOWSIZECHANGED, pygame.WINDOWDISPLAYCHANGED}
TOAST_MS = 4000
SAVE_EVERY = 50                  # replays saved to a profile at once
WATCH_EVERY_MS = 30_000          # how often the osu! replay folders are checked for new replays
BAR_BG = (16, 18, 28)
MENU_BG = (26, 29, 44)
HOVER_BG = (40, 46, 72)


# ---------------------------------------------------------------------------
# Replay loading (no pygame)
# ---------------------------------------------------------------------------

def viewer_playstyle(replay, beatmap):
    """
    Playstyle (§4/§5) and pattern weakness (§8.1) for the replay viewer, judged
    against the player's stored baseline and the other stored players, and a
    function that makes the deep analysis (docs/deep-analysis.md): it reads the
    player's other plays of the map, so the viewer runs it in the background.
    """
    if not beatmap.hit_objects:
        return None, None, None   # portable mode: no notes
    own, peers = playstyle_for(replay.player_name)
    records = read_patterns(replay, beatmap)
    playstyle = replay_playstyle(records, replay.mod_rate, own.profile if own else None)
    patterns = replay_patterns(
        records, replay.mod_rate, playstyle.profile.non300_curve,
        own.patterns if own else None, own.profile.replay_count if own else None,
        {name: p.patterns for name, p in peers.items() if p.patterns is not None},
    )

    def deep() -> DeepAnalysis:
        others = []
        for rec in ProfileManager().plays_of_map(replay.player_name, replay.beatmap_md5, OTHER_PLAYS + 1):
            path = rec.get("osr_path")
            if rec.get("replay_md5") == replay.replay_md5 or not path or not Path(path).exists():
                continue
            try:
                others.append(read_patterns(parse_osr(path), beatmap))
            except Exception:   # a damaged replay file: the analysis does without it
                continue
        return explain(records, replay.mod_rate, extra_presses(replay, beatmap), own.profile if own else None,
                       own.hands if own else None, [p.hands for p in peers.values() if p.hands is not None],
                       [(h.period, h.hands) for h in own.history if h.hands is not None] if own else (),
                       others[:OTHER_PLAYS])
    return playstyle, patterns, deep


@dataclass
class LoadedReplay:
    path: Path
    replay: object
    beatmap: object = None        # None: the beatmap wasn't found
    analysis: object = None
    osu_path: Path | None = None
    playstyle: object = None
    patterns: object = None
    deep: Callable[[], DeepAnalysis] | None = None
    date: str = ""                # as stored in the profile, when opened from one


def load_replay(path: Path, folders: list[Path], osu_path: Path | None = None,
                progress: Callable[[int, int, str], None] = lambda d, t, s: None,
                index: dict[str, Path] | None = None) -> LoadedReplay:
    """
    Parse a replay, find its beatmap and analyze it. The beatmap is osu_path if
    known, else looked up in index (beatmap MD5 → path, for batches), else in
    the beatmap folders' index (BeatmapIndex).
    """
    progress(0, 0, "Reading the replay…")
    replay = parse_osr(str(path))
    if osu_path is None or not osu_path.exists():
        osu_path = find_map(replay.beatmap_md5, folders, index,
                            lambda d, t: progress(d, t, "Indexing your beatmaps (once)…"))
    if osu_path is None:
        return LoadedReplay(path, replay)
    progress(0, 0, "Analyzing…")
    beatmap = parse_osu(osu_path)
    analysis = analyze(replay, beatmap)
    playstyle, patterns, deep = viewer_playstyle(replay, beatmap)
    return LoadedReplay(path, replay, beatmap, analysis, osu_path, playstyle, patterns, deep)


def find_map(md5: str, folders: list[Path], index: dict[str, Path] | None = None,
             progress: Callable[[int, int], None] | None = None) -> Path | None:
    """A beatmap by MD5: from a batch's index, else the beatmap folders' index (walking them if needed)."""
    if index is not None:
        return index.get(md5)
    return BeatmapIndex().find(folders, md5, progress) if folders else None


def import_replays(paths: list[Path], songs: Path | None, lazer: Path | None,
                   progress: Callable[[int, int, str], None] = lambda d, t, s: None) -> dict[str, Counter]:
    """
    Save replays to their players' profiles (made if needed), and summarise them for the
    playstyle data. osu!'s own copies are copied first (docs/app.md §4). Returns for each
    player how many were "added", there already ("skipped"), without a map ("no map"), or
    damaged or of another game mode ("errors").
    """
    pm, cache = ProfileManager(), SummaryCache()
    index = BeatmapIndex().all([f for f in (songs, lazer) if f is not None],
                               lambda d, t: progress(d, t, "Indexing your beatmaps…"))
    stats: dict[str, Counter] = defaultdict(Counter)
    profiles, seen = pm.usernames(), pm.saved_replays()
    todo = []
    for path in paths:
        try:
            replay = read_osr_header(path)
        except Exception:
            stats["?"]["errors"] += 1
            continue
        player = replay.player_name
        key = profiles.get(player.lower(), player), replay.replay_md5
        osu_path = index.get(replay.beatmap_md5)
        if replay.mode != 1:
            stats[player]["errors"] += 1
        elif key in seen:
            stats[player]["skipped"] += 1
        elif osu_path is None:
            stats[player]["no map"] += 1
        else:
            seen.add(key)
            todo.append((path, osu_path, player))

    ready: list[tuple[str, dict]] = []
    summaries: list[tuple[str, bytes]] = []

    def save():
        cache.put_packed(summaries)
        pm.add_replays(ready)
        ready.clear()
        summaries.clear()

    try:
        for i, ((path, _, player), read) in enumerate(zip(todo, read_replays([(p, o) for p, o, _ in todo]))):
            progress(i, len(todo), path.stem if read is None else read.record["beatmap_title"])
            if read is None:
                stats[player]["errors"] += 1
                continue
            record = read.record
            if is_osus_copy(path, songs, lazer):
                record["osr_path"] = str(copy_replay(path, player, record["beatmap_title"], record["date"], record["replay_md5"]))
            if player.lower() not in profiles:
                profiles[player.lower()] = pm.create_profile(player)["display_name"]
            ready.append((profiles[player.lower()], record))
            summaries.append((record["replay_md5"], read.summary))
            stats[player]["added"] += 1
            if len(ready) >= SAVE_EVERY:
                save()
    finally:            # cancelled: what's been read isn't lost
        save()
    return stats


def build_data(profile: dict, progress: Callable[[int, int, str], None] = lambda d, t, s: None):
    """Build and store a profile's playstyle and pattern data; None if none of its replays can be read."""
    since = profile.get("since", "")
    records = [r for r in profile.get("replays", []) if r.get("date", "") >= since]
    items = playstyle_items(records)
    if not items:
        return None
    stored, _ = save_playstyle_from(profile["display_name"], items, lambda i, n: progress(i, n, "Working out the playstyle…"),
                                    {r["replay_md5"]: r.get("date", "") for r in records},
                                    {r["replay_md5"]: r.get("beatmap_md5", "") for r in records})
    return stored


def open_folder(folder: Path) -> None:
    """Show a folder in the system's file manager."""
    if sys.platform == "win32":
        os.startfile(folder)
    else:
        subprocess.Popen(["xdg-open", str(folder)], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def portable(loaded: LoadedReplay) -> LoadedReplay:
    """The replay without its beatmap: playstyle from key presses only."""
    return LoadedReplay(loaded.path, loaded.replay, NullBeatmap(), analyze_portable(loaded.replay))


# ---------------------------------------------------------------------------
# Background jobs
# ---------------------------------------------------------------------------

class Cancelled(Exception):
    pass


class Job:
    """Work on a thread, with progress for the UI; on_done runs on the UI thread with the result."""

    def __init__(self, title: str, work: Callable[["Job"], object],
                 on_done: Callable[[object], None] | None = None, cancellable: bool = True):
        self.title, self.on_done, self.cancellable = title, on_done, cancellable
        self.text, self.done, self.total = "", 0, 0
        self.result = self.error = None
        self.cancelled = False
        self.finished = False
        self._thread = threading.Thread(target=self._run, args=(work,), daemon=True)

    def start(self) -> "Job":
        self._thread.start()
        return self

    def _run(self, work):
        try:
            self.result = work(self)
        except Cancelled:
            pass
        except Exception as exc:   # shown to the user rather than lost on a thread
            self.error = exc
        self.finished = True

    def progress(self, done: int, total: int, text: str = ""):
        if self.cancelled:
            raise Cancelled
        self.done, self.total = done, total
        if text:
            self.text = text


# ---------------------------------------------------------------------------
# Widgets and dialogs
# ---------------------------------------------------------------------------

def clipboard_text() -> str:
    try:
        if hasattr(pygame.scrap, "get_text"):          # pygame-ce
            return pygame.scrap.get_text() or ""
        if not pygame.scrap.get_init():
            pygame.scrap.init()
        data = pygame.scrap.get(pygame.SCRAP_TEXT)
        return data.decode("utf-8", "ignore").rstrip("\x00") if data else ""
    except (pygame.error, AttributeError):
        return ""


def browse(kind: str, start: str = "") -> str | None:
    """A system file ("file", .osr) or folder ("folder") picker; None if cancelled or unavailable."""
    if tkinter is None:
        return None
    try:
        root = tkinter.Tk()
    except tkinter.TclError:
        return None
    root.withdraw()
    try:
        if kind == "file":
            path = filedialog.askopenfilename(title="Open replay", initialdir=start or None,
                                              filetypes=[("osu! replays", "*.osr"), ("All files", "*")])
        else:
            path = filedialog.askdirectory(title="Choose a folder", initialdir=start or None)
    finally:
        root.destroy()
    return path or None


class TextField:
    """One line of editable text: typing, Backspace (Ctrl: all), Ctrl+V paste."""

    def __init__(self, value: str = ""):
        self.value = value

    def handle_event(self, event) -> bool:
        if event.type == pygame.TEXTINPUT:
            self.value += event.text
            return True
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_BACKSPACE:
                self.value = "" if event.mod & pygame.KMOD_CTRL else self.value[:-1]
                return True
            if event.key == pygame.K_v and event.mod & pygame.KMOD_CTRL:
                self.value += clipboard_text().strip()
                return True
        return False

    def draw(self, app, surf, rect, hint=""):
        pygame.draw.rect(surf, BG, rect, border_radius=app.vs(5))
        pygame.draw.rect(surf, ACCENT, rect, 2, border_radius=app.vs(5))
        pad = app.vs(10)
        if self.value:
            img = app.f_sm.render(self.value, True, TEXT_COL)
            room = rect.w - 2 * pad
            area = pygame.Rect(max(0, img.get_width() - room), 0, room, img.get_height())
            surf.blit(img, (rect.x + pad, rect.centery - img.get_height() // 2), area)
            caret = rect.x + pad + min(img.get_width(), room)
        else:
            app.text(surf, hint, rect.x + pad, rect.centery, app.f_sm, DIM_TEXT, "midleft")
            caret = rect.x + pad
        if pygame.time.get_ticks() // 500 % 2 == 0:
            pygame.draw.line(surf, TEXT_COL, (caret + 1, rect.y + app.vs(7)), (caret + 1, rect.bottom - app.vs(7)))


@dataclass
class Button:
    label: str
    action: Callable[[], None]
    primary: bool = False
    danger: bool = False
    rect: pygame.Rect = field(default_factory=lambda: pygame.Rect(0, 0, 0, 0))


class Dialog:
    """A modal box in the middle of the window. Subclasses draw their body and handle input."""
    width = 640

    def __init__(self, title: str, buttons: list[Button] | None = None):
        self.title = title
        self.buttons = buttons or []
        self.closed = False

    def close(self):
        self.closed = True

    def body_width(self, app) -> int:
        return min(app.vs(self.width), app.display.get_width() - app.vs(40)) - app.vs(40)

    def body_height(self, app) -> int:
        return app.vs(40)

    def draw_body(self, app, surf, rect):
        pass

    def handle_body(self, app, event) -> bool:
        return False

    def on_enter(self, app):
        primary = next((b for b in self.buttons if b.primary), None)
        if primary:
            self._press(primary)

    def _press(self, button: Button):
        button.action()
        self.close()

    def handle_event(self, app, event):
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.close()
        elif event.type == pygame.KEYDOWN and event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self.on_enter(app)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for b in self.buttons:
                if b.rect.collidepoint(event.pos):
                    self._press(b)
                    return
            self.handle_body(app, event)
        else:
            self.handle_body(app, event)

    def draw(self, app, surf):
        w = min(app.vs(self.width), surf.get_width() - app.vs(40))
        h = app.vs(56) + self.body_height(app) + (app.vs(56) if self.buttons else app.vs(12))
        rect = pygame.Rect(0, 0, w, h)
        rect.center = (surf.get_width() // 2, surf.get_height() // 2)
        pygame.draw.rect(surf, MENU_BG, rect, border_radius=app.vs(10))
        pygame.draw.rect(surf, LINE_COL, rect, 1, border_radius=app.vs(10))
        app.text(surf, self.title, rect.x + app.vs(20), rect.y + app.vs(16), app.f_md, TEXT_COL)
        body = pygame.Rect(rect.x + app.vs(20), rect.y + app.vs(52), rect.w - app.vs(40), self.body_height(app))
        self.draw_body(app, surf, body)
        x = rect.right - app.vs(20)
        for b in reversed(self.buttons):
            img = app.f_sm.render(b.label, True, (14, 16, 24) if b.primary else TEXT_COL)
            b.rect = pygame.Rect(0, 0, img.get_width() + app.vs(28), img.get_height() + app.vs(14))
            b.rect.bottomright = (x, rect.bottom - app.vs(14))
            fill = MISS_COL if b.danger else ACCENT if b.primary else PANEL_BG
            hover = b.rect.collidepoint(app.mouse)
            pygame.draw.rect(surf, tuple(min(255, c + 25) for c in fill) if hover else fill, b.rect,
                             border_radius=app.vs(6))
            pygame.draw.rect(surf, fill if b.primary or b.danger else LINE_COL, b.rect, 1, border_radius=app.vs(6))
            surf.blit(img, img.get_rect(center=b.rect.center))
            x = b.rect.left - app.vs(10)


class MessageDialog(Dialog):
    def __init__(self, title: str, lines: list[str | tuple[str, tuple]], buttons: list[Button] | None = None):
        super().__init__(title, buttons or [Button("OK", lambda: None, primary=True)])
        self.lines = [(t, TEXT_COL) if isinstance(t, str) else t for t in lines]

    def _wrapped(self, app) -> list[tuple[str, tuple]]:
        width = self.body_width(app)
        return [(line, col) for text, col in self.lines for line in wrap(text, width, app.f_sm) or [""]]

    def body_height(self, app):
        return len(self._wrapped(app)) * app.line_h

    def draw_body(self, app, surf, rect):
        for i, (text, col) in enumerate(self._wrapped(app)):
            app.text(surf, text, rect.x, rect.y + i * app.line_h, app.f_sm, col)


class InputDialog(Dialog):
    """A text box (a path, a name …) with an optional Browse button and drag-and-drop."""

    def __init__(self, title: str, prompt: str, on_ok: Callable[[str], None], value: str = "",
                 browse_kind: str | None = None, ok_label: str = "OK", hint: str = ""):
        super().__init__(title, [Button("Cancel", lambda: None),
                                 Button(ok_label, lambda: on_ok(self.field.value.strip().strip('"\'')),
                                        primary=True)])
        if browse_kind:
            self.buttons.insert(0, Button("Browse…", self._browse))
        self.prompt, self.hint, self.browse_kind = prompt, hint, browse_kind
        self.field = TextField(value)

    def _press(self, button: Button):
        if button.label == "Browse…":
            button.action()      # stays open with the chosen path
        else:
            super()._press(button)

    def _browse(self):
        path = browse(self.browse_kind, self.field.value)
        if path:
            self.field.value = path

    def body_height(self, app):
        return app.vs(84)

    def draw_body(self, app, surf, rect):
        app.text(surf, self.prompt, rect.x, rect.y, app.f_sm, DIM_TEXT)
        self.field.draw(app, surf, pygame.Rect(rect.x, rect.y + app.vs(28), rect.w, app.vs(38)), self.hint)
        if self.browse_kind:
            app.text(surf, "Paste a path with Ctrl+V, drop a file or folder on the window, or Browse.",
                     rect.x, rect.y + app.vs(72), app.f_xs, DIM_TEXT)

    def handle_body(self, app, event):
        if event.type == pygame.DROPFILE:
            self.field.value = event.file
            return True
        return self.field.handle_event(event)


class ListDialog(Dialog):
    """Pick one of many (profiles, replays), with a filter box."""
    width = 760
    ROWS = 12

    def __init__(self, title: str, items: list[tuple[str, str, object]], on_pick: Callable[[object], None],
                 empty: str = "Nothing here yet."):
        super().__init__(title, [Button("Cancel", lambda: None)])
        self.items, self.on_pick, self.empty = items, on_pick, empty
        self.field = TextField()
        self.sel = self.scroll = 0
        self.rects: list = []

    def shown(self):
        words = self.field.value.lower().split()
        return [it for it in self.items if all(w in (it[0] + " " + it[1]).lower() for w in words)]

    def body_height(self, app):
        return app.vs(48) + self.ROWS * app.vs(34)

    def on_enter(self, app):
        shown = self.shown()
        if shown:
            self.on_pick(shown[min(self.sel, len(shown) - 1)][2])
            self.close()

    def handle_body(self, app, event):
        if event.type == pygame.KEYDOWN and event.key in (pygame.K_UP, pygame.K_DOWN):
            self.sel = max(0, min(len(self.shown()) - 1, self.sel + (1 if event.key == pygame.K_DOWN else -1)))
            self.scroll = min(self.sel, max(self.scroll, self.sel - self.ROWS + 1))
            return True
        if event.type == pygame.MOUSEWHEEL:
            self.scroll = max(0, min(max(0, len(self.shown()) - self.ROWS), self.scroll - event.y))
            return True
        if event.type == pygame.MOUSEBUTTONDOWN:
            for rect, value in self.rects:
                if rect.collidepoint(event.pos):
                    self.on_pick(value)
                    self.close()
                    return True
        if self.field.handle_event(event):
            self.sel = self.scroll = 0
            return True
        return False

    def draw_body(self, app, surf, rect):
        self.field.draw(app, surf, pygame.Rect(rect.x, rect.y, rect.w, app.vs(36)), "type to filter…")
        self.rects = []
        shown = self.shown()
        y = rect.y + app.vs(48)
        if not shown:
            app.text(surf, self.empty, rect.x, y + app.vs(8), app.f_sm, DIM_TEXT)
        for i in range(self.scroll, min(len(shown), self.scroll + self.ROWS)):
            label, sub, value = shown[i]
            row = pygame.Rect(rect.x - app.vs(6), y, rect.w + app.vs(12), app.vs(32))
            if i == self.sel or row.collidepoint(app.mouse):
                pygame.draw.rect(surf, HOVER_BG, row, border_radius=app.vs(5))
            app.text(surf, app.fit(label, rect.w * 0.62, app.f_sm), rect.x, row.centery, app.f_sm, TEXT_COL, "midleft")
            app.text(surf, app.fit(sub, rect.w * 0.36, app.f_xs), rect.right, row.centery, app.f_xs, DIM_TEXT,
                     "midright")
            self.rects.append((row, value))
            y += app.vs(34)


class PlayersDialog(Dialog):
    """Which player are you? One or more of the names in osu!'s replays (docs/app.md §2)."""
    ROWS = 8
    LINES = [("These players are in the replays osu! keeps on this computer.", TEXT_COL), ("Changed your name? Tick the old one too.", DIM_TEXT)]

    def __init__(self, found: list[tuple[str, int]], ticked: set[str], on_ok: Callable[[list[str]], None]):
        super().__init__("Which player are you?", [Button("Cancel", lambda: None), Button("", self._ok, primary=True)])
        self.found, self.on_ok = found, on_ok
        self.ticked = {name for name, _ in found if name.lower() in ticked}
        self.sel = self.scroll = 0
        self.rects: list = []

    def _ok(self):
        self.on_ok([name for name, _ in self.found if name in self.ticked])

    def _press(self, button: Button):
        if not button.primary or self.ticked:
            super()._press(button)

    def _toggle(self, name: str):
        self.ticked ^= {name}

    def body_height(self, app):
        return app.line_h * len(self._wrapped(app)) + app.vs(8) + min(len(self.found), self.ROWS) * app.vs(34)

    def _wrapped(self, app) -> list[tuple[str, tuple]]:
        return [(line, col) for text, col in self.LINES for line in wrap(text, self.body_width(app), app.f_sm)]

    def handle_body(self, app, event):
        if event.type == pygame.KEYDOWN and event.key in (pygame.K_UP, pygame.K_DOWN):
            self.sel = max(0, min(len(self.found) - 1, self.sel + (1 if event.key == pygame.K_DOWN else -1)))
            self.scroll = min(self.sel, max(self.scroll, self.sel - self.ROWS + 1))
            return True
        if event.type == pygame.KEYDOWN and event.key == pygame.K_SPACE:
            self._toggle(self.found[self.sel][0])
            return True
        if event.type == pygame.MOUSEWHEEL:
            self.scroll = max(0, min(max(0, len(self.found) - self.ROWS), self.scroll - event.y))
            return True
        if event.type == pygame.MOUSEBUTTONDOWN:
            for rect, i in self.rects:
                if rect.collidepoint(event.pos):
                    self.sel = i
                    self._toggle(self.found[i][0])
                    return True
        return False

    def draw_body(self, app, surf, rect):
        n = sum(count for name, count in self.found if name in self.ticked)
        self.buttons[-1].label = f"Get {n:,} replay{'s' if n != 1 else ''}" if self.ticked else "Tick your name"
        y = rect.y
        for line, col in self._wrapped(app):
            app.text(surf, line, rect.x, y, app.f_sm, col)
            y += app.line_h
        y += app.vs(8)
        self.rects = []
        for i in range(self.scroll, min(len(self.found), self.scroll + self.ROWS)):
            name, count = self.found[i]
            row = pygame.Rect(rect.x - app.vs(6), y, rect.w + app.vs(12), app.vs(32))
            if i == self.sel or row.collidepoint(app.mouse):
                pygame.draw.rect(surf, HOVER_BG, row, border_radius=app.vs(5))
            box = pygame.Rect(0, 0, app.vs(18), app.vs(18))
            box.midleft = (rect.x + app.vs(4), row.centery)
            on = name in self.ticked
            pygame.draw.rect(surf, ACCENT if on else BG, box, border_radius=app.vs(4))
            pygame.draw.rect(surf, ACCENT if on else LINE_COL, box, max(1, app.vs(2)), border_radius=app.vs(4))
            if on:
                pygame.draw.lines(surf, BG, False, [(box.x + box.w * 0.22, box.y + box.h * 0.5), (box.x + box.w * 0.42, box.y + box.h * 0.7),
                                                    (box.x + box.w * 0.78, box.y + box.h * 0.3)], max(2, app.vs(3)))
            app.text(surf, app.fit(name, rect.w * 0.6, app.f_sm), box.right + app.vs(12), row.centery, app.f_sm, TEXT_COL, "midleft")
            app.text(surf, f"{count:,} replay{'s' if count != 1 else ''}", rect.right - app.vs(4), row.centery, app.f_sm, DIM_TEXT, "midright")
            self.rects.append((row, i))
            y += app.vs(34)


class ProgressDialog(Dialog):
    """A running job: what it's doing and how far it is; Hide keeps it running in the background."""

    def __init__(self, job: Job):
        buttons = [Button("Hide", lambda: None)]
        if job.cancellable:
            buttons.insert(0, Button("Cancel", self._cancel, danger=True))
        super().__init__(job.title, buttons)
        self.job = job

    def _cancel(self):
        self.job.cancelled = True

    def body_height(self, app):
        return app.vs(70)

    def draw_body(self, app, surf, rect):
        if self.job.finished:
            self.close()
        app.text(surf, app.fit(self.job.text or "Working…", rect.w, app.f_sm), rect.x, rect.y, app.f_sm, TEXT_COL)
        bar = pygame.Rect(rect.x, rect.y + app.vs(34), rect.w, app.vs(12))
        pygame.draw.rect(surf, BG, bar, border_radius=bar.h // 2)
        if self.job.total:
            frac = self.job.done / self.job.total
            pygame.draw.rect(surf, ACCENT, (bar.x, bar.y, max(bar.h, int(bar.w * frac)), bar.h),
                             border_radius=bar.h // 2)
            app.text(surf, f"{self.job.done:,} / {self.job.total:,}", rect.right, rect.y, app.f_sm, DIM_TEXT,
                     "topright")
        else:   # unknown length: a sliding block
            w = bar.w // 5
            x = bar.x + (pygame.time.get_ticks() // 4) % (bar.w + w) - w
            clip = surf.get_clip()
            surf.set_clip(bar)
            pygame.draw.rect(surf, ACCENT, (x, bar.y, w, bar.h), border_radius=bar.h // 2)
            surf.set_clip(clip)


class SpeedChanged(Exception):
    """Another song speed was chosen: what's being written isn't wanted any more."""


class NightmareDialog(Dialog):
    """
    The kind and stars of a song's nightmare map (docs/nightmare-maps.md §11), with what each would be like.
    It stays open after making one, so that more can be made from what's already written.
    """
    width = 860
    ROW, BOX = 34, 64
    DIFFS = 4                                               # that fit in the row of difficulties to speed up

    def __init__(self, song: Song, weak: Weakness, library: Callable[[], Library], stars: list[float],
                 on_make: Callable[[NightmareMap, Callable[[str], None]], None],
                 on_other_song: Callable[[], None]):
        super().__init__("Nightmare map", [Button("Close", lambda: None), Button("Other song…", on_other_song),
                                           Button("Make it", self._make, primary=True)])
        self.song, self.weak, self.library, self.usual, self.on_make = song, weak, library, stars, on_make
        self.bpm = 0.0                                      # the song's, once it's read
        self.mappers: dict[float, Mapper] = {}              # by song speed, once each is needed; 1.0 when the song is read
        self.tests: list[list[NightmareMap]] = []           # of each difficulty to test their speed on
        self.diff = 0                                       # the one chosen of those
        self.tempo = 1.0                                    # the song speed of the other kinds
        self.dragged: float | None = None                   # ... while its slider is held: nothing is written for it yet
        self.writing = 1.0                                  # ... of the map being written
        self.kind, self.level = next(iter(KINDS)), 1
        self.maps: dict[tuple[str, float, int], NightmareMap] = {}     # by kind, speed and level, as they get written
        self.made: set[tuple[str, float, int]] = set()      # those saved already: another version is written, last
        self.status = ""                                    # what became of the last one saved
        self.rects: list = []                               # (rect, "kind" | "level" | "diff", value)
        self.track = pygame.Rect(0, 0, 0, 0)                # of the slider
        self.job = Job("Writing", self._write).start()

    def _write(self, job: Job):
        """Every kind at every level, on the job's thread; the one being looked at first, then its kind's others."""
        if not self.mappers:
            options = backbones(self.song.folder)
            if not options:
                raise ValueError("None of this song's difficulties can be used: they're empty, damaged or sped up.")
            self.bpm = main_bpm(options[0])
            tests, start = speed_tests(options, self.weak, self.usual)
            first = max(0, min(start - 1, len(tests) - self.DIFFS))
            self.tests, self.diff = tests[first:first + self.DIFFS], start - first
            self.mappers = {1.0: Mapper(options, self.weak, self.library(), self._check)}
        while todo := self._missing():
            key = min(todo, key=lambda x: (x in self.made, x != (self.kind, self.tempo, self.level), x[0] != self.kind))
            kind, tempo, level = key
            self.writing = tempo
            try:
                self._check()
                if tempo not in self.mappers:
                    self.mappers[tempo] = self.mappers[1.0].at(tempo)
                m = self.maps[key] = self.mappers[tempo].make(kind, self._stars(tempo)[level])
            except SpeedChanged:
                continue
            if m.name in self.mappers[tempo].taken:         # one of that name was saved just now
                self.maps.pop(key, None)

    def _check(self):
        """Stops the writing when the dialog has closed: what runs on would slow down the next one. Also when the song speed was changed."""
        if self.closed:
            raise Cancelled
        if self.writing != self.tempo:
            raise SpeedChanged

    def _missing(self) -> list[tuple[str, float, int]]:
        """What's still to write at the song speed chosen; the speed tests don't need writing."""
        tempo = self.tempo
        return [(k, tempo, i) for k in KINDS if k != "speed" for i in range(len(LEVELS)) if (k, tempo, i) not in self.maps]

    def _stars(self, tempo: float) -> list[float]:
        """The stars wanted at each level with the song at that speed."""
        return song_levels(self.usual, self.bpm * tempo) if self.mappers else self.usual

    @property
    def shown(self) -> float:
        """The song speed on the slider."""
        return self.tempo if self.dragged is None else self.dragged

    def _map(self, level: int) -> NightmareMap | None:
        if self.kind == "speed":
            return self.tests[self.diff][level] if self.tests else None
        return self.maps.get((self.kind, self.shown, level))

    @property
    def chosen(self) -> NightmareMap | None:
        return self._map(self.level)

    def _make(self):
        m = self.chosen
        if m is None:
            return
        if self.kind != "speed" and m.is_copy:
            self.status = "Not made: it would only be a copy."
            return
        taken = self.mappers[1.0].taken                     # the same set for every speed
        if m.name in taken:                                 # a speed test: there's only one of each
            self.status = f"The song already has [{m.name}]."
            return
        if self.kind != "speed":
            self.made.add((self.kind, self.tempo, self.level))
        taken.add(m.name)
        for key in [k for k, x in list(self.maps.items()) if x.name == m.name]:      # two levels can give maps of one name
            self.maps.pop(key, None)
        self.status = f"Saving [{m.name}]…"
        self.on_make(m, self._tell)

    def _tell(self, status: str):
        self.status = status

    def _press(self, button: Button):
        if not button.primary:
            super()._press(button)
        else:
            button.action()

    def _drag(self, x: int):
        """Put the slider at x."""
        top = top_rate(15000 / self.bpm, self.weak)
        share = max(0.0, min(1.0, (x - self.track.x) / self.track.w))
        self.dragged = round(1 + round(share * (top - 1) / SPEED_STEP) * SPEED_STEP, 2)

    def handle_body(self, app, event):
        if self.dragged is not None:
            if event.type == pygame.MOUSEMOTION:
                self._drag(event.pos[0])
            elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                self.tempo, self.dragged = self.dragged, None
            return True
        if event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 1 and self.track.w and self.track.inflate(app.vs(16), app.vs(self.ROW - 4)).collidepoint(event.pos):
                self._drag(event.pos[0])
                return True
            for rect, name, value in self.rects:
                if rect.collidepoint(event.pos):
                    setattr(self, name, value)
                    return True
        elif event.type == pygame.KEYDOWN and event.key in (pygame.K_UP, pygame.K_DOWN):
            kinds = list(KINDS)
            self.kind = kinds[(kinds.index(self.kind) + (1 if event.key == pygame.K_DOWN else -1)) % len(kinds)]
            return True
        elif event.type == pygame.KEYDOWN and event.key in (pygame.K_LEFT, pygame.K_RIGHT):
            self.level = max(0, min(len(LEVELS) - 1, self.level + (1 if event.key == pygame.K_RIGHT else -1)))
            return True
        return False

    def body_height(self, app):
        return app.vs(34 + len(KINDS) * self.ROW + 12 + self.ROW + 8 + self.BOX + 14) + 5 * app.f_sm.get_linesize()

    def draw_body(self, app, surf, rect):
        if self.job.finished and self.job.error is None and self._missing():       # one was saved after the last was written
            self.job = Job("Writing", self._write).start()
        self.rects = []
        bpm = f"  ·  {self.bpm:.0f} BPM" if self.bpm else ""
        app.text(surf, app.fit(self.song.title, rect.w - app.f_sm.size(bpm)[0], app.f_sm) + bpm, rect.x, rect.y, app.f_sm, GOLD)
        y = rect.y + app.vs(34)
        name_w = max(app.f_sm.size(k.name)[0] for k in KINDS.values()) + app.vs(24)
        for key, kind in KINDS.items():
            row = pygame.Rect(rect.x, y, rect.w, app.vs(self.ROW - 4))
            self._option(app, surf, row, key == self.kind)
            app.text(surf, kind.name, row.x + app.vs(12), row.centery, app.f_sm, TEXT_COL, "midleft")
            app.text(surf, app.fit(kind.text, row.w - name_w - app.vs(24), app.f_sm), row.x + app.vs(12) + name_w, row.centery,
                     app.f_sm, DIM_TEXT, "midleft")
            self.rects.append((row, "kind", key))
            y += app.vs(self.ROW)
        y += app.vs(12)
        gap = app.vs(10)
        test = self.kind == "speed"
        app.text(surf, "Difficulty" if test else "Song speed", rect.x + app.vs(12), y + app.vs(self.ROW - 4) // 2, app.f_sm, DIM_TEXT, "midleft")
        x = rect.x + app.vs(12) + app.f_sm.size("Song speed")[0] + app.vs(16)
        self.track = pygame.Rect(0, 0, 0, 0)
        if test:
            w = (rect.right - x - gap * (self.DIFFS - 1)) // self.DIFFS
            for i, tests in enumerate(self.tests):
                chip = pygame.Rect(x + i * (w + gap), y, w, app.vs(self.ROW - 4))
                self._option(app, surf, chip, i == self.diff)
                app.text(surf, app.fit(tests[0].backbone.beatmap.version, w - app.vs(12), app.f_sm), chip.centerx, chip.centery,
                         app.f_sm, TEXT_COL, "center")
                self.rects.append((chip, "diff", i))
        elif self.bpm:
            self._slider(app, surf, x, y + app.vs(self.ROW - 4) // 2, rect.right - x)
        y += app.vs(self.ROW + 8)
        stars = self._stars(self.shown)
        w = (rect.w - gap * (len(LEVELS) - 1)) // len(LEVELS)
        tests = TESTS if self.weak.plays_streams else NO_LIMIT
        for i, (name, _) in enumerate(tests if test else LEVELS):
            box = pygame.Rect(rect.x + i * (w + gap), y, w, app.vs(self.BOX))
            self._option(app, surf, box, i == self.level)
            app.text(surf, name, box.centerx, box.y + box.h * 0.3, app.f_sm, TEXT_COL, "center")
            m = self._map(i)
            off = m is not None and not test and abs(m.stars - stars[i]) > OFF
            if test:
                text = f"{m.backbone.rate:.2f}x  ·  {m.stars:.1f} stars" if m is not None else "…" if not self.mappers else "–"
            elif m is None:
                text = "made, writing another…" if (self.kind, self.shown, i) in self.made else f"{stars[i]:.1f} stars…"
            else:
                text = f"{m.stars:.1f} stars" + (f" ({stars[i]:.1f} wanted)" if off else "")
            app.text(surf, text, box.centerx, box.y + box.h * 0.7, app.f_sm, DIM_TEXT if m is None or off else GOLD, "center")
            self.rects.append((box, "level", i))
        y += app.vs(self.BOX + 14)
        for text, col in self._about():
            app.text(surf, app.fit(text, rect.w, app.f_sm), rect.x, y, app.f_sm, col)
            y += app.f_sm.get_linesize()
        if self.status:
            app.text(surf, app.fit(self.status, rect.w, app.f_sm), rect.x, rect.bottom, app.f_sm, GOLD, "bottomleft")

    def _slider(self, app, surf, x: int, y: int, w: int):
        """The song's speed, from its own to the player's limit, with a mark at each speed they'd be tested at."""
        gap_ms = 15000 / self.bpm
        top = top_rate(gap_ms, self.weak)
        marks = [(name, share * gap_ms / self.weak.limit) for name, share in TESTS] if self.weak.plays_streams else []
        zone = next((name.lower() for name, rate in reversed(marks) if self.shown >= rate - SPEED_STEP / 2), "")
        text = f"{self.shown:.2f}x  ·  {self.bpm * self.shown:.0f} BPM" if self.shown != 1 else "Normal"
        text_w = app.f_sm.size("0.00x  ·  000 BPM  ·  near your limit")[0] + app.vs(16)
        self.track = pygame.Rect(x + app.vs(8), y - app.vs(3), w - text_w - app.vs(16), max(2, app.vs(6)))
        at = lambda rate: self.track.x + round((rate - 1) / (top - 1) * self.track.w)
        pygame.draw.rect(surf, LINE_COL, self.track, border_radius=app.vs(3))
        pygame.draw.rect(surf, ACCENT, (self.track.x, self.track.y, at(self.shown) - self.track.x, self.track.h), border_radius=app.vs(3))
        for _, rate in marks:
            if 1 < rate <= top:
                pygame.draw.line(surf, DIM_TEXT, (at(rate), y - app.vs(9)), (at(rate), y + app.vs(9)))
        pygame.draw.circle(surf, TEXT_COL, (at(self.shown), y), app.vs(8))
        app.text(surf, text + (f"  ·  {zone}" if zone else ""), x + w, y, app.f_sm, TEXT_COL, "midright")

    @staticmethod
    def _option(app, surf, rect, on: bool):
        fill = HOVER_BG if on or rect.collidepoint(app.mouse) else PANEL_BG
        pygame.draw.rect(surf, fill, rect, border_radius=app.vs(6))
        pygame.draw.rect(surf, ACCENT if on else LINE_COL, rect, 1, border_radius=app.vs(6))

    def _about(self) -> list[tuple[str, tuple]]:
        m = self.chosen
        if self.job.error is not None:
            return [(str(self.job.error), MISS_COL)]
        if m is None and self.kind == "speed":
            return [("None of this song's difficulties has the streams to test your speed on." if self.mappers else "Reading the song…", DIM_TEXT)]
        if m is None:
            return [("Another version comes after the kinds and levels that aren't written yet…"
                     if (self.kind, self.shown, self.level) in self.made else
                     "It's written when you let go." if self.dragged is not None else
                     "Writing it…" if self.kind == "snaps" else "Writing it from your weak spots…", DIM_TEXT)]
        original = len(m.backbone.beatmap.hit_objects)
        speeds = "  ·  ".join(f"1/{s} at {gap:.0f} ms (1/4 at {15000 / gap:.0f} BPM) {share:.0%}"
                              for s, gap, share in m.stream_speeds[:3] if share >= 0.05)
        if self.kind == "speed":
            return [(f"{len(m.notes):,} notes  ·  longest stream {m.longest_stream:,}  ·  the song at {m.backbone.rate:.2f}x, pitch kept", TEXT_COL),
                    (f"Streams: {speeds}", TEXT_COL),
                    (f"The fastest you've really played long streams is about {15000 / self.weak.limit:.0f} BPM." if self.weak.plays_streams else
                     "Your limit isn't known yet: that takes more long streams.", DIM_TEXT)]
        lines = [(f"{len(m.notes):,} notes, built on [{m.backbone.beatmap.version}] ({original:,})  ·  "
                  f"longest stream {m.longest_stream:,}", TEXT_COL),
                 (f"Odd snaps: {m.snap_mix[0]:.0%} of the gaps in patterns  ·  " + "  ·  ".join(f"{s} {x:.0%}" for s, x in m.snap_mix[1][:3])
                  + f"  ·  and 1/3 {m.snap_mix[2]:.0%}"
                  if self.kind == "snaps" else f"Streams: {speeds}" if speeds else "No streams", TEXT_COL),
                 ("Weak spots: " + "  ·  ".join(f"{k} {n:,} (was {was:,})" for k, n, was in m.drills) if m.drills else
                  "No more weak spots than the original", TEXT_COL)]
        wanted = self._stars(self.shown)[self.level]
        if m.is_copy:
            lines[1:] = [(f"Hardly anything in it changed: it's [{m.backbone.beatmap.version}] over again.", TEXT_COL)]
        if m.is_copy and m.stars <= wanted + OFF:
            lines.append(("Your Songs folder has too few hard taiko maps at this speed to learn patterns from." if m.stars < wanted - OFF else
                          "That difficulty already is what this level asks for. Try another level, kind or song speed.", DIM_TEXT))
        elif m.stars < wanted - OFF:
            lines.append(("It can't get harder without breaking the song's rhythm. A faster song can.", DIM_TEXT))
        elif m.stars > wanted + OFF:
            lines.append(("It can't get easier: this song has no easier difficulty to build on"
                          + (" at this speed." if self.shown != 1 else "."), DIM_TEXT))
        return lines


# ---------------------------------------------------------------------------
# The start page
# ---------------------------------------------------------------------------

class HomeScreen:
    """Shown when no profile or replay is open: open a replay, import a folder, or pick a profile."""

    def __init__(self, app: "App"):
        self.app = app
        self.rects: list = []

    def handle_event(self, event):
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for rect, action in self.rects:
                if rect.collidepoint(event.pos):
                    action()
                    return

    def frame(self, surf):
        app = self.app
        surf.fill(BG)
        self.rects = []
        w, h = surf.get_size()
        cx = w // 2
        y = int(h * 0.16)
        app.text(surf, "Taiko Replay Analyzer", cx, y, app.f_xl, TEXT_COL, "midtop")
        y += app.vs(60)
        app.text(surf, "Drop an osu!taiko replay (.osr) anywhere on this window, or:", cx, y, app.f_md, DIM_TEXT,
                 "midtop")
        y += app.vs(50)
        gap = app.vs(15)
        buttons = [(app.f_md.render(label, True, BG if first else TEXT_COL), action, first) for label, action, first in (
            ("Get my replays from osu!", app.get_replays, True), ("Open a replay…", app.open_replay_dialog, False),
            ("Add a folder of replays…", app.mass_add_dialog, False))]
        bx = cx - (sum(img.get_width() + app.vs(40) + gap for img, _, _ in buttons) - gap) // 2
        for img, action, first in buttons:
            r = pygame.Rect(bx, y, img.get_width() + app.vs(40), img.get_height() + app.vs(22))
            hover = r.collidepoint(app.mouse_in_content)
            fill = tuple(min(255, c + 25) for c in ACCENT) if first and hover else ACCENT if first else HOVER_BG if hover else PANEL_BG
            pygame.draw.rect(surf, fill, r, border_radius=app.vs(8))
            pygame.draw.rect(surf, ACCENT, r, 1, border_radius=app.vs(8))
            surf.blit(img, img.get_rect(center=r.center))
            self.rects.append((r, action))
            bx = r.right + gap
        y += app.vs(90)
        profiles = app.pm.list_profiles()
        if profiles:
            app.text(surf, "PROFILES", cx - app.vs(330), y, app.f_xs, DIM_TEXT)
            y += app.vs(26)
            for p in sorted(profiles, key=lambda p: -p["replay_count"])[:12]:
                r = pygame.Rect(cx - app.vs(330), y, app.vs(660), app.vs(36))
                if r.collidepoint(app.mouse_in_content):
                    pygame.draw.rect(surf, HOVER_BG, r, border_radius=app.vs(6))
                app.text(surf, p["display_name"], r.x + app.vs(12), r.centery, app.f_md, TEXT_COL, "midleft")
                n = p["replay_count"]
                app.text(surf, f"{n:,} replay{'s' if n != 1 else ''}", r.right - app.vs(12), r.centery, app.f_sm,
                         DIM_TEXT, "midright")
                self.rects.append((r, lambda p=p: app.show_profile(p)))
                y += app.vs(38)
        else:
            app.text(surf, "No profiles yet. Getting your replays makes yours.",
                     cx, y, app.f_sm, DIM_TEXT, "midtop")


# ---------------------------------------------------------------------------
# The app
# ---------------------------------------------------------------------------

@dataclass
class MenuItem:
    label: str
    action: Callable[[], None] | None      # None: a separator
    shortcut: str = ""
    enabled: Callable[[], bool] = lambda: True


SEPARATOR = MenuItem("", None)


def app_icon(size: int = 64) -> pygame.Surface:
    """A taiko drum: a red don face with a blue rim."""
    big = pygame.Surface((512, 512), pygame.SRCALPHA)
    for col, r in (((90, 160, 255), 248), ((245, 245, 250), 200), ((255, 75, 75), 168)):
        pygame.draw.circle(big, col, (256, 256), r)
    return pygame.transform.smoothscale(big, (size, size))


class App:
    def __init__(self, screen: pygame.Surface, songs_folder: Path | None, lazer_folder: Path | None = None):
        self.display = screen
        pygame.display.set_icon(app_icon())
        self.songs_folder = songs_folder     # osu!stable's Songs folder
        self.lazer_folder = lazer_folder     # osu!lazer's files folder
        self.pm = ProfileManager()
        self.profile: dict | None = None        # the profile being looked at
        self.loaded: LoadedReplay | None = None  # the replay open in the viewer, if any
        self.screen = None                       # HomeScreen, ProfileViewer or Viewer
        self.dialogs: list[Dialog] = []
        self.jobs: list[Job] = []
        self.toasts: list[tuple[str, int, tuple]] = []
        self.open_menu: int | None = None
        self.menu_rects: list = []       # (rect, menu index) of the bar's menu titles
        self.item_rects: list = []       # (rect, MenuItem) of the open menu's items
        self.switcher_rect = None
        self.inbox: list[tuple[Path, object]] = []   # new replays found in the osu! folders, not added yet
        self.inbox_rect = None
        self._inbox_newest = 0.0                     # file time of the newest replay looked at
        self._library: Library | None = None     # how real maps are written; read when first needed
        self._library_lock = threading.Lock()
        self._nightmare_songs: tuple | None = None       # the songs to choose from and star levels, with what they're for
        self._saving = threading.Lock()
        self._watching = None                        # the folder check running, if any
        self._open_at: float | None = None           # open the next replay at this issue / time
        self._open_deep = False                      # …in its Deep tab
        self._last_watch = -WATCH_EVERY_MS
        self._bar_shown = None       # what the top bar on screen shows (see _bar_key); None = draw it
        self._overlays = None        # the menu, messages and dialog over the last frame
        self._shaded: pygame.Surface | None = None   # the still screen under a dialog, shaded (see frame)
        self._display_pixels = 0     # where the window surface last drawn on lives (see _take_window_surface)
        self._idle_tick = -1         # when a still screen was last redrawn, in IDLE_REDRAW_MS steps
        self.mouse = (0, 0)
        self.running = True
        self.clock = pygame.time.Clock()
        self._sync_size(force=True)
        self.menus = [
            ("Replay", [
                MenuItem("Open replay…", self.open_replay_dialog, "Ctrl+O"),
                MenuItem("Find a replay of this profile…", self.recent_replays_dialog, "Ctrl+F",
                         lambda: self.profile is not None),
                MenuItem("Check for new replays", lambda: self.check_new_replays(manual=True), "Ctrl+N"),
                SEPARATOR,
                MenuItem("Back to the replay", self.back_to_replay, "",
                         lambda: self.loaded is not None and not isinstance(self.screen, Viewer)),
                MenuItem("Show this player's profile", self.profile_of_replay, "P",
                         lambda: isinstance(self.screen, Viewer) and self.profile is not None),
                MenuItem("Compare with another play of this map…", self.compare_current, "",
                         lambda: isinstance(self.screen, Viewer) and len(self._same_map_records()) >= 2),
                MenuItem("Remove this replay from the profile…", self.remove_current_replay, "",
                         lambda: isinstance(self.screen, Viewer) and self._current_record() is not None),
                SEPARATOR,
                MenuItem("Quit", self.quit, "Ctrl+Q"),
            ]),
            ("Profiles", [
                MenuItem("Switch profile…", self.switch_profile_dialog, "Ctrl+P"),
                MenuItem("New profile…", self.new_profile_dialog),
                MenuItem("Add a username to this profile…", self.add_alias_dialog, "",
                         lambda: self.profile is not None),
                SEPARATOR,
                MenuItem("Rebuild playstyle and pattern data", self.rebuild_playstyle, "B",
                         lambda: self.profile is not None and not self.busy("Rebuilding")),
                SEPARATOR,
                MenuItem("Delete this profile…", self.delete_profile_dialog, "", lambda: self.profile is not None),
            ]),
            ("Tools", [
                MenuItem("Get my replays from osu!…", self.get_replays, "Ctrl+G", lambda: not self.busy("Getting")),
                MenuItem("Add a folder of replays…", self.mass_add_dialog, "Ctrl+I", lambda: not self.busy("Adding")),
                MenuItem("Open the folder of my replays", lambda: open_folder(copies_folder()), "", lambda: copies_folder().is_dir()),
                SEPARATOR,
                MenuItem("Make a nightmare map…", self.nightmare_dialog, "", lambda: self.profile is not None),
                SEPARATOR,
                MenuItem("Beatmap folders (osu!stable / lazer)…", self.map_folders_dialog),
            ]),
            ("Help", [
                MenuItem("Keyboard shortcuts", self.shortcuts_dialog, "F1"),
                MenuItem("How to use the app (opens the website)", lambda: webbrowser.open(WEBSITE)),
                MenuItem("About", self.about_dialog),
            ]),
        ]

    @property
    def map_folders(self) -> list[Path]:
        """Where beatmaps are looked for: the stable Songs folder and lazer's files folder, if set."""
        return [f for f in (self.songs_folder, self.lazer_folder) if f is not None and f.is_dir()]

    # ── geometry and drawing helpers ────────────────────────────────────

    def _sync_size(self, force=False):
        w, h = self.display.get_size()
        s = min(w / BASE_W, h / BASE_H)
        if force or s != getattr(self, "_s", None):
            self._s = s
            self.f_xs = sysfont(FONT_PREF, max(11, int(13 * s)))
            self.f_sm = sysfont(FONT_PREF, max(14, int(16 * s)))
            self.f_md = sysfont(FONT_PREF, max(16, int(20 * s)))
            self.f_xl = sysfont(FONT_PREF, max(22, int(40 * s)), bold=True)

    def vs(self, v) -> int:
        return max(1, int(v * self._s))

    @property
    def bar_h(self) -> int:
        return self.vs(BAR_H)

    @property
    def mouse_in_content(self):
        return self.mouse[0], self.mouse[1] - self.bar_h

    def text(self, surf, text, x, y, font, col, anchor="topleft"):
        img = font.render(str(text), True, col)
        r = img.get_rect(**{anchor: (int(x), int(y))})
        surf.blit(img, r)
        return r

    def fit(self, text, width, font):
        if font.size(text)[0] <= width:
            return text
        while text and font.size(text + "…")[0] > width:
            text = text[:-1]
        return text + "…"

    @property
    def line_h(self) -> int:
        """The height of a line in a message box."""
        return max(self.vs(24), self.f_sm.get_linesize())

    def content_surface(self) -> pygame.Surface:
        w, h = self.display.get_size()
        return self.display.subsurface(pygame.Rect(0, self.bar_h, w, max(1, h - self.bar_h)))

    def toast(self, text: str, col=TEXT_COL):
        self.toasts.append((text, pygame.time.get_ticks() + TOAST_MS, col))

    def busy(self, prefix: str) -> bool:
        return any(j.title.startswith(prefix) and not j.finished for j in self.jobs)

    # ── screens ─────────────────────────────────────────────────────────

    def _leave_viewer(self):
        if isinstance(self.screen, Viewer):
            self.screen.close()

    def show_home(self):
        self._leave_viewer()
        self.profile = None
        self.screen = HomeScreen(self)
        pygame.display.set_caption("Taiko Replay Analyzer")

    def show_profile(self, profile: dict):
        self._leave_viewer()
        self.profile = self.pm.find_profile(profile["display_name"]) or profile   # fresh from disk
        pv = ProfileViewer(self.profile, self.songs_folder, self.content_surface())
        pv.on_rebuild = self.rebuild_playstyle
        pv.on_remove = self.remove_replay_dialog
        pv.on_compare = self.compare_dialog
        pv.on_nightmare = self.nightmare_dialog
        self.screen = pv
        cfg.set("last_profile", self.profile["display_name"])
        pygame.display.set_caption(f"Taiko Replay Analyzer — {self.profile['display_name']}")

    def show_replay(self, loaded: LoadedReplay, from_profile: bool):
        self._leave_viewer()
        self.loaded = loaded
        v = Viewer(loaded.replay, loaded.beatmap, loaded.analysis, existing_screen=self.content_surface(),
                   profile=self.profile, playstyle=loaded.playstyle, patterns=loaded.patterns, deep=loaded.deep,
                   esc_to_profile=from_profile and self.profile is not None, embedded=True)
        v.origin = (0, self.bar_h)
        if self._open_at is not None:
            (v.open_deep_at if self._open_deep else v.open_issue_at)(self._open_at)
            self._open_at = None
        if loaded.osu_path is not None and can_practice(loaded.osu_path):
            v.on_practice_diff = lambda problem: self.make_practice_diff(loaded, problem)
        self.screen = v

    def back_to_replay(self):
        if self.loaded is not None:
            self.show_replay(self.loaded, from_profile=True)

    def profile_of_replay(self):
        if self.profile is not None:
            self.show_profile(self.profile)

    def quit(self):
        self.running = False

    # ── opening replays ────────────────────────────────────────────────

    def open_replay_dialog(self):
        start = str(self.watch_folders()[0]) if self.watch_folders() else ""
        self.dialogs.append(InputDialog(
            "Open a replay", "Path to an osu!taiko replay (.osr)", self.open_path, browse_kind="file",
            ok_label="Open", hint=start + ("/…" if start else "")))

    def recent_replays_dialog(self):
        """The profile's Search tab, newest first, with the search box ready."""
        if self.profile is None:
            return
        if not isinstance(self.screen, ProfileViewer):
            self.show_profile(self.profile)
        self.screen._open_search()

    def open_record(self, rec: dict, deep_at: float | None = None):
        """A replay from a profile: its beatmap path is already known. deep_at: in its Deep tab, at that time."""
        osu = rec.get("osu_path")
        self.open_path(rec["osr_path"], Path(osu) if osu else None, from_profile=True, at_ms=deep_at,
                       deep=deep_at is not None)

    def open_path(self, path: str, osu_path: Path | None = None, from_profile: bool = False,
                  at_ms: float | None = None, deep: bool = False):
        """
        Open a replay; at_ms: at the issue starting there (from the desk), else at that
        time. deep: at the moment there in the Deep tab instead.
        """
        self._open_at, self._open_deep = at_ms, deep
        p = Path(path).expanduser()
        if p.is_dir():
            self.mass_add_dialog(str(p))
            return
        if not p.is_file():
            self.dialogs.append(MessageDialog("Replay not found", [str(p)]))
            return
        if p.suffix.lower() != ".osr":
            self.dialogs.append(MessageDialog("Not a replay", [f"{p.name} isn't an osu! replay (.osr)."]))
            return
        self.run_job(Job("Opening the replay",
                         lambda job: load_replay(p, self.map_folders, osu_path, job.progress),
                         lambda loaded: self._replay_loaded(loaded, from_profile)))

    def _replay_loaded(self, loaded: LoadedReplay, from_profile: bool):
        if loaded.replay.mode != 1:
            self.dialogs.append(MessageDialog("Not an osu!taiko replay", [
                f"{loaded.path.name} is from another game mode; this app only reads taiko."]))
            return
        if loaded.beatmap is None:
            where = " or ".join(str(f) for f in self.map_folders) or "no beatmap folder is set"
            self.dialogs.append(MessageDialog("Beatmap not found", [
                f"The map of {loaded.path.name} isn't in your beatmaps ({where}).",
                ("Without it only the key presses can be shown.", DIM_TEXT)], [
                Button("Beatmap folders…", self.map_folders_dialog),
                Button("Cancel", lambda: None),
                Button("Open without the map", lambda: self._show_portable(loaded), primary=True)]))
            return
        self._save_to_profile(loaded, from_profile)

    def _save_to_profile(self, loaded: LoadedReplay, from_profile: bool):
        """The player's profile gets the replay; a player without one is asked where it goes."""
        player = loaded.replay.player_name
        profile = self.pm.find_profile(player)
        if profile is not None:
            self._add_record(profile, loaded)
            self.profile = profile
            self._show_loaded(loaded, from_profile)
            return

        def create():
            self._add_record(self.pm.create_profile(player), loaded)
            self.profile = self.pm.find_profile(player)
            self._show_loaded(loaded, False)

        def add_to(p):
            self.pm.add_alias(p, player)
            self._add_record(p, loaded)
            self.profile = self.pm.find_profile(player)
            self._show_loaded(loaded, False)

        def pick_existing():
            self.dialogs.append(ListDialog(
                f"Add {player}'s replay to which profile?",
                [(p["display_name"], f"{p['replay_count']:,} replays", p) for p in self.pm.list_profiles()],
                add_to))

        def just_view():
            self.profile = None
            self._show_loaded(loaded, False)

        self.dialogs.append(MessageDialog(f"New player: {player}", [
            f"{player} has no profile yet.",
            ("A profile collects a player's replays for the Overview, Patterns and Playstyle tabs.", DIM_TEXT),
            ("Adding to an existing profile makes this name one of its usernames.", DIM_TEXT)], [
            Button("Just view", just_view),
            Button("Add to a profile…", pick_existing),
            Button(f"Create profile {player}", create, primary=True)]))

    def _add_record(self, profile: dict, loaded: LoadedReplay):
        record = self.pm.build_record(loaded.replay, loaded.beatmap, loaded.analysis,
                                      osr_path=loaded.path, osu_path=loaded.osu_path)
        if self.pm.add_replay(profile, record):
            self.toast(f"Saved to {profile['display_name']}'s profile", H300_COL)
            if "replays" in profile:
                self._update_playstyle(profile)

    def _show_portable(self, loaded: LoadedReplay):
        """Without its map a replay isn't saved to a profile; it's only shown."""
        self.profile = self.pm.find_profile(loaded.replay.player_name)
        self._show_loaded(portable(loaded), False)

    def _show_loaded(self, loaded: LoadedReplay, from_profile: bool):
        self.show_replay(loaded, from_profile)

    # ── profiles ───────────────────────────────────────────────────────

    # ── comparing two plays of a map ─────────────────────────────────

    def _same_map_records(self) -> list[dict]:
        """The current profile's plays of the open replay's map that can be opened."""
        if self.loaded is None or self.profile is None:
            return []
        md5 = self.loaded.replay.beatmap_md5
        return [r for r in self.profile.get("replays", [])
                if r.get("beatmap_md5") == md5 and r.get("osr_path") and Path(r["osr_path"]).exists()]

    def compare_current(self):
        recs = self._same_map_records()
        current = self._current_record()
        if current is not None:
            others = [r for r in recs if r is not current]
            self._pick_play("Compare with which play?", others, lambda other: self.compare(current, other))
        else:
            self.compare_dialog(recs)

    def compare_dialog(self, recs: list[dict]):
        """Pick two of a map's plays, then compare them."""
        recs = sorted(recs, key=lambda r: r.get("date", ""), reverse=True)

        def first(a):
            self._pick_play("…and which other play?", [r for r in recs if r is not a], lambda b: self.compare(a, b))
        if len(recs) == 2:
            self.compare(recs[0], recs[1])
        else:
            self._pick_play("Compare which play?", recs, first)

    def _pick_play(self, title: str, recs: list[dict], then: Callable[[dict], None]):
        items = [(f"{r.get('date', '')}  ·  {r.get('mods') or 'NM'}", f"{r.get('accuracy', 0):.2f}%  ·  "
                  f"{r.get('n100', 0)} × 100  ·  {r.get('nmiss', 0)} misses", r) for r in recs]
        self.dialogs.append(ListDialog(title, items, then))

    def compare(self, a: dict, b: dict):
        if a.get("date", "") > b.get("date", ""):
            a, b = b, a                                   # A is the older play

        def work(job):
            plays = []
            for rec in (a, b):
                job.progress(len(plays), 2, f"Reading the play of {rec.get('date', '')}…")
                loaded = load_replay(Path(rec["osr_path"]), self.map_folders,
                                     Path(rec["osu_path"]) if rec.get("osu_path") else None)
                loaded.date = rec.get("date", "")
                plays.append(loaded)
            return plays

        def done(plays):
            if any(p.beatmap is None for p in plays):
                self.dialogs.append(MessageDialog("Beatmap not found", ["The map of these plays isn't in your Songs folder."]))
                return
            self._leave_viewer()
            self.screen = CompareScreen(self, *plays, lambda which, ms: self._open_compared(plays, which, ms))
        self.run_job(Job("Comparing two plays", work, done))

    def _open_compared(self, plays, which: str, ms: float):
        self.show_replay(plays[0 if which == "a" else 1], from_profile=True)
        self.screen._seek(max(0.0, ms - 1500.0))

    def _current_record(self) -> dict | None:
        """The open replay's record in the current profile, if it's saved there."""
        if self.loaded is None or self.profile is None:
            return None
        md5 = self.loaded.replay.replay_md5
        return next((r for r in self.profile.get("replays", []) if r.get("replay_md5") == md5), None)

    def make_practice_diff(self, loaded: LoadedReplay, problem):
        """A new difficulty of the map with just this part and its context (docs/practice-diffs.md)."""
        try:
            diff = write_practice_diff(loaded.osu_path, problem.start_ms, problem.end_ms,
                                       loaded.replay.mod_rate)
            importing = import_into_osu(diff.path)
        except (OSError, zipfile.BadZipFile) as e:
            self.dialogs.append(MessageDialog("Couldn't save the practice diff", [str(e)]))
            return
        lines = [f"[{diff.version}]  ·  {diff.notes} notes",
                 "osu! is adding it now and goes to the map." if importing else
                 "osu! adds it the next time you open song select.",
                 (f"Search \"{TOOL_TAG}\" in song select to list everything made here.", DIM_TEXT)]
        if loaded.replay.mod_rate != 1.0:
            speed = "DT" if loaded.replay.mod_rate > 1 else "HT"
            lines.append((f"Play it with {speed}: the part and its {CONTEXT_S:g} s of context are timed for that speed.", GOLD))
        self.dialogs.append(MessageDialog("Practice diff ready", lines))

    def nightmare_dialog(self):
        """Pick a song and a kind, and get a difficulty made of this player's weak spots (docs/nightmare-maps.md)."""
        own, peers = playstyle_for(self.profile["display_name"])
        stats = own.patterns if own is not None else None
        if stats is None or not any(b == Breakdown.SNAPPED for b, _ in stats.cells):
            self.dialogs.append(MessageDialog("Nightmare map", [
                "This needs the profile's pattern data. Build it first with B on the Patterns tab."]))
            return
        if self.songs_folder is None or not self.songs_folder.is_dir():
            self.dialogs.append(MessageDialog("Nightmare map", [
                "Nightmare maps are made from songs in osu!stable's Songs folder.",
                ("Tools → Beatmap folders… sets it.", DIM_TEXT)]))
            return
        weak = Weakness(own.profile, stats, {n: p.patterns for n, p in peers.items() if p.patterns is not None})
        replays = self.profile.get("replays", [])
        stored = self.pm.db_path.parent.parent / "measures.gz"
        name = self.profile["display_name"]

        def prepare(job: Job) -> tuple[list[Song], list[float]]:
            with self._library_lock:
                if self._library is None and not Library.is_stored(stored):
                    job.text = "Once only: learning how real maps are written, from your Songs folder"
                    self._library = build_library(self.songs_folder, job.progress)
                    self._library.save(stored)
            key = name, len(replays), frozenset(e.name for e in os.scandir(self.songs_folder) if e.is_dir())
            if self._nightmare_songs is None or self._nightmare_songs[0] != key:      # new maps or plays
                self._nightmare_songs = key, (list_songs(self.songs_folder, replays, job.progress),
                                              star_levels(usual_stars(replays, job.progress)))
            return self._nightmare_songs[1]

        def library() -> Library:
            with self._library_lock:
                if self._library is None:
                    self._library = Library.load(stored)
                    if self._library is None:
                        raise ValueError(f"Couldn't read {stored}. Deleting it makes the app learn again how maps are written.")
                return self._library

        def read_library():
            try:
                library()
            except ValueError:
                pass                                        # the song's dialog says so, when it needs it

        def pick(found: tuple[list[Song], list[float]]):
            songs, stars = found
            if self._library is None:                       # read while a song is picked: the list doesn't need it
                threading.Thread(target=read_library, daemon=True).start()
            items = [(s.title, f"{s.creator}  ·  played {s.plays:,}×" if s.plays else s.creator, s) for s in songs]
            choose = lambda song: self.dialogs.append(
                NightmareDialog(song, weak, library, stars, self.make_nightmare, lambda: pick(found)))
            self.dialogs.append(ListDialog("Nightmare map: pick a song", items, choose, "No song like that in your Songs folder."))

        self.run_job(Job("Nightmare map", prepare, pick))

    def _ffmpeg_dialog(self, then: Callable[[], None], tell: Callable[[str], None]):
        """Speeding a song up needs ffmpeg: on Windows the app gets it, once (docs/app.md §7)."""
        tell("Not made: speeding a song up needs ffmpeg.")
        if not ffmpeg.CAN_FETCH:
            self.dialogs.append(MessageDialog("ffmpeg needed", [
                "Speeding a song up needs ffmpeg, which isn't installed. Your system's package manager has it."]))
            return
        self.dialogs.append(MessageDialog("ffmpeg needed", [
            "Speeding a song up needs ffmpeg, a free program for sound and video.",
            f"The app can download it now ({ffmpeg.SIZE_MB} MB, only this once).", (f"From {ffmpeg.URL.rsplit('/', 1)[0]}", DIM_TEXT)], [
            Button("Cancel", lambda: None),
            Button("Download it", lambda: self.run_job(Job(
                "Downloading ffmpeg", lambda job: ffmpeg.fetch(lambda d, t: job.progress(d, t, "Downloading ffmpeg (MB)…")),
                lambda _: then())), primary=True)]))

    def make_nightmare(self, m: NightmareMap, tell: Callable[[str], None]):
        """Save a map and have osu! import it; tell says how that went."""
        if m.backbone.rate != 1 and ffmpeg.find() is None:
            self._ffmpeg_dialog(lambda: self.make_nightmare(m, tell), tell)
            return

        def save(job: Job) -> str:
            with self._saving:                  # one at a time, as they may go in one .osz
                folder = m.backbone.path.parent
                wait_for_import(folder.with_name(folder.name + ".osz"))
                try:
                    importing = import_into_osu(save_map(m).path)
                except (OSError, zipfile.BadZipFile) as e:
                    return f"Couldn't save [{m.name}]: {e}"
            return f"[{m.name}] is made. " + ("osu! is adding it now and goes to the map." if importing else
                                              "osu! adds it the next time you open song select.")

        self.run_job(Job("Saving the nightmare map", save, tell, cancellable=False), quiet=True)

    def remove_current_replay(self):
        rec = self._current_record()
        if rec is not None:
            self.remove_replay_dialog(rec)

    def remove_replay_dialog(self, rec: dict):
        profile = self.profile

        def remove():
            self.pm.remove_replay(profile, rec["replay_md5"])
            self.toast(f"Removed from {profile['display_name']}'s profile", MISS_COL)
            if isinstance(self.screen, ProfileViewer):
                self.show_profile(profile)
            self._update_playstyle(profile)
        self.dialogs.append(MessageDialog("Remove this replay?", [
            rec.get("beatmap_title", "?"),
            (f"{rec.get('date', '')}  ·  {rec.get('mods') or 'NM'}  ·  {rec.get('accuracy', 0):.2f}%", DIM_TEXT),
            (f"It's taken out of {profile['display_name']}'s profile; the replay file stays.", DIM_TEXT)], [
            Button("Cancel", lambda: None), Button("Remove", remove, danger=True)]))

    def switch_profile_dialog(self):
        items = [(p["display_name"], f"{p['replay_count']:,} replays", p) for p in self.pm.list_profiles()]
        self.dialogs.append(ListDialog("Switch profile", items, self.show_profile,
                                       "No profiles yet. Open a replay or make a new profile."))

    def new_profile_dialog(self):
        def create(name):
            if not name:
                return
            if self.pm.find_profile(name):
                self.dialogs.append(MessageDialog("Profile exists", [f"{name} already has a profile."]))
                return
            self.show_profile(self.pm.create_profile(name))
            self.toast(f"Profile {name} created", H300_COL)
        self.dialogs.append(InputDialog("New profile", "osu! username of the player", create, ok_label="Create"))

    def add_alias_dialog(self):
        profile = self.profile

        def add(name):
            if name:
                self.pm.add_alias(profile, name)
                self.toast(f"{name} added to {profile['display_name']}", H300_COL)
        self.dialogs.append(InputDialog(
            "Add a username", f"Another osu! username of {profile['display_name']} (renamed accounts, alts)",
            add, ok_label="Add"))

    def delete_profile_dialog(self):
        profile = self.profile

        def delete():
            self.pm.delete_profile(profile)
            self.toast(f"Profile {profile['display_name']} deleted", MISS_COL)
            self.loaded = None
            self.show_home()
        n = len(profile.get("replays", []))
        self.dialogs.append(MessageDialog(f"Delete {profile['display_name']}?", [
            f"The profile and its list of {n:,} replays are deleted.",
            ("The replay files themselves stay where they are.", DIM_TEXT)], [
            Button("Cancel", lambda: None), Button("Delete", delete, danger=True)]))

    def rebuild_playstyle(self):
        """Ask from which date on (remembered per profile), then rebuild."""
        profile = self.profile
        if profile is None or self.busy("Rebuilding"):
            return

        def go(since):
            if since and not re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", since):
                self.dialogs.append(MessageDialog("Not a date", [f"{since}: use YYYY, YYYY-MM or YYYY-MM-DD."]))
                return
            self.pm.set_since(profile, since)
            self._rebuild(profile)
        dates = sorted(r["date"] for r in profile.get("replays", []) if r.get("date", "")[:1].isdigit())
        span = f"Your replays go from {dates[0]} to {dates[-1]}." if dates else ""
        self.dialogs.append(InputDialog(
            "Rebuild playstyle and pattern data",
            f"Use replays from this date on (YYYY or YYYY-MM-DD), empty for all. {span}", go,
            value=profile.get("since", ""), ok_label="Rebuild", hint="all replays"))

    def _rebuild(self, profile: dict, quiet: bool = False):
        since = profile.get("since", "")
        n = len(buildable_md5s(profile))
        if not n:
            self.dialogs.append(MessageDialog("Nothing to rebuild from", [
                "None of this profile's replay files were found."]))
            return
        since_text = f" since {since}" if since else ""

        def done(stored):
            self.toast(f"{profile['display_name']}: {playstyle_label(stored.profile)}", H300_COL)
            if isinstance(self.screen, ProfileViewer) and self.profile is profile:
                self.show_profile(profile)
        self.run_job(Job(f"Rebuilding {profile['display_name']}'s playstyle data ({n:,} replays{since_text})",
                         lambda job: build_data(profile, job.progress), done), quiet=quiet)

    # ── tools ──────────────────────────────────────────────────────────

    def mass_add_dialog(self, folder: str = ""):
        self.dialogs.append(InputDialog(
            "Add a folder of replays", "Folder with .osr replays (subfolders too). Each goes to its player's profile.",
            self.mass_add, value=folder, browse_kind="folder", ok_label="Add"))

    def mass_add(self, folder: str):
        paths = sorted(Path(folder).expanduser().rglob("*.osr")) if folder else []
        if not paths:
            self.dialogs.append(MessageDialog("No replays found", [f"No .osr files in {folder or '(no folder)'}."]))
            return
        self.add_replays(paths)

    def add_replays(self, paths: list[Path], summary: bool = True, on_done: Callable[[], None] | None = None):
        """Save replays to their players' profiles in the background; then keep the current profile's data current."""
        if not self.map_folders:
            self.dialogs.append(MessageDialog("Beatmaps needed", [
                "Replays are saved with their beatmaps: tell the app where your osu! beatmaps are first."], [
                Button("Cancel", lambda: None), Button("Beatmap folders…", self.map_folders_dialog, primary=True)]))
            return

        def done(stats):
            lines = [f"{player}:  {s['added']} added,  {s['skipped']} already there,  {s['no map']} without a map"
                     + (f",  {s['errors']} damaged or not taiko" if s["errors"] else "") for player, s in sorted(stats.items())]
            if summary:
                self.dialogs.append(MessageDialog("Replays added", lines[:14] + (
                    [f"… and {len(lines) - 14} more players"] if len(lines) > 14 else [])))
            else:
                added = sum(s["added"] for s in stats.values())
                self.toast(f"{added} replay{'s' if added != 1 else ''} added", H300_COL)
            if on_done:
                on_done()
            if self.profile is not None:
                self.profile = self.pm.find_profile(self.profile["display_name"]) or self.profile
                if isinstance(self.screen, ProfileViewer):
                    self.show_profile(self.profile)
                self._update_playstyle(self.profile)
        self.run_job(Job(f"Adding {len(paths):,} replays",
                         lambda job: import_replays(paths, self.songs_folder, self.lazer_folder, job.progress), done))

    def _update_playstyle(self, profile: dict):
        """Rebuild quietly when the profile's stored data has other replays than it now has (cheap with summaries)."""
        if self.busy("Rebuilding") or profile["display_name"] not in load_playstyles():
            return
        built = load_playstyles()[profile["display_name"]].replay_md5s
        if buildable_md5s(profile) != built:
            self._rebuild(profile, quiet=True)

    # ── the replays osu! keeps (docs/app.md §2, §4) ────────────────────

    def get_replays(self):
        """Find the player's replays in osu!'s folders, add them to their profile, and build its data."""
        if self.busy("Getting"):
            return
        if not self.map_folders:
            self.find_osu_dialog(self.get_replays)
            return
        self.run_job(Job("Getting your replays", lambda job: kept_replays(
            self.songs_folder, self.lazer_folder, lambda d, t: job.progress(d, t, "Looking through osu!'s files…")),
            self._pick_player))

    def _pick_player(self, kept: list[KeptReplay]):
        found = players(kept)
        if not found:
            self.dialogs.append(MessageDialog("No replays found", [
                "osu! keeps a replay of every taiko score you set, but there are none in " +
                " or ".join(str(f) for f in self.map_folders) + ".",
                ("Is that the osu! you play on? Tools → Beatmap folders… changes it.", DIM_TEXT)]))
            return
        mine = {a.lower() for a in self.profile["aliases"]} if self.profile is not None else set()
        ticked = mine or {n.lower() for n in signed_in(self.songs_folder, self.lazer_folder)}
        if not ticked & {name.lower() for name, _ in found}:
            ticked = {found[0][0].lower()}
        self.dialogs.append(PlayersDialog(found, ticked, lambda names: self._get_replays_of(names, kept)))

    def _get_replays_of(self, names: list[str], kept: list[KeptReplay]):
        paths = [r.path for r in kept if r.player.lower() in {n.lower() for n in names}]
        known = self.pm.usernames()
        signed = [s.lower() for s in signed_in(self.songs_folder, self.lazer_folder)]
        main = next((n for n in names if n.lower() in known),
                    next((n for n in names if n.lower() in signed), names[0]))
        new = main.lower() not in known
        profile = self.pm.create_profile(main) if new else self.pm.find_profile(main, with_replays=False)
        for name in names:
            if name.lower() not in known:
                self.pm.add_alias(profile, name)

        def work(job):
            stats = import_replays(paths, self.songs_folder, self.lazer_folder, job.progress)
            build_data(ProfileManager().find_profile(main), job.progress)
            return sum(stats.values(), Counter())

        def done(total):
            n = total["added"]
            lines = [f"{n:,} replay{'s' if n != 1 else ''} added." if n else "No new replays: you have them all." if total["skipped"]
                     else "None of them could be added."]
            if total["no map"]:
                lines.append(f"{total['no map']:,} were left out, because their maps aren't in your beatmaps any more.")
            if total["errors"]:
                lines.append(f"{total['errors']:,} were damaged.")
            fresh = self.pm.find_profile(main)
            if new and not fresh["replays"]:
                self.pm.delete_profile(fresh)
            else:
                self.show_profile(fresh)
                if n:
                    lines.append(("New plays show up at the top right while the app is open.", DIM_TEXT))
            self.dialogs.append(MessageDialog(f"{main}'s replays", lines))
        self.run_job(Job("Getting your replays", work, done))

    def welcome_dialog(self):
        """The first launch (docs/app.md §2)."""
        found = [f"Found osu!{name}:  {folder}" for name, folder in
                 (("stable", self.songs_folder), ("lazer", self.lazer_folder)) if folder in self.map_folders]
        kddk = ("Made for KDDK players: which hand hit a note is read from the keys.", DIM_TEXT)
        later = Button("Later", lambda: None)
        if found:
            self.dialogs.append(MessageDialog("Welcome", [
                "Your osu!taiko replays show how you play: timing, hands, weak spots, and why you miss.", "", *found, "",
                "osu! keeps a replay of every score you set. The app can get yours now and make your profile from them.", "", kddk],
                [later, Button("Get my replays", self.get_replays, primary=True)]))
        else:
            self.dialogs.append(MessageDialog("Welcome", [
                "Your osu!taiko replays show how you play: timing, hands, weak spots, and why you miss.", "",
                "osu! wasn't found in its usual places. Where is it?", "", kddk],
                [later, Button("Find osu!…", lambda: self.find_osu_dialog(self.get_replays), primary=True)]))

    def find_osu_dialog(self, then: Callable[[], None] = lambda: None):
        """osu!'s folder, stable or lazer; then goes on with what needed it."""
        def use(path: str):
            if self._use_folder(Path(path).expanduser() if path else None):
                then()
        self.dialogs.append(InputDialog(
            "Find osu!", "osu!'s folder. In osu!: Settings → Open osu! folder.", use, browse_kind="folder", ok_label="Use it"))

    def _use_folder(self, folder: Path | None, want: str | None = None) -> bool:
        """Set the beatmap folder that this one belongs to (want: only this osu!'s); says so if there is none."""
        found = recognise(folder) if folder is not None and folder.is_dir() else None
        if found is None or want not in (None, found[0]):
            self.dialogs.append(MessageDialog("That isn't osu!'s folder" if want is None else f"That isn't osu!{want}'s folder", [
                f"There's no osu!{want or ''} in {folder}." if folder is not None else "No folder was given.",
                ("stable: the folder with osu!.exe and Songs. lazer: the one with client.realm and files.", DIM_TEXT)]))
            return False
        which, path = found
        if which == "lazer":
            self.lazer_folder = path
        else:
            self.songs_folder = path
        cfg.set("lazer_folder" if which == "lazer" else "songs_folder", str(path))
        self.toast(f"osu!{which} found", H300_COL)
        return True

    def map_folders_dialog(self):
        """Where the beatmaps are: osu!stable's Songs folder, lazer's files folder, or both."""
        def row(name, folder, detected):
            if folder is not None:
                return f"{name}:  {folder}"
            return f"{name}:  not set" + (f"  (found {detected})" if detected else "")
        stable, lazer_found = find_stable(), find_lazer()
        stable_found = stable.songs if stable is not None else None
        self.dialogs.append(MessageDialog("Beatmap folders", [
            "Replays are shown with their maps, looked up in these folders (both can be set).",
            row("osu!stable Songs", self.songs_folder, stable_found),
            row("osu!lazer files", self.lazer_folder, lazer_found),
            ("lazer: notes, hitsounds and analysis work; the music can't be found, so it plays silently.", DIM_TEXT)], [
            Button("Close", lambda: None),
            Button("osu!lazer…", lambda: self._folder_dialog("lazer", self.lazer_folder or lazer_found)),
            Button("osu!stable…", lambda: self._folder_dialog("stable", self.songs_folder or stable_found),
                   primary=True)]))

    def _folder_dialog(self, which: str, value: Path | None):
        lazer = which == "lazer"

        def set_folder(path):
            if path:
                self._use_folder(Path(path).expanduser(), which)
            elif lazer:                                     # empty: stop using it
                self.lazer_folder = None
                cfg.set("lazer_folder", "")
            else:
                self.songs_folder = None
                cfg.set("songs_folder", "")
        self.dialogs.append(InputDialog(
            f"osu!{which}'s folder", f"In osu!{which}: Settings → Open osu! folder. Empty: don't use it.",
            set_folder, value=str(value or ""), browse_kind="folder", ok_label="Save"))

    def shortcuts_dialog(self):
        self.dialogs.append(MessageDialog("Keyboard shortcuts", [
            ("Anywhere", GOLD),
            "Ctrl+O open a replay  ·  Ctrl+F find a replay of this profile  ·  Ctrl+N check for new replays",
            "Ctrl+P switch profile",
            "Ctrl+G get my replays from osu!  ·  Ctrl+I add a folder of replays  ·  Ctrl+Q quit  ·  F1 this list",
            ("Replay", GOLD),
            "Space play/pause  ·  ← → seek 5 s (Shift: 30 s)  ·  Home/End start/end  ·  , . speed  ·  [ ] note scroll",
            "L loop: start, end, off  ·  I Issues tab  ·  D Deep tab  ·  ↑↓ Enter (Deep and Pattern tabs) pick one and go there  ·  P this player's profile  ·  Esc back  ·  Q quit",
            ("Profile", GOLD),
            "Tab next tab  ·  Ctrl+F or / search replays  ·  S sort  ·  ↑↓ Enter pick a replay, a pattern or (Deep tab) a place  ·  Delete remove  ·  "
            "B rebuild playstyle data",
            ("Drop a .osr on the window to open it, or a folder to add its replays.", DIM_TEXT),
        ], [Button("Close", lambda: None, primary=True)]))

    def about_dialog(self):
        self.dialogs.append(MessageDialog("Taiko Replay Analyzer", [
            f"Version {VERSION}",
            "Watch and analyze osu!taiko replays: timing, hands, playstyle and weak patterns.",
            (f"Your data: {data_dir()}", DIM_TEXT),
            (f"Beatmaps: {' and '.join(str(f) for f in self.map_folders) or 'no folder set'}", DIM_TEXT)]))

    # ── new replays in the osu! folders ────────────────────────────────

    def watch_folders(self) -> list[Path]:
        return saved_folders(self.songs_folder, self.lazer_folder)

    def check_new_replays(self, wait: bool = False, manual: bool = False):
        """
        Look for new replays on a thread (wait: right here). The first automatic look
        only sets a checkpoint, so old replays aren't offered; a manual one before it
        looks at every replay in the folders.
        """
        if self._watching is not None and self._watching.is_alive():
            return
        self._last_watch = pygame.time.get_ticks()
        folders = self.watch_folders()
        if manual and not folders:
            self.toast("No osu! replay folder found: set your beatmap folders (Tools)", DIM_TEXT)
            return
        checked = cfg.get("replays_checked")
        if not checked and not manual:
            cfg.set("replays_checked", str(time.time()))
            return
        since = max(float(checked or 0), self._inbox_newest)
        self._watch_manual = manual

        def look():
            pm = ProfileManager()
            # Not before there's a checkpoint: Tools → Get my replays is for the old ones
            kept = new_in_store(self.songs_folder, self.lazer_folder, since) if since else []
            self._watch_result = new_replays(folders, since, pm.replay_md5s(), kept, pm.usernames())
        self._watch_result = None
        self._watching = threading.Thread(target=look, daemon=True)
        self._watching.start()
        if wait:
            self._watching.join()
            self._take_watch_result()

    def _take_watch_result(self):
        result, self._watch_result = getattr(self, "_watch_result", None), None
        if result is None:
            return
        found, newest = result
        known = {p for p, _ in self.inbox}
        self.inbox += [(p, r) for p, r in found if p not in known]
        self._inbox_newest = max(self._inbox_newest, newest)
        if getattr(self, "_watch_manual", False) and not self.inbox:
            self.toast("No new replays in " + " or ".join(f.name for f in self.watch_folders()), DIM_TEXT)
        self._watch_manual = False

    def _handled_inbox(self):
        """The new replays were added or ignored: don't offer them again, even after a restart."""
        cfg.set("replays_checked", str(max(float(cfg.get("replays_checked") or 0), self._inbox_newest)))
        self.inbox = []

    def inbox_dialog(self):
        lines = [(f"{r.player_name}:  {p.stem}", TEXT_COL) for p, r in self.inbox[-10:]]
        if len(self.inbox) > 10:
            lines.insert(0, (f"… and {len(self.inbox) - 10} older", DIM_TEXT))
        paths = [p for p, _ in self.inbox]

        def add_all():
            self.add_replays(paths, summary=False, on_done=self._handled_inbox)

        def open_newest():
            path = paths[-1]
            self.inbox = self.inbox[:-1]
            if not self.inbox:
                self._handled_inbox()
            self.open_path(str(path))
        self.dialogs.append(MessageDialog(
            f"{len(paths)} new replay{'s' if len(paths) != 1 else ''} in your osu! folder", lines, [
                Button("Ignore", self._handled_inbox), Button("Open newest", open_newest),
                Button("Add all", add_all, primary=True)]))

    # ── jobs ───────────────────────────────────────────────────────────

    def run_job(self, job: Job, quiet: bool = False):
        """Start a job; its progress box shows unless quiet (then only the top bar shows it)."""
        self.jobs.append(job.start())
        if not quiet:
            self.dialogs.append(ProgressDialog(job))

    def _finish_jobs(self):
        for job in [j for j in self.jobs if j.finished]:
            self.jobs.remove(job)
            for d in self.dialogs:
                if isinstance(d, ProgressDialog) and d.job is job:
                    d.close()
            if job.error is not None:
                self.dialogs.append(MessageDialog(f"{job.title}: failed", [str(job.error)], None))
            elif job.cancelled:
                self.toast(f"{job.title}: cancelled", DIM_TEXT)
            elif job.on_done is not None:
                job.on_done(job.result)

    # ── input ──────────────────────────────────────────────────────────

    def _shortcut(self, event) -> bool:
        ctrl = event.mod & pygame.KMOD_CTRL
        keys = {pygame.K_o: self.open_replay_dialog, pygame.K_f: self.recent_replays_dialog,
                pygame.K_n: lambda: self.check_new_replays(manual=True),
                pygame.K_p: self.switch_profile_dialog, pygame.K_i: self.mass_add_dialog, pygame.K_g: self.get_replays, pygame.K_q: self.quit}
        if ctrl and event.key in keys:
            keys[event.key]()
            return True
        if event.key == pygame.K_F1:
            self.shortcuts_dialog()
            return True
        return False

    def _menu_event(self, event) -> bool:
        """The top bar and an open menu; True if the event was theirs."""
        if event.type == pygame.KEYDOWN and self.open_menu is not None:
            if event.key == pygame.K_ESCAPE:
                self.open_menu = None
            elif event.key in (pygame.K_LEFT, pygame.K_RIGHT):
                self.open_menu = (self.open_menu + (1 if event.key == pygame.K_RIGHT else -1)) % len(self.menus)
            return True
        if event.type == pygame.MOUSEMOTION and self.open_menu is not None:
            for rect, i in self.menu_rects:   # slide between open menus
                if rect.collidepoint(event.pos):
                    self.open_menu = i
            return False
        if event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
            return False
        if self.open_menu is not None:
            for rect, item in self.item_rects:
                if rect.collidepoint(event.pos):
                    if item.action is not None and item.enabled():
                        self.open_menu = None
                        item.action()
                    return True
        for rect, i in self.menu_rects:
            if rect.collidepoint(event.pos):
                self.open_menu = None if self.open_menu == i else i
                return True
        if self.inbox_rect and self.inbox_rect.collidepoint(event.pos):
            self.open_menu = None
            if self.inbox:
                self.inbox_dialog()
            else:
                self.check_new_replays(manual=True)
            return True
        if self.switcher_rect and self.switcher_rect.collidepoint(event.pos):
            self.open_menu = None
            self.switch_profile_dialog()
            return True
        if self.open_menu is not None:   # a click anywhere else closes the menu
            self.open_menu = None
            return True
        return event.pos[1] < self.bar_h

    def handle_event(self, event):
        if event.type == pygame.QUIT:
            self.running = False
            return
        if event.type in REPAINT_EVENTS:
            self._repaint()
        if event.type in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            self.mouse = event.pos
        if self.dialogs:
            if event.type == pygame.DROPFILE and not isinstance(self.dialogs[-1], InputDialog):
                return
            self.dialogs[-1].handle_event(self, event)
            return
        if event.type == pygame.DROPFILE:
            self.open_path(event.file)
            return
        if event.type == pygame.KEYDOWN and self._shortcut(event):
            return
        if self._menu_event(event):
            return
        self._screen_event(event)

    def _screen_event(self, event):
        if event.type in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            d = dict(event.dict)
            d["pos"] = (event.pos[0], event.pos[1] - self.bar_h)
            event = pygame.event.Event(event.type, d)
        screen = self.screen
        if isinstance(screen, Viewer):
            if not screen.handle_event(event):
                quit_key = event.type == pygame.KEYDOWN and event.key == pygame.K_q
                if quit_key:
                    self.running = False
                elif self.profile is not None:
                    self.show_profile(self.profile)
                else:
                    self.show_home()
        elif isinstance(screen, ProfileViewer):
            screen.handle_event(event)
            if not screen._running:
                screen._running = True
                if screen.window_closed:
                    self.running = False
                elif screen._result is not None:
                    self.open_record(screen._result, screen._result_at)
                    screen._result = screen._result_at = None
                elif self.loaded is not None:
                    self.back_to_replay()
        elif isinstance(screen, CompareScreen) and event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            if self.profile is not None:
                self.show_profile(self.profile)
            else:
                self.show_home()
        elif screen is not None:
            screen.handle_event(event)

    # ── frame ──────────────────────────────────────────────────────────

    def _repaint(self):
        """Draw everything in the next frame, not just what changed."""
        self._bar_shown = None
        self._shaded = None
        if isinstance(self.screen, Viewer):
            self.screen.invalidate()

    def _take_window_surface(self):
        """
        The window gets a new, blank surface when it's resized. Only flip() and
        get_surface() notice; update(rects) would go on showing nothing.
        """
        self.display = pygame.display.get_surface()
        if self.display._pixels_address != self._display_pixels:
            self._display_pixels = self.display._pixels_address
            self._repaint()

    def _looking(self) -> bool:
        return self._watching is not None and self._watching.is_alive()

    def _bar_key(self) -> tuple:
        return (self.display.get_size(), self.mouse if self.mouse[1] < self.bar_h else None, self.open_menu,
                self.profile["display_name"] if self.profile else None, len(self.inbox), self._looking(),
                tuple((j.title, j.done, j.total) for j in self.jobs))

    def _draw_bar(self, surf):
        w = surf.get_width()
        bh = self.bar_h
        pygame.draw.rect(surf, BAR_BG, (0, 0, w, bh))
        pygame.draw.line(surf, LINE_COL, (0, bh - 1), (w, bh - 1))
        x = self.vs(14)
        r = self.text(surf, "♦ Taiko Replay Analyzer", x, bh // 2, self.f_sm, ACCENT, "midleft")
        x = r.right + self.vs(22)
        self.menu_rects = []
        for i, (title, _) in enumerate(self.menus):
            img = self.f_sm.render(title, True, TEXT_COL)
            rect = pygame.Rect(x, 0, img.get_width() + self.vs(22), bh - 1)
            if self.open_menu == i or rect.collidepoint(self.mouse):
                pygame.draw.rect(surf, HOVER_BG, rect)
            surf.blit(img, img.get_rect(center=rect.center))
            self.menu_rects.append((rect, i))
            x = rect.right

        # Right: the profile switcher, and any running jobs
        name = self.profile["display_name"] if self.profile else "No profile"
        img = self.f_sm.render(f"Profile:  {name}  ▼", True, TEXT_COL if self.profile else DIM_TEXT)
        self.switcher_rect = pygame.Rect(0, self.vs(4), img.get_width() + self.vs(24), bh - self.vs(9))
        self.switcher_rect.right = w - self.vs(10)
        hover = self.switcher_rect.collidepoint(self.mouse)
        pygame.draw.rect(surf, HOVER_BG if hover else PANEL_BG, self.switcher_rect, border_radius=self.vs(5))
        pygame.draw.rect(surf, LINE_COL, self.switcher_rect, 1, border_radius=self.vs(5))
        surf.blit(img, img.get_rect(center=self.switcher_rect.center))
        jx = self.switcher_rect.left - self.vs(10)
        n = len(self.inbox)
        looking = self._looking()
        text = (f"↓ {n} new replay{'s' if n != 1 else ''}" if n
                else "↓ Looking for replays…" if looking else "↓ Check for new replays")
        img = self.f_sm.render(text, True, (14, 16, 24) if n else DIM_TEXT if looking else TEXT_COL)
        self.inbox_rect = pygame.Rect(0, self.vs(4), img.get_width() + self.vs(22), bh - self.vs(9))
        self.inbox_rect.right = jx
        hover = self.inbox_rect.collidepoint(self.mouse)
        if n:
            pygame.draw.rect(surf, (255, 220, 110) if hover else GOLD, self.inbox_rect, border_radius=self.vs(5))
        else:
            pygame.draw.rect(surf, HOVER_BG if hover else PANEL_BG, self.inbox_rect, border_radius=self.vs(5))
            pygame.draw.rect(surf, LINE_COL, self.inbox_rect, 1, border_radius=self.vs(5))
        surf.blit(img, img.get_rect(center=self.inbox_rect.center))
        jx = self.inbox_rect.left - self.vs(10)
        jx -= self.vs(6)
        for job in self.jobs:
            pct = f"  {job.done * 100 // job.total}%" if job.total else ""
            r = self.text(surf, self.fit(f"● {job.title}{pct}", self.vs(420), self.f_xs), jx, bh // 2, self.f_xs,
                          GOLD, "midright")
            jx = r.left - self.vs(16)

    def _draw_menu(self, surf):
        self.item_rects = []
        if self.open_menu is None:
            return
        title_rect = self.menu_rects[self.open_menu][0]
        items = self.menus[self.open_menu][1]
        row_h, sep_h = self.vs(32), self.vs(11)
        width = max(self.f_sm.size(it.label)[0] + self.f_xs.size(it.shortcut)[0] for it in items) + self.vs(70)
        height = sum(sep_h if it.action is None else row_h for it in items) + self.vs(10)
        panel = pygame.Rect(title_rect.x, self.bar_h, width, height)
        pygame.draw.rect(surf, MENU_BG, panel, border_bottom_left_radius=self.vs(8),
                         border_bottom_right_radius=self.vs(8))
        pygame.draw.rect(surf, LINE_COL, panel, 1, border_bottom_left_radius=self.vs(8),
                         border_bottom_right_radius=self.vs(8))
        y = panel.y + self.vs(5)
        for it in items:
            if it.action is None:
                pygame.draw.line(surf, LINE_COL, (panel.x + self.vs(10), y + sep_h // 2),
                                 (panel.right - self.vs(10), y + sep_h // 2))
                y += sep_h
                continue
            rect = pygame.Rect(panel.x + self.vs(4), y, panel.w - self.vs(8), row_h)
            on = it.enabled()
            if on and rect.collidepoint(self.mouse):
                pygame.draw.rect(surf, HOVER_BG, rect, border_radius=self.vs(5))
            self.text(surf, it.label, rect.x + self.vs(12), rect.centery, self.f_sm, TEXT_COL if on else DIM_TEXT,
                      "midleft")
            if it.shortcut:
                self.text(surf, it.shortcut, rect.right - self.vs(12), rect.centery, self.f_xs, DIM_TEXT, "midright")
            self.item_rects.append((rect, it))
            y += row_h

    def _draw_toasts(self, surf):
        y = self.bar_h + self.vs(12)
        for text, _, col in self.toasts:
            img = self.f_sm.render(text, True, col)
            r = pygame.Rect(0, y, img.get_width() + self.vs(28), img.get_height() + self.vs(16))
            r.right = surf.get_width() - self.vs(16)
            pygame.draw.rect(surf, MENU_BG, r, border_radius=self.vs(8))
            pygame.draw.rect(surf, col, r, 1, border_radius=self.vs(8))
            surf.blit(img, img.get_rect(center=r.center))
            y = r.bottom + self.vs(8)

    def frame(self, dt: float) -> list[pygame.Rect]:
        """Advance and draw; returns the parts of the window that were drawn."""
        self._take_window_surface()
        self._sync_size()
        self._finish_jobs()
        self._take_watch_result()
        now = pygame.time.get_ticks()
        if now - self._last_watch >= WATCH_EVERY_MS:
            self.check_new_replays()
        self.toasts = [t for t in self.toasts if t[1] > now]
        overlays = (self.open_menu, tuple(self.toasts), bool(self.dialogs))
        if overlays != self._overlays:               # what an overlay covered comes back when it goes
            self._repaint()
        self._overlays = overlays
        screen = self.screen
        # Under a dialog the screen stands still, unless it's a replay playing: it's drawn and shaded once
        still = bool(self.dialogs) and not (isinstance(screen, Viewer) and screen.playing)
        if still and self._shaded is not None and self._shaded.get_size() == self.display.get_size() \
                and self._bar_key() == self._bar_shown:
            self.display.blit(self._shaded, (0, 0))
            return self._overlay([self.display.get_rect()])
        if self.dialogs:
            self._repaint()                          # the shade needs a fresh picture under it
        content = self.content_surface()
        drawn = [self.display.get_rect()]
        if isinstance(screen, Viewer):
            screen.screen, screen.origin = content, (0, self.bar_h)
            screen.frame(dt)
            if not (self.dialogs or self.toasts or self.open_menu is not None):
                drawn = [r.move(0, self.bar_h) for r in screen.dirty]
        elif isinstance(screen, ProfileViewer):
            screen.screen = content
            screen.frame(dt)
        elif screen is not None:
            screen.frame(content)
        key = self._bar_key()
        if key != self._bar_shown:
            self._bar_shown = key
            self._draw_bar(self.display)
            drawn.append(pygame.Rect(0, 0, self.display.get_width(), self.bar_h))
        if self.dialogs:
            shade = pygame.Surface(self.display.get_size(), pygame.SRCALPHA)
            shade.fill((0, 0, 0, 140))
            self.display.blit(shade, (0, 0))
            if still:
                self._shaded = pygame.Surface(self.display.get_size(), 0, 32, OPAQUE_MASKS)    # no alpha (Wayland)
                self._shaded.blit(self.display, (0, 0))
        return self._overlay(drawn)

    def _overlay(self, drawn: list[pygame.Rect]) -> list[pygame.Rect]:
        """The dialog, menu and messages over the screen."""
        self.dialogs = [d for d in self.dialogs if not d.closed]
        if self.dialogs:
            self.dialogs[-1].draw(self, self.display)
        self._draw_menu(self.display)
        self._draw_toasts(self.display)
        return drawn

    def _needs_frame(self, events: list) -> bool:
        """The viewer decides itself what to draw; other screens only change after input or background work."""
        tick = pygame.time.get_ticks() // IDLE_REDRAW_MS
        due = tick != self._idle_tick
        self._idle_tick = tick
        if due or self.jobs or isinstance(self.screen, Viewer):
            return True
        if (isinstance(self.screen, ProfileViewer) and not self.dialogs and self.open_menu is None
                and all(e.type == pygame.MOUSEMOTION for e in events)):
            return self.screen.hover_changed or self._bar_key() != self._bar_shown
        return bool(events)

    def run(self, replay: str | None = None, profile_name: str | None = None, mass_add: bool = False,
            at_ms: float | None = None):
        """Open the starting screen, then run until quit."""
        start = (self.pm.find_profile(profile_name) if profile_name
                 else self.pm.find_profile(cfg.get("last_profile")) if cfg.get("last_profile") else None)
        if start is not None:
            self.show_profile(start)
        else:
            self.show_home()
        if replay:
            self.open_path(replay, at_ms=at_ms)
        if mass_add:
            self.mass_add_dialog()
        if not replay and not mass_add and not self.pm.list_profiles():
            self.welcome_dialog()
        while self.running:
            dt = self.clock.tick(FPS) / 1000.0
            events = pygame.event.get()
            for event in events:
                self.handle_event(event)
                if not self.running:
                    break
            if self.running and self._needs_frame(events):
                drawn = self.frame(dt)
                if drawn:
                    pygame.display.update(drawn)
        self._leave_viewer()
