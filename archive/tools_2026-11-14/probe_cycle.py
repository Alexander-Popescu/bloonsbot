"""Sell-and-rebuy of Banana Farms in the pro records: what real players did, and whether the simulator reproduces it.

Run from any checkout (``<repo>`` = the checkout root)::

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_cycle.py [--dataset DIR] [--n 12] [--scan-only]
        [--max-gap 600] [--radius 30] [--workers 4] [--candidates 40]

A **cycle** is a ``SellTower`` of a BananaFarm followed within ``--max-gap`` ticks by a ``PlaceTower`` of a BananaFarm
by the same player within ``--radius`` px of the sold farm's placement spot (each placement pairs with one sale, the
nearest in time). Records: the pro selection (``trace.propos.select_records(..., "pro")``).

Part (a), the scan: the number of cycles, records and players with one, the tick gap sale -> rebuild (min, p10, p50,
p90, max; replay records stamp an action at its relay arrival mapped through the sender's GT clock, a few ticks off
the owner's clock), the distance, the sold farm's tiers and the rebuilt farm's tiers at the end of the cycle round.

Part (b), the replay: the records of up to ``--candidates`` cycles are replayed in the engine (``propos.replay_record``:
a replay record in spectator mode with the record's mirror inputs, SetCash at every GT sample, auto-collect on) to the
start of the round after the cycle round + ``POST_S`` s. The fidelity of the state at the sale (``propos.fidelity``)
ranks them; the best ``--n`` (different matches) are printed:

* per GT sample of the actor around the cycle: the record's cash, the sim's cash entering that tick (before its
  SetCash: the sim's own change since the previous sample) and the difference (``drift`` = sim - record; the sum of
  the drifts over a span = what the sim would be off by over that span without the resync), the record's and the
  sim's income;
* the sim's sell value, whether the rebuild was accepted, the sim's bananas (count, $) of the old farm in the cycle
  round before the sale and of the rebuilt farm after the rebuild, the record's collects (event 31) in the cycle round
  against the sim's banana drops of all the actor's farms in that round, and the same ratio over the actor's other
  rounds (the control);
* the summary: mean |drift| in the 20 s before the sale against the 20 s after the rebuild, the signed drift sums
  over the rest of the cycle round, and the same signed sums for the actor's rounds without a cycle (the control).
"""

from __future__ import annotations

import argparse
import functools
import math
import statistics
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

print = functools.partial(print, flush=True)  # noqa: A001

FARM = "BananaFarm"
#: seconds after the next round's start the replay keeps going (a banana lives 15 s)
POST_S = 15
#: the comparison window before the sale and after the rebuild
WIN_S = 20


# ------------------------------------------------------------------------------------------------------------------
# part (a): the scan
# ------------------------------------------------------------------------------------------------------------------

def _starts(rec: dict[str, Any], p: int) -> dict[int, int]:
    return {int(r["round"]): int(r["start"][p]) for r in rec.get("rounds") or []
            if (r.get("start") or [None, None])[p] is not None}


def find_cycles(rec: dict[str, Any], max_gap: int, radius: float) -> list[dict[str, Any]]:
    from bloonsim.trace.dataset import round_of

    out = []
    for p in (0, 1):
        acts = [a for a in rec["actions"] if int(a["p"]) == p]
        pos: dict[int, tuple[float, float]] = {}
        tiers: dict[int, list[int]] = {}
        sells = []
        places = []
        for a in acts:
            k = a.get("tower")
            if a["type"] == "PlaceTower" and a.get("tower_type") == FARM:
                pos[int(k)] = (float(a["x"]), float(a["y"]))
                tiers[int(k)] = [0, 0]
                places.append(a)
            elif a["type"] == "UpgradeTower" and k is not None and int(k) in tiers and a.get("tiers"):
                tiers[int(k)] = list(a["tiers"])
            elif a["type"] == "SellTower" and a.get("tower_type") == FARM and k is not None and int(k) in pos:
                sells.append({"tick": int(a["tick"]), "tower": int(k), "pos": pos[int(k)],
                              "tiers": list(tiers[int(k)]), "sacrificed": bool(a.get("sacrificed"))})
        used: set[int] = set()
        starts = _starts(rec, p)
        for s in sells:
            best = None
            for a in places:
                k = int(a["tower"])
                if k in used or k == s["tower"]:
                    continue
                gap = int(a["tick"]) - s["tick"]
                if gap < 0 or gap > max_gap:
                    continue
                d = math.hypot(float(a["x"]) - s["pos"][0], float(a["y"]) - s["pos"][1])
                if d > radius:
                    continue
                if best is None or gap < best[0]:
                    best = (gap, d, a)
            if best is None:
                continue
            gap, d, a = best
            k = int(a["tower"])
            used.add(k)
            r, dt = round_of(starts, s["tick"]) if starts else (0, 0)
            nxt = starts.get(r + 1)
            # the rebuilt farm's tiers at the end of the cycle round (or within max_gap after the rebuild)
            end = nxt if nxt is not None else int(a["tick"]) + max_gap
            nt = [0, 0]
            ups = []
            for b in acts:
                if (b["type"] == "UpgradeTower" and b.get("tower") == k and b.get("tiers")
                        and int(b["tick"]) < end):
                    nt = list(b["tiers"])
                    ups.append(int(b["tick"]) - int(a["tick"]))
            # every other action of the actor between the sale and the rebuild
            between = [b["type"] for b in acts if s["tick"] < int(b["tick"]) < int(a["tick"])]
            out.append({"match_id": rec["match_id"], "kind": rec.get("kind"), "p": p,
                        "name": (rec["players"][p] or {}).get("name"), "sale_tick": s["tick"],
                        "place_tick": int(a["tick"]), "gap": gap, "dist": round(d, 2), "sold": s["tower"],
                        "new": k, "tiers_sold": s["tiers"], "tiers_new": nt, "upgrade_dt": ups[:6],
                        "round": r, "dt": dt, "next_start": nxt, "between": between,
                        "sacrificed": s["sacrificed"], "pos": s["pos"], "new_pos": (float(a["x"]), float(a["y"]))})
    return out


def q(xs: list[float], f: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    i = (len(s) - 1) * f
    lo, hi = int(math.floor(i)), int(math.ceil(i))
    return round(s[lo] + (s[hi] - s[lo]) * (i - lo), 1)


def print_scan(cycles: list[dict[str, Any]], nrec: int, nplayers: int) -> None:
    from collections import Counter

    print(f"\n=== (a) scan: {len(cycles)} sell-and-rebuy cycles in {len({c['match_id'] for c in cycles})} of {nrec} "
          f"pro records; {len({(c['match_id'], c['p']) for c in cycles})} player-seats, "
          f"{len({c['name'] for c in cycles})} distinct names (of {nplayers} names in the pro records)")
    print("record kinds:", dict(Counter(c["kind"] for c in cycles)))
    gaps = [c["gap"] for c in cycles]
    print(f"gap sale -> rebuild (ticks): min {min(gaps) if gaps else None} p10 {q(gaps, .1)} p25 {q(gaps, .25)} "
          f"p50 {q(gaps, .5)} p75 {q(gaps, .75)} p90 {q(gaps, .9)} max {max(gaps) if gaps else None}")
    print("gap histogram:", dict(sorted(Counter(min(g, 999) if g < 10 else (g // 10) * 10 for g in gaps).items())))
    ds = [c["dist"] for c in cycles]
    print(f"distance (px): min {min(ds) if ds else None} p50 {q(ds, .5)} p90 {q(ds, .9)}; exactly 0: "
          f"{sum(1 for d in ds if d == 0)}, <= 1: {sum(1 for d in ds if d <= 1)}, <= 5: {sum(1 for d in ds if d <= 5)}")
    same = [c for c in cycles if c["dist"] <= 5]
    sg = [c["gap"] for c in same]
    print(f"same spot (<= 5 px): {len(same)} cycles, gap min {min(sg) if sg else None} p10 {q(sg, .1)} "
          f"p50 {q(sg, .5)}; under 2 ticks: {sum(1 for g in sg if g < 2)}")
    print("tiers sold:", dict(Counter(f"{c['tiers_sold'][0]}/{c['tiers_sold'][1]}" for c in cycles).most_common()))
    print("tiers rebuilt (end of the cycle round):",
          dict(Counter(f"{c['tiers_new'][0]}/{c['tiers_new'][1]}" for c in cycles).most_common()))
    print("cycle round:", dict(sorted(Counter(c["round"] for c in cycles).items())))
    print("actions between sale and rebuild:", dict(Counter(t for c in cycles for t in c["between"]).most_common()))
    print("cycles per match/seat:", dict(Counter(Counter((c["match_id"], c["p"]) for c in cycles).values())))
    print("\nclosest 15 by gap:")
    for c in sorted(cycles, key=lambda c: (c["gap"], c["dist"]))[:15]:
        print(f"  {c['match_id']} p{c['p']} {c['name']}: sale {c['sale_tick']} (r{c['round']} +{c['dt']}) "
              f"farm#{c['sold']} {c['tiers_sold']} -> place {c['place_tick']} farm#{c['new']} gap {c['gap']} "
              f"d {c['dist']} new tiers {c['tiers_new']} upgrades +{c['upgrade_dt']} between {c['between']}")


# ------------------------------------------------------------------------------------------------------------------
# part (b): the replay
# ------------------------------------------------------------------------------------------------------------------

def _farms(ms: Any, p: int) -> list[list[Any]]:
    out = []
    for t in ms.sides[p].towers.values():
        if getattr(t, "type_name", None) != FARM:
            continue
        seq = tuple(getattr(t, "upgrade_seq", ()) or ())
        bank = getattr(t, "bank", None)
        out.append([int(t.id), seq.count(0), seq.count(1), bool(t.flags.get("sold")),
                    None if bank is None else round(float(bank.balance), 1)])
    return out


def replay_one(args: tuple[str, str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Replay one record up to its last cycle's window end; per cycle the comparison rows."""
    from bloonsim.match.events import EventKind
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import propos as P
    from bloonsim.trace.dataset import round_of

    ds, mid, cycles, use_wd = args
    rec = _load_rec(Path(ds), mid)
    acts = DS.load_inputs(Path(ds), mid)[0]
    gd = P.game_data(rec)
    off = int(rec.get("tick_offset") or 0)
    ends = []
    for c in cycles:
        st = _starts(rec, c["p"])
        nxt = c["next_start"]
        if nxt is None:
            nxt = c["place_tick"] + 1800
        # the window: to the start of the round after the next one (the next round complete: late collections, a
        # bank's withdrawal), else the next start + 30 s
        c["_end"] = int(st.get(c["round"] + 2, int(nxt) + 1800)) - off
        c["_rstart"] = int(st.get(c["round"], 0)) - off
        ends.append(c["_end"])
    until = max(ends)
    sample_ticks: set[int] = set()
    for s in (0, 1):
        for row in (rec.get("series") or {}).get(str(s), []):
            t = int(row[0]) - off
            if 0 <= t <= until:
                sample_ticks.add(t)
    extra = set()
    for c in cycles:
        for t in (c["sale_tick"] - off, c["sale_tick"] - off + 1, c["sale_tick"] - off + 2,
                  c["place_tick"] - off, c["place_tick"] - off + 1, c["place_tick"] - off + 2, c["_end"]):
            extra.add(int(t))
    seen: dict[int, dict[str, Any]] = {}
    holder: dict[str, Any] = {}

    def on_state(t: int, ms: Any) -> None:
        holder["ms"] = ms
        seen[t] = {"cash": [float(ms.players[0].cash), float(ms.players[1].cash)],
                   "income": [float(ms.players[0].income), float(ms.players[1].income)],
                   "farms": [_farms(ms, 0), _farms(ms, 1)] if t in extra else None,
                   "round": int(ms.round.current)}

    recon = P.replay_record(rec, acts, gd, sorted(sample_ticks | extra), until=until, on_state=on_state,
                            withdrawals=bool(use_wd), dataset=ds)
    ms = holder.get("ms")
    events = list(ms.events.events) if ms is not None else []
    # sim events by kind
    placed: list[list[int]] = [[], []]  # accepted placements in order -> sim tower id (ordinal k = k-th accepted)
    spawned: dict[int, dict[str, Any]] = {}
    sold: dict[int, dict[str, Any]] = {}
    paid: dict[int, float] = {}
    deposits: list[tuple[int, int, int, float]] = []  # (tick, player, tower, amount)
    withdrawn: list[tuple[int, int, int, float]] = []
    for e in events:
        if e.kind == EventKind.TOWER_PLACED and e.player in (0, 1):
            placed[int(e.player)].append(int(e.data["tower_id"]))
        elif e.kind == EventKind.COLLECTABLE_SPAWNED and e.player in (0, 1):
            spawned[int(e.data["id"])] = {"tick": int(e.tick), "p": int(e.player), "tower": int(e.data["tower"]),
                                          "value": float(e.data.get("value") or 0.0)}
        elif e.kind == EventKind.COLLECTED:
            paid[int(e.data["id"])] = float(e.data.get("amount") or 0.0)
        elif e.kind == EventKind.TOWER_SOLD and e.player in (0, 1):
            sold[int(e.data["tower_id"])] = {"tick": int(e.tick), "value": float(e.data.get("value") or 0.0)}
        elif e.kind == EventKind.BANK_DEPOSITED and e.player in (0, 1):
            deposits.append((int(e.tick), int(e.player), int(e.data["tower"]), float(e.data.get("amount") or 0.0)))
        elif e.kind == EventKind.BANK_WITHDRAWN and e.player in (0, 1):
            withdrawn.append((int(e.tick), int(e.player), int(e.data["tower"]), float(e.data.get("amount") or 0.0)))
    farm_ids = [set(), set()]
    for e in events:
        if e.kind == EventKind.TOWER_PLACED and e.player in (0, 1) and e.data.get("type") == FARM:
            farm_ids[int(e.player)].add(int(e.data["tower_id"]))
    # sim bananas per player and round (record round numbering)
    bananas: list[dict[int, list[float]]] = [defaultdict(lambda: [0, 0.0]), defaultdict(lambda: [0, 0.0])]
    for cid, sp in spawned.items():
        if sp["tower"] not in farm_ids[sp["p"]]:
            continue
        r = round_of(_starts(rec, sp["p"]), sp["tick"] + off)[0]
        bananas[sp["p"]][r][0] += 1
        bananas[sp["p"]][r][1] += paid.get(cid, 0.0)
    out_cycles = []
    for c in cycles:
        p = c["p"]
        S = c["sale_tick"] - off
        fid = P.fidelity(rec, recon, S) if S in recon.states else {"ok": False, "reasons": ["not reached"],
                                                                    "deviation": {}}
        # the rows: every GT sample of the actor
        rows = []
        for row in (rec.get("series") or {}).get(str(p), []):
            t = int(row[0]) - off
            if t not in seen or row[1] is None:
                continue
            sim = seen[t]
            fd = P.sample_dev(recon, p, row)
            rows.append({"t": t, "rec": float(row[1]), "sim": sim["cash"][p], "drift": sim["cash"][p] - float(row[1]),
                         "fid": None if fd is None else fd[1], "rinc": row[2], "sinc": sim["income"][p]})
        # the actor's sim tower ids of the sold / rebuilt farm (k-th accepted placement)
        sid = placed[p][c["sold"]] if c["sold"] < len(placed[p]) else None
        nid = placed[p][c["new"]] if c["new"] < len(placed[p]) else None
        rej = [r for r in recon.rejected if r["player"] == p and r["type"] in P.CORE_TYPES
               and r["tick"] <= c["_end"]]
        rej_before = [r for r in rej if r["tick"] < S]
        rej_cycle = [r for r in rej if S <= r["tick"] <= c["place_tick"] - off + 5]
        rd = c["round"]
        old_b = [0, 0.0]
        new_b = [0, 0.0]
        for cid, sp in spawned.items():
            if round_of(_starts(rec, p), sp["tick"] + off)[0] != rd:
                continue
            if sp["tower"] == sid:
                old_b[0] += 1
                old_b[1] += paid.get(cid, 0.0)
            elif sp["tower"] == nid:
                new_b[0] += 1
                new_b[1] += paid.get(cid, 0.0)
        new_first = min((sp["tick"] for sp in spawned.values() if sp["tower"] == nid), default=None)
        st = _starts(rec, p)
        new_dep = [0, 0.0]
        old_dep = [0, 0.0]
        for t, pl, tw, amt in deposits:
            if pl != p or round_of(st, t + off)[0] != rd:
                continue
            if tw == nid:
                new_dep[0] += 1
                new_dep[1] += amt
            elif tw == sid:
                old_dep[0] += 1
                old_dep[1] += amt
        # the record's WithdrawBank of the rebuilt farm inside the window, the drift of the first sample after it,
        # and the sim's withdrawal amount
        wds = []
        for b in rec["actions"]:
            if (b["type"] == "WithdrawBank" and int(b["p"]) == p and b.get("tower") == c["new"]
                    and c["place_tick"] <= int(b["tick"]) - off <= c["_end"]):
                tb = int(b["tick"]) - off
                nx = next((x for x in rows if x["t"] > tb), None)
                sw = next((w[3] for w in withdrawn if w[1] == p and w[2] == nid and abs(w[0] - tb) <= 2), None)
                wds.append({"tick": tb, "sim_amount": sw, "next_drift": None if nx is None else round(nx["drift"], 1)})
        counts = (rec.get("counts") or {}).get(str(p)) or {}
        coll = {int(r): int(v.get("CollectAt", 0)) for r, v in counts.items()}
        cyc_rounds = {cc["round"] for cc in cycles if cc["p"] == p}
        ctrl_rounds = [r for r in bananas[p] if r not in cyc_rounds and r - 1 not in cyc_rounds and r >= 1
                       and bananas[p][r][0] > 0 and r < rd]
        ctrl_ratio = (sum(coll.get(r, 0) for r in ctrl_rounds) / sum(bananas[p][r][0] for r in ctrl_rounds)
                      if ctrl_rounds else None)
        ctrl_exact = sum(1 for r in ctrl_rounds if coll.get(r, 0) == bananas[p][r][0])
        # control drift: the signed drift sum per round of the actor's other rounds (whole rounds replayed)
        per_round_drift: dict[int, float] = defaultdict(float)
        for x in rows:
            r = round_of(st, x["t"] + off)[0]
            per_round_drift[r] += x["drift"]
        ctrl_drift = [round(per_round_drift[r], 1) for r in sorted(per_round_drift)
                      if r not in cyc_rounds and r >= 1 and r < rd and r + 1 in st and st[r + 1] - off <= until]
        ctrl_drift2 = [round(per_round_drift[r] + per_round_drift[r + 1], 1) for r in sorted(per_round_drift)
                       if r not in cyc_rounds and r + 1 not in cyc_rounds and r >= 1 and r + 1 < rd]
        cyc_drift = [round(per_round_drift.get(rd, 0.0), 1), round(per_round_drift.get(rd + 1, 0.0), 1)]
        out_cycles.append({**{k: v for k, v in c.items() if not k.startswith("_")},
                           "end": c["_end"], "rstart": c["_rstart"], "sale_engine": S,
                           "fid_ok": fid["ok"], "fid_reasons": fid.get("reasons", [])[:3],
                           "fid_dev": fid.get("deviation", {}).get(str(p), {}),
                           "rows": rows, "sim_sold_id": sid, "sim_new_id": nid,
                           "sim_sell": sold.get(sid), "new_placed": nid is not None and nid in farm_ids[p],
                           "rej_before": len(rej_before), "rej_cycle": rej_cycle[:3],
                           "old_bananas": old_b, "new_bananas": new_b,
                           "new_first_banana_dt": None if new_first is None else new_first - (c["place_tick"] - off),
                           "farms_before": seen.get(S, {}).get("farms"), "farms_after":
                               seen.get(c["place_tick"] - off + 2, {}).get("farms"),
                           "farms_end": seen.get(c["_end"], {}).get("farms"),
                           "rec_collects": [coll.get(rd), coll.get(rd + 1)],
                           "sim_drops": [bananas[p][rd][0], bananas[p][rd + 1][0] if rd + 1 in bananas[p] else 0],
                           "ctrl_ratio": None if ctrl_ratio is None else round(ctrl_ratio, 3),
                           "ctrl_rounds": len(ctrl_rounds), "ctrl_exact": ctrl_exact, "ctrl_drift": ctrl_drift,
                           "ctrl_drift2": ctrl_drift2, "cyc_drift": cyc_drift, "new_dep": new_dep,
                           "old_dep": old_dep, "withdrawals": wds,
                           "drops_no_fresh": bananas[p][rd][0] - new_b[0],
                           "sold_balance": next((f[4] for f in ((seen.get(S) or {}).get("farms") or [[], []])[p]
                                                 if f[0] == sid), None),
                           "sale_drift": next((round(x["drift"], 1) for x in rows if x["t"] > S), None),
                           "withdraw_before_sale": [int(b["tick"]) - off - S for b in rec["actions"]
                                                    if b["type"] == "WithdrawBank" and int(b["p"]) == p
                                                    and b.get("tower") == c["sold"]
                                                    and S - 600 <= int(b["tick"]) - off <= S],
                           # every record WithdrawBank of the sold farm before the sale against the sim's withdrawals
                           # of it (a missing one leaves the sim's balance above the real one)
                           "rec_withdrawals": sum(1 for b in rec["actions"]
                                                  if b["type"] == "WithdrawBank" and int(b["p"]) == p
                                                  and b.get("tower") == c["sold"] and int(b["tick"]) - off <= S),
                           "sim_withdrawals": [round(w[3]) for w in withdrawn if w[1] == p and w[2] == sid
                                               and w[0] <= S],
                           "sim_rejects_withdraw": sum(1 for r in recon.rejected if r["player"] == p
                                                       and r["type"] == "WithdrawBank" and r["tick"] <= S),
                           # the actor's other sales in the sample interval of the sale (their credits share its drift)
                           "same_interval_sales": _interval_sales(rec, rows, p, S, off),
                           # the sim's sales in that interval: (type, sell value, bank balance paid)
                           "sim_interval_sales": [
                               (e.data.get("type"), e.data.get("value"), e.data.get("bank"))
                               for e in events if e.kind == EventKind.TOWER_SOLD and e.player == p
                               and max((x["t"] for x in rows if x["t"] <= S), default=S - 60) < e.tick
                               <= min((x["t"] for x in rows if x["t"] > S), default=S + 60)],
                           "rec_farms_next": ((rec.get("round_state") or {}).get(str(p)) or {}).get(str(rd + 1),
                                                                                                 {}).get("farms"),
                           "sim_end": recon.end_tick, "sim_result": recon.result})
    return {"match_id": mid, "cycles": out_cycles, "wall_s": round(recon.wall_s, 1), "wd": recon.withdrawals}


def _interval_sales(rec: dict[str, Any], rows: list[dict[str, Any]], p: int, S: int, off: int) -> list[str]:
    """The actor's decisions (``type#tower``, a sale with the sold farm's tiers) between the last GT sample at or
    before the sale tick ``S`` and the first one after it: everything whose cash shares the sale's drift."""
    prev = max((x["t"] for x in rows if x["t"] <= S), default=S - 60)
    nxt = min((x["t"] for x in rows if x["t"] > S), default=S + 60)
    tiers: dict[int, list[int]] = {}
    out = []
    for b in rec["actions"]:
        if int(b["p"]) != p:
            continue
        k = b.get("tower")
        if b["type"] == "UpgradeTower" and k is not None and b.get("tiers"):
            tiers[int(k)] = list(b["tiers"])
        if prev < int(b["tick"]) - off <= nxt:
            tag = f"{b['type']}#{k}" if k is not None else str(b["type"])
            if b["type"] == "SellTower" and k is not None:
                tt = tiers.get(int(k), [0, 0])
                tag += f"({b.get('tower_type')} {tt[0]}/{tt[1]})"
            elif b["type"] == "UpgradeTower" and b.get("tiers"):
                tag += f"({b.get('tower_type') or ''} -> {b['tiers'][0]}/{b['tiers'][1]})"
            elif b["type"] == "SendBloons":
                tag += f"({b.get('bloonset') or b.get('set') or ''})"
            out.append(tag)
    return out


def _load_rec(ds: Path, mid: str) -> dict[str, Any]:
    import json

    with open(ds / "matches.jsonl", encoding="utf-8") as fh:
        for line in fh:
            if f'"match_id": "{mid}"' in line or f'"match_id":"{mid}"' in line:
                r = json.loads(line)
                if r["match_id"] == mid:
                    return r
    raise KeyError(mid)


def _mean(xs: list[float]) -> float | None:
    return round(statistics.fmean(xs), 1) if xs else None


def print_cycle(c: dict[str, Any]) -> dict[str, Any]:
    S = c["sale_tick"]
    Pt = c["place_tick"]
    print(f"\n--- {c['match_id']} p{c['p']} {c['name']}: round {c['round']} (+{c['dt']} ticks), sale {S} farm#{c['sold']} "
          f"{c['tiers_sold']} -> rebuild {Pt} farm#{c['new']} (gap {c['gap']}, d {c['dist']} px), rebuilt tiers at "
          f"round end {c['tiers_new']} (upgrades +{c['upgrade_dt']} ticks after the rebuild)")
    print(f"    fidelity at the sale: ok {c['fid_ok']} {c['fid_reasons']} actor dev {c['fid_dev']}; core rejections "
          f"before: {c['rej_before']}; around the cycle: {c['rej_cycle']}")
    print(f"    sim sell: {c['sim_sell']}; rebuilt farm accepted in sim: {c['new_placed']} (sim id {c['sim_new_id']})")
    print(f"    sim farms [id, t1, t2, sold] at the sale: {c['farms_before'] and c['farms_before'][c['p']]}; 2 ticks after "
          f"the rebuild: {c['farms_after'] and c['farms_after'][c['p']]}; window end: "
          f"{c['farms_end'] and c['farms_end'][c['p']]}; record farms at the next round start: {c['rec_farms_next']}")
    print(f"    sim bananas in round {c['round']}: old farm before the sale {c['old_bananas'][0]} (${c['old_bananas'][1]:.0f}), "
          f"rebuilt farm {c['new_bananas'][0]} (${c['new_bananas'][1]:.0f}), its first banana +{c['new_first_banana_dt']} "
          f"ticks after the rebuild; bank deposits in the round: old {c['old_dep']}, rebuilt {c['new_dep']}; "
          f"withdrawals of the rebuilt farm in the window: {c['withdrawals']}")
    rc, sd = c["rec_collects"], c["sim_drops"]
    ratio = None if not sd[0] else round((rc[0] or 0) / sd[0], 3)
    print(f"    record collects (event 31) rounds {c['round']}/{c['round'] + 1}: {rc}; sim farm drops: {sd} (without the "
          f"rebuilt farm's: {c['drops_no_fresh']}); cycle-round ratio {ratio} vs control ratio {c['ctrl_ratio']}, "
          f"exact in {c['ctrl_exact']} of {c['ctrl_rounds']} other rounds")
    print("    tick    rec_cash   sim_cash    drift   fid_dev  rec_inc  sim_inc")
    lo = S - WIN_S * 60 - 120
    hi = (c["next_start"] + POST_S * 60) if c["next_start"] is not None else c["end"]
    for x in c["rows"]:
        if lo <= x["t"] <= hi:
            mark = " <sale" if x["t"] > S and not any(S < y["t"] < x["t"] for y in c["rows"]) else ""
            mark = mark or (" <rebuild" if x["t"] > Pt and not any(Pt < y["t"] < x["t"] for y in c["rows"]) else "")
            mark = mark or (" <next round" if c["next_start"] is not None and x["t"] >= c["next_start"]
                            and not any(c["next_start"] <= y["t"] < x["t"] for y in c["rows"]) else "")
            fd = "" if x["fid"] is None else f"{x['fid']:8.0f}"
            print(f"    {x['t']:6d} {x['rec']:10.0f} {x['sim']:10.0f} {x['drift']:8.0f} {fd:>8} "
                  f"{(x['rinc'] if x['rinc'] is not None else float('nan')):8.0f} {x['sinc']:8.0f}{mark}")
    before = [x for x in c["rows"] if S - WIN_S * 60 <= x["t"] <= S]
    after = [x for x in c["rows"] if Pt < x["t"] <= Pt + WIN_S * 60]
    rest = [x for x in c["rows"] if Pt < x["t"] <= (c["next_start"] if c["next_start"] is not None else c["end"])]
    tail = [x for x in c["rows"] if Pt < x["t"] <= c["end"]]
    span = [x for x in c["rows"] if S < x["t"] <= Pt or (x["t"] > Pt and x is (after[0] if after else None))]
    s = {"before_abs": _mean([abs(x["drift"]) for x in before]), "after_abs": _mean([abs(x["drift"]) for x in after]),
         "before_fid_abs": _mean([abs(x["fid"]) for x in before if x["fid"] is not None]),
         "after_fid_abs": _mean([abs(x["fid"]) for x in after if x["fid"] is not None]),
         "before_sum": round(sum(x["drift"] for x in before), 1), "after_sum": round(sum(x["drift"] for x in after), 1),
         "round_rest_sum": round(sum(x["drift"] for x in rest), 1), "to_end_sum": round(sum(x["drift"] for x in tail), 1),
         "cycle_span_sum": round(sum(x["drift"] for x in span), 1),
         "sale_drift": next((round(x["drift"], 1) for x in c["rows"] if x["t"] > S), None),
         "new_bananas_usd": c["new_bananas"][1], "ctrl_drift": c["ctrl_drift"], "ctrl_drift2": c["ctrl_drift2"],
         "cyc_drift": c["cyc_drift"]}
    print(f"    summary: drift of the first sample after the sale {s['sale_drift']}; mean |drift| 20 s before the sale "
          f"{s['before_abs']} (fid {s['before_fid_abs']}) vs 20 s after the rebuild {s['after_abs']} (fid "
          f"{s['after_fid_abs']}); signed sums: before {s['before_sum']}, sale..first sample after rebuild "
          f"{s['cycle_span_sum']}, 20 s after {s['after_sum']}, rest of the round {s['round_rest_sum']}, to the window "
          f"end {s['to_end_sum']}; whole cycle round / next round {c['cyc_drift']}; rebuilt farm's sim bananas "
          f"${s['new_bananas_usd']:.0f}; control: signed drift per earlier round {c['ctrl_drift']}")
    return s


# ------------------------------------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--candidates", type=int, default=40, help="records replayed to rank the cycles by fidelity")
    ap.add_argument("--max-gap", type=int, default=600)
    ap.add_argument("--radius", type=float, default=30.0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--scan-only", action="store_true")
    ap.add_argument("--only", default="", help="comma-separated match ids: replay only these records")
    ap.add_argument("--no-withdrawals", action="store_true",
                    help="replay without the inferred bank withdrawals (trace.withdrawals sidecars)")
    a = ap.parse_args(argv)
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import propos as P

    ds = Path(a.dataset).expanduser().resolve() if a.dataset else DS.default_dataset_dir()
    recs, _ = P.select_records(DS.load_matches(ds), "pro")
    names = {(r["players"][p] or {}).get("name") for r in recs for p in (0, 1)}
    cycles = [c for r in recs for c in find_cycles(r, a.max_gap, a.radius)]
    # farm sales in all (for context): how many farm sales are followed by a rebuild
    nsales = sum(1 for r in recs for x in r["actions"] if x["type"] == "SellTower" and x.get("tower_type") == FARM)
    print(f"pro records {len(recs)}; BananaFarm sales {nsales}")
    print_scan(cycles, len(recs), len(names))
    if a.scan_only or not cycles:
        return 0
    # (b): one cycle per record (the first), up to --candidates records, spread over the dataset
    by_rec: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in cycles:
        by_rec[c["match_id"]].append(c)
    mids = sorted(by_rec)
    if a.only:
        mids = [m for m in mids if m in set(a.only.split(","))]
    if len(mids) > a.candidates:
        step = len(mids) / a.candidates
        mids = [mids[int(i * step)] for i in range(a.candidates)]
    jobs = [(str(ds), m, by_rec[m], not a.no_withdrawals) for m in mids]
    print(f"\n=== (b) replaying {len(jobs)} records ({sum(len(j[2]) for j in jobs)} cycles) with {a.workers} workers")
    results = []
    with ProcessPoolExecutor(max_workers=max(1, a.workers)) as ex:
        for res in ex.map(replay_one, jobs):
            print(f"  {res['match_id']}: {len(res['cycles'])} cycles, replay {res['wall_s']} s")
            results.append(res)
    allc = [c for res in results for c in res["cycles"]]
    wd = [w for res in results for w in res.get("wd") or ()]
    print(f"inferred withdrawals played: {len(wd)}, accepted {sum(1 for w in wd if w['accepted'])}, paid less than "
          f"inferred - 150: {sum(1 for w in wd if w['paid'] < w['inferred'] - 150)}")

    def rank(c: dict[str, Any]) -> tuple[Any, ...]:
        pre = [abs(x["drift"]) for x in c["rows"] if c["sale_tick"] - 60 * 60 <= x["t"] <= c["sale_tick"]]
        return (not c["fid_ok"], c["rej_before"] > 0, statistics.fmean(pre) if pre else 1e9)

    best: list[dict[str, Any]] = []
    for c in sorted(allc, key=rank):
        if c["match_id"] in {b["match_id"] for b in best}:
            continue
        best.append(c)
        if len(best) >= a.n:
            break
    print(f"\nfidelity at the sale over the {len(allc)} replayed cycles: ok {sum(1 for c in allc if c['fid_ok'])}, "
          f"no core rejection before {sum(1 for c in allc if c['rej_before'] == 0)}; rebuilt farm accepted in the sim "
          f"{sum(1 for c in allc if c['new_placed'])} of {len(allc)}")
    summ = [print_cycle(c) for c in best]

    def m(k: str) -> float | None:
        return _mean([s[k] for s in summ if s[k] is not None])

    print(f"\n=== summary over the {len(summ)} best-fidelity cycles")
    print(f"mean |drift| 20 s before the sale {m('before_abs')} vs 20 s after the rebuild {m('after_abs')} "
          f"(propos fid dev: {m('before_fid_abs')} vs {m('after_fid_abs')})")
    print(f"signed drift sums (sim - record), mean over cycles: before {m('before_sum')}, sale..first sample after the "
          f"rebuild {m('cycle_span_sum')}, 20 s after {m('after_sum')}, rest of the cycle round {m('round_rest_sum')}, "
          f"to the window end {m('to_end_sum')}; rebuilt farm's sim bananas $ mean {m('new_bananas_usd')}")
    print("per cycle [rest of round sum, to window end sum, rebuilt farm sim $]:",
          [[s["round_rest_sum"], s["to_end_sum"], round(s["new_bananas_usd"])] for s in summ])
    print("per cycle: first sample after the sale drift:", [s["sale_drift"] for s in summ])
    cyc1 = [s["cyc_drift"][0] for s in summ]
    cyc2 = [s["cyc_drift"][0] + s["cyc_drift"][1] for s in summ]
    print(f"signed drift over the whole cycle round: {cyc1} (mean {_mean(cyc1)}); cycle round + next round: "
          f"{[round(x, 1) for x in cyc2]} (mean {_mean(cyc2)})")
    ctrl = [x for s in summ for x in s["ctrl_drift"]]
    print(f"control: signed drift per whole earlier round of the same actors (no cycle): n {len(ctrl)}, mean "
          f"{_mean(ctrl)}, median {q(ctrl, .5)}, p10 {q(ctrl, .1)}, p90 {q(ctrl, .9)}, |x| > 300: "
          f"{sum(1 for x in ctrl if abs(x) > 300)}")
    ctrl2 = [x for s in summ for x in s["ctrl_drift2"]]
    print(f"control, two consecutive rounds: n {len(ctrl2)}, mean {_mean(ctrl2)}, p10 {q(ctrl2, .1)}, "
          f"p90 {q(ctrl2, .9)}")
    above = sum(1 for s in summ if s["to_end_sum"] > 0)
    print(f"cycles with sim above the record after the cycle (to-end sum > 0): {above} of {len(summ)}")
    # the same over every replayed cycle with no core rejection before the sale
    allsum = []
    for c in allc:
        if c["rej_before"] or not c["new_placed"]:
            continue
        Pt = c["place_tick"]
        tail = [x["drift"] for x in c["rows"] if Pt < x["t"] <= c["end"]]
        allsum.append((round(sum(tail), 1), c["new_bananas"][1]))
    if allsum:
        print(f"all replayed cycles without an earlier core rejection (n {len(allsum)}): to-end drift sum mean "
              f"{_mean([x[0] for x in allsum])}, median {q([x[0] for x in allsum], .5)}; rebuilt farm sim $ mean "
              f"{_mean([x[1] for x in allsum])}")
    # the sale credit over every replayed cycle: the drift of the first GT sample after the sale (sim - record) against
    # the sim's bank balance of the sold farm at the sale (the sim pays it on the sale since 2026-11-12, so a bank's
    # drift is now 0 when the sim's balance is the real one; the drift before that rule was drift - balance)
    print("\nsale credit, every replayed cycle: [match p tiers sold, sim bank balance at the sale, drift of the first "
          "sample after the sale, record WithdrawBank of the sold farm in the 10 s before (ticks before the sale)]")
    bank_rows, plain_rows = [], []
    for c in sorted(allc, key=lambda c: (c["tiers_sold"][1] >= 3, c["match_id"], c["sale_tick"])):
        bal = c["sold_balance"]
        d = c["sale_drift"]
        print(f"  {c['match_id']} p{c['p']} {c['tiers_sold'][0]}/{c['tiers_sold'][1]}: balance {bal}, sale drift {d}, "
              f"withdraw {c['withdraw_before_sale']}; record withdrawals of the farm before the sale "
              f"{c['rec_withdrawals']}, sim {c['sim_withdrawals']} (WithdrawBank refused {c['sim_rejects_withdraw']}); "
              f"actor's decisions in the sale's sample interval {c['same_interval_sales']}; the sim's sales there "
              f"(type, value, bank) {c['sim_interval_sales']}")
        if d is None:
            continue
        (bank_rows if c["tiers_sold"][1] >= 3 else plain_rows).append((bal or 0.0, d, bool(c["withdraw_before_sale"])))
    pd = [x[1] for x in plain_rows]
    print(f"non-bank farms sold (n {len(pd)}): sale drift mean {_mean(pd)}, median {q(pd, .5)}, p10 {q(pd, .1)}, "
          f"p90 {q(pd, .9)}, |drift| <= 120: {sum(1 for x in pd if abs(x) <= 120)}")
    # the cash drift over the bank's round before its sale: mean |drift| per sample from the cycle round's start to the
    # sale, and the signed sum (the replayed pro's cash short of the real one while his bank fills)
    bpre = [[x["drift"] for x in c["rows"] if c["rstart"] <= x["t"] <= c["sale_engine"]]
            for c in allc if c["tiers_sold"][1] >= 3]
    bpre = [x for x in bpre if x]
    if bpre:
        print(f"bank sales: cash drift in the cycle round before the sale, per sale: mean |drift| per sample "
              f"{_mean([statistics.fmean(abs(d) for d in x) for x in bpre])}, signed sum mean "
              f"{_mean([sum(x) for x in bpre])}, sales with every sample within 120: "
              f"{sum(1 for x in bpre if all(abs(d) <= 120 for d in x))} of {len(bpre)}")
    nb = [x for x in bank_rows if not x[2]]
    print(f"banks sold without a withdrawal in the 10 s before (n {len(nb)}): sale drift + sim balance mean "
          f"{_mean([x[1] + x[0] for x in nb])}, median {q([x[1] + x[0] for x in nb], .5)}; sale drift mean "
          f"{_mean([x[1] for x in nb])}; sim balance mean {_mean([x[0] for x in nb])}; |drift + balance| <= 120: "
          f"{sum(1 for x in nb if abs(x[1] + x[0]) <= 120)}, |drift| <= 120: {sum(1 for x in nb if abs(x[1]) <= 120)}")
    bd = [x[1] for x in bank_rows]
    print(f"bank sales (n {len(bd)}): sale drift within +-120 {sum(1 for d in bd if abs(d) <= 120)}, undershoot "
          f"(sim pays less) > 2,000: {sum(1 for d in bd if d < -2000)}, overshoot > 2,000: "
          f"{sum(1 for d in bd if d > 2000)}")
    wb = [x for x in bank_rows if x[2]]
    print(f"banks sold after a withdrawal (n {len(wb)}): sale drift mean {_mean([x[1] for x in wb])}, sim balance "
          f"mean {_mean([x[0] for x in wb])}")
    # the banana test per (match, player, round) over every replayed cycle: the record's event-31 collects in the cycle
    # round against the sim's drops with the rebuilt farms' (a fresh cycle) and without them
    groups: dict[tuple[str, int, int], dict[str, Any]] = {}
    for c in allc:
        if not c["new_placed"]:
            continue
        g = groups.setdefault((c["match_id"], c["p"], c["round"]), {
            "rec": c["rec_collects"][0] or 0, "fresh": c["sim_drops"][0], "new": 0, "ctrl_exact": c["ctrl_exact"],
            "ctrl_rounds": c["ctrl_rounds"], "rej": c["rej_before"], "new_dep": 0, "tiers": []})
        g["new"] += c["new_bananas"][0]
        g["new_dep"] += c["new_dep"][0]
        g["tiers"].append(f"{c['tiers_new'][0]}/{c['tiers_new'][1]}")
    from collections import Counter

    verdict = Counter()
    print(f"\nbanana test per cycle round ({len(groups)} rounds; record collects vs sim drops with / without the rebuilt "
          f"farms' bananas):")
    for (mid, p, r), g in sorted(groups.items()):
        none = g["fresh"] - g["new"]
        if g["new"] == 0:
            v = "untested (the rebuilt farm drops nothing in the sim)"
        elif g["rec"] == g["fresh"]:
            v = "fresh cycle (exact)"
        elif g["rec"] == none:
            v = "no production (exact)"
        else:
            v = ("nearer fresh" if abs(g["rec"] - g["fresh"]) < abs(g["rec"] - none) else "nearer none")
        verdict[v] += 1
        print(f"  {mid} p{p} r{r}: record {g['rec']}, sim with rebuilt {g['fresh']}, without {none} (rebuilt farms "
              f"drop {g['new']}, bank deposits {g['new_dep']}, tiers {g['tiers']}); control rounds exact "
              f"{g['ctrl_exact']}/{g['ctrl_rounds']}; core rejections before {g['rej']} -> {v}")
    print("banana test verdicts:", dict(verdict))
    seat: dict[tuple[str, int], tuple[int, int]] = {}
    for (mid, p, _r), g in groups.items():  # the seat's earliest cycle round has the fewest control rounds: the max
        old = seat.get((mid, p), (0, 0))
        seat[(mid, p)] = max(old, (g["ctrl_rounds"], g["ctrl_exact"]))
    ce = sum(v[1] for v in seat.values())
    cr = sum(v[0] for v in seat.values())
    print(f"control rounds (no cycle) where record collects == sim drops exactly: {ce} of {cr}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
