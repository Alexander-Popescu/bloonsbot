"""The opponent model: their cash and income from what a player can observe.

The opponent's cash and income are hidden (``VisibilityConfig`` default), so the model keeps a ledger of the facts
a player sees on screen and replays the economy rules on it:

* **payouts**: both income timers start at 0 and advance identically, so the opponent is paid on our payout ticks
  (``analysis.eco.payout_ticks``), ``income x multiplier`` each time;
* **towers**: the opponent's board is visible (``opponent_towers`` EXACT): every new tower costs its base price,
  every new tier its upgrade price, a tower that disappears was sold for ``SellPriceModifier`` x what it cost;
* **sends**: a send's first bloon appears on *our* track (``Observation.own_field_sends``): the bloonset is known;
  its price and eco come from the send menu rules at the observed round (``analysis.sends.catalogue_for_round``,
  Monkey Town from their visible board), plain price (camo/regrow are not in the entry; the plain price keeps cash an
  upper bound);
* **farms**: a visible Banana Farm pays at most ``MaxShots x value`` per round; credited at the round start (upper
  bound: assumes every banana is collected).

What the ledger cannot see: sends bought but still queued or in flight (they lower the real cash and raise the real
income), village discounts, banks. Hence the interval used by the search: ``cash_hi = cash_est x (1 + margin) +
abs``, ``income_hi = income_est + 5 x the best eco send`` (the 5-slot queue bounds the unseen sends).

Only the ``Observation`` is read (B4a); ``audit`` (diagnostics) gets the true state through
``belief.audit_from_match``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.observation import Observation
    from bloonsim.match.state import MatchState


@dataclass(slots=True)
class _TowerEntry:
    type_name: str
    p1: int
    p2: int
    spent: float


_FARM_CACHE: dict[tuple[int, str, int, int], float] = {}


def _farm_value_per_round(gd_id: int, gd: "GameData", type_name: str, p1: int, p2: int) -> float:
    key = (gd_id, type_name, p1, p2)
    v = _FARM_CACHE.get(key)
    if v is None:
        v = _FARM_CACHE[key] = _farm_value_uncached(gd, type_name, p1, p2)
    return v


def _farm_value_uncached(gd: "GameData", type_name: str, p1: int, p2: int) -> float:
    """Upper bound of a tower's collectable cash per round: sum over its weapons of MaxShots x money x multiplier
    (canonical purchase order: path 1 tiers first)."""
    try:
        rt = gd.resolved(type_name, (0,) * p1 + (1,) * p2)
    except Exception:  # noqa: BLE001 - illegal/unknown combo: no farm income assumed
        return 0.0
    total = 0.0
    for w in rt.weapons:
        if w is None:
            continue
        shots = w.params.get("MaxShots")
        for t in w.walk():
            if t.type != "Collectable":
                continue
            mr = t.params.get("MoneyRange") or [0, 0]
            try:
                value = 0.5 * (float(mr[0]) + float(mr[-1])) * float(t.params.get("MoneyMultiplier", 1.0) or 1.0)
            except (TypeError, ValueError, IndexError):
                value = 0.0
            total += value * float(shots or 1)
    return total


@dataclass(slots=True)
class OpponentModel:
    gd: "GameData"
    me: int
    cash_est: float = 0.0
    income_est: float = 0.0
    towers: dict[int, _TowerEntry] = field(default_factory=dict)
    last_tick: int = 0
    payouts: list[int] = field(default_factory=list)
    payout_i: int = 0
    sends_seen: int = 0
    send_spend: float = 0.0
    tower_spend: float = 0.0
    farm_credit: float = 0.0
    last_round: int = 0
    #: the opponent's lives as last observed (``Observation.opponent.lives``; None while hidden and never seen)
    lives: int | None = None
    #: the opponent's power activations seen (banners: ``power_activated`` events): (tick, power), in order
    activations: list[tuple[int, str]] = field(default_factory=list)
    #: diagnostics: (tick, est, true) samples when ``audit`` is given the true state
    errors: list[tuple[int, float, float, float, float]] = field(default_factory=list)
    #: reactions.IntervalHeads (M6: waves of unknown first tick, an interval spawn modifier), made at the first read
    heads: Any = None

    def __post_init__(self) -> None:
        from bloonsim.analysis.eco import payout_ticks

        r = self.gd.rules
        self.cash_est = r.initial_cash
        self.income_est = r.initial_income
        self.payouts = payout_ticks(0.0, 0, 60 * 3600, period=float(r.give_cash_timer))

    @property
    def opp(self) -> int:
        return 1 - self.me

    # ------------------------------------------------------------------ update
    def update(self, obs: "Observation", ms: Any = None) -> None:  # noqa: ARG002 - ``ms`` kept for the old API
        """Advance the ledger to ``obs.tick``. Reads only the Observation (B4a)."""
        from bloonsim.match.economy import clamp_income

        gd = self.gd
        mult = 1.0  # profile+0x138; GiveCashAmountModifier is already in the starting income (RulesInfo.initial_income)
        # 0. what the HUD shows: lives (when visible) and power activation banners
        if obs.opponent.lives is not None:
            self.lives = int(obs.opponent.lives)
        for e in obs.events:
            if e.kind.value == "power_activated" and e.player == self.opp:
                key = (int(e.tick), str(e.data.get("power", "")))
                if key[1] and key not in self.activations:
                    self.activations.append(key)
        # 1. sends whose first bloon appeared on our track since the last observation (purchased before):
        #    Observation.own_field_sends; plain price (camo/regrow are not in the entry: cash stays an upper bound);
        #    a head of unknown first tick (an interval spawn modifier, M6) is new once (reactions.IntervalHeads)
        if obs.tick > self.last_tick:
            if self.heads is None:
                from bloonsim.decision.reactions import IntervalHeads

                self.heads = IntervalHeads(gd)
            for e in self.heads.entries(obs):
                if not e[5]:
                    continue
                cost, eco = self._quote(obs, e[1])
                self.cash_est -= cost
                self.send_spend += cost
                self.income_est = clamp_income(gd, self.income_est + eco)
                self.sends_seen += 1
        # 2. payouts strictly before obs.tick
        while self.payout_i < len(self.payouts) and self.payouts[self.payout_i] < obs.tick:
            self.cash_est += self.income_est * mult
            self.payout_i += 1
        # 3. the visible board: purchases, upgrades, sells
        towers = obs.opponent_board.towers
        if towers is not None:
            seen = set()
            for t in towers:
                if t.kind != "tower":
                    continue
                seen.add(t.id)
                cur = self.towers.get(t.id)
                if cur is None:
                    spent = self._price(t.type_name, 0, 0, t.p1, t.p2, new=True)
                    self.towers[t.id] = _TowerEntry(t.type_name, t.p1, t.p2, spent)
                    self.cash_est -= spent
                    self.tower_spend += spent
                elif (t.p1, t.p2) != (cur.p1, cur.p2):
                    extra = self._price(t.type_name, cur.p1, cur.p2, t.p1, t.p2, new=False)
                    cur.p1, cur.p2 = t.p1, t.p2
                    cur.spent += extra
                    self.cash_est -= extra
                    self.tower_spend += extra
            for tid in [k for k in self.towers if k not in seen]:
                entry = self.towers.pop(tid)
                self.cash_est += math.trunc(entry.spent * float(gd.rules.sell_price_modifier))
        # 4. farms: credit a round's bananas at its start
        if obs.round > self.last_round:
            for _ in range(obs.round - self.last_round):
                credit = sum(_farm_value_per_round(id(gd), gd, e.type_name, e.p1, e.p2) for e in self.towers.values())
                self.cash_est += credit
                self.farm_credit += credit
            self.last_round = obs.round
        self.last_tick = obs.tick

    def _quote(self, obs: "Observation", name: str) -> tuple[float, float]:
        """Price and eco of the plain ``name`` for the opponent: the send menu rules at the observed round, Monkey
        Town from their visible board (``analysis.sends.catalogue_for_round``)."""
        from bloonsim.analysis.sends import catalogue_for_round
        from bloonsim.decision.sendinfer import _monkey_town_upgrade

        tt, path, tier = _monkey_town_upgrade()
        mt = any(t.type_name == tt and (t.p1 if path == 0 else t.p2) >= tier
                 for t in (obs.opponent_board.towers or ()))
        for v in catalogue_for_round(self.gd, max(int(obs.round), 0), monkey_town=mt, include_locked=True,
                                     modifiers=((False, False),)):
            if v.bloonset == name:
                return float(v.cost), float(v.eco)
        return 0.0, 0.0

    def _price(self, type_name: str, p1a: int, p2a: int, p1b: int, p2b: int, *, new: bool) -> float:
        tdef = self.gd.towers.get(type_name)
        if tdef is None:
            return 0.0
        pm = float(self.gd.rules.price_modifier)
        total = float(tdef.base_cost) * pm if new else 0.0
        for path, (a, b) in enumerate(((p1a, p1b), (p2a, p2b))):
            prices = tdef.upgrade_prices[path]
            for tier in range(a, min(b, len(prices))):
                total += float(prices[tier]) * pm
        return total

    # ------------------------------------------------------------------ powers
    def power_state(self, ms: "MatchState", power: str, tick: int) -> tuple[int, float]:
        """(uses, elapsed) of the opponent's ``power`` tracker at ``tick``, derived from the activations seen and
        the cooldown rules (``match.state.PowerTrackerState``: from match start ``elapsed`` = MaxCooldown x 0.5 when
        HasInitialCooldown, else MaxCooldown; ``elapsed += dt`` (float32) each tick while below the cooldown; a use
        sets it to 0). ``ms`` supplies the cooldown reducers of the opponent's (visible) board."""
        from bloonsim.constants import DT
        from bloonsim.f32 import f32
        from bloonsim.match import powers as mpowers

        used = [t for t, p in self.activations if p == power and t <= tick]
        pd = self.gd.powers[power]
        cd = float(mpowers.cooldown_of(ms, self.gd, self.opp, power))
        if used:
            elapsed, n = 0.0, tick - used[-1]
        else:
            max_cd = f32(float(pd.max_cooldown))
            elapsed = f32(max_cd * mpowers.POWER_INITIAL_ELAPSED_FRACTION) if pd.has_initial_cooldown else max_cd
            n = tick
        for _ in range(max(0, n)):
            if elapsed >= cd:
                break
            elapsed = f32(elapsed + DT)
        return len(used), float(elapsed)

    # ------------------------------------------------------------------ bounds
    def cash_hi(self, margin: float, abs_margin: float) -> float:
        return max(0.0, self.cash_est) * (1.0 + margin) + abs_margin

    def income_hi(self, ms: "MatchState") -> float:
        """Income estimate plus the eco of five unseen sends of the best eco send they have unlocked."""
        best = 0.0
        try:
            from bloonsim.analysis.sends import catalogue

            for v in catalogue(ms, self.opp, self.gd, modifiers=((False, False),)):
                best = max(best, v.eco)
        except Exception:  # noqa: BLE001 - diagnostics only
            best = 0.0
        return self.income_est + 5.0 * best

    # ------------------------------------------------------------------ diagnostics
    def audit(self, ms: "MatchState") -> None:
        """Record the estimate against the true values (tests and reports only; never used for decisions)."""
        p = ms.players[self.opp]
        self.errors.append((ms.tick, self.cash_est, float(p.cash), self.income_est, float(p.income)))

    def error_summary(self) -> dict[str, Any]:
        if not self.errors:
            return {}
        dc = [e[1] - e[2] for e in self.errors]
        di = [e[3] - e[4] for e in self.errors]
        return {"samples": len(dc), "cash_mean_err": round(sum(dc) / len(dc), 1),
                "cash_mean_abs_err": round(sum(abs(x) for x in dc) / len(dc), 1),
                "cash_under_frac": round(sum(1 for x in dc if x < 0) / len(dc), 3),
                "income_mean_err": round(sum(di) / len(di), 2),
                "income_mean_abs_err": round(sum(abs(x) for x in di) / len(di), 2)}
