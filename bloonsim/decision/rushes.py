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

Ordering (the cheap prior, :func:`order_plans`): level (coarse before fine: full-cash plans first); within a level
round-robin over threat tag sets, then over compositions; then the prior score (RBE per $ x speed x sqrt(RBE),
boosted plans first), RBE, cost and key; ``max_plans`` truncates the ordered list. The bound before the
truncation is ``V x F x S x B`` homogeneous plus ``P x |PAIR_SHARES| x F x S x B`` pair plans (V variants, P pairs,
F fractions, S spacings, B boost modes): the defaults (V = 8, P = 8, F = 5, S = 2, B <= 3) give at most
240 + 720 = 960 before ``max_plans`` (default 256) and duplicate removal.

The same API serves the opponent's side: pass the opponent's catalogue, a :class:`~bloonsim.analysis.sends.SenderView`
built with the belief's cash/income (``sender_view(state, opp, cash=..., income=...)``) and the opponent's powers;
:func:`enumerate_for_state` does that from a state.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Iterable, Sequence

from bloonsim.analysis._core import BLOON_BOOST, SendOrder, secs_to_ticks, ticks_to_secs
from bloonsim.analysis.sends import Rush, SendVariant, SenderView, dominant_variants, runtime_ticks
from bloonsim.constants import DT, SEND_QUEUE_SIZE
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

    @classmethod
    def parse(cls, spec: str) -> "SpacingOption":
        """``allout`` | ``spaced:G`` | ``delay:D``."""
        s = spec.strip()
        if s in ("allout", "burst", ""):
            return cls("allout")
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


@dataclass(frozen=True, slots=True)
class PowerAvail:
    """The sender's offensive powers: seconds until Bloon Boost is ready (0 = now), None = no use left / not in
    the loadout."""

    bloon_boost_ready_in: float | None = None

    @classmethod
    def from_state(cls, state: "MatchState", player: int, gd: "GameData") -> "PowerAvail":
        from bloonsim.match import powers as mp

        t = mp.tracker(state, player, BLOON_BOOST)
        if t is None or t.uses >= t.max_uses:
            return cls(None)
        cd = float(mp.cooldown_of(state, gd, player, BLOON_BOOST))
        return cls(max(0.0, cd - float(t.elapsed)))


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
    boost: str  # "none" | "first" | "mid"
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

    def boost_index(self) -> int | None:
        """Index of the purchase the boost is fired with (None = no boost)."""
        if self.boost_tick is None:
            return None
        for i, t in enumerate(self.purchase_ticks):
            if t >= self.boost_tick:
                return i
        return len(self.purchase_ticks) - 1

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
             pays: Sequence[int] | None = None) -> Dispatch:
    """Purchase ticks of ``sends`` in order: each at the first tick ``>= start_tick`` (and ``>= previous purchase
    + gap_ticks``) where the receiver's queue (the sender's mirror: waves still spawning on the purchase's arrival
    tick) has a free slot and the cash covers it. ``analysis.sends.plan_dispatch`` plus the gap; payouts at tick p
    are spendable from p + 1; each purchase applies its eco at once (clamped income)."""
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
               and (not bought or gap_ticks <= 0 or t >= bought[-1] + gap_ticks)):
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
        if gap_ticks > 0 and bought and t < bought[-1] + gap_ticks:
            nxt.append(bought[-1] + gap_ticks)
        if sends[i].cost > cash:
            if pi >= len(pays):
                break
            nxt.append(pays[pi] + 1)
        t = max(nxt)  # every blocking condition is monotone: none can hold before its own earliest tick
    return Dispatch(purchase_ticks=tuple(bought), wave_starts=tuple(starts), wave_pops=tuple(ends),
                    complete=(i == n), cash_after=cash, income_after=income)


def first_spawn_ticks(v: SendVariant) -> int:
    """Ticks from a fresh wave becoming head to its first spawn (``spawning.tick_wave``: timer from -step)."""
    iv = f32(v.interval)
    step = f32(f32(float(v.quantity) * iv) / float(v.quantity)) if v.quantity > 0 else f32(0.0)
    return runtime_ticks(step, f32(-step), 1)


# ------------------------------------------------------------------------------------------------------------------
# the lattice
# ------------------------------------------------------------------------------------------------------------------

def cash_available(view: SenderView, horizon_s: float, pays: Sequence[int]) -> float:
    """Cash now plus the payouts inside ``horizon_s`` at the current income (the eco of the rush's own sends is
    not counted: a lower bound)."""
    hz = view.tick + secs_to_ticks(horizon_s)
    k = sum(1 for p in pays if p < hz)
    return float(view.cash) + k * float(view.income) * float(view.income_multiplier)


def _score(vs: Sequence[tuple[SendVariant, int]], boost: str) -> float:
    rbe = sum(v.rbe * n for v, n in vs)
    cost = sum(v.cost * n for v, n in vs)
    speed = sum(v.speed * v.rbe * n for v, n in vs) / max(1, rbe)
    s = (rbe / max(cost, 1.0)) * (1.0 + 0.25 * (speed - 1.0)) * math.sqrt(max(rbe, 1))
    return s * (1.15 if boost != "none" else 1.0)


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


class Lattice:
    """The plan generator behind :func:`enumerate_sends`, kept per decision so the kill finder can ask for finer
    plans later (:meth:`siblings`: the same composition, spacing and boost with fewer sends)."""

    def __init__(self, round: int, cash: float, eco_state: SenderView, unlocked: Sequence[SendVariant],
                 powers: PowerAvail | None = None,
                 spacing_options: Sequence[SpacingOption | str] | str = DEFAULT_SPACINGS, *, horizon_s: float = 2.0,
                 max_variants: int = 8, max_pairs: int = 8, max_sends: int = 40,
                 boost_modes: Sequence[str] = BOOST_MODES) -> None:
        from dataclasses import replace as dc_replace

        self.view = view = dc_replace(eco_state, cash=float(cash))
        self.powers = powers or PowerAvail()
        self.spacings = parse_spacings(spacing_options)
        self.max_sends = int(max_sends)
        vs = [v for v in unlocked if v.unlocked and v.unlock_round <= int(round) and v.cost > 0]
        self.front = list(dominant_variants(vs, max_variants)) if vs else []
        self.by_key = {v.key: v for v in vs}
        self.pays = payouts(view)
        self.avail = cash_available(view, horizon_s, self.pays)
        comps: list[tuple[tuple[SendVariant, ...], tuple[float, ...]]] = [((v,), (1.0,)) for v in self.front]
        for a, b in _pairs(self.front, max_pairs):
            for s in PAIR_SHARES:
                comps.append(((a, b), (s, 1.0 - s)))
        self.comps = comps
        modes = [m for m in boost_modes if m in BOOST_MODES]
        if self.powers.bloon_boost_ready_in is None:
            modes = [m for m in modes if m == "none"]
        self.modes = modes

    def _build(self, comp: Sequence[SendVariant], counts: Sequence[int], shares: tuple[float, ...],
               frac: float, level: int, spacings: Sequence[tuple[int, SpacingOption]],
               modes: Sequence[str]) -> list[RushPlan]:
        view, powers = self.view, self.powers
        seq = [v for v, c in zip(comp, counts) for _ in range(c)]
        pairs = list(zip(comp, counts))
        out = []
        for sp_i, sp in spacings:
            start = view.tick + secs_to_ticks(sp.start_delay_s)
            d = dispatch(view, seq, start_tick=start, gap_ticks=secs_to_ticks(sp.gap_s), pays=self.pays)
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
                    rbe=sum(v.rbe * c for v, c in pairs), prior=_score(pairs, mode), tick0=view.tick,
                    family=(tuple(v.key for v in comp), shares, sp.name, mode),
                    tags=frozenset().union(*(v.tags for v in comp))))
        return out

    def plans(self, max_plans: int = 256, fractions: Sequence[float] = FRACTIONS) -> list[RushPlan]:
        """The lattice, ordered by the cheap prior (level, prior score, RBE, cost, key), truncated."""
        if not self.front or self.avail < min(v.cost for v in self.front):
            return []
        sps = list(enumerate(self.spacings))
        plans: dict[str, RushPlan] = {}
        for level, frac in enumerate(fractions):
            budget = self.avail * float(frac)
            for comp, shares in self.comps:
                counts = [int(math.floor(budget * s / v.cost + 1e-9)) for v, s in zip(comp, shares)]
                if any(c < 1 for c in counts):
                    continue
                tot = sum(counts)
                if tot > self.max_sends:  # scale down proportionally to the cap
                    k = self.max_sends / tot
                    counts = [max(1, int(c * k)) for c in counts]
                for p in self._build(comp, counts, shares, frac, level, sps, self.modes):
                    plans.setdefault(p.key, p)
        return order_plans(list(plans.values()))[:max(0, int(max_plans))]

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
    """The :class:`Lattice` of :func:`enumerate_for_state` (for :meth:`Lattice.siblings`)."""
    from bloonsim.analysis.sends import catalogue, sender_view

    view = sender_view(state, sender, gd, cash=cash, income=income)
    rnd = int(state.sides[sender].round.round)  # the sender's own round counter (match.sends.quote)
    pw = powers if powers is not None else PowerAvail.from_state(state, sender, gd)
    return Lattice(rnd, view.cash, view, catalogue(state, sender, gd), pw, spacing_options,
                   **kw)  # type: ignore[arg-type]
