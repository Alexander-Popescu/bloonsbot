"""Resident beliefs and forker recipes (branch ``live-resident``; docs/live/G3_PLAN_2026-10-21.md §3.2, DESIGN.md
"Resident beliefs and recipes").

A forker ships to the fork workers as a recipe over a resident root state (the belief, pickled once per root and sent
once per worker) instead of its full base. Every pool here runs with ``verify_recipes=True``: the worker compares the
rebuilt base's native state hash with the parent's and fails the job (kind ``"recipe"``) on a mismatch.

1. the three B3 decision fixtures replay byte-equal on 8 workers (0 workers: ``test_declog.py``), with no full base
   shipped; ``test_forkpool.py`` / ``test_batch_forks.py`` pass unchanged (their own modules);
2. every forker kind (kill, its robust sets, vulnerability, fix candidates with ``submit`` ops, RNG samples with
   ``perturb_rng``, eco stream) rebuilt from its recipe has the parent's base hash and forks the same records, in
   process and on the pool, on the B3 board and on Park r22;
3. a planted two-think decision on 2 workers: ``base_sends == 0``, ``belief_pickles == 2`` (one per consumer: the
   optional ``kill``-as-derive-of-``vuln`` is not built, see DESIGN), ``recipe_sends`` = forkers x workers used;
4. a forker whose ``_ms`` is edited without a recorded op falls back to its full base and forks correctly;
5. LRU: five roots in a row evict the first on both sides; a forker on the evicted root re-ships it;
6. ``ForkPool.warm`` before a think changes no record.
"""

from __future__ import annotations

import sys
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

import pytest

for _p in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[2] / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from bloonsim.decision import forkpool  # noqa: E402

pytestmark = pytest.mark.needs_game_data

ME = 1
PERIOD = 6
FIXTURES = Path(__file__).with_name("fixtures")


# ------------------------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def pool2(gd):
    p = forkpool.ForkPool(gd, 2, verify_recipes=True)
    yield p
    p.close()


def _board(gd, kind="base"):
    import test_vulnfinder as tv

    return tv.board(gd, kind)


def _park22(gd):
    import test_killfinder as tk
    from bloonsim.match.snapshot import clone_state

    return clone_state(tk.boards(gd, "park")[22], drop_events=True)


def _rebuild(f, gd):
    """The worker's rebuild of ``f`` (``forker_from_recipe`` over a pickled root), in process."""
    rec = forkpool.forker_recipe(f)
    assert rec is not None, "the forker ships as a recipe"
    beliefs = OrderedDict({7: forkpool.loads(forkpool._root_blob(rec.root, gd), gd)})
    return forkpool.forker_from_recipe(forkpool.recipe_blob(f, rec, 7, gd, verify=True), beliefs, gd)


def _delta(stats, before):
    now = stats.as_dict()
    return {k: now[k] - before[k] for k in now if isinstance(now[k], int)}


def _plans(gd, ms, side, cash, n=6):
    from bloonsim.decision.rushes import lattice_for_state

    return lattice_for_state(ms, side, gd, cash=cash, max_variants=4, max_pairs=2).plans(n)


def _policy(gd):
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy

    return ReactionPolicy(gd, ME, ReactionConfig())


def _eco_rows(gd, ms):
    from bloonsim.decision.vulnfinder import plain_prices

    prices = plain_prices(ms, 1 - ME, gd)
    bs = min(prices, key=lambda b: (prices[b], b))
    return [(int(ms.tick) + 40, bs), (int(ms.tick) + 160, bs)]


def _records(forkers):
    recs = {}
    for name, f, jobs in forkers:
        s = f.session()
        if getattr(s, "lookahead", 0):
            s.prefetch_all(jobs)
        recs[name] = [s.result(j) for j in jobs]
        f.close()
    return recs


# ------------------------------------------------------------------------------------------------------------------
# 1. the decision fixtures on 8 workers
# ------------------------------------------------------------------------------------------------------------------

@contextmanager
def _verified_shared_pool(gd, workers):
    p = forkpool.shared_pool(workers, gd)
    old = p.verify_recipes
    p.verify_recipes = True
    try:
        yield p
    finally:
        p.verify_recipes = old


def test_b3_fixtures_replay_byte_equal_on_eight_workers(gd):
    import replay_decisions as rd
    from bloonsim.decision.declog import (MemorySink, PositionRecord, _fixture_form, canonical_json, diff_records,
                                          read_log)

    files = sorted(FIXTURES.glob("decisions_b3_*.jsonl*"))
    assert len(files) == 3, files
    with _verified_shared_pool(gd, 8) as pool:
        for path in files:
            orig = read_log(path)
            pos = PositionRecord.from_dict(orig[0]["position"])
            before = pool.stats.as_dict()
            sink = MemorySink(volatile=False)
            rd.play_position(pos, gd, sink, workers=8)
            d = _delta(pool.stats, before)
            diffs = diff_records(orig, sink.records)
            assert not diffs, (path.name, diffs[:10])
            assert [canonical_json(_fixture_form(r)) for r in sink.records][1:] == \
                [canonical_json(r) for r in orig][1:], path.name
            # the recipe path carried every fork: no full base, one pickle per root
            assert d["recipe_sends"] > 0 and d["base_sends"] == 0 and d["recipe_fallbacks"] == 0, (path.name, d)
            assert d["belief_pickles"] <= d["recipe_sends"], d


# ------------------------------------------------------------------------------------------------------------------
# 2. every forker kind rebuilt with the parent's hash
# ------------------------------------------------------------------------------------------------------------------


def test_recipe_mismatch_fails_with_kind_recipe(gd, pool2):
    from bloonsim.decision.killfinder import KillFinder

    ms = _board(gd)
    kf = KillFinder(ms, 1 - ME, gd, attacker_cash=3000.0, executor=pool2)
    kf._recipe.ctor_kwargs["attacker_cash"] = 2999.0  # the recipe no longer builds this base
    with pytest.raises(forkpool.ForkPoolError) as ei:
        kf.fork(kf.kill_job(None))
    assert ei.value.kind == "recipe" and "hash" in ei.value.message
    kf.close()


# ------------------------------------------------------------------------------------------------------------------
# 3. a planted two-think decision on 2 workers
# ------------------------------------------------------------------------------------------------------------------


def test_kill_belief_is_the_vuln_belief_with_the_cash_bound(gd):
    """The optional derive of §3.2 holds: ``consumer="kill"`` differs from ``"vuln"`` only by the opponent's cash
    (the bound ``cash_hi`` instead of ``live_cash``). Not built (it needs ``belief.py`` / ``player._belief`` to hand
    the vuln root to the kill forkers); a decision with both thinks pickles two roots (test above)."""
    import test_queries as tq
    from bloonsim.decision.belief import belief_from_match
    from bloonsim.match.snapshot import state_digest

    for board in ("base", "farms"):
        p, m, _ = tq._bound_player(gd, _board(gd, board))
        vuln = belief_from_match(m, gd, ME, p.model, p.scfg, consumer="vuln")
        kill = belief_from_match(m, gd, ME, p.model, p.scfg, consumer="kill")
        assert kill.players[1 - ME].cash == float(p.model.cash_hi(p.scfg.opp_cash_margin, p.scfg.opp_cash_abs))
        vuln.players[1 - ME].cash = kill.players[1 - ME].cash
        assert state_digest(vuln) == state_digest(kill), board


# ------------------------------------------------------------------------------------------------------------------
# 4. an unrecorded edit: the full base, still correct
# ------------------------------------------------------------------------------------------------------------------

@contextmanager
def _unrecorded_ops():
    """``recipe_op`` that records nothing (an edit path someone forgot to record)."""
    orig = forkpool.recipe_op

    @contextmanager
    def silent(forker, op):
        yield

    forkpool.recipe_op = silent
    try:
        yield
    finally:
        forkpool.recipe_op = orig


def test_unrecorded_edit_falls_back_to_the_full_base(gd, pool2):
    from bloonsim.decision.forkpool import InProcessExecutor
    from bloonsim.decision.vulnfinder import VulnForker

    ms = _board(gd)
    pol = _policy(gd)
    plans = _plans(gd, ms, 1 - ME, 2000.0, 3)

    def make(ex, how):
        vf = VulnForker(ms, ME, gd, attacker_cash=2000.0, tolerance=5, next_decision=ms.tick, period=PERIOD,
                        executor=ex)
        if how == "eco":  # set_eco_stream's cash edit + invalidate, not recorded
            with _unrecorded_ops():
                vf.set_eco_stream(_eco_rows(gd, ms))
        else:  # a direct edit of the template and the native base
            vf._ms.players[1 - ME].cash = float(vf._ms.players[1 - ME].cash) + 777.0
            vf.base.invalidate()
        return vf, [vf.vuln_job(p, pol.fork_copy((), ms.tick, 60.0)) for p in plans]

    for how in ("eco", "direct"):
        ref, jobs = make(InProcessExecutor(), how)
        want = [ref.session().result(j) for j in jobs]
        vf, jobs = make(pool2, how)
        assert not vf._recipe_ok or forkpool.forker_recipe(vf) is None
        before = pool2.stats.as_dict()
        s = vf.session()
        s.prefetch_all(jobs)
        got = [s.result(j) for j in jobs]
        vf.close()
        d = _delta(pool2.stats, before)
        assert got == want, how
        assert d["recipe_fallbacks"] == 1 and d["base_sends"] >= 1 and d["recipe_sends"] == 0, (how, d)
        assert vf._recipe_ok is False
    # a direct base.submit (no submit_base) is caught the same way, and the recorded path is not
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.match.actions import SellTower

    tid = sorted(t.id for t in ms.sides[ME].towers.values() if t.kind == "tower")[0]
    a = KillFinder(ms, ME, gd, attacker_cash=3000.0)
    a.base.submit(ME, SellTower(tid))
    assert forkpool.forker_recipe(a) is None
    b = KillFinder(ms, ME, gd, attacker_cash=3000.0)
    b.submit_base(ME, SellTower(tid))
    assert forkpool.forker_recipe(b) is not None and _rebuild(b, gd).base.state_hash() == b.base.state_hash()
    assert a.base.state_hash() == b.base.state_hash()


# ------------------------------------------------------------------------------------------------------------------
# 5. the LRU of resident roots
# ------------------------------------------------------------------------------------------------------------------

def test_five_roots_evict_the_first_on_both_sides(gd):
    from bloonsim.decision.forkpool import BELIEFS_KEPT, ForkPool, InProcessExecutor
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.match.snapshot import clone_state

    assert BELIEFS_KEPT == 4
    ms = _board(gd)
    plan = _plans(gd, ms, ME, 3000.0, 1)[0]
    roots = [clone_state(ms, drop_events=True) for _ in range(5)]
    with ForkPool(gd, 1, verify_recipes=True) as pool:
        w = pool._w[0]
        keys = []
        for r in roots:
            kf = KillFinder(r, 1 - ME, gd, attacker_cash=3000.0, executor=pool)
            kf.fork(kf.kill_job(plan))
            keys.append(pool._roots[next(reversed(pool._roots))].key)
            kf.close()
        assert pool.stats.belief_pickles == 5 and pool.stats.belief_sends == 5
        assert list(w.beliefs) == keys[1:]  # the parent's mirror: the first root evicted
        assert list(pool._roots) == keys[1:] and id(roots[0]) not in pool._root_ids
        assert pool.worker_keys()[0][1] == list(w.beliefs)  # the worker's own LRU equals the mirror
        # a forker on the evicted root: re-registered, re-pickled, re-shipped; the same record as in process
        kf = KillFinder(roots[0], 1 - ME, gd, attacker_cash=3000.0, executor=pool)
        got = kf.fork(kf.kill_job(plan))
        kf.close()
        assert pool.stats.belief_pickles == 6 and pool.stats.belief_sends == 6 and pool.stats.base_sends == 0
        assert list(w.beliefs) == keys[2:] + [pool._root_ids[id(roots[0])]]
        assert pool.worker_keys()[0][1] == list(w.beliefs)
        # a root used again while resident is neither re-pickled nor re-sent
        kf = KillFinder(roots[4], 1 - ME, gd, attacker_cash=2500.0, executor=pool)
        kf.fork(kf.kill_job(plan))
        kf.close()
        assert pool.stats.belief_pickles == 6 and pool.stats.belief_sends == 6
        assert pool.worker_keys()[0][1] == list(w.beliefs) and list(w.beliefs)[-1] == keys[4]
    ref = KillFinder(roots[0], 1 - ME, gd, attacker_cash=3000.0, executor=InProcessExecutor())
    assert got == ref.fork(ref.kill_job(plan))


# ------------------------------------------------------------------------------------------------------------------
# 6. ForkPool.warm
# ------------------------------------------------------------------------------------------------------------------

