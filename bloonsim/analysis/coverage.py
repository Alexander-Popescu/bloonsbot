"""Does a board hold a rush? (the coverage invariant, doc removed 2026-11-06), on the exact forked engine.

:func:`holds` forks the whole match (``analysis._core``: attacker kept alive, attacker given cash, sends bought
as real ``SendBloons`` through the 5-slot queue and the network delay), drives it tick by tick and stops as soon
as the answer is known:

* not held: the defender lost more than ``tolerance`` lives (``stop="first_leak"``) or died;
* held: every send was bought and spawned and no sent bloon (or child) is left on the defender's field;
* otherwise the horizon ends the run (``decided=False``): the rush start, plus the time the queue needs to spawn
  every send back to back, plus the time the slowest bloon of the rush (children included) needs to cross the
  defender's sent route with a margin, at least ``sim_s`` seconds (:func:`rush_tail_s`). ``resolved`` says whether
  the answer is known at the end (decided, or every rush bloon gone); an unresolved run is not evidence of a hold.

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
    #: the fork ended with the answer known (stop condition, a death, or every rush bloon gone); ``held`` of an
    #: unresolved run only says nothing leaked *yet*
    resolved: bool = True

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


#: Margin of the crossing time in the rush horizon: ``cross x (1 + frac) + abs`` seconds. Covers what the
#: free-path crossing time leaves out (slows, the 8-tick "cleared" check cadence); a rush still on the field at the
#: horizon is reported unresolved (``ForkResult.resolved``), never held.
CROSS_MARGIN_FRAC = 0.10
CROSS_MARGIN_S = 2.0


def bloon_tree(gd: "GameData", bloon: str) -> tuple[str, ...]:
    """``bloon`` and every descendant (``ChildBloons`` recursively), each once, in rank order."""
    seen: set[str] = set()
    todo = [bloon]
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo.extend(gd.bloons[n].children)
    return tuple(sorted(seen, key=gd.bloon_order.index))


def boost_speed(gd: "GameData") -> tuple[float, float] | None:
    """(SpeedMultiplier, Duration s) of Bloon Boost's ``ApplyBloonSpawnModifier`` task (1.2, 12 in 6.24)."""
    from bloonsim.analysis._core import BLOON_BOOST
    from bloonsim.match.powers import power_weapon

    pd = gd.powers.get(BLOON_BOOST)
    w = power_weapon(gd, pd) if pd is not None else None
    for t in (w.tasks if w is not None else ()):
        if t.type == "ApplyBloonSpawnModifier":
            return float(t.params.get("SpeedMultiplier", 1.0)), float(t.params.get("Duration", 0.0))
    return None


def cross_s(gd: "GameData", bloon: str, route_len: float, round_index: int = 1, boosted: bool = False) -> float:
    """Seconds a ``bloon`` needs to travel ``route_len`` px at its engine speed (``engine.bloons.bloon_speed`` x the
    late ramp, no statuses). ``boosted``: under Bloon Boost for its duration from the spawn, base speed after."""
    from bloonsim.engine.bloons import bloon_speed, late_speed_factor

    v = float(bloon_speed(gd, bloon, round_index)) * float(late_speed_factor(round_index))
    if v <= 0.0:
        return float("inf")
    bs = boost_speed(gd) if boosted else None
    if bs is not None and bs[0] > 0.0:
        vb = v * bs[0]
        if route_len <= vb * bs[1]:
            return route_len / vb
        return bs[1] + (route_len - vb * bs[1]) / v
    return route_len / v


def rush_cross_s(rush: Rush | RushOption, gd: "GameData", route_len: float, round_index: int = 1) -> float:
    """Crossing time of the slowest bloon type among the rush's bloons and all their descendants (a child can be
    spawned near the start of the route, so each type is given the whole route)."""
    r = _as_rush(rush)
    types = {t for so in {s.bloonset for s in r.sends} for t in bloon_tree(gd, gd.send(so).bloon)}
    return max((cross_s(gd, t, route_len, round_index, r.boost) for t in types), default=0.0)


_LONGEST: dict[int, float] = {}


def sent_route_length(gd: "GameData", state: "MatchState | None" = None, side: int = 0) -> float:
    """Length of the sent-bloon route (``BloonSendPath``) on ``side``'s field of ``state``, as the engine builds
    it (``engine.paths.side_routes``). Without a state: the longest sent route of any listed map (conservative)."""
    from bloonsim.engine.paths import side_routes

    if state is not None:
        sd = state.sides[side]
        msd = gd.map(sd.map_name).sides[sd.map_side]
        routes = side_routes(gd, sd.map_name, sd.map_side, state.config.unknowns.link_flag_underground_bit,
                             underground_span=state.config.unknowns.underground_span)
        return float(routes[msd.bloon_send_path].length)
    hit = _LONGEST.get(id(gd))
    if hit is None:
        from bloonsim.unknowns import UnknownsConfig

        unk = UnknownsConfig()
        best = 0.0
        for name, _display, _listed in gd.map_list:
            try:
                m = gd.map(name)
            except Exception:  # noqa: BLE001 - a listed map without level data
                continue
            for sname, msd in m.sides.items():
                routes = side_routes(gd, name, sname, unk.link_flag_underground_bit,
                                     underground_span=unk.underground_span)
                best = max(best, float(routes[msd.bloon_send_path].length))
        hit = _LONGEST[id(gd)] = best
    return hit


def rush_tail_s(rush: Rush | RushOption, gd: "GameData", *, sim_s: float, state: "MatchState | None" = None,
                defender: int = 0) -> float:
    """Seconds simulated after the rush's last send spawned: ``max(sim_s, slowest crossing x (1 + frac) + abs)``
    (:func:`rush_cross_s` on the defender's sent route, at the defender field's round; round 1 without a state,
    the slowest speeds)."""
    route_len = sent_route_length(gd, state, defender)
    rnd = int(state.sides[defender].round.round) if state is not None else 1
    cross = rush_cross_s(rush, gd, route_len, rnd)
    return max(float(sim_s), cross * (1.0 + CROSS_MARGIN_FRAC) + CROSS_MARGIN_S)


def rush_job(rush: Rush | RushOption, defender: int, gd: "GameData", *, sim_s: float = 30.0,
             stop: str = "first_leak", tolerance: int = 0, react: bool = True,
             defender_actions: Sequence[tuple[float, "Action"]] = (),
             timed_ticks: Sequence[tuple[int, int, "Action"]] = (), keep_defender_alive: bool = False,
             tag: str = "", state: "MatchState | None" = None, auto_horizon: bool = True) -> ForkJob:
    """The fork job for ``rush`` sent at ``defender``. The horizon is the rush start + its spawn span
    (:func:`rush_span_ticks`) + :func:`rush_tail_s`: at least ``sim_s`` seconds, and long enough for the slowest bloon
    of the rush (children included) to cross the defender's sent route (``state`` gives the map and round; without
    it the longest sent route of any map). ``auto_horizon=False``: exactly ``sim_s`` (the pre-fix rule).
    ``defender_actions``: ``(seconds after the fork point, action)`` of the defender (reactions, a purchase);
    ``timed_ticks``: raw ``(tick offset, player, action)``."""
    r = _as_rush(rush)
    start = secs_to_ticks(r.start_s)
    timed = tuple((secs_to_ticks(s), defender, a) for s, a in defender_actions) + tuple(timed_ticks)
    tail = rush_tail_s(r, gd, sim_s=sim_s, state=state, defender=defender) if auto_horizon and r.sends else sim_s
    return ForkJob(defender=defender, sends=r.sends, start_tick_offset=start,
                   not_before=tuple(secs_to_ticks(x) for x in r.not_before_s),
                   boost_offset=start if r.boost else None, timed=timed, react_tower_boost=react,
                   horizon_ticks=start + rush_span_ticks(r, gd) + secs_to_ticks(tail), stop=stop,
                   tolerance=int(tolerance), keep_defender_alive=keep_defender_alive, tag=tag or r.key)


def _report(job: ForkJob, rush: Rush, r: ForkResult, tolerance: int, baseline: ForkResult | None = None
            ) -> HoldReport:
    d = job.defender
    lost = r.lives_lost[d]
    return HoldReport(held=(lost <= tolerance and not r.dead[d]), lives_lost=lost, first_leak_tick=r.first_leak_tick[d],
                      dead=r.dead[d], decided=r.decided, reason=r.reason, side=d, rush=rush, ticks_run=r.ticks_run,
                      wall_s=r.wall_s, sends_bought=r.sends_bought, sends_rejected=r.sends_rejected,
                      rejected_reasons=r.rejected_reasons,
                      baseline_lives_lost=baseline.lives_lost[d] if baseline is not None else None, fork=r,
                      resolved=r.resolved)


def holds(state: "MatchState", side: int, rush: Rush | RushOption, gd: "GameData | None" = None, *,
          sim_s: float = 30.0, tolerance: int = 0, stop: str = "first_leak", react: bool = True,
          defender_actions: Sequence[tuple[float, "Action"]] = (), baseline: bool = False, cache: bool = True,
          stats: BatchStats | None = None) -> HoldReport:
    """Does ``side``'s board hold ``rush`` sent by the other player? ``held, lives_lost, first_leak_tick =
    holds(...)``.

    ``react``: fire our Tower Boost when the first rush bloon spawns, if it is ready (the reaction of
    coverage invariant §3 (doc removed 2026-11-06) that needs no cash). ``stop="death"`` counts every life lost until the rush is cleared
    instead of stopping at the first leak."""
    ms = as_state(state)
    gd = get_gd(gd)
    r = _as_rush(rush)
    job = rush_job(r, side, gd, sim_s=sim_s, stop=stop, tolerance=tolerance, react=react,
                   defender_actions=defender_actions, state=ms)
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
                 "reason": r.report.reason, "decided": r.report.decided, "resolved": r.report.resolved,
                 "ticks": r.report.ticks_run}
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
    jobs = [rush_job(x, side, gd, sim_s=sim_s, stop=stop, tolerance=tolerance, react=react, state=ms) for x in items]
    st = BatchStats()
    res = run_jobs(ms, gd, jobs, workers=workers, cache=cache, stats=st)
    rows = [CoverageRow(option=x if isinstance(x, RushOption) else None, rush=_as_rush(x),
                        report=_report(j, _as_rush(x), r, tolerance)) for x, j, r in zip(items, jobs, res)]
    rows.sort(key=_worst_key)
    return CoverageTable(side=side, rows=rows, stats=st, latency_s=time.perf_counter() - t0)
