"""The ECO table: one row per side, recomputed every tick without forks (docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md
§2.2), input 1 of the decision core.

A row is read from an engine ``MatchState`` (the live belief or a headless match, either side) and carries:

* the side's cash (his: an estimate with an interval), income, the ticks to the next income payout;
* the farm book (:class:`FarmRow` per eco tower: tiers, bananas per payout cycle, uncollected bananas, sell value,
  the next tier's price and payback), the banks (:class:`BankRow`: balance as a lower bound, capacity, what a
  withdrawal pays now) and the defence towers (:class:`DefenceRow`, least coverage loss first);
* the liquid tiers L0 = cash, L1 = L0 + what selling every eco tower pays (``engine.towers.sale_proceeds``: its
  sell value + a bank's balance, which the engine's sale credits; so "L1 + the banks' balances" equals L1), L2 = L1
  + the defence sells (cumulative, in the defence order);
* the forward economy under hold ``E_hold`` at the 1st / 2nd / 3rd income payout from now and at the pro p50 game
  length, in closed form (no fork).

``E_hold(+k)`` is ``search.value.economy`` (the value the forks' end states are priced with) of the side's state as
it will stand right after its k-th payout from now, projected:

    cash_T + (uncollected + produced) x 0.98 + bank_T + income_T x P_rem(r_T) + farm_rate x R_rem(r_T) x 0.98 + sell

with ``cash_T`` = cash + the k payouts (income x multiplier; a bank's IncomeChange raises the income at each round
start), ``produced`` = the bananas the farms drop by then (the pickups still in their RandomFire wait, each
weapon's shots left this round from its own weapon state, then MaxShots per round spread over the spawn window, the
mean RandomFire wait + :data:`SHOT_LAG_TICKS` late; values x MoneyMultiplier, ``MoneyRangeIncreasePerRound``
included; an AutoCollect pickup is cash), ``bank_T`` = each
bank's balance with its deposits (capped at MaxMoney) and its round-start interest, ``r_T`` = the round at that tick
(the next round start from the host's timers, else from the fields' completion; later rounds at window +
:data:`ROUND_TAIL_S`), ``R_rem`` / ``P_rem`` = ``search.value.remaining``. ``E_hold(end)`` = cash + bananas x 0.98 +
bank balances + sell values at the start of round ``r + R_rem(r)`` (the p50 game end): every payout, shot, deposit
and interest step up to it, no forward term.

Every eco tower's share of ``E_hold`` is separable (``FarmRow.hold_value``: its bananas x 0.98, its forward rate,
its bank balance, its IncomeChange stream, its resale), so :func:`eco_delta` prices "spend this cash now and sell
these towers" exactly in this model: ``-spend + sum(sell value (+ the withdrawn balance of a bank) - hold_value)``;
a defence tower has no forward economy, so its sale adds its sell value (the coverage it loses is priced by the
ANSWER table, not here).

Checked against real hold forks (``tests/economy/test_eco_table.py``, 8 boards x 2 sides x +1 / +2 / +3: within
2 % of the fork's ``search.value.economy``, the projected round equal to the fork's). Known gap on the fork's side:
``fork.forker.read_side`` counts an expired banana at its raw value, without its MoneyMultiplier, so a fork reads
less than this table (which counts what the collector gets) once x-1 / x-2 bananas expire; corrected for that the
gap is the pickups' timing alone (at most 1.0 % on the boards).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, fields
from typing import Any, Iterable, Mapping, Sequence

SCHEMA = "eco/1"

#: the horizons of ``EcoRow.e_hold`` (payouts from now; "end" = the pro p50 game length)
HORIZONS: tuple[str, ...] = ("+1", "+2", "+3", "end")
PAYOUT_HORIZONS: tuple[int, ...] = (1, 2, 3)

#: ``search.value.COLLECT_RATE``: the share of the bananas the real collector picks up
COLLECT_RATE = 0.98

#: a farm shot's banana appears this many ticks after the shot when its weapon has no RandomFire ``WaitTimeRange``
#: to take the mean of (the random 0-2 s delay of engine.collectables' module notes)
FIRE_DELAY_TICKS = 60

#: a measured lag of the farms' pickups behind the spread model (round start + i x window / MaxShots + the mean
#: RandomFire wait): the COLLECTABLE_SPAWNED ticks of the test boards' farms trail it by 27-36 ticks on average
#: (the per-shot spread is the RandomFire wait's, +-60 ticks); not traced to an engine rule (a wind-up / the
#: cooldown's first-tick convention), kept as the constant that closes the gap
SHOT_LAG_TICKS = 30

#: seconds from a field's last natural spawn (round start + spawn window) to its round completion, the time the last
#: natural bloons take to be popped or to leak. A measured constant: on the test boards (light defences, leaks) the
#: fields completed 1.7-12.4 s after their spawn end; 3.0 puts every projected round at the forks' round (1.0 put
#: two +1 horizons a round early, -7 % of E). The real value depends on the board (a weak defence lets the last
#: bloon walk the track), so this is the projection's main error when a horizon falls near a round start
CLEAR_S = 3.0

#: a round's length past its spawn window when both fields complete together: CLEAR_S + the host-last gap
#: (``constants.NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S`` 2.0 s; ``economy.ledger.round_ticks`` uses the same gap)
ROUND_TAIL_S = CLEAR_S + 2.0


# ------------------------------------------------------------------------------------------------------------------
# the rows
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class FarmRow:
    """One eco tower (``economy.sells.ECO_TOWERS``). ``rate_per_round``: ``ledger.farm_rate`` of its level
    (MaxShots x mean money x multiplier, bank deposits included, as ``search.value.features_at`` counts it);
    ``payout_per_cycle``: that rate over one income payout period of this round; ``uncollected``: its alive bananas
    (value x money multiplier); ``sell_value``: ``engine.towers.sell_value`` (the tower part; a bank's sale pays
    ``BankRow.withdrawable`` on top, ``engine.towers.sale_proceeds``); ``next_tier_*``: the next main-path
    tier (``ledger.next_tier``, legal combos only; price from ``analysis.eco.step_cost``) and its payback in ticks
    (price / the rate it adds per round x this round's length; None: no next tier or no added rate);
    ``hold_value``: this tower's share of ``EcoRow.e_hold`` per horizon (what selling it gives up)."""

    tower_id: int
    type: str
    tiers: tuple[int, int]
    is_bank: bool
    rate_per_round: float
    payout_per_cycle: float
    uncollected: float
    sell_value: float
    next_tier_path: int | None
    next_tier_cost: float | None
    next_tier_payback_ticks: int | None
    hold_value: tuple[float, ...]


@dataclass(frozen=True)
class BankRow:
    """One bank (an eco tower with a ``MaxMoney`` weapon). ``balance_lower_bound``: its balance in the state (or
    the caller's ``bank_balances``, e.g. ``ledger.BankLedger`` for our own banks); for his side his withdrawals are
    unknown (``balance_known`` False) and the state's balance is only what the belief carries. ``withdrawable``: the
    cash a WithdrawBank pays now. ``withdraw_delta``: ``E_hold`` change per horizon of withdrawing it now (the
    balance in hand against its interest and the cap)."""

    tower_id: int
    balance_lower_bound: float
    capacity: float
    interest: float
    income_change: float
    withdrawable: float
    balance_known: bool
    withdraw_delta: tuple[float, ...]


@dataclass(frozen=True)
class DefenceRow:
    """One non-eco tower: sell value and ``coverage_loss``, a PROXY (its share of the side's defence sell value;
    ``coverage_is_proxy`` True) until the ANSWER table's hold row prices the coverage itself (PLAN §2.2)."""

    tower_id: int
    type: str
    tiers: tuple[int, int]
    sell_value: float
    coverage_loss: float
    coverage_is_proxy: bool = True


@dataclass(frozen=True)
class EcoRow:
    """The ECO table row of one side (module docstring). Tuples per horizon follow ``horizons``."""

    schema: str
    side: int
    tick: int
    round: int
    cash: float
    cash_is_estimate: bool
    cash_interval: tuple[float, float]
    income: float
    income_multiplier: float
    ticks_to_payout: int | None
    horizons: tuple[str, ...]
    horizon_ticks: tuple[int, ...]
    horizon_rounds: tuple[int, ...]
    farms: tuple[FarmRow, ...]
    banks: tuple[BankRow, ...]
    defence: tuple[DefenceRow, ...]
    bank_balance: float
    sellable_eco: float
    sellable_defence: float
    eco_sell_order: tuple[int, ...]
    liquid_l0: float
    liquid_l1: float
    liquid_l1_banks: float
    liquid_l2: tuple[float, ...]
    e_hold: tuple[float, ...]
    e_hold_lo: tuple[float, ...]
    e_hold_hi: tuple[float, ...]

    def e(self, horizon: int | str = 3) -> float:
        """``E_hold`` at ``horizon`` (1 / 2 / 3 payouts, or "end")."""
        return self.e_hold[horizon_index(horizon)]

    def to_dict(self) -> dict[str, Any]:
        """A JSON-serialisable dict (tuples as lists); :meth:`from_dict` reads it back."""
        return _jsonable(asdict(self))

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "EcoRow":
        kw = dict(d)
        kw["farms"] = tuple(_row(FarmRow, x) for x in kw.get("farms", ()))
        kw["banks"] = tuple(_row(BankRow, x) for x in kw.get("banks", ()))
        kw["defence"] = tuple(_row(DefenceRow, x) for x in kw.get("defence", ()))
        return _row(cls, kw)


def _jsonable(v: Any) -> Any:
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _row(cls: type, d: Mapping[str, Any]) -> Any:
    kw = {}
    for f in fields(cls):
        if f.name not in d:
            continue
        v = d[f.name]
        if isinstance(v, list):
            v = tuple(tuple(x) if isinstance(x, list) else x for x in v)
        kw[f.name] = v
    return cls(**kw)


def horizon_index(horizon: int | str | None) -> int:
    """The position of ``horizon`` (1 / 2 / 3 payouts, "+k", "end" / None) in :data:`HORIZONS`."""
    if horizon is None or horizon == "end":
        return HORIZONS.index("end")
    if isinstance(horizon, str):
        return HORIZONS.index(horizon if horizon.startswith("+") else f"+{horizon}")
    h = int(horizon)
    if h not in PAYOUT_HORIZONS:
        raise ValueError(f"horizon {horizon!r}: one of {PAYOUT_HORIZONS} or 'end'")
    return h - 1


# ------------------------------------------------------------------------------------------------------------------
# the projection: round starts, payouts, shots (pure functions of the state)
# ------------------------------------------------------------------------------------------------------------------

def _ticks(seconds: float) -> int:
    from bloonsim.constants import DT

    return int(math.ceil(float(seconds) / float(DT) - 1e-6))


def round_starts(ms: Any, gd: Any, upto_round: int) -> list[tuple[int, int]]:
    """(start tick, round) of the rounds ``ms.round.current + 1 .. upto_round``: the next start from the host's
    round-start timers (the earliest one for that round) and the fields' completion (a completed field at its
    completion time, an active one at its spawn end + :data:`CLEAR_S`; the host's scheduling rule of
    ``match.rounds``), the later ones every window + :data:`ROUND_TAIL_S`."""
    from bloonsim.constants import (DT, NEXT_ROUND_AFTER_GUEST_COMPLETE_S, NEXT_ROUND_AFTER_HOST_COMPLETE_S,
                                    NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S)
    from bloonsim.economy.checkpoints import round_windows

    t0 = int(ms.tick)
    cur = int(ms.round.current)
    out: list[tuple[int, int]] = []
    if int(upto_round) <= cur:
        return out
    now = float(ms.time)
    best: float | None = None
    for tm in ms.round.timers:
        if int(tm.round) == cur + 1:
            left = float(tm.threshold) - float(tm.elapsed)
            best = left if best is None else min(best, left)
    if cur >= 1:
        host = int(getattr(ms.config.unknowns, "host_slot", 0))
        done: dict[int, float] = {}
        for s in (0, 1):
            sr = ms.sides[s].round
            if not sr.active and sr.completed_at is not None:
                done[s] = float(sr.completed_at)
            else:
                end = float(ms.round.round_started_at) + float(sr.spawn_window or round_windows(gd, cur))
                done[s] = max(now, end) + CLEAR_S
        ch, cg = done[host], done[1 - host]
        if cg <= ch:
            est = ch + NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S
        else:
            est = min(ch + NEXT_ROUND_AFTER_HOST_COMPLETE_S, cg + NEXT_ROUND_AFTER_GUEST_COMPLETE_S)
        left = max(0.0, est - now)
        best = left if best is None else min(best, left)
    if best is None:
        best = 0.0
    # a timer due after n more increments fires in the PRE phase of tick t0 + n - 1
    s = t0 + max(0, int(math.ceil(max(0.0, best) / float(DT) - 1e-6)) - 1)
    r = cur + 1
    out.append((s, r))
    while r < int(upto_round):
        s += _ticks(round_windows(gd, r) + ROUND_TAIL_S)
        r += 1
        out.append((s, r))
    return out


@dataclass(frozen=True)
class _Weapon:
    """One pickup weapon. Per shot fired in round r: ``banana`` + r x ``banana_r`` on the ground (mean money x
    MoneyMultiplier x CollectableIncomeMul, ``MoneyRangeIncreasePerRound`` as ``engine.collectables``),
    ``auto`` + r x ``auto_r`` collected at once (``AutoCollect``), ``bank`` + r x ``bank_r`` deposited (``Bank``:
    no MoneyMultiplier)."""

    banana: float
    banana_r: float
    auto: float
    auto_r: float
    bank: float
    bank_r: float
    shots: tuple[tuple[int, int], ...]  # (the tick its pickups appear at, the round it fired in)

    def ground(self, before: int) -> float:
        return sum(self.banana + r * self.banana_r for x, r in self.shots if x < before)

    def collected(self, before: int) -> float:
        return sum(self.auto + r * self.auto_r for x, r in self.shots if x < before)


@dataclass(frozen=True)
class _Tower:
    tid: int
    typ: str
    p1: int
    p2: int
    weapons: tuple[_Weapon, ...]
    cap: float
    mult: float
    ic: float  # IncomeChange per round start


def _tower_model(ms: Any, gd: Any, side: int, t: Any, starts: Sequence[tuple[int, int]], end_tick: int) -> _Tower:
    """The pickups (bananas / deposits) of eco tower ``t`` to ``end_tick``: this round's shots left from its weapon
    state (``shots_this_round``, the running cooldown), then MaxShots per round at start + i x window / MaxShots."""
    from bloonsim.constants import DT
    from bloonsim.economy.checkpoints import round_windows
    from bloonsim.engine.towers import WeaponPhase

    t0 = int(ms.tick)
    cim = float(getattr(gd.rules, "collectable_income_mul", 1.0) or 1.0)
    rt = gd.resolved(str(t.type_name), tuple(t.upgrade_seq))
    sw = float(ms.sides[side].round.spawn_window or 0.0)
    sd = ms.sides[side]
    pending = [x for x in list(sd.tasks.values()) + list(sd.pending_tasks)
               if getattr(x, "kind", None) == "randomfire" and getattr(x, "alive", False)]
    out: list[_Weapon] = []
    cap, mult, ic = 0.0, 1.0, 0.0
    for slot, w in enumerate(rt.weapons):
        if w is None:
            continue
        p = w.params
        if p.get("MaxMoney"):
            cap = max(cap, float(p["MaxMoney"]))
            mult = float(p.get("InterestMultiplier", 1.0) or 1.0)
        vals = {"banana": [0.0, 0.0], "auto": [0.0, 0.0], "bank": [0.0, 0.0]}
        delay = None
        for task in w.walk():
            tp = task.params
            if task.type == "RandomFire" and delay is None:
                wr = tp.get("WaitTimeRange") or (0.0, 0.0)
                try:
                    delay = _ticks(0.5 * (float(wr[0]) + float(wr[-1])))
                except (TypeError, ValueError, IndexError):
                    delay = None
            mr = tp.get("MoneyRange") or [0, 0]
            inc = tp.get("MoneyRangeIncreasePerRound") or [0, 0]
            try:
                mean = 0.5 * (float(mr[0]) + float(mr[-1]))
                mean_r = 0.5 * (float(inc[0]) + float(inc[-1]))
            except (TypeError, ValueError, IndexError):
                mean = mean_r = 0.0
            mm = float(tp.get("MoneyMultiplier", 1.0) or 1.0)
            if task.type == "Collectable":
                key = "bank" if tp.get("Bank") else ("auto" if tp.get("AutoCollect") else "banana")
                m = cim * (1.0 if key == "bank" else mm)
                vals[key][0] += mean * m
                vals[key][1] += mean_r * m
            elif task.type == "IncomeChange" and p.get("FiresOnRoundEnd"):
                ic += mean * mm
        if p.get("FiresOnRoundEnd") or not any(v[0] > 0 or v[1] > 0 for v in vals.values()):
            continue
        mx = max(1, int(p.get("MaxShots") or 1))
        late = (FIRE_DELAY_TICKS if delay is None else int(delay)) + SHOT_LAG_TICKS
        ws = t.weapons[slot] if slot < len(t.weapons) else None
        sd_round = int(ms.sides[side].round.round)
        # the shots already fired whose pickup is still in its RandomFire wait
        shots: list[tuple[int, int]] = [(t0 + _ticks(max(0.0, float(x.wait))) + 1, sd_round) for x in pending
                                        if int(x.owner_tower) == int(t.id) and x.weapon_slot == slot]
        if ws is not None:
            left = max(0, mx - int(ws.shots_this_round))
            cd = ws.cooldown_override
            if cd is None or float(cd) <= 0:
                cd = (sw or round_windows(gd, max(1, sd_round))) / mx
            cd = float(cd)
            first = t0 + (_ticks(max(0.0, cd - float(ws.timer))) if ws.phase == WeaponPhase.COOLDOWN else 0)
            shots += [(first + int(round(j * cd / float(DT))) + late, sd_round) for j in range(left)]
        for s, r in starts:
            if s >= end_tick:
                break
            cd = round_windows(gd, r) / mx
            shots += [(s + int(round(i * cd / float(DT))) + late, int(r)) for i in range(1, mx + 1)]
        out.append(_Weapon(banana=vals["banana"][0], banana_r=vals["banana"][1], auto=vals["auto"][0],
                           auto_r=vals["auto"][1], bank=vals["bank"][0], bank_r=vals["bank"][1],
                           shots=tuple(sorted(shots))))
    return _Tower(tid=int(t.id), typ=str(t.type_name), p1=int(t.p1), p2=int(t.p2), weapons=tuple(out), cap=cap,
                  mult=mult, ic=ic)


def _bank_path(tw: _Tower, balance: float, starts: Sequence[int], reads: Sequence[int]) -> list[float]:
    """The bank's balance at each read tick (state before that tick): deposits capped at MaxMoney, the round-start
    interest ``trunc(f32(balance) x f32(InterestMultiplier))`` capped (``engine.collectables``)."""
    from bloonsim.engine.collectables import _interest

    cap = tw.cap if tw.cap > 0 else math.inf
    ev: list[tuple[int, int, float]] = [(int(s), 0, 0.0) for s in starts]
    for w in tw.weapons:
        if w.bank > 0 or w.bank_r > 0:
            ev += [(int(x), 1, w.bank + r * w.bank_r) for x, r in w.shots]
    ev.sort()
    out: list[float] = []
    bal = float(balance)
    i = 0
    for rd in reads:
        while i < len(ev) and ev[i][0] < rd:
            tick, kind, v = ev[i]
            bal = min(_interest(bal, tw.mult, "trunc"), cap) if kind == 0 else min(bal + v, cap)
            i += 1
        out.append(bal)
    return out


# ------------------------------------------------------------------------------------------------------------------
# the row
# ------------------------------------------------------------------------------------------------------------------

def _is_estimate(ms: Any, side: int, cash_interval: Any) -> bool:
    if cash_interval is not None:
        return True
    local = getattr(ms.config, "local_slot", None)
    return local is not None and int(local) != int(side)


def eco_row(state: Any, side: int, gd: Any, *, tick: int | None = None,
            cash_interval: tuple[float, float] | None = None,
            bank_balances: Mapping[int, float] | None = None) -> EcoRow:
    """The ECO row of ``side`` from the engine state ``state`` (module docstring). ``tick``: the row's label (default
    ``state.tick``; the projection always starts at ``state.tick``); ``cash_interval``: (lo, hi) of his cash (the
    importer's estimates; the row is then flagged an estimate and ``e_hold_lo`` / ``e_hold_hi`` carry the interval);
    ``bank_balances``: tower id -> balance overriding the state's (our ``ledger.BankLedger``). Pure: the state is
    not modified."""
    from bloonsim.analysis.eco import payout_ticks
    from bloonsim.economy import ledger
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.engine.collectables import collectables_of
    from bloonsim.engine.towers import sale_proceeds, sell_value
    from bloonsim.search.value import remaining

    ms = state
    d = int(side)
    pl = ms.players[d]
    sd = ms.sides[d]
    t0 = int(ms.tick)
    cur = int(ms.round.current)
    r_now = max(1, cur)
    period = float(getattr(gd.rules, "give_cash_timer", 6.0) or 6.0)
    cash = float(pl.cash)
    income = float(pl.income)
    imult = float(getattr(pl, "income_multiplier", 1.0) or 1.0)
    estimate = _is_estimate(ms, d, cash_interval)
    lo, hi = (float(cash_interval[0]), float(cash_interval[1])) if cash_interval is not None else (cash, cash)
    lo, hi = min(lo, cash), max(hi, cash)

    # ---- the schedule: the end round, the round starts, the payouts, the read ticks ----
    r_rem_now, _p = remaining(r_now, gd)
    end_round = r_now + int(r_rem_now)
    starts = round_starts(ms, gd, end_round)
    t_end = int(starts[-1][0]) + 1 if starts else t0 + 1
    pay_period = _ticks(period)
    pays = payout_ticks(float(pl.income_timer), t0, max(t_end, t0 + pay_period * 4 + 2), period=period)
    reads = [int(p) + 1 for p in pays[:len(PAYOUT_HORIZONS)]]
    while len(reads) < len(PAYOUT_HORIZONS):  # (no payout: a game-over side; the reads stay ordered)
        reads.append((reads[-1] if reads else t0) + pay_period)
    reads.append(max(t_end, reads[-1]))
    start_ticks = [int(s) for s, _ in starts]

    def round_at(t: int) -> int:
        return cur + sum(1 for s in start_ticks if s < t)

    rounds = [round_at(t) for t in reads]
    rem = [remaining(max(1, r), gd) for r in rounds[:-1]]

    def n_pays(t: int) -> int:
        return sum(1 for p in pays if p < t)

    def ic_stream(ic: float, k: int) -> float:
        """An IncomeChange of ``ic`` per round start: the extra income paid before read ``k`` (x multiplier) and,
        for a payout horizon, the extra income x P_rem."""
        t = reads[k]
        paid = sum(ic * imult * sum(1 for s in start_ticks if s <= p) for p in pays if p < t)
        if k < len(PAYOUT_HORIZONS):
            paid += ic * sum(1 for s in start_ticks if s < t) * float(rem[k][1])
        return paid

    # ---- the towers ----
    eco_types = {t for t in ECO_TOWERS if t in gd.towers}
    towers = sorted((t for t in sd.towers.values() if t.kind == "tower" and t.type_name in gd.towers),
                    key=lambda t: t.id)
    unc_by: dict[int, float] = {}
    unc_total = 0.0
    for c in collectables_of(sd, d):
        if getattr(c, "gives_lives", False):
            continue
        v = float(c.value) * float(c.money_multiplier)
        unc_total += v
        unc_by[int(c.owner_tower)] = unc_by.get(int(c.owner_tower), 0.0) + v
    rnd_ticks = float(ledger.round_ticks(gd, r_now))
    unknowns = ms.config.unknowns
    sell_round = int(sd.round.round)

    farms: list[FarmRow] = []
    banks: list[BankRow] = []
    defence: list[tuple[Any, float]] = []
    base_bank = 0.0
    proceeds_eco = 0.0  # what selling every eco tower pays now (engine.towers.sale_proceeds: + the banks' balances)
    for t in towers:
        sv = float(sell_value(t, gd, sell_round, unknowns=unknowns))
        if t.type_name not in eco_types:
            defence.append((t, sv))
            continue
        tw = _tower_model(ms, gd, d, t, starts, reads[-1])
        rate = float(ledger.farm_rate(gd, [(tw.typ, tw.p1, tw.p2)]))
        bal0 = 0.0
        if tw.cap > 0:
            if bank_balances is not None and int(t.id) in bank_balances:
                bal0 = float(bank_balances[int(t.id)])
            elif getattr(t, "bank", None) is not None:
                bal0 = float(t.bank.balance)
        bal = _bank_path(tw, bal0, start_ticks, reads) if tw.cap > 0 else [0.0] * len(reads)
        proceeds_eco += float(sale_proceeds(t, gd, sell_round, unknowns=unknowns, balance=bal0))
        hold: list[float] = []
        for k, rd in enumerate(reads):
            v = (COLLECT_RATE * sum(w.ground(rd) for w in tw.weapons) + sum(w.collected(rd) for w in tw.weapons)
                 + bal[k] + ic_stream(tw.ic, k) + sv)
            if k < len(PAYOUT_HORIZONS):
                v += rate * float(rem[k][0]) * COLLECT_RATE
            hold.append(v)
        nxt_path = nxt_cost = nxt_pay = None
        legal = getattr(gd.towers[tw.typ], "legal_combos", None)
        for path, a, b in ledger.next_tier(tw.p1, tw.p2, bank=True):
            if legal and (a, b) not in legal:
                continue
            nxt_path, nxt_cost = int(path), _tier_cost(ms, gd, d, t, int(path))
            if nxt_cost is not None:
                gain = float(ledger.farm_rate(gd, [(tw.typ, a, b)])) - rate
                _d, _c, ic_after = ledger.bank_params(gd, tw.typ, a, b)
                gain += (float(ic_after) - tw.ic) * imult * rnd_ticks / max(1.0, float(pay_period))
                nxt_pay = int(math.ceil(nxt_cost / gain * rnd_ticks)) if gain > 1e-9 else None
            break
        farms.append(FarmRow(tower_id=int(t.id), type=tw.typ, tiers=(tw.p1, tw.p2), is_bank=tw.cap > 0,
                             rate_per_round=rate, payout_per_cycle=rate * float(pay_period) / max(1.0, rnd_ticks),
                             uncollected=unc_by.get(int(t.id), 0.0), sell_value=sv, next_tier_path=nxt_path,
                             next_tier_cost=nxt_cost, next_tier_payback_ticks=nxt_pay, hold_value=tuple(hold)))
        if tw.cap > 0:
            base_bank += bal0
            empty = _bank_path(tw, 0.0, start_ticks, reads)
            banks.append(BankRow(tower_id=int(t.id), balance_lower_bound=bal0, capacity=tw.cap, interest=tw.mult,
                                 income_change=tw.ic, withdrawable=bal0, balance_known=not estimate,
                                 withdraw_delta=tuple(bal0 + e - b for e, b in zip(empty, bal))))
    # non-eco banks (a bank state on a tower outside the eco types) count in E as the fork reads them
    other_bank = sum(float(t.bank.balance) for t in sd.towers.values()
                     if getattr(t, "bank", None) is not None and t.type_name not in eco_types)

    # ---- the side's base (cash, income, the bananas on the ground) + the towers' shares ----
    e: list[float] = []
    for k, rd in enumerate(reads):
        v = cash + income * imult * n_pays(rd) + COLLECT_RATE * unc_total + other_bank
        if k < len(PAYOUT_HORIZONS):
            v += income * float(rem[k][1])
        v += sum(f.hold_value[k] for f in farms)
        e.append(v)

    d_total = sum(sv for _, sv in defence)
    drows = [DefenceRow(tower_id=int(t.id), type=str(t.type_name), tiers=(int(t.p1), int(t.p2)), sell_value=sv,
                        coverage_loss=(sv / d_total) if d_total > 0 else 0.0)
             for t, sv in sorted(defence, key=lambda x: (x[1], int(x[0].id)))]
    # a sale pays the bank's balance too (match.match._do_sell): the eco towers' sellable value is their proceeds, and
    # L1 (sell every eco tower) already holds the balances, so L1 + banks equals L1
    sell_eco = proceeds_eco
    order = [f.tower_id for f in sorted((f for f in farms if not f.is_bank),
                                        key=lambda f: (sum(f.tiers), f.sell_value, f.tower_id))]
    order += [f.tower_id for f in sorted((f for f in farms if f.is_bank), key=lambda f: (f.sell_value, f.tower_id))]
    l1 = cash + sell_eco
    l2, acc = [], l1
    for r in drows:
        acc += r.sell_value
        l2.append(acc)
    first_pay = int(pays[0]) - t0 if pays else None
    return EcoRow(schema=SCHEMA, side=d, tick=int(t0 if tick is None else tick), round=cur, cash=cash,
                  cash_is_estimate=estimate, cash_interval=(lo, hi), income=income, income_multiplier=imult,
                  ticks_to_payout=first_pay, horizons=HORIZONS, horizon_ticks=tuple(reads),
                  horizon_rounds=tuple(rounds), farms=tuple(farms), banks=tuple(banks), defence=tuple(drows),
                  bank_balance=base_bank, sellable_eco=sell_eco, sellable_defence=d_total,
                  eco_sell_order=tuple(order), liquid_l0=cash, liquid_l1=l1,
                  liquid_l1_banks=l1, liquid_l2=tuple(l2), e_hold=tuple(e),
                  e_hold_lo=tuple(x - (cash - lo) for x in e), e_hold_hi=tuple(x + (hi - cash) for x in e))


def _tier_cost(ms: Any, gd: Any, side: int, t: Any, path: int) -> float | None:
    from bloonsim.analysis.eco import step_cost
    from bloonsim.match.actions import UpgradeTower

    try:
        return float(step_cost(ms, side, [UpgradeTower(int(t.id), int(path))], gd))
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def eco_rows(state: Any, gd: Any, *, me: int | None = None, his_cash_interval: tuple[float, float] | None = None,
             bank_balances: Mapping[int, float] | None = None) -> tuple[EcoRow, EcoRow]:
    """(ours, his): ``me`` default ``state.config.local_slot`` (the live client's own field), else 0;
    ``his_cash_interval`` / ``bank_balances`` (ours) as in :func:`eco_row`."""
    if me is None:
        local = getattr(state.config, "local_slot", None)
        me = int(local) if local is not None else 0
    me = int(me)
    return (eco_row(state, me, gd, bank_balances=bank_balances),
            eco_row(state, 1 - me, gd, cash_interval=his_cash_interval))


# ------------------------------------------------------------------------------------------------------------------
# the pricing function the RUSH and ANSWER tables call
# ------------------------------------------------------------------------------------------------------------------

def eco_delta(row: EcoRow, *, spend: float = 0.0, sells: Iterable[int] = (), withdraws: Iterable[int] = (),
              horizon_payouts: int | str = 3) -> float:
    """The change of ``row``'s ``E_hold`` at ``horizon_payouts`` (1 / 2 / 3, or "end") if the side spends ``spend``
    cash now, sells the towers ``sells`` and withdraws the banks ``withdraws`` (deterministic, pure):

    * spend: ``-spend`` (cash only: a send's income change or a bought tower's own economy is the caller's term);
    * an eco tower sold: its sell value - its ``hold_value`` (its bananas, forward rate, IncomeChange stream, bank
      balance and resale over the horizon); a bank's sale also pays its balance (``match.match._do_sell``,
      ``engine.towers.sale_proceeds``), adding its ``withdrawable``;
    * a defence tower sold: its sell value (E has no defence term; the coverage is the ANSWER table's);
    * a bank withdrawn (not sold): its ``withdraw_delta``.

    Unknown tower ids raise ``KeyError``."""
    k = horizon_index(horizon_payouts)
    farms = {f.tower_id: f for f in row.farms}
    banks = {b.tower_id: b for b in row.banks}
    defence = {r.tower_id: r for r in row.defence}
    out = -float(spend)
    sold: set[int] = set()
    for tid in sells:
        tid = int(tid)
        if tid in sold:
            continue
        sold.add(tid)
        if tid in farms:
            f = farms[tid]
            out += f.sell_value - f.hold_value[k] + (banks[tid].withdrawable if tid in banks else 0.0)
        elif tid in defence:
            out += defence[tid].sell_value
        else:
            raise KeyError(f"tower {tid} is not on side {row.side}'s board")
    for tid in dict.fromkeys(int(x) for x in withdraws):
        if tid in sold:
            continue
        if tid not in banks:
            raise KeyError(f"tower {tid} is not a bank of side {row.side}")
        out += banks[tid].withdraw_delta[k]
    return float(out)


__all__ = ["BankRow", "CLEAR_S", "COLLECT_RATE", "DefenceRow", "EcoRow", "FIRE_DELAY_TICKS", "FarmRow", "HORIZONS",
           "PAYOUT_HORIZONS", "ROUND_TAIL_S", "SCHEMA", "eco_delta", "eco_row", "eco_rows", "horizon_index",
           "round_starts"]
