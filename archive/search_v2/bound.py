"""Search v2's upper bound of a node (``docs/league/SEARCH_V2.md`` §6.3, brief S4; the tightened form, S5).

``relax``: the best the cash can do with no defence need, no queue limit, fractional purchases and no leak, over the
node's remaining income payouts to the common tick ``Tc`` (the tick every end vector is moved to, A2): at the node's
tick and at each payout, all cash on hand is put, fractionally, into the eco option of best value per dollar when
that value exceeds 1, else kept.

    value per dollar of a send at tick u   = income_change x (payouts in (u, Tc] + payouts(h)) / cost
    value per dollar of a farm option      = (sf x cost + rate gain x (B(u) + rounds(h)) x FARM_COLLECT) / cost

The farm options (2026-11-13, after the first S4 run: a fractional single tier step, e.g. a farm's 3rd tier bought
without its 1st and 2nd, made the bound 2.4 times the best line and pruned nothing):

* a new farm: the whole chain from nothing to tier (a, b) (place + upgrades), its total cost and rate; any farm a
  line builds is one such chain, whose value per dollar is at most the best chain's; unlimited in number;
* a standing farm at (p1, p2): its upgrades to every reachable (a, b) from there, priced as the difference; one
  option per farm, at the best value per dollar of its upgrades, capped at its dearest upgrade's cost.

``sf`` is the game's sell price modifier. ``B(u)``: the rounds of bananas a farm bought at tick u still drops before
``Tc``, ``BANANA_ROUNDS x min(1, (Tc - u) / round length + 1/4)``; they come back as cash at once (reinvested). A
send's income is added to the income of every later payout. ``FW_h = cash(Tc) + sell + income x payouts(h) +
farm_rate x rounds(h) x FARM_COLLECT``, the measure of :meth:`ladder_lib.search2.Search2._fw_vec`. Defence spend
only lowers FW (``sf`` back), so the bound buys none.

The farm tables are read once per search: every eco tower of the loadout, every (p1, p2) with one path at most 2
(the crosspath rule) up to tier 4, priced on the root state with ``lab.answers.price_actions`` (a new tower's tiers
at its farm spot) and rated with ``economy.ledger.farm_rate``.

**Tightened** (§6.3, S5): with the defence staircase ``[(leak, Dmin)]`` (``mono.defence_frontier``, ideal timing from
the root), a completion ending with ``L0 - f`` lives still spends at least ``max(0, Dmin(f) - s)`` on defence (``s`` the
node's defence spend so far), of which ``1 - sf`` is lost: the bound is one triple per step of the staircase.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

SELL_FRAC = 0.8


class Bound:
    def __init__(self, search: Any, state: Any, me: int, gd: Any, loadout: Sequence[str], p2: Any, lp: Any) -> None:
        self.s = search
        self.p = p2
        self.lp = lp
        self.gd = gd
        #: the game's sell price modifier (``engine.towers.sell_value``); SELL_FRAC when the rules lack it
        self.sf = float(getattr(getattr(gd, "rules", None), "sell_price_modifier", SELL_FRAC) or SELL_FRAC)
        #: per eco type: {(a, b): cumulative price from nothing}, {(a, b): farm rate}
        self.price: dict[str, dict[tuple[int, int], float]] = {}
        self.farm_rate_of: dict[tuple, float] = {}
        self._farm_table(state, me, gd, loadout)
        #: new-farm chains (cost, rate) over every eco type and tier
        self.chains = [(c, self.farm_rate_of[(t, a, b)]) for t, pr in self.price.items() for (a, b), c in pr.items()
                       if c > 0]
        self.staircase: list[tuple[int, float]] = []  # S5: (leak, Dmin), leak ascending, Dmin descending
        self.L0 = 0
        self.calls = 0
        self._stand_cache: dict[tuple, list] = {}
        self.sets = {str(d.name): d for d in getattr(gd, "sends", ()) or ()}
        try:
            from bloonsim.constants import SEND_QUEUE_SIZE

            self.queue_size = int(SEND_QUEUE_SIZE)
        except Exception:  # noqa: BLE001
            self.queue_size = 6
        #: round 7 item 5: the farm powers' banana terms of the node being bounded ((extra rounds, [(boost, rounds)])),
        #: set by power_terms; his recorded sends (tick, bloonset, regrow) and his powers, set by search2_round, for
        #: Rubber to Gold's pop bound
        self._farm_pw: tuple[float, list[tuple[float, float]]] | None = None
        self.his_sends: list[tuple[int, str, bool]] = []
        self.his_powers: tuple[str, ...] | None = None
        self._nodes_of: dict[str, int] = {}
        self._pop_cache: dict[tuple, float] = {}
        self.on_stage()

    def on_stage(self) -> None:
        """The window's current round (``search.j``): its length for the banana estimate."""
        T = {int(k): int(v) for k, v in self.s.T_main.items()}
        j = int(self.s.j)
        self.round_len = float(max(1, T.get(j + 1, 0) - T.get(j, 0))) if j in T and (j + 1) in T else 1800.0

    def send_options(self, obs: Any) -> tuple[list[tuple[float, float, float]], int]:
        """The unlocked eco sends of ``obs`` as (cost now, income change, ticks one wave spawns for), and the waves we
        have queued against the opponent now."""
        out = []
        for x in (getattr(obs, "send_menu", None) or ()):
            if not x.unlocked or not float(x.income_change) > 0.0 or not float(x.cost) > 0.0:
                continue
            d = self.sets.get(str(x.bloonset))
            dur = max(1.0, (float(d.quantity) - 1.0) * float(d.interval) * 60.0) if d is not None else 1.0
            out.append((float(x.cost), float(x.income_change), dur))
        return out, 0

    def _farm_table(self, state: Any, me: int, gd: Any, loadout: Sequence[str]) -> None:
        from bloonsim.economy.ledger import farm_rate
        from bloonsim.economy.sells import ECO_TOWERS
        from bloonsim.lab.answers import NEW_TOWER, price_actions
        from bloonsim.match.actions import PlaceTower, UpgradeTower

        for t in dict.fromkeys(str(x) for x in loadout):
            if t not in ECO_TOWERS or t not in gd.towers:
                continue
            spots = (self.s.isrc.src.spots.get(t) or [(20.0, 20.0, "")])
            x, y = float(spots[0][0]), float(spots[0][1])
            price: dict[tuple[int, int], float] = {}
            for a in range(0, 5):
                for b in range(0, 5):
                    if a > 2 and b > 2:
                        continue
                    seq = [PlaceTower(t, x, y)] + [UpgradeTower(NEW_TOWER, 0)] * a + [UpgradeTower(NEW_TOWER, 1)] * b
                    try:
                        c = price_actions(state, me, gd, tuple(seq))
                    except Exception:  # noqa: BLE001
                        c = None
                    if c is None:
                        continue
                    price[(a, b)] = float(c)
                    try:
                        self.farm_rate_of[(t, a, b)] = float(farm_rate(gd, [(t, a, b)]))
                    except Exception:  # noqa: BLE001
                        self.farm_rate_of[(t, a, b)] = 0.0
            self.price[t] = price

    def farm_gain(self, item: Any) -> float:
        """The farm-rate gain of an eco place / upgrade item (for the child order)."""
        t = item.spot[0]
        if item.kind == "place":
            return self.farm_rate_of.get((t, 0, 0), 0.0)
        if item.kind == "up":
            to = item.key.rpartition("->")[2]
            try:
                na, nb = int(to[0]), int(to[1])
            except (ValueError, IndexError):
                return 0.0
            prev = (na - 1, nb) if na > 0 and self.farm_rate_of.get((t, na - 1, nb)) is not None else (na, nb - 1)
            return self.farm_rate_of.get((t, na, nb), 0.0) - self.farm_rate_of.get((t, prev[0], prev[1]), 0.0)
        return 0.0

    def standing(self, obs: Any) -> list[list[tuple[float, float]]]:
        """Per standing eco tower: its upgrades (cost from its tiers, rate gain) to every reachable tier."""
        out = []
        for tv in _towers(obs):
            t = str(tv.type_name)
            pr = self.price.get(t)
            if not pr:
                continue
            p = (int(tv.p1), int(tv.p2))
            key = (t, p)
            hit = self._stand_cache.get(key)
            if hit is None:
                base = pr.get(p)
                r0 = self.farm_rate_of.get((t, p[0], p[1]), 0.0)
                hit = []
                if base is not None:
                    for (a, b), c in pr.items():
                        if a >= p[0] and b >= p[1] and (a, b) != p and c > base:
                            hit.append((c - base, self.farm_rate_of.get((t, a, b), 0.0) - r0))
                self._stand_cache[key] = hit
            if hit:
                out.append(hit)
        return out

    def _bananas(self, u: int) -> float:
        left = max(0.0, float(self.s.Tc) - float(u)) / self.round_len
        b = float(self.p.BANANA_ROUNDS) * min(1.0, left + 0.25)
        fp = self._farm_pw
        if fp is not None:
            # round 7 item 5: Genetically Enhanced Crops (g extra rounds of every farm's bananas) and the farm
            # multipliers (Fertile / Better Soil, Dual Eco Boost: +m on at most `rounds` rounds of bananas each, the
            # extra rounds included; summed, so overlapping effects are over-counted: admissible)
            b2 = b + float(fp[0])
            b = b2 + sum(float(m) * min(float(r), b2) for m, r in fp[1])
        return b

    def relax(self, cash: float, income: float, farm_rate: float, sell: float, tick: int, next_pay: int,
              sends: Sequence[tuple], horizon: str, stand: Sequence[Sequence[tuple]] = (),
              queued: int = 0, log: dict | None = None) -> float:
        """``FW_h`` upper bound (module docstring); ``next_pay`` the tick of the next payout, ``sends`` (cost, income
        change[, ticks a wave spawns for]) of the unlocked eco sends, ``stand`` the standing farms' upgrade options
        (:meth:`standing`), ``queued`` our waves queued against the opponent now.

        The queue (item 4, 2026-11-13): at most ``SEND_QUEUE_SIZE`` waves wait and the head does not count while it
        spawns, and one wave spawns at a time, so at most ``SEND_QUEUE_SIZE + 1 - queued`` sends now plus one per
        (shortest unlocked wave's spawn time) until ``Tc`` are accepted in the window; fractional sends beyond that
        count are not bought."""
        self.calls += 1
        s = self.s
        Tc = int(s.Tc)
        durs = [float(x[2]) for x in sends if len(x) > 2 and x[0] > 0 and x[1] > 0]
        if durs:
            n_left = max(0.0, float(self.queue_size + 1 - int(queued))) + max(0.0, float(Tc - int(tick))) / min(durs)
        else:
            n_left = float("inf")
        per = int(round(s.payout))
        if horizon == "near":
            pay_h, rounds_h = s.near
        else:
            pay_h, rounds_h = s.ctx.end(s.j, Tc, s.gd)
        coll = float(self.lp.FARM_COLLECT)
        events = [int(tick)]
        u = int(next_pay)
        while u <= Tc:
            events.append(u)
            u += per
        fr = float(farm_rate)
        asset = float(sell)
        inc = float(income)
        c = float(cash)
        if int(s.j) >= int(self.p.SELL_FROM_ROUND):
            # sells are items: a line can sell its towers and spend the money on eco (run t7c, 2026-11-13 round 4:
            # Heli placed and sold twice, the refund put into a farm, FW end 252 over the bound that kept the sell
            # value as a fixed asset). The standing sell value is cash now (a sold tower's value counts 1:1 either way)
            c += asset
            asset = 0.0
        # integrality: a chain or an upgrade dearer than all the money the window can bring is never bought. That
        # money is at most M = (cash + income x payouts) / (1 - bananas per dollar of the best-rate chain), with no
        # send unlocked (a send raises the income: no cut then)
        M = float("inf")
        # round 4 item 4: the cut holds with sends unlocked too when no send pays back inside the window (its income
        # change times the payouts left <= its price): then a send never raises the money the window can bring.
        # Without it the relaxation bought 0.8 of a tier-4 farm chain (ratio 0.24 $/round per $) with 2493 $ on
        # DUAATBU r3 (b4c): the farm term 2938 against the best line's 882
        payback = any(x[0] > 0 and x[1] > 0 and float(x[1]) * float(len(events) - 1) > float(x[0]) for x in sends)
        if not payback:
            rmax = max((max(0.0, d) / cc for cc, d in self.chains), default=0.0)
            for g in stand:
                rmax = max([rmax] + [max(0.0, d) / cc for cc, d in g if cc > 0])
            rb = rmax * max(float(self.p.BANANA_ROUNDS), self._bananas(int(tick))) * coll  # farm powers included
            if rb < 1.0:
                sold = asset if int(s.j) >= int(self.p.SELL_FROM_ROUND) else 0.0  # sells fund purchases then
                M = (c + sold + inc * (len(events) - 1)) / (1.0 - rb)
        chains = [x for x in self.chains if x[0] <= M + 1e-6]
        stand = [[o for o in g if o[0] <= M + 1e-6] for g in stand]
        stand = [g for g in stand if g]
        caps = [max(o[0] for o in g) for g in stand]
        for k, u in enumerate(events):
            if k > 0:
                c += inc
            if c <= 0:
                continue
            left = len(events) - 1 - k  # payouts after u up to Tc
            bu = self._bananas(u)
            K = (bu + float(rounds_h)) * coll
            # (value per dollar, kind, gain per dollar, cap index, send price)
            opts: list[tuple[float, str, float, int, float]] = []
            for x in sends:
                cost, dinc = float(x[0]), float(x[1])
                if cost > 0 and dinc > 0 and n_left > 1e-9:
                    opts.append((dinc * (left + float(pay_h)) / cost, "send", dinc / cost, -1, cost))
            best_new = max(((self.sf * cc + max(0.0, d) * K) / cc, max(0.0, d) / cc) for cc, d in chains) \
                if chains else None
            if best_new is not None:
                opts.append((best_new[0], "farm", best_new[1], -1, 0.0))
            for gi, g in enumerate(stand):
                if caps[gi] <= 0:
                    continue
                b = max(((self.sf * cc + max(0.0, d) * K) / cc, max(0.0, d) / cc) for cc, d in g)
                opts.append((b[0], "farm", b[1], gi, 0.0))
            opts.sort(key=lambda o: -o[0])
            for v, kind, per_d, gi, cost_s in opts:
                if v <= 1.0 or c <= 0:
                    break
                if kind == "send":
                    if n_left <= 1e-9 or cost_s <= 0:
                        continue
                    amt = min(c, n_left * cost_s)
                    n_left -= amt / cost_s
                else:
                    amt = c if gi < 0 else min(c, caps[gi])
                    if gi >= 0:
                        caps[gi] -= amt
                c -= amt
                if kind == "send":
                    inc += per_d * amt
                    if log is not None:
                        log["send_spent"] = log.get("send_spent", 0.0) + amt
                        log["sends_bought"] = log.get("sends_bought", 0.0) + amt / cost_s
                else:
                    asset += self.sf * amt
                    dfr = per_d * amt
                    fr += dfr
                    c += dfr * bu * coll
                    if log is not None:
                        log["farm_spent"] = log.get("farm_spent", 0.0) + amt
                        log["bananas_in_window"] = log.get("bananas_in_window", 0.0) + dfr * bu * coll
        if log is not None:
            log.update({"events": len(events), "n_left_start": None if not durs else
                        max(0.0, float(self.queue_size + 1 - int(queued))) + max(0.0, float(Tc - int(tick))) / min(durs),
                        "sends_unlocked": [list(x) for x in sends], "pay_h": float(pay_h), "rounds_h": float(rounds_h),
                        "term_cash": c, "term_asset": asset, "term_income": inc * float(pay_h),
                        "term_farm": fr * float(rounds_h) * coll, "income_end": inc, "farm_rate_end": fr,
                        "M": None if M == float("inf") else M})
        return c + asset + inc * float(pay_h) + fr * float(rounds_h) * coll

    def explain(self, n: Any, horizon: str = "near") -> dict[str, Any]:
        """The bound's components at a node (round 4 item 4): the inputs (cash with the window's bananas and the
        pickups, income, farm rate, sell value, the unlocked sends, the queue) and the relaxation's purchases and
        terms (:meth:`relax` ``log``)."""
        s = self.s
        o = n.obs
        cash0 = float(o.me.cash or 0.0)
        inc = float(o.me.income or 0.0)
        sell = sum(float(t.sell_value or 0.0) for t in _towers(o))
        fr = s.isrc.src.farm_rate(o)
        tick = int(n.r.tick)
        nxt = tick + max(0, int(math.ceil(float(o.next_income_in or 0.0) * 60.0 - 1e-6)))
        sends, _ = self.send_options(o)
        try:
            queued = int(n.r.queued_against(s.me))
        except Exception:  # noqa: BLE001
            queued = 0
        dc, di = self.power_terms(o, inc)  # first: it sets the farm powers' banana terms
        ban = fr * self._bananas(tick) * float(self.lp.FARM_COLLECT)
        pick = sum(float(c.value) for c in (getattr(o.my_board, "collectables", None) or ()))
        log: dict[str, Any] = {"tick": tick, "Tc": int(s.Tc), "cash": cash0, "standing_bananas": ban,
                               "pickups": pick, "income": inc, "farm_rate": fr, "sell": sell, "queued": queued,
                               "sf": self.sf, "chains_best_ratio": [list(x) for x in sorted(self.chains, key=lambda x: -(float(x[1]) / max(1e-9, float(x[0]))))][:6]}
        log["powers_cash"], log["powers_income"] = dc, di
        log["farm_powers"] = self._farm_pw
        log["value"] = self.relax(cash0 + ban + pick + dc, inc + di, fr, sell, tick, nxt, sends, horizon,
                                  self.standing(o), queued, log=log)
        return log

    #: round 6: the most one use of an economy power adds (the power descriptions, game_data PowerDefinitions):
    #: ("inc", k): income + k; ("inc_round", k): income + k x round; ("cash_round", k): cash + k x round; ("amp",):
    #: cash + the income (the next payout doubled); ("copy", cap): income up to cap.
    #: Round 7 item 5, the rest of the economy powers (WeaponDefinitions/EconomyPower/*.weapon):
    #: ("farm", m, R): every farm's bananas x (1 + m) for R rounds (TowerModifier CollectableMoney, RoundDuration R;
    #: counted as R + 1 rounds: the use's own round may be partly covered); ("farm_rounds", g): every farm fires g
    #: rounds of bananas at once (WeaponBurstFire MaxShotsMult g); ("budget", f, s): sends cost x f for s seconds
    #: (ApplyBloonSpawnModifier BloonCostMultiplier); ("per_pop", k, s, cap): k $ per pop on our field for s seconds,
    #: at most cap per use (GrantCashPerPop; cap = the task's 50000 constant). A rule may be a tuple of rules.
    #: A power still not listed makes the bound unbounded (UNBOUNDED_CASH): admissible, no pruning.
    ECO_POWER_MAX = {"EconomyPower_SaltedWounds": ("inc", 100.0), "EconomyPower_EcoBoost": ("inc_round", 4.0),
                     "EconomyPower_ImprovedEcoBoost": ("inc_round", 5.0),
                     "EconomyPower_SuperEcoBoost": ("inc_round", 6.0),
                     "EconomyPower_CashInjection": ("cash_round", 50.0), "EconomyPower_EcoAmplifier": ("amp",),
                     "EconomyPower_CopyEco": ("copy", 550.0),
                     "EconomyPower_FertileSoil": ("farm", 0.40, 2.0),
                     "EconomyPower_BetterSoil": ("farm", 0.30, 3.0),
                     "EconomyPower_DualEcoBoost": (("farm", 0.25, 3.0), ("inc_round", 3.0)),
                     "EconomyPower_GeneticallyEnhancedCrops": ("farm_rounds", 2.0),
                     "EconomyPower_BudgetBloons": ("budget", 0.5, 15.0),
                     "EconomyPower_RubberToGold": ("per_pop", 3.0, 15.0, 50000.0)}
    UNBOUNDED_CASH = 1.0e7
    #: his bloon powers that change neither the number nor the kind of the bloons on our field (speed, health only);
    #: with any other one (Crowded Bloons, Jam Packed, Upgrade Bloons, ...) Rubber to Gold falls back to its cap
    POP_NEUTRAL_BLOON_POWERS = ("Boost", "TurboMoabs", "BeefyMoabs")

    def _tree_nodes(self, name: str) -> int:
        """Pop events one bloon of type ``name`` can give: itself and every child bloon below it (one
        CBloonPoppedEvent per bloon popped, children included)."""
        v = self._nodes_of.get(name)
        if v is None:
            d = self.gd.bloons.get(name)
            v = 1 + sum(self._tree_nodes(str(c)) for c in (getattr(d, "children", ()) or ())) if d is not None else 1
            self._nodes_of[name] = v
        return v

    def pops_bound(self, o: Any) -> float | None:
        """At most how many bloons can pop on our field from ``o`` to the window's end: the bloons on the field, the
        waves queued against us, his recorded sends from 30 s back to Tc, and the natural rounds from the current one
        to the window's last, each counted with every child; a regrowing bloon x (1 + its tree x the window / the
        regrow interval). None when his bloon powers can add or rank up bloons (no data bound then)."""
        hp = self.his_powers
        if hp is None:
            hp = tuple(str(p.power) for p in (getattr(o.opponent, "powers", None) or ()))
        for p in hp:
            if str(p).startswith("BloonPower_") and not any(k in str(p) for k in self.POP_NEUTRAL_BLOON_POWERS):
                return None
        try:
            from bloonsim.constants import REGROW_INTERVAL_S
        except Exception:  # noqa: BLE001
            REGROW_INTERVAL_S = 1.0
        tick, Tc, j = int(o.tick), int(self.s.Tc), int(self.s.j)
        win_s = max(0.0, float(Tc - tick)) / 60.0 + 15.0
        regrow_k = win_s / max(1e-3, float(REGROW_INTERVAL_S))

        def cnt(name: str, regrow: bool) -> float:
            n = float(self._tree_nodes(name))
            return n * (1.0 + n * regrow_k) if regrow else n

        total = 0.0
        for b in (getattr(o.my_board, "bloons", None) or ()):
            total += cnt(str(b.type_name), bool(b.regrow))
        for w in (getattr(o.my_board, "incoming_sends", None) or ()):
            d = self.sets.get(str(w.bloonset))
            if d is not None:
                total += float(d.quantity) * cnt(str(d.bloon), bool(w.regrow))
        key = (int(o.round), j, Tc, tick // 600)
        nat = self._pop_cache.get(key)
        if nat is None:
            nat = 0.0
            for rd in getattr(self.gd, "rounds", ()) or ():
                if int(o.round) <= int(rd.index) <= j + 1:
                    for w in rd.waves:
                        nat += float(w.count) * cnt(str(w.bloon), bool(w.is_regen))
            for at, bs, rg in self.his_sends:
                if (tick // 600) * 600 - 1800 <= int(at) <= Tc:
                    d = self.sets.get(str(bs))
                    if d is not None:
                        nat += float(d.quantity) * cnt(str(d.bloon), bool(rg))
            self._pop_cache[key] = nat
        return total + nat

    def power_terms(self, o: Any, inc: float) -> tuple[float, float]:
        """(cash, income) the node's economy powers with uses left can add at most in the window (round 6, with
        ``ECO_POWER_ITEMS``: the search uses them); sabotage powers add nothing to our measure. Sets the farm powers'
        banana terms (:meth:`_bananas`) for the node."""
        self._farm_pw = None
        if not getattr(self.p, "ECO_POWER_ITEMS", False):
            return 0.0, 0.0
        # the window ends in round j + 1 (Tc = its start + two payouts): a use there gets that round's number
        rnd = float(max(1, int(self.s.j) + 1))
        dc = di = 0.0
        amp = 0
        g = 0.0
        boosts: list[tuple[float, float]] = []
        for pw in getattr(o.me, "powers", None) or ():
            name = str(pw.power)
            u = int(getattr(pw, "uses_left", 0) or 0)
            if u <= 0 or not name.startswith("EconomyPower_"):
                continue
            rule0 = self.ECO_POWER_MAX.get(name)
            if rule0 is None:
                return self.UNBOUNDED_CASH, 0.0
            for rule in (rule0 if isinstance(rule0[0], tuple) else (rule0,)):
                if rule[0] == "inc":
                    di += float(rule[1]) * u
                elif rule[0] == "inc_round":
                    di += float(rule[1]) * rnd * u
                elif rule[0] == "cash_round":
                    dc += float(rule[1]) * rnd * u
                elif rule[0] == "copy":
                    di += max(0.0, float(rule[1]) - float(inc))
                elif rule[0] == "amp":
                    amp += u
                elif rule[0] == "farm":
                    boosts.append((float(rule[1]), (float(rule[2]) + 1.0) * u))
                elif rule[0] == "farm_rounds":
                    g += float(rule[1]) * u
                elif rule[0] == "budget":
                    # the saving: (1 - f) of the price of every eco send the queue accepts in s seconds, per use
                    sends, _ = self.send_options(o)
                    eco = [x for x in sends if x[0] > 0 and x[1] > 0]
                    if eco:
                        n_s = float(self.queue_size + 1) + float(rule[2]) * 60.0 / max(1.0, min(x[2] for x in eco))
                        dc += (1.0 - float(rule[1])) * max(x[0] for x in eco) * n_s * u
                elif rule[0] == "per_pop":
                    pops = self.pops_bound(o)
                    per_use = float(rule[3]) if pops is None else min(float(rule[3]), float(rule[1]) * pops)
                    dc += per_use * u
        if amp:
            dc += float(inc + di) * amp
        if g > 0 or boosts:
            self._farm_pw = (g, boosts)
        return dc, di

    def node(self, n: Any, defspend: float | None = None) -> list[tuple[int, float, float]]:
        """The bound of a node: a list of (lives, FW near, FW end) triples (one, or one per staircase step)."""
        s = self.s
        o = n.obs
        cash = float(o.me.cash or 0.0)
        inc = float(o.me.income or 0.0)
        sell = sum(float(t.sell_value or 0.0) for t in _towers(o))
        fr = s.isrc.src.farm_rate(o)
        tick = int(n.r.tick)
        nxt = tick + max(0, int(math.ceil(float(o.next_income_in or 0.0) * 60.0 - 1e-6)))
        sends, _ = self.send_options(o)
        try:
            queued = int(n.r.queued_against(s.me))
        except Exception:  # noqa: BLE001
            queued = 0
        lives = 0 if n.dead else max(0, int(n.r.lives(s.me)))
        dc, di = self.power_terms(o, inc)  # first: it sets the farm powers' banana terms (_bananas)
        # the bananas the standing farms still drop in the window and the pickups on the field come as cash now
        cash += fr * self._bananas(tick) * float(self.lp.FARM_COLLECT) + \
            sum(float(c.value) for c in (getattr(o.my_board, "collectables", None) or ()))
        cash, inc = cash + dc, inc + di
        return self.triples(lives, cash, inc, fr, sell, tick, nxt, sends,
                            float(n.defspend if defspend is None else defspend), self.standing(o), queued)

    def triples(self, lives: int, cash: float, inc: float, fr: float, sell: float, tick: int, nxt: int,
                sends: Sequence[tuple], defspend: float,
                stand: Sequence[Sequence[tuple]] = (), queued: int = 0) -> list[tuple[int, float, float]]:
        if not self.staircase or not self.p.BOUND_TIGHT:
            return [(lives, self.relax(cash, inc, fr, sell, tick, nxt, sends, "near", stand, queued),
                     self.relax(cash, inc, fr, sell, tick, nxt, sends, "end", stand, queued))]
        out = []
        floor_leak = self.L0 - lives  # the window cannot end with more lives than now
        st = self.staircase
        for k, (leak_k, dmin) in enumerate(st):
            hi = st[k + 1][0] if k + 1 < len(st) else None  # this step holds for f in [leak_k, hi)
            if hi is not None and hi <= floor_leak:
                continue
            f = max(int(leak_k), floor_leak)
            lost = (1.0 - self.sf) * max(0.0, float(dmin) - float(defspend))
            c2 = max(0.0, cash - lost)
            out.append((self.L0 - f, self.relax(c2, inc, fr, sell, tick, nxt, sends, "near", stand, queued),
                        self.relax(c2, inc, fr, sell, tick, nxt, sends, "end", stand, queued)))
        if not out:
            out = [(lives, self.relax(cash, inc, fr, sell, tick, nxt, sends, "near", stand, queued),
                    self.relax(cash, inc, fr, sell, tick, nxt, sends, "end", stand, queued))]
        return out


def dominated(triples: Sequence[tuple], F: Sequence[tuple], tol: float = 1e-6) -> bool:
    """Every triple of a bound is dominated (>= on every component) by some member of F."""
    for tr in triples:
        if not any(all(float(f[i]) >= float(tr[i]) - tol for i in range(len(tr))) for f in F):
            return False
    return True


def _towers(obs: Any) -> list[Any]:
    return [t for t in (getattr(obs.my_board, "towers", None) or ()) if str(getattr(t, "kind", "tower")) == "tower"]


__all__ = ["Bound", "SELL_FRAC", "dominated"]
