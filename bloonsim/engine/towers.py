"""Tower runtime state and the TOWERS phase.  [WS3]

Engine rules (ES §4, §6, §7.2), CONFIRMED unless noted:
* TOWERS phase (``CTowerManager::Process``): towers in placement order. Per tower: recombine modifiers if dirty
  (``engine.modifiers.recombine_if_dirty``, WS4 seam). Then, per weapon slot: ``FindTarget`` every tick (no
  sticky target), then the weapon state machine (``engine.weapons``). A stunned or disabled tower does not
  process at all, so its timers freeze. ``FiresWeaponsInSequence``: only the current slot of each sequence group
  runs, then every ManuallyFired slot. Other slots never fire (:func:`run_weapon_slots`).
* **Upgrades apply incrementally at purchase** (``CTowerFactory::ApplyUpgrade``), in purchase order. The rebuild
  model of research/towers/_schema_group_a.md §5 is only an approximation. The static definition of a tower is
  therefore ``GameData.resolved(type, upgrade_seq)``, where ``upgrade_seq`` is the purchase sequence of path
  indices. A swapped-in weapon is a new CWeapon, idle and ready (INFERRED, ``UnknownsConfig.weapon_on_swap``);
  in-place edits keep the timer.
* **RNG**: ``rng_state`` is the tower's MINSTD state, copied to its sub-objects. It is reseeded at every round start
  by ``rng.tower_reseed_states`` (global order: slot 0's towers, then slot 1's). A tower placed mid-round is
  seeded from ``clock()`` (``UnknownsConfig.new_tower_seed``). Buying an upgrade advances it one MINSTD step and
  copies it to the sub-objects.
* Lifetimes: a real-time ``Duration`` always runs. A round-time ``TowerLifetime`` (sentries) counts down only
  while a round is active.

Fields other workstreams may READ: everything below. WS4 WRITES ``modifiers``/``modifiers_dirty``/``bank``/``store``.

WS3 implementation notes:
* Aircraft (``kind == "aircraft"``) carry their parent's ``upgrade_seq`` and ``flags["parent_type"]``; their
  definition is ``gd.resolved(parent_type, seq).aircraft``. The TOWERS phase skips them; WS4's AIRCRAFT phase
  calls :func:`process_tower` with ``global_range=1000``. ``kind == "power"`` towers are skipped too (WS4).
* A placed tower with an ``AircraftList`` calls ``engine.subtowers.spawn_aircraft(side, gd, ctx, tower)`` (proposed
  WS4 hook, which should create each aircraft with ``create_tower(kind="aircraft", parent_id=tower.id)``);
  until it exists, "AircraftList" is reported as UNIMPLEMENTED.
* Sequence groups: the current position of each ``FiringSequence`` group lives in ``flags["seq_pos"]``; it
  advances in the weapon loop (``CBaseTower::Process`` 0x1002b2778-0x1002b27f0, :func:`run_weapon_slots`), not in
  ``Fire``. INFERRED: the position resets to 0 when the group list changes.
* ``flags["has_aura"]`` is set when an active, non-ability weapon has a root ``TowerModifier`` task without a
  ``Duration`` (the signal the WS4 seam ``recombine_if_dirty`` reads).
* ``PlacementFiringSequence`` slots fire once on placement and after each upgrade (research schema A §3).
* Reseed walk: towers of kind "tower"/"subtower" in placement order; each takes one step and then one more step
  per entry of ``children`` (the +0x128 list); the stepped values go to aircraft children (INFERRED). Power
  towers are not walked.
* Events: TOWER_PLACED / TOWER_UPGRADED / TOWER_SOLD are emitted by the match layer (WS5), never here.
* ``sell_value`` feeds both the SellTower action and ``TowerView.sell_value`` (WS5).
"""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import WeaponSpec
    from bloonsim.data.upgrades import ResolutionPolicy, ResolvedTower
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.match.state import MatchState


class WeaponPhase(enum.IntEnum):
    """``CWeapon+0x60`` (ES §6.1)."""

    WINDUP = 0
    COOLDOWN = 1
    IDLE = 2


@dataclass(slots=True)
class WeaponState:
    slot: int
    phase: WeaponPhase = WeaponPhase.IDLE  # constructor state = idle
    timer: float = 0.0  # float32; reset to 0 on every transition (overshoot discarded)
    target: int | None = None  # bloon id found this tick (weapon+0xc8)
    aim_angle: float = 0.0  # last aim direction (used when the wind-up commits without a target)
    enabled: bool = True  # ActiveWeaponSlots / EnableWeaponSlot / DisabledOnTargetModes
    ammo: int | None = None  # TotalAmmo-gated weapons
    shots_this_round: int = 0  # MaxShots + AllowFiringOnlyOnRoundStart (farms, bank deposits)
    cooldown_override: float | None = None  # farms: CooldownTime = window / MaxShots at round start (SpreadCooldownOverRound)
    sequence_pos: int = 0  # position inside a FiringSequence group
    private: dict[str, Any] = field(default_factory=dict)  # owner-defined scratch (keys documented by WS3)


@dataclass(slots=True)
class TowerState:
    id: int
    type_name: str
    x: float  # float32
    y: float  # float32
    upgrade_seq: tuple[int, ...] = ()  # purchase order of paths (0/1), e.g. (0, 0, 1)
    kind: str = "tower"  # "tower" | "aircraft" | "subtower" | "power"
    parent_id: int | None = None
    children: list[int] = field(default_factory=list)  # +0x128 list: aircraft and sub-tower ids, in order
    owner: int = 0  # player index (== field index)
    placed_tick: int = 0
    total_spent: float = 0.0  # float64 cash actually paid (sell basis; UnknownsConfig.sell_value_basis)
    targeting: str = ""  # current target mode
    aim_point: tuple[float, float] | None = None  # ManualActive / ManualPassive towers
    rng_state: int = 1  # MINSTD state (CBaseTower+0x330)
    weapons: list[WeaponState | None] = field(default_factory=list)  # by slot
    modifiers: list[Any] = field(default_factory=list)  # engine.modifiers.ModifierInstance (WS4)
    modifiers_dirty: bool = True
    enabled: bool = True  # CalculateIsEnabled (stun / knock-out)
    bank: Any = None  # engine.collectables.BankState | None (WS4)
    store: Any = None  # tower-specific store, e.g. Bloonchipper bloon store (WS4)
    lifetime_left: float | None = None  # real-time Duration (always runs)
    round_lifetime_left: float | None = None  # TowerLifetime (counts only while a round is active)
    flags: dict[str, Any] = field(default_factory=dict)  # misc toggles (flight mode, submerged, ...)

    @property
    def p1(self) -> int:
        return self.upgrade_seq.count(0)

    @property
    def p2(self) -> int:
        return self.upgrade_seq.count(1)

    @property
    def spec_key(self) -> tuple[str, tuple[int, ...]]:
        return (self.type_name, self.upgrade_seq)


# ----------------------------------------------------------------------------------------------------------
# static definition access
# ----------------------------------------------------------------------------------------------------------


def _default_policy() -> "ResolutionPolicy":
    global _DEFAULT_POLICY
    if _DEFAULT_POLICY is None:  # [perf] frozen value object: build it once
        from bloonsim.data.upgrades import ResolutionPolicy

        _DEFAULT_POLICY = ResolutionPolicy()
    return _DEFAULT_POLICY


_DEFAULT_POLICY: "ResolutionPolicy | None" = None


def ctx_policy(ctx: "StepContext") -> "ResolutionPolicy":
    from bloonsim.engine.projectiles import _policy

    return _policy(ctx)


def spec(gd: "GameData", tower: TowerState, policy: "ResolutionPolicy | None" = None) -> "ResolvedTower":
    """The resolved definition of the tower's current purchase sequence (memoized in GameData)."""
    pol = policy if policy is not None else _default_policy()
    if tower.kind == "aircraft" and tower.flags.get("parent_type"):
        rt = gd.resolved(tower.flags["parent_type"], tower.upgrade_seq, pol).aircraft
        if rt is not None:
            return rt
    return gd.resolved(tower.type_name, tower.upgrade_seq, pol)


def tower_field(gd: "GameData", tower: TowerState, name: str, default: Any = None,
                policy: "ResolutionPolicy | None" = None) -> Any:
    """A .tower field after upgrades (``ResolvedTower.tower_fields``), falling back to the base ``TowerDef.raw``."""
    rt = spec(gd, tower, policy)
    if name in rt.tower_fields:
        return rt.tower_fields[name]
    td = gd.towers.get(tower.type_name)
    if td is not None and name in td.raw:
        return td.raw[name]
    return default


def weapon_ref(tower: TowerState, slot: int) -> tuple[Any, ...]:
    """Task-tree reference of a weapon slot (see ``engine.tasks``)."""
    if tower.kind == "aircraft" and tower.flags.get("parent_type"):
        return ("aircraft", tower.flags["parent_type"], tower.upgrade_seq, slot)
    return ("tower", tower.type_name, tower.upgrade_seq, slot)


def _new_weapon(slot: int, w: "WeaponSpec", enabled: bool) -> WeaponState:
    ws = WeaponState(slot=slot, enabled=enabled)
    p = w.params
    if p.get("StartsOnCooldown"):
        ws.phase = WeaponPhase.COOLDOWN
    if p.get("TotalAmmo") is not None:
        ws.ammo = int(p.get("RemainingAmmo", p["TotalAmmo"]))
    return ws


def _slot_active(rt: "ResolvedTower", slot: int) -> bool:
    return rt.active_slots[slot] if slot < len(rt.active_slots) else True


def _has_aura(rt: "ResolvedTower") -> bool:
    for slot, w in enumerate(rt.weapons):
        if w is None or not _slot_active(rt, slot) or w.params.get("ManuallyFired"):
            continue
        for t in w.tasks:
            if t.type == "TowerModifier" and not t.params.get("Duration"):
                return True
    return False


def _mark_fresh(ctx: Any, ws: WeaponState) -> None:
    """Note a weapon created this tick on the step context (UnknownsConfig.fresh_round_end_weapon); contexts without
    the field (stand-ins) are skipped."""
    try:
        lst = ctx.fresh_weapons
    except AttributeError:
        return
    if lst is None:
        ctx.fresh_weapons = lst = []
    lst.append(ws)


def _sync_weapons(ctx: "StepContext", tower: TowerState, old: "ResolvedTower | None", new: "ResolvedTower",
                  swapped: tuple[int, ...]) -> list[int]:
    """Make ``tower.weapons`` match ``new``. Returns the slots that got a new WeaponState."""
    keep_all = ctx.unknowns.weapon_on_swap == "keep_all"
    if ctx.unknowns.weapon_on_swap not in ("keep_all", "new_weapon_idle"):
        ctx.report_unknown("weapon_on_swap", ctx.unknowns.weapon_on_swap)
    fresh = []
    out: list[WeaponState | None] = []
    removed = tower.flags.get("removed_slots") or ()
    for slot, w in enumerate(new.weapons):
        cur = tower.weapons[slot] if slot < len(tower.weapons) else None
        if w is None or slot in removed:
            # [WS9] a slot emptied by CWeaponSlot::RemoveWeapon (Temple sacrifice, @0x100484b6d) stays empty: an
            # upgrade's in-place Adjust has no weapon to edit (INFERRED)
            out.append(None)
            continue
        if w is None:
            out.append(None)
            continue
        old_w = old.weapons[slot] if old is not None and slot < len(old.weapons) else None
        if cur is None or old_w is None or (slot in swapped and not keep_all):
            out.append(_new_weapon(slot, w, _slot_active(new, slot)))
            fresh.append(slot)
            _mark_fresh(ctx, out[-1])
            continue
        if old is not None and _slot_active(old, slot) != _slot_active(new, slot):
            cur.enabled = _slot_active(new, slot)
        out.append(cur)
    tower.weapons = out
    return fresh


# ----------------------------------------------------------------------------------------------------------
# lifecycle
# ----------------------------------------------------------------------------------------------------------


def _clock_seed(side: "SideState", ctx: "StepContext") -> int:
    knob = ctx.unknowns.new_tower_seed
    if knob != "stream":
        ctx.report_unknown("new_tower_seed", f"{knob!r} -> stream")
    return ctx.ms.rng.get(f"side{side.index}.clock_seed").minstd_seed()


def _default_manual_target(t: TowerState) -> None:
    """[tv2-mortar] CONFIRMED ``tower_placement::set_tower_position`` @0x10053b5d0 (called by make_tower /
    TryPlaceTower when a tower is placed): a ManualActive tower (mode +0x244 == 0x40, Mortar) gets
    ``SetManualTargetPosition((x, y + -1.0))`` (float @0x100b0da80), a ManualPassive one (0x80, Dartling)
    ``((x + 1.0, y + 0.0))`` (float @0x100b0dfb0). So a fresh Mortar shells the point 1 px above itself until the
    player moves its target (real Sandbox trace: first shot = (x, y - 1) + RandomFire offset). [tv2-dartling] The
    same in CNetworkGameController::HandleEvent(event 15) 0x10021c6a3-0x10021c70b; SetManualTargetPosition also
    turns the tower (``set_manual_target``): a fresh Dartling faces +x (launch point pos + (35, 0))."""
    if t.targeting == "ManualActive":
        set_manual_target(t, f32(t.x), f32(f32(t.y) + f32(-1.0)))
    elif t.targeting == "ManualPassive":
        set_manual_target(t, f32(f32(t.x) + f32(1.0)), f32(f32(t.y) + f32(0.0)))


def create_tower(side: "SideState", gd: "GameData", ctx: "StepContext", type_name: str, x: float, y: float,
                 *, owner: int, price_paid: float, kind: str = "tower", parent_id: int | None = None,
                 upgrade_seq: tuple[int, ...] = (), own_definition: bool = False) -> TowerState:
    """Insert a tower (the caller validates and pays). Seeds ``rng_state`` per ``UnknownsConfig.new_tower_seed``,
    fires ``PlacementFiringSequence``. Events (TOWER_PLACED) are emitted by the match layer, not here.
    ``upgrade_seq``: start from this purchase sequence (Engineer sentries with ``UseParentTowerUpgradeLevel``).
    [WS4b] ``own_definition``: an aircraft defined by its own .tower (``LaunchAircraft``: Aircraft Carrier, Phoenix,
    Supply Drop), not by the parent's resolved ``AircraftList`` body; it keeps ``upgrade_seq`` and is marked
    ``flags["launched"]``."""
    t = TowerState(id=ctx.new_id(), type_name=type_name, x=f32(x), y=f32(y), owner=owner, placed_tick=ctx.tick,
                   total_spent=float(price_paid), kind=kind, parent_id=parent_id, upgrade_seq=tuple(upgrade_seq))
    parent = side.towers.get(parent_id) if parent_id is not None else None
    if parent is not None:
        parent.children.append(t.id)
        t.rng_state = parent.rng_state  # copied to sub-objects (ES §7.1)
        if kind == "aircraft" and own_definition:
            t.flags["launched"] = True
        elif kind == "aircraft":
            t.upgrade_seq = parent.upgrade_seq
            t.flags["parent_type"] = parent.type_name
    else:
        t.rng_state = _clock_seed(side, ctx)
    pol = ctx_policy(ctx)
    rt = spec(gd, t, pol)
    t.targeting = str(rt.tower_fields.get("TargetingMode", _base_raw(gd, t, "TargetingMode", "First")))
    if kind == "tower" and parent is None:
        _default_manual_target(t)
    dur = rt.tower_fields.get("Duration", _base_raw(gd, t, "Duration", None))
    if dur is not None and float(dur) > 0:
        t.lifetime_left = f32(float(dur))
    _sync_weapons(ctx, t, None, rt, ())
    t.flags["has_aura"] = _has_aura(rt)
    if kind == "tower":
        _sync_rotates_to_target(gd, t, rt)
    side.towers[t.id] = t
    if kind != "power":
        # CTowerManager::Add @0x10016c9da: CTowerSpawnedEvent (the modifier tasks subscribed first)
        from bloonsim.engine.modifiers import on_tower_spawned

        on_tower_spawned(side, ctx, t)
    # Weapons limited to round starts: placed mid-round they start as at a round start; placed between rounds
    # see UnknownsConfig.farm_between_rounds (ES §6.4, UNKNOWN 7). [RE-ECO] CONFIRMED "fire_immediately":
    # CWeapon::HandleEvent(CTowerSpawnedEvent) @0x10036cbd4 resets only while the round is active; between rounds the
    # fresh IDLE weapon fires its MaxShots shots through the normal state machine (data CooldownTime apart).
    for ws in t.weapons:
        if ws is None:
            continue
        w = rt.weapons[ws.slot]
        if w.params.get("AllowFiringOnlyOnRoundStart"):
            if side.round.active:
                from bloonsim.engine.weapons import reset_for_round

                reset_for_round(side, ws, w)
            elif ctx.unknowns.farm_between_rounds != "fire_immediately":
                ctx.report_unknown("farm_between_rounds", ctx.unknowns.farm_between_rounds)
    _fire_placement_sequence(side, gd, ctx, t, rt)
    aircraft = rt.tower_fields.get("AircraftList", _base_raw(gd, t, "AircraftList", ())) or ()
    if aircraft and kind == "tower":
        from bloonsim.engine import subtowers

        spawn = getattr(subtowers, "spawn_aircraft", None)
        try:
            if spawn is None:
                raise NotImplementedError
            spawn(side, gd, ctx, t)
        except NotImplementedError:
            ctx.report_unimplemented("AircraftList")
    return t


def set_manual_target(tower: TowerState, x: float, y: float) -> None:
    """[tv2-dartling] ``CBaseTower::SetManualTargetPosition`` @0x1002b2430 (CONFIRMED): the manual target (+0x264) =
    (x, y), then ``SetAngle`` (vfunc +0xc8) = RadToDeg(atan2(target - tower position) wrapped to [0, 2pi)) + 90, in
    float32 (atan2 in double). The angle moves the launch position (CBaseTower::GetLaunchPosition) of a Dartling Gun."""
    from bloonsim.engine.aircraft import angle_from_dir
    from bloonsim.engine.targeting import heading_to

    tower.aim_point = (f32(x), f32(y))
    dx, dy = f32(tower.aim_point[0] - tower.x), f32(tower.aim_point[1] - tower.y)
    tower.flags["rot_game"] = angle_from_dir(dx, dy)
    tower.flags["rotation_deg"] = f32(math.degrees(heading_to(0.0, 0.0, dx, dy)) % 360.0)


#: [aim-shared] ``CTowerManager::_HitTestTower(point, tower, d2, 1.0, 20.0)`` as the cursor input and the mirror call it
#: (constants @0x100b0dfb0 = 1.0, @0x100b0dfcc = 20.0, read from the 6.24 binary): a radius tower is hit when the point
#: lies strictly inside the circle of radius PlacementRadius * 1.0 + 20.0 around it
AIM_HIT_SCALE, AIM_HIT_MARGIN = 1.0, 20.0


def aim_hit_test(gd: "GameData", tower: TowerState, x: float, y: float) -> bool:
    """[aim-shared] ``CTowerManager::_HitTestTower`` @0x10016cce2 with (1.0, 20.0): whether ``(x, y)`` is on ``tower``
    for the cursor (a cursor point on a Dartling does not re-aim it). ``UseRadiusPlacement`` (+0x217):
    ``PointWithinCircle`` @0x100852f97, ``r^2 > d^2`` in float32 with r = f32(PlacementRadius (+0x218) * 1.0 + 20.0)
    (CONFIRMED). Without it the game tests the placement rect grown by the margin (rounded corners, line-circle
    intersections): here the w x h box grown by 20 on every side, square corners (INFERRED; no ManualPassive tower of
    the data has a rect footprint, so the branch is never run)."""
    td = gd.towers.get(tower.type_name)
    if td is None:
        return False
    if td.use_radius_placement:
        r = f32(f32(f32(float(tower_field(gd, tower, "PlacementRadius", 0.0) or 0.0)) * f32(AIM_HIT_SCALE))
                + f32(AIM_HIT_MARGIN))
        dx, dy = f32(f32(tower.x) - f32(x)), f32(f32(tower.y) - f32(y))
        return f32(r * r) > f32(f32(dx * dx) + f32(dy * dy))
    hw, hh = float(td.placement_w) / 2.0 + AIM_HIT_MARGIN, float(td.placement_h) / 2.0 + AIM_HIT_MARGIN
    return abs(float(x) - float(tower.x)) < hw and abs(float(y) - float(tower.y)) < hh


def aim_passive_towers(side: "SideState", gd: "GameData", owner: int, x: float, y: float) -> list[TowerState]:
    """[aim-shared] ``CTowerManager::SetManualTargetPositions`` @0x10016e1be (CONFIRMED, the 6.24 binary): EVERY tower
    of the field whose target mode is ManualPassive (+0x244 == 0x80, the Dartling Gun family) and that the point does
    not hit (:func:`aim_hit_test`) gets ``SetManualTargetPosition(point)``. The mirror's handler of event 26
    (``CNetworkGameController::HandleEvent<26>`` @0x10021d2a6) calls it for a ManualPassive tower with the point = the
    named tower's position + the wire offset (a ManualActive Mortar: that tower only), and the owner's own cursor
    (``CTowerManager::Input`` @0x10016e238) does the same every frame: one shared point for every Dartling. Returns
    the towers aimed, in the field's tower order."""
    out = []
    for t in list(side.towers.values()):
        if t.kind not in ("tower", "subtower") or t.owner != owner or t.targeting != "ManualPassive":
            continue
        if aim_hit_test(gd, t, x, y):
            continue
        set_manual_target(t, f32(x), f32(y))
        out.append(t)
    return out


def _sync_rotates_to_target(gd: "GameData", tower: TowerState, rt: Any) -> None:
    """[tv2-dartling] ``RotatesToTarget`` -> CBaseTower+0x261 (CTowerFactory::Create 0x10009c593, Replace by
    ApplyTowerUpgrade 0x1000a3d75): ``CWeapon::RotateToFaceTarget`` (0x10036cf1b) turns the tower only while it is
    set (``flags["can_rotate"]``; a Bloonchipper's CBloonStore::Process rewrites it every tick)."""
    rot = rt.tower_fields.get("RotatesToTarget", _base_raw(gd, tower, "RotatesToTarget", True))
    if not rot:
        tower.flags["can_rotate"] = False
    elif tower.flags.get("can_rotate") is False:
        del tower.flags["can_rotate"]


def _base_raw(gd: "GameData", tower: TowerState, name: str, default: Any) -> Any:
    td = gd.towers.get(tower.type_name)
    return td.raw.get(name, default) if td is not None else default


def _fire_placement_sequence(side: "SideState", gd: "GameData", ctx: "StepContext", tower: TowerState,
                             rt: "ResolvedTower") -> None:
    seq = rt.tower_fields.get("PlacementFiringSequence", _base_raw(gd, tower, "PlacementFiringSequence", ())) or ()
    _fire_slots(side, gd, ctx, tower, rt, seq)


def _fire_slots(side: "SideState", gd: "GameData", ctx: "StepContext", tower: TowerState, rt: "ResolvedTower",
                seq: Any) -> None:
    """``CBaseTower::FirePlacementSequence`` @0x1002b1cfc over the slots ``seq``."""
    from bloonsim.engine.weapons import fire

    for slot in seq:
        if slot < len(tower.weapons) and tower.weapons[slot] is not None and rt.weapons[slot] is not None:
            # [tv-bucc] CONFIRMED CBaseTower::FirePlacementSequence @0x1002b1cfc: skipped when the weapon's
            # DisabledOnTargetModes mask (+0x1a0) has the tower's mode (+0x244); else target (+0xc8) = null, then
            # Fire (vfunc +0x70) without any state change
            ws, w = tower.weapons[slot], rt.weapons[slot]
            if tower.targeting in (w.params.get("DisabledOnTargetModes") or ()):
                continue
            ws.target = None
            fire(side, gd, ctx, tower, ws, w)


def draw_sort_towers(side: "SideState", gd: "GameData") -> None:
    """[verify1] ``CTowerManager::DrawSortTowers`` @0x10016e14e, called by ``tower_placement::complete_placement``
    (0x10053db6d) after every placement: the tower vector (which is also the processing order, ES §2.1) is sorted
    with ``TowerDrawSort`` @0x10016f064: towers of different types with ``CanBeOverlapped`` (+0x215) first, otherwise
    ascending ``GetY()`` (vfunc +0x118, CBasePositionableObject::GetY @0x1000f34d4). libc++ ``std::sort`` on a few
    towers is an insertion sort (stable); a stable sort is used. Aircraft (CAircraftManager) keep their slots."""
    import functools

    def cbo(t: TowerState) -> bool:
        td = gd.towers.get(t.type_name)
        return bool((getattr(td, "raw", None) or {}).get("CanBeOverlapped", False))

    def less(a: TowerState, b: TowerState) -> bool:
        if a.type_name != b.type_name:
            if cbo(a):
                return True
            if cbo(b):
                return False
        return b.y > a.y

    def cmp(a: TowerState, b: TowerState) -> int:
        return -1 if less(a, b) else (1 if less(b, a) else 0)

    items = list(side.towers.values())
    tm = [t for t in items if t.kind != "aircraft"]
    ordered = iter(sorted(tm, key=functools.cmp_to_key(cmp)))
    new = [next(ordered) if t.kind != "aircraft" else t for t in items]
    if [t.id for t in new] != [t.id for t in items]:
        side.towers.clear()
        for t in new:
            side.towers[t.id] = t


def _detach_tasks(side: "SideState", tower: TowerState, slots: set[int]) -> None:
    """[verify1] A swapped weapon slot gets a new CWeapon; the live tasks the old one fired keep a pointer to the
    deleted weapon (CWeaponTask+weapon), so the recorder reads their owner tower as 0 (real trace, Buccaneer 3/0 ->
    4/0). Marked ``private["weapon_detached"]`` for the trace export only; behaviour is unchanged."""
    if not slots:
        return
    for k in side.tasks.values():
        ref = getattr(k, "task_ref", None)
        priv = getattr(k, "private", None)
        if getattr(k, "owner_tower", None) != tower.id or not ref or priv is None:
            continue
        wref = ref[0] if isinstance(ref, tuple) and ref else None
        if isinstance(wref, tuple) and len(wref) >= 4 and wref[0] in ("tower", "aircraft") and wref[3] in slots:
            priv["weapon_detached"] = True


def apply_upgrade(side: "SideState", gd: "GameData", ctx: "StepContext", tower: TowerState, path: int,
                  price_paid: float, *, mirror: bool = False, mirror_rng: int | None = None) -> None:
    """Append ``path`` to ``upgrade_seq`` and apply that one upgrade incrementally. Swapped slots get new idle
    weapons; edited slots keep their state. Advance ``rng_state`` one MINSTD step and copy it to the children
    (``CGame::HandleEvent(CTowerUpgradedEvent)`` @0x100218938-0x10021898b, authoritative games only).
    TOWER_UPGRADED is emitted by the match layer.

    [spectator] ``mirror``: the tower is on a mirror field (``MatchConfig.spectator``), upgraded by the owner's
    ``SOpponentUpgradedATower`` (network event 17, ``CNetworkGameController::HandleEvent<17>`` @0x10021c83c). The
    CTowerUpgradedEvent handler returns at once on a mirror (``cmpl $0, 0xe10(%rdi)`` @0x100218911), so the RNG is not
    stepped; after ``UpgradeTower`` the event-17 handler sets ``tower+0x330`` to the message's RNG (+0x14, the owner's
    state after its own step, sent @0x1002189d4) reduced mod 2^31-1 with 0 -> 1, and copies it to every +0x128
    sub-object (0x10021ce6c-0x10021ced9). ``mirror_rng`` is that value (None: not known, the RNG is kept). The owner's
    and the mirror's RNGs drift apart (draws only one side makes), so the value is an input: Battles TV trace
    btdb_20261017_163720 tick 4288, Apprentice 2/0 -> 2/1: the RNG jumps 25 MINSTD steps in that frame with nothing
    fired."""
    from bloonsim.constants import MINSTD_MODULUS
    from bloonsim.rng import minstd_next

    pol = ctx_policy(ctx)
    old = spec(gd, tower, pol)
    tower.upgrade_seq = tower.upgrade_seq + (int(path),)
    tower.total_spent += float(price_paid)
    # [hand-launch] the upgrade's SetSprite reloads the sprite's own FirePosition (a hand switch's mirror ends; the hand
    # flag stays): trace 20261027_231523_interchange slot 0, Boomerang 1456 2/3 at 16516: launch (5, -16), hand 1
    tower.flags.pop("launch_mirror", None)
    new = spec(gd, tower, pol)
    had = {i: w for i, w in enumerate(tower.weapons) if w is not None}
    fresh = _sync_weapons(ctx, tower, old, new, tuple(new.swapped_slots_last))
    if tower.kind == "tower":
        _sync_rotates_to_target(gd, tower, new)  # CTowerFactory::ApplyTowerUpgrade 0x1000a3d75 (+0x261)
    # slots whose weapon object was replaced or removed by this upgrade
    _detach_tasks(side, tower, {i for i, w in had.items()
                                if i >= len(tower.weapons) or tower.weapons[i] is not w})
    old_mode = old.tower_fields.get("TargetingMode")
    new_mode = new.tower_fields.get("TargetingMode")
    avail = new.tower_fields.get("AvailableTargetModes")
    if new_mode is not None and new_mode != old_mode:
        tower.targeting = str(new_mode)
    elif avail and tower.targeting not in avail:
        tower.targeting = str(new_mode if new_mode is not None else avail[0])
    if _upgrade_sets_target_mode(gd, tower, path) and new_mode is not None:
        tower.targeting = str(new_mode)
        _fire_on_upgrade_target_mode(side, gd, ctx, tower, old, new)
    tower.flags["has_aura"] = _has_aura(new)
    tower.modifiers_dirty = True
    copy_rng = True
    if not mirror:
        tower.rng_state = minstd_next(tower.rng_state)
    elif mirror_rng is not None:
        tower.rng_state = int(mirror_rng) % MINSTD_MODULUS or 1  # 0x10021ce6c-0x10021ce92
    else:
        copy_rng = False
    for cid in tower.children:
        c = side.towers.get(cid)
        if c is None or c.kind == "subtower":
            continue  # [tv2-engineer] CreateTower sub-towers are not in the +0x128 list (engine.subtowers)
        if copy_rng:
            c.rng_state = tower.rng_state
        if c.kind == "aircraft" and not c.flags.get("launched"):
            c_old = spec(gd, c, pol)
            c.upgrade_seq = tower.upgrade_seq
            c_new = spec(gd, c, pol)
            if c_new is not c_old:
                c_had = {i: w for i, w in enumerate(c.weapons) if w is not None}
                _sync_weapons(ctx, c, c_old, c_new, tuple(c_new.swapped_slots_last))
                # [tv2-ace] the plane's swapped weapons detach their live tasks too (real trace: Ace darts read
                # owner 0 from Operation: Dart Storm (0/3) and Spectre (4/0) on)
                _detach_tasks(side, c, {i for i, w in c_had.items()
                                        if i >= len(c.weapons) or c.weapons[i] is not w})
            c.modifiers_dirty = True
    # [fix-farm] CTowerUpgradedEvent (CTowerManager::UpgradeTower 0x10016e870-0x10016e8a9), then FirePlacementSequence
    from bloonsim.engine.weapons import on_tower_upgraded

    _end_upgrade_modifiers(side, ctx, tower)
    on_tower_upgraded(side, tower, old, new, fresh)
    _fire_placement_sequence(side, gd, ctx, tower, new)


def _upgrade_sets_target_mode(gd: "GameData", tower: TowerState, path: int) -> bool:
    """The just-bought upgrade's TowerUpgrade has a ``TargetingMode`` (``CTowerFactory::ApplyTowerUpgrade``
    0x1000a39e9-0x1000a3a43: ReadIfExists, then SetTargetMode)."""
    tier = tower.upgrade_seq.count(int(path))
    u = (getattr(gd, "upgrades", None) or {}).get((tower.type_name, int(path), tier))  # test doubles: no upgrades
    if u is None or u.is_aircraft_upgrade:
        return False
    for tu in u.tower_upgrades:
        for key in ("Replace", "Adjust"):
            m = tu.get(key)
            if hasattr(m, "keys") and "TargetingMode" in m:
                return True
    return False


def _fire_on_upgrade_target_mode(side: "SideState", gd: "GameData", ctx: "StepContext", tower: TowerState,
                                 old: "ResolvedTower", new: "ResolvedTower") -> None:
    """[tv2-sub] CONFIRMED ``CTowerFactory::ApplyTowerUpgrade`` @0x1000a3afe: an upgrade with a ``TargetingMode``
    calls ``CBaseTower::SetTargetMode(mode, fire)`` (@0x1002b1ce0) with fire = !factory+0xf1 && the ApplyUpgrade
    flag (1 for every live upgrade: CTowerManager::UpgradeTower callers pass r9d = 1), which runs
    ``FirePlacementSequence`` at once. That happens after the upgrade's "Weapons" (0x1000a328e: the new weapons are
    in their slots) but before its "PlacementFiringSequence" replace (0x1000a3e23), so the tower's *previous*
    sequence fires; CTowerManager::UpgradeTower then fires the new one as usual (0x10016e8bb). Real trace
    btdb_20261017_030424 (Sub 664, 3/0 -> 4/0 Reactor): the Submerge slot 7 counts 2 shots that tick, the Support
    slot 5 (only in the new sequence) 1. The TowerModifier tasks this extra shot creates end with the
    CTowerUpgradedEvent sent right after ApplyUpgrade (0x10016e8a9) when TerminateOnUserUpgrade
    (:func:`_end_upgrade_modifiers`): the trace keeps 2 CApplyTowerModifierTask (slots 5 and 7), not 3. INFERRED: the
    weapons fire with their fully upgraded definition (the purchase's own WeaponUpgrades are applied after
    ApplyTowerUpgrade)."""
    seq = old.tower_fields.get("PlacementFiringSequence", _base_raw(gd, tower, "PlacementFiringSequence", ())) or ()
    _fire_slots(side, gd, ctx, tower, new, seq)


def _end_upgrade_modifiers(side: "SideState", ctx: "StepContext", tower: TowerState) -> None:
    """``CApplyTowerModifierTask::HandleEvent(CTowerUpgradedEvent)`` @0x100399142, the event CTowerManager::UpgradeTower
    sends after ApplyUpgrade (0x10016e8a9): every TowerModifier task whose user tower is the upgraded one and has
    TerminateOnUserUpgrade (+0x259) removes its modifiers and terminates at once (not at its next Process)."""
    from bloonsim.engine import modifiers

    for k in list(side.tasks.values()) + list(side.pending_tasks):
        if (getattr(k, "kind", None) == "tower_modifier" and k.alive and k.source_tower == tower.id
                and k.terminate_on_upgrade):
            modifiers.end_modifier_task(side, ctx, k)


def remove_tower(side: "SideState", ctx: "StepContext", tower_id: int) -> TowerState:
    """Remove a tower and its dependants (children, and live tasks with TerminateOnTowerRemoved: terminated with their
    terminate tasks).

    [s-sentry] A CreateTower sub-tower (Engineer sentry) is not removed with its parent: ``CBaseTower::SetParentTower``
    @0x1002b2070 subscribes it to CTowerRemovedEvent and ``HandleEvent(CTowerRemovedEvent)`` @0x1002b2098 only nulls
    +0x320 and sets the remove flag +0x184, which ``CTowerManager::Process`` @0x10016de4c tests after each tower's
    Process (0x10016dede). So the sentry runs one more Process (weapons included) before it leaves: in the parent's
    removal tick when it follows the parent in the vector, else in the next tick. Session S trace (Sandbox park,
    recorder v5): Engineer 628 sold in tick 12486 (last listed 12485); its sentry 10630, ahead of it in the vector,
    is listed in frame 12486 with ``removed`` = 1 and gone in 12487. Modelled with ``flags["sold"]`` (+0x184), which
    ``process_towers`` removes after the tower's own Process (audit item 11 / R3)."""
    t = side.towers.pop(tower_id)
    if t.kind == "aircraft":
        from bloonsim.engine.aircraft import on_remove

        on_remove(side, t)  # [redeploy] CAircraft::OnRemove: a carried tower is set down at the drop point
    # CApplyTowerModifierTask::HandleEvent(CTowerRemovedEvent) @0x100399660: the source's removal takes its modifiers
    # off every tower at once (RemoveAllModifiers), before any later tower's Process
    from bloonsim.engine.modifiers import mark_all_dirty, on_tower_removed as _modifiers_on_removed

    if t.flags.get("has_aura"):
        mark_all_dirty(side)
    _modifiers_on_removed(side, ctx, t)
    if t.flags.get("bloon_round_reducer") and getattr(ctx, "ms", None) is not None:
        # [WS9] CBoostReducerTask::Terminate @0x10034829c -> RemoveBloonRoundReducer @0x10024f37a
        ctx.ms.players[t.owner].send_unlock_reducers -= 1
    for cid in list(t.children):
        ch = side.towers.get(cid)
        if ch is None:
            continue
        if ch.kind == "subtower":
            ch.flags["sold"] = True  # +0x184: removed after its next Process (process_towers)
            ch.parent_id = None  # +0x320 nulled
        elif ch.kind == "aircraft":
            # [air-sold] a sold tower's aircraft runs once more in this tick's AIRCRAFT phase, then leaves
            # (subtowers.process_aircraft): Battles TV trace btdb_20261027_230748 field 1, Heli 1898 sold in the tick of
            # frame 2247; its aircraft 1899 is gone in that frame, and two darts it fired in that tick (1940 / 1941,
            # owner 1899, pierce 2) are listed there. The aircraft keeps its parent's resolved definition for that run
            # (a launched plane has its own). The same CBaseTower CTowerRemovedEvent path as the sentry above, so
            # launched planes (carrier, Phoenix, Supply Drop) too; only the Heli case is seen in a trace.
            ch.flags["sold"] = True
            if not ch.flags.get("launched"):
                ch.flags["parent_spec"] = (t.type_name, tuple(t.upgrade_seq))
            ch.parent_id = None
        else:
            remove_tower(side, ctx, cid)
    if t.parent_id is not None and t.parent_id in side.towers:
        par = side.towers[t.parent_id]
        if tower_id in par.children:
            par.children.remove(tower_id)
    from bloonsim.engine.status import _gone_tower, on_tower_removed

    # [tv2-chipper] one shared snapshot of the removed tower (the CBaseTower object stays alive while referenced,
    # @0x1001f33dc / @0x10016d408): statuses referencing it now, and statuses its surviving tasks apply later (a
    # Bloonchipper grab still returning when the chipper is sold shreds at the sold tower's position)
    gone = _gone_tower(getattr(ctx, "gd", None), t)
    terminated = []
    for task in list(side.tasks.values()) + list(side.pending_tasks):
        if getattr(task, "owner_tower", None) != tower_id or not task.alive:
            continue
        priv = getattr(task, "private", None)
        if isinstance(priv, dict) and priv.get("terminate_on_tower_removed"):
            # CProjectile::HandleEvent(CTowerRemovedEvent) @0x100419ecc: TerminateOnTowerRemoved (+0x2a1) and the
            # removed tower is the user tower -> Terminate (vtable +0x1b0, CProjectile::Terminate @0x10041acea), which
            # runs the terminate tasks; run after this scan
            terminated.append(task)
        elif getattr(task, "kind", None) == "randomfire":
            # [tv2-farm] the task holds a counted reference to its user tower (CWeaponTask::SetUserTower @0x100498c14
            # AddRef): it keeps firing from the removed tower. Trace btdb_20261017_030424: farm 634 sold at tick
            # 21240 with two RandomFires pending -> crates at 21240 and 21256 (owner 634, tower position)
            task.user_tower = t
        elif isinstance(priv, dict):
            priv["gone_tower"] = gone
    if terminated:
        from bloonsim.engine.projectiles import terminate

        for task in terminated:
            task.private["gone_tower"] = gone
            terminate(side, getattr(ctx, "gd", None), ctx, task)
    if side.bloons.statuses:
        # [WS4b/WS9] CShredBloon / CVac observe CTowerRemovedEvent
        on_tower_removed(side, tower_id, ctx=ctx, tower=t, gone=gone)
    return t


def sell_value(tower: TowerState, gd: "GameData", round_index: int, *, unknowns: Any = None) -> int:
    """``trunc(value * SellPriceModifier)`` with the round term (``RoundSellPriceModifier`` = 0 here).

    ``value`` = ``total_spent`` (``UnknownsConfig.sell_value_basis``). A non-zero ``RoundSellPriceModifier`` (not
    used by Assault) is not modelled and raises.
    [RE-UPG] CONFIRMED CGameRules::CalculateTowerSellPrice @0x10029d020: ``trunc(f32(f32(uint +0x1b4) x f32
    SellPriceModifier))``; +0x1b4 = charged buy price + charged upgrade prices."""
    basis = getattr(unknowns, "sell_value_basis", "total_spent") if unknowns is not None else "total_spent"
    if basis != "total_spent":
        raise NotImplementedError(f"sell_value_basis={basis!r}")
    rules = gd.rules
    if float(getattr(rules, "round_sell_price_modifier", 0.0) or 0.0) != 0.0:
        raise NotImplementedError("RoundSellPriceModifier != 0 is not modelled")
    return int(math.trunc(f32(f32(float(tower.total_spent)) * f32(float(rules.sell_price_modifier)))))


def bank_balance(tower: TowerState) -> float:
    """The balance the tower's bank holds now (``engine.collectables.BankState.balance``; 0.0 without a bank)."""
    bank = getattr(tower, "bank", None)
    return float(bank.balance) if bank is not None else 0.0


def sale_proceeds(tower: TowerState, gd: "GameData", round_index: int, *, unknowns: Any = None,
                  balance: float | None = None) -> float:
    """What a ``SellTower`` of ``tower`` pays now: :func:`sell_value` + the bank's balance (``match.match._do_sell``
    credits both; engine_semantics §6.4 "a bank's sale pays its balance", 2026-11-12). ``balance`` overrides the
    state's balance (e.g. ``economy.ledger.BankLedger`` for our own banks). The one place the bot and the economy
    code read a sale's cash from."""
    b = bank_balance(tower) if balance is None else float(balance)
    return float(sell_value(tower, gd, round_index, unknowns=unknowns)) + b


def reseed_all_towers(ms: "MatchState") -> None:
    """``ReSeedTowers`` at round start: ``rng.tower_reseed_states`` over slot 0's towers, then slot 1's (placement
    order; sub-objects from ``children``). Run by the round start (host StartRound / guest HandleHostStartingARound)."""
    from bloonsim.rng import tower_reseed_states

    host = ms.config.unknowns.host_slot
    order = [host] + [i for i in range(len(ms.sides)) if i != host]
    walk: list[tuple[Any, TowerState]] = []
    for i in order:
        side = ms.sides[i]
        for t in side.towers.values():
            if t.kind in ("tower", "subtower"):
                walk.append((side, t))
    # [tv2-engineer] CreateTower sub-towers (sentries) are not in the parent's +0x128 list (engine.subtowers): they are
    # reseeded as towers of the vector, not as children
    kids = [[cid for cid in t.children if getattr(side.towers.get(cid), "kind", None) != "subtower"]
            for side, t in walk]
    states = tower_reseed_states([len(k) for k in kids])
    for (side, t), (s, subs), ks in zip(walk, states, kids):
        t.rng_state = s
        for cid, cs in zip(ks, subs):
            c = side.towers.get(cid)
            if c is not None and c.kind not in ("tower", "subtower"):
                c.rng_state = cs


# ----------------------------------------------------------------------------------------------------------
# TOWERS phase
# ----------------------------------------------------------------------------------------------------------


def run_weapon_slots(gd: "GameData", tower: TowerState, rt: "ResolvedTower",
                     run: Callable[[int], bool | None]) -> None:
    """The weapon loop of ``CBaseTower::Process`` @0x1002b2658 (ES §6.1 FiresWeaponsInSequence). ``run(slot)`` is
    one ``CBaseTower::ProcessWeapon``: True when the weapon fired, None when the tower is gone (stop).

    Without FiresWeaponsInSequence (+0x275): every slot with a weapon, in slot order (0x1002b29a3-0x1002b2a04).
    With it (0x1002b26f4-0x1002b2935): for each FiringSequence group (+0x290) in order, its current slot
    (index +0x2a8[g]); after it ran the index advances (mod the group size) when it fired, or when the slot's
    enabled flag (+0x48, set before the call) is clear, or when TotalAmmo (+0xfc) > 0 and ammo (+0x10c) == 0. A
    slot index past the slot list or a slot without weapon is skipped without advancing. Then every slot whose
    weapon is ManuallyFired (+0xf7) runs, in slot order, listed in a group or not. No other slot runs."""
    in_seq = rt.tower_fields.get("FiresWeaponsInSequence", _base_raw(gd, tower, "FiresWeaponsInSequence", False))
    if not in_seq:
        tower.flags.pop("seq_groups", None)
        for s in [ws.slot for ws in tower.weapons if ws is not None]:
            if run(s) is None:
                return
        return
    groups = [tuple(g) for g in (rt.tower_fields.get("FiringSequence",
                                                     _base_raw(gd, tower, "FiringSequence", ())) or ())]
    if tower.flags.get("seq_groups") != groups:
        tower.flags["seq_groups"] = groups
        tower.flags["seq_pos"] = [0] * len(groups)
    pos = tower.flags["seq_pos"]
    for g, grp in enumerate(groups):
        if not grp:
            continue
        s = grp[pos[g] % len(grp)]
        ws = tower.weapons[s] if 0 <= s < len(tower.weapons) else None
        if ws is None:
            continue
        from bloonsim.engine.modifiers import slot_enabled

        enabled = slot_enabled(tower, s)  # +0x48, set before the call (0x1002b27bf)
        fired = run(s)
        if fired is None:
            return
        if fired or not enabled or (ws.ammo is not None and ws.ammo <= 0):
            pos[g] = (pos[g] % len(grp) + 1) % len(grp)
    for s in [ws.slot for ws in tower.weapons if ws is not None]:
        w = rt.weapons[s] if s < len(rt.weapons) else None
        if w is not None and w.params.get("ManuallyFired") and run(s) is None:
            return


def _lifetime_runs(side: "SideState", ctx: "StepContext") -> bool:
    """[fix-farm] ``CBaseTower::Process`` 0x1002b26c7-0x1002b26e8: TowerLifetime (+0x32c) counts down while
    CRoundManager+0x40 is set (outside Sandbox: from round 1 on, it is never cleared) or SandboxGame == 1."""
    ms = getattr(ctx, "ms", None)
    return bool(side.round.active) or bool(getattr(getattr(ms, "config", None), "sandbox", False))


def tick_lifetime(side: "SideState", ctx: "StepContext", tower: TowerState) -> bool:
    """Advance the tower's lifetimes; remove it and return False when one runs out."""
    if tower.lifetime_left is not None:
        tower.lifetime_left = f32(tower.lifetime_left - ctx.dt)
        if tower.lifetime_left <= 0.0:
            remove_tower(side, ctx, tower.id)
            return False
    tick_round_lifetime(side, ctx, tower)
    return True


def tick_round_lifetime(side: "SideState", ctx: "StepContext", tower: TowerState) -> None:
    """TowerLifetime comes only from a CreateTower task (FireAt @0x1003b8980 sets +0x328 / +0x32c). The task's
    Process @0x1003b8db4 (TASKS, from the tick after the creation, while CRoundManager+0x40 is set, whether the tower
    is enabled or not) and CBaseTower::Process @0x1002b2658 (only while enabled) count the same value down, the task
    first; at <= 0 either only sets the remove flag +0x184 and the tower's Process still runs that tick (weapons
    included), then CTowerManager::Process removes it."""
    if tower.round_lifetime_left is not None and _lifetime_runs(side, ctx):
        tower.round_lifetime_left = f32(tower.round_lifetime_left - ctx.dt)
        if tower.round_lifetime_left <= 0.0:
            tower.flags["sold"] = True


def process_tower(side: "SideState", gd: "GameData", ctx: "StepContext", tower: TowerState, *,
                  global_range: float | None = None) -> None:
    """One tower's update (lifetimes, modifier recombination, weapons). Used by the TOWERS phase and by WS4's
    AIRCRAFT phase (``global_range=1000`` for aircraft)."""
    from bloonsim.engine import modifiers
    from bloonsim.engine.weapons import draw_weapon_sprites, process_weapon

    if not tower.enabled:
        # CBaseTower::Process @0x1002b2658: nothing (its own lifetimes included) while CalculateIsEnabled(+0x120) is
        # false (a tower a RedeployTower flight carries); its CreateTower task's TowerLifetime still counts down
        tick_round_lifetime(side, ctx, tower)
        return
    if not tick_lifetime(side, ctx, tower):
        return
    try:
        modifiers.recombine_if_dirty(side, gd, ctx, tower)
    except NotImplementedError:
        ctx.report_unimplemented("modifiers.recombine_if_dirty")
    functional = True
    if tower.modifiers:
        # [pw-sabotage] CBaseTower::ProcessWeapon 0x1002b2ddb: no weapon Process while not functionally enabled
        # (Knock Out, Team Tower Stun): no targeting, firing or cooldown progress (ProcessWeapon returns 0)
        from bloonsim.engine.tasks.powers_sabotage import functionally_enabled

        functional = functionally_enabled(tower)
    rt = spec(gd, tower, ctx_policy(ctx))

    def run(slot: int) -> bool | None:
        ws = tower.weapons[slot]
        w = rt.weapons[slot] if slot < len(rt.weapons) else None
        if ws is None or w is None or not functional:
            return False
        fired = False
        try:
            fired = process_weapon(side, gd, ctx, tower, ws, w, global_range=global_range)
        except NotImplementedError as e:
            ctx.report_unimplemented(f"weapon:{tower.type_name}:{slot}:{e}")
        return bool(fired) if tower.id in side.towers else None

    draw_weapon_sprites(side, gd, ctx, tower, rt.weapons)
    run_weapon_slots(gd, tower, rt, run)


def process_towers(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase TOWERS for field ``ctx.slot``.

    [tv2-chipper] CONFIRMED ``CTowerManager::Process`` @0x10016de4c: each tower's ``Process`` (vtable +0x18) runs,
    then a tower whose dead flag (+0x184) is set is removed right there (CTowerRemovedEvent @0x10016df21, DecRef,
    erased from the list). The sell button only sets that flag (``CTowerUpgradeScreen_Tablet::ButtonPressed``
    @0x1006cb064, Phone @0x100669d3c; Sandbox ClearTowers @0x10035bf1b), so a sold tower still processes in the sell
    tick and leaves after its own Process: a shredding bloon's CShredBloon sees the CTowerRemovedEvent after that
    tick's bloon phase (real trace wattle_resorts m1 tick 32061: shred expired with remaining 0.0, spit-out on the
    next tick). Kept as ``tower.flags["sold"]`` (set by the SellTower action)."""
    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    for t in list(side.towers.values()):
        if t.kind in ("aircraft", "power") or t.id not in side.towers or t.flags.get("pending_add"):
            continue
        process_tower(side, gd, ctx, t)
        if t.flags.get("sold") and t.id in side.towers:
            # [verify2] CTowerManager::Process 0x10016dede: a tower flagged for removal (+0x184, the sell button)
            # still runs its Process this tick, then CTowerRemovedEvent and removal
            remove_tower(side, ctx, t.id)
    # [tv2-engineer] CTowerManager::Process 0x10016e000-0x10016e09f: towers created by tasks (CreateTower) join the
    # vector after the loop, which is then draw-sorted (TowerDrawSort)
    pending = [t for t in side.towers.values() if t.flags.get("pending_add")]
    if pending:
        for t in pending:
            del t.flags["pending_add"]
        draw_sort_towers(side, gd)
