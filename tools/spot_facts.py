"""Two facts the plan search depends on: how strong each spot of the search's spot table is, and how long rounds run.

    spot_facts.py spots --maps M[:side] ... [--cap 20]
    spot_facts.py rounds

``spots``: per map side, the search's own root and spot table (``search.Game``, ``atoms.AtomSource``); per tower
config (Apprentice 0/0, Apprentice 1/1 bought path 1 then path 0, Chipper 0/0, Chipper 1/0) and per spot of that
type's table (its order, at most ``--cap``): the one tower alone on our field (``match.scenario``, the root's config,
cash 0, lives 100000), run past it separately on the C++ engine: round 2's, 3's and 4's natural waves (from the round
start until the next round starts), and 20 x RedGroup1 / 15 x BlueSpaced1 / 10 x PinkSpaced1 sent by the other
player (no natural waves, round ``SEND_ROUND``; a send the queue refuses is sent again 30 ticks later) until the
field is empty. Printed per spot: lives lost and pops per test, the static measures (route length within the
tower's range, over the planner's route samples of all routes, as ``map_audit.py``'s covA; the position of the
in-range samples' mean along the longest route, as a fraction of its length) and the rank by total lives lost
(ties: more pops first). Per table: Spearman correlations of the table's order with the measured rank and of each
static measure with total lives lost.

``rounds``: every record of ``paths.PRO_RECORDS_DATASET``: round r's length = start(r+1) - start(r) (seat 0's
``rounds`` start, seat 1's when missing), per round 1..8: median, min, max, count; the same over rounds where
neither seat's ``lives`` dropped in [start(r), start(r+1)); beside them the fail-safe ``(spawn_window(r) +
FAILSAFE_EXTRA_S + r) * 60`` (``match.rounds.start_round``). All maps, then each map with 4+ records. Then the round
lengths the search's value games give (every ``"rounds"`` list in the search JSONs named by ``--search``).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import re
import statistics as S
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CONFIGS = (("MonkeyApprentice", "A0/0", ()), ("MonkeyApprentice", "A1/1", (1, 0)),
           ("Bloonchipper", "C0/0", ()), ("Bloonchipper", "C1/0", (0,)))
TESTS = (("r2", 2, 0), ("r3", 3, 0), ("r4", 4, 0), ("Red20", "RedGroup1", 20), ("Blue15", "BlueSpaced1", 15),
         ("Pink10", "PinkSpaced1", 10))
SEND_ROUND = 8
LIVES = 100000
MAX_TICKS = 6000


def spearman(a, b):
    """Spearman's rho of two equal-length lists (average ranks for ties); None when undefined."""
    def rk(v):
        o = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(o):
            j = i
            while j + 1 < len(o) and v[o[j + 1]] == v[o[i]]:
                j += 1
            for k in range(i, j + 1):
                r[o[k]] = (i + j) / 2.0
            i = j + 1
        return r
    if len(a) < 3:
        return None
    x, y = rk(a), rk(b)
    mx, my = S.fmean(x), S.fmean(y)
    sxy = sum((p - mx) * (q - my) for p, q in zip(x, y))
    sxx, syy = sum((p - mx) ** 2 for p in x), sum((q - my) ** 2 for q in y)
    return None if sxx == 0 or syy == 0 else sxy / math.sqrt(sxx * syy)


def one(gd, cfg, tower, seq, x, y, test):
    """(lives lost, pops) of one test (module docstring)."""
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    _name, what, n = test
    natural = isinstance(what, int)
    sc = Scenario(config=cfg, round=what if natural else SEND_ROUND, time_into_round=0.0,
                  players=(PlayerSpec(cash=0.0, income=0.0, lives=LIVES, towers=(TowerSpec(tower, x, y, seq),)),
                           PlayerSpec(cash=1e9, income=0.0, lives=LIVES)),
                  natural_waves="from_round" if natural else "none", trust_positions=True)
    ms = build_state(sc, gd)
    if not natural:
        for s in ms.sides:  # round already complete: no round end, no next round, no natural waves
            s.round.completed_at = 0.0
    r = Rollout(ms, gd, copy=False, require_native=False)
    left, refused = n, set()
    while r.tick < MAX_TICKS:
        if natural:
            r.step(30)
            if r.round != what:
                break
            continue
        if left:
            seqs = [r.submit(1, SendBloons(what), at_tick=int(r.tick) + i).seq for i in range(left)]
        r.step(30)
        if left:
            got = {q: (ok, why) for q, ok, why in r.poll_results()}
            ok = sum(1 for q in seqs if got.get(q, (False,))[0])
            refused |= {got[q][1] for q in seqs if q in got and not got[q][0]}
            left -= ok
        if not left and not r.sent_alive(0) and not r.queue_len(0) and not r.inflight_sends(1):
            break
    st = r.state
    return LIVES - int(r.lives(0)), int(st.sides[0].stats.get("pops", 0)), left, refused


def measures(gd, cfg, name, side, sp, tower, seq, x, y):
    """(route px within range over the planner samples, centre fraction on the longest route, range)."""
    import numpy as np

    from bloonsim.engine.paths import side_routes
    from bloonsim.engine.towers import spec
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    ms = build_state(Scenario(config=cfg, round=0, time_into_round=0.0,
                              players=(PlayerSpec(0.0, 0.0, LIVES, (TowerSpec(tower, x, y, seq),)),
                                       PlayerSpec(0.0, 0.0, LIVES)), natural_waves="none", trust_positions=True), gd)
    rt = spec(gd, next(iter(ms.sides[0].towers.values())))
    rng = max(float(w.params.get("TargetRange", 0.0)) for w in rt.weapons if w is not None)
    sm = np.asarray(sp.samples)
    inr = ((sm - (x, y)) ** 2).sum(axis=1) <= rng * rng
    cov = float(inr.sum()) * float(sp.sample_step)
    routes = side_routes(gd, name, side, UnknownsConfig().link_flag_underground_bit)
    ro = max(routes.values(), key=lambda q: len(q.xs))
    xs, ys = np.asarray(ro.xs, float), np.asarray(ro.ys, float)
    cum = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(xs), np.diff(ys)))])
    hit = (xs - x) ** 2 + (ys - y) ** 2 <= rng * rng
    frac = float(cum[hit].mean() / cum[-1]) if hit.any() and cum[-1] > 0 else None
    return cov, frac, rng


def spots_side(name, side, cap):
    from ladder_lib.params import LadderParams
    from ladder_lib.search import Game

    with contextlib.redirect_stdout(io.StringIO()):
        g = Game(name, side, 1, LadderParams())
    gd, cfg, sp = g.gd, g.root.state.config, g.src._planner
    out = []
    for tower, label, seq in CONFIGS:
        rows = []
        for i, (x, y, why) in enumerate((g.src.spots.get(tower) or [])[:cap]):
            cov, frac, rng = measures(gd, cfg, name, side, sp, tower, seq, x, y)
            res = {t[0]: one(gd, cfg, tower, seq, x, y, t) for t in TESTS}
            rows.append({"i": i, "xy": (round(x), round(y)), "why": why, "cov": cov, "frac": frac, "rng": rng,
                         "res": res, "lost": sum(v[0] for v in res.values()), "pops": sum(v[1] for v in res.values())})
        order = sorted(rows, key=lambda r: (r["lost"], -r["pops"]))
        for k, r in enumerate(order):
            r["rank"] = k + 1
        lost = [r["lost"] for r in rows]
        agree = spearman([r["i"] for r in rows], [r["rank"] for r in rows])
        pc = spearman([-r["cov"] for r in rows], lost)
        pf = spearman([-(r["frac"] or 0.0) for r in rows], lost)
        best = order[0] if order else None
        lines = [f"### {name} {side} {label} ({len(rows)} spots, range {rows[0]['rng'] if rows else '-'})", "",
                 "| # | spot | from | " + " | ".join(t[0] for t in TESTS) + " | lost | pops | path in range px | "
                 "centre frac | rank |", "|" + "---|" * (len(TESTS) + 8)]
        for r in rows:
            cells = []
            for t in TESTS:
                lv, pp, left, ref = r["res"][t[0]]
                cells.append(f"{lv}/{pp}" + (f" (unsent {left}: {sorted(map(str, ref))})" if left else ""))
            lines.append(f"| {r['i'] + 1} | {r['xy'][0]},{r['xy'][1]} | {r['why']} | " + " | ".join(cells)
                         + f" | {r['lost']} | {r['pops']} | {r['cov']:.0f} | "
                         + (f"{r['frac']:.2f}" if r["frac"] is not None else "-") + f" | {r['rank']} |")
        f2 = lambda v: "-" if v is None else f"{v:+.2f}"  # noqa: E731
        lines += ["", f"Table order vs measured rank: rho {f2(agree)}. Measured best: table #{best['i'] + 1} "
                  f"({best['xy'][0]},{best['xy'][1]}, lost {best['lost']}) against table #1 (lost {rows[0]['lost']})."
                  if best else "no spots",
                  f"Static measure vs total lives lost (rho, + = the measure predicts fewer lives lost): path in "
                  f"range {f2(pc)}, centre fraction (earlier on the track = higher) {f2(-pf) if pf is not None else '-'}.", ""]
        print("\n".join(lines), flush=True)
        out.append({"map": name, "side": side, "cfg": label, "n": len(rows), "agree": agree, "cov": pc,
                    "frac": None if pf is None else -pf, "best": None if best is None else best["i"] + 1,
                    "best_xy": None if best is None else best["xy"], "first_xy": rows[0]["xy"] if rows else None,
                    "best_lost": None if best is None else best["lost"], "first_lost": rows[0]["lost"] if rows else None})
    return out


def q(xs):
    return f"{S.median(xs):.0f} ({min(xs)}-{max(xs)}, n {len(xs)})" if xs else "-"


def rounds_main(search_files):
    from bloonsim.constants import FAILSAFE_EXTRA_S
    from bloonsim.engine.spawning import spawn_window
    from bloonsim.league import paths

    from ladder_lib.search import arena

    gd = arena()[0]
    fail = {r: round((float(spawn_window(gd.rounds[r], gd.rules)) + FAILSAFE_EXTRA_S + r) * 60) for r in range(1, 9)}
    by = defaultdict(lambda: defaultdict(lambda: ([], [])))  # map -> round -> (all, no lives lost)
    nrec = defaultdict(int)
    with open(paths.records_dir() / "matches.jsonl") as f:
        for line in f:
            rec = json.loads(line)
            mp = str(rec.get("map"))
            nrec[mp] += 1
            st = {}
            for x in rec.get("rounds") or ():
                s = x["start"][0] if x["start"][0] is not None else x["start"][1]
                if s is not None:
                    st[int(x["round"])] = int(s)
            lives = {s: [(int(a), int(b)) for a, b in rec["lives"][str(s)] if b is not None] for s in (0, 1)}
            for r in range(1, 9):
                if r not in st or r + 1 not in st:
                    continue
                a, b = st[r], st[r + 1]
                n = b - a
                clean = True
                for s in (0, 1):
                    prev = next((v for t, v in reversed(lives[s]) if t <= a), lives[s][0][1] if lives[s] else 0)
                    for t, v in lives[s]:
                        if a < t < b and v < prev:
                            clean = False
                        if a < t < b:
                            prev = v
                for k in (mp, "*all*"):
                    by[k][r][0].append(n)
                    if clean:
                        by[k][r][1].append(n)
    nrec["*all*"] = sum(nrec.values())
    print(f"# Recorded round lengths (ticks), {nrec['*all*']} records\n")
    print("Records per map: " + ", ".join(f"{k} {v}" for k, v in sorted(nrec.items()) if k != "*all*") + "\n")
    for mp in ["*all*"] + sorted(k for k in by if k != "*all*" and nrec[k] >= 4):
        print(f"## {mp} ({nrec[mp]} records)\n")
        print("| round | all: median (min-max, n) | no lives lost by either seat | fail-safe |")
        print("|---|---|---|---|")
        for r in range(1, 9):
            a, c = by[mp][r]
            print(f"| {r} | {q(a)} | {q(c)} | {fail[r]} |")
        print("")
    print("## Round lengths in the search's value games\n")
    for fn in search_files:
        txt = Path(fn).read_text(encoding="utf-8")
        ls = [[int(v) for v in m.group(1).split(",")] for m in re.finditer(r'"rounds":\[([0-9,]+)\]', txt)]
        per = defaultdict(list)
        for x in ls:
            for i, v in enumerate(x):
                per[i + 1].append(v)
        print(f"- {fn.split('ladder/')[-1]}: {len(ls)} games; " + "; ".join(f"r{r} {q(v)}" for r, v in sorted(per.items())))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="spot and round facts (module docstring)")
    ap.add_argument("what", choices=("spots", "rounds"))
    ap.add_argument("--maps", nargs="*", default=(), help="map or map:side (both sides when no side)")
    ap.add_argument("--cap", type=int, default=20)
    ap.add_argument("--search", nargs="*", default=(), help="search JSON files (rounds)")
    ap.add_argument("--out", default=None, help="the spot summaries as JSON")
    a = ap.parse_args(argv)
    if a.what == "rounds":
        rounds_main(a.search)
        return 0
    allrows = []
    for m in a.maps:
        name, _, side = m.partition(":")
        for sd in ([side] if side else ["left", "right"]):
            allrows += spots_side(name, sd, a.cap)
    print("## Summary\n\n| map | side | config | spots | rho table~rank | rho path-in-range | rho centre | best # | "
          "best xy | first xy | best lost | first lost |\n|---|---|---|---|---|---|---|---|---|---|---|---|")
    f2 = lambda v: "-" if v is None else f"{v:+.2f}"  # noqa: E731
    for r in allrows:
        print(f"| {r['map']} | {r['side']} | {r['cfg']} | {r['n']} | {f2(r['agree'])} | {f2(r['cov'])} | "
              f"{f2(r['frac'])} | {r['best']} | {r['best_xy']} | {r['first_xy']} | {r['best_lost']} | {r['first_lost']} |")
    if a.out:
        Path(a.out).write_text(json.dumps(allrows, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
