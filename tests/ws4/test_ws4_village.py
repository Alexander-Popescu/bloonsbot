"""Village auras and the modifier stack (ES §6.2; research/towers/monkey_village.md).  [WS4]"""

from __future__ import annotations

import pytest

from bloonsim.data.towers import TaskSpec
from bloonsim.engine import modifiers
from bloonsim.engine.modifiers import ModifierInstance
from bloonsim.engine.tasks import TaskContext, process_live_tasks, run_task
from bloonsim.f32 import f32
from bloonsim.match import powers as mp
from bloonsim.match.actions import ActivatePower
from bloonsim.unknowns import UnknownsConfig
from ws4_helpers import add_tower, ctx_for, make_state

pytestmark = pytest.mark.needs_game_data

DRUMS = 0.8695652173913


def _aura_task(fgd, **mods):  # noqa: ANN001
    """MonkeyVillage.weapon slot 0 TowerModifier with the upgrade-adjusted Modifier map."""
    t = fgd.weapon("MonkeyVillage", "MonkeyVillage.weapon").tasks[0]
    assert t.type == "TowerModifier" and t.params["PriorityLevel"] == 0
    p = dict(t.params)
    p["Modifier"] = {**p["Modifier"], **mods}
    return TaskSpec(type=t.type, params=p)


def _place_village(ms, fgd, tid, x, y, task):  # noqa: ANN001
    v = add_tower(ms.sides[0], tid, "MonkeyVillage", x, y)
    run_task(task, TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx_for(ms, fgd), owner_player=0, tower=v,
                               weapon_slot=0, origin=(v.x, v.y)))  # PlacementFiringSequence [0]
    return v


def _recombine(ms, fgd):  # noqa: ANN001
    for t in ms.sides[0].towers.values():
        modifiers.recombine_if_dirty(ms.sides[0], fgd, ctx_for(ms, fgd), t)


@pytest.mark.conformance
def test_base_village_discount_in_radius(fgd):
    ms = make_state(fgd)
    v = _place_village(ms, fgd, 1, 120, 160, _aura_task(fgd))
    assert v.flags["has_aura"]
    dart = add_tower(ms.sides[0], 2, "DartMonkey", 120 + 120, 160)  # exactly on the radius: inclusive
    far = add_tower(ms.sides[0], 3, "DartMonkey", 120, 160 + 120.01)
    _recombine(ms, fgd)
    assert dart.modifiers and dart.modifiers[0].values == {"Cost": (0.9, 0)}
    assert not far.modifiers
    assert modifiers.price_multiplier(ms, fgd, 0, 120.0, 200.0, type_name="DartMonkey") == f32(0.9)
    assert modifiers.price_multiplier(ms, fgd, 0, 0.0, 0.0, type_name="DartMonkey") == 1.0
    assert modifiers.price_multiplier(ms, fgd, 1, 120.0, 200.0) == 1.0  # the opponent's field
    # the village does not discount itself (ApplyToUserTower absent -> false)
    assert modifiers.price_multiplier(ms, fgd, 0, v.x, v.y, tower_id=v.id) == 1.0
    assert not v.modifiers


@pytest.mark.conformance
def test_two_villages_same_stat_do_not_stack(fgd):
    ms = make_state(fgd)
    task = _aura_task(fgd, Cooldown=[DRUMS, 0], FireDelay=[DRUMS, 0])
    _place_village(ms, fgd, 1, 100, 160, task)
    _place_village(ms, fgd, 2, 140, 160, task)
    dart = add_tower(ms.sides[0], 3, "DartMonkey", 120, 200)
    _recombine(ms, fgd)
    assert modifiers.effective_value(dart, "Cooldown", 0.75) == f32(f32(f32(0.75) * DRUMS))
    assert modifiers.price_multiplier(ms, fgd, 0, 120.0, 200.0) == f32(0.9)


def test_per_stat_first_aura_wins(fgd):
    ms = make_state(fgd)
    _place_village(ms, fgd, 1, 100, 160, _aura_task(fgd))
    _place_village(ms, fgd, 2, 140, 160, _aura_task(fgd, Cost=[0.5, 0], PoppingPower=[1, 1],
                                                       CanTargetCamo=[True, True]))
    dart = add_tower(ms.sides[0], 3, "DartMonkey", 120, 200)
    _recombine(ms, fgd)
    (aura,) = dart.modifiers
    assert aura.values == {"Cost": (0.9, 0), "PoppingPower": (1, 1), "CanTargetCamo": (True, True)}
    assert modifiers.effective_value(dart, "PoppingPower", 2) == 3
    assert modifiers.has_flag(dart, "CanTargetCamo", False) is True


def test_only_carried_stats_and_identity_rule(fgd):
    ms = make_state(fgd, unknowns=UnknownsConfig(aura_changes_stat_rule="non_identity"))
    _place_village(ms, fgd, 1, 100, 160, _aura_task(fgd, CashPerPop=[1.0, 0], Damage=[2, 0]))
    _place_village(ms, fgd, 2, 140, 160, _aura_task(fgd, CashPerPop=[2.0, 0]))
    dart = add_tower(ms.sides[0], 3, "DartMonkey", 120, 200)
    _recombine(ms, fgd)
    vals = dart.modifiers[0].values
    assert "Damage" not in vals  # not carried over by CombineModifiers
    assert vals["CashPerPop"] == (2.0, 0)  # the identity pair does not "change" the stat under this rule


def test_aura_removed_when_village_sold_or_upgraded(fgd):
    ms = make_state(fgd)
    v = _place_village(ms, fgd, 1, 100, 160, _aura_task(fgd))
    dart = add_tower(ms.sides[0], 2, "DartMonkey", 120, 200)
    _recombine(ms, fgd)
    assert dart.modifiers
    v.upgrade_seq = (0,)  # TerminateOnUserUpgrade: the old aura is invalid at once
    assert modifiers.price_multiplier(ms, fgd, 0, 120.0, 200.0) == 1.0
    process_live_tasks(ms, fgd, ctx_for(ms, fgd))
    assert dart.modifiers_dirty
    _recombine(ms, fgd)
    assert not dart.modifiers and not v.flags.get("has_aura")
    # the upgrade re-fires the placement slot: a fresh aura
    run_task(_aura_task(fgd, TargetRange=[1.15, 0]), TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx_for(ms, fgd),
                                                                owner_player=0, tower=v, weapon_slot=0))
    _recombine(ms, fgd)
    assert modifiers.effective_value(dart, "TargetRange", 100.0) == f32(115.0)
    del ms.sides[0].towers[v.id]  # sold
    process_live_tasks(ms, fgd, ctx_for(ms, fgd))
    _recombine(ms, fgd)
    assert not dart.modifiers


def test_refiring_the_aura_weapon_does_not_duplicate(fgd):
    ms = make_state(fgd)
    v = _place_village(ms, fgd, 1, 100, 160, _aura_task(fgd))
    for _ in range(3):
        run_task(_aura_task(fgd), TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx_for(ms, fgd), owner_player=0,
                                              tower=v, weapon_slot=0))
    assert len(modifiers.live_auras(ms.sides[0])) == 1


def test_range_modifier_extends_another_villages_radius(fgd):
    """UseRangeModifier: the radius is Mod.TargetRange(Range) of the source village (ES §6.2)."""
    ms = make_state(fgd)
    _place_village(ms, fgd, 1, 20, 40, _aura_task(fgd, Cost=[1.0, 0], TargetRange=[1.15, 0]))
    b = _place_village(ms, fgd, 2, 120, 40, _aura_task(fgd, PoppingPower=[1, 1]))
    _recombine(ms, fgd)
    assert modifiers.effective_value(b, "TargetRange", 120.0) == f32(138.0)
    dart = add_tower(ms.sides[0], 3, "DartMonkey", 120 + 130, 40)  # beyond 120 but within 138 of village B
    _recombine(ms, fgd)
    assert modifiers.effective_value(dart, "PoppingPower", 1) == 2


def test_stack_order_level_then_insertion_and_int_truncation(fgd, fakes):
    ms = make_state(fgd)
    _place_village(ms, fgd, 1, 100, 160, _aura_task(fgd, Cooldown=[DRUMS, 0]))
    dart = add_tower(ms.sides[0], 2, "DartMonkey", 120, 200)
    _recombine(ms, fgd)
    for t in ms.players[0].powers:
        t.elapsed = 30.0
    assert mp.activate_power(ms, fgd, ctx_for(ms, fgd, slot=None), 0, ActivatePower("TowerPower_Boost"), 1).accepted
    assert [m.level for m in dart.modifiers] == [0, 1]
    assert modifiers.effective_value(dart, "Cooldown", 0.75) == f32(f32(f32(0.75) * DRUMS) * 0.55556)
    # a later aura recombination keeps the timed modifier
    dart.modifiers_dirty = True
    _recombine(ms, fgd)
    assert [m.level for m in dart.modifiers] == [0, 1]
    stack = [ModifierInstance(1, 0, "a", {"PoppingPower": (1.5, 0)}), ModifierInstance(2, 0, "b", {"PoppingPower": (2, 0)})]
    assert modifiers.apply_stack(stack, "PoppingPower", 3) == 8  # trunc(4.5) = 4, then 8
    assert modifiers.apply_stack(stack, "TargetRange", 3.0) == 3.0


def test_call_to_arms_replaces_its_level(fgd, fakes):
    ms = make_state(fgd)
    v = add_tower(ms.sides[0], 1, "MonkeyVillage", 100, 160)
    dart = add_tower(ms.sides[0], 2, "DartMonkey", 120, 200)
    cta = fgd.weapon("MonkeyVillage", "CallToArms.weapon").tasks[0]
    assert cta.params["ReplacesPriorityLevel"] is True and cta.params["PriorityLevel"] == 4
    for _ in range(2):
        run_task(cta, TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx_for(ms, fgd), owner_player=0, tower=v,
                                  weapon_slot=2, origin=(v.x, v.y)))
    assert [m.level for m in dart.modifiers] == [4]  # the second cast cleared level 4 first
    assert not v.modifiers  # ApplyToUserTower absent
    assert modifiers.effective_value(dart, "PoppingPower", 2) == 4
