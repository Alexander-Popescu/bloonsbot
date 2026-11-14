"""Eco projection and planners (``analysis.eco``) against hand computation and the engine."""

from __future__ import annotations

import pytest

from bloonsim.analysis import EcoAction, latest_safe_buy, max_cash_at, payout_ticks, project, project_state
from bloonsim.analysis.eco import eco_state

pytestmark = pytest.mark.needs_game_data


def _match_at_round_2(gd, config):
    from bloonsim.match.match import Match

    m = Match.new(config, gd)
    m.run_until(round_start=2)
    return m


def test_payout_ticks_match_hand_computation():
    # float32 accumulation of dt = 1/60 reaches 6.0 on the 360th tick (tick index 359)
    assert payout_ticks(0.0, 0, 1081) == [359, 719, 1079]
    assert payout_ticks(0.0, 0, 359) == []


def test_projection_matches_hand_computed_income(gd, config):
    from bloonsim.match.match import Match

    ms = Match.new(config, gd).state
    es = eco_state(ms, 0, gd)
    assert (es.cash, es.income, es.tick) == (650.0, 250.0, 0)
    # one RedGroup1 (25$, +1 eco) at tick 0, then 18 s: 650 - 25 + 3 x 251
    p = project(es, 1080, [EcoAction(0, 25.0, 1.0)])
    assert p.cash_end == 650 - 25 + 3 * 251 == 1378
    assert p.income_end == 251 and [t for t, _ in p.payouts] == [359, 719, 1079]
    assert p.cash_at(359) == 625 and p.cash_at(360) == 876


def test_projection_matches_engine_after_real_sends(gd, config):
    """Round 2 (sends unlocked): two RedGroup1 now, run 18 s in the engine, compare with the hand number."""
    from bloonsim.match.actions import SendBloons

    m = _match_at_round_2(gd, config)
    ms = m.state
    t0, cash0 = ms.tick, ms.players[0].cash
    p = project_state(ms, 0, 18.0, gd, actions=[EcoAction(t0, 25.0, 1.0), EcoAction(t0, 25.0, 1.0)], inflows=None)
    hand = cash0 - 50 + len(p.payouts) * 252
    assert len(p.payouts) == 3 and p.cash_end == hand
    f = m.fork()
    f.submit(0, [SendBloons("RedGroup1"), SendBloons("RedGroup1")])
    f.step(1080)
    assert f.state.players[0].cash == hand and f.state.players[0].income == 252


def test_max_cash_plan_is_exact_in_the_engine(gd, config):
    from bloonsim.analysis._core import prepare_fork
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.match import Match

    m = _match_at_round_2(gd, config)
    ms = m.state
    short = max_cash_at(ms, 0, 120.0, gd, inflows=None)
    assert short.sends == [] and short.gain == 0  # a 25$/+1 send needs 25 payouts (150 s) to pay back
    plan = max_cash_at(ms, 0, 300.0, gd, inflows=None, reserve=1000.0)
    assert plan.sends and plan.gain > 0 and plan.projection.min_margin >= 0
    f = Match.from_state(prepare_fork(ms, keep_alive=(0, 1)), gd)
    by_tick: dict[int, list] = {}
    for t, key, _, _ in plan.sends:
        by_tick.setdefault(t, []).append(SendBloons(key))
    for _ in range(plan.horizon_ticks):
        if f.tick in by_tick:
            f.submit(0, by_tick[f.tick])
        f.step()
    assert all(r.accepted for r in f.state.action_results if r.player == 0)
    assert f.state.players[0].cash == plan.cash_end
    assert f.state.players[0].income == plan.projection.income_end


def test_engine_inflows_capture_banana_farm(gd, scenario):
    from bloonsim.match.scenario import TowerSpec
    from bloonsim.players.scripted import GameKnowledge, SpotPlanner

    kn = GameKnowledge.from_game_data(gd, "park", "left", ("BananaFarm",))
    spot = SpotPlanner(kn.geometry).choose("BananaFarm", "farm", 0.0)
    ms = scenario(towers0=(TowerSpec("BananaFarm", spot[0], spot[1]),))
    from bloonsim.analysis import engine_inflows

    flows = engine_inflows(ms, 0, 40.0, gd)
    bananas = sum(f.cash for f in flows.inflows if f.label == "collectable")
    assert bananas > 0
    p = project_state(ms, 0, 40.0, gd)  # engine inflows by default
    assert p.cash_end == pytest.approx(flows.cash_end)


def test_latest_safe_buy_for_a_wizard_upgrade(gd, scenario, wizard_spot):
    from bloonsim.match.actions import UpgradeTower
    from bloonsim.match.scenario import TowerSpec

    ms = scenario(towers0=(TowerSpec("MonkeyApprentice", wizard_spot[0], wizard_spot[1]),), cash0=300.0)
    tid = next(iter(ms.sides[0].towers))
    rep = latest_safe_buy(ms, 0, actions=(UpgradeTower(tid, 0), UpgradeTower(tid, 1)), horizon_s=30.0, gd=gd,
                          inflows=None, workers=0)
    assert rep.cost == 450.0 and rep.threat_rush is not None and rep.method == "forks"
    assert rep.status == "ok" and rep.verified_held
    assert rep.affordable_tick <= rep.latest_tick < rep.threat_first_leak_tick
