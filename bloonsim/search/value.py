"""The value V of one fork end state (docs/SPEC.md §2.4, PLAN §3D): economy only, in the win-probability scale.

    E(side)  = cash + bananas (alive + expired) x 0.98 + bank + income x P_rem + farm_rate x R_rem x 0.98 + resale
    lead     = E(ours) - E(his) - (the defence towers our candidate sold: a sale turns a tower into cash, no economy)
    lives    = LIFE_VALUE x (lives ours - lives his)              ($50 per life, the owner's price)
    V        = win_curve(lead + lives, round)

``E`` is :func:`economy` (R_rem / P_rem: the rounds / payouts to the pro p50 game length, ``farm_curve.json``),
whose resale term is the eco towers' engine sell value (``SellPriceModifier`` x spent: the game's 80 % resale).
Deviation from SPEC's literal ``win_curve(lead) + 50 x dLives / 150``: the lives are priced in dollars *inside* the
curve (a life = $50 of lead), so both terms share one scale; P1 decides at the lives boundary, V only away from it.

``win_curve``: the logistic per round band of ``bloonsim/search/win_curve.json`` (``tools/proof.py win_curve --fit``;
``n < 100`` -> the pooled row). Without the file, the logistic ``sigmoid(4 x lead / E_ref(round))`` (2026-11-09:
was the clipped linear ``clip(0.5 + lead / E_ref, 0, 1)``, same centre slope; the clip tied every candidate behind
on lives at 0) with ``E_ref`` = the pro p50 income of the round (``income_curve.json``) times the payouts left to
the pro p50 game length, floored at $2,000.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

from bloonsim.economy import ledger as econ

LIFE_VALUE = 50.0
COLLECT_RATE = 0.98
WIN_CURVE_PATH = Path(__file__).resolve().parent / "win_curve.json"
E_REF_FLOOR = 2000.0
POOLED_MIN_N = 100

_WIN: dict[str, Any] | None = None
_EREF: dict[tuple[int, int], float] = {}


@dataclass(frozen=True)
class VComponents:
    econ_ours: float
    econ_his: float
    lead: float
    win_scale: float
    lives_term: float
    resale_ours: float
    resale_his: float

    def as_dict(self) -> dict[str, float]:
        return {k: round(float(v), 4) for k, v in asdict(self).items()}


ZERO = VComponents(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)


@dataclass(frozen=True)
class SideRead:
    """One side of a fork's end state (:func:`features_at`)."""
    lives: int
    cash: float
    income: float
    uncollected: float = 0.0
    expired: float = 0.0
    bank: float = 0.0
    sell: float = 0.0                # sell-back value of the ECO towers (econ's rule)
    farm_rate: float = 0.0           # econ.farm_rate of the standing farms ($ per round)
    def_steps: int = 0               # non-farm tiers + non-farm towers
    powers_left: int = 0
    farms: int = 0
    farm_tiers: int = 0
    dead: bool = False
    death_tick: int | None = None
    #: the non-eco towers' invested dollars (base + bought tiers): P3's forced-spend estimate reads its growth
    def_value: float = 0.0
    #: the player's income multiplier (an Eco Boost raises it): a payout pays ``income x income_multiplier``
    income_multiplier: float = 1.0


def _powers_left(player: Any) -> int:
    """Uses left over the player's power trackers (max_uses - uses each); 0 when the state carries no trackers."""
    total = 0
    for t in getattr(player, "powers", None) or ():
        try:
            total += max(0, int(t.max_uses) - int(t.uses))
        except (AttributeError, TypeError, ValueError):
            continue
    return total


def features_at(state: Any, side: int, gd: Any, *, expired: float = 0.0, death_tick: int | None = None) -> SideRead:
    """One side of a MatchState: lives, cash, income, the alive bananas (value x money_multiplier, life-giving ones
    excluded), ``expired`` (the bananas that expired since the fork start, passed in), the banks' balances, the eco
    towers' sell-back (``reactions.sell_values``), ``econ.farm_rate`` of the eco towers, the defence steps (non-farm
    tiers + non-farm towers), the farm count / tiers, the powers left and dead (lives <= 0 or game over)."""
    from bloonsim.economy.sells import ECO_TOWERS, _towers, sell_values
    from bloonsim.engine.collectables import collectables_of

    d = int(side)
    pl = state.players[d]
    sd = state.sides[d]
    eco = {t for t in ECO_TOWERS if t in gd.towers}
    towers = _towers(state, gd, d)
    farms = [(str(t.type_name), int(t.p1), int(t.p2)) for t in towers if t.type_name in eco]
    nonfarm = [t for t in towers if t.type_name not in eco]
    unc = sum(float(c.value) * float(c.money_multiplier) for c in collectables_of(sd, d)
              if not getattr(c, "gives_lives", False))
    bank = sum(float(t.bank.balance) for t in sd.towers.values() if getattr(t, "bank", None) is not None)
    sell = sum(v for _, v in sell_values(state, gd, d, proceeds=False))  # the balances are ``bank``
    lives = int(pl.lives)
    return SideRead(lives=lives, cash=float(pl.cash), income=float(pl.income), uncollected=float(unc),
                    expired=float(expired), bank=float(bank), sell=float(sell),
                    farm_rate=float(econ.farm_rate(gd, farms)),
                    def_steps=int(sum(int(t.p1) + int(t.p2) for t in nonfarm) + len(nonfarm)),
                    powers_left=_powers_left(pl), farms=len(farms), farm_tiers=int(sum(a + b for _, a, b in farms)),
                    dead=lives <= 0 or bool(getattr(pl, "game_over", False)), death_tick=death_tick,
                    def_value=invested(gd, nonfarm),
                    income_multiplier=float(getattr(pl, "income_multiplier", 1.0)))


def invested(gd: Any, towers: Sequence[Any]) -> float:
    """The towers' invested dollars: the base cost + the bought tiers' list prices (``p1`` / ``p2``)."""
    tot = 0.0
    for t in towers:
        td = gd.towers.get(t.type_name)
        if td is None:
            continue
        tot += float(td.base_cost)
        for q, n in ((0, int(t.p1)), (1, int(t.p2))):
            prices = td.upgrade_prices[q] if q < len(td.upgrade_prices) else ()
            tot += sum(float(x) for x in tuple(prices)[:n])
    return tot


def dollars_to_v(dollars: float, rnd: int, gd: Any = None) -> float:
    """``dollars`` of economy lead on V's scale: the slope :func:`win_curve` uses at the centre (the logistic's k / 4,
    else the linear default's 1 / E_ref)."""
    row = _band_row(load_win_curve(), rnd)
    if row is not None and "k" in row:
        return float(dollars) * float(row["k"]) / 4.0
    return float(dollars) / e_ref(rnd, gd)


def remaining(round_h: int, gd: Any) -> tuple[int, float]:
    """(R_rem, P_rem) from round ``round_h``: the rounds to the pro p50 game length (``econ.rem_rounds`` with econ's
    default knobs and ``farm_curve.json``'s remaining rounds) and the income payouts in them (``econ.rem_payouts``
    at ``give_cash_timer``)."""
    k = econ.DEFAULTS
    r_h = max(1, int(round_h))
    r_rem = econ.rem_rounds(r_h, int(k["game_len_round"]), int(k["min_rem_rounds"]),
                            econ.curve_rem_rounds(r_h) if k.get("rem_from_curve", True) else None)
    period = float(getattr(gd.rules, "give_cash_timer", 6.0) or 6.0)
    return r_rem, float(econ.rem_payouts(gd, r_h, r_rem, period))


def economy(read: Any, round_h: int, gd: Any, *, collect_rate: float = COLLECT_RATE) -> float:
    """E of the module docstring: cash + (uncollected + expired) x collect_rate + bank + income x P_rem + farm_rate x
    R_rem x collect_rate + sell."""
    r_rem, p_rem = remaining(int(round_h), gd)
    cr = float(collect_rate)
    return float(float(read.cash) + (float(read.uncollected) + float(read.expired)) * cr + float(read.bank)
                 + float(read.income) * p_rem + float(read.farm_rate) * float(r_rem) * cr + float(read.sell))


def load_win_curve(path: Path | None = None) -> dict[str, Any]:
    global _WIN
    if path is None and _WIN is not None:
        return _WIN
    p = Path(path) if path is not None else WIN_CURVE_PATH
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("schema") != "win_curve/1":
            d = {}
    except (OSError, ValueError):
        d = {}
    if path is None:
        _WIN = d
    return d


def e_ref(rnd: int, gd: Any = None) -> float:
    """The linear default's scale: pro p50 income at ``rnd`` x the payouts left (module docstring)."""
    r = max(1, int(rnd))
    key = (id(gd), r)
    hit = _EREF.get(key)
    if hit is not None:
        return hit
    inc = 250.0
    try:
        from bloonsim.economy.curves import load_income_curve, target_income

        inc = float(target_income(load_income_curve(), "p50", r) or inc)
    except Exception:  # noqa: BLE001 - no curve: the starting income
        pass
    p_rem = 60.0
    if gd is not None:
        try:
            p_rem = float(remaining(r, gd)[1])
        except Exception:  # noqa: BLE001 - no rounds table
            pass
    out = max(E_REF_FLOOR, inc * p_rem)
    _EREF[key] = out
    return out


def _band_row(table: dict[str, Any], rnd: int) -> dict[str, Any] | None:
    from bloonsim.search.calibration import band_of

    rows = table.get("rounds") or {}
    row = rows.get(band_of(rnd))
    if row is None or int(row.get("n", 0)) < POOLED_MIN_N:
        row = rows.get("pooled") or table.get("pooled") or row
    return row


def win_curve(lead: float, rnd: int, gd: Any = None) -> tuple[float, float]:
    """(P(win | economy lead), the scale used: the logistic's k or the linear default's E_ref)."""
    row = _band_row(load_win_curve(), rnd)
    if row is not None and "k" in row:
        k, x0 = float(row["k"]), float(row.get("x0", 0.0))
        return _sigmoid(k * (float(lead) - x0)), k
    s = e_ref(rnd, gd)
    # step 2c (2026-11-09): the logistic with the linear default's centre slope (1 / E_ref): never clipped, so two
    # candidates behind (or ahead) by different leads never tie at 0 (1)
    return _sigmoid(4.0 * float(lead) / s), s


def _sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-z)) if z >= 0 else math.exp(z) / (1.0 + math.exp(z))


#: a fork where we die keeps this share of its V (a loss, ranked below every living fork of a sane lead, but dead
#: forks still order by their economy instead of tying at 0)
DEAD_SHARE = 0.01


def value(ours: Any, his: Any, round_h: int, gd: Any, *, sold_defence: float = 0.0) -> tuple[float, VComponents]:
    """V of one fork end state and its components: win_curve(economy lead + $LIFE_VALUE x lives lead); a fork where
    we die keeps :data:`DEAD_SHARE` of it."""
    eo = economy(ours, round_h, gd) - float(sold_defence or 0.0)
    eh = economy(his, round_h, gd)
    lives = LIFE_VALUE * (float(ours.lives) - float(his.lives))
    lead = eo - eh
    v, scale = win_curve(lead + lives, round_h, gd)
    if getattr(ours, "dead", False):
        v = DEAD_SHARE * v
    return v, VComponents(eo, eh, lead, scale, lives, float(getattr(ours, "sell", 0.0)), float(getattr(his, "sell", 0.0)))


def expected(outcomes: Sequence[Any], round_h: int, gd: Any, *, sold_defence: float = 0.0,
             worst_keys: Sequence[str] | None = None) -> tuple[float, float, VComponents]:
    """(E_belief[V], V_worst, the EV of the components) over ``outcomes`` (``Outcome`` rows with a ``branch``
    weight; equal weights when none has one). ``V_worst`` = the lowest V over the ``worst_keys`` branches (the p_inf
    branch: his fastest draws), else over every outcome."""
    rows = [o for o in outcomes if not getattr(o, "error", "")]
    if not rows:
        return 0.0, 0.0, ZERO
    vals = [(max(0.0, float(o.branch.weight)), *value(o.ours, o.his, round_h, gd, sold_defence=sold_defence), o)
            for o in rows]
    tw = sum(w for w, *_ in vals)
    if tw <= 0:
        vals = [(1.0, v, c, o) for _, v, c, o in vals]
        tw = float(len(vals))
    ev = sum(w * v for w, v, _c, _o in vals) / tw
    comp = VComponents(*(sum(w * getattr(c, f) for w, _v, c, _o in vals) / tw
                         for f in VComponents.__dataclass_fields__))
    pool = [v for _w, v, _c, o in vals if worst_keys is None or o.branch.key in set(worst_keys)] or \
        [v for _w, v, _c, _o in vals]
    return ev, min(pool), comp


__all__ = ["COLLECT_RATE", "LIFE_VALUE", "SideRead", "VComponents", "dollars_to_v", "e_ref", "economy", "expected",
           "features_at", "invested", "load_win_curve", "remaining", "value", "win_curve"]
