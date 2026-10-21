"""Queries (decision/queries.py; DESIGN.md "Queries", branch ``act-queries``).

Checked, on the planted boards (the B3 boards of ``test_vulnfinder``, the Park boards of ``test_killfinder``):

* every wrapper's answer equals the direct function's (KILL / KILL_CURVE = ``find_kill``, THREAT / THREAT_EVENT /
  SURVIVE = ``find_vulnerabilities``, FIX = ``fix_with_reactions``, RACE = the race re-forks, LATTICE, CASH_PROJECTION),
  with one fork record per fork the finder consumed;
* the player's think group runs through the queries (its notes carry the thinks' forks) and ``rng_samples=1`` changes
  no verdict (the other modules' tests are the gate: ``test_spend``, ``test_vulnfinder``, ``test_killfinder``,
  ``test_trigger``, ``test_verdicts`` run unchanged);
* ``rng_samples=5`` on one B3 board: the vote is recorded per sample (0 = the reference, 1-4 the RNG redraws), a hold
  that is not held in >= 4 of 5 samples (or dies in one) becomes unresolved, a robust kill that fails in a sample
  becomes fragile, the fix vote re-ranks the chosen candidate; identical on 0 and 8 workers;
* the known inconsistencies (a)-(d) of the scoping doc §1.3 are pinned as today's behaviour (documented, not changed;
  (d) fixed in ``latency.make_player``).
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

import pytest

from bloonsim.decision.queries import (GATE_KINDS, KINDS, Budget, Query, QueryResult, QuerySpec, perturb_rng)

sys.path.insert(0, str(Path(__file__).resolve().parent))

pytestmark = pytest.mark.needs_game_data

ME = 1
PERIOD = 6
HOLD_CASH = 1500.0


# ------------------------------------------------------------------------------------------------------------------
# boards and helpers
# ------------------------------------------------------------------------------------------------------------------

def _b3(gd, kind="base"):
    import test_vulnfinder as tv

    return tv.board(gd, kind)


def _park(gd, rnd):
    import test_killfinder as tk

    return tk.boards(gd, "park")[rnd]


def _hold_plans(gd, ms, cash=HOLD_CASH, n=12):
    from bloonsim.decision.rushes import lattice_for_state

    return lattice_for_state(ms, 1 - ME, gd, cash=cash, max_variants=6, max_pairs=4,
                             spacing_options="allout").plans(n)


def _policy(gd):
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy

    return ReactionPolicy(gd, ME, ReactionConfig())


def _no_wall(d):
    if isinstance(d, dict):
        return {k: _no_wall(v) for k, v in d.items() if k not in ("wall_s", "wall_ms")}
    if isinstance(d, list):
        return [_no_wall(x) for x in d]
    return d


def _check_records(q: QueryResult, role: str, samples=(0,)):
    assert q.fork_records and len(q.fork_records) >= 1
    for r in q.fork_records:
        d = r.as_dict()
        assert set(d) == {"ids", "question", "answer", "order", "versions"}
        assert r.ids["role"] == role and r.ids["query_id"] == q.query_id
        assert {"side", "plan", "reaction_set", "start_offset", "attacker_cash", "tolerance", "allowance",
                "end_tick", "escalated", "rng_sample"} <= set(r.question)
        assert {"verdict", "ticks", "resolved", "pruned", "source"} <= set(r.answer)
        assert "prior_rank" in r.order
    assert {r.question["rng_sample"] for r in q.fork_records} >= set(samples)


def _bound_player(gd, ms, *, spec="default", workers=0, me=ME):
    """A SearchPlayer bound to a match wrapping ``ms`` (its belief updated with the first observation), as the
    bench and the player tests build one."""
    from bloonsim.decision.config import preset
    from bloonsim.decision.forkpool import CycleBudget, executor_for
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import Match, match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.snapshot import clone_state

    m = Match.from_state(clone_state(ms), gd)
    p = SearchPlayer(preset(spec), gd=gd, fork_executor=executor_for(workers, gd))
    p.bind_match(m, me)
    p.reset(match_info(m.state, gd, me))
    obs = build_observation(m.state, gd, me, m.state.config.visibility[me], m.state.tick)
    p.model.update(obs)
    if p.reactions is not None:
        p.reactions.observe(obs)
    p._cycle = CycleBudget()
    return p, m, obs


# ------------------------------------------------------------------------------------------------------------------
# the spec
# ------------------------------------------------------------------------------------------------------------------

def test_spec_validation_and_note():
    assert set(GATE_KINDS) <= set(KINDS)
    with pytest.raises(ValueError):
        QuerySpec("NOPE")
    with pytest.raises(ValueError):
        QuerySpec("KILL", rng_samples=0)
    s = QuerySpec("THREAT", {"x": 1}, Budget(24, 60000), rng_samples=5, query_id="THREAT@1")
    assert s.budget.forks == 24 and s.rng_samples == 5 and not s.anytime
    q = QueryResult("THREAT", None, False, 3, 100, 0.5, 42, [], True, summary="s", query_id="THREAT@1")
    n = q.note()
    assert n["kind"] == "THREAT" and n["forks"] == 3 and n["wall_ms"] == 500.0 and n["applies_at"] == 42
    assert n["stopped_by_deadline"] and not n["complete"] and n["vote"] is None


# ------------------------------------------------------------------------------------------------------------------
# wrappers == direct functions
# ------------------------------------------------------------------------------------------------------------------

def test_kill_query_equals_find_kill(gd):
    from bloonsim.decision.killfinder import KillBudget, find_kill
    from bloonsim.decision.rushes import lattice_for_state

    ms = _park(gd, 13)
    lat = lattice_for_state(ms, 0, gd, cash=2500.0, max_variants=4, max_pairs=2)
    plans = lat.plans(24)
    ref = find_kill(ms, 1, plans, KillBudget(max_forks=16), gd=gd, attacker_cash=2500.0, expand=lat.siblings)
    q = Query.run(ms, QuerySpec("KILL", dict(side=1, plans=plans, attacker_cash=2500.0, expand=lat.siblings),
                                Budget(16, None), query_id="KILL@t"), gd=gd)
    assert _no_wall(q.answer.as_dict()) == _no_wall(ref.as_dict())
    assert q.forks == ref.forks and q.ticks == ref.ticks and q.complete == (not ref.exhausted)
    assert not q.stopped_by_deadline and q.vote is None and q.summary
    _check_records(q, "kill")
    keys = {p.key for p in plans} | {s.key for p in plans for s in lat.siblings(p)}
    assert all(r.question["plan"] is None or r.question["plan"]["key"] in keys for r in q.fork_records)
    # a KILL_CURVE query is the same search under the curve's role
    c = Query.run(ms, QuerySpec("KILL_CURVE", dict(side=1, plans=plans[:3], attacker_cash=2500.0, refine_forks=0),
                                Budget(6, None)), gd=gd)
    assert c.answer.plans_total == 3 and all(r.ids["role"] == "curve" for r in c.fork_records)


def test_threat_query_equals_find_vulnerabilities(gd):
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities

    ms = _b3(gd, "base")
    plans = _hold_plans(gd, ms)
    pol = _policy(gd)
    kw = dict(opp_cash=HOLD_CASH, tolerance=15, next_decision=ms.tick, period=PERIOD, start_offsets="0,6")
    ref = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=24, max_ticks=60000), gd=gd, **kw)
    q = Query.run(ms, QuerySpec("THREAT", dict(me=ME, plans=plans, policy=pol, **kw), Budget(24, 60000),
                                query_id="THREAT@t"), gd=gd)
    rep = q.answer
    assert _no_wall(rep.as_dict()) == _no_wall(ref.as_dict())
    assert rep.trace == ref.trace
    assert q.forks == ref.forks and q.ticks == ref.ticks and q.complete == ref.complete
    assert len(q.fork_records) == len(ref.trace)  # one record per fork the finder consumed (the baseline included)
    _check_records(q, "threat")
    assert q.summary.startswith("armed ")


def test_event_survive_queries_equal_direct(gd):
    from bloonsim.decision.vulnfinder import VulnBudget, VulnForker, find_vulnerabilities

    ms = _b3(gd, "rhs")
    plans = _hold_plans(gd, ms, cash=1100.0, n=6)
    pol = _policy(gd)
    common = dict(opp_cash=1100.0, tolerance=15, sim_s=15.0, next_decision=ms.tick + PERIOD, period=PERIOD,
                  stamp_delay=0, strip_attacker=False, escalate=2.0, start_offsets="0,6")
    for kind, live, allowance in (("THREAT_EVENT", False, 3), ("SURVIVE", True, 0)):
        vf = VulnForker(ms, ME, gd, sim_s=15.0, attacker_cash=1100.0, tolerance=15, next_decision=ms.tick + PERIOD,
                        period=PERIOD, stamp_delay=0, strip_attacker=False, escalate=2.0)
        vf.allowance = allowance
        try:
            ref = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=24, max_ticks=60000, baseline=False),
                                       gd=gd, forker=vf, live_armed=live, **common)
        finally:
            vf.close()
        q = Query.run(ms, QuerySpec(kind, dict(me=ME, plans=plans, policy=pol, baseline=False, allowance=allowance,
                                               **common), Budget(24, 60000), query_id=f"{kind}@t"), gd=gd)
        assert _no_wall(q.answer.as_dict()) == _no_wall(ref.as_dict()), kind
        assert q.answer.trace == ref.trace and q.forks == ref.forks
        _check_records(q, "event" if kind == "THREAT_EVENT" else "survive")
        if live:
            assert all(r.question["set_key"].startswith("live:") for r in q.fork_records)


def _upgrade_candidates(gd, ms, n=2):
    from bloonsim.analysis.eco import step_cost
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.match.actions import UpgradeTower

    out = []
    for t in sorted(ms.sides[ME].towers.values(), key=lambda t: t.id):
        if t.kind != "tower" or t.type_name == "BananaFarm":
            continue
        for path in (0, 1):
            acts = (UpgradeTower(t.id, path),)
            try:
                cost = step_cost(ms, ME, acts, gd)
            except Exception:  # noqa: BLE001
                continue
            out.append(DefenceCandidate(actions=acts, cost=cost, label=f"up:{t.type_name[:6]}#{t.id}.{path}"))
            if len(out) >= n:
                return out
    return out


def test_fix_and_race_queries_equal_direct(gd):
    from bloonsim.decision.vulnfinder import VulnBudget, VulnForker, find_vulnerabilities, fix_with_reactions

    ms = _b3(gd, "farms")
    plans = _hold_plans(gd, ms, cash=1100.0, n=6)
    pol = _policy(gd)
    kw = dict(opp_cash=1100.0, tolerance=0, next_decision=ms.tick, period=PERIOD, start_offsets=(0,))
    rep = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=40, max_ticks=None), gd=gd, **kw)
    assert rep.failing, "the farms board at tolerance 0 is expected to have failing plans"
    cands = _upgrade_candidates(gd, ms)
    assert cands
    fkw = dict(opp_cash=1100.0, threats=2, sim_s=15.0, next_decision=ms.tick, period=PERIOD)
    ref = fix_with_reactions(ms, ME, rep, pol, cands, gd=gd, max_forks=14, **fkw)
    q = Query.run(ms, QuerySpec("FIX", dict(me=ME, report=rep, policy=pol, candidates=cands, **fkw), Budget(14, None),
                                query_id="FIX@t"), gd=gd)
    fix = q.answer
    assert (fix.choice.label if fix.choice else None) == (ref.choice.label if ref.choice else None)
    assert (fix.held_all, fix.lives_lost, fix.baseline_lost, fix.table) == (ref.held_all, ref.lives_lost,
                                                                             ref.baseline_lost, ref.table)
    assert q.forks == len(ref.table) * min(2, sum(1 for v in rep.failing if v.verdict != "error"))
    _check_records(q, "fix")
    # RACE: the counter-rush re-forks (live policy, no tolerance, the horizon cut) in order, stopping at a death
    race_plans = [v.plan for v in rep.failing[:2]]
    cut = int(ms.tick) + 600
    vf = VulnForker(ms, ME, gd, sim_s=15.0, attacker_cash=1100.0, tolerance=1 << 30, next_decision=ms.tick + PERIOD,
                    period=PERIOD, stamp_delay=0)
    vf.allowance = 0
    want = []
    try:
        for p in race_plans:
            o = vf.run_vuln(p, pol.fork_copy(), set_key="race", end_tick=cut)
            want.append((p.key, o.verdict, o.lives_lost, o.end_tick))
            if o.verdict == "error" or (o.verdict == "dead" and o.death_tick is not None):
                break
    finally:
        vf.close()
    r = Query.run(ms, QuerySpec("RACE", dict(me=ME, plans=race_plans, policy=pol, cut=cut, sim_s=15.0,
                                             attacker_cash=1100.0, next_decision=ms.tick + PERIOD, period=PERIOD,
                                             stamp_delay=0), query_id="RACE@t"), gd=gd)
    got = [(p.key, o.verdict, o.lives_lost, o.end_tick) for p, o in r.answer.outcomes]
    assert got == want and r.forks == r.answer.forks == len(got)
    _check_records(r, "race")


def test_lattice_and_cash_queries(gd):
    from bloonsim.decision.bounds import live_cash, live_regime
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.decision.vulnfinder import opponent_plans

    ms = _b3(gd, "base")
    kw = dict(cash=2000.0, max_variants=4, max_pairs=2, spacing_options="allout,spaced:2")
    ref = lattice_for_state(ms, 0, gd, **kw).plans(32)
    q = Query.run(ms, QuerySpec("LATTICE", dict(sender=0, max_plans=32, **kw)), gd=gd)
    assert [p.key for p in q.answer.plans] == [p.key for p in ref] and q.answer.lattice is not None
    assert q.forks == 0 and q.complete and not q.fork_records
    ref2 = opponent_plans(ms, ME, gd, cash=1500.0, max_plans=12, minimal=True)
    q2 = Query.run(ms, QuerySpec("LATTICE", dict(opponent=True, me=ME, cash=1500.0, max_plans=12, minimal=True)),
                   gd=gd)
    assert [p.key for p in q2.answer.plans] == [p.key for p in ref2] and q2.answer.lattice is None
    p, m, obs = _bound_player(gd, ms)
    belief = p._belief()
    c = Query.run(belief, QuerySpec("CASH_PROJECTION", dict(model=p.model, cfg=p.scfg)), gd=gd).answer
    assert c.cash == live_cash(p.model, p.scfg) and c.regime == live_regime(p.model, p.scfg)
    assert c.income_hi == p.model.income_hi(belief) and c.estimate is not None


# ------------------------------------------------------------------------------------------------------------------
# the player's think group
# ------------------------------------------------------------------------------------------------------------------

def test_player_thinks_route_through_queries(gd):
    """The think group's forks all go through queries: the threat think's note carries the think's forks and the
    kill gate / kill think leave LATTICE and KILL notes; ``rng_samples`` is 1 by default (no vote)."""
    p, m, obs = _bound_player(gd, _b3(gd, "base"))
    assert p.rng_samples == 1 and not p.queries
    p._vuln_think(obs)
    kinds = [q["kind"] for q in p.queries]
    assert kinds[:3] == ["CASH_PROJECTION", "LATTICE", "THREAT"], kinds
    th = next(q for q in p.queries if q["kind"] == "THREAT")
    rec = [t for t in p.thinks if t.kind == "threat"][-1]
    assert th["forks"] == rec.forks and th["ticks"] == rec.ticks and th["vote"] is None
    assert th["applies_at"] == obs.tick + p.scfg.latency_ticks and th["query_id"] == f"THREAT@{obs.tick}"
    cash = float(obs.me.cash or 0.0)
    belief = p._belief("kill")
    gate = p._kill_gate_check(obs, belief, cash)
    assert any(q["kind"] == "LATTICE" for q in p.queries[len(kinds):])
    if gate.run:
        res = p._kill_finder_think(obs, belief, cash, gate)
        k = [q for q in p.queries if q["kind"] == "KILL"][-1]
        assert k["forks"] == res.forks and k["ticks"] == res.ticks
        assert [t for t in p.kill_trace if t["tick"] == obs.tick]
    rep = p.report()
    assert "queries" in rep["thinks"] and rep["thinks"]["queries"]["THREAT"]["n"] == 1


def test_player_checkpoint_and_anytime_queries(gd):
    p, m, obs = _bound_player(gd, _b3(gd, "base"), spec="anytime,checkpoint_reserve=1,checkpoint_vuln_forks=4,"
                                                         "checkpoint_max=1,threat_start_offsets=0")
    p._verdict_step(obs)
    loop = [q for q in p.queries if q["kind"] == "ANYTIME"]
    assert loop and loop[-1]["forks"] >= 1 and not loop[-1]["complete"] and loop[-1]["applies_at"] == obs.tick + 6
    assert p.verdicts.records and p.verdicts.records[-1].forks == loop[-1]["forks"]
    p._checkpoint_think(obs)
    cps = [q for q in p.queries if q["kind"] == "CHECKPOINT"]
    assert cps and isinstance(p._checkpoints, list)


# ------------------------------------------------------------------------------------------------------------------
# rng_samples: the vote
# ------------------------------------------------------------------------------------------------------------------

def test_perturb_rng_redraws_the_towers_only_and_is_the_bench_flips_knob(gd):
    tools = Path(__file__).resolve().parents[2] / "tools"
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    import bench_flips as bf

    ms = _b3(gd, "base")
    a, b = perturb_rng(ms, 1), perturb_rng(ms, 2)
    rng = lambda st: [t.rng_state for s in st.sides for _, t in sorted(s.towers.items())]  # noqa: E731
    assert rng(a) != rng(ms) and rng(a) != rng(b) and rng(perturb_rng(ms, 1)) == rng(a)
    assert [sorted(s.towers) for s in a.sides] == [sorted(s.towers) for s in ms.sides]
    assert [(p.cash, p.lives) for p in a.players] == [(p.cash, p.lives) for p in ms.players] and a.tick == ms.tick
    c = bf.perturb_rng(ms, 1)  # the bench's seed axis is this knob: sample s here is sample s of the flip results
    assert rng(c) == rng(a) and c.rng.seed == a.rng.seed


def _vote_run(gd, ms, plans, pol, executor, k):
    kw = dict(opp_cash=HOLD_CASH, tolerance=15, sim_s=15.0, next_decision=ms.tick + PERIOD, period=PERIOD,
              stamp_delay=0, strip_attacker=False, escalate=2.0, start_offsets="0,6,18,36", max_pairs=3)
    return Query.run(ms, QuerySpec("THREAT", dict(me=ME, plans=plans, policy=pol, **kw), Budget(60, 150000),
                                   rng_samples=k, query_id=f"THREAT@{ms.tick}"), executor=executor, gd=gd)


def test_rng_samples_vote_on_a_b3_board_identical_on_0_and_8_workers(gd):
    """K = 5 on the ``base`` board: every held plan is re-asked in 4 RNG redraws (recorded per sample), the vote rule
    decides (held in >= 4 of 5 and no death), a flipped plan is unresolved and the report is no longer safe; the
    whole report, trace and vote are identical in-process and on 8 workers."""
    from bloonsim.decision.forkpool import shared_pool

    ms = _b3(gd, "base")
    plans = _hold_plans(gd, ms)
    pol = _policy(gd)
    one = _vote_run(gd, ms, plans, pol, None, 1)
    five = _vote_run(gd, ms, plans, pol, None, 5)
    pool = shared_pool(8, gd)
    five_pool = _vote_run(gd, ms, plans, pol, pool, 5)
    rep1, rep5 = one.answer, five.answer
    assert one.vote is None and five.vote is not None and five.vote["samples"] == 5
    held1 = {v.plan.key for v in rep1.vulns if v.verdict == "held" and not v.inferred}
    assert held1, "the base board holds plans at K=1 (the vote has candidates)"
    voted = five.vote["plans"]
    assert set(voted) >= held1  # every forked hold was voted (inferred holds follow their source)
    for key in held1:
        vr = voted[key]
        samples = vr["samples"]
        assert [s["sample"] for s in samples] == [0, 1, 2, 3, 4] and samples[0]["verdict"] == "held"
        held_n = sum(1 for s in samples if s["verdict"] == "held")
        dead = any(s["verdict"] == "dead" for s in samples)
        assert vr["verdict"] == ("held" if held_n >= 4 and not dead else "unresolved"), vr
    by_key = {v.plan.key: v for v in rep5.vulns}
    for key in five.vote["changed"]:
        assert by_key[key].verdict == "unresolved" and key in voted
        o = by_key[key].outcome
        assert o is None or "rng vote" in o.note
    for key in held1 - set(five.vote["changed"]):
        assert by_key[key].verdict == "held"
    if five.vote["changed"]:
        assert not rep5.safe and rep5.status == "unsafe"
    else:
        assert rep5.safe == rep1.safe
    # the samples' forks are counted and recorded per sample
    assert five.forks > one.forks and rep5.forks == five.forks
    recs = {r.question["rng_sample"] for r in five.fork_records}
    assert recs == {0, 1, 2, 3, 4}
    assert sum(1 for t in rep5.trace if t.get("rng_sample")) == five.forks - one.forks
    assert [t for t in rep5.trace if not t.get("rng_sample")] == rep1.trace  # the reference run is today's
    # identical on 8 workers
    assert _no_wall(five_pool.answer.as_dict()) == _no_wall(rep5.as_dict())
    assert five_pool.answer.trace == rep5.trace and five_pool.vote == five.vote
    assert five_pool.forks == five.forks and five_pool.ticks == five.ticks
    print("vote:", {k: v["verdict"] for k, v in voted.items()}, "changed:", five.vote["changed"])


def test_rng_samples_kill_vote(gd):
    """K = 5 on the Park r22 board with 4000 $: the robust kill (the lone BFB, DESIGN.md flip table) is re-asked per
    sample; it stays a kill only if every sample kills, else the result is fragile and the plan carries the vote."""
    from bloonsim.decision.forkpool import shared_pool
    from bloonsim.decision.rushes import lattice_for_state

    ms = _park(gd, 22)
    lat = lattice_for_state(ms, 0, gd, cash=4000.0, max_variants=4, max_pairs=2)
    plans = lat.plans(16)
    kw = dict(side=1, plans=plans, attacker_cash=4000.0, expand=lat.siblings,
              reactions=("tower_boost", "red_hot_spikes", "sell_buy", "income"), reaction_delay=72, places=True,
              defender_forks=3, refine_forks=0)
    one = Query.run(ms, QuerySpec("KILL", kw, Budget(24, 60000)), gd=gd)
    if one.answer.best is None:
        pytest.skip("no robust kill at K=1 on this board: nothing to vote")
    five = Query.run(ms, QuerySpec("KILL", kw, Budget(24, 60000), rng_samples=5), gd=gd)
    res = five.answer
    v = five.vote["plans"][one.answer.best.plan.key]
    assert [s["sample"] for s in v["samples"]] == [0, 1, 2, 3, 4] and v["samples"][0]["verdict"] == "kill"
    kills = sum(1 for s in v["samples"] if s["verdict"] == "kill")
    if kills == 5:
        assert res.verdict == "kill" and res.best.plan.key == one.answer.best.plan.key and not five.vote["changed"]
    else:
        assert res.verdict == "fragile" and res.best is None and res.fragile.plan.key == one.answer.best.plan.key
        assert res.fragile.robust is False and "rng vote" in res.fragile.note
        assert five.vote["changed"] == [one.answer.best.plan.key]
    assert five.forks > one.forks and res.forks == five.forks
    assert {r.question["rng_sample"] for r in five.fork_records} == {0, 1, 2, 3, 4}
    pool = shared_pool(8, gd)
    five_pool = Query.run(ms, QuerySpec("KILL", kw, Budget(24, 60000), rng_samples=5), executor=pool, gd=gd)
    assert _no_wall(five_pool.answer.as_dict()) == _no_wall(res.as_dict()) and five_pool.vote == five.vote
    print("kill vote:", [s["verdict"] for s in v["samples"]], "->", res.verdict)


def test_rng_samples_fix_vote(gd):
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities

    ms = _b3(gd, "farms")
    plans = _hold_plans(gd, ms, cash=1100.0, n=6)
    pol = _policy(gd)
    rep = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=40, max_ticks=None), gd=gd, opp_cash=1100.0,
                               tolerance=0, next_decision=ms.tick, period=PERIOD, start_offsets=(0,))
    cands = _upgrade_candidates(gd, ms, n=3)
    fkw = dict(opp_cash=1100.0, threats=2, sim_s=15.0, next_decision=ms.tick, period=PERIOD)
    one = Query.run(ms, QuerySpec("FIX", dict(me=ME, report=rep, policy=pol, candidates=cands, **fkw), Budget(14, None)),
                    gd=gd)
    three = Query.run(ms, QuerySpec("FIX", dict(me=ME, report=rep, policy=pol, candidates=cands, **fkw),
                                    Budget(14, None), rng_samples=3), gd=gd)
    if one.answer.choice is None:
        assert three.vote == {"samples": 3, "plans": {}, "changed": []}
        return
    label = one.answer.choice.label
    vote = three.vote["plans"][label]
    assert vote["ref_held"] == one.answer.held_all
    for row in vote["threats"]:
        assert [s["sample"] for s in row["samples"]] == [0, 1, 2]
        held_n = sum(1 for s in row["samples"] if s["verdict"] == "held")
        dead = any(s["verdict"] == "dead" for s in row["samples"])
        assert row["held"] == (held_n >= 2 and not dead)
    assert vote["held"] == (vote["ref_held"] and all(r["held"] for r in vote["threats"]))
    fix3 = three.answer
    if vote["held"] == vote["ref_held"]:
        assert three.vote["changed"] == [] and fix3.choice.label == label and fix3.held_all == one.answer.held_all
    else:
        assert label in three.vote["changed"]
        assert fix3.choice is None or fix3.choice.label != label or not fix3.held_all
    assert three.forks > one.forks
    assert {r.question["rng_sample"] for r in three.fork_records} >= {0, 1, 2}


# ------------------------------------------------------------------------------------------------------------------
# the inconsistencies of the scoping doc §1.3, pinned as today's behaviour (documented, not changed)
# ------------------------------------------------------------------------------------------------------------------

def test_inconsistency_a_find_kill_defaults_vs_player():
    from bloonsim.decision import killfinder
    from bloonsim.decision.config import SearchConfig

    sig = inspect.signature(killfinder.find_kill)
    assert killfinder.REACTIONS == ("tower_boost", "red_hot_spikes", "sell_buy")
    assert sig.parameters["reactions"].default is killfinder.REACTIONS and sig.parameters["reaction_delay"].default == 0
    assert "income" in killfinder.KNOWN_REACTIONS and "income" not in killfinder.REACTIONS
    cfg = SearchConfig()
    assert "income" in cfg.kill_finder_reactions and cfg.kill_defender_delay_q == 0.1
    assert killfinder.defender_delay(None, cfg.kill_defender_delay_q) == (72, "hand-set p10")


def test_inconsistency_b_reaction_config_defaults_vs_live_policy():
    from bloonsim.decision.arena import strategy_config
    from bloonsim.decision.reactions import ReactionConfig, power_policy

    bare = ReactionConfig()
    assert not bare.power_gate and bare.power_scarcity == 0.0 and not bare.eco_forks
    live = ReactionConfig.from_script(strategy_config("meta"), live_policy=True)
    pp = power_policy()
    assert pp, "bounds.json power_policy is the live source"
    assert (live.power_gate, live.power_scarcity, live.eco_forks) != (bare.power_gate, bare.power_scarcity,
                                                                      bare.eco_forks)
    assert ReactionConfig.from_script(strategy_config("meta")).power_gate == bare.power_gate  # not live: bare rules


def test_inconsistency_c_start_offset_defaults_differ():
    from bloonsim.decision.config import SearchConfig
    from bloonsim.decision.vulnfinder import (DEFAULT_START_OFFSETS, checkpoint_judge, find_vulnerabilities,
                                             parse_offsets)

    assert inspect.signature(find_vulnerabilities).parameters["start_offsets"].default == (0,)
    assert inspect.signature(checkpoint_judge).parameters["start_offsets"].default == DEFAULT_START_OFFSETS
    assert DEFAULT_START_OFFSETS == (0, 6, 18, 36) == parse_offsets(SearchConfig().threat_start_offsets)


def test_inconsistency_d_latency_uses_the_fork_executor(gd, monkeypatch):
    from bloonsim.decision import forkpool, latency
    from bloonsim.decision.executor import PoolExecutor
    from bloonsim.decision.forkpool import InProcessExecutor

    assert not hasattr(PoolExecutor, "open")  # the executor the tool used to pass is not a fork executor
    p0 = latency.make_player(gd, 0)
    assert isinstance(p0._forks, InProcessExecutor)
    seen = {}

    class _Ex:
        workers = 3

        def open(self, forker):  # pragma: no cover - never opened here
            raise AssertionError

    def fake(workers, gd_, *, lookahead=None):
        seen["workers"] = workers
        return _Ex()

    monkeypatch.setattr(forkpool, "executor_for", fake)
    p3 = latency.make_player(gd, 3)
    assert seen["workers"] == 3 and isinstance(p3._forks, _Ex)
    assert "fork_executor" in inspect.getsource(latency.make_player)
