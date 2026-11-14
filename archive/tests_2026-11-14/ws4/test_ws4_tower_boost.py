"""Tower Boost and the timed-modifier stack (ES §6.1, §6.2, §9.2).  [WS4]

The weapon state machine is WS3's; ``ws4_helpers.weapon_step`` is a minimal reference of ES §6.1 used to show that
the modifier stack produces the ES tick intervals (Dart 0/0: 46 + 12 = 58 ticks; boosted: 26 + 7 = 33)."""

from __future__ import annotations

import pytest

from bloonsim.engine import modifiers
from bloonsim.engine.tasks import process_live_tasks
from bloonsim.engine.towers import WeaponPhase
from bloonsim.match import powers as mp
from bloonsim.match.actions import ActivatePower
from bloonsim.match.events import EventKind
from bloonsim.unknowns import UnknownsConfig
from ws4_helpers import add_tower, ctx_for, fire_ticks, make_state, ticks_until

pytestmark = pytest.mark.needs_game_data

DART_CD, DART_FD = 0.75, 0.2  # WeaponDefinitions/DartMonkey/DartMonkey.weapon


def _ready(ms, gd):  # noqa: ANN001
    for p in ms.players:
        for t in p.powers:
            t.elapsed = 30.0


def _cast(ms, gd, player=0):  # noqa: ANN001
    r = mp.activate_power(ms, gd, ctx_for(ms, gd, slot=None), player, ActivatePower("TowerPower_Boost"), 1)
    assert r.accepted, r
    return [t for t in ms.sides[player].tasks.values() if t.kind == "tower_modifier"][-1]


def _tasks_tick(ms, gd, slot=0):  # noqa: ANN001
    process_live_tasks(ms, gd, ctx_for(ms, gd, slot=slot))


def test_dart_interval_58_unboosted():
    from bloonsim.engine.towers import TowerState, WeaponState

    t = TowerState(id=1, type_name="DartMonkey", x=0.0, y=0.0, weapons=[WeaponState(slot=0)])
    shots = fire_ticks(t, t.weapons[0], DART_CD, DART_FD, 400)
    assert shots[0] == 12  # first shot 12 ticks after acquiring (BeginFiring on tick 0)
    assert {b - a for a, b in zip(shots, shots[1:])} == {58}


@pytest.mark.conformance
def test_dart_interval_33_while_boosted(fgd):
    ms = make_state(fgd)
    _ready(ms, fgd)
    dart = add_tower(ms.sides[0], 1, "DartMonkey", 100, 100)
    task = _cast(ms, fgd)
    assert task.duration == 12.0 and task.level == 1
    assert modifiers.effective_value(dart, "Cooldown", 0.75) == pytest.approx(0.41667, abs=1e-5)
    shots = fire_ticks(dart, dart.weapons[0], DART_CD, DART_FD, 600)
    assert {b - a for a, b in zip(shots, shots[1:])} == {33}


@pytest.mark.conformance
def test_running_cooldown_shortened_at_once(fgd):
    ms = make_state(fgd)
    _ready(ms, fgd)
    dart = add_tower(ms.sides[0], 1, "DartMonkey", 100, 100)
    ws = dart.weapons[0]
    shots = fire_ticks(dart, ws, DART_CD, DART_FD, 13)  # fires on tick 12, cooldown starts
    assert shots == [12]
    fire_ticks(dart, ws, DART_CD, DART_FD, 20)  # 20 cooldown ticks of 46 elapsed
    assert ws.phase == WeaponPhase.COOLDOWN
    _cast(ms, fgd)
    later = fire_ticks(dart, ws, DART_CD, DART_FD, 40)
    # boosted cooldown needs 26 ticks in total: 6 more, then 7 wind-up ticks
    assert later[0] == 6 + 7 - 1


@pytest.mark.conformance
def test_boost_ends_after_721_ticks(fgd):
    ms = make_state(fgd)
    _ready(ms, fgd)
    dart = add_tower(ms.sides[0], 1, "DartMonkey", 100, 100)
    task = _cast(ms, fgd)
    n = 0
    while task.alive:
        assert modifiers.effective_value(dart, "Cooldown", 0.75) != 0.75
        _tasks_tick(ms, fgd)
        n += 1
    assert n == 721 == ticks_until(12.0)
    assert dart.modifiers == [] and modifiers.effective_value(dart, "Cooldown", 0.75) == 0.75
    exp = [e for e in ms.events.events if e.kind is EventKind.POWER_EXPIRED]
    assert len(exp) == 1 and exp[0].data["power"] == "TowerPower_Boost"


def test_tower_placed_during_window_keeps_58(fgd):
    ms = make_state(fgd)
    _ready(ms, fgd)
    add_tower(ms.sides[0], 1, "DartMonkey", 100, 100)
    _cast(ms, fgd)
    _tasks_tick(ms, fgd)
    late = add_tower(ms.sides[0], 2, "DartMonkey", 150, 150)
    for _ in range(100):
        _tasks_tick(ms, fgd)
    assert late.modifiers == []
    shots = fire_ticks(late, late.weapons[0], DART_CD, DART_FD, 300)
    assert {b - a for a, b in zip(shots, shots[1:])} == {58}


def test_projectile_snapshot_kept(fgd):
    ms = make_state(fgd)
    _ready(ms, fgd)
    dart = add_tower(ms.sides[0], 1, "DartMonkey", 100, 100)
    before = modifiers.snapshot(dart)
    task = _cast(ms, fgd)
    during = modifiers.snapshot(dart)
    while task.alive:
        _tasks_tick(ms, fgd)
    assert modifiers.value_from_snapshot(before, "Cooldown", 0.75) == 0.75
    assert modifiers.value_from_snapshot(during, "Cooldown", 0.75) == pytest.approx(0.41667, abs=1e-5)
    assert modifiers.effective_value(dart, "Cooldown", 0.75) == 0.75


def test_only_casters_towers_and_children(fgd):
    ms = make_state(fgd)
    _ready(ms, fgd)
    mine = add_tower(ms.sides[0], 1, "HeliPilot", 100, 100)
    heli = add_tower(ms.sides[0], 2, "HeliPilotAircraft", 100, 100, kind="aircraft")
    heli.parent_id = mine.id
    mine.children.append(heli.id)
    theirs = add_tower(ms.sides[1], 3, "DartMonkey", 100, 100)
    _cast(ms, fgd)
    assert mine.modifiers and heli.modifiers and not theirs.modifiers
    ms2 = make_state(fgd, unknowns=UnknownsConfig(boosts_affect_aircraft=False))
    _ready(ms2, fgd)
    m2 = add_tower(ms2.sides[0], 1, "HeliPilot", 100, 100)
    h2 = add_tower(ms2.sides[0], 2, "HeliPilotAircraft", 100, 100, kind="aircraft")
    m2.children.append(h2.id)
    _cast(ms2, fgd)
    assert m2.modifiers and not h2.modifiers


def test_two_boosts_stack_multiplicatively(fgd):
    ms = make_state(fgd)
    _ready(ms, fgd)
    dart = add_tower(ms.sides[0], 1, "DartMonkey", 100, 100)
    _cast(ms, fgd)
    mp.tracker(ms, 0, "TowerPower_Boost").elapsed = 30.0
    _cast(ms, fgd)
    from bloonsim.f32 import f32

    assert modifiers.effective_value(dart, "Cooldown", 0.75) == f32(f32(f32(0.75) * 0.55556) * 0.55556)
    assert [m.level for m in dart.modifiers] == [1, 1]
    ids = [m.insertion_id for m in dart.modifiers]
    assert ids == sorted(ids)
