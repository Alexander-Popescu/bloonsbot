"""Thinks-off self-play (branch ``train-macro``; G4 plan §3.7 "Self-play", §4.4; ``docs/training/MACRO.md``).

    cfg = SelfPlayCfg(maps=("park", "the_rift"), games=64, seed=1, policy="s3_base", out_dir="runs/x")
    stats = run(cfg, workers=16)        # shards in <out_dir>/shards/g<i>_s<side>.npz, one per learner side

Per game ``i`` a ``Generator(PCG64(SeedSequence([seed, i])))`` draws the map, the learner's side, the match seed, both
players' jitter (``harness.Jitter`` ranges, as the harness draws them) and the opponent from the mix
(``"self:0.5,past:<name>:0.2,exploiters:@stage1:0.15,meta:0.15"``; an ``exploiters:@tag`` draw then picks one
member). The learner is :func:`player`: ``Decider.from_preset("selfplay", behaviour=...)`` with the margin arbiter in
``act`` mode, its policy wrapped in :class:`SampledPolicy` (Gumbel-max on ``logits / T`` with an ``epsilon`` share of
uniform over the valid options, seeded per (game, side, boundary)), a :class:`~.traj.TrajectoryWriter` attached,
inside ``eval.players.Recorder``; the shard is written when the pool collects ``eval_report()`` (the outcome read
from the bound match). ``self`` opponents are learners too (both sides write shards); ``past:<name>`` plays the
named behaviour greedily, no shard.

Determinism: every draw is seeded; the matches run on ``match.pool.run_matches`` (outcomes independent of the
worker count); the shards' bytes are reproducible (``traj.save_npz``). No wall clock here (``tools/selfplay.py``
measures games / s).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np
from numpy.random import PCG64, Generator, SeedSequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.pool import MatchJob, PlayerSpec

FACTORY = "bloonsim.train.selfplay:player"
PRESET = "selfplay"


@dataclass(frozen=True)
class SelfPlayCfg:
    maps: tuple[str, ...] = ("park", "the_rift")
    games: int = 8
    seed: int = 1
    #: the learner's behaviour (``decision/behaviours/<name>.json`` or a path)
    policy: str = "default"
    opponents: str = "self:0.5,past:default:0.2,exploiters:@stage1:0.15,meta:0.15"
    temperature: float = 1.0
    epsilon: float = 0.05
    visibility: str = "memory"
    jitter: Any = None  # harness.Jitter (None = its defaults)
    belief_noise: str = ""
    obs_noise: str = ""
    max_round: int | None = 40
    max_minutes: float = 40.0
    out_dir: str = "docs/training/runs/selfplay"
    record_actions: bool = False
    preset: str = PRESET
    commit: str = ""


@dataclass
class SelfPlayStats:
    games: int = 0
    learner_sides: int = 0
    boundaries: int = 0
    transitions: int = 0
    refusals: int = 0
    forks_by_kind: dict[str, int] = field(default_factory=dict)
    outcomes_by_opponent: dict[str, list[int]] = field(default_factory=dict)  # opponent -> [W, D, L] (learner)
    match_wall_s: float = 0.0  # sum of the matches' wall (reporting only; the tool divides by its own wall)
    shards: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        n = max(1, self.games)
        return {"games": self.games, "learner_sides": self.learner_sides,
                "boundaries_per_game": round(self.boundaries / n, 2),
                "transitions_per_game": round(self.transitions / n, 2), "refusals": self.refusals,
                "forks_per_game_by_kind": {k: round(v / n, 2) for k, v in sorted(self.forks_by_kind.items())},
                "outcomes_by_opponent": dict(sorted(self.outcomes_by_opponent.items())),
                "match_wall_s": round(self.match_wall_s, 2), "shards": len(self.shards)}


# ------------------------------------------------------------------------------------------------------------------
# the sampling policy
# ------------------------------------------------------------------------------------------------------------------

class SampledPolicy:
    """Wraps a margin policy (``options.MarginPolicy``): ``score`` is the inner's; :meth:`choose` samples
    (Gumbel-max on ``logits / temperature``, ``temperature <= 0`` = argmax; with probability ``epsilon`` uniform
    over the valid options) from a ``Generator(PCG64(SeedSequence([seed, tick, boundary, attempt])))`` and returns
    ``(index, log p)`` under the mixture."""

    def __init__(self, inner: Any, temperature: float = 1.0, epsilon: float = 0.05, seed: int = 0) -> None:
        self.inner = inner
        self.temperature = float(temperature)
        self.epsilon = float(epsilon)
        self.seed = int(seed)
        self.name = str(getattr(inner, "name", "?"))
        self.model_hash = str(getattr(inner, "model_hash", ""))

    def score(self, x: np.ndarray, ox: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, Any]:
        return self.inner.score(x, ox, mask)

    def probs(self, logits: np.ndarray, mask: np.ndarray) -> np.ndarray:
        valid = np.asarray(mask, dtype=bool)
        n = int(valid.sum())
        p = np.zeros(valid.shape[0], dtype=np.float64)
        if n == 0:
            return p
        lg = np.where(valid, np.asarray(logits, dtype=np.float64), -np.inf)
        if self.temperature <= 0:
            best = int(np.argmax(lg))
            p[best] = 1.0
        else:
            z = lg / self.temperature
            z = z - np.max(z[valid])
            e = np.where(valid, np.exp(z), 0.0)
            p = e / e.sum()
        return (1.0 - self.epsilon) * p + self.epsilon * valid / n

    def choose(self, logits: np.ndarray, mask: np.ndarray, key: tuple[int, ...] = ()) -> tuple[int, float]:
        valid = np.asarray(mask, dtype=bool)
        if not valid.any():
            return 0, 0.0
        g = Generator(PCG64(SeedSequence([self.seed, *(int(k) for k in key)])))
        u = float(g.random())
        idx_valid = np.flatnonzero(valid)
        if u < self.epsilon:
            idx = int(idx_valid[int(g.integers(0, len(idx_valid)))])
        elif self.temperature <= 0:
            lg = np.where(valid, np.asarray(logits, dtype=np.float64), -np.inf)
            idx = int(np.argmax(lg))
        else:
            gum = -np.log(-np.log(g.random(valid.shape[0]) + 1e-300) + 1e-300)
            z = np.where(valid, np.asarray(logits, dtype=np.float64) / self.temperature + gum, -np.inf)
            idx = int(np.argmax(z))
        p = self.probs(logits, valid)
        return idx, float(np.log(max(p[idx], 1e-300)))


# ------------------------------------------------------------------------------------------------------------------
# jobs
# ------------------------------------------------------------------------------------------------------------------

def parse_opponents(text: str) -> list[tuple[str, float]]:
    """``"self:0.5,past:<name>:0.2,exploiters:@stage1:0.15,meta:0.15"`` -> [(spec, weight)] (the weight is the last
    ``:`` field; weights renormalised)."""
    out: list[tuple[str, float]] = []
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        head, _, w = part.rpartition(":")
        if not head:
            raise ValueError(f"opponent {part!r} has no weight (spec:weight)")
        out.append((head, float(w)))
    tot = sum(w for _, w in out)
    if not out or tot <= 0:
        raise ValueError(f"no opponent with a positive weight in {text!r}")
    return [(s, w / tot) for s, w in out]


def _draw_jitter(g: Generator, j: Any) -> tuple[int, int, int]:
    lo, hi = j.period
    period = int(g.integers(max(1, lo), max(1, hi) + 1))
    phase = int(g.integers(0, period)) if j.phase else 0
    dlo, dhi = j.delay
    delay = int(g.integers(max(0, dlo), max(0, dhi) + 1))
    return period, phase, delay


def learner_params(cfg: SelfPlayCfg, *, behaviour: str, shard: str, sample_seed: int, game: int, side: int,
                   map_name: str, mseed: int, opponent: str, greedy: bool = False) -> dict[str, Any]:
    return {"kind": "factory", "factory": FACTORY, "behaviour": behaviour, "shard": shard,
            "sample_seed": int(sample_seed), "temperature": 0.0 if greedy else float(cfg.temperature),
            "epsilon": 0.0 if greedy else float(cfg.epsilon), "game": int(game), "side": int(side),
            "map": map_name, "mseed": int(mseed), "opponent": opponent, "sp_preset": cfg.preset,
            "belief_noise": cfg.belief_noise, "commit": cfg.commit}


def build_jobs(cfg: SelfPlayCfg, gd: "GameData") -> tuple[list["MatchJob"], list[dict[str, Any]]]:
    """The self-play jobs and their metadata rows (module docstring)."""
    from bloonsim.eval.harness import Jitter, parse_spec, player_spec
    from bloonsim.eval.players import FACTORY as EVAL_FACTORY
    from bloonsim.eval.players import loadout
    from bloonsim.match.config import Loadout, MatchConfig, visibility_preset
    from bloonsim.match.pool import MatchJob, PlayerSpec

    jit = cfg.jitter if cfg.jitter is not None else Jitter()
    opps = parse_opponents(cfg.opponents)
    cum = np.cumsum([w for _, w in opps])
    cache: dict[str, tuple[str, ...]] = {}

    def towers(params: dict[str, Any]) -> tuple[str, ...]:
        key = repr(sorted(params.items()))
        if key not in cache:
            cache[key] = loadout(PlayerSpec(factory=EVAL_FACTORY, params=tuple(sorted(params.items()))), gd)
        return cache[key]

    shards = Path(cfg.out_dir) / "shards"
    jobs: list[MatchJob] = []
    metas: list[dict[str, Any]] = []
    for i in range(int(cfg.games)):
        g = Generator(PCG64(SeedSequence([int(cfg.seed), int(i)])))
        map_name = cfg.maps[int(g.integers(0, len(cfg.maps)))]
        side = int(g.integers(0, 2))
        mseed = int(g.integers(1, 2**31 - 1))
        jl, jo = _draw_jitter(g, jit), _draw_jitter(g, jit)
        u = float(g.random())
        spec, _ = opps[min(int(np.searchsorted(cum, u, side="right")), len(opps) - 1)]
        sample = int(g.integers(0, 2**31 - 1))
        game = f"g{i:05d}"
        lp = learner_params(cfg, behaviour=cfg.policy, shard=str(shards / f"{game}_s{side}.npz"), sample_seed=sample,
                            game=i, side=side, map_name=map_name, mseed=mseed, opponent=spec)
        label = spec
        if spec == "self":
            op = learner_params(cfg, behaviour=cfg.policy, shard=str(shards / f"{game}_s{1 - side}.npz"),
                                sample_seed=sample + 1, game=i, side=1 - side, map_name=map_name, mseed=mseed,
                                opponent="self")
        elif spec.startswith("past:"):
            op = learner_params(cfg, behaviour=spec[5:], shard="", sample_seed=0, game=i, side=1 - side,
                                map_name=map_name, mseed=mseed, opponent=spec, greedy=True)
        else:
            cands = parse_spec(spec)
            k = int(g.integers(0, len(cands)))
            label, op = cands[k]
        lp["stamp"] = jl[2]
        if op.get("kind") == "factory":
            op["stamp"] = jo[2]
        pl = player_spec(lp, *jl)
        po = player_spec(op, *jo)
        # the learner's loadout: the selfplay player's base strategy (``meta``); the opponent's by its spec
        lo_l = towers({"kind": "search", "preset": cfg.preset})
        lo_o = lo_l if op.get("kind") == "factory" else towers(op)
        players = (pl, po) if side == 0 else (po, pl)
        los = (Loadout(lo_l), Loadout(lo_o)) if side == 0 else (Loadout(lo_o), Loadout(lo_l))
        mc = MatchConfig(map_name=map_name, loadouts=los, seed=mseed, max_round=cfg.max_round,
                         max_ticks=int(cfg.max_minutes * 3600), core="cpp_full",
                         visibility=visibility_preset(cfg.visibility))
        jobs.append(MatchJob(config=mc, players=players, tag=f"{game}:{map_name}:s{side}:{label}",
                             record_actions=bool(cfg.record_actions)))
        metas.append({"game": i, "map": map_name, "side": side, "seed": mseed, "opponent": label,
                      "self": spec == "self"})
    return jobs, metas


# ------------------------------------------------------------------------------------------------------------------
# the learner player (pool factory)
# ------------------------------------------------------------------------------------------------------------------

def margin_behaviour(name: str) -> Any:
    """The behaviour ``name`` with the margin arbiter in ``act`` mode (unless it already sets them)."""
    from bloonsim.decision.behaviour import load_behaviour

    b = load_behaviour(name)
    over: dict[str, Any] = {}
    if b.get("arbiter.kind") != "margin":
        over["arbiter.kind"] = "margin"
    if b.get("arbiter.margin_mode") != "act":
        over["arbiter.margin_mode"] = "act"
    return b.with_params(over) if over else b


def _class():
    from bloonsim.eval.players import Recorder

    class SelfPlayRecorder(Recorder):
        """``eval.players.Recorder`` that writes the learner's shard when the pool collects the report."""

        writer: Any = None
        side: int = 0

        def eval_report(self) -> dict[str, Any]:
            rep = super().eval_report()
            p = self.inner
            q: dict[str, int] = {}
            for n in getattr(p, "queries", ()):
                q[str(n.get("kind"))] = q.get(str(n.get("kind")), 0) + int(n.get("forks", 0))
            st = getattr(getattr(p, "arbiter", None), "state", None)  # no arbiter since overhaul v2
            rep["selfplay"] = {"side": self.side, "forks_by_kind": q,
                               "boundaries": int(getattr(st, "boundaries", 0)),
                               "refusals": sum(1 for o in p.orders if " gate " in o and " refused" in o)}
            w = self.writer
            if w is not None and not w.closed:
                from bloonsim.eval.harness import bot_score

                oc = p._match.outcome()
                s, _ = bot_score(oc.winner, oc.reason, tuple(oc.lives), self.side)
                path = w.close(2.0 * s - 1.0, end_tick=int(oc.tick), end_round=int(oc.round),
                               lives_end=(int(oc.lives[0]), int(oc.lives[1])))
                rep["selfplay"].update(shard=str(path), transitions=len(w), outcome=2.0 * s - 1.0)
            return rep

    return SelfPlayRecorder


def player(spec: "PlayerSpec", gd: "GameData") -> Any:
    """The pool factory of a self-play side (``PlayerSpec.params``: behaviour, shard, sample_seed, temperature,
    epsilon, game, side, map, mseed, opponent, sp_preset, belief_noise, react_stamp_ticks via the preset)."""
    from bloonsim.decision.decider import Decider
    from bloonsim.decision.features import (F, F2, FEATURES_VERSION, FEATURES_VERSION_S2, G, OPTION_FEATURES_VERSION,
                                            margin_features_version)
    from bloonsim.decision.options import MAX_OPTIONS
    from bloonsim.train.traj import TrajectoryWriter

    p = dict(spec.params)
    pre = str(p.get("sp_preset", PRESET))
    if int(p.get("stamp", 0)) > 0:  # the player knows its own actuation delay (harness.player_spec's rule)
        pre += f",react_stamp_ticks={int(p['stamp'])}"
    if p.get("belief_noise"):
        pre += f",belief_noise={p['belief_noise']}"
    b = margin_behaviour(str(p.get("behaviour", "default")))
    sp = Decider.from_preset(pre, behaviour=b).build(gd)
    arb = getattr(sp, "arbiter", None)
    if arb is None:  # the margin arbiter was deleted (overhaul v2: the planner is the only spend path)
        raise RuntimeError("selfplay.player drives the margin arbiter, deleted in the overhaul v2 deletion pass")
    inner_policy = arb.get_policy(sp)
    t, e = float(p.get("temperature", 1.0)), float(p.get("epsilon", 0.0))
    if t > 0 or e > 0:
        arb.set_policy(SampledPolicy(inner_policy, t, e, int(p.get("sample_seed", 0))))
    rec = _class()(sp)
    rec.side = int(p.get("side", 0))
    if p.get("shard"):
        from bloonsim.decision.declog import engine_stamp

        # [train-followups] the version the arbiter feeds (features.margin_features_version): the shard says so
        s2 = margin_features_version(b) == FEATURES_VERSION_S2
        meta = {"game": p.get("game"), "map": p.get("map"), "side": rec.side, "match_seed": p.get("mseed"),
                "policy": {"behaviour": b.name, "hash": b.hash, "policy": inner_policy.name,
                           "model_hash": getattr(inner_policy, "model_hash", "")},
                "opponent": p.get("opponent"), "features": FEATURES_VERSION_S2 if s2 else FEATURES_VERSION,
                "option_features": OPTION_FEATURES_VERSION,
                "max_options": MAX_OPTIONS, "F": F2 if s2 else F, "G": G, "preset": pre, "commit": p.get("commit", ""),
                "engine": _stamp(engine_stamp), "champion_id": None,
                "temperature": t, "epsilon": e, "sample_seed": int(p.get("sample_seed", 0))}
        rec.writer = TrajectoryWriter(str(p["shard"]), meta)
        sp.margin_sink = rec.writer
    return rec


def _stamp(fn: Any) -> Any:
    try:
        return fn()
    except TypeError:
        return None


# ------------------------------------------------------------------------------------------------------------------
# the run
# ------------------------------------------------------------------------------------------------------------------

def run(cfg: SelfPlayCfg, workers: int | None = 0, *, gd: "GameData | None" = None) -> SelfPlayStats:
    """Play ``cfg.games`` self-play games on ``match.pool.run_matches`` and return the statistics (the shards are
    written by the learners' recorders)."""
    from bloonsim.match.pool import run_matches

    if gd is None:
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
    jobs, metas = build_jobs(cfg, gd)
    outs = run_matches(jobs, workers=workers, gd=gd)
    st = SelfPlayStats(games=len(outs))
    for o, m in zip(outs, metas):
        st.match_wall_s += float(o.wall_s)
        row = st.outcomes_by_opponent.setdefault(str(m["opponent"]), [0, 0, 0])
        for side, rep in enumerate(o.reports):
            sp = (rep or {}).get("selfplay")
            if not sp:
                continue
            if "shard" in sp:
                st.learner_sides += 1
                st.shards.append(sp["shard"])
                st.transitions += int(sp.get("transitions", 0))
                if side == m["side"]:
                    z = float(sp.get("outcome", 0.0))
                    row[0 if z > 0 else 1 if z == 0 else 2] += 1
            st.boundaries += int(sp.get("boundaries", 0))
            st.refusals += int(sp.get("refusals", 0))
            for k, v in sp.get("forks_by_kind", {}).items():
                st.forks_by_kind[k] = st.forks_by_kind.get(k, 0) + int(v)
    return st


__all__ = ["FACTORY", "PRESET", "SampledPolicy", "SelfPlayCfg", "SelfPlayStats", "build_jobs", "learner_params",
           "margin_behaviour", "parse_opponents", "player", "run"]
_ = dataclasses
