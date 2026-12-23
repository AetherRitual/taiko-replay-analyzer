"""The replay viewer's Deep tab: what went wrong and why, in words (docs/deep-analysis.md §6)."""
from collections.abc import Mapping, Sequence

import pygame
import pygame.gfxdraw

from analyzer import HIT_100, HIT_300, HIT_MISS
from explain import CAUSE_NAMES, HEAVY_NPS, Cause, DeepAnalysis, Moment
from hands import HandCounts
from osr_parser import KEY_K1, KEY_M1
from osu_parser import NOTE_DON
from presses import OFF_TIME, WRONG

PANEL_BG  = (22,  24,  36)
SEP_COL   = (40,  44,  65)
TEXT_COL  = (220, 225, 240)
DIM_TEXT  = (120, 128, 160)
HEAD_COL  = (90, 100, 145)
DON_COL   = (255,  75,  75)
KAT_COL   = ( 90, 160, 255)
H300_COL  = ( 80, 230, 100)
H100_COL  = (240, 220,  50)
MISS_COL  = (210,  55,  55)
GOLD      = (230, 185,  50)
ACCENT    = (100, 190, 255)
HAND_COLS = {"L": (235, 235, 245), "R": (150, 160, 205)}

CAUSE_COLS = {
    Cause.MISREAD: (185, 135, 255), Cause.STAMINA: (255, 140, 60), Cause.TOO_SLOW: (235, 85, 85),
    Cause.HAND_ORDER: (225, 110, 225), Cause.SLIP: (120, 200, 220), Cause.TIMING: H100_COL,
}

BUTTONS = (("jump", "Jump there  [Enter]"), ("play", "► Play from there"), ("loop", "↔ Loop this part"),
           ("practice", "+ Practice diff"))
PAGES = 2   # rows before the moments: the summary and the hands


def wrap(text: str, width: int, font) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        longer = f"{line} {word}" if line else word
        if line and font.size(longer)[0] > width:
            lines.append(line)
            line = word
        else:
            line = longer
    return lines + [line] if line else lines


# The profile's Deep tab (profile_deep.py) draws with these too: v is either viewer

def draw_text(v, surf, text, x, y, width, font, col) -> int:
    """Wrapped text; the y below it."""
    for line in wrap(text, width, font):
        v._txt(surf, line, x, y, font, col)
        y += font.get_linesize()
    return y


def draw_head(v, surf, text, x, y) -> int:
    v._txt(surf, text, x, y, v.f_xs, HEAD_COL)
    return y + v.vs(19)


def draw_causes(v, surf, x0, y, width, causes: Mapping[Cause, int]) -> int:
    """A bar split by misses per cause, with its legend; the y below it."""
    ranked = sorted(causes.items(), key=lambda c: -c[1])
    total = sum(causes.values())
    x, bar_h = x0, v.vs(14)
    for k, (cause, n) in enumerate(ranked):
        w = x0 + width - x if k == len(ranked) - 1 else max(2, width * n // total)
        pygame.draw.rect(surf, CAUSE_COLS[cause], (x, y, w - v.vs(2), bar_h), border_radius=v.vs(3))
        x += w
    y += bar_h + v.vs(6)
    x = x0
    for cause, n in ranked:
        label = f"{CAUSE_NAMES[cause]} {n:,}"
        w = v.f_xs.size(label)[0] + v.vs(34)
        if x + w > x0 + width:
            x, y = x0, y + v.vs(20)
        pygame.draw.rect(surf, CAUSE_COLS[cause], (x, y + v.vs(3), v.vs(10), v.vs(10)), border_radius=v.vs(2))
        x = v._txt(surf, label, x + v.vs(15), y, v.f_xs, TEXT_COL).right + v.vs(19)
    return y + v.vs(24)


def draw_hands(v, surf, x, y, sets: Sequence[tuple[str, HandCounts]]) -> int:
    """The two hands' numbers, one pair of columns per (name, counts); the y below it."""
    load_label = f"After 10 s at {HEAVY_NPS:.0f}+ notes/s"
    x0 = x + v.f_sm.size(load_label)[0] + v.vs(24)
    col_w = v.f_sm.size("0,000,000")[0] + v.vs(14)
    for k, (name, _) in enumerate(sets):
        v._txt(surf, name, x0 + k * (2 * col_w + v.vs(30)), y, v.f_xs, HEAD_COL)
    y += v.vs(18)

    def rate(t):
        return "–" if t.bad_rate is None else f"{t.bad_rate:.1%}"

    rows = (("", lambda h, hand: "Left" if hand == "L" else "Right"),
            ("Stream notes", lambda h, hand: f"{h.hand(hand).n:,}"),
            ("Not a 300", lambda h, hand: rate(h.hand(hand))),
            (load_label, lambda h, hand: rate(h.hand(hand, True))),
            ("Average timing", lambda h, hand: "–" if h.hand(hand).mean_offset is None
             else f"{h.hand(hand).mean_offset:+.1f} ms"),
            ("Didn't fire", lambda h, hand: f"{h.hand(hand).silent:,}"))
    for label, value in rows:
        v._txt(surf, label, x, y, v.f_sm, DIM_TEXT)
        for k, (_, h) in enumerate(sets):
            weak = h.weaker()
            for j, hand in enumerate("LR"):
                col = HAND_COLS[hand] if not label else GOLD if label == "Not a 300" and hand == weak else TEXT_COL
                v._txt(surf, value(h, hand), x0 + k * (2 * col_w + v.vs(30)) + j * col_w, y, v.f_sm, col)
        y += max(v.vs(23), v.f_sm.get_height())
    return y


class DeepTab:
    """Draws the tab into the viewer and handles its input. data is None until the analysis is ready."""

    def __init__(self, viewer):
        self.v = viewer
        self.data: DeepAnalysis | None = None
        self.message = "Analysing…"          # shown while there's no data
        self.open_at: float | None = None    # select the moment nearest to this time when the data comes
        self.selected = 0                    # 0 summary, 1 hands, then the moments
        self.scroll = 0
        self.fits = 1                        # rows that fit, set when drawn
        self.row_rects: list[tuple[pygame.Rect, int]] = []
        self.buttons: dict[str, pygame.Rect] = {}

    def key(self) -> tuple:
        """What the tab shows depends on this (Viewer._panel)."""
        return (self.data is None, self.message, self.selected, self.scroll, self.v.on_practice_diff is None,
                self.v._hovered(self.row_rects))

    # ── input ──────────────────────────────────────────────────────────

    def moment(self) -> Moment | None:
        i = self.selected - PAGES
        return self.data.moments[i] if self.data is not None and 0 <= i < len(self.data.moments) else None

    def show(self, data: DeepAnalysis):
        self.data = data
        if self.open_at is not None and data.moments:
            at = self.open_at
            self.select(PAGES + min(range(len(data.moments)), key=lambda i: max(
                data.moments[i].start_ms - at, at - data.moments[i].end_ms, 0)))
        self.open_at = None

    def select(self, i: int):
        if self.data is None:
            return
        self.selected = max(0, min(PAGES + len(self.data.moments) - 1, i))
        self.scroll = max(self.selected - self.fits + 1, min(self.scroll, self.selected))

    def jump(self):
        if (m := self.moment()) is not None:
            self.v._part_action("jump", m)

    def click(self, pos) -> bool:
        for rect, i in self.row_rects:
            if rect.collidepoint(pos):
                self.select(i)
                self.jump()
                return True
        for key, rect in self.buttons.items():
            if rect.collidepoint(pos):
                self.v._part_action(key, self.moment())
                return True
        return False

    def wheel(self, pos, notches: float) -> bool:
        if not any(r.collidepoint(pos) for r, _ in self.row_rects):
            return False
        self.scroll = max(0, self.scroll - round(notches))
        return True

    # ── drawing ────────────────────────────────────────────────────────

    def draw(self, surf, area: pygame.Rect):
        v = self.v
        self.row_rects, self.buttons = [], {}
        if self.data is None:
            v._txt(surf, self.message, area.x, area.y + v.vs(10), v.f_md, DIM_TEXT)
            return
        lst = pygame.Rect(area.x, area.y, int(area.w * 0.36), area.h)
        page = pygame.Rect(lst.right + v.vs(14), area.y, area.right - lst.right - v.vs(14), area.h)
        for r in (lst, page):
            pygame.draw.rect(surf, PANEL_BG, r, border_radius=v.vs(8))
            pygame.draw.rect(surf, SEP_COL, r, 1, border_radius=v.vs(8))
        self._draw_list(surf, lst)
        inner = page.inflate(-v.vs(32), -v.vs(24))
        old_clip = surf.get_clip()
        surf.set_clip(page.clip(old_clip))
        if (m := self.moment()) is not None:
            self._draw_moment(surf, inner, m)
        elif self.selected == 1:
            self._draw_hands(surf, inner)
        else:
            self._draw_summary(surf, inner)
        surf.set_clip(old_clip)

    def _draw_list(self, surf, rect):
        v, data = self.v, self.data
        rows = PAGES + len(data.moments)
        row_h = max(v.vs(46), v.f_sm.get_height() + v.f_xs.get_height() + v.vs(10))
        self.fits = max(1, (rect.h - v.vs(12)) // row_h)
        self.scroll = max(0, min(self.scroll, rows - self.fits))
        y = rect.y + v.vs(6)
        for i in range(self.scroll, min(rows, self.scroll + self.fits)):
            row = pygame.Rect(rect.x + v.vs(6), y, rect.w - v.vs(12), row_h - v.vs(4))
            if i == self.selected:
                pygame.draw.rect(surf, (34, 40, 64), row, border_radius=v.vs(6))
                pygame.draw.rect(surf, ACCENT, row, 1, border_radius=v.vs(6))
            elif row.collidepoint(v._mouse_pos()):
                pygame.draw.rect(surf, (28, 32, 48), row, border_radius=v.vs(6))
            right, x = "", row.x + v.vs(12)
            if i == 0:
                title, sub, col = "Summary", " ".join(data.summary), TEXT_COL
            elif i == 1:
                title, sub, col = "Your hands", data.hands_text[0], TEXT_COL
            else:
                m = data.moments[i - PAGES]
                title, sub, col = CAUSE_NAMES[m.cause], m.what, CAUSE_COLS[m.cause]
                right = (f"{m.misses} miss{'es' if m.misses != 1 else ''}" if m.misses else f"{m.hundreds} × 100")
                v._txt(surf, v._clock(m.start_ms), x, row.y + v.vs(4), v.f_sm, TEXT_COL)
                x += v.vs(52)
            v._txt(surf, title, x, row.y + v.vs(4), v.f_sm, col)
            if right:
                v._txt(surf, right, row.right - v.vs(10), row.y + v.vs(4), v.f_sm,
                       MISS_COL if m.misses else H100_COL, anchor="topright")
            v._txt(surf, v._fit(sub, row.right - v.vs(10) - x, v.f_xs), x, row.bottom - v.vs(4), v.f_xs, DIM_TEXT,
                   anchor="bottomleft")
            self.row_rects.append((row, i))
            y += row_h
        if rows > self.fits:
            track = rect.h - v.vs(12)
            h = max(v.vs(20), track * self.fits // rows)
            top = rect.y + v.vs(6) + (track - h) * self.scroll // (rows - self.fits)
            pygame.draw.rect(surf, (80, 90, 130), (rect.right - v.vs(5), top, v.vs(3), h), border_radius=v.vs(2))

    def _draw_summary(self, surf, r):
        v, data = self.v, self.data
        y = r.y
        for i, line in enumerate(data.summary):
            y = draw_text(v, surf, line, r.x, y, r.w, v.f_md if i == 0 else v.f_sm, TEXT_COL) + v.vs(4)
        causes = {c: n for c, n in data.causes.items() if n}
        if causes:
            y = draw_head(v, surf, "MISSES BY CAUSE", r.x, y + v.vs(10))
            y = draw_causes(v, surf, r.x, y, r.w, causes)
        y = draw_head(v, surf, "WHAT TO WORK ON", r.x, y + v.vs(8))
        if not data.shortcomings:
            draw_text(v, surf, "Nothing stands out. Each moment in the list has its own explanation." if data.moments
                       else "Nothing: no misses and no runs of 100s.", r.x, y, r.w, v.f_sm, DIM_TEXT)
        for s in data.shortcomings:
            y = draw_text(v, surf, s.title, r.x, y, r.w, v.f_md, GOLD)
            y = draw_text(v, surf, s.text, r.x, y, r.w, v.f_sm, TEXT_COL)
            y = draw_text(v, surf, s.advice, r.x, y, r.w, v.f_sm, H300_COL) + v.vs(10)

    def _draw_hands(self, surf, r):
        v, data = self.v, self.data
        y = draw_text(v, surf, "Your hands", r.x, r.y, r.w, v.f_lg, TEXT_COL) + v.vs(2)
        sets = [("THIS PLAY", data.hands)] + ([("USUALLY", data.hands_usual)] if data.hands_usual is not None else [])
        y = draw_hands(v, surf, r.x, y + v.vs(4), sets) + v.vs(10)
        for i, line in enumerate(data.hands_text):
            y = draw_text(v, surf, line, r.x, y, r.w, v.f_sm, TEXT_COL) + v.vs(5)
        if data.hands_usual is None:
            y = draw_text(v, surf, "To compare with your usual, rebuild your playstyle data: B on your profile.",
                           r.x, y, r.w, v.f_sm, GOLD) + v.vs(5)
        draw_text(v, surf, "Counted: alternated stream notes, by the key you meant for each note. Misses that only "
                         "followed from an earlier mistake don't count against a hand.", r.x, y + v.vs(6), r.w, v.f_xs, DIM_TEXT)

    def _draw_moment(self, surf, r, m: Moment):
        v = self.v
        col = CAUSE_COLS[m.cause]
        v._txt(surf, CAUSE_NAMES[m.cause], r.x, r.y, v.f_lg, col)
        when = v._clock(m.start_ms, 2) + (f" – {v._clock(m.end_ms, 2)}" if m.end_ms > m.start_ms else "")
        v._txt(surf, when, r.right, r.y + v.vs(6), v.f_sm, DIM_TEXT, anchor="topright")
        x, y = r.x, r.y + v.vs(36)
        for key, label in BUTTONS:
            if key == "practice" and v.on_practice_diff is None:
                continue
            img = v.f_sm.render(label, True, TEXT_COL)
            b = pygame.Rect(x, y, img.get_width() + v.vs(20), img.get_height() + v.vs(10))
            pygame.draw.rect(surf, (36, 42, 66), b, border_radius=v.vs(5))
            pygame.draw.rect(surf, ACCENT, b, 1, border_radius=v.vs(5))
            surf.blit(img, img.get_rect(center=b.center))
            self.buttons[key] = b
            x = b.right + v.vs(10)
        y = self._draw_strip(surf, r, y + v.vs(44), m)
        y = draw_head(v, surf, "WHAT HAPPENED", r.x, y)
        y = draw_text(v, surf, m.what, r.x, y, r.w, v.f_sm, TEXT_COL)
        y = draw_head(v, surf, "WHY", r.x, y + v.vs(8))
        y = draw_text(v, surf, m.why, r.x, y, r.w, v.f_sm, col)
        for line in m.evidence:
            y = draw_text(v, surf, line, r.x, y + v.vs(2), r.w, v.f_sm, TEXT_COL)
        y = draw_head(v, surf, "WHAT TO PRACTISE", r.x, y + v.vs(8))
        draw_text(v, surf, m.advice, r.x, y, r.w, v.f_sm, H300_COL)

    def _draw_strip(self, surf, r, y, m: Moment) -> int:
        """The notes from just before the mistake, and under each the key pressed for it."""
        v, recs = self.v, self.data.records
        size, small = v.vs(13), v.vs(8)
        label_w = v.vs(62)
        step = 2 * size + v.vs(12)
        fit = max(1, (r.w - label_w) // step)
        first = max(0, m.first - 3)
        notes = range(first, min(len(recs), max(first + 8, m.last + 3), first + fit))
        cy = y + v.f_xs.get_height() + v.vs(6) + size
        py = cy + size + v.vs(16)
        v._txt(surf, "chart", r.x, cy, v.f_xs, DIM_TEXT, anchor="midleft")
        v._txt(surf, "you", r.x, py, v.f_xs, DIM_TEXT, anchor="midleft")
        for k, i in enumerate(notes):
            rec, x = recs[i], r.x + label_w + k * step + size
            v._aa_circle(surf, x, cy, size, DON_COL if rec.color == NOTE_DON else KAT_COL)
            p = rec.press
            label, col = {HIT_MISS: ("miss", MISS_COL), HIT_100: ("100", H100_COL)}.get(rec.hit_quality, ("", DIM_TEXT))
            v._txt(surf, label, x, y, v.f_xs, col, anchor="midtop")
            if p is None:
                v._txt(surf, "none", x, py, v.f_xs, MISS_COL, anchor="center")
                continue
            v._aa_circle(surf, x, py, small, DON_COL if p.key in (KEY_M1, KEY_K1) else KAT_COL)
            if p.result in (WRONG, OFF_TIME):
                pygame.draw.circle(surf, MISS_COL, (x, py), small + v.vs(4), max(1, v.vs(2)))
            v._txt(surf, p.hand, x, py + small + v.vs(5), v.f_xs, HAND_COLS[p.hand], anchor="midtop")
            v._txt(surf, f"{p.offset_ms:+.0f}", x, py + small + v.vs(19), v.f_xs,
                   DIM_TEXT if p.result == HIT_300 else H100_COL, anchor="midtop")
        return py + small + v.vs(40)
