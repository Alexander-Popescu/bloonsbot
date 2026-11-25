"""Base validity games (both seats replayed) per pool record, with each replayed seat's engine refusals (tick, reason,
input kind), record-cash sync raises / cuts, bank sets; and the table of two such files.

  validity_seats.py --run OUT.json [--part K/N] [--ids ID,ID]
  validity_seats.py --table OUT.json[+OUT2.json ...] [--vs BEFORE.json[+...]]
"""
import argparse
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bloonsim.league import validity as V  # noqa: E402
from bloonsim.league import paths  # noqa: E402
from bloonsim.players import pro as P  # noqa: E402


class _Log(Counter):
    def __init__(self, owner):
        super().__init__()
        self.owner, self.log = owner, []

    def __setitem__(self, k, v):
        if v > self.get(k, 0):
            self.log.append((int(getattr(self.owner, "_tnow", -1)), k))
        super().__setitem__(k, v)


def _patch():
    cls = P.ProReplayPlayer
    o_init, o_stats = cls._init_state, cls.stats

    def init(self, *a, **kw):
        o_init(self, *a, **kw)
        self.refused_by = _Log(self)
        self._x = [0.0, 0.0, 0]

    def stats(self):
        try:
            return _stats(self)
        except Exception:
            import traceback
            traceback.print_exc()
            raise

    def _stats(self):
        st = dict(o_stats(self))
        st["x_refusals"] = list(self.refused_by.log)
        st["x_raise"], st["x_cut"], st["x_syncs"] = round(self._x[0], 1), round(self._x[1], 1), self._x[2]
        st["x_misses"] = [list(m) for m in getattr(self, "core_misses", [])]
        return st
    cls._init_state, cls.stats = init, stats
    if hasattr(cls, "_set_cash"):
        o_set = cls._set_cash

        def set_cash(self, v):
            d = float(v) - float(self._cash_r.state.players[self.player].cash)
            if abs(d) > 1e-3:
                self._x[0 if d > 0 else 1] += d
                self._x[2] += 1
            o_set(self, v)
        cls._set_cash = set_cash
    V._pro_summary = lambda st: st


def run(out, part, ids):
    from bloonsim.league.pool import load_pool
    _patch()
    mids = ids.split(",") if ids else V.pool_records(load_pool())
    if part:
        k, n = (int(x) for x in part.split("/"))
        mids = mids[k::n]
    res = []
    for mid in mids:
        rec = P.load_records(str(paths.records_dataset(mid)))[mid]
        g = V.run_match(rec, "base")
        g["map"] = rec.get("map")
        g["rec_result"] = rec.get("result")
        print(mid, g["end"], g["lives"], g["wall_s"], (g["crash"] or "")[-300:], flush=True)
        res.append(g)
        Path(out).write_text(json.dumps({"detail": res}, default=str))


def _load(spec):
    return {g["match_id"]: g for p in spec.split("+") for g in json.loads(Path(p).read_text())["detail"]}


def _seat(g, s):
    """lives diffs per round (sim lives at the round's last sample - record lives at the next round start), death
    status, refusals, cash."""
    rec = g["record"][str(s)]
    sim = {int(x[0]): x for x in g["rounds"][s]}
    d = {int(x["r"]): int(sim[int(x["r"])][1]) - int(x["lives_end"]) for x in rec["rounds"]
         if int(x["r"]) in sim and x.get("lives_end") is not None and sim[int(x["r"])][1] is not None}
    lives = g.get("lives") or [None, None]
    sim_dead = lives[s] is not None and int(lives[s]) <= 0
    rd = bool(rec.get("died"))
    death = ("sim died r%s, record alive" % g["end"]["round"]) if sim_dead and not rd else (
        "record died r%s, sim alive" % rec.get("death_round")) if rd and not sim_dead and not (
        lives[1 - s] is not None and int(lives[1 - s]) <= 0) else None
    if rd and sim_dead and abs(int(g["end"]["round"]) - int(rec.get("death_round"))) > V.DEATH_ROUNDS:
        death = "died r%s, record r%s" % (g["end"]["round"], rec.get("death_round"))
    pro = (g.get("pro") or [None, None])[s] or {}
    first = next((r for r in sorted(d) if d[r] != 0), None)
    rtick = {int(x["r"]): int(x["tick"]) for x in rec["rounds"]}
    return {"d": d, "death": death, "ref": pro.get("refused", 0), "ref_by": pro.get("refused_by_kind") or {},
            "ref_first": (pro.get("x_refusals") or [None])[0], "drop": pro.get("dropped_by") or {},
            "raise": pro.get("x_raise"), "cut": pro.get("x_cut"), "syncs": pro.get("x_syncs"),
            "cash_set_abs": pro.get("cash_set_abs"), "bank_set": pro.get("bank_set"),
            "bank_set_abs": pro.get("bank_set_abs"), "first": first, "first_tick": rtick.get(first),
            "misses": pro.get("x_misses") or []}


def table(spec, vs):
    A = _load(spec)
    B = _load(vs) if vs else {}
    bands = V.bands()
    agg = {b: [] for b, _lo, _hi in bands}
    aggb = {b: [] for b, _lo, _hi in bands}
    nref = ndeath = nrefb = ndeathb = 0
    for mid in sorted(A):
        g = A[mid]
        if g.get("crash"):
            print(f"{mid} CRASH {g['crash'][-300:]}")
            continue
        for s in (0, 1):
            x = _seat(g, s)
            y = _seat(B[mid], s) if mid in B and not B[mid].get("crash") else None
            for b, lo, hi in bands:
                agg[b] += [abs(v) for r, v in x["d"].items() if lo <= r <= hi]
                if y:
                    aggb[b] += [abs(v) for r, v in y["d"].items() if lo <= r <= hi]
            nref += x["ref"] > 0
            ndeath += x["death"] is not None
            if y:
                nrefb += y["ref"] > 0
                ndeathb += y["death"] is not None
            sa = sum(abs(v) for v in x["d"].values())
            sb = sum(abs(v) for v in y["d"].values()) if y else None
            mx = max(x["d"].items(), key=lambda kv: abs(kv[1]), default=(None, 0))
            print(f"{mid}/{s} {g.get('map')} | refused {x['ref']} {x['ref_by']} first {x['ref_first']} | drop "
                  f"{x['drop']} | sum|dl| {sa} (before {sb}) max r{mx[0]}:{mx[1]:+d} first r{x['first']} "
                  f"t{x['first_tick']} | death {x['death']} (before {y['death'] if y else '-'}) | sync +{x['raise']} "
                  f"{x['cut']} n{x['syncs']} banks {x['bank_set']} abs {x['bank_set_abs']}"
                  + (f" | before refused {y['ref']} {y['ref_by']} first {y['ref_first']} first-diff r{y['first']}"
                     if y else ""))
            if x["misses"]:
                print("    misses", x["misses"][:4])
    for b, _lo, _hi in bands:
        v, w = agg[b], aggb[b]
        if v:
            print(f"band {b}: rounds {len(v)} median |dl| {statistics.median(v)} worst {max(v)} nonzero "
                  f"{sum(1 for z in v if z)}" + (f" | before: rounds {len(w)} median {statistics.median(w)} worst "
                                                 f"{max(w)} nonzero {sum(1 for z in w if z)}" if w else ""))
    print(f"seats with a refusal {nref} (before {nrefb}); death mismatches {ndeath} (before {ndeathb})")


ap = argparse.ArgumentParser()
ap.add_argument("--run")
ap.add_argument("--part")
ap.add_argument("--ids")
ap.add_argument("--table")
ap.add_argument("--vs")
ap.add_argument("--nobanks", action="store_true", help="the record-cash sync leaves the banks alone (before c466f2da)")
a = ap.parse_args()
if a.nobanks:
    P.ProReplayPlayer._set_banks = lambda self, t: None
if a.run:
    run(a.run, a.part, a.ids)
else:
    table(a.table, a.vs)
