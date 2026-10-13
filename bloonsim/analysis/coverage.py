"""Does a board hold a rush? (docs/strategy/04, the coverage invariant), on the exact forked engine.

:func:`holds` forks the whole match (``analysis._core``: attacker kept alive, attacker given cash, sends bought
as real ``SendBloons`` through the 5-slot queue and the network delay), drives it tick by tick and stops as soon
as the answer is known:

* not held: the defender lost more than ``tolerance`` lives (``stop="first_leak"``) or died;
* held: every send was bought and spawned and no sent bloon (or child) is left on the defender's field;
* otherwise the horizon ends the run (``decided=False``): the rush start, plus the time the queue needs to spawn
  every send back to back, plus ``sim_s`` seconds for the last bloons to cross the map.

Natural-round bloons are part of the fork, so a natural leak during the run counts too (the defender would lose
those lives anyway); ``baseline=True`` also runs the fork without the rush and reports the difference.

:func:`coverage_table` evaluates many rushes (by default the opponent's dominant affordable rushes within a
horizon, ``analysis.sends.affordable_rushes``) on a fork pool, memoised by state digest, sorted worst first.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterator, Sequence

from bloonsim.analysis._core import (BatchStats, ForkJob, ForkResult, as_state, get_gd, run_jobs, secs_to_ticks,
                                     ticks_to_secs)
from bloonsim.analysis.sends import Rush, RushOption, affordable_rushes

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.state import MatchState


@dataclass(slots=True)
class HoldReport:
    """Result of :func:`holds`. Unpacks as ``held, lives_lost, first_leak_tick``."""

    held: bool
    lives_lost: int
    first_leak_tick: int | None  # absolute tick
    dead: bool
    decided: bool
    reason: str
    side: int
    rush: Rush
    ticks_run: int
    wall_s: float
    sends_bought: int
    sends_rejected: int
    rejected_reasons: tuple[str, ...] = ()
    baseline_lives_lost: int | None = None
    fork: ForkResult | None = field(default=None, repr=False)

    def __iter__(self) -> Iterator[Any]:
        yield self.held
        yield self.lives_lost
        yield self.first_leak_tick

    @property
    def rush_lives_lost(self) -> int | None:
        """Lives lost beyond the no-rush baseline (needs ``baseline=True``)."""
        if self.baseline_lives_lost is None:
            return None
        return max(0, self.lives_lost - self.baseline_lives_lost)

    @property
    def first_leak_s(self) -> float | None:
        if self.first_leak_tick is None or self.fork is None:
            return None
        return ticks_to_secs(self.first_leak_tick - self.fork.start_tick)


def _as_rush(rush: Rush | RushOption) -> Rush:
    return rush.rush if isinstance(rush, RushOption) else rush


def rush_span_ticks(rush: Rush, gd: "GameData") -> int:
    """Ticks from the rush start until its last send has spawned, if the queue drains back to back (an
    estimate: the receiver's current queue and greedy not-before times can only make it later)."""
    from bloonsim.analysis.sends import wave_ticks

    span = sum(wave_ticks(int(gd.send(s.bloonset).quantity), float(gd.send(s.bloonset).interval)) + 1
               for s in rush.sends)
    if rush.not_before_s:
        span = max(span, secs_to_ticks(max(rush.not_before_s) - rush.start_s) + span // max(1, len(rush.sends)))
    return span


def rush_job(rush: Rush | RushOption, defender: int, gd: "GameData", *, sim_s: float = 30.0,
             stop: str = "first_leak", tolerance: int = 0, react: bool = True,
             defender_actions: Sequence[tuple[float, "Action"]] = (),
             timed_ticks: Sequence[tuple[int, int, "Action"]] = (), keep_defender_alive: bool = False,
             tag: str = "") -> ForkJob:
    """The fork job for ``rush`` sent at ``defender``. The horizon is the rush start + its spawn span
    (:func:`rush_span_ticks`) + ``sim_s`` seconds for the last bloons to cross the map. ``defender_actions``:
    ``(seconds after the fork point, action)`` of the defender (reactions, a purchase); ``timed_ticks``: raw
    ``(tick offset, player, action)``."""
    r = _as_rush(rush)
    start = secs_to_ticks(r.start_s)
    timed = tuple((secs_to_ticks(s), defender, a) for s, a in defender_actions) + tuple(timed_ticks)
    return ForkJob(defender=defender, sends=r.sends, start_tick_offset=start,
                   not_before=tuple(secs_to_ticks(x) for x in r.not_before_s),
                   boost_offset=start if r.boost else None, timed=timed, react_tower_boost=react,
                   horizon_ticks=start + rush_span_ticks(r, gd) + secs_to_ticks(sim_s), stop=stop,
                   tolerance=int(tolerance), keep_defender_alive=keep_defender_alive, tag=tag or r.key)


def _report(job: ForkJob, rush: Rush, r: ForkResult, tolerance: int, baseline: ForkResult | None = None
            ) -> HoldReport:
    d = job.defender
    lost = r.lives_lost[d]
    return HoldReport(held=(lost <= tolerance and not r.dead[d]), lives_lost=lost, first_leak_tick=r.first_leak_tick[d],
                      dead=r.dead[d], decided=r.decided, reason=r.reason, side=d, rush=rush, ticks_run=r.ticks_run,
                      wall_s=r.wall_s, sends_bought=r.sends_bought, sends_rejected=r.sends_rejected,
                      rejected_reasons=r.rejected_reasons,
                      baseline_lives_lost=baseline.lives_lost[d] if baseline is not None else None, fork=r)


def holds(state: "MatchState", side: int, rush: Rush | RushOption, gd: "GameData | None" = None, *,
          sim_s: float = 30.0, tolerance: int = 0, stop: str = "first_leak", react: bool = True,
          defender_actions: Sequence[tuple[float, "Action"]] = (), baseline: bool = False, cache: bool = True,
          stats: BatchStats | None = None) -> HoldReport:
    """Does ``side``'s board hold ``rush`` sent by the other player? ``held, lives_lost, first_leak_tick =
    holds(...)``.

    ``react``: fire our Tower Boost when the first rush bloon spawns, if it is ready (the reaction of
    docs/strategy/04 §3 that needs no cash). ``stop="death"`` counts every life lost until the rush is cleared
    instead of stopping at the first leak."""
    ms = as_state(state)
    gd = get_gd(gd)
    r = _as_rush(rush)
    job = rush_job(r, side, gd, sim_s=sim_s, stop=stop, tolerance=tolerance, react=react,
                   defender_actions=defender_actions)
    res = run_jobs(ms, gd, [job], workers=0, cache=cache, stats=stats)[0]
    base = None
    if baseline:
        # the same number of ticks without the rush (and without our reaction)
        bjob = ForkJob(defender=side, horizon_ticks=res.ticks_run, stop="horizon", react_tower_boost=False,
                       timed=job.timed, tag="baseline")
        base = run_jobs(ms, gd, [bjob], workers=0, cache=cache, stats=stats)[0]
    return _report(job, r, res, tolerance, base)


@dataclass(slots=True)
class CoverageRow:
    option: RushOption | None
    rush: Rush
    report: HoldReport

    @property
    def key(self) -> str:
        return self.rush.key


@dataclass(slots=True)
class CoverageTable:
    side: int
    rows: list[CoverageRow]  # worst first
    stats: BatchStats
    latency_s: float  # wall time of the whole query (planning + forks)

    @property
    def all_held(self) -> bool:
        return all(r.report.held for r in self.rows)

    @property
    def worst(self) -> CoverageRow | None:
        return self.rows[0] if self.rows else None

    @property
    def failing(self) -> list[CoverageRow]:
        return [r for r in self.rows if not r.report.held]

    def summary(self) -> list[dict[str, Any]]:
        return [{"rush": r.key, "cost": r.option.cost if r.option else None, "held": r.report.held,
                 "lives_lost": r.report.lives_lost, "first_leak_tick": r.report.first_leak_tick,
                 "reason": r.report.reason, "decided": r.report.decided, "ticks": r.report.ticks_run}
                for r in self.rows]


def _worst_key(row: CoverageRow) -> tuple:
    rep = row.report
    leak = rep.first_leak_tick if rep.first_leak_tick is not None else 1 << 60
    return (rep.held, not rep.dead, -rep.lives_lost, leak, row.option.cost if row.option else 0.0, row.key)


def coverage_table(state: "MatchState", side: int, rushes: Sequence[Rush | RushOption] | None = None,
                   gd: "GameData | None" = None, *, horizon_s: float = 30.0, sim_s: float = 30.0,
                   opponent_cash: float | None = None, opponent_income: float | None = None,
                   timing: str = "burst", tolerance: int = 0, stop: str = "first_leak", react: bool = True,
                   workers: int | None = None, cache: bool = True, max_sends: int = 60,
                   boosted_top: int = 3) -> CoverageTable:
    """Hold check of every rush in ``rushes`` (default: the opponent's dominant affordable rushes within
    ``horizon_s``, from its cash/income or the given upper bounds), worst first."""
    t0 = time.perf_counter()
    ms = as_state(state)
    gd = get_gd(gd)
    if rushes is None:
        rushes = affordable_rushes(ms, 1 - side, horizon_s, gd, cash=opponent_cash, income=opponent_income,
                                   timing=timing, max_sends=max_sends, boosted_top=boosted_top)
    items = list(rushes)
    jobs = [rush_job(x, side, gd, sim_s=sim_s, stop=stop, tolerance=tolerance, react=react) for x in items]
    st = BatchStats()
    res = run_jobs(ms, gd, jobs, workers=workers, cache=cache, stats=st)
    rows = [CoverageRow(option=x if isinstance(x, RushOption) else None, rush=_as_rush(x),
                        report=_report(j, _as_rush(x), r, tolerance)) for x, j, r in zip(items, jobs, res)]
    rows.sort(key=_worst_key)
    return CoverageTable(side=side, rows=rows, stats=st, latency_s=time.perf_counter() - t0)
