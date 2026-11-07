"""Macro actions: the typed, costed, gated candidates of the spend decision (``decision.player.SearchPlayer._spend``;
``docs/ACTION_SPACE_SCOPING_2026-10-19.md`` §2.1, ``docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md`` §2b).

[overhaul v2] The rung arbiters (priority / margin), the farm / econ / idle-cash rungs and the line / eco step
actions were deleted: every purchase of the decision player is the v2 planner's (``decision.plan``); what stays
here is the actuation handle (:class:`Actuation`, emitting through the ``ScriptedPlayer`` helpers), the kill-order
executor (:class:`KillOrder` / :class:`SendPlanAction`), the fix / reaction / hold / collect actions the scripted
base player and the planner's enactment use, and the decision record rows. Every hold of cash is a
:class:`HoldAction` (amount, until, reason, source).

Options (§2b): a :class:`MacroAction` exposes its initiation set (:meth:`MacroAction.initiation`), its internal
policy (:meth:`MacroAction.emit`), its termination (:meth:`MacroAction.terminated`) and the verdict that licenses it
(:attr:`MacroAction.gate`, a :class:`GateRef`). The temporally extended options (a kill order, a fix need, a pending
kill, a save-for-kill hold) keep their progress in the mutable records they had (``KillOrder``, ``FixNeed``, the
``_kill_pending`` / ``_kill_hold`` dicts of the player); the action objects over them are frozen. The player writes one
row per option start and end (``SearchPlayer.option_log``) with the gate and the outcome at termination.

**Gates** (§2.4, exact: never a behaviour parameter): a :class:`SendPlanAction` carries the robust kill verdict of
the think that found it (``kill``; ``counter`` with the survive / held / race mode; a pending kill keeps its think's);
a :class:`FixAction` the report whose fix search held (``fix``) or the unheld checkpoint; a :class:`ReactionAction` is
the policy's (``react``).

**Determinism** (§2.3): everything here reads the Observation, the player's decision state and the knowledge
tables; no wall time, no randomness.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Sequence

from bloonsim.match.actions import PlaceTower, SellTower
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
# candidates and the decision record rows
# =====================================================================================================

@dataclass(slots=True)
class Candidates:
    """The macro actions a decision can choose from, by rung (None: nothing of that kind this decision). The
    save-for-kill hold and the eco reserves are listed with their amounts as of the candidate build; the arbiter
    applies them at their rung (the save-for-kill rung also drops / releases the hold: ``_save_for_kill``)."""

    reaction: ReactionAction | None = None
    fix: FixAction | None = None
    send: SendPlanAction | None = None
    kill_hold: HoldAction | None = None
    line: MacroAction | None = None
    reserves: tuple[HoldAction, ...] = ()
    eco: MacroAction | None = None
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


__all__ = ["ACTIONS", "Actuation", "Arbitration", "Candidates", "Choice", "CollectAction", "FixAction", "FixNeed",
           "GateRef", "HoldAction", "KillOrder", "MacroAction", "ReactionAction", "SendPlanAction"]
