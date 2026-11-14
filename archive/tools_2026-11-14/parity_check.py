"""Follow-up item 6 (reaction parity): at the roots where L chose the wait line, the lives the wait line's forks
predicted lost to the horizon (its natural row, and the scenario mixture's expected lives lost) against the lives the
bot lost in the match over the same ticks. No game.

    python tools/parity_check.py LOG [--show N] [--tol LIVES]

Per root (the first decision that chose wait on it): the natural row's ``lives_lost`` and ``end_tick``; the mixture's
``E[lost]`` (wait's ``e_lives_lost`` in the lines block); the bot's lives at the root decision and at the last
decision at or before the row's end tick (the log's ``lives``). A root whose match lives fell by more than ``tol``
beyond the natural row's prediction (or by less) is listed, with whether a send of his was replayed (his stream) and
the reaction's arming (``rearms`` when logged).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    from bloonsim.decision_core.options import WAIT_KEY
    from bloonsim.decision_core.record import read

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("log")
    ap.add_argument("--show", type=int, default=15)
    ap.add_argument("--tol", type=int, default=2)
    ap.add_argument("--holds", action="store_true", help="also the roots L held on (reading, saving)")
    a = ap.parse_args(argv)
    recs = [r for r in read(Path(a.log))]
    ticks = [(int(r.get("tick") or 0), (r.get("lives") or [None])[0]) for r in recs]
    rows_by_root: dict[int, dict] = {}
    for r in recs:
        ln = ((r.get("decision") or {}).get("p1") or {}).get("lines") or {}
        for row in ln.get("rows_full") or ():
            if row.get("key") == WAIT_KEY:
                rows_by_root[int(row["base_tick"])] = row
    seen: set[int] = set()
    out = []
    for r in recs:
        ln = ((r.get("decision") or {}).get("p1") or {}).get("lines") or {}
        held = (r.get("decision") or {}).get("kind") == "hold"
        if not (ln.get("chosen") == WAIT_KEY or (held and a.holds)) or ln.get("root") is None:
            continue
        root = int(ln["root"])
        if root in seen or root not in rows_by_root:
            continue
        seen.add(root)
        w = rows_by_root[root]
        if w.get("refused") or w.get("end_tick") is None:
            continue
        end = int(w["end_tick"])
        if end > ticks[-1][0]:
            continue  # the match ended before the row's horizon
        l0 = int(w.get("lives_root")) if w.get("lives_root") is not None else next(
            (lv for t, lv in ticks if t >= root and lv is not None), None)
        l1 = None
        for t, lv in ticks:
            if t <= end and lv is not None:
                l1 = lv
        if l0 is None or l1 is None:
            continue
        lost = int(l0) - int(l1)
        pred = int(w.get("lives_lost") or 0)
        ev = next((x for x in ln.get("values") or () if x.get("key") == WAIT_KEY), {})
        acted = sum(1 for q in recs if root < int(q.get("tick") or 0) <= end
                    and ((q.get("decision") or {}).get("kind") or "hold") != "hold")
        out.append({"root": root, "tick": int(r.get("tick") or 0), "end": end, "pred_nat": pred,
                    "pred_mix": ev.get("e_lives_lost"), "lost": lost, "acted": acted,
                    "stream": ((ln.get("search") or {}).get("his_stream") or {}).get("sends")})
    for name, grp in (("all", out), ("the bot acted on nothing to the horizon", [x for x in out if not x["acted"]])):
        bad = [x for x in grp if abs(x["lost"] - x["pred_nat"]) > a.tol]
        mae = sum(abs(x["lost"] - x["pred_nat"]) for x in grp) / max(1, len(grp))
        print(f"{name}: roots {len(grp)}; |lost - predicted (natural row)| mean {mae:.2f} lives; above {a.tol}: "
              f"{len(bad)}; lives lost in the match {sum(x['lost'] for x in grp)}, predicted "
              f"{sum(x['pred_nat'] for x in grp)}")
        for x in bad[:a.show]:
            print(f"  root t{x['root']} (decided t{x['tick']}) to t{x['end']}: lost {x['lost']} vs predicted "
                  f"{x['pred_nat']} natural / {x['pred_mix']} mixture; decisions acting in between {x['acted']}; "
                  f"his stream sends {x['stream']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
