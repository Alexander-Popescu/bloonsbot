"""Placement spots of one map side, computed from its track and placement mask (``maps_ai.spots.SpotField``).

:func:`spots` gives, for a side's board:

* ``farms``: Banana Farm centres, each the legal centre of best farm score (``maps_ai.layout``'s rule: distance
  to the track up to ``FARM_CLEARANCE_PX``, minus ``FARM_PREMIUM_PENALTY`` x the defence coverage scaled to 0..1,
  minus ``FARM_CLUSTER_WEIGHT`` x the distance to the farms' centroid): the first chosen before the defence spots
  (a side with any legal farm centre has a farm spot), the rest packed greedily on what the defence spots leave,
  until no legal centre is left: its length is the side's farm capacity with the defence spots kept;
* ``defence[type]``: up to :data:`DEFENCE_N` spots per defence type of :data:`PARAMS`, best first, chosen
  round-robin over the types: each the legal centre of best track coverage (``SpotField.score`` with the type's
  base range and its ``ScoreParams``: bends weighted; the Chipper's sums weight the track's entrance more, the
  Apprentice's the track closest to it).

Legal: ``maps_ai.placement.legal`` on the board (mask, field bounds, HUD, the towers standing) and no overlap with
a spot already chosen (``data.mask.footprints_overlap``); the candidates tried are the grid centres the side's
mask allows (``SpotField.legal_fp``) clear of the spots chosen (``data.mask.overlap_grid``). Computed on the board
of the first call per game data, map and side, and kept.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from bloonsim.maps_ai.spots import ScoreParams

FARM = "BananaFarm"
#: the coverage weights of each defence type's spots
PARAMS = {"Bloonchipper": ScoreParams(earliness=0.5), "MonkeyApprentice": ScoreParams(proximity=0.5)}
#: spots kept per defence type
DEFENCE_N = 4
#: the candidate centres: every this many px
GRID = 2

Point = tuple[float, float]


@dataclass(frozen=True)
class Spots:
    farms: tuple[Point, ...]
    defence: dict[str, tuple[Point, ...]]


_SPOTS: dict[tuple[int, str, str], Spots] = {}


def spots(gd: Any, sd: Any) -> Spots:
    """The spots of the map side of ``sd`` (a ``SideState``; the module docstring)."""
    key = (id(gd), str(sd.map_name), str(sd.map_side))
    if key in _SPOTS:
        return _SPOTS[key]
    from bloonsim.data.mask import footprints_overlap, overlap_grid
    from bloonsim.engine.targeting import field_origin
    from bloonsim.maps_ai.layout import FARM_CLEARANCE_PX, FARM_CLUSTER_WEIGHT, FARM_PREMIUM_PENALTY
    from bloonsim.maps_ai.placement import legal
    from bloonsim.maps_ai.spots import spot_field, tower_footprint, tower_range

    f, org = spot_field(gd, str(sd.map_name), str(sd.map_side), GRID), field_origin(sd)
    X, Y = f.points[:, 0].reshape(f.shape), f.points[:, 1].reshape(f.shape)
    placed: list[tuple[Any, Point]] = []
    free: dict[str, np.ndarray] = {}

    def pick(t: str, score: np.ndarray) -> Point | None:
        fp = tower_footprint(gd, t)
        if t not in free:
            free[t] = f.legal_fp(fp).copy()
            for ofp, op in placed:
                free[t] &= ~overlap_grid(X, Y, fp, ofp, op, org)
        flat = np.where(free[t], score, -np.inf).ravel()
        for k in np.argsort(-flat, kind="stable"):
            if not np.isfinite(flat[k]):
                return None
            p = f.point(*divmod(int(k), f.shape[1]))
            if legal(sd, gd, t, *p) and not any(footprints_overlap(fp, p, ofp, op, org) for ofp, op in placed):
                placed.append((fp, p))
                for u in free:
                    free[u] &= ~overlap_grid(X, Y, tower_footprint(gd, u), fp, p, org)
                return p
            free[t].flat[k] = False
        return None

    scores = {t: f.score(tower_range(gd, t), pr) for t, pr in PARAMS.items()}
    prem = np.max(np.stack(list(scores.values())), axis=0)
    base = np.minimum(f.path_distance(), FARM_CLEARANCE_PX) - FARM_PREMIUM_PENALTY * prem / max(prem.max(), 1e-9)
    farms: list[Point] = []

    def farm() -> Point | None:
        s = base if not farms else base - FARM_CLUSTER_WEIGHT * np.hypot(
            X - np.mean([q[0] for q in farms]), Y - np.mean([q[1] for q in farms]))
        p = pick(FARM, s)
        if p is not None:
            farms.append(p)
        return p

    farm()
    defence: dict[str, list[Point]] = {t: [] for t in scores}
    for _ in range(DEFENCE_N):
        for t, s in scores.items():
            p = pick(t, s)
            if p is not None:
                defence[t].append(p)
    while farm() is not None:
        pass
    f.save()
    out = _SPOTS[key] = Spots(tuple(farms), {t: tuple(v) for t, v in defence.items()})
    return out


__all__ = ["DEFENCE_N", "FARM", "PARAMS", "Spots", "spots"]
