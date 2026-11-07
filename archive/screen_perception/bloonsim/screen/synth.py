"""Synthetic, labelled frames: an Observation drawn by the bloonsim UI with the real art, then scaled, offset into
a larger "window", and degraded with noise / blur.  [IO]

This is the offline test bed of the screen layer (no game, no screen capture). The canvas is the bloonsim pygame
UI (``bloonsim.ui``), whose HUD is a mimic of the game's art, so the frame tests the readers and the closed loop,
not the real client's HUD arrangement (UNKNOWN; LIVE_CALIBRATION.md). pygame is imported lazily with the SDL dummy
video driver.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from bloonsim.screen.geometry import FrameGeometry, WindowInfo, sim_ui_geometry
from bloonsim.screen.imaging import add_noise, rescale

#: The bloonsim UI's "YOU" / "OPPONENT" banners over the top of each field (side units; ``field_occluders``).
SIM_UI_OCCLUDERS: tuple[tuple[float, float, float, float], ...] = ((240 / 2 - 65 / 2, 2, 65, 13),)


def ensure_pygame() -> Any:
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    import pygame

    if not pygame.get_init():
        pygame.init()
    if pygame.display.get_surface() is None:
        pygame.display.set_mode((64, 64))
    return pygame


@dataclass(frozen=True, slots=True)
class RotTower:
    """A ``TowerView`` stand-in with a facing angle (the renderer reads ``angle`` when present)."""

    id: int
    type_name: str
    x: float
    y: float
    p1: int = 0
    p2: int = 0
    kind: str = "tower"
    targeting: str | None = "First"
    ability_ready: tuple = ()
    sell_value: int | None = None
    angle: float = 0.0


def surface_to_array(surf: Any) -> np.ndarray:
    import pygame

    w, h = surf.get_size()
    return np.frombuffer(pygame.image.tobytes(surf, "RGB"), dtype=np.uint8).reshape(h, w, 3).copy()


def _game_like_renderer_cls() -> Any:
    from bloonsim.ui.render import Renderer, alpha_circle, blit_sprite

    class GameLikeRenderer(Renderer):
        """The bloonsim renderer without its "p1/p2" tier labels under towers (the game draws none)."""

        def _draw_tower(self, side: str, tv: Any, selected: bool = False) -> None:
            sprite = self.assets.tower_sprite(tv.type_name, tv.p1, tv.p2)
            if sprite is None:
                return Renderer._draw_tower(self, side, tv, selected)
            pos = self.transform.to_screen_f(side, tv.x, tv.y)
            blit_sprite(self.surface, sprite, pos, angle_deg=float(getattr(tv, "angle", 0.0) or 0.0))
            if selected:
                alpha_circle(self.surface, (255, 255, 120, 200), pos, 22, width=2)

    return GameLikeRenderer


@dataclass
class SimUiRenderer:
    """Renders Observations like the bloonsim window (canvas = canonical px). ``tier_labels=False`` drops the
    window's debug-style "p1/p2" labels under towers, which the real game does not draw."""

    map_name: str
    gd: Any = None
    catalog: Any = None
    assets: Any = None
    tier_labels: bool = False
    _renderer: Any = field(default=None, repr=False)

    def __post_init__(self) -> None:
        ensure_pygame()
        from bloonsim.ui.assets import make_asset_store
        from bloonsim.ui.catalog import make_catalog

        if self.catalog is None:
            self.catalog = make_catalog(self.gd)
        if self.assets is None:
            self.assets = make_asset_store(self.catalog.json_root)

    def render(self, obs: Any, ui: Any = None) -> np.ndarray:
        """Draw one frame. The renderer persists between calls (MOAB-class headings come from the previous
        frame's positions, as in the window)."""
        pygame = ensure_pygame()
        from bloonsim.ui.hud import Hud, UiState
        from bloonsim.ui.render import Layout, Renderer

        lay = Layout()
        if self._renderer is None:
            canvas = pygame.Surface(lay.size)
            cls = Renderer if self.tier_labels else _game_like_renderer_cls()
            self._renderer = cls(canvas, self.assets, lay.transform(), catalog=self.catalog,
                                 map_name=self.map_name, layout=lay)
        canvas = self._renderer.surface
        canvas.fill((0, 0, 0))
        ui = ui if ui is not None else UiState()
        self._renderer.draw(obs, ui)
        hud = Hud(self.assets, self.catalog, lay)
        hud.observe(obs, ui)
        hud.draw(canvas, obs, ui)
        return surface_to_array(canvas)


def make_observation(gd: Any, *, my_side: str = "left", cash: float = 650.0, income: float = 250.0, lives: int = 150,
                     rnd: int = 10, towers: tuple = (), opp_towers: tuple = (), bloons: tuple = (),
                     opp_bloons: tuple = (), loadout: tuple[str, ...] = ("DartMonkey", "TackTower", "BananaFarm"),
                     powers: tuple | None = None, tick: int = 3000, phase: str = "ROUND",
                     next_income_in: float = 3.0, round_unlocked: bool = True) -> Any:
    """A hand-built Observation for synthetic scenes (towers / bloons placed freely, prices from GameData)."""
    from bloonsim.match.observation import BoardView, Observation, PlayerView, PowerView, SendOption

    if powers is None:
        powers = tuple(PowerView(p, 3, 0.0) for p in ("TowerPower_Boost", "BloonPower_Boost",
                                                       "TrackPower_RedHotSpikes"))
    menu = []
    for d in gd.sends:
        moab = d.bloon in ("MOAB", "BFB", "ZOMG")
        unlocked = round_unlocked and rnd >= d.effective_unlock_round(gd.rules)
        menu.append(SendOption(d.name, float(d.cost), None if moab or rnd < 12 else round(float(d.cost) * 2.2, 2),
                               None if moab or rnd < 8 else round(float(d.cost) * 1.8, 2), float(d.income_change),
                               unlocked))
    opp = "right" if my_side == "left" else "left"
    return Observation(
        player=0, tick=tick, time=tick / 60.0, round=rnd, round_phase=phase, next_round_in=None,
        next_income_in=next_income_in, me=PlayerView(0, cash, income, lives, tuple(powers), tuple(loadout)),
        opponent=PlayerView(1, None, None, None, None, None),
        my_board=BoardView(0, my_side, tuple(towers), tuple(bloons), (), ()),
        opponent_board=BoardView(1, opp, tuple(opp_towers), tuple(opp_bloons), None, None),
        send_menu=tuple(menu), events=(), action_results=(), match_over=False, winner=None)


def free_spots(gd: Any, map_name: str, side: str, type_name: str, n: int, *, seed: int = 0,
               min_gap: float = 26.0, margin: float = 22.0, avoid: np.ndarray | None = None,
               avoid_radius: float = 16.0) -> list[tuple[float, float]]:
    """``n`` legal, well separated placements for ``type_name`` (mask check only), deterministic. ``avoid``: a
    (320, 240) bool image of areas to keep ``avoid_radius`` units away from (trees drawn over towers, the path)."""
    from bloonsim.data.mask import Footprint, mask_allows

    td = gd.towers[type_name]
    fp = Footprint(in_water=td.can_be_placed_in_water, on_land=td.can_be_placed_on_land,
                   on_path=td.can_be_placed_on_path, anywhere=td.can_be_placed_anywhere,
                   can_be_overlapped=td.can_be_overlapped, use_radius=td.use_radius_placement,
                   radius=td.placement_radius, w=td.placement_w, h=td.placement_h)
    mask = gd.map(map_name).sides[side].mask
    rng = np.random.default_rng(seed)
    out: list[tuple[float, float]] = []
    for _ in range(4000):
        x, y = float(rng.uniform(margin, 240 - margin)), float(rng.uniform(margin + 12, 320 - margin))
        if not mask_allows(mask, fp, x, y):
            continue
        if avoid is not None:
            r = int(avoid_radius)
            sub = avoid[max(0, int(y) - r):int(y) + r + 1, max(0, int(x) - r):int(x) + r + 1]
            if sub.any():
                continue
        if all((x - a) ** 2 + (y - b) ** 2 >= min_gap ** 2 for a, b in out):
            out.append((x, y))
            if len(out) >= n:
                break
    return out


@dataclass(frozen=True, slots=True)
class Degrade:
    scale: float = 1.0  # frame px per canvas px
    offset: tuple[int, int] = (0, 0)  # canvas top-left in the frame
    pad: tuple[int, int] = (0, 0)  # extra frame px right / below
    noise: float = 0.0  # gaussian sigma (0..255)
    blur: float = 0.0  # gaussian blur sigma (frame px)
    background: tuple[int, int, int] = (18, 18, 22)
    jpeg_quality: int | None = None
    seed: int = 0


def embed(canvas: np.ndarray, d: Degrade, window: WindowInfo | None = None) -> tuple[np.ndarray, FrameGeometry]:
    """Place the canvas in a larger frame; returns the frame and its exact geometry."""
    img = rescale(canvas, d.scale, "bilinear") if abs(d.scale - 1.0) > 1e-9 else canvas
    ox, oy = d.offset
    H = img.shape[0] + oy + d.pad[1]
    W = img.shape[1] + ox + d.pad[0]
    frame = np.empty((H, W, 3), dtype=np.uint8)
    frame[:] = d.background
    frame[oy:oy + img.shape[0], ox:ox + img.shape[1]] = img
    if d.blur > 0:
        from scipy.ndimage import gaussian_filter

        frame = np.clip(gaussian_filter(frame.astype(np.float32), (d.blur, d.blur, 0)), 0, 255).astype(np.uint8)
    if d.noise > 0:
        frame = add_noise(frame, d.noise, np.random.default_rng(d.seed))
    if d.jpeg_quality is not None:
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.fromarray(frame).save(buf, "JPEG", quality=int(d.jpeg_quality))
        frame = np.asarray(Image.open(io.BytesIO(buf.getvalue())).convert("RGB")).copy()
    geo = sim_ui_geometry(d.scale, (float(ox), float(oy)), window)
    geo = FrameGeometry(k=geo.k, field_origin=geo.field_origin, frame_size=(W, H), window=geo.window)
    return frame, geo
