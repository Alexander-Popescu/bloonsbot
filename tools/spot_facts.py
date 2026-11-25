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


NATURAL = ("r2", "r3", "r4")
SENDS = ("Red20", "Blue15", "Pink10")


def rank(rows, key):
    """Ranks 1.. by ``key`` lives (ascending), ties by more pops."""
    order = sorted(rows, key=lambda r: (key(r), -r["pops"]))
    return {id(r): k + 1 for k, r in enumerate(order)}


def spots_side(name, side, cap, seeds=(1,), detail=None):
    """Per config the table spots measured (module docstring); each test's lives and pops are the mean over
    ``seeds`` (``MatchConfig.seed``). ``detail``: a dict filled with the per-spot data for the data file."""
    import dataclasses

    from ladder_lib.params import LadderParams
    from ladder_lib.search import Game

    with contextlib.redirect_stdout(io.StringIO()):
        g = Game(name, side, 1, LadderParams())
    gd, cfg0, sp = g.gd, g.root.state.config, g.src._planner
    cfgs = [dataclasses.replace(cfg0, seed=int(s)) for s in seeds]
    cfg = cfgs[0]
    out = []
    for tower, label, seq in CONFIGS:
        rows = []
        for i, (x, y, why) in enumerate((g.src.spots.get(tower) or [])[:cap]):
            cov, frac, rng = measures(gd, cfg, name, side, sp, tower, seq, x, y)
            res, per_seed = {}, {}
            for t in TESTS:
                rs = [one(gd, c, tower, seq, x, y, t) for c in cfgs]
                per_seed[t[0]] = [v[0] for v in rs]
                res[t[0]] = (S.fmean(v[0] for v in rs), S.fmean(v[1] for v in rs), max(v[2] for v in rs),
                             set().union(*(v[3] for v in rs)))
            rows.append({"i": i, "xy": (round(x), round(y)), "why": why, "cov": cov, "frac": frac, "rng": rng,
                         "res": res, "seeds": per_seed, "lost": sum(v[0] for v in res.values()),
                         "pops": sum(v[1] for v in res.values())})
        rk = rank(rows, lambda r: r["lost"])
        rn = rank(rows, lambda r: sum(r["res"][k][0] for k in NATURAL))
        rs_ = rank(rows, lambda r: sum(r["res"][k][0] for k in SENDS))
        for r in rows:
            r["rank"] = rk[id(r)]
        order = sorted(rows, key=lambda r: r["rank"])
        if detail is not None:
            detail[label] = [{"table_index": r["i"] + 1, "x": float((g.src.spots[tower])[r["i"]][0]),
                              "y": float((g.src.spots[tower])[r["i"]][1]), "from": r["why"],
                              "lives": {k: round(v[0], 2) for k, v in r["res"].items()},
                              "lives_per_seed": r["seeds"], "pops": round(r["pops"], 1),
                              "total": round(r["lost"], 2), "rank": r["rank"], "rank_natural": rn[id(r)],
                              "rank_sends": rs_[id(r)], "path_in_range_px": round(r["cov"]), "range": r["rng"]}
                             for r in rows]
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
        if not QUIET:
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
    ap.add_argument("what", choices=("spots", "rounds", "merge", "noise", "summary", "sources", "more", "add", "farms"))
    ap.add_argument("--n-cover", type=int, default=12, help="more: N_COVER of the larger table")
    ap.add_argument("inputs", nargs="*", help="merge: the spots --out files")
    ap.add_argument("--maps", nargs="*", default=(), help="map or map:side (both sides when no side)")
    ap.add_argument("--cap", type=int, default=20)
    ap.add_argument("--seeds", nargs="*", type=int, default=[1], help="MatchConfig seeds; each test's mean")
    ap.add_argument("--quiet", action="store_true", help="no per-spot tables")
    ap.add_argument("--search", nargs="*", default=(), help="search JSON files (rounds)")
    ap.add_argument("--out", default=None, help="spots: the per-spot data as JSON (written after every side)")
    a = ap.parse_args(argv)
    if a.what == "rounds":
        rounds_main(a.search)
        return 0
    if a.what == "merge":
        return merge(a.inputs, a.seeds)
    if a.what == "noise":
        return noise(a.inputs)
    if a.what == "summary":
        return summary()
    if a.what == "farms":
        return farms(a.maps or sorted(json.loads(DATA.read_text(encoding="utf-8"))["maps"]))
    if a.what == "more":
        return more(a.maps, a.n_cover, a.out)
    if a.what == "add":
        return add(a.inputs)
    if a.what == "sources":
        return sources([m for m in a.maps] or sorted(json.loads(DATA.read_text(encoding="utf-8"))["maps"]))
    global QUIET
    QUIET = a.quiet
    allrows, runs = [], []
    for m in a.maps:
        name, _, side = m.partition(":")
        for sd in ([side] if side else ["left", "right"]):
            detail = {}
            try:
                allrows += spots_side(name, sd, a.cap, a.seeds, detail)
            except Exception as e:  # noqa: BLE001 - a map side that does not load is a line, the batch goes on
                print(f"{name} {sd}: {type(e).__name__}: {e}", flush=True)
                continue
            runs.append({"map": name, "side": sd, "seeds": list(a.seeds), "configs": detail})
            if a.out:  # written after every side: a batch stopped early keeps what it measured
                Path(a.out).write_text(json.dumps({"runs": runs, "summary": allrows}, default=str), encoding="utf-8")
            print(f"done {name} {sd}", flush=True)
    print("## Summary\n\n| map | side | config | spots | rho table~rank | rho path-in-range | rho centre | best # | "
          "best xy | first xy | best lost | first lost |\n|---|---|---|---|---|---|---|---|---|---|---|---|")
    f2 = lambda v: "-" if v is None else f"{v:+.2f}"  # noqa: E731
    for r in allrows:
        print(f"| {r['map']} | {r['side']} | {r['cfg']} | {r['n']} | {f2(r['agree'])} | {f2(r['cov'])} | "
              f"{f2(r['frac'])} | {r['best']} | {r['best_xy']} | {r['first_xy']} | {r['best_lost']} | {r['first_lost']} |")
    return 0


DATA = Path(__file__).resolve().parents[1] / "bloonsim" / "maps_ai" / "spot_strength.json"
VERSION = "spot_facts/1"


def merge(inputs, seeds):
    """The per-run JSONs of ``spots --out`` into :data:`DATA`: a header (tool version, tests, configs, seeds,
    ranking rules) and per map, side and config the candidate spots in the table's order."""
    maps = {}
    for f in inputs:
        for run in json.loads(Path(f).read_text(encoding="utf-8"))["runs"]:
            maps.setdefault(run["map"], {})[run["side"]] = run["configs"]
    head = {"tool": VERSION, "written_by": "tools/spot_facts.py spots --out F ...; spot_facts.py merge F ...",
            "seeds": list(seeds), "tests": {t[0]: (f"round {t[1]}'s natural waves alone" if isinstance(t[1], int)
                                                   else f"{t[2]} x {t[1]} sent in round {SEND_ROUND}, no natural waves")
                                            for t in TESTS},
            "configs": {lab: f"{tw} bought {list(seq)} (path order)" for tw, lab, seq in CONFIGS},
            "spots": "atoms.AtomSource spot table of search.Game(map, side, 1), in its order, at most 20 per type",
            "ranks": {"rank": "total lives lost over the six tests, ties: more pops", "rank_natural":
                      "lives lost in r2-r4", "rank_sends": "lives lost to the three sends"},
            "lives": "mean over the seeds of the field's lives lost in each test (one tower alone, lives 100000)"}
    DATA.write_text(json.dumps({"header": head, "maps": dict(sorted(maps.items()))}, indent=1) + "\n",
                    encoding="utf-8")
    print(f"wrote {DATA}: {len(maps)} maps, {sum(len(v) for v in maps.values())} sides", flush=True)
    return 0


def summary():
    """From :data:`DATA`: per map side, per config the table's first spot's rank / spots and the measured best spot's
    table index; then per config how often the first is the best and the first's median rank."""
    from collections import defaultdict

    d = json.loads(DATA.read_text(encoding="utf-8"))["maps"]
    agg = defaultdict(list)
    print("| map | side | " + " | ".join(f"{lab}: #1 rank / n, best #" for _t, lab, _s in CONFIGS) + " |")
    print("|---|---|" + "---|" * len(CONFIGS))
    for m, sides in d.items():
        for sd, cf in sides.items():
            cells = []
            for _t, lab, _s in CONFIGS:
                rows = cf.get(lab) or []
                if not rows:
                    cells.append("-")
                    continue
                best = min(rows, key=lambda r: r["rank"])
                agg[lab].append((rows[0]["rank"], len(rows), best["table_index"],
                                 next(r for r in rows if r["rank_natural"] == 1)["table_index"],
                                 next(r for r in rows if r["rank_sends"] == 1)["table_index"]))
                cells.append(f"{rows[0]['rank']}/{len(rows)}, #{best['table_index']} ({best['x']:.0f},{best['y']:.0f})")
            print(f"| {m} | {sd} | " + " | ".join(cells) + " |")
    print("\n| config | sides | table #1 is the best | #1 median rank | best within the first 5 | best by r2-r4 "
          "within the first 5 | best by sends within the first 5 |\n|---|---|---|---|---|---|---|")
    for lab, xs in agg.items():
        print(f"| {lab} | {len(xs)} | {sum(x[0] == 1 for x in xs)} | {S.median(x[0] for x in xs)} | "
              f"{sum(x[2] <= 5 for x in xs)} | {sum(x[3] <= 5 for x in xs)} | {sum(x[4] <= 5 for x in xs)} |")
    return 0


def provenance(name, side):
    """``atoms.pro_provenance`` of the map side (the one classification of the pro spots)."""
    from ladder_lib.atoms import pro_provenance
    from ladder_lib.search import arena

    return pro_provenance(arena()[0], name, side)


def is_rec(s):
    from ladder_lib.atoms import recorded

    return recorded(s)


def sources(maps):
    """Per map side and type: the spot table's candidates by source; per strength config the best recorded-derived
    and the best geometry-derived spot (rank, total); farms: counts and whether the first 3 change (module
    docstring of the brief: ``spot_facts.py sources``)."""
    from collections import Counter

    from ladder_lib.params import LadderParams
    from ladder_lib.search import Game

    strength = json.loads(DATA.read_text(encoding="utf-8"))["maps"]
    kind = lambda s: ("recorded" if is_rec(s) else  # noqa: E731
                      "geometry" if s in ("coverage", "farm_spot") else "base book" if s in ("simscore", "book")
                      else s)
    per_cfg = {lab: [] for _t, lab, _s in CONFIGS}
    farm_rows, counts = [], Counter()
    for name in maps:
        for side in ("left", "right"):
            with contextlib.redirect_stdout(io.StringIO()):
                g = Game(name, side, 1, LadderParams())
            prov = provenance(name, side)

            def src_of(t, x, y, why):
                if why != "pro_book":
                    return why
                return prov.get((t, round(x), round(y)), "pro_book unmatched")

            line = []
            for t, short in (("MonkeyApprentice", "A"), ("Bloonchipper", "C"), ("BananaFarm", "F")):
                srcs = [src_of(t, x, y, w) for x, y, w in g.src.spots.get(t) or ()]
                c = Counter(kind(s) for s in srcs)
                counts.update({(short, k): v for k, v in Counter(srcs).items()})
                line.append(f"{short} " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())))
                if t == "BananaFarm":
                    allf = [(x, y) for x, y, _w in g.src.spots.get(t) or ()]
                    geo = [(x, y) for (x, y, w), s in zip(g.src.spots.get(t) or (), srcs) if kind(s) == "geometry"]
                    farm_rows.append((name, side, len(geo), allf[:3] != geo[:3]))
            for tw, lab, _s in CONFIGS:
                rows = strength[name][side][lab]
                for r in rows:
                    r["src"] = kind(src_of(tw, r["x"], r["y"], r["from"]))
                best = min(rows, key=lambda r: r["rank"])
                geo = [r for r in rows if r["src"] == "geometry"]
                rec = [r for r in rows if r["src"] == "recorded"]
                bg = min(geo, key=lambda r: r["rank"]) if geo else None
                br = min(rec, key=lambda r: r["rank"]) if rec else None
                per_cfg[lab].append({"side": f"{name} {side}", "best_src": best["src"], "n_geo": len(geo),
                                     "geo_rank": bg and bg["rank"], "rec_rank": br and br["rank"],
                                     "gap": None if bg is None else bg["total"] - best["total"],
                                     "geo_vs_rec": None if bg is None or br is None else bg["total"] - br["total"]})
            print(f"{name} {side}: " + "; ".join(line), flush=True)
    print("\nsources (all sides): " + ", ".join(f"{k[0]} {k[1]} {v}" for k, v in sorted(counts.items())))
    print("\n| config | sides | best is recorded / base book / geometry | best geometry rank (median) | best recorded "
          "rank (median) | geometry-only gap to the best, median / worst | best geometry - best recorded, median | "
          "sides with < 3 geometry spots |\n|---|---|---|---|---|---|---|---|")
    for lab, xs in per_cfg.items():
        c = Counter(x["best_src"] for x in xs)
        gaps = [x["gap"] for x in xs if x["gap"] is not None]
        gv = [x["geo_vs_rec"] for x in xs if x["geo_vs_rec"] is not None]
        print(f"| {lab} | {len(xs)} | {c['recorded']} / {c['base book']} / {c['geometry']} | "
              f"{S.median(x['geo_rank'] for x in xs if x['geo_rank'])} | "
              f"{S.median(x['rec_rank'] for x in xs if x['rec_rank']) if any(x['rec_rank'] for x in xs) else '-'} | "
              f"{S.median(gaps):.0f} / {max(gaps):.0f} ({max(xs, key=lambda x: x['gap'] or 0)['side']}) | "
              f"{S.median(gv) if gv else '-'} (n {len(gv)}) | {sum(x['n_geo'] < 3 for x in xs)} |")
    print(f"\nfarms: sides with < 3 geometry farm spots {sum(n < 3 for _m, _s, n, _c in farm_rows)} of {len(farm_rows)}; "
          f"first 3 farm spots change with geometry only on {sum(c for *_x, c in farm_rows)}: "
          + ", ".join(f"{m} {s} ({n} geometry)" for m, s, n, c in farm_rows if c))
    return 0


def more(maps, n_cover, out):
    """The coverage spots an ``AtomSource`` with ``N_COVER`` = ``n_cover`` adds over the search's own table
    (``search.Game``'s, ``N_COVER`` 4), measured as :func:`spots_side` measures (one seed): per run the rows for
    :func:`add`. The larger table is built here with ``dataclasses.replace(LadderParams(), N_COVER=n_cover)``, the
    way ``Game.__init__`` builds its own, so ``search.py`` is unchanged."""
    import dataclasses

    from ladder_lib.atoms import AtomSource
    from ladder_lib.params import LadderParams
    from ladder_lib.search import ME, Game

    runs = []
    for name in maps:
        for side in ("left", "right"):
            with contextlib.redirect_stdout(io.StringIO()):
                g = Game(name, side, 1, LadderParams())
                big = AtomSource.build(g.root.state, ME, g.gd, g.towers, 1,
                                       dataclasses.replace(LadderParams(), N_COVER=n_cover, TARGETING_ATOMS=False))
            cfg = g.root.state.config
            res = {}
            for tower, label, seq in CONFIGS:
                old = [(x, y) for x, y, _w in g.src.spots.get(tower) or ()]
                new = [(x, y) for x, y, w in big.spots.get(tower) or ()
                       if w == "coverage" and all(math.dist((x, y), q) > 0.5 for q in old)]
                rows = []
                for k, (x, y) in enumerate(new):
                    r = {t[0]: one(g.gd, cfg, tower, seq, x, y, t) for t in TESTS}
                    rows.append({"table_index": None, "x": float(x), "y": float(y), "from": "coverage",
                                 "cover_count": n_cover, "cover_index": k + 1,
                                 "lives": {t: float(v[0]) for t, v in r.items()},
                                 "lives_per_seed": {t: [v[0]] for t, v in r.items()},
                                 "pops": float(sum(v[1] for v in r.values())),
                                 "total": float(sum(v[0] for v in r.values()))})
                res[label] = rows
            runs.append({"map": name, "side": side, "configs": res})
            Path(out).write_text(json.dumps({"runs": runs}), encoding="utf-8")
            print(f"done {name} {side}: " + ", ".join(f"{k} +{len(v)}" for k, v in res.items()), flush=True)
    return 0


def add(inputs):
    """The rows of :func:`more` runs appended to :data:`DATA` (each config's ranks recomputed over all its rows);
    then per config: the sides whose measured best is an added spot, the gain against the previous best, and the
    sides whose best spot is not recorded-derived (a first-5 window of geometry and base-book spots ordered by
    measured rank holds it)."""
    d = json.loads(DATA.read_text(encoding="utf-8"))
    prev = {}
    for f in inputs:
        for run in json.loads(Path(f).read_text(encoding="utf-8"))["runs"]:
            for lab, rows in run["configs"].items():
                cur = d["maps"][run["map"]][run["side"]][lab]
                key = (run["map"], run["side"], lab)
                prev.setdefault(key, min(r["total"] for r in cur))
                have = {(round(r["x"], 1), round(r["y"], 1)) for r in cur}
                cur += [r for r in rows if (round(r["x"], 1), round(r["y"], 1)) not in have]
    for m, sides in d["maps"].items():
        for sd, cf in sides.items():
            for lab, rows in cf.items():
                for k, f in (("rank", lambda r: r["total"]),
                             ("rank_natural", lambda r: sum(r["lives"][t] for t in NATURAL)),
                             ("rank_sends", lambda r: sum(r["lives"][t] for t in SENDS))):
                    for i, r in enumerate(sorted(rows, key=lambda r: (f(r), -r["pops"]))):
                        r[k] = i + 1
    d["header"]["added"] = ("rows with table_index null: the coverage spots an AtomSource with N_COVER = cover_count "
                            "adds over the search's own table (spot_facts.py more), measured with one seed")
    DATA.write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    kind_of = {}
    for (m, sd, lab), p in sorted(prev.items()):
        if (m, sd) not in kind_of:
            prov = provenance(m, sd)
            kind_of[(m, sd)] = prov
    print("| config | sides | best is an added spot | gain, median / best (lives) | best is not recorded-derived |\n"
          "|---|---|---|---|---|")
    for _t, lab, _s in CONFIGS:
        n = gain = 0
        gains, nonrec = [], 0
        for (m, sd, lb), p in prev.items():
            if lb != lab:
                continue
            rows = d["maps"][m][sd][lab]
            best = min(rows, key=lambda r: r["rank"])
            n += 1
            if best["table_index"] is None:
                gain += 1
                gains.append(p - best["total"])
            src = best["from"] if best["from"] != "pro_book" else kind_of[(m, sd)].get(
                (_t, round(best["x"]), round(best["y"])), "pro_book unmatched")
            nonrec += not is_rec(src)
        print(f"| {lab} | {n} | {gain} | " + (f"{S.median(gains):.0f} / {max(gains):.0f}" if gains else "-")
              + f" | {nonrec} |")
    return 0


TOP = {"MonkeyApprentice": ("A0/0", 5), "Bloonchipper": ("C0/0", 4)}


def farms(maps):
    """Farm spot facts (no strength data; nothing changed): per map side
    - the farms the current table holds (``Game``'s ``AtomSource``: farm_spot, the pro book, the farm chain) and the
      farms the geometry rule alone holds (``placement.farm_spot`` then ``AtomSource._farm_chain`` to ``FARM_SPOTS``);
    - how many of the measured top-5 Apprentice and top-4 Chipper spots (``spot_strength.json`` rank, A0/0 / C0/0)
      the first 3 held farms of each table overlap (``AtomSource._overlaps``, the planner's footprints);
    - the geometry chain on planner grids of 8, 4 and 2 px with the top defence spots held as occupied: farms held
      (at most ``FARM_SPOTS``)."""
    from types import SimpleNamespace

    from bloonsim.lab.answers import _spot_env
    from bloonsim.maps_ai import placement as PL

    from ladder_lib.atoms import FARM_SPOTS
    from ladder_lib.params import LadderParams
    from ladder_lib.search import ME, Game

    strength = json.loads(DATA.read_text(encoding="utf-8"))["maps"]
    F = "BananaFarm"
    print("| map | side | held: table / geometry | top spots blocked by the first 3 farms: table / geometry | "
          "geometry, top spots reserved: grid 8 / 4 / 2 px | chain stop (geometry, 8 px) |\n|---|---|---|---|---|---|")
    for name in maps:
        for side in ("left", "right"):
            with contextlib.redirect_stdout(io.StringIO()):
                g = Game(name, side, 1, LadderParams())
            src, gd = g.src, g.gd
            env = _spot_env(g.root.state, ME, gd, g.towers)
            top = [SimpleNamespace(type_name=t, x=r["x"], y=r["y"]) for t, (lab, n) in TOP.items()
                   for r in sorted(strength[name][side][lab], key=lambda r: r["rank"])[:n]]

            def held(spots):
                stand = []
                for x, y in spots:
                    if not src._overlaps(F, (x, y), stand):
                        stand.append(SimpleNamespace(type_name=F, x=x, y=y))
                return [(s.x, s.y) for s in stand]

            def blocks(farm_xy):
                fs = [SimpleNamespace(type_name=F, x=x, y=y) for x, y in farm_xy[:3]]
                return sum(src._overlaps(o.type_name, (o.x, o.y), fs) for o in top)

            table = held([(x, y) for x, y, _w in src.spots.get(F) or ()])
            geo, notes = [], []

            def add(x, y, why):
                if PL.can_place(env, F, float(x), float(y)) and all(math.dist((x, y), q[:2]) >= 4 for q in geo):
                    geo.append((float(x), float(y), why))
            fs = PL.farm_spot(env, F)
            if fs is not None:
                add(fs[0], fs[1], "farm_spot")
            n0 = len(src.notes)
            src._farm_chain(env, F, geo, add)
            stop = "; ".join(src.notes[n0:]) or "8 held"
            gh = held([(x, y) for x, y, _w in geo])
            res = []
            for step in (8.0, 4.0, 2.0):
                sp = PL._place_planner(gd, name, side, tuple(sorted(set(src.place_types))), step)
                fp = sp.geom.footprints.get(F)
                occ0 = PL._occupied(env, sp) + [(sp.geom.footprints.get(o.type_name), (o.x, o.y)) for o in top]
                got, anchor = [], None
                while len(got) < FARM_SPOTS:
                    p = sp.choose(F, "farm", 0.0, occ0 + [(fp, q) for q in got], (), anchor=anchor)
                    if p is None or not PL.can_place(env, F, float(p[0]), float(p[1])):
                        break
                    got.append(p)
                    anchor = p
                res.append(len(got))
            print(f"| {name} | {side} | {len(table)} / {len(gh)} | {blocks(table)} / {blocks(gh)} | "
                  f"{res[0]} / {res[1]} / {res[2]} | {stop} |", flush=True)
    return 0


def noise(inputs):
    """Per run, config and spot: the total lives lost per seed (its spread), against the gaps between neighbouring
    ranks of the mean totals."""
    for f in inputs:
        for run in json.loads(Path(f).read_text(encoding="utf-8"))["runs"]:
            for lab, rows in run["configs"].items():
                per = [[sum(v[i] for v in r["lives_per_seed"].values()) for i in range(len(run["seeds"]))]
                       for r in rows]
                spread = [max(p) - min(p) for p in per]
                tot = sorted(r["total"] for r in rows)
                gaps = [round(b - a, 2) for a, b in zip(tot, tot[1:])]
                print(f"{run['map']} {run['side']} {lab} seeds {run['seeds']}: per-spot total spread over seeds "
                      f"max {max(spread)}, median {S.median(spread)}; rank gaps of the means median "
                      f"{S.median(gaps) if gaps else '-'}, min {min(gaps) if gaps else '-'}; totals per seed "
                      + "; ".join(f"#{r['table_index']} {p}" for r, p in zip(rows, per)), flush=True)
    return 0


QUIET = False


if __name__ == "__main__":
    raise SystemExit(main())
