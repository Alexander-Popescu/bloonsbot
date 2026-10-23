"""[C10-1b] The shadow attacker field wired into the forkers (``docs/simulator/C10_PLAN_2026-10-21.md`` §2.2).

A no-rush baseline records the attacker's round flow (``ForkJob.reference``); later forks of the same base run with
the attacker's field shadowed while valid and are re-run on both fields when the shadow is refused or marked, so
every record must equal the two-field record. Checked:

* the B3 boards (``test_vulnfinder``): every single reaction (and none) on each board's named plan and the
  no-reaction fork of the first 8 lattice plans, shadow vs two-field: outcomes equal, most forks valid shadows;
* planted fallbacks: a reference of another base (``refused:HASH``), a reference shorter than the horizon
  (``skip:HORIZON``), a mark during the run (``fallback:CASH``, then ``skip:LEARNED`` for the plan's other forks),
  a reference whose round starts were cut (off the reference): the record is the two-field one every time;
* the batch forker (``run_forks(shadow=)``): records shadow on == off, in process and on a 3-worker pool, with the
  shadow counters of ``PoolStats``; the in-match finders (``find_kill`` / ``find_vulnerabilities(shadow=True)``)
  equal to their two-field runs;
* the decision fixtures replayed with ``fork_shadow=1``, on 0 and 8 fork workers: byte-equal records.
"""

from __future__ import annotations

import pytest

from bloonsim.decision.declog import MemorySink, PositionRecord, diff_records, read_log, strip_volatile
from bloonsim.decision.forkpool import InProcessExecutor

pytestmark = pytest.mark.needs_game_data

ME = 1


def _vuln_cases(gd):
    """(board, forker, policy, [(label, plan, reaction set)]) of the B3 boards (test_vulnfinder)."""
    import test_vulnfinder as tv

    named = {"base": (1500.0, "16xPinkGroup1|allout|boost:first", dict(min_rbe=60.0)),
             "rhs": (1100.0, "6xWhiteSpaced1+r|allout", dict(track_fraction=tv.RHS_TRACK)),
             "farms": (1100.0, "18xBlackSpaced1|allout|boost:first", {})}
    out = []
    for kind, (cash, key, kw) in named.items():
        ms, pol, vf, cat = tv.setup(gd, kind, cash, **kw)
        plan, plans = tv.plan_named(gd, ms, cash, key)
        cases = [(f"{plan.key}/none", plan, ())] + [(f"{plan.key}/{r.key}", plan, (r,)) for r in cat.values()]
        cases += [(f"{p.key}/none", p, ()) for p in plans[:8]]
        out.append((kind, ms, pol, vf, cases))
    return out


def _forget(forker):
    """Drop the forker's shadow learning (``killfinder.shadow_learned``): the next fork tries its own shadow."""
    forker.__dict__.pop("_shadow_fail", None)
    forker.__dict__.pop("_shadow_stat", None)


def _baseline(vf, pol, tick, cases):
    hz = max(vf.horizon_end(p) for _, p, _ in cases)
    b = vf.run_vuln(None, pol.fork_copy((), tick), set_key="baseline", end_tick=hz, reference=True)
    assert b.shadow_ref is not None and b.shadow_ref.t_end >= hz and b.shadow_ref.taint is None
    return b


def test_b3_vuln_forks_shadow_equals_two_field(gd):
    from bloonsim.decision.reactions import reaction_set_key

    n = valid = 0
    seen: dict[str, int] = {}
    for kind, ms, pol, vf, cases in _vuln_cases(gd):
        b = _baseline(vf, pol, ms.tick, cases)
        plain = vf.run_vuln(None, pol.fork_copy((), ms.tick), set_key="baseline", end_tick=b.end_tick)
        assert plain.as_dict() == b.as_dict()  # recording the reference is passive
        for label, plan, rs in cases:
            want = vf.run_vuln(plan, pol.fork_copy(rs, ms.tick), set_key=reaction_set_key(rs))
            _forget(vf)  # every case tries its own shadow
            got = vf.run_vuln(plan, pol.fork_copy(rs, ms.tick), set_key=reaction_set_key(rs),
                              shadow_ref=b.shadow_ref)
            assert got.as_dict() == want.as_dict(), (kind, label, got.shadow, got.as_dict(), want.as_dict())
            assert got.shadow, (kind, label)
            n += 1
            valid += got.shadow == "on"
            seen[got.shadow] = seen.get(got.shadow, 0) + 1
    print(f"B3 boards: {n} forks, {valid} valid shadows ({100 * valid / n:.0f} %), {seen}")
    assert valid >= n // 2, seen


def test_planted_fallbacks_give_the_two_field_record(gd, monkeypatch):
    from bloonsim.fast.rollout import Rollout

    kind, ms, pol, vf, cases = _vuln_cases(gd)[1]  # rhs: Red Hot Spikes holds the named plan
    b = _baseline(vf, pol, ms.tick, cases)
    ref = b.shadow_ref
    label, plan, rs = cases[0]
    want = vf.run_vuln(plan, pol.fork_copy(rs, ms.tick)).as_dict()

    def run(r, **kw):
        _forget(vf)
        o = vf.run_vuln(plan, pol.fork_copy(rs, ms.tick), shadow_ref=r, **kw)
        assert o.as_dict() == want, (o.shadow, o.as_dict(), want)
        return o

    assert run(ref).shadow == "on"
    assert run(ref._replace(base_hash=ref.base_hash ^ 1)).shadow == "refused:HASH"
    assert run(ref._replace(t_end=ref.t0 + 60)).shadow == "skip:HORIZON"
    cut = run(ref._replace(starts=ref.starts[:1], completions=ref.completions[:1], draws=ref.draws[:1]))
    assert cut.shadow in ("on", "fallback:ROUND"), cut.shadow  # off the reference: valid until a deadline
    # a mark during the run: the attempt is discarded and the fork re-run on both fields; the plan's next fork on
    # this forker does not try again
    step = Rollout.step
    marked = []

    def mark_once(self, n=1, *, stop=None):
        if self.shadow_slot is not None and not marked:
            marked.append(self.tick)
            self._sim.shadow_mark("CASH")
        return step(self, n, stop=stop)

    monkeypatch.setattr(Rollout, "step", mark_once)
    o = run(ref)
    assert marked and o.shadow == "fallback:CASH"  # (marked before its first tick: 0 ticks shadowed)
    o2 = vf.run_vuln(plan, pol.fork_copy(rs, ms.tick), shadow_ref=ref)
    assert o2.shadow == "skip:LEARNED" and o2.as_dict() == want
    # the kill finder: the same mark, the same two-field record
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.decision.rushes import lattice_for_state

    kf = KillFinder(ms, 1 - ME, gd, reactions=("tower_boost", "sell_buy", "income"))
    kplan = lattice_for_state(ms, ME, gd, cash=float(ms.players[ME].cash), max_variants=4, max_pairs=2).plans(1)[0]
    kb = kf.run(None, end_tick=kf.horizon_end(kplan), reference=True)
    kwant = kf.run(kplan, kf.reactions)
    marked.clear()
    kgot = kf.run(kplan, kf.reactions, shadow_ref=kb.shadow_ref)
    assert kgot == kwant and kgot.shadow == "fallback:CASH"
    monkeypatch.setattr(Rollout, "step", step)
    _forget(kf)
    kgot = kf.run(kplan, kf.reactions, shadow_ref=kb.shadow_ref)
    assert kgot == kwant and kgot.shadow in ("on", "fallback:ROUND", "fallback:NEW_ID"), kgot.shadow
    assert kgot.choices == kwant.choices and kgot.subforks == kwant.subforks


def test_income_reaction_never_upgrades_into_a_refused_tier(gd, monkeypatch):
    """The kill finder's ``income`` reaction on an opponent Heli 0/3 with the cash for 0/4 (NATIVE_GAPS §4.3): its
    "big" option (``_upgrades_dearest_first``) and its gate (``_cheapest_upgrade``) skip 0/3 -> 0/4, which the C++
    engine refuses; the native tiers stay; a kill fork with the reaction runs natively (no ``error``).
    [sim-heli-chinook] Heli x/4 is native now, so the refusal is planted as in ``test_native_guard``
    (``tests/fast/helpers.refuse_tiers``), with the ``upgrade_native`` memo swapped for an empty one for this test
    only (monkeypatch restores the untouched original afterwards, so no verdict leaks in or out)."""
    import weakref

    import test_native_guard as ng

    from bloonsim.decision.killfinder import KillFinder, _cheapest_upgrade, _upgrades_dearest_first
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.fast import bridge
    from tests.fast.helpers import refuse_tiers

    monkeypatch.setattr(bridge, "_UPGRADE_NATIVE", weakref.WeakKeyDictionary())
    refuse_tiers(monkeypatch, "HeliPilot", min_tier=4)
    ms = ng._board(gd, theirs=(("HeliPilot", (1, 1, 1)), ("DartMonkey", ())), cash=(4000.0, 30000.0))
    h3 = ng._ids(ms, 1, "HeliPilot")[0]
    dart = ng._ids(ms, 1, "DartMonkey")[0]
    bigs = _upgrades_dearest_first(ms, gd, 1, 30000.0)
    assert 1 not in ng._upgrades(bigs, h3), bigs  # never 0/3 -> 0/4
    assert ng._upgrades(bigs, h3) and ng._upgrades(bigs, dart), bigs  # the native tiers are still bought
    heli_04 = float(gd.towers["HeliPilot"].upgrade_prices[1][3]) * float(gd.rules.price_modifier)
    only = ng._board(gd, theirs=(("HeliPilot", (1, 1, 1, 0, 0)),), cash=(4000.0, 30000.0))  # 2/3: only 2/4 left
    assert _cheapest_upgrade(only, gd, 1) is None, heli_04
    kf = KillFinder(ms, 1, gd, reactions=("income",), attacker_cash=4000.0)
    plan = lattice_for_state(ms, 0, gd, cash=4000.0, max_variants=4, max_pairs=2).plans(1)[0]
    f = kf.run(plan, kf.reactions)
    assert f.verdict != "error", f.note


# ------------------------------------------------------------------------------------------------------------------
# the batch forker and the in-match finders
# ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def positions(gd):
    from bloonsim.decision.positions import record_streams, replay_positions, sample_positions
    from bloonsim.match.pool import meta_jobs

    streams = record_streams(meta_jobs(2, maps=("park",), max_round=14, seed=1), workers=0, gd=gd)
    pos = sample_positions(streams, buckets=(13,), per_bucket=1, sides=(0, 1), seed=1, workers=0, gd=gd)
    return list(replay_positions(pos, streams, workers=0, gd=gd))


def _specs():
    from bloonsim.match.forks import KillSpec, VulnSpec

    return [KillSpec(max_plans=4, sets=("none", "joint", "single"), sets_when="always",
                     lattice=dict(max_variants=4, max_pairs=2)),
            VulnSpec(max_plans=4, sets=("none", "joint", "single"))]


def test_run_forks_shadow_on_equals_off_inline_and_pool(gd, positions):
    from bloonsim.decision.forkpool import ForkPool
    from bloonsim.match.forks import run_forks

    pos = [p for p, _ in positions]

    def forks(sink):
        return [strip_volatile(r, versions=True) for r in sink.by_type("fork")]

    off, on = MemorySink(), MemorySink()
    st_off = run_forks(pos, _specs(), workers=0, states=positions, gd=gd, sink=off, shadow=False)
    st_on = run_forks(pos, _specs(), workers=0, states=positions, gd=gd, sink=on, shadow=True)
    assert len(forks(off)) == st_off.forks > 0 and forks(on) == forks(off)
    assert st_off.pool["shadow_forks"] == 0 and not st_off.pool["shadow_fallbacks"]
    sh = st_on.pool
    asked = sh["shadow_forks"] + sum(sh["shadow_fallbacks"].values())
    assert sh["shadow_forks"] > 0 and sh["shadow_ticks"] > 0
    assert asked == st_on.forks - 2 * len(pos)  # every fork but the units' baselines asked for a shadow
    print(f"run_forks: {st_on.forks} forks, {sh['shadow_forks']} valid shadows of {asked}, "
          f"fallbacks {sh['shadow_fallbacks']}")
    with ForkPool(gd, 3) as pool:
        pooled = MemorySink()
        st3 = run_forks(pos, _specs(), batch=5, states=positions, gd=gd, sink=pooled, executor=pool, shadow=True)
        assert forks(pooled) == forks(off)
        assert pool.stats.shadow_forks > 0 and st3.forks == st_off.forks


def test_in_match_finders_shadow_on_equals_off(gd, positions):
    from bloonsim.decision.killfinder import KillBudget, find_kill
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities, opponent_plans

    used = 0
    for p, ms in positions[:2]:
        me = int(p.side)
        cash = float(ms.players[me].cash)
        plans = lattice_for_state(ms, me, gd, cash=cash, max_variants=4, max_pairs=2).plans(6)
        bud = KillBudget(max_forks=10 ** 6, refine_forks=0, stop_at_first_robust=False, prune_margin=None,
                         cost_prune=False)
        res = {}
        for sh in (False, True):
            ex = InProcessExecutor()
            r = find_kill(ms, 1 - me, plans, bud, gd=gd, attacker_cash=cash, executor=ex, shadow=sh,
                          reactions=("tower_boost", "red_hot_spikes", "sell_buy", "income"))
            res[sh] = {k: v for k, v in r.as_dict().items() if k != "wall_s"}
            used += ex.stats.shadow_forks + sum(ex.stats.shadow_fallbacks.values())
        assert res[True] == res[False]
        opp = float(ms.players[1 - me].cash)
        vplans = opponent_plans(ms, me, gd, cash=opp, max_plans=4)
        rep = {}
        for sh in (False, True):
            ex = InProcessExecutor()
            pol = ReactionPolicy(gd, me, ReactionConfig())
            r = find_vulnerabilities(ms, me, vplans, pol, VulnBudget(max_forks=10 ** 6, prune=False), gd=gd,
                                     opp_cash=opp, tolerance=int(int(ms.players[me].lives) * 0.1), executor=ex,
                                     shadow=sh, start_offsets=(0, 6))
            rep[sh] = ({k: v for k, v in r.as_dict().items() if k != "wall_s"}, r.trace)
            used += ex.stats.shadow_forks + sum(ex.stats.shadow_fallbacks.values())
        assert rep[True] == rep[False]
    assert used > 0


# ------------------------------------------------------------------------------------------------------------------
# the decision fixtures with fork_shadow on
# ------------------------------------------------------------------------------------------------------------------

def _replay_shadowed(gd, path, workers, monkeypatch):
    """The fixture's position replayed with its preset plus ``fork_shadow=True`` (the position, hence the match id
    in the records, unchanged): (fixture records, new records, every consumed record's shadow status)."""
    from dataclasses import replace

    import test_declog as td

    from bloonsim.decision import config, forkpool

    note = forkpool.PoolStats.note_shadow
    seen = []

    def counting(self, rec):
        seen.append(str(getattr(rec, "shadow", "") or ""))
        return note(self, rec)

    plain = config.preset
    monkeypatch.setattr(forkpool.PoolStats, "note_shadow", counting)
    monkeypatch.setattr(config, "preset", lambda name: replace(plain(name), fork_shadow=True))
    orig = read_log(path)
    pos = PositionRecord.from_dict(orig[0]["position"])
    sink = MemorySink(volatile=False)
    td.rd.play_position(pos, gd, sink, workers=workers)
    return orig, sink.records, seen


def test_decision_fixtures_replay_with_fork_shadow(gd, monkeypatch):
    import test_declog as td

    files = sorted(td.FIXTURES.glob("decisions_*.jsonl*"))
    assert len(files) >= 5, files
    total = []
    for path in files:
        orig, new, seen = _replay_shadowed(gd, path, 0, monkeypatch)
        diffs = diff_records(orig[1:], new[1:])  # the header names the preset (and its compute hash)
        assert not diffs, (path.name, diffs[:10])
        total += seen
    from collections import Counter

    print(f"fixtures with fork_shadow: {len(total)} forks consumed, shadow status {dict(Counter(total))}")
    assert total.count("on") > 0


def test_b3_fixture_with_fork_shadow_on_eight_workers(gd, monkeypatch):
    import test_declog as td

    path = next(p for p in sorted(td.FIXTURES.glob("decisions_*.jsonl*")) if "b3" in p.name)
    orig, new, seen = _replay_shadowed(gd, path, 8, monkeypatch)
    diffs = diff_records(orig[1:], new[1:])
    assert not diffs, diffs[:10]
    assert sum(1 for s in seen if s) > 0  # the pool's forks asked for shadows (the parent counts them)
