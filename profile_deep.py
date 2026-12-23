"""The profile's Deep tab: what goes wrong over all plays, in words (docs/deep-analysis.md §9)."""
import pygame

from deep_stats import Place, habits
from deep_view import CAUSE_COLS, GOLD, H300_COL, draw_causes, draw_hands, draw_text, wrap
from explain import CAUSE_NAMES, Cause, hand_comparison
from hands import HandCounts

TEXT_COL = (210, 215, 235)
DIM_TEXT = (100, 108, 140)
ACCENT   = (80, 160, 255)
PERIODS  = 12      # half-years shown, the latest ones


class ProfileDeep:
    """Draws the tab into the profile viewer and handles its place list."""

    def __init__(self, viewer):
        self.v = viewer
        self.habits = []
        self.hands_text: list[str] = []
        self.places: list[tuple[Place, dict]] = []      # with the record of the replay to open
        self.selected = -1
        self.scroll = 0
        self.fits = 1                                   # rows that fit, set when drawn
        self.row_rects: list[tuple[pygame.Rect, int]] = []
        self.list_rect = pygame.Rect(0, 0, 0, 0)

    def load(self, own, peers: dict):
        """From the player's stored data and the other players'."""
        self.places, self.selected, self.scroll = [], -1, 0
        if own is None or own.mistakes is None:
            return
        self.habits = habits(own.mistakes, [p.mistakes for p in peers.values() if p.mistakes is not None])
        self.hands_text = hand_comparison(HandCounts(), own.hands,
                                          [p.hands for p in peers.values() if p.hands is not None],
                                          [(h.period, h.hands) for h in own.history if h.hands is not None])
        records = {r.get("replay_md5"): r for r in self.v.profile.get("replays", [])}
        self.places = [(p, records[p.replay_md5]) for p in own.places if p.replay_md5 in records]

    # ── input ──────────────────────────────────────────────────────────

    def select(self, i: int):
        if self.places:
            self.selected = max(0, min(len(self.places) - 1, i))
            self.scroll = max(self.selected - self.fits + 1, min(self.scroll, self.selected))

    def open(self, i: int):
        if 0 <= i < len(self.places):
            place, rec = self.places[i]
            self.v._open_replay(rec, place.start_ms)

    def click(self, pos) -> bool:
        for rect, i in self.row_rects:
            if rect.collidepoint(pos):
                self.select(i)
                self.open(i)
                return True
        return False

    def wheel(self, pos, notches: float):
        if self.list_rect.collidepoint(pos):
            self.scroll = max(0, self.scroll - round(notches * 2))

    # ── drawing ────────────────────────────────────────────────────────

    def draw(self, surf, x, y, w, h):
        v, own = self.v, self.v._stored
        self.row_rects = []
        gap, pad = v.vs(14), v.vs(14)
        bottom = y + h - v.vs(12)
        stats = own.mistakes if own is not None else None
        head = pygame.Rect(x, y, w, v.vs(122))
        cy = v._card(surf, head, "Where your misses come from")
        v._draw_build_status(surf, head, missing=stats is None)
        if stats is None:
            v._txt(surf, "Not counted yet: build the playstyle data once, and it's kept up to date from then on."
                   if own is None else "Your stored data is from before this tab: rebuild it once with B.",
                   x + pad, cy, v.f_sm, TEXT_COL)
            return
        if not stats.misses:
            v._txt(surf, f"No misses in {stats.replays:,} replays.", x + pad, cy, v.f_sm, TEXT_COL)
            return
        v._txt(surf, f"{stats.misses:,} misses in {stats.replays:,} replays, {stats.per_1000:.1f} per 1,000 notes. "
                     f"{stats.knock_on_share:.0%} were knock-on: the right key in time, but an earlier mistake had put "
                     "you one note off.", x + pad, cy - v.vs(2), v.f_sm, TEXT_COL)
        draw_causes(v, surf, x + pad, cy + v.vs(28), w - 2 * pad, {c: n for c, n in stats.causes.items() if n})
        y = head.bottom + gap

        left = pygame.Rect(x, y, (w - gap) // 2, 0)
        right = pygame.Rect(left.right + gap, y, x + w - left.right - gap, 0)
        inner = min(left.w, right.w) - 2 * pad
        line = v.f_sm.get_linesize()
        habits_h = sum(v.f_md.get_linesize() + v.vs(8) + line * (len(wrap(s.text, inner, v.f_sm))
                                                                + len(wrap(s.advice, inner, v.f_sm))) for s in self.habits)
        hands_h = (v.vs(26) + 6 * max(v.vs(23), v.f_sm.get_height())
                   + sum(line * len(wrap(t, inner, v.f_sm)) + v.vs(4) for t in self.hands_text))
        left.h = right.h = v.vs(44) + max(habits_h, hands_h)

        cy = v._card(surf, left, "What to work on")
        for s in self.habits:
            cy = draw_text(v, surf, s.title, left.x + pad, cy, inner, v.f_md, GOLD)
            cy = draw_text(v, surf, s.text, left.x + pad, cy, inner, v.f_sm, TEXT_COL)
            cy = draw_text(v, surf, s.advice, left.x + pad, cy, inner, v.f_sm, H300_COL) + v.vs(8)

        cy = v._card(surf, right, "Your hands", "alternated stream notes")
        cy = draw_hands(v, surf, right.x + pad, cy, [("ALL PLAYS", own.hands)]) + v.vs(8)
        for t in self.hands_text:
            cy = draw_text(v, surf, t, right.x + pad, cy, inner, v.f_sm, TEXT_COL) + v.vs(4)

        y = left.bottom + gap
        if bottom - y < v.vs(110):
            return
        self._draw_history(surf, pygame.Rect(left.x, y, left.w, bottom - y))
        self._draw_places(surf, pygame.Rect(right.x, y, right.w, bottom - y))

    def _draw_history(self, surf, card):
        v = self.v
        cy = v._card(surf, card, "Over time", "the causes' share of your misses")
        history = [h for h in v._stored.history if h.mistakes is not None and h.mistakes.misses][-PERIODS:]
        if len(history) < 2:
            v._txt(surf, "It needs replays from at least two half-years (10+ each).", card.x + v.vs(14), cy, v.f_sm, DIM_TEXT)
            return
        weak = v._stored.hands.weaker() or "L"
        rows = [(CAUSE_NAMES[c], lambda h, c=c: h.mistakes.share(c), "{:.0%}", CAUSE_COLS[c]) for c in Cause]
        rows += [("Knock-on", lambda h: h.mistakes.knock_on_share, "{:.0%}", TEXT_COL),
                 ("Misses per 1,000 notes", lambda h: h.mistakes.per_1000, "{:.1f}", TEXT_COL),
                 (f"{'Left' if weak == 'L' else 'Right'} hand vs the other",
                  lambda h: h.hands.ratio(weak) if h.hands is not None else None, "{:.2f}×", TEXT_COL)]
        label_w = v.f_sm.size(rows[-2][0])[0] + v.vs(24)
        x0 = card.x + v.vs(14) + label_w
        col_w = (card.right - v.vs(8) - x0) // len(history)
        for i, h in enumerate(history):
            year, half = h.period.split()
            v._txt(surf, f"{year[2:]} {half}", x0 + i * col_w + col_w // 2, cy, v.f_xs, DIM_TEXT, anchor="midtop")
        cy += v.vs(18)
        row_h = min(max(v.vs(44), 3 * v.f_xs.get_height()), (card.bottom - v.vs(8) - cy) // len(rows))
        row_h = max(row_h, v.f_xs.get_height() + v.vs(16))
        for name, get, fmt, col in rows:
            if cy + row_h > card.bottom:
                break
            v._txt(surf, name, card.x + v.vs(14), cy + row_h // 2, v.f_sm, col, anchor="midleft")
            v._progress_row(surf, [get(h) for h in history], fmt, x0, col_w, cy, row_h)
            cy += row_h

    def _draw_places(self, surf, card):
        v = self.v
        cy = v._card(surf, card, "Places you keep missing", f"{len(self.places):,}  ·  with the usual cause  ·  click to see the latest miss")
        self.list_rect = card
        if not self.places:
            v._txt(surf, "None: no note was missed in 3 or more plays, and half of the latest ones, of a map.",
                   card.x + v.vs(14), cy, v.f_sm, DIM_TEXT)
            return
        row_h = v.f_sm.get_height() + v.f_xs.get_height() + v.vs(12)
        self.fits = max(1, (card.bottom - v.vs(6) - cy) // row_h)
        self.scroll = max(0, min(self.scroll, len(self.places) - self.fits))
        for i in range(self.scroll, min(len(self.places), self.scroll + self.fits)):
            place, rec = self.places[i]
            row = pygame.Rect(card.x + v.vs(6), cy, card.w - v.vs(16), row_h - v.vs(4))
            if v._under_mouse(row) or i == self.selected:
                pygame.draw.rect(surf, (30, 35, 54), row, border_radius=v.vs(6))
            if i == self.selected:
                pygame.draw.rect(surf, ACCENT, row, 1, border_radius=v.vs(6))
            x, right = row.x + v.vs(8), row.right - v.vs(8)
            usable = v._has_files(rec)
            cause = CAUSE_NAMES[place.cause] if place.cause else ""
            v._txt(surf, cause, right, row.y + v.vs(3), v.f_sm, CAUSE_COLS.get(place.cause, DIM_TEXT), anchor="topright")
            v._txt(surf, v._fit(rec.get("beatmap_title", "?"), right - x - v.f_sm.size(cause)[0] - v.vs(12), v.f_sm),
                   x, row.y + v.vs(3), v.f_sm, TEXT_COL if usable else DIM_TEXT)
            t = place.start_ms // 1000
            v._txt(surf, f"{t // 60}:{t % 60:02d}  ·  missed in {place.missed} of the last {place.plays} plays  ·  "
                         f"{place.misses:,} misses" + ("" if usable else "  ·  files not found"),
                   x, row.bottom - v.vs(3), v.f_xs, DIM_TEXT, anchor="bottomleft")
            v._txt(surf, place.date, right, row.bottom - v.vs(3), v.f_xs, DIM_TEXT, anchor="bottomright")
            self.row_rects.append((row, i))
            cy += row_h
        if len(self.places) > self.fits:
            top, track = cy - self.fits * row_h, self.fits * row_h
            h = max(v.vs(20), track * self.fits // len(self.places))
            top += (track - h) * self.scroll // (len(self.places) - self.fits)
            pygame.draw.rect(surf, (80, 90, 130), (card.right - v.vs(7), top, v.vs(3), h), border_radius=v.vs(2))
