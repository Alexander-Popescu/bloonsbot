"""Core attack task handlers and live-task processors.  [WS3]

Semantics: docs/simulator/engine_semantics.md §5 (wins on conflicts), research/towers/_schema_group_a.md §6,
_schema_group_b.md §4. ``StatusEffect`` here only *dispatches* to ``engine.status.apply_status`` (WS4 owns status
behaviour). In AoE (ES §5.5), inclusion is ``dist <= Range + HitAddon`` (inclusive). Camo is excluded unless
``CanHitCamo``. Lead is excluded only when ``CanHitLead`` is false. Bloons are taken in grid order (optionally
sorted by strength, then distance; the sort is not stable) up to MaxTargets. AoE ignores hit memory and pierce.

WS3 implementation choices (INFERRED unless a knob is named):
* Angles: radians, 0 = up, clockwise (see ``engine.targeting``). ``MultiFire`` shot i flies at
  ``base + InitialOffset + i*AngleIncrement`` (degrees in the data); ``base`` = the aim heading when
  ``AimAtTarget`` (default true), else 0. ``Offsets[i]`` is added to the spawn point, rotated by ``base`` only
  with ``AimOffsetsAtTarget``. With ``ShotDelay > 0`` shot i fires ``i*ShotDelay`` later (a "timer" live task).
* ``AreaOfEffect`` is centred on ``tctx.origin`` (the tower for a root task, the hit bloon for a collision
  task, see ``UnknownsConfig.aoe_center_on_hit``). ``UseRangeModifier`` -> ``Mod.TargetRange(Range)`` on the
  snapshot. ``Sort`` = file RBE descending, then distance travelled descending (stable here; the engine's
  ``std::sort`` is not). ``Duration > 0``: fires now, then again every tick while ``elapsed < Duration``.
* ``StatusEffect`` with an empty ``Status`` is an upgrade placeholder (no-op). Its ``TargetingFilter`` is checked
  here before dispatching to WS4.
* ``TimerFire``: children run once ``TimeDelay`` has elapsed (float32 timer, remainder carried), ``NumLoops``
  times with ``Loops``; ``InitialTime`` pre-fills the timer.
* ``ChainTasks``, ``DamageSpread``, ``RayIntersect``, ``RandomFire``: UNKNOWN details, see the knobs
  ``chain_tasks_model``, ``damage_spread_model``, ``ray_intersect_model``, ``random_fire_model``.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from bloonsim import constants as C
from bloonsim.engine.projectiles import process_projectile, spawn_projectile, tower_rng_next
from bloonsim.engine.tasks import (TaskContext, add_live_task, lookup_task, register, register_live, run_task,
                                   snap_flag, snap_value)
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.towers import TaskSpec

register_live("projectile")(process_projectile)

F32 = np.float32


# ----------------------------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------------------------


def child_ctx(tctx: TaskContext, i: int, **changes: Any) -> TaskContext:
    """Context for child ``i`` of the current task (path extended; ``extra`` copied)."""
    changes.setdefault("path", tctx.path + (i,))
    changes.setdefault("extra", dict(tctx.extra))
    return dataclasses.replace(tctx, **changes)


def _disabled(task: "TaskSpec") -> set[int]:
    return set(task.params.get("DisabledTasks") or ())


def run_children(task: "TaskSpec", tctx: TaskContext, indices: Any = None, **changes: Any) -> None:
    dis = _disabled(task)
    idx = range(len(task.children)) if indices is None else indices
    for i in idx:
        if i in dis or not (0 <= i < len(task.children)):
            continue
        run_task(task.children[i], child_ctx(tctx, i, **changes))


def _bloon_pos(tctx: TaskContext, row: int) -> tuple[float, float]:
    b = tctx.side.bloons
    return float(b.x[row]), float(b.y[row])


def _rotate(v: Any, a: float) -> tuple[float, float]:
    x, y = float(v[0]), float(v[1])
    c, s = math.cos(a), math.sin(a)
    return x * c - y * s, x * s + y * c


# ----------------------------------------------------------------------------------------------------------
# live kinds: aoe (Duration > 0) and timer
# ----------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class AoeState:
    id: int
    owner_tower: int
    owner_player: int
    task_ref: tuple[Any, ...]  # (ref, path) of the AreaOfEffect task
    x: float
    y: float
    duration: float
    elapsed: float = 0.0
    can_hit_camo: bool = False
    weapon_slot: int | None = None
    modifier_snapshot: tuple[Any, ...] = ()
    kind: str = "aoe"
    alive: bool = True
    remove_on_round_end: bool = True
    spec: Any = None  # embedded TaskSpec when the firing context had no task reference


@dataclass(slots=True)
class TimerState:
    """A delayed run of some children of the task at ``task_ref`` (TimerFire, MultiFire ShotDelay, RandomFire
    WaitTimeRange)."""

    id: int
    owner_tower: int
    owner_player: int
    task_ref: tuple[Any, ...]  # (ref, path) of the parent task whose children run
    delay: float
    indices: tuple[int, ...]
    origin: tuple[float, float]
    elapsed: float = 0.0
    loops_left: int = 1
    heading: float | None = None
    target_bloon: int | None = None
    target_point: tuple[float, float] | None = None
    hit_bloon: int | None = None
    can_hit_camo: bool = False
    weapon_slot: int | None = None
    modifier_snapshot: tuple[Any, ...] = ()
    underground_ok: bool = False
    kind: str = "timer"
    alive: bool = True
    remove_on_round_end: bool = False
    spec: Any = None  # embedded TaskSpec when the firing context had no task reference


def _live_spec(gd, ctx, st: Any) -> "TaskSpec":  # noqa: ANN001
    if st.spec is not None:
        return st.spec
    ref, path = st.task_ref
    return lookup_task(gd, ref, path, _policy(ctx))


def _ctx_from_live(side, gd, ctx, st: Any) -> TaskContext:  # noqa: ANN001
    ref, path = st.task_ref
    tower = side.towers.get(st.owner_tower) if st.owner_tower else None
    return TaskContext(side=side, gd=gd, ctx=ctx, owner_player=st.owner_player, tower=tower,
                       weapon_slot=st.weapon_slot, origin=(st.x, st.y) if hasattr(st, "x") else st.origin,
                       modifier_snapshot=st.modifier_snapshot, path=path, ref=ref,
                       can_hit_camo=st.can_hit_camo)


def _policy(ctx: Any) -> Any:
    from bloonsim.engine.projectiles import _policy as pol

    return pol(ctx)


@register_live("aoe")
def live_aoe(side, gd, ctx, task) -> None:  # noqa: ANN001 - LiveProcessor signature
    """AreaOfEffect with Duration > 0: fires again every tick until its duration ends (ES §5.5)."""
    task.elapsed = f32(task.elapsed + ctx.dt)
    if task.elapsed >= task.duration:
        task.alive = False
        return
    _aoe_apply(_live_spec(gd, ctx, task), _ctx_from_live(side, gd, ctx, task), (task.x, task.y))


@register_live("timer")
def live_timer(side, gd, ctx, task) -> None:  # noqa: ANN001
    """TimerFire: run the children when TimeDelay elapses (float32 timer)."""
    task.elapsed = f32(task.elapsed + ctx.dt)
    if task.elapsed < task.delay:
        return
    from bloonsim.engine.targeting import row_of

    spec = _live_spec(gd, ctx, task)
    tctx = _ctx_from_live(side, gd, ctx, task)
    tctx.origin = task.origin
    tctx.heading = task.heading
    tctx.target_bloon = task.target_bloon
    tctx.target_point = task.target_point
    tctx.extra["underground_ok"] = task.underground_ok
    if task.hit_bloon is not None:
        r = row_of(side, task.hit_bloon)
        tctx.hit_row = r if r is not None and bool(side.bloons.alive[r]) else None
    run_children(spec, tctx, task.indices)
    if task.loops_left > 1:
        task.loops_left -= 1
        task.elapsed = f32(task.elapsed - task.delay)
    else:
        task.alive = False


def _schedule(tctx: TaskContext, delay: float, indices: tuple[int, ...], *, origin: tuple[float, float],
              heading: float | None = None, target_point: tuple[float, float] | None = None,
              loops: int = 1, elapsed: float = 0.0, spec: Any = None) -> TimerState:
    side, ctx = tctx.side, tctx.ctx
    hit_bloon = int(side.bloons.id[tctx.hit_row]) if tctx.hit_row is not None else None
    st = TimerState(id=ctx.new_id(), owner_tower=tctx.tower.id if tctx.tower is not None else 0,
                    owner_player=tctx.owner_player, task_ref=(tctx.ref, tctx.path), delay=f32(delay),
                    indices=tuple(indices), origin=origin, elapsed=f32(elapsed), loops_left=loops,
                    heading=heading, target_bloon=tctx.target_bloon,
                    target_point=target_point if target_point is not None else tctx.target_point,
                    hit_bloon=hit_bloon, can_hit_camo=tctx.can_hit_camo, weapon_slot=tctx.weapon_slot,
                    modifier_snapshot=tctx.modifier_snapshot,
                    underground_ok=bool(tctx.extra.get("underground_ok", False)),
                    spec=None if tctx.ref else spec)
    add_live_task(side, ctx, st)
    return st


# ----------------------------------------------------------------------------------------------------------
# fire-time handlers
# ----------------------------------------------------------------------------------------------------------


@register("Projectile", "Harpoon")
def projectile(task: "TaskSpec", tctx: TaskContext) -> None:
    """Spawn a projectile (engine.projectiles.spawn_projectile); children run on collision/terminate."""
    spawn_projectile(tctx.side, tctx.gd, tctx.ctx, task, tctx=tctx)


@register("MultiFire")
def multi_fire(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CMultiFireTask::FireAt`` @0x100417c10 / ``FireShots`` @0x100417dc4 ([VERIFY] CONFIRMED).

    The engine's angles are degrees with 0 = +x (screen right), clockwise; the sim heading is that + 90 deg.
    * ``local`` = the aim angle when ``AimAtTarget`` (default true), else 0 (game frame). The running shot angle
      starts at ``InitialOffset + local``; ``AngleIncrement`` is added after every child of every shot.
    * ``Offsets[i % n]`` is stored as (length, atan2(y, x)) and placed at ``origin + length * (cos, sin)(local + 90
      deg + atan2(y, x))``: always rotated by ``local + 90 deg`` (in the sim frame: by the sim heading of
      ``local``), even for an unaimed burst. ``AimOffsetsAtTarget`` with a target re-aims each shot from its spawn
      point at the target.
    * A ``FireCount`` modifier that changes the count to ``m >= 2`` rescales ``AngleIncrement *= n / (m - 1)``.
    * ``MarkIDForProjectiles``: one new hit id for the whole burst, written into the target's ring (non-MOAB) or each
      projectile's own hit list (MOAB-class target), so a bloon can be hit by only one shot of the burst.
    * ``AcquireTarget``: each shot picks the closest bloon within the weapon range not yet picked by this burst and
      aims at it; no bloon -> the burst ends.
    * ``ShotDelay > 0``: one shot now, the rest one per ShotDelay from a live timer (sim: scheduled timers)."""
    p = task.params
    n0 = int(p.get("FireCount", 1))
    n = int(snap_value(tctx.modifier_snapshot, "FireCount", n0))
    if n <= 0:
        return
    inc_deg = f32(float(p.get("AngleIncrement", 0.0)))
    if n != n0 and n >= 2:
        inc_deg = f32(f32(f32(float(n0)) * inc_deg) / f32(float(n - 1)))
    aim = bool(p.get("AimAtTarget", True))
    base = (tctx.heading or 0.0) if aim else math.pi / 2  # sim heading of the game's `local`
    init = math.radians(float(p.get("InitialOffset", 0.0)))
    inc = math.radians(float(inc_deg))
    offsets = p.get("Offsets") or ()
    aim_offsets = bool(p.get("AimOffsetsAtTarget", False))
    acquire = bool(p.get("AcquireTarget", False))
    delay = float(p.get("ShotDelay", 0.0) or 0.0)
    dis = _disabled(task)
    idx = tuple(i for i in range(len(task.children)) if i not in dis)
    ox, oy = tctx.origin
    extra = dict(tctx.extra)
    if p.get("MarkIDForProjectiles"):
        mid = tctx.ctx.new_id()
        extra["mark_id"] = mid
        row = tctx.hit_row
        if row is None and tctx.target_bloon is not None:
            from bloonsim.engine.targeting import row_of

            row = row_of(tctx.side, tctx.target_bloon)
        if row is not None and bool(tctx.side.bloons.alive[row]):
            from bloonsim.engine.projectiles import ring_add
            from bloonsim.engine.targeting import bloon_static

            bid = int(tctx.side.bloons.id[row])
            if bool(bloon_static(tctx.gd).is_moab[int(tctx.side.bloons.type_idx[row])]):
                extra["mark_moab"] = bid
            else:
                ring_add(tctx.side, bid, mid)
    picked: list[int] = []
    for i in range(n):
        h = base + init + i * inc * max(len(idx), 1)
        sx, sy = ox, oy
        if offsets:
            off = offsets[i % len(offsets)]
            dx, dy = _rotate(off, base)
            sx, sy = f32(ox + dx), f32(oy + dy)
        tgt = tctx.target_bloon
        if acquire:
            tgt = _acquire(tctx, (sx, sy), picked)
            if tgt is None:
                break
            picked.append(tgt)
        aim_pt = None
        if tgt is not None and (aim_offsets or acquire):
            from bloonsim.engine.targeting import heading_to, row_of

            r = row_of(tctx.side, tgt)
            if r is not None:
                aim_pt = (float(tctx.side.bloons.x[r]), float(tctx.side.bloons.y[r]))
                h = heading_to(sx, sy, *aim_pt)
        if delay > 0.0 and i > 0:
            _schedule(tctx, f32(delay * i), idx, origin=(sx, sy), heading=h, spec=task)
            continue
        for k, j in enumerate(idx):
            run_task(task.children[j], child_ctx(tctx, j, heading=h + k * inc, origin=(sx, sy), extra=dict(extra),
                                                 target_bloon=tgt))


def _acquire(tctx: TaskContext, at: tuple[float, float], picked: list[int]) -> int | None:
    """``CMultiFireTask::FindTarget`` @0x100418342: GetClosestBloon from the task position within
    Mod.TargetRange(weapon range), excluding bloons this burst already picked."""
    from bloonsim.engine import targeting as T

    side, gd, ctx = tctx.side, tctx.gd, tctx.ctx
    rng = 0.0
    if tctx.tower is not None and tctx.weapon_slot is not None:
        from bloonsim.engine import weapons as W
        from bloonsim.engine.towers import spec as tower_spec

        rt = tower_spec(gd, tctx.tower, _policy(ctx))
        if tctx.weapon_slot < len(rt.weapons) and rt.weapons[tctx.weapon_slot] is not None:
            rng = W.weapon_range(tctx.tower, rt.weapons[tctx.weapon_slot])
    rows = T.rows_in_range(side, gd, ctx, at[0], at[1], rng, camo_ok=tctx.can_hit_camo,
                           underground_ok=bool(tctx.extra.get("underground_ok", False)))
    if picked and rows.size:
        ids = side.bloons.id[rows]
        rows = rows[~np.isin(ids, np.array(picked, dtype=ids.dtype))]
    return T.find_target(side, gd, ctx, rows, "Close", at)


def _aoe_rows(task: "TaskSpec", tctx: TaskContext, center: tuple[float, float]) -> np.ndarray:
    from bloonsim.engine.targeting import bloon_static, rows_in_range

    p = task.params
    side, gd, ctx = tctx.side, tctx.gd, tctx.ctx
    rng = float(p.get("Range", 0.0))
    if p.get("UseRangeModifier"):
        rng = float(snap_value(tctx.modifier_snapshot, "TargetRange", rng))
    rows = rows_in_range(side, gd, ctx, center[0], center[1], rng, camo_ok=tctx.can_hit_camo,
                         underground_ok=bool(tctx.extra.get("underground_ok", False)))
    if rows.size == 0:
        return rows
    st = bloon_static(gd)
    b = side.bloons
    if p.get("CanHitLead", True) is False:
        rows = rows[~st.is_lead[b.type_idx[rows]]]
    if p.get("Sort"):
        order = np.lexsort((-b.distance[rows].astype(np.float64), -st.rbe[b.type_idx[rows]]))
        rows = rows[order]
    mx = int(p.get("MaxTargets", -1))
    if mx >= 0:
        rows = rows[:mx]
    return rows


def _aoe_apply(task: "TaskSpec", tctx: TaskContext, center: tuple[float, float]) -> None:
    """[VERIFY] CONFIRMED ``CAreaOfEffectTask::FireAt`` 0x10039bcbe-0x10039bd8d: for each sub-task (outer loop),
    FireAt(centre, direction, bloon) on each selected bloon in order (inner loop), so every bloon gets the first
    sub-task before any gets the second. The children's position is the AoE centre, not the bloon."""
    rows = _aoe_rows(task, tctx, center)
    b = tctx.side.bloons
    ids = [int(b.id[int(r)]) for r in rows]
    dis = _disabled(task)
    for j in range(len(task.children)):
        if j in dis:
            continue
        for bid in ids:
            from bloonsim.engine.targeting import row_of

            r = row_of(tctx.side, bid)
            if r is None:
                continue
            run_children(task, tctx, (j,), hit_row=r, target_bloon=bid, origin=center)


@register("AreaOfEffect")
def area_of_effect(task: "TaskSpec", tctx: TaskContext) -> None:
    """Apply children to up to MaxTargets bloons within Range of the current point (deterministic order)."""
    center = (f32(tctx.origin[0]), f32(tctx.origin[1]))
    _aoe_apply(task, tctx, center)
    dur = float(task.params.get("Duration", 0.0) or 0.0)
    if dur > 0.0:
        st = AoeState(id=tctx.ctx.new_id(), owner_tower=tctx.tower.id if tctx.tower is not None else 0,
                      owner_player=tctx.owner_player, task_ref=(tctx.ref, tctx.path), x=center[0], y=center[1],
                      duration=f32(dur), can_hit_camo=tctx.can_hit_camo, weapon_slot=tctx.weapon_slot,
                      modifier_snapshot=tctx.modifier_snapshot, spec=None if tctx.ref else task)
        add_live_task(tctx.side, tctx.ctx, st)


@register("Damage")
def damage(task: "TaskSpec", tctx: TaskContext) -> None:
    """engine.damage.apply_damage on ``tctx.hit_row`` with Mod.Damage(Amount)/DamageType."""
    from bloonsim.engine.damage import apply_damage

    row = tctx.hit_row
    if row is None or not bool(tctx.side.bloons.alive[row]):
        return
    p = task.params
    amount = int(snap_value(tctx.modifier_snapshot, "Damage", int(p.get("Amount", 0))))
    can_pop_all = snap_flag(tctx.modifier_snapshot, "CanPopAllBloons", False)
    apply_damage(tctx.side, tctx.gd, tctx.ctx, row, amount, p.get("DamageType", ""), can_pop_all=can_pop_all,
                 source_tower=tctx.tower.id if tctx.tower is not None else None)


@register("DamageSpread")
def damage_spread(task: "TaskSpec", tctx: TaskContext) -> None:
    """First Strike (UNKNOWN semantics, ``UnknownsConfig.damage_spread_model``)."""
    from bloonsim.engine.damage import apply_damage

    model = tctx.ctx.unknowns.damage_spread_model
    if model is None:
        tctx.ctx.report_unknown("damage_spread_model", "fallback pool_in_scan_order")
        model = "pool_in_scan_order"
    if model != "pool_in_scan_order":
        tctx.ctx.report_unimplemented(f"DamageSpread:{model}")
        return
    p = task.params
    center = _bloon_pos(tctx, tctx.hit_row) if tctx.hit_row is not None else tctx.origin
    rows = _aoe_rows(task, tctx, center)
    pool = float(snap_value(tctx.modifier_snapshot, "Damage", int(p.get("Amount", 0))))
    b = tctx.side.bloons
    for r in rows:
        if pool <= 0:
            break
        r = int(r)
        take = min(pool, max(float(b.health[r]), 0.0))
        if take <= 0:
            continue
        res = apply_damage(tctx.side, tctx.gd, tctx.ctx, r, int(math.ceil(take)), p.get("DamageType", ""),
                           source_tower=tctx.tower.id if tctx.tower is not None else None)
        if res.damaged:
            pool -= take


@register("StatusEffect")
def status_effect(task: "TaskSpec", tctx: TaskContext) -> None:
    """Dispatch to engine.status.apply_status (WS4). An empty ``Status`` is an upgrade placeholder."""
    from bloonsim.engine import status as status_mod
    from bloonsim.engine.targeting import filter_accepts

    name = task.params.get("Status", "")
    if not name:
        return
    row = tctx.hit_row
    if row is None or not bool(tctx.side.bloons.alive[row]):
        return
    flt = task.params.get("TargetingFilter")
    if flt and not filter_accepts(tctx.side, tctx.gd, row, flt):
        return
    try:
        status_mod.apply_status(tctx.side, tctx.gd, tctx.ctx, row, task,
                                source_tower=tctx.tower.id if tctx.tower is not None else None,
                                source_player=tctx.owner_player, modifier_snapshot=tctx.modifier_snapshot)
    except NotImplementedError:
        tctx.ctx.report_unimplemented(f"StatusEffect:{name}")


@register("RemoveStatusEffect")
def remove_status_effect(task: "TaskSpec", tctx: TaskContext) -> None:
    """Strip Camo / Regen from the hit bloon (and other statuses via engine.status)."""
    from bloonsim.engine import status as status_mod

    name = task.params.get("Status", "")
    row = tctx.hit_row
    if not name or row is None:
        return
    side = tctx.side
    b = side.bloons
    if not bool(b.alive[row]):
        return
    remover = getattr(status_mod, "remove_status", None)
    if remover is not None:
        try:
            remover(side, tctx.gd, tctx.ctx, row, name)
            return
        except NotImplementedError:
            pass
    bit = C.STATUS_FLAGS.get(name)
    if name == "Camo":
        b.camo[row] = False
    elif name == "Regen":
        b.regrow[row] = False
    sts = b.statuses.get(int(b.id[row]))
    if sts and bit in sts:
        del sts[bit]


@register("ChainTasks")
def chain_tasks(task: "TaskSpec", tctx: TaskContext) -> None:
    """Chain lightning (UNKNOWN semantics; ``UnknownsConfig.chain_tasks_model``)."""
    from bloonsim.engine.targeting import rows_in_range

    ctx = tctx.ctx
    model = ctx.unknowns.chain_tasks_model
    if model is None:
        ctx.report_unknown("chain_tasks_model", "fallback nearest_unhit")
        model = "nearest_unhit"
    if model != "nearest_unhit":
        ctx.report_unimplemented(f"ChainTasks:{model}")
        return
    row = tctx.hit_row
    if row is None:
        return
    p = task.params
    side = tctx.side
    b = side.bloons
    max_hits = int(p.get("NumPersists", 1))
    jumps = int(p.get("NumJumps", 0))
    reach = float(p.get("CutOffDistance", 0.0))
    hit_ids: list[int] = []
    cur = row
    for k in range(jumps + 1):
        if max_hits != -1 and len(hit_ids) >= max_hits:
            break
        if k > 0:
            cx, cy = _bloon_pos(tctx, cur)
            rows = rows_in_range(side, tctx.gd, ctx, cx, cy, reach, camo_ok=tctx.can_hit_camo)
            best, best_d = None, None
            for r in rows:
                r = int(r)
                if int(b.id[r]) in hit_ids:
                    continue
                dx = F32(b.x[r]) - F32(cx)
                dy = F32(b.y[r]) - F32(cy)
                d2 = dx * dx + dy * dy
                if best_d is None or d2 < best_d:
                    best, best_d = r, d2
            if best is None:
                break
            cur = best
        hit_ids.append(int(b.id[cur]))
        run_children(task, tctx, None, hit_row=cur, target_bloon=int(b.id[cur]), origin=_bloon_pos(tctx, cur))


@register("TimerFire")
def timer_fire(task: "TaskSpec", tctx: TaskContext) -> None:
    """Create a live "timer" task that runs the children after TimeDelay."""
    p = task.params
    loops = int(p.get("NumLoops", 1)) if p.get("Loops") else 1
    dis = _disabled(task)
    idx = tuple(i for i in range(len(task.children)) if i not in dis)
    _schedule(tctx, float(p.get("TimeDelay", 0.0)), idx, origin=tctx.origin, heading=tctx.heading,
              loops=max(loops, 1), elapsed=float(p.get("InitialTime", 0.0) or 0.0), spec=task)


def _path_ok(tctx: TaskContext, x: float, y: float) -> bool:
    try:
        m = tctx.gd.map(tctx.side.map_name).sides[tctx.side.map_side].mask
    except (NotImplementedError, KeyError, AttributeError):
        tctx.ctx.report_unimplemented("RandomFire:path_mask")
        return True
    xi, yi = int(x), int(y)
    if not (0 <= xi < m.width and 0 <= yi < m.height):
        return False
    return bool(m.at(xi, yi) & C.MASK_PATH)


def _placement_ok(tctx: TaskContext, x: float, y: float, tower_type: str | None) -> bool:
    from bloonsim.engine.placement import can_place

    if tower_type is None:
        return True
    try:
        return can_place(tctx.side, tctx.gd, tctx.side.map_name, tower_type, x, y).ok
    except NotImplementedError:
        tctx.ctx.report_unimplemented("RandomFire:placement")
        return True


@register("RandomFire")
def random_fire(task: "TaskSpec", tctx: TaskContext) -> None:
    """Pick a random point (path-only / placement-only options): a Lehmer-16807 RNG seeded from the tower RNG
    draws an angle and a radius (``x * 4.656613e-10``); the +-5 libc jitter uses ``UnknownsConfig.libc_rand_source``."""
    from bloonsim.engine.targeting import heading_to
    from bloonsim.rng import Lehmer16807

    ctx = tctx.ctx
    model = ctx.unknowns.random_fire_model
    if model is None:
        ctx.report_unknown("random_fire_model", "fallback angle_radius")
        model = "angle_radius"
    if model != "angle_radius":
        ctx.report_unimplemented(f"RandomFire:{model}")
        return
    p = task.params
    seed = tower_rng_next(tctx)
    rng = Lehmer16807(state=seed if seed and seed > 1 else 1)
    cx, cy = tctx.origin
    rmax = float(p.get("Range", 0.0))
    if p.get("UseRangeModifier"):
        rmax = float(snap_value(tctx.modifier_snapshot, "TargetRange", rmax))
    rmin = float(p.get("MinimumRange", 0.0) or 0.0)
    path_only = bool(p.get("OnlyTargetPathLocations"))
    place_only = bool(p.get("OnlyTargetPlacementLocations"))
    place_type = p.get("PlacementTowerType")
    point = None
    tries = 100 if (path_only or place_only) else 1
    px = py = 0.0
    for _ in range(tries):
        a = float(rng.unit()) * 2.0 * math.pi
        r = rmin + float(rng.unit()) * (rmax - rmin)
        px, py = f32(cx + r * math.sin(a)), f32(cy - r * math.cos(a))
        if path_only and not _path_ok(tctx, px, py):
            continue
        if place_only and not _placement_ok(tctx, px, py, place_type):
            continue
        point = (px, py)
        break
    if point is None:
        stream = ctx.ms.rng.get(f"side{tctx.side.index}.libc_rand")
        point = (f32(px + stream.randbelow(11) - 5), f32(py + stream.randbelow(11) - 5))
    wait = p.get("WaitTimeRange")
    delay = 0.0
    if wait:
        lo, hi = float(wait[0]), float(wait[1])
        delay = lo + float(rng.unit()) * (hi - lo)
    h = heading_to(cx, cy, point[0], point[1]) if (point[0], point[1]) != (cx, cy) else (tctx.heading or 0.0)
    dis = _disabled(task)
    idx = tuple(i for i in range(len(task.children)) if i not in dis)
    if delay > 0.0:
        _schedule(tctx, delay, idx, origin=tctx.origin, heading=h, target_point=point, spec=task)
        return
    run_children(task, tctx, idx, heading=h, target_point=point)


@register("RayIntersect")
def ray_intersect(task: "TaskSpec", tctx: TaskContext) -> None:
    """Ray of Doom (UNKNOWN geometry; ``UnknownsConfig.ray_intersect_model``)."""
    from bloonsim.engine.projectiles import _segment_hits
    from bloonsim.engine.targeting import bloon_static, get_grid

    ctx = tctx.ctx
    model = ctx.unknowns.ray_intersect_model
    if model is None:
        ctx.report_unknown("ray_intersect_model", "fallback segment_to_edge")
        model = "segment_to_edge"
    if model != "segment_to_edge":
        ctx.report_unimplemented(f"RayIntersect:{model}")
        return
    side = tctx.side
    ox, oy = tctx.origin
    h = tctx.heading
    if h is None and tctx.target_point is not None:
        h = math.atan2(tctx.target_point[0] - ox, -(tctx.target_point[1] - oy))
    if h is None:
        return
    dx, dy = math.sin(h), -math.cos(h)
    length = float(math.hypot(C.SIDE_WIDTH, C.SIDE_HEIGHT)) * 2.0
    ex, ey = ox + dx * length, oy + dy * length
    rows = get_grid(side, tctx.gd, ctx).rows
    b = side.bloons
    if rows.size == 0:
        return
    m = b.alive[rows] & ~b.popped[rows]
    if not tctx.can_hit_camo:
        m &= ~b.camo[rows]
    rows = rows[m]
    if rows.size == 0:
        return
    st = bloon_static(tctx.gd)
    hit = _segment_hits(b.x[rows], b.y[rows], ox, oy, ex, ey, st.radius[b.type_idx[rows]])
    for r in rows[hit]:
        r = int(r)
        run_children(task, tctx, None, hit_row=r, target_bloon=int(b.id[r]), origin=_bloon_pos(tctx, r))
