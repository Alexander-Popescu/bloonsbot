"""Macro actions: the typed, costed, gated candidates of the spend decision (``decision.player.SearchPlayer._spend``;
``docs/ACTION_SPACE_SCOPING_2026-10-19.md`` §2.1, ``docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md`` §2b).

One decision: the finders' applied results, the line and the eco policy become a :class:`Candidates` list of
:class:`MacroAction` objects; an arbiter (:class:`PriorityArbiter`: today's seven rungs, in today's order with today's
conditions) chooses among them and emits each choice through the existing ``ScriptedPlayer`` helpers (the actuation
layer: ``_issue_send``, ``_buy_step``, ``_choose_spot``, ``_queue_capacity``, behind an :class:`Actuation`). Every
hold of cash is a :class:`HoldAction` (amount, until, reason, source) instead of a bare ``budget.reserve +=``.

The refactor changes no decision: the arbiter reproduces the rungs

    1 reaction > 2 fix hold / buy > 3 kill order > 4 save-for-kill > 5 line step > 6 eco above R(t) > 7 bananas

with the same conditions (``DESIGN.md`` "The spend decision"); the headless matches of ``tests/decision`` are
digest-equal to main (``tests/decision/test_actions.py``).

Options (§2b): a :class:`MacroAction` exposes its initiation set (:meth:`MacroAction.initiation`), its internal
policy (:meth:`MacroAction.emit`), its termination (:meth:`MacroAction.terminated`) and the verdict that licenses it
(:attr:`MacroAction.gate`, a :class:`GateRef`). The temporally extended options (a kill order, a fix need, a pending
kill, a save-for-kill hold) keep their progress in the mutable records they had (``KillOrder``, ``FixNeed``, the
``_kill_pending`` / ``_kill_hold`` dicts of the player); the action objects over them are frozen. The player writes one
row per option start and end (``SearchPlayer.option_log``) with the gate and the outcome at termination.

**Gates** (§2.4, exact: never a behaviour parameter): a :class:`SendPlanAction` carries the robust kill verdict of
the think that found it (``kill``; ``counter`` with the survive / held / race mode; a pending kill keeps its think's);
a :class:`FixAction` the report whose fix search held (``fix``) or the unheld checkpoint; a :class:`ReactionAction` is
the policy's (``react``); a :class:`LineStepAction` is the line's prior (``line``, no verdict); an
:class:`EcoSendAction` is licensed by "no hold applies" (``eco``). A later arbiter chooses among gated candidates; it
cannot create an ungated action.

**Determinism** (§2.3): everything here reads the Observation, the player's decision state and the knowledge
tables; no wall time, no randomness.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, ClassVar, Iterator, Sequence

from bloonsim.match.actions import PlaceTower, SellTower, SendBloons, UpgradeTower
from bloonsim.players.scripted import ScriptedPlayer, _Pending

if TYPE_CHECKING:
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation


# =====================================================================================================
# gate references and the actuation handle
# =====================================================================================================

@dataclass(frozen=True, slots=True)
class GateRef:
    """Which verdict licenses an action (``DecisionRecord.candidates[].gate``, scoping §2.5).

    ``kind``: ``kill`` (a kill think's robust verdict), ``counter`` (a counter-rush: the event's held / survives /
    race verdict), ``fix`` (a vulnerability report whose fix search held, or an unheld checkpoint), ``react`` (the
    reaction policy's own decision), ``line`` (the line: a prior, no verdict), ``eco`` (licensed by "no hold
    applies"), ``curve`` (the kill curve's robust kill within N payouts). ``query_id``: the think / report it comes
    from (``kill@t1234``, ``threat@t1200``, ``event@t1200``, ``checkpoint@t900``, ``policy``, ``line:<name>``).
    ``verdict``: the verdict's name (``robust``, ``held``, ``survives``, ``race``, ``unheld``, ``armed``, ``prior``,
    ``no_hold``)."""

    kind: str
    query_id: str = ""
    verdict: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "query_id": self.query_id, "verdict": self.verdict}


GATE_REACT = GateRef("react", "policy", "armed")
GATE_ECO = GateRef("eco", "", "no_hold")
#: the eco floor's sends (behaviour key ``eco.floor``): licensed by the window's quota, not by "no hold applies"
GATE_FLOOR = GateRef("eco", "floor", "quota")
#: [dec-eco-target] the eco floor's sends above the quota (behaviour key ``eco.target``): licensed by the income
#: deficit against the pro income curve (``decision/income_curve.json``)
GATE_TARGET = GateRef("eco", "floor", "target")


class Actuation:
    """The spend decision's handle on the actuation layer: the player (its ``ScriptedPlayer`` helpers and decision
    state), the decision's cash budget and its list of pending purchases. :meth:`emit` runs one action and records
    the choice; :meth:`hold` applies a :class:`HoldAction` to the budget."""

    __slots__ = ("player", "budget", "out", "choices", "holds")

    def __init__(self, player: Any, budget: Any, out: list[_Pending]) -> None:
        self.player = player
        self.budget = budget
        self.out = out
        self.choices: list[Choice] = []
        self.holds: list[HoldAction] = []

    def emit(self, obs: "Observation", action: "MacroAction") -> list["Action"]:
        """Run ``action.emit`` and record the choice (the match actions it added and their cost)."""
        n = len(self.out)
        acts = action.emit(obs, self)
        if acts:
            cost = sum(float(p.cost) for p in self.out[n:])
            self.choices.append(Choice(action=action, actions=tuple(acts), cost=cost, tick=int(obs.tick)))
        return acts

    def hold(self, h: "HoldAction") -> "HoldAction":
        """Keep ``h.amount`` of the budget from the later rungs and record the hold."""
        self.budget.reserve += float(h.amount)
        self.holds.append(h)
        return h


@dataclass(frozen=True, slots=True)
class Choice:
    """One emitted action of a decision (``DecisionRecord.choices.emitted[]``)."""

    action: "MacroAction"
    actions: tuple[Any, ...]
    cost: float
    tick: int

    def as_dict(self) -> dict[str, Any]:
        """The ``choices.emitted`` row: the action's kind, key, cost, the match actions' class names and the
        action's gate (the verdict that licensed it; None for a collection)."""
        g = self.action.gate
        return {"kind": self.action.kind, "key": self.action.key, "cost": round(float(self.cost), 2),
                "actions": [type(a).__name__ for a in self.actions], "gate": g.as_dict() if g is not None else None}


# =====================================================================================================
# the protocol
# =====================================================================================================

class MacroAction:
    """The common protocol (scoping §2.1). Subclasses are frozen dataclasses registered in :data:`ACTIONS`.

    * :attr:`key`: a stable string naming the action within its kind;
    * :meth:`cost`: the cash the action spends from this decision on (None = unknown / not priced);
    * :meth:`emit`: the internal policy: the match actions for this decision through the actuation layer;
    * :attr:`source`: who proposed it (``policy``, ``threat``, ``event``, ``checkpoint``, ``kill``, ``counter``,
      ``pending``, ``curve``, ``line``, ``eco``);
    * :attr:`gate`: the verdict that licenses it (None: nothing to license, e.g. a collection);
    * :meth:`initiation`: the option can start on this decision (unlocked, due, something left to do);
    * :meth:`terminated`: the option is over (bought / dispatched / expired)."""

    kind: ClassVar[str] = ""
    source: str
    gate: GateRef | None

    @property
    def key(self) -> str:
        raise NotImplementedError

    def cost(self, obs: "Observation", knowledge: Any) -> float | None:
        return None

    def emit(self, obs: "Observation", act: Actuation) -> list["Action"]:
        raise NotImplementedError

    def initiation(self, obs: "Observation") -> bool:
        return True

    def terminated(self, obs: "Observation") -> bool:
        return True

    def as_dict(self, obs: "Observation | None" = None, knowledge: Any = None) -> dict[str, Any]:
        """A ``DecisionRecord.candidates[]`` row (scoping §2.5; ``score`` / ``rank`` are the arbiter's)."""
        cost = self.cost(obs, knowledge) if obs is not None else None
        return {"kind": self.kind, "key": self.key, "cost": None if cost is None else round(float(cost), 2),
                "source": self.source, "gate": self.gate.as_dict() if self.gate is not None else None}


ACTIONS: dict[str, type[MacroAction]] = {}


def _register(cls: type[MacroAction]) -> type[MacroAction]:
    ACTIONS[cls.kind] = cls
    return cls


# =====================================================================================================
# the progress records of the extended options (today's mutable types; the actions over them are frozen)
# =====================================================================================================

@dataclass(slots=True)
class KillOrder:
    """The progress of a :class:`SendPlanAction` (a kill order): its remaining sends and their not-before offsets,
    the boost, the eco sells still to issue. Created by ``SearchPlayer._order_from_plan`` (and directly by the
    best-response player's fallback finder, ``eval/players.py``)."""

    sends: list[tuple[str, bool, bool]]  # (bloonset, camo, regrow), in order
    boost: bool
    created: int
    expires: int
    label: str
    cost: float
    boosted: bool = False
    #: not-before tick offsets (after ``created``) of the remaining sends, in order (kill finder plans with spacing
    #: or a delayed start; empty = each send as soon as the queue and the cash allow)
    offsets: list[int] = field(default_factory=list)
    boost_at: int = 0  # fire the boost together with this send index (0 = the first)
    issued: int = 0
    #: eco tower ids to sell before the sends (a kill funded by the kill gate's sell bound)
    sells: list[int] = field(default_factory=list)
    #: the verdict that licensed the order (None: an order made outside the decision player, e.g. ``br``'s stub)
    gate: GateRef | None = None
    source: str = "kill"
    #: the frozen action over this order (built once: the option keeps its identity across decisions)
    action: "SendPlanAction | None" = None
    #: [dec-powers] "pro" (behaviour ``kill.burst``): the order goes out as one burst (:meth:`SendPlanAction.emit`):
    #: the boost just before the send it is fired with and never without it, nothing while the next send cannot go
    #: out; "" = the rule before
    burst: str = ""
    #: our Bloon Boost power (its name in the loadout: BloonPower_ImprovedBoost in E10 match 4); "" = the config's
    power: str = ""
    #: the boost's not-before offset after ``created`` (the plan's ``boost_tick``; the lead before its send)
    boost_offset: int = 0
    #: [boost-exit] the anchor bloon's planned spawn after ``created`` (an exit-timed boost never lands at or after
    #: it: a late burst fires the boost with its first send instead); 0 = not an exit boost
    boost_spawn: int = 0
    #: the plan's schedule as data for the executor (``RushPlan.burst``, absolute ticks): (tick, kind, name)
    schedule: list[tuple[int, str, str]] = field(default_factory=list)
    #: the burst inputs issued so far: (intended tick, kind, name), in issue order (the executor paces by these)
    issued_at: list[tuple[int, str, str]] = field(default_factory=list)
    #: why the burst's next input waits ("" = nothing waiting), set at every emission
    waiting: str = ""
    #: ticks the burst started late (its first input held past its planned tick: the whole schedule moves with it,
    #: its gaps kept); -1 = not started
    delay: int = -1

    @property
    def total_sends(self) -> int:
        return self.issued + len(self.sends)


@dataclass(slots=True)
class FixNeed:
    """A defence purchase the finders say we need (a vulnerability report's fix, or a checkpoint the board does not
    hold), with the tick it is needed by. The spend decision holds its cost until ``needed_by - fix_lead_ticks``
    (the latest safe moment: the failing plan's first purchase, the checkpoint's deadline) and buys it then; a later
    report that holds without it drops it (``ScriptedBasePlayer`` buys it at once, the rule before)."""

    cand: Any  # decision.search.DefenceCandidate
    created: int
    expires: int
    needed_by: int
    source: str = "threat"  # "threat" | "event" (a rush event's re-check) | "checkpoint"
    plans: tuple[str, ...] = ()  # the failing plans it was chosen for (keys)
    done: int = 0  # actions (or plan steps) issued so far
    spent: float = 0.0  # cash committed to it so far
    state: str = "new"  # "new" | "hold" | "buy"
    #: [scan.cycle / new-tower chains] a placement's follow-ups name the tower the candidate's own PlaceTower makes
    #: (its fork's probe id): probe id -> the index of that PlaceTower (None: not computed yet), probe id -> (the
    #: issued PlaceTower, issue tick, own tower ids standing then), probe id -> the real id once the Observation shows
    #: it (``SearchPlayer._fix_ref_action``)
    ref_of: dict[int, int] | None = None
    ref_place: dict[int, tuple[Any, int, frozenset]] = field(default_factory=dict)
    refs: dict[int, int] = field(default_factory=dict)
    #: [scan.cycle live] the sampled gap (ticks) before each part (``HumanGaps.cycle_plan``); the last part's tick
    gaps: tuple[int, ...] = ()
    last_tick: int = -1

    @property
    def gate(self) -> GateRef:
        return GateRef("fix", f"{self.source}@t{self.created}",
                       "unheld" if self.source == "checkpoint" else "held")

    @property
    def n_parts(self) -> int:
        c = self.cand
        return len(c.steps) if c.kind == "plan" else len(c.actions)


# =====================================================================================================
# the actions
# =====================================================================================================

@_register
@dataclass(frozen=True, slots=True)
class ReactionAction(MacroAction):
    """The reaction policy's actions of this decision (powers, targeting, abilities, sell-and-upgrade, emergency
    buys), decided on this Observation by ``ReactionPolicy.live`` (fork == live). One-shot: emitted first."""

    kind: ClassVar[str] = "reaction"
    actions: tuple[Any, ...]
    costs: tuple[float, ...]
    source: str = "policy"
    gate: GateRef | None = GATE_REACT

    @property
    def key(self) -> str:
        return "react:" + ",".join(type(a).__name__ for a in self.actions)

    def cost(self, obs: "Observation", knowledge: Any) -> float | None:
        return float(sum(self.costs))

    def initiation(self, obs: "Observation") -> bool:
        return bool(self.actions)

    def emit(self, obs: "Observation", act: Actuation) -> list["Action"]:
        now = int(obs.tick)
        act.out.extend(_Pending(a, now, "react", cost=c) for a, c in zip(self.actions, self.costs))
        act.budget.spend(float(sum(self.costs)))
        return list(self.actions)

    @classmethod
    def of(cls, react: Sequence[Any], costs: Sequence[float]) -> "ReactionAction | None":
        if not react:
            return None
        cs = tuple(float(c) for c in costs) if len(costs) == len(react) else (0.0,) * len(react)
        return cls(actions=tuple(react), costs=cs)


@_register
@dataclass(frozen=True, slots=True)
class FixAction(MacroAction):
    """The fix need (:class:`FixNeed`): a defence candidate the fix search found to hold (or an unheld checkpoint's
    plan steps), bought from ``due = needed_by - fix_lead_ticks`` on, one purchase per decision, each after the
    previous one's result; before ``due`` the spend decision holds its cost (a :class:`HoldAction`, reason ``fix``)."""

    kind: ClassVar[str] = "fix"
    label: str
    total: float
    needed_by: int
    due: int
    need: FixNeed = field(compare=False)
    source: str = "threat"
    gate: GateRef | None = None

    @property
    def key(self) -> str:
        return f"fix:{self.label}"

    def cost(self, obs: "Observation", knowledge: Any) -> float | None:
        return max(0.0, float(self.total) - float(self.need.spent))

    def initiation(self, obs: "Observation") -> bool:
        """Due: bought from this decision on (before it the option holds its cost)."""
        return int(obs.tick) >= self.due and not self.terminated(obs)

    def terminated(self, obs: "Observation") -> bool:
        return self.need.done >= self.need.n_parts or int(obs.tick) > self.need.expires

    def hold(self, obs: "Observation", payouts: int) -> "HoldAction":
        """The hold before the due tick: the cost left less our income over ``payouts`` payouts until then."""
        left = max(0.0, float(self.total) - float(self.need.spent))
        income = float(obs.me.income or 0.0)
        return HoldAction(amount=max(0.0, left - max(0.0, income) * int(payouts)), until=self.due, reason="fix",
                          source=self.label, gate=self.gate, text=f"fix {self.label} ${self.total:.0f} until t{self.due}")

    def emit(self, obs: "Observation", act: Actuation) -> list["Action"]:
        """Actuation of the fix need: its plan steps through the step machinery (urgent: an unaffordable one
        reserves its cost) or its actions in order, one purchase per decision, each after the previous one's result.
        Updates the need's progress (``done``, ``spent``); the player ends the option when every part is bought."""
        p = act.player
        o = self.need
        c = o.cand
        out = act.out
        budget = act.budget
        n_out = len(out)
        nxt = c.actions[o.done] if c.kind != "plan" and o.done < len(c.actions) else None
        free_next = type(nxt).__name__ in ("ActivatePower", "UseAbility")  # [dec-powers] no purchase to wait for
        if not free_next and any(q.kind in ("place", "upgrade") for q in p._pending):
            return []  # wait for the previous purchase's result
        if c.kind == "plan":
            while o.done < len(c.steps):
                i = c.steps[o.done]
                if p._step_skipped[i] or p._step_is_done(i, obs):
                    o.done += 1
                    continue
                n_before = len(out)
                reserve0 = budget.reserve
                p._buy_step(obs, i, True, budget, out)
                if budget.reserve > reserve0:  # urgent step not affordable: its cost is kept from the later rungs
                    act.holds.append(HoldAction(amount=budget.reserve - reserve0, until=None, reason="step",
                                                source=self.label, gate=self.gate))
                if len(out) > n_before:
                    o.done += 1
                break
        else:
            towers = {t.id: t for t in p._my_towers(obs)}
            ref = getattr(p, "_fix_ref_action", None)
            while o.done < len(c.actions):
                a = c.actions[o.done]
                if ref is not None:
                    # [scan.cycle] a follow-up of the candidate's own placement gets the placed tower's real id
                    # (None: not on the field yet, or the sampled gap not over: wait)
                    a = ref(obs, o, a)
                    if a is None:
                        break
                if type(a).__name__ in ("ActivatePower", "UseAbility"):
                    # [dec-powers] the scan's free hold (a power use, the ready abilities): no cash, issued at once
                    # (an ability set goes out together)
                    out.append(_Pending(a, int(obs.tick), "power" if type(a).__name__ == "ActivatePower"
                                        else "react"))
                    o.done += 1
                    if o.done < len(c.actions) and type(c.actions[o.done]).__name__ == "UseAbility":
                        continue
                    break
                if type(a).__name__ == "SellTower":
                    # [sell to defend] the scan's "sell X + buy Y": the sale first, the purchase from its cash at
                    # the next decision
                    if getattr(a, "tower_id", None) in towers:
                        out.append(_Pending(a, int(obs.tick), "sell"))
                    o.done += 1
                    break
                cost = p._action_cost(obs, a, towers)
                if cost is None:  # tower gone / unknown: drop this action
                    o.done += 1
                    continue
                if cost > budget.free:
                    act.hold(HoldAction(amount=float(cost), until=None, reason="need", source=self.label,
                                        gate=self.gate))
                    break
                kind = "place" if isinstance(a, PlaceTower) else "upgrade"
                out.append(_Pending(a, int(obs.tick), kind, cost=cost))
                budget.spend(cost)
                o.done += 1
                break
        o.spent += sum(q.cost for q in out[n_out:])
        if len(out) > n_out:
            o.last_tick = int(obs.tick)  # [scan.cycle live] the next part's sampled gap counts from here
        return [q.action for q in out[n_out:]]

    @classmethod
    def of(cls, need: FixNeed, lead_ticks: int) -> "FixAction":
        return cls(label=str(need.cand.label), total=float(need.cand.cost), needed_by=int(need.needed_by),
                   due=int(need.needed_by) - int(lead_ticks), need=need, source=need.source, gate=need.gate)


@_register
@dataclass(frozen=True, slots=True)
class SendPlanAction(MacroAction):
    """A kill order: the sends of a kill finder plan in order at their not-before offsets (``RushPlan.offsets()``,
    the same schedule ``KillFinder.run`` forked: ``plan.purchase_ticks``), the Bloon Boost with the planned send,
    the eco sells first for a sell-funded kill; the rest of the rush held (reason ``order``). Progress in
    :class:`KillOrder`."""

    kind: ClassVar[str] = "send_plan"
    label: str
    sends: tuple[tuple[str, bool, bool], ...]
    offsets: tuple[int, ...]
    boost: bool
    boost_at: int
    sells: tuple[int, ...]
    created: int
    expires: int
    plan_cost: float
    order: KillOrder = field(compare=False)
    source: str = "kill"
    gate: GateRef | None = None

    @property
    def key(self) -> str:
        return f"send:{self.label}"

    def purchase_ticks(self) -> tuple[int, ...]:
        """The absolute not-before tick of every send: ``created + offset`` (a spaced plan; the kill finder's fork
        buys at ``RushPlan.purchase_ticks``, equal when the order is created at the plan's ``tick0``). Empty for an
        all-out plan: each send as soon as the queue and the cash allow."""
        return tuple(self.created + int(o) for o in self.offsets)

    def cost(self, obs: "Observation", knowledge: Any) -> float | None:
        """The remaining sends' price from the send menu (the plan's cost when none is priced)."""
        menu = {o.bloonset: o for o in obs.send_menu}
        total = 0.0
        for name, camo, regrow in self.order.sends:
            opt = menu.get(name)
            if opt is None:
                continue
            c, _, _ = ScriptedPlayer._send_cost(opt, camo, regrow)
            total += c or 0.0
        return total if self.order.sends else 0.0

    def initiation(self, obs: "Observation") -> bool:
        k = self.order
        return int(obs.tick) <= k.expires and bool(k.sends)

    def terminated(self, obs: "Observation") -> bool:
        k = self.order
        return not k.sends or int(obs.tick) > k.expires

    def emit(self, obs: "Observation", act: Actuation) -> list["Action"]:
        p = act.player
        k = self.order
        out = act.out
        budget = act.budget
        n_out = len(out)
        if k.sells:  # sell-funded kill: the eco sells first, the sends from the next decision on (their cash)
            mine = {t.id for t in p._my_towers(obs)}
            for tid in k.sells:
                if tid in mine:
                    out.append(_Pending(SellTower(tid), int(obs.tick), "sell"))
            k.sells = []
            return [q.action for q in out[n_out:]]
        if k.burst == "pro":
            return self._emit_burst(obs, act)

        def boost() -> None:
            from bloonsim.match.actions import ActivatePower

            name = k.power or p.cfg.power_names.bloon_boost
            pv = p._power_views(obs).get(name)
            if pv is not None and pv.uses_left > 0 and pv.ready_in <= 0 and not p._pending_kind("power"):
                out.append(_Pending(ActivatePower(name), int(obs.tick), "power"))
            k.boosted = True

        if k.boost and not k.boosted and k.issued >= k.boost_at:
            boost()
        menu = {o.bloonset: o for o in obs.send_menu}
        cap = p._queue_capacity(obs)
        while k.sends and cap > 0:
            if k.offsets and obs.tick < k.created + k.offsets[0]:
                break  # spaced plan: not yet
            name, camo, regrow = k.sends[0]
            opt = menu.get(name)
            if opt is None or not opt.unlocked:
                k.sends.pop(0)
                if k.offsets:
                    k.offsets.pop(0)
                k.issued += 1
                continue
            cost, camo, regrow = p._send_cost(opt, camo, regrow)
            if cost is None or cost > budget.free:
                break
            if k.boost and not k.boosted and k.issued >= k.boost_at:
                boost()
            p._issue_send(obs, opt, camo, regrow, cost, out)
            budget.spend(cost)
            k.sends.pop(0)
            if k.offsets:
                k.offsets.pop(0)
            k.issued += 1
            cap -= 1
        if k.boost and not k.boosted and not k.sends and k.issued >= k.boost_at:
            boost()  # [boost-exit] a boost after the last send: its own step, after the sends
        # the rest of the rush is held from the later rungs
        rest = 0.0
        for name, camo, regrow in k.sends:
            opt = menu.get(name)
            if opt is not None:
                c, _, _ = p._send_cost(opt, camo, regrow)
                rest += c or 0.0
        if rest > 0.0:
            act.hold(HoldAction(amount=rest, until=k.expires, reason="order", source=self.label, gate=self.gate))
        return [q.action for q in out[n_out:]]

    def _emit_burst(self, obs: "Observation", act: Actuation) -> list["Action"]:
        """[dec-powers] The kill order as one burst (``KillOrder.burst`` "pro"; owner 2026-11-04: "the boost goes out
        only if the sends can go out"). This decision's batch: the next sends in order whose not-before tick falls
        before the next decision (``created`` + offset <= now + the decision period), each one the State shows
        unlocked, not refused as locked by the game (``EnactMemory``), affordable from the free cash and with room in
        the queue; the first send that cannot go out ends the batch (the rest waits: never a later send ahead of an
        earlier one). When the boost goes with a send of the batch it is issued just before it, only if it is ready
        (a use left, off cooldown, no power pending): a boost not ready holds that send and the ones after it; a
        boost with no use left is dropped (the order goes on unboosted, logged). [boost-exit] A boost after the last
        send (``boost_at`` = the number of sends) is the batch's last input at its own tick, with the batch that holds
        the last send (not ready: that send waits); a late burst's delay is measured from the first send when the
        boost follows it, and an exit boost that would land at or after the anchor's spawn (``boost_spawn``) is fired
        with the first send instead (one line). An empty batch issues nothing (no boost either). Each input's intended tick is recorded (``KillOrder.issued_at``, the player's
        ``burst_out``): the executor paces the inputs by them."""
        from bloonsim.match.actions import ActivatePower

        p = act.player
        k = self.order
        out = act.out
        budget = act.budget
        n_out = len(out)
        now = int(obs.tick)
        horizon = now + max(1, int(getattr(p, "_dec_period", 1) or 1))
        menu = {o.bloonset: o for o in obs.send_menu}
        locked = p._locked_sets() if hasattr(p, "_locked_sets") else frozenset()
        cap = p._queue_capacity(obs)
        free = float(budget.free)
        batch: list[tuple[int, Any, bool, bool, float]] = []
        why = ""
        # a burst not started yet starts now at the earliest: its schedule moves by the delay, the gaps kept. The delay
        # is measured from the burst's first input: the boost when it leads the sends, else the first send ([boost-exit]:
        # an exit boost keeps its offset after the first send, not shifted onto the anchor's spawn)
        pending = k.boost and not k.boosted
        shift = k.delay
        if shift < 0:
            s0 = int(k.offsets[0]) if k.offsets else (0 if k.boost_spawn else int(k.boost_offset))
            first = k.created + (min(int(k.boost_offset), s0) if pending else
                                 (int(k.offsets[0]) if k.offsets else 0))
            shift = max(0, now - first)
        for j, (name, camo, regrow) in enumerate(k.sends):
            nb = k.created + int(k.offsets[j]) + shift if j < len(k.offsets) else now
            boosted_send = k.boost and not k.boosted and k.issued + j == int(k.boost_at)
            # the boost's own send goes with the boost (its lead may reach past the next decision)
            if nb > horizon and not (boosted_send and not batch):
                why = "not yet"
                break
            opt = menu.get(name)
            if opt is None or not opt.unlocked or name in locked:
                why = f"{name} cannot go out"
                break
            cost, c2, r2 = p._send_cost(opt, camo, regrow)
            if cost is None or cost > free + 1e-9:
                why = f"{name} unaffordable"
                break
            if len(batch) >= cap:
                why = "queue"
                break
            batch.append((max(now, nb), opt, c2, r2, float(cost)))
            free -= float(cost)
        # the boost goes just before batch[boost_j]; boost_j == the sends left: after the last send, its own step at
        # its own tick ([boost-exit]: a single MOAB send, then the boost when the blimp leaves his queue)
        boost_j = int(k.boost_at) - int(k.issued)
        target = k.created + int(k.boost_offset) + shift  # the plan's boost tick, moved with the burst
        late = ""
        due = False
        if pending and k.boost_spawn and target >= k.created + int(k.boost_spawn):
            # a burst started so late that the boost would land at or after the anchor's spawn: with the first send
            spawn = k.created + int(k.boost_spawn)
            target = k.created + (int(self.offsets[0]) if self.offsets else 0) + shift
            late = (f"t{now} r{obs.round} kill {k.label}: boost at t{k.created + int(k.boost_offset) + shift} would "
                    f"land at or after the anchor's spawn t{spawn} (burst {shift} ticks late); fired with the first "
                    f"send at t{target}")
            boost_j = 1 if k.issued == 0 else 0
            due = boost_j <= len(batch) and (boost_j > 0 or k.issued > 0)
        elif pending:
            due = 0 <= boost_j < len(batch) or 0 < boost_j == len(batch) == len(k.sends)
        fire_boost = False
        if due:
            name = k.power or p.cfg.power_names.bloon_boost
            pv = p._power_views(obs).get(name)
            if pv is None or pv.uses_left <= 0:
                k.boost = False
                p.orders.append(f"t{now} r{obs.round} kill {k.label}: boost {name} has no use left; sent unboosted")
            elif (pv.ready_in > 0 or p._pending_kind("power")
                  or (hasattr(p, "_power_lock_left") and p._power_lock_left(obs) > 0.0)):
                # the boosted send and the rest wait for the boost (a boost after the last send: that send waits)
                batch = batch[:boost_j - 1 if boost_j >= len(k.sends) else boost_j]
                why = f"boost {name} not ready"
            else:
                fire_boost = True
        k.waiting = why
        if not batch and not fire_boost:
            self._hold_rest(obs, act, menu)
            return []
        k.delay = shift
        prev = now

        def power(nxt: int | None) -> None:
            name = k.power or p.cfg.power_names.bloon_boost
            bt = max(prev, target if nxt is None else min(nxt, target))
            if late:
                p.orders.append(late)
            out.append(_Pending(ActivatePower(name), now, "power"))
            k.issued_at.append((bt, "power", name))
            k.boosted = True

        for j, (tick, opt, c2, r2, cost) in enumerate(batch):
            if fire_boost and j == boost_j:
                power(tick)  # before its send
            prev = max(prev, tick)
            p._issue_send(obs, opt, c2, r2, cost, out)
            budget.spend(cost)
            k.sends.pop(0)
            if k.offsets:
                k.offsets.pop(0)
            k.issued += 1
            k.issued_at.append((tick, "send", opt.bloonset + ("+c" if c2 else "") + ("+r" if r2 else "")))
        if fire_boost and boost_j >= len(batch):
            power(None)  # after the batch's last send, at its own tick
        sink = getattr(p, "burst_out", None)
        if isinstance(sink, list):
            sink.extend(x for x in k.issued_at[len(k.issued_at) - (len(batch) + int(fire_boost)):])
        self._hold_rest(obs, act, menu)
        return [q.action for q in out[n_out:]]

    def _hold_rest(self, obs: "Observation", act: Actuation, menu: dict) -> None:
        """The rest of the rush held from the later rungs (reason ``order``)."""
        p = act.player
        k = self.order
        rest = 0.0
        for name, camo, regrow in k.sends:
            opt = menu.get(name)
            if opt is not None:
                c, _, _ = p._send_cost(opt, camo, regrow)
                rest += c or 0.0
        if rest > 0.0:
            act.hold(HoldAction(amount=rest, until=k.expires, reason="order", source=self.label, gate=self.gate))

    @classmethod
    def of(cls, order: KillOrder) -> "SendPlanAction":
        """The frozen action over a kill order (built once per order)."""
        if order.action is None:
            order.action = cls(label=order.label, sends=tuple(order.sends), offsets=tuple(order.offsets),
                               boost=order.boost, boost_at=order.boost_at, sells=tuple(order.sells),
                               created=order.created, expires=order.expires, plan_cost=float(order.cost),
                               order=order, source=order.source, gate=order.gate)
        return order.action

    @classmethod
    def from_plan(cls, plan: Any, tick: int, order_ticks: int, *, gate: GateRef | None = None,
                  source: str = "kill", sells: Sequence[int] = (), burst: str = "",
                  power: str = "") -> "SendPlanAction":
        """The order for a kill finder plan applied at ``tick``: its sends in order, its spacing as not-before
        offsets (none for all-out plans: the queue and the cash pace them), its boost with the planned send; it
        expires ``order_ticks`` after its last scheduled send. ``burst`` / ``power`` [dec-powers]: the burst mode
        and our boost power's name (:class:`KillOrder`); the plan's schedule is kept as data either way."""
        offs = list(plan.offsets()) if plan.spacing != "allout" else []
        if offs and plan.purchase_ticks:  # a delayed start keeps its delay from the decision tick
            lead = max(0, plan.purchase_ticks[0] - plan.tick0)
            offs = [o + lead for o in offs]
        bi = plan.boost_index()
        span = offs[-1] if offs else (plan.purchase_ticks[-1] - plan.purchase_ticks[0] if plan.purchase_ticks else 0)
        sched: list[tuple[int, str, str]] = []
        burst_rows = plan.burst(power) if power and hasattr(plan, "burst") else (
            plan.burst() if hasattr(plan, "burst") else ())
        if burst_rows:
            e0 = min([plan.purchase_ticks[0]] + ([plan.boost_tick] if plan.boost_tick is not None else [])) - plan.tick0
            sched = [(int(tick) + int(e0) + int(off), kind, name) for off, kind, name in burst_rows]
        spawn = 0
        if plan.boost_tick is not None and getattr(plan, "boost", "") == "exit":
            from bloonsim.decision import burst as B

            bt = int(plan.boost_tick)
            # spawn - margin, or clamped to the anchor send + 1 (then the spawn is only known to be after the boost)
            clamped = any(bt == int(t) + 1 for t in plan.purchase_ticks)
            spawn = max(1, bt + (1 if clamped else int(B.boost_cfg()[1])) - int(plan.tick0))
        order = KillOrder(sends=[(s.bloonset, s.camo, s.regrow) for s in plan.sends], boost=bi is not None,
                          created=int(tick), expires=int(tick) + span + int(order_ticks), label=plan.key,
                          cost=float(plan.cost), offsets=offs, boost_at=bi or 0, sells=list(sells), gate=gate,
                          source=source, burst=str(burst), power=str(power),
                          boost_offset=max(0, int(plan.boost_tick) - int(plan.tick0))
                          if plan.boost_tick is not None else 0, boost_spawn=spawn, schedule=sched)
        return cls.of(order)


@_register
@dataclass(frozen=True, slots=True)
class LineStepAction(MacroAction):
    """The line's next build step (``lines.LineMixin._line_step``: the base strategy's build order or the planner's
    line, a prior). ``open``: its budget-free triggers allow it on this decision (``min_round``, ``timing``, no
    pending purchase of it); ``min_cash`` and the price are checked against the live budget at emission."""

    kind: ClassVar[str] = "line_step"
    index: int
    step_kind: str
    tower: str
    ref: str
    urgent: bool
    open: bool
    source: str = "line"
    gate: GateRef | None = GateRef("line", "", "prior")

    @property
    def key(self) -> str:
        what = self.tower or self.ref
        return f"line:{self.index}:{self.step_kind}" + (f":{what}" if what else "")

    def cost(self, obs: "Observation", knowledge: Any) -> float | None:
        if knowledge is None:
            return None
        if self.step_kind == "place":
            return knowledge.place_cost(self.tower)
        return None

    def initiation(self, obs: "Observation") -> bool:
        return self.open

    def terminated(self, obs: "Observation") -> bool:
        return True  # one purchase per decision; the line's step bookkeeping carries the progress

    def emit(self, obs: "Observation", act: Actuation) -> list["Action"]:
        out = act.out
        n = len(out)
        reserve0 = act.budget.reserve
        act.player._line_step(obs, act.budget, out)
        if act.budget.reserve > reserve0:  # an urgent step not affordable: its cost is kept from eco
            act.holds.append(HoldAction(amount=act.budget.reserve - reserve0, until=None, reason="step",
                                        source=self.key, gate=self.gate))
        return [q.action for q in out[n:]]


@_register
@dataclass(frozen=True, slots=True)
class EcoSendAction(MacroAction):
    """The eco sends of this decision under the line's eco window at this round (``lines.LineMixin._line_eco`` ->
    ``ScriptedPlayer._eco_sends``): ``bloonsets`` are the policy's ranked options (:func:`eco_options`; the first
    affordable one is sent, up to ``max_sends`` per decision, above ``reserve``). Emitted only when no hold
    applies."""

    kind: ClassVar[str] = "eco_send"
    bloonsets: tuple[str, ...]
    choice: str
    reserve: float
    max_sends: int
    open: bool
    source: str = "eco"
    gate: GateRef | None = GATE_ECO

    @property
    def key(self) -> str:
        return "eco:" + (self.bloonsets[0] if self.bloonsets else "-")

    def cost(self, obs: "Observation", knowledge: Any) -> float | None:
        if not self.bloonsets:
            return None
        menu = {o.bloonset: o for o in obs.send_menu}
        opt = menu.get(self.bloonsets[0])
        return float(opt.cost) if opt is not None else None

    def initiation(self, obs: "Observation") -> bool:
        return self.open and bool(self.bloonsets)

    def emit(self, obs: "Observation", act: Actuation) -> list["Action"]:
        out = act.out
        n = len(out)
        act.player._line_eco(obs, act.budget, out)
        return [q.action for q in out[n:]]


@_register
@dataclass(frozen=True, slots=True)
class HoldAction(MacroAction):
    """Cash kept from the later rungs (no match action): ``amount`` until ``until`` (None: this decision only) for
    ``reason`` (``fix``: the fix need before its due tick; ``kill``: save-for-kill; ``reserve``: R(t), the checkpoint
    reserve; ``pending``: a kill waiting for one payout; ``order``: the rest of a kill order; ``step``: an urgent line
    step not affordable; ``need``: a fix action not affordable). ``text``: the ``spend_trace`` description (the fix
    and save-for-kill holds, as before)."""

    kind: ClassVar[str] = "hold"
    amount: float
    until: int | None
    reason: str
    source: str
    gate: GateRef | None = None
    text: str = ""

    @property
    def key(self) -> str:
        return f"hold:{self.reason}:{self.source}"

    def cost(self, obs: "Observation", knowledge: Any) -> float | None:
        return float(self.amount)

    def initiation(self, obs: "Observation") -> bool:
        return True

    def terminated(self, obs: "Observation") -> bool:
        return self.until is not None and int(obs.tick) >= self.until

    def emit(self, obs: "Observation", act: Actuation) -> list["Action"]:
        act.hold(self)
        return []

    def as_dict(self, obs: "Observation | None" = None, knowledge: Any = None) -> dict[str, Any]:
        d = super().as_dict(obs, knowledge)
        d.update(amount=round(float(self.amount), 2), until=self.until, reason=self.reason)
        return d


@_register
@dataclass(frozen=True, slots=True)
class CollectAction(MacroAction):
    """Banana collection (``ScriptedPlayer._bananas``: a click once a collectable settled or near its expiry). Runs
    every decision (it tracks the collectables between decisions); ``n`` collectables are visible."""

    kind: ClassVar[str] = "collect"
    n: int
    source: str = "bananas"
    gate: GateRef | None = None

    @property
    def key(self) -> str:
        return "collect"

    def cost(self, obs: "Observation", knowledge: Any) -> float | None:
        return 0.0

    def initiation(self, obs: "Observation") -> bool:
        return True

    def emit(self, obs: "Observation", act: Actuation) -> list["Action"]:
        out = act.out
        n = len(out)
        act.player._bananas(obs, out)
        return [q.action for q in out[n:]]


# =====================================================================================================
# candidates and the arbiter
# =====================================================================================================

def eco_options(obs: "Observation", pol: Any, knowledge: Any, behaviour: Any = None) -> tuple[bool, tuple[str, ...]]:
    """The eco policy's ranked send options on this Observation, as ``ScriptedPlayer._eco_sends`` ranks them
    (``behaviour.rank_eco_options``, the ``eco_choice`` hook: ``income_change / cost >= min_eco_per_dollar``;
    ``list``: the ``prefer`` order; else throughput ``income_change / occupancy`` then menu position; a behaviour's
    ``eco_choice`` params / score function when given). ``(open, bloonsets)``: ``open`` is False when the policy
    does not run at this round / income (the queue capacity is a budget-time check, not part of the initiation
    set)."""
    from bloonsim.decision.behaviour import rank_eco_options

    if not pol.enabled or obs.round < pol.start_round:
        return False, ()
    if pol.stop_round is not None and obs.round >= pol.stop_round:
        return False, ()
    income = obs.me.income
    if pol.max_income is not None and income is not None and income >= pol.max_income:
        return False, ()
    options = rank_eco_options(obs, pol, knowledge, behaviour=behaviour)
    return True, tuple(o.bloonset for o in options)


@dataclass(slots=True)
class Candidates:
    """The macro actions a decision can choose from, by rung (None: nothing of that kind this decision). The
    save-for-kill hold and the eco reserves are listed with their amounts as of the candidate build; the arbiter
    applies them at their rung (the save-for-kill rung also drops / releases the hold: ``_save_for_kill``)."""

    reaction: ReactionAction | None = None
    fix: FixAction | None = None
    send: SendPlanAction | None = None
    kill_hold: HoldAction | None = None
    line: LineStepAction | None = None
    reserves: tuple[HoldAction, ...] = ()
    eco: EcoSendAction | None = None
    collect: CollectAction | None = None

    def all(self) -> list[MacroAction]:
        out: list[MacroAction] = []
        for a in (self.reaction, self.fix, self.send, self.kill_hold, self.line):
            if a is not None:
                out.append(a)
        out.extend(self.reserves)
        for a in (self.eco, self.collect):
            if a is not None:
                out.append(a)
        return out

    def rows(self, obs: "Observation", knowledge: Any) -> list[dict[str, Any]]:
        """``DecisionRecord.candidates`` rows (scoping §2.5): rung order = rank; ``score`` is the rung number
        (the priority arbiter has no other score)."""
        rows = []
        for rank, a in enumerate(self.all()):
            d = a.as_dict(obs, knowledge)
            d["rank"] = rank
            d["score"] = -float(RUNG_OF.get(a.kind, 7))
            d["open"] = bool(a.initiation(obs))
            rows.append(d)
        return rows


#: the rung each kind belongs to (the priority arbiter's order)
RUNG_OF: dict[str, int] = {"reaction": 1, "fix": 2, "send_plan": 3, "hold": 4, "line_step": 5, "eco_send": 6,
                           "collect": 7}


@dataclass(slots=True)
class Arbitration:
    """What a decision emitted: the choices in order, the holds, and why eco was held ("" = it was not)."""

    choices: list[Choice]
    holds: list[HoldAction]
    eco_held: str
    fix: str = ""  # "" | "hold" | "buy"
    holding: bool = False  # a kill order is out
    responding: bool = False  # the reaction policy responds to a rush
    #: [train-macro] the ``DecisionRecord.margin`` group of a boundary decision (G4 plan §4.4; None otherwise)
    margin: dict[str, Any] | None = None

    @property
    def held_text(self) -> list[str]:
        """The ``spend_trace`` ``held`` entries (the fix and save-for-kill holds' descriptions)."""
        return [h.text for h in self.holds if h.text]

    def rows(self) -> dict[str, Any]:
        """``DecisionRecord.choices`` (emitted actions) and ``holds`` rows (scoping §2.5); ``margin`` only on a
        boundary decision of the margin arbiter."""
        d = {"choices": [c.as_dict() for c in self.choices],
             "holds": [{"amount": round(float(h.amount), 2), "until": h.until, "reason": h.reason,
                        "source": h.source, "gate": h.gate.as_dict() if h.gate is not None else None}
                       for h in self.holds],
             "eco_held": self.eco_held}
        if self.margin is not None:
            d["margin"] = self.margin
        return d


@dataclass(frozen=True, slots=True)
class Exact:
    """What the exact rungs of a decision did (:meth:`PriorityArbiter._exact`): the rush response, the fix rung's
    outcome ("" | "hold" | "buy"), a kill order out, the offered save-for-kill hold (checked, not applied), the
    no-fix danger pause; ``floor``: the eco floor's sends this decision (behaviour key ``eco.floor``,
    :meth:`PriorityArbiter._eco_floor`; 0 when off)."""

    responding: bool
    fix: str
    holding: bool
    save: HoldAction | None
    danger: bool
    floor: int = 0
    #: [E10 match 16] the scan's latest forecast holds (:func:`scan_holds_field`): ``responding`` is already "the
    #: policy responds AND the scan does not hold"; :meth:`PriorityArbiter._margin` lifts the danger pause's eco hold
    scan_holds: bool = False

    @property
    def at_margin(self) -> bool:
        """No exact rung holds or spends this decision's free cash (the ``why == ""`` path, or a save offered)."""
        return not self.holding and not self.responding and not self.fix and not (self.danger and not self.scan_holds)


@dataclass(frozen=True, slots=True)
class BuildAction(MacroAction):
    """[train-macro] A margin ``build:<label>`` option's internal policy: its ``actions`` one per decision (each
    after the previous purchase's result, as :class:`FixAction`'s ``extra`` path), the cost left held until bought.
    ``progress``: the option's mutable ``{"done": n, "spent": $}`` (the running option's record). Not in
    :data:`ACTIONS` (the registry of the priority arbiter's candidate kinds; the build option exists only at the
    margin). Gate: the ``GATE`` query's verdict."""

    kind: ClassVar[str] = "build"
    label: str
    actions: tuple[Any, ...]
    total: float
    progress: dict[str, Any] = field(compare=False)
    source: str = "margin"
    gate: GateRef | None = None

    @property
    def key(self) -> str:
        return f"build:{self.label}"

    def cost(self, obs: "Observation", knowledge: Any) -> float | None:
        return max(0.0, float(self.total) - float(self.progress.get("spent", 0.0)))

    def terminated(self, obs: "Observation") -> bool:
        return int(self.progress.get("done", 0)) >= len(self.actions)

    def emit(self, obs: "Observation", act: Actuation) -> list["Action"]:
        p = act.player
        out = act.out
        budget = act.budget
        n_out = len(out)
        prog = self.progress
        if any(q.kind in ("place", "upgrade") for q in p._pending):
            left = self.cost(obs, None) or 0.0
            if left > 0:
                act.hold(HoldAction(amount=left, until=None, reason="margin", source=self.key, gate=self.gate))
            return []
        towers = {t.id: t for t in p._my_towers(obs)}
        while int(prog.get("done", 0)) < len(self.actions):
            a = self.actions[int(prog.get("done", 0))]
            cost = p._action_cost(obs, a, towers)
            if cost is None:
                prog["done"] = int(prog.get("done", 0)) + 1
                continue
            if cost > budget.free:
                act.hold(HoldAction(amount=float(cost), until=None, reason="margin", source=self.key, gate=self.gate))
                break
            kind = "place" if isinstance(a, PlaceTower) else "upgrade"
            out.append(_Pending(a, int(obs.tick), kind, cost=cost))
            budget.spend(cost)
            prog["done"] = int(prog.get("done", 0)) + 1
            break
        prog["spent"] = float(prog.get("spent", 0.0)) + sum(q.cost for q in out[n_out:])
        return [q.action for q in out[n_out:]]


@dataclass(frozen=True, slots=True)
class EcoOneAction(EcoSendAction):
    """[train-macro] A margin ``eco:<bloonset>`` option's internal policy: the eco window's sends of that one
    bloonset (``bloonsets[0]``), up to the window's per-decision limit and its eco quota (``EcoPolicy.
    sends_per_round``, ``ScriptedPlayer._eco_quota_left``), above the eco reserve. Not in :data:`ACTIONS` (its kind
    is ``eco_send``).

    ``licence`` (dec-eco-target: the eco floor's income-target sends, :meth:`PriorityArbiter._eco_floor`): when set,
    the sends this action may make in place of the quota (still capped by the per-decision limit); the sends count
    in the quota's send count all the same."""

    licence: int | None = None

    def emit(self, obs: "Observation", act: Actuation) -> list["Action"]:
        from bloonsim.decision.behaviour import eco_sends_limit

        p = act.player
        out = act.out
        n = len(out)
        p._apply_window(obs)
        pol = p.cfg.eco
        opt = next((o for o in obs.send_menu if o.bloonset == self.bloonsets[0]), None)
        if opt is None or not opt.unlocked:
            return []
        cap = p._queue_capacity(obs)
        limit = eco_sends_limit(pol, getattr(p, "behaviour", None))
        left = p._eco_quota_left(obs) if self.licence is None else int(self.licence)  # [pro-eco-rate] the quota
        if left is not None:
            limit = min(limit, left)
        sent = 0
        while cap > 0 and sent < limit and opt.cost <= act.budget.free - p.cfg.eco_reserve:
            p._issue_send(obs, opt, False, False, opt.cost, out)
            act.budget.spend(opt.cost)
            cap -= 1
            sent += 1
            p._eco_quota_sent += 1
        return [q.action for q in out[n:]]


def rule_note(p: Any, obs: Any, knob: str, what: str, per_round: bool = False) -> None:
    """[rule logging] A behaviour rule that ACTED: ``spend_stats[knob] += 1`` and one ``orders`` line
    ``t<tick> r<round> <knob>: <what>`` (``per_round``: at most one line per round for the quiet per-decision rules;
    the counter counts every act). Logging only: a stub player without ``orders`` / ``spend_stats`` is skipped."""
    try:
        st = getattr(p, "spend_stats", None)
        if isinstance(st, dict):
            st[knob] = st.get(knob, 0) + 1
        orders = getattr(p, "orders", None)
        if not isinstance(orders, list):
            return
        rnd = int(getattr(obs, "round", 0) or 0)
        if per_round:
            seen = getattr(p, "_rule_note_round", None)
            if not isinstance(seen, dict):
                seen = {}
                p._rule_note_round = seen
            if seen.get(knob) == rnd:
                return
            seen[knob] = rnd
        orders.append(f"t{int(getattr(obs, 'tick', 0) or 0)} r{rnd} {knob}: {what}")
    except Exception:  # noqa: BLE001 - logging never changes a decision
        return


def farm_step_waits(p: Any, obs: "Observation", c: "Candidates") -> bool:
    """[E10 match 7] The line's next step is an eco tower placement (the pro openings put the farm first) that may go
    down (``_farm_defended``: a defence stands, the scan holds) but the cash is short of its price: the eco floor
    stands down so the cash reaches it (match 7: the eco quota spent every round's cash from round 2 and the farm came
    at round 11; the pros' farm #1 is round 1-2). Off without the knob ``farm.before_eco`` (pro.json: on)."""
    line = getattr(c, "line", None)
    b = getattr(p, "behaviour", None)
    if b is None or not bool(b.get("farm.before_eco", False)):
        return False
    if getattr(p, "_econ", None) is not None and econ_live(p, obs):
        return False  # [econ] the planner's reserve stands in eco_spend_held instead
    held = farm1_hold(p, obs)
    if held is not None:  # [E10 match 13] farm #1 outside the line waited for: the floor stands down as well
        return True
    if line is None or not getattr(line, "open", False) or getattr(line, "step_kind", "") != "place":
        return False
    try:
        from bloonsim.decision.reactions import ECO_TOWERS

        eco = tuple(ECO_TOWERS)
        if line.tower not in eco or not p._farm_defended(obs, eco):
            return False
        k = getattr(p, "knowledge", None)
        cost = k.place_cost(line.tower) if k is not None else None
        waits = cost is not None and float(obs.me.cash) < float(cost)
    except Exception:  # noqa: BLE001 - a stub player without the farm rules
        return False
    if waits:
        rule_note(p, obs, "farm.before_eco", f"eco floor held for {line.tower} ${float(cost):.0f} "
                                             f"(cash {float(obs.me.cash):.0f})", per_round=True)
    return waits


def scan_freezes_eco(p: Any) -> bool:
    """[T5] The eco freeze (decision overhaul T5): the field survival scan is on (``scan.on``) and its latest forecast
    loses more than ``scan.max_loss`` lives or dies (``FieldScan.failing``): no eco send of any rung (the floor, the
    income target, rung 6), whatever ``eco.in_danger`` / ``eco.above_fix_hold`` / ``eco.floor`` say (E10 match 6:
    $1,440 of PinkGroup1 went out from t19209 under a forecast of death at t20555). Off with the scan off (champion
    0 unchanged)."""
    on = getattr(p, "_scan_on", None)
    cur = getattr(p, "_scan", None)
    if cur is None or on is None:
        return False
    try:
        if not (bool(on()) and bool(cur.failing)):
            return False
        # [scan.distrust_dead] e10_match15_ceramic r26-r29: a dead forecast reality contradicts freezes nothing
        dist = getattr(p, "_scan_distrusted", None)
        return not (callable(dist) and bool(dist()))
    except Exception:  # noqa: BLE001 - a stub player without the scan
        return False


def scan_holds_field(p: Any, obs: "Observation") -> tuple[int, int] | None:
    """[E10 match 16] The field survival scan's latest forecast HOLDS within the round's tolerance: the scan is on,
    the forecast has no error, is not older than ``scan.refresh_ticks`` x 2, does not die and loses at most
    ``max_loss`` lives (``FieldScan.failing`` False), and no life was lost since it (our lives not below the
    forecast's start). Returns ``(lost, max_loss)``, else None (no scan, stale, failing, unknown: the reaction window
    / danger pause freeze as before). e10_match16_ceramic: r2 / r4 / r6 eco held 'response' at 8-9 decisions a round
    and r14-r19 'danger' while the scan said 'loses 1..11 -> holds' (tolerance 12); his income ran 250 -> 1,240 by r20
    on three 2-4 Banks while ours went 250 -> 430."""
    on = getattr(p, "_scan_on", None)
    cur = getattr(p, "_scan", None)
    if cur is None or not callable(on):
        return None
    try:
        if not bool(on()) or getattr(cur, "error", "") or bool(cur.failing):
            return None
        par = getattr(p, "_scan_param", None)
        stale = 2 * int(par("refresh_ticks", 300)) if callable(par) else 600
        if int(obs.tick) - int(cur.tick) > stale:
            return None
        lives = getattr(getattr(obs, "me", None), "lives", None)
        if lives is not None and int(lives) < int(cur.lives):
            return None
        return int(cur.lost), int(cur.max_loss)
    except Exception:  # noqa: BLE001 - a stub player without the scan
        return None


@contextmanager
def threat_reserve_held(obs: "Observation", act: Actuation) -> Iterator[float]:
    """[T6] The reserve rung (OVERHAUL_PLAN_2026-11-05 §3 "Cash rungs": defence need > reserve for the profile's p50
    threat > kill > farm > eco): while the player holds a ``threat_reserve`` (``threats.ThreatReserve``: the cheapest
    holding defence against the pro profile's p50 plan of the coming round, still before its ``until``), every eco
    emission inside this block spends only the cash above it (E10 match 6 r17: $4,500 of PinkGroup1 eco took the
    cash from $3,803 to $143 with his round-18 MOAB affordable). The amount is held from the budget for the block
    only (the fix, the line and the kill rungs keep the cash: the reserve is what eco may not take) and recorded as a
    ``HoldAction(reason="threat")`` the first time per decision. Yields the amount held (0: none)."""
    p = act.player
    tr = getattr(p, "threat_reserve", None)
    amt = float(getattr(tr, "amount", 0.0) or 0.0) if tr is not None else 0.0
    until = getattr(tr, "until", None) if tr is not None else None
    rnd, r_res = getattr(obs, "round", None), getattr(tr, "round_", None) if tr is not None else None
    if rnd is not None and r_res is not None and int(rnd) > int(r_res):  # the reserve's round has passed
        p.threat_reserve = None
        amt = 0.0
    if amt <= 0 or (until is not None and int(obs.tick) >= int(until)):
        yield 0.0
        return
    act.budget.reserve += amt
    if not any(h.reason == "threat" for h in act.holds):
        act.holds.append(HoldAction(amount=amt, until=until, reason="threat", source=str(getattr(tr, "plan", "")),
                                    text=f"threat reserve ${amt:.0f} ({getattr(tr, 'defence', '')})"))
        st = getattr(p, "spend_stats", None)
        if isinstance(st, dict):
            st["eco_threat_reserve"] = st.get("eco_threat_reserve", 0) + 1
    try:
        yield amt
    finally:
        act.budget.reserve -= amt


def farm_step_reserve(p: Any, obs: "Observation", c: "Candidates") -> float:
    """[E10 match 9b fix 1] behaviour key ``farm.reserve_eco``: the line's open eco-tower place step that may go down
    (``_farm_defended``) keeps its price from every eco rung (the floor, rung 6, the margin arbiter's eco / build
    paths), not only the floor (``farm_step_waits``). Match 9b: line step 0 (farm $1,100) open from t780 (r1) while
    rung 6 sent Red x9 / x16, Blue x19 x2, Green x25, Yellow x13 / x16: the farm came at r11 (t11821), pros r1.

    [E10 match 11 fix 1] With ``farm.first`` on, the next tier of a farm below ``farm.first_tier``
    (:func:`farm_tier_step`, the tier :func:`farm_first` buys) is reserved the same way when the line has no open
    eco-tower place step (match 11: farm #1's 2-0 $1,500 open t3487 (r3) to t10450 (r8) while eco spent $7,500 in
    r3-r7 above the $600-$850 threat reserve; max cash r4-r7 $990 / $1,145 / $1,172 / $1,106; pros 2-0 by r5).
    The reserves add up in :func:`eco_spend_held` (farm + kill due + threat): eco gets what is left."""
    b = getattr(p, "behaviour", None)
    if b is None or not bool(b.get("farm.reserve_eco", False)):
        return 0.0
    if getattr(p, "_econ", None) is not None and econ_live(p, obs):
        return 0.0  # [econ] the planner's reserve replaces the rule's guess (econ_reserve)
    line = getattr(c, "line", None)
    try:
        from bloonsim.decision.reactions import ECO_TOWERS

        eco = tuple(ECO_TOWERS)
        if (line is not None and getattr(line, "open", False) and getattr(line, "step_kind", "") == "place"
                and line.tower in eco):
            if not p._farm_defended(obs, eco):
                return 0.0
            k = getattr(p, "knowledge", None)
            cost = k.place_cost(line.tower) if k is not None else None
            return float(cost) if cost is not None else 0.0
    except Exception:  # noqa: BLE001 - a stub player without the farm rules
        return 0.0
    held = farm1_hold(p, obs)
    if held is not None:  # [E10 match 13] farm #1 outside the line, the line waiting for it
        return float(held[1])
    if not bool(b.get("farm.first", False)):
        return 0.0
    step = farm_tier_step(p, obs)
    if step is None or step[2] is None:
        return 0.0
    try:
        if not p._farm_defended(obs, _eco_names(p)):
            return 0.0
    except Exception:  # noqa: BLE001 - a stub player without the farm rules
        return 0.0
    t = step[0]
    if any(getattr(q, "kind", "") == "upgrade" and getattr(getattr(q, "action", None), "tower_id", None) == t.id
           for q in getattr(p, "_pending", ()) or ()):
        return 0.0  # the tier is already bought (in flight)
    return float(step[2])


def farm1_hold(p: Any, obs: "Observation") -> "tuple[str, float] | None":
    """[E10 match 13] ``(tower, price)`` of farm #1 outside the line that the line waits for on this decision
    (``SearchPlayer._farm1_wait`` sets ``_farm1_hold`` = ``(tick, tower, price)``), else None."""
    h = getattr(p, "_farm1_hold", None)
    if not isinstance(h, tuple) or len(h) != 3 or int(h[0]) != int(getattr(obs, "tick", -1)):
        return None
    if getattr(p, "_farm1_bought", None) == int(h[0]):
        return None  # bought on this decision (farm_rung): nothing left to hold
    return str(h[1]), float(h[2])


def farm1_wanted(p: Any, obs: "Observation") -> "tuple[str, float] | None":
    """[E10 match 16] ``SearchPlayer._farm1_wanted`` (farm #1 still goes first, ``(tower, price)``) unless farm #1
    was bought on this decision (``_farm1_bought``); None for a stub player without it or on an error."""
    f = getattr(p, "_farm1_wanted", None)
    if not callable(f) or getattr(p, "_farm1_bought", None) == int(getattr(obs, "tick", -1)):
        return None
    try:
        got = f(obs)
    except Exception:  # noqa: BLE001 - the predicate never stops a decision
        return None
    return got if isinstance(got, tuple) else None


def _farm1_placed(p: Any, act: Actuation, n: int) -> bool:
    """An eco tower placement among ``act.out[n:]``."""
    eco = set(_eco_names(p)) | {"MonkeyBank"}
    return any(isinstance(getattr(q, "action", None), PlaceTower) and q.action.tower in eco for q in act.out[n:])


def farm_tier_step(p: Any, obs: "Observation") -> "tuple[Any, int, float | None] | None":
    """[E10 match 11 fix 1] The farm tier :func:`farm_first` buys next: the farm with the fewest tiers below
    ``farm.first_tier`` (2) on its main path, as ``(tower, path, cost)`` (cost None: not priced), else None."""
    b = getattr(p, "behaviour", None)
    if b is None:
        return None
    top = int(b.get("farm.first_tier", 2) or 0)
    try:
        eco = _eco_names(p)
        mine = list(p._my_towers(obs))
    except Exception:  # noqa: BLE001 - a stub player without towers
        return None
    towers = {t.id: t for t in mine}
    for t in sorted((t for t in mine if t.type_name in eco), key=lambda t: (max(t.p1, t.p2), t.id)):
        if max(t.p1, t.p2) >= top:
            continue
        path = 0 if t.p1 >= t.p2 else 1
        try:
            cost = p._action_cost(obs, UpgradeTower(int(t.id), path), towers)
        except Exception:  # noqa: BLE001 - a stub player without prices
            cost = None
        return t, path, (float(cost) if cost is not None else None)
    return None


def _farm_tier_what(p: Any, obs: "Observation", c: "Candidates", amt: float) -> str:
    """The ``farm.reserve_eco`` line's detail when the farm reserve is a tier (:func:`farm_tier_step`), else ""."""
    line = getattr(c, "line", None)
    if line is not None and getattr(line, "open", False) and getattr(line, "step_kind", "") == "place":
        if getattr(line, "tower", None) in _eco_names(p):
            return ""
    step = farm_tier_step(p, obs)
    if step is None or step[2] is None or abs(float(step[2]) - float(amt)) > 1e-6:
        return ""
    t, path = step[0], step[1]
    tier = (t.p1 if path == 0 else t.p2) + 1
    return f": {t.type_name}#{t.id} path {path} tier {tier}, cash {float(obs.me.cash):.0f}" \
        if getattr(getattr(obs, "me", None), "cash", None) is not None else f": {t.type_name}#{t.id} path {path} tier {tier}"


def kill_due_reserve(p: Any) -> float:
    """[E10 match 9b fix 5] behaviour key ``eco.kill_due_reserve``: a kill think's robust kill waiting in its latency
    (``_due`` kind ``kill`` / ``counter``) keeps its cost from every eco rung from the think on, so the order is not
    dropped as "spent since the think" (r21: 1xMOABGroup1+3xZebra+r dropped "$1,350 spent since the think", +1xZebra
    "$810", at his 78 lives after our Pink x64 took 72)."""
    b = getattr(p, "behaviour", None)
    if b is None or not bool(b.get("eco.kill_due_reserve", False)):
        return 0.0
    amt = 0.0
    for d in getattr(p, "_due", None) or ():
        if getattr(d, "kind", "") not in ("kill", "counter"):
            continue
        res = d.payload[0] if isinstance(d.payload, tuple) else d.payload
        best = getattr(res, "best", None)
        if getattr(res, "kill", False) and best is not None:
            amt = max(amt, float(best.cost))
    return max(amt, kill_think_hold(p)[0])


def kill_think_hold(p: Any) -> tuple[float, str]:
    """[E10 match 11] the running kill think's launch hold (behaviour key ``eco.kill_due_reserve``): from the launch
    of a kill / counter think until its finish / stop / cancel, the hold its prep put in ``inp.fin["hold"]`` (the
    previous kill / fragile verdict's plan when still in the launched table and affordable now, else the table's
    cheapest plan our cash affords, only with a kill in sight; never the whole cash:
    ``SearchPlayer._kill_launch_hold``) is kept from every eco rung and from ``eco.idle_cash`` (t16140 12xZebraGroup1+r $4,752 dropped "$360 spent since
    the think" by Pink sends issued during the think; t17020 / t17129 "$1,120" / "$4,540" by idle_cash Chipper 2-0 /
    3-0). Returns (amount, the think's query id); (0, "") when no kill think is in flight."""
    b = getattr(p, "behaviour", None)
    if b is None or not bool(b.get("eco.kill_due_reserve", False)):
        return 0.0, ""
    amt, qid = 0.0, ""
    for tk, inp, _f in (getattr(p, "_think_pending", None) or {}).values():
        if getattr(tk, "kind", "") not in ("kill", "counter"):
            continue
        h = (getattr(inp, "fin", None) or {}).get("hold")
        if h is not None and float(h) > amt:
            amt, qid = float(h), str(getattr(tk, "query_id", ""))
    return amt, qid


def _kill_order_cost(p: Any) -> float:
    """[E10 match 13] The cost a pending kill (``_kill_pending["cost"]``) or a kill order out (``_kill.cost``) keeps
    from idle cash: a reserve of its own cost, nothing beyond it."""
    amt = 0.0
    kp = getattr(p, "_kill_pending", None)
    if isinstance(kp, dict):
        amt = max(amt, float(kp.get("cost") or 0.0))
    ko = getattr(p, "_kill", None)
    if ko is not None:
        amt = max(amt, float(getattr(ko, "cost", 0.0) or 0.0))
    return amt


def note_kill_think_hold(p: Any, obs: Any, what: str, free: float | None = None) -> bool:
    """One ``eco.kill_due_reserve`` rule line per running kill think that reserves cash from an eco send or an idle
    purchase: ``<what>: kill reserve $N (think running): $M free``. False when no kill think with a launch hold is in
    flight."""
    amt, qid = kill_think_hold(p)
    if amt <= 0:
        return False
    seen = getattr(p, "_kill_hold_noted", None)
    if not isinstance(seen, set):
        seen = set()
        try:
            p._kill_hold_noted = seen
        except Exception:  # noqa: BLE001 - a slotted stub
            return True
    if (qid, what) not in seen:
        if len(seen) > 256:
            seen.clear()
        seen.add((qid, what))
        tail = f": ${free:.0f} free" if free is not None else ""
        rule_note(p, obs, "eco.kill_due_reserve", f"{what}: kill reserve ${amt:.0f} (think running){tail} ({qid})")
    return True


@contextmanager
def eco_spend_held(obs: "Observation", act: Actuation, c: "Candidates") -> Iterator[float]:
    """Every eco emission's reserves: the farm step's price (:func:`farm_step_reserve`), a due kill's cost
    (:func:`kill_due_reserve`) and the threat reserve (:func:`threat_reserve_held`); recorded as holds ``farm`` /
    ``kill_due`` the first time per decision. Yields the total held."""
    p = act.player
    extra = []
    pairs = [("farm", farm_step_reserve(p, obs, c)), ("kill_due", kill_due_reserve(p))]
    if getattr(p, "_econ", None) is not None:  # [econ] the planner's verdict: its move's price (or the free cash)
        pairs.append(("econ", econ_reserve(p, obs, float(act.budget.free) - sum(a for _, a in pairs))))
    for reason, amt in pairs:
        if reason == "econ":
            if amt > 0:
                extra.append(amt)
                if not any(h.reason == "econ" for h in act.holds):
                    act.holds.append(HoldAction(amount=amt, until=None, reason="econ", source="eco",
                                                text=f"econ reserve ${amt:.0f}"))
                st = getattr(p, "spend_stats", None)
                if isinstance(st, dict):
                    st["eco_econ_reserve"] = st.get("eco_econ_reserve", 0) + 1
            continue
        if amt > 0:
            extra.append(amt)
            running = reason == "kill_due" and kill_think_hold(p)[0] >= amt  # the running kill think's launch hold
            if running:
                note_kill_think_hold(p, obs, "eco send", free=float(act.budget.free) - sum(extra))
            else:
                rule_note(p, obs, "farm.reserve_eco" if reason == "farm" else "eco.kill_due_reserve",
                          f"eco held ${amt:.0f} ({reason} reserve{_farm_tier_what(p, obs, c, amt) if reason == 'farm' else ''})",
                          per_round=True)
            if not any(h.reason == reason for h in act.holds):
                act.holds.append(HoldAction(amount=amt, until=None, reason=reason, source=reason,
                                            text=f"kill reserve ${amt:.0f} (think running)" if running
                                            else f"{reason} reserve ${amt:.0f}"))
                st = getattr(p, "spend_stats", None)
                if isinstance(st, dict):
                    st[f"eco_{reason}_reserve"] = st.get(f"eco_{reason}_reserve", 0) + 1
    add = sum(extra)
    act.budget.reserve += add
    try:
        with threat_reserve_held(obs, act) as t:
            yield add + t
    finally:
        act.budget.reserve -= add


def _eco_names(p: Any) -> tuple[str, ...]:
    try:
        return tuple(p.cfg.defence.economy_towers)
    except Exception:  # noqa: BLE001 - a stub player
        from bloonsim.decision.reactions import ECO_TOWERS

        return tuple(ECO_TOWERS)


# ------------------------------------------------------------------ the economy planner's rung (decision/econ.py)

def _econ_knob(p: Any, name: str) -> Any:
    from bloonsim.decision.econ import knob

    return knob(getattr(p, "behaviour", None), name)


def _econ_board(p: Any, obs: "Observation") -> tuple:
    try:
        return tuple(sorted((int(t.id), str(t.type_name), int(t.p1), int(t.p2)) for t in p._my_towers(obs)))
    except Exception:  # noqa: BLE001 - a stub player without towers
        return ()


def _econ_error(p: Any, obs: "Observation", where: str, e: Exception) -> None:
    """An error in the planner's rung: one line, the farm rules for this decision (never a lost act)."""
    rule_note(p, obs, "econ_error", f"econ: {where} failed: {type(e).__name__}: {e}: farm rules", per_round=True)


def econ_fresh_tick(v: Any) -> int:
    """[e10_match15 t41055] The tick a verdict's age counts from: ``fresh_tick`` (its finish tick on an unchanged
    position: player._finish_econ) else its position tick."""
    f = getattr(v, "fresh_tick", None)
    return int(f) if f is not None else int(v.tick)


def econ_yield_reason(p: Any, cur: Any) -> str:
    """[e10_match15 fix 7] Why the planner yields to a failing scan, "" = it does not: the fix rung has a purchase
    (the scan's choice holds within ``max_loss``, or a pending fix step), or the forecast is a trusted lethal one
    (dead, not marked distrusted by ``scan.distrust_dead``, and one of our bloons leaks within
    ``econ.yield_leak_ticks`` 600 of the forecast: analysis fix 1 (b)) and the fix search has not finished yet. A dead
    forecast whose search found nothing holding never holds the farm cash (match 15: 304 of 380 decisions 'dead' in
    r26-r30 with 0 lives lost; farm:up 4-0 #1022 best 'now' at t41055 never bought)."""
    if cur is None:
        return ""
    ch = getattr(cur, "choice", None)
    lost = getattr(cur, "choice_lost", None)
    if ch is not None and not getattr(cur, "choice_dead", False) and lost is not None \
            and int(lost) <= int(getattr(cur, "max_loss", 0) or 0):
        return f"fix {getattr(ch, 'label', ch)} holds"
    if any(str(getattr(q, "ref", "") or "").startswith("fix") for q in getattr(p, "_pending", ()) or ()):
        return "fix purchase in flight"
    if not getattr(cur, "dead", False) or getattr(cur, "distrusted", False):
        return ""
    leak, t0 = getattr(cur, "leak_tick", None), getattr(cur, "tick", None)
    if leak is None or t0 is None or int(leak) - int(t0) > int(_econ_knob(p, "yield_leak_ticks")):
        return ""
    return f"lethal, leak t{int(leak)}"


def econ_live(p: Any, obs: "Observation", ex: Any = None) -> bool:
    try:
        return _econ_live(p, obs, ex)
    except Exception as e:  # noqa: BLE001 - the planner never stops a decision
        _econ_error(p, obs, "econ_live", e)
        return False


def _econ_live(p: Any, obs: "Observation", ex: Any = None) -> bool:
    """[econ] The economy planner's verdict governs the farm rung (docs/decision/ECONOMY_PLANNER_2026-11-05.md §2):
    ``econ.on``, a verdict (``p._econ``) not older than ``econ.max_age_ticks``, our board as the verdict saw it (a
    purchase since: a new think), the field survival scan not failing (the fix rung owns the cash: one line
    "econ: yields to the fix"), no kill order out, and with the arbiter's ``ex`` no rush response, no fix being
    bought, no kill order in progress. Off / no verdict / stale: today's farm rules, unchanged. [E10 match 16] A
    reaction window or a danger pause while the scan holds (``Exact.responding`` is False then,
    :func:`scan_holds_field`; the danger pause never gated the planner) keeps it live: only a fix being bought and
    our own kill order gate."""
    b = getattr(p, "behaviour", None)
    if b is None or not bool(b.get("econ.on", False)):
        return False
    v = getattr(p, "_econ", None)
    if v is None:
        return False
    now = int(getattr(obs, "tick", 0) or 0)
    if scan_freezes_eco(p):
        cur = getattr(p, "_scan", None)
        why = econ_yield_reason(p, cur)
        if why:
            rule_note(p, obs, "econ_yield_fix", f"econ: yields to the fix (scan loses {getattr(cur, 'lost', '?')} of "
                                                f"{getattr(cur, 'lives', '?')}: {why})", per_round=True)
            return False
        rule_note(p, obs, "econ_no_yield", f"econ: the scan fails (loses {getattr(cur, 'lost', '?')}) with no fix "
                                           f"purchase and no trusted lethal leak: the planner keeps the cash",
                  per_round=True)
    fresh = econ_fresh_tick(v)
    if now - fresh > int(_econ_knob(p, "max_age_ticks")):
        rule_note(p, obs, "econ_stale", f"econ: stale verdict t{int(v.tick)} (age {now - fresh:,}): farm rules",
                  per_round=True)
        return False
    sig = getattr(v, "sig", None)
    if isinstance(sig, tuple) and len(sig) >= 2 and sig[1] != _econ_board(p, obs):
        return False  # our board changed since the think (its own purchase included): the next think decides
    if getattr(p, "_kill", None) is not None:
        return False
    if ex is not None and (ex.responding or ex.fix == "buy" or ex.holding):
        return False
    return True


def econ_reserve(p: Any, obs: "Observation", free: float) -> float:
    """What the live verdict keeps from every eco rung (§2): a farm move not bought yet or a ``wait`` keeps its
    price, ``hold`` keeps the free cash, ``eco`` nothing (the eco rungs spend as today). 0 when not live."""
    if not econ_live(p, obs):
        return 0.0
    try:
        m = p._econ.best
    except Exception as e:  # noqa: BLE001
        _econ_error(p, obs, "econ_reserve", e)
        return 0.0
    if m.kind == "farm":
        return 0.0 if getattr(p, "_econ_bought", None) == int(obs.tick) else float(m.cost)
    if m.kind == "wait":
        return float(m.cost)
    if m.kind == "hold":
        return max(0.0, float(free))
    return 0.0


def _econ_reserves_now(p: Any, obs: "Observation") -> float:
    """The planner's survival reserves now: the threat reserve (its round not passed) + a due / pending kill."""
    tr = getattr(p, "threat_reserve", None)
    thr = float(getattr(tr, "amount", 0.0) or 0.0) if tr is not None else 0.0
    r_res = getattr(tr, "round_", None) if tr is not None else None
    if r_res is not None and int(obs.round) > int(r_res):
        thr = 0.0
    return thr + max(kill_due_reserve(p), _kill_order_cost(p))


def econ_rung(p: Any, obs: "Observation", c: "Candidates", act: Actuation) -> str:
    """[econ] The farm rung under the planner's verdict (§2): ``farm:*`` buys when the free cash covers its price
    above the reserves (the line's own open eco-tower place step emitted for a placement: "line"), else holds the
    price (``HoldAction(reason="econ")``; the eco rungs keep it through :func:`eco_spend_held`); ``wait:*`` holds;
    ``hold`` holds the free cash from eco; ``eco`` emits nothing. Returns "line" / "place" / "upgrade" / ""."""
    v = p._econ
    m = v.best
    st = getattr(p, "spend_stats", None)

    def count(k: str) -> None:
        if isinstance(st, dict):
            st[k] = st.get(k, 0) + 1

    until = econ_fresh_tick(v) + int(_econ_knob(p, "max_age_ticks"))
    eco_v = v.value_of("eco")
    best_v = v.value_of(m.key)
    vs = f"{best_v:+,.0f}" if best_v is not None else "?"
    tail = (f" vs eco {v.eco_send} x{v.eco_quota} {eco_v:,.0f}" if eco_v is not None else "") + \
        (f"; ours {v.rate_ours:,.0f}/round vs his {v.rate_his:,.0f}/round"
         if v.rate_ours is not None and v.rate_his is not None else "")
    if m.kind == "eco":
        return ""
    if m.kind == "hold":
        amt = max(0.0, float(act.budget.free))
        if amt > 0 and not any(h.reason == "econ" for h in act.holds):
            act.holds.append(HoldAction(amount=amt, until=until, reason="econ", source="hold",
                                        text=f"econ hold ${amt:.0f}"))
            count("econ_holds")
            rule_note(p, obs, "econ", f"hold ${amt:,.0f}: V {vs}{tail}", per_round=True)
        return ""
    if getattr(p, "_econ_bought", None) == int(obs.tick):
        return ""
    if any(getattr(q, "kind", "") in ("place", "upgrade") for q in getattr(p, "_pending", ()) or ()):
        return ""
    cost = float(m.cost)
    reserves = _econ_reserves_now(p, obs)
    free = float(act.budget.free)
    # [e10_match14 t762] a ``wait`` move whose afford tick has come IS the decision to buy: the verdict (refreshed
    # every ``cadence_ticks``) said "wait for the cash"; with the cash there now the farm goes, not another hold (the
    # line's Ace took the $1,150 at t762 while the stale "wait place BananaFarm #1" verdict only held eco)
    if m.kind in ("farm", "wait") and m.action is not None and free - cost >= reserves - 1e-9:
        if m.key.endswith("farm:place"):
            line = getattr(c, "line", None)
            if (line is not None and getattr(line, "open", False) and getattr(line, "step_kind", "") == "place"
                    and getattr(line, "tower", None) in _eco_names(p)):
                n = len(act.out)
                act.emit(obs, line)
                if len(act.out) == n:
                    return ""
                kind = "line"
            else:
                act.out.append(_Pending(m.action, int(obs.tick), "place", cost=cost))
                act.budget.spend(cost)
                kind = "place"
        else:
            from bloonsim.match.actions import SellTower, WithdrawBank

            towers = {t.id: t for t in p._my_towers(obs)}
            seq = (m.action,) + tuple(getattr(m, "then", ()) or ())
            ups = [a for a in seq if not isinstance(a, (SellTower, WithdrawBank))]
            t = towers.get(int(getattr(ups[0], "tower_id", -1))) if ups else None
            only_withdraw = not ups and all(isinstance(a, WithdrawBank) for a in seq)  # withdraw:<ids>:cash
            if not only_withdraw and (t is None or (m.before is not None and (int(t.p1), int(t.p2)) != (int(m.before[1]), int(m.before[2])))):
                return ""  # the farm changed since the think
            if any(isinstance(a, (SellTower, WithdrawBank)) and int(a.tower_id) not in towers for a in seq):
                return ""  # a farm to sell / a bank to withdraw is gone
            # [bank chain] the further path tiers, in order (priced above); [sell to fund] the sales first;
            # [econ.withdraw] the withdrawals first (the move's cost is net of them)
            led = getattr(p, "_bank_ledger", None)
            for a in seq:
                if isinstance(a, WithdrawBank):
                    amt = float(led.balances.get(int(a.tower_id), 0.0)) if led is not None else 0.0
                    act.out.append(_Pending(a, int(obs.tick), "withdraw", cost=0.0))
                    if led is not None:
                        led.withdrawn(int(a.tower_id))
                    rule_note(p, obs, "econ.withdraw", f"econ: withdraw Bank#{int(a.tower_id)} ${amt:,.0f} "
                                                       f"(funds {str(m.label).split(' -> ', 1)[-1]})")
                    continue
                kind_a = "sell" if isinstance(a, SellTower) else "upgrade"
                act.out.append(_Pending(a, int(obs.tick), kind_a, cost=cost if a is ups[0] else 0.0))
            act.budget.spend(cost)
            kind = "upgrade"
        p._econ_bought = int(obs.tick)
        count("econ_buys")
        rule_note(p, obs, "econ", f"{m.label} ${cost:,.0f} now: V {vs} at H t{v.horizon_tick}{tail}")
        return kind
    src = "wait" if m.kind == "wait" else "farm"
    if not any(h.reason == "econ" for h in act.holds):
        act.holds.append(HoldAction(amount=cost, until=until, reason="econ", source=src,
                                    text=f"econ {src} {m.label} ${cost:.0f}"))
        count("econ_waits" if src == "wait" else "econ_holds")
        at = f" (afford t{m.afford_tick})" if m.afford_tick is not None else ""
        rule_note(p, obs, "econ", f"{'wait ' if src == 'wait' else ''}{m.label} ${cost:,.0f}{at}: V {vs}{tail}; "
                                  f"eco held ${cost:,.0f} (free {free:,.0f}, reserves {reserves:,.0f})", per_round=True)
    return ""


def bank_ledger(p: Any, obs: "Observation") -> Any:
    """[econ.withdraw] The player's :class:`.econ.BankLedger` (created on first use) updated on our board and round
    (once per tick)."""
    from bloonsim.decision.econ import BankLedger

    led = getattr(p, "_bank_ledger", None)
    if led is None:
        led = BankLedger()
        p._bank_ledger = led
    tick = int(getattr(obs, "tick", 0) or 0)
    if getattr(p, "_bank_ledger_tick", None) != tick:
        eco = set(_eco_names(p))
        farms = [f for f in _econ_board(p, obs) if f[1] in eco]
        led.update(p._gd_(), farms, int(getattr(obs, "round", 0) or 0))
        p._bank_ledger_tick = tick
    return led


def withdraw_on(p: Any) -> bool:
    """``econ.withdraw`` on and the enactor has not refused ``WithdrawBank`` as unsupported (live: enact_ui refuses
    it, ``EnactMemory.unsupported`` then stops every withdrawal and the kill funding from the banks)."""
    if not bool(_econ_knob(p, "withdraw")):
        return False
    return "WithdrawBank" not in (getattr(getattr(p, "enact", None), "unsupported", None) or ())


def bank_withdrawable(p: Any, obs: "Observation") -> float:
    """[econ.withdraw] What our banks hold (the ledger's lower bound); 0 with the knob off or on an error."""
    if not withdraw_on(p):
        return 0.0
    try:
        return float(bank_ledger(p, obs).total())
    except Exception as e:  # noqa: BLE001 - no ledger: nothing withdrawable
        _econ_error(p, obs, "bank_withdrawable", e)
        return 0.0


def _withdraw_need(p: Any, obs: "Observation") -> tuple[float, str]:
    """The dearest cash need of rungs 2-3 now (never an eco send): a fix need being bought (the scan's purchases
    included: ``_need`` in its ``buy`` state), a kill order out not yet sent, a pending kill, a due kill."""
    needs: list[tuple[float, str]] = []
    need = getattr(p, "_need", None)
    if need is not None and getattr(need, "state", "") == "buy":
        cand = getattr(need, "cand", None)
        needs.append((float(getattr(cand, "cost", 0.0) or 0.0), f"fix {getattr(cand, 'label', '?')}"))
    k = getattr(p, "_kill", None)
    if k is not None and int(getattr(k, "issued", 0) or 0) == 0:
        needs.append((float(getattr(k, "cost", 0.0) or 0.0), f"kill {getattr(k, 'label', '?')}"))
    kp = getattr(p, "_kill_pending", None)
    if isinstance(kp, dict):
        plan = kp.get("plan")
        needs.append((float(kp.get("cost") or 0.0), f"kill {getattr(plan, 'key', '?')}"))
    due = kill_due_reserve(p)
    if due > 0:
        needs.append((float(due), "kill due"))
    return max(needs, key=lambda x: x[0], default=(0.0, ""))


def bank_rung(p: Any, obs: "Observation", act: Actuation) -> int:
    """[econ.withdraw] Rung 1b (before the fix and the kill order): withdraw a bank's whole balance (``WithdrawBank``:
    engine.collectables.withdraw_bank pays the balance into the cash, the game's ``CollectBalance`` button) when
    (a) it is at its cap (engine.collectables.deposit_to_bank caps the balance at MaxMoney: the deposits stop) or
    (b) a fix / kill need (:func:`_withdraw_need`) exceeds the free cash by at most the banks' balances (largest
    first). The withdrawn amount is credited to this decision's budget, so the need's purchase goes in the same
    decision after the withdrawal. Never for an eco send. One ``econ.withdraw`` line per withdrawal. Returns the
    withdrawals emitted."""
    if not withdraw_on(p):
        return 0
    try:
        led = bank_ledger(p, obs)
        if led.total() <= 0:
            return 0
        from bloonsim.match.actions import WithdrawBank

        busy = {int(getattr(q.action, "tower_id", -1)) for q in list(getattr(p, "_pending", ()) or ()) + list(act.out)
                if isinstance(getattr(q, "action", None), WithdrawBank)}
        todo: list[tuple[int, float, str]] = [(t, b, "at cap") for t, b in led.at_cap() if t not in busy]
        need, what = _withdraw_need(p, obs)
        short = need - float(act.budget.free) - sum(b for _, b, _ in todo)
        if short > 1e-9:
            have = {t for t, _, _ in todo}
            rest = {t: b for t, b in led.balances.items() if t not in have and t not in busy}
            if sum(b for b in rest.values() if b > 0) + 1e-9 >= short:
                got = 0.0
                for t, b in sorted(rest.items(), key=lambda kv: (-kv[1], kv[0])):
                    if got >= short - 1e-9:
                        break
                    if b > 0:
                        todo.append((int(t), float(b), f"funds {what}"))
                        got += float(b)
        st = getattr(p, "spend_stats", None)
        for tid, amt, why in todo:
            act.out.append(_Pending(WithdrawBank(int(tid)), int(obs.tick), "withdraw", cost=0.0))
            act.budget.spend(-float(amt))
            led.withdrawn(int(tid))
            if isinstance(st, dict):
                st["econ_withdrawals"] = st.get("econ_withdrawals", 0) + 1
            rule_note(p, obs, "econ.withdraw", f"econ: withdraw Bank#{int(tid)} ${amt:,.0f} ({why})")
        return len(todo)
    except Exception as e:  # noqa: BLE001 - the withdrawal never stops a decision
        _econ_error(p, obs, "bank_rung", e)
        return 0


def farm_tier_reserve_move(p: Any, obs: "Observation") -> Any:
    """[E10 match 17] The planner's LAST verdict's farm move (``p._econ.best`` of kind ``farm`` / ``wait``) whatever
    :func:`econ_live` says, when it is still to buy: not bought on this decision (``_econ_bought`` /
    ``_farm_tier_bought``), no place / upgrade in flight, the verdict not older than 2 x ``econ.max_age_ticks``, and
    for a tier the farm still at the verdict's levels (``before``). Else None."""
    b = getattr(p, "behaviour", None)
    v = getattr(p, "_econ", None)
    if b is None or v is None or not bool(b.get("econ.on", False)):
        return None
    try:
        m = v.best
        now = int(getattr(obs, "tick", 0) or 0)
        if m.kind not in ("farm", "wait") or m.action is None:
            return None
        if now in (getattr(p, "_econ_bought", None), getattr(p, "_farm_tier_bought", None)):
            return None
        if any(getattr(q, "kind", "") in ("place", "upgrade") for q in getattr(p, "_pending", ()) or ()):
            return None
        if now - econ_fresh_tick(v) > 2 * int(_econ_knob(p, "max_age_ticks")):
            return None
        from bloonsim.match.actions import PlaceTower as _Place, SellTower, WithdrawBank

        seq = (m.action,) + tuple(getattr(m, "then", ()) or ())
        ups = [a for a in seq if not isinstance(a, (SellTower, WithdrawBank, _Place))]
        if not ups:
            return m if isinstance(m.action, _Place) else None
        towers = {int(t.id): t for t in p._my_towers(obs)}
        t = towers.get(int(getattr(ups[0], "tower_id", -1)))
        if t is None or (m.before is not None and (int(t.p1), int(t.p2)) != (int(m.before[1]), int(m.before[2]))):
            return None  # the farm changed since the think (the tier bought) or is gone
        return m
    except Exception as e:  # noqa: BLE001 - the planner never stops a decision
        _econ_error(p, obs, "farm_tier_reserve_move", e)
        return None


def farm_tier_line_waits(p: Any, obs: "Observation", c: "Candidates", line: Any) -> bool:
    """[E10 match 17] The farm-tier doctrine ("farm r1 + tiers before defence") while the planner is NOT live (a
    threat state, a reaction window, a stale verdict): the line's non-eco step waits while a farm reserve stands
    (:func:`farm_step_reserve` > 0: eco keeps the price, :func:`farm_first` buys the tier once the cash covers it) for
    the planner's last farm / wait move (:func:`farm_tier_reserve_move`) and the survival scan of the real field holds
    within the round's tolerance (:func:`scan_holds_field`). A failing / unknown scan opens the line (the defence goes
    first: the two scans). e10_match17_ceramic: 2-0 #64 $1,500 best 'wait' from t1721, the line's Bloonchipper $600
    (t4070, scan 'loses 9 of 141 -> holds') and Ace $850 (t5942, 'loses 10 -> holds') took the cash under 'farm reserve
    $1500'; the 2-0 came at t11558 (r10), pro farm tier sum p50 2 at r5."""
    m = farm_tier_reserve_move(p, obs)
    if m is None or farm_step_reserve(p, obs, c) <= 0:
        return False
    held = scan_holds_field(p, obs)
    if held is None:
        return False
    rule_note(p, obs, "farm.tier_line", f"line step {getattr(line, 'key', '?')} waits for {m.label} "
                                        f"${float(m.cost):,.0f} (scan holds, loses {held[0]} <= {held[1]})",
              per_round=True)
    st = getattr(p, "spend_stats", None)
    if isinstance(st, dict):
        st["farm_tier_line_waits"] = st.get("farm_tier_line_waits", 0) + 1
    return True


def econ_line_waits(p: Any, obs: "Observation", c: "Candidates") -> bool:
    """[e10_match14 t762] The line's non-eco step waits while the planner's best move is a farm move (``farm`` /
    ``wait``) that this decision did not buy: the farm goes first, the defence step after (the farm-first doctrine;
    match 14: the line's Ace $850 took the $1,150 the moment the farm became affordable because the planner's
    "wait" verdict only held eco, and the farm came at t2899). A line step that IS the farm placement never waits.
    [E10 match 16 t743] Also, whatever the planner's verdict (``hold``, stale, absent), while farm #1 is wanted
    (:func:`farm1_wanted`) and not bought on this decision: the verdict from a think launched at cash 900 (the farm
    unaffordable) was ``hold``, so the Ace step opened at cash 1,150 and took the farm's $1,100."""
    line = getattr(c, "line", None)
    if (line is not None and getattr(line, "open", False)
            and not (getattr(line, "step_kind", "") == "place" and getattr(line, "tower", None) in _eco_names(p))):
        want = farm1_wanted(p, obs)
        if want is not None:
            rule_note(p, obs, "farm.first_line", f"line step {getattr(line, 'key', '?')} waits for {want[0]} #1 "
                                                 f"${want[1]:,.0f} (cash {float(obs.me.cash):,.0f})", per_round=True)
            st = getattr(p, "spend_stats", None)
            if isinstance(st, dict):
                st["farm1_line_waits"] = st.get("farm1_line_waits", 0) + 1
            return True
    v = getattr(p, "_econ", None)
    if v is None:
        return False
    if not econ_live(p, obs):  # [E10 match 17] the farm reserve's tier before the line while the scan holds
        return line is not None and getattr(line, "open", False) and not (
            getattr(line, "step_kind", "") == "place" and getattr(line, "tower", None) in _eco_names(p)) \
            and farm_tier_line_waits(p, obs, c, line)
    m = v.best
    if m.kind not in ("farm", "wait") or getattr(p, "_econ_bought", None) == int(obs.tick):
        return False
    line = getattr(c, "line", None)
    if line is None or not getattr(line, "open", False):
        return False
    if getattr(line, "step_kind", "") == "place" and getattr(line, "tower", None) in _eco_names(p):
        return False
    rule_note(p, obs, "econ", f"line step {getattr(line, 'key', '?')} waits for {m.label} ${float(m.cost):,.0f}",
              per_round=True)
    st = getattr(p, "spend_stats", None)
    if isinstance(st, dict):
        st["econ_line_waits"] = st.get("econ_line_waits", 0) + 1
    return True


def farm_rung(p: Any, obs: "Observation", c: "Candidates", act: Actuation, ex: Any) -> str:
    """The farm rung (after the fix rung, before the line's other steps): nothing while a rush response or a fix
    buy runs; the planner's verdict when live (:func:`econ_rung`, ECONOMY_PLANNER §2), else :func:`farm_first`.
    [E10 match 16 t743] While farm #1 is wanted (:func:`farm1_wanted`) and the planner bought nothing (a ``hold`` /
    ``wait`` verdict from a think launched when the farm was unaffordable), :func:`farm_first` buys farm #1 on this
    decision (the planner's hold of this call dropped); ``_farm1_bought`` = the tick of a farm #1 placement."""
    if ex.responding or ex.fix == "buy":
        return ""
    n_out, n_holds = len(act.out), len(act.holds)
    if getattr(p, "_econ", None) is not None and econ_live(p, obs, ex):
        cash = float(act.budget.cash)
        try:
            got = econ_rung(p, obs, c, act)
        except Exception as e:  # noqa: BLE001 - the planner never stops a decision: undo, then the farm rules
            del act.out[n_out:]
            del act.holds[n_holds:]
            act.budget.cash = cash
            _econ_error(p, obs, "econ_rung", e)
        else:
            if got or farm1_wanted(p, obs) is None:
                if got and _farm1_placed(p, act, n_out):
                    p._farm1_bought = int(obs.tick)
                return got
            n_h = len(act.holds)
            got = farm_first(p, obs, c, act)
            if got and _farm1_placed(p, act, n_out):
                p._farm1_bought = int(obs.tick)
                act.holds[n_holds:n_h] = [h for h in act.holds[n_holds:n_h] if h.reason != "econ"]
                m = getattr(getattr(p, "_econ", None), "best", None)
                rule_note(p, obs, "farm.first", f"farm #1 bought over the planner's '{getattr(m, 'kind', '?')}' "
                                                f"verdict t{int(getattr(p._econ, 'tick', -1))}")
            return got
    got = farm_first(p, obs, c, act)
    if got and _farm1_placed(p, act, n_out):
        p._farm1_bought = int(obs.tick)
    if got:
        p._farm_tier_bought = int(obs.tick)  # [E10 match 17] a farm purchase: the line goes on (farm_tier_line_waits)
    return got


def farm_yield_reason(p: Any, obs: "Observation") -> str:
    """[E10 match 18 t13327] Why the farm rung buys nothing now, "" = it buys as before. e10_match18_ceramic r12, 29
    lives, cash $1,282, PinkGroup1+C x12 arriving: 'scan ... loses 29 of 29 lives (dead at t13889) -> searching',
    'econ_yield_fix: econ: yields to the fix (... lethal, leak t13625)', then 'farm.policy_farms: place BananaFarm #3
    $1100' (cash 1282 -> 182): the $500 Ace upgrade the scan search found holding 14 lives better was unaffordable,
    Tower Boost #2 went at r13 and two Engineers were sold at t13534. The farm rung now yields exactly when the planner
    does (:func:`scan_freezes_eco` + :func:`econ_yield_reason`: the scan fails, not distrusted, and its fix holds /
    a fix is in flight / the forecast is a trusted lethal one), or while the scan fails with a fix search pending
    (``_scan_busy``) and a rush event of this round open. Behaviour key ``farm.yield_lethal`` (absent: follows
    ``farm.first``, on in pro.json). No forecast (round <= 2, ``farm.first``'s rule) / a holding scan: ""."""
    b = getattr(p, "behaviour", None)
    if b is None:
        return ""
    on = b.get("farm.yield_lethal", None)
    if not bool(b.get("farm.first", False) if on is None else on):
        return ""
    if not scan_freezes_eco(p):
        return ""
    cur = getattr(p, "_scan", None)
    try:
        lost, lives, tol = int(cur.lost), int(cur.lives), int(cur.max_loss)
        why = econ_yield_reason(p, cur)
        if why:
            if bool(cur.dead):
                at = f", dead at t{int(cur.death_tick)}" if cur.death_tick is not None else ""
                return f"scan lethal (loses {lost} of {lives}{at}): the defence comes first"
            return f"scan failing (loses {lost} > tol {tol}, {why}): the defence comes first"
        rnd = int(getattr(obs, "round", 0) or 0)
        events = getattr(p, "rush_events", None) or ()
        rush = bool(events) and int(events[-1].get("round", -1) if isinstance(events[-1], dict) else -1) == rnd
        if bool(getattr(p, "_scan_busy", False)) and rush:
            return f"scan failing (loses {lost} > tol {tol}), fix search pending"
    except Exception:  # noqa: BLE001 - a stub player without the scan: the farm rules as before
        return ""
    return ""


def farm_yields(p: Any, obs: "Observation") -> bool:
    """:func:`farm_yield_reason` non-empty: one ``farm.policy_farms: held: <why>`` line per round, True."""
    why = farm_yield_reason(p, obs)
    if not why:
        return False
    rule_note(p, obs, "farm.policy_farms", f"held: {why}", per_round=True)
    return True


def farm_tier_waits(p: Any, obs: "Observation") -> bool:
    """[E10 match 19 t7227] The farm tier / farm #2+ wait while the scan of the real field does not hold (the two
    scans: the defence for the field now comes first; farms first applies while the field holds). e10_match19_moab
    r6: 'scan: field 82 bloons RBE 178; the board loses 17 of 137 lives -> searching' (tolerance 15), 'econ_no_yield'
    (no fix purchase yet), yet 'farm.first: upgrade BananaFarm#857 path 0 $400' spent the cash; the scan's answer
    (Ace 2-x $500, loses 0 vs 17, t7314) was unaffordable at $124, the $250 Chipper tier refused insufficient_cash at
    t7435, the Ace tier only at t8517 into his second rush (90 lives). Waits when the latest forecast fails or dies
    (:func:`scan_freezes_eco`), or, the scan on, no forecast holds (:func:`scan_holds_field` None: none / stale /
    lives lost since) while sends are on our field (``_field_danger``). No scan at all: as before. One ``farm.first:
    tier waits: ...`` line per round, ``spend_stats["farm_first_tier_waits"]``. Behaviour key ``farm.tier_scan``
    (absent: follows ``farm.yield_lethal``, then ``farm.first``; on in pro.json)."""
    b = getattr(p, "behaviour", None)
    if b is None:
        return False
    on = b.get("farm.tier_scan", None)
    if on is None:
        on = b.get("farm.yield_lethal", None)
    if not bool(b.get("farm.first", False) if on is None else on):
        return False
    why = ""
    cur = getattr(p, "_scan", None)
    try:
        if scan_freezes_eco(p):
            lost, lives, tol = int(cur.lost), int(cur.lives), int(cur.max_loss)
            if bool(cur.dead):
                at = f", dead at t{int(cur.death_tick)}" if cur.death_tick is not None else ""
                why = f"the scan is lethal (loses {lost} of {lives}{at}, tolerance {tol})"
            else:
                why = f"the scan fails (loses {lost} of {lives}, tolerance {tol})"
        else:
            scan_on, danger = getattr(p, "_scan_on", None), getattr(p, "_field_danger", None)
            if (callable(scan_on) and bool(scan_on()) and callable(danger) and scan_holds_field(p, obs) is None
                    and not (cur is not None and getattr(cur, "failing", False)) and bool(danger(obs))):
                why = "no holding scan while his sends are on our field"
    except Exception:  # noqa: BLE001 - a stub player without the scan: the farm rules as before
        return False
    if not why:
        return False
    rule_note(p, obs, "farm.first", f"tier waits: {why}", per_round=True)
    st = getattr(p, "spend_stats", None)
    if isinstance(st, dict):
        st["farm_first_tier_waits"] = st.get("farm_first_tier_waits", 0) + 1
    return True


def policy_farm(p: Any, obs: "Observation", c: "Candidates", act: Actuation) -> bool:
    """[E10 match 9b fix 2] behaviour key ``farm.policy_farms``: farms outside the line (one farm all match 9b;
    pros #2 round 6, #3 round 8.5): farm #2 once farm #1 is at tier 2 and the free cash covers its price, farm #3
    from round ``farm.policy_third_round`` (9), at most ``farm.policy_max`` (3); only while the line has no open eco
    placement step of its own and a defence stands (``_farm_defended``). Returns whether a farm was placed.
    [E10 match 18] Nothing while the farm rung yields to the scan (:func:`farm_yields`)."""
    b = getattr(p, "behaviour", None)
    if b is None or not bool(b.get("farm.policy_farms", False)):
        return False
    if farm_yields(p, obs) or farm_tier_waits(p, obs):
        return False
    if getattr(p, "_econ", None) is not None and econ_live(p, obs):
        return False  # [econ] the planner places the farms
    eco = _eco_names(p)
    line = getattr(c, "line", None)
    if line is not None and getattr(line, "step_kind", "") == "place" and getattr(line, "tower", None) in eco:
        return False
    if any(getattr(q, "kind", "") == "place" for q in getattr(p, "_pending", ())):
        return False
    farms = [t for t in p._my_towers(obs) if t.type_name in eco]
    n = len(farms)
    if n == 0 or n >= int(b.get("farm.policy_max", 3) or 3):
        return False
    if n == 1 and max(farms[0].p1, farms[0].p2) < 2:
        return False
    if n >= 2 and int(obs.round) < int(b.get("farm.policy_third_round", 9) or 9):
        return False
    tower = farms[0].type_name
    try:
        if not p._farm_defended(obs, eco):
            return False
        cost = p.knowledge.place_cost(tower)
        if cost is None or float(cost) > float(act.budget.free):
            return False
        spot = p._enact_spot(obs, tower)
    except Exception:  # noqa: BLE001 - a stub player without the farm rules
        return False
    if spot is None:
        return False
    act.out.append(_Pending(PlaceTower(tower, float(spot[0]), float(spot[1])), int(obs.tick), "place",
                            cost=float(cost)))
    act.budget.spend(float(cost))
    st = getattr(p, "spend_stats", None)
    if isinstance(st, dict):
        st["policy_farms"] = st.get("policy_farms", 0) + 1
    rule_note(p, obs, "farm.policy_farms", f"place {tower} #{n + 1} ${float(cost):.0f} at "
                                           f"({float(spot[0]):.0f},{float(spot[1]):.0f})")
    return True


def _farm_why(p: Any) -> str:
    """[E10 match 11] Farm #1 goes down with no non-eco tower standing, on the survival scan's verdict (or before the
    first forecast in rounds <= 2): ``"; "`` + ``_farm_defended``'s reason (``p._farm_why``) for the ``farm.first``
    line, else ""."""
    why = getattr(p, "_farm_why", "")
    return f"; {why}" if isinstance(why, str) and why else ""


def farm_first(p: Any, obs: "Observation", c: "Candidates", act: Actuation) -> str:
    """[farms first] behaviour key ``farm.first`` (pro.json on; owner, E10 match 10b: "you are still spending insane
    money on defence early game instead of farms"): the farm rung, right after the fix rung and before the line steps
    of other towers, policy farms, idle cash and every eco rung. In order: the line's own open eco-tower place step
    (emitted here: returns "line"), else farm #1 placed outside the line (no eco tower stands), else the next tier of
    a farm below ``farm.first_tier`` (2: the pros' 2-0 by round 5) on its main path, else farm #2+ per
    :func:`policy_farm`. Only while ``_farm_defended`` holds and the free cash covers the price; one purchase per
    decision. Returns "line" / "place" / "upgrade" / "policy" / "". [E10 match 18] Nothing while the farm rung
    yields to the scan (:func:`farm_yields`: a trusted lethal / failing forecast the fix owns)."""
    b = getattr(p, "behaviour", None)
    if b is None or not bool(b.get("farm.first", False)):
        return ""
    if farm_yields(p, obs):
        return ""
    if any(getattr(q, "kind", "") in ("place", "upgrade") for q in getattr(p, "_pending", ())):
        return ""
    eco = _eco_names(p)
    try:
        if not p._farm_defended(obs, eco):
            return ""
    except Exception:  # noqa: BLE001 - a stub player without the farm rules
        return ""
    st = getattr(p, "spend_stats", None)

    def count(k: str) -> None:
        if isinstance(st, dict):
            st[k] = st.get(k, 0) + 1

    line = getattr(c, "line", None)
    k = getattr(p, "knowledge", None)
    if (line is not None and getattr(line, "open", False) and getattr(line, "step_kind", "") == "place"
            and getattr(line, "tower", None) in eco):
        cost = k.place_cost(line.tower) if k is not None else None
        if cost is None or float(cost) > float(act.budget.free):
            return ""
        n = len(act.out)
        act.emit(obs, line)
        if len(act.out) > n:
            count("farm_first_line")
            rule_note(p, obs, "farm.first", f"line step {line.tower} ${float(cost):.0f}{_farm_why(p)}")
            return "line"
        return ""
    mine = list(p._my_towers(obs))
    farms = [t for t in mine if t.type_name in eco]
    if not farms:
        tower = next((t for t in eco if t == "BananaFarm"), eco[0] if eco else None)
        info = getattr(p, "info", None)
        # the loadout is ``info.my_towers`` (``_new_tower_types``); ``info.loadout`` / ``p.loadout`` never existed,
        # so the check was skipped and a farm outside the picks could be ordered (test_empty_board, loadout
        # Bomb / Spike / Sniper placed a BananaFarm): the client has no card for it
        loadout = (getattr(info, "my_towers", None) or getattr(info, "loadout", None)
                   or getattr(p, "loadout", None))
        if tower is None or not loadout or tower not in tuple(loadout):
            return ""
        cost = k.place_cost(tower) if k is not None else None
        if cost is None or float(cost) > float(act.budget.free):
            return ""
        try:
            spot = p._enact_spot(obs, tower)
        except Exception:  # noqa: BLE001 - a stub player without spots
            spot = None
        if spot is None:
            return ""
        act.out.append(_Pending(PlaceTower(tower, float(spot[0]), float(spot[1])), int(obs.tick), "place",
                                cost=float(cost)))
        act.budget.spend(float(cost))
        count("farm_first_place")
        rule_note(p, obs, "farm.first", f"place {tower} #1 ${float(cost):.0f}{_farm_why(p)}")
        return "place"
    if farm_tier_waits(p, obs):  # [E10 match 19] the tiers / farm #2+ wait for the defence of the field now
        return ""
    top = int(b.get("farm.first_tier", 2) or 0)
    towers = {t.id: t for t in mine}
    for t in sorted(farms, key=lambda t: (max(t.p1, t.p2), t.id)):
        if max(t.p1, t.p2) >= top:
            continue
        path = 0 if t.p1 >= t.p2 else 1
        a = UpgradeTower(int(t.id), path)
        cost = p._action_cost(obs, a, towers)
        if cost is None or float(cost) > float(act.budget.free):
            return ""  # the cheapest farm tier waits for the cash: nothing else jumps it
        act.out.append(_Pending(a, int(obs.tick), "upgrade", cost=float(cost)))
        act.budget.spend(float(cost))
        count("farm_first_upgrade")
        rule_note(p, obs, "farm.first", f"upgrade {t.type_name}#{t.id} path {path} ${float(cost):.0f}")
        return "upgrade"
    if policy_farm(p, obs, c, act):
        rule_note(p, obs, "farm.first", "policy farm")
        return "policy"
    return ""


def _next_tier(t: Any) -> int | None:
    """The tower's main path (the higher tier) when one more tier is legal (one path to 4, the other to 2)."""
    path = 0 if t.p1 >= t.p2 else 1
    tier, other = (t.p1, t.p2) if path == 0 else (t.p2, t.p1)
    if tier >= 4 or (tier + 1 > 2 and other > 2):
        return None
    return path


def idle_cash(p: Any, obs: "Observation", act: Actuation) -> bool:
    """[E10 match 9b fix 9] behaviour key ``eco.idle_cash``: the idle-cash rung (after the kill rung, before eco).
    Free cash above the threat reserve and a due kill's cost (:func:`kill_due_reserve`) of at least
    ``eco.idle_cash_min`` that has stood for more than ``eco.idle_rounds`` rounds buys one tier toward tier 4 of the
    main defence tower (the non-eco tower with the most tiers, on its main path), else the next farm tier (match 9b:
    $4k -> $17k idle r21-r30, first tier 4 at r31). One purchase per decision. Below ``farm.idle_first_round`` the
    farm step goes first (:func:`_idle_farm_step`), then the farm tiers toward 4, then the defence tiers."""
    b = getattr(p, "behaviour", None)
    if b is None or not bool(b.get("eco.idle_cash", False)):
        return False
    if farm1_wanted(p, obs) is not None:
        return False  # [E10 match 16] farm #1 first: no defence tier before it
    tr = getattr(p, "threat_reserve", None)
    held = float(getattr(tr, "amount", 0.0) or 0.0) if tr is not None else 0.0
    # [E10 match 13] the kill hold is a RESERVE, never a freeze: a running kill think's launch hold, a due kill, a
    # pending kill or an order out keep their cost; idle cash spends what is above it (match 13 r12-r19: every
    # decision "idle purchase held: kill reserve $1680 (think running)" while the cash climbed $3.4k -> $9.9k and
    # three farms sat at 2-0 under a $3,200 3-0)
    kill = max(kill_due_reserve(p), _kill_order_cost(p))
    free = float(act.budget.free) - held - kill
    live = getattr(p, "_econ", None) is not None and econ_live(p, obs)
    if live:  # [econ] the planner owns the farms: its held price stays, idle cash buys defence tiers only
        free -= econ_reserve(p, obs, free)
    if kill > 0 and not note_kill_think_hold(p, obs, "idle purchase", free=free):
        rule_note(p, obs, "eco.kill_due_reserve", f"idle purchase: kill reserve ${kill:.0f} (kill due / order out): "
                                                  f"${free:.0f} free", per_round=True)
    rnd = int(obs.round)
    if free < float(b.get("eco.idle_cash_min", 1000.0) or 0.0):
        p._idle_since = None
        return False
    since = getattr(p, "_idle_since", None)
    if since is None:
        p._idle_since = rnd
        return False
    if rnd - int(since) <= int(b.get("eco.idle_rounds", 1) or 0):
        return False
    if any(getattr(q, "kind", "") in ("place", "upgrade") for q in getattr(p, "_pending", ())):
        return False
    eco = _eco_names(p)
    mine = list(p._my_towers(obs))
    towers = {t.id: t for t in mine}
    order = sorted((t for t in mine if t.type_name not in eco), key=lambda t: -(t.p1 + t.p2))
    farm_order = [] if live else sorted((t for t in mine if t.type_name in eco), key=lambda t: (t.p1 + t.p2, t.id))
    lead = bool(farm_order) and rnd < int(b.get("farm.idle_first_round", 0) or 0)
    if lead:
        step = _idle_farm_step(p, obs, act, free, since)
        if step is not None:
            return step
        order = farm_order + order  # [E10 match 11 fix 7] farm tiers toward 4 before the defence tiers
    else:
        order += farm_order
    for t in order:
        path = _next_tier(t)
        if path is None:
            continue
        a = UpgradeTower(int(t.id), path)
        cost = p._action_cost(obs, a, towers)
        if cost is None or float(cost) > free:
            continue
        act.out.append(_Pending(a, int(obs.tick), "upgrade", cost=float(cost)))
        act.budget.spend(float(cost))
        st = getattr(p, "spend_stats", None)
        if isinstance(st, dict):
            st["idle_cash_buys"] = st.get("idle_cash_buys", 0) + 1
        rule_note(p, obs, "eco.idle_cash", f"upgrade {t.type_name}#{t.id} path {path} ${float(cost):.0f} "
                                           f"(free {free:.0f} idle since r{since})"
                                           + (" farm first: farm tiers before defence" if lead and t.type_name in eco
                                              else ""))
        return True
    return False


def _idle_farm_step(p: Any, obs: "Observation", act: Actuation, free: float, since: Any) -> bool | None:
    """[E10 match 11 fix 7] behaviour key ``farm.idle_first_round`` (pro.json 20): below that round the idle cash
    goes to the farm step before any defence tier. t16922 / t17093 (r15, 3 farms at 2-0, a kill think running):
    the rung bought Bloonchipper 2-0 $400 then 3-0 $4,000. In order: the next tier of a farm below ``farm.first_tier``
    (the cheapest; not affordable from the idle cash: the rung holds, nothing jumps it), else a policy farm
    (:func:`policy_farm`: its counts, #2 once #1 is at tier 2, #3 from ``farm.policy_third_round``, at most
    ``farm.policy_max``; not affordable: the rung holds), else None: the caller walks the farm tiers toward tier 4
    and then the defence tiers. Returns True (bought) / False (held) / None (no farm step due). [E10 match 18] Held
    (False) while the farm rung yields to the scan (:func:`farm_yields`)."""
    b = p.behaviour
    if farm_yields(p, obs):
        return False
    step = farm_tier_step(p, obs)
    if step is not None:
        t, path, cost = step
        if cost is None or float(cost) > free:
            rule_note(p, obs, "farm.idle_first", f"idle cash held for {t.type_name}#{t.id} path {path} "
                                                 f"${float(cost or 0):.0f} (free {free:.0f})", per_round=True)
            return False
        act.out.append(_Pending(UpgradeTower(int(t.id), path), int(obs.tick), "upgrade", cost=float(cost)))
        act.budget.spend(float(cost))
        st = getattr(p, "spend_stats", None)
        if isinstance(st, dict):
            st["idle_cash_buys"] = st.get("idle_cash_buys", 0) + 1
        rule_note(p, obs, "eco.idle_cash", f"upgrade {t.type_name}#{t.id} path {path} ${float(cost):.0f} "
                                           f"(free {free:.0f} idle since r{since}) farm first: below tier "
                                           f"{int(b.get('farm.first_tier', 2) or 0)}")
        return True
    if not bool(b.get("farm.policy_farms", False)):
        return None
    eco = _eco_names(p)
    farms = [t for t in p._my_towers(obs) if t.type_name in eco]
    n, rnd = len(farms), int(obs.round)
    if n == 0 or n >= int(b.get("farm.policy_max", 3) or 3):
        return None
    if n >= 2 and rnd < int(b.get("farm.policy_third_round", 9) or 9):
        return None
    try:
        cost = p.knowledge.place_cost(farms[0].type_name)
    except Exception:  # noqa: BLE001 - a stub player without prices
        return None
    if cost is None:
        return None
    if float(cost) > free:
        rule_note(p, obs, "farm.idle_first", f"idle cash held for {farms[0].type_name} #{n + 1} ${float(cost):.0f} "
                                             f"(free {free:.0f})", per_round=True)
        return False
    if policy_farm(p, obs, None, act):
        st = getattr(p, "spend_stats", None)
        if isinstance(st, dict):
            st["idle_cash_buys"] = st.get("idle_cash_buys", 0) + 1
        rule_note(p, obs, "eco.idle_cash", f"place {farms[0].type_name} #{n + 1} ${float(cost):.0f} "
                                           f"(free {free:.0f} idle since r{since}) farm first: policy farm")
        return True
    return None


class PriorityArbiter:
    """v1 (``act-actions``): today's seven rungs with today's conditions, digest-equal to the ``_spend`` before it
    (``DESIGN.md`` "The spend decision"):

    1. the reaction policy's actions (stamped first, I2 / I3);
    2. the fix need: before its due tick a hold (its cost less our income until then), from it on the buy;
    3. a kill order in progress (sends, Bloon Boost; the rest of the rush held);
    4. save-for-kill: the kill curve's robust kill within N payouts, held while the vulnerability report clears it
       (dropped / released by the player's ``_save_for_kill``); not while a kill order is out;
    5. the line's next build step from the cash no hold keeps: not while a kill order is out, the policy responds to
       a rush or a fix is being bought;
    6. eco only when no hold applies (order, response, fix, kill, the no-fix danger pause), above R(t) and a pending
       kill's reserve; the behaviour keys ``eco.above_fix_hold`` / ``eco.in_danger`` let a fix in its hold state /
       the danger pause stop blocking it (:meth:`_margin`);
    7. bananas (no cash).

    The eco floor (behaviour key ``eco.floor``, default off; :meth:`_eco_floor`): right after rung 1, before every
    hold, the eco window's sends up to its quota (``EcoPolicy.sends_per_round``), unless sends are on our field.

    Rung k's condition reads rung k-1's outcome (an order that expires on this decision frees the line step), so
    the arbiter emits as it walks the rungs; a later arbiter may reorder only within what the gates allow (§2.4)."""

    name = "priority"

    def run(self, obs: "Observation", c: Candidates, act: Actuation) -> Arbitration:
        return self._margin(obs, c, act, self._exact(obs, c, act))

    def _exact(self, obs: "Observation", c: Candidates, act: Actuation) -> Exact:
        """[train-macro] Rungs 1-3 (reaction, fix hold / buy, kill order in progress) and the save-for-kill
        conditions (the hold offered, not applied: :meth:`_margin` applies it)."""
        p = act.player
        now = int(obs.tick)
        if c.reaction is not None and c.reaction.initiation(obs):
            act.emit(obs, c.reaction)
        if c.collect is not None:
            # [dec-farm] the bananas before any eco send of the decision (the floor here, rung 6 later): a farm's
            # pickups are hovered first, only the rush reaction goes before them
            act.emit(obs, c.collect)
        floor = self._eco_floor(obs, c, act)
        responds = bool(p._responding(now))
        danger = now <= p._danger_until
        # [E10 match 16] a reaction window / danger pause while the scan of the real field holds freezes nothing:
        # every rung (the farm rung, the line step, the eco rung, the planner) sees responding False
        held = scan_holds_field(p, obs) if (responds or danger) else None
        responding = responds and held is None
        if held is not None:
            rule_note(p, obs, "eco_scan_holds", f"eco: {'reaction window' if responds else 'danger pause'}, scan "
                                                f"holds (loses {held[0]} <= {held[1]}): eco / farms / line stay on",
                      per_round=True)
        bank_rung(p, obs, act)  # [econ.withdraw] a full bank, or the fix / kill need's shortfall, before rungs 2-3
        fix = p._fix_step(obs, act)
        holding = p._kill_orders(obs, act)
        # a fix need drops it (no survival verdict)
        save = None if holding else p._save_for_kill(obs, act, apply=False)
        return Exact(responding=responding, fix=fix, holding=holding, save=save, danger=danger, floor=floor,
                     scan_holds=held is not None)

    @staticmethod
    def _eco_floor(obs: "Observation", c: Candidates, act: Actuation) -> int:
        """The eco floor (behaviour key ``eco.floor``, default off: champion 0 never reaches past the key check).
        On, the eco window's sends up to its quota (``EcoPolicy.sends_per_round``, ``ScriptedPlayer._eco_quota_left``:
        the per-round rate the pro lines carry) go out before every hold of the walk (the fix in its hold and its buy
        state, the rush response, the save-for-kill hold, the no-fix danger pause the periodic threat think set
        because the opponent *could* afford a kill, an urgent line step), from the cash the reaction actions leave
        and above the window's ``eco_reserve``; the choice is the eco candidate with the gate ``eco/floor/quota``.
        Not while sends are on our field (``SearchPlayer._field_danger``: a danger pause or a fix need set by a rush
        event's re-check) nor while a kill order is out (our own rush: the floor would spend the order's cash). A
        window without a quota (None) has no floor. Above the quota the rungs' rules apply unchanged (rung 6 takes
        what the quota leaves, which is nothing once the floor sent it). Returns the sends made;
        ``spend_stats["eco_floor_off_field"]`` / ``["eco_floor_off_order"]`` count the decisions the floor stood
        down with quota left (created on first use).

        With the behaviour key ``eco.target`` (dec-eco-target, :meth:`_eco_target_floor`) the licence is the larger
        of the quota and the income deficit against the pro income curve."""
        p = act.player
        b = getattr(p, "behaviour", None)
        if b is not None and b.get("eco.target"):
            return PriorityArbiter._eco_target_floor(obs, c, act)
        if b is None or not bool(b.get("eco.floor", False)) or c.eco is None or not c.eco.open:
            return 0
        left = p._eco_quota_left(obs)
        if left is None or left <= 0:
            return 0
        off = "scan" if scan_freezes_eco(p) else "field" if p._field_danger(obs) else "order" \
            if getattr(p, "_kill", None) is not None else "farm" if farm_step_waits(p, obs, c) else ""
        if off:
            k = f"eco_floor_off_{off}"
            p.spend_stats[k] = p.spend_stats.get(k, 0) + 1
            return 0
        n = len(act.out)
        with eco_spend_held(obs, act, c):
            act.emit(obs, replace(c.eco, gate=GATE_FLOOR))
        return sum(1 for q in act.out[n:] if q.kind == "send")

    @staticmethod
    def _eco_target_floor(obs: "Observation", c: Candidates, act: Actuation) -> int:
        """[dec-eco-target] The eco floor under ``eco.target`` (``docs/decision/ECO_INCOME_TARGET_2026-11-01.md``
        §3; the key alone turns the floor on). The licence is ``max(quota left, deficit)``: the quota as in
        :meth:`_eco_floor` (only while the window's candidate is open), the deficit
        ``SearchPlayer._eco_target_deficit`` (the eco sends that bring the income to the pro curve's quantile at the
        next round's start). The send: the window's candidate's first option when the window has one, else (the
        window off or no option of it passing its filter) ``SearchPlayer._eco_target_send`` (§3.2: the pros' modal
        send of the round, else the best ``income_change / cost``); the deficit's gain is that send's
        ``income_change``. Emission: the quota's sends first (the window's candidate, gate ``eco/floor/quota``), then
        the rest of the licence as an :class:`EcoOneAction` of the target send (gate ``eco/floor/target``), both
        within the per-decision limit ``eco_sends_limit``, above ``eco_reserve``, counted in the quota's send count.
        Stands down exactly as the quota floor (field danger, a kill order out). The deficit is a licence, not an
        order: what the cash does not allow stays for the next decision. ``spend_stats["eco_floor_target"]`` counts
        the target's sends (created on first use)."""
        from bloonsim.decision.behaviour import eco_sends_limit

        p = act.player
        menu = {o.bloonset: o for o in obs.send_menu}
        window = c.eco is not None and bool(c.eco.bloonsets)
        quota = p._eco_quota_left(obs) if window and c.eco.open else None
        quota_n = max(0, int(quota)) if quota is not None else 0
        opt = menu.get(c.eco.bloonsets[0]) if window else p._eco_target_send(obs)
        gain = float(opt.income_change) if opt is not None else None
        deficit = p._eco_target_deficit(obs, gain, act.out) or 0
        left = max(quota_n, deficit)
        if left <= 0:
            return 0
        off = "scan" if scan_freezes_eco(p) else "field" if p._field_danger(obs) else "order" \
            if getattr(p, "_kill", None) is not None else "farm" if farm_step_waits(p, obs, c) else ""
        if off:
            k = f"eco_floor_off_{off}"
            p.spend_stats[k] = p.spend_stats.get(k, 0) + 1
            return 0
        n = len(act.out)
        if quota_n > 0:
            with eco_spend_held(obs, act, c):  # [T6] eco above the threat reserve
                act.emit(obs, replace(c.eco, gate=GATE_FLOOR))
        sent = sum(1 for q in act.out[n:] if q.kind == "send")
        limit = eco_sends_limit(p.cfg.eco, getattr(p, "behaviour", None))
        rest = min(left, limit) - sent
        if rest > 0 and opt is not None:
            n_t = len(act.out)
            with eco_spend_held(obs, act, c):  # [T6] eco above the threat reserve
                act.emit(obs, EcoOneAction(bloonsets=(opt.bloonset,), choice="target",
                                           reserve=float(p.cfg.eco_reserve), max_sends=rest, open=True,
                                           gate=GATE_TARGET, licence=rest))
            t = sum(1 for q in act.out[n_t:] if q.kind == "send")
            if t:
                p.spend_stats["eco_floor_target"] = p.spend_stats.get("eco_floor_target", 0) + t
            sent += t
        return sent

    def _margin(self, obs: "Observation", c: Candidates, act: Actuation, ex: Exact) -> Arbitration:
        """[train-macro] Rungs 4-6 (save-for-kill applied, the line step, eco above R(t)) and bananas: the walk
        before the split. Eco above the holds (behaviour keys, both default off): with ``eco.above_fix_hold`` a fix
        need in its ``hold`` state no longer blocks eco (its ``HoldAction`` is already out of the budget's free cash,
        so eco spends only the cash above it; a fix being bought still blocks), with ``eco.in_danger`` the no-fix
        danger pause no longer blocks it (a fix hold during a danger pause needs both keys). ``eco_held`` stays the
        reason that would have held eco; ``spend_stats["eco_above_<why>"]`` counts these decisions. A decision whose
        eco floor sent (``ex.floor``, :meth:`_eco_floor`) counts ``spend_stats["eco_floor_<why>"]`` (``none``: no
        hold applied, the floor only went before the line step).

        [E10 match 16] A reaction window (``ex.responding`` already lifted) or a danger pause while the scan of the
        real field holds (``ex.scan_holds``, :func:`scan_holds_field`) holds no eco: the rung sends above the
        reserves at the window's rate, no new sizing rule (``eco.target`` stays unset). The pro data it keeps pace
        with: income_curve.json p50 income at the round start (320 matches, 639 slots) r2 250, r4 262, r6 287.9,
        r8 335.25, r10 394.35, r12 436.25, r14 487.95, r16 574.21, r18 688.6, r20 823.9 (modal eco send Red r1-3,
        Blue r4-5, Green r6, Yellow r8, Pink r10+); eco_stream.json pure-eco RBE per 8 s window p50 435 / p90 615
        (268 pro matches). Match 16: ours 250 -> 430 by r20 (below the p50 from r12) while his ran to 1,240."""
        p = act.player
        save = p._hold_for_kill(obs, act) if ex.save is not None else None
        # [farms first] the farm rung: after the fix rung, before every other line step, idle cash and eco
        ff = farm_rung(p, obs, c, act, ex)
        if (not ex.holding and not ex.responding and ex.fix != "buy" and c.line is not None and ff != "line"
                and not econ_line_waits(p, obs, c)):
            act.emit(obs, c.line)
        if not ex.holding and not ex.responding and ex.fix != "buy":
            policy_farm(p, obs, c, act)  # [E10 match 9b fix 2] farms #2 / #3 outside the line
            idle_cash(p, obs, act)  # [E10 match 9b fix 9] the idle-cash rung, before eco
        # [E10 match 16] ``ex.responding`` is already False while the scan holds; the danger pause likewise holds no
        # eco then (the eco rung sends above the reserves at the pro rate: the window's quota, eco_stream.json)
        why = ("order" if ex.holding else "response" if ex.responding else "fix" if ex.fix else "kill"
               if save is not None else "danger" if ex.danger and not ex.scan_holds else "")
        if ex.floor:  # created on first use (champion 0 never has the key)
            k = f"eco_floor_{why or 'none'}"
            p.spend_stats[k] = p.spend_stats.get(k, 0) + 1
        b = getattr(p, "behaviour", None)
        in_danger = b is not None and bool(b.get("eco.in_danger", False))
        above = b is not None and (
            (why == "fix" and ex.fix == "hold" and bool(b.get("eco.above_fix_hold", False))
             and (in_danger or not ex.danger))
            or (why == "danger" and in_danger))
        if scan_freezes_eco(p):  # [T5] no eco during a lethal forecast: no in_danger / above_fix_hold exception
            above, why = False, why or "scan"
        if why and not above:
            k = f"eco_held_{why}"
            p.spend_stats[k] = p.spend_stats.get(k, 0) + 1
        else:
            if above:  # created on first use: champion 0's spend_stats (the digest fixtures) keep their keys
                k = f"eco_above_{why}"
                p.spend_stats[k] = p.spend_stats.get(k, 0) + 1
            for h in c.reserves:  # R(t): eco only above it (B2); a kill waiting for one payout (capped)
                act.emit(obs, h)
            if c.eco is not None:
                with eco_spend_held(obs, act, c):
                    act.emit(obs, c.eco)
        return Arbitration(choices=act.choices, holds=act.holds, eco_held=why, fix=ex.fix, holding=ex.holding,
                           responding=ex.responding)


class MarginArbiter(PriorityArbiter):
    """[train-macro] The margin arbiter (G4 plan §3.7; :mod:`.options`): the exact rungs as the priority arbiter's
    (:meth:`PriorityArbiter._exact`); at the margin an option governs rungs 4-6. At a **boundary** (no running
    option, its termination, an exact rung pre-empting it, a rush event, a save-for-kill hold appearing / ending, a
    new threat status) it enumerates the options, masks them, scores them with :attr:`policy` (the behaviour's
    ``hooks.margin_policy()`` when the hook exists, else :class:`~.options.PriorityPolicy`; replaceable after
    build), gates the chosen ``build:*`` option (``SearchPlayer._gate_check``; a refusal takes the next-best valid
    option, finally ``line_eco``) and records the boundary (``Arbitration.margin``, §4.4). Between boundaries the
    running option emits.

    Modes (behaviour param ``arbiter.margin_mode``, default ``shadow``): ``shadow`` scores and logs, and emits the
    priority path (:meth:`PriorityArbiter._margin`); ``act`` emits the chosen option. ``line_eco`` and ``save`` emit
    exactly the priority walk (without / with the hold), so ``act`` with the priority policy is the priority path.

    A trajectory sink on the player (``SearchPlayer.margin_sink``, self-play) receives every boundary with >= 2
    valid options (``add(x=, ox=, mask=, choice=, logp=, prior_choice=, refused=, tick=, round=, cash=, lives_me=,
    lives_opp=)``)."""

    name = "margin"

    def __init__(self) -> None:
        from bloonsim.decision.options import MarginState

        self.state = MarginState()
        self.policy: Any = None
        self._policy_of: Any = None  # the behaviour the policy was resolved from
        #: an option key the next boundary takes when it is valid (``train.env.MacroEnv.branch``); cleared when used
        self.force_next: str | None = None
        self.forced_taken: tuple[int, str] | None = None  # (tick, key) of the last forced choice

    def reset(self) -> None:
        from bloonsim.decision.options import MarginState

        self.state = MarginState()

    def get_policy(self, p: Any) -> Any:
        if self.policy is not None and self._policy_of is None:
            return self.policy  # set from outside (self-play's sampling wrapper)
        b = p.behaviour
        if self.policy is None or self._policy_of is not b:
            from bloonsim.decision.options import PriorityPolicy

            fn = getattr(getattr(b, "hooks", None), "margin_policy", None)
            self.policy = fn() if fn is not None else PriorityPolicy()
            self._policy_of = b
        return self.policy

    def set_policy(self, policy: Any) -> None:
        """Replace the policy (self-play's sampling wrapper); kept until the next call."""
        self.policy = policy
        self._policy_of = None

    # ---- the walk ----
    def run(self, obs: "Observation", c: Candidates, act: Actuation) -> Arbitration:
        p = act.player
        ex = self._exact(obs, c, act)
        mode = str(p.behaviour.get("arbiter.margin_mode", "shadow"))
        if mode not in ("shadow", "act"):
            raise ValueError(f"arbiter.margin_mode must be 'shadow' or 'act', got {mode!r}")
        st = self.state
        st.decisions += 1
        if not ex.at_margin:
            if st.running is not None:
                self._end(p, obs, "preempted", mode)
            return self._margin(obs, c, act, ex)
        why = self._boundary(p, obs, c, ex)
        rec = self._decide(p, obs, c, act, ex, why, mode) if why else None
        res = self._emit(obs, c, act, ex) if mode == "act" else self._margin(obs, c, act, ex)
        res.margin = rec
        return res

    def _boundary(self, p: Any, obs: "Observation", c: Candidates, ex: Exact) -> str:
        """The boundary reason of this margin decision ("" = the running option goes on)."""
        st = self.state
        o = st.running
        now = int(obs.tick)
        hold_key = ex.save.source if ex.save is not None else None
        if o is None:
            return "start"
        ev = getattr(p, "_event_rec", None)
        if ev is not None and ev.get("tick") == now and st.started != now:
            return "rush_event"
        if hold_key != st.hold_key:
            return "kill_hold"
        if str(getattr(p, "_threat_status", "")) != st.status:
            return "threat_status"
        if o.kind == "save":
            return "" if ex.save is not None else "terminated"
        if st.ends is not None and now >= st.ends:
            return "terminated"
        if o.kind == "line" and (c.line is None or c.line.index != st.line_index):
            return "terminated"  # the step was bought
        if o.kind == "build" and int(st.done.get("done", 0)) >= len(o.actions):
            return "terminated"
        if o.kind == "eco" and not self._eco_licence(p):
            return "invalid"
        return ""

    @staticmethod
    def _eco_licence(p: Any) -> bool:
        """The ``eco:*`` licence (§3.7): no exact hold (true at the margin), the threat status safe / accept, or no
        report yet where none is expected (defence off, or the ``checkpoints`` threat schedule of self-play)."""
        s = str(getattr(p, "_threat_status", ""))
        if s in ("safe", "accept"):
            return True
        cfg = p.scfg
        return s == "" and (not cfg.defence or not cfg.vuln_finder or cfg.threat_schedule == "checkpoints")

    def _end(self, p: Any, obs: "Observation", outcome: str, mode: str) -> None:
        st = self.state
        o = st.running
        if o is not None and mode == "act":
            p._option_row(obs, "end", "margin", o.key, None, outcome, float(st.done.get("spent", 0.0)) or None)
        st.running = None
        st.ends = None

    def _decide(self, p: Any, obs: "Observation", c: Candidates, act: Actuation, ex: Exact, why: str,
                mode: str) -> dict[str, Any]:
        import numpy as np

        from bloonsim.decision.features import margin_state, option_matrix
        from bloonsim.decision.options import (MarginInputs, argmax_choice, enumerate_options, log_softmax,
                                               option_end, option_mask, priority_index)

        st = self.state
        if st.running is not None:
            self._end(p, obs, why, mode)
        now = int(obs.tick)
        builds = p._margin_builds(obs) if hasattr(p, "_margin_builds") else []
        line = c.line
        steps = len(getattr(p.cfg, "build", ()) or ())
        defence = False
        if line is not None and 0 <= line.index < steps:
            s = p.cfg.build[line.index]
            econ = set(getattr(p.cfg.defence, "economy_towers", ()) or ())
            twr = s.tower or (p._ref_tower_type(s.ref) if s.ref else "")
            defence = bool(twr) and twr not in econ
        opts = enumerate_options(obs, c, save=ex.save, builds=builds, knowledge=p.knowledge, n_steps=steps,
                                 defence_step=defence)
        free = float(act.budget.free)
        reserves = sum(float(h.amount) for h in c.reserves)
        eco_free = free - reserves - float(getattr(p.cfg, "eco_reserve", 0.0) or 0.0)
        cap = int(p._queue_capacity(obs))
        mask = option_mask(opts, MarginInputs(free=free, eco_free=eco_free, queue_cap=cap,
                                              eco_licence=self._eco_licence(p),
                                              eco_open=bool(c.eco is not None and c.eco.open),
                                              line_open=bool(line is not None and line.open)))
        status = str(getattr(p, "_threat_status", ""))
        skw = {"map_name": getattr(p.info, "map_name", "") if p.info is not None else "", "side": int(obs.player),
               "threat_status": status, "kill_hold": ex.save is not None,
               "sends": getattr(p, "field_sends", None)}  # M6: the act's entries read through its IntervalHeads
        x = margin_state(p, obs, p.model, **skw)  # [train-followups] s1, or s2 when the behaviour asks for it
        ox = option_matrix(opts, obs, p.knowledge)
        policy = self.get_policy(p)
        logits, value = policy.score(x, ox, mask)
        prio = priority_index(ox, mask)
        valid = mask.copy()
        refused: list[str] = []
        gates: dict[str, dict[str, Any]] = {}
        choose = getattr(policy, "choose", None)
        idx, logp = 0, 0.0
        forced = self.force_next
        self.force_next = None
        fidx = next((i for i, o in enumerate(opts) if o.key == forced and mask[i]), None) if forced else None
        for attempt in range(len(opts) + 1):
            if fidx is not None and attempt == 0:
                idx, logp = fidx, 0.0  # forced (the branch environment): not gated, not sampled
                self.forced_taken = (now, opts[fidx].key)
                break
            if choose is not None:
                idx, logp = choose(logits, valid, key=(now, int(st.boundaries), attempt))
            else:
                idx = argmax_choice(logits, valid)
                logp = float(log_softmax(logits, valid)[idx]) if valid.any() else 0.0
            o = opts[idx]
            if not o.gated or not valid[idx]:
                break
            gv = p._gate_check(obs, o)
            gates[o.key] = gv.as_dict()
            if gv.ok:
                break
            refused.append(o.key)
            valid[idx] = False
            if not valid.any():
                valid[0] = True
        chosen = opts[idx] if valid[idx] else opts[0]
        if not valid[idx]:
            idx = 0
        st.boundaries += 1
        st.running = chosen
        st.started = now
        st.ends = option_end(chosen, getattr(p.model, "payouts", ()) or (), now)
        st.reason = why
        st.status = status
        st.hold_key = ex.save.source if ex.save is not None else None
        st.line_index = line.index if line is not None else None
        st.done = {"done": 0, "spent": 0.0}
        if mode == "act":
            p._option_row(obs, "start", "margin", chosen.key,
                          GateRef("gate", gates[chosen.key]["query_id"], "held") if chosen.key in gates else None,
                          f"boundary {why}", chosen.cost)
        sink = getattr(p, "margin_sink", None)
        if sink is not None and int(mask.sum()) >= 2:
            ref = next((i for i, o in enumerate(opts) if o.key in refused), -1)
            sink.add(x=x, ox=ox, mask=mask, choice=idx, logp=logp, prior_choice=prio, refused=ref, tick=now,
                     round=int(obs.round), cash=float(obs.me.cash or 0.0), lives_me=int(obs.me.lives or 0),
                     lives_opp=int(obs.opponent.lives or 0))
        pol_hash = str(getattr(policy, "model_hash", "") or "")
        return {"mode": mode, "policy": {"name": str(getattr(policy, "name", type(policy).__name__)),
                                         "model_hash": pol_hash},
                "boundary": why,
                "options": [o.row(bool(mask[i]), float(logits[i]), gates.get(o.key)) for i, o in enumerate(opts)],
                "choice": chosen.key, "priority_choice": opts[prio].key,
                "value": None if value is None else [round(float(v), 4) for v in np.asarray(value).ravel()[:2]],
                "refused": refused, "running": {"key": chosen.key, "started": now},
                **({"forced": chosen.key} if fidx is not None else {})}

    def _emit(self, obs: "Observation", c: Candidates, act: Actuation, ex: Exact) -> Arbitration:
        """``act`` mode: the running option's internal policy (``line_eco`` / ``save``: the priority walk without /
        with the hold)."""
        st = self.state
        o = st.running
        if o is None or o.kind == "line_eco":
            return self._margin(obs, c, act, replace(ex, save=None))
        if o.kind == "save":
            return self._margin(obs, c, act, ex)
        p = act.player
        why = f"margin:{o.kind}"
        ff = farm_rung(p, obs, c, act, ex)  # [farms first] / [econ]
        if o.kind == "line":
            if c.line is not None and ff != "line" and not econ_line_waits(p, obs, c):
                act.emit(obs, c.line)
            self._hold_rest(obs, act, o.key, st.ends)
        elif o.kind == "bank":
            self._hold_rest(obs, act, o.key, st.ends)
        elif o.kind == "eco":
            for h in c.reserves:
                act.emit(obs, h)
            menu = {m.bloonset: m for m in obs.send_menu}
            if o.bloonset in menu and c.eco is not None and not scan_freezes_eco(p):  # [T5] the eco freeze
                with eco_spend_held(obs, act, c):  # [T6] eco above the threat reserve
                    act.emit(obs, EcoOneAction(bloonsets=(o.bloonset,), choice="one", reserve=c.eco.reserve,
                                               max_sends=c.eco.max_sends, open=c.eco.open, gate=c.eco.gate))
        elif o.kind == "build":
            ba = BuildAction(label=o.label, actions=tuple(o.actions), total=float(o.cost), progress=st.done,
                             gate=GateRef("gate", f"gate@t{st.started}", "held"))
            act.emit(obs, ba)
            left = ba.cost(obs, None) or 0.0
            if left > 0 and not any(h.source == ba.key for h in act.holds):
                act.hold(HoldAction(amount=left, until=st.ends, reason="margin", source=ba.key, gate=ba.gate))
            for h in c.reserves:
                act.emit(obs, h)
            if c.eco is not None and not scan_freezes_eco(p):  # [T5] the eco freeze
                with eco_spend_held(obs, act, c):  # [T6] eco above the threat reserve
                    act.emit(obs, c.eco)
        _ = p
        return Arbitration(choices=act.choices, holds=act.holds, eco_held=why, fix=ex.fix, holding=ex.holding,
                           responding=ex.responding)

    @staticmethod
    def _hold_rest(obs: "Observation", act: Actuation, key: str, until: int | None) -> None:
        free = float(act.budget.free)
        if free > 0:
            act.hold(HoldAction(amount=free, until=until, reason="margin", source=key))


ARBITERS: dict[str, type] = {PriorityArbiter.name: PriorityArbiter, MarginArbiter.name: MarginArbiter}

__all__ = ["ACTIONS", "ARBITERS", "Actuation", "Arbitration", "BuildAction", "Candidates", "Choice", "CollectAction",
           "EcoOneAction", "EcoSendAction", "Exact", "FixAction", "FixNeed", "GateRef", "HoldAction", "KillOrder",
           "LineStepAction", "MacroAction", "MarginArbiter", "PriorityArbiter", "ReactionAction", "SendPlanAction",
           "eco_options"]
