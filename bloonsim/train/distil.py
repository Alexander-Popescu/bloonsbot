"""The distilled champion (branch ``train-distil``; G4 plan §3.9, contracts §4.2-4.5; stages 4-5 plan §3.6, §5.0;
``docs/training/DISTIL.md``): a fast copy of a champion for stage 4's RL oracle. The ``selfplay`` preset (thin
thinks) plus a behaviour-cloned ``hold_value`` bundle trained to reproduce the champion's **boundary choices** and
its **exact-rung outcomes** (fix bought, kill order started) with two extra binary heads on the ``MarginNet`` trunk.

    cfg = DataCfg(champion="s3_s3a_g3", preset="default", games=300, out_dir="docs/training/runs/distil")
    st = run_data(cfg, workers=8, resume=True)          # shards/g<i>_s<side>.npz + logs/g<i>_s<side>.decisions.jsonl.gz
    ds = load_distil([cfg.out_dir])                     # boundaries aligned with the decision logs (refuses misalignment)
    train, hold = ds.split(holdout_frac=0.2, seed=1)    # by game (both sides of a game go to the same half)
    net, stats = fit(train, DistilCfg(seed=1, threads=1))
    json_path, heads_path = export(net, stats, name="d_c3", champion="s3_s3a_g3", out_dir=".../behaviours")
    rep = agree_on(hold, load_behaviour(json_path), load_heads(heads_path))

**Data** (:func:`run_data`, CLI ``tools/train_distil.py data``): ``selfplay.build_jobs`` with the champion as the
policy, its preset (``preset``, default ``default``: the champion's own compute) and the greedy policy (temperature
0, epsilon 0); every learner side is rebuilt by :func:`player` (this module's pool factory) with
``arbiter.kind = margin`` and ``arbiter.margin_mode = mode`` (``shadow``: the arbiter scores, gates and logs the
options and emits the priority path, MACRO.md "Modes"; ``act``: the champion's own margin policy emits), a
``TrajectoryWriter`` attached (the shard) and a decision log without fork records (:class:`DecisionOnlySink`,
gzip) next to it. **Per-game resume**: the jobs are a pure function of the config (game ``i`` from
``SeedSequence([seed, i])``), a game counts as done when every learner shard of it and its decision log exist (the
recorder closes the log before it writes the shard, so a shard implies a complete log), and ``resume`` runs the
others only; ``<out>/data.json`` keeps the config (a resume with another config is refused) and one row per run.

**Labels** (:func:`exact_events`, :func:`align`): from the decision log's ``DecisionRecord`` rows. Boundaries = the
records with a ``margin`` group (every boundary, also those with one valid option); the shard's rows are the
boundaries with >= 2 valid options. A shard row at tick ``t`` is aligned with the margin record of the same tick;
the set of margin ticks with >= 2 valid options must equal the shard's ticks, the record's option mask must equal
the shard's mask and ``options[choice].key`` the record's ``choice``, else :class:`MisalignedLog`. The exact-rung
labels of row ``t`` cover its **segment** ``[t, next boundary)`` (an exact rung never fires on a boundary decision:
``Exact.at_margin``; it pre-empts the running option, and the next margin decision is a boundary):

* ``fix_now`` = a decision of the segment emitted a ``fix`` choice (``choices.emitted[].kind == "fix"``: a
  purchase of the fix need; emitted rows only exist when match actions were issued);
* ``kill_now`` = a decision of the segment emitted the first ``send_plan`` of an order (``choices.emitted[].kind ==
  "send_plan"`` whose ``(key, gate.query_id)`` was not emitted earlier in the game: the first send of a kill order,
  a counter-rush or a pending kill).

Events before the first boundary or in a segment whose boundary has one valid option are counted, not assigned
(``labels`` statistics).

**Model** (:func:`distil_net`): ``train.model.MarginNet`` (unchanged) plus ``fix_now`` / ``kill_now`` = Linear(128,
64) ReLU Linear(64, 1) Sigmoid on ``relu(state(x))`` (the trunk). Loss = masked cross-entropy on the champion's
choice + ``c_heads`` x (BCE fix + BCE kill) + ``c_win`` x BCE(win) + ``c_lives`` x MSE(lives60) (the value targets
of ``train.data``); Adam; ``torchio.set_determinism`` and a seeded ``torch.Generator`` for the minibatch order (two
fits with threads 1 export identical bytes). torch is imported inside functions only.

**Export** (:func:`export`): the behaviour ``<out_dir>/<name>.json`` + ``.npz`` written by
``train.behaviours.write_behaviour`` from the champion's file with ``arbiter.kind = margin``, ``arbiter.margin_mode
= act`` and the trunk's ``hold_value`` bundle of kind ``margin_v1`` (the five nets: ``NetPolicy`` plays it; the
``margin_v1`` loader admits no other net, so the heads cannot live in it), and the sidecar ``<name>.distil.npz``:
the same ``hold_value`` arrays plus the two heads, kind ``margin_v1d`` (loaded by :func:`load_heads` through
``nets.net_fns_from_arrays``; ``NetPolicy`` scores it too, it reads only the five nets). The behaviour plays as
``search:selfplay@<out_dir>/<name>.json`` (``harness.parse_spec``: a path is a behaviour).

**Agreement** (:func:`agreement`, :func:`agree_on`): per decision kind on held-out games: the margin choice (argmax
of the distilled ``NetPolicy`` over the shard's effective mask == the champion's choice) overall, by the champion's
chosen option kind and by boundary reason, with the priority policy's agreement beside it; the two heads at a 0.5
threshold (accuracy, recall, precision, balanced accuracy, the all-negative base rate). Target 0.95 (ROADMAP D12).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

import numpy as np
from numpy.random import PCG64, Generator, SeedSequence

from bloonsim.decision.declog import JsonlWriter, iter_log

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.pool import MatchJob

FACTORY = "bloonsim.train.distil:player"
HEADS: tuple[str, ...] = ("fix_now", "kill_now")
KIND_HEADS = "margin_v1d"
SIDECAR_SUFFIX = ".distil.npz"
LOG_SUFFIX = ".decisions.jsonl.gz"
TARGET = 0.95
DEFAULT_OPPONENTS = "self:0.5,exploiters:@stage1:0.25,meta:0.25"


class MisalignedLog(ValueError):
    """A shard and its decision log do not describe the same boundaries."""


# ------------------------------------------------------------------------------------------------------------------
# the data run (shadow champion games with a trajectory writer and a decision log)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class DataCfg:
    #: the champion's behaviour (``decision/behaviours/<name>.json`` or a path)
    champion: str = "default"
    #: the champion's compute preset (``decision.config.preset`` string; ``default`` = the champion's play)
    preset: str = "default"
    #: ``shadow`` (spec: the priority path emitted, the options scored and logged) or ``act``
    mode: str = "shadow"
    maps: tuple[str, ...] = ("park", "the_rift")
    games: int = 300
    seed: int = 1
    opponents: str = DEFAULT_OPPONENTS
    visibility: str = "memory"
    max_round: int | None = 40
    max_minutes: float = 40.0
    out_dir: str = "docs/training/runs/distil"
    commit: str = ""

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["maps"] = list(self.maps)
        return d


#: config fields a resumed data run may change
RESUME_FREE = ("games", "commit")


def log_path_of(shard: str | Path) -> Path:
    """``<run>/shards/g00012_s0.npz`` -> ``<run>/logs/g00012_s0.decisions.jsonl.gz``."""
    p = Path(shard)
    return p.parent.parent / "logs" / (p.stem + LOG_SUFFIX)


def shadow_behaviour(name: str | Path, mode: str = "shadow") -> Any:
    """The behaviour ``name`` with ``arbiter.kind = margin`` and ``arbiter.margin_mode = mode`` (unless it sets
    them already)."""
    from bloonsim.decision.behaviour import load_behaviour

    if mode not in ("shadow", "act"):
        raise ValueError(f"mode must be 'shadow' or 'act', got {mode!r}")
    b = load_behaviour(name)
    over: dict[str, Any] = {}
    if b.get("arbiter.kind") != "margin":
        over["arbiter.kind"] = "margin"
    if b.get("arbiter.margin_mode", "shadow") != mode:
        over["arbiter.margin_mode"] = mode
    return b.with_params(over) if over else b


def _selfplay_cfg(cfg: DataCfg) -> Any:
    from bloonsim.train.selfplay import SelfPlayCfg

    return SelfPlayCfg(maps=tuple(cfg.maps), games=int(cfg.games), seed=int(cfg.seed), policy=str(cfg.champion),
                       opponents=cfg.opponents, temperature=0.0, epsilon=0.0, visibility=cfg.visibility,
                       max_round=cfg.max_round, max_minutes=cfg.max_minutes, out_dir=str(cfg.out_dir),
                       preset=cfg.preset, commit=cfg.commit)


def data_jobs(cfg: DataCfg, gd: "GameData") -> tuple[list["MatchJob"], list[dict[str, Any]]]:
    """The data run's jobs: ``selfplay.build_jobs`` of the greedy champion, every learner side (a ``selfplay``
    factory spec with a shard) rebuilt by :func:`player` (params ``mode`` and ``label_log`` added). Each meta row
    gains ``outputs``: the shard and log paths the game writes."""
    from bloonsim.train.selfplay import FACTORY as SP_FACTORY
    from bloonsim.train.selfplay import build_jobs

    if cfg.mode not in ("shadow", "act"):
        raise ValueError(f"mode must be 'shadow' or 'act', got {cfg.mode!r}")
    jobs, metas = build_jobs(_selfplay_cfg(cfg), gd)
    out_jobs: list[Any] = []
    out_metas: list[dict[str, Any]] = []
    for job, meta in zip(jobs, metas):
        players = []
        outputs: list[str] = []
        for ps in job.players:
            p = dict(ps.params)
            if p.get("factory") == SP_FACTORY and p.get("shard"):
                p["factory"] = FACTORY
                p["mode"] = cfg.mode
                p["label_log"] = str(log_path_of(p["shard"]))
                outputs += [str(p["shard"]), p["label_log"]]
                ps = dataclasses.replace(ps, params=tuple(sorted(p.items())))
            players.append(ps)
        out_jobs.append(dataclasses.replace(job, players=tuple(players)))
        out_metas.append({**meta, "outputs": outputs})
    return out_jobs, out_metas


def done_games(metas: Sequence[Mapping[str, Any]]) -> list[bool]:
    """Per game: every output (shards, logs) exists."""
    return [bool(m["outputs"]) and all(Path(o).exists() for o in m["outputs"]) for m in metas]


def _aggregate(outs: Sequence[Any], metas: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    row: dict[str, Any] = {"games": len(outs), "learner_sides": 0, "boundaries": 0, "transitions": 0,
                           "refusals": 0, "forks_by_kind": {}, "outcomes_by_opponent": {}}
    for o, m in zip(outs, metas):
        wdl = row["outcomes_by_opponent"].setdefault(str(m["opponent"]), [0, 0, 0])
        for side, rep in enumerate(o.reports):
            sp = (rep or {}).get("selfplay")
            if not sp:
                continue
            if "shard" in sp:
                row["learner_sides"] += 1
                row["transitions"] += int(sp.get("transitions", 0))
                if side == m["side"]:
                    z = float(sp.get("outcome", 0.0))
                    wdl[0 if z > 0 else 1 if z == 0 else 2] += 1
            row["boundaries"] += int(sp.get("boundaries", 0))
            row["refusals"] += int(sp.get("refusals", 0))
            for k, v in sp.get("forks_by_kind", {}).items():
                row["forks_by_kind"][k] = row["forks_by_kind"].get(k, 0) + int(v)
    row["forks_by_kind"] = dict(sorted(row["forks_by_kind"].items()))
    row["outcomes_by_opponent"] = dict(sorted(row["outcomes_by_opponent"].items()))
    return row


def run_data(cfg: DataCfg, workers: int | None = 0, *, gd: "GameData | None" = None, resume: bool = False
             ) -> dict[str, Any]:
    """Play the data run (module docstring). ``resume``: continue an existing run directory (games whose outputs
    exist are skipped); without it an existing ``data.json`` is refused. Returns this run's row."""
    from bloonsim.match.pool import run_matches

    out = Path(cfg.out_dir)
    dj = out / "data.json"
    doc: dict[str, Any] = {"schema": 1, "config": cfg.as_dict(), "runs": []}
    if dj.exists():
        if not resume:
            raise FileExistsError(f"{dj} exists: pass resume=True (--resume) to continue that run")
        old = json.loads(dj.read_text(encoding="utf-8"))
        diff = sorted(k for k, v in cfg.as_dict().items()
                      if k not in RESUME_FREE and old.get("config", {}).get(k) != v)
        if diff:
            raise ValueError(f"resume with a different config ({', '.join(diff)}): refused")
        doc = old
        doc["config"] = cfg.as_dict()
    if gd is None:
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
    jobs, metas = data_jobs(cfg, gd)
    done = done_games(metas)
    todo = [i for i, d in enumerate(done) if not d]
    outs = run_matches([jobs[i] for i in todo], workers=workers, gd=gd) if todo else []
    row = _aggregate(outs, [metas[i] for i in todo])
    row.update(skipped=int(sum(done)), played=len(todo), total=len(jobs))
    doc["runs"].append(row)
    out.mkdir(parents=True, exist_ok=True)
    dj.write_text(json.dumps(doc, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    return row


class DecisionOnlySink(JsonlWriter):
    """The decision log without its fork records (``header``, ``decision`` and ``summary`` rows only): the labels
    read ``DecisionRecord.choices`` / ``margin``; a champion game's fork records are most of the log's bytes."""

    def write(self, record: dict[str, Any]) -> None:
        if record.get("type") == "fork":
            return
        super().write(record)


def _recorder_class() -> Any:
    from bloonsim.train.selfplay import _class

    base = _class()

    class DistilRecorder(base):  # type: ignore[misc, valid-type]
        """``selfplay``'s recorder (the shard written at ``eval_report``) with the decision log of
        :class:`DecisionOnlySink` opened at ``reset`` (closed by ``Recorder.eval_report`` before the shard)."""

        label_log: str = ""

        def reset(self, info: Any) -> None:
            if self.label_log and hasattr(self.inner, "log_sink"):
                self._close_log()
                self._sink = DecisionOnlySink(self.label_log)
                self.inner.log_sink = self._sink
                self.inner.log_match_id = Path(self.label_log).name[: -len(LOG_SUFFIX)]
                self.inner.log_seed = self.seed
            super().reset(info)

    return DistilRecorder


def player(spec: Any, gd: "GameData") -> Any:
    """The pool factory of a champion side (``PlayerSpec.params``: ``selfplay.learner_params`` plus ``mode`` and
    ``label_log``): ``Decider.from_preset(sp_preset, behaviour=shadow_behaviour(behaviour, mode))``, greedy (its own
    margin policy, no sampling wrapper), the shard's ``TrajectoryWriter`` as ``margin_sink``, the decision log."""
    from bloonsim.decision.declog import engine_stamp
    from bloonsim.decision.decider import Decider
    from bloonsim.decision.features import F, FEATURES_VERSION, G, OPTION_FEATURES_VERSION
    from bloonsim.decision.options import MAX_OPTIONS
    from bloonsim.train.selfplay import _stamp
    from bloonsim.train.traj import TrajectoryWriter

    p = dict(spec.params)
    pre = str(p.get("sp_preset", "default"))
    if int(p.get("stamp", 0)) > 0:  # the player knows its own actuation delay (harness.player_spec's rule)
        pre += f",react_stamp_ticks={int(p['stamp'])}"
    if p.get("belief_noise"):
        pre += f",belief_noise={p['belief_noise']}"
    mode = str(p.get("mode", "shadow"))
    b = shadow_behaviour(str(p.get("behaviour", "default")), mode)
    sp = Decider.from_preset(pre, behaviour=b).build(gd)
    arb = getattr(sp, "arbiter", None)
    if arb is None:  # the margin arbiter was deleted (overhaul v2: the planner is the only spend path)
        raise RuntimeError("distil's recorder drives the margin arbiter, deleted in the overhaul v2 deletion pass")
    pol = arb.get_policy(sp)
    rec = _recorder_class()(sp, seed=p.get("mseed"))
    rec.side = int(p.get("side", 0))
    rec.label_log = str(p.get("label_log", ""))
    if p.get("shard"):
        meta = {"game": p.get("game"), "map": p.get("map"), "side": rec.side, "match_seed": p.get("mseed"),
                "policy": {"behaviour": b.name, "hash": b.hash, "policy": pol.name,
                           "model_hash": getattr(pol, "model_hash", "")},
                "opponent": p.get("opponent"), "features": FEATURES_VERSION, "option_features": OPTION_FEATURES_VERSION,
                "max_options": MAX_OPTIONS, "F": F, "G": G, "preset": pre, "commit": p.get("commit", ""),
                "engine": _stamp(engine_stamp), "champion_id": None, "temperature": 0.0, "epsilon": 0.0,
                "sample_seed": 0, "distil": {"mode": mode, "log": Path(rec.label_log).name}}
        rec.writer = TrajectoryWriter(str(p["shard"]), meta)
        sp.margin_sink = rec.writer
    return rec


# ------------------------------------------------------------------------------------------------------------------
# labels: the decision log aligned with the shard
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class GameLabels:
    """One shard's rows aligned with its log: the exact-rung labels and the boundary reasons per row."""

    fix: np.ndarray        # bool[T]
    kill: np.ndarray       # bool[T]
    reason: list[str]
    choice_key: list[str]
    stats: dict[str, int] = field(default_factory=dict)


def exact_events(records: Iterable[Mapping[str, Any]]) -> tuple[list[tuple[int, Mapping[str, Any]]],
                                                                  list[tuple[int, bool, bool]]]:
    """``(boundaries, events)`` of a decision log: ``boundaries`` = ``(tick, margin)`` of every record with a
    ``margin`` group; ``events`` = ``(tick, fix bought, kill order started)`` of every decision record with either
    (module docstring), both in tick order."""
    bounds: list[tuple[int, Mapping[str, Any]]] = []
    events: list[tuple[int, bool, bool]] = []
    seen: set[tuple[str, str]] = set()
    for r in records:
        if r.get("type") != "decision":
            continue
        tick = int((r.get("ids") or {}).get("tick", (r.get("state") or {}).get("tick", -1)))
        if r.get("margin") is not None:
            bounds.append((tick, r["margin"]))
        fix = kill = False
        for e in (r.get("choices") or {}).get("emitted") or ():
            kind = e.get("kind")
            if kind == "fix":
                fix = True
            elif kind == "send_plan":
                key = (str(e.get("key")), str((e.get("gate") or {}).get("query_id", "")))
                if key not in seen:
                    seen.add(key)
                    kill = True
        if fix or kill:
            events.append((tick, fix, kill))
    bounds.sort(key=lambda t: t[0])
    events.sort(key=lambda t: t[0])
    return bounds, events


def align(shard: Any, records: Sequence[Mapping[str, Any]], *, source: str = "") -> GameLabels:
    """The labels of ``shard``'s rows from its decision log (module docstring); :class:`MisalignedLog` when they
    do not describe the same boundaries."""
    where = source or str(getattr(shard, "path", "shard"))
    header = next((r for r in records if r.get("type") == "header"), None)
    if header is not None:
        side = (header.get("match") or {}).get("side")
        if side is not None and int(side) != int(shard.meta.get("side", -1)):
            raise MisalignedLog(f"{where}: the log is side {side}, the shard side {shard.meta.get('side')}")
    bounds, events = exact_events(records)
    btick = np.array([t for t, _ in bounds], dtype=np.int64)
    if len(set(btick.tolist())) != len(btick):
        raise MisalignedLog(f"{where}: two margin records on one tick")
    multi = [t for t, m in bounds if sum(1 for o in m.get("options") or () if o.get("mask")) >= 2]
    ticks = np.asarray(shard.tick, dtype=np.int64).reshape(-1)
    if list(ticks.tolist()) != multi:
        extra = sorted(set(ticks.tolist()) - set(multi))[:5]
        missing = sorted(set(multi) - set(ticks.tolist()))[:5]
        raise MisalignedLog(f"{where}: shard boundaries != the log's margin records with >= 2 valid options "
                            f"({len(ticks)} vs {len(multi)}; shard only {extra}, log only {missing})")
    mask = np.asarray(shard.mask, dtype=bool)
    choice = np.asarray(shard.choice, dtype=np.int64).reshape(-1)
    index = {int(t): i for i, t in enumerate(btick.tolist())}
    T = ticks.shape[0]
    fix = np.zeros(T, dtype=bool)
    kill = np.zeros(T, dtype=bool)
    reasons: list[str] = []
    keys: list[str] = []
    ev_t = np.array([t for t, _, _ in events], dtype=np.int64)
    used = np.zeros(len(events), dtype=bool)
    for r in range(T):
        t = int(ticks[r])
        j = index[t]
        m = bounds[j][1]
        opts = list(m.get("options") or ())
        want = np.zeros(mask.shape[1], dtype=bool)
        for k, o in enumerate(opts[: mask.shape[1]]):
            want[k] = bool(o.get("mask"))
        if not np.array_equal(want, mask[r]):
            raise MisalignedLog(f"{where}: tick {t}: the record's option mask {want.astype(int).tolist()} != the "
                                f"shard's {mask[r].astype(int).tolist()}")
        c = int(choice[r])
        if c >= len(opts) or str(opts[c].get("key")) != str(m.get("choice")):
            got = opts[c].get("key") if c < len(opts) else None
            raise MisalignedLog(f"{where}: tick {t}: shard choice {c} ({got}) != the record's {m.get('choice')!r}")
        end = int(btick[j + 1]) if j + 1 < len(btick) else None
        lo = int(np.searchsorted(ev_t, t, side="left"))
        hi = int(np.searchsorted(ev_t, end, side="left")) if end is not None else len(events)
        for e in range(lo, hi):
            fix[r] |= events[e][1]
            kill[r] |= events[e][2]
            used[e] = True
        reasons.append(str(m.get("boundary", "")))
        keys.append(str(m.get("choice")))
    first = int(btick[0]) if len(btick) else None
    before = sum(1 for t, _, _ in events if first is None or t < first)
    stats = {"rows": T, "boundaries": len(bounds), "events": len(events),
             "fix_events": sum(1 for _, f, _ in events if f), "kill_events": sum(1 for _, _, k in events if k),
             "events_assigned": int(used.sum()), "events_before_first_boundary": int(before),
             "events_in_single_option_segments": int(len(events) - used.sum() - before),
             "fix_rows": int(fix.sum()), "kill_rows": int(kill.sum())}
    return GameLabels(fix=fix, kill=kill, reason=reasons, choice_key=keys, stats=stats)


# ------------------------------------------------------------------------------------------------------------------
# the dataset
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class DistilSet:
    """Concatenated boundary rows of the champion's shards with their labels (row order: shards in sorted path
    order, rows in game order). ``game``: the row's shard index; ``game_id``: the match's game number (both sides
    of a ``self`` game share it: the split unit)."""

    x: np.ndarray
    ox: np.ndarray
    mask: np.ndarray          # the effective mask (a gate-refused option off)
    choice: np.ndarray        # int64
    prior_choice: np.ndarray  # int64: the priority policy's index
    fix: np.ndarray           # float32 0 / 1
    kill: np.ndarray          # float32 0 / 1
    win: np.ndarray           # float32 (z + 1) / 2
    lives60: np.ndarray       # float32
    tick: np.ndarray          # int64
    kind: np.ndarray          # int8: OPTION_KINDS index of the chosen option (-1: none)
    reason: list[str]
    game: np.ndarray          # int32
    game_id: np.ndarray       # int64
    bounds: list[tuple[int, int]] = field(default_factory=list)
    shards: list[str] = field(default_factory=list)
    maps: list[str] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    labels: dict[str, int] = field(default_factory=dict)

    def __len__(self) -> int:
        return int(self.choice.shape[0])

    @property
    def games(self) -> int:
        return len(self.bounds)

    def digest(self) -> str:
        h = hashlib.sha256()
        for name in ("x", "ox", "mask", "choice", "prior_choice", "fix", "kill", "win", "lives60", "tick", "kind",
                     "game_id"):
            a = np.ascontiguousarray(getattr(self, name))
            h.update(name.encode() + str(a.dtype).encode() + str(a.shape).encode())
            h.update(a.tobytes())
        h.update("\0".join(self.reason).encode())
        return h.hexdigest()[:16]

    def subset(self, rows: np.ndarray) -> "DistilSet":
        """The rows ``rows`` (a bool mask or indices), shards renumbered in order."""
        idx = np.flatnonzero(rows) if np.asarray(rows).dtype == bool else np.asarray(rows, dtype=np.int64)
        g_old = self.game[idx]
        keep = sorted(set(g_old.tolist()))
        renum = {g: i for i, g in enumerate(keep)}
        game = np.array([renum[int(g)] for g in g_old], dtype=np.int32)
        bounds = []
        for i in range(len(keep)):
            w = np.flatnonzero(game == i)
            bounds.append((int(w[0]), int(w[-1]) + 1))
        arr = {n: getattr(self, n)[idx] for n in ("x", "ox", "mask", "choice", "prior_choice", "fix", "kill", "win",
                                                    "lives60", "tick", "kind", "game_id")}
        return DistilSet(**arr, reason=[self.reason[int(i)] for i in idx], game=game, bounds=bounds,
                         shards=[self.shards[g] for g in keep], maps=[self.maps[g] for g in keep],
                         skipped=dict(self.skipped), labels=dict(self.labels))

    def split(self, *, holdout_frac: float = 0.2, seed: int = 1) -> tuple["DistilSet", "DistilSet"]:
        """(train, holdout) by game id (:func:`split_games`)."""
        _, hold = split_games(self.game_id.tolist(), holdout_frac=holdout_frac, seed=seed)
        h = np.isin(self.game_id, np.array(sorted(hold), dtype=np.int64))
        return self.subset(~h), self.subset(h)


def split_games(game_ids: Iterable[int], *, holdout_frac: float = 0.2, seed: int = 1) -> tuple[set[int], set[int]]:
    """(train ids, holdout ids): the sorted unique ids permuted by ``Generator(PCG64(SeedSequence([seed,
    0x6469])))``; the first ``ceil(frac x n)`` are held out (at least one when ``frac > 0`` and n >= 2)."""
    ids = sorted({int(g) for g in game_ids})
    n = len(ids)
    k = 0 if holdout_frac <= 0 or n < 2 else min(n - 1, max(1, int(math.ceil(float(holdout_frac) * n))))
    perm = Generator(PCG64(SeedSequence([int(seed), 0x6469]))).permutation(n)
    hold = {ids[int(i)] for i in perm[:k]}
    return set(ids) - hold, hold


def _shard_paths(sources: Iterable[str | Path]) -> list[Path]:
    out: list[Path] = []
    for s in sources:
        p = Path(s)
        if p.is_dir():
            out.extend(sorted((p / "shards").glob("*.npz")) if (p / "shards").is_dir() else sorted(p.rglob("*.npz")))
        elif p.suffix == ".npz" and p.exists():
            out.append(p)
    return sorted(set(out))


def load_distil(sources: Sequence[str | Path], *, policy_hash: str | None = None, maps: Sequence[str] | None = None,
                f: int | None = None, g: int | None = None, k: int | None = None) -> DistilSet:
    """The aligned rows of the shards under ``sources`` (a run directory: its ``shards/``; or shard paths), each
    with its log at :func:`log_path_of` (a missing log raises :class:`MisalignedLog`). ``policy_hash`` /
    ``maps``: keep those shards only; shards of other sizes or without rows are skipped and counted."""
    from bloonsim.decision.features import F, G
    from bloonsim.decision.options import MAX_OPTIONS
    from bloonsim.train.data import effective_mask, lives60_targets
    from bloonsim.train.traj import read_shard

    f = F if f is None else int(f)
    g = G if g is None else int(g)
    k = MAX_OPTIONS if k is None else int(k)
    names = ("x", "ox", "mask", "choice", "prior_choice", "fix", "kill", "win", "lives60", "tick", "kind", "game",
             "game_id")
    cols: dict[str, list[np.ndarray]] = {n: [] for n in names}
    reasons: list[str] = []
    bounds: list[tuple[int, int]] = []
    shards: list[str] = []
    mp: list[str] = []
    skipped: dict[str, int] = {}
    labels: dict[str, int] = {}
    n = 0

    def skip(why: str) -> None:
        skipped[why] = skipped.get(why, 0) + 1

    for path in _shard_paths(sources):
        sh = read_shard(path)
        meta = sh.meta
        if policy_hash is not None and str((meta.get("policy") or {}).get("hash", "")) != str(policy_hash):
            skip("policy")
            continue
        if maps is not None and str(meta.get("map")) not in set(maps):
            skip("map")
            continue
        t = len(sh)
        if t == 0:
            skip("empty")
            continue
        if sh.x.shape[1] != f or sh.ox.shape[1:] != (k, g):
            skip("shape")
            continue
        lp = log_path_of(path)
        if not lp.exists():
            alt = lp.with_name(lp.name[:-3])  # an uncompressed log
            if not alt.exists():
                raise MisalignedLog(f"{path}: no decision log ({lp})")
            lp = alt
        lab = align(sh, list(iter_log(lp)), source=str(path))
        for key, v in lab.stats.items():
            labels[key] = labels.get(key, 0) + int(v)
        side = int(meta.get("side", 0))
        z = float(sh.outcome)
        ox = np.asarray(sh.ox, np.float32)
        ch = np.asarray(sh.choice, np.int64)
        kind_cols = ox[np.arange(t), ch, :6]
        kind = np.where(kind_cols.max(axis=1) > 0.5, kind_cols.argmax(axis=1), -1).astype(np.int8)
        gi = len(bounds)
        cols["x"].append(np.asarray(sh.x, np.float32))
        cols["ox"].append(ox)
        cols["mask"].append(effective_mask(sh.mask, sh.refused))
        cols["choice"].append(ch)
        cols["prior_choice"].append(np.asarray(sh.prior_choice, np.int64))
        cols["fix"].append(lab.fix.astype(np.float32))
        cols["kill"].append(lab.kill.astype(np.float32))
        cols["win"].append(np.full(t, (z + 1.0) / 2.0, np.float32))
        cols["lives60"].append(lives60_targets(sh.tick, sh.lives_me, int(np.asarray(sh.lives_end).reshape(-1)[side])))
        cols["tick"].append(np.asarray(sh.tick, np.int64))
        cols["kind"].append(kind)
        cols["game"].append(np.full(t, gi, np.int32))
        cols["game_id"].append(np.full(t, int(meta.get("game", gi)), np.int64))
        reasons.extend(lab.reason)
        bounds.append((n, n + t))
        shards.append(str(path))
        mp.append(str(meta.get("map")))
        n += t
    if not bounds:
        z32 = np.zeros(0, np.float32)
        return DistilSet(x=np.zeros((0, f), np.float32), ox=np.zeros((0, k, g), np.float32),
                         mask=np.zeros((0, k), bool), choice=np.zeros(0, np.int64), prior_choice=np.zeros(0, np.int64),
                         fix=z32, kill=z32, win=z32, lives60=z32, tick=np.zeros(0, np.int64),
                         kind=np.zeros(0, np.int8), reason=[], game=np.zeros(0, np.int32),
                         game_id=np.zeros(0, np.int64), skipped=skipped, labels=labels)
    cat = {name: np.concatenate(v) for name, v in cols.items()}
    return DistilSet(**cat, reason=reasons, bounds=bounds, shards=shards, maps=mp, skipped=skipped, labels=labels)


# ------------------------------------------------------------------------------------------------------------------
# the model and the trainer (torch inside functions)
# ------------------------------------------------------------------------------------------------------------------

_CLASS: dict[str, Any] = {}


def _distil_class() -> Any:
    if "DistilNet" in _CLASS:
        return _CLASS["DistilNet"]
    import torch
    from torch import nn

    from bloonsim.train.model import HEAD_HIDDEN, STATE_HIDDEN, margin_net

    def head() -> Any:
        return nn.Sequential(nn.Linear(STATE_HIDDEN[1], HEAD_HIDDEN), nn.ReLU(), nn.Linear(HEAD_HIDDEN, 1), nn.Sigmoid())

    class DistilNet(nn.Module):
        """``margin`` (a ``train.model.MarginNet``) plus the ``fix_now`` / ``kill_now`` heads on its trunk."""

        def __init__(self, f: int, g: int, margin: Any = None) -> None:
            super().__init__()
            self.margin = margin if margin is not None else margin_net(f, g)
            self.fix_now = head()
            self.kill_now = head()

        @staticmethod
        def head_logit(seq: Any, hs: Any) -> Any:
            return seq[2](seq[1](seq[0](hs))).squeeze(-1)

        def forward(self, x: Any, ox: Any, mask: Any) -> tuple[Any, Any, Any, Any, Any]:
            m = self.margin
            hs = m.embed(x)
            ho = torch.relu(m.option(ox))
            k = ox.shape[1]
            j = torch.cat([hs.unsqueeze(1).expand(-1, k, -1), ho], dim=-1)
            logits = m.joint(j).squeeze(-1).masked_fill(~mask, float("-inf"))
            return (logits, m.win_logit(hs), m.v_lives(hs).squeeze(-1), self.head_logit(self.fix_now, hs),
                    self.head_logit(self.kill_now, hs))

    _CLASS["DistilNet"] = DistilNet
    return DistilNet


def distil_net(f: int, g: int, *, margin: Any = None) -> Any:
    """A fresh :class:`DistilNet` (torch's default init under the current seed); ``margin`` = an existing
    ``MarginNet`` as the trunk (a warm start from the champion's own bundle)."""
    return _distil_class()(f, g, margin)


@dataclass(frozen=True)
class DistilCfg:
    epochs: int = 8
    minibatch: int = 1024
    lr: float = 1e-3
    c_heads: float = 1.0
    c_win: float = 0.25
    c_lives: float = 0.1
    #: BCE positive weight of the two heads (1.0 = plain BCE; the positives are rare)
    pos_weight: float = 1.0
    grad_clip: float = 1.0
    seed: int = 1
    threads: int = 1


@dataclass
class DistilStats:
    rows: int = 0
    games: int = 0
    steps: int = 0
    epochs: list[dict[str, float]] = field(default_factory=list)
    before: dict[str, float] = field(default_factory=dict)
    after: dict[str, float] = field(default_factory=dict)
    trained: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _tensors(ds: DistilSet, idx: Any = None) -> dict[str, Any]:
    import torch

    sel = slice(None) if idx is None else idx
    mask = np.array(ds.mask[sel], dtype=bool, copy=True)
    ch = np.asarray(ds.choice[sel], dtype=np.int64)
    mask[np.arange(mask.shape[0]), ch] = True  # the champion's choice is valid by construction
    return {"x": torch.from_numpy(np.ascontiguousarray(ds.x[sel], dtype=np.float32)),
            "ox": torch.from_numpy(np.ascontiguousarray(ds.ox[sel], dtype=np.float32)),
            "mask": torch.from_numpy(mask), "choice": torch.from_numpy(ch),
            "fix": torch.from_numpy(np.asarray(ds.fix[sel], dtype=np.float32)),
            "kill": torch.from_numpy(np.asarray(ds.kill[sel], dtype=np.float32)),
            "win": torch.from_numpy(np.asarray(ds.win[sel], dtype=np.float32)),
            "lives60": torch.from_numpy(np.asarray(ds.lives60[sel], dtype=np.float32))}


def loss_terms(net: Any, b: Mapping[str, Any], cfg: DistilCfg) -> dict[str, Any]:
    """``total``, ``ce`` (masked cross-entropy on the champion's choice), ``fix`` / ``kill`` (BCE), ``win`` (BCE),
    ``lives`` (MSE), ``acc`` (argmax agreement) of one minibatch."""
    import torch
    import torch.nn.functional as fn

    logits, win_logit, lives, fix_logit, kill_logit = net(b["x"], b["ox"], b["mask"])
    lsm = torch.log_softmax(logits, dim=1)
    ce = -lsm.gather(1, b["choice"].unsqueeze(1)).squeeze(1).mean()
    pw = torch.tensor(float(cfg.pos_weight))
    l_fix = fn.binary_cross_entropy_with_logits(fix_logit, b["fix"], pos_weight=pw)
    l_kill = fn.binary_cross_entropy_with_logits(kill_logit, b["kill"], pos_weight=pw)
    l_win = fn.binary_cross_entropy_with_logits(win_logit, b["win"])
    l_lives = fn.mse_loss(lives, b["lives60"])
    total = ce + cfg.c_heads * (l_fix + l_kill) + cfg.c_win * l_win + cfg.c_lives * l_lives
    acc = (torch.argmax(logits, dim=1) == b["choice"]).to(torch.float32).mean()
    return {"total": total, "ce": ce, "fix": l_fix, "kill": l_kill, "win": l_win, "lives": l_lives, "acc": acc}


def evaluate_loss(net: Any, ds: DistilSet, cfg: DistilCfg) -> dict[str, float]:
    import torch

    if len(ds) == 0:
        return {}
    net.eval()
    with torch.no_grad():
        t = loss_terms(net, _tensors(ds), cfg)
    net.train()
    return {k: round(float(v), 6) for k, v in t.items()}


def fit(ds: DistilSet, cfg: DistilCfg = DistilCfg(), *, net: Any = None, init: Mapping[str, np.ndarray] | None = None,
        f: int | None = None, g: int | None = None) -> tuple[Any, DistilStats]:
    """Behaviour cloning on ``ds`` (module docstring). ``net`` continues a :class:`DistilNet`; ``init`` = the
    ``hold_value`` arrays of a ``margin_v1`` bundle for the trunk (``train.model.net_from_arrays``); else fresh."""
    import torch

    from bloonsim.train.model import net_from_arrays
    from bloonsim.train.torchio import set_determinism

    set_determinism(cfg.seed, cfg.threads)
    if net is None:
        margin = net_from_arrays(init) if init is not None else None
        net = distil_net(int(f or ds.x.shape[1]), int(g or ds.ox.shape[2]), margin=margin)
    st = DistilStats(rows=len(ds), games=ds.games)
    st.trained = {"distil": True, "rows": len(ds), "games": ds.games, "data": ds.digest(), "cfg": asdict(cfg),
                  "labels": {"fix_rows": int(ds.fix.sum()), "kill_rows": int(ds.kill.sum())},
                  "init": "champion" if init is not None else "fresh"}
    if len(ds) == 0:
        return net, st
    opt = torch.optim.Adam(net.parameters(), lr=cfg.lr)
    gen = torch.Generator().manual_seed(int(cfg.seed))
    n = len(ds)
    mb = max(1, min(int(cfg.minibatch), n))
    st.before = evaluate_loss(net, ds, cfg)
    for _ in range(int(cfg.epochs)):
        perm = torch.randperm(n, generator=gen).numpy()
        acc: dict[str, float] = {}
        k = 0
        for a in range(0, n, mb):
            idx = np.sort(perm[a:a + mb])
            terms = loss_terms(net, _tensors(ds, idx), cfg)
            opt.zero_grad()
            terms["total"].backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), cfg.grad_clip)
            opt.step()
            st.steps += 1
            for key, v in terms.items():
                acc[key] = acc.get(key, 0.0) + float(v.detach())
            k += 1
        st.epochs.append({key: round(v / max(1, k), 6) for key, v in acc.items()})
    st.after = evaluate_loss(net, ds, cfg)
    return net, st


# ------------------------------------------------------------------------------------------------------------------
# export and load
# ------------------------------------------------------------------------------------------------------------------

def export_arrays(net: Any, *, trained: Mapping[str, Any] | None = None) -> tuple[dict[str, np.ndarray],
                                                                                   dict[str, np.ndarray]]:
    """(the behaviour's ``hold_value`` arrays: kind ``margin_v1``, the five nets; the sidecar's: kind
    ``margin_v1d``, the five nets + the heads). The sidecar's provenance names the playing bundle's model hash."""
    from bloonsim.decision.nets import weights_digest
    from bloonsim.train.model import FEATURES, HOOK, NETS
    from bloonsim.train.model import export_arrays as margin_arrays
    from bloonsim.train.torchio import export_bundle

    tr = dict(trained or {})
    play = margin_arrays(net.margin, trained=tr)
    keys = sorted(k for k in play if k.startswith(HOOK + "/"))
    nets = {name: getattr(net.margin, name) for name in NETS}
    nets.update({h: getattr(net, h) for h in HEADS})
    side = export_bundle(nets, HOOK, kind=KIND_HEADS, features=FEATURES,
                         trained={**tr, "policy_model_hash": weights_digest(play, keys).hex()[:16]})
    return play, side


def export(net: Any, stats: DistilStats | None, *, name: str, champion: str | Path, out_dir: str | Path,
           doc: str = "", overwrite: bool = False) -> tuple[Path, Path]:
    """Write the distilled behaviour (``<out_dir>/<name>.json`` + ``.npz``: the champion's file with ``arbiter.kind
    = margin``, ``arbiter.margin_mode = act`` and the ``margin_v1`` bundle) and the heads' sidecar
    (``<name>.distil.npz``); returns both paths. Plays as ``search:selfplay@<json path>``."""
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.train.behaviours import write_behaviour
    from bloonsim.train.torchio import npz_bytes

    champ = load_behaviour(champion)
    tr = dict(stats.trained) if stats is not None else {}
    tr["champion"] = {"name": champ.name, "hash": champ.hash}
    play, side = export_arrays(net, trained=tr)
    out = Path(out_dir)
    heads = out / f"{name}{SIDECAR_SUFFIX}"
    if heads.exists() and not overwrite:
        raise FileExistsError(f"{heads} exists; pass overwrite=True")
    text = doc or (f"distilled from {champ.name} ({champ.hash[:16]}): the margin policy cloned from its shadow "
                   f"boundaries; play with search:selfplay@<this file>; heads in {heads.name}")
    path = write_behaviour(name, base=champion, overrides={"arbiter.kind": "margin", "arbiter.margin_mode": "act"},
                           arrays=play, doc=text, out_dir=out, overwrite=overwrite)
    heads.write_bytes(npz_bytes(side))
    return path, heads


def load_heads(path: str | Path) -> Any:
    """The sidecar's ``hold_value`` bundle (``nets.NetBundle`` kind ``margin_v1d``: the five nets + the heads)."""
    from bloonsim.decision.nets import net_fns_from_arrays

    with np.load(path, allow_pickle=False) as z:
        arrays = {str(k): np.asarray(z[k]) for k in z.files}
    fns = net_fns_from_arrays(arrays, ("hold_value",), source=Path(path).name)
    b = fns.get("hold_value")
    if b is None or getattr(b, "kind", None) != KIND_HEADS or any(h not in b.nets for h in HEADS):
        raise ValueError(f"{path}: not a {KIND_HEADS} bundle with heads {HEADS}")
    return b


# ------------------------------------------------------------------------------------------------------------------
# agreement
# ------------------------------------------------------------------------------------------------------------------

def _binary(p: np.ndarray, y: np.ndarray, threshold: float) -> dict[str, Any]:
    pred = np.asarray(p, dtype=np.float64) >= threshold
    yy = np.asarray(y, dtype=np.float64) > 0.5
    n = int(yy.shape[0])
    tp = int(np.sum(pred & yy))
    tn = int(np.sum(~pred & ~yy))
    pos = int(yy.sum())
    npred = int(pred.sum())
    rec = tp / pos if pos else None
    spec = tn / (n - pos) if n - pos else None
    bal = None if rec is None or spec is None else (rec + spec) / 2.0
    acc = (tp + tn) / n if n else None
    return {"n": n, "positives": pos, "predicted": npred, "tp": tp, "accuracy": _r(acc), "recall": _r(rec),
            "precision": _r(tp / npred if npred else None), "balanced_accuracy": _r(bal),
            "base_rate_accuracy": _r(1.0 - pos / n if n else None),
            "meets_target": None if acc is None else bool(acc >= TARGET)}


def _r(v: float | None) -> float | None:
    return None if v is None else round(float(v), 4)


def _groups(hit: np.ndarray, labels: Sequence[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for key in sorted(set(labels)):
        w = np.array([lab == key for lab in labels], dtype=bool)
        n = int(w.sum())
        a = int(hit[w].sum())
        out[key] = {"n": n, "agree": a, "rate": _r(a / n if n else None)}
    return out


def agreement(pred: np.ndarray, choice: np.ndarray, *, kinds: Sequence[str], reasons: Sequence[str],
              prior: np.ndarray | None = None, fix_p: np.ndarray | None = None, fix_y: np.ndarray | None = None,
              kill_p: np.ndarray | None = None, kill_y: np.ndarray | None = None, threshold: float = 0.5
              ) -> dict[str, Any]:
    """The agreement report of predictions against the champion (module docstring): ``margin`` (overall,
    ``by_kind`` = the champion's chosen option kind, ``by_reason`` = the boundary reason, ``priority`` = the
    priority policy's rate on the same rows), ``fix_now`` / ``kill_now`` (binary, at ``threshold``)."""
    pred = np.asarray(pred, dtype=np.int64).reshape(-1)
    ch = np.asarray(choice, dtype=np.int64).reshape(-1)
    n = int(ch.shape[0])
    hit = pred == ch
    margin: dict[str, Any] = {"n": n, "agree": int(hit.sum()), "rate": _r(hit.mean() if n else None),
                              "target": TARGET, "meets_target": bool(n and hit.mean() >= TARGET),
                              "by_kind": _groups(hit, kinds), "by_reason": _groups(hit, reasons)}
    if prior is not None:
        ph = np.asarray(prior, dtype=np.int64).reshape(-1) == ch
        margin["priority"] = {"agree": int(ph.sum()), "rate": _r(ph.mean() if n else None)}
    out: dict[str, Any] = {"margin": margin}
    if fix_p is not None and fix_y is not None:
        out["fix_now"] = _binary(fix_p, fix_y, threshold)
    if kill_p is not None and kill_y is not None:
        out["kill_now"] = _binary(kill_p, kill_y, threshold)
    return out


def predict(policy: Any, ds: DistilSet, heads: Any = None) -> dict[str, np.ndarray]:
    """``pred`` (argmax of ``policy.score`` over each row's effective mask), and with ``heads`` (a sidecar bundle)
    ``fix_p`` / ``kill_p`` (the heads' probabilities on ``relu(state(x))``). numpy float32."""
    from bloonsim.decision.options import argmax_choice

    pred = np.zeros(len(ds), dtype=np.int64)
    for i in range(len(ds)):
        logits, _ = policy.score(ds.x[i], ds.ox[i], ds.mask[i])
        pred[i] = argmax_choice(logits, ds.mask[i])
    out = {"pred": pred}
    if heads is not None and len(ds):
        h = np.maximum(heads["state"](np.asarray(ds.x, dtype=np.float32)), np.float32(0.0))
        out["fix_p"] = heads["fix_now"](h)[:, 0].astype(np.float32)
        out["kill_p"] = heads["kill_now"](h)[:, 0].astype(np.float32)
    return out


def agree_on(ds: DistilSet, behaviour: Any, heads: Any = None, *, threshold: float = 0.5) -> dict[str, Any]:
    """:func:`agreement` of ``behaviour``'s margin policy (``hooks.margin_policy()``: the bundle that plays) and the
    sidecar ``heads`` on ``ds``."""
    from bloonsim.decision.options import OPTION_KINDS

    pol = behaviour.hooks.margin_policy()
    pr = predict(pol, ds, heads)
    kinds = [OPTION_KINDS[int(k)] if 0 <= int(k) < len(OPTION_KINDS) else "?" for k in ds.kind]
    rep = agreement(pr["pred"], ds.choice, kinds=kinds, reasons=ds.reason, prior=ds.prior_choice,
                    fix_p=pr.get("fix_p"), fix_y=ds.fix if "fix_p" in pr else None,
                    kill_p=pr.get("kill_p"), kill_y=ds.kill if "kill_p" in pr else None, threshold=threshold)
    rep["rows"] = len(ds)
    rep["games"] = ds.games
    rep["data"] = ds.digest()
    rep["policy"] = {"behaviour": behaviour.name, "hash": behaviour.hash, "policy": pol.name,
                     "model_hash": getattr(pol, "model_hash", "")}
    return rep


# ------------------------------------------------------------------------------------------------------------------
# the distilled player's games (the games / s bench; the wall clock is the tool's)
# ------------------------------------------------------------------------------------------------------------------

def distilled_spec(behaviour_path: str | Path, preset: str = "selfplay") -> str:
    """The pool / harness spec of the distilled player: ``search:<preset>@<behaviour path>``."""
    return f"search:{preset}@{behaviour_path}"


def bench_jobs(spec: str, gd: "GameData", *, opponent: str | None = None, maps: Sequence[str] = ("park",),
               games: int = 2, seed: int = 1, rounds: int | None = 10, log_dir: str | None = None) -> list[Any]:
    """``games`` harness jobs of ``spec`` against ``opponent`` (default: itself) through ``harness.build_jobs``
    (the path a pool member spec takes)."""
    from bloonsim.eval.harness import EvalConfig, build_jobs

    cfg = EvalConfig(bot=spec, opponent=opponent or spec, maps=tuple(maps), seed=int(seed), rounds=rounds,
                     max_games=int(games), log_dir=log_dir)
    jobs, _ = build_jobs(cfg, gd, 0, int(games))
    return jobs


__all__ = ["DEFAULT_OPPONENTS", "DataCfg", "DecisionOnlySink", "DistilCfg", "DistilSet", "DistilStats", "FACTORY",
           "GameLabels", "HEADS", "KIND_HEADS", "MisalignedLog", "SIDECAR_SUFFIX", "TARGET", "agree_on", "agreement",
           "align", "bench_jobs", "data_jobs", "distil_net", "distilled_spec", "done_games", "evaluate_loss",
           "exact_events", "export", "export_arrays", "fit", "load_distil", "load_heads", "log_path_of", "loss_terms",
           "player", "predict", "run_data", "shadow_behaviour", "split_games"]
