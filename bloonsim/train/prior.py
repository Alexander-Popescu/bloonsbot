"""The ordering surrogate's trainer (branch ``train-prior``; G4 plan §3.5, ``docs/training/PRIOR.md``): a small MLP
over ``plan_features || context_features`` that scores how likely a plan of a lattice question is the *decisive*
one (kill lattices: a robust kill; threat lattices: a plan our board does not hold), fitted on fork labels and
exported as the ``plan_prior`` hook (kind ``score``) that ``decision/forkprior.py`` reads.

    queries = load_queries(["stage1.forks.jsonl.gz"])            # one LatticeQuery per (lattice question)
    ReplayFeaturizer("stage1.positions.jsonl")(queries)          # x = plan_features || ctx, tags (replayed states)
    train, hold = split_queries(queries)                         # held out by match
    res = fit(train, seed=1, threads=1)                          # torch, deterministic
    arrays = res.arrays                                          # {"plan_prior/main/l0.w", ..., "plan_prior/__spec__"}
    report = evaluate(hold, fn)                                  # decisive-fork ranks, recall within 1/2/4/8 forks

**Rows.** One row per (lattice question, plan) of a ``ForkRecord`` JSONL: the batch forker's labels (``ids.role``
``batch``; label with ``--exhaustive``: every plan of the cut list forked) or an in-match log (rows of a plan with a
``pruned`` record are dropped: the finder inferred them, it did not fork them). The baseline record (no plan) is not
a row. Grouped by ``ids.query_id``; the cheap rank is ``order.prior_rank`` (the order the records were made with:
label with the default behaviour). Label:

* kill (``question.kind`` / record ``kind`` ``kill``): 1 = robust kill: the plan's no-reaction fork and every
  robustness-set fork (``set_name`` ``none`` / ``joint``; in-match logs, which carry no set names: every record of
  the plan) say ``kill``; a capped kill (``unresolved``) is not one;
* threat (``vuln``): 1 = not held under the joint set: the plan's ``set_name == "joint"`` record (batch labels), else
  its ``none`` record, else (in-match logs, no set names) its last record, has a verdict other than ``held``.

**Features** (:class:`ReplayFeaturizer`): each query's position is replayed (``positions.replay_positions``), the
sender's catalogue gives the plans' variants (``behaviour.plan_features`` per plan) and the defender's board the
context (``forkprior.context_features``). The context comes from the true state here and from the belief state in
play (the opponent's cash is the belief's there).

**Model** (torch, imported inside functions only): ``Linear(32, 64) ReLU Linear(64, 64) ReLU Linear(64, 1) Sigmoid``
on standardised inputs (the mean / std of the training rows are folded into the first layer at export, so the
exported net takes the raw features); loss = BCE + ``rank_weight`` x a pairwise logistic ranking loss over (decisive,
not decisive) pairs of one query; full-batch Adam. ``set_determinism(seed, threads)`` from ``torchio``: two fits with
the same data, seed and ``threads=1`` export identical bytes (tested).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from bloonsim.decision.forkprior import FEATURES, N_FEATURES, feature_matrix, learned_order

HOOK = "plan_prior"
NET = "main"
ROLES = ("kill", "threat")
RECALL_AT = (1, 2, 4, 8)
#: the rushes.FRACTIONS a plan's level is recovered from when a record carries no ``level`` (vuln records)
_FRACTIONS = (1.0, 0.75, 0.5, 1.0 / 3.0, 0.2)


# ------------------------------------------------------------------------------------------------------------------
# rows
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class LatticeQuery:
    """One lattice question of a fork label file: its plans in the cheap order with labels and fork counts; ``x``
    (float32[n, 32]) and ``tags`` are filled by a featurizer."""

    query_id: str
    role: str  # "kill" | "threat"
    match: str
    position_id: str | None
    side: int | None
    keys: list[str] = field(default_factory=list)
    ranks: list[int] = field(default_factory=list)
    labels: list[int] = field(default_factory=list)
    forks: list[int] = field(default_factory=list)  # records of the plan (the forks it cost in the labels)
    levels: list[int] = field(default_factory=list)
    plans: list[dict[str, Any]] = field(default_factory=list)  # question.plan of the plan's first record
    x: np.ndarray | None = None
    tags: list[frozenset] | None = None

    @property
    def n(self) -> int:
        return len(self.keys)


def read_records(paths: Iterable[str | Path]) -> list[dict[str, Any]]:
    """Every ``fork`` record of the files (JSONL, ``.gz`` allowed), in file order."""
    from bloonsim.decision.declog import read_log

    out: list[dict[str, Any]] = []
    for p in paths:
        out.extend(r for r in read_log(p) if r.get("type") == "fork")
    return out


def _kind(rec: Mapping[str, Any]) -> str:
    q = rec.get("question") or {}
    k = q.get("kind") or rec.get("kind") or "kill"
    return "kill" if k == "kill" else "threat"


def _match_of(ids: Mapping[str, Any]) -> str:
    m = ids.get("match_id")
    if m:
        return str(m)
    pid = str(ids.get("position_id") or ids.get("query_id") or "")
    return pid.split(":p")[0] if ":p" in pid else pid


def _level(plan: Mapping[str, Any]) -> int:
    if plan.get("level") is not None:
        return int(plan["level"])
    fr = plan.get("fraction")
    lv = 0
    if fr is not None:
        for i, f in enumerate(_FRACTIONS):
            if abs(float(fr) - f) < 1e-9:
                lv = i
                break
    return lv + (0 if str(plan.get("spacing", "allout")) == "allout" else 1)


def _label(role: str, recs: Sequence[Mapping[str, Any]]) -> int:
    verdicts = [str((r.get("answer") or {}).get("verdict", "")) for r in recs]
    if role == "kill":
        named = [(str((r.get("question") or {}).get("set_name", "")), v) for r, v in zip(recs, verdicts)]
        if any(n for n, _ in named):  # batch labels: the no-reaction fork and the robustness ("joint") sets
            core = [v for n, v in named if n in ("none", "joint")]
            return int(bool(core) and all(v == "kill" for v in core))
        return int(bool(verdicts) and all(v == "kill" for v in verdicts))
    by_set = {str((r.get("question") or {}).get("set_name", "")): str((r.get("answer") or {}).get("verdict", ""))
              for r in recs}
    v = by_set.get("joint", by_set.get("none")) if ("joint" in by_set or "none" in by_set) else verdicts[-1]
    return int(v != "held")


def group_queries(records: Sequence[Mapping[str, Any]]) -> list[LatticeQuery]:
    """The fork records grouped into lattice questions (module docstring "Rows"), in first-seen order; every
    query's plans sorted by their cheap rank. Plans with a pruned record and records without a plan are dropped."""
    by_q: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for r in records:
        ids = r.get("ids") or {}
        qid = str(ids.get("query_id"))
        plan = (r.get("question") or {}).get("plan")
        if not plan or not plan.get("key") or plan.get("key") == "baseline" or not plan.get("composition"):
            continue  # the no-rush baseline fork (the batch records name it "baseline")
        g = by_q.get(qid)
        if g is None:
            g = by_q[qid] = {"role": _kind(r), "ids": ids, "side": (r.get("question") or {}).get("side"),
                             "plans": {}, "porder": []}
            order.append(qid)
        key = str(plan["key"])
        if key not in g["plans"]:
            g["plans"][key] = {"recs": [], "rank": (r.get("order") or {}).get("prior_rank"), "plan": plan}
            g["porder"].append(key)
        g["plans"][key]["recs"].append(r)
    out: list[LatticeQuery] = []
    for qid in order:
        g = by_q[qid]
        q = LatticeQuery(query_id=qid, role=g["role"], match=_match_of(g["ids"]),
                         position_id=g["ids"].get("position_id"),
                         side=None if g["side"] is None else int(g["side"]))
        rows = []
        for i, key in enumerate(g["porder"]):
            e = g["plans"][key]
            if any(bool((r.get("answer") or {}).get("pruned")) for r in e["recs"]):
                continue
            rank = e["rank"] if e["rank"] is not None else i
            rows.append((int(rank), i, key, e))
        rows.sort(key=lambda t: (t[0], t[1]))
        for rank, _, key, e in rows:
            q.keys.append(key)
            q.ranks.append(rank)
            q.labels.append(_label(q.role, e["recs"]))
            q.forks.append(len(e["recs"]))
            q.levels.append(_level(e["plan"]))
            q.plans.append(dict(e["plan"]))
        if q.keys:
            out.append(q)
    return out


def load_queries(paths: Iterable[str | Path]) -> list[LatticeQuery]:
    return group_queries(read_records(paths))


def split_of(match: str, holdout_frac: float = 0.5) -> str:
    """``"train"`` or ``"holdout"`` for a match id: sha256 of the id, its first 8 hex digits as a fraction (the
    same split in every process and for every file; a match's queries never straddle the split)."""
    u = int(hashlib.sha256(str(match).encode("utf-8")).hexdigest()[:8], 16) / float(1 << 32)
    return "holdout" if u < float(holdout_frac) else "train"


def split_queries(queries: Sequence[LatticeQuery], holdout_frac: float = 0.5
                  ) -> tuple[list[LatticeQuery], list[LatticeQuery]]:
    train = [q for q in queries if split_of(q.match, holdout_frac) == "train"]
    hold = [q for q in queries if split_of(q.match, holdout_frac) == "holdout"]
    return train, hold


def select_split(queries: Sequence[LatticeQuery], split: str, holdout_frac: float = 0.5) -> list[LatticeQuery]:
    if split in ("", "all"):
        return list(queries)
    if split not in ("train", "holdout"):
        raise ValueError(f"split {split!r}: train | holdout | all")
    return [q for q in queries if split_of(q.match, holdout_frac) == split]


# ------------------------------------------------------------------------------------------------------------------
# features
# ------------------------------------------------------------------------------------------------------------------

def positions_for(forks_path: str | Path) -> Path:
    """The positions file next to a label file: ``X.forks.jsonl[.gz]`` -> ``X.positions.jsonl`` (§5.2's names)."""
    p = Path(forks_path)
    name = p.name
    for suf in (".forks.jsonl.gz", ".forks.jsonl", ".jsonl.gz", ".jsonl"):
        if name.endswith(suf):
            return p.with_name(name[: -len(suf)] + ".positions.jsonl")
    return p.with_name(name + ".positions.jsonl")


def featurize_state(q: LatticeQuery, state: Any, gd: Any) -> None:
    """``q.x`` and ``q.tags`` from the position's state: the sender's catalogue (kill: the query's side attacks;
    threat: the opponent of the side attacks) and the defender's context."""
    from bloonsim.analysis.sends import catalogue
    from bloonsim.decision.behaviour import plan_features
    from bloonsim.decision.forkprior import context_features

    side = int(q.side if q.side is not None else 0)
    sender, defender = (side, 1 - side) if q.role == "kill" else (1 - side, side)
    by_key = {v.key: v for v in catalogue(state, sender, gd)}
    rows, tags = [], []
    for plan in q.plans:
        comp = [(by_key[str(k)], int(n)) for k, n in plan.get("composition") or ()]
        rows.append(plan_features(comp, str(plan.get("boost", "none"))))
        tags.append(frozenset().union(*(v.tags for v, _ in comp)) if comp else frozenset())
    px = np.concatenate(rows, axis=0) if rows else np.zeros((0, 8), dtype=np.float32)
    q.x = feature_matrix(px, context_features(state, defender, gd))
    q.tags = tags


class ReplayFeaturizer:
    """Fill ``x`` / ``tags`` of queries from their replayed positions (``positions.read_positions`` +
    ``replay_positions``; one replay per match, ``workers`` processes, 0 = inline)."""

    def __init__(self, positions_path: str | Path, gd: Any = None, workers: int = 0) -> None:
        from bloonsim.analysis._core import get_gd

        self.path = Path(positions_path)
        self.gd = get_gd(gd)
        self.workers = int(workers)

    def __call__(self, queries: Sequence[LatticeQuery]) -> list[LatticeQuery]:
        from bloonsim.decision.positions import position_id, read_positions, replay_positions

        positions, streams = read_positions(self.path)
        if streams is None:
            raise FileNotFoundError(f"{self.path}: no streams pickle next to the positions")
        want = {q.position_id for q in queries}
        pos = [p for p in positions if position_id(p) in want]
        by_pid: dict[str, list[LatticeQuery]] = {}
        for q in queries:
            by_pid.setdefault(str(q.position_id), []).append(q)
        done: list[LatticeQuery] = []
        for p, ms in replay_positions(pos, streams, workers=self.workers, gd=self.gd):
            if ms is None:
                continue
            for q in by_pid.get(position_id(p), ()):
                featurize_state(q, ms, self.gd)
                done.append(q)
        return [q for q in queries if q.x is not None]


def matrix(queries: Sequence[LatticeQuery]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(X float32[N, 32], y float32[N], query index int64[N]) over the featurized queries."""
    qs = [q for q in queries if q.x is not None and q.n]
    if not qs:
        return (np.zeros((0, N_FEATURES), dtype=np.float32), np.zeros((0,), dtype=np.float32),
                np.zeros((0,), dtype=np.int64))
    X = np.concatenate([np.asarray(q.x, dtype=np.float32) for q in qs], axis=0)
    y = np.concatenate([np.asarray(q.labels, dtype=np.float32) for q in qs])
    qi = np.concatenate([np.full(q.n, i, dtype=np.int64) for i, q in enumerate(qs)])
    if X.shape[1] != N_FEATURES:
        raise ValueError(f"features have {X.shape[1]} columns, expected {N_FEATURES}")
    return X, y, qi


def _pairs(y: np.ndarray, qi: np.ndarray, max_per_query: int) -> tuple[np.ndarray, np.ndarray]:
    """(decisive, not decisive) row pairs within each query, at most ``max_per_query`` per query (the first in row
    order: deterministic)."""
    pos_i: list[int] = []
    neg_i: list[int] = []
    for g in np.unique(qi):
        rows = np.nonzero(qi == g)[0]
        p = [int(r) for r in rows if y[r] > 0.5]
        n = [int(r) for r in rows if y[r] <= 0.5]
        k = 0
        for a in p:
            for b in n:
                if k >= max_per_query:
                    break
                pos_i.append(a)
                neg_i.append(b)
                k += 1
    return np.asarray(pos_i, dtype=np.int64), np.asarray(neg_i, dtype=np.int64)


def data_digest(X: np.ndarray, y: np.ndarray, qi: np.ndarray) -> str:
    h = hashlib.sha256()
    for a in (X.astype(np.float32), y.astype(np.float32), qi.astype(np.int64)):
        h.update(np.ascontiguousarray(a).tobytes())
    return h.hexdigest()[:16]


# ------------------------------------------------------------------------------------------------------------------
# the fit (torch inside functions)
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class FitResult:
    arrays: dict[str, np.ndarray]
    losses: list[float]
    rows: int
    queries: int
    pairs: int
    digest: str
    trained: dict[str, Any]
    model: Any = None  # the torch Sequential (the standardisation folded into its first layer)


def build_net(hidden: int = 64, n_in: int = N_FEATURES) -> Any:
    import torch

    return torch.nn.Sequential(torch.nn.Linear(n_in, hidden), torch.nn.ReLU(), torch.nn.Linear(hidden, hidden),
                               torch.nn.ReLU(), torch.nn.Linear(hidden, 1), torch.nn.Sigmoid())


def fit(queries: Sequence[LatticeQuery], *, seed: int = 1, threads: int = 1, epochs: int = 300, lr: float = 3e-3,
        hidden: int = 64, rank_weight: float = 1.0, max_pairs_per_query: int = 256) -> FitResult:
    """Fit the prior on the featurized ``queries`` (module docstring "Model") and return its export."""
    import torch

    from bloonsim.train.torchio import export_bundle, set_determinism

    X, y, qi = matrix(queries)
    if X.shape[0] == 0:
        raise ValueError("no featurized rows to fit")
    set_determinism(int(seed), int(threads))
    mu = X.astype(np.float64).mean(axis=0)
    sd = X.astype(np.float64).std(axis=0)
    sd = np.where(sd > 1e-6, sd, 1.0)
    Xn = ((X.astype(np.float64) - mu) / sd).astype(np.float32)
    pi, ni = _pairs(y, qi, int(max_pairs_per_query))
    seq = build_net(int(hidden), X.shape[1])
    body = seq[:-1]  # the logit
    opt = torch.optim.Adam(seq.parameters(), lr=float(lr))
    xt = torch.from_numpy(np.ascontiguousarray(Xn))
    yt = torch.from_numpy(np.ascontiguousarray(y))
    pt = torch.from_numpy(pi)
    nt = torch.from_numpy(ni)
    bce = torch.nn.BCEWithLogitsLoss()
    losses: list[float] = []
    for _ in range(int(epochs)):
        opt.zero_grad()
        logit = body(xt).reshape(-1)
        loss = bce(logit, yt)
        if pt.numel():
            loss = loss + float(rank_weight) * torch.nn.functional.softplus(-(logit[pt] - logit[nt])).mean()
        loss.backward()
        opt.step()
        losses.append(float(loss.detach()))
    # fold the standardisation into the first layer: W' = W / sd, b' = b - W' mu (the net takes raw features)
    with torch.no_grad():
        first = seq[0]
        w = first.weight.detach().to(torch.float64)
        sd_t = torch.from_numpy(sd.astype(np.float64))
        mu_t = torch.from_numpy(mu.astype(np.float64))
        w2 = w / sd_t
        b2 = first.bias.detach().to(torch.float64) - w2 @ mu_t
        first.weight.copy_(w2.to(torch.float32))
        first.bias.copy_(b2.to(torch.float32))
    dig = data_digest(X, y, qi)
    trained = {"seed": int(seed), "threads": int(threads), "epochs": int(epochs), "lr": float(lr),
               "hidden": int(hidden), "rank_weight": float(rank_weight), "rows": int(X.shape[0]),
               "queries": int(len(np.unique(qi))), "pairs": int(pi.shape[0]), "data": dig,
               "loss_last": round(losses[-1], 6) if losses else None}
    arrays = export_bundle({NET: seq}, HOOK, kind="score", features=FEATURES, trained=trained)
    return FitResult(arrays=arrays, losses=losses, rows=int(X.shape[0]), queries=trained["queries"],
                     pairs=int(pi.shape[0]), digest=dig, trained=trained, model=seq)


def load_fn(npz: str | Path) -> Any:
    """The ``plan_prior`` score function of a weights file (``behaviour._fns_from_npz``)."""
    from bloonsim.decision.behaviour import _fns_from_npz

    fns, _ = _fns_from_npz(npz)
    if HOOK not in fns:
        raise ValueError(f"{npz}: no {HOOK} weights")
    return fns[HOOK]


# ------------------------------------------------------------------------------------------------------------------
# evaluation: where the decisive fork lands
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class _P:
    level: int
    tags: frozenset
    i: int


def query_orders(q: LatticeQuery, fn: Any, floor: str = "tags") -> tuple[list[int], list[int]]:
    """(cheap order, learned order) of ``q``'s plans as row indices; the learned one scores every plan in one
    call and keeps the floor (``forkprior.learned_order``)."""
    cheap = list(range(q.n))
    tags = q.tags if q.tags is not None else [frozenset()] * q.n
    plans = [_P(int(q.levels[i]), tags[i], i) for i in cheap]
    s = np.asarray(fn.score(np.asarray(q.x, dtype=np.float32)), dtype=np.float32).reshape(-1).tolist()
    learned = [p.i for p in learned_order(plans, s, floor)]
    return cheap, learned


def _decisive(q: LatticeQuery, order: Sequence[int]) -> tuple[int | None, int | None]:
    """(1-based rank of the first decisive plan in ``order``, forks up to and including it) or (None, None)."""
    forks = 0
    for r, i in enumerate(order, 1):
        forks += int(q.forks[i])
        if q.labels[i]:
            return r, forks
    return None, None


def _q(xs: Sequence[float], p: float) -> float | None:
    if not xs:
        return None
    return float(np.quantile(np.asarray(xs, dtype=np.float64), p, method="lower"))


def evaluate(queries: Sequence[LatticeQuery], fn: Any, floor: str = "tags") -> dict[str, Any]:
    """Per role: queries, queries with a decisive plan, the decisive fork's rank under the cheap and the learned
    order (median, p90, mean), the share whose decisive plan is within the first 1 / 2 / 4 / 8 forks of each order
    (for kill lattices: the recall of the exhaustive robust kill), and the forks spent up to the decisive one (mean;
    each plan costs its records' count in the labels). Ranks are 1-based."""
    out: dict[str, Any] = {"floor": str(floor), "roles": {}}
    for role in ROLES:
        qs = [q for q in queries if q.role == role and q.x is not None and q.n]
        rc: list[int] = []
        rl: list[int] = []
        fc: list[int] = []
        fl: list[int] = []
        rows = []
        for q in qs:
            cheap, learned = query_orders(q, fn, floor)
            a, fa = _decisive(q, cheap)
            b, fb = _decisive(q, learned)
            if a is None:
                continue
            rc.append(a)
            rl.append(int(b))
            fc.append(int(fa))
            fl.append(int(fb))
            rows.append({"query_id": q.query_id, "cheap_rank": a, "learned_rank": b, "cheap_forks": fa,
                         "learned_forks": fb, "plans": q.n})
        n = len(rc)
        out["roles"][role] = {
            "queries": len(qs), "decisive": n,
            "rank_cheap": {"median": _q(rc, 0.5), "p90": _q(rc, 0.9), "mean": (sum(rc) / n) if n else None},
            "rank_learned": {"median": _q(rl, 0.5), "p90": _q(rl, 0.9), "mean": (sum(rl) / n) if n else None},
            "within_cheap": {str(k): (sum(1 for r in rc if r <= k) / n if n else None) for k in RECALL_AT},
            "within_learned": {str(k): (sum(1 for r in rl if r <= k) / n if n else None) for k in RECALL_AT},
            "forks_cheap": (sum(fc) / n) if n else None, "forks_learned": (sum(fl) / n) if n else None,
            "fork_saving": (1.0 - sum(fl) / sum(fc)) if n and sum(fc) else None,
            "rows": rows,
        }
    return out


def format_report(rep: Mapping[str, Any]) -> str:
    lines = [f"decisive-fork ranks (floor {rep.get('floor')}; 1 = forked first)"]
    for role, r in (rep.get("roles") or {}).items():
        lines.append(f"  {role}: {r['queries']} queries, {r['decisive']} with a decisive plan")
        if not r["decisive"]:
            continue
        for tag in ("cheap", "learned"):
            rk = r[f"rank_{tag}"]
            w = r[f"within_{tag}"]
            lines.append(f"    {tag:7s} rank median {rk['median']:g} p90 {rk['p90']:g} mean {rk['mean']:.2f}; "
                         f"within 1/2/4/8: " + " / ".join(f"{w[str(k)]:.2f}" for k in RECALL_AT)
                         + f"; forks to it {r[f'forks_{tag}']:.2f}")
        if r["fork_saving"] is not None:
            lines.append(f"    fork saving to the decisive fork: {100.0 * r['fork_saving']:.1f} %")
    return "\n".join(lines)


def report_json(rep: Mapping[str, Any]) -> str:
    return json.dumps(rep, indent=1, sort_keys=True)


__all__ = ["FitResult", "HOOK", "LatticeQuery", "NET", "ReplayFeaturizer", "build_net", "data_digest", "evaluate",
           "featurize_state", "fit", "format_report", "group_queries", "load_fn", "load_queries", "matrix",
           "positions_for", "query_orders", "read_records", "report_json", "select_split", "split_of",
           "split_queries"]
