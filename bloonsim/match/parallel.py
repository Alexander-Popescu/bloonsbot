"""Parallel what-if simulations for the bot's analyzers.  [WS5]

``run_what_ifs`` fans jobs out over a ``ProcessPoolExecutor``. Each worker process loads ``GameData`` once
(initializer). Workers inherit it with the fork start method, or reload it from ``(root, mode, ruleset)`` and
check ``fingerprint`` with spawn. A job carries pickled state bytes, a scripted action list and a horizon. The
result is a small summary, not a state. Results come back in job order. ``workers=0`` runs inline (tests,
debugging).

Extra keyword options (WS5):
* ``gd``: a ``GameData`` to use instead of loading one. Workers receive it pickled once (initializer), which also
  works for test fixtures. Without it, workers call ``load_game_data(root, mode, ruleset)``; when the caller
  passes ``fingerprint``, a mismatch raises.
* ``match_options``: ``Match`` keyword options (e.g. ``phase_overrides`` as ``"module:function"`` strings, which
  pickle).
* ``setup``: ``"module:function"`` run once in each worker after loading (e.g. to install test fakes).

[hooks] Options for callers with their own job types (``bloonsim.analysis``):
* ``mp_context``: a ``multiprocessing`` context or start-method name. With the ``"fork"`` method and a ``gd``, the
  workers inherit ``gd`` and ``state`` from the parent (copy-on-write, nothing pickled); otherwise they are
  pickled once per worker (initializer). ``None`` = the default context, ``gd`` pickled once per worker (as before).
* ``state``: a state shared by every job (``WorkerContext.state``); a ``WhatIfJob`` with empty ``state_bytes``
  runs on a clone of it, so jobs need not carry the state.
* ``runner``: ``runner(job, ctx: WorkerContext) -> result`` (a top-level callable or ``"module:function"``) run
  for each job instead of :func:`run_what_if`. Jobs and results must pickle; results come back in job order.

[C5] ``require_native=True`` (training): no silent fallback to the Python engine. The caller fails right away when
``bloonsim._cfull`` is missing or stale (``bloonsim.fast.NativeRequired``); every job checks its state's config with
``bloonsim.fast.training_check`` (once per config per process: a loadout tower outside
``bridge.NATIVE_TOWER_TYPES`` fails the job) and runs on the full-tick engine in strict mode, so the first tick that
would run on Python raises ``NativeRequired`` (re-raised in the caller with its reason). Custom runners see
``WorkerContext.require_native`` and should build their steppers with ``Rollout(..., require_native=True)``.

Job semantics: the state is restored with ``snapshot.from_bytes``; the job's actions are submitted in ``seq``
order (actions stamped before the state's tick are rejected with ValueError); then up to ``horizon_ticks`` ticks
run (fewer if the match ends, or after the first tick with a leak when ``stop_on_first_leak``). Lives lost and
leaked RBE are summed from ``LIVES_LOST`` events emitted during the job.
"""

from __future__ import annotations

import os
import pickle
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Sequence

from bloonsim.match.actions import StampedAction

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData


@dataclass(frozen=True, slots=True)
class WhatIfJob:
    state_bytes: bytes = b""  # snapshot.to_bytes(state); empty = a clone of run_what_ifs(state=...)
    actions: tuple[StampedAction, ...] = ()  # scripted actions for both players
    horizon_ticks: int = 0
    stop_on_first_leak: bool = False
    tag: str = ""  # caller's label (e.g. rush id)


@dataclass(frozen=True, slots=True)
class WhatIfResult:
    tag: str
    end_tick: int
    lives_lost: tuple[int, int]
    first_leak_tick: tuple[int | None, int | None]
    leaked_rbe: tuple[int, int]
    result_winner: int | None
    digest: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class WorkerContext:
    """What a job runner sees in its process: the GameData, the shared state (``run_what_ifs(state=...)``, None
    without one; never modify it, clone it) and the ``Match`` options."""

    gd: "GameData"
    state: Any
    match_options: dict[str, Any]
    #: [C5] strict: the jobs must run entirely on the C++ engine (``run_what_ifs(require_native=True)``)
    require_native: bool = False


# process-level worker context (set by the initializer, inherited through fork, or set temporarily inline)
_WORKER: dict[str, Any] = {}


def worker_context() -> WorkerContext:
    if "gd" not in _WORKER:
        raise RuntimeError("no GameData in this process: use run_what_ifs (or _init_worker) first")
    return WorkerContext(gd=_WORKER["gd"], state=_WORKER.get("state"),
                         match_options=_WORKER.get("match_options", {}),
                         require_native=bool(_WORKER.get("require_native")))


def _native_gate(state: Any, gd: "GameData") -> Any:
    """[C5] Strict jobs: ``training_check`` on the state's config (memoized per config in this process) and the config
    switched to ``core="cpp_full"`` (not part of the digest). Returns the config to run with."""
    import dataclasses

    from bloonsim import fast

    fast.require_extension()
    cfg = state.config
    memo = _WORKER.setdefault("_checked", set())
    try:
        key: Any = (id(gd), cfg)  # identity-cache key (the config is a frozen dataclass); never an ordering
        memo.__contains__(key)  # raises TypeError when a field is unhashable
    except TypeError:  # an unhashable field: check every job
        key = None
    if key is None or key not in memo:
        fast.training_check(cfg, gd)
        if key is not None:
            memo.add(key)
    return dataclasses.replace(cfg, core="cpp_full") if getattr(cfg, "core", None) != "cpp_full" else cfg


def _resolve_runner(runner: "Callable[..., Any] | str | None") -> "Callable[..., Any] | None":
    if runner is None or callable(runner):
        return runner
    from bloonsim.engine.phases import resolve

    return resolve(runner)


def _init_worker(root: str | None, mode: str | None, ruleset: str | None, gd_bytes: bytes | None,
                 fingerprint: str | None, match_options: dict[str, Any] | None, setup: str | None,
                 state_bytes: bytes | None = None, runner: "Callable[..., Any] | str | None" = None,
                 require_native: bool = False) -> None:
    if gd_bytes is not None:
        gd = pickle.loads(gd_bytes)
    else:
        from bloonsim.constants import DEFAULT_MODE, DEFAULT_RULESET
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data(root, mode or DEFAULT_MODE, ruleset or DEFAULT_RULESET)
    if fingerprint and gd.fingerprint != fingerprint:
        raise RuntimeError("worker GameData fingerprint differs from the caller's")
    _WORKER["gd"] = gd
    _WORKER["match_options"] = dict(match_options or {})
    _WORKER["state"] = pickle.loads(state_bytes) if state_bytes is not None else None
    _WORKER["runner"] = _resolve_runner(runner)
    _WORKER["require_native"] = bool(require_native)
    if setup:
        from bloonsim.engine.phases import resolve

        resolve(setup)()


def _init_inherited(setup: str | None) -> None:
    """Fork start method: ``_WORKER`` was set in the parent before the workers forked; only ``setup`` runs."""
    if setup:
        from bloonsim.engine.phases import resolve

        resolve(setup)()


def _run_job(job: Any) -> Any:
    runner = _WORKER.get("runner")
    if runner is None:
        return run_what_if(job)
    return runner(job, worker_context())


def run_what_if(job: WhatIfJob) -> WhatIfResult:
    """Run one job in this process (uses the process-cached GameData)."""
    from bloonsim.match.events import EventKind
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state, from_bytes, state_digest

    if "gd" not in _WORKER:
        raise RuntimeError("no GameData in this process: use run_what_ifs (or _init_worker) first")
    gd: GameData = _WORKER["gd"]
    if job.state_bytes:
        state = from_bytes(job.state_bytes)
    elif _WORKER.get("state") is not None:
        state = clone_state(_WORKER["state"])
    else:
        raise ValueError("WhatIfJob without state_bytes needs run_what_ifs(state=...)")
    strict = bool(_WORKER.get("require_native"))
    if strict:
        state.config = _native_gate(state, gd)
    match = Match.from_state(state, gd, **_WORKER.get("match_options", {}))
    if strict:
        from bloonsim.fast.drive import make_strict

        make_strict(match)
    start_tick = state.tick
    n_events = len(state.events.events)
    for sa in sorted(job.actions, key=lambda a: a.seq):
        match.submit(sa.player, [sa.action], at_tick=sa.tick)

    lives = [0, 0]
    first: list[int | None] = [None, None]
    for _ in range(max(0, job.horizon_ticks)):
        if match.result is not None:
            break
        match.step()
        evs = state.events.events
        leaked = False
        for e in evs[n_events:]:
            if e.kind is EventKind.LIVES_LOST and e.player in (0, 1):
                lives[e.player] += int(e.data.get("amount", 0))
                if first[e.player] is None:
                    first[e.player] = e.tick
                leaked = True
        n_events = len(evs)
        if leaked and job.stop_on_first_leak:
            break
    res = state.result
    return WhatIfResult(tag=job.tag, end_tick=state.tick, lives_lost=(lives[0], lives[1]),
                        first_leak_tick=(first[0], first[1]), leaked_rbe=(lives[0], lives[1]),
                        result_winner=res.winner if res is not None else None, digest=state_digest(state),
                        extra={"ticks_run": state.tick - start_tick,
                               "result_reason": res.reason if res is not None else None})


def run_what_ifs(jobs: Sequence[Any], workers: int | None = None, *, root: str | None = None,
                 mode: str | None = None, ruleset: str | None = None, gd: "GameData | None" = None,
                 fingerprint: str | None = None, match_options: dict[str, Any] | None = None,
                 setup: str | None = None, mp_context: Any = None, state: Any = None,
                 runner: "Callable[..., Any] | str | None" = None, require_native: bool = False) -> list[Any]:
    jobs = list(jobs)
    if not jobs:
        return []
    if require_native:  # [C5] fail before any worker starts
        from bloonsim import fast

        fast.require_extension()
    fp = fingerprint if fingerprint is not None else (gd.fingerprint if gd is not None else None)
    rn = _resolve_runner(runner)
    if workers == 0:
        saved = dict(_WORKER)
        try:
            if gd is not None:
                _WORKER["gd"] = gd
                _WORKER["match_options"] = dict(match_options or {})
            else:
                _init_worker(root, mode, ruleset, None, fp, match_options, None)
            _WORKER["state"] = state
            _WORKER["runner"] = rn
            _WORKER["require_native"] = bool(require_native)
            return [_run_job(j) for j in jobs]
        finally:
            _WORKER.clear()
            _WORKER.update(saved)
    n = max(1, min(workers if workers is not None else (os.cpu_count() or 1), len(jobs)))
    ctx = mp_context
    if isinstance(ctx, str):
        import multiprocessing as mp

        ctx = mp.get_context(ctx)
    if ctx is not None and gd is not None and ctx.get_start_method() == "fork":
        # [hooks] the workers inherit everything (copy-on-write): nothing is pickled but the jobs and results
        if fp and gd.fingerprint != fp:
            raise RuntimeError("GameData fingerprint differs from the caller's")
        saved = dict(_WORKER)
        _WORKER.clear()
        _WORKER.update(gd=gd, match_options=dict(match_options or {}), state=state, runner=rn,
                       require_native=bool(require_native))
        try:
            with ProcessPoolExecutor(max_workers=n, mp_context=ctx, initializer=_init_inherited,
                                     initargs=(setup,)) as ex:
                return list(ex.map(_run_job, jobs))
        finally:
            _WORKER.clear()
            _WORKER.update(saved)
    gd_bytes = pickle.dumps(gd, pickle.HIGHEST_PROTOCOL) if gd is not None else None
    state_bytes = pickle.dumps(state, pickle.HIGHEST_PROTOCOL) if state is not None else None
    with ProcessPoolExecutor(max_workers=n, mp_context=ctx, initializer=_init_worker,
                             initargs=(root, mode, ruleset, gd_bytes, fp, match_options, setup, state_bytes,
                                       runner, bool(require_native))) as ex:
        return list(ex.map(_run_job, jobs))
