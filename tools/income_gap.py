"""Income gap facts, bot against the recorded pro, per seat and round 4-14 of ladder games (``*.ladder.json`` under
the given dirs): income, farms/tiers, cash at the round's end (snaps), eco sends of the round (count, set, dollars,
income added; gd send table, plain price), the bot's idle cash (decision records: stretches > $700 for > 600 ticks,
the dollars held throughout = least cash - 700), why the bot's next economy item was not bought at the round's end
(the last decision record of the round: no item left / position not holding / cash short of its price / eco send
waiting), and the income that idle money buys at the round's cheapest unlocked eco set (dollars per +1 income).

    income_gap.py DIR [DIR ...]
"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import mismatch as MM  # noqa: E402
from bloonsim.live.declog import iter_log  # noqa: E402
from bloonsim.match.sends import unlock_round  # noqa: E402

ROUNDS = range(4, 15)


def sends(acts, rnd, gd):
    xs = [a for a in acts if a[2] == "SendBloons" and a[1] == rnd and a[6]]
    by = {s.name: s for s in gd.sends}
    c = Counter(a[3] for a in xs)
    cost = sum(float(by[a[3]].cost) for a in xs if a[3] in by)
    inc = sum(float(by[a[3]].income_change) for a in xs if a[3] in by)
    return c, cost, inc


def best_rate(gd, rnd):
    """(dollars per +1 income, set) of the cheapest eco set unlocked in round ``rnd`` (plain, no reducers)."""
    out = [(float(s.cost) / float(s.income_change), s.name) for s in gd.sends
           if float(s.income_change) > 0 and unlock_round(gd, s, 0) <= rnd]
    return min(out) if out else (None, None)


def main(dirs):
    from ladder_lib.search import arena

    gd = arena()[0]
    tot = defaultdict(float)
    per = defaultdict(list)
    for f in sorted(g for d in dirs for g in Path(d).rglob("*.ladder.json")):
        g = json.loads(f.read_text(encoding="utf-8"))
        log = Path(g["log"])
        recs = [r for r in iter_log(log) if r.get("type") == "plan"] if log.is_file() else []
        snaps = {int(k): v for k, v in (g.get("snaps") or {}).items()}
        plan_items = [s for s in ((g.get("plan") or {}).get("economy") or [])]
        print(f"\n### {g['fid']}\n\n| r | pro inc | pro farms/tiers | pro cash | pro eco sends ($, +inc) | bot inc "
              "| bot farms/tiers | bot cash | bot eco sends ($, +inc) | bot idle $ (>700, >600t) | why next eco item "
              "not bought | income the idle $ buys |\n|---|---|---|---|---|---|---|---|---|---|---|---|")
        for rnd in ROUNDS:
            s = snaps.get(rnd)
            if not s:
                continue
            b, o = s["bot"], s["opp"]
            pc, pcost, pinc = sends(g.get("pro_actions") or [], rnd, gd)
            bc, bcost, binc = sends(g.get("bot_actions") or [], rnd, gd)
            rr = [r for r in recs if r["round"] == rnd]
            idle, run = 0.0, []
            for r in rr + [{"tick": 10 ** 9, "state": {"me": {"cash": 0}}}]:
                c = r["state"]["me"]["cash"]
                if c > 700:
                    run.append(r)
                    continue
                if run and r["tick"] - run[0]["tick"] > 600 and r["tick"] < 10 ** 9 or (run and r["tick"] == 10 ** 9
                                                                                     and rr[-1]["tick"] - run[0]["tick"] > 600):
                    idle += min(x["state"]["me"]["cash"] for x in run) - 700
                run = []
            why = "-"
            if rr:
                last = rr[-1]
                items = [x.to_dict() if hasattr(x, "to_dict") else x for x in plan_items]
                on = MM.on_board(items, b) if items else []
                i = next((i for i in range(len(items)) if not on[i]), None)
                w = last.get("weighing") or []
                if i is None:
                    why = "no item left"
                elif w and "does not hold" in str(w[0]):
                    why = "not holding"
                else:
                    p = MM.item_price(items[i])
                    why = ("eco send waiting" if p is None else
                           f"cash {last['state']['me']['cash']:.0f} < {MM.item(items[i])} ${p:.0f}"
                           if p > last["state"]["me"]["cash"] else f"{MM.item(items[i])} ${p:.0f} affordable")
            rate, name = best_rate(gd, rnd)
            buys = f"+{idle / rate:.0f} ({name} ${rate:.0f}/inc)" if rate and idle else "-"
            print(f"| {rnd} | {o['income']:.0f} | {o['farms']}/{o['farm_tiers']} | {o['cash']:.0f} | "
                  f"{dict(pc) or '-'} ${pcost:,.0f} +{pinc:.0f} | {b['income']:.0f} | {b['farms']}/{b['farm_tiers']} | "
                  f"{b['cash']:.0f} | {dict(bc) or '-'} ${bcost:,.0f} +{binc:.0f} | {idle:,.0f} | {why} | {buys} |")
            per[rnd].append((b["income"], bcost, idle, why not in ("-", "no item left"), o["lives"]))
            tot["pro_inc"] += o["income"]
            tot["bot_inc"] += b["income"]
            tot["pro_eco$"] += pcost
            tot["bot_eco$"] += bcost
            tot["idle"] += idle
            tot["pro_farm"] += o["farm_rate"]
            tot["bot_farm"] += b["farm_rate"]
            tot["pro_def"] += o["def_value"]
            tot["bot_def"] += b["def_value"]
    print("\ntotals over seats and rounds:", {k: round(v) for k, v in tot.items()})
    med = lambda xs: sorted(xs)[len(xs) // 2]  # noqa: E731
    print("\n| r | seats | bot eco income (median) | bot eco sends $ (sum) | idle $ (sum) | eco item open at the end "
          "| pro lives (median) |\n|---|---|---|---|---|---|---|")
    for rnd, xs in sorted(per.items()):
        print(f"| {rnd} | {len(xs)} | {med([x[0] for x in xs]):.0f} | {sum(x[1] for x in xs):,.0f} | "
              f"{sum(x[2] for x in xs):,.0f} | {sum(x[3] for x in xs)} | {med([x[4] for x in xs])} |")


def sets() -> None:
    """``--sets``: per round 2-14 each unlocked set with positive income: price, income per send, dollars per +1,
    the ticks its wave holds the queue slot (quantity x interval)."""
    from bloonsim.constants import TICK_RATE_HZ
    from ladder_lib.search import arena

    gd = arena()[0]
    for rnd in range(2, 15):
        rows = sorted((float(s.cost) / float(s.income_change), -float(s.income_change), float(s.cost), s.name,
                       int(s.quantity) * float(s.interval) * TICK_RATE_HZ)
                      for s in gd.sends if float(s.income_change) > 0 and unlock_round(gd, s, 0) <= rnd)
        print(f"r{rnd}: " + "; ".join(f"{n} ${c:.0f} +{-i:g} ${r:.2f}/inc {w:.0f}t" for r, i, c, n, w in rows))


if __name__ == "__main__":
    sets() if sys.argv[1:] == ["--sets"] else main(sys.argv[1:])
