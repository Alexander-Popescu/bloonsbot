"""League loop: the champion's parameter genome is mutated, its children play the league's scripts on the same games
as the champion, and a paired sequential test with a holdout promotes at most one child per generation.

    init  --run NAME --maps M ... --table params.json --league seed.json [--seed S]
    step  --run NAME --generations N --workers W --pairs-per-cell 1 --children 8 --cap 8 --max-round R [--margin 0]
          [--arena MOD:FN]
    table --run NAME
    plan  --run NAME [--children 8 --pairs-per-cell 1 --cap 8 --seconds-per-game S --workers W]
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

**Arena** (``league_lib.arena.play``): ``a`` is slot 0; it plays the left side on an even seed and the right on an
odd one, the engine seed is ``seed // 2``. A result with ``why == "error"`` and an error naming a seat (``seat N
...``) is that seat's loss and is stored; any other error result, or an exception raised by ``play``, is a harness
error: never stored, the run stops and prints it. ``main`` re-runs itself through ``version.game_cmd`` /
``game_env`` when string hashes are not fixed, so the pool's workers (spawned from that process) have them fixed.

**Generation** (:func:`schedule`, a pure function of the files: a stopped run resumes with the same games in the
same order, and the worker count changes nothing). From the generation's RNG state: ``children`` children
(:func:`mutate`). The test opponents are the members of kind ``script``; a cell is (opponent, map, side); a batch
is every (opponent, map) ``pairs_per_cell`` times, each with a fresh even seed s, played by the candidate as ``a``
on s and s + 1 (both sides): ``2 x opponents x maps x pairs_per_cell`` games, every cell covered equally; child and
champion play the same list; ``cap`` is in batches. A generation whose code hash is not the one the mirror check
last passed on (``state.json`` ``mirror``) starts with it: the champion against an exact copy of itself on seeds 2k
and 2k + 1 per map; the two games must be equal by side (winner side, lives and money per side), else the run stops. Per child, a pair is its
game and the champion's on the same key: a child win when the child won (``winner == 0``) and the champion did not,
or both have the same winner and the child's ``score[0]`` beats the champion's by more than ``margin``; a loss in
the mirror cases; else concordant. ``SPRT(0, 70.4, 0.05 / children, 0.05)`` (0.5 vs 0.6) runs on the discordant
pairs: H0 or ``cap`` batches = dropped; of the children at H1 the highest LLR plays a holdout batch (fresh seeds,
the same cells) with the champion, and a second one when the first has fewer than 6 discordant pairs; it is
promoted when its discordant wins there exceed its losses, else dropped (the other H1 children go on). Then the lower half by LLR is dropped (successive halving) and the next batch is drawn. The old
champion stays in the league as ``past`` (not a test opponent).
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
DEFAULTS = {"children": 8, "pairs_per_cell": 1, "cap": 8}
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


def mirrored(r1: dict, r2: dict) -> bool:
    """Seeds 2k and 2k + 1 of a spec against itself: the same game with the slots swapped."""
    w1, w2 = r1.get("winner"), r2.get("winner")
    return ((w1 is None and w2 is None) or (w1 in (0, 1) and w2 == 1 - w1)) and all(
        r1.get(k) == (r2.get(k) or [])[::-1] for k in ("lives", "money"))


def harness_error(r: dict) -> bool:
    return r.get("why") == "error" and not any(str(e).startswith("seat ") for e in r.get("errors") or [])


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
def cells(lg: dict) -> list:
    """The (opponent, map) of a batch: the test opponents by every map."""
    return [(m["spec"]["name"], mp_) for m in lg["members"] if m["kind"] in TEST_KINDS for mp_ in lg["maps"]]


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
    cl, R, v, mg, reps = cells(lg), cfg["max_round"], run["version"], cfg.get("margin", 0.0), cfg["pairs_per_cell"]
    sprt = S.SPRT(SPRT.elo0, SPRT.elo1, SPRT.alpha / cfg["children"], SPRT.beta)  # alpha shared by the children
    used, keys = set(), []
    log = [f"gen {g} code {v[:12]} champion {champ} children " + " ".join(k["name"] for k in kids)]

    def seed():
        s = 2 * int(rng.integers(2 ** 30))
        while s in used:
            s = 2 * int(rng.integers(2 ** 30))
        used.add(s)
        return s

    def draw(what):
        out = [(o, m, seed()) for _ in range(reps) for o, m in cl]
        log.append(f" {what} games (opponent, map, seed; the candidate is a on seed and seed + 1) {out}")
        return out

    def games(c, pairs):
        return [(c, o, m, x, R, v) for o, m, s in pairs for x in (s, s + 1)]

    def play(groups):  # the missing games of these key lists, in order; [] when all are in
        for ks in groups:
            keys.extend(k for k in ks if k not in keys)
        return [(k, sp[k[0]], sp[k[1]]) for k in dict.fromkeys(k for ks in groups for k in ks) if k not in res]

    def wdl(ck, kk):
        o = [outcome(res[a], res[b], mg) for a, b in zip(kk, ck)]
        return S.WDL(o.count(1), o.count(0), o.count(-1))

    mirror = st.get("mirror") != v  # the code hash differs from the last one the mirror check passed on
    if mirror:
        mk =[((champ, champ, m, s, R, v), (champ, champ, m, s + 1, R, v)) for m in lg["maps"] for s in [seed()]]
        if todo := play([[k for p in mk for k in p]]):
            return todo, None, log
        bad = [p for p in mk if not mirrored(res[p[0]], res[p[1]])]
        log.append(f" mirror check, champion against a copy on {[(k[2], k[3]) for k, _ in mk]}: "
                   + ("PASS" if not bad else "STOP"))
        for k1, k2 in bad:
            log.append(f"  {list(k1)}: {json.dumps(res[k1], sort_keys=True)}")
            log.append(f"  {list(k2)}: {json.dumps(res[k2], sort_keys=True)}")
        if bad:
            return [], {"stop": "mirror check", "keys": keys}, log
    alive, ck_all, kk_all, b, best, test = list(range(len(kids))), [], {i: [] for i in range(len(kids))}, 1, None, None
    lo, hi = sprt.bounds
    pairs = draw("batch 1")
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
            log.append(f"  child {kids[i]['name']} discordant {x.w}-{x.l} concordant {x.d} llr {llr:+.3f} "
                       f"[{lo:+.3f}, {hi:+.3f}] -> {d or 'continue'}")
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
            ch = {k: [spec[champ]["params"].get(k), w] for k, w in kids[i]["params"].items()
                  if spec[champ]["params"].get(k) != w}
            words = (f"{kids[i]['name']}: selection discordant {x.w}-{x.l} concordant {x.d}; holdout discordant "
                     f"{h.w}-{h.l} concordant {h.d}; params " + ", ".join(f"{k} {a} -> {w}" for k, (a, w) in ch.items()))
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
        pairs = draw(f"batch {b}")
    return [], {"kids": kids, "promoted": best, "test": test, "rng": rng.bit_generator.state, "keys": keys,
                "mirror": v if mirror else None}, log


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


def step(run: dict, play, workers: int, cfg: dict) -> bool:
    """One generation (resumes the one in progress). False when the run stops (mirror check, harness error)."""
    st, d = run["state"], run["dir"]
    if not cells(run["league"]):
        raise SystemExit("the league has no test opponent (a member of kind script)")
    if st.get("open") is None:
        st["open"] = cfg
        V.write_json(d / "state.json", st)
    elif st["open"] != cfg:
        print(f"generation {st['gen']} in progress: its settings {st['open']} are kept")
    cfg, g = st["open"], st["gen"]
    t0, played, replayed, shown = time.time(), 0, 0, 0
    pool = mp.get_context("spawn").Pool(workers) if workers > 1 else None
    try:
        while True:
            todo, out, log = schedule(run, cfg)
            for x in log[shown:]:
                print(x)
            shown = len(log)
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
                "test": out["test"], "games": len(out["keys"]), "record": rec}
        with open(gl, "a") as f:
            f.write(json.dumps(summ, sort_keys=True) + "\n")
    st.update(gen=g + 1, rng=out["rng"], open=None, mirror=out["mirror"] or st.get("mirror"))
    V.write_json(d / "state.json", st)
    return True


def batch_size(lg: dict, pairs_per_cell: int) -> int:
    """Games per candidate per batch: 2 sides x opponents x maps x ``pairs_per_cell``."""
    return 2 * len(cells(lg)) * pairs_per_cell


def budget(children: int, batch: int, cap: int, mirror: bool, n_maps: int) -> int:
    """The most games one generation plays: batch * sum over the ``cap`` batches of (children still in + the
    champion), halving after each batch; plus after every batch a holdout of two batches (child and champion, a
    second one when the first has fewer than 6 discordant pairs: 4 * batch); plus the mirror check (2 per map)."""
    n, total = children, 0
    for _ in range(cap):
        total += batch * (n + 1)
        n = math.ceil(n / 2)
    return total + 4 * batch * cap + (2 * n_maps if mirror else 0)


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
    """The arena's sides with a hidden strength: ``a`` is left on an even seed; the left player wins with probability
    logistic(scale x (strength left - strength right)), drawn from a hash of (left, right, map, seed // 2); the
    winner keeps 1 to ``spread`` lives (its ``score``), the loser 0."""
    even = seed % 2 == 0
    left, right = (a, b) if even else (b, a)
    h = hashlib.sha256(json.dumps([left["name"], right["name"], map_name, seed // 2]).encode()).digest()
    lw = int.from_bytes(h[:8], "big") / 2.0 ** 64 < 1.0 / (1.0 + math.exp(scale * (fake_strength(right)
                                                                                   - fake_strength(left))))
    by_side = [1 + h[10] % spread, 0] if lw else [0, 1 + h[10] % spread]
    lives = by_side if even else by_side[::-1]
    return {"winner": 0 if lw == even else 1, "why": "death" if h[8] % 2 else "cap", "a_side": "left" if even else
            "right", "tick": 0, "round": 5 + h[9] % 10, "lives": lives, "money": [lives[0] * 10, lives[1] * 10],
            "score": [float(x) for x in lives], "seconds": 0.0, "errors": []}


def fake_sharp(a, b, map_name, seed, max_round):  # 4x the strength signal, every winner keeps 1 life (no score noise)
    return fake_play(a, b, map_name, seed, max_round, 4.0, 1)


def fake_slot0(a, b, map_name, seed, max_round):  # slot 0 always wins: fails the mirror check
    return dict(fake_play(a, b, map_name, seed, max_round), winner=0)


def fake_game_error(a, b, map_name, seed, max_round):  # an error naming no seat: a harness error
    return dict(fake_play(a, b, map_name, seed, max_round), why="error", errors=["game: RuntimeError: boom"])


def fake_seat_error(a, b, map_name, seed, max_round):  # seat 1 raised: its loss, stored
    return dict(fake_play(a, b, map_name, seed, max_round), why="error", winner=0, errors=["seat 1 act: KeyError: x"])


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
    cfg = dict(DEFAULTS, pairs_per_cell=2, max_round=20, margin=0.0)  # batch 16 with 2 scripts x 2 maps
    runs = {"A": 1, "B": 4, "C": 1, "D": 1, "M": 1, "H": 1, "E": 1, "P": 1, "Q": 1, "S": 1}
    for r in runs:
        shutil.rmtree(store() / f"_fake_{r}", ignore_errors=True)
        init(f"_fake_{r}", ["park", "snowy_castle"], FAKE_TABLE, seeds)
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
    for r, fn in (("M", fake_slot0), ("H", fake_game_error), ("E", fake_raise), ("P", fake_seat_error)):
        logs[r] = io.StringIO()
        with contextlib.redirect_stdout(logs[r]):
            run_steps(f"_fake_{r}", 1, fn, 1, cfg, "fake")
    logs["Q"] = io.StringIO()  # the code hash changes after generation 0: the mirror check runs again, once
    with contextlib.redirect_stdout(logs["Q"]):
        for v in ("fake", "fake2", "fake2"):
            run_steps("_fake_Q", 1, fake_play, 1, cfg, v)
    logs["S"] = io.StringIO()  # batch 8, a sharper fake: holdouts with fewer than 6 discordant pairs get a second one
    with contextlib.redirect_stdout(logs["S"]):
        run_steps("_fake_S", 30, fake_sharp, 1, dict(cfg, pairs_per_cell=1), "fake")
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
    files = {r: {f: (store() / f"_fake_{r}" / f).read_bytes() for f in
                 ("games.jsonl", "league.json", "state.json", "generations.jsonl")} for r in "ABCD"}
    a = load("_fake_A", "fake")
    gens = [json.loads(x) for x in files["A"]["generations.jsonl"].decode().splitlines()]
    kind = {m["spec"]["name"]: m["kind"] for m in a["league"]["members"]}
    spec = {m["spec"]["name"]: m["spec"] for m in a["league"]["members"]}
    s = [fake_strength(spec[gens[0]["previous"]])] + [fake_strength(spec[x["champion"]]) for x in gens]
    keys = [tuple(x[k] for k in ("a", "b", "map", "seed", "max_round", "version")) for x in a["lines"]]
    test = [x for x in a["lines"] if x["a"] != x["b"]]
    per = {}
    for x in test:
        per.setdefault(x["a"], Counter())[(x["b"], x["map"], x["result"]["a_side"])] += 1
    n_cells = len(cells(a["league"])) * 2
    even = all(len(c) == n_cells and len(set(c.values())) == 1 for c in per.values())
    both = {(x["a"], x["b"], x["map"], x["seed"] // 2): set() for x in test}
    for x in test:
        both[(x["a"], x["b"], x["map"], x["seed"] // 2)].add(x["result"]["a_side"])
    la = logs["A"].getvalue()
    c, dl = logs["C"].getvalue().splitlines(), logs["D"].getvalue().splitlines()
    i = c.index("-- stopped --")
    k0 = next(k for k in keys if k[0] != k[1])
    print("\n".join(la.splitlines()[:20]))
    print("...")
    print("one pairing: " + "; ".join(f"{list(k)} a plays {a['res'][k]['a_side']}" for k in keys
                                      if k[:3] == k0[:3] and k[3] // 2 == k0[3] // 2))
    print("run C after the stop: " + next(x for x in c[i:] if "found" in x).strip())
    print("run D after its last line was cut: " + next(x for x in dl[dl.index("-- stopped --"):] if "found" in x).strip())
    print("\n".join(x for x in la.splitlines() if x.startswith((" promote", " holdout drops"))))
    print("mirror STOP run:\n" + "\n".join(x for x in logs["M"].getvalue().splitlines() if "mirror" in x or
                                            x.startswith("  [") or "STOP" in x))
    print("harness runs: " + " | ".join(next(x for x in logs[r].getvalue().splitlines() if "HARNESS" in x)[:150]
                                         for r in "HE"))
    print(f"worker hashes (hash_randomization, PYTHONHASHSEED): {hashes}; code hash {h0[:12]} doc change {h1[:12]} "
          f"code change {h2[:12]}")
    bt = batch_size(a["league"], cfg["pairs_per_cell"])
    promo = [x for x in gens if x["promoted"]]
    no_effect = [x for x in promo if set(x["test"]["changes"]) <= {"z", "k"}]  # k and z do not enter fake_strength
    harmful = [x for x in promo if fake_strength(spec[x["champion"]]) < fake_strength(spec[x["previous"]])]
    print(f"A/B/C/D x 30 generations in {wall:.1f} s; {len(keys)} games in A; promotions {len(promo)}, holdout "
          f"drops {la.count(' holdout drops ')}, second holdouts {la.count(' holdout 2 ')}; promotions of no-effect "
          f"children {len(no_effect)}, of harmful children {len(harmful)}; batch {bt}, budget per generation "
          f"{budget(cfg['children'], bt, cfg['cap'], False, 2)} (with the mirror check "
          f"{budget(cfg['children'], bt, cfg['cap'], True, 2)}); most played {max(x['games'] for x in gens)}, mean "
          f"{len(keys) / len(gens):.0f}")
    print("champion strength by generation: " + " ".join(f"{v:.2f}" for v in s))
    sl = logs["S"].getvalue()
    print(f"run S (batch 8): promotions {sl.count(' promote ')}, holdout drops {sl.count(' holdout drops ')}, second "
          f"holdouts {sl.count(' holdout 2 ')}")
    print("\n".join(x for x in sl.splitlines() if x.startswith((" promote", " holdout drops"))))
    print("run Q (code hash fake, fake2, fake2): " + " | ".join(x.strip() for x in logs["Q"].getvalue().splitlines()
                                                                if "mirror check" in x or x.startswith("gen ")))
    stored = lambda r: (store() / f"_fake_{r}" / "games.jsonl").read_text().splitlines()  # noqa: E731
    checks = [
        ("champion's hidden strength rises", s[-1] > s[0]),
        ("stopped in generation 7 and resumed: identical files", files["A"] == files["C"]),
        ("last games.jsonl line cut mid-line, resumed: identical files", files["A"] == files["D"]),
        ("--workers 1 and 4: identical files", files["A"] == files["B"]),
        ("no game key twice", len(keys) == len(set(keys))),
        ("the candidate is a and plays both sides of every pairing", all(v == {"left", "right"} for v in both.values())),
        ("every candidate covers every (opponent, map, side) cell equally", even),
        ("test opponents are scripts only", all(kind[x["b"]] == "script" for x in test)),
        ("mirror check passed on the fake", "mirror check" in la and "PASS" in la.split("mirror check")[1][:200]),
        ("an asymmetric arena stops at the mirror check", "STOP: mirror check" in logs["M"].getvalue()),
        ("every promotion passed its holdout (discordant wins > losses)",
         all(x["test"]["holdout"][0] > x["test"]["holdout"][2] for x in promo)),
        ("no child whose changes are all no-effect parameters (z, k) is promoted", not no_effect),
        ("promotions of harmful children: 0 or 1", len(harmful) <= 1),
        ("batch 8 run: second holdouts played, every promotion strictly positive on its holdouts",
         " holdout 2 " in logs["S"].getvalue() and all(
             int(w) > int(l_) for w, l_ in (ln.split("holdout discordant ")[1].split(" ")[0].split("-")
                                           for ln in logs["S"].getvalue().splitlines() if ln.startswith(" promote")))),
        ("the mirror check runs again when the code hash changes, once",
         logs["Q"].getvalue().count("mirror check") == 2 and "STOP" not in logs["Q"].getvalue()),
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
        if c in ("step", "plan"):
            for k, v in DEFAULTS.items():
                p.add_argument(f"--{k}", type=int, default=v)
            p.add_argument("--workers", type=int, default=1)
        if c == "plan":
            p.add_argument("--seconds-per-game", type=float, default=None)
        if c == "step":
            p.add_argument("--generations", type=int, default=1)
            p.add_argument("--max-round", type=int, required=True)
            p.add_argument("--margin", type=float, default=0.0)
            p.add_argument("--arena", default="league_lib.arena:play")
    a = ap.parse_args(argv)
    if a.cmd == "init":
        init(a.run, a.maps, json.loads(Path(a.table).read_text()), json.loads(Path(a.league).read_text()), a.seed)
        return 0
    if a.cmd == "plan":
        run = load(a.run, "")
        lg = run["league"]
        bt = batch_size(lg, a.pairs_per_cell)
        mx = budget(a.children, bt, a.cap, True, len(lg["maps"]))
        print(f"{len(cells(lg)) // len(lg['maps'])} scripts x {len(lg['maps'])} maps x 2 sides x {a.pairs_per_cell} "
              f"pairs per cell = batch {bt} games per candidate; {a.children} children, cap {a.cap} batches")
        mean = {}
        for r in (a.run, "_fake_A"):  # this run's mean games per generation, and the fake run's
            f = store() / r / "generations.jsonl"
            mean[r] = [json.loads(x)["games"] for x in f.read_text().splitlines()] if f.is_file() else []
        mins = (lambda n: f" = {n * a.seconds_per_game / 60 / a.workers:.0f} min on {a.workers} processes"
                if a.seconds_per_game else "")
        print(f"next generation ({run['state']['gen']}) plays at most {mx} games{mins(mx)}")
        for r, g in mean.items():
            if g:
                print(f"  mean per generation in {r}: {sum(g) / len(g):.0f} games over {len(g)} generations"
                      f"{mins(sum(g) / len(g))}")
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
    cfg = {"children": a.children, "pairs_per_cell": a.pairs_per_cell, "cap": a.cap, "max_round": a.max_round,
           "margin": a.margin}
    return 0 if run_steps(a.run, a.generations, play, a.workers, cfg, ver) else 1


if __name__ == "__main__":
    sys.exit(main())
