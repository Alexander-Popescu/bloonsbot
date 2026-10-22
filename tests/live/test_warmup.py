"""Warm-up before the clock, completed (branch ``live-warm``, docs/live/G3_PLAN_2026-10-21.md §3.8).

``LiveLoop.run(warm_up=True)`` calls ``LivePlayer.warm_up`` -> ``SearchPlayer.warm_up`` (exact caches only) and then
``ForkPool.warm`` on the resolved executor (every worker compiles the map's static tables) before ``t_start``. The
synthetic trace of ``test_loop.py`` (park, round 8, both boards built, two opponent sends) is replayed with its first
frame imported before the loop starts (a match in progress, as ``live/run.py`` starts the loop once ``open_live``
has imported the setup records), so the warm-up sees the state the first decision sees one tick later:

* the decision records and fork records are equal with and without the warm-up (inline and deferred, in-process;
  deferred on a 2-worker pool, whose workers answered ``ForkPool.warm`` before the clock);
* after the warm-up the first threat think builds no spot-planner table (mask-valid, coverage / score, the fine
  planner), no send catalogue and no horizon table (the lattice's cash-independent part, the route tables): the
  counters are read from the caches themselves, not from timing. The cold run (no warm-up, caches cleared) builds
  them, so the counters see a build. The first-think prep / run wall before and after is printed, not asserted;
* the player's warm-up forks nothing, submits no think and leaves every plain attribute of the decision state, the
  noted base hash of the decision log and the notes as they were.
"""

from __future__ import annotations

import statistics
import sys
from pathlib import Path

import pytest

from bloonsim.match.actions import SendBloons

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import test_loop as tl  # noqa: E402  (the synthetic match, the feed, the small budgets)

pytestmark = pytest.mark.needs_game_data

OVERRIDES = dict(tl.SMALL, react_stamp_ticks=11)
MATCH_ID = "synthetic-warm"
SEED = 7


@pytest.fixture(scope="module")
def export(gd, tmp_path_factory):
    """The synthetic trace of ``test_loop.py`` (rebuilt here: fixtures do not cross modules)."""
    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
    from bloonsim.trace.writer import TraceWriter

    m = tl._match(gd)
    path = tmp_path_factory.mktemp("warmup") / "synthetic.btrace"
    ex = SimExporter(m.gd, dead=install_dead_task_recorder(m))
    with TraceWriter(path, header_extra={"match": {"index": 0, "local_slot": 0, "spectating": False,
                                                   "source": "bloonsim"}}, chunk_bytes=16384) as w:
        w.records(ex.header_records(m.state))
        for k in range(tl.TICKS):
            if k in tl.SENDS:
                m.submit(1, [SendBloons(tl.SENDS[k])], at_tick=m.state.tick)
            m.step()
            for slot in (0, 1):
                w.records(ex.frame_records(m.state, slot))
    return path, m.state.config, (ex.tower_names, ex.power_names)


def _feed(gd, export):
    """The lockstep feed with its first frame imported before the loop (the warm-up's state is that frame's)."""
    from bloonsim.live.memobs import import_snapshot

    feed, clock = tl._feed(gd, export, fast=True)
    import_snapshot(next(feed.it), feed.importer)
    return feed, clock


def _player(gd, feed, clock, *, think_mode, workers=0, sink=None):
    from bloonsim.live.loop import make_search_player
    from bloonsim.match.match import match_info

    return make_search_player(gd, 0, match_info(feed.importer.ms, gd, 0), workers=workers, clock=clock,
                              overrides=OVERRIDES, log_sink=sink, match_id=MATCH_ID, seed=SEED, think_mode=think_mode)


def _run(gd, export, *, warm, think_mode="inline", workers=0, on_loop=None):
    """One lockstep pass: dict(rows, summary, lp, records, loop)."""
    from bloonsim.decision.declog import MemorySink
    from bloonsim.live.loop import DryRunActuator, LiveLoop

    feed, clock = _feed(gd, export)
    sink = MemorySink()
    lp = _player(gd, feed, clock, think_mode=think_mode, workers=workers, sink=sink)
    loop = LiveLoop(feed, lp, DryRunActuator(clock), clock, realtime=False, warm_up=warm)
    if on_loop is not None:
        on_loop(loop, lp)
    try:
        summary = loop.run()
    finally:
        lp.forks.close()
    lp.player.log.close()
    return dict(rows=loop.log.rows, summary=summary, lp=lp, records=sink.records, loop=loop)


def _assert_same_records(a, b):
    from bloonsim.decision.declog import diff_records, strip_volatile, typed

    assert a["summary"]["errors"] == 0 and b["summary"]["errors"] == 0
    ta = typed(a["records"])
    assert ta["decisions"] and ta["forks"], "the feed exercises the finders"
    diffs = diff_records(a["records"], b["records"])
    assert not diffs, diffs[:20]
    assert len(a["records"]) == len(b["records"])
    for x, y in zip(a["records"], b["records"]):
        assert strip_volatile(x, versions=True) == strip_volatile(y, versions=True)
    assert [(r["kind"], r["tick"], r["actions"]) for r in a["rows"]] == \
        [(r["kind"], r["tick"], r["actions"]) for r in b["rows"]]
    return ta


# ------------------------------------------------------------------------------------------------------------------
# records
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("think_mode", ["inline", "deferred"])
def test_records_equal_with_and_without_warm_up(gd, export, think_mode):
    cold = _run(gd, export, warm=False, think_mode=think_mode)
    warm = _run(gd, export, warm=True, think_mode=think_mode)
    s = warm["summary"]
    assert s["warm_up_error"] is None and s["warm_player_ms"] is not None
    assert s["warm_pool_ms"] is None and s["warm_pool_workers_ms"] is None  # in-process: no pool to warm
    assert s["warm_up_ms"] == s["warm_player_ms"]
    assert cold["summary"]["warm_up_ms"] is None and cold["summary"]["warm_player_ms"] is None
    assert not [n for n in warm["lp"].player.notes if n.startswith("warm_up")], warm["lp"].player.notes
    t = _assert_same_records(cold, warm)
    print(f"\n{think_mode}: {len(warm['rows'])} decisions, {len(t['decisions'])} decision records, "
          f"{len(t['forks'])} fork records equal with and without the warm-up "
          f"(warm_player_ms {s['warm_player_ms']})")


def test_pool_workers_warmed_before_the_clock(gd, export):
    """Deferred on a 2-worker pool (the live default mode): every worker answered ``ForkPool.warm`` before
    ``t_start`` and before any frame; the records equal the run without the warm-up."""
    calls = []

    def hook(loop, lp):
        pool = lp.forks.inner
        assert pool.workers == 2
        inner_warm = pool.warm

        def warm(state, ticks=60):
            calls.append((loop.t_start, loop.frames, int(ticks)))
            return inner_warm(state, ticks=ticks)

        pool.warm = warm

    warm = _run(gd, export, warm=True, think_mode="deferred", workers=2, on_loop=hook)
    cold = _run(gd, export, warm=False, think_mode="deferred", workers=2)
    s = warm["summary"]
    assert s["warm_up_error"] is None, s["warm_up_error"]
    assert calls == [(None, 0, 60)], calls
    assert s["warm_pool_ms"] is not None and s["warm_pool_ms"] > 0.0
    assert len(s["warm_pool_workers_ms"]) == 2 and all(x > 0.0 for x in s["warm_pool_workers_ms"])
    assert s["warm_up_ms"] == round(s["warm_player_ms"] + s["warm_pool_ms"], 2)
    assert cold["summary"]["warm_pool_ms"] is None
    _assert_same_records(cold, warm)
    first = [e for r in warm["rows"] for e in r["thinks_finished"] if not e[11]]
    first_cold = [e for r in cold["rows"] for e in r["thinks_finished"] if not e[11]]
    print(f"\n2 workers: warm_player_ms {s['warm_player_ms']}, warm_pool_ms {s['warm_pool_ms']} "
          f"(workers {s['warm_pool_workers_ms']}); first think run_ms cold {first_cold[0][6]} -> warm {first[0][6]} "
          f"({first[0][1]})")


# ------------------------------------------------------------------------------------------------------------------
# the first threat think builds no table
# ------------------------------------------------------------------------------------------------------------------

def _tables(sp):
    """What the first threat think could build, read from the caches: the spot planner's mask-valid and score
    tables (and whether the fine planner exists), the send catalogue's misses, the lattice's cash-independent part
    and the route tables of the horizon (``rush_tail_s`` / ``sent_route_length``), the reaction catalogue's misses."""
    from bloonsim.decision import reactions, rushes
    from bloonsim.engine import paths

    pl = sp.planner
    return {"planner_valid": set(pl._valid), "planner_cov": set(pl._cov), "planner_min_dist": pl._min_dist is not None,
            "fine_planner": sp._fine_planner is not None,
            "send_catalogue": rushes.LATTICE_STATS["catalogue_misses"],
            "lattice_static": set(rushes._STATIC), "routes": set(paths._ROUTE_CACHE),
            "reaction_catalogue": reactions.CATALOGUE_STATS["misses"]}


def _builds(a, b):
    out = {}
    for k, v in a.items():
        w = b[k]
        out[k] = len(w - v) if isinstance(v, set) else int(w and not v) if isinstance(v, bool) else int(w - v)
    return out


def _probe_run(gd, export, warm, monkeypatch):
    """Inline, in-process, caches cleared first: the builds and wall of every periodic threat think's prep and
    run (the first one is the match's first think)."""
    import time

    from bloonsim.decision import player as P
    from bloonsim.decision import reactions, rushes

    rushes.clear_caches()
    reactions.clear_catalogue_cache()
    prep_rows, run_rows = [], []
    orig_prep, orig_run = P.SearchPlayer._prep_threat, P.run_threat

    def prep(self, obs, event=None, survive=False):
        a = _tables(self)
        t0 = time.perf_counter()
        out = orig_prep(self, obs, event, survive)
        prep_rows.append((int(obs.tick), event is None and not survive, 1000.0 * (time.perf_counter() - t0),
                          _builds(a, _tables(self)), self))
        return out

    def run(inp, stop, ctx):
        sp = prep_rows[-1][4]
        a = _tables(sp)
        t0 = time.perf_counter()
        out = orig_run(inp, stop, ctx)
        run_rows.append((int(inp.tick), 1000.0 * (time.perf_counter() - t0), _builds(a, _tables(sp))))
        return out

    monkeypatch.setattr(P.SearchPlayer, "_prep_threat", prep)
    monkeypatch.setattr(P, "run_threat", run)
    try:
        res = _run(gd, export, warm=warm, think_mode="inline")
    finally:
        monkeypatch.undo()
    assert res["summary"]["errors"] == 0, res["summary"].get("first_errors")
    assert prep_rows and run_rows and prep_rows[0][1], "the first think of the feed is a periodic threat think"
    return prep_rows, run_rows, res


def test_first_threat_think_builds_no_table_after_warm_up(gd, export, monkeypatch):
    cold_prep, cold_run, _ = _probe_run(gd, export, False, monkeypatch)
    warm_prep, warm_run, res = _probe_run(gd, export, True, monkeypatch)
    assert cold_prep[0][0] == warm_prep[0][0] == res["rows"][0]["tick"], "the first decision's think"
    cold_b = {k: cold_prep[0][3][k] + cold_run[0][2][k] for k in cold_prep[0][3]}
    warm_b = {k: warm_prep[0][3][k] + warm_run[0][2][k] for k in warm_prep[0][3]}
    # the cold first think builds them (the counters see a build) ...
    assert cold_b["planner_valid"] > 0 and cold_b["planner_cov"] > 0
    assert cold_b["send_catalogue"] > 0 and cold_b["lattice_static"] > 0
    # ... after the warm-up it builds none of them
    for k in ("planner_valid", "planner_cov", "planner_min_dist", "fine_planner", "send_catalogue",
              "lattice_static", "routes"):
        assert warm_b[k] == 0, (k, warm_b)
    # the reaction catalogue is keyed on the power trackers' elapsed cooldown, which moves every tick while a power
    # cools down (here: boosts 15.02 s at the warm-up, 15.03 s at the think): one build of 0.03-0.1 ms, warmed
    # exactly only when the trackers stand still; reported, not asserted to be 0
    assert warm_b["reaction_catalogue"] <= 1
    later = [r[2] for r in warm_prep[1:] if r[1]]
    print(f"\nfirst threat think (tick {warm_prep[0][0]}): prep {cold_prep[0][2]:.1f} -> {warm_prep[0][2]:.1f} ms, "
          f"run {cold_run[0][1]:.1f} -> {warm_run[0][1]:.1f} ms (cold -> warm-up); later periodic threat preps p50 "
          f"{statistics.median(later):.1f} ms (n={len(later)}); builds cold {cold_b}; warm {warm_b}; "
          f"warm_player_ms {res['summary']['warm_player_ms']}")


# ------------------------------------------------------------------------------------------------------------------
# the player's contract
# ------------------------------------------------------------------------------------------------------------------

_PLAIN = (bool, int, float, str, type(None), list, tuple, dict, set, frozenset)


@pytest.mark.parametrize("think_mode", ["inline", "deferred"])
def test_player_warm_up_changes_no_decision_state(gd, export, think_mode):
    from bloonsim.decision.declog import MemorySink
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.observation import build_observation

    feed, clock = _feed(gd, export)
    lp = _player(gd, feed, clock, think_mode=think_mode, sink=MemorySink())
    sp = lp.player
    try:
        imp = feed.importer
        obs = build_observation(imp.ms, gd, 0, memory_visibility(), max(0, int(imp.ms.tick) - 1))

        def no(*_a, **_k):
            raise AssertionError("the warm-up forked or submitted a think")

        lp.forks.open = no
        sp.think_runner.submit = no
        sp.log._base_hash = 12345
        before = {k: repr(v) for k, v in vars(sp).items() if isinstance(v, _PLAIN)}
        n_records = len(sp.log.sink.records)
        assert lp.warm_up(obs, imp.fork())
        after = {k: repr(v) for k, v in vars(sp).items() if isinstance(v, _PLAIN)}
        changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        assert not changed, changed
        assert sp.log._base_hash == 12345
        assert len(sp.log.sink.records) == n_records  # no record written
        assert lp.view.state is None
        assert sp.planner._valid and sp.planner._cov, "the warm-up filled the spot planner's tables"
    finally:
        lp.forks.close()
