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


def can_place(side: "SideState", gd: "GameData", map_name: str, type_name: str, x: float, y: float,
              skip: int | None = None) -> PlacementCheck:
    """``skip``: a placed tower left out of the overlap test (``CMap::CanPlaceTower(CBaseTower*)`` @0x1002273ce on a
    standing tower: ``DoesTowerOverlap`` @0x10016cfa6 skips the tower itself; the RedeployTower pick-up)."""
    from bloonsim import constants as C
    from bloonsim.data import mask as M

    fp = footprint_of(gd, type_name)
    mask = gd.map(map_name).sides[side.map_side].mask
    bounds = (0.0, float(C.SIDE_WIDTH), 0.0, float(C.SIDE_HEIGHT))
    if not M.mask_allows(mask, fp, x, y, bounds, tuple(getattr(side, "mask_mods", ()))):
        bounds_tested = not fp.on_path and not (fp.on_land and fp.in_water) and not (fp.use_radius and fp.anywhere)
        if bounds_tested and _out_of_bounds(fp, x, y, bounds):
            return PlacementCheck(False, "bounds")
        return PlacementCheck(False, "mask")
    return overlap_check(side, gd, type_name, x, y, skip)


def overlap_check(side: "SideState", gd: "GameData", type_name: str, x: float, y: float,
                  skip: int | None = None) -> PlacementCheck:
    """The ``!DoesTowerOverlap`` part of :func:`can_place` alone (no mask test)."""
    from bloonsim.data import mask as M
    from bloonsim.engine.targeting import field_origin

    fp = footprint_of(gd, type_name)
    origin = field_origin(side)  # DoesTowerOverlap runs on world positions (float32 rounding)
    for t in side.towers.values():
        if t.kind not in ("tower", "subtower") or t.owner != side.index or t.id == skip:
            continue
        if t.flags.get("sold"):
            # [sold-overlap] a tower sold earlier in this tick (remove flag set, removed in the TOWERS phase) blocks no
            # placement: Battles TV trace btdb_20261027_230748 field 1 frame 2692, the 0/4 Heli 1920 sold and Heli 1922
            # placed on its exact point (467.03, 110.87) in the same frame. INFERRED from the trace (the remove-flag
            # test inside DoesTowerOverlap @0x10016cfa6 is not read).
            continue
        old = footprint_of(gd, t.type_name)
        if M.footprints_overlap(fp, (x, y), old, (t.x, t.y), origin):
            return PlacementCheck(False, "overlap", t.id)
    return PlacementCheck(True)


def route_segments(gd: "GameData", map_name: str, map_side: str) -> tuple[tuple[float, float, float, float], ...]:
    """(ax, ay, bx, by) of every segment of every path node polyline of the side (side-local; no link gaps)."""
    out = []
    for n in gd.map(map_name).sides[map_side].nodes:
        pts = n.points
        for i in range(len(pts) - 1):
            out.append((float(pts[i][0]), float(pts[i][1]), float(pts[i + 1][0]), float(pts[i + 1][1])))
    return tuple(out)


def near_route(segs: "tuple[tuple[float, float, float, float], ...]", x: float, y: float, eps: float) -> bool:
    """The point lies within ``eps`` of one of ``segs`` (float64; fs_actions.cpp ``near_route`` does the same
    operations in the same order)."""
    e2 = eps * eps
    for ax, ay, bx, by in segs:
        dx = bx - ax
        dy = by - ay
        ll = dx * dx + dy * dy
        t = ((x - ax) * dx + (y - ay) * dy) / ll if ll > 0.0 else 0.0
        if t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        ex = x - (ax + t * dx)
        ey = y - (ay + t * dy)
        if ex * ex + ey * ey <= e2:
            return True
    return False


def track_power_mask_ok(gd: "GameData", map_name: str, map_side: str, tower_type: str, x: float, y: float, *,
                        use_radius: bool = True, route_eps: float | None = None, mods: tuple = ()) -> bool:
    """Where a placed (track) power's tower may go, without the overlap test.

    * ``CMap::CanPlaceTower`` mask part: ``HitTest(PATH)`` over the tower's PlacementRadius circle (``use_radius``:
      ``UnknownsConfig.track_power_uses_placement_radius``) or the single pixel;
    * or, for a path tower, a point on the side's path polyline (within ``route_eps``,
      ``UnknownsConfig.track_power_route_eps``; None = off). The game apparently puts the power on the path line
      itself when the drop point is not valid: 181 of the 1045 recorded placed-power uses of ``real_matches_v8`` lie
      within 1e-4 px of a node polyline (none between 1e-4 and 1e-3 px), among them every recorded placement the mask
      test refuses (44: the 11 on shipyard, whose masks hold no PATH pixel, and 33 whose circle leaves the mask near
      its edge, two of them outside it). ``tools/track_power_audit.py`` reads them."""
    from bloonsim import constants as C
    from bloonsim.data import mask as M

    td = gd.towers.get(tower_type)
    if td is None:
        return False
    mask = gd.map(map_name).sides[map_side].mask
    if use_radius:
        fp = M.Footprint(in_water=td.can_be_placed_in_water, on_land=td.can_be_placed_on_land,
                         on_path=td.can_be_placed_on_path, anywhere=td.can_be_placed_anywhere,
                         can_be_overlapped=td.can_be_overlapped, use_radius=True,
                         radius=float(td.placement_radius), w=float(td.placement_w), h=float(td.placement_h))
        if M.mask_allows(mask, fp, x, y, mods=mods):
            return True
    else:
        ix, iy = int(x), int(y)
        if 0 <= ix < C.SIDE_WIDTH and 0 <= iy < C.SIDE_HEIGHT and bool(mask.at(ix, iy) & C.MASK_PATH):
            return True
    if route_eps is None or not td.can_be_placed_on_path:
        return False
    return near_route(route_segments(gd, map_name, map_side), float(x), float(y), float(route_eps))
