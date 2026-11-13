"""Every rush a player can afford right now, as exact, plain-data send plans (the kill finder's and the
vulnerability finder's candidate set).

:func:`enumerate_sends` builds a bounded, coarse-to-fine lattice of send compositions for one sender:

* **variants**: the send catalogue (``analysis.sends.catalogue``: bloonset x camo x regrow, priced and gated by the
  engine's own ``match.sends.quote``), restricted to the bloonsets unlocked at the calendar round, then to the
  Pareto front (``analysis.sends.dominant_variants``: RBE per $, RBE per queue second, speed, threat tags) reduced to
  ``max_variants``;
* **compositions**: homogeneous (one variant) and pairs of variants whose threat tags complement each other (one
  has a tag the other lacks: camo + lead, regrow + ceramic ...), the pair's cash split ``PAIR_SHARES``; purchase
  order = the composition order (first variant's sends, then the second's);
* **counts**: from a fraction of the cash available (cash now + the payouts inside ``horizon_s``) per level,
  ``FRACTIONS`` = 1, 3/4, 1/2, 1/3, 1/5 (level 0 = everything we have, the strongest plan of the composition); a
  plan is capped at ``max_sends`` sends;
* **spacing** (:class:`SpacingOption`): ``allout`` (each send at the first tick the 5-slot queue and the cash allow,
  back to back), ``spaced:G`` (at least G seconds between purchases), ``delay:D`` (start D seconds from now, then
  all-out). Purchase ticks are exact (:func:`dispatch`, the dispatch model of ``analysis.sends.plan_dispatch``:
  receiver queue mirror, network latency, float32 payout ticks, the eco each purchase applies at once) plus the gap
  and the delay;
* **Bloon Boost** (the sender's offensive power in Boosts Only): ``none``, ``first`` (fired with the first
  purchase) or ``mid`` (with the middle purchase, so the 12 s window covers the second half of a long rush), only
  when the power has a use left and is off cooldown by then (:class:`PowerAvail`).

[dec-powers] Options of :func:`lattice_for_state` (the pro behaviour's, ``SearchPlayer._own_lattice_kw``; absent =
the rules above): ``boost_variants`` (the sender's Bloon Boost whatever its name, :func:`bloon_boost_power`: E10
match 4's BloonPower_ImprovedBoost, invisible before, so no boosted plan was ever built; its readiness includes the
rules' global power lock), ``order="pro"`` (a pair with a MOAB-class variant buys it first: the pros' order), the
``human`` spacing (each gap drawn from the pros' send-to-send gaps, ``rush.burst``; the boost a drawn lead before
the first send), ``board_camo`` (no camo variant against a board whose every popping tower sees camo:
:func:`board_camo_detection`). :meth:`Lattice.variant_plans` gives a plan's boost / regrow / camo variants on the same
cash (the kill finder's near-kill step); :meth:`RushPlan.burst` the plan's schedule as data.

Ordering (the cheap prior, :func:`order_plans`): level (coarse before fine: full-cash plans first); within a level
round-robin over threat tag sets, then over compositions; then the prior score (RBE per $ x speed x sqrt(RBE),
boosted plans first; the ``plan_prior`` hook of :mod:`bloonsim.behaviour.spec`: ``Lattice(prior=)`` /
``lattice_for_state(prior=)`` take a behaviour's ``PlanPrior`` and the default is this formula), RBE, cost and key;
``max_plans`` truncates the ordered list. The coverage floor (level, tag sets, compositions) is not the prior's:
a behaviour reorders inside it, the lattice stays complete up to ``max_plans``. The bound before the
truncation is ``V x F x S x B`` homogeneous plus ``P x |PAIR_SHARES| x F x S x B`` pair plans (V variants, P pairs,
F fractions, S spacings, B boost modes): the defaults (V = 8, P = 8, F = 5, S = 2, B <= 3) give at most
240 + 720 = 960 before ``max_plans`` (default 256) and duplicate removal.

The same API serves the opponent's side: pass the opponent's catalogue, a :class:`~bloonsim.analysis.sends.SenderView`
built with the belief's cash/income (``sender_view(state, opp, cash=..., income=...)``) and the opponent's powers;
:func:`enumerate_for_state` does that from a state.
"""

from __future__ import annotations

import math
import os
from bisect import bisect_left
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Iterable, Sequence

from bloonsim.analysis import _core as acore
from bloonsim.analysis._core import BLOON_BOOST, SendOrder, secs_to_ticks, ticks_to_secs
from bloonsim.analysis.sends import Rush, SendVariant, SenderView, dominant_variants, runtime_ticks
from bloonsim.constants import DT, SEND_QUEUE_SIZE
from bloonsim.behaviour.spec import PlanPrior
from bloonsim.rush.burst import boost_cfg as _boost_cfg
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

#: cash fractions per lattice level (coarse to fine): level 0 spends everything available
FRACTIONS: tuple[float, ...] = (1.0, 0.75, 0.5, 1.0 / 3.0, 0.2)
#: cash split of a two-variant composition (share of the first variant)
PAIR_SHARES: tuple[float, ...] = (0.5, 0.75, 0.25)
BOOST_MODES: tuple[str, ...] = ("none", "first", "mid")
#: seconds of payouts precomputed for the dispatcher (a plan that is not bought by then is dropped)
DISPATCH_WINDOW_S = 180.0
#: the MOAB-class bloon types of :meth:`Lattice.minimal_plans` (one send each, with and without Bloon Boost)
MINIMAL_BLOONS: tuple[str, ...] = ("MOAB", "BFB", "ZOMG")

#: [T3 lattice width] the families the wide kill lattice always carries (``Lattice(wide=True)``), whatever the Pareto
#: front's reduction keeps: (name, bloon, camo, regrow). E10 match 6 t17834 ($3,803, round 17): the 8-variant front
#: held CeramicSpaced1+c+r and LeadSpaced1+c+r only, so no regrow ceramic, regrow rainbow or camo lead plan was ever
#: forked before a near-kill (overhaul plan §1 (d), T3; doc removed 2026-11-06)
WIDE_FAMILIES: tuple[tuple[str, str, bool, bool], ...] = (
    ("regrow_zebra", "Zebra", False, True),
    ("regrow_rainbow", "Rainbow", False, True),
    ("regrow_ceramic", "Ceramic", False, True),
    ("camo_lead", "Lead", True, False),
)
#: [T3] the regrow families a MOAB-class send is paired with (``moab_regrow``), dearest bloon first
WIDE_MOAB_PARTNERS: tuple[str, ...] = ("regrow_ceramic", "regrow_rainbow", "regrow_zebra")
#: [T3] the wide kill think's fork budget (80 forks / 3 s per decision: the pool was 17 % busy in match 6)
WIDE_FORKS = 80


def plan_families(plan: "RushPlan", by_key: dict[str, SendVariant]) -> frozenset[str]:
    """[T3] The :data:`WIDE_FAMILIES` names ``plan`` belongs to (one of its variants is that bloon with exactly those
    modifiers), plus ``moab_regrow`` (a MOAB-class variant and a regrow variant together), ``moab`` (any MOAB-class
    variant) and ``single`` (one variant)."""
    vs = [by_key.get(k) for k, _ in plan.composition]
    out: set[str] = set()
    for v in vs:
        if v is None:
            continue
        for name, bloon, camo, regrow in WIDE_FAMILIES:
            if v.bloon == bloon and v.camo == camo and v.regrow == regrow:
                out.add(name)
        if v.moab:
            out.add("moab")
    if "moab" in out and any(v is not None and v.regrow for v in vs):
        out.add("moab_regrow")
    if len(vs) == 1:
        out.add("single")
    return frozenset(out)


def wide_variants(vs: Sequence[SendVariant]) -> tuple[dict[str, SendVariant], SendVariant | None]:
    """[T3] The best variant of each :data:`WIDE_FAMILIES` family among ``vs`` (the round's usable catalogue): the
    most RBE per $, then the densest, then the key; and the cheapest MOAB-class plain variant (on a price tie the
    shortest queue occupancy), None when no MOAB-class send is unlocked."""
    fam: dict[str, SendVariant] = {}
    for name, bloon, camo, regrow in WIDE_FAMILIES:
        c = [v for v in vs if v.bloon == bloon and v.camo == camo and v.regrow == regrow]
        if c:
            fam[name] = max(c, key=lambda v: (v.rbe_per_dollar, v.density, v.key))
    moabs = [v for v in vs if v.moab and not v.camo and not v.regrow]
    moab = min(moabs, key=lambda v: (v.cost, v.occupancy_ticks, v.key)) if moabs else None
    return fam, moab


def big_first(plans: Sequence["RushPlan"]) -> list["RushPlan"]:
    """[T3] The wide kill search's order: first stage, the dearest plan of every composition (its variants, shares,
    spacing; the most sends the cash pays) in the cheap order (:func:`order_plans`: round-robin over the tag sets);
    second stage, every other plan in the cheap order. Duplicate keys keep the first."""
    seen: dict[str, RushPlan] = {}
    for p in plans:
        seen.setdefault(p.key, p)
    uniq = list(seen.values())
    best: dict[tuple, RushPlan] = {}
    for p in uniq:
        fk = (tuple(k for k, _ in p.composition), p.family[1:2], p.spacing)
        cur = best.get(fk)
        if cur is None or (p.cost, p.boost != "none", -p.level) > (cur.cost, cur.boost != "none", -cur.level):
            best[fk] = p
    head = order_plans(list(best.values()))
    took = {p.key for p in head}
    return head + order_plans([p for p in uniq if p.key not in took])


# ------------------------------------------------------------------------------------------------------------------
# options
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class SpacingOption:
    """How the sends of a plan are spread: ``start_delay_s`` before the first purchase, at least ``gap_s`` between
    purchases (0 = as soon as the queue and the cash allow)."""

    name: str
    start_delay_s: float = 0.0
    gap_s: float = 0.0
    #: [dec-powers] ``human``: each gap drawn from the pros' send-to-send gaps (``rush.burst``: the same set
    #: again / a set change), the Bloon Boost ``lead`` ticks before the first send; a seeded draw per composition
    human: bool = False

    @classmethod
    def parse(cls, spec: str) -> "SpacingOption":
        """``allout`` | ``spaced:G`` | ``delay:D`` | ``human``."""
        s = spec.strip()
        if s in ("allout", "burst", ""):
            return cls("allout")
        if s == "human":
            return cls("human", human=True)
        kind, _, val = s.partition(":")
        x = float(val)
        if kind == "spaced":
            return cls(f"spaced:{x:g}", gap_s=x)
        if kind == "delay":
            return cls(f"delay:{x:g}", start_delay_s=x)
        raise ValueError(f"unknown spacing option {spec!r} (allout | spaced:G | delay:D)")


def parse_spacings(spec: str | Iterable[str | SpacingOption]) -> tuple[SpacingOption, ...]:
    items = spec.split(",") if isinstance(spec, str) else list(spec)
    out = [x if isinstance(x, SpacingOption) else SpacingOption.parse(x) for x in items]
    return tuple(dict.fromkeys(out))


DEFAULT_SPACINGS: tuple[SpacingOption, ...] = (SpacingOption("allout"), SpacingOption("spaced:2", gap_s=2.0))


#: [dec-powers] the speed-boost Bloon powers a sender fires with a rush, in preference order (Boosts Only's
#: BloonPower_Boost first; E10 match 4's loadout had BloonPower_ImprovedBoost, x1.4 for 12 s, and the lattice, the
#: kill fork and the kill order all named BloonPower_Boost: no boosted plan was ever built, no boost ever fired)
BOOST_POWERS: tuple[str, ...] = (BLOON_BOOST, "BloonPower_ImprovedBoost")


def _is_boost_power(gd: "GameData", name: str) -> bool:
    """A Bloon power fired on the opponent whose weapon speeds the sent bloons (``ApplyBloonSpawnModifier`` with a
    ``SpeedMultiplier`` above 1): Bloon Boost and its variants."""
    if name in BOOST_POWERS:
        return True
    pd = gd.powers.get(name)
    if pd is None or pd.category != "Bloon" or pd.targeting_side != "Opponent":
        return False
    from bloonsim.match.powers import power_weapon

    w = power_weapon(gd, pd)
    return any(t.type == "ApplyBloonSpawnModifier" and float(t.params.get("SpeedMultiplier", 1.0) or 1.0) > 1.0
               for t in (w.tasks if w is not None else ()))


def bloon_boost_power(state: "MatchState", player: int, gd: "GameData") -> str | None:
    """[dec-powers] The Bloon Boost power of ``player``'s loadout (its trackers): the first of :data:`BOOST_POWERS`,
    else any boost-like Bloon power (:func:`_is_boost_power`); None when the loadout has none."""
    names = [t.power for t in state.players[player].powers]
    for n in BOOST_POWERS:
        if n in names:
            return n
    for n in names:
        if _is_boost_power(gd, n):
            return n
    return None


def boost_power_of_names(names: Iterable[str], gd: "GameData | None" = None) -> str | None:
    """:func:`bloon_boost_power` over power names (an Observation's ``PowerView`` list)."""
    names = list(names)
    for n in BOOST_POWERS:
        if n in names:
            return n
    if gd is not None:
        for n in names:
            if _is_boost_power(gd, n):
                return n
    return None


@dataclass(frozen=True, slots=True)
class PowerAvail:
    """The sender's offensive powers: seconds until its Bloon Boost (``power``: BloonPower_Boost or a variant,
    :func:`bloon_boost_power`) is ready (0 = now), None = no use left / not in the loadout."""

    bloon_boost_ready_in: float | None = None
    power: str = BLOON_BOOST

    @classmethod
    def from_state(cls, state: "MatchState", player: int, gd: "GameData", *, variants: bool = False
                   ) -> "PowerAvail":
        """From the trackers: the cooldown left. ``variants`` [dec-powers]: the loadout's boost power whatever its
        name (:func:`bloon_boost_power`: BloonPower_ImprovedBoost ...) and the rules' global power lock too (Arena:
        4 s after any power use, ``PlayerState.global_power_lock``; 0 in Boosts Only); False = BloonPower_Boost and its
        cooldown only (the rule before: a loadout with a variant has no boosted plan)."""
        from bloonsim.match import powers as mp

        name = bloon_boost_power(state, player, gd) if variants else (
            BLOON_BOOST if mp.tracker(state, player, BLOON_BOOST) is not None else None)
        if name is None:
            return cls(None)
        t = mp.tracker(state, player, name)
        if t is None or t.uses >= t.max_uses:
            return cls(None, name)
        cd = float(mp.cooldown_of(state, gd, player, name))
        lock = max(0.0, float(getattr(state.players[player], "global_power_lock", 0.0) or 0.0)) if variants else 0.0
        return cls(max(0.0, cd - float(t.elapsed), lock), name)


# ------------------------------------------------------------------------------------------------------------------
# the plan
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class RushPlan:
    """One candidate rush, exact to the tick, relative to the state it was planned on (``tick0``)."""

    sends: tuple[SendOrder, ...]
    purchase_ticks: tuple[int, ...]  # absolute APPLY_ACTIONS tick of each purchase
    wave_starts: tuple[int, ...]  # absolute tick each wave becomes the receiver's queue head (starts spawning)
    wave_pops: tuple[int, ...]  # absolute tick each wave has spawned its last bloon
    first_spawn_tick: int  # absolute tick the first rush bloon spawns (model)
    boost_tick: int | None  # absolute tick of the Bloon Boost activation (None = no boost)
    composition: tuple[tuple[str, int], ...]  # (variant key, count) in purchase order
    spacing: str
    boost: str  # "none" | "first" | "mid" | "exit" (after the anchor send, before its spawn: burst.exit_boost_tick)
    fraction: float
    level: int
    cost: float
    eco: float
    rbe: int
    prior: float
    tick0: int
    family: tuple = field(default=(), compare=False)  # (variant keys, shares, spacing, boost): scaled siblings
    tags: frozenset[str] = field(default_factory=frozenset, compare=False)

    @property
    def key(self) -> str:
        comp = "+".join(f"{n}x{k}" for k, n in self.composition)
        out = f"{comp}|{self.spacing}"
        if self.boost != "none":
            out += f"|boost:{self.boost}"
        return out

    @property
    def n_sends(self) -> int:
        return len(self.sends)

    @property
    def last_pop_tick(self) -> int:
        return max(self.wave_pops) if self.wave_pops else self.tick0

    @property
    def rush(self) -> Rush:
        """The plan as an ``analysis.sends.Rush`` (start, per-send not-before times, boost flag) for the analysis
        layer's horizon helpers and ``run_fork``."""
        nb = tuple(ticks_to_secs(t - self.tick0) for t in self.purchase_ticks)
        return Rush(sends=self.sends, start_s=nb[0] if nb else 0.0, not_before_s=nb, boost=self.boost != "none",
                    label=self.key)

    def offsets(self) -> tuple[int, ...]:
        """Purchase ticks relative to the first purchase (the order executor's schedule)."""
        if not self.purchase_ticks:
            return ()
        t0 = self.purchase_ticks[0]
        return tuple(t - t0 for t in self.purchase_ticks)

    def burst(self, power: str = BLOON_BOOST) -> tuple[tuple[int, str, str], ...]:
        """[dec-powers] The plan's burst as data, in issue order: ``(offset ticks from the burst's first input, kind,
        name)``, kind ``power`` (the Bloon Boost ``power``, before the send it is fired with) or ``send`` (the
        bloonset with its modifiers: the catalogue key, e.g. ``ZebraSpaced1+c``). The offsets are the ticks the kill
        fork used (``purchase_ticks`` / ``boost_tick``): what the live executor paces the inputs by."""
        ev = [(int(t), 1, "send", so.bloonset + ("+c" if so.camo else "") + ("+r" if so.regrow else ""))
              for so, t in zip(self.sends, self.purchase_ticks)]
        if self.boost_tick is not None:
            ev.append((int(self.boost_tick), 0, "power", str(power)))
        ev.sort(key=lambda e: (e[0], e[1]))
        if not ev:
            return ()
        t0 = ev[0][0]
        return tuple((t - t0, kind, name) for t, _o, kind, name in ev)

    def boost_index(self) -> int | None:
        """Index of the purchase the boost is fired with, just before it (None = no boost); the number of purchases
        for a boost after the last one ([boost-exit]: the sends first, then the boost at its own tick)."""
        if self.boost_tick is None:
            return None
        for i, t in enumerate(self.purchase_ticks):
            if t >= self.boost_tick:
                return i
        return len(self.purchase_ticks)

    def counts_le(self, other: "RushPlan") -> bool:
        """Same variants in the same order and every count <= the other's."""
        if len(self.composition) != len(other.composition):
            return False
        return all(a[0] == b[0] and a[1] <= b[1] for a, b in zip(self.composition, other.composition))


# ------------------------------------------------------------------------------------------------------------------
# exact dispatch
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Dispatch:
    purchase_ticks: tuple[int, ...]
    wave_starts: tuple[int, ...]
    wave_pops: tuple[int, ...]
    complete: bool
    cash_after: float
    income_after: float


def payouts(view: SenderView, window_s: float = DISPATCH_WINDOW_S) -> tuple[int, ...]:
    """Payout ticks of the sender in ``[view.tick, view.tick + window)`` (float32 income timer)."""
    from bloonsim.analysis.eco import payout_ticks

    return tuple(payout_ticks(view.income_timer, view.tick, view.tick + secs_to_ticks(window_s), period=view.period))


def dispatch(view: SenderView, sends: Sequence[SendVariant], *, start_tick: int | None = None, gap_ticks: int = 0,
             pays: Sequence[int] | None = None, gaps: Sequence[int] | None = None) -> Dispatch:
    """Purchase ticks of ``sends`` in order: each at the first tick ``>= start_tick`` (and ``>= previous purchase
    + gap_ticks``) where the receiver's queue (the sender's mirror: waves still spawning on the purchase's arrival
    tick) has a free slot and the cash covers it. ``analysis.sends.plan_dispatch`` plus the gap; payouts at tick p
    are spendable from p + 1; each purchase applies its eco at once (clamped income). ``gaps`` [dec-powers]: the
    minimum gap before each send after the first (one per send, the ``human`` spacing), instead of ``gap_ticks``.

    [perf] The pop ticks are non-decreasing (``sender_view`` builds the queue in order, each purchase pops after the
    previous one), so the waves still spawning on an arrival tick are a suffix found by bisection; a view whose pops
    are not sorted takes the linear count (:func:`_dispatch_linear`, the reference)."""
    pops0 = view.queue_pops
    if not acore.FAST_PATHS or any(pops0[k] > pops0[k + 1] for k in range(len(pops0) - 1)):
        return _dispatch_linear(view, sends, start_tick=start_tick, gap_ticks=gap_ticks, pays=pays, gaps=gaps)
    pays = payouts(view) if pays is None else pays
    end = pays[-1] + 1 if pays else view.tick + secs_to_ticks(DISPATCH_WINDOW_S)
    t = view.tick if start_tick is None else max(view.tick, int(start_tick))
    pi = 0
    npays = len(pays)
    cash, income, mult = view.cash, view.income, view.income_multiplier
    pops = list(pops0)
    bought: list[int] = []
    starts: list[int] = []
    ends: list[int] = []
    lat = view.latency_ticks
    mn, mx = view.min_income, view.max_income
    i, n = 0, len(sends)
    # [perf] the minimum gap before send j (j >= 1) as a list lookup instead of a closure call: gl[j] = int(gaps[j - 1])
    # (the same values; read only for 1 <= j < n, as the closure was)
    gl = None if gaps is None else [0, *(int(g) for g in gaps)]

    def gap(j: int) -> int:  # the minimum gap before send j (j >= 1)
        return gl[j] if gl is not None else gap_ticks

    while i < n and t <= end:
        while pi < npays and pays[pi] < t:
            cash += income * mult
            pi += 1
        arrive = t + lat
        first = bisect_left(pops, arrive)  # pops[first:] are still spawning on the arrival tick
        room = SEND_QUEUE_SIZE - (len(pops) - first)
        while (i < n and room > 0 and sends[i].cost <= cash
               and (not bought or (g := (gl[i] if gl is not None else gap_ticks)) <= 0 or t >= bought[-1] + g)):
            v = sends[i]
            cash -= v.cost
            income = max(income + v.eco, mn)  # SenderView.clamp, inlined
            if mx > 0:
                income = min(income, mx)
            start = max(arrive, (pops[-1] + 1) if pops else arrive)  # G4: into an empty queue on the arrival tick
            pop = start + v.occupancy_ticks - 1
            pops.append(pop)
            bought.append(t)
            starts.append(start)
            ends.append(pop)
            room -= 1
            i += 1
        if i == n:
            break
        nxt = [t + 1]
        if room <= 0:
            nxt.append(pops[bisect_left(pops, arrive)] + 1 - lat)
        if bought:
            g = gap(i)
            if g > 0 and t < bought[-1] + g:
                nxt.append(bought[-1] + g)
        if sends[i].cost > cash:
            if pi >= npays:
                break
            nxt.append(pays[pi] + 1)
        t = max(nxt)  # every blocking condition is monotone: none can hold before its own earliest tick
    return Dispatch(purchase_ticks=tuple(bought), wave_starts=tuple(starts), wave_pops=tuple(ends),
                    complete=(i == n), cash_after=cash, income_after=income)


def _dispatch_linear(view: SenderView, sends: Sequence[SendVariant], *, start_tick: int | None = None,
                     gap_ticks: int = 0, pays: Sequence[int] | None = None,
                     gaps: Sequence[int] | None = None) -> Dispatch:
    """:func:`dispatch` with a linear count of the waves still spawning (any order of the view's pops)."""

    def gap(j: int) -> int:
        return int(gaps[j - 1]) if gaps is not None else gap_ticks

    pays = payouts(view) if pays is None else pays
    end = pays[-1] + 1 if pays else view.tick + secs_to_ticks(DISPATCH_WINDOW_S)
    t = view.tick if start_tick is None else max(view.tick, int(start_tick))
    pi = 0
    cash, income, mult = view.cash, view.income, view.income_multiplier
    pops = list(view.queue_pops)
    bought: list[int] = []
    starts: list[int] = []
    ends: list[int] = []
    lat = view.latency_ticks
    i, n = 0, len(sends)
    while i < n and t <= end:
        while pi < len(pays) and pays[pi] < t:
            cash += income * mult
            pi += 1
        arrive = t + lat
        room = SEND_QUEUE_SIZE - sum(1 for p in pops if p >= arrive)
        while (i < n and room > 0 and sends[i].cost <= cash
               and (not bought or gap(i) <= 0 or t >= bought[-1] + gap(i))):
            v = sends[i]
            cash -= v.cost
            income = view.clamp(income + v.eco)
            start = max(arrive, (pops[-1] + 1) if pops else arrive)  # G4: into an empty queue on the arrival tick
            pop = start + v.occupancy_ticks - 1
            pops.append(pop)
            bought.append(t)
            starts.append(start)
            ends.append(pop)
            room -= 1
            i += 1
        if i == n:
            break
        nxt = [t + 1]
        if room <= 0:
            nxt.append(min(p for p in pops if p >= arrive) + 1 - lat)
        if bought and gap(i) > 0 and t < bought[-1] + gap(i):
            nxt.append(bought[-1] + gap(i))
        if sends[i].cost > cash:
            if pi >= len(pays):
                break
            nxt.append(pays[pi] + 1)
        t = max(nxt)  # every blocking condition is monotone: none can hold before its own earliest tick
    return Dispatch(purchase_ticks=tuple(bought), wave_starts=tuple(starts), wave_pops=tuple(ends),
                    complete=(i == n), cash_after=cash, income_after=income)


_FIRST_SPAWN: dict[tuple[int, float], int] = {}


def first_spawn_ticks(v: SendVariant) -> int:
    """Ticks from a fresh wave becoming head to its first spawn (``spawning.tick_wave``: timer from -Interval,
    [p-wave]).
    [perf] A pure function of (quantity, interval): memoised (one float32 recurrence per distinct wave shape)."""
    k = (int(v.quantity), float(v.interval))
    out = _FIRST_SPAWN.get(k)
    if out is None:
        iv = f32(v.interval)
        step = f32(f32(float(v.quantity) * iv) / float(v.quantity)) if v.quantity > 0 else f32(0.0)
        out = _FIRST_SPAWN[k] = runtime_ticks(step, f32(-iv), 1)
    return out


# ------------------------------------------------------------------------------------------------------------------
# the lattice
# ------------------------------------------------------------------------------------------------------------------

def cash_available(view: SenderView, horizon_s: float, pays: Sequence[int]) -> float:
    """Cash now plus the payouts inside ``horizon_s`` at the current income (the eco of the rush's own sends is
    not counted: a lower bound)."""
    hz = view.tick + secs_to_ticks(horizon_s)
    k = sum(1 for p in pays if p < hz)
    return float(view.cash) + k * float(view.income) * float(view.income_multiplier)


#: the cheap prior's parameters as of main (``behaviour.PlanPrior``: RBE/$ x (1 + speed_w (speed - 1)) x sqrt(RBE),
#: x boost_mult when boosted); a behaviour passes its own through ``Lattice(prior=)`` (the ``plan_prior`` hook)
DEFAULT_PRIOR = PlanPrior()


def _score(vs: Sequence[tuple[SendVariant, int]], boost: str) -> float:
    return DEFAULT_PRIOR.score(vs, boost)


def _pairs(front: Sequence[SendVariant], max_pairs: int) -> list[tuple[SendVariant, SendVariant]]:
    """Variant pairs with complementary threat tags (each has a tag the other lacks, or one adds MOAB/camo/lead
    pressure the other does not), best RBE per $ first."""
    out = []
    for i, a in enumerate(front):
        for b in front[i + 1:]:
            if a.bloonset == b.bloonset:
                continue
            if a.tags == b.tags:
                continue
            out.append((a, b) if a.rbe_per_dollar >= b.rbe_per_dollar else (b, a))
    out.sort(key=lambda p: (-(p[0].rbe_per_dollar + p[1].rbe_per_dollar), p[0].key, p[1].key))
    return out[:max(0, max_pairs)]


def order_plans(plans: Sequence[RushPlan]) -> list[RushPlan]:
    """The cheap-prior order: by level (coarse first); within a level round-robin over the threat tag sets
    (camo, regrow, lead, ceramic, MOAB-class ... : the best plan of every tag set before any tag set's second, so
    a board without camo detection meets a camo plan early even when camo sends have a poor RBE per $), inside a
    tag set round-robin over compositions (boost and spacing variants of one composition do not crowd out the
    others), then prior score, RBE, cost, key."""
    if not acore.FAST_PATHS:
        return _order_plans_ref(plans)
    # [perf] each plan's key once (``RushPlan.key`` is a property built from the composition on every read)
    keyed = [(p.key, p) for p in plans]
    by_comp: dict[tuple, list[tuple[str, RushPlan]]] = {}
    for kp in keyed:
        p = kp[1]
        by_comp.setdefault((p.level, p.composition), []).append(kp)
    crank: dict[str, int] = {}
    for g in by_comp.values():
        g.sort(key=lambda kp: (-kp[1].prior, -kp[1].rbe, kp[1].cost, kp[0]))
        for i, kp in enumerate(g):
            crank[kp[0]] = i
    by_tags: dict[tuple, list[tuple[str, RushPlan]]] = {}
    tag_keys: dict[frozenset, tuple] = {}
    for kp in keyed:
        p = kp[1]
        tk = tag_keys.get(p.tags)
        if tk is None:
            tk = tag_keys[p.tags] = tuple(sorted(p.tags))
        by_tags.setdefault((p.level, tk), []).append(kp)
    trank: dict[str, int] = {}
    for g in by_tags.values():
        g.sort(key=lambda kp: (crank[kp[0]], -kp[1].prior, -kp[1].rbe, kp[1].cost, kp[0]))
        for i, kp in enumerate(g):
            trank[kp[0]] = i
    keyed.sort(key=lambda kp: (kp[1].level, trank[kp[0]], -kp[1].prior, -kp[1].rbe, kp[1].cost, kp[0]))
    return [p for _, p in keyed]


def _order_plans_ref(plans: Sequence[RushPlan]) -> list[RushPlan]:
    """:func:`order_plans` without the key cache (the reference)."""
    by_comp: dict[tuple, list[RushPlan]] = {}
    for p in plans:
        by_comp.setdefault((p.level, p.composition), []).append(p)
    crank: dict[str, int] = {}
    for g in by_comp.values():
        g.sort(key=lambda p: (-p.prior, -p.rbe, p.cost, p.key))
        for i, p in enumerate(g):
            crank[p.key] = i
    by_tags: dict[tuple, list[RushPlan]] = {}
    for p in plans:
        by_tags.setdefault((p.level, tuple(sorted(p.tags))), []).append(p)
    trank: dict[str, int] = {}
    for g in by_tags.values():
        g.sort(key=lambda p: (crank[p.key], -p.prior, -p.rbe, p.cost, p.key))
        for i, p in enumerate(g):
            trank[p.key] = i
    return sorted(plans, key=lambda p: (p.level, trank[p.key], -p.prior, -p.rbe, p.cost, p.key))


def enumerate_sends(round: int, cash: float, eco_state: SenderView, unlocked: Sequence[SendVariant],
                    powers: PowerAvail | None = None,
                    spacing_options: Sequence[SpacingOption | str] | str = DEFAULT_SPACINGS,
                    max_plans: int = 256, *, horizon_s: float = 2.0, max_variants: int = 8, max_pairs: int = 8,
                    max_sends: int = 40, fractions: Sequence[float] = FRACTIONS,
                    boost_modes: Sequence[str] = BOOST_MODES) -> list[RushPlan]:
    """Every affordable send plan at calendar round ``round`` for a sender with ``cash`` (overrides
    ``eco_state.cash``) and the economy/queue snapshot ``eco_state`` (``analysis.sends.sender_view``), over the
    catalogue ``unlocked`` (variants whose bloonset unlocks after ``round`` or that are not usable are skipped),
    ordered by the cheap prior and truncated to ``max_plans``. See the module docstring for the lattice."""
    return Lattice(round, cash, eco_state, unlocked, powers, spacing_options, horizon_s=horizon_s,
                   max_variants=max_variants, max_pairs=max_pairs, max_sends=max_sends,
                   boost_modes=boost_modes).plans(max_plans, fractions)


#: [perf] the cash-independent part of a lattice per (catalogue, round, max_variants, max_pairs): the Pareto front,
#: the variants by key and the compositions (only for an immutable catalogue: a tuple, e.g. :func:`catalogue_cached`'s)
_STATIC: "OrderedDict[tuple, tuple]" = OrderedDict()
#: [perf] 64 -> 256: ``rush.enumerate`` files one entry per (side, bloonset) filtered catalogue (up to 18 a side)
_STATIC_SIZE = 256


#: [dec-powers] the purchase order of a two-variant composition: "lattice" (the better RBE per $ first: the rule
#: before) or "pro" (a MOAB-class variant first: the pros' order of a mixed rush, ``rush.burst``: 83 of 92 mixed
#: pro rushes start with the MOAB-class send; E10 match 4's kill order sent its 8 Zebras before the MOAB)
ORDERS: tuple[str, ...] = ("lattice", "pro")


def _static_part(unlocked: Sequence[SendVariant], rnd: int, max_variants: int | None, max_pairs: int,
                 order: str = "lattice", wide: bool = False
                 ) -> tuple[list[SendVariant], dict[str, SendVariant], list[tuple[tuple[SendVariant, ...],
                                                                                 tuple[float, ...]]]]:
    """(front, by_key, compositions) of :class:`Lattice` for the catalogue ``unlocked`` at round ``rnd``: what the
    lattice builds before it looks at the cash. Cached for a tuple catalogue (the entry holds the tuple, so its id
    cannot be reused while cached); the cached objects themselves are returned (read-only by every reader: the
    lattice, its derived lattices and the cross-decision plan cache, which keys on the compositions' identity).
    ``order`` (:data:`ORDERS`): the purchase order of the pair compositions. ``wide`` [T3]: after the front's
    compositions, one homogeneous composition per :data:`WIDE_FAMILIES` variant the front lacks and the MOAB + regrow
    pairs (the cheapest MOAB-class send first, then a regrow ceramic / rainbow / zebra, :data:`PAIR_SHARES`)."""
    if order not in ORDERS:
        raise ValueError(f"order {order!r} (one of {ORDERS})")
    key = ((id(unlocked), int(rnd), max_variants, int(max_pairs)) + ((order,) if order != "lattice" else ())
           + (("wide",) if wide else ())
           if type(unlocked) is tuple and acore.FAST_PATHS else None)
    hit = _STATIC.get(key) if key is not None else None
    if hit is not None and hit[0] is unlocked:
        _STATIC.move_to_end(key)
        _, front, by_key, comps = hit
        return front, by_key, comps
    vs = [v for v in unlocked if v.unlocked and v.unlock_round <= int(rnd) and v.cost > 0]
    front = list(dominant_variants(vs, max_variants)) if vs else []
    by_key = {v.key: v for v in vs}
    comps: list[tuple[tuple[SendVariant, ...], tuple[float, ...]]] = [((v,), (1.0,)) for v in front]
    for a, b in _pairs(front, max_pairs):
        if order == "pro" and b.moab and not a.moab:
            a, b = b, a  # the MOAB-class send first (its share is the first share)
        for s in PAIR_SHARES:
            comps.append(((a, b), (s, 1.0 - s)))
    if wide and vs:
        fam, moab = wide_variants(vs)
        have = {v.key for v in front}
        for v in fam.values():
            if v.key not in have:
                comps.append(((v,), (1.0,)))
                have.add(v.key)
        if moab is not None:
            if moab.key not in have:
                comps.append(((moab,), (1.0,)))
            for name in WIDE_MOAB_PARTNERS:
                rg = fam.get(name)
                if rg is None:
                    continue
                for s in PAIR_SHARES:
                    comps.append(((moab, rg), (s, 1.0 - s)))
    if key is not None:
        entry = (unlocked, tuple(front), by_key, tuple(comps))
        _STATIC[key] = entry
        while len(_STATIC) > _STATIC_SIZE:
            _STATIC.popitem(last=False)
        return entry[1], entry[2], entry[3]
    return front, by_key, comps


class Lattice:
    """The plan generator behind :func:`enumerate_sends`, kept per decision so the kill finder can ask for finer
    plans later (:meth:`siblings`: the same composition, spacing and boost with fewer sends)."""

    #: [dec-rush] the bloonsets left out of the catalogue (``lattice_for_state(exclude=)``; a derived lattice keeps them)
    excluded: frozenset = frozenset()
    #: [dec-powers] the ``lattice_for_state`` options ``board_camo`` / ``boost_variants`` it was built with
    board_camo: bool = False
    boost_variants: bool = False
    #: [T3] built with the WIDE_FAMILIES compositions
    wide: bool = False
    #: [boost-exit] set while :meth:`variant_plans` builds an exit plan's lead-timed twin
    _force_first: bool = False

    def __init__(self, round: int, cash: float, eco_state: SenderView, unlocked: Sequence[SendVariant],
                 powers: PowerAvail | None = None,
                 spacing_options: Sequence[SpacingOption | str] | str = DEFAULT_SPACINGS, *, horizon_s: float = 2.0,
                 max_variants: int = 8, max_pairs: int = 8, max_sends: int = 40,
                 boost_modes: Sequence[str] = BOOST_MODES, prior: PlanPrior | None = None,
                 order: str = "lattice", wide: bool = False) -> None:
        from dataclasses import replace as dc_replace

        self.view = view = dc_replace(eco_state, cash=float(cash))
        self.order = str(order)  # [dec-powers] the pair compositions' purchase order (:data:`ORDERS`)
        self.wide = bool(wide)  # [T3] the WIDE_FAMILIES compositions (``_static_part(wide=)``)
        #: the ``plan_prior`` hook (``behaviour.PlanPrior``): what ``RushPlan.prior`` is and so what
        #: :func:`order_plans` sorts by under the coverage floor; None = the formula of main
        self.prior = prior if prior is not None else DEFAULT_PRIOR
        self.powers = powers or PowerAvail()
        self.spacings = parse_spacings(spacing_options)
        self.max_sends = int(max_sends)
        self.front, self.by_key, self.comps = _static_part(unlocked, int(round), max_variants, max_pairs,
                                                           self.order, self.wide)
        self.pays = payouts(view)
        self.avail = cash_available(view, horizon_s, self.pays)
        modes = [m for m in boost_modes if m in BOOST_MODES]
        if self.powers.bloon_boost_ready_in is None:
            modes = [m for m in modes if m == "none"]
        self.modes = modes
        #: (max_plans, fractions) -> the ordered plans (the lattice is immutable once built: a second ask is a copy)
        self._plans_memo: dict[tuple, list[RushPlan]] = {}
        # the construction arguments (:meth:`derive` rebuilds from them on the reference paths) and the memo key
        # :func:`lattice_for_state` filed this lattice under (None: not memoised)
        self.horizon_s = float(horizon_s)
        self._args = (int(round), unlocked, max_variants, max_pairs, tuple(boost_modes))
        self._memo_key: tuple | None = None
        # the plan cache's guards, set by ``_build`` during ``plans`` (the dearest attempted plan: above the cash on
        # hand a purchase may wait for a payout; a dispatch that ran into the window's end)
        self._max_cost = 0.0
        self._incomplete = False
        self._boost_excl = float("-inf")  # the largest relative boost tick (s) the readiness excluded
        self._boost_incl = float("inf")  # the smallest it included

    def derive(self, *, cash: float | None = None, horizon_s: float | None = None) -> "Lattice":
        """The lattice of the same sender view (tick, income, income timer, the receiver's queue), catalogue, round,
        powers, spacings and options with another ``cash`` and / or ``horizon_s``: exactly what ``Lattice(...)``
        builds for those arguments (the kill gate's second horizon, the kill curve's levels; act-fast §3), without
        the sender view, the catalogue lookup and the static part again. Only ``cash_available`` depends on the
        horizon and the view's cash enters only ``view.cash`` and ``avail``; the payout ticks, the Pareto front, the
        compositions and the boost modes are shared (read-only). A derived lattice is filed in the memo under the key
        a ``lattice_for_state`` call with those arguments would use, when this one was memoised."""
        from dataclasses import replace as dc_replace

        c = float(self.view.cash if cash is None else cash)
        h = float(self.horizon_s if horizon_s is None else horizon_s)
        if c == self.view.cash and h == self.horizon_s:
            return self
        rnd, unlocked, max_variants, max_pairs, boost_modes = self._args
        if not acore.FAST_PATHS:
            lat = Lattice(rnd, c, self.view, unlocked, self.powers, self.spacings, horizon_s=h,
                          max_variants=max_variants, max_pairs=max_pairs, max_sends=self.max_sends,
                          boost_modes=boost_modes, prior=self.prior, order=self.order, wide=self.wide)
            lat.excluded = self.excluded
            lat.board_camo, lat.boost_variants = self.board_camo, self.boost_variants
            return lat
        lat = Lattice.__new__(Lattice)
        lat.excluded = self.excluded
        lat.order = self.order
        lat.wide = self.wide
        lat.board_camo, lat.boost_variants = self.board_camo, self.boost_variants
        lat.view = self.view if c == self.view.cash else dc_replace(self.view, cash=c)
        lat.prior = self.prior  # the plan_prior hook (act-behaviour): the same ordering
        lat.powers, lat.spacings, lat.max_sends = self.powers, self.spacings, self.max_sends
        lat.front, lat.by_key, lat.comps = self.front, self.by_key, self.comps
        lat.pays = self.pays
        lat.avail = cash_available(lat.view, h, self.pays)
        lat.modes = self.modes
        lat._plans_memo = {}
        lat.horizon_s = h
        lat._args = self._args
        lat._memo_key = None
        lat._max_cost, lat._incomplete = 0.0, False
        lat._boost_excl, lat._boost_incl = float("-inf"), float("inf")
        LATTICE_STATS["derived"] += 1
        key = self._memo_key
        if key is not None:
            ck, _, krnd, pw, sps, opts, bcfg = key
            opts = tuple(sorted({**dict(opts), "horizon_s": h}.items()))
            lat._memo_key = (ck, lat.view, krnd, pw, sps, opts, bcfg)
            gd_hit = _LATTICES.get(key)
            if gd_hit is not None and lat._memo_key not in _LATTICES:
                _remember(lat._memo_key, gd_hit[0], lat)
        return lat

    def widened(self, *, max_sends: int | None = None) -> "Lattice":
        """[T3] The same lattice (sender view, catalogue as filtered, round, powers, spacings, prior, order, flags)
        with the :data:`WIDE_FAMILIES` compositions (``wide=True``); ``self`` when it already is one and the send cap
        is unchanged. Pure: no memo entry."""
        ms = self.max_sends if max_sends is None else int(max_sends)
        if self.wide and ms == self.max_sends:
            return self
        rnd, unlocked, max_variants, max_pairs, boost_modes = self._args
        lat = Lattice(rnd, self.view.cash, self.view, unlocked, self.powers, self.spacings, horizon_s=self.horizon_s,
                      max_variants=max_variants, max_pairs=max_pairs, max_sends=ms, boost_modes=boost_modes,
                      prior=self.prior, order=self.order, wide=True)
        lat.excluded = self.excluded
        lat.board_camo, lat.boost_variants = self.board_camo, self.boost_variants
        return lat

    def families(self, plans: Sequence[RushPlan]) -> dict[str, int]:
        """[T3] Plans per :func:`plan_families` name (reporting, the width test)."""
        out: dict[str, int] = {}
        for p in plans:
            for f in plan_families(p, self.by_key):
                out[f] = out.get(f, 0) + 1
        return dict(sorted(out.items()))

    def _build(self, comp: Sequence[SendVariant], counts: Sequence[int], shares: tuple[float, ...],
               frac: float, level: int, spacings: Sequence[tuple[int, SpacingOption]],
               modes: Sequence[str], skip: "dict[str, RushPlan] | None" = None) -> list[RushPlan]:
        """The plans of one composition and count vector, one per spacing and boost mode whose dispatch completes.
        ``skip``: keys already taken (:meth:`plans` keeps the first plan of a key): those plans are not built, and a
        spacing whose every plan is taken is not dispatched. [perf] The fields that do not depend on the spacing or
        the boost mode are computed once (the same expressions, so the same values)."""
        if any(sp.human for _, sp in spacings):
            # [dec-powers] the pros' gaps (``human``): its own build; the other spacings as before
            out = []
            rest = [(i, sp) for i, sp in spacings if not sp.human]
            for i, sp in spacings:
                if sp.human:
                    out.extend(self._build_human(comp, counts, shares, frac, level, i, sp, modes, skip))
            if rest:
                out.extend(self._build(comp, counts, shares, frac, level, rest, modes, skip))
            return out
        if not acore.FAST_PATHS:
            return self._build_ref(comp, counts, shares, frac, level, spacings, modes)
        nb = _native_build() if NATIVE_LATTICE else None
        if nb is not None:
            # [live-cpp-lattice] the same plans and guard writes in C++ (bloonsim/cpp/full/fs_lattice.cpp); None = an
            # input it does not reproduce exactly (a prior with a score function, a non-int count ...): the code below
            out = nb(self, comp, counts, shares, frac, level, spacings, modes, skip)
            if out is not None:
                return out
        view, powers = self.view, self.powers
        seq = [v for v, c in zip(comp, counts) for _ in range(c)]
        pairs = list(zip(comp, counts))
        comp_key = "+".join(f"{n}x{k}" for k, n in ((v.key, c) for v, c in pairs))  # RushPlan.key's prefix
        total = sum(v.cost * c for v, c in pairs)
        if total > self._max_cost:
            self._max_cost = total  # the plan cache's guard: above the cash on hand a purchase may wait for a payout
        out = []
        common: dict | None = None
        for sp_i, sp in spacings:
            keys = {mode: f"{comp_key}|{sp.name}" + (f"|boost:{mode}" if mode != "none" else "") for mode in modes}
            if skip is not None and all(k in skip for k in keys.values()):
                continue
            start = view.tick + secs_to_ticks(sp.start_delay_s)
            d = dispatch(view, seq, start_tick=start, gap_ticks=secs_to_ticks(sp.gap_s), pays=self.pays)
            if not d.complete:
                self._incomplete = True  # ran into the dispatch window's end (the plan cache's guard)
                continue
            first = d.wave_starts[0] + first_spawn_ticks(seq[0]) if d.wave_starts else view.tick
            for mode in modes:
                if skip is not None and keys[mode] in skip:
                    continue
                bt = None
                if mode == "first":
                    bt = d.purchase_ticks[0]
                elif mode == "mid":
                    bt = d.purchase_ticks[len(seq) // 2]
                    if bt == d.purchase_ticks[0]:
                        continue  # the same plan as "first"
                if bt is not None and powers.bloon_boost_ready_in is not None:
                    rel = ticks_to_secs(bt - view.tick)
                    if rel + 1e-9 < powers.bloon_boost_ready_in:
                        if rel > self._boost_excl:
                            self._boost_excl = rel  # the plan cache's guard: excluded by the readiness
                        continue
                    if rel < self._boost_incl:
                        self._boost_incl = rel  # included by it
                if common is None:
                    prior = self.prior
                    score = prior.score(pairs, "none")
                    common = dict(sends=tuple(v.order for v in seq), composition=tuple((v.key, c) for v, c in pairs),
                                  cost=sum(v.cost * c for v, c in pairs), eco=sum(v.eco * c for v, c in pairs),
                                  rbe=sum(v.rbe * c for v, c in pairs), tick0=view.tick,
                                  tags=frozenset().union(*(v.tags for v in comp)), score=score,
                                  boosted=prior.score(pairs, "first"), comp_keys=tuple(v.key for v in comp))
                c = common
                out.append(RushPlan(
                    sends=c["sends"], purchase_ticks=d.purchase_ticks, wave_starts=d.wave_starts,
                    wave_pops=d.wave_pops, first_spawn_tick=first, boost_tick=bt,
                    composition=c["composition"], spacing=sp.name, boost=mode,
                    fraction=float(frac), level=level + sp_i,  # spacing variants: one level finer than all-out
                    cost=c["cost"], eco=c["eco"], rbe=c["rbe"],
                    prior=c["boosted"] if mode != "none" else c["score"],  # _score(pairs, mode)
                    tick0=c["tick0"], family=(c["comp_keys"], shares, sp.name, mode), tags=c["tags"]))
        return out

    def _build_ref(self, comp: Sequence[SendVariant], counts: Sequence[int], shares: tuple[float, ...],
                   frac: float, level: int, spacings: Sequence[tuple[int, SpacingOption]],
                   modes: Sequence[str]) -> list[RushPlan]:
        """:meth:`_build` as it was before dec-overhead (the reference: every field per plan, no ``skip``)."""
        view, powers = self.view, self.powers
        seq = [v for v, c in zip(comp, counts) for _ in range(c)]
        pairs = list(zip(comp, counts))
        out = []
        for sp_i, sp in spacings:
            start = view.tick + secs_to_ticks(sp.start_delay_s)
            d = _dispatch_linear(view, seq, start_tick=start, gap_ticks=secs_to_ticks(sp.gap_s), pays=self.pays)
            if not d.complete:
                continue
            first = d.wave_starts[0] + first_spawn_ticks(seq[0]) if d.wave_starts else view.tick
            for mode in modes:
                bt = None
                if mode == "first":
                    bt = d.purchase_ticks[0]
                elif mode == "mid":
                    bt = d.purchase_ticks[len(seq) // 2]
                    if bt == d.purchase_ticks[0]:
                        continue  # the same plan as "first"
                if bt is not None and powers.bloon_boost_ready_in is not None and \
                        ticks_to_secs(bt - view.tick) + 1e-9 < powers.bloon_boost_ready_in:
                    continue
                out.append(RushPlan(
                    sends=tuple(v.order for v in seq), purchase_ticks=d.purchase_ticks, wave_starts=d.wave_starts,
                    wave_pops=d.wave_pops, first_spawn_tick=first, boost_tick=bt,
                    composition=tuple((v.key, c) for v, c in pairs), spacing=sp.name, boost=mode,
                    fraction=float(frac), level=level + sp_i,  # spacing variants: one level finer than all-out
                    cost=sum(v.cost * c for v, c in pairs), eco=sum(v.eco * c for v, c in pairs),
                    rbe=sum(v.rbe * c for v, c in pairs), prior=self.prior.score(pairs, mode), tick0=view.tick,
                    family=(tuple(v.key for v in comp), shares, sp.name, mode),
                    tags=frozenset().union(*(v.tags for v in comp))))
        return out

    def _build_human(self, comp: Sequence[SendVariant], counts: Sequence[int], shares: tuple[float, ...],
                     frac: float, level: int, sp_i: int, sp: SpacingOption, modes: Sequence[str],
                     skip: "dict[str, RushPlan] | None" = None) -> list[RushPlan]:
        """[dec-powers] The plans of one composition on the ``human`` spacing: each send at least the pros' drawn
        gap after the previous one (``burst.gaps_for``: the same set again / a set change; one seeded draw per
        composition), as soon as the queue and the cash allow. ``first`` boost: the Bloon Boost ``lead`` ticks
        before the first send (the first send waits that long); ``mid``: with the middle send."""
        from bloonsim.rush import burst

        view, powers = self.view, self.powers
        seq = [v for v, c in zip(comp, counts) for _ in range(c)]
        pairs = list(zip(comp, counts))
        comp_key = "+".join(f"{n}x{k}" for k, n in ((v.key, c) for v, c in pairs))
        total = sum(v.cost * c for v, c in pairs)
        if total > self._max_cost:
            self._max_cost = total
        # [perf] each variant's key and send order once (the properties build them on every read), repeated per count
        # exactly as ``seq`` repeats the variant
        ckeys = [v.key for v in comp]
        gaps, _ = burst.gaps_for([k for k, c in zip(ckeys, counts) for _ in range(c)], comp_key)
        # [dec-boost-timing] the boost's anchor: the first MOAB-class send (else the first send), the boost ``lead``
        # ticks before it (the pros' boost -> MOAB gap, p10 .. p50, capped so the window covers the bloon); the gap
        # before an anchor that is not the first send is at least lead + 1, so the boost goes after the sends before it
        blimp = [i for i, v in enumerate(seq) if v.moab]
        anchor = blimp[0] if blimp else 0
        lead = burst.boost_lead(comp_key, bool(blimp))
        gaps_b = tuple(max(g, lead + 1) if i == anchor - 1 else g for i, g in enumerate(gaps))
        out: list[RushPlan] = []
        disp: dict[tuple, Dispatch] = {}

        def run(start: int, gs: tuple = gaps) -> Dispatch | None:
            d = disp.get((start, gs))
            if d is None:
                d = disp[(start, gs)] = dispatch(view, seq, start_tick=start, gaps=gs, pays=self.pays)
            if not d.complete:
                self._incomplete = True
                return None
            return d

        common: dict | None = None
        exit_on = burst.boost_timing() == "exit" and not self._force_first
        for mode in modes:
            bt = None
            d = None
            if mode == "exit" and not exit_on:
                mode = "first"  # a variant of an exit plan built while the lead timing is forced
            if mode in ("first", "exit") and exit_on:
                mode = "first"
                # [boost-exit] the anchor send first, the boost right before that bloon exits the send queue (its
                # wave's start + first spawn: the queue delay, dynamic); the "first" timing when it cannot follow
                d = run(view.tick + secs_to_ticks(sp.start_delay_s))
                if d is not None:
                    spawn = d.wave_starts[anchor] + first_spawn_ticks(seq[anchor])
                    bt = burst.exit_boost_tick(d.purchase_ticks, anchor, spawn)
                    if bt is not None:
                        mode = "exit"
                    else:
                        d = None
            key = f"{comp_key}|{sp.name}" + (f"|boost:{mode}" if mode != "none" else "")
            if skip is not None and key in skip:
                continue
            if d is None:
                start = view.tick + secs_to_ticks(sp.start_delay_s) + (lead if mode == "first" and anchor == 0 else 0)
                d = run(start, gaps_b if mode == "first" else gaps)
            if d is None:
                continue
            if mode == "first":
                bt = d.purchase_ticks[anchor] - lead
            elif mode == "mid":
                bt = d.purchase_ticks[len(seq) // 2]
                if bt == d.purchase_ticks[0]:
                    continue  # the same plan as "first"
            if bt is not None and powers.bloon_boost_ready_in is not None:
                rel = ticks_to_secs(bt - view.tick)
                if rel + 1e-9 < powers.bloon_boost_ready_in:
                    if rel > self._boost_excl:
                        self._boost_excl = rel
                    continue
                if rel < self._boost_incl:
                    self._boost_incl = rel
            if common is None:
                orders = [v.order for v in comp]
                common = dict(sends=tuple(o for o, c in zip(orders, counts) for _ in range(c)),
                              composition=tuple((v.key, c) for v, c in pairs),
                              cost=total, eco=sum(v.eco * c for v, c in pairs), rbe=sum(v.rbe * c for v, c in pairs),
                              tags=frozenset().union(*(v.tags for v in comp)), comp_keys=tuple(v.key for v in comp))
            c = common
            first = d.wave_starts[0] + first_spawn_ticks(seq[0]) if d.wave_starts else view.tick
            out.append(RushPlan(
                sends=c["sends"], purchase_ticks=d.purchase_ticks, wave_starts=d.wave_starts, wave_pops=d.wave_pops,
                first_spawn_tick=first, boost_tick=bt, composition=c["composition"], spacing=sp.name, boost=mode,
                fraction=float(frac), level=level + sp_i, cost=c["cost"], eco=c["eco"], rbe=c["rbe"],
                prior=self.prior.score(pairs, mode), tick0=view.tick,
                family=(c["comp_keys"], shares, sp.name, mode), tags=c["tags"]))
        return out

    def variant_plans(self, plan: RushPlan) -> list[RushPlan]:
        """[dec-powers] The modifier and power variants of ``plan`` that could turn its near-kill into a kill: with
        the Bloon Boost (``first``, when the plan has none and the lattice's boost modes allow it: a use left, ready
        by then), every send regrow, every send camo (the catalogue's ``+r`` / ``+c`` variant of each set, a set
        without one kept as is; a lattice whose catalogue left camo out against a camo-detecting board has none),
        and both modifiers with the boost. Same counts, spacing and order; a variant the cash available within the
        horizon does not pay is left out. Cheapest first."""
        keys, shares, sp_name, mode = plan.family
        try:
            comp = [self.by_key[k] for k in keys]
            sp_i, sp = next((i, s) for i, s in enumerate(self.spacings) if s.name == sp_name)
        except (KeyError, StopIteration):
            return []
        counts = [c for _, c in plan.composition]

        def modded(camo: bool, regrow: bool) -> list[SendVariant] | None:
            out = []
            for v in comp:  # every set with exactly these modifiers (a set without such a variant kept as is)
                want = v.bloonset + ("+c" if camo else "") + ("+r" if regrow else "")
                out.append(self.by_key.get(want, v))
            return out if [v.key for v in out] != [v.key for v in comp] else None

        variants: list[tuple[list[SendVariant], str]] = []
        boost_ok = plan.boost == "none" and "first" in self.modes
        if boost_ok:
            variants.append((list(comp), "first"))
        lead_twin = None
        if plan.boost == "exit" and "first" in self.modes:
            # [boost-exit] the forks judge the timing: an exit-boosted plan's twin with the boost the lead before the
            # anchor send (the "first" timing), forked when the exit one does not kill
            self._force_first = True
            try:
                lead_twin = [p for p in self._build(list(comp), counts, shares, plan.fraction, plan.level,
                                                    [(sp_i, sp)], ["first"]) if p.boost == "first"]
            finally:
                self._force_first = False
        for camo, regrow in ((False, True), (True, False), (True, True), (False, False)):
            m = modded(camo, regrow)
            if m is None:
                continue
            variants.append((m, mode))
            if boost_ok:
                variants.append((m, "first"))
        budget = min(self.avail, max(float(plan.cost), self.avail * float(plan.fraction)))
        seen: dict[str, RushPlan] = {}
        for p in lead_twin or ():
            seen.setdefault(p.key, p)
        for vs, md in variants:
            # the same cash as the plan: every count scaled to the variant's price (at least one send of each set)
            cost = sum(v.cost * c for v, c in zip(vs, counts))
            k = budget / cost if cost > 0 else 1.0
            cs = [max(1, int(math.floor(c * k + 1e-9))) for c in counts]
            if sum(cs) > self.max_sends:
                cs = [max(1, int(c * self.max_sends / sum(cs))) for c in cs]
            if sum(v.cost * c for v, c in zip(vs, cs)) > self.avail + 1e-9:
                continue
            for p in self._build(vs, cs, shares, plan.fraction, plan.level, [(sp_i, sp)], [md]):
                if p.key != plan.key:
                    seen.setdefault(p.key, p)
        return sorted(seen.values(), key=lambda p: (p.cost, p.key))

    def lead_twins(self, plan: RushPlan) -> list[RushPlan]:
        """[perf] The plans of :meth:`variant_plans` with the ``first`` boost and ``plan``'s composition and spacing
        (``rush.enumerate._tier_plans``' filter), without building the modifier variants: those change a variant
        key, so their composition is never ``plan``'s and the filter drops every one of them. What is left is the
        lead-timed twin of an exit plan, built exactly as :meth:`variant_plans` builds it, deduplicated by key and
        sorted (cost, key) as there."""
        keys, shares, sp_name, _mode = plan.family
        try:
            comp = [self.by_key[k] for k in keys]
            sp_i, sp = next((i, s) for i, s in enumerate(self.spacings) if s.name == sp_name)
        except (KeyError, StopIteration):
            return []
        if not (plan.boost == "exit" and "first" in self.modes):
            return []
        counts = [c for _, c in plan.composition]
        self._force_first = True
        try:
            lead_twin = [p for p in self._build(list(comp), counts, shares, plan.fraction, plan.level, [(sp_i, sp)],
                                                ["first"]) if p.boost == "first"]
        finally:
            self._force_first = False
        seen: dict[str, RushPlan] = {}
        for p in lead_twin:
            seen.setdefault(p.key, p)
        return sorted((p for p in seen.values() if p.composition == plan.composition and p.spacing == plan.spacing),
                      key=lambda p: (p.cost, p.key))

    def plans(self, max_plans: int = 256, fractions: Sequence[float] = FRACTIONS) -> list[RushPlan]:
        """The lattice, ordered by the cheap prior (level, prior score, RBE, cost, key), truncated. [train-prior] A
        bound ``learned`` prior then reorders the cut list below its coverage floor and a ``shadow`` one only writes
        its score into ``RushPlan.prior`` (``forkprior.apply_prior``: the plan set is the cheap one); [train-optype-
        hooks] a ``typed`` prior (the threat lattice, ``optype.order``) reorders it by the type posterior's rush
        family scores under its floor (``optype_hooks.typed_order``); ``formula`` or an unbound prior: exactly the
        cheap order. The memo and the plan cache hold the final list (their keys carry
        the prior, its context included)."""
        fast = acore.FAST_PATHS
        memo_key = (int(max_plans), tuple(float(f) for f in fractions))
        hit = self._plans_memo.get(memo_key) if fast else None
        if hit is not None:
            return list(hit)
        if not self.front or self.avail < min(v.cost for v in self.front):
            return []
        grid = self._count_grid(fractions)
        ckey = self._plans_cache_key(memo_key, grid) if fast else None
        if ckey is not None:
            prev = _PLANS.get(ckey)
            ri = self.powers.bloon_boost_ready_in
            if (prev is not None and prev[0] is self.comps and prev[3] <= self._end_rel()
                    and prev[6] <= self.view.cash
                    and (ri is None or (prev[4] + 1e-9 < ri and not (prev[5] + 1e-9 < ri)))):
                # the previous enumeration of the same question at another tick (act-fast §3, "The plan cache"):
                # every plan shifted by the tick delta is what this enumeration builds (the window still reaches
                # the latest purchase; every attempted plan is paid from the cash on hand, so no payout enters a
                # schedule; the Bloon Boost readiness still excludes and includes the same boosted plans:
                # ``_build``'s comparison on both bounds)
                _PLANS.move_to_end(ckey)
                LATTICE_STATS["plan_hits"] += 1
                d = int(self.view.tick) - int(prev[1])
                out = [_shift(p, d) for p in prev[2]] if d else list(prev[2])
                self._plans_memo[memo_key] = out
                return list(out)
        self._max_cost = 0.0
        self._incomplete = False
        self._boost_excl = float("-inf")
        self._boost_incl = float("inf")
        sps = list(enumerate(self.spacings))
        plans: dict[str, RushPlan] = {}
        # [perf] the order is level first and a level's ranks depend only on its own plans; fraction f makes the
        # plans of levels f .. f + (spacings - 1), so once fraction f is done no plan of level <= f can come: when
        # those already fill ``max_plans`` the coarser-to-finer rest would be cut by the truncation anyway
        by_level: dict[int, int] = {}
        for level, frac in enumerate(fractions):
            if fast and level > 0 and sum(n for lv, n in by_level.items() if lv < level) >= max(0, int(max_plans)):
                break
            for (comp, shares), counts in zip(self.comps, grid[level]):
                if counts is None:
                    continue
                for p in self._build(comp, counts, shares, frac, level, sps, self.modes,
                                     skip=plans if fast else None):
                    if p.key not in plans:
                        plans[p.key] = p
                        by_level[p.level] = by_level.get(p.level, 0) + 1
        out = order_plans(list(plans.values()))[:max(0, int(max_plans))]
        pr = self.prior
        mode = getattr(pr, "mode", "formula")
        if mode == "typed" and pr.ctx is not None and pr.net is not None and out:
            from bloonsim.behaviour.optype_hooks import typed_order

            # [train-optype-hooks] the threat lattice's typed order under the floor (the cut list's set unchanged)
            out = typed_order(pr, out, int(self._args[0]))
        elif mode not in ("formula", "typed") and pr.ctx is not None and pr.net is not None and out:
            from bloonsim.behaviour.forkprior import apply_prior

            out = apply_prior(pr, out, self.by_key)  # [train-prior] the learned order under the floor
        if fast:
            self._plans_memo[memo_key] = out
            if ckey is not None:
                LATTICE_STATS["plan_misses"] += 1
                if self._max_cost <= self.view.cash and not self._incomplete:
                    t = int(self.view.tick)
                    lmax = max((p.purchase_ticks[-1] - t for p in plans.values() if p.purchase_ticks), default=0)
                    _PLANS[ckey] = (self.comps, t, out, lmax, self._boost_excl, self._boost_incl, self._max_cost)
                    while len(_PLANS) > _PLANS_SIZE:
                        _PLANS.popitem(last=False)
            return list(out)
        return out

    def _count_grid(self, fractions: Sequence[float]) -> tuple[tuple[tuple[int, ...] | None, ...], ...]:
        """Per level (fraction) and composition the send counts :meth:`plans` builds (None: a variant would get no
        send): ``floor(avail x fraction x share / cost)``, scaled down proportionally to ``max_sends``."""
        out = []
        for frac in fractions:
            budget = self.avail * float(frac)
            row: list[tuple[int, ...] | None] = []
            for comp, shares in self.comps:
                counts = [int(math.floor(budget * s / v.cost + 1e-9)) for v, s in zip(comp, shares)]
                if any(c < 1 for c in counts):
                    row.append(None)
                    continue
                tot = sum(counts)
                if tot > self.max_sends:  # scale down proportionally to the cap
                    k = self.max_sends / tot
                    counts = [max(1, int(c * k)) for c in counts]
                row.append(tuple(counts))
            out.append(tuple(row))
        return tuple(out)

    def _plans_cache_key(self, memo_key: tuple, grid: tuple) -> tuple | None:
        """The key of the cross-decision plan cache (:data:`_PLANS`): what :meth:`plans` builds from, except the
        tick: the compositions by identity, the count grid (the cash enters the plans only through it and through
        the guard "every attempted plan is paid from the cash on hand", checked on a hit), the delivery latency, the
        receiver's queue relative to the tick, the spacings, the boost modes, the send cap and the ask. None when the
        lattice is not cacheable (the compositions are not the static cache's: a list catalogue)."""
        if not isinstance(self.comps, tuple):
            return None
        v = self.view
        # The income enters a schedule only through a payout a purchase waits for (excluded by the cost guard); the
        # powers through the boost modes (no use left: no boosted plan) and, for a cooling Bloon Boost, through the
        # readiness bounds checked on a hit (``_boost_excl`` / ``_boost_incl``). Of the receiver's queue only the waves
        # still spawning when the first purchase arrives (pop >= tick + latency) enter (``dispatch``: the room by
        # bisection on the arrival tick, the start after the last pop): earlier pops are left out.
        arrive = v.tick + v.latency_ticks
        return (id(self.comps), grid, v.latency_ticks, tuple(p - v.tick for p in v.queue_pops if p >= arrive),
                self.spacings, tuple(self.modes), self.max_sends, self.prior, memo_key, _boost_cfg())

    def _end_rel(self) -> int:
        """The dispatch window's end relative to the tick (``dispatch``'s ``end``: the last payout + 1)."""
        return (int(self.pays[-1]) + 1 - int(self.view.tick)) if self.pays else secs_to_ticks(DISPATCH_WINDOW_S)

    def minimal_plans(self, bloons: Sequence[str] = MINIMAL_BLOONS) -> list[RushPlan]:
        """One send of each of ``bloons`` (the cheapest plain, unlocked variant of that bloon type; on a price tie
        the one that spawns soonest: the Group variant), with and
        without Bloon Boost (``first``, when it is ready by then), on the first spacing option, whenever the cash
        available within the horizon pays it: the cheap MOAB-class rushes a lattice scaled to the cash misses
        (DIAG_BR_2026-10-19 fix 8; the vulnerability finder keeps them whatever ``max_plans`` cuts)."""
        if not self.spacings:
            return []
        out: list[RushPlan] = []
        sp = [(0, self.spacings[0])]
        modes = [m for m in ("none", "first") if m in self.modes]
        for b in bloons:
            vs = [v for v in self.by_key.values() if v.bloon == b and not v.camo and not v.regrow]
            if not vs:
                continue
            # cheapest; on a price tie the shortest queue occupancy (MOABGroup1 over MOABSpaced1 from round 20: its
            # bloon spawns ~1 s after the purchase instead of ~10 s, inside a Bloon Boost fired with the purchase)
            v = min(vs, key=lambda x: (x.cost, x.occupancy_ticks, x.key))
            if v.cost > self.avail + 1e-9:
                continue
            out.extend(self._build((v,), (1,), (1.0,), float(v.cost) / max(self.avail, 1e-9), 0, sp, modes))
        return out

    def cheap_plans(self, n: int) -> list[RushPlan]:
        """The ``n`` cheapest single-variant plans of the threat classes, whatever the cash scaling of
        :meth:`plans` (DIAG_BR_2026-10-19 fix 3 follow-up: the 12-plan lattice scaled to a large opponent cash had
        no $125 1xZebraSpaced1 / $250 2xZebraSpaced1, which killed games 6, 11, 24, 27 and 33 at low lives).
        Classes: the lattice front's variants (``max_variants``) that carry a threat tag (an immunity, camo,
        regrow, ceramic, MOAB: an untagged bloon's kills come from volume, which the scaled lattice covers) and that
        no other front variant dominates (no dearer, at least its RBE, every tag of it; on a full tie the faster
        spawning). Known gap: late (round 24 on the Park test board) the 6-variant front holds the MOAB-class and
        ceramic variants and no ZebraSpaced1, so its cheap kill is not offered. Candidates: 1, 2, 3, ... sends of
        each class while
        the cash available pays them; the ``n`` cheapest (cost, then RBE descending, then key), on the first
        spacing option, without Bloon Boost."""
        if n <= 0 or not self.spacings:
            return []
        # the lattice's own front (max_variants): a wider pool (the uncut Pareto front, 16 variants) puts WhiteSpaced1
        # $90 and LeadSpaced1+r $162 ahead of 2xZebraSpaced1 with n = 4
        tagged = [v for v in self.front if v.tags]

        def rank(v: SendVariant) -> tuple:
            return (float(v.cost), -float(v.rbe), int(v.occupancy_ticks), v.key)

        def dominates(u: SendVariant, v: SendVariant) -> bool:
            tu, tv = set(u.tags), set(v.tags)
            if u is v or not tu >= tv or u.cost > v.cost or u.rbe < v.rbe:
                return False
            return tu > tv or u.cost < v.cost or u.rbe > v.rbe or rank(u) < rank(v)

        classes = [v for v in tagged if not any(dominates(u, v) for u in tagged)]
        cands: list[tuple[float, int, str, SendVariant, int]] = []
        for v in classes:
            for k in range(1, int(n) + 1):
                if v.cost * k > self.avail + 1e-9 or k > self.max_sends:
                    break
                cands.append((float(v.cost) * k, -int(v.rbe) * k, v.key, v, k))
        cands.sort(key=lambda c: c[:3])
        out: list[RushPlan] = []
        sp = [(0, self.spacings[0])]
        modes = ["none"] if "none" in self.modes or not self.modes else self.modes[:1]
        for cost, _, _, v, k in cands:
            if len(out) >= n:
                break
            out.extend(self._build((v,), (k,), (1.0,), cost / max(self.avail, 1e-9), 0, sp, modes))
        return out[:n]

    def siblings(self, plan: RushPlan, steps: int = 8) -> list[RushPlan]:
        """Cheaper plans of ``plan``'s family: every count scaled by k / ``steps`` (k = 1 .. steps - 1, at least
        one send of each variant), same spacing and boost, cheapest first."""
        keys, shares, sp_name, mode = plan.family
        try:
            comp = [self.by_key[k] for k in keys]
            sp_i, sp = next((i, s) for i, s in enumerate(self.spacings) if s.name == sp_name)
        except (KeyError, StopIteration):
            return []
        seen: dict[str, RushPlan] = {}
        base = [c for _, c in plan.composition]
        for k in range(1, steps):
            counts = [max(1, int(math.floor(c * k / steps + 1e-9))) for c in base]
            if counts == base:
                continue
            for p in self._build(comp, counts, shares, plan.fraction * k / steps, plan.level + 1, [(sp_i, sp)],
                                 [mode]):
                if p.cost < plan.cost:
                    seen.setdefault(p.key, p)
        return sorted(seen.values(), key=lambda p: (p.cost, p.key))


#: [live-cpp-lattice] ``Lattice._build`` runs natively (``_cfull.build_plans``, ``bloonsim/cpp/full/fs_lattice.cpp``:
#: the same plans in the same order and the same plan-cache guard writes) when the fast paths are on and the extension
#: has it; False (``BLOONSIM_NATIVE_LATTICE=0`` in the environment, read at import, or this flag at run time) keeps the
#: Python fast path. ``FAST_PATHS = False`` still selects the reference ``_build_ref``.
NATIVE_LATTICE: bool = os.environ.get("BLOONSIM_NATIVE_LATTICE", "") != "0"
_NATIVE: list = []  # [build_plans or None] once resolved


def _native_build():  # noqa: ANN202
    """``_cfull.build_plans`` after its one-time registration (the plan / order dataclasses and the constants it
    reproduces), or None: the extension is not built, is an older build without it, or refused the registration."""
    if _NATIVE:
        return _NATIVE[0]
    fn = None
    try:
        from dataclasses import fields

        from bloonsim import fast

        lib = fast.lib
        if lib is not None and hasattr(lib, "build_plans"):
            lib.lattice_register({
                "RushPlan": (RushPlan, tuple(f.name for f in fields(RushPlan))),
                "SendOrder": (SendOrder, tuple(f.name for f in fields(SendOrder))),
                "PlanPrior": PlanPrior, "union": frozenset().union, "dt": float(DT),
                "window_ticks": secs_to_ticks(DISPATCH_WINDOW_S), "queue_size": int(SEND_QUEUE_SIZE)})
            fn = lib.build_plans
    except (ImportError, ValueError, TypeError, RuntimeError):
        fn = None
    _NATIVE.append(fn)
    return fn


def _shift(p: RushPlan, d: int) -> RushPlan:
    """``p`` planned ``d`` ticks later: every absolute tick moved by ``d`` (the fields that depend on the tick)."""
    return RushPlan(sends=p.sends, purchase_ticks=tuple(t + d for t in p.purchase_ticks),
                    wave_starts=tuple(t + d for t in p.wave_starts), wave_pops=tuple(t + d for t in p.wave_pops),
                    first_spawn_tick=p.first_spawn_tick + d,
                    boost_tick=None if p.boost_tick is None else p.boost_tick + d, composition=p.composition,
                    spacing=p.spacing, boost=p.boost, fraction=p.fraction, level=p.level, cost=p.cost, eco=p.eco,
                    rbe=p.rbe, prior=p.prior, tick0=p.tick0 + d, family=p.family, tags=p.tags)


def enumerate_for_state(state: "MatchState", sender: int, gd: "GameData", *, cash: float | None = None,
                        income: float | None = None, powers: PowerAvail | None = None,
                        spacing_options: Sequence[SpacingOption | str] | str = DEFAULT_SPACINGS,
                        max_plans: int = 256, **kw: object) -> list[RushPlan]:
    """:func:`enumerate_sends` for ``sender`` on ``state``: its catalogue at the state's round, its economy and the
    receiver's queue (``cash``/``income`` override the state's values, e.g. the belief's bounds for the opponent),
    its Bloon Boost tracker (``powers`` overrides it)."""
    fr = kw.pop("fractions", FRACTIONS)
    return lattice_for_state(state, sender, gd, cash=cash, income=income, powers=powers,
                             spacing_options=spacing_options, **kw).plans(max_plans, fr)  # type: ignore[arg-type]


def lattice_for_state(state: "MatchState", sender: int, gd: "GameData", *, cash: float | None = None,
                      income: float | None = None, powers: PowerAvail | None = None,
                      spacing_options: Sequence[SpacingOption | str] | str = DEFAULT_SPACINGS,
                      **kw: object) -> Lattice:
    """The :class:`Lattice` of :func:`enumerate_for_state` (for :meth:`Lattice.siblings`).

    [perf] Lattices are memoised by their exact inputs (:data:`_LATTICES`: the sender view -- tick, cash, income,
    income timer, the receiver's queue --, the catalogue key, the round, the powers, the spacings and the keyword
    options): the kill gate, the kill think and the anytime loop of one decision ask for the same lattice and get
    the same object; any input that differs (another tick, another cash) builds a new one. The catalogue is cached
    per :func:`catalogue_key` (round, loadout pricing)."""
    from bloonsim.analysis.sends import catalogue, sender_view

    # [dec-rush] ``exclude``: bloonsets the game refused as locked for this sender (the live enactor's ``send_locked``
    # from the UI tree, ``SearchPlayer._locked_sets``): left out of the catalogue, so no plan uses them
    exclude = frozenset(kw.pop("exclude", None) or ())
    # [dec-powers] ``board_camo``: against a board whose every popping tower sees camo the camo variants cannot help
    # (the flag changes no target; they only cost more): left out, so the lattice spends its plans elsewhere
    board_camo = bool(kw.pop("board_camo", False))
    no_camo = board_camo and board_camo_detection(state, 1 - int(sender), gd) == "all"
    variants = bool(kw.pop("boost_variants", False))  # [dec-powers] PowerAvail.from_state(variants=)
    view = sender_view(state, sender, gd, cash=cash, income=income)
    rnd = int(state.sides[sender].round.round)  # the sender's own round counter (match.sends.quote)
    pw = powers if powers is not None else PowerAvail.from_state(state, sender, gd, variants=variants)
    if not acore.FAST_PATHS:
        cat0 = catalogue(state, sender, gd)
        if exclude:
            cat0 = [v for v in cat0 if v.bloonset not in exclude]
        if no_camo:
            cat0 = [v for v in cat0 if not v.camo]
        lat = Lattice(rnd, view.cash, view, cat0, pw, spacing_options, **kw)  # type: ignore[arg-type]
        lat.excluded = exclude
        lat.board_camo, lat.boost_variants = board_camo, variants
        return lat
    ck = catalogue_key(state, sender, gd)
    cat = catalogue_cached(state, sender, gd, key=ck)
    if exclude:
        cat = _excluded_catalogue(cat, exclude)
        if ck is not None:
            ck = ck + (tuple(sorted(exclude)),)
    if no_camo:
        cat = _excluded_catalogue(cat, frozenset({_NO_CAMO}))
        if ck is not None:
            ck = ck + (_NO_CAMO,)
    key = None
    if ck is not None:
        try:
            flags = {k: True for k, on in (("board_camo", board_camo), ("boost_variants", variants)) if on}
            opts = tuple(sorted((k, tuple(v) if isinstance(v, (list, tuple)) else v)
                                for k, v in {**kw, **flags}.items()))
            key = (ck, view, rnd, pw, parse_spacings(spacing_options), opts, _boost_cfg())
            _LATTICES.get(key)  # an unhashable option: TypeError, no memo
        except TypeError:
            key = None
    if key is not None:
        hit = _LATTICES.get(key)
        if hit is not None and hit[0] is gd:
            _LATTICES.move_to_end(key)
            LATTICE_STATS["hits"] += 1
            return hit[1]
    LATTICE_STATS["misses"] += 1
    lat = Lattice(rnd, view.cash, view, cat, pw, spacing_options, **kw)  # type: ignore[arg-type]
    lat.excluded = exclude
    lat.board_camo, lat.boost_variants = board_camo, variants
    if key is not None:
        lat._memo_key = key
        _remember(key, gd, lat)
    return lat


#: [dec-rush] (id of the catalogue tuple, excluded sets) -> (the catalogue, the filtered tuple): the same filtered
#: object while both are unchanged, so the static-part cache (keyed by the catalogue's identity) keeps hitting
_EXCLUDED: "OrderedDict[tuple, tuple]" = OrderedDict()


#: the pseudo-set of :func:`_excluded_catalogue` that leaves out every camo variant (``board_camo``)
_NO_CAMO = "<camo>"
#: (id(gd), tower type, p1, p2) -> ``player.tower_damage`` (a pure function of the game data)
_DAMAGE: dict[tuple, object] = {}


#: [T6] the spacing name prefix of :func:`upcoming_threat_plans` (``next:<round>``): the round the plan's sends unlock
UPCOMING_SPACING = "next:"


def next_round_delay_s(state: "MatchState") -> float | None:
    """Seconds until the next round starts by the earliest pending round timer (``RoundState.timers``; an upper
    bound: the round may also start as soon as both fields complete); None without a pending timer."""
    rs = state.round
    pending = [float(t.threshold) - float(t.elapsed) for t in rs.timers if int(t.round) > int(rs.current)]
    return max(0.0, min(pending)) if pending else None


def upcoming_threat_plans(state: "MatchState", sender: int, gd: "GameData", *, cash: float,
                          income: float | None = None, powers: PowerAvail | None = None,
                          families: Iterable[str] | None = None, horizon_s: float = 6.0,
                          bloons: Sequence[str] = MINIMAL_BLOONS, boost_variants: bool = False) -> list[RushPlan]:
    """[T6, overhaul plan §2.4 (doc removed 2026-11-06)] The threat lattice's MOAB-class plans of the **next** round: one send of
    each bloon of ``bloons`` that unlocks at the sender's round + 1 (E10 match 6: the MOAB unlocks at round 18; at
    t18537, round 17, his $1,975 paid it and the 12-plan lattice had none until t19350), with and without his Bloon
    Boost, bought at the next round's start (:func:`next_round_delay_s`, the spacing ``next:<round>``) when his cash
    plus the payouts until then (and ``horizon_s`` after) pays it. ``families``: only the bloons whose rush family
    (``dataset_tables.family_of``) is in it (the pro profile's families of that round with share >= pct,
    ``threats.due_families``); None = every MOAB-class bloon. No pending round timer: no plan."""
    from bloonsim.analysis.sends import catalogue, sender_view

    delay = next_round_delay_s(state)
    if delay is None:
        return []
    rnd = int(state.sides[sender].round.round) + 1
    fams = None if families is None else set(families)
    if fams is not None:
        from bloonsim.trace.dataset_tables import family_of

        bloons = tuple(b for b in bloons if family_of(b) in fams)
    if not bloons:
        return []
    cat = tuple(v for v in catalogue(state, sender, gd, round=rnd, modifiers=((False, False),))
                if v.bloon in bloons and int(v.unlock_round) == rnd)
    if not cat:
        return []
    view = sender_view(state, sender, gd, cash=cash, income=income)
    pw = powers if powers is not None else PowerAvail.from_state(state, sender, gd, variants=boost_variants)
    sp = SpacingOption(f"{UPCOMING_SPACING}{rnd}", start_delay_s=float(delay))
    lat = Lattice(rnd, view.cash, view, cat, pw, (sp,), horizon_s=float(delay) + float(horizon_s),
                  max_variants=None, max_pairs=0)
    return lat.minimal_plans(bloons)


def upcoming_round(plan: RushPlan) -> int | None:
    """The round of an :func:`upcoming_threat_plans` plan (its spacing ``next:<round>``), else None."""
    sp = str(getattr(plan, "spacing", "") or "")
    if not sp.startswith(UPCOMING_SPACING):
        return None
    try:
        return int(sp[len(UPCOMING_SPACING):])
    except ValueError:
        return None


def board_camo_detection(state: "MatchState", side: int, gd: "GameData") -> str:
    """[dec-powers] Camo detection of ``side``'s board: ``all`` (every tower that pops something sees camo itself:
    a camo flag changes none of its targets), ``some``, ``none`` (no popping tower sees camo; a village's radar is not
    counted), ``empty`` (no popping tower). From the towers' resolved weapons (``reactions.tower_damage``)."""
    from bloonsim.opponent.instant import tower_damage

    sees = []
    for t in state.sides[int(side)].towers.values():
        if t.kind != "tower":
            continue
        seq = tuple(t.upgrade_seq)
        k = (id(gd), str(t.type_name), seq.count(0), seq.count(1))
        if k not in _DAMAGE:
            if len(_DAMAGE) > 4096:
                _DAMAGE.clear()
            _DAMAGE[k] = tower_damage(gd, t.type_name, seq.count(0), seq.count(1))
        d = _DAMAGE[k]
        if d is None:
            sees.append(False)  # unresolvable: not known to see camo (never prunes)
            continue
        if d[0]:
            sees.append(bool(d[1]))
    if not sees:
        return "empty"
    return "all" if all(sees) else "none" if not any(sees) else "some"


def _excluded_catalogue(cat: tuple, exclude: frozenset) -> tuple:
    key = (id(cat), exclude)
    hit = _EXCLUDED.get(key)
    if hit is not None and hit[0] is cat:
        return hit[1]
    if exclude == frozenset({_NO_CAMO}):
        out = tuple(v for v in cat if not v.camo)
    else:
        out = tuple(v for v in cat if v.bloonset not in exclude)
    _EXCLUDED[key] = (cat, out)
    while len(_EXCLUDED) > _EXCLUDED_SIZE:
        _EXCLUDED.popitem(last=False)
    return out


def _remember(key: tuple, gd: "GameData", lat: Lattice) -> None:
    _LATTICES[key] = (gd, lat)
    while len(_LATTICES) > _LATTICES_SIZE:
        _LATTICES.popitem(last=False)


# ------------------------------------------------------------------------------------------------------------------
# caches (dec-overhead): exact keys only, so a cached answer is the answer the computation would give
# ------------------------------------------------------------------------------------------------------------------

_LATTICES: "OrderedDict[tuple, tuple]" = OrderedDict()  # key -> (gd, Lattice)
#: [perf] 32 -> 128 (one ``rush.enumerate`` call files a lattice per bloonset and funding tier)
_LATTICES_SIZE = 128
_CATALOGUES: "OrderedDict[tuple, tuple]" = OrderedDict()
_CATALOGUES_SIZE = 32
#: [perf] the filtered catalogues of :func:`_excluded_catalogue` (was ``_CATALOGUES_SIZE``, 32: ``rush.enumerate``
#: asks for one per (side, bloonset), up to 36 a decision, so every entry was evicted before its next use, a new
#: tuple was built, and the static-part and plan caches keyed on its identity never hit)
_EXCLUDED_SIZE = 256
#: the cross-decision plan cache (act-fast §3): ``Lattice._plans_cache_key`` -> (compositions (pinned), tick, the
#: ordered plans, the latest purchase tick relative to that tick, the Bloon Boost readiness bounds, the dearest
#: attempted plan's cost). An entry is written only by an enumeration in which every dispatch completed inside the
#: window and the dearest attempted plan was paid from the cash on hand (no purchase waited for a payout, so no
#: payout tick entered a schedule); it is read when the window at the new tick still reaches that latest purchase,
#: the dearest plan is still paid from the cash on hand and the readiness still excludes / includes the same
#: boosted plans. Under those guards a schedule is a function of the sends and of the receiver's queue relative to
#: the tick alone, so the previous plans shifted by the tick delta are exactly the fresh enumeration
#: (``tests/decision/test_fast.py`` checks it at every decision of moving matches).
_PLANS: "OrderedDict[tuple, tuple]" = OrderedDict()
_PLANS_SIZE = 16
#: hits / misses of the lattice memo, the catalogue cache, the derived lattices and the plan cache (reporting, tests)
LATTICE_STATS: dict[str, int] = {"hits": 0, "misses": 0, "catalogue_hits": 0, "catalogue_misses": 0, "derived": 0,
                                 "plan_hits": 0, "plan_misses": 0}
#: the rules a send quote reads (``match.sends.quote`` / ``unlock_round`` / ``modifier_unlock_rounds``)
_QUOTE_RULES = ("can_send_bloons", "bloon_unlock_round_offset", "bloon_unlock_round_multiplier", "camo_unlock_round",
                "regen_unlock_round", "disable_regen_bloons", "camo_cost_mod", "regen_cost_mod",
                "bloon_spawn_income_mul", "monkey_town_income_multiplier")


def warm_caches(state: "MatchState", gd: "GameData") -> None:
    """Fill the per-match caches before the match clock starts (a live runner calls it once on the first state, as
    the scrubbed belief or the start state): both sides' send catalogues, Pareto fronts and compositions, the
    payout-timer trajectories, the bloon-tree / crossing-time tables of the horizon, and the decision modules
    themselves (imports). Exact caches only, so warming never changes an answer; it moves the first think's cold
    start (lattice enumeration, catalogue quotes, imports) out of the first decision."""
    import bloonsim.fork.killfinder  # noqa: F401  (imports of the first think)
    import bloonsim.fork.vulnfinder  # noqa: F401
    import bloonsim.search.root  # noqa: F401
    from bloonsim.analysis.coverage import rush_tail_s

    for side in (0, 1):
        for kw in (dict(spacing_options="allout,spaced:2", horizon_s=2.0, max_pairs=8),
                   dict(spacing_options="allout", max_variants=6, max_pairs=4, horizon_s=6.0)):
            lat = lattice_for_state(state, side, gd, cash=max(float(state.players[side].cash), 1500.0), **kw)
            for p in lat.plans(12)[:3]:
                rush_tail_s(p.rush, gd, sim_s=15.0, state=state, defender=1 - side)


def clear_caches() -> None:
    """Empty the lattice memo, the catalogue cache, the static-part cache and the plan cache (tests)."""
    _LATTICES.clear()
    _CATALOGUES.clear()
    _STATIC.clear()
    _PLANS.clear()
    _EXCLUDED.clear()
    for k in LATTICE_STATS:
        LATTICE_STATS[k] = 0


def catalogue_key(state: "MatchState", sender: int, gd: "GameData") -> tuple | None:
    """Everything ``analysis.sends.catalogue(state, sender, gd)`` reads, as a hashable key (None: not cacheable):
    the GameData and its quote rules, the sender's round counter (unlocks), its unlock reducers, the unknowns the
    quote reads (cost arithmetic, the camo / regrow unlock offset, the Monkey Town upgrade), whether the sender owns a
    Monkey Town (eco x (1 +/- MTIM)) and the parameters of the spawn modifiers on its own field (cost and income
    multipliers). The loadout enters through the last two (the towers it owns, the powers it fired)."""
    from bloonsim.match.sends import owns_monkey_town

    try:
        u = state.config.unknowns
        side = state.sides[sender]
        mods = getattr(side, "spawn_modifiers", None)
        mk = None if mods is None else tuple(tuple(sorted((str(k), repr(v)) for k, v in dict(m.params).items()))
                                             for m in mods)
        rules = gd.rules
        key = (id(gd), id(gd.sends), len(gd.sends), tuple(getattr(rules, r, None) for r in _QUOTE_RULES),
               int(sender), int(side.round.round), int(state.players[sender].send_unlock_reducers),
               u.send_cost_arithmetic, bool(u.camo_regrow_unlock_offset_applies), tuple(u.monkey_town_upgrade),
               bool(owns_monkey_town(state, gd, sender)), mk)
        _CATALOGUES.get(key)  # an unhashable field: TypeError, not cacheable
        return key
    except (AttributeError, KeyError, IndexError, TypeError):
        return None


def catalogue_cached(state: "MatchState", sender: int, gd: "GameData", *, key: tuple | None = None
                     ) -> tuple[SendVariant, ...]:
    """``analysis.sends.catalogue(state, sender, gd)``, cached per :func:`catalogue_key` (the same tuple object
    while its key is unchanged: a new round, a Monkey Town or a cost modifier is a new key)."""
    from bloonsim.analysis.sends import catalogue

    if key is None:
        key = catalogue_key(state, sender, gd)
    if key is None:
        return catalogue(state, sender, gd)
    hit = _CATALOGUES.get(key)
    if hit is not None and hit[0] is gd:
        _CATALOGUES.move_to_end(key)
        LATTICE_STATS["catalogue_hits"] += 1
        return hit[1]
    LATTICE_STATS["catalogue_misses"] += 1
    cat = tuple(catalogue(state, sender, gd))
    _CATALOGUES[key] = (gd, cat)
    while len(_CATALOGUES) > _CATALOGUES_SIZE:
        _CATALOGUES.popitem(last=False)
    return cat
