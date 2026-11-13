"""P from the record (``LadderParams.P_SOURCE`` "record"): the pro in the seat at the record's start of round j+1.

    tools/ladder.py psource --version V --round K [--loadout own]   # stored games, both P sources, nothing written
    tools/ladder.py psource --pool --round K                         # the pool's seats, record against run P only

Where each quantity comes from (replay records, ``bloonsim.replay.record``; ``T`` = the record's own start of round
j+1, engine ticks; nothing after ``validity.record_end_tick`` is read; a ``dataset_tables.modified_client`` record is
never read):

* ``lives``: the event-9 change points (``rec["lives"]``): exact at ``T``.
* ``cash`` / ``income``: the last GT sample (``rec["series"]``, the sender's own ledger, about every 120 ticks) at or
  before ``T``, moved to ``T`` by the seat's own recorded decisions in between (``replay.record.cash_model``'s deltas:
  game prices with the round term and Price Gouge, sells of the priced spend, sends' cost and eco), the payouts
  crossed (the payout phase fitted on the record's GT intervals, ``fit_payout_shift``) and the bananas picked up in
  between (``rec["collects"]`` x the round's $ per pickup from ``rec["bananas"]``). ``cash_check``: the same move
  carried to the next sample after ``T`` minus that sample (what the move misses: an unpriced power, stamp jitter).
  A span with an unpriced decision leaves cash None (taken from the reference run, marked).
* ``towers``: the seat's recorded PlaceTower / UpgradeTower / SellTower up to ``T`` (placement ordinals);
  ``sell_total`` = ``trunc(f32(spent x SellPriceModifier))`` of each standing tower's priced spend (the engine's
  ``sell_value``; no aura discount: a record has no board; a bank's balance is not in a record: left out, noted);
  ``farm_rate`` = ``economy.ledger.farm_rate`` of the eco towers' recorded tiers; ``def_value`` as the reference run.
* ``collect``: the seat's banana pickup share over the rounds 1 .. j whose eco towers did not change inside the
  round (``rec["bananas"]``: pickups / bananas the standing farms drop) when those are at least
  ``P_COLLECT_MIN_BANANAS`` bananas, else ``FARM_COLLECT``.
* The cash move's payout phase and stamp jitter are settled per window (:meth:`RecordP.resolve`): the phase and the
  decisions near a sample that best explain the samples before and after ``T``.
"""

from __future__ import annotations

import argparse
import bisect
import math
import statistics
from typing import Any, Mapping, Sequence

#: the quantities of a P row that can come from the reference run when the record lacks them
P_FIELDS = ("lives", "cash", "income", "sell_total", "farm_rate", "T")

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
        from ladder_lib.ref import record_starts

        self.starts = {s: record_starts(rec, s) for s in (0, 1)}
        self._round_of = lambda s, t: DS.round_of(self.starts[s], int(t))[0]

    # -------------------------------------------------------------------------------------------------------------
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

    def _fitted_pays(self, slot: int) -> list[int]:
        key = f"_fp{int(slot)}"
        if not hasattr(self, key):
            setattr(self, key, sorted(int(q) for q in (((self.cm or {}).get("payouts") or {}).get(int(slot)) or ())))
        return list(getattr(self, key))

    def move(self, slot: int, t0: int, cash: float, inc: float, t: int, pays: Sequence[int] | None = None,
             skip: Sequence[int] = (), extra: Sequence[int] = ()) -> dict[str, Any]:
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
        ev.sort(key=lambda x: (x[0], x[1]))
        out: dict[str, Any] = {"decisions": 0, "payouts": 0, "pickups": 0, "bananas_cash": 0.0, "unpriced_pickups": 0,
                               "unpriced": None, "low": None}
        for q, kind, x in ev:
            if kind == 0:
                dc, di = deltas[x] if x < len(deltas) else (None, 0.0)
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
                cash += inc
                out["payouts"] += 1
            else:
                v = self._per_pickup(slot, self._round_of(slot, q))
                out["pickups"] += int(x)
                if v is None:
                    out["unpriced_pickups"] += int(x)
                else:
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
                pv: Sequence[Any] | None = None) -> tuple[list[int], list[int], dict[str, Any]]:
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
        best: tuple | None = None
        for s in range(s_fit - half, s_fit - half + period):
            pays = [q + s for q in base if q + s >= 0]
            for a in range(len(early) + 1):
                r0 = 0.0
                if pv is not None and pv[1] is not None and pv[2] is not None:
                    m0 = self.move(slot, int(pv[0]), float(pv[1]), float(pv[2]), int(t0), pays, (), early[:a])
                    r0 = abs(float(m0["cash"]) - float(c0)) if m0["cash"] is not None else 0.0
                for b in range(len(late) + 1):
                    mv = self.move(slot, t0, c0, i0, t1, pays, early[:a], late[:b])
                    if mv["cash"] is None:
                        info["fix"] = f"unpriced {mv['unpriced']}: fitted phase"
                        return fitted, [], info
                    r = abs(float(mv["cash"]) - c1)
                    bad = mv["low"] is not None and float(mv["low"]) < -0.5
                    key = (int((r0 + r) // self.RESIDUAL_STEP), bad, a + b, abs(s - s_fit))
                    if best is None or key < best[0]:
                        best = (key, pays, early[:a], late[:b], s, round(r, 2), round(r0, 2))
        assert best is not None
        key, pays, skip, extra, s, r, r0 = best
        bits = []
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
                pays, skip, fix = self.resolve(slot, t0, float(c0), float(i0), nx, pv)
                mv = self.move(slot, t0, float(c0), float(i0), int(t), pays, skip)
                out.update(cash=mv["cash"], income=mv["income"], sample_tick=t0 - self.off if t0 >= 0 else None,
                           sample_age=int(t) - t0 if t0 >= 0 else None, cash_sample=c0, income_sample=i0,
                           moved={k: mv[k] for k in ("decisions", "payouts", "pickups", "bananas_cash",
                                                     "unpriced_pickups", "unpriced", "low")}, cash_fix=fix.get("fix"))
                if mv["cash"] is not None:
                    out["cash_moved"] = round(float(mv["cash"]) - c0, 2)
                    if float(mv["cash"]) < -0.5:
                        out["notes"].append(f"cash below 0 at T ({mv['cash']}): a purchase no recorded cash pays for")
                if mv.get("unpriced"):
                    out["notes"].append(f"cash not moved over an unpriced {mv['unpriced']}")
                if fix.get("fix"):
                    out["notes"].append(f"cash move: {fix['fix']}")
                if nx is not None and mv["cash"] is not None:
                    ck = self.move(slot, t0, float(c0), float(i0), int(nx[0]), pays, skip, fix.get("extra") or ())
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
        if any(b[0] == "MonkeyBank" for b in bd.values()):
            out["notes"].append("a MonkeyBank stands: its balance is not in the record (left out of sell_total)")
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
                   def_value=round(float(board_value(self.gd, towers)), 1), farm_rate=fr, sell_total=round(sell, 2),
                   collect=round(share, 4), collect_src=how)
        if out["cash"] is not None:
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
    a = ap.parse_args(list(argv) if argv is not None else None)
    params = LadderParams()
    k = int(a.k)
    if a.detail:
        print("\n".join(detail_lines(str(a.detail), k, params)))
        return 0
    if a.pool:
        rows = pool_rows(k, params)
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
    lo, hi = int(s0[0]) - 120, int(s1[0]) + 1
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
    lines += [f"{tt}: {txt}" for tt, txt in sorted(ev, key=lambda x: x[0])]
    lines += ["", f"bananas {((rec.get('bananas') or {}).get(str(q)))}"]
    return lines


def pool_rows(k: int, params: Any) -> list[dict[str, Any]]:
    """For every pool seat of the rooms ``params.ROOMS`` (P = the other slot, the bot's chair): P's record row at
    T(k+2) against run P's snapshot from the stored reference run (``ladder/_ref``)."""
    from bloonsim.league import pool as PL

    from ladder_lib.ref import load_ref
    from ladder_lib.table import Context, p_wealth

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
        row: dict[str, Any] = {"fid": f"{mid}/{q} (seat {s['seat']})", "why": pr.get("why") or (
            None if ps else (ref.get("sim_reason") or "no run P"))}
        rec = dict(pr)
        if rec.get("T") is not None:
            rec.update(p_wealth(rec, int(rec["T"]), float(rec.get("collect") or params.FARM_COLLECT), j, ctx, gd,
                                params))
        sm = None
        if ps is not None and sim_T is not None:
            sm = {**ps, "T": int(sim_T)}
            sm.update(p_wealth(sm, int(sim_T), float(params.FARM_COLLECT), j, ctx, gd, params))
        row.update(rec=rec, sim=sm, simulated=list(pr.get("missing") or []),
                   diff=None if sm is None else {x: (None if rec.get(x) is None or sm.get(x) is None else
                                                     round(float(rec[x]) - float(sm[x]), 2)) for x in DIFF_KEYS})
        out.append(row)
    return out


__all__ = ["P_FIELDS", "RecordP", "diff_lines", "load_record", "main_psource", "merge", "pool_rows"]
