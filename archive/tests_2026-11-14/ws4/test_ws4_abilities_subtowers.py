"""Abilities, aircraft / sub-towers, robustness and WS5 hook-ups.  [WS4]"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import bloonsim.engine.towers as towers_mod
import bloonsim.engine.weapons as weapons_mod
from bloonsim.data.towers import TaskSpec
from bloonsim.engine import abilities, modifiers, subtowers
from bloonsim.engine.tasks import TaskContext, run_task, run_tasks
from bloonsim.engine.towers import TowerState, WeaponPhase, WeaponState
from bloonsim.match.actions import RejectReason
from bloonsim.match.events import EventKind
from bloonsim.unknowns import UnknownBehaviourError, UnknownsConfig
from ws4_helpers import add_tower, ctx_for, make_state

pytestmark = pytest.mark.needs_game_data


def _cta_village(fgd, ms):  # noqa: ANN001
    v = add_tower(ms.sides[0], 1, "MonkeyVillage", 100, 160, seq=(1, 1, 1, 1), slots=3)
    fgd.resolved_table[("MonkeyVillage", (1, 1, 1, 1))] = SimpleNamespace(
        weapons=(fgd.weapon("MonkeyVillage", "MonkeyVillage.weapon"), None,
                 fgd.weapon("MonkeyVillage", "CallToArms.weapon")), aircraft=None)
    return v


def _patch_fire(monkeypatch):  # noqa: ANN001
    def fire(side, gd, ctx, tower, ws, spec):  # noqa: ANN001
        run_tasks(spec.tasks, TaskContext(side=side, gd=gd, ctx=ctx, owner_player=tower.owner, tower=tower,
                                          weapon_slot=ws.slot, origin=(tower.x, tower.y),
                                          modifier_snapshot=modifiers.snapshot(tower)))

    monkeypatch.setattr(weapons_mod, "fire", fire)


def test_ability_slots_and_use(fgd, monkeypatch):
    _patch_fire(monkeypatch)
    ms = make_state(fgd)
    v = _cta_village(fgd, ms)
    dart = add_tower(ms.sides[0], 2, "DartMonkey", 120, 200)
    assert abilities.ability_slots(fgd, "MonkeyVillage", 0, 4) == (2,)
    assert abilities.ability_status(ms, fgd, v) == [(2, 0.0)]
    ctx = ctx_for(ms, fgd)
    assert abilities.use_ability(ms, fgd, ctx, 0, v.id, None) is None
    assert [m.level for m in dart.modifiers] == [4]  # Call To Arms on the towers in range
    assert v.weapons[2].phase == WeaponPhase.COOLDOWN and v.weapons[2].timer == 0.0
    assert abilities.use_ability(ms, fgd, ctx, 0, v.id, 2) is RejectReason.ABILITY_NOT_READY
    assert abilities.ability_status(ms, fgd, v) == [(2, 60.0)]
    assert abilities.use_ability(ms, fgd, ctx, 0, v.id, 0) is RejectReason.NO_ABILITY
    assert abilities.use_ability(ms, fgd, ctx, 0, 99, None) is RejectReason.NO_SUCH_TOWER
    assert abilities.use_ability(ms, fgd, ctx, 0, dart.id, None) is RejectReason.NO_ABILITY
    ms.players[0].stats["abilities_blocked"] = True
    v.weapons[2].phase = WeaponPhase.IDLE
    assert abilities.use_ability(ms, fgd, ctx, 0, v.id, None) is RejectReason.ABILITIES_BLOCKED
    assert not [e for e in ms.events.events if e.kind is EventKind.ABILITY_USED]  # WS5 emits it


def test_ability_cooldown_uses_only_ability_modifier(fgd):
    ms = make_state(fgd)
    v = _cta_village(fgd, ms)
    v.modifiers = [modifiers.ModifierInstance(1, 0, "aura", {"AbilityCooldown": (0.7, 0)}, is_aura=True),
                   modifiers.ModifierInstance(2, 1, "boost", {"Cooldown": (0.55556, 0)})]
    assert abilities.ability_cooldown(fgd, v, 2) == pytest.approx(42.0, abs=1e-4)
    v.weapons[2].phase, v.weapons[2].timer = WeaponPhase.COOLDOWN, 2.0
    assert abilities.ability_status(ms, fgd, v)[0][1] == pytest.approx(40.0, abs=1e-4)


def test_process_aircraft(fgd, monkeypatch):
    ms = make_state(fgd)
    side = ms.sides[0]
    subtowers.process_aircraft(ms, fgd, ctx_for(ms, fgd))  # no aircraft: no-op
    heli = add_tower(side, 1, "HeliPilot", 100, 100, seq=(0,))
    plane = add_tower(side, 2, "HeliPilotAircraft", 100, 100, kind="aircraft")
    plane.parent_id = heli.id
    heli.children.append(plane.id)
    aw = fgd.weapon("HeliPilotAircraft", "HeliPilotAircraft.weapon") if fgd.weapons.get(
        ("HeliPilotAircraft", "HeliPilotAircraft.weapon")) else SimpleNamespace(params={}, tasks=())
    fgd.resolved_table[("HeliPilot", (0,))] = SimpleNamespace(weapons=(), aircraft=SimpleNamespace(weapons=(aw,)))
    calls, removed = [], []
    monkeypatch.setattr(weapons_mod, "process_weapon", lambda s, g, c, t, ws, w: calls.append((t.id, ws.slot)))
    monkeypatch.setattr(towers_mod, "remove_tower", lambda s, c, tid: removed.append(tid) or s.towers.pop(tid))
    subtowers.process_aircraft(ms, fgd, ctx_for(ms, fgd))
    assert calls == [(2, 0)]
    # [RE-AIR] aircraft_motion is settled ("binary"); a plane without flight state just stays put, silently.
    assert [e.data["knob"] for e in ms.events.events if e.kind is EventKind.UNKNOWN_FALLBACK] == []
    plane.lifetime_left = 0.01
    subtowers.process_aircraft(ms, fgd, ctx_for(ms, fgd))
    assert removed == [2]


def test_round_lifetime_counts_only_while_round_active(fgd):
    ms = make_state(fgd)
    side = ms.sides[0]
    t = add_tower(side, 1, "MonkeyEngineerSentry", 50, 50, kind="subtower")
    t.round_lifetime_left = 25.0
    ctx = ctx_for(ms, fgd)
    side.round.active = False
    assert not subtowers.tick_lifetime(side, ctx, t) and t.round_lifetime_left == 25.0
    side.round.active = True
    n = 1
    while not subtowers.tick_lifetime(side, ctx, t):
        n += 1
    from ws4_helpers import ticks_until

    assert n == ticks_until(25.0)


def test_launch_and_create_subtowers(fgd, monkeypatch):
    ms = make_state(fgd)
    side = ms.sides[0]

    def create_tower(side, gd, ctx, type_name, x, y, *, owner, price_paid, kind="tower", parent_id=None):  # noqa: ANN001
        t = TowerState(id=ctx.new_id(), type_name=type_name, x=x, y=y, kind=kind, owner=owner, parent_id=parent_id,
                       weapons=[WeaponState(slot=0)])
        side.towers[t.id] = t
        return t

    monkeypatch.setattr(towers_mod, "create_tower", create_tower)
    eng = add_tower(side, 1, "MonkeyEngineer", 100, 100, seq=(0, 1, 1, 1))
    eng.rng_state = 777
    ct = TaskSpec(type="CreateTower", params={"TowerType": "MonkeyEngineerSentry", "TowerLifetime": 25,
                                             "UseParentTowerUpgradeLevel": True})
    tctx = TaskContext(side=side, gd=fgd, ctx=ctx_for(ms, fgd), owner_player=0, tower=eng, target_point=(130.0, 90.0))
    run_task(ct, tctx)
    (sentry,) = [t for t in side.towers.values() if t.kind == "subtower"]
    assert (sentry.x, sentry.y, sentry.round_lifetime_left, sentry.upgrade_seq) == (130.0, 90.0, 25.0, (0, 1, 1, 1))
    # [tv2-engineer] CONFIRMED: a CreateTower tower keeps the constructor RNG 1 (real trace: every sentry records 1)
    assert sentry.parent_id == eng.id and eng.children == [sentry.id] and sentry.rng_state == 1
    heli = add_tower(side, 5, "HeliPilot", 60, 60)
    la = TaskSpec(type="LaunchAircraft", params={"Aircraft": "HeliPilotAircraft", "MaxAircraft": 1})
    for _ in range(2):
        run_task(la, TaskContext(side=side, gd=fgd, ctx=ctx_for(ms, fgd), owner_player=0, tower=heli))
    assert [side.towers[c].kind for c in heli.children] == ["aircraft"]


def test_sentry_outlives_its_engineer_by_one_process(fgd, monkeypatch):
    """[s-sentry] Removing the Engineer only flags its sentries (+0x184 via HandleEvent(CTowerRemovedEvent)) and
    nulls their parent; the next ``process_towers`` runs each flagged sentry's Process and removes it after. An
    aircraft child goes with its parent at once. Session S: Engineer 628 sold in tick 12486, sentry 10630 listed
    there with removed = 1, gone in 12487; S2: three sentries flagged at the sale 4176, gone 4177."""
    ms = make_state(fgd)
    side = ms.sides[0]
    eng = add_tower(side, 1, "MonkeyEngineer", 100, 100, seq=(1, 0, 0, 0))
    s1 = add_tower(side, 2, "MonkeyEngineerSentry", 120, 100, kind="subtower")
    s2 = add_tower(side, 3, "MonkeyEngineerSentry", 140, 100, kind="subtower")
    plane = add_tower(side, 4, "HeliPilotAircraft", 100, 100, kind="aircraft")
    for ch in (s1, s2, plane):
        ch.parent_id = eng.id
        eng.children.append(ch.id)
    towers_mod.remove_tower(side, ctx_for(ms, fgd), eng.id)
    assert sorted(side.towers) == [2, 3]
    assert all(side.towers[i].flags.get("sold") and side.towers[i].parent_id is None for i in (2, 3))
    processed = []
    monkeypatch.setattr(towers_mod, "process_tower", lambda s, g, c, t: processed.append(t.id))
    towers_mod.process_towers(ms, fgd, ctx_for(ms, fgd))
    assert processed == [2, 3] and side.towers == {}


def test_tower_command_unsupported(fgd):
    ms = make_state(fgd)
    add_tower(ms.sides[0], 1, "HeliPilot", 60, 60)
    ctx = ctx_for(ms, fgd)
    assert subtowers.tower_command(ms, fgd, ctx, 0, 1, "lock_place") is RejectReason.UNSUPPORTED
    assert subtowers.tower_command(ms, fgd, ctx, 0, 9, "x") is RejectReason.NO_SUCH_TOWER


# Every binary-only task type of 6.24 is implemented now (BloonSpawnedEvent [tv2-ninja], CollectCollectables
# [farmer], ScreenWipe / CreateAtPathPoint / FireOverTime [pw-track]); the UNIMPLEMENTED path is kept for a future
# data update, pinned here with a type name no registry knows.
@pytest.mark.parametrize("ttype", ["NotARegisteredTaskType"])
def test_binary_only_types_report_once_and_do_not_crash(fgd, ttype):
    ms = make_state(fgd)
    tctx = TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx_for(ms, fgd), owner_player=0)
    run_task(TaskSpec(type=ttype, params={}), tctx)
    run_task(TaskSpec(type=ttype, params={}), tctx)
    assert [e.data["what"] for e in ms.events.events if e.kind is EventKind.UNIMPLEMENTED] == [ttype]
    strict = make_state(fgd, unknowns=UnknownsConfig(strict=True))
    with pytest.raises(UnknownBehaviourError):
        run_task(TaskSpec(type=ttype, params={}),
                 TaskContext(side=strict.sides[0], gd=fgd, ctx=ctx_for(strict, fgd), owner_player=0))


def test_enable_slot_and_restore_ammo(fgd, monkeypatch):
    from bloonsim.engine.tasks import special

    ms = make_state(fgd)
    t = add_tower(ms.sides[0], 1, "DartlingGun", 50, 50, slots=4)
    t.weapons[3].enabled = False
    # [WS9] RestockWeapons adds only below TotalAmmo (RocketStormRockets: 6) to an int ammo count (+0x10c)
    t.weapons[3].ammo = 0
    monkeypatch.setattr(special, "_ammo_cap", lambda tctx, tower, slot: 6)
    tctx = TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx_for(ms, fgd), owner_player=0, tower=t)
    for task in fgd.weapon("DartlingGun", "RocketStorm.weapon").tasks:
        run_task(task, tctx)
    assert t.weapons[3].enabled and t.weapons[3].ammo == 6


def test_power_net_handlers_registered_with_ws5_registry(monkeypatch):
    """With WS5's ``register_handler`` present, ``bloon_boost`` / ``power_effect`` are handled by WS4."""
    import bloonsim.match.network as net
    from bloonsim.match import powers as mp

    registry: dict = {}

    def register_handler(kind, *, replace=False):  # noqa: ANN001
        def deco(fn):  # noqa: ANN001
            assert replace
            registry[kind] = fn
            return fn
        return deco

    monkeypatch.setattr(net, "register_handler", register_handler, raising=False)
    mp._register_net_handlers()
    assert registry == {"bloon_boost": mp.on_message, "power_effect": mp.on_message}
