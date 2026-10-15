"""Coordinate frames of the screen layer and the conversions between them.  [IO]

Frames, from the display to the simulator (docs/io/README.md §2):

* **screen points** (pt): global macOS display coordinates (CGEvent / CGWindowBounds; origin top-left of the main
  display, y down). Mouse events are posted in points.
* **frame px**: pixels of a captured image. A window capture covers the window bounds, so
  ``pt = window_origin_pt + px / backing_scale`` (2.0 on Retina, 1.0 otherwise). See :class:`WindowInfo`.
* **canonical px** (canon): the frame uniformly rescaled so that 1 logical game unit = 2 px, the resolution of the
  extracted art (assets.md §1.4). ``canon = frame_px * k``; ``k`` is found by calibration. Every reader works here,
  and layouts are written in canonical px (relative to the screen-left field). The bloonsim pygame UI canvas *is*
  canonical (``bloonsim.ui.render.CANVAS_SCALE == 2``).
* **side-local** (sim) units: ``(map_side, x, y)``, x in [0, 240), y in [0, 320): the mask / path / sim frame of
  one map side (``bloonsim.match.actions`` coordinates). ``side = (canon - field_origin[side]) / 2``.
* **game logical**: the binary's 480x320 layout (ES §1.5): by the convention of ``assets_local/maps/*/both.png`` the
  ``"left"`` side occupies x 0..240 and ``"right"`` 240..480. Where the real client puts each side on screen is
  measured by calibration, not assumed.
* **field-centre (wire)**: replay/network positions (REPLAY_FORMAT.md "Coordinates"): ``side = wire + (120, 160)``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Mapping

CANON_PX_PER_UNIT = 2.0
SIDE_W, SIDE_H = 240.0, 320.0
FIELD_W_CANON, FIELD_H_CANON = SIDE_W * CANON_PX_PER_UNIT, SIDE_H * CANON_PX_PER_UNIT
SIDES = ("left", "right")


@dataclass(frozen=True, slots=True)
class WindowInfo:
    """Where a captured frame lies on the display."""

    x_pt: float = 0.0  # top-left of the captured image, global points
    y_pt: float = 0.0
    w_pt: float = 0.0
    h_pt: float = 0.0
    backing_scale: float = 1.0  # image px per point
    window_id: int | None = None
    owner: str = ""
    title: str = ""

    def frame_to_screen(self, px: float, py: float) -> tuple[float, float]:
        return self.x_pt + px / self.backing_scale, self.y_pt + py / self.backing_scale

    def screen_to_frame(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.x_pt) * self.backing_scale, (y - self.y_pt) * self.backing_scale

    def contains_pt(self, x: float, y: float) -> bool:
        return self.x_pt <= x < self.x_pt + self.w_pt and self.y_pt <= y < self.y_pt + self.h_pt


@dataclass(frozen=True, slots=True)
class FrameGeometry:
    """Frame px <-> canonical px <-> side-local units, for one window size (from calibration)."""

    k: float  # canonical px per frame px (= 2 / frame px per unit)
    field_origin: Mapping[str, tuple[float, float]]  # canonical px of each map side's (0, 0)
    frame_size: tuple[int, int] = (0, 0)  # (w, h) frame px the geometry was calibrated on
    window: WindowInfo = field(default_factory=WindowInfo)

    # ---- derived ----
    @property
    def px_per_unit(self) -> float:
        """Frame px per logical unit."""
        return CANON_PX_PER_UNIT / self.k

    @property
    def screen_left_side(self) -> str:
        """The map side drawn further left on screen."""
        return min(SIDES, key=lambda s: self.field_origin[s][0])

    @property
    def canon_size(self) -> tuple[int, int]:
        return int(math.ceil(self.frame_size[0] * self.k)), int(math.ceil(self.frame_size[1] * self.k))

    def with_window(self, window: WindowInfo) -> "FrameGeometry":
        return replace(self, window=window)

    # ---- frame <-> canonical ----
    def frame_to_canon(self, px: float, py: float) -> tuple[float, float]:
        return px * self.k, py * self.k

    def canon_to_frame(self, cx: float, cy: float) -> tuple[float, float]:
        return cx / self.k, cy / self.k

    # ---- canonical <-> side-local ----
    def side_to_canon(self, side: str, x: float, y: float) -> tuple[float, float]:
        ox, oy = self.field_origin[side]
        return ox + x * CANON_PX_PER_UNIT, oy + y * CANON_PX_PER_UNIT

    def canon_to_side(self, cx: float, cy: float, *, margin: float = 0.0) -> tuple[str, float, float] | None:
        """(side, x, y) under a canonical point, or None outside both fields (``margin`` units of slack)."""
        for side in SIDES:
            ox, oy = self.field_origin[side]
            x, y = (cx - ox) / CANON_PX_PER_UNIT, (cy - oy) / CANON_PX_PER_UNIT
            if -margin <= x <= SIDE_W + margin and -margin <= y <= SIDE_H + margin:
                return side, x, y
        return None

    def field_rect_canon(self, side: str) -> tuple[float, float, float, float]:
        ox, oy = self.field_origin[side]
        return ox, oy, FIELD_W_CANON, FIELD_H_CANON

    def field_rect_frame(self, side: str) -> tuple[float, float, float, float]:
        x, y, w, h = self.field_rect_canon(side)
        return x / self.k, y / self.k, w / self.k, h / self.k

    # ---- side-local <-> frame / screen ----
    def side_to_frame(self, side: str, x: float, y: float) -> tuple[float, float]:
        return self.canon_to_frame(*self.side_to_canon(side, x, y))

    def frame_to_side(self, px: float, py: float) -> tuple[str, float, float] | None:
        return self.canon_to_side(*self.frame_to_canon(px, py))

    def side_to_screen(self, side: str, x: float, y: float) -> tuple[float, float]:
        return self.window.frame_to_screen(*self.side_to_frame(side, x, y))

    def canon_to_screen(self, cx: float, cy: float) -> tuple[float, float]:
        return self.window.frame_to_screen(*self.canon_to_frame(cx, cy))

    def screen_to_canon(self, x: float, y: float) -> tuple[float, float]:
        return self.frame_to_canon(*self.window.screen_to_frame(x, y))

    # ---- serialization ----
    def to_json(self) -> dict:
        w = self.window
        return {"k": self.k, "field_origin": {s: list(v) for s, v in self.field_origin.items()},
                "frame_size": list(self.frame_size),
                "window": {"x_pt": w.x_pt, "y_pt": w.y_pt, "w_pt": w.w_pt, "h_pt": w.h_pt,
                           "backing_scale": w.backing_scale, "window_id": w.window_id, "owner": w.owner,
                           "title": w.title}}

    @classmethod
    def from_json(cls, d: Mapping) -> "FrameGeometry":
        w = d.get("window") or {}
        return cls(k=float(d["k"]), field_origin={s: (float(v[0]), float(v[1])) for s, v in d["field_origin"].items()},
                   frame_size=(int(d.get("frame_size", (0, 0))[0]), int(d.get("frame_size", (0, 0))[1])),
                   window=WindowInfo(**{key: w[key] for key in w}))


# ---- other frames (pure functions) ----

def game_logical_to_side(lx: float, ly: float) -> tuple[str, float, float]:
    """The binary's 480x320 logical layout -> side-local (both.png convention: left side at x < 240)."""
    return ("left", lx, ly) if lx < SIDE_W else ("right", lx - SIDE_W, ly)


def side_to_game_logical(side: str, x: float, y: float) -> tuple[float, float]:
    return (x, y) if side == "left" else (x + SIDE_W, y)


def wire_to_side(wx: float, wy: float) -> tuple[float, float]:
    """Field-centre (replay / network event 15, 51) -> side-local."""
    return wx + SIDE_W / 2, wy + SIDE_H / 2


def side_to_wire(x: float, y: float) -> tuple[float, float]:
    return x - SIDE_W / 2, y - SIDE_H / 2


def sim_ui_geometry(scale: float = 1.0, offset: tuple[float, float] = (0.0, 0.0),
                    window: WindowInfo | None = None) -> FrameGeometry:
    """Exact geometry of a frame showing the bloonsim pygame canvas scaled by ``scale`` and placed at ``offset``
    (frame px) -- the synthetic test frames."""
    from bloonsim.ui.render import Layout

    lay = Layout()
    ox, oy = offset
    k = 1.0 / scale
    # canonical = frame * k, and the canvas sits at frame offset (ox, oy): canvas px c -> frame px ox + c*scale
    # -> canonical (ox + c*scale) * k = ox*k + c
    org = {s: (lay.field_rect(s)[0] + ox * k, lay.field_rect(s)[1] + oy * k) for s in SIDES}
    w, h = lay.size
    return FrameGeometry(k=k, field_origin=org, frame_size=(int(round(w * scale + ox)), int(round(h * scale + oy))),
                         window=window or WindowInfo())
