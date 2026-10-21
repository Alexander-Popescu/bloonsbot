"""The real-time decision loop (``bloonsim.live.loop``, docs/io/LIVE_MEMORY.md section 10).

A headless match (park, round 8, both boards with a Bloonchipper and an Apprentice; the opponent sends green
and yellow waves) is exported every tick with the recorder's encoder and replayed through ``ReplayFeed``:

* "as fast as possible" (the trace's tick clock, lockstep): the same action sequence and the same decisions on two
  runs, in-process forks and a 2-worker pool;
* the latency log has the documented fields;
* in real time, a new opponent send cancels a running periodic think and the next decision is the event's;
* the deadline: a think stopped by it returns the finder's partial verdict (a tiny fork budget, a fake clock that
  advances one second per fork) and closes the decision cycle.
"""

from __future__ import annotations

import json
import time

import pytest

from bloonsim.match.config import Loadout, MatchConfig

pytestmark = pytest.mark.needs_game_data

META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
#: small budgets: the tests check the plumbing, not the verdicts
SMALL = dict(vuln_forks=6, vuln_plans=6, threat_offset_budget=1.0, kill_finder_forks=6, kill_finder_plans=32,
             vuln_fix_forks=4, threat_start_offsets="0", kill_finder_refine=2)
#: opponent sends (export step -> bloonset): a green pair early, a yellow cluster later (pink is locked at round 8)
SENDS = {40: "GreenGroup1", 41: "GreenGroup1", 300: "YellowGroup1", 301: "YellowGroup1", 302: "YellowGroup1"}
TICKS = 540


def _spot(side, tower, k=0):
    from bloonsim.maps_ai.book import load_book, side_spots

    return side_spots(load_book(), "park", side)[tower][k]


def _match(gd):
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    def board(side):
        x, y = _spot(side, "Bloonchipper")
        wx, wy = _spot(side, "MonkeyApprentice")
        return (TowerSpec("Bloonchipper", x, y, (0, 0)), TowerSpec("MonkeyApprentice", wx, wy, (1,)))

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1)
    sc = Scenario(config=cfg, round=8, time_into_round=0.0,
                  players=(PlayerSpec(cash=1500.0, income=300.0, lives=150, towers=board("left")),
                           PlayerSpec(cash=6000.0, income=300.0, lives=150, towers=board("right"))))
    return Match.from_state(build_state(sc, gd), gd)


@pytest.fixture(scope="module")
def export(gd, tmp_path_factory):
    """The synthetic trace (path) and the match config / exporter names to import it."""
    from bloonsim.match.actions import SendBloons
    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
    from bloonsim.trace.writer import TraceWriter

    m = _match(gd)
    path = tmp_path_factory.mktemp("loop") / "synthetic.btrace"
    ex = SimExporter(m.gd, dead=install_dead_task_recorder(m))
    with TraceWriter(path, header_extra={"match": {"index": 0, "local_slot": 0, "spectating": False,
                                                   "source": "bloonsim"}}, chunk_bytes=16384) as w:
        w.records(ex.header_records(m.state))
        sent = set()
        for k in range(TICKS):
            if k in SENDS:
                m.submit(1, [SendBloons(SENDS[k])], at_tick=m.state.tick)
            m.step()
            sent |= {(r.tick, r.seq) for r in m.state.action_results if r.player == 1 and r.accepted}
            for slot in (0, 1):
                w.records(ex.frame_records(m.state, slot))
    assert len(sent) == len(SENDS)
    return path, m.state.config, (ex.tower_names, ex.power_names)


def _feed(gd, export, *, fast: bool, speed: float = 1.0):
    from bloonsim.live.feed import ReplayFeed
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.live.loop import TickClock
    from bloonsim.screen.live import FreshnessLog
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.view import Names

    path, config, (towers, powers) = export
    ctx = LiveContext(gd=gd, config=config, names=Names(towers, powers, 0, 1), local_slot=0, offset=0, rects=None,
                      path_index_is_route=True)
    clock = TickClock() if fast else time.monotonic
    feed = ReplayFeed(snapshots_of(Trace.open(path).frames()), Importer(ctx), 0, speed=speed, clock=clock,
                      freshness=FreshnessLog(every=0))
    return feed, clock


def _fast_run(gd, export, workers: int, log_path=None):
    from bloonsim.live.loop import DryRunActuator, LiveLoop, make_search_player
    from bloonsim.match.match import match_info

    feed, clock = _feed(gd, export, fast=True)
    lp = make_search_player(gd, 0, match_info(feed.importer.ms, gd, 0), workers=workers, clock=clock,
                            overrides=dict(SMALL, react_stamp_ticks=11), think_mode="inline")
    act = DryRunActuator(clock)
    try:
        loop = LiveLoop(feed, lp, act, clock, realtime=False, log_path=log_path, think_mode="inline")
        summary = loop.run()
    finally:
        lp.forks.close()
    return act.sequence(), loop.log.rows, summary, lp


@pytest.fixture(scope="module")
def fast_run(gd, export, tmp_path_factory):
    log = tmp_path_factory.mktemp("looplog") / "latency.jsonl"
    seq, rows, summary, lp = _fast_run(gd, export, 0, str(log))
    return seq, rows, summary, lp, log


def _decisions(rows):
    """What must not depend on the executor or the run: kind, tick, actions, the thinks' kinds, forks, ticks and
    outcomes (wall times left out)."""
    return [(r["kind"], r["tick"], r["since"], r["actions"], r["early"], r["rush_event"],
             [(t[0], t[1], t[2], t[5]) for t in r["thinks"]]) for r in rows]


def test_fast_replay_is_deterministic(gd, export, fast_run):
    seq_a, rows_a, summary_a, lp_a, _log = fast_run
    assert summary_a["errors"] == 0, summary_a.get("first_errors")
    assert summary_a["event"] >= 2 and summary_a["thinks"] >= 2, summary_a
    assert seq_a, "the dry run issued no action"
    assert all(t[1] < 1000 for r in rows_a for t in r["thinks"])  # no deadline in the fast mode
    seq_b, rows_b, summary_b, lp_b = _fast_run(gd, export, 2)  # the forks on a 2-worker pool this time
    assert seq_b == seq_a
    assert _decisions(rows_b) == _decisions(rows_a)
    assert lp_b.player.orders == lp_a.player.orders


def test_latency_log_fields(fast_run):
    from bloonsim.live.loop import LATENCY_FIELDS

    _seq, rows, summary, _lp, log = fast_run
    lines = [json.loads(x) for x in log.read_text().splitlines()]
    assert lines == json.loads(json.dumps(rows, default=str))
    event_only = {k for k in LATENCY_FIELDS if k.startswith("send_")}
    for r in lines:
        missing = set(LATENCY_FIELDS) - event_only - {"error"} - set(r)
        assert not missing, missing
        assert set(r) <= set(LATENCY_FIELDS)
        assert r["kind"] in ("periodic", "event")
        if r["kind"] == "event":
            assert event_only <= set(r) and r["send_waves"]
    for k in ("frame_age_ms", "think_ms", "send_to_decision_ms", "send_to_action_ms", "issue_delay_ms"):
        assert set(summary[k]) == {"n", "p50", "p95", "max"}
    assert summary["decisions"] == len(lines)


def test_send_preempts_a_running_periodic_think(gd, export):
    """Real time: a periodic think that would run until its (long) deadline is cancelled by the frame that shows a
    new opponent send; the next decision is the event's and sees the wave."""
    from bloonsim.decision.forkpool import InProcessExecutor
    from bloonsim.live.loop import DeadlineForks, DryRunActuator, LiveLoop

    class SlowThinker:
        """Its first periodic decision stands for a think that uses its whole deadline (the forks' deadline is what
        stops a real one); the others return at once."""

        def __init__(self) -> None:
            self.forks = DeadlineForks(InProcessExecutor())
            self.issue = None
            self.calls = []

        def decide(self, req):
            t0 = time.monotonic()
            while not self.calls and not self.forks.expired() and time.monotonic() - t0 < 8.0:
                time.sleep(0.002)
            self.calls.append((req.kind, int(req.obs.tick), [e[1] for e in req.obs.own_field_sends if e[5]]))
            return (), {"thinks": []}

    feed, clock = _feed(gd, export, fast=False, speed=4.0)
    p = SlowThinker()
    loop = LiveLoop(feed, p, DryRunActuator(clock), clock, realtime=True, deadline_s=30.0, event_deadline_s=0.05,
                    think_mode="inline")
    summary = loop.run(max_ticks=200)
    rows = loop.log.rows
    assert summary["preempted"] >= 1, rows
    i = next(i for i, r in enumerate(rows) if r["preempted"])
    assert rows[i]["kind"] == "periodic" and rows[i]["think_ms"] < 2000.0
    ev = rows[i + 1]
    assert ev["kind"] == "event" and ev["send_waves"]
    assert ev["send_seen_to_decision_ms"] < 2000.0
    assert any(c[0] == "event" and "GreenGroup1" in c[2] for c in p.calls)


class _FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


class _SecondPerFork:
    """An in-process executor whose every fork takes one second on a fake clock."""

    def __init__(self, clock: _FakeClock) -> None:
        from bloonsim.decision.forkpool import InProcessExecutor

        self.inner = InProcessExecutor()
        self.clock = clock
        self.workers = 0
        self.stats = self.inner.stats
        self.forks = 0

    def open(self, forker):
        outer = self
        s = self.inner.open(forker)

        class _S:
            lookahead = 0

            def prefetch(self, jobs):
                return None

            def result(self, job):
                rec = s.result(job)
                outer.clock.t += 1.0
                outer.forks += 1
                return rec

            def results(self, jobs):
                return [self.result(j) for j in jobs]

            def close(self):
                s.close()

        return _S()

    def close(self) -> None:
        return None


def _decision_at(gd, export, ticks: int):
    """(Importer, the Observation and fork base after ``ticks`` snapshots)."""
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.observation import build_observation

    feed, _clock = _feed(gd, export, fast=True)
    imp = feed.importer
    for i, s in enumerate(feed.it):
        imp.update(s)
        if i + 1 >= ticks:
            break
    obs = build_observation(imp.ms, gd, 0, memory_visibility(), int(imp.ms.tick) - 1)
    return imp, obs


def test_deadline_returns_a_partial_verdict(gd, export):
    """A think the deadline stops returns with the forks it consumed (the finder's exhausted-budget verdict, the
    true fork count back on the record) instead of running its budget; the cycle's other think is deferred."""
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.live.loop import DEADLINE_MARK, DeadlineForks, DecisionRequest, LivePlayer
    from bloonsim.match.match import match_info

    budget = dict(SMALL, vuln_forks=12, vuln_plans=12, kill_finder_forks=12)
    imp, obs = _decision_at(gd, export, 200)
    assert obs.round >= 2

    def player(clock):
        forks = DeadlineForks(_SecondPerFork(clock), clock)
        sp = SearchPlayer(preset("default").with_(**budget), gd=gd, fork_executor=forks)
        lp = LivePlayer(sp, 0, forks)
        lp.reset(match_info(imp.ms, gd, 0))
        return lp, forks

    def request(deadline):
        return DecisionRequest(seq=1, kind="periodic", obs=obs, fork=imp.fork(), since=int(obs.tick) - 1,
                               deadline=deadline, t_frame_source=0.0, t_frame_built=0.0, t_dispatch=0.0,
                               dispatch_ms=0.0)

    # no deadline: the first think runs its budget
    ck = _FakeClock()
    lp, forks = player(ck)
    forks.arm(None)
    _acts, info_full = lp.decide(request(None))
    forks.disarm()
    full = info_full["thinks"]
    assert full and full[0][1] > 3 and not full[0][4], full
    # deadline after 2.5 "seconds": stopped after the third fork, the kill think deferred (cycle closed)
    ck = _FakeClock()
    lp, forks = player(ck)
    forks.arm(2.5)
    _acts, info = lp.decide(request(2.5))
    forks.disarm()
    th = info["thinks"]
    assert forks.stops >= 1
    assert len(th) == 1, th
    kind, n, _ticks, _wall, stopped, outcome = th[0]
    assert kind == full[0][0] and stopped and n == 3 and "[deadline]" in outcome, th
    assert lp.player.thinks[-1].forks == 3 < DEADLINE_MARK
    assert lp.player._cycle.exhausted
    assert all(f < DEADLINE_MARK for _t, spent in lp.player.cycle_log for _k, f, _x in spent)
