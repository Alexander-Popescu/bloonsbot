"""The lab scheduler (bloonsim/lab/scheduler.py) and the two-lane fork pool (bloonsim/fork/pool.py "Lanes").

Policy, queue, store writes and the thread run on a fake executor (no game data). The real-fork tests use the
synthetic r10 board of ``tests/fork/test_forkpool.py`` (meta vs meta on Park, driven to round 10): the in-process
executor writes rows with the forker's base tick, and a 2-worker pool shows a core-lane batch pre-empting 20 queued
lab forks of ~50 ms (the measurement in the scheduler's docstring)."""

from __future__ import annotations

import time
import warnings
from types import SimpleNamespace

import pytest

from bloonsim.fork.pool import ForkJob
from bloonsim.lab.scheduler import (TIER_BOUNDARY, TIER_DIRTY, TIER_NEW, TIER_STALE, LabJob, LabScheduler,
                                    priority_for)
from bloonsim.lab.store import TableStore


# ------------------------------------------------------------------------------------------------------------------
# a fake executor: records what was started, answers each job with (set_key, end_tick)
# ------------------------------------------------------------------------------------------------------------------

class FakeSession:
    def __init__(self, ex, forker, lane):
        self.ex, self.forker, self.lane, self.closed = ex, forker, lane, False

    def prefetch_all(self, jobs):
        self.ex.started.extend(j.set_key for j in jobs)

    def ready(self, jobs=()):
        return all(self.ex.ready(j) for j in jobs)

    def result(self, job):
        if job.set_key in self.ex.fail:
            raise RuntimeError(f"fork {job.set_key} failed")
        return SimpleNamespace(set_key=job.set_key, end_tick=job.end_tick, tick0=self.forker.tick0)

    def close(self):
        self.closed = True


class FakeExecutor:
    workers = 0

    def __init__(self):
        self.started, self.lanes, self.sessions, self.fail = [], [], [], set()
        self.ready = lambda job: True

    def open(self, forker, *, lane="core"):
        self.lanes.append(lane)
        s = FakeSession(self, forker, lane)
        self.sessions.append(s)
        return s


def _fj(name, end=0):
    return ForkJob(kind="plan", plan=None, set_key=name, end_tick=end)


def _job(key, *, forker=None, table="rush", deps=None, priority=None, value=None, n=1, **kw):
    fk = forker if forker is not None else SimpleNamespace(tick0=500)

    def build():
        return _fj(str(key)) if n == 1 else [_fj(f"{key}#{i}") for i in range(n)]

    def on_result(rec):
        recs = rec if isinstance(rec, list) else [rec]
        return {"value": value if value is not None else recs[0].set_key, "n": len(recs)}

    return LabJob(table, key, deps, priority, build, on_result, forker=fk, **kw)


def _seed(store, rows, tick=None):
    store.publish(lambda d: [d.put(t, {"kind": t, "confidence": 1.0, **r}) for t, r in rows], tick=tick)


# ------------------------------------------------------------------------------------------------------------------
# policy and queue
# ------------------------------------------------------------------------------------------------------------------

def test_priority_policy_tiers():
    now = 1000
    fresh = {"key": "a", "base_tick": 990}
    stale = {"key": "b", "base_tick": 700}
    near = {"key": "c", "base_tick": 990, "boundary": 0.02}
    far = {"key": "d", "base_tick": 990, "boundary": 0.3}
    overdue = {"key": "e", "base_tick": 300}
    p = {k: priority_for(r, now) for k, r in (("fresh", fresh), ("stale", stale), ("near", near), ("far", far),
                                              ("overdue", overdue))}
    assert priority_for(fresh, now, dirty=True) >= TIER_DIRTY
    assert TIER_NEW <= priority_for(None, now) < TIER_DIRTY
    assert TIER_NEW <= p["overdue"] < priority_for(None, now)  # overdue ~ unknown: bounds every row's age
    assert TIER_BOUNDARY <= p["near"] < TIER_NEW
    assert priority_for({**near, "boundary": True}, now) > p["near"]  # closer to the boundary first
    assert TIER_STALE <= p["fresh"] < p["stale"] < TIER_BOUNDARY  # older first among the stale
    assert p["far"] == p["fresh"]  # outside the band the hint does not count
    assert priority_for(stale, now, dirty=True) > priority_for(fresh, now, dirty=True)


def test_dispatch_order_dirty_then_uncomputed_then_boundary_then_stale():
    store, ex = TableStore(), FakeExecutor()
    _seed(store, [("rush", {"key": "stale", "base_tick": 100}),
                  ("rush", {"key": "boundary", "base_tick": 290, "boundary": 0.05}),
                  ("rush", {"key": "dirty", "base_tick": 295})])
    sch = LabScheduler(ex, store)
    sch.set_tick(300)
    for k in ("stale", "boundary", "new", "dirty"):
        sch.submit(_job(k))
    assert sch.mark_dirty("rush", "dirty") == 1
    assert [k for _t, k, _p in sch.queued()] == ["dirty", "new", "boundary", "stale"]
    for _ in range(4):
        sch.run_once(max_jobs=1)
    assert ex.started == ["dirty", "new", "boundary", "stale"] and set(ex.lanes) == {"lab"}
    assert sch.stats()["rows_written"] == 4 and sch.stats()["dirty"] == 0


def test_fifo_within_a_priority_and_explicit_priorities():
    store, ex = TableStore(), FakeExecutor()
    sch = LabScheduler(ex, store)
    for k in ("a", "b", "c"):
        sch.submit(_job(k, priority=1.0))
    sch.submit(_job("z", priority=9.0))
    sch.run_once()
    assert ex.started == ["z", "a", "b", "c"]


def test_submit_replaces_a_queued_job_by_key_and_predicate_dirty():
    store, ex = TableStore(), FakeExecutor()
    sch = LabScheduler(ex, store)
    sch.submit(_job("x", value="old", priority=1.0))
    sch.submit(_job("y", priority=2.0))
    sch.submit(_job("x", value="new", priority=1.5))
    assert [(k, p) for _t, k, p in sch.queued()] == [("y", 2.0), ("x", 1.5)]
    sch.run_once()
    assert store.latest().row("rush", "x")["value"] == "new" and sch.stats()["replaced"] == 1
    assert ex.started == ["y", "x"]

    # a predicate over the computed rows re-queues their last jobs as dirty
    sch.set_tick(510)
    assert sch.mark_dirty("rush", lambda key, row: row is not None and row["value"] == "new") == 1
    q = sch.queued()
    assert [k for _t, k, _p in q] == ["x"] and q[0][2] >= TIER_DIRTY
    # a changed deps signature makes a submit dirty
    sch.run_once()
    sch.submit(_job("y", deps=("his_board", 2)))
    assert sch.queued()[0][2] >= TIER_DIRTY
    sch.run_once()
    sch.submit(_job("y", deps=("his_board", 2)))  # same signature, fresh row: stale tier
    assert TIER_STALE <= sch.queued()[0][2] < TIER_BOUNDARY


def test_run_once_writes_rows_with_base_tick_and_common_fields():
    store, ex = TableStore(), FakeExecutor()
    sch = LabScheduler(ex, store)
    sch.set_tick(777)
    sch.submit(_job("from_forker", forker=SimpleNamespace(tick0=640), deps={"cash": 900}))
    sch.submit(_job("from_job", base_tick=600, n=3))
    sch.submit(LabJob("threat", "closed_form", None, None, lambda: [],
                      lambda recs: {"p": 0.2, "base_tick": 650, "confidence": {"bins": 12}, "kind": "his"}))
    sch.submit(LabJob("answer", "skipped", None, None, lambda: [], lambda recs: None))
    out = sch.run_once()
    assert out["written"] == 3 and out["dispatched"] == 4
    s = store.latest()
    a, b, c = s.row("rush", "from_forker"), s.row("rush", "from_job"), s.row("threat", "closed_form")
    assert a["base_tick"] == 640 and a["kind"] == "rush" and a["confidence"] == {"forks": 1}
    assert a["deps_signature"] == {"cash": 900} and a["value"] == "from_forker"
    assert b["base_tick"] == 600 and b["n"] == 3 and b["confidence"] == {"forks": 3}
    assert c["base_tick"] == 650 and c["kind"] == "his" and c["confidence"] == {"bins": 12}
    assert s.row("answer", "skipped") is None and s.published_tick == 777
    st = sch.stats()
    assert st["jobs_run"] == 4 and st["forks_run"] == 4 + 0 and st["no_row"] == 1 and st["errors"] == 0
    assert st["latency"]["n"] == 3 and st["latency"]["p95_ms"] is not None


def test_failures_are_counted_and_do_not_stop_the_labs():
    store, ex = TableStore(), FakeExecutor()
    ex.fail.add("bad")
    sch = LabScheduler(ex, store)

    def boom():
        raise ValueError("no root")

    sch.submit(_job("bad"))
    sch.submit(LabJob("rush", "nobuild", None, None, boom, lambda r: {}))
    sch.submit(_job("good"))
    sch.run_once()
    st = sch.stats()
    assert st["errors"] == 2 and st["rows_written"] == 1 and st["running"] == 0
    assert store.latest().row("rush", "good") is not None and "bad" not in [r["key"] for r in store.latest().rush]


def test_in_flight_rows_and_overdue_rows_are_recomputed():
    store, ex = TableStore(), FakeExecutor()
    gate = {"open": False}
    ex.ready = lambda job: gate["open"]
    sch = LabScheduler(ex, store, max_age_ticks=600)
    sch.set_tick(500)
    sch.submit(_job("r"))
    sch.run_once()
    assert sch.stats()["running"] == 1 and store.latest().row("rush", "r") is None
    sch.mark_dirty("rush", "r")  # its deps changed while the fork ran
    assert sch.queued() == []
    gate["open"] = True
    sch._collect()
    assert store.latest().row("rush", "r") is not None
    assert [k for _t, k, _p in sch.queued()] == ["r"] and sch.queued()[0][2] >= TIER_DIRTY
    sch.run_once()
    assert ex.started == ["r", "r"]
    # nothing to do while the row is fresh; re-queued once it is max_age_ticks old
    sch.set_tick(1099)
    assert sch.run_once()["refreshed"] == 0
    sch.set_tick(1100)
    assert sch.run_once()["refreshed"] == 1 and ex.started == ["r", "r", "r"]


def test_sessions_are_reused_and_trimmed():
    store, ex = TableStore(), FakeExecutor()
    sch = LabScheduler(ex, store, max_sessions=2)
    fks = [SimpleNamespace(tick0=10 * i) for i in range(4)]
    for i, fk in enumerate(fks):
        sch.submit(_job(f"a{i}", forker=fk))
        sch.submit(_job(f"b{i}", forker=fk))
    sch.run_once()
    assert len(ex.sessions) == 4 and sum(not s.closed for s in ex.sessions) == 2
    assert store.latest().row("rush", "b3")["base_tick"] == 30


def test_thread_starts_and_stops_cleanly():
    store, ex = TableStore(), FakeExecutor()
    sch = LabScheduler(ex, store, period_s=0.002)
    sch.start()
    assert sch.running
    for i in range(10):
        sch.submit(_job(f"k{i}"))
    t0 = time.perf_counter()
    while sch.stats()["rows_written"] < 10 and time.perf_counter() - t0 < 5.0:
        time.sleep(0.005)
    assert sch.stop() and not sch.running
    assert sch.stats()["rows_written"] == 10
    sch.set_period(0.001)
    sch.start()
    sch.submit(_job("late"))
    t0 = time.perf_counter()
    while store.latest().row("rush", "late") is None and time.perf_counter() - t0 < 5.0:
        time.sleep(0.005)
    sch.close()
    assert not sch.running and store.latest().row("rush", "late") is not None
    assert all(s.closed for s in ex.sessions)


# ------------------------------------------------------------------------------------------------------------------
# real forks on the synthetic r10 board
# ------------------------------------------------------------------------------------------------------------------

def _board(gd):
    from tests.fork.test_forkpool import board

    return board(gd, 10)


def _hold_job(fk, name, ticks):
    """A hold fork of ``ticks`` ticks on ``fk``'s field (lives unbounded: a passive board that leaks still runs the
    whole window, so the fork's length is set by ``ticks``)."""
    t = int(fk.tick0)
    return fk.plan_job((), None, (), t + int(ticks), f"lab|{name}", tick_cap=int(ticks), unbounded=True)


def _lab_job(fk, name, ticks):
    def on_result(rec):
        assert rec.verdict == "plan" and not rec.error, rec
        return {"lives": int(rec.ours.lives), "end_tick": int(rec.end_tick), "ticks": int(rec.ticks),
                "rank": float(rec.ours.lives)}

    return LabJob("answer", name, None, None, lambda: _hold_job(fk, name, ticks), on_result, forker=fk)


@pytest.mark.needs_game_data
def test_in_process_rows_carry_the_forkers_base_tick(gd):
    from bloonsim.fork.forker import make_forker
    from bloonsim.fork.pool import InProcessExecutor

    ms = _board(gd)
    fk = make_forker(ms, 0, gd, sim_s=10.0)
    store = TableStore()
    sch = LabScheduler(InProcessExecutor(strict=True), store)
    sch.set_tick(int(ms.tick))
    for i in range(3):
        sch.submit(_lab_job(fk, f"hold{i}", 120 + 60 * i))
    assert sch.run_once()["written"] == 3
    s = store.latest()
    assert [r["base_tick"] for r in s.answer] == [int(ms.tick)] * 3 == [int(fk.tick0)] * 3
    assert s.row("answer", "hold2")["end_tick"] >= int(ms.tick) + 240
    assert sch.stats()["forks_run"] == 3 and sch.stats()["errors"] == 0


@pytest.mark.needs_game_data
def test_core_lane_preempts_lab_forks(gd):
    """2 workers, 20 queued lab forks of ~50 ms: a core batch submitted midway waits at most for one running lab
    fork (no reserve on 2 workers), finishes in < 0.5 s, and the lab forks go on afterwards; with
    ``reserve_core_workers=1`` the lab never takes the second worker. The numbers go to the scheduler docstring."""
    from bloonsim.fork.forker import make_forker
    from bloonsim.fork.pool import ForkPool

    ms = _board(gd)
    # calibrate a hold fork of ~50 ms on this machine (in process, its own forker)
    cal = make_forker(ms, 0, gd, sim_s=10.0)
    cal.run_plan((), None, (), int(cal.tick0) + 120, set_key="warm", tick_cap=120, unbounded=True)
    w0 = time.perf_counter()
    rc = cal.run_plan((), None, (), int(cal.tick0) + 3000, set_key="cal", tick_cap=3000, unbounded=True)
    per_tick = (time.perf_counter() - w0) / max(1, int(rc.ticks))
    lab_ticks = max(120, min(20000, int(0.050 / max(per_tick, 1e-7))))

    with ForkPool(gd, 2, verify_recipes=True) as pool:
        assert pool.reserve_core == 0 and pool.lab_capacity == 2
        pool.warm(ms)
        lab_fk = make_forker(ms, 0, gd, sim_s=10.0, executor=pool)
        core_fk = make_forker(ms, 1, gd, sim_s=10.0, executor=pool)
        store = TableStore()
        sch = LabScheduler(pool, store, period_s=0.002)
        assert sch.max_inflight == 4
        sch.set_tick(int(ms.tick))
        for i in range(20):
            sch.submit(_lab_job(lab_fk, f"hold{i:02d}", lab_ticks))
        sch.start()
        t0 = time.perf_counter()
        while sch.stats()["rows_written"] < 4 and time.perf_counter() - t0 < 30.0:
            time.sleep(0.002)
        mid = sch.stats()["rows_written"]
        assert 4 <= mid < 20, mid
        # the core batch: two short forks (2000 ticks) on its own (core-lane) session
        cs = core_fk.session()
        assert cs.lane == "core"
        cjobs = [_hold_job(core_fk, f"core{i}", 2000) for i in range(2)]
        c0 = time.perf_counter()
        recs = cs.results(cjobs)
        core_s = time.perf_counter() - c0
        at_core = sch.stats()["rows_written"]
        while sch.stats()["rows_written"] < 20 and time.perf_counter() - t0 < 60.0:
            time.sleep(0.005)
        assert sch.stop()
        st, ps = sch.stats(), pool.stats
        lab_fork_s = ps.lane_fork_s["lab"] / max(1, ps.lane_done["lab"])
        core_fork_s = ps.lane_fork_s["core"] / max(1, ps.lane_done["core"])
        core_q_max = ps.lane_queue_max_s["core"]
        assert all(r.verdict == "plan" and not r.error for r in recs)
        assert core_s < 0.5, (core_s, lab_fork_s)
        assert core_q_max < 2.0 * lab_fork_s + 0.05, (core_q_max, lab_fork_s)
        assert st["rows_written"] == 20 and st["errors"] == 0 and at_core < 20  # the lab went on afterwards
        assert ps.lane_done["lab"] == 20 and ps.lane_done["core"] == 2 and ps.lane_jobs["core"] == 2
        core_fk.close()

        # a reserve of 1: lab work never occupies the second worker, a core job starts at once
        pool.reserve_core = 1
        assert pool.lab_capacity == 1
        sch.set_tick(int(ms.tick) + 1)
        # a new root's forker (the same job on the same forker is the session's cached record: nothing to run)
        lab_fk2 = make_forker(ms, 0, gd, sim_s=10.0, executor=pool)
        for i in range(6):
            sch.submit(_lab_job(lab_fk2, f"hold{i:02d}", lab_ticks))
        sch.run_once()
        busy_lab = sum(1 for w in pool._w if w.busy is not None and w.busy[1].lane == "lab")
        assert busy_lab == 1 and len(pool._lab_queue) >= 1
        core2 = make_forker(ms, 1, gd, sim_s=10.0, executor=pool)
        q0 = ps.lane_queue_s["core"]
        r2 = core2.fork(_hold_job(core2, "core-reserved", 120))
        assert r2.verdict == "plan" and ps.lane_queue_s["core"] - q0 < 0.02
        core2.close()
        t1 = time.perf_counter()
        while sch.stats()["rows_written"] < 26 and time.perf_counter() - t1 < 30.0:
            sch.run_once()
            time.sleep(0.002)
        assert sch.stats()["rows_written"] == 26
        sch.close()
    sim = sorted(int(r["ticks"]) for r in store.latest().answer)
    msg = (f"lab timing (2 workers, synthetic r10 board): lab fork {1000 * lab_fork_s:.1f} ms ({lab_ticks} ticks "
           f"asked, {sim[0]}-{sim[-1]} simulated), "
           f"lab {st['forks_per_s']} forks/s, lab latency mean {st['latency']['mean_ms']} ms p95 "
           f"{st['latency']['p95_ms']} ms, core batch of 2 forks of {1000 * core_fork_s:.1f} ms: "
           f"{1000 * core_s:.1f} ms, core queue wait "
           f"max {1000 * core_q_max:.1f} ms, lab queue wait mean "
           f"{1000 * ps.lane_queue_s['lab'] / max(1, ps.lane_jobs['lab']):.1f} ms")
    warnings.warn(msg)
