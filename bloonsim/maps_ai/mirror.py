"""Side mirroring: whether a map's right side is its left side moved by one rigid transform, and which.

``tools/mirror_scan.py`` measures every map of the game data and writes :data:`PATH`; the plan search and the spot
mirror read it (:func:`transform`, :func:`move`). A candidate is a linear part of :data:`LINEAR` (side-local px)
plus the offset that fits the two sent routes best: ``p_right = s * p_left + t``. Per candidate:

* the route distance: every route of one side moved onto the other, compared at equal fractions of route length
  with the best-matching route there (both directions); its largest and mean distance (px);
* the legality agreement, per tower of :data:`TOWERS`: on a :data:`GRID_PX` grid of the left side, the share of
  cells where the engine's placement test (``GameGeometry.allows``: ``engine.placement.can_place`` with no towers)
  gives the same answer at the cell and at its moved point on the right side.

A map is ``mirrored`` when the best candidate's route distance is at most :data:`ROUTE_MAX_PX` and its lowest
agreement at least :data:`AGREE_MIN`; ``route_only`` when only the route passes (spots then need
``placement.equivalent_spot``); ``none`` otherwise. The search plans one side of a map with a transform and writes
the other from it.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

PATH = Path(__file__).with_name("mirror.json")
SIDES = ("left", "right")
#: the linear parts tried: (sx, sy)
LINEAR = {"translate": (1.0, 1.0), "flip_x": (-1.0, 1.0), "flip_y": (1.0, -1.0), "rot180": (-1.0, -1.0)}
#: the farm and the smallest-footprint defence tower of the bot's loadout
TOWERS = ("BananaFarm", "MonkeyApprentice")
GRID_PX = 4.0
#: a cell agrees when the moved point or one within 1 px of it gives the cell's answer: the engine's circle test
#: places pixel i at x = i, so a mask drawn mirrored (pixel i -> 239 - i) is 1 px off a mirror x -> 240 - x
NEAR = ((0.0, 0.0), (1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0), (1.0, 1.0), (1.0, -1.0), (-1.0, 1.0),
        (-1.0, -1.0))
#: class thresholds, from the scan's distribution (``docs/league/MIRROR_SCAN.md``): the best route distances are a
#: cluster from 0 to 5.1 px, then a spread from 6.1 px up; the maps with equal routes (0 px) agree on legality to
#: 0.988 and more
ROUTE_MAX_PX, AGREE_MIN = 6.0, 0.98


def _interp(rt: Any, f: np.ndarray) -> np.ndarray:
    return np.stack([np.interp(f, rt.frac, rt.points[:, 0]), np.interp(f, rt.frac, rt.points[:, 1])], axis=1)


def _route_dist(ra: Any, rb: Any, s: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Per route of ``ra`` moved by ``p -> s p + t``: the distances at its samples to the best route of ``rb``."""
    out = []
    for r in ra:
        p = r.points * s + t
        out.append(min((np.hypot(*(p - _interp(q, r.frac)).T) for q in rb), key=lambda d: float(d.mean())))
    return np.concatenate(out)


def scan_map(gd: Any, geo: Any, name: str) -> dict[str, Any]:
    """The scan of one map: every candidate's numbers, the best one, the class."""
    from bloonsim.maps_ai.probook import _pick_route

    ra, rb = geo.routes(name, "left"), geo.routes(name, "right")
    sa, sb = _pick_route(ra, "sent"), _pick_route(rb, "sent")
    g = np.arange(GRID_PX / 2, 240.0, GRID_PX)
    cells = [(float(x), float(y)) for x in g for y in np.arange(GRID_PX / 2, 320.0, GRID_PX)]
    legal_a = {tw: np.array([geo.allows(name, "left", tw, x, y) for x, y in cells]) for tw in TOWERS}
    cands = {}
    for k, lin in LINEAR.items():
        s = np.array(lin)
        t = (_interp(sb, sa.frac) - sa.points * s).mean(axis=0)
        d = np.concatenate([_route_dist(ra, rb, s, t), _route_dist(rb, ra, s, -s * t)])
        moved = [(s[0] * x + t[0], s[1] * y + t[1]) for x, y in cells]
        agree = {tw: round(float(np.mean([any(geo.allows(name, "right", tw, x + dx, y + dy) == a for dx, dy in NEAR)
                                          for a, (x, y) in zip(legal_a[tw], moved)])), 4) for tw in TOWERS}
        cands[k] = {"offset": [round(float(t[0]), 2), round(float(t[1]), 2)], "route_max_px": round(float(d.max()), 2),
                    "route_mean_px": round(float(d.mean()), 2), "legal_agree": agree}
    best = min(cands, key=lambda k: (cands[k]["route_max_px"] > ROUTE_MAX_PX, -min(cands[k]["legal_agree"].values()),
                                     cands[k]["route_mean_px"]))
    c = cands[best]
    cls = ("none" if c["route_max_px"] > ROUTE_MAX_PX else
           "mirrored" if min(c["legal_agree"].values()) >= AGREE_MIN else "route_only")
    return {"map": name, "class": cls, "transform": None if cls == "none" else best, "best": best, **c,
            "candidates": cands}


@lru_cache(maxsize=1)
def _table() -> dict[str, dict[str, Any]]:
    try:
        return {r["map"]: r for r in json.loads(PATH.read_text(encoding="utf-8"))["maps"]}
    except (OSError, ValueError, KeyError):
        return {}


def transform(map_name: str) -> str | None:
    """The stored transform of ``map_name`` (left to right), None: its sides are searched apart."""
    r = _table().get(map_name)
    return None if r is None else r["transform"]


def move(map_name: str, src: str, dst: str, x: float, y: float) -> tuple[float, float] | None:
    """``(x, y)`` of side ``src`` moved by the stored transform onto side ``dst``; None: no transform."""
    if src == dst:
        return float(x), float(y)
    k = transform(map_name)
    if k is None:
        return None
    (sx, sy), (tx, ty) = LINEAR[k], _table()[map_name]["offset"]
    if src == SIDES[0]:
        return sx * float(x) + tx, sy * float(y) + ty
    return sx * (float(x) - tx), sy * (float(y) - ty)
