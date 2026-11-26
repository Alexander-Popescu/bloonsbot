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
    return sum(n * v for n, v in shot_values(gd, type_name, p1, p2).values())


_SHOTS: dict[tuple, dict[int, tuple[int, float]]] = {}


def shot_values(gd: "GameData", type_name: str, p1: int, p2: int) -> dict[int, tuple[int, float]]:
    """Per weapon slot of a tower that drops collectables: (MaxShots (1 when unset), the cash of one shot: its
    Collectables' MoneyRange mean x MoneyMultiplier) (canonical purchase order: path 1 tiers first; {}: an illegal
    combination)."""
    key = (id(gd), type_name, int(p1), int(p2))
    if key in _SHOTS:
        return _SHOTS[key]
    out: dict[int, tuple[int, float]] = {}
    try:
        rt = gd.resolved(type_name, (0,) * p1 + (1,) * p2)
    except Exception:  # noqa: BLE001 - illegal/unknown combo: no farm income assumed
        rt = None
    for slot, w in enumerate(rt.weapons if rt is not None else ()):
        if w is None:
            continue
        value = 0.0
        for t in w.walk():
            if t.type != "Collectable":
                continue
            mr = t.params.get("MoneyRange") or [0, 0]
            try:
                value += 0.5 * (float(mr[0]) + float(mr[-1])) * float(t.params.get("MoneyMultiplier", 1.0) or 1.0)
            except (TypeError, ValueError, IndexError):
                pass
        if value:
            out[slot] = (int(w.params.get("MaxShots") or 1), value)
    _SHOTS[key] = out
    return out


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
                from bloonsim.opponent.instant import IntervalHeads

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
        from bloonsim.opponent.sendinfer import _monkey_town_upgrade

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


# ---------------------------------------------------------------------- observed rush response profile
#: [kill.observed_profile] defaults: a response window opens at our first send while none is open and lasts
#: ``window_ticks`` (10 s; not extended by later sends, so a send stream gives successive windows); it counts as a rush
#: window when our sends in it cost at least ``min_cost`` (plain price); ``min_windows`` rush windows before the
#: observed profile replaces the pro-dataset prior
PROFILE_WINDOW_TICKS = 600
PROFILE_MIN_COST = 500.0
PROFILE_MIN_WINDOWS = 2
#: [kill.observed_profile] the reaction classifier's eco-stream window (``ReactionConfig.window_s`` 8 s; the trailing
#: 480-tick windows of ``eco_stream.json``): a window of our sends is an eco stream, never a rush window, when every
#: send in it is a plain eco group (``reactions.ECO_GROUP_SETS``, no camo / regrow) and its RBE is below the cap
#: (``power_policy.eco_stream_max_rbe``, 620: the pure-eco p95 of eco_stream.json). E10 match 11: every window before
#: r16 was our Red / Blue / Green / Yellow eco stream
PROFILE_ECO_WINDOW_TICKS = 480
#: his purchases never counted as a response to a rush (a farm tier is economy, not defence)
PROFILE_NOT_RESPONSES: frozenset[str] = frozenset({"BananaFarm"})


@dataclass(slots=True)
class ResponseWindow:
    start: int
    end: int
    cost: float = 0.0
    sends: int = 0
    rush: bool = False  # a send in it made the trailing eco window not an eco stream (or the eco rule is off)
    buys: int = 0  # new towers + tiers bought on his board inside the window (Banana Farms excluded)
    sells: int = 0  # towers of his that vanished inside the window
    powers: int = 0  # his power activations inside the window


@dataclass(slots=True)
class ResponseProfile:
    """[kill.observed_profile] How the opponent has answered our rushes this match (e10_match11: 0 purchases in any
    rush window all match, the kill finder's ``income`` set dropped a $810 kill at t10095 and held r9-r15 kills as
    fragile). Reads only the Observation (B4a): our sends (own accepted ``SendBloons`` results, else new entries of
    his incoming queue priced from our send menu), his visible board (a new tower or tier = a buy, a vanished tower =
    a sell; a Banana Farm placement or tier is never a buy: :data:`PROFILE_NOT_RESPONSES`) and his power banners. A
    window of our sends that is an eco stream by the reaction classifier's rule (:data:`PROFILE_ECO_WINDOW_TICKS`;
    ``eco_max_rbe`` > 0) is not a rush window: he was not tested, the pro prior stays. :meth:`kw` is the kill
    finder's ``observed_profile`` (``killfinder.observed_filter``)."""

    me: int
    window_ticks: int = PROFILE_WINDOW_TICKS
    min_cost: float = PROFILE_MIN_COST
    min_windows: int = PROFILE_MIN_WINDOWS
    #: reactions never skipped (None: killfinder.OBSERVED_KEEP)
    keep: tuple[str, ...] | None = None
    #: the classifier's eco-stream cap (``power_policy.eco_stream_max_rbe``); 0: every window counts by cost alone
    eco_max_rbe: float = 0.0
    #: RBE of one send of a bloonset (``reactions.send_rbe`` on the game data); None: the eco-group names alone
    rbe_of: Any = None
    windows: list[ResponseWindow] = field(default_factory=list)  # closed rush windows
    cur: ResponseWindow | None = None
    eco_windows: int = 0  # closed windows of at least min_cost that were our eco stream (not counted)
    _board: dict[int, tuple[int, int, str]] | None = None
    _queue: set[tuple[str, bool, bool, int]] = field(default_factory=set)
    _recent: list[tuple[int, float, bool]] = field(default_factory=list)  # (tick, rbe, plain eco group) of our sends

    @classmethod
    def from_knob(cls, me: int, knob: Any, *, gd: Any = None, eco_max_rbe: float = 0.0) -> "ResponseProfile":
        """From the behaviour knob ``kill.observed_profile`` (True or a dict of window_ticks / min_cost /
        min_windows / keep); ``gd`` / ``eco_max_rbe``: the reaction classifier's eco-stream rule (the live player
        passes its ``power_policy.eco_stream_max_rbe``)."""
        k = dict(knob) if isinstance(knob, dict) else {}
        out = cls(int(me), window_ticks=int(k.get("window_ticks", PROFILE_WINDOW_TICKS)),
                  min_cost=float(k.get("min_cost", PROFILE_MIN_COST)),
                  min_windows=int(k.get("min_windows", PROFILE_MIN_WINDOWS)), eco_max_rbe=float(eco_max_rbe or 0.0))
        if gd is not None:
            from bloonsim.opponent.instant import send_rbe

            def rbe_of(name: str) -> float:
                try:
                    return float(send_rbe(gd, name))
                except KeyError:
                    return 0.0

            out.rbe_of = rbe_of
        if "keep" in k:
            out.keep = tuple(str(r) for r in k.get("keep") or ())
        return out

    def _eco_mark(self, tick: int, sends: list[tuple[str, bool, bool]]) -> bool:
        """Add our ``sends`` at ``tick`` to the trailing eco window; True when that window is not an eco stream by
        the reaction classifier's rule (``ReactionPolicy.eco_stream``: every send a plain eco group, RBE below the
        cap), i.e. a rush. The rule off (cap 0): True."""
        if self.eco_max_rbe <= 0.0:
            return True
        from bloonsim.economy.sells import ECO_GROUP_SETS

        for name, camo, regrow in sends:
            eco = str(name) in ECO_GROUP_SETS and not camo and not regrow
            rbe = float(self.rbe_of(str(name))) if self.rbe_of is not None else 0.0
            self._recent.append((int(tick), rbe, eco))
        self._recent = [r for r in self._recent if int(tick) - r[0] <= PROFILE_ECO_WINDOW_TICKS]
        return not (all(r[2] for r in self._recent) and sum(r[1] for r in self._recent) < self.eco_max_rbe)

    def _our_sends(self, obs: "Observation") -> tuple[int, float, list[tuple[str, bool, bool]]]:
        from bloonsim.match.actions import SendBloons

        menu = {o.bloonset: o for o in (obs.send_menu or ())}

        def price(name: str, camo: bool, regrow: bool) -> float:
            o = menu.get(name)
            if o is None:
                return 0.0
            return float(o.cost) + (float(o.camo_cost or 0.0) if camo else 0.0) + (
                float(o.regrow_cost or 0.0) if regrow else 0.0)

        n_res, c_res, s_res = 0, 0.0, []
        for r in obs.action_results or ():
            a = r.action
            if r.accepted and isinstance(a, SendBloons) and int(r.player) == self.me:
                n_res += 1
                c_res += float((r.info or {}).get("cost") or price(a.bloonset, a.camo, a.regrow))
                s_res.append((str(a.bloonset), bool(a.camo), bool(a.regrow)))
        n_q, c_q, s_q = 0, 0.0, []
        q = obs.opponent_board.incoming_sends
        if q is not None:
            keys = set()
            for s in q:
                key = (str(s.bloonset), bool(s.camo), bool(s.regrow), int(s.queued_tick))
                keys.add(key)
                if key not in self._queue:
                    n_q += 1
                    c_q += price(s.bloonset, s.camo, s.regrow)
                    s_q.append(key[:3])
            self._queue = keys
        # both sources see the same sends when both work: the larger count / cost, never their sum
        return max(n_res, n_q), max(c_res, c_q), (s_res if n_res >= n_q else s_q)

    def update(self, obs: "Observation") -> None:
        tick = int(obs.tick)
        if self.cur is not None and tick >= self.cur.end:
            self._close()
        n, cost, sends = self._our_sends(obs)
        if n and self.cur is None:
            self.cur = ResponseWindow(start=tick, end=tick + int(self.window_ticks))
        towers = obs.opponent_board.towers
        board = None if towers is None else {int(t.id): (int(t.p1), int(t.p2), str(getattr(t, "type_name", "") or ""))
                                             for t in towers if t.kind == "tower"}
        w = self.cur
        if n and self._eco_mark(tick, sends) and w is not None:
            w.rush = True
        if w is not None:
            w.sends += n
            w.cost += cost
            if board is not None and self._board is not None:
                for tid, (p1, p2, kind) in board.items():
                    if kind in PROFILE_NOT_RESPONSES:  # a farm placement / tier is never a response
                        continue
                    old = self._board.get(tid)
                    if old is None:
                        w.buys += 1
                    elif (p1, p2) != old[:2]:
                        w.buys += max(1, p1 + p2 - old[0] - old[1])
                w.sells += sum(1 for tid in self._board if tid not in board)
            opp = 1 - self.me
            w.powers += sum(1 for e in obs.events or () if e.kind.value == "power_activated" and e.player == opp)
        if board is not None:
            self._board = board

    def _close(self) -> None:
        w, self.cur = self.cur, None
        if w is not None and w.cost >= self.min_cost:
            if w.rush:
                self.windows.append(w)
            else:  # our eco stream: he was not tested (the pro prior stays)
                self.eco_windows += 1

    def kw(self) -> dict[str, Any]:
        """The kill finder's ``observed_profile``: rush windows closed, the response kinds he has shown in them
        ("buy" / "sell" / "power") and his purchases per window."""
        shown = set()
        for w in self.windows:
            if w.buys:
                shown.add("buy")
            if w.sells:
                shown.add("sell")
            if w.powers:
                shown.add("power")
        n = len(self.windows)
        out: dict[str, Any] = {"windows": n, "min_windows": int(self.min_windows), "shown": tuple(sorted(shown)),
                               "buys_per_window": round(sum(w.buys for w in self.windows) / n, 2) if n else None,
                               "eco_windows": int(self.eco_windows)}
        if self.keep is not None:
            out["keep"] = tuple(self.keep)
        return out
