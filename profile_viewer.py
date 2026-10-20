"""Full-screen profile overview — aggregated stats + replay list + pattern analysis."""
import math
from dataclasses import dataclass
from pathlib import Path
from collections import Counter

import statistics

import pygame
import pygame.gfxdraw

from ui_common import sysfont as _sysfont_base, FONT_PREF as _FONT_PREF, draw_colour_pattern
from classifier import label as playstyle_label, CEILING_MIN_PAIRS_PLAYER
from problems import (compare_to_peers, find_weak_zones, window_non300_rate,
                      MIN_PEERS, WEAK_FIRST_MS, WEAK_LAST_MS, WEAK_STEP_MS, WEAK_WINDOW_MS)
from profile import ProfileManager, buildable_md5s, playstyle_for
from pattern_stats import (Breakdown, describe, find_pattern_weakness, hand_breakdown,
                           POSITION_CAP, PATTERN_PEER_MIN_EXPECTED, START)


def _sysfont(size: int, bold: bool = False) -> pygame.font.Font:
    return _sysfont_base(_FONT_PREF, size, bold=bold)

BASE_W, BASE_H = 1920, 1080

# ── Palette (matches viewer.py) ────────────────────────────────────────
BG        = (12,  14,  22)
PANEL_BG  = (18,  20,  30)
LINE_COL  = (40,  44,  65)
TEXT_COL  = (210, 215, 235)
DIM_TEXT  = (100, 108, 140)
GOLD      = (255, 200,  60)
H300_COL  = (100, 220, 120)
H100_COL  = (255, 200,  60)
MISS_COL  = (255,  80,  80)
ACCENT    = ( 80, 160, 255)
DON_COL   = (255,  75,  75)
KAT_COL   = ( 90, 160, 255)
DON_BIG   = (255,  90,  90)
KAT_BIG   = ( 50, 200, 255)

TAB_H     = 36
_TABS     = ["Overview", "Patterns", "Playstyle", "Progress", "Search"]
PROGRESS_TAB = 3
SEARCH_TAB = 4
PROGRESS_PERIODS = 12   # half-years shown on the Progress tab, the latest ones
PATTERN_ROWS = 8   # weak spots listed on the Patterns tab


MOD_WORDS = {"nm", "ez", "nf", "ht", "hr", "sd", "pf", "dt", "nc", "hd", "fl", "rx", "so"}
# search filters: field name → replay record key
FILTER_FIELDS = {"acc": "accuracy", "ur": "ur", "miss": "nmiss", "combo": "max_combo",
                 "score": "score", "100": "n100"}
_OPS = (">=", "<=", ">", "<", "=")


def _mods_set(mods: str) -> set[str]:
    parts = {m.lower() for m in (mods or "").split("+") if m}
    if "nc" in parts:
        parts.add("dt")
    return parts or {"nm"}


def _filter(word: str) -> tuple[str, str, float] | None | bool:
    """(record key, operator, value) for a word like acc>99; False if it's a filter that isn't finished."""
    for name, key in FILTER_FIELDS.items():
        for op in _OPS:
            if word.startswith(name + op):
                try:
                    return key, op, float(word[len(name) + len(op):])
                except ValueError:
                    return False
    return None


def replay_matches(rec: dict, query: str, style: str | None = None, off: bool = False) -> bool:
    """
    Every word of the query matches the replay:
      - a mod (hd, dt, nm …): the replay has that mod (nc counts as dt)
      - acc>99, ur<100, miss=0, combo>=1000, score>…, 100<10: a number filter (>, <, >=, <=, =)
      - fc: no misses · off: played off-style
      - anything else: part of the map title, date, mods or playstyle
    """
    haystack = " ".join((rec.get("beatmap_title", ""), rec.get("mods", ""), rec.get("date", ""),
                         style or "")).lower()
    for word in query.lower().split():
        if word in MOD_WORDS:
            ok = word in _mods_set(rec.get("mods", ""))
        elif word == "fc":
            ok = rec.get("nmiss", 0) == 0
        elif word == "off":
            ok = off
        elif (f := _filter(word)) is not None:
            if f is False:
                continue   # still being typed
            key, op, value = f
            v = rec.get(key)
            ok = isinstance(v, (int, float)) and {
                ">": v > value, "<": v < value, ">=": v >= value, "<=": v <= value, "=": v == value}[op]
        else:
            ok = word in haystack
        if not ok:
            return False
    return True


def toggle_token(query: str, token: str) -> str:
    """The query with the word added, or removed if it's already there (any case)."""
    words = query.split()
    kept = [w for w in words if w.lower() != token.lower()]
    return " ".join(kept if len(kept) < len(words) else words + [token])


SORTS = ["Date", "Accuracy", "UR", "Misses", "Playstyle", "Mods"]
# Sorts on a number: (record key, best first is highest)
_NUMBER_SORTS = {"Accuracy": ("accuracy", True), "UR": ("ur", False), "Misses": ("nmiss", False)}


def mods_key(mods: str) -> tuple[int, str]:
    """No mods first, then fewer mods before more, then by name."""
    n = 0 if mods in ("", "NM") else mods.count("+") + 1
    return n, mods


def sort_replays(replays: list[dict], sort: str, styles: dict[str, str | None],
                 reverse: bool = False) -> list[dict]:
    """
    Newest first; by accuracy, UR or misses, best first; or by playstyle / mod
    combination, newest first inside each. reverse flips the order, but replays
    without the value stay last.
    """
    out = sorted(replays, key=lambda r: r.get("date", ""), reverse=not reverse)
    if sort == "Playstyle":   # replays without a stored style last
        out.sort(key=lambda r: ((s := styles.get(r.get("replay_md5", ""))) is None, s or ""))
    elif sort == "Mods":
        out.sort(key=lambda r: mods_key(r.get("mods", "")))
    elif sort in _NUMBER_SORTS:
        key, high_first = _NUMBER_SORTS[sort]
        sign = -1 if high_first != reverse else 1

        def value(r):
            v = r.get(key)
            missing = not isinstance(v, (int, float)) or (v <= 0 and key != "nmiss")
            return missing, 0 if missing else sign * v
        out.sort(key=value)
    if reverse and sort in ("Playstyle", "Mods"):
        out.reverse()
    return out


TREND_MIN_REPLAYS  = 3      # months with fewer replays are left out of the trend charts
RECENT_REPLAYS     = 50     # "recent" in the stat cards
COMFORT_MIN_SHARE  = 0.005  # BPM buckets below this share of all notes are faded and not ranked


def _valid(rec: dict, key: str) -> float | None:
    v = rec.get(key)
    return v if isinstance(v, (int, float)) and v > 0 else None   # UR 0: not measured


def nice_step(raw: float) -> float:
    """The smallest 1/2/2.5/5 × 10^k step at least raw: round numbers for chart gridlines."""
    mag = 10 ** math.floor(math.log10(raw))
    return next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)


def monthly_trend(replays: list[dict], key: str,
                  min_replays: int = TREND_MIN_REPLAYS) -> list[tuple[str, float, int]]:
    """(YYYY-MM, median value, replays) per month, oldest first."""
    months: dict[str, list[float]] = {}
    for r in replays:
        v, date = _valid(r, key), r.get("date", "")
        if v is not None and len(date) >= 7:
            months.setdefault(date[:7], []).append(v)
    return [(m, statistics.median(vs), len(vs)) for m, vs in sorted(months.items())
            if len(vs) >= min_replays]


def recent_median(replays: list[dict], key: str, n: int) -> float | None:
    """Median of `key` over the newest n replays that have it."""
    vals = [v for r in sorted(replays, key=lambda r: r.get("date", ""), reverse=True)
            if (v := _valid(r, key)) is not None][:n]
    return statistics.median(vals) if vals else None


def comfort_extremes(bpm_data: list[dict], n: int, min_total: float) -> tuple[list[dict], list[dict]]:
    """The n most and least comfortable BPM buckets with at least min_total notes; no bucket in both."""
    ranked = sorted((d for d in bpm_data if d["total"] >= min_total), key=lambda d: -d["comfort"])
    best = ranked[:n]
    worst = [d for d in ranked[::-1] if d not in best][:n]
    return best, worst


def short_mods(mods: str) -> str:
    """Mods as players write them: NC implies DT, PF implies SD; no mods is NM."""
    parts = [m for m in (mods or "").split("+") if m]
    if "NC" in parts and "DT" in parts:
        parts.remove("DT")
    if "PF" in parts and "SD" in parts:
        parts.remove("SD")
    return "".join(parts) or "NM"


def mods_summary(replays: list[dict]) -> list[tuple[str, int, float]]:
    """(mods, replays, median accuracy) per mod combination, most played first."""
    accs: dict[str, list[float]] = {}
    for r in replays:
        accs.setdefault(short_mods(r.get("mods", "")), []).append(r.get("accuracy") or 0.0)
    return sorted(((m, len(a), statistics.median(a)) for m, a in accs.items()),
                  key=lambda t: (-t[1], t[0]))


def map_key(rec: dict) -> str:
    return rec.get("beatmap_md5") or rec.get("beatmap_title", "")


@dataclass(frozen=True)
class ListRow:
    """A row of the replay list: a replay, or the collapsible header of a map played more than once."""
    rec: dict | None = None              # the replay; None for a map header
    key: str = ""                        # map header: map_key of its replays
    replays: tuple[dict, ...] = ()       # map header: the map's replays, in list order
    nested: bool = False                 # a replay shown inside an expanded map


def list_rows(replays: list[dict], expanded: set[str]) -> list[ListRow]:
    """Group sorted replays by map. Maps keep the order of their first replay; one-replay maps aren't grouped."""
    groups: dict[str, list[dict]] = {}
    for r in replays:
        groups.setdefault(map_key(r), []).append(r)
    rows = []
    for key, recs in groups.items():
        if len(recs) == 1:
            rows.append(ListRow(rec=recs[0]))
            continue
        rows.append(ListRow(key=key, replays=tuple(recs)))
        if key in expanded:
            rows += [ListRow(rec=r, nested=True) for r in recs]
    return rows


class ProfileViewer:
    """
    Full-screen profile overview.
    run() blocks until ESC or replay selected.
    Returns a replay record dict (with osr_path/osu_path) or None.
    """

    def __init__(self, profile: dict, songs_folder: Path,
                 screen: pygame.Surface):
        self.profile      = profile
        self.songs_folder = songs_folder
        self.screen       = screen
        self._scroll      = 0
        self._hovered     = -1
        self._active_tab  = 0
        self._tab_rects   = []
        self._running     = True
        self._result      = None
        self.window_closed = False   # the window was closed: exit, don't go back to a replay
        self.on_rebuild = None       # set by an app to run [B] rebuilds itself
        self.on_remove = None        # set by an app: Delete on a replay row asks to remove it
        self.on_compare = None       # set by an app: a map's "compare" link compares two of its plays
        self._compare_rects: list = []   # (rect, the map's replays) of the compare links drawn
        self._rebuild_rect = None    # the build status, clickable when there's something to rebuild

        w, h = screen.get_size()
        self._s = min(w / BASE_W, h / BASE_H)
        self._build_fonts()

        pm = ProfileManager()
        self._bpm_data    = pm.aggregated_bpm_acc(profile, min_total=5)
        self._load_playstyle()
        self._files_ok: dict = {}   # replay → its files exist
        self._replays     = sorted(profile.get("replays", []),
                                   key=lambda r: r.get("date", ""), reverse=True)
        chrono            = sorted(profile.get("replays", []),
                                   key=lambda r: r.get("date", ""))
        self._trends      = {k: monthly_trend(chrono, k) for k in ("accuracy", "ur")}
        # The Overview's numbers, computed once (thousands of replays are too many per frame)
        dates = [r["date"] for r in chrono if r.get("date")]
        self._summary = (f"{dates[0][:4]}–{dates[-1][:4]}" if dates else "",
                         *(recent_median(self._replays, key, n) for key in ("accuracy", "ur")
                           for n in (RECENT_REPLAYS, len(self._replays))))
        self._mods        = mods_summary(self._replays)
        self._extremes    = comfort_extremes(self._bpm_data, 4, self._comfort_min_total())
        self._mouse       = (-1, -1)
        self._overview_links: list = []   # (rect, replay) of the Overview's recent replays
        self._row_h       = None
        # The replay list lives on the Search tab: every replay, or the ones matching the query
        self._search        = ""
        self._search_active = False
        self._search_rect   = None
        self._skip_text     = ""     # the "/" that opened the search arrives as text too
        self._sort          = 0      # index into SORTS
        self._sort_reverse  = False
        self._chip_rects: list = []    # (rect, query word) of the filter chips drawn this frame
        self._header_rects: list = []  # (rect, sort) of the clickable column headings
        self._clear_rect    = None     # the search box's clear button
        self._visible_rows  = 1        # list rows that fit, set when drawn
        self._sort_rects: list = []   # the "Sort" labels drawn this frame
        self._expanded: set[str] = set()   # map_keys of the open map groups
        self._list_area     = None   # rect of the replay list's rows, set when drawn
        self._refresh_list()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _build_fonts(self):
        s = self._s
        self.f_xs  = _sysfont(max(11, int(13 * s)))
        self.f_sm  = _sysfont(max(14, int(16 * s)))
        self.f_md  = _sysfont(max(16, int(20 * s)))
        self.f_lg  = _sysfont(max(18, int(26 * s)), bold=True)
        self.f_xl  = _sysfont(max(22, int(36 * s)), bold=True)

    def vx(self, x): return int(x * self.screen.get_width()  / BASE_W)
    def vy(self, y): return int(y * self.screen.get_height() / BASE_H)
    def vs(self, v): return max(1, int(v * self._s))

    def _txt(self, surf, text, x, y, font=None, color=TEXT_COL, anchor="topleft"):
        font = font or self.f_md
        img  = font.render(str(text), True, color)
        rect = img.get_rect(**{anchor: (x, y)})
        surf.blit(img, rect)
        return rect

    def _aa_circle(self, surf, cx, cy, r, color):
        if r < 1: return
        pygame.gfxdraw.aacircle(surf, cx, cy, r, color)
        pygame.gfxdraw.filled_circle(surf, cx, cy, r, color)

    # ------------------------------------------------------------------
    # Event loop
    # ------------------------------------------------------------------

    def handle_event(self, event):
        """One input event. Sets _running False when done: _result is the replay to open, or None."""
        if event.type == pygame.QUIT:
            self.window_closed = True
            self._running = False
        elif event.type == pygame.KEYDOWN:
            self._handle_key(event)
        elif event.type == pygame.TEXTINPUT and self._search_active:
            self._type(event.text)
        elif event.type == pygame.MOUSEMOTION:
            self._handle_mouse_move(event.pos)
        elif event.type == pygame.MOUSEBUTTONDOWN:
            self._handle_click(event.pos, event.button)
        elif event.type == pygame.MOUSEWHEEL:
            if self._active_tab == SEARCH_TAB:
                self._scroll = max(0, self._scroll - event.y * 2)

    def frame(self, dt_real: float = 0.0):
        """Draw one frame (no display flip)."""
        self._sync_size()
        self._draw(self.screen)

    def _sync_size(self):
        """Follow the window size (polled: SDL's Wayland driver sends no WINDOWRESIZED)."""
        w, h = self.screen.get_size()
        s = min(w / BASE_W, h / BASE_H)
        if s != self._s:
            self._s = s
            self._build_fonts()

    def _load_playstyle(self):
        """Stored playstyle profile (spec §5.2), peer findings (§5.6/§5.7), pattern weakness (§8.1)."""
        own, peers = playstyle_for(self.profile["display_name"])
        self._stored = own
        # Replays added or removed since the stored data was built
        buildable = buildable_md5s(self.profile)
        built = own.replay_md5s if own is not None else frozenset()
        self._stale = (len(buildable - built), len(built - buildable))
        self._peers  = {name: e.profile for name, e in peers.items()}
        self._pattern_peers = {name: e.patterns for name, e in peers.items()
                               if e.patterns is not None}
        if own is not None:
            self._findings = (find_weak_zones(own.profile, self._peers)
                              + compare_to_peers(own.profile, self._peers))
        else:
            self._findings = []
        self._pattern_findings = (find_pattern_weakness(own.patterns, self._pattern_peers)
                                  if own is not None and own.patterns is not None else [])

    def _type(self, text: str):
        if self._skip_text and text == self._skip_text:
            self._skip_text = ""
            return
        self._skip_text = ""
        self._set_search(self._search + text)

    def _set_search(self, text: str):
        self._search = text
        self._refresh_list()
        self._scroll, self._hovered = 0, -1

    def _replay_styles(self) -> dict[str, str | None]:
        return self._stored.replay_styles if self._stored is not None else {}

    def _refresh_list(self):
        """_shown: the replays matching the search (all of them if it's empty), in sort order. _rows: them grouped by map."""
        styles = self._replay_styles()
        off = self._stored.off_style if self._stored is not None else frozenset()
        matching = [r for r in self._replays
                    if replay_matches(r, self._search, styles.get(md5 := r.get("replay_md5", "")), md5 in off)]
        self._shown = sort_replays(matching, SORTS[self._sort], styles, self._sort_reverse)
        self._rows  = list_rows(self._shown, self._expanded)
        accs = [a for r in matching if (a := _valid(r, "accuracy")) is not None]
        urs = [u for r in matching if (u := _valid(r, "ur")) is not None]
        parts = [f"{len(matching):,} of {len(self._replays):,} replays" if self._search.strip()
                 else f"{len(self._replays):,} replays"]
        if accs:
            parts.append(f"median {statistics.median(accs):.2f}%")
        if urs:
            parts.append(f"UR {statistics.median(urs):.1f}")
        parts.append(f"{sum(1 for r in matching if r.get('nmiss', 0) == 0):,} full combos")
        self._shown_summary = "  ·  ".join(parts)

    def _cycle_sort(self):
        self._set_sort(SORTS[(self._sort + 1) % len(SORTS)])

    def _set_sort(self, sort: str):
        """Sort by `sort`; choosing the current sort again reverses it."""
        i = SORTS.index(sort)
        self._sort_reverse = not self._sort_reverse if i == self._sort else False
        self._sort = i
        self._refresh_list()
        self._scroll, self._hovered = 0, -1

    def _select(self, idx: int):
        """Highlight list row idx (keyboard), scrolling it into view."""
        if not self._rows:
            return
        idx = max(0, min(len(self._rows) - 1, idx))
        self._hovered = idx
        if idx < self._scroll:
            self._scroll = idx
        elif idx >= self._scroll + self._visible_rows:
            self._scroll = idx - self._visible_rows + 1

    def _open_search(self):
        self._active_tab = SEARCH_TAB
        self._search_active = True

    def _over_list(self, pos) -> bool:
        return (self._active_tab == SEARCH_TAB and self._list_area is not None
                and self._list_area.collidepoint(pos))

    def _handle_search_key(self, event) -> bool:
        """Keys while the search box has focus; True if the key was used."""
        if event.key == pygame.K_ESCAPE:
            if self._search:
                self._set_search("")
            else:
                self._search_active = False
        elif event.key == pygame.K_BACKSPACE:
            ctrl = event.mod & pygame.KMOD_CTRL
            self._set_search("" if ctrl else self._search[:-1])
        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if 0 <= self._hovered < len(self._rows):
                self._activate_row(self._hovered)
            elif self._shown:
                self._open_replay(self._shown[0])
        else:
            return event.key not in (pygame.K_UP, pygame.K_DOWN, pygame.K_PAGEUP, pygame.K_PAGEDOWN,
                                     pygame.K_HOME, pygame.K_END, pygame.K_DELETE, pygame.K_TAB)   # typing: TEXTINPUT
        return True

    def _handle_key(self, event):
        ctrl = event.mod & pygame.KMOD_CTRL
        if (ctrl and event.key == pygame.K_f) or (event.key == pygame.K_SLASH and not self._search_active):
            self._skip_text = "" if ctrl else "/"
            self._open_search()
            return
        if self._search_active and self._handle_search_key(event):
            return
        if event.key == pygame.K_ESCAPE:
            self._running = False
        elif self._active_tab == SEARCH_TAB and event.key in (
                pygame.K_UP, pygame.K_DOWN, pygame.K_PAGEUP, pygame.K_PAGEDOWN, pygame.K_HOME, pygame.K_END):
            page = max(1, self._visible_rows - 1)
            step = {pygame.K_UP: -1, pygame.K_DOWN: 1, pygame.K_PAGEUP: -page, pygame.K_PAGEDOWN: page}
            if event.key == pygame.K_HOME:
                self._select(0)
            elif event.key == pygame.K_END:
                self._select(len(self._rows) - 1)
            else:
                self._select(max(0, self._hovered) + step[event.key] if self._hovered >= 0 else 0)
        elif event.key in (pygame.K_UP, pygame.K_DOWN):
            self._scroll = max(0, self._scroll + (-3 if event.key == pygame.K_UP else 3))
        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if 0 <= self._hovered < len(self._rows):
                self._activate_row(self._hovered)
        elif event.key == pygame.K_s:
            self._cycle_sort()
        elif (event.key == pygame.K_DELETE and self._active_tab == SEARCH_TAB and self.on_remove is not None
              and 0 <= self._hovered < len(self._rows) and self._rows[self._hovered].rec is not None):
            self.on_remove(self._rows[self._hovered].rec)
        elif event.key == pygame.K_TAB:
            self._active_tab = (self._active_tab + 1) % len(_TABS)
            self._scroll = 0
            self._search_active = self._active_tab == SEARCH_TAB
        elif event.key == pygame.K_b and self._active_tab in (1, 2, PROGRESS_TAB) and self.on_rebuild is not None:
            self.on_rebuild()          # the app runs it in the background

    def _handle_mouse_move(self, pos):
        """Hover over the replay list (Search tab) and the Overview's charts."""
        self._mouse = pos
        self._hovered = -1
        if self._over_list(pos) and self._row_h:
            idx = (pos[1] - self._list_area.y) // self._row_h + self._scroll
            self._hovered = idx if 0 <= idx < len(self._rows) else -1

    def _handle_click(self, pos, button):
        if button == 1:
            if (self._rebuild_rect is not None and self._rebuild_rect.collidepoint(pos)
                    and self._active_tab in (1, 2, PROGRESS_TAB)):
                self.on_rebuild()
                return
            if self._active_tab == SEARCH_TAB:
                for rect, recs in self._compare_rects:
                    if rect.collidepoint(pos):
                        self.on_compare([r for r in recs if self._has_files(r)])
                        return
                if self._clear_rect and self._clear_rect.collidepoint(pos):
                    self._set_search("")
                    self._search_active = True
                    return
                for rect, word in self._chip_rects:
                    if rect.collidepoint(pos):
                        self._set_search(toggle_token(self._search, word))
                        return
                for rect, sort in self._header_rects:
                    if rect.collidepoint(pos):
                        self._set_sort(sort)
                        return
            self._search_active = bool(self._search_rect and self._search_rect.collidepoint(pos))
            if self._search_active:
                return
            if any(r.collidepoint(pos) for r in self._sort_rects):
                self._cycle_sort()
                return
            for i, r in enumerate(self._tab_rects):
                if r.collidepoint(pos):
                    self._active_tab = i
                    self._scroll = 0
                    self._search_active = i == SEARCH_TAB
                    return
            if self._active_tab == 0:
                for rect, rec in self._overview_links:
                    if rect.collidepoint(pos):
                        self._open_replay(rec)
                        return
            if 0 <= self._hovered < len(self._rows):
                self._activate_row(self._hovered)

    def _activate_row(self, idx):
        """A map header opens or closes its group; a replay row opens the replay."""
        row = self._rows[idx]
        if row.rec is not None:
            self._open_replay(row.rec)
            return
        self._expanded ^= {row.key}
        self._rows = list_rows(self._shown, self._expanded)

    def _open_replay(self, rec):
        osr, osu = rec.get("osr_path"), rec.get("osu_path")
        if osr and osu and Path(osr).exists() and Path(osu).exists():
            self._result  = rec
            self._running = False

    # ------------------------------------------------------------------
    # Master draw
    # ------------------------------------------------------------------

    def _draw(self, surf):
        w, h = surf.get_size()
        surf.fill(BG)
        self._sort_rects = []

        hdr_h = self.vs(56)
        # Header bar
        pygame.draw.rect(surf, PANEL_BG, (0, 0, w, hdr_h))
        pygame.draw.line(surf, LINE_COL, (0, hdr_h), (w, hdr_h), 1)

        name   = self.profile.get("display_name", "Unknown")
        n_reps = len(self._replays)
        dates  = [r.get("date","") for r in self._replays if r.get("date")]
        drange = f"{min(dates)} – {max(dates)}" if len(dates) >= 2 else (dates[0] if dates else "")

        self._txt(surf, name,
                  self.vs(22), hdr_h // 2, self.f_lg, TEXT_COL, anchor="midleft")
        badge = f"{n_reps} replay{'s' if n_reps != 1 else ''}  ·  {drange}"
        self._txt(surf, badge,
                  self.vs(22) + self.f_lg.size(name)[0] + self.vs(14),
                  hdr_h // 2, self.f_sm, DIM_TEXT, anchor="midleft")
        self._txt(surf, "[Tab] next tab   [Ctrl+F] search   [F1] all keys",
                  w - self.vs(16), hdr_h // 2, self.f_sm, DIM_TEXT, anchor="midright")

        # Tabs, across the full width
        tab_h = self.vs(TAB_H)
        tw    = w // len(_TABS)
        self._tab_rects = []
        for i, label in enumerate(_TABS):
            rect = pygame.Rect(i * tw, hdr_h, tw, tab_h)
            self._tab_rects.append(rect)
            active = (i == self._active_tab)
            bg     = PANEL_BG if active else BG
            pygame.draw.rect(surf, bg, rect)
            col    = TEXT_COL if active else DIM_TEXT
            self._txt(surf, label,
                      rect.centerx, rect.centery, self.f_sm, col, anchor="center")
            if active:
                pygame.draw.line(surf, ACCENT,
                                 (rect.left, rect.bottom - 1),
                                 (rect.right - 1, rect.bottom - 1), 2)
        pygame.draw.line(surf, LINE_COL, (0, hdr_h + tab_h), (w, hdr_h + tab_h), 1)

        # Tab content, full width
        pad   = self.vs(24)
        top_y = hdr_h + tab_h + self.vs(12)
        if self._active_tab == 0:
            self._draw_overview(surf, pad, top_y, w - pad * 2, h - top_y)
        elif self._active_tab == 1:
            self._draw_patterns(surf, pad, top_y, w - pad * 2, h - top_y)
        elif self._active_tab == 2:
            self._draw_playstyle(surf, pad, top_y, w - pad * 2, h - top_y)
        elif self._active_tab == PROGRESS_TAB:
            self._draw_progress(surf, pad, top_y, w - pad * 2, h - top_y)
        else:
            self._draw_search_tab(surf, pad, top_y, w - pad * 2, h - top_y)

    # ------------------------------------------------------------------
    # Overview tab
    # ------------------------------------------------------------------

    def _card(self, surf, rect, title=None, note=None) -> int:
        """A rounded panel with a small caps title; returns the y where its content starts."""
        pygame.draw.rect(surf, PANEL_BG, rect, border_radius=self.vs(8))
        pygame.draw.rect(surf, LINE_COL, rect, 1, border_radius=self.vs(8))
        if title:
            self._txt(surf, title.upper(), rect.x + self.vs(14), rect.y + self.vs(10), self.f_xs, DIM_TEXT)
        if note:
            self._txt(surf, note, rect.right - self.vs(14), rect.y + self.vs(10), self.f_xs, DIM_TEXT,
                      anchor="topright")
        return rect.y + self.vs(32 if title or note else 12)

    def _draw_build_status(self, surf, card):
        """Top right of a card: whether the stored data is up to date; a rebuild button when it isn't."""
        self._rebuild_rect = None
        new, gone = self._stale
        if self._stored is not None and not new and not gone:
            self._txt(surf, f"up to date  ·  built {self._stored.built}", card.right - self.vs(14),
                      card.y + self.vs(10), self.f_xs, DIM_TEXT, anchor="topright")
            return
        if self._stored is None:
            text = "Build playstyle data  [B]"
        else:
            changes = ([f"{new:,} new"] if new else []) + ([f"{gone:,} removed"] if gone else [])
            text = f"{' · '.join(changes)} since it was built  ·  Rebuild  [B]"
        img = self.f_sm.render(text, True, (14, 16, 24))
        r = pygame.Rect(0, 0, img.get_width() + self.vs(24), img.get_height() + self.vs(10))
        r.topright = (card.right - self.vs(12), card.y + self.vs(8))
        hover = r.collidepoint(self._mouse)
        pygame.draw.rect(surf, (255, 220, 110) if hover else GOLD, r, border_radius=r.h // 2)
        surf.blit(img, img.get_rect(center=r.center))
        if self.on_rebuild is not None:
            self._rebuild_rect = r

    def _stat_card(self, surf, rect, title, value, sub, value_col=TEXT_COL, font=None):
        y = self._card(surf, rect, title)
        self._txt(surf, self._fit(value, rect.w - self.vs(28), font or self.f_xl),
                  rect.x + self.vs(14), y - self.vs(4), font or self.f_xl, value_col)
        self._txt(surf, sub, rect.x + self.vs(14), rect.bottom - self.vs(10), self.f_xs, DIM_TEXT,
                  anchor="bottomleft")

    def _draw_overview(self, surf, x, y, avail_w, avail_h):
        self._overview_links = []
        gap = self.vs(14)
        bottom = y + avail_h - self.vs(12)

        # ── Stat cards ───────────────────────────────────────────────
        card_h = self.vs(96)
        cw = (avail_w - 3 * gap) // 4
        span, acc_now, acc_all, ur_now, ur_all = self._summary

        def vs_all(now, all_, fmt, lower_better=False):
            if now is None or all_ is None:
                return "", TEXT_COL
            better = now < all_ if lower_better else now > all_
            return (f"last {RECENT_REPLAYS}  ·  all-time median {fmt.format(all_)}",
                    H300_COL if better else (H100_COL if now != all_ else TEXT_COL))

        self._stat_card(surf, pygame.Rect(x, y, cw, card_h), "Replays", f"{len(self._replays):,}",
                        f"played {span}" if span else "")
        sub, col = vs_all(acc_now, acc_all, "{:.2f}%")
        self._stat_card(surf, pygame.Rect(x + (cw + gap), y, cw, card_h), "Accuracy",
                        "–" if acc_now is None else f"{acc_now:.2f}%", sub, col)
        sub, col = vs_all(ur_now, ur_all, "{:.1f}", lower_better=True)
        self._stat_card(surf, pygame.Rect(x + 2 * (cw + gap), y, cw, card_h), "Unstable rate",
                        "–" if ur_now is None else f"{ur_now:.1f}", sub, col)
        if self._stored is not None:
            new = self._stale[0]
            style = playstyle_label(self._stored.profile)
            sub = (f"{new:,} new replays since it was built: Playstyle tab to rebuild" if new
                   else f"from {self._stored.profile.replay_count:,} replays  ·  Playstyle tab for details")
        else:
            style, sub = "not built yet", "Playstyle tab to build it"
        r = pygame.Rect(x + 3 * (cw + gap), y, avail_w - 3 * (cw + gap), card_h)
        self._stat_card(surf, r, "Playstyle", "", sub)
        main, _, mods = style.partition(", ")
        self._txt(surf, main, r.x + self.vs(14), r.y + self.vs(28), self.f_lg, GOLD if self._stored else DIM_TEXT)
        self._txt(surf, self._fit(mods, r.w - self.vs(28), self.f_xs), r.x + self.vs(14),
                  r.y + self.vs(28) + self.f_lg.get_height(), self.f_xs, TEXT_COL)
        y += card_h + gap

        # ── BPM comfort ──────────────────────────────────────────────
        chart_h = self.vs(250)
        rect = pygame.Rect(x, y, avail_w, chart_h)
        cy = self._card(surf, rect, "Comfort by BPM",
                        "share of notes hit 300 (misses count double)  ·  faded = little data  ·  hover a bar")
        self._draw_comfort_chart(surf, x + self.vs(54), cy + self.vs(4),
                                 avail_w - self.vs(54) - self.vs(14), rect.bottom - cy - self.vs(30))
        y += chart_h + gap

        # ── Trends ───────────────────────────────────────────────────
        trend_h = self.vs(200)
        half = (avail_w - gap) // 2
        for i, (key, title, col, lower, fmt) in enumerate((
                ("accuracy", "Accuracy by month", H300_COL, False, "{:.2f}%"),
                ("ur", "Unstable rate by month", GOLD, True, "{:.1f}"))):
            r = pygame.Rect(x + i * (half + gap), y, half, trend_h)
            cy = self._card(surf, r, title, "median of the month's replays · higher is better"
                            if not lower else "median of the month's replays · lower is better")
            self._draw_trend(surf, r.x + self.vs(54), cy + self.vs(4), r.w - self.vs(68),
                             r.bottom - cy - self.vs(28), self._trends[key], col, lower, fmt)
        y += trend_h + gap

        # ── Bottom row: recent replays · mods · BPM extremes ─────────
        h = bottom - y
        if h < self.vs(120):
            return
        w1 = int(avail_w * 0.5)
        w2 = (avail_w - w1 - 2 * gap) // 2
        self._draw_recent(surf, pygame.Rect(x, y, w1, h))
        self._draw_mods(surf, pygame.Rect(x + w1 + gap, y, w2, h))
        self._draw_extremes(surf, pygame.Rect(x + w1 + w2 + 2 * gap, y, avail_w - w1 - w2 - 2 * gap, h))

    def _comfort_min_total(self) -> float:
        return COMFORT_MIN_SHARE * sum(d["total"] for d in self._bpm_data)

    @staticmethod
    def _comfort_col(comf):
        t = max(0.0, min(1.0, (comf - 70) / 30))   # 70% = red … 100% = green
        return (int(230 * (1 - t) + 70 * t), int(80 * (1 - t) + 210 * t), int(80 * (1 - t) + 110 * t))

    def _draw_comfort_chart(self, surf, x, y, w, h):
        if not self._bpm_data:
            self._txt(surf, "Not enough data yet", x + w // 2, y + h // 2, self.f_sm, DIM_TEXT, anchor="center")
            return
        min_total = self._comfort_min_total()
        solid = [d["comfort"] for d in self._bpm_data if d["total"] >= min_total] or \
                [d["comfort"] for d in self._bpm_data]
        lo = max(0, min(90, int(min(solid) // 10 * 10) - 10))

        def py(v):
            return y + h - int(h * (max(lo, v) - lo) / (100 - lo))

        for pct in range(lo, 101, 10 if 100 - lo > 30 else 5):
            gy = py(pct)
            pygame.draw.line(surf, (30, 34, 50), (x, gy), (x + w, gy), 1)
            self._txt(surf, f"{pct}%", x - self.vs(8), gy, self.f_xs, DIM_TEXT, anchor="midright")

        bpms = [d["bpm"] for d in self._bpm_data]
        b0, b1 = min(bpms), max(bpms)
        slot = w / max(1, (b1 - b0) / 10 + 1)              # one slot per 10 BPM
        bar_w = max(3, int(slot * 0.7))
        label_every = max(1, math.ceil(self.f_xs.size("000")[0] * 1.6 / slot))
        hover = None
        mx, my = self._mouse
        for d in self._bpm_data:
            i = round((d["bpm"] - b0) / 10)
            bx = x + int(i * slot + (slot - bar_w) / 2)
            top = py(d["comfort"])
            col = self._comfort_col(d["comfort"])
            if d["total"] < min_total:
                col = tuple(int(c * 0.35 + 22 * 0.65) for c in col)
            hit = pygame.Rect(bx - 1, y, bar_w + 2, h)
            if hit.collidepoint(mx, my):
                hover = (d, bx + bar_w // 2, top)
                col = tuple(min(255, c + 40) for c in col)
            pygame.draw.rect(surf, col, (bx, top, bar_w, y + h - top),
                             border_top_left_radius=self.vs(3), border_top_right_radius=self.vs(3))
            if i % label_every == 0:
                self._txt(surf, str(int(d["bpm"])), bx + bar_w // 2, y + h + self.vs(4),
                          self.f_xs, DIM_TEXT, anchor="midtop")
        if hover:
            d, hx, hy = hover
            self._tooltip(surf, hx, hy, [f"{int(d['bpm'])} BPM", f"comfort {d['comfort']:.1f}%",
                                         f"accuracy {d['acc']:.2f}%", f"{d['total']:,} notes"])

    def _tooltip(self, surf, x, y, lines):
        pad = self.vs(8)
        lh = self.f_xs.get_height() + self.vs(2)
        w = max(self.f_xs.size(t)[0] for t in lines) + 2 * pad
        h = lh * len(lines) + 2 * pad - self.vs(2)
        r = pygame.Rect(0, 0, w, h)
        r.midbottom = (x, y - self.vs(8))
        r.clamp_ip(surf.get_rect())
        pygame.draw.rect(surf, (28, 32, 48), r, border_radius=self.vs(6))
        pygame.draw.rect(surf, ACCENT, r, 1, border_radius=self.vs(6))
        for i, t in enumerate(lines):
            self._txt(surf, t, r.x + pad, r.y + pad + i * lh, self.f_xs, TEXT_COL if i else GOLD)

    def _draw_trend(self, surf, x, y, w, h, months, col, lower_better, fmt):
        if len(months) < 2:
            self._txt(surf, "Not enough data yet", x + w // 2, y + h // 2, self.f_sm, DIM_TEXT, anchor="center")
            return
        vals = sorted(v for _, v, _ in months)
        # Scale to the middle 90% of months so one odd month doesn't flatten the rest
        lo, hi = vals[len(vals) // 20], vals[-1 - len(vals) // 20]
        step = nice_step((hi - lo) / 3 or 1.0)
        lo, hi = math.floor(lo / step) * step, math.ceil(hi / step) * step
        if hi - lo < step:
            hi = lo + step

        # x follows the calendar, so gaps of months without enough replays show as gaps
        idx = [int(m[:4]) * 12 + int(m[5:7]) - 1 for m, _, _ in months]
        span = max(1, idx[-1] - idx[0])

        def pt(i, v):
            frac = (min(hi, max(lo, v)) - lo) / (hi - lo)
            return x + int((idx[i] - idx[0]) / span * w), y + int((1 - frac) * h)

        tick = lo
        while tick <= hi + step / 2:
            gy = pt(0, tick)[1]
            pygame.draw.line(surf, (30, 34, 50), (x, gy), (x + w, gy), 1)
            self._txt(surf, f"{tick:g}" + ("%" if fmt.endswith("%") else ""), x - self.vs(8), gy,
                      self.f_xs, DIM_TEXT, anchor="midright")
            tick += step
        for yr in range(idx[0] // 12 + 1, idx[-1] // 12 + 1):   # January of each year
            gx = x + int((yr * 12 - idx[0]) / span * w)
            yr = str(yr)
            pygame.draw.line(surf, (30, 34, 50), (gx, y), (gx, y + h), 1)
            if gx + self.f_xs.size(yr)[0] < x + w:
                self._txt(surf, yr, gx + self.vs(3), y + h + self.vs(4), self.f_xs, DIM_TEXT)

        pts = [pt(i, v) for i, (_, v, _) in enumerate(months)]
        fill = pygame.Surface((w + 1, h + 1), pygame.SRCALPHA)
        base = y + h
        pygame.draw.polygon(fill, (*col, 28), [(px - x, py - y) for px, py in [(pts[0][0], base)] + pts + [(pts[-1][0], base)]])
        surf.blit(fill, (x, y))
        pygame.draw.aalines(surf, col, False, pts)
        pygame.draw.lines(surf, col, False, pts, 2)
        if len(pts) <= 40:   # sparse: mark the months that have data
            for p in pts:
                self._aa_circle(surf, *p, self.vs(3), col)
        self._aa_circle(surf, *pts[-1], self.vs(4), col)

        mx, my = self._mouse
        if x - self.vs(4) <= mx <= x + w + self.vs(4) and y <= my <= y + h:
            i = min(range(len(pts)), key=lambda k: abs(pts[k][0] - mx))
            m, v, n = months[i]
            pygame.draw.line(surf, LINE_COL, (pts[i][0], y), (pts[i][0], y + h), 1)
            self._aa_circle(surf, *pts[i], self.vs(5), GOLD)
            self._tooltip(surf, pts[i][0], pts[i][1], [m, fmt.format(v), f"{n} replays"])

    def _draw_recent(self, surf, rect):
        y = self._card(surf, rect, "Recent replays", "click to open")
        row_h = self.vs(26)
        x0, x1 = rect.x + self.vs(14), rect.right - self.vs(14)
        mx, my = self._mouse
        off = self._stored.off_style if self._stored is not None else frozenset()
        for rec in self._replays:
            if y + row_h > rect.bottom - self.vs(8):
                break
            row = pygame.Rect(rect.x + self.vs(6), y, rect.w - self.vs(12), row_h)
            has_file = self._has_files(rec)
            if has_file and row.collidepoint(mx, my):
                pygame.draw.rect(surf, (30, 36, 58), row, border_radius=self.vs(4))
            if has_file:
                self._overview_links.append((row, rec))
            cy = y + row_h // 2
            acc = rec.get("accuracy") or 0.0
            self._txt(surf, rec.get("date", ""), x0, cy, self.f_xs, DIM_TEXT, anchor="midleft")
            self._txt(surf, short_mods(rec.get("mods", "")), x0 + self.vs(84), cy, self.f_xs, H100_COL,
                      anchor="midleft")
            title_x = x0 + self.vs(84) + self.f_xs.size("HDHRNCFL")[0] + self.vs(8)
            right_w = self.vs(150)
            self._txt(surf, self._fit(rec.get("beatmap_title", "?"), x1 - right_w - title_x, self.f_sm),
                      title_x, cy, self.f_sm, TEXT_COL if has_file else DIM_TEXT, anchor="midleft")
            if rec.get("replay_md5", "") in off:
                self._txt(surf, "≠", x1 - self.vs(84), cy, self.f_sm, GOLD, anchor="midright")
            self._txt(surf, f"{acc:.2f}%", x1, cy, self.f_sm,
                      H300_COL if acc >= 99 else H100_COL if acc >= 97 else MISS_COL, anchor="midright")
            y += row_h

    def _draw_mods(self, surf, rect):
        y = self._card(surf, rect, "Mods", "replays · median accuracy")
        rows = self._mods
        most = rows[0][1] if rows else 1
        row_h = self.vs(26)
        x0 = rect.x + self.vs(14)
        label_w = max([self.f_sm.size(m)[0] for m, _, _ in rows] + [self.vs(40)]) + self.vs(10)
        bar_x, bar_w = x0 + label_w, rect.w - self.vs(14) * 2 - label_w - self.vs(80)
        for mods, n, acc in rows:
            if y + row_h > rect.bottom - self.vs(8):
                break
            cy = y + row_h // 2
            self._txt(surf, mods, x0, cy, self.f_sm, H100_COL, anchor="midleft")
            bw = max(2, int(bar_w * n / most))
            pygame.draw.rect(surf, (40, 60, 100), (bar_x, cy - self.vs(7), bw, self.vs(14)), border_radius=self.vs(3))
            self._txt(surf, f"{n:,}", bar_x + self.vs(6), cy, self.f_xs, TEXT_COL, anchor="midleft")
            self._txt(surf, f"{acc:.2f}%", rect.right - self.vs(14), cy, self.f_sm, TEXT_COL, anchor="midright")
            y += row_h

    def _draw_extremes(self, surf, rect):
        y = self._card(surf, rect, "BPM comfort", "buckets with enough notes")
        best, worst = self._extremes
        x0 = rect.x + self.vs(14)
        for title, rows, col in (("Most comfortable", best, H300_COL), ("Least comfortable", worst, MISS_COL)):
            if y + self.vs(22) > rect.bottom:
                break
            self._txt(surf, title, x0, y, self.f_sm, col)
            y += self.vs(24)
            for d in rows:
                if y + self.vs(22) > rect.bottom - self.vs(4):
                    break
                self._txt(surf, f"{int(d['bpm'])} BPM", x0 + self.vs(8), y, self.f_sm, TEXT_COL)
                self._txt(surf, f"{d['comfort']:.1f}%", rect.right - self.vs(14), y, self.f_sm,
                          self._comfort_col(d["comfort"]), anchor="topright")
                self._txt(surf, f"{d['total']:,} notes", rect.right - self.vs(90), y + self.vs(2),
                          self.f_xs, DIM_TEXT, anchor="topright")
                y += self.vs(22)
            y += self.vs(8)

    # ------------------------------------------------------------------
    # Patterns tab
    # ------------------------------------------------------------------

    def _draw_patterns(self, surf, x, y, avail_w, avail_h):
        """Patterns tab — pattern weakness (spec §8.1) from the stored playstyle profile."""
        gap = self.vs(14)
        bottom = y + avail_h - self.vs(12)
        head = pygame.Rect(x, y, avail_w, self.vs(74))
        cy = self._card(surf, head, "Pattern weakness")
        self._draw_build_status(surf, head)
        x0 = head.x + self.vs(14)
        stats = self._stored.patterns if self._stored else None
        if stats is None:
            self._txt(surf, "No pattern data yet: build it from this profile's replays (top right, or B).",
                      x0, cy, self.f_sm, TEXT_COL)
            return
        self._txt(surf, "Which note patterns cost you more 300s than their speed explains.  "
                        "2.0× = twice the non-300s your accuracy at that speed predicts; 1× = as expected.",
                  x0, cy - self.vs(2), self.f_sm, TEXT_COL)
        self._txt(surf, f"from {self._stored.profile.replay_count:,} replays  ·  stream notes only  ·  "
                        f"compared with {len(self._pattern_peers)} other players",
                  x0, head.bottom - self.vs(10), self.f_xs, DIM_TEXT, anchor="bottomleft")
        y = head.bottom + gap

        # ── Weak spots (left) ────────────────────────────────────────
        left_w = int(avail_w * 0.56)
        items = []
        for f in self._pattern_findings[:PATTERN_ROWS]:
            breakdown = (hand_breakdown(stats, f.key)
                         if f.breakdown == Breakdown.COLOUR and not f.key.startswith(START) else [])
            items.append((f, breakdown, self.vs(36) + (self.vs(20) if breakdown else 0)))
        content_h = sum(need for _, _, need in items) if items else self.vs(30)
        card = pygame.Rect(x, y, left_w, min(bottom - y, self.vs(44) + content_h))
        cy = self._card(surf, card, "Weak spots", "the last note of each pattern is the one judged")
        x0 = card.x + self.vs(14)
        col_x = x0 + self.vs(200)
        if not self._pattern_findings:
            self._txt(surf, "None: no pattern stands out beyond what your speed and other "
                            "players predict.", x0, cy, self.f_sm, H300_COL)
        for f, breakdown, need in items:
            if cy + need > card.bottom:
                break
            if f.breakdown == Breakdown.COLOUR:
                draw_colour_pattern(surf, f.key, x0 + self.vs(2), cy + self.f_md.get_height() // 2,
                                    self.vs(10), DON_COL, KAT_COL, TEXT_COL, DIM_TEXT)
            else:
                self._txt(surf, describe(f.breakdown, f.key), x0, cy, self.f_sm, TEXT_COL)
            self._txt(surf, f"{f.cell.ratio:.1f}×", col_x, cy - self.vs(2), self.f_lg,
                      MISS_COL if f.cell.ratio >= 2 else H100_COL)
            detail = f"{f.cell.observed:,} non-300 vs {f.cell.expected:,.0f} expected in {f.cell.n:,} notes"
            self._txt(surf, detail, col_x + self.vs(70), cy, self.f_sm, TEXT_COL)
            peer = ("other players: too few with data" if f.peer_ratio is None
                    else f"other players {f.peer_ratio:.1f}×")
            self._txt(surf, peer, card.right - self.vs(14), cy, self.f_sm, DIM_TEXT, anchor="topright")
            cy += self.vs(28)
            if breakdown:
                bx = col_x + self.vs(70)
                self._txt(surf, "by hands:", bx, cy, self.f_xs, DIM_TEXT)
                bx += self.vs(70)
                for h, share, c in breakdown:
                    ratio = f"{c.ratio:.1f}×" if c.ratio is not None else "–"
                    rc = (MISS_COL if c.ratio and c.ratio >= 2
                          else H100_COL if c.ratio and c.ratio > 1.25 else TEXT_COL)
                    r1 = self._txt(surf, f"{h} {share:.0%}", bx, cy, self.f_xs, DIM_TEXT)
                    r2 = self._txt(surf, ratio, r1.right + self.vs(6), cy, self.f_xs, rc)
                    bx = r2.right + self.vs(22)
                cy += self.vs(20)
            cy += self.vs(8)

        # ── Position in stream / speed change (right) ────────────────
        rx, rw = x + left_w + gap, avail_w - left_w - gap
        positions = [str(p) for p in range(POSITION_CAP)] + [f"{POSITION_CAP}+"]
        pos_h = self.vs(40) + self.vs(28) * len(positions) + self.vs(10)
        card = pygame.Rect(rx, y, rw, pos_h)
        cy = self._card(surf, card, "Position in stream", "× vs speed prediction")
        self._draw_ratio_rows(surf, card.x + self.vs(14), cy, card.w - self.vs(28), None,
                              Breakdown.POSITION, positions, stats)
        card = pygame.Rect(rx, card.bottom + gap, rw, self.vs(40) + self.vs(28) * 3 + self.vs(34))
        cy = self._card(surf, card, "Speed change inside a stream", "× vs speed prediction")
        cy = self._draw_ratio_rows(surf, card.x + self.vs(14), cy, card.w - self.vs(28), None,
                                   Breakdown.CHANGE, ["even", "faster", "slower"], stats)
        self._txt(surf, "dot = you  ·  band = other players' range  ·  tick = their median  ·  "
                        "white line = 1× (as speed predicts)  ·  red = flagged",
                  card.x + self.vs(14), card.bottom - self.vs(10), self.f_xs, DIM_TEXT, anchor="bottomleft")

    def _draw_ratio_rows(self, surf, x, y, w, title, breakdown, keys, stats) -> int:
        """Ratio to speed-expected per key, on peer range bars. Returns the y below the rows."""
        if title:
            self._txt(surf, title, x, y, self.f_sm, (200, 205, 230))
            y += self.vs(26)
        flagged = {f.key for f in self._pattern_findings if f.breakdown == breakdown}
        mine = {k: c.ratio for k in keys if (c := stats.cells.get((breakdown, k))) is not None}
        others = {k: [c.ratio for p in self._pattern_peers.values()
                      if (c := p.cells.get((breakdown, k))) is not None
                      and c.expected >= PATTERN_PEER_MIN_EXPECTED]
                  for k in keys}
        hi = max(3.0, math.ceil(max([v for v in mine.values() if v is not None]
                                    + [v for vs in others.values() for v in vs], default=0)))
        label_w, val_w = self.vs(150), self.vs(60)
        bar_x, bar_w = x + label_w + val_w, w - label_w - val_w
        one_x = bar_x + int(bar_w / hi)
        for k in keys:
            label = describe(breakdown, k)
            label = label.replace(" of a stream", "") if breakdown == Breakdown.POSITION else label
            r = mine.get(k)
            self._txt(surf, label, x, y + self.vs(2), self.f_sm, DIM_TEXT)
            self._txt(surf, "–" if r is None else f"{r:.1f}×", bar_x - self.vs(10), y + self.vs(2),
                      self.f_sm, MISS_COL if k in flagged else TEXT_COL, anchor="topright")
            self._draw_range_bar(surf, bar_x, y + self.vs(4), bar_w, self.vs(16),
                                 r, others[k], 0.0, hi, k in flagged)
            pygame.draw.line(surf, TEXT_COL, (one_x, y + self.vs(2)), (one_x, y + self.vs(21)), 1)
            y += self.vs(28)
        return y

    def _draw_search_box(self, surf, rect):
        self._search_rect = rect
        active = self._search_active
        pygame.draw.rect(surf, PANEL_BG, rect, border_radius=self.vs(6))
        pygame.draw.rect(surf, ACCENT if active else LINE_COL, rect, 1 + active, border_radius=self.vs(6))
        # magnifier
        mx, my, mr = rect.x + self.vs(18), rect.centery - self.vs(2), self.vs(6)
        pygame.draw.circle(surf, DIM_TEXT, (mx, my), mr, max(1, self.vs(2)))
        pygame.draw.line(surf, DIM_TEXT, (mx + mr - 1, my + mr - 1), (mx + mr + self.vs(5), my + mr + self.vs(5)),
                         max(1, self.vs(2)))
        pad = self.vs(36)
        self._clear_rect = None
        right = rect.right - self.vs(10)
        if self._search:
            cr = pygame.Rect(0, 0, self.vs(22), self.vs(22))
            cr.midright = (rect.right - self.vs(8), rect.centery)
            pygame.draw.circle(surf, LINE_COL, cr.center, cr.w // 2)
            self._txt(surf, "×", cr.centerx, cr.centery - 1, self.f_sm, TEXT_COL, anchor="center")
            self._clear_rect = cr
            right = cr.left - self.vs(6)
            text = self.f_sm.render(self._search, True, TEXT_COL)
            # keep the end of a long query visible
            room = right - (rect.x + pad)
            area = pygame.Rect(max(0, text.get_width() - room), 0, room, text.get_height())
            surf.blit(text, (rect.x + pad, rect.centery - text.get_height() // 2), area)
            caret_x = rect.x + pad + min(text.get_width(), room)
        else:
            hint = ("type a map, mods (dt hd) or acc>99 …" if active
                    else "Search replays   (Ctrl+F or /)")
            self._txt(surf, hint, rect.x + pad, rect.centery, self.f_sm, DIM_TEXT, anchor="midleft")
            caret_x = rect.x + pad
        if active and pygame.time.get_ticks() // 500 % 2 == 0:   # blinking caret
            pygame.draw.line(surf, TEXT_COL, (caret_x + 1, rect.y + self.vs(8)),
                             (caret_x + 1, rect.bottom - self.vs(8)), 1)

    # ------------------------------------------------------------------
    # Playstyle tab
    # ------------------------------------------------------------------

    def _draw_range_bar(self, surf, x, y, w, h, mine, peers, lo, hi, flagged):
        """Peer min–max band with a median tick, and the player's value as a dot."""
        def px(v):
            return x + int(w * max(0.0, min(1.0, (v - lo) / max(hi - lo, 1e-9))))
        pygame.draw.rect(surf, (22, 24, 38), (x, y, w, h), border_radius=self.vs(3))
        if len(peers) >= MIN_PEERS:
            band_l, band_r = px(min(peers)), px(max(peers))
            pygame.draw.rect(surf, (48, 54, 84),
                             (band_l, y, max(2, band_r - band_l), h), border_radius=self.vs(3))
            med = px(statistics.median(peers))
            pygame.draw.line(surf, DIM_TEXT, (med, y), (med, y + h - 1), 2)
        pygame.draw.rect(surf, LINE_COL, (x, y, w, h), 1, border_radius=self.vs(3))
        if mine is not None:
            self._aa_circle(surf, px(mine), y + h // 2, self.vs(6), MISS_COL if flagged else GOLD)

    def _draw_curve_chart(self, surf, x, y, w, h, title, mine, peer_median,
                          lo_ms, hi_ms, y_max, shade=(), marker=None, y_fmt="{:.0%}"):
        """
        Line chart over real gap (ms): the player's curve (gold) and the peer median
        (dim). `shade` is a list of (lo_ms, hi_ms) spans to highlight; `marker` an
        (ms, label) vertical line.
        """
        if title:
            self._txt(surf, title, x, y, self.f_sm, DIM_TEXT)
            y += self.vs(20)
            h -= self.vs(20)
        pygame.draw.rect(surf, (14, 16, 26), (x, y, w, h), border_radius=self.vs(3))

        def pt(ms, v):
            return (x + int((ms - lo_ms) / (hi_ms - lo_ms) * w),
                    y + h - int(min(v, y_max) / y_max * h))

        for a_ms, b_ms in shade:
            l, r = pt(max(a_ms, lo_ms), 0)[0], pt(min(b_ms, hi_ms), 0)[0]
            pygame.draw.rect(surf, (70, 30, 36), (l, y, max(2, r - l), h))
        for frac in (0.25, 0.5, 0.75):
            gy = y + h - int(frac * h)
            pygame.draw.line(surf, (30, 33, 50), (x, gy), (x + w, gy), 1)
            self._txt(surf, y_fmt.format(y_max * frac), x - self.vs(6), gy, self.f_xs, DIM_TEXT,
                      anchor="midright")
        if marker is not None:
            mx = pt(marker[0], 0)[0]
            pygame.draw.line(surf, ACCENT, (mx, y), (mx, y + h), 1)
            self._txt(surf, marker[1], mx + self.vs(4), y + self.vs(2), self.f_xs, ACCENT)
        for series, col, width in ((peer_median, DIM_TEXT, 1), (mine, GOLD, 2)):
            pts = [pt(ms, v) for ms, v in sorted(series.items()) if lo_ms <= ms <= hi_ms]
            if len(pts) >= 2:
                pygame.draw.lines(surf, col, False, pts, width)
        pygame.draw.rect(surf, LINE_COL, (x, y, w, h), 1, border_radius=self.vs(3))
        for ms in range(lo_ms, hi_ms + 1, 40):
            self._txt(surf, f"{ms}ms", pt(ms, 0)[0], y + h + self.vs(3),
                      self.f_xs, DIM_TEXT, anchor="midtop")
        self._txt(surf, y_fmt.format(y_max), x - self.vs(6), y, self.f_xs, DIM_TEXT, anchor="midright")

    def _alt_curve(self, p, min_pairs=CEILING_MIN_PAIRS_PLAYER):
        """Hand-alternation rate per 5ms real-gap bin (bin centre → rate)."""
        return {b + 2.5: k / n for b, (n, k) in p.alt_curve.items() if n >= min_pairs}

    def _acc_curve(self, p):
        """Non-300 rate per 10ms window, as used by the weak-zone check (§5.6)."""
        out = {}
        for lo in range(WEAK_FIRST_MS, WEAK_LAST_MS + 1, WEAK_STEP_MS):
            w = window_non300_rate(p, lo)
            if w is not None:
                out[lo + WEAK_WINDOW_MS / 2] = w[1]
        return out

    @staticmethod
    def _median_curve(curves):
        keys = {k for c in curves for k in c}
        return {k: statistics.median(vals) for k in keys
                if len(vals := [c[k] for c in curves if k in c]) >= MIN_PEERS}

    def _draw_playstyle(self, surf, x, y, avail_w, avail_h):
        """Playstyle tab — stored profile (spec §4) compared with peers (spec §5.6/§5.7)."""
        gap = self.vs(14)
        bottom = y + avail_h - self.vs(12)
        head = pygame.Rect(x, y, avail_w, self.vs(96))
        cy = self._card(surf, head, "Playstyle")
        self._draw_build_status(surf, head)
        if self._stored is None:
            self._txt(surf, "No playstyle profile yet.", head.x + self.vs(14), cy, self.f_lg, TEXT_COL)
            self._txt(surf, "Build it from this profile's replays: top right, or B.",
                      head.x + self.vs(14), cy + self.vs(34), self.f_sm, DIM_TEXT)
            return
        me = self._stored.profile
        main, _, mods = playstyle_label(me).partition(", ")
        r = self._txt(surf, main, head.x + self.vs(14), cy - self.vs(6), self.f_xl, GOLD)
        if mods:
            self._txt(surf, mods, r.right + self.vs(14), r.bottom - self.vs(6), self.f_md, TEXT_COL,
                      anchor="bottomleft")
        since = f" since {self.profile['since']}" if self.profile.get("since") else ""
        self._txt(surf, f"from {me.replay_count:,} replays{since}  ·  built {self._stored.built}  ·  "
                        f"compared with {len(self._peers)} other players",
                  head.x + self.vs(14), head.bottom - self.vs(10), self.f_xs, DIM_TEXT, anchor="bottomleft")
        y = head.bottom + gap

        # ── Core metrics vs peers ────────────────────────────────────
        peer_comp = next((f for f in self._findings if f.kind == "peer_comparison"), None)
        flagged = {f.evidence["metric"] for f in self._findings if f.kind == "unusual_metric"}
        peers = list(self._peers.values())

        def single_hand(p):
            r = p.slow_right_hand_share
            return None if r is None else max(r, 1 - r)

        rows = [
            ("colour-change roll rate", "Colour-change rolls", "same hand on a don↔kat change in fast streams",
             lambda p: p.colour_change_roll_rate, 0.0, 0.3, "{:.1%}"),
            ("alternation across gaps", "Alternation across gaps", "hand changes over gaps of 110ms+ (full-alt ≈ 95%)",
             lambda p: p.gap_alt_rate, 0.0, 1.0, "{:.0%}"),
            ("slow-note alternation", "Slow-note alternation", "hand changes between two slow notes",
             lambda p: p.slow_alt_rate, 0.0, 1.0, "{:.0%}"),
            ("alternation at 75–110ms", "Alternation at 75–110ms", "hand changes at semi-fast speeds",
             lambda p: p.transition_band_alt_rate, 0.0, 1.0, "{:.0%}"),
            ("start-hand consistency", "Stream start on one hand", "streams started with your main hand",
             lambda p: p.start_hand_bias, 0.5, 1.0, "{:.0%}"),
            ("slow single-hand share", "Slow notes on one hand", "slow notes hit with one hand",
             single_hand, 0.5, 1.0, "{:.0%}"),
            ("alt ceiling", "Alt ceiling", "the speed where you stop alternating",
             lambda p: p.alt_ceiling_ms, 40, 320, "~{}ms"),
        ]
        row_h = self.vs(40)
        metrics = pygame.Rect(x, y, avail_w, self.vs(40) + row_h * len(rows) + self.vs(22))
        cy = self._card(surf, metrics, "Compared with other players",
                        "gold dot = you  ·  band = other players' range  ·  tick = their median  ·  "
                        "red = outside everyone else's range")
        x0 = metrics.x + self.vs(14)
        label_w, val_w = self.vs(330), self.vs(90)
        bar_x = x0 + label_w + val_w
        bar_w = metrics.right - self.vs(14) - bar_x
        for key, name, what, get, lo, hi, fmt in rows:
            mine = get(me)
            others = [v for p in peers if (v := get(p)) is not None]
            is_flag = key in flagged
            self._txt(surf, name, x0, cy, self.f_sm, TEXT_COL)
            self._txt(surf, what, x0, cy + self.vs(19), self.f_xs, DIM_TEXT)
            self._txt(surf, "n/a" if mine is None else fmt.format(mine),
                      bar_x - self.vs(12), cy + self.vs(6), self.f_md,
                      MISS_COL if is_flag else GOLD, anchor="topright")
            self._draw_range_bar(surf, bar_x, cy + self.vs(9), bar_w, self.vs(16),
                                 mine, others, lo, hi, is_flag)
            cy += row_h
        y = metrics.bottom + gap

        # ── Findings (bottom) and speed charts (between) ─────────────
        lines = []
        if peer_comp is not None:
            near = ", ".join(f"{n} ({d:.2f})" for n, d in peer_comp.evidence["nearest"])
            lines += [(peer_comp.description, self.f_sm, TEXT_COL), (f"nearest players: {near}", self.f_xs, DIM_TEXT)]
        lines += [(f.description, self.f_sm, MISS_COL) for f in self._findings if f.kind == "weak_zone"]
        if len(self._peers) < MIN_PEERS:
            lines.append((f"Peer comparison needs {MIN_PEERS}+ other stored players "
                          "(python main.py --save-baseline <their folders>).", self.f_sm, DIM_TEXT))
        find_h = self.vs(40) + sum(f.get_linesize() + self.vs(6) for _, f, _ in lines)
        chart_h = bottom - y - find_h - gap
        half = (avail_w - gap) // 2
        zones = [f.evidence["zone_ms"] for f in self._findings if f.kind == "weak_zone"]
        ceiling = me.alt_ceiling_ms
        for i, (title, mine_c, peer_c, hi_ms, y_max, kw) in enumerate((
                ("Hand alternation by speed", self._alt_curve(me),
                 self._median_curve([self._alt_curve(p) for p in peers]), 200, 1.0,
                 {"marker": (ceiling, f"your ceiling ~{ceiling}ms") if ceiling is not None else None}),
                ("Non-300 rate by speed", self._acc_curve(me),
                 self._median_curve([self._acc_curve(p) for p in peers]), 160, 0.10,
                 {"shade": zones, "y_fmt": "{:.1%}"}))):
            card = pygame.Rect(x + i * (half + gap), y, half, chart_h)
            cy = self._card(surf, card, title, "gold = you  ·  grey = other players' median"
                            + ("  ·  red = your weak zones" if i else "") + "  ·  x = gap to the previous note")
            self._draw_curve_chart(surf, card.x + self.vs(54), cy + self.vs(4), card.w - self.vs(84),
                                   card.bottom - cy - self.vs(30), None, mine_c, peer_c, 40, hi_ms, y_max, **kw)
        y += chart_h + gap

        card = pygame.Rect(x, y, avail_w, bottom - y)
        cy = self._card(surf, card, "Findings")
        for text, font, col in lines:
            self._txt(surf, text, card.x + self.vs(14), cy, font, col)
            cy += font.get_linesize() + self.vs(6)

    # ------------------------------------------------------------------
    # Progress tab
    # ------------------------------------------------------------------

    def _draw_progress(self, surf, x, y, avail_w, avail_h):
        """Playstyle metrics and weak spots per half-year (the stored history)."""
        gap = self.vs(14)
        bottom = y + avail_h - self.vs(12)
        head = pygame.Rect(x, y, avail_w, self.vs(74))
        cy = self._card(surf, head, "Progress")
        self._draw_build_status(surf, head)
        history = self._stored.history[-PROGRESS_PERIODS:] if self._stored is not None else ()
        x0 = head.x + self.vs(14)
        if len(history) < 2:
            self._txt(surf, "Not enough history yet: it needs replays from at least two half-years "
                            "(10+ replays each) and a rebuild.", x0, cy, self.f_sm, TEXT_COL)
            return
        self._txt(surf, "How your playstyle and weak spots changed, half-year by half-year. Each row's line "
                        "runs between its lowest and highest value.", x0, cy - self.vs(2), self.f_sm, TEXT_COL)
        self._txt(surf, f"{len(history)} half-years  ·  {sum(h.replays for h in history):,} replays",
                  x0, head.bottom - self.vs(10), self.f_xs, DIM_TEXT, anchor="bottomleft")
        y = head.bottom + gap

        def single_hand(p):
            r = p.slow_right_hand_share
            return None if r is None else max(r, 1 - r)

        metrics = [
            ("Colour-change rolls", lambda h: h.profile.colour_change_roll_rate, "{:.1%}"),
            ("Alternation across gaps", lambda h: h.profile.gap_alt_rate, "{:.0%}"),
            ("Alternation at 75–110ms", lambda h: h.profile.transition_band_alt_rate, "{:.0%}"),
            ("Stream start on one hand", lambda h: h.profile.start_hand_bias, "{:.0%}"),
            ("Slow notes on one hand", lambda h: single_hand(h.profile), "{:.0%}"),
            ("Alt ceiling", lambda h: h.profile.alt_ceiling_ms, "~{}ms"),
            ("Replays", lambda h: h.replays, "{:,}"),
        ]
        row_h = self.vs(40)
        card = pygame.Rect(x, y, avail_w, self.vs(70) + row_h * len(metrics))
        cy = self._card(surf, card, "Playstyle over time")
        label_w = self.vs(240)
        cols_x = card.x + self.vs(14) + label_w
        col_w = (card.right - self.vs(20) - cols_x) // len(history)
        for i, h in enumerate(history):
            cx = cols_x + i * col_w + col_w // 2
            self._txt(surf, h.period, cx, cy, self.f_xs, DIM_TEXT, anchor="midtop")
            style = playstyle_label(h.profile).split(", ")[0]
            self._txt(surf, style, cx, cy + self.vs(16), self.f_xs, GOLD, anchor="midtop")
        cy += self.vs(40)
        for name, get, fmt in metrics:
            self._txt(surf, name, card.x + self.vs(14), cy + row_h // 2, self.f_sm, TEXT_COL, anchor="midleft")
            self._progress_row(surf, [get(h) for h in history], fmt, cols_x, col_w, cy, row_h)
            cy += row_h
        y = card.bottom + gap

        # Weak spots: the ones flagged now, per half-year
        findings = self._pattern_findings[:PATTERN_ROWS]
        if not findings or y + self.vs(120) > bottom:
            return
        card = pygame.Rect(x, y, avail_w, min(bottom - y, self.vs(56) + row_h * len(findings)))
        cy = self._card(surf, card, "Weak spots over time", "× non-300s vs what your speed predicts  ·  1× = as expected")
        cy += self.vs(4)
        for f in findings:
            if cy + row_h > card.bottom:
                break
            mid = cy + row_h // 2
            if f.breakdown == Breakdown.COLOUR:
                draw_colour_pattern(surf, f.key, card.x + self.vs(16), mid, self.vs(9), DON_COL, KAT_COL, TEXT_COL,
                                    DIM_TEXT)
            else:
                self._txt(surf, describe(f.breakdown, f.key), card.x + self.vs(14), mid, self.f_sm, TEXT_COL,
                          anchor="midleft")
            ratios = []
            for h in history:
                c = h.patterns.cells.get((f.breakdown, f.key))
                ratios.append(c.ratio if c is not None and c.expected >= 1 else None)
            self._progress_row(surf, ratios, "{:.1f}×", cols_x, col_w, cy, row_h,
                               colour=lambda r: MISS_COL if r >= 2 else H100_COL if r > 1.25 else H300_COL)
            cy += row_h

    def _progress_row(self, surf, values, fmt, x, col_w, y, h, colour=None):
        """One metric across the half-years: a line through the values (low at the bottom), each value above its dot."""
        known = [v for v in values if v is not None]
        if not known:
            return
        lo, hi = min(known), max(known)
        top, bottom = y + self.vs(18), y + h - self.vs(6)

        def py(v):
            return bottom - int((v - lo) / (hi - lo) * (bottom - top)) if hi > lo else (top + bottom) // 2
        pts = [(x + i * col_w + col_w // 2, py(v)) for i, v in enumerate(values) if v is not None]
        pygame.draw.line(surf, (30, 34, 50), (x, bottom), (x + col_w * len(values), bottom))
        if len(pts) >= 2:
            pygame.draw.lines(surf, (90, 110, 160), False, pts, 2)
        for i, v in enumerate(values):
            cx = x + i * col_w + col_w // 2
            if v is None:
                self._txt(surf, "–", cx, y + self.vs(2), self.f_xs, DIM_TEXT, anchor="midtop")
                continue
            col = colour(v) if colour else TEXT_COL
            self._aa_circle(surf, cx, py(v), self.vs(4), col if colour else ACCENT)
            self._txt(surf, fmt.format(v), cx, y + self.vs(2), self.f_xs, col, anchor="midtop")

    # ------------------------------------------------------------------
    # Replay list (right panel, always shown)
    # ------------------------------------------------------------------

    # Filter chips on the Search tab: (label, query word); None separates groups
    _CHIPS = [("NM", "nm"), ("HD", "hd"), ("HR", "hr"), ("DT/NC", "dt"), ("HT", "ht"), ("FL", "fl"), None,
              ("Full combo", "fc"), ("≠ Off-style", "off"), ("99%+", "acc>=99"), ("UR under 100", "ur<100")]
    SEARCH_HELP = ("words search map titles and dates  ·  mods: hd dt nm …  ·  numbers: acc>99  ur<100  "
                   "miss=0  combo>=1000  100<10  ·  fc = full combo  ·  off = off-style  ·  "
                   "↑↓ select  Enter open  Esc clear")

    def _draw_search_tab(self, surf, x, y, w, h):
        """Search tab: a search box, filter chips, a summary of the matches and the replay list."""
        self._chip_rects, self._header_rects = [], []
        box = pygame.Rect(x, y, min(w // 2, self.vs(760)), self.vs(38))
        self._draw_search_box(surf, box)

        # Summary of what matches
        self._txt(surf, self._shown_summary, box.right + self.vs(16), box.centery, self.f_sm,
                  TEXT_COL if self._search.strip() else DIM_TEXT, anchor="midleft")
        y = box.bottom + self.vs(10)

        # Filter chips: click to add or remove their word from the search
        words = {wd.lower() for wd in self._search.split()}
        cx = x
        for chip in self._CHIPS:
            if chip is None:
                cx += self.vs(14)
                continue
            label, word = chip
            on = word in words
            img = self.f_xs.render(label, True, (12, 14, 22) if on else TEXT_COL)
            r = pygame.Rect(cx, y, img.get_width() + self.vs(18), img.get_height() + self.vs(10))
            pygame.draw.rect(surf, ACCENT if on else PANEL_BG, r, border_radius=r.h // 2)
            pygame.draw.rect(surf, ACCENT if on else LINE_COL, r, 1, border_radius=r.h // 2)
            surf.blit(img, img.get_rect(center=r.center))
            self._chip_rects.append((r, word))
            cx = r.right + self.vs(6)
        self._txt(surf, self._fit(self.SEARCH_HELP, x + w - cx - self.vs(16), self.f_xs),
                  cx + self.vs(10), y + self.vs(5), self.f_xs, DIM_TEXT)
        y += self.vs(36)

        self._scroll = self._draw_rows(surf, self._rows, self._scroll, self._hovered,
                                       x, y, w, self.screen.get_height() - y)

    def _columns(self, x, w) -> dict[str, int]:
        """x positions of the list's columns; the right ones are right edges."""
        ur = x + w - self.vs(16)
        acc = ur - self.vs(70)
        hits = acc - self.vs(100)
        style = hits - self.vs(150)
        return {"date": x, "mods": x + self.vs(96), "map": x + self.vs(168),
                "map_end": style - self.vs(130), "style": style, "hits": hits, "acc": acc, "ur": ur}

    def _draw_rows(self, surf, rows, scroll, hovered, x, y0, col_w, col_h) -> int:
        """Column headings (click to sort), rows (map headers and replays) and a scrollbar; returns the clamped scroll."""
        row_h = self.vs(48)
        self._row_h = row_h
        c = self._columns(x, col_w)
        sort = SORTS[self._sort]
        arrow = "▲" if self._sort_reverse else "▼"
        for label, sort_key, cx, anchor in (
                ("Date", "Date", c["date"], "topleft"), ("Mods", "Mods", c["mods"], "topleft"),
                ("Map", None, c["map"], "topleft"), ("Playstyle", "Playstyle", c["style"], "topright"),
                ("300 / 100 / miss", "Misses", c["hits"], "topright"),
                ("Accuracy", "Accuracy", c["acc"], "topright"), ("UR", "UR", c["ur"], "topright")):
            active = sort_key == sort
            text = f"{label} {arrow}" if active else label
            r = self._txt(surf, text, cx, y0, self.f_xs, ACCENT if active else DIM_TEXT, anchor=anchor)
            if sort_key:
                self._header_rects.append((r.inflate(self.vs(10), self.vs(8)), sort_key))
        y0 += self.vs(20)
        pygame.draw.line(surf, LINE_COL, (x - self.vs(4), y0 - self.vs(3)), (x + col_w, y0 - self.vs(3)), 1)

        visible = max(1, (col_h - self.vs(28)) // row_h)
        self._visible_rows = visible
        max_sc  = max(0, len(rows) - visible)
        scroll  = min(scroll, max_sc)
        self._list_area = pygame.Rect(x, y0, col_w, visible * row_h)

        styles = self._replay_styles()
        off    = self._stored.off_style if self._stored is not None else frozenset()
        self._compare_rects = []
        for i in range(visible):
            idx = i + scroll
            if idx >= len(rows):
                break
            row = rows[idx]
            ry  = y0 + i * row_h
            indent = self.vs(18) if row.nested else 0
            has_file = row.rec is None or self._has_files(row.rec)

            bg = pygame.Rect(x - self.vs(6) + indent, ry, col_w + self.vs(2) - indent, row_h - self.vs(3))
            if idx == hovered and has_file:
                pygame.draw.rect(surf, (30, 36, 58), bg, border_radius=self.vs(5))
                pygame.draw.rect(surf, ACCENT, bg, 1, border_radius=self.vs(5))
            elif row.rec is None:
                pygame.draw.rect(surf, PANEL_BG, bg, border_radius=self.vs(5))
                pygame.draw.rect(surf, LINE_COL, bg, 1, border_radius=self.vs(5))
            elif i % 2 == 0:
                pygame.draw.rect(surf, (16, 18, 28), bg, border_radius=self.vs(5))
            if row.nested:
                pygame.draw.line(surf, LINE_COL, (x + self.vs(4), ry), (x + self.vs(4), ry + row_h), 1)

            if row.rec is None:
                self._draw_map_header(surf, row, c, indent, ry, row_h, styles)
            else:
                md5 = row.rec.get("replay_md5", "")
                self._draw_replay_row(surf, row.rec, c, indent, ry, row_h, has_file,
                                      styles.get(md5), md5 in off)

        if not rows:
            self._txt(surf, "No replays match.", x, y0 + self.vs(10), self.f_md, DIM_TEXT)
            if self._search.strip():
                self._txt(surf, "Click a highlighted chip to remove it, or Esc to clear the search.",
                          x, y0 + self.vs(40), self.f_sm, DIM_TEXT)

        # Scrollbar
        if len(rows) > visible:
            sb_x = x + col_w + self.vs(2)
            sb_h = visible * row_h
            th   = max(self.vs(20), int(sb_h * visible / len(rows)))
            ty   = y0 + int((scroll / max(1, max_sc)) * (sb_h - th))
            pygame.draw.rect(surf, (28, 32, 50), (sb_x, y0, self.vs(5), sb_h), border_radius=self.vs(2))
            pygame.draw.rect(surf, (80, 90, 130), (sb_x, ty, self.vs(5), th), border_radius=self.vs(2))
        return scroll

    def _has_files(self, rec) -> bool:
        """Both of the replay's files exist (checked once per replay while the profile is open)."""
        key = rec.get("replay_md5") or id(rec)
        if key not in self._files_ok:
            osr, osu = rec.get("osr_path"), rec.get("osu_path")
            self._files_ok[key] = bool(osr and osu and Path(osr).exists() and Path(osu).exists())
        return self._files_ok[key]

    def _fit(self, text, width, font=None):
        """Cut text with … to fit width pixels in font (default: about width, at the smallest size)."""
        if font is None:
            max_chars = max(8, width // max(1, self.f_xs.size("A")[0]))
            return text if len(text) <= max_chars else text[:max_chars - 1] + "…"
        if font.size(text)[0] <= width:
            return text
        while text and font.size(text + "…")[0] > width:
            text = text[:-1]
        return text + "…"

    @staticmethod
    def _acc_col(acc):
        return H300_COL if acc >= 98 else H100_COL if acc >= 95 else MISS_COL if acc < 90 else TEXT_COL

    def _draw_map_header(self, surf, row, c, indent, y, h, styles):
        """Collapsible header of a map played more than once: arrow, title, count, best results."""
        open_ = row.key in self._expanded
        cx, cy, r = c["date"] + self.vs(8), y + h // 2, self.vs(6)
        tri = ([(cx - r, cy - r // 2), (cx + r, cy - r // 2), (cx, cy + r)] if open_
               else [(cx - r // 2, cy - r), (cx - r // 2, cy + r), (cx + r, cy)])
        pygame.draw.polygon(surf, ACCENT, tri)
        recs = row.replays
        self._txt(surf, f"{len(recs)} plays", c["date"] + self.vs(24), cy, self.f_xs, ACCENT, anchor="midleft")
        title = recs[0].get("beatmap_title", "Unknown")
        self._txt(surf, self._fit(title, c["map_end"] - c["map"], self.f_sm), c["map"], y + self.vs(6),
                  self.f_sm, TEXT_COL)
        dates = sorted(d for rec in recs if (d := rec.get("date")))
        mods = Counter(short_mods(rec.get("mods", "")) for rec in recs)
        summary = (f"{dates[0]} – {dates[-1]}  ·  " if dates else "") + \
                  "  ".join(f"{m} ×{n}" for m, n in mods.most_common())
        self._txt(surf, self._fit(summary, c["map_end"] - c["map"], self.f_xs), c["map"],
                  y + h - self.vs(8), self.f_xs, DIM_TEXT, anchor="bottomleft")
        if self.on_compare is not None:
            img = self.f_xs.render("compare", True, ACCENT)
            link = img.get_rect(midright=(c["style"] - self.vs(130), cy)).inflate(self.vs(16), self.vs(8))
            pygame.draw.rect(surf, (30, 40, 64) if link.collidepoint(self._mouse) else PANEL_BG, link,
                             border_radius=link.h // 2)
            pygame.draw.rect(surf, ACCENT, link, 1, border_radius=link.h // 2)
            surf.blit(img, img.get_rect(center=link.center))
            self._compare_rects.append((link, list(recs)))
        counts = Counter(styles.get(rec.get("replay_md5", "")) for rec in recs)
        counts.pop(None, None)
        if counts:
            self._txt(surf, counts.most_common(1)[0][0], c["style"], cy, self.f_xs, DIM_TEXT, anchor="midright")
        best = max(rec.get("accuracy", 0) for rec in recs)
        urs = [u for rec in recs if (u := _valid(rec, "ur")) is not None]
        self._txt(surf, f"{best:.2f}%", c["acc"], y + self.vs(6), self.f_sm, self._acc_col(best), anchor="topright")
        self._txt(surf, "best", c["acc"], y + h - self.vs(8), self.f_xs, DIM_TEXT, anchor="bottomright")
        if urs:
            self._txt(surf, f"{min(urs):.1f}", c["ur"], y + self.vs(6), self.f_sm, DIM_TEXT, anchor="topright")

    def _draw_replay_row(self, surf, rec, c, indent, y, h, has_file, style, off):
        txt_col = TEXT_COL if has_file else DIM_TEXT
        acc = rec.get("accuracy", 0)
        cy = y + h // 2
        top, bot = y + self.vs(6), y + h - self.vs(8)
        self._txt(surf, rec.get("date", "—"), c["date"] + indent, cy, self.f_xs, txt_col, anchor="midleft")
        mods = short_mods(rec.get("mods", ""))
        img = self.f_xs.render(mods, True, GOLD if mods != "NM" else DIM_TEXT)
        chip = pygame.Rect(c["mods"], cy - img.get_height() // 2 - self.vs(3), img.get_width() + self.vs(12),
                           img.get_height() + self.vs(6))
        pygame.draw.rect(surf, (30, 28, 20) if mods != "NM" else PANEL_BG, chip, border_radius=self.vs(4))
        surf.blit(img, img.get_rect(center=chip.center))

        self._txt(surf, self._fit(rec.get("beatmap_title", "Unknown"), c["map_end"] - c["map"], self.f_sm),
                  c["map"], top, self.f_sm, txt_col)
        detail = f"{rec.get('score', 0):,}  ·  ×{rec.get('max_combo', 0):,}"
        if not has_file:
            detail += "  ·  replay or map file not found"
        self._txt(surf, detail, c["map"], bot, self.f_xs, (150, 80, 60) if not has_file else DIM_TEXT,
                  anchor="bottomleft")

        # This replay's own main style; marked when it is off-style (spec §5.5)
        if style:
            self._txt(surf, f"≠ {style}" if off else style, c["style"], cy, self.f_xs,
                      GOLD if off else DIM_TEXT, anchor="midright")
        n100, nmiss = rec.get("n100", 0), rec.get("nmiss", 0)
        r = self._txt(surf, str(nmiss), c["hits"], cy, self.f_sm, MISS_COL if nmiss else DIM_TEXT, anchor="midright")
        r = self._txt(surf, f"{n100}  /  ", r.left, cy, self.f_sm, H100_COL if n100 else DIM_TEXT, anchor="midright")
        self._txt(surf, f"{rec.get('n300', 0)}  /  ", r.left, cy, self.f_sm, DIM_TEXT, anchor="midright")
        self._txt(surf, f"{acc:.2f}%", c["acc"], cy, self.f_md, self._acc_col(acc), anchor="midright")
        ur = _valid(rec, "ur")
        self._txt(surf, "–" if ur is None else f"{ur:.1f}", c["ur"], cy, self.f_sm, DIM_TEXT, anchor="midright")
