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
  new id), RotateAroundTower, ReturnToSender (ES §5.8), MoveToTouch (ES §5.2).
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
* MotionCurve ([VERIFY] CONFIRMED, see ``_move_curve``): the curve frame is the launch heading + ``AngleOffset``
  (radians); local +x = heading, local +y = 90 degrees clockwise on screen; scaled by the target distance unless
  ``ScaleCurvesByDirection`` is false. Positions are the game's 300-sample cache, paced by its |point|-change
  "length". At the end: land (OnCutOffEnd) and terminate if ``TerminateAtEndOfCurve``; curves never loop (no
  MotionCurveLoops modifier in the data).
* ReturnToSender ([WS4b], traced: ES §5.8): at fire the target is locked; ``StartOnTarget`` puts the projectile on
  its target and runs the on-hit list on it at once, then it returns along a fixed direction at ``ReturnSpeed``
  pulling the bloon by the same step, and terminates once it passed its spawn point; the terminate list runs on the
  carried bloon (Bloonchipper). MoveToTouch ([RE-AIR] traced, ES §5.2; unused by the 6.24 data): flies at Speed to
  the (untouched) screen centre, see ``_move_mtt``; ``return_to_sender_movement = None`` restores the old fallback.
* A projectile normally finds its TaskSpec through ``task_ref`` (``engine.tasks.lookup_task``). When the firing
  context carries no reference (``tctx.ref == ()``, e.g. WS4's power agents fired without a power tower), the frozen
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
from bloonsim import core as _core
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


def hid(p: "ProjectileState") -> int:
    """[VERIFY] The projectile's hit identity (``CProjectile+0x208``): its own id, or the id shared by a
    ``MarkIDForProjectiles`` burst, or a new id per extra MotionCurve loop."""
    return int(p.private.get("hid", p.id))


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


_PI_F32 = 3.1415927410125732  # @0x100b1205c


def vector_from_angle(deg: float) -> tuple[float, float]:
    """[verify1] ``GetVector2FromAngle(deg, 1)`` @0x1008d715a: ``rad = f32(f32(deg / 180) * pi)``, then
    ``(cosf, sinf)(rad)`` (``__sincosf_stret``) in the game frame (0 = +x, y down)."""
    rad = f32(f32(float(deg) / 180.0) * _PI_F32)
    return f32(math.cos(rad)), f32(math.sin(rad))


def fire_direction(tctx: "TaskContext") -> tuple[float, float]:
    """[verify1] The direction vector the game passes to a task's FireAt, when the sim knows it exactly
    (``tctx.extra["dir"] = (dx, dy, heading)``, valid while the context's heading is that heading): the weapon's
    ``target - launch position`` (CWeapon::Fire 0x10036e019) or a MultiFire child's GetVector2FromAngle. Otherwise
    the unit vector of the sim heading (float32)."""
    d = tctx.extra.get("dir") if tctx.extra else None
    h = tctx.heading
    if d is not None and h is not None and abs(float(d[2]) - float(h)) < 1e-12:
        return float(d[0]), float(d[1])
    h = 0.0 if h is None else float(h)
    return f32(math.sin(h)), f32(-math.cos(h))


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
    # [VERIFY] CProjectile::FireAt 0x10041a1d0-0x10041a23e: deg += f32(r) / (2^31 / s) + (-0.5 * s), float32.
    spread = params.get("SpreadAngle")
    spread_dir = None
    if spread:
        d0 = tctx.extra.get("dir") if (kw.get("heading") is None and tctx.extra) else None
        if d0 is not None and (tctx.heading is None or abs(float(d0[2]) - float(tctx.heading)) >= 1e-12):
            d0 = None  # the sim heading was changed after the vector was set: not the game's vector
        r = tower_rng_next(tctx)
        if r is not None:
            s = f32(float(spread))
            deg = f32(f32(f32(float(r)) / f32(_TWO31 / s)) + f32(-0.5 * s))
            if kw.get("heading") is None:
                # [tv2-apprentice][tv2-dartling] CProjectile::FireAt 0x10041a1d0-0x10041a23e (CONFIRMED): the passed
                # direction (+0x2d4) is rotated in float32 degrees: GetAngleFromVector2 @0x1008d7138
                # (f32(atan2f(y, x) * 180) / pi) + spread @0x10041a22d, then GetVector2FromAngle(angle, 1)
                # @0x10041a239 (real trace: Dragon's Breath flames, Dartling Gun spread). fire_direction is the
                # weapon's vector (d0) when it still matches the heading, else the heading's unit vector.
                dx, dy = (float(d0[0]), float(d0[1])) if d0 is not None else fire_direction(tctx)
                ang = f32(f32(f32(math.atan2(dy, dx)) * 180.0) / _PI_F32)
                spread_dir = vector_from_angle(f32(ang + deg))
                heading = math.atan2(spread_dir[0], -spread_dir[1])
            else:
                heading = heading + math.radians(deg)
    # Pierce. [WS9][merge] CProjectile::FireAt @0x10041a06c-0x10041a0b8 (CONFIRMED): if pierce != -1 and
    # !ForcePersists (+0x2f0): pierce = CalculatePoppingPower(pierce) (modifiers, then max(p, 1)); ForcePersists
    # keeps NumPersists verbatim (no max either: the clamp lives only inside CalculatePoppingPower).
    n = int(params.get("NumPersists", 1))
    if n != -1:
        force = bool(params.get("ForcePersists")) and ctx.unknowns.force_persists_meaning == "ignore_popping_power"
        if not force:
            n = int(snap_value(tctx.modifier_snapshot, "PoppingPower", n))
            n = max(n, 1)
    # Radius. [VERIFY][WS9][merge] CONFIRMED (CWeaponFactory::ReadTask 0x1000b61d1-0x1000b6241): radius =
    # 0.5 * SSpriteInfo+0x2c = 0.5 * |ah * atlas scale| (the untrimmed frame height: GetSpriteInfo's exit store
    # @0x1008eae87) of the GraphicName the task had in its weapon file (upgrade-mode ReadTask, flag -0x2c, never
    # recomputes it); else 5.0 (bloonsim.data.sprite_sizes, ES §5.3a).
    radius = params.get("Radius")
    if radius is None:
        rad = ctx.unknowns.projectile_default_radius
        radius = rad if rad is not None else _default_radius(gd, ctx, task, tctx)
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
    pr["dmg_types"] = _damage_types(task, on_hit)  # [VERIFY] every collision Damage subtask is bounce-checked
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
    if task.type == "RBEProjectile":
        # [WS9] CRBELimitedProjectile (ReadTask type 0x1f, 0x1000b5a07-0x1000b5d1f; ctor @0x10038d6be): MaxRBE
        # (uint, +0x318), captured RBE (+0x328) = 0, MinRequiredPathTraversal (float, +0x338) and its own
        # TargetingFilter (+0x350), checked inside OnCollision rather than by the generic collision filter.
        pr["rbe_max"] = int(params.get("MaxRBE", 0)) & 0xFFFFFFFF
        pr["rbe_cur"] = 0
        pr["rbe_min_trav"] = f32(float(params.get("MinRequiredPathTraversal", 0.0)))
        pr["rbe_filter"] = params.get("TargetingFilter")
        pr["filter"] = None
    m: dict[str, Any] = {"type": mtype}
    pr["mv"] = m

    def passed_dir() -> tuple[float, float]:  # the direction vector FireAt hands to the movement's OnWeaponFired
        if spread_dir is not None:
            return spread_dir
        if kw.get("heading") is None and not spread:
            return fire_direction(tctx)
        return f32(math.sin(p.heading)), f32(-math.cos(p.heading))
    if mtype == "Forward":
        if "Direction" in mv:
            d = mv["Direction"]
            p.heading = math.atan2(float(d[0]), -float(d[1]))
            fx, fy = f32(float(d[0])), f32(float(d[1]))
        else:
            fx, fy = passed_dir()
        # [verify1] CForwardMovement::OnWeaponFired @0x1003f4e76: dir = the fixed Direction or the passed vector,
        # divided by sqrtf(x*x + y*y) when that is non-zero (float32); Process steps (speed * dir) * dt.
        ln = f32(math.sqrt(f32(f32(fx * fx) + f32(fy * fy))))
        if ln != 0.0:
            fx, fy = f32(fx / ln), f32(fy / ln)
        m["fdir"] = (fx, fy, p.heading)
        # [VERIFY] CForwardMovement::OnWeaponFired @0x1003f4f14: cut-off = Mod.ProjectileCutOff(CutOffDistance),
        # stored once at fire time (Process tests it only when > 0).
        if "CutOffDistance" in mv:
            m["cutoff"] = f32(snap_value(tctx.modifier_snapshot, "ProjectileCutOff",
                                         f32(float(mv["CutOffDistance"]))))
    elif mtype == "Target":
        # [WS9] CTargetMovement::OnWeaponFired @0x1004117c2 (CONFIRMED, ES §5.6f): dir (+0x60) = the normalised fire
        # direction; with ActivateCutOffFromSpotter (+0x76) and a spotter tower (tower+0x148, set by ProcessWeapon
        # only when the target came from a spotter): travelled (+0x6c) = -1, spotter position (+0x78) and
        # GetDrawTargetRange^2 (+0x80); then the movement target (+0x48) = the fired-at bloon unless SeekNewTarget
        # (+0x75) or |angle(dir, bloon - pos)| > SeekAngle.
        hx, hy = passed_dir()
        hl = f32(math.sqrt(f32(f32(hx * hx) + f32(hy * hy))))
        m["dir"] = (f32(hx / hl), f32(hy / hl)) if hl != 0.0 else (hx, hy)
        m["target"] = None
        m["travelled"] = 0.0  # ctor 0 (0x10041153b)
        m["acs"] = bool(mv.get("ActivateCutOffFromSpotter", False))
        m["term_no_target"] = bool(mv.get("TerminateOnNoTarget", False))
        sp_id = tower.flags.get("spotter") if tower is not None else None
        sp = side.towers.get(sp_id) if sp_id is not None else None
        if m["acs"] and sp is not None:
            from bloonsim.engine.weapons import draw_target_range

            m["travelled"] = -1.0
            m["spot"] = (f32(sp.x), f32(sp.y))
            rr = draw_target_range(gd, ctx, sp)
            m["spot_r2"] = f32(rr * rr)
        tb = tctx.target_bloon
        if tb is not None and not mv.get("SeekNewTarget", False):
            r = row_of(side, tb)
            if r is not None and _angle_off(p, float(side.bloons.x[r]), float(side.bloons.y[r])) <= f32(
                    float(mv.get("SeekAngle", 0.0))):
                homing_set(side, p, int(tb))
    elif mtype == "GoToTarget":
        # [WS9] CGoToTargetMovement ctor @0x1003f96dc zeroes the point; OnWeaponFired @0x1003f9aca sets it to the
        # fired-at bloon's position and arms OnCollision (bloon manager pointer) only when a bloon is given. The
        # target point argument is ignored (CONFIRMED, ES §5.6a).
        from bloonsim.engine.targeting import field_origin as _fo

        _o = _fo(side)  # [verify2] the ctor's (0, 0) is the WORLD origin: side-local -origin
        m["point"] = (f32(-_o[0]), f32(-_o[1]))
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
        if tower is not None and tower.flags.get("hand"):  # [hand] a left-handed tower starts at InitialAngle + 360
            m["angle"] = f32(m["angle"] + f32(360.0))
        m["turned"] = 0.0
        # [VERIFY] CRotateAroundTowerMovement::OnWeaponFired @0x10040fd06: pos = tower + Offset *
        # GetVector2FromAngle(angle, 1) -- game angles: 0 = screen +x, clockwise (right hand; [hand] the left hand
        # starts at InitialAngle + 360 and turns the other way, _move_rotate).
        _, _, fx, fy = _wpos(side, p)
        wx, wy = _orbit_pos(f32(f32(cx) + fx), f32(f32(cy) + fy), m["angle"], float(mv.get("Offset", 0.0)))
        _set_wpos(p, wx, wy, fx, fy)  # [verify2] tower + offset on the world grid
        # [verify2] the previous position keeps the FireAt (launch) point: OnWeaponFired moves only the position
        # (trace 2 tick 6874: a new Glaive Lord glaive has prev = the tower's launch point, pos = on the orbit)
        p.prev_x, p.prev_y = f32(x), f32(y)
    elif mtype == "MoveToTouch" and ctx.unknowns.return_to_sender_movement is not None:
        _mtt_fire(side, p)  # [RE-AIR] CMoveToTouchMovement (no 6.24 data uses it)
    elif mtype in ("ReturnToSender", "MoveToTouch"):
        if mtype == "MoveToTouch":
            ctx.report_unknown("return_to_sender_movement", "MoveToTouch -> ReturnToSender model")
        _rts_fire(side, gd, ctx, p, task, mv, tctx)
    elif mtype is not None:
        ctx.report_unimplemented(f"movement:{mtype}")
    # [VERIFY] the cosmetic random orientation draws the tower RNG after the movement's OnWeaponFired
    # (CProjectile::FireAt 0x10041a3bf-0x10041a428).
    if params.get("HasRandomOrientation"):
        tower_rng_next(tctx)
    hid = tctx.extra.get("mark_id")
    if hid is not None:  # [VERIFY] MultiFire MarkIDForProjectiles: every shot of the burst shares one hit id
        pr["hid"] = int(hid)
        mh = tctx.extra.get("mark_moab")
        if mh is not None:
            p.hit_moabs.append(int(mh))
    add_live_task(side, ctx, p)
    return p


_RADIUS_CACHE: dict[tuple[Any, ...], float] = {}


def _default_radius(gd: "GameData", ctx: "StepContext", task: "TaskSpec", tctx: "TaskContext") -> float:
    """[VERIFY] Default collision radius (CONFIRMED, bloonsim.data.sprite_sizes): from the ``GraphicName`` the task
    had in the weapon file that created it (upgrades editing the task later never recompute it)."""
    from bloonsim.data.sprite_sizes import default_projectile_radius

    graphic = task.params.get("GraphicName")
    if tctx.ref:
        from bloonsim.engine.tasks import weapon_of_ref

        try:
            w = weapon_of_ref(gd, tctx.ref, _policy(ctx))
        except (KeyError, NotImplementedError):
            w = None
        if w is not None:
            key = (w.folder, w.file, tuple(tctx.path), task.type, graphic)
            hit = _RADIUS_CACHE.get(key)
            if hit is not None:
                return hit
            base = getattr(gd, "weapons", {}).get((w.folder, w.file)) if hasattr(gd, "weapons") else None
            node: Any = None
            if base is not None:
                tasks = base.tasks
                try:
                    for i in tctx.path:
                        node = tasks[i]
                        tasks = node.children
                except (IndexError, TypeError):
                    node = None
            if node is not None and node.type == task.type:
                r = default_projectile_radius(node.params.get("GraphicName"))
            else:
                r = default_projectile_radius(graphic)
            _RADIUS_CACHE[key] = r
            return r
    return default_projectile_radius(graphic)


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
    # 3. prev = pos ; 4. move. [verify1] prev = pos also when the collision killed it: the real trace lists such a
    # projectile one more frame (dead = 1) with px = x (btdb_20261017_001524 tick 1726). Only that last frame shows
    # it (the dead projectile is dropped by CLEAN_TARGETS in this tick), so no behaviour or digest changes.
    p.prev_x, p.prev_y = p.x, p.y
    if not p.alive:
        return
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
    if "rbe_max" in p.private:
        # [WS9] CRBELimitedProjectile::Terminate @0x10038e23c replaces the base one: every on-terminate task is fired
        # at the projectile (no pierce / payload tests); a Collectable gets MoneyRange = (cur, cur) first.
        if run_tasks and p.private.get("on_term"):
            if task is None:
                task = task_of(gd, ctx, p)
            _run_children(side, gd, ctx, p, task, p.private["on_term"], hit_row=None, at=(p.x, p.y),
                          extra={"rbe_money": float(p.private["rbe_cur"])})
        return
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
    elif p.target_bloon is not None:
        # [tv2-apprentice] CProjectile::Terminate @0x10041acea fires every terminate task at the projectile's target
        # (+0x2e8, set by FireAt @0x10041a051, cleared once popped only at the start of Process @0x10041a738);
        # CApplyDamageTask::FireAt @0x100392d72 damages any non-null bloon. Real trace: each expiring Phoenix flame
        # deals its MOABMauler damage (TasksToProcessOnTerminate [1]) to its target ZOMG. [ida-proj] A target popped
        # in this Process (by this projectile's hits, before a pierce-0 Terminate) is still passed.
        from bloonsim.engine.targeting import row_of

        r = row_of(side, p.target_bloon)
        if r is not None and bool(side.bloons.alive[r]):
            hit_row = r
    p.private["payload_fired"] = True
    _run_children(side, gd, ctx, p, task, on_term, hit_row=hit_row, at=(p.x, p.y))


def _run_children(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, task: "TaskSpec",
                  indices: tuple[int, ...], *, hit_row: int | None, at: tuple[float, float],
                  extra: dict[str, Any] | None = None) -> None:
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
        if extra:
            tctx.extra.update(extra)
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
    elif hid(p) in b.hit_ring.get(bid, ()):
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
        ring_add(side, bid, hid(p))


def ring_add(side: "SideState", bid: int, proj_hit_id: int) -> None:
    """A non-MOAB bloon's ring of projectile hit ids, as ``CBloonManager::HandleCollision`` @0x10010c8e4 writes it:
    20 slots (+0x224), count (+0x274), write index (+0x278): slot[index] = id, index = (index + 1) % 20, count =
    min(count + 1, 20). The list holds the slots in slot order; once all 20 are used, a 21st entry ``-1 - index``
    (hit ids are >= 0, so membership tests are unchanged)."""
    ring = side.bloons.hit_ring.setdefault(bid, [])
    n = C.HIT_MEMORY_RING
    if len(ring) < n:
        ring.append(int(proj_hit_id))
        if len(ring) == n:
            ring.append(-1)
        return
    i = -1 - ring[n]
    ring[i] = int(proj_hit_id)
    ring[n] = -1 - (i + 1) % n


def ring_child(ring: list[int]) -> list[int]:
    """A child's ring (``CBloonManager::PopBloon`` @0x10010b13c, 0x10010b4b0): the parent's slots 0..count-1 written
    in slot order from the new bloon's index 0, so a full parent's child has the same slots and index 0."""
    n = C.HIT_MEMORY_RING
    return ring[:n] + [-1] if len(ring) > n else list(ring)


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


def _collide(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, task: "TaskSpec") -> None:
    """``CBloonManager::HandleCollision(CProjectile*)`` @0x10010c594 + per bloon @0x10010c8e4 ([WS9] + [VERIFY]
    CONFIRMED, ES §5.3): cells x0..x1 = clamp(floor((px -+ r)/cw) -+ 1) around the *current* position, same for y;
    x outer, y inner, each cell's distance list, then the overflow list. The scan stops when the projectile is dead
    or its pierce is 0. Per bloon: CollisionType None; popped / locked / inactive; **underground (always)**; camo
    without CanHitCamo; ``CollidesOnlyWithTarget`` with a *live* target that is another bloon; the ignore-status
    mask; then CircleToCircle(rProj + rBloon), else CircleToLine(pos, prev - pos, rBloon); Once: CheckHit (ring +
    ancestors); ``OnCollision``; then, for a Once projectile and a non-MOAB bloon, the projectile's hit id
    (``CProjectile+0x208``: its id, or a MarkIDForProjectiles burst id) goes into the bloon's ring **whatever
    OnCollision did** (also when it returned early: pierce 0, or not landed yet)."""
    from bloonsim.engine.targeting import bloon_static, collision_candidates, get_grid

    pr = p.private
    coll = pr["collision"]
    if coll == NONE or not p.alive or p.pierce_left == 0:
        return
    if _core.use_cpp(ctx):
        # [perf] ccore.cpp collide_rows: candidates + masks + circle/segment test below, bit for bit
        g = get_grid(side, gd, ctx)
        if g.rows.size == 0:
            return
        from bloonsim.engine.targeting import field_origin

        cw, ch = C.GRID_CELL_PX
        ox, oy = field_origin(side)
        rows = _core.lib.collide_rows(side.bloons, g.rows, g.keys, bloon_static(gd).radius, float(p.x), float(p.y),
                                      float(p.prev_x), float(p.prev_y), float(pr["radius"]),
                                      # [WS9] HandleCollision rejects underground bloons always (ES §5.3)
                                      False, bool(p.can_hit_camo), side.bloons.engine_flags,
                                      cw, ch, C.GRID_COLS, C.GRID_ROWS, g.x_major, ox, oy)
        _collide_loop(side, gd, ctx, p, task, rows)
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
    _collide_loop(side, gd, ctx, p, task, rows[hit])


def _collide_loop(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, task: "TaskSpec",
                  rows: np.ndarray) -> None:
    """The per-bloon part of :func:`_collide` over the touching candidates, in scan order."""
    from bloonsim.engine.targeting import bloon_has_status, bloon_static, filter_accepts

    pr = p.private
    coll = pr["collision"]
    b = side.bloons
    st = bloon_static(gd)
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
            ring_add(side, bid, hid(p))


def on_collision(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, task: "TaskSpec",
                 row: int) -> None:
    """``CProjectile::OnCollision`` @0x10041a932 ([WS9] + [VERIFY] CONFIRMED, ES §5.4): pierce 0, or
    OnlyCollidePastCutOff and not landed -> return. Each collision task is cloned and ``FireAt(bloon, projectile
    position, dir)`` (so an AoE is centred on the projectile), then ``TaskCanDamageBloon`` @0x10041ab04 on each Damage
    task (Lead, or Ice status, immune to a non-Juggernaut type -> bounce). Only for a finite pierce (> 0): pierce -=
    1, and a bounce sets it to 0 (pierce -1 skips both); pierce <= 0 and TerminateOnZeroPersists -> Terminate, stop.
    Otherwise: AddHit for a Once projectile on a MOAB-class bloon, then the movement's OnCollision (GoToTarget
    retargets; Target clears its own target +0x48). The non-MOAB ring is written by the caller."""
    from bloonsim.engine.damage import task_can_damage_bloon
    from bloonsim.engine.targeting import bloon_static

    pr = p.private
    if "rbe_max" in pr:
        _rbe_on_collision(side, gd, ctx, p, task, row)
        return
    if p.pierce_left == 0:
        return
    b = side.bloons
    if task.type == "Harpoon":
        # [VERIFY] CHarpoon::OnCollision @0x1003c8056: no sub-tasks on contact (they fire at OnCutOffEnd); pierce
        # and the MOAB hit list as usual, no bounce test, then the movement's OnCollision.
        if p.pierce_left > 0:
            p.pierce_left -= 1
            if p.pierce_left <= 0 and pr["terminate_on_zero"]:
                terminate(side, gd, ctx, p, task)
                return
        if pr["collision"] == ONCE and bool(bloon_static(gd).is_moab[int(b.type_idx[row])]):
            p.hit_moabs.append(int(b.id[row]))
        return
    if pr["only_past_cutoff"] and not p.landed:
        return
    if ctx.unknowns.aoe_center_on_hit == "projectile":
        at = (p.x, p.y)
    else:
        at = (float(b.x[row]), float(b.y[row]))
    _run_children(side, gd, ctx, p, task, pr["on_hit"], hit_row=row, at=at)
    if p.pierce_left > 0:
        p.pierce_left -= 1
        types = pr.get("dmg_types")
        if types is None:
            types = (pr["dmg_type"],) if pr.get("dmg_type") is not None else ()
        if any(not task_can_damage_bloon(side, gd, row, t) for t in types):
            p.pierce_left = 0
        if p.pierce_left <= 0 and pr["terminate_on_zero"]:
            terminate(side, gd, ctx, p, task)
            return
    if pr["collision"] == ONCE and bool(bloon_static(gd).is_moab[int(b.type_idx[row])]):
        p.hit_moabs.append(int(b.id[row]))
    if pr["mv"].get("type") == "GoToTarget" and p.alive:
        _goto_retarget(side, gd, ctx, p, task)
    elif pr["mv"].get("type") == "Target":
        _target_on_collision(p)


def true_rbe(gd: "GameData", side: "SideState", row: int) -> int:
    """``CBloon::GetTrueRBE`` @0x1001729a0: type RBE (+0x34) - trunc(type InitialHealth +0xb0) + trunc(max health
    +0x304)."""
    from bloonsim.engine.bloons import tables

    t = tables(gd)
    ti = int(side.bloons.type_idx[row])
    base = float(gd.bloons[t.order[ti]].initial_health)
    return int(t.rbe[ti]) - math.trunc(f32(base)) + math.trunc(float(side.bloons.max_health[row]))


def _rbe_on_collision(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, task: "TaskSpec",
                      row: int) -> None:
    """[WS9] ``CRBELimitedProjectile::OnCollision`` @0x10038deb2 (CONFIRMED, ES §5.6g). Replaces the base OnCollision
    (no pierce, no bounce test):

    1. captured >= MaxRBE -> Terminate;
    2. ``MinRequiredPathTraversal > f32(distance / path length)`` -> skip;
    3. its own TargetingFilter (+0x350) rejects -> skip;
    4. ``rbe = (uint)trunc(f32(f32(TrueRBE + health) - maxHealth))``; ``remaining = max(MaxRBE - captured, 0)``
       (before the add); ``captured += rbe`` (no clamp);
    5. every collision task is fired at the bloon from the projectile's position; an InformDamageFromParentTask
       Damage first gets ``Amount = min(rbe, remaining)``;
    6. captured >= MaxRBE -> Terminate (0x10038e0cf); else Once + MOAB-class -> hit list (+0x210), then the
       movement's OnCollision."""
    from bloonsim.engine.targeting import bloon_static, filter_accepts, route_lengths

    pr = p.private
    b = side.bloons
    if pr["rbe_cur"] >= pr["rbe_max"]:
        terminate(side, gd, ctx, p, task)
        return
    lens = route_lengths(side, gd, ctx)
    ri = min(max(int(b.route[row]), 0), len(lens) - 1)
    plen = f32(float(lens[ri]))
    frac = f32(float(b.distance[row]) / float(plen)) if plen != 0.0 else f32(0.0)
    if pr["rbe_min_trav"] > frac:
        return
    if pr["rbe_filter"] and not filter_accepts(side, gd, row, pr["rbe_filter"]):
        return
    rbe = math.trunc(f32(f32(f32(float(true_rbe(gd, side, row))) + float(b.health[row])) - float(b.max_health[row])))
    rbe &= 0xFFFFFFFF
    remaining = pr["rbe_max"] - pr["rbe_cur"] if pr["rbe_max"] > pr["rbe_cur"] else 0
    pr["rbe_cur"] = (pr["rbe_cur"] + rbe) & 0xFFFFFFFF
    _run_children(side, gd, ctx, p, task, pr["on_hit"], hit_row=row, at=(p.x, p.y),
                  extra={"inform_damage_amount": min(rbe, remaining)})
    if pr["rbe_cur"] >= pr["rbe_max"]:
        terminate(side, gd, ctx, p, task)
        return
    if pr["collision"] == ONCE and bool(bloon_static(gd).is_moab[int(b.type_idx[row])]):
        p.hit_moabs.append(int(b.id[row]))
    t = pr["mv"].get("type")
    if t == "GoToTarget" and p.alive:
        _goto_retarget(side, gd, ctx, p, task)
    elif t == "Target":
        _target_on_collision(p)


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
    elif t == "MoveToTouch" and "mtt_target" in p.private["mv"]:
        _move_mtt(ctx, p, mv)
    elif t in ("ReturnToSender", "MoveToTouch"):
        _move_rts(side, gd, ctx, p, task, mv)


#: [RE-AIR] INFERRED logical screen (480 x 320, research/maps/placement.md §1) whose centre is the MoveToTouch default
_MTT_SCREEN = (480, 320)
_MTT_ORIGIN = {"left": (0.0, 0.0), "right": (240.0, 0.0)}


def _mtt_fire(side: "SideState", p: ProjectileState) -> None:
    """``CMoveToTouchMovement`` (CONFIRMED, ES §5.2): the constructor @0x1003fd9c0 sets the target to the screen
    centre ``(int(W/2), int(H/2))`` of ``CGlobalVariables``; ``OnWeaponFired`` @0x1003fdaf6 only hooks the HUD (the
    projectile does not move). The touch point (``RefreshTargetPosition`` @0x1003fdc98: the live touch, x clamped to
    480) is not modelled: the simulator has no touch, so the target stays the centre (side frame offset INFERRED)."""
    # [tv-bucc] kept on the old INFERRED 480 x 320 layout (origins 0 / 240) until MoveToTouch is checked against a
    # trace; aircraft.LOGICAL_ORIGIN now holds the recorded 512-wide CMap rects (16 / 256)
    ox, oy = _MTT_ORIGIN.get(getattr(side, "map_side", "left"), (0.0, 0.0))
    p.private["mv"]["mtt_target"] = (f32(float(_MTT_SCREEN[0] // 2) - ox), f32(float(_MTT_SCREEN[1] // 2) - oy))


def _move_mtt(ctx: "StepContext", p: ProjectileState, mv: Any) -> None:
    """``CMoveToTouchMovement::Process`` @0x1003fdb98 (ReadMovement 0x1000ba0ed: only ``Speed``): d = target - pos,
    dir = d / (|d| or 1), new = pos + dt * (Speed * dir); dot(dir, target - new) < 0 -> new = target. It never
    terminates (the projectile's own lifetime / pierce does)."""
    tx, ty = p.private["mv"]["mtt_target"]
    dx, dy = f32(tx - p.x), f32(ty - p.y)
    ln = f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
    ux, uy = (dx, dy) if ln == 0.0 else (f32(dx / ln), f32(dy / ln))
    spd = f32(float(mv.get("Speed", 0.0)))
    nx, ny = f32(p.x + f32(ctx.dt * f32(spd * ux))), f32(p.y + f32(ctx.dt * f32(spd * uy)))
    if f32(f32(ux * f32(tx - nx)) + f32(uy * f32(ty - ny))) < 0.0:
        nx, ny = tx, ty
    p.heading = math.atan2(ux, -uy) if (ux or uy) else p.heading
    p.x, p.y = nx, ny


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
    co = p.private["mv"].get("cutoff")
    if co is None:
        co = mv.get("CutOffDistance")
    # [VERIFY] the cut-off is tested only when > 0 (CForwardMovement::Process 0x1003f513c)
    if co is None or p.landed or float(co) <= 0.0 or p.travelled < f32(float(co)):
        return
    _on_cutoff_end(side, gd, ctx, p, task)
    if mv.get("TerminateOnCutOffEnd", True):
        terminate(side, gd, ctx, p, task)
    elif p.private["mv"].get("type") != "Forward":
        p.speed = 0.0
    # [VERIFY] Forward without TerminateOnCutOffEnd keeps flying at its speed after the cut-off (CForwardMovement::
    # Process never stops it; e.g. Dragon's Breath flames fly for their whole 0.4 s lifetime).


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


def _step_world(side: "SideState", p: ProjectileState, sx: float, sy: float) -> None:
    """[tv2-dart] ``pos += step`` as the game does it: on the WORLD position (CForwardMovement::Process
    0x1003f4fa0-0x1003f510c: GetPosition (vfunc +0x108, world) ``addps`` step, SetPosition +0x58), float32. The side
    frame (local = world - field origin) cannot hold every world float32 (a projectile over the other field, world
    x < 128 on the right field, needs a finer grid than local x < -128 has), so the exact world position is kept in
    ``private["wpos"]`` and ``p.x/p.y`` = its local rounding; the shadow is re-seeded from ``p.x/p.y`` whenever
    something else moved the projectile (KeepOnScreen, re-aim, SetPosition). Real trace wattle_resorts m1: 0/4 and
    4/x darts were 1e-4..8e-4 px off after 12..53 steps in the local frame, exact on the world grid."""
    wx, wy, ox, oy = _wpos(side, p)
    if not ox and not oy:
        p.x = f32(p.x + sx)
        p.y = f32(p.y + sy)
        return
    _set_wpos(p, f32(wx + sx), f32(wy + sy), ox, oy)


def _wpos(side: "SideState", p: ProjectileState) -> tuple[float, float, float, float]:
    """[verify2] (world x, world y, field origin x, y) of ``p``: the exact world shadow (``private["wpos"]``) while
    it still rounds to ``p.x/p.y``, else ``p.x/p.y + origin`` (float32)."""
    from bloonsim.engine.targeting import field_origin

    ox, oy = field_origin(side)
    if not ox and not oy:
        return p.x, p.y, 0.0, 0.0
    sh = p.private.get("wpos")
    if sh is None or f32(sh[0] - ox) != p.x or f32(sh[1] - oy) != p.y:
        return f32(p.x + ox), f32(p.y + oy), ox, oy
    return sh[0], sh[1], ox, oy


def _set_wpos(p: ProjectileState, wx: float, wy: float, ox: float, oy: float) -> None:
    """[verify2] SetPosition on the world grid: keep the world shadow and the side-local rounding."""
    if ox or oy:
        p.private["wpos"] = (wx, wy)
        p.x, p.y = f32(wx - ox), f32(wy - oy)
    else:
        p.x, p.y = wx, wy


def _move_forward(side, gd, ctx, p, task, mv) -> None:  # noqa: ANN001
    """``CForwardMovement::Process`` @0x1003f4f3e ([VERIFY] re-read): step = dir * Mod.ProjectileSpeed(speed) * dt
    (float32); KeepOnScreen; pos += step; travelled += |step|; ``cutoff > 0 and travelled >= cutoff`` ->
    OnCutOffEnd (+ Terminate if TerminateOnCutOffEnd); then ``speed *= SpeedDecay`` every tick."""
    spd =f32(snap_value_p(p, "ProjectileSpeed", p.speed))
    if spd != 0.0:
        fd = p.private["mv"].get("fdir")
        if fd is not None and fd[2] == p.heading:  # the stored game direction (spawn_projectile), unless re-aimed
            dx, dy = fd[0], fd[1]
        else:
            dx, dy = f32(math.sin(p.heading)), f32(-math.cos(p.heading))
        sx, sy = f32(f32(spd * dx) * ctx.dt), f32(f32(spd * dy) * ctx.dt)
        # [tv2-bucc] also seen on the Buccaneer's grapes (trace 030424: world x += exactly 2.292175 per tick)
        _step_world(side, p, sx, sy)
        if mv.get("KeepOnScreen"):
            _keep_on_screen(p)
        p.travelled = f32(p.travelled + f32(math.sqrt(f32(f32(sx * sx) + f32(sy * sy)))))
    _cutoff(side, gd, ctx, p, task, mv)
    if not p.alive:
        return
    if "SpeedDecay" in mv:
        p.speed = f32(p.speed * f32(float(mv["SpeedDecay"])))


def snap_value_p(p: "ProjectileState", stat: str, base: float) -> float:
    if not p.modifier_snapshot:
        return base
    from bloonsim.engine.tasks import snap_value

    return snap_value(p.modifier_snapshot, stat, base)


def _wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


_PI_F = f32(math.pi)  # 3.1415927410125732 @0x100b1205c
_TWO_PI_F = f32(2.0 * math.pi)  # 6.2831854820251465 @0x100b1119c


def _w0(a: float) -> float:
    """``a < 0 ? a + 2pi : a`` in float32 (CTargetMovement::Process 0x100411a5e-0x100411a7b)."""
    return f32(a + _TWO_PI_F) if a < 0.0 else a


def _wrap_f(a: float) -> float:
    """``CTargetMovement::WrapAngle`` @0x100412320: while -pi > a: a += 2pi; while a > pi: a -= 2pi (float32)."""
    while -_PI_F > a:
        a = f32(a + _TWO_PI_F)
    while a > _PI_F:
        a = f32(a - _TWO_PI_F)
    return a


def _angle_off(p: ProjectileState, x: float, y: float) -> float:
    """``GetAngleBetweenVectors(dir, bloon - pos)`` @0x1008d720a: acos(clamp(dot of the unit vectors)) in degrees,
    0..180 (float32)."""
    dx, dy = f32(x - p.x), f32(y - p.y)
    ln = f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
    if ln == 0.0:
        return 0.0
    hx, hy = math.sin(p.heading), -math.cos(p.heading)
    c = f32(f32(f32(hx * f32(dx / ln)) + f32(hy * f32(dy / ln))))
    c = min(1.0, max(-1.0, float(c)))
    return f32(f32(math.acos(c)) * f32(180.0) / f32(math.pi))


def _seek(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState, mv: Any) -> int | None:
    """``CTargetMovement::FindTarget`` @0x100411d0c ([VERIFY] CONFIRMED): ``GetBloonsInRange(pos, TargetRange)``
    (camo only with CanHitCamo); ``TargetIsValid`` @0x100412387 = not popped / inactive / underground and not
    ``CheckHit``; the angle to the bloon must be within SeekAngle **degrees of the heading** (a half-angle:
    ``|angle| <= SeekAngle``); the mode (+0x68, jump table 0x100412300: 1 First, 2 Last, 4 Close, 8 Strong, any other
    -> null) picks the winner, ties (``>=`` / ``<=``) -> the last qualifying bloon in list order:

    * First (0x100411eb7): **max distance travelled** (bloon +0x340, read raw at 0x100411f2a; best starts at -1.0
      @0x100b0da80, taken when ``d >= best``, 0x100411f46);
    * Last (0x100411f95): min +0x340 (best starts at 1e37 @0x100b12204, taken when ``d <= best``, 0x100412029);
    * Close (0x100412077): min d^2 (``<=``, 0x10041210d); Strong (0x10041215e): max ``GetRBE`` (unsigned ``>=``).

    [fix-seek] Unlike tower targeting (``BloonCompare_DistanceThenStrength`` @0x100109397 compares
    ``GetDistanceToPathEnd`` @0x100173a62, and breaks ties on RBE), the projectile compares the distance travelled
    with no route length and no RBE tie-break: on routes of different length the two pick different bloons (real
    trace ``mine`` tick 3838, ES "Verified against real trace")."""
    from bloonsim.engine.targeting import bloon_static, rows_in_range

    rng = float(mv.get("TargetRange", 0.0))
    rows = rows_in_range(side, gd, ctx, p.x, p.y, rng, camo_ok=p.can_hit_camo, underground_ok=False)
    if rows.size == 0:
        return None
    b = side.bloons
    rows = np.array([r for r in rows if not bool(b.popped[r]) and not hit_before(side, gd, p, int(r))],
                    dtype=np.int64)
    if rows.size == 0:
        return None
    seek = float(mv.get("SeekAngle", 0.0))
    if seek < 180.0:
        half = seek if not ctx.unknowns.seek_angle_is_full_cone else seek / 2.0
        ok = [r for r in rows if _angle_off(p, float(b.x[r]), float(b.y[r])) <= f32(half)]
        rows = np.array(ok, dtype=np.int64)
    if rows.size == 0:
        return None
    mode = mv.get("TargetMode", "First")
    st = bloon_static(gd)
    if mode == "First":
        d = b.distance[rows].astype(np.float64)
        keep = d >= -1.0  # the initial best (-1.0): a bloon further back than that never wins
        rows, key = rows[keep], -d[keep]
        if rows.size == 0:
            return None
    elif mode == "Last":
        key = b.distance[rows].astype(np.float64)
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


def _target_on_collision(p: ProjectileState) -> None:
    """``CTargetMovement::OnCollision`` @0x100411776: target (+0x48) = null; with ActivateCutOffFromSpotter (+0x76)
    the distance travelled (+0x6c) is reset to 0 (whether or not a spotter was used)."""
    m = p.private["mv"]
    m["target"] = None
    if m.get("acs"):
        m["travelled"] = 0.0


def homing_set(side: "SideState", p: ProjectileState, bid: int | None) -> None:
    """Set a Target movement's own target (+0x48) and register it as an observer of that bloon's events."""
    m = p.private["mv"]
    m["target"] = bid
    if bid is not None:
        side.homing.setdefault(int(bid), []).append(p.id)


def _live_task(side: "SideState", tid: int) -> Any:
    t = side.tasks.get(tid)
    if t is not None:
        return t
    for q in side.pending_tasks:
        if q.id == tid:
            return q
    return None


def homing_event(side: "SideState", gd: "GameData", ctx: "StepContext", kind: str, bid: int,
                 new_bid: int | None = None) -> None:
    """[WS9] The bloon events a Target movement observes (CONFIRMED, ES §5.6f), dispatched when they happen:

    * ``"popped"`` (``HandleEvent(CBloonPoppedEvent)`` @0x100411656): target == the popped bloon -> target = the
      event's +0x10, the first child (null without children; ``PopBloon`` sends it right after ConstructChildren,
      0x10010b287, before any child pops);
    * ``"upgraded"`` (@0x100411686, regrow): target = the new bloon;
    * ``"escaped"`` (@0x1004116b6 -> ``OnTargetLost`` @0x100411792): target = null; ActivateCutOffFromSpotter ->
      travelled = 0; TerminateOnNoTarget -> Terminate."""
    pids = side.homing.pop(int(bid), None)
    if not pids:
        return
    for pid in pids:
        p = _live_task(side, pid)
        if p is None or not p.alive or getattr(p, "kind", None) != "projectile":
            continue
        m = p.private.get("mv") or {}
        if m.get("type") != "Target" or m.get("target") != bid:
            continue
        if kind == "escaped":
            m["target"] = None
            if m.get("acs"):
                m["travelled"] = 0.0
            if m.get("term_no_target"):
                terminate(side, gd, ctx, p, task_of(gd, ctx, p))
        else:
            homing_set(side, p, new_bid)


def _move_target(side, gd, ctx, p, task, mv) -> None:  # noqa: ANN001
    """[WS9] ``CTargetMovement::Process`` @0x10041195c (CONFIRMED, ES §5.6f):
    * the stored target (+0x48; moved by the bloon events, :func:`homing_event`) is dropped when popped or
      ``CheckHit``; then ``FindTarget`` gives this tick's target without storing it; none -> Terminate if
      TerminateOnNoTarget (no move), else fly straight;
    * turn: ``cur = w0(atan2(dir))``, ``diff = WrapAngle(atan2f(target - pos) - cur)``, clamped to
      +-DegToRad(TurnSpeed*dt); ``dir = (cosf, sinf)(WrapAngle(cur + delta)) * |dir|``;
    * ``s = Mod.ProjectileSpeed(Speed) * dt``; travelled >= 0 -> travelled += s, else (spotter mode) travelled = 0
      once the projectile is within the spotter's draw range; ``pos += s * dir``; SetDirection(dir);
    * CutOffDistance > 0 and travelled >= it -> OnCutOffEnd and Terminate. Any collision clears the target and,
      with ActivateCutOffFromSpotter, resets travelled (OnCollision @0x100411776)."""
    from bloonsim.engine.targeting import row_of

    b = side.bloons
    m = p.private["mv"]
    tgt = m.get("target")
    row = None
    if tgt is not None:
        r = row_of(side, tgt)
        if r is None or not bool(b.alive[r]) or bool(b.popped[r]) or hit_before(side, gd, p, r):
            m["target"] = None  # 0x1004119bc
        else:
            row = r
    if row is None:
        # FindTarget @0x100411d0c every tick; the result is used but NOT stored in +0x48 (0x1004119c7-0x1004119d2)
        found = _seek(side, gd, ctx, p, mv)
        if found is None:
            if m.get("term_no_target"):
                terminate(side, gd, ctx, p, task)  # 0x100411cd6: no move this tick
                return
        else:
            row = row_of(side, found)
    dx, dy = m["dir"]
    if row is not None:
        # turn (0x1004119d8-0x100411bd5): float32 throughout, cur = MATHS::atan2 in double -> float
        lim = f32(f32(f32(f32(float(mv.get("TurnSpeed", 0.0))) * ctx.dt) * _PI_F) / f32(180.0))
        # 0x100411a0e: atan2f(bloon GetXY - projectile GetXY), world positions, float32 (libm atan2f, which
        # numpy's float32 arctan2 calls)
        wx, wy, ox, oy = _wpos(side, p)
        want = float(np.arctan2(np.float32(f32(f32(float(b.y[row]) + oy) - wy)),
                                np.float32(f32(f32(float(b.x[row]) + ox) - wx))))
        cur = _w0(f32(math.atan2(float(dy), float(dx))))
        diff = _wrap_f(f32(want - cur))
        lo = max(f32(-lim), diff)  # maxss(-lim, diff)
        delta = lim if lim < diff else lo
        ang = _wrap_f(f32(cur + delta))
        ln = f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
        dx, dy = f32(f32(math.cos(ang)) * ln), f32(f32(math.sin(ang)) * ln)
        m["dir"] = (dx, dy)
    # move (0x100411bda-0x100411c92): s = Mod.ProjectileSpeed(Speed) * dt; step = s * dir
    s = f32(f32(snap_value_p(p, "ProjectileSpeed", p.speed)) * ctx.dt)
    tr = m["travelled"]
    if tr >= 0.0:
        m["travelled"] = f32(s + tr)
    elif m.get("acs"):
        sx, sy = m["spot"]
        ex, ey = f32(sx - p.x), f32(sy - p.y)
        if m["spot_r2"] >= f32(f32(ex * ex) + f32(ey * ey)):
            m["travelled"] = 0.0
    # [tv2-ace] CTargetMovement steps the world position too (Neva-Miss darts: real trace wattle_resorts, 3/0)
    _step_world(side, p, f32(s * dx), f32(s * dy))
    p.heading = math.atan2(float(dx), -float(dy))  # SetDirection(dir) (vtable +0x190)
    p.travelled = m["travelled"]
    co = f32(float(mv.get("CutOffDistance", -1.0)))  # ctor -1 (0x10041153b)
    if co > 0.0 and m["travelled"] >= co:
        _cutoff_now(side, gd, ctx, p, task)  # OnCutOffEnd (vtable +0x1b8)
        terminate(side, gd, ctx, p, task)


def _move_goto(side, gd, ctx, p, task, mv) -> None:  # noqa: ANN001
    """[WS9][merge] ``CGoToTargetMovement::Process`` @0x1003f9b20 (CONFIRMED, ES §5.6a): d = point - pos; if
    0.001 >= d.d -> ``OnCutOffEnd`` then ``Terminate`` (whatever DestroyWhenNoTarget says). Else dir = d/|d|,
    new = pos + dt*(Speed*dir) with the raw movement Speed (+0x14); if dir.(point - new) < 0 (overshoot) pos = point,
    else new (SetPosition, vtable +0x58). Neither the heading nor the distance travelled changes. Without a target
    at fire time the point stays the constructor's (0, 0) (ctor @0x1003f970a zeroes +0x14..+0x23; OnWeaponFired
    @0x1003f9adc sets +0x1c only for a bloon), so the projectile flies to the screen origin and terminates there."""
    m = p.private["mv"]
    # [verify2] on the world grid (positions and the point are world coordinates in the game)
    wx, wy, fx, fy = _wpos(side, p)
    lpx, lpy = m["point"]
    px, py = F32(F32(lpx) + F32(fx)), F32(F32(lpy) + F32(fy))
    dx, dy = F32(px - F32(wx)), F32(py - F32(wy))
    d2 = F32(F32(dx * dx) + F32(dy * dy))
    if F32(0.001) >= d2:
        _on_cutoff_end(side, gd, ctx, p, task)
        terminate(side, gd, ctx, p, task)
        return
    ln = F32(np.sqrt(d2))
    ux, uy = F32(dx / ln), F32(dy / ln)
    sp = F32(float(mv.get("Speed", 0.0)))
    dt = F32(ctx.dt)
    nx = F32(F32(wx) + F32(dt * F32(sp * ux)))
    ny = F32(F32(wy) + F32(dt * F32(sp * uy)))
    dot = F32(F32(F32(px - nx) * ux) + F32(F32(py - ny) * uy))
    if F32(0.0) > dot:
        _set_wpos(p, float(px), float(py), fx, fy)
    else:
        _set_wpos(p, float(nx), float(ny), fx, fy)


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

# [VERIFY] CONFIRMED model (CMotionCurveMovement::OnWeaponFired @0x1003fcbdc, ::Process @0x1003fcd82; CCubicBezier
# ::UpdateCache @0x100705fae, ::GetPointAtValue @0x1007061f0, ::GetValue_internal @0x100706266, ::Rotate @0x100706382,
# ::Scale @0x100706634):
# * at fire: each curve (data order P0, P1, P2, P3) is rotated by atan2(fire dir) (+2pi when negative) + AngleOffset
#   (radians; every point in polar form), then scaled by |fire dir| unless ScaleCurvesByDirection is false (default
#   true). Origin = the spawn point. One tower-RNG draw always: delay = r * 2^-31 * RandomDelay.
# * the curve cache: 300 samples B(i/300), i = 0..299, with a running sum of | |B_i| - |B_(i-1)| | (|B_-1| = 0).
#   "Length" = sum[299] - sum[0]: the change of the distance from the origin, NOT the arc length.
# * per tick: if delay > waited: waited += dt, no move. Else s += Speed*dt (no modifier); past the last curve:
#   loops += 1 and, as CalculateMotionCurveLoops(1) = 1 (no data modifier), OnCutOffEnd (land; CollisionType None
#   fires its payload) and Terminate if TerminateAtEndOfCurve. Else t = s/L: t < 1 -> pos = origin +
#   B(trunc(299 t)/300); t >= 1 -> s = 0, next curve, no move this tick (the remainder is dropped).
_TWO_PI_F = 6.2831854820251465
_INV_2_31 = 4.656612873077393e-10


def _bez_pt(c: Any, t: float) -> tuple[float, float]:
    """``GetValue_internal`` in float32: ((u^3 P0 + u^2 (t 3P1)) + u (t^2 3P2)) + t^3 P3."""
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = c
    t = f32(t)
    u = f32(1.0 - t)
    u2 = f32(u * u)
    u3 = f32(u * u2)
    t2 = f32(t * t)
    t3 = f32(t2 * t)
    out = []
    for p0, p1, p2, p3 in ((x0, x1, x2, x3), (y0, y1, y2, y3)):
        a = f32(f32(u3 * p0) + f32(u2 * f32(t * f32(3.0 * p1))))
        a = f32(a + f32(u * f32(t2 * f32(3.0 * p2))))
        out.append(f32(a + f32(t3 * p3)))
    return out[0], out[1]


def _bez_len(c: Any) -> float:
    run = f32(0.0)
    prev = f32(0.0)
    first = None
    for i in range(300):
        x, y = _bez_pt(c, f32(f32(float(i)) / f32(300.0)))
        mag = f32(math.sqrt(f32(f32(x * x) + f32(y * y))))
        run = f32(abs(f32(mag - prev)) + run)
        prev = mag
        if first is None:
            first = run
    return f32(run - first)


def _rot_pt(x: float, y: float, rot: float) -> tuple[float, float]:
    phi = f32(math.atan2(float(y), float(x)))
    if phi < 0.0:
        phi = f32(phi + _TWO_PI_F)
    phi = f32(phi + rot)
    r = f32(math.sqrt(f32(f32(x * x) + f32(y * y))))
    return f32(f32(math.cos(phi)) * r), f32(f32(math.sin(phi)) * r)


def _init_curve(ctx: "StepContext", p: ProjectileState, mv: Any, tctx: "TaskContext") -> None:
    m = p.private["mv"]
    dx, dy = f32(math.sin(p.heading)), f32(-math.cos(p.heading))
    ang = f32(math.atan2(float(dy), float(dx)))
    if ang < 0.0:
        ang = f32(ang + _TWO_PI_F)
    # [hand] a left-handed tower (CBaseTower+0x33e, TowerCommand switch_hand): SwitchHand mirrors every curve (y -> -y)
    # and negates AngleOffset before the rotation (CMotionCurveMovement::OnWeaponFired, engine_semantics.md)
    left = bool(tctx.tower is not None and tctx.tower.flags.get("hand"))
    off = f32(float(mv.get("AngleOffset", 0.0)))
    rot = f32(ang + (f32(-off) if left else off))
    scale = None
    if mv.get("ScaleCurvesByDirection", True) and ctx.unknowns.motion_curve_scale == "auto":
        tp = tctx.target_point
        if tp is not None:
            scale = f32(math.hypot(f32(tp[0]) - p.x, f32(tp[1]) - p.y))
        else:
            scale = f32(1.0)  # a unit direction vector
    curves = []
    for c in mv.get("Curves") or []:
        pts = [_rot_pt(f32(float(px)), f32(-float(py)) if left else f32(float(py)), rot) for px, py in c]
        if scale is not None:
            pts = [(f32(px * scale), f32(py * scale)) for px, py in pts]
        curves.append(tuple(pts))
    m["curves"] = tuple(curves)
    m["lens"] = tuple(_bez_len(c) for c in curves)
    m["origin"] = (f32(p.x), f32(p.y))
    m["idx"] = 0
    m["s"] = 0.0
    m["waited"] = 0.0
    r = tower_rng_next(tctx) if tctx.tower is not None else None  # @0x1003fcd15, drawn even without RandomDelay
    rd = f32(float(mv.get("RandomDelay", 0.0)))
    m["delay"] = f32(f32(f32(float(r)) * f32(_INV_2_31)) * rd) if r is not None else 0.0


def _move_curve(side, gd, ctx, p, task, mv) -> None:  # noqa: ANN001
    m = p.private["mv"]
    dt = f32(ctx.dt)
    if m["delay"] > m["waited"]:
        m["waited"] = f32(m["waited"] + dt)
        return
    spd = f32(float(mv.get("Speed", 0.0)))
    s = f32(f32(spd * dt) + m["s"])
    m["s"] = s
    curves = m["curves"]
    i = m["idx"]
    if i >= len(curves):
        if p.landed:
            return
        _cutoff_now(side, gd, ctx, p, task)
        if mv.get("TerminateAtEndOfCurve"):
            terminate(side, gd, ctx, p, task)
        return
    ln = m["lens"][i]
    t = f32(s / ln) if ln != 0.0 else math.inf
    if not t < 1.0:
        m["s"] = 0.0
        m["idx"] = i + 1
        return
    c = curves[i]
    k = int(f32(299.0 * t))
    lx, ly = _bez_pt(c, f32(f32(float(k)) / f32(300.0)))
    t2 = f32(f32(f32(spd * dt) + s) / ln)
    k2 = int(f32(299.0 * min(max(t2, 0.0), 1.0)))
    nx2, ny2 = _bez_pt(c, f32(f32(float(k2)) / f32(300.0)))
    if (nx2, ny2) != (lx, ly):
        p.heading = math.atan2(float(nx2 - lx), -float(ny2 - ly))
    ox, oy = m["origin"]
    # [verify2] origin + curve point on the world grid (CMotionCurveMovement sets a world position)
    wx0, wy0, fx, fy = _wpos(side, p)
    nwx, nwy = f32(f32(ox + fx) + lx), f32(f32(oy + fy) + ly)
    p.travelled = f32(p.travelled + f32(math.hypot(nwx - wx0, nwy - wy0)))
    _set_wpos(p, nwx, nwy, fx, fy)


def _orbit_pos(cx: float, cy: float, angle_deg: float, off: float) -> tuple[float, float]:
    """``tower + GetVector2FromAngle(angle, 1) * Offset`` in float32 (game angle: 0 = +x, clockwise on screen)."""
    a = math.radians(float(angle_deg))
    vx, vy = f32(math.cos(a)), f32(math.sin(a))
    o = f32(off)
    return f32(f32(cx) + f32(vx * o)), f32(f32(cy) + f32(vy * o))


def _move_rotate(side, gd, ctx, p, task, mv) -> None:  # noqa: ANN001
    """``CRotateAroundTowerMovement::Process`` @0x10040fdb0 ([VERIFY] CONFIRMED): angle += Speed*dt (x +1 for the
    right hand); pos = tower + Offset * (cos, sin)(angle) (game frame); TerminateOnCompletedRevolution -> terminate
    once angle >= InitialAngle + 360 (or < InitialAngle). No tower -> OnCutOffEnd + Terminate."""
    m = p.private["mv"]
    tower = side.towers.get(p.owner_tower) if p.owner_tower else None
    if tower is not None:
        m["center"] = (f32(tower.x), f32(tower.y))
    hand = -1.0 if tower is not None and tower.flags.get("hand") else 1.0  # [hand] +1 right / -1 left
    step = f32(f32(float(mv.get("Speed", 0.0)) * f32(ctx.dt)) * f32(hand))
    m["angle"] = f32(step + m["angle"])
    m["turned"] = f32(m["turned"] + abs(step))
    cx, cy = m["center"]
    _, _, fx, fy = _wpos(side, p)
    wx, wy = _orbit_pos(f32(cx + fx), f32(cy + fy), m["angle"], float(mv.get("Offset", 0.0)))  # [verify2] world
    _set_wpos(p, wx, wy, fx, fy)
    p.heading = math.radians(float(m["angle"])) + math.pi  # tangent (sim frame), cosmetic
    init = f32(float(mv.get("InitialAngle", 0.0)))
    if mv.get("TerminateOnCompletedRevolution") and (init > m["angle"] or m["angle"] >= f32(init + f32(360.0))):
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
    # [merge] no RemoveOnRoundEnd override: the key defaults to false for every projectile (ES §5.1a), so a grab
    # without the key survives the round end (the old return_to_sender_survives_round_end knob is settled).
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
    # [seg-b] CONFIRMED OnWeaponFired @0x100403918-0x10040392b: StartOnTarget calls the task's vtable +0x58 with the
    # bloon position = CBasePositionableObject::SetPosition @0x100079e9c, which writes the position (+0xb0) only: the
    # previous position keeps the spawn (launch) point. Real trace wattle_resorts tick 30993: Bloonchipper 661's grab
    # 4282 on a ZOMG has x/y on the ZOMG and px/py 25 u out from the chipper (its launch point).
    p.x = f32(float(b.x[r]))
    p.y = f32(float(b.y[r]))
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
    _step_world(side, p, step[0], step[1])  # [verify2] world grid
    p.travelled = f32(p.travelled + f32(math.hypot(step[0], step[1])))
    ox, oy = m["origin"]
    if m["returning"]:
        from bloonsim.engine.targeting import field_origin

        fo = field_origin(side)
        b.x[r] = F32(f32(f32(f32(float(b.x[r]) + fo[0]) + step[0]) - fo[0]))  # [verify2] PullTarget, world grid
        b.y[r] = F32(f32(f32(f32(float(b.y[r]) + fo[1]) + step[1]) - fo[1]))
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
    its payload (as in :func:`_cutoff`).

    [VERIFY] ``CHarpoon::OnCutOffEnd`` @0x1003c8200 (MOAB Takedown) overrides it: with its target (the fired-at
    bloon, +0x320) still there, **every** sub-task fires at that bloon (Damage 20000 + Kill); without it the harpoon
    terminates."""
    if task.type == "Harpoon":
        from bloonsim.engine.targeting import row_of

        tb = p.private["mv"].get("carried", p.target_bloon)
        r = row_of(side, tb) if tb is not None else None
        if r is None or not bool(side.bloons.alive[r]):
            terminate(side, gd, ctx, p, task)
            return
        p.landed = True
        idx = tuple(i for i in range(len(task.children)) if i not in set(task.params.get("DisabledTasks") or ()))
        _run_children(side, gd, ctx, p, task, idx, hit_row=r,
                      at=(float(side.bloons.x[r]), float(side.bloons.y[r])))
        return
    p.landed = True
    if p.private["collision"] == NONE and not p.private.get("payload_fired"):
        p.private["payload_fired"] = True
        _run_children(side, gd, ctx, p, task, p.private["on_term"], hit_row=None, at=(p.x, p.y))
