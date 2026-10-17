"""The searches behind SearchPlayer's decisions, as pure functions of a belief state.

All three use fork rollouts of the whole match (``analysis._core.run_fork`` through :mod:`executor`), the analysis
layer's rush catalogue and dispatch planner (``analysis.sends.affordable_rushes``: the largest homogeneous rush of
every dominant send variant purchasable within a horizon, exactly timed against the 5-slot queue and the income
ticks) and its job builder (``analysis.coverage.rush_job``).

Fork horizons come from the rush (``analysis.coverage.rush_tail_s``): spawn span + the slowest bloon's (children
included) crossing time of the defender's sent route with a margin, at least ``threat_sim_s``/``kill_sim_s``. A fork
that still ends with rush bloons alive is *unresolved* (``ForkResult.resolved`` False): a failing threat (never a
hold; ``ThreatReport.unresolved``), a non-lethal kill (``KillReport.unresolved``).

* :func:`threat_check`: the opponent's affordable rushes (from the opponent model's cash/income bounds) against our
  board, our Tower Boost reacting; a rush *breaks* us if it costs more than the tolerance in lives, kills us, or
  is unresolved.
* :func:`fix_search`: candidate defence purchases (given by the player: next steps of its plan, single upgrades,
  new towers) against the worst breaking rushes; the cheapest candidate that holds them all, else the one that
  loses the fewest lives.
* :func:`kill_check`: our affordable rushes against the opponent's board, their Tower Boost reacting, with their
  lives scaled by ``1 + kill_lives_margin`` (they will also react with purchases we cannot see); the cheapest
  lethal one, refined downwards in one batch.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.analysis._core import ForkResult
from bloonsim.analysis.coverage import rush_job
from bloonsim.analysis.sends import RushOption, affordable_rushes, catalogue, find_variant, rush_option
from bloonsim.decision.executor import Rollout

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.decision.config import SearchConfig
    from bloonsim.match.actions import Action
    from bloonsim.match.state import MatchState


@dataclass(frozen=True, slots=True)
class DefenceCandidate:
    actions: tuple["Action", ...]
    cost: float
    label: str
    kind: str = "extra"  # "plan" (steps of the base build order) | "extra"
    steps: tuple[int, ...] = ()  # base build-order step indices (kind "plan")


@dataclass(slots=True)
class Evaluated:
    option: RushOption
    result: ForkResult

    def lost(self, side: int) -> int:
        return self.result.lives_lost[side]

    @property
    def unresolved(self) -> bool:
        """The fork hit its horizon with rush bloons still alive (or unsent) and no verdict: not evidence of a
        hold (threats count it as failing) nor of a kill."""
        return not self.result.resolved


@dataclass(slots=True)
class ThreatReport:
    tick: int
    safe: bool
    tolerance: int
    evaluated: list[Evaluated]
    failing: list[Evaluated]  # worst first (real breaks before unresolved forks)
    opp_cash: float
    opp_income: float
    unresolved: int = 0  # forks among ``failing`` that fail only because the horizon cut them short


@dataclass(slots=True)
class FixReport:
    choice: DefenceCandidate | None
    held_all: bool
    lives_lost: int  # of the choice, summed over the tested threats
    baseline_lost: int
    table: list[tuple[str, float, bool, int]] = field(default_factory=list)  # (label, cost, held_all, lost)


@dataclass(slots=True)
class KillReport:
    tick: int
    lethal: bool
    option: RushOption | None
    evaluated: list[Evaluated]
    max_damage: int
    already: bool = False  # the opponent dies without any rush (no order needed)
    unresolved: int = 0  # evaluated forks cut short by the horizon with the opponent alive (counted as not lethal)


def _strip(cfg: "SearchConfig", side: int) -> tuple[int, ...]:
    return (side,) if getattr(cfg, "strip_other", False) else ()


def tolerance_for(lives: int, cfg: "SearchConfig") -> int:
    return max(0, min(int(cfg.threat_tolerance_max), int(lives * float(cfg.threat_tolerance_frac))))


#: score of an unresolved fork in ``fix_search`` (between any real leak and a death)
UNRESOLVED_PENALTY = 1000
DEATH_PENALTY = 10_000


def _breaks(r: ForkResult, side: int, tol: int) -> bool:
    """A threat breaks us if it kills us, costs more than ``tol`` lives, or is unresolved: a fork cut short by its
    horizon with rush bloons still alive is not evidence of a hold (conservative)."""
    return r.dead[side] or r.lives_lost[side] > tol or not r.resolved


def _loss(r: ForkResult, side: int) -> int:
    return (r.lives_lost[side] + (DEATH_PENALTY if r.dead[side] else 0)
            + (UNRESOLVED_PENALTY if not r.resolved and not r.dead[side] else 0))


def _worst_key(e: Evaluated, side: int) -> tuple:
    r = e.result
    leak = r.first_leak_tick[side] if r.first_leak_tick[side] is not None else 1 << 60
    # deaths, then real leaks beyond the tolerance, then unresolved forks; within each: most lives lost first
    return (not r.dead[side], not r.resolved, -r.lives_lost[side], leak, e.option.cost)


def threat_check(belief: "MatchState", gd: "GameData", me: int, cfg: "SearchConfig", ex: Any, *,
                 opp_cash: float, opp_income: float) -> ThreatReport:
    opp = 1 - me
    tol = tolerance_for(belief.players[me].lives, cfg)
    opts = affordable_rushes(belief, opp, cfg.threat_horizon_s, gd, cash=opp_cash, income=opp_income,
                             timing="burst", max_variants=cfg.threat_variants, boosted_top=cfg.threat_boosted)
    rollouts = [Rollout(rush_job(o, me, gd, sim_s=cfg.threat_sim_s, stop="first_leak", tolerance=tol, react=True,
                                 state=belief),
                        strip=_strip(cfg, opp), tag=o.key) for o in opts]
    res = ex.run(belief, gd, rollouts) if rollouts else []
    ev = [Evaluated(o, r) for o, r in zip(opts, res)]
    failing = sorted((e for e in ev if _breaks(e.result, me, tol)), key=lambda e: _worst_key(e, me))
    return ThreatReport(tick=belief.tick, safe=not failing, tolerance=tol, evaluated=ev, failing=failing,
                        opp_cash=opp_cash, opp_income=opp_income,
                        unresolved=sum(1 for e in failing if e.unresolved))


def fix_search(belief: "MatchState", gd: "GameData", me: int, cfg: "SearchConfig", ex: Any,
               report: ThreatReport, candidates: Sequence[DefenceCandidate]) -> FixReport:
    threats = report.failing[: max(1, cfg.fix_threats)]
    # the same score as the candidates' (deaths and unresolved forks penalised), so "fewer lives lost" compares
    # like with like
    base_lost = sum(_loss(e.result, me) for e in threats)
    if not threats or not candidates:
        return FixReport(choice=None, held_all=False, lives_lost=base_lost, baseline_lost=base_lost)
    tol = report.tolerance
    rollouts = []
    for c in candidates:
        timed = tuple((0, me, a) for a in c.actions)
        for e in threats:
            job = rush_job(e.option, me, gd, sim_s=cfg.threat_sim_s, stop="first_leak", tolerance=tol, react=True,
                           timed_ticks=timed, tag=f"{c.label}|{e.option.key}", state=belief)
            rollouts.append(Rollout(job, cash=((me, c.cost),), strip=_strip(cfg, 1 - me), tag=c.label))
    res = ex.run(belief, gd, rollouts)
    k = len(threats)
    table = []
    best: tuple | None = None
    for i, c in enumerate(candidates):
        rs = res[i * k:(i + 1) * k]
        held = all(not _breaks(r, me, tol) for r in rs)  # the threat_check rule: unresolved = not held
        lost = sum(_loss(r, me) for r in rs)
        table.append((c.label, c.cost, held, lost))
        rank_cost = c.cost * (float(cfg.fix_plan_discount) if c.kind == "plan" else 1.0)
        key = (0 if held else 1, rank_cost if held else lost, rank_cost if not held else 0.0, i)
        if best is None or key < best[0]:
            best = (key, c, held, lost)
    assert best is not None
    _, choice, held, lost = best
    if not held and lost >= base_lost:
        return FixReport(choice=None, held_all=False, lives_lost=base_lost, baseline_lost=base_lost, table=table)
    return FixReport(choice=choice, held_all=held, lives_lost=lost, baseline_lost=base_lost, table=table)


def kill_check(belief: "MatchState", gd: "GameData", me: int, cfg: "SearchConfig", ex: Any, *,
               cash: float, income: float) -> KillReport:
    opp = 1 - me
    opts = affordable_rushes(belief, me, cfg.kill_horizon_s, gd, cash=cash, income=income, timing="burst",
                             max_variants=cfg.kill_variants, boosted_top=cfg.kill_boosted)
    scale = ((opp, 1.0 + float(cfg.kill_lives_margin)),)

    def evaluate(options: Sequence[RushOption], extra: Sequence[Rollout] = ()) -> tuple[list[Evaluated], list]:
        rollouts = [Rollout(rush_job(o, opp, gd, sim_s=cfg.kill_sim_s, stop="death", react=True, state=belief),
                            lives_scale=scale, strip=_strip(cfg, me), tag=o.key) for o in options] + list(extra)
        res = ex.run(belief, gd, rollouts) if rollouts else []
        return [Evaluated(o, r) for o, r in zip(options, res)], res[len(options):]

    def unres(ev: Sequence[Evaluated]) -> int:  # cut short with the opponent alive: not lethal, but counted
        return sum(1 for e in ev if e.unresolved and not e.result.dead[opp])

    if not opts:
        return KillReport(tick=belief.tick, lethal=False, option=None, evaluated=[], max_damage=0)
    # baseline in the same batch: the fork without a rush (the opponent may be dying already: nothing to spend)
    from bloonsim.analysis._core import ForkJob

    # "already dying" looks only kill_sim_s past the rushes' spawn (the pre-fix horizon): the blimp crossing time
    # would let natural rounds far ahead decide that no kill is needed
    horizon = max(rush_job(o, opp, gd, sim_s=cfg.kill_sim_s, auto_horizon=False).horizon_ticks for o in opts)
    base_job = Rollout(ForkJob(defender=opp, horizon_ticks=horizon, stop="horizon", react_tower_boost=False),
                       lives_scale=scale, strip=_strip(cfg, me), tag="baseline")
    ev, (base,) = evaluate(opts, (base_job,))
    if base.dead[opp]:
        return KillReport(tick=belief.tick, lethal=False, option=None, evaluated=ev, max_damage=0, already=True,
                          unresolved=unres(ev))
    lethal = [e for e in ev if e.result.dead[opp]]
    if not lethal and cfg.kill_save_horizon_s > cfg.kill_horizon_s:
        have = {o.key for o in opts}
        later = [o for o in affordable_rushes(belief, me, cfg.kill_save_horizon_s, gd, cash=cash, income=income,
                                              timing="burst", max_variants=cfg.kill_variants,
                                              boosted_top=cfg.kill_boosted) if o.key not in have]
        more, _ = evaluate(later)
        ev.extend(more)
        lethal = [e for e in more if e.result.dead[opp]]
        if lethal:  # the earliest lethal plan, then the cheapest
            best = min(lethal, key=lambda e: (e.option.rush.start_s, e.option.cost, e.option.key))
            return KillReport(tick=belief.tick, lethal=True, option=best.option, evaluated=ev,
                              max_damage=max((e.lost(opp) for e in ev), default=0), unresolved=unres(ev))
    max_damage = max((e.lost(opp) for e in ev), default=0)
    if not lethal:
        return KillReport(tick=belief.tick, lethal=False, option=None, evaluated=ev, max_damage=max_damage,
                          unresolved=unres(ev))
    best = min(lethal, key=lambda e: (e.option.cost, e.option.purchase_ticks[0] if e.option.purchase_ticks else 0,
                                      e.option.key))
    n = best.option.count
    if cfg.kill_refine > 0 and n > 1:
        counts = sorted({max(1, math.ceil(n * (i + 1) / (cfg.kill_refine + 1))) for i in range(cfg.kill_refine)}
                        - {n})
        vs = catalogue(belief, me, gd)
        try:
            v = find_variant(vs, best.option.variant)
        except KeyError:
            v = None
        if v is not None and counts:
            smaller = [o for c in counts
                       if (o := rush_option(belief, me, v, c, gd, horizon_s=cfg.kill_horizon_s, timing="burst",
                                            boost=best.option.rush.boost, cash=cash, income=income)) is not None]
            more, _ = evaluate(smaller)
            ev.extend(more)
            ok = [e for e in more if e.result.dead[opp]]
            if ok:
                best = min(ok, key=lambda e: (e.option.cost, e.option.key))
    return KillReport(tick=belief.tick, lethal=True, option=best.option, evaluated=ev, max_damage=max_damage,
                      unresolved=unres(ev))
