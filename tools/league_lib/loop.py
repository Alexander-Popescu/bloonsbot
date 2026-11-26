"""League loop: the champion's parameter genome is mutated, its children play the league's scripts on the same games
as the champion, and a paired sequential test with a holdout promotes at most one child per generation.

    init  --run NAME --maps M ... | all --table params.json --league seed.json [--members NAME ...] [--seed S]
    step  --run NAME --generations N --workers W --maps-per-batch 1 --children 8 --cap 8 [--max-round 8]
          [--margin 540] [--arena MOD:FN] [--dry]
    table --run NAME
    plan  --run NAME [--children 8 --maps-per-batch 1 --cap 8 --seconds-per-game S --workers W]
    --fake

**Store** ``<main checkout>/game_data/league_loop/<run>/``: ``league.json`` (maps, parameter table, members
``{spec, kind: champion | past | script, gen, parent}``), ``games.jsonl`` (append-only, one line per finished game:
``a, b, map, seed, max_round, version, gen, result``; a line cut by a kill mid-write is dropped by :func:`load`),
``state.json`` (generation, champion, the RNG state at the generation's start, ``open``: the settings of the
generation in progress), ``generations.jsonl`` (one summary line per generation). A bot's name is the first 10 hex
of ``version.params_sha256`` of its spec without ``name``; a script spec is kept as given. A game's key is ``(a, b,
map, seed, max_round, version)``; a key in ``games.jsonl`` is never played again. ``version`` is :func:`code_hash`
(``version.league_code_hash`` with :data:`CODE_GLOBS` and the engine's build stamp); ``step`` refuses to start while
one of those files has uncommitted changes, or when the engine has no build stamp.

**Arena** (``league_lib.arena.play``): ``a``'s slot is ``seed % 2`` (slot 0 hosts), its side the left when
``(seed // 2) % 2`` is 0, the engine seed ``seed // 4``. A result with ``why == "error"`` whose error names a
player (``a (slot N) ...`` / ``b (slot N) ...``) is that player's loss and is stored; any other error result, or an
exception raised by ``play``, is a harness error: never stored, the run stops and prints it. ``main`` re-runs itself
through ``version.game_cmd`` / ``game_env`` when string hashes are not fixed, so the pool's workers (spawned from
that process) have them fixed.

**Exact checks** (:func:`exact_checks`, in this process, not stored), before the first generation and whenever the
code hash is not the one they last passed on (``state.json`` ``checked``): (i) champion against the first test
opponent on the run's first map, seed 0, then seed 4, then seed 0 again: the two seed-0 games identical (winner, lives,
money, score, end tick); (ii) champion against an exact copy, ``play(x, y, m, 0)`` and ``play(y, x, m, 3)`` (each
seat keeps its slot and side): the same game. A difference stops the run.

**Generation** (:func:`schedule`, a pure function of the files: a stopped run resumes with the same games in the
same order, and the worker count changes nothing). From the generation's RNG state: ``children`` children
(:func:`mutate`) and a permutation of the run's maps: selection batch b takes its ``maps_per_batch`` maps from the
first ``cap x maps_per_batch``, a holdout the next ones after them (cycling there), so no map is in two selection
batches and no holdout map was in a selection batch (engine seeds barely change a game: the maps are what makes
the observations independent). The test opponents are the members of kind ``script``; a batch is every script on
each of its maps, one fresh k per (script, map), played by the candidate as ``a`` on seeds 4k .. 4k + 3 (both sides
x host and guest): ``4 x scripts x maps_per_batch`` games; child and champion play the same list; ``cap`` is in
batches. Per child, a pair is its game and the champion's on the same key: a child win when the child won (``winner
== 0``) and the champion did not, or both have the same winner and the child's ``score[0]`` beats the champion's by
more than ``margin``; a loss in the mirror cases; else concordant (each decision prints how many pairs the winner
and how many the score decided). ``SPRT(0, 70.4, 0.05 / children, 0.05)`` (0.5 vs 0.6) runs on the discordant
pairs: H0 or ``cap`` batches = dropped; of the children at H1 the highest LLR plays a holdout batch with the
champion, and a second one when the first has fewer than 6 discordant pairs; it is promoted when its discordant
wins there exceed its losses, else dropped (the other H1 children go on). Then the lower half by LLR is dropped (successive halving) and the next batch is drawn. The old
champion stays in the league as ``past`` (not a test opponent). A game against a script ends at the script's own
``max_round``; ``--max-round`` is the exact checks' and that of an opponent without one.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib
import io
import json
import math
import multiprocessing as mp
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (str(ROOT), str(HERE.parent)):
    if p not in sys.path:
        sys.path.append(p)

from bloonsim.league import paths  # noqa: E402
from bloonsim.league import stats as S  # noqa: E402
from bloonsim.league import version as V  # noqa: E402

SPRT = S.SPRT(elo0=0.0, elo1=400.0 * math.log10(0.6 / 0.4), alpha=0.05, beta=0.05)
SIGMA = 0.25  # the log-normal step's sd (an additive step of SIGMA * (hi - lo) for a parameter at or below 0)
DEFAULTS = {"children": 8, "maps_per_batch": 1, "cap": 8}
CODE_GLOBS = ("bloonsim/decision_core/*.py", "bloonsim/decision_core/plans/*.json", "tools/league_lib/*.py",
              "bloonsim/engine/**/*.py", "bloonsim/match/**/*.py", "bloonsim/fast/*.py")
TEST_KINDS = ("script",)


def store() -> Path:
    return paths.main_checkout() / "game_data" / "league_loop"


def named(spec: dict) -> dict:
    if spec["kind"] != "bot":
        return spec
    return dict(spec, name=V.params_sha256({k: v for k, v in spec.items() if k != "name"})[:10])


def code_files(root: Path) -> list:
    return sorted(set(V.league_code_files(root)) | {str(p.relative_to(root)) for g in CODE_GLOBS for p in root.glob(g)})


def code_hash(root: Path, stamp: dict) -> str:
    """sha256 of ``version.league_code_hash(root)``, the :data:`CODE_GLOBS` files (path and contents) and the engine
    build stamp ``stamp``: a commit that changes none of them (docs) keeps the hash, so no game is replayed."""
    h = hashlib.sha256(V.league_code_hash(root).encode())
    for rel in sorted({str(p.relative_to(root)) for g in CODE_GLOBS for p in root.glob(g)}):
        h.update(rel.encode() + b"\0" + (root / rel).read_bytes() + b"\0")
    h.update(json.dumps(stamp, sort_keys=True).encode())
    return h.hexdigest()


def won(r: dict) -> bool:
    return r.get("winner") == 0


def outcome(rc: dict, rh: dict, margin: float) -> int:
    """+1 / -1 / 0: the child's game ``rc`` against the champion's ``rh`` on the same key (module docstring)."""
    if won(rc) != won(rh):
        return 1 if won(rc) else -1
    if rc.get("winner") != rh.get("winner"):
        return 0
    d = (rc.get("score") or [0])[0] - (rh.get("score") or [0])[0]
    return 1 if d > margin else -1 if d < -margin else 0


def same(r1: dict, r2: dict, swapped: bool) -> bool:
    """Two results of one game: the same winner, lives, money, score and end tick (``swapped``: ``r2``'s ``a`` is
    ``r1``'s ``b``)."""
    f = (lambda x: list(x or [])[::-1]) if swapped else (lambda x: list(x or []))
    w = r2.get("winner")
    return (r1.get("winner") == (None if w is None else (1 - w if swapped else w)) and r1.get("tick") == r2.get("tick")
            and all(list(r1.get(k) or []) == f(r2.get(k)) for k in ("lives", "money", "score")))


def exact_checks(play, champ: dict, opp: dict, m: str, R: int) -> tuple[bool, list]:
    """(passed, lines) of the exact checks (module docstring)."""
    import copy
    x0, _, x1 = (play(champ, opp, m, s, R) for s in (0, 4, 0))
    twin = copy.deepcopy(champ)
    s0, s3 = play(champ, twin, m, 0, R), play(twin, champ, m, 3, R)
    if any(harness_error(r) for r in (x0, x1, s0, s3)):
        raise RuntimeError(f"a check game ended in a harness error: {[r.get('errors') for r in (x0, x1, s0, s3)]}")
    out, ok = [], True
    for what, r1, r2, sw in (("(i) the same game twice in one process, another between", x0, x1, False),
                             ("(ii) champion and its copy as play(x, y, seed 0) and play(y, x, seed 3)", s0, s3, True)):
        good = same(r1, r2, sw)
        ok &= good
        out.append(f" check {what}: {'PASS' if good else 'STOP'}")
        for r in (r1, r2):
            out.append("   " + json.dumps({k: r.get(k) for k in ("winner", "why", "a_side", "a_host", "tick", "lives",
                                                                  "money", "score")}, sort_keys=True))
    return ok, out


def harness_error(r: dict) -> bool:
    return r.get("why") == "error" and not any(str(e)[:8] in ("a (slot ", "b (slot ") for e in r.get("errors") or [])


# ---------------------------------------------------------------------------------------------------------- store
def load(run: str, version: str) -> dict:
    d = store() / run
    f = d / "games.jsonl"
    raw = f.read_bytes() if f.is_file() else b""
    if raw and not raw.endswith(b"\n"):  # a line cut by a kill mid-write: dropped (its game is played again)
        raw = raw[:raw.rfind(b"\n") + 1]
        with open(f, "r+b") as h:
            h.truncate(len(raw))
    lines = [json.loads(x) for x in raw.decode().splitlines() if x.strip()]
    return {"dir": d, "version": version, "lines": lines,
            "res": {(x["a"], x["b"], x["map"], x["seed"], x["max_round"], x["version"]): x["result"] for x in lines},
            "league": json.loads((d / "league.json").read_text()), "state": json.loads((d / "state.json").read_text())}


def init(run: str, maps: list, table: list, seed_specs: list, seed: int = 0) -> None:
    d = store() / run
    if (d / "state.json").exists():
        raise SystemExit(f"{d}: the run exists")
    members, champ = [], None
    for s in map(named, seed_specs):
        kind = "script" if s["kind"] != "bot" else "past" if champ else "champion"
        champ = champ or (s["name"] if kind == "champion" else None)
        members.append({"spec": s, "kind": kind, "gen": 0, "parent": None})
    if champ is None or len({m["spec"]["name"] for m in members}) != len(members):
        raise SystemExit("the seed league needs a bot (the first is the champion) and distinct names")
    V.write_json(d / "league.json", {"maps": list(maps), "table": table, "members": members})
    V.write_json(d / "state.json", {"gen": 0, "champion": champ, "open": None,
                                    "rng": np.random.Generator(np.random.PCG64(seed)).bit_generator.state})


# ------------------------------------------------------------------------------------------------------- mutation
def _step(x, t: dict, rng):
    lo, hi = t["lo"], t["hi"]
    y = x * math.exp(SIGMA * rng.standard_normal()) if x > 0 else x + SIGMA * (hi - lo) * rng.standard_normal()
    y = min(hi, max(lo, y))
    if not t.get("int"):
        return float(f"{y:.6g}")
    y = int(round(y))
    return int(min(hi, max(lo, y + (1 if rng.random() < 0.5 else -1)))) if y == x else y


def mutate(spec: dict, table: list, rng, n: int) -> list:
    """``n`` distinct children of a bot spec: each parameter is stepped with probability ``2 / len(table)`` (at
    least one), clipped to [lo, hi], ints rounded; everything else in the spec (the plan) is copied."""
    out, seen, p = [], {spec["name"]}, min(1.0, 2.0 / len(table))
    for _ in range(100 * n):
        if len(out) == n:
            break
        params = dict(spec["params"])
        for t in [t for t in table if rng.random() < p] or [table[int(rng.integers(len(table)))]]:
            params[t["name"]] = _step(params.get(t["name"], t["default"]), t, rng)
        kid = named(dict(spec, params=params))
        if kid["name"] not in seen:
            seen.add(kid["name"])
            out.append(kid)
    return out


# --------------------------------------------------------------------------------------------------- the schedule
def scripts(lg: dict) -> list:
    """The test opponents' names."""
    return [m["spec"]["name"] for m in lg["members"] if m["kind"] in TEST_KINDS]


def schedule(run: dict, cfg: dict):
    """(games to play as (key, a spec, b spec), None, log) while the generation waits for games, else ([], outcome,
    log)."""
    st, lg, res = run["state"], run["league"], run["res"]
    g, champ = st["gen"], st["champion"]
    spec = {m["spec"]["name"]: m["spec"] for m in lg["members"]}
    rng = np.random.Generator(np.random.PCG64())
    rng.bit_generator.state = st["rng"]
    kids = mutate(spec[champ], lg["table"], rng, cfg["children"])
    sp = {**spec, **{k["name"]: k for k in kids}}
    ops, R, v, mg, k = scripts(lg), cfg["max_round"], run["version"], cfg.get("margin", 0.0), cfg["maps_per_batch"]
    sprt = S.SPRT(SPRT.elo0, SPRT.elo1, SPRT.alpha / cfg["children"], SPRT.beta)  # alpha shared by the children
    perm = [lg["maps"][int(j)] for j in rng.permutation(len(lg["maps"]))]  # selection maps first, holdout maps after
    sel, tail, n_hold = perm[:cfg["cap"] * k], perm[cfg["cap"] * k:], [0]
    used, keys = set(), []
    log = [f"gen {g} code {v[:12]} champion {champ} children " + " ".join(c["name"] for c in kids),
           f" selection maps by batch {[sel[j * k:(j + 1) * k] for j in range(cfg['cap'])]}, holdout maps from {tail}"]

    def seed():
        s = 4 * int(rng.integers(2 ** 29))
        while s in used:
            s = 4 * int(rng.integers(2 ** 29))
        used.add(s)
        return s

    def draw(what, b=None):  # selection batch b: its maps of ``sel``; else a holdout: the next maps of ``tail``
        if b is not None:
            ms = sel[(b - 1) * k:b * k]
        else:
            ms = [tail[(n_hold[0] + j) % len(tail)] for j in range(k)]
            n_hold[0] += k
        out = [(o, m, seed()) for m in ms for o in ops]
        log.append(f" {what} maps {ms} games (opponent, map, seed 4k; the candidate is a on 4k .. 4k + 3) {out}")
        return out

    def games(c, pairs):  # a script's games end at its own max_round
        return [(c, o, m, x, int(sp[o].get("max_round") or R), v) for o, m, s in pairs for x in range(s, s + 4)]

    def play(groups):  # the missing games of these key lists, in order; [] when all are in
        for ks in groups:
            keys.extend(k for k in ks if k not in keys)
        return [(k, sp[k[0]], sp[k[1]]) for k in dict.fromkeys(k for ks in groups for k in ks) if k not in res]

    def wdl(ck, kk):
        o = [outcome(res[a], res[b], mg) for a, b in zip(kk, ck)]
        return S.WDL(o.count(1), o.count(0), o.count(-1))

    def by_winner(ck, kk):  # the decided pairs whose winners differ (the rest decided by score)
        return sum(won(res[a]) != won(res[b]) for a, b in zip(kk, ck))

    alive, ck_all, kk_all, b, best, test = list(range(len(kids))), [], {i: [] for i in range(len(kids))}, 1, None, None
    lo, hi = sprt.bounds
    pairs = draw("batch 1", 1)
    while True:
        ck = games(champ, pairs)
        kk = {i: games(kids[i]["name"], pairs) for i in alive}
        if todo := play([ck] + list(kk.values())):
            return todo, None, log
        ck_all = ck_all + ck
        nxt, ok = [], []
        for i in alive:
            kk_all[i] += kk[i]
            x = wdl(ck_all, kk_all[i])
            dx = S.WDL(x.w, 0, x.l)  # the discordant pairs only: a concordant pair says nothing about the difference
            llr, d = sprt.llr(dx), sprt.decide(dx)
            d = d or ("cap" if b >= cfg["cap"] else None)
            bw = by_winner(ck_all, kk_all[i])
            log.append(f"  child {kids[i]['name']} discordant {x.w}-{x.l} (by winner {bw}, by score {x.w + x.l - bw}) "
                       f"concordant {x.d} llr {llr:+.3f} [{lo:+.3f}, {hi:+.3f}] -> {d or 'continue'}")
            (ok if d == "H1" else nxt if d is None else []).append((-llr, i))
        ok.sort()
        if ok:
            i = ok[0][1]
            hp = draw("holdout")
            hc, hk = games(champ, hp), games(kids[i]["name"], hp)
            if todo := play([hc, hk]):
                return todo, None, log
            h = wdl(hc, hk)
            if h.w + h.l < 6:
                hp = draw("holdout 2 (fewer than 6 discordant pairs)")
                hc, hk = hc + games(champ, hp), hk + games(kids[i]["name"], hp)
                if todo := play([hc, hk]):
                    return todo, None, log
            h, x = wdl(hc, hk), wdl(ck_all, kk_all[i])
            ch = {n: [spec[champ]["params"].get(n), w] for n, w in kids[i]["params"].items()
                  if spec[champ]["params"].get(n) != w}
            hw = by_winner(hc, hk)
            words = (f"{kids[i]['name']}: selection discordant {x.w}-{x.l} concordant {x.d}; holdout discordant "
                     f"{h.w}-{h.l} (by winner {hw}, by score {h.w + h.l - hw}) concordant {h.d}; params "
                     + ", ".join(f"{n} {a} -> {w}" for n, (a, w) in ch.items()))
            test = {"child": kids[i]["name"], "selection": [x.w, x.d, x.l], "holdout": [h.w, h.d, h.l], "changes": ch}
            if h.w > h.l:
                best = kids[i]
                log.append(" promote " + words)
                break
            log.append(" holdout drops " + words)
            nxt += ok[1:]
        nxt.sort()
        alive = [i for _, i in nxt[:math.ceil(len(nxt) / 2)]]
        if len(nxt) > len(alive):
            log.append(f"  halving drops {' '.join(kids[i]['name'] for _, i in nxt[len(alive):])}")
        if not alive:
            log.append(" no child promoted")
            break
        b += 1
        pairs = draw(f"batch {b}", b)
    return [], {"kids": kids, "promoted": best, "test": test, "rng": rng.bit_generator.state, "keys": keys,
                }, log


# ------------------------------------------------------------------------------------------------------ reporting
def record(run: dict, name: str) -> dict:
    """{opponent: {map: WDL}} of ``name``'s games as ``a`` (self games left out)."""
    out: dict = {}
    for x in run["lines"]:
        if x["a"] == name and x["b"] != name:
            m = out.setdefault(x["b"], {})
            w = x["result"].get("winner")
            m[x["map"]] = m.get(x["map"], S.WDL()).add(1.0 if w == 0 else 0.0 if w == 1 else 0.5)
    return out


def tot(per_map: dict):
    return S.WDL(*(sum(getattr(x, f) for x in per_map.values()) for f in ("w", "d", "l")))


def report(run: dict, out: dict) -> list:
    """The generation's lines: per participant and opponent kind W-D-L; how the games ended."""
    kind = {m["spec"]["name"]: m["kind"] for m in run["league"]["members"]}
    role = {run["state"]["champion"]: "champion", **{k["name"]: "child " + k["name"] for k in out.get("kids", [])}}
    wdl, ends = {}, Counter()
    rd = []
    for k in out["keys"]:
        r = run["res"][k]
        t = (role.get(k[0], k[0]), "self" if k[0] == k[1] else kind.get(k[1], "?"))
        w = r.get("winner")
        wdl[t] = wdl.get(t, S.WDL()).add(1.0 if w == 0 else 0.0 if w == 1 else 0.5)
        ends[r.get("why")] += 1
        ends["with errors"] += bool(r.get("errors"))
        rd.append(r.get("round") or 0)
    lines = [f"  {p} vs {o}: {x.w}-{x.d}-{x.l}" for (p, o), x in sorted(wdl.items())]
    lines.append(f"  ends: deaths {ends.pop('death', 0)}, round cap {ends.pop('cap', 0)}, player errors "
                 f"{ends.pop('error', 0)}, games with errors {ends.pop('with errors', 0)}, mean round "
                 f"{sum(rd) / max(1, len(rd)):.2f}" + (f", other {dict(ends)}" if ends else ""))
    return lines


# ------------------------------------------------------------------------------------------------------- the step
def _play(job):
    f, a, b, m, s, r = job
    return f(a, b, m, s, r)


def step(run: dict, play, workers: int, cfg: dict, dry: bool = False) -> bool:
    """One generation (resumes the one in progress). False when the run stops (an exact check, a harness error) or
    ``dry`` (the games to play next printed, nothing played)."""
    st, d, lg = run["state"], run["dir"], run["league"]
    ops = scripts(lg)
    if not ops:
        raise SystemExit("the league has no test opponent (a member of kind script)")
    if len(lg["maps"]) <= cfg["cap"] * cfg["maps_per_batch"]:
        raise SystemExit(f"{len(lg['maps'])} maps: more than cap x maps-per-batch = "
                         f"{cfg['cap'] * cfg['maps_per_batch']} needed (the holdout's maps are not the selection's)")
    if st.get("open") is None and not dry:
        st["open"] = cfg
        V.write_json(d / "state.json", st)
    elif st.get("open") not in (None, cfg):
        print(f"generation {st['gen']} in progress: its settings {st['open']} are kept")
    cfg, g = st.get("open") or cfg, st["gen"]
    t0, played, replayed, shown, pool = time.time(), 0, 0, 0, None
    try:
        if st.get("checked") != run["version"]:
            if dry:
                print(f"dry: the exact checks are due (5 games) for code {run['version'][:12]}")
            else:
                spec = {m["spec"]["name"]: m["spec"] for m in lg["members"]}
                ok, lines = exact_checks(play, spec[st["champion"]], spec[ops[0]], lg["maps"][0], cfg["max_round"])
                print(f" (exact checks at max_round {cfg['max_round']}, code {run['version'][:12]})")
                print("\n".join(lines))
                if not ok:
                    print("STOP: exact check")
                    return False
                st["checked"] = run["version"]
                V.write_json(d / "state.json", st)
        pool = mp.get_context("spawn").Pool(workers) if workers > 1 and not dry else None
        while True:
            todo, out, log = schedule(run, cfg)
            for x in log[shown:]:
                print(x)
            shown = len(log)
            if dry:
                n = sum(k[5] == run["version"] for k in run["res"])
                print(f"dry: generation {g} under code {run['version'][:12]}: {n} games stored under this code, "
                      f"{len(todo)} to play next")
                return False
            if out:
                break
            jobs = [(play, sa, sb, k[2], k[3], k[4]) for k, sa, sb in todo]
            with open(d / "games.jsonl", "a") as f:
                for (k, _, _), r in zip(todo, pool.imap(_play, jobs) if pool else map(_play, jobs)):
                    if harness_error(r):
                        print(f"HARNESS ERROR (not stored, the run stops) {list(k)}: {json.dumps(r, sort_keys=True)}")
                        return False
                    replayed += k in run["res"]
                    line = {"a": k[0], "b": k[1], "map": k[2], "seed": k[3], "max_round": k[4], "version": k[5],
                            "gen": g, "result": r}
                    f.write(json.dumps(line, sort_keys=True) + "\n")
                    f.flush()
                    run["lines"].append(line)
                    run["res"][k] = r
                    played += 1
    except Exception as e:  # noqa: BLE001 - raised by play: a harness error
        print(f"HARNESS ERROR (play raised; not stored, the run stops): {type(e).__name__}: {e}")
        return False
    finally:
        if pool:
            pool.terminate()
    wall = time.time() - t0
    for x in report(run, out):
        print(x)
    print(f"  found {len(out['keys']) - played} / played {played} / replayed {replayed}"
          + (f"; {played / wall * 3600 / workers:.0f} games per hour per process" if played and wall > 0 else ""))
    if out.get("stop"):
        print(f"STOP: {out['stop']}")
        return False
    lg, best, old = run["league"], out["promoted"], st["champion"]
    if best:
        for m in lg["members"]:
            if m["spec"]["name"] == old:
                m["kind"] = "past"
        if best["name"] not in {m["spec"]["name"] for m in lg["members"]}:
            lg["members"].append({"spec": best, "kind": "champion", "gen": g + 1, "parent": old})
        st["champion"] = best["name"]
    V.write_json(d / "league.json", lg)
    gl = d / "generations.jsonl"
    last = gl.read_text().splitlines()[-1:] if gl.is_file() else []
    if not last or json.loads(last[0])["gen"] != g:
        rec = {o: [x.w, x.d, x.l, x.n] for o, x in ((o, tot(m)) for o, m in record(run, st["champion"]).items())}
        summ = {"gen": g, "champion": st["champion"], "previous": old, "promoted": best["name"] if best else None,
                "test": out["test"], "games": len(out["keys"]), "record": rec,
                "batch": batch_size(lg, cfg["maps_per_batch"])}
        with open(gl, "a") as f:
            f.write(json.dumps(summ, sort_keys=True) + "\n")
    st.update(gen=g + 1, rng=out["rng"], open=None)
    V.write_json(d / "state.json", st)
    return True


def batch_size(lg: dict, maps_per_batch: int) -> int:
    """Games per candidate per batch: 2 sides x 2 host roles x opponents x ``maps_per_batch``."""
    return 4 * len(scripts(lg)) * maps_per_batch


def budget(children: int, batch: int, cap: int, checks: bool) -> int:
    """The most games one generation plays: batch * sum over the ``cap`` batches of (children still in + the
    champion), halving after each batch; plus after every batch a holdout of two batches (child and champion, a
    second one when the first has fewer than 6 discordant pairs: 4 * batch); plus the exact checks (5 games)."""
    n, total = children, 0
    for _ in range(cap):
        total += batch * (n + 1)
        n = math.ceil(n / 2)
    return total + 4 * batch * cap + (5 if checks else 0)


def run_steps(run: str, gens: int, play, workers: int, cfg: dict, version: str) -> bool:
    for _ in range(gens):
        if not step(load(run, version), play, workers, cfg):
            return False
    return True


# ------------------------------------------------------------------------------------------------------ the fake
FAKE_TABLE = [{"name": "x", "default": 1.0, "lo": 0.1, "hi": 5.0, "int": False},
              {"name": "y", "default": 4.0, "lo": 0.1, "hi": 5.0, "int": False},
              {"name": "k", "default": 3, "lo": 1, "hi": 10, "int": True},
              {"name": "z", "default": 0.0, "lo": -1.0, "hi": 1.0, "int": False}]


def fake_strength(spec: dict) -> float:
    if spec["kind"] != "bot":
        return float(spec["strength"])
    u = [(spec["params"][t["name"]] - t["lo"]) / (t["hi"] - t["lo"]) for t in FAKE_TABLE[:2]]
    return -8.0 * ((u[0] - 0.8) ** 2 + (u[1] - 0.2) ** 2)


def fake_play(a: dict, b: dict, map_name: str, seed: int, max_round: int, scale: float = 1.0,
              spread: int = 20) -> dict:
    """The arena's seed layout with a hidden strength: ``a``'s slot is ``seed % 2`` (slot 0 hosts), its side the
    left when ``(seed // 2) % 2`` is 0, the engine seed ``seed // 4``; the left player wins with probability
    logistic(scale x (strength left - strength right) +- 0.3 for the host), drawn from a hash of (left, right, host
    side, map, engine seed); the winner keeps 1 to ``spread`` lives (its ``score``), the loser 0."""
    a_left, a_host = (seed // 2) % 2 == 0, seed % 2 == 0
    left, right = (a, b) if a_left else (b, a)
    host_left = a_host == a_left
    h = hashlib.sha256(json.dumps([left["name"], right["name"], host_left, map_name, seed // 4]).encode()).digest()
    edge = scale * (fake_strength(left) - fake_strength(right)) + (0.3 if host_left else -0.3)
    lw = int.from_bytes(h[:8], "big") / 2.0 ** 64 < 1.0 / (1.0 + math.exp(-edge))
    by_side = [1 + h[10] % spread, 0] if lw else [0, 1 + h[10] % spread]
    lives = by_side if a_left else by_side[::-1]
    return {"winner": 0 if lw == a_left else 1, "why": "death" if h[8] % 2 else "cap",
            "a_side": "left" if a_left else "right", "a_host": a_host, "tick": 1000 + h[11], "round": 5 + h[9] % 10,
            "lives": lives, "money": [lives[0] * 10, lives[1] * 10], "score": [float(x) for x in lives],
            "seconds": 0.0, "errors": []}


def fake_sharp(a, b, map_name, seed, max_round):  # 4x the strength signal, every winner keeps 1 life (no score noise)
    return fake_play(a, b, map_name, seed, max_round, 4.0, 1)


def fake_first_arg(a, b, map_name, seed, max_round):  # the first argument always wins: fails check (ii)
    return dict(fake_play(a, b, map_name, seed, max_round), winner=0)


_CALLS = [0]


def fake_leaky(a, b, map_name, seed, max_round):  # a result that depends on the games before it: fails check (i)
    _CALLS[0] += 1
    return dict(fake_play(a, b, map_name, seed, max_round), tick=_CALLS[0])


def fake_game_error(a, b, map_name, seed, max_round):  # an error naming no player: a harness error
    r = fake_play(a, b, map_name, seed, max_round)
    return dict(r, why="error", errors=["game: RuntimeError: boom"]) if seed >= 8 else r  # the checks use 0 .. 4


def fake_seat_error(a, b, map_name, seed, max_round):  # b raised: its loss (the arena sets the winner), stored
    return dict(fake_play(a, b, map_name, seed, max_round), why="error", winner=0,
                errors=["b (slot 1) act: KeyError: x"]) if a["name"] != b["name"] else fake_play(a, b, map_name, seed,
                                                                                               max_round)


def fake_raise(a, b, map_name, seed, max_round):
    raise RuntimeError("the arena itself failed")


def worker_hashes(_):
    return sys.flags.hash_randomization, os.environ.get("PYTHONHASHSEED")


class _Stop(BaseException):  # a kill: not caught by step
    pass


def fake() -> int:
    seeds = [{"kind": "bot", "params": {t["name"]: t["default"] for t in FAKE_TABLE}, "plan": None},
             {"kind": "script", "name": "rush_weak", "strength": -5.0},
             {"kind": "script", "name": "rush_strong", "strength": -2.0}]
    cfg = dict(DEFAULTS, maps_per_batch=2, max_round=20, margin=0.0)  # batch 16: 2 scripts x 2 maps x 4 seeds
    runs = {"A": 1, "B": 4, "C": 1, "D": 1, "M": 1, "L": 1, "H": 1, "E": 1, "P": 1, "Q": 1, "S": 1}
    for r in runs:
        shutil.rmtree(store() / f"_fake_{r}", ignore_errors=True)
        init(f"_fake_{r}", [f"map{j:02d}" for j in range(40)], FAKE_TABLE, seeds)
    t0, logs = time.time(), {}
    for r in ("A", "B"):
        logs[r] = io.StringIO()
        with contextlib.redirect_stdout(logs[r]):
            run_steps(f"_fake_{r}", 30, fake_play, runs[r], cfg, "fake")
    for r in ("C", "D"):  # C: stopped in generation 7 after 5 games; D: the same, and its last line cut mid-line
        logs[r] = io.StringIO()
        with contextlib.redirect_stdout(logs[r]):
            run_steps(f"_fake_{r}", 7, fake_play, 1, cfg, "fake")
            n = [0]

            def dies(*a):
                n[0] += 1
                if n[0] > 5:
                    raise _Stop
                return fake_play(*a)
            try:
                run_steps(f"_fake_{r}", 1, dies, 1, cfg, "fake")
            except _Stop:
                print("-- stopped --")
            if r == "D":
                f = store() / "_fake_D" / "games.jsonl"
                with open(f, "r+b") as h:
                    h.truncate(f.stat().st_size - 40)
            run_steps(f"_fake_{r}", 23, fake_play, 1, cfg, "fake")
    wall = time.time() - t0
    for r, fn in (("M", fake_first_arg), ("L", fake_leaky), ("H", fake_game_error), ("E", fake_raise),
                  ("P", fake_seat_error)):
        logs[r] = io.StringIO()
        with contextlib.redirect_stdout(logs[r]):
            run_steps(f"_fake_{r}", 1, fn, 1, cfg, "fake")
    logs["Q"] = io.StringIO()  # the code hash changes after generation 0: the exact checks run again, once
    with contextlib.redirect_stdout(logs["Q"]):
        for v in ("fake", "fake2", "fake2"):
            run_steps("_fake_Q", 1, fake_play, 1, cfg, v)
    logs["S"] = io.StringIO()  # one map a batch (batch 8), a sharper fake: holdouts under 6 discordant pairs get a second
    with contextlib.redirect_stdout(logs["S"]):
        run_steps("_fake_S", 30, fake_sharp, 1, dict(cfg, maps_per_batch=1), "fake")
    with mp.get_context("spawn").Pool(2) as pool:
        hashes = pool.map(worker_hashes, range(2))
    tree = store() / "_fake_tree"  # the code hash over a copy of the hashed files plus a doc
    shutil.rmtree(tree, ignore_errors=True)
    for rel in code_files(ROOT) + ["docs/README.md"]:
        if (ROOT / rel).is_file():
            (tree / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, tree / rel)
    h0 = code_hash(tree, {})
    (tree / "docs").mkdir(parents=True, exist_ok=True)
    (tree / "docs/README.md").write_text("a doc-only change\n")
    h1 = code_hash(tree, {})
    (tree / "bloonsim/decision_core/plan.py").write_text("# a decision code change\n")
    h2 = code_hash(tree, {})
    stored = lambda r: (store() / f"_fake_{r}" / "games.jsonl").read_text().splitlines() if (  # noqa: E731
        store() / f"_fake_{r}" / "games.jsonl").is_file() else []
    files = {r: {f: (store() / f"_fake_{r}" / f).read_bytes() for f in
                 ("games.jsonl", "league.json", "state.json", "generations.jsonl")} for r in "ABCD"}
    a = load("_fake_A", "fake")
    gens = [json.loads(x) for x in files["A"]["generations.jsonl"].decode().splitlines()]
    kind = {m["spec"]["name"]: m["kind"] for m in a["league"]["members"]}
    spec = {m["spec"]["name"]: m["spec"] for m in a["league"]["members"]}
    s = [fake_strength(spec[gens[0]["previous"]])] + [fake_strength(spec[x["champion"]]) for x in gens]
    keys = [tuple(x[k] for k in ("a", "b", "map", "seed", "max_round", "version")) for x in a["lines"]]
    test = [x for x in a["lines"] if x["a"] != x["b"]]
    per = {}  # per (candidate, generation, map): the (script, side, host) cells played
    for x in test:
        per.setdefault((x["a"], x["gen"], x["map"]), Counter())[(x["b"], x["result"]["a_side"], x["result"]["a_host"])] += 1
    full = {(o, s_, h_) for o in scripts(a["league"]) for s_ in ("left", "right") for h_ in (True, False)}
    even = all(set(c) == full and set(c.values()) == {1} for c in per.values())
    import ast
    map_ok, gen_maps = True, []
    for chunk in logs["A"].getvalue().split("\ngen ")[1:]:  # per generation: its selection and holdout maps
        sm, hm = [], []
        for ln in chunk.splitlines():
            if " maps [" in ln and ln.startswith((" batch ", " holdout")):
                (sm if ln.startswith(" batch ") else hm).extend(ast.literal_eval(ln.split(" maps ")[1].split(" games ")[0]))
        map_ok &= len(sm) == len(set(sm)) and not set(sm) & set(hm)
        gen_maps.append((sm, hm))
    both = {(x["a"], x["b"], x["map"], x["seed"] // 4): set() for x in test}
    for x in test:
        both[(x["a"], x["b"], x["map"], x["seed"] // 4)].add((x["result"]["a_side"], x["result"]["a_host"]))
    la = logs["A"].getvalue()
    c, dl = logs["C"].getvalue().splitlines(), logs["D"].getvalue().splitlines()
    i = c.index("-- stopped --")
    k0 = next(k for k in keys if k[0] != k[1])
    print("\n".join(la.splitlines()[:20]))
    print("...")
    print("one pairing: " + "; ".join(f"{list(k)} a {a['res'][k]['a_side']} {'host' if a['res'][k]['a_host'] else 'guest'}"
                                      for k in keys if k[:3] == k0[:3] and k[3] // 4 == k0[3] // 4))
    print("run C after the stop: " + next(x for x in c[i:] if "found" in x).strip())
    print("run D after its last line was cut: " + next(x for x in dl[dl.index("-- stopped --"):] if "found" in x).strip())
    print("\n".join(x for x in la.splitlines() if x.startswith((" promote", " holdout drops"))))
    for r in "ML":
        print(f"run {r}:\n" + "\n".join(x for x in logs[r].getvalue().splitlines() if "check" in x or x.startswith("   {")))
    print("harness runs: " + " | ".join(next(x for x in logs[r].getvalue().splitlines() if "HARNESS" in x)[:150]
                                         for r in "HE"))
    print(f"worker hashes (hash_randomization, PYTHONHASHSEED): {hashes}; code hash {h0[:12]} doc change {h1[:12]} "
          f"code change {h2[:12]}")
    g1 = next((sm, hm) for sm, hm in gen_maps if hm)
    print(f"a generation with a holdout: selection maps {g1[0]}, holdout maps {g1[1]}")
    bt = batch_size(a["league"], cfg["maps_per_batch"])
    promo = [x for x in gens if x["promoted"]]
    no_effect = [x for x in promo if set(x["test"]["changes"]) <= {"z", "k"}]  # k and z do not enter fake_strength
    harmful = [x for x in promo if fake_strength(spec[x["champion"]]) < fake_strength(spec[x["previous"]])]
    print(f"A/B/C/D x 30 generations in {wall:.1f} s; {len(keys)} games in A; promotions {len(promo)}, holdout "
          f"drops {la.count(' holdout drops ')}, second holdouts {la.count(' holdout 2 ')}; promotions of no-effect "
          f"children {len(no_effect)}, of harmful children {len(harmful)}; batch {bt}, budget per generation "
          f"{budget(cfg['children'], bt, cfg['cap'], False)} (with the exact checks "
          f"{budget(cfg['children'], bt, cfg['cap'], True)}); most played {max(x['games'] for x in gens)}, mean "
          f"{len(keys) / len(gens):.0f}")
    print("champion strength by generation: " + " ".join(f"{v:.2f}" for v in s))
    sl = logs["S"].getvalue()
    print(f"run S (batch 8): promotions {sl.count(' promote ')}, holdout drops {sl.count(' holdout drops ')}, second "
          f"holdouts {sl.count(' holdout 2 ')}")
    print("\n".join(x for x in sl.splitlines() if x.startswith((" promote", " holdout drops"))))
    print("run Q (code hash fake, fake2, fake2): " + " | ".join(x.strip() for x in logs["Q"].getvalue().splitlines()
                                                                if " check " in x or x.startswith("gen ")))
    checks = [
        ("champion's hidden strength rises", s[-1] > s[0]),
        ("stopped in generation 7 and resumed: identical files", files["A"] == files["C"]),
        ("last games.jsonl line cut mid-line, resumed: identical files", files["A"] == files["D"]),
        ("--workers 1 and 4: identical files", files["A"] == files["B"]),
        ("no game key twice", len(keys) == len(set(keys))),
        ("the candidate is a in all four (side, host) games of every pairing",
         all(v == {(s_, h_) for s_ in ("left", "right") for h_ in (True, False)} for v in both.values())),
        ("on every map it plays, a candidate plays every (script, side, host) cell once", even),
        ("no map in two selection batches of a generation; no holdout map among its selection maps",
         map_ok and len(gen_maps) == 30 and any(hm for _, hm in gen_maps)),
        ("every decision line prints the pairs decided by winner and by score",
         all("(by winner " in ln for ln in la.splitlines() if ln.startswith("  child ") and " llr " in ln)),
        ("test opponents are scripts only", all(kind[x["b"]] == "script" for x in test)),
        ("exact checks (i) and (ii) pass on the fake", la.count(": PASS") >= 2 and "check (ii)" in la),
        ("a result that depends on the argument order stops at check (ii)",
         "check (ii)" in logs["M"].getvalue() and "(ii) champion and its copy as play(x, y, seed 0) and play(y, x, "
         "seed 3): STOP" in logs["M"].getvalue() and not stored("M")),
        ("a result that depends on the games before it stops at check (i)",
         "process, another between: STOP" in logs["L"].getvalue() and not stored("L")),
        ("every promotion passed its holdout (discordant wins > losses)",
         all(x["test"]["holdout"][0] > x["test"]["holdout"][2] for x in promo)),
        ("no child whose changes are all no-effect parameters (z, k) is promoted", not no_effect),
        ("promotions of harmful children: 0 or 1", len(harmful) <= 1),
        ("batch 8 run: second holdouts played, every promotion strictly positive on its holdouts",
         " holdout 2 " in logs["S"].getvalue() and all(
             int(w) > int(l_) for w, l_ in (ln.split("holdout discordant ")[1].split(" ")[0].split("-")
                                           for ln in logs["S"].getvalue().splitlines() if ln.startswith(" promote")))),
        ("the exact checks run again when the code hash changes, once",
         logs["Q"].getvalue().count("check (i) ") == 2 and "STOP" not in logs["Q"].getvalue()),
        ("pair outcomes: win / loss / margin", [outcome(*p, m) for *p, m in (
            ({"winner": 0}, {"winner": 1}, 0), ({"winner": 1}, {"winner": 0}, 0),
            ({"winner": 0, "score": [5]}, {"winner": 0, "score": [4.5]}, 0),
            ({"winner": 0, "score": [5]}, {"winner": 0, "score": [4.5]}, 1),
            ({"winner": 1, "score": [1]}, {"winner": 1, "score": [3]}, 1))] == [1, -1, 1, 0, -1]),
        ("harness error result: run stops, nothing stored", not stored("H") and "HARNESS ERROR" in logs["H"].getvalue()),
        ("play raising: run stops, nothing stored", not stored("E") and "HARNESS ERROR" in logs["E"].getvalue()),
        ("seat error: stored as that seat's loss", len(stored("P")) > 0 and "HARNESS" not in logs["P"].getvalue()),
        ("workers have fixed string hashes", all(x == (0, "0") for x in hashes)),
        ("a doc-only change keeps the code hash, a code change does not", h0 == h1 != h2),
    ]
    for name, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    return 0 if all(ok for _, ok in checks) else 1


# ------------------------------------------------------------------------------------------------------- the CLI
def main(argv: list | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    from bloonsim.league import game as G
    if G.hash_seed_problem() is not None:  # once, at start: this process and its pool's workers get fixed hashes
        return subprocess.run(V.game_cmd(ROOT, "tools/league_lib/loop.py", *argv), env=V.game_env(),
                              check=False).returncode
    sys.stdout.reconfigure(line_buffering=True)  # a run stopped from outside keeps its printed lines
    if argv[:1] == ["--fake"]:
        return fake()
    ap = argparse.ArgumentParser(prog="loop")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("init", "step", "table", "plan"):
        p = sub.add_parser(c)
        p.add_argument("--run", required=True)
        if c == "init":
            p.add_argument("--maps", nargs="+", required=True)
            p.add_argument("--table", required=True)
            p.add_argument("--league", required=True)
            p.add_argument("--seed", type=int, default=0)
            p.add_argument("--members", nargs="*", help="the scripts to take (the file's first bot is the champion)")
        if c in ("step", "plan"):
            for k, v in DEFAULTS.items():
                p.add_argument(f"--{k.replace('_', '-')}", type=int, default=v)
            p.add_argument("--workers", type=int, default=1)
        if c == "plan":
            p.add_argument("--seconds-per-game", type=float, default=None)
        if c == "step":
            p.add_argument("--generations", type=int, default=1)
            p.add_argument("--max-round", type=int, default=8,
                           help="the last round of the exact checks and of an opponent without its own max_round")
            # the larger sd of the champion's within-spare scores over engine seeds 0, 4, 8, 12, 16 (a host, left,
            # snowy_castle): allin6_bot 540 (17238, 17198, 18152), pure_eco 0 (15826.4 three times)
            p.add_argument("--margin", type=float, default=540.0)
            p.add_argument("--arena", default="league_lib.arena:play")
            p.add_argument("--dry", action="store_true", help="print the games to play next, play none")
    a = ap.parse_args(argv)
    if a.cmd == "init":  # the league file: a list of specs or {"players": [...]} (seed_league.json); "status" dropped
        doc = json.loads(Path(a.league).read_text())
        ps = [{k: v for k, v in p.items() if k != "status"} for p in (doc["players"] if isinstance(doc, dict) else doc)]
        if a.members:
            ps = [p for p in ps if p["kind"] == "bot"][:1] + [p for p in ps if p["name"] in a.members]
        maps = a.maps
        if maps == ["all"]:  # the arena maps of the search that have a plan file
            maps = [m for m in json.loads((ROOT / "bloonsim/maps_ai/arena_maps.json").read_text())["search"]
                    if (ROOT / "bloonsim/decision_core/plans" / f"{m}.json").is_file()]
        init(a.run, maps, json.loads(Path(a.table).read_text()), ps, a.seed)
        print(f"{a.run}: {len(maps)} maps; " + ", ".join(f"{p['name']} ({p['kind']})" for p in ps))
        return 0
    if a.cmd == "plan":
        run = load(a.run, "")
        lg = run["league"]
        bt = batch_size(lg, a.maps_per_batch)
        mx = budget(a.children, bt, a.cap, True)
        print(f"{len(scripts(lg))} scripts x 4 (side, host) x {a.maps_per_batch} maps a batch (of {len(lg['maps'])}) = "
              f"batch {bt} games per candidate; {a.children} children, cap {a.cap} batches: at most "
              f"{a.cap * bt} distinct paired cells (script, map, side, host) per child on {a.cap * a.maps_per_batch} "
              f"maps")
        mins = (lambda n: f" = {n * a.seconds_per_game / 60 / a.workers:.0f} min on {a.workers} processes"
                if a.seconds_per_game else "")
        print(f"next generation ({run['state']['gen']}) plays at most {mx} games{mins(mx)}")
        for r in (a.run, "_fake_A"):  # the mean batches per generation of this run and of the fake run, at this batch
            f = store() / r / "generations.jsonl"
            g = [json.loads(x) for x in f.read_text().splitlines()] if f.is_file() else []
            g = [x["games"] / x["batch"] for x in g if x.get("batch")]
            if g:
                n = sum(g) / len(g) * bt
                print(f"  expected from {r} ({len(g)} generations, its mean {sum(g) / len(g):.1f} batches): "
                      f"{n:.0f} games{mins(n)}")
        return 0
    if a.cmd == "table":
        run = load(a.run, "")
        r = record(run, run["state"]["champion"])
        maps = run["league"]["maps"]
        print(f"champion {run['state']['champion']}: wins-draws-losses / games, total then " + " ".join(maps))
        for m in run["league"]["members"]:
            o = m["spec"]["name"]
            x = r.get(o, {})
            t = tot(x)
            cells_ = " ".join(f"{y.w}/{y.n}" for y in (x.get(mp_, S.WDL()) for mp_ in maps))
            print(f"{o:>14} {m['kind']:>8}  {t.w}-{t.d}-{t.l}/{t.n}  {cells_}")
        return 0
    changes = V.git_changes(ROOT)
    if changes is None:
        raise SystemExit(f"git status failed in {ROOT}, not started")
    dirty = [ln for ln in changes if ln[3:].split(" -> ")[-1] in code_files(ROOT)]
    if dirty:
        raise SystemExit(f"uncommitted changes in the hashed code, not started: {dirty}")
    from bloonsim.fast import build_info
    stamp = build_info()
    if not stamp:
        raise SystemExit("the engine has no build stamp (bloonsim.fast.build_info() is empty: not built or built "
                         "before C7; tools/build_core.py), not started")
    ver = code_hash(ROOT, stamp)
    mod, fn = a.arena.split(":")
    play = getattr(importlib.import_module(mod), fn)
    cfg = {"children": a.children, "maps_per_batch": a.maps_per_batch, "cap": a.cap, "max_round": a.max_round,
           "margin": a.margin}
    if a.dry:
        step(load(a.run, ver), play, a.workers, cfg, dry=True)
        return 0
    return 0 if run_steps(a.run, a.generations, play, a.workers, cfg, ver) else 1


if __name__ == "__main__":
    sys.exit(main())
