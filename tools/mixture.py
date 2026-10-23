"""Opponent mixtures for the league (bloonsim/eval/mixture.py; docs/training/G4_STAGES45_PLAN_2026-10-23.md §3.2,
§4.2; docs/training/MIXTURE.md). Minutes of work, no game played.

    python3 -I tools/venv_run.py . tools/mixture.py build --champion 0 --name lg0 --meta uniform
    python3 -I tools/venv_run.py . tools/mixture.py build --champion 1 --name lg1 [--meta lb] [--include a,b]
    python3 -I tools/venv_run.py . tools/mixture.py show lg1
    python3 -I tools/venv_run.py . tools/mixture.py check lg1 [--jobs 1000] [--maps park,the_rift] [--seed 1]

build: the meta-solver over the pool's history rows of --champion (active set = non-duplicate members with a Wilson
lower bound >= --floor-lb, plus --include and the yardstick) -> bloonsim/eval/mixtures/<name>.json (--out
elsewhere); the file's built block carries the date, the commit and the pool's sha16. show: the weights. check: the
draw frequencies of --jobs planted harness jobs (bot meta, opponent mixture:<name>) per map against the weights
(z = (count - n w) / sqrt(n w (1 - w)); |z| > 3 is flagged).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any


def _args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--champion", type=int, required=True)
    b.add_argument("--name", required=True)
    b.add_argument("--meta", default="lb", choices=("lb", "uniform", "nash"))
    b.add_argument("--include", default="", help="members kept whatever their bound, comma separated")
    b.add_argument("--floor-lb", type=float, default=0.20)
    b.add_argument("--eps", type=float, default=0.20)
    b.add_argument("--yardstick", default="br_killfinder:0.15", help="<member>:<share>, or none")
    b.add_argument("--keep-duplicates", action="store_true")
    b.add_argument("--no-per-map", action="store_true")
    b.add_argument("--min-cell-games", type=int, default=12)
    b.add_argument("--pool", default=None)
    b.add_argument("--out", default=None, help="mixture file (default bloonsim/eval/mixtures/<name>.json)")
    s = sub.add_parser("show")
    s.add_argument("name")
    c = sub.add_parser("check")
    c.add_argument("name")
    c.add_argument("--jobs", type=int, default=1000)
    c.add_argument("--maps", default=None, help="default: the mixture's by_map maps, else park,the_rift")
    c.add_argument("--seed", type=int, default=1)
    return ap.parse_args(argv)


def build(A: argparse.Namespace) -> dict[str, Any]:
    from bloonsim.eval.harness import EXPLOITERS, git_commit, load_exploiter_entries
    from bloonsim.eval.mixture import build_mixture, save_mixture

    pool = Path(A.pool) if A.pool else Path(EXPLOITERS)
    rows = load_exploiter_entries(pool)
    ys = None if A.yardstick.lower() == "none" else (A.yardstick.rpartition(":")[0],
                                                     float(A.yardstick.rpartition(":")[2]))
    built = {"date": _dt.date.today().isoformat(), "commit": git_commit(),
             "pool_sha16": hashlib.sha256(pool.read_bytes()).hexdigest()[:16]}
    m = build_mixture(rows, A.champion, name=A.name, meta=A.meta, floor_lb=A.floor_lb, eps=A.eps, yardstick=ys,
                      include=tuple(x.strip() for x in A.include.split(",") if x.strip()),
                      exclude_duplicates=not A.keep_duplicates, per_map=not A.no_per_map,
                      min_cell_games=A.min_cell_games, built=built)
    p = save_mixture(m, A.out)
    print(f"wrote {p}")
    return m.to_dict()


def show(name: str) -> dict[str, Any]:
    from bloonsim.eval.mixture import file_sha16, load_mixture

    m = load_mixture(name)
    print(f"mixture {m.name} ({m.meta}), champion {m.champion_id}, sha16 {file_sha16(m)}, file {m.path}")
    print(f"built: {json.dumps(m.built, sort_keys=True)}")
    for k in m.members:
        per = "  ".join(f"{mp} {t.get(k, 0.0):.3f}" for mp, t in m.by_map.items())
        print(f"  {k:24s} {m.weights[k]:.6f}" + (f"   {per}" if per else ""))
    return m.to_dict()


def check(name: str, *, jobs: int, maps: str | None, seed: int) -> dict[str, Any]:
    """The draw frequencies of ``jobs`` harness jobs per map against the weights of that map."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.eval import harness
    from bloonsim.eval.mixture import load_mixture, mixture_spec

    m = load_mixture(name)
    ms = tuple(x.strip() for x in maps.split(",")) if maps else (tuple(m.by_map) or ("park", "the_rift"))
    cfg = harness.EvalConfig(bot="meta", opponent=mixture_spec(m), maps=ms, seed=seed)
    _, metas = harness.build_jobs(cfg, load_game_data(), 0, jobs)
    out: dict[str, Any] = {}
    worst = 0.0
    for mp in ms:
        games = [g for g in metas if g.map_name == mp]
        n = len(games)
        t = m.table(mp)
        rows = {}
        for k in m.members:
            c = sum(1 for g in games if g.opponent == f"exploiters:{k}")
            w = t[k]
            sd = math.sqrt(n * w * (1 - w)) if 0 < w < 1 else 0.0
            z = (c - n * w) / sd if sd > 0 else (0.0 if c == round(n * w) else math.inf)
            worst = max(worst, abs(z))
            rows[k] = {"count": c, "expected": n * w, "z": z}
            print(f"  {mp:10s} {k:24s} {c:5d} / {n} expected {n * w:7.1f} z {z:+.2f}" + ("  <-" if abs(z) > 3 else ""))
        out[mp] = rows
    print(f"worst |z| {worst:.2f}")
    return {"maps": out, "worst_z": worst}


def main(argv: list[str] | None = None) -> int:
    A = _args(argv)
    if A.cmd == "build":
        build(A)
    elif A.cmd == "show":
        show(A.name)
    else:
        r = check(A.name, jobs=A.jobs, maps=A.maps, seed=A.seed)
        return 0 if r["worst_z"] <= 3 else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
