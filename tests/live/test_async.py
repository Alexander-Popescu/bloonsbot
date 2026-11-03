"""Asynchronous thinks in the live loop (``bloonsim/live/thinker.py``, ``think_mode="deferred"``; branch
``live-async``, ``docs/live/G3_PLAN_2026-10-21.md`` §3.1 tests 6-9; docs/io/LIVE_MEMORY.md §10.4).

The synthetic trace of ``test_loop.py`` (park, round 8, 540 ticks, opponent sends) replayed through ``LiveLoop``:

* real time, every fork 50 ms slower (a 2-worker ``ForkPool`` behind a sleeping wrapper): the decisions never wait
  for a think (act wall p95 < 20 ms while the thinks run >= 300 ms on the think thread), a decision on every
  ``period_ticks`` frame, and no fork ever runs on the decider thread (``SearchPlayer._decider_forks_forbidden``);
* a result released 9 ticks after its ready tick finishes at the first act after its arrival, its lateness in the
  decision record and the latency row;
* a rush event cancels the periodic threat think in flight (never finished, ``cancelled`` in the latency row) and its
  own re-check applies at its own ready tick.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from bloonsim.match.actions import SendBloons

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import test_loop as tl  # noqa: E402  (the synthetic trace, the feed, the small budgets)

pytestmark = pytest.mark.needs_game_data

OVERRIDES = dict(tl.SMALL, react_stamp_ticks=11)


@pytest.fixture(scope="module")
def export(gd, tmp_path_factory):
    """The synthetic trace of ``test_loop.py`` (rebuilt here: fixtures do not cross modules)."""
    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
    from bloonsim.trace.writer import TraceWriter

    m = tl._match(gd)
    path = tmp_path_factory.mktemp("async") / "synthetic.btrace"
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


class _SlowForks:
    """A fork executor whose every record takes ``delay`` more seconds of wall time (the think thread sleeps, the
    GIL is free): the inner executor's sessions, prefetch off."""

    def __init__(self, inner, delay: float) -> None:  # noqa: ANN001
        self.inner = inner
        self.delay = float(delay)
        self.workers = int(getattr(inner, "workers", 0))
        self.forks = 0

    @property
    def stats(self):  # noqa: ANN201
        return self.inner.stats

    def open(self, forker):  # noqa: ANN001, ANN201
        outer = self
        s = self.inner.open(forker)

        class _S:
            lookahead = 0

            def prefetch(self, jobs):  # noqa: ANN001
                return None

            def prefetch_all(self, jobs):  # noqa: ANN001
                return None

            def result(self, job):  # noqa: ANN001, ANN201
                rec = s.result(job)
                time.sleep(outer.delay)
                outer.forks += 1
                return rec

            def results(self, jobs):  # noqa: ANN001, ANN201
                return [self.result(j) for j in jobs]

            def close(self):  # noqa: ANN201
                s.close()

        return _S()

    def close(self) -> None:
        self.inner.close()


def _q(xs, p):  # noqa: ANN001, ANN201
    s = sorted(xs)
    return s[min(len(s) - 1, int(round((len(s) - 1) * p)))]


# ------------------------------------------------------------------------------------------------------------------
# tests 6 and 9: real time, slow forks
# ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def realtime_run(gd, export):
    from bloonsim.decision.forkpool import ForkPool
    from bloonsim.live.loop import DryRunActuator, LiveLoop, make_search_player
    from bloonsim.live.thinker import ThreadRunner
    from bloonsim.match.match import match_info

    feed, clock = tl._feed(gd, export, fast=False, speed=1.0)
    pool = _SlowForks(ForkPool(gd, 2, verify_recipes=True), 0.05)
    lp = make_search_player(gd, 0, match_info(feed.importer.ms, gd, 0), clock=clock, overrides=OVERRIDES, pool=pool,
                            think_mode="deferred")
    assert isinstance(lp.player.think_runner, ThreadRunner) and lp.player.scfg.think_mode == "deferred"
    lp.player._decider_forks_forbidden = True
    loop = LiveLoop(feed, lp, DryRunActuator(clock), clock, realtime=True)
    assert loop.think_mode == "deferred" and lp.player.think_runner.lockstep is False
    try:
        summary = loop.run()
    finally:
        pool.close()
    return loop, lp, summary, pool


def test_decisions_never_wait_for_thinks(realtime_run):
    loop, lp, summary, pool = realtime_run
    rows = loop.log.rows
    assert summary["errors"] == 0, summary.get("first_errors")
    act = [r["think_ms"] for r in rows]
    p50, p95 = _q(act, 0.5), _q(act, 0.95)
    print(f"\nact wall over {len(act)} decisions: p50 {p50:.2f} ms, p95 {p95:.2f} ms, max {max(act):.1f} ms; "
          f"forks {pool.forks}; summary think_run_ms {summary['think_run_ms']}")
    assert p95 < 20.0, (p50, p95, sorted(act)[-8:])
    assert all(r["deadline_ms"] is None and not r["deadline_hit"] for r in rows)  # no deadline: the act never forks
    # a decision on every period_ticks frame (the event decisions keep the cadence from their own tick)
    ticks = summary["ticks"]
    assert abs(len(rows) - ticks / 6.0) <= 1.0 + summary["event"], (len(rows), ticks, summary["event"])
    fin = [t for r in rows for t in r["thinks_finished"] if not t[11]]
    assert fin, "thinks finished"
    # the threat thinks consume >= 6 records at 50 ms each (a kill think's count includes forks it never waits for:
    # pruned plans, the defender's sub-forks inside a worker)
    threat = [t for t in fin if t[1] == "threat"]
    assert threat and all(t[6] >= 300.0 for t in threat), [(t[0], t[6], t[8]) for t in fin]
    # the summary covers kill thinks too, which may wait on fewer than 6 slowed forks (and their lattice is native
    # since live-cpp-lattice), so only its max is bound by the threat thinks' 300 ms
    assert summary["think_run_ms"]["max"] >= 300.0, summary["think_run_ms"]
    # live-resident: the deferred thinks' forkers ship as recipes over resident beliefs (verified on the workers),
    # never as full bases (the prep stage edits no forker base); the rows' pool deltas add up to the pool's stats
    pool_sum = summary["pool"]
    print(f"pool over the run: {pool_sum}")
    assert pool_sum and pool_sum.get("base_sends", 0) == 0 and pool_sum.get("recipe_fallbacks", 0) == 0, pool_sum
    assert pool_sum.get("recipe_sends", 0) > 0 and pool_sum.get("belief_pickles", 0) > 0, pool_sum
    assert pool.stats.base_sends == 0 and pool.stats.recipe_fallbacks == 0
    for r in rows:
        assert r["think_mode"] == "deferred" and isinstance(r["round"], int)
        for t in r["thinks_launched"]:
            assert len(t) == 4 and t[3] > t[2]


def test_realtime_rush_event_think_is_not_cancelled(gd, export):
    """Real time (the live match's mode, ``lockstep`` off), every new wave a rush event, the periodic think long
    enough to be in flight at the event: the event cancels the periodic threat think (by design) but its own
    re-check runs and applies; an event think is cancelled only by a newer rush event before its ready tick (the
    newer re-check supersedes it). 2026-11-02: the "all threat thinks cancelled" finding on the Battles TV replays
    was the periodic thinks only (interchange Arena, 20000 ticks, 2 workers: 20 of 61 periodic threat and 12 of 111
    kill thinks cancelled, 33 of 33 event thinks finished)."""
    from bloonsim.decision.forkpool import ForkPool
    from bloonsim.live.loop import DryRunActuator, LiveLoop, make_search_player
    from bloonsim.match.match import match_info

    feed, clock = tl._feed(gd, export, fast=False, speed=1.0)
    pool = _SlowForks(ForkPool(gd, 2, verify_recipes=True), 0.02)
    lp = make_search_player(gd, 0, match_info(feed.importer.ms, gd, 0), clock=clock, pool=pool,
                            overrides=dict(OVERRIDES, rush_trigger="any", latency_ticks=120), think_mode="deferred")
    loop = LiveLoop(feed, lp, DryRunActuator(clock), clock, realtime=True)
    try:
        summary = loop.run()
    finally:
        pool.close()
    rows = loop.log.rows
    assert summary["errors"] == 0, summary.get("first_errors")
    rush = sorted(r["tick"] for r in rows if r["rush_event"])
    launched = {q[0]: q for r in rows for q in r["thinks_launched"]}
    ended = {e[0]: (r["tick"], e) for r in rows for e in r["thinks_finished"]}
    events = [q for q in launched.values() if q[1] == "event"]
    assert rush and events, (rush, list(launched))
    for qid, kind, launch, ready in events:
        if qid not in ended:
            continue  # in flight when the trace ended
        tick, e = ended[qid]
        if e[11]:  # cancelled: only by a newer rush event before its ready tick
            assert tick in rush and launch < tick < ready, (qid, tick, rush)
    assert summary["thinks_by_kind"]["event"]["finished"] >= 1, summary["thinks_by_kind"]
    assert summary["thinks_by_kind"].get("threat", {}).get("cancelled", 0) >= 1, summary["thinks_by_kind"]
    assert summary["thinks_time_stopped"] == sum(1 for r in rows for e in r["thinks_finished"] if e[10] and not e[11])
    applied = [v for r in lp.player.rush_events for v in r.get("vuln", ()) if "applied" in v]
    assert applied, lp.player.rush_events


def test_no_fork_on_the_decider_thread(realtime_run):
    loop, lp, summary, pool = realtime_run
    p = lp.player
    assert pool.forks > 0, "forks ran (on the think thread)"
    assert not [o for o in p.orders if "search_error" in o], p.orders[:5]
    assert not [n for n in p.notes if "decider thread" in n or "search failed" in n], p.notes[:5]
    assert summary["errors"] == 0
    # the guard does fire on the decider thread: a fork opened from inside act raises
    import threading

    from bloonsim.decision.player import _ForkGuard

    p._act_ident = threading.get_ident()
    try:
        with pytest.raises(RuntimeError, match="decider thread"):
            _ForkGuard(object(), p).open(None)
    finally:
        p._act_ident = None


# ------------------------------------------------------------------------------------------------------------------
# tests 7 and 8: lockstep loop with a planted runner / a superseding event
# ------------------------------------------------------------------------------------------------------------------

def _lockstep(gd, export, overrides, runner=None):  # noqa: ANN001, ANN201
    from bloonsim.decision.declog import MemorySink
    from bloonsim.live.loop import DryRunActuator, LiveLoop, make_search_player
    from bloonsim.match.match import match_info

    feed, clock = tl._feed(gd, export, fast=True)
    sink = MemorySink()
    lp = make_search_player(gd, 0, match_info(feed.importer.ms, gd, 0), workers=0, clock=clock,
                            overrides=overrides, think_mode="deferred", log_sink=sink, match_id="synthetic", seed=7)
    if runner is not None:
        lp.player.think_runner = runner
    loop = LiveLoop(feed, lp, DryRunActuator(clock), clock, realtime=False)
    try:
        summary = loop.run()
    finally:
        lp.forks.close()
    lp.player.log.close()
    assert summary["errors"] == 0, summary.get("first_errors")
    return loop.log.rows, summary, lp, sink.records


def test_late_result_applies_on_arrival(gd, export):
    from bloonsim.decision.declog import typed
    from bloonsim.decision.thinks import InlineRunner

    class LateRunner(InlineRunner):
        """The first periodic threat think's result arrives 9 ticks after its ready tick."""

        def __init__(self) -> None:
            super().__init__(deferred=True)
            self.target = None

        def submit(self, ticket, fn):  # noqa: ANN001
            if self.target is None and ticket.kind == "threat":
                self.target = ticket
            super().submit(ticket, fn)

        def ready(self, now_tick):  # noqa: ANN001, ANN201
            t = self.target
            hold = [d for d in self._done if t is not None and d[0] is t and now_tick < t.ready_tick + 9]
            self._done = [d for d in self._done if d not in hold]
            try:
                return super().ready(now_tick)
            finally:
                self._done = hold + self._done

    runner = LateRunner()
    rows, summary, lp, records = _lockstep(gd, export, OVERRIDES, runner)
    t = runner.target
    assert t is not None, "a periodic threat think was launched"
    ticks = [r["tick"] for r in rows]
    first_due = min(k for k in ticks if k >= t.ready_tick)
    arrival_act = min(k for k in ticks if k >= t.ready_tick + 9)
    late = arrival_act - first_due
    assert late >= 9
    row = next(r for r in rows if r["tick"] == arrival_act)
    entry = next(e for e in row["thinks_finished"] if e[0] == t.query_id)
    assert entry[4] == arrival_act and entry[5] == late and not entry[11], entry
    assert summary["thinks_late"] >= 1 and summary["late_ticks_periodic"]["max"] == late
    th = [x for d in typed(records)["decisions"] for x in d.thinks if x.get("query_id") == t.query_id]
    assert len(th) == 1 and th[0]["finish_tick"] == arrival_act and th[0]["late_ticks"] == late, th
    rec = next(r for r in lp.player.thinks if r.query_id == t.query_id)
    assert rec.finish_tick == arrival_act and rec.late_ticks == late
    # every other think was on time (the lockstep replay waits for every think due)
    others = [e for r in rows for e in r["thinks_finished"] if e[0] != t.query_id and not e[11]]
    assert others and all(e[5] == 0 for e in others)


def test_event_cancels_periodic_think(gd, export):
    from bloonsim.decision.declog import typed

    # every new wave is a rush event; the periodic think's latency long enough that it is in flight at the event
    rows, summary, lp, records = _lockstep(gd, export, dict(OVERRIDES, rush_trigger="any", latency_ticks=120))
    p = lp.player
    cancelled = [(r["tick"], e) for r in rows for e in r["thinks_finished"] if e[11]]
    per = [(tick, e) for tick, e in cancelled if e[1] == "threat"]
    assert per, cancelled
    ev_tick, e = per[0]
    qid = e[0]
    assert e[4] is None and ev_tick < e[3], "cancelled before its ready tick, never finished"
    assert summary["thinks_cancelled"] >= 1
    # never finished: no ThinkRecord, no decision-record think, no fork row of it
    assert not [t for t in p.thinks if t.query_id == qid]
    decs = typed(records)["decisions"]
    assert not [x for d in decs for x in d.thinks if x.get("query_id") == qid and not x.get("cancelled")]
    assert [x for d in decs for x in d.thinks if x.get("query_id") == qid and x.get("cancelled")]
    assert not [f for f in typed(records)["forks"] if f.ids["query_id"] == qid]
    # the event's re-check ran and applied at its own ready tick (rush_latency_ticks after the event)
    ev = [t for t in p.thinks if t.query_id and t.query_id.startswith("event@")]
    assert ev, [t.query_id for t in p.thinks]
    for t in ev:
        assert t.ready_tick == t.launch_tick + p.scfg.rush_latency_ticks
        assert t.finish_tick == min(k["tick"] for k in rows if k["tick"] >= t.ready_tick) and t.late_ticks == 0
    applied = [v for r in p.rush_events for v in r.get("vuln", ()) if v.get("mode") == "hold" and "applied" in v]
    assert applied and all(v["applied"] >= v["ready"] for v in applied)
