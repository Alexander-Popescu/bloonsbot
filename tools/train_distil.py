"""The distilled champion (branch ``train-distil``; G4 plan §3.9, §5.4; stages 4-5 plan §3.6, §5.0 S3-5;
docs/training/DISTIL.md).

    # 1. data (the coordinator's run; per-game resumable: re-run with --resume after an interruption)
    python3 -I tools/venv_run.py . tools/train_distil.py data --champion <behaviour> --preset default --mode shadow \
        --maps park,the_rift --games 300 --opponents "self:0.5,exploiters:@stage1:0.25,meta:0.25" \
        --workers 8 --seed 1 --out docs/training/runs/distil [--resume]
    # 2. fit (minutes): the behaviour <out-dir>/<name>.json + .npz and the heads <out-dir>/<name>.distil.npz
    python3 -I tools/venv_run.py . tools/train_distil.py fit --data docs/training/runs/distil --champion <behaviour> \
        --name d_<champion> --out-dir docs/training/runs/distil/behaviours --holdout-frac 0.2 --seed 1 --threads 1
    # 3. agree: per decision kind on the held-out games + the distilled player's games / s
    python3 -I tools/venv_run.py . tools/train_distil.py agree --data docs/training/runs/distil \
        --behaviour docs/training/runs/distil/behaviours/d_<champion>.json --bench-games 8 --bench-rounds 20 \
        --workers 8 --out docs/training/results/distil_<champion>

``data``: ``train.distil.run_data`` (the champion greedy with its preset, ``arbiter.margin_mode`` = ``--mode``,
shards in ``<out>/shards/``, fork-free decision logs in ``<out>/logs/``; ``--resume`` skips the games whose shards
and logs exist and refuses a different config). ``fit``: ``load_distil`` -> the by-game split (``--holdout-frac``,
``--split-seed``) -> ``fit`` on the train half -> ``export`` (``--init-from-champion`` warm-starts the trunk from
the champion's own ``hold_value`` bundle when it has one); ``<out-dir>/<name>.fit.json`` keeps the statistics, the
split and the wall time. ``agree``: the same split's held-out half (``--all``: every row), ``agree_on`` with the
behaviour's margin policy and the heads sidecar; then ``--bench-games`` harness games of
``search:selfplay@<behaviour>`` against ``--bench-opponent`` (default itself) on ``--workers``, games / s measured
here (wall clock only in tools/); ``--out`` writes ``<out>.json`` and ``<out>.md``.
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


def cmd_data(a: argparse.Namespace) -> int:
    from bloonsim.train.distil import DataCfg, run_data

    cfg = DataCfg(champion=a.champion, preset=a.preset, mode=a.mode, maps=_csv(a.maps), games=a.games, seed=a.seed,
                  opponents=a.opponents, visibility=a.visibility, max_round=a.rounds or None,
                  max_minutes=a.minutes, out_dir=a.out, commit=a.commit)
    t0 = time.perf_counter()
    try:
        row = run_data(cfg, workers=a.workers, resume=a.resume)
    except (FileExistsError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 2
    wall = time.perf_counter() - t0
    row["wall_s"] = round(wall, 1)
    row["games_per_s"] = round(row["games"] / wall, 4) if row["games"] and wall > 0 else None
    p = Path(a.out) / "wall.json"
    d = json.loads(p.read_text()) if p.exists() else {"data": []}
    d.setdefault("data", []).append({"played": row["played"], "wall_s": row["wall_s"], "workers": a.workers})
    p.write_text(json.dumps(d, indent=1, sort_keys=True) + "\n")
    print(json.dumps(row, indent=1, sort_keys=True))
    return 0


def _load(a: argparse.Namespace):
    from bloonsim.train.distil import load_distil

    ds = load_distil([Path(x) for x in _csv(a.data)], maps=_csv(a.maps) or None)
    return ds


def cmd_fit(a: argparse.Namespace) -> int:
    from bloonsim.train.distil import DistilCfg, export, fit

    ds = _load(a)
    tr, ho = ds.split(holdout_frac=a.holdout_frac, seed=a.split_seed)
    init = None
    if a.init_from_champion:
        from bloonsim.decision.behaviour import resolve_path
        from bloonsim.train.model import load_arrays

        npz = resolve_path(a.champion).with_suffix(".npz")
        init = load_arrays(npz) if npz.exists() else None
        if not init:
            print(f"--init-from-champion: {a.champion} has no hold_value bundle; a fresh trunk", file=sys.stderr)
            init = None
    cfg = DistilCfg(epochs=a.epochs, minibatch=a.minibatch, lr=a.lr, c_heads=a.c_heads, pos_weight=a.pos_weight,
                    seed=a.seed, threads=a.threads)
    t0 = time.perf_counter()
    net, st = fit(tr, cfg, init=init)
    wall = time.perf_counter() - t0
    st.trained["split"] = {"holdout_frac": a.holdout_frac, "seed": a.split_seed, "train_games": tr.games,
                           "holdout_games": ho.games, "holdout_data": ho.digest()}
    path, heads = export(net, st, name=a.name, champion=a.champion, out_dir=a.out_dir, overwrite=a.overwrite)
    rep = {"behaviour": str(path), "heads": str(heads), "rows": len(tr), "games": tr.games,
           "holdout_rows": len(ho), "holdout_games": ho.games, "steps": st.steps, "before": st.before,
           "after": st.after, "labels": ds.labels, "skipped": ds.skipped, "fit_wall_s": round(wall, 2),
           "epochs": st.epochs, "trained": st.trained}
    (Path(a.out_dir) / f"{a.name}.fit.json").write_text(json.dumps(rep, indent=1, sort_keys=True, default=str) + "\n")
    print(json.dumps({k: rep[k] for k in ("behaviour", "heads", "rows", "games", "holdout_games", "steps", "before",
                                          "after", "fit_wall_s")}, indent=1))
    return 0


def _md(rep: dict) -> str:
    m = rep["margin"]
    lines = [f"# Distilled champion agreement: `{rep['policy']['behaviour']}`", "",
             f"Behaviour hash `{rep['policy']['hash'][:16]}`, policy `{rep['policy']['policy']}` "
             f"`{rep['policy']['model_hash']}`; data `{rep['data']}` ({rep['rows']} boundaries, {rep['games']} "
             f"learner sides, held-out games); command `{rep.get('command', '')}`.", "",
             "| decision | n | agreement | target |", "|---|---|---|---|",
             f"| margin choice | {m['n']} | {m['rate']} | {m['target']} ({'met' if m['meets_target'] else 'not met'}) |",
             f"| (priority policy on the same rows) | {m['n']} | {(m.get('priority') or {}).get('rate')} | |"]
    for h in ("fix_now", "kill_now"):
        if h in rep:
            b = rep[h]
            lines.append(f"| {h} (accuracy; recall {b['recall']}, precision {b['precision']}, balanced "
                         f"{b['balanced_accuracy']}, all-negative {b['base_rate_accuracy']}; {b['positives']} "
                         f"positives) | {b['n']} | {b['accuracy']} | {m['target']} |")
    lines += ["", "By the champion's chosen option kind:", "", "| kind | n | agreement |", "|---|---|---|"]
    lines += [f"| {k} | {v['n']} | {v['rate']} |" for k, v in m["by_kind"].items()]
    lines += ["", "By boundary reason:", "", "| reason | n | agreement |", "|---|---|---|"]
    lines += [f"| {k} | {v['n']} | {v['rate']} |" for k, v in m["by_reason"].items()]
    b = rep.get("bench")
    if b:
        lines += ["", f"Distilled player `{b['spec']}` vs `{b['opponent']}`: {b['games']} games to round "
                      f"{b['rounds']} on {b['maps']} in {b['wall_s']} s on {b['workers']} workers = "
                      f"**{b['games_per_s']} games/s** (mean end round {b['mean_end_round']})."]
    return "\n".join(lines) + "\n"


def cmd_agree(a: argparse.Namespace) -> int:
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.train.distil import SIDECAR_SUFFIX, agree_on, bench_jobs, distilled_spec, load_heads

    ds = _load(a)
    if not a.all:
        _, ds = ds.split(holdout_frac=a.holdout_frac, seed=a.split_seed)
    b = load_behaviour(a.behaviour)
    hp = Path(a.heads) if a.heads else Path(a.behaviour).with_name(Path(a.behaviour).stem + SIDECAR_SUFFIX)
    heads = load_heads(hp) if hp.exists() else None
    rep = agree_on(ds, b, heads)
    rep["command"] = " ".join(["tools/train_distil.py", *a.argv])
    if a.bench_games > 0:
        from bloonsim.data.gamedata import load_game_data
        from bloonsim.match.pool import run_matches

        gd = load_game_data()
        spec = distilled_spec(a.behaviour)
        opp = a.bench_opponent or spec
        jobs = bench_jobs(spec, gd, opponent=opp, maps=_csv(a.bench_maps), games=a.bench_games, seed=a.bench_seed,
                          rounds=a.bench_rounds or None)
        t0 = time.perf_counter()
        outs = run_matches(jobs, workers=a.workers, gd=gd)
        wall = time.perf_counter() - t0
        rep["bench"] = {"spec": spec, "opponent": opp, "games": len(outs), "rounds": a.bench_rounds,
                        "maps": list(_csv(a.bench_maps)), "workers": a.workers, "wall_s": round(wall, 1),
                        "games_per_s": round(len(outs) / wall, 4) if wall > 0 else None,
                        "mean_end_round": round(sum(o.end_round for o in outs) / max(1, len(outs)), 2)}
    if a.out:
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.with_suffix(".json").write_text(json.dumps(rep, indent=1, sort_keys=True) + "\n")
        out.with_suffix(".md").write_text(_md(rep))
    print(_md(rep))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("data", help="champion games in shadow mode (shards + decision logs)")
    d.add_argument("--champion", required=True)
    d.add_argument("--preset", default="default")
    d.add_argument("--mode", default="shadow", choices=("shadow", "act"))
    d.add_argument("--maps", default="park,the_rift")
    d.add_argument("--games", type=int, default=300)
    d.add_argument("--opponents", default="self:0.5,exploiters:@stage1:0.25,meta:0.25")
    d.add_argument("--seed", type=int, default=1)
    d.add_argument("--rounds", type=int, default=40)
    d.add_argument("--minutes", type=float, default=40.0)
    d.add_argument("--visibility", default="memory")
    d.add_argument("--workers", type=int, default=8)
    d.add_argument("--out", default="docs/training/runs/distil")
    d.add_argument("--commit", default="")
    d.add_argument("--resume", action="store_true")
    d.set_defaults(fn=cmd_data)

    for name, fn in (("fit", cmd_fit), ("agree", cmd_agree)):
        p = sub.add_parser(name)
        p.add_argument("--data", required=True, help="run directories (comma-separated)")
        p.add_argument("--maps", default="", help="keep the shards of these maps only")
        p.add_argument("--holdout-frac", type=float, default=0.2)
        p.add_argument("--split-seed", type=int, default=1)
        p.set_defaults(fn=fn)
        if name == "fit":
            p.add_argument("--champion", required=True)
            p.add_argument("--name", required=True)
            p.add_argument("--out-dir", default="docs/training/runs/distil/behaviours")
            p.add_argument("--epochs", type=int, default=8)
            p.add_argument("--minibatch", type=int, default=1024)
            p.add_argument("--lr", type=float, default=1e-3)
            p.add_argument("--c-heads", type=float, default=1.0)
            p.add_argument("--pos-weight", type=float, default=1.0)
            p.add_argument("--seed", type=int, default=1)
            p.add_argument("--threads", type=int, default=1)
            p.add_argument("--init-from-champion", action="store_true")
            p.add_argument("--overwrite", action="store_true")
        else:
            p.add_argument("--behaviour", required=True)
            p.add_argument("--heads", default="")
            p.add_argument("--all", action="store_true", help="every row, not the held-out half")
            p.add_argument("--bench-games", type=int, default=2)
            p.add_argument("--bench-rounds", type=int, default=10)
            p.add_argument("--bench-maps", default="park")
            p.add_argument("--bench-opponent", default="")
            p.add_argument("--bench-seed", type=int, default=1)
            p.add_argument("--workers", type=int, default=0)
            p.add_argument("--out", default="")
    a = ap.parse_args(argv)
    a.argv = list(argv) if argv is not None else sys.argv[1:]
    return int(a.fn(a))


if __name__ == "__main__":
    raise SystemExit(main())
