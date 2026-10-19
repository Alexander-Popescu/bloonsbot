"""The per-decision Python overhead (branch ``dec-overhead``; docs/decision/DESIGN.md "Per-decision overhead").

Every fast path (``analysis._core.FAST_PATHS``) returns exactly what its reference returns: the dispatch bisection,
the lattice (``_build`` hoisting, skipped taken keys, the level early stop, ``order_plans``'s key cache, the static
part, the plans memo), the payout-timer and power-tracker trajectory tables, the ``live_estimate`` memo, the horizon
tail memo. The caches are exact-key caches: the tests below change each input of a key (round, loadout pricing,
cash, tick, powers) and check that the cache answers anew. The slow test bounds the Python a decision spends outside
its forks on a bench board."""

from __future__ import annotations

import random
import time
from contextlib import contextmanager

import pytest

pytestmark = pytest.mark.needs_game_data

ME = 1


@contextmanager
def reference_paths():
    from bloonsim.analysis import _core
    from bloonsim.decision import rushes

    old = _core.FAST_PATHS
    _core.FAST_PATHS = False
    rushes.clear_caches()
    try:
        yield
    finally:
        _core.FAST_PATHS = old
        rushes.clear_caches()


def _plan_fields(p):
    return (p.key, p.sends, p.purchase_ticks, p.wave_starts, p.wave_pops, p.first_spawn_tick, p.boost_tick,
            p.composition, p.spacing, p.boost, p.fraction, p.level, p.cost, p.eco, p.rbe, p.prior, p.tick0,
            p.family, tuple(sorted(p.tags)))


def _board(gd, kind="base"):
    import test_vulnfinder as tv

    return tv.board(gd, kind)


# ------------------------------------------------------------------------------------------------------------------
# fast paths == references
# ------------------------------------------------------------------------------------------------------------------

def test_dispatch_bisection_equals_linear(gd):
    from dataclasses import replace

    from bloonsim.analysis.sends import catalogue, sender_view
    from bloonsim.decision.rushes import _dispatch_linear, dispatch

    ms = _board(gd)
    rng = random.Random(7)
    for sender in (0, 1):
        view0 = sender_view(ms, sender, gd, cash=1500.0)
        vs = [v for v in catalogue(ms, sender, gd) if v.unlocked and v.cost > 0]
        for _ in range(150):
            pops = sorted(view0.tick + rng.randrange(-30, 900) for _ in range(rng.randrange(0, 7)))
            view = replace(view0, cash=rng.uniform(0, 4000), income=rng.uniform(100, 900), queue_pops=tuple(pops))
            seq = [rng.choice(vs) for _ in range(rng.randrange(1, 30))]
            kw = dict(start_tick=view.tick + rng.choice((0, 0, 120, 240)), gap_ticks=rng.choice((0, 0, 120)))
            assert dispatch(view, seq, **kw) == _dispatch_linear(view, seq, **kw)
        # unsorted pops (not produced by sender_view): the linear reference is used
        view = replace(view0, queue_pops=(view0.tick + 500, view0.tick + 100))
        assert dispatch(view, vs[:5]) == _dispatch_linear(view, vs[:5])


def test_lattice_fast_equals_reference(gd):
    """The kill and threat lattices on the B3 boards, with and without Bloon Boost, several cash levels, spacings,
    pair counts and truncations: the same plans (every field) in the same order, the same siblings and minimal
    plans, with the fast paths on and off."""
    from bloonsim.decision.rushes import PowerAvail, lattice_for_state

    cases = []
    for kind in ("base", "rhs", "farms"):
        ms = _board(gd, kind)
        for side, cash, kw in (
                (ME, 1500.0, dict(spacing_options="allout,spaced:2", horizon_s=2.0, max_pairs=8)),
                (ME, 420.0, dict(spacing_options="allout,spaced:2", horizon_s=2.0, max_pairs=8)),
                (1 - ME, 1500.0, dict(spacing_options="allout", max_variants=6, max_pairs=4, horizon_s=6.0)),
                (1 - ME, 6000.0, dict(spacing_options="allout,delay:4", max_variants=6, max_pairs=2)),
                (1 - ME, 3000.0, dict(powers=PowerAvail(0.0), max_variants=8, max_pairs=0)),
                (1 - ME, 3000.0, dict(powers=PowerAvail(None))),
        ):
            for n in (3, 12, 64, 256, 400):
                cases.append((ms, side, cash, kw, n))

    def run():
        out = []
        for ms, side, cash, kw, n in cases:
            lat = lattice_for_state(ms, side, gd, cash=cash, **kw)
            plans = lat.plans(n)
            again = lat.plans(n)  # the memo (fast) returns an equal fresh list
            assert [_plan_fields(p) for p in again] == [_plan_fields(p) for p in plans]
            sib = lat.siblings(plans[0]) if plans else []
            out.append(([_plan_fields(p) for p in plans], [_plan_fields(p) for p in sib],
                        [_plan_fields(p) for p in lat.minimal_plans()], lat.avail, lat.pays))
        return out

    fast = run()
    with reference_paths():
        ref = run()
    assert fast == ref
    assert sum(len(x[0]) for x in fast) > 1000


def test_order_plans_equals_reference(gd):
    from bloonsim.decision.rushes import _order_plans_ref, lattice_for_state, order_plans

    ms = _board(gd)
    plans = lattice_for_state(ms, ME, gd, cash=2500.0, spacing_options="allout,spaced:2", max_pairs=8).plans(400)
    rng = random.Random(3)
    for _ in range(5):
        rng.shuffle(plans)
        assert [p.key for p in order_plans(plans)] == [p.key for p in _order_plans_ref(plans)]


def test_payout_trajectory_equals_recurrence():
    from bloonsim.analysis.eco import _TimerTrajectories, _payout_offsets_ref
    from bloonsim.f32 import f32

    tr = _TimerTrajectories()
    rng = random.Random(11)
    # a match-like walk: the timer of tick t + 6 is 6 steps further along the trajectory of tick t
    t = 0.0
    for step in range(300):
        n = rng.choice((1, 6, 120, 10800))
        assert tr.offsets(t, n, 6.0) == _payout_offsets_ref(t, n, 6.0)
        _, t = _payout_offsets_ref(t, rng.choice((0, 6, 6, 37)), 6.0)
    # unrelated values, backwards, other periods, NaN
    for _ in range(200):
        x = float(f32(rng.uniform(-1.0, 7.0)))
        n = rng.randrange(0, 2000)
        per = rng.choice((6.0, 5.5))
        assert tr.offsets(x, n, per) == _payout_offsets_ref(x, n, per)
    nan = tr.offsets(float("nan"), 50, 6.0)
    ref = _payout_offsets_ref(float("nan"), 50, 6.0)
    assert nan[0] == ref[0] and nan[1] != nan[1] and ref[1] != ref[1]


def test_power_elapsed_table_equals_loop(gd):
    from bloonsim.analysis import _core
    from bloonsim.decision.belief import _elapsed

    rng = random.Random(5)
    pds = list(gd.powers.values())
    for _ in range(300):
        pd = rng.choice(pds)
        used = tuple(sorted(rng.randrange(0, 20000) for _ in range(rng.randrange(0, 3))))
        tick = (used[-1] if used else 0) + rng.randrange(0, 9000)
        cd = float(rng.choice((float(pd.max_cooldown), float(pd.max_cooldown) * 0.75, 0.0, 30.0)))
        fast = _elapsed(pd, used, tick, cd)
        _core.FAST_PATHS = False
        try:
            ref = _elapsed(pd, used, tick, cd)
        finally:
            _core.FAST_PATHS = True
        assert fast == ref


# ------------------------------------------------------------------------------------------------------------------
# cache invalidation
# ------------------------------------------------------------------------------------------------------------------

def test_lattice_memo_hits_and_invalidation(gd):
    """Same inputs: the same lattice object (one enumeration per decision for the gate, the think and the loop).
    Any input of the key changed: a new lattice equal to a fresh build. Covers the round (the sender's round
    counter), the loadout pricing (a Monkey Town, a spawn modifier with a cost multiplier), the cash (any change,
    not a band), the tick and the powers."""
    from bloonsim.decision import rushes
    from bloonsim.decision.rushes import LATTICE_STATS, PowerAvail, catalogue_key, lattice_for_state
    from bloonsim.match.snapshot import clone_state

    rushes.clear_caches()
    ms = _board(gd)
    kw = dict(spacing_options="allout,spaced:2", horizon_s=2.0, max_pairs=8)
    a = lattice_for_state(ms, ME, gd, cash=1500.0, **kw)
    b = lattice_for_state(clone_state(ms, drop_events=True), ME, gd, cash=1500.0, **kw)  # another belief, same tick
    assert a is b and LATTICE_STATS["hits"] == 1
    assert a.plans(256) is not a.plans(256)  # a copy each time: callers may mutate their list

    def fresh(state, **k):
        rushes.clear_caches()
        return [_plan_fields(p) for p in lattice_for_state(state, ME, gd, **k).plans(256)]

    def check(state, changed=True, **k):
        rushes.clear_caches()
        lattice_for_state(ms, ME, gd, cash=1500.0, **kw)  # the old key cached
        got = lattice_for_state(state, ME, gd, **k)
        assert (got is not None) and LATTICE_STATS["misses"] == (2 if changed else 1)
        assert [_plan_fields(p) for p in got.plans(256)] == fresh(state, **k)

    check(ms, cash=1500.01, **kw)  # cash: one cent is another lattice (exact, no band)
    check(ms, cash=1500.0, **{**kw, "horizon_s": 3.0})
    check(ms, cash=1500.0, powers=PowerAvail(1e9), **{k: v for k, v in kw.items()})
    check(ms, cash=1500.0, changed=False, **kw)
    later = clone_state(ms, drop_events=True)
    later.tick += 6
    check(later, cash=1500.0, **kw)
    # the round: the catalogue key changes (unlocks)
    r = clone_state(ms, drop_events=True)
    r.sides[ME].round.round = int(ms.sides[ME].round.round) + 8
    assert catalogue_key(r, ME, gd) != catalogue_key(ms, ME, gd)
    check(r, cash=1500.0, **kw)
    # the loadout pricing: a Monkey Town (eco x (1 + MTIM)) and a cost multiplier on the sender's own field
    mt = clone_state(ms, drop_events=True)
    tt, path, tier = mt.config.unknowns.monkey_town_upgrade
    t = next(iter(mt.sides[ME].towers.values()))
    t.type_name, t.upgrade_seq = tt, (path,) * tier
    assert catalogue_key(mt, ME, gd) != catalogue_key(ms, ME, gd)
    check(mt, cash=1500.0, **kw)
    sm = clone_state(ms, drop_events=True)
    from types import SimpleNamespace

    sm.sides[ME].spawn_modifiers = list(sm.sides[ME].spawn_modifiers) + [
        SimpleNamespace(params={"BloonCostMultiplier": 0.5}, remaining=1.0, interval_multiplier=1.0, id=99)]
    assert catalogue_key(sm, ME, gd) != catalogue_key(ms, ME, gd)
    check(sm, cash=1500.0, **kw)
    rushes.clear_caches()


def test_catalogue_cache_returns_the_catalogue(gd):
    from bloonsim.analysis.sends import catalogue
    from bloonsim.decision import rushes
    from bloonsim.decision.rushes import LATTICE_STATS, catalogue_cached
    from bloonsim.match.snapshot import clone_state

    rushes.clear_caches()
    ms = _board(gd)
    for side in (0, 1):
        c1 = catalogue_cached(ms, side, gd)
        assert c1 == tuple(catalogue(ms, side, gd))
        assert catalogue_cached(clone_state(ms, drop_events=True), side, gd) is c1
    assert LATTICE_STATS["catalogue_hits"] == 2 and LATTICE_STATS["catalogue_misses"] == 2
    r = clone_state(ms, drop_events=True)
    r.players[ME].send_unlock_reducers = int(r.players[ME].send_unlock_reducers) + 5
    assert catalogue_cached(r, ME, gd) == tuple(catalogue(r, ME, gd))
    assert LATTICE_STATS["catalogue_misses"] == 3
    rushes.clear_caches()


def test_warm_caches_fills_the_catalogues(gd):
    from bloonsim.decision import rushes
    from bloonsim.decision.rushes import LATTICE_STATS, catalogue_cached, warm_caches

    rushes.clear_caches()
    ms = _board(gd)
    warm_caches(ms, gd)
    n = LATTICE_STATS["catalogue_misses"]
    for side in (0, 1):
        catalogue_cached(ms, side, gd)
    assert n == 2 and LATTICE_STATS["catalogue_misses"] == 2
    rushes.clear_caches()


def test_live_estimate_memo_follows_belief_updates(gd):
    """One estimate per belief update: the same object while the belief is unchanged, a new one (equal to the
    reference computation) after ``update``."""
    from bloonsim.analysis import _core
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.belief import OpponentBelief
    from bloonsim.decision.bounds import live_estimate
    from bloonsim.decision.config import SearchConfig
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    class Recorder:
        name = "recorder"

        def __init__(self, inner):
            self.inner, self.obs, self.info = inner, [], None

        def reset(self, info):
            self.info = info
            self.inner.reset(info)

        def act(self, obs):
            self.obs.append(obs)
            return self.inner.act(obs)

    me, opp = Recorder(make_player("meta", gd)), make_player("meta", gd)
    cfg_m = MatchConfig(map_name="park", seed=1, max_round=8, core="cpp_full",
                        loadouts=(Loadout(loadout_towers(me.inner)), Loadout(loadout_towers(opp))))
    m = Match.new(cfg_m, gd)
    slots = (PlayerSlot(player=me, decision_period_ticks=6), PlayerSlot(player=opp, decision_period_ticks=6))
    start_players(m, slots)
    while m.result is None:
        drive(m, slots, 600)
    info = me.info
    bel = OpponentBelief(gd, info.player, map_name=info.map_name, map_side=info.my_map_side)
    cfg = SearchConfig()
    obs = me.obs
    for o in obs[: len(obs) // 2]:
        bel.update(o)
    e1 = live_estimate(bel, cfg)
    assert e1 is not None and live_estimate(bel, cfg) is e1
    for i, o in enumerate(obs[len(obs) // 2:]):
        bel.update(o)
        if i % 25:
            continue
        e = live_estimate(bel, cfg)
        assert live_estimate(bel, cfg) is e
        _core.FAST_PATHS = False
        try:
            ref = live_estimate(bel, cfg)
        finally:
            _core.FAST_PATHS = True
        assert e == ref and e is not e1
        e1 = e


# ------------------------------------------------------------------------------------------------------------------
# the bound (needs the engine: a bench board played by the SearchPlayer)
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.slow
def test_per_decision_python_overhead_bound(gd):
    """The anytime SearchPlayer defends the B3 ``base`` board (``tools/bench_verdicts.py`` boards scenario, in
    process) for 10 s after the rush's first spawn: the Python each decision spends outside its forks (act wall minus
    the time inside ``forkpool.run_job`` and the forkers' construction) has a median under 15 ms (measured 1.9 ms;
    think decisions about 10 ms)."""
    import sys
    from pathlib import Path

    tools = str(Path(__file__).resolve().parents[2] / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import bench_verdicts as bv

    from bloonsim.decision import forkpool, killfinder, player

    inside = [0.0]

    def timed(fn):
        def w(*a, **k):
            t0 = time.perf_counter()
            try:
                return fn(*a, **k)
            finally:
                inside[0] += time.perf_counter() - t0
        return w

    per: list[float] = []
    orig_act = player.SearchPlayer.act
    orig_run, orig_init = forkpool.run_job, killfinder.KillFinder.__init__

    def act(self, obs):
        inside[0] = 0.0
        t0 = time.perf_counter()
        out = orig_act(self, obs)
        per.append(time.perf_counter() - t0 - inside[0])
        return out

    try:
        player.SearchPlayer.act = act
        forkpool.run_job = timed(orig_run)
        killfinder.KillFinder.__init__ = timed(orig_init)
        bv.run_board(gd, "base", "anytime", 0, 0, seconds=10.0)
    finally:
        player.SearchPlayer.act = orig_act
        forkpool.run_job, killfinder.KillFinder.__init__ = orig_run, orig_init
    per.sort()
    assert len(per) > 100
    med = per[len(per) // 2]
    assert med < 0.015, f"median per-decision Python {med * 1e3:.1f} ms"
