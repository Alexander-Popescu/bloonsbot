"""scratch_netstores.py: income / farms by round per store, the bot's labels in late rounds (read only)."""
import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from ladder_lib.search import arena  # noqa: E402
from net_lib.env import ROUND_CAP, Env  # noqa: E402

env = Env(arena()[0])
moves = list(env.moves) if not callable(getattr(env, "name", None)) else [env.name(k) for k in range(len(env.moves))]
jf = env.tidx["BananaFarm"]
print("farm index", jf, "moves", len(moves))
NET = ROOT / "game_data" / "net"
RS = (5, 8, 10, 12, 15, 18, 20, 25)
farmish = {k for k, n in enumerate(moves) if n == "place_BananaFarm" or n.startswith("up_BananaFarm")}
print("farm moves", sorted(moves[k] for k in farmish))


def games(d):
    for f in sorted((NET / d).glob("g*[0-9].npz")):
        with np.load(f) as z:
            yield z["x"], z["y"], json.loads(str(z["meta"]))


def by_round(rows):
    out = []
    for r in RS:
        v = [v for rr, v in rows if rr == r]
        out.append(f"r{r} {np.mean(v):.0f}/{len(v)}" if v else f"r{r} -")
    return " ".join(out)


for d in ("copyA", "corr1", "corr2", "corrR_1", "corrR_2", "corrR_3", "corrR_4", "corrR_5"):
    if not (NET / d).is_dir():
        print(d, "missing")
        continue
    inc, inc_p, frm, frm_p, n15, ng = [], [], [], [], 0, 0
    lab10, lab15p = Counter(), Counter()
    for x, y, meta in games(d):
        ng += 1
        rnd = np.rint(x[:, 0] * ROUND_CAP).astype(int)
        passive = meta.get("opp") == "passive30"
        n15 += int((rnd >= 15).sum())
        for r in set(rnd.tolist()):
            sel = rnd == r
            i = float(np.mean(np.expm1(x[sel, 3] * 10.0)))
            fc = float(np.mean(x[sel, 8 + 4 * jf] * 10.0))
            inc.append((r, i)); frm.append((r, fc))
            if passive:
                inc_p.append((r, i)); frm_p.append((r, fc))
        if d == "corrR_4":
            for r, k in zip(rnd.tolist(), y.tolist()):
                if r >= 10:
                    lab10[moves[k]] += 1
                if r >= 15 and passive:
                    lab15p[moves[k]] += 1
    print(f"{d}: games {ng}, rows r15+ {n15}")
    print("  income all:", by_round(inc))
    print("  farms  all:", by_round(frm))
    if inc_p:
        print("  income passive:", by_round(inc_p))
        print("  farms  passive:", by_round(frm_p))
    for name, c in (("r10+ all", lab10), ("r15+ passive", lab15p)):
        if c:
            tot = sum(c.values())
            fm = sum(v for m, v in c.items() if m == "place_BananaFarm" or m.startswith("up_BananaFarm"))
            print(f"  labels {name}: {tot} rows, farm moves {fm} ({fm / tot:.1%}), wait {c['wait']} ({c['wait'] / tot:.1%}),"
                  f" top {c.most_common(8)}")
