"""Print a game's decision log (the plan bot's ``plan/1`` records): per record the tick, what the bot issued, the
plan's next steps and what it weighed.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/plan_log.py <log.jsonl.gz> [--acts]

``--acts``: only the records in which the bot issued something or weighed more than the hold fork.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))


def main(argv: list[str] | None = None) -> int:
    from bloonsim.live.declog import iter_log

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("log")
    ap.add_argument("--acts", action="store_true")
    ap.add_argument("--brief", action="store_true", help="--acts without the queue and the kill rows, a line a record")
    a = ap.parse_args(argv)
    for r in iter_log(a.log):
        w = [x for x in r.get("weighing") or () if not (a.brief and x.startswith("send "))]
        if r.get("type") != "plan" or ((a.acts or a.brief) and not r.get("acts") and len(w) < 2):
            continue
        st = r["state"]
        head = f"t{r['tick']} r{r['round']} cash {st['me']['cash']:.0f} lives {st['me']['lives']}" + (
            f" (rows of the think at t{r['think']})" if r.get("think") not in (None, r["tick"]) else "")
        if a.brief:
            acts = [x.split("(")[0] + " " + ",".join(v.split("=")[1] for v in x.split("(")[1].split(", ")[:3])
                    for x in r.get("acts") or ()]
            print(head + (" | " + "; ".join(acts) if acts else "") + "".join(f"\n  {x}" for x in w[:1] if not acts or len(w) > 1)
                  + "".join(f"\n  {x}" for x in w[1:]))
            continue
        print(head + "".join(f"\n  issued: {x}" for x in r.get("acts") or ())
              + "".join(f"\n  queue: {x}" for x in r.get("queue") or ())
              + "".join(f"\n  weighing: {x}" for x in w))
    return 0


if __name__ == "__main__":
    sys.exit(main())
