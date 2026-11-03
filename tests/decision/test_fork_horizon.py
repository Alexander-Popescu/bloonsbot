"""[dec-fork-horizon] The fix search ranks the candidates that do not hold by the lives they save
(``vulnfinder.fix_with_reactions`` ``past_break_ticks``, ``VulnForker.past_break_ticks``).

E10 match 1 (``game_data/live_sessions/e10_match1``), threat@2652: an empty board, $2,400, every plan broken at 19
lives (tolerance 8 + allowance 10 + 1) under no purchase and under every candidate, because a fork stops at the break;
``fix_with_reactions`` then dropped every candidate as "not held and no better than none" (38 vs 38 over the two worst
plans): no fix. With the behaviour key ``threat.fork_past_break_ticks`` (``pro.json``: 1200; absent = 0 = the rule
before, ``FIX_PAST_BREAK_TICKS``), the grid's forks run on past the break, the no-purchase column is re-forked the
same way, and each plan is compared at one tick. The key is frozen at the threat think's prep (``extra``).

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
KEY = "threat.fork_past_break_ticks"
_CACHE: dict = {}


def _pro_ticks() -> int:
    """The key as the live bot's behaviour sets it (``pro.json``)."""
    from bloonsim.decision.behaviour import load_behaviour

    return int(load_behaviour("pro").get(KEY))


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
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.decision.search import DEATH_PENALTY
    from bloonsim.decision.vulnfinder import FIX_PAST_BREAK_TICKS

    # the module default keeps the rule before (champion 0, every fixture); the live bot's behaviour sets the key
    assert FIX_PAST_BREAK_TICKS == 0 and load_behaviour("default").get(KEY) is None and _pro_ticks() == 1200
    assert _fix(gd, None).table == _fix(gd, 0).table
    fix = _fix(gd, _pro_ticks())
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
    for past in (0, _pro_ticks()):
        p, obs = te._setup(gd, 2400.0)
        p.behaviour = p.behaviour.with_params({"threat.empty_board": False})
        rep = te._report(gd, int(obs.tick))
        outs[past] = (te._decide(gd, p, obs, rep, _fix(gd, past), cands), p._need)
    assert outs[0][0].endswith("-> no fix [classes preempt:10]") and outs[0][1] is None
    out, need = outs[_pro_ticks()]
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
    new = fix_with_reactions(ms, tq.ME, rep, pol, cands, gd=gd, max_forks=14, past_break_ticks=_pro_ticks(), **fkw)
    assert new.held_all and new.choice is not None
    assert (new.choice.label, new.held_all, new.lives_lost, new.baseline_lost, new.table) == (
        old.choice.label, old.held_all, old.lives_lost, old.baseline_lost, old.table)
    q = Query.run(ms, QuerySpec("FIX", dict(me=tq.ME, report=rep, policy=pol, candidates=cands,
                                            past_break_ticks=_pro_ticks(), **fkw),
                                Budget(14, None), query_id="FIX@t"), gd=gd)
    n_worst = min(2, sum(1 for v in rep.failing if v.verdict != "error"))
    assert q.forks == len(new.table) * n_worst and q.answer.table == new.table


def test_no_purchase_column_runs_past_the_break_in_the_query(gd):
    """The FIX query of the match-1 position: the grid plus the no-purchase column (``<armed>|-``), both past the
    break; the answer equals the direct call."""
    from bloonsim.decision.queries import Budget, Query, QuerySpec
    from bloonsim.decision.vulnfinder import NO_FIX_LABEL

    ms, rep, pol, cands = _position(gd)
    fkw = dict(opp_cash=1150.0, threats=2, next_decision=ms.tick, period=6, past_break_ticks=_pro_ticks())
    q = Query.run(ms, QuerySpec("FIX", dict(me=ME, report=rep, policy=pol, candidates=cands, **fkw),
                                Budget(14, None), query_id="FIX@2652"), gd=gd)
    ref = _fix(gd, _pro_ticks())
    assert (q.answer.choice.label, q.answer.table, q.answer.baseline_lost) == (ref.choice.label, ref.table,
                                                                               ref.baseline_lost)
    sets = [r.question["reaction_set"] for r in q.fork_records]
    assert q.forks == len(sets) == 2 * (len(cands) + 1)
    assert sets.count(rep.armed_key + "|" + NO_FIX_LABEL) == 2


def test_pool_forks_ship_the_knob(gd):
    """The FIX search's forks on a pool (``ForkPool``, 2 workers): the forkers' ``past_break_ticks`` is set before
    their sessions open, so it ships with the forker (recipe attributes) and the workers' records equal the
    in-process ones."""
    from bloonsim.decision.forkpool import ForkPool

    ref = _fix(gd, _pro_ticks())
    with ForkPool(gd, 2) as pool:
        got = _fix(gd, _pro_ticks(), executor=pool)
    assert (got.choice.label, got.held_all, got.lives_lost, got.baseline_lost, got.table) == (
        ref.choice.label, ref.held_all, ref.lives_lost, ref.baseline_lost, ref.table)


def test_deferred_prep_freezes_the_key(gd):
    """Deterministic mode (``think_mode=deferred``): ``_prep_threat`` freezes ``threat.fork_past_break_ticks`` in
    the think's ``extra``; the run stage reads only that (a behaviour changed after prep does not reach the FIX
    query), and passes it in the FIX params; a behaviour without the key (champion 0) freezes 0 and the FIX params
    carry no ``past_break_ticks`` (the query's default, the rule before). The B3 base board, THREAT / FIX planted
    (the match-1 report is the failing THREAT answer)."""
    import test_queries as tq

    from bloonsim.decision import thinks
    from bloonsim.decision.search import FixReport

    _ms, rep, _pol, _cands = _position(gd)
    seen = {}
    for name in ("key", "none"):
        p, _m, obs = tq._bound_player(gd, tq._b3(gd, "base"), spec="default,think_mode=deferred,threat_start_offsets=0,"
                                                                  "vuln_forks=4,vuln_fix_forks=4")
        assert p._deferred and p.behaviour.get(KEY) is None
        if name == "key":  # the pro behaviour's value on champion 0's other keys (no threat classes)
            p.behaviour = p.behaviour.with_params({KEY: _pro_ticks()})
        _tk, inp = p._prep_threat(obs, None, False)
        assert inp.extra["past_break_ticks"] == (_pro_ticks() if name == "key" else 0)
        assert inp.extra["cands"], "the B3 base board has defence candidates"
        p.behaviour = p.behaviour.with_params({KEY: 7})  # after prep: never read by the run
        calls = []

        def fake_query(ctx, kind, state, params, budget=None, **kw):
            calls.append((kind, dict(params)))
            if kind == "FIX":
                return type("Q", (), {"answer": FixReport(choice=None, held_all=False, lives_lost=0,
                                                          baseline_lost=0, table=[])})()
            return type("Q", (), {"answer": rep})()

        orig = thinks.run_query
        thinks.run_query = fake_query
        try:
            thinks.run_threat(inp, None, thinks.ThinkContext(gd=gd, behaviour=p.behaviour, forks=None))
        finally:
            thinks.run_query = orig
        fix = [params for kind, params in calls if kind == "FIX"]
        assert len(fix) == 1, [k for k, _ in calls]
        seen[name] = fix[0].get("past_break_ticks")
    assert seen == {"key": _pro_ticks(), "none": None}


def test_cycle_budget_counts_the_no_purchase_column(gd):
    """The threat think's cycle spend of the FIX search (``thinks.run_threat``, ``("fix", forks, 0)``): the grid
    (``len(table) x worst plans``) plus, with the key on, the no-purchase column's forks (``<armed>|-``, forked
    outside ``max_forks`` when no candidate held: 2 more on the match-1 position) = every fork the FIX query ran;
    with the key off the count is the grid's, as before. The match-1 FIX queries run for real; the think around them
    is the deferred B3 think of :func:`test_deferred_prep_freezes_the_key` with THREAT answering the match-1 report."""
    import test_queries as tq

    from bloonsim.decision import thinks
    from bloonsim.decision.queries import Budget, Query, QuerySpec

    ms, rep, pol, cands = _position(gd)
    fixq = {}
    for name, past in (("key", _pro_ticks()), ("none", 0)):
        fkw = dict(opp_cash=1150.0, threats=2, next_decision=ms.tick, period=6, past_break_ticks=past)
        fixq[name] = Query.run(ms, QuerySpec("FIX", dict(me=ME, report=rep, policy=pol, candidates=cands, **fkw),
                                             Budget(14, None), query_id="FIX@2652"), gd=gd)
    assert thinks.no_purchase_forks(fixq["key"]) == 2 and thinks.no_purchase_forks(fixq["none"]) == 0
    spent = {}
    for name in ("key", "none"):
        p, _m, obs = tq._bound_player(gd, tq._b3(gd, "base"), spec="default,think_mode=deferred,threat_start_offsets=0,"
                                                                  "vuln_forks=4,vuln_fix_forks=4")
        if name == "key":
            p.behaviour = p.behaviour.with_params({KEY: _pro_ticks()})
        _tk, inp = p._prep_threat(obs, None, False)

        def fake_query(ctx, kind, state, params, budget=None, _q=fixq[name], **kw):
            return _q if kind == "FIX" else type("Q", (), {"answer": rep})()

        orig = thinks.run_query
        thinks.run_query = fake_query
        try:
            out = thinks.run_threat(inp, None, thinks.ThinkContext(gd=gd, behaviour=p.behaviour, forks=None))
        finally:
            thinks.run_query = orig
        (spent[name],) = [f for kind, f, _t in out.spends if kind == "fix"]
    grid = len(fixq["key"].answer.table) * len(PLANS)
    assert len(fixq["none"].answer.table) * len(PLANS) == grid == 6
    assert spent == {"key": grid + 2, "none": grid}, spent
    assert spent["key"] == fixq["key"].forks and spent["none"] == fixq["none"].forks
