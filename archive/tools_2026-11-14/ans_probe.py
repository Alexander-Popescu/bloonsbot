"""Probe of a ``tables/1`` decision log for the answer-order briefs (B1 / B2 / B5 of
``docs/league/LOSS_READING_2026-11-13_TAKEOVER.md`` §7.5): per decision the hold's verdict, the ANSWER rows in the
table (all, and those read on the hold's root), the dearest row landed on the current root (``lab.defence``), the B2
promotion, and the decision; then a summary.

    python tools/ans_probe.py LOG [--all]

``--all``: every decision line (default: the decisions that are not R5 / plain holds, plus every 10th).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    from bloonsim.decision_core.record import read

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)
    rows = read(a.path)
    pass_counts: list[int] = []
    pass_same: list[int] = []
    first_fail = None
    dearest_after = (0.0, None, None)
    picks: list[str] = []
    for i, r in enumerate(rows):
        d = r.get("decision") or {}
        hold = r.get("hold") or {}
        tabs = r.get("tables") or {}
        n_ans = int((tabs.get("counts") or {}).get("answer") or 0)
        hb = hold.get("base_tick")
        same = [x for x in tabs.get("answer") or () if x.get("key") != "hold" and x.get("base_tick") == hb]
        p1 = d.get("p1") or {}
        passes = p1.get("hold_passes")
        if passes is None and hold:
            passes = bool(hold.get("passes_p1"))
        dfn = ((r.get("lab") or {}).get("defence") or {})
        dl = dfn.get("dearest_landed")
        if passes:
            pass_counts.append(n_ans)
            pass_same.append(len(same))
        elif hold:
            if first_fail is None:
                first_fail = r.get("tick")
            if dl and float(dl[0]) > dearest_after[0]:
                dearest_after = (float(dl[0]), dl[1], r.get("tick"))
        how = d.get("how")
        if how in ("p1", "lethal", "r3"):
            picks.append(f"t{r.get('tick')} {how} {d.get('id')} ${d.get('cost')}")
        show = a.all or how not in ("r5", "hold", None) or i % 10 == 0
        if show:
            lives = r.get("lives") or [None, None]
            b2 = dfn.get("b2") or {}
            print(f"t{r.get('tick')} ${r.get('cash')} lives {lives[0]} | hold t{hb} passes {passes} "
                  f"pd {hold.get('p_death_expected')} leak {p1.get('hold_expected_leak')} | answer rows {n_ans} "
                  f"(hold root, top 20: {len(same)}) landed {dfn.get('answers_landed')} dearest {dl} "
                  f"promoted {dfn.get('promoted')} b2 due {b2.get('due')} | {how} {d.get('id')} ${d.get('cost')} "
                  f"older {p1.get('older_root_rows')} dropped {p1.get('leak_dropped')}")
    last = rows[-1] if rows else {}
    print("---")
    print(f"decisions {len(rows)}; last t{last.get('tick')} lives {last.get('lives')} cash {last.get('cash')}")
    if pass_counts:
        print(f"while the hold passed: answer rows in the table min {min(pass_counts)} mean "
              f"{sum(pass_counts) / len(pass_counts):.1f} max {max(pass_counts)}; on the hold's root (top 20) mean "
              f"{sum(pass_same) / len(pass_same):.1f} ({len(pass_counts)} decisions)")
    print(f"first failing hold t{first_fail}; dearest row landed after it ${dearest_after[0]:,.0f} "
          f"{dearest_after[1]} (seen t{dearest_after[2]})")
    print("R2 / lethal / R3 picks:")
    for p in picks:
        print("  " + p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
