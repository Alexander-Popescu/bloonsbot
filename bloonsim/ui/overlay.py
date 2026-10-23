"""Spectator overlays: the status line of a watched game.  Display only: nothing here reaches the match.

:class:`StatusOverlay` draws one line over the fields while programme players play (``--bot``, ``--replay``): who
plays which side, the sim speed, the tick and round, which player is thinking and for how long, and the sim
thread's error when it died.
"""

from __future__ import annotations

from typing import Any

from bloonsim.constants import DT

_FONTS: dict[int, Any] = {}
_TEXT: dict[tuple, Any] = {}

WHITE = (240, 240, 240)
GREY = (170, 170, 170)
RED = (255, 90, 80)
AMBER = (255, 190, 60)
GREEN = (120, 235, 110)


def font(size: int) -> Any:
    import pygame

    f = _FONTS.get(size)
    if f is None:
        if not pygame.font.get_init():
            pygame.font.init()
        f = _FONTS[size] = pygame.font.Font(None, size)
    return f


def small_text(surface: Any, text: str, pos: tuple[float, float], colour: tuple[int, int, int] = WHITE, *,
               size: int = 16, anchor: str = "topleft") -> tuple[int, int, int, int]:
    """Compact text (pygame's default font; the game's bitmap fonts are too wide for tables). Returns the rect."""
    key = (text, colour, size)
    img = _TEXT.get(key)
    if img is None:
        img = font(size).render(text, True, colour)
        if len(_TEXT) > 4000:
            _TEXT.clear()
        _TEXT[key] = img
    rect = img.get_rect(**{anchor: (int(pos[0]), int(pos[1]))})
    surface.blit(img, rect)
    return rect.x, rect.y, rect.w, rect.h


def fit(text: str, width_px: int, size: int = 16) -> str:
    """``text`` cut (with ``~``) to fit ``width_px`` in the compact font."""
    f = font(size)
    if f.size(text)[0] <= width_px:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if f.size(text[:mid] + "~")[0] <= width_px:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "~"


def box(surface: Any, rect: tuple[int, int, int, int], colour: tuple[int, int, int, int], radius: int = 6) -> None:
    import pygame

    x, y, w, h = rect
    s = pygame.Surface((max(1, w), max(1, h)), pygame.SRCALPHA)
    pygame.draw.rect(s, colour, s.get_rect(), border_radius=radius)
    surface.blit(s, (x, y))


class StatusOverlay:
    """The spectator's status line (top of the viewed field)."""

    def __init__(self, title: str = "") -> None:
        self.title = title

    def line(self, app: Any) -> tuple[str, tuple[int, int, int]]:
        d = app.driver
        ui = app.ui
        obs = d.observation()
        speed = "paused" if ui.paused else f"{ui.speed:g}x"
        parts = [self.title] if self.title else []
        parts.append(f"{speed}  t {obs.tick * DT:.1f}s  r{obs.round}")
        colour = WHITE
        err = getattr(d, "error", None)
        if err:
            last = [ln for ln in str(err).strip().splitlines() if ln.strip()][-1:]
            return "sim stopped: " + (last[0].strip() if last else "error"), RED
        if not getattr(d, "ready", True):
            parts.append("starting players (fork pool) ...")
            colour = AMBER
        busy = getattr(d, "busy", None)
        if busy is not None and busy[1] >= 0.05:
            names = getattr(d, "names", None)
            who = names[busy[0]] if names else f"p{busy[0]}"
            parts.append(f"{who} thinking {busy[1]:.1f}s")
            colour = AMBER
        if getattr(d, "over", False):
            parts.append("match over")
        return "  |  ".join(parts), colour

    def draw(self, surface: Any, app: Any) -> None:
        text, colour = self.line(app)
        g = app.hud.geo
        x, y, w, _h = g.left_field
        span = g.right_field[0] + g.right_field[2] - x
        text = fit(text, span - 16)
        box(surface, (x + 4, 34, span - 8, 20), (0, 0, 0, 150))
        small_text(surface, text, (x + 10, 37), colour)

    def key(self, name: str, app: Any) -> bool:
        return False
