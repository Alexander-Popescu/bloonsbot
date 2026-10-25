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


# ------------------------------------------------------------------------------------------------------------------
# [pro-priors] the recorded rush timing in the schedule (pro-data design section 4.3), behind priors=None
# ------------------------------------------------------------------------------------------------------------------

FAMS = ("RBG", "YP", "BWZ", "Lead", "Rainbow", "Ceramic", "Blimp")


class _HotRound:
    """A stub OpponentPriors: every rush family's mass on round ``hot`` (``p_rush`` none 0 there), none = 1 on every
    other round; ``send_timing`` (optional) as in tables.json."""

    def __init__(self, hot=13, fam=None, send_timing=None):
        self.hot, self.fam, self.calls = hot, fam, []
        if send_timing is not None:
            self.send_timing = send_timing

    def p_rush(self, round_, income=None, cash=None):
        self.calls.append((round_, income, cash))
        if round_ != self.hot:
            return {"none": 1.0, **{f: 0.0 for f in FAMS}}
        if self.fam is not None:
            return {"none": 0.0, **{f: float(f == self.fam) for f in FAMS}}
        return {"none": 0.0, **{f: 1.0 / len(FAMS) for f in FAMS}}


class _Stub:
    """An executor that records the fork jobs and reports every rush held."""

    def __init__(self):
        self.jobs = []

    def run(self, st, gd, rolls):
        from types import SimpleNamespace

        self.jobs += [r.job for r in rolls]
        return [SimpleNamespace(dead={0: False, 1: False}, lives_lost={0: 0, 1: 0}, resolved=True) for _ in rolls]


def _planted(gd):
    """The round-8 belief of test_bounds.snapshots (the park line vs meta, native engine)."""
    from bloonsim import fast

    if fast.extension_problem() is not None:
        pytest.skip("C++ extension not built")
    import test_bounds as tb

    rnd, b, _ = tb.snapshots(gd, "park")[1]
    assert rnd == 8
    return b


def _fresh_state(gd):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import new_state

    lo = Loadout(("DartMonkey", "TackTower", "BananaFarm"))
    return new_state(MatchConfig(map_name="park", loadouts=(lo, lo), seed=1), gd)


@pytest.mark.needs_game_data
def test_strongest_rushes_prior_orders_the_first_family(gd):
    from bloonsim.decision.checkpoints import strongest_rushes
    from bloonsim.trace.dataset_tables import family_of

    today = strongest_rushes(gd, 13, 3000.0, top=3)
    assert strongest_rushes(gd, 13, 3000.0, top=3, p_rush=None) == today
    # equal mass on every family: p x rbe orders as rbe does
    flat = {"none": 0.2, **{f: 0.1 for f in FAMS}}
    assert strongest_rushes(gd, 13, 3000.0, top=3, p_rush=flat)[0] == today[0]
    # every rush of the record is an RBG one: the largest-RBE Red / Blue / Green family leads instead
    rbg = strongest_rushes(gd, 13, 3000.0, top=1, p_rush={"none": 0.5, "RBG": 0.5})
    assert rbg[0] != today[0] and rbg[0].rbe <= today[0].rbe
    from bloonsim.analysis.sends import catalogue_for_round

    bloon = {v.bloonset: v.bloon for v in catalogue_for_round(gd, 13)}
    assert family_of(bloon[rbg[0].bloonset]) == "RBG" and family_of(bloon[today[0].bloonset]) != "RBG"
    best = max((min(60, int(3000.0 // v.cost)) * v.rbe, v.key) for v in catalogue_for_round(gd, 13)
               if v.unlocked and v.cost > 0 and family_of(v.bloon) == "RBG" and int(3000.0 // v.cost) > 0)
    assert rbg[0].rbe == best[0]


@pytest.mark.needs_game_data
def test_reserve_schedule_without_priors_is_todays_and_a_round13_prior_picks_13_first(gd):
    """The planted belief (round 8, horizon 6): without priors the schedule is today's (the first candidates in time,
    a prefix-stable, time-ordered list, identical with priors=None); a prior that puts all rush mass on round 13
    keeps round 13 alone and first (the other rounds: P(none) = 1 > 0.95, no fork budget) and orders its
    rushes by p x rbe."""
    from bloonsim.decision.bounds import OpponentCashModel
    from bloonsim.decision.checkpoints import PRIOR_NEVER_RUSH, BotPlan, expected_threat, reserve_schedule

    b = _planted(gd)
    plan = BotPlan(cash=0.0, income=0.0)
    for cm in (None, OpponentCashModel.preset("lenient")):
        six = reserve_schedule(b, plan, horizon_rounds=6, max_checkpoints=6, cash_model=cm)
        assert reserve_schedule(b, plan, horizon_rounds=6, max_checkpoints=6, cash_model=cm, priors=None) == six
        three = reserve_schedule(b, plan, horizon_rounds=6, max_checkpoints=3, cash_model=cm)
        assert three == six[:3] and [c.round for c in six] == sorted(c.round for c in six)
        assert 13 in [c.round for c in six] and six[0].round < 13  # round 13 is a candidate, not the first in time
        pri = _HotRound(13)
        hot = reserve_schedule(b, plan, horizon_rounds=6, max_checkpoints=3, cash_model=cm, priors=pri)
        assert [c.round for c in hot] == [13]
        ref = next(c for c in six if c.round == 13)
        assert (hot[0].reasons, hot[0].opp_cash_hi, hot[0].tick, hot[0].earliest_tick) == \
               (ref.reasons, ref.opp_cash_hi, ref.tick, ref.earliest_tick)
        assert {r for r, _, _ in pri.calls} == {c.round for c in six}  # every candidate asked, at its own cash
        assert all(c == ref.opp_cash_hi for r, _, c in pri.calls if r == 13)
        # all mass on the BWZ family: round 13's first rush is a Black / White / Zebra one
        bwz = reserve_schedule(b, plan, horizon_rounds=6, max_checkpoints=1, cash_model=cm,
                               priors=_HotRound(13, fam="BWZ"))
        assert bwz[0].round == 13 and bwz[0].rush.bloonset.startswith(("Black", "White", "Zebra"))
        assert expected_threat(gd, 13, ref.opp_cash_hi, {"none": 1.0}) == 0.0
    assert PRIOR_NEVER_RUSH == 0.95


@pytest.mark.needs_game_data
def test_first_dt_moves_the_fork_send_tick_only_with_priors(gd):
    """``_evaluate``'s built-in fork sends the rush at the fork's start without priors and p25 of the recorded first
    send's dt (the map's cell, else "*") after it with them; the deadline stays the earliest round start."""
    from types import SimpleNamespace

    from bloonsim.decision.checkpoints import BotPlan, Checkpoint, RushFamily, _evaluate, prior_send_delay, \
        reserve_schedule

    st = _fresh_state(gd)
    fam = RushFamily("ZebraGroup1", False, False, 4, 400.0, 100, False)
    cp = Checkpoint(round=13, tick=9000, earliest_tick=8000, reasons=("unlock:ZebraGroup1",), opp_cash_hi=400.0,
                    opp_income_hi=300.0, rush=fam, rushes=(fam,), buy_by_tick=8000)
    bel = SimpleNamespace(me=0, gd=gd)
    for delay in (0, 240):
        ex = _Stub()
        out = _evaluate(cp, bel, BotPlan(cash=0.0, income=0.0), st, ex, 0.3, 15.0, send_delay_ticks=delay)
        assert out.held and [j.start_tick_offset for j in ex.jobs] == [delay] and out.buy_by_tick == 8000
    table = {"park": {"13": {"first_dt": {"p25": 240.4, "p50": 600.0}}}, "*": {"12": {"first_dt": {"p25": -30.0}},
                                                                             "14": {"first_dt": {"p25": 90.0}}}}
    pri = _HotRound(13, send_timing=table)
    assert prior_send_delay(pri, "park", 13) == 240 and prior_send_delay(pri, "park", 14) == 90
    assert prior_send_delay(pri, "park", 12) == 0 and prior_send_delay(pri, "park", 15) == 0  # clamped / missing
    assert prior_send_delay(_HotRound(13), "park", 13) == 0  # no send_timing: today's start
    assert prior_send_delay(SimpleNamespace(data={"send_timing": table}), "cards", 14) == 90
    # through the schedule on the planted belief: the same checkpoint, the fork sent 240 ticks in only with priors
    b = _planted(gd)
    plan = BotPlan(cash=0.0, income=0.0)
    ex0, ex1 = _Stub(), _Stub()
    plain = reserve_schedule(b, plan, state=st, evaluate=True, executor=ex0, max_checkpoints=6)
    hot = reserve_schedule(b, plan, state=st, evaluate=True, executor=ex1, max_checkpoints=6, priors=pri)
    assert ex0.jobs and all(j.start_tick_offset == 0 for j in ex0.jobs)
    assert [c.round for c in hot] == [13] and ex1.jobs and all(j.start_tick_offset == 240 for j in ex1.jobs)
    assert hot[0].buy_by_tick == next(c for c in plain if c.round == 13).buy_by_tick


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
