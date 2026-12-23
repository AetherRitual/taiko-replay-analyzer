"""The profile's Patterns tab: which patterns, gaps, snappings and fingers cost 300s (docs/playstyle-detection.md §8.1)."""
import pygame

from deep_view import DIM_TEXT, GOLD, H300_COL, HEAD_COL, KAT_COL, MISS_COL, TEXT_COL, draw_text
from pattern_stats import (PATTERN_PEER_MIN_EXPECTED, PATTERN_SNAPS, POSITION_CAP, TREND_MIN_EXPECTED, Breakdown, describe,
                           find_pattern_weakness, peer_ratio)
from pattern_view import (FINGER_KEYS, Row, Table, chip_height, draw_chips, draw_hand_rows, draw_key, ratio_col, ratio_text,
                          rows_of, timing_text)

PERIODS = 10            # half-years in the trend, the latest ones
SPEED_BIN_MS = 10
MIN_SPEED_NOTES = 50    # notes a speed needs to be drawn


class ProfilePatterns:
    """Draws the tab into the profile viewer and handles its lists."""

    KINDS = (("weak", "Weak spots"), ("patterns", "All patterns"), ("gaps", "Gaps"))

    def __init__(self, viewer):
        self.v = viewer
        self.stats, self.peers = None, {}
        self.snap: int | None = None
        self.kind = "weak"
        self.selected: tuple[Breakdown, str] | None = None
        self.rows: list[Row] = []
        self.table = Table(viewer, viewer._under_mouse)
        self.chip_rects: list = []
        self.side_rects: list[tuple[pygame.Rect, Row]] = []

    def load(self, own, peers: dict):
        self.stats = own.patterns if own is not None else None
        if self.stats is not None and not any(b == Breakdown.SNAP for b, _ in self.stats.cells):
            self.stats = None          # from before snappings and gaps were counted
        self.peers = {n: p.patterns for n, p in peers.items() if p.patterns is not None}
        if self.stats is not None:
            self._fill()

    def _peer(self, key) -> float | None:
        return peer_ratio(key, self.peers.values())

    def _fill(self):
        found = find_pattern_weakness(self.stats, self.peers, self.snap)
        if self.kind == "weak":
            self.rows = [Row(f.breakdown, f.key, f.cell, f.peer_ratio, True) for f in found]
        else:
            self.rows = rows_of(self.stats, self.kind, self.snap, PATTERN_PEER_MIN_EXPECTED, self._peer,
                                {(f.breakdown, f.key) for f in found})
        self.flagged = {(f.breakdown, f.key) for f in find_pattern_weakness(self.stats, self.peers)}
        self.table.scroll = 0
        self.selected = (self.rows[0].breakdown, self.rows[0].key) if self.rows else None

    # ── input ──────────────────────────────────────────────────────────

    def move(self, step: int):
        keys = [(r.breakdown, r.key) for r in self.rows]
        if keys:
            i = keys.index(self.selected) + step if self.selected in keys else 0
            self.selected = keys[max(0, min(len(keys) - 1, i))]
            self.table.show(self.rows, self.selected)

    def click(self, pos) -> bool:
        for rect, (name, value) in self.chip_rects:
            if rect.collidepoint(pos):
                setattr(self, name, value)
                self._fill()
                return True
        for rect, row in self.table.rects + self.side_rects:
            if rect.collidepoint(pos):
                self.selected = (row.breakdown, row.key)
                return True
        return False

    def wheel(self, pos, notches: float):
        if self.table.area.collidepoint(pos):
            self.table.scroll = max(0, self.table.scroll - round(notches * 2))

    # ── drawing ────────────────────────────────────────────────────────

    def draw(self, surf, x, y, w, h):
        v = self.v
        self.chip_rects, self.side_rects, self.table.rects = [], [], []
        gap, pad = v.vs(14), v.vs(14)
        bottom = y + h - v.vs(12)
        head = pygame.Rect(x, y, w, v.vs(70) + chip_height(v))
        cy = v._card(surf, head, "Patterns")
        v._draw_build_status(surf, head, missing=self.stats is None)
        if self.stats is None:
            v._txt(surf, "No pattern data yet: build it from this profile's replays (top right, or B)."
                   if v._stored is None else "Your stored data is from before snappings and gaps: rebuild it once with B.",
                   x + pad, cy, v.f_sm, TEXT_COL)
            return
        v._txt(surf, "Which patterns cost you more 300s than their speed explains. 2× = twice the non-300s your accuracy at "
                     "that speed predicts; 1× = as expected. The ringed note is the one judged.",
               x + pad, cy - v.vs(2), v.f_sm, TEXT_COL)
        cy += v.f_sm.get_linesize() + v.vs(4)
        cx = draw_chips(v, surf, x + pad, cy, [(name, ("kind", k), k == self.kind) for k, name in self.KINDS], self.chip_rects)
        total = sum(c.n for (b, _), c in self.stats.cells.items() if b == Breakdown.SNAP)
        chips = [("All streams", ("snap", None), self.snap is None)]
        for s in PATTERN_SNAPS:
            c = self.stats.cells.get((Breakdown.SNAP, f"1/{s}"))
            if c is not None:
                chips.append((f"1/{s}  {c.n / total:.0%}" if c.n >= 0.01 * total else f"1/{s}", ("snap", s), s == self.snap))
        draw_chips(v, surf, cx + v.vs(20), cy, chips, self.chip_rects)
        y = head.bottom + gap

        left = pygame.Rect(x, y, int(w * 0.5), bottom - y)
        cy = v._card(surf, left, f"{dict(self.KINDS)[self.kind]}{f' at 1/{self.snap}' if self.snap else ''}",
                     f"{len(self.rows)}  ·  most 300s lost first  ·  red bar = stands out")
        area = pygame.Rect(left.x + pad, cy, left.w - 2 * pad, left.bottom - v.vs(8) - cy)
        if self.rows:
            self.table.draw(surf, area, self.rows, self._columns(), self.selected)
        else:
            draw_text(v, surf, "None: nothing stands out beyond what your speed and other players predict."
                      if self.kind == "weak" else "Too few notes to say anything.", area.x, area.y, area.w, v.f_sm,
                      H300_COL if self.kind == "weak" else DIM_TEXT)

        rx, rw = left.right + gap, x + w - left.right - gap
        row_h = max(v.vs(24), v.f_sm.get_height() + v.vs(3))
        cards_h = [v.vs(44) + row_h * n for n in (8, 9)]
        detail = pygame.Rect(rx, y, rw, max(v.vs(190), bottom - y - sum(cards_h) - 2 * gap))
        self._draw_detail(surf, detail)
        half = (rw - gap) // 2
        y = detail.bottom + gap
        for keys_l, keys_r, card_h in (
                ((("Snapping", Breakdown.SNAP, [f"1/{s}" for s in (1, 2, 3, 4, 6, 8, 12, 16)])),
                 ("Fingers", Breakdown.FINGER, FINGER_KEYS), cards_h[0]),
                (("Position in stream", Breakdown.POSITION, [str(p) for p in range(POSITION_CAP)] + [f"{POSITION_CAP}+"]),
                 ("Speed change in a stream", None, self._changes()), cards_h[1])):
            for k, (title, breakdown, keys) in enumerate((keys_l, keys_r)):
                card = pygame.Rect(rx + k * (half + gap), y, half, min(card_h, bottom - y))
                if card.h < v.vs(60):
                    continue
                cy = v._card(surf, card, title, "you  ·  others")
                keys = keys if breakdown is None else [(breakdown, key) for key in keys]
                self._draw_ratios(surf, card, cy - v.vs(2), row_h, keys)
            y += card_h + gap

    def _changes(self) -> list[tuple[Breakdown, str]]:
        """Faster and slower overall, then the snapping changes with the most notes."""
        switches = sorted((k for k in self.stats.cells if k[0] == Breakdown.SWITCH), key=lambda k: -self.stats.cells[k].n)
        return [(Breakdown.CHANGE, k) for k in ("even", "faster", "slower")] + switches[:6]

    def _columns(self):
        return (("YOU", 0.11, lambda r: (ratio_text(r.cell.ratio), ratio_col(r.cell.ratio))),
                ("OTHERS", 0.11, lambda r: (ratio_text(r.other), DIM_TEXT)),
                ("NOT A 300", 0.13, lambda r: (f"{r.cell.rate:.1%}", TEXT_COL)),
                ("MISSES", 0.1, lambda r: (f"{r.cell.misses / r.cell.n:.1%}", TEXT_COL)),
                ("TIMING", 0.12, lambda r: (timing_text(r.cell), TEXT_COL)),
                ("NOTES", 0.12, lambda r: (f"{r.cell.n:,}", DIM_TEXT)))

    def _draw_ratios(self, surf, card, y, row_h, keys):
        """Ratio to what speed predicts per key, on the other players' range."""
        v = self.v
        names = {k: describe(*k).replace(" of a stream", "").replace("stream ", "").replace(" notes", "") for k in keys}
        others = {k: [c.ratio for p in self.peers.values()
                      if (c := p.cells.get(k)) is not None and c.expected >= PATTERN_PEER_MIN_EXPECTED] for k in keys}
        x = card.x + v.vs(14)
        bar_x = x + max(v.f_sm.size(n)[0] for n in names.values()) + v.vs(62)
        bar_w = card.right - v.vs(14) - bar_x
        hi = 3.0
        for k in keys:
            if y + row_h > card.bottom:
                break
            c = self.stats.cells.get(k)
            row = pygame.Rect(card.x + v.vs(6), y, card.w - v.vs(12), row_h)
            if k == self.selected or (c is not None and v._under_mouse(row)):
                pygame.draw.rect(surf, (34, 40, 64) if k == self.selected else (28, 32, 48), row, border_radius=v.vs(4))
            ratio = c.ratio if c is not None else None
            v._txt(surf, names[k], x, row.centery, v.f_sm, TEXT_COL if c is not None else DIM_TEXT, anchor="midleft")
            v._txt(surf, "–" if ratio is None else f"{ratio:.1f}×", bar_x - v.vs(8), row.centery, v.f_sm, ratio_col(ratio),
                   anchor="midright")
            if bar_w > v.vs(40):
                v._draw_range_bar(surf, bar_x, y + v.vs(5), bar_w, row_h - v.vs(10), ratio, others[k], 0.0, hi,
                                  k in self.flagged)
                one = bar_x + int(bar_w / hi)
                pygame.draw.line(surf, TEXT_COL, (one, y + v.vs(3)), (one, y + row_h - v.vs(4)), 1)
            if c is not None:
                self.side_rects.append((row, Row(*k, c)))
            y += row_h

    def _draw_detail(self, surf, card):
        v, sel = self.v, self.selected
        c = self.stats.cells.get(sel) if sel else None
        if c is None:
            v._card(surf, card, "Details")
            return
        cy = v._card(surf, card, "Details", f"{c.n:,} notes in {v._stored.profile.replay_count:,} replays")
        x, w = card.x + v.vs(14), card.w - v.vs(28)
        if (snap := sel[1].split()[0]).startswith("1/") and sel[0] == Breakdown.SNAPPED:
            x2 = v._txt(surf, snap, x, cy + v.vs(12), v.f_md, GOLD, anchor="midleft").right + v.vs(12)
        else:
            x2 = x
        end = draw_key(v, surf, *sel, x2, cy + v.vs(12), v.vs(11), v.f_md)
        peer = self._peer(sel)
        v._txt(surf, f"{ratio_text(c.ratio)} what your speed predicts"
                     + (f"  ·  other players {ratio_text(peer)}" if peer is not None else "  ·  too few other players have it"),
               end + v.vs(16), cy + v.vs(12), v.f_sm, ratio_col(c.ratio), anchor="midleft")
        cy += v.vs(32)
        cy = draw_text(v, surf, f"{c.rate:.1%} aren't 300s, {c.expected / c.n:.1%} expected. {c.misses / c.n:.1%} are misses. "
                                f"The hits land {abs(c.mean_offset or 0):.1f} ms {'late' if (c.mean_offset or 0) >= 0 else 'early'} "
                                "on average.", x, cy, w, v.f_sm, TEXT_COL) + v.vs(6)
        cy = draw_hand_rows(v, surf, self.stats, Row(*sel, c), x, cy, w)
        rest = card.bottom - v.vs(10) - cy
        if rest < v.vs(70):
            return
        half = (w - v.vs(24)) // 2
        self._draw_speeds(surf, pygame.Rect(x, cy, half, rest), sel)
        self._draw_trend(surf, pygame.Rect(x + half + v.vs(24), cy, half, rest), sel)

    def _draw_speeds(self, surf, r, key):
        """Bars: the share of non-300s at each speed; a line: what that speed predicts."""
        v = self.v
        v._txt(surf, "NOT A 300, BY GAP (MS)", r.x, r.y, v.f_xs, HEAD_COL)
        v._txt(surf, "line = expected", r.right, r.y, v.f_xs, DIM_TEXT, anchor="topright")
        curve, bins = v._stored.profile.non300_curve, {}
        for ms, (n, bad) in self.stats.speeds.get(key, {}).items():
            if (known := curve.get(ms)) and known[0]:
                b = bins.setdefault(ms // SPEED_BIN_MS * SPEED_BIN_MS, [0, 0, 0.0])
                b[0] += n
                b[1] += bad
                b[2] += n * known[1] / known[0]
        most = sorted((ms for ms, b in bins.items() if b[0] >= MIN_SPEED_NOTES), key=lambda ms: -bins[ms][0])[:9]
        shown = sorted(most)
        if not shown:
            v._txt(surf, "too few notes at any one speed", r.x, r.y + v.vs(22), v.f_sm, DIM_TEXT)
            return
        label_h = v.f_xs.get_height()
        top, base = r.y + 2 * label_h + v.vs(10), r.bottom - label_h - v.vs(3)
        hi = max(max(b[1], b[2]) / b[0] for b in (bins[ms] for ms in shown)) or 1.0
        step = r.w // len(shown)
        line = []
        for i, ms in enumerate(shown):
            n, bad, expected = bins[ms]
            cx, rate = r.x + i * step + step // 2, bad / n
            bar_w = min(v.vs(34), step - v.vs(6))
            y = base - int((base - top) * rate / hi)
            pygame.draw.rect(surf, MISS_COL if bad >= 1.25 * expected and bad - expected >= 5 else KAT_COL,
                             (cx - bar_w // 2, y, bar_w, max(1, base - y)), border_top_left_radius=v.vs(3),
                             border_top_right_radius=v.vs(3))
            predicted = base - int((base - top) * expected / n / hi)
            v._txt(surf, f"{rate:.0%}", cx, min(y, predicted - v.vs(3)) - v.vs(2), v.f_xs, TEXT_COL, anchor="midbottom")
            v._txt(surf, str(ms), cx, base + v.vs(3), v.f_xs, DIM_TEXT, anchor="midtop")
            line.append((cx, predicted))
        if len(line) > 1:
            pygame.draw.lines(surf, TEXT_COL, False, line, 2)
        for p in line:
            v._aa_circle(surf, *p, v.vs(3), TEXT_COL)

    def _draw_trend(self, surf, r, key):
        v = self.v
        v._txt(surf, "VS WHAT YOUR SPEED PREDICTS, PER HALF-YEAR", r.x, r.y, v.f_xs, HEAD_COL)
        history = v._stored.history[-max(1, min(PERIODS, r.w // (v.f_xs.size("22 H2")[0] + v.vs(8)))):]
        values = [c.ratio if (c := h.patterns.cells.get(key)) is not None and c.expected >= TREND_MIN_EXPECTED else None for h in history]
        if sum(x is not None for x in values) < 2:
            v._txt(surf, "not enough history for this one", r.x, r.y + v.vs(22), v.f_sm, DIM_TEXT)
            return
        col_w = r.w // len(history)
        label_h = v.f_xs.get_height()
        v._progress_row(surf, values, "{:.1f}×", r.x, col_w, r.y + label_h + v.vs(6), r.h - 2 * label_h - v.vs(8), colour=ratio_col)
        for i, h in enumerate(history):
            year, half = h.period.split()
            v._txt(surf, f"{year[2:]} {half}", r.x + i * col_w + col_w // 2, r.bottom, v.f_xs, DIM_TEXT, anchor="midbottom")
