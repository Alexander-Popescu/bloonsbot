"""Draw an Observation (both map sides, towers, bloons, pickups, range circles, placement preview).  [WS6]

Screen layout: the two 240x320 sides side by side (left = ``"left"`` file), scaled by ``UiOptions.scale``.
``ScreenTransform`` maps screen px <-> (side, side-local map px) and is the only place where coordinates change
frame. Rendering is read-only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.match.observation import Observation
    from bloonsim.ui.assets import AssetStore


@dataclass(frozen=True, slots=True)
class ScreenTransform:
    scale: float
    side_origin_px: tuple[tuple[int, int], tuple[int, int]]  # screen origin of the "left" and "right" sides

    def to_screen(self, map_side: str, x: float, y: float) -> tuple[int, int]:
        raise NotImplementedError("WS6")

    def to_map(self, sx: int, sy: int) -> tuple[str, float, float] | None:
        """(map side, x, y) under a screen pixel, or None outside both sides."""
        raise NotImplementedError("WS6")


class Renderer:
    def __init__(self, surface: Any, assets: "AssetStore", transform: ScreenTransform) -> None:
        self.surface = surface
        self.assets = assets
        self.transform = transform

    def draw(self, obs: "Observation", ui_state: Any) -> None:
        raise NotImplementedError("WS6")
