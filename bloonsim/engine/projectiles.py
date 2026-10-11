"""Projectiles as live tasks: collide first, then move (ES §5.1-5.4, CONFIRMED unless noted).  [WS3]

Per tick (``CProjectile::Process``, run from the TASKS phase):
1. Drop the target if it is popped.
2. **Collide** at the current position, plus the swept segment back to ``prev`` (``CBloonManager::HandleCollision``).
3. ``prev = pos``. 4. Move (movement type). 5. Spin (cosmetic).
6. ``elapsed += dt``; ``elapsed > Mod.ProjectileLifetime(LimitedDuration)`` -> terminate (strict ``>``).
A new projectile's ``prev`` is its spawn point, so its first test (next tick) is a zero-length sweep there.

Collision:
* Broad phase: 24x16 grid, cells x-major, distance-sorted lists, MOAB overflow list last. The scan stops when
  the projectile is dead or out of pierce.
* Rejections: CollisionType None; popped/inactive/underground bloons; camo without ``CanHitCamo``;
  ``CollidesOnlyWithTarget`` with a different target; a matching ignore-status mask.
* The test: ``d^2 <= (rProj + rBloon)^2``, else segment-vs-circle with the bloon radius only (HitAddon unused).
* Once: a non-MOAB bloon keeps the projectile id in its 20-entry ring; for MOAB-class bloons the projectile keeps
  them in its own hit list; ancestors are checked too. Continual: no memory, so a bloon is hit every tick.
  Every clone (e.g. each MultiFire dart) gets a fresh id.
* On a hit: return if pierce == 0, or if ``OnlyCollidePastCutOff`` and the projectile has not landed. Run the
  collision sub-tasks immediately (damage now, pop next tick). Then ``pierce -= 1`` (unless -1), **even if the
  hit did nothing**. If the bloon is Lead or frozen and immune to a non-Juggernaut damage type: ``pierce = 0``.
  pierce <= 0 -> terminate if ``TerminateOnZeroPersists`` (default true).
* Pierce at fire time: ``trunc(p*a + b)`` per modifier, then ``max(p, 1)``.
* Movement: Forward (``SpeedDecay`` once per tick; KeepOnScreen reflects), Target (homing; TurnSpeed*dt
  degrees), GoToTarget (nearest next bloon within ``NextTargetRange``, strict <), MotionCurve (each loop gets a
  new id), RotateAroundTower. ReturnToSender/MoveToTouch: ``UnknownsConfig.return_to_sender_movement``.
* Spread: ``angle += r*Spread/2^31 - Spread/2``, with ``r`` from the firing tower's RNG.

WS3 implementation choices (each INFERRED or a knob; none is ES-confirmed):
* Child-task lists: on hit = ``TasksToProcessOnCollision`` (default: every child); on terminate =
  ``TasksToProcessOnTerminate`` (default: none, except CollisionType None, whose payload is every child);
  ``DisabledTasks`` never run. Every termination (pierce, cutoff, lifetime, end of curve) runs the terminate
  list once; round-end removal is silent (``engine.tasks.on_round_end``).
* The hit memory is recorded only when the hit is accepted (after the pierce / landed checks).
* The bounce damage type is that of the first ``Damage`` task in the on-hit list (none -> no bounce).
* Forward/Target: at ``CutOffDistance`` the projectile "lands" (``OnlyCollidePastCutOff``); without
  ``TerminateOnCutOffEnd`` (default true) it then stops moving. CollisionType None fires its payload there.
* MotionCurve: the curve frame is the launch heading + ``AngleOffset`` (radians); local +x = heading, local +y =
  90 degrees clockwise on screen. Scaling: ``UnknownsConfig.motion_curve_scale``. At the curve end:
  ``TerminateAtEndOfCurve`` -> terminate; ``OnlyCollidePastCutOff`` -> land and stay (Spike Factory piles);
  otherwise loop with a new projectile id.
* ReturnToSender ([WS4b], traced: ES §5.8): at fire the target is locked; ``StartOnTarget`` puts the projectile on
  its target and runs the on-hit list on it at once, then it returns along a fixed direction at ``ReturnSpeed``
  pulling the bloon by the same step, and terminates once it passed its spawn point; the terminate list runs on the
  carried bloon (Bloonchipper). MoveToTouch (not traced) uses the same model and reports
  ``return_to_sender_movement``.
* A projectile normally finds its TaskSpec through ``task_ref`` (``engine.tasks.lookup_task``). When the firing
  context carries no reference (``tctx.ref == ()``, e.g. WS4's power agents such as Red Hot Spikes), the frozen
  TaskSpec is kept in ``private["task"]`` instead (plain data; it pickles and digests with the state).
* ``private`` keys: ``task, radius, collision, on_hit, on_term, dmg_type, only_target, ignore_status, filter,
  underground_ok, lifetime, terminate_on_zero, remove_on_round_end, terminate_on_tower_removed,
  only_past_cutoff, payload_fired, mv`` (movement-specific dict).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from bloonsim import constants as C
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.engine.tasks import TaskContext

F32 = np.float32
ONCE, CONTINUAL, NONE = C.COLLISION_TYPES["Once"], C.COLLISION_TYPES["Continual"], C.COLLISION_TYPES["None"]
_TWO31 = float(2**31)


@dataclass(slots=True)
class ProjectileState:
    id: int  # projectile id (fresh per clone / per motion-curve loop)
    owner_tower: int  # tower id (0 for untied power projectiles)
    owner_player: int
    task_ref: tuple[Any, ...]  # (resolved tower key or power, weapon slot, task index path) -> TaskSpec
    x: float  # float32
    y: float
    prev_x: float
    prev_y: float
    heading: float  # radians
    speed: float
    kind: str = "projectile"
    alive: bool = True
    travelled: float = 0.0
    elapsed: float = 0.0
    pierce_left: int = 1  # -1 = infinite
    landed: bool = False  # OnlyCollidePastCutOff
    target_bloon: int | None = None
    can_hit_camo: bool = False
    hit_moabs: list[int] = field(default_factory=list)  # MOAB-class bloons hit (Once)
    modifier_snapshot: tuple[Any, ...] = ()  # the tower's modifier stack at fire time
    private: dict[str, Any] = field(default_factory=dict)  # movement-specific state (curve t, bounce count ...)


# ----------------------------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------------------------


def _policy(ctx: "StepContext") -> Any:
    pol = ctx.scratch.get("policy")
    if pol is None:
        from bloonsim.data.upgrades import ResolutionPolicy

        pol = ResolutionPolicy.from_unknowns(ctx.unknowns)
        ctx.scratch["policy"] = pol
    return pol


def task_of(gd: "GameData", ctx: "StepContext", p: ProjectileState) -> "TaskSpec":
    from bloonsim.engine.tasks import lookup_task

    embedded = p.private.get("task")
    if embedded is not None:
        return embedded
    ref, path = p.task_ref
    return lookup_task(gd, ref, path, _policy(ctx))


def tower_rng_next(tctx: "TaskContext") -> int | None:
    """One MINSTD step of the firing tower's RNG (ES §7.1); None when there is no tower."""
    from bloonsim.rng import minstd_next

    t = tctx.tower
    if t is None:
        tctx.ctx.report_unknown("tower_rng_without_tower", "random draw requested by a task without a tower")
        return None
    t.rng_state = minstd_next(t.rng_state)
    return t.rng_state


def _child_lists(task: "TaskSpec") -> tuple[tuple[int, ...], tuple[int, ...]]:
    p = task.params
    n = len(task.children)
    disabled = set(p.get("DisabledTasks") or ())
    coll = C.COLLISION_TYPES.get(p.get("CollisionType", "Once"), ONCE)
    on_hit = p.get("TasksToProcessOnCollision")
    on_hit = tuple(range(n)) if on_hit is None else tuple(on_hit)
    on_term = p.get("TasksToProcessOnTerminate")
    if on_term is None:
        on_term = tuple(range(n)) if coll == NONE and p.get("TasksToProcessOnCollision") is None else ()
    on_hit = tuple(i for i in on_hit if i not in disabled and 0 <= i < n)
    on_term = tuple(i for i in on_term if i not in disabled and 0 <= i < n)
    return on_hit, on_term


def _first_damage_type(task: "TaskSpec", on_hit: tuple[int, ...]) -> str | None:
    for i in on_hit:
        c = task.children[i]
        if c.type == "Damage":
            return c.params.get("DamageType", "")
    return None


def _damage_types(task: "TaskSpec", on_hit: tuple[int, ...]) -> tuple[str, ...]:
    """[WS9] Every ApplyDamage collision task: ``CProjectile::OnCollision`` runs ``TaskCanDamageBloon`` @0x10041ab04 on
    each of them (task kind +0x130 == 2)."""
    return tuple(task.children[i].params.get("DamageType", "") for i in on_hit if task.children[i].type == "Damage")


# ----------------------------------------------------------------------------------------------------------
# spawn
# ----------------------------------------------------------------------------------------------------------


def spawn_projectile(side: "SideState", gd: "GameData", ctx: "StepContext", task: "TaskSpec",
                     **kw: Any) -> ProjectileState:
    """Create a projectile from a ``Projectile``/``Harpoon`` task (``CProjectile::FireAt``).

    Keyword arguments: ``tctx`` (TaskContext of the firing task, required), ``heading`` (radians; default
    ``tctx.heading``), ``origin`` (default ``tctx.origin``). The projectile is inserted with
    ``engine.tasks.add_live_task`` (pending during the TASKS pass)."""
    from bloonsim.engine.tasks import add_live_task, snap_value
    from bloonsim.engine.targeting import heading_to, row_of

    tctx: "TaskContext" = kw["tctx"]
    params = task.params
    x, y = kw.get("origin", tctx.origin)
    x, y = f32(x), f32(y)
    heading = kw.get("heading")
    if heading is None:
        heading = tctx.heading
    if heading is None and tctx.target_point is not None:
        heading = heading_to(x, y, *tctx.target_point)
    if heading is None:
        heading = 0.0
    # Spread, then the cosmetic random orientation (both advance the tower RNG; ES §5.2, §7.1).
    spread = params.get("SpreadAngle")
    if spread:
        r = tower_rng_next(tctx)
        if r is not None:
            s = float(spread)
            deg = f32(f32(f32(float(r) * s) / _TWO31) - f32(s / 2.0))
            heading = heading + math.radians(deg)
    if params.get("HasRandomOrientation"):
        tower_rng_next(tctx)
    # Pierce. [WS9] CProjectile::FireAt @0x10041a06c: if pierce != -1 and !ForcePersists: pierce =
    # CalculatePoppingPower(pierce) (modifiers, then max(p, 1)); ForcePersists keeps NumPersists verbatim.
    n = int(params.get("NumPersists", 1))
    if n != -1:
        force = bool(params.get("ForcePersists")) and ctx.unknowns.force_persists_meaning == "ignore_popping_power"
        if not force:
            n = int(snap_value(tctx.modifier_snapshot, "PoppingPower", n))
            n = max(n, 1)
    # Radius.
    radius = params.get("Radius")
    if radius is None:
        # CONFIRMED (CWeaponFactory::ReadTask 0x1000b61d1-0x1000b6241): GraphicName frame height / 2, else 5.0.
        rad = ctx.unknowns.projectile_default_radius
        if rad is None:
            from bloonsim.data.sprites import NO_SPRITE_RADIUS, default_projectile_radius

            rad = default_projectile_radius(params)
            if rad is None:
                ctx.report_unknown("projectile_default_radius",
                                   f"GraphicName {params.get('GraphicName')!r} not in the frame table -> 5.0")
                rad = NO_SPRITE_RADIUS
        radius = rad
    on_hit, on_term = _child_lists(task)
    coll = C.COLLISION_TYPES.get(params.get("CollisionType", "Once"), ONCE)
    lifetime = None
    if params.get("HasLimitedDuration", "LimitedDuration" in params) and "LimitedDuration" in params:
        lifetime = f32(snap_value(tctx.modifier_snapshot, "ProjectileLifetime", float(params["LimitedDuration"])))
    mv = dict(params.get("Movement") or {})
    mtype = mv.get("Type")
    speed = f32(float(mv.get("Speed", 0.0))) if mtype in ("Forward", "Target", "GoToTarget", "ReturnToSender") else 0.0
    tower = tctx.tower
    weapon_slot = tctx.weapon_slot
    underground_ok = bool(tctx.extra.get("underground_ok", False))
    p = ProjectileState(
        id=ctx.new_id(),
        owner_tower=tower.id if tower is not None else 0,
        owner_player=tctx.owner_player,
        task_ref=(tctx.ref, tctx.path),
        x=x, y=y, prev_x=x, prev_y=y,
        heading=float(heading),
        speed=speed,
        pierce_left=n,
        target_bloon=tctx.target_bloon,
        can_hit_camo=tctx.can_hit_camo,
        modifier_snapshot=tctx.modifier_snapshot,
    )
    pr = p.private
    if not tctx.ref:
        # The caller gave no task reference (e.g. WS4's power agents): keep the (frozen, plain-data) TaskSpec.
        pr["task"] = task
    pr["radius"] = f32(float(radius))
    pr["collision"] = coll
    pr["on_hit"] = on_hit
    pr["on_term"] = on_term
    pr["dmg_type"] = _first_damage_type(task, on_hit)
    pr["dmg_types"] = _damage_types(task, on_hit)
    pr["only_target"] = bool(params.get("CollidesOnlyWithTarget", False))
    pr["ignore_status"] = tuple(params.get("IgnoreStatusEffect") or ())
    pr["filter"] = params.get("TargetingFilter")
    pr["underground_ok"] = underground_ok
    pr["lifetime"] = lifetime
    pr["terminate_on_zero"] = bool(params.get("TerminateOnZeroPersists", True))
    # [WS9] CONFIRMED: both CProjectile constructors set RemoveOnRoundEnd (+0x299) = false (ES §5.1a)
    pr["remove_on_round_end"] = bool(params.get("RemoveOnRoundEnd", False))
    pr["grows_on_round_end"] = bool(params.get("GrowsOnRoundEnd", False))
    pr["term_tasks_only_at_zero"] = bool(params.get("OnlyFireTerminateTasksOnZeroPersists", False))
    pr["terminate_on_tower_removed"] = bool(params.get("TerminateOnTowerRemoved", False))
    pr["only_past_cutoff"] = bool(params.get("OnlyCollidePastCutOff", False))
    pr["weapon_slot"] = weapon_slot
    m: dict[str, Any] = {"type": mtype}
    pr["mv"] = m
    if mtype == "Forward":
        if "Direction" in mv:
            d = mv["Direction"]
            p.heading = math.atan2(float(d[0]), -float(d[1]))
    elif mtype == "Target":
        pass
    elif mtype == "GoToTarget":
        # [WS9] CGoToTargetMovement ctor @0x1003f96dc zeroes the point; OnWeaponFired @0x1003f9aca sets it to the
        # fired-at bloon's position and arms OnCollision (bloon manager pointer) only when a bloon is given. The
        # target point argument is ignored (CONFIRMED, ES §5.6a).
        m["point"] = (0.0, 0.0)
        m["armed"] = False
        if tctx.target_bloon is not None:
            r = row_of(side, tctx.target_bloon)
            if r is not None:
                m["point"] = (f32(float(side.bloons.x[r])), f32(float(side.bloons.y[r])))
                m["armed"] = True
    elif mtype == "MotionCurve":
        _init_curve(ctx, p, mv, tctx)
    elif mtype == "RotateAroundTower":
        cx, cy = (tower.x, tower.y) if tower is not None else (x, y)
        m["center"] = (f32(cx), f32(cy))
        m["angle"] = f32(float(mv.get("InitialAngle", 0.0)))
        m["turned"] = 0.0
        off = float(mv.get("Offset", 0.0))
        a = math.radians(m["angle"])
        p.x = f32(cx + off * math.sin(a))
        p.y = f32(cy - off * math.cos(a))
        p.prev_x, p.prev_y = p.x, p.y
    elif mtype in ("ReturnToSender", "MoveToTouch"):
        if mtype == "MoveToTouch" and ctx.unknowns.return_to_sender_movement is None:
            ctx.report_unknown("return_to_sender_movement", "MoveToTouch -> ReturnToSender model")
        _rts_fire(side, gd, ctx, p, task, mv, tctx)
    elif mtype is not None:
        ctx.report_unimplemented(f"movement:{mtype}")
    add_live_task(side, ctx, p)
    return p


# ----------------------------------------------------------------------------------------------------------
# per tick
# ----------------------------------------------------------------------------------------------------------


def process_projectile(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState) -> None:
    """Live-task processor for kind "projectile" (registered in engine.tasks)."""
    from bloonsim.engine.targeting import row_of

    task = task_of(gd, ctx, p)
    b = side.bloons
    # 1. drop the target if it is popped
    if p.target_bloon is not None:
        r = row_of(side, p.target_bloon)
        if r is None or not bool(b.alive[r]) or bool(b.popped[r]):
            p.target_bloon = None
    # 2. collide
    _collide(side, gd, ctx, p, task)
    if not p.alive:
        return
    # 3. prev = pos ; 4. move
    p.prev_x, p.prev_y = p.x, p.y
    _move(side, gd, ctx, p, task)
    if not p.alive:
        return
    # 6. lifetime (strict >)
    p.elapsed = f32(p.elapsed + ctx.dt)
    lt = p.private.get("lifetime")
    if lt is not None and p.elapsed > lt:
        terminate(side, gd, ctx, p, task)


def on_round_ended(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState) -> None:
    """[WS9] ``CProjectile::HandleEvent(CRoundEndedEvent)`` @0x100419f20 (CONFIRMED, ES §5.1a). Only projectiles with
    RemoveOnRoundEnd or GrowsOnRoundEnd listen (``FireAt`` @0x10041a0bd). Grows: pierce += AmountToGrow, capped at
    MaxGrowth (unsigned compare). Then pierce > 0: Terminate if RemoveOnRoundEnd; pierce <= 0 (incl. -1): Terminate
    if TerminateOnZeroPersists or RemoveOnRoundEnd. ``Terminate`` runs the terminate tasks (not silent)."""
    pr = p.private
    remove = bool(pr.get("remove_on_round_end"))
    grows = bool(pr.get("grows_on_round_end"))
    if not (remove or grows) or not p.alive:
        return
    task = task_of(gd, ctx, p)
    if grows:
        params = task.params
        n = (p.pierce_left + int(params.get("AmountToGrow", 0))) & 0xFFFFFFFF
        mx = int(params.get("MaxGrowth", 0)) & 0xFFFFFFFF
        if n > mx:
            n = mx
        p.pierce_left = n - (1 << 32) if n >= (1 << 31) else n
    if p.pierce_left > 0:
        if remove:
            terminate(side, gd, ctx, p, task)
    elif pr.get("terminate_on_zero") or remove:
        terminate(side, gd, ctx, p, task)


def terminate(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState,
              task: "TaskSpec | None" = None, *, run_tasks: bool = True) -> None:
    """``CProjectile::Terminate``: dies and runs the on-terminate child tasks once (at its position)."""
    if not p.alive:
        return
    p.alive = False
    if not run_tasks or p.private.get("payload_fired"):
        return
    if p.private.get("term_tasks_only_at_zero") and p.pierce_left != 0:
        return  # [WS9] CProjectile::Terminate @0x10041acea: OnlyFireTerminateTasksOnZeroPersists and pierce != 0
    on_term = p.private.get("on_term") or ()
    if not on_term:
        return
    if task is None:
        task = task_of(gd, ctx, p)
    hit_row = None
    carried = p.private["mv"].get("carried")
    if carried is not None:
        from bloonsim.engine.targeting import row_of

        r = row_of(side, carried)
        if r is not None and bool(side.bloons.alive[r]):
            hit_row = r
    p.private["payload_fired"] = True
    _run_children(side, gd, ctx, p, task, on_term, hit_row=hit_row, at=(p.x, p.y))


def _run_children(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, task: "TaskSpec",
                  indices: tuple[int, ...], *, hit_row: int | None, at: tuple[float, float]) -> None:
    from bloonsim.engine.tasks import TaskContext, run_task

    ref, path = p.task_ref
    tower = side.towers.get(p.owner_tower) if p.owner_tower else None
    target_bloon = int(side.bloons.id[hit_row]) if hit_row is not None else p.target_bloon
    for i in indices:
        child = task.children[i]
        tctx = TaskContext(side=side, gd=gd, ctx=ctx, owner_player=p.owner_player, tower=tower,
                           weapon_slot=p.private.get("weapon_slot"), origin=at, target_bloon=target_bloon,
                           target_point=at, hit_row=hit_row, projectile_id=p.id,
                           modifier_snapshot=p.modifier_snapshot, path=path + (i,), ref=ref,
                           heading=p.heading, can_hit_camo=p.can_hit_camo, projectile=p)
        tctx.extra["underground_ok"] = p.private.get("underground_ok", False)
        run_task(child, tctx)


# ---- collision ----------------------------------------------------------------------------------------------


def hit_before(side: "SideState", gd: "GameData", p: ProjectileState, row: int) -> bool:
    """``HaveHitBloonPreviously`` (Once memory, ancestors included)."""
    from bloonsim.engine.targeting import bloon_static

    b = side.bloons
    bid = int(b.id[row])
    st = bloon_static(gd)
    if bool(st.is_moab[int(b.type_idx[row])]):
        if bid in p.hit_moabs:
            return True
    elif p.id in b.hit_ring.get(bid, ()):
        return True
    anc = b.moab_ancestors.get(bid)
    if anc and p.hit_moabs:
        for a in anc:
            if a in p.hit_moabs:
                return True
    return False


def record_hit(side: "SideState", gd: "GameData", p: ProjectileState, row: int) -> None:
    from bloonsim.engine.targeting import bloon_static

    b = side.bloons
    bid = int(b.id[row])
    if bool(bloon_static(gd).is_moab[int(b.type_idx[row])]):
        p.hit_moabs.append(bid)
    else:
        ring = b.hit_ring.setdefault(bid, [])
        ring.append(p.id)
        if len(ring) > C.HIT_MEMORY_RING:
            del ring[0]


def _segment_hits(px: np.ndarray, py: np.ndarray, ax: float, ay: float, bx: float, by: float,
                  r: np.ndarray) -> np.ndarray:
    """Circle (px, py, r) vs segment a->b (float32)."""
    ax, ay, bx, by = F32(ax), F32(ay), F32(bx), F32(by)
    dx, dy = bx - ax, by - ay
    ll = dx * dx + dy * dy
    if ll == 0:
        ex, ey = px - ax, py - ay
        return ex * ex + ey * ey <= r * r
    t = ((px - ax) * dx + (py - ay) * dy) / ll
    t = np.clip(t, F32(0), F32(1)).astype(F32)
    cx = ax + t * dx
    cy = ay + t * dy
    ex, ey = px - cx, py - cy
    return ex * ex + ey * ey <= r * r


def circle_to_line(px: np.ndarray, py: np.ndarray, sx: float, sy: float, dx: float, dy: float,
                   r: np.ndarray) -> np.ndarray:
    """[WS9] ``CCollisionFunctions::CircleToLine`` @0x1006ea544 (float32): segment from ``s`` along ``d`` (the sweep
    vector) against circles (px, py, r). f = s - c; a = d.d; b = 2(d.f); c = f.f - r^2; disc = b^2 + (-4a)c < 0 -> miss;
    t0, t1 = (-b -/+ sqrt(disc)) / (a + a); hit iff (t1 >= 0 or t1*t0 < 0) and t0 <= 1 and (t1 <= 1 or t0 >= 0).
    A zero sweep (a == 0) gives NaN and never hits (the circle test covers it)."""
    sx, sy, dx, dy = F32(sx), F32(sy), F32(dx), F32(dy)
    fx = (F32(sx) - px).astype(F32)
    fy = (F32(sy) - py).astype(F32)
    a = F32(dy * dy) + F32(dx * dx)
    bq = (dx * fx + dy * fy).astype(F32)
    bq = (bq + bq).astype(F32)
    c = ((fx * fx + fy * fy).astype(F32) - (r * r).astype(F32)).astype(F32)
    with np.errstate(invalid="ignore", divide="ignore"):
        disc = (bq * bq + (F32(-4.0) * a) * c).astype(F32)
        s = np.sqrt(np.maximum(disc, F32(0)).astype(np.float64)).astype(F32)
        two_a = F32(a + a)
        t0 = ((-bq - s) / two_a).astype(F32)
        t1 = ((-bq + s) / two_a).astype(F32)
        ok = (disc >= 0) & ((t1 >= 0) | (t1 * t0 < 0)) & (t0 <= 1.0) & ((t1 <= 1.0) | (t0 >= 0))
    return ok


def _ring_mark(side: "SideState", p: ProjectileState, row: int) -> None:
    """[WS9] The 20-entry ring of a non-MOAB bloon (``HandleCollision`` 0x10010ca69-0x10010caba)."""
    b = side.bloons
    bid = int(b.id[row])
    ring = b.hit_ring.setdefault(bid, [])
    ring.append(p.id)
    if len(ring) > C.HIT_MEMORY_RING:
        del ring[0]


def _collide(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, task: "TaskSpec") -> None:
    """``CBloonManager::HandleCollision(CProjectile*)`` @0x10010c594 + per bloon @0x10010c8e4 ([WS9] CONFIRMED, ES §5.3):
    cells x0..x1 = clamp(floor((px -+ r)/cw) -+ 1), same for y; x outer, y inner, each cell's distance list, then the
    overflow list. The scan stops when the projectile is dead or its pierce is 0. Per bloon: CollisionType None;
    popped / locked / inactive; **underground (always)**; camo without CanHitCamo; CollidesOnlyWithTarget; the
    ignore-status mask; then CircleToCircle(rProj + rBloon), else CircleToLine(pos, prev - pos, rBloon); Once:
    CheckHit; ``OnCollision``; then, for a Once projectile and a non-MOAB bloon, the projectile id goes into the
    bloon's ring **whatever OnCollision did** (also when it returned early: pierce 0, or not landed yet)."""
    from bloonsim.engine.targeting import bloon_has_status, bloon_static, collision_candidates, filter_accepts

    pr = p.private
    coll = pr["collision"]
    if coll == NONE or p.pierce_left == 0 or not p.alive:
        return
    rows = collision_candidates(side, gd, ctx, p.x, p.y, float(pr["radius"]))
    if rows.size == 0:
        return
    b = side.bloons
    msk = b.alive[rows] & ~b.popped[rows] & ~b.underground[rows]
    if not p.can_hit_camo:
        msk &= ~b.camo[rows]
    if b.engine_flags:  # [WS4b] HandleCollision rejects +0x2f8 set / +0x2f9 clear (ES §5.3, §5.8)
        from bloonsim.engine.status import untouchable_mask

        msk &= ~untouchable_mask(side, rows)
    rows = rows[msk]
    if rows.size == 0:
        return
    st = bloon_static(gd)
    rb = st.radius[b.type_idx[rows]]
    bx, by = b.x[rows], b.y[rows]
    ex, ey = bx - F32(p.x), by - F32(p.y)
    rr = rb + F32(pr["radius"])
    hit = ex * ex + ey * ey <= rr * rr
    if not hit.all():
        sweep = (f32(p.prev_x - p.x), f32(p.prev_y - p.y))
        hit |= circle_to_line(bx, by, p.x, p.y, sweep[0], sweep[1], rb)
    rows = rows[hit]
    for row in rows:
        row = int(row)
        if not p.alive or p.pierce_left == 0:
            break
        if not bool(b.alive[row]) or bool(b.popped[row]):
            continue
        bid = int(b.id[row])
        if pr["only_target"] and p.target_bloon is not None and bid != p.target_bloon:
            continue
        if pr["ignore_status"] and any(bloon_has_status(side, row, s) for s in pr["ignore_status"]):
            continue
        if pr["filter"] and not filter_accepts(side, gd, row, pr["filter"]):
            continue
        if coll == ONCE and hit_before(side, gd, p, row):
            continue
        on_collision(side, gd, ctx, p, task, row)
        if coll == ONCE and not bool(st.is_moab[int(b.type_idx[row])]):
            _ring_mark(side, p, row)


def on_collision(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, task: "TaskSpec",
                 row: int) -> None:
    """``CProjectile::OnCollision`` @0x10041a932 ([WS9] CONFIRMED, ES §5.4): pierce 0, or OnlyCollidePastCutOff and not
    landed -> return. Each collision task is cloned and ``FireAt(bloon, projectile position, dir)`` (so an AoE is
    centred on the projectile), then ``TaskCanDamageBloon`` on each Damage task (Lead, or Ice status, immune to a
    non-Juggernaut type -> bounce). If pierce > 0: pierce -= 1, and a bounce sets it to 0 (pierce -1 skips both).
    pierce <= 0 and TerminateOnZeroPersists -> Terminate. Otherwise: AddHit for a Once projectile on a MOAB-class
    bloon, then the movement's OnCollision (GoToTarget retarget, Target drops its target)."""
    from bloonsim.engine.damage import task_can_damage_bloon

    pr = p.private
    if p.pierce_left == 0:
        return
    if pr["only_past_cutoff"] and not p.landed:
        return
    b = side.bloons
    if ctx.unknowns.aoe_center_on_hit == "projectile":
        at = (p.x, p.y)
    else:
        at = (float(b.x[row]), float(b.y[row]))
    _run_children(side, gd, ctx, p, task, pr["on_hit"], hit_row=row, at=at)
    types = pr.get("dmg_types")
    if types is None:
        types = () if pr.get("dmg_type") is None else (pr["dmg_type"],)
    can = all(task_can_damage_bloon(side, gd, row, t) for t in types)
    if p.pierce_left > 0:
        p.pierce_left -= 1
        if not can:
            p.pierce_left = 0
    if p.pierce_left == 0 and pr["terminate_on_zero"]:
        terminate(side, gd, ctx, p, task)
        return
    if pr["collision"] == ONCE:
        from bloonsim.engine.targeting import bloon_static

        if bool(bloon_static(gd).is_moab[int(b.type_idx[row])]):
            p.hit_moabs.append(int(b.id[row]))
    mt = pr["mv"].get("type")
    if mt == "GoToTarget" and p.alive:
        _goto_retarget(side, gd, ctx, p, task)
    elif mt == "Target":
        p.target_bloon = None  # CTargetMovement::OnCollision: target = null


# ---- movement ------------------------------------------------------------------------------------------------


def _move(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, task: "TaskSpec") -> None:
    mv = task.params.get("Movement") or {}
    t = p.private["mv"].get("type")
    if t is None:
        return
    if t == "Forward":
        _move_forward(side, gd, ctx, p, task, mv)
    elif t == "Target":
        _move_target(side, gd, ctx, p, task, mv)
    elif t == "GoToTarget":
        _move_goto(side, gd, ctx, p, task, mv)
    elif t == "MotionCurve":
        _move_curve(side, gd, ctx, p, task, mv)
    elif t == "RotateAroundTower":
        _move_rotate(side, gd, ctx, p, task, mv)
    elif t in ("ReturnToSender", "MoveToTouch"):
        _move_rts(side, gd, ctx, p, task, mv)


def _advance(p: ProjectileState, dt: float) -> float:
    s = f32(p.speed * dt)
    dx, dy = math.sin(p.heading), -math.cos(p.heading)
    p.x = f32(p.x + f32(dx * s))
    p.y = f32(p.y + f32(dy * s))
    p.travelled = f32(p.travelled + s)
    return s


def _cutoff(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, task: "TaskSpec",
            mv: Any) -> None:
    """``OnCutOffEnd``: land; CollisionType None fires its payload; terminate if TerminateOnCutOffEnd."""
    co = mv.get("CutOffDistance")
    if co is None or p.landed or p.travelled < f32(float(co)):
        return
    _on_cutoff_end(side, gd, ctx, p, task)
    if mv.get("TerminateOnCutOffEnd", True):
        terminate(side, gd, ctx, p, task)
    else:
        p.speed = 0.0


def _on_cutoff_end(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState,
                   task: "TaskSpec") -> None:
    """``CProjectile::OnCutOffEnd`` @0x10041abde: the cut-off payload, then landed."""
    if p.private["collision"] == NONE and not p.private.get("payload_fired"):
        p.private["payload_fired"] = True
        _run_children(side, gd, ctx, p, task, p.private["on_term"], hit_row=None, at=(p.x, p.y))
    p.landed = True


def _keep_on_screen(p: ProjectileState) -> None:
    w, h = float(C.SIDE_WIDTH), float(C.SIDE_HEIGHT)
    dx, dy = math.sin(p.heading), -math.cos(p.heading)
    flip = False
    if p.x < 0.0 or p.x > w:
        p.x = f32(-p.x if p.x < 0.0 else 2 * w - p.x)
        dx = -dx
        flip = True
    if p.y < 0.0 or p.y > h:
        p.y = f32(-p.y if p.y < 0.0 else 2 * h - p.y)
        dy = -dy
        flip = True
    if flip:
        p.heading = math.atan2(dx, -dy)


def _move_forward(side, gd, ctx, p, task, mv) -> None:  # noqa: ANN001
    if p.speed != 0.0:
        _advance(p, ctx.dt)
    _cutoff(side, gd, ctx, p, task, mv)
    if not p.alive:
        return
    if "SpeedDecay" in mv:
        p.speed = f32(p.speed * float(mv["SpeedDecay"]))
    if mv.get("KeepOnScreen"):
        _keep_on_screen(p)


def _wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


def _seek(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, mv: Any) -> int | None:
    """``CTargetMovement::FindTarget``: within TargetRange and SeekAngle of the heading; mode First/Last/Close/
    Strong; ties -> the last qualifying bloon in list order."""
    from bloonsim.engine.targeting import bloon_static, dist_to_end, rows_in_range

    rng = float(mv.get("TargetRange", 0.0))
    rows = rows_in_range(side, gd, ctx, p.x, p.y, rng, camo_ok=p.can_hit_camo,
                         underground_ok=p.private.get("underground_ok", False))
    if rows.size == 0:
        return None
    b = side.bloons
    seek = float(mv.get("SeekAngle", 360.0))
    if seek < 360.0:
        half = math.radians(seek / 2.0 if ctx.unknowns.seek_angle_is_full_cone else seek)
        hs = np.arctan2(b.x[rows].astype(np.float64) - p.x, -(b.y[rows].astype(np.float64) - p.y))
        off = np.abs((hs - p.heading + math.pi) % (2 * math.pi) - math.pi)
        rows = rows[off <= half]
    if p.private["collision"] == ONCE:
        rows = np.array([r for r in rows if not hit_before(side, gd, p, int(r))], dtype=np.int64)
    if rows.size == 0:
        return None
    mode = mv.get("TargetMode", "First")
    st = bloon_static(gd)
    if mode in ("First", "Last"):
        key = dist_to_end(side, gd, ctx, rows).astype(np.float64)
        if mode == "Last":
            key = -key
    elif mode == "Close":
        dx = b.x[rows] - F32(p.x)
        dy = b.y[rows] - F32(p.y)
        key = (dx * dx + dy * dy).astype(np.float64)
    elif mode == "Strong":
        key = -st.rbe[b.type_idx[rows]].astype(np.float64)
    else:
        ctx.report_unimplemented(f"seek_mode:{mode}")
        return None
    best = np.flatnonzero(key == key.min())[-1]
    return int(b.id[rows[best]])


def _move_target(side, gd, ctx, p, task, mv) -> None:  # noqa: ANN001
    from bloonsim.engine.targeting import heading_to, row_of

    b = side.bloons
    if p.target_bloon is not None and p.private["collision"] == ONCE:
        r = row_of(side, p.target_bloon)
        if r is not None and hit_before(side, gd, p, r):
            p.target_bloon = None
    if p.target_bloon is None:
        p.target_bloon = _seek(side, gd, ctx, p, mv)
    if p.target_bloon is None:
        if mv.get("TerminateOnNoTarget"):
            terminate(side, gd, ctx, p, task)
            return
    else:
        r = row_of(side, p.target_bloon)
        want = heading_to(p.x, p.y, float(b.x[r]), float(b.y[r]))
        diff = _wrap(want - p.heading)
        lim = math.radians(f32(float(mv.get("TurnSpeed", 0.0)) * ctx.dt))
        p.heading = p.heading + max(-lim, min(lim, diff))
    if p.speed != 0.0:
        _advance(p, ctx.dt)
    _cutoff(side, gd, ctx, p, task, mv)


def _move_goto(side, gd, ctx, p, task, mv) -> None:  # noqa: ANN001
    """[WS9] ``CGoToTargetMovement::Process`` @0x1003f9b20 (CONFIRMED, ES §5.6a): d = point - pos; if
    0.001 >= d.d -> ``OnCutOffEnd`` then ``Terminate`` (whatever DestroyWhenNoTarget says). Else dir = d/|d|,
    new = pos + (Speed*dir)*dt with the raw movement Speed; if dir.(point - new) < 0 (overshoot) pos = point, else
    new. Neither the heading nor the distance travelled changes."""
    m = p.private["mv"]
    px, py = m["point"]
    dx, dy = F32(F32(px) - F32(p.x)), F32(F32(py) - F32(p.y))
    d2 = F32(F32(dx * dx) + F32(dy * dy))
    if F32(0.001) >= d2:
        _on_cutoff_end(side, gd, ctx, p, task)
        terminate(side, gd, ctx, p, task)
        return
    ln = F32(np.sqrt(d2))
    ux, uy = F32(dx / ln), F32(dy / ln)
    sp = F32(float(mv.get("Speed", 0.0)))
    dt = F32(ctx.dt)
    nx = F32(F32(p.x) + F32(dt * F32(sp * ux)))
    ny = F32(F32(p.y) + F32(dt * F32(sp * uy)))
    dot = F32(F32(F32(F32(px) - nx) * ux) + F32(F32(F32(py) - ny) * uy))
    if F32(0.0) > dot:
        p.x, p.y = f32(px), f32(py)
    else:
        p.x, p.y = float(nx), float(ny)


def _goto_retarget(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState,
                   task: "TaskSpec") -> None:
    """[WS9] ``CGoToTargetMovement::OnCollision`` @0x1003f98da (CONFIRMED, ES §5.6a): only when armed (fired at a
    bloon). ``GetBloonsInRange(pos, NextTargetRange)`` (inclusive, + HitAddon; popped / locked / inactive skipped)
    with an empty filter (no camo test); skip underground and ``CheckHit`` (any collision type). Nearest by d^2,
    best starts at 1e37, strict < (first wins). Found -> point = its position; none -> Terminate if
    DestroyWhenNoTarget, the point is kept. Runs before ``HandleCollision`` rings the bloon just hit, so that bloon
    (if not popped) is a candidate."""
    from bloonsim.engine.targeting import rows_in_range

    m = p.private["mv"]
    if not m.get("armed"):
        return
    mv = task.params.get("Movement") or {}
    rng = float(mv.get("NextTargetRange", 0.0))
    rows = rows_in_range(side, gd, ctx, p.x, p.y, rng, camo_ok=True, underground_ok=True)
    b = side.bloons
    best, best_d = None, F32(1e37)
    for r in rows:
        r = int(r)
        if bool(b.underground[r]) or hit_before(side, gd, p, r):
            continue
        dx = F32(b.x[r]) - F32(p.x)
        dy = F32(b.y[r]) - F32(p.y)
        d2 = F32(dx * dx + dy * dy)
        if best_d > d2:
            best, best_d = r, d2
    if best is None:
        if mv.get("DestroyWhenNoTarget"):
            terminate(side, gd, ctx, p, task)
        return
    m["point"] = (f32(float(b.x[best])), f32(float(b.y[best])))


# ---- MotionCurve -----------------------------------------------------------------------------------------------

_CURVE_CACHE: dict[tuple[Any, ...], Any] = {}


def _bezier(pts: Any, t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = pts
    u = 1.0 - t
    a, b_, c, d = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
    return a * x0 + b_ * x1 + c * x2 + d * x3, a * y0 + b_ * y1 + c * y2 + d * y3


def _curve_table(curves: Any, samples: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    key = (repr(curves), samples)
    hit = _CURVE_CACHE.get(key)
    if hit is not None:
        return hit
    xs, ys = [], []
    t = np.linspace(0.0, 1.0, samples + 1)
    for i, c in enumerate(curves):
        cx, cy = _bezier(c, t)
        if i:
            cx, cy = cx[1:], cy[1:]
        xs.append(cx)
        ys.append(cy)
    x = np.concatenate(xs)
    y = np.concatenate(ys)
    seg = np.hypot(np.diff(x), np.diff(y))
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    _CURVE_CACHE[key] = (x, y, cum)
    return x, y, cum


def _init_curve(ctx: "StepContext", p: ProjectileState, mv: Any, tctx: "TaskContext") -> None:
    m = p.private["mv"]
    curves = mv.get("Curves") or []
    scale = 1.0
    if ctx.unknowns.motion_curve_scale == "auto" and curves:
        mx = max(abs(float(v)) for c in curves for pt in c for v in pt)
        if mx <= 1.5:
            tp = tctx.target_point
            scale = math.hypot(tp[0] - p.x, tp[1] - p.y) if tp is not None else 1.0
    m["origin"] = (p.x, p.y)
    m["frame"] = p.heading + float(mv.get("AngleOffset", 0.0))
    m["scale"] = scale
    m["s"] = 0.0


def _curve_pos(p: ProjectileState, x: np.ndarray, y: np.ndarray, cum: np.ndarray, s: float) -> tuple[float, float]:
    m = p.private["mv"]
    sc = m["scale"]
    lx = float(np.interp(s / sc if sc else 0.0, cum, x)) * sc
    ly = float(np.interp(s / sc if sc else 0.0, cum, y)) * sc
    h = m["frame"]
    dx, dy = math.sin(h), -math.cos(h)
    px, py = math.cos(h), math.sin(h)
    ox, oy = m["origin"]
    return f32(ox + lx * dx + ly * px), f32(oy + lx * dy + ly * py)


def _move_curve(side, gd, ctx, p, task, mv) -> None:  # noqa: ANN001
    m = p.private["mv"]
    curves = mv.get("Curves") or []
    if not curves:
        return
    x, y, cum = _curve_table(curves, int(ctx.unknowns.motion_curve_samples))
    total = float(cum[-1]) * m["scale"]
    if p.landed:
        return
    s = f32(m["s"] + f32(float(mv.get("Speed", 0.0)) * ctx.dt))
    if s >= total:
        if mv.get("TerminateAtEndOfCurve"):
            terminate(side, gd, ctx, p, task)
            return
        if p.private["only_past_cutoff"] or total <= 0.0:
            s = f32(total)
            p.landed = True
        else:
            s = f32(s - total)
            p.id = ctx.new_id()  # each extra loop is a new "once" identity (ES §5.2)
            p.hit_moabs = []
    m["s"] = s
    nx, ny = _curve_pos(p, x, y, cum, s)
    p.travelled = f32(p.travelled + f32(math.hypot(nx - p.x, ny - p.y)))
    p.x, p.y = nx, ny


def _move_rotate(side, gd, ctx, p, task, mv) -> None:  # noqa: ANN001
    m = p.private["mv"]
    tower = side.towers.get(p.owner_tower) if p.owner_tower else None
    if tower is not None:
        m["center"] = (f32(tower.x), f32(tower.y))
    step = f32(float(mv.get("Speed", 0.0)) * ctx.dt)
    m["angle"] = f32(m["angle"] + step)
    m["turned"] = f32(m["turned"] + abs(step))
    off = float(mv.get("Offset", 0.0))
    a = math.radians(m["angle"])
    cx, cy = m["center"]
    p.x = f32(cx + off * math.sin(a))
    p.y = f32(cy - off * math.cos(a))
    p.heading = a + math.pi / 2
    if mv.get("TerminateOnCompletedRevolution") and m["turned"] >= 360.0:
        terminate(side, gd, ctx, p, task)


# ---- ReturnToSender (CReturnToSenderMovement, 0x1004034d4-0x100403da2; ES §5.8) -------------------------------


def _norm(dx: float, dy: float) -> tuple[float, float]:
    """``v / sqrtf(v.v)`` in float32; a zero vector is left unchanged."""
    ln = f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
    if ln == 0.0:
        return f32(dx), f32(dy)
    return f32(dx / ln), f32(dy / ln)


def _rts_fire(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, task: "TaskSpec",
              mv: Any, tctx: "TaskContext") -> None:
    """``OnWeaponFired`` @0x100403814: origin = the projectile's spawn point; the target bloon is locked (+0x2f8:
    no Process, untargetable, no collision, no AoE). With ``StartOnTarget`` the projectile jumps onto the bloon, runs
    its collision tasks on it at once (``CProjectile::OnCollision``: BloonChipperSuck) and turns back
    (``ReturnToOrigin``)."""
    from bloonsim.engine.status import BF_LOCKED, set_bloon_flags
    from bloonsim.engine.targeting import row_of

    m = p.private["mv"]
    if "RemoveOnRoundEnd" not in task.params:
        p.private["remove_on_round_end"] = not ctx.unknowns.return_to_sender_survives_round_end
    m["origin"] = (f32(p.x), f32(p.y))
    m["returning"] = False
    m["start_on_target"] = bool(mv.get("StartOnTarget", False))
    m["speed"] = f32(float(mv.get("Speed", 0.0)))
    m["return_speed"] = f32(float(mv.get("ReturnSpeed", mv.get("Speed", 0.0))))
    m["dir"] = (0.0, 0.0)
    m["carried"] = None
    b = side.bloons
    r = row_of(side, tctx.target_bloon) if tctx.target_bloon is not None else None
    if r is None or not bool(b.alive[r]):
        return
    m["carried"] = int(b.id[r])
    set_bloon_flags(side, int(b.id[r]), on=BF_LOCKED)
    if not m["start_on_target"]:
        return
    p.x = p.prev_x = f32(float(b.x[r]))
    p.y = p.prev_y = f32(float(b.y[r]))
    on_collision(side, gd, ctx, p, task, r)
    _rts_return_to_origin(p)


def _rts_return_to_origin(p: ProjectileState) -> None:
    """``ReturnToOrigin`` @0x10040398c: direction = normalize(origin - position), fixed for the way back."""
    m = p.private["mv"]
    ox, oy = m["origin"]
    m["dir"] = _norm(f32(ox - p.x), f32(oy - p.y))
    m["returning"] = True


def _move_rts(side, gd, ctx, p, task, mv) -> None:  # noqa: ANN001
    """``Process`` @0x100403a9a: target lost -> Terminate. Out: aim at the target every tick. Step =
    dir * speed * dt (Speed out, ReturnSpeed back; float32). Back: the carried bloon moves by the same step
    (``PullTarget``: snapped to the origin once the step passes it); at ``dot(origin - pos, dir) <= 0`` the projectile
    terminates (its terminate tasks run on the carried bloon: ShredBloon). Out: at the target (radius +0x78 or
    passed) -> ReturnToOrigin."""
    from bloonsim.engine.targeting import row_of

    m = p.private["mv"]
    b = side.bloons
    tgt = m.get("carried")
    r = row_of(side, tgt) if tgt is not None else None
    if r is None or not bool(b.alive[r]):
        m["carried"] = None
        p.target_bloon = None
        terminate(side, gd, ctx, p, task)
        return
    if not m["returning"]:
        m["dir"] = _norm(f32(float(b.x[r]) - p.x), f32(float(b.y[r]) - p.y))
    dx, dy = m["dir"]
    spd = m["return_speed"] if m["returning"] else m["speed"]
    step = (f32(f32(dx * spd) * ctx.dt), f32(f32(dy * spd) * ctx.dt))
    p.x = f32(p.x + step[0])
    p.y = f32(p.y + step[1])
    p.travelled = f32(p.travelled + f32(math.hypot(step[0], step[1])))
    ox, oy = m["origin"]
    if m["returning"]:
        b.x[r] = F32(f32(float(b.x[r]) + step[0]))
        b.y[r] = F32(f32(float(b.y[r]) + step[1]))
        passed = f32(f32(f32(oy - p.y) * step[1]) + f32(f32(ox - p.x) * step[0]))
        if passed <= 0.0:
            b.x[r], b.y[r] = F32(ox), F32(oy)
        reached = f32(f32(f32(oy - p.y) * dy) + f32(f32(ox - p.x) * dx))
        if reached <= 0.0:
            if not m["start_on_target"]:
                _cutoff_now(side, gd, ctx, p, task)
            terminate(side, gd, ctx, p, task)
        return
    tx, ty = f32(float(b.x[r]) - p.x), f32(float(b.y[r]) - p.y)
    rad = f32(float(ctx.unknowns.return_to_sender_target_radius))
    if f32(rad * rad) >= f32(f32(ty * ty) + f32(tx * tx)) or f32(f32(ty * dy) + f32(tx * dx)) <= 0.0:
        _rts_return_to_origin(p)


def _cutoff_now(side, gd, ctx, p, task) -> None:  # noqa: ANN001
    """``CProjectile::OnCutOffEnd`` for a ReturnToSender projectile without StartOnTarget: CollisionType None fires
    its payload (as in :func:`_cutoff`)."""
    p.landed = True
    if p.private["collision"] == NONE and not p.private.get("payload_fired"):
        p.private["payload_fired"] = True
        _run_children(side, gd, ctx, p, task, p.private["on_term"], hit_row=None, at=(p.x, p.y))
