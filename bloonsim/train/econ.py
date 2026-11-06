"""The rank check: does the margin policy order the options like their outcomes do (branch ``train-value``; G4 plan
§3.8 "Rank check", the stage-3 stop rule's measurement; ``docs/training/VALUE.md``).

    pos = build_econ_positions(gd)                       # (a) the planted economy set
    planted_check(policy, pos)                           # save above every eco:* exactly when the kill curve has a kill
    rows = branch_positions(states, gd, workers=0)       # (b) every valid option branched (MacroEnv), target ranking
    rep = rank_report(rows, {"policy": pol, "priority": PriorityPolicy()}, seed=1)   # Kendall tau + bootstrap 95 %

**(a) The planted economy set.** Park boards from ``match.scenario`` at rounds 13 / 18 / 22 (no natural waves): our
side 0 with the meta loadout and the given cash / income, the opponent's defence from the book spots
(:data:`DEFENCES`). The exact kill curve: for ``n = 0 .. kill_save_payouts`` (2) the lattice of our cash ``C + n x
income`` (``rushes.lattice_for_state``, ``plans`` cheapest-first) forked with ``killfinder.find_kill`` (``forks``
per level, the defender reacting); ``kill`` = a robust kill at some level. The position's options are those of a
margin boundary: ``line_eco``, ``save`` (cost = the kill's plan, or the cheapest plan of the last level when there
is none; ``payouts`` = the level, or ``kill_save_payouts + 1`` when there is none), the three best eco sends of the
menu (income per $), ``bank:1``, ``bank:3``. **Pass** for a position: the save logit is above every ``eco:*`` logit
exactly when ``kill``. The planted linear policy of the tests (:func:`planted_linear_policy`) scores the save row
``+(t - payouts / 4)`` (positive iff ``payouts <= kill_save_payouts``) and every other row 0; its negation fails.

**(b) Branch ranking.** A position = a ``MatchState`` (replayed from a stream: ``positions.replay_to_tick``) and a
side. :func:`probe_options` binds the ``selfplay`` players as ``MacroEnv`` does and plays to the side's first margin
boundary with >= 2 valid options (at most ``probe_s``): its option keys, mask, ``x`` / ``ox``. Every valid option is
then forced (``MarginArbiter.force_next``) and played ``horizon_s`` (120) per seed (4) from the probe's start state
(``MacroEnv._run``); the target score of an option = ``-1e9 x`` death rate + mean (our eco value - theirs), eco
value = ``cash + ECO_PAYOUTS x income`` (death first, then the eco value difference). Kendall tau-b of a policy's
logits (valid options) against the target per position; the report is the mean over positions with a bootstrap 95 %
interval (positions resampled, ``Generator(PCG64(seed))``), for the policy and for the priority ranking
(``line_eco`` first, the rest tied).

Determinism: scenario boards, seeded forks and branches; no wall clock (``tools/train_value.py`` times).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Mapping, Sequence

import numpy as np
from numpy.random import PCG64, Generator

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData

META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
#: the opponent's defence per round: (tower type, upgrade_seq) at that type's k-th book spot
DEFENCES: dict[int, tuple[tuple[str, tuple[int, ...]], ...]] = {
    13: (("Bloonchipper", (0, 0)), ("MonkeyApprentice", (1,))),
    18: (("Bloonchipper", (0, 0, 1)), ("Bloonchipper", (0,)), ("MonkeyApprentice", (1, 1))),
    22: (("Bloonchipper", (0, 0, 0, 1, 1)), ("Bloonchipper", (0, 0, 0, 1)), ("Bloonchipper", (0, 0, 1)),
         ("MonkeyApprentice", (1, 1, 1, 0)), ("MonkeyApprentice", (1, 1, 0))),
}
#: (round, our cash, our income) of the planted set: two cash levels per round. Measured kill curves (12 forks per
#: level, 6 plans): r13 none / none, r18 kill at 1 payout / fragile only, r22 none / kill now (the high-cash r13 and
#: r18 boards hold because the reacting defender saves every plan of the cut lattice: the curve is exact, not
#: monotone in the cash)
ECON_LEVELS: tuple[tuple[int, float, float], ...] = (
    (13, 150.0, 250.0), (13, 6000.0, 400.0),
    (18, 300.0, 350.0), (18, 12000.0, 600.0),
    (22, 400.0, 900.0), (22, 4000.0, 900.0),
)
KILL_SAVE_PAYOUTS = 2


# ------------------------------------------------------------------------------------------------------------------
# (a) the planted economy set
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class KillCurve:
    kill: bool
    payouts: int | None
    plan: str | None
    plan_cost: float
    plan_rbe: float
    forks: int
    levels: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class EconPosition:
    name: str
    map: str
    round: int
    side: int
    cash: float
    income: float
    curve: KillCurve
    keys: list[str]
    x: np.ndarray
    ox: np.ndarray
    mask: np.ndarray
    state: Any = field(default=None, repr=False)

    @property
    def kill(self) -> bool:
        return self.curve.kill

    def as_dict(self) -> dict[str, Any]:
        c = self.curve
        return {"name": self.name, "map": self.map, "round": self.round, "side": self.side, "cash": self.cash,
                "income": self.income, "kill": c.kill, "payouts": c.payouts, "plan": c.plan,
                "plan_cost": round(c.plan_cost, 2), "forks": c.forks, "levels": c.levels, "keys": self.keys}


def econ_state(gd: "GameData", rnd: int, cash: float, income: float, *, map_name: str = "park") -> Any:
    """The planted board: us (side 0) with ``cash`` / ``income`` and no towers, the opponent's :data:`DEFENCES`
    at its book spots, round ``rnd`` started without natural waves."""
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import match_info
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(META), Loadout(META)), seed=1, core="cpp_full")
    blank = build_state(Scenario(config=cfg, round=rnd, time_into_round=0.0,
                                 players=(PlayerSpec(cash=cash, income=income, lives=150),
                                          PlayerSpec(cash=0.0, income=income, lives=150)), natural_waves="none"), gd)
    spots = side_spots(load_book(), map_name, match_info(blank, gd, 1).my_map_side)
    used: dict[str, int] = {}
    towers = []
    for typ, seq in DEFENCES.get(int(rnd), ()):
        k = used.get(typ, 0)
        used[typ] = k + 1
        pts = spots.get(typ, [])
        if k >= len(pts):
            continue
        towers.append(TowerSpec(typ, pts[k][0], pts[k][1], upgrade_seq=tuple(seq)))
    return build_state(Scenario(config=cfg, round=rnd, time_into_round=0.0,
                                players=(PlayerSpec(cash=cash, income=income, lives=150),
                                         PlayerSpec(cash=0.0, income=income, lives=150, towers=tuple(towers))),
                                natural_waves="none"), gd)


def kill_curve(ms: Any, side: int, gd: "GameData", cash: float, income: float, *,
               n_max: int = KILL_SAVE_PAYOUTS, plans: int = 6, forks: int = 12) -> KillCurve:
    """The exact kill curve of ``side`` (the attacker) on ``ms``: the first level ``n`` in ``0 .. n_max`` whose
    lattice (cash ``cash + n x income``) has a robust kill (``find_kill``, ``forks`` per level)."""
    from bloonsim.decision.killfinder import KillBudget, find_kill
    from bloonsim.decision.rushes import lattice_for_state

    total = 0
    levels: list[dict[str, Any]] = []
    cheapest: tuple[str, float, float] | None = None
    for n in range(0, int(n_max) + 1):
        c = float(cash) + n * float(income)
        lat = lattice_for_state(ms, int(side), gd, cash=c, max_variants=4, max_pairs=2)
        ps = list(lat.plans(int(plans)))  # the lattice's prior order (the kill think's), cut to ``plans``
        if not ps:
            levels.append({"payouts": n, "cash": c, "plans": 0, "verdict": "none"})
            continue
        if cheapest is None or n == n_max:
            cheapest = (ps[0].key, float(ps[0].cost), float(ps[0].rbe))
        res = find_kill(ms, 1 - int(side), ps, KillBudget(max_forks=int(forks)), gd=gd, attacker_cash=c)
        total += int(res.forks)
        levels.append({"payouts": n, "cash": c, "plans": len(ps), "verdict": res.verdict, "forks": int(res.forks)})
        if res.verdict == "kill" and res.best is not None and res.best.robust:
            p = res.best.plan
            return KillCurve(True, n, p.key, float(p.cost), float(p.rbe), total, levels)
    key, cost, rbe = cheapest if cheapest is not None else (None, 0.0, 0.0)
    return KillCurve(False, None, key, cost, rbe, total, levels)


def econ_options(obs: Any, curve: KillCurve, *, n_max: int = KILL_SAVE_PAYOUTS) -> list[Any]:
    """The options of the planted boundary (module docstring)."""
    from bloonsim.decision.options import ECO_OPTIONS, Option

    out = [Option(kind="line_eco", key="line_eco"),
           Option(kind="save", key=f"save:{curve.plan or 'none'}", cost=float(curve.plan_cost),
                  payouts=int(curve.payouts if curve.kill else n_max + 1), plan_rbe=float(curve.plan_rbe))]
    eco = sorted((o for o in obs.send_menu if o.unlocked and o.cost > 0 and o.income_change > 0),
                 key=lambda o: (-float(o.income_change) / float(o.cost), o.bloonset))[:ECO_OPTIONS]
    for o in eco:
        out.append(Option(kind="eco", key=f"eco:{o.bloonset}", cost=float(o.cost), bloonset=o.bloonset,
                          income=float(o.income_change), occupancy_s=1.0))
    out += [Option(kind="bank", key="bank:1", payouts=1), Option(kind="bank", key="bank:3", payouts=3)]
    return out


def position_features(obs: Any, heads: Any, *, map_name: str, side: int) -> np.ndarray:
    """The ``s1`` state vector of a position's observation, its ``own_field_sends`` read through ``heads`` (a
    ``reactions.IntervalHeads``: a head of unknown first tick, an interval spawn modifier, gets its estimated tick and
    is new once, as for every other reader of the entries: M6). Feed one ``heads`` the observations of one side in
    tick order; a fresh one per independent position."""
    from bloonsim.decision.features import state_features

    return state_features(obs, None, map_name=map_name, side=side, sends=heads.entries(obs))


def build_econ_positions(gd: "GameData | None" = None, *, levels: Sequence[tuple[int, float, float]] = ECON_LEVELS,
                         map_name: str = "park", plans: int = 6, forks: int = 12) -> list[EconPosition]:
    """The planted economy set (module docstring (a))."""
    from bloonsim.decision.features import option_matrix
    from bloonsim.decision.options import MAX_OPTIONS
    from bloonsim.decision.reactions import IntervalHeads
    from bloonsim.match.observation import build_observation

    if gd is None:
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
    out: list[EconPosition] = []
    for rnd, cash, income in levels:
        ms = econ_state(gd, int(rnd), float(cash), float(income), map_name=map_name)
        curve = kill_curve(ms, 0, gd, float(cash), float(income), plans=plans, forks=forks)
        obs = build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)
        opts = econ_options(obs, curve)
        mask = np.zeros(MAX_OPTIONS, dtype=bool)
        mask[: len(opts)] = True
        out.append(EconPosition(name=f"{map_name}_r{rnd}_c{int(cash)}", map=map_name, round=int(rnd), side=0,
                                cash=float(cash), income=float(income), curve=curve, keys=[o.key for o in opts],
                                x=position_features(obs, IntervalHeads(gd), map_name=map_name, side=0),
                                ox=option_matrix(opts, obs),
                                mask=mask, state=ms))
    return out


def planted_check(policy: Any, positions: Sequence[EconPosition]) -> dict[str, Any]:
    """Per position: the policy's save logit above every ``eco:*`` logit exactly when the kill curve kills."""
    rows = []
    for p in positions:
        logits, _ = policy.score(p.x, p.ox, p.mask)
        save = next(i for i, k in enumerate(p.keys) if k.startswith("save:"))
        ecos = [i for i, k in enumerate(p.keys) if k.startswith("eco:")]
        best_eco = max((float(logits[i]) for i in ecos), default=-np.inf)
        above = float(logits[save]) > best_eco
        rows.append({"name": p.name, "kill": p.kill, "save_logit": round(float(logits[save]), 4),
                     "best_eco_logit": round(best_eco, 4), "save_above": above, "pass": above == p.kill})
    n = len(rows)
    return {"positions": n, "kills": sum(1 for r in rows if r["kill"]),
            "accuracy": (sum(1 for r in rows if r["pass"]) / n) if n else None, "rows": rows}


class LinearPolicy:
    """A planted margin policy: logit = ``ox @ w + b`` per option (``x`` unused), ``-inf`` off the mask."""

    name = "linear"

    def __init__(self, w: np.ndarray, b: float = 0.0, model_hash: str = "planted") -> None:
        self.w = np.asarray(w, dtype=np.float32).reshape(-1)
        self.b = np.float32(b)
        self.model_hash = model_hash

    def score(self, x: np.ndarray, ox: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, None]:
        raw = (np.asarray(ox, np.float32) @ self.w + self.b).astype(np.float32)
        return np.where(np.asarray(mask, bool), raw, np.float32(-np.inf)).astype(np.float32), None


def planted_linear_policy(sign: float = 1.0, *, n_max: int = KILL_SAVE_PAYOUTS) -> LinearPolicy:
    """``sign`` x 10 x (``t`` - save payouts / 4) on the save row (``t`` = (n_max + 0.5) / 4: positive iff the kill
    is within ``n_max`` payouts), 0 elsewhere: "save logit = the kill-curve flag"."""
    from bloonsim.decision.features import G, OPTION_FEATURE_NAMES
    from bloonsim.decision.options import KIND_INDEX

    w = np.zeros(G, dtype=np.float32)
    t = (n_max + 0.5) / 4.0
    w[KIND_INDEX["save"]] = sign * 10.0 * t
    w[OPTION_FEATURE_NAMES.index("save_payouts")] = -sign * 10.0
    return LinearPolicy(w, model_hash=f"planted{'+' if sign > 0 else '-'}")


# ------------------------------------------------------------------------------------------------------------------
# (b) branch ranking
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class BranchRow:
    """One position of the branch ranking: the probe's boundary and every valid option's branch outcome."""

    name: str
    side: int
    tick: int
    keys: list[str]
    x: np.ndarray
    ox: np.ndarray
    mask: np.ndarray
    target: dict[str, float]
    dead: dict[str, float]
    results: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "side": self.side, "tick": self.tick, "keys": self.keys,
                "mask": self.mask.tolist(), "target": {k: round(v, 2) for k, v in self.target.items()},
                "dead": self.dead, "results": self.results}


class _Probe:
    """The first boundary row of a side (a ``margin_sink``)."""

    def __init__(self) -> None:
        self.row: dict[str, Any] | None = None

    def add(self, **row: Any) -> None:
        if self.row is None:
            self.row = row


def probe_options(state: Any, side: int, gd: "GameData", *, probe_s: float = 30.0, period: int = 6,
                  preset: str = "selfplay") -> tuple[Any, dict[str, Any], list[str]] | None:
    """Play ``state`` (both sides ``selfplay`` players, the priority policy) until ``side``'s first margin boundary
    with >= 2 valid options, at most ``probe_s``: (the state at that decision, the boundary row (x, ox, mask, ...),
    the option keys). None when no such boundary comes."""
    from bloonsim.decision.decider import Decider
    from bloonsim.fast import Rollout
    from bloonsim.match.match import match_info
    from bloonsim.match.snapshot import clone_state
    from bloonsim.train.selfplay import margin_behaviour

    b = margin_behaviour("default")
    r = Rollout(clone_state(state, drop_events=True), gd, copy=False, require_native=True)
    players = [Decider.from_preset(preset, behaviour=b).build(gd) for _ in range(2)]
    for i, p in enumerate(players):
        p.bind_match(r, i)
    st0 = r.state
    vis = st0.config.visibility
    start = int(st0.tick)
    last = [start, start]
    for i, p in enumerate(players):
        p.reset(match_info(st0, gd, i))
    probe = _Probe()
    players[side].margin_sink = probe
    arb = getattr(players[side], "arbiter", None)
    if arb is None:  # the margin arbiter was deleted (overhaul v2: the planner is the only spend path)
        raise RuntimeError("train.econ probes the margin arbiter, deleted in the overhaul v2 deletion pass")
    recs: list[dict[str, Any]] = []
    decide = arb._decide

    def capture(*a: Any, **k: Any) -> dict[str, Any]:  # the boundary record (option keys) of this probe player
        rec = decide(*a, **k)
        recs.append(rec)
        return rec

    arb._decide = capture
    end = start + int(round(probe_s * 60.0))
    while not r.over and r.tick < end:
        t = r.tick
        snap = clone_state(r.state, drop_events=True)
        for i, p in enumerate(players):
            obs = r.observe(i, vis[i], last[i], native=True)
            last[i] = t
            before = probe.row
            acts = p.act(obs) or ()
            if i == side and before is None and probe.row is not None and recs:
                return snap, probe.row, [str(o["key"]) for o in recs[-1].get("options", [])]
            for a in acts:
                r.submit(i, a, at_tick=t)
        r.step(period)
    return None


def branch_position(state: Any, side: int, gd: "GameData", *, name: str = "", horizon_s: float = 120.0,
                    seeds: Sequence[int] = (1, 2, 3, 4), probe_s: float = 30.0) -> BranchRow | None:
    """(b) for one position: probe, then every valid option forced and branched (``MacroEnv._run``)."""
    from bloonsim.decision.planner import ECO_PAYOUTS
    from bloonsim.decision.queries import perturb_rng
    from bloonsim.train.env import MacroEnv

    got = probe_options(state, side, gd, probe_s=probe_s)
    if got is None:
        return None
    snap, row, keys = got
    mask = np.asarray(row["mask"], dtype=bool)
    if not keys or int(mask.sum()) < 2:
        return None
    env = MacroEnv(gd)
    target: dict[str, float] = {}
    dead: dict[str, float] = {}
    results: dict[str, list[dict[str, Any]]] = {}
    for i, key in enumerate(keys):
        if i >= mask.shape[0] or not mask[i]:
            continue
        rs = []
        for s in seeds:
            st = perturb_rng(snap, int(s)) if int(s) else snap
            rs.append(env._run(st, int(side), key, float(horizon_s), int(s), "priority", ECO_PAYOUTS))
        if not all(r.forced_taken for r in rs):
            mask[i] = False  # the option was not valid at the replayed boundary: not ranked
            continue
        d = float(np.mean([1.0 if r.dead else 0.0 for r in rs]))
        diff = float(np.mean([r.eco_value - (r.cash[1 - side] + ECO_PAYOUTS * r.income[1 - side]) for r in rs]))
        target[key] = -1e9 * d + diff
        dead[key] = d
        results[key] = [r.as_dict() for r in rs]
    if len(target) < 2:
        return None
    return BranchRow(name=name, side=int(side), tick=int(snap.tick), keys=list(keys), x=np.asarray(row["x"]),
                     ox=np.asarray(row["ox"]), mask=mask, target=target, dead=dead, results=results)


_JOB_CACHE: dict[str, Any] = {}


def branch_job(path: str, index: int, horizon_s: float = 120.0, seeds: Sequence[int] = (1, 2, 3, 4),
               probe_s: float = 30.0) -> BranchRow | None:
    """(b) for position ``index`` of a ``positions.write_positions`` file (its streams next to it): replay to the
    tick, :func:`branch_position`. A process-pool job (``tools/train_value.py rank-check --workers``): the game data
    and the file are loaded once per process."""
    from bloonsim.decision.positions import read_positions, replay_to_tick

    if "gd" not in _JOB_CACHE:
        from bloonsim.data.gamedata import load_game_data

        _JOB_CACHE["gd"] = load_game_data()
    gd = _JOB_CACHE["gd"]
    key = f"pos:{path}"
    if key not in _JOB_CACHE:
        _JOB_CACHE[key] = read_positions(path)
    positions, streams = _JOB_CACHE[key]
    if streams is None:
        raise FileNotFoundError(f"{path}: no streams file next to the positions")
    p = positions[int(index)]
    s = streams[int(p.source["match"])]
    state = replay_to_tick(s.config, s.actions, int(p.tick), gd)
    if state is None:
        return None
    name = f"{p.map}:m{p.source['match']}:t{p.tick}:s{p.side}"
    return branch_position(state, int(p.side), gd, name=name, horizon_s=horizon_s, seeds=seeds, probe_s=probe_s)


def kendall_tau_b(a: Sequence[float], b: Sequence[float]) -> float | None:
    """Kendall tau-b of two score lists (ties allowed); None when either list is constant."""
    n = len(a)
    conc = disc = ta = tb = 0
    for i in range(n):
        for j in range(i + 1, n):
            da = (a[i] > a[j]) - (a[i] < a[j])
            db = (b[i] > b[j]) - (b[i] < b[j])
            if da == 0 and db == 0:
                continue
            if da == 0:
                ta += 1
            elif db == 0:
                tb += 1
            elif da == db:
                conc += 1
            else:
                disc += 1
    den = ((conc + disc + ta) * (conc + disc + tb)) ** 0.5
    return None if den == 0 else (conc - disc) / den


def priority_scores(keys: Sequence[str]) -> list[float]:
    """The priority ranking: ``line_eco`` first, the rest tied."""
    return [1.0 if k == "line_eco" else 0.0 for k in keys]


def position_taus(row: BranchRow, policy: Any) -> float | None:
    ks = [k for k in row.keys if k in row.target]
    idx = [row.keys.index(k) for k in ks]
    tgt = [row.target[k] for k in ks]
    if policy == "priority":
        sc = priority_scores(ks)
    else:
        logits, _ = policy.score(row.x, row.ox, row.mask)
        sc = [float(logits[i]) for i in idx]
    return kendall_tau_b(sc, tgt)


def bootstrap(values: Sequence[float], *, seed: int = 1, n: int = 2000) -> tuple[float, float] | None:
    v = np.asarray([x for x in values if x is not None], dtype=np.float64)
    if v.size == 0:
        return None
    g = Generator(PCG64(int(seed)))
    means = np.array([float(np.mean(v[g.integers(0, v.size, v.size)])) for _ in range(int(n))])
    return float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))


def rank_report(rows: Sequence[BranchRow], policies: Mapping[str, Any], *, seed: int = 1) -> dict[str, Any]:
    """Mean Kendall tau-b per policy (``"priority"`` = the priority ranking) over the positions, with a bootstrap
    95 % interval."""
    out: dict[str, Any] = {"positions": len(rows), "policies": {}}
    for name, pol in policies.items():
        taus = [position_taus(r, pol) for r in rows]
        vals = [t for t in taus if t is not None]
        out["policies"][name] = {"tau": float(np.mean(vals)) if vals else None, "ci95": bootstrap(vals, seed=seed),
                                 "n": len(vals), "per_position": taus}
    return out


__all__ = ["BranchRow", "DEFENCES", "ECON_LEVELS", "EconPosition", "KillCurve", "LinearPolicy", "bootstrap",
           "branch_job", "branch_position", "build_econ_positions", "econ_options", "econ_state", "kendall_tau_b", "kill_curve",
           "planted_check", "planted_linear_policy", "position_features", "position_taus", "priority_scores", "probe_options",
           "rank_report"]
