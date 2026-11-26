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

    _name, what, n, *opt = test  # opt: (regrow, send round)
    natural = isinstance(what, int)
    sc = Scenario(config=cfg, round=what if natural else (opt[1] if opt else SEND_ROUND), time_into_round=0.0,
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
            seqs = [r.submit(1, SendBloons(what, regrow=bool(opt and opt[0])), at_tick=int(r.tick) + i).seq
                    for i in range(left)]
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


#: the last round of the recorded round lengths
LAST_ROUND = 20


def recorded_rounds():
    """(map ("*all*": every map) -> round 1-``LAST_ROUND`` -> (the recorded lengths in ticks, those in which neither
    seat sent bloons, those in which one did), the records per map, the fail-safe length per round in ticks)."""
    import bisect

    from bloonsim.constants import FAILSAFE_EXTRA_S
    from bloonsim.engine.spawning import spawn_window
    from bloonsim.league import paths

    from ladder_lib.search import arena

    gd = arena()[0]
    fail = {r: round((float(spawn_window(gd.rounds[r], gd.rules)) + FAILSAFE_EXTRA_S + r) * 60)
            for r in range(1, LAST_ROUND + 1)}
    by = defaultdict(lambda: defaultdict(lambda: ([], [], [])))  # map -> round -> (all, no sends, sends)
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
            sends = sorted(int(a["tick"]) for a in rec.get("actions") or () if a.get("type") == "SendBloons")
            for r in range(1, LAST_ROUND + 1):
                if r not in st or r + 1 not in st:
                    continue
                a, b = st[r], st[r + 1]
                sent = bisect.bisect_left(sends, b) > bisect.bisect_left(sends, a)
                for k in (mp, "*all*"):
                    by[k][r][0].append(b - a)
                    by[k][r][2 if sent else 1].append(b - a)
    nrec["*all*"] = sum(nrec.values())
    return by, nrec, fail


def rounds_main(search_files, maps=()):
    """The recorded round lengths, every map and each map of ``maps`` (none: each with 4 records or more)."""
    by, nrec, fail = recorded_rounds()
    print(f"# Recorded round lengths (ticks), {nrec['*all*']} records\n")
    print("Records per map: " + ", ".join(f"{k} {v}" for k, v in sorted(nrec.items()) if k != "*all*") + "\n")
    for mp in ["*all*"] + (list(maps) or sorted(k for k in by if k != "*all*" and nrec[k] >= 4)):
        print(f"## {mp} ({nrec[mp]} records)\n")
        print("| round | all: median (min-max, n) | no bloons sent by either seat | bloons sent | fail-safe | at it |")
        print("|---|---|---|---|---|---|")
        for r in range(1, LAST_ROUND + 1):
            a, c, d = by[mp][r]
            at = f"{sum(n >= fail[r] - 1 for n in a) / len(a):.0%}" if a else "-"
            print(f"| {r} | {q(a)} | {q(c)} | {q(d)} | {fail[r]} | {at} |")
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
    ap.add_argument("what", choices=("spots", "rounds", "merge", "noise", "summary", "sources", "more", "add", "farms",
                                           "late", "late-add", "late-summary", "late-noise", "late-combined", "reaction",
                                           "snaps"))
    ap.add_argument("--n-cover", type=int, default=12, help="more: N_COVER of the larger table")
    ap.add_argument("inputs", nargs="*", help="merge: the spots --out files")
    ap.add_argument("--maps", nargs="*", default=(), help="map or map:side (both sides when no side)")
    ap.add_argument("--cap", type=int, default=20)
    ap.add_argument("--seeds", nargs="*", type=int, default=[1], help="MatchConfig seeds; each test's mean")
    ap.add_argument("--quiet", action="store_true", help="no per-spot tables")
    ap.add_argument("--search", nargs="*", default=(), help="search JSON files (rounds)")
    ap.add_argument("--out", default=None, help="spots: the per-spot data as JSON (written after every side); merge: "
                                                "the file merged into (default spot_strength.json)")
    a = ap.parse_args(argv)
    if a.what == "rounds":
        rounds_main(a.search, a.maps)
        return 0
    if a.what == "merge":
        return merge(a.inputs, a.seeds, Path(a.out) if a.out else DATA)
    if a.what == "noise":
        return noise(a.inputs)
    if a.what == "summary":
        return summary()
    if a.what == "snaps":
        return snaps(a.inputs)
    if a.what == "reaction":
        return reaction(a.inputs)
    if a.what == "late":
        sides = [tuple(m.split(":")) if ":" in m else (m, s) for m in a.maps for s in
                 ((None,) if ":" in m else ("left", "right"))]
        return late(sides, a.seeds, a.out)
    if a.what == "late-add":
        return late_add(a.inputs)
    if a.what == "late-summary":
        return late_summary()
    if a.what == "late-combined":
        return late_combined([tuple(m.split(":")) for m in a.maps])
    if a.what == "late-noise":
        return late_noise(a.inputs)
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


def merge(inputs, seeds, dest=DATA):
    """The per-run JSONs of ``spots --out`` into ``dest`` (``merge --out``; default :data:`DATA`): the map sides in
    ``inputs`` are added or replace their old rows (``late`` entries included: ``late`` / ``late-add`` again), every
    other side of ``dest`` (when it does not exist: of :data:`DATA`) is kept, and so is its header; with neither file,
    a header (tool version, tests, configs, seeds, ranking rules)."""
    base = dest if dest.is_file() else DATA
    old = json.loads(base.read_text(encoding="utf-8")) if base.is_file() else {}
    maps = old.get("maps", {})
    n0 = sum(len(v) for v in maps.values())
    for f in inputs:
        for run in json.loads(Path(f).read_text(encoding="utf-8"))["runs"]:
            maps.setdefault(run["map"], {})[run["side"]] = run["configs"]
    head = old.get("header") or {"tool": VERSION, "written_by": "tools/spot_facts.py spots --out F ...; spot_facts.py merge F ...",
            "seeds": list(seeds), "tests": {t[0]: (f"round {t[1]}'s natural waves alone" if isinstance(t[1], int)
                                                   else f"{t[2]} x {t[1]} sent in round {SEND_ROUND}, no natural waves")
                                            for t in TESTS},
            "configs": {lab: f"{tw} bought {list(seq)} (path order)" for tw, lab, seq in CONFIGS},
            "spots": "atoms.AtomSource spot table of search.Game(map, side, 1), in its order, at most 20 per type",
            "ranks": {"rank": "total lives lost over the six tests, ties: more pops", "rank_natural":
                      "lives lost in r2-r4", "rank_sends": "lives lost to the three sends"},
            "lives": "mean over the seeds of the field's lives lost in each test (one tower alone, lives 100000)"}
    dest.write_text(json.dumps({"header": head, "maps": dict(sorted(maps.items()))}, indent=1) + "\n",
                    encoding="utf-8")
    print(f"wrote {dest}: {len(maps)} maps, {sum(len(v) for v in maps.values())} sides (before: {n0} sides, "
          f"from {base})", flush=True)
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
    """``placement.pro_provenance`` of the map side (the one classification of the pro spots)."""
    from bloonsim.maps_ai.placement import pro_provenance
    from ladder_lib.search import arena

    return pro_provenance(arena()[0], name, side)


def is_rec(s):
    from bloonsim.maps_ai.placement import recorded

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
    (``search.Game``'s, ``search.N_COVER``), measured as :func:`spots_side` measures (one seed): per run the rows for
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


def farms(maps):
    """Per map side the farms the search's farm spots hold (``Game``'s ``AtomSource``: the farm chain clear of the
    measured best defence spots), the ``atoms.FARM_KEEP_CLEAR`` level the chain ended on, and the farm spots."""
    import re
    from types import SimpleNamespace

    import ladder_lib.atoms as AT
    from ladder_lib.params import LadderParams
    from ladder_lib.search import Game

    print("| map | side | farms held | keep-clear level | farm spots |\n|---|---|---|---|---|")
    for name in maps:
        for side in ("left", "right"):
            with contextlib.redirect_stdout(io.StringIO()):
                src = Game(name, side, 1, LadderParams()).src
            stand = []
            for x, y, _w in src.spots.get("BananaFarm") or ():
                if not src._overlaps("BananaFarm", (x, y), stand):
                    stand.append(SimpleNamespace(type_name="BananaFarm", x=x, y=y))
            short = [int(m[1]) for n in src.notes if (m := re.match(r"farm chain BananaFarm keep-clear level (\d+): (\d+)", n))
                     and int(m[2]) < AT.FARM_MIN]
            level = min(max(short) + 1, len(AT.FARM_KEEP_CLEAR) - 1) if short else 0
            spots = " ".join(f"{s.x:.0f},{s.y:.0f}" for s in stand)
            print(f"| {name} | {side} | {len(stand)} | {level} | {spots} |", flush=True)
    return 0


#: candidate late tests (name, natural round | send, count, regrow, send round), as ``one`` takes them
LATE_ALL = (("r14", 14, 0), ("r16", 16, 0), ("RainbowR1", "RainbowGroup1", 1, True, 18),
            ("RainbowR3", "RainbowGroup1", 3, True, 18), ("Ceramic3", "CeramicGroup1", 3, False, 18),
            ("Ceramic6", "CeramicGroup1", 6, False, 18), ("MOAB1", "MOABSpaced1", 1, False, 18))
#: the late test set (``late``): the ``LATE_ALL`` tests whose RBE leaked spreads over the spots of snowy_castle left
#: without every spot leaking all of it (r14, r16: 0 for Apprentice 2/3; Ceramic3: narrower than Ceramic6)
LATE = tuple(t for t in LATE_ALL if t[0] in ("RainbowR1", "RainbowR3", "Ceramic6", "MOAB1"))
#: (tower, early config of the rows, late config, upgrades bought in path order, the upgrades for the MOAB test:
#: Chipper 2/1 leaks the whole MOAB on every spot of snowy_castle left and Apprentice 2/3 on most of baggage_claim's;
#: Chipper 3/1 and Apprentice 2/4 are used there)
LATE_CONFIGS = (("MonkeyApprentice", "A0/0", "A2/3", (0, 0, 1, 1, 1), (0, 0, 1, 1, 1, 1)),
                ("Bloonchipper", "C0/0", "C2/1", (0, 0, 1), (0, 0, 0, 1)))


def late(sides, seeds, out):
    """Per map side and late config, every measured spot of ``spot_strength.json`` (the early config's rows: the
    table and the added coverage spots) with the tower alone (``one``, lives 100000: the lives lost are the RBE
    leaked, never capped) against each test of ``LATE``, the mean over ``seeds`` (``MatchConfig.seed``). Printed per
    config: each test's spread over the spots (min / median / max) and Spearman rho of each test and of the total
    with the early total. ``out``: {map: {side: {early config: [{x, y, lives, lives_per_seed, total}]}}} written
    after every side."""
    import dataclasses

    from ladder_lib.params import LadderParams
    from ladder_lib.search import Game

    data = json.loads(DATA.read_text(encoding="utf-8"))["maps"]
    res_all: dict = {}
    f2 = lambda v: "-" if v is None else f"{v:+.2f}"  # noqa: E731
    for name, side in sides:
        with contextlib.redirect_stdout(io.StringIO()):
            g = Game(name, side, 1, LadderParams())
        cfgs = [dataclasses.replace(g.root.state.config, seed=int(s)) for s in seeds]
        for tower, label, late_label, seq, moab in LATE_CONFIGS:
            rows = sorted(data[name][side][label], key=lambda r: r["rank"])
            got = []
            for r in rows:
                per = {t[0]: [one(g.gd, c, tower, moab if str(t[1]).startswith("MOAB") else seq, r["x"], r["y"], t)[0]
                              for c in cfgs] for t in LATE}
                lives = {k: S.fmean(v) for k, v in per.items()}
                got.append({"x": r["x"], "y": r["y"], "lives": lives, "lives_per_seed": per,
                            "total": round(sum(lives.values()), 2)})
            res_all.setdefault(name, {}).setdefault(side, {})[label] = got
            early = [r["total"] for r in rows]
            spread = " ".join(f"{t[0]} {min(v)}/{S.median(v)}/{max(v)}" for t in LATE
                              for v in [[x["lives"][t[0]] for x in got]])
            print(f"{name} {side} {late_label} ({len(rows)} spots) min/median/max: {spread}; rho with {label}: "
                  + " ".join(f"{t[0]} {f2(spearman([x['lives'][t[0]] for x in got], early))}" for t in LATE)
                  + f" total {f2(spearman([x['total'] for x in got], early))}", flush=True)
        if out:
            Path(out).write_text(json.dumps(res_all), encoding="utf-8")
    return 0


def late_summary():
    """Per early config with ``late`` rows, over the map sides, the rows ``placement.measured_spots`` keeps (no
    recording-derived spot): Spearman rho of the early and late totals (median, min, max); the sides whose early
    top 3 holds the late best and whose late top 3 holds the early best; per side k = the early position of the late
    best (the early top k holds both bests; 1: the same spot)."""
    from bloonsim.maps_ai.placement import STRENGTH, pro_provenance, recorded

    from ladder_lib.search import arena

    gd = arena()[0]
    d = json.loads(DATA.read_text(encoding="utf-8"))["maps"]
    for t, label in STRENGTH.items():
        rhos, e3, l3, ks = [], 0, 0, []
        for name in sorted(d):
            for side in ("left", "right"):
                prov = pro_provenance(gd, name, side)
                rows = [r for r in d[name][side].get(label, ()) if "late" in r
                        and not recorded(prov.get((t, round(r["x"]), round(r["y"])), ""))]
                if len(rows) < 3:
                    continue
                early = sorted(rows, key=lambda r: r["rank"])
                late_ = sorted(rows, key=lambda r: r["late"]["rank_late"])
                rho = spearman([r["total"] for r in rows], [r["late"]["total"] for r in rows])
                if rho is not None:
                    rhos.append(rho)
                e3 += late_[0] in early[:3]
                l3 += early[0] in late_[:3]
                k = early.index(late_[0]) + 1
                ks.append((k, f"{name} {side}"))
                print(f"{label} {name} {side}: early best {early[0]['x']:.0f},{early[0]['y']:.0f} late best "
                      f"{late_[0]['x']:.0f},{late_[0]['y']:.0f} k {k} rho {rho if rho is None else round(rho, 2)}")
        n = len(ks)
        print(f"== {label}: {n} sides; rho early vs late median {S.median(rhos):+.2f} min {min(rhos):+.2f} max "
              f"{max(rhos):+.2f}; early top 3 holds the late best {e3}/{n}; late top 3 holds the early best {l3}/{n}; "
              f"k: " + ", ".join(f"{v} x{sum(1 for k, _s in ks if k == v)}" for v in sorted({k for k, _s in ks})))
    return 0


def late_combined(show=()):
    """Per early config, over the map sides, the rows ``placement.measured_spots`` keeps ordered by rank +
    rank_late (ties: rank): the first spot's extra early total over the early best and extra late total over the late
    best (median, worst), and the sides whose top 3 / top 5 hold the early best and the late best. ``show``:
    (map, side) whose first five ``measured_spots`` are printed with both ranks."""
    from bloonsim.maps_ai.placement import STRENGTH, measured_spots, pro_provenance, recorded

    from ladder_lib.search import arena

    gd = arena()[0]
    d = json.loads(DATA.read_text(encoding="utf-8"))["maps"]
    for name, side in show:
        for t, label in STRENGTH.items():
            at = {(round(r["x"], 1), round(r["y"], 1)): r for r in d[name][side][label]}
            print(f"{name} {side} {t}: " + "; ".join(
                f"{x:.0f},{y:.0f} rank {at[(round(x, 1), round(y, 1))]['rank']} rank_late "
                f"{at[(round(x, 1), round(y, 1))]['late']['rank_late']}" for x, y in measured_spots(gd, name, side, t)[:5]))
    for t, label in STRENGTH.items():
        ee, el, hold = [], [], defaultdict(int)
        for name in sorted(d):
            for side in ("left", "right"):
                prov = pro_provenance(gd, name, side)
                rows = [r for r in d[name][side].get(label, ()) if "late" in r
                        and not recorded(prov.get((t, round(r["x"]), round(r["y"])), ""))]
                comb = sorted(rows, key=lambda r: (r["rank"] + r["late"]["rank_late"], r["rank"]))
                eb, lb = min(rows, key=lambda r: r["rank"]), min(rows, key=lambda r: r["late"]["rank_late"])
                ee.append(comb[0]["total"] - eb["total"])
                el.append(comb[0]["late"]["total"] - lb["late"]["total"])
                for k in (3, 5):
                    hold[f"top {k} holds the early best"] += eb in comb[:k]
                    hold[f"top {k} holds the late best"] += lb in comb[:k]
        print(f"== {label}: {len(ee)} sides; combined first vs early best: extra early lives median {S.median(ee):.1f} "
              f"worst {max(ee):.1f}; vs late best: extra late RBE median {S.median(el):.1f} worst {max(el):.1f}; "
              + ", ".join(f"{k} {v}" for k, v in hold.items()))
    return 0


def late_noise(inputs):
    """Per ``late`` output file, side and config: Spearman rho of each seed's total with the mean total over the
    seeds, and whether the seed's best spot is the mean's best."""
    for f in inputs:
        for name, sides in json.loads(Path(f).read_text(encoding="utf-8")).items():
            for side, cfgs in sides.items():
                for label, got in cfgs.items():
                    mean = [x["total"] for x in got]
                    best = min(range(len(got)), key=lambda i: mean[i])
                    for k in range(len(next(iter(got[0]["lives_per_seed"].values())))):
                        tot = [sum(v[k] for v in x["lives_per_seed"].values()) for x in got]
                        rho = spearman(tot, mean)
                        print(f"{name} {side} {label} seed #{k + 1}: rho with the mean "
                              f"{'-' if rho is None else f'{rho:+.3f}'}, same best "
                              f"{min(range(len(got)), key=lambda i: tot[i]) == best}")
    return 0


def late_add(inputs):
    """``late`` output files into ``spot_strength.json``: per row of the early config a ``late`` entry (lives per
    test, lives per seed, total, ``rank_late``: 1.. by total, ties in the row's early rank order); header ``late``."""
    d = json.loads(DATA.read_text(encoding="utf-8"))
    n = 0
    for f in inputs:
        for name, sides in json.loads(Path(f).read_text(encoding="utf-8")).items():
            for side, cfgs in sides.items():
                for label, got in cfgs.items():
                    rows = d["maps"][name][side][label]
                    at = {(round(r["x"], 1), round(r["y"], 1)): r for r in rows}
                    for x in got:
                        at[(round(x["x"], 1), round(x["y"], 1))]["late"] = {
                            "lives": x["lives"], "lives_per_seed": x["lives_per_seed"], "total": x["total"]}
                        n += 1
                    order = sorted((r for r in rows if "late" in r), key=lambda r: (r["late"]["total"], r["rank"]))
                    for k, r in enumerate(order):
                        r["late"]["rank_late"] = k + 1
    late_cfg = {lab: f"{t} bought {list(seq)} (path order); the MOAB test: bought {list(moab)}"
                for t, _l, lab, seq, moab in LATE_CONFIGS}
    d["header"]["late"] = {
        "configs": late_cfg, "of_rows": {lab: early for _t, early, lab, _s, _m in LATE_CONFIGS},
        "tests": {t[0]: (f"round {t[1]}'s natural waves alone" if isinstance(t[1], int) else
                         f"{t[2]} x {t[1]}{' regrow' if t[3] else ''} sent in round {t[4]}, no natural waves")
                  for t in LATE},
        "lives": "mean over the seeds of the RBE leaked (lives lost, lives 100000) in each test, one tower alone",
        "seeds": "MatchConfig.seed 1.. (as many as lives_per_seed holds)",
        "total": "sum of the tests' lives", "rank_late": "1.. by total among the config's rows, ties: early rank",
        "written_by": "tools/spot_facts.py late --maps ... --out F; spot_facts.py late-add F ..."}
    DATA.write_text(json.dumps(d, indent=1), encoding="utf-8")
    print(f"late rows added: {n}")
    return 0


def reaction(dirs):
    """Every new-tower answer taken (``answer taken: new <tower> at x,y`` and its ``PlaceTower`` issued in the same
    record) in the decision logs under ``dirs`` written today: the spot's measured rank and total
    (``spot_strength.json``, A0/0 / C0/0, the nearest row within 8 px) against the best-ranked measured spot free at
    that moment: overlapping (planner footprints) no tower placed before in the log and no open plan buy spot of the
    record's queue (the first open defence spot of the same type excepted: the answer may take it, ``react.answers``).
    Sells are not tracked (a sold tower counts as standing)."""
    import datetime

    from bloonsim.decision_core.plan import NAMES
    from bloonsim.fork.pool import loads
    from bloonsim.live.declog import iter_log
    from bloonsim.maps_ai import placement as PL

    from bloonsim.maps_ai.placement import STRENGTH
    from ladder_lib.search import arena

    gd = arena()[0]
    data = json.loads(DATA.read_text(encoding="utf-8"))["maps"]
    inv = {v: k for k, v in NAMES.items()}
    today = datetime.date.today()
    planners, out, commits, sells = {}, [], defaultdict(int), 0
    place = re.compile(r"PlaceTower\(tower='(\w+)', x=([-\d.e]+), y=([-\d.e]+)")
    taken = re.compile(r"answer taken: new (\w+) at (-?\d+),(-?\d+)")
    qspot = re.compile(r"^(economy|defence): ([A-Za-z ]+) at (-?\d+),(-?\d+)")
    dirs = [g for d in dirs for g in (Path(d).parent.glob(Path(d).name) if "*" in d else (Path(d),))]
    files = sorted(f for d in dirs for f in Path(d).rglob("*.jsonl.gz")
                   if datetime.date.fromtimestamp(f.stat().st_mtime) == today)
    for f in files:
        lj = f.with_name(f.name.replace(".jsonl.gz", ".ladder.json"))
        if not lj.exists():
            continue
        lad = json.loads(lj.read_text(encoding="utf-8"))
        commit = str(lad.get("commit") or "?")[:8]
        # the bot's map side: its side of the first saved state (``ladder_lib.game``)
        sd = loads((lj.parent / next(iter(lad["states"].values()))).read_bytes(), gd).sides[int(lad["bot_slot"])]
        name, side = str(sd.map_name), str(sd.map_side)
        standing = []
        for r in iter_log(f):
            if r.get("type") != "plan" or name not in data:
                continue
            pend = {(inv.get(a, a), int(x), int(y)) for a, x, y in
                    (taken.search(w).groups() for w in r.get("weighing") or () if taken.search(w))}
            for a in r.get("acts") or ():
                sells += a.startswith("SellTower")
                m = place.search(a)
                if not m:
                    continue
                t, x, y = m.group(1), float(m.group(2)), float(m.group(3))
                hit = t in STRENGTH and any(p[0] == t and abs(p[1] - x) <= 1 and abs(p[2] - y) <= 1 for p in pend)
                if hit:
                    key = (name, side)
                    if key not in planners:
                        planners[key] = PL._place_planner(gd, name, side,
                                                          ("BananaFarm", "Bloonchipper", "MonkeyApprentice"), 8.0)
                    sp = planners[key]
                    plan = [(inv.get(q.group(2), q.group(2)), float(q.group(3)), float(q.group(4)), q.group(1))
                            for q in map(qspot.match, r.get("queue") or ()) if q]
                    mine = next((i for i, p in enumerate(plan) if p[0] == t and p[3] == "defence"), None)
                    block = [(sp.geom.footprints.get(a), (bx, by)) for a, bx, by in standing] + \
                            [(sp.geom.footprints.get(p[0]), (p[1], p[2])) for i, p in enumerate(plan) if i != mine]
                    fp = sp.geom.footprints.get(t)
                    rows = sorted(data[name][side][STRENGTH[t]], key=lambda q: q["rank"])
                    best = next((q for q in rows if not any(
                        ofp is not None and sp.geom.overlaps(fp, (q["x"], q["y"]), ofp, op) for ofp, op in block)), None)
                    near = min(rows, key=lambda q: math.hypot(q["x"] - x, q["y"] - y))
                    me = near if math.hypot(near["x"] - x, near["y"] - y) <= 8 else None
                    out.append((f.parent.parent.parent.name, name, side, r["round"], t, x, y, me, best, len(rows)))
                    commits[commit] += 1
                standing.append((t, x, y))
    print("| log | map | side | round | tower | spot | its rank / total | best free rank / total | gap lives |\n"
          "|---|---|---|---|---|---|---|---|---|")
    gaps = []
    for lg, name, side, rnd, t, x, y, me, best, n in out:
        gap = None if me is None or best is None else round(me["total"] - best["total"], 2)
        if gap is not None:
            gaps.append(gap)
        print(f"| {lg} | {name} | {side} | {rnd} | {NAMES[t]} | {x:.0f},{y:.0f} | "
              + (f"{me['rank']}/{n} {me['total']}" if me else "unmeasured") + " | "
              + (f"{best['rank']} {best['total']}" if best else "-") + f" | {gap if gap is not None else '-'} |")
    print(f"\n{len(out)} new-tower answers in {len(files)} logs (commits {dict(commits)}; sells seen {sells}); "
          f"measured {len(gaps)}; the best free one {sum(1 for g in gaps if g <= 0)}; gap median "
          f"{S.median(gaps) if gaps else '-'} worst {max(gaps) if gaps else '-'} lives")
    return 0


def snaps(dirs, rounds=("10", "14")):
    """Per ladder game (``*.ladder.json`` under ``dirs``): the bot's lives and liquid at the ends of ``rounds``
    (``snaps``), the slowest think and the forks (the file's first ``"forks"``)."""
    print("| seat | " + " | ".join(f"r{k} lives / liquid" for k in rounds) + " | slowest think s | forks |\n|---|"
          + "---|" * (len(rounds) + 2))
    for f in sorted(g for d in dirs for g in Path(d).rglob("*.ladder.json")):
        text = f.read_text(encoding="utf-8")
        d, m = json.loads(text), re.search(r'"forks":\s*(\d+)', text)
        cells = [(lambda b: f"{b['lives']} / {b['liquid']:.0f}" if b else "-")(
            ((d.get("snaps") or {}).get(k) or {}).get("bot")) for k in rounds]
        print(f"| {d.get('seat')} | " + " | ".join(cells) + f" | {d.get('slowest_think_s')} | "
              f"{m.group(1) if m else '-'} |")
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
