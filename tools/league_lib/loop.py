"""League loop: the champion's parameter genome is mutated, its children play the champion's opponents on the same
games, and a paired sequential test promotes at most one child per generation.

    init  --run NAME --maps M ... --table params.json --league seed.json [--seed S]
    step  --run NAME --generations N --workers W --batch 16 --children 8 --cap 128 --max-round R [--arena MOD:FN]
    table --run NAME
    plan  --run NAME [--children 8 --batch 16 --cap 128]
    --fake

**Store** ``<main checkout>/game_data/league_loop/<run>/``: ``league.json`` (maps, parameter table, members
``{spec, kind: champion | past | script, gen, parent}``), ``games.jsonl`` (append-only, one line per finished game:
``a, b, map, seed, max_round, version, gen, result``), ``state.json`` (generation, champion, the RNG state at the
generation's start, ``open``: the settings of the generation in progress), ``generations.jsonl`` (one summary line
per generation). A bot's name is the first 10 hex of ``version.params_sha256`` of its spec without ``name``; a script
spec is kept as given. A game's key is ``(a, b, map, seed, max_round, version)``; a key in ``games.jsonl`` is never
played again.

**Generation** (:func:`schedule`, a pure function of the files: a stopped run resumes with the same games in the
same order, and the worker count changes nothing). From the generation's RNG state: ``children`` children
(:func:`mutate`); a batch is ``batch // 2`` pairings ``(opponent, map, seed)``, each played on both sides (the
candidate is ``a`` at the even seed, ``b`` at seed + 1); opponents are drawn from the league without the champion
with weight ``max((1 - w)^2, 0.05)``, ``w = (score + 1) / (games + 2)`` of the champion's games against that member
before this generation plus the family's (champion and children) games of this generation's earlier batches; maps
uniformly; seeds even, never repeated in the generation. Generation 0 starts with a self-check: the champion
against an exact copy of itself on the first batch's maps and seeds; its score must lie inside ``stats.wilson`` or
the run stops. Every batch is played by the champion and every child still in; per child the pairs (champion's
score, child's score) on the same game give ``stats.pair_wdl``; ``SPRT(0, 70.4, 0.05, 0.05)`` (0.5 vs 0.6) runs on
its discordant pairs only (the child's wins and losses of a pair): H1 = promotable, H0 = dropped, ``cap`` games without a decision = dropped; of the promotable the highest LLR
is promoted; else the lower half by LLR is dropped (successive halving) and the next batch is drawn. A promoted
child plays one holdout batch of fresh seeds with the champion (printed, it does not change the promotion). The old
champion stays as ``past``.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import json
import math
import multiprocessing as mp
import shutil
import sys
import time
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
DEFAULTS = {"children": 8, "batch": 16, "cap": 128}


def store() -> Path:
    return paths.main_checkout() / "game_data" / "league_loop"


def named(spec: dict) -> dict:
    if spec["kind"] != "bot":
        return spec
    return dict(spec, name=V.params_sha256({k: v for k, v in spec.items() if k != "name"})[:10])


def score(r: dict, side: int) -> float:
    w = r.get("winner")
    return 0.5 if w not in (0, 1) else float(w == side)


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
def schedule(run: dict, cfg: dict):
    """(games to play, None, log) while the generation waits for games, else ([], outcome, log)."""
    st, lg, res = run["state"], run["league"], run["res"]
    g, champ = st["gen"], st["champion"]
    spec = {m["spec"]["name"]: m["spec"] for m in lg["members"]}
    rng = np.random.Generator(np.random.PCG64())
    rng.bit_generator.state = st["rng"]
    kids = mutate(spec[champ], lg["table"], rng, cfg["children"])
    opps = [n for n in spec if n != champ]
    rec = {o: [0.0, 0] for o in opps}
    for x in run["lines"]:
        if x["gen"] < g and champ in (x["a"], x["b"]) and x["a"] != x["b"]:
            o, side = (x["b"], 0) if x["a"] == champ else (x["a"], 1)
            if o in rec:
                rec[o][0] += score(x["result"], side)
                rec[o][1] += 1
    used, keys, log = set(), [], [f"gen {g} commit {run['version'][:12]} champion {champ} children "
                                    + " ".join(k["name"] for k in kids)]

    def draw():
        w = np.array([max((1.0 - (rec[o][0] + 1) / (rec[o][1] + 2)) ** 2, 0.05) for o in opps])
        out = []
        for _ in range(cfg["batch"] // 2):
            o, m = opps[int(rng.choice(len(opps), p=w / w.sum()))], lg["maps"][int(rng.integers(len(lg["maps"])))]
            s = 2 * int(rng.integers(2 ** 30))
            while s in used:
                s = 2 * int(rng.integers(2 ** 30))
            used.add(s)
            out.append((o, m, s))
        return out

    def games(c, pairs, copy=False):
        R, v = cfg["max_round"], run["version"]
        return [k for o, m, s in pairs for k in ((c, c if copy else o, m, s, R, v), (c if copy else o, c, m, s + 1, R, v))]

    sp = {**spec, **{k["name"]: k for k in kids}}

    def play(groups):  # the missing games of these key lists, in order, as (key, a spec, b spec); [] when all are in
        for ks in groups:
            keys.extend(k for k in ks if k not in keys)
        return [(k, sp[k[0]], sp[k[1]]) for k in dict.fromkeys(k for ks in groups for k in ks) if k not in res]

    def scores(ks):
        return [score(res[k], k[3] % 2) for k in ks]

    pairs = draw()
    log.append(f" batch 1 games {pairs}")
    if g == 0:
        ks = games(champ, pairs, copy=True)
        if todo := play([ks]):
            return todo, None, log
        x = S.WDL.of(scores(ks))
        lo, hi = S.wilson(x.w + 0.5 * x.d, x.n)
        ok = lo <= 0.5 <= hi
        log.append(f" self-check champion vs copy {S.fmt_rate(S.rate(x))}: {'PASS' if ok else 'STOP'}")
        if not ok:
            return [], {"stop": "self-check", "keys": keys}, log
    alive, hist, b, best = list(range(len(kids))), {i: ([], []) for i in range(len(kids))}, 1, None
    while True:
        ck = games(champ, pairs)
        kk = {i: games(kids[i]["name"], pairs) for i in alive}
        if todo := play([ck] + list(kk.values())):
            return todo, None, log
        cs = scores(ck)
        for i in alive:
            hist[i][0].extend(cs)
            hist[i][1].extend(scores(kk[i]))
        for ks in [ck] + list(kk.values()):
            for k, sc in zip(ks, scores(ks)):
                o = k[1 - k[3] % 2]
                rec[o][0] += sc
                rec[o][1] += 1
        lo, hi = SPRT.bounds
        nxt, ok = [], []
        for i in alive:
            x = S.pair_wdl(*hist[i])
            dx = S.WDL(x.w, 0, x.l)  # the discordant pairs only: a concordant pair says nothing about the difference
            llr, d = SPRT.llr(dx), SPRT.decide(dx)
            d = d or ("cap" if len(hist[i][0]) >= cfg["cap"] else None)
            log.append(f"  child {kids[i]['name']} discordant {x.w}-{x.l} concordant {x.d} llr {llr:+.3f} "
                       f"[{lo:+.3f}, {hi:+.3f}] -> {d or 'continue'}")
            (ok if d == "H1" else nxt if d is None else []).append((-llr, i))
        if ok:
            best = kids[min(ok)[1]]
            break
        nxt.sort()
        alive = [i for _, i in nxt[:math.ceil(len(nxt) / 2)]]
        if len(nxt) > len(alive):
            log.append(f"  halving drops {' '.join(kids[i]['name'] for _, i in nxt[len(alive):])}")
        if not alive:
            break
        b += 1
        pairs = draw()
        log.append(f" batch {b} games {pairs}")
    out = {"kids": kids, "promoted": best, "rng": rng.bit_generator.state, "keys": keys}
    if best:
        pairs = draw()
        log.append(f" holdout games {pairs}")
        ck, bk = games(champ, pairs), games(best["name"], pairs)
        if todo := play([ck, bk]):
            return todo, None, log
        sel = next(S.pair_wdl(*hist[i]) for i in range(len(kids)) if kids[i] is best)
        hold = S.pair_wdl(scores(ck), scores(bk))
        sc = lambda ks: sum(scores(ks)) / len(ks)  # noqa: E731
        out["rng"] = rng.bit_generator.state
        out["test"] = {"selection": [sel.w, sel.d, sel.l, sel.score], "holdout": [hold.w, hold.d, hold.l, hold.score],
                       "holdout_child": sc(bk), "holdout_champion": sc(ck)}
        ch = {k: [spec[champ]["params"].get(k), v] for k, v in best["params"].items() if spec[champ]["params"].get(k) != v}
        log.append(f" promote {best['name']}: selection discordant {sel.w}-{sel.l} concordant {sel.d}; holdout "
                   f"discordant {hold.w}-{hold.l} concordant {hold.d} (child {sc(bk):.3f}, champion {sc(ck):.3f});"
                   f" params " + ", ".join(f"{k} {a} -> {v}" for k, (a, v) in ch.items()))
    else:
        log.append(" no child promoted")
    return [], out, log


# ------------------------------------------------------------------------------------------------------ reporting
def record(run: dict, name: str) -> dict:
    """{opponent: {map: WDL}} of ``name``'s games (self-play games left out)."""
    out: dict = {}
    for x in run["lines"]:
        if name in (x["a"], x["b"]) and x["a"] != x["b"]:
            o, side = (x["b"], 0) if x["a"] == name else (x["a"], 1)
            m = out.setdefault(o, {})
            m[x["map"]] = m.get(x["map"], S.WDL()).add(score(x["result"], side))
    return out


def tot(per_map: dict):
    return S.WDL(*(sum(getattr(x, f) for x in per_map.values()) for f in ("w", "d", "l")))


def report(run: dict, out: dict, kids: list) -> list:
    """The generation's lines: per participant and opponent kind W-D-L; how the games ended."""
    kind = {m["spec"]["name"]: m["kind"] for m in run["league"]["members"]}
    role = {run["state"]["champion"]: "champion", **{k["name"]: "child " + k["name"] for k in kids}}
    wdl, ends = {}, {"death": 0, "cap": 0, "errors": 0, "rounds": []}
    for k in out["keys"]:
        r, side = run["res"][k], k[3] % 2
        o = "self" if k[0] == k[1] else kind.get(k[1 - side], "?")
        t = (role.get(k[side], k[side]), o)
        wdl[t] = wdl.get(t, S.WDL()).add(score(r, side))
        ends[r.get("why")] = ends.get(r.get("why"), 0) + 1
        ends["errors"] += bool(r.get("errors"))
        ends["rounds"].append(r.get("round") or 0)
    lines = [f"  {p} vs {o}: {x.w}-{x.d}-{x.l}" for (p, o), x in sorted(wdl.items())]
    rd = ends.pop("rounds")
    lines.append(f"  ends: deaths {ends.pop('death')}, round cap {ends.pop('cap')}, games with errors "
                 f"{ends.pop('errors')}, mean round {sum(rd) / max(1, len(rd)):.2f}" + (f", other {ends}" if ends else ""))
    return lines


# ------------------------------------------------------------------------------------------------------- the step
def _play(job):
    f, a, b, m, s, r = job
    return f(a, b, m, s, r)


def step(run: dict, play, workers: int, cfg: dict) -> bool:
    """One generation (resumes the one in progress). False when the self-check stopped the run."""
    st, d = run["state"], run["dir"]
    if st.get("open") is None:
        st["open"] = cfg
        V.write_json(d / "state.json", st)
    elif st["open"] != cfg:
        print(f"generation {st['gen']} in progress: its settings {st['open']} are kept")
    cfg, g = st["open"], st["gen"]
    spec = {m["spec"]["name"]: m["spec"] for m in run["league"]["members"]}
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
                    replayed += k in run["res"]
                    line = {"a": k[0], "b": k[1], "map": k[2], "seed": k[3], "max_round": k[4], "version": k[5],
                            "gen": g, "result": r}
                    f.write(json.dumps(line, sort_keys=True) + "\n")
                    f.flush()
                    run["lines"].append(line)
                    run["res"][k] = r
                    played += 1
    finally:
        if pool:
            pool.close()
            pool.join()
    wall = time.time() - t0
    for x in report(run, out, out.get("kids", [])):
        print(x)
    print(f"  found {len(out['keys']) - played} / played {played} / replayed {replayed}"
          + (f"; {played / wall * 3600 / workers:.0f} games per hour per process" if played and wall > 0 else ""))
    if out.get("stop"):
        print(f"STOP: {out['stop']}")
        return False
    lg, best = run["league"], out["promoted"]
    old = st["champion"]
    if best:
        for m in lg["members"]:
            if m["spec"]["name"] == old:
                m["kind"] = "past"
        if best["name"] not in spec:
            lg["members"].append({"spec": best, "kind": "champion", "gen": g + 1, "parent": old})
        st["champion"] = best["name"]
    V.write_json(d / "league.json", lg)
    gl = d / "generations.jsonl"
    last = gl.read_text().splitlines()[-1:] if gl.is_file() else []
    if not last or json.loads(last[0])["gen"] != g:
        rec = {o: [x.w, x.d, x.l, x.n] for o, x in ((o, tot(m)) for o, m in record(run, st["champion"]).items())}
        summ = {"gen": g, "champion": st["champion"], "previous": old, "promoted": best["name"] if best else None,
                "changes": {k: [spec[old]["params"].get(k), v] for k, v in best["params"].items()
                            if spec[old]["params"].get(k) != v} if best else {},
                "test": out.get("test"), "games": len(out["keys"]), "record": rec}
        with open(gl, "a") as f:
            f.write(json.dumps(summ, sort_keys=True) + "\n")
    st.update(gen=g + 1, rng=out["rng"], open=None)
    V.write_json(d / "state.json", st)
    return True


def budget(children: int, batch: int, cap: int, first: bool) -> int:
    """The most games one generation plays: batch * sum over the batches of (children still in + the champion),
    halving after each batch, cap / batch batches; plus the holdout (2 * batch) and at generation 0 the self-check."""
    n, total = children, 0
    for _ in range(math.ceil(cap / batch)):
        total += batch * (n + 1)
        n = math.ceil(n / 2)
    return total + 2 * batch + (batch if first else 0)


def run_steps(run: str, gens: int, play, workers: int, cfg: dict, version: str) -> None:
    for _ in range(gens):
        if not step(load(run, version), play, workers, cfg):
            return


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


def fake_play(a: dict, b: dict, map_name: str, seed: int, max_round: int) -> dict:
    """A game won by ``a`` with probability logistic(strength a - strength b), drawn from a hash of the names, map
    and seed."""
    import hashlib
    h = hashlib.sha256(json.dumps([a["name"], b["name"], map_name, seed]).encode()).digest()
    u = int.from_bytes(h[:8], "big") / 2.0 ** 64
    w = 0 if u < 1.0 / (1.0 + math.exp(fake_strength(b) - fake_strength(a))) else 1
    return {"winner": w, "why": "death" if h[8] % 2 else "cap", "a_side": 0, "tick": 0, "round": 5 + h[9] % 10,
            "lives": [0, 0], "money": [0, 0], "seconds": 0.0, "errors": []}


class _Stop(Exception):
    pass


def fake() -> int:
    seeds = [{"kind": "bot", "params": {t["name"]: t["default"] for t in FAKE_TABLE}, "plan": None},
             {"kind": "script", "name": "rush_weak", "strength": -5.0},
             {"kind": "script", "name": "rush_strong", "strength": -2.0}]
    cfg = dict(DEFAULTS, max_round=20)
    runs = {"A": 1, "B": 4, "C": 1, "D": 1}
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
    files = {r: {f: (store() / f"_fake_{r}" / f).read_bytes() for f in
                 ("games.jsonl", "league.json", "state.json", "generations.jsonl")} for r in runs}
    a = load("_fake_A", "fake")
    gens = [json.loads(x) for x in files["A"]["generations.jsonl"].decode().splitlines()]
    spec = {m["spec"]["name"]: m["spec"] for m in a["league"]["members"]}
    s = [fake_strength(spec[gens[0]["previous"]])] + [fake_strength(spec[x["champion"]]) for x in gens]
    keys = [tuple(x[k] for k in ("a", "b", "map", "seed", "max_round", "version")) for x in a["lines"]]
    print("\n".join(logs["A"].getvalue().splitlines()[:30]))
    print("...")
    print("\n".join(logs["A"].getvalue().splitlines()[-30:]))
    print("run C around the stop:")
    c = logs["C"].getvalue().splitlines()
    i = c.index("-- stopped --")
    print("\n".join(c[i - 3:i + 4]))
    print(next(x for x in c[i:] if "found" in x))
    dl = logs["D"].getvalue().splitlines()
    print("run D after its last line was cut: " + next(x for x in dl[dl.index("-- stopped --"):] if "found" in x))
    print("\n".join(x for x in logs["A"].getvalue().splitlines() if x.startswith(" promote")))
    print(f"4 runs x 30 generations in {wall:.1f} s; {len(keys)} games in A; promotions "
          f"{sum(1 for x in gens if x['promoted'])}; budget per generation {budget(**DEFAULTS, first=False)} "
          f"(generation 0: {budget(**DEFAULTS, first=True)}); most played {max(x['games'] for x in gens)}, "
          f"mean {len(keys) / len(gens):.0f}")
    print("champion strength by generation: " + " ".join(f"{v:.2f}" for v in s))
    checks = [("champion's hidden strength rises", s[-1] > s[0]),
              ("stopped in generation 7 and resumed: identical files", files["A"] == files["C"]),
              ("last games.jsonl line cut mid-line, resumed: identical files", files["A"] == files["D"]),
              ("--workers 1 and 4: identical files", files["A"] == files["B"]),
              ("no game key twice", len(keys) == len(set(keys))),
              ("self-check ran and passed", "self-check champion vs copy" in logs["A"].getvalue()
               and "STOP" not in logs["A"].getvalue()),
              ("every promotion has a holdout line", all(x["test"] and x["test"]["holdout"] for x in gens
                                                         if x["promoted"]))]
    for name, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    return 0 if all(ok for _, ok in checks) else 1


# ------------------------------------------------------------------------------------------------------- the CLI
def main(argv: list | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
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
        if c == "step":
            p.add_argument("--generations", type=int, default=1)
            p.add_argument("--workers", type=int, default=1)
            p.add_argument("--max-round", type=int, required=True)
            p.add_argument("--arena", default="league_lib.arena:play")
    a = ap.parse_args(argv)
    if a.cmd == "init":
        init(a.run, a.maps, json.loads(Path(a.table).read_text()), json.loads(Path(a.league).read_text()), a.seed)
        return 0
    ver = V.git_head(ROOT) or "unknown"
    run = load(a.run, ver)
    if a.cmd == "plan":
        mean = {}
        for r in (a.run, "_fake_A"):  # this run's mean games per generation, and the fake run's
            f = store() / r / "generations.jsonl"
            g = [json.loads(x)["games"] for x in f.read_text().splitlines()] if f.is_file() else []
            mean[r] = f"{sum(g) / len(g):.0f} over {len(g)} generations" if g else "none yet"
        print(f"next generation ({run['state']['gen']}) plays at most "
              f"{budget(a.children, a.batch, a.cap, run['state']['gen'] == 0)} games; mean per generation: this run "
              f"{mean[a.run]}, the fake run _fake_A {mean['_fake_A']} (defaults)")
        return 0
    if a.cmd == "table":
        r = record(run, run["state"]["champion"])
        maps = run["league"]["maps"]
        print(f"champion {run['state']['champion']}: wins-draws-losses / games, total then " + " ".join(maps))
        for m in run["league"]["members"]:
            o = m["spec"]["name"]
            x = r.get(o, {})
            t = tot(x)
            cells = " ".join(f"{y.w}/{y.n}" for y in (x.get(mp_, S.WDL()) for mp_ in maps))
            print(f"{o:>14} {m['kind']:>8}  {t.w}-{t.d}-{t.l}/{t.n}  {cells}")
        return 0
    if a.batch % 2:
        raise SystemExit("--batch is a number of games: even (each pairing is played on both sides)")
    mod, fn = a.arena.split(":")
    play = getattr(importlib.import_module(mod), fn)
    cfg = {"children": a.children, "batch": a.batch, "cap": a.cap, "max_round": a.max_round}
    run_steps(a.run, a.generations, play, a.workers, cfg, ver)
    return 0


if __name__ == "__main__":
    sys.exit(main())
