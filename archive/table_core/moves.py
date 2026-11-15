"""Our economy moves as priced rows (``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.6 P2, T7): what P2 of the
decision core chooses among, each with the forward economy it buys.

:func:`enumerate_economy_moves` returns :class:`EconomyMove` rows (kind ``"economy"``, AnswerSpec-compatible:
``actions`` (offset ticks, Action), ``cost``, ``sells`` = (), ``key``, ``note``; :meth:`EconomyMove.as_answer` is the
``lab.answers.AnswerSpec`` the DefenceLab forks against the THREAT rows like any answer):

* ``farm.place``: the next farm (``BananaFarm`` when in the loadout, else the loadout's first eco tower) at the farm
  spot (``maps_ai.placement.farm_spot``: the SpotPlanner's "farm" spot next to our last farm, else the pro spot),
  while fewer than ``economy.ledger.DEFAULTS["farm_cap"]`` eco towers stand; priced by ``lab.answers.price_actions``
  (the engine's rule: base price x modifiers, village discounts);
* ``farm.tier``: the next tier of every farm on each path where the combo is legal (the engine's legality test of
  ``price_actions``); a tier that turns the farm into a bank is ``bank``;
* ``bank.chain``: an x-0 / x-1 farm (path 0 at most 2) bought to its x-3 bank in one move (the tiers of
  ``search.candidates.eco_model``'s ``bank:<tid>`` move);
* ``withdraw``: a bank with a balance (the ECO row's ``BankRow.withdrawable``) withdrawn now;
* ``eco.chain``: the round's modal eco send (``search.candidates._eco_variant``: ``income_curve.eco_send``, else the
  best income per dollar) sized by the closed-form EcoModel (``search.candidates.eco_model``, reused unchanged): the
  largest ``eco:<n>`` move its ``moves(start, 0)`` offers (n = min(the model's quota 5, floor(cash / price))), the
  sends at the pro same-set gap; the model's ``upper_bound`` / ``nothing_score`` and the move's return per dollar are
  kept on the row (``bound``).

**eco_gain** (per horizon: ``"+3"`` = the ECO row's third income payout from now, ``"end"`` = the pro p50 game end),
the gross forward economy the purchase adds, in the ECO table's own terms (``economy.eco_table``: ``E_hold(+3)``
counts a farm's rate x ``R_rem`` at the +3 round; ``E_hold(end)`` its production to the game end):

* farm / tier / bank: ``(rate(after) - rate(before)) x R_h x 0.98 + d_ic x P_h x max(0, R_h - 1) / 2 + resale``,
  ``rate`` = ``economy.ledger.farm_rate`` of the level (bananas and bank deposits per round, as the ECO row counts
  them; the bank cap is not applied: a bank is withdrawn when full), ``d_ic`` the bank's IncomeChange per round end
  (``ledger.bank_params``, the ``ledger.bank_split`` stream), ``R_h`` = the rounds the horizon counts (+3: the share
  of this round up to the read + ``R_rem`` at the +3 round; end: ``R_rem`` now), ``P_h`` the payouts in them,
  ``resale`` = the sell value the price adds (``rules.sell_price_modifier`` x price, as the EcoModel's);
* withdraw: the cash it pays now (its price below is the bank growth it gives up);
* eco chain: the income it adds x (3 x income multiplier + ``P_rem`` at the +3 round) (``lab.offence
  .income_delta_value``, the ECO row's income term); at the end, x multiplier x ``P_rem`` now.

**eco_value** (:func:`eco_value`) = ``eco_gain - priced cost``, the priced cost being the forward economy the spend
gives up: ``-economy.eco_table.eco_delta(row, spend=cost, sells=...)`` (the cash), for a withdraw ``cash -
eco_delta(row, withdraws=[bank])`` (the balance's interest and deposits it gives up). So a farm tier's value is its
added stream less its price, an eco chain's its income gain less its price, a withdraw's ``eco_delta`` of the
withdrawal itself.

Pure functions of the state (probes run on clones; the state is never mutated).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

SCHEMA = "economy_move/1"
KIND = "economy"
#: the horizons of ``EconomyMove.eco_gain``
GAIN_HORIZONS: tuple[str, ...] = ("+3", "end")
#: the owner's priors as tie-breaks only (farms first, upgrades over towers): lower first
PRIOR_ORDER: dict[str, int] = {"farm.tier": 0, "bank": 0, "bank.chain": 1, "farm.place": 2, "eco.chain": 3,
                               "withdraw": 4}
#: ``search.value.COLLECT_RATE``
COLLECT_RATE = 0.98


@dataclass(frozen=True)
class EconomyMove:
    """One economy move (module docstring). ``move``: farm.place / farm.tier / bank / bank.chain / withdraw /
    eco.chain; ``tower_id``: the farm it acts on (None: a placement / a send); ``level``: (type, p1, p2) before and
    after (farm moves); ``count``: sends of an eco chain; ``d_income``: the income per payout it adds; ``bound``: the
    EcoModel figures of an eco chain."""

    key: str
    move: str
    actions: tuple[tuple[int, Any], ...]
    cost: float
    eco_gain: Mapping[str, float]
    note: str = ""
    tower_id: int | None = None
    before: tuple | None = None
    after: tuple | None = None
    count: int = 0
    d_income: float = 0.0
    cash_now: float = 0.0
    withdraws: tuple[int, ...] = ()
    bound: Mapping[str, Any] = field(default_factory=dict)
    kind: str = KIND
    sells: tuple[tuple[int, float], ...] = ()
    power: str | None = None
    power_price: float = 0.0

    @property
    def net_cash(self) -> float:
        return float(self.cost) - float(sum(v for _t, v in self.sells)) - float(self.cash_now)

    @property
    def prior(self) -> int:
        """The owner's priors as a tie-break rank (:data:`PRIOR_ORDER`, lower first)."""
        return PRIOR_ORDER.get(self.move, 9)

    def as_answer(self) -> Any:
        """The ``lab.answers.AnswerSpec`` of this move (kind "economy"): the DefenceLab forks it against every
        THREAT row (``DefenceLab.refresh(extra_answers=)``)."""
        from bloonsim.lab.answers import AnswerSpec

        upg = []
        if self.move in ("farm.tier", "bank", "bank.chain") and self.before is not None and self.after is not None:
            for _o, a in self.actions:
                if type(a).__name__ == "UpgradeTower":
                    upg.append((int(a.tower_id), int(a.path), int(self.after[1 + int(a.path)])))
        return AnswerSpec(kind=KIND, actions=tuple(self.actions), cost=float(self.cost), sells=(),
                          net_cash=float(self.cost) - float(self.cash_now), targets=(
                              (int(self.tower_id),) if self.tower_id is not None else ()),
                          new_types=tuple(str(a.tower) for _o, a in self.actions
                                          if type(a).__name__ == "PlaceTower"),
                          upgraded=tuple(upg), key=self.key, note=self.note, base=self.move)

    def to_dict(self) -> dict[str, Any]:
        from bloonsim.lab.answers import action_to_dict

        return {"schema": SCHEMA, "kind": self.kind, "key": self.key, "move": self.move,
                "actions": [[int(o), action_to_dict(a)] for o, a in self.actions], "cost": float(self.cost),
                "sells": [[int(t), float(v)] for t, v in self.sells], "net_cash": float(self.net_cash),
                "eco_gain": {k: float(v) for k, v in self.eco_gain.items()}, "note": self.note,
                "tower_id": self.tower_id, "before": None if self.before is None else list(self.before),
                "after": None if self.after is None else list(self.after), "count": int(self.count),
                "d_income": float(self.d_income), "cash_now": float(self.cash_now),
                "withdraws": [int(t) for t in self.withdraws], "bound": dict(self.bound), "prior": self.prior}


# ------------------------------------------------------------------------------------------------------------------
# values
# ------------------------------------------------------------------------------------------------------------------

def _h(horizon: int | str) -> str:
    if horizon in (3, "3", "+3"):
        return "+3"
    if horizon in ("end", None):
        return "end"
    raise ValueError(f"horizon {horizon!r}: 3 / '+3' or 'end'")


def priced_cost(move: EconomyMove, eco_row: Any, *, horizon: int | str = 3) -> float:
    """The forward economy the move's spend gives up (module docstring "eco_value"): ``-eco_delta(spend, sells)``,
    for a withdraw ``cash - eco_delta(withdraws)``."""
    from bloonsim.economy.eco_table import eco_delta

    hp = 3 if _h(horizon) == "+3" else "end"
    if move.withdraws:
        return float(move.cash_now) - float(eco_delta(eco_row, withdraws=move.withdraws, horizon_payouts=hp))
    return -float(eco_delta(eco_row, spend=float(move.cost), sells=[int(t) for t, _v in move.sells],
                            horizon_payouts=hp))


def eco_value(move: EconomyMove, eco_row: Any, *, horizon: int | str = 3) -> float:
    """``eco_gain - priced cost`` at ``horizon`` (3 payouts or "end"): the forward economy the move adds net of
    what its spend gives up (module docstring)."""
    return float(move.eco_gain.get(_h(horizon), 0.0)) - priced_cost(move, eco_row, horizon=horizon)


# ------------------------------------------------------------------------------------------------------------------
# the horizons of one enumeration
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Horizon:
    rounds: Mapping[str, float]   # R_h
    payouts: Mapping[str, float]  # P_h
    p_rem3: float                 # P_rem at the +3 round
    p_rem_now: float
    imult: float


def _horizons(state: Any, me: int, gd: Any, eco_row: Any, rnd: int) -> _Horizon:
    from bloonsim.economy import ledger as L
    from bloonsim.search.value import remaining

    t0 = int(state.tick)
    try:
        r3 = int(eco_row.horizon_rounds[2])
        t3 = int(eco_row.horizon_ticks[2])
    except (AttributeError, IndexError, TypeError):
        r3, t3 = int(rnd), t0 + 3 * 360
    rt = float(L.round_ticks(gd, max(1, int(rnd))))
    share3 = max(0.0, float(t3 - t0)) / max(1.0, rt)
    rr3, pr3 = remaining(max(1, r3), gd)
    rrn, prn = remaining(max(1, int(rnd)), gd)
    imult = float(getattr(eco_row, "income_multiplier", 1.0) or 1.0)
    return _Horizon(rounds={"+3": share3 + float(rr3), "end": float(rrn)},
                    payouts={"+3": 3.0 + float(pr3), "end": float(prn)}, p_rem3=float(pr3), p_rem_now=float(prn),
                    imult=imult)


def _level_parts(gd: Any, typ: str, p1: int, p2: int) -> tuple[float, float]:
    """(rate per round incl. bank deposits, IncomeChange per round end) of a farm level."""
    from bloonsim.economy import ledger as L

    rate = float(L.farm_rate(gd, [(str(typ), int(p1), int(p2))]))
    _dep, _cap, ic = L.bank_params(gd, str(typ), int(p1), int(p2))
    return rate, float(ic)


def _sell_mod(gd: Any) -> float:
    return float(getattr(gd.rules, "sell_price_modifier", 0.8) or 0.8)


def level_gain(gd: Any, hz: _Horizon, before: tuple | None, after: tuple, price: float) -> dict[str, float]:
    """eco_gain of a farm move from level ``before`` ((type, p1, p2), None: a new farm) to ``after``."""
    r1, ic1 = _level_parts(gd, *after)
    r0, ic0 = _level_parts(gd, *before) if before is not None else (0.0, 0.0)
    resale = _sell_mod(gd) * float(price)
    out = {}
    for h in GAIN_HORIZONS:
        R, P = float(hz.rounds[h]), float(hz.payouts[h])
        out[h] = (r1 - r0) * R * COLLECT_RATE + (ic1 - ic0) * P * max(0.0, R - 1.0) / 2.0 + resale
    return out


def chain_gain(hz: _Horizon, d_income: float) -> dict[str, float]:
    """eco_gain of an income change ``d_income`` per payout from now (the ECO row's income term)."""
    return {"+3": float(d_income) * (3.0 * hz.imult + hz.p_rem3), "end": float(d_income) * hz.imult * hz.p_rem_now}


# ------------------------------------------------------------------------------------------------------------------
# the enumeration
# ------------------------------------------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _priors() -> Any:
    from bloonsim.search.candidates import Priors

    return Priors.load()


def _farm_type(gd: Any, loadout: Sequence[str]) -> str | None:
    from bloonsim.economy.sells import ECO_TOWERS

    lt = [str(t) for t in loadout]
    if "BananaFarm" in lt and "BananaFarm" in gd.towers:
        return "BananaFarm"
    return next((t for t in lt if t in ECO_TOWERS and t in gd.towers), None)


def _search_ctx(state: Any, me: int, gd: Any, loadout: Sequence[str], rnd: int) -> Any:
    from bloonsim.search.candidates import SearchContext

    sd = state.sides[int(me)]
    pl = state.players[int(me)]
    try:
        his = tuple(state.config.loadouts[1 - int(me)].towers)
    except (AttributeError, IndexError):
        his = ()
    tick = int(state.tick)
    return SearchContext(obs=SimpleNamespace(round=int(rnd), opponent=None, me=None, tick=tick), state=state, gd=gd,
                         me=int(me), tick=tick, round=int(rnd), map_name=str(sd.map_name), side=str(sd.map_side),
                         loadout=tuple(str(t) for t in loadout), his_loadout=his, cash=float(pl.cash),
                         free=float(pl.cash), income=float(pl.income), seed=1)


def _farms(state: Any, me: int, gd: Any) -> list[Any]:
    from bloonsim.economy.sells import ECO_TOWERS

    return [t for t in sorted(state.sides[int(me)].towers.values(), key=lambda t: int(t.id))
            if getattr(t, "kind", "tower") == "tower" and t.type_name in ECO_TOWERS and t.type_name in gd.towers]


def _tiers(t: Any) -> tuple[int, int]:
    return int(t.upgrade_seq.count(0)), int(t.upgrade_seq.count(1))


def _is_bank_level(gd: Any, typ: str, p1: int, p2: int) -> bool:
    from bloonsim.economy import ledger as L

    return L.bank_params(gd, str(typ), int(p1), int(p2))[1] > 0


def enumerate_economy_moves(state: Any, me: int, gd: Any, eco_row: Any = None, *, loadout: Sequence[str],
                            round: int | None = None, enact_ticks: int | None = None,  # noqa: A002
                            notes: list[str] | None = None, bad_spots: Sequence[Any] = ()) -> list[EconomyMove]:
    """Every economy move of ``me`` on ``state`` (module docstring), in generation order (placement, tiers, bank
    chains, withdrawals, the eco chain). ``eco_row``: our ``EcoRow`` (default computed); ``round``: the round the
    horizons read (default the state's); ``enact_ticks``: the purchases' offset (default the search's enact
    latency, ``lab.answers.ENACT_TICKS``); ``notes`` receives a line per family that could not be read;
    ``bad_spots``: (type, x, y) placements the game refused this match (the farm spot skips them, T9)."""
    from bloonsim.economy import ledger as L
    from bloonsim.economy.eco_table import eco_row as _eco_row
    from bloonsim.lab.answers import ENACT_TICKS, _spot_env, price_actions
    from bloonsim.match.actions import PlaceTower, UpgradeTower, WithdrawBank

    me = int(me)
    notes = notes if notes is not None else []
    if eco_row is None:
        eco_row = _eco_row(state, me, gd)
    rnd = int(round) if round is not None else int(state.round.current or state.sides[me].round.round or 1)
    enact = int(ENACT_TICKS if enact_ticks is None else enact_ticks)
    hz = _horizons(state, me, gd, eco_row, rnd)
    out: list[EconomyMove] = []
    farms = _farms(state, me, gd)

    # ---- the next farm at the farm spot ----
    typ = _farm_type(gd, loadout)
    if typ is not None and len(farms) < int(L.DEFAULTS["farm_cap"]):
        try:
            from bloonsim.maps_ai.placement import can_place, farm_spot

            env = _spot_env(state, me, gd, loadout, bad_spots)
            p = farm_spot(env, typ)
            notes.extend(env.notes)
            if p is not None and can_place(env, typ, p[0], p[1]):
                act = PlaceTower(typ, float(p[0]), float(p[1]))
                price = price_actions(state, me, gd, (act,))
                if price is not None:
                    after = (typ, 0, 0)
                    out.append(EconomyMove(key=f"eco:farm.place:{typ}@{p[0]:.1f},{p[1]:.1f}", move="farm.place",
                                           actions=((enact, act),), cost=float(price),
                                           eco_gain=level_gain(gd, hz, None, after, float(price)), after=after,
                                           note=f"{typ} at the farm spot ({p[0]:.0f}, {p[1]:.0f}) ${price:,.0f}"))
            else:
                notes.append(f"farm.place {typ}: no spot")
        except Exception as e:  # noqa: BLE001 - no spot this state (noted)
            notes.append(f"farm.place: {type(e).__name__}: {e}")

    # ---- the next tier of every farm on each legal path; the bank chains ----
    for t in farms:
        tid = int(t.id)
        p1, p2 = _tiers(t)
        before = (str(t.type_name), p1, p2)
        for path in (0, 1):
            act = UpgradeTower(tid, path)
            price = price_actions(state, me, gd, (act,))
            if price is None:
                continue
            after = (before[0], p1 + (path == 0), p2 + (path == 1))
            bank = _is_bank_level(gd, *after) and not _is_bank_level(gd, *before)
            mv = "bank" if bank else "farm.tier"
            out.append(EconomyMove(key=f"eco:{mv}:{tid}.{path}->{after[1]}{after[2]}", move=mv,
                                   actions=((enact, act),), cost=float(price),
                                   eco_gain=level_gain(gd, hz, before, after, float(price)), tower_id=tid,
                                   before=before, after=after,
                                   note=f"{t.type_name}#{tid} {p1}-{p2} -> {after[1]}-{after[2]} ${price:,.0f}"))
        if p1 <= 2 and p2 < 2:
            acts = tuple(UpgradeTower(tid, 1) for _ in range(p2, 3))
            price = price_actions(state, me, gd, acts)
            after = (before[0], p1, 3)
            if price is not None and _is_bank_level(gd, *after):
                gap = _gap()
                out.append(EconomyMove(key=f"eco:bank.chain:{tid}->{p1}3", move="bank.chain",
                                       actions=tuple((enact + i * gap, a) for i, a in enumerate(acts)),
                                       cost=float(price), eco_gain=level_gain(gd, hz, before, after, float(price)),
                                       tower_id=tid, before=before, after=after,
                                       note=f"{t.type_name}#{tid} {p1}-{p2} -> {p1}-3 bank ${price:,.0f}"))

    # ---- withdrawals ----
    for b in getattr(eco_row, "banks", ()) or ():
        cash = float(b.withdrawable)
        if cash <= 0.0:
            continue
        out.append(EconomyMove(key=f"eco:withdraw:{int(b.tower_id)}", move="withdraw",
                               actions=((enact, WithdrawBank(int(b.tower_id))),), cost=0.0,
                               eco_gain={h: cash for h in GAIN_HORIZONS}, tower_id=int(b.tower_id),
                               cash_now=cash, withdraws=(int(b.tower_id),),
                               note=f"withdraw bank #{int(b.tower_id)} ${cash:,.0f}"))

    # ---- the eco chain, sized by the EcoModel ----
    try:
        mv = eco_chain_move(state, me, gd, hz, loadout=loadout, rnd=rnd)
        if mv is not None:
            out.append(mv)
    except Exception as e:  # noqa: BLE001 - no eco chain this state (noted)
        notes.append(f"eco.chain: {type(e).__name__}: {e}")
    return out


def _gap() -> int:
    from bloonsim.lab.answers import _gaps

    return int(_gaps()[0])


def eco_chain_move(state: Any, me: int, gd: Any, hz: _Horizon | None = None, *, loadout: Sequence[str],
                   rnd: int) -> EconomyMove | None:
    """The eco chain of the round's modal eco set, sized by ``search.candidates.eco_model`` (module docstring) and
    capped at the send queue's free room now (``analysis.sends.queue_free`` less our sends submitted and not applied,
    as ``search.candidates.eco_chain`` caps it); None without an eco send, the cash for one or room in the queue.
    Uncapped, a chain of 5 chosen into a full queue went out one send per ~55 ticks as the queue drained and held
    every later economy choice behind it (DUEKGRF/0 r3: two farm tiers chosen, never submitted)."""
    from bloonsim.analysis.sends import queue_free
    from bloonsim.search import candidates as C

    try:
        mine = sum(1 for sa in getattr(state, "pending_actions", ()) or ()
                   if int(sa.player) == int(me) and type(sa.action).__name__ == "SendBloons")
        room = int(queue_free(state, me)) - int(mine)
    except Exception:  # noqa: BLE001 - no queue to read: the model's own cap
        room = 5
    if room <= 0:
        return None
    ctx = _search_ctx(state, me, gd, loadout, rnd)
    model, start = C.eco_model(ctx, _priors(), quota=min(5, room))
    ecos = [m for m in model.moves(start, 0) if str(m.key).startswith("eco:") and m.cost > 0]
    if not ecos:
        return None
    m = max(ecos, key=lambda x: (int(str(x.key).split(":")[1]), x.key))
    n = int(str(m.key).split(":")[1])
    if hz is None:
        from bloonsim.economy.eco_table import eco_row as _eco_row

        hz = _horizons(state, me, gd, _eco_row(state, me, gd), rnd)
    n_left = len(model.pays)
    ret = (-float(m.cost) + float(m.d_flow) * (n_left + float(model.p_rem))) / float(m.cost)
    bound = {"upper_bound": round(float(C.upper_bound(model, start, 0)), 2),
             "nothing_score": round(float(C.nothing_score(model, start, 0)), 2),
             "return_per_dollar": round(ret, 4), "payouts": n_left, "quota": min(5, room),
             "cash": round(float(start.cash), 2)}
    a0 = m.actions[0][1]
    name = f"{a0.bloonset}{'+c' if a0.camo else ''}{'+r' if a0.regrow else ''}"
    return EconomyMove(key=f"eco:eco.chain:{name}x{n}", move="eco.chain", actions=tuple(m.actions),
                       cost=float(m.cost), eco_gain=chain_gain(hz, float(m.d_income)), count=n,
                       d_income=float(m.d_income), bound=bound,
                       note=f"{n} x {name} ${float(m.cost):,.0f} +{float(m.d_income):.1f} income")


__all__ = ["EconomyMove", "GAIN_HORIZONS", "KIND", "PRIOR_ORDER", "SCHEMA", "chain_gain", "eco_chain_move",
           "eco_value", "enumerate_economy_moves", "level_gain", "priced_cost"]
