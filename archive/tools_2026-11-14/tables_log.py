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
    # round 8 item 1: wait's value from one root to the next when they are under 60 ticks apart (a quiet board moves
    # it little): the median and largest jumps, and the five largest with their ticks
    wv: dict[int, float] = {}
    for r in rows:
        for row in ((((r.get("decision") or {}).get("p1") or {}).get("lines") or {}).get("rows_full") or ()):
            if row.get("key") == "line:wait" and row.get("V") is not None:
                wv[int(row["base_tick"])] = float(row["V"])
    ts = sorted(wv)
    jumps = sorted(((abs(wv[b] - wv[a]), a, b) for a, b in zip(ts, ts[1:]) if b - a < 60), reverse=True)
    if jumps:
        js = sorted(j[0] for j in jumps)
        extra["wait_jumps_lt60"] = {"n": len(js), "p50": round(js[len(js) // 2]), "p90": round(js[int(len(js) * 0.9)]),
                                    "max": round(js[-1]), "top": [[round(j), a, b] for j, a, b in jumps[:5]]}
    # round 9 item 1: the same on the core's own wait value (the last decision read on each root: the typed mix and the
    # stage-3 read in it; a row is logged once per stage, before its second-type read may have joined it)
    cv: dict[int, float] = {}
    mixes = 0
    for r in rows:
        li = (((r.get("decision") or {}).get("p1") or {}).get("lines") or {})
        if li.get("root") is not None and li.get("wait_value") is not None:
            cv[int(li["root"])] = float(li["wait_value"])
            mixes += 1 if li.get("typed_mix") else 0
    ts = sorted(cv)
    cj = sorted(((abs(cv[b] - cv[a]), a, b) for a, b in zip(ts, ts[1:]) if b - a < 60), reverse=True)
    if cj:
        js = sorted(j[0] for j in cj)
        extra["wait_jumps_core_lt60"] = {"n": len(js), "p50": round(js[len(js) // 2]),
                                         "p90": round(js[int(len(js) * 0.9)]), "max": round(js[-1]),
                                         "over_1000": sum(1 for j in js if j > 1000.0),
                                         "top": [[round(j), a, b] for j, a, b in cj[:8]],
                                         "decisions_with_typed_mix": mixes}
    # round 10 decision B: line roots whose generator gave no option at all (wait alone): must be 0
    if se:
        no_opt = sorted(int(t) for t, s in se.items() if s.get("options") is not None and int(s["options"]) <= 0)
        extra["roots_without_options"] = {"n": len(no_opt), "ticks": no_opt[:12]}
        rc = [int(s.get("recourse") or 0) for s in se.values() if s.get("recourse") is not None]
        if rc:
            extra["recourse_options"] = {"roots": len(rc), "p50": sorted(rc)[len(rc) // 2], "max": max(rc)}
    tm = [s.get("typed_mix") for s in se.values() if s.get("typed_mix")]
    if tm:  # round 9 item 1: the roots read under his second type, the second-type forks, how rows were mixed
        hw: dict[str, int] = {}
        for t in tm:
            for k, v in (t.get("how") or {}).items():
                hw[k] = hw.get(k, 0) + int(v)
        sh = sorted(abs(float(t["shift"])) for t in tm if t.get("shift") is not None)
        extra["typed_mix"] = {"roots": len(tm), "submitted": sum(int(t.get("submitted") or 0) for t in tm),
                              "back": sum(int(t.get("back") or 0) for t in tm), "how": hw,
                              "abs_shift_p50": round(sh[len(sh) // 2]) if sh else None,
                              "abs_shift_max": round(sh[-1]) if sh else None}
    # round 7 item 5: the search's stored lines (``stored:search_lines``): rows read, roots offering one, chosen
    sl_rows = [(int(r.get("tick") or 0), row) for r in rows
               for row in ((((r.get("decision") or {}).get("p1") or {}).get("lines") or {}).get("rows_full") or ())
               if ":search_lines:" in str(row.get("key"))]
    sl_chosen = [(int(r.get("tick") or 0), str((r.get("decision") or {}).get("id"))) for r in rows
                 if ":search_lines:" in str((r.get("decision") or {}).get("id"))]
    if sl_rows or sl_chosen:
        ranks = []  # per decision: the stored line's rank among its root's rows by V (1 = best), its V, wait's V
        for r in rows:
            rf = ((((r.get("decision") or {}).get("p1") or {}).get("lines") or {}).get("rows_full") or ())
            vs = sorted((float(x["V"]) for x in rf if x.get("V") is not None), reverse=True)
            for x in rf:
                if ":search_lines:" in str(x.get("key")) and x.get("V") is not None:
                    w = next((float(y["V"]) for y in rf if y.get("key") == "line:wait" and y.get("V") is not None),
                             None)
                    ranks.append([int(r.get("tick") or 0), vs.index(float(x["V"])) + 1, len(vs),
                                  round(float(x["V"])), None if w is None else round(w)])
        extra["search_lines"] = {"rows": len(sl_rows), "roots": len({t for t, _ in sl_rows}),
                                 "keys": sorted({str(row.get("key")) for _, row in sl_rows})[:8],
                                 "rank_of_n_v_wait": ranks[:10], "chosen": sl_chosen[:8]}
    pi = [a for r in rows for a in (r.get("pi") or ())]
    if pi:  # item 6: the live reaction's actions
        kinds: dict[str, int] = {}
        for _t, a in pi:
            n = str(a).split("(", 1)[0]
            kinds[n] = kinds.get(n, 0) + 1
        extra["pi_actions"] = {"n": len(pi), **dict(sorted(kinds.items())),
                               "ticks": [[int(t), str(a).split("(", 1)[0]] for t, a in pi][:20],
                               "ability_ticks": [int(t) for t, a in pi if str(a).startswith("UseAbility")]}
    pr = [x for r in rows for x in (r.get("pi_refused") or ())]
    if pr:  # round 11 fix: the live reaction's refusals, by action type and reason
        by: dict[str, int] = {}
        for _t, k, why in pr:
            by[f"{k}:{why}"] = by.get(f"{k}:{why}", 0) + 1
        extra["pi_refused"] = {"n": len(pr), **dict(sorted(by.items())), "first": [list(x) for x in pr[:10]]}
    pp = [r["pi_priced"] for r in rows if r.get("pi_priced")]
    if pp:  # ``live_react_priced``: the last record's counters and every state-change note
        extra["pi_priced"] = {k: pp[-1].get(k) for k in ("issued", "priced_out", "unpriced", "unpriced_issued")}
        extra["pi_priced"]["notes"] = [n for p in pp for n in (p.get("notes") or ())]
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
        # round 7 items 1, 3: his side in the line forks per root: the mirror's new-tower buys, the belief's top two
        # types and whether they differ in action
        hsd = [s.get("his_side") for s in se.values() if s.get("his_side")]
        if hsd:
            tps = [h.get("types") for h in hsd if h.get("types")]
            fdiff: dict[str, int] = {}
            for t in tps:
                for f in t.get("fields") or ():
                    fdiff[f] = fdiff.get(f, 0) + 1
            extra["his_side"] = {
                "roots": len(hsd), "typed": sum(1 for h in hsd if h.get("typed")),
                "mirror": sum(1 for h in hsd if h.get("mirror")), "eco": sum(1 for h in hsd if h.get("eco")),
                "roots_with_buys": sum(1 for h in hsd if h.get("buys")),
                "buys": sorted({b for h in hsd for b in (h.get("buys") or ())}),
                "types_roots": len(tps), "two_types": sum(1 for t in tps if t.get("second")),
                "two_differ": sum(1 for t in tps if t.get("differ")), "differ_fields": fdiff,
                "pairs": sorted({f"{t.get('top')}>{t.get('second')}" for t in tps if t.get("second")}),
                "w_second_max": max([float(t.get("w_second") or 0.0) for t in tps] or [0.0])}
        extra["inherited"] = sum(int(s.get("inherited") or 0) for s in se.values())
        extra["dups"] = sum(int(s.get("dups") or 0) for s in se.values())
        # round 3 item 1: rows carried / read again / read new / pruned per root (summed), and the roots where the
        # unread count fell from the root before
        order = [se[t] for t in sorted(se)]
        falls = sum(1 for a, b in zip(order, order[1:]) if int(b.get("unread") or 0) < int(a.get("unread") or 0))
        extra["carry"] = {"carried": sum(int(s.get("carried") or 0) for s in order),
                          "reread": sum(int(s.get("reread") or 0) for s in order),
                          "new": sum(int(s.get("new") or 0) for s in order),
                          "pruned": sum(int(s.get("pruned") or 0) for s in order),
                          "unread_end": sum(int(s.get("unread") or 0) for s in order),
                          "unread_fell": falls, "roots_fully_read": sum(1 for s in order if not int(s.get("unread")
                                                                                                    or 0))}
        sw: dict[str, int] = {}
        for s in order:
            for k, v in (s.get("stale_why") or {}).items():
                sw[k] = sw.get(k, 0) + int(v)
        if sw:
            extra["carry"]["stale_why"] = dict(sorted(sw.items(), key=lambda kv: -kv[1]))
    # round 3 item 4: the deadlines L acted at while options were unread (``lines.reading.deadline``)
    dls: dict[str, int] = {}
    for r in rows:
        rd = (((r.get("decision") or {}).get("p1") or {}).get("lines") or {}).get("reading") or {}
        if rd.get("deadline") and any(str(f).startswith("acted_before_read")
                                      for f in (r.get("decision") or {}).get("flags") or ()):
            n = "".join(c for c in str(rd["deadline"]).split(":")[0] if not c.isdigit() and c != ".")
            dls[n] = dls.get(n, 0) + 1
    if dls:
        extra["deadlines"] = dict(sorted(dls.items(), key=lambda kv: -kv[1]))
    # M8: the follow counters (the last record's), the followed stretches' parity (fork's lives lost by the trigger
    # against the live loss, per stretch), the unread count per root as the background reader saw it
    fol = [r["follow"] for r in rows if r.get("follow")]
    if fol:
        last = fol[-1]
        par: dict[int, list] = {}
        un: dict[str, list] = {}
        for f in fol:
            for p in f.get("parity") or ():
                par[int(p[0])] = p
            for k, v in (f.get("unread") or {}).items():
                un[k] = v
        ps = list(par.values())
        quiet = [p for p in ps if p[2] in ("end", "round", "better")]
        ends = [v[-1] for v in un.values() if v]
        extra["follow"] = {"lines": last.get("lines"), "steps": last.get("steps"), "refused": last.get("refused"),
                           "follow_ticks": last.get("follow_ticks"), "triggers": last.get("triggers"),
                           "stretches": len(ps), "pred_lost": sum(int(p[3]) for p in ps),
                           "live_lost": sum(int(p[4]) for p in ps),
                           "quiet_stretches": len(quiet), "quiet_pred_lost": sum(int(p[3]) for p in quiet),
                           "quiet_live_lost": sum(int(p[4]) for p in quiet),
                           "roots_read_by_reader": len(un), "reader_roots_unread_0": sum(1 for e in ends if e == 0),
                           "reader_unread_end_mean": round(sum(ends) / len(ends), 1) if ends else None}
        extra["triggers_logged"] = {}
        for r in rows:
            if r.get("trigger"):
                extra["triggers_logged"][r["trigger"]] = extra["triggers_logged"].get(r["trigger"], 0) + 1
        # round 5 items 2-5: the parity points (fork vs live at the trigger), the unread count at each trigger, the
        # switches waiting for the reader, the lines resumed, the cash checks along the lines
        pts = [f["parity_pt"] for f in fol if f.get("parity_pt")]

        def dist(xs: list) -> dict:
            xs = sorted(xs)
            if not xs:
                return {}
            return {"n": len(xs), "min": xs[0], "p50": xs[len(xs) // 2], "p90": xs[int(len(xs) * 0.9)],
                    "max": xs[-1], "zero": sum(1 for x in xs if abs(x) < 1e-9)}

        if pts:
            extra["follow"]["parity_points"] = {
                "gap_ticks": dist([int(p[1]) for p in pts]),
                "cash_live_minus_fork": dist([round(float(p[3]) - float(p[2])) for p in pts]),
                "lives_live_minus_fork": dist([int(p[5]) - int(p[4]) for p in pts]),
                "income_live_minus_fork": dist([round(float(p[7]) - float(p[6]), 2) for p in pts]),
                # round 6: the points with none of our line's purchases in flight or due (the fork's forecast alone)
                "cash_live_minus_fork_settled": dist([round(float(p[3]) - float(p[2])) for p in pts
                                                      if len(p) < 9 or not int(p[8])]),
                # the points off by more than the cash trigger's tolerance (trigger, gap, fork cash, live cash,
                # our purchases in flight or due)
                "cash_off_500": [[p[0], int(p[1]), round(float(p[2])), round(float(p[3])),
                                  int(p[8]) if len(p) > 8 else None, p[9] if len(p) > 9 else None] for p in pts
                                 if abs(float(p[3]) - float(p[2])) > 500.0]}
        bat = [f["better_at"] for f in fol if f.get("better_at")]
        extra["follow"].update(resumed=last.get("resumed"), better_waits=last.get("better_waits"),
                               cash_checks=last.get("cash_checks"),
                               refused_first=last.get("refused_first"), refused_retry=last.get("refused_retry"),
                               refused_log=last.get("refused_log"), not_twice=last.get("not_twice"),
                               cash_waits=last.get("cash_waits"), power_waits=last.get("power_waits"),
                               better_with_unread=sum(1 for b in bat if int(b[1]) > 0),
                               better_deadlines=sorted({str(b[2]) for b in bat if b[2]}))
        ut = [(r.get("trigger"), ((r.get("follow") or {}).get("unread") or {})) for r in rows if r.get("trigger")]
        if ut:
            vals = [list(u.values())[-1][-1] for _t, u in ut if u and list(u.values())[-1]]
            extra["follow"]["unread_at_trigger"] = dist([int(v) for v in vals])
    # round 3 item 7: what keeps an option from inheriting wait's row of a scenario (``DefenceLab._line_inherit``):
    # over wait's logged rows (natural + each scenario), the rows where wait lost lives, bought, was refused, or none
    why = {"rows": 0, "lost": 0, "bought": 0, "lost_and_bought": 0, "refused": 0, "eligible": 0}
    for r in rows:
        for row in ((((r.get("decision") or {}).get("p1") or {}).get("lines") or {}).get("rows_full") or ()):
            if row.get("key") != "line:wait":
                continue
            for sub in [row] + list((row.get("scen") or {}).values()):
                why["rows"] += 1
                if sub.get("refused") or sub.get("ours") is None:
                    why["refused"] += 1
                    continue
                lost, bought = int(sub.get("lives_lost") or 0) > 0, bool(sub.get("bought"))
                why["lost"] += int(lost)
                why["bought"] += int(bought)
                why["lost_and_bought"] += int(lost and bought)
                why["eligible"] += int(not lost and not bought)
    if why["rows"]:
        extra["wait_inherit"] = why
    # round 3 item 4: reading holds while the hold may die (hold P(death) above 0.05), with the cash then
    risky = [r for r in rows if any(str(f).startswith("lines_reading") for f in (r.get("decision") or {}).get("flags")
                                    or ())
             and float(((r.get("decision") or {}).get("p1") or {}).get("hold_p_death") or 0.0) > 0.05]
    if risky:
        extra["reading_at_risk"] = len(risky)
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
    ap.add_argument("--wait", action="store_true", help="wait's natural row of each printed decision's root")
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
        if a.wait:
            # round 9 item 1: the core's wait value and the typed mix on this root (second type, weight, wait's V under
            # each type, the shift, how the rows were mixed)
            ln = p1.get("lines") or {}
            hs = (ln.get("search") or {}).get("his_side") or {}
            print(f"    wait V (core) {_f(ln.get('wait_value'), 0)} root t{ln.get('root')} typed mix {ln.get('typed_mix')}"
                  f" types {hs.get('types')} type2 {hs.get('type2')}")
            # round 3 item 5: wait's logged row on this root: the natural row's lives lost, leak tick, purchases
            for x in (((p1.get("lines") or {}).get("rows_full")) or ()):
                if x.get("key") == "line:wait":
                    print(f"    wait nat: lost {x.get('lives_lost')} leak t{x.get('leak_tick')} end t{x.get('end_tick')}"
                          f" r{x.get('end_round')} bought {x.get('bought')} follow {len(x.get('follow') or [])}: "
                          f"{[(f[0], (f[1] or {}).get('type')) for f in (x.get('follow') or [])[:6]]}")
        if a.rows:
            for x in ((r.get("tables") or {}).get("answer") or [])[:3]:
                print(f"    answer {x.get('key')} pd {_f(x.get('p_death_expected'))} cost {_f(x.get('cost'), 0)} "
                      f"forks {(x.get('confidence') or {}).get('forks')}")
    print(summary(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
