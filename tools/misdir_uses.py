"""Cobra x/4 Misdirection uses in the pool records: match, player, tower, tick of every UseAbility on a CobraMonkey
(the ability is slot 7 of CobraMonkey x/4); with --lives, the lives lost per round (sim / record) of the rounds
LO..HI of a validity_seats.py --run file.

    misdir_uses.py
    misdir_uses.py --lives OUT.json[+OUT2.json ...] LO HI
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

if len(sys.argv) > 1 and sys.argv[1] == "--lives":
    lo, hi = int(sys.argv[3]), int(sys.argv[4])
    for fn in sys.argv[2].split("+"):
        for g in json.loads(Path(fn).read_text())["detail"]:
            for s in (0, 1):
                sim = {int(r[0]): (int(r[1]), int(r[2])) for r in g["rounds"][s]}
                rec = {int(r["r"]): (int(r["lives_end"]), int(r["lost"])) for r in g["record"][str(s)]["rounds"]}
                row = [f"r{k} {sim.get(k, ('-', '-'))[1]}/{rec.get(k, ('-', '-'))[1]}" for k in range(lo, hi + 1)]
                print(Path(fn).name, g["match_id"], "seat", s, "lost sim/record:", " ".join(row), "| end", g["end"])
    sys.exit(0)

import kill_facts as KF  # noqa: E402

recs, _missing = KF.load()
n = 0
for r in recs:
    b = {}
    for a in sorted(r["actions"], key=lambda a: int(a["tick"])):
        if a.get("tower") is None:
            continue
        key = (int(a.get("p", -1)), int(a["tower"]))
        if a.get("type") == "PlaceTower":
            b[key] = [a.get("tower_type"), 0, 0]
        elif a.get("type") == "UpgradeTower" and key in b and a.get("path") in (0, 1):
            b[key][1 + int(a["path"])] += 1
        elif a.get("type") == "UseAbility" and key in b and b[key][0] == "CobraMonkey":
            t = b[key]
            n += 1
            print(r["match_id"], r.get("map"), "p", key[0], "tower", key[1], f"{t[1]}/{t[2]}", "tick", a["tick"],
                  {k: v for k, v in a.items() if k not in ("type", "tick", "p", "tower")})
print(n, "Cobra ability uses in", len(recs), "records")
