"""
Two plays of the same map side by side: their results, accuracy per section,
the notes one hit better than the other, timing, and playstyle. Same map, same
notes, so the comparison goes note by note.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import pygame

from analyzer import HIT_100, HIT_300, HIT_MISS
from classifier import label as playstyle_label
from profile_viewer import BG, DIM_TEXT, H100_COL, LINE_COL, MISS_COL, PANEL_BG, TEXT_COL
from viewer import span_stats

A_COL = (100, 170, 255)          # the first play
B_COL = (255, 190, 80)           # the second
_RANK = {HIT_300: 2, HIT_100: 1, HIT_MISS: 0}


@dataclass(frozen=True)
class NoteDiff:
    time: int
    a: str          # judgement in the first play
    b: str          # … and in the second
    better: str     # "a" or "b"


def note_diffs(results_a, results_b) -> list[NoteDiff]:
    """The notes the two plays judged differently, by note, with which play did better."""
    b_by_note = {r.note_index: r for r in results_b}
    out = []
    for ra in results_a:
        rb = b_by_note.get(ra.note_index)
        if rb is not None and ra.result != rb.result:
            out.append(NoteDiff(ra.note.time, ra.result, rb.result,
                                "a" if _RANK[ra.result] > _RANK[rb.result] else "b"))
    return out


class CompareScreen:
    """A screen of the app; `app` gives fonts, scaling and text drawing, `open_at(which, ms)` opens a play."""

    def __init__(self, app, a, b, open_at: Callable[[str, float], None]):
        self.app, self.a, self.b, self.open_at = app, a, b, open_at
        self.diffs = note_diffs(a.analysis.note_results, b.analysis.note_results)
        self.strip = None          # rect of the difference strip, for clicks
        self.length = max((r.note.time for r in a.analysis.note_results), default=1) or 1

    def handle_event(self, event):
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and self.strip is not None:
            if self.strip.collidepoint(event.pos):
                ms = (event.pos[0] - self.strip.x) / self.strip.w * self.length
                which = "a" if event.pos[1] < self.strip.centery else "b"
                self.open_at(which, ms)

    # ── drawing ──────────────────────────────────────────────────────

    def _card(self, surf, rect, title, note=""):
        app = self.app
        pygame.draw.rect(surf, PANEL_BG, rect, border_radius=app.vs(8))
        pygame.draw.rect(surf, LINE_COL, rect, 1, border_radius=app.vs(8))
        app.text(surf, title.upper(), rect.x + app.vs(14), rect.y + app.vs(10), app.f_xs, DIM_TEXT)
        if note:
            app.text(surf, note, rect.right - app.vs(14), rect.y + app.vs(10), app.f_xs, DIM_TEXT, "topright")
        return rect.y + app.vs(32)

    def frame(self, surf):
        app = self.app
        surf.fill(BG)
        w, h = surf.get_size()
        pad, gap = app.vs(24), app.vs(14)
        x, y, cw = pad, app.vs(14), w - 2 * pad
        bm = self.a.beatmap
        app.text(surf, f"{bm.artist} - {bm.title} [{bm.version}]", x, y, app.f_md, TEXT_COL)
        app.text(surf, "Esc: back", x + cw, y + app.vs(4), app.f_xs, DIM_TEXT, "topright")
        y += app.vs(40)

        half = (cw - gap) // 2
        for i, (play, col, name) in enumerate(((self.a, A_COL, "A"), (self.b, B_COL, "B"))):
            self._play_card(surf, pygame.Rect(x + i * (half + gap), y, half, app.vs(150)), play, col, name)
        y += app.vs(150) + gap

        self._diff_card(surf, pygame.Rect(x, y, cw, app.vs(170)))
        y += app.vs(170) + gap

        rest = h - y - app.vs(14)
        third = (cw - 2 * gap) // 3
        self._sections_card(surf, pygame.Rect(x, y, third, rest))
        self._timing_card(surf, pygame.Rect(x + third + gap, y, third, rest))
        self._playstyle_card(surf, pygame.Rect(x + 2 * (third + gap), y, cw - 2 * (third + gap), rest))

    def _play_card(self, surf, rect, play, col, name):
        app = self.app
        r = play.replay
        pygame.draw.rect(surf, PANEL_BG, rect, border_radius=app.vs(8))
        pygame.draw.rect(surf, col, rect, 2, border_radius=app.vs(8))
        x0 = rect.x + app.vs(16)
        app.text(surf, f"{name}  ·  {play.date}  ·  {r.mod_string or 'NM'}", x0, rect.y + app.vs(12), app.f_sm, col)
        app.text(surf, f"{r.accuracy:.2f}%", x0, rect.y + app.vs(38), app.f_xl, TEXT_COL)
        app.text(surf, f"{r.n300} / {r.n100} / {r.nmiss}    ×{r.max_combo}", x0, rect.y + app.vs(92), app.f_md,
                 TEXT_COL)
        st = span_stats(play.analysis.note_results, r.mod_rate)
        if st and st["ur"] is not None:
            app.text(surf, f"UR {st['ur']:.1f}  ·  average {st['mean']:+.1f} ms  ·  {r.score:,}", x0,
                     rect.bottom - app.vs(14), app.f_sm, DIM_TEXT, "bottomleft")

    def _diff_card(self, surf, rect):
        app = self.app
        better_a = sum(d.better == "a" for d in self.diffs)
        better_b = len(self.diffs) - better_a
        cy = self._card(surf, rect, "Where the plays differ",
                        f"A hit {better_a} notes better  ·  B hit {better_b} better  ·  click to watch that moment")
        x0, x1 = rect.x + app.vs(60), rect.right - app.vs(16)
        strip = pygame.Rect(x0, cy + app.vs(6), x1 - x0, rect.bottom - cy - app.vs(36))
        self.strip = strip
        mid = strip.centery
        pygame.draw.rect(surf, BG, strip, border_radius=app.vs(4))
        pygame.draw.line(surf, LINE_COL, (strip.x, mid), (strip.right, mid))
        app.text(surf, "A", rect.x + app.vs(30), (strip.top + mid) // 2, app.f_md, A_COL, "center")
        app.text(surf, "B", rect.x + app.vs(30), (mid + strip.bottom) // 2, app.f_md, B_COL, "center")
        res_col = {HIT_100: H100_COL, HIT_MISS: MISS_COL}
        for d in self.diffs:
            px = strip.x + int(d.time / self.length * strip.w)
            for result, top in ((d.a, strip.top), (d.b, mid)):
                if result in res_col:
                    pygame.draw.line(surf, res_col[result], (px, top + app.vs(4)), (px, top + strip.h // 2 - app.vs(4)),
                                     max(1, app.vs(2)))
        for i in range(5):   # time labels
            ms = self.length * i / 4
            app.text(surf, f"{int(ms // 60000)}:{int(ms / 1000 % 60):02d}", strip.x + int(strip.w * i / 4),
                     strip.bottom + app.vs(4), app.f_xs, DIM_TEXT, "midtop")
        if (mx := app.mouse_in_content) and strip.collidepoint(mx):
            pygame.draw.line(surf, TEXT_COL, (mx[0], strip.top), (mx[0], strip.bottom))

    def _sections_card(self, surf, rect):
        app = self.app
        cy = self._card(surf, rect, "Accuracy by section")
        sa, sb = self.a.analysis.section_stats, self.b.analysis.section_stats
        if not sa or not sb:
            return
        lo = max(0.0, min(99.0, math.floor(min(s["acc"] for s in sa + sb)) - 1.0))
        n = min(len(sa), len(sb))
        bottom = rect.bottom - app.vs(30)
        slot = (rect.w - app.vs(28)) // n
        bw = max(2, slot // 2 - app.vs(3))
        for i in range(n):
            bx = rect.x + app.vs(14) + i * slot
            for j, (s, col) in enumerate(((sa[i], A_COL), (sb[i], B_COL))):
                hgt = int((bottom - cy - app.vs(20)) * (s["acc"] - lo) / (100 - lo))
                pygame.draw.rect(surf, col, (bx + j * (bw + app.vs(2)), bottom - max(app.vs(3), hgt), bw,
                                             max(app.vs(3), hgt)), border_radius=app.vs(2))
            delta = sa[i]["acc"] - sb[i]["acc"]
            app.text(surf, f"{delta:+.1f}", bx + bw, bottom + app.vs(4), app.f_xs,
                     A_COL if delta > 0 else B_COL if delta < 0 else DIM_TEXT, "midtop")
        app.text(surf, f"{lo:g}–100%  ·  numbers: A minus B", rect.right - app.vs(14), rect.y + app.vs(10), app.f_xs,
                 DIM_TEXT, "topright")

    def _timing_card(self, surf, rect):
        app = self.app
        cy = self._card(surf, rect, "Timing", "hits by offset (real ms)")
        plot = pygame.Rect(rect.x + app.vs(14), cy + app.vs(6), rect.w - app.vs(28), rect.bottom - cy - app.vs(40))
        pygame.draw.line(surf, LINE_COL, (plot.centerx, plot.top), (plot.centerx, plot.bottom))
        span, step = 60, 3
        bins = range(-span, span, step)
        curves = []
        for play in (self.a, self.b):
            rate = play.replay.mod_rate
            offs = [r.offset / rate for r in play.analysis.note_results if not r.is_miss and not math.isnan(r.offset)]
            counts = [sum(b <= o < b + step for o in offs) for b in bins]
            total = max(1, len(offs))
            curves.append([c / total for c in counts])
        top = max(max(c) for c in curves) or 1
        for curve, col in zip(curves, (A_COL, B_COL)):
            pts = [(plot.x + int((i + 0.5) / len(curve) * plot.w), plot.bottom - int(v / top * plot.h))
                   for i, v in enumerate(curve)]
            pygame.draw.lines(surf, col, False, pts, max(1, app.vs(2)))
        for ms in (-span, -span // 2, 0, span // 2, span):
            app.text(surf, f"{ms:+d}" if ms else "0", plot.x + int((ms + span) / (2 * span) * plot.w),
                     plot.bottom + app.vs(4), app.f_xs, DIM_TEXT, "midtop")

    def _playstyle_card(self, surf, rect):
        app = self.app
        cy = self._card(surf, rect, "Playstyle")
        pa, pb = self.a.playstyle, self.b.playstyle
        if pa is None or pb is None:
            app.text(surf, "Not available for these plays.", rect.x + app.vs(14), cy, app.f_sm, DIM_TEXT)
            return
        x0, right = rect.x + app.vs(14), rect.right - app.vs(14)
        for col, p in ((A_COL, pa.profile), (B_COL, pb.profile)):
            app.text(surf, app.fit(playstyle_label(p), right - x0, app.f_sm), x0, cy, app.f_sm, col)
            cy += app.vs(24)
        cy += app.vs(6)
        rows = (("Colour-change rolls", "colour_change_roll_rate", "{:.1%}"),
                ("Alternation across gaps", "gap_alt_rate", "{:.0%}"),
                ("Alternation 75–110ms", "transition_band_alt_rate", "{:.0%}"),
                ("Stream start on one hand", "start_hand_bias", "{:.0%}"))
        for name, attr, fmt in rows:
            if cy + app.vs(22) > rect.bottom:
                break
            app.text(surf, name, x0, cy, app.f_sm, DIM_TEXT)
            for col, p, dx in ((A_COL, pa.profile, app.vs(70)), (B_COL, pb.profile, 0)):
                v = getattr(p, attr)
                app.text(surf, "–" if v is None else fmt.format(v), right - dx, cy, app.f_sm, col, "topright")
            cy += app.vs(24)
        breaks = [sum(p.kind == "alt_break" for p in ps.problems) for ps in (pa, pb)]
        if pa.baseline is not None:
            app.text(surf, "Alternation breaks", x0, cy, app.f_sm, DIM_TEXT)
            app.text(surf, str(breaks[0]), right - app.vs(70), cy, app.f_sm, A_COL, "topright")
            app.text(surf, str(breaks[1]), right, cy, app.f_sm, B_COL, "topright")
