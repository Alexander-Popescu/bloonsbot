"""Round 8 item 1: a stored line row's value term by term, at chosen roots of a decision log. No game.

    python tools/value_terms.py LOG --ticks T1,T2 [--keys K1,K2] [--json]

For each root (``p1.lines.rows_full``, the rows' ``base_tick``) and each key (default: wait and the root's chosen
line): the row's horizon (end tick, round ticks), the scenario definition (keys, mass, horizon, drop), and per
scenario (natural first) its weight, V, and both sides' wealth split into its terms: liquid (cash, bananas, bank,
eco sell, the sell modifier x the defence), income per round x the tail, power uses x their worth, the lives value;
read or estimated (from wait's row of the scenario + the option's dFW); lives lost; dead. The recomputed V is printed
beside the logged one (the core's ``ValueParams``: ``RuleCoreV2`` defaults, a power use's worth read off the log's
power rows).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _roots(path: Path) -> tuple[dict, dict]:
    from bloonsim.decision_core.record import read

    out: dict[int, dict] = {}
    chosen: dict[int, str] = {}
    for r in read(path):
        ln = ((r.get("decision") or {}).get("p1") or {}).get("lines") or {}
        for row in ln.get("rows_full") or ():
            out.setdefault(int(row["base_tick"]), {"round": int(row.get("round") or r.get("round") or 1),
                                                   "rows": {}})["rows"][row["key"]] = row
        did = str((r.get("decision") or {}).get("id") or "")
        bt = (ln.get("search") or {}).get("base_tick")
        if bt is not None and did.startswith(("answer:", "economy:", "rush:")):
            chosen[int(bt)] = did.split(":", 1)[1]
    return out, chosen


def side_terms(read: dict, gd, rt: float, rnd: int, p) -> dict:
    from bloonsim.decision_core import value as V

    g = lambda k, d=0.0: float(read.get(k) if read.get(k) is not None else d)  # noqa: E731
    tail = V.tail_rounds(rnd, p)  # round 10 decision C
    worth = float(V.by_round(p.use_worth_by_round, rnd, 0.0) or 0.0)
    smod = V.sell_modifier(gd)
    inc = V.income_per_round(read, gd, rt)
    return {"cash": round(g("cash")), "bananas": round(g("uncollected")), "bank": round(g("bank")),
            "eco_sell": round(g("sell")), "def": round(smod * g("def_value")), "liquid": round(V.liquid(read, gd)),
            "inc_round": round(inc), "inc_tail": round(inc * tail), "powers": round(g("powers_left") * worth),
            "lives": int(g("lives")), "LV": round(V.lives_value(g("lives"), rnd, p)),
            "W": round(V.side_wealth(read, gd, rt, rnd, p)), "dead": bool(read.get("dead"))}


def main(argv: list[str] | None = None) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import value as V
    from bloonsim.decision_core.options import WAIT_KEY
    from bloonsim.decision_core.rules import RuleCoreV2

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("log")
    ap.add_argument("--ticks", required=True, help="root ticks, comma-separated")
    ap.add_argument("--keys", default="", help="row keys (default: wait and the root's chosen line)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--sigma", default=None, help="round 9 item 2: lives_sigma (a number; 0 = the hard death); "
                                                  "default the core's lives_sigma_by_round")
    ap.add_argument("--end-round", default=None, help="round 10 decision C: fw_end_round (0 = the near 5-round "
                                                      "tail); default the core's")
    a = ap.parse_args(argv)
    gd = load_game_data()
    rts, chosen = _roots(Path(a.log))
    uw = next((-float(r["dfw"]) for rt0 in rts.values() for r in rt0["rows"].values()
               if r.get("option") == "power" and r.get("dfw") is not None and not r.get("cost")), 0.0)
    core = RuleCoreV2()
    fer = getattr(core, "fw_end_round", None) if a.end_round is None else (
        None if float(a.end_round) <= 0 else float(a.end_round))
    p = V.ValueParams(life_price_by_round=tuple(core.life_price_by_round),
                      fw_tail_rounds_by_round=tuple(core.fw_tail_rounds_by_round),
                      win_scale_by_round=tuple(core.win_scale_by_round),
                      use_worth_by_round=((1, float(uw)),) if uw else (),
                      death_delay_eps=float(core.death_delay_eps), death_floor=core.death_floor,
                      lives_sigma_by_round=(tuple(core.lives_sigma_by_round) if a.sigma is None
                                            else (((1, float(a.sigma)),) if float(a.sigma) > 0 else ())),
                      fw_end_round=None if fer is None else float(fer),
                      fw_tail_min_rounds=float(getattr(core, "fw_tail_min_rounds", 5.0)))
    out = []
    for t in [int(x) for x in a.ticks.split(",") if x.strip()]:
        rt0 = rts.get(t)
        if rt0 is None:
            near = sorted(rts, key=lambda k: abs(k - t))[:3]
            print(f"root t{t}: not in the log (nearest {near})")
            continue
        rows, rnd = rt0["rows"], rt0["round"]
        wait = rows.get(WAIT_KEY)
        keys = [k for k in a.keys.split(",") if k] or [WAIT_KEY] + ([f"line:{chosen[t]}" if not chosen[t].startswith(
            "line:") else chosen[t]] if t in chosen else [])
        scen = (wait or {}).get("scen_def") or {}
        timing = str(scen.get("timing") or "equal")
        wrt = (wait or {}).get("round_ticks")
        print(f"\n== root t{t} r{rnd}: rows {len(rows)}; scen keys {list(scen.get('keys') or [])}")
        print(f"   scen p {scen.get('p')} h {scen.get('h')} p_drop {scen.get('p_drop')} horizons "
              f"{scen.get('horizons')}")
        for k in keys:
            r = rows.get(k)
            if r is None:
                print(f"  {k}: no row")
                continue
            rv = V.line_scen_value(r, gd, rnd, p, wait=None if k == WAIT_KEY else wait,
                                   dfw=float(r.get("dfw") or 0.0), timing=timing, wait_round_ticks=wrt)
            rtk = float(r.get("round_ticks") or wrt or 0.0) or 1.0
            print(f"  {k}: logged V {r.get('V')} recomputed V {None if rv is None else round(rv['V'])}; end t"
                  f"{r.get('end_tick')} round_ticks {r.get('round_ticks')} lives_lost {r.get('lives_lost')} "
                  f"dfw {r.get('dfw')} cost {r.get('cost')}")
            print(f"     fields {sorted(k for k in r if k not in ('scen', 'ours', 'his', 'root_ours'))}")
            for fk in ("follow", "reacted", "acted", "his_acts", "pi", "policy_log", "steps"):
                if r.get(fk):
                    print(f"     {fk}: {str(r.get(fk))[:600]}")
            nat_o, nat_h = side_terms(r.get("ours") or {}, gd, rtk, rnd, p), side_terms(r.get("his") or {}, gd, rtk,
                                                                                      rnd, p)
            print(f"     nat ours {nat_o}\n     nat his  {nat_h}")
            if r.get("root_his"):
                print(f"     ROOT his {side_terms(r.get('root_his') or {}, gd, rtk, rnd, p)}")
            if r.get("root_ours"):
                print(f"     ROOT ours {side_terms(r.get('root_ours') or {}, gd, rtk, rnd, p)}")
            for sk, v in ((rv or {}).get("per") or {}).items():
                sub = (r.get("scen") or {}).get(sk) if sk != V.NAT else None
                src = "est(wait+dfw)" if v.get("est") else "read"
                line = (f"     [{sk}] w {v.get('w', 0):.3f} V {v['V']:,.0f} W_me {v['W_me']:,.0f} W_him "
                        f"{v['W_him']:,.0f} lost {v.get('lives_lost')} dead {v.get('dead')} {src}")
                if sub:
                    so = side_terms(dict(r.get("ours") or {}, **(sub.get("ours") or {})), gd, rtk, rnd, p)
                    sh = side_terms(dict(r.get("his") or {}, **(sub.get("his") or {})), gd, rtk, rnd, p)
                    line += (f"\n        ours liquid {so['liquid']} inc_tail {so['inc_tail']} LV {so['LV']} lives "
                             f"{so['lives']} | his liquid {sh['liquid']} (cash {sh['cash']} eco_sell {sh['eco_sell']}"
                             f" def {sh['def']}) inc_tail {sh['inc_tail']} LV {sh['LV']} lives {sh['lives']} end t"
                             f"{sub.get('end_tick')}")
                print(line)
            out.append({"tick": t, "key": k, "V": None if rv is None else rv["V"], "per": (rv or {}).get("per")})
    if a.json:
        print(json.dumps(out, default=str)[:20000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
