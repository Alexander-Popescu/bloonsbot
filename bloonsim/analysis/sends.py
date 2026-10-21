"""The send catalogue and the rushes a player can afford.

* :func:`catalogue`: every send variant (bloonset x camo x regrow) for a player at a round, priced and gated by
  the engine's own ``match.sends.quote`` (cost factors, Monkey Town eco, unlock round, camo/regrow unlocks), with
  derived metrics (RBE, spawn density, bloon speed, threat tags, queue occupancy in ticks).
* :func:`dominant_variants`: the Pareto front on RBE per dollar, RBE per second of spawning and bloon speed, among
  variants whose threat tags (camo, regrow, MOAB-class, immunities in the bloon tree) are a superset.
* :func:`plan_dispatch`: exact purchase ticks for a list of sends, from the sender's cash, income, income timer
  (float32 payout ticks), the receiver's 5-slot queue (current waves, sends in flight, network latency, the
  float32 ``CBloonWave`` recurrence of every queued wave, Bloon Boost interval multipliers included:
  ``engine.spawning.wave_remaining_ticks``) and the eco each purchase applies at once.
* :func:`affordable_rushes`: per dominant variant, the largest homogeneous rush purchasable within a horizon,
  timed either "greedy" (each send as soon as cash and queue allow) or "burst" (bank, then send everything
  back to back; the start is the earliest tick from which no purchase waits for cash).

A :class:`Rush` is plain data: it can be simulated by ``analysis.coverage`` / ``analysis.weakness``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Iterable, Sequence

from bloonsim.analysis._core import BLOON_BOOST, SendOrder, as_state, get_gd, secs_to_ticks, ticks_to_secs
from bloonsim.constants import DT, SEND_QUEUE_SIZE
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

#: damage immunities every bloon has in the data (not a distinguishing threat)
_COMMON_IMMUNITIES = frozenset({"Foam", "Juggernaut", "MOABMauler"})


# ------------------------------------------------------------------------------------------------------------------
# variants
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class SendVariant:
    bloonset: str
    camo: bool
    regrow: bool
    bloon: str
    quantity: int
    interval: float
    cost: float  # $ for this player now (engine quote)
    eco: float  # income change applied at purchase (engine quote)
    unlock_round: int  # effective unlock round of the bloonset (round counter units)
    unlocked: bool  # usable now (bloonset unlocked and the modifiers allowed)
    rbe: int  # lives removed if the whole send leaks = quantity x file RBE
    spawn_s: float  # quantity x interval
    occupancy_ticks: int  # ticks the wave holds the head of the receiver's queue (float32 recurrence)
    speed: float  # top-layer SpeedMultiplier (red = 1)
    moab: bool
    tags: frozenset[str]

    @property
    def key(self) -> str:
        return self.bloonset + ("+c" if self.camo else "") + ("+r" if self.regrow else "")

    @property
    def order(self) -> SendOrder:
        return SendOrder(self.bloonset, self.camo, self.regrow)

    @property
    def rbe_per_dollar(self) -> float:
        return self.rbe / self.cost if self.cost > 0 else math.inf

    @property
    def density(self) -> float:
        """RBE per second of queue time (how fast the send pushes RBE through the queue)."""
        return self.rbe / max(float(DT), ticks_to_secs(self.occupancy_ticks))

    @property
    def eco_per_dollar(self) -> float:
        return self.eco / self.cost if self.cost > 0 else 0.0


@lru_cache(maxsize=4096)
def runtime_ticks(step: float, timer: float, left: int) -> int:
    """Ticks a wave that is head needs to spawn its ``left`` remaining bloons (``engine.spawning.tick_wave``:
    float32 ``timer += dt``; one spawn per tick when ``timer >= step``, then ``timer -= step``)."""
    if left <= 0:
        return 0
    t = f32(timer)
    thr = f32(step)
    ticks = 0
    dt = DT
    while left > 0:
        ticks += 1
        t = f32(t + dt)
        if t >= thr:
            t = f32(t - thr)
            left -= 1
        if ticks > 10_000_000:  # pragma: no cover - defensive
            break
    return ticks


@lru_cache(maxsize=None)
def wave_ticks(quantity: int, interval: float) -> int:
    """Ticks a fresh sent wave holds the queue head (``engine.spawning.sent_wave_runtime``: ``step =
    (quantity x Interval) / quantity`` in float32, ``timer = -Interval``, [p-wave])."""
    if quantity <= 0:
        return 0
    iv = f32(interval)
    dur = f32(float(quantity) * iv)
    step = f32(dur / float(quantity))
    return runtime_ticks(step, f32(-iv), int(quantity))


def _bloon_tree(gd: "GameData", name: str) -> list[str]:
    out, todo = [], [name]
    while todo:
        n = todo.pop()
        out.append(n)
        todo.extend(gd.bloons[n].children)
    return out


@lru_cache(maxsize=256)
def _tags_static(gd_id: int, bloon: str, tree: tuple[str, ...], immunities: tuple[frozenset[str], ...],
                 moab: bool) -> frozenset[str]:
    tags: set[str] = set()
    for t, imm in zip(tree, immunities):
        for i in imm - _COMMON_IMMUNITIES:
            tags.add(f"immune:{i}")
        if t == "Ceramic":
            tags.add("ceramic")
    if moab:
        tags.add("moab")
    return frozenset(tags)


def threat_tags(gd: "GameData", bloon: str, camo: bool, regrow: bool) -> frozenset[str]:
    """Properties a defence must answer: camo, regrow, MOAB-class, ceramic, and every non-trivial damage
    immunity anywhere in the bloon's tree (e.g. Lead -> immune:Piercing/Fire, Zebra -> immune:Explosive/Ice)."""
    tree = tuple(_bloon_tree(gd, bloon))
    base = _tags_static(id(gd), bloon, tree, tuple(gd.bloons[t].damage_immunity for t in tree),
                        bool(gd.bloons[bloon].is_moab_class))
    extra = set()
    if camo:
        extra.add("camo")
    if regrow:
        extra.add("regrow")
    return base | frozenset(extra)


def _variants(view: Any, gd: "GameData", player: int, rnd: int | None, *, include_locked: bool,
              modifiers: Iterable[tuple[bool, bool]]) -> tuple[SendVariant, ...]:
    """Quote every variant on ``view`` (a ``MatchState``, or a stand-in with the fields ``quote`` reads) at round
    ``rnd`` (None = the view's own round counter)."""
    from bloonsim.match import sends as msends

    reducers = view.players[player].send_unlock_reducers
    out = []
    mods = tuple(modifiers)
    for d in gd.sends:
        b = gd.bloons[d.bloon]
        moab = msends.is_moab_class(gd, d.bloon)
        for camo, regrow in mods:
            if moab and (camo or regrow):
                continue
            q = msends.quote(view, gd, player, d.name, camo, regrow, round=rnd)
            ok = q.unlocked and q.modifiers_allowed
            if not ok and not include_locked:
                continue
            out.append(SendVariant(
                bloonset=d.name, camo=camo, regrow=regrow, bloon=d.bloon, quantity=int(d.quantity),
                interval=float(d.interval), cost=float(q.cost), eco=float(q.income_change),
                unlock_round=msends.unlock_round(gd, d, reducers), unlocked=ok,
                rbe=int(d.quantity) * int(b.rbe), spawn_s=float(d.quantity) * float(d.interval),
                occupancy_ticks=wave_ticks(int(d.quantity), float(d.interval)),
                speed=float(b.speed_multiplier), moab=moab, tags=threat_tags(gd, d.bloon, camo, regrow)))
    return tuple(out)


ALL_MODIFIERS = ((False, False), (True, False), (False, True), (True, True))


def catalogue(state: "MatchState", player: int, gd: "GameData | None" = None, *, round: int | None = None,
              include_locked: bool = False, modifiers: Iterable[tuple[bool, bool]] = ALL_MODIFIERS
              ) -> tuple[SendVariant, ...]:
    """Send variants for ``player`` (the sender) at its current round counter, or at ``round``."""
    ms = as_state(state)
    gd = get_gd(gd)
    return _variants(ms, gd, player, round, include_locked=include_locked, modifiers=modifiers)


def catalogue_for_round(gd: "GameData", round: int, *, monkey_town: bool = False, unknowns: Any = None,
                        include_locked: bool = False, modifiers: Iterable[tuple[bool, bool]] = ALL_MODIFIERS
                        ) -> tuple[SendVariant, ...]:
    """The catalogue without a match state (default unknowns; optionally with a Monkey Town)."""
    from bloonsim.unknowns import UnknownsConfig

    u = unknowns if unknowns is not None else UnknownsConfig()
    towers = {}
    if monkey_town:
        tt, path, tier = u.monkey_town_upgrade
        towers = {0: SimpleNamespace(type_name=tt, upgrade_seq=(path,) * tier)}
    # no match state: the few fields quote() reads (the round goes through quote(round=...))
    view = SimpleNamespace(config=SimpleNamespace(unknowns=u), players={0: SimpleNamespace(send_unlock_reducers=0)},
                           sides={0: SimpleNamespace(towers=towers)})
    return _variants(view, gd, 0, int(round), include_locked=include_locked, modifiers=modifiers)


def find_variant(variants: Sequence[SendVariant], key: str) -> SendVariant:
    for v in variants:
        if v.key == key:
            return v
    raise KeyError(f"no send variant {key!r} in the catalogue")


def dominates(a: SendVariant, b: SendVariant) -> bool:
    """``a`` is at least as threatening as ``b`` on every axis (tags superset, RBE/$, RBE/s, speed) and better on
    one."""
    if not a.tags >= b.tags:
        return False
    ge = (a.rbe_per_dollar >= b.rbe_per_dollar and a.density >= b.density and a.speed >= b.speed)
    gt = (a.rbe_per_dollar > b.rbe_per_dollar or a.density > b.density or a.speed > b.speed or a.tags > b.tags)
    return ge and gt


def dominant_variants(variants: Sequence[SendVariant], max_variants: int | None = None) -> tuple[SendVariant, ...]:
    """Pareto front (catalogue order kept); exact duplicates on every axis keep the first. With ``max_variants``
    the front is reduced by :func:`reduce_front`."""
    front = _pareto(variants)
    if max_variants is not None and len(front) > max_variants:
        return reduce_front(front, max_variants)
    return front


def reduce_front(front: Sequence[SendVariant], budget: int) -> tuple[SendVariant, ...]:
    """A small, diverse subset of a Pareto front, in this priority (catalogue order kept in the result):

    1. the best variant on each axis (RBE per $, RBE per queue second, bloon speed);
    2. for each *maximal* tag set (not a strict subset of another tag set in the front), its best RBE per $;
    3. the rest by RBE per $.
    """
    picked: list[SendVariant] = []

    def add(v: SendVariant) -> None:
        if v not in picked and len(picked) < budget:
            picked.append(v)

    for axis in (lambda v: v.rbe_per_dollar, lambda v: v.density, lambda v: (v.speed, v.rbe_per_dollar)):
        add(max(front, key=axis))
    tagsets = {v.tags for v in front}
    maximal = [t for t in tagsets if not any(t < u for u in tagsets)]
    maximal.sort(key=lambda t: (-len(t), sorted(t)))
    for t in maximal:
        add(max((v for v in front if v.tags == t), key=lambda v: (v.rbe_per_dollar, v.density)))
    for v in sorted(front, key=lambda v: (-v.rbe_per_dollar, -v.density, v.key)):
        add(v)
    order = {v.key: i for i, v in enumerate(front)}
    return tuple(sorted(picked, key=lambda v: order[v.key]))


def _pareto(variants: Sequence[SendVariant]) -> tuple[SendVariant, ...]:
    out = []
    for i, v in enumerate(variants):
        dom = False
        for j, w in enumerate(variants):
            if i == j:
                continue
            if dominates(w, v):
                dom = True
                break
            if (j < i and w.tags == v.tags and w.rbe_per_dollar == v.rbe_per_dollar and w.density == v.density
                    and w.speed == v.speed):
                dom = True  # identical on every axis: keep the earlier one
                break
        if not dom:
            out.append(v)
    return tuple(out)


# ------------------------------------------------------------------------------------------------------------------
# queue and cash model
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class SenderView:
    """Everything :func:`plan_dispatch` needs about the sender and the receiver's queue, at tick ``tick``."""

    tick: int
    cash: float
    income: float
    income_timer: float  # float32
    income_multiplier: float
    min_income: float
    max_income: float
    period: float  # GiveCashTimer
    latency_ticks: int  # purchase at t -> enqueued at t + latency_ticks (>= 1)
    queue_pops: tuple[int, ...]  # absolute pop tick of every wave already queued or in flight, in queue order

    def clamp(self, income: float) -> float:
        income = max(income, self.min_income)
        if self.max_income > 0:
            income = min(income, self.max_income)
        return income


def _deliver_delay_ticks(latency_s: float) -> int:
    return max(1, int(math.ceil(float(latency_s) / float(DT) - 1e-9)))


def _in_flight_ticks(gd: "GameData", rx: Any, bloonset: str, ticks_to_delivery: int) -> int:
    """Head ticks of a send still in flight. Without a Bloon Boost on the receiving field: the fresh-wave count
    (:func:`wave_ticks`). With one: the wave copies the field's spawn modifiers still alive at delivery, their
    remaining time projected ``ticks_to_delivery`` ticks ahead (one float32 BLOONS-phase decrement per tick; +-1
    tick at the expiry edge), and ``spawning.wave_remaining_ticks`` runs the boosted recurrence."""
    d = gd.send(bloonset)
    if not rx.spawn_modifiers:
        return wave_ticks(int(d.quantity), float(d.interval))
    from bloonsim.engine.spawning import sent_wave_runtime, wave_remaining_ticks

    mods = []
    for m in rx.spawn_modifiers:
        rem = f32(m.remaining)
        for _ in range(max(0, ticks_to_delivery)):
            if rem <= 0:
                break
            rem = f32(rem - DT)
        if rem > 0:
            mods.append(SimpleNamespace(id=m.id, interval_multiplier=m.interval_multiplier, remaining=rem,
                                        affects=m.affects))
    w = sent_wave_runtime(gd, bloonset, camo=False, regrow=False, sender=None, modifiers=mods)  # type: ignore[arg-type]
    return wave_remaining_ticks(w)


def sender_view(state: "MatchState", sender: int, gd: "GameData | None" = None, *, cash: float | None = None,
                income: float | None = None) -> SenderView:
    """Snapshot of the sender's economy and of the receiver's send queue (as the sender's purchases see it)."""
    from bloonsim.engine.spawning import wave_remaining_ticks
    from bloonsim.match import network

    ms = as_state(state)
    gd = get_gd(gd)
    p = ms.players[sender]
    rx = ms.sides[1 - sender]
    now = ms.tick
    pops: list[int] = []
    prev = now - 1
    for i, w in enumerate(rx.spawner.send_queue):
        # queued waves carry their runtime step/timer and their Bloon Boost IntervalMult modifiers (exact)
        left = wave_remaining_ticks(w)
        start = now if i == 0 else prev + 1
        pop = start + max(left, 1) - 1
        pops.append(pop)
        prev = pop
    for msg in network.in_flight(ms, "sent_wave", sender):
        k = max(0, int(math.ceil((msg.deliver_at - ms.time) / float(DT) - 1e-9)))
        deliver = max(now + k, msg.posted_tick + 1)
        # G4: into an empty queue the wave ticks in its arrival tick; behind a head, from the tick after its pop
        start = max(deliver, prev + 1)
        pop = start + _in_flight_ticks(gd, rx, msg.payload["bloonset"], deliver - now) - 1
        pops.append(pop)
        prev = pop
    r = gd.rules
    return SenderView(tick=now, cash=float(p.cash if cash is None else cash),
                      income=float(p.income if income is None else income), income_timer=float(p.income_timer),
                      income_multiplier=float(p.income_multiplier), min_income=float(r.min_give_cash_amount),
                      max_income=float(r.max_give_cash_amount), period=float(r.give_cash_timer),
                      latency_ticks=_deliver_delay_ticks(ms.config.unknowns.network_latency_s),
                      queue_pops=tuple(pops))


@dataclass(frozen=True, slots=True)
class DispatchPlan:
    purchase_ticks: tuple[int, ...]  # absolute ticks (APPLY_ACTIONS) of each purchase, in order
    complete: bool  # every send bought by the horizon
    cash_waited: bool  # some purchase waited for cash (not only for the queue)
    start_tick: int
    cash_after: float  # cash right after the last purchase
    income_after: float

    @property
    def first_tick(self) -> int | None:
        return self.purchase_ticks[0] if self.purchase_ticks else None

    @property
    def last_tick(self) -> int | None:
        return self.purchase_ticks[-1] if self.purchase_ticks else None


def plan_dispatch(view: SenderView, sends: Sequence[SendVariant], *, start_tick: int | None = None,
                  horizon_tick: int | None = None) -> DispatchPlan:
    """Exact purchase ticks for ``sends`` in order, buying each at the first tick (>= ``start_tick``) where the
    receiver's queue has a free slot on the purchase's arrival tick (the sender's mirror, ``match.sends``) and cash
    covers it. Purchases in a tick happen in APPLY_ACTIONS, before that
    tick's INCOME payout; a payout at tick p is spendable from tick p + 1. A wave bought at t is enqueued at
    ``t + latency_ticks``, ticks from ``max(enqueue, previous pop + 1)`` (G4) for ``occupancy_ticks`` ticks and frees
    its slot after its pop tick."""
    from bloonsim.analysis.eco import payout_ticks

    t = view.tick if start_tick is None else max(view.tick, int(start_tick))
    hz = horizon_tick if horizon_tick is not None else t + secs_to_ticks(600)
    pays = payout_ticks(view.income_timer, view.tick, hz + 1, period=view.period)
    pi = 0
    cash, income = view.cash, view.income
    mult = view.income_multiplier
    pops = list(view.queue_pops)
    bought: list[int] = []
    waited = False
    i = 0
    n = len(sends)
    while i < n and t <= hz:
        while pi < len(pays) and pays[pi] < t:
            cash += income * mult
            pi += 1
        # [fix-sends] the sender's mirror (match.sends.queued_against): waves still spawning on the arrival tick
        arrive = t + view.latency_ticks
        occupied = sum(1 for p in pops if p >= arrive)
        room = SEND_QUEUE_SIZE - occupied
        while i < n and room > 0 and sends[i].cost <= cash:
            v = sends[i]
            cash -= v.cost
            income = view.clamp(income + v.eco)
            deliver = t + view.latency_ticks
            start = max(deliver, (pops[-1] + 1) if pops else deliver)  # G4: arrival tick into an empty queue
            pops.append(start + v.occupancy_ticks - 1)
            bought.append(t)
            room -= 1
            i += 1
        if i == n:
            break
        nxt = []
        if room <= 0:
            nxt.append(min(p for p in pops if p >= arrive) + 1 - view.latency_ticks)
        elif sends[i].cost > cash:
            waited = True
            if pi < len(pays):
                nxt.append(pays[pi] + 1)
            else:
                break
        t = max(t + 1, min(nxt)) if nxt else t + 1
    return DispatchPlan(purchase_ticks=tuple(bought), complete=(i == n), cash_waited=waited,
                        start_tick=view.tick if start_tick is None else int(start_tick), cash_after=cash,
                        income_after=income)


def burst_start(view: SenderView, sends: Sequence[SendVariant], horizon_tick: int) -> DispatchPlan | None:
    """The "bank, then send" plan: from the earliest start tick (<= ``horizon_tick``) after which no purchase
    waits for cash, only for the queue. None if that plan does not buy everything by ``horizon_tick``."""
    lo, hi = view.tick, horizon_tick
    slack = horizon_tick + secs_to_ticks(600)

    def no_wait(s: int) -> DispatchPlan | None:
        p = plan_dispatch(view, sends, start_tick=s, horizon_tick=slack)
        return p if p.complete and not p.cash_waited else None

    if no_wait(hi) is None:
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        if no_wait(mid) is not None:
            hi = mid
        else:
            lo = mid + 1
    p = no_wait(lo)
    if p is None or (p.last_tick is not None and p.last_tick > horizon_tick):
        return None
    return p


# ------------------------------------------------------------------------------------------------------------------
# rushes
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Rush:
    """An ordered set of sends, the earliest purchase time of each (seconds after the fork point) and an optional
    Bloon Boost fired with the first purchase."""

    sends: tuple[SendOrder, ...]
    start_s: float = 0.0
    not_before_s: tuple[float, ...] = ()  # per send; empty = all at start_s
    boost: bool = False
    label: str = ""

    @classmethod
    def homogeneous(cls, variant: SendVariant | str, n: int, *, start_s: float = 0.0, boost: bool = False,
                    camo: bool = False, regrow: bool = False) -> "Rush":
        if isinstance(variant, SendVariant):
            so = variant.order
        else:
            so = SendOrder(variant, camo, regrow)
        return cls(sends=(so,) * int(n), start_s=float(start_s), boost=boost, label=f"{n}x{so.key}")

    @property
    def key(self) -> str:
        if not self.sends:
            return "none"
        parts: list[str] = []
        prev, cnt = None, 0
        for s in self.sends:
            if s.key == prev:
                cnt += 1
            else:
                if prev is not None:
                    parts.append(f"{cnt}x{prev}")
                prev, cnt = s.key, 1
        parts.append(f"{cnt}x{prev}")
        k = "+".join(parts)
        if self.start_s:
            k += f"@{self.start_s:.2f}s"
        if self.boost:
            k += "+boost"
        return k

    def __len__(self) -> int:
        return len(self.sends)


@dataclass(frozen=True, slots=True)
class RushOption:
    """A rush plus the economics behind it (relative to the state it was planned on)."""

    rush: Rush
    variant: str
    count: int
    cost: float
    eco: float
    rbe: int
    timing: str  # "burst" | "greedy"
    purchase_ticks: tuple[int, ...]  # absolute
    tags: frozenset[str] = field(default_factory=frozenset)

    @property
    def key(self) -> str:
        return self.rush.key

    @property
    def first_s(self) -> float:
        return self.rush.start_s


def _option(view: SenderView, v: SendVariant, n: int, plan: DispatchPlan, timing: str, boost: bool) -> RushOption:
    start_rel = (plan.purchase_ticks[0] - view.tick) if plan.purchase_ticks else 0
    nb = tuple(ticks_to_secs(t - view.tick) for t in plan.purchase_ticks) if timing == "greedy" else ()
    rush = Rush(sends=(v.order,) * n, start_s=ticks_to_secs(start_rel), not_before_s=nb, boost=boost,
                label=f"{n}x{v.key}" + ("+boost" if boost else ""))
    return RushOption(rush=rush, variant=v.key, count=n, cost=v.cost * n, eco=v.eco * n, rbe=v.rbe * n,
                      timing=timing, purchase_ticks=plan.purchase_ticks, tags=v.tags)


def plan_homogeneous(view: SenderView, v: SendVariant, n: int, horizon_tick: int, timing: str = "burst"
                     ) -> DispatchPlan | None:
    sends = [v] * n
    if timing == "burst":
        return burst_start(view, sends, horizon_tick)
    p = plan_dispatch(view, sends, horizon_tick=horizon_tick)
    return p if p.complete else None


def max_count(view: SenderView, v: SendVariant, horizon_tick: int, timing: str = "burst", cap: int = 60
              ) -> tuple[int, DispatchPlan | None]:
    """Largest n <= cap with an n-send homogeneous rush purchasable by ``horizon_tick``."""
    if v.cost <= 0:
        return 0, None
    # cash bound: no more than (cash + all payouts at the best income) / cost
    lo, hi = 0, cap
    best: DispatchPlan | None = None
    while lo < hi:
        mid = (lo + hi + 1) // 2
        p = plan_homogeneous(view, v, mid, horizon_tick, timing)
        if p is not None:
            lo, best = mid, p
        else:
            hi = mid - 1
    if lo > 0 and best is None:
        best = plan_homogeneous(view, v, lo, horizon_tick, timing)
    return lo, best


def boost_ready_by(state: "MatchState", player: int, gd: "GameData", seconds: float) -> bool:
    """Bloon Boost has a use left and will be off cooldown ``seconds`` from now."""
    from bloonsim.match import powers as mp

    t = mp.tracker(state, player, BLOON_BOOST)
    if t is None or t.uses >= t.max_uses:
        return False
    return float(t.elapsed) + float(seconds) >= mp.cooldown_of(state, gd, player, BLOON_BOOST)


def affordable_rushes(state: "MatchState", sender: int, horizon_s: float, gd: "GameData | None" = None, *,
                      cash: float | None = None, income: float | None = None, timing: str = "burst",
                      dominant: bool = True, max_sends: int = 60, boosted_top: int = 3,
                      variants: Sequence[SendVariant] | None = None, max_variants: int | None = 12
                      ) -> list[RushOption]:
    """The largest homogeneous rush per (dominant) send variant that ``sender`` can buy within ``horizon_s``
    seconds, from its cash/income (or the given upper bounds), sorted by RBE (largest first). The front is
    reduced to ``max_variants`` (:func:`reduce_front`; None = the whole front). The ``boosted_top`` largest also
    get a Bloon Boost copy when the sender's boost is ready at the rush start."""
    ms = as_state(state)
    gd = get_gd(gd)
    view = sender_view(ms, sender, gd, cash=cash, income=income)
    hz = view.tick + secs_to_ticks(horizon_s)
    vs = list(variants) if variants is not None else list(catalogue(ms, sender, gd))
    if dominant:
        vs = list(dominant_variants(vs, max_variants))
    out: list[RushOption] = []
    for v in vs:
        n, plan = max_count(view, v, hz, timing, cap=max_sends)
        if n > 0 and plan is not None:
            out.append(_option(view, v, n, plan, timing, False))
    out.sort(key=lambda o: (-o.rbe, o.cost, o.key))
    if boosted_top > 0:
        extra = []
        for o in out[:boosted_top]:
            if boost_ready_by(ms, sender, gd, o.rush.start_s):
                v = find_variant(vs, o.variant)
                plan = (burst_start(view, [v] * o.count, hz) if timing == "burst"
                        else plan_dispatch(view, [v] * o.count, horizon_tick=hz))
                if plan is not None:
                    extra.append(_option(view, v, o.count, plan, timing, True))
        out.extend(extra)
    return out


def rush_option(state: "MatchState", sender: int, variant: SendVariant | str, n: int, gd: "GameData | None" = None,
                *, horizon_s: float = 600.0, timing: str = "burst", boost: bool = False, cash: float | None = None,
                income: float | None = None) -> RushOption | None:
    """One homogeneous rush of ``n`` x ``variant`` planned on the state (None if not purchasable in time)."""
    ms = as_state(state)
    gd = get_gd(gd)
    v = variant if isinstance(variant, SendVariant) else find_variant(catalogue(ms, sender, gd), variant)
    view = sender_view(ms, sender, gd, cash=cash, income=income)
    plan = plan_homogeneous(view, v, n, view.tick + secs_to_ticks(horizon_s), timing)
    if plan is None:
        return None
    return _option(view, v, n, plan, timing, boost)


def queue_free(state: "MatchState", sender: int) -> int:
    """Free slots the sender sees in the receiver's queue right now (``match.sends.queued_against``)."""
    from bloonsim.match.sends import queued_against

    return SEND_QUEUE_SIZE - queued_against(as_state(state), sender)
