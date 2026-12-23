"""Shared UI utilities for viewer.py and profile_viewer.py."""
from functools import lru_cache

import pygame
import pygame.gfxdraw

# Font name priority: DejaVu (Linux), then common Windows/macOS faces, then default
FONT_PREF      = ["DejaVu Sans", "Segoe UI", "Arial", "Helvetica", ""]
FONT_MONO_PREF = ["DejaVu Sans Mono", "Consolas", "Courier New", ""]


TEXT_CACHE = 2048   # rendered texts kept per font


class CachedFont:
    """
    A font that keeps what it rendered: most text on screen is the same every frame.
    The images are shared, so a caller that fades one sets its alpha at every use.
    """

    def __init__(self, font: pygame.font.Font):
        self.render = lru_cache(TEXT_CACHE)(font.render)
        self.size = lru_cache(TEXT_CACHE)(font.size)
        self.get_height = font.get_height
        self.get_linesize = font.get_linesize


def sysfont(name_pref: list, size: int, bold: bool = False) -> CachedFont:
    """The first available font from name_pref, falling back to the pygame default."""
    for name in name_pref:
        try:
            f = pygame.font.SysFont(name, size, bold=bold)
            if f is not None:
                return CachedFont(f)
        except Exception:
            continue
    return CachedFont(pygame.font.Font(None, size))


def wrap(text: str, width: int, font) -> list[str]:
    """The text in lines no wider than width. A word that's wider by itself (a path) is broken anywhere."""
    lines, line = [], ""
    for word in text.split(" "):
        while word and font.size(word)[0] > width:
            n = next((n for n in range(len(word) - 1, 1, -1) if font.size(word[:n])[0] <= width), 1)
            lines += [line, word[:n]] if line else [word[:n]]
            line, word = "", word[n:]
        longer = f"{line} {word}" if line else word
        if line and font.size(longer)[0] > width:
            lines.append(line)
            line = word
        else:
            line = longer
    return lines + [line] if line else lines


def draw_colour_pattern(surf, key: str, x: int, cy: int, r: int,
                        don_col, kat_col, ring_col, start_col) -> int:
    """
    Draw a §8.1 colour pattern as its lead-in notes, an arrow, then the judged
    note (ringed). "·" is an empty step (a gap). A leading "|" (pattern reaches back to the stream start) is
    drawn as a bar. Returns the x just past the drawing.
    """
    gap = max(2, r // 3)

    def note(c, nx):
        col = don_col if c == "D" else kat_col
        pygame.gfxdraw.aacircle(surf, nx + r, cy, r, col)
        pygame.gfxdraw.filled_circle(surf, nx + r, cy, r, col)

    if key.startswith("|"):
        pygame.draw.line(surf, start_col, (x, cy - r), (x, cy + r), max(2, r // 4))
        x += gap * 2
        key = key[1:]
    for c in key[:-1]:
        if c == "·":          # an empty step
            pygame.draw.circle(surf, start_col, (x + r, cy), max(2, r // 4))
        else:
            note(c, x)
        x += 2 * r + gap
    # Arrow from the lead-in to the judged note
    head = max(3, r // 2)
    x0, x1 = x + gap, x + 2 * r
    pygame.draw.line(surf, ring_col, (x0, cy), (x1 - head, cy), max(1, r // 6))
    pygame.draw.polygon(surf, ring_col, [(x1, cy), (x1 - head, cy - head), (x1 - head, cy + head)])
    x = x1 + gap * 2
    note(key[-1], x)
    pygame.draw.circle(surf, ring_col, (x + r, cy), r + max(2, r // 4), max(1, r // 5))
    return x + 2 * r + gap
