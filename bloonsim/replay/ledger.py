"""[ledger] The record-side cash rules: what moves a player's cash and income between his GT samples, read from
the replay record alone (no field simulation). One model for the extractor's ``cash_before`` (``replay.record``
``fill_cash``) and the ladder's record-side P (``tools/ladder_lib/precord.py``).

A record (``replay.record.extract``'s fields ``actions``, ``series``, ``rounds``, ``collects``, ``lives``) under the
game data of its ruleset. Every source of the engine (``match.economy.CashSource``) and where it is priced:

* own decisions (:meth:`Ledger.effect`): placements and upgrades at ``replay.record.buy_price`` (the round term,
  the opponent's Price Gouge x1.5 for 15 s, the first Monkey Village ``Cost`` aura in range: :func:`village_discounts`);
  sells at ``trunc(f32(spent x SellPriceModifier))`` of the priced spend, a bank tier's sale plus its balance
  (:class:`BankTrack`); sends at ``match.sends.quote``'s cost (CamoCostMod / RegenCostMod on a non-MOAB send, the
  sender's own spawn modifiers: Budget Bloons x0.5, Camo Regrow Efficiency x0.6 on the camo / regrow factors, for
  their 15 s) and eco (``bloon_spawn_income_mul``, Monkey Town x(1 +/- MTIM) while a village of 3/x stands, Budget
  Bloons' IncomeNegativeMultiplier); economy powers from their weapon files (:func:`power_effects`): MoneyChange
  (Cash Injection), IncomeChange (Eco Boost family, Dual Eco Boost, Copy Eco's copy of the opponent's last sampled
  income), IncomeOverTime (Eco Amplifier: the next payout x2), GiveCashForLeaks (Salted Wounds: +10 income per life
  the victim's record loses in the 25 s, at most 100, :data:`LEAK_REPORT_LAG_TICKS` later), TowerModifier
  CollectableMoney (Better / Fertile Soil, Dual Eco Boost: the farms' pickups and deposits x1.3 / 1.4 / 1.25 until
  the round ``RoundDuration`` after the cast), GrantCashPerPop (Rubber to Gold: its pops are not in a record, so a
  span crossing its window is unpriced);
* payouts: ``income x`` the opponent's Eco Choke / Eco Nerf multiplier (:data:`CASH_MULT_POWERS`) x the Eco
  Amplifier's factor, on the payout ticks the caller gives (the phase is the caller's: ``replay.record``
  ``fit_payout_shift``, ``precord.RecordP.resolve``);
* pickups (event 31, ``collects``): each collectable id decodes to its dropping tower and round; its value is that
  tower's Collectable at its tiers then (``MoneyRange`` + round x ``MoneyRangeIncreasePerRound``, x
  ``CollectableIncomeMul``, truncated), x the CollectableMoney modifier active at the pickup, x ``MoneyMultiplier``,
  truncated, x the opponent's cash multiplier on FarmCollectable;
* round-start tower payments (:func:`round_start_pay`, :data:`ROUND_PAY_LAG`): Wired Funds, a bank's +30 / +80
  income;
* bank deposits, interest and withdrawals (:class:`BankTrack`): deposits of the bank weapon's Collectable on its
  spread cadence (``window / MaxShots`` from the reset at the round start or the placement), x1.1 interest at each
  round start, capped at MaxMoney; a record carries no withdrawal (a spectator sees none), so a withdrawal is a cash
  jump at a sample that the banks' balance explains (:meth:`Ledger.withdrawals`).
"""

from __future__ import annotations

import bisect
import itertools
import math
from typing import Any, Mapping, Sequence

from bloonsim.f32 import f32

#: the opponent's powers that scale the victim's cash sources (``AddCashMult`` tasks, ``powers_sabotage.money_multiplier``):
#: (multiplier, duration s, sources left alone) from ``WeaponDefinitions/SabotagePower/SabotagePower_EcoChoke.weapon``
#: (0.0 for 5.5 s, not SellTower / Task / Tax / PerPop / PerLeak) and ``..._EcoNerf.weapon`` (0.5 for 12 s, every
#: source). The record stamps the caster's message; the victim's field applies it a few ticks later
CASH_MULT_POWERS = {"SabotagePower_EcoChoke": (0.0, 5.5, ("SellTower", "Task", "Tax", "PerPop", "PerLeak")),
                    "SabotagePower_EcoNerf": (0.5, 12.0, ())}
#: a round-start payment lands this many ticks after the record's round start (the field's round start follows the
#: host's HostStartingARound the record stamps; DUEKHHY/1: run P 676 at the start, the record's next sample +73)
ROUND_PAY_LAG = 1
#: Salted Wounds: a life the victim's record loses reaches the caster's income this many ticks later (the victim's
#: field reports its leaks every 1.0 s, ``powers_economy.LEAK_REPORT_PERIOD``, then network event 63). DUAATBU/1
#: (the one use in the ZOMG pool, 10 leaks): the caster's samples bound it to 43 .. 55; the report timer's phase is
#: not in the record. Used only for a record without ``leak_reports`` (extractor < 15, traces)
LEAK_REPORT_LAG_TICKS = 50
#: [leak-reports] a record with the victim's leak reports (event 63): the caster's income is credited this many ticks
#: after a report's stamp (0: at it; ``psource --leaks`` measures it)
LEAK_MSG_LAG_TICKS = 0
#: a use's reports are those stamped within its DurationTime plus this (the reporter's copy starts when the power
#: reaches the victim, and reports once a second until DurationTime is over)
LEAK_REPORT_SLACK_TICKS = 180
#: a bank deposit's tick is known to within this many ticks (the record's round-start and placement stamps): the
#: balance is carried as [deposits up to t - J, deposits up to t + J]
BANK_JITTER_TICKS = 6
#: a cash jump at a sample of at least this, with a bank holding a balance, is looked at as a withdrawal
WITHDRAW_MIN = 100.0
#: a jump matches a set of banks when it lies in their balance interval widened by this
WITHDRAW_TOL = 20.0
#: at most this many banks are combined to explain one jump
WITHDRAW_MAX_BANKS = 4
#: a decision / pickup stamped at most this many ticks after a sample may already be in it (the message lags the GT;
#: ``tools/ladder_lib/precord.RecordP.JITTER_TICKS``): a jump such a stamp explains is not a withdrawal
STAMP_JITTER_TICKS = 10
#: [bank-stamp] a jump no set of banks explains is matched once more with each stamp-jitter prefix's rest
#: (:meth:`Ledger._jitter_explains`): inside one bank's interval exactly, or a set's no wider than 2 x WITHDRAW_TOL
#: (banks at their cap). False switches it off. (DUEKHAP/1 13634's Razor Rotors, at a model cash of 192 without it,
#: is paid by bank 9's 1675 at 13514: no refused purchase is known in the records)
WITHDRAW_STAMP_BESIDE = True
#: [bank-low] a jump no set of banks explains is still one standing bank's withdrawal when it lies between this share
#: of the bank's rule balance and that balance (the rule over-fills some banks: OPEN_ISSUES, the deposit cadence);
#: 0 switches it off. A named parameter: the cash is the jump either way, only the balance after it changes
WITHDRAW_LOW_SHARE = 0.5
_TRAP = "bloon trap"


# ------------------------------------------------------------------------------------------------------------------
# record helpers
# ------------------------------------------------------------------------------------------------------------------

def starts_of(rec: Mapping[str, Any], slot: int) -> dict[int, int]:
    """round -> trace tick of the slot's recorded round start (slot 0's when its own is missing)."""
    out = {}
    for x in rec.get("rounds") or ():
        st = list(x.get("start") or []) + [None, None]
        t = st[int(slot)] if st[int(slot)] is not None else st[0]
        if t is not None:
            out[int(x["round"])] = int(t)
    return out


def _seq(p1: int, p2: int) -> tuple[int, ...]:
    return (0,) * int(p1) + (1,) * int(p2)


def _resolved(gd: Any, typ: str, p1: int, p2: int) -> Any:
    try:
        return gd.resolved(str(typ), _seq(p1, p2))
    except Exception:  # noqa: BLE001 - unknown tower / illegal combo
        return None


def has_bank(gd: Any, typ: str, p1: int, p2: int) -> bool:
    """Tower ``[typ, p1, p2]`` holds a bank (a weapon with ``MaxMoney``: the Banana Farm's Monkey Bank tiers)."""
    return bank_weapon(gd, typ, p1, p2) is not None


def bank_weapon(gd: Any, typ: str, p1: int, p2: int) -> Any:
    """The bank weapon (``MaxMoney``) of tower ``[typ, p1, p2]`` (``collectables._bank_params``), or None."""
    rt = _resolved(gd, typ, p1, p2)
    for w in (rt.weapons if rt is not None else ()):
        if w is not None and "MaxMoney" in w.params:
            return w
    return None


def _cost_auras(gd: Any, typ: str, p1: int, p2: int) -> list[tuple[tuple[float, float], float]]:
    """((a, b), range) of every aura task (``TowerModifier`` with a ``Cost`` pair) of tower ``[typ, p1, p2]``."""
    rt = _resolved(gd, typ, p1, p2)
    out = []
    for w in (rt.weapons if rt is not None else ()):
        if w is None:
            continue
        for t in w.walk():
            cost = (t.params.get("Modifier") or {}).get("Cost") if t.type == "TowerModifier" else None
            if cost is not None:
                out.append(((float(cost[0]), float(cost[1])), float(t.params.get("Range", 0.0))))
    return out


def village_discounts(acts: Sequence[Mapping[str, Any]], gd: Any) -> dict[int, tuple[tuple[float, float], int]]:
    """Decision index -> ((a, b), village ordinal) for every PlaceTower / UpgradeTower bought inside a standing aura
    with a ``Cost`` pair of the buyer's own other towers (the Monkey Village: ``Cost [0.9, 0]``, ``Range`` 120), as
    ``match.tower_price`` / ``modifiers.combine_auras`` apply it: the first such aura in placement order whose centre
    lies within ``Range`` of the buying tower's position (``d^2 <= R^2``), never the tower's own. Not modelled: the
    source's own range modifiers (none in a plain village's stack), the aura's ``TargetingFilter`` (none in the game's
    village), ``ApplyToUserTower``."""
    if not any(a.get("type") == "PlaceTower" and a.get("tower_type") == "MonkeyVillage" for a in acts):
        return {}
    boards: list[dict[int, list[Any]]] = [{}, {}]
    out: dict[int, tuple[tuple[float, float], int]] = {}
    for i in sorted(range(len(acts)), key=lambda i: int(acts[i]["tick"])):
        e = acts[i]
        p, typ, k = int(e["p"]), e.get("type"), e.get("tower")
        if p not in (0, 1) or k is None:
            continue
        k = int(k)
        bd = boards[p]
        if typ in ("PlaceTower", "UpgradeTower"):
            pos = (e.get("x"), e.get("y")) if typ == "PlaceTower" else (tuple(bd[k][1:3]) if k in bd else (None, None))
            if pos[0] is not None:
                for vk in sorted(bd):
                    if vk == k:
                        continue
                    vt, vx, vy, v1, v2 = bd[vk]
                    hit = None
                    for pair, rng in _cost_auras(gd, vt, v1, v2):
                        if (float(pos[0]) - float(vx)) ** 2 + (float(pos[1]) - float(vy)) ** 2 <= rng * rng:
                            hit = pair
                            break
                    if hit is not None:
                        out[i] = (hit, vk)
                        break
        if typ == "PlaceTower":
            bd[k] = [str(e.get("tower_type")), e.get("x"), e.get("y"), 0, 0]
        elif typ == "UpgradeTower" and k in bd and e.get("path") in (0, 1):
            bd[k][3 + int(e["path"])] += 1
        elif typ == "SellTower":
            bd.pop(k, None)
    return out


def round_start_weapons(gd: Any, typ: str, p1: int, p2: int) -> list[tuple[Any, Any]]:
    """(weapon spec, task) of every MoneyChange / IncomeChange / auto-collected Collectable task under a weapon of
    tower ``[typ, p1, p2]`` that fires once per round start: ``AllowFiringOnlyOnRoundStart`` with a ``TotalAmmo``
    (refilled at the round-start event only, ``engine.weapons._round_start_reload``: the Cobra's Wired Funds) or
    ``FiresOnRoundEnd`` (fired at the round start, ``engine.weapons._fire_on_round_start``: a bank's income)."""
    rt = _resolved(gd, typ, p1, p2)
    out = []
    for w in (rt.weapons if rt is not None else ()):
        if w is None:
            continue
        p = w.params
        if not ((p.get("AllowFiringOnlyOnRoundStart") and p.get("TotalAmmo") is not None) or p.get("FiresOnRoundEnd")):
            continue
        for t in w.walk():
            if t.type in ("MoneyChange", "IncomeChange") or (t.type == "Collectable" and t.params.get("AutoCollect")
                                                             and not t.params.get("Bank")):
                out.append((w, t))
    return out


def _collectable_money(gd: Any, tp: Mapping[str, Any], rnd: int) -> float:
    """``collectables._values_at_fire``'s money: ``trunc(f32(lerp(MoneyRange + round x MoneyRangeIncreasePerRound)
    x CollectableIncomeMul))``, the draw at the range's mean (one value in every game file)."""
    mr = tp.get("MoneyRange") or [0, 0]
    lo, hi = f32(float(mr[0])), f32(float(mr[-1]))
    ip = tp.get("MoneyRangeIncreasePerRound")
    if ip is not None:
        lo = f32(f32(f32(float(int(rnd))) * f32(float(ip[0]))) + lo)
        hi = f32(f32(f32(float(int(rnd))) * f32(float(ip[-1]))) + hi)
    mul = f32(float(getattr(gd.rules, "collectable_income_mul", 1.0)))
    return float(math.trunc(f32(f32(0.5 * (float(lo) + float(hi))) * mul)))


def _collect(value: float, mod: tuple[float, float] | None, mm: float) -> float:
    """``collectables._collect_amount``: ``trunc(f32(Mod.CollectableMoney(value) x MoneyMultiplier))``."""
    v = float(value)
    if mod is not None:
        v = float(f32(f32(v * float(mod[0])) + float(mod[1])))
    return float(math.trunc(f32(v * float(mm))))


def round_start_pay(gd: Any, typ: str, p1: int, p2: int, rnd: int, income: float) -> tuple[float, float]:
    """(cash, income change) tower ``[typ, p1, p2]`` gives its owner at the start of round ``rnd``: each
    :func:`round_start_weapons` task as ``powers_economy.money_change`` / ``eco_income_change`` /
    ``collectables`` (AutoCollect: paid at once) compute it, the tower-RNG draw at the range's mean."""
    cash = inc = 0.0
    rf = f32(float(rnd)) if int(rnd) > 0 else 1.0
    for _w, t in round_start_weapons(gd, typ, p1, p2):
        tp = t.params
        mr = tp.get("MoneyRange") or [0, 0]
        if t.type == "Collectable":
            cash += _collect(_collectable_money(gd, tp, rnd), None, float(tp.get("MoneyMultiplier", 1.0)))
            continue
        v = f32(f32(0.5 * (float(mr[0]) + float(mr[-1]))) * f32(float(tp.get("MoneyMultiplier", 1.0))))
        mpr = f32(float(tp.get("MoneyPerRound", 0.0)))
        if t.type == "MoneyChange":
            if mpr != 0.0:
                v = f32(v + f32(mpr * rf))
            eco = f32(float(tp.get("MoneyEcoMult", 0.0)))
            if eco != 0.0:
                v = f32(float(income) * float(eco) + float(v))
            mx = f32(float(tp.get("MaxMoney", -1.0)))
            if mx > 0.0 and not mx > v:
                v = mx
            cash += float(v)
        else:
            if mpr > 0.0:
                v = f32(v + f32(mpr * rf))
            inc += float(f32(f32(float(gd.rules.bonus_income_mul)) * v))
    return cash, inc


def drop_value(gd: Any, typ: str, p1: int, p2: int, rnd: int) -> tuple[float | None, float, bool]:
    """(money, MoneyMultiplier, auto-collected) of one pickup a tower ``[typ, p1, p2]`` dropped in round ``rnd``: the
    mean money of its hand-collected Collectable tasks (no bank, no AutoCollect) weighted by the weapons' MaxShots
    (one value in every farm file); (None, 1, False) for a tower without one."""
    rt = _resolved(gd, typ, p1, p2)
    vals: list[tuple[float, float, float]] = []
    auto = False
    for w in (rt.weapons if rt is not None else ()):
        if w is None or w.params.get("MaxMoney"):
            continue
        n = float(w.params.get("MaxShots") or 1)
        if any(t.type == "RBEProjectile" for t in w.walk()):
            continue  # a Bloon Trap: its collectable's money is the RBE it caught (``rbe_money``), not in the data
        for t in w.walk():
            if t.type != "Collectable" or t.params.get("Bank"):
                continue
            if t.params.get("AutoCollect"):
                auto = True
                continue
            vals.append((n, _collectable_money(gd, t.params, rnd), float(t.params.get("MoneyMultiplier", 1.0))))
    if not vals:
        return None, 1.0, auto
    tot = sum(v[0] for v in vals)
    return sum(v[0] * v[1] for v in vals) / tot, sum(v[0] * v[2] for v in vals) / tot, auto


def power_tasks(gd: Any, name: str) -> list[Any]:
    """Every task (``walk``) of the power's agent weapon (``match.powers.power_weapon``)."""
    from bloonsim.match.powers import power_weapon

    pd = gd.powers.get(str(name))
    if pd is None:
        return []
    w = power_weapon(gd, pd)
    return list(w.walk()) if w is not None else []


def power_effects(gd: Any, name: str) -> dict[str, Any]:
    """The cash-relevant tasks of a power (cached per game data): ``income`` [IncomeChange params], ``money``
    [MoneyChange params], ``amplify`` [(NumPersists, IncomeMultiplier)], ``leaks`` [GiveCashForLeaks params], ``soil``
    [((a, b), RoundDuration, tower types)], ``spawn`` [ApplyBloonSpawnModifier params], ``pops`` [GrantCashPerPop
    params], ``other`` (task types this module does not price that touch cash)."""
    cache = getattr(gd, "_ledger_power_cache", None)
    if cache is None:
        cache = {}
        try:
            object.__setattr__(gd, "_ledger_power_cache", cache)
        except Exception:  # noqa: BLE001 - a frozen / slotted object: no cache
            pass
    if name in cache:
        return cache[name]
    out: dict[str, Any] = {"income": [], "money": [], "amplify": [], "leaks": [], "soil": [], "spawn": [], "pops": []}
    for t in power_tasks(gd, name):
        p = t.params
        if t.type == "IncomeChange":
            out["income"].append(dict(p))
        elif t.type == "MoneyChange":
            out["money"].append(dict(p))
        elif t.type == "IncomeOverTime":
            out["amplify"].append((int(p.get("NumPersists", 0)), float(p.get("IncomeMultiplier", 1.0))))
        elif t.type == "GiveCashForLeaks":
            out["leaks"].append(dict(p))
        elif t.type == "GrantCashPerPop":
            out["pops"].append(dict(p))
        elif t.type == "ApplyBloonSpawnModifier" and str(p.get("Affects", "PlayerSent")) == "PlayerSent":
            if any(k in p for k in ("BloonCostMultiplier", "CamoCostMultiplier", "RegrowCostMultiplier",
                                    "IncomeNegativeMultiplier", "IncomePositiveMultiplier")):
                out["spawn"].append(dict(p))
        elif t.type == "TowerModifier":
            cm = (p.get("Modifier") or {}).get("CollectableMoney")
            if cm is not None:
                inc = ((p.get("TargetingFilter") or {}).get("Include") or {}).get("TowerType") or []
                out["soil"].append(((float(cm[0]), float(cm[1])), int(p.get("RoundDuration", 0)), tuple(inc)))
    cache[name] = out
    return out


# ------------------------------------------------------------------------------------------------------------------
# the bank
# ------------------------------------------------------------------------------------------------------------------

def _sale_explains(mv: Mapping[str, Any], rest: float) -> bool:
    """[bank-sale] The move sold a bank (``bank_sale`` [lo, hi]: its balance interval, the midpoint priced) and
    ``rest`` (the sample less the move) lies within the interval's half-width plus :data:`WITHDRAW_TOL`."""
    bs = mv.get("bank_sale")
    if not bs:
        return False
    return abs(float(rest)) <= 0.5 * (float(bs[1]) - float(bs[0])) + WITHDRAW_TOL


def bank_cycle_ticks(window: float, max_shots: int) -> float | None:
    """[bank-cycle] Ticks between two deposits of a bank weapon: its spread cooldown ``window / MaxShots`` (s) counted in
    whole ticks, plus the wind-up tick: ``ceil(cooldown * 60) + 1``. Trace swamp 132955 s1 tower 611 (every deposit
    of rounds 10-17): cooldown 5.71 / 5.29 / 5.08 ticks -> 7, 8.25 / 8.64 -> 10, 10.02 / 10.51 / 10.88 -> 12, 19.69 ->
    21 (the engine's weapon gives the same gaps). The old reading ``window / MaxShots`` itself over-filled a bank by up
    to a third between two withdrawals (tier-4 banks: MaxShots 118). None without a bank weapon."""
    if max_shots <= 0:
        return None
    cd = (float(window) / max(1, int(max_shots))) * 60.0
    return float(math.ceil(cd - 1e-4) + 1)


class BankTrack:
    """One bank tower's balance over the record: deposits on the weapon's spread cadence, interest at each round start,
    MaxMoney cap, withdrawals (set by :meth:`Ledger.withdrawals`), its sale. ``balance(t)`` = (low, high): the
    deposits up to ``t - BANK_JITTER_TICKS`` / up to ``t + BANK_JITTER_TICKS``; a mid-round tier change that swaps the
    bank weapon in (a farm becoming a bank) is bounded by "one deposit on the next tick, then none until the next round
    start" (low, [bank-swap]) and "a fresh reset at the upgrade" (high)."""

    def __init__(self, led: "Ledger", slot: int, ordinal: int) -> None:
        self.led, self.slot, self.ordinal = led, int(slot), int(ordinal)
        self.withdrawn: list[int] = []  # ticks the balance went to 0
        self._cache: dict[tuple[int, int], tuple[float, float]] = {}
        self._events = self._build()

    def _build(self) -> list[tuple[int, int, Any]]:
        """Sorted (tick, order, what): tier changes (0), round starts (1), the sale (2)."""
        led = self.led
        ev: list[tuple[int, int, Any]] = []
        for i in led.own(self.slot):
            a = led.acts[i]
            if a.get("tower") is None or int(a["tower"]) != self.ordinal:
                continue
            t = int(a["tick"])
            if a["type"] == "PlaceTower":
                ev.append((t, 0, ("place", str(a.get("tower_type")))))
            elif a["type"] == "UpgradeTower" and a.get("path") in (0, 1):
                ev.append((t, 0, ("upgrade", int(a["path"]))))
            elif a["type"] == "SellTower":
                ev.append((t, 2, ("sell", None)))
        for r, t in led.starts[self.slot].items():
            ev.append((int(t), 1, ("round", int(r))))
        ev.sort(key=lambda x: (x[0], x[1]))
        return ev

    def _run(self, t_end: int, shift: int, mode_hi: bool) -> float:
        """The balance at the end of trace tick ``t_end`` with every deposit moved by ``shift`` ticks."""
        led, gd = self.led, self.led.gd
        typ, p1, p2 = None, 0, 0
        bal = 0.0
        shots = 0
        cd_ticks = None  # ticks between deposits
        next_shot = None
        max_shots = 0
        cap = 0.0
        mult = 1.0
        deposit = 0.0
        rnd = 0
        window = 0.0
        withdrawn = sorted(self.withdrawn)
        wi = 0
        alive = False

        def params() -> tuple[Any, int, float, float, float]:
            w = bank_weapon(gd, typ, p1, p2) if typ is not None else None
            if w is None:
                return None, 0, 0.0, 1.0, 0.0
            dep = 0.0
            for tk in w.walk():
                if tk.type == "Collectable" and tk.params.get("Bank"):
                    dep = _collectable_money(gd, tk.params, rnd)
            return (w, int(w.params.get("MaxShots", 1) or 1), float(w.params.get("MaxMoney", 0.0)),
                    float(w.params.get("InterestMultiplier", 1.0)), dep)

        def reset(t: int) -> None:
            nonlocal shots, cd_ticks, next_shot
            shots = 0
            cd_ticks = bank_cycle_ticks(window, max_shots)
            # [bank-cycle] the first deposit of a round comes one cycle after the reset, less the tick the reset ran in
            next_shot = (float(t) + cd_ticks - 1.0) if cd_ticks else None

        def deposit_until(t: int) -> None:
            nonlocal bal, shots, next_shot, wi
            while next_shot is not None and shots < max_shots and next_shot + shift <= t:
                q = next_shot + shift
                while wi < len(withdrawn) and withdrawn[wi] < q:
                    bal = 0.0
                    wi += 1
                mod = led.soil_at(self.slot, int(q), "BananaFarm")
                bal += _collect(deposit, mod, 1.0)
                if cap > 0:
                    bal = min(bal, cap)
                shots += 1
                next_shot = next_shot + cd_ticks
            while wi < len(withdrawn) and withdrawn[wi] <= t:
                bal = 0.0
                wi += 1

        for t, _o, (what, x) in self._events:
            if t > t_end:
                break
            if alive:
                deposit_until(t)
            if what == "round":
                rnd = int(x)
                window = led.spawn_window(rnd)
                if alive and max_shots > 0:
                    if cap > 0 or mult != 1.0:
                        bal = float(math.trunc(f32(f32(float(bal)) * f32(float(mult)))))
                        if cap > 0:
                            bal = min(bal, cap)
                    reset(t)
                continue
            if what == "place":
                typ, alive = x, True
                rnd = led.round_of(self.slot, t)
                window = led.spawn_window(rnd)
                w, max_shots, cap, mult, deposit = params()
                if w is not None:
                    reset(t)
                continue
            if what == "upgrade":
                old_max = max_shots
                had = old_max > 0
                if x == 0:
                    p1 += 1
                else:
                    p2 += 1
                w, max_shots, cap, mult, deposit = params()
                if w is None:
                    next_shot = None
                    continue
                if not had:  # the bank weapon is swapped in mid-round
                    if mode_hi:
                        reset(t)
                    else:
                        # [bank-swap] the swap fires at once (WINDUP at the upgrade, a deposit on the next tick:
                        # trace swamp 132955 s1 tower 611, swap 11996, deposit 11997); the low bound holds that one
                        # deposit and none after it this round
                        cd_ticks = bank_cycle_ticks(window, max_shots)
                        shots, next_shot = max(0, max_shots - 1), (float(t + 1) if cd_ticks else None)
                    continue
                from bloonsim.engine.weapons import rescale_shots

                shots = rescale_shots(shots, -old_max, max_shots)
                last = (next_shot - cd_ticks) if (next_shot is not None and cd_ticks) else t
                cd_ticks = bank_cycle_ticks(window, max_shots)
                # [bank-cycle] the weapon keeps its timer through the upgrade: the next deposit is one new cycle after
                # the last one, or on the tick after the upgrade when that is already past (trace swamp 132955 s1
                # tower 611, 2/3 -> 2/4 at 15066: one gap of 16 between the 21-tick and the 12-tick cycles)
                next_shot = max(float(t + 1), last + cd_ticks) if cd_ticks else None
                continue
            if what == "sell":
                deposit_until(t)
                alive = False
                return bal if t <= t_end else bal
        if alive:
            deposit_until(t_end)
        return bal

    def balance(self, t: int) -> tuple[float, float]:
        key = (int(t), len(self.withdrawn))
        if key not in self._cache:
            j = int(BANK_JITTER_TICKS)
            lo = self._run(int(t), j, False)
            hi = self._run(int(t), -j, True)
            self._cache[key] = (min(lo, hi), max(lo, hi))
        return self._cache[key]

    def standing(self, t: int) -> bool:
        placed = sold = None
        for tt, _o, (what, _x) in self._events:
            if what == "place" and placed is None:
                placed = tt
            if what == "sell":
                sold = tt
        return placed is not None and placed <= int(t) and (sold is None or sold > int(t))


# ------------------------------------------------------------------------------------------------------------------
# the ledger
# ------------------------------------------------------------------------------------------------------------------

class Ledger:
    """The record-side cash model of one record (module docstring). ``rec``: the record's ``actions``, ``series``,
    ``rounds``, ``collects``, ``lives`` (as cut by the caller); ``gd``: its ruleset's game data."""

    def __init__(self, rec: Mapping[str, Any], gd: Any) -> None:
        from bloonsim.replay import record as RR

        self.rec, self.gd = rec, gd
        self.acts: list[dict[str, Any]] = list(rec.get("actions") or [])
        self.series = {str(s): list(((rec.get("series") or {}).get(str(s))) or []) for s in (0, 1)}
        self.starts = {s: starts_of(rec, s) for s in (0, 1)}
        self._sorted_starts = {s: sorted(self.starts[s].items(), key=lambda x: x[1]) for s in (0, 1)}
        self.rules = gd.rules
        self.bounds = (float(self.rules.min_give_cash_amount), float(self.rules.max_give_cash_amount))
        self.start = (float(self.rules.initial_cash), float(self.rules.initial_income))
        self.discounts = village_discounts(self.acts, gd)
        self._own = {s: sorted((i for i, e in enumerate(self.acts) if int(e["p"]) == s),
                               key=lambda i: int(self.acts[i]["tick"])) for s in (0, 1)}
        self._own_t = {s: [int(self.acts[i]["tick"]) for i in self._own[s]] for s in (0, 1)}
        self._picks = {s: sorted(((rec.get("collects") or {}).get(str(s)) or ()), key=lambda r: int(r[0]))
                       for s in (0, 1)}
        self._picks_t = {s: [int(r[0]) for r in self._picks[s]] for s in (0, 1)}
        # the opponent's cash multipliers per victim: (start, end, multiplier, sources left alone)
        self.cash_mults: dict[int, list[tuple[int, int, float, tuple]]] = {0: [], 1: []}
        self.gouged: dict[int, list[int]] = {0: [], 1: []}
        self.spawn_mods: dict[int, list[tuple[int, int, dict]]] = {0: [], 1: []}
        self.soils: dict[int, list[tuple[int, int, tuple[float, float], tuple]]] = {0: [], 1: []}
        self.amplify: dict[int, list[tuple[int, int, float]]] = {0: [], 1: []}
        self.unpriced_windows: dict[int, list[tuple[int, int, str]]] = {0: [], 1: []}
        self.leak_income: dict[int, list[tuple[int, float]]] = {0: [], 1: []}
        gname, _gm, gticks = RR.PRICE_GOUGE
        for i, a in enumerate(self.acts):
            if a.get("type") != "ActivatePower" or int(a["p"]) not in (0, 1):
                continue
            p, t, name = int(a["p"]), int(a["tick"]), str(a.get("power") or "")
            spec = CASH_MULT_POWERS.get(name)
            if spec is not None:
                self.cash_mults[1 - p].append((t, t + int(round(spec[1] * 60)), spec[0], spec[2]))
            if name == gname:
                self.gouged[1 - p].append(t)
            fx = power_effects(gd, name)
            for sp in fx["spawn"]:
                self.spawn_mods[p].append((t, t + int(round(float(sp.get("Duration", 0.0)) * 60)), sp))
            r = int(a.get("r") or 0)
            for pair, rd, types in fx["soil"]:
                end_round = r + int(rd)
                t_end = self.starts[p].get(end_round)
                self.soils[p].append((t, int(t_end) if t_end is not None else 1 << 40, pair, types))
            for n, m in fx["amplify"]:
                self.amplify[p].append((t, max(1, int(n)), float(m)))
            for pp in fx["pops"]:
                self.unpriced_windows[p].append((t, t + int(round(float(pp.get("Duration", 0.0)) * 60)) + 1,
                                                 f"{name} (pops)"))
            for lk in fx["leaks"]:
                self.leak_income[p] += self._leak_income(p, t, lk)
        for s in (0, 1):
            self.leak_income[s].sort()
        self.deltas = self._deltas()
        self._banks: dict[int, dict[int, BankTrack]] = {}
        self._withdrawals: dict[int, list[dict[str, Any]]] = {}

    # -------------------------------------------------------------------------------------------------------------
    def own(self, slot: int) -> list[int]:
        return self._own[int(slot)]

    def round_of(self, slot: int, t: int) -> int:
        r = 0
        for rr, tt in self._sorted_starts[int(slot)]:
            if int(tt) <= int(t):
                r = int(rr)
            else:
                break
        return r

    def spawn_window(self, rnd: int) -> float:
        cache = self.__dict__.setdefault("_windows", {})
        if rnd not in cache:
            from bloonsim.engine.spawning import spawn_window

            rs = self.gd.rounds
            cache[rnd] = float(spawn_window(rs[int(rnd)], self.rules)) if 0 <= int(rnd) < len(rs) else 0.0
        return cache[rnd]

    def mult_at(self, slot: int, tick: int, source: str) -> float:
        """The product of the opponent's cash multipliers on ``slot``'s ``source`` ("IncomeTick" payouts,
        "FarmCollectable" pickups, "Task" powers) active at ``tick``."""
        m = 1.0
        for a, b, mult, black in self.cash_mults.get(int(slot), ()):
            if a <= int(tick) < b and source not in black:
                m *= float(mult)
        return m

    def soil_at(self, slot: int, tick: int, typ: str) -> tuple[float, float] | None:
        """The CollectableMoney modifier on ``slot``'s towers of ``typ`` at ``tick`` (not stackable: the first)."""
        for a, b, pair, types in self.soils.get(int(slot), ()):
            if a <= int(tick) < b and (not types or typ in types):
                return pair
        return None

    def _leak_income(self, p: int, t: int, lk: Mapping[str, Any]) -> list[tuple[int, float]]:
        """Salted Wounds by ``p`` at ``t``: (tick, income) for every life the victim's record loses in the task's
        ``DurationTime``, ``IncomePerRBE`` each (a leak's lives = its RBE), up to ``IncomeCap``."""
        v = 1 - int(p)
        per = float(lk.get("IncomePerRBE", 0.0))
        cap = float(lk.get("IncomeCap", 0.0))
        dur = int(round(float(lk.get("DurationTime", 1.0)) * 60))
        reps = self.rec.get("leak_reports")
        if reps is not None:
            # [leak-reports] the victim's batched reports (event 63, extractor v15): the caster is paid at each
            # report, IncomePerRBE x its RBE (+ IncomePerLeak x leaks), capped (``powers_economy._on_leak_message``)
            per_leak = float(lk.get("IncomePerLeak", 0.0))
            self.__dict__["leak_lag"] = int(LEAK_MSG_LAG_TICKS)
            out, given = [], 0.0
            for t1, n_leaks, rbe in reps.get(str(v)) or ():
                if not (int(t) < int(t1) <= int(t) + dur + int(LEAK_REPORT_SLACK_TICKS)):
                    continue
                inc = float(f32(per * f32(float(rbe)))) + float(f32(per_leak * f32(float(n_leaks))))
                if cap > 0 and given + inc > cap:
                    inc = float(f32(cap - given))
                if inc <= 0:
                    break
                given += inc
                out.append((int(t1) + int(LEAK_MSG_LAG_TICKS), float(inc)))
            return out
        rows = list(((self.rec.get("lives") or {}).get(str(v))) or [])
        out, given = [], 0.0
        for (t0, l0), (t1, l1) in zip(rows, rows[1:]):
            if not (int(t) <= int(t1) <= int(t) + dur) or int(l1) >= int(l0):
                continue
            inc = per * float(int(l0) - int(l1))
            if cap > 0 and given + inc > cap:
                inc = cap - given
            if inc <= 0:
                break
            given += inc
            out.append((int(t1) + int(LEAK_REPORT_LAG_TICKS), float(inc)))
        return out

    # -------------------------------------------------------------------------------------------------------------
    def _deltas(self) -> list[tuple[Any, ...]]:
        """Per decision its effect: ("add", cash, income change) / ("copy", income, never_reduce, cash) / ("bank_sale",
        sell value, ordinal) / ("unpriced", why)."""
        from bloonsim.match.sends import find_send, is_moab_class
        from bloonsim.replay import record as RR

        rules, towers, gd = self.rules, self.gd.towers, self.gd
        _gn, gmult, gticks = RR.PRICE_GOUGE
        spm = f32(float(rules.sell_price_modifier))
        exact_sell = float(getattr(rules, "round_sell_price_modifier", 0.0) or 0.0) == 0.0
        eco_mul = float(rules.bloon_spawn_income_mul) * float(rules.bonus_income_mul)
        mt_type, mt_path, mt_tier = ("MonkeyVillage", 0, 3)
        try:
            from bloonsim.unknowns import UnknownsConfig

            mt_type, mt_path, mt_tier = UnknownsConfig().monkey_town_upgrade
        except Exception:  # noqa: BLE001
            pass
        spent: list[dict[int, float | None]] = [{}, {}]
        tiers: list[dict[int, list[Any]]] = [{}, {}]
        out: list[tuple[Any, ...]] = [("add", 0.0, 0.0)] * len(self.acts)
        for i in sorted(range(len(self.acts)), key=lambda i: int(self.acts[i]["tick"])):
            e = self.acts[i]
            typ, p, k, t = e["type"], int(e["p"]), e.get("tower"), int(e["tick"])
            if p not in (0, 1):
                continue
            if typ in ("PlaceTower", "UpgradeTower"):
                g = self.gouged[p]
                j = bisect.bisect_right(sorted(g), t) - 1
                mult = gmult if j >= 0 and t < sorted(g)[j] + gticks else 1.0
                d = self.discounts.get(i)
                if d is not None:
                    mult *= float(d[0][0])
                if typ == "PlaceTower":
                    cost = RR.buy_price(rules, towers, "place", e.get("tower_type"), rnd=int(e.get("r") or 0),
                                        cost_mult=mult)
                elif e.get("tier") is None:
                    cost = None
                else:
                    cost = RR.buy_price(rules, towers, "upgrade", e.get("tower_type"), int(e["path"]), int(e["tier"]),
                                        int(e.get("r") or 0), cost_mult=mult)
                out[i] = ("unpriced", f"{typ} {e.get('tower_type')} unpriced") if cost is None else \
                    ("add", -float(cost), 0.0)
                if k is not None:
                    k = int(k)
                    if typ == "PlaceTower":
                        spent[p][k] = cost
                        tiers[p][k] = [str(e.get("tower_type")), 0, 0]
                    else:
                        prev = spent[p].get(k)
                        spent[p][k] = None if prev is None or cost is None else prev + cost
                        if k in tiers[p] and e.get("path") in (0, 1):
                            tiers[p][k][1 + int(e["path"])] += 1
            elif typ == "SellTower":
                s = spent[p].get(int(k)) if k is not None else None
                tw = tiers[p].pop(int(k), None) if k is not None else None
                if s is None or not exact_sell:
                    out[i] = ("unpriced", "sell of an unpriced spend")
                else:
                    v = float(int(math.trunc(f32(f32(float(s)) * spm))))
                    if tw is not None and has_bank(gd, tw[0], tw[1], tw[2]):
                        out[i] = ("bank_sale", v, int(k))
                    else:
                        out[i] = ("add", v, 0.0)
            elif typ == "SendBloons":
                sd = find_send(gd, str(e.get("bloonset") or ""))
                if sd is None:
                    out[i] = ("unpriced", f"send {e.get('bloonset')} without a definition")
                    continue
                moab = is_moab_class(gd, sd.bloon)
                mods = [m for a0, b0, m in self.spawn_mods[p] if a0 <= t < b0]
                m = 1.0
                for x in mods:
                    m = f32(m * f32(float(x.get("BloonCostMultiplier", 1.0))))
                if not moab:
                    if e.get("camo"):
                        c = f32(rules.camo_cost_mod)
                        for x in mods:
                            c = f32(c * f32(float(x.get("CamoCostMultiplier", 1.0))))
                        m = f32(m * c)
                    if e.get("regen"):
                        r_ = f32(rules.regen_cost_mod)
                        for x in mods:
                            r_ = f32(r_ * f32(float(x.get("RegrowCostMultiplier", 1.0))))
                        m = f32(m * r_)
                cost = float(f32(m * f32(float(sd.cost))))
                base = float(f32(float(sd.income_change)))
                town = any(tw[0] == mt_type and int(tw[1 + int(mt_path)]) >= int(mt_tier) for tw in tiers[p].values())
                if town:
                    mt = float(rules.monkey_town_income_multiplier)
                    eco = float(f32(((1.0 + mt) if base >= 0.0 else (1.0 - mt)) * base))
                else:
                    eco = base
                if mods:
                    neg = pos = 1.0
                    for x in mods:
                        neg = f32(neg * f32(float(x.get("IncomeNegativeMultiplier", 1.0))))
                        pos = f32(pos * f32(float(x.get("IncomePositiveMultiplier", 1.0))))
                    eco = float(f32(eco * (neg if eco < 0.0 else pos)))
                out[i] = ("add", -cost, eco * eco_mul)
            elif typ == "WithdrawBank":
                out[i] = ("unpriced", "a recorded bank withdrawal")
            elif typ == "ActivatePower":
                out[i] = self._power_effect(e)
        return out

    def _power_effect(self, e: Mapping[str, Any]) -> tuple[Any, ...]:
        """An own power's immediate effect: MoneyChange (cash, ``Task`` source), IncomeChange (income; Copy Eco: the
        opponent's last sampled income, ``powers_economy._mirror_income``)."""
        name = str(e.get("power") or "")
        fx = power_effects(self.gd, name)
        rnd = int(e.get("r") or 0)
        rf = f32(float(rnd)) if rnd > 0 else 1.0
        cash = inc = 0.0
        copy = None
        for p in fx["money"]:
            mr = p.get("MoneyRange") or [0, 0]
            v = f32(f32(0.5 * (float(mr[0]) + float(mr[-1]))) * f32(float(p.get("MoneyMultiplier", 1.0))))
            mpr = f32(float(p.get("MoneyPerRound", 0.0)))
            if mpr != 0.0:
                v = f32(v + f32(mpr * rf))
            if float(p.get("MoneyEcoMult", 0.0) or 0.0) != 0.0:
                return ("unpriced", f"{name}: MoneyEcoMult")
            mx = f32(float(p.get("MaxMoney", -1.0)))
            if mx > 0.0 and not mx > v:
                v = mx
            cash += float(v) * self.mult_at(int(e["p"]), int(e["tick"]), "Task")
        for p in fx["income"]:
            mr = p.get("MoneyRange") or [0, 0]
            d = f32(f32(0.5 * (float(mr[0]) + float(mr[-1]))) * f32(float(p.get("MoneyMultiplier", 1.0))))
            mpr = f32(float(p.get("MoneyPerRound", 0.0)))
            if mpr > 0.0:
                d = f32(d + f32(mpr * rf))
            inc += float(f32(f32(float(self.rules.bonus_income_mul)) * d))
            if p.get("CopyOpponentsEco"):
                opp = [r for r in self.series.get(str(1 - int(e["p"]))) or () if r[2] is not None
                       and int(r[0]) <= int(e["tick"])]
                if not opp:
                    return ("unpriced", f"{name}: no sample of the opponent's income")
                b = float(opp[-1][2])
                mm = float(f32(float(p.get("MoneyMultiplier", 1.0))))
                cap = float(p.get("CopyCap", 10000.0))
                copy = (cap if mm * b > cap else b * mm, bool(p.get("NeverReduce")))
        if copy is not None:
            return ("copy", copy[0], copy[1], cash, inc)
        return ("add", cash, inc)

    # -------------------------------------------------------------------------------------------------------------
    def board(self, slot: int, t: int) -> dict[int, list[Any]]:
        """``{ordinal: [type, p1, p2, x, y, spent | None]}`` standing at the end of trace tick ``t``."""
        board: dict[int, list[Any]] = {}
        for i in self._own[int(slot)]:
            a = self.acts[i]
            if int(a["tick"]) > int(t):
                break
            k = a.get("tower")
            if k is None:
                continue
            k = int(k)
            d = self.deltas[i]
            dc = d[1] if d[0] == "add" else (d[1] if d[0] == "bank_sale" else None)
            typ = a.get("type")
            if typ == "PlaceTower":
                board[k] = [str(a.get("tower_type")), 0, 0, a.get("x"), a.get("y"), None if dc is None else -float(dc)]
            elif typ == "UpgradeTower" and k in board and a.get("path") in (0, 1):
                board[k][1 + int(a["path"])] += 1
                board[k][5] = None if dc is None or board[k][5] is None else board[k][5] - float(dc)
            elif typ == "SellTower":
                board.pop(k, None)
        return board

    def _tiers_at(self, slot: int, ordinal: int, t: int) -> list[Any] | None:
        """[type, p1, p2] of the slot's tower ``ordinal`` at the end of tick ``t`` (its last tiers when sold)."""
        out = None
        for i in self._own[int(slot)]:
            a = self.acts[i]
            if int(a["tick"]) > int(t):
                break
            if a.get("tower") is None or int(a["tower"]) != int(ordinal):
                continue
            if a["type"] == "PlaceTower":
                out = [str(a.get("tower_type")), 0, 0]
            elif a["type"] == "UpgradeTower" and out is not None and a.get("path") in (0, 1):
                out[1 + int(a["path"])] += 1
        return out

    def _tier_ticks(self, slot: int, ordinal: int, t: int) -> list[int]:
        """The ticks (<= ``t``) of the slot's upgrades of tower ``ordinal``, in order."""
        out = []
        for i in self._own[int(slot)]:
            a = self.acts[i]
            if int(a["tick"]) > int(t):
                break
            if a.get("tower") is not None and int(a["tower"]) == int(ordinal) and a["type"] == "UpgradeTower":
                out.append(int(a["tick"]))
        return out

    def pickup_value(self, slot: int, tick: int, key: Sequence[Any]) -> tuple[float | None, str]:
        """The cash one pickup (decoded id ``[ordinal, round, index]``) pays at ``tick`` (module docstring), before the
        opponent's cash multiplier; (None, why) when it cannot be priced."""
        memo = self.__dict__.setdefault("_pv", {})
        mk = (int(slot), int(tick), tuple(key))
        if mk not in memo:
            v = self._pickup_value(slot, tick, key)
            if v[0] is None and v[1] == _TRAP:
                memo[mk] = (0.0, "probe")  # the move below values this pickup at 0
                tv = self._trap_value(slot, int(tick))
                v = (tv, "a Bloon Trap's catch, pinned by the next sample") if tv is not None else \
                    (None, "a Bloon Trap's catch (the RBE it caught is not in a record)")
            elif v[0] is None and v[1].startswith("ambiguous:"):
                cands = [float(c) for c in v[1].split(":", 1)[1].split(",")]
                memo[mk] = (0.0, "probe")
                tv = self._trap_value(slot, int(tick))
                if tv is None:
                    v = (None, f"a pickup of a farm upgraded since its drop (values {cands}; no sample pins it)")
                else:
                    c = min(cands, key=lambda x: abs(x - tv))
                    v = (c, f"a pickup of a farm upgraded since its drop: {c:g} of {cands}, pinned by the next "
                            f"sample")
            memo[mk] = v
        return memo[mk]

    def _trap_value(self, slot: int, tick: int) -> float | None:
        """A Bloon Trap pickup at ``tick``: the cash the move from the sample before it to the first sample at or
        after it lacks (fitted payouts), when that move is priced and the lack is not negative."""
        rows = [r for r in self.series.get(str(int(slot))) or () if r[1] is not None and r[2] is not None]
        prev = [r for r in rows if int(r[0]) < int(tick)]
        nxt = [r for r in rows if int(r[0]) >= int(tick)]
        if not prev or not nxt:
            return None
        a, b = prev[-1], nxt[0]
        mv = self.move(int(slot), int(a[0]), float(a[1]), float(a[2]), int(b[0]))
        if mv.get("cash") is None:
            return None
        lack = float(b[1]) - float(mv["cash"])
        return round(lack, 2) if lack > -0.5 else None

    def _pickup_value(self, slot: int, tick: int, key: Sequence[Any]) -> tuple[float | None, str]:
        k, rnd = key[0], int(key[1])
        if k is None:
            return None, "a pickup of an unknown tower"
        tw = self._tiers_at(slot, int(k), int(tick))
        if tw is None:
            return None, "a pickup of a tower not placed"
        rt = _resolved(self.gd, tw[0], int(tw[1]), int(tw[2]))
        if rt is not None and any(w is not None and any(t.type == "RBEProjectile" for t in w.walk())
                                  for w in rt.weapons):
            return None, _TRAP
        v, mm, auto = drop_value(self.gd, tw[0], int(tw[1]), int(tw[2]), rnd)
        if v is None and not auto:
            # upgraded since the drop (a farm turned bank): the tiers it held since the drop could have happened (the
            # drop round's start, or the last pickup of the same id: an upgrade restarts the index, DUDOKRY/1 12490)
            # that drop a hand-collected banana; one value is used, several are pinned by the next sample
            cands = self._drop_candidates(slot, int(k), rnd, int(tick), key)
            if len(cands) == 1:
                return cands[0], ""
            if cands:
                return None, "ambiguous:" + ",".join(f"{c:g}" for c in cands)
        if v is None:
            return (0.0, "auto-collected (paid at the round start)") if auto else (None, f"a pickup of {tw[0]}")
        return _collect(v, self.soil_at(slot, int(tick), tw[0]), mm), ""

    def _drop_candidates(self, slot: int, k: int, rnd: int, tick: int, key: Sequence[Any]) -> list[float]:
        """The distinct values of a pickup of tower ``k`` under each tier it held between the earliest moment the
        drop could have happened and the pickup (see :meth:`_pickup_value`)."""
        t_from = self.starts[int(slot)].get(int(rnd))
        rows, ts = self._picks[int(slot)], self._picks_t[int(slot)]
        for row in rows[:bisect.bisect_left(ts, int(tick))]:
            if any(list(q) == list(key) for q in (row[2] or ())):
                t_from = int(row[0])
        if t_from is None:
            return []
        ticks = [int(t_from)] + [q for q in self._tier_ticks(slot, k, int(tick)) if q > int(t_from)]
        out: list[float] = []
        for q in ticks:
            tw0 = self._tiers_at(slot, k, q)
            if tw0 is None:
                continue
            v, mm, _auto = drop_value(self.gd, tw0[0], int(tw0[1]), int(tw0[2]), rnd)
            if v is not None:
                c = _collect(v, self.soil_at(slot, int(tick), tw0[0]), mm)
                if c not in out:
                    out.append(c)
        return out

    # -------------------------------------------------------------------------------------------------------------
    def banks(self, slot: int) -> dict[int, BankTrack]:
        """The slot's bank towers (every ordinal that held a bank tier), by ordinal."""
        if int(slot) not in self._banks:
            out: dict[int, BankTrack] = {}
            seen = set()
            for i in self._own[int(slot)]:
                a = self.acts[i]
                if a.get("tower") is None or a["type"] not in ("PlaceTower", "UpgradeTower"):
                    continue
                k = int(a["tower"])
                if k in seen:
                    continue
                tw = self._tiers_at(slot, k, int(a["tick"]))
                if tw is not None and has_bank(self.gd, tw[0], int(tw[1]), int(tw[2])):
                    seen.add(k)
                    out[k] = BankTrack(self, int(slot), k)
            self._banks[int(slot)] = out
        return self._banks[int(slot)]

    def bank_balance(self, slot: int, t: int) -> tuple[float, float, dict[int, tuple[float, float]]]:
        """(low, high, per bank) of the slot's standing banks' balances at the end of tick ``t``, after the inferred
        withdrawals (:meth:`withdrawals`)."""
        self.withdrawals(slot)
        per = {k: b.balance(int(t)) for k, b in self.banks(slot).items() if b.standing(int(t))}
        return sum(v[0] for v in per.values()), sum(v[1] for v in per.values()), per

    def _jitter_explains(self, slot: int, t0: int, c0: float, i0: float, t1: int, c1: float,
                         pays: Sequence[int] | None, rests: list[float] | None = None) -> bool:
        """The move from the sample at ``t0`` to the one at ``t1`` leaves less than :data:`WITHDRAW_MIN` once the
        own decisions / pickups stamped within :data:`STAMP_JITTER_TICKS` after ``t0`` are taken as already in that
        sample, or those after ``t1`` as already in it (each prefix tried). ``rests``: filled with each tried
        prefix's rest (sample - move), for a withdrawal with a stamp beside it (:meth:`withdrawals`)."""
        J = int(STAMP_JITTER_TICKS)
        own = [i for i in self._own[int(slot)]]
        early = [i for i in own if int(t0) < int(self.acts[i]["tick"]) <= int(t0) + J]
        late = [i for i in own if int(t1) < int(self.acts[i]["tick"]) <= int(t1) + J]
        early, late = early[:4], late[:4]
        p_early = self.pickups_in(slot, int(t0), int(t0) + J)[:4]
        p_late = self.pickups_in(slot, int(t1), int(t1) + J)[:4]
        if not (early or late or p_early or p_late):
            return False
        for a in range(len(early) + 1):
            for b in range(len(late) + 1):
                for pa in range(len(p_early) + 1):
                    for pb in range(len(p_late) + 1):
                        if a == b == pa == pb == 0:
                            continue
                        mv = self.move(slot, t0, c0, i0, t1, pays, early[:a], late[:b], with_banks=False,
                                       pick_skip=p_early[:pa], pick_extra=p_late[:pb])
                        if mv.get("cash") is None:
                            continue
                        rest = c1 - float(mv["cash"])
                        if rests is not None:
                            rests.append(rest)
                        # a stamp, alone or with a payout on the other side of the sample (DUDOVLS/1 11519: a
                        # payout less a pickup stamped after the sample), or a bank sale's balance inside its interval
                        if abs(rest) < WITHDRAW_MIN or any(abs(rest - k * float(mv["income"])) <= WITHDRAW_TOL
                                                           for k in (1, 2)) or _sale_explains(mv, rest):
                            return True
        return False

    def withdrawals(self, slot: int, pays: Sequence[int] | None = None) -> list[dict[str, Any]]:
        """The slot's bank withdrawals inferred from its samples (cached): sample by sample the move from one sample
        to the next (fitted payouts) leaves a jump; a jump of at least :data:`WITHDRAW_MIN` that the balance interval
        of a set of at most :data:`WITHDRAW_MAX_BANKS` standing banks holds (widened by :data:`WITHDRAW_TOL`) is their
        withdrawal, at the earliest tick in the interval whose high balance reaches it. Each row: tick, banks, the
        jump, the model's balance interval there."""
        slot = int(slot)
        if slot in self._withdrawals:
            return self._withdrawals[slot]
        self._withdrawals[slot] = []
        banks = self.banks(slot)
        if not banks:
            return self._withdrawals[slot]
        rows = [r for r in self.series.get(str(slot)) or () if r[1] is not None and r[2] is not None]
        found: list[dict[str, Any]] = []
        for a, b in zip(rows, rows[1:]):
            t0, t1 = int(a[0]), int(b[0])
            if not any(bk.standing(t1) or bk.standing(t0) for bk in banks.values()):
                continue
            mv = self.move(slot, t0, float(a[1]), float(a[2]), t1, pays=pays, with_banks=False)
            if mv.get("cash") is None:
                continue
            jump = float(b[1]) - float(mv["cash"])
            if jump < WITHDRAW_MIN or _sale_explains(mv, jump):
                continue  # [bank-sale] a bank sold in the span: the jump is its balance off the interval's midpoint
            if any(abs(jump - k * float(mv["income"])) <= WITHDRAW_TOL for k in (1, 2)):
                continue  # a payout on the other side of the sample (the fitted phase), not a withdrawal
            rests: list[float] = []
            if self._jitter_explains(slot, t0, float(a[1]), float(a[2]), t1, float(b[1]), pays, rests):
                # a decision or pickup stamped within STAMP_JITTER_TICKS of a sample that already holds it (the
                # message lags the GT: ``precord.RecordP.resolve``), not a withdrawal
                self.__dict__.setdefault("jitter", {}).setdefault(slot, []).append({"sample": t1,
                                                                                   "jump": round(jump, 2)})
                continue
            cands = [k for k, bk in banks.items() if bk.standing(t1)]
            best = None
            for n in range(1, min(WITHDRAW_MAX_BANKS, len(cands)) + 1):
                for combo in itertools.combinations(cands, n):
                    lo = sum(banks[k].balance(t0 + 1)[0] for k in combo)
                    hi = sum(banks[k].balance(t1)[1] for k in combo)
                    if lo - WITHDRAW_TOL <= jump <= hi + WITHDRAW_TOL:
                        err = 0.0 if lo <= jump <= hi else min(abs(jump - lo), abs(jump - hi))
                        key = (n, err)
                        if best is None or key < best[0]:
                            best = (key, combo, lo, hi)
                if best is not None:
                    break
            how = "rule"
            raw = jump
            if best is None and WITHDRAW_STAMP_BESIDE:
                # [bank-stamp] a withdrawal with a decision / pickup stamp beside it (DUAATBU/0 42744: bank 8 at its
                # 20000 cap and one 900 pickup stamped 10 ticks after the sample already in it; DUEKHAP/1 13633: bank
                # 9's 1675 with the Razor Rotors stamped a tick after the sample): a stamp prefix's rest inside one
                # bank's interval exactly (no WITHDRAW_TOL), or a set's interval no wider than 2 x WITHDRAW_TOL (banks
                # at their cap: DUDOKRY/1 47593, four at 20000; a set's wide interval took DUDOHXT/1 24766 as banks
                # 7 + 12 and broke its later sales), the fewest banks, the smallest stamp correction first
                for r in sorted({round(x, 2) for x in rests if x >= WITHDRAW_MIN}, key=lambda x: abs(x - jump)):
                    for n in range(1, min(WITHDRAW_MAX_BANKS, len(cands)) + 1):
                        for combo in itertools.combinations(cands, n):
                            lo = sum(banks[k].balance(t0 + 1)[0] for k in combo)
                            hi = sum(banks[k].balance(t1)[1] for k in combo)
                            if not lo <= r <= hi or (n > 1 and hi - lo > 2 * WITHDRAW_TOL):
                                continue
                            if best is None or hi - lo < best[3] - best[2]:
                                best = ((n, 0.0), combo, lo, hi)
                        if best is not None:
                            break
                    if best is not None:
                        jump, how = float(r), "rule, a stamp beside it"
                        break
            if best is None and WITHDRAW_LOW_SHARE > 0:
                # [bank-low] one standing bank whose rule balance is above the jump but within WITHDRAW_LOW_SHARE of
                # it: a withdrawal (it empties the bank: the balance after it is exact) of a bank the rule over-fills
                # (the deposit cadence the simulator lacks too: DUDOKRY/0 16754, OPEN_ISSUES)
                for k in cands:
                    lo, hi = banks[k].balance(t0 + 1)[0], banks[k].balance(t1)[1]
                    if hi > 0 and WITHDRAW_LOW_SHARE * lo <= jump < lo - WITHDRAW_TOL:
                        if best is None or abs(jump - lo) < abs(jump - best[2]):
                            best = ((1, abs(jump - lo)), (k,), lo, hi)
                if best is not None:
                    how = "below the rule"
            if best is None:
                self.__dict__.setdefault("unmatched", {}).setdefault(slot, []).append(
                    {"sample": t1, "jump": round(jump, 2), "banks": {k: banks[k].balance(t1) for k in cands}})
                continue
            _key, combo, lo, hi = best
            tau = t1
            for q in range(t0 + 1, t1 + 1):
                if sum(banks[k].balance(q)[1] for k in combo) + WITHDRAW_TOL >= jump:
                    tau = q
                    break
            at = [banks[k].balance(tau) for k in combo]
            for k in combo:
                banks[k].withdrawn.append(int(tau))
                banks[k]._cache.clear()
            found.append({"tick": int(tau), "sample": t1, "banks": list(combo), "jump": round(jump, 2),
                          "balance_lo": round(sum(x[0] for x in at), 2), "balance_hi": round(sum(x[1] for x in at), 2),
                          "how": how, **({"raw_jump": round(raw, 2)} if raw != jump else {})})
        self._withdrawals[slot] = found
        return found

    # -------------------------------------------------------------------------------------------------------------
    def fitted(self) -> dict[str, Any]:
        """``replay.record.cash_model``'s payout grid fitted on this ledger's simple deltas: {payouts, shifts}."""
        if "_fit" in self.__dict__:
            return self.__dict__["_fit"]
        from bloonsim.replay import record as RR

        simple = [(d[1], d[2]) if d[0] == "add" else (None, 0.0) for d in self.deltas]
        out: dict[str, Any] = {"payouts": None, "shifts": [0, 0]}
        period = float(self.rules.give_cash_timer or 0.0)
        if period > 0:
            from bloonsim.analysis.eco import payout_ticks

            p_ticks = max(1, int(round(period * 60)))
            end = max([int(e["tick"]) for e in self.acts] + [int(r[0]) for s in self.series.values() for r in s] + [0])
            base = payout_ticks(0.0, 0, end + 2 * p_ticks, period=period)
            out["payouts"], out["shifts"] = {}, []
            for p in (0, 1):
                s, _ok, _n = RR.fit_payout_shift(self.acts, self.series, simple, p, base, p_ticks)
                out["shifts"].append(s)
                out["payouts"][p] = [q + s for q in base if q + s >= 0]
        self.__dict__["_fit"] = out
        return out

    def _round_pay(self, slot: int, rnd: int, inc: float) -> tuple[float, float]:
        """(cash, income change) of the slot's towers standing at its start of round ``rnd`` (cached)."""
        key = (int(slot), int(rnd), round(float(inc), 2))
        cache = self.__dict__.setdefault("_rpay", {})
        if key not in cache:
            dc = di = 0.0
            for b in self.board(slot, int(self.starts[int(slot)][int(rnd)])).values():
                c, i_ = round_start_pay(self.gd, b[0], int(b[1]), int(b[2]), int(rnd), inc)
                dc += c
                di += i_
            cache[key] = (dc, di)
        return cache[key]

    def pickups_in(self, slot: int, a: int, b: int) -> list[tuple[int, int]]:
        """The slot's pickups (row tick, index in the row) stamped in (a, b], in tick order."""
        rows, ts = self._picks[int(slot)], self._picks_t[int(slot)]
        out = []
        for row in rows[bisect.bisect_right(ts, int(a)):bisect.bisect_right(ts, int(b))]:
            out += [(int(row[0]), j) for j in range(len(row[2] or ()))]
        return out

    def move(self, slot: int, t0: int, cash: float, inc: float, t: int, pays: Sequence[int] | None = None,
             skip: Sequence[int] = (), extra: Sequence[int] = (), choke: bool = True, *,
             decisions: Sequence[int] | None = None, inclusive: bool = True, with_banks: bool = True,
             pick_skip: Sequence[tuple[int, int]] = (), pick_extra: Sequence[tuple[int, int]] = (),
             leak_shift: int = 0, round_in_sample: bool = False) -> dict[str, Any]:
        """Cash and income at the end of trace tick ``t`` from ``(cash, inc)`` at the end of tick ``t0``: own decisions
        in (t0, t] (``decisions`` given: exactly those; less ``skip``, plus ``extra`` at ``t``), payouts in (t0, t]
        (``pays``; default the fitted grid), pickups (less ``pick_skip``, plus ``pick_extra`` at ``t``: (row tick,
        index) items stamped next to a sample that already holds them), round-start payments, leak income,
        withdrawals (``with_banks``) in (t0, t] (``inclusive`` False: (t0, t)). ``cash`` None when something in the
        span is unpriced (``unpriced`` says what)."""
        slot = int(slot)
        lo_inc, hi_inc = self.bounds
        ev: list[tuple[int, int, Any]] = []
        sk = set(skip)
        own, ot = self._own[slot], self._own_t[slot]
        if decisions is None:
            for i in own[bisect.bisect_right(ot, int(t0)):bisect.bisect_right(ot, int(t))]:
                if i not in sk:
                    ev.append((int(self.acts[i]["tick"]), 0, ("d", i)))
            for i in extra:
                ev.append((int(t), 0, ("d", i)))
        else:
            for i in decisions:
                ev.append((int(self.acts[i]["tick"]), 0, ("d", i)))
        hi_t = int(t) if inclusive else int(t) - 1
        if pays is None:
            pays = ((self.fitted().get("payouts") or {}).get(slot)) or []
        pays = sorted(int(q) for q in pays)
        for q in pays[bisect.bisect_right(pays, int(t0)):bisect.bisect_right(pays, hi_t)]:
            ev.append((q, 1, ("pay", None)))
        rows, ts = self._picks[slot], self._picks_t[slot]
        psk = {(int(a), int(b)) for a, b in pick_skip}
        pex = {(int(a), int(b)) for a, b in pick_extra}
        span = rows[bisect.bisect_right(ts, int(t0)):bisect.bisect_right(ts, hi_t)]
        if pex:
            span = span + [r for r in rows if any(int(r[0]) == a for a, _b in pex) and not int(t0) < int(r[0]) <= hi_t]
        for row in span:
            rt = int(row[0])
            inside = int(t0) < rt <= hi_t
            for j, key in enumerate(row[2] or ()):
                if (inside and (rt, j) not in psk) or (not inside and (rt, j) in pex):
                    ev.append((rt if inside else int(t), 2, ("pick", (rt, key))))
        for r, rs in self.starts[slot].items():
            q = int(rs) + int(ROUND_PAY_LAG)
            if int(t0) < q <= hi_t and not (round_in_sample and int(rs) <= int(t0)):
                # ``round_in_sample``: a sample stamped on the round-start tick that already holds the round's pay
                # (DUEFPWG/1 14776: the Cobras' Wired Funds in it), chosen by ``precord.RecordP.resolve``
                ev.append((q, 3, ("round", int(r))))
        for q, v in self.leak_income[slot]:  # ``leak_shift``: the window's own report lag ([leak-lag], precord)
            q = int(q) + int(leak_shift)
            if int(t0) < q <= hi_t:
                ev.append((q, 4, ("leak", v)))
        if with_banks and self.banks(slot):
            for w in self.withdrawals(slot):
                if int(t0) < int(w["tick"]) <= hi_t:
                    ev.append((int(w["tick"]), 5, ("withdraw", w)))
        for a, b, why in self.unpriced_windows[slot]:
            if a <= hi_t and b > int(t0):
                return {"cash": None, "income": None, "unpriced": f"{why} at tick {a}", "decisions": 0}
        ev.sort(key=lambda x: (x[0], x[1]))
        out: dict[str, Any] = {"decisions": 0, "payouts": 0, "pickups": 0, "bananas_cash": 0.0, "unpriced_pickups": 0,
                               "unpriced": None, "low": None}
        amp = [list(x) for x in self.amplify[slot]]

        def clamp(v: float) -> float:
            v = max(v, lo_inc)
            return min(v, hi_inc) if hi_inc > 0 else v

        for q, _kind, (what, x) in ev:
            if what == "d":
                d = self.deltas[x] if x < len(self.deltas) else ("unpriced", "no delta")
                out["decisions"] += 1
                if d[0] == "unpriced":
                    out["unpriced"] = f"{d[1]} at tick {q}"
                    return {**out, "cash": None, "income": None}
                if d[0] == "add":
                    cash += float(d[1])
                    if float(d[1]) < 0:
                        out["low"] = cash if out["low"] is None else min(out["low"], cash)
                    if d[2]:
                        inc = clamp(inc + float(d[2]))
                elif d[0] == "copy":
                    cash += float(d[3])
                    if d[4]:
                        inc = clamp(inc + float(d[4]))
                    new = float(d[1])
                    if not (d[2] and inc > new):
                        inc = new
                    out["copy_eco"] = round(inc, 2)
                elif d[0] == "bank_sale":
                    bk = self.banks(slot).get(int(d[2]))
                    lo, hi = bk.balance(q - 1) if bk is not None else (0.0, 0.0)
                    cash += float(d[1]) + 0.5 * (lo + hi)
                    out["bank_sale"] = [round(lo, 2), round(hi, 2)]
            elif what == "pay":
                m = self.mult_at(slot, q, "IncomeTick") if choke else 1.0
                f = 1.0
                for a in amp:
                    if a[0] < q and a[1] > 0:
                        f *= float(a[2])
                        a[1] -= 1
                        out["amplified"] = out.get("amplified", 0) + 1
                cash += inc * m * f
                out["payouts"] += 1
                if m != 1.0:
                    out["choked"] = out.get("choked", 0) + 1
            elif what == "pick":
                rt, key = x
                v, why = self.pickup_value(slot, rt, key)
                out["pickups"] += 1
                if v is None:
                    out["unpriced_pickups"] += 1
                    out["unpriced"] = f"{why} at tick {rt}"
                    return {**out, "cash": None, "income": None}
                v *= self.mult_at(slot, rt, "FarmCollectable")
                cash += v
                out["bananas_cash"] += v
            elif what == "round":
                dc, di = self._round_pay(slot, int(x), inc)
                dc *= self.mult_at(slot, q, "FarmCollectable")
                cash += dc
                if dc:
                    out["round_pay"] = round(out.get("round_pay", 0.0) + dc, 2)
                if di:
                    inc = clamp(inc + di)
            elif what == "leak":
                inc += float(x)  # GiveCashForLeaks: base income += directly, no clamp
                out["leak_income"] = round(out.get("leak_income", 0.0) + float(x), 2)
            elif what == "withdraw":
                cash += float(x["jump"])
                out["withdrawn"] = round(out.get("withdrawn", 0.0) + float(x["jump"]), 2)
        out["bananas_cash"] = round(out["bananas_cash"], 2)
        return {**out, "cash": round(cash, 2), "income": round(inc, 2)}


__all__ = ["BANK_JITTER_TICKS", "BankTrack", "CASH_MULT_POWERS", "LEAK_REPORT_LAG_TICKS", "Ledger", "ROUND_PAY_LAG",
           "WITHDRAW_MIN", "bank_weapon", "drop_value", "has_bank", "power_effects", "round_start_pay",
           "round_start_weapons", "starts_of", "village_discounts"]
