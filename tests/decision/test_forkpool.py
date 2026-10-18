"""The shared fork executor (decision/forkpool.py): the kill finder's and the vulnerability finder's forks in-process
or on spawn workers, with identical results, hard failures, escalation and the shared cycle budget.

Board: meta vs meta on Park at round 13 (attacker player 0, defender player 1), built once on the C++ engine.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.needs_game_data

_BOARD: dict[str, object] = {}


def board(gd, rnd: int = 13):
    key = f"park{rnd}"
    if key not in _BOARD:
        from bloonsim.decision.arena import loadout_towers, make_player
        from bloonsim.match.config import Loadout, MatchConfig
        from bloonsim.match.match import Match
        from bloonsim.match.runner import PlayerSlot, drive, start_players
        from bloonsim.match.snapshot import clone_state

        ps = [make_player("meta", gd), make_player("meta", gd)]
        cfg = MatchConfig(map_name="park", seed=1, core="cpp_full",
                          loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
        m = Match.new(cfg, gd)
        slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
        start_players(m, slots)
        while m.result is None and m.state.round.current < rnd:
            drive(m, slots, 60)
        _BOARD[key] = clone_state(m.state, drop_events=True)
    return _BOARD[key]


@pytest.fixture(scope="module")
def pools(gd):
    from bloonsim.decision.forkpool import ForkPool

    ps = {1: ForkPool(gd, 1), 3: ForkPool(gd, 3)}
    yield ps
    for p in ps.values():
        p.close()


def _plans(gd, ms, n=12, cash=2500.0):
    from bloonsim.decision.rushes import lattice_for_state

    lat = lattice_for_state(ms, 0, gd, cash=cash, max_variants=4, max_pairs=2)
    return lat, lat.plans(n)


def _policy(gd, me=1):
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy

    return ReactionPolicy(gd, me, ReactionConfig())


def _strip(d):
    if isinstance(d, dict):
        return {k: _strip(v) for k, v in d.items() if k != "wall_s"}
    if isinstance(d, list):
        return [_strip(x) for x in d]
    return d


# ------------------------------------------------------------------------------------------------------------------
# equality with the in-process path, determinism across worker counts
# ------------------------------------------------------------------------------------------------------------------

def test_pool_records_equal_in_process_on_a_fixed_job_set(gd, pools):
    from bloonsim.decision.forkpool import InProcessExecutor
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.decision.vulnfinder import VulnForker

    ms = board(gd)
    _, plans = _plans(gd, ms, 6)
    pol = _policy(gd)
    out = {}
    for name, ex in (("inproc", InProcessExecutor()), ("pool1", pools[1]), ("pool3", pools[3])):
        kf = KillFinder(ms, 1, gd, executor=ex)
        kjobs = [kf.kill_job(p) for p in plans] + [kf.kill_job(plans[0], kf.reactions, leak_hint=None)]
        vf = VulnForker(ms, 1, gd, attacker_cash=2500.0, tolerance=10, executor=ex)
        vjobs = [vf.vuln_job(None, pol.fork_copy((), ms.tick, 60.0), set_key="baseline")]
        vjobs += [vf.vuln_job(p, pol.fork_copy((), ms.tick, 60.0)) for p in plans[:3]]
        s1, s2 = kf.session(), vf.session()
        if name != "inproc":  # everything at once, consumed in reverse: completion order must not matter
            s1.prefetch_all(kjobs)
            s2.prefetch_all(vjobs)
        recs = ([s1.result(j) for j in reversed(kjobs)][::-1], [s2.result(j) for j in reversed(vjobs)][::-1])
        kf.close()
        vf.close()
        out[name] = recs
    assert all(r.verdict != "error" for r in out["inproc"][0] + out["inproc"][1])
    assert out["pool1"] == out["inproc"]
    assert out["pool3"] == out["inproc"]


def test_finders_identical_on_0_1_3_workers(gd, pools):
    from bloonsim.decision.forkpool import InProcessExecutor
    from bloonsim.decision.killfinder import KillBudget, find_kill
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities, opponent_plans

    ms = board(gd)
    lat, plans = _plans(gd, ms, 24, cash=4000.0)
    vplans = opponent_plans(ms, 1, gd, cash=2500.0, max_plans=8)
    res = {}
    for name, ex in (("inproc", InProcessExecutor()), ("pool1", pools[1]), ("pool3", pools[3])):
        k = find_kill(ms, 1, plans, KillBudget(max_forks=16, max_ticks=60000), gd=gd, attacker_cash=4000.0,
                      expand=lat.siblings, executor=ex, escalate=2.0)
        v = find_vulnerabilities(ms, 1, vplans, _policy(gd), VulnBudget(max_forks=16, max_ticks=60000), gd=gd,
                                 opp_cash=2500.0, tolerance=10, executor=ex, escalate=2.0)
        res[name] = (_strip(k.as_dict()), _strip(v.as_dict()), _strip(v.trace))
    assert res["inproc"][0]["forks"] > 0 and res["inproc"][1]["forks"] > 0
    assert res["pool1"] == res["inproc"]
    assert res["pool3"] == res["inproc"]
    assert pools[3].stats.consumed > 0 and pools[3].stats.jobs >= pools[3].stats.consumed


# ------------------------------------------------------------------------------------------------------------------
# hard failure
# ------------------------------------------------------------------------------------------------------------------

def test_python_tick_in_a_fork_fails_hard(gd, pools):
    from bloonsim.decision.forkpool import ForkPoolError, InProcessExecutor
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.match.actions import SetLives

    ms = board(gd)
    _, plans = _plans(gd, ms, 2)
    for ex in (pools[3], InProcessExecutor(strict=True)):
        kf = KillFinder(ms, 1, gd, executor=ex)
        kf.base.submit(1, SetLives(5))  # an action only the Python engine applies: a planted Python tick
        with pytest.raises(ForkPoolError) as ei:
            kf.fork(kf.kill_job(plans[0]))
        assert ei.value.kind == "native" and "NativeRequired" in ei.value.message
        kf.close()
    # the pool is still usable after a native failure
    kf = KillFinder(ms, 1, gd, executor=pools[3])
    assert kf.fork(kf.kill_job(plans[0])).verdict != "error"
    kf.close()


def test_stale_extension_refused_before_any_worker(gd, monkeypatch):
    from bloonsim import fast
    from bloonsim.decision.forkpool import ForkPool, ForkPoolError

    monkeypatch.setattr(fast, "extension_problem", lambda: fast.FallbackReason("extension", "stale build (test)"))
    with pytest.raises(ForkPoolError) as ei:
        ForkPool(gd, 2)
    assert ei.value.kind == "extension"


def test_worker_crash_is_a_hard_failure(gd):
    from bloonsim.decision.forkpool import ForkPool, ForkPoolError
    from bloonsim.decision.killfinder import KillFinder

    ms = board(gd)
    _, plans = _plans(gd, ms, 2)
    with ForkPool(gd, 1) as pool:
        pool._w[0].proc.kill()
        pool._w[0].proc.join()
        kf = KillFinder(ms, 1, gd, executor=pool)
        with pytest.raises(ForkPoolError) as ei:
            kf.fork(kf.kill_job(plans[0]))
        assert ei.value.kind == "crash"
        with pytest.raises(ForkPoolError):
            pool.open(kf)


# ------------------------------------------------------------------------------------------------------------------
# escalation
# ------------------------------------------------------------------------------------------------------------------

def test_unresolved_fork_escalates_once_within_budget(gd, pools):
    from bloonsim.decision.forkpool import InProcessExecutor
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.decision.vulnfinder import VulnForker

    ms = board(gd)
    _, plans = _plans(gd, ms, 8, cash=600.0)
    p = min(plans, key=lambda q: (q.cost, q.key))  # a small rush, cut short right after its first spawn
    short = p.first_spawn_tick + 30
    recs = {}
    for name, ex in (("inproc", InProcessExecutor()), ("pool", pools[3])):
        kf = KillFinder(ms, 1, gd, executor=ex, escalate=40.0)
        first = KillFinder(ms, 1, gd, executor=ex).fork(kf.kill_job(p, end_tick=short))
        assert first.verdict == "unresolved" and not first.escalated
        r = kf.fork(kf.kill_job(p, end_tick=short))
        assert r.verdict in ("kill", "held") and r.escalated.startswith("unresolved at ")
        assert kf.forks == 2 and kf.ticks == first.ticks + r.ticks  # both runs counted
        # no room in the budget: the record stays unresolved and says why
        kb = KillFinder(ms, 1, gd, executor=ex, escalate=40.0)
        kb.room = lambda forks, ticks: False
        rb = kb.fork(kb.kill_job(p, end_tick=short))
        assert rb.verdict == "unresolved" and "not escalated" in rb.escalated and kb.forks == 1
        # the vulnerability finder's forks escalate the same way, with the policy as armed for the job (the first
        # run's policy memory must not leak into the re-run: regression, in-process runs used the mutated copy)
        from bloonsim.decision.reactions import reaction_catalogue

        vf = VulnForker(ms, 1, gd, attacker_cash=2500.0, tolerance=10 ** 6, executor=ex, escalate=40.0)
        pol = _policy(gd)
        armed = tuple(x for x in reaction_catalogue(vf._ms, gd, 1, pol.cfg) if x.kind == "power")
        assert armed
        job = vf.vuln_job(p, pol.fork_copy(armed, ms.tick, 1.0), end_tick=short)
        before = (job.policy.armed, job.policy.fired, list(job.policy.window), job.policy._next_arm)
        o = vf.fork(job)
        assert o.verdict != "unresolved" and o.escalated and vf.forks == 2
        assert (job.policy.armed, job.policy.fired, list(job.policy.window), job.policy._next_arm) == before
        assert vf.session().result(job) == vf.session().result(job)  # the same job twice: the same record
        for f in (kf, kb, vf):
            f.close()
        recs[name] = (r, rb, o)
    assert recs["pool"] == recs["inproc"]


# ------------------------------------------------------------------------------------------------------------------
# the shared budget of a decision cycle
# ------------------------------------------------------------------------------------------------------------------

def test_cycle_budget_and_priority_rule():
    from bloonsim.decision.forkpool import CycleBudget, think_order

    c = CycleBudget(max_forks=30, max_ticks=50000)
    assert c.grant(24, 60000) == (24, 50000)
    c.spend("kill", 20, 45000)
    assert c.grant(24, 60000) == (10, 5000)  # the second think gets what the first left
    assert c.grant(24, None) == (10, 5000)
    c.spend("threat", 10, 5000)
    assert c.exhausted and c.grant(24, 60000) == (0, 0)
    free = CycleBudget()
    assert free.grant(24, 60000) == (24, 60000) and free.grant(5, None) == (5, None) and not free.exhausted
    assert think_order("auto", kill_hot=True, at_risk=True) == ("kill", "threat")
    assert think_order("auto", kill_hot=False, at_risk=True) == ("threat", "kill")
    assert think_order("auto", kill_hot=False, at_risk=False) == ("threat", "kill")
    assert think_order("kill", kill_hot=False, at_risk=True) == ("kill", "threat")
    assert think_order("vuln", kill_hot=True, at_risk=False) == ("threat", "kill")
    with pytest.raises(ValueError):
        think_order("both", kill_hot=False, at_risk=False)


def test_player_cycles_share_one_budget(gd):
    """Both finders' thinks in one act draw on one cycle budget; each think may overshoot by at most its last
    (ungated) fork, the robust re-check of a kill."""
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    cap = 10
    p0 = SearchPlayer(preset(f"default,fork_cycle_forks={cap},kill_period_s=4.0,kill_min_cash=200"), gd=gd)
    p1 = make_player("meta", gd)
    cfg = MatchConfig(map_name="park", seed=1, max_round=7, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(p0)), Loadout(loadout_towers(p1))))
    m = Match.new(cfg, gd)
    p0.bind_match(m, 0)
    slots = (PlayerSlot(p0, 6), PlayerSlot(p1, 6))
    start_players(m, slots)
    while m.result is None:
        drive(m, slots, 600)
    assert not any("search_error" in o for o in p0.orders), p0.orders[:5]
    assert p0.cycle_log
    for _tick, spent in p0.cycle_log:
        kinds = [k for k, _, _ in spent]
        total = sum(f for _, f, _ in spent)
        assert total <= cap + kinds.count("kill"), spent
        if len(spent) > 1:  # a later think got only what the earlier ones left
            first = spent[0][1]
            assert all(f <= max(0, cap - first) + 1 for _, f, _ in spent[1:]), spent


# ------------------------------------------------------------------------------------------------------------------
# slow: 16 workers
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.slow
def test_16_workers_measurement(gd):
    import importlib.util
    import os

    from bloonsim.decision.forkpool import ForkPool, InProcessExecutor

    spec = importlib.util.spec_from_file_location("bench_forkpool", os.path.join("tools", "bench_forkpool.py"))
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    ms = board(gd)
    ref = bench.bench_board(gd, ms, InProcessExecutor(), batch=48)
    with ForkPool(gd, 16) as pool:
        got = bench.bench_board(gd, ms, pool, batch=48)
    assert got["_kill"] == ref["_kill"] and got["_vuln"] == ref["_vuln"]
    assert got["batch"]["verdicts"] == ref["batch"]["verdicts"]
    print("in-process", ref["batch"], ref["kill_think"], ref["threat_think"], ref["transfer"])
    print("16 workers", got["batch"], got["kill_think"], got["threat_think"])
    assert got["batch"]["forks_per_100ms"] > 4 * ref["batch"]["forks_per_100ms"]
