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


#: High-signal 14-game screening subset of triage (5 tight/slow/draw main games + 9 push_vis covering all baseline deaths)
SCREEN_IDS = frozenset({
    "human|DUEKHHY/0|seat|0",
    "human|DUEKWVA/0|seat|0",
    "human|live:arena_20261106T043203Z|seat|0",
    "real|rush_engineer|in_ruins|0",
    "real|rush_sub_app|baggage_claim|0",
    "push_vis|P2|game|0",
    "push_vis|P2|in_ruins|0",
    "push_vis|P2|interchange|0",
    "push_vis|P2|sprinkler|0",
    "push_vis|P3|game|0",
    "push_vis|P3|in_ruins|0",
    "push_vis|P6|game|0",
    "push_vis|P6|interchange|0",
    "push_vis|P7|sprinkler|0",
})


def _job_priority(job: dict[str, Any]) -> tuple[int, str]:
    """Schedule longest games first to eliminate multiprocessing pool tail stalls."""
    jid = str(job["id"])
    if "|P7|" in jid:
        return (0, jid)
    if "|P6|" in jid:
        return (1, jid)
    if jid.startswith("real|"):
        return (2, jid)
    if "|P3|" in jid or "|P2|" in jid:
        return (3, jid)
    return (4, jid)


def encode_params(params: dict[str, Any]) -> np.ndarray:
    u = np.zeros(len(KEYS), dtype=float)
    for i, k in enumerate(KEYS):
        lo, hi, _ = SPACE[k]
        u[i] = np.clip((float(params[k]) - lo) / (hi - lo), 0.0, 1.0)
    return u


def eval_params(params: dict[str, Any], mode: str, workers: int) -> tuple[dict[str, Any], dict[str, Any]]:
    base_mode = "triage" if mode == "screen" else mode
    jobs = FE.build_jobs(base_mode, params)
    if mode == "screen":
        jobs = [j for j in jobs if j["id"] in SCREEN_IDS]
    jobs.sort(key=_job_priority)
    t0 = time.time()
    with mp.get_context("spawn").Pool(workers) as pool:
        rows = list(pool.imap_unordered(FE._run_one, jobs))
    summary = FE.summarize(rows, time.time() - t0)
    push_by_tier: dict[str, int] = {}
    cuts = 0
    for r in rows:
        if r.get("why") == "cut":
            cuts += 1
        if r["group"] == "push_vis" and r["result"] == "loss":
            tier = r["id"].split("|")[1]
            push_by_tier[tier] = push_by_tier.get(tier, 0) + 1
    diag = {
        "n_games": len(rows),
        "cuts": cuts,
        "push_deaths_by_tier": dict(sorted(push_by_tier.items())),
        "main_loss_ids": sorted(r["id"] for r in rows if r["group"] == "main" and r["result"] == "loss"),
    }
    return summary, diag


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
    ap.add_argument("--trials", type=int, default=8, help="Total evaluations including default + warm start")
    ap.add_argument("--workers", type=int, default=14)
    ap.add_argument("--mode", choices=("screen", "triage", "full"), default="triage")
    ap.add_argument("--confirm-top", type=int, default=0, help="If >0 in screen mode, confirm top-K distinct configs on full triage")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--layer", type=int, default=2)
    ap.add_argument("--table", default="bot-eval")
    ap.add_argument("--task-id", default=None)
    ap.add_argument("--approach", default="GP-UCB tuned plan.Params")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    rng = np.random.default_rng(args.seed)
    branch, commit = FE._git_info(ROOT)
    out_path = Path(args.out) if args.out else ROOT / "game_data" / "test" / f"gp_tune_{commit}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    history: list[dict[str, Any]] = []
    X_list: list[np.ndarray] = []
    y_list: list[float] = []

    # Warm start: default, informed pilot extremes (aggro-kill, high-defense, balanced), then GP-UCB
    warm: list[tuple[str, np.ndarray]] = [
        ("default", encode_default()),
        ("warm_aggro", encode_params({
            "LIFE_FLOOR": 48, "LIFE_SHARE": 0.45, "DEFEND_MARGIN": 1.10, "KILL_MARGIN": 1.08,
            "KILL_FARM_SHARE": 0.50, "BAIT_SHARE": 0.25, "RETAIN_CORE": 0.95, "RETAIN_SPARE": 0.75,
            "BUFFER_RUSHES": 2, "WEALTH_STEP": 1.35,
        })),
        ("warm_highdef", encode_params({
            "LIFE_FLOOR": 95, "LIFE_SHARE": 0.78, "DEFEND_MARGIN": 1.45, "KILL_MARGIN": 1.15,
            "KILL_FARM_SHARE": 0.90, "BAIT_SHARE": 0.20, "RETAIN_CORE": 1.00, "RETAIN_SPARE": 0.40,
            "BUFFER_RUSHES": 5, "WEALTH_STEP": 1.12,
        })),
        ("warm_balanced", encode_params({
            "LIFE_FLOOR": 55, "LIFE_SHARE": 0.50, "DEFEND_MARGIN": 1.15, "KILL_MARGIN": 1.12,
            "KILL_FARM_SHARE": 0.58, "BAIT_SHARE": 0.22, "RETAIN_CORE": 0.98, "RETAIN_SPARE": 0.70,
            "BUFFER_RUSHES": 3, "WEALTH_STEP": 1.28,
        })),
    ]

    best: dict[str, Any] | None = None
    for t in range(args.trials):
        if t < len(warm):
            src, u = warm[t]
        else:
            # Anneal exploration kappa gently in later trials for sharper local exploitation
            frac = (t - len(warm)) / max(1, args.trials - len(warm) - 1)
            kappa = 2.0 - 0.9 * frac
            u = propose_next(np.vstack(X_list), np.array(y_list, dtype=float), rng, kappa=kappa)
            src = f"gp_ucb(k={kappa:.2f})"
        params = decode(u)
        print(f"\n--- Trial {t + 1}/{args.trials} ({src}) [{args.mode}] ---", flush=True)
        print("params:", json.dumps(params), flush=True)
        summary, diag = eval_params(params, args.mode, args.workers)
        # Hard penalty for any main loss, timeout cuts, or extreme think latency
        obj = (
            float(summary["survival_win_score"])
            - (10.0 if summary["main_losses"] > 0 else 0.0)
            - 0.5 * max(0.0, float(summary["p95_slowest_think_s"]) - 3.5)
            - 2.0 * float(diag["cuts"])
        )
        X_list.append(u)
        y_list.append(obj)
        entry = {
            "trial": t + 1,
            "source": src,
            "params": params,
            "summary": summary,
            "diag": diag,
            "objective": round(obj, 3),
        }
        history.append(entry)
        print(
            f"result: score={summary['survival_win_score']} wins={summary['main_wins']} "
            f"losses={summary['main_losses']} push_vis={summary['push_deaths_vis']} {diag['push_deaths_by_tier']} "
            f"r15_tot={summary['r15_total_money_6s']} p95={summary['p95_slowest_think_s']}s "
            f"cuts={diag['cuts']} wall={summary['wall_s']}s obj={obj:.3f}",
            flush=True,
        )
        if best is None or entry["objective"] > best["objective"]:
            best = entry
        out_path.write_text(json.dumps({"best": best, "history": history}, indent=2), encoding="utf-8")

    assert best is not None
    confirmed: list[dict[str, Any]] = []
    final_best = best
    final_mode = args.mode
    if args.mode == "screen" and args.confirm_top > 0:
        ranked = sorted(history, key=lambda e: (-e["objective"], e["trial"]))
        seen: set[str] = set()
        to_confirm: list[dict[str, Any]] = []
        for e in ranked:
            sig = json.dumps(e["params"], sort_keys=True)
            if sig not in seen and e["source"] != "default":
                seen.add(sig)
                to_confirm.append(e)
            if len(to_confirm) >= args.confirm_top:
                break
        final_best = None
        final_mode = "triage"
        for idx, cand in enumerate(to_confirm, 1):
            print(f"\n=== FULL TRIAGE CONFIRMATION {idx}/{len(to_confirm)} (from trial {cand['trial']}) ===", flush=True)
            print("params:", json.dumps(cand["params"]), flush=True)
            summary, diag = eval_params(cand["params"], "triage", args.workers)
            obj = (
                float(summary["survival_win_score"])
                - (10.0 if summary["main_losses"] > 0 else 0.0)
                - 0.5 * max(0.0, float(summary["p95_slowest_think_s"]) - 3.5)
            )
            centry = {
                "from_trial": cand["trial"],
                "source": cand["source"],
                "params": cand["params"],
                "summary": summary,
                "diag": diag,
                "objective": round(obj, 3),
            }
            confirmed.append(centry)
            print(
                f"triage: score={summary['survival_win_score']} wins={summary['main_wins']} "
                f"losses={summary['main_losses']} draws={summary['main_draws']} "
                f"push_vis={summary['push_deaths_vis']} {diag['push_deaths_by_tier']} "
                f"r15_tot={summary['r15_total_money_6s']} p95={summary['p95_slowest_think_s']}s "
                f"cuts={diag['cuts']} wall={summary['wall_s']}s obj={obj:.3f}",
                flush=True,
            )
            if final_best is None or (
                (centry["summary"]["main_losses"] == 0, centry["summary"]["survival_win_score"], centry["objective"])
                > (final_best["summary"]["main_losses"] == 0, final_best["summary"]["survival_win_score"], final_best["objective"])
            ):
                final_best = centry
            out_path.write_text(
                json.dumps({"best": final_best, "confirmed": confirmed, "screen_best": best, "history": history}, indent=2),
                encoding="utf-8",
            )
        assert final_best is not None

    out_path.write_text(
        json.dumps({"best": final_best, "confirmed": confirmed, "screen_best": best, "history": history}, indent=2),
        encoding="utf-8",
    )
    print(f"\n=== FINAL BEST PARAMS ===", flush=True)
    print(json.dumps(final_best["params"], indent=2), flush=True)
    print(f"Saved tuning log -> {out_path}", flush=True)

    if args.task_id:
        record = {
            **final_best["summary"],
            "layer": int(args.layer),
            "approach": str(args.approach),
            "mode": str(final_mode),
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
