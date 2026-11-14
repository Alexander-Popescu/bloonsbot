"""The vulnerability finder: can the opponent, with the cash and powers we believe they have, break our board now,
and would our reaction hold it? (B3; the defensive mirror of :mod:`.killfinder`.)

Candidates are the opponent's affordable rushes from the rush lattice (:func:`.rushes.enumerate_for_state` for the
opponent's side, their cash/income from the belief: an upper bound today). Every verdict is a fork of the whole
(belief) match on the full-tick C++ engine (strict: a tick that would need the Python engine raises
``NativeRequired`` and the fork is reported ``error``), built on the kill finder's fork machinery (:class:`VulnForker`
is a :class:`.killfinder.KillFinder` on our field: the opponent kept alive and paying with the belief's cash bound,
sends at the plan's exact purchase ticks, Bloon Boost at its tick, the B1 horizon).

Our reactions come from :mod:`.reactions`: the catalogue of what we can execute now and the one
:class:`~.reactions.ReactionPolicy` the live player also runs. Inside a fork a copy of the player's policy, armed
with a candidate reaction set, is called at the player's decision ticks with the facts it would see (our lives, the
opponent's sends whose first bloon appeared on our track before the decision tick -- the live player's
``Observation.own_field_sends`` at the same tick -- and the results of its own actions) and its actions are submitted
exactly as the match runner stamps the live player's actions. So a fork's verdict is the outcome of what the player
will do, not of an idealised reaction.

Verdict of one fork (our field):

* ``dead``: we die; ``broken``: we lose more than ``tolerance`` lives (the fork stops there, except in the fix
  grid, which runs on past the break to rank the candidates: :func:`fix_with_reactions`); ``held``: every send
  bought and spawned and no sent bloon (or child) left, with at most ``tolerance`` lives lost; ``unresolved``: the
  horizon cut the rush short (not a hold); ``error``: a tick needed the Python engine.

Search (:func:`find_vulnerabilities`), in the lattice's prior order (strongest first), within a fork budget:

1. every plan without reactions first (the armed set stays what the player has armed until the think's result
   applies), so a budget cut never skips whole plans: plans the budget still leaves without a verdict are listed in
   ``VulnReport.unjudged`` and the report is not ``complete`` (never ``safe``; ``status`` "unresolved");
2. then, plan by plan, if it is not held: every *monotone* reaction together (``all``: powers, abilities, sell-and-upgrade; assumed
   never to hurt, :data:`MONOTONE_KINDS`);
3. if ``all`` holds: the single reactions, cheapest first, then pairs, until one holds (the plan's ``held_by``); if
   it does not: the *rescue* sets, each targeting change and each emergency buy alone and with ``all`` (targeting
   can hurt: measured, a Strong switch broke a rush that Red Hot Spikes alone held); if none holds, nothing does;
4. the armed set: the reaction set that holds the most plans that need a reaction (a set is credited for a plan
   when its fork held it, or when it contains the plan's ``held_by``), cheapest on ties; then every plan that needs
   a reaction and was not forked with the armed set is forked with it (budget permitting; otherwise its verdict is
   ``inferred``). A plan held without reactions is assumed held with a monotone armed set; when the armed set
   contains a targeting change (which can hurt), those plans are forked with it too.

The report (:class:`VulnReport`) lists every evaluated plan with its verdict under the armed set, worst first
(deaths, then breaks, then unresolved forks; earlier leaks first; cheaper plans first). The player arms the set and
buys defence only against the plans that the armed set does not hold.

Pruning (heuristic, as the kill finder's): a plan of the same family (same variants and order, spacing, no boost
where the other had none) with every count <= a plan held without reactions is inferred held; one with every count
>= a plan that nothing held is inferred not held.

A no-rush baseline fork (over the longest plan horizon) measures the natural leaks; they are allowed on top of the
tolerance (``VulnReport.baseline_lost``; a baseline death is ``VulnReport.already``).

Start offsets (``start_offsets``; DESIGN.md "Verdicts robust to what the opponent controls"): the opponent chooses
when a rush starts, so every fork that holds is re-forked with the plan started each offset later; a plan holds under
a set only if every offset holds (the worst offset is its outcome), and offsets the budget leaves unforked make it
unjudged.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

from bloonsim.fork.killfinder import CHECK_TICKS, KillFinder
from bloonsim.opponent.instant import (Reaction, ReactionPolicy, ReactionView, Trigger, make_trigger, plan_classes,
                                       reaction_catalogue, reaction_catalogue_cached, reaction_set_key,
                                       rush_classes, send_rbe)
from bloonsim.rush.lattice import RushPlan

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

HELD = "held"
NOT_HELD = ("dead", "broken", "unresolved", "error")
#: ``run_plan(unbounded=True)``: the lives added to the plan's defender at the fork start (his match cannot end)
UNBOUNDED_LIVES = 1_000_000


def field_rbe(ms: Any, side: int, gd: Any) -> float:
    """The RBE alive on, queued for, still to spawn on (natural waves) and in flight toward ``side``'s field
    (``features.bloon_rbe`` per bloon name; a send in flight at its set's RBE)."""
    from bloonsim.fork.features import bloon_rbe

    sd = ms.sides[int(side)]
    bl = sd.bloons
    tot = 0.0
    for i in range(int(getattr(bl, "n", 0))):
        if bool(bl.alive[i]):
            tot += bloon_rbe(str(gd.bloon_order[int(bl.type_idx[i])]))[0]
    sp = sd.spawner
    for w in list(getattr(sp, "send_queue", ())) + list(getattr(sp, "natural_waves", ())):
        n = int(getattr(w, "remaining_count", 0) or 0)
        if n > 0:
            tot += n * bloon_rbe(str(w.bloon))[0]
    for m in getattr(ms, "network", ()):
        if getattr(m, "kind", "") == "sent_wave" and int(getattr(m, "sender", -1)) == 1 - int(side):
            try:
                tot += float(send_rbe(gd, m.payload.get("bloonset", "")))
            except Exception:  # noqa: BLE001 - an unknown set: not counted
                pass
    return tot


#: start offsets (ticks after the plan's own schedule) a threat must hold at (DESIGN.md "Start offsets"): the
#: opponent chooses when a rush starts; 6 = the decision cadence, 18 / 36 = the measured start-tick sensitivity
#: range (``docs/decision/results/verdict_sensitivity.json``). ``SearchConfig.threat_start_offsets``
DEFAULT_START_OFFSETS: tuple[int, ...] = (0, 6, 18, 36)


def parse_offsets(spec: "str | Iterable[int] | None") -> tuple[int, ...]:
    """Start offsets from ``"0,6,18,36"`` (or a sequence); 0 is always included, duplicates and negatives dropped."""
    if spec is None:
        return DEFAULT_START_OFFSETS
    items = [s for s in spec.replace(";", ",").split(",") if s.strip()] if isinstance(spec, str) else list(spec)
    return tuple(sorted({0} | {int(x) for x in items if int(x) >= 0}))


def shift_plan(plan: RushPlan, k: int) -> RushPlan:
    """``plan`` started ``k`` ticks later: every absolute tick of its schedule (purchases, wave starts and pops, first
    spawn, Bloon Boost) moved by ``k``; the key, composition and cost are unchanged. A plan without sends (the event
    think's field plan: the waves are already on the field) is returned as is."""
    k = int(k)
    if k == 0 or not plan.sends:
        return plan
    return replace(plan, purchase_ticks=tuple(t + k for t in plan.purchase_ticks),
                   wave_starts=tuple(t + k for t in plan.wave_starts), wave_pops=tuple(t + k for t in plan.wave_pops),
                   first_spawn_tick=plan.first_spawn_tick + k,
                   boost_tick=None if plan.boost_tick is None else plan.boost_tick + k)


# ------------------------------------------------------------------------------------------------------------------
# results
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class ForkOutcome:
    """One fork on our field. ``reactions``: (tick, action) the policy submitted."""

    verdict: str
    set_key: str
    lives_before: int = 0
    lives_lost: int = 0
    leak_tick: int | None = None
    death_tick: int | None = None
    end_tick: int = 0
    ticks: int = 0
    bought: int = 0
    rejected: tuple[str, ...] = ()
    reactions: tuple[tuple[int, str], ...] = ()
    #: M8 (design §10): the policy's accepted actions as (tick submitted for, action, the side's cash at the decision)
    acted: tuple = ()
    #: M8 round 5: (tick, cash, lives, income per payout) of the defender at the policy's decision ticks
    track: tuple = ()
    note: str = ""
    #: the fork was unresolved and re-run with a longer horizon ("" = not escalated; ``KillFinder.fork``)
    escalated: str = ""
    #: the no-rush baseline only: (ticks after the fork point, lives lost so far) at every leak (M1)
    leaks: tuple[tuple[int, int], ...] = ()
    #: the opponent's eco sends the fork bought alongside the plan (``VulnForker.set_eco_stream``)
    eco: int = 0
    #: start offset of this fork: ticks the opponent's plan was started later than its own schedule ("Start
    #: offsets"); on a combined outcome, the offset of the worst run
    offset: int = 0
    #: a combined outcome over start offsets: (offset, verdict, lives lost) of every offset forked, in order
    offsets: tuple[tuple[int, str, int], ...] = ()
    #: offsets the budget left unforked after the offset-0 fork held: the plan has no verdict yet (unjudged)
    unjudged_offsets: tuple[int, ...] = ()
    #: [dec-fork-horizon] the run ended at its tick limit (the horizon, or the cap past the break) with the rush still
    #: on (not held, not dead, not stopped at the break): its loss is a loss so far (``fix_with_reactions``)
    horizon_cut: bool = False
    #: [C10-1b] how the outcome was computed, never part of it (not in :meth:`as_dict` nor in any record; not
    #: compared): the baseline's ``ShadowRef``, the shadow status and the ticks run shadowed (``killfinder._Fork``)
    shadow_ref: Any = field(default=None, compare=False, metadata={"record": False})
    shadow: str = field(default="", compare=False, metadata={"record": False})
    shadow_ticks: int = field(default=0, compare=False, metadata={"record": False})

    @property
    def held(self) -> bool:
        return self.verdict == HELD

    @property
    def complete(self) -> bool:
        """Every start offset owed was forked (a hold with unjudged offsets is not a hold yet)."""
        return not self.unjudged_offsets

    def as_dict(self) -> dict[str, Any]:
        return {"set": self.set_key, "verdict": self.verdict, "lives_lost": self.lives_lost,
                "leak_tick": self.leak_tick, "death_tick": self.death_tick, "ticks": self.ticks,
                "bought": self.bought, "rejected": list(self.rejected),
                "reactions": [list(x) for x in self.reactions], "note": self.note, "escalated": self.escalated,
                "eco": self.eco,
                "offset": self.offset, "offsets": [list(x) for x in self.offsets],
                "unjudged_offsets": list(self.unjudged_offsets)}


@dataclass(slots=True)
class EconOutcome:
    """One economy fork of our field (:meth:`VulnForker.run_econ`; the economy planner, ``economy.ledger``,
    economy planner spec (doc removed 2026-11-06) §1.1): the no-rush fork with our purchase schedule ``buys``, read back
    at ``end_tick``. The fork does not collect (``collected`` 0 unless the engine auto-collects): our bananas are
    ``uncollected`` (alive at the end: value x MoneyMultiplier) plus ``expired`` (COLLECTABLE_EXPIRED values of ours),
    the money the real collector picks up (``econ.collect_rate``). ``cash_at_payouts``: our cash right after each
    income payout (``payouts``: the paying ticks), the trajectory the ``wait`` moves read."""

    set_key: str
    verdict: str = "econ"  # "econ" | "dead" | "error"
    cash: float = 0.0
    income: float = 0.0
    uncollected: float = 0.0
    expired: float = 0.0
    collected: float = 0.0
    bank: float = 0.0
    sell: float = 0.0  # our eco towers' sell value at the end (engine.towers.sell_value: trunc(spent x modifier))
    lives_before: int = 0
    lives_lost: int = 0
    dead: bool = False
    death_tick: int | None = None
    payouts: tuple[int, ...] = ()
    cash_at_payouts: tuple[float, ...] = ()
    round_starts: tuple[int, ...] = ()
    bought: int = 0
    rejected: tuple[str, ...] = ()
    end_tick: int = 0
    ticks: int = 0
    forks: int = 1
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"set": self.set_key, "verdict": self.verdict, "cash": round(self.cash, 2),
                "income": round(self.income, 2), "uncollected": round(self.uncollected, 2),
                "expired": round(self.expired, 2), "collected": round(self.collected, 2), "bank": round(self.bank, 2),
                "sell": round(self.sell, 2),
                "lives_lost": self.lives_lost, "dead": self.dead, "death_tick": self.death_tick,
                "round_starts": list(self.round_starts), "bought": self.bought, "rejected": list(self.rejected),
                "end_tick": self.end_tick, "ticks": self.ticks, "note": self.note}


@dataclass(slots=True)
class RushVuln:
    """One opponent plan: its no-reaction fork, the cheapest reaction set that held it, and the final verdict under
    the armed set (``outcome``; ``inferred`` says how a verdict without its own fork was obtained)."""

    plan: RushPlan
    base: ForkOutcome | None = None
    held_by: str | None = None  # "none" (no reaction needed), a reaction-set key, or None (nothing held it)
    outcome: ForkOutcome | None = None
    verdict: str = "pending"  # final, under the armed set
    tried: dict[str, str] = field(default_factory=dict)  # set key -> verdict
    inferred: str = ""

    @property
    def held(self) -> bool:
        return self.verdict == HELD

    def severity(self) -> tuple:
        o = self.outcome or self.base
        rank = {"dead": 0, "broken": 1, "error": 2, "unresolved": 3}.get(self.verdict, 9)
        leak = o.leak_tick if o is not None and o.leak_tick is not None else 1 << 60
        lost = -(o.lives_lost if o is not None else 0)
        return (rank, leak, lost, self.plan.cost, self.plan.key)

    def as_dict(self) -> dict[str, Any]:
        o = self.outcome or self.base
        return {"plan": self.plan.key, "cost": round(self.plan.cost, 2), "rbe": self.plan.rbe,
                "verdict": self.verdict, "held_by": self.held_by, "inferred": self.inferred,
                "lives_lost": o.lives_lost if o else None, "leak_tick": o.leak_tick if o else None,
                "offset": o.offset if o else None, "offsets": [list(x) for x in o.offsets] if o else [],
                "tried": dict(self.tried)}


@dataclass(slots=True)
class VulnReport:
    tick: int
    me: int
    tolerance: int
    armed: tuple[Reaction, ...]
    vulns: list[RushVuln]  # every evaluated plan, worst first
    catalogue: tuple[str, ...] = ()
    forks: int = 0
    ticks: int = 0
    wall_s: float = 0.0
    exhausted: bool = False
    plans_total: int = 0
    opp_cash: float = 0.0
    gate_rbe: float = 0.0  # the policy's trigger threshold in every fork (and in the live arming)
    #: the arming's trigger used by every fork of this think; the live player arms the result with it
    trigger: Trigger | None = None
    baseline_lost: int = 0  # natural leaks without a rush (the allowance on top of the tolerance)
    #: (ticks after the fork point, lives lost so far) at every leak of the baseline (M1: a plan's allowance is the
    #: baseline's loss before the plan's horizon ends)
    baseline_leaks: tuple[tuple[int, int], ...] = ()
    already: bool = False  # we die without any rush
    trace: list[dict[str, Any]] = field(default_factory=list)  # one record per fork
    #: plans the budget left without a verdict: no fork and no inference (key), or held without reactions while
    #: the armed set's targeting change (which can hurt) was not forked on them (``key [armed]``)
    unjudged: list[str] = field(default_factory=list)

    @property
    def armed_key(self) -> str:
        return reaction_set_key(self.armed)

    @property
    def failing(self) -> list[RushVuln]:
        return [v for v in self.vulns if v.verdict in NOT_HELD]

    @property
    def complete(self) -> bool:
        """Every enumerated plan has a verdict (its own fork or a pruning inference): a budget cut skipped none."""
        return not self.unjudged and len(self.vulns) >= self.plans_total

    @property
    def safe(self) -> bool:
        """No judged plan fails **and** every plan was judged (an exhausted report is never safe)."""
        return not self.failing and self.complete

    @property
    def status(self) -> str:
        """"safe", "unsafe" (a judged plan fails) or "unresolved" (none fails, but the budget left plans unjudged:
        consumers neither clear a danger nor act on a hold)."""
        if self.failing:
            return "unsafe"
        return "safe" if self.complete else "unresolved"

    def as_dict(self) -> dict[str, Any]:
        return {"tick": self.tick, "me": self.me, "tolerance": self.tolerance, "armed": self.armed_key,
                "trigger": self.trigger.as_dict() if self.trigger is not None else None,
                "safe": self.safe, "status": self.status, "complete": self.complete,
                "baseline_lost": self.baseline_lost, "already": self.already, "forks": self.forks,
                "ticks": self.ticks, "wall_s": round(self.wall_s, 4),
                "exhausted": self.exhausted, "plans_total": self.plans_total, "evaluated": len(self.vulns),
                "unjudged": list(self.unjudged), "catalogue": list(self.catalogue),
                "vulns": [v.as_dict() for v in self.vulns]}


@dataclass(frozen=True, slots=True)
class VulnBudget:
    """Work budget of one think, in forks (and optionally simulated ticks), never wall time."""

    max_forks: int = 24
    max_ticks: int | None = 60000
    max_pairs: int = 3  # two-reaction sets tried after the singles
    verify_armed: bool = True  # fork the needing plans with the armed set (else inferred)
    prune: bool = True
    baseline: bool = True  # one no-rush fork: its natural leaks are allowed on top of the tolerance


# ------------------------------------------------------------------------------------------------------------------
# the fork machinery
# ------------------------------------------------------------------------------------------------------------------

def plain_prices(state: "MatchState", sender: int, gd: "GameData") -> dict[str, float]:
    """``{bloonset: price}`` of ``sender``'s plain sends (no camo / regrow) at its round on ``state`` (the engine
    quote; locked bloonsets included): the power gate's price table."""
    from bloonsim.analysis.sends import catalogue

    return {v.bloonset: float(v.cost) for v in catalogue(state, sender, gd, include_locked=True,
                                                          modifiers=((False, False),))}


def eco_stream(policy: ReactionPolicy, state: "MatchState", me: int, gd: "GameData", *, horizon_s: float = 90.0,
               max_back: int = 3) -> list[tuple[int, str]]:
    """The opponent's expected eco sends from the fork point ``state.tick`` on (DESIGN "Eco stream in forks"): the
    eco waves the live policy saw on our track (``ReactionPolicy.stream``: first spawn tick, bloonset; from
    ``Observation.own_field_sends``) in the last ``cfg.eco_window_s`` replayed at that period through ``horizon_s``,
    as (purchase tick, bloonset): purchase = expected first spawn - network latency - the send's first-spawn delay
    (into an empty queue), only purchases at or after the fork point (earlier ones are in flight or queued: in the
    state when visible). An eco wave: a plain bloonset buying >= ``cfg.eco_min_ratio`` income per dollar (the cash
    model's eco rule). A window whose eco waves cost more than the opponent's income over it is a rush paid from the
    bank, not a stream: the window before it is used instead (up to ``max_back`` windows). Empty with
    ``cfg.eco_forks`` off or nothing seen. Reads only the policy's Observation memory and the (belief) state."""
    cfg = policy.cfg
    stream = getattr(policy, "stream", None)
    if not getattr(cfg, "eco_forks", False) or not stream:
        return []
    from bloonsim.analysis._core import secs_to_ticks
    from bloonsim.analysis.sends import catalogue, sender_view
    from bloonsim.match.observation import sent_first_delay, sent_start, sent_step

    T = int(state.tick)
    W = max(6, secs_to_ticks(float(cfg.eco_window_s)))
    opp = 1 - int(me)
    cat = {v.bloonset: v for v in catalogue(state, opp, gd, include_locked=True, modifiers=((False, False),))}

    def eco(bs: str) -> bool:
        v = cat.get(bs)
        return v is not None and v.cost > 0 and float(v.eco) / float(v.cost) >= float(cfg.eco_min_ratio) - 1e-9

    period = float(gd.rules.give_cash_timer) or 6.0
    cap = max(0.0, float(state.players[opp].income)) * float(cfg.eco_window_s) / period
    rows: list[tuple[int, str]] = []
    k = 0
    for k in range(1, max(1, int(max_back)) + 1):
        lo, hi = T - k * W, T - (k - 1) * W
        win = sorted((int(f), str(b)) for f, b in stream if lo <= int(f) < hi and eco(str(b)))
        if win and sum(float(cat[b].cost) for _, b in win) <= cap + 1e-6:
            rows = win
            break
    if not rows:
        return []
    lat = int(sender_view(state, opp, gd).latency_ticks)
    end = T + secs_to_ticks(float(horizon_s))
    delay = {b: sent_first_delay(sent_step(int(cat[b].quantity), float(cat[b].interval)),
                                 sent_start(float(cat[b].interval))) for _, b in rows}
    out: list[tuple[int, str]] = []
    j = k
    while rows[0][0] + j * W < end:
        for f, b in rows:
            fe = f + j * W
            if fe >= end:
                break
            p = fe - lat - delay[b]
            if p >= T:
                out.append((p, b))
        j += 1
    return sorted(out)


def _first_spawned(gd: "GameData", w: Any) -> bool:
    """A queued sent wave has put at least one bloon on the track (``Observation.own_field_sends`` lists it)."""
    try:
        q = int(gd.send(w.bloonset).quantity)
    except KeyError:
        return True
    return int(w.remaining_count) < q


def _ticks_to_first_spawn(w: Any) -> int:
    """Ticks until the head's next spawn, counting the next tick as 1 (``engine.spawning.tick_wave`` without interval
    modifiers)."""
    return _ticks_to_spawn(float(w.timer), float(w.interval))


def _ticks_to_spawn(timer: float, interval: float) -> int:
    """:func:`_ticks_to_first_spawn` from the wave's ``timer`` and ``interval``."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    t, step = timer, interval
    for j in range(1, 10_000_000):
        t = f32(t + DT)
        if t >= step:
            return j
    return 1


def _head_state(h: tuple) -> tuple[bool, int | None]:
    """[C10-7] The head-wave predicate of :meth:`VulnForker.run_vuln` on a ``Rollout.queue_head`` tuple ``(bloonset,
    remaining_count, quantity, timer, interval, any_interval_modifier)``: (``_first_spawned``, the ticks until its
    first spawn by ``_ticks_to_first_spawn`` or None when it has spawned or an interval modifier makes the recurrence
    inexact)."""
    _bs, rem, q, timer, interval, mod = h
    if q is None or int(rem) < q:  # _first_spawned (a bloonset that is not a send counts as spawned)
        return True, None
    return False, (None if mod else _ticks_to_spawn(float(timer), float(interval)))


class VulnForker(KillFinder):
    """Forks of the opponent's plans against our field ``me`` with our reaction policy (module docstring).

    ``next_decision``/``period``: the live player's decision ticks (``next_decision + k * period``);
    ``stamp_delay``: ticks between a decision and the tick its actions apply (the match runner's
    ``reaction_delay_ticks``); ``defender_cash_bonus``: extra cash for us (a defence candidate's price)."""

    def __init__(self, state: "MatchState", me: int, gd: "GameData", *, sim_s: float = 15.0,
                 attacker_cash: float | None = None, tolerance: int = 0, next_decision: int | None = None,
                 period: int = 6, stamp_delay: int = 0, strip_attacker: bool = False, require_native: bool = True,
                 defender_cash_bonus: float = 0.0, executor: Any = None, escalate: float = 0.0) -> None:
        from bloonsim.fork.pool import seal_recipe

        super().__init__(state, me, gd, sim_s=sim_s, reactions=(), strip_attacker=strip_attacker,
                         require_native=require_native, attacker_cash=attacker_cash, executor=executor,
                         escalate=escalate)
        # [live-resident] this constructor's recipe (the root and derive ops found by KillFinder.__init__)
        self._recipe = replace(self._recipe, cls=VulnForker, ctor_kwargs=dict(
            me=me, sim_s=sim_s, attacker_cash=attacker_cash, tolerance=tolerance, next_decision=next_decision,
            period=period, stamp_delay=stamp_delay, strip_attacker=strip_attacker, require_native=require_native,
            defender_cash_bonus=defender_cash_bonus, escalate=escalate), post_ops=[])
        if defender_cash_bonus:
            self._ms.players[me].cash = float(self._ms.players[me].cash) + float(defender_cash_bonus)
            self.base.invalidate()
        self.tolerance = max(0, int(tolerance))
        self.allowance = 0  # natural leaks of the no-rush baseline (set by find_vulnerabilities)
        #: power scarcity: no-reaction forks ("none") of a plan run past "broken" to tell a lethal plan ("dead",
        #: which may spend a reserved power use) from one merely over the tolerance (set before the first fork)
        self.lethal_check = False
        #: [dec-fork-horizon] the fix grid's forks of a plan run on past "broken" for at most this many ticks (0: they
        #: stop at the break), recording every leak (``ForkOutcome.leaks``), so that candidates that do not hold are
        #: ranked by the lives they lose, not by the break all of them reach (:func:`fix_with_reactions`); the verdict
        #: stays "broken" (or "dead" when the run dies). Set before the first fork (shipped with the forker's spec)
        self.past_break_ticks = 0
        #: the opponent's expected eco sends (absolute purchase tick, bloonset): :meth:`set_eco_stream`
        self._eco: tuple[tuple[int, str], ...] = ()
        self._eco_occ: dict[str, int] = {}  # bloonset -> queue occupancy ticks of the eco waves
        #: [def-stream] his observed send stream replayed in every fork (absolute purchase tick, bloonset):
        #: :meth:`set_his_stream`
        self._his_stream: tuple[tuple[int, str], ...] = ()
        self._his_retry = 1
        self.period = max(1, int(period))
        self.next_decision = int(self.tick0 + self.period if next_decision is None else next_decision)
        self.stamp_delay = max(0, int(stamp_delay))
        d, a = self.side, self.attacker
        # waves already queued (the head has started) or in flight toward us at the fork point, in arrival order
        q = self._ms.sides[d].spawner.send_queue
        # (RBE, bloonset) of each wave: the policy's view carries both (RBE gate; class / price triggers)
        self._pre = [(send_rbe(gd, w.bloonset), str(w.bloonset)) for w in q]
        self._pre += [(send_rbe(gd, m.payload["bloonset"]), str(m.payload["bloonset"])) for m in self._ms.network
                      if m.kind == "sent_wave" and m.sender == a]
        # started = its first bloon is on our track (what the live policy has seen: Observation.own_field_sends)
        self._pre_started = 1 if q and _first_spawned(gd, q[0]) else 0
        self._pre_arrived = len(q)
        #: our actions already pending at the fork point (seq, action): e.g. the reaction the live policy issued at
        #: this decision (stamped into the belief state, I2). Their results reach the fork's policy at its next
        #: decision, as ``Observation.action_results`` reach the live one (its ``waiting`` clears, refusals retry)
        self._own_pending = [(int(sa.seq), sa.action) for sa in self._ms.pending_actions if sa.player == d]
        seal_recipe(self)

    def set_eco_stream(self, rows: Iterable[tuple[int, str]]) -> None:
        """The opponent's eco sends every fork buys alongside its plan (``rows``: absolute purchase tick, bloonset;
        :func:`eco_stream`): until the plan's last purchase (the no-rush baseline: to its horizon), a ``queue_full``
        refusal retried on the next tick. The attacker gets their plain price as extra cash (eco is paid from income,
        not from the cash the plans were built for). Call it before the first fork (the pool ships the forker then).
        Recorded in the recipe (``("eco_stream", rows)``): a worker replays it on the rebuilt forker."""
        from bloonsim.fork.pool import recipe_op

        assert self._session is None, "set_eco_stream before the first fork"
        rows = tuple(sorted((int(t), str(b)) for t, b in rows))
        with recipe_op(self, ("eco_stream", rows)):
            self._eco = rows
            self._eco_occ: dict[str, int] = {}
            if rows:
                from bloonsim.analysis.sends import catalogue

                cat = {v.bloonset: v for v in catalogue(self._ms, self.attacker, self.gd, include_locked=True,
                                                         modifiers=((False, False),))}
                self._eco_occ = {b: int(cat[b].occupancy_ticks) if b in cat else 0 for _, b in rows}
                bonus = sum(float(cat[b].cost) if b in cat else 0.0 for _, b in rows)
                if bonus > 0:
                    pl = self._ms.players[self.attacker]
                    pl.cash = float(pl.cash) + bonus
                    self.base.invalidate()

    def set_his_stream(self, rows: Iterable[tuple[int, str]], retry_ticks: int = 1) -> float:
        """[def-stream] The opponent's observed send stream every :meth:`run_plan` fork plays (``rows``: absolute
        purchase tick, bloonset; ``lab.defence.his_stream_rows``): each row is a plain ``SendBloons`` of the attacker
        submitted at its tick (a row before the fork start at the start), a ``queue_full`` refusal retried on the next
        tick, rows at or after the fork's end tick not sent (unlike :meth:`set_eco_stream`, not cut at the plan's last
        purchase). The attacker gets their plain price as extra cash (the stream is what he was seen paying for; the
        cash the plans were built for stays theirs). ``retry_ticks`` (> 1): a stream send refused ``queue_full`` is
        submitted again that many ticks later and the fork steps in its normal chunks meanwhile (1: the next tick,
        with the one-tick step after every send, as the plan's sends; measured 2026-11-13 on the smoke game's t4002
        root: 1,120 steps and 6,223 submits per threat fork against 71 and 20 without the stream, the fork's ticks
        +1 %). Call it before the first fork. Recorded in the recipe (``("his_stream", rows, retry_ticks)``): a
        worker replays it on the rebuilt forker. Returns the cash added."""
        from bloonsim.fork.pool import recipe_op

        assert self._session is None, "set_his_stream before the first fork"
        rows = tuple(sorted((int(t), str(b)) for t, b in rows))
        bonus = 0.0
        with recipe_op(self, ("his_stream", rows, max(1, int(retry_ticks)))):
            self._his_stream = rows
            self._his_retry = max(1, int(retry_ticks))
            if rows:
                from bloonsim.analysis.sends import catalogue

                cat = {v.bloonset: v for v in catalogue(self._ms, self.attacker, self.gd, include_locked=True,
                                                         modifiers=((False, False),))}
                bonus = sum(float(cat[b].cost) if b in cat else 0.0 for _, b in rows)
                if bonus > 0:
                    pl = self._ms.players[self.attacker]
                    pl.cash = float(pl.cash) + bonus
                    self.base.invalidate()
        return bonus

    def horizon_end(self, plan: RushPlan | None) -> int:
        """The B1 horizon, plus the queue time of the eco waves bought before the plan's last purchase (they take
        the queue ahead of or between the plan's waves: without it an eco stream cuts every rush short)."""
        end = super().horizon_end(plan)
        if getattr(self, "_eco", ()) and plan is not None and plan.purchase_ticks:
            cut = plan.purchase_ticks[-1]
            occ = getattr(self, "_eco_occ", {})
            end += sum(occ.get(b, 0) for t, b in self._eco if self.tick0 <= t <= cut)
        return end

    def vuln_job(self, plan: RushPlan | None, policy: ReactionPolicy | None, *, set_key: str = "none",
                 end_tick: int | None = None, allowance: int | None = None) -> Any:
        """The :class:`~.forkpool.ForkJob` of :meth:`run_vuln` (``policy``: a fork copy; ``allowance``: default
        the forker's current one)."""
        from bloonsim.fork.pool import ForkJob

        return ForkJob(kind="vuln", plan=plan, policy=policy, set_key=set_key, end_tick=end_tick,
                       allowance=int(self.allowance if allowance is None else allowance), **self._shadow_fields(plan))

    def run_vuln(self, plan: RushPlan | None, policy: ReactionPolicy | None, *, set_key: str = "none",
                 end_tick: int | None = None, reference: bool = False, shadow_ref: Any = None) -> ForkOutcome:
        """Fork the base state, play ``plan`` (None = no rush) with ``policy`` (a fork copy, mutated) deciding at
        the player's decision ticks, and judge it (``end_tick`` overrides the horizon). A fork loses more than the
        tolerance when it loses more than ``tolerance + allowance`` lives (``allowance``: the no-rush baseline's
        natural leaks). [C10-1b] ``reference`` / ``shadow_ref``: :meth:`KillFinder.run` (a baseline that stops early
        keeps stepping, without its policy, to its horizon so that the reference covers the plans' horizons; its
        outcome is taken before). A shadow run that is marked invalid is run again on both fields with a copy of
        ``policy`` taken before the attempt (the caller's ``policy`` object then holds the discarded run's state)."""
        from bloonsim.fast import NativeRequired
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.match.actions import ActivatePower, CollectAt, SendBloons
        from bloonsim.analysis._core import BLOON_BOOST
        from bloonsim.fork.killfinder import (_ShadowStop, check_shadow, shadow_learned, shadow_note,
                                                  shadow_rollout)

        d, a = self.side, self.attacker
        end = self.horizon_end(plan) if end_tick is None else int(end_tick)
        record_ref = bool(reference) and plan is None
        r, sh = shadow_rollout(self.base, a, end, record_ref, shadow_ref,
                               shadow_ref is not None and shadow_learned(self, plan))
        spare = policy.fork_copy() if sh == "on" and policy is not None else None  # for the two-field re-run
        start = r.tick
        lives0 = r.lives(d)
        tol = self.tolerance + self.allowance
        ev: list[tuple[int, int, Any, Any]] = []  # (tick, order, action, kind)
        if plan is not None:
            for i, (so, t) in enumerate(zip(plan.sends, plan.purchase_ticks)):
                ev.append((t, i, SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow), ("send", i)))
            if plan.boost_tick is not None:
                # [dec-powers] the attacker's own boost power (KillFinder.boost_power: a variant in its loadout)
                ev.append((plan.boost_tick, len(plan.sends), ActivatePower(getattr(self, "boost_power", BLOON_BOOST)),
                           ("boost", 0)))
        eco_rows = getattr(self, "_eco", ())
        if eco_rows:  # the opponent's eco stream (set_eco_stream): until the plan's last purchase
            cut = end if plan is None else (plan.purchase_ticks[-1] if plan.purchase_ticks else start - 1)
            for j, (t, bs) in enumerate(eco_rows):
                if start <= t <= cut and t < end:
                    ev.append((t, 100_000 + j, SendBloons(bs), ("eco", j)))
        his_rows = tuple(getattr(self, "_his_stream", ()))
        his_retry = max(1, int(getattr(self, "_his_retry", 1) or 1))
        pol_stream = getattr(policy, "his_stream", None) if policy is not None else None
        if pol_stream is not None:
            # M3 (decision design 2026-11-13 §1.3): a line policy carries its own stream of his (the line forks'
            # ``line_stream_window_ticks``), in place of the forker's; its price was added to his cash at the clone
            his_rows = tuple((int(t), str(b)) for t, b in pol_stream)
            his_retry = max(1, int(getattr(policy, "his_stream_retry", his_retry) or his_retry))
        for j, (t, bs) in enumerate(his_rows):
            # [def-stream] his observed stream (set_his_stream): a wave toward us like an eco wave, to the fork's end
            # (retry 1: an eco wave exactly; retry > 1: kind "his", a full queue retried his_retry ticks later)
            if int(t) < end:
                kd = ("eco", 200_000 + j) if his_retry <= 1 else ("his", 200_000 + j)
                ev.append((max(int(t), int(start)), 200_000 + j, SendBloons(bs), kd))
        ev.sort(key=lambda e: (e[0], e[1]))
        sent_total = len(plan.sends) if plan is not None else 0
        order = list(self._pre)  # (RBE, bloonset) of the waves toward us, in arrival order (FIFO queue)
        n_pre_flight = len(self._pre) - self._pre_arrived
        accepted = 0
        started_seen = self._pre_started
        # seq -> (order, action, kind); our actions pending at the fork point deliver their results to the policy
        out_seq: dict[int, tuple[int, Any, Any]] = {s: (-1, act, ("react", 0))
                                                     for s, act in getattr(self, "_own_pending", ())}
        bought = 0
        eco_n = 0
        rejected: list[str] = []
        reacted: list[tuple[int, str]] = []
        acted: list[list] = []  # M8: [tick, action, cash, accepted] per policy action (accepted set by its result)
        acted_ix: dict[int, int] = {}
        track: list[tuple] = []  # M8 round 5: (tick, cash, lives, income) at the policy's decision ticks
        # M9 (design §11): his side's policy in a line fork (the line policy's ``his_policy``, a fork copy): his field
        # sees our waves (the ones toward him at the fork point, then each send of ours accepted) and his leaks
        hp = getattr(policy, "his_policy", None) if policy is not None else None
        # round 7 item 2: (arrival tick on his field, RBE, bloonset): a wave counts as started on his field when it
        # arrives there (the send's transit, as the engine delivers it), not when we buy it
        his_waves: list[tuple[int, float, str]] = []
        his_results: list[tuple[Any, bool, Any]] = []
        his_seq: set[int] = set()
        dec_h = None
        # round 6 item 2: a line fork (a policy that ``collects``) collects bananas every this many ticks
        collect_every = int(getattr(policy, "collect_ticks", 0) or 0) if policy is not None else 0
        coll_next = 0
        coll_prev: dict[int, dict[int, tuple[float, float]]] = {}
        net_lat_ticks = 1
        his_lives_last: int | None = None
        # round 7 item 6: his side's quiet cadence (no event, no part asking); 0 = every period (round 6)
        his_quiet = int(getattr(hp, "quiet_ticks", 0) or 0) if hp is not None else 0
        if hp is not None:
            from bloonsim.constants import DT as _DT

            hq = self._ms.sides[a].spawner.send_queue
            t0 = int(self._ms.tick)
            his_waves = [(t0, send_rbe(self.gd, w.bloonset), str(w.bloonset)) for w in hq]  # on his field already
            his_waves += [(t0 + max(1, int(math.ceil((float(m.deliver_at) - float(self._ms.time)) / float(_DT)))),
                           send_rbe(self.gd, m.payload["bloonset"]), str(m.payload["bloonset"]))
                          for m in self._ms.network if m.kind == "sent_wave" and m.sender == d]
            try:
                net_lat_ticks = max(1, int(math.ceil(float(self._ms.config.unknowns.network_latency_s) / float(_DT))))
            except (AttributeError, TypeError, ValueError):
                net_lat_ticks = 1
            self.his_acts = 0
            self.his_decides = 0
        pol_results: list[tuple[Any, bool, str | None]] = []
        leak = death = None
        leaks: list[tuple[int, int]] = []  # baseline only: (ticks after the fork point, lives lost so far)
        # M1 (decision design 2026-11-13): a line policy's horizon is the start of a round (``stop_round``)
        stop_round = getattr(policy, "stop_round", None) if policy is not None else None
        stop: Any = StopWhen(lives_below=(None, lives0) if d == 1 else (lives0, None), round_reached=stop_round)
        broken_at = lives0 - tol  # lives below this: broken
        verdict = "unresolved"
        note = ""
        # power scarcity: a no-reaction fork runs on past "broken" (to "dead" or the horizon) when asked
        to_death = bool(getattr(self, "lethal_check", False)) and plan is not None and set_key == "none"
        # [dec-fork-horizon] the fix grid: a broken fork runs on for at most ``past`` ticks (to the horizon at most),
        # every leak recorded (lives lost by any tick: ``lost_by``)
        past = max(0, int(getattr(self, "past_break_ticks", 0) or 0)) if plan is not None and not to_death else 0
        broke = False
        break_at: tuple[int, int] | None = None  # past the break: (tick of the break, lives lost then)
        cut = False  # the loop ended at ``end`` (ForkOutcome.horizon_cut)
        ei = 0
        dec = self.next_decision
        while dec < start:
            dec += self.period
        if hp is not None:
            dec_h = dec

        def sends_in() -> bool:
            return bought + len(rejected) >= sent_total and not any(k[0] == "send" for _, _, k in out_seq.values())

        def gone() -> bool:
            return r.queue_len(d) == 0 and r.inflight_sends(a) == 0 and not r.sent_alive(d)

        head_pred = [-1, -1]  # [wave index, predicted first-spawn tick] of the head not yet seen spawning

        def head_spawned(idx: int, now: int) -> bool:
            """Whether the head (wave ``idx`` in arrival order) has put its first bloon on our track before tick
            ``now`` (``Observation.own_field_sends`` at ``now`` lists it). [C10-7] Read through ``Rollout.queue_head``
            (natively, without an export; from the Python state when the fork is not native); when it has not, its
            first spawn tick is predicted with the float32 recurrence (exact without an interval spawn modifier: none
            in Boosts Only; with one, every decision reads the head again)."""
            if head_pred[0] == idx and head_pred[1] >= now:
                return False
            spawned, ticks = _head_state(r.queue_head(d))
            if spawned:
                return True
            head_pred[0], head_pred[1] = idx, -1
            if ticks is not None:
                head_pred[1] = now + ticks - 1
            return False

        def started_now(now: int) -> list[tuple[int, str]]:
            """(RBE, bloonset) of the waves whose first bloon appeared on our track since the previous decision (in
            arrival order: waves never interleave)."""
            nonlocal started_seen
            arrived = self._pre_arrived + n_pre_flight + accepted - r.inflight_sends(a)
            ql = r.queue_len(d)
            popped = arrived - ql  # finished spawning
            st = popped
            if ql > 0 and started_seen <= popped < len(order) and head_spawned(popped, now):
                st = popped + 1
            st = max(started_seen, min(st, len(order)))
            new = order[started_seen:st]
            started_seen = st
            return new

        # round 11 (``opponent.danger``): the deep RBE of a field (bloons past ``react_progress`` of the route), read
        # while sends are alive on it, at most every ``danger_check_ticks`` (the last reading carried between reads; 0
        # once no send is alive there), for a policy in danger mode on that field
        deep_memo: dict[int, list] = {}

        def deep_of(side_x: int, now: int, progress: float) -> float:
            m = deep_memo.setdefault(int(side_x), [-10 ** 9, 0.0])
            if not r.sent_alive(int(side_x)):
                m[1] = 0.0
                return 0.0
            if now - int(m[0]) >= int(danger_check):
                m[0] = int(now)
                try:
                    from bloonsim.opponent.danger import obs_deep_rbe

                    ob = r.observe(int(side_x), since_tick=now)
                    m[1] = float(obs_deep_rbe(ob, float(progress)) or 0.0)
                except Exception:  # noqa: BLE001 - no observation: the last reading
                    pass
            return float(m[1])

        rx_d = getattr(policy, "react", policy) if policy is not None else None
        danger_d = bool(getattr(rx_d, "danger_mode", False))
        danger_h = bool(getattr(hp, "danger_mode", False)) if hp is not None else False
        danger_check = int(getattr(rx_d, "danger_check_ticks", 0) or getattr(hp, "danger_check_ticks", 0) or 30)

        try:
            while True:
                if r.over:
                    break
                now = r.tick
                if now >= end:
                    cut = True
                    break
                sent_now = False
                while ei < len(ev) and ev[ei][0] <= now:
                    _, o, act, kind = ev[ei]
                    sa = r.submit(a, act)
                    out_seq[sa.seq] = (o, act, kind)
                    sent_now = sent_now or kind[0] in ("send", "eco")
                    ei += 1
                active = policy is not None and not policy.idle
                if active and now >= dec:
                    new_waves = started_now(now)
                    # [dec-react-cash] the defender's cash: the policy holds a reaction its cash does not cover, as
                    # the live player's does (fork == live)
                    # [overkill MODEL] a policy binding a tower it placed (an opponent type's new-tower chain) reads
                    # the side's tower ids (an export, only while it waits for one)
                    tw = (frozenset(int(i) for i in r.state.sides[d].towers)
                          if getattr(policy, "wants_towers", False) else None)
                    view = ReactionView(tick=now, lives=r.lives(d), started=[w[0] for w in new_waves],
                                        results=pol_results, names=[w[1] for w in new_waves], cash=r.cash(d),
                                        towers=tw,
                                        deep_rbe=(deep_of(d, now, float(getattr(rx_d, "danger_progress", 0.6)))
                                                  if danger_d else None))
                    pol_results = []
                    if len(track) < 600:
                        # M8 round 5 items 4-5: the line's own trajectory at its decision ticks (our cash, lives,
                        # income per payout): the live position is compared with it at the same tick while followed
                        track.append((int(now), round(float(view.cash or 0.0), 1), int(view.lives),
                                      round(float(r.income(d)), 2)))
                    if getattr(policy, "cont_hold_rush", False):
                        # round 8 item 1: a send of his queued / in flight toward us or alive on our field
                        policy.rush_on = bool(r.queue_len(d) > 0 or r.inflight_sends(a) > 0 or r.sent_alive(d))
                    if getattr(policy, "wants_state", False):
                        # follow-up item 5: the line's reaction re-armed on the fork's own board (a thunk: the
                        # state is exported only when it re-arms)
                        policy.see_state(lambda: r.state, view)
                    for act in policy.decide(view):
                        sa = r.submit(d, act, at_tick=now + self.stamp_delay)
                        out_seq[sa.seq] = (-1, act, ("react", 0))
                        reacted.append((now + self.stamp_delay, repr(act)))
                        acted_ix[int(sa.seq)] = len(acted)
                        acted.append([now + self.stamp_delay, act, float(view.cash or 0.0), None])
                    while dec <= now:
                        dec += self.period
                    active = not policy.idle
                if collect_every and now >= coll_next:
                    # round 6 item 2: the fork collects bananas as the live player does (search.player.RootPlayer
                    # ._bananas: settled or near expiry), both sides when his side plays (M9)
                    coll_next = now + collect_every
                    for side_c in ((d, a) if hp is not None else (d,)):
                        try:
                            ob = r.observe(side_c, since_tick=now)  # the board only: no event history re-read
                            cols = getattr(getattr(ob, "my_board", None), "collectables", None) or ()
                        except Exception:  # noqa: BLE001 - no observation: no collection this tick
                            cols = ()
                        prev = coll_prev.get(side_c, {})
                        seen: dict[int, tuple[float, float]] = {}
                        clicks: list[tuple[float, float]] = []
                        for c in cols:
                            seen[int(c.id)] = (float(c.x), float(c.y))
                            p = prev.get(int(c.id))
                            settled = p is not None and abs(float(c.x) - p[0]) + abs(float(c.y) - p[1]) <= 1.5
                            if not (settled or float(c.expires_in) <= 2.0):
                                continue
                            if any(abs(float(c.x) - x) + abs(float(c.y) - y) <= 12.0 for x, y in clicks):
                                continue
                            clicks.append((float(c.x), float(c.y)))
                        coll_prev[side_c] = seen
                        for x, y in clicks:
                            r.submit(side_c, CollectAt(x, y))
                # round 7 item 6: his side decides on an event (a wave of ours arrived on his field, a leak there, a
                # result of his actions), when a part asks (``HisSidePolicy.wake``), else every ``his_quiet`` ticks
                # (his economy and cash-held purchases): not every period
                # round 11: in danger mode the depth of our bloons on his field is an event too (``opponent.danger``)
                deep_h = (deep_of(a, now, float(getattr(hp, "danger_progress", 0.6)))
                          if hp is not None and danger_h else None)
                ev_h = hp is not None and dec_h is not None and (
                    bool(his_results) or any(int(w[0]) <= now for w in his_waves)
                    or (his_lives_last is not None and r.lives(a) < his_lives_last)
                    or (deep_h is not None and deep_h + 1e-9 >= float(getattr(hp, "danger_rbe", 60.0))))
                if hp is not None and dec_h is not None and (now >= dec_h or ev_h):
                    # M9: his side decides on his own field (his lives, his cash, our waves since the last decision)
                    tw_h = (frozenset(int(i) for i in r.state.sides[a].towers)
                            if getattr(hp, "wants_towers", False) else None)
                    due_h = [w for w in his_waves if int(w[0]) <= now]  # round 7 item 2: arrived on his field
                    his_waves = [w for w in his_waves if int(w[0]) > now]
                    view_h = ReactionView(tick=now, lives=r.lives(a), started=[w[1] for w in due_h],
                                          results=his_results, names=[w[2] for w in due_h], cash=r.cash(a),
                                          towers=tw_h, deep_rbe=deep_h)
                    his_results = []
                    self.his_decides = int(getattr(self, "his_decides", 0)) + 1
                    for act in hp.decide(view_h):
                        sa = r.submit(a, act, at_tick=now + self.stamp_delay)
                        out_seq[sa.seq] = (-1, act, ("his_pol", 0))
                        his_seq.add(int(sa.seq))
                        self.his_acts = int(getattr(self, "his_acts", 0)) + 1
                    his_lives_last = r.lives(a)
                    wk = hp.wake(now, int(self.period)) if his_quiet > 0 else now + int(self.period)
                    cand_h = [now + his_quiet if his_quiet > 0 else now + int(self.period)]
                    if wk is not None:
                        cand_h.append(int(wk))
                    if his_waves:
                        cand_h.append(min(int(w[0]) for w in his_waves))
                    dec_h = max(now + 1, min(cand_h))
                    if hp.idle:
                        dec_h = None
                nxt = ev[ei][0] if ei < len(ev) else end
                if active:
                    nxt = min(nxt, dec)
                if dec_h is not None:
                    nxt = min(nxt, dec_h)
                    if danger_h and r.sent_alive(a):  # round 11: his side reads the depth of our bloons
                        nxt = min(nxt, now + int(danger_check))
                if collect_every:
                    nxt = min(nxt, coll_next)
                if sends_in():
                    nxt = min(nxt, now + CHECK_TICKS)
                if sent_now:
                    nxt = now + 1  # a refused send (full queue) is retried on the next tick, as a live sender does
                n = max(1, min(nxt, end) - now)
                r.step(n, stop=stop)
                check_shadow(r)  # [C10-1b] a marked shadow fork: re-run on both fields (below)
                if stop_round is not None and r.stopped == "round":
                    cut = True  # the line's horizon: the round started
                    break
                if out_seq:
                    for seq, ok, why in r.poll_results():
                        item = out_seq.pop(seq, None)
                        if item is None:
                            continue
                        o, act, kind = item
                        if kind[0] == "send":
                            if ok:
                                bought += 1
                                accepted += 1
                                order.append((send_rbe(self.gd, act.bloonset), str(act.bloonset)))
                            elif why == "queue_full":
                                ev.insert(ei, (r.tick, o, act, kind))
                            else:
                                rejected.append(f"{act.bloonset}:{why}")
                        elif kind[0] == "eco":  # a wave toward us like any other (arrival order); no plan send
                            if ok:
                                accepted += 1
                                eco_n += 1
                                order.append((send_rbe(self.gd, act.bloonset), str(act.bloonset)))
                            elif why == "queue_full":
                                ev.insert(ei, (r.tick, o, act, kind))
                        elif kind[0] == "his":  # [def-stream] a stream wave; a full queue: his_retry ticks later
                            if ok:
                                accepted += 1
                                eco_n += 1
                                order.append((send_rbe(self.gd, act.bloonset), str(act.bloonset)))
                            elif why == "queue_full":
                                from bloonsim.fork.killfinder import _insert_event

                                # the run_vuln events are (tick, order, action, kind): _insert_event keys on [0], [1]
                                _insert_event(ev, ei, (int(r.tick) + his_retry, o, act, kind))
                        elif kind[0] == "react":
                            pol_results.append((act, bool(ok), why))
                            ix = acted_ix.pop(int(seq), None)
                            if ix is not None:
                                acted[ix][3] = bool(ok)
                            if ok and hp is not None and isinstance(act, SendBloons):
                                # M9 / round 7 item 2: it reaches his field one transit later (the recorded
                                # transit of the send, else the network latency, as match.sends.buy_send posts it)
                                tt = getattr(act, "transit_ticks", None)
                                arr = int(r.tick) + (max(1, int(tt)) if tt is not None else net_lat_ticks)
                                his_waves.append((arr, send_rbe(self.gd, act.bloonset), str(act.bloonset)))
                                if dec_h is not None:
                                    dec_h = min(dec_h, arr)
                                elif not hp.idle:
                                    dec_h = arr
                        elif kind[0] == "his_pol":
                            his_results.append((act, bool(ok), why))
                        elif not ok and kind[0] == "boost":
                            note = f"boost refused: {why}"
                if r.stopped is not None and r.stopped.startswith("lives"):
                    if leak is None:
                        leak = r.tick - 1
                    if plan is None or past:  # the no-rush baseline records every leak (M1: per-plan allowance)
                        leaks.append((r.tick - 1 - start, lives0 - r.lives(d)))
                    if r.lives(d) < broken_at:
                        if not to_death and not past:
                            verdict = "broken"
                            break
                        if past and break_at is None:
                            break_at = (r.tick - 1, lives0 - r.lives(d))
                            end = min(end, r.tick + past)
                        broke = True
                    nxt_stop = r.lives(d) if plan is None or broke or past else broken_at
                    stop = StopWhen(lives_below=(None, nxt_stop) if d == 1 else (nxt_stop, None),
                                    round_reached=stop_round)
                if r.over or r.game_over(d):
                    death = r.tick - 1
                    verdict = "dead"
                    break
                if (plan is not None and sends_in() and gone() and not (his_rows and ei < len(ev))
                        and not getattr(policy, "plan_free", False)):
                    # [def-stream] a fork that replays his stream runs on while a stream send is still to come;
                    # M3: a line fork (a ``plan_free`` policy) runs on to its horizon round, its policy deciding
                    verdict = HELD
                    break
            if verdict == "unresolved" and (plan is None or (sends_in() and gone())):
                verdict = HELD
            if verdict == HELD and lives0 - r.lives(d) > tol:
                verdict = "broken"
            if broke and verdict != "dead":
                verdict = "broken"
                if break_at is not None:
                    note = (note + "; " if note else "") + (f"past the break: {break_at[1]} lives at {break_at[0]}, "
                                                            f"{lives0 - r.lives(d)} at {r.tick}")
                else:
                    note = (note + "; " if note else "") + "lethal check: survives"
            if verdict == HELD and rejected:
                # M2: a send refused for good (not a full queue) means a weaker rush than the plan: never a hold
                verdict = "unresolved"
                note = (note + "; " if note else "") + f"send rejected: {','.join(rejected)}"
            cut = cut and verdict in ("broken", "unresolved") and not (sends_in() and gone())
        except NativeRequired as e:
            cut = False
            verdict, note = "error", f"NativeRequired: {e}"
        except _ShadowStop as e:  # [C10-1b] discard the shadow run: the same fork on both fields
            shadow_note(self, plan, False)  # the plan's other forks: two-field
            o = self.run_vuln(plan, spare, set_key=set_key, end_tick=end_tick)
            o.shadow, o.shadow_ticks = "fallback:" + e.reason, r.tick - start
            return o
        lives_end = r.lives(d)
        self.forks += 1
        self.ticks += r.tick - start
        out = ForkOutcome(verdict=verdict, set_key=set_key, lives_before=lives0,
                          lives_lost=max(0, lives0 - lives_end), leak_tick=leak, death_tick=death, end_tick=r.tick,
                          ticks=r.tick - start, bought=bought, rejected=tuple(rejected), reactions=tuple(reacted),
                          acted=tuple((int(t), a, float(c)) for t, a, c, ok in acted if ok), track=tuple(track),
                          note=note, leaks=tuple(leaks), eco=eco_n, horizon_cut=bool(cut))
        if sh:
            out.shadow = sh
            if sh == "on":
                out.shadow_ticks = out.ticks
                shadow_note(self, plan, True)
        if record_ref and r.shadow_slot is None and r.is_native:
            # the reference must cover the plans' horizons: a baseline that stopped early ("broken") keeps
            # stepping to its own horizon (no policy, no actions; its outcome is fixed above)
            try:
                if not r.over and r.tick < end:
                    r.step(end - r.tick)
                out.shadow_ref = r.reference()  # None when the fork left the C++ engine
            except NativeRequired:
                out.shadow_ref = None
        return out

    def econ_job(self, buys: Sequence[tuple[int, Any]], end_tick: int, set_key: str = "econ") -> Any:
        """The :class:`~.forkpool.ForkJob` of :meth:`run_econ` (the economy planner's fork: no rush, our purchases
        ``buys`` = (absolute tick, action) applied at their ticks, read back at ``end_tick``)."""
        from bloonsim.fork.pool import ForkJob

        return ForkJob(kind="econ", plan=None, set_key=str(set_key), end_tick=int(end_tick),
                       buys=tuple((int(t), a) for t, a in buys))

    def run_econ(self, buys: Sequence[tuple[int, Any]], end_tick: int, *, set_key: str = "econ") -> EconOutcome:
        """Fork the base state with no rush of his, stamp our ``buys`` (absolute tick, action; a tick in the past is
        the fork point) and run to ``end_tick`` (or our death), reading our cash right after every income payout
        (``analysis.eco.payout_ticks`` of the base's income timer: purchases never move it) and the round starts on
        the way; at the end one export reads our bananas (alive / expired since the fork point), the banks and the
        income (:class:`EconOutcome`)."""
        from bloonsim.analysis.eco import payout_ticks
        from bloonsim.engine.collectables import collectables_of
        from bloonsim.fast import NativeRequired
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.match.events import EventKind

        d = self.side
        r = self.base.clone()
        start = int(r.tick)
        end = max(start, int(end_tick))
        lives0 = int(r.lives(d))
        pl0 = self._ms.players[d]
        pays = payout_ticks(float(pl0.income_timer), start, end, period=float(self.gd.rules.give_cash_timer))
        seqs: dict[int, Any] = {}
        bought = 0
        rejected: list[str] = []
        cash_at: list[float] = []
        rounds: list[int] = []
        verdict, note, death = "econ", "", None
        try:
            for t, act in sorted(buys, key=lambda x: int(x[0])):
                sa = r.submit(d, act, at_tick=max(start, int(t)))
                seqs[int(sa.seq)] = act
            reads = [p + 1 for p in pays if p + 1 <= end]  # cash after the payout of tick p: read at tick p + 1
            ri = 0
            rnd = int(r.round)
            stop = StopWhen(round_reached=rnd + 1)
            while r.tick < end and not r.over:
                while ri < len(reads) and reads[ri] <= r.tick:
                    cash_at.append(float(r.cash(d)))
                    ri += 1
                nxt = min(reads[ri] if ri < len(reads) else end, end)
                r.step(max(1, nxt - r.tick), stop=stop)
                if r.stopped == "round":
                    rounds.append(int(r.tick))
                    rnd = int(r.round)
                    stop = StopWhen(round_reached=rnd + 1)
                if r.game_over(d):
                    death = int(r.tick) - 1
                    verdict = "dead"
                    break
            while ri < len(reads) and reads[ri] <= r.tick:
                cash_at.append(float(r.cash(d)))
                ri += 1
            for seq, ok, why in r.poll_results():
                act = seqs.pop(int(seq), None)
                if act is None:
                    continue
                if ok:
                    bought += 1
                else:
                    rejected.append(f"{type(act).__name__}:{why}")
            ms = r.state
            side = ms.sides[d]
            unc = sum(float(c.value) * float(c.money_multiplier) for c in collectables_of(side, d)
                      if not c.gives_lives)
            exp = col = 0.0
            for e in ms.events.events:
                if e.tick < start or e.player != d:
                    continue
                if e.kind is EventKind.COLLECTABLE_EXPIRED:
                    exp += float(e.data.get("value", 0.0))
                elif e.kind is EventKind.COLLECTED:
                    col += float(e.data.get("amount", 0.0))
            bank = sum(float(t.bank.balance) for t in side.towers.values() if getattr(t, "bank", None) is not None)
            from bloonsim.economy.sells import sell_values

            # the eco towers' sell-back (the kill finder's / sell_to_defend's rule: engine.towers.sell_value)
            sell = sum(v for _, v in sell_values(ms, self.gd, d, proceeds=False))  # the balances are ``bank``
            cash, income = float(r.cash(d)), float(r.income(d))
        except NativeRequired as e:
            return EconOutcome(set_key=set_key, verdict="error", note=f"NativeRequired: {e}", lives_before=lives0,
                               end_tick=int(r.tick), ticks=int(r.tick) - start)
        self.forks += 1
        self.ticks += int(r.tick) - start
        return EconOutcome(set_key=set_key, verdict=verdict, cash=cash, income=income, uncollected=unc, expired=exp,
                           collected=col, bank=bank, sell=sell, lives_before=lives0,
                           lives_lost=max(0, lives0 - int(r.lives(d))), dead=verdict == "dead", death_tick=death,
                           payouts=tuple(p for p in pays if p < r.tick), cash_at_payouts=tuple(cash_at),
                           round_starts=tuple(rounds), bought=bought, rejected=tuple(rejected),
                           end_tick=int(r.tick), ticks=int(r.tick) - start, note=note)

    # ---- [overhaul v2] the planner's candidate x branch fork (bloonsim/decision/plan/forks.py) ----
    def plan_job(self, ours: Sequence[tuple[int, Any]], his_plan: RushPlan | None, his_reactions: Sequence[str],
                 end_tick: int, set_key: str, his_delay: int = 0, *, me: int | None = None,
                 policy: ReactionPolicy | None = None, unbounded: bool = False,
                 tick_cap: int | None = None) -> Any:
        """The :class:`~.forkpool.ForkJob` of :meth:`run_plan`: ``ours`` = the planner's actions (absolute tick,
        action) on side ``me`` (default this forker's side); ``his_plan`` = the attacker's sends (the attacker is
        ``1 - self.side``: his rush when this forker is on our field, our own attack plan when it is on his);
        ``his_reactions`` = the KillFinder reaction keys driving this forker's side (the defender of the plan);
        ``end_tick`` = the static horizon H; ``policy`` = our ReactionPolicy (a copy is run) answering his plan on
        our field (the ``rush`` branch: a threat is a reserve, never a pre-emptive buy); ``unbounded`` /
        ``tick_cap``: :meth:`run_plan`."""
        from bloonsim.fork.pool import ForkJob

        return ForkJob(kind="plan", plan=his_plan, set_key=str(set_key), end_tick=int(end_tick), policy=policy,
                       ours=tuple((int(t), a) for t, a in ours), his_reactions=tuple(str(x) for x in his_reactions),
                       me=int(self.side if me is None else me), his_delay=max(0, int(his_delay)),
                       unbounded=bool(unbounded), tick_cap=None if tick_cap is None else max(1, int(tick_cap)))

    def _plan_ours(self, ours: Sequence[tuple[int, Any]], me: int, now: int) -> list[tuple[int, Any]]:
        """``ours`` sorted by tick (stable: a candidate's sales before its purchases on the same tick), each at least
        ``now``; an action naming a tower id absent from the fork base (a tower the candidate places: the generator's
        probe id) one tick after the latest placement at or before it (the native engine refuses an action on an
        unknown id in the tick of a placement on that field)."""
        from bloonsim.match.actions import PlaceTower

        base_ids = {int(i) for i in self._ms.sides[me].towers}
        rows = sorted(((max(int(now), int(t)), a) for t, a in ours), key=lambda x: x[0])
        out: list[tuple[int, Any]] = []
        last_place: int | None = None
        for t, a in rows:
            if isinstance(a, PlaceTower):
                last_place = t
            tid = getattr(a, "tower_id", None)
            if tid is not None and int(tid) not in base_ids and last_place is not None and t <= last_place:
                t = last_place + 1
            out.append((t, a))
        return sorted(out, key=lambda x: x[0])

    def _restore_lives(self, r: Any, offset: int = 0) -> None:
        """Put back the real lives (``plan_lives``) the kill finder's keep_alive raised on the attacker's side;
        ``offset`` > 0: this forker side's (the plan's defender's) lives are raised by it (:meth:`run_plan`
        ``unbounded``: his match cannot end, the leak past his lives is read as the excess)."""
        lives_real = getattr(self, "plan_lives", None)
        if lives_real is None and not offset:
            return
        # round 7 item 6: the lives read natively first (no state export unless they must change)
        have = [int(r.lives(p)) for p in (0, 1)]
        want = list(have) if lives_real is None else [int(x) for x in lives_real]
        if offset:
            want[int(self.side)] += int(offset)
        if have == want:
            return
        ms = r.state
        if any(int(ms.players[p].lives) != want[p] for p in (0, 1)):
            for p in (0, 1):
                ms.players[p].lives = want[p]
                ms.players[p].game_over = want[p] <= 0
            r.invalidate()

    def run_plan(self, ours: Sequence[tuple[int, Any]], his_plan: RushPlan | None, his_reactions: Sequence[str],
                 end_tick: int, *, set_key: str = "plan", me: int | None = None, his_delay: int = 0,
                 policy: ReactionPolicy | None = None, unbounded: bool = False,
                 tick_cap: int | None = None) -> Any:
        """[overhaul v2] One candidate x branch fork of the planner (``plan.forks.PlanOutcome``).

        With ``policy`` (the ``rush`` branch: this forker on our field ``me`` with our reaction policy, or on his field
        with an ``opponent.OpponentPolicy`` for him): :meth:`run_vuln` of ``his_plan`` with a copy of the policy
        deciding at the decision ticks (the cash the candidate leaves; no break: the
        tolerance is lifted for the fork), our actions stamped on the clone, then on to H and T_clear as below.

        The fork is :meth:`KillFinder.run` of ``his_plan`` (the attacker ``1 - self.side`` sends it at its purchase
        ticks, boost included; None: no sends) with ``his_reactions`` driving this forker's side through the kill
        finder's defender model (``_drive``: powers, sell-and-upgrade, the income model, pro responses, takedown),
        and the planner's ``ours`` stamped on side ``me`` at their ticks (sends retried on a full queue as the plan's
        are). It runs to ``end_tick`` (H, whatever the rush does), then on while a sent bloon is alive on either field
        or a send is queued / in flight (T_clear) up to the fork point + ``econ.horizon_max_ticks``; it stops on
        either side's death (the attacker's lives are put back from :attr:`plan_lives`, the real lives the kill
        finder's ``keep_alive`` raised). Both sides are read at the end (``search.value.features_at``, the expired
        bananas from the fork's events). The cap is ``plan_timing.json horizon_max_ticks`` (= ``econ.horizon_max_ticks``).

        ``unbounded`` (the attack fork): this forker side's (the plan's defender's) lives are raised by
        :data:`UNBOUNDED_LIVES` at the fork start, so his match never ends on his death and the fork plays to H /
        T_clear; his side is read with his real lives (floored at 0, ``dead`` at <= 0, ``death_tick`` = the first
        LIVES_LOST event at or below his real 0) and the record carries ``excess`` = his leak - his lives at the fork
        start (negative: survived by that margin) and ``death_frac`` = (death tick - the plan's first spawn) / (H -
        first spawn) when he died. ``tick_cap``: the fork stops at the fork point + ``tick_cap`` ticks at the latest
        (the wall); a fork the cap cut before H / T_clear reports ``truncated`` and the RBE still on / toward this
        forker side's field (``rem_rbe``)."""
        from bloonsim.fork.killfinder import CHECK_TICKS as _CHK
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.fork.forker import PlanOutcome, read_side
        from bloonsim.search.horizon import timing_knobs
        from bloonsim.match.actions import SendBloons

        me = int(self.side if me is None else me)
        d = int(self.side)
        reactions = tuple(his_reactions)
        H0 = end = int(end_tick)
        cap = max(end, int(self.tick0) + int(timing_knobs()["horizon_max_ticks"]))  # plan_timing.json (econ's cap)
        hard = None if tick_cap is None else int(self.tick0) + max(1, int(tick_cap))
        if hard is not None:
            end, cap = min(end, hard), min(cap, hard)
        OFF = int(UNBOUNDED_LIVES) if unbounded else 0
        held: list[Any] = []
        depth = [0]
        start_box = [0]
        lives_box = [0]  # unbounded: his real lives at the fork start
        his_box = [0, None]  # round 5: a line fork's attacker (his real lives at the start, his slot) kept alive

        def clear(r: Any) -> bool:
            return all(r.queue_len(s) == 0 and r.inflight_sends(1 - s) == 0 and not r.sent_alive(s) for s in (0, 1))

        def read(r: Any, start: int, ticks: int, death_d: int | None, **kw: Any) -> Any:
            ms = r.state
            dt = {}
            for p in (0, 1):
                if r.game_over(p):
                    dt[p] = int(death_d) if p == self.side and death_d is not None else int(r.tick) - 1
            o = read_side(ms, me, self.gd, start=start, death_tick=dt.get(me))
            h = read_side(ms, 1 - me, self.gd, start=start, death_tick=dt.get(1 - me))
            extra: dict[str, Any] = {}
            if his_box[1] is not None:
                # round 5 item 1: a line fork keeps his engine lives raised (his death on a static board does not
                # end our side's fork); his real lives are read from his events, floored at 0
                from bloonsim.match.events import EventKind

                hp = int(his_box[1])
                real, dtk = int(his_box[0]), None
                for e in ms.events.events:
                    if e.player != hp or e.tick < start:
                        continue
                    amt = int(e.data.get("amount", 0) or 0)
                    if e.kind is EventKind.LIVES_LOST:
                        real -= amt
                    elif e.kind is EventKind.LIVES_GAINED and amt > 0:
                        real += amt
                    else:
                        continue
                    if dtk is None and real <= 0:
                        dtk = int(e.tick)
                fix = dict(lives=max(0, real), dead=dtk is not None, death_tick=dtk)
                if hp == me:
                    o = replace(o, **fix)
                else:
                    h = replace(h, **fix)
            if OFF:
                # his real lives from the fork's events (a limited life gain clamps the raised lives to the health
                # limit, ``economy.give_lives``: the engine's total is not his): lives at the start + the gains - the
                # losses; the death = the first event at or below 0
                from bloonsim.match.events import EventKind

                real = int(lives_box[0])
                dtk = None
                for e in ms.events.events:
                    if e.player != d or e.tick < start:
                        continue
                    if e.kind is EventKind.LIVES_LOST:
                        real -= int(e.data.get("amount", 0) or 0)
                    elif e.kind is EventKind.LIVES_GAINED and int(e.data.get("amount", 0) or 0) > 0:
                        real += int(e.data.get("amount", 0) or 0)
                    else:
                        continue
                    if dtk is None and real <= 0:
                        dtk = int(e.tick)
                if dtk is None and int(ms.players[d].lives) <= 0:  # the clamped total ran out too: dead by then
                    dtk = int(r.tick) - 1
                fix = dict(lives=max(0, real), dead=dtk is not None, death_tick=dtk)
                if d == me:
                    o = replace(o, **fix)
                else:
                    h = replace(h, **fix)
                extra["excess"] = -real
                fs = getattr(his_plan, "first_spawn_tick", None)
                if dtk is not None:
                    fs = int(fs) if fs is not None else int(start)
                    extra["death_frac"] = round(max(0.0, (dtk - fs) / float(max(1, H0 - fs))), 4)
            if d == me:  # the last life lost on our field (the evaluator reads a fork still leaking at its end whole)
                from bloonsim.match.events import EventKind

                lt = [int(e.tick) for e in ms.events.events
                      if e.kind is EventKind.LIVES_LOST and e.player == d and e.tick >= start]
                extra["last_leak_tick"] = max(lt) if lt else None
                extra["rem_rbe"] = float(field_rbe(ms, d, self.gd))
            if hard is not None and int(r.tick) >= hard and (hard < H0 or not clear(r)) and not r.over:
                extra["truncated"] = True
                extra["rem_rbe"] = float(field_rbe(ms, d, self.gd))
            return PlanOutcome(ours=o, his=h, end_tick=int(r.tick), ticks=int(ticks), verdict="plan",
                               round=int(r.round), set_key=set_key, **kw, **extra)

        if policy is not None and (his_plan is not None or getattr(policy, "plan_free", False)):
            # [rush branch] the forker side's policy answers the attacker's plan (run_vuln), our candidate stamped on
            # the clone: our ReactionPolicy on our field (side == me), or [W3] an opponent.OpponentPolicy on his
            # field (side == him, his_plan = our attack) with our candidate stamped on ``me``. A ``plan_free`` policy
            # (the line rows, ``decision_core.line_policy.LinePolicy``) runs without his plan: the
            # natural rounds, the policy buying at the decision ticks
            def prep(r: Any) -> None:
                held.append(r)
                start_box[0] = int(r.tick)
                self._restore_lives(r, OFF)
                lives_box[0] = int(r.lives(d)) - OFF
                if getattr(policy, "stop_round", None) is not None and bool(getattr(self, "line_his_alive", True)):
                    # round 5 item 1: a line fork (``stop_round``): his engine lives raised by UNBOUNDED_LIVES, his
                    # real lives read from his events (``read``)
                    att = int(self.attacker)
                    his_box[0], his_box[1] = int(r.lives(att)), att
                    pl = r.state.players[att]
                    pl.lives = int(pl.lives) + int(UNBOUNDED_LIVES)
                    pl.game_over = False
                    r.invalidate()
                bonus = float(getattr(policy, "his_stream_cash", 0.0) or 0.0)
                if bonus > 0.0:  # M3: a line policy's stream of his is paid as set_his_stream pays it (his plain price)
                    pl = r.state.players[int(self.attacker)]
                    pl.cash = float(pl.cash) + bonus
                    r.invalidate()
                for t, a in self._plan_ours(ours, me, int(r.tick)):
                    r.submit(me, a, at_tick=int(t))

            class _CloneHook:  # run_vuln's base: its one clone gets our candidate (prep), everything else delegated
                def __init__(self, base: Any) -> None:
                    self._b = base

                def clone(self) -> Any:
                    r = self._b.clone()
                    prep(r)
                    return r

                def __getattr__(self, k: str) -> Any:
                    return getattr(self._b, k)

            saved_v = (self.base, self.tolerance, self.allowance, self.lethal_check, self.past_break_ticks)
            self.base = _CloneHook(self.base)
            self.tolerance, self.allowance, self.lethal_check, self.past_break_ticks = 10 ** 9, 0, False, 0
            fpol = policy.fork_copy()
            try:
                fo = self.run_vuln(his_plan, fpol, set_key=set_key, end_tick=end)
            finally:
                self.base, self.tolerance, self.allowance, self.lethal_check, self.past_break_ticks = saved_v
            if fo.verdict == "error" or not held:
                return PlanOutcome(ours=None, his=None, end_tick=int(fo.end_tick), ticks=int(fo.ticks),
                                   verdict="error", error=fo.note or "fork error", set_key=set_key)
            r = held[0]
            from bloonsim.fast import NativeRequired

            sr = getattr(policy, "stop_round", None)
            try:
                if sr is not None:
                    # M1: a line's horizon is the start of round ``stop_round`` (the tick cap ``end`` at the latest);
                    # then, as T_clear, on while his sends are queued / in flight / alive on a field, to the cap
                    if not r.over and r.tick < end and int(r.round) < int(sr):
                        r.step(end - int(r.tick), stop=StopWhen(round_reached=int(sr)))
                    while not r.over and r.tick < end and not clear(r):
                        r.step(min(int(_CHK), end - int(r.tick)))
                else:
                    if not r.over and r.tick < end:  # his rush held (or gone) early: the rest of the window
                        r.step(end - int(r.tick))
                    while not r.over and r.tick < cap and not clear(r):  # T_clear
                        r.step(min(int(_CHK), cap - int(r.tick)))
            except NativeRequired as e:
                return PlanOutcome(ours=None, his=None, end_tick=int(r.tick), ticks=int(r.tick) - start_box[0],
                                   verdict="error", error=f"NativeRequired: {e}", set_key=set_key)
            return read(r, start_box[0], int(r.tick) - start_box[0], fo.death_tick, note=fo.note,
                        choices=tuple(x for _, x in fo.reactions),
                        choice_ticks=tuple(int(t) for t, _ in fo.reactions),
                        acted=tuple(getattr(fo, "acted", ()) or ()), track=tuple(getattr(fo, "track", ()) or ()),
                        leak_tick=fo.leak_tick, react_acts=getattr(fpol, "react_acts", None))

        def drive(st: Any, plan: Any, end_: int) -> None:
            if depth[0]:  # a lookahead sub-fork of the defender model: the kill finder's own loop
                KillFinder._drive(self, st, plan, end_)
                return
            depth[0] = 1
            held.append(st)
            r = st.r
            start_box[0] = int(r.tick)
            self._restore_lives(r, OFF)
            lives_box[0] = int(r.lives(d)) - OFF
            if OFF:  # the defender's raised lives: the first-leak stop and the lookahead's base move with them
                st.lives0 = int(r.lives(d))
                if st.leak is None:
                    st.stop = StopWhen(lives_below=(None, st.lives0) if d == 1 else (st.lives0, None))
            extra = []
            n_send = 0
            for j, (t, act) in enumerate(self._plan_ours(ours, me, int(r.tick))):
                if isinstance(act, SendBloons):
                    kind: tuple = ("send", 10_000 + j)
                    n_send += 1
                else:
                    kind = ("ours", 0)
                extra.append((int(t), 10_000 + j, me, act, kind))
            his_retry = max(1, int(getattr(self, "_his_retry", 1) or 1))
            for j, (t, bs) in enumerate(getattr(self, "_his_stream", ())):
                # [def-stream] his observed stream (set_his_stream): the attacker's sends to this forker's side, a full
                # queue retried on the next tick like the plan's (retry 1) or his_retry ticks later (kind "his",
                # KillFinder._drive); none at or after the fork's end (T_clear would keep sending them)
                if int(t) < int(end_):
                    kd = ("send", 50_000 + j) if his_retry <= 1 else ("his", 50_000 + j, his_retry, int(end_))
                    extra.append((max(int(t), int(r.tick)), 50_000 + j, int(self.attacker), SendBloons(bs), kd))
                    n_send += 1
            if extra:
                st.ev = sorted(list(st.ev) + extra, key=lambda e: (e[0], e[1]))
                st.sent_total += n_send
            KillFinder._drive(self, st, plan, end_)  # to H, the rush gone, or a death
            if not r.over and r.tick < end_:
                KillFinder._drive(self, st, None, end_)  # the rush gone early: the rest of the window
            while not r.over and r.tick < cap and not clear(r):  # T_clear
                KillFinder._drive(self, st, None, min(cap, int(r.tick) + int(_CHK)))

        saved = (self.reaction_delay, self.delay_by_class)
        if his_delay and reactions:
            self.reaction_delay, self.delay_by_class = max(0, int(his_delay)), ()
        self._drive = drive  # type: ignore[method-assign]  # this fork only (removed below)
        try:
            f = self.run(his_plan, reactions, end_tick=end)
        finally:
            vars(self).pop("_drive", None)
            self.reaction_delay, self.delay_by_class = saved
        if f.verdict == "error" or not held:
            return PlanOutcome(ours=None, his=None, end_tick=int(f.end_tick), ticks=int(f.ticks), verdict="error",
                               error=f.note or "fork error", set_key=set_key)
        st = held[0]
        return read(st.r, start_box[0], int(f.ticks), st.death, subforks=int(f.subforks), sub_ticks=int(f.sub_ticks),
                    note=f.note, choices=tuple(st.choices), leak_tick=st.leak if self.side == me else None)


# ------------------------------------------------------------------------------------------------------------------
# the search
# ------------------------------------------------------------------------------------------------------------------

#: reaction kinds assumed never to hurt the defence (adding one to a set cannot turn a hold into a break): powers,
#: abilities, upgrades funded by eco sells. Targeting changes can hurt (measured: Strong targeting loses lives that
#: First held on the round-10 Park board) and emergency buys compete with ``sell_buy`` for the same cash.
MONOTONE_KINDS: frozenset[str] = frozenset({"power", "ability", "sell_buy", "upgrades"})


def reaction_sets(cat: Sequence[Reaction], max_pairs: int = 3, *, power_last: bool = False
                  ) -> tuple[list[tuple[Reaction, ...]], tuple[Reaction, ...], list[tuple[Reaction, ...]]]:
    """(candidate sets cheapest first: singles then pairs; the joint set ``all``: every monotone reaction
    (:data:`MONOTONE_KINDS`), the strongest response that cannot be weakened by its own parts; the rescue sets tried
    when ``all`` fails: each targeting change and each buy alone, and each with ``all``). Pairs combine the cheapest
    non-buy reactions of different kinds (or two different powers). ``power_last`` (power scarcity): every set
    without a power use (singles, then pairs) before any set with one."""
    singles = [(r,) for r in cat]
    joint = tuple(r for r in cat if r.kind in MONOTONE_KINDS)
    pairs: list[tuple[Reaction, ...]] = []
    nonbuy = [r for r in cat if r.kind != "buy"]
    for i, x in enumerate(nonbuy):
        for y in nonbuy[i + 1:]:
            if len(pairs) >= max_pairs:
                break
            if x.kind != y.kind or (x.kind == "power" and x.power != y.power):
                pairs.append((x, y))
    pairs.sort(key=lambda s: (sum(r.price for r in s), reaction_set_key(s)))
    sets = singles + [p for p in pairs if set(p) != set(joint)]
    if power_last:  # selling the eco (sell_buy) stays behind a power use: the last resort, as before
        cheap = [s for s in sets if not _has_power(s) and not any(r.kind == "sell_buy" for r in s)]
        sets = cheap + [s for s in sets if not any(s is c for c in cheap)]
    rescue: list[tuple[Reaction, ...]] = []
    selling: tuple[Reaction, ...] = ()
    if any(r.kind == "upgrades" for r in cat) and any(r.kind == "sell_buy" for r in cat):
        # [dec-farm] the sell gate's catalogue (ReactionConfig.sell_rush_only): ``all`` buys the upgrades from the
        # cash; the eco sale (sell_buy in place of them) is armed only when that fails: the first rescue set; no
        # cheaper set sells
        selling = tuple(r for r in joint if r.kind != "upgrades")
        joint = tuple(r for r in joint if r.kind != "sell_buy")
        sets = [s for s in sets if not any(r.kind == "sell_buy" for r in s) and set(s) != set(joint)]
        rescue.append(selling)
    for r in cat:
        if r.kind in MONOTONE_KINDS:
            continue
        rescue.append((r,))
        if joint and r.kind != "buy":
            rescue.append(joint + (r,))
    return sets, joint, rescue


def _keys(s: Iterable[Reaction]) -> frozenset[str]:
    return frozenset(r.key for r in s)


def _has_power(s: Iterable[Reaction]) -> bool:
    return any(r.kind == "power" for r in s)


def _boost_le(a: RushPlan, b: RushPlan) -> bool:
    return a.boost == b.boost or a.boost == "none"


def find_vulnerabilities(state: "MatchState", me: int, plans: Sequence[RushPlan], policy: ReactionPolicy,
                         budget: VulnBudget | int | None = None, *, gd: "GameData | None" = None,
                         opp_cash: float | None = None, tolerance: int = 0, sim_s: float = 15.0,
                         armed_from: int | None = None, next_decision: int | None = None, period: int = 6,
                         stamp_delay: int = 0, candidates: Sequence[Any] = (), strip_attacker: bool = False,
                         require_native: bool = True, forker: VulnForker | None = None,
                         default_armed: Sequence[str] = (), gate_frac: float = 0.5, executor: Any = None,
                         escalate: float = 0.0, trigger: str | Trigger = "rbe",
                         trigger_classes: Iterable[str] | None = None, trigger_exclude: Iterable[str] = (),
                         trigger_price: tuple[float, Any] | None = None, live_armed: bool = False,
                         baseline_leaks: Sequence[tuple[int, int]] | None = None,
                         start_offsets: "Sequence[int] | str | None" = (0,),
                         should_stop: Any = None, shadow: bool = False) -> VulnReport:
    """Judge the opponent's ``plans`` against our field ``me`` with our reaction policy (module docstring).

    ``start_offsets`` (DESIGN.md "Start offsets"): the opponent chooses when a rush starts, so a fork that holds is
    re-forked with the plan started each offset (ticks) later, same reaction set; the plan holds under that set only
    if every offset holds, and the worst offset's outcome (lives lost, leak tick, ``ForkOutcome.offset``) is the
    plan's. A broken offset-0 fork runs no offset fork; a broken offset ends the plan's offsets. Each offset fork is
    one job (escalated on its own). Offsets the budget leaves unforked make the plan unjudged (``key [offsets]`` in
    ``VulnReport.unjudged``). The default ``(0,)`` (one start tick: the rule before) keeps direct callers as they
    were (the planner's ``checkpoint_check``, whose stored lines were searched with it); the SearchPlayer passes
    ``SearchConfig.threat_start_offsets`` (default :data:`DEFAULT_START_OFFSETS`), as does :func:`checkpoint_judge`.

    ``live_armed`` (the counter-rush survive re-check, I1): every plan is forked once with a copy of the live policy
    exactly as it is armed now (its set and trigger, no re-arming, no catalogue, no candidate sets), because the
    verdict only clears a counter-rush and never arms anything: "safe" then means the reactions the live player
    will really execute hold every plan.

    ``baseline_leaks`` (M1): an earlier baseline's leaks ``(ticks after its fork point, lives lost so far)`` used
    when this think runs no baseline fork (the rush-event re-check): each plan's allowance is the loss before its
    horizon ends (else the forker's flat ``allowance``). With its own baseline the think does the same with it.
    ``policy``: the live player's policy (only copied); ``armed_from``: the tick the result applies live (default:
    the state's tick); ``candidates``: emergency purchases offered to the reaction catalogue; ``default_armed``:
    reaction keys armed when no plan needs a reaction (monotone ones only). ``executor`` / ``escalate``: fork
    execution and the escalation of unresolved forks (``killfinder.KillFinder``; :mod:`.forkpool`).

    ``trigger``: the arming's trigger kind (``reactions.TRIGGER_KINDS``) or a ready :class:`~.reactions.Trigger`
    (then used by every fork). The live arming's trigger is returned in ``VulnReport.trigger``; its RBE gate is
    ``max(min_rbe, gate_frac x the smallest plan's RBE)`` in every kind. "class" fires on the first spawn of a wave
    whose bloon type is in the plan's send classes (per fork; live: the classes of the plans judged with a reaction
    set, :class:`_Triggers`), plus ``trigger_classes`` (the field waves of a rush event) and the classes already in
    the policy's window or queued at the fork point, minus ``trigger_exclude`` (the classes the opponent sends as
    eco); "price" on the window's plain price reaching ``trigger_price = (threshold, {bloonset: price})``.

    ``should_stop``: checked at every fork boundary of the budget test (a live deadline): once True the think ends
    with the verdicts it has (the plans left are unjudged: an incomplete report, never safe, B1).

    ``shadow`` [C10-1b]: the forks after the no-rush baseline run with the opponent's field shadowed while valid
    (``KillFinder.shadow``; the same records)."""
    from bloonsim.analysis._core import get_gd

    t0 = time.perf_counter()
    gd = get_gd(gd)
    bud = budget if isinstance(budget, VulnBudget) else VulnBudget(max_forks=int(budget) if budget else 24)
    own = forker is None
    vf = forker or VulnForker(state, me, gd, sim_s=sim_s, attacker_cash=opp_cash, tolerance=tolerance,
                              next_decision=next_decision, period=period, stamp_delay=stamp_delay,
                              strip_attacker=strip_attacker, require_native=require_native, executor=executor,
                              escalate=escalate)
    vf.should_stop = should_stop
    if shadow:
        vf.shadow = True
    if not vf._eco and vf._session is None:  # the opponent's eco stream in every fork (DESIGN "Eco stream in forks")
        vf.set_eco_stream(eco_stream(policy, state, me, gd))
    # one trigger for every fork of this think (and the live arming): the RBE gate is a fraction of the smallest
    # candidate rush's RBE, at least the configured floor (eco sends below it do not fire the reactions); the class
    # / price condition comes on top (``reactions.Trigger``)
    rbe_gate = max(float(policy.cfg.min_rbe), float(gate_frac) * min((p.rbe for p in plans), default=0))
    if isinstance(trigger, Trigger):
        trig = _Triggers(gd, replace(trigger, rbe=max(float(policy.cfg.min_rbe), float(trigger.rbe))))
    else:
        thr, table = trigger_price if trigger_price is not None else (0.0, None)
        trig = _Triggers(gd, None, kind=trigger, rbe=rbe_gate, exclude=trigger_exclude, price=float(thr),
                         prices=table)
        if trigger == "class":
            # the classes the live policy may already hold in its window or that are queued toward us at the fork
            # point (every fork sees them), plus the caller's (the field waves of a rush event)
            base = set(trigger_classes or ())
            base |= {policy.bloon_of(w[2]) for w in policy.window if len(w) > 2 and w[2]}
            base |= {policy.bloon_of(n) for _, n in vf._pre if n}
            trig.base = frozenset(b for b in base if b)
        if policy.cfg.power_gate and not live_armed:
            # power scarcity: the set's powers fire only on the judged rush (DESIGN "Power scarcity")
            table = dict(trigger_price[1]) if trigger_price is not None and trigger_price[1] else \
                plain_prices(state, 1 - me, gd)
            trig.gate_powers(table, float(policy.cfg.power_min_price), float(policy.cfg.power_price_frac),
                             min((p.cost for p in plans), default=0.0))
    try:
        return _find_vulnerabilities(vf, state, me, plans, policy, bud, gd, opp_cash, armed_from, candidates,
                                     default_armed, trig, t0, live_armed, baseline_leaks,
                                     parse_offsets(start_offsets))
    finally:
        if own:
            vf.close()


class _Triggers:
    """The triggers of one think (``find_vulnerabilities``). A fixed :class:`~.reactions.Trigger` is used by every
    fork and armed live as is. A "class" trigger is per plan: the fork of plan P fires on ``base`` (the classes of
    the waves the policy holds or that are queued toward us at the fork point, and the caller's) plus P's send
    classes, minus ``exclude`` (the opponent's eco classes); the live arming gets ``base`` plus the classes of every
    plan forked with a non-empty reaction set in this think (:meth:`note`, on consumption only, so the pool's
    speculation cannot change it), minus ``exclude``. For every plan judged with a reaction set and every wave its
    fork can see (the waves at the fork point: their classes are in ``base``; the plan's own: in both sets), the live
    arming fires exactly when the fork does, so fork and play stay identical, while a class only seen in plans that
    held without reactions never fires the reactions live."""

    def __init__(self, gd: "GameData", fixed: Trigger | None, *, kind: str = "rbe", rbe: float = 0.0,
                 exclude: Iterable[str] = (), price: float = 0.0, prices: Any = None) -> None:
        self.gd = gd
        self.fixed = fixed
        self.kind, self.rbe, self.price, self.prices = kind, float(rbe), float(price), prices
        self.exclude = frozenset(exclude)
        self.base: frozenset[str] = frozenset()
        self.used: set[str] = set()
        self._per: dict[str, Trigger] = {}
        self._shared = None if fixed is not None or kind == "class" else make_trigger(
            kind, self.rbe, price=self.price, prices=prices)
        # power gate (``gate_powers``): per plan (power price, rush classes); the live arming takes the lowest price
        # and every class of the plans forked with a power in their set
        self._pg: tuple[dict[str, float], float, float, float] | None = None
        self._pg_used: list[tuple[float, frozenset[str]]] = []
        self._pg_per: dict[str, Trigger] = {}

    def gate_powers(self, prices: dict[str, float], min_price: float, frac: float, min_cost: float) -> None:
        """Power reactions fire only on the judged rush (``reactions.Trigger`` power gate): per plan P at a window
        price of ``max(min_price, frac x P.cost)`` or a wave of P's rush classes (minus the eco classes)."""
        if self.fixed is None:
            self._pg = (dict(prices), float(min_price), float(frac), float(min_cost))

    def _power(self, plan: RushPlan | None) -> tuple[float, frozenset[str]]:
        assert self._pg is not None
        _, lo, frac, min_cost = self._pg
        if plan is None:
            return max(lo, frac * min_cost), frozenset()
        return max(lo, frac * float(plan.cost)), frozenset(rush_classes(self.gd, plan)) - self.exclude

    @property
    def rbe_gate(self) -> float:
        return self.fixed.rbe if self.fixed is not None else self.rbe

    def for_plan(self, plan: RushPlan | None) -> Trigger:
        if self.fixed is not None:
            return self.fixed
        if self._shared is not None:
            t = self._shared
        else:
            key = plan.key if plan is not None else ""
            t = self._per.get(key)
            if t is None:
                cls = self.base | (plan_classes(self.gd, [plan]) if plan is not None else frozenset())
                t = self._per[key] = make_trigger("class", self.rbe, classes=cls, exclude=self.exclude)
        if self._pg is None or plan is None:
            return t
        g = self._pg_per.get(plan.key)
        if g is None:
            pp, pc = self._power(plan)
            g = self._pg_per[plan.key] = replace(t, power_price=pp, power_classes=pc, prices=self._pg[0])
        return g

    def note(self, plan: RushPlan | None, rs: Sequence[Reaction] = ()) -> None:
        if self.fixed is None and self._shared is None and plan is not None:
            self.used |= plan_classes(self.gd, [plan])
        if self._pg is not None and plan is not None and _has_power(rs):
            self._pg_used.append(self._power(plan))

    def live(self) -> Trigger:
        if self.fixed is not None:
            return self.fixed
        if self._shared is not None:
            t = self._shared
        else:
            t = make_trigger("class", self.rbe, classes=self.base | frozenset(self.used), exclude=self.exclude)
        if self._pg is None:
            return t
        if self._pg_used:
            pp = min(p for p, _ in self._pg_used)
            pc = frozenset().union(*(c for _, c in self._pg_used))
        else:  # no plan forked with a power (an insurance arming): the cheapest plan's price
            pp, pc = self._power(None)
        return replace(t, power_price=pp, power_classes=pc, prices=self._pg[0])


def _find_vulnerabilities(vf: VulnForker, state: "MatchState", me: int, plans: Sequence[RushPlan],
                          policy: ReactionPolicy, bud: VulnBudget, gd: "GameData", opp_cash: float | None,
                          armed_from: int | None, candidates: Sequence[Any], default_armed: Sequence[str],
                          trig: _Triggers, t0: float, live_armed: bool = False,
                          baseline_leaks: Sequence[tuple[int, int]] | None = None,
                          start_offsets: tuple[int, ...] = (0,)) -> VulnReport:
    at = int(state.tick if armed_from is None else armed_from)
    offs = tuple(k for k in start_offsets if k > 0)  # the offsets re-forked after a hold at offset 0
    first_tick = {p.key: p.purchase_ticks[0] for p in plans if p.purchase_ticks}
    # the catalogue of what we can execute now (cached per exact key: reactions.reaction_catalogue_cached, act-fast)
    cat_all = [] if live_armed else reaction_catalogue_cached(vf._ms, gd, me, policy.cfg, candidates=candidates)
    # power scarcity (DESIGN "Power scarcity"): sets without a power use first; the reserved uses (before
    # ``reserve_round``) only against a plan that kills us without reactions (``lethal``)
    power_last = float(policy.cfg.power_scarcity) > 0.0
    cat = [r for r in cat_all if not r.reserved]
    sets, joint, rescue = reaction_sets(cat, bud.max_pairs, power_last=power_last)
    fam_lethal = (reaction_sets(cat_all, bud.max_pairs, power_last=power_last) if len(cat) < len(cat_all)
                  else (sets, joint, rescue))
    if len(cat) < len(cat_all):
        vf.lethal_check = True  # no-reaction forks tell "dead" from "broken" (shipped with the forker's spec)

    def family(v: RushVuln) -> tuple[list[tuple[Reaction, ...]], tuple[Reaction, ...], list[tuple[Reaction, ...]]]:
        return fam_lethal if v.base is not None and v.base.verdict == "dead" else (sets, joint, rescue)

    rep = VulnReport(tick=int(state.tick), me=int(me), tolerance=vf.tolerance, armed=(), vulns=[],
                     catalogue=tuple(r.key + ("[reserved]" if r.reserved else "") for r in cat_all),
                     plans_total=len(plans),
                     opp_cash=float(opp_cash if opp_cash is not None else state.players[1 - me].cash),
                     gate_rbe=trig.rbe_gate, trigger=trig.live())
    live_key = "live:" + reaction_set_key(policy.armed)
    if live_armed:  # the live policy as armed now (I1): its set and trigger, nothing re-armed
        rep.armed, rep.gate_rbe, rep.trigger = tuple(policy.armed), float(policy.gate_rbe), policy.trigger

    stop = getattr(vf, "should_stop", None)

    def left() -> bool:
        if vf.forks >= bud.max_forks or (stop is not None and stop()):
            return False
        return bud.max_ticks is None or vf.ticks < bud.max_ticks

    owed = [0]  # no-reaction forks still owed to later plans (phase 1): an escalation may not spend them

    def room(forks: int, ticks: int) -> bool:  # escalation: the re-run must fit the budget entirely
        if stop is not None and stop():
            return False
        return (vf.forks + forks + owed[0] <= bud.max_forks
                and (bud.max_ticks is None or vf.ticks + ticks <= bud.max_ticks))

    leaks_rel: list[Sequence[tuple[int, int]] | None] = [baseline_leaks]  # M1: per-plan allowance source

    def allow_for(plan: RushPlan) -> int | None:
        """The baseline's lives lost before ``plan``'s horizon ends (None: the forker's flat allowance)."""
        lk = leaks_rel[0]
        if lk is None:
            return None
        cut = vf.horizon_end(plan) - int(state.tick)
        return max((int(n) for t, n in lk if int(t) < cut), default=0)

    def mk(plan: RushPlan, rs: tuple[Reaction, ...], allowance: int | None = None) -> Any:
        if allowance is None:
            allowance = allow_for(plan)
        if live_armed:
            return vf.vuln_job(plan, policy.fork_copy(), set_key=live_key, allowance=allowance)
        return vf.vuln_job(plan, policy.fork_copy(rs, at, trig.for_plan(plan)), set_key=reaction_set_key(rs),
                           allowance=allowance)

    def job_offset(job: Any) -> int:
        """The start offset of ``job``'s plan (0 for the plans as given)."""
        p = job.plan
        if p is None or not p.purchase_ticks or p.key not in first_tick:
            return 0
        return int(p.purchase_ticks[0]) - int(first_tick[p.key])

    def offset_job(job0: Any, k: int) -> Any:
        """``job0`` (an offset-0 job) with its plan started ``k`` ticks later: same reaction set and policy copy
        (``run_job`` forks a copy of it), the allowance of the shifted plan's horizon (M1)."""
        p = shift_plan(job0.plan, k)
        al = allow_for(p)
        return replace(job0, plan=p, allowance=int(job0.allowance if al is None else al), end_tick=None,
                       escalation=0)

    def spec_room() -> int:
        """[dec-overhead] Speculative jobs worth starting: the forks the budget can still consume, the tick budget
        included (its left-over ticks / the mean consumed fork, + 1), so the pool does not run forks a think can no
        longer read (25-35 % of the jobs of a 60-fork offset think on 8 workers). Speculation never changes a
        record, only which forks are already running when the search asks for them."""
        from bloonsim.analysis import _core

        n = bud.max_forks - vf.forks
        if _core.FAST_PATHS and bud.max_ticks is not None and vf.forks > 0:
            mean = max(1, vf.ticks // vf.forks)
            n = min(n, -(-(bud.max_ticks - vf.ticks) // mean) + 1)
        return max(0, n)

    baseline_pending = [False]  # the baseline fork is running: the plans' prefetched jobs guess allowance 0

    def follow(job: Any, rec: Any) -> list[Any]:  # what the search will ask next (speculative, pool only)
        from bloonsim.analysis import _core

        if _core.FAST_PATHS and job.plan is not None:
            # [dec-overhead] no follow-ups of a job whose allowance is a guess: before the baseline's leaks are known,
            # or with another allowance than the plan's real one (the job itself is then never consumed, and every
            # follow-up would carry the same wrong allowance: 10-20 wasted forks per offset think on 8 workers)
            if baseline_pending[0]:
                return []
            real = allow_for(job.plan)
            if int(job.allowance) != int(vf.allowance if real is None else real):
                return []
        return _follow(job, rec)[: spec_room()]

    def _follow(job: Any, rec: Any) -> list[Any]:
        p = job.plan
        if p is None or (rec.verdict == "unresolved" and vf.escalate > 0 and job.escalation == 0):
            return []
        out: list[Any] = []
        if rec.held and offs and p.sends and job.escalation == 0 and job_offset(job) == 0:
            out = [offset_job(job, k) for k in offs]  # a hold at offset 0 is re-forked at every offset
        if not cat_all or job_offset(job) != 0:
            return out
        al = job.allowance
        if job.set_key == "none" and not rec.held:
            s_, j_, r_ = fam_lethal if rec.verdict == "dead" else (sets, joint, rescue)
            return [mk(p, j_, al)] if j_ else [mk(p, rs, al) for rs in r_]
        for s_, j_, r_ in ((sets, joint, rescue), fam_lethal):
            if j_ and job.set_key == reaction_set_key(j_):
                if rec.held:
                    return out + [mk(p, rs, al) for rs in s_ if _keys(rs) != _keys(j_)]
                return [mk(p, rs, al) for rs in r_]
        return out

    vf.room = room
    vf.followups = follow
    jobs0: dict[tuple[str, str], Any] = {}  # (plan key, set key) -> the offset-0 job (deferred offsets resume it)

    def record(v: RushVuln, o: ForkOutcome) -> None:
        rep.trace.append({"plan": v.plan.key, "cost": round(v.plan.cost, 2), "rbe": v.plan.rbe, **o.as_dict()})

    def more_offsets(v: RushVuln, job0: Any, o: ForkOutcome) -> ForkOutcome:
        """Fork ``o.unjudged_offsets`` (in order) while the budget has room beyond the forks ``owed`` to later plans;
        the first offset that does not hold ends it. Returns the combined outcome (the worst run: a failing offset,
        else the hold losing the most lives, offset 0 on ties) with the offsets still unforked."""
        worst = o
        runs = list(o.offsets)
        todo = list(o.unjudged_offsets)
        while todo:
            if not left() or vf.forks + 1 + owed[0] > bud.max_forks:
                break
            # the later plans' offset-0 forks also need simulated ticks: keep the mean fork's ticks for each
            if owed[0] and bud.max_ticks is not None and \
                    vf.ticks + (1 + owed[0]) * (vf.ticks // max(1, vf.forks)) > bud.max_ticks:
                break
            k = todo.pop(0)
            r = vf.fork(offset_job(job0, k))
            r.offset = k
            record(v, r)
            runs.append((k, r.verdict, r.lives_lost))
            if not r.held:
                worst, todo = r, []
            elif worst.held and r.lives_lost > worst.lives_lost:
                worst = r
        return replace(worst, offsets=tuple(runs), unjudged_offsets=tuple(todo))

    def fork(v: RushVuln, rs: tuple[Reaction, ...]) -> ForkOutcome:
        key = reaction_set_key(rs)
        if rs:
            trig.note(v.plan, rs)  # judged with a reaction set: its classes go into the live arming's trigger
        job0 = mk(v.plan, rs)
        o = vf.fork(job0)
        record(v, o)
        if o.held and offs and v.plan.sends:  # held at offset 0: it must hold at every start offset too
            jobs0[(v.plan.key, job0.set_key)] = job0
            o = more_offsets(v, job0, replace(o, offsets=((0, o.verdict, o.lives_lost),), unjudged_offsets=offs))
        v.tried[key] = o.verdict if o.complete else o.verdict + "?"  # "held?": offsets unforked (budget)
        return o

    def holds(o: ForkOutcome | None) -> bool:
        """Held at every start offset (a hold with offsets unforked is not established)."""
        return o is not None and o.held and o.complete

    held_free: list[RushVuln] = []  # held without reactions (subset pruning)
    hopeless: list[RushVuln] = []  # broke even with every reaction (superset pruning)
    outcomes: dict[tuple[str, str], ForkOutcome] = {}

    def inferred(p: RushPlan, held: bool = True) -> str:
        if not bud.prune:
            return ""
        for q in (held_free if held else ()):
            if (q.plan.family[:1] == p.family[:1] and q.plan.spacing == p.spacing and _boost_le(p, q.plan)
                    and p.counts_le(q.plan)):
                return f"held:subset of {q.plan.key}"
        for q in hopeless:
            if (q.plan.family[:1] == p.family[:1] and q.plan.spacing == p.spacing and _boost_le(q.plan, p)
                    and q.plan.counts_le(p)):
                return f"broken:superset of {q.plan.key}"
        return ""

    def ahead(start: int, allowance: int | None = None) -> None:
        """Start the no-reaction forks of the next plans the loop will fork (as inferred now) on idle workers."""
        n = min(vf.lookahead, spec_room())
        jobs = []
        for q in plans[start:]:
            if len(jobs) >= n:
                break
            if not inferred(q):
                jobs.append(mk(q, (), allowance))
        if jobs:
            vf.prefetch(jobs)

    if bud.baseline and plans and left():
        # natural leaks without any rush, over the longest plan horizon: an allowance on top of the tolerance (the
        # rush is judged on what it adds; a dying baseline is reported as ``already``)
        hz = max(max(vf.horizon_end(p), vf.horizon_end(shift_plan(p, max(offs, default=0)))) for p in plans)
        bpol = policy.fork_copy() if live_armed else policy.fork_copy((), at, trig.for_plan(None))
        bjob = vf.vuln_job(None, bpol, set_key="baseline", end_tick=hz)
        if vf.lookahead:  # the plans' forks start meanwhile, guessing no natural leak (allowance 0)
            vf.prefetch([bjob])
            ahead(0, 0)
        baseline_pending[0] = True
        try:
            b = vf.fork(bjob)
        finally:
            baseline_pending[0] = False
        rep.baseline_lost = b.lives_lost
        rep.trace.append({"plan": "baseline", "cost": 0.0, "rbe": 0, **b.as_dict()})
        if b.verdict == "dead":
            rep.already = True
        vf.allowance = b.lives_lost
        rep.baseline_leaks = tuple(b.leaks)
        leaks_rel[0] = rep.baseline_leaks  # M1: each plan is allowed the natural leaks before its horizon ends

    # phase 1: every plan's no-reaction fork (or its pruning inference) before any fork goes to reaction sets, so a
    # budget cut never skips whole plans; plans the budget still leaves out are listed in ``rep.unjudged``
    for i, p in enumerate(plans):
        if not left():
            rep.exhausted = True
            rep.unjudged.extend(q.key for q in plans[i:])
            break
        if vf.lookahead:
            ahead(i)
        v = RushVuln(plan=p)
        why = inferred(p)
        if why:
            v.inferred = why
            v.verdict = HELD if why.startswith("held") else "broken"
            v.held_by = "none" if v.verdict == HELD else None
            rep.vulns.append(v)
            continue
        rep.vulns.append(v)
        owed[0] = len(plans) - i - 1
        v.base = fork(v, ())
        owed[0] = 0
        outcomes[(p.key, "none")] = v.base
        if v.base.held:
            v.held_by = "none"
            if v.base.complete:
                held_free.append(v)

    # phase 1b: the start offsets deferred in phase 1 (their forks were owed to later plans' offset-0 forks)
    for v in rep.vulns:
        if v.inferred or v.base is None or not v.base.held or v.base.complete:
            continue
        if not left():
            break
        v.base = more_offsets(v, jobs0[(v.plan.key, live_key if live_armed else "none")], v.base)
        v.tried["none"] = v.base.verdict if v.base.complete else v.base.verdict + "?"
        outcomes[(v.plan.key, "none")] = v.base
        if not v.base.held:
            v.held_by = None  # a start offset breaks it: it needs a reaction (phase 2)
        elif v.base.complete:
            held_free.append(v)

    # phase 2: the reaction sets of the plans not held without reactions, in plan order
    for v in list(rep.vulns):
        p = v.plan
        if v.inferred or v.base is None or v.base.held:
            continue
        why = inferred(p, held=False)  # a superset of a plan nothing held (found after its no-reaction fork)
        if why:
            v.inferred, v.held_by, v.outcome, v.verdict = why, None, v.base, v.base.verdict
            continue
        p_sets, p_joint, p_rescue = family(v)  # reserved power uses only against a lethal plan
        if not (p_sets or p_joint or p_rescue):
            continue
        if not left():
            rep.exhausted = True
            continue
        if p_joint:
            oj = fork(v, p_joint)
            outcomes[(p.key, reaction_set_key(p_joint))] = oj
            if oj.held and not oj.complete:  # held at offset 0, offsets unforked: the budget is spent
                rep.exhausted = True
                continue
            if holds(oj):
                v.held_by = reaction_set_key(p_joint)
                for rs in p_sets:  # the cheapest set that holds (at every start offset)
                    if not left():
                        rep.exhausted = True
                        break
                    if _keys(rs) == _keys(p_joint):
                        continue
                    o = fork(v, rs)
                    outcomes[(p.key, reaction_set_key(rs))] = o
                    if holds(o):
                        v.held_by = reaction_set_key(rs)
                        break
                    if o.held:  # offsets unforked (budget): the joint set stays the plan's hold
                        rep.exhausted = True
                        break
                continue
        for rs in p_rescue:  # the monotone reactions together failed (or there are none): targeting changes, buys
            if not left():
                rep.exhausted = True
                break
            o = fork(v, rs)
            outcomes[(p.key, reaction_set_key(rs))] = o
            if holds(o):
                v.held_by = reaction_set_key(rs)
                break
            if o.held:  # offsets unforked (budget)
                rep.exhausted = True
                break
        if v.held_by is None and all(v.tried.get(reaction_set_key(rs), HELD).rstrip("?") != HELD
                                     for rs in p_rescue) and \
                (p_joint is fam_lethal[1] or not fam_lethal[1] or len(cat) == len(cat_all)):
            hopeless.append(v)  # nothing executable holds it (superset pruning)

    def flag_offsets() -> None:
        """A plan held under its final set at offset 0 whose other start offsets the budget left unforked has no
        verdict: it is unjudged (``key [offsets]``), so the report is not complete (never safe)."""
        for v in rep.vulns:
            o = v.outcome or v.base
            if v.verdict == HELD and o is not None and o.held and not o.complete and not v.inferred:
                rep.unjudged.append(f"{v.plan.key} [offsets]")
                rep.exhausted = True

    if live_armed:  # every fork already ran with the live armed set: its verdict is the plan's verdict
        for v in rep.vulns:
            if not v.inferred and v.base is not None:
                v.outcome, v.verdict = v.base, v.base.verdict
        flag_offsets()
        rep.vulns.sort(key=lambda v: v.severity())
        rep.forks, rep.ticks = vf.forks, vf.ticks
        rep.wall_s = time.perf_counter() - t0
        return rep

    # the armed set: credited per needing plan by a direct hold or by containing the plan's held_by
    needing = [v for v in rep.vulns if v.held_by not in ("none",) and not v.inferred]
    cands: dict[str, tuple[Reaction, ...]] = {}
    for v in needing:
        if v.held_by is not None:
            for rs in [*sets, joint, *rescue, *fam_lethal[0], fam_lethal[1], *fam_lethal[2]]:
                if reaction_set_key(rs) == v.held_by:
                    cands[v.held_by] = rs
                    break
    best: tuple | None = None
    for key, rs in cands.items():
        ks = _keys(rs)
        score = 0
        for v in needing:
            if v.tried.get(key) == HELD:
                score += 1
            elif v.held_by is not None and v.held_by != "none":
                hb = cands.get(v.held_by)
                if hb is not None and _keys(hb) <= ks:
                    score += 1
        rank = (-score, sum(r.price for r in rs), key)
        if best is None or rank < best[0]:
            best = (rank, rs)
    armed: tuple[Reaction, ...] = best[1] if best is not None else ()
    if not armed and default_armed:  # insurance (monotone reactions only: the holds stay holds)
        armed = tuple(r for r in cat if r.key in set(default_armed) and r.kind in MONOTONE_KINDS)
    rep.armed = armed
    akey = reaction_set_key(armed)

    # final verdicts under the armed set
    risky = any(r.kind not in MONOTONE_KINDS for r in armed)
    if vf.lookahead and armed and bud.verify_armed:  # the verification forks are independent: start them together
        need = [mk(v.plan, armed) for v in rep.vulns
                if not v.inferred and (v.plan.key, akey) not in outcomes
                and ((v.held_by == "none" and risky) or (v.held_by not in ("none", None)))]
        vf.prefetch(need[: spec_room()])
    for v in rep.vulns:
        if v.inferred:
            continue
        if v.held_by == "none":
            v.verdict, v.outcome = HELD, v.base
            if risky and bud.verify_armed and left():  # a targeting change in the armed set can hurt: check
                o = outcomes.get((v.plan.key, akey)) or fork(v, armed)
                v.outcome, v.verdict = o, o.verdict
            elif risky:
                v.inferred = f"held without reactions; {akey} not forked (budget)"
                rep.unjudged.append(f"{v.plan.key} [armed]")  # the armed set can hurt it: no verdict
                rep.exhausted = rep.exhausted or bud.verify_armed
            continue
        o = outcomes.get((v.plan.key, akey))
        if o is None and v.held_by is not None and armed and bud.verify_armed and left():
            o = fork(v, armed)
            outcomes[(v.plan.key, akey)] = o
        if o is not None:
            v.outcome, v.verdict = o, o.verdict
        elif v.held_by is not None and cands.get(v.held_by) is not None and _keys(cands[v.held_by]) <= _keys(armed):
            v.verdict, v.inferred = HELD, f"held:{akey} contains {v.held_by}"
        else:
            o2 = v.base
            v.outcome = o2
            v.verdict = o2.verdict if o2 is not None else "unresolved"
            if not any(v is h for h in hopeless) and (armed or v.held_by is None):
                v.inferred = f"armed {akey} not forked (budget)"
        if any(v is h for h in hopeless) and not v.held:
            v.inferred = "nothing holds it (all monotone reactions together and every rescue set failed)"
    flag_offsets()
    rep.vulns.sort(key=lambda v: v.severity())
    rep.trigger = trig.live()  # base + the classes of every plan judged with a reaction set
    rep.forks, rep.ticks = vf.forks, vf.ticks
    rep.wall_s = time.perf_counter() - t0
    return rep


# ------------------------------------------------------------------------------------------------------------------
# fix search: a defence purchase that makes the armed set hold the worst plans
# ------------------------------------------------------------------------------------------------------------------

#: [dec-fork-horizon] ticks a fix-grid fork runs past its break (:func:`fix_with_reactions` ``past_break_ticks``;
#: the behaviour key ``threat.fork_past_break_ticks``, frozen at the threat think's prep): 0 = the rule before (stop
#: at the break, candidates that do not hold tie with no purchase), the default everywhere. ``pro.json`` sets 1200 =
#: 20 s, a fixed count (not "the next wave of the family": the plans' spacing is not one number): E10 match 1's forks
#: broke 697-952 ticks after the fork point; 20 s more covers the rest of an all-out rush of the early rounds on an
#: empty board and the leak of the next waves on a board that holds a little
FIX_PAST_BREAK_TICKS = 0
#: the no-purchase column's label in the fix grid's set keys (``<armed key>|-``; never a candidate label)
NO_FIX_LABEL = "-"


def lost_by(o: ForkOutcome, tick: int) -> int:
    """Lives ``o`` had lost before ``tick`` (absolute): from its leak record (a fork past the break records every
    leak; ``ForkOutcome.leaks`` are ticks after the fork point); ``o.lives_lost`` when it ended before ``tick``."""
    if int(o.end_tick) <= int(tick):
        return int(o.lives_lost)
    start = int(o.end_tick) - int(o.ticks)
    return max((int(n) for t, n in o.leaks if start + int(t) < int(tick)), default=0)


def fix_with_reactions(state: "MatchState", me: int, report: VulnReport, policy: ReactionPolicy,
                       candidates: Sequence[Any], *, gd: "GameData | None" = None, opp_cash: float | None = None,
                       threats: int = 2, sim_s: float = 15.0, armed_from: int | None = None,
                       next_decision: int | None = None, period: int = 6, stamp_delay: int = 0,
                       plan_discount: float = 0.5, strip_attacker: bool = False, max_forks: int = 24,
                       executor: Any = None, should_stop: Any = None, past_break_ticks: int | None = None) -> Any:
    """``search.fix_search`` for the vulnerability finder: each candidate purchase is bought at the fork point (its
    price given as extra cash, as ``fix_search`` does) and the worst ``threats`` failing plans are forked with the
    report's armed reaction set; the cheapest candidate that holds them all, else the one losing the fewest lives
    (deaths and unresolved forks penalised as in ``search``), provided it loses fewer than no purchase. Returns a
    ``search.FixReport``. The forks are a fixed grid (candidates x threats within ``max_forks``): on a pool
    (``executor``) they all start at once; they are not escalated (an unresolved fork keeps its penalty).

    [dec-fork-horizon] Past the break (``past_break_ticks``: the threat think passes the behaviour key
    ``threat.fork_past_break_ticks`` frozen at prep; None = :data:`FIX_PAST_BREAK_TICKS`, 0; 0 = the rule
    before): a fork stops at the break (more than tolerance + allowance lives lost), so every candidate that does not
    hold used to lose exactly the break's lives, as no purchase did, and the search answered "no fix" (E10 match 1,
    threat@2652: 19 lives under none and every candidate). When a worst plan's report fork broke, every grid fork runs
    on past its break for at most ``past_break_ticks`` (to its horizon at most; ``VulnForker.past_break_ticks``), and
    the no-purchase column (the armed set alone, ``set_key`` ``<armed>|`` :data:`NO_FIX_LABEL`; outside
    ``max_forks``: at most ``threats`` more forks, consumed only when no candidate held them all: a hold wins
    regardless, and the report's base stays) is forked the same way as the base. Each plan's forks are compared
    at one tick, the earliest end among its forks the tick limit cut (``ForkOutcome.horizon_cut``; a fork that ended
    on its own counts its final loss): the table's lives and ``baseline_lost`` are those. Held / not held is the
    fork's verdict as before (a fork past the break stays "broken", or "dead" when it dies), so only the ranking of
    the candidates that do not hold changes, and a candidate that loses fewer lives than no purchase is chosen. A
    deadline (``should_stop``) before the no-purchase column leaves no base past the break: no choice unless one
    held."""
    from bloonsim.analysis._core import get_gd
    from bloonsim.search.moves import DEATH_PENALTY, UNRESOLVED_PENALTY, FixReport

    gd = get_gd(gd)
    worst = [v for v in report.failing if v.verdict != "error"][: max(1, threats)]

    def loss(o: ForkOutcome | None) -> int:
        if o is None:
            return UNRESOLVED_PENALTY
        return o.lives_lost + (DEATH_PENALTY if o.verdict == "dead" else 0) + (
            UNRESOLVED_PENALTY if o.verdict == "unresolved" else 0)

    base_lost = sum(loss(v.outcome or v.base) for v in worst)
    if not worst or not candidates:
        return FixReport(choice=None, held_all=False, lives_lost=base_lost, baseline_lost=base_lost)
    at = int(state.tick if armed_from is None else armed_from)
    past = FIX_PAST_BREAK_TICKS if past_break_ticks is None else max(0, int(past_break_ticks))
    # [dec-fork-horizon] a worst plan's report fork stopped at the break: every fork of the grid runs on past it, and
    # the no-purchase column ("none": the armed set alone, re-forked the same way) is the base to beat
    none_col = past > 0 and any((v.outcome or v.base) is not None and (v.outcome or v.base).verdict == "broken"
                                for v in worst)
    table = []
    best: tuple | None = None
    n_cand = min(len(candidates), max_forks // len(worst))  # each candidate costs exactly len(worst) forks
    grid: list[tuple[VulnForker, list[Any]]] = []
    eco_rows = eco_stream(policy, state, me, gd)  # the same eco stream as the report's forks
    # the candidates, then the no-purchase column (outside ``max_forks``: at most ``threats`` forks; on a pool
    # prefetched with the grid, consumed only when no candidate held)
    for c in list(candidates[:n_cand]) + ([None] if none_col else []):
        vf = VulnForker(state, me, gd, sim_s=sim_s, attacker_cash=opp_cash, tolerance=report.tolerance,
                        next_decision=next_decision, period=period, stamp_delay=stamp_delay,
                        strip_attacker=strip_attacker, defender_cash_bonus=float(c.cost) if c is not None else 0.0,
                        executor=executor)
        vf.set_eco_stream(eco_rows)
        vf.allowance = report.baseline_lost
        if none_col:
            vf.past_break_ticks = past
        for a in (c.actions if c is not None else ()):  # bought at the fork point, before any rush
            vf.submit_base(me, a)
        def allow(p: RushPlan) -> int | None:  # M1: the report's natural leaks before the plan's horizon ends
            if not report.baseline_leaks:
                return None
            cut = vf.horizon_end(p) - int(state.tick)
            return max((int(n) for t, n in report.baseline_leaks if int(t) < cut), default=0)

        # each failing plan at its worst start offset (the run that failed: "Start offsets")
        shifted = [shift_plan(v.plan, (v.outcome or v.base).offset if (v.outcome or v.base) else 0) for v in worst]
        label = c.label if c is not None else NO_FIX_LABEL
        jobs = [vf.vuln_job(p, policy.fork_copy(report.armed, at, report.trigger if report.trigger is not None
                                                else report.gate_rbe),
                            set_key=report.armed_key + "|" + label, allowance=allow(p)) for p in shifted]
        if vf.lookahead:
            vf.session().prefetch_all(jobs)
        grid.append((vf, jobs))
    outs: list[list[ForkOutcome]] = []
    none_outs: list[ForkOutcome] | None = None
    cand_grid = grid[:-1] if none_col else grid
    try:
        for vf, jobs in cand_grid:  # per candidate: a live deadline (``should_stop``) ends the grid between candidates
            if should_stop is not None and should_stop():
                break
            outs.append([vf.fork(j) for j in jobs])
        if (none_col and outs and not any(all(o.held for o in os_) for os_ in outs)
                and not (should_stop is not None and should_stop())):
            vf, jobs = grid[-1]
            none_outs = [vf.fork(j) for j in jobs]
    finally:
        for vf, _ in grid:
            vf.close()
    ends: list[int | None] = [None] * len(worst)  # per plan: the tick its forks are compared at (None: final)

    def loss_at(o: ForkOutcome, k: int) -> int:
        t = ends[k]
        if t is None or int(o.end_tick) <= t:
            return loss(o)
        return lost_by(o, t) + (UNRESOLVED_PENALTY if o.verdict == "unresolved" else 0)

    if none_outs is not None:
        # each plan is compared at one tick: the earliest end of its forks that the tick limit cut (a fork that
        # ended on its own, the rush gone or dead, counts its final loss)
        ends = [min((int(o.end_tick) for o in [none_outs[k]] + [os_[k] for os_ in outs] if o.horizon_cut),
                    default=None) for k in range(len(worst))]
        base_lost = sum(loss_at(o, k) for k, o in enumerate(none_outs))
    # the deadline came before the no-purchase column: no base past the break, no choice (the table is kept)
    no_base = none_col and none_outs is None and bool(outs) and not any(all(o.held for o in os_) for os_ in outs)
    deaths: dict[str, int] = {}  # [E10 match 9b fix 8] each candidate's earliest death tick (thinks.lethal_fewest)
    base_dead = [int(o.end_tick) for o in (none_outs or [v.outcome or v.base for v in worst])
                 if o is not None and o.verdict == "dead"]
    if base_dead:
        deaths[NO_FIX_LABEL] = min(base_dead)
    for i, (c, os_) in enumerate(zip(candidates, outs)):
        held = all(o.held for o in os_)
        lost = sum(loss_at(o, k) for k, o in enumerate(os_))
        table.append((c.label, c.cost, held, lost))
        dt = [int(o.end_tick) for o in os_ if o.verdict == "dead"]
        if dt:
            deaths[str(c.label)] = min(dt)
        rank_cost = c.cost * (float(plan_discount) if getattr(c, "kind", "") == "plan" else 1.0)
        key = (0 if held else 1, rank_cost if held else lost, rank_cost if not held else 0.0, i)
        if best is None or key < best[0]:
            best = (key, c, held, lost)
    if best is None:
        return FixReport(choice=None, held_all=False, lives_lost=base_lost, baseline_lost=base_lost, table=table,
                         deaths=deaths)
    _, choice, held, lost = best
    if not held and (no_base or lost >= base_lost):
        return FixReport(choice=None, held_all=False, lives_lost=base_lost, baseline_lost=base_lost, table=table,
                         deaths=deaths)
    return FixReport(choice=choice, held_all=held, lives_lost=lost, baseline_lost=base_lost, table=table,
                     deaths=deaths)


# ------------------------------------------------------------------------------------------------------------------
# candidates from the belief, and the checkpoint judge (B9: checkpoints consume the finder's verdict)
# ------------------------------------------------------------------------------------------------------------------

def power_avail_from_belief(belief: Any, tick: int, mode: str = "earliest", *, variants: bool = False) -> Any:
    """The opponent's Bloon Boost for the rush lattice from the interval belief (``OpponentBelief.powers``: uses
    left, ready time: ``mode`` "earliest" = the earliest possible (worst case), "certain" = the latest, i.e. only
    once it is surely off cooldown: ``bounds.OpponentCashModel.powers``); None when the belief has no power view
    (the state's trackers are used). ``variants`` [dec-powers]: a boost variant of his loadout counts too
    (``rushes.BOOST_POWERS``: BloonPower_ImprovedBoost); False = BloonPower_Boost only (the rule before)."""
    from bloonsim.rush.lattice import BOOST_POWERS, PowerAvail

    if belief is None or not hasattr(belief, "powers") or not callable(belief.powers):
        return None
    views = list(belief.powers(int(tick)))
    for name in (BOOST_POWERS if variants else BOOST_POWERS[:1]):  # [dec-powers] Bloon Boost or a variant
        for pb in views:
            if pb.power == name:
                ready = pb.ready_in_hi if mode == "certain" else pb.ready_in_lo
                return PowerAvail(float(ready) if pb.uses_left > 0 else None, name)
    return PowerAvail(None)


def family_shares(round_: int, profile: Any = None, min_rushes: int = 20) -> dict[str, float]:
    """The pro rush profile's family shares (%) of ``round_`` (pooled with its neighbours to ``min_rushes``,
    :meth:`.profiles.RushProfile.pooled`); {} when the profile has too few rushes."""
    from bloonsim.rush.profiles import load_profile

    prof = profile if profile is not None else load_profile(None)
    p = prof.pooled(int(round_), int(min_rushes))
    if p is None or not p["rushes"]:
        return {}
    n = float(p["rushes"])
    return {str(f): 100.0 * float(k) / n for f, k in p["families"].items()}


def due_families(round_: int, pct: float = 10.0, min_rushes: int = 20, profile: Any = None) -> dict[str, float]:
    """The rule of T6: the families with a profile share of at least ``pct`` % at ``round_`` (E10 match 6, round 18:
    Blimp 56 of 108 = 51.9 %; round 17: Blimp 4 of 48 = 8.3 %, below)."""
    return {f: s for f, s in family_shares(round_, profile, min_rushes).items() if s >= float(pct)}


def opponent_plans(state: "MatchState", me: int, gd: "GameData", *, cash: float, income: float | None = None,
                   belief: Any = None, spacing_options: str = "allout", max_plans: int = 12, max_variants: int = 6,
                   max_pairs: int = 4, horizon_s: float = 6.0, boost: str = "earliest",
                   minimal: bool = False, cheap: int | None = None, prior: Any = None,
                   boost_variants: bool = False) -> list[RushPlan]:
    """The opponent's candidate rushes: :func:`.rushes.enumerate_for_state` for their side with ``cash`` (the
    cash model's estimate, :mod:`.bounds`; the belief's upper bound with ``SearchConfig.cash_bound="worst_case"``)
    and the belief's Bloon Boost window (``boost``: see :func:`power_avail_from_belief`).

    ``minimal`` (the live player; DESIGN "Lattice coverage", DIAG_BR fix 8): the minimal single-MOAB, single-BFB
    and single-ZOMG plans with and without Bloon Boost (``rushes.Lattice.minimal_plans``: from the round each
    unlocks, when the cash estimate plus the payouts in ``horizon_s`` pays it) are always in the list, whatever
    ``max_plans`` cuts: added to the ``max_plans`` lattice plans (not replacing them), after its first third. Off
    for the planner's checkpoint judge (its stored lines were searched without them). With ``minimal`` also the
    ``cheap`` cheapest single-class plans (``rushes.Lattice.cheap_plans``; None = ``bounds.json``
    ``lattice_policy.cheap_kills``, 4): the $125 1xZebraSpaced1 / $250 2xZebraSpaced1 kills a lattice scaled to a
    large cash drops. ``prior``: a behaviour's ``PlanPrior`` (the ``plan_prior`` hook; None = the default order).
    ``boost_variants`` [dec-powers]: his Bloon Boost variant counts as his boost (:func:`power_avail_from_belief`)."""
    from bloonsim.rush.lattice import lattice_for_state

    extra_kw: dict[str, Any] = {"prior": prior} if prior is not None else {}
    if boost_variants:
        extra_kw["boost_variants"] = True
    lat = lattice_for_state(state, 1 - me, gd, cash=cash, income=income,
                            powers=power_avail_from_belief(belief, int(state.tick), boost, variants=boost_variants),
                            spacing_options=spacing_options, max_variants=max_variants, max_pairs=max_pairs,
                            horizon_s=horizon_s, **extra_kw)
    plans = lat.plans(max_plans)
    if minimal:
        if cheap is None:
            from bloonsim.opponent.cash_model import load_bounds

            cheap = int((load_bounds().get("lattice_policy") or {}).get("cheap_kills", 4))
        have = {p.key for p in plans}
        extra = []
        # [T6] the next round's MOAB-class plans whose family the pro profile of that round rushes with >= 10 %
        from bloonsim.rush.lattice import upcoming_threat_plans

        due = due_families(int(state.sides[1 - me].round.round) + 1)
        nxt = upcoming_threat_plans(state, 1 - me, gd, cash=cash, income=income, powers=lat.powers, families=due,
                                    horizon_s=horizon_s, boost_variants=boost_variants) if due else []
        for p in lat.minimal_plans() + nxt + lat.cheap_plans(int(cheap)):
            if p.key not in have:
                have.add(p.key)
                extra.append(p)
        if extra:
            pos = min(len(plans), max(1, int(max_plans) // 3))
            plans = plans[:pos] + extra + plans[pos:]
    return plans


#: a no-purchase scan fork's tolerance: never stop at a break (the caller reads the lives lost)
SCAN_NO_BREAK = 1 << 30


def _scan_forker(state: "MatchState", me: int, gd: "GameData", horizon: int, actions: Sequence[Any] = (), *,
                 strip_attacker: bool = False, executor: Any = None) -> VulnForker:
    vf = VulnForker(state, me, gd, sim_s=max(1, int(horizon)) / 60.0, tolerance=SCAN_NO_BREAK,
                    strip_attacker=strip_attacker, executor=executor)
    for a in actions:  # bought at the fork point
        vf.submit_base(me, a)
    return vf


def _granted(state: "MatchState", me: int, shortfall: float) -> "MatchState":
    """[T5] ``state`` itself when the cash on hand pays (``shortfall <= 0``), else a clone with ``shortfall`` added to
    our cash (the window's income / the eco sale the scan table counts)."""
    if shortfall <= 1e-9:
        return state
    from bloonsim.match.snapshot import clone_state

    st = clone_state(state, drop_events=True)
    st.players[me].cash = float(st.players[me].cash) + float(shortfall)
    return st


#: [scan.cycle] (owner 2026-11-05: "quickly selling and rebuying the tower to refresh ability. mainly for big things
#: like ace bomb") an ability slot qualifies when a Damage / DamageSpread under it hits at least this much (game data,
#: ``engine.abilities.ability_slots`` / the aircraft's ManuallyFired weapons): Ace 0-4 Ground Zero (aircraft slot 5,
#: AoE 400 + MultiLayerDamage), Buccaneer 0-4 harpoon (slot 3, 20000 + Kill), Sub 0-4 First Strike (slot 3, 6000),
#: Super 0-4 (slot 6, 1000), Bomb 0-4 (slot 1, 1000); plus the Apprentice 0-4 Phoenix (slot 5, LaunchAircraft
#: PhoenixPlane). Glue / Ice / Mortar / Tack / Spike / Chipper / buff abilities do not qualify.
CYCLE_MIN_DAMAGE = 400.0
CYCLE_AIRCRAFT = ("PhoenixPlane",)
CYCLE_MAX = 3
CYCLE_MIN_SHIFT = 12.0
CYCLE_MAX_SHIFT = 40.0


def _slot_damage(w: Any) -> float:
    best = 0.0
    stack = list(getattr(w, "tasks", ()) or ())
    while stack:
        t = stack.pop()
        if t.type in ("Damage", "DamageSpread"):
            best = max(best, float((t.params or {}).get("Amount", 0) or 0))
        if t.type == "LaunchAircraft" and str((t.params or {}).get("Aircraft", "")).split(".")[0] in CYCLE_AIRCRAFT:
            best = max(best, float("inf"))
        stack.extend(getattr(t, "tasks", None) or getattr(t, "children", None) or ())
    return best


def cycle_ability(gd: "GameData", tower_type: str, min_damage: float = CYCLE_MIN_DAMAGE) -> tuple[int, int, int] | None:
    """[scan.cycle] ``(path, tier, slot)`` of the tower's blimp-relevant ability (module note above), else None."""
    td = gd.towers.get(tower_type)
    if td is None or not td.legal_combos:
        return None
    for path in (1, 0):
        for tier in (4, 3):
            p = [0, 0]
            p[path] = tier
            if tuple(p) not in td.legal_combos:
                continue
            spec = gd.resolved(tower_type, (0,) * p[0] + (1,) * p[1])
            for ws in (spec.weapons, getattr(getattr(spec, "aircraft", None), "weapons", ()) or ()):
                for i, w in enumerate(ws):
                    if w is not None and bool(w.params.get("ManuallyFired", False)) and _slot_damage(w) >= min_damage:
                        return path, tier, i
    return None


def _ability_ready_any(side: Any, gd: "GameData", t: Any, slot: int, ready: Any) -> bool:
    """The tower's ability ``slot`` is ready: its own weapon, else (Ace Ground Zero, Heli) its aircraft's
    (``engine.abilities.aircraft_user``: the first ready aircraft of the slot)."""
    from bloonsim.engine.abilities import _ability_slots_of, aircraft_user
    from bloonsim.engine.towers import spec as _spec

    try:
        own = _ability_slots_of(_spec(gd, t).weapons)
    except Exception:  # noqa: BLE001 - the tower's weapons as they stand
        own = (slot,) if slot < len(t.weapons) and t.weapons[slot] is not None else ()
    if own:  # the use_ability route: the tower's own ability slots first
        return slot in own and bool(ready(t, slot))
    try:
        u = aircraft_user(side, gd, t, slot)
    except Exception:  # noqa: BLE001 - no aircraft route: not ready
        return False
    return u is not None and bool(ready(u[0], u[1])) and bool(getattr(u[0], "enabled", True))


_ABILITY_ICONS: dict[int, dict[str, tuple[str, ...]]] = {}


def cycle_live_refusal(gd: "GameData", tower_type: str) -> str:
    """[scan.cycle live] Why the UI enactor cannot fire ``tower_type``'s ability (its UseAbility path clicks the HUD
    CAbilityButton whose sprite is one of the type's AbilityIcons.json icons: ``enact_ui.ability_button``); "" = it
    can (the button's extra["ability_ready"] is read at click time)."""
    table = _ABILITY_ICONS.get(id(gd))
    if table is None:
        table = {}
        try:
            from bloonsim.ui.catalog import make_catalog

            items = (make_catalog(gd).raw("ScreenDefinitions/AbilitySelectionScreen/AbilityIcons.json")
                     or {}).get("Items") or {}
            for k, rows in items.items():
                table[str(k)] = tuple(str(r[f]) for r in rows for f in ("Icon", "AltIcon") if r.get(f))
        except Exception:  # noqa: BLE001 - no data file: no button to find
            table = {}
        _ABILITY_ICONS[id(gd)] = table
    if not table.get(tower_type):
        return f"no HUD ability icon for {tower_type} (AbilityIcons.json): the enactor cannot find its button"
    return ""


def _probe_cycle(state: "MatchState", me: int, gd: "GameData", pre: tuple, typ: str, path: int, tier: int,
                 slot: int | None, grant: float = 0.0) -> tuple | None:
    """The cycle's full action tuple with the rebuilt tower's id (a two-tick probe on a clone: the place lands, the
    tiers and the ability are accepted), else None (an invalid spot / an unaffordable tier). ``slot`` None: no
    ability (a new-tower chain: :func:`new_tower_chains`). The follow-ups carry the clone's id of the placed tower;
    the fix rung binds it to the real one once the placement shows (``SearchPlayer._fix_ref_action``)."""
    from bloonsim.fast.rollout import Rollout
    from bloonsim.match.actions import UpgradeTower, UseAbility

    try:
        if grant > 0.0:  # the table's budget counts income / sales the cash on hand does not hold yet
            state = _granted(state, me, max(0.0, float(grant) - float(state.players[me].cash)))
        r = Rollout(state, gd)
        old = set(r.state.sides[me].towers)
        for a in pre:
            r.submit(me, a)
        r.step(1)
        new = [int(t.id) for t in r.state.sides[me].towers.values()
               if t.kind == "tower" and t.type_name == typ and t.id not in old]
        if not new:
            return None
        nid = new[0]
        t = r.state.sides[me].towers[nid]
        acts = tuple(pre) + tuple(UpgradeTower(nid, path) for _ in range(tier - t.upgrade_seq.count(path)))
        if slot is not None:
            acts += (UseAbility(nid, slot),)
        r2 = Rollout(state, gd)
        for a in acts:
            r2.submit(me, a)
        r2.step(2)
        t2 = r2.state.sides[me].towers.get(nid)
        if t2 is None or t2.upgrade_seq.count(path) < tier:
            return None
        return acts
    except Exception:  # noqa: BLE001 - no cycle from this state
        return None


class _UniformStream:
    """``uniform(a, b)`` over a seeded ``bloonsim.rng.Stream`` (the default draw of :func:`cycle_candidates`)."""

    def __init__(self, seed: int) -> None:
        from bloonsim.rng import Stream, splitmix64

        self.s = Stream(state=splitmix64(int(seed)))

    def uniform(self, a: float, b: float) -> float:
        return float(a) + (float(b) - float(a)) * self.s.random()


def cycle_candidates(state: "MatchState", me: int, gd: "GameData", *, cap: float, loadout: Iterable[str] = (),
                     rng: Any = None, min_shift: float = CYCLE_MIN_SHIFT, max_shift: float = CYCLE_MAX_SHIFT,
                     max_n: int = CYCLE_MAX, min_damage: float = CYCLE_MIN_DAMAGE) -> list[Any]:
    """[scan.cycle] (owner 2026-11-05: "have that as a defence option, quickly selling and rebuying the tower to
    refresh ability ... slight position changes and timing randomness on each sell / rebuy") ``cycle:<type>#<id>``
    rows: a standing tower at its ability tier (:func:`cycle_ability`) whose ability is not ready is sold, placed
    again at a valid spot ``min_shift``..``max_shift`` units from the sold spot (random among valid draws), tiered to
    the ability and fired; ``cycle:<type>`` rows: a loadout ability tower not standing, placed at its best spot
    (``reactions.placement_candidates``), tiered, fired. Cost = the place + tiers - the sale (``reactions.sell_values``).
    At most ``max_n`` rows (``scan.cycle_max``). The forks apply them at the fork point like any candidate."""
    import math

    from bloonsim.economy.sells import sell_values
    from bloonsim.maps_ai.placement import placement_candidates
    from bloonsim.search.moves import DefenceCandidate
    from bloonsim.engine.abilities import ability_ready
    from bloonsim.engine.placement import can_place
    from bloonsim.match.actions import PlaceTower, SellTower

    rng = rng if rng is not None else _UniformStream(int(state.tick))
    pm = float(gd.rules.price_modifier)
    out: list[Any] = []
    towers = state.sides[me].towers
    sells = dict(sell_values(state, gd, me, {t.type_name for t in towers.values()}))

    def price(typ: str, path: int, have: int, tier: int) -> float:
        td = gd.towers[typ]
        return pm * (float(td.base_cost) + sum(float(p) for p in td.upgrade_prices[path][:tier]))

    standing = set()
    for tid, t in sorted(towers.items()):
        if len(out) >= max_n:
            break
        if getattr(t, "kind", "tower") != "tower":
            continue
        ab = cycle_ability(gd, t.type_name, min_damage)
        if ab is None:
            continue
        path, tier, slot = ab
        if t.upgrade_seq.count(path) < tier:
            continue
        standing.add(t.type_name)
        if _ability_ready_any(state.sides[me], gd, t, slot, ability_ready):
            continue  # ready: the ``abilities`` candidate fires it without a sale
        cost = price(t.type_name, path, 0, tier) - float(sells.get(int(tid), 0.0))
        if cost > float(cap) + 1e-9:
            continue
        x0, y0 = float(t.x), float(t.y)
        probes = 0
        for _try in range(96):
            # the sold footprint still blocks its own tick: draws within the bound first, then wider rings; the
            # map's mask / overlap check (engine.placement.can_place) filters a draw before the clone probe
            r = rng.uniform(float(min_shift), float(max_shift) * (1 + _try // 24))
            a = rng.uniform(0.0, 2.0 * math.pi)
            x1, y1 = x0 + r * math.cos(a), y0 + r * math.sin(a)
            try:
                if not can_place(state.sides[me], gd, state.config.map_name, t.type_name, x1, y1).ok:
                    continue
            except Exception:  # noqa: BLE001 - no cheap check: the probe decides
                pass
            probes += 1
            if probes > 8:
                break
            pre = (SellTower(int(tid)), PlaceTower(t.type_name, x1, y1))
            acts = _probe_cycle(state, me, gd, pre, t.type_name, path, tier, slot, grant=max(0.0, cost) + 1.0)
            if acts is not None:
                out.append(DefenceCandidate(actions=acts, cost=max(0.0, cost), kind="extra",
                                            label=f"cycle:{t.type_name.replace('Monkey', '')[:6]}#{tid}"))
                break
    for typ in loadout:
        if len(out) >= max_n or typ in standing:
            continue
        ab = cycle_ability(gd, typ, min_damage)
        if ab is None:
            continue
        path, tier, slot = ab
        cost = price(typ, path, 0, tier)
        if cost > float(cap) + 1e-9:
            continue
        pc = placement_candidates(state, gd, me, (typ,))
        if not pc:
            continue
        acts = _probe_cycle(state, me, gd, (pc[0][1],), typ, path, tier, slot, grant=cost + 1.0)
        if acts is not None:
            out.append(DefenceCandidate(actions=acts, cost=cost, kind="extra", label=f"cycle:{typ.replace('Monkey', '')[:6]}"))
    return out


__all__ = ["DEFAULT_START_OFFSETS", "FIX_PAST_BREAK_TICKS", "ForkOutcome", "NO_FIX_LABEL", "RushVuln",
           "SCAN_NO_BREAK", "VulnBudget", "VulnForker", "VulnReport", "eco_stream", "find_vulnerabilities",
           "fix_with_reactions", "lost_by", "parse_offsets", "plain_prices", "reaction_sets", "shift_plan"]
