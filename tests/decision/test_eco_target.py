"""The eco floor's income target (branch ``dec-eco-target``; ``docs/decision/ECO_INCOME_TARGET_2026-11-01.md``):
behaviour key ``eco.target`` makes the floor's licence ``max(quota left, income deficit)`` against the pro income
curve (``decision/income_curve.json``) at the next round's start; with the window off the floor builds its own
``EcoOneAction`` (gate ``eco/floor/target``) on the round's pro eco send. Planted boards of ``test_spend.py``."""

from __future__ import annotations

import math
import pathlib
from dataclasses import replace

import numpy as np
import pytest

TARGET = {"eco.target": "p50"}


def _spend_helpers():
    import importlib.util

    path = pathlib.Path(__file__).with_name("test_spend.py")
    spec = importlib.util.spec_from_file_location("_test_spend_helpers_target", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_H = _spend_helpers()


def _curve():
    from bloonsim.decision.income_curve import load_income_curve

    return load_income_curve()


def _by_round():
    return {int(r["round"]): r for r in _curve()["rounds"]}


def _gates():
    from bloonsim.decision.actions import GATE_FLOOR, GATE_TARGET

    return GATE_FLOOR, GATE_TARGET


def _board(gd, rnd=9, *, income=299.0, cash=5000.0, keys=TARGET, spr=None, window=True):
    """The planted board at ``rnd`` with our income set to ``income``; ``spr``: a per-round eco quota on the base
    config's policy (the boards play the meta config without a line: the quota counts from round 0); ``window``
    False: the eco policy is off (the window-off case). The meta config's one send per decision
    (``sends_per_decision``) is lifted to a queue of 10, so the eco policy's per-decision limit (5) is the cap the
    licence meets."""
    p, ms, obs = _H._setup(gd, rnd, cash)
    obs = replace(obs, me=replace(obs.me, income=income))
    if keys:
        p.behaviour = p.behaviour.with_params(keys)
    eco = p.cfg.eco
    if spr is not None:
        eco = replace(eco, sends_per_round=spr)
    if not window:
        eco = replace(eco, enabled=False)
    p.cfg = replace(p.cfg, eco=eco, sends_per_decision=0, queue_limit=10)
    return p, obs


def _floor(p, obs, *, kill=None):
    """One call of the floor on this decision's candidates (``kill``: a kill order out, set after the candidate
    build): (sends, [(gate, [bloonset, ...]) per choice])."""
    from bloonsim.decision.actions import Actuation, PriorityArbiter
    from bloonsim.players.scripted import _Budget

    c = p._candidates(obs, [], [])
    act = Actuation(p, _Budget(float(obs.me.cash)), [])
    p._decision_out = act.out  # as _spend: the queue capacity counts this decision's sends
    if kill is not None:
        p._kill = kill
    n = PriorityArbiter._eco_floor(obs, c, act)
    rows = [(ch.action.gate, [a.bloonset for a in ch.actions]) for ch in act.choices]
    return n, rows


# ------------------------------------------------------------------------------------------------- the curve file

def test_checked_in_curve_matches_the_design_table():
    from bloonsim.decision.income_curve import eco_send

    c = _curve()
    by = _by_round()
    assert sorted(by) == list(range(1, 31))
    assert [round(by[r]["p50"]) for r in (5, 10, 15, 20)] == [276, 394, 531, 824]
    assert by[1]["n"] == 639 and c["meta"]["matches"] == 320
    # the n >= 200 rule: round 21 has 244 slots alive, round 22 198, so the curve is flat from round 22
    assert c["meta"]["min_slots"] == 200 and c["meta"]["flat_from_round"] == 22
    assert by[21]["n"] >= 200 > by[22]["n"]
    assert [eco_send(c, r) for r in (2, 8, 15)] == ["RedGroup1", "YellowGroup1", "PinkGroup1"]
    assert c["meta"]["dataset"]["manifest_sha256"]
    for row in c["rounds"]:
        qs = [row[k] for k in ("p10", "p25", "p50", "p75", "p90")]
        assert qs == sorted(qs)


def test_target_income_is_flat_from_the_cut_off_round():
    from bloonsim.decision.income_curve import target_income

    c = _curve()
    by = _by_round()
    flat = int(c["meta"]["flat_from_round"])
    for r in (flat, flat + 1, 23, 30, 45):
        assert target_income(c, "p50", r) == pytest.approx(by[flat - 1]["p50"])
    assert target_income(c, "p25", 10) == pytest.approx(by[10]["p25"])
    assert target_income(c, "p75", 0) == pytest.approx(by[1]["p75"])
    with pytest.raises(ValueError):
        target_income(c, "p40", 5)


def test_builder_quantiles_alive_slots_and_modal_send():
    """Synthetic records: the sample at or before the round's start tick, a dead slot and a record without the
    round left out, numpy-linear quantiles, the modal send per round, the flat round from ``min_slots``."""
    from bloonsim.decision.income_curve import build_income_curve, eco_send, target_income

    recs = [
        {"rounds": [{"round": 1, "start": [100, 100]}, {"round": 2, "start": [200, 200]}],
         "series": {"0": [[50, 0, 250, 150], [150, 0, 260, 150], [250, 0, 300, 150]],
                    "1": [[50, 0, 250, 150], [150, 0, 280, 0]]},
         "sends": [{"r": 1, "bloonset": "RedGroup1"}, {"r": 1, "bloonset": "RedGroup1"},
                   {"r": 1, "bloonset": "BlueGroup1"}, {"r": 2, "bloonset": "BlueGroup1"}]},
        {"rounds": [{"round": 1, "start": [100, 100]}],
         "series": {"0": [[120, 0, 999, 150]], "1": [[0, 0, 270, 150]]}, "sends": []},
    ]
    c = build_income_curve(recs, min_slots=2, rounds=2, dataset={"dir": "x"})
    r1, r2 = c["rounds"]
    assert r1["n"] == 3 and r2["n"] == 1
    for q, k in ((0.1, "p10"), (0.25, "p25"), (0.5, "p50"), (0.75, "p75"), (0.9, "p90")):
        assert r1[k] == pytest.approx(float(np.quantile([250.0, 250.0, 270.0], q)), abs=0.005)
    assert r2["p50"] == 260.0
    assert c["meta"]["flat_from_round"] == 2 and c["meta"]["slots"] == 4 and c["meta"]["matches"] == 2
    assert target_income(c, "p50", 2) == r1["p50"]
    assert eco_send(c, 1) == "RedGroup1" and r1["eco_send_share"] == pytest.approx(2 / 3, abs=1e-4)
    assert eco_send(c, 2) == "BlueGroup1"


# ------------------------------------------------------------------------------------------------- the deficit

@pytest.mark.needs_game_data
def test_deficit_against_the_next_rounds_target(gd):
    from bloonsim.match.actions import SendBloons
    from bloonsim.players.scripted import _Pending

    by = _by_round()
    p, obs = _board(gd)  # round 9, income 299
    assert p._target_income(10) == pytest.approx(by[10]["p50"])  # 394.35
    assert p._eco_target_deficit(obs, 3.0) == math.ceil((by[10]["p50"] - 299.0) / 3.0) == 32
    # a send issued but not acknowledged yet: its income is not in the Observation, it counts
    p._pending.append(_Pending(SendBloons("YellowGroup1"), int(obs.tick), "send", cost=75.0))
    assert p._eco_target_deficit(obs, 3.0) == math.ceil((by[10]["p50"] - 302.0) / 3.0)
    p._pending.clear()
    assert p._eco_target_deficit(replace(obs, me=replace(obs.me, income=by[10]["p50"])), 3.0) == 0
    assert p._eco_target_deficit(replace(obs, me=replace(obs.me, income=None)), 3.0) is None
    assert p._eco_target_deficit(obs, None) is None
    # rounds past the cut-off read the last round before it
    flat = int(_curve()["meta"]["flat_from_round"])
    assert p._target_income(23) == p._target_income(30) == pytest.approx(by[flat - 1]["p50"])
    off, obs = _board(gd, keys=None)
    assert off._eco_target() is None and off._eco_target_deficit(obs, 3.0) is None


# ------------------------------------------------------------------------------------------------- the floor

@pytest.mark.needs_game_data
def test_licence_is_the_deficit_when_there_is_no_quota(gd):
    """Window on, no quota: the deficit (32 Yellow sends) is the licence, the per-decision limit (5) caps it; the
    window's first option is the send, gate ``eco/floor/target``; the sends count in the quota's send count."""
    _, target = _gates()
    p, obs = _board(gd)
    assert p._eco_quota_left(obs) is None
    n, rows = _floor(p, obs)
    assert n == 5 and rows == [(target, ["YellowGroup1"] * 5)]
    assert p._eco_quota_sent == 5 and p.spend_stats["eco_floor_target"] == 5


@pytest.mark.needs_game_data
def test_quota_first_then_the_deficit(gd):
    """A quota of 3 (0.3 x 10 rounds) below the deficit: the quota's 3 go out first (gate ``eco/floor/quota``),
    then the deficit's rest up to the per-decision limit (gate ``eco/floor/target``)."""
    floor, target = _gates()
    p, obs = _board(gd, spr=0.3)
    assert p._eco_quota_left(obs) == 3
    n, rows = _floor(p, obs)
    assert n == 5 and [g for g, _ in rows] == [floor, target]
    assert len(rows[0][1]) == 3 and rows[1][1] == ["YellowGroup1"] * 2
    assert p._eco_quota_left(obs) == 0


@pytest.mark.needs_game_data
def test_quota_alone_when_it_is_larger_or_the_income_is_on_target(gd):
    floor, _ = _gates()
    by = _by_round()
    # deficit 1 (income 2.35 below the target), quota 3: the quota is the licence
    p, obs = _board(gd, income=by[10]["p50"] - 2.35, spr=0.3)
    assert p._eco_target_deficit(obs, 3.0) == 1
    n, rows = _floor(p, obs)
    assert n == 3 and [g for g, _ in rows] == [floor]
    # at the target: deficit 0, the quota alone; without a quota no floor at all
    p, obs = _board(gd, income=by[10]["p50"], spr=0.3)
    n, rows = _floor(p, obs)
    assert n == 3 and [g for g, _ in rows] == [floor]
    p, obs = _board(gd, income=by[10]["p50"] + 50.0)
    assert _floor(p, obs) == (0, [])
    assert "eco_floor_target" not in p.spend_stats


@pytest.mark.needs_game_data
def test_licence_not_cash_the_deficit_stays(gd):
    """Cash for two Yellow sends: two go out, the deficit stays for the next decision."""
    p, obs = _board(gd, cash=160.0)
    n, rows = _floor(p, obs)
    assert n == 2
    assert p._eco_target_deficit(obs, 3.0) == 32  # the Observation has not seen them; _pending is the player's


@pytest.mark.needs_game_data
def test_window_off_builds_its_own_candidate_on_the_pros_send(gd):
    """The eco policy off: the floor's own ``EcoOneAction`` on the round's pro eco send (YellowGroup1 at round 9,
    unlocked, 0.04 per dollar >= 0.035) with gate ``eco/floor/target``; when the pro send fails the behaviour's
    ``min_eco_per_dollar`` the best income per dollar (BlueGroup1, 0.0405; menu order before PinkSpaced1)."""
    from bloonsim.decision.actions import EcoOneAction

    _, target = _gates()
    p, obs = _board(gd, window=False)
    c = p._candidates(obs, [], [])
    assert c.eco is None or not c.eco.bloonsets
    n, rows = _floor(p, obs)
    assert n == 5 and rows == [(target, ["YellowGroup1"] * 5)]
    p, obs = _board(gd, window=False, keys={**TARGET, "eco_choice.min_eco_per_dollar": 0.0401})
    assert p._eco_target_send(obs).bloonset == "BlueGroup1"
    from bloonsim.decision.actions import Actuation, PriorityArbiter
    from bloonsim.players.scripted import _Budget

    act = Actuation(p, _Budget(5000.0), [])
    c = p._candidates(obs, [], [])
    p._decision_out = act.out
    PriorityArbiter._eco_floor(obs, c, act)
    assert [type(ch.action) for ch in act.choices] == [EcoOneAction]
    ch = act.choices[0]
    assert ch.action.gate == target and ch.action.bloonsets == ("BlueGroup1",)
    assert [a.bloonset for a in ch.actions] == ["BlueGroup1"] * 5
    # nothing passes the ratio: no send, no floor
    p, obs = _board(gd, window=False, keys={**TARGET, "eco_choice.min_eco_per_dollar": 0.5})
    assert p._eco_target_send(obs) is None and _floor(p, obs) == (0, [])


@pytest.mark.needs_game_data
def test_target_floor_stands_down_on_field_danger_and_a_kill_order(gd):
    p, obs = _board(gd)
    p._danger_field_until = int(obs.tick) + 300
    assert _floor(p, obs) == (0, [])
    assert p.spend_stats["eco_floor_off_field"] == 1
    p, obs = _board(gd)
    assert _floor(p, obs, kill=object()) == (0, [])  # a kill order out (only its presence is read by the floor)
    assert p.spend_stats["eco_floor_off_order"] == 1


@pytest.mark.needs_game_data
def test_target_floor_runs_above_a_fix_hold(gd):
    """End to end through the spend decision (the meta config: one send per decision): round 18 with a held fix
    (cash = the fix's price), no quota: the target's send goes out first from the cash the hold would keep (the
    window's first option, PinkGroup1), rung 6 stays held; the deficit is still there at the next decision (a quota
    would be spent), so the floor sends again."""
    _, target = _gates()
    p, ms, obs = _H._setup(gd, 18, 0.0)
    price = p.knowledge.place_cost("Bloonchipper")
    p, ms, obs = _H._setup(gd, 18, price)
    p.behaviour = p.behaviour.with_params(TARGET)
    _H._bfb_threat(gd, p, obs, buy_in=212)
    assert p._need is not None
    out = p._spend(obs, [], [])
    res = p.last_arbitration
    assert res.fix == "hold" and res.eco_held == "fix"
    eco = [ch for ch in res.choices if ch.action.kind == "eco_send"]
    assert eco and all(ch.action.gate == target for ch in eco)
    sends = [q for q in out if q.kind == "send"]
    assert len(sends) == 1 and sends[0].action.bloonset == "PinkGroup1" and out[0] is sends[0]
    assert p.spend_stats["eco_floor_fix"] == 1 and p.spend_stats["eco_floor_target"] == 1
    assert p._eco_quota_left(obs) is None
    out = p._spend(replace(obs, tick=obs.tick + 6), [], [])
    assert [q.action.bloonset for q in out if q.kind == "send"] == ["PinkGroup1"]
    assert p.spend_stats["eco_floor_target"] == 2


@pytest.mark.needs_game_data
def test_champion_0_and_the_quota_floor_never_reach_the_target(gd):
    """Without the key the floor is today's: off for champion 0, the quota alone with ``eco.floor``."""
    floor, _ = _gates()
    p, obs = _board(gd, keys=None, spr=0.3)
    assert _floor(p, obs) == (0, [])
    p, obs = _board(gd, keys={"eco.floor": True}, spr=0.3)
    n, rows = _floor(p, obs)
    assert n == 3 and [g for g, _ in rows] == [floor] and "eco_floor_target" not in p.spend_stats
