"""Full placement validity for one side (research/maps/placement.md §3-4).  [WS3]

Chain (tower_placement::can_place): UI dead zones (UNKNOWN rects; ignored), cost (checked by the match),
``CMap::CanPlaceTower`` mask test (``data.mask.mask_allows``), then ``!DoesTowerOverlap`` against the
placing player's own towers on this side (existing ``CanBeOverlapped`` towers are skipped).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.mask import Footprint
    from bloonsim.engine.state import SideState


@dataclass(frozen=True, slots=True)
class PlacementCheck:
    ok: bool
    reason: str = ""  # "mask" | "bounds" | "overlap" | "" (ok)
    blocking_tower: int | None = None


def footprint_of(gd: "GameData", type_name: str) -> "Footprint":
    raise NotImplementedError("WS3")


def can_place(side: "SideState", gd: "GameData", map_name: str, type_name: str, x: float, y: float) -> PlacementCheck:
    raise NotImplementedError("WS3")
