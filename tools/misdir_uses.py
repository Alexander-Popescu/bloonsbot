"""Cobra x/4 Misdirection uses in the pool records: match, player, tower, tick of every UseAbility on a CobraMonkey
whose second path is at tier 4 at that tick (the ability is slot 7 of CobraMonkey x/4).

    misdir_uses.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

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
