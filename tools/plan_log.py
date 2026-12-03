"""Print a game's decision log (the plan bot's ``plan/1`` records): per record the tick, what the bot issued, the
plan's next steps and what it weighed.

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/plan_log.py <log.jsonl.gz> [--acts]

``--acts``: only the records in which the bot issued something or weighed more than the hold fork.
"""

from __future__ import annotations

import argparse
import json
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
    ap.add_argument("--kills", action="store_true",
                    help="each kill: its start row, the sends made, how it ended; our lives and cash at round ends")
    ap.add_argument("--at", type=int, help="the kill rows of the thinks within 60 ticks of this tick")
    a = ap.parse_args(argv)
    if a.at is not None:  # the kill rows of the thinks within 60 ticks of a tick
        for r in iter_log(a.log):
            if r.get("type") == "plan" and abs(int(r["tick"]) - a.at) <= 60 and r.get("think") in (None, r["tick"]):
                for x in r.get("weighing") or ():
                    if x.startswith("send "):
                        print(f"t{r['tick']}: {x[:400]}")
        return 0
    if a.kills:
        return kills(iter_log(a.log), dead_tick(a.log))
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


def dead_tick(log: str) -> int | None:
    """The tick of his death from the game file of ``log`` (the log has no record after the game's last decision):
    a ladder game's ``<name>.ladder.json`` beside it (``end.opp_dead_tick``), a reacting game's row in
    ``../games.jsonl`` whose ``log`` is this file (``opp_dead_tick``); None: he did not die or no game file."""
    p = Path(log)
    lad = p.with_name(p.name.split(".jsonl")[0] + ".ladder.json")
    if lad.exists():
        return (json.loads(lad.read_text()).get("end") or {}).get("opp_dead_tick")
    games = p.parent.parent / "games.jsonl"
    for line in games.read_text().splitlines() if games.exists() else ():
        row = json.loads(line)
        if Path(row.get("log") or "").name == p.name:
            return row.get("opp_dead_tick")
    return None


def kills(recs, dead: int | None = None) -> int:
    """Per kill: the record of its start (the GUARANTEED KILL row), the bot's sends from then until it ended, the row
    that ended it (called off / succeeded), his death (``dead``: :func:`dead_tick`) or the game's end; then our lives
    and cash at each round's last record. "his lives" are his real lives (a log written before the player took the
    ladder's lives offset off shows them with the 100000 added)."""
    ends, k = {}, None
    for r in recs:
        if r.get("type") != "plan":
            continue
        st, w = r["state"], r.get("weighing") or ()
        ends[r["round"]] = f"r{r['round']} end (t{r['tick']}): lives {st['me']['lives']} cash {st['me']['cash']:.0f}"
        head = f"t{r['tick']} r{r['round']} lives {st['me']['lives']} cash {st['me']['cash']:.0f} his lives " \
               f"{st['them']['lives']}"
        for x in w:
            if k is not None and ("called off" in x or "has succeeded" in x) and r.get("think") in (None, r["tick"]):
                print(f"  {head}: {x} | sends made {k}")
                k = None
            if "GUARANTEED KILL" in x and x.startswith("send ") and r.get("think") in (None, r["tick"]):
                if k is not None:
                    print(f"  (the kill before: no end row) | sends made {k}")
                print(f"kill {head}: {x}")
                k = 0
        if k is not None:
            k += sum(x.startswith("SendBloons") for x in r.get("acts") or ())
    if k is not None:
        print(f"  {'the game ended first' if dead is None else f'he died at t{dead}'} | sends made {k}")
    for rnd in sorted(ends):
        print(ends[rnd])
    return 0


if __name__ == "__main__":
    sys.exit(main())
