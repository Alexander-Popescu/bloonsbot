"""Planner: the eco/build line between threats, found by search against the opponent's best response.

The bot's loop (docs/decision/DESIGN.md "Planner"): kill now if an affordable rush kills the opponent (kill finder),
hold if the opponent can break the board now or at a checkpoint (vulnerability / checkpoint reserve), and otherwise
**play the optimal eco/build line**. This module finds that line offline, per map, and steers it in the match.

Evaluation of a line (:func:`evaluate_lines`): its worst case against the opponent's best response. Three
trajectories per (line, map), each a whole match on the C++ engine (strict: a Python tick raises ``NativeRequired``,
reported as :class:`PlanError`), the line as player ``side``:

* ``adversary``: line vs the reference opponent (``meta``, with its scheduled rushes). At every checkpoint round of
  the rush calendar (docs/strategy/02: 4, 8, 10, 12, 13, 15, 18, 20, 22) the opponent's best response is searched:
  its cash is the opponent cash model's value on our ``decision.belief.OpponentBelief`` (fed with our Observations;
  ``cash_source="model"``, ``cash_preset`` of ``decision/bounds.json``: "lenient" by default, "worst_case" = the
  belief's spending-power bound projected from ``bank_rounds`` rounds before with
  ``decision.checkpoints.opponent_bound_at``; ``cash_source="true"``: exact ``max_cash_at`` on the true state); the
  opponent's plans (``decision.vulnfinder.opponent_plans``: the rush lattice of ``decision.rushes``) are judged by
  ``decision.vulnfinder.find_vulnerabilities`` (strict native forks through the finder's fork executor, default
  in-process; the line's ``ReactionPolicy`` reacting, plus :func:`reaction_buys`). A checkpoint is **broken** when
  the finder's report is not safe (a plan kills the line, costs more than the round's leak tolerance of
  ``bounds.json`` -- generous early, 0 from round 22 -- or stays unresolved);
* ``mirror``: line vs itself;
* ``eco``: line vs the eco-greedy opponent (``lines.eco_greedy_line``: meta without rushes).

In the checkpoint forks the line also buys its next open steps with the cash it holds (:func:`reaction_buys`), so
cash kept in reserve counts. With ``respect_reserve`` the line is played by a ``SearchPlayer`` whose eco keeps the
checkpoint reserve R(t) of ``decision.checkpoints.reserve_schedule`` (:func:`line_player`).

Score (:class:`LineEval`, lexicographic): broken checkpoints (the hard constraint: 0 = feasible), how badly they
break (lives beyond the tolerance), then the eco advantage at rounds 13/22/30 (``cash + 20 x income`` of the line
minus the opponent's, mean over the adversary and eco trajectories), then the lives lost within the tolerance (more
eco beats a few lives: user decision 2026-10-19), then the win rate over the three trajectories (a lives lead at
the round limit counts as a win).

Search (:func:`search_line`): a (1+lambda) local search per map over the line's parameters, starting from the
``meta`` line (without its rushes): eco windows and reserves at the calendar rounds, the eco start round, round /
cash triggers and book slots of the first ``n_steps`` build steps. Every candidate is evaluated through the process
pool (results independent of the worker count); a mutant replaces the incumbent only when its key is strictly
better. The result per map is stored in ``decision/plans/<map>.json`` with its evaluation; :func:`gate` re-checks a
stored line (regression against the recorded evaluation; ``strict``: no checkpoint broken).

In the match (:class:`Planner`, ``SearchConfig.planner``): ``SearchPlayer`` plays the stored line of the map (else
the meta line) through ``lines.LineMixin`` as the prior of its spend decision (a fix the vulnerability finder needs is
the player's ``FixNeed``, not a line edit). Preset ``planner`` also turns ``checkpoint_reserve`` on (R(t) in the
match).
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Iterator, Sequence

from numpy.random import PCG64, Generator

from bloonsim.decision.lines import (BOT_BASE, EcoWindow, Line, LinePlayer, bot_line, eco_greedy_line, plan_path,
                                     save_line, stored_line)

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.decision.rushes import RushPlan
    from bloonsim.match.observation import Observation
    from bloonsim.match.state import MatchState

#: the rush calendar of docs/strategy/02 (HUD rounds): unlock rounds and the classic round-13 all-out
CHECKPOINTS = (4, 8, 10, 12, 13, 15, 18, 20, 22)
PROBES = (13, 22, 30)
KINDS = ("adversary", "mirror", "eco")
#: eco value = cash + this many income payouts (two minutes of income)
ECO_PAYOUTS = 20.0
#: eco window boundaries and reserves the search may use
WINDOW_ROUNDS = (0, 4, 8, 10, 12, 13, 15, 18, 20, 22)
RESERVES = (0.0, 50.0, 100.0, 200.0, 300.0, 500.0, 800.0)
MIN_CASH = (0.0, 150.0, 300.0, 500.0, 800.0)


class PlanError(RuntimeError):
    """A line evaluation failed (``kind``: "native" = a tick would have run on Python, "config", "error")."""

    def __init__(self, kind: str, message: str, detail: str = "") -> None:
        self.kind = kind
        self.message = message
        self.detail = detail
        super().__init__(f"planner {kind}: {message}" + (f"\n{detail}" if detail else ""))

    def __reduce__(self) -> tuple[Any, ...]:
        return (PlanError, (self.kind, self.message, self.detail))


# =====================================================================================================
# evaluation
# =====================================================================================================

@dataclass(frozen=True, slots=True)
class EvalConfig:
    """What one line evaluation runs. Work budgets in rounds, forks and variants (never wall time)."""

    checkpoints: tuple[int, ...] = CHECKPOINTS
    probes: tuple[int, ...] = PROBES
    kinds: tuple[str, ...] = KINDS
    max_round: int = 30
    seed: int = 1
    side: int = 0
    opponent: str = "meta"
    decision_period_ticks: int = 6
    #: cash_source "belief" / "true": the adversary banks from this many rounds before a checkpoint (0 = no bank
    #: window); "model" uses the preset's horizon_rounds instead
    bank_rounds: int = 2
    #: where the adversary's cash comes from: "model" (default) = the opponent cash model of ``cash_preset``
    #: (decision.bounds.OpponentCashModel on our OpponentBelief: "lenient" = a reasonable estimate with slack,
    #: "worst_case" = exactly "belief" with bank_rounds 2, "exact_now" = exactly "belief" with bank_rounds 0);
    #: "belief" = our OpponentBelief's spending-power upper bound projected to the checkpoint
    #: (decision.checkpoints.opponent_bound_at / analysis.eco.max_cash_bound); "true" = exact max_cash_at on the
    #: true state from the bank round (at least the real cash; diagnostic)
    cash_source: str = "model"
    cash_preset: str = "lenient"
    #: lives a rush may take at a checkpoint: "table" = decision/bounds.json leak_tolerance (per round, generous
    #: early; the live vulnerability finder reads the same table), "frac" = tolerance_frac x lives
    leak_tolerance: str = "table"
    #: the line's eco keeps the checkpoint reserve R(t) (decision.checkpoints.reserve_schedule, through a
    #: SearchPlayer with checkpoint_reserve; line_player); False = the plain line
    respect_reserve: bool = True
    threat_horizon_s: float = 6.0
    threat_sim_s: float = 15.0
    threat_variants: int = 8  # dominant send variants of the adversary's lattice
    #: the adversary's rush lattice (decision.vulnfinder.opponent_plans / decision.rushes): plans per checkpoint
    #: after the prior ordering, complementary pairs, spacings
    adversary_plans: int = 16
    adversary_pairs: int = 6
    adversary_spacings: str = "allout,spaced:2"
    #: the vulnerability finder's budget per checkpoint (forks; reaction pairs tried after the singles). 128 is the
    #: smallest budget that completes every checkpoint of the stored lines (64 leaves the_rift r10 exhausted, 192
    #: gives the same verdicts; DESIGN §9.5); a checkpoint uses 11-79 forks, an evaluation 220-390 (12-15 CPU-s for
    #: the adversary trajectory, plain line). An incomplete report is never held (B1).
    vuln_forks: int = 128
    vuln_pairs: int = 3
    #: a plan is held if we lose at most this fraction of our lives (SearchConfig.vuln_tolerance_frac)
    tolerance_frac: float = 0.10
    tolerance_max: int = 1000
    #: the line's next open steps offered as emergency buys (``reaction_buys``): at most this many (0 = none)
    react_steps: int = 4

    def with_(self, **kw: Any) -> "EvalConfig":
        return replace(self, **kw)


@dataclass(frozen=True, slots=True)
class CheckpointResult:
    round: int
    tick: int
    lives: int  # the line's lives at the checkpoint
    opp_cash: float  # the opponent's real cash
    cash_bound: float  # the adversary's banked cash bound
    held: bool
    worst: str  # key of the worst rush ("" = none affordable; "dead" = the line was already dead)
    worst_lost: int
    worst_dead: bool
    worst_unresolved: bool
    tolerance: int
    forks: int
    fork_ticks: int
    reacted: int = 0  # purchases of the defender's reaction in the forks
    #: the most lives any evaluated plan took under the armed set (natural leaks included; a plan held by a reaction
    #: without its own armed fork is not counted)
    max_lost: int = 0
    cash_preset: str = ""  # the cash model preset of the bound ("" = cash_source belief / true)
    #: the finder judged every enumerated plan (``VulnReport.complete``); an incomplete report is never held
    complete: bool = True
    evaluated: int = 0  # plans with a verdict (own fork or pruning inference)
    plans_total: int = 0  # plans enumerated
    exhausted: bool = False  # the finder's budget ran out somewhere (``VulnReport.exhausted``)

    def within_lost(self) -> int:
        """Lives the worst plan of a held checkpoint takes (within the tolerance; 0 when broken: that is counted in
        the violation)."""
        return max(0, self.max_lost) if self.held else 0


@dataclass(frozen=True, slots=True)
class Probe:
    round: int
    tick: int
    cash: tuple[float, float]  # (line, opponent)
    income: tuple[float, float]
    lives: tuple[int, int]

    def value(self, i: int) -> float:
        return 0.0 if self.lives[i] <= 0 else self.cash[i] + ECO_PAYOUTS * self.income[i]


@dataclass(frozen=True, slots=True)
class TrajResult:
    kind: str
    map_name: str
    side: int
    winner: int | None  # 0 = the line, 1 = the opponent (side-independent)
    reason: str | None
    end_round: int
    end_tick: int
    lives: tuple[int, int]  # (line, opponent)
    probes: tuple[Probe, ...]
    checkpoints: tuple[CheckpointResult, ...]
    forks: int
    fork_ticks: int
    wall_s: float

    @property
    def win(self) -> float:
        if self.winner is not None:
            return 1.0 if self.winner == 0 else 0.0
        return 1.0 if self.lives[0] > self.lives[1] else 0.5 if self.lives[0] == self.lives[1] else 0.0

    def eco_adv(self) -> float:
        if not self.probes:
            return 0.0
        return sum(p.value(0) - p.value(1) for p in self.probes) / len(self.probes)


@dataclass(frozen=True, slots=True)
class LineEval:
    map_name: str
    trajs: tuple[TrajResult, ...]

    @property
    def checkpoints(self) -> tuple[CheckpointResult, ...]:
        return tuple(c for t in self.trajs if t.kind == "adversary" for c in t.checkpoints)

    @staticmethod
    def _broken(c: CheckpointResult) -> bool:
        return not c.held

    @property
    def broken(self) -> int:
        return sum(1 for c in self.checkpoints if self._broken(c))

    @property
    def first_break(self) -> int | None:
        return min((c.round for c in self.checkpoints if self._broken(c)), default=None)

    @property
    def lives_within(self) -> int:
        """Lives lost within the tolerance, summed over the checkpoints that hold (ranks after the eco advantage)."""
        return sum(c.within_lost() for c in self.checkpoints if not self._broken(c))

    @property
    def feasible(self) -> bool:
        return self.broken == 0

    @property
    def eco_adv(self) -> float:
        xs = [t.eco_adv() for t in self.trajs if t.kind in ("adversary", "eco")]
        return sum(xs) / len(xs) if xs else 0.0

    @property
    def win_rate(self) -> float:
        return sum(t.win for t in self.trajs) / len(self.trajs) if self.trajs else 0.0

    @property
    def violation(self) -> int:
        """How badly the broken checkpoints break: lives lost beyond the tolerance (at least 1 each; a death counts
        the line's lives + 1). The search's gradient toward feasibility."""
        v = 0
        for c in self.checkpoints:
            if not c.held:
                v += c.lives + 1 if c.worst_dead else max(1, c.worst_lost - c.tolerance)
        return v

    def key(self) -> tuple:
        """Smaller is better: broken checkpoints (a death or a loss beyond the round's leak tolerance: the hard
        constraint), how badly they break, then the eco advantage, then the lives lost within the tolerance (more
        eco is preferable to a few lives early: user decision 2026-10-19), then the win rate."""
        return (self.broken, self.violation, -round(self.eco_adv, 1), self.lives_within, -round(self.win_rate, 3))

    def summary(self) -> dict[str, Any]:
        return {"map": self.map_name, "broken": self.broken, "violation": self.violation,
                "first_break": self.first_break, "lives_within": self.lives_within,
                "eco_adv": round(self.eco_adv, 1), "win_rate": round(self.win_rate, 3),
                "worst": [(c.round, c.worst, c.worst_lost, "BROKEN" if self._broken(c) else "held")
                          for c in self.checkpoints],
                "checkpoints": [{"round": c.round, "lives": c.lives, "max_lost": c.max_lost,
                                 "tolerance": c.tolerance, "cash": round(c.cash_bound), "opp_cash": round(c.opp_cash),
                                 "preset": c.cash_preset, "complete": c.complete,
                                 "judged": f"{c.evaluated}/{c.plans_total}", "exhausted": c.exhausted,
                                 "forks": c.forks} for c in self.checkpoints],
                "trajs": {t.kind: {"winner": t.winner, "end_round": t.end_round, "lives": list(t.lives),
                                   "eco_adv": round(t.eco_adv(), 1)} for t in self.trajs},
                "forks": sum(t.forks for t in self.trajs), "wall_s": round(sum(t.wall_s for t in self.trajs), 2)}


@contextmanager
def strict_native() -> Iterator[None]:
    """Forks and rollouts created inside raise ``NativeRequired`` instead of running a Python tick."""
    from bloonsim.fast import REQUIRE_NATIVE_ENV

    old = os.environ.get(REQUIRE_NATIVE_ENV)
    os.environ[REQUIRE_NATIVE_ENV] = "1"
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(REQUIRE_NATIVE_ENV, None)
        else:
            os.environ[REQUIRE_NATIVE_ENV] = old


def _tolerance(lives: int, ecfg: EvalConfig, rnd: int | None = None) -> int:
    """Lives a rush may take at checkpoint ``rnd``: the bounds.json table (``leak_tolerance`` "table") or
    ``tolerance_frac`` x lives."""
    if ecfg.leak_tolerance == "table" and rnd is not None:
        from bloonsim.decision.bounds import leak_tolerance

        return min(int(ecfg.tolerance_max), leak_tolerance(rnd, lives))
    return max(0, min(int(ecfg.tolerance_max), int(lives * float(ecfg.tolerance_frac))))


def reaction_buys(player: Any, state: "MatchState", gd: "GameData", me: int, max_steps: int = 4
                  ) -> tuple[Any, ...]:
    """The line's purchase reactions to a rush: prefixes of its next open build steps (economy towers skipped, in
    order) that the cash it holds pays for, as ``search.DefenceCandidate`` (PlaceTower / UpgradeTower actions, cost,
    label ``line:k``), offered to the vulnerability finder's reaction catalogue as emergency buys (at most
    ``max_steps`` steps; stops at the first step it cannot afford or place, and at an upgrade of a tower placed in the
    same prefix). This is what the line player's reactive defence does when a rush leaks (it buys its next steps
    early), and it is how cash kept in reserve counts in a checkpoint fork."""
    from bloonsim.decision.search import DefenceCandidate

    steps = _next_steps(player, state, gd, me, max_steps)
    out = []
    for k in range(1, len(steps) + 1):
        out.append(DefenceCandidate(actions=tuple(a for a, _ in steps[:k]), cost=sum(c for _, c in steps[:k]),
                                    label=f"line:{k}", kind="plan"))
    return tuple(out)


def _next_steps(player: Any, state: "MatchState", gd: "GameData", me: int, max_steps: int) -> list[tuple[Any, float]]:
    """(action, cost) of the line's next affordable open steps (see :func:`reaction_buys`)."""
    from bloonsim.match.actions import PlaceTower, UpgradeTower
    from bloonsim.match.observation import build_observation

    k = player.knowledge
    if k is None or max_steps <= 0:
        return []
    obs = build_observation(state, gd, me, state.config.visibility[me], state.tick)
    cash = float(state.players[me].cash) - sum(p.cost for p in player._pending)
    econ = set(player.cfg.defence.economy_towers)
    acts: list[Any] = []
    placed_here: set[str] = set()
    for i, s in enumerate(player.cfg.build):
        if len(acts) >= max_steps:
            break
        if player._step_skipped[i] or player._step_done[i] or player._step_is_done(i, obs):
            continue
        if s.kind == "place":
            if s.tower in econ:
                continue
            cost = k.place_cost(s.tower)
            spot = player._choose_spot(obs, s) if cost is not None and cost <= cash else None
            if spot is None:
                break
            acts.append((PlaceTower(s.tower, spot[0], spot[1]), float(cost)))
            placed_here.add(s.ref)
        elif s.kind == "upgrade":
            if player._ref_tower_type(s.ref) in econ:
                continue
            tv = player._tower_view(obs, s.ref)
            if s.ref in placed_here or tv is None:
                break
            cost = k.upgrade_cost(tv.type_name, s.path, tv.p1 if s.path == 0 else tv.p2)
            if cost is None or cost > cash:
                break
            acts.append((UpgradeTower(tv.id, s.path), float(cost)))
        else:
            continue
        cash -= cost
    return acts


def _belief_bound(belief: Any, gd: "GameData", rnd: int) -> float:
    """The opponent's spending-power upper bound at the latest start of round ``rnd`` from our belief
    (``decision.checkpoints.opponent_bound_at``: ``analysis.eco.max_cash_bound`` from the belief's cash and income
    upper bounds, eco at the best eco per dollar, visible farms and banks). ``rnd`` <= the belief's round: its cash
    upper bound now."""
    from bloonsim.decision.checkpoints import opponent_bound_at, round_start_ticks

    now_round = max(int(belief.round), 0)
    if rnd <= now_round:
        return float(belief.cash().hi)
    starts = round_start_ticks(gd, belief.last_tick, now_round, belief.sends.round_starts.get(now_round), rnd)
    cash, _ = opponent_bound_at(belief, starts[rnd][1], starts)
    return float(cash)


def _cash_model(ecfg: EvalConfig) -> Any:
    """The cash model of ``cash_source="model"`` (None otherwise)."""
    if ecfg.cash_source != "model":
        return None
    from bloonsim.decision.bounds import model_for

    return model_for(ecfg.cash_preset)


def _true_bound(bank_state: "MatchState", state: "MatchState", opp: int, gd: "GameData") -> float:
    """``cash_source="true"``: the cash the opponent could hold now had it banked since ``bank_state`` (exact
    ``analysis.eco.max_cash_at`` on the true state, farm/bank inflows not counted), at least its real cash."""
    from bloonsim.analysis.eco import max_cash_at
    from bloonsim.constants import DT

    real = float(state.players[opp].cash)
    if bank_state.tick >= state.tick:
        return real
    plan = max_cash_at(bank_state, opp, (state.tick - bank_state.tick) * DT, gd, inflows=None)
    return max(real, float(plan.cash_end))


def checkpoint_check(state: "MatchState", me: int, gd: "GameData", ecfg: EvalConfig, *, rnd: int,
                     bound: float | None = None, reaction: Sequence[Any] = (), policy: Any = None,
                     belief: Any = None) -> CheckpointResult:
    """The adversary's best response at a checkpoint, judged by the vulnerability finder
    (``decision.vulnfinder.find_vulnerabilities``): the opponent's rush lattice (``vulnfinder.opponent_plans``: the
    cash ``bound``, the belief's Bloon Boost window) forked against ``me``'s board on strict native forks, with the
    line's reaction policy (``policy``: ``decision.reactions.ReactionPolicy`` from the line's script; powers,
    sell-and-upgrade, targeting, abilities) and the line's own next steps offered as emergency buys (``reaction``:
    :func:`reaction_buys`). The checkpoint is held when the finder's report is safe: every evaluated plan held by the
    armed reaction set within ``tolerance_frac`` of our lives (plus the no-rush baseline's natural leaks).
    ``bound``: the adversary's cash (None = its real cash). The tolerance is the round's leak tolerance
    (``ecfg.leak_tolerance``); ``max_lost`` is what the worst plan took within it (ranked after the eco advantage)."""
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities, opponent_plans

    opp = 1 - me
    lives = int(state.players[me].lives)
    opp_cash = float(state.players[opp].cash)
    income = float(state.players[opp].income)
    bound = opp_cash if bound is None else float(bound)
    tol = _tolerance(lives, ecfg, rnd)
    model = _cash_model(ecfg)
    preset = model.name if model is not None else ""
    # plans at the real income: the fork's attacker earns its real income, so purchases happen as planned
    plans = opponent_plans(state, me, gd, cash=bound, income=income, belief=belief,
                           spacing_options=ecfg.adversary_spacings, max_plans=ecfg.adversary_plans,
                           max_variants=ecfg.threat_variants, max_pairs=ecfg.adversary_pairs,
                           horizon_s=ecfg.threat_horizon_s, boost=model.powers if model is not None else "earliest")
    if not plans:
        return CheckpointResult(rnd, state.tick, lives, opp_cash, bound, True, "", 0, False, False, tol, 0, 0,
                                len(reaction), 0, preset)
    if policy is None:
        policy = default_policy(gd, me, None)
    with strict_native():
        rep = find_vulnerabilities(state, me, plans, policy,
                                   VulnBudget(max_forks=ecfg.vuln_forks, max_ticks=None, max_pairs=ecfg.vuln_pairs),
                                   gd=gd, opp_cash=bound, tolerance=tol, sim_s=ecfg.threat_sim_s,
                                   period=ecfg.decision_period_ticks, candidates=tuple(reaction))
    errors = [v for v in rep.vulns if v.verdict == "error"]
    if errors:
        o = errors[0].outcome or errors[0].base
        raise PlanError("native", f"checkpoint fork r{rnd} {errors[0].plan.key}: {o.note if o else ''}")
    allow = int(rep.baseline_lost)
    # lives of each plan under the armed set (a plan held by a reaction without its own armed fork: unknown, skipped;
    # its no-reaction fork would overstate the loss)
    max_lost = max((int(o.lives_lost) for v in rep.vulns
                    if (o := (v.outcome or (v.base if (not v.held or v.held_by == "none") else None))) is not None),
                   default=0)
    worst = rep.failing[0] if rep.failing else (rep.vulns[0] if rep.vulns else None)
    # held = rep.safe: no judged plan fails and every plan was judged (B1: an exhausted report is not a hold)
    judged = dict(complete=rep.complete, evaluated=len(rep.vulns), plans_total=rep.plans_total,
                  exhausted=rep.exhausted)
    if worst is None:
        return CheckpointResult(rnd, state.tick, lives, opp_cash, bound, rep.safe,
                                "" if rep.complete else "[unjudged]", 0, False, not rep.complete, tol + allow,
                                rep.forks, rep.ticks, len(reaction), max_lost, preset, **judged)
    o = worst.outcome or worst.base
    lost = int(o.lives_lost) if o is not None else 0
    key = worst.plan.key + (f" [armed {rep.armed_key}]" if rep.armed else "")
    if not rep.failing and not rep.complete:
        key += f" [unjudged {len(rep.unjudged)}]"
    return CheckpointResult(rnd, state.tick, lives, opp_cash, bound, rep.safe, key, lost, worst.verdict == "dead",
                            worst.verdict == "unresolved" or (not rep.failing and not rep.complete), tol + allow,
                            rep.forks, rep.ticks,
                            len(reaction), max_lost, preset, **judged)


def default_policy(gd: "GameData", me: int, script_cfg: Any, *, delay_ticks: int = 15) -> Any:
    """The line's reaction policy (``decision.reactions``) with the SearchConfig defaults: the keep-last rules of
    the line's boost policies when ``script_cfg`` is given."""
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy

    rc = (ReactionConfig.from_script(script_cfg, delay_ticks=delay_ticks) if script_cfg is not None
          else ReactionConfig(delay_ticks=delay_ticks))
    return ReactionPolicy(gd, me, rc)

_CHECKED: list[Any] = []  # configs already accepted by fast.training_check in this process (equality, no hash())


def _training_check(cfg: Any, gd: "GameData") -> None:
    from bloonsim import fast

    key = replace(cfg, seed=0)
    if any(k == key for k in _CHECKED):
        return
    try:
        fast.training_check(cfg, gd)
    except fast.NativeRequired as e:
        raise PlanError("config", str(e)) from e
    _CHECKED.append(key)


class _MatchView:
    """What ``SearchPlayer.bind_match`` needs from a match (its ``state``), for a ``fast.Rollout`` driver."""

    def __init__(self, r: Any) -> None:
        self._r = r

    @property
    def state(self) -> Any:
        return self._r.state


def line_player(line: Line, ecfg: "EvalConfig", gd: "GameData") -> Any:
    """The player of the line under evaluation: with ``ecfg.respect_reserve`` a ``SearchPlayer`` with its threat /
    kill thinks off and ``checkpoint_reserve`` on (eco keeps R(t) of ``decision.checkpoints.reserve_schedule`` and a
    checkpoint the board does not hold makes its line steps a defence order), playing ``line``; else a plain
    :class:`LinePlayer`. Needs ``bind_match`` when it is a SearchPlayer."""
    if not ecfg.respect_reserve:
        return LinePlayer(line, gd=gd)
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import ScriptedBasePlayer

    cash_bound = ecfg.cash_preset if ecfg.cash_source == "model" else "worst_case"
    p = ScriptedBasePlayer(preset("off").with_(checkpoint_reserve=True, cash_bound=cash_bound),
                           gd=gd, name=f"line:{line.name}")
    p.set_line(line)
    p._init_state()
    return p


def _opponent(line: Line, kind: str, ecfg: EvalConfig, gd: "GameData", factory: Any = None) -> Any:
    """The opponent of a trajectory; ``factory`` (kind ``adversary`` only): ``factory()`` instead of the scripted
    ``ecfg.opponent`` (a decision or exploiter player, bound with ``bind_match`` like any player that has it; the
    caller supplies it: ``decision/`` never imports ``bloonsim.eval``)."""
    from bloonsim.players.scripted import ScriptedPlayer, load_strategy

    if kind == "adversary":
        if factory is not None:
            return factory()
        return ScriptedPlayer(load_strategy(ecfg.opponent), gd=gd)
    if kind == "mirror":
        return LinePlayer(line, gd=gd, name="line:mirror")
    if kind == "eco":
        return LinePlayer(eco_greedy_line(), gd=gd)
    raise ValueError(f"unknown trajectory kind {kind!r} (one of {KINDS})")


def play_trajectory(line: Line, map_name: str, kind: str, ecfg: EvalConfig, gd: "GameData", *,
                    record: list | None = None, opponent: Any = None) -> TrajResult:
    """One trajectory of the evaluation (see the module docstring) on the strict C++ engine. ``record``: append
    ``(tick, player, action)`` of every submitted action (the same stream ``match.pool`` records). ``opponent``:
    a ``Callable[[], Player]`` building the ``adversary`` kind's opponent (an exploiter, a decision player) in
    place of the scripted ``ecfg.opponent`` (None: today's trajectory, byte-equal)."""
    from bloonsim.fast import NativeRequired, Rollout
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import match_info, new_state
    from bloonsim.match.observation import build_observation
    from bloonsim.match.runner import PlayerSlot
    from bloonsim.match.snapshot import clone_state

    t0 = time.perf_counter()
    me = int(ecfg.side)
    mine = line_player(line, ecfg, gd)
    other = _opponent(line, kind, ecfg, gd, opponent)
    players = [mine, other] if me == 0 else [other, mine]
    loadouts = tuple(Loadout(tuple(p.cfg.towers)) for p in players)
    cfg = MatchConfig(map_name=map_name, loadouts=loadouts, seed=int(ecfg.seed), max_round=int(ecfg.max_round),
                      core="cpp_full")
    _training_check(cfg, gd)
    adversary = kind == "adversary"
    cps = sorted(set(ecfg.checkpoints)) if adversary else []
    model = _cash_model(ecfg)  # cash_source "model": decision.bounds.OpponentCashModel of ecfg.cash_preset
    horizon = int(model.horizon_rounds) if model is not None else int(ecfg.bank_rounds)
    bank_at = {c - horizon: c for c in cps if horizon > 0 and c - horizon >= 1}
    marks = sorted(set(ecfg.probes) | set(cps) | set(bank_at))
    banks: dict[int, Any] = {}  # checkpoint round -> banked cash bound (or the true state, cash_source "true")
    belief: Any = None  # our OpponentBelief, fed with our observations (cash_source "belief" / "model")

    def bound_of(rnd: int) -> float:
        if model is not None:
            return float(model.estimate_at_round(belief, rnd).cash)
        return _belief_bound(belief, gd, rnd)

    policy: Any = None  # the line's reaction policy in the checkpoint forks
    probes: list[Probe] = []
    cpr: list[CheckpointResult] = []
    opp = 1 - me

    def probe(st: Any, rnd: int) -> Probe:
        pl = st.players
        return Probe(rnd, st.tick, (float(pl[me].cash), float(pl[opp].cash)),
                     (float(pl[me].income), float(pl[opp].income)), (int(pl[me].lives), int(pl[opp].lives)))

    try:
        r = Rollout(new_state(cfg, gd), gd, copy=False, require_native=True)
        slots = [PlayerSlot(p, decision_period_ticks=ecfg.decision_period_ticks) for p in players]
        st = r.state
        for i, s in enumerate(slots):
            if hasattr(s.player, "bind_match"):
                s.player.bind_match(_MatchView(r), i)
            s.player.reset(match_info(st, gd, i))
            s.next_decision_tick = max(s.next_decision_tick, st.tick)
            s.last_observed_tick = st.tick
        if cps and ecfg.cash_source in ("belief", "model"):
            from bloonsim.decision.belief import OpponentBelief

            info = match_info(st, gd, me)
            belief = OpponentBelief(gd, me, map_name=info.map_name, map_side=info.my_map_side)
        mi = 0
        while not r.over:
            t = r.tick
            if any(t >= s.next_decision_tick for s in slots):
                st = r.state
                rnd = int(st.round.current)
                seen: dict[int, Any] = {}
                if belief is not None and t >= slots[me].next_decision_tick:
                    # the line's Observation of this tick feeds the belief before a checkpoint is judged (before
                    # 2026-10-19 the belief was one decision stale there: still in the previous round, so "at the
                    # checkpoint" projected a whole round gap to the latest round start: park r8 1090 vs 177)
                    s = slots[me]
                    seen[me] = build_observation(st, gd, me, st.config.visibility[me], s.last_observed_tick)
                    s.last_observed_tick = t
                    belief.update(seen[me])
                while mi < len(marks) and marks[mi] <= rnd:
                    m = marks[mi]
                    mi += 1
                    if m in ecfg.probes:
                        probes.append(probe(st, m))
                    if m in bank_at:
                        banks[bank_at[m]] = bound_of(bank_at[m]) if belief is not None else clone_state(st)
                    if m in cps:
                        bound = banks.pop(m, None)
                        if belief is not None and bound is None:
                            bound = bound_of(m)
                        elif bound is not None and belief is None:
                            bound = _true_bound(bound, st, opp, gd)
                        react = reaction_buys(mine, st, gd, me, ecfg.react_steps)
                        if policy is None:
                            policy = default_policy(gd, me, mine.cfg)
                        cpr.append(checkpoint_check(st, me, gd, ecfg, rnd=m, bound=bound, reaction=react,
                                                    policy=policy, belief=belief))
                for i, s in enumerate(slots):
                    if t < s.next_decision_tick:
                        continue
                    obs = seen.get(i)
                    if obs is None:
                        obs = build_observation(st, gd, i, st.config.visibility[i], s.last_observed_tick)
                        s.last_observed_tick = t
                    acts = s.player.act(obs)
                    for a in acts or ():
                        r.submit(i, a, at_tick=t)
                        if record is not None:
                            record.append((t, i, a))
                    s.next_decision_tick = t + max(1, s.decision_period_ticks)
            nxt = min(s.next_decision_tick for s in slots)
            r.step(max(1, nxt - t))
    except NativeRequired as e:
        raise PlanError("native", f"{kind} trajectory of {line.name!r} on {map_name}: {e}") from e
    ms = r.state
    res = ms.result
    pl = ms.players
    end = probe(ms, int(ms.round.current))
    got = {p.round for p in probes}
    for m in ecfg.probes:  # rounds the match did not reach: the final state (a dead player's value is 0)
        if m not in got:
            probes.append(replace(end, round=m))
    lost_line = pl[me].lives <= 0
    for c in cps:  # checkpoints not reached: broken if the line died, else (the opponent died) nothing to hold
        if all(x.round != c for x in cpr):
            cpr.append(CheckpointResult(c, ms.tick, int(pl[me].lives), float(pl[opp].cash), 0.0, not lost_line,
                                        "dead" if lost_line else "", 0, lost_line, False, 0, 0, 0))
    winner = None if res is None or res.winner is None else (0 if res.winner == me else 1)
    return TrajResult(kind=kind, map_name=map_name, side=me, winner=winner, reason=res.reason if res else None,
                      end_round=int(ms.round.current), end_tick=int(ms.tick),
                      lives=(int(pl[me].lives), int(pl[opp].lives)), probes=tuple(sorted(probes, key=lambda p: p.round)),
                      checkpoints=tuple(sorted(cpr, key=lambda c: c.round)), forks=sum(c.forks for c in cpr),
                      fork_ticks=sum(c.fork_ticks for c in cpr), wall_s=time.perf_counter() - t0)


# ---- the pool ----

_W: dict[str, Any] = {}


def _init_worker(fingerprint: str | None) -> None:
    try:
        from bloonsim import fast
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
        if fingerprint and gd.fingerprint != fingerprint:
            raise RuntimeError(f"worker GameData fingerprint {gd.fingerprint[:12]} differs from the caller's")
        fast.require_extension()
        _W["gd"] = gd
    except BaseException as e:  # noqa: BLE001 - reported with the first task
        _W["init_error"] = f"{type(e).__name__}: {e}"


def _run_task(task: tuple[Line, str, str, EvalConfig]) -> tuple[str, Any]:
    """Never raises: ("ok", TrajResult) or ("fail", kind, message, traceback)."""
    import traceback

    if "init_error" in _W:
        return ("fail", "init", _W["init_error"], "")
    line, map_name, kind, ecfg = task[:4]
    opponent = task[4] if len(task) > 4 else None  # [train-league] evaluate_lines(opponent=)
    try:
        return ("ok", play_trajectory(line, map_name, kind, ecfg, _W["gd"], opponent=opponent))
    except PlanError as e:
        return ("fail", e.kind, e.message, e.detail)
    except BaseException as e:  # noqa: BLE001
        return ("fail", "error", f"{type(e).__name__}: {e}", traceback.format_exc())


def evaluate_lines(items: Sequence[tuple[Line, str]], ecfg: EvalConfig | None = None, *, workers: int | None = 8,
                   gd: "GameData | None" = None, opponent: Any = None) -> list[LineEval]:
    """Evaluate ``(line, map)`` pairs: one :class:`LineEval` per pair, in order. ``workers=0`` runs inline; else a
    spawn-start process pool (each worker loads the GameData once and checks its fingerprint). Results do not
    depend on the worker count. Any failure (a Python tick, a crash) raises :class:`PlanError`.

    ``opponent`` ([train-league]): a picklable ``Callable[[], Player]`` passed to :func:`play_trajectory`'s
    ``opponent=`` (the ``adversary`` kind's opponent: an exploiter built by the caller, e.g.
    ``bloonsim.train.league.exploiter_factory``; ``decision/`` never imports ``eval``). None = today's tasks,
    byte-equal."""
    ecfg = ecfg or EvalConfig()
    if gd is None:
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
    from bloonsim import fast

    why = fast.extension_problem()
    if why is not None:
        raise PlanError("config", f"C++ extension unavailable: {why.label}")
    tasks: list[tuple] = [(line, m, k, ecfg) for line, m in items for k in ecfg.kinds]
    if opponent is not None:
        tasks = [t + (opponent,) for t in tasks]
    if not tasks:
        return []
    out: list[Any] = [None] * len(tasks)
    if not workers:
        _W["gd"] = gd
        for i, t in enumerate(tasks):
            out[i] = _run_task(t)
    else:
        import multiprocessing as mp
        from concurrent.futures import ProcessPoolExecutor

        n = max(1, min(int(workers), len(tasks)))
        with ProcessPoolExecutor(max_workers=n, mp_context=mp.get_context("spawn"), initializer=_init_worker,
                                 initargs=(gd.fingerprint,)) as ex:
            for i, rec in enumerate(ex.map(_run_task, tasks)):
                out[i] = rec
    for (line, m, k, *_), rec in zip(tasks, out):
        if rec[0] != "ok":
            raise PlanError(rec[1], f"{k} trajectory of {line.name!r} on {m}: {rec[2]}", rec[3])
    nk = len(ecfg.kinds)
    return [LineEval(map_name=items[j][1], trajs=tuple(r[1] for r in out[j * nk:(j + 1) * nk]))
            for j in range(len(items))]


# =====================================================================================================
# search
# =====================================================================================================

def normalize_windows(windows: Sequence[EcoWindow]) -> tuple[EcoWindow, ...]:
    """Sorted, first from round 0, adjacent equal windows merged."""
    ws = sorted(windows, key=lambda w: w.from_round)
    out: list[EcoWindow] = []
    for w in ws:
        if out and out[-1].from_round == w.from_round:
            out[-1] = w
        elif out and out[-1].policy == w.policy and out[-1].reserve == w.reserve:
            continue
        else:
            out.append(w)
    if out and out[0].from_round != 0:
        out[0] = replace(out[0], from_round=0)
    return tuple(out)


def _split_at(line: Line, rnd: int) -> tuple[EcoWindow, ...]:
    """Windows with a boundary at ``rnd`` (the window covering it copied)."""
    if any(w.from_round == rnd for w in line.eco):
        return line.eco
    cur = line.window(rnd)
    return tuple(sorted(line.eco + (replace(cur, from_round=rnd),), key=lambda w: w.from_round))


def _set_window(line: Line, rnd: int, until: int | None = None, **kw: Any) -> Line:
    """Change the window starting at ``rnd`` (split if needed) up to ``until`` (exclusive; None = its end)."""
    ws = _split_at(line, rnd)
    if until is not None:
        ws = _split_at(replace(line, eco=ws), until)
    new = []
    for w in ws:
        if w.from_round >= rnd and (until is None and w.from_round == rnd or until is not None and w.from_round < until):
            pol = w.policy
            if "enabled" in kw or "start_round" in kw:
                pol = replace(pol, **{k: kw[k] for k in ("enabled", "start_round") if k in kw})
            w = replace(w, policy=pol, reserve=float(kw.get("reserve", w.reserve)))
        new.append(w)
    return replace(line, eco=normalize_windows(new))


def _place_slots(line: Line) -> dict[str, list[int]]:
    """tower -> indices of its place steps, in order (the k-th takes book slot k unless ``book_slot`` says)."""
    out: dict[str, list[int]] = {}
    for i, s in enumerate(line.build):
        if s.kind == "place":
            out.setdefault(s.tower, []).append(i)
    return out


def _slot_of(line: Line, i: int) -> int:
    s = line.build[i]
    return s.book_slot if s.book_slot is not None else _place_slots(line)[s.tower].index(i)


OPS_SMALL = ("reserve", "reserve", "eco_start", "eco_toggle", "timing", "timing", "cash", "slot")
#: the widened search adds block shifts: a run of consecutive steps earlier / later by one round (steps are bought
#: strictly in order, so moving one late step alone rarely changes the board)
OPS_WIDE = OPS_SMALL + ("block", "block", "block")
#: every op ``mutate`` knows (a behaviour's ``line_proposal.ops`` may name only these)
KNOWN_OPS: frozenset[str] = frozenset(OPS_WIDE)


def line_ops(behaviour: Any, ops: Sequence[str] = OPS_SMALL) -> tuple[str, ...]:
    """The mutation op distribution of a search: ``behaviour.hooks.line_proposal()`` when a behaviour is given and
    its list is non-empty, else ``ops`` (train-value; the ``line_proposal`` hook). Unknown op names raise (``mutate``
    would treat them as ``slot``)."""
    if behaviour is None:
        return tuple(ops)
    from bloonsim.decision.behaviour import behaviour_source

    prop = tuple(behaviour_source(behaviour).hooks.line_proposal())
    bad = sorted(set(prop) - KNOWN_OPS)
    if bad:
        raise ValueError(f"line_proposal.ops names unknown mutation ops {bad} (known: {sorted(KNOWN_OPS)})")
    return prop or tuple(ops)


class SearchRng:
    """Seeded generator for the search (numpy PCG64). The ``random`` module is barred from the package by the
    determinism check (ARCHITECTURE §6 rule 1); this gives ``mutate`` the two draws it needs."""

    __slots__ = ("_g",)

    def __init__(self, seed: int) -> None:
        self._g = Generator(PCG64(int(seed)))

    def randrange(self, n: int) -> int:
        return int(self._g.integers(n))

    def choice(self, seq: Sequence[Any]) -> Any:
        return seq[int(self._g.integers(len(seq)))]


def mutate(line: Line, rng: SearchRng, *, n_steps: int | None = 3, n_ops: int = 1,
           ops: Sequence[str] = OPS_SMALL) -> Line:
    """A neighbour of ``line``: ``n_ops`` random edits of the searched parameters (eco windows / reserves / eco
    start, round and cash triggers and book slots of the first ``n_steps`` build steps, None = all; with ``"block"``
    in ``ops``: a run of steps shifted by one round)."""
    out = line
    if n_steps is None:
        n_steps = len(line.build)
    for _ in range(n_ops):
        op = rng.choice(tuple(ops))
        if op == "block":
            i = rng.randrange(min(n_steps, len(out.build)))
            j = min(len(out.build), i + rng.choice((2, 4, 8, 16)))
            d = rng.choice((-1, -1, 1))
            for k in range(i, j):
                s = out.build[k]
                lo = max(0, s.min_round + d)
                out = out.with_step(k, min_round=lo, by_round=max(lo, s.deadline() + d))
            continue
        if op == "reserve":
            rnd = rng.choice(WINDOW_ROUNDS)
            out = _set_window(out, rnd, reserve=rng.choice(RESERVES))
        elif op == "eco_start":
            out = _set_window(out, 0, start_round=rng.choice((1, 2, 3, 4)))
        elif op == "eco_toggle":
            rnd = rng.choice(WINDOW_ROUNDS[1:])
            nxt = [r for r in WINDOW_ROUNDS if r > rnd]
            w = out.window(rnd)
            out = _set_window(out, rnd, until=nxt[0] if nxt else None, enabled=not w.policy.enabled)
        elif op in ("timing", "cash"):
            i = rng.randrange(min(n_steps, len(out.build)))
            s = out.build[i]
            if op == "timing":
                lo = max(0, s.min_round + rng.choice((-1, 1)))
                dl = s.deadline() + rng.choice((-1, 0, 1))
                out = out.with_step(i, min_round=lo, by_round=max(lo, dl))
            else:
                out = out.with_step(i, min_cash=rng.choice(MIN_CASH))
        else:  # swap the book slots of a place step among the first n_steps with a later place step of its type
            firsts = [i for i in range(min(n_steps, len(out.build))) if out.build[i].kind == "place"]
            if not firsts:
                continue
            i = rng.choice(firsts)
            same = [j for j in _place_slots(out)[out.build[i].tower] if j != i]
            if not same:
                continue
            j = rng.choice(same)
            si, sj = _slot_of(out, i), _slot_of(out, j)
            out = out.with_step(i, book_slot=sj).with_step(j, book_slot=si)
    return out


@dataclass(slots=True)
class SearchLog:
    map_name: str
    start: LineEval
    best: LineEval
    best_line: Line
    generations: list[dict[str, Any]] = field(default_factory=list)
    evaluated: int = 0
    wall_s: float = 0.0


def search_lines(maps: Sequence[str], *, start: Line | dict[str, Line] | None = None,
                 ecfg: EvalConfig | None = None, generations: int = 4, pop: int = 8, n_steps: int | None = 3,
                 ops: Sequence[str] = OPS_SMALL, seed: int = 1, workers: int | None = 8,
                 gd: "GameData | None" = None, log: Any = print, behaviour: Any = None,
                 opponent: Any = None) -> dict[str, SearchLog]:
    """(1+``pop``) local search per map from ``start`` (a dict gives a start per map). [B1 2026-11-05] No default
    start: the hand-built meta line was it and is an opponent script now (owner: "only the newest strategy should
    ever work"); a map without a start line raises ValueError (``lines.bot_line`` has no step to mutate). One pool batch per generation covers all maps. Deterministic for a seed (``SearchRng(seed)``;
    no ``hash()``). ``behaviour`` (a ``Behaviour``, name or path; train-value): the mutation ops are its
    ``hooks.line_proposal()`` (``line_proposal.ops``; empty = ``ops``); ``default.json``'s list is ``OPS_SMALL``
    element by element, so a default search is byte-equal (tested). ``opponent`` ([train-league]): the
    ``adversary`` trajectories' opponent factory, passed to :func:`evaluate_lines` (None = the scripted
    ``ecfg.opponent``, today's search byte-equal: tested)."""
    ops = line_ops(behaviour, ops)
    ev_kw: dict[str, Any] = {} if opponent is None else {"opponent": opponent}
    ecfg = ecfg or EvalConfig()
    starts = {m: (start.get(m) if isinstance(start, dict) else start) for m in maps}
    missing = [m for m, ln in starts.items() if ln is None or not ln.build]
    if missing:
        raise ValueError(f"search_lines: no start line with build steps for {missing} (no default start since "
                         f"2026-11-05: the bot never plays a hand-built strategy's line; pass start=)")
    if gd is None:
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
    t0 = time.perf_counter()
    first = evaluate_lines([(replace(starts[m], map_name=m), m) for m in maps], ecfg, workers=workers, gd=gd,
                           **ev_kw)
    logs = {m: SearchLog(m, e, e, replace(starts[m], map_name=m), evaluated=1) for m, e in zip(maps, first)}
    for m in maps:
        log(f"[{m}] start {logs[m].start.summary()}")
    rng = SearchRng(seed)
    for g in range(generations):
        items: list[tuple[Line, str]] = []
        for m in maps:
            seen: list[Line] = [logs[m].best_line]
            tries = 0
            while sum(1 for x in items if x[1] == m) < pop and tries < pop * 20:
                tries += 1
                cand = mutate(logs[m].best_line, rng, n_steps=n_steps, n_ops=rng.choice((1, 1, 2)), ops=ops)
                if any(cand == s for s in seen):
                    continue
                seen.append(cand)
                root = starts[m].name.split("+")[0] or "line"
                items.append((replace(cand, name=f"{root}+{m}+g{g + 1}", map_name=m), m))
        evals = evaluate_lines(items, ecfg, workers=workers, gd=gd, **ev_kw)
        for m in maps:
            lg = logs[m]
            mine = [(e, ln) for (ln, mm), e in zip(items, evals) if mm == m]
            lg.evaluated += len(mine)
            e, ln = min(mine, key=lambda x: x[0].key())
            improved = e.key() < lg.best.key()
            if improved:
                lg.best, lg.best_line = e, ln
            lg.generations.append({"gen": g + 1, "best_key": list(lg.best.key()), "gen_best_key": list(e.key()),
                                   "improved": improved})
            log(f"[{m}] gen {g + 1}: gen best {e.key()} {'-> accepted' if improved else ''} | "
                f"incumbent {lg.best.key()} {lg.best_line.describe()}")
    wall = time.perf_counter() - t0
    for lg in logs.values():
        lg.wall_s = wall
        lg.best_line = replace(lg.best_line, meta={
            "search": {"generations": generations, "pop": pop, "n_steps": n_steps, "ops": sorted(set(ops)),
                       "seed": seed, "start": starts[lg.map_name].name, "evaluated": lg.evaluated,
                       "wall_s": round(wall, 1), "history": lg.generations},
            "eval": {"start": lg.start.summary(), "best": lg.best.summary()},
            "eval_config": eval_config_to_dict(ecfg)})
        if opponent is not None:  # [train-league] the adversary's factory label (absent by default)
            lg.best_line.meta["search"]["opponent"] = str(getattr(opponent, "label", None) or type(opponent).__name__)
    return logs


def _with_previous(line: Line, old: Line | None) -> Line:
    """``line`` with ``meta["previous"]``: the stored line it replaces (name, evaluation, evaluation config, search
    without its history), with that line's own ``previous`` nested inside (so every earlier evaluation survives
    several searches; the oldest is the innermost)."""
    if old is None:
        return line
    prev: dict[str, Any] = {
        "name": old.name, "eval": old.meta.get("eval"), "eval_config": old.meta.get("eval_config"),
        "search": {k: v for k, v in (old.meta.get("search") or {}).items() if k != "history"}}
    if old.meta.get("previous"):
        prev["previous"] = old.meta["previous"]
    return replace(line, meta={**line.meta, "previous": prev})


def eval_config_to_dict(ecfg: EvalConfig) -> dict[str, Any]:
    from dataclasses import asdict

    return {k: list(v) if isinstance(v, tuple) else v for k, v in asdict(ecfg).items()}


def eval_config_from_dict(d: Any) -> EvalConfig:
    from dataclasses import fields as dfields

    names = {f.name for f in dfields(EvalConfig)}
    d = dict(d)
    # configs recorded before 2026-10-19 (no cash model, no leak table) keep their meaning
    d.setdefault("cash_source", "belief")
    d.setdefault("leak_tolerance", "frac")
    return EvalConfig(**{k: tuple(v) if isinstance(v, list) else v for k, v in d.items() if k in names})


def gate(maps: Sequence[str], *, plans_dir: str | None = None, ecfg: EvalConfig | None = None, strict: bool = False,
         workers: int | None = 8, gd: "GameData | None" = None, cash_preset: str | None = None,
         vuln_forks: int | None = None) -> dict[str, LineEval]:
    """The regression gate: re-evaluate each map's stored line (under the evaluation config recorded with it,
    unless ``ecfg``). Raises AssertionError naming every map whose line is missing, whose evaluation regressed
    against the recorded one (a checkpoint recorded as held is broken now, or more checkpoints are broken), or,
    with ``strict``, that has any broken checkpoint (the D2 "done when": no affordable rush breaks the line).
    ``cash_preset``: re-check under that cash model preset instead (``cash_source="model"``): the regression
    comparison then only applies when it is the recorded preset (another preset is a report, ``strict`` aside).
    ``vuln_forks``: the same with another vulnerability-finder budget (budget measurement). Under the recorded
    config every checkpoint must also be complete (``CheckpointResult.complete``: the finder judged every plan;
    an incomplete report means the recorded budget is too small for the line)."""
    jobs: list[tuple[Line, str, EvalConfig]] = []
    other: list[str] = []  # maps judged under a config other than the recorded one (no regression comparison)
    for m in maps:
        ln = stored_line(m, plans_dir)
        if ln is None:
            raise AssertionError(f"no stored line for {m} ({plan_path(m, plans_dir)})")
        cfg = ecfg or (eval_config_from_dict(ln.meta["eval_config"]) if "eval_config" in ln.meta else EvalConfig())
        rec = cfg
        if cash_preset is not None:
            cfg = cfg.with_(cash_source="model", cash_preset=cash_preset)
        if vuln_forks is not None:
            cfg = cfg.with_(vuln_forks=int(vuln_forks))
        if cfg != rec:
            other.append(m)
        jobs.append((ln, m, cfg))
    by_map: dict[str, LineEval] = {}
    groups: list[EvalConfig] = []
    for _, _, c in jobs:
        if not any(c == g for g in groups):
            groups.append(c)
    for cfg in groups:  # one pool batch per distinct evaluation config (usually one)
        sel = [(ln, m) for ln, m, c in jobs if c == cfg]
        for (_, m), e in zip(sel, evaluate_lines(sel, cfg, workers=workers, gd=gd)):
            by_map[m] = e
    bad = []
    for ln, m, _ in jobs:
        e = by_map[m]
        rec = {} if m in other else ln.meta.get("eval", {}).get("best", {})
        held_before = {int(w[0]) for w in rec.get("worst", ()) if w[3] == "held"}
        lost = sorted(c.round for c in e.checkpoints if not c.held and c.round in held_before)
        if lost:
            bad.append(f"{m}: checkpoints {lost} were held, now broken")
        if rec and e.broken > int(rec.get("broken", 0)):
            bad.append(f"{m}: {e.broken} broken checkpoints, recorded {rec.get('broken')}")
        cut = [f"r{c.round} {c.evaluated}/{c.plans_total}" for c in e.checkpoints if not c.complete]
        if cut and m not in other:
            bad.append(f"{m}: incomplete checkpoints under the recorded budget ({', '.join(cut)})")
        if strict and not e.feasible:
            first = next(c for c in e.checkpoints if not c.held)
            bad.append(f"{m}: {e.broken} broken (first at round {first.round}: {first.worst}, lost {first.worst_lost})")
    if bad:
        raise AssertionError("plan gate failed: " + "; ".join(bad))
    return by_map


# =====================================================================================================
# in-match use
# =====================================================================================================

class Planner:
    """The line a ``SearchPlayer`` plays (see the module docstring): a prior of its spend decision, which buys the
    fixes the vulnerability finder needs itself (``player.FixNeed``; the in-match line edits of ``on_unsafe`` were
    removed with it on 2026-10-19).

    ``line_for(map)``: the stored searched line of the map, else no line prior (``lines.bot_line``: no build step,
    source ``none``). [B1 2026-11-05, owner: "only the newest strategy should ever work"] never a hand-built
    strategy's line: ``fallback`` (the player's ``SearchConfig.base``) is recorded, it selects no line. ``changes``:
    the decision trace of plan changes. ``reserve_fn(obs)``: optional extra eco reserve (the checkpoint reserve
    schedule), applied to every eco window.

    ``line_for(map, towers)`` (branch ``pro-loadout``, ``decision/loadouts.py``): the line of that ``(map,
    loadout)``: ``<pro_dir>/<map>/<key>.json``, then ``<pro_dir>/_pool/<key>.json`` (``key`` =
    ``loadouts.loadout_key``: the sorted tower names joined by ``+``; ``pro_dir`` default ``decision/plans/pro``),
    then the map's stored line when it brings the same loadout, else no line prior (``lines.bot_line(towers)``,
    source ``none``). ``towers`` (set by ``loadouts.follow`` for a ``loadout=map`` player) is what :meth:`attach`
    passes; None = the line's own loadout. A pro file that is an opening (``lines.is_opening``, ``prolines build``
    since 2026-11-01: six purchases, no ``min_cash``, no eco of its own) is played with ``lines.bot_line``'s eco
    window (``lines.with_default_eco``): the player's own default eco policy.

    ``fixed`` (the ``line=`` player param, :func:`install_line`; the reacting pro opponent's full recorded line,
    ``decision.prolines.full_line``): ``line_for`` returns that line on every map (retargeted when ``towers`` names
    another loadout), and with ``rushes`` the line keeps its scheduled rushes, which :meth:`attach` then plays
    (``player.line_rushes``). None (the default): as above."""

    def __init__(self, *, plans_dir: str | None = None, fallback: str = BOT_BASE, reserve_fn: Any = None,
                 pro_dir: str | None = None) -> None:
        self.plans_dir = plans_dir
        self.fallback = fallback
        self.reserve_fn = reserve_fn
        self.pro_dir = pro_dir
        self.towers: tuple[str, ...] | None = None
        self.fixed: Line | None = None
        self.fixed_source = ""
        self.rushes = False
        self.changes: list[str] = []
        self.source = ""

    def line_for(self, map_name: str, towers: Sequence[str] | None = None, *, rushes: bool = False) -> Line:
        if self.fixed is not None:
            from bloonsim.decision.loadouts import loadout_key, retarget_line

            line = self.fixed
            self.source = f"line:{self.fixed_source or line.name}"
            if towers is not None and loadout_key(towers) != loadout_key(line.towers):
                line = retarget_line(line, tuple(towers))
                self.source += f"+loadout:{loadout_key(towers)}"
        elif towers is not None:
            line = self._loadout_line(map_name, tuple(towers))
        else:
            line = stored_line(map_name, self.plans_dir)
            if line is not None:
                self.source = f"plan:{map_name}"
            else:  # [B1] no line prior, never a strategy's line
                line = bot_line()
                self.source = "none"
        if not rushes:
            line = line.without_rushes()
        return line

    def _loadout_line(self, map_name: str, towers: tuple[str, ...]) -> Line:
        from pathlib import Path

        from bloonsim.decision.lines import PLANS_DIR, is_opening, load_line, with_default_eco
        from bloonsim.decision.loadouts import loadout_key

        key = loadout_key(towers)
        root = Path(self.pro_dir) if self.pro_dir is not None else PLANS_DIR / "pro"
        for where in (map_name, "_pool"):
            p = root / where / f"{key}.json"
            if p.is_file():
                line = load_line(p)
                if loadout_key(line.towers) != key:
                    raise ValueError(f"{p}: the line brings {loadout_key(line.towers)}, not {key}")
                self.source = f"pro:{where}/{key}"
                if is_opening(line):  # [pro-openings] the player's own default eco, not the stored placeholder
                    line = with_default_eco(line, bot_line(towers))
                return line
        line = stored_line(map_name, self.plans_dir)
        if line is not None and loadout_key(line.towers) == key:
            self.source = f"plan:{map_name}"
            return line
        # [B1 2026-11-05] no pro line for the loadout: no line prior (no build step), never a strategy's line
        self.source = "none"
        return bot_line(towers)

    def attach(self, player: Any, map_name: str, *, rushes: bool = False) -> Line:
        rushes = bool(rushes or self.rushes)
        line = self.line_for(map_name, rushes=rushes) if self.towers is None else \
            self.line_for(map_name, self.towers, rushes=rushes)
        player.set_line(line)
        player.line_reserve_fn = self.reserve_fn
        if rushes or getattr(player, "line_rushes", False):
            player.line_rushes = rushes  # SearchPlayer: the spend decision fires the line's scheduled rushes
        self.changes = [f"line {line.name} ({self.source})"]
        return line


def install_line(player: Any, line: Line, *, source: str = "", rushes: bool = True) -> Any:
    """Make the decision ``player`` play ``line`` (the ``line=`` player param; call before its ``reset``): its
    ``Planner`` (built when it has none) returns ``line`` at every ``reset``, with its
    scheduled rushes when ``rushes``, and the player's config is the line's now (``cfg.towers`` = the line's towers:
    the harness's loadout of the player, ``eval.players.loadout``). Returns the Planner."""
    if not hasattr(player, "set_line"):
        raise ValueError(f"line=: player {getattr(player, 'name', player)!r} plays no line (a decision player spec "
                         f"is needed)")
    if rushes and getattr(player, "rung_spend", True) is False and getattr(getattr(player, "scfg", None),
                                                                           "planner_v2", False):
        # [overhaul v2] a line played as a SCRIPT (its steps and scheduled rushes) is an opponent model: the decision
        # player never plays a line step (the planner buys); the ``line=`` param builds a ScriptedBasePlayer
        raise ValueError(f"install_line: {getattr(player, 'name', player)!r} is a planner_v2 decision player: a "
                         f"scripted line is played by a ScriptedBasePlayer (eval.players line=)")
    lp = getattr(player, "line_planner", None)
    if lp is None:
        scfg = getattr(player, "scfg", None)
        lp = Planner(fallback=str(getattr(scfg, "base", BOT_BASE)))
        player.line_planner = lp
    lp.fixed = line
    lp.fixed_source = source
    lp.rushes = bool(rushes)
    player.set_line(line if rushes else line.without_rushes())
    return lp


# =====================================================================================================
# CLI
# =====================================================================================================

def _main(argv: Sequence[str] | None = None) -> int:
    import argparse
    import json

    ap = argparse.ArgumentParser(prog="python -m bloonsim.decision.planner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search", help="search lines per map and store them in decision/plans/")
    s.add_argument("maps", help="comma-separated maps")
    s.add_argument("--generations", type=int, default=4)
    s.add_argument("--pop", type=int, default=8)
    s.add_argument("--n-steps", type=int, default=3)
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--workers", type=int, default=8)
    s.add_argument("--max-round", type=int, default=30)
    s.add_argument("--wide", action="store_true", help="all build steps and block shifts (default: first n-steps)")
    s.add_argument("--start-from", default=None, help="plans directory with the start line per map (default meta)")
    s.add_argument("--plans-dir", default=None, help="where to save the lines (default decision/plans)")
    s.add_argument("--no-save", action="store_true")
    s.add_argument("--out", default=None, help="write the search logs as JSON here")
    s.add_argument("--behaviour", default=None, help="take the mutation ops from this behaviour's line_proposal hook "
                                                     "(train-value; empty list = the --wide / default ops)")
    e = sub.add_parser("eval", help="evaluate the meta line and the stored line per map")
    e.add_argument("maps")
    e.add_argument("--workers", type=int, default=8)
    e.add_argument("--max-round", type=int, default=30)
    e.add_argument("--plans-dir", default=None)
    g = sub.add_parser("gate", help="regression gate on the stored lines")
    g.add_argument("maps")
    g.add_argument("--workers", type=int, default=8)
    g.add_argument("--strict", action="store_true", help="also fail on any broken checkpoint")
    g.add_argument("--plans-dir", default=None)
    g.add_argument("--cash-preset", default=None, help="re-check under this cash model preset (decision/bounds.json; "
                                                       "default: the recorded evaluation config)")
    for p in (s, e, g):
        p.add_argument("--vuln-forks", type=int, default=None,
                       help="vulnerability-finder forks per checkpoint (default EvalConfig.vuln_forks; gate: the "
                            "recorded value)")
    for p in (s, e):
        p.add_argument("--bank-rounds", type=int, default=None)
        p.add_argument("--cash-source", choices=("model", "belief", "true"), default=None)
        p.add_argument("--cash-preset", default=None, help="cash model preset (decision/bounds.json; default lenient)")
        p.add_argument("--leak-tolerance", choices=("table", "frac"), default=None)
        p.add_argument("--no-reserve", action="store_true", help="the plain line (no checkpoint reserve R(t))")
    a = ap.parse_args(argv)
    maps = [m for m in a.maps.split(",") if m]

    def eval_cfg() -> EvalConfig:
        c = EvalConfig(max_round=a.max_round)
        if a.bank_rounds is not None:
            c = c.with_(bank_rounds=a.bank_rounds)
        if a.cash_source is not None:
            c = c.with_(cash_source=a.cash_source)
        if a.cash_preset is not None:
            c = c.with_(cash_preset=a.cash_preset)
        if a.leak_tolerance is not None:
            c = c.with_(leak_tolerance=a.leak_tolerance)
        if a.vuln_forks is not None:
            c = c.with_(vuln_forks=a.vuln_forks)
        return c.with_(respect_reserve=False) if a.no_reserve else c

    if a.cmd == "search":
        ecfg = eval_cfg()
        start = None
        if a.start_from:
            start = {m: ln for m in maps if (ln := stored_line(m, a.start_from)) is not None}
        logs = search_lines(maps, start=start, ecfg=ecfg, generations=a.generations, pop=a.pop,
                            n_steps=None if a.wide else a.n_steps, ops=OPS_WIDE if a.wide else OPS_SMALL,
                            seed=a.seed, workers=a.workers, log=lambda x: print(x, flush=True),
                            behaviour=a.behaviour)
        rep = {}
        for m, lg in logs.items():
            rep[m] = {"start": lg.start.summary(), "best": lg.best.summary(), "line": lg.best_line.describe(),
                      "generations": lg.generations, "evaluated": lg.evaluated, "wall_s": round(lg.wall_s, 1)}
            if not a.no_save:
                print("saved", save_line(_with_previous(lg.best_line, stored_line(m, a.plans_dir)),
                                         plan_path(m, a.plans_dir)))
        print(json.dumps(rep, indent=1))
        if a.out:
            from pathlib import Path

            Path(a.out).write_text(json.dumps(rep, indent=1) + "\n", encoding="utf-8")
        return 0
    if a.cmd == "eval":
        ecfg = eval_cfg()
        items = [(bot_line(), m) for m in maps]
        items += [(ln, m) for m in maps if (ln := stored_line(m, a.plans_dir)) is not None]
        for (ln, m), ev in zip(items, evaluate_lines(items, ecfg, workers=a.workers)):
            print(ln.name, json.dumps(ev.summary()))
        return 0
    evs = gate(maps, workers=a.workers, strict=a.strict, plans_dir=a.plans_dir, cash_preset=a.cash_preset,
               vuln_forks=a.vuln_forks)
    for m, ev in evs.items():
        print(m, json.dumps(ev.summary()))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
