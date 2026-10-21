"""Run ``tools/diagnose_game.py`` on several games in parallel and classify the losses (diagnosis tooling).

Usage (from the worktree root, through tools/venv_run.py):
  tools/diagnose_batch.py --indices 0,2,3 [--workers 8] [--oracle] [--variant k=v[,k=v]] [--tag _x]
                          [--summary docs/decision/results/diag_br_summary] [--classify-only]

Each game writes ``docs/decision/results/diag_br_<seed><tag>.{md,json}``; the summary (``--summary`` + .md/.json)
lists each game's result and loss class. ``--classify-only`` re-reads the per-game JSON files without playing.

Loss classes (docs/decision/DIAG_BR_2026-10-19.md; one primary class per loss, other findings as flags), decided on
the killing order (br's kill order within 60 s before the bot's death) and the bot's vulnerability reports in the
60 s before it:

* ``g`` the bot had a kill first and did not take it (a lethal kill think of its own, before br's order, without a
  kill order of its own after it);
* ``c`` fix unaffordable: a plan of the killing plan's shape (same variants, spacing, boost) was judged not held
  and the fix search found no purchase that holds (``no fix`` / ``held=False``) at that or a later think;
* ``h`` report exhausted, killing plan unjudged: the last report before the order ran out of budget with a plan of
  the killing shape after the cut (or the killing key itself unjudged);
* ``a`` bound too lenient: the killing shape was not in the bot's lattice and the order cost more than the cash the
  bot planned with at its last think (``bounds.live_cash``) while br's true cash covered it;
* ``f`` finder never looked: not in the lattice although affordable by the planned cash (budget, ``vuln_plans``,
  spacing, boost assumption);
* ``e`` finder wrong: a plan of the killing shape at >= the killing counts was judged held, and the replay fork of
  br's actual sends on the bot's belief holds while the match leaked (exact discrepancy in the per-game file);
* ``d`` reaction too late / mis-timed: judged held, the forks agree with the match, the armed reaction fired after
  the first leak or before the killing wave (spent on a lead wave);
* ``b`` hole between checkpoints: only the planner's judge has checkpoints; the live player (``planner`` off by
  default) judges every round on its timer, so this class applies only to planner runs (reported as a flag);
* ``other``: none of the above.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

TPS = 60
RESULTS = ROOT / "docs" / "decision" / "results"


def _run(argv: list[str]) -> tuple[list[str], int]:
    import io
    from contextlib import redirect_stdout

    import diagnose_game

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = diagnose_game.main(argv)
    return argv, rc


def _seed_of(index: int, seed: int, maps: str) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.eval.harness import EvalConfig, build_jobs

    gd = load_game_data()
    cfg = EvalConfig(bot="search", opponent="br", maps=tuple(maps.split(",")), seed=seed)
    return build_jobs(cfg, gd, index, 1)[1][0].seed


def _shape(key: str) -> tuple:
    import re

    parts = key.split("|")
    names = tuple(re.sub(r"^\d+x", "", t) for t in parts[0].split("+"))
    return names, (parts[1] if len(parts) > 1 else "allout"), next((p for p in parts[2:] if p.startswith("boost")),
                                                                    "")


def _counts(key: str) -> list[int]:
    import re

    return [int(m.group(1)) if (m := re.match(r"^(\d+)x", t)) else 1 for t in key.split("|")[0].split("+")]


def classify(s: dict[str, Any]) -> dict[str, Any]:
    """The loss class of one per-game summary (module docstring) and the evidence."""
    out: dict[str, Any] = {"index": s["index"], "map": s["map"], "side": s["bot_side"], "seed": s["seed"],
                           "won": s["bot_won"], "dead": s["bot_dead"], "end_round": s["result"]["end_round"]}
    if s["bot_won"] or not s["bot_dead"]:
        out["class"] = "win" if s["bot_won"] else "limit"
        return out
    k = s.get("killer")
    if k is not None and "|" not in str(k.get("label", "")):
        # files written before diagnose_game.is_kill_order: main's "kill issued <key>: ..." follow-up line was read as
        # an order; the order itself is the last attempt with a plan key at or before it (same 60 s window)
        end = s["result"]["end_tick"]
        cands = [a for a in s.get("attempts", []) if "|" in str(a.get("label", "")) and a["tick"] <= k["tick"]
                 and end - a["tick"] <= 60 * TPS]
        if cands:
            k = dict(cands[-1])
            k["br_cash_at"] = next((r.get("br_cash") for r in s.get("rows", []) if r.get("who") == "br"
                                    and r.get("tick") == k["tick"] and r.get("kind") == "br-order"), None)
            k.setdefault("judged_before", [])
        else:
            k = None
    flags: list[str] = []
    if k is None:
        out["class"] = "other"
        out["why"] = "no br kill order within 60 s of the death (eco sends / scripted rushes leaked the bot out)"
        return out
    T, key = k["tick"], k["label"]
    shape, counts = _shape(key), _counts(key)
    rows = s["rows"]
    threat_rows = [r for r in rows if r["kind"] == "think-threat" and T - 60 * TPS <= r["tick"] < T]
    last = threat_rows[-1] if threat_rows else None
    jb = k.get("judged_before") or []
    lastj = jb[-1] if jb else None
    out.update(killer=key, killer_round=k["round"], killer_cost=k["cost"], br_cash=k.get("br_cash_at"),
               lethal_for_s=k.get("lethal_for_s"))
    if last is not None:
        out.update(last_think=last["tick"], planned=last.get("planned"), lenient=last.get("lenient"),
                   true_cash_at_think=last.get("true_cash"), belief_cash=last.get("belief_cash"),
                   cash_regime_at_think=last.get("cash_regime"),
                   last_text=str(last.get("text"))[:160])
    if lastj is not None:
        out.update(last_exhausted=lastj["exhausted"], last_evaluated=f"{lastj['evaluated']}/{lastj['plans_total']}",
                   last_safe=lastj["safe"], killer_in_last=lastj["killer_exact"])
    # (g) a kill of its own before br's order, not taken
    own_lethal = [t for t in s.get("bot_lethal_thinks", []) if t[0] < T]
    own_orders = [o for o in s.get("bot_kill_orders", []) if len(o.split()) >= 4 and "|" in o.split()[3]]
    if own_lethal:
        flags.append(f"bot lethal think(s) before br's order: {[t[0] for t in own_lethal][:4]}, bot kill orders "
                     f"{len(own_orders)}")
    # shape seen and judged not held anywhere in the window?
    seen_broken = [(j["tick"], kk, v) for j in jb for kk, v in j["same_shape_judged"].items()
                   if not str(v).startswith("held")]
    seen_held = [(j["tick"], kk, v) for j in jb for kk, v in j["same_shape_judged"].items()
                 if str(v).startswith("held") and all(a >= b for a, b in zip(_counts(kk), counts))]
    unjudged = [(j["tick"], j["same_shape_unjudged"]) for j in jb if j["same_shape_unjudged"] or
                j["killer_exact"] == "unjudged"]
    nofix = [r for r in threat_rows if "no fix" in str(r.get("text")) or "held=False" in str(r.get("text"))]
    exhausted_safe = [j for j in jb if j["exhausted"] and j["safe"]]
    if exhausted_safe:
        flags.append(f"{len(exhausted_safe)} exhausted reports read safe in the window")
    if any(r.get("vuln", {}) and r["vuln"].get("boosted", 1) == 0 for r in threat_rows if r.get("vuln")) \
            and "boost" in key:
        flags.append("a think in the window judged no boosted plan")
    # replay forks (oracle pass)
    rp = next((x for x in s.get("replays", []) if x.get("attempt_tick") == T), None)
    if rp is not None and not rp.get("error"):
        out["replay"] = {"match_lost": rp.get("match_lost_by_end"),
                         "true_armed": (rp.get("true") or {}).get("armed_now", {}).get("lost"),
                         "true_none": (rp.get("true") or {}).get("no_reaction", {}).get("lost"),
                         "belief_armed": (rp.get("belief") or {}).get("armed_now", {}).get("lost"),
                         "armed": rp.get("armed_at_decision")}
    holes = [h for h in s.get("oracle_holes", []) if T - 60 * TPS <= h["tick"] < T]
    if holes:
        out["oracle_holes_in_window"] = len(holes)
    # rush event and reaction timing of the killing wave
    lt = s.get("first_leak_after_killer")
    ev = [e for e in s.get("rush_events", []) if e["tick"] >= T]
    if ev:
        e0 = ev[0]
        out["rush_event"] = {"first_spawn": e0["first_tick"], "event": e0["tick"], "reaction": e0["reaction_tick"],
                             "waves_cost": e0["cost"], "first_leak": lt[0] if lt else None}
        if e0["reaction_tick"] is not None and lt and e0["reaction_tick"] > lt[0]:
            flags.append("reaction after the first leak")
    # earlier orders whose sends were still queued: the bot's belief sees only the head of its send queue
    if rp is not None and not rp.get("error"):
        tn = ((rp.get("true") or {}).get("no_rush") or {}).get("lost") or 0
        bn = ((rp.get("belief") or {}).get("no_rush") or {}).get("lost") or 0
        if tn > bn + 10:
            flags.append(f"queued sends invisible to the belief: no-rush fork loses {tn} on the true state vs {bn} "
                         f"on the belief")
    cr = s.get("counter_rush") or {}
    found_before = [t for t in cr.get("found", []) if t < T]
    sent_before = [t for t in cr.get("sent", []) if t < T]
    if found_before:
        flags.append(f"counter-rush found {len(found_before)}x before the order (first t{found_before[0]}), sent "
                     f"{len(sent_before)}x, dropped {len([t for t in cr.get('dropped', []) if t < T])}x")
    kres = s.get("bot_kill_results")
    if kres is None:  # older files: from the order log and br's leaks
        kres = []
        for o in s.get("bot_orders_all", []):
            p = o.split()
            if len(p) >= 4 and p[2] == "kill":
                t0 = int(p[0][1:])
                kres.append({"tick": t0, "br_lives_lost_60s": sum(n for (t, _r, n) in s.get("br_leaks", [])
                                                                   if t0 <= t <= t0 + 60 * TPS)})
    kres = [k2 for k2 in kres if "|" in str(k2.get("label", "|"))]  # not the "kill issued ..." follow-up lines
    failed_kills = [k2 for k2 in kres if k2["tick"] < T and k2["br_lives_lost_60s"] == 0]
    if kres:
        out["bot_kills"] = [(k2["tick"], k2["br_lives_lost_60s"]) for k2 in kres if k2["tick"] < T]
    if failed_kills:
        flags.append(f"{len(failed_kills)} own kill order(s) before it cost br 0 lives")
    # the killing order's heaviest send (a MOAB-class variant, else its first variant) inside a plan the bot judged
    # broken without a holding fix (a superset of the killing plan broke: the board cannot hold that bloon class)
    import re as _re

    names = list(shape[0])
    heavy = next((n for n in names if _re.match(r"(ZOMG|BFB|MOAB)", n)), names[0] if names else "")
    heavy_broken = []
    for r in threat_rows:
        m = _re.search(r"break:(.+?):(dead|broken|unresolved)\b", str(r.get("text")))
        if m and heavy and heavy in m.group(1) and ("no fix" in str(r.get("text")) or "held=False" in str(r.get("text"))):
            heavy_broken.append((r["tick"], heavy, m.group(1) + ":" + m.group(2)))
    # primary class
    cls, why = "other", ""
    planned = out.get("planned")
    if (own_lethal or found_before) and not own_orders:
        cls, why = "g", "the bot's kill finder found a kill before br's order and no kill order followed"
    elif found_before and not sent_before and not [o for o in own_orders if int(o.split()[0][1:]) >= found_before[0]]:
        cls, why = "g", "a counter-rush was found before br's order and never sent (no survive verdict)"
    elif seen_broken and nofix:
        cls, why = "c", (f"shape judged not held at {[x[0] for x in seen_broken][:3]} and the fix search found no "
                         f"holding purchase ({len(nofix)} thinks: no fix / held=False)")
    elif heavy_broken and nofix:
        cls, why = "c", (f"a judged plan containing the killing order's {heavy_broken[0][1]} broke with no holding "
                         f"fix (t{heavy_broken[0][0]}: {heavy_broken[0][2]})")
    elif lastj is not None and lastj["exhausted"] and (lastj["same_shape_unjudged"] or lastj["killer_exact"] ==
                                                         "unjudged"):
        cls, why = "h", "last report exhausted with the killing shape unjudged"
    elif seen_held:
        if rp is not None and (rp.get("true") or {}).get("armed_now", {}).get("verdict") == "held" and \
                (rp.get("match_lost_by_end") or 0) > (rp.get("tolerance") or 0):
            cls, why = "e", "the true-state fork of br's actual sends (policy only) held; the match leaked"
        else:
            cls, why = "d", "the shape was judged held; the match lost (reaction timing / live behaviour)"
    elif seen_broken:
        cls, why = "c", "shape judged not held; defence bought did not hold"
    elif planned is not None and k["cost"] is not None and k["cost"] > float(planned):
        cls, why = "a", f"killing order ${k['cost']:.0f} > planned opponent cash ${planned} (br had {k.get('br_cash_at')})"
    elif unjudged:
        cls, why = "h", "killing shape unjudged after a budget cut in the window"
    else:
        cls, why = "f", "killing shape not in the bot's lattice although affordable by the planned cash"
    if cls != "a" and planned is not None and k["cost"] is not None and k["cost"] > float(planned):
        flags.append(f"bound: order ${k['cost']:.0f} > planned ${planned} at the last think (true {out.get('true_cash_at_think')})")
    if cls != "h" and lastj is not None and lastj["exhausted"]:
        flags.append(f"last report exhausted ({lastj['evaluated']}/{lastj['plans_total']}, safe={lastj['safe']})")
    out.update({"class": cls, "why": why, "flags": flags})
    return out


def write_summary(rows: list[dict[str, Any]], path: Path, title: str) -> None:
    from collections import Counter

    losses = [r for r in rows if r["class"] not in ("win", "limit")]
    cnt = Counter(r["class"] for r in losses)
    vis = sorted({str(r.get("visibility", "hidden")) for r in rows})
    path.with_suffix(".json").write_text(json.dumps({"games": rows, "counts": dict(cnt), "visibility": vis},
                                                    indent=1, default=str) + "\n", encoding="utf-8")
    L = [f"### {title}", "", f"{len(rows)} games: {sum(r['won'] for r in rows)} wins, {len(losses)} losses; "
         f"loss classes {dict(sorted(cnt.items()))}; visibility {', '.join(vis)}.", "",
         "| game | map | side | result | class | killing order | cost / br cash | planned / lenient at last think | "
         "last report | why / flags |", "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        res = "win" if r["won"] else f"dead r{r['end_round']}" if r["dead"] else "limit"
        L.append(f"| {r['index']} ([{r['seed']}](diag_br_{r['seed']}{r.get('tag', '')}.md)) | {r['map']} | {r['side']} | "
                 f"{res} | {r['class']} | {str(r.get('killer', '')).replace('|', '/')} r{r.get('killer_round', '')} | "
                 f"{r.get('killer_cost', '')} / {r.get('br_cash', '')} | {r.get('planned', '')} / {r.get('lenient', '')} | "
                 f"{r.get('last_evaluated', '')}{' exhausted' if r.get('last_exhausted') else ''}"
                 f"{' safe' if r.get('last_safe') else ''} | {r.get('why', '')}"
                 + (f"; {'; '.join(r.get('flags', []))}" if r.get("flags") else "") + " |")
    path.with_suffix(".md").write_text("\n".join(L) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--indices", required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--maps", default="park,the_rift,offside,shipwreck,hydro_dam")
    ap.add_argument("--oracle", action="store_true")
    ap.add_argument("--variant", default=None)
    ap.add_argument("--behaviour", default=None, help="behaviour file of the bot (decision/behaviours/<name>.json)")
    ap.add_argument("--visibility", default="memory", choices=("memory", "hidden", "full"),
                    help="both players' view (default memory, the live feed; hidden = the runs before 2026-10-19)")
    ap.add_argument("--tag", default="")
    ap.add_argument("--summary", default=str(RESULTS / "diag_br_summary"))
    ap.add_argument("--title", default="diag-br loss classification")
    ap.add_argument("--classify-only", action="store_true")
    a = ap.parse_args(argv)
    idx = [int(x) for x in a.indices.split(",") if x.strip()]
    if not a.classify_only:
        jobs = []
        for i in idx:
            argv_i = ["--index", str(i), "--seed", str(a.seed), "--maps", a.maps, "--visibility", a.visibility] \
                + (["--oracle"] if a.oracle else []) \
                + (["--variant", a.variant] if a.variant else []) \
                + (["--behaviour", a.behaviour] if a.behaviour else []) + (["--tag", a.tag] if a.tag else [])
            jobs.append(argv_i)
        with ProcessPoolExecutor(max_workers=max(1, a.workers)) as ex:
            futs = [ex.submit(_run, j) for j in jobs]
            for f in as_completed(futs):
                argv_i, rc = f.result()
                print(f"done {' '.join(argv_i[:2])} rc {rc}", flush=True)
    rows = []
    for i in idx:
        seed = _seed_of(i, a.seed, a.maps)
        p = RESULTS / f"diag_br_{seed}{a.tag}.json"
        if not p.exists():
            print(f"missing {p}")
            continue
        s = json.loads(p.read_text(encoding="utf-8"))
        c = classify(s)
        c["tag"] = a.tag
        c["visibility"] = s.get("visibility", "hidden")  # per-game files before 2026-10-19 were all hidden
        rows.append(c)
        print(f"{i} {s['map']} side {s['bot_side']}: {c['class']} {c.get('why', '')}", flush=True)
    write_summary(rows, Path(a.summary), a.title)
    return 0


if __name__ == "__main__":
    sys.exit(main())
