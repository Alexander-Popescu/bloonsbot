"""The weapon state machine and firing (ES §6.1, CONFIRMED).  [WS3]

```
WINDUP:   timer += dt; if timer >= FD' (= Mod.FireDelay(FireDelayTime)): Fire(); phase = COOLDOWN; timer = 0
COOLDOWN: timer += dt; CD' = ManuallyFired ? Mod.AbilityCooldown(CooldownTime) : Mod.Cooldown(CooldownTime)
          if CD' - timer <= 0:
              ManuallyFired                    -> IDLE, timer 0 (waits for the player)
              BeginFiring(target) succeeds     -> WINDUP, timer 0
              else                             -> IDLE, timer 0
IDLE:     if not ManuallyFired and the slot is enabled and the mode is not disabled: BeginFiring(target)
```
* All timers are float32 (``bloonsim.f32``). ``CD'`` and ``FD'`` are re-evaluated **every tick** through
  ``engine.modifiers.effective_value``, so Tower Boost shortens a running cooldown at once.
* The interval in ticks is ``max(1,ceil(CD'/dt)) + max(1,ceil(FD'/dt))`` with float32 accumulation. Examples:
  Dart 0/0 = 46+12 = 58 ticks; Sniper 0/0 = 98+12 = 110; Dart under Tower Boost = 26+7 = 33. At most one shot
  per weapon per tick, and no banked shot while idle.
* ``BeginFiring`` needs one of: a live target; ``RequiresTargetToFire == false``; or
  ``CanFireWithNoTargetsAndRoundInProgress`` while the round is active. It also needs ammo left. A committed
  wind-up fires at the target found in the firing tick, or along the last aim direction.
* Between rounds, ManuallyFired and StartsOnCooldown weapons don't advance their timers. ``StartsOnCooldown``
  weapons are created in COOLDOWN. [fix-farm] "Between rounds" = ``side.round.active`` (CRoundManager+0x40) clear,
  which outside Sandbox is only before round 1 (it is never cleared at a round end, ES §2.4).
* Farms (``AllowFiringOnlyOnRoundStart``, ``SpreadCooldownOverRound`` default true): at round start the shot count
  resets, ``CooldownTime = spawn window / MaxShots``, and the weapon enters cooldown. [fix-farm] An upgrade during a
  round re-spreads ``CooldownTime`` with the new MaxShots and rescales the shot count (:func:`on_tower_upgraded`).
* ``Fire`` creates the weapon's tasks immediately (they first run next tick). Each task gets a **snapshot of the
  tower's modifier stack**.

WS3 implementation notes:
* Base times: ``CooldownTime * CooldownTimeMultiplier`` and ``FireDelayTime * FireDelayTimeMultiplier``
  (multipliers default 1; float32), or ``WeaponState.cooldown_override`` for farms.
* ``BeginFiring`` also refuses once ``MaxShots`` shots were fired this round (``shots_this_round``; INFERRED
  placement of the check). ``FiresOnRoundEnd`` weapons fire only from :func:`on_round_start` ([RE-ECO]
  CONFIRMED: despite the name they fire at ROUND START, see ``_fire_on_round_start``), then cool down and go IDLE
  ([fix-weapons2]: IDLE never begins firing them, a cooldown end always goes IDLE).
* ``DisabledOnTargetModes`` and a disabled slot (``WeaponState.enabled``) block ``BeginFiring`` (from IDLE and at
  the cooldown end, which then goes IDLE); targeting, running timers and a committed wind-up continue
  ([tv2-engineer] CWeapon::Process @0x10036cfd8).
* Fire context: root tasks run with ``origin`` = the tower (or ``aim_point`` with ``TargetIsWeaponOrigin``),
  ``hit_row`` = the target's row (weapons whose root tasks are Damage/StatusEffect, e.g. the Sniper),
  ``target_point`` = the target's position or the tower's ``aim_point``, and ``heading`` = the aim direction.
* ``on_round_start`` for a farm uses ``side.round.spawn_window``; with ``SpreadCooldownOverRound`` false the
  data ``CooldownTime`` is kept but the weapon still enters cooldown (INFERRED).
* Ammo: ``TotalAmmo``/``RemainingAmmo`` -> ``WeaponState.ammo``; each shot uses one; ``ReloadOnRoundStart``
  refills at round start. ``RestoreAmmo`` is WS4's.
* Aircraft (``kind == "aircraft"``, processed by the AIRCRAFT phase through :func:`process_weapon`) target like
  any tower: their own mode, range and live position ([RE-AIR] CONFIRMED, ES §4.2). ``ForwardFiring`` (Heli)
  fires along the tower's facing.
* The modifier snapshot is WS4's ``modifiers.snapshot(tower)`` (``engine.tasks.take_snapshot``).
* [dec-aim] Hand-aimed towers (ManualActive / ManualPassive): with ``MatchConfig.hand_aim`` "auto" (default) a placed
  tower that no ``SetAimPoint`` aimed is re-aimed before each shot by :func:`auto_aim_point`, the bot's aim policy
  stand-in (NOT real-game behaviour: the game keeps the placement default, ``towers._default_manual_target``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from bloonsim.engine import modifiers
from bloonsim.engine.towers import WeaponPhase
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import WeaponSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.engine.towers import TowerState, WeaponState
    from bloonsim.match.state import MatchState


# ----------------------------------------------------------------------------------------------------------
# weapon parameters
# ----------------------------------------------------------------------------------------------------------


def base_cooldown(spec: "WeaponSpec", ws: "WeaponState | None" = None) -> float:
    if ws is not None and ws.cooldown_override is not None:
        return ws.cooldown_override
    p = spec.params
    return f32(f32(float(p.get("CooldownTime", 0.0))) * f32(float(p.get("CooldownTimeMultiplier", 1.0))))


def base_fire_delay(spec: "WeaponSpec") -> float:
    p = spec.params
    return f32(f32(float(p.get("FireDelayTime", 0.0))) * f32(float(p.get("FireDelayTimeMultiplier", 1.0))))


def effective_cooldown(tower: "TowerState", spec: "WeaponSpec", ws: "WeaponState") -> float:
    stat = "AbilityCooldown" if spec.params.get("ManuallyFired") else "Cooldown"
    return f32(modifiers.effective_value(tower, stat, base_cooldown(spec, ws)))


def effective_fire_delay(tower: "TowerState", spec: "WeaponSpec") -> float:
    return f32(modifiers.effective_value(tower, "FireDelay", base_fire_delay(spec)))


def interval_ticks(cooldown: float, fire_delay: float, dt: float) -> tuple[int, int]:
    """(cooldown ticks, wind-up ticks) of one attack cycle with float32 accumulation (ES §6.1)."""

    def n(threshold: float, cmp_le: bool) -> int:
        t, k = 0.0, 0
        th = f32(threshold)
        while True:
            t, k = f32(t + dt), k + 1
            if (f32(th - t) <= 0.0) if cmp_le else (t >= th):
                return k

    return n(cooldown, True), n(fire_delay, False)


# ----------------------------------------------------------------------------------------------------------
# targeting for one weapon
# ----------------------------------------------------------------------------------------------------------


def weapon_mode(tower: "TowerState", spec: "WeaponSpec") -> str:
    return spec.params.get("SelfTargetMode") or tower.targeting or "First"


def weapon_camo(gd: "GameData", tower: "TowerState", spec: "WeaponSpec") -> bool:
    if "CanSelfTargetCamo" in spec.params:
        return bool(spec.params["CanSelfTargetCamo"])
    return tower_camo(gd, tower)


def tower_camo(gd: "GameData", tower: "TowerState") -> bool:
    """``CModifierStack::CalculateCanTargetCamo(tower+0x260)``."""
    from bloonsim.engine.towers import tower_field

    # [RE-AIR] CONFIRMED CLaunchAircraftTask::FireAt @0x1003e49d8: a launched plane gets +0x260 = 1 when its user
    # tower detects camo (flags["can_target_camo"], engine.aircraft.launch); flags["spot_camo"]: set while a weapon
    # that found its target through a camo-detecting spotter runs (find_weapon_target)
    base = (bool(tower_field(gd, tower, "CanTargetCamo", False)) or bool(tower.flags.get("can_target_camo"))
            or bool(tower.flags.get("spot_camo")))
    return bool(modifiers.has_flag(tower, "CanTargetCamo", base))


def weapon_range(tower: "TowerState", spec: "WeaponSpec") -> float:
    return f32(modifiers.effective_value(tower, "TargetRange", f32(float(spec.params.get("TargetRange", 0.0)))))


def find_weapon_target(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState",
                       spec: "WeaponSpec", *, global_range: float | None = None,
                       ws: "WeaponState | None" = None) -> int | None:
    """``CBaseTower::ProcessWeapon`` steps 1-3 (+ spotting). ``global_range`` (aircraft: 1000) forces the given
    range with the global getters. ``ws``: the weapon's state (its sprite angle moves a TargetsIndependently
    weapon's search position)."""
    import math

    from bloonsim.engine import targeting as T
    from bloonsim.engine.towers import tower_field

    # [RE-AIR] CONFIRMED: CBaseTower::ProcessWeapon @0x1002b2d96 / FindTarget @0x1002b338c have no aircraft case
    # (no +0x100 IsAircraft test, no read of the user tower +0x428): an aircraft's weapon targets like any tower,
    # with its own mode (+0x244: AcePlane Close, HeliPilotAircraft First, ...), its own range and position.
    # FindTargetFromParentMode only picks the carrier planes' curve target (engine.aircraft).
    mode = weapon_mode(tower, spec)
    if mode in T.NO_TARGET_MODES:
        return None
    camo = weapon_camo(gd, tower, spec)
    ug = _underground_ok(ctx, spec)
    flt = spec.params.get("TargetingFilter")
    if mode in T.GLOBAL_MODES and global_range is None:
        r = math.inf
    elif mode in T.GLOBAL_MODES:
        r = global_range
        mode = "First"  # the global getters of Any/Manual* are First (ES §4.2)
    else:
        r = weapon_range(tower, spec) if global_range is None else global_range
    arc = float(spec.params.get("TargetingArc", 0.0))
    facing = float(tower.flags.get("facing", 0.0))
    px, py = tower.x, tower.y
    if ws is not None and spec.params.get("TargetsIndependently"):
        # [tv-super] CBaseTower::ProcessWeapon 0x1002b2f48-0x1002b2f84: a TargetsIndependently weapon searches from
        # tower + 0.1 * (CWeapon::GetLaunchPosition - tower) (mulps by (0.1, 0.1) @0x100b1a000), float32
        wfp = weapon_fire_position(gd, spec)
        if wfp is not None:
            from bloonsim.engine.targeting import field_origin

            wo = field_origin(side)
            lx, ly = weapon_launch_position(tower, ws, wfp, world=wo)
            tenth = f32(0.1)
            px = _world_add(tower.x, f32(f32(lx - tower.x) * tenth), wo[0])
            py = _world_add(tower.y, f32(f32(ly - tower.y) * tenth), wo[1])
    # rows_in_range + apply_filter + find_target ([perf] one C++ call with the cpp core)
    tgt = T.select_target(side, gd, ctx, px, py, r, camo_ok=camo, underground_ok=ug, targeting_filter=flt,
                          mode=mode, origin=(px, py), facing=facing, arc=arc)
    if tgt is None and spec.params.get("CanSpotFromOtherTowers"):
        # CBaseTower::ProcessWeapon 0x1002b2fce-0x1002b31cb: the towers of the field's CTowerManager (towers and
        # CreateTower sub-towers; aircraft live in CAircraftManager), nearest first; skipped: itself, not enabled
        # (CalculateIsEnabled / IsFunctionallyEnabled), flagged for removal (+0x184), CanSpotForTowers (+0x147)
        # false. A HeliPilot (type 0x40000) spots through its first +0x128 child (the helicopter). The search uses
        # the spotter's position and GetDrawTargetRange, this weapon's mode and filter; when this weapon lacks camo
        # detection and the spotter has it (CalculateCanTargetCamo), the camo exclusion is dropped for that search
        # and a hit runs the weapon's Process with tower+0x260 (CanTargetCamo) set (0x1002b3227-0x1002b3242).
        from bloonsim.engine.tasks.powers_sabotage import functionally_enabled

        spotters = []
        for o in side.towers.values():
            if o.id == tower.id or o.owner != tower.owner or o.kind not in ("tower", "subtower"):
                continue
            if not o.enabled or o.flags.get("sold") or not tower_field(gd, o, "CanSpotForTowers", True):
                continue
            if o.modifiers and not functionally_enabled(o):
                continue
            d2 = (o.x - tower.x) ** 2 + (o.y - tower.y) ** 2
            spotters.append((d2, o.id, o))
        spotters.sort(key=lambda s: (s[0], s[1]))
        for _, _, o in spotters:
            sp = o
            if o.type_name == "HeliPilot" and o.children and o.children[0] in side.towers:
                sp = side.towers[o.children[0]]
            sp_camo = not camo and tower_camo(gd, sp)
            tgt = T.select_target(side, gd, ctx, sp.x, sp.y, draw_target_range(gd, ctx, sp),
                                  camo_ok=camo or sp_camo, underground_ok=ug, targeting_filter=flt, mode=mode,
                                  origin=(sp.x, sp.y), facing=facing, arc=arc)
            if tgt is not None:
                # [WS9] CBaseTower::ProcessWeapon 0x1002b329d: tower+0x148 = the spotter (cleared after the weapon's
                # Process, 0x1002b3280); read by CTargetMovement::OnWeaponFired (ActivateCutOffFromSpotter).
                tower.flags["spotter"] = sp.id
                if sp_camo:
                    tower.flags["spot_camo"] = True
                break
    return tgt


def draw_target_range(gd: "GameData", ctx: "StepContext", tower: "TowerState") -> float:
    """[WS9] ``CBaseTower::GetDrawTargetRange`` @0x1002b373a (CONFIRMED): UseDefaultRangeCircle (tower+0x168) ->
    ``Mod.TargetRange(DefaultRangeSize +0x16c)``; else the largest ``Mod.TargetRange(weapon TargetRange)`` over the
    slots whose weapon is enabled this tick, not ManuallyFired (+0xf7) and ShowRange (+0x19a, ctor default true
    @0x10036c74a); 0 without weapons."""
    from bloonsim.engine.towers import spec as tower_spec, tower_field

    if tower_field(gd, tower, "UseDefaultRangeCircle", False):
        return f32(modifiers.effective_value(tower, "TargetRange",
                                             f32(float(tower_field(gd, tower, "DefaultRangeSize", 0.0)))))
    specs = tower_spec(gd, tower, _policy(ctx)).weapons
    best = f32(0.0)
    for i, w in enumerate(specs):
        if w is None or i >= len(tower.weapons) or not modifiers.slot_enabled(tower, i):
            continue
        r = weapon_range(tower, w)
        if r > best and not w.params.get("ManuallyFired", False) and w.params.get("ShowRange", True):
            best = r
    return best


def _underground_ok(ctx: "StepContext", spec: "WeaponSpec") -> bool:
    if ctx.unknowns.can_target_underground == "weapon_flag_only":
        return bool(spec.params.get("CanTargetUnderground", False))
    ctx.report_unknown("can_target_underground", ctx.unknowns.can_target_underground)
    return bool(spec.params.get("CanTargetUnderground", False))


def _policy(ctx: "StepContext") -> Any:
    from bloonsim.engine.projectiles import _policy as pol

    return pol(ctx)


# ----------------------------------------------------------------------------------------------------------
# state machine
# ----------------------------------------------------------------------------------------------------------


def _round_active(side: "SideState", sandbox: bool = False) -> bool:
    """Round-in-progress test of the weapon state machine. [verify1] In Sandbox (SandboxGame == 1) the weapon gates
    pass as if a round were active: ``CWeapon::Process`` @0x10036cff7-0x10036d02f (ManuallyFired / +0x188 freeze)
    and ``CWeapon::BeginFiring`` @0x10036d2ca (CanFireWithNoTargetsAndRoundInProgress)."""
    return sandbox or bool(side.round.active)


def begin_firing(side: "SideState", tower: "TowerState", ws: "WeaponState", spec: "WeaponSpec", *,
                 sandbox: bool = False) -> bool:
    """``CWeapon::BeginFiring``: WINDUP if allowed (ES §6.1).

    [fix-manual] CONFIRMED @0x10036d284-0x10036d2de: allowed with a live target (+0xc8 set, +0x2fc clear), or
    ``RequiresTargetToFire`` (+0xf6) false, or ``CanFireWithNoTargetsAndRoundInProgress`` (+0x12d) and
    (``CRoundManager+0x40`` set or SandboxGame == 1). The target mode plays no part: neither ``CWeapon::Process``
    @0x10036cfd8 (+0x244 only meets DisabledOnTargetModes) nor ``CBaseTower::ProcessWeapon`` @0x1002b2d96 has a
    ManualActive / ManualPassive branch, and ``CBaseTower::FindTarget`` gives those modes the global
    ``GetFirstBloon()`` (null on an empty field). The Dartling Gun and Mortar weapons fire on an empty field only
    because their files set ``CanFireWithNoTargetsAndRoundInProgress``: park trace slot 1 ticks 5296-5548 (Dartling
    717 keeps its 13-tick cycle with no bloon, round flag 1), wattle_resorts Sandbox trace (Mortar 636 cycles on an
    empty field between rounds)."""
    p = spec.params
    ok = ws.target is not None or p.get("RequiresTargetToFire", True) is False or (
        bool(p.get("CanFireWithNoTargetsAndRoundInProgress")) and _round_active(side, sandbox))
    empty = ws.ammo is not None and ws.ammo <= 0
    if not ok or empty:
        # 0x10036d2ee-0x10036d30c: a refused BeginFiring with ammo (+0x10c) 0 and DisableSlotWhenOutOfAmmo (+0x198)
        # clears the slot's enable flag (slot+0x10)
        if empty and p.get("DisableSlotWhenOutOfAmmo"):
            ws.enabled = False
        return False
    # [tv-bucc] CONFIRMED CWeapon::BeginFiring @0x10036d284 has no MaxShots test: the cap is in CWeapon::Fire
    # (0x10036dbbc-0x10036dbe1), so a capped weapon keeps cycling wind-up / cooldown and only its Fire is refused
    ws.phase = WeaponPhase.WINDUP
    ws.timer = 0.0
    _rotate_to_face_target(side, tower, ws, spec)
    return True


def _rotate_to_face_target(side: "SideState", tower: "TowerState", ws: "WeaponState",
                           spec: "WeaponSpec | None" = None) -> None:
    """[WS9] ``CWeapon::RotateToFaceTarget`` @0x10036cee6 (called at BeginFiring and on every wind-up tick): the
    tower angle (CBaseTower+0xbc) = direction to the live target in degrees + 90, only while tower+0x261 is set (for
    a Bloonchipper: ``CBloonStore::CanFire`` this tick) and the mode is not ManualActive. Kept in
    ``tower.flags["rotation_deg"]`` (0 = up, clockwise; read by MoveOnCurve). [tv-super] The weapon +0x12c test
    (0x10036cf24) is ``TargetsIndependently`` (CWeaponFactory::Create 0x1000add08): such a weapon never turns the
    tower. The store's 8.0 cooldown threshold (@0x100b10814) is in ``_process_weapon``."""
    import math

    from bloonsim.engine.targeting import heading_to, row_of

    if ws.target is None or not tower.flags.get("can_rotate", True) or tower.targeting == "ManualActive":
        return
    if spec is not None and spec.params.get("TargetsIndependently"):
        return
    if tower.kind == "aircraft" and not tower.flags.get("rotates_to_target", True):
        return  # [RE-AIR] tower+0x261 = RotatesToTarget (CTowerFactory::Create 0x10009c5a5); AcePlane false
    r = row_of(side, ws.target)
    b = side.bloons
    if r is None or not bool(b.alive[r]) or bool(b.popped[r]):
        return
    # RotateToFaceTarget stores +0xd0 = bloon GetXY - tower GetXY (float32), the vector CWeapon::Fire @0x10036db8e
    # passes to the root tasks when the weapon has no target (+0xc8 null) at the shot
    ws.private["aim_dir"] = (f32(float(b.x[r]) - tower.x), f32(float(b.y[r]) - tower.y))
    if tower.kind == "aircraft":
        # [RE-AIR] CONFIRMED @0x10036cf54-0x10036cfcc: rot = RadToDeg(atan2(dy, dx) wrapped to [0, 2pi)) + 90 in
        # float32 (kept exactly for aircraft, whose rotation feeds ForwardFiring and UpdateRotationToTarget)
        from bloonsim.engine.aircraft import set_rotation, angle_from_dir

        set_rotation(tower, angle_from_dir(f32(float(b.x[r]) - tower.x), f32(float(b.y[r]) - tower.y)))
        return
    h = heading_to(tower.x, tower.y, float(b.x[r]), float(b.y[r]))
    tower.flags["rotation_deg"] = f32(math.degrees(h) % 360.0)
    # [verify1] the game's own +0xbc value (same function as for aircraft), read by the launch position
    from bloonsim.engine.aircraft import angle_from_dir

    tower.flags["rot_game"] = angle_from_dir(f32(float(b.x[r]) - tower.x), f32(float(b.y[r]) - tower.y))


def _world_add(local: float, d: float, wo: float) -> float:
    """[tv2-dart] ``local + d`` rounded as the game rounds it: on the WORLD float32 grid (side-local + field origin,
    ``constants.FIELD_ORIGIN``), then back to side-local (exact: a world-grid value minus the origin is
    representable). For a tower/bloon position (world-grid already) the world sum is the game's single rounding."""
    if not wo:
        return f32(local + d)
    return f32(f32(f32(local + wo) + d) - wo)


def launch_position(gd: "GameData", tower: "TowerState",
                    world: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
    """[verify1] ``CBaseTower::GetLaunchPosition`` @0x1002b25ac (float32): the tower position plus its sprite's
    ``FirePosition`` (data.fire_position) rotated by the tower angle: ``a = rot * pi / 180 + a0``,
    ``pos + sqrtf(fx*fx + fy*fy) * (cosf(a), sinf(a))``, with ``a0`` = atan2(fy, fx) wrapped to [0, 2pi)
    (``CBaseTower::SetSprite`` @0x1002b2388). The tower position itself when the sprite has no FirePosition.
    [tv2-dart] CONFIRMED 0x1002b262e-0x1002b264b: the sum is ``GetPosition()`` (vfunc +0x108, the WORLD position)
    ``addps`` the offset, so it rounds on the world float32 grid; ``world`` = the side's field origin
    (``targeting.field_origin``). Real trace wattle_resorts m1 tick 2399: a 0/4 centre dart aimed from the
    local-rounded launch point travels 100.62499 after 12 steps (< cut-off 100.625, dies a tick late); from the
    world-rounded point 100.62503 (dies at 12 as in the game)."""
    import math

    from bloonsim.data.fire_position import fire_position

    root = getattr(gd, "root", None)
    if root is None:  # test doubles without a data root: no sprite data
        return (tower.x, tower.y)
    ul0 = sum(1 for p in tower.upgrade_seq if p == 0)
    tdef = gd.towers.get(tower.type_name)
    upf = (getattr(tdef, "raw", None) or {}).get("SpriteUpgradeDefinition")
    fx, fy = fire_position(root, tower.type_name, ul0, len(tower.upgrade_seq) - ul0, upf)
    if fx == 0.0 and fy == 0.0:
        return (tower.x, tower.y)
    fx, fy = f32(fx), f32(fy)
    if tower.flags.get("launch_mirror"):
        # [hand-launch] after a hand switch the tower holds the mirrored FirePosition (engine.subtowers switch_hand):
        # trace 20261027_231523_interchange slot 0, Boomerang 1456 after its switch at 16451: launch (-5, -16), a0
        # 4.4095 (right hand: (5, -16), a0 5.0153); its throws started 10 px from the right hand's point (16464, 16485,
        # 16506) and match tick for tick with the mirror
        fx = f32(-fx)
    a0 = f32(math.atan2(float(fy), float(fx)))
    if a0 < 0.0:
        a0 = f32(a0 + f32(2.0 * math.pi))
    if tower.kind == "aircraft":
        rot = float(tower.flags.get("rotation_deg", 0.0))
    else:
        rot = float(tower.flags.get("rot_game", 0.0))
    a = f32(f32(f32(f32(rot) * f32(math.pi)) / f32(180.0)) + a0)
    r = f32(math.sqrt(f32(f32(fx * fx) + f32(fy * fy))))
    return (_world_add(tower.x, f32(r * f32(math.cos(a))), world[0]),
            _world_add(tower.y, f32(r * f32(math.sin(a))), world[1]))


def weapon_fire_position(gd: "GameData", spec: "WeaponSpec") -> tuple[float, float] | None:
    """[tv-super] ``CWeapon::SetSprite`` @0x10036e2e4: a weapon with its own sprite (``DefaultSprite``, a
    TowerSprites compound sprite) reads that sprite's ``FirePosition`` custom variable into +0x120/+0x124 and its
    angle ``a0 = atan2(y, x)`` (+ 2pi when negative) into +0x128. None when the weapon has no sprite or the sprite no
    FirePosition (CWeapon::Fire then keeps the tower's launch position, 0x10036df1d-0x10036df4d)."""
    name = spec.params.get("DefaultSprite")
    if not name:
        return None
    from bloonsim.data.fire_position import _sprite_fire_position

    fx, fy = _sprite_fire_position(str(gd.root), str(name).removesuffix(".json"))
    if fx == 0.0 and fy == 0.0:
        return None
    return (f32(fx), f32(fy))


def weapon_launch_position(tower: "TowerState", ws: "WeaponState", fp: tuple[float, float],
                           world: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
    """[tv-super] ``CWeapon::GetLaunchPosition`` @0x10036da86 (float32): the TOWER position plus the weapon sprite's
    FirePosition rotated by the sprite's angle: ``a = a0 + rot * pi / 180`` (rot = sprite +0xbc, kept in
    ``ws.private["sprite_rot"]``, 0 for a new sprite), ``pos + sqrtf(x*x + y*y) * (cosf(a), sinf(a))``.
    [tv2-dart] summed on the world grid like :func:`launch_position` (``world`` = field origin)."""
    import math

    fx, fy = fp
    a0 = f32(math.atan2(float(fy), float(fx)))
    if a0 < 0.0:
        a0 = f32(a0 + f32(2.0 * math.pi))
    rot = f32(float(ws.private.get("sprite_rot", 0.0)))
    a = f32(a0 + f32(f32(rot * f32(math.pi)) / f32(180.0)))
    r = f32(math.sqrt(f32(f32(fx * fx) + f32(fy * fy))))
    return (_world_add(tower.x, f32(r * f32(math.cos(a))), world[0]),
            _world_add(tower.y, f32(r * f32(math.sin(a))), world[1]))


#: CWeapon ctor @0x10036c624: +0xd0 (last fire direction of a TargetsIndependently weapon) = (0, -1) (@0x100b15520)
_INITIAL_AIM_DIR = (0.0, -1.0)


def weapon_sprite_draw(side: "SideState", gd: "GameData", tower: "TowerState", ws: "WeaponState",
                       spec: "WeaponSpec") -> None:
    """[tv-super] The weapon sprite rotation set by ``CWeapon::Draw`` @0x10036d4ae (between ticks; read by the next
    Fire through GetLaunchPosition). With the weapon's ``RotatesToTarget`` (+0xf5, ctor true): a
    ``TargetsIndependently`` (+0x12c) weapon with a live target (+0xc8) and ``ShowRange`` (+0x19a, ctor true) faces its
    last fire direction, ``RadToDeg(atan2(d) wrapped to [0, 2pi)) + 90`` with d = +0xd0; any other weapon takes the
    tower angle (+0xbc). Modelled once per tick, before the weapon's FindTarget (= the draw after the previous tick);
    only weapons with a sprite FirePosition are tracked (nothing else reads the sprite angle)."""
    p = spec.params
    if not p.get("RotatesToTarget", True) or weapon_fire_position(gd, spec) is None:
        return
    from bloonsim.engine.aircraft import angle_from_dir
    from bloonsim.engine.targeting import row_of

    live = False
    if ws.target is not None:
        r = row_of(side, ws.target)
        live = r is not None and bool(side.bloons.alive[r]) and not bool(side.bloons.popped[r])
    if p.get("TargetsIndependently") and live and p.get("ShowRange", True):
        dx, dy = ws.private.get("aim_dir", _INITIAL_AIM_DIR)
        ws.private["sprite_rot"] = angle_from_dir(f32(dx), f32(dy))
    else:
        ws.private["sprite_rot"] = f32(float(tower.flags.get("rot_game", 0.0)))


def draw_weapon_sprites(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState",
                        weapons: Any) -> None:
    """[tv-super] The draw after the previous tick, before the tower's weapon loop: ``CWeapon::Draw`` runs for every
    weapon of the tower, also for a FiresWeaponsInSequence slot the tick does not process (``CBaseTower::Process``
    @0x1002b2658 gives such a slot only ``CWeapon::UpdateAnimation``). ``weapons``: the resolved specs by slot. [draw]
    None when this tick ran in the previous tick's render frame (``ctx.same_frame``): ``CWeapon::GetLaunchPosition``
    @0x10036da86 then reads the sprite angle (+0xbc) of the draw before the previous tick (e10_match5 220549 t8808:
    the Sub's second gun launches at angle 294.64, the tower angle before t8807's rotation)."""
    if ctx.same_frame:
        return
    for ws in tower.weapons:
        if ws is None or ws.slot >= len(weapons):
            continue
        w = weapons[ws.slot]
        if w is not None and w.params.get("DefaultSprite"):
            weapon_sprite_draw(side, gd, tower, ws, w)


def enter_cooldown(ws: "WeaponState") -> None:
    """``CWeapon::EnterCooldown``."""
    ws.phase = WeaponPhase.COOLDOWN
    ws.timer = 0.0


def process_weapon(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState",
                   ws: "WeaponState", spec: "WeaponSpec", *, global_range: float | None = None) -> bool:
    """FindTarget (engine.targeting), then one step of the state machine; the spotter mark is cleared afterwards
    (``CBaseTower::ProcessWeapon`` 0x1002b3280). True when the wind-up fired (``CWeapon::Process`` returns 1 only
    from the Fire branch, 0x10036d08f-0x10036d0a2, also when Fire itself is refused by MaxShots)."""
    try:
        return _process_weapon(side, gd, ctx, tower, ws, spec, global_range=global_range)
    finally:
        tower.flags.pop("spotter", None)
        tower.flags.pop("spot_camo", None)


def _process_weapon(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState",
                    ws: "WeaponState", spec: "WeaponSpec", *, global_range: float | None = None) -> bool:
    # [tv2-engineer] CONFIRMED CBaseTower::Process 0x1002b27bf-0x1002b27f0 calls ProcessWeapon for every slot whatever
    # its per-tick enabled flag (+0x48). CBaseTower::ProcessWeapon @0x1002b2d96 runs FindTarget (0x1002b2fb6) and
    # stores weapon+0xc8 (0x1002b3203), then calls the weapon's vtable+0x58 = CWeapon::Process @0x10036cfd8 (vtable
    # for CWeapon @0x100c19ce8), which reads +0x48 only before BeginFiring (cooldown end 0x10036d1a6, idle
    # 0x10036d07e): a disabled slot holds a target (DartMonkey's FanClubDart, real trace), keeps its timers running
    # and a committed wind-up still fires (real trace: the Engineer's inactive SpawnTurret slot, StartsOnCooldown,
    # counts its cooldown from placement and builds a sentry 5 s + 0.45 s after it).
    p = spec.params
    # [fix-weapons2] FiresOnRoundEnd (+0x160) weapons (Monkey Bank income) run the same machine; they are begun only
    # by the round-start event (_fire_on_round_start, Fire + EnterCooldown): IDLE never begins firing (0x10036d0ab)
    # and a cooldown end goes IDLE even after a successful BeginFiring (0x10036d1d7)
    round_start_only = bool(p.get("FiresOnRoundEnd"))
    ws.target = find_weapon_target(side, gd, ctx, tower, spec, global_range=global_range, ws=ws)
    if ws.target is not None:
        _update_aim(side, tower, ws)
    manual = bool(p.get("ManuallyFired"))
    sandbox = bool(getattr(getattr(getattr(ctx, "ms", None), "config", None), "sandbox", False))
    if (manual or p.get("StartsOnCooldown")) and not _round_active(side, sandbox):
        return False  # timers frozen between rounds (ES §6.1)
    dt = ctx.dt
    use_store = bool(p.get("UseBloonStore"))
    can_store = store_can_fire(side, gd, ctx, ws, spec) if use_store else True
    if use_store:
        # CBloonStore::Process @0x100355dc3-0x100355e1d: tower+0x261 = CanFire, but 0 while the tower's last slot holds
        # a ManuallyFired (+0xf7) weapon in cooldown (+0x60 == 1) with timer +0x68 <= 8.0 (@0x100b10814; Supa-Vac)
        rot = can_store
        last = tower.weapons[-1] if tower.weapons else None
        if rot and last is not None and last is not ws and last.phase == WeaponPhase.COOLDOWN and last.timer <= 8.0:
            from bloonsim.engine.towers import spec as tower_spec

            lspec = tower_spec(gd, tower, _policy(ctx)).weapons[-1]
            rot = not (lspec is not None and lspec.params.get("ManuallyFired"))
        tower.flags["can_rotate"] = rot
    if ws.phase == WeaponPhase.WINDUP:
        _rotate_to_face_target(side, tower, ws, spec)
        ws.timer = f32(ws.timer + dt)
        if ws.timer >= effective_fire_delay(tower, spec) and can_store:
            if use_store and ws.target is not None:
                ws.private.setdefault("bloon_store", []).append(int(ws.target))
            fire(side, gd, ctx, tower, ws, spec)
            enter_cooldown(ws)
            if manual:
                tower.flags.pop("ability_target", None)  # an Overclock pick is used by this Fire only
            return True
        return False
    if ws.phase == WeaponPhase.COOLDOWN:
        ws.timer = f32(ws.timer + dt)
        if ws.private.get("target_screen") == "tap":
            # [seg-a] INFERRED: the tap of a tower-targeted ability (engine.abilities.use_ability) leaves its weapon in
            # cooldown for the tap's frame only; the next Process makes it IDLE (timer 0) while the TowerTargetScreen
            # is open: the ManuallyFired BecomeIdle of the cooldown branch (0x10036d173-0x10036d180, CWeapon::BecomeIdle
            # @0x10036d1e4). Real trace btdb_20261017_030424, tower 651 slot 4: COOLDOWN shots 1 timer 0 at 30351, IDLE
            # timer 0 at 30352; the pick's EnterCooldown at the end of 30417 then runs the full 45 s.
            ws.private["target_screen"] = "open"
            ws.phase = WeaponPhase.IDLE
            ws.timer = 0.0
            return
        if f32(effective_cooldown(tower, spec, ws) - ws.timer) <= 0.0:
            # 0x10036d173-0x10036d1d5: ManuallyFired, slot disabled (+0x48), mode in DisabledOnTargetModes (+0x1a0)
            # or a refused BeginFiring -> BecomeIdle
            if (manual or not modifiers.slot_enabled(tower, ws.slot)
                    or tower.targeting in (p.get("DisabledOnTargetModes") or ())
                    or not begin_firing(side, tower, ws, spec, sandbox=sandbox) or round_start_only):
                ws.phase = WeaponPhase.IDLE
                ws.timer = 0.0
        return
    # IDLE (0x10036d07e: only while the slot is enabled, +0x48 = modifiers.slot_enabled)
    if manual or not modifiers.slot_enabled(tower, ws.slot) or round_start_only:
        return
    disabled_modes = p.get("DisabledOnTargetModes") or ()
    if tower.targeting in disabled_modes:
        return
    if not can_store:
        return  # CBloonStore::Process: IDLE begins firing only while CanFire
    begin_firing(side, tower, ws, spec, sandbox=sandbox)


def store_can_fire(side: "SideState", gd: "GameData", ctx: "StepContext", ws: "WeaponState",
                   spec: "WeaponSpec") -> bool:
    """``CBloonStore::CanFire`` @0x100356196 ([WS4b], ES §5.8): False while a MOAB-class bloon is stored; else the
    stored load (Ceramic 3, other bloons 1) must be below ``BloonStoreCap`` (default:
    ``UnknownsConfig.bloon_store_default_cap``). The store (``ws.private["bloon_store"]``, bloon ids in grab order)
    drops a bloon when it pops, leaks (removed rows) or leaves the store (CShredBloon::Remove)."""
    from bloonsim.constants import BLOON_TYPE_FLAGS
    from bloonsim.engine.targeting import row_of

    store = ws.private.get("bloon_store")
    load = 0
    if store:
        b = side.bloons
        keep = []
        for bid in store:
            r = row_of(side, bid)
            if r is None or not bool(b.alive[r]):
                continue
            keep.append(bid)
        store[:] = keep
        for bid in keep:
            flag = BLOON_TYPE_FLAGS[gd.bloon_order[int(b.type_idx[row_of(side, bid)])]]
            if flag >= BLOON_TYPE_FLAGS["MOAB"]:
                return False
            load += 3 if flag == BLOON_TYPE_FLAGS["Ceramic"] else 1
    cap = spec.params.get("BloonStoreCap")
    if cap is None:
        cap = ctx.unknowns.bloon_store_default_cap
    return load < int(cap)


def _update_aim(side: "SideState", tower: "TowerState", ws: "WeaponState") -> None:
    from bloonsim.engine.targeting import heading_to, row_of

    r = row_of(side, ws.target)
    if r is None:
        return
    ws.aim_angle = heading_to(tower.x, tower.y, float(side.bloons.x[r]), float(side.bloons.y[r]))


#: [dec-aim] the hand-aimed targeting modes (CBaseTower +0x244 & 0xc0)
MANUAL_MODES: frozenset[str] = frozenset({"ManualActive", "ManualPassive"})


def wants_auto_aim(ctx: "StepContext", tower: "TowerState", spec: "WeaponSpec") -> bool:
    """[dec-aim] Whether :func:`fire` re-aims ``tower`` with :func:`auto_aim_point` before this shot: the match's
    ``MatchConfig.hand_aim`` is ``"auto"``, the tower is a placed tower (kind "tower", no parent) in a manual mode,
    the weapon is not ForwardFiring, and no ``SetAimPoint`` has aimed the tower (``flags["hand_aimed"]``)."""
    return (tower.targeting in MANUAL_MODES and tower.kind == "tower" and tower.parent_id is None
            and not spec.params.get("ForwardFiring") and not tower.flags.get("hand_aimed")
            and getattr(ctx.ms.config, "hand_aim", "auto") == "auto")


def auto_aim_point(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState",
                   spec: "WeaponSpec") -> tuple[float, float] | None:
    """[dec-aim] The bot's aim policy for a hand-aimed tower (a stand-in for the player's pointer, NOT real-game
    behaviour; ``MatchConfig.hand_aim``; ``bloonsim.live.aim`` sends the same point to the real game).

    Reach = the firing weapon's ``Mod.TargetRange(TargetRange)`` (:func:`weapon_range`; Dartling Gun 625, which covers
    the whole field; the dart's own CutOffDistance 781.25 is longer and is not used). The point is:

    1. the position of the first bloon (``First``: least distance to the end, ties -> higher file RBE) within reach,
       with the weapon's camo / underground / TargetingFilter eligibility (:func:`targeting.select_target`, the
       range-limited First getter, so both engines share the scan);
    2. else the track point furthest along the track within reach: over the side's routes in ascending start-node
       order, the polyline vertex with ``(x - tx)^2 + (y - ty)^2 <= reach^2`` (side-local float32 points, compared
       in double) and the least ``length - cum`` (first one kept on ties);
    3. else None (the aim is left as it is)."""
    from bloonsim.engine import paths
    from bloonsim.engine import targeting as T

    reach = float(weapon_range(tower, spec))
    tgt = T.select_target(side, gd, ctx, tower.x, tower.y, reach, camo_ok=weapon_camo(gd, tower, spec),
                          underground_ok=_underground_ok(ctx, spec), targeting_filter=spec.params.get("TargetingFilter"),
                          mode="First", origin=(tower.x, tower.y))
    row = T.row_of(side, tgt)
    if row is not None:
        return float(side.bloons.x[row]), float(side.bloons.y[row])
    routes = paths.side_routes(gd, side.map_name, side.map_side, ctx.unknowns.link_flag_underground_bit)
    return furthest_track_point(routes, float(tower.x), float(tower.y), reach)


def furthest_track_point(routes: Any, x: float, y: float, reach: float) -> tuple[float, float] | None:
    """[dec-aim] Step 2 of :func:`auto_aim_point` (also ``bloonsim.live.aim``): over ``routes`` (start node ->
    ``engine.paths.RuntimeRoute``) in ascending key order, the side-local vertex within ``reach`` of ``(x, y)``
    (``dx^2 + dy^2 <= reach^2`` in double) with the least ``length - cum``, the first one on ties; None when no vertex
    is in reach."""
    rr = reach * reach
    best: tuple[float, float, float] | None = None
    for key in sorted(routes):
        r = routes[key]
        xs, ys, cum = r.xs.tolist(), r.ys.tolist(), r.cum.tolist()
        length = float(r.length)
        for i in range(len(xs)):
            dx, dy = xs[i] - x, ys[i] - y
            if dx * dx + dy * dy > rr:
                continue
            left = length - cum[i]
            if best is None or left < best[0]:
                best = (left, xs[i], ys[i])
    return None if best is None else (best[1], best[2])


def with_fire_modifiers(snapshot: tuple[Any, ...], ws: "WeaponState") -> tuple[Any, ...]:
    """[WS9] ``CWeapon::Fire`` 0x10036dc93-0x10036dcf8 (CONFIRMED): after copying the tower's stack, every entry
    ``(period, modifier)`` of the weapon's per-fire map (+0x148, ``CWeapon::AddFireCountModifier`` @0x10036db48) with
    ``shots(+0x140) % period == 0`` is added at level 0 (``CModifierStack::AddModifier(mod, 0)``), i.e. after the
    level-0 entries already copied. Kept as ``ws.private["fire_modifiers"] = [(period, {stat: (a, b)})]``."""
    out = list(snapshot)
    for period, values in ws.private["fire_modifiers"]:
        if period and ws.shots_this_round % int(period) == 0:
            mi = modifiers.ModifierInstance(insertion_id=1 << 62, level=0, source=f"fire:slot{ws.slot}",
                                            values=dict(values))
            idx = sum(1 for m in out if m.level <= 0)
            out.insert(idx, mi)
    return tuple(out)


def fire(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState", ws: "WeaponState",
         spec: "WeaponSpec", *, count_shot: bool = True) -> None:
    """Run the weapon's task tree once (creating live tasks with a modifier snapshot). ``count_shot=False``: the
    tasks run without CWeapon::Fire's shot / ammo bookkeeping (an Overclock pick, engine.abilities)."""
    from bloonsim.engine.tasks import TaskContext, run_task
    from bloonsim.engine.targeting import heading_to, row_of
    from bloonsim.engine.towers import tower_field, weapon_ref

    mx = spec.params.get("MaxShots")
    if mx and ws.shots_this_round >= int(mx):
        # [tv-bucc] CONFIRMED CWeapon::Fire 0x10036dbbc-0x10036dbe1: MaxShots (+0x130) != 0 and shots (+0x140) >=
        # MaxShots -> return before anything is created or counted (the caller still enters cooldown). Trace
        # btdb_20261017_001524_p99111_m1: the Buccaneer's Crows Nest (MaxShots 1, fired by PlacementFiringSequence)
        # keeps cycling every 62 ticks with shots = 1.
        return
    if wants_auto_aim(ctx, tower, spec):
        # [dec-aim] the bot's hand-aim stand-in (MatchConfig.hand_aim "auto"): re-aim before the shot
        pt = auto_aim_point(side, gd, ctx, tower, spec)
        if pt is not None:
            from bloonsim.engine.towers import set_manual_target

            set_manual_target(tower, pt[0], pt[1])
    b = side.bloons
    row = row_of(side, ws.target)
    if row is not None and not bool(b.alive[row]):
        row = None
    target_point = None
    # [tv2-dartling] CWeapon::Fire 0x10036decb-0x10036df19 / 0x10036e0df (CONFIRMED): a tower in a manual mode
    # (+0x244 & 0xc0: ManualActive / ManualPassive), not ForwardFiring, fires along manual target (+0x264) - tower
    # position from its launch position (TargetIsWeaponOrigin +0x274: from the manual target); its weapon's bloon
    # target only goes to the tasks.
    manual = (tower.targeting in ("ManualActive", "ManualPassive") and tower.aim_point is not None
              and not spec.params.get("ForwardFiring"))
    if manual:
        target_point = (float(tower.aim_point[0]), float(tower.aim_point[1]))
        ws.aim_angle = heading_to(tower.x, tower.y, *target_point)
    elif row is not None:
        target_point = (float(b.x[row]), float(b.y[row]))
        ws.aim_angle = heading_to(tower.x, tower.y, *target_point)
    elif tower.aim_point is not None:
        target_point = (float(tower.aim_point[0]), float(tower.aim_point[1]))
        if target_point != (tower.x, tower.y):
            ws.aim_angle = heading_to(tower.x, tower.y, *target_point)
    if spec.params.get("ForwardFiring"):
        # [RE-AIR] CONFIRMED CWeapon::Fire 0x10036de4e-0x10036dec9 (weapon +0xf4, CWeaponFactory::Create
        # 0x1000ad8ec): the fire direction is the tower's facing, (cosf, sinf)(DegToRad(rot(+0xbc) - 90)), not the
        # direction to the target (Heli Pilot). Sim heading = that angle + 90 deg.
        from bloonsim.engine.aircraft import heading_from_rotation

        ws.aim_angle = heading_from_rotation(float(tower.flags.get("rotation_deg", 0.0)))
    # [verify1] CWeapon::Fire 0x10036de45: the root tasks start at CBaseTower::GetLaunchPosition (sprite FirePosition)
    # and the direction to the target is taken from there (0x10036e019-0x10036e024)
    from bloonsim.engine.targeting import field_origin

    wo = field_origin(side)
    origin = launch_position(gd, tower, world=wo)
    if (origin != (tower.x, tower.y) and target_point is not None and not spec.params.get("ForwardFiring")
            and not manual):
        ws.aim_angle = heading_to(origin[0], origin[1], *target_point)
    # [tv-super] CWeapon::Fire 0x10036df1d-0x10036df89: a weapon whose own sprite has a FirePosition starts its tasks
    # at CWeapon::GetLaunchPosition instead, the direction to the target is taken from there, and a
    # TargetsIndependently weapon keeps that direction (+0xd0) for its sprite rotation (weapon_sprite_draw)
    wfp = weapon_fire_position(gd, spec)
    manual_dir = None
    if manual:
        manual_dir = (f32(target_point[0] - tower.x), f32(target_point[1] - tower.y))
        if tower_field(gd, tower, "TargetIsWeaponOrigin", False):
            origin = target_point
    if wfp is not None:
        origin = weapon_launch_position(tower, ws, wfp, world=wo)
        if row is not None:
            # 0x10036df57-0x10036df89: with a live weapon target, also for a manual tower: target - weapon position
            target_point = (float(b.x[row]), float(b.y[row]))
            manual_dir = None
            ws.aim_angle = heading_to(origin[0], origin[1], *target_point)
            if spec.params.get("TargetsIndependently"):
                ws.private["aim_dir"] = (f32(f32(target_point[0]) - origin[0]), f32(f32(target_point[1]) - origin[1]))
    if not manual and tower.aim_point is not None and tower_field(gd, tower, "TargetIsWeaponOrigin", False):
        origin = (float(tower.aim_point[0]), float(tower.aim_point[1]))
    from bloonsim.engine.tasks import take_snapshot

    snapshot = take_snapshot(tower)
    if ws.private.get("fire_modifiers"):
        snapshot = with_fire_modifiers(snapshot, ws)
    tctx = TaskContext(side=side, gd=gd, ctx=ctx, owner_player=tower.owner, tower=tower, weapon_slot=ws.slot,
                       origin=origin, target_bloon=ws.target if row is not None else None,
                       target_point=target_point, hit_row=row, modifier_snapshot=snapshot,
                       ref=weapon_ref(tower, ws.slot), heading=ws.aim_angle,
                       can_hit_camo=weapon_camo(gd, tower, spec))
    tctx.extra["underground_ok"] = _underground_ok(ctx, spec)
    if spec.params.get("ForwardFiring"):
        # [verify1] CWeapon::Fire 0x10036de58-0x10036dec9: (cosf, sinf)(DegToRad(rot - 90)) * sqrtf(1)
        import math

        from bloonsim.engine.aircraft import _deg_to_rad

        r = _deg_to_rad(f32(f32(float(tower.flags.get("rotation_deg", 0.0))) - 90.0))
        tctx.extra["dir"] = (f32(math.cos(r)), f32(math.sin(r)), ws.aim_angle)
    elif manual_dir is not None:
        tctx.extra["dir"] = (manual_dir[0], manual_dir[1], ws.aim_angle)
    elif target_point is not None:
        # [verify1] CWeapon::Fire 0x10036e019-0x10036e024: the vector handed to the root tasks = target - launch pos
        tctx.extra["dir"] = (f32(target_point[0] - origin[0]), f32(target_point[1] - origin[1]), ws.aim_angle)
    else:
        # CWeapon::Fire @0x10036db8e with no target (+0xc8 null): the vector is +0xd0 (RotateToFaceTarget's last
        # bloon - tower, ctor (0, -1))
        dx, dy = ws.private.get("aim_dir", _INITIAL_AIM_DIR)
        tctx.extra["dir"] = (dx, dy, ws.aim_angle)
    disabled = set(disabled_root_tasks(ws, spec))
    for i, task in enumerate(spec.tasks):
        if i in disabled:
            continue
        sub = TaskContext(side=side, gd=gd, ctx=ctx, owner_player=tctx.owner_player, tower=tower,
                          weapon_slot=ws.slot, origin=origin, target_bloon=tctx.target_bloon,
                          target_point=target_point, hit_row=row, modifier_snapshot=snapshot, path=(i,),
                          extra=dict(tctx.extra), ref=tctx.ref, heading=tctx.heading,
                          can_hit_camo=tctx.can_hit_camo)
        run_task(task, sub)
    if not count_shot:
        return
    ws.shots_this_round += 1
    if ws.ammo is not None:
        ws.ammo -= 1


def fire_from_bloon(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState", slot: int,
                    row: int, src_status: int | None = None) -> bool:
    """[tv2-ice] Fire of a weapon status effect's copy of ``tower``'s weapon ``slot`` at bloon ``row``
    (``CWeaponStatusEffect::FireWeapon`` @0x1001f918a, ``CViralFrostStatusEffect::FireWeapon`` @0x1001f84ab): the
    copy (``CWeapon::Clone`` @0x10036e542) gets +0xdc = 1 and target +0xc8 = the bloon, then ``CWeapon::Fire``. With
    +0xdc set the root tasks start at the target bloon's position (0x10036dfdd-0x10036dff7) and their direction is
    target - tower launch position (0x10036e019-0x10036e024); the root tasks hit that bloon. The copy counts its own
    shots: the tower's weapon is untouched. Returns False when the tower has no such weapon."""
    from bloonsim.engine.tasks import TaskContext, run_task, take_snapshot
    from bloonsim.engine.targeting import heading_to
    from bloonsim.engine.towers import spec as tower_spec
    from bloonsim.engine.towers import weapon_ref

    rt = tower_spec(gd, tower, _policy(ctx))
    if slot >= len(rt.weapons) or rt.weapons[slot] is None:
        return False
    spec = rt.weapons[slot]
    b = side.bloons
    bx, by = float(b.x[row]), float(b.y[row])
    launch = launch_position(gd, tower)
    heading = heading_to(launch[0], launch[1], bx, by)
    snapshot = take_snapshot(tower)
    bid = int(b.id[row])
    extra = {"underground_ok": _underground_ok(ctx, spec),
             "dir": (f32(f32(bx) - f32(launch[0])), f32(f32(by) - f32(launch[1])), heading)}
    before = set(side.tasks) | {getattr(k, "id", None) for k in side.pending_tasks}
    ws = tower.weapons[slot] if slot < len(tower.weapons) else None
    disabled = set(disabled_root_tasks(ws, spec)) if ws is not None else set(
        int(i) for i in (spec.params.get("DisabledTasks") or ()))
    for i, task in enumerate(spec.tasks):
        if i in disabled:
            continue
        sub = TaskContext(side=side, gd=gd, ctx=ctx, owner_player=tower.owner, tower=tower, weapon_slot=slot,
                          origin=(bx, by), target_bloon=bid, target_point=(bx, by), hit_row=row,
                          modifier_snapshot=snapshot, path=(i,), extra=dict(extra), ref=weapon_ref(tower, slot),
                          heading=heading, can_hit_camo=weapon_camo(gd, tower, spec))
        run_task(task, sub)
    if src_status is not None:
        # [tv2-ice] the tasks belong to the clone, which the status effect deletes with itself
        # (~CWeaponStatusEffect @0x1001f8f23): the recorder's owner (through the weapon) reads 0 afterwards
        # (real trace wattle_resorts tick 12546: shards 1729 of a bloon popped at 12546 have owner 0)
        for k in list(side.tasks.values()) + list(side.pending_tasks):
            if getattr(k, "id", None) not in before and isinstance(getattr(k, "private", None), dict):
                k.private["wse_src"] = (bid, int(src_status))
    return True


def disabled_root_tasks(ws: "WeaponState", spec: "WeaponSpec") -> tuple[int, ...]:
    """[WS9] The weapon's ``CEnabledSubtaskFilter`` (+0x90): its ``DisabledTasks`` root-task indices, changed at run
    time by ChangeSubtaskEnabled (``WeaponState.private["disabled_tasks"]``, ES §6.1a)."""
    d = ws.private.get("disabled_tasks")
    if d is not None:
        return tuple(int(i) for i in d)
    return tuple(int(i) for i in (spec.params.get("DisabledTasks") or ()))


def trigger(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState", ws: "WeaponState",
            spec: "WeaponSpec") -> None:
    """Fire now and enter cooldown (abilities: WS4's ``use_ability`` calls this; ES §1.3 ``EnterCooldown``)."""
    ws.target = find_weapon_target(side, gd, ctx, tower, spec, ws=ws)
    try:
        fire(side, gd, ctx, tower, ws, spec)
    finally:
        tower.flags.pop("spotter", None)
    enter_cooldown(ws)


# ----------------------------------------------------------------------------------------------------------
# round hooks
# ----------------------------------------------------------------------------------------------------------


def _iter_weapons(side: "SideState", gd: "GameData", ctx: "StepContext"):  # noqa: ANN202
    from bloonsim.engine.towers import spec as tower_spec

    pol = _policy(ctx)
    for t in list(side.towers.values()):
        rt = tower_spec(gd, t, pol)
        for ws in t.weapons:
            if ws is None or ws.slot >= len(rt.weapons) or rt.weapons[ws.slot] is None:
                continue
            yield t, ws, rt.weapons[ws.slot]


def reset_for_round(side: "SideState", ws: "WeaponState", spec: "WeaponSpec", round_start: bool = False) -> None:
    """Round-start (``round_start``) or mid-round placement handling of one weapon (ES §6.4). EnterCooldown: the
    round-start reset (``CWeapon::HandleEvent(CRoundStartedEvent)`` @0x10036c9b4, spread block 0x10036caf1-0x10036cb22)
    enters it only with ``SpreadCooldownOverRound`` (+0xfa); the spawn reset (``HandleEvent(CTowerSpawnedEvent)``
    @0x10036cbd4, spread block 0x10036cc24-0x10036cc55) always. A non-spread weapon (Cobra Wired Funds) keeps its phase and timer at a round start."""
    p = spec.params
    if p.get("ReloadOnRoundStart") and p.get("TotalAmmo") is not None:
        ws.ammo = int(p["TotalAmmo"])
    if p.get("AllowFiringOnlyOnRoundStart"):
        ws.shots_this_round = 0
        mx = int(p.get("MaxShots", 1) or 1)
        if p.get("SpreadCooldownOverRound", True):
            from bloonsim.engine.collectables import spread_cooldown

            ws.cooldown_override = spread_cooldown(side.round.spawn_window, mx)
            enter_cooldown(ws)
        elif not round_start:
            enter_cooldown(ws)


def _round_half_up(v: float) -> float:
    """``MATHS::roundf`` @0x1007daf3a: ``floorf(v)`` when ``v - floorf(v) < 0.5`` (@0x100b0daa8), else ``ceilf(v)``
    (NaN stays NaN)."""
    import math

    if v != v or math.isinf(v):
        return v
    lo = float(math.floor(v))
    return lo if f32(v - lo) < 0.5 else float(math.ceil(v))


def _cvttss2si_u32(v: float) -> int:
    """``cvttss2si`` to a 64-bit register, low 32 bits stored as the unsigned shot count (+0x140). NaN, inf and
    |v| >= 2^63 give the integer indefinite 0x8000000000000000, i.e. 0."""
    import math

    if v != v or math.isinf(v) or abs(v) >= 2.0 ** 63:
        return 0
    return int(v) & 0xFFFFFFFF


def rescale_shots(shots: int, total_ammo: int, max_shots: int) -> int:
    """[fix-farm] The shot count after an upgrade during a round (``CWeapon::HandleEvent(CTowerUpgradedEvent)``
    0x10036ccf2-0x10036cd48): ``shots = cvttss2si(roundf(f32(f32(shots) / f32(-TotalAmmo)) * f32(MaxShots)))``,
    with ``-TotalAmmo`` (+0xfc negated) = the MaxShots stored at the weapon's last reset (see
    :func:`on_tower_upgraded`) and ``MaxShots`` (+0x130) already the upgraded value."""
    old = f32(float(-int(total_ammo)))
    s = f32(float(int(shots) & 0xFFFFFFFF))
    if old == 0.0:  # divss by +0: NaN for 0/0, +inf otherwise
        q = float("nan") if s == 0.0 else float("inf")
    else:
        q = f32(s / old)
    v = f32(q * f32(float(int(max_shots) & 0xFFFFFFFF)))  # inf/NaN pass through struct packing unchanged
    return _cvttss2si_u32(_round_half_up(v))


def on_tower_upgraded(side: "SideState", tower: "TowerState", old_rt: Any, new_rt: Any,
                      fresh_slots: tuple[int, ...] | list[int] = ()) -> None:
    """[fix-farm] ``CWeapon::HandleEvent(CTowerUpgradedEvent)`` @0x10036ccb4 (CONFIRMED), sent by
    ``CTowerManager::UpgradeTower`` after ApplyUpgrade / IncrementUpgradeLevel and before FirePlacementSequence
    (0x10016e870-0x10016e8bb), to every ``AllowFiringOnlyOnRoundStart`` (+0xf9) weapon (only those subscribe,
    ``CWeapon::SetUserTower`` 0x10036ce26-0x10036ce52), swapped-in weapons included:

    * while the round is active (round manager +0x40) and the event's tower is the weapon's user tower: the shot
      count is rescaled to the new MaxShots (:func:`rescale_shots`) and, with ``SpreadCooldownOverRound`` (+0xfa),
      ``CooldownTime (+0x194) = round duration (rm+0x3c) / MaxShots``. Phase and timer are untouched: a running
      cooldown continues against the new, shorter CooldownTime;
    * always (+0xf9 and +0xfa): TotalAmmo (+0xfc) and +0x104 = -MaxShots (0x10036cd8f-0x10036cdd2).

    +0xfc is not kept as state: the round-start (0x10036caf1-0x10036cb22) and mid-round spawn
    (0x10036cc24-0x10036cc55) resets and every upgrade event write -MaxShots into it, so for a spread weapon edited in
    place it is -(the previous resolved MaxShots); a weapon swapped in by this upgrade still has its file TotalAmmo
    (ctor default -1 @0x10036c67e), as has a non-spread weapon (Wired Funds). Real trace
    btdb_20261017_164552_swamp_Arena_m1: farm 811 (placed mid-round 1 at tick 745, cooldown 5.7207/2) bought 1/0 and
    2/0 before its first shot and fired at tick 794-795 = 0.8167 s = 5.7207/7 after placement; farm 762 (field 1,
    round 2, 1/0 with 3 of 3 shots) bought 2/0 at tick 2142: shots 3 -> 7 = 3/3*7."""
    if not side.round.active:
        return
    for ws in tower.weapons:
        if ws is None or ws.slot >= len(new_rt.weapons) or new_rt.weapons[ws.slot] is None:
            continue
        p = new_rt.weapons[ws.slot].params
        if not p.get("AllowFiringOnlyOnRoundStart"):
            continue
        spread = bool(p.get("SpreadCooldownOverRound", True))
        old_w = None
        if ws.slot not in fresh_slots and old_rt is not None and ws.slot < len(old_rt.weapons):
            old_w = old_rt.weapons[ws.slot]
        if spread and old_w is not None:
            total = -int(old_w.params.get("MaxShots", 0) or 0)
        else:
            total = p.get("TotalAmmo")
            total = -1 if total is None else int(total)
        mx = int(p.get("MaxShots", 0) or 0)
        ws.shots_this_round = rescale_shots(ws.shots_this_round, total, mx)
        if spread:
            from bloonsim.engine.collectables import spread_cooldown

            ws.cooldown_override = spread_cooldown(side.round.spawn_window, mx)


def on_round_start(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Round-start hook for field ``ctx.slot``: per weapon, in the order of ``CWeapon::HandleEvent(CRoundStartedEvent)``
    @0x10036c9b4 ([RE-ECO] CONFIRMED):

    1. bank interest on a ``MaxMoney`` weapon (0x10036c9c6-0x10036ca43, ``collectables.apply_bank_interest``);
    2. ``FiresOnRoundEnd`` weapons fire here, not at round end (0x10036ca53-0x10036caa3; the CRoundEndedEvent handler
       @0x10036cbc8 is empty): see :func:`_fire_on_round_start`;
    3. clear the target; farm reset (see module doc)."""
    from bloonsim.engine.collectables import apply_bank_interest

    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    fresh = getattr(ctx, "fresh_weapons", None) or ()
    knob = ctx.unknowns.fresh_round_end_weapon
    for t, ws, spec in _iter_weapons(side, gd, ctx):
        if "MaxMoney" in spec.params and t.bank is not None:
            apply_bank_interest(side, gd, ctx, t)
        if spec.params.get("FiresOnRoundEnd"):
            # [sim-audit r9] UnknownsConfig.fresh_round_end_weapon: a weapon swapped in on this tick does not fire
            fresh_skip = False
            if any(ws is f for f in fresh):
                if knob != "skip_creation_tick":
                    ctx.report_unknown("fresh_round_end_weapon", knob)
                fresh_skip = knob != "fire"
            if not fresh_skip:
                _fire_on_round_start(side, gd, ctx, t, ws, spec)
        ws.target = None
        _round_start_reload(ws, spec)
        reset_for_round(side, ws, spec, round_start=True)


def _round_start_reload(ws: "WeaponState", spec: "WeaponSpec") -> None:
    """[eng-cobra] INFERRED from the pro records (DUEFPWG seat 1): an ``AllowFiringOnlyOnRoundStart`` weapon with a
    ``TotalAmmo`` (only the Cobra's Wired Funds, TotalAmmo 1, RemainingAmmo 0) is refilled to TotalAmmo at each
    round start, so it pays once per round start (+72 at round 2, +73 at round 3, +74 at round 4) and nothing when
    it is bought or created by an upgrade mid-round (RemainingAmmo 0: the record's 1/0 at tick 1129 costs exactly
    400). Only the round-start event refills: the mid-round spawn reset (:func:`reset_for_round`) does not."""
    p = spec.params
    if p.get("AllowFiringOnlyOnRoundStart") and p.get("TotalAmmo") is not None:
        ws.ammo = int(p["TotalAmmo"])


def _fire_on_round_start(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState",
                         ws: "WeaponState", spec: "WeaponSpec") -> None:
    """[RE-ECO] CONFIRMED (CWeapon::HandleEvent(CRoundStartedEvent) 0x10036ca53-0x10036caa3): an enabled IDLE
    ``FiresOnRoundEnd`` (+0x160) weapon counts the round (+0x168); once the count reaches
    ``NumberOfRoundsBetweenShots`` (+0x164, ctor default 0 @0x10036c71b) it runs BeginFiring(null) and, if that
    started the wind-up, Fire + EnterCooldown at once; the count restarts at 0. CWeapon::Process never begins firing
    such a weapon from IDLE and returns it to IDLE after its cooldown (0x10036d0ab, 0x10036d1d7), see
    ``_process_weapon``. [fix-weapons2] CONFIRMED by the park trace btdb_20261017_170603 slot 1: the x/3 Monkey Bank
    (farm 731, ``MonkeyBankIncome`` = weapon slot 2, CooldownTime 1.0) shows COOLDOWN timer 1/60 in the round-start frame
    12501 and IDLE again 60 ticks later without a second shot; a weapon still cooling down at the next round start
    does not fire (0x10036ca62)."""
    if not modifiers.slot_enabled(tower, ws.slot) or ws.phase != WeaponPhase.IDLE:
        return
    n = int(ws.private.get("rounds_since_shot", 0)) + 1
    ws.private["rounds_since_shot"] = n
    if n < int(spec.params.get("NumberOfRoundsBetweenShots", 0) or 0):
        return
    if begin_firing(side, tower, ws, spec):
        fire(side, gd, ctx, tower, ws, spec)
        enter_cooldown(ws)  # [fix-weapons2] 0x10036ca9e: CooldownTime runs, then Process returns it to IDLE
    ws.private["rounds_since_shot"] = 0
