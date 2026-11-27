"""scratch: farm buys / tiers / eco targets over all stored plans (not committed)."""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "bloonsim/decision_core/plans"
nb, top, eco_max, neco, nsteps, rounds, dkinds = Counter(), Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
n = 0
for f in sorted(D.glob("*.json")):
    doc = json.loads(f.read_text())
    for side in ("left", "right"):
        s = doc.get(side)
        if not s:
            continue
        n += 1
        ec = s.get("economy") or []
        farms = [x for x in ec if x.get("kind") == "buy" and x.get("tower") == "BananaFarm"]
        nb[len(farms)] += 1
        tiers = {}
        for x in ec:
            if x.get("kind") == "upgrade" and x.get("tower") == "BananaFarm":
                k = tuple(x["spot"])
                tiers.setdefault(k, [0, 0])[int(x["path"])] = max(tiers.setdefault(k, [0, 0])[int(x["path"])], int(x["tier"]))
        top[tuple(sorted((f"{a}/{b}" for a, b in tiers.values()), reverse=True))] += 1
        e = [float(x["income"]) for x in ec if x.get("kind") == "eco"]
        eco_max[max(e) if e else None] += 1
        neco[len(e)] += 1
        nsteps[len(ec)] += 1
        for x in s.get("defence") or []:
            dkinds[(x.get("tower"), x.get("kind"), x.get("tier"))] += 1
            if "round" in x:
                rounds[x["round"]] += 1
        for x in ec:
            for k in x:
                if k not in ("kind", "tower", "spot", "path", "tier", "what", "income"):
                    print("extra key", f.name, k)
print("plan sides", n)
print("farm buys per side", sorted(nb.items()))
print("farm tiers reached", top.most_common())
print("highest eco target", sorted(eco_max.items(), key=str))
print("eco steps per side", sorted(neco.items()))
print("economy steps per side", sorted(nsteps.items()))
print("defence steps (tower, kind, tier)", dkinds.most_common(12))
print("defence step rounds", sorted(rounds.items()))
