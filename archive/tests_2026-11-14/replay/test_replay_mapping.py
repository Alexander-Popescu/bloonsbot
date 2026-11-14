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
        (150, 0, A.PlaceTower("DartMonkey", 100.0, 190.0, rng_state=12345)),  # [seeds] event 15's seed (synth)
        (150, 1, A.PlaceTower("BananaFarm", 120.0, 160.0, rng_state=12345)),
        (168, 1, A.UpgradeTower(3, 1)),
        (180, 0, A.UpgradeTower(7, 0)),
        (210, 0, A.UpgradeTower(7, 0)),
        (210, 0, A.UpgradeTower(7, 1)),
        (240, 0, A.SetTargeting(7, "Strong")),
        (270, 0, A.PlaceTower("MortarTower", 130.0, 120.0, rng_state=12345)),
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
            assert acts[a.place_ref].action == A.PlaceTower("DartMonkey", 100.0, 190.0, rng_state=12345)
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
        (1.7, 0, synth.ev(24, "II", 5, 2)),             # flight mode bit 2: Patrol
        (1.8, 1, synth.ev(17, "IhhI", 99, 0, 1, 0)),    # upgrade of an unseen tower
        (1.9, 1, synth.ev(26, "Iff", 99, 1.0, 2.0)),
    ]
    r = parse_replay(synth.container(msgs))
    acts = [a.action for a in r.per_player()[0]]  # client 1 has no GT, so its ticks use t_rel (earlier)
    assert acts[:4] == [A.PlaceTower("DartMonkey", 120.0, 160.0, rng_state=12345), A.UpgradeTower(5, 0), A.UpgradeTower(5, 1),
                        A.UpgradeTower(5, 1)]
    assert A.UseAbility(5, 0) in acts and A.UseAbility(5, 1) in acts
    assert A.TowerCommand(5, "flight_mode", ("Patrol",)) in acts
    unseen = [a for a in r.actions if a.game_tower_id == 99]
    assert [a.action for a in unseen] == [A.UpgradeTower(99, 1), A.SetAimPoint(99, 121.0, 162.0)]
    assert all(a.note for a in unseen) and all(a.place_ref is None for a in unseen)


def test_aircraft_commands_name_the_placed_tower_with_the_sim_commands():
    """[air-ref] / [air-cmd] Events 24 / 27 / 28 name the aircraft (a sub-tower id of the 15 message, never built
    itself: DUSFVMK's 2295 refused TowerCommands); the sim's TowerCommand takes the placed tower. Event 24's u32 is the
    flight-mode bit, event 27 the movement target relative to the tower (a Heli Pilot's first one is (0, -15), its
    build-time target), event 28 the patrol points (taken as tower-relative too)."""
    msgs = [
        (1.0, 0, synth.gt(1.0, rnd=0, cash=650.0, income=250.0)),
        (1.1, 0, synth.built(2749, "HeliPilot", 10.0, 20.0, subs=(2750,))),
        (1.2, 0, synth.ev(27, "Iff", 2750, 0.0, -15.0)),
        (1.3, 0, synth.ev(27, "Iff", 2750, -70.0, -30.0)),
        (1.4, 0, synth.ev(24, "II", 2750, 8)),           # LockInPlace
        (1.5, 0, synth.ev(24, "II", 2750, 32)),          # Pursuit
        (1.6, 0, synth.ev(28, "Iffff", 2750, 1.0, 2.0, 3.0, 4.0)),
        (1.7, 0, synth.ev(24, "II", 2750, 3)),           # not one mode bit: kept as the replay names it
        (1.8, 0, synth.ev(24, "II", 4444, 8)),           # an aircraft of a tower never seen
    ]
    r = parse_replay(synth.container(msgs))
    acts = [a for a in r.actions if isinstance(a.action, A.TowerCommand)]
    bx, by = 120.0 + 10.0, 160.0 + 20.0  # the Heli Pilot in field coordinates (FIELD_CENTRE + wire)
    assert [a.action for a in acts] == [
        A.TowerCommand(2749, "move_target", (bx, by - 15.0)),
        A.TowerCommand(2749, "move_target", (bx - 70.0, by - 30.0)),
        A.TowerCommand(2749, "flight_mode", ("LockInPlace",)),
        A.TowerCommand(2749, "flight_mode", ("Pursuit",)),
        A.TowerCommand(2749, "patrol", (bx + 1.0, by + 2.0, bx + 3.0, by + 4.0)),
        A.TowerCommand(2749, "flight_path", (3,)),
        A.TowerCommand(4444, "flight_mode", ("LockInPlace",)),
    ]
    assert r.mapping_counts == {"aircraft_unresolved": 1}
    place = next(i for i, a in enumerate(r.actions) if isinstance(a.action, A.PlaceTower))
    assert all(a.place_ref == place and a.game_tower_id == 2749 for a in acts[:6])
    assert acts[6].place_ref is None and acts[6].note
    # the record's inputs refer to the placement ordinal (tools: remap_tower_ids with the ordinal map)
    assert remap_tower_ids(acts[0].action, {2749: -1}).tower_id == -1


def test_ace_event_24_is_the_path_button_as_a_path_delta():
    """[ace-path] An Ace's event 24 carries the new path index (0 / 1 / 2, each the previous +-1: the path button),
    not a mode bit. DUDOAVB's Ace sends 1, 2, 0 every ~4 s (the re-path micro); read as mode bits that was
    flight_mode FollowPath, flight_mode Patrol (both refused: the Ace has no AvailableFlightModes) and flight_path 0.
    Now each one is ``flight_path <(new - previous) mod 3>`` from DefaultFlightPath 0, tracked per Ace."""
    msgs = [
        (1.0, 0, synth.gt(1.0, rnd=0, cash=650.0, income=250.0)),
        (1.1, 0, synth.built(1310, "MonkeyAce", 10.0, 20.0, subs=(1311,))),
        (1.2, 0, synth.ev(27, "Iff", 1311, 0.0, -15.0)),  # build-time movement target (unchanged)
        (1.3, 0, synth.ev(24, "II", 1311, 1)),
        (1.4, 0, synth.ev(24, "II", 1311, 2)),
        (1.5, 0, synth.ev(24, "II", 1311, 0)),
        (1.6, 0, synth.ev(24, "II", 1311, 2)),            # the other button: -1
        (1.7, 0, synth.built(1342, "MonkeyAce", 30.0, 20.0, subs=(1343,))),
        (1.8, 0, synth.ev(24, "II", 1343, 2)),            # a second Ace starts from path 0 again
        (1.9, 0, synth.ev(24, "II", 1311, 1)),
    ]
    r = parse_replay(synth.container(msgs))
    cmds = [a.action for a in r.actions if isinstance(a.action, A.TowerCommand)]
    assert not any(c.command == "flight_mode" for c in cmds)  # before: FollowPath / Patrol, refused by the sim
    assert cmds[1:] == [
        A.TowerCommand(1310, "flight_path", (1,)),
        A.TowerCommand(1310, "flight_path", (1,)),
        A.TowerCommand(1310, "flight_path", (1,)),
        A.TowerCommand(1310, "flight_path", (2,)),
        A.TowerCommand(1342, "flight_path", (2,)),
        A.TowerCommand(1310, "flight_path", (2,)),
    ]
    assert cmds[0].command == "move_target"


def test_heli_event_24_stays_a_mode_bit():
    """[air-cmd] unchanged for the Heli Pilot: its event 24 u32 is the flight-mode bit, 1 and 2 included."""
    msgs = [
        (1.0, 0, synth.gt(1.0, rnd=0, cash=650.0, income=250.0)),
        (1.1, 0, synth.built(2749, "HeliPilot", 10.0, 20.0, subs=(2750,))),
        (1.2, 0, synth.ev(24, "II", 2750, 2)),
        (1.3, 0, synth.ev(24, "II", 2750, 4)),
        (1.4, 0, synth.ev(24, "II", 2750, 1)),
    ]
    r = parse_replay(synth.container(msgs))
    assert [a.action for a in r.actions if isinstance(a.action, A.TowerCommand)] == [
        A.TowerCommand(2749, "flight_mode", ("Patrol",)),
        A.TowerCommand(2749, "flight_mode", ("FollowPlayer",)),
        A.TowerCommand(2749, "flight_mode", ("FollowPath",)),
    ]


def test_opponent_echo_of_a_build_time_target_is_dropped():
    """[sub-ids] case 3: both clients send the build-time event 27 (0, -15) of a new Ace / Heli Pilot plane. The
    owner's copy names its own 15-message sub-tower (-> the placed tower, unchanged); the opponent's copy names an id
    its own stream never listed. Before: ``move_target`` on that raw id, refused ``no_such_tower`` (DUDOAVB 2)."""
    msgs = [
        (1.0, 0, synth.gt(1.0, rnd=0, cash=650.0, income=250.0)),
        (1.0, 1, synth.gt(1.0, rnd=0, cash=650.0, income=250.0)),
        (1.1, 1, synth.built(1310, "MonkeyAce", 10.0, 20.0, subs=(1311,))),
        (1.2, 1, synth.ev(27, "Iff", 1311, 0.0, -15.0)),  # the owner's own copy
        (1.25, 0, synth.ev(27, "Iff", 1311, 0.0, -15.0)),  # the opponent's echo
    ]
    r = parse_replay(synth.container(msgs))
    cmds = [(a.player, a.action) for a in r.actions if isinstance(a.action, A.TowerCommand)]
    assert cmds == [(1, A.TowerCommand(1310, "move_target", (130.0, 165.0)))]  # no command of player 0 on 1311
    assert r.mapping_counts == {"move_target_echo": 1}


def test_launched_plane_creation_target_is_dropped():
    """[sub-ids] case 1: a launched plane (Aircraft Carrier, Phoenix: CLaunchAircraftTask) is never in a 15 message;
    each client sends one event 27 per plane at its creation, in its own ids (DUEFRCU 925 / 691). The sim's launch sets
    the same target. Before: ``move_target`` on the raw id, refused ``no_such_tower``. A 24 / 28 on such an id (none in
    the 310 replays) stays as the replay names it, counted."""
    msgs = [
        (1.0, 0, synth.gt(1.0, rnd=0, cash=650.0, income=250.0)),
        (1.0, 1, synth.gt(1.0, rnd=0, cash=650.0, income=250.0)),
        (1.1, 0, synth.built(900, "DartMonkey", 10.0, 20.0)),
        (1.2, 0, synth.ev(27, "Iff", 925, -237.5, -272.6)),
        (1.21, 1, synth.ev(27, "Iff", 691, -227.5, -272.6)),
        (1.3, 0, synth.ev(27, "Iff", 926, -237.5, -272.6)),
    ]
    r = parse_replay(synth.container(msgs))
    assert not any(isinstance(a.action, A.TowerCommand) for a in r.actions)
    assert r.mapping_counts == {"move_target_launched": 3}


def test_engineer_sentry_targeting_names_a_subtower_ref():
    """[sub-ids] case 2: an Engineer sentry (CreateTower) is never in a 15 message; its id is the client's own
    (DUEKFFT 11384-11390). Event 23 on it -> ``SetTargeting(subtower_ref(raw))``, which the pro player binds to its own
    sentries in recorded-id order. Before: ``SetTargeting(11386)``, refused ``no_such_tower``. Without an Engineer the
    id stays as the replay names it."""
    from bloonsim.trace.inputs import ordinal_ref, ref_ordinal, ref_subtower, subtower_ref

    msgs = [
        (1.0, 0, synth.gt(1.0, rnd=0, cash=650.0, income=250.0)),
        (1.05, 0, synth.ev(23, "II", 11380, synth.TARGET["Strong"])),  # no Engineer yet: unchanged
        (1.1, 0, synth.built(1376, "MonkeyEngineer", -33.0, 76.0)),
        (1.2, 0, synth.ev(23, "II", 11386, synth.TARGET["Strong"])),
        (1.3, 0, synth.ev(23, "II", 11386, synth.TARGET["First"])),
        (1.4, 0, synth.ev(23, "II", 1376, synth.TARGET["Strong"])),  # the Engineer itself
    ]
    r = parse_replay(synth.container(msgs))
    tg = [a.action for a in r.actions if isinstance(a.action, A.SetTargeting)]
    assert tg == [A.SetTargeting(11380, "Strong"), A.SetTargeting(subtower_ref(11386), "Strong"),
                  A.SetTargeting(subtower_ref(11386), "First"), A.SetTargeting(1376, "Strong")]
    assert r.mapping_counts == {"sentry_targeting": 2}
    # the ref survives the inputs file's ordinal remap and is no placement ordinal
    assert remap_tower_ids(tg[1], {1376: -1}).tower_id == subtower_ref(11386)
    assert ref_subtower(subtower_ref(11386)) == 11386 and ref_ordinal(subtower_ref(11386)) is None
    assert ref_ordinal(ordinal_ref(5)) == 5 and ref_subtower(ordinal_ref(5)) is None


def test_overclock_pick_is_a_targeted_ability_use():
    """[overclock] Event 30 is (Engineer id, f32 dx, f32 dy): the picked tower's position relative to the Engineer
    (DUSFVMK: all 10 picks land 0.0 px from one of the player's towers). After the button tap (event 25, ability
    index 4) it becomes UseAbility(engineer, 4, target_tower_id=<the tower there>), the trace deriver's [seg-a] form;
    a pick with no tower there or no tap before it stays a TowerCommand."""
    msgs = [
        (1.0, 0, synth.gt(1.0, rnd=0, cash=650.0, income=250.0)),
        (1.1, 0, synth.built(3360, "MortarTower", 0.0, 0.0)),  # (the Engineer: synth knows a few tower flags)
        (1.2, 0, synth.built(3226, "DartMonkey", 30.0, -40.0)),
        (1.25, 0, synth.ev(30, "Iff", 3360, 30.0, -40.0)),  # a pick before any tap
        (1.3, 0, synth.ev(25, "IIB", 3360, 4, 0)),
        (1.4, 0, synth.ev(30, "Iff", 3360, 30.0, -40.0)),
        (1.5, 0, synth.ev(30, "Iff", 3360, 90.0, 90.0)),    # nothing stands there
    ]
    r = parse_replay(synth.container(msgs))
    picks = [a.action for a in r.actions if a.event_type == 30]
    assert picks[0] == A.TowerCommand(3360, "overclock", (30.0, -40.0))
    assert picks[1] == A.UseAbility(3360, 4, target_tower_id=3226)
    assert picks[2] == A.TowerCommand(3360, "overclock", (90.0, 90.0))
    # both ids are remapped to the inputs file's references
    assert remap_tower_ids(picks[1], {3360: -1, 3226: -2}) == A.UseAbility(-1, 4, target_tower_id=-2)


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
