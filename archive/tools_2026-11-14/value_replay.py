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


def _detail(r: dict, wait: dict, gd, rnd: int, p) -> str:
    """A row above its bound: per scenario (natural first) the option's change against wait's row of the scenario in
    our liquid, income per round, lives, his wealth; the row's dFW, scenario weights and estimates."""
    from bloonsim.decision_core import value as V

    rt = float(wait.get("round_ticks") or 0.0) or 1.0
    out = [f"\n      dfw {r.get('dfw')} cost {r.get('cost')} rate_added {r.get('rate_added')} eco {r.get('eco')} "
           f"read {r.get('scen_read')} est {r.get('scen_est')} V {r.get('V')} D {r.get('D')} wait V {wait.get('V')}"]
    scen = wait.get("scen_def") or None
    if scen:
        timing = str(scen.get("timing") or "equal")
        wrt = wait.get("round_ticks")
        ov = V.line_scen_value(r, gd, rnd, p, wait=wait, dfw=float(r.get("dfw") or 0.0), timing=timing,
                               wait_round_ticks=wrt)
        wv = V.line_scen_value(wait, gd, rnd, p, timing=timing, wait_round_ticks=wrt)
        for nm, x in (("option", ov), ("wait", wv)):
            if x is None:
                continue
            out.append(f"      {nm} per scenario: " + ", ".join(
                f"{k} V {v['V']:,.0f} w {v.get('w', 0):.3f}{' est' if v.get('est') else ''}"
                f"{' dead' if v.get('dead') else ''}" for k, v in (x.get("per") or {}).items()))
        out.append(f"      wait subs {sorted((wait.get('scen') or {}).keys())}, option subs "
                   f"{sorted((r.get('scen') or {}).keys())}, cost {scen.get('cost')}")
        for s, x in sorted((r.get("scen") or {}).items())[:3]:
            h, o = x.get("his") or {}, x.get("ours") or {}
            out.append(f"      option sub {s}: his lives {h.get('lives')} dead {x.get('his_dead')} cash {h.get('cash')}"
                       f" sell {h.get('sell')}; ours lives {o.get('lives')} dead {o.get('dead')}; end t{x.get('end_tick')}"
                       f" round {x.get('end_round')} refused {x.get('refused')} inherited {x.get('inherited')}"
                       f" bought {x.get('bought')} follow {x.get('follow')}")
        h = wait.get("his") or {}
        out.append(f"      wait nat his: lives {h.get('lives')} cash {h.get('cash')} sell {h.get('sell')}; follow "
                   f"{wait.get('follow')}")
    subs = [("nat", r, wait)] + [(s, dict(r, **x), dict(wait, **(wait.get("scen") or {}).get(s, {})))
                                 for s, x in (r.get("scen") or {}).items() if (wait.get("scen") or {}).get(s)]
    for s, o, w in subs:
        if o.get("ours") is None or w.get("ours") is None:
            continue
        ov = V.line_row_value(o, gd, rnd, p, wait_round_ticks=rt)
        wv = V.line_row_value(w, gd, rnd, p, wait_round_ticks=rt)
        if ov is None or wv is None:
            continue
        d_liq = V.liquid(o["ours"], gd) - V.liquid(w["ours"], gd)
        d_inc = V.income_per_round(o["ours"], gd, rt) - V.income_per_round(w["ours"], gd, rt)
        d_cash = float(o["ours"].get("cash", 0)) - float(w["ours"].get("cash", 0))
        d_def = float(o["ours"].get("def_value", 0)) - float(w["ours"].get("def_value", 0))
        d_him = float(ov["W_him"]) - float(wv["W_him"])
        out.append(f"      {s}: dD {ov['D'] - wv['D']:,.0f} (dLiquid {d_liq:,.0f} = dCash {d_cash:,.0f} + ..., dDef "
                   f"{d_def:,.0f}, dIncome/round {d_inc:,.1f}, lives {o['ours'].get('lives')} vs "
                   f"{w['ours'].get('lives')}, dW_him {d_him:,.0f}; end t{o.get('end_tick')} vs t{w.get('end_tick')}, "
                   f"his lives {(o.get('his') or {}).get('lives')} vs {(w.get('his') or {}).get('lives')} dead "
                   f"{o.get('his_dead')} vs {w.get('his_dead')}, his cash {(o.get('his') or {}).get('cash')} vs "
                   f"{(w.get('his') or {}).get('cash')}, end round {o.get('end_round')} vs {w.get('end_round')}, "
                   f"carried {bool(r.get('carried'))}, bought {o.get('bought')} vs {w.get('bought')})")
        oh, wh = o.get("his") or {}, w.get("his") or {}
        diff = {k: (oh.get(k), wh.get(k)) for k in sorted(set(oh) | set(wh))
                if not isinstance(oh.get(k), (list, dict)) and oh.get(k) != wh.get(k)}
        out.append(f"        his side (option vs wait), fields that differ: {diff}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import value as V
    from bloonsim.decision_core.options import WAIT_KEY

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--show", type=int, default=15)
    ap.add_argument("--detail", action="store_true", help="each row above its bound: where its value comes from")
    ap.add_argument("--saves-some", action="store_true",
                    help="only an option that adds defence bounded alive where wait dies (RuleCoreV2.bound_saves "
                         "True); default every option (the core's default)")
    ap.add_argument("--use-worth", type=float, default=None,
                    help="a power use's worth (default: read off the log's power rows, else 0)")
    ap.add_argument("--logged", action="store_true", help="the rows' logged V and UB, not recomputed")
    ap.add_argument("--sales", action="store_true", help="count sale-funded rows above their bound as not admissible")
    ap.add_argument("--no-eco-back", dest="eco_back", action="store_false",
                    help="the bound leaves out wait's eco purchases' loss (``RuleCoreV2.bound_eco_back`` False)")
    a = ap.parse_args(argv)
    gd = load_game_data()
    n_roots = within = earlier = later = must = n_opts = 0
    his_dead: dict = {}
    eco_reads = [0, 0, 0]  # eco-send rows, their forks, the ones whose bound is below wait's value
    bad: list[str] = []
    sales: list[str] = []
    lines: list[str] = []
    for lp in a.logs:
        rts = roots(Path(lp))
        uw = a.use_worth
        if uw is None:
            uw = next((-float(r["dfw"]) for rt0 in rts.values() for r in rt0["rows"].values()
                       if r.get("option") == "power" and r.get("dfw") is not None and not r.get("cost")), 0.0)
        p = V.ValueParams(use_worth_by_round=((1, float(uw)),) if uw else ())
        for bt, rt in sorted(rts.items()):
            rows, rnd = rt["rows"], rt["round"]
            wait = rows.get(WAIT_KEY)
            if wait is None or wait.get("refused"):
                continue
            scen = wait.get("scen_def") or None
            timing = str((scen or {}).get("timing") or "equal")
            wrt = wait.get("round_ticks")
            wv = (V.line_scen_value(wait, gd, rnd, p, timing=timing, wait_round_ticks=wrt) if scen
                  else V.line_row_value(wait, gd, rnd, p))
            if wv is None:
                continue
            rtk = float(wrt or 0.0) or None
            span = max(0, int(wait.get("end_tick") or bt) - int(bt))
            his = int((wait.get("his") or {}).get("lives") or 0)
            # a scenario in which wait dies: his price of the rush (old logs do not carry it: no bound there)
            dead_extra = dict((scen or {}).get("cost") or {s: 1e12 for s in (scen or {}).get("keys") or ()})
            ub, vals = {}, {}
            for k, r in rows.items():
                if k == WAIT_KEY or r.get("refused"):
                    continue
                hb, take = 0.0, int(r.get("his_lives_max") or 0)
                if r.get("send"):
                    hb, take = V.send_bound(r["send"], wait, wv, rnd, p), 0
                u, dfw = V.option_bound(eco=bool(r.get("eco")), cost=float(r.get("cost") or 0.0),
                                        rate_added=float(r.get("rate_added") or 0.0),
                                        power=r.get("option") == "power", adds_defence=not r.get("eco"), wait=wait,
                                        wait_v=wv, gd=gd, rnd=rnd, p=p, scen=scen, timing=timing,
                                        rounds_left=span / rtk if rtk else 0.0,
                                        root_lives=int(r.get("lives_root") or wait.get("lives_root") or 150),
                                        dead_extra=dead_extra, his_back=hb,
                                        pay_added=float(r.get("pay_added") or 0.0), base_tick=bt,
                                        eco_back=a.eco_back,
                                        saves=(not a.saves_some) or bool(r.get("sells"))
                                        or (not r.get("eco") and r.get("option") != "rush"),
                                        unlock=bool(r.get("eco"))
                                        and (r.get("first_action") or {}).get("type") == "PlaceTower",
                                        funding=str(r.get("funding") or "now"), take=take)
                rv = (V.line_scen_value(r, gd, rnd, p, wait=wait, dfw=dfw, timing=timing, wait_round_ticks=wrt)
                      if scen else V.line_row_value(r, gd, rnd, p, wait_round_ticks=wrt,
                                                    ref_end_tick=wait.get("end_tick")))
                if a.logged:
                    u = float(r["UB"]) if r.get("UB") is not None else u
                    rv = {"V": float(r["V"])} if r.get("V") is not None else rv
                ub[k] = u
                if rv is not None:
                    vals[k] = rv
                if k in vals and float(vals[k]["V"]) > ub[k] + 1.0 and r.get("sells") and not a.sales:
                    sales.append(k)  # design §3.2: a defence sale's bound is an estimate (ordered, never pruned)
                elif k in vals and float(vals[k]["V"]) > ub[k] + 1.0:
                    bad.append(f"  t{bt} r{rnd} {k} ({r.get('option')}): V {vals[k]['V']:,.0f} > UB {ub[k]:,.0f}"
                               + (_detail(r, wait, gd, rnd, p) if a.detail else ""))
            vals[WAIT_KEY] = wv
            for k, r in rows.items():
                if int(r.get("his_lives_max") or 0) > 0 and not r.get("refused"):
                    # round 5 item 7: an eco send's reads (natural + scenarios read; carried rows are no fork)
                    n_sub = sum(1 for x in (r.get("scen") or {}).values() if x and not x.get("refused")
                                and not x.get("inherited"))
                    eco_reads[0] += 1
                    eco_reads[1] += 0 if r.get("carried") else 1 + n_sub
                    eco_reads[2] += int(ub.get(k, -1e18) < float(wv["V"]))  # prunable against wait at least
                if not r.get("refused") and r.get("his") is not None and not r.get("his_at_ref"):
                    # round 5: the natural fork's own his side (a row whose his side is not wait's)
                    hd = bool(r.get("his_dead")) or int((r.get("his") or {}).get("lives", 1) or 0) <= 0
                    tot, dd, nn = his_dead.get((rnd, "nat"), (0, 0, 0))
                    his_dead[(rnd, "nat")] = (tot + 1, dd + int(hd), nn)
                for s, x in (r.get("scen") or {}).items():
                    if not x or x.get("refused"):
                        continue
                    hd = bool(x.get("his_dead")) or int((x.get("his") or {}).get("lives", 1) or 0) <= 0
                    nd = bool(r.get("his_dead"))
                    key = (rnd, k == WAIT_KEY)
                    tot, dd, nn = his_dead.get(key, (0, 0, 0))
                    his_dead[key] = (tot + 1, dd + int(hd), nn + int(hd and not nd))
            n_roots += 1
            best = max(vals, key=lambda k: vals[k]["V"])
            # the forks a root needs before it may act (item 1): the options whose bound is above the best value
            must += sum(1 for k in ub if ub[k] > float(vals[best]["V"]) + 1e-6)
            n_opts += len(ub)
            by_ub = [WAIT_KEY] + sorted(ub, key=lambda k: -ub[k])
            by_cost = [WAIT_KEY] + sorted(ub, key=lambda k: -float(rows[k].get("cost") or 0.0))
            pu, pc = by_ub.index(best) + 1, by_cost.index(best) + 1
            within += int(pu <= len(by_ub))
            earlier += int(pu < pc)
            later += int(pu > pc)
            if len(lines) < a.show:
                lines.append(f"  t{bt} r{rnd}: best {best} V {vals[best]['V']:,.0f} (wait {wv['V']:,.0f}); read at fork "
                             f"{pu} by bound, {pc} by cost (of {len(by_ub)})")
    print(f"roots {n_roots}: best read earlier by the bound than by cost in {earlier}, later in {later}; options "
          f"{n_opts}, with a bound above the root's best value (must be read before acting) {must} "
          f"({must / max(1, n_roots):.1f} a root)")
    for ln in lines:
        print(ln)
    print(f"rows above their bound (not admissible): {len(bad)}; sale-funded rows above it (an estimate there, "
          f"never pruned: design §3.2): {len(sales)}")
    for ln in bad[:a.show]:
        print(ln)
    print(f"eco-send rows read: {eco_reads[0]} ({eco_reads[1]} forks, carried rows none); with a bound below wait's "
          f"value (prunable): {eco_reads[2]}")
    if his_dead:
        # round 4: his death in a rush scenario's read (his rush on our field) while the row's natural read keeps him
        print("scenario reads with his side dead (round, wait row): reads, his dead, his dead where nat keeps him")
        for (rnd, w), (tot, dd, nn) in sorted(his_dead.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
            if dd:
                print(f"  r{rnd} {w if isinstance(w, str) else ('wait' if w else 'option')}: {tot}, {dd}, {nn}")
        print(f"  all: {sum(v[0] for v in his_dead.values())} reads, {sum(v[1] for v in his_dead.values())} his dead")
    return 0


if __name__ == "__main__":
    sys.exit(main())
