"""The ledger rows still open: every row of docs/simulator/ida/ledger.tsv whose status is modelled-unverified or
not-modelled, grouped by class (address, name, size, status, note), then the four status totals.

    ledger_open.py                 print the open rows and the totals
    ledger_open.py --apply FILE    first set rows from FILE: one row per line, tab-separated
                                   `address  status  note  [sim_py  [sim_cpp]]` (an empty sim field keeps the row's)
"""
import sys
from collections import Counter, defaultdict
from pathlib import Path

LEDGER = Path(__file__).resolve().parent.parent / "docs/simulator/ida/ledger.tsv"
OPEN = ("modelled-unverified", "not-modelled")
STATUSES = ("verified", "modelled-unverified", "not-modelled", "not-gameplay")


def main():
    lines = LEDGER.read_text().splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]
    if "--apply" in sys.argv:
        by_addr = {r["address"]: r for r in rows}
        for ln in Path(sys.argv[sys.argv.index("--apply") + 1]).read_text().splitlines():
            if not ln.strip():
                continue
            f = ln.split("\t")
            r = by_addr[f[0]]
            assert f[1] in STATUSES, f
            r["status"], r["note"] = f[1], f[2]
            if len(f) > 3 and f[3]:
                r["sim_py"] = f[3]
            if len(f) > 4 and f[4]:
                r["sim_cpp"] = f[4]
        LEDGER.write_text("\n".join(["\t".join(head)] + ["\t".join(r[k] for k in head) for r in rows]) + "\n")
    n, b = Counter(), Counter()
    by_class = defaultdict(list)
    for r in rows:
        n[r["status"]] += 1
        b[r["status"]] += int(r["size"])
        if r["status"] in OPEN:
            by_class[r["class"]].append(r)
    for cls in sorted(by_class):
        print(f"## {cls}")
        for r in sorted(by_class[cls], key=lambda r: int(r["address"], 16)):
            print(f"{r['address']}\t{r['method']}\t{r['size']}\t{r['status']}\t{r['note']}")
    print()
    print("| status | functions | bytes |")
    print("|---|---:|---:|")
    for s in STATUSES:
        print(f"| {s} | {n[s]} | {b[s]} |")
    print(f"| all | {sum(n.values())} | {sum(b.values())} |")


if __name__ == "__main__":
    main()
