"""Round 10: run again, in this one process, a fork a pool worker died running (``bloonsim.fork.pool._save_crash``:
``game_data/fork_crashes/crash_*.pkl``). ``faulthandler`` prints the Python stack at a native crash; ``--describe``
prints the jobs (plan, policy, his side) without running them; ``--trace N`` prints every N-th tick of the fork's
loop (the last line before the crash narrows the tick).

    python tools/fork_crash.py game_data/fork_crashes/crash_....pkl [--describe] [--job 0]
"""

from __future__ import annotations

import argparse
import faulthandler
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _describe(job) -> str:
    pol = getattr(job, "policy", None)
    hp = getattr(pol, "his_policy", None) if pol is not None else None
    parts = [f"key {getattr(job, 'key', None)}", f"set_key {getattr(job, 'set_key', None)}",
             f"end_tick {getattr(job, 'end_tick', None)}", f"plan {getattr(job, 'plan', None)!r}"[:300],
             f"policy {type(pol).__name__ if pol is not None else None}",
             f"stop_round {getattr(pol, 'stop_round', None)}"]
    if hp is not None:
        parts.append(f"his side: typed {type(hp.typed).__name__ if hp.typed else None} mirror "
                     f"{type(hp.mirror).__name__ if hp.mirror else None} eco {hp.cont is not None} "
                     f"mirror_eco_filter {getattr(hp, 'mirror_eco_filter', None)}")
    return "; ".join(parts)


def main(argv: list[str] | None = None) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.fork import pool as P

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("file")
    ap.add_argument("--describe", action="store_true")
    ap.add_argument("--job", type=int, default=None, help="only this job of a batch (index)")
    ap.add_argument("--recipe", action="store_true", help="build the base from the recipe, as the worker did")
    ap.add_argument("--compare", action="store_true", help="the native state hash of the full base and the recipe's")
    ap.add_argument("--mode", default=None, help="the game data's mode (default: the file's)")
    ap.add_argument("--ruleset", default=None, help="the game data's ruleset (default: the file's)")
    a = ap.parse_args(argv)
    faulthandler.enable(all_threads=True)
    d = pickle.loads(Path(a.file).read_bytes())
    print(f"crash: {d.get('why')}; lane {d.get('lane')}; tick0 {d.get('tick0')}; forker {d.get('forker_type')}",
          flush=True)
    kw = {k: v for k, v in (("mode", a.mode or d.get("mode")), ("ruleset", a.ruleset or d.get("ruleset"))) if v}
    gd = load_game_data(**kw)
    print(f"game data {kw}", flush=True)
    if a.compare and d.get("recipe") is not None:
        from collections import OrderedDict

        full = P.forker_from_spec(d["base"], gd)
        beliefs = OrderedDict([(int(d["belief_key"]), P.loads(d["belief"], gd))])
        rec = P.forker_from_recipe(d["recipe"], beliefs, gd)
        hf, hr = int(full.base.state_hash()), int(rec.base.state_hash())
        print(f"base hash: full spec {hf:#x}, recipe {hr:#x}: {'same' if hf == hr else 'DIFFERENT'}", flush=True)
        return 0
    if a.recipe and d.get("recipe") is not None:
        from collections import OrderedDict

        beliefs = OrderedDict([(int(d["belief_key"]), P.loads(d["belief"], gd))])
        f = P.forker_from_recipe(d["recipe"], beliefs, gd)
        print("base: built from the recipe (as the worker did)", flush=True)
    else:
        f = P.forker_from_spec(d["base"], gd)
        print(f"base: the full forker spec{' (no recipe in the file)' if a.recipe else ''}", flush=True)
    jobs = P.loads(d["jobs"], gd)
    for i, j in enumerate(jobs):
        if a.job is not None and i != a.job:
            continue
        print(f"job {i}: {_describe(j)}", flush=True)
        if a.describe:
            continue
        rec = P.run_job(f, j)
        print(f"job {i}: ran: verdict {getattr(rec, 'verdict', None)} end t{getattr(rec, 'end_tick', None)} "
              f"ticks {getattr(rec, 'ticks', None)} note {str(getattr(rec, 'note', '') or '')[:600]} error "
              f"{str(getattr(rec, 'error', '') or '')[:600]}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
