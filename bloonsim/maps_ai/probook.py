"""[pro-book] The pro spot book: tower centres clustered from pro matches' recorded placements.  [MAPS]

Design: ``docs/data/PRO_DATA_TO_DEFAULTS.md`` section 2 (brief B2). Input is the ``placements`` table
of the real-match dataset (section 2.2; built by ``bloonsim.trace.dataset_tables``, branch ``pro-extract``): one row
per recorded ``PlaceTower`` of a Default-rules human match with ``map, side, slot, tower, x, y, r, dt, cash_before,
stage_tiers_by_round, sold_round, kept, final_tiers, targeting_modes, weight`` and the player's leaderboard ``rank``.
The rows are read through one adapter (:func:`placement_rows`), so a renamed column changes one place. [pro-rooms]
Pro = the match was played in a pro arena room (2026-10-31, section 8): the input is the pro tables
(``pro_tables.json``, built with ``pro_rooms=PRO_ROOMS``: [zomg-only] the room named exactly ``ZOMG``), so every
row enters (:func:`pro_rows`); the old
leaderboard gate (``rank is not None and rank <= rank_max``) is an optional extra. The two Arena groups are pooled
by default (:data:`GROUP`). Medals are not used.

Steps (per ``(map, side, tower)``):

1. **Weighted clustering** in side-local px (:func:`cluster_rows`): a row joins the nearest cluster whose weighted
   centre is within ``R_T`` (the tower's footprint radius, floor :data:`MIN_RADIUS_PX`), else starts one; clusters
   closer than ``R_T`` merge. Weight per row = the table's ``weight`` (winner 1.0, loser 0.25, no winner 0.5).
2. **Summary** (:func:`summarize`): weighted centre snapped to the nearest legal 2 px grid centre, ``support`` (sum
   of weights), ``n``, ``matches``, round quantiles, the most common final tiers, the most common last targeting
   mode (None when never set), ``order_rank`` (mean ordinal of the type in the player's build), ``kept`` (support of
   the rows whose tower stood at the end), the route-relative ``(f, d, route)`` (:func:`route_coords`).
   A cluster is "pro" when ``support >= min_support`` and ``matches >= min_matches``; below it it is a candidate the
   scorer may pick (never placed without the scorer).
3. **Generalisation** (section 2.3): a pro cluster with data on one side only is mirrored to the other side through
   its route-relative coordinates (:func:`mirror_point`; ``side_source = "mirror"``; the sign of ``d`` flips when the
   two sides' routes turn the opposite way, i.e. one side is the other reflected); with the scorer, a ``(map, side,
   tower)`` with no data on the map takes the route-relative clusters of the map with the most support for that
   tower (``"transfer:<map>"``), re-scored here. Everything else falls back to the base book's spots
   (``book_sim.json`` where simulated, ``"simscore"``; ``book.json``, ``"book"``), so the book never has a hole.
4. **Scorer** (optional, injectable): ``scorer(map, side, tower, spots, standing) -> [(score, targeting), ...]``
   (:func:`simscore_scorer` wraps ``simscore.score_spots``; unit tests pass a stub, no engine forks). It orders two
   clusters of one type whose supports are within 25 %, picks the best legal centre of a mirrored / transferred
   spot's 8 px neighbourhood, and gives the generalised spots their targeting mode.

Spots of a side are pairwise non-overlapping (every accepted spot fits with all earlier ones standing, the check of
``book.validate_book``); higher-support data come first, then mirrored, transferred and base spots. Per type the
book list is the pro spots ordered by ``order_rank`` then support, then the remaining base spots, so the k-th place
step of a type takes the k-th spot (``book.assign_refs``). The output has ``book_sim.json``'s shape plus a ``"pro"``
provenance block (section 2.4); ``simscore.picks`` carries each spot's targeting mode for ``book.assign_targeting``.

Geometry is behind :class:`GameGeometry` (masks, footprints, routes from the game data) so the clustering, the side
transfer and the fallbacks are unit-testable on a synthetic geometry. CLI: ``python -m bloonsim.maps_ai.book build
--pro`` (``book.py``).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Protocol, Sequence

import numpy as np

from bloonsim.maps_ai.spots import SAMPLE_STEP, RouteSamples

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData

SIDES = ("left", "right")
#: [pro-rooms] the groups of the dataset tables pooled by default (``dataset_tables.group_of``: ``mode/ruleset``;
#: comma list; spots are rule-neutral, user 2026-10-31)
GROUP = "Arena/Default,Arena/FreePowerups_BoostsOnly"
#: the optional leaderboard-rank filter (None = off: the pro tables are already room-filtered, section 8)
RANK_MAX: int | None = None
MIN_SUPPORT = 2.0
MIN_MATCHES = 2
WEIGHTS = {"winner": 1.0, "loser": 0.25, "unknown": 0.5}
MIN_RADIUS_PX = 10.0
GRID_STEP = 2
#: how far a cluster centre may move to reach a legal grid centre (simscore.GRID_PX)
SNAP_PX = 8
#: the scorer's neighbourhood around a mirrored / transferred centre (simscore.GRID_PX)
NEIGHBOUR_PX = 8
#: two clusters of one type whose supports are within this ratio are ordered by the scorer
TIE_RATIO = 1.25
#: consecutive route samples farther apart than this many sample steps are a teleport gap
_GAP_STEPS = 3.0

Point = tuple[float, float]
Standing = Sequence[tuple[str, Point]]
#: scorer(map, side, tower, spots, standing) -> one (score, targeting mode or None) per spot
Scorer = Callable[[str, str, str, Sequence[Point], Standing], Sequence[tuple[float, str | None]]]


# ======================================================================================================
# the placements table (B1's shape, section 2.2) through one adapter
# ======================================================================================================

@dataclass(frozen=True, slots=True)
class Placement:
    match_id: str
    slot: int
    map: str
    side: str
    tower: str
    x: float
    y: float
    r: int
    dt: int
    rank: int | None
    weight: float
    kept: bool
    sold_round: int | None
    final_tiers: tuple[int, ...] | None
    targeting_modes: tuple[str, ...]
    ordinal: int | None = None
    #: this placement's index among the player's placements of the same tower type (0 = first)
    type_k: int = 0


def _weight_of(raw: Mapping[str, Any]) -> float:
    w = raw.get("weight")
    if w is not None:
        return float(w)
    won = raw.get("won")
    return WEIGHTS["unknown"] if won is None else WEIGHTS["winner" if won else "loser"]


def _row(raw: Mapping[str, Any]) -> Placement:
    """One table row -> :class:`Placement`. The only place that knows the column names (section 2.2; ``tower`` is
    the tower type, ``tower_type`` accepted too; ``rank`` / ``player_rank``; ``targeting_modes`` / ``targeting``)."""
    tower = raw.get("tower_type") if isinstance(raw.get("tower_type"), str) else raw.get("tower")
    ordinal = raw.get("ordinal", raw.get("tower") if isinstance(raw.get("tower"), int) else None)
    rank = raw.get("rank", raw.get("player_rank"))
    tiers = raw.get("final_tiers")
    modes = raw.get("targeting_modes", raw.get("targeting")) or ()
    if isinstance(modes, str):
        modes = (modes,)
    return Placement(match_id=str(raw.get("match_id", raw.get("match", ""))), slot=int(raw.get("slot") or 0),
                     map=str(raw["map"]), side=str(raw["side"]), tower=str(tower), x=float(raw["x"]),
                     y=float(raw["y"]), r=int(raw.get("r") or 0), dt=int(raw.get("dt") or 0),
                     rank=None if rank is None else int(rank), weight=_weight_of(raw),
                     kept=bool(raw.get("kept", raw.get("sold_round") is None)),
                     sold_round=None if raw.get("sold_round") is None else int(raw["sold_round"]),
                     final_tiers=None if tiers is None else tuple(int(t) for t in tiers),
                     targeting_modes=tuple(str(m) for m in modes),
                     ordinal=None if ordinal is None else int(ordinal))


def split_groups(group: str | Iterable[str]) -> tuple[str, ...]:
    """``"Arena/Default,Arena/FreePowerups_BoostsOnly"`` (or a list) -> the group names, in order."""
    parts = str(group).split(",") if isinstance(group, str) else [str(g) for g in group]
    return tuple(dict.fromkeys(g.strip() for g in parts if g.strip()))


def placement_rows(table: Any, group: str | Iterable[str] = GROUP) -> list[Placement]:
    """The rows of a placements table: a list of rows, ``{"placements": [...]}``, or a ``tables.json`` dict (its
    ``groups[g]["placements"]`` for every ``g`` of ``group``, a comma list pooled). Rows carrying a ``group`` column
    are kept only for those groups. Each row gets its ``type_k`` (index among the same player's placements of that
    type, by ordinal, then round and dt)."""
    groups = split_groups(group)
    if isinstance(table, Mapping) and "groups" in table:
        tg = table.get("groups") or {}
        table = [r for g in groups for r in ((tg.get(g) or {}).get("placements") or [])]
    if isinstance(table, Mapping):
        table = table.get("placements") or []
    raws = [r for r in table if r.get("group") is None or r.get("group") in groups]
    rows = [_row(r) for r in raws]
    by_player: dict[tuple[str, int, str], list[int]] = defaultdict(list)
    for i, p in enumerate(rows):
        by_player[(p.match_id, p.slot, p.tower)].append(i)
    out = list(rows)
    for idx in by_player.values():
        idx.sort(key=lambda i: (rows[i].ordinal is None, rows[i].ordinal or 0, rows[i].r, rows[i].dt, i))
        for k, i in enumerate(idx):
            out[i] = _replace_k(rows[i], k)
    return out


def _replace_k(p: Placement, k: int) -> Placement:
    return replace(p, type_k=k)


def pro_rows(rows: Iterable[Placement], rank_max: int | None = RANK_MAX) -> list[Placement]:
    """[pro-rooms] The rows that enter the book: every row (``rank_max`` None, the default: the pro tables are
    already room-filtered), else the rows of players ranked at most ``rank_max`` (unranked rows never enter)."""
    if rank_max is None:
        return list(rows)
    return [p for p in rows if p.rank is not None and p.rank <= rank_max]


def read_table(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ======================================================================================================
# geometry: masks, footprints, routes (the game data, or a synthetic stub in tests)
# ======================================================================================================

class Geometry(Protocol):
    fingerprint: str

    def radius(self, tower: str) -> float: ...

    def routes(self, map_name: str, side: str) -> Sequence[RouteSamples]: ...

    def allows(self, map_name: str, side: str, tower: str, x: float, y: float) -> bool: ...

    def fits(self, map_name: str, side: str, tower: str, x: float, y: float, standing: Standing) -> bool: ...


class GameGeometry:
    """The engine's own tests: ``engine.placement.can_place`` (mask, bounds, own-tower overlap) exactly as
    ``book.validate_book`` runs it, the footprint of ``engine.placement.footprint_of``, ``spots.route_samples``."""

    def __init__(self, gd: "GameData") -> None:
        self.gd = gd
        self.fingerprint = gd.fingerprint
        self._routes: dict[tuple[str, str], tuple[RouteSamples, ...]] = {}

    def radius(self, tower: str) -> float:
        from bloonsim.engine.placement import footprint_of

        if tower not in self.gd.towers:  # a type the sim does not model (never placed: fits() is False)
            return MIN_RADIUS_PX
        fp = footprint_of(self.gd, tower)
        return float(fp.radius) if fp.use_radius else 0.5 * max(float(fp.w), float(fp.h))

    def routes(self, map_name: str, side: str) -> Sequence[RouteSamples]:
        from bloonsim.maps_ai.spots import route_samples

        key = (map_name, side)
        if key not in self._routes:
            self._routes[key] = route_samples(self.gd.map(map_name).sides[side], SAMPLE_STEP)
        return self._routes[key]

    def allows(self, map_name: str, side: str, tower: str, x: float, y: float) -> bool:
        return self.fits(map_name, side, tower, x, y, ())

    def fits(self, map_name: str, side: str, tower: str, x: float, y: float, standing: Standing) -> bool:
        from bloonsim.engine.placement import can_place

        if tower not in self.gd.towers:
            return False
        fake = SimpleNamespace(map_side=side, index=0, towers={})
        for i, (t, (sx, sy)) in enumerate(standing):
            # flags: engine.placement.overlap_check reads ``t.flags`` ([sold-overlap]); without it this crashed
            # (AttributeError) whenever a standing tower was offered (tools/pro_holdout.py, B8 2026-11-13)
            fake.towers[i + 1] = SimpleNamespace(id=i + 1, kind="tower", owner=0, type_name=t, x=float(sx),
                                                 y=float(sy), flags={})
        return bool(can_place(fake, self.gd, map_name, tower, float(x), float(y)).ok)  # type: ignore[arg-type]


def simscore_scorer(gd: "GameData", workers: int = 4) -> Scorer:
    """The simulated scorer (``simscore.score_spots`` on exactly the given spots, every targeting mode searched,
    the standing towers at 0-0): one ``(score, targeting)`` per spot."""
    from bloonsim.maps_ai import simscore

    def score(map_name: str, side: str, tower: str, spots: Sequence[Point], standing: Standing
              ) -> list[tuple[float, str | None]]:
        st = simscore.score_spots(gd, map_name, side, tower, (), spots=[(float(x), float(y)) for x, y in spots],
                                  standing=[(t, float(p[0]), float(p[1]), (), None) for t, p in standing],
                                  workers=workers, search_targeting=True)
        got = {(float(s.spot[0]), float(s.spot[1])): (float(s.score), s.targeting) for s in st.spots}
        return [got.get((float(x), float(y)), (-1.0, None)) for x, y in spots]

    return score


def polyline_route(points: Sequence[Point], step: float = SAMPLE_STEP, sent: bool = True,
                   natural: float = 1.0) -> RouteSamples:
    """A :class:`RouteSamples` along a polyline (the sampling of ``spots.sample_route``: ceil(len/step) samples per
    segment at (k + 0.5) / n); synthetic geometries in tests."""
    P = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    seg = np.hypot(*(P[1:] - P[:-1]).T)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[-1]) or 1.0
    out_p, out_f = [], []
    for j in range(len(P) - 1):
        if seg[j] <= 0:
            continue
        n = max(1, int(math.ceil(seg[j] / step)))
        t = (np.arange(n) + 0.5) / n
        out_p.append(P[j][None, :] + (P[j + 1] - P[j])[None, :] * t[:, None])
        out_f.append((cum[j] + t * seg[j]) / total)
    pts = np.concatenate(out_p) if out_p else np.zeros((0, 2))
    frac = np.concatenate(out_f) if out_f else np.zeros(0)
    return RouteSamples(nodes=(), sent=sent, natural=float(natural), points=pts, frac=frac,
                        turn=np.zeros(len(frac)), step=float(step))


# ======================================================================================================
# route-relative coordinates (section 2.1)
# ======================================================================================================

def _segments(rt: RouteSamples) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    P = np.asarray(rt.points, dtype=np.float64)
    if len(P) < 2:
        z = np.zeros((0, 2))
        return z, z, np.zeros(0, dtype=bool)
    A, B = P[:-1], P[1:]
    L = np.hypot(*(B - A).T)
    ok = (L > 0) & (L <= _GAP_STEPS * max(rt.step, 1e-9))
    return A, B, ok


def turn_sign(rt: RouteSamples) -> int:
    """The sign of the route's total signed turning (+1 / -1; 0 for a straight route): a reflected side turns the
    other way, so the signed offset ``d`` flips between the two."""
    A, B, ok = _segments(rt)
    if not ok.any():
        return 0
    h = np.arctan2(*(B - A)[:, ::-1].T)
    tot = 0.0
    prev = None
    for i in range(len(h)):
        if not ok[i]:
            prev = None
            continue
        if prev is not None:
            tot += (h[i] - prev + math.pi) % (2 * math.pi) - math.pi
        prev = h[i]
    return 0 if abs(tot) < 1e-6 else (1 if tot > 0 else -1)


def _pick_route(routes: Sequence[RouteSamples], kind: str) -> RouteSamples | None:
    if not routes:
        return None
    if kind == "sent":
        return next((r for r in routes if r.sent), routes[0])
    nat = [r for r in routes if not r.sent]
    return max(nat, key=lambda r: r.natural) if nat else next((r for r in routes if r.sent), routes[0])


def route_coords(routes: Sequence[RouteSamples], x: float, y: float) -> dict[str, Any] | None:
    """``{"f", "d", "route"}``: the fraction along the nearest route (sent route first on ties), the signed distance
    to it (positive on the left of the heading, ``cross(heading, p - q) > 0``) and the route kind (sent / natural)."""
    p = np.array([float(x), float(y)])
    best: tuple[float, int, int, float] | None = None
    for ri, rt in enumerate(routes):
        A, B, ok = _segments(rt)
        if not ok.any():
            continue
        AB = B - A
        L2 = (AB ** 2).sum(axis=1)
        t = np.clip(((p - A) * AB).sum(axis=1) / np.where(L2 > 0, L2, 1.0), 0.0, 1.0)
        Q = A + AB * t[:, None]
        dist = np.hypot(*(p - Q).T)
        dist = np.where(ok, dist, np.inf)
        i = int(np.argmin(dist))
        if best is None or dist[i] < best[0] - 1e-9:
            best = (float(dist[i]), ri, i, float(t[i]))
    if best is None:
        return None
    dist, ri, i, t = best
    rt = routes[ri]
    A, B, _ = _segments(rt)
    a, b = A[i], B[i]
    q = a + (b - a) * t
    h = (b - a) / float(np.hypot(*(b - a)))
    cross = h[0] * (p[1] - q[1]) - h[1] * (p[0] - q[0])
    f = float(rt.frac[i] + t * (rt.frac[i + 1] - rt.frac[i]))
    return {"f": round(f, 6), "d": round(math.copysign(dist, cross) if dist > 0 else 0.0, 4),
            "route": "sent" if rt.sent else "natural"}


def route_point(rt: RouteSamples, f: float, d: float) -> Point | None:
    """The point at fraction ``f`` along ``rt`` offset by ``d`` on the left of its heading (inverse of
    :func:`route_coords` on that route)."""
    A, B, ok = _segments(rt)
    if not ok.any():
        return None
    F = np.asarray(rt.frac, dtype=np.float64)
    F0, F1 = F[:-1], F[1:]
    idx = np.nonzero(ok & (F0 <= f) & (f <= F1))[0]
    if len(idx):
        i = int(idx[0])
        t = 0.0 if F1[i] <= F0[i] else (f - F0[i]) / (F1[i] - F0[i])
    else:  # beyond the samples: the nearest end segment
        cand = np.nonzero(ok)[0]
        i = int(cand[0]) if f < F0[cand[0]] else int(cand[-1])
        t = 0.0 if f < F0[i] else 1.0
    a, b = A[i], B[i]
    q = a + (b - a) * t
    h = (b - a) / float(np.hypot(*(b - a)))
    return float(q[0] - h[1] * d), float(q[1] + h[0] * d)


def mirror_point(geo: Geometry, map_name: str, src_side: str, dst_map: str, dst_side: str,
                 rc: Mapping[str, Any]) -> Point | None:
    """The route-relative point ``rc`` (from ``src_side`` of ``map_name``) on ``dst_side`` of ``dst_map``: same
    route kind, same fraction, same offset (sign flipped when the two routes turn opposite ways)."""
    src = _pick_route(geo.routes(map_name, src_side), str(rc["route"]))
    dst = _pick_route(geo.routes(dst_map, dst_side), str(rc["route"]))
    if src is None or dst is None:
        return None
    s1, s2 = turn_sign(src), turn_sign(dst)
    d = float(rc["d"]) * (-1.0 if s1 * s2 < 0 else 1.0)
    return route_point(dst, float(rc["f"]), d)


# ======================================================================================================
# clustering and summaries (section 2.2)
# ======================================================================================================

@dataclass(slots=True)
class Cluster:
    map: str
    side: str
    tower: str
    rows: list[Placement] = field(default_factory=list)

    @property
    def support(self) -> float:
        return float(sum(p.weight for p in self.rows))

    def centre(self) -> Point:
        w = np.array([p.weight for p in self.rows], dtype=np.float64)
        xy = np.array([(p.x, p.y) for p in self.rows], dtype=np.float64)
        if w.sum() <= 0:
            m = xy.mean(axis=0)
        else:
            m = (xy * w[:, None]).sum(axis=0) / w.sum()
        return float(m[0]), float(m[1])


def tower_radius(geo: Geometry, tower: str) -> float:
    return max(MIN_RADIUS_PX, float(geo.radius(tower)))


def cluster_rows(rows: Sequence[Placement], radius: float) -> list[Cluster]:
    """Greedy weighted agglomeration of one ``(map, side, tower)`` (section 2.2 step 1): in (match, slot, type_k)
    order each row joins the nearest cluster whose weighted centre is within ``radius``, else starts one; then the
    closest pair of clusters closer than ``radius`` merges until none is."""
    order = sorted(rows, key=lambda p: (p.match_id, p.slot, p.type_k, p.r, p.dt, p.x, p.y))
    out: list[Cluster] = []
    for p in order:
        best, bd = None, None
        for c in out:
            cx, cy = c.centre()
            d = math.hypot(p.x - cx, p.y - cy)
            if d <= radius and (bd is None or d < bd):
                best, bd = c, d
        if best is None:
            out.append(Cluster(p.map, p.side, p.tower, [p]))
        else:
            best.rows.append(p)
    while True:
        pair, pd = None, None
        cs = [c.centre() for c in out]
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                d = math.hypot(cs[i][0] - cs[j][0], cs[i][1] - cs[j][1])
                if d < radius and (pd is None or d < pd):
                    pair, pd = (i, j), d
        if pair is None:
            return out
        i, j = pair
        out[i].rows.extend(out[j].rows)
        del out[j]


def _weighted_mode(votes: Iterable[tuple[Any, float]]) -> Any:
    acc: dict[Any, list[float]] = {}
    for v, w in votes:
        a = acc.setdefault(v, [0.0, 0.0])
        a[0] += w
        a[1] += 1
    if not acc:
        return None
    return min(acc, key=lambda v: (-acc[v][0], -acc[v][1], json.dumps(v)))


def snap(geo: Geometry, map_name: str, side: str, tower: str, x: float, y: float,
         max_px: float = SNAP_PX, standing: Standing = ()) -> Point | None:
    """The nearest legal 2 px grid centre within ``max_px`` (ties: smaller y, then x), or None."""
    g = GRID_STEP
    cands = []
    for gx in range(int(math.floor((x - max_px) / g)) * g, int(math.ceil((x + max_px) / g)) * g + 1, g):
        for gy in range(int(math.floor((y - max_px) / g)) * g, int(math.ceil((y + max_px) / g)) * g + 1, g):
            d2 = (gx - x) ** 2 + (gy - y) ** 2
            if d2 <= max_px * max_px + 1e-9:
                cands.append((d2, gy, gx))
    for _, gy, gx in sorted(cands):
        ok = geo.fits(map_name, side, tower, float(gx), float(gy), standing) if standing else \
            geo.allows(map_name, side, tower, float(gx), float(gy))
        if ok:
            return float(gx), float(gy)
    return None


def _q(xs: Sequence[float]) -> dict[str, float] | None:
    if not xs:
        return None
    a = np.asarray(xs, dtype=np.float64)
    return {f"p{q}": float(np.quantile(a, q / 100.0)) for q in (25, 50, 75)}


def summarize(geo: Geometry, c: Cluster) -> dict[str, Any]:
    """The cluster summary of section 2.2 step 2 (``x``/``y`` = the snapped centre, None when no legal grid centre
    is within :data:`SNAP_PX`; ``mean`` = the weighted centre itself)."""
    mx, my = c.centre()
    sp = snap(geo, c.map, c.side, c.tower, mx, my)
    rc = route_coords(geo.routes(c.map, c.side), *(sp or (mx, my))) or {"f": None, "d": None, "route": None}
    last = [(p.targeting_modes[-1], p.weight) for p in c.rows if p.targeting_modes]
    tiers = [(tuple(p.final_tiers), p.weight) for p in c.rows if p.final_tiers is not None]
    top_tiers = _weighted_mode(tiers)
    return {"x": None if sp is None else sp[0], "y": None if sp is None else sp[1],
            "mean": [round(mx, 4), round(my, 4)], "f": rc["f"], "d": rc["d"], "route": rc["route"],
            "support": round(c.support, 6), "n": len(c.rows), "matches": len({p.match_id for p in c.rows}),
            "rounds": _q([float(p.r) for p in c.rows]), "tiers": None if top_tiers is None else list(top_tiers),
            "targeting": _weighted_mode(last), "order_rank": round(float(np.mean([p.type_k for p in c.rows])), 6),
            "kept": round(float(sum(p.weight for p in c.rows if p.kept)), 6), "side_source": "data",
            "sim_score": None}


def clusters_of(geo: Geometry, rows: Sequence[Placement]) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
    """``(map, side, tower)`` -> cluster summaries (unordered), every cluster of the rows."""
    groups: dict[tuple[str, str, str], list[Placement]] = defaultdict(list)
    for p in rows:
        groups[(p.map, p.side, p.tower)].append(p)
    out = {}
    for key in sorted(groups):
        out[key] = [summarize(geo, c) for c in cluster_rows(groups[key], tower_radius(geo, key[2]))]
    return out


def is_pro(s: Mapping[str, Any], min_support: float, min_matches: int) -> bool:
    return float(s["support"]) >= min_support - 1e-9 and int(s["matches"]) >= min_matches


# ======================================================================================================
# the book (sections 2.3 / 2.4)
# ======================================================================================================

def _spot_rec(tower: str, xy: Point | None, src: str, geo: Geometry, map_name: str, side: str,
              base: Mapping[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
    """A spot record on (map, side) at ``xy`` (None: no legal centre; dropped by :meth:`_Side.offer`): the
    cluster statistics of ``base`` (a summary), the route-relative coordinates of ``xy`` on this side."""
    rec = {"mean": None, "support": 0.0, "n": 0, "matches": 0, "rounds": None, "tiers": None, "targeting": None,
           "order_rank": None, "kept": 0.0, "sim_score": None}
    rec.update(base or {})
    rc = (route_coords(geo.routes(map_name, side), *xy) if xy is not None else None) or \
        {"f": None, "d": None, "route": None}
    rec.update(rc)
    rec.update(x=None if xy is None else float(xy[0]), y=None if xy is None else float(xy[1]), side_source=src,
               tower=tower)
    rec.update(kw)
    return rec


class _Side:
    """The spots accepted on one (map, side), in acceptance order (each fits with all earlier ones standing)."""

    def __init__(self, geo: Geometry, map_name: str, side: str) -> None:
        self.geo, self.map, self.side = geo, map_name, side
        self.spots: list[dict[str, Any]] = []
        self.dropped: list[dict[str, Any]] = []

    def standing(self, skip: Sequence[dict[str, Any]] = ()) -> list[tuple[str, Point]]:
        return [(s["tower"], (s["x"], s["y"])) for s in self.spots if not any(s is k for k in skip)]

    def offer(self, rec: dict[str, Any]) -> bool:
        if rec.get("x") is None:
            self.dropped.append({**rec, "reason": "no legal centre"})
            return False
        if not self.geo.fits(self.map, self.side, rec["tower"], rec["x"], rec["y"], self.standing()):
            self.dropped.append({**rec, "reason": "overlaps an earlier spot"})
            return False
        self.spots.append(rec)
        return True


def _best_near(geo: Geometry, scorer: Scorer | None, map_name: str, side: str, tower: str, centre: Point | None,
               extra: Sequence[dict[str, Any]], standing: Standing) -> tuple[Point | None, dict[str, Any] | None,
                                                                            float | None, str | None]:
    """The spot for a generalised centre: without a scorer the snapped centre; with it the best of the snapped
    centre, its 8 px neighbourhood and the ``extra`` (low-support) candidates -> (spot, extra rec or None, score,
    targeting)."""
    sp = None if centre is None else snap(geo, map_name, side, tower, centre[0], centre[1])
    if scorer is None:
        return sp, None, None, None
    cands: list[tuple[Point, dict[str, Any] | None]] = []
    if sp is not None and geo.fits(map_name, side, tower, sp[0], sp[1], standing):
        cands.append((sp, None))
    if sp is not None:
        for dx in (-NEIGHBOUR_PX, 0, NEIGHBOUR_PX):
            for dy in (-NEIGHBOUR_PX, 0, NEIGHBOUR_PX):
                p = (sp[0] + dx, sp[1] + dy)
                if (dx or dy) and geo.fits(map_name, side, tower, p[0], p[1], standing):
                    cands.append((p, None))
    for e in extra:
        if e.get("x") is not None and geo.fits(map_name, side, tower, e["x"], e["y"], standing):
            cands.append(((e["x"], e["y"]), e))
    if not cands:
        return None, None, None, None
    scores = list(scorer(map_name, side, tower, [c[0] for c in cands], standing))
    i = max(range(len(cands)), key=lambda j: (float(scores[j][0]), -j))
    return cands[i][0], cands[i][1], float(scores[i][0]), scores[i][1]


def _base_targeting(base: Mapping[str, Any], map_name: str, side: str) -> dict[tuple[str, Point], str]:
    picks = ((base.get("simscore") or {}).get("picks") or {}).get(map_name, {}).get(side) or ()
    return {(str(p.get("tower")), (float(p["spot"][0]), float(p["spot"][1]))): str(p.get("targeting") or "")
            for p in picks if p.get("spot") is not None}


def _order_type(recs: list[dict[str, Any]], scorer: Scorer | None, sd: _Side) -> list[dict[str, Any]]:
    """Section 2.2 step 3 (``order_rank`` then support) and 2.3 use 1 (the scorer orders two adjacent clusters
    whose supports are within 25 %)."""
    recs = sorted(recs, key=lambda s: (s["order_rank"] if s["order_rank"] is not None else 1e9, -s["support"],
                                       s["y"], s["x"]))
    if scorer is None:
        return recs
    i = 0
    while i + 1 < len(recs):
        a, b = recs[i], recs[i + 1]
        lo, hi = sorted((float(a["support"]), float(b["support"])))
        if lo > 0 and hi <= TIE_RATIO * lo:
            stand = sd.standing(skip=(a, b))
            (sa, ma), (sb, mb) = scorer(sd.map, sd.side, a["tower"], [(a["x"], a["y"]), (b["x"], b["y"])], stand)
            a["sim_score"], b["sim_score"] = float(sa), float(sb)
            if float(sb) > float(sa) + 1e-12:
                recs[i], recs[i + 1] = b, a
            i += 2
        else:
            i += 1
    return recs


def build_side(geo: Geometry, map_name: str, side: str, clusters: Mapping[tuple[str, str, str], list[dict]],
               base: Mapping[str, Any], *, towers: Sequence[str] | None = None, scorer: Scorer | None = None,
               min_support: float = MIN_SUPPORT, min_matches: int = MIN_MATCHES) -> dict[str, Any]:
    """One (map, side) of the pro book: ``{"entry": {tower: [[x, y], ...]}, "picks": [...], "clusters": {tower:
    [...]}, "dropped": [...]}`` (sections 2.2 step 3 and 2.3)."""
    other = SIDES[1 - SIDES.index(side)]
    base_entry = (base.get("maps") or {}).get(map_name, {}).get(side, {}) or {}
    data_types = sorted({t for (m, _, t) in clusters if m == map_name})
    types = list(towers) if towers is not None else list(dict.fromkeys(list(base_entry) + data_types))
    sd = _Side(geo, map_name, side)

    def pro(s_side: str, t: str) -> list[dict]:
        return [dict(s, tower=t) for s in clusters.get((map_name, s_side, t), []) if is_pro(s, min_support,
                                                                                            min_matches)]

    def weak(s_side: str, t: str) -> list[dict]:
        return [dict(s, tower=t) for s in clusters.get((map_name, s_side, t), []) if not is_pro(s, min_support,
                                                                                                min_matches)]

    # 1. this side's pro clusters, highest support first
    own = sorted(((t, s) for t in types for s in pro(side, t)),
                 key=lambda ts: (-ts[1]["support"], ts[1]["order_rank"], ts[0], ts[1]["mean"]))
    for t, s in own:
        sd.offer(_spot_rec(t, (s["x"], s["y"]), "data", geo, map_name, side, base=s) if s["x"] is not None
                 else {**s, "tower": t})
    # 2. the other side's pro clusters without a counterpart here: mirrored
    mir = sorted(((t, s) for t in types for s in pro(other, t)),
                 key=lambda ts: (-ts[1]["support"], ts[1]["order_rank"], ts[0], ts[1]["mean"]))
    for t, s in mir:
        if s["f"] is None:
            continue
        mp = mirror_point(geo, map_name, other, map_name, side, s)
        R = tower_radius(geo, t)
        if mp is not None and any(math.hypot(mp[0] - c["x"], mp[1] - c["y"]) <= R
                                  for c in pro(side, t) if c["x"] is not None):
            continue  # the same spot has data on this side
        sp, ex, sc, mode = _best_near(geo, scorer, map_name, side, t, mp, weak(side, t), sd.standing())
        if ex is not None:
            rec = _spot_rec(t, sp, "simscore", geo, map_name, side, base=ex, sim_score=sc,
                            targeting=mode or ex.get("targeting"))
        else:
            rec = _spot_rec(t, sp, "mirror", geo, map_name, side, base={**s, "mirror_of": [s["x"], s["y"]]},
                            sim_score=sc, targeting=mode if scorer is not None else s.get("targeting"))
        sd.offer(rec)
    # 3. with the scorer: a tower without data on this map takes the best-supported other map's clusters
    if scorer is not None:
        for t in types:
            if any(m == map_name and tt == t for (m, _, tt) in clusters):
                continue
            src = _transfer_source(clusters, t, map_name, min_support, min_matches)
            if src is None:
                continue
            sm, ss, recs = src
            for s in recs:
                mp = mirror_point(geo, sm, ss, map_name, side, s)
                sp, _, sc, mode = _best_near(geo, scorer, map_name, side, t, mp, (), sd.standing())
                sd.offer(_spot_rec(t, sp, f"transfer:{sm}", geo, map_name, side,
                                   base={**s, "transfer_of": [sm, ss, s["x"], s["y"]]}, sim_score=sc, targeting=mode))
    # 4. the base book's spots (book_sim.json where simulated, else book.json)
    btarget = _base_targeting(base, map_name, side)
    base_recs = []
    for t in types:
        for x, y in base_entry.get(t, []):
            xy = (float(x), float(y))
            mode = btarget.get((t, xy))
            rec = _spot_rec(t, xy, "simscore" if mode is not None else "book", geo, map_name, side,
                            targeting=mode or None)
            if sd.offer(rec):
                base_recs.append(rec)
    # per type: pro spots by order_rank / support (scorer ties), then the base spots in base order
    entry: dict[str, list[list[float]]] = {}
    per_type: dict[str, list[dict[str, Any]]] = {}
    for t in types:
        pro_recs = [s for s in sd.spots if s["tower"] == t and not any(s is b for b in base_recs)]
        ordered = _order_type(pro_recs, scorer, sd) + [b for b in base_recs if b["tower"] == t]
        if ordered:
            per_type[t] = ordered
    # the write order must validate (book.validate_book: each spot with all earlier ones standing)
    standing: list[tuple[str, Point]] = []
    picks: list[dict[str, Any]] = []
    out_clusters: dict[str, list[dict[str, Any]]] = {}
    for t, recs in per_type.items():
        for rec in recs:
            if not geo.fits(map_name, side, t, rec["x"], rec["y"], standing):
                sd.dropped.append({**rec, "reason": "fails in write order"})
                continue
            standing.append((t, (rec["x"], rec["y"])))
            k = len(entry.setdefault(t, []))
            entry[t].append([rec["x"], rec["y"]])
            c = {key: v for key, v in rec.items() if key != "tower"}
            c["k"] = k
            out_clusters.setdefault(t, []).append(_clean(c))
            picks.append({"ref": None, "tower": t, "spot": [rec["x"], rec["y"]],
                          "targeting": rec.get("targeting") or "", "side_source": rec["side_source"],
                          "score": rec.get("sim_score")})
    return {"entry": entry, "picks": picks, "clusters": out_clusters, "dropped": [_clean(d) for d in sd.dropped]}


_KEYS = ("k", "tower", "x", "y", "mean", "f", "d", "route", "support", "n", "matches", "rounds", "tiers",
         "targeting", "order_rank", "kept", "side_source", "sim_score", "mirror_of", "transfer_of", "reason")


def _clean(d: Mapping[str, Any]) -> dict[str, Any]:
    return {k: d[k] for k in _KEYS if k in d}


def _transfer_source(clusters: Mapping[tuple[str, str, str], list[dict]], tower: str, map_name: str,
                     min_support: float, min_matches: int) -> tuple[str, str, list[dict]] | None:
    best = None
    for (m, s, t), recs in sorted(clusters.items()):
        if t != tower or m == map_name:
            continue
        pro = [r for r in recs if is_pro(r, min_support, min_matches) and r["f"] is not None]
        tot = sum(float(r["support"]) for r in pro)
        if pro and (best is None or tot > best[0] + 1e-12):
            best = (tot, m, s, sorted(pro, key=lambda r: (r["order_rank"], -r["support"])))
    return None if best is None else (best[1], best[2], best[3])


def build_pro_book(table: Any, base: Mapping[str, Any], geo: Geometry, *, maps: Sequence[str] | None = None,
                   towers: Sequence[str] | None = None, scorer: Scorer | None = None,
                   min_support: float = MIN_SUPPORT, min_matches: int = MIN_MATCHES,
                   group: str | Iterable[str] = GROUP, rank_max: int | None = RANK_MAX,
                   dataset: Mapping[str, Any] | None = None, built: str | None = None) -> dict[str, Any]:
    """The pro book (section 2.4): ``base`` (``book_sim.json``'s content) with every (map, side) of ``maps``
    (default: the maps with pro data) rebuilt from the placements ``table`` (:func:`placement_rows` of the pooled
    ``group`` list, :func:`pro_rows` with ``rank_max``). ``pro.pro_rooms`` = the table's ``pro_rooms`` (a
    ``tables.json`` dict; None for a bare row list or the unfiltered tables)."""
    groups = split_groups(group)
    rows = pro_rows(placement_rows(table, groups), rank_max)
    clusters = clusters_of(geo, rows)
    book = copy.deepcopy(dict(base))
    book["version"] = int(book.get("version", 1) or 1)
    book["fingerprint"] = getattr(geo, "fingerprint", book.get("fingerprint"))
    book["strategy"] = "pro"
    book.setdefault("maps", {})
    sim = book.setdefault("simscore", {"maps": [], "picks": {}})
    sim.setdefault("picks", {})
    todo = list(maps) if maps is not None else sorted({p.map for p in rows})
    prov: dict[str, Any] = {}
    dropped: dict[str, Any] = {}
    candidates: dict[str, Any] = {}
    for m in todo:
        for side in SIDES:
            got = build_side(geo, m, side, clusters, base, towers=towers, scorer=scorer, min_support=min_support,
                             min_matches=min_matches)
            book["maps"].setdefault(m, {})[side] = got["entry"]
            sim["picks"].setdefault(m, {})[side] = got["picks"]
            prov.setdefault(m, {})[side] = got["clusters"]
            if got["dropped"]:
                dropped.setdefault(m, {})[side] = got["dropped"]
    for (m, side, t), recs in clusters.items():
        weak = [_clean({**r, "tower": t}) for r in recs if not is_pro(r, min_support, min_matches)]
        if weak:
            candidates.setdefault(m, {}).setdefault(side, {})[t] = weak
    sim["maps"] = sorted(set(sim.get("maps") or ()) | set(todo))
    ds = dict(dataset or {})
    ds.setdefault("group", ",".join(groups))
    ds["groups"] = list(groups)
    ds["matches"] = len({p.match_id for p in rows})
    ds["rows"] = len(rows)
    rooms = table.get("pro_rooms") if isinstance(table, Mapping) else None
    book["pro"] = {"dataset": ds, "built": built, "min_support": min_support, "min_matches": min_matches,
                   "rank_max": rank_max, "pro_rooms": rooms, "weights": dict(WEIGHTS), "scorer": scorer is not None,
                   "maps": todo,
                   "clusters": prov, "candidates": candidates, "dropped": dropped}
    return book


def manifest_sha256(dataset_dir: str | Path) -> str | None:
    p = Path(dataset_dir) / "manifest.json"
    if not p.is_file():
        return None
    return hashlib.sha256(p.read_bytes()).hexdigest()
