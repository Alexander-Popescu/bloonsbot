"""Activated tower abilities (weapons with ``ManuallyFired: true``).  [WS4]

The weapon's ``CooldownTime`` is the ability cooldown. With ``StartsOnCooldown``, the first use waits one full
cooldown. ``AbilityCooldown`` modifiers (Energy Beacon x0.7) apply. Deactivated Abilities (sabotage) blocks use.
Readiness is visible to the owner only (VisibilityConfig).

Engine rules used here (ES §6.1, CONFIRMED): a ManuallyFired weapon goes to IDLE when its cooldown ends and waits
for the player; its cooldown uses only ``Mod.AbilityCooldown(CooldownTime)`` (so Tower Boost does not speed it
up); between rounds its timer does not advance (WS3's state machine). Using an ability fires the weapon's tasks
and puts the weapon into COOLDOWN with ``timer = 0`` (``CWeapon::EnterCooldown``; network event 29).
Deactivated Abilities: ``PlayerState.stats["abilities_blocked"]`` truthy blocks use (sabotage powers are not part
of Boosts Only).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import WeaponSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.towers import TowerState
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.state import MatchState


def _ability_slots_of(weapons: tuple["WeaponSpec | None", ...]) -> tuple[int, ...]:
    return tuple(i for i, w in enumerate(weapons) if w is not None and bool(w.params.get("ManuallyFired", False)))


def ability_slots(gd: "GameData", tower_type: str, p1: int, p2: int) -> tuple[int, ...]:
    """Weapon slots that are abilities for this combo (resolved with the purchase order p1 tiers, then p2 tiers)."""
    spec = gd.resolved(tower_type, (0,) * p1 + (1,) * p2)
    return _ability_slots_of(spec.weapons)


def tower_ability_slots(gd: "GameData", tower: "TowerState") -> tuple[int, ...]:
    """Ability slots of a placed tower (its actual purchase sequence; an aircraft: its parent's ``.aircraft`` spec)."""
    from bloonsim.engine.towers import spec

    return _ability_slots_of(spec(gd, tower).weapons)


def _redeploy(w: "WeaponSpec") -> bool:
    return any(t.type == "RedeployTower" for t in w.tasks)


def aircraft_ability_slots(gd: "GameData", aircraft: "TowerState") -> tuple[int, ...]:
    """[sim-chinook-ability] The ManuallyFired slots of an aircraft that ``UseAbility`` on its parent reaches
    (docs/simulator/CHINOOK_ABILITY_2026-10-23.md). A weapon with a ``RedeployTower`` root (the Chinook's Redeploy) is
    left out: the mirror's ``CNetworkGameController::HandleEvent<25>`` @0x10021d51e skips weapon types 0xcd / 0xd6,
    the Redeploy and the Overclock, which travel as their own messages 29 / 30 (``TowerCommand``)."""
    from bloonsim.engine.towers import spec

    ws = spec(gd, aircraft).weapons
    return tuple(i for i, w in enumerate(ws)
                 if w is not None and bool(w.params.get("ManuallyFired", False)) and not _redeploy(w))


def aircraft_user(side, gd: "GameData", tower: "TowerState",  # noqa: ANN001
                  slot: int | None) -> "tuple[TowerState, int] | None":
    """[sim-chinook-ability] The aircraft whose ability ``UseAbility(tower, slot)`` fires when the tower's own spec has
    none: the tower's live aircraft in ``children`` order that list ``slot`` (None: each aircraft's first) among
    :func:`aircraft_ability_slots`; the first whose slot is ready, else the first such aircraft (then not ready).
    ``CAbilityButton::FireNextWeapon`` @0x10033c15e fires the first IDLE weapon of its button and sends event 25 with
    the weapon's user tower (the aircraft), the slot index in it and the aircraft flag (user tower +0x100)."""
    first = None
    for cid in tower.children:
        c = side.towers.get(cid)
        if c is None or c.kind != "aircraft":
            continue
        aslots = aircraft_ability_slots(gd, c)
        if not aslots:
            continue
        s = aslots[0] if slot is None else slot
        if s not in aslots:
            continue
        if c.enabled and ability_ready(c, s):
            return c, s
        if first is None:
            first = (c, s)
    return first


def usable_ability_slots(side, gd: "GameData", tower: "TowerState") -> tuple[int, ...]:  # noqa: ANN001
    """The slots ``UseAbility(tower.id, slot)`` accepts on a placed tower: its own ability slots, else (the aircraft
    route) the abilities of its live aircraft (union, in order)."""
    own = tower_ability_slots(gd, tower)
    if own or tower.kind != "tower":
        return own
    out: list[int] = []
    for cid in tower.children:
        c = side.towers.get(cid)
        if c is not None and c.kind == "aircraft":
            out.extend(s for s in aircraft_ability_slots(gd, c) if s not in out)
    return tuple(out)


def ability_cooldown(gd: "GameData", tower: "TowerState", slot: int) -> float:
    """``Mod.AbilityCooldown(CooldownTime)`` of an ability slot (float32); the weapon's runtime CooldownTime
    (``WeaponState.cooldown_override``: Misdirection's CooldownTimes) when it has one."""
    from bloonsim.engine.modifiers import effective_value
    from bloonsim.engine.towers import spec
    from bloonsim.f32 import f32

    w = spec(gd, tower).weapons[slot]
    assert w is not None
    ws = tower.weapons[slot] if slot < len(tower.weapons) else None
    if ws is not None and ws.cooldown_override is not None:
        return effective_value(tower, "AbilityCooldown", ws.cooldown_override)
    return effective_value(tower, "AbilityCooldown", f32(float(w.params.get("CooldownTime", 0.0))))


def ability_ready(tower: "TowerState", slot: int) -> bool:
    """A ManuallyFired weapon is usable while it waits in IDLE (ES §6.1) and its slot is enabled
    (``CManualWeaponManager::HasWeaponAbilityAvailable`` 0x10035820b: CModifierStack::CalculateWeaponSlotEnabled)."""
    from bloonsim.engine.modifiers import slot_enabled
    from bloonsim.engine.towers import WeaponPhase

    ws = tower.weapons[slot] if 0 <= slot < len(tower.weapons) else None
    return ws is not None and ws.phase == WeaponPhase.IDLE and slot_enabled(tower, slot)


def _tower_targeted(w: "WeaponSpec") -> bool:
    return any(t.type == "OverclockTask" for t in w.tasks)


def overclock_target_ok(side, caster: "TowerState", t: "TowerState | None") -> bool:  # noqa: ANN001
    """[WS9] ``CTowerTargetScreen::GetValidTowers`` @0x1004a193c: any own non-aircraft tower, at any distance from the
    Engineer, the Engineer itself included (the tap picks the nearest such tower within 65 px)."""
    return t is not None and t.owner == caster.owner and t.kind in ("tower", "subtower")


def use_ability(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, tower_id: int,
                slot: int | None, *, target_tower_id: int | None = None,
                begin: bool = False) -> "RejectReason | None":
    """Fire an ability now; returns None on success or the rejection reason. ``begin=True`` (the UseAbility action
    path) is the game's button instead: the weapon only begins firing (WINDUP, timer 0) and the TOWERS phase of the
    same tick fires it, so an aircraft it launches (Phoenix) is processed in that tick's AIRCRAFT phase.

    [WS9] A tower-targeted ability (OverclockTask) needs ``target_tower_id``: an invalid or missing target is a
    cancelled screen, so nothing fires and no cooldown is spent (ES §6.1c)."""
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.engine.weapons import fire
    from bloonsim.match.actions import RejectReason

    side = ms.sides[player]
    tower = side.towers.get(tower_id)
    if tower is None:
        return RejectReason.NO_SUCH_TOWER
    if tower.owner != player:
        return RejectReason.NOT_OWNER
    from bloonsim.engine.towers import spec as _spec

    spec = _spec(gd, tower)
    slots = _ability_slots_of(spec.weapons)
    if not slots and tower.kind == "tower":
        # [sim-chinook-ability] the aircraft route: the ability lives on the tower's aircraft (Heli x/4 Vital Supplies
        # slot 8, Ace Ground Zero); the aircraft is the user tower from here on
        user = aircraft_user(side, gd, tower, slot)
        if user is None:
            return RejectReason.NO_ABILITY
        tower, slot = user
        spec = _spec(gd, tower)
        slots = (slot,)
    if not slots:
        return RejectReason.NO_ABILITY
    if slot is None:
        slot = slots[0]
    if slot not in slots:
        return RejectReason.NO_ABILITY
    if ms.players[player].stats.get("abilities_blocked"):
        return RejectReason.ABILITIES_BLOCKED
    if not tower.enabled or not ability_ready(tower, slot):
        return RejectReason.ABILITY_NOT_READY
    ws = tower.weapons[slot]
    w = spec.weapons[slot]
    assert ws is not None and w is not None
    if begin:
        # [tv2-apprentice] the ability button (CAbilityButton::FireNextWeapon @0x10033c19f) only calls the IDLE
        # weapon's BeginFiring(null) (@0x10036d284: WINDUP, timer 0); CWeapon::Process fires it in the TOWERS phase
        # (wind-up branch @0x10036d0ca: timer += dt >= FireDelay -> Fire, EnterCooldown timer 0).
        from bloonsim.engine.weapons import begin_firing

        sandbox = bool(getattr(getattr(ms, "config", None), "sandbox", False))
        if _tower_targeted(w) and target_tower_id is None:
            # [seg-a] the button tap of a tower-targeted ability: the weapon fires like any ability (shot counted,
            # EnterCooldown), but COverclockTowerTask::FireAt @0x10038caf4 only opens the TowerTargetScreen (task
            # +0x1d8 == 0 @0x10038cb7b: no tasks). Trace btdb_20261017_030424 tower 651 slot 4: tap at 30351 (cooldown,
            # shots 1), IDLE again at 30352 (weapons._process_weapon), pick at the end of 30417.
            if not begin_firing(side, tower, ws, w, sandbox=sandbox):
                return RejectReason.ABILITY_NOT_READY
            ws.private["target_screen"] = "tap"
            return None
        if _tower_targeted(w) and ws.private.get("target_screen") == "open":
            # [seg-a] the pick on the open screen: CTowerTargetScreen::Input @0x1004a1c40 marks the task picked
            # (+0x1d8 = 1 @0x1004a1d83) and calls CWeapon::EnterCooldown @0x1004a1dc0 (no Fire: the shot count stays);
            # COverclockTowerTask::Process @0x10038cc7a fires the modifiers at the picked tower (applied in the
            # action's tick here, UnknownsConfig.overclock_apply_tick; the trace shows them in the next frame).
            tgt = side.towers.get(target_tower_id)
            if not overclock_target_ok(side, tower, tgt):
                return RejectReason.INVALID_ARGUMENT
            del ws.private["target_screen"]
            tower.flags["ability_target"] = int(target_tower_id)
            try:
                fire(side, gd, ctx, tower, ws, w, count_shot=False)
            finally:
                tower.flags.pop("ability_target", None)
            ws.phase = WeaponPhase.COOLDOWN
            ws.timer = 0.0
            return None
        if _tower_targeted(w):
            tgt = side.towers.get(target_tower_id) if target_tower_id is not None else None
            if not overclock_target_ok(side, tower, tgt):
                return RejectReason.INVALID_ARGUMENT
        if not begin_firing(side, tower, ws, w, sandbox=sandbox):
            return RejectReason.ABILITY_NOT_READY
        if _tower_targeted(w):
            tower.flags["ability_target"] = int(target_tower_id)  # type: ignore[arg-type]  # read by the Fire
        return None
    if _tower_targeted(w):
        tgt = side.towers.get(target_tower_id) if target_tower_id is not None else None
        if not overclock_target_ok(side, tower, tgt):
            return RejectReason.INVALID_ARGUMENT
        tower.flags["ability_target"] = int(target_tower_id)  # type: ignore[arg-type]
        try:
            fire(side, gd, ctx, tower, ws, w)
        finally:
            tower.flags.pop("ability_target", None)
        ws.phase = WeaponPhase.COOLDOWN
        ws.timer = 0.0
        return None
    fire(side, gd, ctx, tower, ws, w)
    ws.phase = WeaponPhase.COOLDOWN  # CWeapon::EnterCooldown
    ws.timer = 0.0
    return None  # WS5's action dispatcher emits ABILITY_USED


def ability_status(ms: "MatchState", gd: "GameData", tower: "TowerState") -> list[tuple[int, float]]:
    """``(slot, seconds_left)`` per ability slot of a placed tower, for ``TowerView.ability_ready`` (WS5).
    IDLE (waiting for the player) -> 0.0; COOLDOWN -> ``max(0, Mod.AbilityCooldown(CooldownTime) - timer)``; a slot
    in wind-up reports 0.0. Between rounds the timer is frozen (ES §6.1), so the value does not decrease then."""
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.f32 import f32

    if tower.kind != "tower":
        return []
    users: list[tuple["TowerState", int]] = [(tower, s) for s in tower_ability_slots(gd, tower)]
    if not users:
        # [sim-chinook-ability] the aircraft route: the abilities UseAbility(tower) reaches on its aircraft (the first
        # aircraft in children order listing a slot reports it)
        side = ms.sides[tower.owner]
        for cid in tower.children:
            c = side.towers.get(cid)
            if c is not None and c.kind == "aircraft":
                users += [(c, s) for s in aircraft_ability_slots(gd, c) if all(s != u[1] for u in users)]
    out = []
    for user, slot in users:
        ws = user.weapons[slot] if slot < len(user.weapons) else None
        if ws is None:
            continue
        left = 0.0
        if ws.phase == WeaponPhase.COOLDOWN:
            left = max(0.0, f32(ability_cooldown(gd, user, slot) - ws.timer))
        out.append((slot, float(left)))
    return out
