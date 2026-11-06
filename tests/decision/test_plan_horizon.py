"""[overhaul v2, A4] The planner's static horizon (``bloonsim.decision.plan.horizon``; spec §2):
``min(t + horizon_max, max(t + 2 x payout, t + horizon_ticks, T_blimp))``, the values from plan_timing.json.

Positions: the patch map at round 12, no natural waves (the field holds only what the test plants), a BFB queued /
a MOAB alive on our field / a ZOMG in flight on the network; the floor without a blimp; the cap.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision.plan import horizon as hz

T = 0
ROUND = 12


def _state(gd, *, sends=((), ()), bloons=((), ())):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="patch", loadouts=(Loadout(("BombTower", "SpikeFactory", "SniperMonkey")),
                                                  Loadout(("MonkeyApprentice", "GlueGunner", "CobraMonkey"))), seed=1)
    sc = Scenario(config=cfg, round=ROUND, time_into_round=0.0,
                  players=(PlayerSpec(cash=2400.0, income=250.0, lives=130),
                           PlayerSpec(cash=1150.0, income=250.0, lives=150)),
                  incoming_sends=sends, bloons=bloons, natural_waves="none")
    return build_state(sc, gd)


def _floor(k=None):
    t = hz.timing_knobs(k)
    return max(2 * int(t["payout_ticks"]), int(t["horizon_ticks"]))


def test_timing_file_values():
    t = hz.load_timing()
    assert t["schema"] == "plan_timing/1"
    assert (t["horizon_ticks"], t["payout_ticks"], t["horizon_max_ticks"], t["churn_ticks"]) == (593, 360, 4800, 600)
    assert "17,309" in t["note"] and "rush_gap_ticks" in t["note"]


@pytest.mark.needs_game_data
def test_no_blimp_is_the_floor(gd):
    ms = _state(gd, sends=(("RedGroup1",), ()))
    assert not hz.blimp_on_field(ms, gd)
    assert hz.horizon(ms, 0, gd, T) == T + _floor() == T + 720  # two payouts (720) beat the 593 floor


@pytest.mark.needs_game_data
def test_floor_knob_and_behaviour_override(gd):
    ms = _state(gd)
    assert hz.horizon(ms, 0, gd, T, knobs={"horizon_ticks": 900}) == T + 900
    beh = SimpleNamespace(get=lambda key, default=None: {"plan.horizon_ticks": 1000}.get(key, default))
    assert hz.horizon(ms, 0, gd, T, knobs=beh) == T + 1000


@pytest.mark.needs_game_data
def test_queued_bfb_extends_to_its_crossing(gd):
    ms = _state(gd, sends=(("BFBSpaced1",), ()))
    assert hz.blimp_on_field(ms, gd)
    h = hz.horizon(ms, 0, gd, T)
    tb = hz.blimp_end_tick(ms, gd, T)
    assert tb is not None and tb > T + _floor()
    assert h == min(T + 4800, tb)
    # the m14 reading: a BFB crosses in ~3,200 ticks (the 1,247-tick window was blind to three of them)
    assert h - T > 2000


@pytest.mark.needs_game_data
def test_alive_moab_on_his_field_counts(gd):
    from bloonsim.match.scenario import BloonSpec

    probe = _state(gd)
    sd = probe.sides[1]
    send_node = gd.map(sd.map_name).sides[sd.map_side].bloon_send_path
    ms = _state(gd, bloons=((), (BloonSpec(type_name="MOAB", route=send_node, distance=0.0, sent=True),)))
    assert hz.blimp_on_field(ms, gd)
    far = hz.blimp_end_tick(ms, gd, T)
    ms2 = _state(gd, bloons=((), (BloonSpec(type_name="MOAB", route=send_node, distance=400.0, sent=True),)))
    near = hz.blimp_end_tick(ms2, gd, T)
    assert far is not None and near is not None and near < far  # a MOAB further along has less left to cross
    assert hz.horizon(ms, 0, gd, T) == min(T + 4800, max(T + _floor(), far))


@pytest.mark.needs_game_data
def test_cap(gd):
    ms = _state(gd, sends=(("BFBSpaced1",), ()))
    assert hz.horizon(ms, 0, gd, T, knobs={"horizon_max_ticks": 1000}) == T + 1000
    assert hz.horizon(ms, 0, gd, 5000) <= 5000 + 4800


def test_network_zomg_flags_a_blimp_without_game_data():
    def side():
        return SimpleNamespace(bloons=SimpleNamespace(n=0), spawner=SimpleNamespace(send_queue=[], natural_waves=[]))

    msg = SimpleNamespace(kind="sent_wave", sender=1, payload={"bloonset": "ZOMGSpaced1"}, deliver_at=0.1)
    st = SimpleNamespace(sides=[side(), side()], network=[msg])
    assert hz.blimp_on_field(st, None)
    st.network = [SimpleNamespace(kind="sent_wave", sender=1, payload={"bloonset": "RedGroup1"}, deliver_at=0.1)]
    assert not hz.blimp_on_field(st, None)
