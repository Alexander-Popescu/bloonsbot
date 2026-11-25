"""The rush enumeration behind the RUSH table (PLAN_2026-11-07_PRUNE_AND_TABLES §2.3, T2): every rush we could send
now, from the complete dump down, as plain data the OffenceLab forks later.

Rows (:class:`RushSpec`) per **funding tier** (:class:`FundingTiers`: ``L0`` cash, ``L1`` cash + farm sells, ``L1b``
+ bank sells, ``L2:<k>`` + the first k defence sells) and per **family** legal at the round:

* families: the coarse classes RBG, YP (Yellow / Pink), BWZ (Black / White / Zebra), Lead, Rainbow, Ceramic, MOAB, BFB,
  ZOMG (:data:`FAMILIES`), each split by **shape** (``group``: the ``*Group1`` sets, bunched; ``spaced``: the
  ``*Spaced1`` sets) and by the camo / regrow modifiers the catalogue allows at the round (``analysis.sends.catalogue``:
  ``match.sends.quote`` prices, unlock rounds and modifier rounds; MOAB-class sends have no modifier variant). One
  bloonset per (family, shape): the best RBE per $ (then the densest, then the name; the modifier cost multiplier is
  the same for every set, so the choice is the same for every modifier). MOAB-class families enter from their first
  legal round and are never dropped by the budget (owner Q6, 2026-11-07);
* counts: the full count ``floor(F / price)`` and the 3/4 and 1/2 fractions (:data:`FRACTIONS`; a fraction whose count
  equals a larger one's is the same plan and appears once), at most :data:`MAX_SENDS` sends a plan and at most
  :data:`DISPATCH_SPAN_S` of his send queue (a dump above either is scaled to the cap by the lattice: the full count
  is then the cap);
* spacing ``allout`` / ``human`` (:data:`SPACINGS`: the lattice's back-to-back dispatch, and the pros' drawn gaps);
* Bloon Boost ``none`` / ``first`` / ``exit`` (:data:`BOOSTS`) when a use is available (:class:`PowerAvail`: a use
  left; a boost tick before the power is ready is not built), owner Q5;
* the **bait twin** of every unboosted row when his Tower Boost is ready and we hold a Bloon Boost: the same sends,
  unboosted first, our boost after his Tower Boost expires (``bait=True``; the boost is an event-timed step the
  executor fires later, so the plan itself carries no boost tick).

How each shape is built:

* through :func:`~bloonsim.rush.lattice.lattice_for_state` (``cash=F``, ``spacing_options="allout,human"``,
  ``boost_variants=True``, ``horizon_s=0`` so a plan never counts on a payout, ``max_variants=None``, ``max_pairs=0``,
  ``exclude=`` every other bloonset so the lattice is one bloonset with its modifier variants; the other tiers by
  ``Lattice.derive(cash=F)``) and ``plans(fractions=FRACTIONS)``: every ``none`` row on both spacings, the ``first``
  rows on ``allout``, and on ``human`` the ``exit`` rows (pro.json ``powers.boost_timing = "exit"``) or ``first``
  where the exit timing cannot apply;
* directly (the lattice has no such shape): the ``first`` twin of a human ``exit`` row (``Lattice.variant_plans``,
  the lattice's own lead-timed twin), the ``exit`` twin of an ``allout`` row (or of a human row when the lattice's
  timing is ``first``): the unboosted plan with ``burst.exit_boost_tick`` as in ``search.candidates.attack``; the
  bait twins (the unboosted plan, ``bait=True``); and the whole lattice when ``round`` overrides the state's round
  counter (``lattice_for_state`` reads the state's own: a :class:`Lattice` on ``catalogue(state, me, gd, round=)``
  with the same options).

Why not the plain lattice: ``lattice_for_state`` builds the Pareto front of the whole catalogue (a family dominated on
RBE per $, density and speed is dropped: Yellow behind Rainbow) plus variant pairs, so a family's dump is not
guaranteed; the per-bloonset lattice is.

Prune (:func:`prune`): per (tier, family, shape, modifiers, spacing, boost, bait) the three largest counts (the full
count and the two fractions); a plan under :data:`PRO_RUSH_MIN` ($250, the pro rush definition) is dropped unless its
(tier, family, shape, modifiers) group has no plan at or above it (then its full-count rows stay). Budget
(:data:`MAX_SPECS`): round-robin over the (tier, family, shape, modifiers) groups, each group's rows by RBE (then cost,
then the shape order of :data:`_SHAPE_RANK`: plain allout, human + exit boost, the bait twin, ...), every group's best
row before any group's second; at one rank MOAB-class rows first, then the cheaper tier. Output order: funding tier descending (the richest tier first), RBE descending, cost, key.

The live bot does not call this module yet (T5 OffenceLab will). Nothing here reads ``bloonsim.decision``. Cost: one
enumeration fills ``lattice_for_state``'s memo (exact keys, an LRU of 32) with one lattice per bloonset, so in a
process that also runs the kill lattice it evicts those entries (a speed effect only, never a different answer);
measured 0.02-0.14 s per enumeration on the synthetic r13 / r25 boards (two tiers, boost on).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

from bloonsim.analysis._core import TOWER_BOOST, SendOrder, ticks_to_secs
from bloonsim.rush.lattice import Lattice, PowerAvail, RushPlan, first_spawn_ticks, lattice_for_state

if TYPE_CHECKING:
    from bloonsim.analysis.sends import SendVariant
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

SCHEMA = "rush_spec/1"
#: the count fractions of every (tier, family): the full count, 3/4, 1/2
FRACTIONS: tuple[float, ...] = (1.0, 0.75, 0.5)
SPACINGS: tuple[str, ...] = ("allout", "human")
BOOSTS: tuple[str, ...] = ("none", "first", "exit")
#: the pro rush definition: a rush costs at least this much
PRO_RUSH_MIN = 250.0
#: the row budget per state (plan §2.3: 150-400 rows)
MAX_SPECS = 400
#: sends a plan at most (the lattice scales a larger count down to it)
MAX_SENDS = 100
#: seconds of his send queue a plan may hold at most: a bloonset's cap is also ``floor(this / its queue occupancy)``
#: (the waves spawn one after another; a plan the lattice cannot dispatch inside its 180 s window is dropped, so
#: without this a cheap spaced set whose every fraction is above the window vanished: BlueSpaced1 at $12,000)
DISPATCH_SPAN_S = 150.0
#: the lattice's plan cap per bloonset (4 modifier variants x 3 fractions x 2 spacings x 2 boost modes = 48)
_LATTICE_PLANS = 1000

FAMILIES: tuple[str, ...] = ("RBG", "YP", "BWZ", "Lead", "Rainbow", "Ceramic", "MOAB", "BFB", "ZOMG")
FAMILY_OF: dict[str, str] = {"Red": "RBG", "Blue": "RBG", "Green": "RBG", "Yellow": "YP", "Pink": "YP",
                             "Black": "BWZ", "White": "BWZ", "Zebra": "BWZ", "Lead": "Lead", "Rainbow": "Rainbow",
                             "Ceramic": "Ceramic", "MOAB": "MOAB", "BFB": "BFB", "ZOMG": "ZOMG"}
MOAB_FAMILIES: frozenset[str] = frozenset({"MOAB", "BFB", "ZOMG"})
#: the budget's order of one plan's shapes (same sends, same RBE): the plain dump, the pros' boosted shape (human
#: spacing, exit boost), the bait twin, then the rest; so a tight budget keeps every group's full count in its main
#: shapes before any group's second shape
_SHAPE_RANK = {("none", False, "allout"): 0, ("exit", False, "human"): 1, ("none", True, "allout"): 2,
               ("none", False, "human"): 3, ("first", False, "allout"): 4, ("exit", False, "allout"): 5,
               ("first", False, "human"): 6, ("none", True, "human"): 7}


def family_of(bloon: str) -> str:
    """The coarse family of a bloon type (:data:`FAMILY_OF`; an unknown type is its own family)."""
    return FAMILY_OF.get(str(bloon), str(bloon))


def shape_of(bloonset: str) -> str:
    """``group`` (a ``*Group*`` set: bunched) or ``spaced``."""
    return "group" if "Group" in str(bloonset) else "spaced"


def family_key(family: str, shape: str, camo: bool, regrow: bool) -> str:
    """``YP:group+r``: the prune / budget group of a row (with the tier)."""
    return f"{family}:{shape}" + ("+c" if camo else "") + ("+r" if regrow else "")


# ------------------------------------------------------------------------------------------------------------------
# funding
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class FundingTiers:
    """The liquid tiers a rush can be funded from, plain numbers (the ECO table, ``economy.ledger``, will compute them;
    :func:`funding_from_state` is the stand-in). ``L0`` cash; ``L1`` cash + every farm's sell value; ``L1b`` L1 + the
    banks' sell values; ``L2`` (tower id, cumulative amount) per defence sell in the order they would be sold (the
    amount is the whole funding with that sell and every one before it: L1b + their sell values). None = the tier is
    not given."""

    L0: float
    L1: float | None = None
    L1b: float | None = None
    L2: tuple[tuple[int, float], ...] = ()

    def tiers(self) -> list[tuple[str, float]]:
        """(name, amount) ascending: L0, L1, L1b, L2:1, L2:2 ...; a tier that adds no money over the previous kept one
        is left out (its rows would repeat the cheaper tier's)."""
        rows: list[tuple[str, float | None]] = [("L0", self.L0), ("L1", self.L1), ("L1b", self.L1b)]
        rows += [(f"L2:{k + 1}", amt) for k, (_tid, amt) in enumerate(self.L2)]
        out: list[tuple[str, float]] = []
        for name, amt in rows:
            if amt is None or not math.isfinite(float(amt)):
                continue
            if out and float(amt) <= out[-1][1] + 1e-6:
                continue
            if not out and float(amt) < 0:
                continue
            out.append((name, float(amt)))
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"L0": self.L0, "L1": self.L1, "L1b": self.L1b, "L2": [[int(t), float(a)] for t, a in self.L2]}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "FundingTiers":
        return cls(L0=float(d["L0"]), L1=None if d.get("L1") is None else float(d["L1"]),
                   L1b=None if d.get("L1b") is None else float(d["L1b"]),
                   L2=tuple((int(t), float(a)) for t, a in (d.get("L2") or ())))


def funding_from_state(state: "MatchState", me: int, gd: "GameData", *,
                       defence_sells: Sequence[tuple[int, float]] | None = None) -> FundingTiers:
    """L0 / L1 / L1b of ``me`` on ``state`` (``economy.sells.sell_values``: what the engine's sale of every
    BananaFarm, then of every MonkeyBank, pays: the sell value + a bank's balance); ``defence_sells``: (tower id, sell value) of defence towers in the order
    they would be sold (the caller's order, e.g. least coverage loss first; none by default until the ECO / ANSWER
    tables rank them), accumulated on top of L1b."""
    from bloonsim.economy.sells import sell_values

    cash = float(state.players[int(me)].cash)
    farms = sum(v for _tid, v in sell_values(state, gd, int(me), ("BananaFarm",)))
    banks = sum(v for _tid, v in sell_values(state, gd, int(me), ("MonkeyBank",)))
    l1 = cash + float(farms)
    l1b = l1 + float(banks)
    acc = l1b
    l2: list[tuple[int, float]] = []
    for tid, v in defence_sells or ():
        acc += float(v)
        l2.append((int(tid), acc))
    return FundingTiers(L0=cash, L1=l1, L1b=l1b, L2=tuple(l2))


# ------------------------------------------------------------------------------------------------------------------
# the row
# ------------------------------------------------------------------------------------------------------------------

def _plan_to_dict(p: RushPlan) -> dict[str, Any]:
    keys, shares, sp, mode = p.family if p.family else ((), (), p.spacing, p.boost)
    return {"sends": [[so.bloonset, bool(so.camo), bool(so.regrow)] for so in p.sends],
            "purchase_ticks": list(p.purchase_ticks), "wave_starts": list(p.wave_starts),
            "wave_pops": list(p.wave_pops), "first_spawn_tick": int(p.first_spawn_tick),
            "boost_tick": None if p.boost_tick is None else int(p.boost_tick),
            "composition": [[k, int(n)] for k, n in p.composition], "spacing": p.spacing, "boost": p.boost,
            "fraction": float(p.fraction), "level": int(p.level), "cost": float(p.cost), "eco": float(p.eco),
            "rbe": int(p.rbe), "prior": float(p.prior), "tick0": int(p.tick0),
            "family": [list(keys), [float(s) for s in shares], sp, mode], "tags": sorted(p.tags)}


def _plan_from_dict(d: Mapping[str, Any]) -> RushPlan:
    fam = d.get("family") or [[], [], d["spacing"], d["boost"]]
    return RushPlan(sends=tuple(SendOrder(str(b), camo=bool(c), regrow=bool(r)) for b, c, r in d["sends"]),
                    purchase_ticks=tuple(int(t) for t in d["purchase_ticks"]),
                    wave_starts=tuple(int(t) for t in d["wave_starts"]),
                    wave_pops=tuple(int(t) for t in d["wave_pops"]), first_spawn_tick=int(d["first_spawn_tick"]),
                    boost_tick=None if d.get("boost_tick") is None else int(d["boost_tick"]),
                    composition=tuple((str(k), int(n)) for k, n in d["composition"]), spacing=str(d["spacing"]),
                    boost=str(d["boost"]), fraction=float(d["fraction"]), level=int(d["level"]),
                    cost=float(d["cost"]), eco=float(d["eco"]), rbe=int(d["rbe"]), prior=float(d["prior"]),
                    tick0=int(d["tick0"]),
                    family=(tuple(str(k) for k in fam[0]), tuple(float(s) for s in fam[1]), str(fam[2]), str(fam[3])),
                    tags=frozenset(str(t) for t in d.get("tags") or ()))


@dataclass(frozen=True)
class RushSpec:
    """One RUSH table row before its forks: the plan (exact purchase / boost ticks relative to the state's tick) and
    its funding. ``cost`` the plan's price; ``eco_cost`` the income per payout the sends take from us (``-plan.eco``:
    positive for MOAB-class sends that lower the income, negative for sends that raise it); ``rbe`` lives if all leak;
    ``family`` / ``shape`` / ``camo`` / ``regrow`` the group (:func:`family_key`); ``count`` sends; ``fraction`` of
    the tier's full count (1, 0.75, 0.5); ``boost`` none / first / exit; ``bait`` the twin held unboosted until his
    Tower Boost is over (``boost`` is ``none``); ``key`` stable for caching: plan key | tier [| bait]."""

    plan: RushPlan
    funding_tier: str
    funding_amount: float
    cost: float
    eco_cost: float
    rbe: int
    family: str
    count: int
    bloonset: str
    camo: bool
    regrow: bool
    fraction: float
    spacing: str
    boost: str
    bait: bool
    key: str
    bloon: str = ""
    shape: str = ""

    @property
    def family_key(self) -> str:
        return family_key(self.family, self.shape, self.camo, self.regrow)

    @property
    def moab(self) -> bool:
        return self.family in MOAB_FAMILIES

    def to_dict(self) -> dict[str, Any]:
        return {"schema": SCHEMA, "plan": _plan_to_dict(self.plan), "funding_tier": self.funding_tier,
                "funding_amount": float(self.funding_amount), "cost": float(self.cost),
                "eco_cost": float(self.eco_cost), "rbe": int(self.rbe), "family": self.family,
                "count": int(self.count), "bloonset": self.bloonset, "camo": bool(self.camo),
                "regrow": bool(self.regrow), "fraction": float(self.fraction), "spacing": self.spacing,
                "boost": self.boost, "bait": bool(self.bait), "key": self.key, "bloon": self.bloon,
                "shape": self.shape}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "RushSpec":
        if d.get("schema", SCHEMA) != SCHEMA:
            raise ValueError(f"not a {SCHEMA} row: {d.get('schema')!r}")
        return cls(plan=_plan_from_dict(d["plan"]), funding_tier=str(d["funding_tier"]),
                   funding_amount=float(d["funding_amount"]), cost=float(d["cost"]), eco_cost=float(d["eco_cost"]),
                   rbe=int(d["rbe"]), family=str(d["family"]), count=int(d["count"]), bloonset=str(d["bloonset"]),
                   camo=bool(d["camo"]), regrow=bool(d["regrow"]), fraction=float(d["fraction"]),
                   spacing=str(d["spacing"]), boost=str(d["boost"]), bait=bool(d["bait"]), key=str(d["key"]),
                   bloon=str(d.get("bloon", "")), shape=str(d.get("shape", "")))


def spec_key(plan: RushPlan, tier: str, bait: bool) -> str:
    return f"{plan.key}|{tier}" + ("|bait" if bait else "")


def _spec(plan: RushPlan, v: "SendVariant", tier: str, amount: float, bait: bool = False) -> RushSpec:
    return RushSpec(plan=plan, funding_tier=tier, funding_amount=float(amount), cost=float(plan.cost),
                    eco_cost=-float(plan.eco), rbe=int(plan.rbe), family=family_of(v.bloon), count=len(plan.sends),
                    bloonset=v.bloonset, camo=bool(v.camo), regrow=bool(v.regrow), fraction=float(plan.fraction),
                    spacing=str(plan.spacing), boost=str(plan.boost), bait=bool(bait),
                    key=spec_key(plan, tier, bait), bloon=str(v.bloon), shape=shape_of(v.bloonset))


# ------------------------------------------------------------------------------------------------------------------
# the enumeration
# ------------------------------------------------------------------------------------------------------------------

def legal(v: "SendVariant", rnd: int) -> bool:
    """A catalogue variant usable at round ``rnd`` (unlocked, modifiers allowed, priced)."""
    return bool(v.unlocked) and int(v.unlock_round) <= int(rnd) and float(v.cost) > 0


def family_bloonsets(cat: Iterable["SendVariant"], rnd: int) -> dict[tuple[str, str], str]:
    """(family, shape) -> the bloonset of that family and shape with the best RBE per $ (then density, then name)
    among the variants legal at ``rnd``."""
    best: dict[tuple[str, str], "SendVariant"] = {}
    for v in cat:
        if not legal(v, rnd):
            continue
        k = (family_of(v.bloon), shape_of(v.bloonset))
        cur = best.get(k)
        if cur is None or (v.rbe_per_dollar, v.density, v.bloonset) > (cur.rbe_per_dollar, cur.density,
                                                                         cur.bloonset):
            best[k] = v
    return {k: v.bloonset for k, v in sorted(best.items())}


def his_tower_boost_ready(state: "MatchState", him: int, gd: "GameData") -> bool:
    """His Tower Boost is ready now (``match.powers.is_ready``: a use left, off cooldown, no global lock)."""
    from bloonsim.match import powers as mp

    try:
        return bool(mp.is_ready(state, gd, int(him), TOWER_BOOST))
    except (KeyError, AttributeError, IndexError):
        return False


def _exit_twin(p: RushPlan, v: "SendVariant", ready_in: float | None) -> RushPlan | None:
    """The ``exit`` twin of an unboosted single-variant plan: the boost ``burst.exit_boost_tick`` before the anchor
    (the first send) leaves his send queue (its wave start + the wave's first spawn, as the lattice's human path)."""
    from bloonsim.rush.burst import exit_boost_tick

    if ready_in is None or not p.purchase_ticks or not p.wave_starts:
        return None
    spawn = int(p.wave_starts[0]) + first_spawn_ticks(v)
    bt = exit_boost_tick(p.purchase_ticks, 0, spawn)
    if bt is None or ticks_to_secs(int(bt) - int(p.tick0)) + 1e-9 < float(ready_in):
        return None
    keys, shares, sp, _mode = p.family if p.family else ((v.key,), (1.0,), p.spacing, "none")
    return replace(p, boost="exit", boost_tick=int(bt), family=(keys, shares, sp, "exit"))


def _bloonset_lattices(state: "MatchState", me: int, gd: "GameData", bloonset: str, tiers: Sequence[tuple[str, float]],
                       rnd: int, own_round: bool, pw: PowerAvail, modes: tuple[str, ...],
                       cat: Sequence["SendVariant"]) -> list[tuple[str, float, Lattice]]:
    """(tier, amount, lattice) of one bloonset with its modifier variants at every tier."""
    occ = max((ticks_to_secs(int(v.occupancy_ticks)) for v in cat if v.bloonset == bloonset), default=0.0)
    cap = MAX_SENDS if occ <= 0 else max(1, min(MAX_SENDS, int(math.floor(DISPATCH_SPAN_S / occ))))
    kw = dict(horizon_s=0.0, max_variants=None, max_pairs=0, max_sends=cap, boost_modes=modes)
    out: list[tuple[str, float, Lattice]] = []
    top: Lattice | None = None
    for name, amt in tiers:
        if top is None:
            if own_round:
                others = frozenset(d.name for d in gd.sends if d.name != bloonset)
                top = lattice_for_state(state, int(me), gd, cash=float(amt), powers=pw,
                                        spacing_options=",".join(SPACINGS), boost_variants=True, exclude=others,
                                        **kw)  # type: ignore[arg-type]
            else:
                from bloonsim.analysis.sends import sender_view

                view = sender_view(state, int(me), gd, cash=float(amt))
                vs = [v for v in cat if v.bloonset == bloonset]
                top = Lattice(int(rnd), float(amt), view, vs, pw, ",".join(SPACINGS), **kw)  # type: ignore[arg-type]
            lat = top
        else:
            lat = top.derive(cash=float(amt))
        out.append((name, float(amt), lat))
    return out


def _tier_plans(lat: Lattice) -> list[RushPlan]:
    """The lattice's plans at :data:`FRACTIONS` plus the twins it does not build (module docstring)."""
    plans = list(lat.plans(_LATTICE_PLANS, FRACTIONS))
    have = {p.key for p in plans}
    extra: list[RushPlan] = []
    ri = lat.powers.bloon_boost_ready_in
    boosting = "first" in lat.modes
    for p in plans:
        if not boosting:
            break
        if p.boost == "exit":
            # the lattice's own lead-timed twin of an exit plan (``variant_plans``' rows that pass this filter: [perf]
            # ``lead_twins`` builds only those, not the modifier variants the filter drops)
            for q in lat.lead_twins(p):
                if q.boost == "first" and q.composition == p.composition and q.spacing == p.spacing \
                        and q.key not in have:
                    have.add(q.key)
                    extra.append(q)
        elif p.boost == "none":
            v = lat.by_key.get(p.composition[0][0]) if len(p.composition) == 1 else None
            if v is None:
                continue
            k = f"{p.key}|boost:exit"
            if k in have:
                continue
            q = _exit_twin(p, v, ri)
            if q is not None:
                have.add(q.key)
                extra.append(q)
    return plans + extra


def _row_rank(s: RushSpec) -> tuple:
    return (-int(s.rbe), float(s.cost), _SHAPE_RANK.get((s.boost, bool(s.bait), s.spacing), 9), s.key)


def prune(specs: Sequence[RushSpec]) -> list[RushSpec]:
    """The dominance prune (module docstring): per (tier, family key, spacing, boost, bait) the three largest counts;
    then the $250 floor per (tier, family key)."""
    groups: dict[tuple, list[RushSpec]] = {}
    for s in specs:
        groups.setdefault((s.funding_tier, s.family_key, s.spacing, s.boost, s.bait), []).append(s)
    kept: list[RushSpec] = []
    for g in groups.values():
        counts = sorted({s.count for s in g}, reverse=True)[:len(FRACTIONS)]
        kept += [s for s in g if s.count in counts]
    fam: dict[tuple, list[RushSpec]] = {}
    for s in kept:
        fam.setdefault((s.funding_tier, s.family_key), []).append(s)
    out: list[RushSpec] = []
    for g in fam.values():
        big = [s for s in g if float(s.cost) >= PRO_RUSH_MIN - 1e-6]
        if big:
            out += big
        else:  # the family's only plans are below a pro rush: its full count stays
            top = max(s.count for s in g)
            out += [s for s in g if s.count == top]
    return out


def apply_budget(specs: Sequence[RushSpec], tier_rank: Mapping[str, int], max_specs: int = MAX_SPECS
                 ) -> list[RushSpec]:
    """At most ``max_specs`` rows: round-robin over the (tier, family key) groups (each group's rows by
    :func:`_row_rank`: RBE first), every group's i-th row before any group's (i+1)-th; at one rank the MOAB-class rows
    first, then the cheaper tier (rows without sells), then RBE. Returned in the output order."""
    groups: dict[tuple, list[RushSpec]] = {}
    for s in specs:
        groups.setdefault((s.funding_tier, s.family_key), []).append(s)
    ranked: list[tuple[tuple, RushSpec]] = []
    for g in groups.values():
        g.sort(key=_row_rank)
        for i, s in enumerate(g):
            ranked.append(((i, not s.moab, tier_rank.get(s.funding_tier, 0), -int(s.rbe), s.key), s))
    ranked.sort(key=lambda x: x[0])
    keep = [s for _r, s in ranked[:max(0, int(max_specs))]]
    return order_specs(keep, tier_rank)


def order_specs(specs: Iterable[RushSpec], tier_rank: Mapping[str, int]) -> list[RushSpec]:
    """Funding tier descending, RBE descending, cost, key."""
    return sorted(specs, key=lambda s: (-tier_rank.get(s.funding_tier, 0), -int(s.rbe), float(s.cost), s.key))


def enumerate_rushes(state: "MatchState", me: int, gd: "GameData", funding: FundingTiers, *, round: int | None = None,
                     his_boost_ready: bool | None = None, powers: PowerAvail | None = None,
                     max_specs: int = MAX_SPECS) -> list[RushSpec]:  # noqa: A002
    """Every rush ``me`` could send at ``state`` (module docstring): per funding tier, per family legal at the round
    (``round``: the sender's round counter by default), the full count and the 3/4, 1/2 fractions, spacing allout /
    human, Bloon Boost none / first / exit when a use is available (``powers``: default
    ``PowerAvail.from_state(state, me, gd, variants=True)``), the bait twins when his Tower Boost is ready
    (``his_boost_ready``: default from his tracker); pruned, budgeted to ``max_specs`` and ordered (tier descending,
    RBE descending). Deterministic: the same input gives the same rows in the same order."""
    from bloonsim.analysis.sends import catalogue
    from bloonsim.rush.lattice import catalogue_cached

    me = int(me)
    own = int(state.sides[me].round.round)
    rnd = own if round is None else int(round)
    own_round = rnd == own
    cat = catalogue_cached(state, me, gd) if own_round else catalogue(state, me, gd, round=rnd)
    pw = powers if powers is not None else PowerAvail.from_state(state, me, gd, variants=True)
    boost_ok = pw.bloon_boost_ready_in is not None
    if his_boost_ready is None:
        his_boost_ready = his_tower_boost_ready(state, 1 - me, gd)
    tiers = funding.tiers()
    if not tiers:
        return []
    tier_rank = {name: i for i, (name, _a) in enumerate(tiers)}
    modes = ("none", "first") if boost_ok else ("none",)
    by_key = {v.key: v for v in cat}
    specs: list[RushSpec] = []
    for (_fam, _shape), bloonset in family_bloonsets(cat, rnd).items():
        for tier, amt, lat in _bloonset_lattices(state, me, gd, bloonset, tiers, rnd, own_round, pw, modes, cat):
            for p in _tier_plans(lat):
                if len(p.composition) != 1:
                    continue
                v = by_key.get(p.composition[0][0]) or lat.by_key.get(p.composition[0][0])
                if v is None or float(p.cost) > float(amt) + 1e-6:
                    continue
                if p.boost not in BOOSTS or p.spacing not in SPACINGS:
                    continue
                specs.append(_spec(p, v, tier, amt))
                if p.boost == "none" and his_boost_ready and boost_ok:
                    specs.append(_spec(p, v, tier, amt, bait=True))
    seen: dict[str, RushSpec] = {}
    for s in specs:
        seen.setdefault(s.key, s)
    return apply_budget(prune(list(seen.values())), tier_rank, max_specs)


def enumeration_budget(specs: Sequence[RushSpec]) -> dict[str, Any]:
    """Counts for the report: total, per tier, per family, per tier and family key, boosted, bait, MOAB-class, the
    cost range per tier."""
    by_tier: dict[str, int] = {}
    by_family: dict[str, int] = {}
    by_tier_family: dict[str, dict[str, int]] = {}
    cost: dict[str, list[float]] = {}
    for s in specs:
        by_tier[s.funding_tier] = by_tier.get(s.funding_tier, 0) + 1
        by_family[s.family] = by_family.get(s.family, 0) + 1
        tf = by_tier_family.setdefault(s.funding_tier, {})
        tf[s.family_key] = tf.get(s.family_key, 0) + 1
        c = cost.setdefault(s.funding_tier, [math.inf, -math.inf])
        c[0], c[1] = min(c[0], float(s.cost)), max(c[1], float(s.cost))
    return {"total": len(specs), "max_specs": MAX_SPECS, "by_tier": dict(sorted(by_tier.items())),
            "by_family": dict(sorted(by_family.items())),
            "by_tier_family": {t: dict(sorted(d.items())) for t, d in sorted(by_tier_family.items())},
            "boosted": sum(1 for s in specs if s.boost != "none"), "bait": sum(1 for s in specs if s.bait),
            "moab_class": sum(1 for s in specs if s.moab),
            "cost_range": {t: [round(a, 1), round(b, 1)] for t, (a, b) in sorted(cost.items())}}


__all__ = ["BOOSTS", "FAMILIES", "FRACTIONS", "FundingTiers", "MAX_SENDS", "MAX_SPECS", "PRO_RUSH_MIN", "RushSpec",
           "SPACINGS", "apply_budget", "enumerate_rushes", "enumeration_budget", "family_bloonsets", "family_key",
           "family_of", "funding_from_state", "his_tower_boost_ready", "order_specs", "prune", "shape_of", "spec_key"]
