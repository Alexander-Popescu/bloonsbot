"""Tower placement: the field geometry, the coverage spot planner and the spot choices of the decisions.

Moved verbatim on 2026-11-07 (the module SPEC named and nobody created):

* out of ``players/scripted.py`` (which re-exports them; the headless sparring player keeps using them): the
  placement geometry of one map side (:class:`FieldGeometry`), :func:`footprint_for`, the tower range rule
  (:func:`_tower_range`, :func:`_aircraft_reach`), the route sampling (:func:`_sample_routes`), the coverage spot
  planner (:class:`SpotPlanner`) and its constants (:data:`SAME_SPOT_PX`, :data:`SPOT_MARGIN_PX`,
  :data:`ROUTE_SAMPLE_STEP_PX`, :data:`FARM_PATH_CLEARANCE_PX`, :data:`FARM_CLUSTER_WEIGHT`);
* out of ``decision/reactions.py`` (removed 2026-11-07): the "new tower at the best spot" candidates
  (:func:`placement_candidates`) and their cached planner (:func:`_place_planner`);
* out of ``search/moves.py`` (re-exported there): the search's spots (:func:`pro_spots` / :func:`pro_spot`: the
  pro line's recorded place steps, mirrored by route coordinates, then the pro book; :func:`best_spot`: the
  coverage spot; :func:`farm_spot`: the SpotPlanner farm spot; :func:`can_place` and :func:`bad_spot`: the mask
  test and the refused-spot memory). The player's refused spots themselves (``RootPlayer._bad_spots``) are state
  and stay in ``search/player.py``.

Coordinates are side-local mask px (240x320). All thresholds here are AI tuning parameters, not game behaviour.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Callable, Iterable, Sequence

import numpy as np

from bloonsim.constants import MASK_PATH
from bloonsim.economy.sells import ECO_TOWERS

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState
    from bloonsim.search.moves import Env

#: Farm spots: prefer at least this distance (px) from the path, then cluster near farms already placed.
FARM_PATH_CLEARANCE_PX = 40.0
FARM_CLUSTER_WEIGHT = 0.05
#: Route sampling step (px) for coverage scores.
ROUTE_SAMPLE_STEP_PX = 2.0
#: Two positions closer than this (px) count as the same spot (blacklists, tower identification).
SAME_SPOT_PX = 1.0
#: [dec-spot-margin] a scored spot (``SpotPlanner.choose``) must also pass the mask test at (x +- M, y) and (x, y +- M),
#: M = this many side px: a spot on the edge of the placeable area is refused by the client when the sim's mask is a
#: few units off (E10 match 1: four BombTower placements at (126, 210) / (138, 102) on patch reached the client and
#: nothing was bought; (134, 210) fails the sim mask). When no candidate passes it, ``choose`` falls back to the old
#: rule (the best mask-valid free spot), so a planner never loses its spot. Explicit (recorded pro) and book spots are
#: not margin-tested: they keep winning over a scored spot (``ScriptedPlayer._choose_spot``).
#: [dec-spot-margin-2] The rule is the live bot's only: ``SpotPlanner``'s and ``ScriptedPlayer.spot_margin``'s default
#: is 0, so every sim player keeps its spots (applied everywhere, the margin moved the park pro line's Ninja 8-12 px
#: off the path, the LinePlayer mirror lost a round, and the recorded decision fixtures stopped replaying); the live
#: runs (``live.run`` live / replay) build their player with ``make_search_player(spot_margin=SPOT_MARGIN_PX)``.
SPOT_MARGIN_PX = 8.0

Point = tuple[float, float]


# =====================================================================================================
# Field geometry (from players/scripted.py)
# =====================================================================================================

@dataclass(slots=True)
class FieldGeometry:
    """Placement geometry of the player's own side (side-local mask px).

    ``routes``: each route is a tuple of polylines (one per path node, teleport gaps excluded); route 0 is the sent
    route. ``allows(tower, x, y)``: the mask placement test. ``overlaps(fp_new, p_new, fp_old, p_old)``: the pairwise
    tower overlap test. ``on_path(x, y)``: a track-power placement test (Red Hot Spikes). ``aircraft``: [t8-aircraft]
    per aircraft tower type its plane's pattern and reach (``maps_ai.spots.AircraftReach``): its coverage spot
    integrates the pattern over the track (:meth:`SpotPlanner.pattern_coverage`)."""

    routes: tuple[tuple[np.ndarray, ...], ...]
    allows: Callable[[str, float, float], bool]
    footprints: dict[str, Any]
    overlaps: Callable[[Any, Point, Any, Point], bool]
    on_path: Callable[[float, float], bool]
    width: float = 240.0
    height: float = 320.0
    aircraft: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_game_data(cls, gd: "GameData", map_name: str, side: str, tower_types: Sequence[str],
                       track_power_tower: str | None = None) -> "FieldGeometry":
        from bloonsim.data.mask import footprints_overlap, mask_allows

        mside = gd.map(map_name).sides[side]
        candidates = [mside.sent_route()] + [mside.route_from(n) for n in mside.spawn_nodes]
        seen: list[tuple[int, ...]] = []
        routes: list[tuple[np.ndarray, ...]] = []
        for r in candidates:
            if r.nodes in seen:
                continue
            seen.append(r.nodes)
            routes.append(tuple(np.asarray(mside.nodes[n].points, dtype=np.float64).reshape(-1, 2) for n in r.nodes))
        types = [t for t in tower_types if t in gd.towers]
        if track_power_tower and track_power_tower in gd.towers:
            types.append(track_power_tower)
        fps = {t: footprint_for(gd, t) for t in types}
        mask = mside.mask

        def allows(t: str, x: float, y: float) -> bool:
            fp = fps.get(t)
            return fp is not None and bool(mask_allows(mask, fp, x, y))

        def on_path(x: float, y: float) -> bool:
            if track_power_tower and track_power_tower in fps:
                # the simulator's track-power rule (match.powers._track_power_placement_ok without the overlap test)
                from bloonsim.engine.placement import track_power_mask_ok
                from bloonsim.unknowns import UnknownsConfig

                u = UnknownsConfig()
                return track_power_mask_ok(gd, map_name, side, track_power_tower, x, y,
                                           use_radius=u.track_power_uses_placement_radius,
                                           route_eps=u.track_power_route_eps)
            xi, yi = int(x), int(y)
            return 0 <= xi < mask.width and 0 <= yi < mask.height and bool(mask.at(xi, yi) & MASK_PATH)

        air = {t: a for t in types if (a := _aircraft_reach(gd, t)) is not None}
        return cls(routes=tuple(routes), allows=allows, footprints=fps, overlaps=footprints_overlap,
                   on_path=on_path, width=float(mask.width), height=float(mask.height), aircraft=air)


def footprint_for(gd: "GameData", tower: str) -> Any:
    """Placement footprint of a tower type: ``engine.placement.footprint_of`` (WS3) when implemented, else the
    same field mapping from the ``TowerDef`` (tools/decode_mask.tower_info)."""
    try:
        from bloonsim.engine.placement import footprint_of

        return footprint_of(gd, tower)
    except NotImplementedError:
        pass
    from bloonsim.data.mask import Footprint

    td = gd.towers[tower]
    return Footprint(in_water=td.can_be_placed_in_water, on_land=td.can_be_placed_on_land,
                     on_path=td.can_be_placed_on_path, anywhere=td.can_be_placed_anywhere,
                     can_be_overlapped=td.can_be_overlapped, use_radius=td.use_radius_placement,
                     radius=td.placement_radius, w=td.placement_w, h=td.placement_h)


def _tower_range(gd: "GameData", tower: str) -> float:
    """The tower's base ``TargetRange``; [t8-aircraft] an aircraft tower (Ace, Heli: no weapon of its own, match 6
    put the Ace in a corner on range 0) has its plane's effective range (``maps_ai.spots.aircraft_reach``: Ace =
    the pattern radius 120, Heli = its gun's 78.125); the first weapon that hits bloons wins over a spawner
    (Engineer: nail gun 81.25, not the sentry spawner's 0.625; ``maps_ai.spots.weapons_range``)."""
    from bloonsim.maps_ai.spots import weapons_range

    try:
        rng = weapons_range(gd.resolved(tower, ()).weapons)
        if rng > 0.0:
            return rng
    except NotImplementedError:
        pass
    td = gd.towers[tower]
    for f in td.default_weapons:
        w = gd.weapons.get((tower, f)) if f else None
        if w is not None and "TargetRange" in w.params:
            return float(w.params["TargetRange"])
    ar = _aircraft_reach(gd, tower)
    return ar.effective_range if ar is not None else 0.0


def _aircraft_reach(gd: "GameData", tower: str) -> Any:
    from bloonsim.maps_ai.spots import aircraft_reach

    try:
        return aircraft_reach(gd, tower, ())
    except NotImplementedError:
        return None


# =====================================================================================================
# Spot planner (from players/scripted.py)
# =====================================================================================================

def _sample_routes(routes: Sequence[Sequence[np.ndarray]], step: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Points every ``step`` px along each route, their route fraction (0..1) and route index."""
    pts: list[np.ndarray] = []
    fracs: list[np.ndarray] = []
    ridx: list[np.ndarray] = []
    for ri, route in enumerate(routes):
        segs: list[tuple[np.ndarray, np.ndarray, float]] = []
        for poly in route:
            poly = np.asarray(poly, dtype=np.float64).reshape(-1, 2)
            for a, b in zip(poly[:-1], poly[1:]):
                segs.append((a, b, float(np.hypot(*(b - a)))))
        total = sum(s[2] for s in segs)
        if total <= 0:
            continue
        acc = 0.0
        for a, b, ln in segs:
            n = max(1, int(math.ceil(ln / step)))
            t = (np.arange(n) + 0.5) / n
            pts.append(a[None, :] + (b - a)[None, :] * t[:, None])
            fracs.append((acc + t * ln) / total)
            ridx.append(np.full(n, ri))
            acc += ln
    if not pts:
        return np.zeros((0, 2)), np.zeros(0), np.zeros(0, dtype=np.int64)
    return np.concatenate(pts), np.concatenate(fracs), np.concatenate(ridx)


class SpotPlanner:
    """Ranks candidate tower centres on a grid by path coverage (path length within range, weighted by where on
    the route it is) and returns the best mask-valid, non-overlapping one whose four ``margin`` neighbours are
    mask-valid too (``margin`` px, default 0 = off; the live bot's :data:`SPOT_MARGIN_PX`; none such: the best
    mask-valid one). Deterministic: ties keep grid order (rows top to bottom, then x)."""

    def __init__(self, geom: FieldGeometry, grid_step: float = 4.0, sample_step: float = ROUTE_SAMPLE_STEP_PX,
                 margin: float = 0.0):
        self.geom = geom
        self.margin = float(margin)
        self._margin_ok: dict[str, np.ndarray] = {}  # tower -> per candidate: -1 unknown, 0 fails, 1 passes
        half = grid_step / 2.0
        xs = np.arange(half, geom.width, grid_step)
        ys = np.arange(half, geom.height, grid_step)
        gx, gy = np.meshgrid(xs, ys)
        self.cand = np.stack([gx.ravel(), gy.ravel()], axis=1)
        self.samples, self.frac, self.route_index = _sample_routes(geom.routes, sample_step)
        self.sample_step = sample_step
        self.grid_step = float(grid_step)
        self.grid_shape = (len(ys), len(xs))
        self._valid: dict[str, np.ndarray] = {}
        self._cov: dict[tuple[float, str], np.ndarray] = {}
        self._pcov: dict[tuple[str, str], np.ndarray] = {}
        #: [T11] per (tower, weighting): the flight path index that scored best at each candidate (-1: no path)
        self._pbest: dict[tuple[str, str], np.ndarray] = {}
        self._min_dist: np.ndarray | None = None

    # ---- cached per-candidate quantities ----
    def valid(self, tower: str) -> np.ndarray:
        v = self._valid.get(tower)
        if v is None:
            allows = self.geom.allows
            v = np.fromiter((bool(allows(tower, float(x), float(y))) for x, y in self.cand), dtype=bool,
                            count=len(self.cand))
            self._valid[tower] = v
        return v

    def _chunks(self, fn: Callable[[np.ndarray], np.ndarray]) -> np.ndarray:
        out = np.zeros(len(self.cand))
        if len(self.samples) == 0:
            return out
        for i in range(0, len(self.cand), 256):
            c = self.cand[i:i + 256]
            d2 = ((c[:, None, :] - self.samples[None, :, :]) ** 2).sum(axis=2)
            out[i:i + 256] = fn(d2)
        return out

    def min_dist(self) -> np.ndarray:
        if self._min_dist is None:
            if len(self.samples) == 0:
                self._min_dist = np.full(len(self.cand), np.inf)
            else:
                self._min_dist = np.sqrt(self._chunks(lambda d2: d2.min(axis=1)))
        return self._min_dist

    def _weights(self, weighting: str) -> np.ndarray:
        if weighting == "early":
            return 1.5 - self.frac
        if weighting == "late":
            return 0.5 + self.frac
        return np.ones_like(self.frac)

    def coverage(self, rng: float, weighting: str = "coverage") -> np.ndarray:
        key = (float(rng), weighting)
        cov = self._cov.get(key)
        if cov is None:
            w = self._weights(weighting)
            r2 = float(rng) ** 2
            cov = self._chunks(lambda d2: ((d2 <= r2) * w[None, :]).sum(axis=1)) * self.sample_step
            self._cov[key] = cov
        return cov

    def pattern_coverage(self, tower: str, weighting: str = "coverage") -> np.ndarray | None:
        """[t8-aircraft] Per candidate: the time average, over the plane's pattern around that runway
        (``geom.aircraft[tower].offsets``, rounded to the grid), of the (weighted) track length within the plane's
        weapon reach; None for a tower without an aircraft. Disc coverage is taken on a grid padded by the pattern
        (planes fly off the field) and shifted per pattern point. [T11] A plane that follows a path (the Ace) scores
        its best flight path per candidate (``loadout.targeting.path_offsets``: the max over the three paths, the
        lowest index on a tie); :meth:`best_path` reads the path chosen at a spot."""
        ar = self.geom.aircraft.get(tower)
        if ar is None:
            return None
        key = (tower, weighting)
        cov = self._pcov.get(key)
        if cov is not None:
            return cov
        if len(self.samples) == 0:
            cov = self._pcov[key] = np.zeros(len(self.cand))
            self._pbest[key] = np.full(len(self.cand), -1, dtype=np.int64)
            return cov
        from bloonsim.loadout.targeting import path_offsets

        paths = path_offsets(ar)
        covs = np.stack([self._offsets_coverage(offs, float(ar.reach), weighting) for _, offs in paths])
        best = np.argmax(covs, axis=0)  # the first maximum: the lowest path index on a tie
        cov = self._pcov[key] = covs[best, np.arange(covs.shape[1])]
        self._pbest[key] = np.asarray([paths[i][0] for i in range(len(paths))], dtype=np.int64)[best]
        return cov

    def best_path(self, tower: str, p: Point, weighting: str = "coverage") -> int | None:
        """[T11] The flight path :meth:`pattern_coverage` scored best at the candidate nearest ``p`` (None: no
        aircraft, or a plane that follows no path)."""
        if self.pattern_coverage(tower, weighting) is None:
            return None
        best = self._pbest[(tower, weighting)]
        i = int(np.argmin((self.cand[:, 0] - p[0]) ** 2 + (self.cand[:, 1] - p[1]) ** 2))
        v = int(best[i])
        return v if v >= 0 else None

    def _offsets_coverage(self, offsets: np.ndarray, reach: float, weighting: str) -> np.ndarray:
        """Per candidate: the time average over ``offsets`` of the (weighted) track length within ``reach``."""
        ny, nx = self.grid_shape
        step = self.grid_step
        off = np.rint(np.asarray(offsets, dtype=np.float64) / step).astype(np.int64)  # (k, 2) cells (dx, dy)
        x0, y0 = max(0, -int(off[:, 0].min())), max(0, -int(off[:, 1].min()))
        x1, y1 = max(0, int(off[:, 0].max())), max(0, int(off[:, 1].max()))
        half = step / 2.0
        ex = half + step * np.arange(-x0, nx + x1)
        ey = half + step * np.arange(-y0, ny + y1)
        gx, gy = np.meshgrid(ex, ey)
        pts = np.stack([gx.ravel(), gy.ravel()], axis=1)
        w = self._weights(weighting)
        r2 = float(reach) ** 2
        ext = np.zeros(len(pts))
        for i in range(0, len(pts), 512):
            d2 = ((pts[i:i + 512, None, :] - self.samples[None, :, :]) ** 2).sum(axis=2)
            ext[i:i + 512] = ((d2 <= r2) * w[None, :]).sum(axis=1)
        ext = ext.reshape(len(ey), len(ex)) * self.sample_step
        acc = np.zeros((ny, nx))
        for dx, dy in off:
            acc += ext[y0 + dy:y0 + dy + ny, x0 + dx:x0 + dx + nx]
        return (acc / len(off)).ravel()

    def track_share(self, tower: str, p: Point, rng: float = 0.0) -> float:
        """[t8-aircraft] Share of the sampled track length a tower at ``p`` reaches: an aircraft tower's whole pattern
        (the union of its discs, ``AircraftReach.covered``), any other tower's ``rng`` disc."""
        if len(self.samples) == 0:
            return 0.0
        ar = self.geom.aircraft.get(tower)
        if ar is not None:
            hit = ar.covered((float(p[0]), float(p[1])), self.samples)
        else:
            hit = ((self.samples[:, 0] - p[0]) ** 2 + (self.samples[:, 1] - p[1]) ** 2) <= float(rng) ** 2
        return float(hit.mean())

    def score(self, policy: str, rng: float, anchor: Point | None = None, tower: str | None = None) -> np.ndarray:
        """Per candidate score of ``policy``. Coverage policies: an aircraft ``tower`` integrates its pattern
        (:meth:`pattern_coverage`); [t8-aircraft] a range <= 0 never scores every cell 0 (match 6: the Ace on the
        first legal cell, the field's corner): it ranks by closeness to the track."""
        if policy == "farm":
            s = np.minimum(self.min_dist(), FARM_PATH_CLEARANCE_PX)
            if anchor is not None:
                s = s - FARM_CLUSTER_WEIGHT * np.hypot(self.cand[:, 0] - anchor[0], self.cand[:, 1] - anchor[1])
            return s
        if policy == "any":
            return np.zeros(len(self.cand))
        weighting = policy if policy in ("early", "late") else "coverage"
        if tower is not None:
            pc = self.pattern_coverage(tower, weighting)
            if pc is not None:
                return pc
        if not float(rng) > 0.0:
            return -self.min_dist()
        return self.coverage(rng, weighting)

    # ---- selection ----
    def is_free(self, tower: str, p: Point, occupied: Sequence[tuple[Any, Point]]) -> bool:
        fp = self.geom.footprints.get(tower)
        if fp is None:
            return True
        return not any(self.geom.overlaps(fp, p, ofp, op) for ofp, op in occupied if ofp is not None)

    def margin_ok(self, tower: str, p: Point, margin: float | None = None) -> bool:
        """The margin rule: the mask test holds at the four points ``margin`` px left, right, above and below ``p``
        (``margin`` default: this planner's; <= 0 always passes)."""
        m = self.margin if margin is None else float(margin)
        if m <= 0.0:
            return True
        allows = self.geom.allows
        x, y = float(p[0]), float(p[1])
        return all(bool(allows(tower, x + dx, y + dy)) for dx, dy in ((m, 0.0), (-m, 0.0), (0.0, m), (0.0, -m)))

    def _margin_at(self, tower: str, i: int) -> bool:
        a = self._margin_ok.get(tower)
        if a is None:
            a = self._margin_ok[tower] = np.full(len(self.cand), -1, dtype=np.int8)
        if a[i] < 0:
            a[i] = 1 if self.margin_ok(tower, (float(self.cand[i, 0]), float(self.cand[i, 1]))) else 0
        return bool(a[i])

    def choose(self, tower: str, policy: str, rng: float, occupied: Sequence[tuple[Any, Point]] = (),
               blacklist: Sequence[Point] = (), anchor: Point | None = None) -> Point | None:
        """The best-scoring mask-valid, free, not blacklisted candidate that passes :meth:`margin_ok`; when none
        passes it, the best one without the margin rule (the rule before dec-spot-margin); None when none is free."""
        valid = self.valid(tower)
        score = self.score(policy, rng, anchor, tower)
        order = np.argsort(-score, kind="stable")
        fallback: Point | None = None
        for i in order:
            if not valid[i]:
                continue
            p = (float(self.cand[i, 0]), float(self.cand[i, 1]))
            if any(math.hypot(p[0] - b[0], p[1] - b[1]) < SAME_SPOT_PX for b in blacklist):
                continue
            if not self.is_free(tower, p, occupied):
                continue
            if self.margin <= 0.0 or self._margin_at(tower, int(i)):
                return p
            if fallback is None:
                fallback = p
        return fallback

    def route_point(self, fraction: float, ok: Callable[[float, float], bool], route: int = 0) -> Point | None:
        """The sample point of ``route`` closest to ``fraction`` that passes ``ok`` (e.g. a path-pixel test)."""
        if len(self.samples) == 0:
            return None
        sel = np.nonzero(self.route_index == route)[0]
        if len(sel) == 0:
            sel = np.arange(len(self.samples))
        order = sel[np.argsort(np.abs(self.frac[sel] - fraction), kind="stable")]
        for i in order:
            x, y = float(self.samples[i, 0]), float(self.samples[i, 1])
            if ok(x, y):
                return (x, y)
        return None


# =====================================================================================================
# Placement candidates (from decision/reactions.py)
# =====================================================================================================

_PLACE_PLANNERS: dict[tuple[str, str, tuple[str, ...], float], Any] = {}


def _place_planner(gd: "GameData", map_name: str, map_side: str, types: tuple[str, ...], grid_step: float) -> Any:
    """The coverage :class:`SpotPlanner` of ``map_side`` for ``types`` (cached: the mask tests and coverage maps are
    per map side and tower type)."""
    key = (map_name, map_side, types, float(grid_step))
    sp = _PLACE_PLANNERS.get(key)
    if sp is None:
        sp = _PLACE_PLANNERS[key] = SpotPlanner(FieldGeometry.from_game_data(gd, map_name, map_side, types),
                                                grid_step)
    return sp


def placement_candidates(ms: "MatchState", gd: "GameData", side: int, towers: Sequence[str], *,
                         eco_types: Iterable[str] = ECO_TOWERS, grid_step: float = 8.0, book: Any = None,
                         max_types: int = 1) -> list[tuple[float, Any]]:
    """``(price, PlaceTower)`` of a new attack tower on ``side``'s board, cheapest type first (at most ``max_types``
    types): the "new tower at the best coverage spot" defence candidate of ``SearchPlayer._defence_candidates``,
    built from a state for either side. ``towers``: the side's loadout (eco types and towers without a targeting
    range are not "useful"). The spot is the first free book spot of that type (``maps_ai/book.json``,
    ``book``: a loaded book, default the shipped one), else the free spot of best path coverage within the type's
    range (``SpotPlanner.choose(..., "coverage", ...)``); a type with no free valid spot is skipped."""
    from bloonsim.match.actions import PlaceTower

    sd = ms.sides[side]
    eco = set(eco_types)
    pm = float(gd.rules.price_modifier)
    useful = []
    for t in dict.fromkeys(towers):
        if t in eco or t not in gd.towers:
            continue
        rng = _tower_range(gd, t)
        if rng <= 0.0:
            continue
        useful.append((float(gd.towers[t].base_cost) * pm, t, rng))
    useful.sort()
    if not useful:
        return []
    types = tuple(sorted(t for _, t, _ in useful))
    sp = _place_planner(gd, sd.map_name, sd.map_side, types, grid_step)
    occupied = [(sp.geom.footprints.get(x.type_name) or footprint_for(gd, x.type_name), (float(x.x), float(x.y)))
                for x in sd.towers.values() if x.kind == "tower" and x.type_name in gd.towers]
    if book is None:
        from bloonsim.maps_ai.book import load_book

        book = load_book()
    from bloonsim.maps_ai.book import side_spots

    spots = side_spots(book, sd.map_name, sd.map_side)
    out: list[tuple[float, Any]] = []
    for price, t, rng in useful:
        if len(out) >= max_types:
            break
        p = None
        for b in spots.get(t, ()):
            if sp.geom.allows(t, b[0], b[1]) and sp.is_free(t, b, occupied):
                p = b
                break
        if p is None:
            p = sp.choose(t, "coverage", rng, occupied)
        if p is not None:
            out.append((price, PlaceTower(t, float(p[0]), float(p[1]))))
    return out


# =====================================================================================================
# The search's spots (from search/moves.py; ``env`` is a ``search.moves.Env``)
# =====================================================================================================

def _occupied(env: Env, sp: Any) -> list[tuple[Any, tuple[float, float]]]:
    return [(sp.geom.footprints.get(t.type_name) or footprint_for(env.gd, t.type_name), (float(t.x), float(t.y)))
            for t in env.towers.values()]


#: a spot the game refused within this many px (the player's ``bad_spots``) is not offered again this match
BAD_SPOT_PX = 12.0


def bad_spot(ctx: Any, x: float, y: float) -> bool:
    """Whether (x, y) is within :data:`BAD_SPOT_PX` of a placement the game refused this match (arena_20261107T030143Z:
    the farm at (20, 20), under the HUD's Power_10 widget, refused 71 times and re-issued every decision)."""
    import math as _m

    for _t, bx, by in (getattr(ctx, "cache", None) or {}).get("bad_spots") or ():
        if _m.hypot(float(x) - float(bx), float(y) - float(by)) <= BAD_SPOT_PX:
            return True
    return False


def can_place(env: Env, tower: str, x: float, y: float) -> bool:
    from bloonsim.engine.placement import can_place as _cp

    if bad_spot(getattr(env, "ctx", None), x, y):
        return False
    try:
        return bool(_cp(env.state.sides[env.me], env.gd, env.map_name, tower, float(x), float(y)).ok)
    except Exception:  # noqa: BLE001
        return False


#: the nearest legal spot is looked for on a grid of this many px around the point, nearest first
LEGAL_STEP_PX = 2.0
#: before that grid: the point clamped into the field's bounds for the tower's footprint, then a grid of
#: FINE_STEP_PX around the clamped point out to FINE_PX (a spot on a narrow legal band at the field's edge, e.g. a
#: mirrored farm spot 0.4 px past the bound: space_station right, OPEN_ISSUES 185)
FINE_PX, FINE_STEP_PX = 4.0, 0.5
#: the other side of a mirrored map: a defence tower's spot is the best of the legal spots this near the mirrored
#: point, by its view of the track in this many bins of route fraction
EQUIV_PX, VIEW_BINS = 24.0, 20


@lru_cache(maxsize=None)
def _rings() -> tuple[tuple[float, float, float], ...]:
    """(distance, dx, dy) on the :data:`LEGAL_STEP_PX` grid reaching across any field, nearest first."""
    from bloonsim import constants as C

    s, nx, ny = LEGAL_STEP_PX, int(C.SIDE_WIDTH / LEGAL_STEP_PX), int(C.SIDE_HEIGHT / LEGAL_STEP_PX)
    return tuple(sorted((math.hypot(i * s, j * s), i * s, j * s) for i in range(-nx, nx + 1) for j in range(-ny, ny + 1)))


def _around(x: float, y: float) -> Iterable[tuple[float, tuple[float, float]]]:
    """(distance, point) of the grid points around ``(x, y)`` inside the field, nearest first."""
    from bloonsim import constants as C

    for d, dx, dy in _rings():
        px, py = x + dx, y + dy
        if 0.0 <= px < C.SIDE_WIDTH and 0.0 <= py < C.SIDE_HEIGHT:
            yield d, (px, py)


#: the HUD's power buttons in field coordinates per map side, (x0, y0, x1, y1), each widened by HUD_MARGIN_PX: a
#: placement click there lands on the button (``live.enact_ui`` ``_hud_cover`` refuses it). The live UI tree
#: (arena_20261126e ``act.jsonl``): CPowerButton rects (x, y, w, h) in game coordinates Power_15 (206, 12.75, 36,
#: 36.5) and Power_29 (270, 12.75, 36, 36.5), the three buttons x 206-306, y 12.75-49.25; our field is game x 16-256
#: on the left side (field = game - 16) and 256-496 on the right (field = game - 256)
HUD_MARGIN_PX = 5.0
HUD_RECTS: dict[str, tuple[tuple[float, float, float, float], ...]] = {
    "left": ((190.0 - HUD_MARGIN_PX, 12.75 - HUD_MARGIN_PX, 290.0 + HUD_MARGIN_PX, 49.25 + HUD_MARGIN_PX),),
    "right": ((-50.0 - HUD_MARGIN_PX, 12.75 - HUD_MARGIN_PX, 50.0 + HUD_MARGIN_PX, 49.25 + HUD_MARGIN_PX),),
}


def under_hud(map_side: Any, x: float, y: float) -> bool:
    """Whether field point ``(x, y)`` of ``map_side`` lies in one of :data:`HUD_RECTS`."""
    return any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1 in HUD_RECTS.get(str(map_side), ()))


def legal(side: Any, gd: "GameData", tower: str, x: float, y: float) -> bool:
    """Whether ``tower`` can be placed at ``(x, y)`` on ``side`` (a ``SideState``): ``engine.placement.can_place``
    (mask, field bounds, the towers standing) and not under the HUD (:func:`under_hud`)."""
    from bloonsim.engine.placement import can_place as _cp

    return not under_hud(side.map_side, x, y) and bool(_cp(side, gd, str(side.map_name), tower, float(x), float(y)).ok)


@lru_cache(maxsize=256)
def _mask_spots(gd: "GameData", map_name: str, map_side: Any, tower: str, x: float, y: float) -> tuple:
    """The points the map side's mask allows ``tower`` on (the part of ``engine.placement.can_place`` that no
    standing tower changes) outside the HUD (:func:`under_hud`), in the order they are tried: ``(x, y)`` clamped into the field's bounds for the tower's
    footprint and the :data:`FINE_STEP_PX` grid around it out to :data:`FINE_PX`, nearest first; then the
    :data:`LEGAL_STEP_PX` grid around ``(x, y)`` (:func:`_around`, nearest first)."""
    from bloonsim import constants as C
    from bloonsim.data.mask import mask_allows
    from bloonsim.engine.placement import footprint_of

    fp, mask = footprint_of(gd, tower), gd.map(map_name).sides[map_side].mask
    W, H = float(C.SIDE_WIDTH), float(C.SIDE_HEIGHT)
    bounds = (0.0, W, 0.0, H)
    hx, hy = (fp.radius, fp.radius) if fp.use_radius else (fp.w / 2.0, fp.h / 2.0)
    cx, cy = min(max(x, hx), W - hx - 0.01), min(max(y, hy), H - hy - 0.01)
    n = int(FINE_PX / FINE_STEP_PX)
    fine = sorted((math.hypot(i, j) * FINE_STEP_PX, (cx + i * FINE_STEP_PX, cy + j * FINE_STEP_PX))
                  for i in range(-n, n + 1) for j in range(-n, n + 1) if math.hypot(i, j) <= n)
    return tuple(q for _d, q in fine + list(_around(x, y))
                 if mask_allows(mask, fp, *q, bounds) and not under_hud(map_side, *q))


def nearest_legal(side: Any, gd: "GameData", tower: str, x: float, y: float,
                  avoid: Sequence[tuple[str, tuple[float, float]]] = ()) -> tuple[float, float] | None:
    """The first legal spot (:func:`legal`) of :func:`_mask_spots`' order: near ``(x, y)`` clamped into the field
    (:data:`FINE_PX`), else nearest ``(x, y)`` on a :data:`LEGAL_STEP_PX` grid; None: nowhere. The mask's part of the test is kept per point asked for (:func:`_mask_spots`); the standing towers'
    part (``engine.placement.overlap_check``) is made on each call. ``avoid``: (tower, spot) taken as if that tower
    stood there (a placement refused there, the plan's open spots)."""
    from bloonsim.data.mask import footprints_overlap
    from bloonsim.engine.placement import footprint_of, overlap_check
    from bloonsim.engine.targeting import field_origin

    fp, org = (footprint_of(gd, tower), field_origin(side)) if avoid else (None, None)
    taken = [(footprint_of(gd, str(t)), p) for t, p in avoid]
    return next((q for q in _mask_spots(gd, str(side.map_name), side.map_side, tower, float(x), float(y))
                 if overlap_check(side, gd, tower, *q).ok
                 and not any(footprints_overlap(f, p, fp, q, org) for f, p in taken)), None)


def _view(sp: "SpotPlanner", rng: float, p: Sequence[float]) -> np.ndarray:
    """The track a tower of range ``rng`` at ``p`` sees on ``sp``'s side: its length in range per route-fraction bin."""
    hit = ((sp.samples[:, 0] - p[0]) ** 2 + (sp.samples[:, 1] - p[1]) ** 2) <= rng * rng
    b = np.minimum((sp.frac[hit] * VIEW_BINS).astype(np.int64), VIEW_BINS - 1)
    return np.bincount(b, minlength=VIEW_BINS) * sp.sample_step


def equivalent_spot(side: Any, gd: "GameData", tower: str, src_side: str, src: Sequence[float],
                    xy: Sequence[float]) -> tuple[float, float] | None:
    """The spot on ``side`` (a ``SideState``) equivalent to ``src`` on map side ``src_side``, ``xy`` its mirrored
    point. A farm (``ECO_TOWERS``) or a tower without range: the nearest legal spot to ``xy``. A defence tower: of the
    legal spots within :data:`EQUIV_PX` of ``xy`` the one whose view of the track (:func:`_view`) differs least from
    ``src``'s on its side, the nearer on a tie; none: the nearest legal spot."""
    rng = 0.0 if tower in ECO_TOWERS else _tower_range(gd, tower)
    if rng > 0.0:
        mn = str(side.map_name)
        v0 = _view(_place_planner(gd, mn, src_side, (tower,), 8.0), rng, src)
        sp = _place_planner(gd, mn, str(side.map_side), (tower,), 8.0)
        best = None
        for d, q in _around(float(xy[0]), float(xy[1])):
            if d > EQUIV_PX:
                break
            if legal(side, gd, tower, *q):
                k = (float(np.abs(_view(sp, rng, q) - v0).sum()), d, q)
                best = k if best is None or k < best else best
        if best is not None:
            return best[2]
    return nearest_legal(side, gd, tower, *xy)


def farm_spot(env: Env, tower: str) -> tuple[float, float] | None:
    """The SpotPlanner's "farm" spot anchored on our last placed tower of the type, else the pro spot."""
    try:
        types = tuple(sorted({tower} | {t.type_name for t in env.towers.values()}))
        sp = _place_planner(env.gd, env.map_name, env.side, types, 8.0)
        same = [t for t in env.towers.values() if t.type_name == tower]
        last = max(same, key=lambda t: int(t.id)) if same else None
        anchor = None if last is None else (float(last.x), float(last.y))
        p = sp.choose(tower, "farm", _tower_range(env.gd, tower), _occupied(env, sp), (), anchor=anchor)
        if p is not None:
            return float(p[0]), float(p[1])
    except Exception as e:  # noqa: BLE001 - no planner for this map side: the pro spot
        env.notes.append(f"farm spot: {type(e).__name__}: {e}")
    return pro_spot(env, tower)


def best_spot(env: Env, tower: str) -> tuple[float, float] | None:
    try:
        pc = placement_candidates(env.state, env.gd, env.me, (tower,))
    except Exception:  # noqa: BLE001
        pc = []
    if pc:
        return float(pc[0][1].x), float(pc[0][1].y)
    return None


@lru_cache(maxsize=None)
def pro_line_steps(map_name: str, key: str) -> tuple[tuple[str, float, float, str], ...]:
    """(tower, x, y, side) of the place steps with a recorded spot in the pro line of (map, loadout key)
    (``loadout/plans/pro/<map>/<key>.json``; read as data, never as a strategy)."""
    from bloonsim.loadout.lines import PLANS_DIR

    p = PLANS_DIR / "pro" / map_name / f"{key}.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    out = []
    for s in d.get("build") or ():
        pos = s.get("position")
        if s.get("kind") == "place" and s.get("tower") and pos and s.get("position_side"):
            out.append((str(s["tower"]), float(pos[0]), float(pos[1]), str(s["position_side"])))
    return tuple(out)


_GEO: dict[int, Any] = {}


def _mirror(env: Env, x: float, y: float, src: str) -> tuple[float, float] | None:
    """The point ``(x, y)`` of ``src`` side on our side: moved by the map's stored side transform
    (``maps_ai.mirror.move``); a map without one: the same route kind / fraction / offset
    (``maps_ai.probook.mirror_point``)."""
    from bloonsim.maps_ai.mirror import move
    from bloonsim.maps_ai.probook import GameGeometry, mirror_point, route_coords

    p = move(env.map_name, src, env.side, x, y)
    if p is not None:
        return p
    geo = _GEO.get(id(env.gd))
    if geo is None:
        geo = _GEO[id(env.gd)] = GameGeometry(env.gd)
    try:
        rc = route_coords(geo.routes(env.map_name, src), x, y)
        return None if rc is None else mirror_point(geo, env.map_name, src, env.map_name, env.side, rc)
    except Exception:  # noqa: BLE001
        return None


def pro_spots(env: Env, tower: str) -> list[tuple[float, float]]:
    """The pro spots of ``tower`` on our side, in order: the pro line's recorded place steps of the type (mirrored
    when recorded on the other side), then the pro spot book (``maps_ai/book_pro.json``)."""
    from bloonsim.loadout.loadouts import loadout_key
    from bloonsim.maps_ai.book import BOOK_PRO_PATH, load_book, side_spots

    main = tuple(t for t in env.loadout if t != env.lottery)
    out: list[tuple[float, float]] = []
    for t, x, y, s in pro_line_steps(env.map_name, loadout_key(main)) if main else ():
        if t != tower:
            continue
        p = (x, y) if s == env.side else _mirror(env, x, y, s)
        if p is not None:
            out.append((float(p[0]), float(p[1])))
    try:
        out += list(side_spots(load_book(BOOK_PRO_PATH), env.map_name, env.side).get(tower, ()))
    except Exception:  # noqa: BLE001 - no pro book
        pass
    return out


def pro_spot(env: Env, tower: str) -> tuple[float, float] | None:
    for x, y in pro_spots(env, tower):
        if can_place(env, tower, x, y):
            return float(x), float(y)
    return None


#: the measured spot table of each defence type (``maps_ai/spot_strength.json``, its config)
STRENGTH = {"MonkeyApprentice": "A0/0", "Bloonchipper": "C0/0"}
_STRENGTH: dict = {}
_PROV: dict = {}
_MEASURED: dict = {}


def recorded(label: str) -> bool:
    """Whether a spot's provenance label (:func:`pro_provenance`) derives from recorded pro placements."""
    return label in ("data", "mirror", "data-weak", "pro_line") or label.startswith("transfer")


def pro_provenance(gd: Any, map_name: str, side: str) -> dict[tuple[str, int, int], str]:
    """{(tower, x, y) rounded to 1 px: provenance} of the pro spots :func:`pro_spots` gives: the pro book's
    clusters (``book_pro.json`` ``pro.clusters``, ``side_source``; a ``simscore`` / ``book`` cluster with recorded
    rows (n > 0, mirror_of, transfer_of) is "data-weak", ``probook.py`` step 2), its ``simscore.picks``, the base
    books' spots ("book": ``book_sim.json``, ``book.json``), and the recorded pro line's place steps ("pro_line",
    :func:`pro_line_steps`, mirrored to ``side``)."""
    from pathlib import Path
    from types import SimpleNamespace

    from bloonsim.league.game import BOT_TOWERS
    from bloonsim.loadout.loadouts import loadout_key
    from bloonsim.maps_ai.book import BOOK_PATH, BOOK_PRO_PATH, BOOK_SIM_PATH, load_book, side_spots

    hit = _PROV.get((map_name, side))
    if hit is not None:
        return hit
    d = json.loads(Path(BOOK_PRO_PATH).read_text(encoding="utf-8"))
    out: dict[tuple[str, int, int], str] = _PROV.setdefault((map_name, side), {})
    for p in ((d.get("simscore") or {}).get("picks") or {}).get(map_name, {}).get(side, ()):
        out[(p["tower"], round(p["spot"][0]), round(p["spot"][1]))] = str(p["side_source"])
    for t, cl in (((d.get("pro") or {}).get("clusters") or {}).get(map_name, {}).get(side) or {}).items():
        for c in cl:
            s = str(c["side_source"])
            if s in ("simscore", "book") and (int(c.get("n") or 0) > 0 or c.get("mirror_of") or c.get("transfer_of")):
                s = "data-weak"
            out[(t, round(c["x"]), round(c["y"]))] = s
    for path in (BOOK_SIM_PATH, BOOK_PATH):
        try:
            for t, pts in side_spots(load_book(path), map_name, side).items():
                for x, y in pts:
                    out.setdefault((t, round(x), round(y)), "book")
        except Exception:  # noqa: BLE001 - a map the base book does not hold
            pass
    env = SimpleNamespace(gd=gd, map_name=map_name, side=side)
    for t, x, y, s in pro_line_steps(map_name, loadout_key(tuple(BOT_TOWERS))):
        q = (x, y) if s == side else _mirror(env, x, y, s)
        if q is not None:
            out[(t, round(q[0]), round(q[1]))] = "pro_line"
    return out


def measured_spots(gd: Any, map_name: str, side: str, tower: str) -> list[tuple[float, float]]:
    """The measured spots of a ``STRENGTH`` type on the map side (``spot_strength.json``), by the sum of the early
    ``rank`` and the late ``rank_late`` (a tower stands to the end; a row not measured late yet: its ``rank``
    twice), ties by ``rank``, without the recording-derived ones (:func:`recorded` of :func:`pro_provenance`); [] for another type; a side
    the file does not hold raises."""
    if tower not in STRENGTH:
        return []
    key = (map_name, side, tower)
    if key not in _MEASURED:
        if not _STRENGTH:
            from pathlib import Path

            _STRENGTH.update(json.loads((Path(__file__).parent / "spot_strength.json").read_text())["maps"])
        rows = (_STRENGTH.get(map_name) or {}).get(side, {}).get(STRENGTH[tower])
        if rows is None:
            raise ValueError(f"no measured spots for {map_name} {side} {tower}: run tools/spot_facts.py spots "
                             f"--maps {map_name}:{side} --out F, then tools/spot_facts.py merge F ...")
        prov = pro_provenance(gd, map_name, side)
        _MEASURED[key] = [(float(r["x"]), float(r["y"])) for r in
                          sorted(rows, key=lambda r: (r["rank"] + (r.get("late") or {}).get("rank_late", r["rank"]),
                                                      r["rank"]))
                          if not recorded(prov.get((tower, round(r["x"]), round(r["y"])), ""))]
    return list(_MEASURED[key])


__all__ = ["BAD_SPOT_PX", "EQUIV_PX", "FARM_CLUSTER_WEIGHT", "FARM_PATH_CLEARANCE_PX", "LEGAL_STEP_PX",
           "ROUTE_SAMPLE_STEP_PX", "SAME_SPOT_PX", "SPOT_MARGIN_PX", "VIEW_BINS", "FieldGeometry", "Point",
           "STRENGTH", "SpotPlanner", "bad_spot", "best_spot", "can_place", "equivalent_spot", "farm_spot",
           "footprint_for", "legal", "measured_spots", "nearest_legal", "placement_candidates", "pro_line_steps",
           "pro_provenance", "pro_spot", "pro_spots", "recorded"]
