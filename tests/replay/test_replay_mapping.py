"""Replay events -> bloonsim.match.actions (the [(tick, player, action)] interface used by the trace diff tool)."""

from __future__ import annotations

import json

import pytest

from bloonsim.match import actions as A
from bloonsim.replay import format as F
from bloonsim.replay import parse_replay, remap_tower_ids
from bloonsim.replay.mapping import action_summary

from . import synth


@pytest.fixture(scope="module")
def rep():
    return parse_replay(synth.scenario_bytes())


def test_action_tuples_sorted_and_complete(rep):
    assert rep.action_tuples() == [
        (150, 0, A.PlaceTower("DartMonkey", 100.0, 190.0)),
        (150, 1, A.PlaceTower("BananaFarm", 120.0, 160.0)),
        (168, 1, A.UpgradeTower(3, 1)),
        (180, 0, A.UpgradeTower(7, 0)),
        (210, 0, A.UpgradeTower(7, 0)),
        (210, 0, A.UpgradeTower(7, 1)),
        (240, 0, A.SetTargeting(7, "Strong")),
        (270, 0, A.PlaceTower("MortarTower", 130.0, 120.0)),
        (282, 0, A.SetAimPoint(9, 135.0, 60.0)),
        (330, 0, A.SendBloons("BlueGroup1", True, False)),
        (360, 0, A.ActivatePower("TowerPower_Boost")),
        (390, 0, A.ActivatePower("TrackPower_RedHotSpikes", 120.0, 160.0, None)),
        (450, 0, A.SellTower(7)),
        (564, 1, A.SendBloons("MOABSpaced1")),
        (624, 1, A.SendBloons("MOABSpaced1")),
        (684, 1, A.SendBloons("MOABSpaced1")),
    ]


def test_actions_are_sim_action_types(rep):
    assert all(isinstance(a, A.ACTION_TYPES) for _, _, a in rep.action_tuples())


def test_place_ref_points_at_the_placement(rep):
    acts = rep.actions
    for a in acts:
        if a.game_tower_id == 7 and not isinstance(a.action, A.PlaceTower):
            assert acts[a.place_ref].action == A.PlaceTower("DartMonkey", 100.0, 190.0)
    sell = next(a for a in acts if isinstance(a.action, A.SellTower))
    assert sell.place_ref == 0 and sell.event_type == F.EventType.OpponentSoldATower


def test_per_player_and_stamped(rep):
    per = rep.per_player()
    assert len(per[0]) == 11 and len(per[1]) == 5
    stamped = rep.stamped_actions()
    assert [s.seq for s in stamped] == list(range(16))
    assert all(isinstance(s, A.StampedAction) for s in stamped)


def test_remap_tower_ids(rep):
    id_map = {7: 1, 9: 2}
    remapped = [remap_tower_ids(a, id_map) for _, _, a in rep.action_tuples()]
    assert A.SellTower(1) in remapped and A.SetAimPoint(2, 135.0, 60.0) in remapped
    assert A.UpgradeTower(3, 1) in remapped  # unknown ids untouched
    assert remap_tower_ids(A.ActivatePower("X", target_tower_id=7), id_map).target_tower_id == 1


def test_prebuilt_tiers_subtowers_abilities_and_commands():
    msgs = [
        (1.0, 0, synth.gt(1.0, rnd=0, cash=650.0, income=250.0)),
        (1.0, 0, synth.built(5, "DartMonkey", 0.0, 0.0, subs=(50,), tiers=(1, 2))),
        (1.5, 0, synth.ev(25, "IIB", 50, 0, 1)),        # ability fired from subtower 50 (aircraft) -> parent 5
        (1.6, 0, synth.ev(25, "IIB", 5, 1, 0)),
        (1.7, 0, synth.ev(24, "II", 5, 2)),             # flight path
        (1.8, 1, synth.ev(17, "IhhI", 99, 0, 1, 0)),    # upgrade of an unseen tower
        (1.9, 1, synth.ev(26, "Iff", 99, 1.0, 2.0)),
    ]
    r = parse_replay(synth.container(msgs))
    acts = [a.action for a in r.per_player()[0]]  # client 1 has no GT, so its ticks use t_rel (earlier)
    assert acts[:4] == [A.PlaceTower("DartMonkey", 120.0, 160.0), A.UpgradeTower(5, 0), A.UpgradeTower(5, 1),
                        A.UpgradeTower(5, 1)]
    assert A.UseAbility(5, 0) in acts and A.UseAbility(5, 1) in acts
    assert A.TowerCommand(5, "flight_path", (2,)) in acts
    unseen = [a for a in r.actions if a.game_tower_id == 99]
    assert [a.action for a in unseen] == [A.UpgradeTower(99, 1), A.SetAimPoint(99, 121.0, 162.0)]
    assert all(a.note for a in unseen) and all(a.place_ref is None for a in unseen)


def test_sell_messages_of_sub_towers_powers_and_repeats_are_not_player_sells():
    """[sell-dedupe] The game sends one 16 message per tower object it removes (2026-10-29 DUAHLFW, offside: 70
    messages for the trace's 36 sales): a Heli Pilot's aircraft right after the Heli Pilot, the temporary tower object
    of a played power / a Tower Boost one tick after the 51 / 32 message (an id never built), and a repeat."""
    msgs = [
        (1.0, 0, synth.gt(1.0, rnd=0, cash=650.0, income=250.0)),
        (1.1, 0, synth.built(1890, "HeliPilot", 0.0, 0.0, subs=(1891,))),
        (1.2, 0, synth.built(1873, "BananaFarm", 10.0, 0.0)),
        (1.3, 0, synth.ev(51, "IQIffI", 0, 13, 48271, -111.0, -26.0, 1)),  # TrackPower_BestBundles
        (1.32, 0, synth.ev(16, "I", 1876)),  # its power object: never built
        (1.4, 0, synth.ev(32)),
        (1.42, 0, synth.ev(16, "I", 1884)),  # the boost's object
        (1.5, 0, synth.ev(16, "I", 1890)),  # the player sells the Heli Pilot ...
        (1.52, 0, synth.ev(16, "I", 1891)),  # ... and the game removes its aircraft too
        (1.6, 0, synth.ev(16, "I", 1873)),
        (1.7, 0, synth.ev(16, "I", 1873)),  # repeat
    ]
    r = parse_replay(synth.container(msgs))
    sells = [a for a in r.actions if isinstance(a.action, A.SellTower)]
    assert [a.action for a in sells] == [A.SellTower(1890), A.SellTower(1873)]
    assert [r.actions[a.place_ref].action.tower for a in sells] == ["HeliPilot", "BananaFarm"]
    assert sum(isinstance(a.action, A.ActivatePower) for a in r.actions) == 2  # the power and the boost stay
    # a sold tower's id stays sold; an upgrade-only tower (not seen built) can still be sold
    r2 = parse_replay(synth.container([(1.0, 0, synth.ev(17, "IhhI", 99, 1, 0, 0)), (1.1, 0, synth.ev(16, "I", 99))]))
    assert [a.action for a in r2.actions] == [A.UpgradeTower(99, 0), A.SellTower(99)]


def test_unknown_names_are_dropped():
    msgs = [(1.0, 0, synth.ev_raw(15, b"\x01\x00\x00\x00" + (0).to_bytes(8, "little") + bytes(16) + bytes(6))),
            (1.1, 0, synth.ev(18, "IIBB", 0, 1, 0, 0)),
            (1.2, 0, synth.ev(51, "IQIffI", 0, 500, 0, 0.0, 0.0, 0))]
    r = parse_replay(synth.container(msgs))
    assert all(m.event.ok for m in r.messages)
    assert r.actions == []


def test_action_summary_and_metadata_json(rep):
    row = action_summary(rep.actions[0])
    assert row["type"] == "PlaceTower" and row["tower"] == "DartMonkey" and row["tick"] == 150
    json.dumps([action_summary(a) for a in rep.actions])
    json.dumps(rep.metadata.to_json())
