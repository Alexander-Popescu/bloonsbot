"""Draw an Observation (both map sides, towers, bloons, pickups, range circles, placement preview).  [WS6]

Screen layout: the two 240x320 sides side by side (left = ``"left"`` file), scaled by ``UiOptions.scale``.
``ScreenTransform`` maps screen px <-> (side, side-local map px) and is the only place where coordinates change
frame. Rendering is read-only.

The UI draws into a fixed *canvas* at 2 canvas px per map px, the native resolution of the extracted art
(assets.md §1.4), so every sprite is drawn 1:1. The app scales the canvas to the window. Canvas layout
(the on-screen arrangement of the real game is UNKNOWN, assets.md §4.4; this mimics its HUD art)::

    +--------+-----------------+--+-----------------+--------+
    | side   |   "left" side   |c |  "right" side   | side   |   640
    | HUD    |    480 x 640    |  |    480 x 640    | HUD    |
    +--------+-----------------+--+-----------------+--------+
    |            lower HUD: send menu (two rows)              |   LOWER_H
    +----------------------------------------------------------+
      188            480         52        480          188

Only the human's ``Observation`` is drawn. This module must not import ``bloonsim.match.state``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.match.observation import BoardView, Observation
    from bloonsim.ui.assets import AssetStore, Sprite
    from bloonsim.ui.catalog import UiCatalog

SIDE_W, SIDE_H = 240, 320  # map px (constants.SIDE_WIDTH / SIDE_HEIGHT)
CANVAS_SCALE = 2.0  # canvas px per map px (= texture px per unit)
PANEL_W = 188  # side_hud_bg width
CENTRE_W = 52  # centre_strip_bg width
FIELD_W, FIELD_H = int(SIDE_W * CANVAS_SCALE), int(SIDE_H * CANVAS_SCALE)
LOWER_H = 150


@dataclass(frozen=True, slots=True)
class Layout:
    """Canvas rectangles (x, y, w, h)."""

    left_panel: tuple[int, int, int, int] = (0, 0, PANEL_W, FIELD_H)
    left_field: tuple[int, int, int, int] = (PANEL_W, 0, FIELD_W, FIELD_H)
    centre: tuple[int, int, int, int] = (PANEL_W + FIELD_W, 0, CENTRE_W, FIELD_H)
    right_field: tuple[int, int, int, int] = (PANEL_W + FIELD_W + CENTRE_W, 0, FIELD_W, FIELD_H)
    right_panel: tuple[int, int, int, int] = (PANEL_W + 2 * FIELD_W + CENTRE_W, 0, PANEL_W, FIELD_H)
    lower: tuple[int, int, int, int] = (0, FIELD_H, 2 * PANEL_W + 2 * FIELD_W + CENTRE_W, LOWER_H)

    @property
    def size(self) -> tuple[int, int]:
        return self.lower[2], FIELD_H + LOWER_H

    def field_rect(self, map_side: str) -> tuple[int, int, int, int]:
        return self.left_field if map_side == "left" else self.right_field

    def transform(self) -> "ScreenTransform":
        return ScreenTransform(CANVAS_SCALE, ((self.left_field[0], self.left_field[1]),
                                              (self.right_field[0], self.right_field[1])))


@dataclass(frozen=True, slots=True)
class ScreenTransform:
    scale: float
    side_origin_px: tuple[tuple[int, int], tuple[int, int]]  # screen origin of the "left" and "right" sides

    def _origin(self, map_side: str) -> tuple[int, int]:
        return self.side_origin_px[0] if map_side == "left" else self.side_origin_px[1]

    def to_screen_f(self, map_side: str, x: float, y: float) -> tuple[float, float]:
        ox, oy = self._origin(map_side)
        return ox + x * self.scale, oy + y * self.scale

    def to_screen(self, map_side: str, x: float, y: float) -> tuple[int, int]:
        sx, sy = self.to_screen_f(map_side, x, y)
        return int(math.floor(sx + 0.5)), int(math.floor(sy + 0.5))

    def to_map(self, sx: int, sy: int) -> tuple[str, float, float] | None:
        """(map side, x, y) under a screen pixel, or None outside both sides.

        The far edges are inclusive so that ``to_map(to_screen(p))`` holds for every point of the side (a point at
        x = 239.9 can round to the pixel just past the last one)."""
        w, h = SIDE_W * self.scale, SIDE_H * self.scale
        for side in ("left", "right"):
            ox, oy = self._origin(side)
            if ox <= sx <= ox + w and oy <= sy <= oy + h:
                return side, (sx - ox) / self.scale, (sy - oy) / self.scale
        return None


# --------------------------------------------------------------------------------------------------
# Drawing helpers (shared with hud.py)
# --------------------------------------------------------------------------------------------------

#: Fallback colours (assets.md §3.2 tints; the others are picked to resemble the frames).
BLOON_COLOURS: dict[str, tuple[int, int, int]] = {
    "Red": (255, 26, 26), "Blue": (0, 168, 255), "Green": (61, 212, 0), "Yellow": (255, 232, 0),
    "Pink": (255, 120, 166), "Black": (42, 43, 43), "White": (240, 240, 240), "Lead": (120, 125, 135),
    "Zebra": (200, 200, 200), "Rainbow": (255, 160, 40), "Ceramic": (150, 90, 40), "MOAB": (40, 110, 220),
    "BFB": (200, 30, 30), "ZOMG": (60, 160, 40),
}

_ROT_CACHE: dict[tuple[int, int, int], Any] = {}


def blit_sprite(dst: Any, sprite: "Sprite", pos: tuple[float, float], angle_deg: float = 0.0, scale: float = 1.0,
                alpha: int | None = None) -> None:
    """Draw ``sprite`` with its logical origin at canvas ``pos``; positive angles turn clockwise (assets.md §2.1)."""
    import pygame

    surf = sprite.surface
    ox, oy = sprite.origin
    if angle_deg == 0.0 and scale == 1.0:
        img = surf
        x, y = pos[0] - ox, pos[1] - oy
        if alpha is not None:
            img = surf.copy()
            img.set_alpha(alpha)
        dst.blit(img, (int(round(x)), int(round(y))))
        return
    a_q = int(round(angle_deg / 3.0)) * 3 % 360
    key = (id(surf), a_q, int(round(scale * 1000)))
    img = _ROT_CACHE.get(key)
    if img is None:
        img = pygame.transform.rotozoom(surf, -a_q, scale)
        if len(_ROT_CACHE) > 4000:
            _ROT_CACHE.clear()
        _ROT_CACHE[key] = img
    w, h = surf.get_size()
    cx, cy = w / 2 - ox, h / 2 - oy
    a = math.radians(a_q)
    rx = (cx * math.cos(a) - cy * math.sin(a)) * scale
    ry = (cx * math.sin(a) + cy * math.cos(a)) * scale
    if alpha is not None:
        img = img.copy()
        img.set_alpha(alpha)
    dst.blit(img, img.get_rect(center=(int(round(pos[0] + rx)), int(round(pos[1] + ry)))))


def alpha_circle(dst: Any, colour: tuple[int, int, int, int], centre: tuple[float, float], radius: float,
                 width: int = 0) -> None:
    import pygame

    r = max(1, int(round(radius)))
    tmp = pygame.Surface((2 * r + 2, 2 * r + 2), pygame.SRCALPHA)
    pygame.draw.circle(tmp, colour, (r + 1, r + 1), r, width)
    dst.blit(tmp, (int(round(centre[0])) - r - 1, int(round(centre[1])) - r - 1))


_TEXT_CACHE: dict[tuple, Any] = {}


def draw_text(dst: Any, assets: "AssetStore", text: str, pos: tuple[float, float], *,
              font: str = "oetztype_22_black_stroke", size: float = 1.0, colour: tuple[int, int, int] | None = None,
              anchor: str = "topleft") -> tuple[int, int, int, int]:
    """Bitmap-font text (game fonts, assets.md §1.3) scaled by ``size``. Returns the drawn rect."""
    import pygame

    key = (id(assets), font, text, size, colour)
    img = _TEXT_CACHE.get(key)
    if img is None:
        f = assets.font(font, fallback_size=max(10, int(28 * size)))
        img = f.render(text, colour)
        if size != 1.0 and hasattr(f, "chars"):
            w, h = img.get_size()
            img = pygame.transform.smoothscale(img, (max(1, int(w * size)), max(1, int(h * size))))
        if len(_TEXT_CACHE) > 3000:
            _TEXT_CACHE.clear()
        _TEXT_CACHE[key] = img
    rect = img.get_rect(**{anchor: (int(pos[0]), int(pos[1]))})
    dst.blit(img, rect)
    return rect.x, rect.y, rect.w, rect.h


def scaled(assets: "AssetStore", frame: str | None, size: tuple[int, int] | None = None, *,
           fit: tuple[int, int] | None = None, flip_x: bool = False) -> Any:
    """A HUD frame, optionally scaled to ``size`` or to fit in ``fit`` (aspect kept); cached."""
    import pygame

    if not frame:
        return None
    key = ("frame", id(assets), frame, size, fit, flip_x)
    img = _TEXT_CACHE.get(key)
    if img is not None:
        return img
    src = assets.frame(frame)
    if src is None:
        return None
    img = src
    if fit is not None:
        w, h = src.get_size()
        k = min(fit[0] / w, fit[1] / h)
        img = pygame.transform.smoothscale(src, (max(1, int(w * k)), max(1, int(h * k))))
    elif size is not None and size != src.get_size():
        img = pygame.transform.smoothscale(src, size)
    if flip_x:
        img = pygame.transform.flip(img, True, False)
    _TEXT_CACHE[key] = img
    return img


# --------------------------------------------------------------------------------------------------
# Renderer
# --------------------------------------------------------------------------------------------------


class Renderer:
    def __init__(self, surface: Any, assets: "AssetStore", transform: ScreenTransform, *,
                 catalog: "UiCatalog | None" = None, map_name: str | None = None,
                 layout: Layout | None = None) -> None:
        self.surface = surface
        self.assets = assets
        self.transform = transform
        self.catalog = catalog
        self.map_name = map_name
        self.layout = layout or Layout()
        #: the field banners (own side, other side): a spectator shows whose side it is
        self.side_labels: tuple[str, str] = ("YOU", "OPPONENT")
        self._last_pos: dict[tuple[str, int], tuple[float, float, float]] = {}  # bloon heading (UI-only)
        self._ground_cache: dict[str, Any] = {}

    # ---- public ----
    def draw(self, obs: "Observation", ui_state: Any) -> None:
        for board in (obs.my_board, obs.opponent_board):
            self._draw_side(board, own=board is obs.my_board, obs=obs, ui=ui_state)

    # ---- one side ----
    def _draw_side(self, board: "BoardView", own: bool, obs: "Observation", ui: Any) -> None:
        import pygame

        side = board.map_side
        rect = pygame.Rect(self.layout.field_rect(side))
        surf = self.surface
        old_clip = surf.get_clip()
        surf.set_clip(rect)
        layers = self.assets.map_layers(self.map_name, side) if self.map_name else None
        surf.blit(self._ground(side, layers), rect.topleft)
        if layers is not None:
            for img in layers[1]:
                surf.blit(img, rect.topleft)
        if getattr(ui, "debug", False):
            self._draw_paths(side)
        if board.towers is not None:
            sel = getattr(ui, "selected_tower", None) if own else None
            for tv in board.towers:
                if tv.id == sel:
                    self._range_circle(side, tv.type_name, tv.x, tv.y, tv.p1, tv.p2, (255, 255, 255, 60),
                                       seq=self._seq(ui, tv.id))
            for tv in board.towers:
                self._draw_tower(side, tv, selected=(tv.id == sel))
        if board.bloons is not None:
            ground = [b for b in board.bloons if not self._is_air(b.type_name)]
            air = [b for b in board.bloons if self._is_air(b.type_name)]
            seen = set()
            for b in ground + air:
                self._draw_bloon(side, b)
                seen.add((side, b.id))
            for k in [k for k in self._last_pos if k[0] == side and k not in seen]:
                del self._last_pos[k]
        if board.collectables is not None:
            for c in board.collectables:
                self._draw_collectable(side, c)
        if layers is not None:
            for img in layers[2]:
                surf.blit(img, rect.topleft)
        if own:
            self._draw_preview(side, board, obs, ui)
        if getattr(ui, "debug", False) and board.bloons is not None:
            for b in board.bloons:
                draw_text(surf, self.assets, str(b.id), self.transform.to_screen(side, b.x, b.y),
                          font="oetztype_20_black_stroke", size=0.6, anchor="center")
        self._side_banner(side, own)
        surf.set_clip(old_clip)

    def _ground(self, side: str, layers: Any) -> Any:
        import pygame

        key = f"{self.map_name}:{side}"
        img = self._ground_cache.get(key)
        if img is not None:
            return img
        img = pygame.Surface((FIELD_W, FIELD_H))
        bg = None
        if self.map_name:
            if layers is not None and layers[0]:
                bg = pygame.Surface((FIELD_W, FIELD_H), pygame.SRCALPHA)
                for layer in layers[0]:
                    bg.blit(layer, (0, 0))
            else:
                bg = self.assets.map_background(self.map_name, side)
        if bg is not None:
            img.fill((0, 0, 0))
            img.blit(bg, (0, 0))
        else:
            img.fill((86, 160, 60))  # shape fallback: grass + the track polylines
            self._draw_track_fallback(img, side)
        self._ground_cache[key] = img
        return img

    def _draw_track_fallback(self, img: Any, side: str) -> None:
        import pygame

        if self.catalog is None or not self.map_name:
            return
        pd = self.catalog.path(self.map_name, side)
        if pd is None:
            return
        for node in pd.nodes:
            pts = [(x * CANVAS_SCALE, y * CANVAS_SCALE) for x, y in node]
            if len(pts) >= 2:
                pygame.draw.lines(img, (225, 215, 180), False, pts, 34)
                for p in pts:
                    pygame.draw.circle(img, (225, 215, 180), (int(p[0]), int(p[1])), 17)

    def _draw_paths(self, side: str) -> None:
        import pygame

        if self.catalog is None or not self.map_name:
            return
        pd = self.catalog.path(self.map_name, side)
        if pd is None:
            return
        for i, node in enumerate(pd.nodes):
            pts = [self.transform.to_screen(side, x, y) for x, y in node]
            if len(pts) >= 2:
                pygame.draw.lines(self.surface, (0, 255, 255), False, pts, 2)
                draw_text(self.surface, self.assets, f"n{i}", pts[0], font="oetztype_20_black_stroke", size=0.6)

    def _side_banner(self, side: str, own: bool) -> None:
        import pygame

        x, y, w, _h = self.layout.field_rect(side)
        label = self.side_labels[0] if own else self.side_labels[1]
        tw = max(90, 14 * len(label) + 20)
        box = pygame.Surface((tw, 26), pygame.SRCALPHA)
        pygame.draw.rect(box, (20, 60, 140, 170) if own else (140, 30, 30, 170), box.get_rect(), border_radius=10)
        self.surface.blit(box, (x + w // 2 - tw // 2, y + 4))
        draw_text(self.surface, self.assets, label, (x + w // 2, y + 17), font="oetztype_22_black_stroke",
                  size=0.75, anchor="center")

    # ---- entities ----
    @staticmethod
    def _seq(ui: Any, tower_id: int) -> tuple[int, ...] | None:
        orders = getattr(ui, "upgrade_orders", None) or {}
        seq = orders.get(tower_id)
        return tuple(seq) if seq is not None else None

    def _is_air(self, type_name: str) -> bool:
        return (self.assets.bloon_info(type_name).get("draw_layer") or "") == "Air"

    def _range_circle(self, side: str, type_name: str, x: float, y: float, p1: int, p2: int,
                      colour: tuple[int, int, int, int], seq: tuple[int, ...] | None = None) -> None:
        rng = self.catalog.tower_range(type_name, p1, p2, seq) if self.catalog else None
        if not rng:
            return
        c = self.transform.to_screen_f(side, x, y)
        r = rng * self.transform.scale
        alpha_circle(self.surface, colour, c, r)
        alpha_circle(self.surface, (colour[0], colour[1], colour[2], min(255, colour[3] * 3)), c, r, width=2)

    def _draw_tower(self, side: str, tv: Any, selected: bool = False) -> None:
        import pygame

        pos = self.transform.to_screen_f(side, tv.x, tv.y)
        sprite = self.assets.tower_sprite(tv.type_name, tv.p1, tv.p2)
        angle = float(getattr(tv, "angle", 0.0) or 0.0)
        if sprite is not None:
            blit_sprite(self.surface, sprite, pos, angle_deg=angle)
        else:
            ti = self.catalog.tower(tv.type_name) if self.catalog else None
            r = max(8.0, (ti.placement_radius if ti and ti.placement_radius else 8.0)) * self.transform.scale
            pygame.draw.circle(self.surface, (120, 80, 40), (int(pos[0]), int(pos[1])), int(r))
            pygame.draw.circle(self.surface, (20, 20, 20), (int(pos[0]), int(pos[1])), int(r), 2)
            draw_text(self.surface, self.assets, "".join(c for c in tv.type_name if c.isupper())[:3] or "T",
                      pos, font="oetztype_20_black_stroke", size=0.7, anchor="center")
        if tv.p1 or tv.p2:
            draw_text(self.surface, self.assets, f"{tv.p1}/{tv.p2}", (pos[0], pos[1] + 26),
                      font="oetztype_20_black_stroke", size=0.55, anchor="center")
        if selected:
            alpha_circle(self.surface, (255, 255, 120, 200), pos, 22, width=2)

    def _draw_bloon(self, side: str, b: Any) -> None:
        import pygame

        pos = self.transform.to_screen_f(side, b.x, b.y)
        key = (side, b.id)
        angle = 0.0
        prev = self._last_pos.get(key)
        if prev is not None:
            dx, dy = b.x - prev[0], b.y - prev[1]
            angle = math.degrees(math.atan2(dx, -dy)) if (dx * dx + dy * dy) > 1e-6 else prev[2]
        self._last_pos[key] = (b.x, b.y, angle)
        info = self.assets.bloon_info(b.type_name)
        stage = self.assets.damage_stage(b.type_name, b.health)
        sprite = self.assets.bloon_sprite(b.type_name, b.camo, b.regrow, stage)
        if sprite is not None:
            rot = angle if info.get("rotate_to_path_direction") else 0.0
            blit_sprite(self.surface, sprite, pos, angle_deg=rot, scale=self.assets.bloon_scale(b.type_name))
            return
        r = (self.assets.bloon_radius(b.type_name) or 10.0) * self.transform.scale
        col = BLOON_COLOURS.get(b.type_name, (200, 200, 200))
        ip = (int(pos[0]), int(pos[1]))
        pygame.draw.circle(self.surface, col, ip, int(r))
        pygame.draw.circle(self.surface, (20, 20, 20), ip, int(r), 2)
        if b.camo:
            for dx, dy in ((-0.4, -0.3), (0.3, 0.1), (-0.1, 0.45)):
                pygame.draw.circle(self.surface, (40, 90, 30), (int(ip[0] + dx * r), int(ip[1] + dy * r)),
                                   max(2, int(r * 0.25)))
        if b.regrow:
            pygame.draw.circle(self.surface, (255, 110, 180), ip, int(r) + 3, 2)

    def _draw_collectable(self, side: str, c: Any) -> None:
        import pygame

        pos = self.transform.to_screen_f(side, c.x, c.y)
        img = self.assets.frame("bananas")
        if img is not None:
            self.surface.blit(img, img.get_rect(center=(int(pos[0]), int(pos[1]))))
        else:
            pygame.draw.ellipse(self.surface, (250, 220, 40), (pos[0] - 12, pos[1] - 8, 24, 16))
            pygame.draw.ellipse(self.surface, (90, 70, 10), (pos[0] - 12, pos[1] - 8, 24, 16), 2)

    def _draw_preview(self, side: str, board: "BoardView", obs: "Observation", ui: Any) -> None:
        hover = getattr(ui, "hover", None)
        if not hover or hover[0] != side:
            return
        _s, x, y = hover
        pos = self.transform.to_screen_f(side, x, y)
        placing = getattr(ui, "placing", None)
        if placing:
            towers = tuple((t.type_name, t.x, t.y) for t in (board.towers or ()))
            ok = self.catalog.placement_ok(self.map_name or "", side, placing, x, y, towers) if self.catalog else None
            colour = (255, 255, 255, 50) if ok is None else (90, 255, 90, 50) if ok else (255, 40, 40, 70)
            self._range_circle(side, placing, x, y, 0, 0, colour)
            sprite = self.assets.tower_sprite(placing, 0, 0)
            if sprite is not None:
                blit_sprite(self.surface, sprite, pos, alpha=170)
            ti = self.catalog.tower(placing) if self.catalog else None
            if ti and ti.use_radius and ti.placement_radius:
                alpha_circle(self.surface, (colour[0], colour[1], colour[2], 200), pos,
                             ti.placement_radius * self.transform.scale, width=2)
            return
        power = getattr(ui, "placing_power", None)
        if power:
            pi = self.catalog.power(power) if self.catalog else None
            img = scaled(self.assets, pi.hud_icon if pi else None, fit=(48, 48))
            if img is not None:
                img = img.copy()
                img.set_alpha(190)
                self.surface.blit(img, img.get_rect(center=(int(pos[0]), int(pos[1]))))
            r = (pi.placement_radius if pi and pi.placement_radius else 8.0) * self.transform.scale
            alpha_circle(self.surface, (255, 120, 40, 200), pos, r, width=2)
