"""Monkey Sub against the real Sandbox trace btdb_20261017_030424_wattle_resorts_Sandbox_m1.  [VERIFY] [tv2-sub]

Trace (local slot 1 = right field, screen x - 256 = sim x): tower 663 placed 33337, 0/1..0/4, 1/4, 2/4, First Strike
used at 33599, sold 33800; tower 664 placed 34093, 1/0..4/0 (Reactor sets Submerged at 34165), 4/1, 4/2, sold 34878.
A forced-bloon replay of both (scratch tool: the trace's bloons each tick, actions at the trace's ticks) matches every
weapon phase / timer / target / shot count, the tower RNG, all 69 projectiles of 663 (darts, airburst darts,
ballistic and First Strike missiles: spawn point and whole path) and the DoT statuses 664's Radioactive weapon applies
and loses, once the fixes pinned here are in.
"""

from __future__ import annotations

import math

import pytest

from bloonsim.f32 import f32

OX = 256.0
SUB_664 = (338.67047119140625 - OX, 151.25682067871094)  # a water spot on wattle_resorts (right field)


@pytest.fixture(scope="module")
def sgd():
    from bloonsim.constants import DEFAULT_RULESET
    from bloonsim.data.gamedata import load_game_data

    try:
        return load_game_data(None, "Sandbox", DEFAULT_RULESET)
    except Exception as e:  # pragma: no cover - game data absent
        pytest.skip(f"game data not available: {e}")


def _match(gd):
    from bloonsim.constants import DEFAULT_RULESET
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("MonkeySub",))),
                      seed=0, map_sides=("left", "right"), mode="Sandbox", ruleset=DEFAULT_RULESET, sandbox=True)
    m = Match.new(cfg, gd)
    for p in m.state.players:
        p.cash = 1e12
    return m


def _do(m, *acts):
    n0 = len(m.state.action_results)
    m.submit(1, list(acts), at_tick=m.state.tick)
    m.step()
    res = m.state.action_results[n0:]
    assert all(r.accepted for r in res), res
    return res


def _sub(m, gd, seq=()):
    from bloonsim.match import actions as A

    res = _do(m, A.PlaceTower("MonkeySub", f32(SUB_664[0]), f32(SUB_664[1])))
    tid = res[0].info["tower_id"]
    for path in seq:
        _do(m, A.UpgradeTower(tid, path))
    return tid, m.state.sides[1].towers[tid]


def _mod_tasks(m, tid):
    side = m.state.sides[1]
    return sorted(k.weapon_slot for k in list(side.tasks.values()) + list(side.pending_tasks)
                  if getattr(k, "kind", None) == "tower_modifier" and k.alive and k.source_tower == tid)


def test_weapon_sprite_fire_position_reads_the_name_key(sgd):
    """CStageLoader::LoadVersion1 @0x10090df87: a custom variable is named by "VariableName", else "Name"
    (@0x10090e01a). The Sub's ballistic sprites use Name/Type. Trace: every ballistic missile of 663 (0/4, 2/4:
    SubmarineFirstStrikeBallisticMissileFire) starts 23.0 from the tower (33452: offset (-7.050, 21.893))."""
    from bloonsim.engine import towers as T
    from bloonsim.engine import weapons as W

    m = _match(sgd)
    _, tw = _sub(m, sgd, (1, 1, 1))
    w2 = T.spec(sgd, tw).weapons[2]
    assert W.weapon_fire_position(sgd, w2) == (0.0, 12.0)  # SubmarineBallisticMissileFire (0/3)
    m = _match(sgd)
    _, tw = _sub(m, sgd, (1, 1, 1, 1))
    fp = W.weapon_fire_position(sgd, T.spec(sgd, tw).weapons[2])
    assert fp == (0.0, 23.0)
    assert abs(math.hypot(-7.050, 21.893) - math.hypot(*fp)) < 2e-3


def test_reactor_fires_the_previous_placement_sequence_too(sgd):
    """CTowerFactory::ApplyTowerUpgrade @0x1000a3afe: TargetingMode -> SetTargetMode(mode, true) ->
    FirePlacementSequence with the 3/0 sequence [7] before [5, 7] replaces it. Trace 664 at 34165: slot 7 shots 2,
    slot 5 shots 1, two CApplyTowerModifierTask (the extra one ends with the CTowerUpgradedEvent)."""
    m = _match(sgd)
    tid, tw = _sub(m, sgd, (0, 0, 0))
    assert tw.targeting == "First" and tw.weapons[7].shots_this_round == 0  # [7] skipped: disabled on First
    assert _mod_tasks(m, tid) == []
    from bloonsim.match import actions as A

    _do(m, A.UpgradeTower(tid, 0))
    assert tw.targeting == "Submerged"
    assert tw.weapons[7].shots_this_round == 2 and tw.weapons[5].shots_this_round == 1
    assert _mod_tasks(m, tid) == [5, 7]
    _do(m, A.UpgradeTower(tid, 1))  # 4/1: no TargetingMode -> one more each (trace: 3 and 2)
    assert tw.weapons[7].shots_this_round == 3 and tw.weapons[5].shots_this_round == 2
    m.step()
    assert _mod_tasks(m, tid) == [5, 7]


def test_user_target_change_fires_the_placement_sequence(sgd):
    """CTowerUpgradeScreen_*::ChangeTargetMode (0x10066b108 / 0x1006cc3f6) -> SetTargetMode(mode, true): switching a
    3/0 Sub to Submerged fires its Submerge weapon (slot 7) at once; back to First nothing fires (slot 7 is disabled
    on First) and the TerminateOnUserTargetChange modifier ends."""
    from bloonsim.match import actions as A

    m = _match(sgd)
    tid, tw = _sub(m, sgd, (0, 0, 0))
    _do(m, A.SetTargeting(tid, "Submerged"))
    assert tw.weapons[7].shots_this_round == 1
    assert _mod_tasks(m, tid) == [7]
    _do(m, A.SetTargeting(tid, "First"))
    m.step()
    assert tw.weapons[7].shots_this_round == 1
    assert _mod_tasks(m, tid) == []
    # a same-mode request (inputs derived from a trace where the upgrade set the mode) does not fire again
    _do(m, A.UpgradeTower(tid, 0))
    n7 = tw.weapons[7].shots_this_round
    _do(m, A.SetTargeting(tid, "Submerged"))
    assert tw.weapons[7].shots_this_round == n7
