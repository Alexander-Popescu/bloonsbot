"""Exact economy projection and two planners.

Engine rules used (``match.economy``, ``match.sends``; research/economy_and_rules.md §3):

* **Income** is paid in the INCOME phase of a tick, after that tick's actions: a float32 timer gains ``dt`` every
  tick and pays ``income x multiplier`` when it reaches ``GiveCashTimer`` (6 s), keeping the remainder.
  :func:`payout_ticks` replays that recurrence exactly, so payouts land on the engine's ticks (359, 719, ... from
  a zero timer). A payout at tick p can be spent from tick p + 1.
* **Sends** cost cash and change income at the moment of purchase (APPLY_ACTIONS); income is clamped to
  ``>= MinGiveCashAmount`` (and ``<= MaxGiveCashAmount`` when that is > 0) at every change.
* **Farms and the bank** pay through the engine itself: :func:`engine_inflows` forks the whole match (both
  players kept alive, bananas auto-collected per ``UnknownsConfig.assist_auto_collect``) and records every
  non-income cash change and income change by tick (banana collections, bank round-end income, sells, queued
  purchases). These are independent of eco sends, so they combine additively with a planned send schedule.
  The planners' default ``inflows="auto"`` runs that fork only when the player has such a source
  (:func:`has_engine_flows`); it costs a whole-match simulation of the horizon (the slowest part of a query).

Planners:

* :func:`max_cash_at`: the eco-send schedule that maximises cash at time T while cash never drops below a
  reserve (a constant or a function of time, e.g. the coverage reserve R(t) of the coverage invariant (doc removed 2026-11-06)). Greedy over the
  exact projection: at every decision tick it buys the send with the largest net gain by T that keeps every
  future cash point above the reserve and fits the receiver's 5-slot queue.
* :func:`max_cash_bound`: a true upper bound of the cash at T without a game state (divisible eco at the best eco
  per dollar, no queue limit: the relaxation's optimum is greedy and bounds every real plan); the opponent belief's
  checkpoint projections (``decision.checkpoints``) use it.
* :func:`latest_safe_buy`: the latest tick at which a defence step can still be bought before the earliest
  opponent rush the current board does not hold (found with ``analysis.weakness.search_cheapest``), given the
  eco plan; optionally verified by a fork that buys the step at that tick and receives the rush.
"""

from __future__ import annotations

import bisect
import dataclasses
import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Callable, Sequence

from bloonsim.analysis._core import as_state, get_gd, prepare_fork, secs_to_ticks, ticks_to_secs
from bloonsim.constants import DT, SEND_QUEUE_SIZE
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.analysis.sends import SendVariant
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.state import MatchState


# ------------------------------------------------------------------------------------------------------------------
# payout ticks (exact float32 recurrence of match.economy.process_income)
# ------------------------------------------------------------------------------------------------------------------

@lru_cache(maxsize=1024)
def _payout_offsets(timer: float, n_ticks: int, period: float) -> tuple[tuple[int, ...], float]:
    from bloonsim.analysis import _core

    if _core.FAST_PATHS and n_ticks > 0:
        return _TIMER_TRAJ.offsets(timer, n_ticks, period)
    return _payout_offsets_ref(timer, n_ticks, period)


def _payout_offsets_ref(timer: float, n_ticks: int, period: float) -> tuple[tuple[int, ...], float]:
    """The float32 income-timer recurrence of ``match.economy.process_income`` run ``n_ticks`` ticks from ``timer``:
    (offsets of the paying ticks, the timer after them). The reference of :class:`_TimerTrajectories`."""
    per = f32(period)
    t = f32(timer)
    out = []
    dt = DT
    for k in range(n_ticks):
        t = f32(t + dt)
        if t >= per:
            t = f32(t - per)
            out.append(k)
    return tuple(out), t


class _TimerTrajectories:
    """[dec-overhead] The income-timer recurrence is a pure function of the timer value (``t -> f32(t + dt)``, minus
    the period on a payout), so the timers a match produces lie on one trajectory: a decision 6 ticks after the last
    starts 6 steps further along it. Each trajectory is stored once (the value before every step and the steps that
    paid) and a query from a timer value found on it (searched forward from the last hit: decisions move forward)
    is a bisection instead of ``n_ticks`` float32 steps; a value on no stored trajectory starts a new one. Exact: the
    same recurrence, run once (a value found anywhere on a trajectory has that trajectory's future)."""

    MAX_VALUES = 1 << 19  # per trajectory (8 bytes each); a query beyond it restarts the trajectory at its value
    MAX_TRAJ = 6  # per period (least recently used dropped)
    WINDOW = 4096  # steps searched forward from a trajectory's last hit

    def __init__(self) -> None:
        #: period (float32) -> trajectories [values before each step (array 'd'), paying step indices, last hit]
        self._by_period: dict[float, list[list[Any]]] = {}

    def clear(self) -> None:
        self._by_period.clear()

    def _find(self, trajs: list[list[Any]], t: float) -> tuple[list[Any], int] | None:
        for k, tr in enumerate(trajs):
            vals, _, hint = tr
            try:
                j = vals.index(t, hint, min(len(vals), hint + self.WINDOW))  # C-speed scan
            except ValueError:
                continue
            tr[2] = j
            if k:
                trajs.insert(0, trajs.pop(k))
            return tr, j
        return None

    def offsets(self, timer: float, n_ticks: int, period: float) -> tuple[tuple[int, ...], float]:
        from array import array

        per = f32(period)
        t = f32(timer)
        trajs = self._by_period.setdefault(per, [])
        hit = self._find(trajs, t) if t == t else None  # NaN: never stored
        if hit is not None and hit[1] + n_ticks + 1 > self.MAX_VALUES:
            trajs.remove(hit[0])
            hit = None
        if hit is None:
            if n_ticks + 1 > self.MAX_VALUES or t != t:
                return _payout_offsets_ref(timer, n_ticks, period)
            tr = [array("d", [t]), [], 0]
            trajs.insert(0, tr)
            del trajs[self.MAX_TRAJ:]
            hit = (tr, 0)
        tr, i = hit
        vals, paid, _ = tr
        need = i + n_ticks + 1
        if len(vals) < need:
            dt = DT
            x = vals[-1]
            k = len(vals) - 1  # the step from vals[k]
            while k + 1 < need:
                x = f32(x + dt)
                if x >= per:
                    x = f32(x - per)
                    paid.append(k)
                vals.append(x)
                k += 1
        lo = bisect.bisect_left(paid, i)
        hi = bisect.bisect_left(paid, i + n_ticks)
        return tuple(s - i for s in paid[lo:hi]), float(vals[i + n_ticks])


_TIMER_TRAJ = _TimerTrajectories()


def payout_ticks(timer: float, start_tick: int, end_tick: int, *, period: float = 6.0) -> list[int]:
    """Absolute ticks in ``[start_tick, end_tick)`` whose INCOME phase pays, for an income timer equal to
    ``timer`` at the start of ``start_tick``."""
    n = max(0, int(end_tick) - int(start_tick))
    offs, _ = _payout_offsets(float(timer), n, float(period))
    return [start_tick + k for k in offs]


# ------------------------------------------------------------------------------------------------------------------
# the projection
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class EcoState:
    tick: int
    cash: float
    income: float
    income_timer: float
    multiplier: float
    min_income: float
    max_income: float
    period: float

    def clamp(self, income: float) -> float:
        income = max(income, self.min_income)
        if self.max_income > 0:
            income = min(income, self.max_income)
        return income


def eco_state(state: "MatchState", player: int, gd: "GameData | None" = None, *, cash: float | None = None,
              income: float | None = None) -> EcoState:
    ms = as_state(state)
    gd = get_gd(gd)
    p = ms.players[player]
    r = gd.rules
    return EcoState(tick=ms.tick, cash=float(p.cash if cash is None else cash),
                    income=float(p.income if income is None else income), income_timer=float(p.income_timer),
                    multiplier=float(p.income_multiplier), min_income=float(r.min_give_cash_amount),
                    max_income=float(r.max_give_cash_amount), period=float(r.give_cash_timer))


@dataclass(frozen=True, slots=True)
class EcoAction:
    """A purchase in APPLY_ACTIONS of ``tick``: pays ``cost`` (rejected, like the engine, if cash < cost) and adds
    ``eco`` to income."""

    tick: int
    cost: float = 0.0
    eco: float = 0.0
    label: str = ""


@dataclass(frozen=True, slots=True)
class Inflow:
    """Cash / income change during ``tick`` (after its actions, before its INCOME payout)."""

    tick: int
    cash: float = 0.0
    income_delta: float = 0.0
    label: str = ""


@dataclass(slots=True)
class Projection:
    start_tick: int
    end_tick: int  # exclusive
    cash_end: float
    income_end: float
    feasible: bool  # no action was unaffordable
    rejected: list[EcoAction]
    min_margin: float  # min over spend points of cash - reserve (inf without spends)
    min_margin_tick: int | None
    payouts: list[tuple[int, float]]  # (tick, amount)
    _ticks: list[int] = field(default_factory=list, repr=False)  # ticks after which cash changed
    _cash: list[float] = field(default_factory=list, repr=False)
    _income: list[float] = field(default_factory=list, repr=False)
    start_cash: float = 0.0
    start_income: float = 0.0

    def cash_at(self, tick: int) -> float:
        """Cash available in APPLY_ACTIONS of ``tick`` (after everything in earlier ticks)."""
        i = bisect.bisect_left(self._ticks, tick) - 1
        return self.start_cash if i < 0 else self._cash[i]

    def income_at(self, tick: int) -> float:
        i = bisect.bisect_left(self._ticks, tick) - 1
        return self.start_income if i < 0 else self._income[i]

    def cash_at_s(self, seconds: float) -> float:
        return self.cash_at(self.start_tick + secs_to_ticks(seconds))


def _reserve_fn(reserve: float | Callable[[float], float], start_tick: int) -> Callable[[int], float]:
    if callable(reserve):
        return lambda t: float(reserve(ticks_to_secs(t - start_tick)))
    r = float(reserve)
    return lambda t: r


def project(es: EcoState, end_tick: int, actions: Sequence[EcoAction] = (), inflows: Sequence[Inflow] = (), *,
            reserve: float | Callable[[float], float] = 0.0) -> Projection:
    """Cash and income from ``es.tick`` to ``end_tick`` (exclusive) under ``actions`` and ``inflows``."""
    pays = payout_ticks(es.income_timer, es.tick, end_tick, period=es.period)
    acts = sorted((a for a in actions if es.tick <= a.tick < end_tick), key=lambda a: a.tick)
    infl = sorted((f for f in inflows if es.tick <= f.tick < end_tick), key=lambda f: f.tick)
    ticks = sorted({a.tick for a in acts} | {f.tick for f in infl} | set(pays))
    res = _reserve_fn(reserve, es.tick)
    cash, income = es.cash, es.income
    ai = fi = 0
    pay_set = set(pays)
    out_t: list[int] = []
    out_c: list[float] = []
    out_i: list[float] = []
    rejected: list[EcoAction] = []
    paid: list[tuple[int, float]] = []
    min_margin, min_tick = float("inf"), None
    for t in ticks:
        spent = False
        while ai < len(acts) and acts[ai].tick == t:
            a = acts[ai]
            ai += 1
            if a.cost > 0 and not a.cost <= cash:
                rejected.append(a)
                continue
            cash -= a.cost
            income = es.clamp(income + a.eco)
            spent = spent or a.cost > 0
        if spent:
            m = cash - res(t)
            if m < min_margin:
                min_margin, min_tick = m, t
        while fi < len(infl) and infl[fi].tick == t:
            f = infl[fi]
            fi += 1
            cash += f.cash
            if f.income_delta:
                income = es.clamp(income + f.income_delta)
            if f.cash < 0:
                m = cash - res(t)
                if m < min_margin:
                    min_margin, min_tick = m, t
        if t in pay_set:
            amt = income * es.multiplier
            cash += amt
            paid.append((t, amt))
        out_t.append(t)
        out_c.append(cash)
        out_i.append(income)
    return Projection(start_tick=es.tick, end_tick=end_tick, cash_end=cash, income_end=income,
                      feasible=not rejected, rejected=rejected, min_margin=min_margin, min_margin_tick=min_tick,
                      payouts=paid, _ticks=out_t, _cash=out_c, _income=out_i, start_cash=es.cash,
                      start_income=es.income)


# ------------------------------------------------------------------------------------------------------------------
# engine inflows (farms, bank, queued purchases) from a fork
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class EngineInflows:
    player: int
    start_tick: int
    end_tick: int
    inflows: list[Inflow]
    payout_ticks: list[int]  # as the engine paid them (cross-check of payout_ticks)
    round_starts: list[tuple[int, int]]  # (tick, round)
    cash_end: float  # engine cash at end_tick (no planned actions)
    wall_s: float


_INFLOW_CACHE: dict[tuple, EngineInflows] = {}


def engine_inflows(state: "MatchState", player: int, horizon_s: float, gd: "GameData | None" = None, *,
                   auto_collect: bool = True, cache: bool = True) -> EngineInflows:
    """Fork the whole match, keep both players alive, run ``horizon_s`` seconds with no new actions and record
    every cash change that is not the income payout, every income change, the payout ticks and round starts."""
    from bloonsim.analysis._core import state_key
    from bloonsim.match.economy import CashSource
    from bloonsim.match.events import EventKind
    from bloonsim.match.match import Match

    ms0 = as_state(state)
    gd = get_gd(gd)
    key = (state_key(ms0), player, secs_to_ticks(horizon_s), auto_collect)
    if cache and key in _INFLOW_CACHE:
        return _INFLOW_CACHE[key]
    t0 = time.perf_counter()
    ms = prepare_fork(ms0, keep_alive=(0, 1))
    if auto_collect and not ms.config.unknowns.assist_auto_collect:
        ms.config = dataclasses.replace(ms.config,
                                        unknowns=dataclasses.replace(ms.config.unknowns, assist_auto_collect=True))
    m = Match.from_state(ms, gd)
    start = ms.tick
    m.step(secs_to_ticks(horizon_s))
    inflows: list[Inflow] = []
    pays: list[int] = []
    rounds: list[tuple[int, int]] = []
    for e in ms.events.events:
        if e.kind is EventKind.ROUND_STARTED:
            rounds.append((e.tick, int(e.data.get("round", -1))))
        if e.player != player:
            continue
        if e.kind is EventKind.INCOME_PAID:
            pays.append(e.tick)
        elif e.kind is EventKind.CASH_CHANGED and e.data.get("source") != CashSource.INCOME.value:
            inflows.append(Inflow(e.tick, cash=float(e.data["amount"]), label=str(e.data.get("source"))))
        elif e.kind is EventKind.INCOME_CHANGED:
            inflows.append(Inflow(e.tick, income_delta=float(e.data["delta"]), label="income"))
        elif e.kind in (EventKind.TOWER_PLACED, EventKind.TOWER_UPGRADED, EventKind.SEND_PURCHASED):
            inflows.append(Inflow(e.tick, cash=-float(e.data["cost"]), label=e.kind.value))
    out = EngineInflows(player=player, start_tick=start, end_tick=ms.tick, inflows=inflows, payout_ticks=pays,
                        round_starts=rounds, cash_end=float(ms.players[player].cash),
                        wall_s=time.perf_counter() - t0)
    if cache:
        _INFLOW_CACHE[key] = out
        while len(_INFLOW_CACHE) > 64:
            _INFLOW_CACHE.pop(next(iter(_INFLOW_CACHE)))
    return out


_ECON_TASKS = frozenset({"Collectable", "IncomeChange", "IncomeOverTime", "GrantCashPerPop", "GiveCashForLeaks"})


def has_engine_flows(state: "MatchState", player: int, gd: "GameData | None" = None) -> bool:
    """Whether ``player`` has any cash/income source besides the income timer: a tower whose weapons hold a
    Collectable / IncomeChange / cash task (farms, banks, engineer/heli/cobra pickups), a bank balance, or
    pending (already submitted) actions."""
    ms = as_state(state)
    gd = get_gd(gd)
    if any(sa.player == player for sa in ms.pending_actions):
        return True
    for t in ms.sides[player].towers.values():
        if getattr(t, "bank", None) is not None:
            return True
        try:
            weapons = gd.resolved(t.type_name, tuple(t.upgrade_seq)).weapons
        except Exception:  # noqa: BLE001 - unknown resolution: be safe and fork
            return True
        for w in weapons:
            if w is not None and any(x.type in _ECON_TASKS for x in w.walk()):
                return True
    return False


def resolve_inflows(state: "MatchState", player: int, horizon_s: float, gd: "GameData",
                    inflows: Sequence[Inflow] | str | None) -> list[Inflow]:
    """``"engine"``: :func:`engine_inflows`; ``"auto"``: the same only when :func:`has_engine_flows`, else none;
    ``None``: none; a sequence: as given."""
    if isinstance(inflows, str):
        if inflows == "auto":
            if not has_engine_flows(state, player, gd):
                return []
        elif inflows != "engine":
            raise ValueError(f"inflows must be 'engine', 'auto', None or a list, got {inflows!r}")
        return list(engine_inflows(state, player, horizon_s, gd).inflows)
    return list(inflows or ())


def project_state(state: "MatchState", player: int, horizon_s: float, gd: "GameData | None" = None, *,
                  actions: Sequence[EcoAction] = (), inflows: Sequence[Inflow] | str | None = "auto",
                  reserve: float | Callable[[float], float] = 0.0, cash: float | None = None,
                  income: float | None = None) -> Projection:
    """:func:`project` from a match state. ``inflows`` per :func:`resolve_inflows` (default "auto": farm/bank
    flows from an engine fork only when the player has such towers or pending actions)."""
    ms = as_state(state)
    gd = get_gd(gd)
    es = eco_state(ms, player, gd, cash=cash, income=income)
    end = es.tick + secs_to_ticks(horizon_s)
    return project(es, end, actions, resolve_inflows(ms, player, horizon_s, gd, inflows), reserve=reserve)


# ------------------------------------------------------------------------------------------------------------------
# planner 1: maximise cash at T subject to a reserve
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class EcoPlan:
    sends: list[tuple[int, str, float, float]]  # (tick, variant key, cost, eco)
    actions: list[EcoAction]
    projection: Projection
    baseline: Projection  # same inflows, no planned sends
    horizon_ticks: int
    wall_s: float

    @property
    def cash_end(self) -> float:
        return self.projection.cash_end

    @property
    def gain(self) -> float:
        return self.projection.cash_end - self.baseline.cash_end


def eco_variants(state: "MatchState", player: int, gd: "GameData") -> list["SendVariant"]:
    """Unlocked, eco-positive, unmodified sends (camo/regrow only cost more for the same eco)."""
    from bloonsim.analysis.sends import catalogue

    return [v for v in catalogue(state, player, gd, modifiers=((False, False),)) if v.eco > 0 and v.cost > 0]


def max_cash_at(state: "MatchState", player: int, horizon_s: float, gd: "GameData | None" = None, *,
                reserve: float | Callable[[float], float] = 0.0, variants: Sequence["SendVariant"] | None = None,
                inflows: Sequence[Inflow] | str | None = "auto", fixed: Sequence[EcoAction] = (),
                max_sends: int = 400, cash: float | None = None, income: float | None = None) -> EcoPlan:
    """Eco-send schedule maximising cash at ``horizon_s`` with cash >= ``reserve`` at every spend point.

    ``fixed`` are purchases already decided (defence steps), kept in the plan. Sends compete for the receiver's
    5-slot queue (current queue + in-flight sends included). The unlock state is the current round's."""
    from bloonsim.analysis.sends import sender_view

    t0 = time.perf_counter()
    ms = as_state(state)
    gd = get_gd(gd)
    es = eco_state(ms, player, gd, cash=cash, income=income)
    hz = es.tick + secs_to_ticks(horizon_s)
    flows = resolve_inflows(ms, player, horizon_s, gd, inflows)
    vs = list(variants) if variants is not None else eco_variants(ms, player, gd)
    view = sender_view(ms, player, gd)
    pops = list(view.queue_pops)
    pays = payout_ticks(es.income_timer, es.tick, hz, period=es.period)
    res = _reserve_fn(reserve, es.tick)
    actions: list[EcoAction] = list(fixed)
    sends: list[tuple[int, str, float, float]] = []
    base = project(es, hz, actions, flows, reserve=reserve)

    def n_payouts_from(t: int) -> int:
        return len(pays) - bisect.bisect_left(pays, t)

    def ok_with(extra: EcoAction) -> Projection | None:
        p = project(es, hz, actions + [extra], flows, reserve=reserve)
        if not p.feasible or p.min_margin < 0:
            return None
        return p

    # decision ticks: now, every tick after a payout / inflow / queue pop
    cur = base
    t = es.tick
    while t < hz and len(sends) < max_sends:
        room = SEND_QUEUE_SIZE - sum(1 for p in pops if p >= t + view.latency_ticks)  # the sender's mirror
        bought = False
        if room > 0:
            k = n_payouts_from(t)
            cands = []
            for v in vs:
                gain = v.eco * es.multiplier * k - v.cost
                if gain > 1e-9 and v.cost <= cur.cash_at(t) - res(t):
                    # largest gain; ties -> the send that frees the queue sooner, then the cheaper one
                    cands.append((-gain, v.occupancy_ticks, v.cost, v.key, v))
            cands.sort(key=lambda c: c[:4])
            for *_, v in cands:
                a = EcoAction(t, v.cost, v.eco, v.key)
                p = ok_with(a)
                if p is None:
                    continue
                actions.append(a)
                sends.append((t, v.key, v.cost, v.eco))
                deliver = t + view.latency_ticks
                start = max(deliver, (pops[-1] + 1) if pops else deliver)  # G4: arrival tick into an empty queue
                pops.append(start + v.occupancy_ticks - 1)
                cur = p
                bought = True
                break
        if bought:
            continue  # try another purchase in the same tick
        nxt = [p + 1 for p in pays if p >= t][:1]
        nxt += [f.tick + 1 for f in flows if f.tick >= t][:1]
        if room <= 0:
            nxt += [min(p for p in pops if p >= t + view.latency_ticks) + 1 - view.latency_ticks]
        t = max(t + 1, min(nxt)) if nxt else hz
    final = project(es, hz, actions, flows, reserve=reserve)
    return EcoPlan(sends=sends, actions=actions, projection=final, baseline=base, horizon_ticks=hz - es.tick,
                   wall_s=time.perf_counter() - t0)


# ------------------------------------------------------------------------------------------------------------------
# planner 1b: a true upper bound of the cash at T (no game state; for the opponent belief)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class CashBound:
    cash: float  # upper bound of the cash at end_tick
    income: float  # income at end_tick in that bounding plan
    invested: float  # dollars put into eco in the bounding plan
    stop_tick: int | None  # last tick at which investing still paid back (None: never)


def best_eco_ratio(variants: Sequence[Any], *, monkey_town: bool = False, gd: "GameData | None" = None) -> float:
    """The best eco per dollar over ``variants`` (``SendVariant``-like: ``cost``, ``eco``), Monkey Town's
    ``x (1 + MonkeyTownIncomeMultiplier)`` on positive eco when ``monkey_town``."""
    mt = 0.0
    if monkey_town:
        mt = float(get_gd(gd).rules.monkey_town_income_multiplier)
    best = 0.0
    for v in variants:
        if v.cost > 0 and v.eco > 0:
            best = max(best, v.eco * (1.0 + mt) / v.cost)
    return best


def max_cash_bound(cash: float, income: float, start_tick: int, end_tick: int, *, ratio: float,
                   income_timer: float = 0.0, payouts: Sequence[int] | None = None, period: float = 6.0,
                   inflows: Sequence[Inflow] = (), max_income: float = -1.0, multiplier: float = 1.0) -> CashBound:
    """An upper bound of the cash a player can hold at ``end_tick`` (APPLY_ACTIONS of that tick).

    Relaxation of the eco problem that only loosens it: eco sends are divisible, all at the best eco per dollar
    ``ratio`` (income added per $ spent), with no queue limit and no unlock delay. A dollar spent at tick t returns
    ``ratio x n(t) - 1`` dollars by T, ``n(t)`` = payouts in [t, T), independently of every other dollar, so the
    optimum of the relaxation spends every dollar the moment it arrives while ``ratio x n(t) > 1`` and nothing after:
    greedy is exact here, and the result bounds every real eco plan (cash never drops below what this plan holds at
    T). ``inflows`` are the other cash / income changes (farms, banks), already upper bounds. ``payouts``: the payout
    ticks (default: :func:`payout_ticks` from ``income_timer``)."""
    pays = list(payouts) if payouts is not None else payout_ticks(income_timer, start_tick, end_tick, period=period)
    pays = [p for p in pays if start_tick <= p < end_tick]
    infl = sorted((f for f in inflows if start_tick <= f.tick < end_tick), key=lambda f: f.tick)

    def n_from(t: int) -> int:
        return len(pays) - bisect.bisect_left(pays, t)

    def clamp(x: float) -> float:
        return min(x, max_income) if max_income > 0 else x

    c, inc = float(cash), float(income)
    invested = 0.0
    stop = None

    def invest(t: int) -> None:
        nonlocal c, inc, invested, stop
        if c > 0 and ratio * multiplier * n_from(t) > 1.0:
            inc = clamp(inc + ratio * c)
            invested += c
            c = 0.0
            stop = t

    invest(start_tick)
    events = sorted([(p, 1) for p in pays] + [(f.tick, 0) for f in infl])
    fi = 0
    for t, kind in events:
        if kind == 0:
            f = infl[fi]
            fi += 1
            c += f.cash
            if f.income_delta:
                inc = clamp(inc + f.income_delta)
        else:
            c += inc * multiplier
        invest(t + 1)  # spendable from the next tick
    return CashBound(cash=c, income=inc, invested=invested, stop_tick=stop)


# ------------------------------------------------------------------------------------------------------------------
# planner 2: the latest safe moment to buy a defence step
# ------------------------------------------------------------------------------------------------------------------

def step_cost(state: "MatchState", player: int, actions: Sequence["Action"], gd: "GameData | None" = None) -> float:
    """Price of PlaceTower / UpgradeTower actions (base or listed upgrade price x PriceModifier; village discounts
    at the tower position are included through ``match.match.tower_price``). Upgrades of the same tower in one
    step are priced tier by tier."""
    from bloonsim.match.actions import PlaceTower, UpgradeTower
    from bloonsim.match.match import tower_price

    ms = as_state(state)
    gd = get_gd(gd)
    total = 0.0
    tiers: dict[int, list[int]] = {}
    for a in actions:
        if isinstance(a, PlaceTower):
            total += tower_price(ms, gd, player, gd.towers[a.tower].base_cost, a.x, a.y)
        elif isinstance(a, UpgradeTower):
            t = ms.sides[player].towers[a.tower_id]
            cur = tiers.setdefault(a.tower_id, [t.upgrade_seq.count(0), t.upgrade_seq.count(1)])
            price = gd.towers[t.type_name].upgrade_prices[a.path][cur[a.path]]
            cur[a.path] += 1
            total += tower_price(ms, gd, player, price, t.x, t.y)
        else:
            raise TypeError(f"cannot price {type(a).__name__}; pass cost= explicitly")
    return total


@dataclass(slots=True)
class SafeBuyReport:
    """``status``:

    * "ok": ``latest_tick`` is the latest tick at which buying the step still holds every threat found (verified
      by forks when ``actions`` are given) and is affordable under the plan;
    * "late": affordable only after that deadline (buy at ``affordable_tick``, as soon as possible);
    * "insufficient": even bought at the first affordable tick, the step does not hold the threats;
    * "no_threat": no rush within the horizon breaks the current board (``latest_tick`` = horizon end);
    * "unaffordable": never affordable within the horizon.
    """

    status: str
    cost: float
    latest_tick: int | None
    latest_s: float | None  # seconds after the state
    threat_tick: int | None  # first purchase tick of the earliest rush the board does not hold
    threat_s: float | None
    threat_rush: str | None
    threat_first_leak_tick: int | None  # without the step
    affordable_tick: int | None  # first tick with cash >= cost under the plan
    verified_held: bool | None  # forks: step bought at latest_tick, then each threat -> all held?
    wall_s: float
    method: str = ""  # "forks" (binary search on the buy tick) | "deadline" (threat purchase tick - lead)
    threats: tuple[str, ...] = ()
    search: Any = None

    @property
    def recommended_tick(self) -> int | None:
        """``latest_tick`` when the step is safe in time, else the first affordable tick (buy ASAP)."""
        return self.latest_tick if self.latest_tick is not None else self.affordable_tick


def latest_safe_buy(state: "MatchState", side: int, *, actions: Sequence["Action"] = (), cost: float | None = None,
                    deadline_s: float | None = None, horizon_s: float = 60.0, sim_s: float = 30.0,
                    gd: "GameData | None" = None, plan: Sequence[EcoAction] = (),
                    inflows: Sequence[Inflow] | str | None = "auto", lead_s: float = 0.5,
                    opponent_cash: float | None = None, opponent_income: float | None = None,
                    workers: int | None = None, verify: bool = True, react: bool = True,
                    max_threats: int = 4, threat_set: str = "minimal") -> SafeBuyReport:
    """Latest tick to buy the defence step ``actions`` (cost ``cost``) on ``side``.

    Threats: the smallest breaking rush of every variant the opponent can buy within ``horizon_s`` (from its
    cash/income or the given upper bounds; ``weakness.search_cheapest(criterion="leak")``), the ``max_threats``
    earliest (``threat_set="all"`` adds the largest affordable rush of each breaking variant, so the step must
    hold the whole affordable range). With ``actions`` and ``verify``, the buy tick is binary-searched with forks (the step is submitted
    as our timed actions at tick t, then every threat is sent as planned): the latest t at which all threats are
    held, assuming that buying earlier is never worse. Without actions (or with ``deadline_s``) the deadline is
    the earliest threat purchase (or ``deadline_s``) minus ``lead_s``. In both cases the step must be affordable
    at t under the eco ``plan`` without making a later planned purchase unaffordable."""
    from bloonsim.analysis import weakness
    from bloonsim.analysis._core import BatchStats, ForkJob, run_jobs
    from bloonsim.analysis.coverage import rush_job

    t0 = time.perf_counter()
    ms = as_state(state)
    gd = get_gd(gd)
    c = float(cost) if cost is not None else step_cost(ms, side, actions, gd)
    es = eco_state(ms, side, gd)
    threat_tick = threat_leak = None
    threat_key = None
    search = None
    threats: list[Any] = []
    if deadline_s is None:
        search = weakness.search_cheapest(ms, 1 - side, criterion="leak", horizon_s=horizon_s, sim_s=sim_s, gd=gd,
                                          workers=workers, react=react, cash=opponent_cash,
                                          income=opponent_income, order="earliest")
        threats = sorted(search.winners, key=lambda p: (p.option.purchase_ticks[0], p.option.cost))[:max_threats]
        if threat_set == "all":
            # also the largest rush of every variant that broke the board
            seen = {p.option.key for p in threats}
            big: dict[tuple[str, bool], Any] = {}
            for p in search.probes:
                k = (p.option.variant, p.option.rush.boost)
                if p.success and (k not in big or p.option.count > big[k].option.count):
                    big[k] = p
            threats += [p for p in big.values() if p.option.key not in seen]
        elif threat_set != "minimal":
            raise ValueError(f"threat_set must be 'minimal' or 'all', got {threat_set!r}")
        if search.best is not None:
            found = search.best
            threat_tick = found.option.purchase_ticks[0] if found.option.purchase_ticks else es.tick
            threat_key = found.option.key
            threat_leak = found.result.first_leak_tick[side]
    else:
        threat_tick = es.tick + secs_to_ticks(deadline_s)
    end = max(threat_tick if threat_tick is not None else 0, es.tick + secs_to_ticks(horizon_s)) + 1
    flows = resolve_inflows(ms, side, ticks_to_secs(end - es.tick), gd, inflows)
    proj = project(es, end, plan, flows)

    def affordable(t: int) -> bool:
        if proj.cash_at(t) < c:
            return False
        return project(es, end, list(plan) + [EcoAction(t, c, 0.0, "step")], flows).feasible

    cand_ticks = sorted({es.tick} | {t + 1 for t in proj._ticks if t + 1 < end})
    afford = next((t for t in cand_ticks if affordable(t)), None)
    latest = None
    verified = None
    method = "deadline"
    if threat_tick is None:
        status = "no_threat"
        latest = end - 1 if affordable(end - 1) else None
        if latest is None:
            status = "unaffordable"
    elif actions and verify and threats and afford is not None:
        method = "forks"
        st = BatchStats()

        def jobs_at(t: int) -> list[ForkJob]:
            return [rush_job(p.option, side, gd, sim_s=sim_s, stop="first_leak", react=react, state=ms,
                             timed_ticks=tuple((t - es.tick, side, a) for a in actions)) for p in threats]

        def held_batch(ts: list[int]) -> list[bool]:
            jobs = [j for t in ts for j in jobs_at(t)]
            res = run_jobs(ms, gd, jobs, workers=workers, stats=st)
            k = len(threats)
            return [all(r.lives_lost[side] == 0 and not r.dead[side] for r in res[i * k:(i + 1) * k])
                    for i in range(len(ts))]

        # the step must be bought before the threat's first leak (without it)
        leak_ticks = [p.result.first_leak_tick[side] for p in threats if p.result.first_leak_tick[side] is not None]
        hi = (min(leak_ticks) if leak_ticks else end - 1)
        lo = afford
        if lo > hi or not held_batch([lo])[0]:
            status = "insufficient" if lo <= hi else "late"
        else:
            # k-ary search for the last tick that still holds (one parallel batch per round)
            from bloonsim.analysis._core import default_workers

            k = max(1, min(16, default_workers(1 << 16) if workers is None else workers))
            while hi - lo > 1:
                pts = sorted({lo + (hi - lo) * (i + 1) // (k + 1) for i in range(k)} - {lo})
                pts = [p for p in pts if lo < p <= hi] or [hi]
                ok = held_batch(pts)
                new_lo, new_hi = lo, hi
                for p, o in zip(pts, ok):
                    if o:
                        new_lo = max(new_lo, p)
                    else:
                        new_hi = min(new_hi, p - 1)
                        break
                if new_lo == lo and new_hi == hi:
                    break
                lo, hi = new_lo, max(new_lo, new_hi)
            if hi > lo and held_batch([hi])[0]:
                lo = hi
            # cash (and plan feasibility) only change at event ticks: fall back to the last affordable one
            latest = lo if affordable(lo) else max((t for t in cand_ticks if afford <= t <= lo and affordable(t)),
                                                   default=None)
            status = "ok" if latest is not None else "late"
            verified = True if status == "ok" else None
    else:
        limit = threat_tick - secs_to_ticks(lead_s)
        for t in sorted((x for x in cand_ticks + [limit] if es.tick <= x <= limit), reverse=True):
            if affordable(t):
                latest = t
                break
        status = "ok" if latest is not None else ("unaffordable" if afford is None else "late")
    return SafeBuyReport(status=status, cost=c, latest_tick=latest,
                         latest_s=ticks_to_secs(latest - es.tick) if latest is not None else None,
                         threat_tick=threat_tick,
                         threat_s=ticks_to_secs(threat_tick - es.tick) if threat_tick is not None else None,
                         threat_rush=threat_key, threat_first_leak_tick=threat_leak, affordable_tick=afford,
                         verified_held=verified, wall_s=time.perf_counter() - t0, method=method,
                         threats=tuple(p.option.key for p in threats), search=search)
