"""Checkpoint reasoning (decision/checkpoints.py) and the R(t) eco hook (SearchConfig.checkpoint_reserve)."""

from __future__ import annotations

import pytest


def _short(gd, p0, p1, map_name="park", max_round=6):
    from bloonsim.decision.arena import loadout_towers
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    cfg = MatchConfig(map_name=map_name, seed=1, max_round=max_round,
                      loadouts=(Loadout(loadout_towers(p0)), Loadout(loadout_towers(p1))))
    m = Match.new(cfg, gd)
    for i, p in enumerate((p0, p1)):
        if hasattr(p, "bind_match"):
            p.bind_match(m, i)
    slots = (PlayerSlot(p0, 6), PlayerSlot(p1, 6))
    start_players(m, slots)
    while m.result is None:
        drive(m, slots, 600)
    return m


@pytest.mark.needs_game_data
def test_unlock_events_come_from_the_catalogue(gd):
    from bloonsim.decision.checkpoints import unlock_events

    ev = unlock_events(gd, 0, 24)
    # the calendar of docs/strategy/02 (pinks 4, regrow 8, leads 10, camo 12, ceramics 15, MOAB 18, BFB 20, ZOMG 22)
    assert "unlock:PinkSpaced1" in ev[4] and "regrow" in ev[8] and "unlock:LeadSpaced1" in ev[10]
    assert "camo" in ev[12] and "regrow" not in ev[12]
    assert "unlock:CeramicSpaced1" in ev[15] and "unlock:MOABSpaced1" in ev[18]
    assert "unlock:BFBSpaced1" in ev[20] and "unlock:ZOMGSpaced1" in ev[22]
    assert "unlock:ZebraGroup1" in ev[13]
    assert 14 not in ev and 16 not in ev  # nothing new on 14 and 16


@pytest.mark.needs_game_data
def test_max_cash_bound_bounds_the_eco_planner(gd):
    """The relaxed bound is never below what the greedy eco planner (a feasible plan) reaches."""
    from bloonsim.analysis.eco import best_eco_ratio, eco_variants, max_cash_at, max_cash_bound
    from bloonsim.analysis._core import secs_to_ticks
    from bloonsim.decision.arena import make_player

    m = _short(gd, make_player("meta", gd), make_player("meta", gd), max_round=7)
    ms = m.state
    p = ms.players[1]
    for horizon in (30.0, 120.0, 240.0):
        plan = max_cash_at(ms, 1, horizon, gd, inflows=None)
        ratio = best_eco_ratio(eco_variants(ms, 1, gd))
        b = max_cash_bound(p.cash, p.income, ms.tick, ms.tick + secs_to_ticks(horizon), ratio=ratio,
                           income_timer=p.income_timer)
        assert b.cash >= plan.cash_end - 1e-6, (horizon, b, plan.cash_end)
    flat = max_cash_bound(100.0, 250.0, 0, 3600, ratio=0.0)
    assert flat.cash == pytest.approx(100.0 + 250.0 * 10) and flat.invested == 0.0  # 10 payouts in a minute


def test_reserve_at_counts_our_income_until_the_deadline():
    from bloonsim.decision.checkpoints import Checkpoint, reserve_at

    pays = [359 + 360 * k for k in range(100)]
    cp = Checkpoint(round=13, tick=5000, earliest_tick=4000, reasons=("unlock:LeadGroup1",), opp_cash_hi=4000.0,
                    opp_income_hi=500.0, rush=None, held=False, needs=2, reserve=2000.0, buy_by_tick=4000)
    n = sum(1 for p in pays if 1000 <= p < 4000)
    assert reserve_at([cp], 1000, 100.0, pays) == pytest.approx(2000.0 - 100.0 * n)
    assert reserve_at([cp], 1000, 1000.0, pays) == 0.0
    assert reserve_at([cp], 4001, 0.0, pays) == 0.0  # deadline passed


@pytest.mark.needs_game_data
def test_reserve_schedule_from_a_live_belief(gd):
    from bloonsim.decision.arena import make_player
    from bloonsim.decision.checkpoints import BotPlan, reserve_schedule

    me = make_player("search:off", gd)
    m = _short(gd, me, make_player("meta", gd), max_round=9)
    b = me.model
    cps = reserve_schedule(b, BotPlan(cash=0.0, income=0.0), horizon_rounds=6, max_checkpoints=6)
    assert cps and all(cp.round > b.round for cp in cps)
    assert [cp.round for cp in cps] == sorted(cp.round for cp in cps)
    assert all(cp.reasons and cp.opp_cash_hi >= b.cash().hi - 1e-6 for cp in cps)
    assert all(cp.earliest_tick <= cp.tick for cp in cps)
    assert any(cp.rush is not None for cp in cps)
    # with forks: an empty plan either holds (needs 0) or cannot be fixed by the plan (needs 1)
    ev = reserve_schedule(b, BotPlan(cash=0.0, income=0.0), state=me._belief(), evaluate=True, max_checkpoints=1)
    assert ev[0].held is not None and ev[0].needs in (0, 1) and ev[0].detail


@pytest.mark.slow
@pytest.mark.needs_game_data
def test_banking_opponent_breaks_the_base_plan_without_the_reserve_and_not_with_it(gd):
    """Roadmap B2: the checkpoint banker (eco until 9, banks for a boosted regrow-zebra all-out on 13) breaks the
    base plan on shipwreck; with the checkpoint reserve R(t) the same plan keeps the cash for the defence the
    checkpoints need, buys it (checkpoint fix needs) before the all-out and loses no life to it.

    The base plan is ``ScriptedBasePlayer`` on preset ``off``: the base script with its power reflexes, a checkpoint
    need bought at once (the player of the planner's line under evaluation, ``planner.line_player``, with
    ``checkpoint_reserve``). Until ``dec-inside-out`` (bf0ade2) this test used ``search:off``, which was the same
    script; since then the decision player has no scripted reflexes and, without the vulnerability finder's reaction
    policy (preset ``off``: no thinks), no powers at all (DESIGN "The spend decision"), and the boosted all-out kills
    it on round 14 with or without R(t) (bisected 2026-10-21, branch ``dec-b2-fix``; with the scripted Tower Boost /
    Red Hot Spikes reflexes added back it survives with R(t)). Measured 2026-10-21: 45 lives left without R(t), 150
    with it."""
    from bloonsim.decision.arena import make_player
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import ScriptedBasePlayer

    base = ScriptedBasePlayer(preset("off"), gd=gd)
    m0 = _short(gd, base, make_player("checkpoint_banker", gd), map_name="shipwreck", max_round=17)
    lives0 = m0.state.players[0].lives
    assert m0.result.winner == 1 or lives0 <= 50, (m0.result, lives0)  # the all-out takes 100+ lives (or all)
    assert not any("checkpoint" in o for o in base.orders)

    guarded = ScriptedBasePlayer(preset("off,checkpoint_reserve=1"), gd=gd)
    m1 = _short(gd, guarded, make_player("checkpoint_banker", gd), map_name="shipwreck", max_round=17)
    lives1 = m1.state.players[0].lives
    assert m1.result.reason == "limit" and lives1 >= 140, (m1.result, lives1)
    # R(t) at work: checkpoint fix needs, bought with the cash eco did not spend
    bought = [r for r in guarded.option_log if r["kind"] == "fix" and r["key"].startswith("fix:checkpoint:")
              and r["event"] == "end" and (r["cost"] or 0.0) > 0.0]
    assert sum(r["cost"] for r in bought if r["round"] <= 13) >= 2000.0, bought  # before the round-14 all-out
    print("without reserve:", m0.result, lives0, "with:", m1.result, lives1,
          [(r["tick"], r["key"], r["cost"]) for r in bought])
