"""Opponent belief: what the opponent can have, from the Observation only (roadmap B2 / B4b).

:class:`OpponentBelief` keeps **intervals**, not estimates, so that the threat and kill finders reason about the
worst case honestly:

* **cash** ``[lo, hi]``: the exact income model (payouts on the shared 6 s timer, income x 1.0) applied to the
  facts a player sees, each with its own uncertainty:

  - towers on the visible board: placements and upgrades cost the listed price (``roundf`` to multiples of 5);
    with ``n`` Monkey Villages on their board the price may be discounted down to ``x 0.9^n`` (lower end), sells
    refund ``trunc(f32(spent x SellPriceModifier))`` of that range;
  - sends: inferred from the bloons that appear on our track (:mod:`.sendinfer`): price and eco interval over the
    candidate bloonsets, and a purchase window, so the eco of every payout since the earliest possible purchase is
    credited to ``hi`` and since the latest possible purchase to ``lo`` (exact retroactive credit);
  - sends not seen yet (queued behind the spawning head or in flight, at most 5 - the head): their eco can only
    exceed their price after ~25 payouts, so ``hi`` adds ``max(0, eco x k - cost)`` for the ``k`` payouts since the
    earliest possible purchase (usually 0), and ``lo`` subtracts their largest possible price (cash stays >= 0);
  - farms: ``hi`` credits each round's bananas (``MaxShots x MoneyRange x MoneyMultiplier`` at the round start, or
    at the placement / upgrade for the rest of the round), ``lo`` assumes none are collected;
  - banks (BananaFarm x/3+): deposits, interest and withdrawals are not visible. Per bank, ``X_hi`` bounds all the
    money it ever produced (withdrawn + balance): deposits uncapped (a withdrawal frees room under MaxMoney) and
    interest ``min(balance, MaxMoney) x (InterestMultiplier - 1)`` at each round start. Cash = ledger + withdrawn
    <= ledger + sum ``X_hi``: the bank is in ``hi``, never in ``lo``. The bank's IncomeChange (+30 / +80 per round
    start) goes into the income interval (``lo`` only after the bank has seen one round start);
  - cash or income shown by the HUD or the memory reader (``VisibilityConfig`` EXACT) replace the interval; the cash
    is aged by the ticks since it was shown plus ``latency_s`` (:meth:`OpponentBelief.measured_cash`).

* **eco rule** (for :mod:`.bounds`): the waves seen are also grouped by ``reactions.RushDetector`` (the replay
  dataset's gap rule); :meth:`OpponentBelief.eco_rule` gives the latest eco send that does not spend a bank and
  :meth:`OpponentBelief.payouts_since_eco_send` the banking statistic.

* **income** ``[lo, hi]``: start income, the eco of the inferred sends, bank IncomeChange, clamped like the engine.
* **powers**: the loadout (Boosts Only: ``RulesInfo.forced_powers``; free choice: the powers seen so far plus unknown
  slots), uses left and the ready time ``[lo, hi]`` from the activation banners and the tracker rules (initial
  ``MaxCooldown x 0.5``, float32 ``elapsed += dt``, reset on use; ``lo`` uses MinCooldown when a Cobra on their
  board may reduce cooldowns).
* **late start** (G4_PLAN §3.1, FEATURE_QUEUE §6): a belief whose first Observation is at or after the first payout
  tick (a mid-match attach, a planted position) has not seen the history the ledger needs; it starts at cash
  ``[0, hi]`` and income ``[min, hi]`` from :func:`late_start_bounds` (the reachable range at that tick), credits
  the visible farms and banks for the rounds before, and counts the banking statistic from that tick
  (:meth:`OpponentBelief.payouts_observed`). A belief first updated earlier is unchanged.
* **staleness**: ``latency_s`` (``UnknownsConfig.network_latency_s``, 0 in the simulator today) is how old our view
  of their board is; with a positive latency ``hi`` also covers towers sold within that window.

The test ``tests/opponent/test_belief.py`` plays headless matches and checks the true cash against the interval at
every income tick for a bank user, a farm user and a pure-eco opponent.

:func:`build_belief` is the in-simulator shortcut that turns the true ``MatchState`` into a simulatable belief state
(a scrubbed clone): the opponent's cash becomes the cash model's value (``SearchConfig.cash_bound``,
:mod:`.bounds`: the lenient estimate by default, the upper bound with "worst_case") and its income the belief's upper
bound, their bank balances are zeroed
(they are inside the cash bound), their pending actions, power trackers and lives come from what was observed, and
of the sends against us only what a player sees is kept: the wave spawning on our track (and the whole queue when
``opponent_send_queue`` is visible).
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.constants import DT, NET_TICK_INTERVAL_S
from bloonsim.f32 import f32

#: the most a shown opponent cash can be old under the memory feed (one CGameNetTickMessage period), in ticks
NET_SYNC_TICKS = int(math.ceil(NET_TICK_INTERVAL_S / float(DT) - 1e-9))

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.behaviour.config import SearchConfig
    from bloonsim.match.observation import Observation
    from bloonsim.match.state import MatchState


# ------------------------------------------------------------------------------------------------------------------
# small value types
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Bound:
    lo: float
    hi: float

    @property
    def width(self) -> float:
        return self.hi - self.lo

    def contains(self, x: float, eps: float = 1e-6) -> bool:
        return self.lo - eps <= x <= self.hi + eps


@dataclass(frozen=True, slots=True)
class PowerBelief:
    power: str
    category: str
    uses_left: int
    used_ticks: tuple[int, ...]
    ready_in_lo: float  # seconds (0 = ready), earliest
    ready_in_hi: float  # latest
    active: bool  # its effect may still be running (last use within its duration)
    certain: bool  # known to be in their loadout (Boosts Only or seen)

    @property
    def available(self) -> bool:
        """It may be usable now."""
        return self.uses_left > 0 and self.ready_in_lo <= 0.0


@dataclass(slots=True)
class _Econ:
    """Per-round economy of one tower configuration (upper bounds unless stated)."""

    banana_round_hi: float = 0.0  # collectable cash per round (all collected)
    bank_deposit_hi: float = 0.0  # bank deposits per round
    bank_cap: float = 0.0
    bank_mult: float = 1.0
    income_lo: float = 0.0  # IncomeChange per round start
    income_hi: float = 0.0
    rate_hi: float = 0.0  # collectables without a per-round cap ($ / s, heuristic)
    unmodelled: bool = False

    @property
    def any(self) -> bool:
        return bool(self.banana_round_hi or self.bank_deposit_hi or self.inc_hi or self.rate_hi)


@dataclass(slots=True)
class _Tower:
    type_name: str
    p1: int
    p2: int
    spent_lo: float
    spent_hi: float
    econ: _Econ
    credited_banana: float = 0.0  # this round
    credited_bank: float = 0.0  # this round
    round_starts_seen: int = 0
    x_hi: float = 0.0  # bank: money produced (withdrawn + balance), upper bound


_ECON_CACHE: dict[tuple[int, str, int, int, int], _Econ] = {}


def tower_econ(gd: "GameData", type_name: str, p1: int, p2: int, round_index: int = 0) -> _Econ:
    """Economy bounds of a tower (canonical purchase order: path 1 tiers first)."""
    key = (id(gd), type_name, int(p1), int(p2), int(round_index))
    hit = _ECON_CACHE.get(key)
    if hit is not None:
        return hit
    e = _Econ()
    try:
        rt = gd.resolved(type_name, (0,) * int(p1) + (1,) * int(p2))
    except Exception:  # noqa: BLE001 - illegal / unknown combination: no economy
        _ECON_CACHE[key] = e
        return e
    cim = float(getattr(gd.rules, "collectable_income_mul", 1.0) or 1.0)
    bim = float(getattr(gd.rules, "bonus_income_mul", 1.0) or 1.0)
    for w in rt.weapons:
        if w is None:
            continue
        shots = w.params.get("MaxShots")
        for t in w.walk():
            p = t.params
            if t.type == "Collectable":
                mr = p.get("MoneyRange") or [0, 0]
                inc = p.get("MoneyRangeIncreasePerRound") or [0, 0]
                try:
                    hi = (max(float(mr[0]), float(mr[-1])) + round_index * max(float(inc[0]), float(inc[-1]))) * cim
                except (TypeError, ValueError, IndexError):
                    hi = 0.0
                if p.get("Bank"):
                    e.bank_deposit_hi += hi * float(shots or 0)
                    e.bank_cap = float(w.params.get("MaxMoney", 0.0) or 0.0)
                    e.bank_mult = float(w.params.get("InterestMultiplier", 1.0) or 1.0)
                    continue
                mult = float(p.get("MoneyMultiplier", 1.0) or 1.0)
                manual = float(p.get("BonusMultiplierForManualCollection", 0.0) or 0.0)
                value = hi * mult * max(1.0, manual if manual > 0 else 1.0)
                if shots:
                    e.banana_round_hi += value * float(shots)
                elif value > 0:
                    cd = float(w.params.get("CooldownTime", 0.0) or 0.0)
                    e.rate_hi += value / max(cd, 1.0)
                    e.unmodelled = e.unmodelled or cd < 1.0
                elif p.get("GivesCashWhenExpired"):
                    e.unmodelled = True  # value set elsewhere (trap contents): not bounded here
            elif t.type == "IncomeChange":
                mr = p.get("MoneyRange") or [0, 0]
                try:
                    lo, hi = sorted((float(mr[0]), float(mr[-1])))
                except (TypeError, ValueError, IndexError):
                    lo = hi = 0.0
                e.income_lo += lo * bim
                e.income_hi += hi * bim
            elif t.type in ("IncomeOverTime", "GrantCashPerPop", "GiveCashForLeaks"):
                e.unmodelled = True
    _ECON_CACHE[key] = e
    return e


def _round5(p: float) -> float:
    v = f32(p / f32(5.0))
    r = float(math.floor(v + 0.5)) if v >= 0.0 else -float(math.floor(-v + 0.5))
    return float(int(f32(r * f32(5.0))))


def price_bounds(gd: "GameData", type_name: str, p1a: int, p2a: int, p1b: int, p2b: int, *, new: bool,
                 villages: int = 0) -> tuple[float, float]:
    """(lo, hi) of buying ``type_name`` (``new``) and/or upgrading it from (p1a, p2a) to (p1b, p2b)
    (``match.match.tower_price``: buy price not ``roundf``-ed before the modifiers, upgrade price is; result to
    multiples of 5; up to ``villages`` x 0.9 discount for the lower end)."""
    tdef = gd.towers.get(type_name)
    if tdef is None:
        return 0.0, 0.0
    pm = f32(float(gd.rules.price_modifier))
    disc = 0.9 ** max(0, int(villages))
    items: list[tuple[float, bool]] = []
    if new:
        items.append((float(tdef.base_cost), False))
    for path, (a, b) in enumerate(((p1a, p1b), (p2a, p2b))):
        prices = tdef.upgrade_prices[path]
        for tier in range(a, min(b, len(prices))):
            items.append((float(prices[tier]), True))
    lo = hi = 0.0
    for base, is_upgrade in items:
        p = f32(f32(base) * pm)
        if is_upgrade:
            p = float(math.floor(p + 0.5))
        hi += _round5(p)
        lo += _round5(f32(p * disc)) if villages else _round5(p)
    return lo, hi


def _refund(spent: float, gd: "GameData") -> float:
    return float(math.trunc(f32(f32(float(spent)) * f32(float(gd.rules.sell_price_modifier)))))


# ------------------------------------------------------------------------------------------------------------------
# the belief
# ------------------------------------------------------------------------------------------------------------------

class OpponentBelief:
    """Interval belief about the opponent, updated from each :class:`Observation` (see the module docstring).

    Drop-in for the old ``decision.opponent.OpponentModel`` (now ``economy.opponent_ledger``) (``update``, ``cash_hi``, ``income_hi``,
    ``income_est``, ``lives``, ``activations``, ``power_state``, ``audit``, ``error_summary``)."""

    def __init__(self, gd: "GameData", me: int, *, map_name: str | None = None, map_side: str | None = None,
                 latency_s: float = 0.0, queue_visible: bool = False, opponent_powers: tuple[str, ...] | None = None
                 ) -> None:
        from bloonsim.analysis.eco import payout_ticks
        from bloonsim.opponent.sendinfer import SendInference

        self.gd = gd
        self.me = me
        r = gd.rules
        self.latency_s = float(latency_s)
        self.latency_ticks = int(math.ceil(self.latency_s / float(DT) - 1e-9)) if self.latency_s > 0 else 0
        self.queue_visible = bool(queue_visible)
        self.sends = SendInference(gd, me, map_name=map_name, map_side=map_side, latency_ticks=self.latency_ticks)
        self.payouts = payout_ticks(0.0, 0, 60 * 3600 * 2, period=float(r.give_cash_timer))
        self.min_income = float(r.min_give_cash_amount)
        self.max_income = float(r.max_give_cash_amount)
        self.ledger_lo = self.ledger_hi = float(r.initial_cash)
        self.inc_lo = self.inc_hi = float(r.initial_income)
        self.towers: dict[int, _Tower] = {}
        self.sold_x_hi = 0.0
        self.rate_hi_accrued = 0.0
        self.unmodelled_towers: set[str] = set()
        self.last_tick = 0
        self.round = 0
        self._paid_until = 0  # payouts at ticks < this have been applied
        self._applied_waves: set[int] = set()
        self._round_events: list[tuple[int, int]] = []
        self.lives: int | None = None
        self.activations: list[tuple[int, str]] = []
        self.cash_seen: float | None = None
        self.cash_seen_tick: int | None = None  # the observation tick of ``cash_seen`` (its age: now - this + latency)
        self.income_seen: float | None = None
        # clusters of the waves seen on our track: RushDetector's grouping (opponent/instant.py, the replay dataset's
        # RUSH_* gap rule), fed with every observation; each entry is the detector's cluster list (first tick, end
        # tick, bloonset, cost, rbe) per wave
        from bloonsim.opponent.instant import RushDetector

        self._rush = RushDetector(gd, mode="rush")
        self.rush_clusters: list[list[Any]] = []
        self._wave_ctx: dict[int, tuple[float, float, int]] = {}  # wave index -> (cash hi, income, round) before it
        self._eco_state: dict[tuple[float, float, int], list[Any]] = {}  # eco rule progress per parameter set
        forced = tuple(r.forced_powers)
        self.loadout_known = bool(forced) or opponent_powers is not None
        self.loadout: tuple[str, ...] = forced if forced else tuple(opponent_powers or ())
        self.cobra = False
        self.villages = 0
        self.samples: list[tuple[int, float, float, float]] = []  # audit: (tick, lo, hi, true)
        self.errors: list[tuple[int, float, float, float, float]] = []  # OpponentModel-compatible diagnostics
        # late start (G4_PLAN §3.1): a belief first updated at or after the first payout tick has missed facts the
        # ledger needs, so it starts from the reachable range at that tick (:meth:`_start_late`)
        self.late_start = False
        self.history_from_tick = 0  # the first tick this belief watched (0: from the match start)
        self._updated = False
        self._late_board = False  # the first board of a late start credits the rounds before it

    @property
    def opp(self) -> int:
        return 1 - self.me

    # ------------------------------------------------------------------ update
    def update(self, obs: "Observation", ms: Any = None) -> None:  # noqa: ARG002 - ``ms`` kept for the old API
        """Advance to ``obs.tick`` (the state after tick ``obs.tick - 1``). Reads only the Observation."""
        #: bumped on every update (the only mutation): memos of derived values key on it (``bounds.live_estimate``)
        self._version = getattr(self, "_version", 0) + 1
        opp = self.opp
        if obs.opponent.lives is not None:
            self.lives = int(obs.opponent.lives)
        for e in obs.events:
            k = e.kind.value
            if k == "power_activated" and e.player == opp:
                key = (int(e.tick), str(e.data.get("power", "")))
                if key[1] and key not in self.activations:
                    self.activations.append(key)
                    if not self.loadout_known and key[1] not in self.loadout:
                        self.loadout = self.loadout + (key[1],)
            elif k == "round_started":
                self._round_events.append((int(e.tick), int(e.data.get("round", -1))))
        towers = obs.opponent_board.towers
        if towers is not None:
            self.cobra = any(t.type_name == "CobraMonkey" for t in towers)
            self.villages = sum(1 for t in towers if t.type_name == "MonkeyVillage")
        # 0. the first update: at or after the first payout tick the history before it is unknown (late start)
        first = not self._updated
        self._updated = True
        if first and self.payouts and obs.tick >= self.payouts[0]:
            self._start_late(obs)
        # 1. round starts and payouts up to obs.tick (exclusive), in tick order; a round start precedes the
        #    payout of its tick (ROUND_START_TIMERS runs before INCOME)
        self._advance(obs.tick)
        # 2. sends seen on our track (and their clusters, for the cash model's eco rule)
        #    (M6, 2026-10-31: a head of unknown first tick, an interval spawn modifier, is a wave too: the detector
        #    resolves it, and reads every other observation without a wave to keep that tracking current)
        if any(e[5] or int(e[0]) < 0 for e in obs.own_field_sends):
            self._rush.observe(obs, self.income().lo)  # the player's RushDetector threshold convention (income lo)
            cl = self._rush.cluster
            if cl and (not self.rush_clusters or self.rush_clusters[-1] is not cl):
                self.rush_clusters.append(cl)
        else:
            self._rush.observe(obs)  # no wave: only the interval-head tracking moves (no cluster change)
        self.sends.update(obs)
        ctx = None
        for w in self.sends.waves:
            if w.closed and w.index not in self._applied_waves:
                if ctx is None:  # what they could hold just before these waves (the eco rule's bank-up size)
                    inc = self.income()
                    ctx = (float(self.cash().hi), 0.5 * float(inc.lo + inc.hi), int(self.round))
                self._wave_ctx[w.index] = ctx
                self._apply_wave(w)
                self._applied_waves.add(w.index)
        # 3. the visible board
        if towers is not None:
            self._board(towers, obs.round)
        # 4. heuristic rate sources (collectables without a per-round cap)
        dt_s = max(0, obs.tick - self.last_tick) * float(DT)
        for t in self.towers.values():
            if t.econ.rate_hi:
                self.rate_hi_accrued += t.econ.rate_hi * dt_s
        # 5. HUD / memory values when visible. The memory feed (VisibilityConfig.memory(), NET_SYNCED) holds the
        #    value of the last net tick (every 2 s), so the value's age runs from the observation that first showed
        #    it: an unchanged value across a payout is a stale sync (measured_cash adds that payout)
        if obs.opponent.cash is not None:
            v = float(obs.opponent.cash)
            if self.cash_seen is None or v != self.cash_seen:
                self.cash_seen_tick = int(obs.tick)
            self.cash_seen = v
        if obs.my_board.incoming_sends is not None:
            self.queue_visible = True  # the opponent's sends queued on our field are shown (the memory feed)
        if obs.opponent.income is not None:
            self.income_seen = float(obs.opponent.income)
            self.inc_lo = self.inc_hi = self.income_seen
        if first and self.late_start:
            self._late_board = False
            self.ledger_lo = max(self.ledger_lo, 0.0)  # what we saw them pay before we watched came out of [0, hi]
        self.round = int(obs.round)
        self.last_tick = obs.tick

    def _start_late(self, obs: "Observation") -> None:
        """The start of a belief first updated at ``obs.tick`` >= the first payout tick (G4_PLAN §3.1): the payouts,
        sends and purchases before it are unknown, so cash ``[0, hi]`` and income ``[min, hi]`` from
        :func:`late_start_bounds` (the most any eco line can hold at that tick having bought nothing), no
        retroactive payouts. The first ``_board`` then subtracts the visible board as for any belief and credits
        the money its farms and banks may have produced before (``_late_board``)."""
        towers = obs.opponent_board.towers
        if towers is None:
            monkey_town = True  # board hidden: the larger eco
        else:
            from bloonsim.opponent.sendinfer import _monkey_town_upgrade

            tt, path, tier = _monkey_town_upgrade()
            monkey_town = any(t.type_name == tt and (t.p1 if path == 0 else t.p2) >= tier for t in towers)
        cash_hi, income_hi = late_start_bounds(self.gd, int(obs.tick), int(obs.round), self.payouts,
                                               monkey_town=monkey_town, max_income=self.max_income)
        self.late_start = True
        self.history_from_tick = int(obs.tick)
        self._paid_until = int(obs.tick)
        self.ledger_hi = float(cash_hi)
        self.ledger_lo = 0.0
        self.inc_lo = self.min_income
        self.inc_hi = self._clamp(max(float(income_hi), self.min_income))
        self._late_board = True

    def payouts_observed(self) -> int:
        """Payouts this belief has watched (since ``history_from_tick``: 0 for a belief that started on time)."""
        return self._payouts_between(int(self.history_from_tick), int(self.last_tick))

    def _advance(self, tick: int) -> None:
        events = sorted(self._round_events)
        self._round_events = []
        ei = 0
        pi = bisect.bisect_left(self.payouts, self._paid_until)
        while True:
            next_round = events[ei][0] if ei < len(events) else None
            next_pay = self.payouts[pi] if pi < len(self.payouts) and self.payouts[pi] < tick else None
            if next_round is None and next_pay is None:
                break
            if next_round is not None and (next_pay is None or next_round <= next_pay):
                self._round_start(events[ei][1])
                ei += 1
            else:
                self.ledger_hi += self.inc_hi
                self.ledger_lo += self.inc_lo
                pi += 1
        self._paid_until = max(self._paid_until, tick)

    def _round_start(self, round_index: int) -> None:
        """Bank interest then the round's deposits, bananas and IncomeChange of every visible tower."""
        for t in self.towers.values():
            e = t.econ
            if e.bank_deposit_hi or e.bank_cap:
                bal = min(e.bank_cap, t.x_hi) if e.bank_cap > 0 else t.x_hi
                t.x_hi += bal * max(0.0, e.bank_mult - 1.0)
            t.credited_banana = t.credited_bank = 0.0
            if round_index >= 0:
                t.econ = e = tower_econ(self.gd, t.type_name, t.p1, t.p2, round_index)
            self._credit_round(t)
            if e.income_hi:
                self.inc_hi = self._clamp(self.inc_hi + e.income_hi)
                if t.round_starts_seen >= 1:
                    self.inc_lo = self._clamp(self.inc_lo + e.income_lo)
            t.round_starts_seen += 1

    def _credit_round(self, t: _Tower) -> None:
        e = t.econ
        if e.banana_round_hi > t.credited_banana:
            self.ledger_hi += e.banana_round_hi - t.credited_banana
            t.credited_banana = e.banana_round_hi
        if e.bank_deposit_hi > t.credited_bank:
            t.x_hi += e.bank_deposit_hi - t.credited_bank
            t.credited_bank = e.bank_deposit_hi

    def _credit_before(self, t: _Tower, round_index: int) -> None:
        """Late start, first board: what a farm or bank may have produced in the rounds before we watched (upper
        bounds at this round's values, which only grow with the round): ``banana_round_hi`` per earlier round into
        ``ledger_hi``, a bank's money produced ``x_hi`` from its cap, and its IncomeChange per earlier round start
        into the income upper bound. Nothing goes into the lower bounds."""
        e = t.econ
        before = max(0, int(round_index))
        if e.banana_round_hi:
            self.ledger_hi += e.banana_round_hi * before
        if e.bank_deposit_hi or e.bank_cap:
            t.x_hi = max(t.x_hi, e.bank_cap)
        if e.income_hi:
            self.inc_hi = self._clamp(self.inc_hi + e.income_hi * before)

    def _clamp(self, income: float) -> float:
        income = max(income, self.min_income)
        if self.max_income > 0:
            income = min(income, self.max_income)
        return income

    def _payouts_between(self, a: int, b: int) -> int:
        """Payouts at ticks in [a, b)."""
        if b <= a:
            return 0
        return bisect.bisect_left(self.payouts, b) - bisect.bisect_left(self.payouts, a)

    def _wave_effect(self, w: Any, until: int) -> tuple[float, float, float, float]:
        """(cash_lo delta, cash_hi delta, income_lo delta, income_hi delta) of a seen wave, payouts before
        ``until`` credited retroactively over its purchase window."""
        k_hi = self._payouts_between(w.buy_lo, until)
        k_lo = self._payouts_between(w.buy_hi, until)
        if not w.candidates:
            return 0.0, 0.0, 0.0, 0.0
        hi = max(max(c.eco * k_lo, c.eco * k_hi) - c.cost for c in w.candidates)
        lo = min(min(c.eco * k_lo, c.eco * k_hi) - c.cost for c in w.candidates)
        e_lo, e_hi = w.eco_lo, w.eco_hi
        if not w.certain:  # may be natural bloons: no spend in the upper bound
            hi = max(hi, 0.0)
            e_hi = max(e_hi, 0.0)
            e_lo = min(e_lo, 0.0)
            lo = min(lo, 0.0)
        return lo, hi, e_lo, e_hi

    def _apply_wave(self, w: Any) -> None:
        lo, hi, e_lo, e_hi = self._wave_effect(w, self._paid_until)
        self.ledger_lo += lo
        self.ledger_hi += hi
        self.inc_lo = self._clamp(self.inc_lo + e_lo)
        self.inc_hi = self._clamp(self.inc_hi + e_hi)

    def _board(self, towers: Any, round_index: int) -> None:
        seen = set()
        for tv in towers:
            if tv.kind != "tower":
                continue
            seen.add(tv.id)
            cur = self.towers.get(tv.id)
            if cur is None:
                lo, hi = price_bounds(self.gd, tv.type_name, 0, 0, tv.p1, tv.p2, new=True, villages=self.villages)
                e = tower_econ(self.gd, tv.type_name, tv.p1, tv.p2, round_index)
                t = _Tower(tv.type_name, tv.p1, tv.p2, lo, hi, e)
                self.towers[tv.id] = t
                self.ledger_hi -= lo
                self.ledger_lo -= hi
                if self._late_board:
                    self._credit_before(t, round_index)
                self._credit_round(t)
                if e.unmodelled:
                    self.unmodelled_towers.add(tv.type_name)
            elif (tv.p1, tv.p2) != (cur.p1, cur.p2):
                lo, hi = price_bounds(self.gd, tv.type_name, cur.p1, cur.p2, tv.p1, tv.p2, new=False,
                                      villages=self.villages)
                cur.p1, cur.p2 = tv.p1, tv.p2
                cur.spent_lo += lo
                cur.spent_hi += hi
                self.ledger_hi -= lo
                self.ledger_lo -= hi
                cur.econ = tower_econ(self.gd, tv.type_name, tv.p1, tv.p2, round_index)
                self._credit_round(cur)
                if cur.econ.unmodelled:
                    self.unmodelled_towers.add(tv.type_name)
        for tid in [k for k in self.towers if k not in seen]:
            t = self.towers.pop(tid)
            self.ledger_hi += _refund(t.spent_hi, self.gd)
            self.ledger_lo += _refund(t.spent_lo, self.gd)
            self.sold_x_hi += t.x_hi

    # ------------------------------------------------------------------ hidden sends
    def _unlocked_variants(self) -> list[Any]:
        return _variants_for_round(self.gd, max(self.round, 0))

    def _hidden(self) -> tuple[float, float, float, float]:
        """(cash_lo delta, cash_hi delta, income_lo delta, income_hi delta) for sends bought but not seen yet."""
        n = self.sends.hidden_capacity()
        if n <= 0:
            return 0.0, 0.0, 0.0, 0.0
        vs = self._unlocked_variants()
        if not vs:
            return 0.0, 0.0, 0.0, 0.0
        k = self._payouts_between(self.sends.earliest_hidden_buy(), self.last_tick)
        gain = max(0.0, max(v.eco * k - v.cost for v in vs))
        best_eco = max(0.0, max(v.eco for v in vs))
        worst_eco = min(0.0, min(v.eco for v in vs))
        max_cost = max(v.cost for v in vs)
        return -n * max_cost, n * gain, n * worst_eco, n * best_eco

    def _open(self) -> tuple[float, float, float, float]:
        w = self.sends.waves[-1] if self.sends.waves else None
        if w is None or w.closed or w.index in self._applied_waves:
            return 0.0, 0.0, 0.0, 0.0
        return self._wave_effect(w, self._paid_until)

    # ------------------------------------------------------------------ bounds
    def bank_hi(self) -> float:
        """Upper bound of the money their banks produced and they may still hold or have withdrawn."""
        return sum(t.x_hi for t in self.towers.values()) + self.sold_x_hi

    def liquidation_hi(self) -> float:
        """What selling every visible tower would refund (upper bound)."""
        return sum(_refund(t.spent_hi, self.gd) for t in self.towers.values())

    def cash(self) -> Bound:
        """Their cash now (at ``last_tick``): a true interval in the simulator (see the module docstring). With the
        cash shown (``VisibilityConfig.opponent_cash`` EXACT, the live memory reader): :meth:`measured_cash`."""
        if self.cash_seen is not None:
            return self.measured_cash()
        olo, ohi, _, _ = self._open()
        hlo, hhi, _, _ = self._hidden()
        hi = self.ledger_hi + ohi + hhi + self.bank_hi() + self.rate_hi_accrued
        if self.latency_ticks > 0:
            hi += self.liquidation_hi()  # sells within the stale window are not visible yet
        lo = max(0.0, self.ledger_lo + olo + hlo)
        return Bound(min(lo, hi), max(hi, 0.0))

    def cash_age_ticks(self) -> int | None:
        """How old the shown cash is: ticks since the observation that carried it plus the view latency
        (``latency_s``: the mirror lag live, 0 in the simulator); None when the cash is hidden."""
        if self.cash_seen is None or self.cash_seen_tick is None:
            return None
        # the value is at most one net-tick period old (the mirror is re-synced every NET_SYNC_S): an unchanged
        # value older than that is a fresh sync of the same cash
        since = min(max(0, int(self.last_tick) - int(self.cash_seen_tick)), NET_SYNC_TICKS)
        return since + int(self.latency_ticks)

    def measured_cash(self) -> Bound:
        """The measurement side of the cash model: the shown value, plus at most the income of the payouts that
        can have arrived since it was taken (``cash_age_ticks``). Age 0 (the simulator with the cash visible):
        the exact value. Older: ``hi`` adds the payouts, ``lo`` is 0 (spending since is not visible)."""
        seen = float(self.cash_seen or 0.0)
        age = self.cash_age_ticks() or 0
        if age <= 0:
            return Bound(seen, seen)
        n = self._payouts_between(int(self.last_tick) - age, int(self.last_tick))
        if n <= 0:
            return Bound(seen, seen)  # no payout since: the value stands (an unchanged exact value is not stale)
        inc = self.income_seen if self.income_seen is not None else self._clamp(self.inc_hi)
        return Bound(0.0, seen + max(0.0, float(inc)) * n)

    # ---- the eco rule of the cash model (opponent/cash_model.py: sends_seen_lower, the banking regime) ----
    def _cluster_of(self, tick: int) -> Any:
        """The RushDetector cluster whose waves' first spawns span ``tick`` (+- the inference tolerance)."""
        tol = int(self.sends._tol) + 2
        for cl in reversed(self.rush_clusters):
            if cl[0][0] - tol <= tick <= cl[-1][0] + tol:
                return cl
            if cl[-1][0] + tol < tick:
                return None
        return None

    def eco_rule(self, min_ratio: float | None = None, bank_k: float | None = None, min_round: int | None = None
                 ) -> tuple[Any, list[tuple[int, int, float]]]:
        """``(last eco anchor, bank-spend stretches)`` of the cash model's eco rule, in purchase order over the closed
        waves seen:

        * an **eco send** is a certain wave whose every candidate buys >= ``min_ratio`` income per dollar
          (:meth:`is_eco_send`); it becomes the **anchor** ("they spend their income") unless it spends a bank;
        * a **bank-up** is ``bank_k`` or more payouts since the anchor's earliest purchase (from round
          ``min_round``: before it every eco send anchors); the eco send that ends it, and every later wave of the
          same RushDetector cluster (``rush_clusters``, the replay dataset's gap rule), spend the bank -- at most
          ``min(income x payouts of the bank-up, their cash upper bound then)`` -- and are not anchors: a rush of
          eco-ratio sets (pinks, greens) after a bank is a rush, not eco. Once that much is spent, or the cluster
          ends, eco sends anchor again.

        A rush moves the cash interval's upper bound down by its price (``_apply_wave``), never the anchor.
        Defaults: the ``lenient`` preset of ``bounds.json``. Incremental: the state is kept per parameter set."""
        min_ratio, bank_k, min_round = _eco_rule_defaults(min_ratio, bank_k, min_round)
        key = (float(min_ratio), float(bank_k), int(min_round))
        st = self._eco_state.get(key)
        if st is None:
            st = self._eco_state[key] = [0, None, 0.0, None, []]  # next wave pos, anchor, bank left, cluster, spans
        pos, anchor, left, cluster, spans = st
        waves = self.sends.waves
        while pos < len(waves) and waves[pos].closed:
            w = waves[pos]
            pos += 1
            if not w.certain or not w.candidates:
                continue
            ctx = self._wave_ctx.get(w.index)
            if ctx is None:
                continue
            hi, inc, rnd = ctx
            cl = self._cluster_of(int(w.first_tick))
            if left > 0.0 and cluster is not None and cl is not cluster:
                left, cluster = 0.0, None  # the bank-spending cluster ended
            eco = self.is_eco_send(w, min_ratio)
            if left <= 0.0 and eco and anchor is not None and rnd >= int(min_round):
                gap = self._payouts_between(int(anchor.buy_lo), int(w.buy_lo))
                if gap >= float(bank_k):
                    left, cluster = min(max(0.0, inc) * gap, max(0.0, hi)), cl
                    spans.append([int(w.first_tick), int(w.first_tick), 0.0])
            if left > 0.0:
                left -= float(w.cost_lo)
                spans[-1][1] = int(w.first_tick)
                spans[-1][2] += float(w.cost_lo)
                if left <= 0.0:
                    left, cluster = 0.0, None
                continue
            if eco:
                anchor = w
        st[:] = [pos, anchor, left, cluster, spans]
        return anchor, [tuple(s) for s in spans]

    def is_eco_send(self, w: Any, min_ratio: float) -> bool:
        """A seen wave every candidate of which buys at least ``min_ratio`` income per dollar (the bloonset table's
        IncomeChange / cost: plain Red..Rainbow sets 0.04, WhiteSpaced 0.033, Zebra / Lead groups 0.027-0.03,
        camo / regrow 0.015-0.023, Ceramic and MOAB-class <= 0)."""
        if not w.certain or not w.candidates:
            return False
        return min((c.eco / c.cost) if c.cost > 0 else 0.0 for c in w.candidates) >= float(min_ratio)

    def last_eco_send(self, min_ratio: float | None = None, bank_k: float | None = None,
                      min_round: int | None = None) -> Any:
        """The eco anchor of :meth:`eco_rule` (None before any eco send)."""
        return self.eco_rule(min_ratio, bank_k, min_round)[0]

    def payouts_since_eco_send(self, min_ratio: float | None = None, bank_k: float | None = None,
                               min_round: int | None = None) -> int | None:
        """Payouts since the earliest possible purchase of :meth:`last_eco_send` (None before any eco send): the
        banking statistic of the cash model (an opponent still sending eco spends its income)."""
        w = self.last_eco_send(min_ratio, bank_k, min_round)
        if w is None:
            return None
        return self._payouts_between(int(w.buy_lo), int(self.last_tick))

    def wealth(self) -> Bound:
        """Cash plus what they could withdraw from their banks now (the spending power without selling)."""
        c = self.cash()
        if self.cash_seen is not None:
            caps = sum(min(t.x_hi, t.econ.bank_cap) if t.econ.bank_cap > 0 else t.x_hi for t in self.towers.values())
            return Bound(c.lo, c.hi + caps)
        return c  # the cash upper bound already counts every bank dollar

    def income(self) -> Bound:
        """Their income per payout now, sends not seen yet included."""
        if self.income_seen is not None:
            return Bound(self.income_seen, self.income_seen)
        _, _, olo, ohi = self._open()
        _, _, hlo, hhi = self._hidden()
        lo = self._clamp(self.inc_lo + olo + hlo)
        hi = self._clamp(self.inc_hi + ohi + hhi)
        return Bound(min(lo, hi), hi)

    def staleness_s(self) -> float:
        """How old our view of their board and spending can be (network latency)."""
        return self.latency_s

    def per_round_hi(self, round_index: int | None = None) -> tuple[float, float, list[tuple[float, float, float]]]:
        """(banana cash per round, income change per round, banks [(x_hi, cap, mult)]) of their visible board:
        the upper-bound inflows for projections (:mod:`.checkpoints`)."""
        rnd = self.round if round_index is None else round_index
        banana = inc = 0.0
        banks = []
        for t in self.towers.values():
            e = tower_econ(self.gd, t.type_name, t.p1, t.p2, rnd)
            banana += e.banana_round_hi + e.rate_hi * 30.0
            inc += e.income_hi
            if e.bank_deposit_hi or e.bank_cap:
                banks.append((e.bank_deposit_hi, e.bank_cap, e.bank_mult))
        return banana, inc, banks

    # ------------------------------------------------------------------ powers
    def powers(self, tick: int | None = None) -> list[PowerBelief]:
        """Every power they have (or may have), with uses left and the ready window at ``tick``."""
        tick = self.last_tick if tick is None else int(tick)
        out = []
        for name in self.loadout:
            pd = self.gd.powers.get(name)
            if pd is None:
                continue
            used = tuple(t for t, p in self.activations if p == name and t <= tick)
            max_cd = float(pd.max_cooldown)
            min_cd = float(getattr(pd, "min_cooldown", 0.0) or 0.0)
            cd_hi = f32(max_cd)
            cd_lo = f32(max(min_cd, 0.0)) if self.cobra else cd_hi
            el_hi = _elapsed(pd, used, tick, float(cd_hi))
            el_lo = _elapsed(pd, used, tick, float(cd_lo))
            dur = 12.0 if getattr(pd, "category", "") in ("Bloon", "Tower") else 0.0
            active = bool(used) and (tick - used[-1]) * float(DT) < dur
            out.append(PowerBelief(power=name, category=str(getattr(pd, "category", "")),
                                   uses_left=max(0, int(pd.count) - len(used)), used_ticks=used,
                                   ready_in_lo=max(0.0, float(cd_lo) - el_lo), ready_in_hi=max(0.0, float(cd_hi) - el_hi),
                                   active=active, certain=True))
        return out

    def power_state(self, ms: "MatchState", power: str, tick: int) -> tuple[int, float]:
        """(uses, elapsed) of their ``power`` tracker at ``tick`` (cooldown reducers from their visible board in
        ``ms``), as ``OpponentModel.power_state``."""
        from bloonsim.match import powers as mpowers

        pd = self.gd.powers[power]
        used = tuple(t for t, p in self.activations if p == power and t <= tick)
        cd = float(mpowers.cooldown_of(ms, self.gd, self.opp, power))
        return len(used), _elapsed(pd, used, tick, cd)

    # ------------------------------------------------------------------ OpponentModel compatibility
    @property
    def cash_est(self) -> float:
        return self.cash().hi

    @property
    def income_est(self) -> float:
        return self.income().hi

    def cash_hi(self, margin: float = 0.0, abs_margin: float = 0.0) -> float:
        """The spending-power upper bound (cash + banks), optionally widened by the search config's margins. With the
        cash shown (the memory feed) the margins do not apply: the value is exact (plus the payout its age allows)."""
        if self.cash_seen is not None:
            return max(0.0, self.wealth().hi)
        return max(0.0, self.wealth().hi) * (1.0 + margin) + abs_margin

    def income_hi(self, ms: Any = None) -> float:  # noqa: ARG002
        return self.income().hi

    # ------------------------------------------------------------------ diagnostics
    def audit(self, ms: "MatchState") -> None:
        """Record the interval against the true value (tests and reports only; never used for decisions)."""
        p = ms.players[self.opp]
        c = self.cash()
        inc = self.income()
        self.samples.append((ms.tick, c.lo, c.hi, float(p.cash)))
        self.errors.append((ms.tick, c.hi, float(p.cash), inc.hi, float(p.income)))

    def error_summary(self) -> dict[str, Any]:
        if not self.samples:
            return {}
        w = [hi - lo for _, lo, hi, _ in self.samples]
        over = [hi - x for _, _, hi, x in self.samples]
        bad = sum(1 for _, lo, hi, x in self.samples if not lo - 1e-6 <= x <= hi + 1e-6)
        return {"samples": len(w), "width_mean": round(sum(w) / len(w), 1), "width_max": round(max(w), 1),
                "hi_minus_true_mean": round(sum(over) / len(over), 1), "outside": bad,
                "late_start": bool(self.late_start), "history_from_tick": int(self.history_from_tick)}


def late_start_bounds(gd: "GameData", tick: int, round_index: int, payouts: Sequence[int], *, monkey_town: bool,
                      max_income: float) -> tuple[float, float]:
    """``(cash_hi, income_hi)`` of a player at ``tick`` whose history is unknown (pure; G4_PLAN §3.1):

    * ``cash_hi``: :func:`bloonsim.analysis.eco.max_cash_bound` from the initial cash and income at tick 0, eco at
      the best eco per dollar unlocked at ``round_index`` (unlocks only grow, so earlier rounds had at most that),
      no inflows: the most cash any eco line can hold at ``tick`` having bought nothing (every tower bought and every
      send seen comes off it, as for any belief; the same helpers as ``checkpoints.opponent_bound_at``);
    * ``income_hi``: every dollar into eco at that ratio the moment it arrives (the initial cash, then each payout),
      clamped at ``max_income``. The cash bound's own plan stops investing once a dollar no longer pays back by
      ``tick``, so its income is not an upper bound of the income of a line that kept investing."""
    from bloonsim.analysis.eco import best_eco_ratio, max_cash_bound
    from bloonsim.analysis.sends import catalogue_for_round

    r = gd.rules
    ratio = best_eco_ratio(catalogue_for_round(gd, max(0, int(round_index)), modifiers=((False, False),)),
                           monkey_town=bool(monkey_town), gd=gd)
    cash0, inc0 = float(r.initial_cash), float(r.initial_income)
    b = max_cash_bound(cash0, inc0, 0, int(tick), ratio=ratio, payouts=payouts, inflows=[],
                       max_income=float(max_income))

    def clamp(x: float) -> float:
        return min(x, float(max_income)) if max_income > 0 else x

    inc = clamp(inc0 + ratio * cash0)
    for p in payouts:
        if p >= int(tick):
            break
        inc = clamp(inc + ratio * inc)
    return float(b.cash), float(max(b.income, inc))


def _eco_rule_defaults(min_ratio: float | None, bank_k: float | None, min_round: int | None
                       ) -> tuple[float, float, int]:
    if min_ratio is not None and bank_k is not None and min_round is not None:
        return float(min_ratio), float(bank_k), int(min_round)
    from bloonsim.opponent.cash_model import OpponentCashModel

    m = OpponentCashModel.preset("lenient")
    return (float(m.eco_send_min_ratio if min_ratio is None else min_ratio),
            float(m.bank_k if bank_k is None else bank_k),
            int(m.bank_min_round if min_round is None else min_round))


def _elapsed(pd: Any, used: tuple[int, ...], tick: int, cd: float) -> float:
    """``PowerTrackerState.elapsed`` at ``tick``: initial ``MaxCooldown x 0.5`` (HasInitialCooldown) or
    MaxCooldown, float32 ``+= dt`` per tick while below the cooldown, 0 at a use."""
    from bloonsim.analysis import _core
    from bloonsim.match import powers as mpowers

    if used:
        elapsed, n = 0.0, tick - used[-1]
    else:
        max_cd = f32(float(pd.max_cooldown))
        elapsed = f32(max_cd * mpowers.POWER_INITIAL_ELAPSED_FRACTION) if pd.has_initial_cooldown else max_cd
        n = tick
    if _core.FAST_PATHS:
        return _elapsed_table(float(elapsed), float(cd))(max(0, n))
    for _ in range(max(0, n)):
        if elapsed >= cd:
            break
        elapsed = f32(elapsed + DT)
    return float(elapsed)


@lru_cache(maxsize=64)
def _elapsed_table(start: float, cd: float) -> Any:
    """[dec-overhead] :func:`_elapsed`'s float32 accumulation from ``start`` until it reaches ``cd`` (or stops
    growing), computed once per (start, cooldown): ``f(n)`` = the value after at most ``n`` steps, exactly the loop's
    (22 calls per decision ran it tick by tick from the last use)."""
    vals = [start]
    x = start
    while x < cd and len(vals) < 1_000_000:
        y = f32(x + DT)
        if y == x:  # stuck (cannot happen for cooldowns of seconds): the loop would stay here
            break
        vals.append(y)
        x = y
    last = len(vals) - 1
    reached = x >= cd

    def f(n: int) -> float:
        if n <= last:
            return float(vals[n])
        if reached or len(vals) < 1_000_000:
            return float(vals[last])
        e = vals[last]  # table cap (never for real cooldowns): continue the loop
        for _ in range(n - last):
            if e >= cd:
                break
            e = f32(e + DT)
        return float(e)

    return f


@lru_cache(maxsize=256)
def _variants_cached(gd_id: int, round_index: int) -> tuple[Any, ...]:
    from bloonsim.analysis.sends import catalogue_for_round

    gd = _GD_REF.get(gd_id)
    return catalogue_for_round(gd, round_index, monkey_town=False, modifiers=((False, False), (True, False),
                                                                                (False, True), (True, True)))


_GD_REF: dict[int, Any] = {}


def _variants_for_round(gd: "GameData", round_index: int) -> list[Any]:
    """Unlocked variants at ``round_index`` (prices without Monkey Town; with it the eco is x1.2: the hidden-send
    gain uses the larger eco)."""
    _GD_REF[id(gd)] = gd
    vs = list(_variants_cached(id(gd), int(round_index)))
    mt = float(gd.rules.monkey_town_income_multiplier)
    return [_Scaled(v.cost, v.eco * (1.0 + mt) if v.eco > 0 else v.eco * (1.0 - mt) if v.eco < 0 else 0.0)
            for v in vs]


@dataclass(frozen=True, slots=True)
class _Scaled:
    cost: float
    eco: float


# ------------------------------------------------------------------------------------------------------------------
# the scrubbed belief state
# ------------------------------------------------------------------------------------------------------------------

def build_belief(ms: "MatchState", gd: "GameData", me: int, model: Any, cfg: "SearchConfig",
                 own_pending: Sequence[tuple[int, Any]] = (), consumer: str = "vuln") -> "MatchState":
    """A private, scrubbed clone of ``ms`` for player ``me`` (events dropped). ``model``: an
    :class:`OpponentBelief` (or the old ``OpponentModel``). ``own_pending``: ``(tick, action)`` of ours decided at
    this decision but not yet handed to the match (the reaction policy's actions, returned by ``act`` after the
    thinks): stamped into the clone as the runner will stamp them, so every fork starts with them pending exactly
    as with a live runner's early submission (I2, REVIEW_CORRECTNESS_2026-10-19).

    ``consumer`` (I4): the opponent's cash in the clone is per consumer, each in its conservative direction:
    "vuln" (default: the vulnerability finder, the checkpoints; their forks override the attacker's cash with
    the plans' bound anyway) gets the cash model's estimate (``bounds.live_cash``: lower = lenient for a threat);
    "kill" (the kill finder, where the opponent is the *defender* whose sell-and-upgrade / income reactions spend
    it) gets the upper bound ``model.cash_hi(opp_cash_margin, opp_cash_abs)`` whatever the preset or regime."""
    from bloonsim.opponent.cash_model import live_cash
    from bloonsim.match.snapshot import clone_state

    opp = 1 - me
    b = clone_state(ms, drop_events=True)
    p = b.players[opp]
    if consumer == "kill":
        p.cash = float(model.cash_hi(cfg.opp_cash_margin, cfg.opp_cash_abs))
    else:
        p.cash = live_cash(model, cfg)
    p.income = model.income_hi(b) if isinstance(model, OpponentBelief) else model.income_est
    p.stats = {}
    # lives: what the HUD showed (never the true field value)
    if not p.game_over:
        p.lives = int(model.lives) if model.lives is not None else int(gd.rules.start_lives)
    # power trackers: from the activation banners seen + the cooldown rules
    for t in p.powers:
        t.uses, t.elapsed = model.power_state(b, t.power, b.tick)
    pgc = float(gd.rules.power_global_cooldown)  # 0 in Boosts Only
    last = max((tk for tk, _ in model.activations), default=None)
    if pgc <= 0.0 or last is None:
        p.global_power_lock = 0.0
    else:
        p.global_power_lock = max(0.0, pgc - (b.tick - last) * float(DT))
    if isinstance(model, OpponentBelief):
        # their bank balances are inside the cash bound (withdrawn or not): zero them so nothing counts twice
        for t in b.sides[opp].towers.values():
            if getattr(t, "bank", None) is not None:
                t.bank.balance = 0.0
                t.bank.last_round_end_balance = 0.0
    b.players[me].synced_opponent_cash = None
    b.players[me].synced_opponent_income = None
    # sends against us: what a player sees is kept (and was paid in the cash bound): the wave spawning on our track
    # once its first bloon is out; the whole queue and the sends in flight only when the queue is visible
    queue_visible = bool(getattr(model, "queue_visible", False))
    sp = b.sides[me].spawner
    if not queue_visible:
        head = sp.send_queue[:1]
        if head and head[0].sender == opp and not _head_spawned(gd, head[0]):
            head = []
        sp.send_queue = head
        b.network = [m for m in b.network if not (m.sender == opp and m.kind in ("sent_wave", "bloon_boost"))]
    else:
        b.network = [m for m in b.network if not (m.sender == opp and m.kind == "bloon_boost")]
    b.pending_actions = [a for a in b.pending_actions if a.player == me]
    if own_pending:
        from bloonsim.match.actions import StampedAction

        for tick, act in own_pending:  # Match.submit's stamping (seq order = submit order)
            sa = StampedAction(tick=max(int(tick), int(b.tick)), player=me, seq=b.action_seq, action=act)
            b.action_seq += 1
            bisect.insort(b.pending_actions, sa, key=lambda s: (s.tick, s.player, s.seq))
    b.action_results = []
    noise = getattr(cfg, "belief_noise", "")
    if noise:  # train-noise (opponent/belief_noise.py): robustness runs only; "" = off, byte-equal
        from bloonsim.opponent.belief_noise import perturb_belief

        perturb_belief(b, me, noise, (int(ms.config.seed), int(ms.tick), int(me), str(consumer)))
    return b


#: B4a: the only functions of the decision packages that read the bound match (``SearchPlayer.bind_match``); the
#: static audit and the guard in tests/search/test_decision.py refuse any other read from a decision frame
PRIVILEGED_READERS: tuple[str, ...] = ("belief_from_match", "audit_from_match")


def belief_from_match(match: Any, gd: "GameData", me: int, model: Any, cfg: "SearchConfig",
                      own_pending: Sequence[tuple[int, Any]] = (), consumer: str = "vuln") -> "MatchState":
    """B4a gateway: the scrubbed belief state (:func:`build_belief`) of the bound match. The fork machinery needs a
    whole state; what a player cannot see is replaced by the model's Observation-only estimates there.
    ``own_pending``: our actions of this decision not yet in the match (:func:`build_belief`)."""
    return build_belief(match.state, gd, me, model, cfg, own_pending, consumer)


def audit_from_match(model: Any, match: Any) -> None:
    """B4a gateway, diagnostics only: the model's ``audit`` against the true state (its records are reported, never
    read by a decision)."""
    model.audit(match.state)


def _head_spawned(gd: "GameData", w: Any) -> bool:
    """The head wave has put at least one bloon on our track (so a player has seen it)."""
    try:
        q = int(gd.send(w.bloonset).quantity) if w.bloonset else None
    except KeyError:
        q = None
    return q is None or int(w.remaining_count) < q
