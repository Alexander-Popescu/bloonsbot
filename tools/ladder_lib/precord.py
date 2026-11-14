"""P from the record (``LadderParams.P_SOURCE`` "record"): the pro in the seat at the record's start of round j+1.

    tools/ladder.py psource --version V --round K [--loadout own]   # stored games, both P sources, nothing written
    tools/ladder.py psource --pool --round K [--seats M/s ...]       # the pool's seats, record against run P only
    tools/ladder.py psource --round K --detail M/s                   # one seat's cash move, window by window
    tools/ladder.py psource --audit --round K [--brief]              # every pool seat-round 1..K: the move's residual
    tools/ladder.py psource --banks --round K                        # inferred withdrawals against the bank rule
    tools/ladder.py psource --find bank|ended|modified|aimed         # records that exercise a fallback path

Where each quantity comes from (replay records, ``bloonsim.replay.record``; ``T`` = the record's own start of round
j+1, engine ticks; nothing after ``validity.record_end_tick`` is read; a ``dataset_tables.modified_client`` record is
never read). The cash model is ``bloonsim.replay.ledger.Ledger`` (shared with the extractor's ``cash_before``):

* ``lives``: the event-9 change points (``rec["lives"]``): exact at ``T``.
* ``cash`` / ``income``: the last GT sample (``rec["series"]``, the sender's own ledger, about every 120 ticks) at or
  before ``T``, moved to ``T`` by
  - the seat's own recorded decisions in between (game prices with the round term, Price Gouge and the Monkey
    Village cost aura; sells of the priced spend; sends' cost with the camo / regrow cost modifiers and Budget
    Bloons / Camo Regrow Efficiency, and their eco; the economy powers priced from their weapon files: Eco Boost
    family, Copy Eco, Cash Injection, Eco Amplifier, Salted Wounds; Rubber to Gold leaves its window unpriced);
  - the payouts crossed (the phase fitted on the record's GT intervals, ``fit_payout_shift``), scaled by the
    opponent's Eco Choke / Eco Nerf while active (``CASH_MULT_POWERS``) and doubled by Eco Amplifier;
  - each banana picked up in between at its own value (the decoded id [ordinal, round, index]: the dropping tier's
    Collectable money for that round x CollectableIncomeMul, x the soil powers' CollectableMoney; a Bloon Trap's
    catch and a farm upgraded since its drop are pinned by the next sample), scaled by the cash multiplier;
  - the round-start tower payments crossed (Wired Funds, a bank's income), landing ``ROUND_PAY_LAG`` ticks after the
    round start; Salted Wounds' leak income; a bank withdrawal inferred from the samples (``Ledger.withdrawals``).
  ``cash_check``: the same move carried to the next sample after ``T`` minus that sample (what the move misses).
  A span the ledger cannot price leaves cash and income None (taken from the reference run, marked).
* ``towers``: the seat's recorded PlaceTower / UpgradeTower / SellTower up to ``T`` (placement ordinals);
  ``sell_total`` = ``trunc(f32(spent x SellPriceModifier))`` of each standing tower's priced spend (the engine's
  ``sell_value``, the village discount in the spend), plus each bank's balance: the bank rule (deposits over the
  round's spawn window / MaxShots, interest x InterestMultiplier at each round start, the MaxMoney cap) run over the
  recorded tiers, round starts and inferred withdrawals, an interval [lo, hi] for the deposit cadence's jitter and a
  weapon swapped in mid-round (``bank_balance``; the midpoint in ``sell_total``); ``farm_rate`` =
  ``economy.ledger.farm_rate`` of the eco towers' recorded tiers; ``def_value`` as the reference run.
* ``collect`` (a reported column, never in W: forward wealth uses ``FARM_COLLECT`` for B and P alike): the seat's
  banana pickup share over the rounds 1 .. j whose eco towers did not change inside the round (``rec["bananas"]``)
  when those are at least ``P_COLLECT_MIN_BANANAS`` bananas, else ``FARM_COLLECT``.
* The cash move's payout phase, stamp jitter (decisions and pickups), the choke's relay lag, Salted Wounds' leak
  report lag (``LEAK_LAGS``: no one lag fits the dataset, ``psource --leaks``) and a round's pay already in a sample
  on the round-start tick are settled per window (:meth:`RecordP.resolve`): the smallest residual (in
  ``RESIDUAL_STEP`` dollars) over the samples before and after ``T``, then affordability.
* Seats: the ladder's (``pool.ladder_seats``: the league seats and the P seats only, [pool-roles]); a P seat only's run
  P is untrusted (``ref.untrusted_slots``) and never fills a quantity.
"""

from __future__ import annotations

import argparse
import bisect
import math
import statistics
from typing import Any, Mapping, Sequence

#: the quantities of a P row that can come from the reference run when the record lacks them
P_FIELDS = ("lives", "cash", "income", "sell_total", "farm_rate", "T")

from bloonsim.replay.ledger import (CASH_MULT_POWERS, Ledger, has_bank, round_start_pay,  # noqa: E402,F401
                                    round_start_weapons, village_discounts)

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
        cut = self.cut + self.off
        series = {str(s): [r for r in ((rec.get("series") or {}).get(str(s)) or []) if int(r[0]) <= cut]
                  for s in (0, 1)}
        self.series = series
        #: the record-side cash rules (``bloonsim.replay.ledger``): nothing after the record's end is read
        view = {"actions": self.acts, "series": series, "rounds": rec.get("rounds") or [],
                "collects": {s: [r for r in v if int(r[0]) <= cut] for s, v in (rec.get("collects") or {}).items()},
                "lives": {s: [r for r in v if int(r[0]) <= cut] for s, v in (rec.get("lives") or {}).items()}}
        if rec.get("leak_reports") is not None:  # [leak-reports] extractor v15
            view["leak_reports"] = {s: [r for r in v if int(r[0]) <= cut]
                                    for s, v in (rec.get("leak_reports") or {}).items()}
        self.cm: dict[str, Any] | None
        try:
            self.L: Ledger | None = Ledger(view, gd)
            fit = self.L.fitted()
            self.cm = {"payouts": fit["payouts"], "shifts": fit["shifts"], "start": self.L.start,
                       "bounds": self.L.bounds}
        except Exception as e:  # noqa: BLE001 - no cash model: cash not moved
            self.L, self.cm = None, None
            self.cm_error = f"{type(e).__name__}: {e}"
        self.discounts = self.L.discounts if self.L is not None else {}
        self.cash_mults = self.L.cash_mults if self.L is not None else {0: [], 1: []}
        from ladder_lib.ref import record_starts

        self.starts = {s: record_starts(rec, s) for s in (0, 1)}
        self._round_of = lambda s, t: DS.round_of(self.starts[s], int(t))[0]

    # -------------------------------------------------------------------------------------------------------------
    def mult_at(self, slot: int, tick: int, source: str) -> float:
        return self.L.mult_at(slot, tick, source) if self.L is not None else 1.0

    def _own(self, slot: int) -> list[int]:
        """The slot's decision indices in tick order."""
        return self.L.own(slot) if self.L is not None else []

    def _fitted_pays(self, slot: int) -> list[int]:
        return sorted(int(q) for q in (((self.cm or {}).get("payouts") or {}).get(int(slot)) or ()))

    def move(self, slot: int, t0: int, cash: float, inc: float, t: int, pays: Sequence[int] | None = None,
             skip: Sequence[int] = (), extra: Sequence[int] = (), choke: bool = True,
             pick_skip: Sequence[tuple[int, int]] = (), pick_extra: Sequence[tuple[int, int]] = (),
             leak_shift: int = 0, round_in_sample: bool = False) -> dict[str, Any]:
        """``ledger.Ledger.move``: cash and income at the end of trace tick ``t`` from ``(cash, inc)`` at ``t0`` (less
        ``skip`` / ``pick_skip``, already in the sample at ``t0``; plus ``extra`` / ``pick_extra``, stamped after ``t``
        but already in it; Salted Wounds' leak credits ``leak_shift`` ticks off ``LEAK_REPORT_LAG_TICKS``;
        ``round_in_sample``: the sample at ``t0``, on a round-start tick, already holds that round's pay)."""
        assert self.L is not None
        return self.L.move(slot, t0, cash, inc, t, pays, skip, extra, choke, pick_skip=pick_skip,
                           pick_extra=pick_extra, leak_shift=leak_shift, round_in_sample=round_in_sample)

    #: [leak-lag] the leak report lags (ticks after the victim's recorded life change) a window may take: no one lag
    #: fits the dataset's Salted Wounds uses (``psource --leaks``: fitting lags 0 .. 200, per use), so the window's
    #: samples choose, like the payout phase
    LEAK_LAGS = tuple(range(0, 201, 5))
    #: [leak-reports] a record with the victim's leak reports (event 63, extractor v15): the credit lands at the
    #: report's stamp, give or take this (``psource --leaks`` on v15: fitting lags -30 .. +34 ticks around it)
    LEAK_REPORT_JITTER = tuple(range(-30, 36, 5))

    #: a decision stamped at most this many ticks after a GT sample may already be in it (a decision's tick is its
    #: message's arrival time, ``replay.record`` [cash])
    JITTER_TICKS = 10
    #: residuals (the move against the next sample) within one step of each other rank equal (cash is float: a send's
    #: eco makes cents; every priced term is exact since the ledger values each pickup, so one dollar)
    RESIDUAL_STEP = 1.0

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
        t1, c1, i1 = int(nx[0]), float(nx[1]), float(nx[2])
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
        # [leak-lag] Salted Wounds' leak credits near the windows: their report lag is searched with the phase
        leak_ds = [0]
        if self.L is not None and any(start - 250 <= int(q) <= t1 + 250
                                      for q, _v in self.L.leak_income.get(int(slot), ())):
            from bloonsim.replay.ledger import LEAK_REPORT_LAG_TICKS
            if self.L.__dict__.get("leak_lag") is not None:  # [leak-reports] a report's stamp jitter only
                leak_ds = sorted(set(self.LEAK_REPORT_JITTER) | {0})
            else:
                leak_ds = sorted({int(L) - int(LEAK_REPORT_LAG_TICKS) for L in self.LEAK_LAGS} | {0})
        best: tuple | None = None
        for ch in chokes:
            for s in range(s_fit - half, s_fit - half + period):
                pays = [q + s for q in base if q + s >= 0]
                for d in leak_ds:
                    for a in range(len(early) + 1):
                        r0 = 0.0
                        if pv is not None and pv[1] is not None and pv[2] is not None:
                            m0 = self.move(slot, int(pv[0]), float(pv[1]), float(pv[2]), int(t0), pays, (),
                                           early[:a], choke=ch, leak_shift=d)
                            r0 = (abs(float(m0["cash"]) - float(c0)) + abs(float(m0["income"]) - float(i0))
                                  if m0["cash"] is not None else 0.0)
                        for b in range(len(late) + 1):
                            mv = self.move(slot, t0, c0, i0, t1, pays, early[:a], late[:b], choke=ch, leak_shift=d)
                            if mv["cash"] is None:  # an unpriced decision before the next sample: the earlier window
                                mv = self.move(slot, t0, c0, i0, int(t if t is not None else t0), pays, early[:a],
                                               (), choke=ch, leak_shift=d)  # alone decides
                                if mv["cash"] is None:
                                    info["fix"] = f"unpriced {mv['unpriced']}: fitted phase"
                                    return fitted, [], info
                                info["check_unpriced"] = True
                                r = 0.0
                            else:
                                r = abs(float(mv["cash"]) - c1) + abs(float(mv["income"]) - i1)
                            bad = mv["low"] is not None and float(mv["low"]) < -0.5
                            key = (int((r0 + r) // self.RESIDUAL_STEP), bad, a + b, 0 if ch else 1, abs(s - s_fit),
                                   abs(d))
                            if best is None or key < best[0]:
                                best = (key, pays, early[:a], late[:b], s, round(r, 2), round(r0, 2), ch, d)
        assert best is not None
        key, pays, skip, extra, s, r, r0, ch, lsh = best
        # [round-in-sample] a sample stamped on a round-start tick may already hold the round's pay
        from bloonsim.replay.ledger import ROUND_PAY_LAG
        ris = False
        if r >= 0.5 and self.L is not None and any(int(rs) <= int(t0) < int(rs) + int(ROUND_PAY_LAG)
                                                   for rs in self.L.starts[int(slot)].values()):
            mv = self.move(slot, t0, c0, i0, t1, pays, skip, extra, choke=ch, leak_shift=lsh, round_in_sample=True)
            if mv["cash"] is not None:
                rr = abs(float(mv["cash"]) - c1) + abs(float(mv["income"]) - i1)
                if rr + 0.5 < r:
                    ris, r = True, round(rr, 2)
        # second pass at the chosen phase: pickups stamped within JITTER_TICKS after a sample that already holds them
        # (a multi-id pickup message can lag the GT: DUDOHXT/1 7547, one of its two ids in the sample at 7539)
        p_early = self.L.pickups_in(slot, int(t0), int(t0) + J) if self.L is not None else []
        p_late = self.L.pickups_in(slot, t1, t1 + J) if self.L is not None else []
        pk_skip: list[tuple[int, int]] = []
        pk_extra: list[tuple[int, int]] = []
        if (p_early or p_late) and r >= 0.5:
            pbest = None
            for a in range(len(p_early) + 1):
                for b in range(len(p_late) + 1):
                    if a == 0 and b == 0:
                        continue
                    mv = self.move(slot, t0, c0, i0, t1, pays, skip, extra, choke=ch, pick_skip=p_early[:a],
                                   pick_extra=p_late[:b], leak_shift=lsh, round_in_sample=ris)
                    if mv["cash"] is None:
                        continue
                    rr = abs(float(mv["cash"]) - c1) + abs(float(mv["income"]) - i1)
                    if rr + 0.5 < r and (pbest is None or (rr, a + b) < pbest[0]):
                        pbest = ((rr, a + b), p_early[:a], p_late[:b])
            if pbest is not None:
                r = round(pbest[0][0], 2)
                pk_skip, pk_extra = list(pbest[1]), list(pbest[2])
        info["choke"] = ch
        bits = [] if ch else ["the opponent's Eco Choke / Eco Nerf did not reach these payouts (relay lag)"]
        if s != s_fit:
            bits.append(f"payout phase {s_fit} -> {s}")
        if skip:
            bits.append(f"{len(skip)} decision(s) already in the sample at {t0}")
        if extra:
            bits.append(f"{len(extra)} decision(s) already in the sample at {t1}")
        if pk_skip:
            bits.append(f"{len(pk_skip)} pickup(s) already in the sample at {t0}")
        if pk_extra:
            bits.append(f"{len(pk_extra)} pickup(s) already in the sample at {t1}")
        if lsh:
            from bloonsim.replay.ledger import LEAK_REPORT_LAG_TICKS
            if self.L is not None and self.L.__dict__.get("leak_lag") is not None:
                bits.append(f"Salted Wounds leak credits {lsh:+d} ticks off the reports' stamps")
            else:
                bits.append(f"Salted Wounds leak credits at lag {int(LEAK_REPORT_LAG_TICKS) + lsh} ticks")
        if ris:
            bits.append(f"the round's pay already in the sample at {t0} (on the round-start tick)")
        info.update(fix="; ".join(bits) or None, residual=r, residual_before=r0, unaffordable=bool(key[1]),
                    extra=list(extra), shift=s, pick_skip=pk_skip, pick_extra=pk_extra, leak_shift=lsh,
                    round_in_sample=ris)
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
        return self.L.board(slot, t) if self.L is not None else {}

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
                psk = fix.get("pick_skip") or ()
                lsh = int(fix.get("leak_shift") or 0)
                ris = bool(fix.get("round_in_sample"))
                mv = self.move(slot, t0, float(c0), float(i0), int(t), pays, skip, choke=ch, pick_skip=psk,
                               leak_shift=lsh, round_in_sample=ris)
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
                                   choke=ch, pick_skip=psk, pick_extra=fix.get("pick_extra") or (), leak_shift=lsh,
                                   round_in_sample=ris)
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
        if bank and self.L is not None:
            lo, hi, per = self.L.bank_balance(slot, int(t))
            sell += 0.5 * (lo + hi)
            out["bank_balance"] = [round(lo, 2), round(hi, 2)]
            out["notes"].append(f"bank balance {lo:.0f} .. {hi:.0f} (the deposit cadence's bound; midpoint in "
                                f"sell_total) from the bank rule over the recorded tiers and round starts, "
                                f"{len(self.L.withdrawals(slot))} withdrawal(s) inferred")
            bank = False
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
    ap.add_argument("--find", default=None, choices=("bank", "ended", "modified", "aimed"),
                    help="list records of the records dataset for a fallback path")
    ap.add_argument("--seats", nargs="*", default=None, help="--pool: these P seats <match>/<P slot> (any record)")
    ap.add_argument("--banks", action="store_true", help="every pool P seat's banks: the inferred withdrawals "
                                                         "(jump against the bank rule's balance interval) and the "
                                                         "unmatched jumps, through round --round")
    ap.add_argument("--which", default="all", choices=("all", "league", "p-only"),
                    help="--audit / --banks: the ladder's seats (all), the league seats, or the P seats only "
                         "([pool-roles] pool p_seats)")
    ap.add_argument("--leaks", action="store_true", help="every Salted Wounds use of the records dataset: the leak "
                                                         "report lags the samples allow")
    a = ap.parse_args(list(argv) if argv is not None else None)
    params = LadderParams()
    k = int(a.k)
    if a.leaks:
        print("\n".join(leak_lines()))
        return 0
    if a.banks:
        print("\n".join(bank_lines(k, params, a.which)))
        return 0
    if a.detail:
        print("\n".join(detail_lines(str(a.detail), k, params)))
        return 0
    if a.audit:
        print("\n".join(audit_lines(k, params, a.brief, a.which)))
        return 0
    if a.find:
        print("\n".join(find_lines(a.find, limit=60 if a.find == "aimed" else 12)))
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
    deltas = rp.L.deltas if rp.L is not None else []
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
    if rp.L is not None:
        ev += [(int(q_), f"leak income +{v}") for q_, v in rp.L.leak_income.get(q, ()) if lo <= int(q_) <= hi]
        ev += [(int(w["tick"]), f"bank withdrawal {w['jump']} (banks {w['banks']}, model {w['balance_lo']} .. "
                                f"{w['balance_hi']})") for w in rp.L.withdrawals(q) if lo <= int(w["tick"]) <= hi]
        for r_ in (rec.get("collects") or {}).get(str(q)) or ():
            if lo <= int(r_[0]) <= hi:
                ev.append((int(r_[0]), "  pickup values " + str([rp.L.pickup_value(q, int(r_[0]), k_)
                                                                  for k_ in r_[2] or ()])))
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
        elif what == "aimed":
            from bloonsim.league.pool import record_towers

            hit = {s: sorted(set(record_towers(rec, s)) & set(paths.POOL_EXCLUDE_TOWERS)) for s in (0, 1)}
            if any(hit.values()) and (rec.get("room") or {}).get("name") == "ZOMG":
                out.append(f"- {mid}: {hit}; room ZOMG")
    return out


def leak_lines(lags: Sequence[int] = tuple(range(-30, 201))) -> list[str]:
    """Every Salted Wounds use in ``PRO_RECORDS_DATASET`` (any room): the leak report lags ``L`` (the user's income
    credited ``L`` ticks after the victim's leak report, event 63, ``ledger.LEAK_MSG_LAG_TICKS``; a record without
    reports: after the victim's recorded life change, ``ledger.LEAK_REPORT_LAG_TICKS``) under which the
    ledger's move between each pair of the user's samples in the power's window (its DurationTime + 300 ticks) leaves
    no cash / income residual, as intervals, and the lag with the smallest total residual."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.league import paths
    from bloonsim.players.pro import load_records
    from bloonsim.replay import ledger as LG

    d = paths.records_dir()
    if d is None:
        return ["no records dataset"]
    lines = [f"## Salted Wounds uses in {d.name}: the leak credit lag (LEAK_MSG_LAG_TICKS {LG.LEAK_MSG_LAG_TICKS} "
             f"after a report; without reports LEAK_REPORT_LAG_TICKS {LG.LEAK_REPORT_LAG_TICKS} after a life) the "
             f"samples allow", "",
             "| record / user slot | use tick | leaks (income) | sample spans | lags with no residual | best lag "
             "(residual) | residual at the current lag |", "|---|---|---|---|---|---|---|"]
    allowed_all: set[int] | None = None
    tally: dict[str, int] = {}
    fit_lo: list[int] = []
    fit_hi: list[int] = []
    for mid, rec in sorted(load_records(str(d)).items()):
        uses = [a for a in rec.get("actions") or () if a.get("type") == "ActivatePower"
                and a.get("power") == "EconomyPower_SaltedWounds"]
        if not uses:
            continue
        try:
            gd = load_game_data(None, str(rec.get("mode") or "Arena"), str(rec.get("ruleset") or "Default"))
            led = LG.Ledger(rec, gd)
        except Exception as e:  # noqa: BLE001 - a record the ledger cannot read: listed
            lines.append(f"| {mid} | - | - | - | ledger: {type(e).__name__}: {e} | - | - |")
            continue
        lag0 = int(led.__dict__.get("leak_lag", LG.LEAK_REPORT_LAG_TICKS))  # [leak-reports] the message lag
        base = {p: [(int(t) - lag0, v) for t, v in led.leak_income[p]] for p in (0, 1)}
        for u in uses:
            p, t_u = int(u["p"]), int(u["tick"])
            fx = LG.power_effects(gd, "EconomyPower_SaltedWounds").get("leaks") or [{}]
            dur = int(round(float(fx[0].get("DurationTime", 25.0)) * 60))
            mine = [(t, v) for t, v in base[p] if t_u <= t <= t_u + dur]
            rows = [r for r in rec.get("series", {}).get(str(p)) or () if r[1] is not None and r[2] is not None]
            spans = [(a, b) for a, b in zip(rows, rows[1:]) if int(b[0]) > t_u and int(a[0]) <= t_u + dur + 300]
            err_at: dict[int, float] = {}
            for L in lags:
                led.leak_income[p] = [(t + int(L), v) for t, v in base[p]]
                err = 0.0
                for a, b in spans:
                    mv = led.move(p, int(a[0]), float(a[1]), float(a[2]), int(b[0]))
                    if mv.get("cash") is None:
                        err = float("inf")
                        break
                    err += abs(float(b[1]) - float(mv["cash"])) + abs(float(b[2]) - float(mv["income"]))
                err_at[int(L)] = round(err, 2)
            led.leak_income[p] = [(t + lag0, v) for t, v in base[p]]
            ok = sorted(L for L, e in err_at.items() if e < 0.5)
            iv, start, prev = [], None, None
            for L in ok:
                if start is None:
                    start = prev = L
                elif L == prev + 1:
                    prev = L
                else:
                    iv.append((start, prev))
                    start = prev = L
            if start is not None:
                iv.append((start, prev))
            best = min(err_at, key=lambda L: (err_at[L], abs(L - lag0)))
            if mine:
                allowed_all = set(ok) if allowed_all is None else (allowed_all & set(ok))
                cls = ("fits the current lag" if lag0 in ok else
                       "fits another lag only" if ok else
                       "no lag fits, the lag moves the residual" if len(set(err_at.values())) > 1 else
                       "no lag fits, the residual does not depend on the lag")
                tally[cls] = tally.get(cls, 0) + 1
                if ok:
                    fit_lo.append(min(ok))
                    fit_hi.append(max(ok))
            lines.append(f"| {mid}/{p} | {t_u} | {len(mine)} ({sum(v for _t, v in mine):g}) | {len(spans)} | "
                         + (", ".join(f"{a}..{b}" for a, b in iv) or "none") + f" | {best} ({err_at[best]:g}) | "
                         f"{err_at.get(lag0)} |")
    lines += ["", "- lags with no residual on every use with a leak: "
              + (_intervals(sorted(allowed_all)) if allowed_all else "none"),
              f"- uses with a leak, by class: {dict(sorted(tally.items()))}",
              f"- uses with a fitting lag: lowest fitting lag max {max(fit_lo) if fit_lo else '-'}, highest fitting lag "
              f"min {min(fit_hi) if fit_hi else '-'}; lowest-fit median "
              f"{statistics.median(fit_lo) if fit_lo else '-'}, highest-fit median "
              f"{statistics.median(fit_hi) if fit_hi else '-'}", ""]
    return lines


def _intervals(xs: Sequence[int]) -> str:
    out, start, prev = [], None, None
    for x in xs:
        if start is None:
            start = prev = x
        elif x == prev + 1:
            prev = x
        else:
            out.append(f"{start}..{prev}")
            start = prev = x
    if start is not None:
        out.append(f"{start}..{prev}")
    return ", ".join(out)


def _seats(params: Any, which: str = "all") -> list[dict[str, Any]]:
    """The pool seats of the rooms ``params.ROOMS``: ``all`` the ladder's (league seats and P seats only), ``league``
    the league seats, ``p-only`` the P seats only ([pool-roles])."""
    from bloonsim.league import pool as PL

    pool = PL.load_pool()
    src = {"all": PL.ladder_seats(pool), "league": list(pool.get("seats") or []),
           "p-only": list(pool.get("p_seats") or [])}[str(which)]
    return [s for s in src if params.room_ok(s.get("room"))]


def bank_lines(k_max: int, params: Any, which: str = "all") -> list[str]:
    """Every pool P seat with a bank (rooms ``params.ROOMS``): each withdrawal the ledger inferred up to the record's
    start of round k_max + 2 (the jump at the sample against the bank rule's balance interval at the withdrawal: the
    check of the rule) and each jump of at least ``ledger.WITHDRAW_MIN`` it left unmatched."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.league import pool as PL
    from bloonsim.replay import ledger as LG

    seats = _seats(params, which)
    lines = [f"## Bank withdrawals, pool P seats ({which}; rooms {', '.join(params.ROOMS) or 'all'}), through "
             f"T({k_max + 2})", "",
             "| seat | sample | withdrawal tick | banks | jump | rule's balance | inside / off by |", "|---|---|---|---|---|---|---|"]
    um: list[str] = []
    low: list[str] = []
    n = inside = 0
    offs: list[float] = []
    done = set()
    for s in seats:
        mid, q = str(s["match_id"]), 1 - int(s["slot"])
        if (mid, q) in done:
            continue
        done.add((mid, q))
        rec, why = load_record(mid)
        if rec is None:
            continue
        rp = RecordP(rec, load_game_data(None, str(rec.get("mode") or "Arena"), str(rec.get("ruleset") or "Default")))
        if rp.L is None or not rp.L.banks(q):
            continue
        t_end = rp.starts[q].get(int(k_max) + 2)
        t_end = int(t_end) if t_end is not None else 1 << 40
        for w in rp.L.withdrawals(q):
            if int(w["sample"]) > t_end:
                continue
            lo, hi, j = float(w["balance_lo"]), float(w["balance_hi"]), float(w["jump"])
            if w.get("how") == "below the rule":
                tiers = [rp.L._tiers_at(q, int(k_), int(w["tick"])) for k_ in w["banks"]]
                low.append(f"| {mid}/{q} | {w['sample']} | {w['tick']} | {w['banks']} {tiers} | {j:.0f} | "
                           f"{lo:.0f} .. {hi:.0f} | {j - lo:+.0f} | {j / lo if lo else 0:.2f} |")
                continue
            n += 1
            off = 0.0 if lo <= j <= hi else (j - hi if j > hi else j - lo)
            inside += off == 0.0
            offs.append(off)
            lines.append(f"| {mid}/{q} | {w['sample']} | {w['tick']} | {w['banks']} | {j:.0f} | {lo:.0f} .. {hi:.0f} | "
                         f"{'inside' if off == 0.0 else f'{off:+.0f}'}"
                         + (f" (a stamp beside it: raw jump {float(w['raw_jump']):.0f})"
                            if w.get("raw_jump") is not None else "") + " |")
        for u in (getattr(rp.L, "unmatched", {}) or {}).get(q, ()):
            if int(u["sample"]) <= t_end:
                um.append(f"| {mid}/{q} | {u['sample']} | {u['jump']:.0f} | "
                          + ", ".join(f"{k}: {v[0]:.0f} .. {v[1]:.0f}" for k, v in u["banks"].items()) + " | "
                          + _span_text(rp, q, int(u["sample"])) + " |")
    lines += ["", f"- withdrawals {n}; jump inside the rule's interval {inside}; outside it (within "
                  f"WITHDRAW_TOL {LG.WITHDRAW_TOL:g}) {n - inside}", "",
              f"### Withdrawals below the bank rule (WITHDRAW_LOW_SHARE {LG.WITHDRAW_LOW_SHARE:g}): {len(low)}", "",
              "The record's withdrawal is less than the bank rule's balance: the rule (and the engine's bank, which "
              "it follows) over-fills these banks. Matched as withdrawals (the balance after them is exact), listed "
              "until the engine's bank rule is fixed (OPEN_ISSUES, the simulator agent).", "",
              "| seat | sample | withdrawal tick | bank [tiers] | record's withdrawal | rule's balance | record - rule "
              "| share |", "|---|---|---|---|---|---|---|---|"] + low + ["",
              "### Jumps of at least WITHDRAW_MIN with a bank standing that no set of banks explains", "",
              "| seat | sample | jump | standing banks' balances | the span (from the sample before) |",
              "|---|---|---|---|---|"] + um + [""]
    return lines


def _span_text(rp: Any, q: int, t1: int) -> str:
    """One line on the span ending at the sample ``t1``: the sample before, its income, the jump in incomes, and the
    seat's decisions (type, tower, delta), payouts, pickups and round starts in it."""
    rows = [r for r in rp.series.get(str(q)) or () if r[1] is not None and r[2] is not None]
    prev = [r for r in rows if int(r[0]) < int(t1)]
    if not prev:
        return "-"
    a = prev[-1]
    b = next(r for r in rows if int(r[0]) == int(t1))
    t0 = int(a[0])
    bits = [f"from {t0} (cash {a[1]}, income {a[2]}) to cash {b[1]}, income {b[2]}"]
    d = rp.L.deltas
    for i, e in enumerate(rp.acts):
        if int(e["p"]) == int(q) and t0 < int(e["tick"]) <= int(t1) + 10:
            bits.append(f"{e['tick']} {e['type']} {e.get('tower_type') or e.get('bloonset') or e.get('power') or ''}"
                        f"{' #' + str(e.get('tower')) if e.get('tower') is not None else ''} {d[i]}")
    pays = [p for p in ((rp.cm or {}).get("payouts") or {}).get(q, ()) if t0 < int(p) <= int(t1)]
    if pays:
        bits.append(f"payouts {pays}")
    picks = [r for r in (rp.rec.get("collects") or {}).get(str(q)) or () if t0 < int(r[0]) <= int(t1)]
    if picks:
        bits.append(f"pickups {sum(len(r[2] or ()) for r in picks)}")
    rs = [r for r, ts in rp.starts[q].items() if t0 < int(ts) <= int(t1)]
    if rs:
        bits.append(f"round start {rs}")
    return "; ".join(bits)


def audit_lines(k_max: int, params: Any, brief: bool = False, which: str = "all") -> list[str]:
    """Every pool seat's P (the record's other slot; rooms ``params.ROOMS``; ``which`` as :func:`_seats`) at the
    record's start of rounds 2 .. k_max + 1: how many cash moves end with a non-zero residual at the next sample
    (``cash_check``), each such window, the rows holding a bank, a village or a note, and how many rows have every
    quantity from the record."""
    from bloonsim.data.gamedata import load_game_data

    seats = _seats(params, which)
    cache: dict[str, Any] = {}
    n = checked = zero = noted = full = 0
    missing: dict[str, int] = {}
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
            if not row.get("missing"):
                full += 1
            for m_ in row.get("missing") or ():
                missing[m_] = missing.get(m_, 0) + 1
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
    return ([f"## P's record rows, pool seats ({which}; rooms {', '.join(params.ROOMS) or 'all'}), T(2) .. "
             f"T({int(k_max) + 1})",
             "", f"- rows {n}; with a priced move to the next sample {checked}; residual 0 {zero}; non-zero "
                 f"{len(bad)}; rows with a note {noted}" + (" (listed only with a bank, a village or a missing "
                                                            "quantity)" if brief else ""),
             f"- rows with every quantity from the record {full}; missing quantities "
             f"{dict(sorted(missing.items())) or '-'}", "",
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
        seats = [s for s in PL.ladder_seats(PL.load_pool()) if params.room_ok(s.get("room"))]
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
        from ladder_lib.ref import untrusted_slots

        bad = untrusted_slots(ref).get(q)
        if pr.get("excluded"):
            rec, simulated = {}, []
        else:
            rec, simulated = merge(pr, None if bad else ps, None if bad else sim_T)
            if bad:
                row["why"] = "; ".join(x for x in (row.get("why"), f"run P untrusted ({bad}), never fills; missing "
                                                                  f"{pr.get('missing') or '-'}") if x)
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
