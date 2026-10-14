"""Greedy non-overlapping layout of a build order on one map side.  [MAPS]

:func:`plan_layout` assigns every ``place`` step of a build order a tower centre:

1. **Defence towers** (everything that is not an economy tower) are placed in *priority* order, not purchase order,
   so the premium spots are reserved for the towers that need them: by default (``priority="horizon"``) the
   towers with the most money the build puts into them by round ``HORIZON_ROUND`` (base cost + upgrades whose
   ``min_round`` is within it), ties by purchase order. ``"investment"`` counts the whole build (it lets a round-22
   Chipper take the round-1 Wizard's ground, which lost the round-18 MOAB in the mirror), ``"need"`` multiplies
   that by how fast the tower's score falls off its best ground, ``"order"`` is plain purchase order. Each takes the best-scoring legal centre that overlaps no tower already
   planned. A tower's score is its coverage (:meth:`SpotField.score`) for its *range profile*
   (:func:`placements_from_build`): the range it is bought with and the range it ends the build with (e.g.
   Bloonchipper 110 -> 140 after Long Range Suck), plus ``moab_share`` on the final range against MOABs (the
   engine adds the MOAB ``HitAddon`` 45 to tower range). With ``ScoreParams.weapon_reach`` the profile comes from
   every damage weapon's real reach instead (Dragon's Breath flames only fly 74 px of the Apprentice's 120 range).
2. **Economy towers** (Banana Farm, or ``spot == "farm"``) go last and **off the path**: the score is the distance
   to the nearest route sample, capped at ``farm_clearance`` px, minus a small penalty for premium (high-coverage)
   ground and for the distance to farms already planned (farms cluster). If that leaves towers without a spot,
   the farms are planned first instead (small land areas).

Overlap uses the game's pairwise rule (``data.mask.footprints_overlap``: own towers only, touching allowed),
vectorised over the grid and re-checked exactly for the chosen centre. Everything here is AI tuning.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Mapping, Sequence

import numpy as np

from bloonsim.maps_ai.spots import (DEFAULT_PARAMS, ScoreParams, SpotField, tower_footprint, tower_range,
                                    weapon_reach_profile)

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.mask import Footprint

ECONOMY_TOWERS = ("BananaFarm",)
#: farms: wanted clearance from the path (px); premium-ground and cluster tie-break weights
FARM_CLEARANCE_PX = 48.0
FARM_PREMIUM_PENALTY = 4.0
FARM_CLUSTER_WEIGHT = 0.05

Priority = Literal["horizon", "investment", "need", "order"]
#: "horizon" priority counts only the money a build spends on a tower up to this round (HUD): the meta mirror is
#: decided around the round-18 MOAB, so a Chipper bought on round 22 must not take the ground of the round-1 Wizard
HORIZON_ROUND = 20
#: farms-first fallback (small land areas) only when it keeps at least this share of the defence score
FARMS_FIRST_MAX_LOSS = 0.99
#: "need" priority: score drop from a tower's best legal centre to this quantile of its legal centres
NEED_QUANTILE = 0.9


@dataclass(frozen=True, slots=True)
class Placement:
    """One tower to place: ``ref``/``tower`` from the build order, its range profile and its role."""

    ref: str
    tower: str
    order: int  # index among the build's place steps
    ranges: Mapping[float, float]  # range -> weight
    investment: float  # base cost + every upgrade the build buys for this ref
    economy: bool
    early_investment: float = 0.0  # the part of ``investment`` bought by HORIZON_ROUND (min_round)


@dataclass(slots=True)
class Layout:
    map_name: str
    side: str
    spots: dict[str, tuple[float, float]] = field(default_factory=dict)  # ref -> centre
    towers: dict[str, str] = field(default_factory=dict)  # ref -> tower type
    scores: dict[str, float] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)  # refs without a legal free spot

    def ordered(self, refs: Sequence[str]) -> list[tuple[str, str, tuple[float, float]]]:
        return [(r, self.towers[r], self.spots[r]) for r in refs if r in self.spots]


def _get(step: Any, name: str, default: Any = None) -> Any:
    if isinstance(step, Mapping):
        return step.get(name, default)
    return getattr(step, name, default)


def placements_from_build(gd: "GameData", build: Sequence[Any],
                          params: ScoreParams = DEFAULT_PARAMS) -> list[Placement]:
    """Place steps of a build order (``BuildStep``s or their JSON dicts) with range profiles and investment.

    Range profile of a defence tower: ``(1 - moab_share)`` split evenly between the range it is bought with and
    the range it ends the build with, and ``moab_share`` on the final range + the MOAB ``HitAddon``."""
    moab = gd.bloons.get("MOAB")
    addon = float(moab.hit_addon) if moab is not None else 0.0
    m = float(params.moab_share)
    seqs: dict[str, list[tuple[int, int]]] = {}  # ref -> [(path, min_round)]
    places: list[tuple[str, str, bool, int]] = []
    for s in build:
        kind = _get(s, "kind")
        ref = _get(s, "ref", "")
        if kind == "place":
            tower = _get(s, "tower", "")
            if tower not in gd.towers:
                continue
            seqs[ref] = []
            econ = tower in ECONOMY_TOWERS or _get(s, "spot", "coverage") == "farm"
            places.append((ref, tower, econ, int(_get(s, "min_round", 0) or 0)))
        elif kind == "upgrade" and ref in seqs:
            seqs[ref].append((int(_get(s, "path", 0)), int(_get(s, "min_round", 0) or 0)))
    out = []
    for i, (ref, tower, econ, r0_round) in enumerate(places):
        td = gd.towers[tower]
        seq = [p for p, _ in seqs[ref]]
        cost = float(td.base_cost)
        early = cost if r0_round <= HORIZON_ROUND else 0.0
        tiers = [0, 0]
        for p, rnd in seqs[ref]:
            prices = td.upgrade_prices[p] if p < len(td.upgrade_prices) else ()
            if tiers[p] < len(prices):
                cost += float(prices[tiers[p]])
                if rnd <= HORIZON_ROUND:
                    early += float(prices[tiers[p]])
            tiers[p] += 1
        ranges: dict[float, float] = {}
        if not econ and params.weapon_reach:
            for stage, share_n, share_m in (((), 0.5 * (1 - m), 0.0), (tuple(seq), 0.5 * (1 - m), m)):
                try:
                    prof = weapon_reach_profile(gd, tower, stage)
                except Exception:
                    prof = []
                tot = sum(w for _, _, w in prof)
                for rn, rm, w in prof:
                    for r, share in ((rn, share_n), (rm, share_m)):
                        if r > 0 and share > 0 and tot > 0:
                            ranges[r] = ranges.get(r, 0.0) + share * w / tot
        elif not econ:
            r0 = tower_range(gd, tower, ())
            try:
                r1 = tower_range(gd, tower, tuple(seq))
            except Exception:
                r1 = r0
            for r, w in ((r0, 0.5 * (1 - m)), (r1, 0.5 * (1 - m)), (r1 + addon, m)):
                if r > 0 and w > 0:
                    ranges[r] = ranges.get(r, 0.0) + w
        out.append(Placement(ref=ref, tower=tower, order=i, ranges=ranges, investment=cost, economy=econ,
                             early_investment=early))
    return out


# ---- vectorised overlap ----

def _shape(fp: "Footprint") -> tuple:
    return ("circle", float(fp.radius)) if fp.use_radius else ("rect", fp.w / 2, fp.h / 2)


def overlap_grid(X: np.ndarray, Y: np.ndarray, fp_new: "Footprint", fp_old: "Footprint",
                 p_old: tuple[float, float]) -> np.ndarray:
    """``footprints_overlap(fp_new, (X, Y), fp_old, p_old)`` for arrays of new centres."""
    if fp_old.can_be_overlapped:
        return np.zeros(X.shape, dtype=bool)
    a, b = _shape(fp_new), _shape(fp_old)
    ox, oy = p_old
    if a[0] == "circle" and b[0] == "circle":
        return a[1] + b[1] > np.sqrt((X - ox) ** 2 + (Y - oy) ** 2)
    if a[0] == "rect" and b[0] == "rect":
        return ((X + a[1] > ox - b[1]) & (ox + b[1] > X - a[1]) & (Y + a[2] > oy - b[2]) & (oy + b[2] > Y - a[2]))
    if a[0] == "circle":  # new circle vs old rect
        nx = np.clip(X, ox - b[1], ox + b[1])
        ny = np.clip(Y, oy - b[2], oy + b[2])
        return (X - nx) ** 2 + (Y - ny) ** 2 < a[1] ** 2
    # new rect vs old circle
    nx = np.clip(ox, X - a[1], X + a[1])
    ny = np.clip(oy, Y - a[2], Y + a[2])
    return (ox - nx) ** 2 + (oy - ny) ** 2 < b[1] ** 2


def _pick(field_: SpotField, score: np.ndarray, ok: np.ndarray, fp: "Footprint",
          placed: Sequence[tuple["Footprint", tuple[float, float]]]) -> tuple[float, float] | None:
    from bloonsim.data.mask import footprints_overlap

    flat = np.where(ok, score, -np.inf).ravel()
    order = np.argsort(-flat, kind="stable")
    for k in order:
        if not np.isfinite(flat[k]):
            return None
        iy, ix = divmod(int(k), score.shape[1])
        p = field_.point(iy, ix)
        if not any(footprints_overlap(fp, p, ofp, op) for ofp, op in placed):
            return p
    return None


def plan_layout(gd: "GameData", map_name: str, side: str, build: Sequence[Any],
                params: ScoreParams = DEFAULT_PARAMS, priority: Priority = "horizon",
                field_: SpotField | None = None, farm_clearance: float = FARM_CLEARANCE_PX,
                occupied: Sequence[tuple[str, tuple[float, float]]] = ()) -> Layout:
    """Plan every place step of ``build`` on (map, side). ``occupied``: (tower, centre) already standing.

    Defence first, then farms. When that leaves towers without a spot (small land areas, e.g. Shipwreck, where
    the defence takes the only ground a 40x40 farm fits on), the farms are planned first instead, and that layout
    is kept if it places more towers while keeping ``FARMS_FIRST_MAX_LOSS`` of the defence score (defence wins:
    the meta buys its farms from round 17, after the defence that has to hold the round-13 and round-18 pushes)."""
    from bloonsim.maps_ai.spots import spot_field

    f = field_ if field_ is not None else spot_field(gd, map_name, side)
    plan = placements_from_build(gd, build, params)
    out = _plan(gd, f, map_name, side, plan, params, priority, farm_clearance, occupied, farms_first=False)
    if out.missing and any(p.economy for p in plan):
        alt = _plan(gd, f, map_name, side, plan, params, priority, farm_clearance, occupied, farms_first=True)
        defence = [p.ref for p in plan if not p.economy]

        def dscore(lay: Layout) -> float:
            return sum(lay.scores.get(r, 0.0) for r in defence)

        if len(alt.missing) < len(out.missing) and dscore(alt) >= FARMS_FIRST_MAX_LOSS * dscore(out):
            out = alt
    f.save()
    return out


def _plan(gd: "GameData", f: SpotField, map_name: str, side: str, plan: Sequence[Placement], params: ScoreParams,
          priority: Priority, farm_clearance: float, occupied: Sequence[tuple[str, tuple[float, float]]],
          farms_first: bool) -> Layout:
    X = f.points[:, 0].reshape(f.shape)
    Y = f.points[:, 1].reshape(f.shape)
    defence = [p for p in plan if not p.economy]
    economy = sorted((p for p in plan if p.economy), key=lambda q: q.order)
    if priority == "investment":
        defence.sort(key=lambda p: (-p.investment, p.order))
    elif priority == "horizon":
        defence.sort(key=lambda p: (-p.early_investment, p.order))
    out = Layout(map_name=map_name, side=side)
    placed: list[tuple["Footprint", tuple[float, float]]] = [(tower_footprint(gd, t), c) for t, c in occupied]
    scores = {p.ref: (f.score(p.ranges, params) if p.ranges else np.zeros(f.shape)) for p in defence}
    if priority == "need":
        # investment x how fast the tower's score falls off its best ground (short-reach towers lose most)
        def need(p: Placement) -> float:
            s = scores[p.ref][f.legal(p.tower)]
            if s.size == 0 or s.max() <= 0:
                return 0.0
            top = float(s.max())
            return p.investment * (top - float(np.quantile(s, NEED_QUANTILE))) / top

        defence.sort(key=lambda p: (-need(p), p.order))
    premium = np.max(np.stack(list(scores.values())), axis=0) if scores else np.zeros(f.shape)
    prem = premium / premium.max() if premium.max() > 0 else premium
    clear = np.minimum(f.path_distance(), farm_clearance)
    farms: list[tuple[float, float]] = []

    def free(fp: "Footprint") -> np.ndarray:
        ok = f.legal_fp(fp).copy()
        for ofp, op in placed:
            ok &= ~overlap_grid(X, Y, fp, ofp, op)
        return ok

    def put(p: Placement, score: np.ndarray) -> tuple[float, float] | None:
        fp = tower_footprint(gd, p.tower)
        spot = _pick(f, score, free(fp), fp, placed)
        if spot is None:
            out.missing.append(p.ref)
            return None
        placed.append((fp, spot))
        out.spots[p.ref] = spot
        out.towers[p.ref] = p.tower
        out.scores[p.ref] = float(score[f.index_of(*spot)])
        return spot

    def place_farms() -> None:
        for p in economy:
            score = clear - FARM_PREMIUM_PENALTY * prem
            if farms:
                cx = sum(q[0] for q in farms) / len(farms)
                cy = sum(q[1] for q in farms) / len(farms)
                score = score - FARM_CLUSTER_WEIGHT * np.hypot(X - cx, Y - cy)
            spot = put(p, score)
            if spot is not None:
                farms.append(spot)

    if farms_first:
        place_farms()
    for p in defence:
        put(p, scores[p.ref])
    if not farms_first:
        place_farms()
    return out
