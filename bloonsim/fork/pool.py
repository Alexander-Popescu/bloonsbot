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

**Transfer: resident beliefs and recipes** (branch ``live-resident``; DESIGN "Resident beliefs and recipes"). The
forkers of one think are all built from the same belief state with small, known edits, so a forker ships as a
*recipe* (:class:`Recipe`): the root state (the belief, pickled once per root and sent once per worker:
``("belief", bkey, blob)``; workers keep :data:`BELIEFS_KEPT` roots, LRU, the parent mirrors it), the ops that derived
the constructor's state from it (``perturb_rng``), the constructor's keyword arguments and the post-construction
edits (``set_eco_stream``, ``KillFinder.submit_base``): ``("recipe", skey, rblob)``. The worker runs the real
constructor (:func:`forker_from_recipe`), so the base is built by the same code as the parent's. With
``ForkPool(verify_recipes=True)`` (every test) the recipe carries the parent base's native state hash and the worker
compares the rebuilt one (a mismatch fails the job: kind ``"recipe"``). A forker whose base was edited outside a
recorded op (its ``_recipe_ok`` cleared, or the base's native state replaced / given an action since the last recorded
op) ships its full base as before (``("base", skey, blob)``: the scalar attributes and ``Rollout.state``, GameData by a
persistent id; ``PoolStats.recipe_fallbacks``). Workers keep the last :data:`BASES_KEPT` forkers either way.

**Batched messages** (:class:`ForkBatch`; the batch forker of ``bloonsim/match/forks.py``, branch ``act-batch``):
``session.prefetch_batches(jobs, batch=48)`` / ``session.results_batched(jobs)`` send up to 48 jobs of one base in
one ``("batch", seq, key, blob)`` message; the worker runs each through :func:`run_job` and answers
``("batch", seq, [("ok", rec, fork_s) | ("fail", kind, message, detail), ...])``; the parent files every record under
its job's key, so ``result(job)`` reads it as a single job's. Batches are never speculative, never followed up and
never consumed by the finders' thinks, whose per-job path is unchanged.

**Lanes** (T4, ``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.5): every session belongs to a lane,
``pool.open(forker, lane="core")`` (the default: every existing caller) or ``lane="lab"`` (the background labs of
``bloonsim/lab``). Each lane has its own FIFO queue; the dispatcher hands every queued core job to a free worker
before any lab job, and a lab job runs only while fewer than ``workers - reserve_core_workers`` workers are busy with
lab work (``reserve_core_workers``: default 2 when ``workers >= 4``, else 0; at most ``workers - 1``), so a core
request finds a free worker at once, or (no reserve) waits at most for the shortest running lab fork. A running fork
is never interrupted. Lanes change only *when* a job runs, never its record (a pure function of base and job, as
above) nor what the finders consume, so core results and budgets are identical with or without lab work.
``PoolStats`` counts per lane: jobs dispatched (``lane_jobs``), records back (``lane_done``), the time jobs sat in
their queue (``lane_queue_s`` / ``lane_queue_max_s``), the workers' run time (``lane_fork_s``) and the parent's
blocked time (``lane_wait_s``). A lab caller polls without blocking (``session.ready(jobs)``); the pool lock is
never held across a lab wait.
"""

from __future__ import annotations

import atexit
import io
import os
import functools
import pickle
import threading
import time
import traceback
from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.rush.lattice import RushPlan

#: bases (forkers built from a recipe or shipped whole) a worker keeps; the parent mirrors the same LRU
BASES_KEPT = 6
#: belief roots (the states the forkers of a think are built from) a worker keeps; the parent mirrors the same LRU
BELIEFS_KEPT = 4
#: derived states (``perturb_rng``) whose origin is remembered for the recipes (strong references, LRU)
DERIVED_KEPT = 16
#: attributes of a forker that are not shipped to the workers (rebuilt or coordinator-only)
_LOCAL_ATTRS = frozenset({"gd", "base", "executor", "_session", "room", "followups", "forks", "ticks",
                          "_tail_memo", "should_stop", "_recipe", "_recipe_ok", "_recipe_fp"})
ERROR_KINDS = ("extension", "init", "native", "error", "crash", "timeout", "closed", "recipe")
#: the pool's lanes (module docstring "Lanes"): core jobs are dispatched before any lab job
LANES = ("core", "lab")


def resolve_workers(workers: "int | str | None") -> int:
    """A worker count: ``"all"`` (or None) = ``os.cpu_count()``, else the int (the owner allows every core live,
    PLAN 2026-11-07 §3 Q4; the live default is switched by the T9 swap, not here)."""
    if workers is None or (isinstance(workers, str) and workers.strip().lower() == "all"):
        return max(1, int(os.cpu_count() or 2))
    return int(workers)


def default_reserve(workers: int) -> int:
    """Workers kept free of lab work by default: 2 on a pool of 4 or more, else 0."""
    return 2 if int(workers) >= 4 else 0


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
    """One fork of a think. ``kind``: "kill" (``KillFinder.run``), "vuln" (``VulnForker.run_vuln``), "econ"
    (``VulnForker.run_econ``) or "plan" (``VulnForker.run_plan``, the v2 planner's candidate x branch fork)."""

    kind: str
    plan: "RushPlan | None"
    reactions: tuple[str, ...] = ()  # kill: the defender's reaction names
    leak_hint: int | None = None  # kill: first leak of the no-reaction fork (Red Hot Spikes timing)
    policy: Any = None  # vuln: the fork copy of our ReactionPolicy (mutated by the fork)
    set_key: str = "none"  # vuln: the reaction set's key ("baseline" for the no-rush fork)
    end_tick: int | None = None  # horizon override (None: the finder's B1 horizon of the plan)
    allowance: int = 0  # vuln: the no-rush baseline's natural leaks allowed on top of the tolerance
    escalation: int = 0  # 0: first run; 1: the re-run of an unresolved fork with a longer horizon
    #: [C10-1b] a no-rush baseline (plan None) records the attacker's round flow and returns it in its record
    #: (``shadow_ref``); not in ``key``: the record's fields are the same either way
    reference: bool = False
    #: [C10-1b] the baseline's ``ShadowRef``: the fork runs with the attacker's field shadowed when its horizon is
    #: within the reference, and re-runs on both fields when the shadow is refused or marked (the record is always
    #: the two-field record); not in ``key``
    shadow_ref: Any = None
    #: econ: our purchases (absolute tick, action) of the economy planner's fork (``VulnForker.run_econ``)
    buys: tuple = ()
    #: plan (v2 planner, ``VulnForker.run_plan``): the planner's actions (absolute tick, action) on side ``me``,
    #: the reaction keys driving the forker's side (the defender of ``plan``), the planner's side and his delay
    ours: tuple = ()
    his_reactions: tuple[str, ...] = ()
    me: int = -1
    his_delay: int = 0
    #: plan: the defender's (this forker side's) lives unbounded (an attack fork: the match does not end on his
    #: death, the record carries his excess leak and death fraction); and the fork's tick cap (the wall), None: none
    unbounded: bool = False
    tick_cap: int | None = None

    @property
    def key(self) -> tuple:
        """The job's identity inside one session (records are cached and consumed by key; ``reference`` and
        ``shadow_ref`` change how a record is computed, never its fields, so they are not part of it)."""
        p = self.plan
        pk = None if p is None else (p.key, p.purchase_ticks, p.boost_tick)
        k = (self.kind, pk, self.reactions, self.leak_hint, self.set_key, self.end_tick, self.allowance,
             self.escalation)
        if self.kind == "plan":
            k = k + (tuple((t, repr(a)) for t, a in self.ours), self.his_reactions, self.me, self.his_delay,
                     self.unbounded, self.tick_cap)
        return k + (tuple((t, repr(a)) for t, a in self.buys),) if self.buys else k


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
    sh = {}
    if job.reference or job.shadow_ref is not None:  # [C10-1b] (keyword arguments only when used)
        sh = {"reference": bool(job.reference), "shadow_ref": job.shadow_ref}
    if job.kind == "kill":
        return forker.run(job.plan, job.reactions, leak_hint=job.leak_hint, end_tick=job.end_tick, **sh)
    if job.kind == "vuln":
        forker.allowance = int(job.allowance)
        # the fork mutates its policy: run a copy, so the job (e.g. its escalated re-run) stays as built
        pol = job.policy.fork_copy() if job.policy is not None else None
        return forker.run_vuln(job.plan, pol, set_key=job.set_key, end_tick=job.end_tick, **sh)
    if job.kind == "econ":
        return forker.run_econ(job.buys, int(job.end_tick), set_key=job.set_key)
    if job.kind == "plan":
        return forker.run_plan(job.ours, job.plan, job.his_reactions, int(job.end_tick), set_key=job.set_key,
                               me=job.me, his_delay=job.his_delay, policy=job.policy, unbounded=job.unbounded,
                               tick_cap=job.tick_cap)
    raise ValueError(f"unknown fork job kind {job.kind!r}")


def _native_failure(rec: Any) -> str | None:
    # a plan fork's PlanOutcome carries its message in ``error`` (its ``note`` is the defender model's)
    note = getattr(rec, "note", "") or getattr(rec, "error", "") or ""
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
# recipes: a forker's base as a pure function of (root state, derive ops, constructor arguments, post ops)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class Recipe:
    """How a forker's base is built: ``cls(apply(derive, root), gd=gd, executor=None, **ctor_kwargs)``, then
    ``post_ops`` in order. ``root``: the state object passed to the constructor, or the original state of a derived
    one (``derive``: the ops that made it from the root, e.g. ``(("perturb_rng", seed),)``). ``ctor_kwargs``: every
    constructor argument except ``state``, ``gd`` and ``executor``. ``post_ops``: ``("eco_stream", rows)``
    (``VulnForker.set_eco_stream``), ``("his_stream", rows)`` (``VulnForker.set_his_stream``) and ``("submit", player, action)`` (``KillFinder.submit_base``)."""

    root: Any
    derive: tuple[tuple, ...]
    cls: type
    ctor_kwargs: dict[str, Any]
    post_ops: list[tuple] = field(default_factory=list)


#: id(derived state) -> (derived state, its origin, op): ``perturb_rng`` tags its results (``MatchState`` is a slotted
#: dataclass without ``__weakref__``, so the tag lives here, with strong references, LRU)
_DERIVED: "OrderedDict[int, tuple[Any, Any, tuple]]" = OrderedDict()


def note_derived(state: Any, origin: Any, op: tuple) -> None:
    """Remember that ``state`` is ``op`` applied to ``origin`` (``queries.perturb_rng``)."""
    _DERIVED[id(state)] = (state, origin, tuple(op))
    _DERIVED.move_to_end(id(state))
    while len(_DERIVED) > DERIVED_KEPT:
        _DERIVED.popitem(last=False)


def root_of(state: Any) -> tuple[Any, tuple[tuple, ...]]:
    """(root, derive ops): the original state ``state`` was derived from (itself if none) and the ops, oldest first."""
    ops: list[tuple] = []
    cur = state
    while True:
        e = _DERIVED.get(id(cur))
        if e is None or e[0] is not cur:
            break
        ops.append(e[2])
        cur = e[1]
    return cur, tuple(reversed(ops))


def perturb_rng(state: Any, seed: int) -> Any:
    """A copy of ``state`` with the engine's randomness re-drawn from ``seed`` and every input identical (knob
    "redraw" of ``tools/bench_flips.py``): each tower object's ``rng_state`` (both fields, in (field, id) order),
    ``MatchState.rng`` (``RngStreams(seed)``) and the held round seed. The seed derivation keeps ``bench_flips``'s
    salt, so sample ``s`` here is sample ``s`` of the stored flip results."""
    from bloonsim.match.snapshot import clone_state
    from bloonsim.rng import RngStreams, Stream, fnv1a64, splitmix64

    st = clone_state(state, drop_events=True)
    g = Stream(state=splitmix64((int(seed) * 0x9E3779B97F4A7C15 ^ fnv1a64("bench_flips")) & ((1 << 64) - 1)))
    for side in st.sides:
        for tid in sorted(side.towers):
            side.towers[tid].rng_state = g.minstd_seed()
    st.rng = RngStreams(seed=int(g.next_u64() & 0x7FFFFFFFFFFFFFFF))
    if st.round.round_seed:
        st.round.round_seed = st.rng.get("host.round_seed").minstd_seed()
    note_derived(st, state, ("perturb_rng", int(seed)))  # a forker built on ``st`` ships as (state, this op)
    return st


def _derive(state: Any, op: tuple) -> Any:
    if op[0] == "perturb_rng":
        return perturb_rng(state, int(op[1]))
    raise ValueError(f"unknown derive op {op!r}")


def base_fingerprint(base: Any) -> tuple | None:
    """What identifies the native base state between two recorded edits: the C++ Sim object (``invalidate`` replaces
    it) and its action counter (``submit`` advances it). None: the base is not native (no recipe)."""
    sim = getattr(base, "_sim", None)
    if sim is None:
        return None
    return (sim, int(sim.action_seq))


def seal_recipe(forker: Any) -> None:
    """End of a forker constructor: the base now equals what its recipe builds."""
    fp = base_fingerprint(forker.base)
    forker._recipe_fp = fp
    forker._recipe_ok = fp is not None and getattr(forker, "_recipe", None) is not None


def recipe_intact(forker: Any) -> bool:
    """True while the forker's base is exactly what its recipe builds (``_recipe_ok`` and no unrecorded edit of the
    native base since the last recorded op); an unrecorded edit clears ``_recipe_ok`` for good."""
    if not getattr(forker, "_recipe_ok", False):
        return False
    fp, cur = getattr(forker, "_recipe_fp", None), base_fingerprint(forker.base)
    ok = fp is not None and cur is not None and fp[0] is cur[0] and fp[1] == cur[1]
    if not ok:
        forker._recipe_ok = False
    return ok


@contextmanager
def recipe_op(forker: Any, op: tuple) -> Iterator[None]:
    """Record ``op`` as a post-construction edit of ``forker``'s base (the edit runs inside the block). An edit on a
    recipe that no longer describes the base, or one that raises, leaves the forker on the full-base path."""
    rec = vars(forker).get("_recipe")
    intact = rec is not None and recipe_intact(forker)
    try:
        yield
    except BaseException:
        forker._recipe_ok = False
        raise
    if intact:
        rec.post_ops.append(tuple(op))
        forker._recipe_fp = base_fingerprint(forker.base)
        forker._recipe_ok = forker._recipe_fp is not None


def forker_recipe(forker: Any) -> Recipe | None:
    """The forker's recipe when it still describes its base (else None: ship the full base)."""
    rec = vars(forker).get("_recipe")
    if rec is None or type(forker) is not rec.cls or not recipe_intact(forker):
        return None
    return rec


def _apply_post(f: Any, op: tuple) -> None:
    if op[0] == "eco_stream":
        f.set_eco_stream(op[1])
    elif op[0] == "his_stream":  # [def-stream] VulnForker.set_his_stream
        f.set_his_stream(*op[1:])
    elif op[0] == "submit":
        f.submit_base(int(op[1]), op[2])
    else:
        raise ValueError(f"unknown post op {op[0]!r}")


class RecipeMismatch(RuntimeError):
    """The worker-rebuilt base's native state hash differs from the parent's (``verify_recipes``)."""


def _root_blob(root: Any, gd: Any) -> bytes:
    """The root state pickled for the workers. Its event log is left out: every recipe consumer clones the root with
    ``drop_events=True`` first (``prepare_fork``, ``perturb_rng``), so history never reaches a base."""
    ev = getattr(root, "events", None)
    if ev is None or not getattr(ev, "events", None):
        return dumps(root, gd)
    root.events = type(ev)(events=[], keep_all=ev.keep_all)
    try:
        return dumps(root, gd)
    finally:
        root.events = ev


def _root_fp(root: Any) -> tuple:
    """A cheap guard against a root edited in place after it was shipped (the player never does: every forker clones
    its belief); a changed fingerprint registers the object again under a new key."""
    try:
        return (int(root.tick), int(root.action_seq), len(root.pending_actions),
                tuple((float(p.cash), int(p.lives), float(p.income)) for p in root.players))
    except AttributeError:
        return ()


def recipe_blob(forker: Any, rec: Recipe, bkey: int, gd: Any, *, verify: bool = False) -> bytes:
    """The ``rblob`` of a ``("recipe", skey, rblob)`` message: (class module / qualname, the scalar attributes as
    :func:`forker_spec` sends them, the root's key, derive, ctor_kwargs, post_ops, the base's native state hash or
    None)."""
    attrs = {k: v for k, v in vars(forker).items() if k not in _LOCAL_ATTRS and k != "_ms"}
    want = int(forker.base.state_hash()) if verify else None
    return dumps((type(forker).__module__, type(forker).__qualname__, attrs, int(bkey), tuple(rec.derive),
                  dict(rec.ctor_kwargs), tuple(rec.post_ops), want), gd)


def forker_from_recipe(rblob: bytes, beliefs: "OrderedDict[int, Any]", gd: "GameData") -> Any:
    """A worker-side forker built by the real constructor from its recipe over a resident root: apply ``derive`` to
    the root, call the constructor with ``ctor_kwargs``, apply ``post_ops`` in order, then ``vars(f).update(attrs)``.
    With a ``base_hash`` (``verify_recipes``) the rebuilt base must hash as the parent's (:class:`RecipeMismatch`)."""
    import importlib

    mod, qual, attrs, bkey, derive, kw, ops, want = loads(rblob, gd)
    root = beliefs.get(bkey)
    if root is None:
        raise RuntimeError(f"worker has no belief {bkey}")
    beliefs.move_to_end(bkey)  # the LRU use the parent mirrors
    if isinstance(root, _Failed):
        raise RuntimeError(f"belief {bkey} failed to load: {root.message}\n{root.detail}")
    state = root
    for op in derive:
        state = _derive(state, op)
    cls = getattr(importlib.import_module(mod), qual)
    f = cls(state, gd=gd, executor=None, **kw)
    f.base.require_native = True  # the pool is strict, as ``forker_from_spec``
    for op in ops:
        _apply_post(f, op)
    vars(f).update(attrs)
    f.executor = None
    f._session = None
    f.room = None
    f.followups = None
    f.forks = 0
    f.ticks = 0
    if want is not None:
        got = int(f.base.state_hash())
        if got != int(want):
            raise RecipeMismatch(f"{qual}: rebuilt base hash {got:#x} != parent's {int(want):#x} "
                                 f"(derive {derive}, ops {[o[0] for o in ops]})")
    return f


@dataclass(slots=True)
class _Failed:
    """A worker-side base or belief that failed to load (reported with the next job that needs it)."""

    kind: str
    message: str
    detail: str


class _BaseFailure(Exception):
    def __init__(self, kind: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.kind, self.message, self.detail = kind, message, detail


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
    bases: int = 0  # full forker bases pickled (the fallback path; 0 on the recipe path)
    base_bytes: int = 0
    base_pickle_s: float = 0.0
    base_sends: int = 0  # full forker bases shipped (one per forker and worker; 0 on the recipe path)
    wait_s: float = 0.0  # parent time blocked waiting for a record
    belief_pickles: int = 0  # root states pickled (once per root while the parent's registry keeps it)
    belief_sends: int = 0  # root states shipped (once per root and worker while the worker keeps it)
    belief_bytes: int = 0  # bytes of the root pickles (per pickle)
    belief_pickle_s: float = 0.0
    recipe_sends: int = 0  # recipes shipped (one per forker and worker that ran one of its jobs)
    recipe_bytes: int = 0  # bytes of the recipe pickles (per forker)
    recipe_fallbacks: int = 0  # forkers shipped whole because their base was edited outside a recorded op
    #: [C10-1b] forks whose record came from a valid shadow run (the attacker's field not stepped)
    shadow_forks: int = 0
    #: [C10-1b] forks that asked for a shadow and ran on both fields, by reason: a refusal (``refused:<REASON>``,
    #: ``Rollout.shadow``), a mark during the run (``<REASON>``, ``Rollout.SHADOW_REASONS``: the attempt is discarded
    #: and the fork re-run) or ``HORIZON`` (the fork's horizon is past the reference)
    shadow_fallbacks: dict[str, int] = field(default_factory=dict)
    #: [C10-1b] ticks simulated with the attacker shadowed (valid runs and discarded attempts)
    shadow_ticks: int = 0
    #: [T4 lanes] per lane ("core" / "lab"): jobs dispatched to a worker, records (or failures) back, the seconds
    #: jobs sat in their lane's queue (enqueue -> dispatch; sum and max) and the parent's blocked time in ``result``
    lane_jobs: dict[str, int] = field(default_factory=lambda: {k: 0 for k in LANES})
    lane_done: dict[str, int] = field(default_factory=lambda: {k: 0 for k in LANES})
    lane_queue_s: dict[str, float] = field(default_factory=lambda: {k: 0.0 for k in LANES})
    lane_queue_max_s: dict[str, float] = field(default_factory=lambda: {k: 0.0 for k in LANES})
    lane_wait_s: dict[str, float] = field(default_factory=lambda: {k: 0.0 for k in LANES})
    lane_fork_s: dict[str, float] = field(default_factory=lambda: {k: 0.0 for k in LANES})  # worker run time

    def note_queued(self, lane: str, n: int, waited_s: float) -> None:
        """``n`` jobs of ``lane`` dispatched after ``waited_s`` seconds in their queue."""
        self.lane_jobs[lane] = self.lane_jobs.get(lane, 0) + int(n)
        self.lane_queue_s[lane] = self.lane_queue_s.get(lane, 0.0) + float(waited_s) * int(n)
        self.lane_queue_max_s[lane] = max(self.lane_queue_max_s.get(lane, 0.0), float(waited_s))

    def note_shadow(self, rec: Any) -> None:
        """Count a record's shadow status (``_Fork.shadow`` / ``ForkOutcome.shadow``)."""
        s = str(getattr(rec, "shadow", "") or "")
        if not s:
            return
        self.shadow_ticks += int(getattr(rec, "shadow_ticks", 0) or 0)
        if s == "on":
            self.shadow_forks += 1
        else:
            why = s.split(":", 1)[1] if s.startswith(("fallback:", "skip:")) else s
            self.shadow_fallbacks[why] = self.shadow_fallbacks.get(why, 0) + 1

    def as_dict(self) -> dict[str, Any]:
        def rnd(v: Any) -> Any:
            return round(v, 4) if isinstance(v, float) else v

        return {k: (rnd(getattr(self, k)) if not isinstance(getattr(self, k), dict)
                    else {a: rnd(b) for a, b in getattr(self, k).items()})
                for k in self.__slots__}  # type: ignore[attr-defined]


# ------------------------------------------------------------------------------------------------------------------
# in-process executor
# ------------------------------------------------------------------------------------------------------------------

class _InProcessSession:
    lookahead = 0

    def __init__(self, ex: "InProcessExecutor", forker: Any, lane: str = "core") -> None:
        self.ex = ex
        self.forker = forker
        self.lane = lane

    def prefetch(self, jobs: Iterable[ForkJob]) -> None:  # noqa: ARG002 - nothing to overlap with
        return None

    def prefetch_all(self, jobs: Iterable[ForkJob]) -> None:  # noqa: ARG002 - nothing to overlap with
        return None

    def ready(self, jobs: Iterable[ForkJob] = ()) -> bool:  # noqa: ARG002
        """Always True: ``result`` runs the fork now (the lab scheduler's poll on the in-process executor)."""
        return True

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
        st.note_queued(self.lane, 1, 0.0)
        st.lane_done[self.lane] = st.lane_done.get(self.lane, 0) + 1
        st.ticks += int(rec.ticks)
        dt = time.perf_counter() - w0
        st.fork_s += dt
        st.lane_fork_s[self.lane] = st.lane_fork_s.get(self.lane, 0.0) + dt
        st.note_shadow(rec)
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
    reserve_core = 0
    lab_capacity = 0

    def __init__(self, strict: bool = False) -> None:
        self.strict = bool(strict)
        self.stats = PoolStats()

    def open(self, forker: Any, *, lane: str = "core") -> _InProcessSession:
        if lane not in LANES:
            raise ValueError(f"lane must be one of {LANES}, got {lane!r}")
        return _InProcessSession(self, forker, lane)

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
    beliefs: OrderedDict[int, Any] = OrderedDict()
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            return
        tag = msg[0]
        if tag == "stop":
            return
        if tag == "belief":  # a root state the recipes of this worker are built from (LRU, mirrored by the parent)
            _, key, blob = msg
            try:
                beliefs[key] = loads(blob, gd)
            except BaseException as e:  # noqa: BLE001 - reported with the next recipe of this root
                beliefs[key] = _Failed("error", f"{type(e).__name__}: {e}", traceback.format_exc())
            beliefs.move_to_end(key)
            while len(beliefs) > BELIEFS_KEPT:
                beliefs.popitem(last=False)
            continue
        if tag in ("base", "recipe"):
            _, key, blob = msg
            try:
                bases[key] = forker_from_spec(blob, gd) if tag == "base" else forker_from_recipe(blob, beliefs, gd)
            except RecipeMismatch as e:  # reported with the next job of this base
                bases[key] = _Failed("recipe", str(e), "")
            except BaseException as e:  # noqa: BLE001 - reported with the next job of this base
                bases[key] = _Failed("error", f"base {key} failed to load: {type(e).__name__}: {e}",
                                     traceback.format_exc())
            bases.move_to_end(key)
            while len(bases) > BASES_KEPT:
                bases.popitem(last=False)
            continue
        if tag == "drop":
            bases.pop(msg[1], None)
            continue
        if tag == "keys":  # tests: the worker's resident forkers and roots, LRU order (the parent's mirrors)
            conn.send(("keys", list(bases), list(beliefs)))
            continue
        if tag == "warm":  # compile this map's static tables in this worker: a strict Rollout stepped, then dropped
            t0 = time.perf_counter()
            try:
                from bloonsim.fast.rollout import Rollout

                st, n = loads(msg[1], gd)
                r = Rollout(st, gd, copy=False, require_native=True)
                r.step(int(n))
                del r, st
                conn.send(("warm", 1000.0 * (time.perf_counter() - t0)))
            except BaseException as e:  # noqa: BLE001 - reported to the caller of ForkPool.warm
                conn.send(("fail", 0, "error", f"warm: {type(e).__name__}: {e}", traceback.format_exc()))
            continue
        if tag == "job":
            _, seq, key, jblob = msg
            t0 = time.perf_counter()
            try:
                f = _base_of(bases, key)
                job = loads(jblob, gd)
                rec = run_job(f, job)
                out: tuple = ("ok", seq, rec, time.perf_counter() - t0)
            except _BaseFailure as e:
                out = ("fail", seq, e.kind, e.message, e.detail)
            except BaseException as e:  # noqa: BLE001 - every failure goes back to the parent
                out = ("fail", seq, "error", f"{type(e).__name__}: {e}", traceback.format_exc())
            conn.send(out)
            continue
        if tag == "batch":  # a ForkBatch: one record per job, each through run_job as a single job would be
            _, seq, key, bblob = msg
            try:
                f = _base_of(bases, key)
                jobs = loads(bblob, gd)
            except _BaseFailure as e:  # the whole batch fails
                conn.send(("fail", seq, e.kind, e.message, e.detail))
                continue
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


def _save_crash(pool: Any, s: Any, job: Any, why: str) -> Any:
    """Round 10: the base (``forker_spec``, the whole forker) and the job (or batch) a worker died running, pickled
    under ``game_data/fork_crashes/`` (``tools/fork_crash.py`` runs it again in one process); the path, or None when
    the forker cannot be written."""
    from pathlib import Path

    d = Path(__file__).resolve().parents[2] / "game_data" / "fork_crashes"
    d.mkdir(parents=True, exist_ok=True)
    f = s.forker
    base = forker_spec(f)
    jobs = tuple(job.jobs) if isinstance(job, ForkBatch) else (job,)
    blob = {"why": str(why), "time": time.time(), "lane": str(s.lane), "tick0": getattr(f, "tick0", None),
            "base": base, "jobs": dumps(jobs, pool.gd), "forker_type": type(f).__name__,
            "mode": getattr(pool.gd.rules, "mode", None), "ruleset": getattr(pool.gd.rules, "ruleset", None)}
    try:  # the recipe the worker built the base from (a base built this way can differ from the full base)
        r = s.recipe()
        if r is not None:
            ent, rblob = r
            blob.update(recipe=rblob, belief_key=int(ent.key), belief=pool._belief_blob(ent))
    except Exception as e:  # noqa: BLE001 - the full base is still written
        blob["recipe_error"] = f"{type(e).__name__}: {e}"
    p = d / f"crash_{int(time.time())}_{os.getpid()}_{len(pool.lost)}.pkl"
    p.write_bytes(pickle.dumps(blob, pickle.HIGHEST_PROTOCOL))
    return p


def _base_of(bases: "OrderedDict[int, Any]", key: int) -> Any:
    f = bases.get(key)
    if f is None:
        raise RuntimeError(f"worker has no base {key}")
    if isinstance(f, _Failed):
        raise _BaseFailure(f.kind, f.message, f.detail)
    bases.move_to_end(key)
    return f


@dataclass(slots=True)
class _Worker:
    proc: Any
    conn: Any
    pid: int = 0
    busy: tuple | None = None  # (seq, session, job)
    bases: OrderedDict = field(default_factory=OrderedDict)
    beliefs: OrderedDict = field(default_factory=OrderedDict)  # mirror of the worker's resident roots (LRU)


@dataclass(slots=True)
class _Root:
    """A root state registered with the pool: its key, the object (kept alive so its id stays unique), a guard
    fingerprint and its pickle (made on the first send)."""

    key: int
    obj: Any
    fp: tuple
    blob: bytes | None = None


def _locked(fn: Callable) -> Callable:
    """Run a :class:`ForkPool` / :class:`_PoolSession` method under the pool's lock (the pool is shared by the
    decider thread's planner and the think thread)."""

    @functools.wraps(fn)
    def run(self: Any, *a: Any, **kw: Any) -> Any:
        lock = getattr(self, "_lock", None) or self.pool._lock
        with lock:
            return fn(self, *a, **kw)

    return run


class _PoolSession:
    """One think's forks on the pool (one base)."""

    def __init__(self, pool: "ForkPool", forker: Any, lane: str = "core") -> None:
        self.pool = pool
        self.forker = forker
        self.lane = lane  # "core" | "lab" (module docstring "Lanes")
        pool._key += 1
        self.key = pool._key
        self.lookahead = pool.lookahead
        self._blob: bytes | None = None
        self._recipe: Any = None  # None: not built yet; False: full-base path; (root entry, rblob)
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

    def recipe(self) -> "tuple[_Root, bytes] | None":
        """(root entry, recipe blob) of this session's forker, built once at its first dispatch (as the full base
        was), or None when the forker ships its full base (:func:`forker_recipe`)."""
        if self._recipe is None:
            pool = self.pool
            rec = forker_recipe(self.forker) if pool.recipes else None
            if rec is None:
                self._recipe = False
                if pool.recipes:
                    pool.stats.recipe_fallbacks += 1
            else:
                f = self.forker
                ent = pool._root_entry(rec.root)
                rblob = recipe_blob(f, rec, ent.key, pool.gd, verify=pool.verify_recipes)
                pool.stats.recipe_bytes += len(rblob)
                self._recipe = (ent, rblob)
        return self._recipe or None

    @_locked
    def prefetch(self, jobs: Iterable[ForkJob]) -> None:
        for j in jobs:
            if self.spec_open >= self.lookahead:
                break
            self.pool._enqueue(self, j, speculative=True)
        self.pool._pump(block=False)

    @_locked
    def result(self, job: ForkJob) -> Any:
        k = job.key
        if k not in self.done:
            self.pool._enqueue(self, job, speculative=False)
            t0 = time.perf_counter()
            while k not in self.done:
                self.pool._pump(block=True)
            dt = time.perf_counter() - t0
            self.pool.stats.wait_s += dt
            lw = self.pool.stats.lane_wait_s
            lw[self.lane] = lw.get(self.lane, 0.0) + dt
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

    @_locked
    def ready(self, jobs: Iterable[ForkJob] = ()) -> bool:
        """Never blocks: dispatch queued jobs and collect finished ones once, then True when every job of ``jobs``
        has its record (or failure) here, so ``result`` returns at once (the lab scheduler's poll). A broken or closed
        pool answers True: ``result`` then raises its :class:`ForkPoolError`."""
        if self.pool.broken is not None or not self.pool._w:
            return True
        self.pool._pump(block=False)
        return all(j.key in self.done for j in jobs)

    @_locked
    def prefetch_all(self, jobs: Iterable[ForkJob]) -> None:
        for j in jobs:
            self.pool._enqueue(self, j, speculative=False, front=False)
        self.pool._pump(block=False)

    @_locked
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

    @_locked
    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.pool._close_session(self)


class ForkPool:
    """A persistent pool of ``workers`` spawn processes running fork jobs (module docstring). Create once, reuse for
    every think; ``close()`` (or interpreter exit) stops the workers. ``lookahead``: speculative jobs in flight per
    session (default: ``workers``). ``strict``: raise on a fork that needed the Python engine (default on).
    ``recipes``: ship forkers as recipes over resident roots (default on; off = every forker ships its full base, the
    path before ``live-resident``). ``verify_recipes``: every recipe carries the parent base's native state hash and
    the worker checks the rebuilt one (kind ``"recipe"`` on a mismatch; on in every test, off in play).
    ``workers="all"``: ``os.cpu_count()``. ``reserve_core_workers``: workers never given lab-lane work (module
    docstring "Lanes"; default :func:`default_reserve`, at most ``workers - 1``)."""

    def __init__(self, gd: "GameData", workers: int | str | None = None, *, lookahead: int | None = None,
                 strict: bool = True, timeout: float | None = None, recipes: bool = True,
                 verify_recipes: bool = False, reserve_core_workers: int | None = None) -> None:
        import multiprocessing as mp

        from bloonsim import fast

        why = fast.extension_problem()
        if why is not None:
            raise ForkPoolError("extension", why.label)
        self.gd = gd
        self.workers = max(1, resolve_workers(workers or None))
        rc = default_reserve(self.workers) if reserve_core_workers is None else int(reserve_core_workers)
        self.reserve_core = max(0, min(rc, self.workers - 1))
        self.lookahead = max(0, int(self.workers if lookahead is None else lookahead))
        self.strict = bool(strict)
        self.timeout = timeout
        self.recipes = bool(recipes)
        self.verify_recipes = bool(verify_recipes)
        self.stats = PoolStats()
        self.start_s = 0.0
        self.broken: str | None = None
        # [fix 2026-11-06] one lock over the queue / workers / sessions: the v2 planner forks on the decider thread
        # while the think thread's scan / speculation forks on the same pool (live arena_20261106T040549Z t1681
        # "'_Fork' object has no attribute 'round'", t1743 "waiting for a fork that is neither queued nor running":
        # one thread collected the other's records, two threads dispatched to one idle worker)
        self._lock = threading.RLock()
        self._key = 0
        self._seq = 0
        self._bkey = 0
        self._roots: OrderedDict[int, _Root] = OrderedDict()  # registered roots (LRU of BELIEFS_KEPT)
        self._root_ids: dict[int, int] = {}  # id(root) -> its key in ``_roots``
        # (session, job or batch, speculative, enqueue perf_counter): the core lane's queue and the lab lane's
        self._queue: deque[tuple[_PoolSession, Any, bool, float]] = deque()
        self._lab_queue: deque[tuple[_PoolSession, Any, bool, float]] = deque()
        self._sessions: dict[int, _PoolSession] = {}
        self._w: list[_Worker] = []
        #: round 10: workers lost while running a fork (each replaced; the fork fails with kind "crash", its base and
        #: job kept on disk for the reproduction: :meth:`_lose_worker`)
        self.lost: list[dict[str, Any]] = []
        self.max_replacements = 8
        t0 = time.perf_counter()
        ctx = mp.get_context("spawn")
        gd_blob = pickle.dumps(gd, pickle.HIGHEST_PROTOCOL)
        fp = getattr(gd, "fingerprint", None)
        self._spawn_args = (ctx, gd_blob, fp)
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

    def _lose_worker(self, w: _Worker, why: str) -> None:
        """Round 10 (no root without recourse): worker ``w`` died while running a fork (a native crash in the
        engine). Before, the pool was then unusable for the rest of the game (snowy r10a2 t14400: every lab job
        failed, the bot played 2,400 ticks on a stale hold row with $9,111 idle and died). Now: the fork's job (or
        batch) fails with kind ``crash`` (its record says why), its base and job are written under
        ``game_data/fork_crashes/`` for the reproduction (``tools/fork_crash.py``), the worker is replaced and the
        pool goes on. More than ``max_replacements`` losses, or a replacement that fails to start: the pool is
        broken as before."""
        busy = w.busy
        w.busy = None
        info: dict[str, Any] = {"why": why, "pid": int(w.pid or 0), "t": time.time()}
        if busy is not None:
            seq, s, job, spec = busy
            if spec:
                s.spec_open -= 1
            info.update(seq=int(seq), lane=str(s.lane), batch=isinstance(job, ForkBatch))
            try:
                path = _save_crash(self, s, job, why)
                info["file"] = None if path is None else str(path)
            except Exception as e:  # noqa: BLE001 - the record of the crash never stops the pool
                info["file_error"] = f"{type(e).__name__}: {e}"
            fail = ("fail", "crash", f"worker died running this fork: {why}", str(info.get("file") or ""))
            if not s.closed:
                for j in (job.jobs if isinstance(job, ForkBatch) else (job,)):
                    s.done[j.key] = fail
        self.lost.append(info)
        try:
            w.conn.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if w.proc.is_alive():
                w.proc.kill()
            w.proc.join(timeout=2.0)
        except Exception:  # noqa: BLE001
            pass
        if len(self.lost) > int(self.max_replacements):
            self._crash(f"{len(self.lost)} workers lost (last: {why})")
        try:
            nw = self._spawn_worker()
        except BaseException as e:  # noqa: BLE001
            self._crash(f"replacement worker failed to start after {why}: {type(e).__name__}: {e}")
        self._w[self._w.index(w)] = nw

    def _spawn_worker(self) -> _Worker:
        """One worker started and ready (its handshake done): a replacement (:meth:`_lose_worker`)."""
        ctx, gd_blob, fp = self._spawn_args
        parent, child = ctx.Pipe(duplex=True)
        p = ctx.Process(target=_worker_main, args=(child, fp), daemon=True, name="forkpool")
        p.start()
        child.close()
        nw = _Worker(proc=p, conn=parent)
        nw.conn.send_bytes(gd_blob)
        msg = self._recv(nw, startup=True)
        if msg[0] != "ready":
            raise ForkPoolError("init", f"worker failed to start: {msg[2]}", msg[3])
        nw.pid = int(msg[1])
        return nw

    @property
    def lab_capacity(self) -> int:
        """Workers lab-lane jobs may occupy at once (``workers - reserve_core``)."""
        return max(0, self.workers - self.reserve_core)

    @_locked
    def open(self, forker: Any, *, lane: str = "core") -> _PoolSession:
        if lane not in LANES:
            raise ValueError(f"lane must be one of {LANES}, got {lane!r}")
        if self.broken is not None:
            raise ForkPoolError("crash", f"pool unusable: {self.broken}")
        if not self._w:
            raise ForkPoolError("closed", "pool closed")
        fgd = getattr(forker, "gd", None)
        if fgd is not None and fgd is not self.gd and data_identity(fgd) != data_identity(self.gd):
            # the workers run every fork on the pool's GameData: another mode / ruleset (same files) fails every
            # fork natively ("config mode/ruleset differs from GameData"), so refuse the forker outright
            raise ForkPoolError("init", f"forker GameData {data_identity(fgd)[1:]} differs from the pool's "
                                        f"{data_identity(self.gd)[1:]}")
        s = _PoolSession(self, forker, lane)
        self._sessions[s.key] = s
        return s

    def _lane_queue(self, s: _PoolSession) -> "deque[tuple[_PoolSession, Any, bool, float]]":
        return self._lab_queue if s.lane == "lab" else self._queue

    @_locked
    def _enqueue(self, s: _PoolSession, job: ForkJob, *, speculative: bool, front: bool = True) -> None:
        k = job.key
        q = self._lane_queue(s)
        if k in s.wanted:
            if not speculative:  # needed now: move it to the front (of its lane) if it is still queued
                for i, (qs, qj, spec, t) in enumerate(q):
                    if qs is s and qj.key == k:
                        del q[i]
                        if spec:
                            s.spec_open -= 1
                        q.appendleft((s, qj, False, t))
                        break
            return
        s.wanted.add(k)
        now = time.perf_counter()
        if speculative:
            s.spec_open += 1
            q.append((s, job, True, now))
        elif front:
            q.appendleft((s, job, False, now))
        else:
            q.append((s, job, False, now))

    @_locked
    def _enqueue_batch(self, s: _PoolSession, b: ForkBatch, *, front: bool) -> None:
        """Queue a batch (never speculative); every job of it counts as wanted."""
        if not b.jobs:
            return
        for j in b.jobs:
            s.wanted.add(j.key)
        q = self._lane_queue(s)
        if front:
            q.appendleft((s, b, False, time.perf_counter()))
        else:
            q.append((s, b, False, time.perf_counter()))

    # ---- resident roots and recipes ----
    def _root_entry(self, root: Any) -> _Root:
        """The registered entry of ``root`` (by identity; a root whose guard fingerprint changed is registered
        again under a new key). The registry keeps :data:`BELIEFS_KEPT` roots, LRU."""
        k = self._root_ids.get(id(root))
        if k is not None:
            e = self._roots.get(k)
            if e is not None and e.obj is root and e.fp == _root_fp(root):
                self._roots.move_to_end(k)
                return e
        self._bkey += 1
        e = _Root(key=self._bkey, obj=root, fp=_root_fp(root))
        self._roots[e.key] = e
        self._root_ids[id(root)] = e.key
        while len(self._roots) > BELIEFS_KEPT:
            _, old = self._roots.popitem(last=False)
            if self._root_ids.get(id(old.obj)) == old.key:
                del self._root_ids[id(old.obj)]
        return e

    def _belief_blob(self, e: _Root) -> bytes:
        if e.blob is None:
            t0 = time.perf_counter()
            e.blob = _root_blob(e.obj, self.gd)
            st = self.stats
            st.belief_pickles += 1
            st.belief_bytes += len(e.blob)
            st.belief_pickle_s += time.perf_counter() - t0
        return e.blob

    def _ship(self, s: _PoolSession, w: _Worker) -> None:
        """Give worker ``w`` the forker of session ``s``: its root (when the worker does not hold it) and its recipe,
        or its full base. The parent's mirrors (``w.beliefs``, ``w.bases``) follow the worker's LRUs exactly."""
        r = s.recipe()
        if r is None:
            w.conn.send(("base", s.key, s.blob))
            self.stats.base_sends += 1
        else:
            ent, rblob = r
            if ent.key in w.beliefs:
                w.beliefs.move_to_end(ent.key)
            else:
                w.conn.send(("belief", ent.key, self._belief_blob(ent)))
                self.stats.belief_sends += 1
                w.beliefs[ent.key] = True
                while len(w.beliefs) > BELIEFS_KEPT:
                    w.beliefs.popitem(last=False)
            w.conn.send(("recipe", s.key, rblob))
            self.stats.recipe_sends += 1
        w.bases[s.key] = True
        while len(w.bases) > BASES_KEPT:
            w.bases.popitem(last=False)

    def worker_keys(self) -> list[tuple[list[int], list[int]]]:
        """Tests: each worker's (forker keys, root keys) in LRU order, as the worker reports them (compare with the
        parent's mirrors ``_w[i].bases`` / ``_w[i].beliefs``). Running forks are drained first."""
        self.drain()
        out = []
        for w in self._w:
            w.conn.send(("keys",))
            msg = self._recv(w)
            out.append((list(msg[1]), list(msg[2])))
        return out

    @_locked
    def warm(self, state: Any, ticks: int = 60) -> list[float]:
        """Warm every worker before the clock (``live-warm``): each builds a strict ``Rollout`` of ``state``, steps
        ``ticks`` and drops it, which compiles the map's static tables in that process (a worker's first fork pays
        up to 1.3 s otherwise). Returns each worker's ms, in worker order. No record and no stat a verdict reads
        change; running forks are drained first."""
        if self.broken is not None:
            raise ForkPoolError("crash", f"pool unusable: {self.broken}")
        if not self._w:
            raise ForkPoolError("closed", "pool closed")
        from bloonsim.match.snapshot import clone_state

        self.drain()
        blob = dumps((clone_state(state, drop_events=True), int(ticks)), self.gd)
        for w in self._w:
            try:
                w.conn.send(("warm", blob))
            except (OSError, ValueError) as e:
                self._crash(f"worker {w.pid} unreachable ({type(e).__name__}: {e})")
        out: list[float] = []
        fail: tuple | None = None
        for w in self._w:
            msg = self._recv(w)
            if msg[0] == "warm":
                out.append(float(msg[1]))
            else:
                fail = fail or msg
        if fail is not None:
            raise ForkPoolError("error", fail[3], fail[4])
        return out

    def _dispatch(self) -> None:
        """Hand queued jobs to idle workers: every core-lane job first, then lab-lane jobs while fewer than
        :attr:`lab_capacity` workers run lab work (module docstring "Lanes"). Running forks are never interrupted."""
        idle = [w for w in self._w if w.busy is None]
        while idle and self._queue:
            s, job, spec, t = self._queue.popleft()
            if s.closed:
                continue
            self._send(idle, s, job, spec, t)
        if not (idle and self._lab_queue):
            return
        room = self.lab_capacity - sum(1 for w in self._w if w.busy is not None and w.busy[1].lane == "lab")
        while idle and room > 0 and self._lab_queue:
            s, job, spec, t = self._lab_queue.popleft()
            if s.closed:
                continue
            self._send(idle, s, job, spec, t)
            room -= 1

    def _send(self, idle: list[_Worker], s: _PoolSession, job: Any, spec: bool, t_enq: float) -> None:
        waited = time.perf_counter() - t_enq  # the queue wait ends at dispatch (shipping is transfer, not queueing)
        # a worker that already holds this base, else the first idle one
        w = next((x for x in idle if s.key in x.bases), idle[0])
        idle.remove(w)
        if not w.proc.is_alive():
            i = self._w.index(w)
            self._lose_worker(w, f"worker {w.pid} died idle (exit code {w.proc.exitcode})")
            w = self._w[i]
        try:
            if s.key not in w.bases:
                self._ship(s, w)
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
        n = len(job.jobs) if isinstance(job, ForkBatch) else 1
        self.stats.jobs += n
        self.stats.note_queued(s.lane, n, waited)

    @_locked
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
                try:
                    dead = not w.conn.poll() and w.proc.sentinel in ready
                except (EOFError, OSError):
                    dead = True
                if dead:
                    w.proc.join(timeout=1.0)
                    self._lose_worker(w, f"worker {w.pid} died (exit code {w.proc.exitcode}) while running a fork")
                    continue
                try:
                    msg = w.conn.recv()
                except (EOFError, OSError) as e:
                    w.proc.join(timeout=1.0)
                    self._lose_worker(w, f"worker {w.pid} pipe closed ({e}; exit code {w.proc.exitcode})")
                    continue
                seq, s, job, spec = w.busy  # type: ignore[misc]
                w.busy = None
                ld = self.stats.lane_done
                ld[s.lane] = ld.get(s.lane, 0) + (len(job.jobs) if isinstance(job, ForkBatch) else 1)
                if spec:
                    s.spec_open -= 1
                if s.closed:
                    self.stats.speculative_wasted += 1
                if msg[0] == "batch":  # one result per job of the batch, in the batch's order
                    for j, r in zip(job.jobs, msg[2]):
                        if r[0] == "ok":
                            self.stats.ticks += int(r[1].ticks)
                            self.stats.fork_s += float(r[2])
                            self.stats.lane_fork_s[s.lane] = self.stats.lane_fork_s.get(s.lane, 0.0) + float(r[2])
                            self.stats.note_shadow(r[1])
                            if not s.closed:
                                s.done[j.key] = ("ok", r[1])
                                s.walls[j.key] = float(r[2])
                        elif not s.closed:
                            s.done[j.key] = ("fail", r[1], r[2], r[3])
                elif msg[0] == "ok":
                    rec, fork_s = msg[2], msg[3]
                    self.stats.ticks += int(rec.ticks)
                    self.stats.fork_s += float(fork_s)
                    self.stats.lane_fork_s[s.lane] = self.stats.lane_fork_s.get(s.lane, 0.0) + float(fork_s)
                    self.stats.note_shadow(rec)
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

    @_locked
    def _close_session(self, s: _PoolSession) -> None:
        self._sessions.pop(s.key, None)
        self._queue = deque(x for x in self._queue if x[0] is not s)
        self._lab_queue = deque(x for x in self._lab_queue if x[0] is not s)
        self.stats.speculative_wasted += sum(1 for k, v in s.done.items() if k not in s.consumed)
        for w in self._w:
            if s.key in w.bases:
                del w.bases[s.key]
                try:
                    w.conn.send(("drop", s.key))
                except (OSError, ValueError):
                    pass

    @_locked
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


def data_identity(gd: Any) -> tuple:
    """What a worker's GameData must match: the data files (``fingerprint``) AND the rules it was loaded with.
    The fingerprint alone does not tell an Arena GameData from another mode / ruleset over the same files: the
    shared pool kept the first trace's GameData (m18) and every fork of a later trace loaded with other rules (m19)
    failed natively, "config mode/ruleset differs from GameData"."""
    rules = getattr(gd, "rules", None)
    return (getattr(gd, "fingerprint", None), getattr(rules, "mode", None), getattr(rules, "ruleset", None))


def shared_pool(workers: int | str, gd: "GameData", *, lookahead: int | None = None,
                reserve_core_workers: int | None = None) -> ForkPool:
    """The process-wide pool of ``workers`` workers for ``gd`` (created on first use, reused by every player and
    think; a different worker count, GameData (:func:`data_identity`: files, mode, ruleset) or an explicit other
    ``reserve_core_workers`` replaces it). ``workers="all"``: ``os.cpu_count()``."""
    n = resolve_workers(workers)
    p = _DEFAULT.get("pool")
    if (p is not None and p._w and p.broken is None and p.workers == n
            and data_identity(p.gd) == data_identity(gd) and (lookahead is None or p.lookahead == lookahead)
            and (reserve_core_workers is None
                 or p.reserve_core == max(0, min(int(reserve_core_workers), n - 1)))):
        return p
    if p is not None:
        p.close()
    p = ForkPool(gd, n, lookahead=lookahead, reserve_core_workers=reserve_core_workers)
    _DEFAULT["pool"] = p
    return p


def executor_for(workers: int | str, gd: "GameData", *, lookahead: int | None = None,
                 reserve_core_workers: int | None = None) -> Any:
    """``SearchConfig.fork_workers``: 0 = in-process, N = the shared pool of N workers, ``"all"`` = the shared pool
    of ``os.cpu_count()`` workers."""
    n = resolve_workers(workers)
    if n <= 0:
        return InProcessExecutor()
    return shared_pool(n, gd, lookahead=lookahead or None, reserve_core_workers=reserve_core_workers)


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


__all__ = ["BASES_KEPT", "BATCH_MAX", "BELIEFS_KEPT", "CycleBudget", "ERROR_KINDS", "ForkBatch", "ForkJob",
           "ForkPool", "ForkPoolError", "InProcessExecutor", "LANES", "PRIORITIES", "PoolStats", "Recipe",
           "RecipeMismatch", "base_fingerprint", "data_identity", "default_reserve", "escalated_job", "executor_for",
           "forker_from_recipe", "forker_from_spec", "forker_recipe", "forker_spec", "note_derived", "recipe_intact",
           "recipe_op", "resolve_executor", "resolve_workers", "root_of", "run_job", "seal_recipe", "set_default",
           "shared_pool", "think_order"]
