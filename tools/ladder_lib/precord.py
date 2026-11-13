"""P from the record (``LadderParams.P_SOURCE`` "record"): the pro in the seat at the record's start of round j+1.

    tools/ladder.py psource --version V --round K [--loadout own]   # stored games, both P sources, nothing written
    tools/ladder.py psource --pool --round K [--seats M/s ...]       # the pool's seats, record against run P only
    tools/ladder.py psource --round K --detail M/s                   # one seat's cash move, window by window
    tools/ladder.py psource --audit --round K [--brief]              # every pool seat-round 1..K: the move's residual
    tools/ladder.py psource --find bank|ended|modified               # records that exercise a fallback path

Where each quantity comes from (replay records, ``bloonsim.replay.record``; ``T`` = the record's own start of round
j+1, engine ticks; nothing after ``validity.record_end_tick`` is read; a ``dataset_tables.modified_client`` record is
never read):

* ``lives``: the event-9 change points (``rec["lives"]``): exact at ``T``.
* ``cash`` / ``income``: the last GT sample (``rec["series"]``, the sender's own ledger, about every 120 ticks) at or
  before ``T``, moved to ``T`` by
  - the seat's own recorded decisions in between (``replay.record.cash_model``'s deltas: game prices with the round
    term and Price Gouge, sells of the priced spend, sends' cost and eco), with the Monkey Village cost aura applied
    to the placements and upgrades inside a standing village's range (:func:`village_discounts`; the extractor's
    prices carry no aura);
  - the payouts crossed (the phase fitted on the record's GT intervals, ``fit_payout_shift``), scaled by the
    opponent's Eco Choke / Eco Nerf while active (``CASH_MULT_POWERS``);
  - the bananas picked up in between (``rec["collects"]`` x the round's $ per pickup from ``rec["bananas"]``), scaled
    the same way;
  - the round-start tower payments crossed (:func:`round_start_pay`: a standing tower tier whose weapon fires only at
    round start and pays MoneyChange / IncomeChange or an auto-collected Collectable, e.g. the Cobra's Wired Funds
    70 + round), landing ``ROUND_PAY_LAG`` ticks after the round start.
  ``cash_check``: the same move carried to the next sample after ``T`` minus that sample (what the move misses).
  A span with an unpriced decision (an Economy-category power, a bank withdrawal, the sale of a bank tier, which also
  pays the balance) leaves cash and income None (taken
  from the reference run, marked).
* ``towers``: the seat's recorded PlaceTower / UpgradeTower / SellTower up to ``T`` (placement ordinals);
  ``sell_total`` = ``trunc(f32(spent x SellPriceModifier))`` of each standing tower's priced spend (the engine's
  ``sell_value``, the village discount in the spend); a bank's balance is not derivable from a record (the deposit
  count of a partial round is unchecked), so a seat with a bank tier takes ``sell_total`` from the reference run,
  marked; ``farm_rate`` = ``economy.ledger.farm_rate`` of the eco towers' recorded tiers; ``def_value`` as the
  reference run.
* ``collect`` (a reported column, never in W: forward wealth uses ``FARM_COLLECT`` for B and P alike): the seat's
  banana pickup share over the rounds 1 .. j whose eco towers did not change inside the round (``rec["bananas"]``)
  when those are at least ``P_COLLECT_MIN_BANANAS`` bananas, else ``FARM_COLLECT``.
* The cash move's payout phase, stamp jitter and the choke's relay lag are settled per window
  (:meth:`RecordP.resolve`): the smallest residual (in ``RESIDUAL_STEP`` dollars) over the samples before and after
  ``T``, then affordability.
"""

from __future__ import annotations

import argparse
import bisect
import math
import statistics
from typing import Any, Mapping, Sequence

#: the quantities of a P row that can come from the reference run when the record lacks them
P_FIELDS = ("lives", "cash", "income", "sell_total", "farm_rate", "T")

#: the opponent's powers that scale the victim's cash sources (``AddCashMult`` tasks, ``powers_sabotage.money_multiplier``):
#: (multiplier, duration s, blacklisted sources) from ``WeaponDefinitions/SabotagePower/SabotagePower_EcoChoke.weapon``
#: (0.0 for 5.5 s, not SellTower / Task / Tax / PerPop / PerLeak) and ``..._EcoNerf.weapon`` (0.5 for 12 s, every
#: source). The record stamps the caster's message; the victim's field applies it on its own clock a few ticks later
CASH_MULT_POWERS = {"SabotagePower_EcoChoke": (0.0, 5.5, ("SellTower", "Task", "Tax", "PerPop", "PerLeak")),
                    "SabotagePower_EcoNerf": (0.5, 12.0, ())}

_POOL: dict[str, Any] = {}


def _pool_dataset() -> str | None:
    if "ds" not in _POOL:
        from bloonsim.league import pool as P

        try:
            _POOL["ds"] = (P.load_pool().get("dataset") or {}).get("path")
        except Exception:  # noqa: BLE001 - no pool: the default dataset
            _POOL["ds"] = None
    return _POOL["ds"]


def load_record(match_id: str) -> tuple[dict[str, Any] | None, str | None]:
    """(record, None) or (None, why): the match's record from ``paths.records_dataset`` (``PRO_RECORDS_DATASET``);
    a record flagged ``modified_client`` is never returned."""
    from bloonsim.league import paths
    from bloonsim.players.pro import load_records
    from bloonsim.trace import dataset_tables as DT

    try:
        ds = paths.records_dataset(_pool_dataset(), str(match_id))
        rec = load_records(str(ds)).get(str(match_id))
    except (OSError, ValueError) as e:
        return None, f"record unreadable ({type(e).__name__})"
    if rec is None:
        return None, "not in the records dataset"
    if DT.modified_client(rec):
        return None, f"modified client (seats {DT.modified_client(rec)}): never used"
    return rec, None


class RecordP:
    """The record-side P rows of one record under the game data ``gd`` of its rules."""

    def __init__(self, rec: Mapping[str, Any], gd: Any) -> None:
        from bloonsim.league.validity import record_end_tick
        from bloonsim.replay import record as RR
        from bloonsim.trace import dataset as DS

        self.rec, self.gd = rec, gd
        self.off = int(rec.get("tick_offset") or 0)
        end = record_end_tick(rec)
        last = int((rec.get("ticks") or [0, 0])[1]) - self.off
        #: the last engine tick any sample is read at
        self.cut = last if end is None else min(last, int(end))
        self.acts = list(rec.get("actions") or [])
        self.replay = str(rec.get("extractor") or "") == "replay"
        series = {str(s): [r for r in ((rec.get("series") or {}).get(str(s)) or []) if int(r[0]) - self.off <= self.cut]
                  for s in (0, 1)}
        self.series = series
        try:
            self.cm: dict[str, Any] | None = RR.cash_model(self.acts, series, gd)
        except Exception as e:  # noqa: BLE001 - no cash model: cash not moved
            self.cm = None
            self.cm_error = f"{type(e).__name__}: {e}"
        #: decision index -> (Cost pair, village ordinal) of the aura discount the purchase got (``village_discounts``)
        self.discounts: dict[int, tuple[tuple[float, float], int]] = {}
        if self.cm is not None and any(a.get("type") == "PlaceTower" and a.get("tower_type") == "MonkeyVillage"
                                       for a in self.acts):
            self.discounts = village_discounts(self.acts, gd)
            if self.discounts:
                self.cm["deltas"] = discounted_deltas(self.acts, gd, self.discounts)
        #: per victim slot: [(start tick, end tick, multiplier, blacklist)] of the opponent's cash-multiplier powers
        self.cash_mults: dict[int, list[tuple[int, int, float, tuple]]] = {0: [], 1: []}
        for a in self.acts:
            spec = CASH_MULT_POWERS.get(str(a.get("power") or "")) if a.get("type") == "ActivatePower" else None
            if spec is not None and int(a["p"]) in (0, 1):
                t0 = int(a["tick"])
                self.cash_mults[1 - int(a["p"])].append((t0, t0 + int(round(spec[1] * 60)), spec[0], spec[2]))
        from ladder_lib.ref import record_starts

        self.starts = {s: record_starts(rec, s) for s in (0, 1)}
        self._round_of = lambda s, t: DS.round_of(self.starts[s], int(t))[0]

    # -------------------------------------------------------------------------------------------------------------
    def mult_at(self, slot: int, tick: int, source: str) -> float:
        """The product of the opponent's cash multipliers on ``slot``'s ``source`` ("IncomeTick" payouts,
        "FarmCollectable" pickups) active at ``tick`` (:data:`CASH_MULT_POWERS`)."""
        m = 1.0
        for a, b, mult, black in self.cash_mults.get(int(slot), ()):
            if a <= int(tick) < b and source not in black:
                m *= float(mult)
        return m

    def _per_pickup(self, slot: int, rnd: int) -> float | None:
        row = ((self.rec.get("bananas") or {}).get(str(slot)) or {}).get(str(int(rnd)))
        if not row or not row[0]:
            return None
        return float(row[3] or 0.0) / float(row[0])

    def _own(self, slot: int) -> list[int]:
        """The slot's decision indices in tick order (cached)."""
        key = f"_own{int(slot)}"
        if not hasattr(self, key):
            setattr(self, key, sorted((i for i, e in enumerate(self.acts) if int(e["p"]) == int(slot)),
                                      key=lambda i: int(self.acts[i]["tick"])))
        return getattr(self, key)

    def _ticks(self, slot: int) -> list[int]:
        """The ticks of :meth:`_own` (cached)."""
        key = f"_ot{int(slot)}"
        if not hasattr(self, key):
            setattr(self, key, [int(self.acts[i]["tick"]) for i in self._own(slot)])
        return getattr(self, key)

    def _collects(self, slot: int) -> tuple[list[Any], list[int]]:
        """The slot's pickups (``rec["collects"]`` rows) in tick order and their ticks (cached)."""
        key = f"_cl{int(slot)}"
        if not hasattr(self, key):
            rows = sorted(((self.rec.get("collects") or {}).get(str(slot)) or ()), key=lambda r: int(r[0]))
            setattr(self, key, (rows, [int(r[0]) for r in rows]))
        return getattr(self, key)

    #: a round-start payment (:func:`round_start_pay`) lands this many ticks after the record's round start: the
    #: field's round start follows the host's HostStartingARound message the record stamps (run P's snapshot at its
    #: own round start does not hold it either: DUEKHHY/1 676 / 676, the record's next sample +73)
    ROUND_PAY_LAG = 1

    def round_pay(self, slot: int, rnd: int, income: float) -> tuple[float, float]:
        """(cash, income change) the slot's towers standing at the record's start of round ``rnd`` pay then
        (:func:`round_start_pay` per tower at its recorded tiers)."""
        key = (int(slot), int(rnd), round(float(income), 2))
        cache = self.__dict__.setdefault("_rpay", {})
        if key in cache:
            return cache[key]
        t = self.starts[int(slot)].get(int(rnd))
        cash = inc = 0.0
        if t is not None:
            for b in self.board(slot, int(t)).values():
                c, i = round_start_pay(self.gd, b[0], int(b[1]), int(b[2]), int(rnd), income)
                cash += c
                inc += i
        cache[key] = (cash, inc)
        return cash, inc

    def _fitted_pays(self, slot: int) -> list[int]:
        key = f"_fp{int(slot)}"
        if not hasattr(self, key):
            setattr(self, key, sorted(int(q) for q in (((self.cm or {}).get("payouts") or {}).get(int(slot)) or ())))
        return list(getattr(self, key))

    def move(self, slot: int, t0: int, cash: float, inc: float, t: int, pays: Sequence[int] | None = None,
             skip: Sequence[int] = (), extra: Sequence[int] = (), choke: bool = True) -> dict[str, Any]:
        """Cash and income at the end of trace tick ``t`` from ``(cash, inc)`` at the end of tick ``t0``: own
        decisions in (t0, t] (less ``skip``, already in the sample at ``t0``; plus ``extra``, stamped after ``t`` but
        already in the sample at ``t``), payouts in (t0, t] (``pays``, default: the fitted payout ticks), pickups in
        (t0, t]. ``cash`` None when a decision is unpriced; ``low``: the lowest cash right after a purchase."""
        cm = self.cm or {}
        deltas = cm.get("deltas") or []
        lo, hi = cm.get("bounds") or (0.0, -1.0)
        ev: list[tuple[int, int, Any]] = []
        sk = set(skip)
        own, ot = self._own(slot), self._ticks(slot)
        for i in own[bisect.bisect_right(ot, int(t0)):bisect.bisect_right(ot, int(t))]:
            if i not in sk:
                ev.append((int(self.acts[i]["tick"]), 0, i))
        for i in extra:
            ev.append((int(t), 0, i))
        pays = self._fitted_pays(slot) if pays is None else sorted(int(q) for q in pays)
        for q in pays[bisect.bisect_right(pays, int(t0)):bisect.bisect_right(pays, int(t))]:
            ev.append((q, 1, None))
        cl, ct = self._collects(slot)
        for row in cl[bisect.bisect_right(ct, int(t0)):bisect.bisect_right(ct, int(t))]:
            ev.append((int(row[0]), 2, len(row[1] or ())))
        for r, rs in sorted(self.starts[int(slot)].items()):
            if int(t0) < int(rs) + self.ROUND_PAY_LAG <= int(t):
                ev.append((int(rs) + self.ROUND_PAY_LAG, 3, int(r)))
        ev.sort(key=lambda x: (x[0], x[1]))
        out: dict[str, Any] = {"decisions": 0, "payouts": 0, "pickups": 0, "bananas_cash": 0.0, "unpriced_pickups": 0,
                               "unpriced": None, "low": None}
        for q, kind, x in ev:
            if kind == 0:
                dc, di = deltas[x] if x < len(deltas) else (None, 0.0)
                a = self.acts[x]
                if a["type"] == "ActivatePower" and str(a.get("category") or "") == "Economy":
                    dc = None  # an eco power's cash / income (Cash Injection, Eco Boost, ...) is not priced here
                out["decisions"] += 1
                if dc is None:
                    out["unpriced"] = f"{self.acts[x]['type']} at tick {q}"
                    return {**out, "cash": None, "income": None}
                cash += float(dc)
                if float(dc) < 0:  # a purchase or a send: the game never lets cash go below 0
                    out["low"] = cash if out["low"] is None else min(out["low"], cash)
                if di:
                    inc = max(inc + float(di), float(lo))
                    if float(hi) > 0:
                        inc = min(inc, float(hi))
            elif kind == 1:
                m = self.mult_at(slot, q, "IncomeTick") if choke else 1.0
                cash += inc * m
                out["payouts"] += 1
                if m != 1.0:
                    out["choked"] = out.get("choked", 0) + 1
            elif kind == 3:
                dc, di = self.round_pay(slot, int(x), inc)
                dc *= self.mult_at(slot, q, "FarmCollectable")
                cash += dc
                out["round_pay"] = round(out.get("round_pay", 0.0) + dc, 2)
                if di:
                    inc = max(inc + float(di), float(lo))
                    if float(hi) > 0:
                        inc = min(inc, float(hi))
            else:
                v = self._per_pickup(slot, self._round_of(slot, q))
                out["pickups"] += int(x)
                if v is None:
                    out["unpriced_pickups"] += int(x)
                else:
                    v *= self.mult_at(slot, q, "FarmCollectable")
                    cash += v * int(x)
                    out["bananas_cash"] += v * int(x)
        out["bananas_cash"] = round(out["bananas_cash"], 2)
        return {**out, "cash": round(cash, 2), "income": round(inc, 2)}

    #: a decision stamped at most this many ticks after a GT sample may already be in it (a decision's tick is its
    #: message's arrival time, ``replay.record`` [cash])
    JITTER_TICKS = 10
    #: residuals (the move against the next sample) within one step of each other rank equal (a banana's estimated
    #: value is not exact; a payout is about $250, a price at least $25)
    RESIDUAL_STEP = 25.0

    def resolve(self, slot: int, t0: int, c0: float, i0: float, nx: Sequence[Any] | None,
                pv: Sequence[Any] | None = None, t: int | None = None) -> tuple[list[int], list[int], dict[str, Any]]:
        """(payout ticks, decisions already in the sample at ``t0``, facts) around the sample at ``t0``: of every
        payout phase (the payout grid shifted by s, ``fit_payout_shift``'s candidates) and every prefix of the
        decisions stamped within :data:`JITTER_TICKS` after the sample at ``t0`` or after the next one ``nx``
        (already in that sample), the one whose move explains the samples best over both windows, from the previous
        sample ``pv`` to ``t0`` and from ``t0`` to ``nx`` (residuals in steps of :data:`RESIDUAL_STEP`), then leaves
        every purchase in the second window affordable (the game never lets cash go below 0), then moves the fewest
        decisions, then lies nearest the fitted phase. A window as long as a payout period keeps the fitted phase."""
        fitted = self._fitted_pays(slot)
        info: dict[str, Any] = {"fix": None}
        if nx is None or self.cm is None or not (self.cm.get("payouts") or {}):
            return fitted, [], info
        t1, c1 = int(nx[0]), float(nx[1])
        period = int(round(float(getattr(self.gd.rules, "give_cash_timer", 0.0) or 0.0) * 60))
        if period <= 0 or t1 - int(t0) >= period or (pv is not None and int(t0) - int(pv[0]) >= period):
            info["fix"] = "window not shorter than a payout period: fitted phase"
            return fitted, [], info
        s_fit = int(((self.cm.get("shifts") or [0, 0]) + [0, 0])[int(slot)])
        base = [q - s_fit for q in fitted]
        J = int(self.JITTER_TICKS)
        own = self._own(slot)
        early = [i for i in own if int(t0) < int(self.acts[i]["tick"]) <= int(t0) + J]
        late = [i for i in own if t1 < int(self.acts[i]["tick"]) <= t1 + J]
        half = period // 2
        start = int(pv[0]) if pv is not None else int(t0)
        chokes = (True, False) if any(a0 < t1 and b0 > start for a0, b0, _m, _b in self.cash_mults.get(int(slot), ())) \
            else (True,)
        best: tuple | None = None
        for ch in chokes:
            for s in range(s_fit - half, s_fit - half + period):
                pays = [q + s for q in base if q + s >= 0]
                for a in range(len(early) + 1):
                    r0 = 0.0
                    if pv is not None and pv[1] is not None and pv[2] is not None:
                        m0 = self.move(slot, int(pv[0]), float(pv[1]), float(pv[2]), int(t0), pays, (), early[:a],
                                       choke=ch)
                        r0 = abs(float(m0["cash"]) - float(c0)) if m0["cash"] is not None else 0.0
                    for b in range(len(late) + 1):
                        mv = self.move(slot, t0, c0, i0, t1, pays, early[:a], late[:b], choke=ch)
                        if mv["cash"] is None:  # an unpriced decision before the next sample: the earlier window
                            mv = self.move(slot, t0, c0, i0, int(t if t is not None else t0), pays, early[:a], (),
                                           choke=ch)  # alone decides
                            if mv["cash"] is None:
                                info["fix"] = f"unpriced {mv['unpriced']}: fitted phase"
                                return fitted, [], info
                            info["check_unpriced"] = True
                            r = 0.0
                        else:
                            r = abs(float(mv["cash"]) - c1)
                        bad = mv["low"] is not None and float(mv["low"]) < -0.5
                        key = (int((r0 + r) // self.RESIDUAL_STEP), bad, a + b, 0 if ch else 1, abs(s - s_fit))
                        if best is None or key < best[0]:
                            best = (key, pays, early[:a], late[:b], s, round(r, 2), round(r0, 2), ch)
        assert best is not None
        key, pays, skip, extra, s, r, r0, ch = best
        info["choke"] = ch
        bits = [] if ch else ["the opponent's Eco Choke / Eco Nerf did not reach these payouts (relay lag)"]
        if s != s_fit:
            bits.append(f"payout phase {s_fit} -> {s}")
        if skip:
            bits.append(f"{len(skip)} decision(s) already in the sample at {t0}")
        if extra:
            bits.append(f"{len(extra)} decision(s) already in the sample at {t1}")
        info.update(fix="; ".join(bits) or None, residual=r, residual_before=r0, unaffordable=bool(key[1]),
                    extra=list(extra), shift=s)
        return pays, skip, info

    def _sample(self, slot: int, t: int, after: bool = False) -> list[Any] | None:
        """The last GT sample at or before trace tick ``t`` (``after``: the first one after it), within the cut."""
        best = None
        for r in self.series.get(str(slot)) or ():
            if r[1] is None or r[2] is None:
                continue
            if after:
                if int(r[0]) > int(t):
                    return r
                continue
            if int(r[0]) <= int(t):
                best = r
            else:
                break
        return best

    def board(self, slot: int, t: int) -> dict[int, list[Any]]:
        """``{ordinal: [type, p1, p2, x, y, spent | None]}`` standing at the end of trace tick ``t``."""
        deltas = (self.cm or {}).get("deltas") or []
        board: dict[int, list[Any]] = {}
        order = sorted((i for i, e in enumerate(self.acts) if int(e["p"]) == int(slot)),
                       key=lambda i: int(self.acts[i]["tick"]))
        for i in order:
            a = self.acts[i]
            if int(a["tick"]) > int(t):
                break
            k = a.get("tower")
            if k is None:
                continue
            k = int(k)
            dc = deltas[i][0] if i < len(deltas) else None
            typ = a.get("type")
            if typ == "PlaceTower":
                board[k] = [str(a.get("tower_type")), 0, 0, a.get("x"), a.get("y"), None if dc is None else -float(dc)]
            elif typ == "UpgradeTower" and k in board and a.get("path") in (0, 1):
                board[k][1 + int(a["path"])] += 1
                board[k][5] = None if dc is None or board[k][5] is None else board[k][5] - float(dc)
            elif typ == "SellTower":
                board.pop(k, None)
        return board

    def collect_share(self, slot: int, j: int, default: float, min_bananas: float = 10.0) -> tuple[float, str]:
        """The seat's pickup share over rounds 1 .. j whose eco towers did not change inside the round, when those
        rounds' bananas are at least ``min_bananas``; else ``default``."""
        from bloonsim.league.row import ECO_TOWERS

        rows = (self.rec.get("bananas") or {}).get(str(slot)) or {}
        changed = {self._round_of(slot, e["tick"]) for e in self.acts
                   if int(e["p"]) == int(slot) and e.get("type") in ("PlaceTower", "UpgradeTower", "SellTower")
                   and str(e.get("tower_type")) in ECO_TOWERS}
        c = n = 0.0
        used = []
        for r in range(1, int(j) + 1):
            row = rows.get(str(r))
            if not row or not row[1] or float(row[1]) <= 0 or r in changed:
                continue
            c += float(row[0])
            n += float(row[1])
            used.append(r)
        if n <= 0 or n < float(min_bananas):
            return float(default), "FARM_COLLECT" + (f" (record: {c:.0f} of {n:.0f}, too few)" if n > 0 else "")
        return min(1.0, c / n), f"record rounds {','.join(map(str, used))}: {c:.0f} of {n:.0f}"

    def row(self, slot: int, j: int, default_collect: float, min_bananas: float = 10.0) -> dict[str, Any]:
        """P at the record's start of round j+1 (module docstring); ``missing``: the quantities the record lacks."""
        from bloonsim.economy.ledger import farm_rate
        from bloonsim.f32 import f32
        from bloonsim.league.reference import board_value
        from bloonsim.league.row import ECO_TOWERS, FARM
        from bloonsim.league.takeover import sell_value_of
        from bloonsim.replay.record import _lives_at

        slot, j = int(slot), int(j)
        t = self.starts[slot].get(j + 1)
        out: dict[str, Any] = {"T": None, "tick": None, "lives": None, "cash": None, "income": None,
                               "sell_total": None, "farm_rate": None, "liquid": None, "missing": [], "notes": []}
        if t is None:
            out.update(missing=list(P_FIELDS), why=f"the record never started round {j + 1}")
            return out
        T = int(t) - self.off
        if T > self.cut:
            out.update(missing=list(P_FIELDS), why=f"round {j + 1} starts at {T}, after the record's end {self.cut}")
            return out
        out.update(T=T, tick=T, engine_tick=T, trace_tick=int(t))
        lives = [r for r in ((self.rec.get("lives") or {}).get(str(slot)) or []) if int(r[0]) - self.off <= self.cut]
        lv = _lives_at(lives, int(t))
        out["lives"] = None if lv is None else int(lv)
        # ---- cash and income
        sr = self._sample(slot, int(t))
        cm = self.cm or {}
        if self.cm is None or not self.replay:
            out["notes"].append("cash not moved: " + ("no cash model" if self.cm is None else "not a replay record"))
            if sr is not None:
                out.update(cash=float(sr[1]), income=float(sr[2]), sample_tick=int(sr[0]) - self.off,
                           sample_age=int(t) - int(sr[0]))
        else:
            if sr is not None:
                t0, c0, i0 = int(sr[0]), float(sr[1]), float(sr[2])
            else:
                t0, (c0, i0) = -1, cm.get("start") or (None, None)
            if c0 is None:
                out["notes"].append("no sample and no starting cash")
            else:
                nx = self._sample(slot, int(t), after=True)
                if nx is not None and int(nx[0]) - self.off > self.cut:
                    nx = None
                pv = self._sample(slot, t0 - 1) if t0 >= 0 else None
                pays, skip, fix = self.resolve(slot, t0, float(c0), float(i0), nx, pv, int(t))
                ch = bool(fix.get("choke", True))
                mv = self.move(slot, t0, float(c0), float(i0), int(t), pays, skip, choke=ch)
                out.update(cash=mv["cash"], income=mv["income"], sample_tick=t0 - self.off if t0 >= 0 else None,
                           sample_age=int(t) - t0 if t0 >= 0 else None, cash_sample=c0, income_sample=i0,
                           moved={k: mv.get(k) for k in ("decisions", "payouts", "choked", "round_pay", "pickups",
                                                         "bananas_cash", "unpriced_pickups", "unpriced", "low")
                                  if mv.get(k)}, cash_fix=fix.get("fix"))
                if mv["cash"] is not None:
                    out["cash_moved"] = round(float(mv["cash"]) - c0, 2)
                    if float(mv["cash"]) < -0.5:
                        out["notes"].append(f"cash below 0 at T ({mv['cash']}): a purchase no recorded cash pays for")
                if mv.get("unpriced"):
                    out["notes"].append(f"cash not moved over an unpriced {mv['unpriced']}")
                if fix.get("fix"):
                    out["notes"].append(f"cash move: {fix['fix']}")
                if mv.get("choked"):
                    out["notes"].append(f"{mv['choked']} payout(s) scaled by the opponent's Eco Choke / Eco Nerf")
                if nx is not None and mv["cash"] is not None:
                    ck = self.move(slot, t0, float(c0), float(i0), int(nx[0]), pays, skip, fix.get("extra") or (),
                                   choke=ch)
                    if ck["cash"] is not None:
                        out.update(cash_check=round(float(ck["cash"]) - float(nx[1]), 2),
                                   income_check=round(float(ck["income"]) - float(nx[2]), 2),
                                   check_tick=int(nx[0]) - self.off)
        # ---- the board
        bd = self.board(slot, int(t))
        r = self.gd.rules
        spm = float(getattr(r, "sell_price_modifier", 1.0) or 1.0)
        exact_sell = float(getattr(r, "round_sell_price_modifier", 0.0) or 0.0) == 0.0
        sell = 0.0
        est = 0
        for k, b in bd.items():
            if b[5] is not None and exact_sell:
                sell += float(int(math.trunc(f32(f32(float(b[5])) * f32(spm)))))
            else:
                sell += float(sell_value_of(self.gd, b[0], int(b[1]), int(b[2])))
                est += 1
        if est:
            out["notes"].append(f"{est} tower(s) sold at the tower-list value (unpriced spend)")
        bank = any(has_bank(self.gd, b[0], int(b[1]), int(b[2])) for b in bd.values())
        if bank:
            out["notes"].append("a bank stands: its balance is not derivable from the record (the shots of a "
                                "partial round and of a mid-round upgrade depend on the spread cooldown, not checked "
                                "on any record): sell_total from run P")
        if self.discounts:
            got = sorted({k for i, (_pair, k) in self.discounts.items() if int(self.acts[i]["p"]) == slot
                          and int(self.acts[i]["tick"]) <= int(t)})
            if got:
                out["notes"].append(f"aura discount (village ordinal(s) {got}) priced into the spend and the cash move")
        towers = [[b[0], int(b[1]), int(b[2]), None if b[3] is None else round(float(b[3]), 1),
                   None if b[4] is None else round(float(b[4]), 1)] for _k, b in sorted(bd.items())]
        eco = [(b[0], int(b[1]), int(b[2])) for b in towers if b[0] in ECO_TOWERS]
        try:
            fr = round(float(farm_rate(self.gd, eco)), 2)
        except Exception:  # noqa: BLE001
            fr = None
        farms = [b for b in towers if b[0] == FARM]
        share, how = self.collect_share(slot, j, default_collect, min_bananas)
        out.update(towers=towers, farms=len(farms), farm_tiers=sum(int(b[1]) + int(b[2]) for b in farms),
                   def_value=round(float(board_value(self.gd, towers)), 1), farm_rate=fr,
                   sell_total=None if bank else round(sell, 2), sell_record=round(sell, 2),
                   collect=round(share, 4), collect_src=how)
        if out["cash"] is not None and out["sell_total"] is not None:
            out["liquid"] = round(float(out["cash"]) + sell, 2)
        out["missing"] = [f for f in P_FIELDS if out.get(f) is None]
        return out


def has_bank(gd: Any, typ: str, p1: int, p2: int) -> bool:
    """Tower ``[typ, p1, p2]`` holds a bank (a weapon with ``MaxMoney``: the Banana Farm's Monkey Bank tiers,
    ``collectables._bank_params``)."""
    try:
        rt = gd.resolved(typ, (0,) * int(p1) + (1,) * int(p2))
    except Exception:  # noqa: BLE001
        return False
    return any(w is not None and "MaxMoney" in w.params for w in rt.weapons)


def _cost_auras(gd: Any, typ: str, p1: int, p2: int) -> list[tuple[tuple[float, float], float]]:
    """((a, b), range) of every aura task (``TowerModifier`` with a ``Cost`` pair) of tower ``[typ, p1, p2]``."""
    try:
        rt = gd.resolved(typ, (0,) * int(p1) + (1,) * int(p2))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for w in rt.weapons:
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
    source's own range modifiers (``Mod.TargetRange``, ``UseRangeModifier``: none in a plain village's stack), the
    aura's ``TargetingFilter`` (none in the game's village), ``ApplyToUserTower``."""
    boards: list[dict[int, list[Any]]] = [{}, {}]
    out: dict[int, tuple[tuple[float, float], int]] = {}
    order = sorted(range(len(acts)), key=lambda i: int(acts[i]["tick"]))
    for i in order:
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


def discounted_deltas(acts: Sequence[Mapping[str, Any]], gd: Any,
                      discounts: Mapping[int, tuple[tuple[float, float], int]]) -> list[tuple[float | None, float]]:
    """``replay.record.cash_deltas`` with the aura discounts: ``replay.record.cash_model``'s price (game prices, the
    round term, the opponent's Price Gouge x1.5) times the aura's ``a`` (its ``b`` added before the multiple of 5),
    sells of the discounted spend."""
    from bloonsim.f32 import f32
    from bloonsim.replay import record as RR

    rules, towers = gd.rules, gd.towers
    gname, gmult, gticks = RR.PRICE_GOUGE
    gouged = {p: sorted(int(e["tick"]) for e in acts if e["type"] == "ActivatePower" and int(e["p"]) == 1 - p
                        and e.get("power") == gname) for p in (0, 1)}
    index = {id(e): i for i, e in enumerate(acts)}

    def price(e: Mapping[str, Any]) -> float | None:
        t, g = int(e["tick"]), gouged[int(e["p"])]
        j = bisect.bisect_right(g, t) - 1
        mult = gmult if j >= 0 and t < g[j] + gticks else 1.0
        d = discounts.get(index[id(e)])
        if d is not None:
            mult *= float(d[0][0])
        if e["type"] == "PlaceTower":
            return RR.buy_price(rules, towers, "place", e.get("tower_type"), rnd=int(e.get("r") or 0), cost_mult=mult)
        if e.get("tier") is None:
            return None
        return RR.buy_price(rules, towers, "upgrade", e.get("tower_type"), int(e["path"]), int(e["tier"]),
                            int(e.get("r") or 0), cost_mult=mult)

    def sell(spent: float) -> float | None:
        if float(getattr(rules, "round_sell_price_modifier", 0.0) or 0.0) != 0.0:
            return None
        return float(int(math.trunc(f32(f32(float(spent)) * f32(float(rules.sell_price_modifier))))))

    eco_mul = float(rules.bloon_spawn_income_mul) * float(rules.bonus_income_mul)
    out = RR.cash_deltas(list(acts), price, sell, eco_mul)
    # the sale of a bank tier also pays the bank's balance (``match`` sell, CashSource.BANK), which no record holds:
    # that sale is unpriced (the span's cash from the reference run, marked)
    tiers: list[dict[int, list[Any]]] = [{}, {}]
    for i, e in enumerate(acts):
        p, k = int(e["p"]), e.get("tower")
        if p not in (0, 1) or k is None:
            continue
        k = int(k)
        if e["type"] == "PlaceTower":
            tiers[p][k] = [str(e.get("tower_type")), 0, 0]
        elif e["type"] == "UpgradeTower" and k in tiers[p] and e.get("path") in (0, 1):
            tiers[p][k][1 + int(e["path"])] += 1
        elif e["type"] == "SellTower":
            t = tiers[p].pop(k, None)
            if t is not None and has_bank(gd, t[0], t[1], t[2]) and i < len(out):
                out[i] = (None, out[i][1])
    return out


def round_start_weapons(gd: Any, typ: str, p1: int, p2: int) -> list[tuple[Any, Any]]:
    """(weapon spec, task) of every MoneyChange / IncomeChange task under a weapon of tower ``[typ, p1, p2]`` that
    fires once per round start: ``AllowFiringOnlyOnRoundStart`` with a ``TotalAmmo`` (refilled at the round-start
    event only, ``engine.weapons._round_start_reload``: the Cobra's Wired Funds) or ``FiresOnRoundEnd`` (fired at the
    round start, ``engine.weapons._fire_on_round_start``: a bank's income weapon)."""
    try:
        rt = gd.resolved(typ, (0,) * int(p1) + (1,) * int(p2))
    except Exception:  # noqa: BLE001 - unknown tower / combo: nothing
        return []
    out = []
    for w in rt.weapons:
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


def round_start_pay(gd: Any, typ: str, p1: int, p2: int, rnd: int, income: float) -> tuple[float, float]:
    """(cash, income change) tower ``[typ, p1, p2]`` gives its owner at the start of round ``rnd``: each
    :func:`round_start_weapons` task as ``powers_economy.money_change`` / ``eco_income_change`` compute it, the
    tower-RNG draw on ``MoneyRange`` taken at its mean (``MoneyRange`` is one value in the game files met so far)."""
    from bloonsim.f32 import f32

    cash = inc = 0.0
    rf = f32(float(rnd)) if int(rnd) > 0 else 1.0
    for _w, t in round_start_weapons(gd, typ, p1, p2):
        tp = t.params
        mr = tp.get("MoneyRange") or [0, 0]
        if t.type == "Collectable":  # collectables._values_at_fire, AutoCollect: paid at once (_collect_amount)
            lo, hi = f32(float(mr[0])), f32(float(mr[-1]))
            ip = tp.get("MoneyRangeIncreasePerRound")
            if ip is not None:
                lo = f32(f32(f32(float(int(rnd))) * f32(float(ip[0]))) + lo)
                hi = f32(f32(f32(float(int(rnd))) * f32(float(ip[-1]))) + hi)
            mul = f32(float(getattr(gd.rules, "collectable_income_mul", 1.0)))
            val = float(math.trunc(f32(f32(0.5 * (float(lo) + float(hi))) * mul)))
            cash += float(math.trunc(f32(val * float(tp.get("MoneyMultiplier", 1.0)))))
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


def merge(pr: Mapping[str, Any] | None, ps: Mapping[str, Any] | None, sim_T: Any) -> tuple[dict[str, Any], list[str]]:
    """P from the record row ``pr``, each quantity it lacks (:data:`P_FIELDS`) from run P's snapshot ``ps`` (``T``:
    ``sim_T``). Returns (P, the simulated quantities)."""
    P: dict[str, Any] = dict(pr or {})
    sim = []
    for f in P_FIELDS:
        if P.get(f) is None:
            v = sim_T if f == "T" else (ps or {}).get(f)
            if v is not None:
                P[f] = v
                sim.append(f)
    if P.get("cash") is not None and P.get("sell_total") is not None:
        P["liquid"] = round(float(P["cash"]) + float(P["sell_total"]), 2)
    if "towers" not in P and ps:
        for f in ("towers", "farms", "farm_tiers", "def_value"):
            if ps.get(f) is not None:
                P[f] = ps[f]
    return P, sim


# ------------------------------------------------------------------------------------------------------------------
# the comparison command
# ------------------------------------------------------------------------------------------------------------------
def _q(xs: Sequence[float]) -> str:
    xs = sorted(float(x) for x in xs if x is not None)
    if not xs:
        return "-"
    def at(p: float) -> float:
        return xs[min(len(xs) - 1, max(0, int(round(p * (len(xs) - 1)))))]
    return (f"n {len(xs)}: min {xs[0]:.0f}, p25 {at(0.25):.0f}, median {statistics.median(xs):.0f}, p75 "
            f"{at(0.75):.0f}, max {xs[-1]:.0f}; |d| mean {sum(abs(x) for x in xs) / len(xs):.1f}; zero "
            f"{sum(1 for x in xs if abs(x) < 0.5)}")


DIFF_KEYS = ("lives", "cash", "income", "liquid", "sell_total", "farm_rate", "fw_near", "W_near", "W_end", "T")


def diff_lines(rows: Sequence[Mapping[str, Any]], title: str) -> list[str]:
    """Distribution of (record - run P) per quantity, then one line per seat. ``rows``: ``{fid, diff, rec, sim,
    simulated}``."""
    lines = [f"## {title}", "", "| quantity | record - run P |", "|---|---|"]
    for key in DIFF_KEYS:
        lines.append(f"| {key} | {_q([(r.get('diff') or {}).get(key) for r in rows])} |")
    lines += ["", "| seat | lives rec / sim | cash rec / sim | liquid rec / sim | W near rec / sim | d W near | T rec / "
              "sim | sample age | cash check | collect | simulated / why |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        a, b, d = r.get("rec") or {}, r.get("sim") or {}, r.get("diff") or {}
        lines.append(f"| {r.get('fid')} | {a.get('lives')} / {b.get('lives')} | {_f(a.get('cash'))} / "
                     f"{_f(b.get('cash'))} | {_f(a.get('liquid'))} / {_f(b.get('liquid'))} | {_f(a.get('W_near'))} / "
                     f"{_f(b.get('W_near'))} | {_f(d.get('W_near'))} | {a.get('T')} / {b.get('T')} | "
                     f"{a.get('sample_age')} | {_f(a.get('cash_check'))} | {a.get('collect')} | "
                     f"{','.join(r.get('simulated') or []) or '-'}{(' ' + str(r['why'])) if r.get('why') else ''} |")
    lines.append("")
    return lines


def _f(x: Any) -> str:
    return "-" if x is None else f"{float(x):.0f}"


def main_psource(argv: Sequence[str] | None = None) -> int:
    """``ladder.py psource``: P from the record against P from run P at T(k+2), nothing written (stdout only)."""
    import dataclasses

    from ladder_lib.params import LadderParams
    from ladder_lib.table import (Context, _vid, judge_whole, load_games, load_refs, room_of_game, seat_whole_rows)

    ap = argparse.ArgumentParser(prog="tools/ladder.py psource", description="P from the record against run P.")
    ap.add_argument("--version", default=None)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    ap.add_argument("--pool", action="store_true", help="the pool's seats (no games): record against run P only")
    ap.add_argument("--detail", default=None, help="<match>/<P slot>: print the record row and the cash move's events")
    ap.add_argument("--whole", action="store_true", help="print the table's whole-verdict section (P_SOURCE record)")
    ap.add_argument("--audit", action="store_true", help="the pool seats' record rows at T(2) .. T(round + 1): "
                                                         "residuals of the cash move, banks, villages, notes")
    ap.add_argument("--brief", action="store_true", help="--audit: list only rows with a bank, a village or a "
                                                         "missing quantity besides the residuals")
    ap.add_argument("--find", default=None, choices=("bank", "ended", "modified"),
                    help="list records of the records dataset for a fallback path")
    ap.add_argument("--seats", nargs="*", default=None, help="--pool: these P seats <match>/<P slot> (any record)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    params = LadderParams()
    k = int(a.k)
    if a.detail:
        print("\n".join(detail_lines(str(a.detail), k, params)))
        return 0
    if a.audit:
        print("\n".join(audit_lines(k, params, a.brief)))
        return 0
    if a.find:
        print("\n".join(find_lines(a.find)))
        return 0
    if a.pool:
        rows = pool_rows(k, params, a.seats)
        print("\n".join(diff_lines(rows, f"P at T({k + 2}): record - run P over the pool's seats (rooms "
                                         f"{', '.join(params.ROOMS) or 'all'})")))
        return 0
    if not a.version:
        ap.error("--version is required without --pool")
    vid = _vid(a.version)
    games = [g for g in load_games(vid, a.loadout, k) if params.room_ok(room_of_game(g))]
    refs = load_refs(games)
    ctx = Context(refs)
    out = []
    for mode in ("record", "sim"):
        p = dataclasses.replace(params, P_SOURCE=mode)
        ws = [judge_whole(g, refs.get(str(g.get("seat") or "").split("/")[0]), ctx, p, k) for g in games]
        c = [w for w in ws if w.get("counted")]
        out.append(f"- P_SOURCE {mode}: seats {len(ws)}, counted {len(c)}, pass {sum(1 for w in c if not w['fail'])}, "
                   f"fail {sum(1 for w in c if w['fail'])} (V1 {sum(1 for w in c if 'V1' in w['failed'])}, V2 "
                   f"{sum(1 for w in c if 'V2' in w['failed'])}); classes "
                   + ", ".join(f"{x} {sum(1 for w in c if w.get('cls') == x)}" for x in ("both", "lives", "economy",
                                                                                         "none")))
        if mode == "record":
            rec_ws = ws
        else:
            flips = [g["fid"] for g, w0, w1 in zip(games, rec_ws, ws)
                     if w0.get("counted") and w1.get("counted") and bool(w0["fail"]) != bool(w1["fail"])]
            out.append(f"- verdict differs (both counted): {len(flips)} {', '.join(flips)}")
    print(f"# P source: {vid} round {k} ({a.loadout} loadout), whole verdict at T({k + 2})\n")
    print("\n".join(out) + "\n")
    if a.whole:
        from ladder_lib.table import whole_lines

        vs = [{"fid": g.get("fid"), "map": g.get("map"), "whole": w} for g, w in zip(games, rec_ws)]
        print("\n".join(whole_lines(vs, k, params)))
    else:
        print("\n".join(diff_lines(seat_whole_rows(games, rec_ws), f"P at T({k + 2}): record - run P per seat")))
    return 0


def detail_lines(seat: str, k: int, params: Any) -> list[str]:
    """P's record row of ``<match>/<slot>`` at T(k+2) and every sample, decision, payout and pickup of the slot from
    the sample before T(k+2) to the next sample after it."""
    import json

    from bloonsim.data.gamedata import load_game_data

    mid, q = seat.split("/")[0], int(seat.split("/")[1])
    rec, why = load_record(mid)
    if rec is None:
        return [f"{seat}: {why}"]
    gd = load_game_data(None, str(rec.get("mode") or "Arena"), str(rec.get("ruleset") or "Default"))
    rp = RecordP(rec, gd)
    j = int(k) + 1
    row = rp.row(q, j, float(params.FARM_COLLECT), float(params.P_COLLECT_MIN_BANANAS))
    lines = [f"# {seat} at T({j + 1})", "", "row: " + json.dumps({x: v for x, v in row.items() if x != "towers"},
                                                                 default=str), f"towers: {row.get('towers')}",
             f"payout shifts {(rp.cm or {}).get('shifts')}", ""]
    t = row.get("trace_tick")
    if t is None:
        return lines
    s0 = rp._sample(q, int(t)) or [int(t) - 1]
    s1 = rp._sample(q, int(t), after=True) or [int(t) + 1]
    lo, hi = int(s0[0]) - 600, int(s1[0]) + 240
    deltas = (rp.cm or {}).get("deltas") or []
    ev = [(int(r[0]), f"sample cash {r[1]} income {r[2]} lives {r[3]}") for r in rp.series.get(str(q)) or ()
          if lo <= int(r[0]) <= hi]
    ev += [(int(e["tick"]), f"{e['type']} {e.get('tower_type') or e.get('bloonset') or e.get('power') or ''} "
                            f"delta {deltas[i] if i < len(deltas) else None} cash_before {e.get('cash_before')}")
           for i, e in enumerate(rp.acts) if int(e["p"]) == q and lo <= int(e["tick"]) <= hi]
    ev += [(int(p), "payout") for p in ((rp.cm or {}).get("payouts") or {}).get(q, ()) if lo <= int(p) <= hi]
    ev += [(int(r[0]), f"pickup {len(r[1] or ())} {r[2]}") for r in (rec.get("collects") or {}).get(str(q)) or ()
           if lo <= int(r[0]) <= hi]
    ev.append((int(t), "<- T"))
    ev += [(int(a0), f"opponent cash multiplier x{m} until {b0}") for a0, b0, m, _bl in rp.cash_mults.get(q, ())
           if lo <= int(b0) and int(a0) <= hi]
    lines += [f"{tt}: {txt}" for tt, txt in sorted(ev, key=lambda x: x[0])]
    lines += ["", f"bananas {((rec.get('bananas') or {}).get(str(q)))}", ""]
    for b in row.get("towers") or []:
        try:
            rt = gd.resolved(b[0], (0,) * int(b[1]) + (1,) * int(b[2]))
            for w in rt.weapons:
                if w is not None:
                    keys = {x: w.params.get(x) for x in ("AllowFiringOnlyOnRoundStart", "TotalAmmo", "FiresOnRoundEnd",
                                                         "CooldownTime", "MaxShots", "SpreadCooldownOverRound",
                                                         "ReloadOnRoundStart") if x in w.params}
                    lines.append(f"weapon of {b[0]} {b[1]}/{b[2]}: {keys} tasks "
                                 f"{[(t.type, {x: v for x, v in t.params.items() if x not in ('Tasks', 'Movement')}) if t.type in ('Collectable', 'MoneyChange', 'IncomeChange') else t.type for t in w.walk()]}")
        except Exception as e:  # noqa: BLE001 - a debug listing
            lines.append(f"weapons of {b[0]}: {type(e).__name__}: {e}")
        for w, tk in round_start_weapons(gd, b[0], int(b[1]), int(b[2])):
            lines.append(f"round-start weapon of {b[0]} {b[1]}/{b[2]}: weapon {dict(w.params)} task {tk.type} "
                         f"{dict(tk.params)}; pays at round {j + 1}: "
                         f"{round_start_pay(gd, b[0], int(b[1]), int(b[2]), j + 1, float(row.get('income') or 0))}")
    return lines


def find_lines(what: str, limit: int = 12) -> list[str]:
    """Records of ``PRO_RECORDS_DATASET`` for the fallback paths: ``bank`` (a seat that placed a MonkeyBank: match,
    slot, tick, round), ``ended`` (a record that ended by surrender or disconnect: its end tick and last round),
    ``modified`` (a ``modified_client`` record)."""
    from bloonsim.league import paths
    from bloonsim.league.validity import record_end_tick
    from bloonsim.players.pro import load_records
    from bloonsim.trace import dataset_tables as DT

    from bloonsim.data.gamedata import load_game_data

    gd0 = load_game_data(None, "Arena", "Default")
    d = paths.records_dir()
    if d is None:
        return ["no records dataset"]
    out = [f"## {what} records in {d.name}", ""]
    for mid, rec in sorted(load_records(str(d)).items()):
        if len(out) >= limit + 2:
            break
        res = rec.get("result") or {}
        if what == "bank":
            hit = next((a for a in rec.get("actions") or () if a.get("type") == "UpgradeTower"
                        and a.get("tiers") and has_bank(gd0, str(a.get("tower_type")), int(a["tiers"][0]),
                                                        int(a["tiers"][1]))), None)
            if hit is not None:
                out.append(f"- {mid}/{hit['p']}: {hit.get('tower_type')} {hit['tiers']} (a bank) at {hit['tick']} "
                           f"(round {hit.get('r')}); room {(rec.get('room') or {}).get('name')}")
        elif what == "ended":
            if record_end_tick(rec) is not None:
                out.append(f"- {mid}: ended {res.get('ended')} at {record_end_tick(rec)}, final round "
                           f"{res.get('final_round')}; room {(rec.get('room') or {}).get('name')}")
        elif what == "modified" and DT.modified_client(rec):
            out.append(f"- {mid}: modified client seats {DT.modified_client(rec)}")
    return out


def audit_lines(k_max: int, params: Any, brief: bool = False) -> list[str]:
    """Every pool seat's P (the record's other slot; rooms ``params.ROOMS``) at the record's start of rounds 2 ..
    k_max + 1: how many cash moves end with a non-zero residual at the next sample (``cash_check``), each such
    window, and the rows holding a bank, a village or a note."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.league import pool as PL

    seats = [s for s in PL.load_pool()["seats"] if params.room_ok(s.get("room"))]
    cache: dict[str, Any] = {}
    n = checked = zero = noted = 0
    bad: list[str] = []
    flagged: list[str] = []
    for s in seats:
        mid, q = str(s["match_id"]), 1 - int(s["slot"])
        if mid not in cache:
            rec, why = load_record(mid)
            cache[mid] = why if rec is None else RecordP(rec, load_game_data(
                None, str(rec.get("mode") or "Arena"), str(rec.get("ruleset") or "Default")))
        rp = cache[mid]
        if not isinstance(rp, RecordP):
            flagged.append(f"| {mid}/{q} | - | record not used: {rp} |")
            continue
        for j in range(1, int(k_max) + 1):
            row = rp.row(q, j, float(params.FARM_COLLECT), float(params.P_COLLECT_MIN_BANANAS))
            n += 1
            types = {b[0] for b in row.get("towers") or []}
            if row.get("cash_check") is not None:
                checked += 1
                if abs(float(row["cash_check"])) < 0.5:
                    zero += 1
                else:
                    bad.append(f"| {mid}/{q} | T({j + 1}) {row.get('T')} | residual {row['cash_check']:+.0f} at "
                               f"{row.get('check_tick')} (sample age {row.get('sample_age')}; moved "
                               f"{row.get('moved')}; fix {row.get('cash_fix')}) | {', '.join(sorted(types))} |")
            extra = (["bank"] if any(has_bank(rp.gd, b[0], int(b[1]), int(b[2])) for b in row.get("towers") or [])
                     else []) + (["MonkeyVillage"] if "MonkeyVillage" in types else [])
            if row.get("notes"):
                noted += 1
            if extra or row.get("missing") or (row.get("notes") and not brief):
                flagged.append(f"| {mid}/{q} | T({j + 1}) {row.get('T')} | {', '.join(extra) or '-'}; missing "
                               f"{row.get('missing') or '-'}; {'; '.join(row.get('notes') or []) or '-'}"
                               f"{(' ' + str(row['why'])) if row.get('why') else ''} |")
    return ([f"## P's record rows, pool seats (rooms {', '.join(params.ROOMS) or 'all'}), T(2) .. T({int(k_max) + 1})",
             "", f"- rows {n}; with a priced move to the next sample {checked}; residual 0 {zero}; non-zero "
                 f"{len(bad)}; rows with a note {noted}" + (" (listed only with a bank, a village or a missing "
                                                            "quantity)" if brief else ""), "",
             "### Non-zero residuals at the next sample", "", "| seat | at | residual | towers |", "|---|---|---|---|"]
            + bad + ["", "### Rows with a bank, a village, a note or a missing quantity", "", "| seat | at | what |",
                     "|---|---|---|"] + flagged + [""])


def pool_rows(k: int, params: Any, seats_arg: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """For every pool seat of the rooms ``params.ROOMS`` (P = the other slot, the bot's chair), or for the P seats
    ``seats_arg`` (``<match>/<P slot>``, any record): P at T(k+2) as the whole verdict takes it under P_SOURCE
    "record" (``Context.p_record`` + :func:`merge`: each quantity the record lacks from the stored reference run,
    ``ladder/_ref``) against run P's snapshot."""
    from bloonsim.league import pool as PL

    from ladder_lib.ref import load_ref
    from ladder_lib.table import Context, p_wealth

    if seats_arg:
        seats = []
        for x in seats_arg:
            mid, q = str(x).split("/")[0], int(str(x).split("/")[1])
            rec, _why = load_record(mid)
            if rec is None:  # a record never used: its mode / ruleset from the raw dataset line
                from bloonsim.league import paths
                from bloonsim.players.pro import load_records

                rec = load_records(str(paths.records_dataset(_pool_dataset(), mid))).get(mid) or {}
            seats.append({"match_id": mid, "slot": 1 - q, "seat": f"{mid}/{1 - q}", "mode": rec.get("mode"),
                          "ruleset": rec.get("ruleset")})
    else:
        seats = [s for s in PL.load_pool()["seats"] if params.room_ok(s.get("room"))]
    refs = {}
    for s in seats:
        mid = str(s["match_id"])
        if mid not in refs:
            refs[mid] = load_ref(mid)
    ctx = Context({m: r for m, r in refs.items() if r})
    j = int(k) + 1
    out = []
    for s in seats:
        mid, q = str(s["match_id"]), 1 - int(s["slot"])
        gd = ctx.gd(str(s.get("mode") or "Arena"), str(s.get("ruleset") or "Default"))
        ref = refs.get(mid) or {}
        sim = ref.get("sim") or {}
        ps = ((sim.get("snaps") or {}).get(str(j)) or {}).get(str(q))
        sim_T = (sim.get("round_ticks") or {}).get(str(j + 1))
        pr = ctx.p_record(mid, q, j, gd, params)
        row: dict[str, Any] = {"fid": f"{mid}/{q} (seat {s['seat']})", "why": "; ".join(
            x for x in (pr.get("why"), None if ps else (ref.get("sim_reason") or ("no reference file" if not ref
                                                                                  else "no run P snapshot")))
            if x) or None}
        if pr.get("excluded"):
            rec, simulated = {}, []
        else:
            rec, simulated = merge(pr, ps, sim_T)
        if rec.get("T") is not None:
            rec.update(p_wealth(rec, int(rec["T"]), float(params.FARM_COLLECT), j, ctx, gd, params))
        sm = None
        if ps is not None and sim_T is not None:
            sm = {**ps, "T": int(sim_T)}
            sm.update(p_wealth(sm, int(sim_T), float(params.FARM_COLLECT), j, ctx, gd, params))
        row.update(rec=rec, sim=sm, simulated=simulated or list(pr.get("missing") or []),
                   diff=None if sm is None else {x: (None if rec.get(x) is None or sm.get(x) is None else
                                                     round(float(rec[x]) - float(sm[x]), 2)) for x in DIFF_KEYS})
        out.append(row)
    return out


__all__ = ["P_FIELDS", "RecordP", "diff_lines", "load_record", "main_psource", "merge", "pool_rows"]
