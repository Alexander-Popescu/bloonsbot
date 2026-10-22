"""The learned fork order (branch ``train-prior``; G4 plan ``docs/training/G4_PLAN_2026-10-21.md`` §3.5,
``docs/training/PRIOR.md``): a score over (plan, board context) that reorders the plans a finder forks **inside** the
list the cheap order already cut to ``max_plans``, **below** a coverage floor. It never adds or removes a plan and
never touches a verdict: every plan of the cut list is still forked by the same finder in the same way, only the
order (and so which plan is the first robust kill / which plans fit the fork budget) can change.

    ctx = context_features(state, defender, gd)          # 24 floats (v1), the defender's board and powers
    prior = behaviour.plan_prior.bind(ctx)               # queries._run_lattice does this for a learned / shadow prior
    scores = score_plans(prior, plans, lattice.by_key)   # one batched fn.score over plan_features || ctx
    plans = learned_order(plans, scores, prior.floor)    # the floor keeps its slots, the rest by score

**Modes** (``plan_prior.mode`` of the behaviour, read with ``.get``: absent = ``formula`` = main's order):

* ``formula``: the cheap order (``rushes.order_plans`` over ``behaviour.PlanPrior.score``), unchanged;
* ``learned``: the cheap order cut to ``max_plans``, then :func:`learned_order` (``RushPlan.prior`` = the learned
  score, so ``ForkRecord.order.prior_score`` logs it);
* ``shadow``: the cheap order kept, ``RushPlan.prior`` = the learned score (logging only).

An unbound prior (``ctx`` None: a lattice built outside the ``LATTICE`` query, e.g. the batch forker's) behaves as
``formula``.

**Floor** (``plan_prior.floor``): ``"tags"`` = the first plan of every threat tag set at level 0 in the cheap order
keeps its slot (the coverage round-robin of ``order_plans`` puts those first); ``"<k>"`` = the cheap order's first
``k`` keep theirs.

**Determinism.** float32 numpy only; every plan of one lattice is scored in ONE ``fn.score`` call (a row's result can
differ by 1 ULP between batch shapes, ``docs/training/INFERENCE.md``); ties by the cheap rank.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any, Mapping, Sequence

import numpy as np

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

#: the context feature version (``PRIOR.md``); stamped into the exported spec's ``features``
CONTEXT_VERSION = "ctx_v1"
#: the plan feature version (``behaviour.plan_features``: 8 floats)
PLAN_VERSION = "plan_v1"
FEATURES = f"{PLAN_VERSION}+{CONTEXT_VERSION}"
#: the frozen v1 tower type list (count / 4 and max tier / 4 each); every other non-farm tower counts as "other".
#: A literal tuple: ``bridge.NATIVE_TOWER_TYPES`` grows, a feature layout must not.
TOWER_TYPES_V1: tuple[str, ...] = ("Bloonchipper", "MonkeyApprentice", "DartlingGun", "TackTower", "NinjaMonkey",
                                   "BombTower", "MonkeyVillage")
FARM_TYPES_V1: tuple[str, ...] = ("BananaFarm",)
TOWER_BOOST = "TowerPower_Boost"
RED_HOT_SPIKES = "TrackPower_RedHotSpikes"
CONTEXT_NAMES: tuple[str, ...] = (
    ("round", "lives", "cash", "tb_uses_left", "tb_ready", "rhs_uses_left", "rhs_ready")
    + tuple(f"{t}.{k}" for t in TOWER_TYPES_V1 + ("other",) for k in ("count", "max_tier"))
    + ("farms",))
N_CONTEXT = len(CONTEXT_NAMES)  # 24
N_PLAN = 8
N_FEATURES = N_PLAN + N_CONTEXT  # 32
MODES = ("formula", "learned", "shadow")


# ------------------------------------------------------------------------------------------------------------------
# the context (the defender's board)
# ------------------------------------------------------------------------------------------------------------------

def _power(state: "MatchState", gd: "GameData", side: int, power: str) -> tuple[float, float]:
    """(uses left / 3, ready flag) of ``side``'s ``power`` (0, 0 when it is not in the loadout)."""
    from bloonsim.match import powers as mp

    t = mp.tracker(state, side, power)
    if t is None:
        return 0.0, 0.0
    left = max(0, int(t.max_uses) - int(t.uses))
    try:
        ready = 1.0 if mp.is_ready(state, gd, side, power) else 0.0
    except KeyError:  # a power the game data does not know (planted states): never ready
        ready = 0.0
    return min(left, 3) / 3.0, ready


def context_features(state: "MatchState", defender: int, gd: "GameData") -> tuple[float, ...]:
    """The v1 context of a lattice question (``CONTEXT_NAMES``, 24 floats): the defender's round / 30, lives / 150,
    cash / 5000, Tower Boost and Red Hot Spikes (uses left / 3, ready flag), per tower type of
    :data:`TOWER_TYPES_V1` + ``other`` the count / 4 and the max tier / 4 (max over its towers of max(p1, p2)), farm
    count / 4. Pure on the state (the belief state in play: the opponent's cash there is the belief's)."""
    d = int(defender)
    side = state.sides[d]
    pl = state.players[d]
    rnd = int(getattr(getattr(side, "round", None), "round", getattr(state.round, "current", 0)))
    out: list[float] = [rnd / 30.0, float(pl.lives) / 150.0, float(pl.cash) / 5000.0]
    for power in (TOWER_BOOST, RED_HOT_SPIKES):
        out.extend(_power(state, gd, d, power))
    idx = {t: i for i, t in enumerate(TOWER_TYPES_V1)}
    other = len(TOWER_TYPES_V1)
    counts = [0] * (other + 1)
    tiers = [0] * (other + 1)
    farms = 0
    for t in side.towers.values():
        if getattr(t, "kind", "tower") != "tower":
            continue
        if t.type_name in FARM_TYPES_V1:
            farms += 1
            continue
        i = idx.get(t.type_name, other)
        counts[i] += 1
        tiers[i] = max(tiers[i], int(t.p1), int(t.p2))
    for c, m in zip(counts, tiers):
        out.extend((c / 4.0, m / 4.0))
    out.append(farms / 4.0)
    if len(out) != N_CONTEXT:  # pragma: no cover - layout guard
        raise AssertionError(f"context has {len(out)} floats, expected {N_CONTEXT}")
    return tuple(float(np.float32(x)) for x in out)


# ------------------------------------------------------------------------------------------------------------------
# scoring and the order
# ------------------------------------------------------------------------------------------------------------------

def plan_rows(plans: Sequence[Any], by_key: Mapping[str, Any]) -> np.ndarray:
    """``behaviour.plan_features`` of every plan (float32[n, 8]), from the lattice's variants by key."""
    from bloonsim.decision.behaviour import plan_features

    if not plans:
        return np.zeros((0, N_PLAN), dtype=np.float32)
    rows = [plan_features([(by_key[k], int(n)) for k, n in p.composition], str(p.boost)) for p in plans]
    return np.concatenate(rows, axis=0).astype(np.float32, copy=False)


def feature_matrix(plan_x: np.ndarray, ctx: Sequence[float]) -> np.ndarray:
    """``plan_x || ctx`` (the context repeated on every row): float32[n, 8 + 24]."""
    px = np.asarray(plan_x, dtype=np.float32)
    c = np.asarray(tuple(ctx), dtype=np.float32).reshape(1, -1)
    return np.ascontiguousarray(np.concatenate([px, np.repeat(c, px.shape[0], axis=0)], axis=1), dtype=np.float32)


def score_plans(prior: Any, plans: Sequence[Any], by_key: Mapping[str, Any]) -> np.ndarray:
    """The learned score of every plan, in ONE batched ``prior.net.score`` call over ``plan_features || ctx``
    (float32[n])."""
    if not plans:
        return np.zeros((0,), dtype=np.float32)
    if prior.net is None or prior.ctx is None:
        raise ValueError("score_plans needs a bound prior with a score function (PlanPrior.net, PlanPrior.ctx)")
    x = feature_matrix(plan_rows(plans, by_key), prior.ctx)
    s = np.asarray(prior.net.score(x), dtype=np.float32).reshape(-1)
    if s.shape[0] != len(plans):
        raise ValueError(f"the plan prior scored {s.shape[0]} rows for {len(plans)} plans")
    return s


def floor_slots(plans: Sequence[Any], floor: str | int) -> list[int]:
    """The indices of ``plans`` (in the cheap order) that keep their slot: ``"tags"`` = the first plan of every tag
    set at level 0; an int / digit string ``k`` = the first ``k``."""
    f = str(floor).strip()
    if f == "tags":
        seen: set[frozenset] = set()
        out = []
        for i, p in enumerate(plans):
            if int(p.level) != 0:
                continue
            tags = frozenset(p.tags)
            if tags not in seen:
                seen.add(tags)
                out.append(i)
        return out
    if f.isdigit():
        return list(range(min(int(f), len(plans))))
    raise ValueError(f"plan_prior.floor {floor!r}: 'tags' or a non-negative integer")


def learned_order(plans: Sequence[Any], scores: Sequence[float], floor: str | int = "tags") -> list:
    """``plans`` (the cheap order) with the floor plans in their slots and every other slot filled by the remaining
    plans in descending score, ties by the cheap rank (stable)."""
    n = len(plans)
    if len(scores) != n:
        raise ValueError(f"{len(scores)} scores for {n} plans")
    fixed = set(floor_slots(plans, floor))
    rest = sorted((i for i in range(n) if i not in fixed), key=lambda i: (-float(scores[i]), i))
    out: list[Any] = []
    it = iter(rest)
    for i in range(n):
        out.append(plans[i] if i in fixed else plans[next(it)])
    return out


def apply_prior(prior: Any, plans: Sequence[Any], by_key: Mapping[str, Any]) -> list:
    """What ``rushes.Lattice.plans`` does after the cheap order and the cut for a bound ``learned`` / ``shadow``
    prior: every plan's ``prior`` = its learned score; ``learned`` reorders (:func:`learned_order`), ``shadow``
    keeps the order. Anything else (``formula``, unbound, no score function) returns ``plans`` unchanged."""
    mode = getattr(prior, "mode", "formula")
    if mode == "formula" or getattr(prior, "ctx", None) is None or getattr(prior, "net", None) is None or not plans:
        return list(plans)
    s = score_plans(prior, plans, by_key)
    scored = [replace(p, prior=float(v)) for p, v in zip(plans, s.tolist())]
    if mode == "shadow":
        return scored
    return learned_order(scored, s.tolist(), prior.floor)


__all__ = ["CONTEXT_NAMES", "CONTEXT_VERSION", "FEATURES", "MODES", "N_CONTEXT", "N_FEATURES", "N_PLAN",
           "PLAN_VERSION", "TOWER_TYPES_V1", "apply_prior", "context_features", "feature_matrix", "floor_slots",
           "learned_order", "plan_rows", "score_plans"]
