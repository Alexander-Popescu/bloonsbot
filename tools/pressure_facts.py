"""What the recorded pro matches send at each other in rounds 2-8 (eco and rushes) and what it does.

  pressure_facts.py [--out FILE.md]

Reads every record of ``paths.PRO_RECORDS_DATASET`` (``matches.jsonl``), both seats as sender; record fields only
(``actions``, ``lives``, ``series``, ``round_state``, ``rounds``, ``result``), no engine. Record access, the burst
rule and RBE as ``kill_facts.py``. A send's round is its ``r`` (the sender's round); a round runs from the sender's
``round_state`` tick of that round to that of the next.
"""
import argparse
import statistics as S
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json  # noqa: E402

import kill_facts as KF  # noqa: E402
from bloonsim.decision_core.danger import bloon_rbe  # noqa: E402
from bloonsim.league import paths  # noqa: E402
from bloonsim.league.reference import ECO_TOWERS  # noqa: E402
from bloonsim.match.sends import is_moab_class  # noqa: E402

ROUNDS = range(2, 9)
WIN = KF.WIN  # receiver window after a rush's first send
DENSE = 300  # the densest stretch of sends
POW_PAD = KF.BURST_GAP  # a power within this many ticks of a rush's first / last send is "with the rush"
NOT_DEFENCE = ECO_TOWERS + ("MonkeyFarmer",)  # towers left out of the receiver's defence value


def load():
    with open(paths.records_dir() / "matches.jsonl") as f:
        return [json.loads(line) for line in f]


def q(xs, f="{:,.0f}"):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return "-"
    qs = S.quantiles(xs, n=4) if len(xs) > 1 else [xs[0]] * 3
    return f"{f.format(qs[1])} ({f.format(qs[0])}-{f.format(qs[2])}, max {f.format(xs[-1])})"


def p90(xs):
    xs = sorted(xs)
    return S.quantiles(xs, n=10)[8] if len(xs) > 1 else (xs[0] if xs else 0)


def dense(ticks):
    """(most sends in a DENSE-tick stretch, the stretch's start)."""
    best = (0, None)
    for i, t in enumerate(ticks):
        n = sum(1 for u in ticks[i:] if u < t + DENSE)
        best = max(best, (n, -t))
    return best[0], (-best[1] if best[1] is not None else None)


def drop(m, s, a, b):
    """Lives player ``s`` lost in (a, b]."""
    prev, lost = m.lives_at(s, a), 0
    for t, v in m.lives[s]:
        if a < t <= b:
            lost += max(0, prev - v)
            prev = v
    return lost


def paid(m, s, a, b):
    """Income paid to ``s`` in [a, b): the ``series`` income integrated over time / the payout period."""
    pts = [(t, inc) for t, _c, inc in m.series[s]]
    tot = 0.0
    for i, (t, inc) in enumerate(pts):
        t1 = pts[i + 1][0] if i + 1 < len(pts) else b
        lo, hi = max(a, t), min(b, t1)
        if hi > lo:
            tot += inc * (hi - lo)
    return tot / m.pay_ticks


def facts(recs):
    gds, rows, rushes, skipped, n = {}, [], [], [], 0
    for rec in recs:
        if not rec.get("sends_attributed", True):
            skipped.append(rec["match_id"])
            continue
        n += 1
        m = KF.Rec(rec, gds)
        gd, mid = m.gd, rec["match_id"]
        rules = gd.rules

        def cost(a):
            c = float(a.get("cost") or 0)
            if not is_moab_class(gd, a.get("bloon") or ""):
                c *= float(rules.camo_cost_mod) if a.get("camo") else 1.0
                c *= float(rules.regen_cost_mod) if a.get("regen") else 1.0
            return c

        def defence(s, t):
            return sum(m.value(x) for x in m.board(s, t).values() if x[0] not in NOT_DEFENCE)

        for s in (0, 1):
            o = 1 - s
            rst = {int(k): v for k, v in rec["round_state"][str(s)].items()}
            ost = {int(k): v for k, v in rec["round_state"][str(o)].items()}
            ss = m.sends(s, 0, 1 << 40)
            groups, cur = [], []
            for a in ss:
                if cur and (int(a["tick"]) - int(cur[-1]["tick"]) > KF.BURST_GAP or a.get("r") != cur[-1].get("r")):
                    groups.append(cur)
                    cur = []
                cur.append(a)
            groups += [cur] if cur else []
            rushed = set()
            for g in groups:
                c0, i0 = float(g[0].get("cash_before") or 0), float(g[0].get("income_before") or 0)
                gc = sum(cost(a) for a in g)
                r = int(g[0].get("r") or 0)
                if gc <= (c0 + i0) / 3:
                    continue
                rushed.update(id(a) for a in g)
                if r not in ROUNDS:
                    continue
                t0, tl = int(g[0]["tick"]), int(g[-1]["tick"])
                ro, ros = m.round_at(o, t0)
                roe = int(ost[ro + 1]["tick"]) if ro + 1 in ost else int(rec["ticks"][1])
                lw = drop(m, o, t0, t0 + WIN)
                lrest = drop(m, o, ros, t0) + (drop(m, o, t0 + WIN, roe) if t0 + WIN < roe else 0)
                d0, d1 = defence(o, t0), defence(o, t0 + WIN)
                buys = m.of(o, t0, t0 + WIN, ("PlaceTower", "UpgradeTower"))
                rushes.append({
                    "mid": mid, "map": rec.get("map"), "s": s, "r": r, "dt": int(g[0].get("dt") or 0),
                    "sets": KF.sets_words(g), "n": len(g), "cost": gc, "rbe": KF.rbe_of(g),
                    "share": gc / max(1.0, c0 + i0), "cash": c0, "inc": i0, "len": tl - t0,
                    "olives": m.lives_at(o, t0), "lw": lw, "lrest": lrest, "rest_ticks": max(0, roe - ros - WIN),
                    "killed": m.end is not None and m.winner == s and t0 <= m.end <= t0 + WIN,
                    "def0": d0, "dbuy": d1 - d0, "nbuy": len(buys), "board": KF.tw_words(m.board(o, t0)),
                    "spow": [a.get("power") for a in m.of(s, t0 - POW_PAD, tl + POW_PAD, ("ActivatePower",))],
                    "opow": [a.get("power") for a in m.of(o, t0, t0 + WIN, ("ActivatePower",))],
                    "ecoprev": None})
            for r in ROUNDS:
                if r not in rst or r + 1 not in rst:
                    continue
                a0, a1 = int(rst[r]["tick"]), int(rst[r + 1]["tick"])
                rs = [a for a in ss if int(a.get("r") or 0) == r]
                eco = [a for a in rs if id(a) not in rushed]
                ticks = [int(a["tick"]) for a in rs]
                pay = paid(m, s, a0, a1)
                by_set = defaultdict(list)
                for a in rs:
                    by_set[a["bloonset"]].append(int(a["tick"]))
                rows.append({
                    "mid": mid, "s": s, "r": r, "n": len(rs), "neco": len(eco), "nrush": len(rs) - len(eco),
                    "sets": Counter(a["bloonset"] for a in rs), "cost": sum(cost(a) for a in rs),
                    "ecocost": sum(cost(a) for a in eco), "rbe": KF.rbe_of(rs),
                    "cash": float(rst[r]["cash"]), "inc": float(rst[r]["income"]), "paid": pay,
                    "first": int(rs[0].get("dt") or 0) if rs else None, "last": int(rs[-1].get("dt") or 0) if rs else None,
                    "dense": dense(ticks)[0], "by_set": by_set, "len": a1 - a0})
        # eco in the round before each rush of this record
        idx = {(x["s"], x["r"]): x for x in rows if x["mid"] == mid}
        for x in rushes:
            if x["mid"] == mid:
                prev = idx.get((x["s"], x["r"] - 1))
                x["ecoprev"] = None if prev is None else prev["neco"]
    return n, skipped, rows, rushes


def tables(recs):
    n, skipped, rows, rushes = facts(recs)
    out = []
    p = out.append
    p("# Pressure facts: what pros send in rounds 2-8 (2026-11-25)\n")
    p(f"Records: every record of `{paths.PRO_RECORDS_DATASET}/matches.jsonl` ({len(recs)}), both seats as sender; "
      f"{n} read" + (f", left out {skipped} (`sends_attributed` false: sends are credited to both seats)" if skipped
                     else "") + ". Written by `tools/pressure_facts.py --out`; record fields only, no engine.\n")
    p("Cutoffs and definitions:\n")
    p(f"- Ticks are record ticks (60 a second). A send belongs to its `r` (the sender's round); `dt` = ticks into "
      "that round. A sender-round is counted when the sender's `round_state` holds round r and r+1; it runs from "
      "the r tick to the r+1 tick.\n"
      "- Cost: the send's `cost` (game-data set price) x `CamoCostMod` / `RegenCostMod` when camo / regrow on a "
      "non-MOAB set. RBE: `danger.bloon_rbe` x the set's count.\n"
      "- Cash at the round's start: `round_state` cash; income: `round_state` income (one payout); income paid in "
      "the round: the `series` income integrated over the round / `GiveCashTimer` (the payout period), so a "
      "mid-round eco change is counted from its next series sample.\n"
      f"- Burst: one sender's sends at most {KF.BURST_GAP} ticks apart (as `kill_facts.py`), cut where the send's "
      "`r` changes (each sender-round is split on its own; `kill_facts.py` does not cut, and an unbroken stream "
      "there runs over several rounds). Rush: a burst costing more than (cash + income) / 3 at its first send "
      "(`cash_before`, `income_before`). Eco: every other send of the round.\n"
      f"- Densest stretch: the most sends in any {DENSE}-tick window starting at a send; rate = that / 3 per 100 "
      "ticks.\n"
      f"- Rush effect: the receiver's lives lost in (t0, t0+{WIN}] (W, t0 = the rush's first send; the round's own "
      "bloons included; W may run into the next round) against his lives lost in the rest of his round "
      "(his round start to t0, and W's end to his next round start). Defence: game-data value "
      "(`reference.tower_value`) of his towers other than Banana Farm, Monkey Bank and Monkey Farmer at t0; bought: that value at t0+1200 minus at t0.\n"
      f"- Powers with a rush: the sender's `ActivatePower` from t0-{POW_PAD} to the last send+{POW_PAD}; the "
      "receiver's in W.\n")

    p("## 1. Sends per sender-round\n")
    p("Over sender-rounds with at least one send: median (quartiles, max). share = cost / (cash at the round's "
      "start + income paid in the round).\n")
    p("| round | sender-rounds | with sends | sends | sets used (sends) | cost | RBE | share % | first send dt | "
      "last send dt | densest: sends / 300 ticks | rate / 100 ticks |")
    p("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in ROUNDS:
        rr = [x for x in rows if x["r"] == r]
        w = [x for x in rr if x["n"]]
        sets = sum((x["sets"] for x in w), Counter())
        p(f"| {r} | {len(rr)} | {len(w)} | {q([x['n'] for x in w])} | "
          f"{', '.join(f'{k} {v}' for k, v in sets.most_common(6))} | {q([x['cost'] for x in w])} | "
          f"{q([x['rbe'] for x in w])} | {q([100 * x['cost'] / max(1, x['cash'] + x['paid']) for x in w])} | "
          f"{q([x['first'] for x in w])} | {q([x['last'] for x in w])} | {q([x['dense'] for x in w])} | "
          f"{q([x['dense'] / 3 for x in w], '{:.1f}')} |")
    p("")

    p("## 2. Eco and rushes per round\n")
    p("| round | sender-rounds with eco | eco sends | eco cost | rushes | rush sets (top) | rush sends | rush cost | "
      "rush RBE | rush share of cash+payout % | start dt | ticks first-last | over 600 ticks long | "
      "receiver lost in W | receiver lost in rest of round | rest ticks | W with 0 lost | killed in W | "
      "receiver defence at t0 | defence bought in W |")
    p("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in ROUNDS:
        rr = [x for x in rows if x["r"] == r and x["neco"]]
        ru = [x for x in rushes if x["r"] == r]
        top = Counter(x["sets"].split(", ")[0].split("x ", 1)[1] for x in ru).most_common(3)
        p(f"| {r} | {len(rr)} | {q([x['neco'] for x in rr])} | {q([x['ecocost'] for x in rr])} | {len(ru)} | "
          f"{', '.join(f'{k} {v}' for k, v in top) or '-'} | {q([x['n'] for x in ru])} | "
          f"{q([x['cost'] for x in ru])} | {q([x['rbe'] for x in ru])} | {q([100 * x['share'] for x in ru])} | "
          f"{q([x['dt'] for x in ru])} | {q([x['len'] for x in ru])} | {sum(x['len'] > 600 for x in ru)} | "
          f"{q([x['lw'] for x in ru])} | {q([x['lrest'] for x in ru])} | "
          f"{q([x['rest_ticks'] for x in ru])} | {sum(x['lw'] == 0 for x in ru)} | {sum(x['killed'] for x in ru)} | "
          f"{q([x['def0'] for x in ru])} | {q([x['dbuy'] for x in ru])} |")
    p("\nEvery rush in rounds 2-8:\n")
    p("| match | map | sender | round | dt | sets | cost | RBE | share % | ticks first-last | receiver lives | lost in W "
      "| lost rest | defence at t0 | bought in W (buys) | receiver board at t0 |")
    p("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for x in sorted(rushes, key=lambda x: (x["r"], -x["lw"])):
        p(f"| {x['mid']} | {x['map']} | {x['s']} | {x['r']} | {x['dt']} | {x['sets']} | {x['cost']:,.0f} | "
          f"{x['rbe']:,.0f} | {100 * x['share']:.0f} | {x['len']} | {x['olives']} | {x['lw']} | {x['lrest']} | "
          f"{x['def0']:,.0f} | {x['dbuy']:,.0f} ({x['nbuy']}) | {x['board'] or '-'} |")
    p("")

    p("## 3. The strongest rush per round\n")
    p("| round | by | match | sender | sets | cost | RBE | dt | receiver lives | lost in W | lost rest | defence at t0 "
      "| bought in W | receiver board at t0 |")
    p("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in ROUNDS:
        ru = [x for x in rushes if x["r"] == r]
        if not ru:
            p(f"| {r} | - | none | | | | | | | | | | | |")
            continue
        for by, x in (("lives lost", max(ru, key=lambda x: (x["lw"], x["cost"]))),
                      ("cost", max(ru, key=lambda x: x["cost"]))):
            p(f"| {r} | {by} | {x['mid']} | {x['s']} | {x['sets']} | {x['cost']:,.0f} | {x['rbe']:,.0f} | {x['dt']} "
              f"| {x['olives']} | {x['lw']} | {x['lrest']} | {x['def0']:,.0f} | {x['dbuy']:,.0f} | "
              f"{x['board'] or '-'} |")
    p("")

    p("## 4. Unspent cash and income at a round's start (the budget a rush could have)\n")
    p("Over every sender-round. budget = cash at the start + income paid in the round. Saving: of the rushes in "
      "round r, how many came from a sender with no eco send in r-1; base: of all sender-rounds r, how many had "
      "no eco send in r-1.\n")
    p("| round | sender-rounds | cash median | cash p90 | income median | income p90 | budget median | budget p90 | "
      "rushes after no eco in r-1 | base: no eco in r-1 |")
    p("|---|---|---|---|---|---|---|---|---|---|")
    idx = {(x["mid"], x["s"], x["r"]): x for x in rows}
    for r in (3, 4, 5, 6):
        rr = [x for x in rows if x["r"] == r]
        ru = [x for x in rushes if x["r"] == r and x["ecoprev"] is not None]
        base = [x for x in rr if (x["mid"], x["s"], r - 1) in idx]
        nb = sum(idx[(x["mid"], x["s"], r - 1)]["neco"] == 0 for x in base)
        b = [x["cash"] + x["paid"] for x in rr]
        p(f"| {r} | {len(rr)} | {S.median([x['cash'] for x in rr]):,.0f} | {p90([x['cash'] for x in rr]):,.0f} | "
          f"{S.median([x['inc'] for x in rr]):,.0f} | {p90([x['inc'] for x in rr]):,.0f} | {S.median(b):,.0f} | "
          f"{p90(b):,.0f} | {sum(x['ecoprev'] == 0 for x in ru)} of {len(ru)} | {nb} of {len(base)} |")
    p("")

    p("## 5. Queue facts: the most of one set a sender got out in one round\n")
    p("most: the largest count of the set in one sender-round (match, seat). gap: the smallest tick gap between "
      "consecutive sends of the set in any sender-round; dense gap: the median gap inside the densest "
      f"{DENSE}-tick stretch of that set in the sender-round with the most.\n")
    p("| round | set | sender-rounds using it | most (match/seat) | smallest gap | dense gap |")
    p("|---|---|---|---|---|---|")
    for r in ROUNDS:
        per = defaultdict(list)
        for x in rows:
            if x["r"] == r:
                for k, ts in x["by_set"].items():
                    per[k].append((len(ts), x, ts))
        for k in sorted(per, key=lambda k: -max(c for c, _x, _t in per[k])):
            c, x, ts = max(per[k], key=lambda e: e[0])
            gaps = [b - a for _c, _x, t in per[k] for a, b in zip(t, t[1:])]
            _nd, st = dense(ts)
            dg = [b - a for a, b in zip(ts, ts[1:]) if st is not None and st <= a and b < st + DENSE]
            p(f"| {r} | {k} | {len(per[k])} | {c} ({x['mid']}/{x['s']}) | {min(gaps) if gaps else '-'} | "
              f"{S.median(dg) if dg else '-'} |")
    p("")

    p("## 6. Powers used with a rush (rounds 2-8)\n")
    sp = Counter(pw for x in rushes for pw in x["spow"])
    op = Counter(pw for x in rushes for pw in x["opow"])
    p(f"Rushes: {len(rushes)}; with a sender power {sum(bool(x['spow']) for x in rushes)}; with a receiver power in "
      f"W {sum(bool(x['opow']) for x in rushes)}.\n")
    p("| side | power | uses |")
    p("|---|---|---|")
    for side, c in (("sender", sp), ("receiver", op)):
        for k, v in c.most_common():
            p(f"| {side} | {k} | {v} |")
    if not sp and not op:
        p("| - | none | 0 |")
    p("\n## What the records do not show\n")
    p("- Which lives were taken by the sends and which by the round's own bloons: the `lives` timeline has no "
      "source per life lost; lost in W counts both.\n"
      "- Whether a burst was meant as eco or as a rush: in these rounds every set also raises income, so the split "
      "is the cost rule above, not the sender's intent.\n"
      "- The queue's limit itself: table 5 is what got out, not what was refused (refused clicks are not in "
      "`actions`).\n"
      "- Defence value is game-data prices of the recorded tiers: no placement discounts, no Village price "
      "changes, no damage done; bank balances and farm output are not in it.\n"
      "- Powers: the recorded loadouts hold powers outside the bot's (`BOT_POWERS`); the counts are what was "
      "pressed, not what each did.\n"
      "- Income paid in a round is integrated from `series` samples, not from the payout events.")
    return "\n".join(out)


def big_rows(recs, rounds=(3, 4), least=1000.0):
    """Every sender-round of ``rounds`` whose sends cost ``least`` or more: map, round, the sends in order (runs of one
    set), dt of the first and last send, dollars, sends in the last 300 ticks of the round before, the receiver's
    lives lost from the first send to the last + ``WIN``, and whether a send was camo, regrow, a Lead or MOAB class."""
    gds, out = {}, []
    for rec in recs:
        if not rec.get("sends_attributed", True):
            continue
        m = KF.Rec(rec, gds)
        gd = m.gd

        def cost(a):
            c = float(a.get("cost") or 0)
            if not is_moab_class(gd, a.get("bloon") or ""):
                c *= float(gd.rules.camo_cost_mod) if a.get("camo") else 1.0
                c *= float(gd.rules.regen_cost_mod) if a.get("regen") else 1.0
            return c

        for s in (0, 1):
            rst = {int(k): v for k, v in rec["round_state"][str(s)].items()}
            ss = m.sends(s, 0, 1 << 40)
            for r in rounds:
                rs = [a for a in ss if int(a.get("r") or 0) == r]
                c = sum(cost(a) for a in rs)
                if c < least or r not in rst:
                    continue
                runs = []
                for a in rs:
                    k = a["bloonset"] + " camo" * bool(a.get("camo")) + " regrow" * bool(a.get("regen"))
                    if runs and runs[-1][0] == k:
                        runs[-1][1] += 1
                    else:
                        runs.append([k, 1])
                t0, tl = int(rs[0]["tick"]), int(rs[-1]["tick"])
                before = sum(1 for a in ss if int(a.get("r") or 0) == r - 1 and int(a["tick"]) >= int(rst[r]["tick"]) - 300)
                out.append({"mid": rec["match_id"], "map": rec.get("map"), "s": s, "r": r, "cost": c, "n": len(rs),
                            "runs": ", ".join(f"{n}x {k}" for k, n in runs), "d0": int(rs[0].get("dt") or 0),
                            "d1": int(rs[-1].get("dt") or 0), "before": before, "lost": drop(m, 1 - s, t0, tl + WIN),
                            "sets": len({a["bloonset"] for a in rs}), "camo": any(a.get("camo") for a in rs),
                            "regrow": any(a.get("regen") for a in rs),
                            "lead": any(a.get("bloon") == "Lead" for a in rs),
                            "moab": any(is_moab_class(gd, a.get("bloon") or "") for a in rs)})
    return out


def refs(rounds=range(3, 21), least=1000.0) -> dict:
    """Per round of ``rounds``, the sender-rounds of :func:`big_rows` (every record): n, the median and p75 dollars,
    and the share with a camo, regrow, Lead or MOAB-class send."""
    by = defaultdict(list)
    for x in big_rows(load(), tuple(rounds), least):
        by[x["r"]].append(x)
    out = {}
    for r, xs in sorted(by.items()):
        c = sorted(x["cost"] for x in xs)
        out[r] = {"n": len(xs), "median": S.median(c), "p75": S.quantiles(c, n=4)[2] if len(c) > 1 else c[0],
                  **{k: sum(x[k] for x in xs) / len(xs) for k in ("camo", "regrow", "lead", "moab")}}
    return out


def refs_table(ref: dict) -> str:
    return "\n".join(["| round | n | median | p75 | camo | regrow | lead | MOAB class |", "|---|---|---|---|---|---|---|---|"]
                     + [f"| {r} | {v['n']} | ${v['median']:,.0f} | ${v['p75']:,.0f} | {v['camo']:.0%} | {v['regrow']:.0%} "
                        f"| {v['lead']:.0%} | {v['moab']:.0%} |" for r, v in sorted(ref.items())])


def big(recs, rounds=(3, 4), least=1000.0):
    """:func:`big_rows` printed, then the medians, all maps and snowy_castle."""
    out = big_rows(recs, rounds, least)
    for x in sorted(out, key=lambda x: -x["lost"]):
        print(f"{x['mid']} {x['map']} seat {x['s']} r{x['r']}: ${x['cost']:,.0f}, {x['n']} sends ({x['sets']} sets): "
              f"{x['runs']}; dt {x['d0']}-{x['d1']}; {x['before']} sends in the round before's last 300 ticks; "
              f"receiver lost {x['lost']}")
    from bloonsim.match.sends import unlock_round

    from ladder_lib.search import arena

    gd = arena()[0]
    for d in sorted(gd.sends, key=lambda d: float(d.cost)):
        if float(d.cost) > 0 and unlock_round(gd, d) <= max(rounds):
            dur = int(d.quantity) * float(d.interval) * 60
            print(f"set {d.name}: unlocked r{unlock_round(gd, d)}, ${float(d.cost):.0f}, {int(d.quantity)}x {d.bloon} "
                  f"(RBE {int(d.quantity) * bloon_rbe(d.bloon)[0]:.0f}), {dur:.0f} ticks a wave, "
                  f"${float(d.cost) / max(dur, 1e-9) * 60:.1f} a second through one queue")
    for name, xs in (("all maps", out), ("snowy_castle", [x for x in out if x["map"] == "snowy_castle"])):
        if xs:
            md = lambda k: S.median(x[k] for x in xs)  # noqa: E731
            print(f"{name}: n {len(xs)}, median ${md('cost'):,.0f}, {md('n')} sends, {md('sets')} sets, dt "
                  f"{md('d0')}-{md('d1')}, lives lost {md('lost')}; with 2+ sets {sum(x['sets'] > 1 for x in xs)}, "
                  f"started in the round before {sum(x['before'] > 0 for x in xs)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--big", action="store_true", help="the sender-rounds of --rounds with --least dollars of sends")
    ap.add_argument("--rounds", default="3,4")
    ap.add_argument("--least", type=float, default=1000.0)
    ap.add_argument("--refs", action="store_true", help="the per-round table of refs (rounds 3-20)")
    ap.add_argument("--seat", nargs=2, metavar=("MATCH", "SLOT"),
                    help="one seat's sends as script items: runs of one set, cut at a gap over BURST_GAP ticks")
    ap.add_argument("--build", nargs=2, metavar=("MATCH", "SLOT"),
                    help="one seat's placements and upgrades as script build items (upgrade: the tower's place order)")
    ap.add_argument("--loadouts", action="store_true", help="per record and seat: map, towers placed, result")
    a = ap.parse_args()
    if a.loadouts:
        for rec in load():
            m = KF.Rec(rec, {})
            for s in (0, 1):
                ts = sorted({x.get("tower_type") for x in m.of(s, 0, 1 << 40, ("PlaceTower",))} - {None})
                end = "won" if m.winner == s else "lost" if m.winner is not None else "-"
                print(rec["match_id"], s, rec.get("map"), end, m.round_at(s, m.end or 1 << 40)[0], " ".join(ts))
        raise SystemExit(0)
    if a.build:
        rec = next(r for r in load() if r["match_id"] == a.build[0])
        m, s, order = KF.Rec(rec, {}), int(a.build[1]), []
        for x in m.of(s, 0, 1 << 40, ("PlaceTower", "UpgradeTower")):
            r = m.round_at(s, int(x["tick"]))[0]
            if x["type"] == "PlaceTower":
                order.append(int(x["tower"]))
                print(json.dumps({"round": r, "place": x.get("tower_type")}) + ",")
            elif int(x["tower"]) in order and x.get("path") in (0, 1):
                print(json.dumps({"round": r, "upgrade": order.index(int(x["tower"])), "path": int(x["path"])}) + ",")
        raise SystemExit(0)
    if a.seat:
        rec = next(r for r in load() if r["match_id"] == a.seat[0])
        m, runs = KF.Rec(rec, {}), []
        for x in m.sends(int(a.seat[1]), 0, 1 << 40):
            k = (int(x.get("r") or 0), x["bloonset"], bool(x.get("camo")), bool(x.get("regen")))
            if runs and runs[-1][0] == k and int(x["tick"]) - runs[-1][3] <= KF.BURST_GAP:
                runs[-1][2] += 1
                runs[-1][3] = int(x["tick"])
            else:
                runs.append([k, int(x.get("dt") or 0), 1, int(x["tick"])])
        for (r, s, c, g), dt, n, _t in runs:
            print(json.dumps({"round": r, "at": dt, "send": s, "n": n, "camo": c, "regrow": g}) + ",")
        raise SystemExit(0)
    if a.refs:
        print(refs_table(refs()))
        raise SystemExit(0)
    if a.big:
        big(load(), tuple(int(x) for x in a.rounds.split(",")), a.least)
        raise SystemExit(0)
    text = tables(load())
    print(text)
    if a.out:
        Path(a.out).write_text(text + "\n")
