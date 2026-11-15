"""The lab scheduler (``archive/docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.3-§2.5): a priority queue of table rows to
(re)compute, run as forks on the lab lane of the fork pool, written into the :class:`~.store.TableStore`.

A :class:`LabJob` is one row: its table and key, the signature of the inputs it depends on (``deps_signature``), a
priority (None: :func:`priority_for` decides), ``build()`` (called at dispatch, so it forks the lab's current root:
it returns a ``ForkJob``, a list of them, or ``(forker, jobs)``; an empty list is a closed-form row) and
``on_result(records)`` (the record, or the list of records when ``build`` returned a list, -> the row dict, or None
for no row). The scheduler fills the common fields the store checks (``key``, ``kind`` = the table unless the row
says otherwise, ``base_tick`` = the row's, else the job's, else the forker's ``tick0``, ``confidence`` = the
row's, else ``{"forks": n}``) and adds ``deps_signature``.

**Queue.** A heap, highest priority first, FIFO within a priority. ``submit`` replaces a queued job with the same
(table, key); ``mark_dirty(table, key | predicate)`` raises the priority of the rows whose deps changed (queued
ones at once; computed ones are re-queued from their last job; one running is re-queued when it lands). A job
whose ``deps_signature`` differs from its stored row's is dirty on submit.

**Default policy** (:func:`priority_for`, tiers, higher first): dirty (4) > never computed (3.9) > overdue, i.e.
``age >= max_age_ticks`` (3.0-3.8: an overdue row is as good as unknown, which is what bounds every row's age) >
near a decision boundary (2: the row's ``boundary`` hint, a bool or the distance to the boundary, e.g.
``abs(P(kill) - 0.5)``, within ``boundary_band`` 0.1) > stale by age (1 + age / max_age). ``run_once`` re-queues
every computed row whose age reached ``max_age_ticks`` (default 600) from its last job.

**Lanes.** The scheduler opens its sessions with ``lane="lab"``: on a :class:`~bloonsim.fork.pool.ForkPool` the
core's forks are dispatched before any lab fork and ``reserve_core_workers`` workers never run lab work; a running
lab fork is never interrupted. The scheduler polls without blocking (``session.ready``) and never holds the pool's
lock across a wait; at most ``max_inflight`` forks are in the pool's lab queue at a time (default 2 x the pool's
lab capacity), so priorities decide what runs next, not the pool's FIFO. Sessions are kept per forker (LRU of
``max_sessions``): a job whose fork key was already run on the same forker reads the session's cached record (the
record is a pure function of base and job), so a recomputation after a state change needs the lab's new forker,
which ``build`` returns. Locks: scheduler lock before the pool's, never the reverse; ``submit`` / ``mark_dirty``
never wait for the pool.

``run_once(max_jobs)``: collect the finished rows (one ``publish`` for all of them), re-queue overdue rows,
dispatch up to ``max_jobs`` jobs, collect again. ``start(period_s)`` / ``stop()``: the same step on a daemon thread;
an exception in a step is counted and the thread goes on. ``stats()``: jobs and forks run, mean / p95 lab latency
(dispatch -> row written; ``age`` = submit -> row written), rows and forks per second.

Measured 2026-11-07, 2 workers, synthetic r10 board (``tests/lab/test_scheduler.py``
``test_core_lane_preempts_lab_forks``: meta vs meta on Park at round 10, 20 hold forks with lives unbounded; the
passive board's fork ends after 8561 ticks, so a lab fork is 29.4 ms in the worker, not the 50 ms asked):

* lab throughput 58 forks/s (2 workers, ``max_inflight`` 4; the ideal is 2 / 29.4 ms = 68/s), lab latency
  (dispatch -> row published) mean 66 ms, p95 91 ms, lab queue wait in the pool mean 38 ms;
* core pre-emption: a core batch of 2 forks of 6.3 ms, submitted with both workers on lab forks, completed in
  34 ms; its longest queue wait was 26 ms (< one lab fork); with ``reserve_core_workers=1`` a core fork's queue
  wait was under 20 ms with the lab queue non-empty.
"""

from __future__ import annotations

import heapq
import itertools
import math
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from bloonsim.fork.pool import ForkJob
from bloonsim.lab.store import TABLES, TableStore, freeze

#: tiers of :func:`priority_for` (a priority is a tier plus a fraction in [0, 1))
TIER_DIRTY = 4.0
TIER_NEW = 3.0
TIER_BOUNDARY = 2.0
TIER_STALE = 1.0
#: every computed row is re-queued at least this often (ticks since its ``base_tick``)
MAX_AGE_TICKS = 600
#: a row's ``boundary`` distance within this band counts as near the decision boundary
BOUNDARY_BAND = 0.1
#: latencies kept for the mean / p95
LATENCY_KEPT = 2000


def staleness(row: Mapping[str, Any] | None, now_tick: int) -> int | None:
    """Ticks since the state ``row`` was computed from (None: no row)."""
    if row is None:
        return None
    return max(0, int(now_tick) - int(row["base_tick"]))


def boundary_distance(row: Mapping[str, Any] | None) -> float | None:
    """The row's ``boundary`` hint as a distance (True: 0; a number: itself; None / False / missing: None)."""
    if row is None:
        return None
    b = row.get("boundary")
    if b is None or b is False:
        return None
    if b is True:
        return 0.0
    try:
        v = abs(float(b))
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def priority_for(row: Mapping[str, Any] | None, now_tick: int, dirty: bool = False, *,
                 max_age_ticks: int = MAX_AGE_TICKS, boundary_band: float = BOUNDARY_BAND) -> float:
    """The default priority of a row (module docstring "Default policy"): dirty > never computed > overdue > near
    a decision boundary > stale by age."""
    span = max(1, int(max_age_ticks))
    age = staleness(row, now_tick)
    if dirty:
        return TIER_DIRTY + 0.999 * min(1.0, (span if age is None else age) / span)
    if age is None:
        return TIER_NEW + 0.9
    if age >= span:
        return TIER_NEW + 0.8 * min(1.0, (age - span) / span)
    b = boundary_distance(row)
    band = max(1e-9, float(boundary_band))
    if b is not None and b <= band:
        return TIER_BOUNDARY + 0.999 * (1.0 - b / band)
    return TIER_STALE + 0.999 * (age / span)


@dataclass
class LabJob:
    """One table row to compute (module docstring)."""

    table: str
    key: Any
    deps_signature: Any
    priority: float | None
    build: Callable[[], Any]
    on_result: Callable[[Any], Mapping[str, Any] | None]
    forker: Any = None  # the base the built jobs run on (when ``build`` returns jobs only)
    base_tick: int | None = None  # default: the row's, else the forker's ``tick0``
    kind: str | None = None  # default: the row's, else the table
    #: called with the reason when the job gives no result: its build or its forks / ``on_result`` failed, or its
    #: queued job was dropped (``forget``); None: nothing called
    on_error: Callable[[str], None] | None = None


@dataclass
class _Entry:
    job: LabJob
    priority: float
    seq: int
    t_submit: float
    dead: bool = False


@dataclass
class _Flight:
    entry: _Entry
    session: Any
    jobs: list
    single: bool
    t_dispatch: float
    base_tick: int | None
    mark: int  # the dirty counter at dispatch


@dataclass
class _Session:
    forker: Any
    session: Any
    inflight: int = 0


@dataclass
class _Stats:
    submitted: int = 0
    replaced: int = 0
    dispatched: int = 0
    jobs_run: int = 0
    forks_run: int = 0
    rows_written: int = 0
    no_row: int = 0
    errors: int = 0
    refreshed: int = 0
    dirtied: int = 0
    publishes: int = 0
    last_error: str = ""
    t_first: float | None = None
    t_last: float | None = None
    latency_s: deque = field(default_factory=lambda: deque(maxlen=LATENCY_KEPT))
    age_s: deque = field(default_factory=lambda: deque(maxlen=LATENCY_KEPT))


def _summary(xs: Any) -> dict[str, Any]:
    v = sorted(float(x) for x in xs)
    if not v:
        return {"n": 0, "mean_ms": None, "p95_ms": None}
    p95 = v[max(0, int(math.ceil(0.95 * len(v))) - 1)]
    return {"n": len(v), "mean_ms": round(1000.0 * sum(v) / len(v), 2), "p95_ms": round(1000.0 * p95, 2)}


class LabScheduler:
    """The priority queue of table rows and its runner (module docstring). ``executor``: a ``ForkPool`` (lab lane),
    an ``InProcessExecutor`` or any object with ``open(forker, lane=...)`` returning a session with
    ``prefetch_all`` / ``ready`` / ``result`` / ``close``. ``tick_fn``: the current root tick (else
    :meth:`set_tick`). ``max_sessions``: forkers kept open (LRU; a forker with forks in flight is never closed)."""

    def __init__(self, executor: Any, store: TableStore, *, lane: str = "lab", max_age_ticks: int = MAX_AGE_TICKS,
                 boundary_band: float = BOUNDARY_BAND, max_inflight: int | None = None, period_s: float = 0.01,
                 max_jobs_per_step: int | None = None, max_sessions: int = 4,
                 tick_fn: Callable[[], int] | None = None) -> None:
        self.executor = executor
        self.store = store
        self.lane = lane
        self.max_age_ticks = max(1, int(max_age_ticks))
        self.boundary_band = float(boundary_band)
        cap = int(getattr(executor, "lab_capacity", 0) or getattr(executor, "workers", 0) or 0)
        #: forks in the pool's lab queue at most (None: no limit, the in-process executor runs them in the collect)
        self.max_inflight: int | None = (max(1, int(max_inflight)) if max_inflight is not None
                                         else (2 * cap if cap else None))
        self.period_s = float(period_s)
        self.max_jobs_per_step = max_jobs_per_step
        self.max_sessions = max(1, int(max_sessions))
        self.tick_fn = tick_fn
        self._now = 0
        self._lock = threading.RLock()
        self._heap: list[tuple[float, int, _Entry]] = []
        self._seq = itertools.count()
        self._queued: dict[tuple, _Entry] = {}
        self._running: list[_Flight] = []
        self._running_keys: dict[tuple, int] = {}
        self._last: dict[tuple, LabJob] = {}
        self._dirty: dict[tuple, int] = {}  # (table, key) -> the dirty counter when marked
        self._mark = 0
        self._sessions: "OrderedDict[int, _Session]" = OrderedDict()
        self._st = _Stats()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # ---- time ----
    def set_tick(self, tick: int) -> None:
        """The current root tick (staleness and the overdue refresh read it)."""
        self._now = int(tick)

    def now_tick(self) -> int:
        return int(self.tick_fn()) if self.tick_fn is not None else int(self._now)

    def staleness(self, row: Mapping[str, Any] | None, now_tick: int | None = None) -> int | None:
        return staleness(row, self.now_tick() if now_tick is None else now_tick)

    def priority_for(self, row: Mapping[str, Any] | None, now_tick: int | None = None, dirty: bool = False) -> float:
        return priority_for(row, self.now_tick() if now_tick is None else now_tick, dirty,
                            max_age_ticks=self.max_age_ticks, boundary_band=self.boundary_band)

    # ---- the queue ----
    def submit(self, job: LabJob) -> float:
        """Queue ``job`` (replacing a queued job of the same (table, key)); returns its priority."""
        if job.table not in TABLES:
            raise ValueError(f"unknown table {job.table!r} (tables/1: {TABLES})")
        k = (job.table, freeze(job.key))
        now = self.now_tick()
        row = self.store.latest().row(job.table, job.key)
        with self._lock:
            self._last[k] = job
            if (row is not None and job.deps_signature is not None
                    and row.get("deps_signature") != freeze(job.deps_signature) and k not in self._dirty):
                self._mark += 1
                self._dirty[k] = self._mark
            dirty = k in self._dirty
            prio = self.priority_for(row, now, dirty) if job.priority is None else float(job.priority)
            if dirty:
                prio = max(prio, self.priority_for(row, now, True))
            self._push(k, job, prio)
            self._st.submitted += 1
            return prio

    def _push(self, k: tuple, job: LabJob, prio: float) -> None:
        old = self._queued.get(k)
        if old is not None:
            old.dead = True
            self._st.replaced += 1
        e = _Entry(job=job, priority=float(prio), seq=next(self._seq), t_submit=time.perf_counter())
        if old is not None:
            e.t_submit = old.t_submit  # the row has been waiting since its first submission
        self._queued[k] = e
        heapq.heappush(self._heap, (-e.priority, e.seq, e))

    def _pop(self) -> _Entry | None:
        while self._heap:
            _p, _s, e = heapq.heappop(self._heap)
            if e.dead:
                continue
            self._queued.pop((e.job.table, freeze(e.job.key)), None)
            return e
        return None

    def mark_dirty(self, table: str, key_or_pred: Any) -> int:
        """Raise the priority of the rows of ``table`` whose deps changed: one key, or a predicate
        ``pred(key, row_or_None) -> bool`` over the computed rows and the queued / remembered jobs. Returns how many
        rows were marked."""
        snap = self.store.latest()
        now = self.now_tick()
        with self._lock:
            if callable(key_or_pred):
                keys = {r["key"] for r in snap.rows(table) if key_or_pred(r["key"], r)}
                keys |= {kk for (t, kk) in list(self._last) if t == table and kk not in keys
                         and key_or_pred(kk, snap.row(table, kk))}
            else:
                keys = {freeze(key_or_pred)}
            for kk in keys:
                k = (table, kk)
                self._mark += 1
                self._dirty[k] = self._mark
                self._st.dirtied += 1
                if k in self._running_keys:
                    continue  # re-queued when it lands (its build ran before the change)
                q = self._queued.get(k)
                job = q.job if q is not None else self._last.get(k)
                if job is None:
                    continue
                prio = self.priority_for(snap.row(table, kk), now, True)
                if q is not None:
                    prio = max(prio, q.priority)
                self._push(k, job, prio)
            return len(keys)

    def forget(self, table: str, key: Any) -> None:
        """Stop tracking a row (its queued job is dropped; its stored row stays until a publish drops it)."""
        k = (table, freeze(key))
        with self._lock:
            e = self._queued.pop(k, None)
            if e is not None:
                e.dead = True
            self._last.pop(k, None)
            self._dirty.pop(k, None)
        if e is not None:
            self._job_error(e.job, "dropped")

    @staticmethod
    def _job_error(job: LabJob, msg: str) -> None:
        """The job's ``on_error`` hook (a failing hook never stops the labs)."""
        if job.on_error is None:
            return
        try:
            job.on_error(msg)
        except Exception:  # noqa: BLE001 - best effort
            pass

    def has_job(self, table: str, key: Any) -> bool:
        """A job for (``table``, ``key``) is queued or running."""
        k = (table, freeze(key))
        with self._lock:
            return k in self._queued or k in self._running_keys

    def queued(self) -> list[tuple[str, Any, float]]:
        """(table, key, priority) of the queued jobs, in dispatch order."""
        with self._lock:
            live = sorted((x for x in self._heap if not x[2].dead), key=lambda x: (x[0], x[1]))
            return [(e.job.table, e.job.key, e.priority) for _p, _s, e in live]

    # ---- one step ----
    def run_once(self, max_jobs: int | None = None) -> dict[str, int]:
        """Collect finished rows, re-queue overdue rows, dispatch up to ``max_jobs`` jobs, collect again."""
        written = self._collect()
        refreshed = self._refresh(self.now_tick())
        n = self._dispatch(max_jobs)
        written += self._collect()
        return {"written": written, "dispatched": n, "refreshed": refreshed}

    def _refresh(self, now: int) -> int:
        snap = self.store.latest()
        n = 0
        with self._lock:
            for k, job in list(self._last.items()):
                if k in self._queued or k in self._running_keys:
                    continue
                row = snap.row(k[0], k[1])
                if row is None:
                    continue  # its last run gave no row (a failure): resubmitted by its lab, not looped here
                if now - int(row["base_tick"]) >= self.max_age_ticks:
                    self._push(k, job, self.priority_for(row, now, k in self._dirty))
                    n += 1
            self._st.refreshed += n
        return n

    def _inflight_forks(self) -> int:
        return sum(len(f.jobs) for f in self._running)

    def _dispatch(self, max_jobs: int | None) -> int:
        lim = self.max_jobs_per_step if max_jobs is None else max_jobs
        n = 0
        while lim is None or n < int(lim):
            with self._lock:
                if (self.max_inflight is not None and self._running
                        and self._inflight_forks() >= self.max_inflight):
                    break
                e = self._pop()
                if e is None:
                    break
                k = (e.job.table, freeze(e.job.key))
                self._running_keys[k] = self._running_keys.get(k, 0) + 1
                mark = self._mark
                self._dirty.pop(k, None)  # this build sees every change marked so far
            try:
                fl = self._start(e, mark)
            except Exception as ex:  # noqa: BLE001 - one bad job never stops the labs
                self._fail(f"build {e.job.table}:{e.job.key!r}: {type(ex).__name__}: {ex}")
                with self._lock:
                    self._unrun(k)
                self._job_error(e.job, f"build: {type(ex).__name__}: {ex}")
                continue
            with self._lock:
                self._running.append(fl)
                self._st.dispatched += 1
                if self._st.t_first is None:
                    self._st.t_first = fl.t_dispatch
            n += 1
        return n

    def _start(self, e: _Entry, mark: int) -> _Flight:
        job = e.job
        out = job.build()
        forker = job.forker
        if isinstance(out, tuple) and len(out) == 2 and not isinstance(out[0], ForkJob):
            forker, out = out  # (forker, jobs)
        single = not isinstance(out, (list, tuple))
        jobs = [out] if single else list(out)
        session = None
        bt = job.base_tick
        if jobs:
            if forker is None:
                raise ValueError("a LabJob that builds forks needs a forker (LabJob.forker or build -> (forker, jobs))")
            ent = self._session(forker)
            ent.inflight += 1
            session = ent.session
            session.prefetch_all(jobs)
            if bt is None and getattr(forker, "tick0", None) is not None:
                bt = int(forker.tick0)
        return _Flight(entry=e, session=session, jobs=jobs, single=single, t_dispatch=time.perf_counter(),
                       base_tick=bt, mark=mark)

    def _session(self, forker: Any) -> _Session:
        with self._lock:
            ent = self._sessions.get(id(forker))
            if ent is not None and ent.forker is forker:
                self._sessions.move_to_end(id(forker))
                return ent
            try:
                s = self.executor.open(forker, lane=self.lane)
            except TypeError:
                s = self.executor.open(forker)
            self._trim_sessions(room=1)
            ent = self._sessions[id(forker)] = _Session(forker=forker, session=s)
            return ent

    def _trim_sessions(self, room: int = 0) -> None:
        """Close the least recently used sessions without forks in flight until ``room`` more fit."""
        for sid in list(self._sessions):
            if len(self._sessions) + int(room) <= self.max_sessions:
                break
            ent = self._sessions[sid]
            if ent.inflight > 0:
                continue
            del self._sessions[sid]
            try:
                ent.session.close()
            except Exception:  # noqa: BLE001 - best effort
                pass

    def _release(self, fl: _Flight) -> None:
        if fl.session is None:
            return
        for ent in self._sessions.values():
            if ent.session is fl.session:
                ent.inflight = max(0, ent.inflight - 1)
                break
        self._trim_sessions()

    def _unrun(self, k: tuple) -> None:
        c = self._running_keys.get(k, 0) - 1
        if c > 0:
            self._running_keys[k] = c
        else:
            self._running_keys.pop(k, None)

    def _fail(self, msg: str) -> None:
        with self._lock:
            self._st.errors += 1
            self._st.last_error = msg

    def _collect(self) -> int:
        with self._lock:
            flights = list(self._running)
        done: list[tuple[_Flight, Any]] = []
        for fl in flights:
            if fl.session is not None and not fl.session.ready(fl.jobs):
                continue
            try:
                recs = [fl.session.result(j) for j in fl.jobs] if fl.jobs else []
                row = fl.entry.job.on_result(recs[0] if fl.single and recs else recs)
            except Exception as ex:  # noqa: BLE001 - a failed fork / reader marks this row, not the labs
                done.append((fl, None))
                self._fail(f"{fl.entry.job.table}:{fl.entry.job.key!r}: {type(ex).__name__}: {ex}")
                self._job_error(fl.entry.job, f"{type(ex).__name__}: {ex}")
                continue
            done.append((fl, row))
        if not done:
            return 0
        now = self.now_tick()
        rows: list[tuple[str, dict]] = []
        for fl, row in done:
            if row is None:
                continue
            job = fl.entry.job
            r = dict(row)
            r["key"] = job.key
            r.setdefault("kind", job.kind or job.table)
            if r.get("base_tick") is None:
                r["base_tick"] = int(fl.base_tick if fl.base_tick is not None else now)
            r.setdefault("confidence", {"forks": len(fl.jobs)})
            r["deps_signature"] = job.deps_signature
            rows.append((job.table, r))
        published = False
        if rows:
            try:
                self.store.publish(lambda d: [d.put(t, r) for t, r in rows], tick=now)
                published = True
            except Exception as ex:  # noqa: BLE001 - a malformed row: publish the rest one by one
                self._fail(f"publish: {type(ex).__name__}: {ex}")
                for t, r in rows:
                    try:
                        self.store.publish(lambda d, t=t, r=r: d.put(t, r), tick=now)
                        published = True
                    except Exception as ex2:  # noqa: BLE001
                        self._fail(f"row {t}:{r.get('key')!r}: {type(ex2).__name__}: {ex2}")
        t_end = time.perf_counter()
        n_rows = 0
        with self._lock:
            st = self._st
            if published:
                st.publishes += 1
            for fl, row in done:
                self._running.remove(fl)
                self._release(fl)
                job = fl.entry.job
                k = (job.table, freeze(job.key))
                self._unrun(k)
                st.jobs_run += 1
                st.forks_run += len(fl.jobs)
                if row is None:
                    st.no_row += 1
                else:
                    n_rows += 1
                    st.latency_s.append(t_end - fl.t_dispatch)
                    st.age_s.append(t_end - fl.entry.t_submit)
                # deps changed while it ran: compute it again (dirty) unless a newer job is queued already
                if self._dirty.get(k, 0) > fl.mark and k not in self._queued and k in self._last:
                    self._push(k, self._last[k], self.priority_for(self.store.latest().row(*k), now, True))
            st.rows_written += n_rows
            st.t_last = t_end
        return n_rows

    # ---- the background thread ----
    def start(self, period_s: float | None = None) -> None:
        """Run :meth:`run_once` every ``period_s`` seconds on a daemon thread (until :meth:`stop`)."""
        if period_s is not None:
            self.period_s = float(period_s)
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="lab-scheduler", daemon=True)
        self._thread.start()

    def set_period(self, period_s: float) -> None:
        self.period_s = float(period_s)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as ex:  # noqa: BLE001 - never leave the game: log and go on
                self._fail(f"step: {type(ex).__name__}: {ex}")
            self._stop.wait(max(0.0, self.period_s))

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout: float = 10.0) -> bool:
        """Stop the thread (the step in progress finishes; forks in flight keep running in the pool and are
        collected by the next ``run_once``). True when the thread has ended."""
        self._stop.set()
        t = self._thread
        if t is not None:
            t.join(timeout)
            if t.is_alive():
                return False
        self._thread = None
        return True

    def close(self) -> None:
        """Stop the thread and close every session (forks in flight are dropped)."""
        self.stop()
        with self._lock:
            for ent in self._sessions.values():
                try:
                    ent.session.close()
                except Exception:  # noqa: BLE001 - best effort
                    pass
            self._sessions.clear()
            self._running.clear()
            self._running_keys.clear()

    # ---- metrics ----
    def stats(self) -> dict[str, Any]:
        with self._lock:
            st = self._st
            span = (st.t_last - st.t_first) if (st.t_first is not None and st.t_last is not None) else 0.0
            return {
                "submitted": st.submitted, "replaced": st.replaced, "dispatched": st.dispatched,
                "jobs_run": st.jobs_run, "forks_run": st.forks_run, "rows_written": st.rows_written,
                "no_row": st.no_row, "errors": st.errors, "last_error": st.last_error, "refreshed": st.refreshed,
                "dirtied": st.dirtied, "publishes": st.publishes,
                "queued": len(self._queued), "running": len(self._running), "dirty": len(self._dirty),
                "latency": _summary(st.latency_s), "age": _summary(st.age_s),
                "rows_per_s": round(st.rows_written / span, 2) if span > 0 else None,
                "forks_per_s": round(st.forks_run / span, 2) if span > 0 else None,
            }


__all__ = ["BOUNDARY_BAND", "LabJob", "LabScheduler", "MAX_AGE_TICKS", "TIER_BOUNDARY", "TIER_DIRTY", "TIER_NEW",
           "TIER_STALE", "boundary_distance", "priority_for", "staleness"]
