"""Power trackers, activation, and the PROFILE phase (ES §9, CONFIRMED unless noted).  [WS4]

* Loadout: ``RulesInfo.forced_powers`` when set (Boosts Only: TowerPower_Boost, BloonPower_Boost,
  TrackPower_RedHotSpikes), minus ``banned_powers``, at most ``maximum_powers``.
* Trackers (``CGameProfile::StartGame``): one per power. ``max_uses = Count`` (3 each). Initial ``elapsed =
  MaxCooldown * POWER_INITIAL_ELAPSED_FRACTION`` (0.5) when HasInitialCooldown, else MaxCooldown.
  * Cooldown = ``max(MaxCooldown - sum(reducer towers), MinCooldown)``, i.e. **30 s** for both boosts.
  * ``PowerCooldownMultiplier`` is never read.
  * ``Update(dt)``: ``if elapsed < cooldown: elapsed += dt`` (float32), every tick from match start (InitialRoundDelay
    included). The first boost is therefore ready at tick 901 with float32 accumulation. [RE-ECO] CONFIRMED
    arithmetic: CGameProfile::Process @0x10024aa5e calls PowerUseTracker::Update for every tracker each tick
    (0x10024aa8e); Update @0x100246a4a adds dt only while ``elapsed < duration`` (jae 0x100246a7b) through
    ``CCryptVar<float>::operator+=`` (addss, 0x100246ae6); IsReady @0x100246a9e is ``elapsed >= duration`` (setae
    0x100246ac5). 15.0f + 900 float32 additions of 0.016666668f = 29.99977 < 30, so 901 updates are needed.
  * Red Hot Spikes (MaxCooldown 0) is ready at once.
* Use (``CPowerButton::UsePower``): energy (0), ``CPowerPlayedEvent``, ``tracker.Use`` (uses += 1, elapsed = 0),
  ``global_power_lock = PowerGlobalCooldown`` (0 in Boosts Only). Refused while the lock > 0, the tracker is not
  ready, or uses >= Count.
* Dispatch:
  * Tower Boost: modifier on the caster's towers (live "tower_modifier" task on the caster's field).
  * Bloon Boost: posts a ``bloon_boost`` message; on arrival a ``SpawnModifierInstance`` is added to the
    **opponent's field**.
  * Red Hot Spikes: a placed power tower (``PlacementMode: Tower``, on-path mask rule) that fires its tasks
    and is destroyed.
* PROFILE phase (``CGameProfile::Process``): ``Update(dt)`` for every tracker, ``game_time += dt`` (float64), and
  ``global_power_lock`` countdown (profile+0x240/+0x248; its other uses are UNKNOWN, ES UNKNOWN 10).

WS4 notes:
* Rejection order: not in loadout -> ``NOT_IN_LOADOUT``; uses >= Count -> ``POWER_NO_USES``; global lock > 0 ->
  ``POWER_LOCKED``; tracker not ready -> ``POWER_NOT_READY``; bad placement -> ``POWER_INVALID_TARGET``.
* Cross-field effects travel as ``NetMessage``\\s: kind ``bloon_boost`` (category Bloon) and ``power_effect`` (any
  other power with ``TargetingSide: Opponent``), payload ``{power, source, caster, target[, x, y]}``. This module
  registers :func:`on_message` for both kinds with WS5's ``match.network.register_handler(..., replace=True)``.
* WS5's action dispatcher checks the loadout before calling :func:`activate_power`; the check is repeated here.
* Cooldown reducers (COBRA ``BoostReducer``) are read from ``TowerState.flags["boost_reducer"]`` =
  ``{category: seconds}`` (none exist in Boosts Only; the BoostReducer task itself reports UNIMPLEMENTED).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from bloonsim.constants import POWER_CATEGORY_BLOON, POWER_CATEGORY_TOWER, POWER_INITIAL_ELAPSED_FRACTION
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.powers import PowerDef
    from bloonsim.data.towers import WeaponSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.actions import ActionResult, ActivatePower, RejectReason
    from bloonsim.match.config import Loadout
    from bloonsim.match.state import MatchState, NetMessage, PowerTrackerState

#: NetMessage kinds handled by :func:`on_message`.  [WS4]
POWER_MESSAGE_KINDS: tuple[str, ...] = ("bloon_boost", "power_effect")


def effective_powers(gd: "GameData", loadout: "Loadout", sandbox: bool = False) -> tuple[str, ...]:
    """Power TypeNames the player actually has (forced powers override the loadout). [s-powers] ``sandbox``: no
    MaximumPowers cap (the Sandbox profile holds every track power: 13 trackers in the session S trace), and a
    loadout that names powers keeps them: ForcedPowers is a LobbyRules key, and a Sandbox trace with no recorded
    ruleset composes the Boosts Only fallback (``DEFAULT_RULESET``), whose forced three are not the profile's
    trackers. [sim-bucc-fix] An empty Sandbox loadout still gets the forced powers."""
    rules = gd.rules
    forced = bool(rules.forced_powers) and not (sandbox and loadout.powers)
    chosen = tuple(rules.forced_powers) if forced else tuple(loadout.powers)
    banned = set(rules.banned_powers)
    out = [p for p in chosen if p not in banned]
    if rules.maximum_powers and rules.maximum_powers > 0 and not sandbox:
        out = out[: rules.maximum_powers]
    return tuple(out)


def init_trackers(gd: "GameData", powers: tuple[str, ...]) -> list["PowerTrackerState"]:
    """One tracker per power (module doc). Not modelled, like the Sandbox HUD's cash top-up ([s-powers], session S
    trace, ``trace.diff`` ignores ``powers`` in Sandbox): the Sandbox profile's trackers start at their full
    cooldown (frame 1 ``elapsed`` = MaxCooldown for all 13 track powers, no initial half charge) and never count a
    use (nine activations, every ``uses`` still 0; a use only resets ``elapsed``)."""
    from bloonsim.match.state import PowerTrackerState

    out = []
    for name in powers:
        pd = gd.powers[name]
        max_cd = f32(float(pd.max_cooldown))
        elapsed = f32(max_cd * POWER_INITIAL_ELAPSED_FRACTION) if pd.has_initial_cooldown else max_cd
        out.append(PowerTrackerState(power=name, max_uses=int(pd.count), uses=0, elapsed=elapsed))
    return out


def _reducers(ms: "MatchState", player: int, category: str) -> float:
    total = 0.0
    for t in ms.sides[player].towers.values():
        red = t.flags.get("boost_reducer")
        if red:
            total += float(red.get(category, 0.0))
    return total


def cooldown_of(ms: "MatchState", gd: "GameData", player: int, power: str) -> float:
    """``PowerUseTracker::GetCooldownDuration`` = ``max(CDMax - sum(reducers), CDMin)`` (float32)."""
    pd = gd.powers[power]
    max_cd = float(pd.max_cooldown)
    min_cd = float(getattr(pd, "min_cooldown", 0.0))
    red = _reducers(ms, player, getattr(pd, "category", "")) if ms is not None else 0.0
    return f32(max(max_cd - red, min_cd))


def tracker(ms: "MatchState", player: int, power: str) -> "PowerTrackerState | None":
    for t in ms.players[player].powers:
        if t.power == power:
            return t
    return None


def is_ready(ms: "MatchState", gd: "GameData", player: int, power: str) -> bool:
    """``IsReady`` (elapsed >= cooldown) and uses left and no global lock (what ``ButtonPressed`` checks)."""
    t = tracker(ms, player, power)
    if t is None or t.uses >= t.max_uses:
        return False
    if ms.players[player].global_power_lock > 0.0:
        return False
    return t.elapsed >= cooldown_of(ms, gd, player, power)


def _result(ctx: "StepContext", player: int, seq: int, action: "ActivatePower", accepted: bool,
            reason: "RejectReason | None" = None, **info: Any) -> "ActionResult":
    from bloonsim.match.actions import ActionResult

    return ActionResult(tick=ctx.tick, player=player, seq=seq, action=action, accepted=accepted, reason=reason,
                        info=dict(info))


def power_weapon(gd: "GameData", pd: "PowerDef") -> "WeaponSpec | None":
    """The agent weapon of a power: ``WeaponDefinitions/<TowerType>/<Weapon>``, or the power tower's first default
    weapon when the .power has no ``Weapon`` (track powers)."""
    folder = pd.tower_type or pd.type_name
    file = pd.weapon
    if not file:
        td = gd.towers.get(folder)
        if td is None or not td.default_weapons:
            return None
        file = td.default_weapons[0]
    return gd.weapons.get((folder, file))


def track_power_mask_ok(gd: "GameData", map_name: str, map_side: str, power: str, x: float, y: float, *,
                        unknowns: Any = None) -> bool:
    """The placement test of :func:`_track_power_placement_ok` without the overlap test, by power name
    (``engine.placement.track_power_mask_ok``; ``unknowns`` None = the default ``UnknownsConfig``)."""
    from bloonsim.engine.placement import track_power_mask_ok as ok_at

    pd = gd.powers.get(power)
    if pd is None:
        return False
    if unknowns is None:
        from bloonsim.unknowns import UnknownsConfig

        unknowns = UnknownsConfig()
    return ok_at(gd, map_name, map_side, pd.tower_type or pd.type_name, x, y,
                 use_radius=unknowns.track_power_uses_placement_radius, route_eps=unknowns.track_power_route_eps)


def _track_power_placement_ok(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, pd: "PowerDef",
                              x: float, y: float) -> bool:
    """Placement rule for ``PlacementMode: Tower`` powers (research/maps/placement.md §3): ``HitTest(PATH)`` over
    the PlacementRadius circle (``UnknownsConfig.track_power_uses_placement_radius``) or the single pixel, or a point
    on the side's path polyline (``UnknownsConfig.track_power_route_eps``; ``engine.placement.track_power_mask_ok``),
    then the overlap test (``UnknownsConfig.track_power_checks_overlap``)."""
    from bloonsim.engine.placement import overlap_check, track_power_mask_ok as ok_at

    side = ms.sides[player]
    td = gd.towers.get(pd.tower_type or pd.type_name)
    if td is None:
        return False
    ok = ok_at(gd, side.map_name, side.map_side, td.type_name, x, y,
               use_radius=ctx.unknowns.track_power_uses_placement_radius,
               route_eps=ctx.unknowns.track_power_route_eps, mods=tuple(side.mask_mods))
    if ok and ctx.unknowns.track_power_checks_overlap:
        ok = overlap_check(side, gd, td.type_name, x, y).ok
    return ok


def _power_tower_seed(ctx: "StepContext", pd: "PowerDef | None" = None) -> int:
    """RNG state of the transient power tower (``CPowerFactory::FirePowerTasks`` @0x10012b5aa, ES §9.4).

    [RE-ECO] CONFIRMED: the local placement passes seed 0 (``UnknownsConfig.track_power_seed``, 0x1004664a5).
    * ``PlacementMode`` InstantUse/Tower (Red Hot Spikes, tower type 1<<37): the tower comes from
      ``CTowerFactory::Instantiate`` (state 1, CBaseTower ctor @0x1002b12a3); seed 0 -> one MINSTD step (48271,
      0x10012b7a6-0x10012b7d5); a non-zero seed leaves state 1.
    * TargetTower / tower type ``Power``: ``CreatePowerTowerInstance`` @0x10012b470: seed 0 -> one MINSTD step from
      1; any seed is then normalised (mod 2^31-1, 0 -> 1, 0x10012b4e0-0x10012b508)."""
    from bloonsim.rng import minstd_next
    from bloonsim.unknowns import require

    seed = require(ctx.unknowns, "track_power_seed", ctx.unknowns.track_power_seed)
    if seed is None:
        ctx.report_unknown("track_power_seed", "seed 0 path")
        seed = 0
    seed = int(seed) & 0xFFFFFFFF
    if pd is not None and pd.placement_mode in ("InstantUse", "Tower"):
        return minstd_next(1) if seed == 0 else 1
    if seed == 0:
        seed = minstd_next(1)
    return seed % (2**31 - 1) or 1


def _fire_power_tasks(ms: "MatchState", gd: "GameData", ctx: "StepContext", caster: int, field_index: int,
                      pd: "PowerDef", x: float | None = None, y: float | None = None) -> None:
    """``CPowerFactory::FirePowerTasks`` / ``ActivateTowerBoost`` / the Bloon Boost arrival: run the power weapon's
    task tree on ``ms.sides[field_index]``. Placed powers get a transient power tower (``kind="power"``, not
    inserted in ``side.towers``; FireWeaponAndDestroy) that carries the RNG for the spread."""
    from bloonsim.engine.tasks import TaskContext, run_tasks
    from bloonsim.engine.towers import TowerState

    w = power_weapon(gd, pd)
    if w is None:
        ctx.report_unimplemented(f"power:{pd.type_name}:no_weapon")
        return
    side = ms.sides[field_index]
    tower = None
    origin = (0.0, 0.0)
    if x is not None and y is not None:
        origin = (f32(x), f32(y))
        tower = TowerState(id=ctx.new_id(), type_name=pd.tower_type or pd.type_name, x=origin[0], y=origin[1],
                           kind="power", owner=caster, placed_tick=ctx.tick, rng_state=_power_tower_seed(ctx, pd))
        side.stats.setdefault("power_towers", []).append(tower.id)
    tctx = TaskContext(side=side, gd=gd, ctx=ctx, owner_player=caster, tower=tower, weapon_slot=0, origin=origin,
                       target_point=origin if tower is not None else None, extra={"power": pd.type_name})
    if pd.category == "Track":  # [pw-track] FirePowerTasks / CWeapon::Fire context (engine.tasks.powers_track)
        from bloonsim.engine.tasks.powers_track import power_context, run_root_tasks

        # [fix-manual] root projectiles are fired with no bloon (powers_track.root_task_context)
        run_root_tasks(w.tasks, power_context(ms, gd, ctx, pd, w, tctx))
        return
    run_tasks(w.tasks, tctx)


#: [pw-eco] Task types of an Opponent-targeted power whose copy in the caster's mirror of the victim's game acts on
#: the caster's own game (``CGiveCashForLeaksTask``: the mirror copy, +0x2b8 = 0, pays the caster on network event 63;
#: FireAt @0x100103078). The real client fires the whole task tree into its mirror at activation; the sim keeps no
#: mirror, so only these types run there, on the caster's field with ``extra["mirror"] = True``.
MIRROR_TASK_TYPES: frozenset[str] = frozenset({"GiveCashForLeaks"})


def _fire_mirror_tasks(ms: "MatchState", gd: "GameData", ctx: "StepContext", caster: int, pd: "PowerDef") -> None:
    """[pw-eco] The caster-side copy of an Opponent power's :data:`MIRROR_TASK_TYPES` tasks (at activation)."""
    from bloonsim.engine.tasks import TaskContext, run_task

    w = power_weapon(gd, pd)
    if w is None:
        return
    for task in w.tasks:
        if task.type in MIRROR_TASK_TYPES:
            run_task(task, TaskContext(side=ms.sides[caster], gd=gd, ctx=ctx, owner_player=caster, weapon_slot=0,
                                       extra={"power": pd.type_name, "mirror": True}))


def _limited_amount_reached(ms: "MatchState", ctx: "StepContext", player: int) -> bool:
    cap = ctx.unknowns.track_power_limited_amount_cap
    if cap is None:
        return False
    side = ms.sides[player]
    owners = set(side.stats.get("power_towers", []))
    alive = sum(1 for t in side.tasks.values() if t.alive and getattr(t, "owner_tower", None) in owners)
    return alive >= cap


def activate_power(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, action: "ActivatePower",
                   seq: int, *, stage: str = "all") -> "ActionResult":
    """``CPowerButton::ButtonPressed`` + ``UsePower`` + ``FirePower``. ``stage``: ``"all"`` (a normal match);
    ``"use"`` = the button press only (the checks, ``tracker.Use``, the global lock: before the tick, as the HUD
    input is) and ``"fire"`` = the power's tasks only (``FirePowerTasks``), for a replayed local Track power whose
    tasks the game's power tower fires after the field's towers ([s-late], ``trace.diff._TowersThenPowers``): session P frame 9298, the Monkey
    Glue press shows ``global_cd`` = 4.0 - dt (the lock set before CGameProfile::Process's decrement) while the
    blob's tasks first run in 9299. A ``"fire"`` call repeats no check and counts no use."""
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.events import Event, EventKind

    t = tracker(ms, player, action.power)
    if t is None:
        return _result(ctx, player, seq, action, False, RejectReason.NOT_IN_LOADOUT)
    from bloonsim.engine.tasks import powers_sabotage as sab  # [pw-sabotage]

    pd = gd.powers[action.power]
    placed = pd.placement_mode == "Tower"
    x, y = action.x, action.y
    target_tower_id = None
    p = ms.players[player]
    if stage != "fire":
        if sab.ui_feature_disabled(ms, player, sab.FEATURE_POWERS):
            # [pw-sabotage] Power Lock: CPowerButton::Process @0x100464e5b disables every power button while the
            # profile counter +0x364 > 0; ButtonPressed ignores a disabled button (0x100464f8a)
            return _result(ctx, player, seq, action, False, RejectReason.POWER_LOCKED)
        if t.uses >= t.max_uses:
            return _result(ctx, player, seq, action, False, RejectReason.POWER_NO_USES)
        if p.global_power_lock > 0.0:
            return _result(ctx, player, seq, action, False, RejectReason.POWER_LOCKED)
        if t.elapsed < cooldown_of(ms, gd, player, action.power):
            return _result(ctx, player, seq, action, False, RejectReason.POWER_NOT_READY)
    if pd.placement_mode == "TargetTower":
        # [pw-sabotage] Knock Out: the picked tower's position (CPowerButton::HandleEvent(CPickedTowerTargetEvent))
        side_of = ms.opponent(player) if pd.targeting_side == "Opponent" else player
        tt = sab.knock_out_target(ms, side_of, getattr(action, "target_tower_id", None))
        if tt is None:
            return _result(ctx, player, seq, action, False, RejectReason.POWER_INVALID_TARGET)
        x, y, target_tower_id = tt.x, tt.y, tt.id
    if placed:
        if pd.placement_position is not None and (x is None or y is None):
            x, y = pd.placement_position
        if stage != "fire":
            if x is None or y is None or not _track_power_placement_ok(ms, gd, ctx, player, pd, x, y):
                return _result(ctx, player, seq, action, False, RejectReason.POWER_INVALID_TARGET)
            if _limited_amount_reached(ms, ctx, player):
                return _result(ctx, player, seq, action, False, RejectReason.POWER_INVALID_TARGET)
    if stage != "fire":
        # CPowerButton::UsePower: energy, CPowerPlayedEvent, tracker.Use, global lock.
        if float(gd.rules.power_energy_cost) > 0.0:
            ctx.report_unimplemented("PowerEnergyCost")
        t.uses += 1
        t.elapsed = 0.0
        p.global_power_lock = f32(float(gd.rules.power_global_cooldown))
    if stage == "use":
        return _result(ctx, player, seq, action, True, None, power=pd.type_name, uses=t.uses, stage="use")
    opponent = ms.opponent(player)
    if pd.category == POWER_CATEGORY_TOWER:
        from bloonsim.engine.tasks.powers_tower import activate_tower_power

        activate_tower_power(ms, gd, ctx, player, pd)  # [pw-tower] ActivateTowerBoost on the caster's field
        target_side = player
    elif pd.category == POWER_CATEGORY_BLOON and pd.targeting_side != "Self":
        # [pw-bloon] ActivateBloonBoost @0x1004d4eaa fires TargetingSide Self powers (Camo Regrow Efficiency) on the
        # caster's own field (0x1004d51a5): they take the generic branch below, at once, like Tower Boost
        payload = {"power": pd.type_name, "source": pd.type_name, "caster": player, "target": opponent}
        if getattr(ms.config, "spectator", False) or getattr(ms.config, "local_slot", None) is not None:
            # [client] the same on one client: its own cast fires on its mirror of the opponent at once, the
            # opponent's cast arrives as event 33 and fires on the local field in the tracker's frame (session P
            # 17461: Improved Boost by the local player, the next sent Rainbows spawn boosted on the mirror)
            # [spectator] a spectator learns of the boost from one message, handled between frames before the tick
            # whose frame first shows the caster's new use: HandleActivatedBloonBoost @0x1004db6aa ->
            # ActivateBloonBoost @0x1004d4e46 fires the power tasks on the target mirror at once (FirePowerTasks
            # @0x1004d52b3); there is no second hop. Swamp trace: player 0's use at tick 1438, its group loses
            # BloonSpeedBoost at 2158 = 1438 + 720 (one tick later when the window started in tick 1439).
            _apply_power_message(ms, gd, ctx, player, payload)
        else:
            _post(ms, ctx, player, "bloon_boost", payload, latency=_latency_of(action))
        target_side = opponent
    elif pd.category == "Sabotage":  # [pw-sabotage] event 51 -> FirePowerTasks on the victim's own field
        sab.post_activation(ms, ctx, player, pd.type_name, x, y, target_tower_id, latency=_latency_of(action))
        target_side = opponent
    elif pd.targeting_side == "Opponent":
        _post(ms, ctx, player, "power_effect", {"power": pd.type_name, "caster": player, "target": opponent,
                                               "x": x, "y": y}, latency=_latency_of(action))
        _fire_mirror_tasks(ms, gd, ctx, player, pd)  # [pw-eco]
        target_side = opponent
    else:
        if placed and ctx.unknowns.track_power_charges_base_cost:
            _charge_base_cost(ms, gd, ctx, player, pd)
        fx, fy = (x, y) if placed else (None, None)
        if not placed and pd.category == "Track":  # [pw-track] InstantUse power tower (FirePower / FirePowerTasks)
            from bloonsim.engine.tasks.powers_track import instant_use_position

            fx, fy = instant_use_position(ms, gd, player, pd)
        _fire_power_tasks(ms, gd, ctx, player, player, pd, fx, fy)
        target_side = player
    ctx.emit(Event(kind=EventKind.POWER_ACTIVATED, tick=ctx.tick, player=player, side=target_side,
                   data={"power": pd.type_name, "category": pd.category, "uses": t.uses, "x": x, "y": y}))
    return _result(ctx, player, seq, action, True, None, power=pd.type_name, uses=t.uses)


def _charge_base_cost(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, pd: "PowerDef") -> None:
    from bloonsim.match.economy import spend

    td = gd.towers.get(pd.tower_type or pd.type_name)
    if td is not None and td.base_cost:
        spend(ms, ctx, player, float(td.base_cost))


def _post(ms: "MatchState", ctx: "StepContext", sender: int, kind: str, payload: dict[str, Any],
          latency: float | None = None) -> None:
    from bloonsim.match.network import post

    post(ms, ctx, sender, kind, payload, latency=latency)


def _latency_of(action: "ActivatePower") -> float | None:
    """[send-split] A recorded cross-field power's transit (``ActivatePower.transit_ticks``), else None (the network
    latency)."""
    from bloonsim.match.network import transit_latency

    tt = getattr(action, "transit_ticks", None)
    return None if tt is None else transit_latency(int(tt))


def on_message(ms: "MatchState", gd: "GameData", ctx: "StepContext", msg: "NetMessage") -> None:
    """Delivery of a power NetMessage on the receiving field (called by WS5's ``deliver_messages`` for
    ``POWER_MESSAGE_KINDS``). Bloon Boost: the 12 s window starts now, on the receiver's authoritative field."""
    _apply_power_message(ms, gd, ctx, msg.sender, msg.payload)


def _apply_power_message(ms: "MatchState", gd: "GameData", ctx: "StepContext", sender: int,
                         payload: dict[str, Any]) -> None:
    pd = gd.powers[payload["power"]]
    target = int(payload.get("target", ms.opponent(sender)))
    caster = int(payload.get("caster", sender))
    x, y = payload.get("x"), payload.get("y")
    placed = pd.placement_mode == "Tower" and x is not None and y is not None
    if pd.type_name == "BloonPower_MegaBoost":  # [pw-bloon] hard-coded modifier, ActivateBloonBoost @0x1004d4f36
        from bloonsim.engine.tasks.powers_bloon import apply_mega_boost

        apply_mega_boost(ms.sides[target], ctx, caster)
    _fire_power_tasks(ms, gd, ctx, caster, target, pd, x if placed else None, y if placed else None)


def _register_net_handlers() -> None:
    """Replace WS5's default ``bloon_boost`` handler (which only appends the SpawnModifierInstance) with
    :func:`on_message`, which runs the power weapon's ``ApplyBloonSpawnModifier`` task on the receiver's field
    (AddBloonSpawnModifier + ApplyModifierToWaves, ES §9.3), and handle ``power_effect`` the same way. Skipped when
    ``match.network`` has no handler registry (pre-WS5 skeleton)."""
    try:
        from bloonsim.match.network import register_handler
    except ImportError:
        return
    for kind in POWER_MESSAGE_KINDS:
        register_handler(kind, replace=True)(on_message)


_register_net_handlers()


def process_profile(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase PROFILE for player ``ctx.slot``: trackers Update(dt), match clock, global power lock.

    Wave-1 seam default: advances the float64 clock and float32 tracker elapsed values exactly as described, with
    a raw MaxCooldown read from GameData (WS4 replaces it with the reducer-aware cooldown)."""
    assert ctx.slot is not None
    p = ms.players[ctx.slot]
    for t in p.powers:
        cd = cooldown_of(ms, gd, ctx.slot, t.power)
        if t.elapsed < cd:
            t.elapsed = f32(t.elapsed + ctx.dt)
    if p.global_power_lock > 0.0:
        p.global_power_lock = f32(p.global_power_lock - ctx.dt)
    p.game_time += ctx.dt


def on_round_start(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Round-start hook for field ``ctx.slot`` (round-scoped power effects; none in Boosts Only)."""
    return None
