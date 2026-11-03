"""[dec-fork-horizon] The fix search ranks the candidates that do not hold by the lives they save
(``vulnfinder.fix_with_reactions`` ``past_break_ticks``, ``VulnForker.past_break_ticks``).

E10 match 1 (``game_data/live_sessions/e10_match1``), threat@2652: an empty board, $2,400, every plan broken at 19
lives (tolerance 8 + allowance 10 + 1) under no purchase and under every candidate, because a fork stops at the break;
``fix_with_reactions`` then dropped every candidate as "not held and no better than none" (38 vs 38 over the two worst
plans): no fix. Now the grid's forks run on past the break (at most ``FIX_PAST_BREAK_TICKS``), the no-purchase column
is re-forked the same way, and each plan is compared at one tick.

The position: the match's loadouts on patch, round 2, our board empty, $2,400 / $1,150, 130 lives; the two worst plans
40 x / 34 x RedGroup1 all-out (the opponent's rush of the match), the new-tower candidates of the match's fork rows
(``test_empty_board.SPOTS``). It reproduces threat@2652's table exactly at ``past_break_ticks=0``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

pytestmark = pytest.mark.needs_game_data

ME = 0
PLANS = ("40xRedGroup1|allout", "34xRedGroup1|allout")
COST = {"SniperMonkey": 350.0, "SpikeFactory": 500.0, "BombTower": 550.0}
_CACHE: dict = {}


def _position(gd):
    """(state, report, policy, candidates) of the threat@2652 position (built once)."""
    if "pos" in _CACHE:
        return _CACHE["pos"]
    import test_empty_board as te

    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities
    from bloonsim.match.actions import PlaceTower
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="patch", loadouts=(Loadout(te.US), Loadout(te.THEM)), seed=1)
    sc = Scenario(config=cfg, round=2, time_into_round=0.0,
                  players=(PlayerSpec(cash=2400.0, income=250.0, lives=130),
                           PlayerSpec(cash=1150.0, income=250.0, lives=150)), natural_waves="none")
    ms = build_state(sc, gd)
    plans = [p for p in lattice_for_state(ms, 1 - ME, gd, cash=1150.0, max_variants=6, max_pairs=0,
                                          spacing_options="allout").plans(40) if p.key in PLANS]
    assert sorted(p.key for p in plans) == sorted(PLANS)
    pol = ReactionPolicy(gd, ME, ReactionConfig())
    rep = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=20, max_ticks=None), gd=gd, opp_cash=1150.0,
                               tolerance=8, next_decision=ms.tick, period=6, start_offsets=(0,))
    cands = [DefenceCandidate(actions=(PlaceTower(t, x, y),), cost=COST[t], label=f"new:{t[:8]}")
             for t, (x, y) in te.SPOTS.items()]
    _CACHE["pos"] = (ms, rep, pol, cands)
    return _CACHE["pos"]


def _fix(gd, past, **kw):
    from bloonsim.decision.vulnfinder import fix_with_reactions

    ms, rep, pol, cands = _position(gd)
    return fix_with_reactions(ms, ME, rep, pol, cands, gd=gd, opp_cash=1150.0, threats=2, next_decision=ms.tick,
                              period=6, max_forks=14, past_break_ticks=past, **kw)


def test_match1_position_reproduces_the_tie(gd):
    """The report: both plans broken at exactly 19 lives (allowance 10 from the baseline, tolerance 8), the forks
    stopping at the break; ``past_break_ticks=0`` is the rule before: every candidate 38 = none's 38, no fix (the
    decision log's threat@2652: none 19, every buy:new:<tower> 19 on every plan)."""
    _ms, rep, _pol, _cands = _position(gd)
    assert rep.baseline_lost == 10 and rep.tolerance == 8
    assert [(v.verdict, (v.outcome or v.base).lives_lost) for v in rep.failing] == [("broken", 19), ("broken", 19)]
    fix = _fix(gd, 0)
    assert fix.choice is None and fix.baseline_lost == 38
    assert fix.table == [("new:SniperMo", 350.0, False, 38), ("new:SpikeFac", 500.0, False, 38),
                         ("new:BombTowe", 550.0, False, 38)]


def test_match1_position_fork_ranking_finds_the_bomb(gd):
    """Past the break: no purchase and the Sniper / Spike Factory die on both plans (130 lives + the death
    penalty), the Bomb Tower survives both: it is the fix (not a hold), chosen by the fork ranking alone."""
    from bloonsim.decision.search import DEATH_PENALTY
    from bloonsim.decision.vulnfinder import FIX_PAST_BREAK_TICKS

    assert FIX_PAST_BREAK_TICKS == 1200
    fix = _fix(gd, None)
    assert fix.choice is not None and fix.choice.label == "new:BombTowe" and not fix.held_all
    rows = {label: lost for label, _cost, _held, lost in fix.table}
    assert fix.baseline_lost == 2 * (130 + DEATH_PENALTY)
    assert rows["new:SniperMo"] == rows["new:SpikeFac"] == fix.baseline_lost
    assert rows["new:BombTowe"] == fix.lives_lost < 2 * 130
    assert not any(held for _l, _c, held, _x in fix.table)


def test_match1_fix_reaches_the_need_without_the_empty_board_rule(gd):
    """The fork ranking's answer through the threat think with ``threat.empty_board`` off (the planted think of
    ``test_empty_board``): before, "no fix" and no need; now the Bomb is bought (a fix need, due now)."""
    import test_empty_board as te

    _ms, _rep, _pol, cands = _position(gd)
    outs = {}
    for past in (0, None):
        p, obs = te._setup(gd, 2400.0)
        p.behaviour = p.behaviour.with_params({"threat.empty_board": False})
        rep = te._report(gd, int(obs.tick))
        outs[past] = (te._decide(gd, p, obs, rep, _fix(gd, past), cands), p._need)
    assert outs[0][0].endswith("-> no fix [classes preempt:10]") and outs[0][1] is None
    out, need = outs[None]
    assert "-> fix new:BombTowe $550 held=False [classes preempt:10]" in out, out
    assert "empty-board" not in out and need is not None and need.cand.label == "new:BombTowe"


def test_past_break_fork_keeps_the_verdict(gd):
    """One grid fork with and without the past-break run: the same verdict ("broken"), the same lives at the break;
    past it the fork records every leak (``lost_by`` at the break tick is the break's loss), runs at most
    ``past_break_ticks`` more and says so in its note; the report's forks (``past_break_ticks`` 0) are unchanged."""
    from bloonsim.decision.vulnfinder import VulnForker, lost_by, shift_plan

    ms, rep, pol, _cands = _position(gd)
    v = rep.failing[0]
    o0 = v.outcome or v.base
    plan = shift_plan(v.plan, o0.offset)
    outs = []
    for past in (0, 200):  # 200: alive at the cut (no purchase dies within FIX_PAST_BREAK_TICKS)
        vf = VulnForker(ms, ME, gd, sim_s=15.0, attacker_cash=1150.0, tolerance=8, next_decision=ms.tick, period=6)
        vf.allowance = rep.baseline_lost
        vf.past_break_ticks = past
        try:
            outs.append(vf.run_vuln(plan, pol.fork_copy(), set_key="none"))
        finally:
            vf.close()
    a, b = outs
    assert (a.verdict, a.lives_lost, a.end_tick, a.horizon_cut) == (o0.verdict, o0.lives_lost, o0.end_tick, False)
    assert b.verdict == "broken" and b.lives_lost > a.lives_lost and b.leaks and "past the break: 19 lives" in b.note
    assert b.end_tick == a.end_tick + 200 and b.horizon_cut
    assert lost_by(b, a.end_tick) == a.lives_lost and lost_by(b, b.end_tick + 1) == b.lives_lost


def test_holding_position_unchanged(gd):
    """A position whose fix holds (the B3 farms board of ``test_queries``: a Bloonchipper upgrade holds the broken
    plan): the same FixReport with the knob on and off, and the FIX query forks the grid only (the no-purchase
    column is consumed only when nothing held)."""
    import test_queries as tq

    from bloonsim.decision.queries import Budget, Query, QuerySpec
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities, fix_with_reactions

    ms = tq._b3(gd, "farms")
    plans = tq._hold_plans(gd, ms, cash=1100.0, n=6)
    pol = tq._policy(gd)
    rep = find_vulnerabilities(ms, tq.ME, plans, pol, VulnBudget(max_forks=40, max_ticks=None), gd=gd,
                               opp_cash=1100.0, tolerance=0, next_decision=ms.tick, period=tq.PERIOD,
                               start_offsets=(0,))
    assert any(v.verdict == "broken" for v in rep.failing)
    cands = tq._upgrade_candidates(gd, ms, n=4)
    fkw = dict(opp_cash=1100.0, threats=2, sim_s=15.0, next_decision=ms.tick, period=tq.PERIOD)
    old = fix_with_reactions(ms, tq.ME, rep, pol, cands, gd=gd, max_forks=14, past_break_ticks=0, **fkw)
    new = fix_with_reactions(ms, tq.ME, rep, pol, cands, gd=gd, max_forks=14, **fkw)
    assert new.held_all and new.choice is not None
    assert (new.choice.label, new.held_all, new.lives_lost, new.baseline_lost, new.table) == (
        old.choice.label, old.held_all, old.lives_lost, old.baseline_lost, old.table)
    q = Query.run(ms, QuerySpec("FIX", dict(me=tq.ME, report=rep, policy=pol, candidates=cands, **fkw),
                                Budget(14, None), query_id="FIX@t"), gd=gd)
    n_worst = min(2, sum(1 for v in rep.failing if v.verdict != "error"))
    assert q.forks == len(new.table) * n_worst and q.answer.table == new.table


def test_no_purchase_column_runs_past_the_break_in_the_query(gd):
    """The FIX query of the match-1 position: the grid plus the no-purchase column (``<armed>|-``), both past the
    break; the answer equals the direct call."""
    from bloonsim.decision.queries import Budget, Query, QuerySpec
    from bloonsim.decision.vulnfinder import NO_FIX_LABEL

    ms, rep, pol, cands = _position(gd)
    fkw = dict(opp_cash=1150.0, threats=2, next_decision=ms.tick, period=6)
    q = Query.run(ms, QuerySpec("FIX", dict(me=ME, report=rep, policy=pol, candidates=cands, **fkw),
                                Budget(14, None), query_id="FIX@2652"), gd=gd)
    ref = _fix(gd, None)
    assert (q.answer.choice.label, q.answer.table, q.answer.baseline_lost) == (ref.choice.label, ref.table,
                                                                               ref.baseline_lost)
    sets = [r.question["reaction_set"] for r in q.fork_records]
    assert q.forks == len(sets) == 2 * (len(cands) + 1)
    assert sets.count(rep.armed_key + "|" + NO_FIX_LABEL) == 2


def test_deferred_pool_forks_ship_the_knob(gd):
    """Deterministic mode: a deferred think's FIX search runs its forks on the pool (``ForkPool``, 2 workers): the
    forkers' ``past_break_ticks`` is set before their sessions open, so it ships with the forker (recipe attributes)
    and the workers' records equal the in-process ones; the knob is fixed per call (not read while the grid runs:
    changing the module default after the call does not change its answer)."""
    from bloonsim.decision import vulnfinder
    from bloonsim.decision.forkpool import ForkPool

    ref = _fix(gd, None)
    with ForkPool(gd, 2) as pool:
        got = _fix(gd, None, executor=pool)
    assert (got.choice.label, got.held_all, got.lives_lost, got.baseline_lost, got.table) == (
        ref.choice.label, ref.held_all, ref.lives_lost, ref.baseline_lost, ref.table)
    explicit = _fix(gd, vulnfinder.FIX_PAST_BREAK_TICKS)
    old = vulnfinder.FIX_PAST_BREAK_TICKS
    try:
        vulnfinder.FIX_PAST_BREAK_TICKS = 0
        assert _fix(gd, None).choice is None  # the module default is read at the call
        again = _fix(gd, old)
    finally:
        vulnfinder.FIX_PAST_BREAK_TICKS = old
    assert explicit.table == again.table == ref.table
