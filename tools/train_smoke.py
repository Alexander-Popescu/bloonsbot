"""Training smoke run of the C5 process pool: N scripted meta-vs-meta matches on W workers (C++ engine, strict).

Usage (from the worktree root, through tools/venv_run.py):
  tools/train_smoke.py [--matches 32] [--workers 1,4,8,16] [--maps park,mine,hydro_dam,interchange] [--rounds 10]
                       [--seed 1] [--decision-period 6] [--tower-powers] [--check-digests [N]] [--replay]
                       [--start-method spawn|fork] [--json out.json] [--obs native|python|both]

Prints, per worker count: wall time, matches/s, aggregate ticks/s (sum of match ticks / wall), mean ticks and
seconds per match. Every run must agree on every outcome (state_hash, end tick, lives); a difference exits 1.

--check-digests [N]  re-run N matches (default 2, spread over the job list) on the Python engine inside the workers
                     and compare the final state_digest (a mismatch fails the run: PoolError "digest").
--replay             also replay the recorded action streams without players (pure engine throughput: no
                     observations, no exports until the end).
--tower-powers       keep the strategies' Tower Boost / Red Hot Spikes policies (native since package 8,
                     fs_powers.cpp).
--obs native|python|both
                     [D] how the players' observations are built: natively (Rollout.observe / Sim.observation, no
                     export per decision; the default), with the Python builder on the exported state (the C5 path),
                     or both, one after the other per worker count (same outcomes required).
Failures (unsupported loadout, a Python tick, a worker crash, a digest mismatch) print the PoolError and exit 2.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import time


def _args() -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ap.add_argument("--matches", type=int, default=32)
    ap.add_argument("--workers", default="1,4,8,16")
    ap.add_argument("--maps", default="park,mine,hydro_dam,interchange")
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--decision-period", type=int, default=6)
    ap.add_argument("--tower-powers", action="store_true")
    ap.add_argument("--check-digests", type=int, nargs="?", const=2, default=0)
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--start-method", default="spawn")
    ap.add_argument("--json", default=None)
    ap.add_argument("--obs", choices=("native", "python", "both"), default="native")
    return ap.parse_args()


def main() -> int:
    A = _args()
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match.pool import PoolError, meta_jobs, replay_job, run_matches, summary

    gd = load_game_data()
    maps = tuple(m.strip() for m in A.maps.split(",") if m.strip())
    jobs = meta_jobs(A.matches, maps=maps, max_round=A.rounds, seed=A.seed, decision_period_ticks=A.decision_period,
                     tower_powers=A.tower_powers, record_actions=A.replay)
    frac = min(1.0, A.check_digests / A.matches) if A.check_digests else 0.0
    counts = [int(w) for w in A.workers.split(",") if w.strip()]
    print(f"train_smoke: {A.matches} meta-vs-meta matches, maps {','.join(maps)}, rounds <= {A.rounds}, seeds "
          f"{A.seed}..{A.seed + A.matches - 1}, decisions every {A.decision_period} ticks, cpus {os.cpu_count()}, "
          f"start method {A.start_method}" + (f", Python check of {A.check_digests} matches" if frac else ""))
    rows: list[dict] = []
    ref = None
    recorded = None

    def table(label: str, w: int, out: list, wall: float) -> None:
        s = summary(out, wall)
        s.update(label=label, workers=w)
        rows.append(s)
        print(f"  {label:8s} workers={w:3d}  wall={wall:7.2f}s  {s['matches_per_s']:7.2f} matches/s  "
              f"{s['ticks_per_s']:10.0f} ticks/s  mean {s['mean_ticks']:7.0f} ticks / {s['mean_match_s']:5.2f}s per "
              f"match" + (f"  checked {s['checked']}" if s["checked"] else ""), flush=True)

    def key(o) -> tuple:  # noqa: ANN001
        return (o.end_tick, o.end_round, o.lives, o.winner, o.state_hash)

    modes = ("native", "python") if A.obs == "both" else (A.obs,)
    variants = {m: [dataclasses.replace(j, native_obs=(m == "native")) for j in jobs] for m in modes}
    try:
        for w in counts:
            for m in modes:
                t0 = time.perf_counter()
                out = run_matches(variants[m], workers=w, gd=gd, start_method=A.start_method,
                                  check_fraction=frac if ref is None else 0.0)
                table("players" if len(modes) == 1 else f"obs={m}", w, out, time.perf_counter() - t0)
                if ref is None:
                    ref, recorded = [key(o) for o in out], out
                elif [key(o) for o in out] != ref:
                    print("  MISMATCH: outcomes differ between worker counts / observation builders", file=sys.stderr)
                    return 1
        if A.replay and recorded is not None:
            rjobs = [replay_job(j, o) for j, o in zip(jobs, recorded)]
            for w in counts:
                t0 = time.perf_counter()
                out = run_matches(rjobs, workers=w, gd=gd, start_method=A.start_method)
                table("replay", w, out, time.perf_counter() - t0)
                if [key(o) for o in out] != ref:
                    print("  MISMATCH: a replay differs from the scripted run", file=sys.stderr)
                    return 1
    except PoolError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 2
    if A.json:
        with open(A.json, "w", encoding="utf-8") as fh:
            json.dump({"args": vars(A), "rows": rows}, fh, indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
