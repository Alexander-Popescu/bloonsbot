"""The ordering surrogate: fit, evaluate, export (branch ``train-prior``; G4 plan §3.5 / §5.2 step 3,
``docs/training/PRIOR.md``, ``bloonsim/train/prior.py``).

    python tools/train_prior.py fit --forks A.forks.jsonl.gz[,B...] [--positions P.positions.jsonl] --out p1.npz
                                    [--split train|holdout|all] [--seed 1] [--threads 1] [--epochs 300] [--lr 3e-3]
                                    [--hidden 64] [--rank-weight 1.0] [--workers 0]
        fits the plan prior on the label files' lattice questions (features from the replayed positions; the
        positions default to the label file's ``X.positions.jsonl``) and writes the weights (hook plan_prior, kind
        score; deterministic bytes with --threads 1).
    python tools/train_prior.py eval --forks HOLDOUT[,...] --npz p1.npz [--positions P] [--split holdout]
                                     [--floor tags] [--json OUT.json]
        per role (kill / threat lattices): the decisive fork's rank under the cheap and the learned order (median,
        p90; decisive = the first robust kill / the first plan not held), the share within 1 / 2 / 4 / 8 forks, the
        forks spent up to the decisive one.
    python tools/train_prior.py export --npz p1.npz --name p1 [--mode learned] [--floor tags] [--out-dir DIR]
        writes the behaviour <name>.json + .npz (train.behaviours.write_behaviour from default, plan_prior.mode set).

Fitting is offline work on label files the coordinator produced (AGENT_RULES §1: no evaluation run here).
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


def _queries(a: argparse.Namespace) -> list:
    from bloonsim.train import prior as tp

    paths = [p.strip() for p in str(a.forks).split(",") if p.strip()]
    qs = tp.select_split(tp.load_queries(paths), a.split, a.holdout_frac)
    if getattr(a, "positions", None):
        pos_files = [p.strip() for p in str(a.positions).split(",") if p.strip()]
    else:
        pos_files = [str(tp.positions_for(p)) for p in paths]
    if len(pos_files) == 1:
        return tp.ReplayFeaturizer(pos_files[0], workers=a.workers)(qs)
    if len(pos_files) != len(paths):
        raise SystemExit("--positions: one file, or one per --forks file")
    out = []
    for fp, pp in zip(paths, pos_files):
        sub = tp.select_split(tp.load_queries([fp]), a.split, a.holdout_frac)
        out.extend(tp.ReplayFeaturizer(pp, workers=a.workers)(sub))
    return out


def cmd_fit(a: argparse.Namespace) -> int:
    from bloonsim.train import prior as tp
    from bloonsim.train.torchio import save_npz

    t0 = time.perf_counter()
    qs = _queries(a)
    res = tp.fit(qs, seed=a.seed, threads=a.threads, epochs=a.epochs, lr=a.lr, hidden=a.hidden,
                 rank_weight=a.rank_weight)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    save_npz(out, res.arrays)
    print(f"fit: {res.queries} queries, {res.rows} rows, {res.pairs} pairs, data {res.digest}, loss "
          f"{res.losses[0]:.4f} -> {res.losses[-1]:.4f} in {time.perf_counter() - t0:.1f} s -> {out}")
    return 0


def cmd_eval(a: argparse.Namespace) -> int:
    from bloonsim.train import prior as tp

    qs = _queries(a)
    rep = tp.evaluate(qs, tp.load_fn(a.npz), floor=a.floor)
    print(tp.format_report(rep))
    if a.json:
        Path(a.json).write_text(tp.report_json(rep) + "\n", encoding="utf-8")
        print(f"report -> {a.json}")
    return 0


def cmd_export(a: argparse.Namespace) -> int:
    import numpy as np

    from bloonsim.train.behaviours import write_behaviour

    with np.load(a.npz, allow_pickle=False) as z:
        arrays = {str(k): np.asarray(z[k]) for k in z.files if str(k).startswith("plan_prior/")}
    if not arrays:
        raise SystemExit(f"{a.npz}: no plan_prior arrays")
    path = write_behaviour(a.name, base=a.base, overrides={"plan_prior.mode": a.mode, "plan_prior.floor": a.floor},
                           arrays=arrays, out_dir=a.out_dir, overwrite=a.overwrite,
                           doc=f"plan prior {a.mode} (floor {a.floor}) from {Path(a.npz).name} "
                               f"(tools/train_prior.py export; docs/training/PRIOR.md)")
    print(f"behaviour -> {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--forks", required=True, help="fork label files (comma-separated)")
        p.add_argument("--positions", default=None, help="positions file(s); default: next to each label file")
        p.add_argument("--split", default="all", choices=("train", "holdout", "all"))
        p.add_argument("--holdout-frac", type=float, default=0.5)
        p.add_argument("--workers", type=int, default=0, help="replay processes (0 = inline)")

    f = sub.add_parser("fit")
    common(f)
    f.add_argument("--out", required=True)
    f.add_argument("--seed", type=int, default=1)
    f.add_argument("--threads", type=int, default=1)
    f.add_argument("--epochs", type=int, default=300)
    f.add_argument("--lr", type=float, default=3e-3)
    f.add_argument("--hidden", type=int, default=64)
    f.add_argument("--rank-weight", type=float, default=1.0)
    e = sub.add_parser("eval")
    common(e)
    e.add_argument("--npz", required=True)
    e.add_argument("--floor", default="tags")
    e.add_argument("--json", default=None)
    x = sub.add_parser("export")
    x.add_argument("--npz", required=True)
    x.add_argument("--name", required=True)
    x.add_argument("--base", default="default")
    x.add_argument("--mode", default="learned", choices=("learned", "shadow"))
    x.add_argument("--floor", default="tags")
    x.add_argument("--out-dir", default=None)
    x.add_argument("--overwrite", action="store_true")
    a = ap.parse_args(argv)
    return {"fit": cmd_fit, "eval": cmd_eval, "export": cmd_export}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
