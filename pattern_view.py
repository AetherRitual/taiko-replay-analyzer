"""The replay viewer's Pattern Analysis tab (docs/playstyle-detection.md §8.1), and what it shares with the profile's."""
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

import pygame

from deep_view import (ACCENT, DIM_TEXT, DON_COL, GOLD, H100_COL, H300_COL, HEAD_COL, KAT_COL, MISS_COL, PANEL_BG, SEP_COL,
                       TEXT_COL, draw_text)
from pattern_stats import (EMPTY, FINGER_NAMES, PATTERN_SNAPS, Breakdown, Cell, PatternFinding, ReplayPatterns, describe,
                           find_pattern_weakness, hand_breakdown, has_hands, occurrences, poisson_sf, usual_non300)
from ui_common import draw_colour_pattern

KNOWN_HERE_ALPHA = 0.05   # a known weak spot is marked bad in this replay below this
FINGER_KEYS = [f"{a} {b}" for b in FINGER_NAMES for a in FINGER_NAMES if a[0] == b[0]]


@dataclass(frozen=True)
class Row:
    """One breakdown key in a table. `other`: the ratio it's compared with (other players', or the player's usual)."""
    breakdown: Breakdown
    key: str
    cell: Cell | None
    other: float | None = None
    flagged: bool = False


def kind_of(breakdown: Breakdown, key: str) -> str | None:
    """Which list a key belongs to: "patterns", "gaps", or None (it has its own card)."""
    if breakdown == Breakdown.GAP or (breakdown == Breakdown.SNAPPED and EMPTY in key):
        return "gaps"
    return "patterns" if breakdown in (Breakdown.COLOUR, Breakdown.SNAPPED) else None


def rows_of(stats, kind: str, snap: int | None, least_expected: float,
            other: Callable[[tuple[Breakdown, str]], float | None], flagged: set) -> list[Row]:
    """All colour patterns or gaps, stream-wide or at one snapping, the most 300s lost to them first."""
    out = [Row(b, k, c, other((b, k)), (b, k) in flagged) for (b, k), c in stats.cells.items()
           if kind_of(b, k) == kind and c.expected >= least_expected
           and (k.startswith(f"1/{snap} ") if snap else b != Breakdown.SNAPPED)]
    return sorted(out, key=lambda r: -r.cell.excess)


def ratio_col(ratio: float | None):
    return DIM_TEXT if ratio is None else MISS_COL if ratio >= 2 else H100_COL if ratio > 1.25 else TEXT_COL


def draw_key(v, surf, breakdown: Breakdown, key: str, x: int, cy: int, r: int, font) -> int:
    """A breakdown key: notes for colour patterns and gaps, else its name. Returns the x after it."""
    if kind_of(breakdown, key) is None:
        return v._txt(surf, describe(breakdown, key), x, cy, font, TEXT_COL, anchor="midleft").right
    return draw_colour_pattern(surf, key.split()[-1], x + v.vs(2), cy, r, DON_COL, KAT_COL, TEXT_COL, DIM_TEXT)


def draw_chips(v, surf, x: int, y: int, chips: Sequence[tuple[str, object, bool]], rects: list) -> int:
    """Buttons (label, value, chosen) in a row, added to rects; the x after them."""
    for label, value, on in chips:
        img = v.f_xs.render(label, True, (12, 14, 22) if on else TEXT_COL)
        b = pygame.Rect(x, y, img.get_width() + v.vs(18), img.get_height() + v.vs(10))
        pygame.draw.rect(surf, ACCENT if on else PANEL_BG, b, border_radius=b.h // 2)
        pygame.draw.rect(surf, ACCENT if on else SEP_COL, b, 1, border_radius=b.h // 2)
        surf.blit(img, img.get_rect(center=b.center))
        rects.append((b, value))
        x = b.right + v.vs(6)
    return x


def chip_height(v) -> int:
    return v.f_xs.get_height() + v.vs(10)


def _here_col(c: Cell, good=TEXT_COL):
    """Red when this replay's own count is clearly above what's expected, `good` when it's not above it at all."""
    if not c.expected:
        return TEXT_COL
    return (MISS_COL if c.observed > c.expected and poisson_sf(c.observed, c.expected) < KNOWN_HERE_ALPHA
            else good if c.observed <= c.expected else TEXT_COL)


class Table:
    """A scrolling list of Rows with columns (title, share of the width, row → (text, colour)); wider if the text is."""

    def __init__(self, v, hover: Callable[[pygame.Rect], bool]):
        self.v, self.hover = v, hover
        self.scroll, self.fits = 0, 1
        self.rects: list[tuple[pygame.Rect, Row]] = []
        self.area = pygame.Rect(0, 0, 0, 0)

    def show(self, rows: Sequence[Row], selected):
        """Scroll so the selected (breakdown, key) is visible."""
        i = next((i for i, r in enumerate(rows) if (r.breakdown, r.key) == selected), 0)
        self.scroll = max(i - self.fits + 1, min(self.scroll, i))

    def draw(self, surf, area: pygame.Rect, rows: Sequence[Row], columns, selected):
        v = self.v
        self.rects, self.area = [], area
        row_h = max(v.vs(30), v.f_sm.get_height() + v.vs(8))
        y = area.y + v.f_xs.get_height() + v.vs(4)
        self.fits = max(1, (area.bottom - y) // row_h)
        self.scroll = max(0, min(self.scroll, len(rows) - self.fits))
        shown = rows[self.scroll:self.scroll + self.fits]
        edges, x = [], area.right
        for title, share, get in reversed(columns):
            edges.insert(0, x)
            v._txt(surf, title, x, area.y, v.f_xs, HEAD_COL, anchor="topright")
            text_w = max([v.f_xs.size(title)[0]] + [v.f_sm.size(get(row)[0])[0] for row in shown])
            x -= max(int(area.w * share), text_w + v.vs(10))
        for row in shown:
            r = pygame.Rect(area.x - v.vs(6), y, area.w + v.vs(6), row_h - v.vs(2))
            chosen = (row.breakdown, row.key) == selected
            if self.hover(r) or chosen:
                pygame.draw.rect(surf, (34, 40, 64) if chosen else (28, 32, 48), r, border_radius=v.vs(5))
            if row.flagged:
                pygame.draw.rect(surf, MISS_COL, (r.x, r.y + v.vs(4), v.vs(3), r.h - v.vs(8)), border_radius=v.vs(2))
            draw_key(v, surf, row.breakdown, row.key, area.x + v.vs(6), r.centery, v.vs(8), v.f_sm)
            for (_, _, get), edge in zip(columns, edges):
                text, col = get(row)
                v._txt(surf, text, edge, r.centery, v.f_sm, col, anchor="midright")
            self.rects.append((r, row))
            y += row_h
        if len(rows) > self.fits:
            track = self.fits * row_h
            h = max(v.vs(20), track * self.fits // len(rows))
            top = y - track + (track - h) * self.scroll // (len(rows) - self.fits)
            pygame.draw.rect(surf, (80, 90, 130), (area.right + v.vs(3), top, v.vs(3), h), border_radius=v.vs(2))


def ratio_text(ratio: float | None) -> str:
    return "–" if ratio is None else f"{ratio:.2f}×"


def timing_text(cell: Cell | None) -> str:
    off = cell.mean_offset if cell is not None else None
    return "–" if off is None else f"{off:+.1f} ms"


def draw_hand_rows(v, surf, stats, row: Row, x: int, y: int, width: int) -> int:
    """"By hands" for the keys that have it; the y below."""
    hands = hand_breakdown(stats, row.key) if has_hands(row.breakdown, row.key) else []
    if not hands:
        return y
    gap = EMPTY in row.key
    v._txt(surf, "HANDS BEFORE → AFTER THE GAP" if gap else "HANDS ON THE NOTES BEFORE IT", x, y, v.f_xs, HEAD_COL)
    y += v.f_xs.get_height() + v.vs(5)
    x0 = x
    for h, share, c in hands[:6]:
        w = v.f_sm.size(f"{h}  {share:.0%}  {ratio_text(c.ratio)}")[0] + v.vs(26)
        if x > x0 and x + w > x0 + width:
            x, y = x0, y + v.f_sm.get_linesize()
        r = v._txt(surf, f"{h}  {share:.0%}", x, y, v.f_sm, DIM_TEXT)
        v._txt(surf, ratio_text(c.ratio), r.right + v.vs(6), y, v.f_sm, ratio_col(c.ratio))
        x += w
    return y + v.f_sm.get_linesize() + v.vs(6)


class PatternTab:
    """The viewer's tab: what stood out in this replay, every pattern and gap in it, and where they went wrong."""

    KINDS = (("here", "Weak in this replay"), ("known", "Your known weak spots"), ("patterns", "All patterns"), ("gaps", "Gaps"))

    def __init__(self, viewer, data: ReplayPatterns | None):
        self.v = viewer
        self.data = data
        self.snap: int | None = None
        self.kind = "here"
        self.selected: tuple[Breakdown, str] | None = None
        self.spots: list[int] = []                # the selected pattern's notes that weren't 300s
        self.spot = -1                            # which of the selected pattern's bad notes was jumped to
        self.table = Table(viewer, lambda r: r.collidepoint(viewer._mouse_pos()))
        self.chip_rects: list = []
        self.side_rects: list[tuple[pygame.Rect, Row]] = []
        self.buttons: dict[str, pygame.Rect] = {}
        self.rows: list[Row] = []
        if data is not None:
            # A snapping's expected rate in one replay is mostly its own rate, so it's compared with the player's usual
            self.snap_cells = {k: replace(c, expected=self._usual_bad(k) or 0.0) for k, c in data.stats.cells.items()
                               if k[0] == Breakdown.SNAP}
            self.snaps = [s for s in PATTERN_SNAPS if (c := data.stats.cells.get((Breakdown.SNAP, f"1/{s}"))) and c.n >= 10]
            if not data.findings and data.known:
                self.kind = "known"
            self._fill()

    def key(self) -> tuple:
        """What the tab shows depends on this (Viewer._panel)."""
        return (self.snap, self.kind, self.selected, self.spot, self.table.scroll, self.v._hovered(self.table.rects),
                self.v._hovered(self.side_rects))

    def _usual_bad(self, key) -> float | None:
        d = self.data
        return usual_non300(d.records, d.mod_rate, d.own, *key) if d.own is not None else None

    def _cell(self, key) -> Cell | None:
        return self.snap_cells.get(key) or self.data.stats.cells.get(key)

    def _usual(self, key) -> float | None:
        if key[0] == Breakdown.SNAP:
            return None
        c = self.data.own.cells.get(key) if self.data.own is not None else None
        return c.ratio if c is not None and c.expected >= 5 else None

    def _fill(self):
        """The rows of the chosen list."""
        d = self.data
        def from_findings(found: Sequence[PatternFinding]) -> list[Row]:
            return [Row(f.breakdown, f.key, self._cell((f.breakdown, f.key)), self._usual((f.breakdown, f.key)), True)
                    for f in found]
        here = find_pattern_weakness(d.stats, d.peers, self.snap)
        if self.kind == "here":
            self.rows = from_findings(here)
        elif self.kind == "known":
            self.rows = from_findings(find_pattern_weakness(d.own, d.peers, self.snap) if d.own is not None else [])
        else:
            self.rows = rows_of(d.stats, self.kind, self.snap, 0.0, self._usual, {(f.breakdown, f.key) for f in here})
        self.table.scroll = 0
        self.choose((self.rows[0].breakdown, self.rows[0].key) if self.rows else None)

    def choose(self, key):
        self.selected, self.spot = key, -1
        self.spots = ([] if key is None else
                      [i for i in occurrences(self.data.records, self.data.mod_rate, *key)
                       if self.data.records[i].hit_quality != "300"])

    # ── input ──────────────────────────────────────────────────────────

    def move(self, step: int):
        keys = [(r.breakdown, r.key) for r in self.rows]
        if keys:
            i = keys.index(self.selected) + step if self.selected in keys else 0
            self.choose(keys[max(0, min(len(keys) - 1, i))])
            self.table.show(self.rows, self.selected)

    def go(self, action: str = "jump"):
        """To the next note of the pattern that wasn't a 300 (loop: around the one gone to last)."""
        if not self.spots:
            return
        if action == "jump" or self.spot < 0:
            self.spot = (self.spot + 1) % len(self.spots)
        i = self.spots[self.spot]
        recs = self.data.records
        self.v._part_action(action, _Part(recs[max(0, i - 4)].time_ms, recs[i].time_ms))

    def click(self, pos) -> bool:
        for rect, value in self.chip_rects:
            if rect.collidepoint(pos):
                name, value = value
                setattr(self, name, value)
                self._fill()
                return True
        for rect, row in self.table.rects + self.side_rects:
            if rect.collidepoint(pos):
                key = (row.breakdown, row.key)
                if key == self.selected:
                    self.go()
                else:
                    self.choose(key)
                return True
        for action, rect in self.buttons.items():
            if rect.collidepoint(pos):
                self.go(action)
                return True
        return False

    def wheel(self, pos, notches: float) -> bool:
        if not self.table.area.collidepoint(pos):
            return False
        self.table.scroll = max(0, self.table.scroll - round(notches))
        return True

    # ── drawing ────────────────────────────────────────────────────────

    def draw(self, surf, area: pygame.Rect):
        v, d = self.v, self.data
        self.chip_rects, self.side_rects, self.buttons = [], [], {}
        self.table.rects = []
        if d is None:
            v._txt(surf, "No pattern data in portable mode.", area.x, area.y, v.f_md, DIM_TEXT)
            return
        draw_chips(v, surf, area.x, area.y, [(name, ("kind", k), k == self.kind) for k, name in self.KINDS], self.chip_rects)
        y = area.y + chip_height(v) + v.vs(6)
        draw_chips(v, surf, area.x, y, [("All streams", ("snap", None), self.snap is None)]
                   + [(f"1/{s}", ("snap", s), s == self.snap) for s in self.snaps], self.chip_rects)
        y += chip_height(v) + v.vs(8)
        left = pygame.Rect(area.x, y, int(area.w * 0.6), area.bottom - y)
        right = pygame.Rect(left.right + v.vs(14), area.y, area.right - left.right - v.vs(14), area.h)
        for r in (left, right):
            pygame.draw.rect(surf, PANEL_BG, r, border_radius=v.vs(8))
            pygame.draw.rect(surf, SEP_COL, r, 1, border_radius=v.vs(8))
        inner = left.inflate(-v.vs(28), -v.vs(20))
        if self.rows:
            self.table.draw(surf, inner, self.rows, self._columns(), self.selected)
        else:
            self._empty(surf, inner)
        self._draw_side(surf, right.inflate(-v.vs(28), -v.vs(20)))

    def _empty(self, surf, r):
        d, at = self.data, f" at 1/{self.snap}" if self.snap else ""
        if self.kind == "known" and d.own is None:
            text, col = ("No stored pattern data for this player. Build it with [B] in the profile view, or "
                         "python main.py --save-baseline <folder>."), DIM_TEXT
        elif self.kind == "known":
            text, col = f"None{at}: no pattern stands out across your stored replays.", H300_COL
        elif self.kind == "here":
            text, col = (f"Nothing stands out{at}: the non-300s are spread the way your speed predicts. "
                         "One replay is rarely enough to prove a pattern; the other lists show every one."), H300_COL
        else:
            text, col = f"None in this replay{at}.", DIM_TEXT
        draw_text(self.v, surf, text, r.x, r.y, r.w, self.v.f_sm, col)

    def _columns(self):
        def bad(r: Row):
            if r.cell is None:
                return "not here", DIM_TEXT
            # Coloured by this replay's own evidence: one bad note in ten isn't a pattern
            return f"{r.cell.observed} of {r.cell.n}", _here_col(r.cell, H300_COL)
        return (("NOT A 300", 0.19, bad),
                ("EXPECTED", 0.13, lambda r: (f"{r.cell.expected:.1f}" if r.cell and r.cell.expected else "–", DIM_TEXT)),
                ("MISSES", 0.1, lambda r: (str(r.cell.misses) if r.cell else "–", TEXT_COL)),
                ("TIMING", 0.13, lambda r: (timing_text(r.cell), TEXT_COL)),
                ("USUALLY", 0.11, lambda r: (ratio_text(r.other), ratio_col(r.other))))

    def _draw_side(self, surf, r):
        v, d = self.v, self.data
        y = r.y
        if self.selected is not None:
            row = Row(*self.selected, self._cell(self.selected), self._usual(self.selected))
            name = describe(*self.selected)
            v._txt(surf, v._fit(name[0].upper() + name[1:], r.w, v.f_md), r.x, y, v.f_md, GOLD)
            y += v.f_md.get_linesize() + v.vs(2)
            c = row.cell
            if c is None:
                text = "Not in this replay."
            else:
                than = ("" if not c.expected else f"; you usually lose {c.expected:.1f} at these speeds"
                        if row.breakdown == Breakdown.SNAP else f"; this replay's accuracy at that speed predicts {c.expected:.1f}")
                text = (f"{c.observed} of {c.n} weren't 300s ({c.rate:.0%}){than}."
                        + (f" Usually {row.other:.2f}× for you." if row.other is not None else ""))
            y = draw_text(v, surf, text, r.x, y, r.w, v.f_sm, TEXT_COL) + v.vs(6)
            y = draw_hand_rows(v, surf, d.stats, row, r.x, y, r.w)
            if self.spots:
                n = len(self.spots)
                label = (f"► Next one that went wrong  ({self.spot + 1} of {n})" if self.spot >= 0
                         else f"► Go to where it went wrong  ({n})")
                x = r.x
                for action, text in (("jump", label), ("loop", "↔ Loop")):
                    img = v.f_sm.render(text, True, TEXT_COL)
                    b = pygame.Rect(x, y, img.get_width() + v.vs(18), img.get_height() + v.vs(8))
                    if b.right > r.right and x > r.x:
                        y = b.bottom + v.vs(4)
                        b.topleft = r.x, y
                    pygame.draw.rect(surf, (36, 42, 66), b, border_radius=v.vs(5))
                    pygame.draw.rect(surf, ACCENT, b, 1, border_radius=v.vs(5))
                    surf.blit(img, img.get_rect(center=b.center))
                    self.buttons[action] = b
                    x = b.right + v.vs(8)
                y += v.f_sm.get_height() + v.vs(20)
        snaps = [Row(*k, c) for k, c in self.snap_cells.items() if c.n >= 10]
        snaps.sort(key=lambda row: int(row.key[2:]))
        fingers = [Row(Breakdown.FINGER, k, c) for k in FINGER_KEYS if (c := d.stats.cells.get((Breakdown.FINGER, k)))]
        for title, rows, than in (("SNAPPING", snaps, "USUALLY"), ("FINGERS", fingers, "EXPECTED")):
            y = self._side_table(surf, r, y + v.vs(4), title, rows, than)

    def _side_table(self, surf, r, y, title, rows, than: str) -> int:
        v = self.v
        row_h = v.f_sm.get_height() + v.vs(3)
        if not rows or y + v.f_xs.get_height() + row_h * 2 > r.bottom:
            return y
        v._txt(surf, title, r.x, y, v.f_xs, HEAD_COL)
        last, middle = (v.f_xs.size(t)[0] + v.vs(12) for t in ("EXPECTED", "NOT A 300"))
        edges = (r.right - last - middle, r.right - last, r.right)
        for text, edge in zip(("NOTES", "NOT A 300", than), edges):
            v._txt(surf, text, edge, y, v.f_xs, HEAD_COL, anchor="topright")
        y += v.f_xs.get_height() + v.vs(3)
        for row in rows:
            if y + row_h > r.bottom:
                break
            b = pygame.Rect(r.x - v.vs(4), y, r.w + v.vs(8), row_h)
            chosen = (row.breakdown, row.key) == self.selected
            if chosen or b.collidepoint(v._mouse_pos()):
                pygame.draw.rect(surf, (34, 40, 64) if chosen else (28, 32, 48), b, border_radius=v.vs(4))
            c = row.cell
            v._txt(surf, v._fit(describe(row.breakdown, row.key).replace(" notes", ""), edges[0] - r.x - v.f_sm.size(f"{c.n:,}")[0] - v.vs(8), v.f_sm),
                   r.x, b.centery, v.f_sm, TEXT_COL, anchor="midleft")
            for text, edge, col in ((f"{c.n:,}", edges[0], DIM_TEXT), (f"{c.rate:.1%}", edges[1], _here_col(c)),
                                    (f"{c.expected / c.n:.1%}" if c.expected else "–", edges[2], DIM_TEXT)):
                v._txt(surf, text, edge, b.centery, v.f_sm, col, anchor="midright")
            self.side_rects.append((b, row))
            y += row_h
        return y + v.vs(6)


@dataclass(frozen=True)
class _Part:
    start_ms: int
    end_ms: int
