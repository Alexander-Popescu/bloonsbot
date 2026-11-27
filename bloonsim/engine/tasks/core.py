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
from bloonsim.engine.aircraft import _atan2, _rad_to_deg, _wrap_0_2pi
from bloonsim.engine.projectiles import (fire_direction, process_projectile, ring_add, spawn_projectile,
                                         tower_rng_next, vector_from_angle)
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


_HALF_PI_F = f32(math.pi / 2)  # 1.5707963705062866 @0x100b1fd18


def _offset_vec(v: Any, local: float) -> tuple[float, float]:
    """[tv2-bucc] ``CMultiFireTask::FireShots`` 0x100417ec5-0x100417f6e, float32: ``a = (local + pi/2) +
    angle[i]`` (the offset's stored float32 atan2(y, x)), ``len = sqrtf(x*x + y*y)``, offset = ``len * (cosf a,
    sinf a)`` (game frame = side frame: x right, y down). ``local`` = the wrapped atan2 of the fire direction."""
    x, y = f32(float(v[0])), f32(float(v[1]))
    a = f32(f32(local + _HALF_PI_F) + f32(math.atan2(y, x)))
    ln = f32(math.sqrt(f32(f32(x * x) + f32(y * y))))
    return f32(ln * f32(math.cos(a))), f32(ln * f32(math.sin(a)))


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
    #: [pw-track] the firing weapon's CanTargetUnderground, kept for the re-fires of a Duration AoE (Glue Storm)
    underground_ok: bool = field(default=False, metadata={"digest": "unless_default"})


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
    child_dir: tuple[float, float, float] | None = None  # [tv2-engineer] exact FireAt direction (dx, dy, heading)
    effect: dict[str, Any] | None = None  # [tv2-engineer] kind "effect": animation / Duration state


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
    """AreaOfEffect with Duration > 0 (``CAreaOfEffectTask::Process`` @0x10039be72, Duration +0x1e4 > 0): elapsed
    (+0x1e8) += dt, FireAt at the task's position, then Terminate when elapsed >= Duration (the last tick fires)."""
    task.elapsed = f32(task.elapsed + ctx.dt)
    tctx = _ctx_from_live(side, gd, ctx, task)
    if task.underground_ok:  # [pw-track]
        tctx.extra["underground_ok"] = True
    _aoe_apply(_live_spec(gd, ctx, task), tctx, (task.x, task.y))
    if task.elapsed >= task.duration:
        task.alive = False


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
    if task.child_dir is not None:
        tctx.extra["dir"] = task.child_dir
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


@register("Projectile", "Harpoon", "RBEProjectile")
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
                # [verify1] FireAt 0x100417d71-0x100417d86 nulls a popped target before FireShots reads its MOAB
                # flag (0x100417e65), so a burst at a MOAB-class bloon popped this tick adds no hit (real trace)
                if not bool(tctx.side.bloons.popped[row]):
                    extra["mark_moab"] = bid
            else:
                ring_add(tctx.side, bid, mid)  # 0x100417d06-0x100417d6a: before the popped test
    # [ida-proj] FireAt 0x100417d71-0x100417d86: a popped target (+0x1f8) is nulled before FireShots, so the shots,
    # AimOffsetsAtTarget and the ShotDelay shots (Process reads +0x1f8) get no bloon
    prow = tctx.hit_row
    if prow is None and tctx.target_bloon is not None:
        from bloonsim.engine.targeting import row_of

        prow = row_of(tctx.side, tctx.target_bloon)
    if prow is not None and bool(tctx.side.bloons.popped[prow]):
        tctx = dataclasses.replace(tctx, target_bloon=None, hit_row=None)
    # [verify1] the game's float32 angle chain (FireShots @0x100417dc4): deg = RadToDeg(atan2 of the passed direction,
    # wrapped to [0, 2pi)) + InitialOffset when AimAtTarget, else InitialOffset; every child gets
    # GetVector2FromAngle(deg, 1) @0x1008d715a = (cosf, sinf)(f32(deg / 180) * pi) and then deg += AngleIncrement.
    gdeg = f32(float(p.get("InitialOffset", 0.0)))
    local = 0.0  # FireShots -0x38: the wrapped float32 atan2 of the passed direction (radians), 0 when unaimed
    if aim:
        vx, vy = fire_direction(tctx)
        local = _wrap_0_2pi(_atan2(vy, vx))
        gdeg = f32(_rad_to_deg(local) + gdeg)
    fx, fy = C.FIELD_ORIGIN.get(getattr(tctx.side, "map_side", ""), (0.0, 0.0))
    picked: list[int] = []
    for i in range(n):
        h = base + init + i * inc * max(len(idx), 1)
        sx, sy = ox, oy
        if offsets:
            off = offsets[i % len(offsets)]
            dx, dy = _offset_vec(off, local)
            # [tv2-bucc] added to the world position (side frame + FIELD_ORIGIN; trace 030424: Buccaneer darts
            # spawned one world ulp off with the side-frame sum); the world value minus the origin is exact
            sx, sy = f32(f32(f32(ox + fx) + dx) - fx), f32(f32(f32(oy + fy) + dy) - fy)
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
                # FireShots 0x100417f7f-0x100418039: deg = RadToDeg(atan2 of the normalised (target - spawn))
                ddx, ddy = f32(aim_pt[0] - sx), f32(aim_pt[1] - sy)
                ln = f32(math.sqrt(f32(f32(ddx * ddx) + f32(ddy * ddy))))
                if ln != 0.0:
                    ddx, ddy = f32(ddx / ln), f32(ddy / ln)
                gdeg = _rad_to_deg(_wrap_0_2pi(_atan2(ddy, ddx)))
        if delay > 0.0 and i > 0:
            _schedule(tctx, f32(delay * i), idx, origin=(sx, sy), heading=h, spec=task)
            gdeg = f32(gdeg + f32(inc_deg * len(idx)))
            continue
        for k, j in enumerate(idx):
            hk = h + k * inc
            ex = dict(extra)
            ex["dir"] = (*vector_from_angle(gdeg), hk)
            run_task(task.children[j], child_ctx(tctx, j, heading=hk, origin=(sx, sy), extra=ex,
                                                 target_bloon=tgt))
            gdeg = f32(gdeg + inc_deg)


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


def _aoe_weapon_filter(tctx: TaskContext) -> Any:
    """[tv2-glue] The TargetingFilter of the weapon that owns the AoE task (``CAreaOfEffectTask::FireAt``
    0x10039bb0f-0x10039bb97: GetWeaponInfo(task+0x140, task+0x148), its include/exclude terms copied into the
    CBloonTargetingFilter the grid query uses), or None."""
    w = None
    if tctx.ref:
        from bloonsim.engine.tasks import weapon_of_ref

        try:
            w = weapon_of_ref(tctx.gd, tctx.ref, _policy(tctx.ctx))
        except KeyError:
            w = None
    elif tctx.tower is not None and tctx.weapon_slot is not None:
        from bloonsim.engine.towers import spec as tower_spec

        rt = tower_spec(tctx.gd, tctx.tower, _policy(tctx.ctx))
        w = rt.weapon(tctx.weapon_slot)
    return w.params.get("TargetingFilter") if w is not None else None


def _aoe_rows(task: "TaskSpec", tctx: TaskContext, center: tuple[float, float]) -> np.ndarray:
    from bloonsim.engine.targeting import bloon_static, filter_accepts, rows_in_range

    p = task.params
    side, gd, ctx = tctx.side, tctx.gd, tctx.ctx
    rng = float(p.get("Range", 0.0))
    if p.get("UseRangeModifier"):
        rng = float(snap_value(tctx.modifier_snapshot, "TargetRange", rng))
    rows = rows_in_range(side, gd, ctx, center[0], center[1], rng, camo_ok=tctx.can_hit_camo,
                         underground_ok=bool(tctx.extra.get("underground_ok", False)))
    if rows.size == 0:
        return rows
    # [tv2-glue] CONFIRMED (CAreaOfEffectTask::FireAt 0x10039bb0f-0x10039bc4b): the grid query runs with the owning
    # weapon's TargetingFilter, before Sort and the MaxTargets cut (e.g. a 0/4 Glue Gunner's splash skips bloons
    # already strong-glued, including the one its projectile just glued: 1 + 5 bloons per hit, not 1 + 4).
    flt = _aoe_weapon_filter(tctx)
    if flt:
        rows = rows[np.array([filter_accepts(side, gd, int(r), flt) for r in rows], dtype=np.bool_)]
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
                      modifier_snapshot=tctx.modifier_snapshot, spec=None if tctx.ref else task,
                      underground_ok=bool(tctx.extra.get("underground_ok", False)))  # [pw-track]
        add_live_task(tctx.side, tctx.ctx, st)


@register("Damage")
def damage(task: "TaskSpec", tctx: TaskContext) -> None:
    """engine.damage.apply_damage on ``tctx.hit_row`` with Mod.Damage(Amount)/DamageType."""
    from bloonsim.engine.damage import apply_damage

    row = tctx.hit_row
    if row is None or not bool(tctx.side.bloons.alive[row]):
        return
    p = task.params
    base = int(p.get("Amount", 0))
    if p.get("InformDamageFromParentTask") and "inform_damage_amount" in tctx.extra:
        # [WS9] CRBELimitedProjectile::OnCollision sets Amount (+0x1dc) = min(rbe, remaining) on such a clone
        # (ReadTask 0x1000b3a6b-0x1000b3acd: InformDamageFromParentTask +0x1e0)
        base = int(tctx.extra["inform_damage_amount"])
    amount = int(snap_value(tctx.modifier_snapshot, "Damage", base))
    can_pop_all = snap_flag(tctx.modifier_snapshot, "CanPopAllBloons", False)
    apply_damage(tctx.side, tctx.gd, tctx.ctx, row, amount, p.get("DamageType", ""), can_pop_all=can_pop_all,
                 source_tower=tctx.tower.id if tctx.tower is not None else None)


def _strength_then_distance(side, gd, rows: np.ndarray) -> np.ndarray:  # noqa: ANN001
    """``BloonCompare_StrengthThenDistance`` order (file RBE descending, then distance travelled descending). The
    engine's ``std::sort`` is not stable; ties keep grid order here (INFERRED)."""
    from bloonsim.engine.targeting import bloon_static

    if rows.size < 2:
        return rows
    st = bloon_static(gd)
    b = side.bloons
    return rows[np.lexsort((-b.distance[rows].astype(np.float64), -st.rbe[b.type_idx[rows]]))]


@register("DamageSpread")
def damage_spread(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] First Strike: ``CDamageSpreadTask::FireAt`` @0x1006eb370 + ``ApplyDamageWave`` @0x1006eb594 (CONFIRMED,
    ES §5.6b). ``GetBloonsInRange(FireAt position, Range)`` (camo filtered unless CanHitCamo), sorted by
    StrengthThenDistance; MaxTargets is never read. The pool is the raw unsigned ``Amount`` (no Damage modifier).
    Passes repeat while a pass did something and the pool is not 0:

    * live bloon (not locked, active): d = min(health, pool); ``ApplyDamage(d, DamageType)``; pool = trunc(pool - d);
    * popped non-Red bloon with children (not locked, active): d = min(first child InitialHealth x
      GetBloonInitialHealthModifier, pool); ``ApplyDamage(d)``; add ``CMultiLayerDamageEffect(Kill=true, RemoveOnPop=
      true, 0)``; pool = trunc(pool - d).

    The task then terminates. ``damage_spread_model`` is kept for experiments (None = this rule)."""
    from bloonsim.engine import status as status_mod
    from bloonsim.engine.bloons import initial_health
    from bloonsim.engine.damage import apply_damage
    from bloonsim.engine.targeting import rows_in_range

    model = tctx.ctx.unknowns.damage_spread_model
    if model is not None and model != "binary":
        tctx.ctx.report_unimplemented(f"DamageSpread:{model}")
        return
    side, gd, ctx = tctx.side, tctx.gd, tctx.ctx
    p = task.params
    cx, cy = f32(tctx.origin[0]), f32(tctx.origin[1])
    rows = rows_in_range(side, gd, ctx, cx, cy, float(p.get("Range", 0.0)), camo_ok=tctx.can_hit_camo,
                         underground_ok=True)
    rows = _strength_then_distance(side, gd, rows)
    pool = int(p.get("Amount", 0)) & 0xFFFFFFFF
    dtype = p.get("DamageType", "")
    src = tctx.tower.id if tctx.tower is not None else None
    b = side.bloons
    mld_bit = C.STATUS_FLAGS["MultiLayerDamage"]
    did = True
    while did and rows.size and pool != 0:
        did = False
        for r in rows:
            r = int(r)
            if not bool(b.alive[r]):
                continue
            if b.engine_flags and bool(status_mod.untouchable_mask(side, np.array([r]))[0]):
                continue
            if bool(b.popped[r]):
                tname = status_mod._bloon_type_name(gd, side, r)
                if tname == "Red" or not gd.bloons[tname].children:
                    continue
                child = gd.bloons[tname].children[0]
                hp = F32(initial_health(gd, child, side.round.round, sent=False, freeplay=False))
                d = min(hp, F32(pool))
                apply_damage(side, gd, ctx, r, float(d), dtype, source_tower=src)
                if "MultiLayerDamage" not in gd.bloons[tname].status_immunity:
                    status_mod._apply_overkill(side, int(b.id[r]), r, mld_bit, {"Kill": True}, src,
                                               tctx.owner_player)
            else:
                d = min(F32(b.health[r]), F32(pool))
                apply_damage(side, gd, ctx, r, float(d), dtype, source_tower=src)
            pool = int(F32(F32(pool) - F32(d))) & 0xFFFFFFFF
            did = True
            if pool == 0:
                break


@register("StatusEffect")
def status_effect(task: "TaskSpec", tctx: TaskContext) -> None:
    """Dispatch to engine.status.apply_status (WS4). An empty ``Status`` is an upgrade placeholder."""
    from bloonsim.engine import status as status_mod
    from bloonsim.engine.targeting import filter_accepts

    name = task.params.get("Status", "")
    if not name:
        return
    tp = task.params
    if tp.get("TargetAll") or tp.get("ApplyOnSpawn") or tp.get("ApplyForDuration"):
        # [pw-tower] TargetAll / ApplyOnSpawn / ApplyForDuration branches of CApplyStatusEffectTask::FireAt
        from bloonsim.engine.tasks.powers_tower import fire_status_effect

        fire_status_effect(task, tctx)
        return
    row = tctx.hit_row
    if row is None or not bool(tctx.side.bloons.alive[row]):
        return
    flt = task.params.get("TargetingFilter")
    if flt and not filter_accepts(tctx.side, tctx.gd, row, flt):
        return
    # [tv2-chipper] a task of a removed tower applies its statuses with that tower (the object stays alive while
    # referenced): the snapshot left on the projectile by engine.towers.remove_tower
    gone = None
    if tctx.tower is None and tctx.projectile is not None:
        gone = (getattr(tctx.projectile, "private", None) or {}).get("gone_tower")
    try:
        status_mod.apply_status(tctx.side, tctx.gd, tctx.ctx, row, task,
                                source_tower=tctx.tower.id if tctx.tower is not None else (
                                    gone.id if gone is not None else None),
                                source_player=tctx.owner_player, modifier_snapshot=tctx.modifier_snapshot,
                                gone_tower=gone)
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


#: ``CChainWeaponTask``: node delay (``Process`` @0x1003a181e, strict >), linger after the last node (FireAt
#: @0x1003a1686, 0x3f266666), ProduceNoise distance^2 threshold (@0x1003a10f2).
_CHAIN_NODE_DELAY = F32(0.05)
_CHAIN_LINGER = F32(0.65)
_CHAIN_NOISE_D2 = F32(200.0)


@dataclass(slots=True)
class ChainState:
    """[WS9] A live ``CChainWeaponTask`` (ES §5.6c)."""

    id: int
    owner_tower: int
    owner_player: int
    task_ref: tuple[Any, ...]
    origin: tuple[float, float]
    chain_id: int
    nodes: list[dict[str, Any]] = field(default_factory=list)  # {timer, jumps, x, y, lines}
    lit: list[int] = field(default_factory=list)  # bloon ids already struck by this chain
    lines: dict[int, tuple[float, float]] = field(default_factory=dict)  # lines id -> last point added
    state: int = 0
    linger: float = float(_CHAIN_LINGER)
    can_hit_camo: bool = False
    weapon_slot: int | None = None
    modifier_snapshot: tuple[Any, ...] = ()
    kind: str = "chain"
    alive: bool = True
    remove_on_round_end: bool = False
    spec: Any = None


def _chain_noise(st: ChainState, tctx: TaskContext, lines: int, start: tuple[float, float],
                 end: tuple[float, float]) -> None:
    """``ProduceNoise`` @0x1003a10a4: two jittered mid points (each two MINSTD steps of the user tower's RNG) when
    |end - start|^2 >= 200; the last point of the line becomes ``end``."""
    dx = F32(F32(end[0]) - F32(start[0]))
    dy = F32(F32(end[1]) - F32(start[1]))
    if not (_CHAIN_NOISE_D2 > F32(F32(dx * dx) + F32(dy * dy))) and tctx.tower is not None:
        # (a removed tower's RNG is never read again: its draws are skipped)
        for _ in range(4):
            tower_rng_next(tctx)
    st.lines[lines] = end


def _chain_path(st: ChainState, task: "TaskSpec", tctx: TaskContext, row: int, node: dict[str, Any] | None,
                pos: tuple[float, float]) -> None:
    """``Path`` @0x1003a124a."""
    side = tctx.side
    b = side.bloons
    bid = int(b.id[row])
    bpos = (f32(float(b.x[row])), f32(float(b.y[row])))
    if bid not in st.lit:
        run_children(task, tctx, None, hit_row=row, target_bloon=bid, origin=bpos)
        from bloonsim.engine.targeting import bloon_static

        if not bool(bloon_static(tctx.gd).is_moab[int(b.type_idx[row])]):
            ring_add(side, bid, st.chain_id)
        st.lit.append(bid)
    jumps = node["jumps"] if node is not None else int(task.params.get("NumJumps", 0))
    if jumps < 0:
        return
    if node is not None:
        lines = node["lines"]
    else:
        lines = len(st.lines)
        _chain_noise(st, tctx, lines, pos, bpos)
    st.nodes.append({"timer": F32(0.0), "jumps": jumps, "x": bpos[0], "y": bpos[1], "lines": lines})


def _chain_weapon_filter(tctx: TaskContext) -> tuple[bool, Any]:
    """[fix-chain] (underground_ok, TargetingFilter) of the chain's CWeapon filter (``Attack`` copies weapon+0x1a8,
    see ``_chain_attack``): built by ``CWeaponFactory::Create`` from the weapon's TargetingFilter
    (``CreateFilterTerms`` @0x1000ae1a1) plus exclude term 0x40 IsUnderground unless CanTargetUnderground (+0x199,
    @0x1000ae1d1-0x1000ae201) - the same rule as ``weapons.find_weapon_target``. No weapon reference (an embedded
    spec): a default weapon (CanTargetUnderground false, no filter)."""
    from bloonsim.engine.tasks import weapon_of_ref
    from bloonsim.engine.weapons import _underground_ok

    w = None
    if tctx.ref:
        try:
            w = weapon_of_ref(tctx.gd, tctx.ref, _policy(tctx.ctx))
        except KeyError:
            w = None
    if w is None:
        return False, None
    return _underground_ok(tctx.ctx, w), w.params.get("TargetingFilter")


def _chain_attack(st: ChainState, task: "TaskSpec", tctx: TaskContext, node: dict[str, Any]) -> None:
    """``Attack`` @0x1003a0dcc: ``GetBloonsInRange(node, CutOffDistance)`` under the firing weapon's filter (camo
    filtered unless CanHitCamo, underground excluded unless the weapon's CanTargetUnderground, the weapon's
    TargetingFilter); the **last** candidate that is neither lit nor rung with the chain id wins; ProduceNoise from
    the line's last point; then NumJumps times {node.jumps -= 1; Path(target, node)}.

    [fix-chain] CONFIRMED filter (0x1003a0e0b-0x1003a0ef6): a local ``CBloonTargetingFilter`` is copy-constructed
    from the CWeapon's filter (weapon = task+0xd8, filter object weapon+0x1a8 -> +0x10: both STerm vectors copied,
    0x1003a0e2e / 0x1003a0e61); ``CWeaponTask::CanHitCamo`` false adds exclude term {2, 0x800 Camo, 1}
    (@0x1003a0ebd); the filter is installed as the bloon manager's +0x48 for ``CBloonManager::GetBloonsInRange``
    @0x100108af6 and reset to the manager's own (+0x50) after. The weapon filter carries IsUnderground (term 0x40,
    ``_chain_weapon_filter``), so every Attack hop skips underground bloons for every ChainTasks user in the data
    (Apprentice ChainLightning, Village EnergyBeacon, TrackPower_LightningBolts, Power/ChainLightning2: none sets
    CanTargetUnderground or TargetingFilter). The first bloon (``FireAt``) is the parent's target: no range query.
    Real trace (battles_tv mine Arena, tick 3385 slot 0): the 2/0 Lightning Bolt chain skips the bloons in the
    tunnels."""
    from bloonsim.engine.targeting import filter_accepts, rows_in_range

    if not st.owner_tower:  # no CWeapon (+0xd8 null, @0x1003a0de9): Terminate (vfunc +0x1b0, @0x1003a1054)
        st.alive = False
        return
    # [tv2-village] a sold tower does not null the task's weapon pointer: real trace (wattle_resorts Sandbox,
    # Energy Beacon 632 sold at tick 20404) - the chains fired 1 and 3 ticks before the sale attack on schedule and
    # linger their full 0.65 s (43 frames each, like every other chain), so Attack runs on without the tower.
    side = tctx.side
    b = side.bloons
    ug_ok, flt = _chain_weapon_filter(tctx)
    rows = rows_in_range(side, tctx.gd, tctx.ctx, node["x"], node["y"], float(task.params.get("CutOffDistance", 0.0)),
                         camo_ok=tctx.can_hit_camo, underground_ok=ug_ok)
    if flt and rows.size:
        rows = [r for r in rows if filter_accepts(side, tctx.gd, int(r), flt)]
    best = None
    for r in rows:
        r = int(r)
        bid = int(b.id[r])
        if bid in st.lit or st.chain_id in b.hit_ring.get(bid, ()):
            continue
        best = r
    if best is None:
        return
    end = (f32(float(b.x[best])), f32(float(b.y[best])))
    _chain_noise(st, tctx, node["lines"], st.lines[node["lines"]], end)
    for _ in range(int(task.params.get("NumJumps", 0))):
        node["jumps"] -= 1
        _chain_path(st, task, tctx, best, node, (0.0, 0.0))


@register("ChainTasks")
def chain_tasks(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] ``CChainWeaponTask::FireAt`` @0x1003a1632 (CONFIRMED, ES §5.6c): a new projectile id for the chain;
    no bloon -> nothing; ``Path(bloon, null, firePos)`` NumPersists times. Nodes are processed by the live kind
    "chain". ``chain_tasks_model`` is kept for experiments (None = this rule)."""
    from bloonsim.engine.targeting import row_of

    ctx = tctx.ctx
    model = ctx.unknowns.chain_tasks_model
    if model is not None and model != "binary":
        ctx.report_unimplemented(f"ChainTasks:{model}")
        return
    row = tctx.hit_row
    if row is None and tctx.target_bloon is not None:
        row = row_of(tctx.side, tctx.target_bloon)
    if row is None or not bool(tctx.side.bloons.alive[row]):
        return
    st = ChainState(id=ctx.new_id(), owner_tower=tctx.tower.id if tctx.tower is not None else 0,
                    owner_player=tctx.owner_player, task_ref=(tctx.ref, tctx.path),
                    origin=(f32(tctx.origin[0]), f32(tctx.origin[1])), chain_id=ctx.new_id(),
                    can_hit_camo=tctx.can_hit_camo, weapon_slot=tctx.weapon_slot,
                    modifier_snapshot=tctx.modifier_snapshot, spec=None if tctx.ref else task)
    for _ in range(int(task.params.get("NumPersists", 1))):
        _chain_path(st, task, tctx, row, None, st.origin)
    add_live_task(tctx.side, ctx, st)


@register_live("chain")
def live_chain(side, gd, ctx, st) -> None:  # noqa: ANN001
    """``CChainWeaponTask::Process`` @0x1003a17e0: state 0 - each node (front to back, including nodes appended
    during the pass) gets timer += dt; timer > 0.05 -> Attack, then the node is erased; no nodes left -> state 1.
    State 1: linger -= dt; 0 >= linger -> Terminate."""
    if st.state == 1:
        st.linger = float(F32(F32(st.linger) - F32(ctx.dt)))
        if F32(0.0) >= F32(st.linger):
            st.alive = False
        return
    task = _live_spec(gd, ctx, st)
    tctx = _ctx_from_live(side, gd, ctx, st)
    i = 0
    while i < len(st.nodes):
        node = st.nodes[i]
        node["timer"] = F32(F32(ctx.dt) + node["timer"])
        if node["timer"] > _CHAIN_NODE_DELAY:
            _chain_attack(st, task, tctx, node)
            del st.nodes[i]
            if not st.alive:
                return
            continue
        i += 1
    if not st.nodes:
        st.state = 1


@register("TimerFire")
def timer_fire(task: "TaskSpec", tctx: TaskContext) -> None:
    """[verify1] ``CTimerFireTask`` (ReadTask 0x1000b1d2b-0x1000b1f67, ctor @0x1004976d4, Process @0x100497b48): a
    float32 countdown. ``remaining`` = InitialTime if present, else TimeDelay (default 1.0). FireAt runs Process(0)
    at once; Process: ``remaining -= dt``; when ``0 >= remaining`` the children fire, then with ``Loops`` and a loop
    count (NumLoops, default 0) above 0 the count drops and ``remaining = TimeDelay`` (no remainder), else the task
    ends. So it fires 1 + NumLoops times. Real trace: MOAB Assassin's 0.1 s TimerFire fires on its 7th tick (the
    countdown reaches +3.7e-9 after six f32 steps), not the 6th of a count-up."""
    p = task.params
    loops = int(p.get("NumLoops", 0) or 0) if p.get("Loops") else 0
    dis = _disabled(task)
    idx = tuple(i for i in range(len(task.children)) if i not in dis)
    delay = f32(float(p.get("TimeDelay", 1.0)))
    remaining = f32(float(p["InitialTime"])) if p.get("InitialTime") is not None else delay
    st = _schedule(tctx, delay, idx, origin=tctx.origin, heading=tctx.heading, loops=1 + max(loops, 0),
                   elapsed=remaining, spec=task)
    st.kind = "timerfire"
    _timerfire_step(tctx.side, tctx.gd, tctx.ctx, st, 0.0)


@register("Effect")
def effect_with_tasks(task: "TaskSpec", tctx: TaskContext) -> None:
    """[tv2-engineer] ``CEffectTask`` with sub-tasks (only reached when the Effect has children; a childless Effect
    stays cosmetic). CONFIRMED: ReadJSON @0x1003b9b38 keeps ``Duration`` (+0x210) and the countdown (+0x214 =
    Duration), +0x251 = the key was present; the ctor (@0x1003b98d2) sets +0x255 = 1 and nothing clears it.
    ``Process`` @0x1003bb1d8: with +0x251 and Duration > 0: ``remaining -= dt``; ``0 >= remaining`` -> Terminate.
    ``Terminate`` @0x1003bb0a4 (+0x255 set): ConstructSubTasks (no filter: every child), each added to the task
    manager and fired at the effect's position (vfunc +0x108) with its bloon (+0x268) and the direction
    ``GetVector2FromAngle(sprite rotation (+0xbc) - 90 (@0x100b112f4), 1)``. FireAt @0x1003baabc sets the sprite
    rotation only with UseDirection (+0x252): ``RadToDeg(atan2(dir) wrapped to [0, 2pi)) + 90`` (@0x100b0f0cc), so
    the children get the fired direction back; otherwise rotation 0 and the direction is (cos, sin)(-90 deg) =
    (-4.4e-8, -1), i.e. up (a sentry is built 1 px above the RandomFire point: CCreateTowerTask::FireAt @0x1003b8a63
    places the tower at position + direction). The effect is fired at the parent's FireAt position (no ForcePosition
    / bloon-follow keys in the data) and first processed on the next tasks pass. Real trace (Engineer): the sentry
    appears 27 ticks (0.45 s) after the SpawnTurret shot, 1.0 above the drawn point; the foam puddle 18 ticks (0.3 s)
    after the foam lands.
    The sprite animation ends the effect too, whichever comes first (Process 0x1003bb2a9-0x1003bb31b, before the
    Duration test): FireAt plays it with ``PlayTill(StageLength - 0.005)`` (@0x1003baf4d, constant @0x100b1e9c4;
    PlaySpeed 1, not LoopForever);``CAnimationSystem::Process`` @0x100721df0 (state 4) adds ``dt * speed``
    and stops once ``time >= end`` (``PlaySpeed`` +0x244, ReadJSON @0x1003b9b38; another speed plays to the end
    without PlayTill: reported); then LoopCount (+0x24c, ctor default 1) drops and at 0 the effect terminates
    (a later loop replays to the full StageLength). Real trace: the Bloon Trap appears 12 ticks after the trap shot
    (animation 0.2 - 0.005 s) although its Duration 0.2 counts down on the 13th tick.
    ``data.sprite_sizes.EFFECT_STAGE_LENGTH`` holds the StageLength of the sprites used by Effects with sub-tasks;
    an effect with neither a known sprite nor a Duration fires nothing (reported)."""
    from bloonsim.data.sprite_sizes import EFFECT_STAGE_LENGTH

    p = task.params
    dur = p.get("Duration")
    has_dur = dur is not None and float(dur) > 0.0
    stage = EFFECT_STAGE_LENGTH.get(str(p.get("SpriteFile", "")))
    loop_forever = bool(p.get("LoopForever", False))
    if not has_dur and (stage is None or loop_forever):
        tctx.ctx.report_unimplemented("Effect:animation_end")
        return
    d = f32(float(dur)) if has_dur else f32(0.0)
    rot = 0.0
    if p.get("UseDirection"):
        dx, dy = fire_direction(tctx)
        rot = f32(_rad_to_deg(_wrap_0_2pi(_atan2(f32(dy), f32(dx)))) + 90.0)
    vx, vy = vector_from_angle(f32(f32(rot) + f32(-90.0)))
    h = math.atan2(float(vx), -float(vy))  # sim heading: 0 = up, clockwise
    pos = (float(tctx.origin[0]), float(tctx.origin[1]))
    st = _schedule(tctx, d, tuple(range(len(task.children))), origin=pos, heading=h, target_point=pos,
                   elapsed=d, spec=task)
    st.kind = "effect"
    st.child_dir = (float(vx), float(vy), h)
    st.effect = {"has_duration": has_dur, "anim_t": f32(0.0), "loops": int(p.get("LoopCount", 1)),
                 "stage": None if (stage is None or loop_forever or f32(float(p.get("PlaySpeed", 1.0))) != 1.0)
                 else f32(stage), "anim_end": None}
    if st.effect["stage"] is not None:
        st.effect["anim_end"] = f32(st.effect["stage"] + f32(-0.004999999888241291))
    elif stage is not None and not loop_forever:
        tctx.ctx.report_unknown("effect_animation_speed", str(p.get("PlaySpeed")))


@register_live("effect")
def live_effect(side, gd, ctx, st) -> None:  # noqa: ANN001
    """``CEffectTask::Process`` @0x1003bb1d8 for an Effect with sub-tasks (see :func:`effect_with_tasks`)."""
    if not st.alive:
        return
    e = st.effect
    if e["anim_end"] is not None and e["loops"] > 0:
        e["anim_t"] = f32(e["anim_t"] + f32(f32(ctx.dt) * f32(1.0)))
        if e["anim_t"] >= e["anim_end"]:
            e["loops"] -= 1
            if e["loops"] == 0:
                st.elapsed = 0.0
                _timerfire_step(side, gd, ctx, st, 0.0)  # Terminate: the sub-tasks fire
                return
            e["anim_t"] = f32(0.0)
            e["anim_end"] = e["stage"]  # replayed with PlayTill(StageLength)
    if e["has_duration"]:
        _timerfire_step(side, gd, ctx, st, ctx.dt)


@register_live("timerfire")
def live_timerfire(side, gd, ctx, task) -> None:  # noqa: ANN001
    """``CTimerFireTask::Process`` (see :func:`timer_fire`); ``elapsed`` holds the remaining countdown."""
    _timerfire_step(side, gd, ctx, task, ctx.dt)


def _timerfire_step(side, gd, ctx, task, dt: float) -> None:  # noqa: ANN001
    if not task.alive:
        return
    task.elapsed = f32(task.elapsed - f32(dt))
    if not 0.0 >= task.elapsed:
        return
    task.elapsed = 0.0
    from bloonsim.engine.targeting import row_of

    spec = _live_spec(gd, ctx, task)
    tctx = _ctx_from_live(side, gd, ctx, task)
    tctx.origin = task.origin
    tctx.heading = task.heading
    tctx.target_bloon = task.target_bloon
    tctx.target_point = task.target_point
    tctx.extra["underground_ok"] = task.underground_ok
    if task.child_dir is not None:
        tctx.extra["dir"] = task.child_dir
    if task.hit_bloon is not None:
        r = row_of(side, task.hit_bloon)
        tctx.hit_row = r if r is not None and bool(side.bloons.alive[r]) else None
    run_children(spec, tctx, task.indices)
    if task.loops_left > 1:
        task.loops_left -= 1
        task.elapsed = task.delay
    else:
        task.alive = False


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


_LEHMER_UNIT = F32(4.656612873077393e-10)  # @0x100b15710


def _lehmer_u(st: dict[str, Any]) -> np.float32:
    from bloonsim.rng import lehmer16807_next

    st["lehmer"] = lehmer16807_next(st["lehmer"])
    return F32(F32(st["lehmer"]) * _LEHMER_UNIT)


def _lerp(a: Any, b: Any, t: Any) -> np.float32:
    """``MATHS::lerp`` @0x1007db145: a + (b - a) * t (float32)."""
    return F32(F32(F32(F32(b) - F32(a)) * F32(t)) + F32(a))


def _random_point(st: dict[str, Any], max_r: np.float32, p: dict[str, Any]) -> tuple[np.float32, np.float32]:
    """``CRandomFireTask::GenerateRandomPoint`` @0x10041beca: angle = lerp(0, 359, u) degrees; radius =
    (FireFullRange ? maxR : float(x mod (int)maxR)) + MinimumRange, x a second Lehmer step; returns
    (cos a, sin a) * |radius|."""
    from bloonsim.rng import lehmer16807_next

    ang = _lerp(0.0, 359.0, _lehmer_u(st))
    if st["full_range"]:
        base = F32(max_r)
    else:
        st["lehmer"] = lehmer16807_next(st["lehmer"])
        m = int(F32(max_r))
        base = F32(st["lehmer"] % m) if m > 0 else F32(0.0)  # divl by 0 would fault in the game
    r = F32(base + F32(float(p.get("MinimumRange", 0.0) or 0.0)))
    rad = F32(F32(ang * F32(math.pi)) / F32(180.0))
    rr = F32(math.sqrt(float(F32(r * r))))
    return F32(F32(math.cos(float(rad))) * rr), F32(F32(math.sin(float(rad))) * rr)


def _find_nearest_path(tctx: TaskContext, x: float, y: float, tol: float = 15.0) -> tuple[float, float] | None:
    """``CPathManager::FindNearestPath`` @0x100241e8c (tolerance 15, skip underground) + ``CPath::Move``: per path
    (map order), ``GetNearestPointOnPath`` @0x10023fd7c (closest point on each non-underground segment, later
    segment wins ties); a path is taken when tol > its distance (tol then shrinks). Returns the position at the
    nearest point's distance along the path. Routes are the simulator's ``side_routes`` in start-node order
    (INFERRED to match the path map order)."""
    from bloonsim.engine.bloons import field_routes
    from bloonsim.engine.paths import closest_point_on_line

    try:
        routes = field_routes(tctx.side, tctx.gd, tctx.ctx)
    except (NotImplementedError, KeyError, AttributeError):
        tctx.ctx.report_unimplemented("RandomFire:path_mask")
        return None
    px, py = F32(x), F32(y)
    best_tol = F32(tol)
    found = None
    for key in sorted(routes):
        rt = routes[key]
        n = len(rt.cum)
        best_d2 = F32(3.4028234663852886e38)
        along = None
        for i in range(n - 1):
            c0, c1 = rt.cum[i], rt.cum[i + 1]
            if c1 == c0 and (rt.xs[i] != rt.xs[i + 1] or rt.ys[i] != rt.ys[i + 1]):
                continue  # teleport gap
            if rt.underground and bool(rt.underground_mask(np.array([c0], dtype=np.float32))[0]):
                continue
            ax, ay, bx, by = rt.xs[i], rt.ys[i], rt.xs[i + 1], rt.ys[i + 1]
            dx, dy = F32(bx - ax), F32(by - ay)
            ll = F32(F32(dx * dx) + F32(dy * dy))
            cx, cy = (F32(v) for v in closest_point_on_line(float(ax), float(ay), float(bx), float(by), float(px),
                                                            float(py)))
            ex, ey = F32(cx - px), F32(cy - py)
            d2 = F32(F32(ex * ex) + F32(ey * ey))
            if best_d2 >= d2:
                best_d2 = d2
                seg = F32(math.sqrt(float(ll)))
                qx, qy = F32(cx - ax), F32(cy - ay)
                part = F32(math.sqrt(float(F32(F32(qx * qx) + F32(qy * qy)))))  # mulss, not a power
                frac = F32(part / seg) if seg != 0 else F32(0.0)
                along = _lerp(c0, c1, frac)
        if along is None:
            continue
        dist = F32(math.sqrt(float(best_d2)))
        if best_tol > dist:
            best_tol = dist
            found = rt.position_at(float(along))
    return found


@dataclass(slots=True)
class RandomFireState:
    """[WS9] A ``CRandomFireTask`` waiting for its WaitTimeRange delay (ES §5.6d)."""

    id: int
    owner_tower: int
    owner_player: int
    task_ref: tuple[Any, ...]
    origin: tuple[float, float]
    rf: dict[str, Any]
    wait: float = 0.0
    target_bloon: int | None = None
    can_hit_camo: bool = False
    weapon_slot: int | None = None
    modifier_snapshot: tuple[Any, ...] = ()
    kind: str = "randomfire"
    alive: bool = True
    remove_on_round_end: bool = False
    spec: Any = None
    #: [tv2-farm] the owner's TowerState after it was sold/removed: the task keeps a counted reference to its user
    #: tower (CWeaponTask::SetUserTower @0x100498c14 -> CBaseTower::AddRef), so a pending RandomFire still fires
    #: from it, draws from its RNG and its pickups keep its id (engine.towers.remove_tower sets this)
    user_tower: Any = None


def _random_fire_sub_tasks(task: "TaskSpec", tctx: TaskContext, rf: dict[str, Any],
                           origin: tuple[float, float]) -> None:
    """``CRandomFireTask::FireSubTasks`` @0x10041c10a."""
    from bloonsim.engine.targeting import heading_to

    p = task.params
    rng = F32(float(p.get("Range", 10.0)))
    if p.get("UseRangeModifier"):
        rng = F32(snap_value(tctx.modifier_snapshot, "TargetRange", float(rng)))
    max_r = F32(rng + F32(-15.0))
    ox, oy = F32(origin[0]), F32(origin[1])
    off = _random_point(rf, max_r, p)
    tower = tctx.tower
    if rf["path_only"]:
        hit = _find_nearest_path(tctx, F32(off[0] + ox), F32(off[1] + oy))
        tries = 1
        while hit is None and tries <= 101:
            off = _random_point(rf, max_r, p)
            hit = _find_nearest_path(tctx, F32(off[0] + ox), F32(off[1] + oy))
            tries += 1
        if hit is not None:
            off = (F32(F32(hit[0]) - ox), F32(F32(hit[1]) - oy))
            # SetPreviousTargetPosition only when the firing weapon is not ManuallyFired (weapon +0xf7, FireSubTasks @0x10041c10a):
            # the Spike Storm ability's spikes leave the remembered point alone
            w = None
            if tower is not None and tctx.weapon_slot is not None:
                from bloonsim.engine.towers import spec as tower_spec

                w = tower_spec(tctx.gd, tower, _policy(tctx.ctx)).weapon(tctx.weapon_slot)
            if tower is not None and not (w is not None and w.params.get("ManuallyFired")):
                tower.flags["prev_target_pos"] = (float(off[0]), float(off[1]))
        else:
            prev = tower.flags.get("prev_target_pos") if tower is not None else None
            if prev is not None and F32(prev[0]) != F32(-1.0):
                stream = tctx.ctx.ms.rng.get(f"side{tctx.side.index}.libc_rand")
                jx = stream.randbelow(10) - 5  # rand() % 10 - 5 (@0x10041c3aa)
                jy = stream.randbelow(10) - 5
                off = (F32(F32(prev[0]) + F32(jx)), F32(F32(prev[1]) + F32(jy)))
    elif rf["place_only"]:
        place_type = p.get("PlacementTowerType")
        ok = _placement_ok(tctx, float(F32(off[0] + ox)), float(F32(off[1] + oy)), place_type)
        tries = 0
        while not ok and tries < 30:
            off = _random_point(rf, max_r, p)
            ok = _placement_ok(tctx, float(F32(off[0] + ox)), float(F32(off[1] + oy)), place_type)
            tries += 1
    # the point is origin + offset on the WORLD float32 grid (the game's positions are world coordinates)
    from bloonsim.engine.targeting import field_origin
    from bloonsim.engine.weapons import _world_add

    wo = field_origin(tctx.side)
    px, py = float(_world_add(ox, off[0], wo[0])), float(_world_add(oy, off[1], wo[1]))
    dis = _disabled(task)
    idx = tuple(i for i in range(len(task.children)) if i not in dis)
    tb = rf.get("target_bloon")
    if p.get("TargetIsWeaponTaskOrigin"):
        run_children(task, tctx, idx, origin=(px, py), target_point=(px, py), target_bloon=tb)
    else:
        h = heading_to(float(ox), float(oy), px, py) if (px, py) != (float(ox), float(oy)) else tctx.heading
        # [tv2-farm] CONFIRMED 0x10041c4be-0x10041c4c9: each child gets FireAt(origin, dir = the random offset itself)
        # (not target - origin, which differs by float32 rounding); read through projectiles.fire_direction
        extra = dict(tctx.extra or {})
        extra["dir"] = (float(off[0]), float(off[1]), h)
        run_children(task, tctx, idx, origin=(float(ox), float(oy)), heading=h, target_point=(px, py),
                     target_bloon=tb, extra=extra)


@register("RandomFire")
def random_fire(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] ``CRandomFireTask::FireAt`` @0x10041bfe8 (CONFIRMED, ES §5.6d): one MINSTD step of the owning tower's RNG
    seeds the task's Lehmer-16807 generator (0 -> 1); one Lehmer draw gives wait = lerp(WaitMin, WaitMax, u);
    FireFullRange is cleared when OnlyTargetPathLocations is set; wait <= 0 -> FireSubTasks at the FireAt position
    now, else a live "randomfire" task counts the wait down. ``random_fire_model`` is kept for experiments
    (None = this rule)."""
    ctx = tctx.ctx
    model = ctx.unknowns.random_fire_model
    if model is not None and model != "binary":
        ctx.report_unimplemented(f"RandomFire:{model}")
        return
    p = task.params
    seed = tower_rng_next(tctx)
    seed = 1 if seed is None else seed
    rf = {"lehmer": seed + (1 if seed < 1 else 0), "path_only": bool(p.get("OnlyTargetPathLocations")),
          "place_only": bool(p.get("OnlyTargetPlacementLocations")),
          "full_range": bool(p.get("FireFullRange", False)), "target_bloon": tctx.target_bloon}
    w = p.get("WaitTimeRange") or (0.0, 0.0)
    wait = _lerp(float(w[0]), float(w[1]) if len(w) > 1 else 0.0, _lehmer_u(rf))
    if rf["full_range"] and rf["path_only"]:
        rf["full_range"] = False
    if F32(0.0) >= wait:
        _random_fire_sub_tasks(task, tctx, rf, (float(tctx.origin[0]), float(tctx.origin[1])))
        return
    st = RandomFireState(id=ctx.new_id(), owner_tower=tctx.tower.id if tctx.tower is not None else 0,
                         owner_player=tctx.owner_player, task_ref=(tctx.ref, tctx.path),
                         origin=(float(tctx.origin[0]), float(tctx.origin[1])), rf=rf, wait=float(wait),
                         target_bloon=tctx.target_bloon, can_hit_camo=tctx.can_hit_camo,
                         weapon_slot=tctx.weapon_slot, modifier_snapshot=tctx.modifier_snapshot,
                         spec=None if tctx.ref else task)
    add_live_task(tctx.side, ctx, st)


@register_live("randomfire")
def live_random_fire(side, gd, ctx, st) -> None:  # noqa: ANN001
    """``CRandomFireTask::Process`` @0x10041c562: wait > 0 -> wait -= dt, and when it reaches <= 0 the origin becomes
    the user tower's current position; a later Process with wait <= 0 runs FireSubTasks and terminates."""
    if F32(st.wait) > F32(0.0):
        st.wait = float(F32(F32(st.wait) - F32(ctx.dt)))
        if F32(0.0) >= F32(st.wait):
            tw = (side.towers.get(st.owner_tower) if st.owner_tower else None) or st.user_tower
            if tw is not None:
                st.origin = (float(tw.x), float(tw.y))
        return
    task = _live_spec(gd, ctx, st)
    tctx = _ctx_from_live(side, gd, ctx, st)
    if tctx.tower is None and st.user_tower is not None:
        tctx.tower = st.user_tower  # [tv2-farm] sold owner (see RandomFireState.user_tower)
    tctx.target_bloon = st.target_bloon
    _random_fire_sub_tasks(task, tctx, st.rf, st.origin)
    st.alive = False


@register("RayIntersect")
def ray_intersect(task: "TaskSpec", tctx: TaskContext) -> None:
    """Ray of Doom (UNKNOWN geometry; ``UnknownsConfig.ray_intersect_model``)."""
    from bloonsim.engine.projectiles import _segment_hits
    from bloonsim.engine.targeting import bloon_static, get_grid

    ctx = tctx.ctx
    model = ctx.unknowns.ray_intersect_model
    if model is None:
        model = "binary_geometry"  # [RE-BLOONS] radius CONFIRMED (engine.bloons.ray_radius)
    if model not in ("segment_to_edge", "binary_geometry"):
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
    if model == "binary_geometry":
        # [WS9] CRayIntersectTask (ES §5.6e): R = Mod.TargetRange(weapon TargetRange); candidates =
        # GetBloonsInRange(firePos, R) with no camo filter, underground skipped; segment firePos -> firePos + dir*R;
        # a bloon is hit when the segment meets its circle (every hit, no limit). [RE-BLOONS] CONFIRMED radius
        # (FireAt @0x10042e2fd-0x10042e3bb): (GetMaxXY - GetMinXY).y of the bloon + (-20 MOAB-class | -3), see
        # engine.bloons.ray_radius (file Radius only if the sprite scene is unknown).
        from bloonsim.engine.bloons import ray_radius
        from bloonsim.engine.tasks import weapon_of_ref
        from bloonsim.engine.targeting import rows_in_range
        from bloonsim.engine.weapons import weapon_range

        try:
            spec = weapon_of_ref(tctx.gd, tctx.ref) if tctx.ref else None
        except KeyError:
            spec = None
        rr = float(spec.params.get("TargetRange", 0.0)) if spec is not None else 0.0
        if spec is not None and tctx.tower is not None:
            rr = float(weapon_range(tctx.tower, spec))
        rows = rows_in_range(side, tctx.gd, ctx, ox, oy, rr, camo_ok=True, underground_ok=False)
        if rows.size == 0:
            return
        b = side.bloons
        st = bloon_static(tctx.gd)
        ex, ey = ox + dx * rr, oy + dy * rr
        names = tctx.gd.bloon_order
        rad = np.zeros(rows.size, dtype=np.float32)
        for j, r in enumerate(rows.tolist()):
            v = ray_radius(tctx.gd, names[int(b.type_idx[r])], float(b.y[r]), float(b.health[r]),
                           float(b.max_health[r]))
            rad[j] = float(st.radius[b.type_idx[r]]) if v is None else v
        hit = _segment_hits(b.x[rows], b.y[rows], ox, oy, ex, ey, rad)
        for r in rows[hit]:
            r = int(r)
            run_children(task, tctx, None, hit_row=r, target_bloon=int(b.id[r]), origin=_bloon_pos(tctx, r))
        return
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
