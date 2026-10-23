"""Thinks-off self-play runs (branch ``train-macro``; G4 plan §3.7, §5.3 step 1; docs/training/MACRO.md).

    python3 -I tools/venv_run.py . tools/selfplay.py bench --games 64 --workers 16 --policy s3_base \
        --maps park,the_rift --opponents self:1.0 --out docs/training/runs/s3_bench
    python3 -I tools/venv_run.py . tools/selfplay.py replay --check 8 --workers 16 --out docs/training/runs/s3_check
    python3 -I tools/venv_run.py . tools/selfplay.py show --shards docs/training/runs/s3_bench/shards

``bench``: ``selfplay.run`` -> games / s (wall clock here, never in bloonsim/), boundaries / game, forks / game by
query kind, refusals, outcomes by opponent, as JSON (``--json``) and on stdout. ``replay --check N``: N games on 0
workers and on ``--workers``: every shard's arrays equal (exit 1 otherwise). ``show``: per shard T, outcome, choice
histogram.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _cfg(a: argparse.Namespace, out: str, games: int):
    from bloonsim.train.selfplay import SelfPlayCfg

    return SelfPlayCfg(maps=tuple(m for m in a.maps.split(",") if m), games=games, seed=a.seed, policy=a.policy,
                       opponents=a.opponents, temperature=a.temperature, epsilon=a.epsilon, max_round=a.rounds,
                       out_dir=out, commit=a.commit)


def cmd_bench(a: argparse.Namespace) -> int:
    from bloonsim.train.selfplay import run

    t0 = time.perf_counter()
    st = run(_cfg(a, a.out, a.games), workers=a.workers)
    wall = time.perf_counter() - t0
    d = {"wall_s": round(wall, 2), "games_per_s": round(st.games / wall, 4) if wall > 0 else None, **st.as_dict()}
    print(json.dumps(d, indent=1, sort_keys=True))
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(json.dumps(d, indent=1, sort_keys=True))
    return 0


def cmd_replay(a: argparse.Namespace) -> int:
    from bloonsim.train.selfplay import run
    from bloonsim.train.traj import read_shard

    s0 = run(_cfg(a, str(Path(a.out) / "w0"), a.check), workers=0)
    sn = run(_cfg(a, str(Path(a.out) / f"w{a.workers}"), a.check), workers=a.workers)
    bad = 0
    for p, q in zip(sorted(s0.shards), sorted(sn.shards)):
        x, y = read_shard(p), read_shard(q)
        same = x.meta == y.meta and sorted(x.arrays) == sorted(y.arrays) and all(
            (x.arrays[k] == y.arrays[k]).all() for k in x.arrays)
        bad += 0 if same else 1
        print(("equal " if same else "DIFFER ") + Path(p).name)
    print(f"{len(s0.shards)} shards, {bad} differ")
    return 1 if bad or len(s0.shards) != len(sn.shards) else 0


def cmd_show(a: argparse.Namespace) -> int:
    from collections import Counter

    from bloonsim.train.traj import iter_shards

    for sh in iter_shards(a.shards):
        c = Counter(int(i) for i in sh.choice)
        print(f"{sh.path.name}: T={len(sh)} outcome={float(sh.outcome):+.0f} end_round={int(sh.end_round)} "
              f"choices={dict(sorted(c.items()))}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("bench", "replay"):
        s = sub.add_parser(name)
        s.add_argument("--games", type=int, default=64)
        s.add_argument("--workers", type=int, default=16)
        s.add_argument("--policy", default="default")
        s.add_argument("--maps", default="park,the_rift")
        s.add_argument("--opponents", default="self:1.0")
        s.add_argument("--temperature", type=float, default=1.0)
        s.add_argument("--epsilon", type=float, default=0.05)
        s.add_argument("--rounds", type=int, default=40)
        s.add_argument("--seed", type=int, default=1)
        s.add_argument("--commit", default="")
        s.add_argument("--out", default="docs/training/runs/selfplay")
        s.add_argument("--json", default=None)
        if name == "replay":
            s.add_argument("--check", type=int, default=8)
    s = sub.add_parser("show")
    s.add_argument("--shards", required=True)
    a = ap.parse_args(argv)
    return {"bench": cmd_bench, "replay": cmd_replay, "show": cmd_show}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
