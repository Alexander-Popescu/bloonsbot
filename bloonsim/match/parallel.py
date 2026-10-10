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
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.match.actions import StampedAction

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData


@dataclass(frozen=True, slots=True)
class WhatIfJob:
    state_bytes: bytes  # snapshot.to_bytes(state)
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


# process-level worker context (set by the initializer, or temporarily by the inline path)
_WORKER: dict[str, Any] = {}


def _init_worker(root: str | None, mode: str | None, ruleset: str | None, gd_bytes: bytes | None,
                 fingerprint: str | None, match_options: dict[str, Any] | None, setup: str | None) -> None:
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
    if setup:
        from bloonsim.engine.phases import resolve

        resolve(setup)()


def run_what_if(job: WhatIfJob) -> WhatIfResult:
    """Run one job in this process (uses the process-cached GameData)."""
    from bloonsim.match.events import EventKind
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import from_bytes, state_digest

    if "gd" not in _WORKER:
        raise RuntimeError("no GameData in this process: use run_what_ifs (or _init_worker) first")
    gd: GameData = _WORKER["gd"]
    state = from_bytes(job.state_bytes)
    match = Match.from_state(state, gd, **_WORKER.get("match_options", {}))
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


def run_what_ifs(jobs: Sequence[WhatIfJob], workers: int | None = None, *, root: str | None = None,
                 mode: str | None = None, ruleset: str | None = None, gd: "GameData | None" = None,
                 fingerprint: str | None = None, match_options: dict[str, Any] | None = None,
                 setup: str | None = None) -> list[WhatIfResult]:
    jobs = list(jobs)
    if not jobs:
        return []
    fp = fingerprint if fingerprint is not None else (gd.fingerprint if gd is not None else None)
    if workers == 0:
        saved = dict(_WORKER)
        try:
            if gd is not None:
                _WORKER["gd"] = gd
                _WORKER["match_options"] = dict(match_options or {})
            else:
                _init_worker(root, mode, ruleset, None, fp, match_options, None)
            return [run_what_if(j) for j in jobs]
        finally:
            _WORKER.clear()
            _WORKER.update(saved)
    n = workers if workers is not None else (os.cpu_count() or 1)
    gd_bytes = pickle.dumps(gd, pickle.HIGHEST_PROTOCOL) if gd is not None else None
    with ProcessPoolExecutor(max_workers=max(1, n), initializer=_init_worker,
                             initargs=(root, mode, ruleset, gd_bytes, fp, match_options, setup)) as ex:
        return list(ex.map(run_what_if, jobs))
