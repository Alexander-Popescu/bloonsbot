"""M2's offline check (``docs/league/DECISION_DESIGN_2026-11-13.md`` §6 M2): the line rows of a stored decision log
re-ordered by the evaluation's bound. No game.

    python tools/value_replay.py LOG [LOG ...] [--show N]

For every root whose line rows the log carries in full (``p1.lines.rows_full``, M2's logging): the wait row's value,
each option's bound (``value.upper_bound`` with ``value.dfw_max`` from the row's own fields: option kind, eco, farm
rate added, cost; the wait row's margin and lives), and

* at which fork count the root's best row (by ``value.line_row_value``) is read in the bound order (wait first = 1),
  against the cost-descending order (M1's per-group order, flattened);
* every row whose own value is above its bound (the bound is not admissible there: design A-MONO), with its kind.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def roots(path: Path) -> dict:
    from bloonsim.decision_core.record import read

    out: dict[int, dict] = {}
    for r in read(path):
        ln = ((r.get("decision") or {}).get("p1") or {}).get("lines") or {}
        for row in ln.get("rows_full") or ():
            out.setdefault(int(row["base_tick"]), {"round": int(row.get("round") or r.get("round") or 1),
                                                   "rows": {}})["rows"][row["key"]] = row
    return out


def main(argv: list[str] | None = None) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import value as V
    from bloonsim.decision_core.options import WAIT_KEY

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--show", type=int, default=15)
    a = ap.parse_args(argv)
    gd = load_game_data()
    p = V.ValueParams()
    n_roots = within = earlier = later = 0
    bad: list[str] = []
    lines: list[str] = []
    for lp in a.logs:
        for bt, rt in sorted(roots(Path(lp)).items()):
            rows, rnd = rt["rows"], rt["round"]
            wait = rows.get(WAIT_KEY)
            if wait is None:
                continue
            wv = V.line_row_value(wait, gd, rnd, p)
            if wv is None:
                continue
            # the lab's own value of a row when the row carries it (its params: the core's), else recomputed
            vals = {k: ({"V": float(r["V"])} if r.get("V") is not None else
                        V.line_row_value(r, gd, rnd, p, wait_round_ticks=wait.get("round_ticks")))
                    for k, r in rows.items()}
            vals = {k: v for k, v in vals.items() if v is not None}
            if wait.get("V") is not None:
                wv = {"V": float(wait["V"])}
            rtk = float(wait.get("round_ticks") or 0.0) or None
            span = max(0, int(wait.get("end_tick") or bt) - int(bt))
            ub = {}
            for k, r in rows.items():
                if k == WAIT_KEY:
                    continue
                dfw = V.dfw_max(eco=bool(r.get("eco")), cost=float(r.get("cost") or 0.0),
                                rate_added=float(r.get("rate_added") or 0.0), power=r.get("option") == "power",
                                rounds_left=span / rtk if rtk else 0.0, rnd=rnd, gd=gd, p=p)
                ub[k] = float(r["UB"]) if r.get("UB") is not None else V.upper_bound(
                    wait_d=float(wv["V"]), wait_lives=int(wait.get("lives") or 150),
                    root_lives=int(r.get("lives_root") or wait.get("lives_root") or 150),
                    adds_defence=not r.get("eco"), dfw=dfw, rnd=rnd, p=p)
                if k in vals and float(vals[k]["V"]) > ub[k] + 1.0:
                    bad.append(f"  t{bt} r{rnd} {k} ({r.get('option')}): V {vals[k]['V']:,.0f} > UB {ub[k]:,.0f}")
            if not vals:
                continue
            n_roots += 1
            best = max(vals, key=lambda k: vals[k]["V"])
            by_ub = [WAIT_KEY] + sorted(ub, key=lambda k: -ub[k])
            by_cost = [WAIT_KEY] + sorted(ub, key=lambda k: -float(rows[k].get("cost") or 0.0))
            pu, pc = by_ub.index(best) + 1, by_cost.index(best) + 1
            within += int(pu <= len(by_ub))
            earlier += int(pu < pc)
            later += int(pu > pc)
            if len(lines) < a.show:
                lines.append(f"  t{bt} r{rnd}: best {best} V {vals[best]['V']:,.0f} (wait {wv['V']:,.0f}); read at fork "
                             f"{pu} by bound, {pc} by cost (of {len(by_ub)})")
    print(f"roots {n_roots}: best read earlier by the bound than by cost in {earlier}, later in {later}")
    for ln in lines:
        print(ln)
    print(f"rows above their bound (not admissible): {len(bad)}")
    for ln in bad[:a.show]:
        print(ln)
    return 0


if __name__ == "__main__":
    sys.exit(main())
