"""The league's bots and their budget tiers (``docs/league/DESIGN.md`` §4).

**Tiers** (:data:`TIERS`): per tier the table player's forks per decision (``forks``), its lab pool (``workers``) and
the search player's forks per decision (``search_forks``). The numbers are estimates until the throughput run.

**Counted forks** (:func:`step_forks`). The headless table player steps its labs for ``lab_budget_s`` seconds
(``LabRunner.step``), so a game does not replay. :class:`LeagueTablesPlayer` replaces the runner's ``step`` with
:func:`step_forks`: the queued re-bases applied, then one lab job dispatched at a time and waited for, until the queue
is empty or ``max_forks`` forks have run since the call. Jobs leave the queue by (priority, sequence), priorities are
computed from ticks and a fork's record is a pure function of base and job (``fork/pool.py``), so the rows present at
each decision depend only on the count: the game replays exactly from its seed. Nothing under ``decision_core/`` or
``lab/`` is changed.

**Search player** (:class:`LeagueRootPlayer`): ``search.player.RootPlayer`` with ``Budget(forks=search_forks,
wall_s=1e9)`` (the wall deadline should never bind, design §4 item 3, unverified), counting the forks of its
decisions (``Decision.forks``) for the game row.

:func:`make_bot` builds either from a version's ``bot`` / ``params`` (``params["core"]``: ``RuleCoreV2`` fields over
``rules.LIVE_CORE``'s; ``params["runner_kw"]``: ``LabRunner`` arguments; an unknown field raises).
"""

from __future__ import annotations

import time
from typing import Any, Mapping, Sequence

from bloonsim.decision_core.player import MAX_HOLDBACK_TICKS, MAX_STALENESS_TICKS, TablesPlayer
from bloonsim.search.player import RootPlayer

#: per tier: table player forks per decision, lab pool workers, search player forks per decision ([estimate], §4)
TIERS: dict[str, dict[str, int]] = {
    "fast": {"forks": 40, "workers": 2, "search_forks": 24},
    "full": {"forks": 180, "workers": 4, "search_forks": 150},
}
#: the bot kinds a version may name
KINDS = ("tables", "search")
#: the table player's nominal lab budget (its ``step`` is replaced by the fork count; the value only has to be > 0
#: so the player steps its labs)
LAB_BUDGET_S = 1.0
#: the wait between two polls of a job in flight on the pool (s)
POLL_S = 0.002
#: :func:`step_forks` dispatches at most ``MAX_STEPS_PER_FORK * max_forks + MIN_STEPS`` jobs per call (jobs without
#: forks, closed-form rows, would otherwise never reach the fork count)
MAX_STEPS_PER_FORK = 4
MIN_STEPS = 64


def step_forks(runner: Any, max_forks: int, *, sleep_s: float = POLL_S) -> dict[str, Any]:
    """``LabRunner.step`` counted in forks instead of seconds (module docstring): ``apply_pending``, then repeat:
    stop when ``max_forks`` forks have run since the call; dispatch one job (``run_once(1)``); collect
    (``run_once(0)``, polling every ``sleep_s`` on a pool) until nothing is running; stop when nothing was left to
    dispatch. Returns ``{steps, forks, rows, idle, rebased, wall_s}`` (``wall_s`` information only)."""
    t0 = time.perf_counter()
    rebased = sorted(runner.apply_pending())
    sch = runner.scheduler
    pooled = bool(getattr(sch.executor, "workers", 0))
    f0 = int(sch.stats()["forks_run"])
    steps = rows = 0
    idle = False
    limit = max(0, int(max_forks))
    # a closed-form row (a job without forks) costs no fork: the step count bounds a queue of them
    max_steps = MAX_STEPS_PER_FORK * limit + MIN_STEPS
    while int(sch.stats()["forks_run"]) - f0 < limit and steps < max_steps:
        out = sch.run_once(1)
        steps += 1
        rows += int(out.get("written", 0))
        st = sch.stats()
        while st["running"] > 0:
            if pooled:
                time.sleep(float(sleep_s))
            rows += int(sch.run_once(0).get("written", 0))
            st = sch.stats()
        if int(out.get("dispatched", 0)) == 0:
            idle = st["queued"] == 0
            break
    forks = int(sch.stats()["forks_run"]) - f0
    wall = time.perf_counter() - t0
    runner.timings["step_s"] = round(wall, 4)
    return {"steps": steps, "forks": forks, "rows": rows, "idle": idle, "rebased": rebased, "wall_s": round(wall, 4)}


class LeagueTablesPlayer(TablesPlayer):
    """The table player with its lab budget counted in forks (:func:`step_forks`, ``fork_budget`` per decision);
    built headless (``background=False``, ``lab_budget_s`` :data:`LAB_BUDGET_S`)."""

    name = "tables"

    def __init__(self, gd: Any = None, *, fork_budget: int, **kw: Any) -> None:
        kw["background"] = False
        kw.setdefault("lab_budget_s", LAB_BUDGET_S)
        self.fork_budget = int(fork_budget)
        super().__init__(gd, **kw)

    def _new_runner(self) -> None:
        super()._new_runner()
        runner = self.runner
        if runner is not None:
            runner.step = lambda budget_s=0.0, *_a, _r=runner, **_k: step_forks(_r, self.fork_budget)


class LeagueRootPlayer(RootPlayer):
    """``RootPlayer`` that counts the forks of its decisions (``Decision.forks``) as ``report()["forks_run"]``."""

    name = "search"

    def reset(self, info: Any) -> None:
        super().reset(info)
        self.forks_run = 0

    def _log(self, d: Any) -> None:
        self.forks_run = int(getattr(self, "forks_run", 0)) + int(getattr(d, "forks", 0) or 0)
        super()._log(d)

    def report(self) -> dict[str, Any]:
        return {**super().report(), "forks_run": int(getattr(self, "forks_run", 0)), "held_back": 0}


def _tuples(v: Any) -> Any:
    """JSON lists back to tuples (``RuleCoreV2`` fields such as ``reserve_by_round`` are tuples of tuples)."""
    if isinstance(v, list):
        return tuple(_tuples(x) for x in v)
    return v


def make_core(seed: int, core_params: Mapping[str, Any] | None = None) -> Any:
    """``rules.LIVE_CORE`` with the table player's defaults, the player's seed and ``core_params`` over them (an
    unknown field raises ``TypeError``)."""
    from bloonsim.decision_core.rules import LIVE_CORE

    kw: dict[str, Any] = {"max_staleness_ticks": MAX_STALENESS_TICKS, "max_holdback_ticks": MAX_HOLDBACK_TICKS,
                          "seed": int(seed)}
    kw.update({str(k): _tuples(v) for k, v in dict(core_params or {}).items()})
    return LIVE_CORE(**kw)


def make_bot(kind: str, gd: Any, towers: Sequence[str], tier: str, seed: int, params: Mapping[str, Any] | None,
             sink: Any) -> Any:
    """The league bot: ``kind`` ``"tables"`` (:class:`LeagueTablesPlayer`, ``TIERS[tier]["forks"]`` per decision on
    a pool of ``TIERS[tier]["workers"]``) or ``"search"`` (:class:`LeagueRootPlayer`, ``Budget(forks=search_forks,
    wall_s=1e9)``). ``params``: the version's (``core``, ``runner_kw``; the search bot reads neither); ``sink``: the
    decision log sink (``row.ForecastSink``)."""
    if tier not in TIERS:
        raise ValueError(f"unknown tier {tier!r} (one of {sorted(TIERS)})")
    t = TIERS[tier]
    p = dict(params or {})
    unknown = set(p) - {"core", "runner_kw"}
    if unknown:
        raise ValueError(f"unknown version params {sorted(unknown)} (expected core, runner_kw)")
    if kind == "tables":
        core = make_core(seed, p.get("core"))
        runner_kw = {str(k): v for k, v in dict(p.get("runner_kw") or {}).items()}
        return LeagueTablesPlayer(gd, fork_budget=int(t["forks"]), workers=int(t["workers"]), log_sink=sink,
                                  seed=int(seed), towers=tuple(towers), core=core, runner_kw=runner_kw)
    if kind == "search":
        from bloonsim.search.evaluate import Budget

        return LeagueRootPlayer(gd, workers=int(t["workers"]), log_sink=sink, seed=int(seed), towers=tuple(towers),
                                budget=Budget(forks=int(t["search_forks"]), wall_s=1e9))
    raise ValueError(f"unknown bot kind {kind!r} (one of {KINDS})")


def close_bot(player: Any) -> None:
    """Stop a bot's labs / close its log (best effort; the shared fork pool of the search bot stays for the process)."""
    close = getattr(player, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001 - best effort
            pass
        return
    log = getattr(player, "log", None)
    if log is not None:
        try:
            log.close()
        except Exception:  # noqa: BLE001
            pass


__all__ = ["KINDS", "LeagueRootPlayer", "LeagueTablesPlayer", "TIERS", "close_bot", "make_bot", "make_core",
           "step_forks"]
