"""Target selection (ES §4, CONFIRMED unless noted).  [WS3]

* Re-targets every tick for every enabled weapon. The target is cleared at round start and when it dies.
* Mode = the weapon's ``SelfTargetMode`` if present, else the tower's ``TargetingMode``.
* Range test (inclusive): ``dx^2 + dy^2 <= (range + HitAddon)^2`` from the bloon centre. HitAddon is MOAB 45,
  BFB/ZOMG 65, else 0. The bloon ``Radius`` is not used. ``range = Mod.TargetRange(TargetRange)``.
* First: minimum ``pathLength - distance`` on the bloon's own path, ties -> higher file RBE. Last: the reverse.
  Close/AnyInRange: smallest d^2, exact tie -> the bloon scanned later. Strong: highest **file** RBE of the
  type, ties -> smaller distToEnd. Any/ManualActive/ManualPassive: global First, no range check. Arc: within
  range, smallest angular offset from the facing, inside half of TargetingArc. None/Submerged: no target.
  Aircraft use the parent's mode with global getters (range 1000).
* Camo: the weapon's ``CanSelfTargetCamo`` overrides; else ``Mod.CanTargetCamo(tower.CanTargetCamo)``.
* Skip popped/removed/inactive bloons. Underground: ``UnknownsConfig.can_target_underground``.
* Spotting (``CanSpotFromOtherTowers``): with no own target, try towers with ``CanSpotForTowers`` (default true,
  false for Banana Farm), nearest first, using their position and range.
* Candidates are scanned through the 24x16 grid (cell lists sorted by the comparator, MOAB-class in an overflow
  list). Equal keys follow the bloon vector order (stable sort at the rebuild). [fix-weapons2] First / Last / Any
  compare live values against the rebuild-time cell order and can end a cell early (:func:`scan_distance_grid`).
* There is no line of sight anywhere.

Implementation notes (WS3):
* The grid is a derived cache in ``ctx.scratch[("grid", side.index)]``. WS2 calls :func:`build_grid` at the end
  of the BLOONS phase; if it has not, the first query of the tick builds it. Rows appended after the build
  (bloons spawned later in the tick) are not in the grid, so they can neither be targeted nor hit until the
  next tick, as in the engine.
* Cell size ``constants.GRID_CELL_PX`` = 21 x 24 (the recorded 512x384 layout). [verify1] Cells are computed on
  world coordinates (side-local + ``constants.FIELD_ORIGIN``): the 256 offset of the right field is not a multiple
  of 21, so this changes which bloons share a cell, hence scan order and pierce-limited collision order.
* Scan order: cells in the order of ``UnknownsConfig.grid_scan_order`` ("x_major": x outer loop, INFERRED from
  ES "x-major"), each cell sorted by the First comparator (distToEnd ascending, then file RBE descending, then
  vector order); bloons with ``Radius > cell`` live in the overflow list, scanned last.
* Angles: radians, heading 0 = up (screen -y), clockwise positive: ``dir(h) = (sin h, -cos h)``. INFERRED from
  the Tack Shooter ``Offsets`` table, whose i-th offset points along ``InitialOffset + i*AngleIncrement``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping

import numpy as np

from bloonsim import constants as C
from bloonsim import core as _core
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState

F32 = np.float32

#: Modes that use the global First getter without a range check (ES §4.2).
GLOBAL_MODES: frozenset[str] = frozenset({"Any", "ManualActive", "ManualPassive"})
#: Modes that never pick a target.
NO_TARGET_MODES: frozenset[str] = frozenset({"None", "Submerged"})


# ----------------------------------------------------------------------------------------------------------
# Static per-type bloon tables (derived from GameData; process-level cache, never in state)
# ----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class BloonStatic:
    names: tuple[str, ...]
    radius: np.ndarray  # float32 per type_idx
    hit_addon: np.ndarray  # float32
    rbe: np.ndarray  # int64 (file RBE)
    immunity: np.ndarray  # int64 damage-immunity mask (constants.DAMAGE_TYPE_FLAGS)
    status_immunity: tuple[frozenset[str], ...]
    is_moab: np.ndarray  # bool
    is_lead: np.ndarray  # bool
    type_flag: np.ndarray  # int64 constants.BLOON_TYPE_FLAGS


_STATIC_CACHE: dict[int, tuple[Any, BloonStatic]] = {}


def bloon_static(gd: "GameData") -> BloonStatic:
    hit = _STATIC_CACHE.get(id(gd))
    if hit is not None and hit[0] is gd:
        return hit[1]
    names = tuple(gd.bloon_order)
    defs = [gd.bloons[n] for n in names]
    imm = []
    for d in defs:
        m = 0
        for t in d.damage_immunity:
            m |= C.DAMAGE_TYPE_FLAGS.get(t, 0)
        imm.append(m)
    st = BloonStatic(
        names=names,
        radius=np.array([d.radius for d in defs], dtype=F32),
        hit_addon=np.array([d.hit_addon for d in defs], dtype=F32),
        rbe=np.array([d.rbe for d in defs], dtype=np.int64),
        immunity=np.array(imm, dtype=np.int64),
        status_immunity=tuple(frozenset(d.status_immunity) for d in defs),
        is_moab=np.array([d.is_moab_class for d in defs], dtype=np.bool_),
        is_lead=np.array([n == "Lead" for n in names], dtype=np.bool_),
        type_flag=np.array([C.BLOON_TYPE_FLAGS.get(n, 0) for n in names], dtype=np.int64),
    )
    _STATIC_CACHE[id(gd)] = (gd, st)
    return st


# ----------------------------------------------------------------------------------------------------------
# Route lengths (distToEnd) and the grid
# ----------------------------------------------------------------------------------------------------------


def route_lengths(side: "SideState", gd: "GameData", ctx: "StepContext") -> np.ndarray:
    """float32 array: route key (start node) -> route length. Cached per tick in ``ctx.scratch``."""
    key = ("route_len", side.index)
    arr = ctx.scratch.get(key)
    if arr is not None:
        return arr
    from bloonsim.engine import paths

    routes = paths.side_routes(gd, side.map_name, side.map_side, ctx.unknowns.link_flag_underground_bit)
    size = (max(routes) + 1) if routes else 1
    arr = np.zeros(size, dtype=F32)
    for k in sorted(routes):
        arr[k] = F32(routes[k].length)
    ctx.scratch[key] = arr
    return arr


def dist_to_end(side: "SideState", gd: "GameData", ctx: "StepContext", rows: np.ndarray) -> np.ndarray:
    """``pathLength - distance`` (float32) of each row, on the bloon's own route."""
    b = side.bloons
    lens = route_lengths(side, gd, ctx)
    r = b.route[rows]
    r = np.clip(r, 0, len(lens) - 1)
    return (lens[r] - b.distance[rows]).astype(F32)


@dataclass
class Grid:
    n: int  # rows that existed at build time
    rows: np.ndarray  # rows in scan order
    keys: np.ndarray  # cell key of each entry (sorted ascending); overflow entries carry OVERFLOW_KEY
    x_major: bool


def _cell_key(cx: Any, cy: Any, x_major: bool) -> Any:
    return cx * C.GRID_ROWS + cy if x_major else cy * C.GRID_COLS + cx


OVERFLOW_KEY = C.GRID_COLS * C.GRID_ROWS


def field_origin(side: "SideState") -> tuple[float, float]:
    """[verify1] World origin of the side's field (``constants.FIELD_ORIGIN``): the grid cells are taken on world
    coordinates (CBloonManager::RebuildGrid divides the world position by the cell size)."""
    return C.FIELD_ORIGIN.get(getattr(side, "map_side", ""), (0.0, 0.0))


def _cells(x: np.ndarray, y: np.ndarray, ox: float = 0.0, oy: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    cw, ch = C.GRID_CELL_PX
    wx = (np.asarray(x, dtype=F32) + F32(ox)).astype(F32)
    wy = (np.asarray(y, dtype=F32) + F32(oy)).astype(F32)
    cx = np.clip(np.floor(wx / F32(cw)).astype(np.int64), 0, C.GRID_COLS - 1)
    cy = np.clip(np.floor(wy / F32(ch)).astype(np.int64), 0, C.GRID_ROWS - 1)
    return cx, cy


def build_grid(side: "SideState", gd: "GameData", ctx: "StepContext") -> Any:
    """Rebuild the spatial grid at the end of the BLOONS phase (stored in ``ctx.scratch``; never in state)."""
    b = side.bloons
    n = int(b.n)
    x_major = ctx.unknowns.grid_scan_order != "y_major"
    if n == 0:
        g = Grid(0, np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), x_major)
        ctx.scratch[("grid", side.index)] = g
        return g
    st = bloon_static(gd)
    ox, oy = field_origin(side)
    if _core.use_cpp(ctx):  # [perf] C++ port (ccore.cpp build_grid), same arrays bit for bit
        cw, ch = C.GRID_CELL_PX
        g_rows, g_keys = _core.lib.build_grid(b, n, st.radius, st.rbe, route_lengths(side, gd, ctx), cw, ch,
                                              C.GRID_COLS, C.GRID_ROWS, x_major, ox, oy)
        g = Grid(n, g_rows, g_keys, x_major)
        ctx.scratch[("grid", side.index)] = g
        return g
    rows = np.arange(n, dtype=np.int64)
    tidx = b.type_idx[:n]
    cx, cy = _cells(b.x[:n], b.y[:n], ox, oy)
    keys = _cell_key(cx, cy, x_major).astype(np.int64)
    # [RE-BLOONS] CONFIRMED CBloonManager::RebuildGrid @0x10010c1f0: cell = (float(int(screenW / 24)),
    # float(int(screenH / 16))) from CGlobalVariables+0/+4; overflow when GetRadius() > min(cellW, cellH)
    # (@0x10010c358-0x10010c37f); else cell = clamp(floor(x / cellW), 0, 23) x clamp(floor(y / cellH), 0, 15).
    overflow = st.radius[tidx] > F32(min(C.GRID_CELL_PX))
    keys = np.where(overflow, OVERFLOW_KEY, keys)
    d2e = dist_to_end(side, gd, ctx, rows)
    rbe = st.rbe[tidx]
    order = np.lexsort((rows, -rbe, d2e, keys))
    g = Grid(n, rows[order], keys[order], x_major)
    ctx.scratch[("grid", side.index)] = g
    return g


def get_grid(side: "SideState", gd: "GameData", ctx: "StepContext") -> Grid:
    g = ctx.scratch.get(("grid", side.index))
    if g is None:
        g = build_grid(side, gd, ctx)
    return g


def _eligible(side: "SideState", rows: np.ndarray, camo_ok: bool, underground_ok: bool) -> np.ndarray:
    b = side.bloons
    m = b.alive[rows] & ~b.popped[rows]
    if not camo_ok:
        m &= ~b.camo[rows]
    if not underground_ok:
        m &= ~b.underground[rows]
    if b.engine_flags:  # [WS4b] locked (+0x2f8) / inactive (+0x2f9 clear) bloons are skipped (ES §4.3, §5.8)
        from bloonsim.engine.status import untouchable_mask

        m &= ~untouchable_mask(side, rows)
    return m


def rows_in_range(side: "SideState", gd: "GameData", ctx: "StepContext", x: float, y: float, r: float, *,
                  camo_ok: bool, underground_ok: bool = False) -> np.ndarray:
    """Eligible bloon rows with ``d^2 <= (r + HitAddon)^2``, in grid scan order. ``r = inf`` = no range check."""
    g = get_grid(side, gd, ctx)
    rows = g.rows
    if rows.size == 0:
        return rows
    if _core.use_cpp(ctx):  # [perf] ccore.cpp target_scan (mode "rows"), same rows in the same order
        st = bloon_static(gd)
        return _core.lib.target_scan(side.bloons, rows, st.hit_addon, st.rbe, route_lengths(side, gd, ctx),
                                     float(x), float(y), float(r), bool(camo_ok), bool(underground_ok),
                                     side.bloons.engine_flags, None, None, _SCAN_ROWS)
    rows = rows[_eligible(side, rows, camo_ok, underground_ok)]
    if rows.size == 0 or math.isinf(r):
        return rows
    b = side.bloons
    st = bloon_static(gd)
    dx = b.x[rows] - F32(x)
    dy = b.y[rows] - F32(y)
    d2 = dx * dx + dy * dy
    rr = F32(r) + st.hit_addon[b.type_idx[rows]]
    return rows[d2 <= rr * rr]


def collision_candidates(side: "SideState", gd: "GameData", ctx: "StepContext", x: float, y: float,
                         radius: float | None = None) -> np.ndarray:
    """Rows in the cells around ``(x, y)``, in scan order, then the overflow list (ES §5.3: the sweep scans only
    the cells around the *current* position).

    [VERIFY] With ``radius`` (the projectile's): CONFIRMED ``CBloonManager::HandleCollision(CProjectile*)``
    @0x10010c5c9-0x10010c77e scans columns ``clamp(floor((x - r)/cw) - 1, 0, 23) .. clamp(floor((x + r)/cw) + 1, 0, 23)``
    and rows likewise (0..15), x outer. Without it: ``UnknownsConfig.collision_cell_reach`` around the cell of (x, y)."""
    g = get_grid(side, gd, ctx)
    if g.rows.size == 0:
        return g.rows
    parts = []
    ox, oy = field_origin(side)
    if radius is not None:
        cw, ch = C.GRID_CELL_PX
        r = F32(radius)
        fx, fy = F32(F32(x) + F32(ox)), F32(F32(y) + F32(oy))  # [verify1] world position
        x0 = int(min(max(math.floor(F32(fx - r) / F32(cw)) - 1, 0), C.GRID_COLS - 1))
        x1 = int(min(max(math.floor(F32(fx + r) / F32(cw)) + 1, 0), C.GRID_COLS - 1))
        y0 = int(min(max(math.floor(F32(fy - r) / F32(ch)) - 1, 0), C.GRID_ROWS - 1))
        y1 = int(min(max(math.floor(F32(fy + r) / F32(ch)) + 1, 0), C.GRID_ROWS - 1))
        xs, ys = range(x0, x1 + 1), range(y0, y1 + 1)
    else:
        reach = int(ctx.unknowns.collision_cell_reach)
        cx0, cy0 = _cells(np.array([x], dtype=F32), np.array([y], dtype=F32), ox, oy)
        cx0, cy0 = int(cx0[0]), int(cy0[0])
        xs = range(max(0, cx0 - reach), min(C.GRID_COLS - 1, cx0 + reach) + 1)
        ys = range(max(0, cy0 - reach), min(C.GRID_ROWS - 1, cy0 + reach) + 1)
    if g.x_major:
        for cx in xs:
            lo = np.searchsorted(g.keys, _cell_key(cx, ys.start, True), "left")
            hi = np.searchsorted(g.keys, _cell_key(cx, ys.stop - 1, True), "right")
            if hi > lo:
                parts.append(g.rows[lo:hi])
    else:
        for cy in ys:
            lo = np.searchsorted(g.keys, _cell_key(xs.start, cy, False), "left")
            hi = np.searchsorted(g.keys, _cell_key(xs.stop - 1, cy, False), "right")
            if hi > lo:
                parts.append(g.rows[lo:hi])
    lo = np.searchsorted(g.keys, OVERFLOW_KEY, "left")
    if lo < g.rows.size:
        parts.append(g.rows[lo:])
    if not parts:
        return np.zeros(0, dtype=np.int64)
    return np.concatenate(parts)


# ----------------------------------------------------------------------------------------------------------
# Filters and target modes
# ----------------------------------------------------------------------------------------------------------


def bloon_has_status(side: "SideState", row: int, status: str) -> bool:
    """Status membership incl. the mirrored Camo/Regen columns."""
    b = side.bloons
    if status == "Camo" and bool(b.camo[row]):
        return True
    if status == "Regen" and bool(b.regrow[row]):
        return True
    bit = C.STATUS_FLAGS.get(status)
    if bit is None:
        return False
    sts = b.statuses.get(int(b.id[row]))
    return bool(sts) and bit in sts


def filter_accepts(side: "SideState", gd: "GameData", row: int, targeting_filter: Mapping[str, Any] | None) -> bool:
    """``TargetingFilter {Include/Exclude: {BloonType, StatusEffect}}`` for one bloon row."""
    if not targeting_filter:
        return True
    st = bloon_static(gd)
    name = st.names[int(side.bloons.type_idx[row])]
    inc = targeting_filter.get("Include") or {}
    exc = targeting_filter.get("Exclude") or {}
    if "BloonType" in inc and name not in inc["BloonType"]:
        return False
    if "StatusEffect" in inc and not any(bloon_has_status(side, row, s) for s in inc["StatusEffect"]):
        return False
    if "BloonType" in exc and name in exc["BloonType"]:
        return False
    if "StatusEffect" in exc and any(bloon_has_status(side, row, s) for s in exc["StatusEffect"]):
        return False
    return True


_TYPE_MASKS: dict[tuple[int, tuple[str, ...]], tuple[Any, np.ndarray]] = {}


def type_mask(gd: "GameData", types: tuple[str, ...]) -> np.ndarray:
    """Bool mask per ``type_idx``: the bloon type is in ``types`` (unknown names match nothing). Cached."""
    key = (id(gd), types)
    hit = _TYPE_MASKS.get(key)
    if hit is not None and hit[0] is gd:
        return hit[1]
    m = np.array([n in types for n in bloon_static(gd).names], dtype=np.bool_)
    _TYPE_MASKS[key] = (gd, m)
    return m


def apply_filter(side: "SideState", gd: "GameData", rows: np.ndarray,
                 targeting_filter: Mapping[str, Any] | None) -> np.ndarray:
    """A weapon's ``TargetingFilter``, plus the analysis hook ``SideState.target_exclude_types`` (empty in a real
    match: those types are never chosen as a target on this field)."""
    excl = side.target_exclude_types
    if excl and rows.size:
        rows = rows[~type_mask(gd, excl)[side.bloons.type_idx[rows]]]
    if not targeting_filter or rows.size == 0:
        return rows
    keep = [filter_accepts(side, gd, int(r), targeting_filter) for r in rows]
    return rows[np.array(keep, dtype=np.bool_)]


def heading_to(x0: float, y0: float, x1: float, y1: float) -> float:
    """Heading (radians, 0 = up, clockwise) from (x0, y0) towards (x1, y1)."""
    return math.atan2(x1 - x0, -(y1 - y0))


def direction(h: float) -> tuple[float, float]:
    return math.sin(h), -math.cos(h)


def find_target(side: "SideState", gd: "GameData", ctx: "StepContext", rows: np.ndarray, mode: str,
                origin: tuple[float, float], facing: float = 0.0, arc: float = 0.0) -> int | None:
    """Return one bloon id (or None) for ``mode``. ``rows`` are eligible rows in scan order (already range-tested,
    or unbounded for the global modes)."""
    if rows.size == 0 or mode in NO_TARGET_MODES:
        return None
    b = side.bloons
    st = bloon_static(gd)
    if mode in ("First", "Last") or mode in GLOBAL_MODES:
        d2e = dist_to_end(side, gd, ctx, rows)
        rbe = st.rbe[b.type_idx[rows]]
        if mode == "Last":
            # the reverse of First (INFERRED: the comparator with swapped arguments): most distToEnd, ties -> lower RBE
            best = np.lexsort((np.arange(rows.size), rbe, -d2e))[0]
        else:
            best = np.lexsort((np.arange(rows.size), -rbe, d2e))[0]
        return int(b.id[rows[best]])
    if mode in ("Close", "AnyInRange"):
        dx = b.x[rows] - F32(origin[0])
        dy = b.y[rows] - F32(origin[1])
        d2 = dx * dx + dy * dy
        m = d2.min()
        idx = np.flatnonzero(d2 == m)[-1]  # exact tie -> the bloon scanned later (<=)
        return int(b.id[rows[idx]])
    if mode == "Strong":
        d2e = dist_to_end(side, gd, ctx, rows)
        rbe = st.rbe[b.type_idx[rows]]
        best = np.lexsort((np.arange(rows.size), d2e, -rbe))[0]
        return int(b.id[rows[best]])
    if mode == "Arc":
        # CBaseTower::FindTarget @0x1002b338c (mode 256), float32 throughout: best = Mod.WeaponTargetingArc(weapon
        # +0xd8 * 2) * 0.5 with +0xd8 = f32(TargetingArc) * 0.5 (CWeaponFactory::Create; no 6.24 modifier sets
        # WeaponTargetingArc), facing v = DegToRad(rot - 90) (= heading - pi/2); per bloon in scan order: a =
        # f32(atan2(f32(by - y), f32(bx - x))), + 2pi when < 0, d = a - v wrapped into [-pi, pi] by fmodf; the bloon
        # wins when best > |d| (the first of equal ones)
        pi_f, tau_f = f32(math.pi), f32(2.0 * math.pi)
        v = f32(facing - math.pi / 2.0)
        best_d = f32(f32(arc) * 0.5)
        ox, oy = f32(origin[0]), f32(origin[1])
        pick = None
        for k, r in enumerate(rows):
            a = f32(math.atan2(f32(float(b.y[r]) - oy), f32(float(b.x[r]) - ox)))
            if a < 0.0:
                a = f32(a + tau_f)
            d = f32(a - v)
            if d > pi_f:
                d = f32(f32(math.fmod(f32(d + pi_f), tau_f)) - pi_f)
            elif d < -pi_f:
                d = f32(f32(math.fmod(f32(d - pi_f), tau_f)) + pi_f)
            if best_d > abs(d):
                best_d = abs(d)
                pick = k
        return None if pick is None else int(b.id[rows[pick]])
    ctx.report_unimplemented(f"target_mode:{mode}")
    return None


def select_target(side: "SideState", gd: "GameData", ctx: "StepContext", x: float, y: float, r: float, *,
                  camo_ok: bool, underground_ok: bool, targeting_filter: Mapping[str, Any] | None, mode: str,
                  origin: tuple[float, float], facing: float = 0.0, arc: float = 0.0) -> int | None:
    """``rows_in_range`` + ``apply_filter`` + ``find_target`` in one call (a weapon's FindTarget).

    [perf] With the C++ core the whole scan runs in ``ccore.cpp target_scan`` for the modes First/Last/Close/
    AnyInRange/Strong/Any/Manual*, filters included; Arc and unknown modes scan in C++ and pick in Python. A field
    with ``target_exclude_types`` set (analysis hook) always takes the Python path (``core.use_cpp_targeting``).

    [fix-weapons2] First / Last / Any / Manual* pick through the grid scan of :func:`scan_distance_grid` (live
    comparator over rebuild-time cell order), not the global minimum of :func:`find_target`."""
    if _core.use_cpp_targeting(ctx, side):
        if mode in NO_TARGET_MODES:
            return None
        g = get_grid(side, gd, ctx)
        if g.rows.size == 0:
            return None
        code = _MODE_CODES.get(mode)
        cf = compile_filter(gd, targeting_filter)
        if code is not None and cf is not _UNSUPPORTED and origin[0] == x and origin[1] == y:
            st = bloon_static(gd)
            b = side.bloons
            gkeys, win = None, None
            if code in (0, 1):  # [fix-weapons2] First / Last / global: the grid scan of scan_distance_grid
                gkeys = g.keys
                if not (mode in GLOBAL_MODES or (mode == "First" and math.isinf(r))):
                    win = grid_window(side, x, y, r)
            elif code == 3:  # Strong: the windowed strength scan of scan_strength_window
                gkeys, win = g.keys, grid_window(side, x, y, r)
            return _core.lib.target_scan(b, g.rows, st.hit_addon, st.rbe, route_lengths(side, gd, ctx), float(x),
                                         float(y), float(r), bool(camo_ok), bool(underground_ok), b.engine_flags,
                                         b.statuses, cf, code, gkeys, win, bool(g.x_major), C.GRID_COLS, C.GRID_ROWS)
    rows = rows_in_range(side, gd, ctx, x, y, r, camo_ok=camo_ok, underground_ok=underground_ok)
    rows = apply_filter(side, gd, rows, targeting_filter)
    if (mode in ("First", "Last") or mode in GLOBAL_MODES) and origin[0] == x and origin[1] == y:
        if rows.size == 0:
            return None
        g = get_grid(side, gd, ctx)
        ok = np.zeros(g.n, dtype=np.bool_)
        ok[rows] = True
        glob = mode in GLOBAL_MODES or (mode == "First" and math.isinf(r))
        row = scan_distance_grid(side, gd, ctx, g, ok, "Last" if mode == "Last" else "First",
                                 None if glob else grid_window(side, x, y, r))
        return None if row is None else int(side.bloons.id[row])
    if mode == "Strong":
        if rows.size == 0:
            return None
        g = get_grid(side, gd, ctx)
        ok = np.zeros(g.n, dtype=np.bool_)
        ok[rows] = True
        row = scan_strength_window(side, gd, ctx, g, ok, grid_window(side, x, y, r))
        return None if row is None else int(side.bloons.id[row])
    return find_target(side, gd, ctx, rows, mode, origin, facing, arc)


def grid_window(side: "SideState", x: float, y: float, r: float) -> tuple[int, int, int, int]:
    """[fix-weapons2] CONFIRMED cells scanned by ``CBloonManager::GetFirstBloon(pos, r)`` @0x10010781c (and
    ``GetLastBloon`` @0x100107be2): ``clamp(floorf((pos - r) / cell) - 1, 0, 23|15) .. clamp(floorf((pos + r) / cell)
    + 1, ...)`` in float32 (constants -1.0 @0x100b0da80, +1.0 @0x100b0dfb0), on the world position."""
    cw, ch = C.GRID_CELL_PX
    ox, oy = field_origin(side)
    fx, fy, fr = F32(F32(x) + F32(ox)), F32(F32(y) + F32(oy)), F32(r)

    def edge(p: Any, sign: float, cell: float, hi: int) -> int:
        with np.errstate(over="ignore", invalid="ignore"):
            q = F32(F32(p + F32(sign) * fr) / F32(cell))
            v = float(F32(np.floor(q) + F32(sign)))
        if v != v:
            return 0
        return int(min(max(v, 0.0), float(hi)))

    return (edge(fx, -1.0, cw, C.GRID_COLS - 1), edge(fx, 1.0, cw, C.GRID_COLS - 1),
            edge(fy, -1.0, ch, C.GRID_ROWS - 1), edge(fy, 1.0, ch, C.GRID_ROWS - 1))


def scan_distance_grid(side: "SideState", gd: "GameData", ctx: "StepContext", g: Grid, ok: np.ndarray, mode: str,
                       window: tuple[int, int, int, int] | None) -> int | None:
    """[fix-weapons2] CONFIRMED scan of the by-distance grid by ``CBloonManager::GetFirstBloon(pos, r)`` @0x10010781c,
    ``GetFirstBloon()`` @0x10010837a (``window`` None: every cell) and ``GetLastBloon(pos, r)`` @0x100107be2 (mode
    "Last"). ``ok``: per row, the eligibility tests (flags +0x2fc/+0x2f8/+0x2f9, range, CTargetingFilter incl. camo and
    underground). Returns a row or None.

    The cell lists are sorted by ``BloonCompare_DistanceThenStrength`` @0x100109397 when the grid is rebuilt
    (``CBloonManager::RebuildGrid`` @0x10010c1f0, stable list sort 0x10010c538), but the getters compare **live**
    values: per cell (x outer, y inner), walking the list (backwards for Last), a node that does not beat the best so
    far (Last: that beats it) ends the cell (0x100107a45 / 0x100107e17; ``GetFirstBloon()`` only skips the node,
    0x1001083de), **before** the popped / range / filter tests; the first node passing them becomes the best and the
    scan moves to the next cell. Then the overflow list: a node not beating the best is skipped, the first one passing
    the tests is returned at once (0x100107bca, 0x100107fa7, 0x10010849e). So a bloon whose distance changed after the
    rebuild (MoveToPath / Distraction, popped in the same tick) can hide the rest of its cell. Real trace
    btdb_20261017_170603_park slot 0 tick 22265: Green 15701 (sorted first in its cell at the rebuild) is sent back to
    185.6 and popped by the Ninja's Distraction; the Boomerang 1095 and Ninja 1081 (First) keep the Blue 15700 (229.61,
    the cell above) instead of the Yellow 15702 (231.04) behind the Green in its cell.

    INFERRED: a row already removed (``alive`` false) is not in the list (boost auto-unlink on delete)."""
    b = side.bloons
    n = g.n
    if g.rows.size == 0:
        return None
    d2e = dist_to_end(side, gd, ctx, np.arange(n, dtype=np.int64)).tolist()
    rbe = bloon_static(gd).rbe[b.type_idx[:n]].tolist()
    alive = b.alive[:n].tolist()
    okl = ok.tolist()
    last = mode == "Last"

    def beats(a: int, c: int) -> bool:  # BloonCompare_DistanceThenStrength(a, c)
        if d2e[a] == d2e[c]:
            return rbe[a] > rbe[c]
        return d2e[c] > d2e[a]

    keys = g.keys
    n_cells = int(np.searchsorted(keys, OVERFLOW_KEY, "left"))
    rows = g.rows.tolist()
    starts = [0] + (np.flatnonzero(np.diff(keys[:n_cells])) + 1).tolist() if n_cells else []
    best = None
    for si, lo in enumerate(starts):
        hi = starts[si + 1] if si + 1 < len(starts) else n_cells
        if window is not None:
            k = int(keys[lo])
            cx, cy = (k // C.GRID_ROWS, k % C.GRID_ROWS) if g.x_major else (k % C.GRID_COLS, k // C.GRID_COLS)
            if not (window[0] <= cx <= window[1] and window[2] <= cy <= window[3]):
                continue
        seq = rows[lo:hi]
        for j in (reversed(seq) if last else seq):
            if not alive[j]:
                continue
            if best is not None and beats(j, best) == last:
                if window is None:
                    continue
                break
            if okl[j]:
                best = j
                break
    ov = rows[n_cells:]
    for j in (reversed(ov) if last else ov):
        if not alive[j]:
            continue
        if best is not None and beats(j, best) == last:
            continue
        if okl[j]:
            return j
    return best


def scan_strength_grid(side: "SideState", gd: "GameData", ctx: "StepContext", g: Grid,
                       ok: np.ndarray) -> int | None:
    """[fix-air] CONFIRMED ``CBloonManager::GetStrongestBloon()`` @0x100109400 (no range: Heli Pursuit, the
    aircraft parent mode Strong). It walks the *strength* hooks of the grid (+0x1888 cells, +0x3098 overflow; each
    list stable-sorted by ``BloonCompare_StrengthThenDistance`` @0x100109525 at the rebuild: higher RBE, ties ->
    smaller distToEnd, then list order) but ranks with ``BloonCompare_DistanceThenStrength`` @0x100109397 (smaller
    live distToEnd, ties -> higher RBE):

    * the overflow list first: its first node passing the tests (+0x2fc popped, +0x2f8 locked, +0x2f9 active, the
      manager's CTargetingFilter) is the starting best (0x100109423-0x100109464);
    * then every cell, x outer (24), y inner (16) (0x10010946f-0x10010950d): walking the list in strength order, a
      node that does not beat the best is skipped (0x1001094b5), the first one that beats it and passes the tests
      becomes the best and the scan moves to the next cell (0x1001094e4).

    So within a cell the strongest bloon that is ahead of the best wins, not the one furthest along. Real trace
    btdb_20261017_213437 tick 3771: the Heli's pursued White is popped; the new target is the Pink 123 (228.41), not
    the Yellow 141 (230.51) in the same cell; 3772: the White 102 (204.34) over the Pink 144 (204.38) and the Red 145
    (209.66) of its cell. ``ok``: per row, the tests. The strength order is the cell's First order (rebuild-time
    distToEnd, :func:`build_grid`) stable-sorted by RBE. Returns a row or None."""
    b = side.bloons
    n = g.n
    if g.rows.size == 0:
        return None
    d2e = dist_to_end(side, gd, ctx, np.arange(n, dtype=np.int64)).tolist()
    rbe = bloon_static(gd).rbe[b.type_idx[:n]].tolist()
    alive = b.alive[:n].tolist()
    okl = ok.tolist()

    def beats(a: int, c: int) -> bool:  # BloonCompare_DistanceThenStrength(a, c)
        if d2e[a] == d2e[c]:
            return rbe[a] > rbe[c]
        return d2e[c] > d2e[a]

    def strength(seq: list[int]) -> list[int]:
        return sorted(seq, key=lambda j: -rbe[j])  # stable: First order within equal RBE

    keys = g.keys
    n_cells = int(np.searchsorted(keys, OVERFLOW_KEY, "left"))
    rows = g.rows.tolist()
    best = None
    for j in strength(rows[n_cells:]):
        if alive[j] and okl[j]:
            best = j
            break
    starts = [0] + (np.flatnonzero(np.diff(keys[:n_cells])) + 1).tolist() if n_cells else []
    for si, lo in enumerate(starts):
        hi = starts[si + 1] if si + 1 < len(starts) else n_cells
        for j in strength(rows[lo:hi]):
            if not alive[j]:
                continue
            if best is not None and not beats(j, best):
                continue
            if okl[j]:
                best = j
                break
    return best


def scan_strength_window(side: "SideState", gd: "GameData", ctx: "StepContext", g: Grid, ok: np.ndarray,
                         window: tuple[int, int, int, int]) -> int | None:
    """``CBloonManager::GetStrongestBloon(pos, r)`` @0x100107fbe (the Strong target mode of a weapon): the strength
    lists (+0x1888 cells, +0x3098 overflow; each sorted at the rebuild by RBE, :func:`scan_strength_grid`):

    * the overflow list first: its first node passing the tests (+0x2fc / +0x2f8 / +0x2f9, ``(HitAddon + r)^2 >=
      d^2``, the manager's CTargetingFilter) is the starting best, no compare (0x100108180-0x10010820a);
    * then the window of :func:`grid_window`, x outer, y inner: per cell, walking the list, a node that beats the best
      by the live ``BloonCompare_StrengthThenDistance`` @0x100109525 (higher RBE; equal RBE -> smaller distToEnd) and
      passes the tests becomes the best and ends the cell; other nodes are skipped (0x100108280-0x100108340).

    ``ok``: per row, the tests. Returns a row or None."""
    b = side.bloons
    n = g.n
    if g.rows.size == 0:
        return None
    d2e = dist_to_end(side, gd, ctx, np.arange(n, dtype=np.int64)).tolist()
    rbe = bloon_static(gd).rbe[b.type_idx[:n]].tolist()
    alive = b.alive[:n].tolist()
    okl = ok.tolist()

    def beats(a: int, c: int) -> bool:  # BloonCompare_StrengthThenDistance(a, c)
        if rbe[a] == rbe[c]:
            return d2e[c] > d2e[a]
        return rbe[a] > rbe[c]

    def strength(seq: list[int]) -> list[int]:
        return sorted(seq, key=lambda j: -rbe[j])  # stable: First order within equal RBE

    keys = g.keys
    rows = g.rows.tolist()
    n_cells = int(np.searchsorted(keys, OVERFLOW_KEY, "left"))
    best = None
    for j in strength(rows[n_cells:]):
        if alive[j] and okl[j]:
            best = j
            break
    for cx in range(window[0], window[1] + 1):
        for cy in range(window[2], window[3] + 1):
            k = int(_cell_key(cx, cy, g.x_major))
            lo, hi = int(np.searchsorted(keys, k, "left")), int(np.searchsorted(keys, k, "right"))
            for j in strength(rows[lo:hi]):
                if alive[j] and (best is None or beats(j, best)) and okl[j]:
                    best = j
                    break
    return best


_ROW_OF = _core.lib.row_of if _core.PURE_FAST else None

#: ccore.cpp target_scan modes
_MODE_CODES: dict[str, int] = {"First": 0, "Last": 1, "Close": 2, "AnyInRange": 2, "Strong": 3,
                               **{m: 0 for m in GLOBAL_MODES}}
_SCAN_ROWS = 4
_UNSUPPORTED = object()
_FILTERS: dict[int, tuple[Any, Any, Any]] = {}


def compile_filter(gd: "GameData", targeting_filter: Mapping[str, Any] | None) -> Any:
    """[perf] ``TargetingFilter`` as ccore.cpp ``target_scan`` takes it: ``None`` (no filter) or
    ``(inc_types, inc_status, exc_types, exc_status)`` with ``*_types`` a bool mask per type_idx (``None`` = key
    absent) and ``*_status`` ``(camo, regen, status bits)`` (the semantics of :func:`filter_accepts` /
    :func:`bloon_has_status`). Returns ``_UNSUPPORTED`` for shapes the C++ side does not model."""
    if not targeting_filter:
        return None
    key = id(targeting_filter)
    hit = _FILTERS.get(key)
    if hit is not None and hit[0] is targeting_filter and hit[1] is gd:
        return hit[2]
    out: Any
    try:
        inc = targeting_filter.get("Include") or {}
        exc = targeting_filter.get("Exclude") or {}
        st = bloon_static(gd)

        def types(d: Any) -> Any:
            if "BloonType" not in d:
                return None
            v = d["BloonType"]
            if not isinstance(v, (list, tuple)):
                raise TypeError
            return np.array([n in v for n in st.names], dtype=np.bool_)

        def stats(d: Any) -> Any:
            if "StatusEffect" not in d:
                return None
            v = d["StatusEffect"]
            if not isinstance(v, (list, tuple)) or not all(isinstance(s, str) for s in v):
                raise TypeError
            bits = 0
            for s in v:
                bits |= C.STATUS_FLAGS.get(s, 0)
            return ("Camo" in v, "Regen" in v, bits)

        if not isinstance(inc, Mapping) or not isinstance(exc, Mapping):
            raise TypeError
        out = (types(inc), stats(inc), types(exc), stats(exc))
    except (TypeError, AttributeError):
        out = _UNSUPPORTED
    _FILTERS[key] = (targeting_filter, gd, out)
    return out


def row_of(side: "SideState", bloon_id: int | None) -> int | None:
    """Row of a live bloon id (ids are ascending in vector order), or None."""
    if bloon_id is None:
        return None
    b = side.bloons
    if _ROW_OF is not None and type(bloon_id) is int:  # [perf] same search in C (bloonsim.core.PURE_FAST)
        return _ROW_OF(b.id, b.n, bloon_id)
    n = int(b.n)
    if n == 0:
        return None
    i = int(np.searchsorted(b.id[:n], bloon_id))
    if i < n and int(b.id[i]) == bloon_id:
        return i
    return None
