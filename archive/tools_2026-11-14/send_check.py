"""M5's offline check (``docs/league/DECISION_DESIGN_2026-11-13.md`` §6 M5): the stored RUSH rows of decision logs
(their offence-lab branches: his lives lost, his forced spend, his death) re-valued as sends by the core's M5 reading
(``RuleCoreV2._rush_value``) against not sending: per decision the best send's gain over the hold, by round.

    python tools/send_check.py LOG|DIR [LOG|DIR ...] [--show N]

The gain of a send = our change (its price, the income per payout it adds over the rounds left to the horizon and
the value's tail, the farms it sells) + his lives lost beyond the hold at ``LV`` + 20 % of his forced spend beyond the
hold's; a branch in which he dies is counted at the gain of the lives he had (an old log has no wait row, so his
whole ``W`` is not known: kills are undervalued here, never over). Per round: decisions with RUSH rows, decisions
where a send's gain is above 0 (L would send instead of waiting, other options aside), the share of those whose best
send kills him in some branch, the logged choice. The log keeps the 20 best-ranked RUSH rows of a decision. No game
is run.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core.record import read
    from bloonsim.decision_core.rules import RuleCoreV2
    from bloonsim.decision_core import value as VAL

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--show", type=int, default=12, help="print this many decisions where a send gains")
    a = ap.parse_args(argv)
    gd = load_game_data()
    core = RuleCoreV2()
    vp = core.value_params()
    paths: list[str] = []
    for p in a.paths:
        pp = Path(p)
        paths += sorted(str(x) for x in pp.glob("*.jsonl*")) if pp.is_dir() else [p]
    by_round: dict[int, list[int]] = {}
    shown = 0
    for p in paths:
        try:
            recs = read(p)
        except (EOFError, OSError, ValueError) as e:
            print(f"{Path(p).name}: unreadable ({type(e).__name__})")
            continue
        for r in recs:
            rush = [x for x in (r.get("tables") or {}).get("rush") or () if x.get("kind") == "rush"]
            if not rush:
                continue
            rnd = int(r.get("round") or 0)
            bt = int(r.get("tick") or 0)
            # no wait row in an old log: the horizon is ten payouts from the decision, the margin 0 (gains only)
            wait = {"base_tick": bt, "end_tick": bt + int(VAL.payout_ticks(gd) * 10), "round_ticks": None}
            wv = {"D": 0.0, "W_me": 0.0}
            best = None
            for x in rush:
                rv = core._rush_value(x, wait, wv, gd, max(1, rnd), vp, None)
                if rv is None:
                    continue
                if best is None or rv["V"] > best[0]["V"]:
                    best = (rv, x)
            row = by_round.setdefault(rnd, [0, 0, 0])
            row[0] += 1
            if best is None or best[0]["V"] <= 0.0:
                continue
            row[1] += 1
            row[2] += int(best[0]["his_dead_w"] > 0.0)
            if shown < a.show:
                shown += 1
                d = r.get("decision") or {}
                print(f"  {Path(p).name[:60]} t{bt} r{rnd}: send {best[1]['key']} gain ${best[0]['V']:,.0f} "
                      f"(our change ${best[0]['d_me']:,.0f}, his death in {best[0]['his_dead_w']:.0%} of "
                      f"{best[0]['branches']} branches); logged {d.get('id')}")
    print("round: decisions with RUSH rows / a send gains / of those, kills in some branch")
    for rnd in sorted(by_round):
        n, g, k = by_round[rnd]
        print(f"  r{rnd}: {n} / {g} / {k}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
