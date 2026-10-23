"""The stage-3 training loop (branch ``train-value``; G4 plan §3.8 "Loop", §5.3; ``docs/training/VALUE.md``; CLI
``tools/train_value.py``).

    rows = loop(LoopCfg(run_dir="docs/training/runs/s3a", generations=8, games=3000, workers=16, seed=1))

Per generation ``g`` (``DIR`` = ``run_dir``; the policy of ``g`` is trained on the games of policy ``g - 1``, ``g =
0`` plays ``base`` = ``s3_base``):

1. **self-play**: ``selfplay.build_jobs`` with the policy ``g - 1`` (sampling ``temperature`` / ``epsilon``), the
   opponent mix with ``past`` expanded (:func:`expand_opponents`: ``past:<w>`` = the base and every generation before
   ``g - 1``, weight split evenly), played in batches of ``batch`` games on ``match.pool.run_matches``; shards in
   ``DIR/g<g>/shards/``; each finished batch writes ``DIR/g<g>/batches/b<k>.json`` (a resumed run skips it);
2. **train**: the learner transitions of those shards whose policy hash is ``g - 1``'s (``data.load_dataset``),
   PPO (:mod:`.ppo`; ``g = 0`` a fresh net, later generations warm-started from ``g - 1``'s exported weights), the
   torch state in ``DIR/g<g>/model.pt``, the export as the behaviour ``s3_<run>_g<g>`` (``write_behaviour(base=
   base)``) in ``DIR/behaviours/`` (``tools/train_value.py export`` copies one into ``decision/behaviours/``);
3. **quick** (a training signal, not the stage evaluation): ``quick_games`` greedy games of ``g`` against ``g - 1``
   (``past:``) on the training maps: ``g``'s mean score; and the **held-out value Brier**: ``holdout_games`` greedy
   games of ``g`` against ``g - 1`` on ``holdout_maps`` (shards in ``DIR/g<g>/holdout/``, never trained on), the
   Brier of ``g``'s win head on their boundaries;
4. ``DIR/loop.json``: one row per generation (games, transitions, the losses before / after, the Brier, the quick
   score, the shard / data digests, the behaviour name / hash / model hash). A generation whose row exists is skipped
   on resume.

Seeds: every draw is ``SeedSequence([seed, g, stage])`` (stage 0 self-play, 1 PPO, 2 quick, 3 holdout); the loop is
deterministic for a config (two runs with the same ``name`` give the same digests and hashes: tested). No wall clock
here.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Sequence

from numpy.random import SeedSequence

from bloonsim.train.ppo import PPOCfg

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData

STAGE_PLAY, STAGE_PPO, STAGE_QUICK, STAGE_HOLDOUT = 0, 1, 2, 3
DEFAULT_OPPONENTS = "self:0.5,past:0.2,exploiters:@stage1:0.15,meta:0.15"


@dataclass(frozen=True)
class LoopCfg:
    run_dir: str
    generations: int = 2
    games: int = 64
    maps: tuple[str, ...] = ("park", "the_rift")
    holdout_maps: tuple[str, ...] = ("offside", "shipwreck", "hydro_dam")
    opponents: str = DEFAULT_OPPONENTS
    workers: int | None = 0
    seed: int = 1
    max_round: int | None = 40
    max_minutes: float = 40.0
    batch: int = 64
    quick_games: int = 16
    holdout_games: int = 8
    temperature: float = 1.0
    epsilon: float = 0.05
    preset: str = "selfplay"
    base: str = "s3_base"
    name: str = ""
    ppo: PPOCfg = field(default_factory=PPOCfg)
    commit: str = ""

    @property
    def run_name(self) -> str:
        raw = self.name or Path(self.run_dir).name or "run"
        return re.sub(r"[^A-Za-z0-9_-]", "_", raw)

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["maps"], d["holdout_maps"] = list(self.maps), list(self.holdout_maps)
        return d


def derive_seed(seed: int, g: int, stage: int) -> int:
    return int(SeedSequence([int(seed), int(g), int(stage)]).generate_state(1)[0] & 0x7FFFFFFF)


def behaviour_name(cfg: LoopCfg, g: int) -> str:
    return f"s3_{cfg.run_name}_g{int(g)}"


def behaviour_path(cfg: LoopCfg, g: int) -> Path:
    return Path(cfg.run_dir) / "behaviours" / f"{behaviour_name(cfg, g)}.json"


def policy_of(cfg: LoopCfg, g: int) -> str:
    """The behaviour (name or path) that plays generation ``g``'s self-play: the base for ``g = 0``, else ``g - 1``'s
    export."""
    return cfg.base if g <= 0 else str(behaviour_path(cfg, g - 1))


def expand_opponents(text: str, cfg: LoopCfg, g: int) -> str:
    """``past:<w>`` (no name) -> ``past:<p>:<w / n>`` over the base and every generation before ``g - 1`` (``g - 1``
    is the learner itself: ``self``); named ``past:<name>:<w>`` entries and everything else unchanged."""
    from bloonsim.train.selfplay import parse_opponents

    pool = [cfg.base] + [str(behaviour_path(cfg, k)) for k in range(0, max(0, g - 1))]
    raw = [p.strip() for p in str(text).split(",") if p.strip()]
    out: list[str] = []
    for part in raw:
        head, _, w = part.rpartition(":")
        if head == "past":
            share = float(w) / len(pool)
            out.extend(f"past:{p}:{share:.6g}" for p in pool)
        else:
            out.append(part)
    s = ",".join(out)
    parse_opponents(s)  # validates
    return s


# ------------------------------------------------------------------------------------------------------------------
# self-play in resumable batches
# ------------------------------------------------------------------------------------------------------------------

def _aggregate(outs: Sequence[Any], metas: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """``selfplay.run``'s statistics of one batch (as a JSON row)."""
    row: dict[str, Any] = {"games": len(outs), "learner_sides": 0, "boundaries": 0, "transitions": 0, "refusals": 0,
                           "forks_by_kind": {}, "outcomes_by_opponent": {}, "shards": [], "learner_scores": []}
    for o, m in zip(outs, metas):
        wdl = row["outcomes_by_opponent"].setdefault(str(m["opponent"]), [0, 0, 0])
        for side, rep in enumerate(o.reports):
            sp = (rep or {}).get("selfplay")
            if not sp:
                continue
            if "shard" in sp:
                row["learner_sides"] += 1
                row["shards"].append(Path(sp["shard"]).name)
                row["transitions"] += int(sp.get("transitions", 0))
                if side == m["side"]:
                    z = float(sp.get("outcome", 0.0))
                    wdl[0 if z > 0 else 1 if z == 0 else 2] += 1
                    row["learner_scores"].append((z + 1.0) / 2.0)
            row["boundaries"] += int(sp.get("boundaries", 0))
            row["refusals"] += int(sp.get("refusals", 0))
            for k, v in sp.get("forks_by_kind", {}).items():
                row["forks_by_kind"][k] = row["forks_by_kind"].get(k, 0) + int(v)
    return row


def _merge(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"games": 0, "learner_sides": 0, "boundaries": 0, "transitions": 0, "refusals": 0,
                           "forks_by_kind": {}, "outcomes_by_opponent": {}, "learner_scores": []}
    for r in rows:
        for k in ("games", "learner_sides", "boundaries", "transitions", "refusals"):
            out[k] += int(r[k])
        for k, v in r["forks_by_kind"].items():
            out["forks_by_kind"][k] = out["forks_by_kind"].get(k, 0) + int(v)
        for k, v in r["outcomes_by_opponent"].items():
            acc = out["outcomes_by_opponent"].setdefault(k, [0, 0, 0])
            for i in range(3):
                acc[i] += int(v[i])
        out["learner_scores"].extend(r["learner_scores"])
    n = max(1, out["games"])
    out["boundaries_per_game"] = round(out["boundaries"] / n, 2)
    out["forks_per_game_by_kind"] = {k: round(v / n, 2) for k, v in sorted(out.pop("forks_by_kind").items())}
    sc = out.pop("learner_scores")
    out["learner_score"] = round(sum(sc) / len(sc), 4) if sc else None
    out["outcomes_by_opponent"] = dict(sorted(out["outcomes_by_opponent"].items()))
    return out


def play_batches(spcfg: Any, out_dir: Path, *, batch: int, workers: int | None, gd: "GameData",
                 log: Callable[[str], None] = print) -> dict[str, Any]:
    """``spcfg``'s games in batches of ``batch`` (each batch's row in ``out_dir/batches/b<k>.json``; an existing row
    is reused). Returns the merged statistics."""
    from bloonsim.match.pool import run_matches
    from bloonsim.train.selfplay import build_jobs

    jobs, metas = build_jobs(spcfg, gd)
    bdir = out_dir / "batches"
    bdir.mkdir(parents=True, exist_ok=True)
    rows = []
    step = max(1, int(batch))
    for k, a in enumerate(range(0, len(jobs), step)):
        p = bdir / f"b{k:04d}.json"
        if p.exists():
            rows.append(json.loads(p.read_text(encoding="utf-8")))
            continue
        outs = run_matches(jobs[a:a + step], workers=workers, gd=gd)
        row = _aggregate(outs, metas[a:a + step])
        p.write_text(json.dumps(row, sort_keys=True, indent=1) + "\n", encoding="utf-8")
        rows.append(row)
        log(f"  {out_dir.name}: batch {k} ({len(outs)} games) done")
    return _merge(rows)


def selfplay_cfg(cfg: LoopCfg, g: int, stage: int, *, out_dir: Path, maps: Sequence[str], games: int, policy: str,
                 opponents: str, greedy: bool = False) -> Any:
    from bloonsim.train.selfplay import SelfPlayCfg

    return SelfPlayCfg(maps=tuple(maps), games=int(games), seed=derive_seed(cfg.seed, g, stage), policy=policy,
                       opponents=opponents, temperature=0.0 if greedy else cfg.temperature,
                       epsilon=0.0 if greedy else cfg.epsilon, max_round=cfg.max_round, max_minutes=cfg.max_minutes,
                       out_dir=str(out_dir), preset=cfg.preset, commit=cfg.commit)


# ------------------------------------------------------------------------------------------------------------------
# the steps (also callable alone: tools/train_value.py train / export / quick)
# ------------------------------------------------------------------------------------------------------------------

def policy_hash(policy: str) -> str:
    """The hash a learner of ``policy`` stamps in its shards (``selfplay.margin_behaviour``)."""
    from bloonsim.train.selfplay import margin_behaviour

    return str(margin_behaviour(policy).hash)


def train_generation(cfg: LoopCfg, g: int, *, shard_dirs: Sequence[Path] | None = None) -> dict[str, Any]:
    """Step 2 of generation ``g``: PPO on ``g``'s shards of policy ``g - 1``, ``model.pt``, the behaviour export."""
    import torch

    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.train.behaviours import write_behaviour
    from bloonsim.train.data import load_dataset, shard_digest
    from bloonsim.train.model import export_arrays, load_arrays, net_from_arrays
    from bloonsim.train.ppo import fit

    gdir = Path(cfg.run_dir) / f"g{g}"
    dirs = list(shard_dirs) if shard_dirs is not None else [gdir / "shards"]
    pol = policy_of(cfg, g)
    ds = load_dataset(dirs, policy_hash=policy_hash(pol), maps=cfg.maps)
    pcfg = replace(cfg.ppo, seed=derive_seed(cfg.seed, g, STAGE_PPO))
    net = None
    if g > 0:
        from bloonsim.train.torchio import set_determinism

        set_determinism(pcfg.seed, pcfg.threads)
        net = net_from_arrays(load_arrays(behaviour_path(cfg, g - 1).with_suffix(".npz")))
    net, st = fit(ds, pcfg, net=net)
    sd = shard_digest(dirs)
    trained = {"run": cfg.run_name, "generation": int(g), "policy": Path(pol).stem, "shards": sd,
               **st.trained}
    arrays = export_arrays(net, trained=trained)
    gdir.mkdir(parents=True, exist_ok=True)
    torch.save(net.state_dict(), str(gdir / "model.pt"))
    name = behaviour_name(cfg, g)
    path = write_behaviour(name, base=cfg.base, overrides={}, arrays=arrays, out_dir=behaviour_path(cfg, g).parent,
                           overwrite=True,
                           doc=f"stage-3 margin policy: run {cfg.run_name}, generation {g}, trained by "
                               f"bloonsim.train.loop on {ds.games} learner games ({len(ds)} boundaries) of {Path(pol).stem}")
    b = load_behaviour(path)
    row = {"rows": len(ds), "games": ds.games, "skipped": ds.skipped, "data": ds.digest(), "shards": sd,
           "steps": st.steps, "before": st.before, "after": st.after, "epochs": st.epochs,
           "behaviour": {"name": name, "hash": b.hash, "model_hash": b.fns["hold_value"].model_hash,
                         "path": str(Path("behaviours") / path.name)}}
    (gdir / "train.json").write_text(json.dumps(row, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    return row


def quick_generation(cfg: LoopCfg, g: int, *, gd: "GameData", log: Callable[[str], None] = print) -> dict[str, Any]:
    """Step 3: ``quick_games`` greedy games of ``g`` vs ``g - 1`` on the training maps, and the held-out Brier."""
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.train.data import load_dataset, shard_digest
    from bloonsim.train.ppo import brier

    gdir = Path(cfg.run_dir) / f"g{g}"
    me = str(behaviour_path(cfg, g))
    prev = policy_of(cfg, g)
    out: dict[str, Any] = {"quick": None, "holdout": None}
    if cfg.quick_games > 0:
        sp = selfplay_cfg(cfg, g, STAGE_QUICK, out_dir=gdir / "quick", maps=cfg.maps, games=cfg.quick_games,
                          policy=me, opponents=f"past:{prev}:1.0", greedy=True)
        st = play_batches(sp, gdir / "quick", batch=cfg.batch, workers=cfg.workers, gd=gd, log=log)
        out["quick"] = {"games": st["games"], "score": st["learner_score"], "outcomes": st["outcomes_by_opponent"],
                        "vs": Path(prev).stem}
    if cfg.holdout_games > 0 and cfg.holdout_maps:
        hdir = gdir / "holdout"
        sp = selfplay_cfg(cfg, g, STAGE_HOLDOUT, out_dir=hdir, maps=cfg.holdout_maps, games=cfg.holdout_games,
                          policy=me, opponents=f"past:{prev}:1.0", greedy=True)
        st = play_batches(sp, hdir, batch=cfg.batch, workers=cfg.workers, gd=gd, log=log)
        pol = load_behaviour(me).hooks.margin_policy()
        ds = load_dataset([hdir / "shards"], policy_hash=policy_hash(me), maps=cfg.holdout_maps)
        b = brier(pol, ds)
        out["holdout"] = {"games": st["games"], "rows": len(ds), "brier": None if b is None else round(b, 6),
                          "score": st["learner_score"], "shards": shard_digest([hdir / "shards"])}
    return out


# ------------------------------------------------------------------------------------------------------------------
# the loop
# ------------------------------------------------------------------------------------------------------------------

def read_rows(run_dir: str | Path) -> list[dict[str, Any]]:
    p = Path(run_dir) / "loop.json"
    if not p.exists():
        return []
    return list(json.loads(p.read_text(encoding="utf-8")).get("generations", []))


def _write_rows(cfg: LoopCfg, rows: Sequence[dict[str, Any]]) -> None:
    p = Path(cfg.run_dir) / "loop.json"
    p.write_text(json.dumps({"config": cfg.as_dict(), "generations": list(rows)}, sort_keys=True, indent=1) + "\n",
                 encoding="utf-8")


def loop(cfg: LoopCfg, *, gd: "GameData | None" = None, log: Callable[[str], None] = print) -> list[dict[str, Any]]:
    """Run (or resume) the loop (module docstring); returns the ``loop.json`` rows."""
    if gd is None:
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
    run = Path(cfg.run_dir)
    run.mkdir(parents=True, exist_ok=True)
    rows = [r for r in read_rows(run) if int(r.get("generation", -1)) < int(cfg.generations)]
    done = {int(r["generation"]) for r in rows}
    for g in range(int(cfg.generations)):
        if g in done:
            continue
        gdir = run / f"g{g}"
        pol = policy_of(cfg, g)
        opps = expand_opponents(cfg.opponents, cfg, g)
        log(f"[{cfg.run_name} g{g}] self-play: {cfg.games} games of {Path(pol).stem}")
        sp = selfplay_cfg(cfg, g, STAGE_PLAY, out_dir=gdir, maps=cfg.maps, games=cfg.games, policy=pol,
                          opponents=opps)
        play = play_batches(sp, gdir, batch=cfg.batch, workers=cfg.workers, gd=gd, log=log)
        log(f"[{cfg.run_name} g{g}] train on {play['transitions']} transitions")
        tr = train_generation(cfg, g)
        q = quick_generation(cfg, g, gd=gd, log=log)
        row = {"generation": g, "policy": {"name": Path(pol).stem, "hash": policy_hash(pol)}, "opponents": opps,
               "selfplay": play, "train": {k: tr[k] for k in ("rows", "games", "skipped", "data", "shards", "steps",
                                                             "before", "after")},
               "behaviour": tr["behaviour"], **q}
        rows.append(row)
        _write_rows(cfg, rows)
        log(f"[{cfg.run_name} g{g}] loss {tr['before'].get('total')} -> {tr['after'].get('total')}, "
            f"quick {None if q['quick'] is None else q['quick']['score']}, "
            f"holdout Brier {None if q['holdout'] is None else q['holdout']['brier']}")
    return rows


def digests(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The hashes of a ``loop.json`` (what two runs of one config and run name must share, in any directory): per
    generation the policy hash, the self-play shard and data digests, the behaviour hash and model hash, the quick
    score, the holdout rows and Brier. The holdout shards' digest is left out: their meta names the ``past:``
    opponent by its path, which contains the run directory."""
    out = []
    for r in rows:
        h = r.get("holdout")
        out.append({"generation": r["generation"], "policy": r["policy"]["hash"], "shards": r["train"]["shards"],
                    "data": r["train"]["data"], "behaviour": r["behaviour"]["hash"],
                    "model": r["behaviour"]["model_hash"],
                    "quick": None if r.get("quick") is None else r["quick"]["score"],
                    "holdout": None if h is None else [h["rows"], h["brier"], h["score"]]})
    return out


__all__ = ["DEFAULT_OPPONENTS", "LoopCfg", "behaviour_name", "behaviour_path", "derive_seed", "digests",
           "expand_opponents", "loop", "play_batches", "policy_hash", "policy_of", "quick_generation", "read_rows",
           "selfplay_cfg", "train_generation"]
