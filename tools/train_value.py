"""The stage-3 strategic value / margin policy trainer (branch ``train-value``; G4 plan §3.8, §5.3;
docs/training/VALUE.md).

    python3 -I tools/venv_run.py . tools/train_value.py loop --run docs/training/runs/s3a --generations 8 \
        --games 3000 --maps park,the_rift --holdout-maps offside,shipwreck,hydro_dam \
        --opponents "self:0.5,past:0.2,exploiters:@stage1:0.15,meta:0.15" --workers 16 --seed 1 [--resume]
    python3 -I tools/venv_run.py . tools/train_value.py train --run DIR --generation G      # re-fit one generation
    python3 -I tools/venv_run.py . tools/train_value.py quick --run DIR --generation G      # quick + holdout Brier
    python3 -I tools/venv_run.py . tools/train_value.py export --run DIR --generation G [--name s3_s3a_g3]
    python3 -I tools/venv_run.py . tools/train_value.py rank-check --behaviour s3_s3a_g3 \
        --positions docs/training/data/stage3/econ_holdout --planted --workers 16 --out docs/training/results/stage3_rank.md

``loop`` / ``train`` / ``quick`` take the loop's options (they must match the run's: the config is in
``DIR/loop.json``; ``--resume`` continues a run with an existing ``loop.json``, without it an existing run is
refused). Wall times (``DIR/wall.json``) are measured here, never in bloonsim/. ``export`` copies a generation's
behaviour (json + npz) into ``decision/behaviours/`` under ``--name`` (default its own name) for the evaluation
(``--ablate "behaviour=<name>"``). ``rank-check``: ``--planted`` = the planted economy set (``econ.
build_econ_positions``); ``--positions P`` = held-out boundary positions (a ``positions.write_positions`` file with
its streams; ``--maps`` keeps the positions of those maps, ``--max-positions`` the first N), every valid option
branched (``--horizon`` s, ``--seeds``) on ``--workers`` processes; prints and
writes (``--out`` .md + .json) the Kendall tau of the behaviour's policy and of the priority ranking with bootstrap
95 % intervals, and the planted accuracy.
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


def _csv(s: str) -> tuple[str, ...]:
    return tuple(x.strip() for x in str(s).split(",") if x.strip())


def _cfg(a: argparse.Namespace):
    from bloonsim.train.loop import LoopCfg
    from bloonsim.train.ppo import PPOCfg

    ppo = PPOCfg(epochs=a.epochs, minibatch=a.minibatch, lr=a.lr, threads=a.threads)
    return LoopCfg(run_dir=a.run, generations=a.generations, games=a.games, maps=_csv(a.maps),
                   holdout_maps=_csv(a.holdout_maps), opponents=a.opponents, workers=a.workers, seed=a.seed,
                   max_round=a.rounds, batch=a.batch, quick_games=a.quick_games, holdout_games=a.holdout_games,
                   temperature=a.temperature, epsilon=a.epsilon, preset=a.preset, base=a.base, name=a.name or "",
                   ppo=ppo, commit=a.commit)


def _wall(run: str, key: str, seconds: float) -> None:
    p = Path(run) / "wall.json"
    d = json.loads(p.read_text()) if p.exists() else {}
    d[key] = round(seconds, 2)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=1, sort_keys=True) + "\n")


def cmd_loop(a: argparse.Namespace) -> int:
    from bloonsim.train.loop import loop

    cfg = _cfg(a)
    lj = Path(cfg.run_dir) / "loop.json"
    if lj.exists() and not a.resume:
        print(f"{lj} exists: pass --resume to continue that run", file=sys.stderr)
        return 2
    if lj.exists():
        old = json.loads(lj.read_text()).get("config", {})
        mine = cfg.as_dict()
        diff = sorted(k for k in mine if k not in ("generations", "workers") and old.get(k) != mine[k])
        if diff:
            print(f"--resume with a different config ({', '.join(diff)}): refused", file=sys.stderr)
            return 2
    t0 = time.perf_counter()
    rows = loop(cfg, log=lambda s: print(s, flush=True))
    _wall(cfg.run_dir, "loop", time.perf_counter() - t0)
    print(json.dumps([{k: r[k] for k in ("generation", "behaviour", "quick", "holdout")} for r in rows], indent=1))
    return 0


def cmd_train(a: argparse.Namespace) -> int:
    from bloonsim.train.loop import train_generation

    t0 = time.perf_counter()
    row = train_generation(_cfg(a), a.generation)
    _wall(a.run, f"train_g{a.generation}", time.perf_counter() - t0)
    print(json.dumps({k: row[k] for k in ("rows", "games", "before", "after", "behaviour")}, indent=1))
    return 0


def cmd_quick(a: argparse.Namespace) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.train.loop import quick_generation

    t0 = time.perf_counter()
    q = quick_generation(_cfg(a), a.generation, gd=load_game_data(), log=lambda s: print(s, flush=True))
    _wall(a.run, f"quick_g{a.generation}", time.perf_counter() - t0)
    print(json.dumps(q, indent=1))
    return 0


def cmd_export(a: argparse.Namespace) -> int:
    """A generation's behaviour into ``decision/behaviours/`` (or ``--out-dir``) as ``--out-name`` (default its
    own name); the same data and weights, so the same hash when the name is kept."""
    from bloonsim.decision.behaviour import BEHAVIOURS_DIR, load_behaviour
    from bloonsim.train.behaviours import write_behaviour
    from bloonsim.train.loop import behaviour_path
    from bloonsim.train.model import load_arrays

    src = behaviour_path(_cfg(a), a.generation)
    b = load_behaviour(src)
    data = json.loads(src.read_text())
    p = write_behaviour(a.name_out or b.name, base=str(src), overrides={},
                        arrays=load_arrays(src.with_suffix(".npz")),
                        doc=str(data.get("doc", "")) or f"exported from {src}", overwrite=a.overwrite,
                        out_dir=a.out_dir or BEHAVIOURS_DIR)
    nb = load_behaviour(p)
    print(f"{p}: hash {nb.hash} (model {nb.fns['hold_value'].model_hash}); from {src} (hash {b.hash})")
    return 0


def _policy(name: str):
    from bloonsim.decision.behaviour import load_behaviour

    return load_behaviour(name).hooks.margin_policy()


def cmd_rank_check(a: argparse.Namespace) -> int:
    from bloonsim.decision.options import PriorityPolicy
    from bloonsim.train import econ

    pol = _policy(a.behaviour)
    out: dict = {"behaviour": a.behaviour, "policy": {"name": pol.name, "model_hash": pol.model_hash}}
    t0 = time.perf_counter()
    if a.planted:
        pos = econ.build_econ_positions()
        out["planted"] = {"policy": econ.planted_check(pol, pos), "priority": econ.planted_check(PriorityPolicy(), pos),
                          "positions": [p.as_dict() for p in pos]}
    if a.positions:
        from bloonsim.decision.positions import read_positions

        positions, streams = read_positions(a.positions)
        if streams is None:
            print(f"{a.positions}: no streams next to the positions", file=sys.stderr)
            return 2
        keep = set(_csv(a.maps)) if a.maps else None
        idx = [i for i, p in enumerate(positions) if keep is None or p.map in keep][: a.max_positions or None]
        seeds = tuple(int(s) for s in _csv(a.seeds))
        rows = []
        if a.workers and a.workers > 0:
            import multiprocessing as mp
            from concurrent.futures import ProcessPoolExecutor

            with ProcessPoolExecutor(max_workers=a.workers, mp_context=mp.get_context("spawn")) as ex:
                futs = [ex.submit(econ.branch_job, str(a.positions), i, a.horizon, seeds, a.probe) for i in idx]
                rows = [f.result() for f in futs]
        else:
            rows = [econ.branch_job(str(a.positions), i, a.horizon, seeds, a.probe) for i in idx]
        rows = [r for r in rows if r is not None]
        out["branch"] = econ.rank_report(rows, {"policy": pol, "priority": "priority"}, seed=a.seed)
        out["branch"]["rows"] = [r.as_dict() for r in rows]
    out["wall_s"] = round(time.perf_counter() - t0, 1)
    md = _rank_md(out)
    print(md)
    if a.out:
        o = Path(a.out)
        o.parent.mkdir(parents=True, exist_ok=True)
        o.write_text(md + "\n")
        o.with_suffix(".json").write_text(json.dumps(out, indent=1, default=str) + "\n")
    return 0


def _rank_md(out: dict) -> str:
    lines = [f"# Rank check: {out['behaviour']}", "", f"Policy {out['policy']['name']} "
             f"(model {out['policy']['model_hash'] or '-'}); wall {out['wall_s']} s.", ""]
    if "planted" in out:
        pl = out["planted"]
        lines += ["## Planted economy set", "", f"accuracy: policy {pl['policy']['accuracy']}, priority "
                  f"{pl['priority']['accuracy']} ({pl['policy']['positions']} positions, {pl['policy']['kills']} with a "
                  f"kill within 2 payouts)", "", "| position | kill | save logit | best eco logit | pass |",
                  "|---|---|---|---|---|"]
        for r in pl["policy"]["rows"]:
            lines.append(f"| {r['name']} | {r['kill']} | {r['save_logit']} | {r['best_eco_logit']} | {r['pass']} |")
        lines.append("")
    if "branch" in out:
        br = out["branch"]
        lines += ["## Branch ranking (held-out positions)", "", f"{br['positions']} positions", "",
                  "| ranking | Kendall tau-b | bootstrap 95 % | n |", "|---|---|---|---|"]
        for name, r in br["policies"].items():
            ci = r["ci95"]
            lines.append(f"| {name} | {r['tau'] if r['tau'] is None else round(r['tau'], 4)} | "
                         f"{'-' if ci is None else f'[{ci[0]:.3f}, {ci[1]:.3f}]'} | {r['n']} |")
        lines.append("")
    return "\n".join(lines)


def _loop_args(s: argparse.ArgumentParser) -> None:
    s.add_argument("--run", required=True)
    s.add_argument("--generations", type=int, default=2)
    s.add_argument("--games", type=int, default=64)
    s.add_argument("--maps", default="park,the_rift")
    s.add_argument("--holdout-maps", default="offside,shipwreck,hydro_dam")
    s.add_argument("--opponents", default="self:0.5,past:0.2,exploiters:@stage1:0.15,meta:0.15")
    s.add_argument("--workers", type=int, default=0)
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--rounds", type=int, default=40)
    s.add_argument("--batch", type=int, default=64)
    s.add_argument("--quick-games", type=int, default=16)
    s.add_argument("--holdout-games", type=int, default=8)
    s.add_argument("--temperature", type=float, default=1.0)
    s.add_argument("--epsilon", type=float, default=0.05)
    s.add_argument("--preset", default="selfplay")
    s.add_argument("--base", default="s3_base")
    s.add_argument("--name", default=None, help="run name in the behaviour names (default: the run dir's name)")
    s.add_argument("--epochs", type=int, default=3)
    s.add_argument("--minibatch", type=int, default=4096)
    s.add_argument("--lr", type=float, default=3e-4)
    s.add_argument("--threads", type=int, default=1)
    s.add_argument("--commit", default="")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("loop")
    _loop_args(s)
    s.add_argument("--resume", action="store_true")
    for name in ("train", "quick", "export"):
        s = sub.add_parser(name)
        _loop_args(s)
        s.add_argument("--generation", type=int, required=True)
        if name == "export":
            s.add_argument("--out-name", dest="name_out", default=None)
            s.add_argument("--overwrite", action="store_true")
            s.add_argument("--out-dir", default=None)
    s = sub.add_parser("rank-check")
    s.add_argument("--behaviour", required=True)
    s.add_argument("--positions", default=None)
    s.add_argument("--planted", action="store_true")
    s.add_argument("--workers", type=int, default=0)
    s.add_argument("--horizon", type=float, default=120.0)
    s.add_argument("--seeds", default="1,2,3,4")
    s.add_argument("--probe", type=float, default=30.0)
    s.add_argument("--max-positions", type=int, default=0)
    s.add_argument("--maps", default="", help="only positions on these maps (e.g. the held-out maps)")
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    return {"loop": cmd_loop, "train": cmd_train, "quick": cmd_quick, "export": cmd_export,
            "rank-check": cmd_rank_check}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
