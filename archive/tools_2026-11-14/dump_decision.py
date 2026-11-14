"""Round 10: one decision record of a decision log, raw: its top-level fields, the decision's P1 facts (in-flight row,
hold), the lines info without the row lists, the lab's notes and the root's search meta.

    python tools/dump_decision.py LOG --ticks 11394,11406 [--keys p1,lines]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    from bloonsim.decision_core.record import read

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("log")
    ap.add_argument("--ticks", required=True, help="decision ticks, comma-separated")
    ap.add_argument("--max-chars", type=int, default=6000)
    a = ap.parse_args(argv)
    want = {int(x) for x in a.ticks.split(",") if x.strip()}
    for r in read(a.log):
        if int(r.get("tick") or -1) not in want:
            continue
        d = dict(r.get("decision") or {})
        p1 = dict(d.get("p1") or {})
        ln = dict(p1.pop("lines", None) or {})
        for k in ("rows_full", "values"):
            if k in ln:
                ln[k] = f"<{len(ln[k])} entries>"
        top = {k: v for k, v in r.items() if k not in ("decision", "tables", "lab")}
        lab = r.get("lab") or {}
        print(f"\n== t{r.get('tick')}")
        print("record:", json.dumps(top, default=str)[: a.max_chars])
        print("decision:", json.dumps({k: v for k, v in d.items() if k != "p1"}, default=str)[: a.max_chars])
        print("p1:", json.dumps(p1, default=str)[: a.max_chars])
        print("lines:", json.dumps(ln, default=str)[: a.max_chars])
        print("lab:", json.dumps({k: v for k, v in lab.items() if k != "scheduler"}, default=str)[: a.max_chars])
        print("scheduler:", json.dumps(lab.get("scheduler") or {}, default=str)[: a.max_chars])
    return 0


if __name__ == "__main__":
    sys.exit(main())
