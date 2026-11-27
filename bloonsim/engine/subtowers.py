"""Sub-towers and aircraft (ES §6.3, §6.3a).  [WS4] [RE-AIR]

* AIRCRAFT phase (``CAircraftManager`` = ``CTowerManager::Process`` @0x10016de4c, after ROUND_SPAWNING), per
  aircraft in insertion order: ``CBaseTower::Process`` (weapons; then, while enabled, ``elapsed += dt`` and
  ``elapsed >= Duration`` flags removal), ``CAircraft::Process`` / ``UpdateMotion`` (always), then removal in the
  same tick when flagged. Flight: ``engine.aircraft`` (``UnknownsConfig.aircraft_motion``, CONFIRMED "binary").
* Lifetimes of other sub-towers: round-time ``TowerLifetime`` only while a round is active.
* Aircraft weapons target like any tower (own mode, range and position; ES §4.2).

Implementation status:
* Aircraft are ``TowerState(kind="aircraft")`` in ``side.towers`` with ``parent_id`` set and listed in the parent's
  ``children`` (the +0x128 list). AircraftList planes (Ace, Heli) take their weapon specs from
  ``GameData.resolved(parent).aircraft``; launched planes (carrier, Phoenix, Supply Drop) from their own .tower.
  Their flight state is ``flags["air"]`` (``engine.aircraft.AirState``).
* Sub-towers (sentries, ``CreateTower``) are ``TowerState(kind="subtower")`` processed by WS3's TOWERS phase like any
  tower (``round_lifetime_left`` = TowerLifetime counts only while a round is active).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec
    from bloonsim.data.upgrades import ResolvedTower
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.engine.tasks import TaskContext
    from bloonsim.engine.towers import TowerState
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.state import MatchState


def aircraft_spec(gd: "GameData", side: "SideState", aircraft: "TowerState") -> "ResolvedTower | None":
    """Resolved aircraft definition: ``GameData.resolved(parent type, parent purchase sequence).aircraft``; a
    launched aircraft ([WS4b] ``flags["launched"]``) uses its own .tower (no upgrades)."""
    if aircraft.flags.get("launched"):
        return gd.resolved(aircraft.type_name, tuple(aircraft.upgrade_seq))
    parent = side.towers.get(aircraft.parent_id) if aircraft.parent_id is not None else None
    if parent is None:
        ps = aircraft.flags.get("parent_spec")  # [air-sold] the sold parent's definition, for its last run
        return gd.resolved(ps[0], ps[1]).aircraft if ps is not None else None
    return gd.resolved(parent.type_name, parent.upgrade_seq).aircraft


def tower_ref_name(ref: Any) -> str:
    """``"AircraftCarrier.tower"`` -> ``"AircraftCarrier"`` (task data names towers with the file extension)."""
    s = str(ref)
    return s[:-6] if s.endswith(".tower") else s


def tick_lifetime(side: "SideState", ctx: "StepContext", tower: "TowerState") -> bool:
    """``CBaseTower::Process`` lifetimes (ES §6.3): the real-time ``Duration`` always runs; the round-time
    ``TowerLifetime`` only while a round is active. Returns True when the tower expired."""
    expired = False
    if tower.lifetime_left is not None:
        tower.lifetime_left = f32(tower.lifetime_left - ctx.dt)
        expired = expired or tower.lifetime_left <= 0.0
    from bloonsim.engine.towers import _lifetime_runs

    if tower.round_lifetime_left is not None and _lifetime_runs(side, ctx):
        tower.round_lifetime_left = f32(tower.round_lifetime_left - ctx.dt)
        expired = expired or tower.round_lifetime_left <= 0.0
    return expired


def update_motion(side: "SideState", gd: "GameData", ctx: "StepContext", aircraft: "TowerState") -> None:
    """``CAircraft::UpdateMotion`` @0x10029e2dc (``engine.aircraft``). An aircraft without flight state (test doubles,
    ``aircraft_motion = "stay"``) stays where it is."""
    from bloonsim.engine import aircraft as air

    st = air.state(aircraft)
    if st is not None and ctx.unknowns.aircraft_motion == "binary":
        air.update_motion(side, gd, ctx, aircraft, st)
    elif ctx.unknowns.aircraft_motion != "binary":
        ctx.report_unknown("aircraft_motion", str(ctx.unknowns.aircraft_motion))


def _process_flying(side: "SideState", gd: "GameData", ctx: "StepContext", a: "TowerState",
                    spec: "ResolvedTower") -> None:
    """[RE-AIR] One aircraft with flight state: ``CBaseTower::Process`` (weapons in ``run_weapon_slots`` order; then,
    while enabled, ``elapsed(+0x180) += dt`` and ``Duration > 0 and elapsed >= Duration`` set +0x184,
    0x1002b2c67-0x1002b2c91), ``CAircraft::Process`` @0x10029e278 -> ``UpdateMotion`` (always), then removal in the
    same tick (``CTowerManager::Process`` @0x10016de4c)."""
    from bloonsim.engine import aircraft as air
    from bloonsim.engine.modifiers import recombine_if_dirty
    from bloonsim.engine.towers import remove_tower, run_weapon_slots
    from bloonsim.engine.weapons import draw_weapon_sprites, process_weapon

    st = air.state(a)
    assert st is not None
    a.flags["rotates_to_target"] = bool(air._field(gd, a, "RotatesToTarget", False))
    if a.enabled:
        recombine_if_dirty(side, gd, ctx, a)
        # CBaseTower::ProcessWeapon 0x1002b2ddb: no weapon Process while the aircraft's own stack is not functionally
        # enabled (Knock Out on its tower reaches the planes, modifiers._targets_in_range; cards trace 185204 t2460:
        # the AcePlane's weapon timers stop)
        from bloonsim.engine.tasks.powers_sabotage import functionally_enabled

        functional = not a.modifiers or functionally_enabled(a)

        def run(slot: int) -> bool | None:
            ws = a.weapons[slot] if slot < len(a.weapons) else None
            w = spec.weapons[slot] if slot < len(spec.weapons) else None
            fired = (process_weapon(side, gd, ctx, a, ws, w)
                     if ws is not None and w is not None and functional else False)
            return bool(fired) if a.id in side.towers else None

        draw_weapon_sprites(side, gd, ctx, a, spec.weapons)
        run_weapon_slots(gd, a, spec, run)
        if a.id not in side.towers:
            return
        dur = air._field(gd, a, "Duration", None)
        st.elapsed = f32(st.elapsed + ctx.dt)
        if dur is not None and float(dur) > 0.0:
            a.lifetime_left = f32(f32(float(dur)) - st.elapsed)
            if st.elapsed >= f32(float(dur)):
                st.remove = True
    update_motion(side, gd, ctx, a)
    if st.remove and a.id in side.towers:
        remove_tower(side, ctx, a.id)


def process_aircraft(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase AIRCRAFT for field ``ctx.slot``. Wave-1 seam default: a no-op while no aircraft exists."""
    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    aircraft = [t for t in side.towers.values() if t.kind == "aircraft"]
    if not aircraft:
        return
    from bloonsim.engine import aircraft as air
    from bloonsim.engine.modifiers import recombine_if_dirty
    from bloonsim.engine.towers import remove_tower
    from bloonsim.engine.weapons import draw_weapon_sprites, process_weapon

    for a in aircraft:
        if a.id not in side.towers:
            continue
        spec = aircraft_spec(gd, side, a)
        if spec is None:
            ctx.report_unimplemented("aircraft without parent")
            continue
        if air.state(a) is not None:
            _process_flying(side, gd, ctx, a, spec)
            if a.flags.get("sold") and a.id in side.towers:
                remove_tower(side, ctx, a.id)  # [air-sold] its parent was removed this tick: after this run
            continue
        if tick_lifetime(side, ctx, a):
            remove_tower(side, ctx, a.id)
            continue
        if a.enabled:
            recombine_if_dirty(side, gd, ctx, a)
            draw_weapon_sprites(side, gd, ctx, a, spec.weapons)
            for ws in a.weapons:
                if ws is None or ws.slot >= len(spec.weapons):
                    continue
                w = spec.weapons[ws.slot]
                if w is not None:
                    process_weapon(side, gd, ctx, a, ws, w)
        update_motion(side, gd, ctx, a)
        if a.flags.get("sold") and a.id in side.towers:
            remove_tower(side, ctx, a.id)  # [air-sold] its parent was removed this tick: after this run


def _create(tctx: "TaskContext", type_name: str, x: float, y: float, kind: str, *,
            own_definition: bool = False) -> "TowerState":
    from bloonsim.engine.towers import create_tower

    parent = tctx.tower
    assert parent is not None
    import inspect

    kw = {}
    if own_definition and "own_definition" in inspect.signature(create_tower).parameters:
        kw["own_definition"] = True  # (test doubles of create_tower may predate the keyword)
    t = create_tower(tctx.side, tctx.gd, tctx.ctx, type_name, x, y, owner=parent.owner, price_paid=0.0, kind=kind,
                     parent_id=parent.id, **kw)
    if t.id not in parent.children:
        parent.children.append(t.id)
    t.rng_state = parent.rng_state  # the tower RNG is copied to sub-objects (ES §7.1)
    return t


def launch_aircraft(task: "TaskSpec", tctx: "TaskContext") -> "TowerState | None":
    """``CLaunchAircraftTask``: create the aircraft (``Aircraft`` type, its own .tower; the data names it with the
    ``.tower`` extension). [RE-AIR] With ``aircraft_motion = "binary"`` (CONFIRMED): ``engine.aircraft.launch``
    (MaxAircraft against every aircraft of the user tower, the RNG draws, path / curve set-up). "stay" keeps the
    old approximation below (at the parent, same-type count, no draws)."""
    p = task.params
    parent = tctx.tower
    ctx = tctx.ctx
    if parent is None or not p.get("Aircraft"):
        ctx.report_unimplemented("LaunchAircraft")
        return None
    if ctx.unknowns.aircraft_motion == "binary":
        from bloonsim.engine import aircraft as air

        return air.launch(task, tctx)
    type_name = tower_ref_name(p["Aircraft"])
    alive = [c for c in parent.children if (t := tctx.side.towers.get(c)) is not None and t.type_name == type_name]
    max_n = int(p.get("MaxAircraft", 1))
    if max_n >= 0 and len(alive) >= max_n:
        return None
    a = _create(tctx, type_name, parent.x, parent.y, "aircraft", own_definition=True)
    td = tctx.gd.towers.get(type_name)
    if td is not None and td.duration is not None and a.lifetime_left is None:
        a.lifetime_left = f32(float(td.duration))
    ctx.report_unknown("aircraft_motion", "stay: aircraft launch RNG/path not modelled")
    return a


def spawn_aircraft(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState") -> list["TowerState"]:
    """WS3 hook for a placed tower with an ``AircraftList`` (Monkey Ace, Heli Pilot): one aircraft per entry, at the
    tower, defined by the parent's resolved aircraft body (``ResolvedTower.aircraft``, IsAircraftUpgrade ops; only
    ``AircraftList[0]`` is modelled by WS1). [RE-AIR] Flight state: ``engine.aircraft.init_list_aircraft``
    (CTowerFactory::AddAircraft @0x1000a00ac, CBaseTower::SetupAircraft @0x1002b415e)."""
    from bloonsim.engine import aircraft as air
    from bloonsim.engine.towers import create_tower, tower_field

    names = [tower_ref_name(n) for n in (tower_field(gd, tower, "AircraftList", ()) or ())]
    out = []
    for i, name in enumerate(names):
        if i > 0 or name not in gd.towers:
            ctx.report_unimplemented(f"AircraftList:{name}")
            continue
        a = create_tower(side, gd, ctx, name, tower.x, tower.y, owner=tower.owner, price_paid=0.0, kind="aircraft",
                         parent_id=tower.id)
        if ctx.unknowns.aircraft_motion == "binary":
            air.init_list_aircraft(side, gd, ctx, tower, a)
        out.append(a)
    if out and ctx.unknowns.aircraft_motion != "binary":
        ctx.report_unknown("aircraft_motion", str(ctx.unknowns.aircraft_motion))
    return out


def create_subtower(task: "TaskSpec", tctx: "TaskContext") -> "TowerState | None":
    """``CreateTower`` (sentries): a temporary sub-tower at the task point, with ``TowerLifetime`` (round time) and,
    with ``UseParentTowerUpgradeLevel``, the parent's purchase sequence (research/towers/monkey_engineer.md). The
    child ``Tasks`` run on the new tower."""
    from bloonsim.engine.tasks import TaskContext, run_tasks

    p = task.params
    parent = tctx.tower
    if parent is None or not p.get("TowerType"):
        tctx.ctx.report_unimplemented("CreateTower")
        return None
    has_parent = bool(p.get("HasParentTower", False))
    if has_parent and (parent.id not in tctx.side.towers or parent.flags.get("sold")):
        # CCreateTowerTask::FireAt @0x1003b8980: HasParentTower (+0x200) and the user tower's remove flag +0x184 set
        # (sold, also after its removal: the object lives on while referenced) -> Terminate, no tower, no sub-tasks
        return None
    x, y = tctx.target_point if tctx.target_point is not None else tctx.origin
    d = tctx.extra.get("dir") if tctx.extra else None
    if d is not None:
        # [tv2-engineer] CONFIRMED CCreateTowerTask::FireAt @0x1003b8a63: the tower goes to FireAt position +
        # direction (from a sentry's spawn Effect: (-4.4e-8, -1), engine.tasks.core.effect_with_tasks)
        x, y = f32(f32(x) + f32(d[0])), f32(f32(y) + f32(d[1]))
    t = _create(tctx, str(p["TowerType"]), f32(x), f32(y), "subtower")
    if not has_parent:
        # FireAt calls SetParentTower only with HasParentTower: without it (Shadow Double) +0x320 stays null and no
        # CTowerRemovedEvent subscription ties the tower to its user tower (it outlives a sale of it)
        if t.id in parent.children:
            parent.children.remove(t.id)
        t.parent_id = None
    # [tv2-engineer] CONFIRMED: the factory-built tower keeps the constructor RNG +0x330 = 1 (FireAt seeds nothing;
    # real trace: every sentry records rng 1); SetParentTower @0x1002b2070 only sets +0x320 and subscribes to
    # CTowerRemovedEvent, so the sentry is not in the parent's +0x128 list (no RNG copy, no reseed slot)
    t.rng_state = 1
    # [tv2-engineer] CONFIRMED: CCreateTowerTask::FireAt hands the tower to the manager's pending list (vfunc +0x48,
    # +0xa8 = 1); CTowerManager::Process @0x10016de4c adds pending towers after its processing loop
    # (0x10016e000-0x10016e05c) and then draw-sorts the vector, so the sentry is first processed next tick
    t.flags["pending_add"] = True
    if p.get("UseParentTowerUpgradeLevel"):
        # 0x1003b8b46-0x1003b8bf0: UpgradeTower(path 0) parent-ul0 times, then UpgradeTower(path 1) parent-ul1 times
        t.upgrade_seq = (0,) * parent.p1 + (1,) * parent.p2
        t.modifiers_dirty = True
    if p.get("TowerLifetime") is not None:
        t.round_lifetime_left = f32(float(p["TowerLifetime"]))
    if task.children:
        sub = TaskContext(side=tctx.side, gd=tctx.gd, ctx=tctx.ctx, owner_player=tctx.owner_player, tower=t,
                          weapon_slot=None, origin=(t.x, t.y), target_point=(t.x, t.y), extra=dict(tctx.extra))
        run_tasks(task.children, sub)
    return t


def tower_command(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, tower_id: int, command: str,
                  args: tuple[Any, ...] = (), target_tower_id: int | None = None) -> "RejectReason | None":
    """``TowerCommand`` actions (None = accepted). [RE-AIR] Aircraft commands on a placed tower act on its first
    aircraft (+0x128[0], as ``CTowerUpgradeScreen_Phone::ChangeFlightMode`` @0x10066b396 does) or on an aircraft id:
    ``flight_mode <FollowPlayer|LockInPlace|Patrol|Pursuit|...>``, ``move_target x y``, ``patrol ax ay bx by``,
    ``flight_path delta`` (``engine.aircraft.command``), [redeploy] ``redeploy x y`` with ``target_tower_id`` the
    tower to carry (``engine.aircraft.redeploy``). Anything else is UNSUPPORTED."""
    from bloonsim.engine import aircraft as air
    from bloonsim.match.actions import RejectReason

    side = ms.sides[player]
    t = side.towers.get(tower_id)
    if t is None:
        return RejectReason.NO_SUCH_TOWER
    if t.owner != player:
        return RejectReason.NOT_OWNER
    if command == "switch_hand":
        # [hand] CBaseTower::SwitchHand @0x1002b452c (the upgrade screen's button; replay event 65 carries the new hand
        # u8): CBaseTower+0x33e, 0 = right (default), 1 = left. Read at fire by MotionCurve (mirrored curves, negated
        # AngleOffset) and by RotateAroundTower (InitialAngle + 360, turning the other way): engine.projectiles.
        # Only towers with CanSwitchHand (the Boomerang Thrower) show the button; the flag is accepted on any tower here
        # (fs_actions.cpp do_command does the same) and changes only those two movements.
        hand = int(args[0]) if args else (0 if t.flags.get("hand") else 1)
        if (1 if hand else 0) != (1 if t.flags.get("hand") else 0):
            # [hand-launch] the switch mirrors the tower's stored FirePosition (x -> -x) until the next SetSprite (an
            # upgrade restores the sprite's own, engine.towers.apply_upgrade): trace 20261027_231523_interchange slot 0,
            # Boomerang 1456: launch (5, -16) -> (-5, -16) at the switch (16451), (5, -16) again after its 2/3 (16516).
            # [hand-launch2] a switch sets the mirror by the new hand (left mirrored, right not), not a toggle: a
            # switch back to the right hand after an upgrade keeps (5, -16). DUEFLSX seat 0 (left 7241, upgrades
            # 10823 / 10832, right 10843): round 11 clear +140 toggled, -3 set; DUDOSKS seat 0 (left 972, upgrades,
            # right 4808): round 4 -56 toggled, -23 set
            t.flags["launch_mirror"] = 1 if hand else 0
        t.flags["hand"] = 1 if hand else 0
        return None
    plane = t if t.kind == "aircraft" else next(
        (c for cid in t.children if (c := side.towers.get(cid)) is not None and c.kind == "aircraft"), None)
    st = air.state(plane) if plane is not None else None
    if command == "redeploy" and st is not None:
        try:
            x, y = float(args[0]), float(args[1])
        except (IndexError, TypeError, ValueError):
            return RejectReason.INVALID_ARGUMENT
        from bloonsim.engine.tasks import powers_sabotage as _sab

        # the ability button: Deactivated Abilities (CAbilityButton::Process @0x10033c2b8) / abilities_blocked
        blocked = (_sab.ui_feature_disabled(ms, player, _sab.FEATURE_ABILITIES)
                   or bool(ms.players[player].stats.get("abilities_blocked")))
        why = air.redeploy(side, gd, plane, st, target_tower_id, x, y, blocked)
        return None if why is None else {
            "no_ability": RejectReason.NO_ABILITY, "blocked": RejectReason.ABILITIES_BLOCKED,
            "not_ready": RejectReason.ABILITY_NOT_READY}.get(why, RejectReason.INVALID_ARGUMENT)
    if st is None or command not in ("flight_mode", "move_target", "patrol", "flight_path"):
        ctx.report_unimplemented(f"TowerCommand:{command}")
        return RejectReason.UNSUPPORTED
    err = air.command(side, gd, ctx, plane, st, command, tuple(args))
    if err is None:
        return None
    return RejectReason.INVALID_ARGUMENT
