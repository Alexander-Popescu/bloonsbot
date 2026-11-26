"""Tower use over the pool's records: per tower type, the seats that place it and the highest tiers reached.

    tower_use.py

Reads the pool records as ``kill_facts.load``; a tower's tiers are counted from its own UpgradeTower actions.
"""
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import kill_facts as KF  # noqa: E402

recs, missing = KF.load()
seats = defaultdict(set)
tiers = defaultdict(lambda: defaultdict(int))
for r in recs:
    b = {}
    for a in sorted(r["actions"], key=lambda a: int(a["tick"])):
        if a.get("tower") is None:
            continue
        key = (int(a.get("p", -1)), int(a["tower"]))
        if a.get("type") == "PlaceTower":
            b[key] = [a.get("tower_type"), 0, 0]
            seats[a.get("tower_type")].add((r["match_id"], key[0]))
        elif a.get("type") == "UpgradeTower" and key in b and a.get("path") in (0, 1):
            b[key][1 + int(a["path"])] += 1
            t = b[key]
            tiers[t[0]][f"{t[1]}/{t[2]}"] += 0
    for t in b.values():
        tiers[t[0]][f"{t[1]}/{t[2]}"] += 1
print(f"{len(recs)} records, {len(missing)} missing")
print("| tower | seats | final tiers (count) |\n|---|---|---|")
for name in sorted(seats, key=lambda n: -len(seats[n])):
    tops = sorted(((k, v) for k, v in tiers[name].items() if v), key=lambda kv: (-sum(map(int, kv[0].split("/"))), kv[0]))
    print(f"| {name} | {len(seats[name])} | " + ", ".join(f"{k} ({v})" for k, v in tops[:6]) + " |")
