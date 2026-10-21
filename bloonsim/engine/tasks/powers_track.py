"""Track powers (category ``Track``): power-tower context and the binary-only task types.  [pw-track]

Every track power goes through ``CPowerFactory::FirePowerTasks`` @0x10012b5aa (``match.powers._fire_power_tasks``):

* **A power tower is created for PlacementMode InstantUse (1), Tower (2) and TargetTower (3)** (0x10012b729-0x10012b77f;
  enum ``Card, InstantUse, Tower, TargetTower`` built at 0x10003a77d), added to the tower manager with +0x33c set
  (0x10012b7e0, no spawned event, so no clock() reseed) and flagged for removal (+0x184 = 1, 0x10012b9ee) after
  its weapon fired. Live tasks keep a counted reference to it (``CWeaponTask::SetUserTower``), so its position and RNG
  stay usable.
* **Position.** A placed power uses the drop point. An InstantUse power is fired by ``CPowerButton::FirePower``
  @0x100465736 at the screen point ``(W - W * slot, H / 2)`` (0x100465855-0x100465890, integer arithmetic, ``W, H`` =
  ``CGlobalVariables+0/+4`` = 512 x 384 on the recorded Steam layout, the same values that give the grid cells
  21 x 24). With ``PlacementPosition`` (SPowerInfo +0x140/+0x144, parsed at 0x10012c3b1) FirePowerTasks replaces it
  by the field's map rect (``CGame::GetMapArea``) corner: field 0 ``(x0, y0) + P``, field 1 ``(x1, y1) - P``
  (0x10012b636-0x10012b6b9). Spike Storm's [120, 160] is therefore the centre of either field.
* **Weapon target.** Unless the weapon's target mode (+0xf0) is ManualActive / ManualPassive / None, the weapon target
  is picked by the tower's TargetingMode (First for every track tower) with ``GetFirstBloon(pos, Mod.TargetRange)``
  (0x10012b83d-0x10012b9de). The getters read the bloon manager's filter pointer +0x48, which every
  ``CBaseTower::ProcessWeapon`` points back at the manager's own empty ``CBloonTargetingFilter`` (+0x50) when it
  returns (0x1002b31f7-0x1002b31ff; ctor @0x10010714c): camo and underground bloons are eligible.
* **CWeapon::Fire** @0x10036db8e then gives every root task the weapon and user tower, ``CanHitCamo`` = the weapon's
  ``CanSelfTargetCamo`` if present, else ``Mod.CanTargetCamo(tower CanTargetCamo)`` (0x10036dd7a-0x10036de31; true for
  every track tower) and fires it at ``(target, launch position, target - launch)``.
* **Root projectiles get no bloon** ([fix-manual], :func:`run_root_tasks`). ``CWeapon::Fire`` passes the weapon
  target +0xc8 to every root task (0x10036df97) and ``CProjectile::FireAt`` @0x10041a02e stores it unconditionally
  (+0x2e8, 0x10041a051; nothing in FireAt clears it, and tower darts keep theirs: park trace, Dartling projectiles
  carry their weapon's target). Yet all three Monkey Acid blobs of the park trace (slot 0, ticks 1965 / 4423 /
  16968) are recorded with target 0 at creation, with Red / Pink / Lead bloons 2.0 / 3.9 / 10.2 px from the drop
  point, inside ``Mod.TargetRange`` 12.5. So the GetFirstBloon of FirePowerTasks returned null there; the static code
  does not show why (same bloon manager, filter +0x48 reset to the empty +0x50 by every user, bloons active and
  unpopped). The sim models the observation for the root ``Projectile`` / ``RBEProjectile`` / ``Harpoon`` tasks only
  (blobs and bundle piles: Continual collision without terminate tasks, so the target has no effect besides the
  recorded field). [s-bolt] Lightning Bolts' first bolt (FireOverTime FireAt bloon) gets no bloon either: session S
  trace (Sandbox park, recorder v5) frame 9321, 13 camo Reds within 80 px of the drop point (range 6250 world), the
  CChainWeaponTask born with target 0 and no CApplyDamageTask, no bloon hurt; the live task's second bolt (9352,
  GetClosestBloon) pops Red 457, so the chain itself can hit those camo Reds. Why FirePowerTasks' getter returns
  null is still not visible statically (lldb check = break at 0x10012b9de after placing Monkey Acid on bloons and
  read rax (target) and the range xmm0 at 0x10012b88e); the sim models the observation.

``power_context`` applies these to every track power, Red Hot Spikes included (its pile hits camo bloons;
:data:`LEGACY_CONTEXT_POWERS` is empty; see docs/simulator/powers/track.md).

Task types implemented here (all CONFIRMED statically, addresses in the docstrings): ``FireOverTime`` (Lightning
Bolts), ``ScreenWipe`` (Juggerlanche), ``CreateAtPathPoint`` (Shield). Everything else the track powers use
(Projectile with Continual/Once collision, RBEProjectile, Glue, AreaOfEffect with Duration, TimerFire, MultiFire,
RandomFire, MotionCurve, ChainTasks, MultiLayerDamage, RBEDamage) is the generic engine code.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from bloonsim.constants import FIELD_ORIGIN, SIDE_HEIGHT, SIDE_WIDTH
from bloonsim.engine.tasks import TaskContext, add_live_task, register, register_live, run_task
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.powers import PowerDef
    from bloonsim.data.towers import TaskSpec, WeaponSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.match.state import MatchState

F32 = np.float32

#: ``CGlobalVariables+0/+4`` (screen width, height) of the recorded Steam layout (trace match record screen_w/h
#: 512 x 384; ``constants.GRID_CELL_PX`` = int(512 / 24), int(384 / 16)).
SCREEN_PX: tuple[int, int] = (512, 384)

#: Track powers fired with the pre-pw-track WS4 context (``tctx.ref == ()``, ``can_hit_camo`` False, origin = tower
#: position, no weapon target). Empty: Red Hot Spikes used to be kept here for golden compatibility, but
#: ``CWeapon::Fire`` gives its pile camo detection like every other track power (0x10036dd7a-0x10036de31; audit
#: docs/review/python_reference_audit_2026-10-18.md E1), so it now gets the full :func:`power_context`.
LEGACY_CONTEXT_POWERS: frozenset[str] = frozenset()

_LEHMER_UNIT = F32(4.656612873077393e-10)  # @0x100b15710, used by CScreenWipeTask::FireAt 0x10060c6fc
_NO_RETARGET_MODES = frozenset({"ManualActive", "ManualPassive"})  # CFireOverTimeTask::Process 0x1004a7e9e-0x1004a7ea8


# ----------------------------------------------------------------------------------------------------------
# power tower position and context (match.powers hooks)
# ----------------------------------------------------------------------------------------------------------


def instant_use_position(ms: "MatchState", gd: "GameData", player: int, pd: "PowerDef") -> tuple[float, float]:
    """Side-local position of an InstantUse power's tower (see the module doc): ``FirePower`` puts it at
    ``(W - W * slot, H / 2)`` screen = world coordinates; ``PlacementPosition`` moves it to the field rect corner
    plus/minus the offset. The field is the caster's own (TargetingSide Self)."""
    side = ms.sides[player]
    ox, oy = FIELD_ORIGIN.get(side.map_side, (0.0, 0.0))
    if pd.placement_position is not None:
        px, py = f32(float(pd.placement_position[0])), f32(float(pd.placement_position[1]))
        if player == 0:  # addps (x0, y0) + P (0x10012b689-0x10012b698)
            wx, wy = f32(f32(ox) + px), f32(f32(oy) + py)
        else:  # subps (x1, y1) - P (0x10012b6a7-0x10012b6b6)
            wx, wy = f32(f32(ox + SIDE_WIDTH) - px), f32(f32(oy + SIDE_HEIGHT) - py)
    else:
        w, h = SCREEN_PX
        wx, wy = float(w - w * player), float(int(h / 2))  # cvtsi2ss of the int results (0x10046586e-0x100465888)
    return f32(wx - ox), f32(wy - oy)


def _any_target(side: "SideState", gd: "GameData", ctx: "StepContext", mode: str, x: float, y: float,
                r: float) -> int | None:
    """``CBloonManager::Get{First,Last,Closest,Strongest}Bloon(pos, r)`` with the manager's default (empty) filter:
    camo and underground bloons are eligible; popped / locked / inactive ones are not (ES §4.2-4.3)."""
    from bloonsim.engine import targeting as T

    rows = T.rows_in_range(side, gd, ctx, x, y, r, camo_ok=True, underground_ok=True)
    if rows.size == 0:
        return None
    return T.find_target(side, gd, ctx, rows, mode, (x, y))


def power_context(ms: "MatchState", gd: "GameData", ctx: "StepContext", pd: "PowerDef", w: "WeaponSpec",
                  tctx: TaskContext) -> TaskContext:
    """The FirePowerTasks / CWeapon::Fire context of a track power's root tasks (module doc): task reference,
    camo detection, CanTargetUnderground, launch position, weapon target and its direction."""
    tower = tctx.tower
    if pd.type_name in LEGACY_CONTEXT_POWERS or tower is None:
        return tctx
    from bloonsim.engine.targeting import field_origin, row_of
    from bloonsim.engine.towers import tower_field
    from bloonsim.engine.weapons import _underground_ok, launch_position, weapon_camo, weapon_range

    side = tctx.side
    wo = field_origin(side)
    lx, ly = launch_position(gd, tower, world=wo)
    target = None
    # weapon mode ManualActive / ManualPassive / None (+0xf0 in {0x40, 0x80, 0x200}) -> no target; else the tower's
    # TargetingMode (+0x244) picks the getter from the tower position (switch 0x10012b83d-0x10012b9de)
    mode = w.params.get("SelfTargetMode") or tower_field(gd, tower, "TargetingMode", "First") or "First"
    if mode in ("First", "Last", "Close", "Strong"):
        target = _any_target(side, gd, ctx, mode, tower.x, tower.y, weapon_range(tower, w))
    extra = dict(tctx.extra)
    extra["underground_ok"] = _underground_ok(ctx, w)
    heading = None
    if target is not None:
        r = row_of(side, target)
        if r is not None:  # CWeapon::Fire 0x10036dff1-0x10036e024: dir = target - tower launch position (float32)
            dx = f32(float(side.bloons.x[r]) - lx)
            dy = f32(float(side.bloons.y[r]) - ly)
            heading = math.atan2(dx, -dy)
            extra["dir"] = (dx, dy, heading)
    return dataclasses.replace(tctx, ref=("weapon", w.folder, w.file), path=(), origin=(f32(lx), f32(ly)),
                               target_point=(f32(lx), f32(ly)), target_bloon=target, heading=heading,
                               can_hit_camo=weapon_camo(gd, tower, w), extra=extra)


#: Root task types fired with no bloon by a track power (module doc, "Root projectiles get no bloon"). [s-bolt]
#: FireOverTime too: Lightning Bolts' first bolt gets no bloon either (session S trace, Sandbox park, activation
#: frame 9321: 13 camo Reds 20-80 px from the drop point, the CChainWeaponTask born with target 0, no damage task,
#: no bloon hurt; the second bolt at 9352, GetClosestBloon from the live task, pops Red 457; use 8690: empty field).
#: Same null as the park Monkey Acid blobs (audit E2 / R5); the sim used to give the first bolt GetFirstBloon's pick.
NO_TARGET_ROOT_TYPES: frozenset[str] = frozenset({"Projectile", "RBEProjectile", "Harpoon", "FireOverTime"})


def root_task_context(task: "TaskSpec", tctx: TaskContext) -> TaskContext:
    """The context a track power's root ``task`` is fired with: :func:`power_context`'s, without the weapon target
    for a root projectile (park trace: the Monkey Acid blob's CProjectile+0x2e8 is null, module doc) and for a root
    FireOverTime ([s-bolt]: Lightning Bolts' first bolt, session S trace 9321). The direction and heading stay
    (they only matter for a moving or spreading projectile)."""
    if task.type in NO_TARGET_ROOT_TYPES and tctx.target_bloon is not None:
        return dataclasses.replace(tctx, target_bloon=None)
    return tctx


def run_root_tasks(tasks: Any, tctx: TaskContext) -> None:
    """``engine.tasks.run_tasks`` over a track power weapon's root list, each task with :func:`root_task_context`."""
    for i, task in enumerate(tasks):
        c = root_task_context(task, tctx)
        if c.ref:
            run_task(task, dataclasses.replace(c, path=c.path + (i,), extra=dict(c.extra)))
        else:
            run_task(task, c)


def _weapon_of(tctx: TaskContext) -> "WeaponSpec | None":
    if not tctx.ref:
        return None
    from bloonsim.engine.tasks import weapon_of_ref
    from bloonsim.engine.tasks.core import _policy

    try:
        return weapon_of_ref(tctx.gd, tctx.ref, _policy(tctx.ctx))
    except KeyError:
        return None


def _live_ctx(side: "SideState", gd: "GameData", ctx: "StepContext", st: Any) -> TaskContext:
    """Context of a live task of this module: like ``core._ctx_from_live`` but with the counted user tower (the power
    tower is not in ``side.towers``)."""
    ref, path = st.task_ref
    tower = side.towers.get(st.owner_tower) if st.owner_tower else None
    if tower is None:
        tower = st.user_tower
    return TaskContext(side=side, gd=gd, ctx=ctx, owner_player=st.owner_player, tower=tower,
                       weapon_slot=st.weapon_slot, origin=st.origin, modifier_snapshot=st.modifier_snapshot,
                       path=path, ref=ref, can_hit_camo=st.can_hit_camo,
                       extra={"underground_ok": bool(st.underground_ok)})


def _spec(gd: "GameData", ctx: "StepContext", st: Any) -> "TaskSpec":
    from bloonsim.engine.tasks.core import _live_spec

    return _live_spec(gd, ctx, st)


# ----------------------------------------------------------------------------------------------------------
# FireOverTime (Lightning Bolts)
# ----------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class FireOverTimeState:
    """A live ``CFireOverTimeTask`` (ctor @0x1004a7ce8; ReadTask 0x1000b17bd-0x1000b1844: Duration +0x1d8,
    Tick +0x1dc; +0x1e0 tick timer, +0x1e4 elapsed, +0x1e8 position, +0x1f0 bloon, +0x1f8 weapon target mode,
    +0x1fc range)."""

    id: int
    owner_tower: int
    owner_player: int
    task_ref: tuple[Any, ...]
    origin: tuple[float, float]
    duration: float
    tick: float
    timer: float = 0.0
    elapsed: float = 0.0
    target_bloon: int | None = None
    retarget: bool = True
    range: float = 0.0
    can_hit_camo: bool = False
    underground_ok: bool = False
    weapon_slot: int | None = None
    modifier_snapshot: tuple[Any, ...] = ()
    user_tower: Any = None
    kind: str = "fireovertime"
    alive: bool = True
    remove_on_round_end: bool = False
    spec: Any = None


def _fot_fire(task: "TaskSpec", tctx: TaskContext, st: FireOverTimeState) -> None:
    """``CFireOverTimeTask::FireSubTasks`` @0x1004a7d9a: every sub-task is constructed, added to the task manager and
    fired at ``(bloon +0x1f0, position +0x1e8, direction (0, 0))``."""
    from bloonsim.engine.tasks.core import run_children

    run_children(task, tctx, None, target_bloon=st.target_bloon, hit_row=None, origin=st.origin,
                 target_point=st.origin, heading=None)


@register("FireOverTime")
def fire_over_time(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CFireOverTimeTask::FireAt`` @0x1004a7d32: keeps the bloon and position, range = ``Mod.TargetRange(weapon
    TargetRange)`` (0x1004a7d4a-0x1004a7d6d), copies the weapon's target mode, fires the sub-tasks **at once** and sets
    the tick timer to 0 (the elapsed time stays at its ctor 0). The live kind "fireovertime" does the rest."""
    from bloonsim.engine.weapons import weapon_range

    p = task.params
    w = _weapon_of(tctx)
    tower = tctx.tower
    rng = 0.0
    retarget = True
    if w is not None and tower is not None:
        rng = weapon_range(tower, w)
        from bloonsim.engine.weapons import weapon_mode

        retarget = weapon_mode(tower, w) not in _NO_RETARGET_MODES
    st = FireOverTimeState(id=tctx.ctx.new_id(), owner_tower=tower.id if tower is not None else 0,
                           owner_player=tctx.owner_player, task_ref=(tctx.ref, tctx.path),
                           origin=(f32(tctx.origin[0]), f32(tctx.origin[1])),
                           duration=f32(float(p.get("Duration", 0.0))), tick=f32(float(p.get("Tick", 0.0))),
                           target_bloon=tctx.target_bloon, retarget=retarget, range=f32(rng),
                           can_hit_camo=tctx.can_hit_camo,
                           underground_ok=bool(tctx.extra.get("underground_ok", False)),
                           weapon_slot=tctx.weapon_slot, modifier_snapshot=tctx.modifier_snapshot,
                           user_tower=tower, spec=None if tctx.ref else task)
    _fot_fire(task, tctx, st)
    add_live_task(tctx.side, tctx.ctx, st)


@register_live("fireovertime")
def live_fire_over_time(side, gd, ctx, st) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``CFireOverTimeTask::Process`` @0x1004a7e70 (float32):

    1. while ``timer >= Tick``: unless the weapon mode is ManualActive / ManualPassive, bloon =
       ``GetClosestBloon(position, range)`` (default filter, see the module doc); FireSubTasks; ``timer -= Tick``;
    2. ``elapsed >= Duration`` -> Terminate;
    3. ``timer += dt``, ``elapsed += dt`` (movsldup/addps 0x1004a7f25-0x1004a7f30, also after Terminate).

    Lightning Bolts (Duration 7, Tick 0.5) therefore strikes at FireAt and then every 30 ticks while the elapsed time
    is below 7 s: 15 bolts (ChainTasks NumPersists 4, NumJumps 3, CutOffDistance 150, Plasma 2)."""
    tick = F32(st.tick)
    if tick > F32(0.0):
        spec = None
        while F32(st.timer) >= tick:
            if spec is None:
                spec = _spec(gd, ctx, st)
            tctx = _live_ctx(side, gd, ctx, st)
            if st.retarget:
                st.target_bloon = _any_target(side, gd, ctx, "Close", st.origin[0], st.origin[1], st.range)
            _fot_fire(spec, tctx, st)
            st.timer = float(F32(F32(st.timer) - tick))
    if F32(st.elapsed) >= F32(st.duration):
        st.alive = False
    st.timer = float(F32(F32(st.timer) + F32(ctx.dt)))
    st.elapsed = float(F32(F32(st.elapsed) + F32(ctx.dt)))


# ----------------------------------------------------------------------------------------------------------
# ScreenWipe (Juggerlanche)
# ----------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class ScreenWipeState:
    """A live ``CScreenWipeTask`` (ctor @0x10060c3e2; ReadTask 0x1000b1a53-0x1000b1b86: Count +0x1e0 (uint16), Duration
    +0x1d8, SpeedMultiplierRange +0x1f4/+0x1f8; +0x1dc elapsed, +0x1e4 start point, +0x1ec direction, +0x200 offsets,
    +0x218 speed multipliers)."""

    id: int
    owner_tower: int
    owner_player: int
    task_ref: tuple[Any, ...]
    origin: tuple[float, float]  # the start point (side-local)
    duration: float
    offsets: list[float] = field(default_factory=list)
    multipliers: list[float] = field(default_factory=list)
    elapsed: float = 0.0
    can_hit_camo: bool = False
    underground_ok: bool = False
    weapon_slot: int | None = None
    modifier_snapshot: tuple[Any, ...] = ()
    user_tower: Any = None
    kind: str = "screenwipe"
    alive: bool = True
    remove_on_round_end: bool = False
    spec: Any = None


def _shuffle(values: list[float], tctx: TaskContext, oob: float) -> list[float]:
    """``std::random_shuffle(begin, end, TowerRNG&)`` @0x10060c842 exactly as compiled: for ``k = 0 .. n-2`` with
    ``d = n - k``: one MINSTD step of the user tower's RNG, ``j = state mod d`` (unsigned divl) and
    ``swap(a[k], a[k + 1 + j])``. ``a[n]`` (index ``k + d``) is one past the end: the vector's spare capacity slot
    (Count 15 -> capacity 16), never written, so its value is ``UnknownsConfig.screen_wipe_oob_slot_value``."""
    from bloonsim.engine.projectiles import tower_rng_next

    n = len(values)
    if n < 2:
        return list(values)
    arr = list(values) + [oob]
    d = n
    for k in range(n - 1):
        s = tower_rng_next(tctx)
        j = (int(s) & 0xFFFFFFFF) % d if s is not None else 0
        arr[k], arr[k + 1 + j] = arr[k + 1 + j], arr[k]
        d -= 1
    return arr[:n]


@register("ScreenWipe")
def screen_wipe(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CScreenWipeTask::FireAt`` @0x10060c4c6 (float32; nothing is fired yet):

    * ``slot`` = the field owner's slot (profile +0x9c); map rect ``(x0, x1, y0)`` = CMap+0x68/+0x70 (world).
      Start point = ``(slot ? x0 : x1, y0)``, direction (0, 1) (0x100b0da30).
    * ``step = (x1 - x0) / (Count + 1)``; for ``i = 1 .. Count``: offset ``i * step``, negated on slot 0; then one MINSTD
      step of the user tower's RNG per offset: ``mult = (hi - lo) * f32(state) * 4.656613e-10 + lo``
      (SpeedMultiplierRange).
    * The offsets (not the multipliers) are shuffled with the user tower's RNG (:func:`_shuffle`).

    Juggerlanche: 15 juggernauts on a 15-px grid of the 240-px field (local x 15 .. 225, measured from the centre
    line), entering at the top edge in a shuffled order."""
    from bloonsim.engine.projectiles import tower_rng_next

    p = task.params
    side = tctx.side
    ox, oy = FIELD_ORIGIN.get(side.map_side, (0.0, 0.0))
    x0, x1, y0 = f32(ox), f32(ox + SIDE_WIDTH), f32(oy)
    slot = int(side.index)
    count = int(p.get("Count", 0)) & 0xFFFF
    sm = p.get("SpeedMultiplierRange") or (1.0, 1.0)
    lo, hi = f32(float(sm[0])), f32(float(sm[1]) if len(sm) > 1 else 1.0)
    start = (x0 if slot != 0 else x1, y0)
    offsets: list[float] = []
    mults: list[float] = []
    if count:
        step = F32(F32(F32(x1) - F32(x0)) / F32(float(count + 1)))
        for i in range(1, count + 1):
            v = F32(F32(float(i)) * step)
            if slot == 0:
                v = -v
            offsets.append(float(v))
            s = tower_rng_next(tctx)
            u = F32(F32(float(int(s) if s is not None else 0)) * _LEHMER_UNIT)
            mults.append(float(F32(F32(F32(hi - lo) * u) + F32(lo))))
        oob = float(tctx.ctx.unknowns.screen_wipe_oob_slot_value)
        offsets = _shuffle(offsets, tctx, oob)
    tower = tctx.tower
    st = ScreenWipeState(id=tctx.ctx.new_id(), owner_tower=tower.id if tower is not None else 0,
                         owner_player=tctx.owner_player, task_ref=(tctx.ref, tctx.path),
                         origin=(f32(start[0] - ox), f32(start[1] - oy)),
                         duration=f32(float(p.get("Duration", 0.0))), offsets=offsets, multipliers=mults,
                         can_hit_camo=tctx.can_hit_camo, underground_ok=bool(tctx.extra.get("underground_ok", False)),
                         weapon_slot=tctx.weapon_slot, modifier_snapshot=tctx.modifier_snapshot, user_tower=tower,
                         spec=None if tctx.ref else task)
    add_live_task(side, tctx.ctx, st)


def _wipe_fire(task: "TaskSpec", tctx: TaskContext, st: ScreenWipeState, offset: float, mult: float) -> None:
    """``CScreenWipeTask::FireSubTasks(CVec2 (offset, 0), mult)`` @0x10060ca58: every sub-task gets a
    ``CTowerStatModifier`` with ProjectileSpeed ``(x mult + 0)`` (+0xa8/+0xac, the pair ``CalculateProjectileSpeed``
    @0x1002b773e reads at node+0xd0/+0xd4) and ``FireAt(no bloon, start + (offset, 0), (0, 1))``."""
    from bloonsim.engine.projectiles import spawn_projectile
    from bloonsim.engine.tasks.core import _disabled, child_ctx

    side = tctx.side
    ox, oy = FIELD_ORIGIN.get(side.map_side, (0.0, 0.0))
    wx = f32(f32(st.origin[0] + ox) + f32(offset))
    wy = f32(f32(st.origin[1] + oy) + f32(0.0))
    pos = (f32(wx - ox), f32(wy - oy))
    heading = math.pi  # (0, 1): down in the side frame (sim heading 0 = up, clockwise)
    dis = _disabled(task)
    for i, child in enumerate(task.children):
        if i in dis:
            continue
        extra = dict(tctx.extra)
        extra["dir"] = (0.0, 1.0, heading)
        cctx = child_ctx(tctx, i, origin=pos, target_point=pos, heading=heading, target_bloon=None, hit_row=None,
                         extra=extra)
        if child.type in ("Projectile", "Harpoon", "RBEProjectile"):
            pr = spawn_projectile(side, tctx.gd, tctx.ctx, child, tctx=cctx)
            pr.speed = float(F32(F32(F32(pr.speed) * F32(mult)) + F32(0.0)))
        else:
            run_task(child, cctx)


@register_live("screenwipe")
def live_screen_wipe(side, gd, ctx, st) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``CScreenWipeTask::Process`` @0x10060c8c0: no offsets left -> Terminate. While ``Duration > elapsed``: pop the
    first offset and multiplier, FireSubTasks, ``elapsed += dt`` (one juggernaut per tick); otherwise every remaining
    one is fired at once and both lists are cleared. Juggerlanche (15, 0.5 s) fires one per tick over 15 ticks."""
    if not st.offsets:
        st.alive = False
        return
    spec = _spec(gd, ctx, st)
    tctx = _live_ctx(side, gd, ctx, st)
    if F32(st.duration) > F32(st.elapsed):
        off = st.offsets.pop(0)
        m = st.multipliers.pop(0)
        _wipe_fire(spec, tctx, st, off, m)
        st.elapsed = float(F32(F32(st.elapsed) + F32(ctx.dt)))
        return
    for off, m in zip(list(st.offsets), list(st.multipliers)):
        _wipe_fire(spec, tctx, st, off, m)
    st.offsets.clear()
    st.multipliers.clear()


# ----------------------------------------------------------------------------------------------------------
# CreateAtPathPoint (Shield)
# ----------------------------------------------------------------------------------------------------------

#: ``STrack`` ctor @0x1003fa474: PathPointDistanceFromEnd (+0x34) and SentPathPointDistanceFromEnd (+0x38) default to
#: 80 (0x100b1f7a0) when ``<map>_left.map`` lacks them (CTrackList::LoadTrackDetails @0x1003fae98, unscaled reads).
SHIELD_DISTANCE_DEFAULT = 80.0
#: ``CreateOnPath`` duplicate test: a point is skipped when ``16 > d^2`` to an earlier one (0x100b105bc).
_DUP_D2 = F32(16.0)


def shield_points(side: "SideState", gd: "GameData", ctx: "StepContext") -> list[tuple[float, float]]:
    """The points ``CCreateAtPathPointTask::FireAt`` @0x100334e04 creates its sub-tasks at (side-local):

    * paths = ``CPathManager::GetPaths`` @0x100242a7e: one per spawn-flagged node (+0x68), in that order, keyed by the
      node (GeneratePath(i) @0x100241f82);
    * the send path (key == CMap+0x48 BloonSendPath) uses ``SentPathPointDistanceFromEnd`` unless the send node is a
      natural spawn node (``CMap::IsBloonSendPathShared`` @0x100228f14 over CMap+0x30 =
      ``GetNaturalBloonSpawnNodes`` @0x100242758, 0x10022815d), then ``PathPointDistanceFromEnd``; it is skipped when
      neither shared nor generated (mgr+0x30e0 null: the map has no BloonSendPath key, impossible with 6.24 data);
      every other path uses ``PathPointDistanceFromEnd``;
    * ``CreateOnPath`` @0x100334ff4: ``Move(GetPathLength() - distance)``; with +0x1d8 (ctor @0x100334d6e: true) a point
      closer than 4 to an earlier point (``16 > d^2``) is skipped.

    INFERRED: with a pattern modifier, CMap+0x30 = the pattern entries mapped through the spawn nodes (as the sim's
    spawning reads them; raw entries give the same verdict on every 6.24 map); the route of a spawn node =
    ``engine.paths.side_routes``."""
    from bloonsim.engine.bloons import field_routes

    m = gd.map(side.map_name)
    msd = m.sides[side.map_side]
    raw = getattr(m.sides.get("left") or msd, "raw_map", None) or {}
    d_nat = F32(float(raw.get("PathPointDistanceFromEnd", SHIELD_DISTANCE_DEFAULT)))
    d_sent = F32(float(raw.get("SentPathPointDistanceFromEnd", SHIELD_DISTANCE_DEFAULT)))
    if msd.spawn_pattern:
        natural = {msd.spawn_nodes[i] for row in msd.spawn_pattern for i in row if 0 <= i < len(msd.spawn_nodes)}
    else:
        natural = {0}  # GetNaturalBloonSpawnNodes without path modifiers: [0] (0x100242816)
    shared = msd.bloon_send_path in natural
    routes = field_routes(side, gd, ctx)
    ox, oy = FIELD_ORIGIN.get(side.map_side, (0.0, 0.0))
    out: list[tuple[float, float]] = []
    world: list[tuple[np.float32, np.float32]] = []
    for node in msd.spawn_nodes:
        rt = routes.get(node)
        if rt is None:
            continue
        dist = d_nat if (node != msd.bloon_send_path or shared) else d_sent
        x, y = rt.position_at(float(F32(F32(rt.length) - dist)))
        wx, wy = F32(F32(x) + F32(ox)), F32(F32(y) + F32(oy))
        if any(_DUP_D2 > F32(F32(F32(px - wx) * F32(px - wx)) + F32(F32(py - wy) * F32(py - wy)))
               for px, py in world):
            continue
        world.append((wx, wy))
        out.append((float(F32(x)), float(F32(y))))
    return out


@register("CreateAtPathPoint")
def create_at_path_point(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CCreateAtPathPointTask::FireAt`` @0x100334e04: every sub-task (ConstructSubTasks, no filter) is fired at each
    :func:`shield_points` point with the FireAt bloon, then the task terminates (Process is empty). Shield: a
    ParticleEffect and an Effect (cosmetic) and an RBEProjectile (MaxRBE 200, MinRequiredPathTraversal 0.8) per exit."""
    from bloonsim.engine.tasks.core import run_children

    for x, y in shield_points(tctx.side, tctx.gd, tctx.ctx):
        pos = (f32(x), f32(y))
        run_children(task, tctx, None, origin=pos, target_point=pos, hit_row=None)
