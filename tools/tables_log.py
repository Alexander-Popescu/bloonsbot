"""Summarise a ``tables/1`` decision log (``python -m bloonsim --p0 tables --record-tables PATH``, the live table
core's ``--decision-log``): one line per decision and the match totals.

    python tools/tables_log.py PATH [--every N] [--rows]

Per decision: tick, round, our cash and lives / his lives, the decision id and rule (or why it was held back), the
hold row's P(death) and age, the worst threat, the best P(kill) row, the decide wall and the forks run so far.
Totals: decisions and held back, by kind, decide wall mean / p95, the hold row's mean age, forks run.
``--rows``: also the top three ANSWER rows of every decision.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _f(x, nd=3):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "-"
    return f"{v:.{nd}f}" if math.isfinite(v) else "-"


def summary(rows):
    walls = sorted(float((r.get("timings") or {}).get("decide_wall_s") or 0.0) for r in rows)
    ages = [int(r["hold_age_ticks"]) for r in rows if r.get("hold_age_ticks") is not None]
    by: dict[str, int] = {}
    for r in rows:
        d = r.get("decision") or {}
        k = "held" if not d else str(d.get("kind"))
        by[k] = by.get(k, 0) + 1
    forks = max([int(((r.get("lab") or {}).get("scheduler") or {}).get("forks_run") or 0) for r in rows] or [0])
    p95 = walls[max(0, int(math.ceil(0.95 * len(walls))) - 1)] if walls else None
    # M3: the line roots whose forks replayed his stream / played rush scenarios (by root, once)
    se = {}
    for r in rows:
        s = ((((r.get("decision") or {}).get("p1") or {}).get("lines") or {}).get("search") or {})
        if s.get("base_tick") is not None:
            se[int(s["base_tick"])] = s
    extra = {}
    if se:
        extra = {"line_roots": len(se),
                 "line_roots_his_stream": sum(1 for s in se.values() if int((s.get("his_stream") or {}).get("sends")
                                                                           or 0) > 0),
                 "line_roots_scenarios": sum(1 for s in se.values() if int(s.get("scenarios") or 0) > 0)}
    # the L flags by name (a flag ``name:n`` counted under its name; ``unread_at_act`` sums the counts of the
    # deadline case, follow-up item 1)
    fl: dict[str, int] = {}
    for r in rows:
        for f in (r.get("decision") or {}).get("flags") or ():
            n = str(f).split(":", 1)[0]
            if n.startswith("lines_") or n in ("acted_before_read", "rush_in_flight"):
                fl[n] = fl.get(n, 0) + 1
                if n == "acted_before_read" and ":" in str(f):
                    fl["unread_at_act"] = fl.get("unread_at_act", 0) + int(str(f).split(":", 1)[1] or 0)
    if fl:
        extra["flags"] = dict(sorted(fl.items()))
    # the line rows logged (``rows_full``) by option kind, and the search meta's inherited / duplicate counts
    ok: dict[str, int] = {}
    for r in rows:
        for row in ((((r.get("decision") or {}).get("p1") or {}).get("lines") or {}).get("rows_full") or ()):
            ok[str(row.get("option"))] = ok.get(str(row.get("option")), 0) + 1
    if ok:
        extra["rows_by_option"] = dict(sorted(ok.items()))
    pi = [a for r in rows for a in (r.get("pi") or ())]
    if pi:  # item 6: the live reaction's actions
        kinds: dict[str, int] = {}
        for _t, a in pi:
            n = str(a).split("(", 1)[0]
            kinds[n] = kinds.get(n, 0) + 1
        extra["pi_actions"] = {"n": len(pi), **dict(sorted(kinds.items()))}
    if se:
        # item 9: why a root's forks replayed no stream of his: none known yet, none in the window (the ticks since
        # his newest send), sends in it locked for him now
        hs = [s.get("his_stream") or {} for s in se.values()]
        lag = sorted(int(h["last_age"]) for h in hs if h.get("last_age") is not None)
        extra["his_stream_why"] = {
            "roots": len(hs), "replayed": sum(1 for h in hs if int(h.get("sends") or 0) > 0),
            "none_known": sum(1 for h in hs if not int(h.get("known") or 0)),
            "known_none_in_window": sum(1 for h in hs if int(h.get("known") or 0) and not int(h.get("seen") or 0)),
            "in_window_all_locked": sum(1 for h in hs if int(h.get("seen") or 0) and not int(h.get("sends") or 0)),
            "unknown_first_tick": sum(int(h.get("unknown_tick") or 0) for h in hs),
            "last_age_median": lag[len(lag) // 2] if lag else None}
        extra["inherited"] = sum(int(s.get("inherited") or 0) for s in se.values())
        extra["dups"] = sum(int(s.get("dups") or 0) for s in se.values())
    return {**extra, "records": len(rows), "decisions": sum(1 for r in rows if r.get("decision")),
            "held_back": sum(1 for r in rows if not r.get("decision")), "by_kind": by,
            "decide_wall_mean_s": round(sum(walls) / len(walls), 4) if walls else None,
            "decide_wall_p95_s": None if p95 is None else round(p95, 4),
            "hold_age_mean_ticks": round(sum(ages) / len(ages), 1) if ages else None, "forks_run": forks}


def main(argv=None) -> int:
    from bloonsim.decision_core.record import read

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path")
    ap.add_argument("--every", type=int, default=1, help="print every N-th decision line (non-hold ones always)")
    ap.add_argument("--rows", action="store_true", help="the top three ANSWER rows of every printed decision")
    ap.add_argument("--kind", default=None, help="print only the decisions of this kind (answer / rush / economy / "
                                                 "hold / held)")
    ap.add_argument("--reasons", action="store_true",
                    help="also every printed decision's reason, flags and P1 facts (hold P(death) at the horizon used, "
                         "expected leak, lives falling / lost in the window, falling_fail, eco_wait)")
    ap.add_argument("--limit", type=int, default=None, help="stop after printing this many decisions")
    ap.add_argument("--from-tick", type=int, default=None, help="skip the decisions before this tick")
    a = ap.parse_args(argv)
    rows = read(a.path)
    printed = 0
    for i, r in enumerate(rows):
        if a.limit is not None and printed >= a.limit:
            break
        if a.from_tick is not None and int(r.get("tick") or 0) < a.from_tick:
            continue
        d = r.get("decision") or {}
        hold = r.get("hold") or {}
        if a.kind is not None:
            if (d.get("kind") if d else "held") != a.kind:
                continue
        elif d.get("kind") in (None, "hold") and i % max(1, a.every):
            continue
        printed += 1
        p1 = d.get("p1") or {}
        wt = p1.get("worst_threat") or {}
        p3 = (d.get("p3") or {}).get("best_p_kill") or {}
        lab = (r.get("lab") or {}).get("scheduler") or {}
        lives = r.get("lives") or [None, None]
        what = f"{d.get('id')} ({d.get('how')})" if d else f"HELD: {r.get('held_back')}"
        print(f"t{r.get('tick')} r{r.get('round')} ${_f(r.get('cash'), 0)} lives {lives[0]}/{lives[1]} | {what} | "
              f"hold P(death) {_f(hold.get('p_death_expected'))} age {r.get('hold_age_ticks')} | worst threat "
              f"{wt.get('key')} p {_f(wt.get('p'))} pd {_f(wt.get('p_death_hold'))} | best kill {p3.get('key')} "
              f"{_f(p3.get('p_kill'))} | wall {_f((r.get('timings') or {}).get('decide_wall_s'), 2)} s, forks "
              f"{lab.get('forks_run')}")
        if a.reasons and d:
            keys = ("hold_p_death", "horizon", "hold_passes", "hold_expected_leak", "hold_leak_forecast",
                    "hold_leak_observed", "lives_falling", "lives_lost_window", "lives_window_start", "falling_fail",
                    "eco_wait", "reserve", "passing_cash", "leak_dropped", "defence_value")
            facts = {k: p1[k] for k in keys if k in p1}
            print(f"    cost {_f(d.get('cost'), 0)} sells {d.get('sells')} p1 {facts}")
            print(f"    flags {d.get('flags')}")
            print(f"    reason {d.get('reason')}")
            ln = p1.get("lines") or {}
            if ln:  # M1's line block: every line read on the root, its value, the choice
                print(f"    lines root t{ln.get('root')} rows {ln.get('rows')} options {ln.get('options')} unread "
                      f"{ln.get('unread')} wait V {ln.get('wait_value')} chosen {ln.get('chosen')}"
                      + (" (saving)" if ln.get("saving") else "")
                      + (f" sends valued {ln['rush_rows']}" if ln.get("rush_rows") is not None else ""))
                se = ln.get("search") or {}
                if se.get("scenarios") is not None or se.get("his_stream"):
                    # M3: the root's scenarios, wait's worst one (stage 1), the options given stage 2, his stream
                    print(f"      scenarios {se.get('scenarios')} ({se.get('timing')}) stage1 {se.get('stage1')} "
                          f"stage2 {se.get('stage2')} his stream {se.get('his_stream')} pruned {se.get('pruned')}")
                for x in ln.get("values") or ():
                    sc = (f" scen {x['scen_read']} read / {x['scen_est']} est, E[lost] {_f(x.get('e_lives_lost'), 1)}"
                          f", dead w {_f(x.get('dead_w'), 3)}") if x.get("scen_read") is not None else ""
                    print(f"      {x.get('key')} [{x.get('funding') or '-'}] ${_f(x.get('cost'), 0)} V {_f(x.get('V'), 0)}"
                          f" lives lost {x.get('lives_lost')} end r{x.get('end_round')}"
                          + (" DEAD" if x.get("dead") else "") + sc)
        if a.rows:
            for x in ((r.get("tables") or {}).get("answer") or [])[:3]:
                print(f"    answer {x.get('key')} pd {_f(x.get('p_death_expected'))} cost {_f(x.get('cost'), 0)} "
                      f"forks {(x.get('confidence') or {}).get('forks')}")
    print(summary(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
