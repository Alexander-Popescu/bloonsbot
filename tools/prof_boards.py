"""Per-board speed and FS_PROFILE table of the full-tick engine on the round-30 meta boards.  [perf]

docs/simulator/C8_C9_PLAN_2026-10-19.md section 1.1 / 2.2. For each board: the cached meta-vs-meta snapshot
(tools.bench.snapshots.ensure; the same cache as tools/bench_sim.py training), a warm-up window (static tables, speed
tables, scratch buffers), then ``--reps`` windows of ``Rollout(snapshot).step(--ticks)`` without players, each from a
fresh import. Prints the best window's ticks/s, the window's digest (every window must agree) and
``Rollout.clone`` time; with a profile build (``tools/build_core.py --only full --profile``) also the best window's
``_cfull.prof_table()`` (reset before each window). ``--fields`` adds the ``dense`` (park r28) and zoo (r25) fields
of tools/bench/training.py.

Usage (from the worktree root, through tools/venv_run.py; plain build for the speed numbers, the profile build is
"never for training" and runs 15-22 % slower):
  tools/prof_boards.py [--maps park,mine,interchange] [--round 30] [--ticks 1800] [--reps 3] [--fields]
                       [--cache-dir scratch/bench_cache_<branch>] [--no-table] [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import os
import pickle
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--maps", default="park,mine,interchange")
    ap.add_argument("--round", type=int, default=30)
    ap.add_argument("--ticks", type=int, default=1800)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--warm", type=int, default=120, help="warm-up ticks before the timed windows")
    ap.add_argument("--clone-reps", type=int, default=200)
    ap.add_argument("--fields", action="store_true", help="also the dense (park r28) and zoo (r25) fields")
    ap.add_argument("--no-boards", action="store_true", help="only the fields (with --fields)")
    ap.add_argument("--cache-dir", default=None, help="snapshot cache (default: tools.bench.snapshots.DEFAULT_CACHE)")
    ap.add_argument("--no-table", action="store_true", help="do not print the FS_PROFILE tables")
    ap.add_argument("--json", default=None)
    return ap.parse_args()


def _window(gd, make_state, ticks: int, reps: int, warm: int, clone_reps: int) -> dict:  # noqa: ANN001
    from bloonsim import _cfull
    from bloonsim.fast import Rollout

    if warm > 0:
        Rollout(make_state(), gd, copy=False).step(warm)
    best = None
    digests = set()
    for _ in range(max(1, reps)):
        r = Rollout(make_state(), gd, copy=False)
        _cfull.prof_reset()
        c0 = time.thread_time()
        t0 = time.perf_counter()
        done = r.step(ticks)
        wall = time.perf_counter() - t0
        cpu = time.thread_time() - c0
        table = _cfull.prof_table()
        digests.add(r.digest())
        tps = done / max(wall, 1e-12)
        cpu_tps = done / max(cpu, 1e-12)
        if best is None or tps > best["tps"]:
            best = dict(best or {}, tps=tps, ticks=done, wall_s=wall, us_per_tick=1e6 * wall / max(done, 1),
                        python_ticks=r.python_ticks, table=table)
        # [C4b] under load (load average above 4) the thread CPU time is the steadier A/B (PERFORMANCE 10.13)
        if best.get("cpu_tps", 0.0) < cpu_tps:
            best["cpu_tps"] = cpu_tps
    r = Rollout(make_state(), gd, copy=False)
    t0 = time.perf_counter()
    for _ in range(max(1, clone_reps)):
        r.clone()
    best["clone_ms"] = (time.perf_counter() - t0) / max(1, clone_reps) * 1e3
    best["digests"] = sorted(digests)
    best["digest_equal"] = len(digests) == 1
    return best


def main() -> None:
    a = _args()
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.fast import available, build_info
    from tools.bench import snapshots as S
    from tools.bench import training as T

    if not available():
        sys.exit("bloonsim._cfull is not built (tools/build_core.py --only full)")
    gd = load_game_data()
    cache = Path(a.cache_dir) if a.cache_dir else S.DEFAULT_CACHE
    load = os.getloadavg()
    print(f"load average {load[0]:.2f} {load[1]:.2f} {load[2]:.2f} ({os.cpu_count()} cpus); build {build_info()}",
          flush=True)
    boards: list[tuple[str, object]] = []
    if not a.no_boards:
        for mp in [m.strip() for m in a.maps.split(",") if m.strip()]:
            snap = S.ensure(gd, mp, (a.round,), cache_dir=cache, log=lambda s: print(s, flush=True))[a.round]
            if not snap.reached:
                print(f"{mp} r{a.round}: not reached ({snap.meta})")
                continue
            boards.append((f"{mp} r{a.round}", lambda snap=snap: T.with_core(snap.state(), "cpp_full")))
    if a.fields:
        p = T.Params()
        dense = pickle.dumps(T.dense_state(gd, p.dense_round, cache), pickle.HIGHEST_PROTOCOL)
        boards.append((f"dense r{p.dense_round}", lambda: T.with_core(pickle.loads(dense), "cpp_full")))
        boards.append((f"zoo r{p.zoo_round}", lambda: T.zoo_state(gd, "cpp_full", p)))
    out = {"load": load, "build": str(build_info()), "rows": {}}
    for name, make in boards:
        res = _window(gd, make, a.ticks, a.reps, a.warm, a.clone_reps)
        out["rows"][name] = {k: v for k, v in res.items() if k != "table"}
        print(f"{name:16s} {res['tps']:9.0f} ticks/s, thread CPU {res['cpu_tps']:9.0f} ticks/s "
              f"({res['us_per_tick']:.2f} us/tick, {res['ticks']} ticks, "
              f"python_ticks {res['python_ticks']}), clone {res['clone_ms']:.4f} ms, digest "
              f"{res['digests'][0][:16]}{'' if res['digest_equal'] else ' WINDOWS DISAGREE'}", flush=True)
        if res["table"] and not a.no_table:
            out["rows"][name]["table"] = res["table"]
            print(res["table"], flush=True)
    load = os.getloadavg()
    print(f"load average after {load[0]:.2f} {load[1]:.2f} {load[2]:.2f}")
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
