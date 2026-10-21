"""The shared fork executor of the kill finder and the vulnerability finder (DESIGN.md "Fork executor and budgets").

Both finders judge a plan by forking the (belief) match on the strict full-tick C++ engine
(:class:`.killfinder.KillFinder` / :class:`.vulnfinder.VulnForker`). The engine holds the GIL on any board with
towers and serialises Sims process-wide (PERFORMANCE.md §10.10), so parallel forks need processes. This module runs
the forks of one think either in the deciding process or on a persistent pool of spawn workers, behind one API:

    ex = ForkPool(gd, workers=8)                 # or InProcessExecutor(); shared_pool(8, gd) for a process-wide one
    s = ex.open(forker)                          # the forker's base state goes to each worker once (lazily)
    s.prefetch([job1, job2, ...])                # speculative: started on idle workers, never waited for
    rec = s.result(job)                          # blocking: the fork's record (killfinder._Fork / vulnfinder.ForkOutcome)
    s.close()

**Jobs** (:class:`ForkJob`): a plan's send schedule (the :class:`~.rushes.RushPlan`), the reaction set (kill finder:
reaction names and the leak hint; vulnerability finder: the fork copy of our :class:`~.reactions.ReactionPolicy`,
its set key and the baseline allowance), an optional horizon (``end_tick``) and the escalation level. A job's record
is a pure function of (base state, job): :func:`run_job` is the one code path, run by the in-process session and by
every worker, so the record does not depend on where or when it ran.

**Determinism.** The finders consume records in their own (sequential, adaptive) order and count their budgets on
consumption only (forks and simulated ticks, never wall time). Speculative forks that the search never consumes
cost CPU, not budget. So a think's verdicts, budgets and traces are identical on 0 (in-process), 1 or 16 workers
and independent of completion order; batch calls return records sorted by job id.

**Hard failure** (:class:`ForkPoolError`): a missing or stale extension (checked in the caller before any worker
starts, and again in every worker), a worker that fails to start or dies (``crash``: the pool is then unusable), a
job that raises (``error``, with the worker traceback) and, with ``strict`` (the pool's default), a fork that needed
the Python engine (``native``: ``NativeRequired`` inside the fork, verdict ``error``). Failures of speculative jobs
are raised only when the search consumes them (otherwise results would depend on the speculation).

**Escalation** lives in the finders (``KillFinder.fork``): an ``unresolved`` record is re-run once with the horizon
x ``escalate`` when the finder's budget has room, and the record says so (``escalated``). The pool starts the
escalated job speculatively as soon as an unresolved record arrives.

**Budgets per decision cycle** (:class:`CycleBudget`, :func:`think_order`): one fork / tick budget across both
finders' thinks launched in one ``act``; the order follows ``SearchConfig.fork_priority``.

Transfer: the base is the forker's state (``Rollout.state``, i.e. the prepared fork template plus anything submitted
to the base) and its scalar attributes, pickled once per think (GameData replaced by a persistent id) and sent to a
worker with its first job of that think; workers keep the last :data:`BASES_KEPT` bases.

**Batched messages** (:class:`ForkBatch`; the batch forker of ``bloonsim/match/forks.py``, branch ``act-batch``):
``session.prefetch_batches(jobs, batch=48)`` / ``session.results_batched(jobs)`` send up to 48 jobs of one base in
one ``("batch", seq, key, blob)`` message; the worker runs each through :func:`run_job` and answers
``("batch", seq, [("ok", rec, fork_s) | ("fail", kind, message, detail), ...])``; the parent files every record under
its job's key, so ``result(job)`` reads it as a single job's. Batches are never speculative, never followed up and
never consumed by the finders' thinks, whose per-job path is unchanged.
"""

from __future__ import annotations

import atexit
import io
import os
import pickle
import time
import traceback
from collections import OrderedDict, deque
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Iterable, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.decision.rushes import RushPlan

#: bases (forker states) a worker keeps; the parent mirrors the same LRU
BASES_KEPT = 6
#: attributes of a forker that are not shipped to the workers (rebuilt or coordinator-only)
_LOCAL_ATTRS = frozenset({"gd", "base", "executor", "_session", "room", "followups", "forks", "ticks",
                          "_tail_memo", "should_stop"})
ERROR_KINDS = ("extension", "init", "native", "error", "crash", "timeout", "closed")


class ForkPoolError(RuntimeError):
    """A fork could not be evaluated on the strict native engine (``kind``: one of :data:`ERROR_KINDS`)."""

    def __init__(self, kind: str, message: str, detail: str = "") -> None:
        self.kind = kind
        self.message = message
        self.detail = detail
        super().__init__(f"fork {kind}: {message}" + (f"\n{detail}" if detail else ""))

    def __reduce__(self) -> tuple[Any, ...]:
        return (ForkPoolError, (self.kind, self.message, self.detail))


# ------------------------------------------------------------------------------------------------------------------
# jobs
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class ForkJob:
    """One fork of a think. ``kind``: "kill" (``KillFinder.run``) or "vuln" (``VulnForker.run_vuln``)."""

    kind: str
    plan: "RushPlan | None"
    reactions: tuple[str, ...] = ()  # kill: the defender's reaction names
    leak_hint: int | None = None  # kill: first leak of the no-reaction fork (Red Hot Spikes timing)
    policy: Any = None  # vuln: the fork copy of our ReactionPolicy (mutated by the fork)
    set_key: str = "none"  # vuln: the reaction set's key ("baseline" for the no-rush fork)
    end_tick: int | None = None  # horizon override (None: the finder's B1 horizon of the plan)
    allowance: int = 0  # vuln: the no-rush baseline's natural leaks allowed on top of the tolerance
    escalation: int = 0  # 0: first run; 1: the re-run of an unresolved fork with a longer horizon

    @property
    def key(self) -> tuple:
        """The job's identity inside one session (records are cached and consumed by key)."""
        p = self.plan
        pk = None if p is None else (p.key, p.purchase_ticks, p.boost_tick)
        return (self.kind, pk, self.reactions, self.leak_hint, self.set_key, self.end_tick, self.allowance,
                self.escalation)


#: jobs per batched worker message (``ForkBatch``; the batch forker's default, ``match/forks.py``)
BATCH_MAX = 48


@dataclass(frozen=True, slots=True)
class ForkBatch:
    """Up to :data:`BATCH_MAX` jobs of one base in one worker message (the batch forker, ``bloonsim/match/forks.py``;
    DESIGN "Batch forker and positions"): amortises the base transfer and the pipe round trip over the batch. The
    worker runs every job through :func:`run_job`, exactly as a single job, and answers with one record per job;
    the parent files each record under its job's key, so ``session.result(job)`` reads it as it reads a single
    one. Batches are never speculative and never followed up."""

    jobs: tuple[ForkJob, ...]

    @property
    def key(self) -> tuple:
        return ("batch",) + tuple(j.key for j in self.jobs)


def escalated_job(job: ForkJob, forker: Any, factor: float) -> ForkJob:
    """``job`` with its horizon x ``factor`` (from the fork point) and ``escalation`` 1."""
    import math

    end = job.end_tick if job.end_tick is not None else forker.horizon_end(job.plan)
    t0 = int(forker.tick0)
    return replace(job, end_tick=t0 + int(math.ceil((int(end) - t0) * float(factor))), escalation=job.escalation + 1)


def run_job(forker: Any, job: ForkJob) -> Any:
    """Run one fork on ``forker`` (a KillFinder / VulnForker): the single code path of every executor."""
    if job.kind == "kill":
        return forker.run(job.plan, job.reactions, leak_hint=job.leak_hint, end_tick=job.end_tick)
    if job.kind == "vuln":
        forker.allowance = int(job.allowance)
        # the fork mutates its policy: run a copy, so the job (e.g. its escalated re-run) stays as built
        pol = job.policy.fork_copy() if job.policy is not None else None
        return forker.run_vuln(job.plan, pol, set_key=job.set_key, end_tick=job.end_tick)
    raise ValueError(f"unknown fork job kind {job.kind!r}")


def _native_failure(rec: Any) -> str | None:
    note = getattr(rec, "note", "") or ""
    if getattr(rec, "verdict", "") == "error":
        return note or "verdict error"
    return None


# ------------------------------------------------------------------------------------------------------------------
# pickling: GameData by reference
# ------------------------------------------------------------------------------------------------------------------

class _Pickler(pickle.Pickler):
    def __init__(self, f: Any, gd: Any) -> None:
        super().__init__(f, pickle.HIGHEST_PROTOCOL)
        self._gd = gd

    def persistent_id(self, obj: Any) -> Any:  # noqa: D102
        return "gd" if obj is self._gd else None


class _Unpickler(pickle.Unpickler):
    def __init__(self, f: Any, gd: Any) -> None:
        super().__init__(f)
        self._gd = gd

    def persistent_load(self, pid: Any) -> Any:  # noqa: D102
        if pid == "gd":
            return self._gd
        raise pickle.UnpicklingError(f"unknown persistent id {pid!r}")


def dumps(obj: Any, gd: Any) -> bytes:
    buf = io.BytesIO()
    _Pickler(buf, gd).dump(obj)
    return buf.getvalue()


def loads(blob: bytes, gd: Any) -> Any:
    return _Unpickler(io.BytesIO(blob), gd).load()


def forker_spec(forker: Any) -> bytes:
    """The forker's base for the workers: its class, its scalar attributes and its base state (pickled)."""
    attrs = {k: v for k, v in vars(forker).items() if k not in _LOCAL_ATTRS and k != "_ms"}
    state = forker.base.state  # the template plus anything submitted to the base (exported)
    return dumps((type(forker).__module__, type(forker).__qualname__, attrs, state), forker.gd)


def forker_from_spec(blob: bytes, gd: "GameData") -> Any:
    """A worker-side forker equal to the parent's (a strict base Rollout over the shipped state)."""
    import importlib

    from bloonsim.fast.rollout import Rollout

    mod, qual, attrs, state = loads(blob, gd)
    cls = getattr(importlib.import_module(mod), qual)
    f = cls.__new__(cls)
    vars(f).update(attrs)
    f.gd = gd
    f._ms = state
    f.base = Rollout(state, gd, copy=False, require_native=True)
    f.executor = None
    f._session = None
    f.room = None
    f.followups = None
    f.forks = 0
    f.ticks = 0
    return f


# ------------------------------------------------------------------------------------------------------------------
# statistics
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class PoolStats:
    """Work done by an executor (all sessions). ``consumed``: records the searches used; ``speculative_wasted``:
    forks run but never consumed (known when their session closes)."""

    jobs: int = 0
    consumed: int = 0
    speculative_wasted: int = 0
    ticks: int = 0
    fork_s: float = 0.0  # sum of the forks' wall time inside the workers
    bases: int = 0
    base_bytes: int = 0
    base_pickle_s: float = 0.0
    base_sends: int = 0
    wait_s: float = 0.0  # parent time blocked waiting for a record

    def as_dict(self) -> dict[str, Any]:
        return {k: (round(getattr(self, k), 4) if isinstance(getattr(self, k), float) else getattr(self, k))
                for k in self.__slots__}  # type: ignore[attr-defined]


# ------------------------------------------------------------------------------------------------------------------
# in-process executor
# ------------------------------------------------------------------------------------------------------------------

class _InProcessSession:
    lookahead = 0

    def __init__(self, ex: "InProcessExecutor", forker: Any) -> None:
        self.ex = ex
        self.forker = forker

    def prefetch(self, jobs: Iterable[ForkJob]) -> None:  # noqa: ARG002 - nothing to overlap with
        return None

    def result(self, job: ForkJob) -> Any:
        f = self.forker
        n0, t0 = f.forks, f.ticks  # the finder counts on consumption (KillFinder.fork)
        w0 = time.perf_counter()
        try:
            rec = run_job(f, job)
        finally:
            f.forks, f.ticks = n0, t0
        st = self.ex.stats
        st.jobs += 1
        st.consumed += 1
        st.ticks += int(rec.ticks)
        st.fork_s += time.perf_counter() - w0
        if self.ex.strict:
            why = _native_failure(rec)
            if why is not None:
                raise ForkPoolError("native", why)
        return rec

    def results(self, jobs: Sequence[ForkJob]) -> list[Any]:
        return [self.result(j) for j in jobs]

    def prefetch_batches(self, jobs: Sequence[ForkJob], batch: int = BATCH_MAX, *,
                         front: bool = False) -> None:  # noqa: ARG002 - nothing to overlap with
        return None

    def results_batched(self, jobs: Sequence[ForkJob], batch: int = BATCH_MAX) -> list[Any]:  # noqa: ARG002
        return self.results(jobs)

    def close(self) -> None:
        return None


class InProcessExecutor:
    """Forks run in the deciding process, one after another (``SearchConfig.fork_workers = 0``). ``strict``: raise
    :class:`ForkPoolError` on a fork that needed the Python engine (default off: the record keeps verdict
    ``error``, as the finders always did)."""

    workers = 0

    def __init__(self, strict: bool = False) -> None:
        self.strict = bool(strict)
        self.stats = PoolStats()

    def open(self, forker: Any) -> _InProcessSession:
        return _InProcessSession(self, forker)

    def close(self) -> None:
        return None


# ------------------------------------------------------------------------------------------------------------------
# worker processes
# ------------------------------------------------------------------------------------------------------------------

def _worker_main(conn: Any, fingerprint: str | None) -> None:
    """A fork worker: loads the GameData (sent once), checks the extension, then runs jobs until told to stop."""
    try:
        gd = pickle.loads(conn.recv_bytes())
        if fingerprint and getattr(gd, "fingerprint", None) != fingerprint:
            raise RuntimeError("worker GameData fingerprint differs from the caller's")
        from bloonsim import fast

        fast.require_extension()  # missing / stale ABI / sources newer than the build
        conn.send(("ready", os.getpid()))
    except BaseException as e:  # noqa: BLE001 - reported to the parent
        try:
            conn.send(("fail", "init", f"{type(e).__name__}: {e}", traceback.format_exc()))
        except OSError:
            pass
        return
    bases: OrderedDict[int, Any] = OrderedDict()
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            return
        tag = msg[0]
        if tag == "stop":
            return
        if tag == "base":
            _, key, blob = msg
            try:
                bases[key] = forker_from_spec(blob, gd)
            except BaseException as e:  # noqa: BLE001 - reported with the next job of this base
                bases[key] = ("fail", f"{type(e).__name__}: {e}", traceback.format_exc())
            while len(bases) > BASES_KEPT:
                bases.popitem(last=False)
            continue
        if tag == "drop":
            bases.pop(msg[1], None)
            continue
        if tag == "job":
            _, seq, key, jblob = msg
            t0 = time.perf_counter()
            try:
                f = _base_of(bases, key)
                job = loads(jblob, gd)
                rec = run_job(f, job)
                out: tuple = ("ok", seq, rec, time.perf_counter() - t0)
            except BaseException as e:  # noqa: BLE001 - every failure goes back to the parent
                out = ("fail", seq, "error", f"{type(e).__name__}: {e}", traceback.format_exc())
            conn.send(out)
            continue
        if tag == "batch":  # a ForkBatch: one record per job, each through run_job as a single job would be
            _, seq, key, bblob = msg
            try:
                f = _base_of(bases, key)
                jobs = loads(bblob, gd)
            except BaseException as e:  # noqa: BLE001 - the whole batch fails
                conn.send(("fail", seq, "error", f"{type(e).__name__}: {e}", traceback.format_exc()))
                continue
            results: list[tuple] = []
            for job in jobs:
                t0 = time.perf_counter()
                try:
                    rec = run_job(f, job)
                    results.append(("ok", rec, time.perf_counter() - t0))
                except BaseException as e:  # noqa: BLE001 - this job fails, the rest of the batch runs
                    results.append(("fail", "error", f"{type(e).__name__}: {e}", traceback.format_exc()))
            conn.send(("batch", seq, results))


def _base_of(bases: "OrderedDict[int, Any]", key: int) -> Any:
    f = bases.get(key)
    if f is None:
        raise RuntimeError(f"worker has no base {key}")
    if isinstance(f, tuple):
        raise RuntimeError(f"base {key} failed to load: {f[1]}\n{f[2]}")
    return f


@dataclass(slots=True)
class _Worker:
    proc: Any
    conn: Any
    pid: int = 0
    busy: tuple | None = None  # (seq, session, job)
    bases: OrderedDict = field(default_factory=OrderedDict)


class _PoolSession:
    """One think's forks on the pool (one base)."""

    def __init__(self, pool: "ForkPool", forker: Any) -> None:
        self.pool = pool
        self.forker = forker
        pool._key += 1
        self.key = pool._key
        self.lookahead = pool.lookahead
        self._blob: bytes | None = None
        self.done: dict[tuple, tuple] = {}  # job key -> ("ok", rec) | ("fail", kind, message, detail)
        self.walls: dict[tuple, float] = {}  # job key -> the fork's wall seconds inside the worker (reporting)
        self.wanted: set[tuple] = set()  # every key queued, running or done
        self.spec_open = 0  # speculative jobs queued or running
        self.consumed: set[tuple] = set()
        self.closed = False

    @property
    def blob(self) -> bytes:
        if self._blob is None:
            t0 = time.perf_counter()
            self._blob = forker_spec(self.forker)
            st = self.pool.stats
            st.bases += 1
            st.base_bytes += len(self._blob)
            st.base_pickle_s += time.perf_counter() - t0
        return self._blob

    def prefetch(self, jobs: Iterable[ForkJob]) -> None:
        for j in jobs:
            if self.spec_open >= self.lookahead:
                break
            self.pool._enqueue(self, j, speculative=True)
        self.pool._pump(block=False)

    def result(self, job: ForkJob) -> Any:
        k = job.key
        if k not in self.done:
            self.pool._enqueue(self, job, speculative=False)
            t0 = time.perf_counter()
            while k not in self.done:
                self.pool._pump(block=True)
            self.pool.stats.wait_s += time.perf_counter() - t0
        rec = self.done[k]
        if k not in self.consumed:
            self.consumed.add(k)
            self.pool.stats.consumed += 1
        if rec[0] != "ok":
            raise ForkPoolError(rec[1], rec[2], rec[3])
        r = rec[1]
        if self.pool.strict:
            why = _native_failure(r)
            if why is not None:
                raise ForkPoolError("native", why)
        return replace(r)

    def results(self, jobs: Sequence[ForkJob]) -> list[Any]:
        """Records of ``jobs`` (all started at once), in the given order."""
        self.prefetch_all(jobs)
        return [self.result(j) for j in jobs]

    def prefetch_all(self, jobs: Iterable[ForkJob]) -> None:
        for j in jobs:
            self.pool._enqueue(self, j, speculative=False, front=False)
        self.pool._pump(block=False)

    def prefetch_batches(self, jobs: Sequence[ForkJob], batch: int = BATCH_MAX, *, front: bool = False) -> None:
        """Queue ``jobs`` as :class:`ForkBatch` messages of up to ``batch`` jobs each (jobs already queued, running
        or done are left out), at the back of the queue (``front``: ahead of everything queued). Nothing is waited
        for: ``result(job)`` reads each record when it is needed."""
        n = max(1, int(batch))
        fresh: list[ForkJob] = []
        seen: set[tuple] = set()
        for j in jobs:
            k = j.key
            if k in self.wanted or k in seen:
                continue
            seen.add(k)
            fresh.append(j)
        for i in range(0, len(fresh), n):
            self.pool._enqueue_batch(self, ForkBatch(tuple(fresh[i:i + n])), front=front)
        self.pool._pump(block=False)

    def results_batched(self, jobs: Sequence[ForkJob], batch: int = BATCH_MAX) -> list[Any]:
        """Records of ``jobs`` run as batched messages, in the given order (the batch forker's blocking call)."""
        self.prefetch_batches(jobs, batch)
        return [self.result(j) for j in jobs]

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.pool._close_session(self)


class ForkPool:
    """A persistent pool of ``workers`` spawn processes running fork jobs (module docstring). Create once, reuse for
    every think; ``close()`` (or interpreter exit) stops the workers. ``lookahead``: speculative jobs in flight per
    session (default: ``workers``). ``strict``: raise on a fork that needed the Python engine (default on)."""

    def __init__(self, gd: "GameData", workers: int | None = None, *, lookahead: int | None = None,
                 strict: bool = True, timeout: float | None = None) -> None:
        import multiprocessing as mp

        from bloonsim import fast

        why = fast.extension_problem()
        if why is not None:
            raise ForkPoolError("extension", why.label)
        self.gd = gd
        self.workers = max(1, int(workers or (os.cpu_count() or 2)))
        self.lookahead = max(0, int(self.workers if lookahead is None else lookahead))
        self.strict = bool(strict)
        self.timeout = timeout
        self.stats = PoolStats()
        self.start_s = 0.0
        self.broken: str | None = None
        self._key = 0
        self._seq = 0
        self._queue: deque[tuple[_PoolSession, ForkJob, bool]] = deque()
        self._sessions: dict[int, _PoolSession] = {}
        self._w: list[_Worker] = []
        t0 = time.perf_counter()
        ctx = mp.get_context("spawn")
        gd_blob = pickle.dumps(gd, pickle.HIGHEST_PROTOCOL)
        fp = getattr(gd, "fingerprint", None)
        try:
            for _ in range(self.workers):
                parent, child = ctx.Pipe(duplex=True)
                p = ctx.Process(target=_worker_main, args=(child, fp), daemon=True, name="forkpool")
                p.start()
                child.close()
                self._w.append(_Worker(proc=p, conn=parent))
            for w in self._w:
                try:
                    w.conn.send_bytes(gd_blob)
                except OSError as e:
                    w.proc.join(timeout=5.0)
                    raise ForkPoolError("init", f"worker exited during start-up (exit code {w.proc.exitcode}; a "
                                                f"script that starts a pool needs the __main__ guard): {e}") from e
            for w in self._w:
                msg = self._recv(w, startup=True)
                if msg[0] != "ready":
                    raise ForkPoolError("init", f"worker failed to start: {msg[2]}", msg[3])
                w.pid = int(msg[1])
        except BaseException:
            self._terminate()
            raise
        self.start_s = time.perf_counter() - t0
        _POOLS.append(self)

    # ---- plumbing ----
    def _recv(self, w: _Worker, startup: bool = False) -> tuple:
        from multiprocessing.connection import wait

        while True:
            ready = wait([w.conn, w.proc.sentinel], timeout=self.timeout if not startup else 300.0)
            if not ready:
                raise ForkPoolError("timeout", f"worker {w.pid} silent for {self.timeout} s")
            if w.conn in ready:
                try:
                    return w.conn.recv()
                except (EOFError, OSError) as e:
                    self._crash(f"worker {w.pid} pipe closed ({e})")
            if w.proc.sentinel in ready and not w.conn.poll():
                self._crash(f"worker {w.pid or w.proc.pid} died (exit code {w.proc.exitcode})")

    def _crash(self, why: str) -> None:
        self.broken = why
        self._terminate()
        raise ForkPoolError("crash", why)

    def open(self, forker: Any) -> _PoolSession:
        if self.broken is not None:
            raise ForkPoolError("crash", f"pool unusable: {self.broken}")
        if not self._w:
            raise ForkPoolError("closed", "pool closed")
        s = _PoolSession(self, forker)
        self._sessions[s.key] = s
        return s

    def _enqueue(self, s: _PoolSession, job: ForkJob, *, speculative: bool, front: bool = True) -> None:
        k = job.key
        if k in s.wanted:
            if not speculative:  # needed now: move it to the front if it is still queued
                for i, (qs, qj, spec) in enumerate(self._queue):
                    if qs is s and qj.key == k:
                        del self._queue[i]
                        if spec:
                            s.spec_open -= 1
                        self._queue.appendleft((s, qj, False))
                        break
            return
        s.wanted.add(k)
        if speculative:
            s.spec_open += 1
            self._queue.append((s, job, True))
        elif front:
            self._queue.appendleft((s, job, False))
        else:
            self._queue.append((s, job, False))

    def _enqueue_batch(self, s: _PoolSession, b: ForkBatch, *, front: bool) -> None:
        """Queue a batch (never speculative); every job of it counts as wanted."""
        if not b.jobs:
            return
        for j in b.jobs:
            s.wanted.add(j.key)
        if front:
            self._queue.appendleft((s, b, False))
        else:
            self._queue.append((s, b, False))

    def _dispatch(self) -> None:
        idle = [w for w in self._w if w.busy is None]
        while idle and self._queue:
            s, job, spec = self._queue.popleft()
            if s.closed:
                continue
            # a worker that already holds this base, else the first idle one
            w = next((x for x in idle if s.key in x.bases), idle[0])
            idle.remove(w)
            if not w.proc.is_alive():
                self._crash(f"worker {w.pid} died (exit code {w.proc.exitcode})")
            try:
                if s.key not in w.bases:
                    w.conn.send(("base", s.key, s.blob))
                    self.stats.base_sends += 1
                    w.bases[s.key] = True
                    while len(w.bases) > BASES_KEPT:
                        w.bases.popitem(last=False)
                else:
                    w.bases.move_to_end(s.key)
                self._seq += 1
                if isinstance(job, ForkBatch):
                    w.conn.send(("batch", self._seq, s.key, dumps(job.jobs, self.gd)))
                else:
                    w.conn.send(("job", self._seq, s.key, dumps(job, self.gd)))
            except (OSError, ValueError) as e:
                self._crash(f"worker {w.pid} unreachable ({type(e).__name__}: {e})")
            w.busy = (self._seq, s, job, spec)
            self.stats.jobs += len(job.jobs) if isinstance(job, ForkBatch) else 1

    def _pump(self, block: bool) -> None:
        """Dispatch queued jobs to idle workers and collect finished ones (waits for one when ``block``)."""
        from multiprocessing.connection import wait

        if self.broken is not None:
            raise ForkPoolError("crash", f"pool unusable: {self.broken}")
        self._dispatch()
        busy = [w for w in self._w if w.busy is not None]
        if not busy:
            if block:
                raise ForkPoolError("error", "waiting for a fork that is neither queued nor running")
            return
        objs: list[Any] = [w.conn for w in busy] + [w.proc.sentinel for w in busy]
        ready = wait(objs, timeout=(self.timeout if block else 0.0))
        if block and not ready:
            raise ForkPoolError("timeout", f"no fork finished within {self.timeout} s")
        for w in busy:
            if w.conn in ready or (w.proc.sentinel in ready):
                if not w.conn.poll() and w.proc.sentinel in ready:
                    self._crash(f"worker {w.pid} died (exit code {w.proc.exitcode}) while running a fork")
                try:
                    msg = w.conn.recv()
                except (EOFError, OSError) as e:
                    self._crash(f"worker {w.pid} pipe closed ({e})")
                seq, s, job, spec = w.busy  # type: ignore[misc]
                w.busy = None
                if spec:
                    s.spec_open -= 1
                if s.closed:
                    self.stats.speculative_wasted += 1
                if msg[0] == "batch":  # one result per job of the batch, in the batch's order
                    for j, r in zip(job.jobs, msg[2]):
                        if r[0] == "ok":
                            self.stats.ticks += int(r[1].ticks)
                            self.stats.fork_s += float(r[2])
                            if not s.closed:
                                s.done[j.key] = ("ok", r[1])
                                s.walls[j.key] = float(r[2])
                        elif not s.closed:
                            s.done[j.key] = ("fail", r[1], r[2], r[3])
                elif msg[0] == "ok":
                    rec, fork_s = msg[2], msg[3]
                    self.stats.ticks += int(rec.ticks)
                    self.stats.fork_s += float(fork_s)
                    if not s.closed:
                        s.done[job.key] = ("ok", rec)
                        s.walls[job.key] = float(fork_s)
                        self._follow(s, job, rec)
                elif not s.closed:
                    fail = ("fail", msg[2], msg[3], msg[4])
                    for j in (job.jobs if isinstance(job, ForkBatch) else (job,)):
                        s.done[j.key] = fail
        self._dispatch()

    def _follow(self, s: _PoolSession, job: ForkJob, rec: Any) -> None:
        """Speculative follow-ups of an arrived record: the escalated re-run of an unresolved fork, and the jobs
        the finder's search would ask for next (``forker.followups``)."""
        f = s.forker
        nxt: list[ForkJob] = []
        esc = float(getattr(f, "escalate", 0.0) or 0.0)
        if rec.verdict == "unresolved" and esc > 0 and job.escalation == 0:
            nxt.append(escalated_job(job, f, esc))
        fu = getattr(f, "followups", None)
        if fu is not None:
            nxt.extend(fu(job, rec))
        for j in nxt:
            if s.spec_open >= s.lookahead:
                break
            self._enqueue(s, j, speculative=True)

    def _close_session(self, s: _PoolSession) -> None:
        self._sessions.pop(s.key, None)
        self._queue = deque(x for x in self._queue if x[0] is not s)
        self.stats.speculative_wasted += sum(1 for k, v in s.done.items() if k not in s.consumed)
        for w in self._w:
            if s.key in w.bases:
                del w.bases[s.key]
                try:
                    w.conn.send(("drop", s.key))
                except (OSError, ValueError):
                    pass

    def drain(self) -> None:
        """Wait until every running fork has finished (their records are dropped if their session is closed)."""
        while any(w.busy is not None for w in self._w):
            self._pump(block=True)

    def _terminate(self) -> None:
        for w in self._w:
            try:
                w.proc.terminate()
            except Exception:  # noqa: BLE001 - best effort
                pass
        for w in self._w:
            try:
                w.proc.join(timeout=2.0)
                w.conn.close()
            except Exception:  # noqa: BLE001
                pass
        self._w = []

    def close(self) -> None:
        if not self._w:
            return
        for w in self._w:
            try:
                w.conn.send(("stop",))
            except (OSError, ValueError):
                pass
        for w in self._w:
            w.proc.join(timeout=5.0)
            if w.proc.is_alive():
                w.proc.terminate()
                w.proc.join(timeout=2.0)
            try:
                w.conn.close()
            except OSError:
                pass
        self._w = []
        if self in _POOLS:
            _POOLS.remove(self)

    def __enter__(self) -> "ForkPool":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    @property
    def pids(self) -> list[int]:
        return [w.pid for w in self._w]


# ------------------------------------------------------------------------------------------------------------------
# the shared executor
# ------------------------------------------------------------------------------------------------------------------

_POOLS: list[ForkPool] = []
_DEFAULT: dict[str, Any] = {}


def _close_all() -> None:
    for p in list(_POOLS):
        try:
            p.close()
        except Exception:  # noqa: BLE001
            pass


atexit.register(_close_all)


def shared_pool(workers: int, gd: "GameData", *, lookahead: int | None = None) -> ForkPool:
    """The process-wide pool of ``workers`` workers for ``gd`` (created on first use, reused by every player and
    think; a different worker count or GameData replaces it)."""
    p = _DEFAULT.get("pool")
    fp = getattr(gd, "fingerprint", None)
    if (p is not None and p._w and p.broken is None and p.workers == int(workers)
            and getattr(p.gd, "fingerprint", None) == fp and (lookahead is None or p.lookahead == lookahead)):
        return p
    if p is not None:
        p.close()
    p = ForkPool(gd, workers, lookahead=lookahead)
    _DEFAULT["pool"] = p
    return p


def executor_for(workers: int, gd: "GameData", *, lookahead: int | None = None) -> Any:
    """``SearchConfig.fork_workers``: 0 = in-process, N = the shared pool of N workers."""
    if int(workers) <= 0:
        return InProcessExecutor()
    return shared_pool(int(workers), gd, lookahead=lookahead or None)


def set_default(executor: Any) -> None:
    """The executor finders use when none is passed (None: in-process)."""
    _DEFAULT["default"] = executor


def resolve_executor(executor: Any) -> Any:
    if executor is not None:
        return executor
    ex = _DEFAULT.get("default")
    if ex is None:
        ex = _DEFAULT["default_inproc"] = _DEFAULT.get("default_inproc") or InProcessExecutor()
    return ex


# ------------------------------------------------------------------------------------------------------------------
# budgets per decision cycle
# ------------------------------------------------------------------------------------------------------------------

PRIORITIES = ("auto", "kill", "vuln")


@dataclass(slots=True)
class CycleBudget:
    """The fork / simulated-tick budget of one decision cycle (one ``act``), shared by the finders' thinks launched
    in it, granted in :func:`think_order`. ``None`` = no shared cap (each finder keeps its own budget)."""

    max_forks: int | None = None
    max_ticks: int | None = None
    forks: int = 0
    ticks: int = 0
    spent: list[tuple[str, int, int]] = field(default_factory=list)  # (think, forks, ticks)

    def grant(self, forks: int, ticks: int | None) -> tuple[int, int | None]:
        """What a think may use: its own budget capped by what the cycle has left (forks; ticks, None = no cap)."""
        f = int(forks) if self.max_forks is None else max(0, min(int(forks), self.max_forks - self.forks))
        if self.max_ticks is None:
            t = ticks
        else:
            left = max(0, self.max_ticks - self.ticks)
            t = left if ticks is None else min(int(ticks), left)
        return f, t

    def spend(self, think: str, forks: int, ticks: int) -> None:
        self.forks += int(forks)
        self.ticks += int(ticks)
        self.spent.append((think, int(forks), int(ticks)))

    @property
    def exhausted(self) -> bool:
        return ((self.max_forks is not None and self.forks >= self.max_forks)
                or (self.max_ticks is not None and self.ticks >= self.max_ticks))


def think_order(priority: str, *, kill_hot: bool, at_risk: bool, rush_event: bool = False) -> tuple[str, str]:
    """Which finder spends the cycle budget first (``SearchConfig.fork_priority``):

    * ``"kill"`` / ``"vuln"``: always that one first;
    * ``"auto"``: on a rush event (``rush_event``: an opponent rush appeared on our track at this decision) the
      vulnerability re-check against the wave on the field first and the kill think (the opponent just spent) right
      after it in the same cycle, whatever ``kill_hot`` says; otherwise the kill finder first when a robust kill is
      possible (``kill_hot``: the last kill think found a robust kill, or a fragile one, i.e. a kill without the
      opponent's reactions), else the vulnerability finder first when our board is at risk (``at_risk``: the last
      threat report failed, a danger pause is on, or our reaction policy is responding to a rush), else the
      vulnerability finder first as well (survival first; the order of the thinks before the shared budget)."""
    if priority not in PRIORITIES:
        raise ValueError(f"fork_priority must be one of {PRIORITIES}, got {priority!r}")
    if priority == "auto" and rush_event:
        return ("threat", "kill")
    if priority == "kill" or (priority == "auto" and kill_hot):
        return ("kill", "threat")
    del at_risk  # at risk or not, the vulnerability finder goes first unless a kill is on
    return ("threat", "kill")


__all__ = ["BASES_KEPT", "BATCH_MAX", "CycleBudget", "ERROR_KINDS", "ForkBatch", "ForkJob", "ForkPool",
           "ForkPoolError", "InProcessExecutor", "PRIORITIES", "PoolStats", "escalated_job", "executor_for",
           "forker_from_spec", "forker_spec", "resolve_executor", "run_job", "set_default", "shared_pool",
           "think_order"]
