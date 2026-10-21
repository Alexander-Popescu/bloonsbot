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

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Sequence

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
    """One emitted action of a decision (``DecisionRecord.choices[]``)."""

    action: "MacroAction"
    actions: tuple[Any, ...]
    cost: float
    tick: int

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.action.kind, "key": self.action.key, "cost": round(float(self.cost), 2),
                "actions": [type(a).__name__ for a in self.actions]}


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
        if any(q.kind in ("place", "upgrade") for q in p._pending):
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
            while o.done < len(c.actions):
                a = c.actions[o.done]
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

        def boost() -> None:
            from bloonsim.match.actions import ActivatePower

            name = p.cfg.power_names.bloon_boost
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
                  source: str = "kill", sells: Sequence[int] = ()) -> "SendPlanAction":
        """The order for a kill finder plan applied at ``tick``: its sends in order, its spacing as not-before
        offsets (none for all-out plans: the queue and the cash pace them), its boost with the planned send; it
        expires ``order_ticks`` after its last scheduled send."""
        offs = list(plan.offsets()) if plan.spacing != "allout" else []
        if offs and plan.purchase_ticks:  # a delayed start keeps its delay from the decision tick
            lead = max(0, plan.purchase_ticks[0] - plan.tick0)
            offs = [o + lead for o in offs]
        bi = plan.boost_index()
        span = offs[-1] if offs else (plan.purchase_ticks[-1] - plan.purchase_ticks[0] if plan.purchase_ticks else 0)
        order = KillOrder(sends=[(s.bloonset, s.camo, s.regrow) for s in plan.sends], boost=bi is not None,
                          created=int(tick), expires=int(tick) + span + int(order_ticks), label=plan.key,
                          cost=float(plan.cost), offsets=offs, boost_at=bi or 0, sells=list(sells), gate=gate,
                          source=source)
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

def eco_options(obs: "Observation", pol: Any, knowledge: Any) -> tuple[bool, tuple[str, ...]]:
    """The eco policy's ranked send options on this Observation, as ``ScriptedPlayer._eco_sends`` ranks them
    (``income_change / cost >= min_eco_per_dollar``; ``list``: the ``prefer`` order; else throughput
    ``income_change / occupancy`` then menu position). ``(open, bloonsets)``: ``open`` is False when the policy does
    not run at this round / income (the queue capacity is a budget-time check, not part of the initiation set)."""
    if not pol.enabled or obs.round < pol.start_round:
        return False, ()
    if pol.stop_round is not None and obs.round >= pol.stop_round:
        return False, ()
    income = obs.me.income
    if pol.max_income is not None and income is not None and income >= pol.max_income:
        return False, ()
    options = [o for o in obs.send_menu if o.unlocked and o.cost > 0 and o.income_change > 0
               and o.income_change / o.cost >= pol.min_eco_per_dollar]
    if pol.choice == "list":
        rank = {name: i for i, name in enumerate(pol.prefer)}
        options = sorted((o for o in options if o.bloonset in rank), key=lambda o: rank[o.bloonset])
    else:
        menu_pos = {o.bloonset: i for i, o in enumerate(obs.send_menu)}

        def throughput(o: Any) -> float:
            occ = knowledge.send_occupancy_s.get(o.bloonset, 1.0) if knowledge is not None else 1.0
            return o.income_change / max(occ, 1e-6)

        options = sorted(options, key=lambda o: (-throughput(o), menu_pos[o.bloonset]))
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

    @property
    def held_text(self) -> list[str]:
        """The ``spend_trace`` ``held`` entries (the fix and save-for-kill holds' descriptions)."""
        return [h.text for h in self.holds if h.text]

    def rows(self) -> dict[str, Any]:
        """``DecisionRecord.choices`` (emitted actions) and ``holds`` rows (scoping §2.5)."""
        return {"choices": [c.as_dict() for c in self.choices],
                "holds": [{"amount": round(float(h.amount), 2), "until": h.until, "reason": h.reason,
                           "source": h.source, "gate": h.gate.as_dict() if h.gate is not None else None}
                          for h in self.holds],
                "eco_held": self.eco_held}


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
       kill's reserve;
    7. bananas (no cash).

    Rung k's condition reads rung k-1's outcome (an order that expires on this decision frees the line step), so
    the arbiter emits as it walks the rungs; a later arbiter may reorder only within what the gates allow (§2.4)."""

    name = "priority"

    def run(self, obs: "Observation", c: Candidates, act: Actuation) -> Arbitration:
        p = act.player
        now = int(obs.tick)
        if c.reaction is not None and c.reaction.initiation(obs):
            act.emit(obs, c.reaction)
        responding = bool(p._responding(now))
        fix = p._fix_step(obs, act)
        holding = p._kill_orders(obs, act)
        save = None if holding else p._save_for_kill(obs, act)  # a fix need drops it (no survival verdict)
        danger = now <= p._danger_until
        if not holding and not responding and fix != "buy" and c.line is not None:
            act.emit(obs, c.line)
        why = ("order" if holding else "response" if responding else "fix" if fix else "kill" if save is not None
               else "danger" if danger else "")
        if why:
            p.spend_stats[f"eco_held_{why}"] += 1
        else:
            for h in c.reserves:  # R(t): eco only above it (B2); a kill waiting for one payout (capped)
                act.emit(obs, h)
            if c.eco is not None:
                act.emit(obs, c.eco)
        if c.collect is not None:
            act.emit(obs, c.collect)
        return Arbitration(choices=act.choices, holds=act.holds, eco_held=why, fix=fix, holding=holding,
                           responding=responding)


ARBITERS: dict[str, type] = {PriorityArbiter.name: PriorityArbiter}

__all__ = ["ACTIONS", "ARBITERS", "Actuation", "Arbitration", "Candidates", "Choice", "CollectAction",
           "EcoSendAction", "FixAction", "FixNeed", "GateRef", "HoldAction", "KillOrder", "LineStepAction",
           "MacroAction", "PriorityArbiter", "ReactionAction", "SendPlanAction", "eco_options"]
