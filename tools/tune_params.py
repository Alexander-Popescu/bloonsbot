"""Sample-efficient Bayesian (GP-UCB / EI) optimizer over bloonsBot plan.Params.

Evaluates continuous decision parameters using tools/fast_eval.py on a fast subset or full triage
suite, fits a scikit-learn Gaussian Process surrogate over normalized parameter space, selects
high-expected-improvement / UCB candidates, and logs the best configuration to qualia.table("bot-eval").

Works completely offline with numpy + scipy + scikit-learn (no external pip installs required).

Usage:
    python tools/tune_params.py --trials 10 --workers 14 --mode triage --task-id T-...
"""

from __future__ import annotations

import argparse
import asyncio
import json
import multiprocessing as mp
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import Matern, WhiteKernel

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import fast_eval as FE

#: Search space over general continuous decision parameters in bloonsim/decision_core/plan.py
SPACE: dict[str, tuple[float, float, str]] = {
    "LIFE_FLOOR": (45.0, 95.0, "int"),
    "LIFE_SHARE": (0.40, 0.78, "float"),
    "DEFEND_MARGIN": (1.05, 1.45, "float"),
    "KILL_MARGIN": (1.05, 1.40, "float"),
    "KILL_FARM_SHARE": (0.45, 0.90, "float"),
    "BAIT_SHARE": (0.05, 0.28, "float"),
    "RETAIN_CORE": (0.75, 1.00, "float"),
    "RETAIN_SPARE": (0.40, 0.80, "float"),
    "BUFFER_RUSHES": (2.0, 5.0, "int"),
    "WEALTH_STEP": (1.12, 1.38, "float"),
}

KEYS = list(SPACE.keys())


def decode(u: np.ndarray) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for i, k in enumerate(KEYS):
        lo, hi, kind = SPACE[k]
        val = lo + float(np.clip(u[i], 0.0, 1.0)) * (hi - lo)
        out[k] = int(round(val)) if kind == "int" else round(val, 4)
    return out


def encode_default() -> np.ndarray:
    from bloonsim.decision_core import plan as P

    d = P.DEFAULT
    u = np.zeros(len(KEYS), dtype=float)
    for i, k in enumerate(KEYS):
        lo, hi, _ = SPACE[k]
        u[i] = np.clip((float(getattr(d, k)) - lo) / (hi - lo), 0.0, 1.0)
    return u


def eval_params(params: dict[str, Any], mode: str, workers: int) -> dict[str, Any]:
    jobs = FE.build_jobs(mode, params)
    t0 = time.time()
    with mp.get_context("spawn").Pool(workers) as pool:
        rows = list(pool.imap_unordered(FE._run_one, jobs))
    summary = FE.summarize(rows, time.time() - t0)
    return summary


def propose_next(X: np.ndarray, y: np.ndarray, rng: np.random.Generator, kappa: float = 1.8) -> np.ndarray:
    kernel = Matern(nu=2.5, length_scale=np.ones(X.shape[1]), length_scale_bounds=(0.1, 10.0)) + WhiteKernel(
        noise_level=0.2, noise_level_bounds=(1e-3, 5.0)
    )
    gp = GaussianProcessRegressor(kernel=kernel, normalize_y=True, n_restarts_optimizer=3, random_state=int(rng.integers(0, 10000)))
    gp.fit(X, y)
    # Sample 4000 candidates (half uniform Sobol-like, half local perturbations around top-2 points)
    cand_global = rng.uniform(0.0, 1.0, size=(2000, X.shape[1]))
    top_idx = np.argsort(y)[-min(2, len(y)):]
    local_parts = [
        np.clip(X[i] + rng.normal(0.0, 0.12, size=(1000, X.shape[1])), 0.0, 1.0)
        for i in top_idx
    ]
    cands = np.vstack([cand_global, *local_parts])
    mu, sd = gp.predict(cands, return_std=True)
    ucb = mu + kappa * sd
    # Keep minimum distance from already-evaluated points
    dists = np.min(np.linalg.norm(cands[:, None, :] - X[None, :, :], axis=2), axis=1)
    ucb = np.where(dists < 0.04, -1e9, ucb)
    return cands[int(np.argmax(ucb))]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Bayesian (GP-UCB) optimizer for bloonsBot plan.Params")
    ap.add_argument("--trials", type=int, default=8, help="Total evaluations including default + Sobol warm start")
    ap.add_argument("--workers", type=int, default=14)
    ap.add_argument("--mode", choices=("triage", "full"), default="triage")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--layer", type=int, default=2)
    ap.add_argument("--table", default="bot-eval")
    ap.add_argument("--task-id", default=None)
    ap.add_argument("--approach", default="GP-UCB tuned plan.Params")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    rng = np.random.default_rng(args.seed)
    branch, commit = FE._git_info(ROOT)
    history: list[dict[str, Any]] = []
    X_list: list[np.ndarray] = []
    y_list: list[float] = []

    # Warm start: default params, then 3 structured perturbations, then GP-UCB
    warm: list[np.ndarray] = [encode_default()]
    for scale in (0.18, 0.25, 0.35):
        warm.append(np.clip(encode_default() + rng.normal(0.0, scale, size=len(KEYS)), 0.0, 1.0))

    best: dict[str, Any] | None = None
    for t in range(args.trials):
        if t < len(warm):
            u = warm[t]
            src = "default" if t == 0 else "warm_perturb"
        else:
            u = propose_next(np.vstack(X_list), np.array(y_list, dtype=float), rng)
            src = "gp_ucb"
        params = decode(u)
        print(f"\n--- Trial {t + 1}/{args.trials} ({src}) ---", flush=True)
        print("params:", json.dumps(params), flush=True)
        summary = eval_params(params, args.mode, args.workers)
        # Hard penalty for any main loss or extreme think latency
        obj = float(summary["survival_win_score"]) - (10.0 if summary["main_losses"] > 0 else 0.0) - max(
            0.0, float(summary["p95_slowest_think_s"]) - 3.5
        )
        X_list.append(u)
        y_list.append(obj)
        entry = {"trial": t + 1, "source": src, "params": params, "summary": summary, "objective": round(obj, 3)}
        history.append(entry)
        print(
            f"result: score={summary['survival_win_score']} wins={summary['main_wins']} "
            f"losses={summary['main_losses']} push_vis={summary['push_deaths_vis']} "
            f"r15_tot={summary['r15_total_money_6s']} p95={summary['p95_slowest_think_s']}s "
            f"wall={summary['wall_s']}s obj={obj:.3f}",
            flush=True,
        )
        if best is None or entry["objective"] > best["objective"]:
            best = entry

    assert best is not None
    out_path = Path(args.out) if args.out else ROOT / "game_data" / "test" / f"gp_tune_{commit}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"best": best, "history": history}, indent=2), encoding="utf-8")
    print(f"\n=== BEST PARAMS (trial {best['trial']}) ===", flush=True)
    print(json.dumps(best["params"], indent=2), flush=True)
    print(f"Saved tuning log -> {out_path}", flush=True)

    if args.task_id:
        record = {
            **best["summary"],
            "layer": int(args.layer),
            "approach": str(args.approach),
            "mode": str(args.mode),
            "branch": branch,
            "commit": commit,
        }
        bind_cols = [
            "survival_win_score",
            "main_wins",
            "main_losses",
            "push_deaths_vis",
            "r15_total_money_6s",
            "p95_slowest_think_s",
        ]
        receipt = asyncio.run(FE.record_to_qualia(args.table, args.task_id, record, bind_cols))
        print(f"Qualia table receipt: {receipt}", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
