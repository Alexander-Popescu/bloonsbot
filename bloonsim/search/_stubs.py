"""Stand-ins for the W3 / W8 modules the search codes against (docs/SPEC.md §2.2, §2.6), used only while those
packages are absent from this branch (``bloonsim/search/opponent_api.py`` picks the real ones first).

TODO(W3): delete the opponent half once ``bloonsim/opponent/`` (types, belief, policy, sends) is merged.
TODO(W8): delete :class:`TxStub` once ``bloonsim/live/transaction.py`` is merged.

The stubs keep the SPEC signatures and the plainest semantics: one ``no_reaction`` defender type (latency 3.4 s, the
pro p50), a belief that never moves, no defender policy (``make_policy`` -> None: the fork runs his side without a
reaction), and ``affordable_rushes`` = the rush lattice's plans of the sender at ``cash_hi`` ordered by RBE.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from bloonsim.trace.dataset_tables import FAMILIES, ROUND_BUCKETS

ROUND_BANDS = ROUND_BUCKETS
THREAT_CLASSES = FAMILIES

#: z-scores of the latency quantiles the evaluator asks for (normal quantile function at a few points)
_Z = {0.05: -1.645, 0.1: -1.2816, 0.25: -0.6745, 0.5: 0.0, 0.75: 0.6745, 0.9: 1.2816, 0.95: 1.645}


def _z(q: float) -> float:
    """The standard normal quantile (Acklam's rational approximation; exact table points first)."""
    q = min(max(float(q), 1e-6), 1 - 1e-6)
    for k, v in _Z.items():
        if abs(q - k) < 1e-12:
            return v
    a = (-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02, 1.383577518672690e02,
         -3.066479806614716e01, 2.506628277459239e00)
    b = (-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02, 6.680131188771972e01,
         -1.328068155288572e01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00, -2.549732539343734e00,
         4.374664141464968e00, 2.938163982698783e00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00)
    if q < 0.02425:
        t = math.sqrt(-2 * math.log(q))
        return (((((c[0] * t + c[1]) * t + c[2]) * t + c[3]) * t + c[4]) * t + c[5]) / \
            ((((d[0] * t + d[1]) * t + d[2]) * t + d[3]) * t + 1)
    if q > 1 - 0.02425:
        return -_z(1 - q)
    t = q - 0.5
    r = t * t
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * t / \
        (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


@dataclass(frozen=True)
class Latency:
    mu: float
    sigma: float
    n: int = 0


#: the pro reaction p25 / 50 / 75 = 1.2 / 3.4 / 7.5 s (PLAN §1) as a log-normal of ticks
_PRO_LATENCY = Latency(mu=math.log(3.4 * 60.0), sigma=(math.log(7.5) - math.log(1.2)) / (2 * 0.6745), n=0)


@dataclass(frozen=True)
class DefenderType:
    name: str
    prior: float = 1.0
    latency: dict = field(default_factory=dict)
    spend_fraction: Latency = Latency(mu=math.log(0.5), sigma=0.5)
    family: tuple = ("upgrade",)
    sells: bool = False
    boosts: bool = False
    abilities: bool = False
    spikes: bool = False

    def _lat(self, band: int, cls: str | None) -> Latency:
        lo, hi = ROUND_BANDS[max(0, min(int(band), len(ROUND_BANDS) - 1))]
        for k in (f"{lo}-{hi}|{cls}", "*"):
            if k in self.latency:
                return self.latency[k]
        return _PRO_LATENCY

    def latency_q(self, band: int, cls: str | None, q: float) -> int:
        lat = self._lat(band, cls)
        return int(round(math.exp(lat.mu + lat.sigma * _z(q))))

    def latency_draw(self, band: int, cls: str | None, u: float) -> int:
        return self.latency_q(band, cls, u)


def load_types(path: Any = None) -> tuple[DefenderType, ...]:
    return (DefenderType("no_reaction", 1.0), DefenderType("self", 0.0, sells=True, abilities=True, boosts=True))


@dataclass(frozen=True)
class ObservedEvent:
    tick: int
    kind: str
    family: str | None = None
    delay_ticks: int | None = None
    spend: float | None = None
    round: int = 0


class Belief:
    """A belief that never moves (the stub of ``opponent.belief.Belief``)."""

    def __init__(self, types: tuple[DefenderType, ...] = (), *, prior: dict[str, float] | None = None) -> None:
        names = [t.name for t in types if t.name != "self"] or ["no_reaction"]
        self.p = dict(prior) if prior else {n: 1.0 / len(names) for n in names}
        self.n_events = 0
        self.last: ObservedEvent | None = None

    def update(self, ev: ObservedEvent) -> None:
        self.n_events += 1
        self.last = ev

    def support(self) -> tuple[tuple[str, float], ...]:
        rows = sorted(((k, float(v)) for k, v in self.p.items() if float(v) >= 0.05), key=lambda kv: (-kv[1], kv[0]))
        rows = rows[:3]
        tot = sum(v for _, v in rows) or 1.0
        return tuple((k, v / tot) for k, v in rows)

    def row(self, tick: int) -> dict:
        return {"tick": int(tick), "p": dict(self.p), "n_events": int(self.n_events),
                "last": None if self.last is None else vars(self.last)}


def make_policy(dtype: Any, state: Any, side: int, gd: Any, **kw: Any) -> Any:
    """No defender script in the stub: the fork runs the side without a reaction."""
    return None


def affordable_rushes(obs: Any, state: Any, gd: Any, *, him: int, cash_hi: float, income: float,
                      boost_ready: bool, horizon_s: float = 6.0, max_plans: int = 6) -> list[Any]:
    """The rush lattice of ``him`` (the sender) at ``cash_hi``: ``.plans()`` ordered by RBE, at most ``max_plans``
    (no send-model templates in the stub)."""
    from bloonsim.decision.rushes import lattice_for_state

    try:
        lat = lattice_for_state(state, int(him), gd, cash=float(cash_hi), income=float(income),
                                spacing_options="human", boost_variants=bool(boost_ready))
        plans = list(lat.plans(max_plans=64))
    except Exception:  # noqa: BLE001 - no lattice for this position: no rush
        return []
    plans = [p for p in plans if float(p.cost) <= float(cash_hi) + 1e-6]
    plans.sort(key=lambda p: (-float(p.rbe), float(p.cost), str(p.key)))
    return plans[: int(max_plans)]


# ---- W8 -----------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class TxStub:
    """The shape of ``live.transaction.Transaction`` the root hands on (steps = (offset ticks, action))."""

    id: str
    token: str
    decision_tick: int
    steps: tuple
    source: str
    cancel_on: tuple[str, ...] = ("p1_flip", "p3_flip")
