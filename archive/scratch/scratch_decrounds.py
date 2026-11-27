"""scratch_decrounds.py DEC_GZ: per round, our/their lives at first and last row, our cash min/max, act kinds, row notes."""
import gzip
import json
import sys
from collections import Counter, defaultdict

R = defaultdict(lambda: {"n": 0, "acts": Counter(), "cash": [], "me": [], "them": [], "tcash": [], "notes": Counter()})
for s in gzip.open(sys.argv[1], "rt"):
    d = json.loads(s)
    if d.get("type") != "plan":
        continue
    st = d["state"]
    r = R[st["round"]]
    r["n"] += 1
    r["cash"].append(st["me"]["cash"])
    r["me"].append(st["me"]["lives"])
    r["them"].append(st["them"]["lives"])
    r["tcash"].append(st["them"]["cash"])
    for a in d.get("acts", []):
        r["acts"][a if isinstance(a, str) else (a.get("kind") or a.get("type") or str(a)[:40])] += 1
    for n in d.get("notes", []):
        r["notes"][n[:90]] += 1
for k in sorted(R):
    r = R[k]
    print(f"r{k} rows {r['n']} me {r['me'][0]}->{r['me'][-1]} them {r['them'][0]}->{r['them'][-1]} cash {min(r['cash']):.0f}..{max(r['cash']):.0f} (end {r['cash'][-1]:.0f}) hiscash end {r['tcash'][-1]:.0f} acts {dict(r['acts'])}")
    for n, c in r["notes"].most_common(4):
        print(f"   note x{c}: {n}")
