"""Load and cache osu! skin assets for the Taiko replay viewer."""
from pathlib import Path
import pygame

DEFAULT_SKIN = Path(__file__).parent / "skin"

# Canonical taiko note colors (applied as BLEND_MULT tint to hitcircle)
DON_TINT = (255, 100, 100, 255)   # red
KAT_TINT = (80,  150, 255, 255)   # blue
DON_BIG_TINT = (255, 110, 110, 255)  # same red family as DON_TINT
KAT_BIG_TINT = (60,  210, 255, 255)


def _tint(surf: pygame.Surface, color: tuple) -> pygame.Surface:
    """Return a copy of surf multiplied by color (BLEND_RGBA_MULT)."""
    result = surf.copy()
    overlay = pygame.Surface(surf.get_size(), pygame.SRCALPHA)
    overlay.fill(color)
    result.blit(overlay, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
    return result


def _scale_to(surf: pygame.Surface, size: int) -> pygame.Surface:
    return pygame.transform.smoothscale(surf, (size, size))


def _scale_wh(surf: pygame.Surface, w: int, h: int) -> pygame.Surface:
    return pygame.transform.smoothscale(surf, (w, h))


class SkinLoader:
    def __init__(self, skin_path: Path = DEFAULT_SKIN):
        self.path = skin_path
        self._raw: dict[str, pygame.Surface | None] = {}
        # Scaled note cache: (kind, is_big, diameter) -> Surface
        self._notes: dict = {}
        self._roll: dict = {}     # (w, h) -> Surface

    # ------------------------------------------------------------------
    # Raw asset loading
    # ------------------------------------------------------------------

    def _load_raw(self, name: str) -> pygame.Surface | None:
        if name in self._raw:
            return self._raw[name]
        # Try @2x first
        for candidate in [name.replace('.png', '@2x.png'), name]:
            p = self.path / candidate
            if p.exists():
                try:
                    surf = pygame.image.load(str(p)).convert_alpha()
                    # Discard 1×1 placeholder images
                    if surf.get_size() == (1, 1):
                        break
                    self._raw[name] = surf
                    return surf
                except Exception:
                    continue
        self._raw[name] = None
        return None

    # ------------------------------------------------------------------
    # Note surfaces
    # ------------------------------------------------------------------

    def note_surface(self, kind: str, is_big: bool, diameter: int) -> pygame.Surface | None:
        key = (kind, is_big, diameter)
        if key in self._notes:
            return self._notes[key]

        base_name = 'taikobigcircle.png' if is_big else 'taikohitcircle.png'
        over_name = 'taikobigcircleoverlay.png' if is_big else 'taikohitcircleoverlay.png'

        base = self._load_raw(base_name)
        over = self._load_raw(over_name)

        if base is None:
            self._notes[key] = None
            return None

        if kind == 'don':
            tint = DON_BIG_TINT if is_big else DON_TINT
        else:
            tint = KAT_BIG_TINT if is_big else KAT_TINT

        scaled = _scale_to(base, diameter)
        result = _tint(scaled, tint)

        if over:
            scaled_over = _scale_to(over, diameter)
            result.blit(scaled_over, (0, 0))

        self._notes[key] = result
        return result

    # ------------------------------------------------------------------
    # Drum roll bar
    # ------------------------------------------------------------------

    def roll_surface(self, width: int, height: int) -> pygame.Surface | None:
        key = (width, height)
        if key in self._roll:
            return self._roll[key]

        mid = self._load_raw('taiko-roll-middle.png')
        end = self._load_raw('taiko-roll-end.png')

        if mid is None:
            self._roll[key] = None
            return None

        result = pygame.Surface((width, height), pygame.SRCALPHA)
        # The middle image is 1px wide — tile it
        scaled_mid = _scale_wh(mid, 1, height)
        for x in range(width - (end.get_size()[0] if end else 0)):
            result.blit(scaled_mid, (x, 0))

        if end:
            ew, eh = end.get_size()
            scaled_end = _scale_wh(end, int(ew * height / eh), height)
            result.blit(scaled_end, (width - scaled_end.get_width(), 0))

        self._roll[key] = result
        return result

    # ------------------------------------------------------------------
    # Invalidate cached scaled assets on resize
    # ------------------------------------------------------------------

    def invalidate_scaled(self):
        self._notes.clear()
        self._roll.clear()
