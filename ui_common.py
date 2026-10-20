"""Shared UI utilities for viewer.py and profile_viewer.py."""
import pygame
import pygame.gfxdraw

# Font name priority: DejaVu (Linux), then common Windows/macOS faces, then default
FONT_PREF      = ["DejaVu Sans", "Segoe UI", "Arial", "Helvetica", ""]
FONT_MONO_PREF = ["DejaVu Sans Mono", "Consolas", "Courier New", ""]


def sysfont(name_pref: list, size: int, bold: bool = False) -> pygame.font.Font:
    """Return the first available font from name_pref, falling back to the pygame default."""
    for name in name_pref:
        try:
            f = pygame.font.SysFont(name, size, bold=bold)
            if f is not None:
                return f
        except Exception:
            continue
    return pygame.font.Font(None, size)


def draw_colour_pattern(surf, key: str, x: int, cy: int, r: int,
                        don_col, kat_col, ring_col, start_col) -> int:
    """
    Draw a §8.1 colour pattern as its lead-in notes, an arrow, then the judged
    note (ringed). A leading "|" (pattern reaches back to the stream start) is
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
