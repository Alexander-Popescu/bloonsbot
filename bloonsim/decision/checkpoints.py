"""Checkpoint reasoning: when can the opponent first hit us hard, with what, and what must we keep for it (B2).

A **checkpoint** is a round at which the opponent's threat jumps: a send unlocks (bloonset, camo, regrow: read from
the send catalogue, not a hard-coded list), or the opponent's cash bound first affords a stronger rush family. For
each checkpoint within the horizon :func:`reserve_schedule` gives

* the opponent's spending-power bound there (:func:`bloonsim.analysis.eco.max_cash_bound` from the belief's cash
  and income upper bounds, the visible farms' and banks' per-round inflows, eco at the best unlocked eco per dollar);
* the strongest rush families that cash buys at that round (homogeneous: largest RBE, plus the best camo / lead /
  regrow / MOAB-class one), and whether their Bloon Boost can be ready;
* optionally (``evaluate=True``, forks on the belief state): whether our board holds them, how many of the bot's
  planned defence steps must be bought first, the cash reserve that needs (``reserve``) and the deadline
  (``buy_by_tick``: the earliest possible start of that round).

``reserve_at(checkpoints, tick, income)`` is the reserve R(t) the eco decision keeps: for every checkpoint not yet
reached, its reserve minus our own income until its deadline.

With a cash model (``cash_model=``, :mod:`bloonsim.decision.bounds`, the default of ``SearchConfig.cash_bound``)
the opponent's cash at a checkpoint is the model's estimate instead of the upper bound, each reserve is capped
(``reserve_cap_frac`` of the plan's cost, ``reserve_cap_rounds`` rounds of our income) and a checkpoint that not
even the whole plan holds keeps no reserve (``Checkpoint.unheld``). Without one: the upper bound, uncapped.

Round timing (``match.rounds``): round r + 1 starts at the latest at ``start(r) + window(r) + 10 + r`` s (the
host's fail-safe timer) and at the earliest ``window(r) + 2`` s after ``start(r)``. The opponent's cash is bounded
at the latest start (more payouts), the deadline is the earliest start: both conservative. A checkpoint rush is
evaluated against the current board plus the planned steps, sent now with the checkpoint round's unlocks (the fork's
sender round counter is set to that round); the natural round of the checkpoint is not added (documented limit).

The planner and the vulnerability finder call this module; it calls neither.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.constants import DT

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.decision.belief import OpponentBelief
    from bloonsim.match.state import MatchState


@dataclass(frozen=True, slots=True)
class PlanStep:
    """One defence purchase the bot intends to make (in plan order)."""

    label: str
    cost: float
    actions: tuple[Any, ...] = ()  # PlaceTower / UpgradeTower, applied in the fork
    steps: tuple[int, ...] = ()  # base-plan step indices (SearchPlayer bookkeeping)


@dataclass(frozen=True, slots=True)
class BotPlan:
    cash: float
    income: float
    steps: tuple[PlanStep, ...] = ()
    lives: int = 150


@dataclass(frozen=True, slots=True)
class RushFamily:
    bloonset: str
    camo: bool
    regrow: bool
    count: int
    cost: float
    rbe: int
    boost: bool
    tags: frozenset[str] = frozenset()

    @property
    def key(self) -> str:
        k = f"{self.count}x{self.bloonset}" + ("+c" if self.camo else "") + ("+r" if self.regrow else "")
        return k + ("+boost" if self.boost else "")


@dataclass(frozen=True, slots=True)
class Checkpoint:
    round: int
    tick: int  # latest start of the round (the opponent's cash is bounded here)
    earliest_tick: int  # earliest start (deadline for our defence)
    reasons: tuple[str, ...]
    opp_cash_hi: float
    opp_income_hi: float
    rush: RushFamily | None  # the largest-RBE affordable rush
    rushes: tuple[RushFamily, ...] = ()  # the families evaluated (largest RBE first)
    held: bool | None = None  # None: not evaluated
    needs: int = 0  # plan steps to buy by the deadline (len(plan) + 1 = not even the whole plan holds)
    reserve: float = 0.0  # cash those steps cost
    buy_by_tick: int | None = None
    detail: tuple[str, ...] = ()
    #: the cash model preset that produced ``opp_cash_hi`` (decision.bounds; "worst_case" = the upper bound)
    cash_model: str = "worst_case"
    #: not even the whole plan holds: with a capped model the reserve is skipped (eco is not frozen for a defence
    #: that cannot buy the hold) and the checkpoint is reported "unheld"
    unheld: bool = False
    plan_cost: float = 0.0  # the whole plan's cost (the reserve cap's base)
    round_payouts: float = 0.0  # income payouts in the round before the checkpoint (the reserve cap's unit)

    @property
    def safe(self) -> bool:
        return self.held is not False

    @property
    def status(self) -> str:
        return ("unevaluated" if self.held is None else "held" if self.held else "unheld" if self.unheld
                else f"needs {self.needs}")


# ------------------------------------------------------------------------------------------------------------------
# rounds and unlocks
# ------------------------------------------------------------------------------------------------------------------

def unlock_events(gd: "GameData", lo: int, hi: int) -> dict[int, list[str]]:
    """Rounds in (lo, hi] where a send variant becomes available (bloonset, camo or regrow unlock), from the
    catalogue (default unknowns, no unlock reducers)."""
    from bloonsim.analysis.sends import catalogue_for_round

    out: dict[int, list[str]] = {}
    prev = {v.key for v in catalogue_for_round(gd, max(lo, 0))}
    for r in range(max(lo, 0) + 1, hi + 1):
        cur = {v.key for v in catalogue_for_round(gd, r)}
        new = cur - prev
        if new:
            prev_mods = {m for k in prev for m in k.split("+")[1:]}
            names = sorted({k for k in new if "+" not in k})
            # a modifier counts as its own unlock the first round any set can carry it
            mods = sorted({m for k in new for m in k.split("+")[1:] if m not in prev_mods})
            out[r] = [f"unlock:{n}" for n in names] + [{"c": "camo", "r": "regrow"}[m] for m in mods]
        prev = cur
    return out


def round_windows(gd: "GameData", round_index: int) -> float:
    from bloonsim.engine.spawning import spawn_window

    if 0 <= round_index < len(gd.rounds):
        return float(spawn_window(gd.rounds[round_index], gd.rules))
    return 40.0  # generated rounds: a typical freeplay window


def round_start_ticks(gd: "GameData", now_tick: int, now_round: int, now_round_start: int | None,
                      upto_round: int, next_round_in: float | None = None) -> dict[int, tuple[int, int]]:
    """(earliest, latest) start tick of every round in (now_round, upto_round]."""
    from bloonsim.constants import FAILSAFE_EXTRA_S, NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S

    out: dict[int, tuple[int, int]] = {}
    start = now_round_start if now_round_start is not None else now_tick
    e = l_ = start
    for r in range(now_round, upto_round):
        w = round_windows(gd, r)
        e_next = e + int(math.ceil((w + NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S) / DT))
        l_next = l_ + int(math.ceil((w + FAILSAFE_EXTRA_S + r) / DT))
        if r == now_round and next_round_in is not None:
            e_next = l_next = now_tick + int(math.ceil(next_round_in / DT))
        e_next, l_next = max(e_next, now_tick), max(l_next, now_tick)
        out[r + 1] = (e_next, l_next)
        e, l_ = e_next, l_next
    return out


# ------------------------------------------------------------------------------------------------------------------
# the opponent at a future tick
# ------------------------------------------------------------------------------------------------------------------

def opponent_bound_at(belief: "OpponentBelief", end_tick: int, starts: dict[int, tuple[int, int]],
                      *, monkey_town: bool | None = None) -> tuple[float, float]:
    """(spending power, income) upper bound of the opponent at ``end_tick``: :func:`max_cash_bound` from the
    belief's current upper bounds, eco at the best eco per dollar unlocked by then, the visible farms' bananas and
    banks' deposits / interest / IncomeChange at every round start before ``end_tick``."""
    from bloonsim.analysis.eco import Inflow, best_eco_ratio, max_cash_bound
    from bloonsim.analysis.sends import catalogue_for_round

    gd = belief.gd
    now = belief.last_tick
    last_round = max([r for r, (_, lt) in starts.items() if lt <= end_tick] or [belief.round])
    if monkey_town is None:
        monkey_town = bool(belief.sends._monkey_town)
    ratio = best_eco_ratio(catalogue_for_round(gd, last_round, modifiers=((False, False),)), monkey_town=monkey_town,
                           gd=gd)
    inflows: list[Inflow] = []
    banks = [[x, cap, mult, dep] for (dep, cap, mult), x in
             zip(belief.per_round_hi()[2], [t.x_hi for t in belief.towers.values()
                                             if t.econ.bank_deposit_hi or t.econ.bank_cap])]
    for r in sorted(starts):
        _, lt = starts[r]
        if lt >= end_tick:
            continue
        banana, inc, _ = belief.per_round_hi(r)
        gain = banana
        for b in banks:
            x, cap, mult, dep = b
            interest = (min(cap, x) if cap > 0 else x) * max(0.0, mult - 1.0)
            b[0] = x + interest + dep
            gain += interest + dep
        inflows.append(Inflow(lt, cash=gain, income_delta=inc, label=f"round{r}"))
    c = belief.cash().hi
    inc0 = belief.income().hi
    b = max_cash_bound(c, inc0, now, end_tick, ratio=ratio, payouts=belief.payouts, inflows=inflows,
                       max_income=belief.max_income)
    return b.cash, b.income


def strongest_rushes(gd: "GameData", round_index: int, cash: float, *, boost: bool = False, monkey_town: bool = False,
                     top: int = 3, max_count: int = 60) -> list[RushFamily]:
    """Homogeneous rushes ``cash`` buys at ``round_index``: the largest RBE first, then the best camo, lead,
    regrow and MOAB-class families not already listed (up to ``top``)."""
    from bloonsim.analysis.sends import catalogue_for_round

    fams: list[RushFamily] = []
    for v in catalogue_for_round(gd, round_index, monkey_town=monkey_town):
        if v.cost <= 0 or not v.unlocked:
            continue
        n = min(max_count, int(cash // v.cost))
        if n <= 0:
            continue
        fams.append(RushFamily(v.bloonset, v.camo, v.regrow, n, v.cost * n, v.rbe * n, boost, v.tags))
    if not fams:
        return []
    fams.sort(key=lambda f: (-f.rbe, f.cost, f.key))
    out = [fams[0]]
    for tag in ("camo", "lead", "regrow", "moab"):
        if len(out) >= top:
            break
        best = next((f for f in fams if tag in f.tags or (tag == "camo" and f.camo) or (tag == "regrow" and f.regrow)),
                    None)
        if best is not None and best.key not in {o.key for o in out}:
            out.append(best)
    return out[:top]


# ------------------------------------------------------------------------------------------------------------------
# the schedule
# ------------------------------------------------------------------------------------------------------------------

def reserve_schedule(belief: "OpponentBelief", bot_plan: BotPlan, *, state: "MatchState | None" = None,
                     horizon_rounds: int = 6, next_round_in: float | None = None, evaluate: bool = False,
                     executor: Any = None, max_checkpoints: int = 3, rushes_per_checkpoint: int = 2,
                     tolerance_frac: float = 0.30, sim_s: float = 15.0, judge: Any = None,
                     cash_model: Any = None) -> list["Checkpoint"]:
    """Upcoming checkpoints within ``horizon_rounds`` rounds, with the opponent's bound there and (``evaluate``,
    needs ``state``: the belief ``MatchState`` of :func:`bloonsim.decision.belief.build_belief`) whether our board
    holds, the plan steps it needs and their reserve. See the module docstring. ``judge(cp, state, steps) ->
    (held, detail)`` replaces the built-in single-family forks (the vulnerability finder's
    ``vulnfinder.checkpoint_judge``: the opponent's rush lattice at the checkpoint, our full reaction set).
    ``cash_model``: a :class:`bloonsim.decision.bounds.OpponentCashModel` whose estimate replaces the upper bound
    (None = the upper bound, :func:`opponent_bound_at`); a model with a reserve cap also skips the reserve of a
    checkpoint that not even the whole plan holds (``unheld``)."""
    gd = belief.gd
    now_round = max(int(belief.round), 0)
    hi_round = now_round + max(1, int(horizon_rounds))
    starts = round_start_ticks(gd, belief.last_tick, now_round, belief.sends.round_starts.get(now_round),
                               hi_round, next_round_in)
    unlocks = unlock_events(gd, now_round, hi_round)
    boost_ready = _boost_ready_fn(belief)
    mt = bool(belief.sends._monkey_town)
    out: list[Checkpoint] = []
    prev_top: str | None = None
    model_name = "worst_case" if cash_model is None else str(cash_model.name)
    plan_cost = float(sum(s.cost for s in bot_plan.steps))
    for r in range(now_round + 1, hi_round + 1):
        if r not in starts:
            continue
        et, lt = starts[r]
        if cash_model is None:
            cash, inc = opponent_bound_at(belief, lt, starts, monkey_town=mt)
        else:
            est = cash_model.estimate(belief, lt, starts, monkey_town=mt)
            cash, inc = est.cash, est.income
        prev_lt = starts[r - 1][1] if (r - 1) in starts else belief.last_tick
        round_payouts = float(belief._payouts_between(prev_lt, lt)) if hasattr(belief, "_payouts_between") else 0.0
        fams = strongest_rushes(gd, r, cash, boost=boost_ready(lt), monkey_town=mt, top=rushes_per_checkpoint)
        top_key = f"{fams[0].bloonset}+{fams[0].camo}+{fams[0].regrow}" if fams else None
        reasons = list(unlocks.get(r, []))
        if top_key is not None and top_key != prev_top:
            reasons.append(f"afford:{fams[0].key}")
        prev_top = top_key if top_key is not None else prev_top
        if not reasons:
            continue
        out.append(Checkpoint(round=r, tick=lt, earliest_tick=et, reasons=tuple(reasons), opp_cash_hi=cash,
                              opp_income_hi=inc, rush=fams[0] if fams else None, rushes=tuple(fams),
                              buy_by_tick=et, cash_model=model_name, plan_cost=plan_cost,
                              round_payouts=round_payouts))
        if len(out) >= max_checkpoints:
            break
    if evaluate and state is not None:
        skip_unheld = cash_model is not None and (cash_model.reserve_cap_frac is not None
                                                  or cash_model.reserve_cap_rounds is not None)
        out = [_evaluate(cp, belief, bot_plan, state, executor, tolerance_frac, sim_s, judge, skip_unheld)
               for cp in out]
    return out


def reserve_at(checkpoints: Sequence[Checkpoint], tick: int, income: float, payouts: Sequence[int] = (),
               *, cash_model: Any = None) -> float:
    """R(t): cash to keep at ``tick`` so that every upcoming checkpoint's planned defence is affordable by its
    deadline (our own income until then counts; eco bought now does not). ``cash_model`` with a reserve cap
    (``bounds.OpponentCashModel.reserve_cap``): each checkpoint's reserve is capped at ``reserve_cap_frac`` of the
    plan's cost and ``reserve_cap_rounds`` rounds of our income, so eco freezes for at most about that long."""
    import bisect

    best = 0.0
    for cp in checkpoints:
        if not cp.reserve or cp.buy_by_tick is None or cp.buy_by_tick < tick:
            continue
        if payouts:
            n = bisect.bisect_left(payouts, cp.buy_by_tick) - bisect.bisect_left(payouts, tick)
        else:
            n = int((cp.buy_by_tick - tick) * float(DT) // 6.0)
        need = float(cp.reserve)
        if cash_model is not None:
            cap = cash_model.reserve_cap(cp.plan_cost, income, cp.round_payouts)
            if cap is not None:
                need = min(need, cap)
        best = max(best, need - max(0.0, income) * n)
    return max(0.0, best)


def _boost_ready_fn(belief: "OpponentBelief") -> Any:
    pbs = {p.category: p for p in belief.powers()}
    bb = pbs.get("Bloon")

    def ready(tick: int) -> bool:
        if bb is None or bb.uses_left <= 0:
            return False
        return bb.ready_in_lo <= (tick - belief.last_tick) * float(DT)

    return ready


def _evaluate(cp: Checkpoint, belief: "OpponentBelief", plan: BotPlan, state: "MatchState", executor: Any,
              tol_frac: float, sim_s: float, judge: Any = None, skip_unheld: bool = False) -> Checkpoint:
    """Smallest prefix of the plan that holds every rush of the checkpoint (forks on ``state``; with ``judge``,
    the judge's verdict on the prefix). Not even the whole plan holds: ``unheld``; with ``skip_unheld`` its
    reserve is 0 (no eco freeze for a defence that cannot buy the hold)."""
    from bloonsim.analysis.coverage import rush_job
    from bloonsim.analysis.sends import Rush
    from bloonsim.analysis._core import SendOrder
    from bloonsim.decision.executor import InlineExecutor, Rollout
    from bloonsim.match.snapshot import clone_state

    if not cp.rushes and judge is None:
        return replace(cp, held=True, needs=0, reserve=0.0)
    me = belief.me
    opp = 1 - me
    ex = executor or InlineExecutor()
    st = clone_state(state, drop_events=True)
    st.sides[opp].round.round = max(int(st.sides[opp].round.round), cp.round)  # the checkpoint's unlocks
    lives = int(state.players[me].lives)
    tol = min(1000, int(lives * tol_frac))
    rushes = [Rush(sends=(SendOrder(f.bloonset, f.camo, f.regrow),) * f.count, boost=f.boost, label=f.key)
              for f in cp.rushes]
    detail: list[str] = []

    def holds(k: int) -> bool:
        steps = plan.steps[:k]
        if judge is not None:
            ok, why = judge(cp, st, steps)
            detail.append(why)
            return bool(ok)
        acts = tuple((0, me, a) for s in steps for a in s.actions)
        cost = sum(s.cost for s in steps)
        rolls = [Rollout(job=rush_job(r, me, belief.gd, sim_s=sim_s, stop="first_leak", tolerance=tol, react=True,
                                      timed_ticks=acts, state=st, tag=f"cp{cp.round}:{r.label}:k{k}"),
                         cash=((me, cost),)) for r in rushes]
        res = ex.run(st, belief.gd, rolls)
        ok = all(not x.dead[me] and x.lives_lost[me] <= tol and x.resolved for x in res)
        detail.append(f"k{k}:" + ",".join(f"{r.label}:lost{x.lives_lost[me]}{':dead' if x.dead[me] else ''}"
                                          f"{'' if x.resolved else ':unres'}" for r, x in zip(rushes, res)))
        return ok

    n = len(plan.steps)
    if holds(0):
        return replace(cp, held=True, needs=0, reserve=0.0, detail=tuple(detail))
    if n == 0 or not holds(n):
        need = n + 1
        reserve = 0.0 if skip_unheld else sum(s.cost for s in plan.steps)
        return replace(cp, held=False, needs=need, reserve=reserve, detail=tuple(detail) + ("unheld",), unheld=True)
    lo, hi = 0, n  # holds(lo) False, holds(hi) True
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if holds(mid):
            hi = mid
        else:
            lo = mid
    return replace(cp, held=False, needs=hi, reserve=sum(s.cost for s in plan.steps[:hi]), detail=tuple(detail))
