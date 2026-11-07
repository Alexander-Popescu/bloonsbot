"""Defender types (SPEC §2.2 ``types.py``): a type is a few parameters fitted on the pro rush rows (:mod:`.fit`):
his reaction latency (log-normal of ticks per round band x threat class, pooled back-off), the fraction of (cash +
sellable value) he spends on a rush, the response families he prefers, and whether he sells, boosts, uses
abilities, places spikes. :class:`~.policy.OpponentPolicy` plays one inside a fork; :class:`~.belief.Belief` is a
categorical over them."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from statistics import NormalDist
from typing import Any, Mapping

from bloonsim.trace import dataset_tables

ROUND_BANDS = dataset_tables.ROUND_BUCKETS          # ((1,5),(6,10),(11,15),(16,20),(21,25),(26,30),(31,999))
THREAT_CLASSES = dataset_tables.FAMILIES
FAMILY_PREFS = ("upgrade", "new_tower", "sell_farm", "ability", "boost", "spikes", "none")
TYPES_PATH = Path(__file__).with_name("defender_types.json")
SEND_MODEL_PATH = Path(__file__).with_name("send_model.json")
SCHEMA = "defender_types/1"
_N01 = NormalDist()
_EPS = 1e-6


def band_of(round_: int | None) -> int:
    """The index into :data:`ROUND_BANDS` of a round (rounds below 1 -> band 0)."""
    r = int(round_ or 1)
    for i, (lo, hi) in enumerate(ROUND_BANDS):
        if lo <= r <= hi:
            return i
    return 0


def band_key(band: int) -> str:
    lo, hi = ROUND_BANDS[max(0, min(len(ROUND_BANDS) - 1, int(band)))]
    return f"{lo}-{hi}"


@dataclass(frozen=True)
class Latency:
    """A log-normal: ``q(p) = exp(mu + sigma * z_p)`` (ticks for a latency, a share for a spend fraction)."""

    mu: float
    sigma: float
    n: int

    def q(self, p: float) -> float:
        p = min(1.0 - _EPS, max(_EPS, float(p)))
        return math.exp(self.mu + max(1e-3, self.sigma) * _N01.inv_cdf(p))

    def cdf(self, x: float) -> float:
        if x <= 0:
            return 0.0
        return _N01.cdf((math.log(x) - self.mu) / max(1e-3, self.sigma))

    def pdf(self, x: float) -> float:
        """Density per unit of x (ticks); x <= 0 is read as one tick."""
        x = max(1.0, float(x))
        s = max(1e-3, self.sigma)
        z = (math.log(x) - self.mu) / s
        return math.exp(-0.5 * z * z) / (x * s * math.sqrt(2.0 * math.pi))

    @classmethod
    def fit(cls, xs: list[float] | tuple[float, ...], *, floor: float = 1.0) -> "Latency | None":
        v = [math.log(max(floor, float(x))) for x in xs]
        if not v:
            return None
        mu = sum(v) / len(v)
        var = sum((a - mu) ** 2 for a in v) / max(1, len(v) - 1)
        return cls(mu=round(mu, 6), sigma=round(max(0.05, math.sqrt(var)), 6), n=len(v))

    def to_dict(self) -> dict[str, Any]:
        return {"mu": self.mu, "sigma": self.sigma, "n": self.n}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Latency":
        return cls(mu=float(d["mu"]), sigma=float(d["sigma"]), n=int(d.get("n", 0)))


@dataclass(frozen=True)
class DefenderType:
    name: str                                          # "upgrades_in_place" | "new_tower_panic" | "sell_farms" | "ability_first" | "boost_first" | "no_reaction" | "self" | ...
    prior: float                                       # per-arena prior weight (sums to 1 over types)
    latency: dict[str, Latency]                        # key f"{band_lo}-{band_hi}|{threat class}" | "*"
    spend_fraction: Latency                            # log-normal on (0,1] of (cash + sellable) spent; clipped
    family: tuple[str, ...]                            # FAMILY_PREFS in preference order
    sells: bool
    boosts: bool
    abilities: bool
    spikes: bool
    #: the cluster centroid in raw feature units (logged / reported; not used by the policy)
    centroid: dict[str, float] = field(default_factory=dict, compare=False)
    #: [overkill MODEL] bursts after the first while the rush is on (the members' p50 purchase clusters - 1) and the
    #: ticks between bursts (their p50 gap); 0: one burst (the W3 script)
    rebursts: int = 0
    reburst_ticks: int = 0
    #: [overkill MODEL] tiers a new tower bought in the window gets (the members' p50 upgrades per placed tower; 0:
    #: placed bare)
    new_tiers: int = 0
    #: [overkill MODEL] uses the defensive track / tower powers (Pineapples, Lightning, Acid, ...) beside the spikes
    powers: bool = False
    #: 2026-11-07 (arena_20261107T021257Z, owner: "doesn't predict opponent tower boost as rush defence"): the rush RBE
    #: at or above which this type fires a Tower Boost it holds (the q25 RBE of its members' boosted rushes); None:
    #: never (``boosts``: at once, whatever the RBE)
    boost_rbe: float | None = None

    def latency_of(self, band: int, cls: str | None) -> Latency:
        """The cell for (band, class): exact, else the band pooled over classes, else the class pooled over bands,
        else the type's overall ``"*"``."""
        bk = band_key(band)
        for k in (f"{bk}|{cls}" if cls else None, f"{bk}|*", f"*|{cls}" if cls else None, "*"):
            if k is not None and k in self.latency:
                return self.latency[k]
        return next(iter(self.latency.values())) if self.latency else Latency(math.log(200.0), 1.0, 0)

    def latency_q(self, band: int, cls: str | None, q: float) -> int:
        return max(1, int(round(self.latency_of(band, cls).q(q))))

    def latency_draw(self, band: int, cls: str | None, u: float) -> int:     # u in [0,1) from rng.Stream.random()
        return self.latency_q(band, cls, u)

    def spend_draw(self, u: float) -> float:
        """A spend fraction in [0, 1] (0 for a type that never spends)."""
        if self.family[:1] == ("none",):
            return 0.0
        return max(0.0, min(1.0, self.spend_fraction.q(u)))

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "prior": self.prior,
                "latency": {k: v.to_dict() for k, v in sorted(self.latency.items())},
                "spend_fraction": self.spend_fraction.to_dict(), "family": list(self.family),
                "sells": self.sells, "boosts": self.boosts, "abilities": self.abilities, "spikes": self.spikes,
                "centroid": dict(self.centroid), "rebursts": self.rebursts, "reburst_ticks": self.reburst_ticks,
                "new_tiers": self.new_tiers, "powers": self.powers, "boost_rbe": self.boost_rbe}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "DefenderType":
        return cls(name=str(d["name"]), prior=float(d["prior"]),
                   latency={str(k): Latency.from_dict(v) for k, v in d["latency"].items()},
                   spend_fraction=Latency.from_dict(d["spend_fraction"]), family=tuple(d["family"]),
                   sells=bool(d["sells"]), boosts=bool(d["boosts"]), abilities=bool(d["abilities"]),
                   spikes=bool(d["spikes"]), centroid={str(k): float(v) for k, v in (d.get("centroid") or {}).items()},
                   rebursts=int(d.get("rebursts", 0) or 0), reburst_ticks=int(d.get("reburst_ticks", 0) or 0),
                   new_tiers=int(d.get("new_tiers", 0) or 0), powers=bool(d.get("powers", False)),
                   boost_rbe=None if d.get("boost_rbe") is None else float(d["boost_rbe"]))

    def fires_boost(self, rush_rbe: float) -> bool:
        """Whether this type fires a held Tower Boost at a rush of ``rush_rbe``."""
        import os

        if os.environ.get("BTDB_NO_BOOST_RBE"):  # attribution switch: the thresholds off (the pre-2026-11-07 model)
            return bool(self.boosts)
        return bool(self.boosts) or (self.boost_rbe is not None and float(rush_rbe) >= float(self.boost_rbe))


@dataclass(frozen=True)
class Menu:            # precomputed on the belief state at construction: the actions a script may take, plain data
    """The actions a defender script may take, precomputed on the belief state (:func:`.policy.menu_for`); plain
    data (engine ``Action`` dataclasses only), so a policy holding it pickles without a MatchState / GameData.
    Re-exported by :mod:`.policy` (SPEC §2.2 names it there)."""

    upgrades: tuple[tuple[int, float, Any], ...] = ()   # (covers-leak rank, price, UpgradeTower) dearest-covering first
    new_towers: tuple[tuple[float, Any], ...] = ()      # (price, PlaceTower at the pro spot of the loadout type)
    sells: tuple[tuple[float, Any], ...] = ()           # (sell value, SellTower) plantations first, never x-3+ banks
    abilities: tuple[Any, ...] = ()
    boost: Any | None = None
    spikes: Any | None = None
    other_powers: tuple[Any, ...] = ()
    #: [overkill MODEL] per new-tower type: ((price, path), ...) of its next tiers from 0-0 (dearest legal native
    #: path per step), the chain a new tower gets once it stands (its id read from the view)
    new_chains: tuple[tuple[str, tuple[tuple[float, int], ...]], ...] = ()
    #: the side's tower ids at the menu's state (a new tower = an id not here)
    base_ids: frozenset[int] = frozenset()

    @property
    def sellable(self) -> float:
        return float(sum(v for v, _ in self.sells))


def load_file(path: str | Path | None = None) -> dict[str, Any]:
    p = Path(path) if path is not None else TYPES_PATH
    d = json.loads(p.read_text(encoding="utf-8"))
    if d.get("schema") != SCHEMA:
        raise ValueError(f"{p}: not a {SCHEMA} file")
    return d


def load_types(path: str | Path | None = TYPES_PATH) -> tuple[DefenderType, ...]:      # bloonsim/opponent/defender_types.json
    return tuple(DefenderType.from_dict(t) for t in load_file(path)["types"])


def room_prior(types: tuple[DefenderType, ...], room: str | None, path: str | Path | None = None
               ) -> dict[str, float]:
    """The prior over ``types`` for an arena room (``defender_types.json`` ``priors[room]``, case-insensitive
    substring match on the room name, e.g. "ZOMG" or "BFB"); the types' own priors when the room is unknown."""
    base = {t.name: float(t.prior) for t in types}
    if not room:
        return base
    try:
        rooms = load_file(path).get("priors") or {}
    except (OSError, ValueError):
        return base
    want = str(room).lower()
    for k, v in sorted(rooms.items()):
        if k.lower() in want or want in k.lower():
            p = {n: float(v.get(n, 0.0)) for n in base}
            s = sum(p.values())
            return {n: x / s for n, x in p.items()} if s > 0 else base
    return base
