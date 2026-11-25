"""What the recorded pros buy in rounds 1-6 and what it earns them: record fields only, no engine.

  opening_facts.py [--out FILE.md]

Reads every record of ``paths.PRO_RECORDS_DATASET`` (``matches.jsonl``), both seats; fields ``actions``, ``series``,
``rounds``, ``players``, ``result``. Prices from the game data (``reference.tower_value``). A seat's data stops at the
tick its opponent first activates a ``SabotagePower_*`` or ``BloonPower_*`` power (the cut).
"""
import argparse
import bisect
import json
import statistics as S
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bloonsim.league import paths  # noqa: E402
from bloonsim.league.reference import ECO_TOWERS, tower_value  # noqa: E402
from bloonsim.league.validity import _gd_of  # noqa: E402

ROUNDS = 6
FARMER = "MonkeyFarmer"  # the banana collector: counted neither as a farm nor as defence
CUT_POWERS = ("SabotagePower_", "BloonPower_")
MAX_R1_CASH = 10000.0  # a seat whose recorded cash exceeds this before round 2 is left out
NAMES = {"MonkeyApprentice": "App", "Bloonchipper": "Chip", "BananaFarm": "Farm", "MonkeyBank": "Bank",
         "MonkeyVillage": "Vill", "SuperMonkey": "Super", "SpikeFactory": "Spike", "GlueGunner": "Glue",
         "NinjaMonkey": "Ninja", "SniperMonkey": "Sniper", "BombTower": "Bomb", "IceTower": "Ice",
         "TackTower": "Tack", "DartMonkey": "Dart", "BoomerangThrower": "Boom", "MonkeyBuccaneer": "Bucc",
         "MonkeyAce": "Ace", "HeliPilot": "Heli", "MonkeyEngineer": "Eng", "MonkeyFarmer": "Farmer",
         "CobraMonkey": "Cobra", "MonkeySub": "Sub", "DartlingGun": "Dartling", "MortarTower": "Mortar"}
BOT = ("MonkeyApprentice", "Bloonchipper", "BananaFarm")


def nm(t):
    return NAMES.get(t, t)


def med(xs, f="{:,.0f}"):
    xs = [x for x in xs if x is not None]
    if not xs:
        return "-"
    return f"{f.format(S.median(xs))} ({f.format(min(xs))}-{f.format(max(xs))})"


def ftier(t):
    return max(t[1], t[2])


def seat(rec, s, gd):
    sell = float(gd.rules.sell_price_modifier)
    o = 1 - s
    acts = sorted(rec["actions"], key=lambda a: int(a["tick"]))
    cutp = next((a for a in acts if a.get("type") == "ActivatePower" and int(a.get("p", -1)) == o
                 and str(a.get("power", "")).startswith(CUT_POWERS)), None)
    cut = int(cutp["tick"]) if cutp else 1 << 40
    starts = {int(x["round"]): int(x["start"][s]) for x in rec["rounds"] if x["start"][s] is not None}
    ser = [(int(x[0]), float(x[1]), float(x[2]), x[3]) for x in rec["series"][str(s)]]
    stk = [x[0] for x in ser]
    lives0 = int(ser[0][3]) if ser and ser[0][3] is not None else None
    d = {"mid": rec["match_id"], "map": rec["map"], "s": s, "load": rec["players"][s]["towers"],
         "won": rec["result"].get("winner") == s, "cut": cutp and (int(cutp["tick"]), cutp["power"]),
         "buys": [], "sends": Counter(), "scost": Counter(), "end": {}, "board": {}, "lives0": lives0}
    board = {}
    first = None

    def snap(n):
        t = starts[n + 1] - 1
        if t >= cut:
            return False
        k = bisect.bisect_right(stk, t) - 1
        c, i, lv = (ser[k][1], ser[k][2], ser[k][3]) if k >= 0 else (None, None, None)
        d["end"][n] = {"cash": c, "inc": i, "lives": lv}
        b = [list(v) for v in board.values()]
        farms = [v for v in b if v[0] in ECO_TOWERS]
        d["board"][n] = {"farms": len(farms), "ftiers": sorted((f"{v[1]}{v[2]}" for v in farms), reverse=True),
                         "ftsum": sum(v[1] + v[2] for v in farms), "fmax": max((ftier(v) for v in farms), default=0),
                         "fsale": sum(tower_value(gd, *v) for v in farms) * sell,
                         "def": sum(tower_value(gd, *v) for v in b if v[0] not in ECO_TOWERS and v[0] != FARMER),
                         "ftop": [ftier(v) for v in farms]}
        return True

    n = 1
    for a in acts:
        t = int(a["tick"])
        while n <= ROUNDS and n + 1 in starts and t >= starts[n + 1]:
            if not snap(n):
                n = ROUNDS + 1
                break
            n += 1
        if n > ROUNDS or t >= cut:
            break
        if int(a.get("p", -1)) != s:
            continue
        typ = a.get("type")
        r = max(1, int(a.get("r") or 0))
        dt = int(a["tick"]) - starts.get(r, 0)
        if typ == "SendBloons":
            d["sends"][r] += 1
            d["scost"][r] += float(a.get("cost") or 0)
            if first is None and float(a.get("eco") or 0) > 0:
                first = "eco"
        elif typ == "PlaceTower":
            tt = a["tower_type"]
            board[int(a["tower"])] = [tt, 0, 0]
            d["buys"].append((r, dt, nm(tt), tower_value(gd, tt, 0, 0), a.get("cash_before"), tt, int(a["tower"]),
                              "place"))
            if first is None and tt != FARMER:
                first = "farm" if tt in ECO_TOWERS else "defence"
        elif typ == "UpgradeTower" and int(a["tower"]) in board and a.get("path") in (0, 1):
            v = board[int(a["tower"])]
            old = tower_value(gd, *v)
            v[1 + int(a["path"])] += 1
            d["buys"].append((r, dt, f"{nm(v[0])}{v[1]}/{v[2]}", tower_value(gd, *v) - old, a.get("cash_before"),
                              v[0], int(a["tower"]), "up"))
        elif typ == "SellTower" and int(a["tower"]) in board:
            v = board.pop(int(a["tower"]))
            d["buys"].append((r, dt, f"sell {nm(v[0])}{v[1]}/{v[2]}", -tower_value(gd, *v) * sell,
                              a.get("cash_before"), v[0], int(a["tower"]), "sell"))
    else:
        while n <= ROUNDS and n + 1 in starts and snap(n):
            n += 1
    d["first"] = first or "none"
    d["cut6"] = cut < starts.get(ROUNDS + 1, 1 << 40)
    places = [b for b in d["buys"] if b[7] == "place"]
    d["places"] = places
    ff = next((b for b in places if b[5] in ECO_TOWERS), None)
    fd = next((b for b in places if b[5] not in ECO_TOWERS and b[5] != FARMER), None)
    d["ffarm"], d["fdef"] = ff, fd
    d["farm_before_def"] = ff is not None and (fd is None or places.index(ff) < places.index(fd))
    return d


def load():
    recs = [json.loads(x) for x in open(paths.records_dir() / "matches.jsonl")]
    gds, out, dropped = {}, [], []
    for rec in recs:
        key = (rec.get("mode"), rec.get("ruleset"))
        if key not in gds:
            gds[key] = _gd_of(rec)
        for s in (0, 1):
            r2 = next((int(x["start"][s]) for x in rec["rounds"] if x["round"] == 2 and x["start"][s]), 1 << 40)
            cash = max((float(x[1]) for x in rec["series"][str(s)] if int(x[0]) < r2), default=0.0)
            why = ("modified client: " + "; ".join(rec["modified_client"][str(s)])
                   if rec["modified_client"].get(str(s)) else f"cash {cash:,.0f} before round 2" if cash > MAX_R1_CASH
                   else None)
            if why:
                dropped.append(f"{rec['match_id']}/{s} ({rec['ruleset']}: {why})")
            else:
                out.append(seat(rec, s, gds[key]))
    return recs, out, dropped


def ends(d, n, k):
    e = d["end"].get(n)
    return e[k] if e else None


def brd(d, n, k):
    e = d["board"].get(n)
    return e[k] if e else None


def first_tower(d):
    return next((b for b in d["places"] if b[5] != FARMER), None)


def first_name(d):
    f = first_tower(d)
    return f[2] if f else "-"


def lost(d, n):
    lv = ends(d, n, "lives")
    return None if lv is None or d["lives0"] is None else d["lives0"] - lv


def group_rows(p, groups):
    p("| group | seats | won | first farm round | first defence round | farms r3 | farm tiers (sum) r3 | income r3 | "
      "defence r3 | cash r3 | lives r3 | farms r6 | farm tiers (sum) r6 | income r6 | defence r6 | cash r6 | lives r6 "
      "| seats with r6 data |")
    p("|" + "---|" * 18)
    for name, g in groups:
        p(f"| {name} | {len(g)} | {sum(d['won'] for d in g)} | {med([d['ffarm'] and d['ffarm'][0] for d in g])} | "
          f"{med([d['fdef'] and d['fdef'][0] for d in g])} | "
          + " | ".join(f"{med([brd(d, n, 'farms') for d in g])} | {med([brd(d, n, 'ftsum') for d in g])} | "
                       f"{med([ends(d, n, 'inc') for d in g])} | {med([brd(d, n, 'def') for d in g])} | "
                       f"{med([ends(d, n, 'cash') for d in g])} | {med([ends(d, n, 'lives') for d in g])}"
                       for n in (3, 6))
          + f" | {sum(6 in d['end'] for d in g)} |")
    p("")


def tables(recs, seats, dropped):
    out = []
    p = out.append
    cut = [d for d in seats if d["cut"]]
    cut6 = [d for d in cut if d["cut6"]]
    p("# Opening facts of the recorded pro matches, rounds 1-6 (2026-11-25)\n")
    p(f"Records: every record of `{paths.PRO_RECORDS_DATASET}` ({len(recs)} matches, all room "
      f"{', '.join(sorted({r['room']['name'] for r in recs}))}, rulesets "
      f"{', '.join(f'{k} {v}' for k, v in Counter(r['ruleset'] for r in recs).most_common())}; {len(seats)} seats "
      "used). Written by `tools/opening_facts.py --out`. Record fields only (`actions`, `series`, `rounds`, "
      "`players`, `result`, `modified_client`); no engine. Ticks are record ticks (60 a second).\n")
    p("Cutoffs:\n")
    p(f"- Seats left out: a seat with a `modified_client` entry, or whose `series` cash exceeds "
      f"{MAX_R1_CASH:,.0f} before its round 2 start: {len(dropped)} ({'; '.join(dropped)}). Their opponents are "
      "kept.")
    p(f"- Opponent powers: a seat's data stops at the tick its opponent first activates a `SabotagePower_*` or "
      f"`BloonPower_*` power. {len(cut)} of {len(seats)} seats have such a tick; in {len(cut6)} of them it falls "
      f"before the end of round 6 (those seats have no round-end data from that round on; their purchases before "
      f"the tick are kept). Cut powers: "
      + ", ".join(f"{k} {v}" for k, v in Counter(d["cut"][1] for d in cut).most_common()) + ".")
    p("- A round's end: the tick before the seat's next round start (`rounds[].start[seat]`); cash, income and "
      "lives: the last `series` sample at or before it. Income is one eco payout (bananas not included). A round "
      "with no next round start has no end data.")
    p("- A purchase's round: the action's `r`; actions before round 1 (`r` 0) count as round 1 with negative ticks "
      "into it. Ticks into the round: the action tick minus that round's start.")
    p("- Prices: game-data prices of the record's ruleset (`reference.tower_value`): a placement is the base cost, "
      "an upgrade the tier's price; a sale is shown with minus its sale value (value x SellPriceModifier).")
    p("- Farm: `BananaFarm` or `MonkeyBank` (`reference.ECO_TOWERS`). `MonkeyFarmer` (the banana collector) counts "
      "as neither a farm nor defence. Defence cost: the game-data value of every other tower on the board. Farm "
      "sale value: farm values x SellPriceModifier. Farm tier: the higher of its two paths; 'farm tiers (sum)': "
      "both paths summed over all farms.")
    p("- Opening group (first purchase): the seat's first `PlaceTower` other than the Farmer, or its first send "
      "with eco > 0, whichever comes first: farm / defence / eco. 'none': neither before the cut or round 7.")
    p("- Sends: every `SendBloons` of the seat (all sends carry eco in these rulesets), count and `cost`.")
    p("- Medians are shown as median (min-max) over the seats with data.\n")

    # 1
    p("## 1. Per seat, rounds 1-6\n")
    p("Purchases: `round+ticks into round type price`; upgrades as `type p1/p2` after the upgrade. Sends: per round "
      "`count/cost`. Ends: per round `cash/income/lives`.\n")
    p("| match | seat | map | loadout | won | cut (tick, power) | purchases | sends r1..r6 | ends r1..r6 |")
    p("|---|---|---|---|---|---|---|---|---|")
    for d in seats:
        bs = " ".join(f"{b[0]}{b[1]:+d} {b[2]} {b[3]:,.0f};" for b in d["buys"])
        sn = " ".join(f"{d['sends'][r]}/{d['scost'][r]:,.0f}" for r in range(1, 7))
        en = " ".join(f"{e['cash']:,.0f}/{e['inc']:,.0f}/{e['lives']}" if (e := d["end"].get(r)) else "-"
                      for r in range(1, 7))
        p(f"| {d['mid']} | {d['s']} | {d['map']} | {' '.join(nm(t) for t in d['load'])} | {'W' if d['won'] else 'L'} "
          f"| {d['cut'] or '-'} | {bs} | {sn} | {en} |")
    p("")

    # 2
    p("## 2. Seats by opening shape\n")
    g = [(f"first: {k}", [d for d in seats if d["first"] == k]) for k in ("farm", "defence", "eco", "none")]
    g += [(f"first farm in round {k}", [d for d in seats if d["ffarm"] and d["ffarm"][0] == k]) for k in range(1, 7)]
    g += [("no farm by round 6", [d for d in seats if not d["ffarm"]])]
    g += [(f"first defence in round {k}", [d for d in seats if d["fdef"] and d["fdef"][0] == k]) for k in range(1, 7)]
    g += [(f"farms at r3 = {k}", [d for d in seats if brd(d, 3, "farms") == k]) for k in range(0, 4)]
    g += [("farms at r3 >= 4", [d for d in seats if (brd(d, 3, "farms") or 0) >= 4])]
    g += [(f"farms at r6 = {k}", [d for d in seats if brd(d, 6, "farms") == k]) for k in range(0, 4)]
    g += [("farms at r6 >= 4", [d for d in seats if (brd(d, 6, "farms") or 0) >= 4])]
    g += [("all seats", seats)]
    group_rows(p, g)

    # 3
    fl = [d for d in seats if "BananaFarm" in d["load"]]
    p("## 3. Seats whose loadout holds a Banana Farm\n")
    p(f"{len(fl)} seats. Bot loadout (App, Chip, Farm) exactly: "
      f"{sum(set(d['load']) == set(BOT) for d in seats)} seats.\n")
    g = [(f"first: {k}", [d for d in fl if d["first"] == k]) for k in ("farm", "defence", "eco", "none")]
    g += [(f"first farm in round {k}", [d for d in fl if d["ffarm"] and d["ffarm"][0] == k]) for k in range(1, 7)]
    g += [("no farm by round 6", [d for d in fl if not d["ffarm"]]), ("all Banana Farm seats", fl),
          ("seats without a Banana Farm", [d for d in seats if "BananaFarm" not in d["load"]])]
    group_rows(p, g)
    p("Seats with a Monkey Apprentice or a Bloon Chipper in the loadout: the first tower placed, and the first "
      "App / Chip placed with its upgrades in rounds 1-6 (`round+ticks`).\n")
    p("| match | seat | loadout | won | first placed | first App/Chip | its upgrades r1-6 |")
    p("|---|---|---|---|---|---|---|")
    ac = [d for d in seats if {"MonkeyApprentice", "Bloonchipper"} & set(d["load"])]
    for d in ac:
        f0 = first_tower(d)
        a = next((b for b in d["places"] if b[5] in BOT[:2]), None)
        ups = " ".join(f"{b[0]}{b[1]:+d} {b[2]}" for b in d["buys"] if a and b[7] == "up" and b[6] == a[6])
        p(f"| {d['mid']} | {d['s']} | {' '.join(nm(t) for t in d['load'])} | {'W' if d['won'] else 'L'} | "
          + (f"{f0[2]} {f0[0]}{f0[1]:+d}" if f0 else "-") + " | "
          + (f"{a[2]} {a[0]}{a[1]:+d}" if a else "-") + f" | {ups or '-'} |")
    p(f"\n{len(ac)} seats. First placed: "
      + ", ".join(f"{k} {v}" for k, v in Counter(first_name(d) for d in ac).most_common()) + ".\n")

    # 4
    p("## 4. First-farm timing\n")
    ff = [d for d in seats if d["ffarm"]]
    p("| first farm round | seats | ticks into the round | cash before it | farm before any defence | won |")
    p("|---|---|---|---|---|---|")
    for k in range(1, 7):
        x = [d for d in ff if d["ffarm"][0] == k]
        if x:
            p(f"| {k} | {len(x)} | {med([d['ffarm'][1] for d in x])} | {med([d['ffarm'][4] for d in x])} | "
              f"{sum(d['farm_before_def'] for d in x)} | {sum(d['won'] for d in x)} |")
    p("")
    fb = [d for d in seats if d["farm_before_def"]]
    db = [d for d in seats if not d["farm_before_def"]]
    p("| | seats | won | lives lost by end r2 | by end r3 | seats losing any by r3 | income r3 | farms r3 |")
    p("|---|---|---|---|---|---|---|---|")
    for name, x in (("farm before any defence", fb), ("defence first (or no farm)", db)):
        p(f"| {name} | {len(x)} | {sum(d['won'] for d in x)} | {med([lost(d, 2) for d in x])} | "
          f"{med([lost(d, 3) for d in x])} | {sum((lost(d, 3) or 0) > 0 for d in x)} | "
          f"{med([ends(d, 3, 'inc') for d in x])} | {med([brd(d, 3, 'farms') for d in x])} |")
    p(f"\nStarting lives: {Counter(d['lives0'] for d in seats).most_common()}.\n")

    # 5
    p("## 5. Farm shape at the end of round 6\n")
    p("one high: exactly one farm, at tier 2+; one low: one farm at tier 0-1; several low: 2+ farms, all at tier "
      "0-1; several with a high: 2+ "
      "farms, one or more at tier 2+; none: no farm.\n")
    p("| shape | seats | won | income r6 | farm sale value r6 | farms | defence r6 | cash r6 | lives r6 |")
    p("|---|---|---|---|---|---|---|---|---|")
    w6 = [d for d in seats if 6 in d["board"]]

    def shape(d):
        b = d["board"][6]
        if b["farms"] == 0:
            return "none"
        if b["farms"] == 1:
            return "one high" if b["fmax"] >= 2 else "one low"
        return "several with a high" if b["fmax"] >= 2 else "several low"
    for k in ("one high", "one low", "several low", "several with a high", "none"):
        x = [d for d in w6 if shape(d) == k]
        p(f"| {k} | {len(x)} | {sum(d['won'] for d in x)} | {med([ends(d, 6, 'inc') for d in x])} | "
          f"{med([brd(d, 6, 'fsale') for d in x])} | {med([brd(d, 6, 'farms') for d in x])} | "
          f"{med([brd(d, 6, 'def') for d in x])} | {med([ends(d, 6, 'cash') for d in x])} | "
          f"{med([ends(d, 6, 'lives') for d in x])} |")
    p(f"\n{len(w6)} of {len(seats)} seats have round-6 data.\n")

    # 6
    p("## 6. Per map (maps with 4+ seats)\n")
    p("| map | seats | first purchase (counts) | first farm round | farms r6 | farm tiers (sum) r6 | income r6 | "
      "defence r6 | lives r6 | first tower placed (most common) |")
    p("|---|---|---|---|---|---|---|---|---|---|")
    for m, c in sorted(Counter(d["map"] for d in seats).items(), key=lambda x: -x[1]):
        if c < 4:
            continue
        x = [d for d in seats if d["map"] == m]
        f0 = Counter(first_name(d) for d in x)
        p(f"| {m} | {c} | {', '.join(f'{k} {v}' for k, v in Counter(d['first'] for d in x).most_common())} | "
          f"{med([d['ffarm'] and d['ffarm'][0] for d in x])} | {med([brd(d, 6, 'farms') for d in x])} | "
          f"{med([brd(d, 6, 'ftsum') for d in x])} | {med([ends(d, 6, 'inc') for d in x])} | "
          f"{med([brd(d, 6, 'def') for d in x])} | {med([ends(d, 6, 'lives') for d in x])} | "
          f"{', '.join(f'{k} {v}' for k, v in f0.most_common(3))} |")
    p("")
    p("## What the records do not show\n")
    p("- Banana output: `series` income is the eco payout only; what the farms paid (bananas collected) is not in "
      "these tables.\n"
      "- Prices paid: game-data prices, not the price the seat paid (no Village or power discounts); farm sale "
      "values omit bank balances.\n"
      "- Which lives were lost to the round's bloons and which to sends: the record has no source per life.\n"
      "- The seat's own economy powers (Eco Boost and others) raise its income in these rounds; they are not "
      "removed.\n"
      "- Seats cut by an opponent power: their later rounds are missing, so the round-3 and round-6 columns hold "
      "only the seats whose opponent used no Sabotage / Bloon power by then (125 of 216 seats at round 6).\n"
      "- Why a pro bought what he did: only the order and timing are recorded.")
    return "\n".join(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args()
    recs, seats, dropped = load()
    text = tables(recs, seats, dropped)
    print(text)
    if a.out:
        Path(a.out).write_text(text + "\n")
