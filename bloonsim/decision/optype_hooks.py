"""The four consumers of the opponent-type posterior (branch ``train-optype-hooks``;
``docs/training/G4_STAGES45_PLAN_2026-10-23.md`` §3.5 / §4.6, ``docs/training/OPTYPE.md`` "Hooks", DESIGN §9.5).
The posterior itself (features ``t1``, the tracker, ``TypePosterior``, the ``optype`` hook) is
:mod:`bloonsim.decision.optype` (branch ``train-optype-data``); this module holds what the consumers share:

* :class:`TypeView`: the posterior as the cash model reads it (``p`` over :data:`optype.TYPES` and the plausibility
  ``floor``); hashable, so the live estimate's memo keys on it;
* :class:`TypedOrder` / :func:`typed_scores` / :func:`typed_order`: the threat lattice's fork order under the
  coverage floor, ``sum_t p_t x family_freq[t][round bucket][family_key(plan_family(plan))]`` from the per-type tables
  of the hook's spec, applied through ``forkprior.learned_order`` (the plan **set** unchanged);
* :data:`DEFAULT_COMPUTE` / :func:`compute_overrides`: the kill compute above ``optype.act_floor``.

Behaviour params (every one read with ``.get``; absent from ``default.json``, so default play is byte-equal):
``optype.enabled`` (false), ``optype.alpha`` (0.3), ``optype.floor`` (0.15), ``optype.act_floor`` (0.6),
``optype.bounds`` (false), ``optype.order`` (false), ``optype.order_floor`` ("tags"), ``optype.compute`` (a table,
``true`` = :data:`DEFAULT_COMPUTE`, or false), ``optype.features`` (false). numpy float32 / plain floats only, no
``random`` / ``time``, no ``hash()``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from bloonsim.decision.optype import K, TYPES, round_bucket

DEFAULT_ALPHA = 0.3
DEFAULT_FLOOR = 0.15
DEFAULT_ACT_FLOOR = 0.6
#: the type whose ``bounds.json`` ``by_type`` entry is empty by construction (today's preset): it is added to the
#: plausible set when the types above the floor explain less than ``1 - floor`` of the mass (plan §7: never a single
#: type's estimate unless the plausible types hold >= 85 %)
UNEXPLAINED = "eco_rusher"
#: the cash-model parameters a ``by_type`` entry may override (plan §4.6)
BY_TYPE_KEYS: tuple[str, ...] = ("rush_income_mult", "bank_frac", "bank_k", "bank_k_full", "horizon_rounds")
#: plan §3.5 (d): the default typed compute table (``optype.compute = true``)
DEFAULT_COMPUTE: dict[str, dict[str, float]] = {
    "farmer": {"kill_save_payouts": 4, "kill_finder_forks_mult": 2.0, "kill_period_s_mult": 0.5},
    "banker": {"kill_save_payouts": 3},
}
COMPUTE_KEYS: tuple[str, ...] = ("kill_save_payouts", "kill_finder_forks_mult", "kill_period_s_mult")


# ------------------------------------------------------------------------------------------------------------------
# the view the cash model reads
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class TypeView:
    """The posterior ``p`` (K floats in :data:`TYPES` order) and the plausibility ``floor`` (``optype.floor``)."""

    p: tuple[float, ...]
    floor: float = DEFAULT_FLOOR

    def __post_init__(self) -> None:
        if len(self.p) != K:
            raise ValueError(f"optype: a type view has {K} probabilities, got {len(self.p)}")

    @classmethod
    def of(cls, p: Sequence[float], floor: float = DEFAULT_FLOOR) -> "TypeView":
        return cls(tuple(float(v) for v in p), float(floor))

    def top(self) -> str:
        best = 0
        for i in range(1, K):
            if self.p[i] > self.p[best]:
                best = i
        return TYPES[best]

    def plausible(self) -> tuple[str, ...]:
        """The types with ``p >= floor`` (the top type when none), plus :data:`UNEXPLAINED` when they hold less than
        ``1 - floor`` of the mass; in :data:`TYPES` order."""
        idx = [i for i in range(K) if self.p[i] >= self.floor]
        if not idx:
            idx = [TYPES.index(self.top())]
        mass = sum(self.p[i] for i in idx)
        u = TYPES.index(UNEXPLAINED)
        if mass < 1.0 - self.floor - 1e-9 and u not in idx:
            idx.append(u)
        return tuple(TYPES[i] for i in sorted(idx))


def view_of(posterior: Any, floor: float = DEFAULT_FLOOR) -> TypeView | None:
    """A :class:`TypeView` of a ``TypePosterior`` (its ``p``), a view (as is) or a sequence of K floats."""
    if posterior is None:
        return None
    if isinstance(posterior, TypeView):
        return posterior
    p = getattr(posterior, "p", posterior)
    return TypeView.of([float(v) for v in p], floor)


# ------------------------------------------------------------------------------------------------------------------
# the typed fork order (plan §3.5 (b))
# ------------------------------------------------------------------------------------------------------------------

def family_key(plan_family: str) -> str:
    """``counters.plan_family`` as the per-type tables' family key (``bloonsim.train.optype.family_key``, pinned
    equal by a test; decision code never imports ``bloonsim.train``): the spacing and the ``+c`` / ``+r`` flags
    dropped, ``|boost`` kept."""
    parts = str(plan_family).split("|")
    names = [n for n in parts[0].split("+") if n and n not in ("c", "r")]
    out: list[str] = []
    for n in names:
        if n not in out:
            out.append(n)
    return "+".join(out) + ("|boost" if "boost" in parts[1:] else "")


def tables_sha(tables: Mapping[str, Any] | None) -> str:
    raw = json.dumps(tables or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()[:16]


def family_freqs(tables: Mapping[str, Any] | None, t: str, rnd: int) -> Mapping[str, float]:
    """The rush family frequencies of type ``t`` at round ``rnd``'s bucket (the bucket's cell when it saw a rush,
    else the type's ``all`` cell; {} without a table)."""
    per = ((tables or {}).get("types") or {}).get(t) or {}
    cell = per.get(str(round_bucket(int(rnd)))) or {}
    if not cell.get("rushes"):
        cell = per.get("all") or {}
    return cell.get("families") or {}


@dataclass(frozen=True, slots=True, eq=False)
class TypedOrder:
    """The typed order's scorer (``PlanPrior.net`` of a ``typed`` prior): ``p`` the posterior rounded as the prior's
    ``ctx`` carries it (so the lattice memo and the scores agree), ``tables`` the hook spec's per-type tables."""

    p: tuple[float, ...]
    tables: Mapping[str, Any] = field(default_factory=dict)

    def scores(self, plans: Sequence[Any], rnd: int) -> list[float]:
        from bloonsim.decision.counters import plan_family

        freqs = [family_freqs(self.tables, t, rnd) for t in TYPES]
        out = []
        for plan in plans:
            fk = family_key(plan_family(plan))
            s = 0.0
            for i in range(K):
                if self.p[i] > 0.0:
                    s += float(self.p[i]) * float(freqs[i].get(fk, 0.0) or 0.0)
            out.append(s)
        return out


def typed_ctx(p: Sequence[float]) -> tuple[float, ...]:
    """The typed prior's ``ctx``: the top type's index, then ``p`` rounded to 2 decimals (plan §3.5 (b))."""
    r = [round(float(v), 2) for v in p]
    top = max(range(K), key=lambda i: (float(p[i]), -i))
    return (float(top), *r)


def typed_order(prior: Any, plans: Sequence[Any], rnd: int) -> list:
    """``rushes.Lattice.plans``' ``typed`` branch: every plan's ``prior`` = its typed score (so
    ``ForkRecord.order.prior_score`` logs it), the cut list reordered by ``forkprior.learned_order`` under the
    prior's ``floor`` (the set unchanged; ties by the cheap rank)."""
    from dataclasses import replace

    from bloonsim.decision.forkprior import learned_order

    if not plans:
        return []
    s = prior.net.scores(plans, int(rnd))
    scored = [replace(p, prior=float(v)) for p, v in zip(plans, s)]
    return learned_order(scored, s, prior.floor)


# ------------------------------------------------------------------------------------------------------------------
# the typed compute (plan §3.5 (d))
# ------------------------------------------------------------------------------------------------------------------

def compute_table(value: Any, block: Mapping[str, Any] | None) -> dict[str, dict[str, float]]:
    """``optype.compute`` as a table: ``true`` -> :data:`DEFAULT_COMPUTE`; a table (the behaviour file's nested
    block, ``block``) as given; false / absent -> {}."""
    if value is True:
        return {t: dict(v) for t, v in DEFAULT_COMPUTE.items()}
    if value is None and block:
        out: dict[str, dict[str, float]] = {}
        for t, v in block.items():
            if t not in TYPES:
                raise ValueError(f"optype.compute: unknown type {t!r} (one of {TYPES})")
            bad = [k for k in v if k not in COMPUTE_KEYS]
            if bad:
                raise ValueError(f"optype.compute.{t}: unknown keys {bad} (one of {COMPUTE_KEYS})")
            out[t] = {k: float(x) for k, x in v.items()}
        return out
    return {}


def compute_overrides(table: Mapping[str, Mapping[str, float]], p: Sequence[float] | None,
                      act_floor: float = DEFAULT_ACT_FLOOR) -> tuple[str | None, dict[str, float]]:
    """``(type, overrides)``: the top type and its table entry when its probability is ``>= act_floor``, else
    ``(None, {})``. The overrides only add compute (the curve looks further, the kill think forks more and more
    often): ``kill_save_payouts`` is a floor on today's, ``kill_finder_forks_mult`` >= 1, ``kill_period_s_mult``
    <= 1."""
    if not table or p is None:
        return None, {}
    top = max(range(K), key=lambda i: (float(p[i]), -i))
    t = TYPES[top]
    if float(p[top]) < float(act_floor) or t not in table:
        return None, {}
    e = table[t]
    out: dict[str, float] = {}
    if "kill_save_payouts" in e:
        out["kill_save_payouts"] = float(int(e["kill_save_payouts"]))
    if "kill_finder_forks_mult" in e:
        out["kill_finder_forks_mult"] = max(1.0, float(e["kill_finder_forks_mult"]))
    if "kill_period_s_mult" in e:
        out["kill_period_s_mult"] = min(1.0, max(0.05, float(e["kill_period_s_mult"])))
    return t, out


__all__ = ["BY_TYPE_KEYS", "COMPUTE_KEYS", "DEFAULT_ACT_FLOOR", "DEFAULT_ALPHA", "DEFAULT_COMPUTE", "DEFAULT_FLOOR",
           "TypeView", "TypedOrder", "UNEXPLAINED", "compute_overrides", "compute_table", "family_freqs",
           "family_key", "tables_sha", "typed_ctx", "typed_order", "view_of"]
