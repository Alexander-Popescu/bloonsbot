"""M3's offline check (``docs/league/DECISION_DESIGN_2026-11-13.md`` §6 M3): the stored ANSWER rows of decision logs
re-valued as lines **without the wealth part**: per row the lives part of ``V`` over the scenarios,
``sum_s w_s x LV(lives left in s)`` (``value.lives_value``, ``value.scenario_weights``): the natural fork
(``natural_lives_lost``) and every THREAT row of the record with a mass above 0 (``per_threat`` lives lost, the raw
fork leak; a THREAT row the answer has no reading of counts at its natural one). A dead reading is ``LV(0) = 0``.

    python tools/lives_check.py LOG [LOG ...] [--expect SUBSTR] [--timing equal|worst] [--templates]
                                [--all] [--limit N] [--from-tick T] [--to-tick T]

Per log: the decisions with at least two answer rows, how often the lives part prefers a row other than the hold,
and per printed decision (default: the decisions whose hold fails P1; ``--all``: every one) the row the lives part
prefers, its gain over the hold in dollars, its cost, the logged choice and its lives value, and with ``--expect``
the rank of the first row whose key contains SUBSTR (the pro's answer) when it is on the table. Masses: the
record's THREAT rows' ``p`` per horizon (``--templates``: the template rushes too; default the design's: not);
the rows left out by ``max_threats`` are not in a record (``p_drop`` 0 here). The log keeps the 20 best-ranked
ANSWER rows of a decision (``record.TOP_N``): a row outside them is not seen. No game is run.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _scen(rec: dict, templates: bool) -> dict:
    keys, p, h = [], {}, {}
    hz: list[str] = []
    for t in (rec.get("tables") or {}).get("threat") or ():
        if t.get("kind") != "threat":
            continue
        if not templates and str((t.get("plan") or {}).get("source")) == "template":
            continue
        pv = float(t.get("p") or 0.0)
        if pv <= 0.0:
            continue
        k = str(t["key"])
        keys.append(k)
        p[k] = pv
        h[k] = str(t.get("horizon"))
        if h[k] not in hz:
            hz.append(h[k])
    return {"keys": keys, "p": p, "h": h, "p_drop": {}, "horizons": hz}


def _lives_values(row: dict, lives0: int, scen: dict, rnd: int, timing: str,
                  hold: dict | None = None) -> tuple[float, float, int] | None:
    """(the lives part of V, the expected lives lost, the scenarios read at the hold's row) of one ANSWER row, None
    without a natural reading. A THREAT row the answer has no reading of counts at the hold's reading of it (the
    design's staging: wait's row there), else at the answer's natural one."""
    from bloonsim.decision_core import value as VAL

    nat = (row.get("natural_lives_lost") or {}).get("fork")
    if nat is None:
        return None
    per = row.get("per_threat") or {}
    hper = (hold or {}).get("per_threat") or {}
    lost = {VAL.NAT: float(nat)}
    est = 0
    for k in scen["keys"]:
        x = (per.get(k) or {}).get("lives_lost")
        if x is None:
            est += 1
            x = (hper.get(k) or {}).get("lives_lost")
        lost[k] = float(nat) if x is None else float(x)
    vals = {k: VAL.lives_value(max(0.0, lives0 - x), rnd) for k, x in lost.items()}
    w = VAL.scenario_weights(vals, scen, timing)
    return (sum(w[k] * vals[k] for k in w), sum(w[k] * lost[k] for k in w), est)


def check(path: str, a: argparse.Namespace) -> dict:
    from bloonsim.decision_core.record import read

    try:
        recs = read(path)
    except (EOFError, OSError, ValueError) as e:  # a log cut short (a game killed mid-write): not read
        print(f"== {Path(path).name}: unreadable ({type(e).__name__}: {e})")
        return {"unreadable": 1}
    n = differ = shown = idle = idle_tied = idle_all_dead = 0
    idle_at: list[int] = []
    exp_seen = exp_best = 0
    print(f"== {Path(path).name}: {len(recs)} records")
    for r in recs:
        rows = [x for x in (r.get("tables") or {}).get("answer") or () if x.get("kind") == "answer"]
        if len(rows) < 2:
            continue
        lives0 = int((r.get("lives") or [0])[0] or 0)
        if lives0 <= 0:
            continue
        rnd = int(r.get("round") or 1)
        scen = _scen(r, a.templates)
        hrow = next((x for x in rows if x.get("key") == "hold"), None)
        vals = []
        for x in rows:
            lv = _lives_values(x, lives0, scen, rnd, a.timing, hrow)
            if lv is not None:
                vals.append((lv[0], -float(x.get("priced_cost") or x.get("cost") or 0.0), x, lv[1], lv[2]))
        hold = next((v for v in vals if v[2].get("key") == "hold"), None)
        if hold is None or len(vals) < 2:
            continue
        n += 1
        vals.sort(key=lambda v: (-round(v[0], 6), 0 if v[2].get("key") == "hold" else 1, -v[1], str(v[2].get("key"))))
        best = vals[0]
        cls = None
        if best[2].get("key") != "hold" and best[0] > hold[0] + 1e-6:
            differ += 1
        elif not bool((r.get("hold") or {}).get("passes_p1", True)) and float(r.get("cash") or 0.0) >= a.idle_cash:
            idle += 1  # M4's class "cash idle to the death": the hold fails, the cash is there, the best is to wait
            cls = "worse"
            if len(idle_at) < 5:
                idle_at.append(int(r.get("tick") or 0))
            if all(abs(v[0] - hold[0]) <= 1e-6 for v in vals):
                idle_tied += 1  # every logged row reads the hold's lives (a dead fork for all, or none helps)
                cls = "tied"
            if hold[3] >= lives0 - 1e-9 and all(v[3] >= lives0 - 1e-9 for v in vals):
                idle_all_dead += 1
                cls = "all_dead"
        if a.idle:
            # item 14: the idle decisions only, with their class and the hold's and the best rows' readings
            if cls is None or (a.limit is not None and shown >= a.limit):
                continue
            shown += 1
            d = r.get("decision") or {}
            top = "; ".join(f"{v[2].get('key')} ${-v[1]:,.0f} E[lost] {v[3]:.1f}" for v in vals[:4])
            print(f"  IDLE[{cls}] t{r.get('tick')} r{rnd} lives {lives0} ${float(r.get('cash') or 0):,.0f} hold "
                  f"E[lost] {hold[3]:.1f} of {len(scen['keys'])} rushes | chosen {d.get('id')} ({d.get('how')}) | "
                  f"rows {len(vals)}: {top} | reason {str(d.get('reason'))[:160]}")
            continue
        ex = None
        if a.expect:
            ex = next(((i, v) for i, v in enumerate(vals) if a.expect in str(v[2].get("key"))), None)
            if ex is not None:
                exp_seen += 1
                exp_best += int(ex[0] == 0)
        fails = not bool((r.get("hold") or {}).get("passes_p1", True))
        tk = int(r.get("tick") or 0)
        if (a.from_tick is not None and tk < a.from_tick) or (a.to_tick is not None and tk > a.to_tick):
            continue
        if not (a.all or fails or ex is not None) or (a.limit is not None and shown >= a.limit):
            continue
        shown += 1
        d = r.get("decision") or {}
        cid = str(d.get("id") or "")
        cid = cid.split(":", 1)[1] if cid.split(":", 1)[0] in ("answer", "economy", "rush") and ":" in cid else cid
        ch = next((v for v in vals if v[2].get("key") == cid), None)
        print(f"  t{r.get('tick')} r{rnd} lives {lives0} ${float(r.get('cash') or 0):,.0f} hold pd "
              f"{float((r.get('hold') or {}).get('p_death_expected') or 0):.3f} E[lost] {hold[3]:.1f} | lives-best "
              f"{best[2].get('key')} +${best[0] - hold[0]:,.0f} (E[lost] {best[3]:.1f}, ${-best[1]:,.0f}) | chosen "
              f"{d.get('id')} " + ("-" if ch is None else f"+${ch[0] - hold[0]:,.0f}")
              + (f" | best has {best[4]} of {len(scen['keys'])} rushes at the hold's reading" if best[4] else "")
              + ("" if ex is None else f" | expect #{ex[0] + 1} {ex[1][2].get('key')} +${ex[1][0] - hold[0]:,.0f}"))
    out = {"decisions": n, "lives_best_not_hold": differ, "idle_failing_hold": idle, "idle_tied": idle_tied,
           "idle_all_dead": idle_all_dead, "idle_at": idle_at}
    if a.expect:
        out.update(expect_on_table=exp_seen, expect_lives_best=exp_best)
    print(f"  {out}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--expect", default=None, help="a substring of the pro's answer's row key")
    ap.add_argument("--timing", default="equal", choices=("equal", "worst"))
    ap.add_argument("--templates", action="store_true", help="count the template rushes as scenarios")
    ap.add_argument("--all", action="store_true", help="print every decision, not only those whose hold fails")
    ap.add_argument("--limit", type=int, default=None, help="print at most this many decisions per log")
    ap.add_argument("--idle-cash", type=float, default=500.0,
                    help="M4's count: decisions whose hold fails with at least this cash and the lives part prefers "
                         "the hold (idle_failing_hold)")
    ap.add_argument("--from-tick", type=int, default=None, help="print only decisions at or after this tick")
    ap.add_argument("--to-tick", type=int, default=None, help="print only decisions at or before this tick")
    ap.add_argument("--quiet", action="store_true", help="the totals only")
    ap.add_argument("--idle", action="store_true", help="print only the idle decisions (idle_failing_hold), with "
                                                        "their class (tied / all_dead / worse)")
    ap.add_argument("--every-log", type=int, default=1, help="read every N-th log of a directory")
    a = ap.parse_args(argv)
    paths: list[str] = []
    for p in a.paths:  # a directory: every decision log in it
        pp = Path(p)
        paths += sorted(str(x) for x in pp.glob("*.jsonl*"))[::max(1, a.every_log)] if pp.is_dir() else [p]
    a.paths = paths
    tot: dict[str, int] = {}
    if a.quiet:
        import contextlib
        import io

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            for p in a.paths:
                for k, v in check(p, a).items():
                    if isinstance(v, int):
                        tot[k] = tot.get(k, 0) + v
        print(f"total over {len(a.paths)} logs: {tot}")
        return 0
    for p in a.paths:
        for k, v in check(p, a).items():
            if isinstance(v, int):
                tot[k] = tot.get(k, 0) + v
    if len(a.paths) > 1:
        print(f"total over {len(a.paths)} logs: {tot}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
