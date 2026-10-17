"""Full placement validity for one side (research/maps/placement.md §3-4).  [WS3]

Chain (tower_placement::can_place): UI dead zones (UNKNOWN rects; ignored), cost (checked by the match),
``CMap::CanPlaceTower`` mask test (``data.mask.mask_allows``), then ``!DoesTowerOverlap`` against the
placing player's own towers on this side (existing ``CanBeOverlapped`` towers are skipped).

WS3 notes:
* The mask test includes the side-rect bounds test (``tools/decode_mask.py``); a failure is reported as
  ``"bounds"`` when the footprint leaves the side rect and the tower type is bounds-tested (land-only or
  water-only towers), else as ``"mask"``.
* Only placed towers (``kind == "tower"``) and sub-towers block; aircraft and power objects do not (INFERRED:
  they are not in the tower manager's placement list).
* The sides are separate fields, so "own towers on this side" = every tower of ``side`` owned by the side owner.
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
    from bloonsim.data.mask import Footprint

    td = gd.towers[type_name]
    if callable(getattr(td, "footprint", None)):  # WS1's TowerDef.footprint() (single source of truth)
        return td.footprint()
    return Footprint(in_water=bool(td.can_be_placed_in_water), on_land=bool(td.can_be_placed_on_land),
                     on_path=bool(td.can_be_placed_on_path), anywhere=bool(td.can_be_placed_anywhere),
                     can_be_overlapped=bool(td.can_be_overlapped), use_radius=bool(td.use_radius_placement),
                     radius=float(td.placement_radius), w=float(td.placement_w), h=float(td.placement_h))


def _out_of_bounds(fp: "Footprint", x: float, y: float, bounds: tuple[float, float, float, float]) -> bool:
    if fp.use_radius:
        r = fp.radius
        return (x + r >= bounds[1]) or (y + r >= bounds[3]) or (y - r < bounds[2]) or (x - r < bounds[0])
    left, right, top, bottom = x - fp.w / 2, x + fp.w / 2, y - fp.h / 2, y + fp.h / 2
    return (left < bounds[0]) or (top < bounds[2]) or (right >= bounds[1]) or (bottom >= bounds[3])


def can_place(side: "SideState", gd: "GameData", map_name: str, type_name: str, x: float, y: float) -> PlacementCheck:
    from bloonsim import constants as C
    from bloonsim.data import mask as M

    fp = footprint_of(gd, type_name)
    mask = gd.map(map_name).sides[side.map_side].mask
    bounds = (0.0, float(C.SIDE_WIDTH), 0.0, float(C.SIDE_HEIGHT))
    if not M.mask_allows(mask, fp, x, y, bounds):
        bounds_tested = not fp.on_path and not (fp.on_land and fp.in_water) and not (fp.use_radius and fp.anywhere)
        if bounds_tested and _out_of_bounds(fp, x, y, bounds):
            return PlacementCheck(False, "bounds")
        return PlacementCheck(False, "mask")
    from bloonsim.engine.targeting import field_origin

    origin = field_origin(side)  # DoesTowerOverlap runs on world positions (float32 rounding)
    for t in side.towers.values():
        if t.kind not in ("tower", "subtower") or t.owner != side.index:
            continue
        old = footprint_of(gd, t.type_name)
        if M.footprints_overlap(fp, (x, y), old, (t.x, t.y), origin):
            return PlacementCheck(False, "overlap", t.id)
    return PlacementCheck(True)
