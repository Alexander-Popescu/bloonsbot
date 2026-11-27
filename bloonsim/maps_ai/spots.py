"""Legal placement grids and path-coverage scores per map side.  [MAPS]

For one (map, side) a :class:`SpotField` holds, on a regular grid of integer tower centres (default every 2 px):

* ``legal(tower)``: the mask part of placement (``CMap::CanPlaceTower``) for every centre, per footprint. It is a
  vectorised port of :func:`bloonsim.data.mask.mask_allows` (land-only and water-only footprints; other kinds fall
  back to calling ``mask_allows`` per centre). Tests check it against ``mask_allows``.
* ``components(range)``: coverage of every route by a tower of that range, as six sums over the route samples
  inside the range circle (``dx^2 + dy^2 <= range^2``, the engine's inclusive range test from the bloon centre;
  no line of sight exists): ``L = sum(step)``, ``F = sum(step*f)``, ``K = sum(step*k)``, ``FK = sum(step*f*k)``,
  ``P = sum(step*c)``, ``PK = sum(step*c*k)``, where ``f`` is the sample's fraction along its route (0 = spawn,
  1 = exit), ``k`` the local turning density and ``c = 1 - d/range`` a cone kernel (1 at the tower, 0 at the
  range edge).
* ``score(...)``: per sample ``step * (1 + beta*k) * ((1 - lam)*(1 + e*(1 - 2f)) + lam*c)`` summed over the samples
  in range and over routes with the route's weight. That is linear in the six components, so the cache does not
  depend on the score parameters. With ranges of 110-185 px on a 240x320 side, plain coverage length has a broad
  plateau around the middle of the track; the cone term (``proximity`` = lam) picks the spot inside it that is
  closest to the most track.

Routes: the **sent** route (``BloonSendPath``, what the opponent's sends walk) and the **natural** routes (the
spawn pattern's nodes weighted by how often the pattern uses them, else the first spawn-flagged node, as the
engine does). Earliness is measured per route, so on Park, where the natural route and the sent route are one track
walked in opposite directions, a spot near the natural entrance is "early" for natural bloons and "late" for sends.

Everything is cached as ``.npz`` under ``bloonsim/maps_ai/cache/<fingerprint[:16]>/`` (git-ignored; override with
``BLOONSIM_MAPS_AI_CACHE``), keyed by ``GameData.fingerprint``. Score weights here are AI tuning, not game rules.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Mapping, Sequence

import numpy as np

from bloonsim.constants import LINK_FLAG_TELEPORT, MASK_BLOCK, MASK_WATER, SIDE_HEIGHT, SIDE_WIDTH

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.mask import Footprint, Mask
    from bloonsim.data.maps import MapSideDef, RouteDef

SIDE_W, SIDE_H = int(SIDE_WIDTH), int(SIDE_HEIGHT)
CACHE_ENV = "BLOONSIM_MAPS_AI_CACHE"
CACHE_VERSION = 2
N_COMPONENTS = 6  # L, F, K, FK, P, PK
#: grid of candidate centres (px) and route sampling step (px)
GRID_STEP = 2
SAMPLE_STEP = 2.0
#: turning density: total |heading change| within +-TURN_WINDOW_PX/2 along the route, divided by pi (a U-turn
#: inside the window counts 1)
TURN_WINDOW_PX = 24.0


# =====================================================================================================
# Score parameters (AI tuning)
# =====================================================================================================

@dataclass(frozen=True, slots=True)
class ScoreParams:
    """``sent_share``: weight of the sent route (the natural routes share the rest). ``earliness``: e in
    ``1 + e*(1 - 2f)`` (0 = every sample counts the same; 0.5 = the entrance counts 1.5, the exit 0.5).
    ``bend``: beta in ``1 + beta*k``. ``moab_share``: weight of the MOAB-class range (final range + the MOAB's
    ``HitAddon``, which the engine adds to tower range) in a tower's range profile (used by the layout).
    ``proximity``: lam, the share of the cone-kernel term (0 = plain coverage length). ``weapon_reach``: build range
    profiles from every damage weapon's real reach (:func:`weapon_reach_profile`) instead of ``TargetRange``."""

    sent_share: float = 0.5
    earliness: float = 0.0
    bend: float = 0.5
    moab_share: float = 0.5
    proximity: float = 0.0
    weapon_reach: bool = False


DEFAULT_PARAMS = ScoreParams()


# =====================================================================================================
# Routes
# =====================================================================================================

@dataclass(frozen=True, slots=True)
class RouteSamples:
    nodes: tuple[int, ...]
    sent: bool  # this is the sent route
    natural: float  # share of natural spawns that walk it
    points: np.ndarray  # (n, 2) sample centres
    frac: np.ndarray  # (n,) fraction along the route (0 = spawn)
    turn: np.ndarray  # (n,) turning density
    step: float

    def weight(self, params: ScoreParams) -> float:
        return params.sent_share * float(self.sent) + (1.0 - params.sent_share) * self.natural


def natural_node_shares(msd: "MapSideDef") -> dict[int, float]:
    """Start node -> share of natural bloons (``engine.bloons.natural_spawn_node``: the pattern rotates per spawned
    bloon through its row, rows advance per round; without a pattern the first spawn-flagged node)."""
    pat = msd.spawn_pattern
    if not pat:
        return {int(msd.spawn_nodes[0]) if msd.spawn_nodes else 0: 1.0}
    out: dict[int, float] = {}
    for row in pat:
        for i in row:
            n = int(msd.spawn_nodes[i])
            out[n] = out.get(n, 0.0) + 1.0 / (len(pat) * len(row))
    return out


def sample_route(route: "RouteDef", step: float = SAMPLE_STEP,
                 turn_window: float = TURN_WINDOW_PX) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Samples every ~``step`` px along the walked route (teleport gaps excluded), their route fraction and turning
    density."""
    pts = np.asarray(route.points, dtype=np.float64).reshape(-1, 2)
    cum = np.asarray(route.cum, dtype=np.float64)
    total = float(route.length) if route.length > 0 else 1.0
    teleport_at = set()  # segment indices that are teleport jumps
    for k, ns in enumerate(route.node_start[1:]):
        if route.link_flags[k] & LINK_FLAG_TELEPORT:
            teleport_at.add(ns - 1)
    out_p, out_f, out_h, out_b = [], [], [], []  # out_b[k][i]: heading chain broken after sample i (teleport)
    for j in range(len(pts) - 1):
        a, b = pts[j], pts[j + 1]
        ln = float(np.hypot(*(b - a)))
        if j in teleport_at or ln <= 0:
            if j in teleport_at and out_b:
                out_b[-1][-1] = True
            continue
        n = max(1, int(math.ceil(ln / step)))
        t = (np.arange(n) + 0.5) / n
        out_p.append(a[None, :] + (b - a)[None, :] * t[:, None])
        out_f.append((cum[j] + t * (cum[j + 1] - cum[j])) / total)
        out_h.append(np.full(n, math.atan2(b[1] - a[1], b[0] - a[0])))
        out_b.append(np.zeros(n, dtype=bool))
    if not out_p:
        z = np.zeros(0)
        return np.zeros((0, 2)), z, z
    P = np.concatenate(out_p)
    F = np.concatenate(out_f)
    H = np.concatenate(out_h)
    B = np.concatenate(out_b)[:-1]
    d = np.diff(H)
    d = np.abs((d + np.pi) % (2 * np.pi) - np.pi)
    d[B] = 0.0
    # turning between sample i and i+1 is attributed half to each
    per = np.zeros(len(P))
    per[:-1] += d / 2
    per[1:] += d / 2
    h = max(1, int(round(turn_window / 2 / step)))
    c = np.concatenate([[0.0], np.cumsum(per)])
    idx = np.arange(len(P))
    lo = np.clip(idx - h, 0, len(P))
    hi = np.clip(idx + h + 1, 0, len(P))
    turn = (c[hi] - c[lo]) / math.pi
    return P, F, turn


def route_samples(msd: "MapSideDef", step: float = SAMPLE_STEP) -> tuple[RouteSamples, ...]:
    """The sent route first, then the natural routes (identical node lists merged)."""
    shares = natural_node_shares(msd)
    entries: dict[tuple[int, ...], list] = {}
    sent = msd.sent_route()
    entries[tuple(sent.nodes)] = [sent, True, 0.0]
    for node, share in shares.items():
        r = msd.route_from(node)
        e = entries.setdefault(tuple(r.nodes), [r, False, 0.0])
        e[2] += share
    out = []
    for nodes, (r, is_sent, nat) in entries.items():
        P, F, T = sample_route(r, step)
        out.append(RouteSamples(nodes=nodes, sent=is_sent, natural=float(nat), points=P, frac=F, turn=T, step=step))
    return tuple(out)


# =====================================================================================================
# Vectorised mask legality
# =====================================================================================================

def footprint_key(fp: "Footprint") -> str:
    kind = f"c{fp.radius:g}" if fp.use_radius else f"r{fp.w:g}x{fp.h:g}"
    flags = "".join(c for c, on in (("w", fp.in_water), ("l", fp.on_land), ("p", fp.on_path),
                                    ("a", fp.anywhere)) if on)
    return f"{kind}_{flags}"


def _runs(fp: "Footprint") -> list[tuple[int, int, int]]:
    """Pixel runs (dy, dx_lo, dx_hi) covered for an integer centre away from the edges (same arithmetic as
    ``data.mask._circle_region`` / ``_rect_region``, which is translation invariant for non-negative coordinates)."""
    cx, cy = 120, 160
    runs = []
    if fp.use_radius:
        r = float(fp.radius)
        x0, x1 = int(float(cx) - r), int(r + float(cx))
        y0, y1 = int(float(cy) - r), int(r + float(cy))
        for y in range(y0, y1 + 1):
            xs = [x for x in range(x0, x1 + 1) if (x - cx) ** 2 + (y - cy) ** 2 <= r * r]
            if xs:
                runs.append((y - cy, xs[0] - cx, xs[-1] - cx))
    else:
        x0, x1 = int(cx - fp.w / 2), int(cx + fp.w / 2)
        y0, y1 = int(cy - fp.h / 2), int(cy + fp.h / 2)
        runs = [(y - cy, x0 - cx, x1 - cx) for y in range(y0, y1 + 1)]
    return runs


def _oob(fp: "Footprint", X: np.ndarray, Y: np.ndarray) -> np.ndarray:
    if fp.use_radius:
        r = float(fp.radius)
        return (X + r >= SIDE_W) | (Y + r >= SIDE_H) | (Y - r < 0) | (X - r < 0)
    return (X - fp.w / 2 < 0) | (Y - fp.h / 2 < 0) | (X + fp.w / 2 >= SIDE_W) | (Y + fp.h / 2 >= SIDE_H)


def legal_grid(mask: "Mask", fp: "Footprint", xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """``mask_allows(mask, fp, x, y)`` for every integer centre ``(xs[j], ys[i])`` -> bool (len(ys), len(xs))."""
    from bloonsim.data.mask import mask_allows

    X, Y = np.meshgrid(xs.astype(np.int64), ys.astype(np.int64))
    land_only = fp.on_land and not fp.in_water and not fp.on_path and not (fp.use_radius and fp.anywhere)
    water_only = fp.in_water and not fp.on_land and not fp.on_path and not (fp.use_radius and fp.anywhere)
    if not (land_only or water_only):
        out = np.zeros(X.shape, dtype=bool)
        for i in range(X.shape[0]):
            for j in range(X.shape[1]):
                out[i, j] = mask_allows(mask, fp, float(X[i, j]), float(Y[i, j]))
        return out
    px = mask.px.astype(np.int64)
    if land_only:
        bad = (px & (MASK_WATER | MASK_BLOCK)) != 0
    else:
        bad = ((px & MASK_WATER) == 0) | ((px & MASK_BLOCK) != 0)
    pref = np.zeros((bad.shape[0], bad.shape[1] + 1), dtype=np.int64)
    pref[:, 1:] = np.cumsum(bad, axis=1)
    oob = _oob(fp, X.astype(np.float64), Y.astype(np.float64))
    count = np.zeros(X.shape, dtype=np.int64)
    H, W = bad.shape
    for dy, a, b in _runs(fp):
        yy = np.clip(Y + dy, 0, H - 1)
        lo = np.clip(X + a, 0, W)
        hi = np.clip(X + b + 1, 0, W)
        count += pref[yy, hi] - pref[yy, lo]
    return (~oob) & (count == 0)


# =====================================================================================================
# Tower facts
# =====================================================================================================

def tower_footprint(gd: "GameData", tower: str) -> "Footprint":
    from bloonsim.engine.placement import footprint_of

    return footprint_of(gd, tower)


def tower_range(gd: "GameData", tower: str, seq: Sequence[int] = ()) -> float:
    """Range of the tower after the purchase sequence ``seq`` (0 = path 1, 1 = path 2): the ``TargetRange`` of the
    first weapon that has one (``gd.resolved``). [t8-aircraft] A tower whose weapons fly on an aircraft (Ace, Heli:
    no weapon of its own) has the aircraft's effective range (:func:`aircraft_reach`), never 0; a first weapon that
    hits nothing (the Engineer's sentry spawner, 0.625) yields to the first one that does (:func:`weapons_range`)."""
    r = gd.resolved(tower, tuple(seq))
    rng = weapons_range(r.weapons)
    if rng > 0.0:
        return rng
    ar = aircraft_reach(gd, tower, seq)
    return ar.effective_range if ar is not None else 0.0


#: task types that make a weapon act on bloons (``weapon_reach_profile`` uses the same set)
HIT_TASKS = ("Damage", "StatusEffect", "AreaOfEffect", "ChainTasks")


def weapons_range(weapons: Sequence) -> float:
    """``TargetRange`` of the first weapon that has one and hits bloons (a task in :data:`HIT_TASKS`); none hits
    (Banana Farm, Village): the first ``TargetRange``; no weapon: 0. [t8-aircraft] The hit rule changes only the
    Engineer (0.625 / 20.9 spawner -> nail gun 81.25 / 101.6) and Village 4-x (75 -> 93.75) over all 462 combos."""
    first = None
    for w in weapons:
        if w is None or "TargetRange" not in w.params:
            continue
        if first is None:
            first = float(w.params["TargetRange"])
        if any(t.type in HIT_TASKS for t in w.walk()):
            return float(w.params["TargetRange"])
    return first if first is not None else 0.0


# =====================================================================================================
# Aircraft (Ace, Heli): the plane's pattern around the runway and its weapon reach  [t8-aircraft]
# =====================================================================================================

#: FollowPath pattern resampling step (px along the flight path): the plane flies at constant speed, so samples
#: uniform in path length are uniform in time
AIRCRAFT_PATTERN_STEP = 6.0


@dataclass(frozen=True, slots=True)
class AircraftReach:
    """Where a tower's aircraft flies and how far its aimed weapon reaches.

    ``offsets``: plane positions relative to the tower centre, uniform in time (the engine's
    ``CAircraftManager::GeneratePathPoints`` unit path ``DefaultFlightPath`` scaled by ``AircraftRadius`` around the
    runway, ``engine.aircraft``; a plane that does not fly a path (Heli: FollowPlayer) hovers at its movement
    target, the tower + (0, -15)). ``reach``: ``TargetRange`` of the plane's first aimed damage weapon (the Ace's
    strafe 87.5, the Heli's gun 78.125; the Ace's radial darts fire without a target and are skipped).
    ``effective_range``: the scalar range a disc model uses, max(pattern radius, reach) (Ace 120, Heli 78.125)."""

    offsets: np.ndarray
    reach: float
    pattern_radius: float
    mode: str

    @property
    def effective_range(self) -> float:
        return float(max(self.pattern_radius, self.reach))

    def covered(self, centre: tuple[float, float], points: np.ndarray) -> np.ndarray:
        """Per point: within ``reach`` of the plane at some time of its pattern (the union of the pattern's discs)."""
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
        planes = self.offsets + np.asarray(centre, dtype=np.float64)[None, :]
        out = np.zeros(len(pts), dtype=bool)
        r2 = self.reach * self.reach
        for i in range(0, len(planes), 64):
            d2 = ((pts[:, None, :] - planes[None, i:i + 64, :]) ** 2).sum(axis=2)
            out |= (d2 <= r2).any(axis=1)
        return out


def _aircraft_weapon_reach(weapons: Sequence) -> float:
    aimed, any_r = [], []
    for w in weapons:
        if w is None or "TargetRange" not in w.params or w.params.get("ManuallyFired"):
            continue
        if not any(t.type in ("Damage", "AreaOfEffect", "StatusEffect") for t in w.walk()):
            continue
        rng = float(w.params["TargetRange"])
        any_r.append(rng)
        if not w.params.get("CanFireWithNoTargetsAndRoundInProgress"):
            aimed.append(rng)
    if aimed:
        return aimed[0]
    return min(any_r) if any_r else 0.0


def aircraft_reach(gd: "GameData", tower: str, seq: Sequence[int] = ()) -> "AircraftReach | None":
    """The aircraft geometry of ``tower`` after ``seq`` (None: the tower has no ``AircraftList`` plane)."""
    td = gd.towers.get(tower)
    if td is None or not getattr(td, "aircraft_list", ()):
        return None
    try:
        a = gd.resolved(tower, tuple(seq)).aircraft
    except Exception:  # noqa: BLE001 - an unresolvable combo
        return None
    if a is None:
        return None
    from bloonsim.engine import aircraft as air

    f = a.tower_fields if isinstance(a.tower_fields, Mapping) else {}
    reach = _aircraft_weapon_reach(a.weapons)
    radius = float(f.get("AircraftRadius", 0.0) or 0.0)
    mode = str(f.get("InitialFlightMode", "FollowPath") or "FollowPath")
    paths = air.unit_paths()
    idx = int(f.get("DefaultFlightPath", 0) or 0)
    if mode == "FollowPath" and radius > 0 and 0 <= idx < len(paths):
        p = paths[idx]
        pts = np.asarray(p.pts, dtype=np.float64) * radius
        cum = np.asarray(p.cum, dtype=np.float64) * radius
        n = max(8, int(math.ceil(cum[-1] / AIRCRAFT_PATTERN_STEP)))
        d = (np.arange(n) + 0.5) * (cum[-1] / n)
        offsets = np.stack([np.interp(d, cum, pts[:, 0]), np.interp(d, cum, pts[:, 1])], axis=1)
        pattern_radius = float(np.hypot(pts[:, 0], pts[:, 1]).max())
    else:
        offsets = np.array([[0.0, float(air.MOVE_TARGET_OFFSET_Y)]])
        pattern_radius = 0.0
    if reach <= 0 and pattern_radius <= 0:
        return None
    return AircraftReach(offsets=offsets, reach=float(reach), pattern_radius=pattern_radius, mode=mode)


#: collision radii used for weapon reach: a ceramic for ordinary bloons, the MOAB for MOAB-class; projectile
#: radius when the task has none (the engine takes it from the sprite size; a few px)
REACH_BLOON = "Ceramic"
REACH_MOAB = "MOAB"
DEFAULT_PROJECTILE_RADIUS = 5.0


def _projectile_reach(task_params: Mapping) -> float | None:
    """How far an aimed projectile travels before it stops hitting (None: not a travelling projectile).
    Forward movement: ``CutOffDistance`` (it terminates there unless ``TerminateOnCutOffEnd`` is false), and
    ``Speed * LimitedDuration`` when the projectile has a limited life (Dragon's Breath: 185 * 0.4 = 74 px)."""
    mv = task_params.get("Movement")
    if not isinstance(mv, Mapping) or mv.get("Type") != "Forward":
        return None
    reach = math.inf
    co = float(mv.get("CutOffDistance", 0.0) or 0.0)
    if co > 0 and mv.get("TerminateOnCutOffEnd", True):
        reach = co
    if task_params.get("HasLimitedDuration"):
        reach = min(reach, float(mv.get("Speed", 0.0)) * float(task_params.get("LimitedDuration", 0.0)))
    return None if math.isinf(reach) else reach


def weapon_reach_profile(gd: "GameData", tower: str, seq: Sequence[int] = ()) -> list[tuple[float, float, float]]:
    """(reach vs ordinary bloons, reach vs MOAB-class, weight) per damage weapon of the resolved tower.

    Reach = ``TargetRange`` (+ the MOAB ``HitAddon`` for MOABs: the engine adds it to the targeting range),
    shortened to the projectile's travel + projectile radius + bloon radius for short-lived projectiles. Weight
    is a crude damage-rate proxy: shots per second x pierce (or AoE ``MaxTargets``). Manually fired weapons and
    non-damaging slots (e.g. banana collection) are skipped."""
    r = gd.resolved(tower, tuple(seq))
    moab = gd.bloons.get(REACH_MOAB)
    addon = float(moab.hit_addon) if moab is not None else 0.0
    r_moab = float(getattr(moab, "radius", 0.0) or 0.0) if moab is not None else 0.0
    b = gd.bloons.get(REACH_BLOON)
    r_bloon = float(getattr(b, "radius", 0.0) or 0.0) if b is not None else 0.0
    out = []
    for w in r.weapons:
        if w is None or "TargetRange" not in w.params or w.params.get("ManuallyFired"):
            continue
        tasks = list(w.walk())
        if not any(t.type in ("Damage", "StatusEffect", "AreaOfEffect", "ChainTasks") for t in tasks):
            continue
        rng = float(w.params["TargetRange"])
        interval = float(w.params.get("CooldownTime", 0.0) or 0.0) + float(w.params.get("FireDelayTime", 0.0) or 0.0)
        rate = 1.0 / max(interval, 0.05)
        pierce = 1.0
        reach = None
        for t in tasks:
            if t.type == "Projectile" and reach is None:
                n = float(t.params.get("NumPersists", 1) or 1)
                pierce = max(pierce, 10.0 if n < 0 else n)
                pr = _projectile_reach(t.params)
                if pr is not None:
                    reach = pr + float(t.params.get("Radius", DEFAULT_PROJECTILE_RADIUS) or 0.0)
            elif t.type == "AreaOfEffect":
                pierce = max(pierce, float(t.params.get("MaxTargets", 1) or 1))
            elif t.type == "ChainTasks":
                pierce = max(pierce, float(t.params.get("NumPersists", 1) or 1))
        normal = rng if reach is None else min(rng, reach + r_bloon)
        vs_moab = rng + addon if reach is None else min(rng + addon, reach + r_moab)
        out.append((float(round(normal)), float(round(vs_moab)), rate * pierce))
    return out


def tier_ranges(gd: "GameData", tower: str) -> dict[tuple[int, int], float]:
    """Range per legal upgrade combo (p1, p2) (sequence: path-1 tiers first, then path-2)."""
    combos = sorted(gd.towers[tower].legal_combos) or [(0, 0)]
    out = {}
    for a, b in combos:
        try:
            out[(a, b)] = tower_range(gd, tower, (0,) * a + (1,) * b)
        except Exception:  # an unresolvable combo: skip it
            continue
    return out


# =====================================================================================================
# The field
# =====================================================================================================

def _d2(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Squared distances (len(a), len(b)) between two point arrays (|a|^2 + |b|^2 - 2 a.b, at least 0)."""
    return np.maximum((a * a).sum(axis=1)[:, None] + (b * b).sum(axis=1)[None, :] - 2.0 * (a @ b.T), 0.0)


def cache_dir(gd: "GameData") -> Path:
    base = os.environ.get(CACHE_ENV)
    root = Path(base) if base else Path(__file__).with_name("cache")
    return root / gd.fingerprint[:16]


class SpotField:
    """Placement grid + coverage components for one map side (see the module docstring)."""

    def __init__(self, gd: "GameData", map_name: str, side: str, grid_step: int = GRID_STEP,
                 sample_step: float = SAMPLE_STEP, use_cache: bool = True) -> None:
        self.gd = gd
        self.map_name = map_name
        self.side = side
        self.grid_step = int(grid_step)
        self.msd = gd.map(map_name).sides[side]
        self.xs = np.arange(0, SIDE_W, self.grid_step, dtype=np.float64)
        self.ys = np.arange(0, SIDE_H, self.grid_step, dtype=np.float64)
        gx, gy = np.meshgrid(self.xs, self.ys)
        self.points = np.stack([gx.ravel(), gy.ravel()], axis=1)  # (N, 2), row-major (y outer)
        self.shape = gx.shape
        self.routes = route_samples(self.msd, sample_step)
        self._legal: dict[str, np.ndarray] = {}
        self._cov: dict[float, np.ndarray] = {}  # range -> (n_routes, 4, ny, nx) float32
        self._path_dist: np.ndarray | None = None
        self._dirty = False
        self.use_cache = use_cache
        self._path = cache_dir(gd) / f"{map_name}_{side}_g{self.grid_step}_s{sample_step:g}_v{CACHE_VERSION}.npz"
        if use_cache:
            self._load()

    # ---- cache ----
    def _route_sig(self) -> str:
        h = hashlib.sha256(json.dumps([[list(r.nodes), r.sent, round(r.natural, 6), len(r.points)]
                                       for r in self.routes]).encode())
        return h.hexdigest()[:16]

    def _load(self) -> None:
        try:
            with np.load(self._path, allow_pickle=False) as z:
                if str(z["meta_routes"]) != self._route_sig():
                    return
                for k in z.files:
                    if k.startswith("legal:"):
                        self._legal[k[6:]] = np.unpackbits(z[k])[: self.shape[0] * self.shape[1]].reshape(
                            self.shape).astype(bool)
                    elif k.startswith("cov:"):
                        self._cov[float(k[4:])] = z[k].astype(np.float32)
                    elif k == "path_dist":
                        self._path_dist = z[k].astype(np.float64)
        except (OSError, KeyError, ValueError):
            return

    def save(self) -> None:
        if not (self.use_cache and self._dirty):
            return
        data: dict[str, np.ndarray] = {"meta_routes": np.array(self._route_sig())}
        for k, v in self._legal.items():
            data[f"legal:{k}"] = np.packbits(v.ravel())
        for r, v in self._cov.items():
            data[f"cov:{r:g}"] = v.astype(np.float16)
        if self._path_dist is not None:
            data["path_dist"] = self._path_dist.astype(np.float32)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp.npz")
            np.savez_compressed(tmp, **data)
            os.replace(tmp, self._path)
            self._dirty = False
        except OSError:
            pass

    # ---- legality ----
    def legal_fp(self, fp: "Footprint") -> np.ndarray:
        key = footprint_key(fp)
        v = self._legal.get(key)
        if v is None:
            v = legal_grid(self.msd.mask, fp, self.xs, self.ys)
            self._legal[key] = v
            self._dirty = True
        return v

    def legal(self, tower: str) -> np.ndarray:
        return self.legal_fp(tower_footprint(self.gd, tower))

    # ---- coverage ----
    def components(self, rng: float) -> np.ndarray:
        """(n_routes, 6, ny, nx): L, F, K, FK, P, PK sums of the route samples within ``rng`` of each centre."""
        return self.ensure_ranges((rng,))[float(rng)]

    def ensure_ranges(self, ranges: Iterable[float]) -> dict[float, np.ndarray]:
        need = sorted({float(r) for r in ranges} - set(self._cov))
        if need:
            out = {r: np.zeros((len(self.routes), N_COMPONENTS, len(self.points)), dtype=np.float64) for r in need}
            for ri, rt in enumerate(self.routes):
                if len(rt.points) == 0:
                    continue
                Wt = rt.step * np.stack([np.ones_like(rt.frac), rt.frac, rt.turn, rt.frac * rt.turn], axis=1)
                Wk = rt.step * np.stack([np.ones_like(rt.frac), rt.turn], axis=1)
                for i in range(0, len(self.points), 1024):
                    d2 = _d2(self.points[i:i + 1024], rt.points)
                    d = np.sqrt(d2)
                    for r in need:
                        inr = d2 <= r * r
                        out[r][ri, :4, i:i + 1024] = (inr.astype(np.float64) @ Wt).T
                        cone = np.where(inr, 1.0 - d / r, 0.0)
                        out[r][ri, 4:, i:i + 1024] = (cone @ Wk).T
            for r in need:  # stored as float16 on disk: round here too, so cold and warm caches give equal scores
                self._cov[r] = out[r].reshape(len(self.routes), N_COMPONENTS, *self.shape).astype(
                    np.float16).astype(np.float32)
            self._dirty = True
        return {float(r): self._cov[float(r)] for r in ranges}

    def score_range(self, rng: float, params: ScoreParams = DEFAULT_PARAMS) -> np.ndarray:
        """Weighted coverage of one range (see the module docstring) -> (ny, nx)."""
        comp = self.components(rng).astype(np.float64)
        e, b, lam = params.earliness, params.bend, params.proximity
        s = np.zeros(self.shape)
        for ri, rt in enumerate(self.routes):
            w = rt.weight(params)
            if w == 0:
                continue
            L, F, K, FK, P, PK = comp[ri]
            cov = (L + b * K) + e * ((L - 2 * F) + b * (K - 2 * FK))
            s += w * ((1.0 - lam) * cov + lam * (P + b * PK))
        return s

    def score(self, ranges: Mapping[float, float] | Sequence[float] | float,
              params: ScoreParams = DEFAULT_PARAMS) -> np.ndarray:
        """Coverage score for a range profile: a range, a list (equal weights) or {range: weight}."""
        if isinstance(ranges, (int, float)):
            prof = {float(ranges): 1.0}
        elif isinstance(ranges, Mapping):
            prof = {float(k): float(v) for k, v in ranges.items()}
        else:
            prof = {float(r): 1.0 / len(ranges) for r in ranges}
        tot = sum(prof.values()) or 1.0
        s = np.zeros(self.shape)
        for r, w in prof.items():
            s += (w / tot) * self.score_range(r, params)
        return s

    def path_distance(self) -> np.ndarray:
        """Distance (px) from each centre to the nearest route sample (any route) -> (ny, nx)."""
        if self._path_dist is None:
            pts = [rt.points for rt in self.routes if len(rt.points)]
            if not pts:
                self._path_dist = np.full(self.shape, np.inf)
            else:
                P = np.concatenate(pts)
                out = np.empty(len(self.points))
                for i in range(0, len(self.points), 2048):
                    out[i:i + 2048] = np.sqrt(_d2(self.points[i:i + 2048], P).min(axis=1))
                self._path_dist = out.reshape(self.shape).astype(np.float32).astype(np.float64)  # as on disk
            self._dirty = True
        return self._path_dist

    # ---- helpers ----
    def index_of(self, x: float, y: float) -> tuple[int, int]:
        return int(round(y / self.grid_step)), int(round(x / self.grid_step))

    def point(self, iy: int, ix: int) -> tuple[float, float]:
        return float(self.xs[ix]), float(self.ys[iy])


_FIELDS: dict[tuple[int, str, str, int], SpotField] = {}


def spot_field(gd: "GameData", map_name: str, side: str, grid_step: int = GRID_STEP) -> SpotField:
    """Memoized :class:`SpotField` (one per GameData, map, side, grid)."""
    key = (id(gd), map_name, side, grid_step)
    f = _FIELDS.get(key)
    if f is None or f.gd is not gd:
        f = SpotField(gd, map_name, side, grid_step)
        _FIELDS[key] = f
    return f


def precompute(gd: "GameData", towers: Sequence[str], maps: Sequence[str] | None = None) -> int:
    """Fill the cache for ``towers`` (legal grids + coverage for every tier range) on every side of ``maps``
    (default: all). Returns the number of sides processed."""
    maps = list(maps) if maps is not None else [r[0] for r in gd.map_list]
    ranges = sorted({r for t in towers for r in tier_ranges(gd, t).values() if r > 0})
    n = 0
    for m in maps:
        for side in ("left", "right"):
            f = spot_field(gd, m, side)
            for t in towers:
                f.legal(t)
            f.ensure_ranges(ranges)
            f.path_distance()
            f.save()
            n += 1
    return n


if __name__ == "__main__":  # python -m bloonsim.maps_ai.spots [tower ...]  (default: every player tower)
    import sys

    from bloonsim.data.gamedata import load_game_data

    _gd = load_game_data()
    _towers = sys.argv[1:] or list(_gd.player_towers)
    print(f"cached {precompute(_gd, _towers)} sides in {cache_dir(_gd)}")
