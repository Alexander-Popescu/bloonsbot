"""Build ``bloonsim/search/round_ticks.json`` and ``bloonsim/search/plan_timing.json`` from the ZOMG pro records
(2026-11-13: both were written by hand-run scripts of 2026-11-05 over all 320 / 285 records of every room; no builder
was kept).

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/build_timing_tables.py [--dataset DIR]
        [--group Arena/Default] [--dry-run]

Records: the league's records dataset (``league.paths.records_dir()``, default ``real_matches_v17``), the pro
selection (``propos.select_records(rooms="pro")``: room ``ZOMG`` exactly) of the ruleset groups ``--group``
(``dataset_tables.group_of``; '' = every group), a modified client's record left out.

* ``round_ticks.json`` (read by ``search.evaluate.round_ticks``): per round r the p50 over records of (start of round
  r + 1) - (start of round r), a round's start = the earliest of the two seats' recorded ``rounds[].start``; ``n``
  the records per round.
* ``plan_timing.json`` (read by ``search.horizon``): ``horizon_ticks`` = the pooled p50 (p25 / p75 beside it) of the
  gap between the starts of a seat's consecutive decision episodes. A decision is a recorded ``PlaceTower`` /
  ``UpgradeTower`` / ``SellTower`` / ``ActivatePower`` / ``WithdrawBank`` or a send that is not an eco send
  (``dataset_tables._is_eco_send``); decisions closer than ``dataset_tables.RUSH_GAP_TICKS`` (180) to the previous
  one are one episode. ``by_round`` the p50 per round bucket of the episode's start. ``payout_ticks``,
  ``horizon_max_ticks``, ``decision_period_ticks`` are kept from the file (rules and caps, not fitted);
  ``churn_ticks`` = the p50 rounded to the nearest 100 ticks (the spec's invariant (b) window).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ROUND_TICKS_OUT = ROOT / "bloonsim" / "search" / "round_ticks.json"
PLAN_TIMING_OUT = ROOT / "bloonsim" / "search" / "plan_timing.json"
DECISION_TYPES = ("PlaceTower", "UpgradeTower", "SellTower", "ActivatePower", "WithdrawBank")
BUCKETS = ((1, 10, "1-10"), (11, 20, "11-20"), (21, 10 ** 6, "21+"))


def _q(xs: list[float], q: float) -> int:
    s = sorted(xs)
    if not s:
        return 0
    return int(round(s[min(len(s) - 1, max(0, int(q * (len(s) - 1) + 0.5)))]))


def _bucket(r: int) -> str:
    for lo, hi, name in BUCKETS:
        if lo <= r <= hi:
            return name
    return BUCKETS[0][2]


def round_starts(rec: dict[str, Any]) -> dict[int, int]:
    """round -> the earliest recorded start of the two seats (record ticks)."""
    out: dict[int, int] = {}
    for r in rec.get("rounds") or []:
        st = [int(x) for x in (r.get("start") or []) if x is not None]
        if st and r.get("round") is not None:
            out[int(r["round"])] = min(st)
    return out


def episode_gaps(rec: dict[str, Any]) -> list[tuple[int, int]]:
    """(gap ticks, round of the episode's start) of both seats' consecutive decision episodes (module docstring)."""
    from bloonsim.trace import dataset_tables as DT

    ticks: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for a in rec.get("actions") or []:
        if a.get("type") in DECISION_TYPES and int(a.get("p", -1)) in (0, 1) and a.get("tick") is not None:
            ticks[int(a["p"])].append((int(a["tick"]), int(a.get("r") or 0)))
    for s in rec.get("sends") or []:
        if int(s.get("p", -1)) in (0, 1) and s.get("tick") is not None and not DT._is_eco_send(s):
            ticks[int(s["p"])].append((int(s["tick"]), int(s.get("r") or 0)))
    out = []
    for _p, ts in ticks.items():
        ts.sort()
        starts: list[tuple[int, int]] = []
        last = None
        for t, r in ts:
            if last is None or t - last > DT.RUSH_GAP_TICKS:
                starts.append((t, r))
            last = t
        out += [(b[0] - a[0], a[1]) for a, b in zip(starts, starts[1:])]
    return out


def main(argv: list[str] | None = None) -> int:
    from bloonsim.league import paths
    from bloonsim.players.pro import load_records
    from bloonsim.trace import dataset_tables as DT
    from bloonsim.trace import propos as PP

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=None, help="records dataset folder (default: the league's records dataset)")
    ap.add_argument("--group", default="Arena/Default",
                    help="ruleset groups (dataset_tables.group_of), comma list; '' = every group")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    ds = Path(a.dataset) if a.dataset else paths.records_dir()
    if ds is None or not (ds / "matches.jsonl").is_file():
        print(f"build_timing_tables: no records dataset ({ds})", file=sys.stderr)
        return 2
    recs = list(load_records(str(ds)).values())
    sel, _ = PP.select_records(recs, rooms="pro")
    groups = {g.strip() for g in str(a.group or "").split(",") if g.strip()}
    sel = [r for r in sel if (not groups or DT.group_of(r) in groups) and not DT.modified_client(r)]
    lens: dict[int, list[int]] = defaultdict(list)
    gaps: list[int] = []
    by_b: dict[str, list[int]] = defaultdict(list)
    for rec in sel:
        st = round_starts(rec)
        for r, t in st.items():
            if r + 1 in st and st[r + 1] > t:
                lens[r].append(st[r + 1] - t)
        for g, r in episode_gaps(rec):
            gaps.append(g)
            by_b[_bucket(max(1, r))].append(g)
    src = (f"{len(sel)} records of {ds.name} (room ZOMG, groups {sorted(groups) or 'all'}; "
           "tools/build_timing_tables.py)")
    rt = {"schema": "round_ticks/1", "source": src + ": matches.jsonl rounds[].start (min over slots)",
          "p50": {str(r): _q(v, 0.5) for r, v in sorted(lens.items())},
          "n": {str(r): len(v) for r, v in sorted(lens.items())}}
    old = json.loads(PLAN_TIMING_OUT.read_text(encoding="utf-8"))
    p50 = _q(gaps, 0.5)
    pt = {"schema": "plan_timing/1", "horizon_ticks": p50, "horizon_ticks_p25": _q(gaps, 0.25),
          "horizon_ticks_p75": _q(gaps, 0.75),
          "by_round": {name: _q(by_b[name], 0.5) for _lo, _hi, name in BUCKETS if by_b.get(name)},
          "payout_ticks": old.get("payout_ticks", 360), "horizon_max_ticks": old.get("horizon_max_ticks", 4800),
          "decision_period_ticks": old.get("decision_period_ticks", 60), "churn_ticks": int(round(p50 / 100.0) * 100),
          "note": (f"horizon_ticks = the pro p50 gap between the starts of a seat's consecutive decision episodes "
                   f"(purchases, sales, powers, withdrawals, non-eco sends; decisions within "
                   f"{DT.RUSH_GAP_TICKS} ticks are one episode), {len(gaps)} gaps of {src}; by_round the p50 per "
                   "round bucket of the episode's start (informational). payout_ticks = the income period; "
                   "horizon_max_ticks = econ.horizon_max_ticks (the cap); decision_period_ticks = the plan's re-plan "
                   "period; churn_ticks = the p50 rounded to 100 ticks (spec §5 (b)'s window).")}
    print(f"round_ticks: {len(sel)} records, rounds {len(lens)}; p50 r1-10 "
          f"{ {k: v for k, v in rt['p50'].items() if int(k) <= 10} }")
    print(f"plan_timing: {len(gaps)} gaps; p25 / p50 / p75 {pt['horizon_ticks_p25']} / {p50} / "
          f"{pt['horizon_ticks_p75']}; by_round {pt['by_round']}; churn {pt['churn_ticks']}")
    if a.dry_run:
        return 0
    ROUND_TICKS_OUT.write_text(json.dumps(rt, indent=1) + "\n", encoding="utf-8")
    PLAN_TIMING_OUT.write_text(json.dumps(pt, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {ROUND_TICKS_OUT} and {PLAN_TIMING_OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
