"""Reference table of the recorded ZOMG-arena seats that play Banana Farm + Monkey Apprentice + Bloonchipper (FWC),
read from the records dataset (``paths.records_dir``: round_state, actions, sends; no simulator replay).

  reference_fwc.py            writes game_data/reference/fwc.json and prints the markdown tables

Per seat: map, won, final round, the fourth tower when the loadout has one (and whether it was placed); at round
starts ROUNDS (when the record has them): round_state cash / income / lives of both seats, the board rebuilt from the
seat's PlaceTower / UpgradeTower / SellTower actions (by placement ordinal) at the round-start tick: farms with
tiers, Apprentices and Chippers with tiers, defence value (``reference.board_value``: non-eco towers) and farm value
(``reference.tower_value``); its sends per round (bloonset x count, cost); its powers; at the first MOAB-class bloon
the opponent sends it, the board and the seat's buys in the next 20 s (1200 ticks); its first 8 buys.
"""
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bloonsim.league import paths  # noqa: E402
from bloonsim.league.reference import board_value, tower_value  # noqa: E402
from bloonsim.league.validity import _gd_of  # noqa: E402
from bloonsim.players import pro as P  # noqa: E402

FWC = {"BananaFarm", "MonkeyApprentice", "Bloonchipper"}
ROUNDS = (3, 5, 8, 10, 12, 15, 18, 20, 22, 25, 28, 30)
MOAB = ("Moab", "MOAB", "Bfb", "BFB", "Zomg", "ZOMG")
WIN20 = 1200  # 20 s at 60 ticks/s
OUT = ROOT / "game_data/reference/fwc.json"
DOC = ROOT / "docs/league/REFERENCE_FWC_2026-11-27.md"
SHORT = {"BananaFarm": "Farm", "MonkeyApprentice": "App", "Bloonchipper": "Chip"}
NOTES = """Source and definitions:
- Every number is read from the record (no simulator replay): `round_state` per seat at each round start (cash,
  income, lives; the record's own values), the board rebuilt from the seat's PlaceTower / UpgradeTower / SellTower
  actions up to the round-start tick, `sends` rows of the seat, ActivatePower actions.
- Tier `a/b` = path 1 / path 2 tier; "top tier" = the highest tier of either path. Defence value =
  `reference.board_value` (non-eco towers), farm value = `reference.tower_value` summed over farms.
- A seat counts as FWC when its loadout holds all three towers; the dataset has no FWC seat with a fourth tower.
  MonkeyFarmer (the banana collector) is listed under other towers.
- Won = `result.winner` is the seat; a seat that won by disconnect or surrender is a winner here.
- Kill = the winner's sends in the final round and the round before, when the match ended by lives.
- MOAB-class = the opponent's first send whose bloon is a MOAB / BFB / ZOMG; buys = the seat's Place / Upgrade /
  Sell actions in the next 1200 ticks (20 s at 60 ticks/s), dt in ticks.

Not read:
- natural (round) MOAB-class bloons: only sent ones are found.
- DUEKSOE/0 (volcano) ended by disconnect in round 1; its record shows Apprentice 5/2 at tick 93 (no round-start
  rows at round 3+); it is in the winners' seat list and missing from every round table.
- the bot's own matches (`game_data/live_sessions/*/traces/*.btrace`): humans.json lists 4 FWC opponents of the
  bot there (`live:*` below, ruleset FreePowerups_BoostsOnly, 3 of them with a fourth tower); their .btrace files
  are not read by this script.
- Few seats reach round 15+ (winners: 3 at round 15, 1 from round 20): rows past round 15 are single games."""


def board_at(acts, t):
    """{ordinal: [type, p1, p2]} after the seat's actions with tick <= t."""
    b = {}
    for a in acts:
        if int(a["tick"]) > t:
            break
        k, typ = a.get("tower"), a.get("type")
        if k is None:
            continue
        k = int(k)
        if typ == "PlaceTower":
            b[k] = [str(a.get("tower_type")), 0, 0]
        elif typ == "UpgradeTower" and k in b and a.get("path") in (0, 1):
            b[k][1 + int(a["path"])] += 1
        elif typ == "SellTower":
            b.pop(k, None)
    return b


def tiers(b, typ):
    return sorted((f"{v[1]}/{v[2]}" for v in b.values() if v[0] == typ), key=lambda s: (-max(map(int, s.split("/"))), s))


def top(b, typ):
    return max((max(v[1], v[2]) for v in b.values() if v[0] == typ), default=None)


def is_moab(bloon):
    return any(m in str(bloon) for m in MOAB)


def seat(rec, s, gd):
    off = int(rec.get("tick_offset") or 0)
    pl = rec["players"][s]
    towers = list(pl.get("towers") or ())
    acts = sorted((a for a in rec.get("actions") or () if int(a.get("p", -1)) == s), key=lambda a: int(a["tick"]))
    res = rec.get("result") or {}
    rs, ro = ((rec.get("round_state") or {}).get(str(x)) or {} for x in (s, 1 - s))
    placed = {str(a.get("tower_type")) for a in acts if a.get("type") == "PlaceTower"}
    extra = [t for t in towers if t not in FWC]
    out = {"seat": f"{rec['match_id']}/{s}", "map": rec.get("map"), "name": pl.get("name"), "rank": pl.get("rank"),
           "towers": towers, "fourth": extra[0] if extra else None,
           "fourth_placed": bool(extra) and extra[0] in placed, "placed_types": sorted(placed),
           "won": res.get("winner") is not None and int(res["winner"]) == s, "ended": res.get("ended"),
           "final_round": res.get("final_round"), "powers_loadout": pl.get("powers"), "rounds": {}}
    for r in ROUNDS:
        st, so = rs.get(str(r)), ro.get(str(r))
        if not st or st.get("tick") is None:
            continue
        b = board_at(acts, int(st["tick"]))
        farms = [v for v in b.values() if v[0] == "BananaFarm"]
        out["rounds"][r] = {
            "tick": int(st["tick"]), "cash": st.get("cash"), "income": st.get("income"), "lives": st.get("lives"),
            "opp_lives": (so or {}).get("lives"), "farms": len(farms), "farm_tiers": tiers(b, "BananaFarm"),
            "farm_value": round(sum(tower_value(gd, "BananaFarm", v[1], v[2]) for v in farms)),
            "app": sum(v[0] == "MonkeyApprentice" for v in b.values()), "app_tiers": tiers(b, "MonkeyApprentice"),
            "chip": sum(v[0] == "Bloonchipper" for v in b.values()), "chip_tiers": tiers(b, "Bloonchipper"),
            "other": sorted(f"{v[0]} {v[1]}/{v[2]}" for v in b.values() if v[0] not in FWC),
            "defence": round(board_value(gd, list(b.values()))), "top_farm": top(b, "BananaFarm"),
            "top_app": top(b, "MonkeyApprentice"), "top_chip": top(b, "Bloonchipper")}
    sends = [x for x in rec.get("sends") or () if int(x.get("p", -1)) == s]
    per = defaultdict(Counter)
    cost = Counter()
    for x in sends:
        per[int(x.get("r") or 0)][str(x.get("bloonset")) + ("+camo" if x.get("camo") else "") +
                                  ("+regen" if x.get("regen") else "")] += 1
        cost[int(x.get("r") or 0)] += float(x.get("cost") or 0)
    out["sends"] = {r: {"sets": dict(per[r]), "cost": round(cost[r])} for r in sorted(per)}
    fr = res.get("final_round")
    out["kill"] = ({"round": fr, "sends": {r: dict(per[r]) for r in (int(fr) - 1, int(fr)) if r in per},
                    "cost": round(cost.get(int(fr) - 1, 0) + cost.get(int(fr), 0))}
                   if out["won"] and res.get("ended") == "lives" and fr is not None else None)
    out["powers"] = [(a.get("r"), int(a["tick"]) - off, a.get("power")) for a in acts if a.get("type") == "ActivatePower"]
    mo = next((x for x in sorted(rec.get("sends") or (), key=lambda x: int(x["tick"]))
               if int(x.get("p", -1)) == 1 - s and is_moab(x.get("bloon"))), None)
    if mo:
        t = int(mo["tick"])
        b = board_at(acts, t)
        out["moab"] = {"round": mo.get("r"), "tick": t - off, "bloon": mo.get("bloon"), "bloonset": mo.get("bloonset"),
                       "board": sorted(f"{SHORT.get(v[0], v[0])} {v[1]}/{v[2]}" for v in b.values()),
                       "buys_20s": [(int(a["tick"]) - t, a.get("type"), str(a.get("tower_type") or
                                     (b.get(int(a["tower"]), ["?"])[0] if a.get("tower") is not None else "")),
                                     a.get("path")) for a in acts if t <= int(a["tick"]) <= t + WIN20
                                    and a.get("type") in ("PlaceTower", "UpgradeTower", "SellTower")]}
    else:
        out["moab"] = None
    op, b = [], {}
    for a in acts:
        if a.get("type") not in ("PlaceTower", "UpgradeTower"):
            continue
        k = int(a["tower"]) if a.get("tower") is not None else None
        if a["type"] == "PlaceTower":
            b[k] = [str(a.get("tower_type")), 0, 0, a.get("x"), a.get("y")]
        elif k in b and a.get("path") in (0, 1):
            b[k][1 + int(a["path"])] += 1
        else:
            continue
        v = b[k]
        op.append({"tower": SHORT.get(v[0], v[0]), "tier": f"{v[1]}/{v[2]}", "round": a.get("r"),
                   "tick": int(a["tick"]) - off, "x": round(float(v[3]), 1) if v[3] is not None else None,
                   "y": round(float(v[4]), 1) if v[4] is not None else None})
        if len(op) == 8:
            break
    out["opening"] = op
    return out


def stat(vals):
    v = [x for x in vals if x is not None]
    if not v:
        return "-"
    m = statistics.mean(v)
    return f"{m:.0f} ({min(v):.0f}-{max(v):.0f})" if m >= 20 else f"{m:.1f} ({min(v):.0f}-{max(v):.0f})"


def main():
    recs = P.load_records(str(paths.records_dir()))
    zomg = {m: r for m, r in recs.items() if ((r.get("room") or {}).get("name") or "").upper() == "ZOMG"}
    humans = json.loads((ROOT / "tools/league_lib/humans.json").read_text())["players"]
    hs = {p["name"] for p in humans}
    rows, near = [], []
    for m, rec in sorted(zomg.items()):
        gd = None
        for s in (0, 1):
            tw = set(rec["players"][s].get("towers") or ())
            if FWC <= tw:
                gd = gd or _gd_of(rec)
                x = seat(rec, s, gd)
                x["in_humans"] = x["seat"] in hs
                rows.append(x)
            elif "BananaFarm" in tw and len(tw) == 3 and len(tw & FWC) == 2:
                near.append((f"{m}/{s}", rec.get("map"), sorted(tw), (rec.get("result") or {}).get("winner") == s,
                             (rec.get("result") or {}).get("final_round")))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"rounds": ROUNDS, "seats": rows, "near": near}, indent=1, default=str))
    lines = []
    p = lines.append
    p(f"# FWC reference (Farm + Apprentice + Chipper), recorded ZOMG-arena seats\n\nMade by `tools/reference_fwc.py` "
      f"(per-seat numbers: `game_data/reference/fwc.json`).\n\n{NOTES}\n\n## Counts\n")
    p(f"- records in the records dataset {len(recs)}, ZOMG-room {len(zomg)} ({2 * len(zomg)} seats); "
      f"`tools/league_lib/humans.json` seats {len(humans)}")
    ex = [x for x in rows if not x["fourth"]]
    p(f"- FWC seats in the dataset {len(rows)}: exactly three towers {len(ex)}, with a fourth {len(rows) - len(ex)}; "
      f"won {sum(x['won'] for x in rows)}")
    have = {x["seat"] for x in rows}
    miss = [h for h in humans if FWC <= set(h["towers"]) and h["name"] not in have]
    p("- humans.json FWC seats not in the records dataset (not read): " + (", ".join(
        f"{h['name']} {h['map']} {'+'.join(SHORT.get(t, t) for t in h['towers'])} won {h['won']} r{h['last_round']}"
        for h in miss) or "none"))
    p("\n## Seats\n\n| seat | map | player | towers | 4th placed | won | ended | final round | in humans.json |\n|"
      + "---|" * 9)
    for x in rows:
        p(f"| {x['seat']} | {x['map']} | {x['name']} | {'+'.join(SHORT.get(t, t) for t in x['towers'])} | "
          f"{x['fourth_placed'] if x['fourth'] else '-'} | {x['won']} | {x['ended']} | {x['final_round']} | "
          f"{x['in_humans']} |")
    p("\n## Near loadouts (Farm + Apprentice or Chipper + one other)\n\n| seat | map | towers | won | final round |\n|"
      + "---|" * 5)
    for n in near:
        p(f"| {n[0]} | {n[1]} | {'+'.join(SHORT.get(t, t) for t in n[2])} | {n[3]} | {n[4]} |")
    keys = (("farms", "farms"), ("top_farm", "top farm tier"), ("farm_value", "farm value"), ("income", "income"),
            ("cash", "cash"), ("app", "Apprentices"), ("top_app", "top App tier"), ("chip", "Chippers"),
            ("top_chip", "top Chip tier"), ("defence", "defence value"), ("lives", "lives"),
            ("opp_lives", "opp lives"))
    for label, grp in (("winners", [x for x in rows if x["won"]]), ("losers", [x for x in rows if not x["won"]])):
        p(f"\n## By round start, {label} ({len(grp)} seats): mean (min-max)\n")
        p("| round | n | " + " | ".join(k[1] for k in keys) + " |\n|" + "---|" * (len(keys) + 2))
        for r in ROUNDS:
            have = [x["rounds"][r] for x in grp if r in x["rounds"]]
            if have:
                p(f"| {r} | {len(have)} | " + " | ".join(stat([h[k] for h in have]) for k, _ in keys) + " |")
    p("\n## Per seat boards (round: farms tiers | App tiers | Chip tiers | other | income | cash)\n")
    for x in rows:
        p(f"- {x['seat']} {x['map']} won {x['won']}:")
        for r, h in x["rounds"].items():
            if r in (10, 15, 20, 25, 30):
                p(f"  - r{r}: farms {h['farm_tiers']} | App {h['app_tiers']} | Chip {h['chip_tiers']} | "
                  f"{h['other']} | inc {h['income']} | cash {h['cash']}")
    p("\n## Sends (per round: bloonset x sends; cost), kill, powers\n")
    for x in rows:
        s = "; ".join(f"r{r}: " + ", ".join(f"{k} x{v}" for k, v in d["sets"].items()) + f" (${d['cost']})"
                      for r, d in x["sends"].items())
        p(f"- {x['seat']} won {x['won']}: {s or 'no sends'}")
        p(f"  - kill: {x['kill']}; powers: {x['powers'] or 'none'}")
    p("\n## First MOAB-class send against the seat: board, buys in the next 20 s (dt ticks, type, tower, path)\n")
    for x in rows:
        mo = x["moab"]
        p(f"- {x['seat']}: " + (f"r{mo['round']} t{mo['tick']} {mo['bloonset']} | board {mo['board']} | buys "
                                f"{mo['buys_20s'] or 'none'}" if mo else "no MOAB-class send against it"))
    p("\n## Opening: first 8 buys (tower tier r round t tick (x,y))\n")
    for x in rows:
        p(f"- {x['seat']} {x['map']}: " + ", ".join(
            f"{o['tower']} {o['tier']} r{o['round']} t{o['tick']} ({o['x']},{o['y']})" for o in x["opening"]))
    DOC.write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:12]))


if __name__ == "__main__":
    main()
