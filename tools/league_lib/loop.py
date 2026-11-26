"""League loop: the champion's parameter genome is mutated, its children play the league's scripts on the same games
as the champion, and a paired sequential test with a holdout promotes at most one child per generation.

    init  --run NAME --maps M ... | all --table params.json --league seed.json [--members NAME ...] [--seed S]
    step  --run NAME --generations N --workers W --maps-per-batch 1 --children 8 --cap 8 [--max-round 8]
          [--margin 540] [--arena MOD:FN] [--dry]
    table --run NAME
    plan  --run NAME [--children 8 --maps-per-batch 1 --cap 8 --seconds-per-game S --workers W]
    final --run NAME [--workers W]
    judge --run NAME --plan FILE --map M --side S [--against FILE] [--league seed.json] [--workers W]  (:func:`judge`)
    --fake

**Store** ``<main checkout>/game_data/league_loop/<run>/``: ``league.json`` (maps, parameter table, members
``{spec, kind: champion | past | script, gen, parent}``), ``games.jsonl`` (append-only, one line per finished game:
``a, b, map, seed, max_round, version, gen, result``; a line cut by a kill mid-write is dropped by :func:`load`),
``state.json`` (generation, champion, the RNG state at the generation's start, ``open``: the settings of the
generation in progress), ``generations.jsonl`` (one summary line per generation). A bot's name is the first 10 hex
of ``version.params_sha256`` of its spec without ``name``; a script's is its given name ``@`` 8 hex of its spec
(:func:`named`). A game's key is ``(a, b,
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
opponent on the run's first map, seed 0, then against the last test opponent on the last map, seed 4, then the first
game again: the two identical (winner, lives, money, score, end tick), each game at its script's own ``max_round``
as in a generation; (ii) champion against an exact copy, ``play(x, y, m, 0)`` and ``play(y, x, m, 3)`` (each seat
keeps its slot and side), at ``--max-round``: the same game. A difference stops the run.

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
and how many the score decided). ``SPRT(0, 70.4, 0.05 / children made, 0.05)`` (0.5 vs 0.6) runs on the discordant
pairs: H0 or ``cap`` batches = dropped; of the children at H1 the highest LLR plays a holdout batch with the
champion, and a second one when the first has fewer than 6 discordant pairs; it is promoted when its discordant
wins there exceed its losses and its outright losses (``winner`` the opponent) over the selection and holdout games
are no more than the champion's on the same games (survival before economy, as ``plan.score`` orders), else dropped
(the other H1 children go on). Then the lower half by LLR is dropped (successive halving) and the next batch is
drawn. Per generation the champion's outright result per (script, map side) is printed and kept in
``generations.jsonl`` (``outright``: the map sides whose plan fails show the losses). The old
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
#: of ``tools/league_lib`` only the arena plays a game (``loop.py`` and ``seed_league.json`` are not hashed: a script
#: is in a game's key by its name)
CODE_GLOBS = ("bloonsim/decision_core/*.py", "tools/league_lib/arena.py", "tools/ladder_lib/*.py",
              "bloonsim/engine/**/*.py", "bloonsim/match/**/*.py", "bloonsim/fast/*.py", "bloonsim/economy/*.py",
              "bloonsim/maps_ai/**/*.py", "bloonsim/maps_ai/**/*.json", "bloonsim/constants.py")
#: the map plans are not in the code hash: a game's key carries its map's plan file hash (:func:`plan_hashes`)
PLANS = "bloonsim/decision_core/plans"
TEST_KINDS = ("script",)


def store() -> Path:
    return paths.main_checkout() / "game_data" / "league_loop"


def named(spec: dict) -> dict:
    """A bot's name: the first 10 hex of the sha256 of its spec without ``name``; a script's: its given name, ``@``
    and the first 8 hex of the sha256 of its spec without ``name``, ``about``, ``status`` (a changed script is
    another player, its stored games are not reused; applied twice, the same name)."""
    h = V.params_sha256({k: v for k, v in spec.items() if k not in ("name", "about", "status")})
    if spec["kind"] != "bot":
        return dict(spec, name=f"{spec['name'].split('@')[0]}@{h[:8]}")
    return dict(spec, name=V.params_sha256({k: v for k, v in spec.items() if k != "name"})[:10])


def code_files(root: Path) -> list:
    return sorted(set(V.league_code_files(root)) | {str(p.relative_to(root)) for g in CODE_GLOBS for p in root.glob(g)})


def code_hash(root: Path, stamp: dict, data: Path | None = None, files: list | None = None) -> str:
    """sha256 of ``version.league_code_hash(root)``, the :data:`CODE_GLOBS` files (path and contents), the engine
    build stamp ``stamp`` and every file under ``data`` (the game data the engine loads, ``game_data/Assets/JSON``:
    contents, read once per command): a commit that changes none of them (docs, plans) keeps the hash. ``files``
    (relative paths): these files in place of the league code and :data:`CODE_GLOBS` (``net_lib.freeze``)."""
    h = hashlib.sha256(b"" if files is not None else V.league_code_hash(root).encode())
    for rel in sorted(files if files is not None else
                      {str(p.relative_to(root)) for g in CODE_GLOBS for p in root.glob(g) if p.is_file()}):
        h.update(rel.encode() + b"\0" + (root / rel).read_bytes() + b"\0")
    for p in sorted(data.rglob("*")) if data is not None else ():
        if p.is_file():
            h.update(str(p.relative_to(data)).encode() + b"\0" + p.read_bytes() + b"\0")
    h.update(json.dumps(stamp, sort_keys=True).encode())
    return h.hexdigest()


def dirty(root: Path, files: list) -> list:
    """The ``git status`` lines of ``root``'s uncommitted changes to ``files`` (relative paths); git failing exits."""
    changes = V.git_changes(root)
    if changes is None:
        raise SystemExit(f"git status failed in {root}, not started")
    fs = set(files)
    return [ln for ln in changes if ln[3:].split(" -> ")[-1] in fs]


def plan_hashes(root: Path, maps: list) -> dict:
    """{map: the first 16 hex of the sha256 of its plan file} (a missing file: "none")."""
    out = {}
    for m in maps:
        f = root / PLANS / f"{m}.json"
        out[m] = hashlib.sha256(f.read_bytes()).hexdigest()[:16] if f.is_file() else "none"
    return out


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


def exact_checks(play, champ: dict, opps: list, maps: list, R: int) -> tuple[bool, list]:
    """(passed, lines) of the exact checks (module docstring)."""
    import copy
    m, rr = maps[0], lambda o: int(o.get("max_round") or R)  # a script's game ends at its own max_round
    x0 = play(champ, opps[0], m, 0, rr(opps[0]))
    play(champ, opps[-1], maps[-1], 4, rr(opps[-1]))  # another game between: another opponent on another map
    x1 = play(champ, opps[0], m, 0, rr(opps[0]))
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
def load(run: str, version: str, plans: dict | None = None) -> dict:
    """The run's files; ``version``: the code hash; ``plans``: {map: its plan hash} (a game's key version is
    ``<code hash>+<its map's plan hash>``)."""
    d = store() / run
    f = d / "games.jsonl"
    raw = f.read_bytes() if f.is_file() else b""
    if raw and not raw.endswith(b"\n"):  # a line cut by a kill mid-write: dropped (its game is played again)
        raw = raw[:raw.rfind(b"\n") + 1]
        with open(f, "r+b") as h:
            h.truncate(len(raw))
    lines = [json.loads(x) for x in raw.decode().splitlines() if x.strip()]
    return {"dir": d, "version": version, "plans": dict(plans or {}), "lines": lines,
            "res": {(x["a"], x["b"], x["map"], x["seed"], x["max_round"], x["version"]): x["result"] for x in lines},
            "league": json.loads((d / "league.json").read_text()), "state": json.loads((d / "state.json").read_text())}


def init(run: str, maps: list, table: list, seed_specs: list, seed: int = 0, hold_out: int = 0) -> None:
    """A new run. ``hold_out`` maps chosen by ``seed`` are set aside (``final_maps``, never drawn by a generation),
    each (script, final map) with its seed 4k (``final_seeds``) for :func:`final`."""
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
    rng = np.random.Generator(np.random.PCG64(seed))
    fm = sorted(str(m) for m in rng.choice(list(maps), hold_out, replace=False)) if hold_out else []
    fs = {f"{m['spec']['name']} {x}": 4 * int(rng.integers(2 ** 29)) for x in fm for m in members
          if m["kind"] == "script"}
    V.write_json(d / "league.json", {"maps": [m for m in maps if m not in fm], "final_maps": fm, "final_seeds": fs,
                                     "first_champion": champ, "table": table, "members": members})
    V.write_json(d / "state.json", {"gen": 0, "champion": champ, "open": None, "rng": rng.bit_generator.state})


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
    sprt = S.SPRT(SPRT.elo0, SPRT.elo1, SPRT.alpha / max(1, len(kids)), SPRT.beta)  # alpha shared by the children made
    perm = [lg["maps"][int(j)] for j in rng.permutation(len(lg["maps"]))]  # selection maps first, holdout maps after
    sel, tail, n_hold = perm[:cfg["cap"] * k], perm[cfg["cap"] * k:], [0]
    used, keys = set(), []
    log = [f"gen {g} code {v[:12]} champion {champ} children " + " ".join(c["name"] for c in kids),
           f" selection maps by batch {[sel[j * k:(j + 1) * k] for j in range(cfg['cap'])]}, holdout maps from {tail}"]
    if len(kids) < cfg["children"]:
        log.append(f" mutate made {len(kids)} distinct children of the {cfg['children']} asked (100 tries a child); "
                   f"the SPRT's alpha is divided by {len(kids)}")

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

    def games(c, pairs):  # a script's games end at its own max_round; the key's version carries the map's plan hash
        return [(c, o, m, x, int(sp[o].get("max_round") or R), f"{v}+{run['plans'].get(m, '-')}")
                for o, m, s in pairs for x in range(s, s + 4)]

    def play(groups):  # the missing games of these key lists, in order; [] when all are in
        for ks in groups:
            keys.extend(k for k in ks if k not in keys)
        return [(k, sp[k[0]], sp[k[1]]) for k in dict.fromkeys(k for ks in groups for k in ks) if k not in res]

    def wdl(ck, kk):
        o = [outcome(res[a], res[b], mg) for a, b in zip(kk, ck)]
        return S.WDL(o.count(1), o.count(0), o.count(-1))

    def words(ck, kk):  # discordant pairs by winner and by score, the discordant share, outright losses
        o = [(outcome(res[a], res[b], mg), won(res[a]) != won(res[b])) for a, b in zip(kk, ck)]
        n = lambda s, w: sum(x == s and y == w for x, y in o)  # noqa: E731
        lc, lh = sum(res[a].get("winner") == 1 for a in kk), sum(res[b].get("winner") == 1 for b in ck)
        d = sum(x != 0 for x, _ in o)
        return (f"by winner {n(1, True)}-{n(-1, True)}, by score {n(1, False)}-{n(-1, False)}, discordant "
                f"{d}/{len(o)} = {d / max(1, len(o)):.0%}; outright losses child {lc} champion {lh}"), lc, lh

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
            log.append(f"  child {kids[i]['name']} discordant {x.w}-{x.l} ({words(ck_all, kk_all[i])[0]}) "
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
            hw, (aw, lc, lh) = words(hc, hk)[0], words(ck_all + hc, kk_all[i] + hk)
            line = (f"{kids[i]['name']}: selection discordant {x.w}-{x.l} concordant {x.d}; holdout discordant "
                    f"{h.w}-{h.l} ({hw}) concordant {h.d}; selection + holdout {aw}; params "
                    + ", ".join(f"{n} {a} -> {w}" for n, (a, w) in ch.items()))
            test = {"child": kids[i]["name"], "selection": [x.w, x.d, x.l], "holdout": [h.w, h.d, h.l], "changes": ch,
                    "outright_losses": [lc, lh]}
            if h.w > h.l and lc <= lh:  # survival before economy: no more outright losses than the champion
                best = kids[i]
                log.append(" promote " + line)
                break
            log.append((" holdout drops " if h.w <= h.l else " outright losses block ") + line)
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


def play_games(run: dict, todo: list, play, pool, g) -> tuple[int, int]:
    """Plays ``todo`` ((key, a spec, b spec), in order) and appends each result to ``games.jsonl`` with ``gen`` ``g``:
    (played, of them already stored). A harness error result raises (nothing stored for it)."""
    played = replayed = 0
    jobs = [(play, sa, sb, k[2], k[3], k[4]) for k, sa, sb in todo]
    with open(run["dir"] / "games.jsonl", "a") as f:
        for (k, _, _), r in zip(todo, pool.imap(_play, jobs) if pool else map(_play, jobs)):
            if harness_error(r):
                raise RuntimeError(f"a harness error result {list(k)}: {json.dumps(r, sort_keys=True)}")
            replayed += k in run["res"]
            line = {"a": k[0], "b": k[1], "map": k[2], "seed": k[3], "max_round": k[4], "version": k[5], "gen": g,
                    "result": r}
            f.write(json.dumps(line, sort_keys=True) + "\n")
            f.flush()
            run["lines"].append(line)
            run["res"][k] = r
            played += 1
    return played, replayed


def outright(run: dict, keys: list, name: str) -> dict:
    """{"<script> <map>/<side>": [won, lost]} of ``name``'s games as ``a`` among ``keys`` (host and guest)."""
    out: dict = {}
    for k in keys:
        if k[0] == name and k[1] != name:
            r = run["res"][k]
            c = out.setdefault(f"{k[1]} {k[2]}/{r.get('a_side')}", [0, 0])
            c[0] += r.get("winner") == 0
            c[1] += r.get("winner") == 1
    return dict(sorted(out.items()))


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
                ok, lines = exact_checks(play, spec[st["champion"]], [spec[o] for o in ops], lg["maps"],
                                         cfg["max_round"])
                print(f" (exact checks: (i) at each script's own max_round, (ii) at max_round {cfg['max_round']}; "
                      f"code {run['version'][:12]})")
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
                n = sum(k[5].split("+")[0] == run["version"] for k in run["res"])
                print(f"dry: generation {g} under code {run['version'][:12]}: {n} games stored under this code, "
                      f"{len(todo)} to play next")
                return False
            if out:
                break
            p, rp = play_games(run, todo, play, pool, g)
            played, replayed = played + p, replayed + rp
    except Exception as e:  # noqa: BLE001 - raised by play or a harness error result
        print(f"HARNESS ERROR (not stored, the run stops): {type(e).__name__}: {e}")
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
    table = outright(run, out["keys"], old)
    print("  champion outright won-lost per (script, map side): " + ", ".join(f"{c} {w}-{l_}" for c, (w, l_) in
                                                                          table.items()))
    print("  map sides lost: " + (", ".join(c for c, (_, l_) in table.items() if l_) or "none"))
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
                "batch": batch_size(lg, cfg["maps_per_batch"]), "outright": table}
        with open(gl, "a") as f:
            f.write(json.dumps(summ, sort_keys=True) + "\n")
    st.update(gen=g + 1, rng=out["rng"], open=None)
    V.write_json(d / "state.json", st)
    return True


def final(run: dict, play, workers: int, max_round: int, margin: float) -> dict | None:
    """The run's one number: the current champion and the generation-0 champion each play every script x 4 cells
    on the set-aside maps (stored like every game, resumable); printed: each one's outright wins, the paired record
    (champion against the first), the mean economy difference (``money[0]``: cash plus tower sale values)."""
    lg, champ, base = run["league"], run["state"]["champion"], run["league"]["first_champion"]
    spec, fm = {m["spec"]["name"]: m["spec"] for m in lg["members"]}, lg["final_maps"]
    if not fm:
        raise SystemExit("the run has no set-aside maps (init --hold-out N)")

    def keys(c):
        return [(c, o, m, s + j, int(spec[o].get("max_round") or max_round), f"{run['version']}+{run['plans'].get(m, '-')}")
                for m in fm for o in scripts(lg) for s in [lg["final_seeds"][f"{o} {m}"]] for j in range(4)]
    kc, kb = keys(champ), keys(base)
    todo = [(k, spec[k[0]], spec[k[1]]) for k in dict.fromkeys(kc + kb) if k not in run["res"]]
    found = len(set(kc + kb)) - len(todo)
    pool = mp.get_context("spawn").Pool(workers) if workers > 1 and todo else None
    try:
        played, replayed = play_games(run, todo, play, pool, "final")
    except Exception as e:  # noqa: BLE001 - raised by play or a harness error result
        print(f"HARNESS ERROR (not stored, the run stops): {type(e).__name__}: {e}")
        return None
    finally:
        if pool:
            pool.terminate()
    res = run["res"]
    wc, wb = (sum(res[k].get("winner") == 0 for k in ks) for ks in (kc, kb))
    o = [outcome(res[a], res[b], margin) for a, b in zip(kc, kb)]
    econ = sum(res[a]["money"][0] - res[b]["money"][0] for a, b in zip(kc, kb)) / len(kc)
    out = {"champion": champ, "first": base, "maps": fm, "won": [wc, wb], "games": len(kc),
           "paired": [o.count(1), o.count(0), o.count(-1)], "economy": round(econ, 1)}
    print(f"final on {len(fm)} set-aside maps {fm}: champion {champ} won {wc} of {len(kc)}, generation-0 champion "
          f"{base} won {wb} of {len(kb)}; paired (champion against it) {o.count(1)}-{o.count(0)}-{o.count(-1)}; "
          f"economy difference {econ:+.1f} a game; found {found} / played {played} / replayed {replayed}")
    return out


def judge(name: str, play, cand: dict, base: dict, opps: list, m: str, side: str, workers: int, max_round: int,
          margin: float, version: str) -> dict | None:
    """Two bot specs (``cand``, ``base``: the same bot with another plan) each play every script of ``opps`` on map
    ``m`` with the bot on ``side``, host and guest (seeds 4k, 4k + 1 on the left, 4k + 2, 4k + 3 on the right, k
    from the script's name and the map), stored in run ``name`` like every game (resumable). Printed: per script and
    cell each one's winner, lives and score, the pair's outcome (:func:`outcome`); the totals: games won, the paired
    record by winner and by score. A bot's plan is part of its spec, so of its name: the key's plan hash is ``-``."""
    d = store() / name
    if not (d / "state.json").is_file():
        V.write_json(d / "league.json", {"judge": {"map": m, "side": side}, "members": []})
        V.write_json(d / "state.json", {})
    run = load(name, version)
    cand, base, opps = named(cand), named(base), [named(o) for o in opps]
    off = (0, 1) if side == "left" else (2, 3)
    sd = {o["name"]: 4 * (int(hashlib.sha256(f"{o['name']} {m}".encode()).hexdigest(), 16) % 2 ** 29) for o in opps}
    keys = lambda c: [(c["name"], o["name"], m, sd[o["name"]] + j, int(o.get("max_round") or max_round),  # noqa: E731
                       f"{version}+-") for o in opps for j in off]  # the plans are in the bots' names
    kc, kb = keys(cand), keys(base)
    sp = {cand["name"]: cand, base["name"]: base, **{o["name"]: o for o in opps}}
    todo = [(k, sp[k[0]], sp[k[1]]) for k in dict.fromkeys(kc + kb) if k not in run["res"]]
    pool = mp.get_context("spawn").Pool(workers) if workers > 1 and todo else None
    try:
        played, _ = play_games(run, todo, play, pool, "judge")
    except Exception as e:  # noqa: BLE001 - raised by play or a harness error result
        print(f"HARNESS ERROR (not stored, the run stops): {type(e).__name__}: {e}")
        return None
    finally:
        if pool:
            pool.terminate()
    res, who = run["res"], {0: "bot", 1: "script", None: "draw"}
    print(f"judge {m} {side}: plan {cand['name']} against {base['name']}; per script and cell: winner lives score")
    o = []
    for a, b in zip(kc, kb):
        ra, rb = res[a], res[b]
        o.append((outcome(ra, rb, margin), won(ra) != won(rb)))
        print(f"  {a[1]:>12} {'host' if ra.get('a_host') else 'guest':>5} {ra.get('a_side'):>5}:  "
              + "  |  ".join(f"{who[r.get('winner')]:>6} {r['lives'][0]:>3} {r['score'][0]:>14.1f}" for r in (ra, rb))
              + f"  -> {o[-1][0]:+d}")
    n = lambda s, w: sum(x == s and y == w for x, y in o)  # noqa: E731
    out = {"won": [sum(won(res[k]) for k in kc), sum(won(res[k]) for k in kb)], "games": len(kc),
           "by_winner": [n(1, True), n(-1, True)], "by_score": [n(1, False), n(-1, False)],
           "concordant": sum(x == 0 for x, _ in o), "played": played}
    print(f"  won {out['won'][0]} / {out['won'][1]} of {len(kc)}; paired by winner {n(1, True)}-{n(-1, True)}, by score "
          f"{n(1, False)}-{n(-1, False)} (margin {margin:g}), concordant {out['concordant']}; found "
          f"{len(set(kc + kb)) - len(todo)} / played {played}")
    return out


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


def run_steps(run: str, gens: int, play, workers: int, cfg: dict, version: str, plans: dict | None = None) -> bool:
    for _ in range(gens):
        if not step(load(run, version, plans), play, workers, cfg):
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


def fake_greedy(a, b, map_name, seed, max_round):  # z > 0: +50 score in every game, but loses about 1 cell in 6
    r = fake_play(a, b, map_name, seed, max_round)
    if a["kind"] == "bot" and a["params"].get("z", 0) > 0:
        h = hashlib.sha256(json.dumps([map_name, seed]).encode()).digest()
        if h[0] % 6 == 0:
            return dict(r, winner=1, why="death", lives=[0, 10], score=[-1e15, 10.0])
        return dict(r, score=[r["score"][0] + 50.0, r["score"][1]])
    return r


_SEEN: list = []


def fake_recording(a, b, map_name, seed, max_round):  # notes (opponent, map, max_round) of every call
    _SEEN.append((b["name"], map_name, max_round))
    return fake_play(a, b, map_name, seed, max_round)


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
    for r in ("G", "R", "F", "K", "G6", "N"):
        shutil.rmtree(store() / f"_fake_{r}", ignore_errors=True)
    fmaps = [f"map{j:02d}" for j in range(40)]
    weak = [seeds[0], {"kind": "script", "name": "rush_weak", "strength": -40.0},
            {"kind": "script", "name": "rush_weaker", "strength": -45.0}]
    init("_fake_G", fmaps, FAKE_TABLE, weak)  # (1) greedy children: score in every cell, a loss in 1 of 6
    logs["G"] = io.StringIO()
    with contextlib.redirect_stdout(logs["G"]):
        run_steps("_fake_G", 10, fake_greedy, 1, dict(cfg, margin=30.0), "fake")
    gl = [json.loads(x) for x in (store() / "_fake_G" / "generations.jsonl").read_text().splitlines()]
    gspec = {m["spec"]["name"]: m["spec"] for m in load("_fake_G", "fake")["league"]["members"]}
    greedy_promoted = [x for x in gl if x["promoted"] and gspec[x["promoted"]]["params"]["z"] > 0]
    init("_fake_R", fmaps, FAKE_TABLE, seeds)  # (2) a new plan for one map replays only that map's games
    logs["R"] = io.StringIO()
    with contextlib.redirect_stdout(logs["R"]):
        n = [0]

        def dies40(*x):
            n[0] += 1
            if n[0] > 45:  # the 5 exact-check games, then 40 stored games
                raise _Stop
            return fake_play(*x)
        try:
            run_steps("_fake_R", 1, dies40, 1, cfg, "fake")
        except _Stop:
            pass
        rl = load("_fake_R", "fake")["lines"]
        m0 = rl[0]["map"]
        run_steps("_fake_R", 1, fake_play, 1, cfg, "fake", {m0: "newplan"})
    r_found = next(x for x in logs["R"].getvalue().splitlines() if "found " in x).strip()
    r_want = len(rl) - sum(x["map"] == m0 for x in rl)
    init("_fake_F", fmaps, FAKE_TABLE, seeds, 0, 4)  # (3) four maps set aside, then the final twice
    logs["F"] = io.StringIO()
    with contextlib.redirect_stdout(logs["F"]):
        run_steps("_fake_F", 3, fake_play, 1, cfg, "fake")
        f1 = final(load("_fake_F", "fake"), fake_play, 1, 20, 0.0)
        f2 = final(load("_fake_F", "fake"), fake_play, 1, 20, 0.0)
    flg = load("_fake_F", "fake")
    f_out = [x for x in logs["F"].getvalue().splitlines() if x.startswith("final ")]
    init("_fake_K", fmaps, FAKE_TABLE, [seeds[0], dict(seeds[1], max_round=7), seeds[2]])  # (4) the check games
    _SEEN.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        run_steps("_fake_K", 1, fake_recording, 1, cfg, "fake")
    seen = list(_SEEN[:3])
    init("_fake_N", fmaps, [{"name": "k", "default": 1, "lo": 1, "hi": 2, "int": True}],  # (10) one child possible
         [dict(seeds[0], params=dict(seeds[0]["params"], k=1))] + seeds[1:])
    logs["N"] = io.StringIO()
    with contextlib.redirect_stdout(logs["N"]):
        run_steps("_fake_N", 1, fake_play, 1, cfg, "fake")
    s1 = named(seeds[1])  # (9) a script's name carries its spec
    names = [s1["name"], named(s1)["name"], named(dict(seeds[1], about="x"))["name"],
             named(dict(seeds[1], strength=-4.0))["name"]]
    with contextlib.redirect_stdout(io.StringIO()):  # (6) the genes
        main(["init", "--run", "_fake_G6", "--maps", "all", "--table", "tools/league_lib/params.json", "--league",
              "tools/league_lib/seed_league.json", "--members", "allin6_bot"])
    g6 = json.loads((store() / "_fake_G6" / "league.json").read_text())
    shutil.rmtree(store() / "_fake_J", ignore_errors=True)  # (8) judge: two plans of one bot, the left side, twice
    jc = dict(seeds[0], params={"x": 4.0, "y": 1.0, "k": 3, "z": 0.0}, plan={"left": "searched"})
    with contextlib.redirect_stdout(io.StringIO()):
        j1 = judge("_fake_J", fake_play, jc, seeds[0], seeds[1:], "map00", "left", 1, 20, 0.0, "fake")
        j2 = judge("_fake_J", fake_play, jc, seeds[0], seeds[1:], "map00", "left", 2, 20, 0.0, "fake")
    jl = load("_fake_J", "fake")["lines"]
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
    (tree / "bloonsim/decision_core/plans").mkdir(parents=True, exist_ok=True)
    (tree / "bloonsim/decision_core/plans/park.json").write_text("{}\n")  # a plan is not in the code hash
    h1p = code_hash(tree, {})
    (tree / "data").mkdir(exist_ok=True)
    (tree / "data/towers.json").write_text("[1]\n")
    hd0 = code_hash(tree, {}, tree / "data")
    (tree / "data/towers.json").write_text("[2]\n")
    hd1 = code_hash(tree, {}, tree / "data")
    (tree / "tools/league_lib").mkdir(parents=True, exist_ok=True)
    (tree / "tools/league_lib/loop.py").write_text("# a loop change\n")
    h1l = code_hash(tree, {})
    (tree / "tools/league_lib/arena.py").write_text("# an arena change\n")
    h1a = code_hash(tree, {})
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
    gls = logs["G"].getvalue().splitlines()
    print("run G (greedy children):\n" + "\n".join(x for x in gls if x.startswith((" promote", " outright", " holdout d")))
          + f"\n  greedy children promoted: {len(greedy_promoted)}")
    print(f"run R (plan of {m0} changed after {len(rl)} stored games, {len(rl) - r_want} of them on {m0}): {r_found}")
    print("run F: " + " | ".join(f_out) + f"; set aside {flg['league']['final_maps']}")
    print(f"run K: the exact check (i)'s three games (opponent, map): {seen}")
    print(f"run G6 genes: {[t['name'] for t in g6['table']]}")
    print("a generation's champion outright table: " + json.dumps(gens[-1]["outright"]))
    a_lines = [ln for ln in la.splitlines() if ln.startswith("  child ") and " llr " in ln]
    print("a decision line: " + a_lines[0].strip())
    checks = [
        ("(1) a child that gains score in many cells but loses games the champion won is not promoted",
         not greedy_promoted and any(x.startswith(" outright losses block ") for x in gls)),
        ("(1) every decision line prints both outright loss counts",
         all("outright losses child " in ln for ln in a_lines)),
        ("(2) a new plan for one map replays only that map's games", f"found {r_want} /" in r_found),
        ("(2) a plan file is not in the code hash; the game data is", h1p == h1 and hd0 != hd1),
        ("(3) final: both champions on the set-aside maps, resumable (second run plays 0)",
         f1 is not None and f1 == f2 and "played 0" in f_out[-1] and f1["games"] == 4 * 4 * 2),
        ("(3) no generation game on a set-aside map",
         not any(x["map"] in flg["league"]["final_maps"] for x in flg["lines"] if x["gen"] != "final")),
        ("(4) the game between the identical check games is on another map against another opponent",
         len(seen) == 3 and seen[0] == seen[2] and seen[1][0] != seen[0][0] and seen[1][1] != seen[0][1]),
        ("(5) every generation stores the champion's outright table", all(x.get("outright") for x in gens)),
        ("(6) default genes: all rows but HALF_LIVES and BUFFER_RUSHES",
         [t["name"] for t in g6["table"]] == [t["name"] for t in json.loads((ROOT / "tools/league_lib/params.json")
                                                                        .read_text())
                                              if t["name"] not in ("HALF_LIVES", "BUFFER_RUSHES")]),
        ("(7) decision lines: by winner, by score, discordant share",
         all("by winner " in ln and "by score " in ln and "%" in ln for ln in a_lines)),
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
        ("a loop.py change keeps the code hash, an arena.py change does not", h1l == h1p != h1a),
        ("(9) a script's name: its name @ its spec's hash, the same applied twice and with another about, another "
         "for a changed spec", names[0].startswith("rush_weak@") and names[0] == names[1] == names[2] != names[3]),
        ("(10) mutate makes fewer children than asked: said on one line, the SPRT's alpha divided by the children made",
         " mutate made 1 distinct children of the 8 asked" in logs["N"].getvalue()
         and f"{math.log(0.95 / 0.05):+.3f}]" in logs["N"].getvalue()),
        ("(11) the exact check (i) plays each script at its own max_round", [x[2] for x in seen] == [7, 20, 7]),
        ("(8) judge: 2 plans x 2 scripts x host and guest on the left, stored once (second run plays 0)",
         j1 is not None and j1["played"] == 8 and j2["played"] == 0 and len(jl) == 8
         and {(x["result"]["a_side"], x["result"]["a_host"]) for x in jl} == {("left", True), ("left", False)}
         and {k: v for k, v in j1.items() if k != "played"} == {k: v for k, v in j2.items() if k != "played"}),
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
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)  # a run stopped from outside keeps its printed lines
    if argv[:1] == ["--fake"]:
        return fake()
    ap = argparse.ArgumentParser(prog="loop")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("init", "step", "table", "plan", "final", "judge"):
        p = sub.add_parser(c)
        p.add_argument("--run", required=True)
        if c == "judge":
            p.add_argument("--plan", required=True, help="a plan file document (the candidate)")
            p.add_argument("--against", default=None, help="a plan file document (default: the map's plan file)")
            p.add_argument("--map", required=True)
            p.add_argument("--side", choices=("left", "right"), required=True)
            p.add_argument("--league", default=str(HERE / "seed_league.json"), help="its scripts are the opponents")
            p.add_argument("--workers", type=int, default=1)
        if c == "init":
            p.add_argument("--maps", nargs="+", required=True)
            p.add_argument("--table", required=True)
            p.add_argument("--league", required=True)
            p.add_argument("--seed", type=int, default=0)
            p.add_argument("--members", nargs="*", help="the scripts to take (the file's first bot is the champion)")
            p.add_argument("--hold-out", type=int, default=8, help="maps set aside for final, never in a generation")
            p.add_argument("--genes", nargs="*", default=None,
                           help="the table rows mutated (default: all but HALF_LIVES and BUFFER_RUSHES, the judge's "
                                "spare line is built from them)")
        if c in ("step", "plan", "final"):
            for k, v in DEFAULTS.items():
                p.add_argument(f"--{k.replace('_', '-')}", type=int, default=v)
            p.add_argument("--workers", type=int, default=1)
            p.add_argument("--generations", type=int, default=1)
        if c == "plan":
            p.add_argument("--seconds-per-game", type=float, default=None)
        if c in ("step", "final", "judge"):
            p.add_argument("--max-round", type=int, default=8,
                           help="the last round of the exact checks and of an opponent without its own max_round")
            # the larger sd of the champion's within-spare scores over engine seeds 0, 4, 8, 12, 16 (a host, left,
            # snowy_castle): allin6_bot 540 (17238, 17198, 18152), pure_eco 0 (15826.4 three times)
            p.add_argument("--margin", type=float, default=540.0)
            p.add_argument("--arena", default="league_lib.arena:play")
            if c != "judge":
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
        table = json.loads(Path(a.table).read_text())
        genes = a.genes if a.genes is not None else [t["name"] for t in table
                                                     if t["name"] not in ("HALF_LIVES", "BUFFER_RUSHES")]
        if set(genes) - {t["name"] for t in table}:
            raise SystemExit(f"--genes: not in {a.table}: {sorted(set(genes) - {t['name'] for t in table})}")
        init(a.run, maps, [t for t in table if t["name"] in genes], ps, a.seed, a.hold_out)
        lg = json.loads((store() / a.run / "league.json").read_text())
        print(f"{a.run}: {len(lg['maps'])} maps, set aside {lg['final_maps']}; genes {genes}; "
              + ", ".join(f"{p['name']} ({p['kind']})" for p in ps))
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
        nh = mx - 4 * bt * a.cap
        print(f"  of them the holdouts {4 * bt * a.cap}: a generation where no child reaches H1 plays {nh} "
              f"games{mins(nh)}; each holdout adds {2 * bt} (a second one {2 * bt} more)")
        if a.generations > 1:
            mg = mx + (a.generations - 1) * budget(a.children, bt, a.cap, False)
            print(f"{a.generations} generations play at most {mg} games{mins(mg)}")
        for r in (a.run, "_fake_A"):  # the mean batches per generation of this run and of the fake run, at this batch
            f = store() / r / "generations.jsonl"
            g = [json.loads(x) for x in f.read_text().splitlines()] if f.is_file() else []
            g = [x["games"] / x["batch"] for x in g if x.get("batch")]
            if g:
                n = sum(g) / len(g) * bt
                print(f"  expected from {r} ({len(g)} generations, its mean {sum(g) / len(g):.1f} batches): "
                      f"{n:.0f} games{mins(n)} a generation" + (f", {n * a.generations:.0f} games"
                                                                f"{mins(n * a.generations)} for {a.generations}"
                                                                if a.generations > 1 else ""))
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
    if d := dirty(ROOT, code_files(ROOT)):
        raise SystemExit(f"uncommitted changes in the hashed code, not started: {d}")
    from bloonsim.fast import build_info
    stamp = build_info()
    if not stamp:
        raise SystemExit("the engine has no build stamp (bloonsim.fast.build_info() is empty: not built or built "
                         "before C7; tools/build_core.py), not started")
    from bloonsim.data.locate import find_game_data_root
    t0 = time.time()
    ver = code_hash(ROOT, stamp, find_game_data_root())
    print(f"code {ver[:12]} (hashed in {time.time() - t0:.1f} s, with the game data); plans hashed per map")
    mod, fn = a.arena.split(":")
    play = getattr(importlib.import_module(mod), fn)
    if a.cmd == "judge":
        doc = lambda f: json.loads(Path(f).read_text())  # noqa: E731
        opps = [p for p in doc(a.league)["players"] if p["kind"] == "script"]
        opps = [{k: v for k, v in p.items() if k != "status"} for p in opps]
        bot = lambda pl: {"kind": "bot", "params": {}, "plan": pl}  # noqa: E731
        base = doc(a.against or ROOT / PLANS / f"{a.map}.json")
        return 0 if judge(a.run, play, bot(doc(a.plan)), bot(base), opps, a.map, a.side, a.workers, a.max_round,
                          a.margin, ver) else 1
    lg = json.loads((store() / a.run / "league.json").read_text())
    plans = plan_hashes(ROOT, lg["maps"] + lg.get("final_maps", []))
    if a.cmd == "final":
        return 0 if final(load(a.run, ver, plans), play, a.workers, a.max_round, a.margin) else 1
    cfg = {"children": a.children, "maps_per_batch": a.maps_per_batch, "cap": a.cap, "max_round": a.max_round,
           "margin": a.margin}
    if a.dry:
        step(load(a.run, ver, plans), play, a.workers, cfg, dry=True)
        return 0
    return 0 if run_steps(a.run, a.generations, play, a.workers, cfg, ver, plans) else 1


if __name__ == "__main__":
    sys.exit(main())
