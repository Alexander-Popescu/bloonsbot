"""The OffenceLab: keeps the RUSH table current (``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.3, T5).

**Rows.** :meth:`OffenceLab.refresh` enumerates every rush we could send now (``rush.enumerate.enumerate_rushes``,
from the complete dump down) with the funding tiers of our ECO row (:func:`funding_from_eco`: L0 cash, L1 + the
farm sells, L1b + the banks (withdrawn, then sold), L2:k + the first k defence sells in the ECO row's order) and
submits one :class:`~.scheduler.LabJob` per spec. A row (:class:`RushRowSpec`, ``to_row()`` the plain dict the store
keeps) carries:

* ``key`` (``RushSpec.key``), ``kind`` "rush", ``base_tick`` (the state the forks started from), ``spec``
  (``RushSpec.to_dict()``), ``cost``, ``funding_tier``, ``funding_amount``, ``sells`` (the towers the funding sells:
  the shortest prefix of the tier's sell order whose proceeds cover ``cost - cash``);
* ``eco_delta`` = ``economy.eco_table.eco_delta(ours, spend=cost, sells=sells)`` at the +3 payout horizon (the
  forward economy the cash and the sold towers give up; the sends' own income change is the separate
  ``eco_income_delta`` = -``eco_cost`` x (3 x income multiplier + P_rem at the +3 round), the ECO row's income term,
  which ``eco_delta`` leaves to the caller by contract);
* ``p_kill``: the weighted mean over the branches of P(his real death | the branch fork's excess bin)
  (``Calibration.p_kill``, his strongest tower's family discount, as ``search.evaluate.kill_probs``), with
  evaluate's two rules: a rush no weighted branch drains a life from beyond the hold fork's loss kills nothing (0),
  and when every weighted branch kills (excess >= 0) the rush-level ``kill_all`` row at their smallest excess replaces
  the mean; ``p_kill_worst``: the minimum per-branch value (the instant responder included; never above ``p_kill``;
  the ``kill_all`` value itself when that row applies, since it is keyed on the worst branch's excess);
* ``e_his_lives_lost``: the weighted mean of his lives lost (his real lives at the fork start less his real lives at
  its end, so capped at his lives), ``e_his_lives_lost_net`` the same less the hold fork's loss;
  ``e_his_forced_spend``: the weighted mean of max(0, spend - the hold's spend), spend = the growth of his non-eco
  towers' invested dollars + the drop of his eco towers' sell-back (``SideRead.def_value`` / ``sell``; the raw cash
  delta is not used because a rush fork runs past H to T_clear and collects income the hold fork does not);
* ``first_leak_tick``: the earliest first leak on his field over the weighted branches;
* ``branches``: per branch {key, weight, latency, his_lives_lost, excess, death_frac, his_spend, p_kill,
  leak_tick, truncated, error}; ``confidence``: {forks (branches returned and not truncated), calibration_n (the
  smallest kill-table bin count behind a weighted branch), truncated (branches the tick cap cut), staleness_ticks
  (scheduler tick at compute - base_tick)}; ``boundary``: ``|p_kill - 0.5| < 0.1``;
* ``rank`` (the store's ``top(n)`` sorts by it, higher first) = ``p_kill x e_his_lives_lost + 1e-7 x eco_delta``:
  his lives a kill-weighted rush takes, the forward economy it costs as the tie-break (``|1e-7 x eco_delta| <
  0.01`` for any spend under $100,000, so it never overturns a difference of a hundredth of a kill-weighted life);
* ``hold`` {his_lives_lost, his_spend} and ``notes``.

**Branches** (on HIS field, a fresh ``fork.forker.make_forker`` per refresh, ``run_plan(unbounded=True)``: his lives
raised so the fork reads the excess leak; our sells stamped at the base tick, our sends at the plan's purchase ticks,
the Bloon Boost at its tick): for every type of ``belief.support()`` x ``latency_draws`` ((q, weight), default q 0.1
/ 0.5 / 0.9 at 0.25 / 0.5 / 0.25), his side driven by ``policy_factory`` (``opponent.policy.make_policy``: latency
q, spend 1 - q, armed at the rush's first spawn, threat class = the spec's family, MOAB-class "Blimp"), as
``search.evaluate.branches_for``'s belief branches (with q 0.9 in place of the seeded u draw, so a row is a pure
function of the state); ``instant`` (``include_instant_responder``): his instant best response, a
``opponent.instant.ReactionPolicy`` with zero delay armed with his whole monotone catalogue (powers, abilities, tiers,
eco sells funding tiers: his cash + his sells at zero latency, the p_inf branch), weight ``instant_weight`` (0.1,
evaluate's ``P_INF_LOW``); ``none`` (``include_no_reaction``): an unarmed policy (he does nothing), weight
``no_reaction_weight`` (0: an upper bound reported in the branch list, never in the means). The belief branches
share the rest of the mass (type weight x draw weight). Weights are renormalised over the branches that returned
without error.

**Hold reference.** One hold fork per refresh on his field (no sends, no policy), cached per (base tick, his board
signature): forced spend and the net drain are measured against what he spends / loses anyway. It is its own LabJob
(``HOLD_KEY``, priority :data:`HOLD_PRIORITY`, no table row); on a pool every row's jobs also carry the hold job (the
session runs one fork per key, so the first row to finish has it); in process the hold job runs first.

**Scheduling.** Every spec's ``deps_signature`` = (his board signature (``lab.answers.board_signature``), his cash in
$50 steps, his lives, our funding amount in send-price steps (``floor(amount / (cost / count))``: a price step
crossed), the round, his belief support ids); a submitted job whose signature differs from its stored row's is dirty.
Priority = the scheduler's policy (dirty > never computed > overdue > near P(kill) 0.5 > stale) plus a dominance
bonus inside its tier (:data:`DOMINANCE_STEP` x 2 for the full-count plain dump of a (tier, family), x 1 for its
fractions, 0 for the twins: human spacing, boosted, bait), clamped below the next tier. Specs no longer enumerated
are forgotten and their rows dropped. :func:`rows_for_core` is the core adapter's (T7) read.

Measured 2026-11-07 (``tests/lab/test_offence.py::test_full_refresh_two_workers_timing``): the synthetic r13 board
(Park, his light defence, our $4,050 and two farms), one full refresh with the default branches (3 support types x 3
draws + instant + none = 11 forks a row) on a 2-worker ``ForkPool``: **400 rows** (the enumeration's budget, every
tier and family, boost and bait twins included), 4,400 forks in **24.8 s** wall (179 forks/s, ~11 ms a fork per
worker; enumeration + submit 0.19 s), row latency (dispatch -> row published) mean 61 ms, p95 85 ms. Linear in the
workers that is ~6 s on 8 (not measured). In process (the unit tests) a row of 11 forks takes ~0.1 s.

Calibration note (measured on the same board): the packaged table's r11-15 band caps P(kill) at 0.3125 per branch and
its ``kill_all`` row at 0.4795 (0.2043 at an excess of 0-10), so no r13 row reaches 0.5 under it, whatever the forks
say: the full-cash regrow-Yellow dump that kills in every branch reads p_kill 0.2043.
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from bloonsim.lab.common import calibrated_kill, normalised, strongest_defence_type, weighted_mean
from bloonsim.lab.scheduler import LabJob
from bloonsim.lab.store import Row, TableStore, freeze

#: the default latency draws of the belief branches: (q, draw weight)
LATENCY_DRAWS: tuple[tuple[float, float], ...] = ((0.1, 0.25), (0.5, 0.5), (0.9, 0.25))
#: the instant responder's weight (``search.evaluate.P_INF_LOW``: the p_inf worst case)
INSTANT_WEIGHT = 0.1
#: the reaction kinds the instant responder arms (his whole monotone catalogue plus emergency buys)
INSTANT_KINDS = frozenset({"power", "ability", "upgrades", "sell_buy", "buy"})
#: the hold job's key and priority (above every policy tier: it runs first)
HOLD_KEY = "__hold__"
HOLD_PRIORITY = 9.0
#: the dominance bonus per step inside a priority tier (2 steps at most: below the 0.1 gap of the tiers' tops)
DOMINANCE_STEP = 0.03
#: item 10: the rounds of income a send's bound counts before the value's tail (the line horizon, two rounds)
BOUND_ROUNDS = 2.0
#: |p_kill - 0.5| below this is a decision-boundary row
BOUNDARY_BAND = 0.1
#: the eco_delta tie-break factor of ``rank``
RANK_ECO = 1e-7
#: the send families the defender types' latency cells call "Blimp"
MOAB_FAMILIES = frozenset({"MOAB", "BFB", "ZOMG"})


# ------------------------------------------------------------------------------------------------------------------
# funding from the ECO row
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Funding:
    """The funding tiers of our ECO row (:func:`funding_from_eco`): ``tiers`` for ``enumerate_rushes``; per tier
    name the sell order ``(tower id, proceeds, is_bank)`` the tier draws on, in order; ``cash`` = L0."""

    tiers: Any
    cash: float
    orders: Mapping[str, tuple[tuple[int, float, bool], ...]]

    def sells_for(self, tier: str, cost: float) -> tuple[tuple[int, float, bool], ...]:
        """The shortest prefix of ``tier``'s sell order whose proceeds cover ``cost - cash``."""
        need = float(cost) - float(self.cash)
        out: list[tuple[int, float, bool]] = []
        got = 0.0
        for item in self.orders.get(tier, ()):
            if got >= need - 1e-6:
                break
            out.append(item)
            got += float(item[1])
        return tuple(out)


def funding_from_eco(row: Any) -> Funding:
    """L0 / L1 / L1b / L2:k of our ECO row (``EcoRow``): L1 = cash + the non-bank eco towers' sell values (the ECO
    row's ``eco_sell_order``), L1b = L1 + each bank's withdrawable balance and sell value, L2:k = L1b + the first k
    defence towers' sell values (the row's ``defence`` order, least coverage loss first)."""
    from bloonsim.rush.enumerate import FundingTiers

    cash = float(row.liquid_l0)
    farms = {int(f.tower_id): f for f in row.farms}
    banks = {int(b.tower_id): b for b in row.banks}
    order = [int(t) for t in row.eco_sell_order if int(t) in farms]
    order += [t for t in sorted(farms) if t not in order]

    def proceeds(t: int) -> float:
        return float(farms[t].sell_value) + (float(banks[t].withdrawable) if t in banks else 0.0)

    f_items = tuple((t, proceeds(t), False) for t in order if not farms[t].is_bank)
    b_items = tuple((t, proceeds(t), True) for t in order if farms[t].is_bank)
    d_items = tuple((int(d.tower_id), float(d.sell_value), False) for d in row.defence)
    l1 = cash + sum(x[1] for x in f_items)
    l1b = l1 + sum(x[1] for x in b_items)
    l2: list[tuple[int, float]] = []
    acc = l1b
    for tid, v, _b in d_items:
        acc += v
        l2.append((tid, acc))
    orders: dict[str, tuple[tuple[int, float, bool], ...]] = {"L0": (), "L1": f_items, "L1b": f_items + b_items}
    for k in range(len(d_items)):
        orders[f"L2:{k + 1}"] = f_items + b_items + d_items[:k + 1]
    tiers = FundingTiers(L0=cash, L1=l1 if f_items else None, L1b=l1b if b_items else None, L2=tuple(l2))
    return Funding(tiers=tiers, cash=cash, orders=orders)


def sell_actions(sells: Sequence[tuple[int, float, bool]], tick: int) -> list[tuple[int, Any]]:
    """(tick, action) of a funding: a bank withdrawn, then sold; every sale at ``tick``."""
    from bloonsim.match.actions import SellTower, WithdrawBank

    out: list[tuple[int, Any]] = []
    for tid, _v, is_bank in sells:
        if is_bank:
            out.append((int(tick), WithdrawBank(int(tid))))
        out.append((int(tick), SellTower(int(tid))))
    return out


def income_delta_value(row: Any, d_income: float, gd: Any) -> float:
    """The ECO row's forward-economy change at +3 payouts of an income change ``d_income`` per payout from now:
    ``d_income`` x (3 x income multiplier + P_rem at the +3 round), the row's own income term."""
    if not d_income:
        return 0.0
    from bloonsim.search.value import remaining

    imult = float(getattr(row, "income_multiplier", 1.0) or 1.0)
    try:
        rnd = int(row.horizon_rounds[2])
        p_rem = float(remaining(max(1, rnd), gd)[1])
    except Exception:  # noqa: BLE001 - a stand-in row: the three payouts alone
        p_rem = 0.0
    return float(d_income) * (3.0 * imult + p_rem)


# ------------------------------------------------------------------------------------------------------------------
# the row
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class RushRowSpec:
    """One RUSH table row (module docstring); ``to_row()`` is the plain dict the store keeps."""

    key: str
    base_tick: int
    spec: Mapping[str, Any]
    cost: float
    funding_tier: str
    funding_amount: float
    sells: tuple[int, ...]
    eco_delta: float
    eco_income_delta: float
    p_kill: float
    p_kill_worst: float
    e_his_lives_lost: float
    e_his_lives_lost_net: float
    e_his_forced_spend: float
    first_leak_tick: int | None
    branches: tuple[Mapping[str, Any], ...]
    confidence: Mapping[str, Any]
    boundary: bool
    rank: float
    his_lives: int
    hold: Mapping[str, Any]
    family: str = ""
    family_key: str = ""
    count: int = 0
    fraction: float = 1.0
    spacing: str = ""
    boost: str = "none"
    bait: bool = False
    rbe: int = 0
    notes: tuple[str, ...] = ()
    kind: str = "rush"

    def to_row(self) -> dict[str, Any]:
        return {"key": self.key, "kind": self.kind, "base_tick": int(self.base_tick), "spec": dict(self.spec),
                "cost": float(self.cost), "funding_tier": self.funding_tier,
                "funding_amount": float(self.funding_amount), "sells": [int(x) for x in self.sells],
                "eco_delta": float(self.eco_delta), "eco_income_delta": float(self.eco_income_delta),
                "p_kill": float(self.p_kill), "p_kill_worst": float(self.p_kill_worst),
                "e_his_lives_lost": float(self.e_his_lives_lost),
                "e_his_lives_lost_net": float(self.e_his_lives_lost_net),
                "e_his_forced_spend": float(self.e_his_forced_spend), "first_leak_tick": self.first_leak_tick,
                "branches": [dict(b) for b in self.branches], "confidence": dict(self.confidence),
                "boundary": bool(self.boundary), "rank": float(self.rank), "his_lives": int(self.his_lives),
                "hold": dict(self.hold), "family": self.family, "family_key": self.family_key,
                "count": int(self.count), "fraction": float(self.fraction), "spacing": self.spacing,
                "boost": self.boost, "bait": bool(self.bait), "rbe": int(self.rbe), "notes": list(self.notes)}


def rank_of(p_kill: float, e_lives: float, eco_delta: float) -> float:
    """``p_kill x e_his_lives_lost + RANK_ECO x eco_delta`` (module docstring)."""
    return float(p_kill) * float(e_lives) + RANK_ECO * float(eco_delta)


def threat_class(family: str) -> str:
    """The defender types' latency class of a send family (MOAB-class sends are "Blimp")."""
    return "Blimp" if str(family) in MOAB_FAMILIES else str(family)


def dominance(spec: Any) -> int:
    """2: the full-count plain dump (allout, no boost, no bait) of its (tier, family); 1: its fractions; 0: twins."""
    main = spec.boost == "none" and not spec.bait and spec.spacing == "allout"
    if not main:
        return 0
    return 2 if float(spec.fraction) >= 1.0 - 1e-9 else 1


def his_signature(state: Any, him: int) -> tuple:
    """His board (``lab.answers.board_signature``), his cash in $50 steps and his lives."""
    from bloonsim.lab.answers import board_signature

    pl = state.players[int(him)]
    return (board_signature(state, int(him)), int(math.floor(float(pl.cash) / 50.0)), int(pl.lives))


# ------------------------------------------------------------------------------------------------------------------
# one refresh's base
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Branch:
    key: str
    weight: float
    latency: int
    policy: Any
    type_name: str | None = None


@dataclass
class _Base:
    """The state one refresh forks from (shared by its jobs): the forker on his field, the reads at the start, the
    lazily built policy inputs."""

    state: Any
    me: int
    tick: int
    H: int
    forker: Any
    rnd: int
    band: int
    his0: int
    h0: Any
    his_sig: tuple
    support: tuple[tuple[str, float], ...]
    types: Mapping[str, Any]
    dfam: str | None
    his_loadout: tuple[str, ...]
    eco: Any
    funding: Funding
    hold_key: tuple
    lock: threading.Lock = field(default_factory=threading.Lock)
    _menu: Any = None
    _instant: Any = None
    _instant_done: bool = False

    @property
    def him(self) -> int:
        return 1 - int(self.me)


@dataclass(frozen=True)
class HoldRead:
    lost: int
    spend: float
    error: str = ""


# ------------------------------------------------------------------------------------------------------------------
# the lab
# ------------------------------------------------------------------------------------------------------------------

class OffenceLab:
    """Keeps the RUSH table current (module docstring). ``belief_fn(state, me, tick)`` -> his belief (an
    ``opponent.belief.Belief``: ``support()`` and ``types``); ``policy_factory`` = ``opponent.policy.make_policy``'s
    signature; ``calibration`` default ``search.calibration.Calibration.load()``; ``tick_cap``: every fork's tick cap
    (None: none); ``priors``: the policies' book (``make_policy(priors=)``)."""

    def __init__(self, gd: Any, store: TableStore, scheduler: Any, *, belief_fn: Callable[..., Any],
                 policy_factory: Callable[..., Any] | None = None, calibration: Any = None,
                 latency_draws: Sequence[tuple[float, float]] = LATENCY_DRAWS, include_instant_responder: bool = True,
                 include_no_reaction: bool = True, instant_weight: float = INSTANT_WEIGHT,
                 no_reaction_weight: float = 0.0, max_rows: int = 400, tick_cap: int | None = None,
                 priors: Any = None, hold_cache: int = 4) -> None:
        if policy_factory is None:
            from bloonsim.opponent.policy import make_policy as policy_factory  # noqa: N813
        if calibration is None:
            from bloonsim.search.calibration import Calibration

            calibration = Calibration.load()
        self.gd = gd
        self.store = store
        self.scheduler = scheduler
        self.belief_fn = belief_fn
        self.policy_factory = policy_factory
        self.calibration = calibration
        self.latency_draws = tuple((float(q), float(w)) for q, w in latency_draws)
        self.include_instant = bool(include_instant_responder)
        self.include_none = bool(include_no_reaction)
        self.instant_weight = max(0.0, float(instant_weight)) if self.include_instant else 0.0
        self.none_weight = max(0.0, float(no_reaction_weight)) if self.include_none else 0.0
        self.max_rows = int(max_rows)
        self.tick_cap = None if tick_cap is None else max(1, int(tick_cap))
        self.priors = priors
        self._holds: "OrderedDict[tuple, HoldRead]" = OrderedDict()
        self._hold_cache = max(1, int(hold_cache))
        self._lock = threading.Lock()
        self.base: _Base | None = None
        self.keys: tuple[str, ...] = ()
        self.specs: dict[str, Any] = {}
        self.refreshes = 0

    # ---- the refresh ----
    def refresh(self, state: Any, me: int, tick: int, eco_rows: Any = None, *, powers: Any = None,
                his_boost_ready: bool | None = None, only: Callable[[Any], bool] | None = None,
                round: int | None = None) -> dict[str, Any]:  # noqa: A002
        """Enumerate our rushes on ``state`` (``eco_rows``: (ours, his) EcoRows or ours; None: computed), submit one
        job per spec (``only``: a predicate over the RushSpecs, e.g. a test's subset) and the hold job; specs no
        longer enumerated are forgotten and their rows dropped. Returns counts."""
        from bloonsim.rush.enumerate import enumerate_rushes

        me = int(me)
        tick = int(tick)
        t0 = time.perf_counter()
        if getattr(self.scheduler, "tick_fn", None) is None and hasattr(self.scheduler, "set_tick"):
            self.scheduler.set_tick(tick)
        base = self._base(state, me, tick, eco_rows)
        t_base = time.perf_counter()
        specs = enumerate_rushes(state, me, self.gd, base.funding.tiers, powers=powers,
                                 his_boost_ready=his_boost_ready, max_specs=self.max_rows, round=round)
        t_enum = time.perf_counter()
        if only is not None:
            specs = [s for s in specs if only(s)]
        with self._lock:
            self.base = base
            old = set(self.keys)
            self.keys = tuple(s.key for s in specs)
            self.specs = {s.key: s for s in specs}
            self.refreshes += 1
        new = set(self.keys)
        gone = sorted(old - new)
        for k in gone:
            self.scheduler.forget("rush", k)
        if gone:
            self.store.publish(lambda d: d.retain("rush", lambda r: r["kind"] != "rush" or r["key"] in new),
                               tick=tick)
        if base.hold_key not in self._holds:
            self.scheduler.submit(self._hold_job(base))
        snap = self.store.latest()
        now = self.scheduler.now_tick() if hasattr(self.scheduler, "now_tick") else tick
        n_dirty = 0
        ub = self._send_bounds(state, me, specs) if bool(getattr(self, "bound_order", False)) else None
        for s in specs:
            deps = self.deps_signature(base, s)
            row = snap.row("rush", s.key)
            dirty = row is not None and row.get("deps_signature") != freeze(deps)
            n_dirty += int(dirty)
            self.scheduler.submit(self._job(base, s, deps, self._priority(row, now, dirty, s,
                                                                          None if ub is None else ub.get(s.key))))
        t_end = time.perf_counter()
        return {"specs": len(specs), "dirty": n_dirty, "dropped": len(gone), "base_tick": tick,
                "base_s": float(f"{t_base - t0:.4f}"), "enumerate_s": float(f"{t_enum - t_base:.4f}"),
                "submit_s": float(f"{t_end - t_enum:.4f}")}

    def deps_signature(self, base: _Base, spec: Any) -> tuple:
        """(his board signature, our funding in send-price steps, the round, his belief support ids)."""
        unit = float(spec.cost) / max(1, int(spec.count))
        steps = int(math.floor(float(spec.funding_amount) / unit + 1e-9)) if unit > 0 else 0
        return (base.his_sig, (spec.funding_tier, steps), int(base.rnd), tuple(n for n, _w in base.support))

    def _send_bounds(self, state: Any, me: int, specs: Sequence[Any]) -> dict[str, float]:
        """Follow-up item 10 (design §3.2 for sends): each spec's bound, scaled to [0, 1] over the specs: the most it
        can take from him (``LV`` of his lives at the lives its RBE could take) plus the income per payout it adds over
        the payouts of the line horizon and the tail (``value``'s defaults; :data:`BOUND_ROUNDS`), less its price."""
        from bloonsim.decision_core import value as VAL
        from bloonsim.economy import ledger as L

        vp = getattr(self, "value_params", None) or VAL.ValueParams()
        try:
            his = int(state.players[1 - int(me)].lives)
            rnd = int(getattr(state.round, "current", 1) or 1)
            ppr = VAL.payouts_per_round(self.gd, float(L.round_ticks(self.gd, max(1, rnd))))
            mult = float(getattr(state.players[int(me)], "income_multiplier", 1.0) or 1.0)
        except Exception:  # noqa: BLE001 - a stand-in state: no bound order
            return {}
        tail = float(VAL.by_round(vp.fw_tail_rounds_by_round, rnd, 0.0) or 0.0)
        raw = {}
        for s in specs:
            take = VAL.lives_value(his, rnd, vp) - VAL.lives_value(max(0, his - int(s.rbe)), rnd, vp)
            raw[s.key] = take - float(s.eco_cost) * mult * ppr * (BOUND_ROUNDS + tail) - float(s.cost)
        if not raw:
            return {}
        lo, hi = min(raw.values()), max(raw.values())
        return {k: (0.5 if hi - lo < 1e-9 else (v - lo) / (hi - lo)) for k, v in raw.items()}

    def _priority(self, row: Any, now: int, dirty: bool, spec: Any, ub: float | None = None) -> float:
        sch = self.scheduler
        if hasattr(sch, "priority_for"):
            p = float(sch.priority_for(row, now, dirty))
        else:
            from bloonsim.lab.scheduler import priority_for

            p = float(priority_for(row, now, dirty))
        top = math.floor(p) + 0.9999
        if ub is not None:
            # item 10: inside its priority tier a spec goes by its bound (highest first), not by its dominance class
            return min(top, p + 2.0 * DOMINANCE_STEP * float(ub))
        return min(top, p + DOMINANCE_STEP * dominance(spec))

    def _base(self, state: Any, me: int, tick: int, eco_rows: Any) -> _Base:
        from bloonsim.economy.eco_table import EcoRow, eco_row
        from bloonsim.fork.forker import make_forker
        from bloonsim.opponent.types import band_of
        from bloonsim.search.horizon import horizon
        from bloonsim.search.value import features_at

        gd = self.gd
        him = 1 - me
        ours = eco_rows
        if isinstance(eco_rows, (tuple, list)):
            ours = eco_rows[0]
        if ours is None or not isinstance(ours, EcoRow):
            ours = eco_row(state, me, gd)
        H = int(horizon(state, me, gd, tick))
        try:
            his_loadout = tuple(state.config.loadouts[him].towers)
        except (AttributeError, IndexError):
            his_loadout = ()
        ex = getattr(self.scheduler, "executor", None)
        fk = make_forker(state, him, gd, sim_s=max(1, H - tick) / 60.0, executor=ex, his_loadout=his_loadout, me=me)
        belief = self.belief_fn(state, me, tick)
        support = tuple((str(n), float(w)) for n, w in belief.support())
        types = dict(getattr(belief, "types", {}) or {})
        rnd = int(state.round.current)
        sig = his_signature(state, him)
        return _Base(state=state, me=me, tick=tick, H=H, forker=fk, rnd=rnd, band=int(band_of(rnd)),
                     his0=int(state.players[him].lives), h0=features_at(state, him, gd), his_sig=sig,
                     support=support, types=types, dfam=strongest_defence_type(state, him, gd),
                     his_loadout=his_loadout, eco=ours, funding=funding_from_eco(ours), hold_key=(tick, sig))

    # ---- branches ----
    def _menu(self, base: _Base) -> Any:
        with base.lock:
            if base._menu is None:
                from bloonsim.opponent.policy import menu_for

                base._menu = menu_for(base.state, base.him, self.gd, loadout=base.his_loadout, priors=self.priors)
            return base._menu

    def _instant(self, base: _Base) -> Any:
        """His instant best responder: a zero-delay ReactionPolicy armed with his monotone catalogue (None: none)."""
        with base.lock:
            if not base._instant_done:
                base._instant_done = True
                from bloonsim.opponent.instant import ReactionConfig, ReactionPolicy, reaction_catalogue

                cfg = ReactionConfig(delay_ticks=0, min_rbe=1.0)
                pol = ReactionPolicy(self.gd, base.him, cfg)
                cat = reaction_catalogue(base.state, self.gd, base.him, cfg)
                joint = tuple(r for r in cat if r.kind in INSTANT_KINDS)
                if joint:
                    pol.arm(joint, from_tick=int(base.tick))
                    base._instant = pol
            return base._instant

    def branches(self, base: _Base, spec: Any) -> tuple[list[Branch], list[str]]:
        """The spec's branches (module docstring) and notes on the ones left out."""
        notes: list[str] = []
        cls = threat_class(spec.family)
        fs = getattr(spec.plan, "first_spawn_tick", None)
        rush_tick = int(fs) if fs is not None else None
        bel_mass = max(0.0, 1.0 - self.instant_weight - self.none_weight)
        out: list[Branch] = []
        for name, w in base.support:
            dt = base.types.get(name)
            for q, dw in self.latency_draws:
                key = f"type:{name}@q{q:g}"
                if dt is None:
                    notes.append(f"{key}: no such type")
                    continue
                try:
                    pol = self.policy_factory(dt, base.state, base.him, self.gd, band=base.band, cls=cls,
                                              u_latency=float(q), u_spend=1.0 - float(q), tick0=int(base.tick),
                                              loadout=base.his_loadout, priors=self.priors, rush_tick=rush_tick,
                                              menu=self._menu(base))
                except Exception as e:  # noqa: BLE001 - one type without a script: that branch is left out
                    notes.append(f"{key}: {type(e).__name__}: {e}"[:160])
                    continue
                lat = int(getattr(pol, "latency_ticks", 0) or 0)
                out.append(Branch(key, bel_mass * float(w) * float(dw), lat, pol, str(name)))
        if self.include_instant:
            try:
                pol = self._instant(base)
            except Exception as e:  # noqa: BLE001
                pol = None
                notes.append(f"instant: {type(e).__name__}: {e}"[:160])
            if pol is not None:
                out.append(Branch("instant", self.instant_weight, 0, pol, "instant"))
            else:
                notes.append("instant: no reaction in his catalogue")
        if self.include_none:
            from bloonsim.opponent.instant import ReactionPolicy

            out.append(Branch("none", self.none_weight, 0, ReactionPolicy(self.gd, base.him), "none"))
        return out, notes

    def _fork_job(self, base: _Base, spec: Any, b: Branch) -> Any:
        sells = base.funding.sells_for(spec.funding_tier, spec.cost)
        ours = sell_actions(sells, base.tick)
        return base.forker.plan_job(ours, spec.plan, (), int(base.H), f"{spec.key}|{b.key}", 0, me=base.me,
                                    policy=b.policy, unbounded=True, tick_cap=self.tick_cap)

    def _hold_fork(self, base: _Base) -> Any:
        return base.forker.plan_job((), None, (), int(base.H), "hold", 0, me=base.me, unbounded=True,
                                    tick_cap=self.tick_cap)

    def _hold_job(self, base: _Base) -> LabJob:
        def build() -> Any:
            return base.forker, [self._hold_fork(base)]

        def on_result(recs: Any) -> None:
            for r in recs if isinstance(recs, list) else [recs]:
                self._note_hold(base, r)
            return None

        return LabJob("rush", HOLD_KEY, base.hold_key, HOLD_PRIORITY, build, on_result, forker=base.forker,
                      base_tick=int(base.tick), kind="hold")

    def _note_hold(self, base: _Base, rec: Any) -> None:
        if getattr(rec, "set_key", "") != "hold" or base.hold_key in self._holds:
            return
        if getattr(rec, "verdict", "") == "error" or getattr(rec, "his", None) is None:
            hr = HoldRead(0, 0.0, error=str(getattr(rec, "error", "") or "fork error")[:160])
        else:
            hr = HoldRead(max(0, int(base.his0) - int(rec.his.lives)), self._spend(base, rec.his))
        with self._lock:
            self._holds[base.hold_key] = hr
            while len(self._holds) > self._hold_cache:
                self._holds.popitem(last=False)

    def hold(self, base: _Base | None = None) -> HoldRead | None:
        b = base or self.base
        return None if b is None else self._holds.get(b.hold_key)

    @staticmethod
    def _spend(base: _Base, his: Any) -> float:
        h0 = base.h0
        return (max(0.0, float(getattr(his, "def_value", 0.0)) - float(getattr(h0, "def_value", 0.0)))
                + max(0.0, float(getattr(h0, "sell", 0.0)) - float(getattr(his, "sell", 0.0))))

    def _job(self, base: _Base, spec: Any, deps: tuple, priority: float) -> LabJob:
        with_hold = bool(getattr(getattr(self.scheduler, "executor", None), "workers", 0))
        holder: dict[str, Any] = {}

        def build() -> Any:
            brs, notes = self.branches(base, spec)
            holder["branches"], holder["notes"] = brs, notes
            jobs = [self._fork_job(base, spec, b) for b in brs]
            if with_hold and base.hold_key not in self._holds:
                jobs.append(self._hold_fork(base))
            return base.forker, jobs

        def on_result(recs: Any) -> dict[str, Any]:
            recs = recs if isinstance(recs, list) else [recs]
            for r in recs:
                self._note_hold(base, r)
            brs = holder.get("branches")
            notes = list(holder.get("notes") or ())
            if brs is None:
                brs, notes = self.branches(base, spec)
            return self.row_from(base, spec, brs, recs, notes).to_row()

        return LabJob("rush", spec.key, deps, priority, build, on_result, forker=base.forker,
                      base_tick=int(base.tick), kind="rush")

    # ---- records -> the row ----
    def row_from(self, base: _Base, spec: Any, brs: Sequence[Branch], recs: Sequence[Any],
                 notes: Sequence[str] = ()) -> RushRowSpec:
        """The row of ``spec`` from its branch records (module docstring)."""
        from bloonsim.economy.eco_table import eco_delta

        by_key = {str(getattr(r, "set_key", "")): r for r in recs}
        his0 = int(base.his0)
        calib = self.calibration
        hold = self._holds.get(base.hold_key)
        notes = list(notes)
        if hold is None:
            notes.append("no hold reference: forced spend and drain gross")
        elif hold.error:
            notes.append(f"hold fork error: {hold.error}")
        hold_lost = hold.lost if hold is not None and not hold.error else 0
        hold_spend = hold.spend if hold is not None and not hold.error else 0.0
        rows: list[dict[str, Any]] = []
        ok: list[bool] = []
        for b in brs:
            rec = by_key.get(f"{spec.key}|{b.key}")
            d: dict[str, Any] = {"key": b.key, "weight": float(b.weight), "latency": int(b.latency),
                                 "his_lives_lost": None, "excess": None, "death_frac": None, "his_spend": None,
                                 "p_kill": None, "leak_tick": None, "truncated": False, "error": ""}
            err = ""
            if rec is None:
                err = "no record"
            elif getattr(rec, "verdict", "") == "error" or getattr(rec, "his", None) is None:
                err = str(getattr(rec, "error", "") or getattr(rec, "note", "") or "fork error")[:160]
            if err:
                d["error"] = err
                rows.append(d)
                ok.append(False)
                continue
            lost = max(0, his0 - int(rec.his.lives))
            ex = rec.excess if getattr(rec, "excess", None) is not None else lost - his0
            pk, n = calibrated_kill(calib, base.rnd, float(ex), his_lives=his0, family=spec.family,
                                    defender_family=base.dfam)
            d.update(his_lives_lost=int(lost), excess=int(ex), death_frac=getattr(rec, "death_frac", None),
                     his_spend=round(self._spend(base, rec.his), 2), p_kill=round(float(pk), 6),
                     leak_tick=getattr(rec, "leak_tick", None), truncated=bool(getattr(rec, "truncated", False)),
                     calibration_n=int(n))
            rows.append(d)
            ok.append(True)
        w = normalised([d["weight"] for d in rows], ok)
        for d, x in zip(rows, w):
            d["weight_norm"] = round(float(x), 6)
        live = [(d, x) for d, x in zip(rows, w) if x > 0]
        valid = [d for d, k in zip(rows, ok) if k]
        if live:
            p_kill = weighted_mean((d["p_kill"] for d, _ in live), (x for _, x in live))
            p_worst = min(float(d["p_kill"]) for d in valid)
            e_lost = weighted_mean((d["his_lives_lost"] for d, _ in live), (x for _, x in live))
            e_spend = weighted_mean((max(0.0, float(d["his_spend"]) - hold_spend) for d, _ in live),
                                    (x for _, x in live))
            if not any(int(d["his_lives_lost"]) > hold_lost for d, _ in live):
                # search.evaluate.verdict_of: a send no branch drains a life from (beyond the hold) kills nothing
                p_kill = p_worst = 0.0
                notes.append("no branch drains a life beyond the hold: p_kill 0")
            elif all(ok[i] for i, d in enumerate(rows) if d["weight"] > 0):
                mins = min(int(d["excess"]) for d, _ in live)
                if mins >= 0:
                    pa = calib.p_kill_all(int(base.rnd), mins, base.dfam)
                    if pa is not None:
                        # the rush-level row is keyed on the smallest excess: it is the worst branch's value too
                        p_kill = p_worst = float(pa)
                        notes.append(f"every branch kills: kill_all at excess {mins}")
            p_worst = min(p_worst, p_kill)
            leaks = [int(d["leak_tick"]) for d, _ in live if d["leak_tick"] is not None]
            first_leak = min(leaks) if leaks else None
            cal_n = min(int(d.get("calibration_n", 0)) for d, _ in live)
        else:
            p_kill = p_worst = e_lost = e_spend = 0.0
            first_leak, cal_n = None, 0
            notes.append("no weighted branch returned")
        n_trunc = sum(1 for d in rows if d["truncated"])
        forks = sum(1 for d, k in zip(rows, ok) if k and not d["truncated"])
        now = self.scheduler.now_tick() if hasattr(self.scheduler, "now_tick") else int(base.tick)
        sells = base.funding.sells_for(spec.funding_tier, spec.cost)
        sell_ids = tuple(int(t) for t, _v, _b in sells)
        try:
            ed = float(eco_delta(base.eco, spend=float(spec.cost), sells=sell_ids, horizon_payouts=3))
        except KeyError as e:
            ed = -float(spec.cost)
            notes.append(f"eco_delta: {e}")
        ei = income_delta_value(base.eco, -float(spec.eco_cost), self.gd)
        conf = {"forks": int(forks), "calibration_n": int(cal_n), "truncated": int(n_trunc),
                "staleness_ticks": max(0, int(now) - int(base.tick)), "branches": len(rows)}
        return RushRowSpec(
            key=spec.key, base_tick=int(base.tick), spec=spec.to_dict(), cost=float(spec.cost),
            funding_tier=spec.funding_tier, funding_amount=float(spec.funding_amount), sells=sell_ids,
            eco_delta=round(ed, 4), eco_income_delta=round(ei, 4), p_kill=round(float(p_kill), 6),
            p_kill_worst=round(float(p_worst), 6), e_his_lives_lost=round(float(e_lost), 4),
            e_his_lives_lost_net=round(max(0.0, float(e_lost) - hold_lost), 4),
            e_his_forced_spend=round(float(e_spend), 2), first_leak_tick=first_leak, branches=tuple(rows),
            confidence=conf, boundary=abs(float(p_kill) - 0.5) < BOUNDARY_BAND,
            rank=round(rank_of(p_kill, e_lost, ed), 9), his_lives=his0,
            hold={"his_lives_lost": int(hold_lost), "his_spend": round(float(hold_spend), 2),
                  "known": hold is not None and not hold.error},
            family=spec.family, family_key=spec.family_key, count=int(spec.count), fraction=float(spec.fraction),
            spacing=spec.spacing, boost=spec.boost, bait=bool(spec.bait), rbe=int(spec.rbe), notes=tuple(notes))


def rows_for_core(store: TableStore, *, min_confidence_forks: int = 3, max_staleness_ticks: int = 600,
                  now_tick: int | None = None) -> list[Row]:
    """The RUSH rows the core may act on: kind "rush", at least ``min_confidence_forks`` branches returned (not
    truncated), at most ``max_staleness_ticks`` older than ``now_tick`` (default the snapshot's published tick),
    by ``rank`` descending (ties by key)."""
    snap = store.latest()
    rows = [r for r in snap.rows("rush") if r.get("kind") == "rush"]
    if now_tick is None:
        now_tick = snap.published_tick if snap.published_tick is not None else max(
            (int(r["base_tick"]) for r in rows), default=0)
    out = []
    for r in rows:
        c = r.get("confidence")
        forks = int(c.get("forks", 0)) if isinstance(c, Mapping) else 0
        if forks < int(min_confidence_forks):
            continue
        if int(now_tick) - int(r["base_tick"]) > int(max_staleness_ticks):
            continue
        out.append(r)
    return sorted(out, key=lambda r: (-float(r.get("rank", -math.inf)), repr(r["key"])))


__all__ = ["BOUNDARY_BAND", "Branch", "DOMINANCE_STEP", "Funding", "HOLD_KEY", "HOLD_PRIORITY", "INSTANT_KINDS",
           "INSTANT_WEIGHT", "LATENCY_DRAWS", "OffenceLab", "RushRowSpec", "dominance",
           "funding_from_eco", "his_signature", "income_delta_value", "rank_of", "rows_for_core", "sell_actions",
           "threat_class"]
