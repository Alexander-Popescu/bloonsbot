"""SearchPlayer: the decision player. The finders decide; one spend decision buys (DESIGN.md "Design of record").

Every decision (``think_every_ticks`` of the base strategy):

1. **Observe** (Observation only, B4a): the opponent belief (:mod:`.belief`), the reaction policy's memory of the
   waves on our track (:mod:`.reactions`), the rush detector, the verdict cache.
2. **Think** (asynchronous fork rollouts on the belief state; a think launched at tick t applies at
   ``t + latency_ticks``, a rush event's at ``t + rush_latency_ticks``):

   * the *vulnerability report* (:mod:`.vulnfinder`, ``threat_period_s`` and on every rush event): the opponent's
     rush lattice against our board with our reaction policy; the armed reaction set; for what the armed set does
     not hold, the cheapest fix and when it is needed (``FixNeed.needed_by``: the failing plan's first purchase);
   * the *kill report* (:mod:`.killfinder`, ``kill_period_s``, the kill gate, rush events): the cheapest robust
     kill our cash affords now, and the *kill curve* K(C) (``kill_save_payouts``): the cheapest robust kill at our
     cash in 1 .. N payouts, forked only when nothing we afford now kills;
   * the checkpoint schedule R(t) (:mod:`.checkpoints`, ``checkpoint_reserve``).
3. **Spend** (:meth:`SearchPlayer._spend`, the one purchase path): the reaction policy's actions; the fix (bought at
   ``needed_by - fix_lead_ticks``, its money held until then); a kill order in progress (counter-rush, periodic or
   cached kill, kill pending); the save-for-kill hold (the curve's kill within N payouts while the vulnerability
   report says we survive the hold); the line's next build step (``lines.LineMixin``: the base strategy or the
   planner's line, a prior); eco sends only when no hold applies and R(t) is met. Every decision with a hold or a
   purchase is recorded in :attr:`SearchPlayer.spend_trace` with its reason. Since ``act-actions`` the spend
   decision reads *candidates -> arbiter -> emit* (:mod:`.actions`: typed, costed, gated ``MacroAction``s; the
   ``PriorityArbiter`` is the rung order above; every hold a ``HoldAction``); candidates / choices / holds go to
   :attr:`SearchPlayer.spend_records` and option starts / ends to :attr:`SearchPlayer.option_log`.

``ScriptedPlayer`` (the base class) is actuation only for this player: orders, placement spots from the opening book,
send costs, queue capacity, step bookkeeping. Its own decisions (scheduled rushes, power reflexes, the reactive-defence
alert, its eco gate) never run for the search player; :class:`ScriptedBasePlayer` keeps them for the players whose
defence *is* the base script (the best-response rusher, the planner's line under evaluation).
"""

from __future__ import annotations

import collections
import math
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.decision.actions import (Actuation, Arbitration, Candidates, Choice, CollectAction, FixAction, FixNeed,
                                       GateRef, HoldAction, KillOrder, ReactionAction, SendPlanAction)
from bloonsim.decision.config import SearchConfig
from bloonsim.decision.lines import LineMixin
from bloonsim.decision.speculate import SPEC_KIND, THINK_KINDS, Speculator
from bloonsim.decision.thinks import (KINDS, THINK_MODES, InlineRunner, ThinkContext, ThinkInput, ThinkTiming,
                                      early_defence, pool_delta, pool_snapshot, prefer_plan_step, race_kill_tick,
                                      run_curve, run_econ, run_kill, run_loop, run_query, run_threat, soft_native_error,
                                      ticket)
from bloonsim.match.actions import PlaceTower, UpgradeTower
from bloonsim.players.scripted import ScriptedPlayer, _Budget, _Pending

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo

__all__ = ["FixNeed", "KillOrder", "ScriptedBasePlayer", "SearchPlayer", "ThinkRecord"]
# ``KillOrder`` and ``FixNeed`` (the progress records of a kill order and a fix need) live in decision/actions.py since
# ``act-actions``; they are re-exported here for their users (eval/players.py, the tests).

#: [proline-eco] the ``Rush.name`` prefix of a line's scheduled eco send (``decision.prolines.full_eco_schedule``: the
#: record's eco sends replayed at the pro's tick): :meth:`SearchPlayer._fire_rush` stands it down while sends are on
#: our field or a kill order is out; every other scheduled rush keeps the scripted rule
LINE_ECO_PREFIX = "pro_eco@"
#: [overhaul v2] the wall time in the planner's head line ("<n> forks <ms> ms"): not copied to ``orders``
_WALL_MS = re.compile(r"(\d+ forks) \d+ ms")


@dataclass(frozen=True, slots=True)
class _PlanStep:
    """[overhaul v2] The enacted first step of the planner's chosen candidate, as a decision record's choice row
    (``actions.Choice.as_dict`` reads ``kind`` / ``key`` / ``gate``)."""

    label: str
    kind: str
    gate: Any = None

    @property
    def key(self) -> str:
        return self.label


@dataclass(slots=True)
class ThinkRecord:
    kind: str
    tick: int
    round: int
    forks: int
    ticks: int
    max_fork_ticks: int
    wall_s: float  # wall time of the think in the deciding process (inline: CPU of all forks; pool: latency)
    outcome: str
    cash_regime: str = ""  # the opponent cash model's regime at the think (bounds.live_regime; reports only)
    #: think_mode="deferred" only (branch live-async; None inline): the ticket and its timing
    query_id: str | None = None
    launch_tick: int | None = None
    ready_tick: int | None = None
    finish_tick: int | None = None
    late_ticks: int | None = None
    run_ms: float | None = None
    wait_ms: float | None = None
    yielded_for: str | None = None  # the waiting scan / kill kind it stopped early for (thinks.ThinkTiming)
    econ: dict[str, Any] | None = None  # kind "econ": the verdict's declog fields (ECONOMY_PLANNER §4)


class _ForkGuard:
    """The finders' executor with ``SearchPlayer._decider_forks_forbidden`` (tests): opening a fork session on the
    thread that runs the player's ``act`` raises (in deferred mode every fork belongs to the think thread)."""

    def __init__(self, inner: Any, owner: "SearchPlayer") -> None:
        self.inner = inner
        self.owner = owner

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def open(self, forker: Any) -> Any:
        ident = self.owner._act_ident
        if ident is not None and threading.get_ident() == ident:
            raise RuntimeError("a fork on the decider thread (SearchPlayer._decider_forks_forbidden)")
        return self.inner.open(forker)


@dataclass(slots=True)
class _Due:
    ready: int
    kind: str
    payload: Any


@dataclass(frozen=True, slots=True)
class _TickView:
    """The (tick, round) an option row needs when it is written outside a decision's Observation."""

    tick: int
    round: int


# ------------------------------------------------------------------------------------------------------------------
# [dec-empty-board] the empty-board buy of the threat think (behaviour key threat.empty_board)
# ------------------------------------------------------------------------------------------------------------------

def tower_damage(gd: Any, tower: str, p1: int = 0, p2: int = 0) -> tuple[frozenset[str], bool] | None:
    """(the damage types a tower at tiers ``p1``-``p2`` deals, whether it targets camo) from its resolved active
    weapons and its aircraft: every ``Damage`` task reachable (a node's ``DisabledTasks`` children skipped: the base
    Dart's terminate-explosion), ``""`` for a damage-over-time status (``DamageRate`` > 0: the Bloonchipper's shred,
    typeless). Empty: the tower pops nothing (a farm, a village, the base Glue). None: not resolvable."""
    try:
        r = gd.resolved(tower, (0,) * int(p1) + (1,) * int(p2))
    except Exception:  # noqa: BLE001 - an unknown tower or an illegal combo
        return None
    kinds: set[str] = set()

    def walk(tasks: Sequence[Any]) -> None:
        for t in tasks:
            if t.type == "Damage":
                kinds.add(str(t.params.get("DamageType", "") or ""))
            elif t.type == "StatusEffect" and float(t.params.get("DamageRate", 0) or 0) > 0:
                kinds.add("")
            off = {int(i) for i in (t.params.get("DisabledTasks") or ())}
            walk([c for i, c in enumerate(t.children) if i not in off])

    camo = False
    for rt in (r, getattr(r, "aircraft", None)):
        if rt is None:
            continue
        camo = camo or bool(rt.can_target_camo)
        for i, w in enumerate(rt.weapons):
            if w is not None and (i >= len(rt.active_slots) or rt.active_slots[i]):
                walk(w.tasks)
    return frozenset(kinds), camo


def pops(damage: tuple[frozenset[str], bool] | None, bloon: Any, camo: bool) -> bool:
    """Whether a tower of ``damage`` (:func:`tower_damage`) can pop ``bloon`` (a ``BloonDef``; ``camo``: the camo
    variant): it sees it and one of its damage types is typeless or outside the bloon's immunity. An unresolved tower
    (None) counts as popping (the rule never fires on a tower it cannot read)."""
    if damage is None:
        return True
    kinds, sees_camo = damage
    if camo and not sees_camo:
        return False
    imm = getattr(bloon, "damage_immunity", frozenset())
    return any(k == "" or k not in imm for k in kinds)


def empty_board_fix(gd: Any, inp: dict[str, Any] | None, rep: Any, fix_rep: Any, fix: Any, event: Any) -> Any:
    """[dec-empty-board] The threat think's buy when the board cannot pop the incoming bloons at all (DESIGN of the
    branch: the commit message): None, or ``(candidate, reason)``.

    Why: a broken fork stops at the break (``VulnForker``: lives below lives - tolerance - allowance), so every
    candidate that does not hold loses the same lives as no reaction (tolerance + allowance + 1) and the fix search's
    "no worse than none" rule (``fix_with_reactions``: not held and lost >= the base loss) answers no fix; with an
    empty board the round's own bloons leak too (the baseline breaks), so a tower can never look useful once a wave
    is on the track (E10 match 1: $2,400-3,400 unspent while 130 lives leaked).

    The rule (inputs frozen at prep, ``inp`` = :meth:`SearchPlayer._empty_board_inputs`): the failing plans the
    fix search was for (all failing plans when the board has no tower popping anything); the bloons they send (an
    event's field plan: the waves seen); when no tower of ours (pending placements included) pops one of them, the
    single-placement defence candidates that pop every such bloon and leave at least ``reserve`` of the cash we hold
    now (one buy per think) are ranked: the pending need's tower first, then the fix search's table (fewest lives
    lost), then the cost."""
    if inp is None or rep is None or not rep.failing or (fix is not None and fix.choice is not None):
        return None
    board = [tower_damage(gd, t, p1, p2) for t, p1, p2 in inp["board"]]
    empty = not any(d is None or d[0] for d in board)
    plans = list(rep.failing) if empty or fix_rep is None else list(fix_rep.failing)
    bloons: dict[tuple[str, bool], Any] = {}
    for v in plans:
        p = v.plan
        sends = [(so.bloonset, bool(getattr(so, "camo", False))) for so in (getattr(p, "sends", ()) or ())]
        if not sends and getattr(p, "spacing", "") == "seen" and event is not None:
            sends = [(bs, False) for bs in event.waves if bs]
        for bs, camo in sends:
            try:
                b = gd.bloons[gd.send(bs).bloon]
            except KeyError:
                continue
            bloons.setdefault((b.name, camo), b)
    uncovered = [(b, camo) for (_, camo), b in sorted(bloons.items()) if not any(pops(d, b, camo) for d in board)]
    if not uncovered:
        return None
    budget = float(inp["cash"]) - float(inp["reserve"])
    lost = {row[0]: int(row[3]) for row in (fix.table if fix is not None else ())}
    best = None
    for i, c in enumerate(inp["cands"]):
        a = c.actions[0]
        if c.cost > budget + 1e-6:
            continue
        d = tower_damage(gd, a.tower)
        if d is None or not all(pops(d, b, camo) for b, camo in uncovered):
            continue
        key = (0 if c.label == inp.get("need") else 1, lost.get(c.label, 1 << 30), float(c.cost), i)
        if best is None or key < best[0]:
            best = (key, c)
    if best is None:
        return None
    what = ",".join(f"{b.name}{'+camo' if camo else ''}" for b, camo in uncovered)
    why = f"{'empty board' if empty else 'no tower pops'} {what}, ${float(inp['cash']):.0f} held"
    return best[1], why


# ------------------------------------------------------------------------------------------------------------------
# [dec-reactions] the live player's memory of the enactor's results (enactment overhaul A5)
# ------------------------------------------------------------------------------------------------------------------

#: the knobs of :class:`EnactMemory` (behaviour keys ``enact.<name>``; these values when the behaviour has none).
#: Decisions are the player's own spend decisions (its ``think_every_ticks`` cadence; live about one a second).
ENACT_KNOBS: dict[str, float] = {
    "spot_px": 12.0,  # a failed placement's spot: no candidate within this many px of it is tried again
    # [dec-placement-water] a placement the client's ghost refused (red at the spot: the client's own can-place
    # verdict, E10 match 5): the spot and its footprint neighbourhood (this many footprint diameters, at least
    # spot_px) are bad for that tower this match; ghost_ban ghost refusals of one tower: unplaceable ban_decisions
    "ghost_spot_scale": 1.0,
    "ghost_ban": 2,
    "tower_substitute": 2,  # failed placements of one tower type: the next placement is another tower
    "tower_ban": 3,  # failed placements of one tower type: it is unplaceable for ban_decisions decisions
    "ban_decisions": 20,
    "place_streak": 3,  # failed placements in a row (any tower): no placement for pause_decisions decisions
    "pause_decisions": 20,  # then one placement is tried again (a failed try pauses again: the streak goes on)
    "send_failures": 2,  # failed sends of one set in a row: the set is skipped for ban_decisions (or until an ok)
    "repeat_failures": 2,  # failures in a row of any other identical action: skipped for ban_decisions
    "refuse_decisions": 10,  # an enactor refusal (not a game rule): skipped this long (the loop's hold)
    "rule_hold_decisions": 1,  # a game-rule refusal the State cannot re-check: skipped this long
    "unseen_ticks": 240,  # an ok placement / upgrade the State does not show this long after: a failure
    # [dec-rush] a send the game refused as locked (``send_locked``: the UI tree shows its cell disabled while the
    # State's quote says unlocked; E10 match 4: PinkGroup1 re-issued 148 times, every kill set refused): the set is
    # locked for us for this many seconds (the eco, the kill finder and the line pick among the others), then one
    # probe; each refused probe doubles the lock; an ok send clears it
    "send_locked_s": 30.0,
}

#: the game-rule refusals whose precondition the State shows (``SearchPlayer._enact_rule_ok``)
_RULE_CASH = frozenset({"insufficient_cash"})
_RULE_SEND = frozenset({"send_locked", "modifier_locked", "unknown_send"})
_RULE_POWER = frozenset({"power_not_ready", "power_locked", "power_no_uses"})
_RULE_TOWER = frozenset({"no_such_tower", "not_owner"})


def _all_free(reprs: Any) -> bool:
    """[dec-powers-2] Every action (by repr) is a power use or a tower ability (no cash); False for none."""
    xs = list(reprs)
    return bool(xs) and all(x.startswith(("ActivatePower(", "UseAbility(")) for x in xs)


def enact_key(action: Any) -> tuple[str, Any]:
    """The memory's key of an action: the tower type of a placement, (tower id, path) of an upgrade, the bloon set of a
    send, the action itself (its repr) for every other kind (an identical action)."""
    k = type(action).__name__
    if k == "PlaceTower":
        return k, action.tower
    if k == "UpgradeTower":
        return k, (int(action.tower_id), int(action.path))
    if k == "SendBloons":
        return k, action.bloonset
    return k, repr(action)


@dataclass(slots=True)
class EnactFail:
    """The failed / refused results of one :func:`enact_key` this match."""

    n: int = 0  # failed or refused (not a game rule) this match
    streak: int = 0  # of which in a row (an ok resets it)
    reason: str = ""
    tick: int = -1
    decision: int = -1


class EnactMemory:
    """[dec-reactions] What the live player learnt from the enactor's results this match (``live.enact``: ``failed``
    / ``refused`` / ``dropped``, ``ok``), so it never repeats a failed action blindly (owner: "it should never not know
    exactly what to do"). The rules (knobs :data:`ENACT_KNOBS`):

    * a placement that failed at spot S: S and every candidate within ``spot_px`` of it are not tried again for that
      tower (the next-best spot of the spot policy: book order, then the SpotPlanner, margin rule on);
    * ``tower_substitute`` failures of one tower type: the next placement is another tower (``substitute``: the
      next place step of the line, else the fix table's tower, that pops the most of the same bloons); one placement
      of another tower clears it;
    * ``tower_ban`` failures: the tower type is unplaceable for ``ban_decisions`` decisions (logged): the line skips
      its steps, the fixes leave it out;
    * ``place_streak`` failed placements in a row (any tower): no placement for ``pause_decisions`` decisions (the
      cash goes to the eco sends and the powers instead of the same click); then one placement is tried, and its
      failure pauses again (the streak goes on until a placement stands in the State);
    * ``send_failures`` failed sends of one set in a row: the set is skipped for ``ban_decisions`` decisions or until
      an ok send of it (the eco policy picks among the other unlocked sets); an enactor refusal of a set: skipped
      ``refuse_decisions`` decisions (the loop's hold);
    * an upgrade that failed: the tower is looked up in the State (gone: its steps are dropped); like every other
      action, ``repeat_failures`` failures in a row of the identical action skip it for ``ban_decisions``;
    * a refused ``unsupported`` kind is never emitted again this match;
    * a game-rule refusal (cash, locked, power not ready, ...): the action is re-issued only once the State shows its
      precondition (``SearchPlayer._enact_rule_ok``), never spammed;
    * [dec-rush] a send refused as ``send_locked`` (the game's panel shows the cell disabled; the State's quote cannot
      clear it): the set is locked for us ``send_locked_s`` seconds, doubled by each refused probe after a lock
      expired, cleared by an ok send; locked sets are shown locked in the send menu and left out of our kill lattice;
    * a ``dropped: disarmed`` result: the enactor is off, nothing more is emitted (logged once);
    * an ok placement / upgrade the State does not show ``unseen_ticks`` later, and a placement whose result never came
      (the pending timeout), count as failed placements.

    Only the live loop feeds it (``live.loop.LivePlayer``: ``SearchPlayer.enact_results``); a headless match never
    produces an enactor result, so a harness player's memory stays empty and its decisions are unchanged."""

    def __init__(self, knobs: dict[str, float] | None = None) -> None:
        self.k = dict(ENACT_KNOBS)
        self.k.update(knobs or {})
        self.live = False  # the live loop drives the player (``SearchPlayer.enact_results`` was called)
        self.decision = 0  # spend decisions so far
        self.fails: dict[tuple[str, Any], EnactFail] = {}
        self.tower_fails: dict[str, int] = {}
        self.spots: dict[str, list[tuple[float, float]]] = {}
        self.spot_r: dict[str, list[float]] = {}  # [dec-placement-water] per failed spot: its exclusion radius
        self.ghost_fails: dict[str, int] = {}  # [dec-placement-water] ghost refusals per tower this match
        #: [dec-placement-water] tower -> placement footprint (``SearchPlayer`` sets the map geometry's): a ghost
        #: refusal's neighbourhood radius
        self.footprints: dict[str, Any] = {}
        self.place_streak = 0
        self.pauses = 0
        self.paused_until = -1
        self.banned: dict[str, int] = {}  # tower -> last decision it is unplaceable on
        self.substitute: set[str] = set()
        self.blocked: dict[tuple[str, Any], int] = {}  # key -> last decision it is skipped on
        self.locked: dict[str, int] = {}  # [dec-rush] bloonset the game refused as locked -> last tick locked
        self.locked_n: dict[str, int] = {}  # [dec-rush] its refusals after an expired lock (the lock doubles)
        self.tick = -1  # the tick of the current decision (the locks are in ticks)
        self.unsupported: set[str] = set()
        self.rule: dict[tuple[str, Any], tuple[str, int, int]] = {}  # key -> (rejected, tick, decision)
        self.watch: list[tuple[Any, int, Any]] = []  # (action, tick, expected) of an ok placement / upgrade
        self.upgrade_checks: list[tuple[int, int, str]] = []
        self.stopped: str | None = None
        self.log: list[str] = []  # every rule that fired (``SearchPlayer`` copies new lines to ``orders``)
        self.stats: Counter = Counter()
        self.seen_results: set[tuple[int, int, str]] = set()  # live engine results already ingested
        #: placements failed by the pending timeout: (action, the timeout's tick); their late result is not a 2nd fail
        self.timed_out: list[tuple[Any, int]] = []
        self._dropped_noted: set[tuple[str, Any, str]] = set()

    # ---- state ----
    @property
    def active(self) -> bool:
        """Any rule can apply (a result or a timeout was recorded)."""
        return bool(self.fails or self.tower_fails or self.unsupported or self.rule or self.stopped or self.blocked
                    or self.locked)

    def _knob(self, name: str) -> int:
        return int(self.k[name])

    def is_blocked(self, key: tuple[str, Any]) -> bool:
        until = self.blocked.get(key)
        return until is not None and self.decision <= until

    def paused(self) -> bool:
        return self.decision <= self.paused_until

    def banned_now(self, tower: str) -> bool:
        until = self.banned.get(tower)
        return until is not None and self.decision <= until

    def place_blocked(self, tower: str) -> bool:
        """No placement of ``tower`` on this decision (placements paused, or the tower unplaceable)."""
        return self.paused() or self.banned_now(tower)

    def near_failed(self, tower: str, p: tuple[float, float]) -> bool:
        r0 = float(self.k["spot_px"])
        rs = self.spot_r.get(tower, ())
        return any(math.hypot(float(p[0]) - x, float(p[1]) - y) <= (rs[i] if i < len(rs) else r0)
                   for i, (x, y) in enumerate(self.spots.get(tower, ())))

    def ghost_radius(self, tower: str) -> float:
        """[dec-placement-water] The neighbourhood a ghost refusal bans: ``ghost_spot_scale`` footprint diameters
        (circle: 2 x PlacementRadius; rect: the longer side), at least ``spot_px``: a candidate inside it overlaps the
        refused footprint, so it is not "another spot" (match 5 retried 16 px away)."""
        r0 = float(self.k["spot_px"])
        fp = self.footprints.get(tower)
        if fp is None:
            return r0
        d = 2.0 * float(fp.radius) if fp.use_radius else max(float(fp.w), float(fp.h))
        return max(r0, d * float(self.k["ghost_spot_scale"]))

    def blocked_sets(self) -> set[str]:
        return {k[1] for k, until in self.blocked.items()
                if k[0] == "SendBloons" and self.decision <= until} | self.locked_sets()

    def locked_sets(self) -> set[str]:
        """[dec-rush] The sets the game refused as locked whose lock has not expired (part of :meth:`blocked_sets`;
        the kill finder's lattice leaves them out)."""
        return {s for s, until in self.locked.items() if self.tick <= until}

    def note(self, tick: int, msg: str) -> None:
        self.log.append(f"t{tick} enact: {msg}")

    def note_once(self, key: Any, tick: int, msg: str) -> None:
        if key not in self._dropped_noted:
            self._dropped_noted.add(key)
            self.note(tick, msg)

    def _block(self, key: tuple[str, Any], n: int) -> int:
        until = self.decision + int(n)
        self.blocked[key] = max(self.blocked.get(key, -1), until)
        return until

    # ---- results ----
    def record(self, r: Any, tick: int) -> None:
        """One enactor result (``live.enact.ActionResult``)."""
        a = r.action
        kind = type(a).__name__
        key = enact_key(a)
        status = str(r.status)
        reason = str(r.reason or "")
        detail = dict(getattr(r, "detail", None) or {})
        self.stats[f"{kind}:{status}"] += 1
        if status == "ok":
            if detail.get("dry_run"):
                return  # planned, no input reached the game: no evidence either way
            ticket = getattr(r, "ticket", None)
            if kind == "PlaceTower" and self.timed_out and self._late_of_timeout(r, a):
                f = self.fails.get(key)
                if f is not None:
                    f.streak = 0
                return  # failed at the pending timeout already: no State watch (a second fail) for its late ok
            self._ok(a, key, int(getattr(ticket, "tick", tick)))  # unseen_ticks count from the decision's tick
            return
        if status == "dropped":
            if reason.startswith("disarmed") and self.stopped is None:
                self.stopped = reason
                self.note(tick, f"the enactor is disarmed ({reason[:80]}): nothing more is emitted")
            return  # never attempted: not a failure of the action
        if status == "refused" and reason.startswith("unsupported"):
            if kind not in self.unsupported:
                self.unsupported.add(kind)
                self.note(tick, f"{kind} refused as unsupported: never emitted again this match")
            return
        if kind == "PlaceTower" and self.timed_out and self._late_of_timeout(r, a):
            self.note(tick, f"PlaceTower {key[1]} {status} late ({reason[:60]}): already counted as failed at the "
                            f"pending timeout, not counted again")
            return
        rejected = detail.get("rejected")
        if status == "refused" and rejected:
            self.rule[key] = (str(rejected), int(tick), self.decision)
            if kind == "SendBloons" and str(rejected) == "send_locked":
                # [dec-rush] the game's own send panel is the truth about what is unlocked: the State's quote (the
                # sim's unlock rounds) cannot clear it, so the set is locked for us for a while (eco, kill, line):
                # send_locked_s, doubled by every probe after an expired lock that the game refuses again (the
                # refusals of one burst while it is locked do not escalate)
                s = key[1]
                if self.tick <= self.locked.get(s, -1):
                    return
                n = self.locked_n[s] = self.locked_n.get(s, 0) + 1
                span = int(round(float(self.k["send_locked_s"]) * 60.0 * (2 ** (n - 1))))
                until = self.locked[s] = max(int(tick), self.tick) + span
                self.note(tick, f"send {s} refused by the game as locked (refusal {n}): locked for us until tick "
                                f"{until} (the eco, the kill finder and the line use the other sets), then one probe")
                return
            self.note(tick, f"{kind} {key[1]} refused by the game rule {rejected}: re-issued once the State shows "
                            f"its precondition")
            if kind == "PlaceTower" and str(rejected) == "invalid_placement":
                self._place_fail(a, reason, tick)
            return
        if kind == "CollectAt":
            # [e10_match11] never blocked here: the actuator bounds the hovers per pickup id (a new pickup at the
            # same spot goes at once); the block on the spot's repr held 9 spots for ~15 decisions each
            return
        f = self.fails.setdefault(key, EnactFail())
        f.n += 1
        f.streak += 1
        f.reason, f.tick, f.decision = reason, int(tick), self.decision
        if status == "refused":
            until = self._block(key, self._knob("refuse_decisions"))
            self.note(tick, f"{kind} {key[1]} refused by the enactor ({reason[:80]}): skipped until decision {until}")
        if kind == "PlaceTower":
            self._place_fail(a, reason, tick)
        elif kind == "SendBloons":
            if f.streak >= self._knob("send_failures"):
                until = self._block(key, self._knob("ban_decisions"))
                self.note(tick, f"send {a.bloonset} failed {f.streak} times ({reason[:60]}): skipped until decision "
                                f"{until} or an ok send; the eco picks among the other sets")
        else:
            if kind == "UpgradeTower":
                self.upgrade_checks.append((int(a.tower_id), int(a.path), reason))
            if f.streak >= self._knob("repeat_failures"):
                until = self._block(key, self._knob("ban_decisions"))
                self.note(tick, f"{kind} {key[1]} failed {f.streak} times in a row ({reason[:60]}): skipped until "
                                f"decision {until}")

    def _ok(self, a: Any, key: tuple[str, Any], tick: int) -> None:
        f = self.fails.get(key)
        if f is not None:
            f.streak = 0
        kind = type(a).__name__
        if kind == "PlaceTower":
            self.watch.append((a, int(tick), None))  # confirmed by the State (``check_state``)
        elif kind == "SendBloons":
            if key in self.blocked:
                del self.blocked[key]  # the enactor cleared the set
            self.locked.pop(key[1], None)  # [dec-rush] the game took it: not locked
            self.locked_n.pop(key[1], None)

    def _late_of_timeout(self, r: Any, a: Any) -> bool:
        """The result ``r`` of placement ``a`` is the late result of a placement already failed by the pending timeout
        (:meth:`place_failed`, ``timeout=True``): its ticket was issued before that timeout fired (E10 match 5 counted
        MonkeyAce (74,146) and MonkeySub (194,54) twice). The entry is used up."""
        ticket = getattr(r, "ticket", None)
        t_issue = getattr(ticket, "tick", None)
        for i, (b, t_out) in enumerate(self.timed_out):
            if (b is a or b == a) and (t_issue is None or int(t_issue) < t_out):
                del self.timed_out[i]
                return True
        return False

    def place_failed(self, a: Any, reason: str, tick: int, *, timeout: bool = False) -> None:
        """A placement failed outside a result (not in the State after an ok, no result by the pending timeout).
        ``timeout``: its result may still arrive late; that result is not counted again (:meth:`_late_of_timeout`)."""
        if timeout:
            self.timed_out.append((a, int(tick)))
        key = enact_key(a)
        f = self.fails.setdefault(key, EnactFail())
        f.n += 1
        f.streak += 1
        f.reason, f.tick, f.decision = reason, int(tick), self.decision
        self._place_fail(a, reason, tick)

    def _place_fail(self, a: Any, reason: str, tick: int) -> None:
        t = str(a.tower)
        ghost = "placement ghost is red" in reason
        r = self.ghost_radius(t) if ghost else float(self.k["spot_px"])
        self.spots.setdefault(t, []).append((float(a.x), float(a.y)))
        rs = self.spot_r.setdefault(t, [])
        rs.extend([float(self.k["spot_px"])] * (len(self.spots[t]) - 1 - len(rs)))
        rs.append(r)
        n = self.tower_fails[t] = self.tower_fails.get(t, 0) + 1
        g = self.ghost_fails[t] = self.ghost_fails.get(t, 0) + int(ghost)
        self.place_streak += 1
        what = f"PlaceTower {t} at ({float(a.x):.0f},{float(a.y):.0f}) failed ({reason[:70]}): failure {n} of {t}"
        if ghost:
            what += f" (ghost refusal {g}: no {t} within {r:.0f} px of it this match)"
        if n >= self._knob("tower_ban") or (ghost and g >= self._knob("ghost_ban")):
            until = self.banned[t] = self.decision + self._knob("ban_decisions")
            self.substitute.discard(t)
            self.note(tick, f"{what}; {t} unplaceable until decision {until}")
        elif n >= self._knob("tower_substitute"):
            self.substitute.add(t)
            self.note(tick, f"{what}; the next placement is another tower")
        else:
            self.note(tick, f"{what}; the next attempt takes another spot")
        if self.place_streak >= self._knob("place_streak"):
            self.paused_until = self.decision + self._knob("pause_decisions")
            self.pauses += 1
            self.note(tick, f"{self.place_streak} placements failed in a row: no placement until decision "
                            f"{self.paused_until} (sends and powers meanwhile)")

    def place_confirmed(self, tower: str) -> None:
        """A placement of ``tower`` stands in the State: the tower and the placement path work."""
        self.place_streak = 0
        self.tower_fails[tower] = 0
        self.substitute.discard(tower)
        f = self.fails.get(("PlaceTower", tower))
        if f is not None:
            f.streak = 0

    def take_upgrade_checks(self) -> list[tuple[int, int, str]]:
        out, self.upgrade_checks = self.upgrade_checks, []
        return out

    def check_state(self, obs: Any) -> list[Any]:
        """The ok placements against the State: a confirmed one leaves the watch list; one the State does not show
        ``unseen_ticks`` after its result is a failed placement (returned: its pending is released)."""
        if not self.watch:
            return []
        towers = tuple(getattr(getattr(obs, "my_board", None), "towers", None) or ())
        now = int(obs.tick)
        keep: list[tuple[Any, int, Any]] = []
        failed: list[Any] = []
        r = float(self.k["spot_px"])
        for a, tick, exp in self.watch:
            if any(t.type_name == a.tower and math.hypot(t.x - a.x, t.y - a.y) <= r for t in towers):
                self.place_confirmed(a.tower)
                continue
            if now - tick >= self._knob("unseen_ticks"):
                self.place_failed(a, f"ok but not in the State {now - tick} ticks later", now)
                failed.append(a)
                continue
            keep.append((a, tick, exp))
        self.watch = keep
        return failed

    def dropped(self, a: Any, why: str, tick: int) -> None:
        """An action the guard did not emit (counted; one log line per (key, why))."""
        key = enact_key(a)
        self.stats["guard:" + why.split(":")[0]] += 1
        k = (key[0], key[1], why.split(":")[0])
        if k not in self._dropped_noted:
            self._dropped_noted.add(k)
            self.note(tick, f"{key[0]} {key[1]} not emitted: {why}")

    def summary(self) -> dict[str, Any]:
        """The match's reactions (the live loop's summary block ``reactions``)."""
        return {"decisions": self.decision, "tower_fails": dict(self.tower_fails),
                "failed_spots": {t: [[round(x, 1), round(y, 1)] for x, y in v] for t, v in self.spots.items()},
                "banned": dict(self.banned), "substitute": sorted(self.substitute), "pauses": self.pauses,
                "paused_until": self.paused_until, "blocked": {f"{k[0]}:{k[1]}": v for k, v in self.blocked.items()},
                "unsupported": sorted(self.unsupported), "rule": {f"{k[0]}:{k[1]}": v[0] for k, v in self.rule.items()},
                "locked": dict(self.locked), "stopped": self.stopped, "stats": dict(self.stats), "log": list(self.log[:60])}


class SearchPlayer(LineMixin, ScriptedPlayer):
    """See the module docstring. ``SearchPlayer(SearchConfig(), gd=gd)``; call :meth:`bind_match` before the match
    starts to enable the searches (``bloonsim.decision.arena.play`` does). Unbound (no belief state for the forks)
    nothing threatens and nothing kills: the spend decision plays the line (build steps and eco).

    ``SearchConfig.planner``: the line is the map's searched line (``decision.planner.Planner``, played through
    ``lines.LineMixin``); off, the base strategy's build order and eco policy are the line. Either way it is a
    prior: the spend decision buys its next step only when no fix, kill or hold comes first. The base strategy's
    scheduled rushes are never played (kills are the kill finder's)."""

    name = "search"
    #: a fix need is due at once (no latest-safe-moment hold): :class:`ScriptedBasePlayer`
    need_at_once = False
    #: the vote size of the gate verdicts (``queries.QuerySpec.rng_samples``; DESIGN.md "Queries"): 1 = the
    #: reference fork only (today's behaviour); K > 1 = the reference plus K - 1 RNG redraws, voted. Set on the
    #: instance before the match (a ``SearchConfig`` field belongs to branch ``act-behaviour``'s config split)
    rng_samples: int = 1
    #: [proline] the spend decision fires the line's scheduled rushes (:meth:`_line_rush`): set by
    #: ``Planner.attach`` for a line installed with its rushes (``planner.install_line``; the ``line=`` player
    #: param); False (every other player): the line's rushes are dropped at attach, as before
    line_rushes: bool = False
    #: [overhaul v2] the opponent scripts' spend path (:class:`ScriptedBasePlayer`): True there only; every decision
    #: player spends through the v2 planner (:meth:`_spend_plan`)
    rung_spend: bool = False

    def __init__(self, scfg: SearchConfig | None = None, *, gd: "GameData | None" = None, executor: Any = None,
                 name: str | None = None, fork_executor: Any = None, log_sink: Any = None,
                 behaviour: Any = None) -> None:
        from bloonsim.decision.arena import strategy_config
        from bloonsim.decision.behaviour import Behaviour, apply_behaviour, behaviour_for

        scfg = scfg or SearchConfig()
        #: the versioned behaviour (decision/behaviour.py; ``SearchConfig.behaviour`` + the alias / ``b:`` overrides,
        #: or the ``Behaviour`` given by the ``Decider``): the hooks and the parameters the spend decision, the
        #: finders' orderings, the reaction prices, the eco choice and the placements read; its ``hash`` is stamped
        #: in every decision / fork record
        self.behaviour = behaviour if isinstance(behaviour, Behaviour) else behaviour_for(scfg)
        self.scfg = apply_behaviour(scfg, self.behaviour)  # the alias fields read the behaviour's values
        #: [speculate] the background speculation layer (decision/speculate.py; None when ``speculate.on`` is off)
        self.spec = Speculator.from_behaviour(self.behaviour, workers=int(self.scfg.fork_workers or 0) or 8)
        base = replace(strategy_config(self.scfg.base), rushes=(), rush_schedule=())  # no scripted rushes
        suffix = f"@{self.scfg.behaviour}" if self.scfg.behaviour != "default" else ""
        super().__init__(base, gd=gd, name=name or f"search:{self.scfg.name}{suffix}", book=self.behaviour.book())
        self.rng_samples = int(self.scfg.rng_samples)
        mode = str(self.scfg.think_mode)
        if mode not in THINK_MODES:
            raise ValueError(f"think_mode must be one of {THINK_MODES}, got {mode!r}")
        if mode == "deferred" and self.scfg.checkpoint_reserve:
            raise ValueError("checkpoint_reserve: think_mode inline only (the CHECKPOINT query would fork on the "
                             "decider thread)")
        #: think_mode="deferred" (decision/thinks.py; branch live-async): where the thinks' run stages go (None ->
        #: ``thinks.InlineRunner`` at reset; the live loop installs a ``live.thinker.ThreadRunner``)
        self.think_runner: Any = None
        #: tests: any fork opened on the thread running ``act`` raises (``_ForkGuard``)
        self._decider_forks_forbidden = False
        self._act_ident: int | None = None
        self._executor = executor
        #: the decision / fork log (decision/declog.py): a ``LogSink`` set before ``reset`` (``eval.players.Recorder``
        #: with ``EvalConfig.log_dir``, the replay tool) makes ``reset`` build the :class:`.declog.DecisionLogger`
        #: in ``log``; None = no log (the in-memory traces are kept either way: logging changes no decision)
        self.log_sink: Any = log_sink
        self.log: Any = None
        self.log_match_id: str | None = None  # ids the sink's owner knows (the harness job, a planted position)
        self.log_seed: int | None = None
        self.log_position: Any = None
        self.log_sample_every = 0
        #: extra version stamps merged into every record's ``versions`` (``decision/decider.py``: the Decider's
        #: ``hashes``: the behaviour's own hash once ``act-behaviour`` lands, ``decider_hash``); None = none
        self.log_versions: dict[str, Any] | None = None
        #: the ``Decider`` this player was built by (harness and live loop; None when constructed directly)
        self.decider: Any = None
        #: the player's notes (``_note``): ``ScriptedPlayer.log`` is the decision log on this class
        self.notes: list[str] = []
        self._act_out: tuple[Any, ...] = ()  # every action of the current act, the early-submitted ones included
        #: the kill / vulnerability finders' fork executor (None: from ``scfg.fork_workers`` at reset)
        self._forks: Any = fork_executor
        self._match: Any = None
        self._me: int | None = None
        #: a live runner's hook: called with the reaction actions of a decision as soon as the policy decided them,
        #: before the thinks run (those actions are then not returned by ``act``); None in the simulator
        self.early_submit: Any = None
        #: a live runner's deadline: ``fn() -> bool`` checked at every fork boundary of the finders' budget tests
        #: (kill finder, vulnerability finder, the fix search per candidate, the kill curve) and before each think of
        #: a decision cycle; True ends the search with the verdicts it has (true fork counts; an incomplete
        #: vulnerability report is never safe, B1). None in the simulator (decisions never depend on wall time)
        self.should_stop: Any = None
        #: [live-urgency] the urgency tag of each action of the current act (:meth:`urgency_of`): (action, tag) in
        #: emission order (the early reactions first), and the tags the urgent rungs set on their pendings
        self._urgency_out: list[tuple[Any, dict[str, Any]]] = []
        self._urgency_tags: dict[int, tuple[Any, dict[str, Any]]] = {}
        #: [live-urgency] the forecast tick of the first failing forecast of the scan's current failing run
        self._scan_fail_since: int | None = None
        self._act_t0 = 0.0
        #: the replay dataset's opponent priors (``trace.dataset_tables.OpponentPriors``) or None: the anytime loop
        #: orders the opponent's plans by ``p_rush`` when set (decision/verdicts.py)
        self.priors: Any = None
        self.line_planner: Any = None
        #: [train-followups] the behaviour's ``plans.suffix`` (train-league's re-planned lines): the Planner reads
        #: ``decision/plans/<suffix>/<map>.json`` (an absolute suffix as is) and is built even when the preset's
        #: ``planner`` is off (a behaviour naming its lines plays them); a map without a file there plays the
        #: ``fallback`` strategy's line, as without plans. Absent (every packaged behaviour): today's Planner exactly
        plans_suffix = self.behaviour.get("plans.suffix")
        if self.scfg.planner or plans_suffix:
            from bloonsim.decision.planner import Planner

            if plans_suffix:
                from bloonsim.decision.lines import PLANS_DIR

                pdir = PLANS_DIR / str(plans_suffix)
                if not pdir.is_dir():
                    raise FileNotFoundError(f"behaviour {self.behaviour.name!r}: plans.suffix {plans_suffix!r}: no "
                                            f"plans directory {pdir}")
                self.line_planner = Planner(plans_dir=str(pdir), fallback=self.scfg.base)
            else:
                self.line_planner = Planner(fallback=self.scfg.base)
        #: the spend decision's arbiter over the candidate list (decision/actions.py; the behaviour's
        #: ``arbiter.kind``; v1 ``priority``: today's seven rungs)
        self.arbiter: Any = self.behaviour.arbiter()
        #: [train-macro] the margin arbiter's trajectory sink (``train.traj.TrajectoryWriter``; self-play): None = none
        self.margin_sink: Any = None
        self._init_search_state()

    # ------------------------------------------------------------------ lifecycle
    def _init_search_state(self) -> None:
        self.model: Any = None
        #: the one reaction policy (decision/reactions.py; vuln_finder): the forks run copies of it
        self.reactions: Any = None
        #: the vulnerability finder's decision trace: one record per fork (plan, reaction set, verdict, reactions)
        self.vuln_trace: list[dict[str, Any]] = []
        self._dec_last: int | None = None
        self._dec_period = 6
        self._checkpoints: list[Any] = []  # checkpoints.Checkpoint, latest schedule (checkpoint_reserve)
        self._cp_plan: Any = None
        self._next_cp = 0
        self._due: list[_Due] = []
        self._kill: KillOrder | None = None
        #: the fix the latest vulnerability report (or checkpoint) needs, with its deadline (the spend decision)
        self._need: FixNeed | None = None
        #: a failing report found no fix: eco is held until this tick (the cash may buy a fix the next think finds)
        self._danger_until = -1
        #: the same pause when a rush event's re-check set it (sends on our field, not only an affordable plan): the
        #: eco floor stands down until this tick (``_field_danger``)
        self._danger_field_until = -1
        #: the status of the latest applied vulnerability report: "" (none yet), "safe", "unsafe", "unresolved"
        #: (B1: incomplete, neither a hold nor a break), "accept" (failing plans the early defence rule left open)
        self._threat_status = ""
        #: the save-for-kill hold (the kill curve's robust kill within ``kill_save_payouts`` payouts) or None
        self._kill_hold: dict[str, Any] | None = None
        #: the kill curve K(C) of every computation: tick, round, cash, income, per level (payouts, cash, cheapest
        #: plan cost not affordable before, verdict) and the cheapest robust kill found (reports, FEATURE_QUEUE §3)
        self.kill_curve: list[dict[str, Any]] = []
        #: the spend decision's record of every decision that held cash or bought something (tick, round, cash,
        #: what was bought, what was held and why; capped at ``spend_trace_max``)
        self.spend_trace: list[dict[str, Any]] = []
        #: the spend decision as candidates / choices / holds (decision/actions.py; ``DecisionRecord.candidates`` /
        #: ``choices`` rows of the decision log, scoping §2.5): one record per decision that bought or held, capped
        #: at ``spend_trace_max``; :attr:`last_arbitration` is the latest decision's full objects
        self.spend_records: list[dict[str, Any]] = []
        self.last_arbitration: Arbitration | None = None
        self.last_candidates: Candidates | None = None
        #: options (ALPHAGO §2b): one row per option start and end (a kill order, a fix need, a pending kill, a
        #: save-for-kill hold) with the gating verdict and the outcome at termination; capped at ``spend_trace_max``
        self.option_log: list[dict[str, Any]] = []
        #: the decision log's uncapped copies (``declog.DecisionLogger._decision`` reads and drains them; branch
        #: ``act-candidates``): the latest decision's candidate / choice / hold rows with its tick, and the option
        #: rows written since the last decision record
        self._arb_rec: dict[str, Any] | None = None
        self._option_pending: list[dict[str, Any]] = []
        self._next_threat = 0
        self._next_kill = 0
        self._kill_last: Any = None  # [dec-rush] the latest applied kill think result (the kill scan's row)
        #: [E10 match 11] a kill dropped for "$N spent since the think": relaunched at once (_drop_kill, _kill_step)
        self._kill_relaunch: dict[str, Any] | None = None
        self._think_tick: int | None = None  # the tick of the last _think (its cycle budget is this decision's)
        self._kill_scan_row: dict[str, Any] | None = None
        self._threat_busy = False
        self._kill_busy = False
        self._kill_sig: tuple | None = None
        self._threat_sig: tuple | None = None
        self._threat_safe = False
        #: [T6] threats.ThreatReserve: cash eco may not take (actions.threat_reserve_held); behaviour key threat.reserve
        self.threat_reserve: Any = None
        self._threat_skips = 0
        self._kill_hot = False  # the last kill think found a robust or fragile kill (fork_priority "auto")
        self._cycle: Any = None  # forkpool.CycleBudget of the current decision cycle
        #: (tick, ((think, forks, ticks), ...)) per decision cycle that ran a finder think, in spending order
        self.cycle_log: list[tuple[int, tuple[tuple[str, int, int], ...]]] = []
        self.thinks: list[ThinkRecord] = []
        #: one light record per query the think group ran (``queries.QueryResult.note`` plus tick and round: kind,
        #: forks, ticks, wall ms, complete, deadline, applies_at, answer summary, vote); capped at ``kill_trace_max``
        self.queries: list[dict[str, Any]] = []
        self.orders: list[str] = []
        #: the kill finder's decision trace: one record per evaluated plan (``killfinder.PlanVerdict.as_dict``
        #: plus the think's tick, round, cash and verdict); training data
        self.kill_trace: list[dict[str, Any]] = []
        #: wall seconds of every act() call (reflex + any think launched in it)
        self.act_wall: list[float] = []
        #: rush events (DESIGN.md "Rush events and reaction cadence"): the detector, one record per event (the
        #: event, the opponent cash bound before / after the wave and at the kill think, the reaction / verdict ticks
        #: and the thinks' wall time: latency reporting only, never read by a decision)
        self.rush: Any = None
        self.rush_events: list[dict[str, Any]] = []
        self._pre_wave: tuple[int, float, int] | None = None  # (tick, opp cash bound, payouts due) before a new wave
        #: reactions.IntervalHeads (M6: waves of unknown first tick, an interval spawn modifier; made at the first act)
        #: and this act's ``own_field_sends`` read through it (the ``_pre_wave`` snapshot, the margin state features)
        self._heads: Any = None
        self.field_sends: tuple | None = None
        self._event_rec: dict[str, Any] | None = None  # the record of the event being thought about
        self._last_baseline_lost = 0  # natural leaks of the last periodic vulnerability think's baseline
        #: (its tick, its leaks (ticks after it, lives lost so far)): the event re-check's per-plan allowance (M1)
        self._last_baseline: tuple[int, tuple[tuple[int, int], ...]] | None = None
        #: the field verdict of the latest event re-check: (event tick, held, tick it applied, worst lives left)
        self._field_verdict: tuple[int, bool, int, int] | None = None
        #: a kill found by an event's kill think, waiting for the defence verdict (counter-rush)
        self._counter: dict[str, Any] | None = None
        self._accept_last: tuple[int, str] | None = None
        #: (tick, action) of this decision's reaction actions not yet handed to the match (simulator path; the early
        #: path has them pending in the match): stamped into every belief state of the decision (I2)
        self._react_now: tuple[tuple[int, Any], ...] = ()
        #: purchase cost of this decision's reaction actions (I3: the kill think's cash leaves it out)
        self._react_spend = 0.0
        #: act-fast: consumer -> (the ``_react_now`` it was built with, belief state) during one ``act`` (None outside)
        self._belief_memo: dict[str, tuple[Any, Any]] | None = None
        #: act-fast: the signature parts of the current Observation (:meth:`_obs_keys`), keyed on it
        self._obs_keys_memo: dict[str, Any] | None = None
        #: (tick, cost, kind) of every purchase issued (the last 30 s): the cash a kill think's funding lost by the
        #: time its order is created (I3)
        self._spend_log: list[tuple[int, float, str]] = []
        #: the verdict cache and the anytime loop (``SearchConfig.verdict_cache``; decision/verdicts.py)
        self.verdicts: Any = None
        self._vc_lists: dict[str, tuple[tuple, list[Any]]] = {}  # kind -> (list signature, plans in loop order)
        #: the kill gate (``kill_gate`` "cheapest": killfinder.KillGate), the pending kill waiting for one payout
        #: (``kill_pending_reserve``) and the per-match counts of due kill thinks run / skipped (by reason)
        self._kill_gate: Any = None
        self._kill_pending: dict[str, Any] | None = None
        #: [T4] round -> the kill plans whose burst the executor cancelled this round (never re-sent that round)
        self._kill_cancelled: dict[int, set[str]] = {}
        self.kill_gate_stats: dict[str, Any] = {"due": 0, "ran": 0, "ran_event": 0, "ran_sell": 0, "skipped": {},
                                                "found": 0, "sent": 0, "sent_sell": 0, "pending": 0,
                                                "pending_sent": 0, "pending_dropped": 0}
        #: the spending rules of DIAG_BR fixes 5 / 6 (DESIGN.md "Early defence rule", "Counter-rush race"): threat
        #: thinks under the early rule, failing plans it skipped, thinks whose every failing plan it skipped (no fix,
        #: no eco pause), fixes switched to a held base-plan step; race checks run, races won (verified), lost,
        #: unresolved, race kills sent, race re-forks
        self.spend_stats: dict[str, int] = {"early_thinks": 0, "early_skipped_plans": 0, "early_no_fix": 0,
                                            "early_plan_step": 0, "race_checks": 0, "race_won": 0, "race_lost": 0,
                                            "race_unresolved": 0, "race_sent": 0, "race_forks": 0,
                                            # the spend decision: fix needs (new, held decisions, bought, dropped as
                                            # no longer needed, expired), save-for-kill holds (curve thinks and
                                            # their forks, holds, held decisions, released to a kill think,
                                            # dropped), decisions whose eco was held (by reason)
                                            "fix_needs": 0, "fix_held": 0, "fix_bought": 0, "fix_dropped": 0,
                                            "fix_expired": 0, "curve_thinks": 0, "curve_forks": 0, "kill_holds": 0,
                                            "kill_held": 0, "kill_released": 0, "kill_hold_dropped": 0,
                                            "eco_held_fix": 0, "eco_held_kill": 0, "eco_held_danger": 0,
                                            "eco_held_response": 0, "eco_held_order": 0}
        # "eco_above_fix" / "eco_above_danger" (behaviour keys eco.above_fix_hold / eco.in_danger: decisions whose
        # eco ran above a fix hold / in a danger pause) are added by PriorityArbiter._margin on first use, so a
        # behaviour without the keys keeps the spend_stats of the digest fixtures (actions_digests.json, declog);
        # likewise "eco_floor_<why>" / "eco_floor_off_field" / "eco_floor_off_order" (behaviour key eco.floor)
        self._early_logged: set[tuple[int, str]] = set()  # (round, plan key): an early skip logged once per round
        #: think_mode="deferred" (branch live-async): the submitted thinks not finished yet (query id -> (ticket,
        #: input, finish)), the first act at or after their ready tick that missed them (late_ticks), this act's
        #: launched / finished-or-cancelled tickets (the live loop's latency row), every cancelled ticket (the log)
        self._think_pending: dict[str, tuple[Any, Any, Any]] = {}
        self._think_first_due: dict[str, int] = {}
        self.act_launched: list[Any] = []
        self.act_finished: list[tuple[Any, Any, dict[str, Any]]] = []
        self.think_cancelled: list[Any] = []
        self._loop_ft: tuple[int, int] = (0, 0)  # the anytime loop's (forks, ticks) finished in this act
        #: [dec-native-guard] refused native specs (docs/decision/DESIGN.md "Refused native specs"): per think kind,
        #: the thinks not launched because their belief holds a tower spec or a pending upgrade the C++ engine
        #: refuses (``unsupported``: no fork, no budget, the previous verdict kept) and the thinks lost to a fork's
        #: refused spec / UpgradeTower (soft errors: the act goes on); the reasons logged (once per distinct reason
        #: per match); the act's check per belief object
        self.think_unsupported: dict[str, int] = {}
        self.think_soft_errors: dict[str, int] = {}
        self._native_logged: set[tuple[str, str]] = set()
        self._native_memo: dict[int, tuple[Any, Any]] = {}
        self._checked_belief: Any = None  # _vuln_think -> _prep_threat: the belief it checked
        #: [train-macro] the latest applied vulnerability report (the GATE query's plans and armed set), the gate
        #: verdicts of its report period (option key, report tick, our board), the calendar round of the last
        #: ``threat_schedule="checkpoints"`` think
        self._last_vuln_report: Any = None
        self._gate_cache: dict[tuple, Any] = {}
        self._threat_cp_round: int | None = None
        #: [train-optype-hooks] the opponent-type posterior (behaviour ``optype.enabled``: ``optype.TypePosterior``,
        #: updated once per threat think), its per-match ``TypeTracker`` (every observation) and the kill grant of
        #: the latest typed kill think; None = off, every consumer is today's (plan §3.5)
        self.optype: Any = None
        self._optype_tracker: Any = None
        self._optype_grant: dict[str, Any] | None = None
        #: [proline] the sends the line's scheduled rushes issued (:meth:`_line_rush`)
        self.line_rush_sends = 0
        #: [dec-reactions] the enactor's results this match (:class:`EnactMemory`; fed by :meth:`enact_results`, the
        #: live loop only), the results not applied yet, the log lines already copied to ``orders``, the tower ->
        #: bloons it pops table of the substitutes
        self.enact = EnactMemory(self._enact_knobs())
        self._enact_inbox: list[Any] = []
        self._enact_logged = 0
        self._pop_sets: dict[str, frozenset] = {}
        #: [dec-defence] the field survival scan (behaviour ``scan.on``; :meth:`_scan_step`): the latest no-purchase
        #: forecast (``vulnfinder.FieldScan``) and its signature, the purchase search in flight, the signature of the
        #: last search (with the cash it could spend), every decision's scan line (tick, text)
        self._scan: Any = None
        self._scan_sig: tuple | None = None
        self._scan_busy = False
        self._scan_search_sig: tuple | None = None
        self._scan_last: Any = None  # the latest finished search (``vulnfinder.FieldScan`` with its table)
        self._scan_acts: set[str] = set()  # the actions of the scan's latest choice (repr): waited for once issued
        self.scan_log: list[tuple[int, str]] = []
        #: the economy planner (behaviour ``econ.on``; :meth:`_econ_step`, docs/decision/ECONOMY_PLANNER_2026-11-05.md):
        #: the latest verdict (``econ.EconVerdict``, ``sig`` = its position key), the key of the last launch, the tick
        #: of the last launch, the tick the rung bought the verdict's move (its reserve is then released)
        self._econ: Any = None
        self._econ_key: Any = None
        self._econ_launched: int | None = None
        self._econ_bought: int | None = None
        #: [overhaul v2] the planner (decision/plan/planner.py: its evaluation cache, the remembered plan, the
        #: decision seq of the plan tokens), the latest Decision, the next planning tick (``plan.decision_period_ticks``)
        #: and the SellTower actions issued in the last ``churn`` window (tick, type, x, y: invariant b)
        from bloonsim.decision.plan.planner import Planner as PlanV2

        self._planner = PlanV2()
        self.last_decision: Any = None
        self._next_plan = 0
        self._recent_sales: collections.deque = collections.deque()

    @property
    def _plan_v2(self) -> bool:
        """[overhaul v2] The spend decision is the planner's (every decision player); False only for the opponent
        scripts' :class:`ScriptedBasePlayer` (``rung_spend``), whose script is its own spend path."""
        return not self.rung_spend

    def _enact_knobs(self) -> dict[str, float]:
        b = getattr(self, "behaviour", None)
        out: dict[str, float] = {}
        for k in ENACT_KNOBS:
            v = b.get(f"enact.{k}") if b is not None else None
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[k] = float(v)
        return out

    def bind_match(self, match: Any, index: int) -> None:
        """Privileged handle (B4a): passed only to :func:`.belief.belief_from_match` (the scrubbed fork state) and
        :func:`.belief.audit_from_match` (diagnostics); no other code under ``bloonsim/decision/`` reads it
        (tests/decision/test_decision.py runs a headless match with a guarded handle). Everything a decision reads
        comes from the Observation (lives, powers, the waves on our track: ``own_field_sends``)."""
        self._match = match
        self._me = index

    def reset(self, info: "MatchInfo") -> None:
        if self.line_planner is not None:  # the line decides the build order: attach it before the step state
            self.line_planner.attach(self, info.map_name, rushes=False)
        super().reset(info)
        from bloonsim.decision.executor import InlineExecutor
        from bloonsim.decision.opponent import OpponentModel

        self._init_search_state()
        #: [dec-farm-2] line place steps issued and not bound yet: ref -> (step, PlaceTower, issue tick); and the tick
        #: each own tower id was first seen (:meth:`_bind_placed`)
        self._place_track: dict[str, tuple[int, Any, int]] = {}
        self._tower_seen: dict[int, int] = {}
        #: [E10 match 16] farm #1 first: the per-tick predicate's cache, the tick farm #1 was bought, the fix needs a
        #: trusted lethal forecast set (label -> lethal), the threat-reserve lines logged ((label, round))
        self._farm1_wanted_at = None
        self._farm1_bought = None
        self._fix_lethal: dict[str, bool] = {}
        self._farm1_reserve_noted: set[tuple[str, int]] = set()
        if hasattr(self.arbiter, "reset"):  # [train-macro] the margin arbiter's running option
            self.arbiter.reset()
        if self.think_runner is None or isinstance(self.think_runner, InlineRunner):
            self.think_runner = InlineRunner(deferred=self._deferred)
        else:  # a live runner kept across matches: nothing of the last match is applied
            self.think_runner.cancel(set(KINDS) | {SPEC_KIND})
        if self.spec is not None:  # [speculate] nothing of the last match is cached or in flight
            self.spec = Speculator.from_behaviour(self.behaviour, workers=self.spec.workers)
        self._spec_scan = None
        self._spec_threat = None
        self._spec_kf = None
        #: [kill.observed_profile] his answers to our rushes this match (opponent.ResponseProfile, fed every
        #: Observation in _act); its kw goes to the kill finder through _defender_model. None: knob off
        from bloonsim.decision.opponent import ResponseProfile

        knob = self.behaviour.get("kill.observed_profile", None)  # a scalar knob (True); a dict is flattened
        if knob is None and hasattr(self.behaviour, "block"):
            knob = self.behaviour.block("kill.observed_profile") or None
        self._obs_profile = None
        if knob:
            from bloonsim.decision.reactions import power_policy

            # the reaction classifier's own eco-stream cap: our eco stream is no rush window (he was not tested)
            cap = float(power_policy(self.behaviour).get("eco_stream_max_rbe", 0.0) or 0.0)
            self._obs_profile = ResponseProfile.from_knob(info.player, knob, gd=self._gd_(), eco_max_rbe=cap)
        self._obs_profile_shown: tuple[str, ...] | None = None  # the shown kinds of the last rule line
        if self._executor is None:
            self._executor = InlineExecutor()
        gd = self._gd_()
        self.log = None
        if self.log_sink is not None:
            from bloonsim.decision.declog import DecisionLogger

            self.log = DecisionLogger(self.log_sink, self.scfg, priors=self.priors, match_id=self.log_match_id,
                                      seed=self.log_seed, position=self.log_position,
                                      sample_every=self.log_sample_every, gd=gd, behaviour=self.behaviour)
            if self.log_versions:
                self.log.versions.update(self.log_versions)
            self.log.begin(info, self)
        if self._forks is None:  # the finders' fork executor (decision/forkpool.py): in-process or the shared pool
            from bloonsim.decision.forkpool import executor_for

            self._forks = executor_for(self.scfg.fork_workers, gd, lookahead=self.scfg.fork_lookahead or None)
        if self.scfg.belief == "interval":
            from bloonsim.decision.belief import OpponentBelief

            self.model = OpponentBelief(gd, info.player, map_name=info.map_name, map_side=info.my_map_side)
        else:
            self.model = OpponentModel(gd, info.player)
        post = self.behaviour.hooks.optype(info.map_name)  # [train-optype-hooks] None unless optype.enabled
        if post is not None and self.scfg.belief == "interval":
            from bloonsim.decision.optype import TypeTracker

            self.optype = post
            self._optype_tracker = TypeTracker(info.player)
        self.reactions = self._make_reaction_policy(info.player) if self.scfg.vuln_finder else None
        if self.scfg.rush_trigger != "off":
            from bloonsim.decision.reactions import RushDetector

            self.rush = RushDetector(gd, mode=self.scfg.rush_trigger, min_cost=self.scfg.rush_min_cost,
                                     income_mult=self.scfg.rush_income_mult, gap_ticks=self.scfg.rush_gap_ticks)
        if self.scfg.verdict_cache:
            from bloonsim.decision.verdicts import Buckets, VerdictCache

            self.verdicts = VerdictCache(gd, buckets=Buckets.from_config(self.scfg),
                                         latency=self.scfg.tick_latency_ticks,
                                         wave_min_rbe=self.scfg.verdict_wave_min_rbe)

    def _gd_(self) -> "GameData":
        if self._gd is None:
            from bloonsim.data.gamedata import load_game_data

            self._gd = load_game_data()
        return self._gd

    def _note(self, msg: str) -> None:
        """``ScriptedPlayer._note`` appends to ``self.log``, which is the decision log (or None) on this class since
        ``act-log``; the notes go to :attr:`notes`."""
        if len(self.notes) < 500:
            self.notes.append(msg)

    @property
    def searching(self) -> bool:
        return self._match is not None and (self.scfg.defence or self.scfg.attack)

    @property
    def _deferred(self) -> bool:
        """``SearchConfig.think_mode == "deferred"`` (decision/thinks.py)."""
        return self.scfg.think_mode == "deferred"

    # ------------------------------------------------------------------ main entry
    def _stopped(self) -> bool:
        """The live deadline (:attr:`should_stop`) has passed."""
        return self.should_stop is not None and bool(self.should_stop())

    def warm_up(self, obs: "Observation") -> None:
        """Before the match clock starts (a live runner, after ``reset``): build what the first decision would build
        lazily (game data, the spot planner's coverage tables for every loadout tower the fix candidates place, the
        first build steps' spots, :func:`rushes.warm_caches` on the match state, our rush lattice on the belief state
        when a match view is bound), so the first decision's latency is not spent on caches. Exact caches only: no
        think, no fork, no order, no belief update; the decision state (timers, reports, orders) is left as it was.

        Branch ``live-warm`` (G3 plan §3.8) adds what the first threat think builds: the spot planner's mask-valid
        and score tables for every loadout tower and every place step's spot policy; on the ``vuln`` belief the
        opponent's cash projection and threat lattice exactly as ``_prep_threat`` asks for them (CASH_PROJECTION,
        LATTICE ``opponent=True``: the send catalogue, the lattice's static part), our defence candidates and our
        reaction catalogue for them (``reactions.reaction_catalogue_cached``). The queries run through
        ``thinks.run_query`` without an executor (no fork; no light note), ``_defence_candidates`` sees the build
        refs resolved on ``obs`` as the first act's ``_ingest`` resolves them, and the step state it reads
        (``_refs``, ``_dead_refs``, ``notes``) and the decision log's noted base hash are put back afterwards."""
        from bloonsim.decision.rushes import lattice_for_state, warm_caches

        gd = self._gd_()
        planner = self.planner
        if planner is not None:
            if self.knowledge is not None and self.info is not None:
                planner.min_dist()
                for tower in self._new_tower_types():
                    planner.valid(tower)  # the mask-valid table of choose (``_defence_candidates`` step 3)
                    planner.coverage(self.knowledge.tower_range.get(tower, 0.0), "coverage")
                for s in self.cfg.build:  # every place step's (tower, spot policy) tables of ``_choose_spot``
                    if s.kind == "place":
                        planner.valid(s.tower)
                        planner.score(s.spot, self.knowledge.tower_range.get(s.tower, 0.0))
            for s in self.cfg.build[:4]:
                if s.kind == "place":
                    self._choose_spot(obs, s)
        if self._match is not None and getattr(self._match, "state", None) is not None and self.model is not None:
            log = self.log
            base_hash = getattr(log, "_base_hash", None)
            try:
                belief = self._belief("kill")  # the scrubbed belief state (B4a: never the match's own state)
                warm_caches(belief, gd)
                lattice_for_state(belief, obs.player, gd, **self._own_lattice_kw(dict(
                    cash=float(obs.me.cash or 0.0), income=float(obs.me.income or 0.0),
                    spacing_options=self.scfg.kill_finder_spacings, horizon_s=self.scfg.kill_horizon_s,
                    max_pairs=self.scfg.kill_finder_pairs, prior=self.behaviour.plan_prior))
                ).plans(self.scfg.kill_finder_plans)
                if self.scfg.defence and self.scfg.vuln_finder:
                    from bloonsim.decision.bounds import boost_mode
                    from bloonsim.decision.reactions import reaction_catalogue_cached
                    from bloonsim.decision.thinks import ThinkContext, run_query

                    cfg = self.scfg
                    me = obs.player
                    vb = self._belief()  # the threat think's belief (consumer "vuln")
                    ctx = ThinkContext(gd=gd, behaviour=self.behaviour, forks=None,
                                       rng_samples=int(self.rng_samples))
                    cp = run_query(ctx, "CASH_PROJECTION", vb, dict(model=self.model, cfg=cfg),
                                   tick=obs.tick).answer
                    run_query(ctx, "LATTICE", vb, dict(
                        opponent=True, me=me, cash=cp.cash, income=cp.income_hi, belief=self.model,
                        spacing_options=cfg.vuln_spacings, max_plans=cfg.vuln_plans, max_variants=cfg.vuln_variants,
                        max_pairs=cfg.vuln_pairs, horizon_s=cfg.threat_horizon_s, boost=boost_mode(cfg),
                        minimal=True, cheap=int(self.behaviour.get("lattice_policy.cheap_kills", 4)),
                        **self._boost_variants_kw()),
                        tick=obs.tick)
                    refs, dead, notes = dict(self._refs), dict(self._dead_refs), list(self.notes)
                    try:
                        self._resolve_refs(obs)  # as the first act's _ingest: the plan steps already standing
                        cands = self._defence_candidates(obs, vb)
                    finally:
                        self._refs.clear()
                        self._refs.update(refs)
                        self._dead_refs.clear()
                        self._dead_refs.update(dead)
                        self.notes[:] = notes
                    if self.reactions is not None:
                        reaction_catalogue_cached(vb, gd, me, self.reactions.cfg, candidates=cands)
            except Exception as e:  # noqa: BLE001 - a cache warm-up never stops the match
                self._note(f"warm_up: {type(e).__name__}: {e}")
            finally:
                if log is not None:
                    log._base_hash = base_hash  # the warm-up's beliefs are not the next fork rows' base

    def act(self, obs: "Observation", urgent: bool = False) -> Sequence["Action"]:
        """One decision. ``urgent`` (a live runner on a frame with a new opponent send): decide on this frame
        whatever the decision cadence says (the rush detector then makes it an event decision)."""
        if urgent:
            self._next_think = min(int(self._next_think), int(obs.tick))
        t0 = self._act_t0 = time.perf_counter()
        self._act_out = ()
        self._urgency_out = []  # [live-urgency] this act's tags (urgency_of)
        self._urgency_tags = {}
        self._belief_memo = {}  # one belief per consumer for this decision (``_belief``; act-fast)
        self._native_memo = {}  # the native check per belief of this decision (``_native_refusal``)
        self._checked_belief = None
        self.act_launched = []
        self.act_finished = []
        self._act_ident = threading.get_ident()
        try:
            out = self._act(obs)
        finally:
            self._belief_memo = None
            self._act_ident = None
        dt = time.perf_counter() - t0
        if dt > 0.0 or out:
            self.act_wall.append(dt)
        rec = self._event_rec
        if rec is not None and rec["tick"] == obs.tick:
            rec["act_wall_ms"] = round(dt * 1000.0, 2)  # reporting only
        if self.log is not None:
            # the decision record (declog.py); reads state, changes nothing. It describes the decision's actions,
            # the reactions a live runner already took through ``early_submit`` included (the same record on the
            # harness and the live path: decision/decider.py)
            self.log.decision(self, obs, self._act_out or out, dt)
        return out

    # ------------------------------------------------------------------ [live-urgency] the urgency tag
    def urgency_of(self, action: Any) -> dict[str, Any] | None:
        """[live-urgency] The urgency tag of ``action`` (this very object) as the latest act emitted it (the early
        reactions included), None for an action it did not emit. ``urgency``: "routine" | "urgent"; ``why``: what
        emitted it (``react``, ``fix:<source>``, ``kill``, else the pending's kind: ``place``, ``upgrade``, ``send``,
        ``power``, ``collect`` ...). An urgent tag has ``trigger_tick`` (the rush's first spawn on our field; the
        scan's first failing forecast; the kill think's robust verdict; a threat need's due tick) and ``rush_class``
        (the family of the pros' reaction table, ``screen.actuator.HumanGaps.reaction``; None: the pooled table).

        Routine: line steps, eco sends, collects, Eco Boost, the line's scheduled rushes, a checkpoint need's reserve
        purchase. Urgent: a fix need (threat, event, scan; the empty-board buy is one), a reaction, a kill order (a
        kill burst's later inputs keep their scheduled gaps, ``live.enact.burst_gaps``; its first goes on this tag).
        The executor paces an urgent order from its trigger, not from the previous order (``screen.actuator``
        module docstring)."""
        for a, tag in reversed(self._urgency_out):
            if a is action:
                return dict(tag)
        return None

    @staticmethod
    def _urgent(why: str, trigger_tick: int, rush_class: str | None) -> dict[str, Any]:
        return {"urgency": "urgent", "why": why, "trigger_tick": int(trigger_tick), "rush_class": rush_class}

    def _urgency_rush(self, obs: "Observation", *, fired: bool = False) -> tuple[int, str | None] | None:
        """The opponent's wave cluster on our field (the rush detector's current cluster, its last wave spawning
        within ``react_window_s`` of now): (its first spawn tick, its rush family: ``dataset_tables.family_of`` of the
        bloon that cost most, as the pro tables class a rush). ``fired``: only a cluster that made a rush event."""
        det = self.rush
        c = list(getattr(det, "cluster", None) or ()) if det is not None else []
        if not c or (fired and not float(getattr(det, "fired_cost", 0.0) or 0.0) > 0.0):
            return None
        now = int(obs.tick)
        span = int(round(float(self.scfg.react_window_s) / self._dt()))
        if now > int(c[-1][1]) + span:
            return None
        by: dict[str, float] = {}
        for entry in c:
            name = str(entry[2])
            if self.reactions is not None:
                b = self.reactions.bloon_of(name)
            else:
                try:
                    b = str(self._gd_().send(name).bloon)
                except KeyError:
                    b = ""
            if b:
                by[b] = by.get(b, 0.0) + max(float(entry[3] or 0.0), 1e-6)
        cls = None
        if by:
            from bloonsim.trace.dataset_tables import family_of

            cls = family_of(max(by, key=lambda k: by[k]))
        return int(c[0][0]), cls

    def _urgency_tag(self, obs: "Observation", why: str) -> dict[str, Any]:
        """A reaction's tag (``why`` "react"): urgent from the first spawn of the waves on our field (now when the
        detector holds none)."""
        rush = self._urgency_rush(obs)
        now = int(obs.tick)
        return self._urgent(why, min(now, rush[0]) if rush is not None else now, rush[1] if rush else None)

    def _need_urgency(self, obs: "Observation", need: FixNeed) -> dict[str, Any]:
        """A fix need's tag: a checkpoint's purchase is routine (a reserve bought at its deadline); a scan need is
        urgent from the scan's first failing forecast; a threat / event need (the empty-board buy included) from its
        due tick (``needed_by - fix_lead_ticks``: the latest safe moment), or the first spawn of the rush on our
        field when one made a rush event."""
        src = str(need.source)
        if src == "checkpoint":
            return {"urgency": "routine", "why": "fix:checkpoint"}
        now = int(obs.tick)
        rush = self._urgency_rush(obs, fired=True)
        if src == "scan":
            trig = self._scan_fail_since if self._scan_fail_since is not None else int(need.created)
        else:
            trig = int(need.needed_by) - int(self.scfg.fix_lead_ticks)
            if rush is not None:
                trig = min(trig, rush[0])
        tag = self._urgent(f"fix:{src}", min(now, int(trig)), rush[1] if rush is not None else None)
        tag["deadline_tick"] = int(need.needed_by)  # [live-deadline] caps the executor's reaction sample
        return tag

    def _kill_urgency(self, obs: "Observation", k: KillOrder) -> dict[str, Any]:
        """A kill order's tag: urgent from the kill think's robust verdict (the gate's ``kill@t<tick>``), else the
        order's creation."""
        trig = int(k.created)
        qid = str(getattr(k.gate, "query_id", "") or "")
        if "@t" in qid:
            try:
                trig = int(qid.rsplit("@t", 1)[1])
            except ValueError:
                pass
        return self._urgent(f"kill:{k.source}", min(int(obs.tick), trig), None)

    def _urgency_mark(self, out: Sequence[_Pending], n0: int, tag: dict[str, Any]) -> None:
        """Tag the pendings ``out[n0:]`` (an urgent rung's emission; the first tag of a pending stays)."""
        for q in out[n0:]:
            self._urgency_tags.setdefault(id(q), (q, tag))

    def _react_tags(self, react: Sequence[Any], rt: dict[str, Any]) -> list[tuple[Any, dict[str, Any]]]:
        """[react-scan-first] The reaction's actions with their tags: the scan's holding purchase the policy issued
        first (``pol.issued_fix``, matched by action, each copy once) is tagged ``fix:scan`` with the scan need's
        deadline (``pol.scan_hold_deadline``), the rest ``rt`` (``react``)."""
        pol = self.reactions
        left: dict[str, int] = {}
        for a in (tuple(getattr(pol, "issued_fix", ()) or ()) if pol is not None else ()):
            left[repr(a)] = left.get(repr(a), 0) + 1
        if not left:
            return [(a, rt) for a in react]
        dl = getattr(pol, "scan_hold_deadline", None)
        ft = dict(rt, why="fix:scan")
        if dl is not None:
            ft["deadline_tick"] = int(dl)
        out = []
        for a in react:
            k = repr(a)
            if left.get(k, 0) > 0:
                left[k] -= 1
                out.append((a, ft))
            else:
                out.append((a, rt))
        return out

    def _urgency_emit(self, obs: "Observation", out: Sequence[_Pending]) -> None:
        """This act's tags of ``out`` (after the guard): the urgent rungs' tags, a reaction's (kind ``react``), else
        routine (the pending's kind)."""
        react: dict[str, Any] | None = None
        for p in out:
            m = self._urgency_tags.get(id(p))
            if m is not None and m[0] is p:
                tag = m[1]
            elif p.kind == "react":
                if react is None:
                    react = self._urgency_tag(obs, "react")
                tag = react
            else:
                tag = {"urgency": "routine", "why": str(p.kind)}
            self._urgency_out.append((p.action, tag))

    def _act(self, obs: "Observation") -> Sequence["Action"]:
        if self.info is None:
            raise RuntimeError("SearchPlayer.act called before reset")
        self._ingest(obs)
        self._enact_apply(obs)  # [dec-reactions] the enactor's results since the last act (live only)
        self._power_step(obs)  # [dec-powers] both sides' powers: the global lock, the change lines
        if self._heads is None:
            from bloonsim.decision.reactions import IntervalHeads

            self._heads = IntervalHeads(self._gd_())
        self.field_sends = self._heads.entries(obs)  # a head of unknown first tick (M6): new once, tick estimated
        if (self.rush is not None and self.model is not None and self._pre_wave is None
                and any(e[5] for e in self.field_sends)):
            # the opponent's cash bound before the belief sees the new wave (rush-event record: reporting and tests)
            pay = getattr(self.model, "_payouts_between", None)
            self._pre_wave = (int(obs.tick), self._opp_cash_hi(),
                              int(pay(int(self.model.last_tick), int(obs.tick))) if pay is not None else -1)
        if self.model is not None:
            self.model.update(obs)
            if self._optype_tracker is not None:  # [train-optype-hooks] right after the belief (optype.TypeTracker)
                self._optype_tracker.observe(self.model, obs)
        if self.reactions is not None:
            self.reactions.observe(obs)  # every observation: the waves seen on our track (own_field_sends)
        if self.rush is not None:
            self.rush.observe(obs, self._opp_income())
        if self.verdicts is not None:
            self.verdicts.observe(obs)  # every observation: the opponent waves seen on our track (threat signature)
        self._profile_step(obs)  # [kill.observed_profile] every observation, before the kill think and re-check
        if obs.match_over or obs.tick < self._next_think:
            return ()
        self._next_think = obs.tick + max(1, self.cfg.think_every_ticks)
        self.enact.decision += 1
        self.enact.tick = int(obs.tick)
        react: list[Any] = []
        early = False
        self._react_now = ()
        self._react_spend = 0.0
        react_costs: list[float] = []
        if self.searching:
            try:
                self._collect(obs)  # deferred: the thinks due by now finish here (their _Due applies just below)
                self._apply_due(obs, skip="kill")  # M3: kill dues after the event detection (they may be gated)
                # [dec-defence] the field survival scan: every decision, before the reactions and every think (its
                # search is a priority-0 think; its need outranks the threat thinks' and is due now)
                self._scan_step(obs)
                if not self._plan_v2:
                    self._econ_step(obs)  # [econ] the economy planner's think (priority 2, after the scan)
                # order on a rush event (DESIGN.md "Rush events and reaction cadence"): 1. the armed reactions fire
                # on this decision (the policy saw the wave: no think is waited for); 2. the vulnerability re-check
                # against the wave on the field; 3. the kill think on the opponent's lowered cash
                react = self._react(obs)  # before the think: the forks copy the policy's memory as of now
                if react and self.enact.active:  # [dec-reactions] no blocked / failed action, even a reflex
                    react = [p.action for p in self._enact_guard(obs, [_Pending(a, int(obs.tick), "react")
                                                                       for a in react])]
                if react:  # what the reaction's purchases cost (I3: out of this decision's kill think and budget)
                    towers = {t.id: t for t in self._my_towers(obs)}
                    react_costs = [float(self._action_cost(obs, a, towers) or 0.0) for a in react]
                    self._react_spend = sum(react_costs)
                if react:  # [live-urgency] a reaction to the waves on our field: urgent from the rush's first spawn
                    rt = self._urgency_tag(obs, "react")
                    dl = self._react_deadline_tick(obs)  # [live-deadline] the scan's first leak caps the sample
                    if dl is not None:
                        rt["deadline_tick"] = dl
                    self._urgency_out.extend(self._react_tags(react, rt))
                if react and self.early_submit is not None:
                    # a live runner takes the reaction now, before the thinks spend their wall time (in the
                    # simulator the match waits for act, so the actions apply at this tick either way)
                    self.early_submit(list(react))
                    early = True
                elif react:
                    # the simulator: the match gets them after act returns; every belief state of this decision
                    # has them pending as the runner will stamp them, as the early path has them in the match (I2)
                    at = obs.tick + int(self.scfg.react_stamp_ticks)
                    self._react_now = tuple((at, a) for a in react)
                event = self._rush_event(obs)
                if event is not None:
                    self._event_tick = int(obs.tick)  # [overhaul v2] a rush event: the planner decides now
                    self._event_rec["react_wall_ms"] = round((time.perf_counter() - self._act_t0) * 1000.0, 2)
                    self._rush_event_need(obs)
                if event is None or not (self.scfg.attack and self.scfg.kill_finder):
                    # M3: a periodic kill due on the decision that detects a new rush is not sent ungated: with an
                    # event the event's kill think supersedes it (_think drops it and routes the kill through the
                    # counter-rush gate)
                    self._apply_due(obs, only="kill")
                self._think(obs, event)
                if self.verdicts is not None:
                    self._verdict_step(obs, event)  # invalidation, the anytime loop, the cached verdicts' orders
                if self._cycle is not None and self._cycle.spent:
                    self.cycle_log.append((obs.tick, tuple(self._cycle.spent)))
                if not self._plan_v2:  # [overhaul v2] no kill authority outside the planner
                    self._counter_step(obs)
                    self._kill_pending_step(obs)
                self._spec_step(obs)  # [speculate] after every triggered think's launch: idle workers only
            except Exception as e:  # noqa: BLE001 - robustness: the plan goes on without the search
                from bloonsim.decision.forkpool import ForkPoolError

                if isinstance(e, ForkPoolError):
                    why = soft_native_error(e)
                    if why is None:
                        raise  # hard failure: a fork needed the Python engine, a worker died, a stale build
                    # [dec-native-guard] a fork met a refused spec / UpgradeTower: this decision's thinks are lost,
                    # the act goes on (the deferred twin is in _collect)
                    self._think_soft_error(obs, "inline", why)
                else:
                    self._note(f"tick {obs.tick}: search failed: {type(e).__name__}: {e}")
                    self.orders.append(f"t{obs.tick} search_error {type(e).__name__}")
        if self.scfg.checkpoint_reserve and self._match is not None and not self._plan_v2:
            try:
                self._checkpoint_think(obs)
            except Exception as e:  # noqa: BLE001 - robustness: no reserve rather than no player
                self._note(f"tick {obs.tick}: checkpoints failed: {type(e).__name__}: {e}")
        out = self._spend(obs, react, react_costs)  # the one purchase path
        out.extend(self._book_targeting_pending(obs))  # the book picks' targeting modes (behaviour switch; no cash)
        out.extend(self._targeting_pending(obs))  # [T11] the engine's best mode / flight path after a buy shows
        if self.enact.active:  # [dec-reactions] the backstop: nothing blocked by the enactor's results leaves
            out = self._enact_guard(obs, out, skip_kind="react")  # the reactions were guarded before
        self._enact_flush(obs)
        self._pending.extend(out)
        log = self._spend_log
        log.extend((obs.tick, float(p.cost), p.kind) for p in out if p.cost > 0)
        if log and log[0][0] < obs.tick - 1800:
            self._spend_log = [x for x in log if x[0] >= obs.tick - 1800]
        self.stats["issued"] += len(out)
        for p in out:
            self.stats["by_kind"][p.kind] = self.stats["by_kind"].get(p.kind, 0) + 1
        self._act_out = tuple(p.action for p in out)
        self._urgency_emit(obs, out)
        self._kill_scan_record(obs, out)
        if early:  # already handed to the runner (early_submit)
            return tuple(p.action for p in out if p.kind != "react")
        return self._act_out

    def _targeting_pending(self, obs: "Observation") -> list[_Pending]:
        """[T11] Behaviour key ``targeting.auto`` (``pro.json``: on; absent = off): after a placement or an upgrade
        shows in the State, the tower's best targeting mode / flight path by the engine's forks
        (``decision.targeting``: at most once per round per tower, one 'targeting' line in ``orders``); a different
        best -> a SetTargeting (and, in the simulator, the Ace's TowerCommand flight_path). No cash."""
        if (not self.behaviour.get("targeting.auto", False) or not self.searching or self._match is None
                or obs.match_over or int(obs.round) < 1):
            return []
        from bloonsim.decision.targeting import AutoTargeting

        at = getattr(self, "_autotarget", None)
        if at is None or at.key is not self.info:
            at = self._autotarget = AutoTargeting(key=self.info)
        try:
            acts = at.step(self, obs)
        except Exception as e:  # noqa: BLE001 - robustness: the default mode rather than no player
            self.orders.append(f"t{obs.tick} targeting_error {type(e).__name__}: {e}")
            return []
        busy = {p.action.tower_id for p in self._pending if p.kind == "target"}
        return [_Pending(a, int(obs.tick), "target") for a in acts if a.tower_id not in busy]

    # ------------------------------------------------------------------ [dec-rush] the always-on kill scan
    def _kill_scan_on(self) -> bool:
        """Behaviour key ``kill.scan`` (owner, 2026-11-04: "always always always be scanning what rush would instantly
        win the game"): the kill think is due on every decision (no ``kill_period_s`` wait; the kill gate's memory of
        the plans known to fail against this board and cash makes a decision with nothing new cost no fork), and every
        decision logs the scan's row (:meth:`_kill_scan_record`)."""
        b = getattr(self, "behaviour", None)
        return bool(b.get("kill.scan", False)) if b is not None else False

    def _kill_scan_record(self, obs: "Observation", out: Sequence[_Pending]) -> None:
        """[dec-rush] The kill scan's row of this decision (``DecisionRecord.kill_scan``): the latest applied kill
        verdict (its think tick, verdict, the best candidate: the robust kill, else the fragile one, else the plan
        that took most lives; its cost, the lives it takes against the lives the opponent had), the opponent's lives
        and cash now, our free cash, whether the candidate is affordable now, the kill order out and the sends this
        decision issued, the sets the game refused as locked."""
        if not self._kill_scan_on():
            self._kill_scan_row = None
            return
        res = self._kill_last
        free = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending if p not in out)
        row: dict[str, Any] = {"tick": int(obs.tick), "round": int(obs.round), "cash": round(free, 2),
                               "opp_lives": obs.opponent.lives, "opp_cash": getattr(obs.opponent, "cash", None)}
        if res is None:
            row["verdict"] = "no think yet"
        else:
            v = res.best or res.fragile
            if v is None:
                ev = [x for x in res.evaluated if x.verdict not in ("pruned", "error")]
                v = max(ev, key=lambda x: (x.lives_taken, -x.plan.cost), default=None)
            row.update(think=int(res.tick), verdict=str(res.verdict), lives=res.lives, forks=int(res.forks))
            if v is not None:
                cost = float(v.plan.cost)
                row.update(best=v.plan.key, cost=round(cost, 2), lives_taken=int(v.lives_taken),
                           plan_verdict=str(v.verdict), affordable=bool(cost <= free + 1e-9))
                if v.reactions:
                    row["reactions"] = dict(v.reactions)
        k = self._kill
        row["order"] = None if k is None else {"label": k.label, "issued": k.issued, "left": len(k.sends)}
        if self.behaviour.get("powers.log", False):  # [dec-powers] both sides' powers, every decision
            row["powers"] = self.power_row(obs)
            if k is not None:
                row["order"]["boost"] = (k.power if k.boost else None) if not k.boosted else f"{k.power} fired"
                row["order"]["schedule"] = [list(x) for x in k.schedule[:24]]
                if k.waiting:
                    row["order"]["waiting"] = k.waiting
            if getattr(self, "burst_out", None):
                row["burst"] = [list(x) for x in self.burst_out]
        row["sends_out"] = sum(1 for p in out if p.kind == "send")
        row["busy"] = bool(self._kill_busy)
        locked = self._locked_sets()
        if locked:
            row["locked"] = sorted(locked)
        if k is None and not row["sends_out"]:
            try:  # [kill.gate] why the rung declines an affordable robust kill (logging only)
                self._kill_gate_note(obs)
            except Exception as e:  # noqa: BLE001 -- a log line never stops a decision
                self.orders.append(f"t{obs.tick} r{obs.round} kill.gate error: {type(e).__name__}: {e}")
        self._kill_scan_row = row

    # ------------------------------------------------------------------ the spend decision (one purchase path)
    def _spend(self, obs: "Observation", react: Sequence[Any], react_costs: Sequence[float]) -> list[_Pending]:
        """[overhaul v2] Every purchase of this decision is the v2 planner's (docs/decision/OVERHAUL_V2_2026-11-05.md;
        ``decision.plan.planner.Planner``): 1. a kill order the planner chose earlier: the send executor emits its
        burst (:meth:`_plan_kill_step`, stamped); 2. every ``plan.decision_period_ticks`` and on a rush event, one
        planner decision (:meth:`_plan_decide`): its chosen candidate's first step enacted (:meth:`_plan_enact`;
        the planner stamped it); 3. banana collection (no cash). ``react`` / ``react_costs`` are empty for a decision
        player (the reaction policy only observes). A send set the enactor's results block is shown locked in the
        send menu of this decision."""
        if not self.scfg.planner_v2:
            raise NotImplementedError("the rung arbiter was deleted: planner_v2 is the only spend path")
        blocked = self.enact.blocked_sets() if self.enact.active else ()
        if blocked and obs.send_menu:
            obs = replace(obs, send_menu=tuple(replace(o, unlocked=False) if o.bloonset in blocked else o
                                               for o in obs.send_menu))
        budget = _Budget(float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending))
        out: list[_Pending] = []
        self._decision_out = out  # sends_per_decision counts this decision's sends
        cash0 = budget.cash
        act = Actuation(self, budget, out)
        self._sales_prune(int(obs.tick))
        if self._kill is not None:  # the send executor: the burst of the order the planner chose
            self._plan_kill_step(obs, act)
        dec = None
        if self._plan_due(obs):
            dec = self._plan_decide(obs, budget.free)
        if dec is not None:
            self._plan_enact(obs, dec, act)
        if self.cfg.collect_bananas:  # banana collection: no cash, no plan
            act.emit(obs, CollectAction(n=len(obs.my_board.collectables or ())))
        self._trace_spend(obs, cash0, out, [], "")
        self._record_plan(obs, cash0, dec, act)
        return out

    # ------------------------------------------------------------------ [overhaul v2] the planner's spend path
    def _plan_knob(self, key: str, default: Any) -> Any:
        v = self.behaviour.get(f"plan.{key}", None)
        return default if v is None else v

    def _plan_due(self, obs: "Observation") -> bool:
        """A planning decision now: searching on a bound match from round 1, every ``plan.decision_period_ticks``
        (plan_timing.json) and at once on a rush event."""
        if not self.searching or self._match is None or obs.match_over or int(obs.round) < 1:
            return False
        now = int(obs.tick)
        if now < self._next_plan and getattr(self, "_event_tick", None) != now:
            return False
        from bloonsim.decision.plan.horizon import timing_knobs

        self._next_plan = now + max(1, int(timing_knobs(self.behaviour)["decision_period_ticks"]))
        return True

    def _plan_line_source(self) -> str:
        """Invariant (f)'s ``line_source`` from the line the player holds (``Planner.source``): ``pro:<map>`` /
        ``pro:_pool`` for a pro line file, else ``none``; never a strategies file."""
        lp = self.line_planner
        src = str(getattr(lp, "source", "") or "") if lp is not None else ""
        assert not src.startswith("strategy"), f"the decision player holds a strategy line: {src}"
        for pre in ("pro:", "nearest:"):  # nearest: the live loop's nearest pro line file (live/loop.py)
            if src.startswith(pre):
                return "pro:" + src[len(pre):].split("/", 1)[0]
        return "none"

    def _plan_loadout(self) -> tuple[str, ...]:
        """Our lobby towers, the lottery tower (``vulnfinder.lottery_tower``) last."""
        info = self.info
        towers = tuple(info.my_towers)
        try:
            from bloonsim.decision.vulnfinder import lottery_tower

            lot = lottery_tower(towers, getattr(self.cfg, "towers", ()), self.cfg.defence.economy_towers)
        except Exception:  # noqa: BLE001 - no lottery read: the lobby order
            lot = None
        if lot and lot in towers:
            return tuple(t for t in towers if t != lot) + (str(lot),)
        return towers

    def _plan_kill_rows(self, obs: "Observation") -> tuple[tuple[Any, str], ...]:
        """The kill scan's latest verdict (``_kill_last``) as (RushPlan, verdict) rows: the robust kill ("kill"),
        the fragile one ("bait" when only his held powers hold it: ``power_bait.classify``, else "fragile")."""
        res = self._kill_last
        if res is None:
            return ()
        rows: list[tuple[Any, str]] = []
        if getattr(res, "best", None) is not None:
            rows.append((res.best.plan, "kill"))
        fr = getattr(res, "fragile", None)
        if fr is not None and (res.best is None or fr.plan.key != res.best.plan.key):
            from bloonsim.decision.power_bait import classify

            c = classify(getattr(fr, "reactions", None), getattr(obs.opponent, "powers", None))
            rows.append((fr.plan, "bait" if c["bait"] else "fragile"))
        return tuple(rows[:4])

    def _sales_prune(self, now: int) -> None:
        """The sales of the last ``churn_ticks`` (plan_timing.json: invariant b's window) kept for the context."""
        from bloonsim.decision.plan.horizon import timing_knobs

        win = int(timing_knobs(self.behaviour)["churn_ticks"])
        dq = self._recent_sales
        while dq and int(dq[0][0]) < now - win:
            dq.popleft()

    def _plan_decide(self, obs: "Observation", free: float) -> Any:
        """One planner decision (``plan.planner.Planner.step``) on this decision's belief; its log lines go to
        ``orders``. None when the belief cannot be built (the decision buys nothing)."""
        from dataclasses import fields

        from bloonsim.decision.plan.types import PlanContext

        now = int(obs.tick)
        try:
            state = self._belief()
        except Exception as e:  # noqa: BLE001 - no belief: no plan this decision
            self.orders.append(f"t{now} r{obs.round} plan: error belief {type(e).__name__}: {e}")
            return None
        info = self.info
        opp = tuple(info.opponent_towers or ())
        if not opp:
            opp = tuple(sorted({t.type_name for t in (obs.opponent_board.towers or ())}))
        prof = getattr(self, "_obs_profile", None)
        kw: dict[str, Any] = dict(
            state=state, obs=obs, me=int(obs.player), gd=self._gd_(), tick=now, round=int(obs.round),
            cash=float(obs.me.cash or 0.0), free=float(free), income=float(obs.me.income or 0.0),
            behaviour=self.behaviour, executor=self._forks, kill_plans=self._plan_kill_rows(obs),
            profile=prof.kw() if prof is not None else None, loadout=self._plan_loadout(), his_loadout=opp,
            map_name=str(info.map_name), side=str(info.my_map_side), line_source=self._plan_line_source(),
            recent_sales=tuple(self._recent_sales), budget_forks=int(self._plan_knob("budget_forks", 320)),
            scan_trusted=not self._scan_distrusted(), enact_ticks=int(self._plan_knob("enact_ticks", 48)),
            decision_seq=int(self.enact.decision))
        names = {f.name for f in fields(PlanContext)}
        if "reaction_policy" in names:  # OUR side's reaction model inside the forks (A5's field)
            kw["reaction_policy"] = self.reactions
        ctx = PlanContext(**kw)
        try:
            dec = self._planner.step(ctx)
        except Exception as e:  # noqa: BLE001 - robustness: no purchase rather than no player
            from bloonsim.decision.forkpool import ForkPoolError

            if isinstance(e, ForkPoolError) and soft_native_error(e) is None:
                raise
            self.orders.append(f"t{now} r{obs.round} plan: error {type(e).__name__}: {e}")
            return None
        self.last_decision = dec
        # the head line's wall time leaves the orders (they are deterministic: the decision log's byte-equal replay);
        # it is the record's volatile plan.wall_ms
        self.orders.extend(f"t{now} r{obs.round} " + _WALL_MS.sub(r"\1", x) for x in dec.lines)
        return dec

    def _plan_enact(self, obs: "Observation", dec: Any, act: Actuation) -> None:
        """The chosen candidate's first step (stamped by the planner) as pendings; an attack candidate's sends go
        through the kill-order executor (:meth:`_order_from_plan` / :meth:`_kill_orders`), stamped here."""
        ch = dec.chosen
        if ch is None or not dec.first_step:
            return
        c = ch.candidate
        now = int(obs.tick)
        out = act.out
        towers = {t.id: t for t in self._my_towers(obs)}
        menu = {o.bloonset: o for o in obs.send_menu}
        kinds = {"PlaceTower": "place", "UpgradeTower": "upgrade", "SellTower": "sell", "ActivatePower": "power",
                 "SetTargeting": "target", "TowerCommand": "target", "UseAbility": "ability", "CollectAt": "collect",
                 "WithdrawBank": "withdraw", "SendBloons": "send"}
        if c.kind == "attack" and c.plan is not None:
            if self._kill is not None:
                self.orders.append(f"t{now} r{obs.round} plan: {c.label} waits: the order {self._kill.label} is out")
            else:
                self._kill = self._order_from_plan(c.plan, now, gate=GateRef("plan", f"plan@t{now}", "V"), obs=obs)
                self._plan_kill_step(obs, act)
            rest = [a for a in dec.first_step if type(a).__name__ not in ("SendBloons", "ActivatePower")]
        else:
            rest = list(dec.first_step)
        n0 = len(out)
        for a in rest:
            name = type(a).__name__
            kind = kinds.get(name, "target")
            if name == "SendBloons":
                o = menu.get(a.bloonset)
                if o is None:
                    self.orders.append(f"t{now} r{obs.round} plan: send {a.bloonset} not on the menu")
                    continue
                cost = self._send_cost(o, bool(a.camo), bool(a.regrow))[0]
                k = self.knowledge
                occ = k.send_occupancy_s.get(o.bloonset, 1.0) if k is not None else 1.0
                start = max([now + 1] + [q[0] for q in self._queue])
                entry = [start + int(math.ceil(occ * self._occupancy_scale / self._dt())) + 1]
                self._queue.append(entry)
                out.append(_Pending(a, now, "send", cost=float(cost or 0.0), queue_entry=entry))
                continue
            cost = float(self._action_cost(obs, a, towers) or 0.0) if kind in ("place", "upgrade") else 0.0
            out.append(_Pending(a, now, kind, cost=cost))
            if name == "SellTower":
                t = towers.get(a.tower_id)
                if t is not None:
                    self._recent_sales.append((now, str(t.type_name), float(t.x), float(t.y)))
        if len(out) > n0:
            act.budget.spend(sum(float(p.cost) for p in out[n0:]))
            act.choices.append(Choice(action=_PlanStep(label=c.label, kind=c.kind), actions=tuple(
                p.action for p in out[n0:]), cost=sum(float(p.cost) for p in out[n0:]), tick=now))

    def _plan_kill_step(self, obs: "Observation", act: Actuation) -> None:
        """The kill-order executor (:meth:`_kill_orders`: burst, boost timing, the locked / cancelled / expired
        ends) for the order the planner chose; its SendBloons / ActivatePower stamped with a plan token."""
        from bloonsim.decision.plan import invariants as INV

        k = self._kill
        n0 = len(act.out)
        self._kill_orders(obs, act)
        new = [p.action for p in act.out[n0:]]
        if new:
            label = f"kill:{k.label}" if k is not None else "kill"
            INV.stamp(new, INV.make_token(int(self.enact.decision), label, new))

    def _record_plan(self, obs: "Observation", cash: float, dec: Any, act: Actuation) -> None:
        """The decision record's rows (``DecisionRecord.candidates`` / ``choices``, ``holds`` empty, arbiter
        ``plan_v2``, and ``plan``: the planner's summary)."""
        bought = [c for c in act.choices if c.action.kind != "collect"]
        keep = bool(bought or dec is not None) and len(self.spend_records) < self.scfg.spend_trace_max
        if not keep and self.log is None:
            return
        cands: list[dict[str, Any]] = []
        plan = None
        if dec is not None:
            for e in dec.evaluations:
                c = e.candidate
                cands.append({"kind": c.kind, "key": c.label, "cost": round(float(c.cost), 2),
                              "V": round(float(e.V), 6), "worst_lives": int(e.lives_worst)})
            ch = dec.chosen
            plan = {"chosen": ch.candidate.label if ch is not None else None,
                    "V": round(float(ch.V), 6) if ch is not None else None,
                    "V_hold": round(float(dec.hold.V), 6) if dec.hold is not None else None,
                    "horizon": int(dec.horizon), "forks": int(dec.forks), "wall_ms": round(dec.wall_s * 1000.0, 2),
                    "cache_hits": int(dec.cache_hits), "refusals": [r.line for r in dec.refusals]}
        row = {"tick": int(obs.tick), "round": int(obs.round), "cash": round(float(cash), 2), "candidates": cands,
               "arbiter": "plan_v2", "choices": [c.as_dict() for c in act.choices], "holds": [], "plan": plan}
        if self.optype is not None:  # [train-optype-hooks] the decision record's optype group (declog)
            row["optype"] = self._optype_record()
        self._arb_rec = row
        if keep:
            self.spend_records.append(row)

    def _line_rush(self, obs: "Observation", budget: _Budget, out: list[_Pending],
                   react_costs: Sequence[float]) -> None:
        """[proline] The line's scheduled rushes (``line_rushes``: a stored line installed with its rushes, the
        reacting pro opponent's recorded rush events; ``ScriptedPlayer._rush``: round, delay in the round, waves in
        order, the firing window) before the arbiter's rungs, from the cash this decision's reaction actions leave
        (their costs are kept for them); what the sends cost leaves ``budget``. One rush at a time, a wave waits for
        its cash inside the window, a rush whose round has passed is missed (as in the scripted player)."""
        rb = _Budget(budget.cash - float(sum(react_costs)))
        rb.reserve = budget.reserve
        n0 = len(out)
        before = [st.phase for st in self._rush_state]
        self._rush(obs, rb, out)
        spent = sum(float(p.cost) for p in out[n0:])
        budget.spend(spent)
        for i, st in enumerate(self._rush_state):
            if st.phase != before[i] and st.phase in ("firing", "done"):
                r = self._rushes[i]
                what = "missed" if st.phase == "done" and before[i] != "firing" and st.fired_at is None else st.phase
                if r.name.startswith(LINE_ECO_PREFIX):
                    # [proline-eco] a scheduled eco send: only a miss or a skip (its wait over, sends left) is an order
                    if what == "missed" or (st.phase == "done" and any(n > 0 for n in st.remaining)):
                        self.orders.append(f"t{obs.tick} r{obs.round} line eco {r.name} "
                                           f"{'missed' if what == 'missed' else 'skipped'}")
                    continue
                self.orders.append(f"t{obs.tick} r{obs.round} line rush {r.name or r.round} {what}")
        self.line_rush_sends += len(out) - n0

    def _fire_rush(self, obs: "Observation", rush: Any, st: Any, budget: _Budget, out: list[_Pending]) -> None:
        """[proline-eco] A line's scheduled eco send (``Rush.name`` starting with :data:`LINE_ECO_PREFIX`) goes out
        above every hold of the spend decision (:meth:`_line_rush` runs before the arbiter's rungs) except while sends
        are on our field (:meth:`_field_danger`) or a kill order is out: the eco floor's stand-downs
        (``actions.PriorityArbiter._eco_floor``). Standing down it sends nothing on this decision and its wait goes on
        (at the end of its window it is skipped); ``spend_stats["line_eco_off_field"]`` / ``["line_eco_off_order"]``
        count those decisions (created on first use). Every other scheduled rush: ``ScriptedPlayer._fire_rush``."""
        if rush.name.startswith(LINE_ECO_PREFIX):
            off = "field" if self._field_danger(obs) else "order" if getattr(self, "_kill", None) is not None else ""
            if off:
                k = f"line_eco_off_{off}"
                self.spend_stats[k] = self.spend_stats.get(k, 0) + 1
                return
        super()._fire_rush(obs, rush, st, budget, out)

    def _queue_capacity(self, obs: "Observation") -> int:
        """[dec-rush] Behaviour key ``sends.burst`` (N > 0): up to N sends per decision (the eco sends and a kill
        order's sends go out grouped, as the pros send: eco gaps p50 0.20 s, 89 % of eco sends in bursts,
        ``decision/human_timing.json``), still bounded by the receiver's queue (``queue_limit`` less what is queued
        and in flight); absent / 0: the line's ``sends_per_decision`` (the scripted rule: meta sends one per
        decision)."""
        b = getattr(self, "behaviour", None)
        burst = int(b.get("sends.burst", 0) or 0) if b is not None else 0
        if burst <= 0:
            return super()._queue_capacity(obs)
        if obs.tick < self._send_backoff_until:
            return 0
        mine = sum(1 for p in self._decision_out if p.kind == "send")  # this decision's sends so far
        left = burst - mine
        if left <= 0:
            return 0
        visible = obs.opponent_board.incoming_sends
        if visible is not None:
            used = len(visible) + sum(1 for p in self._pending if p.kind == "send") + mine
        else:
            used = sum(1 for q in self._queue if q[0] > obs.tick)  # (``_issue_send`` queued this decision's too)
        return max(0, min(left, self.cfg.queue_limit - used))

    def _responding(self, now: int) -> bool:
        """The reaction policy responds to a rush at ``now`` (the forks assume no other spending meanwhile)."""
        return bool(self.reactions is not None and self.searching and self.reactions.responding_at(now))

    def _field_danger(self, obs: "Observation") -> bool:
        """Sends on our field put us in danger (the eco floor stands down, ``actions.PriorityArbiter._eco_floor``):
        the no-fix danger pause set by a rush event's re-check (not the periodic threat think's "the opponent could
        afford a break"), or a fix need created by one (``FixNeed.source == "event"``)."""
        if int(obs.tick) <= self._danger_field_until:
            return True
        need = self._need
        return need is not None and need.source in ("event", "scan")  # [dec-defence] the scan's need: field bloons

    # ---- [dec-eco-target] the eco floor's income target (behaviour key ``eco.target``) ----
    def _eco_target(self) -> str | None:
        """The behaviour key ``eco.target`` (``"p25"`` / ``"p50"`` / ``"p75"``; None when absent or empty)."""
        b = getattr(self, "behaviour", None)
        v = b.get("eco.target") if b is not None else None
        return str(v) if v else None

    def _target_income(self, r: int) -> float | None:
        """``target_income(r)``: the pro income curve (``decision/income_curve.json``) at the start of round ``r``
        for the key's quantile, flat from the file's ``flat_from_round`` on; None when the key is off."""
        q = self._eco_target()
        if q is None:
            return None
        from bloonsim.decision.income_curve import load_income_curve, target_income

        return target_income(load_income_curve(), q, int(r))

    def _eco_target_deficit(self, obs: "Observation", gain: float | None, extra: Sequence[Any] = ()) -> int | None:
        """The eco sends needed to bring our income up to ``target_income(round + 1)``: ``ceil((target - income) /
        gain)``, 0 when the income is at or above it; None when the key is off, the income is unknown or ``gain`` (the
        ``income_change`` of the send the floor would make) is not positive. ``income`` counts the sends issued but
        not yet acknowledged (``_pending`` and ``extra``, this decision's out list): their income is not in the
        Observation yet, and the deficit must not be paid twice."""
        target = self._target_income(int(obs.round) + 1)
        if target is None or obs.me.income is None:
            return None
        menu = {o.bloonset: o for o in obs.send_menu}
        income = float(obs.me.income)
        for q in (*self._pending, *extra):
            if q.kind == "send":
                o = menu.get(getattr(q.action, "bloonset", ""))
                if o is not None:
                    income += float(o.income_change)
        if income >= target:
            return 0
        if gain is None or gain <= 0:
            return None
        return int(math.ceil((target - income) / float(gain) - 1e-9))

    def _eco_target_send(self, obs: "Observation") -> Any:
        """The window-off floor's send (design §3.2): the pros' modal send of the round (``eco_send`` of the curve
        file) when it is unlocked and passes ``min_eco_per_dollar`` (the behaviour's ``eco_choice`` value, else the
        window policy's); otherwise the unlocked option with the highest ``income_change / cost`` passing it (menu
        order on ties). None: no option passes."""
        from bloonsim.decision.income_curve import eco_send, load_income_curve

        b = getattr(self, "behaviour", None)
        v = b.get("eco_choice.min_eco_per_dollar") if b is not None else None
        ratio = float(v) if v is not None else float(self.cfg.eco.min_eco_per_dollar)
        ok = [o for o in obs.send_menu if o.unlocked and o.cost > 0 and o.income_change > 0
              and o.income_change / o.cost >= ratio]
        if not ok:
            return None
        modal = eco_send(load_income_curve(), int(obs.round))
        hit = next((o for o in ok if o.bloonset == modal), None)
        if hit is not None:
            return hit
        best = max(o.income_change / o.cost for o in ok)
        return next(o for o in ok if o.income_change / o.cost == best)

    def _candidates(self, obs: "Observation", react: Sequence[Any], react_costs: Sequence[float]) -> Candidates:
        """The macro actions this decision can choose from (scoping §2.1): the reaction policy's actions, the fix
        need, the kill order, the save-for-kill hold, the line's next step, the eco reserves (R(t), a pending kill)
        and the eco window's sends, the banana collection. Listing changes no state except the eco window's
        application (``_apply_window``: idempotent, the eco rung applies it again)."""
        cfg = self.scfg
        c = Candidates()
        c.reaction = ReactionAction.of(react, react_costs)
        if self._need is not None:
            c.fix = FixAction.of(self._need, int(cfg.fix_lead_ticks))
        if self._kill is not None:
            c.send = SendPlanAction.of(self._kill)
        h = self._kill_hold
        if h is not None:
            c.kill_hold = self._kill_hold_action(h)
        c.line = self._line_candidate(obs)
        reserves: list[HoldAction] = []  # the eco rung's reserves (a zero reserve changes nothing: not listed)
        if cfg.checkpoint_reserve:
            r = float(self._checkpoint_reserve(obs))
            if r > 0.0:
                reserves.append(HoldAction(amount=r, until=None, reason="reserve", source="R(t)",
                                           gate=GateRef("fix", "checkpoints", "schedule")))
        kp = self._kill_pending
        if kp is not None:
            r = float(self._kill_pending_reserve(obs))
            if r > 0.0:
                reserves.append(HoldAction(amount=r, until=int(kp["expires"]), reason="pending",
                                           source=str(kp["plan"].key), gate=kp.get("gate")))
        if self.behaviour.get("counter.reserve", False):  # [train-counter] the counter table's reserve
            h = self._counter_reserve(obs)
            if h is not None:
                reserves.append(h)
        c.reserves = tuple(reserves)
        c.eco = self._eco_candidate(obs)
        if c.line is not None or c.eco is not None:
            why = self._scan_hold_reason()
            if why:  # [dec-defence] the board dies to the field: no line step, no eco before the defence is in
                c.line = c.eco = None
                self.spend_stats["scan_held"] = self.spend_stats.get("scan_held", 0) + 1
        if self.cfg.collect_bananas:
            c.collect = CollectAction(n=len(obs.my_board.collectables or ()))
        return c

    def _kill_hold_action(self, h: dict[str, Any]) -> HoldAction:
        level = int(h["level"])
        return HoldAction(amount=float(h["cost"]), until=int(h["expires"]), reason="kill", source=str(h["key"]),
                          gate=h.get("gate") or GateRef("curve", f"curve@t{h['created']}", "robust"),
                          text=f"kill {h['key']} ${h['cost']:.0f} ({level} payout{'s' if level != 1 else ''})")

    def _record_decision(self, obs: "Observation", cash: float, cands: Candidates, res: Arbitration) -> None:
        """One :attr:`spend_records` row (``DecisionRecord.candidates`` / ``choices`` / ``holds``) for a decision
        that bought something or held cash (the ``spend_trace`` rule: one record per trace record). With a decision
        log the row of every decision is also kept in ``_arb_rec`` (uncapped; the log reads it for the decision of
        this tick)."""
        bought = [c for c in res.choices if c.action.kind != "collect"]
        keep = bool(bought or res.held_text or res.eco_held) and len(self.spend_records) < self.scfg.spend_trace_max
        if not keep and self.log is None:
            return
        row = {"tick": int(obs.tick), "round": int(obs.round), "cash": round(float(cash), 2),
               "candidates": cands.rows(obs, self.knowledge), "arbiter": getattr(self.arbiter, "name", "?")}
        row.update(res.rows())
        if self.optype is not None:  # [train-optype-hooks] the decision record's optype group (declog)
            row["optype"] = self._optype_record()
        self._arb_rec = row
        if keep:
            self.spend_records.append(row)

    def _option_row(self, obs: "Observation", event: str, kind: str, key: str, gate: GateRef | None,
                    outcome: str = "", cost: float | None = None, params: dict[str, Any] | None = None) -> None:
        """One :attr:`option_log` row (ALPHAGO §2b): an option's start (with its gating verdict and ``params``, the
        option's parameters the row should carry) or end (with the outcome at termination); the decision log gets
        every row (``_option_pending``, uncapped)."""
        row = {"tick": int(obs.tick), "round": int(obs.round), "event": event, "kind": kind,
               "key": key, "gate": gate.as_dict() if gate is not None else None,
               "outcome": outcome, "cost": None if cost is None else round(float(cost), 2),
               "params": dict(params) if params else None}
        if self.log is not None:
            self._option_pending.append(row)
        if len(self.option_log) >= self.scfg.spend_trace_max:
            return
        self.option_log.append(row)

    def _trace_spend(self, obs: "Observation", cash: float, out: Sequence[_Pending], held: Sequence[str],
                     why: str) -> None:
        """One :attr:`spend_trace` record for a decision that bought something or held cash (also kept in
        ``_spend_rec`` for the decision log, uncapped; ``_spend_tick`` marks that a decision ran at this tick)."""
        self._spend_tick = int(obs.tick)
        bought = [p for p in out if p.kind not in ("collect",)]
        if not bought and not held and not why:
            return
        rec = {
            "tick": int(obs.tick), "round": int(obs.round), "cash": round(float(cash), 2),
            "bought": [f"{p.kind}:{type(p.action).__name__}" + (f":{p.cost:.0f}" if p.cost else "") for p in bought],
            "held": list(held), "eco_held": why,
            "need": (f"{self._need.cand.label} ${self._need.cand.cost:.0f} by t{self._need.needed_by} "
                     f"({self._need.source}: {','.join(self._need.plans[:2])})") if self._need is not None else None,
            "threat": self._threat_status}
        self._spend_rec = rec
        if len(self.spend_trace) >= self.scfg.spend_trace_max:
            return
        self.spend_trace.append(rec)

    def _trace_append(self, which: str, rec: dict[str, Any], plan: Any = None, base: Any = ...) -> None:
        """One finder record: the in-memory trace (``kill_trace`` / ``vuln_trace``, capped at ``kill_trace_max`` /
        ``vuln_trace_max`` as before) and, uncapped, the decision log's fork record (``plan``: the ``RushPlan`` when
        the caller has it; ``base``: the belief's ``base_state_hash`` noted at the think's prep, for a deferred
        think finished at a later act)."""
        if which == "kill":
            if len(self.kill_trace) < self.scfg.kill_trace_max:
                self.kill_trace.append(rec)
        elif len(self.vuln_trace) < self.scfg.vuln_trace_max:
            self.vuln_trace.append(rec)
        if self.log is not None:
            if base is ...:
                self.log.fork_trace(which, rec, plan=plan)
            else:
                self.log.fork_trace(which, rec, plan=plan, base_hash=base)

    def _payouts_until(self, now: int, tick: int) -> int:
        """Our income payouts in ``(now, tick]`` (the belief's payout schedule; else one per 6 s)."""
        import bisect

        if tick <= now:
            return 0
        pays = getattr(self.model, "payouts", ()) or ()
        if pays:
            return bisect.bisect_right(pays, tick) - bisect.bisect_right(pays, now)
        return int((tick - now) * float(self._dt()) // 6.0)

    def _rush_event_need(self, obs: "Observation") -> None:
        """A rush event's effect on the fix need: an armed (``react``) threat fix fires (state ``new``, due now), a
        held one is due now. [E10 match 16] Not while farm #1 is wanted and the scan of the real field holds
        (:meth:`_farm1_keeps_reserve`): the reserve stays (t1892: 3 BlueSpaced1, $75, bought plan:2 $600)."""
        need = self._need
        if need is None:
            return
        if need.state == "react" and self._farm1_keeps_reserve(obs, need):
            return
        if need.state == "react":  # [dec-threat-classes] the armed fix fires
            need.state = "new"
            self.orders.append(f"t{obs.tick} r{obs.round} fix react {need.cand.label}: rush event")
            need.needed_by = int(obs.tick) + int(self.scfg.fix_lead_ticks)
        elif need.state == "hold":
            # the opponent rushes now: a fix held for a later start (the belief's estimate of when they
            # can afford it) is due on this decision (the latest safe moment has come)
            need.needed_by = min(int(need.needed_by), int(obs.tick) + int(self.scfg.fix_lead_ticks))
            self.orders.append(f"t{obs.tick} r{obs.round} fix due {need.cand.label}: rush event")

    def _fix_step(self, obs: "Observation", act: Actuation) -> str:
        """The fix need's part of the spend decision (rung 2): "" (none), "hold" (not due yet: a :class:`HoldAction`
        of its cost less our income until the due tick) or "buy" (due: bought as cash allows, :meth:`_buy_need`).
        [dec-reactions] First the need's next part is checked against the enactor's results
        (:meth:`_enact_patch_need`: another spot, another tower, or the need dropped)."""
        if self._need is not None and self.enact.active:
            self._enact_patch_need(obs)
        need = self._need
        if need is None:
            return ""
        now = int(obs.tick)
        if now > need.expires:
            self._drop_need(obs, "expired")
            return ""
        if need.state == "react":  # [dec-threat-classes] armed for the send: no hold, no buy until a rush event
            return ""
        if self._farm1_keeps_reserve(obs, need):  # [E10 match 16] farm #1 first while the real field holds
            return ""
        if self._need_kept_hold(obs, need, act):  # [scan.need_keep_rush] a reserve while the scan holds
            self.spend_stats["need_kept_held"] = self.spend_stats.get("need_kept_held", 0) + 1
            return "hold"
        fa = FixAction.of(need, int(self.scfg.fix_lead_ticks))
        due = fa.due
        if now < due:  # [E10 match 19] a held need is due now when the real field's scan fails and the cash covers it
            from bloonsim.decision.actions import scan_holds_field

            cur = getattr(self, "_scan", None)
            left = float(need.cand.cost) - float(need.spent)
            if (cur is not None and not getattr(cur, "error", "") and (bool(cur.failing) or bool(cur.dead))
                    and now - int(cur.tick) <= 2 * int(self._scan_param("refresh_ticks", 300))
                    and scan_holds_field(self, obs) is None and float(act.budget.free) + 1e-9 >= left):
                if need.state != "buy":
                    need.state = "buy"
                    self.spend_stats["fix_due_early"] = self.spend_stats.get("fix_due_early", 0) + 1
                    self.orders.append(f"t{now} r{obs.round} fix due early {need.cand.label} ${need.cand.cost:.0f}: "
                                       f"the scan fails (loses {cur.lost} of {cur.lives}) and the cash covers it "
                                       f"(needed by t{need.needed_by})")
                due = now
        if now < due:
            act.hold(fa.hold(obs, self._payouts_until(now, due)))
            if need.state != "hold":
                need.state = "hold"
                self.orders.append(f"t{now} r{obs.round} fix hold {need.cand.label} ${need.cand.cost:.0f} until "
                                   f"t{due} (needed by t{need.needed_by})")
            self.spend_stats["fix_held"] += 1
            return "hold"
        if need.state != "buy":
            need.state = "buy"
            self.orders.append(f"t{now} r{obs.round} defend {need.cand.label} ${need.cand.cost:.0f} "
                               f"({need.source}, needed by t{need.needed_by})")
        self._buy_need(obs, act)
        return "buy"

    def _react_reserve(self, obs: "Observation", cand: Any, plans: Sequence[str]) -> None:
        """[eco-first] Behaviour key ``threat.react_reserve`` (pro.json on): a threat fix whose reactive purchase is
        in time (the ``react`` state: bought when his send is seen) is held as a cash reserve above eco
        (``threat_reserve``, the T6 rung ``actions.threat_reserve_held``) instead of bought now. The reserve holds
        eco sends only: the line's steps (the farm) are bought from the cash as before and the reserve is rebuilt
        from the income after. E10 match 9b: pre-emptive 'source threat' defences in rounds 2-10 against rushes he
        could afford, the farm at round 11."""
        b = getattr(self, "behaviour", None)
        if b is None or not (bool(b.get("threat.react_reserve", False))
                             or not bool(b.get("threat.buy_preemptive", True))):
            return
        from bloonsim.decision.threats import ThreatReserve

        old = self.threat_reserve
        amt = float(cand.cost)
        rr = ThreatReserve(amount=amt, plan=str(plans[0]) if plans else "", family="react",
                           round_=int(obs.round), defence=str(cand.label))
        self._react_tr = rr  # kept apart: a later T6 think merges it (the max), never clears it while it applies
        if old is not None and float(old.amount) >= amt and int(old.round_) >= int(obs.round):
            return
        self.threat_reserve = rr
        self.spend_stats["threat_react_reserve"] = self.spend_stats.get("threat_react_reserve", 0) + 1
        self.orders.append(f"t{obs.tick} r{obs.round} threat reserve ${amt:.0f} for "
                           f"{','.join(plans[:3]) or '-'}: {cand.label} bought when his send is seen")

    def _no_preempt(self, obs: "Observation", rep: Any, cand: Any) -> bool:
        """[no pre-emptive buy] Behaviour key ``threat.buy_preemptive`` (pro.json false; owner, E10 match 10b: "you
        are still spending insane money on defence early game instead of farms"): True = a threat think's fix (a
        defence against a rush he COULD send) waits in the ``react`` state (the cash reserve, ``_react_reserve``;
        bought by the reaction / the survival scan when his sends are on the field). The one exception (False): a
        failing plan the sim says is lethal (``dead``) that his cash affords NOW and whose reactive purchase cannot
        land before its first leak (travel < ``threats.human_react_ticks``); logged "preempt (reactive too late by N
        ticks)". With the key true (or absent) the rule before: False."""
        b = getattr(self, "behaviour", None)
        if b is None or bool(b.get("threat.buy_preemptive", True)):
            return False
        from bloonsim.decision.threats import human_react_ticks

        rt = human_react_ticks(float(b.get("threat.react_seen_s", 0.5)), float(b.get("threat.react_human_s", 3.5)),
                               float(b.get("threat.react_input_s", 0.7)), int(b.get("threat.react_inputs", 3)),
                               dt=float(self._dt()))
        m = getattr(self, "model", None)
        cb = getattr(m, "cash", None)
        try:
            opp_cash = float(cb().hi) if callable(cb) else float(getattr(getattr(obs, "opp", None), "cash", 0) or 0)
        except Exception:  # noqa: BLE001 - no cash bound
            opp_cash = 0.0
        for v in rep.failing[: max(1, self.scfg.fix_threats)]:
            o = v.base
            if v.verdict != "dead" or o is None or o.leak_tick is None:
                continue
            if float(v.plan.cost) > opp_cash + 1e-6:
                continue
            first = int(getattr(v.plan, "first_spawn_tick", obs.tick)) + int(getattr(o, "offset", 0) or 0)
            late = int(rt) - (int(o.leak_tick) - first)
            if late > 0:
                self._preempt_lethal = (int(obs.tick), str(cand.label))  # [E10 match 16] a trusted lethal forecast
                self.spend_stats["preempt_exceptions"] = self.spend_stats.get("preempt_exceptions", 0) + 1
                self.orders.append(f"t{obs.tick} r{obs.round} preempt (reactive too late by {late} ticks): "
                                   f"{cand.label} ${cand.cost:.0f} vs {v.plan.key} (lethal, affordable now)")
                return False
        self.spend_stats["preempt_blocked"] = self.spend_stats.get("preempt_blocked", 0) + 1
        self.orders.append(f"t{obs.tick} r{obs.round} no pre-emptive buy: {cand.label} ${cand.cost:.0f} is a "
                           f"reserve until his sends are on the field")
        return True

    def _set_need(self, obs: "Observation", cand: Any, needed_by: int, source: str, plans: Sequence[str],
                  react: bool = False) -> None:
        """A report's fix becomes the need (the same fix keeps its progress and the earlier deadline). ``react``
        ([dec-threat-classes] behaviour key ``threat.react``): the fix is for plans the opponent can afford now whose
        reaction window fits (``decision/threats.py``): the need waits in the ``react`` state (no hold, no buy) until
        a rush event makes it due; a pre-empt verdict on the same fix ends the wait."""
        now = int(obs.tick)
        cur = self._need
        span = int(round(self.scfg.defence_order_s / self._dt()))
        if (cur is not None and cur.source == "scan" and source != "scan" and cur.cand.label != cand.label
                and now <= cur.expires):
            # [dec-defence] the field survival scan's need outranks a threat think's: kept until bought or dropped
            self.orders.append(f"t{now} r{obs.round} fix need {cand.label} ({source}) deferred: the scan's "
                               f"{cur.cand.label} comes first")
            return
        if react:
            needed_by = now + span  # not due before a send appears (the rush event moves it to now)
        if cur is not None and cur.cand.label == cand.label:
            if react and (cur.state == "react" or (cur.state in ("new", "hold") and not cur.spent and source == "threat"
                                                   and not bool(self.behaviour.get("threat.buy_preemptive", True)))):
                cur.state = "react"  # [no pre-emptive buy] an unbought threat fix goes back to the reserve
                cur.needed_by = int(needed_by)
                self._react_reserve(obs, cand, plans)
            elif not react and cur.state == "react":
                cur.state, cur.needed_by = "new", int(needed_by)
            else:
                cur.needed_by = min(int(cur.needed_by), int(needed_by))
            cur.expires = max(cur.expires, now + span)
            return
        if cur is not None:  # another fix replaces it: the option ends
            self._option_row(obs, "end", "fix", f"fix:{cur.cand.label}", cur.gate, f"replaced by {cand.label}",
                             cur.spent)
        self._need = FixNeed(cand=cand, created=now, expires=max(now, int(needed_by)) + span,
                             needed_by=int(needed_by), source=source, plans=tuple(plans))
        if react:
            self._need.state = "react"
            self.spend_stats["fix_react"] = self.spend_stats.get("fix_react", 0) + 1  # created on first use
            self._react_reserve(obs, cand, plans)
        self.spend_stats["fix_needs"] += 1
        self.orders.append(f"t{now} r{obs.round} fix need {cand.label} ${cand.cost:.0f} by t{needed_by} ({source}: "
                           f"{','.join(plans[:3]) or '-'})")
        self._option_row(obs, "start", "fix", f"fix:{cand.label}", self._need.gate,
                         f"needed by t{needed_by}: {','.join(plans[:3]) or '-'}", cand.cost,
                         params={"needed_by": int(needed_by), "source": source, "plans": list(plans),
                                 "created": now, "kind_": cand.kind})

    def _drop_need(self, obs: "Observation", why: str) -> None:
        need, self._need = self._need, None
        self._need_kept = None  # [scan.need_keep_rush]
        if need is None:
            return
        self.spend_stats["fix_expired" if why == "expired" else "fix_dropped"] += 1
        self.orders.append(f"t{obs.tick} r{obs.round} fix dropped {need.cand.label}: {why}"
                           + (f" (${need.spent:.0f} of ${need.cand.cost:.0f} bought)" if need.spent else ""))
        self._option_row(obs, "end", "fix", f"fix:{need.cand.label}", need.gate, f"dropped: {why}", need.spent)

    # ---- [scan.need_keep_rush] e10_match18_ceramic r7: the scan's $450 Engineer (t7801, 'scan: field') dropped on one
    # holding forecast at t7861 (loses 5 of 136) inside his GreenGroup1 rush (event t7703, first spawn t6212, again
    # t8040); the eco spent $325 of it, t7954 loses 31, 58 lives lost in r7 and 54 in r8
    def _need_keep_rush_on(self) -> bool:
        """Behaviour key ``scan.need_keep_rush``; absent, on wherever ``scan.on`` is (pro.json)."""
        b = getattr(self, "behaviour", None) or {}
        v = b.get("scan.need_keep_rush")
        return bool(b.get("scan.on", False)) if v is None else bool(v)

    def _rush_open_since(self, obs: "Observation") -> int | None:
        """The open rush event's first spawn tick: the rush detector's current cluster made an event (its cost
        reached the threshold) and his last wave of it ended at most the detector's ``gap_ticks`` ago (a next wave
        within that gap joins the cluster: his sends still arriving). None: no open event."""
        rd = getattr(self, "rush", None)
        c = getattr(rd, "cluster", None)
        if not c or float(getattr(rd, "fired_cost", 0.0) or 0.0) <= 0.0:
            return None
        if int(obs.tick) - int(c[-1][1]) > int(getattr(rd, "gap_ticks", 180)):
            return None
        return int(c[0][0])

    def _scan_need_keep(self, obs: "Observation", cur: Any, need: Any) -> bool:
        """[scan.need_keep_rush] A scan need on a holding forecast while a rush event is open: kept as a reserve
        (``_need_kept``: :meth:`_fix_step` holds its cost, buys nothing while the scan holds; a failing forecast buys
        it on the defend path), one 'need kept' line per need. False: dropped as before."""
        if need.source != "scan" or not self._need_keep_rush_on():
            return False
        t0 = self._rush_open_since(obs)
        if t0 is None:
            return False
        key = (str(need.cand.label), int(need.created))
        if getattr(self, "_need_kept_logged", None) != key:
            self._need_kept_logged = key
            self.spend_stats["need_kept_rush"] = self.spend_stats.get("need_kept_rush", 0) + 1
            self.orders.append(f"t{obs.tick} r{obs.round} need kept: {need.cand.label} ${need.cand.cost:.0f} (scan "
                               f"held at t{cur.tick} but a rush event is open since t{t0}: his sends still arriving)")
        self._need_kept = key
        return True

    def _need_kept_hold(self, obs: "Observation", need: Any, act: Actuation) -> bool:
        """[scan.need_keep_rush] The kept scan need while the scan still holds: its cost left is held (reason
        ``need``: no eco / line step from that cash), nothing bought. False: not kept, or the scan fails again."""
        if getattr(self, "_need_kept", None) != (str(need.cand.label), int(need.created)):
            return False
        cur = getattr(self, "_scan", None)
        if cur is None or bool(getattr(cur, "failing", True)):
            self._need_kept = None
            return False
        left = max(0.0, float(need.cand.cost) - float(need.spent))
        act.hold(HoldAction(amount=left, until=None, reason="need", source=str(need.cand.label), gate=need.gate))
        return True

    def _needed_by(self, obs: "Observation", failing: Sequence[Any]) -> int:
        """The tick a fix for ``failing`` (vulnerability-report plans) is needed by: the earliest first purchase of
        those plans at their failing start offset (the opponent can commit the rush from then on; a rush already
        on our field: now)."""
        ticks = []
        for v in failing:
            p = v.plan
            o = v.outcome or v.base
            if p.spacing == "seen" or not p.purchase_ticks:
                ticks.append(int(obs.tick))
            else:
                ticks.append(int(p.purchase_ticks[0]) + int(o.offset if o is not None else 0))
        return min(ticks) if ticks else int(obs.tick)

    # ------------------------------------------------------------------ save for a kill (the kill curve's hold)
    def _survives_hold(self, obs: "Observation") -> bool:
        """The vulnerability side allows holding cash for a kill: no fix need, no no-fix danger, no rush response,
        and the latest report held (``safe``, or every failing plan accepted by the early rule); with the defence
        off there is no report to wait for."""
        if (self._need is not None and self._need.state != "react") or obs.tick <= self._danger_until:
            return False
        if self.reactions is not None and self.reactions.responding_at(obs.tick):
            return False
        if not self.scfg.defence:
            return True
        return self._threat_status in ("safe", "accept")

    def _save_for_kill(self, obs: "Observation", act: Actuation, apply: bool = True) -> HoldAction | None:
        """The save-for-kill hold (rung 4): None (none, or dropped now) or the :class:`HoldAction` applied. While
        held its cost is reserved (no eco, no line step from that cash); once our free cash pays it the kill think
        runs at once with the held plan first (:meth:`_kill_gate_check`), and the hold ends with that think's
        result.

        [train-macro] ``apply=False``: the conditions only (the option's start row, the drops); the hold is offered
        (returned, not applied) and :meth:`_hold_for_kill` applies it (the release, the statistics, the budget
        hold). ``apply=True`` is both back to back: the call before the split."""
        h = self._kill_hold
        if h is None:
            return None
        now = int(obs.tick)
        if not h.get("opt"):  # the option's start row (the hold is created by the kill curve think)
            h["opt"] = True
            h.setdefault("gate", GateRef("curve", f"curve@t{h['created']}", "robust"))
            self._option_row(obs, "start", "hold", f"hold:kill:{h['key']}", h["gate"],
                             f"robust kill in {h['level']} payouts, ready t{h['ready']}", h["cost"])
        why = ""
        if self._kill is not None or self._counter is not None or self._kill_pending is not None:
            why = "another kill is out"
        elif self._kill_pending_sig(obs) != h["sig"]:
            why = "opponent board changed"
        elif now > h["expires"]:
            why = "cash not there in time"
        elif not self._survives_hold(obs):
            why = "the vulnerability report does not clear the hold"
        if why:
            self._drop_kill_hold(obs, why)
            return None
        if not apply:
            return self._kill_hold_action(h)
        return self._hold_for_kill(obs, act)

    def _hold_for_kill(self, obs: "Observation", act: Actuation) -> HoldAction | None:
        """Apply the offered save-for-kill hold (:meth:`_save_for_kill` checked it on this decision): the release
        once our free cash pays it, the statistics, the :class:`HoldAction` on the budget."""
        h = self._kill_hold
        if h is None:
            return None
        now = int(obs.tick)
        free = act.budget.free
        if not h.get("released") and free >= float(h["cost"]) - 1e-9:
            h["released"] = now
            self._next_kill = now  # the kill think on the next decision, the held plan first
            self._kill_sig = None
            self.spend_stats["kill_released"] += 1
            self.orders.append(f"t{now} r{obs.round} save-for-kill release {h['key']} ${h['cost']:.0f}: cash there "
                               f"(held from t{h['created']})")
        self.spend_stats["kill_held"] += 1
        return act.hold(self._kill_hold_action(h))

    def _drop_kill_hold(self, obs: "Observation", why: str) -> None:
        h, self._kill_hold = self._kill_hold, None
        if h is not None:
            self.spend_stats["kill_hold_dropped"] += 1
            self.orders.append(f"t{obs.tick} r{obs.round} save-for-kill dropped {h['key']}: {why}")
            if h.get("opt"):
                self._option_row(obs, "end", "hold", f"hold:kill:{h['key']}", h.get("gate"), f"dropped: {why}",
                                 h["cost"])

    # ------------------------------------------------------------------ thinks
    def _belief(self, consumer: str = "vuln") -> Any:
        """The belief state of this decision; ``consumer`` "kill" funds the opponent (the kill finder's defender)
        with the cash upper bound (I4, :func:`.belief.build_belief`)."""
        from bloonsim.decision.belief import belief_from_match

        # act-fast §3 (one belief per decision cycle): inside ``act`` the belief of a consumer is built once and
        # shared by every think, the kill curve, the checkpoint schedule and the anytime loop of the decision (the
        # match state, the model and ``_react_now`` do not change between them; nothing mutates a belief in place:
        # every forker clones it). Outside ``act`` (warm-up, tools, tests) every call builds its own, as before.
        memo = self._belief_memo
        rn = self._react_now
        if memo is not None:
            hit = memo.get(consumer)
            if hit is not None and hit[0] is rn:
                if self.log is not None:
                    self.log.note_base(hit[1])  # the same state: the same base_state_hash for the next forks
                return hit[1]
        ms = belief_from_match(self._match, self._gd_(), self._me, self.model, self.scfg,
                               own_pending=rn, consumer=consumer)
        if memo is not None:
            memo[consumer] = (rn, ms)
        if self.log is not None:
            self.log.note_base(ms)  # the fork records' base_state_hash (the belief state, never the match: B4a)
        return ms

    def _audit(self) -> None:
        from bloonsim.decision.belief import audit_from_match

        audit_from_match(self.model, self._match)

    def _query(self, kind: str, state: Any, params: dict[str, Any], budget: Any = None, *, tick: int,
               applies_at: int | None = None, anytime: bool = False, stop: Any = None,
               note_sink: list[dict[str, Any]] | None = None) -> Any:
        """One query of the think group (:mod:`.queries`): ``params`` are the wrapped function's keyword arguments
        exactly as the think passed them before; ``budget`` is what the cycle granted (``queries.Budget``); the
        gate kinds take :attr:`rng_samples`. The forks run on the finders' executor with ``stop`` (None: the live
        deadline :attr:`should_stop`), and a light note of every query goes to ``note_sink`` (None:
        :attr:`queries`; reporting; the fork records are the result's). The run stages of the thinks call
        ``thinks.run_query``, the same wrapper without the player (decision/thinks.py)."""
        q = run_query(self._think_ctx(), kind, state, params, budget, tick=tick, applies_at=applies_at,
                      anytime=anytime, stop=self.should_stop if stop is None else stop)
        if note_sink is not None:
            note_sink.append({"tick": int(tick), **q.note()})
        elif len(self.queries) < self.scfg.kill_trace_max:
            self.queries.append({"tick": int(tick), **q.note()})
        return q

    # ------------------------------------------------------------------ think stages (decision/thinks.py)
    def _think_ctx(self) -> ThinkContext:
        """What a think's run stage may use: game data, the behaviour, the finders' executor (behind
        :class:`_ForkGuard` with ``_decider_forks_forbidden``), the vote size."""
        forks = self._forks
        if self._decider_forks_forbidden and forks is not None:
            forks = _ForkGuard(forks, self)
        return ThinkContext(gd=self._gd_(), behaviour=self.behaviour, forks=forks, rng_samples=int(self.rng_samples))

    def _think_policy(self) -> Any:
        """A copy of the live reaction policy for a think's run (prep): ``fork_copy`` plus the live policy's eco
        stream and eco memory, which ``fork_copy`` leaves empty (``vulnfinder.eco_stream`` reads the stream from the
        policy the finder is given). Its fork copies equal the live policy's."""
        pol = self.reactions
        if pol is None:
            return None
        cp = pol.fork_copy()
        cp.stream = list(pol.stream)
        cp.seen = list(pol.seen)
        return cp

    def _base_hash(self) -> Any:
        """The decision log's last noted ``base_state_hash`` (prep: the belief the think runs on)."""
        return getattr(self.log, "_base_hash", None) if self.log is not None else None

    def _add_notes(self, notes: Sequence[dict[str, Any]]) -> None:
        for n in notes:
            if len(self.queries) < self.scfg.kill_trace_max:
                self.queries.append(n)

    def _reserve(self, think: str, forks: int, ticks: int | None) -> None:
        """Deferred: a think's grant is reserved on the cycle at prep (the cycle never sees its consumption)."""
        if self._deferred and self._cycle is not None:
            self._cycle.spend(think, int(forks), int(ticks or 0))

    def _launch(self, obs: "Observation", tk: Any, inp: ThinkInput, run: Any, finish: Any) -> None:
        """A prepped think: inline, its run and finish now (the order of every append as before this branch);
        deferred, its run submitted to :attr:`think_runner` (the finish at its ready act, :meth:`_collect`)."""
        ctx = self._think_ctx()
        if not self._deferred:
            finish(obs, inp, run(inp, self.should_stop, ctx), None)
            return
        if tk.kind != SPEC_KIND and self.spec is not None and self.spec.inflight:
            # [speculate] a triggered think always wins: the queued / running speculation forks are dropped
            self._cancel_thinks({SPEC_KIND})
        self._think_pending[tk.query_id] = (tk, inp, finish)
        self.act_launched.append(tk)
        sstop = self.should_stop
        ex = ctx.forks

        def fn(stop: Any) -> Any:
            s0 = pool_snapshot(ex)
            out = run(inp, stop if stop is not None else sstop, ctx)
            out.pool = pool_delta(s0, pool_snapshot(ex))
            return out

        self.think_runner.submit(tk, fn)

    def _collect(self, obs: "Observation") -> None:
        """Deferred: finish every submitted think whose result the runner has with ``ready_tick <= obs.tick``, in
        submit order (each finish appends its ``_Due`` with ``ready = ticket.ready_tick``: ``_apply_due`` applies it
        in this act). ``late_ticks`` = this act - the first act at or after the ready tick that missed the result."""
        if not self._deferred or not self._think_pending:
            return
        from bloonsim.decision.forkpool import ForkPoolError

        now = int(obs.tick)
        got = self.think_runner.ready(now)
        back = {t.query_id for t, _o, _tm in got}
        for qid, (t, _i, _f) in self._think_pending.items():
            if t.ready_tick <= now and qid not in back:
                self._think_first_due.setdefault(qid, now)
        hard = None
        for t, out, tm in got:
            entry = self._think_pending.pop(t.query_id, None)
            if entry is None:
                continue
            _tk, inp, finish = entry
            tm = tm if tm is not None else ThinkTiming()
            tm.finish_tick = now
            tm.late_ticks = max(0, now - self._think_first_due.pop(t.query_id, now))
            if tm.error is not None:
                if isinstance(out, ForkPoolError):
                    why = soft_native_error(out)
                    if why is None:
                        hard = hard or out
                    else:  # [dec-native-guard] a refused spec / UpgradeTower: the think is lost, not the act
                        self._think_soft_error(obs, t.kind, why)
                self._think_error(obs, t, out, inp)
                self.act_finished.append((t, tm, {"forks": None, "ticks": None, "pool": None}))
                continue
            n0 = len(self.thinks)
            finish(obs, inp, out, tm)
            for rec in self.thinks[n0:]:
                rec.query_id, rec.launch_tick, rec.ready_tick = t.query_id, t.launch_tick, t.ready_tick
                rec.finish_tick, rec.late_ticks, rec.run_ms, rec.wait_ms = now, tm.late_ticks, tm.run_ms, tm.wait_ms
                rec.yielded_for = getattr(tm, "yielded_for", None)
                if rec.yielded_for is not None:  # the queue's cost in the record (declog "answer")
                    rec.outcome = f"{rec.outcome} [yielded for {rec.yielded_for}]"
            if t.kind == "scan" and (tm.stopped or (not getattr(out.answer, "table", None)
                                                    and int((inp.fin or {}).get("n", 0)) > 0)):
                self._scan_search_sig = None  # a scan that forked nothing is relaunched on the next decision
            self.act_finished.append((t, tm, {"forks": out.forks, "ticks": out.ticks, "pool": out.pool}))
        if hard is not None:
            raise hard  # a fork needed the Python engine, a worker died, a stale build: as inline

    def _think_error(self, obs: "Observation", tk: Any, exc: Any, inp: Any = None) -> None:
        if tk.kind == SPEC_KIND:  # [speculate] a lost speculation fork: its key may be queued again
            if self.spec is not None and inp is not None:
                self.spec.fail(inp.extra["item"].key)
            return
        if tk.kind in ("threat", "event"):
            self._threat_busy = False
        elif tk.kind == "scan":
            self._scan_busy = False
        elif tk.kind in ("kill", "counter"):
            self._kill_busy = False
        elif tk.kind == "survive" and self._counter is not None:
            self._counter["checking"] = False
        from bloonsim.decision.forkpool import ForkPoolError

        if isinstance(exc, ForkPoolError):
            return
        self._note(f"tick {obs.tick}: search failed: think {tk.query_id}: {type(exc).__name__}: {exc}")
        self.orders.append(f"t{obs.tick} search_error {type(exc).__name__}")

    # ------------------------------------------------------------------ refused native specs (dec-native-guard)
    def _native_refusal(self, belief: Any) -> Any:
        """Why no fork of a think on ``belief`` can run natively, decided before any fork (one ``check_supported``
        walk of the belief's towers and tasks plus its pending upgrades; docs/simulator/NATIVE_GAPS_2026-10-22.md
        §5 (B)): a ``spec`` reason (a tower whose spec, or whose list aircraft's spec, the C++ engine refuses: Heli
        Pilot x/4, Cobra 2/x and x/2) or an ``action`` reason (a pending UpgradeTower into such a tier). None = the
        forks may run; every other reason kind is left to the forks (a ``NativeRequired`` there stays a hard error).
        Memoised per belief object within one act; None without the extension."""
        from bloonsim.fast import FallbackReason, available

        if belief is None or not available():
            return None
        memo = self._native_memo
        hit = memo.get(id(belief))
        if hit is not None and hit[0] is belief:
            return hit[1]
        from bloonsim.fast.bridge import check_supported, upgrade_native

        gd = self._gd_()
        try:
            r = check_supported(belief, gd)
        except Exception:  # noqa: BLE001 - robustness: the forks decide (as before this check)
            r = None
        why = r if r is not None and getattr(r, "kind", "") == "spec" else None
        if why is None:
            after: dict[tuple[int, int], tuple[str, tuple[int, ...]]] = {}
            for sa in sorted(getattr(belief, "pending_actions", ()) or (), key=lambda x: int(x.tick)):
                a = sa.action
                if not isinstance(a, UpgradeTower):
                    continue
                key = (int(sa.player) & 1, int(a.tower_id))
                cur = after.get(key)
                if cur is None:
                    t = belief.sides[key[0]].towers.get(key[1])
                    if t is None:
                        continue
                    cur = (str(t.type_name), tuple(t.upgrade_seq))
                if not upgrade_native(gd, cur[0], cur[1], int(a.path)):
                    why = FallbackReason("action", f"UpgradeTower {cur[0]}{cur[1]} path {int(a.path)} pending (the "
                                                   "upgraded spec does not compile or its lifecycle is not native)",
                                         key[1])
                    break
                after[key] = (cur[0], cur[1] + (int(a.path),))
        memo[id(belief)] = (belief, why)
        return why

    def _native_log(self, obs: "Observation", what: str, label: str) -> None:
        """One order line (and note) per distinct (what, reason) per match; tower ids are left out of the key."""
        import re

        key = (what, re.sub(r" \(tower \d+\)", "", str(label)))
        if key in self._native_logged:
            return
        self._native_logged.add(key)
        msg = f"t{obs.tick} r{obs.round} {what}: {label}"
        self.orders.append(msg)
        self._note(msg)

    def _think_unsupported(self, obs: "Observation", kind: str, why: Any) -> None:
        """A think of ``kind`` not launched: its belief is refused natively (:meth:`_native_refusal`). No fork, no
        budget, no ``_Due``: the previous verdict stands; the think's timer advances as if it had run."""
        self.think_unsupported[kind] = self.think_unsupported.get(kind, 0) + 1
        self._native_log(obs, "think unsupported (no fork, previous verdict kept)",
                         why.label if hasattr(why, "label") else str(why))

    def _think_soft_error(self, obs: "Observation", kind: str, why: str) -> None:
        """A think of ``kind`` lost to a fork's refused spec / UpgradeTower (``thinks.soft_native_error``): counted
        and logged; the act goes on."""
        self.think_soft_errors[kind] = self.think_soft_errors.get(kind, 0) + 1
        self._native_log(obs, "think lost to a refused native spec (soft error)", why)

    # ------------------------------------------------------------------ [speculate] background speculation
    def _spec_sig(self, obs: "Observation") -> tuple:
        """The position of a decision, raw (speculate.signature's shape): (round, his board, his cash, his lives, our
        board, our cash). A cached verdict serves when ``speculate.same_position`` of its kind holds (e10_match11:
        the cash // 250 buckets moved with every eco send / banana and the kill pending waited for a payout, so the
        send-time re-check never matched: 101 reads, 0 hits)."""
        from bloonsim.decision.speculate import board_hash

        opp = obs.opponent
        return (int(obs.round), board_hash(getattr(getattr(obs, "opponent_board", None), "towers", None)),
                round(float(getattr(opp, "cash", 0) or 0), 2), int(getattr(opp, "lives", 0) or 0),
                board_hash(getattr(obs.my_board, "towers", None)), round(float(obs.me.cash or 0), 2))

    def _spec_read_kw(self, obs: "Observation") -> dict[str, Any]:
        """The kill think's read-first keywords (``find_kill(cache=, sig=, now=)``: its robust stage serves a plan x
        set from a fresh speculation verdict of the same position); {} without speculation (deferred only)."""
        if self.spec is None or not self._deferred:
            return {}
        return {"cache": self.spec, "sig": self._spec_sig(obs), "now": int(obs.tick)}

    def _spec_wants(self, kind: str) -> bool:
        """``speculate.kinds`` lets ``kind`` be queued (no list: every kind)."""
        ks = getattr(self.spec, "kinds", None)
        return ks is None or kind in ks

    def _spec_held(self, obs: "Observation", label: Any) -> str | None:
        """The first reaction set whose fresh cached verdict for kill plan ``label`` is "held" ("" = no reaction);
        None when none is."""
        from bloonsim.decision.speculate import kill_key

        sig = self._spec_sig(obs)
        for rs in getattr(self, "_spec_sets", None) or ((),):
            v = self.spec.get(kill_key(label, rs), int(obs.tick), sig=sig)
            if v is not None and v.verdict == "held":
                return "+".join(rs)
        return None

    def _spec_step(self, obs: "Observation") -> None:
        """At the end of the act (deferred only, ``speculate.on``): the queue re-fed, the idle workers filled while
        no triggered think is queued or running, one speculation row in ``orders``."""
        if self.spec is None or not self._deferred:
            return
        try:
            items = self._spec_items(obs)
        except Exception as e:  # noqa: BLE001 - a speculation item builder never costs the act its thinks / log
            items = []
            self.orders.append(f"t{obs.tick} r{obs.round} speculate items error {type(e).__name__}: {e}")
        self.spec.refresh(int(obs.tick), self._spec_sig(obs), items)
        if not self.think_runner.busy(set(THINK_KINDS)):
            for tk, inp, run, finish in self.spec.launch(int(obs.tick)):
                self._launch(obs, tk, inp, run, finish)
        self.orders.append(self.spec.log_line(obs))

    def _spec_items(self, obs: "Observation") -> list[Any]:
        """The questions of this decision: kill = the last kill think's top-K plans (kill first, most lives) x no
        reaction and every robust set of a KillFinder on the belief now; survive = the scan table's first purchases
        (path chains and tier 4 included) at the depth stage's horizon. Threat / eco items: not built yet."""
        from bloonsim.decision.speculate import SpecItem, kill_key, survive_key

        items: list[Any] = []
        sig = self._spec_sig(obs)
        cash = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)
        res = getattr(self, "_kill_last", None)
        if res is not None and self.scfg.kill_finder:
            ev = sorted((v for v in res.evaluated if v.verdict not in ("pruned", "error")),
                        key=lambda v: (v.verdict != "kill", -int(v.lives_taken), float(v.plan.cost)))
            ev = ev[:int(self.behaviour.get("speculate.kill_top", 6))]
            if ev:
                kf = self._spec_finder(obs, sig)
                self._spec_sets = ((),) + tuple(tuple(s) for s in kf.robust_sets())
                for v in ev:
                    cost = float(v.plan.cost)
                    close = 1.0 if cost <= cash else max(0.1, cash / max(1.0, cost))
                    for rs in self._spec_sets:
                        items.append(SpecItem("kill", kill_key(v.plan, rs), (), (
                            lambda ctx, stop, p=v.plan, r=rs, lt=v.leak_tick: kf.fork(kf.kill_job(p, r, leak_hint=lt))),
                            closeness=close, note=f"{v.plan.key} vs {'+'.join(rs) or 'none'}"))
        scan = getattr(self, "_spec_scan", None)
        if scan is not None and self._spec_wants("survive"):
            from bloonsim.decision.vulnfinder import _granted, _scan_forker

            belief, cands, horizon, scash, deep = scan
            hz = int(round(horizon * (deep if deep > 1.0 else 2.0)))
            me, gd, strip = obs.player, self._gd_(), self.scfg.strip_other
            t0 = int(belief.tick)
            for c in cands[:int(self.behaviour.get("speculate.survive_top", 8))]:
                def job(ctx: Any, stop: Any, c=c) -> Any:
                    vf = _scan_forker(_granted(belief, me, float(c.cost) - scash), me, gd, hz, c.actions,
                                      strip_attacker=strip, executor=ctx.forks)
                    try:
                        return vf.fork(vf.vuln_job(None, None, set_key="scan|" + str(c.label) + "|deep",
                                                   end_tick=t0 + hz))
                    finally:
                        vf.close()
                cost = float(c.cost)
                items.append(SpecItem("survive", survive_key(c.label, hz), (), job,
                                      closeness=1.0 if cost <= cash else max(0.1, cash / max(1.0, cost)),
                                      note=str(c.label), cost=cost))
        if self._spec_wants("threat") or self._spec_wants("eco"):
            items.extend(self._spec_threat_eco(obs, cash))
        return items

    def _spec_threat_eco(self, obs: "Observation", cash: float) -> list[Any]:
        """Threat items: his next-round plans of the last threat think (``rushes.upcoming_round`` = next round; the
        reserve plan ``threats.reserve_target`` first, at most ``speculate.threat_top``) against our board plus the
        threat reserve's defence (none set: no purchase). Eco items: the tier-4 continuation step and the next tier
        of our dearest farm, each bought at the fork point and judged against the reserve plan (else his cheapest
        next-round plan)."""
        from bloonsim.decision.rushes import upcoming_round
        from bloonsim.decision.speculate import eco_item, threat_item
        from bloonsim.decision.threats import reserve_plan, reserve_target
        from bloonsim.decision.vulnfinder import _scan_forker
        from bloonsim.match.actions import UpgradeTower

        th = getattr(self, "_spec_threat", None)
        if th is None:
            return []
        belief, rep, cands, rnd = th
        nxt = int(rnd) + 1
        vs = [v for v in getattr(rep, "vulns", ()) or () if upcoming_round(v.plan) == nxt]
        if not vs:
            return []
        rp = reserve_plan(nxt, float(self.behaviour.get("threat.profile_pct", 10.0)),
                          int(self.behaviour.get("threat.profile_min_rushes", 20)))
        rkey = reserve_target(rep, rp)[0] if rp is not None else None
        vs.sort(key=lambda v: (v.plan.key != rkey, float(getattr(v.plan, "cost", 0.0) or 0.0)))
        me, gd, strip = obs.player, self._gd_(), self.scfg.strip_other
        his = float(getattr(obs.opponent, "cash", 0.0) or 0.0)
        tr = getattr(self, "threat_reserve", None)
        res_c = next((c for c in cands if tr is not None and str(c.label) == str(tr.defence)), None)
        res_acts = tuple(res_c.actions) if res_c is not None else ()

        def fork(plan: Any, acts: Sequence[Any], tag: str) -> Any:
            def run() -> Any:
                vf = _scan_forker(belief, me, gd, int(self._spec_hz(plan)), acts, strip_attacker=strip,
                                  executor=self._spec_executor)
                try:
                    return vf.fork(vf.vuln_job(plan, None, set_key=f"spec|{tag}|{plan.key}"))
                finally:
                    vf.close()
            return run

        self._spec_executor = self._think_ctx().forks
        out: list[Any] = []
        for v in vs[:int(self.behaviour.get("speculate.threat_top", 4))]:
            out.append(threat_item(fork(v.plan, res_acts, "threat"), v.plan, his_cash=his,
                                   reserve=getattr(res_c, "label", None)))
        worst = vs[0].plan
        moves: list[tuple[str, Any, float]] = []
        if self._tier4_on():
            t4 = self._tier4_next(obs)
            if t4 is not None:
                moves.append((f"tier4 {t4[0]}:{t4[1]}", UpgradeTower(int(t4[0]), int(t4[1])), float(t4[2])))
        farms = [t for t in self._my_towers(obs) if t.type_name == "BananaFarm"]
        if farms:
            f = max(farms, key=lambda t: (int(t.p1) + int(t.p2), -int(t.id)))
            moves.append((f"farm {f.id} next tier", UpgradeTower(int(f.id), 0 if int(f.p1) >= int(f.p2) else 1),
                          0.0))
        for label, a, cost in moves:
            out.append(eco_item(fork(worst, (a,), "eco"), label, cost=cost, cash=cash))
        return out

    def _spec_hz(self, plan: Any) -> int:
        """A threat / eco speculation fork's horizon: the plan's last purchase + the kill window (ticks from now)."""
        pts = tuple(getattr(plan, "purchase_ticks", ()) or ())
        t0 = int(getattr(plan, "tick0", 0) or 0)
        return max(60, (int(pts[-1]) - t0 if pts else 0) + int(round(float(self.scfg.kill_sim_s) * 60)))

    def _spec_finder(self, obs: "Observation", sig: tuple) -> Any:
        """The speculation's KillFinder on the belief now (the send-time re-check's keywords), one per signature."""
        memo = getattr(self, "_spec_kf", None)
        if memo is not None and memo[0] == sig:
            return memo[1]
        from bloonsim.decision.killfinder import KillFinder

        cfg = self.scfg
        kw = dict(sim_s=cfg.kill_sim_s, lives_margin=cfg.kill_finder_margin, reactions=self._kill_reactions(),
                  assume_ready=cfg.kill_finder_assume_ready, strip_attacker=cfg.strip_other,
                  **self._defender_model(obs))
        kf = KillFinder(self._belief("kill"), 1 - obs.player, self._gd_(), executor=self._think_ctx().forks, **kw)
        self._spec_kf = (sig, kf)
        return kf

    def _cancel_thinks(self, kinds: set[str]) -> None:
        """Deferred: drop the queued / running / finished-not-applied thinks of ``kinds`` (a rush event supersedes
        them); a cancelled think applies nothing."""
        if not self._deferred:
            return
        for t in self.think_runner.cancel(set(kinds)):
            entry = self._think_pending.pop(t.query_id, None)
            if entry is None:
                continue
            if t.kind == SPEC_KIND and self.spec is not None:
                self.spec.fail(entry[1].extra["item"].key)
            self._think_first_due.pop(t.query_id, None)
            self.act_finished.append((t, ThinkTiming(cancelled=True), {"forks": None, "ticks": None, "pool": None}))
            self.think_cancelled.append(t)

    def _lattice(self, state: Any, sender: int, tick: int, **kw: Any) -> Any:
        """A LATTICE query (``rushes.lattice_for_state(state, sender, gd, **kw)``): the ``Lattice``. [dec-rush] Our
        own lattice (the kill gate, the kill think, the kill curve) leaves out the sets the game refused as locked
        (:meth:`_locked_sets`): no rush is planned from a send the game will not take."""
        own = self._me is not None and int(sender) == int(self._me)
        locked = self._locked_sets() if own else frozenset()
        if locked:
            kw = {**kw, "exclude": locked}
        if own:
            kw = self._own_lattice_kw(kw)
        return self._query("LATTICE", state, {"sender": int(sender), **kw}, tick=tick).answer.lattice

    # ------------------------------------------------------------------ [dec-powers] powers in the kill and the scan
    def _boost_variants_kw(self) -> dict[str, Any]:
        """Behaviour key ``powers.boost_variants`` (pro.json): a Bloon Boost variant of a loadout
        (BloonPower_ImprovedBoost: E10 match 4's) is that player's Bloon Boost in the lattices and the forks; absent =
        BloonPower_Boost only (the rule before)."""
        return {"boost_variants": True} if self.behaviour.get("powers.boost_variants", False) else {}

    def _boost_name(self, obs: Any = None) -> str:
        """Our Bloon Boost power's name: with ``powers.boost_variants`` the loadout's (``rushes.BOOST_POWERS``, from
        the Observation's power trackers), else ``power_names.bloon_boost`` (BloonPower_Boost)."""
        name = self.cfg.power_names.bloon_boost
        if not self._boost_variants_kw():
            return name
        from bloonsim.decision.rushes import boost_power_of_names

        powers = getattr(getattr(obs, "me", None), "powers", None) or ()
        return boost_power_of_names([p.power for p in powers], self._gd_()) or name

    def _power_step(self, obs: "Observation") -> None:
        """[dec-powers] Both sides' powers at this decision (the Observation's trackers: type, uses left, cooldown
        left): the row :meth:`power_row` (in the kill scan's row every decision), a ``powers:`` order line whenever a
        power's uses or readiness changed, and the tick of our last power use (a use left fewer: the rules' global
        power lock, ``PowerGlobalCooldown`` 4 s in Arena, follows it; the Observation has no lock field)."""
        #: this decision's burst inputs with their intended ticks ((tick, kind, name); ``SendPlanAction._emit_burst``):
        #: the data the live executor paces the kill order's inputs by
        self.burst_out: list[tuple[int, str, str]] = []
        cur = {}
        for side, pv in (("me", obs.me.powers), ("them", obs.opponent.powers)):
            cur[side] = tuple((str(p.power), int(p.uses_left), round(float(p.ready_in), 1)) for p in (pv or ()))
        prev = getattr(self, "_power_prev", None)
        if prev is not None:
            was = {n: u for n, u, _ in prev.get("me", ())}
            if any(n in was and u < was[n] for n, u, _ in cur["me"]):
                self._power_used_tick = int(obs.tick)
        ready = {s: tuple((n, u, r <= 0.0) for n, u, r in cur[s]) for s in cur}
        if self.behaviour.get("powers.log", False) and (prev is None or ready != getattr(self, "_power_ready", None)):
            def txt(rows: Sequence[tuple[str, int, float]]) -> str:
                return ", ".join(f"{n.split('_', 1)[-1]} {u} left " + ("ready" if r <= 0 else f"in {r:.1f}s")
                                 for n, u, r in rows) or "none"

            lock = self._power_lock_left(obs)
            self.orders.append(f"t{obs.tick} r{obs.round} powers: ours {txt(cur['me'])}"
                               + (f" (global lock {lock:.1f}s)" if lock > 0 else "") + f"; his {txt(cur['them'])}")
        self._power_prev, self._power_ready = cur, ready

    def _eco_boost(self, obs: "Observation", out: Sequence[Any] = (), react: Sequence[Any] = ()) -> str | None:
        """[dec-powers-2] The eco policy's Eco Boost (behaviour ``eco.boost``): the power to fire now, or None.

        Pro data (``power_use.json`` ``eco_boost``, 285 pro matches: 457 uses by 166 holders, Super Eco Boost 303,
        Dual 139): the n-th use comes at round p50 4 / 7 / 10 (p25 3 / 5 / 7), with $459 / $620 / $760 cash on hand
        and $262 / $302 / $380 income (p50), 49 s apart (p50), 40% of them inside a rush window against the user. The
        family adds k x the round number to the income for the rest of the match (k = 4 / 5 / 6 / 3, Eco / Improved /
        Super / Dual; ``engine.tasks.powers_economy``) and costs no cash, so the gain over its duration
        (k x round per payout, every payout left) is always above its cost; what it can cost is the 4 s global power
        lock against a defensive power. The rule: our Eco Boost family power with a use left, off cooldown, no global
        lock and no power pending or issued this decision; the round at least the pros' p50 round of this use; not
        in danger (no failing survival scan, no fix need, no reaction this decision, lives at the scan's floor or
        above). One ``eco boost:`` order line per use."""
        if not self.behaviour.get("eco.boost", False):
            return None
        from bloonsim.decision import power_use as PU

        pv = next((p for p in (obs.me.powers or ()) if p.power in PU.ECO_BOOSTS), None)
        if pv is None or int(pv.uses_left) <= 0 or float(pv.ready_in) > 0.0:
            return None
        if self._power_lock_left(obs) > 0.0 or self._pending_kind("power") or any(
                getattr(p, "kind", "") == "power" for p in out):
            return None
        pd = self._gd_().powers.get(pv.power)
        count = int(pd.count) if pd is not None and pd.count else 3
        ordinal = max(0, count - int(pv.uses_left)) + 1
        rnd = int(obs.round)
        at = PU.eco_boost_round(ordinal)
        if at is None or rnd < at:
            return None
        cur = self._scan
        if (cur is not None and cur.failing) or self._need is not None or react \
                or int(obs.me.lives or 0) < self._power_lives_floor():
            return None
        k = PU.ECO_BOOST_PER_ROUND.get(pv.power, 0.0)
        self.orders.append(f"t{obs.tick} r{rnd} eco boost: {pv.power.split('_', 1)[-1]} use {ordinal} of {count} "
                           f"(the pros' p50 round {at}): income +${k * rnd:.0f} a payout for the rest of the match")
        return pv.power

    def _power_lock_left(self, obs: "Observation") -> float:
        """Seconds of the rules' global power lock left after our last power use (0 when none is known)."""
        t = getattr(self, "_power_used_tick", None)
        if t is None:
            return 0.0
        gcd = float(getattr(self._gd_().rules, "power_global_cooldown", 0.0) or 0.0)
        return max(0.0, gcd - (int(obs.tick) - int(t)) * float(self._dt()))

    def power_row(self, obs: "Observation") -> dict[str, Any]:
        """Both sides' powers (name, uses left, seconds to ready) and our global lock left: the kill scan row's."""
        prev = getattr(self, "_power_prev", None) or {}
        return {"me": [list(r) for r in prev.get("me", ())], "them": [list(r) for r in prev.get("them", ())],
                "lock": round(self._power_lock_left(obs), 2), "boost": self._boost_name(obs)}

    def _kill_reactions(self) -> tuple[str, ...]:
        """The opponent's reactions the kill forks model (``SearchConfig.kill_finder_reactions``) and, with behaviour
        ``kill.his_powers``, ``powers``: every other defensive power of his (E10 match 4: Exploding Mega Pineapples,
        15 uses; the reaction set ignored it) at the reaction delay or when ready (``killfinder`` "powers")."""
        out = tuple(r.strip() for r in self.scfg.kill_finder_reactions.split(",") if r.strip())
        if self.behaviour.get("kill.his_powers", False) and "powers" not in out:
            out = out + ("powers",)
        return out

    def _kill_variant_kw(self, lat: Any) -> dict[str, Any]:
        """The kill think's power / modifier steps (``killfinder.find_kill``): behaviour ``kill.variants`` (N > 0:
        the N closest plans again with our boost and the camo / regrow modifiers, ``Lattice.variant_plans``) and
        ``kill.boost_twin`` (a boosted kill is replaced by its unboosted twin when that kills no later). None: {}."""
        out: dict[str, Any] = {}
        n = int(self.behaviour.get("kill.variants", 0) or 0)
        if n > 0 and lat is not None and hasattr(lat, "variant_plans"):
            out.update(variants=lat.variant_plans, variant_top=n)
        if self.behaviour.get("kill.boost_twin", False):
            out["boost_twin"] = True
        return out

    def _burst_mode(self) -> str:
        """Behaviour key ``kill.burst`` (pro.json "pro"): our kill lattice's pair compositions in the pros' order (the
        MOAB-class send first), its all-out spacing replaced by the pros' gaps (``human``: ``decision.burst``), the
        kill order issued as one burst (the boost just before the sends, never alone; the schedule as data for the
        executor). Absent = the rule before."""
        return str(self.behaviour.get("kill.burst", "") or "")

    def _own_lattice_kw(self, kw: dict[str, Any]) -> dict[str, Any]:
        """Our kill lattice's options under the pro keys (none: ``kw`` unchanged): ``kill.burst`` "pro" (pair order,
        ``allout`` -> ``human``), ``kill.board_camo`` (no camo variant against a board whose every popping tower sees
        camo), ``powers.boost_variants``."""
        out = dict(kw)
        if self._burst_mode() == "pro":
            out["order"] = "pro"
            sp = out.get("spacing_options")
            if isinstance(sp, str):
                items = [s.strip() for s in sp.split(",") if s.strip()]
                out["spacing_options"] = ",".join(dict.fromkeys("human" if s in ("allout", "burst") else s
                                                                for s in items))
        if self.behaviour.get("kill.board_camo", False):
            out["board_camo"] = True
        out.update(self._boost_variants_kw())
        return out

    def _locked_sets(self) -> frozenset[str]:
        """[dec-rush] The bloonsets the live game refused as locked (``send_locked`` from the UI tree) and that are
        still blocked (:meth:`EnactMemory.locked_sets`); empty in a headless match (no enactor results)."""
        m = self.enact
        return frozenset(m.locked_sets()) if m.active else frozenset()

    def _think(self, obs: "Observation", event: Any = None) -> None:
        """The thinks due in this decision cycle, in the order of ``forkpool.think_order`` (``fork_priority``),
        sharing one fork / tick budget (``fork_cycle_forks`` / ``fork_cycle_ticks``; DESIGN.md "Fork executor and
        budgets"). ``event``: a rush event at this decision (:meth:`_rush_event`): both thinks run now, whatever
        their timers, signatures and pending results say (an event think supersedes a pending periodic result), the
        vulnerability re-check first."""
        from bloonsim.decision.forkpool import CycleBudget, think_order

        cfg = self.scfg
        self._cycle = CycleBudget(max_forks=cfg.fork_cycle_forks or None, max_ticks=cfg.fork_cycle_ticks or None)
        self._think_tick = int(obs.tick)  # a kill dropped after this (_drop_kill) relaunches its think at once
        at_risk = (not self._threat_safe or obs.tick <= self._danger_until
                   or (self.reactions is not None and self.reactions.responding_at(obs.tick)))
        if event is not None:  # the event thinks supersede pending results of the same finder
            drop: set[str] = set()
            if cfg.defence and cfg.vuln_finder:
                drop |= {"vuln", "threat"}
                self._threat_busy = False
            if cfg.attack and cfg.kill_finder:
                drop |= {"kill", "counter"}
                self._kill_busy = False
            self._due = [d for d in self._due if d.kind not in drop]
            if self._deferred:  # the superseded thinks in flight (queued, running, finished-not-applied)
                kinds = {"loop"}
                if cfg.defence and cfg.vuln_finder:
                    kinds |= {"threat", "event"}
                if cfg.attack and cfg.kill_finder:
                    kinds |= {"kill", "counter", "curve"}
                self._cancel_thinks(kinds)
        c = self._counter
        if (event is None and c is not None and not c["verified"] and not c.get("checking")
                and cfg.defence and cfg.vuln_finder
                and (c.get("checked_at") is None or obs.tick - c["checked_at"] >= cfg.latency_ticks)):
            # a counter-rush waits for a verdict that we survive: the survival re-check of the field, first in the
            # cycle (at once, then at most every latency_ticks)
            c["checking"], c["checked_at"] = True, obs.tick
            if self._vuln_think(obs, c["event"], survive=True) is False:
                c["checking"] = False  # unsupported natively: re-checked after latency_ticks
        for kind in think_order(cfg.fork_priority, kill_hot=self._kill_hot, at_risk=at_risk,
                                rush_event=event is not None):
            if kind == "threat":
                self._threat_step(obs, event)
            else:
                self._kill_step(obs, event)
        # the cycle's spending goes to cycle_log in _act, after the anytime loop (decision/verdicts.py) spent too

    def _threat_step(self, obs: "Observation", event: Any = None) -> None:
        cfg = self.scfg
        dt = self._dt()
        kind = self._regime_kind()
        if kind != getattr(self, "_regime_seen", None):
            # the cash model switched regime (DESIGN 9.1): into "banking" the vulnerability check is due now (its skip
            # signature and the kill gate's carry the regime, so neither reuses a verdict from the other regime)
            if getattr(self, "_regime_seen", None) is not None and kind.endswith("banking"):
                self._next_threat = min(self._next_threat, obs.tick)
            self._regime_seen = kind
        if cfg.vuln_finder and (self._cycle.exhausted or self._stopped()):
            return  # the cycle's budget (or the live deadline) went: the threat think runs at the next act
        if event is not None and cfg.defence and cfg.vuln_finder and not self._threat_busy:
            # the re-check against the wave on the field, now (not busy when unsupported natively: nothing launched)
            self._threat_busy = self._vuln_think(obs, event) is not False
            self._next_threat = obs.tick + int(round(cfg.threat_period_s / dt))
            return
        if cfg.threat_schedule == "checkpoints":
            # [train-macro] the thinks-off schedule: one periodic think at the first decision of every calendar round
            # (the first one the think is not busy at), none between them; rush events above as today
            rnd = int(obs.round)
            if (cfg.defence and cfg.vuln_finder and not self._threat_busy and rnd >= cfg.threat_from_round
                    and rnd != self._threat_cp_round and rnd in self._checkpoint_rounds()):
                self._threat_cp_round = rnd
                self._threat_busy = self._vuln_think(obs) is not False
            return
        if cfg.threat_schedule != "periodic":
            raise ValueError(f"threat_schedule must be 'periodic' or 'checkpoints', got {cfg.threat_schedule!r}")
        if (cfg.defence and cfg.vuln_finder and not self._threat_busy and obs.round >= cfg.threat_from_round
                and obs.tick >= self._next_threat and not self._skip_threat(obs)):
            self._threat_busy = self._vuln_think(obs) is not False
            self._next_threat = obs.tick + int(round(cfg.threat_period_s / dt))

    # ------------------------------------------------------------------ [dec-defence] the field survival scan
    def _scan_on(self) -> bool:
        """Behaviour key ``scan.on`` (``pro.json``: on; absent = off, every other behaviour unchanged), the defence on
        and the player bound to a match (the belief the fork starts from)."""
        return bool(self.behaviour.get("scan.on", False)) and bool(self.scfg.defence) and self._match is not None

    def _scan_powers_on(self) -> bool:
        """Behaviour key ``scan.powers`` (pro.json): the survival scan's purchase search also tries our ready defensive
        powers and tower abilities (:meth:`_power_candidates`); absent = purchases only (the rule before)."""
        return bool(self.behaviour.get("scan.powers", False))

    def _power_candidates(self, obs: "Observation", belief: Any) -> list[Any]:
        """[dec-powers] The survival scan's free holds (cost 0 cash, a power use or an ability): each defensive power
        of ours (Tower / Track category, self-targeted, run natively by the forks) with a use left, off cooldown now
        (the Observation's ``ready_in``; a power cooling down is never offered) and no global power lock left, placed
        track powers at ``reactions.track_point`` (the policy's spot near the exit of our sent route); and every ready
        ability of our towers together (``abilities``). Labels ``power:<name>`` / ``abilities``; ``kind`` "power" /
        "ability" (the scan prefers an ability, then a power, then a purchase: ``vulnfinder.scan_fix``)."""
        from bloonsim.decision.reactions import DEFENSIVE_CATEGORIES, ReactionConfig, track_point
        from bloonsim.decision.search import DefenceCandidate
        from bloonsim.fast.powers import native_power
        from bloonsim.match.actions import ActivatePower, UseAbility

        gd = self._gd_()
        me = obs.player
        out: list[Any] = []
        if self._power_lock_left(obs) <= 0.0 and not self._pending_kind("power"):
            sd = belief.sides[me]
            for pv in obs.me.powers or ():
                pd = gd.powers.get(pv.power)
                if pd is None or pd.category not in DEFENSIVE_CATEGORIES or pd.targeting_side not in ("Self", ""):
                    continue
                if int(pv.uses_left) <= 0 or float(pv.ready_in) > 0.0 or not native_power(gd, pv.power):
                    continue
                why = self._power_reserved(obs, pv, pd)
                if why:  # [dec-powers-2] kept for later (the pros' use schedule / the last use)
                    key = (pv.power, why)
                    said = getattr(self, "_reserve_said", None)
                    if said is None:
                        said = self._reserve_said = set()
                    if key not in said:
                        said.add(key)
                        self.orders.append(f"t{obs.tick} r{obs.round} power reserve: {pv.power.split('_', 1)[-1]} "
                                           f"kept ({why})")
                    continue
                if pd.placement_mode == "Tower":
                    pt = track_point(gd, sd.map_name, sd.map_side, pv.power, float(ReactionConfig().track_fraction))
                    if pt is None:
                        continue
                    act: Any = ActivatePower(pv.power, x=pt[0], y=pt[1])
                elif pd.placement_mode in ("InstantUse", ""):
                    act = ActivatePower(pv.power)
                else:
                    continue
                out.append(DefenceCandidate(actions=(act,), cost=0.0, label=f"power:{pv.power.split('_', 1)[-1]}",
                                            kind="power"))
        abil = tuple(UseAbility(int(t.id), int(s)) for t in self._my_towers(obs) if t.kind == "tower"
                     for s, left in (t.ability_ready or ()) if float(left) <= 0.0)
        if abil:
            out.insert(0, DefenceCandidate(actions=abil, cost=0.0, label="abilities", kind="ability"))
        return out

    def _power_reserve_on(self) -> bool:
        """Behaviour key ``scan.power_reserve`` (pro.json): the scan's power uses follow the pros' schedule and keep
        the last use (:meth:`_power_reserved`), and a holding purchase within the pros' threshold is bought instead
        of a power (:meth:`_power_over`); absent = every ready power offered, a free hold first (dec-powers)."""
        return bool(self.behaviour.get("scan.power_reserve", False))

    def _power_lives_floor(self) -> int:
        """Behaviour key ``scan.power_lives_floor`` (default 60; the pros' lives at a defensive power use: p25
        61.75): below it the reserve and the threshold are off (every ready power, a free hold first)."""
        return int(self._scan_param("power_lives_floor", 60))

    def _power_reserved(self, obs: "Observation", pv: Any, pd: Any) -> str:
        """[dec-powers-2] Why the scan keeps this ready defensive power for later ("" = offered), from the pro table
        (``decision/power_use.json``; a power with fewer than 20 pro uses speaks through its category's pool: Monkey
        Glue, which no pro holds, through the Track powers): its ``n``-th use before the round by which the pros
        make their ``n``-th use (p10), or its last use before the pros' median use round; never at lives below the
        floor (:meth:`_power_lives_floor`), never with the reserve off."""
        if not self._power_reserve_on() or int(obs.me.lives or 0) < self._power_lives_floor():
            return ""
        from bloonsim.decision import power_use as PU

        rnd = int(obs.round)
        ordinal = max(0, int(pd.count) - int(pv.uses_left)) + 1
        s = PU.schedule_round(pv.power, pd.category, ordinal)
        if s is not None and rnd < s:
            return f"use {ordinal} of {int(pd.count)} before round {s}, the pros' p10 for it"
        if int(pv.uses_left) <= 1:
            r = PU.reserve_round(pv.power, pd.category)
            if r is not None and rnd < r:
                return f"last use kept until round {r}, the pros' median use round"
        return ""

    def _power_over(self, obs: "Observation") -> float | None:
        """[dec-powers-2] The scan's purchase threshold (``vulnfinder.scan_fix(power_over=)``): the pros' cash on hand
        when they answered a rush with a power, in this round's bucket, at quantile ``scan.power_over_q`` (default
        p75); None with the reserve off or lives below the floor (a free hold first)."""
        if not self._power_reserve_on() or int(obs.me.lives or 0) < self._power_lives_floor():
            return None
        from bloonsim.decision.power_use import purchase_threshold

        return purchase_threshold(int(obs.round), str(self._scan_param("power_over_q", "p75")))

    def _scan_param(self, key: str, default: Any) -> Any:
        v = self.behaviour.get(f"scan.{key}")
        return default if v is None else v

    def _scan_max_loss(self, rnd: int) -> int:
        """[eco-first] The lives the field survival scan accepts at round ``rnd``: ``scan.max_loss_by_round``
        (``"from_round:lives,..."``, the ``leak_tolerance`` format, the last entry with from_round <= round) when set,
        else ``scan.max_loss``. E10 match 9b: a round-1 forecast of 16 of 150 lives bought a $550 Bomb before the
        line's farm (the pros leak a few lives in rounds 1-6 while they farm). A death is always defended
        (``vulnfinder.scan_field`` clamps the tolerance to lives - 1 and ``FieldScan.failing`` counts a death)."""
        table = self._scan_param("max_loss_by_round", "")
        base = int(self._scan_param("max_loss", 10))
        if not table:
            return base
        from bloonsim.decision.config import leak_tolerance

        try:
            tol = max(0, int(leak_tolerance(str(table), int(rnd))))
        except (TypeError, ValueError):
            return base
        from types import SimpleNamespace

        from bloonsim.decision.actions import rule_note  # [rule logging] once per round, the tolerance in use

        rule_note(self, SimpleNamespace(tick=getattr(self, "_spend_tick", 0), round=int(rnd)),
                  "scan.max_loss_by_round", f"tolerance {tol} lives (scan.max_loss {base})", per_round=True)
        return tol

    def _scan_sig_of(self, obs: "Observation") -> tuple:
        """What the scan's forecast depends on besides the clock: the round, our towers and their tiers, our lives,
        the waves seen on our field and queued toward us, the purchases not acknowledged yet."""
        towers = tuple(sorted((int(t.id), str(t.type_name), int(t.p1), int(t.p2))
                              for t in (obs.my_board.towers or ()) if t.kind == "tower"))
        q = obs.my_board.incoming_sends
        kinds = ("place", "upgrade", "sell")
        extra: tuple = ()
        if self._scan_powers_on():
            # [dec-powers] a power use / an ability changes the forecast too; the scan's own pending ones are waited for
            kinds = kinds + ("power", "react")
            extra = (tuple((p.power, int(p.uses_left), float(p.ready_in) <= 0.0) for p in (obs.me.powers or ())),
                     tuple(sorted((int(t.id), int(s), float(left) <= 0.0) for t in (obs.my_board.towers or ())
                                  if t.kind == "tower" for s, left in (t.ability_ready or ()))))
        return (int(obs.round), towers, int(obs.me.lives or 0), len(self.field_sends or ()),
                len(q) if q is not None else -1) + extra + (
                tuple(sorted(repr(p.action) for p in self._pending if p.kind in kinds)),)

    def _scan_field_text(self, obs: "Observation") -> str:
        from bloonsim.decision.features import bloon_rbe

        bl = obs.my_board.bloons or ()
        rbe = sum(bloon_rbe(b.type_name)[0] for b in bl)
        q = obs.my_board.incoming_sends
        return f"field {len(bl)} bloons RBE {rbe:.0f}" + (f" +{len(q)} waves queued" if q else "")

    def _scan_step(self, obs: "Observation") -> None:
        """The field survival scan, every decision (owner rule 2026-11-04: "always always always be scanning ... what
        defences would be needed to survive the current bloons on the field asap"; E10 match 4: round 25's natural
        bloons took all 112 lives at t32704-32716 with $9,700 unspent, every threat think "accept" or "no fix": the
        threat thinks judge the opponent's sends against a no-rush baseline that stops at the break, so a round that
        kills the board alone was never seen).

        1. The forecast (the decider, in-process, one native fork of our field: ``vulnfinder.scan_field``): from the
           belief, the opponent sending nothing more, to death or ``scan.horizon_s``, never stopped at a break. Re-run
           only when :meth:`_scan_sig_of` changed or the forecast is ``scan.refresh_ticks`` old.
        2. When it loses more than ``scan.max_loss`` lives (or dies): the purchase search, a ``scan`` think (priority
           0, ahead of every periodic think; ``thinks.run_scan``): the fix table's candidates the cash pays now
           (``_defence_candidates`` with ``cap`` = our cash, ``limit`` = ``scan.candidates``), then pairs; its choice
           is a fix need due now (source ``scan``) that the fix rung buys at once, before the eco floor, the line and
           eco (``_field_danger``), and that no threat think's need replaces or drops (``_set_need``, ``_apply_due``).
           One search at a time; again when the forecast or the cash (``scan.cash_step``) changed.
        3. One line per decision in ``orders`` and :attr:`scan_log`: the field (bloons, RBE, queued waves), the lives
           the board loses, and the defence chosen or "holds"."""
        if not self._scan_on() or int(obs.round) < 1 or obs.match_over:
            return
        from bloonsim.decision.vulnfinder import scan_field

        now = int(obs.tick)
        sig = self._scan_sig_of(obs)
        cur = self._scan
        fresh = False
        if cur is None or sig != self._scan_sig or now - int(cur.tick) >= int(self._scan_param("refresh_ticks", 300)):
            belief = self._belief()
            why = self._native_refusal(belief)
            if why is not None:
                self._think_unsupported(obs, "scan", why)
                return
            horizon = self._scan_horizon(belief, obs.player, obs)
            t0 = time.perf_counter()
            cur = scan_field(belief, obs.player, self._gd_(), horizon=horizon,
                             max_loss=self._scan_max_loss(int(obs.round)), strip_attacker=self.scfg.strip_other)
            self.spend_stats["scan_forecasts"] = self.spend_stats.get("scan_forecasts", 0) + 1
            self.spend_stats["scan_wall_ms"] = round(self.spend_stats.get("scan_wall_ms", 0.0)
                                                     + (time.perf_counter() - t0) * 1000.0, 2)
            self._scan, self._scan_sig, fresh = cur, sig, True
        if not cur.failing:  # [live-urgency] the scan need's trigger: the first failing forecast of this run
            self._scan_fail_since = None
        elif self._scan_fail_since is None:
            self._scan_fail_since = int(cur.tick)
        self._scan_track(obs, cur)  # [scan.distrust_dead] the dead forecast against the real lives
        need = self._need
        mine = need is not None and need.source == "scan"
        if self._plan_v2:
            # [overhaul v2] the forecast only (the hold branch's second opinion and the distrust rule): no purchase
            # search, no need; the planner's candidates defend
            verdict = "holds" if not cur.failing else "fails: the planner defends"
        elif not cur.failing:
            verdict = "holds"
            if mine and need.done == 0 and not self._scan_need_keep(obs, cur, need):
                self._drop_need(obs, f"the scan at t{cur.tick} holds without it")
        elif mine:
            self._need_kept = None  # [scan.need_keep_rush] failing again: the defend path buys it
            verdict = f"defend {need.cand.label} ${need.cand.cost:.0f} ({need.done}/{need.n_parts} bought)"
        elif self._scan_busy:
            verdict = "searching"
        elif self._scan_waiting(sig):
            # the scan's own purchase is not in the State yet: no second buy on the board it does not show
            verdict = "waiting for " + ", ".join(self._scan_waiting(sig))
        else:
            cash = self._own_cash(obs)
            ssig = (sig, int(cash // max(1.0, float(self._scan_param("cash_step", 250.0)))))
            if fresh or ssig != self._scan_search_sig:
                self._scan_search_sig = ssig
                self._scan_launch(obs, cur, cash)
                verdict = "searching" if self._scan_busy else self._scan_verdict_text()
            else:
                verdict = self._scan_verdict_text()
        dead = f" (dead at t{cur.death_tick})" if cur.dead else f" (fork error: {cur.error[:80]})" if cur.error else ""
        line = (f"t{now} r{obs.round} scan: {self._scan_field_text(obs)}; the board loses {cur.lost} of "
                f"{cur.lives} lives{dead} [forecast t{cur.tick}, {cur.horizon} ticks, window: "
                f"{getattr(self, '_scan_window_why', 'round end + tail')}] -> {verdict}")
        self.scan_log.append((now, line))
        self.orders.append(line)

    def _scan_horizon(self, belief: Any, me: int, obs: Any = None) -> int:
        """The forecast's ticks: what the current round still spawns on our field (its spawn window, ``CRound::
        GetDuration``, less the time since the round started) plus ``scan.tail_s`` for its last bloons to cross,
        within ``scan.min_s`` .. ``scan.horizon_s`` (E10 match 4: round 25 spawned for 36.9 s from t31236; the board
        died at t32716, 24.6 s in)."""
        dt = self._dt()
        hi = float(self._scan_param("horizon_s", 60.0))
        lo = min(hi, float(self._scan_param("min_s", 10.0)))
        self._scan_window_why = "round end + tail"
        try:
            # [E10 match 14 t31475] a MOAB-class bloon on our field or queued toward us: the forecast runs to the
            # field's end (``horizon_s``; a BFB needs ~3,200 ticks to cross, the round window ended 1,250 ticks out)
            from bloonsim.decision.vulnfinder import leaker_class

            board = getattr(obs, "my_board", None) if obs is not None else None
            names = [(str(s.bloonset), False) for s in (getattr(board, "incoming_sends", None) or ())]
            names += [(str(b.type_name), False) for b in (getattr(board, "bloons", None) or ())]
            if names and leaker_class(names) == "moab":
                self._scan_window_why = "field end (MOAB-class on the field / queued)"
                return max(1, int(round(hi / dt)))
        except Exception:  # noqa: BLE001 - the round window
            pass
        try:
            left = float(belief.sides[me].round.spawn_window) - (float(belief.time)
                                                                  - float(belief.round.round_started_at))
        except Exception:  # noqa: BLE001 - a state without the round clock: the longest forecast
            left = hi
        s = min(hi, max(lo, max(0.0, left) + float(self._scan_param("tail_s", 20.0))))
        return max(1, int(round(s / dt)))

    def _scan_hold_reason(self) -> str:
        """Why the spend decision makes no line step and no eco send now: the latest forecast fails and its
        defence is being searched, bought, or waiting for its result ("" otherwise, the scan off included).

        [dec-powers-2] A defence that costs no cash (a power use / tower abilities, the scan's free holds) holds
        nothing: the hold keeps cash for the purchase, and a power use waiting for its acknowledgement (up to the
        pending timeout, 600 ticks) held every send and line step behind it (planted match-3 replay: three Glue
        needs in rounds 1-2 kept the sends back for 1,800 ticks, ``test_match3_replay_never_repeats_the_failed_click``).
        """
        cur = self._scan
        if cur is None or not cur.failing or not self._scan_on():
            return ""
        need = self._need
        if need is not None and need.source == "scan":
            return "" if _all_free(repr(a) for a in need.cand.actions) else "buy"
        if self._scan_distrusted():  # [scan.distrust_dead] an uncertain dead forecast holds no cash for its search
            return ""
        if self._scan_busy:
            return "search"
        if self._scan_sig is not None:
            waiting = self._scan_waiting(self._scan_sig)
            if waiting and not _all_free(waiting):
                return "wait"
        return ""

    def _scan_track(self, obs: "Observation", cur: Any) -> None:
        """[scan.distrust_dead] (e10_match15_ceramic: "loses 52 of 52 (dead)" on the natural rounds 26-29, 304 of 380
        decisions, 0 real lives lost in each; every rung stood down, $25,571 unspent at the r30 death) The round's
        dead forecasts against the real lives (the Observation's): the first dead forecast's tick, lives and its
        forecast leak tick, the forecast's loss, the real lives lost since; the previous round's record (its real
        loss up to the round change) when the round changes. :meth:`_scan_distrusted` reads it; one rule line per
        round while it distrusts."""
        rnd, now, lives = int(obs.round), int(obs.tick), int(obs.me.lives or 0)
        t = getattr(self, "_scan_dead_t", None)
        if t is None or int(t["round"]) != rnd:
            prev = None
            if t is not None and t.get("first") is not None and int(t["round"]) == rnd - 1:
                prev = dict(round=int(t["round"]), lost=int(t["lost"]), tol=int(t["tol"]),
                            real=max(0, int(t["lives_first"]) - lives))
            t = dict(round=rnd, first=None, leak=None, lives_first=lives, lost=0, real=0, now=now,
                     tol=int(cur.max_loss), prev=prev)
            self._scan_dead_t = t
        t["now"] = now
        if bool(cur.dead) and not getattr(cur, "error", ""):
            if t["first"] is None:
                lk = cur.leak_tick if cur.leak_tick is not None else cur.death_tick
                t["first"], t["lives_first"], t["leak"] = int(cur.tick), lives, None if lk is None else int(lk)
            t["lost"] = max(int(t["lost"]), int(cur.lost))
            t["tol"] = int(cur.max_loss)
        if t["first"] is not None:
            t["real"] = max(0, int(t["lives_first"]) - lives)
        if self._scan_distrusted():
            from bloonsim.decision.actions import rule_note

            p = t["prev"]
            why = (f"round {p['round']}'s dead forecast ({p['lost']} lost) lost {p['real']} real"
                   if p is not None and int(p["real"]) <= int(p["tol"])
                   else f"no leak in {int(self._scan_param('dead_grace_ticks', 600))} ticks")
            rule_note(self, obs, "scan.distrust_dead", f"scan: dead forecast distrusted (round {rnd}: forecast "
                                                       f"{t['lost']} lost, real {t['real']}; {why})", per_round=True)

    def _scan_distrusted(self) -> bool:
        """[scan.distrust_dead] The latest forecast is dead but reality contradicts it (:meth:`_scan_track`): this
        round's real loss since the first dead forecast is within the tolerance, and either the previous round's
        dead forecast ended with its real loss within the tolerance, or no life was lost by ``scan.dead_grace_ticks``
        after the first dead forecast and its own forecast leak tick. The verdict is then "uncertain": the scan still
        searches and buys a holding purchase, but it holds no cash, the planner does not yield, eco does not freeze
        (``actions.scan_freezes_eco``), no eco tower is offered for sale and no "still dies" purchase is bought.
        Off with ``scan.distrust_dead`` off (absent)."""
        try:
            if not bool(self._scan_param("distrust_dead", False)):
                return False
            cur = getattr(self, "_scan", None)
            t = getattr(self, "_scan_dead_t", None)
            if cur is None or not bool(cur.dead) or t is None or t.get("first") is None:
                return False
            if int(t["real"]) > int(t["tol"]):
                return False  # the round really leaks: the forecast is trusted
            p = t.get("prev")
            if p is not None and int(p["real"]) <= int(p["tol"]):
                return True
            grace = int(self._scan_param("dead_grace_ticks", 600))
            due = max(int(t["first"]) + grace, int(t["leak"]) if t.get("leak") is not None else 0)
            return int(t["now"]) >= due and int(t["real"]) == 0
        except Exception:  # noqa: BLE001 - a stub without the scan state: trusted (the rule before)
            return False

    def _scan_waiting(self, sig: tuple) -> list[str]:
        """The scan's own purchases still pending in ``sig`` (issued, not acknowledged)."""
        return [a for a in sig[-1] if a in self._scan_acts]

    def _scan_verdict_text(self) -> str:
        last = getattr(self, "_scan_last", None)
        if last is None:
            return "no search yet"
        if last.choice is None:
            return f"no defence found (search t{last.tick}: {len(last.table)} purchases forked)"
        return f"chose {last.choice.label} at t{last.tick}"

    def _scan_prefer(self, obs: "Observation") -> str | None:
        """[eco-first] Behaviour key ``scan.prefer_line`` (pro.json on): the tower of the line's next place step
        (not an eco tower): a holding placement of it is the scan's choice over the rest of the table."""
        if not bool(self._scan_param("prefer_line", False)):
            return None
        try:
            from bloonsim.decision.reactions import ECO_TOWERS

            i = self._next_step(obs)
            build = list(self.cfg.build)
        except Exception:  # noqa: BLE001 - a player without a line
            return None
        if i is None:
            return None
        # the line's next NON-eco place step (the pro line's step 0 is the farm: its next defence tower counts)
        for s in build[int(i):]:
            if getattr(s, "kind", "") == "place" and s.tower and s.tower not in tuple(ECO_TOWERS):
                return str(s.tower)
        return None

    def _scan_sells(self, obs: "Observation", belief: Any, cur: Any) -> list[tuple[int, float, bool]]:
        """[sell to defend] Behaviour key ``scan.sell_to_defend`` (pro.json on; owner, E10 match 10b: "you didnt sell
        anything to defend"): (tower id, sell value, is eco) of our towers the scan may sell to fund a holding
        purchase when nothing within cash + income holds (``vulnfinder.scan_fix`` sells). Eco towers only when the
        forecast is lethal and ``farm.sell_last`` allows (scan_fix tries them after every non-eco tower); the sell
        gate's "a rush IS on the field" holds by definition (the forecast is the field now). Empty with the key off
        or a forecast that does not fail."""
        if not bool(self._scan_param("sell_to_defend", False)) or cur is None or not bool(cur.failing):
            return []
        try:
            from bloonsim.decision.reactions import ECO_TOWERS, sell_values

            eco = set(self.cfg.defence.economy_towers) | set(ECO_TOWERS)
            types = {t.type_name for t in self._my_towers(obs)}
            out = [(int(tid), float(v), False) for tid, v in sell_values(belief, self._gd_(), obs.player, types - eco)]
            if bool(cur.dead) and not self._scan_distrusted():  # [scan.distrust_dead] no farm sold to a doubted death
                out += [(int(tid), float(v), True) for tid, v in sell_values(belief, self._gd_(), obs.player, eco)]
            return [s for s in out if s[1] > 0]
        except Exception as e:  # noqa: BLE001 - no sell values: the scan without sales
            self._note(f"tick {obs.tick}: scan sells: {type(e).__name__}: {e}")
            return []

    def _scan_lethal_table(self, obs: "Observation", belief: Any, cands: list[Any], cash: float, cap: float,
                           blocked: Any = None) -> list[Any]:
        """[scan.lethal_table] (e10_match15_ceramic fix 5: 60 lethal forks at $14k-$19k held only Chipper 0->23 /
        1->42 / 1->04, a new Ace and farm sells; no second 2-4 pair) A dead forecast with the cash over 2x the
        dearest table candidate: every tower's tier-1..4 chain of both paths within ``cap`` (``vulnfinder.path_chains``
        max_steps 4) and the pairs of two towers' deepest chains reaching tier >= ``SCAN_MOAB_TIER`` within ``cap``,
        deepest pair first, at most ``scan.lethal_table_cap`` new rows (the sells stay last: ``scan_fix``'s sell
        stage). One ``scan.lethal_table`` rule line with the count and the cut. ``scan.lethal_new_chains``: new-tower
        tier chains first (``vulnfinder.new_tower_chains``; the fix rung binds the placed tower: :meth:`_fix_ref_action`). Off with ``scan.lethal_table`` off (absent)."""
        if not bool(self._scan_param("lethal_table", False)):
            return cands
        dear = max((float(c.cost) for c in cands if float(c.cost) > 0.0), default=0.0)
        if dear <= 0.0 or float(cash) <= 2.0 * dear:
            return cands
        from bloonsim.analysis.eco import step_cost
        from bloonsim.decision.actions import rule_note
        from bloonsim.decision.search import DefenceCandidate
        from bloonsim.decision.vulnfinder import SCAN_MOAB_TIER, _max_tier, path_chains

        me, gd = obs.player, self._gd_()
        try:
            chains = path_chains(belief, me, gd, cap=float(cap), exclude=self.cfg.defence.economy_towers,
                                 max_steps=4, blocked=blocked)
        except Exception as e:  # noqa: BLE001 - the table as before
            self._note(f"tick {obs.tick}: scan lethal table: {type(e).__name__}: {e}")
            return cands
        n_new_towers = 0
        if bool(self._scan_param("lethal_new_chains", False)):
            # new-tower tier chains: place + tiers naming the placed tower (bound by the fix rung: _fix_ref_action)
            from bloonsim.decision.vulnfinder import new_tower_chains

            try:
                nt = new_tower_chains(belief, me, gd, cap=float(cap), loadout=tuple(self._new_tower_types()),
                                      exclude=self.cfg.defence.economy_towers,
                                      max_n=int(self._scan_param("lethal_new_chains_max", 4)))
            except Exception as e:  # noqa: BLE001 - the table without them
                self._note(f"tick {obs.tick}: scan new-tower chains: {type(e).__name__}: {e}")
                nt = []
            n_new_towers = len(nt)
            chains = list(nt) + list(chains)
        seen = {tuple(sorted(repr(a) for a in c.actions)) for c in cands}
        new: list[Any] = []
        for c in chains:
            k = tuple(sorted(repr(a) for a in c.actions))
            if k not in seen:
                seen.add(k)
                new.append(c)
        deepest: dict[tuple[int, int], Any] = {}  # (tower id, path) -> its longest chain
        for c in chains:
            a0 = c.actions[0]
            if isinstance(a0, PlaceTower):
                continue  # a new-tower chain: no pair (its tiers name the clone's id)
            key = (int(getattr(a0, "tower_id", -1)), int(getattr(a0, "path", -1)))
            if key not in deepest or len(c.actions) > len(deepest[key].actions):
                deepest[key] = c
        def top(c: Any) -> int:  # the chain's final top tier (path_chains labels end "-><p1><p2>")
            tail = str(c.label).rsplit("->", 1)[-1]
            return max((int(ch) for ch in tail if ch.isdigit()), default=_max_tier(belief, me, c))

        deep = [c for c in deepest.values() if top(c) >= SCAN_MOAB_TIER]
        pairs: list[tuple[int, float, Any]] = []
        for i, a in enumerate(deep):
            for b in deep[i + 1:]:
                if int(getattr(a.actions[0], "tower_id", -1)) == int(getattr(b.actions[0], "tower_id", -2)):
                    continue  # one tower's two paths: one path's chain is the other's illegal combo
                acts = tuple(a.actions) + tuple(b.actions)
                k = tuple(sorted(repr(x) for x in acts))
                if k in seen:
                    continue
                try:
                    cost = float(step_cost(belief, me, acts, gd))
                except Exception:  # noqa: BLE001 - e.g. a tier past the path's last
                    continue
                if cost > float(cap) + 1e-9:
                    continue
                seen.add(k)
                pairs.append((top(a) + top(b), cost,
                              DefenceCandidate(actions=acts, cost=cost, label=f"{a.label}+{b.label}", kind="extra")))
        pairs.sort(key=lambda x: (-x[0], -x[1]))
        room = max(0, int(self._scan_param("lethal_table_cap", 48)))
        rows = new + [c for _t, _c, c in pairs]
        kept, cut = rows[:room], max(0, len(rows) - room)
        rule_note(self, obs, "scan.lethal_table", f"lethal table: {len(cands) + len(kept)} candidates "
                                                  f"({len(new)} chains ({n_new_towers} new-tower), {len(pairs)} pairs "
                                                  f"added, cash ${cash:.0f} > "
                                                  f"2 x ${dear:.0f}), cut {cut} by cap {room}")
        return list(cands) + kept

    def _cycle_live_rows(self, obs: "Observation", rows: list[Any]) -> list[Any]:
        """[scan.cycle live] The cycle rows the live loop may fork: none without ``scan.cycle_live``; a row whose
        ability the UI enactor cannot fire (UseAbility refused as unsupported this match, or no HUD ability icon for
        the tower type: ``vulnfinder.cycle_live_refusal``) is refused with one ``scan.cycle`` line per type."""
        from bloonsim.decision.actions import rule_note
        from bloonsim.decision.vulnfinder import cycle_live_refusal

        if not bool(self._scan_param("cycle_live", False)):
            return []
        keep: list[Any] = []
        for c in rows:
            place = next((a for a in c.actions if isinstance(a, PlaceTower)), None)
            typ = place.tower if place is not None else ""
            why = ("UseAbility refused as unsupported this match" if "UseAbility" in self.enact.unsupported
                   else cycle_live_refusal(self._gd_(), typ))
            if why:
                rule_note(self, obs, "scan.cycle", f"{c.label} refused live: {why}", per_round=True)
                continue
            keep.append(c)
        return keep

    def _scan_launch(self, obs: "Observation", cur: Any, cash: float) -> None:
        """The scan's purchase search (a ``scan`` think, :func:`.thinks.run_scan`)."""
        from bloonsim.decision.thinks import ThinkInput, run_scan, ticket

        from bloonsim.decision.vulnfinder import leaker_class, path_chains, scan_budget

        belief = self._belief()
        # [T5] the table: every 1-3 tier purchase within the cash + the income before the forecast's first leak
        # (E10 match 6 t19209: capped at $770 on hand, the blimp answers at $1,900-2,300 were never forked)
        first = cur.leak_tick if cur.leak_tick is not None else cur.death_tick
        pays = self._payouts_until(int(obs.tick), int(first)) if first is not None else 0
        budget = scan_budget(cash, float(obs.me.income or 0.0), pays)
        q = obs.my_board.incoming_sends or ()
        cls = leaker_class([(s.bloonset, bool(s.camo)) for s in q]
                           + [(b.type_name, bool(getattr(b, "camo", False))) for b in (obs.my_board.bloons or ())])
        sells = self._scan_sells(obs, belief, cur)
        sell_top = max((v for _t, v, _e in sells), default=0.0)
        if bool(cur.dead):  # [E10 match 14 t33129] lethal: the table reaches cash + the two dearest sales
            sell_top = sum(sorted((float(v) for _t, v, _e in sells), reverse=True)[:2])
        cands = self._defence_candidates(obs, belief, cap=scan_budget(budget, 0.0, 0.0, sell_top),
                                         limit=int(self._scan_param("candidates", 64)))
        m = self.enact if self.enact.active else None
        seen = {tuple(repr(a) for a in c.actions) for c in cands}
        for c in path_chains(belief, obs.player, self._gd_(), cap=budget + (sell_top if bool(cur.dead) else 0.0),
                             exclude=self.cfg.defence.economy_towers,
                             # [eco-first] 4: tier-4 chains; a lethal forecast always reaches tier 4 (E10 m10b r23)
                             max_steps=max(int(self._scan_param("chain_steps", 3)), 4 if bool(cur.dead) else 0),
                             blocked=(lambda tid, path: m.is_blocked(("UpgradeTower", (tid, path))))
                             if m is not None else None):
            k = tuple(repr(a) for a in c.actions)
            if k not in seen:
                seen.add(k)
                cands.append(c)
        if bool(cur.dead):  # [scan.lethal_table] e10_match15 fix 5: every chain and chain pairs at high cash
            cands = self._scan_lethal_table(obs, belief, cands, float(cash), budget + sell_top,
                                            (lambda tid, path: m.is_blocked(("UpgradeTower", (tid, path))))
                                            if m is not None else None)
        if bool(self._scan_param("cycle", False)):
            # [scan.cycle] owner 2026-11-05: sell + rebuy an ability tower nearby, tier it, fire the ability again
            from bloonsim.decision.vulnfinder import cycle_candidates

            try:
                cyc = cycle_candidates(belief, obs.player, self._gd_(), cap=budget + sell_top,
                                       loadout=tuple(self._new_tower_types()),
                                       min_shift=float(self._scan_param("cycle_min_shift", 12.0)),
                                       max_shift=float(self._scan_param("cycle_max_shift", 40.0)),
                                       max_n=int(self._scan_param("cycle_max", 3)))
            except Exception as e:  # noqa: BLE001 - the scan without cycle rows
                self._note(f"tick {obs.tick}: scan cycle: {type(e).__name__}: {e}")
                cyc = []
            if getattr(self.enact, "live", False):
                cyc = self._cycle_live_rows(obs, cyc)
            for c in cyc:
                self.orders.append(f"t{obs.tick} r{obs.round} scan.cycle: forked {c.label} ${c.cost:.0f} "
                                   f"({len(c.actions)} inputs)")
            cands = list(cands) + cyc
        cands = self._lottery_filter(obs, belief, cands)  # [lottery] the chains / cycle rows under the same rule
        if self._scan_powers_on():
            cands = self._power_candidates(obs, belief) + list(cands)  # [dec-powers] the holds that cost no cash
        if bool(self._scan_param("targeting_candidates", False)):
            # [scan targeting] a targeting change of our two dearest popping towers: free, forked like a purchase
            from bloonsim.decision.vulnfinder import targeting_candidates

            try:
                cands = targeting_candidates(belief, obs.player, self._gd_(),
                                             exclude=self.cfg.defence.economy_towers) + list(cands)
            except Exception as e:  # noqa: BLE001 - the scan without targeting rows
                self._note(f"tick {obs.tick}: scan targeting: {type(e).__name__}: {e}")
        latency = int(self._scan_param("latency_ticks", self.scfg.rush_latency_ticks))
        tk = ticket("scan", int(obs.tick), int(obs.tick) + latency)
        params = dict(me=obs.player, candidates=cands, horizon=int(cur.horizon), max_loss=int(cur.max_loss),
                      cash=float(cash), strip_attacker=self.scfg.strip_other,
                      max_forks=int(self._scan_param("max_forks", 40)), combo_top=int(self._scan_param("combo_top", 3)),
                      base=cur, power_over=self._power_over(obs) if self._scan_powers_on() else None,
                      budget=float(budget), cls=cls, deep=float(self._scan_param("deep", 1.0)),
                      deep_top=int(self._scan_param("deep_top", 4)), prefer=self._scan_prefer(obs),
                      **({"sells": sells} if sells else {}))
        if self.spec is not None and self._deferred:  # [speculate] read first; the table re-fed as survive items
            params.update(cache=self.spec, sig=self._spec_sig(obs))
            self._spec_scan = (belief, list(cands), int(cur.horizon), float(cash), float(params["deep"]))
        inp = ThinkInput(kind="scan", tick=int(obs.tick), round=int(obs.round), state=belief, qkind="SCAN",
                         params=params, budget=None, applies_at=int(obs.tick) + latency,
                         fin=dict(t0=time.perf_counter(), cash=float(budget), n=len(cands)))
        self._scan_busy = True
        self._launch(obs, tk, inp, run_scan, self._finish_scan)

    def _finish_scan(self, obs: "Observation", inp: Any, out: Any, tm: Any) -> None:
        """The scan search's result: a fix need due now (source ``scan``) when it found a purchase and the latest
        forecast still fails; one order line with its table."""
        self._scan_busy = False
        res = out.answer
        self._scan_last = res
        f = inp.fin
        tick, rnd = int(inp.tick), int(inp.round)
        self.spend_stats["scan_searches"] = self.spend_stats.get("scan_searches", 0) + 1
        best = sorted(res.table, key=lambda r: (bool(r[3]), int(r[2]), float(r[1])))[:4]
        table = ", ".join(f"{lb} ${c:.0f}: {'dead' if d else f'-{n}'}" for lb, c, n, d in best)
        if res.choice is not None:
            outcome = (f"defend {res.choice.label} ${res.choice.cost:.0f}: loses {res.choice_lost}"
                       + (" (still dies)" if res.choice_dead else "") + f" vs {res.lost}"
                       + (" (dies)" if res.dead else ""))
        else:
            outcome = f"no purchase beats none ({res.lost} lives" + (", dies" if res.dead else "") + ")"
        wall = (tm.run_ms / 1000.0) if tm is not None and tm.run_ms is not None else time.perf_counter() - f["t0"]
        self.thinks.append(ThinkRecord(kind="scan", tick=tick, round=rnd, forks=int(res.forks), ticks=int(res.ticks),
                                       max_fork_ticks=int(res.horizon), wall_s=wall,
                                       outcome=f"{outcome} [{f['n']} candidates, ${f['cash']:.0f}; best: {table}]"))
        self.orders.append(f"t{obs.tick} r{obs.round} scan search t{tick}: {outcome} [{len(res.table)} forked; "
                           f"best: {table}]")
        for note in getattr(res, "notes", None) or ():  # [rule logging] the scan rules that shaped the choice
            knob = str(note).split(":", 1)[0]
            self.spend_stats[knob] = self.spend_stats.get(knob, 0) + 1
            self.orders.append(f"t{obs.tick} r{obs.round} {note}")
        cur = self._scan
        if res.choice is None or cur is None or not cur.failing:
            return
        if res.choice_dead and self._scan_distrusted():
            # [scan.distrust_dead] an uncertain dead forecast buys a holding purchase only, never a "still dies" one
            self.orders.append(f"t{obs.tick} r{obs.round} scan.distrust_dead: {res.choice.label} still dies in the "
                               f"forecast: not bought (forecast distrusted)")
            return
        need = self._need
        if need is not None and need.source == "scan":
            return
        self.spend_stats["scan_buys"] = self.spend_stats.get("scan_buys", 0) + 1
        self._scan_acts = {repr(a) for a in res.choice.actions}
        self._set_need(obs, res.choice, int(obs.tick), "scan", ("field",))

    def _checkpoint_rounds(self) -> frozenset[int]:
        """``SearchConfig.checkpoint_rounds`` as a set of rounds."""
        spec = str(self.scfg.checkpoint_rounds)
        memo = getattr(self, "_cp_rounds_memo", None)
        if memo is None or memo[0] != spec:
            memo = (spec, frozenset(int(x) for x in spec.replace(";", ",").split(",") if x.strip()))
            self._cp_rounds_memo = memo
        return memo[1]

    def _kill_step(self, obs: "Observation", event: Any = None) -> None:
        cfg = self.scfg
        dt = self._dt()
        if not cfg.kill_finder:
            return  # no kill finder: no kill thinks (the legacy homogeneous kill check is gone)
        if self._cycle.exhausted or self._stopped():
            return  # the cycle's budget (or the live deadline) went: the kill think runs at the next act
        ev = event is not None  # a rush event: the opponent just spent, think now
        if self._kill_busy and not ev:
            self._kill_late_cancel(obs)  # [kill.late_cancel] a think late by > one period: relaunched below
        if (cfg.attack and (ev or not self._kill_busy) and self._kill is None and obs.round >= cfg.kill_from_round
                and (ev or obs.tick >= self._next_kill)):
            # our cash: pending purchases and this decision's reaction purchases left out (I3: a buy reaction issued in
            # this act is not pending yet)
            cash = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending) - self._react_spend
            from bloonsim.decision.actions import bank_withdrawable

            cash += bank_withdrawable(self, obs)  # [econ.withdraw] our banks fund a kill (rung 1b withdraws them)
            sig = self._kill_signature(obs, cash)
            gate = None
            st = self.kill_gate_stats
            st["due"] += 1
            belief = self._belief("kill")
            why = self._native_refusal(belief)
            if why is not None:
                # [dec-native-guard] refused natively: no gate, no think, no curve, no budget; the previous verdict
                # stands and the timer advances as if the think had run
                self._think_unsupported(obs, ("counter" if cfg.counter_rush else "kill") if ev else "kill", why)
                self._next_kill = obs.tick + int(round(self._kill_period_s() / dt))
                return
            if cfg.kill_gate == "cheapest":  # DESIGN.md "Kill gate"
                gate = self._kill_gate_check(obs, belief, cash)
                run = gate.run
            else:
                run = cash >= cfg.kill_min_cash and (ev or sig != self._kill_sig)
                if not run:
                    gate_skip = "cash" if cash < cfg.kill_min_cash else "signature"
                    st["skipped"][gate_skip] = st["skipped"].get(gate_skip, 0) + 1
            if run:
                st["ran"] += 1
                st["ran_event"] += 1 if ev else 0
                try:  # [kill.trust_think] the position this think judges (his board, lives, powers used)
                    tp = self.__dict__.setdefault("_kill_think_pos", {})
                    tp[int(obs.tick)] = self._kill_think_key(obs)
                    for old in sorted(tp)[:-8]:
                        tp.pop(old, None)
                except Exception:  # noqa: BLE001 - a partial Observation: no trust for this think
                    pass
                if self._deferred:
                    tk, inp = self._prep_kill(obs, belief, cash, gate, event, sig)
                    self._launch(obs, tk, inp, run_kill, self._finish_kill)
                else:  # inline: _kill_finder_think's stages back to back (the tests and tools wrap that method)
                    t0 = time.perf_counter()
                    res = self._kill_finder_think(obs, belief, cash, gate)
                    self._kill_done(obs, res, tick=int(obs.tick), rnd=int(obs.round), event=event, sig=sig, t0=t0,
                                    rec=self._event_rec, wall=None)
                self._kill_busy = True
                rl, self._kill_relaunch = self._kill_relaunch, None
                if rl is not None:
                    st["relaunched_spent"] = st.get("relaunched_spent", 0) + 1
                    self.orders.append(f"t{obs.tick} r{obs.round} kill think relaunched: ${rl['spent']:.0f} spent "
                                       f"since the think at t{rl['think']}"
                                       + (f" (dropped at t{rl['tick']})" if rl["tick"] != obs.tick else ""))
            elif not ev and gate is not None and not self._plan_v2:
                # nothing we afford now is a kill not already known to fail: the kill curve (save for a kill)
                self._kill_curve_step(obs, belief, cash)
            self._next_kill = obs.tick + int(round(self._kill_period_s() / dt))

    def _kill_late_cancel(self, obs: "Observation") -> bool:
        """[kill.late_cancel] (e10_match15_ceramic r29: kill@40377 ran 11.9 s, late 642 ticks "[yielded for scan]",
        its verdict empty when it came) A periodic kill think not back more than one kill period after its ready tick
        is cancelled; the kill step relaunches it on the current position at once. One line per cancel. True when
        one was cancelled."""
        if not self._deferred or not bool(self.behaviour.get("kill.late_cancel", False)):
            return False
        period = max(1, int(round(self._kill_period_s() / self._dt())))
        now = int(obs.tick)
        late = [t for t, _i, _f in self._think_pending.values() if t.kind == "kill" and now - int(t.ready_tick) > period]
        if not late:
            return False
        self._cancel_thinks({"kill"})
        self._kill_busy = False
        self._kill_sig = None
        self._next_kill = now
        st = self.kill_gate_stats
        st["late_cancelled"] = st.get("late_cancelled", 0) + 1
        for t in late:
            self.orders.append(f"t{now} r{obs.round} kill.late_cancel: {t.query_id} cancelled, late "
                               f"{now - int(t.ready_tick)} ticks > the kill period {period}: relaunched on the "
                               f"current position")
        return True

    def _kill_curve_step(self, obs: "Observation", belief: Any, cash: float) -> None:
        """The kill curve K(C) (``kill_save_payouts`` N > 0): the plans our cash affords only after 1 .. N more
        payouts (C_n = cash + n x income; plans the kill gate does not already know to fail), cheapest first, forked
        with the kill finder as if sent now with C_N (``kill_curve_forks``; stop at the first robust kill). A robust
        kill becomes the save-for-kill hold (:meth:`_save_for_kill`); the non-kills join the kill gate's failure
        memory, so a curve is re-forked only for plans that are new against this opponent board."""
        got = self._prep_curve(obs, belief, cash)
        if got is not None:
            self._launch(obs, got[0], got[1], run_curve, self._finish_curve)

    def _prep_curve(self, obs: "Observation", belief: Any, cash: float) -> tuple[Any, ThinkInput] | None:
        """The kill curve's prep (decision/thinks.py): the lattices of the payout levels, the plans to fork, the
        grant; None when no curve runs (a level table without plans is recorded at once: no fork, no think)."""
        from bloonsim.decision.bounds import live_regime
        from bloonsim.decision.queries import Budget

        cfg = self.scfg
        n_max = int(cfg.kill_save_payouts)
        ctype, over = self._optype_compute()
        if "kill_save_payouts" in over:  # [train-optype-hooks] the typed curve looks further (never less far)
            n_max = max(n_max, int(over["kill_save_payouts"]))
        income = float(obs.me.income or 0.0)
        gate = self._kill_gate
        if (n_max <= 0 or income <= 0.0 or gate is None or self._kill_hold is not None or self._kill is not None
                or self._counter is not None or self._kill_pending is not None or self._cycle.exhausted
                or self._stopped()):
            return None
        me = obs.player
        kw = dict(spacing_options=cfg.kill_finder_spacings, max_pairs=cfg.kill_finder_pairs,
                  horizon_s=cfg.kill_horizon_s)
        first = self._lattice(belief, me, obs.tick, cash=cash, income=income, **kw)
        prev = float(first.avail)
        level_of: dict[str, int] = {}
        levels: list[dict[str, Any]] = []
        plans: list[Any] = []
        lat_n: Any = first
        for n in range(1, n_max + 1):
            c_n = cash + n * income
            lat_n = self._lattice(belief, me, obs.tick, cash=c_n, income=income, derive_from=first, **kw)
            fresh = sorted((p for p in lat_n.plans(cfg.kill_finder_plans)
                            if p.cost > prev + 1e-9 and p.key not in level_of and not gate.known_fail(p)),
                           key=lambda p: (p.cost, p.key))
            for p in fresh:
                level_of[p.key] = n
            plans.extend(fresh)
            levels.append({"payouts": n, "cash": round(c_n, 2), "cheapest": round(fresh[0].cost, 2) if fresh else None,
                           "plans": len(fresh)})
            prev = float(lat_n.avail)
        rec: dict[str, Any] = {"tick": int(obs.tick), "round": int(obs.round), "cash": round(cash, 2),
                               "income": round(income, 2), "levels": levels, "kill": None, "forks": 0}
        if over:  # [train-optype-hooks] only a typed curve carries the key (default rows unchanged)
            rec["optype"] = {"type": ctype, "levels": n_max, **over}
        if not plans:
            if len(self.kill_curve) < cfg.kill_trace_max:
                self.kill_curve.append(rec)
            return None
        plans = sorted(plans, key=lambda p: (p.cost, p.key))[: max(1, int(cfg.kill_curve_plans))]
        forks, ticks = self._cycle.grant(max(1, int(cfg.kill_curve_forks)),
                                         cfg.kill_finder_ticks if cfg.kill_finder_ticks > 0 else None)
        self._reserve("curve", forks, ticks)
        params = dict(
            side=1 - me, plans=plans, refine_forks=0, robust=cfg.kill_finder_robust,
            prune_margin=cfg.kill_finder_prune if cfg.kill_finder_prune >= 0 else None,
            sim_s=cfg.kill_sim_s, lives_margin=cfg.kill_finder_margin, reactions=self._kill_reactions(),
            assume_ready=cfg.kill_finder_assume_ready, strip_attacker=cfg.strip_other, escalate=cfg.fork_escalate,
            **self._defender_model(obs), attacker_cash=cash + n_max * income, **self._shadow_arg(),
            **({"boost_twin": True} if self.behaviour.get("kill.boost_twin", False) else {}))
        fin = dict(rec=rec, levels=levels, level_of=level_of, plans=plans, pays=tuple(first.pays), cash=cash,
                   income=income, hold_sig=self._kill_pending_sig(obs),
                   regime=live_regime(self.model, cfg) if self.model is not None else "", base=self._base_hash(),
                   t0=time.perf_counter())
        tk = ticket("curve", int(obs.tick), int(obs.tick) + int(cfg.latency_ticks))
        return tk, ThinkInput(kind="curve", tick=int(obs.tick), round=int(obs.round), state=belief, qkind="KILL_CURVE",
                              params=params, budget=Budget(forks, ticks), applies_at=int(obs.tick), fin=fin)

    def _finish_curve(self, obs: "Observation", inp: ThinkInput, out: Any, tm: Any) -> None:
        """The kill curve's finish: the cycle spend (inline), the kill gate's record, the statistics, the levels'
        verdicts, the trace rows, the ``ThinkRecord``, the save-for-kill hold, the ``kill_curve`` row."""
        cfg = self.scfg
        f = inp.fin
        tick, rnd = inp.tick, inp.round
        rec, levels, level_of, plans = f["rec"], f["levels"], f["level_of"], f["plans"]
        cash, income = f["cash"], f["income"]
        base = ... if not self._deferred else f["base"]
        res = out.answer
        self._add_notes(out.notes)
        if not self._deferred:
            for s in out.spends:
                self._cycle.spend(*s)
        self._kill_gate.record(res)
        self.spend_stats["curve_thinks"] += 1
        self.spend_stats["curve_forks"] += res.forks
        rec["forks"] = res.forks
        for lv in levels:
            lv["verdicts"] = {v.plan.key: (v.verdict if v.robust is not False else "fragile") for v in res.evaluated
                              if level_of.get(v.plan.key) == lv["payouts"]}
        head = {"tick": tick, "round": rnd, "cash": round(cash, 2), "think": "curve:" + res.verdict,
                "opp_lives": res.lives, "plans_total": res.plans_total, "cash_regime": f["regime"]}
        for v in res.evaluated:
            self._trace_append("kill", {**head, **v.as_dict()}, v.plan, base=base)
        outcome = (f"curve kill {res.best.plan.key} ${res.best.cost:.0f} in {level_of[res.best.plan.key]} payouts"
                   if res.kill else f"curve {res.verdict} ({len(plans)} plans, {res.forks} forks)")
        wall = (tm.run_ms / 1000.0) if tm is not None and tm.run_ms is not None else time.perf_counter() - f["t0"]
        self.thinks.append(ThinkRecord(kind="curve", tick=tick, round=rnd, forks=res.forks, ticks=res.ticks,
                                       max_fork_ticks=max((v.ticks for v in res.evaluated), default=0),
                                       wall_s=wall, outcome=outcome))
        if res.kill and res.best is not None:
            plan = res.best.plan
            n = level_of[plan.key]
            pays = [p for p in f["pays"] if p >= tick]
            ready = (pays[n - 1] + 1) if len(pays) >= n else tick + n * int(round(6.0 / self._dt()))
            rec["kill"] = {"plan": plan.key, "cost": round(plan.cost, 2), "payouts": n, "ready": ready}
            self._kill_hold = {"plan": plan, "key": plan.key, "cost": float(plan.cost), "level": n, "ready": ready,
                               "created": tick, "sig": f["hold_sig"],
                               "expires": ready + int(round(cfg.kill_order_s / self._dt()))}
            self.spend_stats["kill_holds"] += 1
            self.orders.append(f"t{tick} r{rnd} save-for-kill {plan.key} ${plan.cost:.0f}: robust kill in "
                               f"{n} payout{'s' if n != 1 else ''} (cash ${cash:.0f}, income ${income:.0f}, ready "
                               f"t{ready}): eco and line steps hold the cash")
        if len(self.kill_curve) < cfg.kill_trace_max:
            self.kill_curve.append(rec)

    # ------------------------------------------------------------------ the economy planner (decision/econ.py)
    def _econ_knobs(self) -> dict[str, Any]:
        from bloonsim.decision.econ import DEFAULTS, knob

        return {name: knob(self.behaviour, name) for name in DEFAULTS}

    def _econ_on(self) -> bool:
        b = getattr(self, "behaviour", None)
        return bool(b is not None and b.get("econ.on", False)) and bool(self.searching) and self._forks is not None

    def _econ_busy(self) -> bool:
        return any(t.kind == "econ" for t, _i, _f in self._think_pending.values())

    def _econ_position(self, obs: "Observation") -> tuple:
        """The planner's position key (§1.1 cadence): the round, our board (id, type, tiers), our income, the
        pending purchases, the scan's signature. A verdict is reused while it holds (0 forks)."""
        towers = tuple(sorted((int(t.id), str(t.type_name), int(t.p1), int(t.p2)) for t in self._my_towers(obs)))
        pend = tuple(sorted(repr(p.action) for p in self._pending if p.kind in ("place", "upgrade", "sell")))
        return (int(obs.round), towers, round(float(obs.me.income or 0.0), 1), pend, self._scan_sig)

    def _econ_step(self, obs: "Observation") -> None:
        """The economy planner's think (``econ``, priority 2, periodic; ECONOMY_PLANNER §1.1): at most every
        ``econ.period_ticks`` and only when the position changed (:meth:`_econ_position`) or the verdict reached
        ``econ.max_age_ticks``; never while the scan fails (the fix rung owns the cash) or one is in flight."""
        if not self._econ_on() or int(obs.round) < 1 or obs.match_over or self._econ_busy():
            return
        k = self._econ_knobs()
        now = int(obs.tick)
        last = self._econ_launched
        if last is not None and now - int(last) < int(k["period_ticks"]):
            return
        key = self._econ_position(obs)
        v = self._econ
        from bloonsim.decision.actions import econ_fresh_tick, econ_yield_reason, scan_freezes_eco

        if v is not None and key == self._econ_key and now - econ_fresh_tick(v) < int(k["max_age_ticks"]):
            self.spend_stats["econ_cache_hits"] = self.spend_stats.get("econ_cache_hits", 0) + 1
            return
        # [e10_match15 fix 7] a failing scan stops the think only when the planner would yield to it (a fix
        # purchase or a trusted lethal forecast): a dead forecast with nothing holding keeps the planner thinking
        if scan_freezes_eco(self) and econ_yield_reason(self, getattr(self, "_scan", None)):
            return
        belief = self._belief()
        if self._native_refusal(belief) is not None:
            return
        got = self._prep_econ(obs, belief, k)
        if got is None:
            return
        self._econ_key, self._econ_launched = key, now
        self._launch(obs, got[0], got[1], run_econ, self._finish_econ)

    def _prep_econ(self, obs: "Observation", belief: Any, k: dict[str, Any]) -> tuple[Any, ThinkInput] | None:
        """The planner's frozen input (``econ.EconInput``): our farms and their next tiers priced by the engine's
        quote, farm #k+1 at the enactor's spot (``econ.max_farms``, lifted to his farm count while his economy rate
        is ahead: ``econ.match_his_farms``), the free cash (cash less pending), the reserves (threat reserve + kill
        due / order), the eco rung's real send and quota (the window's first option and its quota, else the
        income target's send and deficit: design §6 (e)), the scan's max loss, both economy rates."""
        from bloonsim.decision import econ as E
        from bloonsim.decision.actions import _kill_order_cost, kill_due_reserve
        from bloonsim.decision.behaviour import eco_sends_limit

        gd = self._gd_()
        me, rnd, tick = int(obs.player), int(obs.round), int(obs.tick)
        eco_types = set(self.cfg.defence.economy_towers)
        mine = list(self._my_towers(obs))
        towers = {t.id: t for t in mine}
        farms = tuple((int(t.id), str(t.type_name), int(t.p1), int(t.p2)) for t in sorted(mine, key=lambda t: t.id)
                      if t.type_name in eco_types and getattr(t, "kind", "tower") == "tower")
        cash = float(obs.me.cash or 0.0)
        free = cash - sum(float(p.cost) for p in self._pending)
        tr = self.threat_reserve
        thr = float(getattr(tr, "amount", 0.0) or 0.0) if tr is not None else 0.0
        if tr is not None and getattr(tr, "round_", None) is not None and rnd > int(tr.round_):
            thr = 0.0
        reserves = thr + max(kill_due_reserve(self), _kill_order_cost(self))
        ours = E.economy_parts(mine, obs.me.income, gd, rnd)
        his = E.economy_parts(obs.opponent_board.towers, obs.opponent.income, gd, rnd)
        his_farms = int(his["farm_count"])
        seen = getattr(self, "_econ_round_farms", None)
        if seen is None or int(seen[0]) != rnd:
            seen = self._econ_round_farms = (rnd, len(farms))
        n_max = E.max_farms_for(k, ours["total"], his["total"], his_farms, rnd=rnd, own=len(farms),
                                placed_this_round=len(farms) > int(seen[1]))
        place = None
        tower = "BananaFarm" if "BananaFarm" in eco_types else (sorted(eco_types)[0] if eco_types else None)
        loadout = tuple(getattr(self.info, "my_towers", None) or ())
        if tower is not None and tower in loadout and len(farms) < n_max:
            cost = self.knowledge.place_cost(tower)
            spot = self._enact_spot(obs, tower) if cost is not None else None
            if spot is not None:
                place = (tower, float(cost), PlaceTower(tower, float(spot[0]), float(spot[1])))

        def cost_of(a: Any) -> float | None:
            try:
                c = self._action_cost(obs, a, towers)
            except Exception:  # noqa: BLE001 - an unpriced tier: not a candidate
                return None
            return float(c) if c is not None else None

        def tier_cost(typ: str, path: int, tier: int) -> float | None:
            try:
                c = self.knowledge.upgrade_cost(typ, int(path), int(tier))
            except Exception:  # noqa: BLE001 - an unpriced tier: no bank chain
                return None
            return float(c) if c is not None else None

        try:
            from bloonsim.decision.reactions import sell_values

            sells = dict(sell_values(belief, gd, me))  # engine.towers.sell_value of our eco towers
        except Exception as e:  # noqa: BLE001 - no sell prices: no sell-to-fund move
            self._note(f"tick {tick}: econ sell values: {type(e).__name__}: {e}")
            sells = {}

        def sell_of(tid: int) -> float | None:
            return sells.get(int(tid))

        moves = E.candidates(farms, cost_of=cost_of, place=place, max_farms=n_max, max_moves=int(k["max_moves"]),
                             bank=bool(k["bank"]), tier_cost=tier_cost if k.get("bank_chain", True) else None,
                             sell_of=sell_of if k.get("sell_fund", True) else None, free=free, reserves=reserves)
        eco, quota = None, 0
        try:
            menu = {o.bloonset: o for o in obs.send_menu}
            c = self._eco_candidate(obs)
            opt = None
            if c is not None and c.bloonsets and c.open:
                opt, quota = menu.get(c.bloonsets[0]), int(c.max_sends)
            if self._eco_target() is not None:
                t_opt = opt if opt is not None else self._eco_target_send(obs)
                gain = float(t_opt.income_change) if t_opt is not None else None
                deficit = int(self._eco_target_deficit(obs, gain) or 0)
                quota = min(max(quota, deficit), int(eco_sends_limit(self.cfg.eco, self.behaviour)))
                opt = t_opt
            if opt is not None and float(opt.cost) > 0 and quota > 0:
                eco = (str(opt.bloonset), float(opt.cost), float(opt.income_change))
        except Exception as e:  # noqa: BLE001 - the planner without an eco candidate
            self._note(f"tick {tick}: econ eco candidate: {type(e).__name__}: {e}")
        pl = belief.players[me]
        lat = int(self.scfg.latency_ticks)
        inp = E.EconInput(tick=tick, round=rnd, me=me, cash=cash, free=free, reserves=reserves,
                          income=float(obs.me.income or 0.0), income_mult=float(getattr(pl, "income_multiplier", 1.0)),
                          farms=farms, moves=tuple(moves), eco=eco, eco_quota=int(quota),
                          max_loss=int(self._scan_max_loss(rnd)), knobs=dict(k), latency=lat + int(k["enact_ticks"]),
                          rate_ours=round(ours["total"], 1), rate_his=round(his["total"], 1),
                          banks=self._econ_banks(obs, k))
        tk = ticket("econ", tick, tick + lat)
        ti = ThinkInput(kind="econ", tick=tick, round=rnd, state=belief, qkind="ECON",
                        params={"inp": inp, "strip_attacker": bool(self.scfg.strip_other)}, budget=None,
                        applies_at=tick + lat,
                        fin=dict(t0=time.perf_counter(), key=self._econ_position(obs), parts=(ours, his), n_max=n_max,
                                 launch=self._econ_launch_pos(obs)))
        return tk, ti

    def _econ_banks(self, obs: "Observation", k: dict[str, Any]) -> tuple[tuple[int, float], ...]:
        """[econ.withdraw] Our banks' balances for the planner (the ledger's lower bound); () with the knob off."""
        from bloonsim.decision.actions import bank_ledger, withdraw_on

        if not k.get("withdraw") or not withdraw_on(self):
            return ()

        try:
            return tuple(sorted(bank_ledger(self, obs).balances.items()))
        except Exception as e:  # noqa: BLE001 - no balances: no withdraw candidate
            self._note(f"tick {obs.tick}: econ banks: {type(e).__name__}: {e}")
            return ()

    def _econ_launch_pos(self, obs: "Observation") -> tuple:
        """[e10_match15 t41055] The position a verdict's freshness compares: our board, his board, our cash."""
        mine = tuple(sorted((int(t.id), str(t.type_name), int(t.p1), int(t.p2)) for t in self._my_towers(obs)))
        try:
            his = tuple(sorted((int(t.id), str(t.type_name), int(t.p1), int(t.p2))
                               for t in (obs.opponent_board.towers or ())))
        except Exception:  # noqa: BLE001 - a hidden / partial board
            his = None
        return mine, his, float(obs.me.cash or 0.0)

    def _finish_econ(self, obs: "Observation", inp: ThinkInput, out: Any, tm: Any) -> None:
        """The planner's verdict: ``self._econ`` (with its position key), the statistics, the ``ThinkRecord`` with the
        declog fields (§4), one order line with both economy rates."""
        v = out.answer
        f = inp.fin
        v.sig = self._econ_position(obs) if f.get("key") is None else f["key"]
        # [e10_match15 t41055] a think that ran past max_age_ticks (the scan's forks starve it) was stale on arrival
        # ("stale (age 988)": farm:up 4-0 #1022 best "now", never bought): on an unchanged position (our board, his
        # board, our cash within the best move's price) its age counts from this finish tick
        launch = f.get("launch")
        v.fresh_tick = int(v.tick)
        if launch is not None:
            try:
                now = self._econ_launch_pos(obs)
                if (now[0] == launch[0] and now[1] == launch[1]
                        and abs(float(now[2]) - float(launch[2])) <= max(float(v.best.cost), 1.0)):
                    v.fresh_tick = max(int(v.tick), int(obs.tick))
            except Exception as e:  # noqa: BLE001 - the position tick then
                self._note(f"tick {obs.tick}: econ fresh: {type(e).__name__}: {e}")
        self._econ = v
        st = self.spend_stats
        st["econ_thinks"] = st.get("econ_thinks", 0) + 1
        st["econ_forks"] = st.get("econ_forks", 0) + int(v.forks)
        best = v.value_of(v.best.key)
        eco_v, hold_v = v.value_of("eco"), v.value_of("hold")
        ours, his = f["parts"]
        outcome = (f"econ best {v.best.key} ${v.best.cost:.0f} {best if best is None else round(best)} "
                   f"({v.forks} forks)")
        row = {"tick": int(v.tick), "round": int(v.round), "forks": int(v.forks), "answer": v.answer(),
               "verdict": "best:" + v.best.key, "cash": round(v.cash, 2), "income": round(v.income, 2),
               "free": round(v.free, 2), "reserves": round(v.reserves, 2), "horizon_tick": int(v.horizon_tick),
               "eco_send": v.eco_send, "eco_quota": int(v.eco_quota), "max_farms": int(f["n_max"]),
               "economy_us": round(ours["total"], 1), "economy_them": round(his["total"], 1),
               "economy_us_parts": {a: round(b, 1) for a, b in ours.items()},
               "economy_them_parts": {a: round(b, 1) for a, b in his.items()},
               "margin_eco": None if best is None or eco_v is None else round(best - eco_v, 1),
               "margin_hold": None if best is None or hold_v is None else round(best - hold_v, 1),
               "moves": [mv.as_dict() for mv in v.values]}
        wall = (tm.run_ms / 1000.0) if tm is not None and tm.run_ms is not None else float(v.wall_s)
        self.thinks.append(ThinkRecord(kind="econ", tick=int(v.tick), round=int(v.round), forks=int(v.forks),
                                       ticks=int(v.ticks),
                                       max_fork_ticks=max((int(mv.outcome.ticks) for mv in v.values
                                                           if mv.outcome is not None), default=0),
                                       wall_s=wall, outcome=outcome, econ=row))
        alt = " | ".join(f"{mv.move.key} {mv.value:.0f}{'' if mv.ok else ' x ' + mv.why}" for mv in v.values)
        self.orders.append(f"t{int(v.tick)} r{int(v.round)} econ think: best {v.best.key} ${v.best.cost:.0f} "
                           f"({alt}; H t{v.horizon_tick}, {v.forks} forks); ours {ours['total']:,.0f}/round vs "
                           f"his {his['total']:,.0f}/round")

    def _obs_keys(self, obs: "Observation") -> dict[str, Any]:
        """The parts of this decision's signatures that are functions of the Observation and the belief model alone,
        computed once per decision and shared by :meth:`_kill_gate_sig`, :meth:`_skip_threat`,
        :meth:`_kill_signature` and :meth:`_verdict_sigs` (act-fast §3): the two boards' tower tuples, the opponent's
        lives, their cash bound and its 25 % / 10 % buckets, the activations seen, the regime, our Tower Boost / Bloon
        Boost readiness, and with a verdict cache its :class:`~.verdicts.ObsKeys`, the opponent's power readiness
        keys and the leak tolerance. Keyed on the Observation object, its tick and the belief's update counter, so a
        new Observation or a belief update recomputes everything and every signature equals its per-call value."""
        m = self.model
        ver = getattr(m, "_version", None) if m is not None else None
        memo = self._obs_keys_memo
        if (memo is not None and memo["obs"] is obs and memo["tick"] == int(obs.tick) and memo["model"] is m
                and memo["version"] == ver and memo["verdicts"] is self.verdicts):
            return memo
        cfg = self.scfg
        names = self.cfg.power_names
        # the fields the kill gate's signature never read are optional (tests plant partial observations)
        powers = getattr(obs.me, "powers", None) or ()
        tb = next((p for p in powers if p.power == names.tower_boost), None)
        bbn = self._boost_name(obs)
        bb = next((p for p in powers if p.power == bbn), None)
        lives = obs.opponent.lives
        if lives is None and m is not None:
            lives = m.lives
        my_board = getattr(obs, "my_board", None)
        k: dict[str, Any] = {
            "obs": obs, "tick": int(obs.tick), "model": m, "version": ver, "verdicts": self.verdicts,
            "opp_towers": tuple(sorted((t.type_name, t.p1, t.p2) for t in (obs.opponent_board.towers or ()))),
            "my_towers": tuple(sorted((t.type_name, t.p1, t.p2)
                                      for t in ((my_board.towers if my_board is not None else None) or ()))),
            "opp_lives": lives, "regime": self._regime_kind(),
            "tb_ready": bool(tb and tb.uses_left > 0 and tb.ready_in <= 0),
            "bb_ready": bool(bb and bb.uses_left > 0 and bb.ready_in <= 0)}
        if m is not None:
            from bloonsim.decision.bounds import live_cash

            ocash = m.cash_hi(cfg.opp_cash_margin, cfg.opp_cash_abs)
            k.update(ocash_hi=ocash, ocash_b125=int(math.log(max(ocash, 1.0)) / math.log(1.25)),
                     ocash_b110=int(math.log(max(ocash, 1.0)) / math.log(1.10)),
                     acts=tuple(getattr(m, "activations", ())), n_acts=len(getattr(m, "activations", ())),
                     live_cash=live_cash(m, cfg), oinc=float(getattr(m, "income_est", 0.0) or 0.0))
        if self.verdicts is not None:
            from bloonsim.decision.verdicts import ObsKeys, opp_boost_key, opp_powers_key

            b = self.verdicts.buckets
            acts = k["acts"] if m is not None else ()
            k.update(obs_keys=ObsKeys.of(obs, opp_activations=acts, bloon_boost=names.bloon_boost, buckets=b),
                     opp_ready=opp_powers_key(m, obs.tick, b.ready_slack_s),
                     opp_boost=opp_boost_key(m, obs.tick, names.bloon_boost, b.ready_slack_s),
                     tolerance=self._tolerance(obs))
        self._obs_keys_memo = k
        return k

    def _kill_gate_sig(self, obs: "Observation") -> tuple:
        """What invalidates the kill gate's "not a kill" verdicts: the round, the opponent's board and lives, the
        powers they used (visible banners), their cash bound (25 % steps: their sell-and-upgrade reaction) and the
        cash model's regime (``eco`` / ``banking``: the defender's cash in the forks)."""
        k = self._obs_keys(obs)
        sig: tuple = (obs.round, k["opp_towers"], k["opp_lives"])
        if self.model is not None:
            # eco -> banking: the defender may hold the worst case, re-fork
            sig += (k["n_acts"], k["ocash_b125"], k["regime"])
        return sig

    def _regime_kind(self) -> str:
        """The cash model's regime without its payout count (``eco`` / ``banking``, ``measured:`` prefix; ``bound``
        for the worst case and the old ledger model): part of the kill gate's and the threat skip's signatures."""
        if self.model is None:
            return "bound"
        from bloonsim.decision.bounds import live_regime

        return ":".join(x for x in live_regime(self.model, self.scfg).split(":") if not x.isdigit())

    def _kill_gate_check(self, obs: "Observation", belief: Any, cash: float) -> Any:
        """The kill gate (``kill_gate`` "cheapest"; :class:`.killfinder.KillGate`): the lattice our cash affords up
        to the next payout (``kill_pending_reserve``; else ``kill_horizon_s``), then with the eco towers' sell value,
        minus the plans known to fail against this opponent. Counts a skip by reason."""
        from bloonsim.analysis._core import secs_to_ticks
        from bloonsim.decision.killfinder import KillGate
        from bloonsim.decision.reactions import sell_values
        from bloonsim.decision.rushes import cash_available

        cfg = self.scfg
        gd = self._gd_()
        me = obs.player
        st = self.kill_gate_stats
        if self._kill_gate is None:
            self._kill_gate = KillGate(cfg.kill_finder_prune if cfg.kill_finder_prune >= 0 else None)
        gate = self._kill_gate
        gate.observe(self._kill_gate_sig(obs))  # a pending kill is released by _kill_pending_step
        income = float(obs.me.income or 0.0)
        kw = dict(spacing_options=cfg.kill_finder_spacings, max_pairs=cfg.kill_finder_pairs)
        first = self._lattice(belief, me, obs.tick, cash=cash, income=income, horizon_s=cfg.kill_horizon_s, **kw)
        h_now = secs_to_ticks(cfg.kill_horizon_s)
        tick = int(first.view.tick)
        nxt = next((p for p in first.pays if p >= tick + h_now), None)
        horizon = cfg.kill_horizon_s
        if cfg.kill_pending_reserve and nxt is not None:
            horizon = max(horizon, (nxt + 2 - tick) / 60.0)  # the next payout is spendable from its tick + 1

        def lattice_for(c: float) -> Any:
            if c == cash and horizon == cfg.kill_horizon_s:
                return first
            # the second horizon (and the sell-funded cash) derive from the first lattice: the same sender view,
            # catalogue and powers, only ``cash_available`` differs (``rushes.Lattice.derive``; act-fast §3)
            return self._lattice(belief, me, obs.tick, cash=c, income=income, horizon_s=horizon, derive_from=first,
                                 **kw)

        eco = tuple(self.cfg.defence.economy_towers) + ("MonkeyBank",)
        # [dec-farm] no sell-funded kill under the sell gate (react.sell_rush_only): a sale answers a rush on our field
        sells = sell_values(belief, gd, me, eco) if cfg.kill_gate == "cheapest" and not self._sell_rush_only() else []
        if self._kill_pending is not None:
            res_gate = None
            why = "pending"
        else:
            res_gate = gate.check(lattice_for, cash, sells, max_plans=cfg.kill_finder_plans)
            why = res_gate.reason
        if res_gate is None or not res_gate.run:
            st["skipped"][why] = st["skipped"].get(why, 0) + 1
            from bloonsim.decision.killfinder import GateCheck

            return res_gate or GateCheck(False, why)
        res_gate.funding.update(avail_now=float(cash_available(first.view, cfg.kill_horizon_s, first.pays)),
                                payout_tick=nxt, cash=float(cash))
        h = self._kill_hold
        if h is not None:  # a released save-for-kill hold: its plan is forked first
            res_gate.plans = sorted(res_gate.plans, key=lambda p: p.key != h["key"])
        if res_gate.reason == "run_sell":
            st["ran_sell"] += 1
        return res_gate

    def _offset_budget(self) -> float:
        """The threat budgets' multiplier: ``threat_offset_budget`` when the start offsets go beyond 0, else 1."""
        from bloonsim.decision.vulnfinder import parse_offsets

        cfg = self.scfg
        return float(cfg.threat_offset_budget) if len(parse_offsets(cfg.threat_start_offsets)) > 1 else 1.0

    def _shadow_arg(self) -> dict[str, Any]:
        """[C10-1b] ``SearchConfig.fork_shadow`` for the finders' calls (no key when off: the think inputs as
        before)."""
        return {"shadow": True} if self.scfg.fork_shadow else {}

    def _defender_model(self, obs: "Observation") -> dict[str, Any]:
        """The kill finder's defender model (DESIGN.md "Defender model"): its reaction delay (the dataset's
        ``kill_defender_delay_q`` quantile, else the hand-set one), placements and lookahead budget, and its loadout
        from the Observation (the loadout when visible, else the tower types seen on their board: B4a)."""
        from bloonsim.decision.killfinder import defender_delay

        cfg = self.scfg
        delay = 0
        if cfg.kill_defender_delay_q >= 0:
            delay, _ = defender_delay(self.priors, cfg.kill_defender_delay_q)
        towers = obs.opponent.loadout_towers
        if towers is None:
            towers = tuple(sorted({t.type_name for t in (obs.opponent_board.towers or ())}))
        out = dict(reaction_delay=int(delay), places=bool(cfg.kill_defender_places),
                   defender_forks=int(cfg.kill_defender_forks), defender_towers=tuple(towers))
        mode = str(self.behaviour.get("kill.robust_sets", "joint") or "joint")
        if mode != "joint":  # [dec-rush] behaviour ``kill.robust_sets`` (killfinder.ROBUST_MODES; absent: the rule before)
            out["robust_mode"] = mode
        if self.behaviour.get("counter.defender", False):
            # [train-counter] counter.defender: the table's top-3 fixes for the opponent's board family at the round
            # bucket, offered to the kill finder's defender purchase choice (an opponent-model change: off by default)
            from bloonsim.decision.counters import board_family, round_bucket, towers_of_obs

            theirs = towers_of_obs(obs, opponent=True)
            if theirs is not None:
                fixes = self._counter_table().top_fixes(board_family(theirs, self._gd_()), round_bucket(obs.round), 3)
                if fixes:
                    out["defender_fixes"] = fixes
        prof = getattr(self, "_obs_profile", None)
        if prof is not None:  # [kill.observed_profile] the kill scan (queries _KILL_KW) and recheck_order read it
            kw = prof.kw()
            # [kill.observed_profile cash] his unspent cash at the think (the cash model's estimate: exact when his
            # cash is measured, never the fork's upper bound): a reaction set whose fork purchases exceed it plus
            # his payouts inside the rush is dropped from the robust requirement (KillFinder.unaffordable)
            oc = getattr(obs.opponent, "cash", None)
            try:
                his = self._opp_estimate(float(oc or 0.0))[0]
            except Exception:  # noqa: BLE001 -- no estimate: the observed cash, else no affordability seed
                his = oc
            if his is not None:
                kw = dict(kw, cash=round(float(his), 2))
            out["observed_profile"] = kw
        return out

    def _profile_step(self, obs: "Observation") -> None:
        """[kill.observed_profile] Feed the Observation to the response profile; one rule line the first time it
        reaches ``min_windows`` closed rush windows and whenever its set of shown response kinds changes after."""
        prof = getattr(self, "_obs_profile", None)
        if prof is None:
            return
        try:
            prof.update(obs)
        except Exception as e:  # noqa: BLE001 -- the profile never stops a decision; the pro-dataset sets stay
            self.orders.append(f"t{obs.tick} r{obs.round} kill.observed_profile error: {type(e).__name__}: {e}")
            self._obs_profile = None
            return
        kw = prof.kw()
        if int(kw["windows"]) < int(kw["min_windows"]):
            return
        shown = tuple(kw["shown"])
        if shown == self._obs_profile_shown:
            return
        from bloonsim.decision.actions import rule_note

        what = (f"{kw['windows']} rush windows, shown {','.join(shown) or 'nothing'}, "
                f"{kw['buys_per_window']} buys/window: ")
        what += ("the kill finder's robust sets follow his shown kinds" if self._obs_profile_shown is None
                 else f"shown kinds changed from {','.join(self._obs_profile_shown) or 'nothing'}")
        self._obs_profile_shown = shown
        rule_note(self, obs, "kill.observed_profile", what)

    def _counter_table(self) -> Any:
        """[train-counter] The behaviour's counter table (``counter.table``, default ``v1``;
        ``decision/counters.py``), loaded once per file; ``FileNotFoundError`` when a hook is on and the table is
        missing (a hook never runs silently without its table)."""
        from bloonsim.decision.counters import CounterTable

        return CounterTable.load(str(self.behaviour.get("counter.table", "v1")))

    def _counter_reserve(self, obs: "Observation") -> HoldAction | None:
        """[train-counter] ``counter.reserve``: from ``counter.reserve_window_s`` (default 20) before the start of
        the next round when that round is a calendar round R until it starts, a hold of the cheapest table fix
        covering the plan families that break our board family at R (the table's rows of (our family, R); no
        fork). It ends when R starts, and when the fix is bought (our family changes, so other rows apply, or an
        upgrade's source tower is gone). Eco then stays above it (the reserve rung)."""
        from bloonsim.decision.counters import (board_family, cover_fix, fix_applicable, next_calendar_round,
                                                towers_of_obs)

        R = next_calendar_round(int(obs.round))
        if R is None or R != int(obs.round) + 1 or obs.next_round_in is None:
            return None
        if float(obs.next_round_in) > float(self.behaviour.get("counter.reserve_window_s", 20.0)):
            return None
        towers = towers_of_obs(obs)
        table = self._counter_table()
        fix = cover_fix(table.rows_for(board_family(towers or (), self._gd_()), R))
        if fix is None or fix[1] <= 0.0 or not fix_applicable(fix[0], towers):
            return None
        until = int(obs.tick) + int(round(float(obs.next_round_in) / float(self._dt())))
        return HoldAction(amount=float(fix[1]), until=until, reason="reserve", source=f"counter:{fix[0]}",
                          gate=GateRef("fix", f"counter@{table.name or 'table'}:r{R}", "table"))

    def _kill_finder_think(self, obs: "Observation", belief: Any, cash: float, gate: Any = None) -> Any:
        """The kill check on the rush lattice and the exact kill finder (``SearchConfig.kill_finder``): every
        affordable plan at our round against the opponent's board in the belief, their reactions modelled from
        the belief's power trackers (derived from the activations seen). Logs every evaluated plan. ``gate``: the
        kill gate's check (its plans, lattice and attacker cash; the verdicts are recorded in the gate). Inline: the
        kill think's prep, run and the first part of its finish back to back (decision/thinks.py)."""
        inp = self._prep_kill_query(obs, belief, cash, gate)
        return self._finish_kill_query(obs, inp, run_kill(inp, self.should_stop, self._think_ctx()))

    def _prep_kill(self, obs: "Observation", belief: Any, cash: float, gate: Any, event: Any,
                   sig: tuple) -> tuple[Any, ThinkInput]:
        """Deferred: the kill think's ticket and input (``kill``, or ``counter`` on a rush event with
        ``counter_rush``; ready after ``rush_latency_ticks`` on an event, else ``latency_ticks``)."""
        cfg = self.scfg
        ev = event is not None
        inp = self._prep_kill_query(obs, belief, cash, gate, event=event, sig=sig)
        # [E10 match 11] the launch hold: eco and idle cash keep it while the think runs (actions.kill_think_hold)
        inp.fin["hold"], inp.fin["hold_src"] = self._kill_launch_hold(inp, cash)  # type: ignore[index]
        kind = ("counter" if cfg.counter_rush else "kill") if ev else "kill"
        ready = int(obs.tick) + int(cfg.rush_latency_ticks if ev else cfg.latency_ticks)
        # the periodic kill scan: priority 2 with the survive / threat thinks; a rush event's: EVENT_KILL_PRIORITY 1
        # [kill.no_yield] (e10_match15 r29: kill@40377 "[yielded for scan]", late 642 ticks) the previous verdict holds
        # a robust kill our cash pays: the think does not yield to the scan's forks (thinks.ThinkTicket.hold)
        last = getattr(self, "_kill_last", None)
        best = getattr(last, "best", None) if last is not None and getattr(last, "kill", False) else None
        hold = (bool(self.behaviour.get("kill.no_yield", False)) and self._kill_hot and best is not None
                and float(best.cost) <= float(cash) + 1e-9)
        return ticket(kind, int(obs.tick), ready, event=ev, hold=hold), inp

    def _kill_launch_hold(self, inp: ThinkInput, cash: float) -> tuple[float, str]:
        """[E10 match 11] What a launched kill think holds from eco and ``eco.idle_cash`` until its finish
        (``actions.kill_think_hold``; t16020-t16140: 12xZebraGroup1+r $4,752 dropped "$360 spent since the think" by
        the Pink sends issued during the think): bounded, never the whole cash (the kill scan runs one think after
        another), only while the previous kill verdict was a kill or fragile (a kill within reach; ``_kill_hot``):
        the previous verdict's plan (best, else fragile) when it is in the launched table and our cash affords it
        now (m11 t16020: the finder's tracked kill), else the table's cheapest plan our cash affords now; 0 with no
        table, no plan affordable now, or a previous verdict without a kill in sight (the continuous scan never
        blocks eco then)."""
        if not self._kill_hot:
            return 0.0, "no kill in sight"
        cash = max(0.0, float(cash))
        plans = list((inp.params or {}).get("plans") or ())
        afford = {str(p.key): float(p.cost) for p in plans if float(p.cost) <= cash + 1e-9}
        if not afford:
            return 0.0, "no plan affordable now"
        last = getattr(self, "_kill_last", None)
        v = (getattr(last, "best", None) or getattr(last, "fragile", None)) if last is not None else None
        key = str(v.plan.key) if v is not None else None
        if key in afford:
            return afford[key], f"previous verdict {key}"
        key = min(afford, key=lambda k: afford[k])
        return afford[key], f"cheapest {key}"

    def _prep_kill_query(self, obs: "Observation", belief: Any, cash: float, gate: Any = None, *, event: Any = None,
                         sig: tuple | None = None) -> ThinkInput:
        from bloonsim.decision.bounds import live_regime
        from bloonsim.decision.queries import Budget

        cfg = self.scfg
        me = obs.player
        rec = self._event_rec
        opp_cash_kill = None
        if rec is not None and rec.get("tick") == obs.tick:
            # the opponent's cash in the forks (their reactions: sell-and-upgrade) as the plans are enumerated: the
            # belief's bound after it saw the wave (reporting / tests; written at finish)
            opp_cash_kill = round(float(belief.players[1 - me].cash), 2)
        if gate is not None:
            lat, plans = gate.lattice, gate.plans
        else:
            lat = self._lattice(belief, me, obs.tick, cash=cash, income=float(obs.me.income or 0.0),
                                spacing_options=cfg.kill_finder_spacings, horizon_s=cfg.kill_horizon_s,
                                max_pairs=cfg.kill_finder_pairs)
            plans = lat.plans(cfg.kill_finder_plans)
        want_f = max(1, cfg.kill_finder_forks)
        want_t = cfg.kill_finder_ticks if cfg.kill_finder_ticks > 0 else None
        ctype, over = self._optype_compute()
        mult = over.get("kill_finder_forks_mult")
        if mult:  # [train-optype-hooks] a greedy opponent: the kill think forks deeper (its ticks cap follows)
            want_f = max(1, int(round(want_f * float(mult))))
            want_t = int(round(want_t * float(mult))) if want_t is not None else None
        forks, ticks = self._cycle.grant(want_f, want_t)
        if self.optype is not None:
            self._optype_grant = {"tick": int(obs.tick), "type": ctype, "want_forks": int(want_f),
                                  "forks": int(forks), "ticks": ticks}
        self._reserve("kill", forks, ticks)
        reactions = self._kill_reactions()
        ev = self._event_rec is not None and self._event_rec.get("tick") == obs.tick
        params = dict(
            side=1 - me, plans=plans, refine_forks=cfg.kill_finder_refine, robust=cfg.kill_finder_robust,
            prune_margin=cfg.kill_finder_prune if cfg.kill_finder_prune >= 0 else None,
            sim_s=cfg.kill_sim_s, lives_margin=cfg.kill_finder_margin, reactions=reactions,
            assume_ready=cfg.kill_finder_assume_ready, strip_attacker=cfg.strip_other, expand=lat.siblings,
            escalate=cfg.fork_escalate, **self._defender_model(obs),
            attacker_cash=gate.attacker_cash if gate is not None else None, **self._shadow_arg(),
            **self._kill_variant_kw(lat), **self._spec_read_kw(obs))
        fin = dict(rec=rec if opp_cash_kill is not None else None, opp_cash_kill=opp_cash_kill, gate=gate, cash=cash,
                   regime=live_regime(self.model, cfg),  # the defender's cash in the forks (reports only)
                   event=event, sig=sig, event_rec=self._event_rec, base=self._base_hash(), t0=time.perf_counter())
        return ThinkInput(kind="kill", tick=int(obs.tick), round=int(obs.round), state=belief, qkind="KILL",
                          params=params, budget=Budget(forks, ticks),
                          applies_at=obs.tick + (cfg.rush_latency_ticks if ev else cfg.latency_ticks), fin=fin)

    def _finish_kill_query(self, obs: "Observation", inp: ThinkInput, out: Any) -> Any:
        """The kill think's finish, first part (``_kill_finder_think``'s side effects): the event record's opponent
        cash, the kill gate's record, the statistics, the cycle spend (inline), ``_kill_hot`` / ``_kill_regime``,
        the trace rows. Returns the ``KillResult``."""
        f = inp.fin
        res = out.answer
        self._add_notes(out.notes)
        if f["rec"] is not None:
            f["rec"]["opp_cash_kill"] = f["opp_cash_kill"]
        gate = f["gate"]
        # our true cash: own pending purchases are in the belief and pay in the fork; the lattice plans with what is
        # left of the cash (plus the eco towers' sell value for a gate's sell-funded plans)
        if gate is not None:
            res.funding = dict(gate.funding)
            self._kill_gate.record(res)
        if res.kill:
            self.kill_gate_stats["found"] += 1
        if not self._deferred:
            for s in out.spends:
                self._cycle.spend(*s)
        self._kill_hot = res.verdict in ("kill", "fragile")  # fork_priority "auto": a kill is within reach
        self._kill_regime = f["regime"]
        head = {"tick": inp.tick, "round": inp.round, "cash": round(f["cash"], 2), "think": res.verdict,
                "opp_lives": res.lives, "plans_total": res.plans_total, "cash_regime": self._kill_regime}
        base = ... if not self._deferred else f["base"]
        for v in res.evaluated:
            self._trace_append("kill", {**head, **v.as_dict()}, v.plan, base=base)
        return res

    def _finish_kill(self, obs: "Observation", inp: ThinkInput, out: Any, tm: Any) -> None:
        """Deferred: the kill think's finish (both parts)."""
        f = inp.fin
        res = self._finish_kill_query(obs, inp, out)
        wall = (tm.run_ms / 1000.0) if tm is not None and tm.run_ms is not None else None
        self._kill_done(obs, res, tick=inp.tick, rnd=inp.round, event=f["event"], sig=f["sig"], t0=f["t0"],
                        rec=f["event_rec"], wall=wall)

    def _kill_done(self, obs: "Observation", res: Any, *, tick: int, rnd: int, event: Any, sig: Any, t0: float,
                   rec: Any, wall: float | None) -> None:
        """The kill think's finish, second part (``_kill_step``'s): the verdict-cache seeds, the ``ThinkRecord``, the
        event record's kill fields, the ``_Due`` (``counter`` on a rush event with ``counter_rush``), the skip
        signature."""
        cfg = self.scfg
        ev = event is not None
        if self.verdicts is not None:  # the think's verdicts seed the cache (they apply with its result)
            self._seed_kill(obs, res, tick + (cfg.rush_latency_ticks if ev else cfg.latency_ticks), periodic=not ev,
                            tick=tick)
        outcome = (f"lethal {res.best.plan.key} ${res.best.cost:.0f}" if res.best is not None
                   else "already dying" if res.verdict == "already"
                   else f"{res.verdict} ({res.forks} forks, {res.pruned} pruned, {res.unresolved} "
                        f"unresolved{', exhausted' if res.exhausted else ''})")
        wall = time.perf_counter() - t0 if wall is None else wall
        self.thinks.append(ThinkRecord(kind="kill", tick=tick, round=rnd, forks=res.forks, ticks=res.ticks,
                                       max_fork_ticks=max((v.ticks for v in res.evaluated), default=0),
                                       wall_s=wall, outcome=outcome, cash_regime=getattr(self, "_kill_regime", "")))
        if ev:
            if rec is not None:
                rec.update(kill_think_tick=tick, kill_wall_ms=round(wall * 1000.0, 2), kill_verdict=res.verdict,
                           kill_forks=res.forks, kill_ready=tick + cfg.rush_latency_ticks)
            kind = "counter" if cfg.counter_rush else "kill"
            self._due.append(_Due(tick + cfg.rush_latency_ticks, kind, (res, event) if kind == "counter" else res))
        else:
            self._due.append(_Due(tick + cfg.latency_ticks, "kill", res))
        self._kill_sig = None if res.kill else sig

    # ------------------------------------------------------------------ vulnerability finder and reactions (B3)
    def _make_reaction_policy(self, me: int) -> Any:
        from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy

        cfg = self.scfg
        kinds = {k.strip() for k in cfg.react_kinds.split(",") if k.strip()}
        rc = ReactionConfig.from_script(
            self.cfg, live_policy=True,  # the behaviour's power_policy (scarcity, eco stream in the forks) and prices
            behaviour=self.behaviour,
            delay_ticks=int(round(cfg.react_delay_s / self._dt())), min_rbe=float(cfg.react_min_rbe),
            window_s=float(cfg.react_window_s), on_leak=bool(cfg.react_on_leak), powers="powers" in kinds,
            sell_buy="sell_buy" in kinds, buys="buys" in kinds, targeting="targeting" in kinds,
            abilities="abilities" in kinds, eco_types=tuple(self.cfg.defence.economy_towers) + ("MonkeyBank",),
            sell_rush_only=self._sell_rush_only(), farm_sell_last=bool(self._farm_key("sell_last", False)),
            sell_min_loss=float(self._react_key("sell_min_loss", 25.0)),
            farm_sell_before_payback=bool(self._farm_key("sell_before_payback", True)),
            sale_confirm=self._farm_on() and bool(self._farm_key("sale_confirm", True)),
            sale_min_lives=float(self._farm_key("sale_min_lives", 40.0)),
            scan_gated=bool(self._react_key("scan_gated", False)),
            cash_bound=bool(self._react_key("cash_bound", False)))
        return ReactionPolicy(self._gd_(), me, rc)

    # ---- [dec-farm-policy] the farm rules (behaviour block ``farm``; absent = the rules before) ----
    def _farm_key(self, key: str, default: Any = None) -> Any:
        b = getattr(self, "behaviour", None)
        return b.get(f"farm.{key}", default) if b is not None else default

    def _react_key(self, key: str, default: Any = None) -> Any:
        """[dec-farm-2] Behaviour key ``react.<key>`` (``react.sell_min_loss``: the proportionality threshold)."""
        b = getattr(self, "behaviour", None)
        v = b.get(f"react.{key}", default) if b is not None else default
        return default if v is None else v

    @staticmethod
    def _forecast(rep: Any) -> tuple[float | None, bool]:
        """[dec-farm-2] The no-fix forecast of a vulnerability report: the worst lives lost by a judged plan's
        no-reaction fork (``RushVuln.base``) and whether one kills us; (None, False) without a fork."""
        bases = [v.base for v in getattr(rep, "vulns", ()) or () if getattr(v, "base", None) is not None]
        if not bases:
            return None, False
        lethal = any(b.death_tick is not None or (b.lives_before > 0 and b.lives_lost >= b.lives_before)
                     for b in bases)
        return float(max(b.lives_lost for b in bases)), lethal

    def _line_open(self, obs: "Observation") -> tuple[int | None, bool, bool]:
        """``LineMixin._line_open`` with the farm rules (owner after E10 match 5: "if farming is the eco method do
        so early and confidently"): a line step placing an eco tower after round ``farm.last_place_round`` (the pros'
        p50 round of their last farm placement) is skipped, the line goes on; up to that round it waits while one
        of our eco towers stands below tier ``farm.tier_before_next`` on its best path (the pros' previous farm is
        at tier 2+ when the next goes down in 1,811 of 1,915 placements)."""
        eco = tuple(self.cfg.defence.economy_towers) + ("MonkeyBank",)
        if self._farm_on():
            self._farm_refs(obs, eco)
        while True:
            i, open_, urgent = super()._line_open(obs)
            if i is None:
                return i, open_, urgent
            s = self.cfg.build[i]
            if s.kind in ("place", "upgrade") and s.tower not in eco:
                w = self._farm1_wait(obs, eco, i)
                if w is not None:  # [E10 match 13] farm #1 first: the line's defence steps wait for it
                    j, waits = w
                    if j is not None:
                        js = self.cfg.build[j]
                        return j, True, obs.round >= js.deadline()
                    if waits:
                        return i, False, False
                return i, open_, urgent
            if s.kind != "place" or s.tower not in eco:
                return i, open_, urgent
            if self._farm_on() and not self._farm_defended(obs, eco):
                j = self._farm_defence_step(obs, i, eco)
                if j is not None:
                    js = self.cfg.build[j]
                    j_open = obs.round >= js.min_round and not any(p.step == j for p in self._pending)
                    return j, j_open, obs.round >= js.deadline()
                # no defence step left in the line: the farm goes on (the scan / fix rungs defend it)
            last = self._farm_key("last_place_round")
            # [E10 match 9b fix 2] farm.min_farms: no skip while fewer eco towers stand (one farm all match 9b,
            # farm #2 skipped past last_place_round 13; pros: #2 r6, #3 r8.5)
            standing = sum(1 for t in self._my_towers(obs) if t.type_name in eco)
            if last is not None and int(obs.round) > int(last) and standing >= int(self._farm_key("min_farms") or 0):
                self._skip(i, f"farm rule: round {int(obs.round)} is past farm.last_place_round {int(last)}")
                continue
            tier = self._farm_key("tier_before_next")
            if tier is not None:
                low = [t for t in self._my_towers(obs) if t.type_name in eco and max(t.p1, t.p2) < int(tier)]
                if low:
                    return i, False, False
            return i, open_, urgent

    def _farm_on(self) -> bool:
        """[t7-farm] The farm policy is on (the behaviour's ``farm`` block sets ``tier_before_next``; the pro
        behaviour): the T7 rules below apply; absent, the rules before."""
        return self._farm_key("tier_before_next") is not None

    def _farm_refs(self, obs: "Observation", eco: tuple[str, ...]) -> None:
        """[t7-farm] Line steps bound to a tower that is gone (E10 match 6: the farm t0 sold at t1583, its upgrade
        steps 1 and 3 stayed the open line step for 11,000 ticks and the second farm step never became current):
        the ref re-binds to an own tower of the same type no ref names; else an eco tower's place step re-opens
        while ``round <= farm.replace_round`` (default ``farm.last_place_round``: the pros' farm window) unless a
        line ``sell`` step sold it on purpose; else every open step on the ref is dropped."""
        build = self.cfg.build
        dead = [ref for ref, d in self._dead_refs.items() if d]
        if not dead:
            return
        last = self._farm_key("replace_round", self._farm_key("last_place_round"))
        for ref in dead:
            steps = [i for i, s in enumerate(build) if s.ref == ref and not self._step_skipped[i]]
            if not steps:
                continue
            open_ = [i for i in steps if build[i].kind != "place" and not self._step_done[i]]
            places = [i for i in steps if build[i].kind == "place"]
            if not open_ and not places:
                continue
            tower = self._ref_tower_type(ref)
            named = set(self._refs.values())
            spare = [t for t in self._my_towers(obs) if t.type_name == tower and t.id not in named]
            if spare and open_:
                t = min(spare, key=lambda c: c.id)
                self._refs[ref] = int(t.id)
                self._dead_refs.pop(ref, None)
                self._note(f"tick {obs.tick}: ref {ref} re-bound to tower {t.id} ({tower}): its line steps go on")
                continue
            sold_on_purpose = any(build[i].kind == "sell" for i in steps)
            if (tower in eco and places and not sold_on_purpose and last is not None
                    and int(obs.round) <= int(last)
                    and not any(p.kind == "place" and p.ref == ref for p in self._pending)):
                self._dead_refs.pop(ref, None)
                self._refs.pop(ref, None)
                self._ref_pos.pop(ref, None)
                for i in places:
                    self._step_done[i] = False
                self._note(f"tick {obs.tick}: eco tower {ref} is gone in round {int(obs.round)} <= {int(last)}: "
                           f"its place step re-opens")
                continue
            for i in open_:
                self._skip(i, f"tower {ref!r} is gone")

    def _farm_defended(self, obs: "Observation", eco: tuple[str, ...]) -> bool:
        """[t7-farm] Farm #1 may go down (the pros place it round 1 and their first defence in rounds 2-3): once one
        of our eco towers stands, always; before, when the survival scan's latest forecast (``_scan``) does not fail
        (the field's loss within the round's tolerance), whether or not a non-eco tower stands. E10 match 11
        (2026-11-05): the rule before demanded a standing non-eco tower, so t191..t1703 (rounds 0-1, empty board,
        cash 650 -> 1,650) offered only ``line:2:place:MonkeyAce`` (not open before round 2) while the scan held
        (t1219 1 of 150 lives, t1522 10 of 150, tolerance 20); the farm came only after the t1825 scan fix, at t2346.
        No forecast yet (match start, the scan off or its fork in error): defended in rounds <= 2 (the pros' farm
        round), else only behind a standing non-eco tower. ``farm.first_defence`` > 0 (default 0: off) is the
        stricter mode: non-eco towers worth that many dollars in all must stand AND the forecast must not fail.
        ``_farm_why``: the reason when farm #1 is defended by the forecast alone ("" otherwise; the farm rung logs it)."""
        self._farm_why = ""
        mine = self._my_towers(obs)
        if any(t.type_name in eco for t in mine):
            return True
        k = self.knowledge
        value = 0.0
        n = 0
        for t in mine:
            if t.type_name in eco:
                continue
            n += 1
            c = k.place_cost(t.type_name) if k is not None else None
            value += float(c or 0.0)
        cur = getattr(self, "_scan", None)
        if cur is not None and getattr(cur, "error", ""):
            cur = None
        failing = cur is not None and bool(getattr(cur, "failing", False))
        strict = float(self._farm_key("first_defence", 0.0) or 0.0)
        if strict > 0:
            return n > 0 and value >= strict and not failing
        if cur is not None:
            if not failing and n == 0:
                self._farm_why = (f"farm #1 undefended: scan holds ({int(cur.lost)} lives lost <= tolerance "
                                  f"{int(cur.max_loss)}, forecast t{int(cur.tick)})")
            return not failing
        if int(obs.round) <= 2:
            if n == 0:
                self._farm_why = f"farm #1 undefended: no forecast yet, round {int(obs.round)} <= 2"
            return True
        return n > 0

    def _farm1_wait(self, obs: "Observation", eco: tuple[str, ...], i: int) -> tuple[int | None, bool] | None:
        """[E10 match 13] Farm #1 goes first (behaviour key ``farm.first``, the farm policy on): while no eco tower
        stands or is in flight and farm #1 may go down (``_farm_defended``: the scan's forecast holds; failing, the
        defence goes first as before), the line's non-eco place / upgrade step ``i`` does not take the cash. Match 13
        round 1: cash 900, the farm $1,100, line step 0 MonkeyAce $850 bought at t445 (and its 1-0); the farm came at
        t3603 (round 3); match 12 the same; the pros place the farm in round 1-2 and the defence after.
        Returns None (no farm wait), ``(j, True)``: the line's own open eco place step ``j`` after ``i`` becomes the
        open step (its price reserved by ``actions.farm_step_reserve``), ``(None, True)``: farm #1 outside the line
        (``actions.farm_first``): step ``i`` waits and ``_farm1_hold`` = ``(tick, tower, price)`` holds its price from
        eco (``actions.farm_step_reserve``); affordable, the farm rung buys it on this decision (``actions.farm_rung``,
        whatever the planner's verdict: [E10 match 16] t743 the step opened on 'affordable' and bought the Ace while
        the rung's stale 'hold' verdict bought nothing). The test is :meth:`_farm1_wanted`."""
        self._farm1_hold = None
        want = self._farm1_wanted(obs)
        if want is None:
            return None
        build = self.cfg.build
        j = next((k for k in range(i + 1, len(build))
                  if build[k].kind == "place" and build[k].tower in eco and not self._step_skipped[k]
                  and not self._step_is_done(k, obs)), None)
        if j is not None and (obs.round < build[j].min_round or any(q.step == j for q in self._pending)):
            j = None  # not open yet: farm #1 outside the line (the farm rung)
        if j is not None:
            tower = build[j].tower
            k = self.knowledge
            cost = k.place_cost(tower) if k is not None else None
            if cost is None:
                return None
        else:
            tower, cost = want
        cash = float(obs.me.cash)
        if j is None:
            # [E10 match 16] affordable or not, the line waits and the farm rung buys farm #1 (t743: cash 1,150 >=
            # 1,100, the rung on a stale planner 'hold' bought nothing and the opened line step bought the Ace)
            self._farm1_hold = (int(obs.tick), tower, float(cost))
        cur = getattr(self, "_scan", None)
        why = "scan holds" if cur is not None and not getattr(cur, "error", "") else "no forecast yet"
        rnd = int(obs.round)
        if getattr(self, "_farm1_noted", None) != rnd:
            self._farm1_noted = rnd
            from bloonsim.decision.actions import rule_note

            rule_note(self, obs, "farm.first", f"line waits for {tower} #1 ${float(cost):.0f} "
                                               f"(cash {cash:.0f}, {why})")
        return j, True

    def _farm1_wanted(self, obs: "Observation") -> tuple[str, float] | None:
        """[E10 match 16] Farm #1 still goes first, as ``(tower, price)``, else None: behaviour key ``farm.first``
        with the farm policy on, no eco tower of ours stands or is in flight, the loadout has the farm, a spot for it,
        and farm #1 may go down (``_farm_defended``: the scan's forecast holds; failing, the defence goes first).
        The one predicate of every purchase path: the line's non-eco steps wait (:meth:`_farm1_wait`,
        ``actions.econ_line_waits``), the farm rung buys farm #1 itself when the planner did not
        (``actions.farm_rung``), a threat reserve is not bought while the real field holds
        (:meth:`_farm1_keeps_reserve`). Match 16: the Ace first at t743 (a stale planner 'hold') and a Bloonchipper
        at t1892 (a threat reserve bought on a $75 rush event, the scan holding) before the farm (t4700, round 4).
        Cached per tick (the scan and the in-flight purchases in the key); one ``farm.first_wanted`` line per round."""
        tick = int(obs.tick)
        scan = getattr(self, "_scan", None)
        pend = getattr(self, "_pending", ()) or ()
        key = (tick, id(scan), len(pend), len(self._my_towers(obs)))
        c = getattr(self, "_farm1_wanted_at", None)
        if isinstance(c, tuple) and len(c) == 2 and c[0] == key:
            return c[1]
        got = self._farm1_wanted_now(obs, pend)
        self._farm1_wanted_at = (key, got)
        if got is not None:
            from bloonsim.decision.actions import rule_note

            rule_note(self, obs, "farm.first_wanted", f"{got[0]} #1 ${got[1]:.0f} before any defence purchase "
                                                      f"(cash {float(obs.me.cash):.0f}){self._farm_why_tail()}",
                      per_round=True)
        return got

    def _farm_why_tail(self) -> str:
        why = getattr(self, "_farm_why", "")
        return f"; {why}" if isinstance(why, str) and why else ""

    def _farm1_wanted_now(self, obs: "Observation", pend: Any) -> tuple[str, float] | None:
        b = getattr(self, "behaviour", None)
        if not self._farm_on() or b is None or not bool(b.get("farm.first", False)):
            return None
        eco = tuple(self.cfg.defence.economy_towers) + ("MonkeyBank",)
        if any(t.type_name in eco for t in self._my_towers(obs)):
            return None
        if any(getattr(q, "kind", "") == "place" and getattr(getattr(q, "action", None), "tower", None) in eco
               for q in pend):
            return None
        tower = next((t for t in eco if t == "BananaFarm"), None)
        info = getattr(self, "info", None)
        if tower is None or tower not in tuple(getattr(info, "my_towers", None) or ()):
            return None
        if not self._farm_defended(obs, eco):
            return None
        k = self.knowledge
        cost = k.place_cost(tower) if k is not None else None
        if cost is None:
            return None
        try:
            if self._enact_spot(obs, tower) is None:
                return None
        except Exception:  # noqa: BLE001 - no spot finder: no place for the farm
            return None
        return tower, float(cost)

    def _farm1_keeps_reserve(self, obs: "Observation", need: Any) -> bool:
        """[E10 match 16] A threat fix (source ``threat`` / ``event``, nothing of it bought yet) stays a reserve while
        farm #1 is wanted (:meth:`_farm1_wanted`) and the field survival scan of the real field holds (a forecast,
        no error, not ``failing``): no conversion on a rush event, no hold, no buy; its ``threat_reserve`` keeps
        holding eco. Bought as before when the scan fails (the scan's own need), farm #1 stands, or the need is a
        trusted lethal forecast (``_fix_lethal``: the pre-empt exception, an event re-check that dies). Match 16
        t1892: plan:2 Bloonchipper $600 bought on 3 BlueSpaced1 ($75) with the scan losing 8 of 150 (tolerance 10).
        One ``farm.first: threat buy <label> stays a reserve`` line per label and round."""
        if need is None or getattr(need, "source", "") not in ("threat", "event"):
            return False
        if float(getattr(need, "spent", 0.0) or 0.0) > 0 or int(getattr(need, "done", 0) or 0) > 0:
            return False
        label = str(getattr(getattr(need, "cand", None), "label", "?"))
        fl = getattr(self, "_fix_lethal", None)
        if isinstance(fl, dict) and fl.get(label):
            return False
        cur = getattr(self, "_scan", None)
        if cur is None or getattr(cur, "error", "") or bool(getattr(cur, "failing", False)):
            return False
        if self._farm1_wanted(obs) is None:
            return False
        rnd = int(obs.round)
        seen = getattr(self, "_farm1_reserve_noted", None)
        if not isinstance(seen, set):
            seen = self._farm1_reserve_noted = set()
        st = getattr(self, "spend_stats", None)
        if isinstance(st, dict):
            st["farm1_reserve_kept"] = st.get("farm1_reserve_kept", 0) + 1
        if (label, rnd) not in seen:
            seen.add((label, rnd))
            self.orders.append(f"t{int(obs.tick)} r{rnd} farm.first: threat buy {label} stays a reserve "
                               f"(scan holds, farm #1 wanted)")
        return True

    def _farm_defence_step(self, obs: "Observation", i: int, eco: tuple[str, ...]) -> int | None:
        """[t7-farm] The line's next open non-eco place step after the waiting farm step ``i`` (the defence the farm
        waits behind), None when the line has none left."""
        build = self.cfg.build
        for j in range(i + 1, len(build)):
            s = build[j]
            if s.kind != "place" or s.tower in eco or self._step_skipped[j] or self._step_is_done(j, obs):
                continue
            return j
        return None

    def _farm_scan_feed(self, obs: "Observation") -> None:
        """[t7-farm] The survival scan's forecast and its cheapest holding purchase to the reaction policy's sell
        gate (``ReactionConfig.sale_confirm``): ``(lives lost, dies)`` of the latest forecast (None without one or
        on a fork error), and the cheapest row of the latest search (at most ``refresh_ticks`` x 2 older than the
        forecast) that loses at most the scan's ``max_loss`` and does not die."""
        pol = self.reactions
        if pol is None:
            return
        pol.income = float(obs.me.income or 0.0)  # [react-cash-bound] one payout
        # [react-scan-first] the scan need's holding purchase and its deadline (a firing reaction issues it first)
        need = getattr(self, "_need", None)
        if need is not None and need.source == "scan":
            pol.scan_hold_actions = tuple(need.cand.actions)
            pol.scan_hold_deadline = int(need.needed_by)
        else:
            pol.scan_hold_actions, pol.scan_hold_deadline = (), None
        if not (pol.cfg.sale_confirm or getattr(pol.cfg, "scan_gated", False)):
            return
        cur = getattr(self, "_scan", None)
        if cur is None or getattr(cur, "error", ""):
            pol.scan_forecast, pol.scan_hold_cost = None, None
            pol.scan_tick = None
            return
        pol.scan_forecast = (float(cur.lost), bool(cur.dead))
        # [react-scan-gate] the forecast's tick, the lives it may lose and still hold, its age limit
        pol.scan_tick = int(cur.tick)
        pol.scan_max_loss = float(self._scan_param("max_loss", 10))
        pol.scan_stale_ticks = 2 * int(self._scan_param("refresh_ticks", 300))
        res = getattr(self, "_scan_last", None)
        hold = None
        age = 2 * int(self._scan_param("refresh_ticks", 300))
        if res is not None and int(cur.tick) - int(res.tick) <= age:
            ml = int(getattr(res, "max_loss", self._scan_param("max_loss", 10)))
            costs = [float(c) for _, c, n, d in (res.table or ()) if not d and int(n) <= ml]
            hold = min(costs) if costs else None
        pol.scan_hold_cost = hold

    def _sell_rush_only(self) -> bool:
        """[dec-farm] Behaviour key ``react.sell_rush_only`` (default on; owner 2026-11-04: "you shouldnt sell if a
        rush might come bruh sell if it DOES come"): a SellTower goes out only as a reaction to a rush on our field
        and only for the cash the covering purchase lacks (``ReactionConfig.sell_rush_only``); the kill gate's
        sell-funded plans are off (selling the eco to fund our own rush is no reaction to one)."""
        b = getattr(self, "behaviour", None)
        return bool(b.get("react.sell_rush_only", True)) if b is not None else True

    def _react(self, obs: "Observation") -> list[Any]:
        """One live decision of the reaction policy (the same ``decide`` the forks run)."""
        if self._dec_last is not None and obs.tick > self._dec_last:
            self._dec_period = obs.tick - self._dec_last
        self._dec_last = obs.tick
        if self.reactions is None or self._plan_v2:
            # [overhaul v2] the live decision player never emits the policy's actions: the policy observes every
            # Observation (rush events, the eco stream, own_field_sends; ``reactions.observe`` in _act) and is OUR
            # side's reaction model inside the planner's forks; every purchase is the planner's
            return []
        before = len(self.reactions.log)
        need = self._need
        if need is not None and need.done > 0:
            # [dec-react-cash] the fix need is being bought: the armed buy of the same candidate is not to buy it again
            self.reactions.forget(f"buy:{need.cand.label}", int(obs.tick), "the fix need buys it")
        # [dec-react-cash] our cash less what our issued purchases will take: a reaction the cash does not cover waits
        # for it (a buy armed when the cash was there, spent since by a line step) instead of being refused for cash
        cash = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)
        self._farm_scan_feed(obs)
        acts = self.reactions.live(obs, cash=cash)
        if need is not None and self._need is need and f"buy:{need.cand.label}" in self.reactions.issued_keys:
            # [dec-react-cash] the reaction bought the fix need's candidate (one think armed the buy and set the
            # need): the fix rung would place it again (refused invalid_placement) or buy the upgrade twice
            self._drop_need(obs, f"bought by the reaction buy:{need.cand.label}")
        for entry in self.reactions.log[before:]:
            if not entry.what.startswith("arm"):
                self.orders.append(f"t{entry.tick} r{obs.round} react {entry.what}")
                # [rule logging] the react knobs' counters (their lines are the policy's own, copied above)
                knob = ("react.scan_gated" if "scan holds" in entry.what
                        else "react.cash_bound" if entry.what.startswith("cash bound") else "")
                if knob:
                    self.spend_stats[knob] = self.spend_stats.get(knob, 0) + 1
        req = getattr(self.reactions, "scan_request", None)
        if req is not None and int(req[0]) == int(obs.tick):
            self._react_natural_leak(obs, int(req[1]))
        if acts:
            span = int(round(self.scfg.react_window_s / self._dt()))
            for rec in self.rush_events[-4:]:
                if rec.get("reaction_tick") is None and rec["first_tick"] <= obs.tick <= rec["tick"] + span:
                    rec["reaction_tick"] = obs.tick
                    rec["reaction"] = ",".join(type(a).__name__ for a in acts)
        return acts

    def _react_deadline_tick(self, obs: "Observation") -> int | None:
        """[live-deadline] A reaction's deadline: the survival scan's latest forecast's first lost life (else its
        death), the tick the executor caps the reaction's human sample by (``live.loop._urgency_mark``; e10_match11
        seq 334 / 340: react upgrades capped only at the p75 7.53 s on 14.4-14.6 s samples). None: no forecast, a
        fork error, a forecast older than ``scan.refresh_ticks`` x 2, or one that loses no life (the p75 cap)."""
        cur = getattr(self, "_scan", None)
        if cur is None or getattr(cur, "error", ""):
            return None
        if int(obs.tick) - int(cur.tick) > 2 * int(self._scan_param("refresh_ticks", 300)):
            return None
        lt = cur.leak_tick if cur.leak_tick is not None else cur.death_tick
        return None if lt is None else int(lt)

    def _react_natural_leak(self, obs: "Observation", lost: int) -> None:
        """[react-natural-leak] The reaction policy bought nothing for a leak with no send of his on our field
        (``ReactionConfig.scan_gated``, e10_match11 t14703): the survival scan's search decides. Launched here when the
        forecast fails and no search runs or already ran for this field (``_scan_step`` launches it first when it
        can); its fix need buys, if anything. One ``react.scan_gated`` rule line."""
        from bloonsim.decision.actions import rule_note

        cur = getattr(self, "_scan", None)
        if not self._scan_on() or cur is None or getattr(cur, "error", ""):
            tail = "no scan forecast"
        elif self._scan_busy:
            tail = "scan search running"
        elif not cur.failing:
            tail = f"scan holds ({int(cur.lost)} of {int(cur.lives)} lives), no search"
        elif self._need is not None and self._need.source == "scan":
            tail = f"scan fix {self._need.cand.label} under way"
        elif self._scan_sig is not None and self._scan_waiting(self._scan_sig):
            tail = "scan purchase waiting for its result"
        else:
            cash = self._own_cash(obs)
            ssig = (self._scan_sig, int(cash // max(1.0, float(self._scan_param("cash_step", 250.0)))))
            if ssig != self._scan_search_sig:
                self._scan_search_sig = ssig
                self._scan_launch(obs, cur, cash)
            tail = "scan search launched" if self._scan_busy else f"scan search: {self._scan_verdict_text()}"
        rule_note(self, obs, "react.scan_gated",
                  f"react: natural leak {int(lost)} lives, no send of his: targeting only, {tail}")

    # ------------------------------------------------------------------ rush events (DESIGN.md "Rush events ...")
    def _opp_cash_hi(self) -> float:
        cfg = self.scfg
        return float(self.model.cash_hi(cfg.opp_cash_margin, cfg.opp_cash_abs)) if self.model is not None else 0.0

    def _opp_income(self) -> float:
        """The opponent's income estimate for the rush threshold (the belief's lower bound: a smaller threshold
        reacts to more clusters; the old ledger model's estimate)."""
        m = self.model
        if m is None:
            return 0.0
        inc = getattr(m, "income", None)
        if callable(inc):
            return float(inc().lo)
        return float(getattr(m, "income_est", 0.0) or 0.0)

    def _record_of(self, event: Any) -> dict[str, Any] | None:
        for rec in reversed(self.rush_events):
            if rec["tick"] == event.tick:
                return rec
        return None

    def _rush_event(self, obs: "Observation") -> Any:
        """The rush event of this decision (``SearchConfig.rush_trigger``; :class:`.reactions.RushDetector`), or
        None. A decision where our reaction policy triggered (its RBE gate or a leak) is an event too. Opens the
        event's record in :attr:`rush_events`."""
        self._event_rec = None
        pre, self._pre_wave = self._pre_wave, None
        if self.rush is None:
            return None
        trig = self.reactions is not None and any(e.tick == obs.tick and e.what.startswith("trigger")
                                                  for e in self.reactions.log[-6:])
        ev = self.rush.take(obs.tick, triggered=trig, round_=int(obs.round))
        if ev is None:
            return None
        rec: dict[str, Any] = ev.as_dict()
        rec.update(opp_cash_hi_prev=round(pre[1], 2) if pre is not None else None,
                   payouts_between=pre[2] if pre is not None else None,
                   opp_cash_hi_now=round(self._opp_cash_hi(), 2),
                   armed=self.reactions.armed and "+".join(r.key for r in self.reactions.armed) or "none"
                   if self.reactions is not None else None,
                   reaction_tick=None, counter_tick=None)
        if self.reactions is not None:  # a reaction already issued for this cluster (before it reached the cost)
            first = next((e.tick for e in self.reactions.log if e.what.startswith("issue")
                          and ev.first_tick <= e.tick <= obs.tick), None)
            if first is not None:
                rec["reaction_tick"] = first
        self.rush_events.append(rec)
        self._event_rec = rec
        self.orders.append(f"t{obs.tick} r{obs.round} rush-event {ev.reason} {'+'.join(ev.waves[-3:])} "
                           f"${ev.cost:.0f} (first spawn t{ev.first_tick})")
        return ev

    def _accept_leaks(self, obs: "Observation", rep: Any, fix: Any, tol: int) -> None:
        """Log a rush the armed set holds with a loss inside the tolerance (no defence bought for it: user,
        2026-10-19, "it's ok to leak some bloons early game to set up better later")."""
        worst = None
        for v in rep.vulns:
            o = v.outcome or v.base
            if v.held and o is not None and o.lives_lost > rep.baseline_lost and (
                    worst is None or o.lives_lost > worst[1]):
                worst = (v.plan.key, o.lives_lost)
        if worst is not None and (obs.round, worst[0]) != self._accept_last:
            self._accept_last = (obs.round, worst[0])  # once per round and plan (the periodic thinks repeat it)
            self.orders.append(f"t{obs.tick} r{obs.round} accept-leak {worst[0]} -{worst[1]} lives within tolerance "
                               f"{tol}+{rep.baseline_lost}: no defence bought for it")

    def _finisher(self, obs: "Observation", res: Any) -> Any:
        """[kill.finisher] The doctrine rule (e10_match12: his 3 lives r15-r18, robust affordable kills $648-$4,125 at
        25+ decisions held by the counter-rush race, the match ended at r19): the cheapest robust kill of ``res``
        (the scan's own numbers: verdict kill, robust, its fork took all his lives) that our free cash pays now
        and whose RBE is at least his lives now: it ends the match, so it goes out whatever the response / danger /
        counter-rush state. None when the knob ``kill.finisher`` is off or no plan qualifies."""
        if res is None or not bool(self.behaviour.get("kill.finisher", False)):
            return None
        lives = int(getattr(obs.opponent, "lives", 0) or 0)
        if lives <= 0:
            return None
        free = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)
        best = None
        for v in res.evaluated:
            if v.verdict != "kill" or v.robust is not True or int(v.lives_taken) < lives:
                continue
            if float(v.plan.rbe or 0) < lives or float(v.plan.cost) > free + 1e-9:
                continue
            if v.plan.boost_index() is not None:
                pv = self._power_views(obs).get(self._boost_name(obs))
                if pv is None or pv.uses_left <= 0:
                    continue
            if best is None or float(v.plan.cost) < float(best.plan.cost):
                best = v
        return best

    def _finish_now(self, obs: "Observation", res: Any, v: Any, held_by: str) -> None:
        """[kill.finisher] Issue the finisher ``v`` of ``res`` now (the counter-rush wait, the race and the response
        state set aside: ``held_by`` names what would have held it); one ``kill.finisher`` rule line."""
        from bloonsim.decision.actions import rule_note

        self._counter = None
        self._kill = self._order_from_plan(v.plan, obs.tick, gate=GateRef("kill", f"kill@t{res.tick}", "finisher"),
                                           obs=obs)
        self.kill_gate_stats["sent"] += 1
        self.kill_gate_stats["finisher"] = self.kill_gate_stats.get("finisher", 0) + 1
        lives = int(getattr(obs.opponent, "lives", 0) or 0)
        self.orders.append(f"t{obs.tick} r{obs.round} kill {v.plan.key} ${float(v.plan.cost):.0f} finisher")
        rule_note(self, obs, "kill.finisher",
                  f"his {lives} lives <= RBE {v.plan.rbe} of {v.plan.key} ${float(v.plan.cost):.0f} (robust, "
                  f"{v.lives_taken}/{lives} in the think at t{res.tick}): sent regardless of {held_by or 'no hold'}")

    def _kill_gate_note(self, obs: "Observation") -> None:
        """[kill.gate] One rule line per decision whose kill scan holds an affordable robust kill (the latest kill
        think's best) and no kill order goes out: the reason the kill rung declines it (e10_match12 t16789-t20878:
        25+ decisions with no line). Knob ``kill.gate``."""
        if not bool(self.behaviour.get("kill.gate", False)):
            return
        res = self._kill_last
        if res is None or not res.kill or res.best is None or self._kill is not None:
            return
        v = res.best
        free = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)
        if float(v.plan.cost) > free + 1e-9:
            return
        from bloonsim.decision.actions import rule_note

        c = self._counter
        rf = self.__dict__.get("_kill_recheck_fail")
        if rf is not None and rf[0] == int(obs.tick):  # the order was made and the send-time re-check dropped it
            why = (f"the send-time re-check dropped {rf[1]}: set {rf[2]} took {rf[3]}/{rf[4]} (the think's verdict "
                   f"not current, or the knob kill.trust_think off)")
            rule_note(self, obs, "kill.gate", f"declined {v.plan.key} ${float(v.plan.cost):.0f} (robust, cash "
                                              f"${free:.0f}, his {getattr(obs.opponent, 'lives', None)} lives): {why}")
            return
        if c is not None:
            race = c.get("race")
            why = (f"counter-rush wait for a survive verdict on the rush event t{c['event'].tick}"
                   + (f" (race {c.get('race_logged')})" if c.get("race_logged") else "")
                   + (f" (race {race['why']})" if race is not None and not race.get("resolved", True) else "")
                   + f", expires t{c['expires']}")
        elif self._kill_pending is not None:
            why = f"kill_pending {self._kill_pending['plan'].key} until t{self._kill_pending['payout_tick']}"
        elif self._need is not None and not (self._trust_think_on() and self._need_reserve(obs)):
            why = f"fix need {self._need.cand.label} ({self._need.source}: comes before the kill)"
        elif self._kill_busy:
            why = "a kill think in flight (its verdict replaces this one; kill.resend sends it once)"
            self.kill_gate_stats["busy_declined"] = self.kill_gate_stats.get("busy_declined", 0) + 1
        elif self._responding(int(obs.tick)):
            why = "the reaction policy responds to a rush"
        elif int(obs.tick) <= self._danger_until:
            why = f"danger pause until t{self._danger_until}"
        elif self._need is not None:
            why = f"fix need {self._need.cand.label}"
        else:
            why = f"no order made from the think at t{res.tick} (dropped or superseded)"
        rule_note(self, obs, "kill.gate", f"declined {v.plan.key} ${float(v.plan.cost):.0f} (robust, cash "
                                          f"${free:.0f}, his {getattr(obs.opponent, 'lives', None)} lives): {why}")

    def _hold_kill(self, obs: "Observation", res: Any, event: Any) -> None:
        """A kill found while (or right after) the opponent rushed us: a counter-rush, sent once the defence
        verdict on the field for ``event`` says held (:meth:`_counter_step`). [kill.finisher] A kill that ends the
        match (:meth:`_finisher`) goes out now instead."""
        fin = self._finisher(obs, res)
        if fin is not None and self._kill is None:
            self._finish_now(obs, res, fin, f"the counter-rush wait (rush event t{event.tick})")
            return
        fv = self._field_verdict
        held = fv is not None and fv[0] == event.tick and fv[1]
        self._counter = {"res": res, "event": event, "rec": self._record_of(event),
                         "expires": obs.tick + int(round(self.scfg.counter_rush_wait_s / self._dt())),
                         "verified": held, "verified_at": fv[2] if held and fv is not None else None,
                         "mode": "held" if held else None, "lives_left": fv[3] if held and fv is not None else None}
        self.orders.append(f"t{obs.tick} r{obs.round} counter-rush found {res.best.plan.key} ${res.best.cost:.0f} "
                           f"after opponent send at tick {event.first_tick}: "
                           + ("defence held, send next decision" if held else "waiting for a survive verdict"))

    def _unheld_event(self, obs: "Observation") -> Any:
        """The rush event whose field verdict (the latest re-check) is not held, within ``react_window_s`` of it, or
        None: a kill found then waits for a held verdict like a counter-rush (a rush while leaking is a loss)."""
        if not self.scfg.counter_rush:
            return None
        if self._counter is not None:
            return self._counter["event"]
        fv = self._field_verdict
        if fv is None or fv[1] or obs.tick - fv[0] > int(round(self.scfg.react_window_s / self._dt())):
            return None
        return next((e for e in reversed(self.rush.events) if e.tick == fv[0]), None) if self.rush else None

    def _counter_step(self, obs: "Observation") -> None:
        """Send a pending counter-rush once our defence against the wave on the field is verified held (the event
        re-check's verdict applied at an earlier decision); drop it after ``counter_rush_wait_s``."""
        c = self._counter
        if c is None:
            return
        res, event = c["res"], c["event"]
        if self._kill is not None or obs.tick > c["expires"]:
            if self._kill is None:
                self.orders.append(f"t{obs.tick} r{obs.round} counter-rush dropped {res.best.plan.key}: no verdict "
                                   f"that we survive within {self.scfg.counter_rush_wait_s:.1f} s")
            self._counter = None
            return
        if not c["verified"]:  # [kill.finisher] a counter-rush that ends the match is not held for the verdict
            fin = self._finisher(obs, res)
            if fin is not None:
                self._finish_now(obs, res, fin, f"the counter-rush wait (rush event t{event.tick}, "
                                                f"race {c.get('race_logged') or 'pending'})")
                return
        race = c.get("race") if c.get("mode") == "race" else None
        if race is not None and c["verified"]:
            k_now = self._race_kill_tick(race, obs.tick)
            margin = self._spend_policy("counter_rush_race_margin_ticks")
            if race["D"] is not None and k_now >= race["D"] - margin:  # the send slipped: the race is lost now
                c.update(verified=False, verified_at=None, mode=None)
                self.orders.append(f"t{obs.tick} r{obs.round} counter-rush race lost {res.best.plan.key}: they die "
                                   f"at {k_now}, we die at {race['D']} (margin {margin}): not sent")
                return
        if c["verified"] and c["verified_at"] is not None and c["verified_at"] < obs.tick:
            why = self._kill_unaffordable(obs, res)
            if why:  # I3: the event's fix / reaction purchases since the kill think took its cash
                self._counter = None
                self._drop_kill(obs, res.best.plan.key, f"counter-rush unaffordable ({why})")
                return
            self._kill = self._order_from_plan(res.best.plan, obs.tick, source="counter", obs=obs,
                                               gate=GateRef("counter", f"kill@t{res.tick}", str(c.get("mode") or "held")))
            self.kill_gate_stats["sent"] += 1
            if race is not None:
                self.spend_stats["race_sent"] += 1
                d = race["D"]
                margin = (f"counter-rush race: they die at {self._race_kill_tick(race, obs.tick)}, we die at "
                          + ("never (every failing plan leaves us alive)" if d is None else
                             f"{d}" + ("" if race["exact"] else " at the earliest"))
                          + f", margin {self._spend_policy('counter_rush_race_margin_ticks')}")
            else:
                margin = (f"defence {c.get('mode') or 'held'}, worst case {c.get('lives_left')} lives left, margin "
                          f"{self.scfg.counter_rush_min_lives}")
            self.orders.append(f"t{obs.tick} r{obs.round} kill {res.best.plan.key} ${res.best.cost:.0f} counter-rush "
                               f"after opponent send at tick {event.first_tick} ({margin})")
            if c["rec"] is not None:
                c["rec"]["counter_mode"] = c.get("mode")
                c["rec"]["counter_lives_left"] = c.get("lives_left")
                if race is not None:
                    c["rec"]["counter_race"] = {"K": self._race_kill_tick(race, obs.tick), "D": race["D"],
                                                "exact": race["exact"]}
            if c["rec"] is not None:
                c["rec"]["counter_tick"] = obs.tick
                c["rec"]["counter"] = res.best.plan.key
            self._counter = None

    # ------------------------------------------------------------------ spending rules (DIAG_BR fixes 5 / 6)
    def _spend_policy(self, key: str) -> int:
        """A spending-policy value: the ``SearchConfig`` field (an alias of the behaviour's ``spend.<key>``, filled
        at construction), None = the behaviour's value (formerly ``decision/bounds.json`` ``spend_policy``)."""
        v = getattr(self.scfg, key)
        if v is None or v == "":
            v = self.behaviour.get(f"spend.{key}", 0)
        return int(v)

    def _opp_estimate(self, opp_cash: float) -> tuple[float, float]:
        """(cash, income) of the opponent cash model's estimate now (the preset's, or the lenient one when the
        player plans with the worst case): the early defence rule's affordability, never the worst-case bound."""
        from bloonsim.decision.belief import OpponentBelief
        from bloonsim.decision.bounds import live_estimate, model_for

        e = live_estimate(self.model, self.scfg)
        if e is None and isinstance(self.model, OpponentBelief):
            e = model_for("lenient").estimate(self.model)
        if e is None:
            return float(opp_cash), self._opp_income()
        return float(e.cash), float(e.income)

    def _early_defence(self, obs: "Observation", rep: Any, opp_cash: float) -> dict[str, Any] | None:
        """The early defence rule (DIAG_BR fix 5; DESIGN.md "Early defence rule"). None when it does not apply (from
        round ``early_defence_round``, or the rule off); else ``{"rep": the report restricted to the failing plans a
        fix may be bought for (None: none), "skipped": [(plan key, reason)]}``. A failing plan qualifies when it is
        beyond the leak tolerance (``dead`` / ``broken``: an ``unresolved`` / ``error`` fork shows no loss beyond it)
        and the opponent's cash estimate affords it now plus at most one payout (its purchases up to the next payout
        when the last one comes before it). The rush on the field (an event re-check's ``seen`` plan) is real and
        always qualifies. (The rule itself is ``thinks.early_defence``, which the threat think's run calls on the
        inputs :meth:`_early_inputs` freezes at prep.)"""
        return early_defence(rep, **self._early_inputs(obs, opp_cash))

    def _early_inputs(self, obs: "Observation", opp_cash: float) -> dict[str, Any]:
        """The early defence rule's inputs (prep): the spend policy's round, the opponent cash model's estimate and
        a snapshot of the belief's payout schedule; the estimate only when the rule can apply (before the round)."""
        rnd = self._spend_policy("early_defence_round")
        out: dict[str, Any] = {"round_limit": rnd, "round_": int(obs.round), "cash": 0.0, "income": 0.0,
                               "now": int(obs.tick), "payouts": None}
        if rnd <= 0 or int(obs.round) >= rnd:
            return out
        out["cash"], out["income"] = self._opp_estimate(opp_cash)
        if getattr(self.model, "_payouts_between", None) is not None:
            out["payouts"] = tuple(getattr(self.model, "payouts", ()) or ())
        return out

    def _empty_board_inputs(self, obs: "Observation", cands: Sequence[Any]) -> dict[str, Any] | None:
        """[dec-empty-board] The empty-board rule's inputs (prep; :func:`empty_board_fix`), None with the behaviour
        key ``threat.empty_board`` off: our towers ``(type, p1, p2)`` with the placements still pending, the cash we
        hold now (pending purchases off), ``threat.empty_board_reserve``, the single-placement defence candidates,
        the pending need's label."""
        b = self.behaviour
        if not bool(b.get("threat.empty_board", False)):
            return None
        board = [(t.type_name, int(t.p1), int(t.p2)) for t in self._my_towers(obs) if t.kind == "tower"]
        board += [(p.action.tower, 0, 0) for p in self._pending if isinstance(p.action, PlaceTower)]
        places = tuple(c for c in cands if len(c.actions) == 1 and isinstance(c.actions[0], PlaceTower))
        m = self.enact
        if m.active:  # [dec-reactions] never a tower the enactor's results made unplaceable
            places = tuple(c for c in places if not m.banned_now(c.actions[0].tower))
        return {"board": tuple(board), "cash": self._own_cash(obs), "cands": places,
                "reserve": float(b.get("threat.empty_board_reserve", 0.0) or 0.0),
                "need": self._need.cand.label if self._need is not None else None}

    def _threat_class_inputs(self, obs: "Observation", opp_cash: float) -> Any:
        """[dec-threat-classes] The threat classes' inputs (``threats.ThreatInputs``, frozen at prep): the opponent's
        cash now (the belief's ``cash()``: the exact value when the Observation shows it, the upper bound when it is
        hidden), the cash model's income estimate, the belief's payout schedule, the latency and the behaviour's
        ``threat.*`` keys."""
        from bloonsim.decision.threats import ThreatInputs

        b, m = self.behaviour, self.model
        cash_now = float(opp_cash)
        cb = getattr(m, "cash", None)
        if callable(cb):
            cash_now = float(cb().hi)
        _, inc = self._opp_estimate(opp_cash)
        pays = (tuple(int(t) for t in (getattr(m, "payouts", ()) or ()))
                if getattr(m, "_payouts_between", None) is not None else None)
        rt = None
        if bool(b.get("threat.react_human", False)):  # [eco-first] reactive in time = seen + human + enactor inputs
            from bloonsim.decision.threats import human_react_ticks

            rt = human_react_ticks(float(b.get("threat.react_seen_s", 0.5)), float(b.get("threat.react_human_s", 3.5)),
                                   float(b.get("threat.react_input_s", 0.7)), int(b.get("threat.react_inputs", 3)),
                                   dt=float(self._dt()))
        return ThreatInputs(react_ticks=rt,round_=int(obs.round), now=int(obs.tick), opp_cash=cash_now, opp_income=float(inc),
                            payouts=pays, latency_ticks=int(self.scfg.latency_ticks),
                            margin_ticks=int(b.get("threat.react_margin_ticks", 60)),
                            react=bool(b.get("threat.react", False)), pct=float(b.get("threat.profile_pct", 10.0)),
                            min_rushes=int(b.get("threat.profile_min_rushes", 20)),
                            profile_path=b.get("threat.profile") or None)

    def _log_early(self, obs: "Observation", early: dict[str, Any]) -> None:
        """Count an early-rule think and log each skipped plan with its reason (once per round and plan: the
        periodic thinks repeat it)."""
        st = self.spend_stats
        st["early_thinks"] += 1
        st["early_skipped_plans"] += len(early["skipped"])
        if early["rep"] is None:
            st["early_no_fix"] += 1
        for key, why in early["skipped"]:
            if (int(obs.round), key) in self._early_logged:
                continue
            self._early_logged.add((int(obs.round), key))
            self.orders.append(f"t{obs.tick} r{obs.round} early-defence skip {key}: {why}: no fix bought for it")

    @staticmethod
    def _prefer_plan_step(fix: Any, cands: Sequence[Any]) -> tuple[Any, bool]:
        """The early rule's preference: the cheapest base-plan prefix that held every tested plan instead of a
        catalogue purchase (``fix_with_reactions`` only discounts plan steps). Returns (fix, switched)
        (``thinks.prefer_plan_step``)."""
        return prefer_plan_step(fix, cands)

    def _race_kill_tick(self, race: dict[str, Any], send_tick: int) -> int:
        """The opponent's death tick in the kill's fork, shifted by the delay from the kill think to ``send_tick``."""
        return race_kill_tick(race, send_tick)

    def _race_deaths(self, obs: "Observation", belief: Any, me: int, rep: Any, *, sim_s: float, opp_cash: float,
                     period: int) -> dict[str, Any]:
        """The counter-rush race's two ticks (DIAG_BR fix 6) after a failing survive re-check: K = the pending
        kill's fork death tick of the opponent (shifted to the earliest send), D = the earliest death tick of ours
        among the failing plans. Only "D >= K + margin or not" matters (once they die the match is over), so a plan
        that broke (fewer than ``counter_rush_min_lives`` left: the fork stopped before any death) is decided by its
        break tick when that already clears K + margin (a lower bound of its death), else it is re-forked with the
        live policy, no tolerance and its horizon cut at K + margin, earliest break first: a death there is D (the
        race is lost, the search stops), no death means D >= K + margin. ``resolved`` False (an incomplete report,
        an unresolved or error survive fork, no kill death tick, more re-forks than ``counter_rush_race_forks``, an
        error re-fork) keeps the no-send rule. ``D`` None = no failing plan kills us; ``exact`` False = D is a
        lower bound. (The race is ``thinks.race_deaths``: the survive think's run calls it on the inputs
        :meth:`_race_inputs` freezes at prep; this wrapper runs it now, its re-forks' trace rows appended.)"""
        from bloonsim.decision.thinks import race_deaths

        out, trace = race_deaths(self._think_ctx(), rep, notes=self.queries,
                                 **self._race_inputs(obs, belief, me, sim_s=sim_s, opp_cash=opp_cash, period=period,
                                                     policy=self._think_policy()))
        for rec, plan in trace:
            self._trace_append("vuln", rec, plan)
        return out

    def _race_inputs(self, obs: "Observation", belief: Any, me: int, *, sim_s: float, opp_cash: float, period: int,
                     policy: Any) -> dict[str, Any]:
        """The counter-rush race's inputs (prep): the pending kill, the spend policy's margin, the budgets."""
        cfg = self.scfg
        return dict(counter_res=self._counter["res"], belief=belief, me=me, tick=int(obs.tick), round_=int(obs.round),
                    sim_s=sim_s, opp_cash=opp_cash, period=period, latency_ticks=int(cfg.latency_ticks),
                    margin=self._spend_policy("counter_rush_race_margin_ticks"),
                    race_forks=int(cfg.counter_rush_race_forks), policy=policy,
                    stamp_delay=int(cfg.react_stamp_ticks), strip_attacker=bool(cfg.strip_other))

    def _race_verdict(self, obs: "Observation", c: dict[str, Any], race: dict[str, Any], lives_left: int) -> None:
        """Apply a race result to the pending counter-rush ``c`` (a failing survive verdict): verified (mode
        "race") when K at the next decision's send < D - margin, else logged once per counter-rush."""
        st = self.spend_stats
        key = c["res"].best.plan.key
        if not race["resolved"]:
            st["race_unresolved"] += 1
            if c.get("race_logged") != "unresolved":
                c["race_logged"] = "unresolved"
                self.orders.append(f"t{obs.tick} r{obs.round} counter-rush race unresolved {key}: {race['why']}: "
                                   f"not sent")
            return
        margin = self._spend_policy("counter_rush_race_margin_ticks")
        k = self._race_kill_tick(race, obs.tick + max(1, int(self._dec_period)))
        d = race["D"]
        if d is None or k < d - margin:
            st["race_won"] += 1
            c.update(verified=True, verified_at=obs.tick, mode="race", lives_left=lives_left, race=race)
            return
        st["race_lost"] += 1
        if c.get("race_logged") != "lost":
            c["race_logged"] = "lost"
            self.orders.append(f"t{obs.tick} r{obs.round} counter-rush race lost {key}: they die at {k}, we die at "
                               f"{d}{'' if race['exact'] else ' at the earliest'} (margin {margin}): not sent")

    def _tolerance(self, obs: "Observation") -> int:
        """Lives a rush may cost and still count as held: ``bounds.vuln_tolerance`` (the leak table of
        ``decision/bounds.json``, or ``leak_tolerance_lives`` when set, by round bucket; ``""`` =
        ``vuln_tolerance_frac`` of our lives), capped by our lives - 1 and ``threat_tolerance_max``. The planner's
        judge reads the same table."""
        from bloonsim.decision.bounds import vuln_tolerance

        cfg = self.scfg
        if cfg.leak_tolerance_lives is None:  # the behaviour's table (the default behaviour's = bounds.tolerance_table)
            if str(self.behaviour.get("leak_tolerance.source", "table")) == "profile":
                # [dec-threat-classes] B9 (b): the per-round p75 of the lives pros lose (decision/rush_profile.json)
                from bloonsim.decision.profiles import load_profile

                table = load_profile(self.behaviour.get("threat.profile") or None).tolerance_table()
            else:
                table = str(self.behaviour.get("leak_tolerance.lives", ""))
            cfg = replace(cfg, leak_tolerance_lives=table)
        return vuln_tolerance(cfg, int(obs.round), int(obs.me.lives or 0))

    def _field_plan(self, belief: Any, me: int, event: Any) -> tuple[Any, float]:
        """The rush on the field as a plan of the vulnerability finder: no further send (the waves seen are in the
        belief state: the head once its first bloon is out), its horizon long enough for the seen waves' slowest
        bloon to cross our sent route (``analysis.coverage.rush_tail_s``) after the last one finished spawning.
        Returns (plan, the forker's ``sim_s``)."""
        from bloonsim.analysis._core import BLOON_BOOST, SendOrder
        from bloonsim.analysis.coverage import rush_tail_s
        from bloonsim.analysis.sends import Rush
        from bloonsim.decision.rushes import RushPlan

        gd = self._gd_()
        boosted = any(p == BLOON_BOOST and belief.tick - t < 12 * 60 for t, p in getattr(self.model, "activations", ()))
        rush = Rush(sends=tuple(SendOrder(b) for b in event.waves if b), boost=boosted)
        sim_s = float(self.scfg.threat_sim_s)
        if rush.sends:
            sim_s = rush_tail_s(rush, gd, sim_s=sim_s, state=belief, defender=me)
            last = event.waves[-1]
            try:
                d = gd.send(last)
                sim_s += float(d.quantity) * float(d.interval)  # the head may still be spawning
            except KeyError:
                pass
        plan = RushPlan(sends=(), purchase_ticks=(), wave_starts=(), wave_pops=(), first_spawn_tick=event.first_tick,
                        boost_tick=None, composition=(("field", len(event.waves)),), spacing="seen", boost="none",
                        fraction=1.0, level=0, cost=float(event.cost), eco=0.0, rbe=int(event.rbe), prior=0.0,
                        tick0=int(belief.tick))
        return plan, sim_s

    def _vuln_think(self, obs: "Observation", event: Any = None, survive: bool = False) -> None:
        """The threat check with the vulnerability finder: the opponent's rush lattice (belief cash upper bound and
        Bloon Boost window) against our board with our reaction policy; a failing report runs the defence-purchase
        search with the armed reactions. Logs every fork in :attr:`vuln_trace`.

        With a rush ``event`` (the re-check against the wave on the field): the first plan is the field itself (no
        further send: the seen waves are in the belief state), then the opponent's lattice on their lowered cash
        bound; no baseline fork (it would count the rush as natural leaks: the last periodic baseline's allowance is
        kept); defence candidates the cash we hold now pays (pulled-forward plan steps, upgrades, a new tower; eco
        sells come in through the catalogue's ``buy`` and ``sell_buy`` reactions); the result applies after
        ``rush_latency_ticks``.

        ``survive`` (a pending counter-rush, with ``event``): the same re-check with the tolerance at our lives minus
        ``counter_rush_min_lives`` and no natural-leak allowance, so "held" means we survive every judged plan
        with that margin (a death or an unresolved fork still fails); no fix search, and the result neither arms
        nor buys anything: it only clears the counter-rush.

        Stages (decision/thinks.py): :meth:`_prep_threat`, ``thinks.run_threat``, :meth:`_finish_threat`.

        Returns False (nothing prepped, granted or launched) when the belief is refused natively
        (:meth:`_native_refusal`: the think's outcome is ``unsupported``, the previous verdict stands), else True."""
        belief = self._belief()
        why = self._native_refusal(belief)
        if why is not None:
            self._think_unsupported(obs, "survive" if survive else "event" if event is not None else "threat", why)
            return False
        self._checked_belief = belief  # taken by _prep_threat (one belief build / base hash per think)
        tk, inp = self._prep_threat(obs, event, survive)
        self._launch(obs, tk, inp, run_threat, self._finish_threat)
        return True

    def _prep_threat(self, obs: "Observation", event: Any = None, survive: bool = False) -> tuple[Any, ThinkInput]:
        """The threat think's prep: the belief (the one :meth:`_vuln_think` just checked natively, else built), the
        opponent cash projection and lattice, the defence candidates, the tolerance, the grants, the trigger, a think
        copy of the policy, the early-rule and race inputs."""
        from bloonsim.decision.queries import Budget

        cfg = self.scfg
        me = obs.player
        t0 = time.perf_counter()
        belief, self._checked_belief = self._checked_belief, None
        if belief is None:
            belief = self._belief()
        self._audit()
        from bloonsim.decision.bounds import boost_mode

        # [train-optype-hooks] the type posterior's one update of this think (before the cash projection reads it)
        typed = self._optype_update(obs)
        # the opponent's cash the plans are built for (SearchConfig.cash_bound, decision/bounds.py) and its regime
        # (reports only: eco / banking:<payouts>, measured: prefix), one CASH_PROJECTION query
        cp = self._query("CASH_PROJECTION", belief, dict(model=self.model, cfg=cfg), tick=obs.tick).answer
        opp_cash, regime = cp.cash, cp.regime
        plans = self._query("LATTICE", belief, dict(
            opponent=True, me=me, cash=opp_cash, income=cp.income_hi, belief=self.model,
            spacing_options=cfg.vuln_spacings, max_plans=cfg.vuln_plans, max_variants=cfg.vuln_variants,
            max_pairs=cfg.vuln_pairs, horizon_s=cfg.threat_horizon_s, boost=boost_mode(cfg),
            minimal=True, cheap=int(self.behaviour.get("lattice_policy.cheap_kills", 4)), **typed,
            **self._boost_variants_kw()),
            tick=obs.tick).answer.plans  # the single MOAB / BFB / ZOMG plans always (DIAG_BR fix 8)
        cands = self._defence_candidates(obs, belief)
        lscan = getattr(self, "_scan", None)
        if lscan is not None and bool(getattr(lscan, "dead", False)) and event is None:
            # [E10 match 10b r21-23] the latest field forecast DIES: the cap is the cash + the window's income (the
            # payouts until the death) and the table reaches tier-4 chains
            try:
                from bloonsim.decision.vulnfinder import path_chains, scan_budget

                dt = lscan.death_tick if lscan.death_tick is not None else obs.tick
                lcap = scan_budget(float(obs.me.cash or 0.0), float(obs.me.income or 0.0),
                                   self._payouts_until(int(obs.tick), int(dt)))
                seen = {tuple(repr(a) for a in c.actions) for c in cands}
                for c in path_chains(belief, me, self._gd_(), cap=lcap, exclude=self.cfg.defence.economy_towers,
                                     max_steps=4):
                    if tuple(repr(a) for a in c.actions) not in seen:
                        cands.append(c)
            except Exception as e:  # noqa: BLE001 - the table as before
                self._note(f"tick {obs.tick}: lethal cap: {type(e).__name__}: {e}")
        tol = self._tolerance(obs)  # the leak table (bounds.json unless SearchConfig.leak_tolerance_lives is set)
        if survive:
            tol = max(0, int(obs.me.lives or 0) - int(cfg.counter_rush_min_lives))
        period = max(1, int(self._dec_period))
        latency = cfg.rush_latency_ticks if event is not None else cfg.latency_ticks
        sim_s = cfg.threat_sim_s
        if event is not None:
            field, sim_s = self._field_plan(belief, me, event)
            plans = [field, *plans]
            cash_now = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)
            cands = [c for c in cands if c.cost <= cash_now]
        if self.behaviour.get("counter.seed_fixes", False):
            # [train-counter] counter.seed_fixes: the table's fix of every plan family of the prepared plans ahead of
            # the defence candidates (affordable under the fix_cash_payouts cap; on an event, under the cash now)
            from bloonsim.decision.counters import board_family, seed_fixes, towers_of_obs

            cap = float(obs.me.cash or 0.0) + cfg.fix_cash_payouts * float(obs.me.income or 0.0)
            if event is not None:
                cap = min(cap, cash_now)
            gd = self._gd_()
            cands = seed_fixes(self._counter_table(), board_family(towers_of_obs(obs) or (), gd), int(obs.round),
                               plans, belief, me, gd, cap=cap, base=cands, max_n=int(cfg.fix_candidates))
        common = dict(opp_cash=opp_cash, sim_s=sim_s, armed_from=obs.tick + latency,
                      next_decision=obs.tick + period, period=period, stamp_delay=cfg.react_stamp_ticks,
                      strip_attacker=cfg.strip_other)
        mult = self._offset_budget()
        forks, ticks = self._cycle.grant(max(1, int(round(cfg.vuln_forks * mult))),
                                         int(round(cfg.vuln_ticks * mult)) if cfg.vuln_ticks > 0 else None)
        default =tuple(k.strip() for k in cfg.react_default.split(",") if k.strip())
        leaks = None
        if event is not None and not survive and self._last_baseline is not None:
            # M1: the last periodic baseline's natural leaks from now on, relative to this think (each plan is
            # allowed those before its horizon ends; the flat allowance stays the fallback)
            # (b0, not t0: t0 is the think's wall-clock start; reusing it made the event thinks' wall_s a tick count)
            b0, lk = self._last_baseline
            before = max((n for t, n in lk if b0 + t < obs.tick), default=0)
            leaks = tuple((b0 + t - obs.tick, n - before) for t, n in lk if b0 + t >= obs.tick)
        # the think: THREAT (periodic, with its baseline fork), THREAT_EVENT (the re-check against the wave on the
        # field: its own forker, no baseline, the last periodic baseline's allowance) or SURVIVE (the counter-rush
        # survive re-check: the live policy as armed, allowance 0)
        kind = "SURVIVE" if survive else "THREAT_EVENT" if event is not None else "THREAT"
        policy = self._think_policy()  # a think copy: the run never reads the live policy (decision/thinks.py)
        params = dict(
            me=me, plans=plans, policy=policy, tolerance=tol, candidates=cands, default_armed=default,
            gate_frac=cfg.react_gate_frac, escalate=cfg.fork_escalate, live_armed=survive, baseline_leaks=leaks,
            start_offsets=cfg.threat_start_offsets, max_pairs=cfg.vuln_reaction_pairs, baseline=event is None,
            allowance=0 if survive else self._last_baseline_lost,
            **self._trigger_args(obs, event, plans), **common, **self._shadow_arg())
        role = "survive" if survive else "event" if event is not None else "threat"
        tk = ticket(role, int(obs.tick), int(obs.tick) + int(latency))
        cycle = self._cycle
        fix_forks = None
        if self._deferred:  # the grants at prep (the FIX grant too), reserved on the cycle
            self._reserve("threat", forks, ticks)
            if not survive:
                fix_forks, _ = cycle.grant(cfg.vuln_fix_forks, None)
                self._reserve("fix", fix_forks, 0)
        c = self._counter
        race_ok = bool(survive and cfg.counter_rush_race and self.reactions is not None and c is not None
                       and event is not None and c["event"].tick == event.tick and not c.get("race_done"))
        extra = dict(survive=survive, event=event is not None, allowance=self._last_baseline_lost,
                     early=self._early_inputs(obs, opp_cash) if not survive else {}, cands=cands, fix_forks=fix_forks,
                     cycle=None if self._deferred else (cycle.max_forks, cycle.max_ticks, cycle.forks, cycle.ticks),
                     vuln_fix_forks=int(cfg.vuln_fix_forks), me=me, policy=policy, fix_threats=int(cfg.fix_threats),
                     plan_discount=cfg.fix_plan_discount, common=common, race_ok=race_ok,
                     race=self._race_inputs(obs, belief, me, sim_s=sim_s, opp_cash=opp_cash, period=period,
                                            policy=policy) if race_ok else {})
        if not survive and bool(self.behaviour.get("threat.classes", False)):
            extra["classes"] = self._threat_class_inputs(obs, opp_cash)  # [dec-threat-classes] decision/threats.py
        # [dec-fork-horizon] the fix grid's forks run past the break (vulnfinder.fix_with_reactions), frozen at prep
        extra["past_break_ticks"] = max(0, int(self.behaviour.get("threat.fork_past_break_ticks", 0) or 0))
        # [E10 match 9b fix 8] a lethal "no fix" buys the fewest-lives candidate (thinks.lethal_fewest)
        extra["lethal_fewest"] = bool(self.behaviour.get("threat.lethal_fewest", False))
        if not survive and event is None and bool(self.behaviour.get("threat.reserve", False)):
            # [T6] the profile's p50 plan of the next round (share >= threat.profile_pct): its own FIX search
            from bloonsim.decision.threats import reserve_plan

            rp = reserve_plan(int(obs.round) + 1, float(self.behaviour.get("threat.profile_pct", 10.0)),
                              int(self.behaviour.get("threat.profile_min_rushes", 20)))
            if rp is not None:
                rforks = None
                if self._deferred:
                    rforks, _ = cycle.grant(cfg.vuln_fix_forks, None)
                    self._reserve("fix", rforks, 0)
                extra["reserve"] = {"plan": rp, "forks": rforks}
        rec = self._event_rec if self._event_rec is not None and self._event_rec.get("tick") == obs.tick else None
        if rec is None and event is not None and c is not None and c.get("rec") is not None:
            rec = c["rec"]  # a counter-rush re-check: the event's record
        fin = dict(t0=t0, event=event, survive=survive, tol=tol, latency=int(latency), opp_cash=opp_cash,
                   regime=regime, lives=int(obs.me.lives or 0), rec=rec, counter=c, base=self._base_hash(),
                   empty_board=None if survive else self._empty_board_inputs(obs, cands))
        return tk, ThinkInput(kind=role, tick=int(obs.tick), round=int(obs.round), state=belief, qkind=kind,
                              params=params, budget=Budget(forks, ticks), applies_at=int(obs.tick) + int(latency),
                              extra=extra, fin=fin)

    def _finish_threat(self, obs: "Observation", inp: ThinkInput, out: Any, tm: Any) -> None:
        """The threat think's finish: every side effect of :meth:`_vuln_think` in its order (baseline, cycle spends,
        verdict seeds, early-rule log, plan-step preference, race, trace rows, ``_threat_safe``, ``ThinkRecord``,
        the event record, the ``_Due``)."""
        cfg = self.scfg
        f, ex = inp.fin, out.extra
        tick, rnd = inp.tick, inp.round
        tv = _TickView(tick, rnd)
        event, survive, tol, latency = f["event"], f["survive"], f["tol"], f["latency"]
        opp_cash, regime = f["opp_cash"], f["regime"]
        base = ... if not self._deferred else f["base"]
        rep = out.answer
        self._add_notes(out.notes)
        if self.spec is not None and self._deferred and not survive:  # [speculate] threat / eco items' plans
            self._spec_threat = (inp.state, rep, list(inp.extra.get("cands") or ()), int(rnd))
        if event is None:
            self._last_baseline_lost = rep.baseline_lost
            self._last_baseline = (tick, tuple(rep.baseline_leaks))
        if not self._deferred:
            for s in out.spends:
                self._cycle.spend(*s)
        if self.verdicts is not None and not survive:  # the think's forked verdicts seed the cache
            self._seed_threat(obs, rep, tick + latency, periodic=event is None, tick=tick)
        early, fix, fix_rep, race = ex["early"], ex["fix"], ex["fix_rep"], ex["race"]
        if early is not None:
            self._log_early(tv, early)
        if ex["switched"]:
            self.spend_stats["early_plan_step"] += 1
            self.orders.append(f"t{tick} r{rnd} early-defence prefer {fix.choice.label} "
                               f"${fix.choice.cost:.0f} (a held base-plan step over a catalogue purchase)")
        if ex.get("lethal_fewest") is not None:  # [E10 match 10b] the knob's one orders line when it acts
            lab, cost, lost = ex["lethal_fewest"]
            self.spend_stats["lethal_fewest"] = self.spend_stats.get("lethal_fewest", 0) + 1
            self.orders.append(f"t{tick} r{rnd} lethal_fewest: {lab} ${cost:,.0f} loses {lost} of "
                               f"{f['lives']} (no candidate held; base dead)")
        early_accept = early is not None and early["rep"] is None  # every failing plan skipped: no fix, no pause
        classes = ex.get("classes")  # [dec-threat-classes] behaviour key threat.classes (decision/threats.py)
        if classes is not None and ex.get("class_accept"):
            early_accept = True  # nothing to act on now: no fix, no danger pause (watch / react / later only)
        # [dec-empty-board] no fix found but no tower of ours pops the incoming bloons: buy one now (empty_board_fix)
        empty = None if survive else empty_board_fix(self._gd_(), f.get("empty_board"), rep, fix_rep, fix, event)
        if empty is not None:
            from bloonsim.decision.search import FixReport

            cand, empty_why = empty
            fix = FixReport(choice=cand, held_all=False, lives_lost=fix.lives_lost if fix is not None else 0,
                            baseline_lost=fix.baseline_lost if fix is not None else 0,
                            table=list(fix.table) if fix is not None else [])
            early_accept = False
            self.spend_stats["empty_board_buys"] = self.spend_stats.get("empty_board_buys", 0) + 1
            self.orders.append(f"t{tick} r{rnd} empty-board buy {cand.label} ${cand.cost:.0f}: {empty_why} (no fix "
                               f"candidate forked better than none)")
        if race is not None:
            for r, plan in ex["race_trace"]:
                self._trace_append("vuln", r, plan, base=base)
            f["counter"]["race_done"] = race["resolved"]  # a resolved race is run once per counter-rush
            self.spend_stats["race_checks"] += 1
            self.spend_stats["race_forks"] += race["forks"]
        head = {"tick": tick, "round": rnd, "opp_cash": round(opp_cash, 2), "armed": rep.armed_key,
                "safe": rep.safe, "baseline_lost": rep.baseline_lost, "tolerance": tol, "cash_regime": regime,
                "mode": "survive" if survive else "hold" if event is not None else "periodic"}
        if event is not None:
            head["rush_event"] = event.tick
        plan_of = {v.plan.key: v.plan for v in rep.vulns}
        for rec in rep.trace:
            self._trace_append("vuln", {**head, **rec}, plan_of.get(rec.get("plan")), base=base)
        if classes is not None:  # one row per failing plan: its class, action and react window (decision log)
            for row in classes.rows:
                self._trace_append("vuln", {**head, "mode": "class", **row.as_dict()}, plan_of.get(row.plan),
                                   base=base)
        if not survive:
            self._threat_safe = rep.safe
        if ex.get("reserve") is not None and inp.extra.get("reserve") is not None:
            self._set_threat_reserve(tick, rnd, inp.extra["reserve"]["plan"], ex["reserve"])
        worst = rep.failing[0] if rep.failing else None
        lives_left = min(((v.outcome or v.base).lives_before - (v.outcome or v.base).lives_lost
                          for v in rep.vulns if (v.outcome or v.base) is not None), default=f["lives"])
        outcome = (f"armed {rep.armed_key}; " + ("safe" if rep.safe else
                   f"unresolved ({len(rep.unjudged)} of {rep.plans_total} plans unjudged: budget)"
                   if worst is None else
                   f"break:{worst.plan.key}:{worst.verdict} ({len(rep.failing)} failing) -> "
                   + (f"fix {fix.choice.label} ${fix.choice.cost:.0f} held={fix.held_all}"
                      if fix is not None and fix.choice is not None else
                      "early-defence accept: no plan beyond tolerance and affordable" if early_accept else "no fix"))
                   + (f" [empty-board: {empty[1]}]" if empty is not None else "")
                   + (f" [early-defence: {len(early['skipped'])} of {len(rep.failing)} failing skipped]"
                      if early is not None and early["skipped"] and not early_accept else "")
                   + (f" [rush event t{event.tick}]" if event is not None else "")
                   + (" [classes " + " ".join(f"{k}:{n}" for k, n in sorted(classes.counts().items())) + "]"
                      if classes is not None else "")
                   + (f" [survive check: >= {lives_left} lives left]" if survive else "")
                   + ((f" [race: K {race['K']} D {race['D']}{'' if race['exact'] else '+'}]" if race["resolved"]
                       else f" [race unresolved: {race['why']}]") if race is not None else ""))
        wall = (tm.run_ms / 1000.0) if tm is not None and tm.run_ms is not None else time.perf_counter() - f["t0"]
        self.thinks.append(ThinkRecord(kind="threat", tick=tick, round=rnd, forks=rep.forks, ticks=rep.ticks,
                                       max_fork_ticks=max((t.get("ticks", 0) for t in rep.trace), default=0),
                                       wall_s=wall, outcome=outcome, cash_regime=regime))
        if event is not None:
            fv = next((v for v in rep.vulns if v.plan.spacing == "seen"), None)
            rec = f["rec"]
            if rec is not None:
                rec.setdefault("vuln", []).append({
                    "tick": tick, "wall_ms": round(wall * 1000.0, 2), "forks": rep.forks,
                    "field": fv.verdict if fv is not None else None,
                    "field_lost": (fv.outcome or fv.base).lives_lost if fv is not None and (fv.outcome or fv.base)
                    else None, "safe": rep.safe, "armed": rep.armed_key, "tolerance": tol,
                    "fix": fix.choice.label if fix is not None and fix.choice is not None else None,
                    "ready": tick + latency, "mode": "survive" if survive else "hold",
                    "lives_left": lives_left})
        if survive:
            self._due.append(_Due(tick + latency, "survive", (rep, event, lives_left, race)))
            return
        needed_by = None
        react = False
        if empty is not None:
            needed_by = tick  # the empty-board buy: now (the round's own bloons leak too), never a react wait
        elif fix is not None and fix.choice is not None and fix_rep is not None:  # the latest safe moment to buy it
            worst_fix = [v for v in fix_rep.failing if v.verdict != "error"][: max(1, cfg.fix_threats)]
            if classes is not None:  # a hold_by plan's moved deadline; a react-only fix waits for the send
                from bloonsim.decision.threats import needed_by as class_needed_by

                needed_by = class_needed_by(classes.rows, worst_fix, lambda v: self._needed_by(tv, [v]), tick)
                react = bool(classes.react)
            else:
                needed_by = self._needed_by(tv, worst_fix)
        payload = (rep, fix, event, tol, early_accept, needed_by) + ((True,) if react else ())
        self._due.append(_Due(tick + latency, "vuln", payload))

    def _merge_react_reserve(self, tr: Any, rnd: int) -> Any:
        """[eco-first] One reserve: the max of the T6 profile reserve ``tr`` and the react reserve
        (:meth:`_react_reserve`) while that still applies (its round not passed, its need still waiting in the
        ``react`` state: bought or replaced -> cleared)."""
        rr = getattr(self, "_react_tr", None)
        if rr is None:
            return tr
        need = getattr(self, "_need", None)
        if int(rnd) > int(rr.round_) or need is None or need.state != "react" or need.cand.label != rr.defence:
            self._react_tr = None
            return tr
        return rr if tr is None or float(rr.amount) > float(tr.amount) else tr

    def _set_threat_reserve(self, tick: int, rnd: int, rp: Any, res: dict[str, Any]) -> None:
        """[T6] The threat reserve from a threat think (behaviour key ``threat.reserve``): the next round's profile
        plan in the lattice and failing -> ``threats.reserve_from_fix`` over its own FIX table (the cheapest holding
        defence, else the fewest lives lost); the plan held (its defence bought) or absent (his cash does not pay
        it) -> cleared. Held until the reserve's round has passed (``actions.threat_reserve_held`` reads the
        round; ``until`` None: the next round's end tick is not known in advance)."""
        from bloonsim.decision.threats import reserve_from_fix

        old = self.threat_reserve
        tr = None
        if res.get("plan") is not None and res.get("failing") and res.get("table"):
            tr = reserve_from_fix(res["table"], str(res["plan"]), rp)
        tr = SearchPlayer._merge_react_reserve(self, tr, rnd)  # unbound: a stub player keeps working
        self.threat_reserve = tr
        if tr is not None and (old is None or old.amount != tr.amount or old.plan != tr.plan):
            self.spend_stats["threat_reserve_set"] = self.spend_stats.get("threat_reserve_set", 0) + 1
            self.orders.append(f"t{tick} r{rnd} threat reserve ${tr.amount:.0f} for {tr.plan} ({tr.family} "
                               f"{rp.share:.1f} % of round {tr.round_}): {tr.defence}")
        elif tr is None and old is not None:
            self.orders.append(f"t{tick} r{rnd} threat reserve cleared ({'held' if res.get('plan') else 'no plan'})")

    def _trigger_args(self, obs: "Observation", event: Any, plans: Sequence[Any]) -> dict[str, Any]:
        """The arming trigger of this think (``react_trigger``; DESIGN.md "Reaction triggers"): "class" = the bloon
        types of the plans the finder judges with a reaction set (and of the field waves of a rush event) minus the
        types the opponent sent within ``react_eco_lookback_s`` before (their eco stream; before the event's first
        wave for an event think); "price" = the rush detector's threshold and price table now. The finder fixes the
        trigger of each fork and of the live arming."""
        cfg = self.scfg
        kind = cfg.react_trigger
        out: dict[str, Any] = {"trigger": kind}
        if kind == "class" and self.reactions is not None:
            cls: set[str] = set()
            if event is not None:
                cls |= {self.reactions.bloon_of(w) for w in event.waves if w}
            look = int(round(cfg.react_eco_lookback_s / self._dt()))
            until = int(event.first_tick) if event is not None else None
            out["trigger_classes"] = frozenset(c for c in cls if c)
            out["trigger_exclude"] = self.reactions.recent_classes(obs.tick, look, until)
        elif kind == "price" and self.rush is not None:
            out["trigger_price"] = (self.rush.threshold_now(self._opp_income()), self.rush.price_table(obs))
        return out

    def _skip_threat(self, obs: "Observation") -> bool:
        """A check that came back safe is not repeated while its inputs are unchanged (round, our board, our
        lives and Tower Boost, the opponent's cash bound in 10% steps, the cash model's regime), at most
        ``threat_skip_max`` times."""
        cfg = self.scfg
        k = self._obs_keys(obs)
        sig = (obs.round, k["my_towers"], int(obs.me.lives or 0) // 10, k["tb_ready"], k["ocash_b110"], k["regime"])
        if sig == self._threat_sig and self._threat_safe and self._threat_skips < cfg.threat_skip_max:
            self._threat_skips += 1
            self._next_threat = obs.tick + int(round(cfg.threat_period_s / self._dt()))
            return True
        self._threat_sig = sig
        self._threat_skips = 0
        return False

    def _kill_signature(self, obs: "Observation", cash: float) -> tuple:
        """Skip a kill check when nothing relevant changed since the last failed one: our cash (in 15% steps), the
        opponent's board and lives, our Bloon Boost readiness, the round."""
        k = self._obs_keys(obs)
        # the opponent's lives: the HUD value (VisibilityConfig.opponent_lives, EXACT by default); hidden: the last
        # value seen
        sig = (obs.round, int(math.log(max(cash, 1.0)) / math.log(1.15)), k["opp_towers"], k["opp_lives"],
               k["bb_ready"])
        if self.scfg.kill_finder and self.model is not None:
            # the finder also models the opponent's reactions: a power they used (visible banner) or their cash
            # bound (what a sell-and-upgrade reaction can buy, 25% steps) changes the answer
            sig += (k["n_acts"], k["ocash_b125"])
        return sig

    def _apply_due(self, obs: "Observation", *, skip: str | None = None, only: str | None = None) -> None:
        """Apply the think results due by now (``skip`` / ``only``: leave out / take only one kind: the kill dues
        apply after the rush-event detection, M3)."""

        def take(d: _Due) -> bool:
            return d.ready <= obs.tick and (skip is None or d.kind != skip) and (only is None or d.kind == only)

        due = [d for d in self._due if take(d)]
        if not due:
            return
        self._due = [d for d in self._due if not take(d)]
        dt = self._dt()
        for d in due:
            if d.kind == "survive":
                rep, event, lives_left, race = (*d.payload, None)[:4]
                c = self._counter
                rec = self._record_of(event)
                if rec is not None and rec.get("vuln"):
                    for v in rec["vuln"]:
                        if v.get("mode") == "survive" and "applied" not in v:
                            v["applied"] = obs.tick
                if c is not None and c["event"].tick == event.tick:
                    c["checking"] = False
                    if rep.safe and not c["verified"]:
                        c.update(verified=True, verified_at=obs.tick, mode="survives", lives_left=lives_left)
                    elif not rep.safe and not c["verified"] and race is not None:
                        self._race_verdict(obs, c, race, lives_left)  # we die: does the kill land first?
                continue
            if d.kind == "counter":
                self._kill_busy = False
                res, event = d.payload
                if self._plan_v2:  # [overhaul v2] the event's kill verdict is the kill scan's: the planner prices it
                    self._kill_last = res
                    continue
                if res.kill and res.best is not None and self._kill is None:
                    self._hold_kill(obs, res, event)
                continue
            if d.kind == "vuln":
                rep, fix, event, tol, early_accept, needed_by = (*d.payload, False, None)[:6]
                react = bool(d.payload[6]) if len(d.payload) > 6 else False  # [dec-threat-classes] a react fix
                if self.reactions is not None:
                    loss, lethal = self._forecast(rep)
                    self.reactions.arm(rep.armed, obs.tick, rep.trigger if rep.trigger is not None else rep.gate_rbe,
                                       loss=loss, lethal=lethal)
                self._accept_leaks(obs, rep, fix, tol)
                if event is not None:
                    left = min(((v.outcome or v.base).lives_before - (v.outcome or v.base).lives_lost
                                for v in rep.vulns if (v.outcome or v.base) is not None),
                               default=int(obs.me.lives or 0))
                    self._field_verdict = (event.tick, rep.safe, obs.tick, left)
                    c = self._counter
                    if c is not None and c["event"].tick == event.tick and rep.safe and not c["verified"]:
                        c.update(verified=True, verified_at=obs.tick, mode="held", lives_left=left)
                    rec = self._record_of(event)
                    if rec is not None and rec.get("vuln") and "applied" not in rec["vuln"][-1]:
                        rec["vuln"][-1]["applied"] = obs.tick
                d = _Due(d.ready, "threat", (rep, fix, early_accept, needed_by, event) + ((True,) if react else ()))
            if d.kind == "threat":
                self._threat_busy = False
                rep, fix, early_accept, needed_by, event = (*d.payload, False, None, None)[:5]
                react = bool(d.payload[5]) if len(d.payload) > 5 else False
                self._last_vuln_report = rep  # [train-macro] the GATE query's report (read only by the gate)
                self._gate_cache = {}
                if rep.safe or early_accept:
                    # early_accept: before early_defence_round every failing plan is unaffordable to the opponent's
                    # estimate within a payout or not shown beyond the leak tolerance: no fix, no eco pause. A fix
                    # need not bought yet is no longer needed (the latest safe moment: it was held, not spent)
                    self._threat_status = "safe" if rep.safe else "accept"
                    self._danger_until = -1
                    self._danger_field_until = -1
                    if self._need is not None and self._need.source not in ("checkpoint", "scan"):
                        self._drop_need(obs, f"the report at t{rep.tick} holds without it")
                    continue
                if getattr(rep, "status", None) == "unresolved":
                    # no plan failed but the budget left some unjudged (B1): neither a hold (the danger pause is
                    # not cleared, a need is kept) nor a break (no fix); _threat_safe is off: the next periodic think
                    # is not skipped (_skip_threat) and the cycle counts as at risk
                    self._threat_status = "unresolved"
                    continue
                self._threat_status = "unsafe"
                if self._plan_v2:  # [overhaul v2] the report feeds the opponent branches: no need, no reserve
                    continue
                if fix is not None and fix.choice is not None:
                    plans = tuple(v.plan.key for v in rep.failing[: max(1, self.scfg.fix_threats)])
                    if event is None and not react and self._no_preempt(obs, rep, fix.choice):
                        react = True  # [no pre-emptive buy] a reserve, bought when his send is seen
                    # [E10 match 16] a trusted lethal forecast is bought even while farm #1 is wanted: the
                    # pre-empt exception (lethal, affordable now, the reactive buy too late) or an event re-check
                    # (his rush on our field) that the sim says kills us
                    lab = str(fix.choice.label)
                    if event is None:
                        lethal = getattr(self, "_preempt_lethal", None) == (int(obs.tick), lab)
                    else:
                        lethal = any(getattr(v, "verdict", "") == "dead"
                                     for v in rep.failing[: max(1, self.scfg.fix_threats)])
                    fl = getattr(self, "_fix_lethal", None)
                    if not isinstance(fl, dict):
                        fl = self._fix_lethal = {}
                    fl[lab] = bool(lethal)
                    self._set_need(obs, fix.choice, int(needed_by if needed_by is not None else obs.tick),
                                   "event" if event is not None else "threat", plans, react=react)
                else:
                    self._danger_until = obs.tick + int(round(self.scfg.threat_period_s / dt))
                    if event is not None:  # the event re-check's verdict: the rush is on our field
                        self._danger_field_until = self._danger_until
            elif d.kind == "kill":
                self._kill_busy = False
                res = d.payload
                self._kill_last = res  # [dec-rush] the kill scan's latest verdict
                try:  # [kill.resend] the position the verdict stands for (his board and lives at its apply)
                    self._kill_last_pos = self._kill_pos(obs)
                except Exception:  # noqa: BLE001 - a partial Observation: no resend from this verdict
                    self._kill_last_pos = None
                if self._plan_v2:  # [overhaul v2] the planner sends (PlanContext.kill_plans): no order from here
                    continue
                h = self._kill_hold
                if h is not None and h.get("released"):  # the released save-for-kill hold ends with this think
                    self._kill_hold = None
                    if not (res.kill and res.best is not None):
                        self.spend_stats["kill_hold_dropped"] += 1
                        self.orders.append(f"t{obs.tick} r{obs.round} save-for-kill dropped {h['key']}: the kill "
                                           f"think at t{res.tick} found no robust kill")
                    if h.get("opt"):  # the option's end row (act-actions)
                        self._option_row(obs, "end", "hold", f"hold:kill:{h['key']}", h.get("gate"),
                                         "released: " + ("robust kill" if res.kill and res.best is not None
                                                         else f"no robust kill at t{res.tick}"), h["cost"])
                unheld = self._unheld_event(obs)
                if res.kill and res.best is not None and self._kill is None and unheld is not None:
                    self._hold_kill(obs, res, unheld)  # a rush on our field not verified held: wait (counter)
                elif res.kill and res.best is not None and self._kill is None:
                    self._start_kill(obs, res)
                elif res.verdict == "fragile" and res.fragile is not None and self._kill is None and unheld is None:
                    from bloonsim.decision.power_bait import consider  # [kill.power_bait] fragile only to his powers

                    consider(self, obs, res)

    # ------------------------------------------------------------------ verdict cache and the anytime loop
    def _own_cash(self, obs: "Observation") -> float:
        return float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)

    def _verdict_sigs(self, obs: "Observation") -> dict[str, Any]:
        """The kill and threat dependency signatures of this decision (decision/verdicts.py): Observation and belief
        only (B4a)."""
        from bloonsim.decision.verdicts import KILL, THREAT, cash_need, kill_signature, policy_key, threat_signature

        cfg = self.scfg
        m = self.model
        k = self._obs_keys(obs)  # the Observation / belief parts, once per decision (act-fast)
        ocash = k["live_cash"] if m is not None else 0.0
        oinc = k["oinc"] if m is not None else 0.0
        acts = k["acts"] if m is not None else ()
        cash = self._own_cash(obs)
        b = self.verdicts.buckets
        # the opponent cash model's regime without its payout count (eco / banking): a switch drops both kinds, as it
        # drops the kill gate's known failures and the threat skip
        regime = k["regime"] if m is not None else ""
        # the policy state, the armed set's cash need, our cash and the last baseline's allowance move within a
        # decision (a think applies, the policy fires): read per call, as before
        return {KILL: kill_signature(obs, opp_lives=k["opp_lives"], opp_activations=acts, opp_cash=ocash,
                                     own_cash=cash, bloon_boost=self._boost_name(obs), buckets=b,
                                     opp_ready=k["opp_ready"], regime=regime, keys=k["obs_keys"]),
                THREAT: threat_signature(obs, opp_activations=acts, opp_cash=ocash, opp_income=oinc, own_cash=cash,
                                         waves_seen=self.verdicts.waves_seen,
                                         policy_state=policy_key(self.reactions, obs.tick),
                                         tolerance=k["tolerance"], allowance=self._last_baseline_lost,
                                         buckets=b, need=cash_need(self.reactions, obs),
                                         opp_boost=k["opp_boost"], regime=regime,
                                         offsets=cfg.threat_start_offsets, keys=k["obs_keys"])}

    def _fork_params(self, obs: "Observation") -> Any:
        """The forks of this decision, built exactly as the thinks build theirs (``_kill_finder_think``,
        ``_vuln_think``): the kill finder's arguments, the vulnerability forker's, a fork copy of the live policy."""
        from bloonsim.decision.bounds import live_cash
        from bloonsim.decision.reactions import reaction_set_key
        from bloonsim.decision.verdicts import CASH_REACTIONS, ForkParams
        from bloonsim.decision.vulnfinder import parse_offsets

        cfg = self.scfg
        period = max(1, int(self._dec_period))
        pol = self.reactions
        return ForkParams(
            me=int(obs.player),
            kill=dict(sim_s=cfg.kill_sim_s, lives_margin=cfg.kill_finder_margin,
                      reactions=self._kill_reactions(),
                      assume_ready=cfg.kill_finder_assume_ready, strip_attacker=cfg.strip_other,
                      escalate=cfg.fork_escalate, **self._defender_model(obs)),
            vuln=dict(sim_s=cfg.threat_sim_s, attacker_cash=live_cash(self.model, cfg) if self.model else None,
                      tolerance=self._tolerance(obs), next_decision=obs.tick + period, period=period,
                      stamp_delay=cfg.react_stamp_ticks, strip_attacker=cfg.strip_other, escalate=cfg.fork_escalate),
            allowance=int(self._last_baseline_lost), policy=pol.fork_copy() if pol is not None else None,
            set_key=reaction_set_key(pol.armed) if pol is not None else "none",
            gate=int(round(float(pol.gate_rbe))) if pol is not None else 0, robust=bool(cfg.kill_finder_robust),
            set_spends=pol is not None and any(r.kind in CASH_REACTIONS for r in pol.armed),
            offsets=parse_offsets(cfg.threat_start_offsets))

    def _vc_kill_lattice(self, obs: "Observation", belief: Any, cash: float) -> tuple[Any, list[Any]]:
        """Our kill lattice now (``_kill_finder_think``'s) and its plans in prior order (re-enumerated only when the
        round, our cash in 5 % steps, our income or our Bloon Boost readiness changed: the loop rebuilds each plan it
        forks from the current lattice)."""
        from bloonsim.decision.rushes import lattice_for_state
        from bloonsim.decision.verdicts import log_bucket, powers_key

        cfg = self.scfg
        lat = lattice_for_state(belief, obs.player, self._gd_(), **self._own_lattice_kw(dict(
            cash=cash, income=float(obs.me.income or 0.0), spacing_options=cfg.kill_finder_spacings,
            horizon_s=cfg.kill_horizon_s, max_pairs=cfg.kill_finder_pairs, prior=self.behaviour.plan_prior)))
        bb = self._boost_name(obs)
        key = (int(obs.round), log_bucket(cash, 1.05), log_bucket(float(obs.me.income or 0.0), 1.05),
               powers_key(obs.me.powers, self.scfg.verdict_ready_slack_s, only_ready=(bb,)))
        cur = self._vc_lists.get("kill")
        if cur is None or cur[0] != key:
            cur = (key, lat.plans(cfg.kill_finder_plans))
            self._vc_lists["kill"] = cur
        return lat, cur[1]

    def _vc_threat_lattice(self, obs: "Observation", belief: Any) -> tuple[Any, list[Any]]:
        """The opponent's lattice now (``_vuln_think``'s ``opponent_plans``) and its plans most likely first
        (``verdicts.order_threats``: the dataset's ``p_rush`` when ``self.priors`` is set, else cost)."""
        from bloonsim.decision.bounds import boost_mode, live_cash
        from bloonsim.decision.rushes import lattice_for_state
        from bloonsim.decision.verdicts import log_bucket
        from bloonsim.decision.vulnfinder import power_avail_from_belief

        cfg = self.scfg
        gd = self._gd_()
        me = obs.player
        ocash = live_cash(self.model, cfg)
        oinc = self.model.income_hi(belief)
        bv = self._boost_variants_kw()
        pw = power_avail_from_belief(self.model, int(belief.tick), boost_mode(cfg), variants=bool(bv))
        lat = lattice_for_state(belief, 1 - me, gd, cash=ocash, income=oinc, powers=pw,
                                spacing_options=cfg.vuln_spacings, max_variants=cfg.vuln_variants,
                                max_pairs=cfg.vuln_pairs, horizon_s=cfg.threat_horizon_s,
                                prior=self.behaviour.plan_prior, **bv)
        ready = None if pw is None or pw.bloon_boost_ready_in is None else pw.bloon_boost_ready_in <= 0.0
        key = (int(obs.round), log_bucket(ocash, 1.05), log_bucket(oinc, 1.05), ready)
        cur = self._vc_lists.get("threat")
        if cur is None or cur[0] != key:
            p_rush = None
            if self.priors is not None:
                p_rush = self.priors.p_rush(int(obs.round), income=oinc, cash=ocash)
            plans = list(lat.plans(cfg.vuln_plans))
            # the cheap kills a lattice scaled to the cash drops, as opponent_plans(minimal=True) adds them
            # (DIAG_BR fixes 3 and 8; getattr: cheap_plans arrives with dec-bank)
            have = {p.key for p in plans}
            extra = list(lat.minimal_plans())
            if hasattr(lat, "cheap_plans"):
                extra += lat.cheap_plans(int(self.behaviour.get("lattice_policy.cheap_kills", 4)))
            for p in extra:
                if p.key not in have:
                    have.add(p.key)
                    plans.append(p)
            cur = (key, self.behaviour.hooks.threat_prior(plans, gd, p_rush))  # default: order_threats
            self._vc_lists["threat"] = cur
        return lat, cur[1]

    def _vc_gate(self, obs: "Observation") -> Any:
        """The kill gate (``killfinder.KillGate``), created as ``_kill_gate_check`` creates it, with this decision's
        opponent signature: its known-failure memory is shared by the kill thinks and the anytime loop."""
        from bloonsim.decision.killfinder import KillGate

        cfg = self.scfg
        if self._kill_gate is None:
            self._kill_gate = KillGate(cfg.kill_finder_prune if cfg.kill_finder_prune >= 0 else None)
        self._kill_gate.observe(self._kill_gate_sig(obs))
        return self._kill_gate

    def _verdict_step(self, obs: "Observation", event: Any = None) -> None:
        """One decision of the verdict cache (DESIGN.md "Verdict cache and the anytime loop"): (a) drop the verdicts
        whose hard signature changed; (b) on a rush event the event thinks own the cycle (no loop forks); (c) else the
        anytime loop spends ``tick_forks`` / ``tick_ticks`` on the tasks of ``VerdictCache.select_tasks``; (d) act on
        the cached verdicts (a robust kill, a hole under the armed set, a counter-rush whose kill is gone) and record
        the heads' ages. The loop's tick is a think (``loop``; decision/thinks.py): :meth:`_verdict_prep`,
        ``thinks.run_loop``, :meth:`_finish_loop`; deferred, its verdicts apply ``tick_latency_ticks`` later and the
        tick record counts the loop forks finished in this act."""
        from bloonsim.decision.verdicts import TickRecord

        vc = self.verdicts
        now = int(obs.tick)
        st, dropped, got = self._verdict_prep(obs, event)
        if got is not None:
            self._launch(obs, got[0], got[1], run_loop, self._finish_loop)
        forks, ticks = self._loop_ft
        self._loop_ft = (0, 0)
        self._verdict_act(obs, st)
        kh = vc.kill_head(now) if st.kill_ok else None
        th = vc.threat_head(st.set_key, st.gate, st.monotone, now) if st.threat_ok else None
        kc, tc = vc.coverage(st)
        vc.records.append(TickRecord(tick=now, round=int(obs.round),
                                     kill_age=(kh.age(now) if kh is not None else None) if st.kill_ok else -1,
                                     threat_age=(th.age(now) if th is not None else None) if st.threat_ok else -1,
                                     forks=forks, ticks=ticks, kill_cov=round(kc, 4), threat_cov=round(tc, 4),
                                     event=event is not None, drops=dropped))

    def _prep_loop(self, obs: "Observation", event: Any = None) -> tuple[Any, ThinkInput] | None:
        """The anytime loop's prep alone (tests): ``(ticket, input)`` or None (no task this tick)."""
        return self._verdict_prep(obs, event)[2]

    def _verdict_prep(self, obs: "Observation", event: Any = None) -> tuple[Any, int, Any]:
        """(LoopState, verdicts dropped, the loop think's ``(ticket, input)`` or None): the invalidation, the
        lattices, ``select_tasks``, the fork parameters, the grant; the deferred run's cache is a
        ``verdicts.StagingCache``."""
        from bloonsim.decision.reactions import reaction_set_key
        from bloonsim.decision.verdicts import LoopState, StagingCache
        from bloonsim.decision.vulnfinder import MONOTONE_KINDS

        vc = self.verdicts
        cfg = self.scfg
        now = int(obs.tick)
        sigs = self._verdict_sigs(obs)
        dropped = vc.invalidate(sigs) + vc.pending_drops
        vc.pending_drops = 0
        cash = self._own_cash(obs)
        pol = self.reactions
        st = LoopState(
            now=now,
            kill_ok=bool(cfg.attack and cfg.kill_finder and obs.round >= cfg.kill_from_round and self._kill is None
                         and cash >= cfg.kill_min_cash),
            threat_ok=bool(cfg.defence and cfg.vuln_finder and pol is not None and obs.round >= cfg.threat_from_round),
            set_key=reaction_set_key(pol.armed) if pol is not None else "none",
            gate=int(round(float(pol.gate_rbe))) if pol is not None else 0,
            monotone=pol is None or all(r.kind in MONOTONE_KINDS for r in pol.armed),
            opp_lives=int(dict(sigs["kill"].hard).get("opp_lives") or 0),
            known_fail=self._vc_gate(obs).known_fail,
            kill_top=max(1, cfg.kill_finder_forks))
        st.kill_ok = st.kill_ok and self._kill_pending is None
        st.kill_plans = self._vc_lists["kill"][1] if "kill" in self._vc_lists else []
        st.threat_plans = self._vc_lists["threat"][1] if "threat" in self._vc_lists else []
        got = None
        if event is None and (st.kill_ok or st.threat_ok) and not self._cycle.exhausted:
            # I4: the opponent (the kill forks' defender) on the cash upper bound; the threat forks and the threat
            # lattice set the opponent's (attacker's) cash explicitly to the estimate
            belief = self._belief("kill")
            why = self._native_refusal(belief)
            if why is not None:  # [dec-native-guard] no loop forks on a refused belief (as an exhausted cycle)
                self._think_unsupported(obs, "loop", why)
                return st, dropped, None
            if st.kill_ok:
                st.kill_lat, st.kill_plans = self._vc_kill_lattice(obs, belief, cash)
                st.kill_ok = bool(st.kill_plans)  # nothing affordable: no kill question
            if st.threat_ok:
                st.threat_lat, st.threat_plans = self._vc_threat_lattice(obs, belief)
            tasks = vc.select_tasks(st)
            if tasks:
                from bloonsim.decision.queries import Budget

                params = self._fork_params(obs)
                f, t = self._cycle.grant(max(1, cfg.tick_forks), cfg.tick_ticks if cfg.tick_ticks > 0 else None)
                self._reserve("verdicts", f, t)
                # one tick of the anytime loop: an ANYTIME query (its verdicts are stored by the cache itself inline;
                # deferred, by the staging cache, applied at finish)
                staging = StagingCache(vc) if self._deferred else None
                fin = dict(kill_lat=st.kill_lat, threat_lat=st.threat_lat, set_key=st.set_key, gate=st.gate,
                           monotone=st.monotone, opp_lives=st.opp_lives, params=params, staging=staging)
                tk = ticket("loop", now, now + int(vc.latency))
                got = (tk, ThinkInput(kind="loop", tick=now, round=int(obs.round), state=belief, qkind="ANYTIME",
                                      params=dict(cache=staging if staging is not None else vc, tasks=tasks,
                                                  fork_params=params, sigs=sigs),
                                      budget=Budget(f, t), applies_at=now + vc.latency, fin=fin))
        return st, dropped, got

    def _finish_loop(self, obs: "Observation", inp: ThinkInput, out: Any, tm: Any) -> None:
        """The anytime loop tick's finish: the staged verdicts (deferred), the cycle spend (inline), the loop's
        non-kills into the kill gate's known-failure memory, ``vc.last``, the tick's (forks, ticks)."""
        vc = self.verdicts
        f = inp.fin
        self._add_notes(out.notes)
        if f["staging"] is not None:
            vc.apply_staged(f["staging"])
        forks, ticks = out.answer
        if not self._deferred:
            for s in out.spends:
                self._cycle.spend(*s)
        if vc.last_kills:  # the loop's non-kills go to the kill gate's known-failure memory (one memory)
            from bloonsim.decision.killfinder import KillResult, PlanVerdict

            ev = [PlanVerdict(plan=p, verdict="kill" if c in ("robust", "fragile", "kill") else c,
                              lives_taken=lv, robust=None if c == "kill" else c == "robust")
                  for p, c, lv in vc.last_kills]
            self._vc_gate(obs).record(KillResult(verdict="none", best=None, evaluated=ev, tick=inp.tick,
                                                 side=1 - obs.player, lives=f["opp_lives"]))
        vc.last = {"tick": inp.tick, "state": inp.state, "params": f["params"], "kill_lat": f["kill_lat"],
                   "threat_lat": f["threat_lat"], "set_key": f["set_key"], "gate": f["gate"],
                   "monotone": f["monotone"]}
        self._loop_ft = (int(forks), int(ticks))

    def _verdict_act(self, obs: "Observation", st: Any) -> None:
        """Orders from the cached verdicts usable now, with the gating rules of the thinks' results: a robust kill
        the loop found goes out like a kill think's (held as a counter-rush while a rush on our field is not verified
        held); a pending counter-rush whose kill a later re-validation no longer finds robust is dropped; a hole
        under the armed set that the last threat report did not know pulls the threat think to the next decision."""
        from bloonsim.decision.killfinder import KillResult, PlanVerdict
        from bloonsim.decision.verdicts import KILL

        vc = self.verdicts
        now = int(obs.tick)
        me = obs.player
        if st.kill_ok and self._counter is None and self._kill is None and self._kill_pending is None:
            k = vc.robust_kill(now)
            if k is not None and not k.acted:
                vc.mark_acted(k)
                vc.stats["loop_kills"] += 1
                pv = PlanVerdict(plan=k.plan, verdict="kill", lives_taken=k.lives, leak_tick=k.leak_tick, robust=True,
                                 note=f"verdict cache ({k.source}, age {k.age(now)})")
                res = KillResult(verdict="kill", best=pv, evaluated=[pv], tick=k.tick, side=1 - me, lives=k.lives)
                unheld = self._unheld_event(obs)
                self.kill_gate_stats["found"] += 1
                self.orders.append(f"t{now} r{obs.round} verdict-kill {k.plan_key} ${k.plan.cost:.0f} ({k.source}, "
                                   f"age {k.age(now)})")
                if unheld is not None:
                    self._hold_kill(obs, res, unheld)
                else:
                    self._start_kill(obs, res)  # affordable now (the loop's lattice: cash within kill_horizon_s)
        c = self._counter
        if c is not None:
            best = c["res"].best
            v = vc.get(KILL, (best.plan.key,), now)
            if v is not None and v.tick > int(c["res"].tick) and v.verdict != "robust":
                self.orders.append(f"t{now} r{obs.round} counter-rush dropped {best.plan.key}: re-validated "
                                   f"{v.verdict} at t{v.tick} (verdict cache)")
                self._counter = None
        if st.threat_ok and self._threat_safe and not self._threat_busy:
            for v in vc.threats_under(st.set_key, st.gate, st.monotone, now):
                if v.source != "think" and not v.acted and v.verdict != "held":
                    vc.mark_acted(v)
                    vc.stats["loop_holes"] += 1
                    self._next_threat = now
                    self._threat_sig = None
                    self._threat_skips = 0
                    self.orders.append(f"t{now} r{obs.round} verdict-hole {v.plan_key} {v.verdict} -{v.lives} lives "
                                       f"under {st.set_key} (t{v.tick}): threat think at the next decision")
                    break

    def _seed_kill(self, obs: "Observation", res: Any, ready: int, *, periodic: bool, tick: int | None = None) -> None:
        """A kill think's verdicts into the cache; a periodic think also counts whether it found a robust kill the
        cache did not have (the fallback's value)."""
        vc = self.verdicts
        sigs = self._verdict_sigs(obs)
        vc.pending_drops += vc.invalidate(sigs)
        if periodic:
            vc.stats["think_kill"] += 1
            if res.verdict == "kill" and vc.robust_kill(obs.tick) is None:
                vc.stats["think_kill_new"] += 1
        if (getattr(res, "funding", None) or {}).get("sells"):
            return  # forked with the eco towers' sell value as extra cash: not the loop's question
        vc.seed_kill(res, sig=sigs["kill"], tick=obs.tick if tick is None else tick, ready=ready)

    def _seed_threat(self, obs: "Observation", rep: Any, ready: int, *, periodic: bool,
                     tick: int | None = None) -> None:
        """A threat think's forked verdicts into the cache; a periodic think that fails while the cache's threat head
        under the armed set was held (or missing) counts as a hole the loop did not see."""
        from bloonsim.decision.reactions import reaction_set_key
        from bloonsim.decision.vulnfinder import MONOTONE_KINDS

        vc = self.verdicts
        sigs = self._verdict_sigs(obs)
        vc.pending_drops += vc.invalidate(sigs)
        pol = self.reactions
        if periodic and pol is not None:
            vc.stats["think_threat"] = vc.stats.get("think_threat", 0) + 1
            if not rep.safe:
                vc.stats["think_threat_unsafe"] += 1
                head = vc.threat_head(reaction_set_key(pol.armed), int(round(float(pol.gate_rbe))),
                                      all(r.kind in MONOTONE_KINDS for r in pol.armed), obs.tick)
                if head is None or head.verdict == "held":
                    vc.stats["think_hole_new"] += 1
        vc.seed_threat(rep, sig=sigs["threat"], tick=obs.tick if tick is None else tick, ready=ready)

    # ------------------------------------------------------------------ kill funding (DESIGN.md "Kill gate")
    def _start_kill(self, obs: "Observation", res: Any) -> None:
        """A robust kill from a kill think: sent now when the cash of the think's normal horizon pays it; a
        ``kill_pending`` (eco keeps the cash back, capped) when it needs the next payout; with eco sells first when it
        needs their value (the gate's sell-funded plans)."""
        plan = res.best.plan
        cost = float(res.best.cost)
        f = res.funding or {}
        st = self.kill_gate_stats
        why = self._kill_unaffordable(obs, res)
        if why:  # I3: what was bought since the think (a fix, a reaction) or a boost now gone: re-think instead
            self._drop_kill(obs, plan.key, why)
            return
        spent = self._spent_since(res.tick)
        avail_now = f.get("avail_now")
        if avail_now is not None:
            avail_now = float(avail_now) - spent
        eff = self._kill_effective(obs, plan, cost, avail_now)
        if eff is None:
            return
        gate = GateRef("kill", f"kill@t{res.tick}", "robust")
        if avail_now is None or cost <= float(avail_now) + 1e-9:
            self._kill = self._order_from_plan(plan, obs.tick, gate=gate, obs=obs)
            st["sent"] += 1
            self._moab_sent(obs, plan)
            self.orders.append(f"t{obs.tick} r{obs.round} kill {plan.key} ${cost:.0f}{eff}")
            return
        short = cost - float(avail_now)
        if (self.scfg.kill_pending_reserve and f.get("payout_tick") is not None
                and cost <= float(f.get("avail_payout", 0.0)) - spent + 1e-9 and not f.get("sells")):
            pay = int(f["payout_tick"])
            self._kill_pending = {"plan": plan, "cost": cost, "shortfall": short, "created": obs.tick,
                                  "payout_tick": pay, "sig": self._kill_pending_sig(obs),
                                  "expires": pay + int(round(self.scfg.kill_order_s / self._dt())), "gate": gate}
            st["pending"] += 1
            self.orders.append(f"t{obs.tick} r{obs.round} kill_pending {plan.key} ${cost:.0f} short ${short:.0f} "
                               f"until the payout at t{pay}: eco keeps ${self._kill_pending_reserve(obs):.0f}")
            self._option_row(obs, "start", "pending", f"pending:{plan.key}", gate,
                             f"short ${short:.0f} until the payout at t{pay}", cost)
            return
        sold, ids = 0.0, []
        for tid, v in f.get("sells") or ():
            if float(avail_now) + sold >= cost:
                break
            ids.append(int(tid))
            sold += float(v)
        self._kill = self._order_from_plan(plan, obs.tick, gate=gate, source="sell" if ids else "kill", sells=ids,
                                           obs=obs)
        st["sent"] += 1
        st["sent_sell"] += 1 if ids else 0
        self._moab_sent(obs, plan)
        self.orders.append(f"t{obs.tick} r{obs.round} kill {plan.key} ${cost:.0f}{eff} selling {len(ids)} eco "
                           f"towers (${sold:.0f}, short ${short:.0f})")

    def _kill_effective(self, obs: "Observation", plan: Any, cost: float, avail: float | None) -> str | None:
        """[kill.effective_cost] (e10_match14_ceramic r20-r22: four BFB orders $2,500 each, 67 s apart, 0 lives, our
        income 542 -> 150) A rush's effective cost = its price + its income loss x the payouts of the remaining
        rounds (:func:`.econ.send_penalty`). Declined with one ``kill.gate`` line (None) when the effective cost is
        over the free cash, or when it is MOAB-class and a MOAB-class order of the last ``kill.moab_retry_rounds``
        rounds took 0 lives; else the order line's suffix ("" with no penalty)."""
        b = self.behaviour
        if not bool(b.get("kill.effective_cost", False)):
            return ""
        from bloonsim.decision.actions import rule_note
        from bloonsim.decision.econ import moab_class, send_penalty

        try:
            gd = self._gd_()
        except Exception:  # noqa: BLE001 - no game data: the penalty's payouts fall back to 0
            gd = None
        rnd = int(obs.round)
        loss, r_rem, pen = send_penalty(float(getattr(plan, "eco", 0.0) or 0.0), rnd, b, gd)
        eff = float(cost) + pen
        txt = f" + eco -{loss:.0f}/payout x {r_rem} rounds = ${eff:.0f} effective" if pen > 0 else ""
        free = float(avail) if avail is not None else float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)
        lives = getattr(obs.opponent, "lives", None)
        why = ""
        if moab_class(getattr(plan, "composition", ())) and lives is not None:
            n = int(b.get("kill.moab_retry_rounds", 0) or 0)
            for m in reversed(self.__dict__.get("_moab_orders", [])):
                if rnd - int(m["round"]) <= n and int(m["tick"]) < int(obs.tick) and int(lives) >= int(m["lives"]):
                    why = (f"MOAB-class order {m['key']} at t{m['tick']} r{m['round']} took 0 lives "
                           f"(his {lives}); no re-send within {n} rounds")
                    break
        if not why and pen > 0 and eff > free + 1e-9 and bool(b.get("kill.effective_gate", False)):
            why = f"effective cost ${eff:.0f} over free cash ${free:.0f}"
        if not why:
            return txt
        self.kill_gate_stats["effective_declined"] = self.kill_gate_stats.get("effective_declined", 0) + 1
        rule_note(self, obs, "kill.gate", f"declined {plan.key} ${float(cost):.0f}{txt}: {why}")
        self._kill_sig = None
        return None

    def _moab_sent(self, obs: "Observation", plan: Any) -> None:
        """[kill.moab_retry_rounds] A MOAB-class kill order was made (``self._kill``): it waits for its first verified
        SendBloons (:meth:`_moab_confirm`) before it counts as sent (e10_match15_ceramic t36856: the 1xZOMG order
        the send-time re-check dropped before any send was recorded and declined the robust ZOMG at t41110)."""
        from bloonsim.decision.econ import moab_class

        lives = getattr(obs.opponent, "lives", None)
        comp = tuple(getattr(plan, "composition", ()) or ())
        if lives is not None and moab_class(comp):
            self.__dict__["_moab_wait"] = {
                "key": str(plan.key), "tick": int(obs.tick), "round": int(obs.round), "lives": int(lives),
                "sets": {str(s) for s, _n in comp}, "order": self.__dict__.get("_kill")}

    def _moab_result(self, obs: "Observation", action: Any) -> bool:
        """[kill.moab_retry_rounds] A verified send ``action`` of ours: the waiting MOAB-class order's first
        SendBloons of its sets records it (his lives at the order); True when it did."""
        from bloonsim.match.actions import SendBloons

        w = self.__dict__.get("_moab_wait")
        if w is None or not isinstance(action, SendBloons) or str(action.bloonset) not in w["sets"]:
            return False
        self.__dict__.setdefault("_moab_orders", []).append(
            {"key": w["key"], "tick": int(obs.tick), "round": int(obs.round), "lives": w["lives"]})
        self.__dict__["_moab_wait"] = None
        return True

    def _moab_confirm(self, obs: "Observation") -> None:
        """[kill.moab_retry_rounds] Every decision: the accepted SendBloons results of this Observation confirm the
        waiting MOAB-class order (:meth:`_moab_result`); an order gone before any send (dropped by the re-check, the
        speculation, a lock, a cancelled burst) or past its expiry leaves no record."""
        w = self.__dict__.get("_moab_wait")
        if w is None:
            return
        me = getattr(obs, "player", None)
        for r in getattr(obs, "action_results", None) or ():
            if getattr(r, "accepted", False) and getattr(r, "player", me) == me and self._moab_result(obs, r.action):
                return
        o = w["order"]
        exp = getattr(o, "expires", None)
        exp = int(exp) + 600 if exp is not None else int(w["tick"]) + 3600
        if (o is not self.__dict__.get("_kill") and int(getattr(o, "issued", 0) or 0) == 0) or int(obs.tick) > exp:
            self.__dict__["_moab_wait"] = None
            self.orders.append(f"t{obs.tick} r{obs.round} kill.moab: {w['key']} (order t{w['tick']}) "
                               + ("expired with no verified send" if int(obs.tick) > exp else "dropped before any send")
                               + ": no MOAB-class record")

    def _kill_pos(self, obs: "Observation") -> tuple:
        """[kill.resend] The position a kill verdict is judged on: his board (towers) and his lives."""
        k = self._obs_keys(obs)
        return (k["opp_towers"], k["opp_lives"])

    def _kill_think_key(self, obs: "Observation") -> tuple:
        """[kill.trust_think] The position a kill think judged: his board, his lives and the powers he used."""
        k = self._obs_keys(obs)
        return (k["opp_towers"], k["opp_lives"], k.get("n_acts"))

    def _trust_think_on(self) -> bool:
        """[kill.trust_think] Behaviour key ``kill.trust_think``; absent, on wherever ``kill.resend`` is (pro.json)."""
        b = getattr(self, "behaviour", None) or {}
        v = b.get("kill.trust_think")
        return bool(b.get("kill.resend", False)) if v is None else bool(v)

    def _need_reserve(self, obs: "Observation") -> str:
        """[kill.trust_think] (e10_match17_ceramic t18987-t19292: the robust $792 / $990 kills declined 'fix need
        up:BombTo#228.1->23', a $900 threat reserve against '1xMOABSpaced1|next:18', nothing bought, the scan of the
        real field holding) The fix need is a RESERVE that never declines a robust affordable kill: source ``threat``
        / ``event``, nothing of it bought, not a trusted lethal forecast (``_fix_lethal``) and the field scan's
        latest forecast holds (``actions.scan_holds_field``). The kill wins the game now; the need keeps the
        leftover cash. Returns its description, "" when the need (if any) still comes first (a scan-sourced need,
        a failing / stale scan, a lethal forecast, a need under way)."""
        need = self._need
        if need is None or str(need.source) not in ("threat", "event"):
            return ""
        if int(getattr(need, "done", 0) or 0) > 0 or float(getattr(need, "spent", 0.0) or 0.0) > 0.0:
            return ""
        lab = str(need.cand.label)
        fl = getattr(self, "_fix_lethal", None)
        if isinstance(fl, dict) and fl.get(lab):
            return ""
        from bloonsim.decision.actions import scan_holds_field

        held = scan_holds_field(self, obs)
        if held is None:
            return ""
        return (f"the {need.source} reserve {lab} ${float(need.cand.cost):.0f} (nothing bought, the field scan "
                f"holds: loses {held[0]} <= {held[1]})")

    def _think_current(self, obs: "Observation", label: str) -> Any:
        """[kill.trust_think] The latest applied kill think's robust best when it is still current for the order
        ``label``: the same plan, robust, its fork took all his lives, his board / lives / powers used now those the
        think judged (and those at its apply), no older than ``kill.trust_think_s`` (default 3 s). None otherwise."""
        res = self._kill_last
        if res is None or not getattr(res, "kill", False) or res.best is None:
            return None
        v = res.best
        if getattr(v, "robust", None) is not True or str(v.plan.key) != str(label):
            return None
        lives = getattr(obs.opponent, "lives", None)
        if lives is None or int(lives) > int(v.lives_taken):
            return None
        b = getattr(self, "behaviour", None) or {}
        age_s = float(b.get("kill.trust_think_s", 3.0) or 0.0)
        if int(obs.tick) - int(res.tick) > int(round(age_s / self._dt())):
            return None
        now = self._kill_think_key(obs)
        then = (self.__dict__.get("_kill_think_pos") or {}).get(int(res.tick))
        if then is None or then != now:
            return None
        pos = self.__dict__.get("_kill_last_pos")
        if pos is not None and pos != now[:2]:
            return None
        return v

    def _kill_resend(self, obs: "Observation") -> bool:
        """[kill.resend] (e10_match15_ceramic r29 t41226-t42012: 1xZOMG $9,000 robust and affordable declined 45
        decisions / 786 ticks "a kill think in flight") With no order out and a kill think in flight, the latest
        finished robust verdict goes out (once per verdict, through :meth:`_start_kill` and the synchronous send-time
        re-check of :meth:`_kill_orders`) when our free cash pays it, his board and lives are those of the verdict and
        no other hold (counter-rush, pending, fix need, response, danger, a rush on our field) stands. True when an
        order was made."""
        b = getattr(self, "behaviour", None) or {}
        if not bool(b.get("kill.resend", False)) or not getattr(self, "_kill_busy", False) or self._kill is not None:
            return False
        res = self._kill_last
        if res is None or not res.kill or res.best is None or getattr(res.best, "robust", True) is not True:
            return False
        sent = self.__dict__.setdefault("_kill_resent", set())
        if int(res.tick) in sent:
            return False
        free = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)
        if float(res.best.cost) > free + 1e-9:
            return False
        lives = getattr(obs.opponent, "lives", None)
        taken = getattr(res.best, "lives_taken", None)
        if lives is not None and taken is not None and int(lives) > int(taken):
            return False
        # [kill.trust_think] a threat / event fix need that is only a reserve (nothing bought, the field scan
        # holds, no trusted lethal forecast) does not hold a robust kill: e10_match17 t19048 / t19109
        reserve = self._need_reserve(obs) if self._need is not None and self._trust_think_on() else ""
        if (self._counter is not None or self._kill_pending is not None or (self._need is not None and not reserve)
                or self._responding(int(obs.tick)) or int(obs.tick) <= self._danger_until
                or self._unheld_event(obs) is not None):
            return False
        pos = self.__dict__.get("_kill_last_pos")
        if pos is None or pos != self._kill_pos(obs):
            return False
        sent.add(int(res.tick))
        from bloonsim.decision.actions import rule_note

        rule_note(self, obs, "kill.resend", f"{res.best.plan.key} ${float(res.best.cost):.0f} (robust at "
                                            f"t{res.tick}, cash ${free:.0f}, position unchanged): sent with a kill "
                                            f"think in flight")
        if reserve:
            rule_note(self, obs, "kill.gate", f"sent {res.best.plan.key} over {reserve}: the kill wins now, the "
                                              f"need keeps the leftover ${free - float(res.best.cost):.0f}")
        self._start_kill(obs, res)
        return self._kill is not None

    def _spent_since(self, tick: int) -> float:
        """Cash committed to purchases issued after a think at ``tick`` (its own decision's reaction purchases are
        already out of the think's cash: I3)."""
        return sum(c for t, c, k in self._spend_log if t > tick or (t == tick and k != "react"))

    def _kill_unaffordable(self, obs: "Observation", res: Any) -> str:
        """Why a kill think's result can no longer be sent as planned when its order is created ("" = it can): its
        Bloon Boost is gone, or the purchases issued since the think (a defence fix, a reaction buy, the plan's
        steps) took the cash its funding counted on (``res.funding``: cash + the horizon's payouts + the sells; the
        cash now less pending purchases without one). A partial rush would face a reaction modelled against the
        whole plan (I3, REVIEW_CORRECTNESS_2026-10-19)."""
        plan = res.best.plan
        cost = float(res.best.cost)
        if plan.boost_index() is not None:
            pv = self._power_views(obs).get(self._boost_name(obs))
            if pv is None or pv.uses_left <= 0:
                return "its Bloon Boost is no longer available"
        f = res.funding or {}
        if f.get("avail_now") is not None:
            spent = self._spent_since(res.tick)
            avail = max(float(f["avail_now"]), float(f.get("avail_payout") or 0.0) if self.scfg.kill_pending_reserve
                        and not f.get("sells") else 0.0)
            avail += sum(float(v) for _, v in f.get("sells") or ()) - spent
            if cost > avail + 1e-6:
                return f"${spent:.0f} spent since the think at t{res.tick}: ${avail:.0f} of its funding left"
            return ""
        from bloonsim.decision.actions import bank_withdrawable

        free = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending) + bank_withdrawable(self, obs)
        if cost > free + 1e-6:
            return f"free cash ${free:.0f}"
        return ""

    def _drop_kill(self, obs: "Observation", key: str, why: str) -> None:
        """An unaffordable kill result: dropped, and the next decision thinks again (I3)."""
        self.kill_gate_stats["dropped_unaffordable"] = self.kill_gate_stats.get("dropped_unaffordable", 0) + 1
        self.orders.append(f"t{obs.tick} r{obs.round} kill dropped {key}: {why}; re-think")
        self._kill_sig = None
        self._next_kill = obs.tick
        m = re.search(r"\$(\d+) spent since the think at t(\d+)", why)
        if m is not None:
            # [E10 match 11] only our own purchases since the think took its funding: the kill think is relaunched on
            # this decision's state (the _think after the due kills, or at once when this decision's _think ran)
            self._kill_relaunch = {"tick": int(obs.tick), "spent": float(m.group(1)), "think": int(m.group(2))}
            if getattr(self, "_think_tick", None) == obs.tick and self._cycle is not None:
                self._kill_step(obs)

    def _kill_pending_sig(self, obs: "Observation") -> tuple:
        """What releases a pending kill: the opponent's board, lives and powers used (not their cash bound, which
        moves with every payout)."""
        sig = self._kill_gate_sig(obs)
        return sig[1:3] + (sig[3],) if len(sig) > 3 else sig[1:3]

    def _drop_kill_pending(self, obs: "Observation", why: str) -> None:
        kp, self._kill_pending = self._kill_pending, None
        if kp is not None:
            self.kill_gate_stats["pending_dropped"] += 1
            self.orders.append(f"t{obs.tick} r{obs.round} kill_pending dropped {kp['plan'].key}: {why}")
            self._option_row(obs, "end", "pending", f"pending:{kp['plan'].key}", kp.get("gate"), f"dropped: {why}",
                             kp["cost"])

    def _kill_pending_step(self, obs: "Observation") -> None:
        """Send a pending kill once the cash is there; drop it when the opponent board changed, a kill order is
        already out, or after its payout + ``kill_order_s``."""
        kp = self._kill_pending
        if kp is None:
            return
        if self._kill is not None:
            self._drop_kill_pending(obs, "another kill order is out")
        elif self._kill_pending_sig(obs) != kp["sig"]:
            self._drop_kill_pending(obs, "opponent board changed")
        elif obs.tick > kp["expires"]:
            self._drop_kill_pending(obs, "cash not there in time")
        elif float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending) >= kp["cost"] - 1e-9:
            self._kill_pending = None
            self._kill = self._order_from_plan(kp["plan"], obs.tick, gate=kp.get("gate"), source="pending", obs=obs)
            self.kill_gate_stats["pending_sent"] += 1
            self.kill_gate_stats["sent"] += 1
            self.orders.append(f"t{obs.tick} r{obs.round} kill {kp['plan'].key} ${kp['cost']:.0f} (kill_pending "
                               f"from t{kp['created']}: cash there)")
            self._option_row(obs, "end", "pending", f"pending:{kp['plan'].key}", kp.get("gate"),
                             "sent: cash there", kp["cost"])

    def _kill_pending_reserve(self, obs: "Observation") -> float:
        """Cash eco keeps for a pending kill: the checkpoint reserve rule (``checkpoints.reserve_at``: the kill's
        cost minus our income until its payout) with the cash model's cap (``bounds.json`` ``reserve_cap_*``)."""
        kp = self._kill_pending
        if kp is None:
            return 0.0
        from bloonsim.decision.bounds import load_bounds
        from bloonsim.decision.checkpoints import Checkpoint, reserve_at

        rp = float(load_bounds().get("fit", {}).get("round_payouts_ref", 7.0))
        cp = Checkpoint(round=int(obs.round), tick=kp["payout_tick"], earliest_tick=kp["payout_tick"],
                        reasons=("kill_pending",), opp_cash_hi=0.0, opp_income_hi=0.0, rush=None,
                        reserve=kp["cost"], buy_by_tick=kp["payout_tick"] + 1, plan_cost=kp["cost"],
                        round_payouts=rp)
        return reserve_at([cp], obs.tick, float(obs.me.income or 0.0), getattr(self.model, "payouts", ()),
                          cash_model=self._cash_model())

    # ------------------------------------------------------------------ orders
    def _order_from_plan(self, plan: Any, tick: int, *, gate: GateRef | None = None, source: str = "kill",
                         sells: Sequence[int] = (), obs: Any = None) -> KillOrder:
        """A kill order for a kill finder plan applied at ``tick``: its sends in order, its spacing as not-before
        offsets (none for all-out plans: the queue and the cash pace them), its boost with the planned send
        (:meth:`.actions.SendPlanAction.from_plan`); ``gate`` is the verdict that licenses it. Opens the option
        (its start row; ``obs`` for the round, else the tick alone)."""
        a = SendPlanAction.from_plan(plan, tick, int(round(self.scfg.kill_order_s / self._dt())), gate=gate,
                                     source=source, sells=sells, burst=self._burst_mode(),
                                     power=self._boost_name(obs))
        k = a.order
        self._option_row(obs if obs is not None else _TickView(int(tick), 0), "start", "send_plan", a.key, gate,
                         f"{len(k.sends)} sends" + (f", {len(k.sells)} sells first" if k.sells else "")
                         + (f", spaced {list(a.offsets)}" if a.offsets else ", all-out"), k.cost)
        return k

    def _kill_burst_cancelled(self, obs: "Observation", r: Any) -> None:
        """[T4] The executor cancelled a kill order's burst whole (``live.actuate.KillBurstGuard``: an input slipped
        more than ``burst.SLIP_CANCEL_S``; every later send of it comes back ``dropped: burst cancelled: ...``): the
        order in progress (made at or before the result's ticket) and the pending kill end, their plans are
        remembered as cancelled for this round (never re-sent this round; the kill gate's failure memory, so the
        next kill scan picks a fresh verdict) and the kill think is due now. Later results of the same burst find
        no order and only count."""
        st = self.kill_gate_stats
        st["burst_cancel_results"] = st.get("burst_cancel_results", 0) + 1
        t_res = getattr(getattr(r, "ticket", None), "tick", None)
        keys: set[str] = set()
        k = self._kill
        if k is not None and (t_res is None or int(k.created) <= int(t_res)):
            keys.add(str(k.label))
            self.orders.append(f"t{obs.tick} r{obs.round} kill cancelled {k.label}: the executor cancelled its burst "
                               f"({k.issued} of {k.issued + len(k.sends)} sends issued; {str(r.reason)[:100]})")
            self._option_row(obs, "end", "send_plan", SendPlanAction.of(k).key, k.gate, "cancelled: burst slipped",
                             k.cost)
            self._kill = None
        if self._kill_pending is not None:
            keys.add(str(self._kill_pending["plan"].key))
            self._drop_kill_pending(obs, "burst cancelled")
        if not keys:
            return
        st["burst_cancelled"] = st.get("burst_cancelled", 0) + 1
        self._kill_cancelled.setdefault(int(obs.round), set()).update(keys)
        gate = self._kill_gate
        if gate is not None and isinstance(getattr(gate, "failed", None), dict):
            for key in keys:
                gate.failed.setdefault(key, 0)
        self._kill_sig = None
        self._next_kill = int(obs.tick)

    def _kill_orders(self, obs: "Observation", act: Actuation) -> bool:
        """Rung 3: the kill order in progress (:class:`.actions.SendPlanAction`). True while an order is out (the
        caller holds eco and line steps); an expired or fully issued order ends here (its option's end row)."""
        # (class calls: the tests drive this method on stubs)
        SearchPlayer._moab_confirm(self, obs)  # [kill.moab_retry_rounds] a MOAB-class order counts from its first send
        k = self._kill
        if k is None and getattr(self, "rung_spend", True) and SearchPlayer._kill_resend(self, obs):
            # [kill.resend] the finished robust verdict (opponent script only: a decision player's order exists only
            # when the planner chose it)
            k = self._kill
        if k is None:
            return False
        if k.issued == 0 and str(k.label) in self._kill_cancelled.get(int(obs.round), ()):
            # [T4] the same plan as a burst the executor cancelled this round: not re-sent, re-think now
            self.kill_gate_stats["cancelled_resend"] = self.kill_gate_stats.get("cancelled_resend", 0) + 1
            self.orders.append(f"t{obs.tick} r{obs.round} kill dropped {k.label}: its burst was cancelled this round")
            self._option_row(obs, "end", "send_plan", SendPlanAction.of(k).key, k.gate, "dropped: cancelled this round",
                             k.cost)
            self._kill = None
            self._kill_sig = None
            self._next_kill = obs.tick
            return False
        a = SendPlanAction.of(k)
        if obs.tick > k.expires or not k.sends:
            if k.sends:  # what became of a kill order (kill_gate_stats "issued_all" / "expired")
                self.kill_gate_stats["expired"] = self.kill_gate_stats.get("expired", 0) + 1
                self.orders.append(f"t{obs.tick} r{obs.round} kill expired {k.label}: {k.issued} of "
                                   f"{k.issued + len(k.sends)} sends issued")
                self._option_row(obs, "end", "send_plan", a.key, k.gate,
                                 f"expired: {k.issued} of {k.issued + len(k.sends)} sends issued", k.cost)
            self._kill = None
            return False
        locked = self._locked_sets()
        bad = sorted({s for s, _, _ in k.sends} & locked) if locked else []
        if bad:
            # [dec-rush] the game refused a set of this rush as locked: the rest of it is not the rush the forks
            # judged (a partial rush), so the order ends and the next kill think plans without the set
            self.kill_gate_stats["locked"] = self.kill_gate_stats.get("locked", 0) + 1
            self.orders.append(f"t{obs.tick} r{obs.round} kill dropped {k.label}: {','.join(bad)} refused by the game "
                               f"as locked ({k.issued} of {k.issued + len(k.sends)} sends issued); re-think without it")
            self._option_row(obs, "end", "send_plan", a.key, k.gate, f"dropped: {','.join(bad)} locked", k.cost)
            self._kill = None
            self._kill_sig = None
            self._next_kill = obs.tick
            return False
        done = self.__dict__.setdefault("_kill_rechecked", set())
        rk = (str(k.label), int(k.created))
        if k.issued == 0 and self.spec is not None:
            # [speculate] before the first send: a fresh background verdict "held" for this plan x any set drops it
            held = self._spec_held(obs, k.label)
            if held is not None:
                self.kill_gate_stats["spec_held"] = self.kill_gate_stats.get("spec_held", 0) + 1
                self.orders.append(f"t{obs.tick} r{obs.round} kill dropped {k.label}: speculation held "
                                   f"vs {held or 'none'} (fresh)")
                self._option_row(obs, "end", "send_plan", a.key, k.gate, "dropped: speculation held", k.cost)
                self._kill = None
                self._kill_sig = None
                self._next_kill = obs.tick
                return False
        if k.issued == 0 and self.behaviour.get("kill.recheck", False) and rk not in done:
            # [m9] the send-time re-check (e10_match9b t32252: the gate forked 840 ticks before the 1xZOMG went out
            # and he built a Sniper 2-3 in the gap; 0 of 78 lives): the plan is forked again on the board and cash
            # now, every robust set included, before its first send. Synchronous: the sends wait for it.
            done.add(rk)
            from bloonsim.decision.killfinder import recheck_order

            cfg = self.scfg
            kw = dict(sim_s=cfg.kill_sim_s, lives_margin=cfg.kill_finder_margin, reactions=self._kill_reactions(),
                      assume_ready=cfg.kill_finder_assume_ready, strip_attacker=cfg.strip_other,
                      **self._defender_model(obs))
            try:
                ok, why, taken, lives = recheck_order(
                    self._belief("kill"), 1 - obs.player, self._gd_(), list(k.sends), list(k.offsets),
                    int(k.boost_offset) if k.boost else None, int(obs.tick), cache=self.spec,
                    sig=self._spec_sig(obs) if self.spec is not None else None, plan_key=k.label, **kw)
            except Exception as e:  # noqa: BLE001 -- a failed re-check never blocks the order it cannot judge
                ok, why, taken, lives = True, f"error {type(e).__name__}", 0, 0
                self.orders.append(f"t{obs.tick} r{obs.round} kill re-check error {k.label}: {e}")
            overruled = not ok and SearchPlayer._recheck_overruled(self, obs, k, why, taken, lives)
            if not ok and not overruled:
                self.__dict__["_kill_recheck_fail"] = (int(obs.tick), str(k.label), str(why), int(taken), int(lives))
                self.spend_stats["kill_recheck_dropped"] = self.spend_stats.get("kill_recheck_dropped", 0) + 1
                self.orders.append(f"t{obs.tick} r{obs.round} kill re-check failed at t{obs.tick}: {why} "
                                   f"{taken}/{lives} ({k.label})")
                self._option_row(obs, "end", "send_plan", a.key, k.gate, f"dropped: kill re-check failed: {why}",
                                 k.cost)
                self._kill = None
                self._kill_sig = None
                self._next_kill = obs.tick
                return False
            if ok:  # [rule logging] the ok case, once per order (rk is in done from here on)
                self.spend_stats["kill.recheck"] = self.spend_stats.get("kill.recheck", 0) + 1
                self.orders.append(f"t{obs.tick} r{obs.round} kill.recheck: kill re-check ok {why} {taken}/{lives} "
                                   f"({k.label})")
        if SearchPlayer._kill_order_starved(self, obs, k, act):  # [kill.order_starved] the defence took its cash
            return False
        n0 = len(act.out)
        act.emit(obs, a)
        self._urgency_mark(act.out, n0, self._kill_urgency(obs, k))  # [live-urgency]
        if not k.sends and not k.sells:
            self.kill_gate_stats["issued_all"] = self.kill_gate_stats.get("issued_all", 0) + 1
            self.orders.append(f"t{obs.tick} r{obs.round} kill issued {k.label}: all {k.issued} sends")
            self._option_row(obs, "end", "send_plan", a.key, k.gate, f"issued: all {k.issued} sends", k.cost)
            self._kill = None
            return False
        return True

    def _recheck_overruled(self, obs: "Observation", k: Any, why: str, taken: int, lives: int) -> bool:
        """[kill.trust_think] The send-time re-check failed on reaction set ``why`` while the kill think it re-judges
        is still current (:meth:`_think_current`: same plan, robust, his board / lives / powers used unchanged since
        the think, at most ``kill.trust_think_s`` old) and that think judged the very same set a kill: the think's
        full verdict stands and the order goes out (True; one ``kill.gate`` rule line).

        Why the think is preferred there (e10_match17_ceramic t18987: kill@18864 '4xLeadSpaced1+c|human|boost:exit'
        $792 robust on every set, 'income' included; the re-check 123 ticks later on the same board, lives and powers
        said 'income 95/150', again at t19170 'income 108/150' for the $990 plan; tools/kill_truth.py --best 18987:
        a true kill, 150/150 with his 10 recorded inputs; the order that went out at t19354 took 105): the re-check
        exists for a board that CHANGED in the gap (e10_match9b t32252, a Sniper 2-3 built between the gate and the
        send), which a signature check catches; on an unchanged position it re-forks the order rebuilt from its
        sends and offsets (spacing ``recheck``), a coarser copy of the plan the think forked whole, so a conflict on
        a set the think judged a kill is the copy's divergence, not new information. A ``frozen`` failure (the
        no-reaction fork fails), a set the think did not judge a kill, a stale or moved verdict, or the knob off:
        the re-check's drop stands (False)."""
        if not SearchPlayer._trust_think_on(self) or str(why) in ("frozen", "") or str(why).startswith("error"):
            return False
        v = SearchPlayer._think_current(self, obs, str(k.label))
        if v is None or (getattr(v, "reactions", None) or {}).get(str(why)) != "kill":
            return False
        from bloonsim.decision.actions import rule_note

        res = self._kill_last
        self.spend_stats["kill_recheck_overruled"] = self.spend_stats.get("kill_recheck_overruled", 0) + 1
        rule_note(self, obs, "kill.gate", f"sent {k.label} ${float(k.cost):.0f} over the send-time re-check "
                                          f"({why} {taken}/{lives}): the think at t{res.tick} "
                                          f"({int(obs.tick) - int(res.tick)} ticks old, same board / lives / powers) "
                                          f"judged {why} a kill, robust {v.lives_taken}/{lives}")
        return True

    def _order_starved_on(self) -> bool:
        """[kill.order_starved] Behaviour key ``kill.order_starved``; absent, on wherever ``kill.trust_think`` is."""
        b = getattr(self, "behaviour", None) or {}
        v = b.get("kill.order_starved")
        return SearchPlayer._trust_think_on(self) if v is None else bool(v)

    def _kill_order_starved(self, obs: "Observation", k: Any, act: Actuation) -> bool:
        """[kill.order_starved] (e10_match18_ceramic r9: kill@t10924 '11xWhiteSpaced1+r|human|boost:exit' $1,782
        robust, 4 of 11 sends out by t11285; the scan failed for round 10 at t11346, the fix bought $500 at t11406 and
        the reaction $2,050 at t11466 while the order hold stood; the other 7 sends went out from t12662 on, 29.6 s
        first to last vs the plan's 15 s, 6 of the predicted 125 lives taken.) An order whose next scheduled send is
        more than ``burst.SLIP_CANCEL_S`` late (its not-before tick, moved by the burst's start delay; a burst not
        started yet moves whole and is never late), unaffordable now, with a defence purchase (the reaction's, the
        fix need's) made since the order's last send, is a failed kill by construction: its remaining sends are
        cancelled (the hold released, the option's end row, one rule line) and the next kill think judges the
        position (True). A wait inside the allowance (a payout coming), a send held by the queue, the boost or the
        actuator's pace (affordable), or no defence purchase: the order goes on (False). The per-input allowance of
        ``live.actuate.KillBurstGuard`` paces the executor's inputs and is not in this lateness (the decision's own
        emission), so ``SLIP_CANCEL_S`` alone is the allowance."""
        if not SearchPlayer._order_starved_on(self) or not k.sends or getattr(k, "sells", None):
            return False
        rk = (str(k.label), int(k.created))
        st = self.__dict__.get("_kill_starve")
        if st is None or st["rk"] != rk or st["issued"] != int(k.issued):
            st = self.__dict__["_kill_starve"] = {"rk": rk, "issued": int(k.issued), "spent": 0.0, "what": [],
                                                   "tick": None}
        if st["tick"] != int(obs.tick):  # this decision's defence purchases (rungs 1-2 ran before the order)
            st["tick"] = int(obs.tick)
            for q in act.out:
                c = float(getattr(q, "cost", 0.0) or 0.0)
                if q.kind not in ("react", "place", "upgrade") or c <= 0.0:
                    continue
                a = q.action
                tid = getattr(a, "tower_id", None)
                desc = (f"#{tid}.{getattr(a, 'path', '?')}" if tid is not None
                        else str(getattr(a, "tower", "") or type(a).__name__))
                st["spent"] += c
                st["what"].append(f"{q.kind} {type(a).__name__} {desc} ${c:.0f} t{int(obs.tick)}")
        if st["spent"] <= 0.0:
            return False
        delay = int(getattr(k, "delay", -1))
        if k.burst == "pro" and delay < 0:
            return False
        if k.offsets:
            planned = int(k.created) + int(k.offsets[0]) + max(0, delay)
        else:
            rows = [int(t) for t, kind, _ in (k.schedule or ()) if kind == "send"]
            if len(rows) <= int(k.issued):
                return False  # an all-out order without a schedule: the queue and the cash pace it
            planned = rows[int(k.issued)] + max(0, delay)
        from bloonsim.decision.burst import SLIP_CANCEL_S

        late_s = (int(obs.tick) - planned) * float(self._dt())
        if late_s <= float(SLIP_CANCEL_S):
            return False
        name, camo, regrow = k.sends[0]
        opt = {o.bloonset: o for o in obs.send_menu}.get(name)
        if opt is None or not opt.unlocked:
            return False  # not the cash (a locked set has its own drop)
        cost, _, _ = self._send_cost(opt, camo, regrow)
        if cost is None or float(cost) <= float(act.budget.free) + 1e-9:
            return False  # affordable: paced by the queue / the boost / the actuator, not starved
        from bloonsim.decision.actions import rule_note

        n, total = int(k.issued), int(k.issued) + len(k.sends)
        what = ", ".join(st["what"][:4]) + (f" (+{len(st['what']) - 4} more)" if len(st["what"]) > 4 else "")
        self.kill_gate_stats["order_starved"] = self.kill_gate_stats.get("order_starved", 0) + 1
        rule_note(self, obs, "kill.order_starved", f"{k.label} cancelled after {n}/{total} sends: next send "
                                                   f"{late_s:.1f} s late, ${st['spent']:.0f} taken by {what} (the "
                                                   f"defence comes first; the dribble is not sent)")
        self._option_row(obs, "end", "send_plan", SendPlanAction.of(k).key, k.gate,
                         f"cancelled: starved by the defence ({n} of {total} sends issued)", k.cost)
        self._kill = None
        self._kill_sig = None
        self.__dict__.pop("_kill_starve", None)
        return True

    def _buy_need(self, obs: "Observation", act: Actuation) -> bool:
        """Actuation of the fix need (:class:`.actions.FixAction`): one purchase per decision, each after the
        previous one's result. True while a need is active (the caller holds eco and line steps); the need ends
        when every part is bought (its option's end row)."""
        o = self._need
        if o is None:
            return False
        if obs.tick > o.expires:
            self._drop_need(obs, "expired")
            return False
        fa = FixAction.of(o, int(self.scfg.fix_lead_ticks))
        n0 = len(act.out)
        act.emit(obs, fa)
        self._urgency_mark(act.out, n0, self._need_urgency(obs, o))  # [live-urgency]
        if o.done >= o.n_parts:
            self._need = None
            self.spend_stats["fix_bought"] += 1
            self._option_row(obs, "end", "fix", fa.key, fa.gate, "bought", o.spent)
        return True

    def _fix_ref_action(self, obs: "Observation", o: Any, a: "Action") -> "Action | None":
        """[scan.cycle / new-tower chains] The fix need's next part with the real tower id (``FixAction.emit``): a
        candidate's follow-ups (UpgradeTower / UseAbility / ...) after its own PlaceTower carry the fork's probe id of
        the tower that placement makes. A follow-up waits (None) until the Observation shows the placed tower: an own
        tower of the placement's type, first seen (``_tower_seen``) at or after the issue tick, not standing at the
        issue, no ref naming it, within ``spot_px`` of the issued spot (nearest, ties by id); bound, it is kept in the
        need and in ``_refs`` (``fix#<probe>``: the scripted ref machinery marks it dead when it goes). A placement that
        never shows within twice the pending timeout ends the need's rest (one line). [scan.cycle live] a cycle need
        (``cycle:`` label) on the live loop waits each part's sampled gap (:meth:`_cycle_gaps`) too."""
        import dataclasses

        from bloonsim.match.actions import SellTower
        from bloonsim.players.scripted import PENDING_TIMEOUT_TICKS

        c = o.cand
        now = int(obs.tick)
        towers = tuple(self._my_towers(obs))
        if o.ref_of is None:
            # a standing tower of another type under the probe id: the id was taken since the fork, still the ref
            standing = {int(t.id): t.type_name for t in towers}
            sold = {int(getattr(x, "tower_id", -1)) for x in c.actions if isinstance(x, SellTower)}
            o.ref_of = {}
            last_place = None
            for i, x in enumerate(c.actions):
                if isinstance(x, PlaceTower):
                    last_place = i
                    continue
                tid = getattr(x, "tower_id", None)
                if last_place is None or not isinstance(tid, int) or tid in sold:
                    continue
                if standing.get(tid, c.actions[last_place].tower) == c.actions[last_place].tower and tid in standing:
                    continue
                o.ref_of.setdefault(int(tid), last_place)
        if o.gaps and o.done < len(o.gaps) and o.last_tick >= 0 and now - o.last_tick < int(o.gaps[o.done]):
            return None  # [scan.cycle live] the sampled gap before this part is not over
        if isinstance(a, PlaceTower):
            for probe, i in o.ref_of.items():
                if i == o.done:  # re-registered until it goes out: the last one is the emission
                    o.ref_place[probe] = (a, now, frozenset(int(t.id) for t in towers))
            return a
        tid = getattr(a, "tower_id", None)
        if not isinstance(tid, int) or tid not in o.ref_of:
            return a
        if type(a).__name__ == "UseAbility" and any(q.kind in ("place", "upgrade") for q in self._pending):
            return None  # the placed tower's ability after its last tier's result
        real = o.refs.get(tid)
        if real is None:
            reg = o.ref_place.get(tid)
            if reg is None:
                return None
            pa, tick, before = reg
            r = float(self.enact.k.get("spot_px", 12.0)) if hasattr(self.enact, "k") else 12.0
            taken = set(self._refs.values()) | set(o.refs.values())
            seen = getattr(self, "_tower_seen", {}) or {}
            cands = [t for t in towers if t.type_name == pa.tower and int(t.id) not in before
                     and int(t.id) not in taken and seen.get(int(t.id), now) >= tick
                     and math.hypot(t.x - pa.x, t.y - pa.y) <= r]
            if not cands:
                if now - tick > 2 * PENDING_TIMEOUT_TICKS and not any(q.kind == "place" for q in self._pending):
                    self.orders.append(f"t{now} r{obs.round} fix {c.label}: the placed {pa.tower} never showed at "
                                       f"({pa.x:.0f}, {pa.y:.0f}); its {len(c.actions) - o.done} follow-ups dropped")
                    o.done = len(c.actions)
                return None
            t = min(cands, key=lambda q: (math.hypot(q.x - pa.x, q.y - pa.y), q.id))
            real = int(t.id)
            o.refs[tid] = real
            self._refs[f"fix#{c.label}#{tid}"] = real
            self._note(f"tick {now}: fix {c.label} bound its placed {pa.tower} to tower {real} "
                       f"({math.hypot(t.x - pa.x, t.y - pa.y):.1f} px from the issued spot)")
        return dataclasses.replace(a, tower_id=real) if real != tid else a

    def _action_cost(self, obs: "Observation", a: "Action", towers: dict) -> float | None:
        k = self.knowledge
        if k is None:
            return None
        if isinstance(a, PlaceTower):
            return k.place_cost(a.tower)
        if isinstance(a, UpgradeTower):
            t = towers.get(a.tower_id)
            if t is None:
                return None
            return k.upgrade_cost(t.type_name, a.path, t.p1 if a.path == 0 else t.p2)
        return None

    # ------------------------------------------------------------------ the margin's build options (train-macro)
    def _margin_builds(self, obs: "Observation") -> list[Any]:
        """The margin arbiter's ``build:<label>`` options (G4 plan §3.7): the counter table's rows for the next
        calendar round (a behaviour with ``counter.table`` and ``counter.seed_fixes`` / ``counter.reserve``), then
        the affordable action-kind ``_defence_candidates`` (the line's own prefixes are the ``line`` option), at most
        ``options.BUILD_OPTIONS``. Empty when the search is not bound or the defence is off."""
        from bloonsim.decision.options import BUILD_OPTIONS, Option

        cfg = self.scfg
        if not (self.searching and cfg.defence and cfg.vuln_finder) or self.model is None:
            return []
        try:
            belief = self._belief()
        except Exception as e:  # noqa: BLE001 - no belief, no build option (the margin keeps its other options)
            self._note(f"tick {obs.tick}: margin builds: {type(e).__name__}: {e}")
            return []
        cash = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)
        towers = {t.id: t for t in self._my_towers(obs)}
        out: list[Any] = []
        seen: set[str] = set()

        def add(label: str, actions: tuple[Any, ...], cost: float, counter: bool, margin: float = 0.0) -> None:
            if not actions or label in seen or cost > cash + 1e-9 or len(out) >= BUILD_OPTIONS:
                return
            seen.add(label)
            up = all(isinstance(a, UpgradeTower) for a in actions)
            tier = 0
            if up:
                a = actions[-1]
                t = towers.get(a.tower_id)
                if t is not None:
                    n = sum(1 for x in actions if x.tower_id == a.tower_id and x.path == a.path)
                    tier = (t.p1 if a.path == 0 else t.p2) + n
            out.append(Option(kind="build", key=f"build:{label}", cost=float(cost), actions=tuple(actions),
                              label=label, counter=counter, is_upgrade=up, tier_after=int(tier),
                              lives_margin=float(margin)))

        b = self.behaviour
        if b.get("counter.table") and (b.get("counter.seed_fixes", False) or b.get("counter.reserve", False)):
            try:
                from bloonsim.decision.counters import (board_family, fix_price, next_calendar_round, resolve_fix,
                                                        towers_of_obs)

                gd = self._gd_()
                no_sell = self._sell_rush_only()
                rnd = next_calendar_round(int(obs.round))
                if rnd is not None:
                    fam = board_family(towers_of_obs(obs) or (), gd)
                    for row in sorted(self._counter_table().rows_for(fam, rnd), key=lambda r: (r.cost, r.label)):
                        acts = resolve_fix(row.label, belief, obs.player, gd, cash=cash)
                        if acts and no_sell and any(type(a).__name__ == "SellTower" for a in acts):
                            continue  # [dec-farm] a pre-emptive eco sale (sell_up) is no build option
                        if acts:
                            add(f"counter:{row.label}", tuple(acts), float(fix_price(belief, obs.player, acts, gd)),
                                True, float(getattr(row, "lives_lost_max", 0) or 0))
            except Exception as e:  # noqa: BLE001 - no table, no counter options
                self._note(f"tick {obs.tick}: margin counter builds: {type(e).__name__}: {e}")
        for c in self._defence_candidates(obs, belief):
            if c.kind != "plan":
                add(str(c.label), tuple(c.actions), float(c.cost), False)
        return out

    def _gate_check(self, obs: "Observation", opt: Any) -> Any:
        """[train-macro] The ``GATE`` verdict of a margin option (G4 plan §3.7): a ``VulnForker`` on the belief state
        with ``opt.actions`` bought at the fork point (no cash bonus), the last applied report's failing plans plus
        its ``gate_plans`` tightest held plans (most lives lost, earliest leak), each at its outcome's start offset,
        the report's armed set, ``gate_forks`` forks. ``ok`` iff the report is complete and every plan holds.
        Inline thinks only (a deferred player refuses: no fork on the decider thread). Cached per (option, report,
        our board) for the report's period; every verdict is an order line (``gate``)."""
        from bloonsim.decision.options import GateVerdict
        from bloonsim.decision.queries import Budget
        from bloonsim.decision.vulnfinder import shift_plan

        cfg = self.scfg
        rep = self._last_vuln_report

        def done(gv: GateVerdict) -> GateVerdict:
            self.orders.append(f"t{obs.tick} r{obs.round} gate {opt.key} {'ok' if gv.ok else 'refused'}: {gv.reason}"
                               + (f" ({gv.query_id}, {gv.forks} forks)" if gv.query_id else ""))
            return gv

        if self._deferred:
            return done(GateVerdict(False, "deferred think mode: the gate forks run inline only"))
        if self.reactions is None or not self.searching or not (cfg.defence and cfg.vuln_finder):
            return done(GateVerdict(False, "no vulnerability finder"))
        if rep is None:
            return done(GateVerdict(False, "no report yet"))
        if not rep.complete:
            return done(GateVerdict(False, f"the report at t{rep.tick} is incomplete"))
        key = (str(opt.key), int(rep.tick), self._obs_keys(obs)["my_towers"])
        hit = self._gate_cache.get(key)
        if hit is not None:
            return done(replace(hit, cached=True))
        belief = self._belief()
        why = self._native_refusal(belief)
        if why is not None:
            return done(GateVerdict(False, "the belief is refused natively"))

        def at_offset(v: Any) -> Any:
            o = v.outcome or v.base
            return shift_plan(v.plan, int(o.offset)) if o is not None and int(o.offset) else v.plan

        failing = [v for v in rep.failing if v.verdict != "error"]
        held = [v for v in rep.vulns if v.verdict == "held" and (v.outcome or v.base) is not None
                and v.plan.spacing != "seen"]
        held.sort(key=lambda v: (-int((v.outcome or v.base).lives_lost),
                                 (v.outcome or v.base).leak_tick if (v.outcome or v.base).leak_tick is not None
                                 else 1 << 60, -float(v.plan.cost), v.plan.key))
        plans = [at_offset(v) for v in failing + held[: max(0, int(cfg.gate_plans))]]
        period = max(1, int(self._dec_period))
        q = self._query("GATE", belief, dict(
            me=obs.player, report=rep, policy=self._think_policy(), actions=tuple(opt.actions), plans=plans,
            opp_cash=float(rep.opp_cash), sim_s=cfg.threat_sim_s, next_decision=int(obs.tick) + period, period=period,
            stamp_delay=int(cfg.react_stamp_ticks), strip_attacker=bool(cfg.strip_other), armed_from=int(obs.tick)),
            Budget(max(1, int(cfg.gate_forks)), None), tick=int(obs.tick), applies_at=int(obs.tick))
        ans = q.answer
        gv = GateVerdict(ok=bool(ans.ok and q.complete), reason=str(ans.reason),
                         query_id=q.query_id or f"gate@t{obs.tick}", forks=int(q.forks),
                         plans=tuple(str(p.key) for p in plans))
        self._gate_cache[key] = gv
        return done(gv)

    # ------------------------------------------------------------------ [dec-reactions] the enactor's results
    def enact_results(self, results: Sequence[Any]) -> None:
        """The live loop's hand-over (``live.loop.LivePlayer.decide``, before every act): the enactor's results
        (``live.enact.ActionResult``) since the previous act, possibly none. The first call marks the player live (the
        State-based rules of :class:`EnactMemory` apply from then on); the results are applied at the next act
        (:meth:`_enact_apply`). Never called by the harness."""
        self.enact.live = True
        self._enact_inbox.extend(results)

    def _enact_apply(self, obs: "Observation") -> None:
        """The results handed over since the last act into :attr:`enact`; a not-ok result releases its pending
        purchase (the step may choose its alternative at once); the ok placements the State does not show are
        failures; a failed upgrade of a tower the State no longer holds drops its steps."""
        m = self.enact
        if not m.live:
            return
        inbox, self._enact_inbox = self._enact_inbox, []
        tick = int(obs.tick)
        geom = getattr(self.knowledge, "geometry", None)
        if not m.footprints and geom is not None:
            m.footprints = dict(geom.footprints)  # [dec-placement-water] a ghost refusal's neighbourhood radius
        for r in inbox:
            m.record(r, tick)
            if r.status != "ok":
                if "burst cancelled" in str(r.reason or "")[:40]:
                    self._kill_burst_cancelled(obs, r)
                self._enact_release(r.action)
                # [E10 match 8] the scan's own purchase dropped / failed: not waited for any more (the scan searched
                # again at once; match 8 waited 800 ticks for a dropped Sub placement)
                self._scan_acts.discard(repr(r.action))
        for a in m.check_state(obs):
            self._enact_release(a)
        if m.upgrade_checks:
            ids = {t.id for t in self._my_towers(obs)}
            for tid, path, why in m.take_upgrade_checks():
                if tid in ids:
                    continue
                refs = [ref for ref, x in self._refs.items() if x == tid]
                for ref in refs:
                    self._dead_refs[ref] = True
                m.note(tick, f"UpgradeTower #{tid} path {path} failed ({why[:50]}) and tower {tid} is not in the State: "
                             f"its steps are dropped" + (f" (ref {','.join(refs)})" if refs else ""))
        self._enact_flush(obs)

    def _enact_release(self, action: Any) -> bool:
        """Drop the pending purchase of ``action`` (a not-ok result: nothing happened, or it did not take)."""
        for i, p in enumerate(self._pending):
            if p.action == action:
                del self._pending[i]
                if p.kind == "send" and p.queue_entry is not None and p.queue_entry in self._queue:
                    self._queue.remove(p.queue_entry)
                return True
        return False

    def _enact_flush(self, obs: "Observation") -> None:
        """The memory's new log lines into ``orders`` (the decision log's ``orders`` of this act)."""
        log = self.enact.log
        if len(log) > self._enact_logged:
            self.orders.extend(f"{x} (r{int(obs.round)})" for x in log[self._enact_logged:])
            self._enact_logged = len(log)

    def _ingest(self, obs: "Observation") -> None:
        """``ScriptedPlayer._ingest`` with, live only ([dec-reactions]): an engine result of the live enactor
        (``info["live"]``) taken once (the Observation's ``r.tick >= since_tick`` reports a result stamped with a
        newer frame's tick twice: E10 match 3 re-issued a placement while its first try was still in flight), and a
        placement whose result never came by the pending timeout and that the State does not show counted as a failed
        placement (:meth:`EnactMemory.place_failed`)."""
        m = self.enact
        if m.live:
            res = obs.action_results
            if res:
                keep = []
                for r in res:
                    info = r.info
                    if isinstance(info, dict) and "live" in info:
                        k = (int(r.seq), int(r.tick), repr(r.action))
                        if k in m.seen_results:
                            continue
                        m.seen_results.add(k)
                    keep.append(r)
                if len(keep) != len(res):
                    obs = replace(obs, action_results=tuple(keep))
            self._enact_stale(obs)
        track = getattr(self, "_place_track", None)
        if track is not None:
            for p in self._pending:
                if p.kind == "place" and p.step is not None and p.ref and p.ref not in track:
                    track[p.ref] = (int(p.step), p.action, int(p.tick))
        super()._ingest(obs)
        if track is not None:
            self._bind_placed(obs)

    def _bind_placed(self, obs: "Observation") -> None:
        """[dec-farm-2] A line place step whose tower ref did not resolve after its placement (E10 match 5: step 6's
        result never came, the pending timed out at 600 ticks, the spot match is 1 px and the State's farm stood
        elsewhere by a few px: the step reopened and placed a second farm at t22282) binds to the placed tower: an own
        tower of the step's type no ref names, first seen at or after the issue tick, the nearest to the issued spot
        (ties by id). Bound, the step is done and never reopens; a result carrying the tower id binds first (the
        scripted ``_on_result``). A placement that never shows within twice the pending timeout is forgotten."""
        from bloonsim.players.scripted import PENDING_TIMEOUT_TICKS

        track: dict[str, tuple[int, Any, int]] = self._place_track
        seen = self._tower_seen
        towers = tuple(obs.my_board.towers or ())
        for t in towers:
            seen.setdefault(int(t.id), int(obs.tick))
        if not track:
            return
        taken = set(self._refs.values())
        for ref, (step, a, tick) in list(track.items()):
            if ref in self._refs or self._dead_refs.get(ref):
                track.pop(ref, None)
                continue
            cands = [t for t in towers if t.type_name == a.tower and int(t.id) not in taken
                     and seen.get(int(t.id), -1) >= tick]
            if not cands:
                if not any(p.kind == "place" and p.ref == ref for p in self._pending) and \
                        int(obs.tick) - tick > 2 * PENDING_TIMEOUT_TICKS:
                    track.pop(ref, None)  # never appeared: the step may be tried again (the rule before)
                continue
            t = min(cands, key=lambda c: (math.hypot(c.x - a.x, c.y - a.y), c.id))
            self._refs[ref] = int(t.id)
            taken.add(int(t.id))
            self._step_done[step] = True
            track.pop(ref, None)
            self._note(f"tick {obs.tick}: step {step} bound {ref} to tower {t.id} ({a.tower}, "
                       f"{math.hypot(t.x - a.x, t.y - a.y):.1f} px from the issued spot)")

    def _enact_stale(self, obs: "Observation") -> None:
        from bloonsim.players.scripted import PENDING_TIMEOUT_TICKS

        now = int(obs.tick)
        towers = tuple(obs.my_board.towers or ())
        r = float(self.enact.k["spot_px"])
        for p in self._pending:
            a = p.action
            if not isinstance(a, PlaceTower) or now - p.tick <= PENDING_TIMEOUT_TICKS:
                continue
            if any(t.type_name == a.tower and math.hypot(t.x - a.x, t.y - a.y) <= r for t in towers):
                continue
            self.enact.place_failed(a, f"no result and not in the State {now - p.tick} ticks after it was issued",
                                    now, timeout=True)

    def _enact_guard(self, obs: "Observation", out: list[_Pending], skip_kind: str | None = None) -> list[_Pending]:
        """The backstop of every emission (reactions first, then the spend decision's purchases): an action blocked by
        the enactor's results (:meth:`_enact_block`) is not emitted (counted, logged once per key and cause); an
        emitted placement of another tower clears the substitute flags; an emitted game-rule refusal is re-armed."""
        m = self.enact
        keep: list[_Pending] = []
        for p in out:
            if skip_kind is not None and p.kind == skip_kind:
                keep.append(p)
                continue
            why = self._enact_block(obs, p.action)
            if why is not None:
                m.dropped(p.action, why, int(obs.tick))
                continue
            keep.append(p)
        for p in keep:
            a = p.action
            m.rule.pop(enact_key(a), None)  # its precondition held: re-issued (a new refusal records it again)
            if isinstance(a, PlaceTower) and m.substitute:
                m.substitute = {t for t in m.substitute if t == a.tower}
        return keep

    def _enact_block(self, obs: "Observation", a: Any) -> str | None:
        """Why ``a`` must not be emitted now (None: it may)."""
        m = self.enact
        if m.stopped:
            return f"stopped: {m.stopped[:60]}"
        kind = type(a).__name__
        if kind in m.unsupported:
            return "unsupported: refused as unsupported this match"
        key = enact_key(a)
        if m.is_blocked(key):
            return f"blocked: until decision {m.blocked[key]}"
        if isinstance(a, PlaceTower):
            if m.paused():
                return f"paused: placements paused until decision {m.paused_until}"
            if m.banned_now(a.tower):
                return f"unplaceable: until decision {m.banned[a.tower]}"
            if m.near_failed(a.tower, (a.x, a.y)):
                return "failed spot: a placement of it failed within spot_px"
        rule = m.rule.get(key)
        if rule is not None and not self._enact_rule_ok(obs, a, rule):
            return f"rule: {rule[0]} not cleared in the State yet"
        return None

    def _enact_rule_ok(self, obs: "Observation", a: Any, rule: tuple[str, int, int]) -> bool:
        """The precondition of a game-rule refusal holds in this State (a newer one than the refusal's): the cash for
        it, the set / modifier unlocked, the power ready with a use left, the tower still ours; any other rule: once
        ``rule_hold_decisions`` decisions passed."""
        rej, tick, dec = rule
        if int(obs.tick) <= int(tick):
            return False
        if rej in _RULE_CASH:
            cost = self._enact_cost(obs, a)
            return cost is None or float(obs.me.cash or 0.0) >= float(cost) - 1e-6
        if rej in _RULE_SEND:
            opt = next((o for o in obs.send_menu if o.bloonset == getattr(a, "bloonset", None)), None)
            if opt is None or not opt.unlocked:
                return False
            if rej == "modifier_locked":
                return (not getattr(a, "camo", False) or opt.camo_cost is not None) and \
                    (not getattr(a, "regrow", False) or opt.regrow_cost is not None)
            return True
        if rej in _RULE_POWER:
            pv = self._power_views(obs).get(getattr(a, "power", ""))
            return pv is not None and pv.uses_left > 0 and pv.ready_in <= 0.0
        if rej in _RULE_TOWER:
            tid = getattr(a, "tower_id", None)
            return tid is not None and any(t.id == tid for t in self._my_towers(obs))
        return self.enact.decision > int(dec) + int(self.enact.k["rule_hold_decisions"])

    def _enact_cost(self, obs: "Observation", a: Any) -> float | None:
        if isinstance(a, (PlaceTower, UpgradeTower)):
            return self._action_cost(obs, a, {t.id: t for t in self._my_towers(obs)})
        if type(a).__name__ == "SendBloons":
            opt = next((o for o in obs.send_menu if o.bloonset == a.bloonset), None)
            return None if opt is None else self._send_cost(opt, bool(a.camo), bool(a.regrow))[0]
        return None

    def _enact_patch_need(self, obs: "Observation") -> None:
        """The fix need's next part against the enactor's results: a placement of an unplaceable tower (or one to
        substitute) becomes the fix table's next tower that pops the most of the same bloons, a placement at a failed
        spot moves to the next-best spot, an upgrade that is blocked (or a placement nothing can replace) drops the
        need (the eco is not held for a purchase that cannot happen; the next threat think re-plans)."""
        need = self._need
        m = self.enact
        c = need.cand
        tick = int(obs.tick)
        if c.kind == "plan":
            for k in range(need.done, len(c.steps)):
                i = c.steps[k]
                if self._step_skipped[i] or self._step_is_done(i, obs):
                    continue
                s = self.cfg.build[i]
                if s.kind == "place" and m.place_blocked(s.tower):
                    self._enact_drop_need(obs, f"its step {i} places {s.tower} (unplaceable or placements paused)")
                elif s.kind == "upgrade":
                    tid = self._refs.get(s.ref)
                    if tid is not None and m.is_blocked(("UpgradeTower", (int(tid), int(s.path)))):
                        self._enact_drop_need(obs, f"its step {i} upgrades #{tid} path {s.path} (blocked)")
                return
            return
        acts = list(c.actions)
        cost = float(c.cost)
        changed: list[str] = []
        k_ = self.knowledge
        for k in range(need.done, len(acts)):
            a = acts[k]
            if isinstance(a, PlaceTower):
                t = a.tower
                if m.place_blocked(t) or self._enact_deferred(t):
                    new = None
                    if not m.paused():
                        for sub in self._substitutes(t):
                            spot = self._enact_spot(obs, sub)
                            if spot is not None:
                                new = PlaceTower(sub, spot[0], spot[1])
                                break
                    if new is None and m.place_blocked(t):
                        self._enact_drop_need(obs, f"{t} unplaceable or placements paused, no other tower for it")
                        return
                    if new is not None:
                        if k_ is not None:
                            cost += float(k_.place_cost(new.tower) or 0.0) - float(k_.place_cost(t) or 0.0)
                        acts[k] = new
                        changed.append(f"{t} -> {new.tower} at ({new.x:.0f},{new.y:.0f})")
                        continue
                if m.near_failed(t, (a.x, a.y)):
                    spot = self._enact_spot(obs, t)
                    if spot is None:
                        self._enact_drop_need(obs, f"no other spot for {t}")
                        return
                    acts[k] = PlaceTower(t, spot[0], spot[1])
                    changed.append(f"{t} moved to ({spot[0]:.0f},{spot[1]:.0f})")
            elif isinstance(a, UpgradeTower) and m.is_blocked(enact_key(a)):
                self._enact_drop_need(obs, f"its upgrade #{a.tower_id} path {a.path} is blocked")
                return
        if changed:
            need.cand = replace(c, actions=tuple(acts), cost=max(0.0, cost))
            m.note(tick, f"fix {c.label}: {'; '.join(changed)}")

    def _enact_drop_need(self, obs: "Observation", why: str) -> None:
        label = self._need.cand.label if self._need is not None else "?"
        self.enact.stats["fix_dropped"] += 1
        self.enact.note_once(("fix", label, why), int(obs.tick), f"fix {label} dropped: {why}")
        self._drop_need(obs, f"enact: {why}")

    def _enact_deferred(self, tower: str) -> bool:
        """``tower`` failed ``tower_substitute`` times and another loadout tower can take its next placement."""
        return tower in self.enact.substitute and bool(self._substitutes(tower))

    def _pop_set(self, tower: str) -> frozenset:
        """(bloon, camo) pairs ``tower`` pops at tier 0 (:func:`tower_damage` / :func:`pops`; cached per match)."""
        s = self._pop_sets.get(tower)
        if s is None:
            gd = self._gd_()
            d = tower_damage(gd, tower)
            s = frozenset((name, camo) for name, b in gd.bloons.items() for camo in (False, True) if pops(d, b, camo))
            self._pop_sets[tower] = s
        return s

    def _substitutes(self, tower: str) -> list[str]:
        """The loadout towers that may take a placement of ``tower`` (a defence tower): placeable now, not a manual-aim
        tower (``_new_tower_types``), not an economy tower, popping at least one bloon it pops; the most of its bloons
        first, then the cheaper."""
        m = self.enact
        econ = set(self.cfg.defence.economy_towers)
        if tower in econ:
            return []
        want = self._pop_set(tower)
        k = self.knowledge
        ranked = []
        lot = self._lottery()
        for sub in self._new_tower_types():
            if sub == tower or sub in econ or m.place_blocked(sub):
                continue
            if lot is not None and sub == lot.tower:
                continue  # [lottery] a line placement never goes to the fourth tower (the fixes only)
            cost = k.place_cost(sub) if k is not None else None
            if cost is None:
                continue
            shared = len(want & self._pop_set(sub)) if want else len(self._pop_set(sub))
            if shared > 0:
                ranked.append((-shared, float(cost), sub))
        return [s for _, _, s in sorted(ranked)]

    def _line_substitute(self, obs: "Observation", i: int) -> int | None:
        """The line's next place step after ``i`` whose tower may take the placement of step ``i``'s tower."""
        build = self.cfg.build
        t = build[i].tower
        subs = set(self._substitutes(t))
        if not subs:
            return None
        for j in range(i + 1, len(build)):
            s = build[j]
            if s.kind != "place" or s.tower == t or s.tower not in subs:
                continue
            if self._step_skipped[j] or self._step_is_done(j, obs):
                continue
            return j
        return None

    def _next_step(self, obs: "Observation") -> int | None:
        """``ScriptedPlayer._next_step`` with the enactor's results ([dec-reactions]; an empty memory: exactly the
        base): the place steps of an unplaceable tower (and every later step on their refs) are passed over while it
        is, a blocked upgrade is passed over, and a place step whose tower is to be substituted yields to the line's
        next place step of a tower that pops the same bloons."""
        m = self.enact
        if not m.active:
            return super()._next_step(obs)
        build = self.cfg.build
        held: set[str] = set()
        for i, s in enumerate(build):
            if self._step_skipped[i]:
                continue
            if self._step_is_done(i, obs):
                self._step_done[i] = True
                continue
            if s.ref in held:
                continue
            if s.kind == "place":
                if m.place_blocked(s.tower):
                    held.add(s.ref)
                    continue
                if self._enact_deferred(s.tower):
                    j = self._line_substitute(obs, i)
                    if j is not None:
                        return j
                return i
            if s.kind == "upgrade":
                tid = self._refs.get(s.ref)
                if tid is not None and m.is_blocked(("UpgradeTower", (int(tid), int(s.path)))):
                    continue
            return i
        return None

    def _buy_step(self, obs: "Observation", i: int, urgent: bool, budget: _Budget, out: list[_Pending]) -> None:
        """``ScriptedPlayer._buy_step`` with the enactor's results ([dec-reactions]): no placement of an unplaceable
        tower; a tower to substitute yields to the line's next place step of another tower, else to the fix table's
        (:meth:`_substitutes`) at its best spot (the pending keeps the step: it waits for that result)."""
        m = self.enact
        s = self.cfg.build[i]
        if m.active and s.kind == "place":
            if m.place_blocked(s.tower):
                return
            if self._enact_deferred(s.tower):
                j = self._line_substitute(obs, i)
                if j is not None:
                    super()._buy_step(obs, j, urgent, budget, out)
                    return
                if self._enact_substitute(obs, i, urgent, budget, out):
                    return
        super()._buy_step(obs, i, urgent, budget, out)

    def _enact_substitute(self, obs: "Observation", i: int, urgent: bool, budget: _Budget,
                          out: list[_Pending]) -> bool:
        s = self.cfg.build[i]
        k = self.knowledge
        for sub in self._substitutes(s.tower):
            cost = k.place_cost(sub) if k is not None else None
            if cost is None:
                continue
            cost += self.cfg.price_margin
            if cost > budget.free:
                if urgent:
                    budget.reserve += cost
                return True  # the substitute waits for its cash (no third try of the same tower meanwhile)
            spot = self._enact_spot(obs, sub)
            if spot is None:
                continue
            out.append(_Pending(PlaceTower(sub, spot[0], spot[1]), int(obs.tick), "place", cost=cost, step=i, ref=""))
            budget.spend(cost)
            self.enact.note(int(obs.tick), f"line step {i} ({s.tower}): {sub} placed instead at "
                                           f"({spot[0]:.0f},{spot[1]:.0f})")
            return True
        return False

    def _choose_spot(self, obs: "Observation", s: Any) -> Any:
        """``ScriptedPlayer._choose_spot`` with no candidate within ``spot_px`` of a failed placement of the tower
        ([dec-reactions]: such candidates are blacklisted in turn, so the next-best spot of the same policy comes)."""
        m = self.enact
        if not m.spots.get(s.tower):
            return super()._choose_spot(obs, s)
        black = self._blacklist.setdefault(s.tower, [])
        for _ in range(48):
            p = super()._choose_spot(obs, s)
            if p is None or not m.near_failed(s.tower, p):
                return p
            black.append((float(p[0]), float(p[1])))
        return None

    def _enact_spot(self, obs: "Observation", tower: str, occupied: Any = None) -> Any:
        """The best coverage spot of a new ``tower`` (``_defence_candidates`` step 3, the substitutes): the
        SpotPlanner's choice, away from the failed placements of the tower ([dec-reactions]). [E10 match 19] An eco
        tower takes the "farm" policy anchored on our last placed one of its type (the farms kept together)."""
        planner = self.planner
        if planner is None or self.knowledge is None:
            return None
        occ = self._occupied(obs) if occupied is None else occupied
        rng = self.knowledge.tower_range.get(tower, 0.0)
        pol, anchor = "coverage", None
        if tower in set(getattr(getattr(getattr(self, "cfg", None), "defence", None), "economy_towers", ()) or ()):
            same = [t for t in self._my_towers(obs) if t.type_name == tower]
            last = max(same, key=lambda t: int(t.id)) if same else None
            pol, anchor = "farm", (None if last is None else (float(last.x), float(last.y)))
        m = self.enact
        if not m.spots.get(tower):
            return planner.choose(tower, pol, rng, occ, self._blacklist.get(tower, []), anchor=anchor)
        black = self._blacklist.setdefault(tower, [])
        for _ in range(48):
            p = planner.choose(tower, pol, rng, occ, black, anchor=anchor)
            if p is None or not m.near_failed(tower, p):
                return p
            black.append((float(p[0]), float(p[1])))
        return None

    # ------------------------------------------------------------------ defence candidates
    def _new_tower_types(self) -> tuple[str, ...]:
        """The loadout towers a fix may place new (``_defence_candidates`` step 3; ``warm_up`` warms their tables):
        ``info.my_towers`` without a manual-aim tower (``loadouts.MANUAL_AIM_TOWERS``) that the line's towers
        (``cfg.towers``) leave out. [live-no-manual-aim-2] The live line drops one from ``cfg.towers``
        (``live.loop.LivePlayer.follow_loadout``, owner rule 2026-11-03); a harness player's ``cfg.towers`` are its
        loadout's picks, so its candidates are unchanged (only a lottery Dartling / Mortar, outside the picks, is
        left out there too)."""
        if self.info is None:
            return ()
        from bloonsim.decision.loadouts import MANUAL_AIM_TOWERS

        line = set(getattr(self.cfg, "towers", ()) or ())
        return tuple(t for t in self.info.my_towers if t not in MANUAL_AIM_TOWERS or t in line)

    # ------------------------------------------------------------------ the lottery (random fourth) tower
    def _lottery(self, obs: "Observation | None" = None) -> Any:
        """[lottery] The arena's random fourth tower and its treatment (behaviour block ``lottery``; pro.json, data
        docs/decision/LOADOUT_META_2026-11-05.md section 2), None when off or there is none: ``tower``
        (``vulnfinder.lottery_tower``: ``info.my_towers`` minus the line's ``cfg.towers``), ``allowed`` (in
        ``lottery.take``, not in ``lottery.skip``, not a manual-aim tower), ``stages`` (its pro path,
        ``lottery.paths``), ``share`` (``lottery.spend_share``), ``copies`` (``lottery.copies``: the most copies once
        the main defence stands at its line tier; one before) and ``spend`` (tower id -> (type, the most spent seen):
        the cumulative tower spend, sold towers kept). Cached per match; one ``lottery`` line at match start."""
        info = getattr(self, "info", None)
        if info is None:
            return None
        key = (id(info), tuple(getattr(self.cfg, "towers", ()) or ()))
        cached = getattr(self, "_lottery_cache", None)
        if cached is None or cached[0] != key:
            b = getattr(self, "behaviour", None)
            lot = None
            if b is not None and bool(b.get("lottery.on", False)):
                from types import SimpleNamespace

                from bloonsim.decision.loadouts import MANUAL_AIM_TOWERS
                from bloonsim.decision.vulnfinder import lottery_tower

                tower = lottery_tower(info.my_towers, getattr(self.cfg, "towers", ()),
                                      self.cfg.defence.economy_towers)
                if tower:
                    take = set(b.get("lottery.take", ()) or ())
                    skip = set(b.get("lottery.skip", ()) or ())
                    if tower in MANUAL_AIM_TOWERS:
                        why = "banned (manual aim, owner rule)"
                    elif tower in skip:
                        why = "skipped (lottery.skip: never placed)"
                    elif tower not in take:
                        why = "skipped (not in lottery.take)"
                    else:
                        why = ""
                    raw = b.get(f"lottery.paths.{tower}", None) or ()
                    stages = tuple((int(s[0]), int(s[1])) for s in raw)
                    lot = SimpleNamespace(tower=tower, allowed=not why, why=why, stages=stages,
                                          share=float(b.get("lottery.spend_share", 0.25)),
                                          copies=max(1, int(b.get("lottery.copies", 2))), spend={}, noted=False)
            cached = (key, lot)
            self._lottery_cache = cached
        lot = cached[1]
        if lot is not None and obs is not None and not lot.noted:
            from bloonsim.decision.actions import rule_note

            lot.noted = True
            if lot.allowed:
                path = " then ".join(f"{a}-{b}" for a, b in lot.stages) or "any"
                what = (f"fourth tower {lot.tower}: taken by the fixes only, one copy (a second once the main defence "
                        f"stands at its line tier, at most {lot.copies}), spend < {lot.share:.0%} of the tower spend "
                        f"while the line is open, tiers {path}")
            else:
                what = f"fourth tower {lot.tower}: {lot.why}, never a candidate"
            rule_note(self, obs, "lottery", what)
            self._note(f"tick {int(obs.tick)}: lottery: {what}")
        return lot

    def _lottery_main_done(self) -> bool:
        """[lottery] The line's main defence tower (the non-eco ref with the most upgrade steps, the earlier placed
        on a tie) has its place step and every upgrade step done or skipped (no such ref: True)."""
        econ = set(self.cfg.defence.economy_towers)
        first: dict[str, int] = {}
        ups: dict[str, list[int]] = {}
        for i, s in enumerate(self.cfg.build):
            if s.kind == "place" and s.tower not in econ:
                first.setdefault(s.ref, i)
                ups.setdefault(s.ref, [])
            elif s.kind == "upgrade" and s.ref in ups:
                ups[s.ref].append(i)
        if not ups:
            return True
        main = max(ups, key=lambda r: (len(ups[r]), -first[r]))
        return all(self._step_done[i] or self._step_skipped[i] for i in [first[main]] + ups[main])

    def _lottery_line_open(self) -> bool:
        """[lottery] A line step is neither done nor skipped (the budget applies while one is)."""
        return any(not (d or k) for d, k in zip(self._step_done, self._step_skipped))

    @staticmethod
    def _lottery_second_copy(actions: Sequence[Any], towers: Any, tower: str, copies: int) -> bool:
        """[lottery] ``actions`` place a copy of ``tower`` while another stands (a sale of one frees it) or upgrade
        a standing copy that is not the first (the lowest id)."""
        ids = sorted(int(t.id) for t in towers.values()
                     if getattr(t, "kind", "tower") == "tower" and t.type_name == tower)
        n = int(copies)
        for a in actions:
            name = type(a).__name__
            if name == "SellTower" and int(a.tower_id) in ids:
                n -= 1
            elif name == "PlaceTower" and a.tower == tower:
                n += 1
                if n > 1:
                    return True
            elif name == "UpgradeTower" and ids and int(a.tower_id) in ids[1:]:
                return True
        return False

    def _lottery_filter(self, obs: "Observation", belief: Any, cands: Sequence[Any]) -> list[Any]:
        """[lottery] The fix table without the candidates the lottery rule refuses (:meth:`_lottery`;
        ``vulnfinder.lottery_check``): a placement of a skipped type, a copy past the cap (one while the main defence
        is below its line tier, ``lottery.copies`` after), a tier outside its pro path, or, while line steps are
        open, a purchase that takes its cumulative spend over ``lottery.spend_share`` of our tower spend (one
        ``lottery.budget`` line per round). No lottery tower: ``cands`` as they are."""
        lot = self._lottery(obs)
        if lot is None or not cands:
            return list(cands)
        from bloonsim.decision.actions import rule_note
        from bloonsim.decision.vulnfinder import lottery_check

        gd = self._gd_()
        try:
            towers = belief.sides[obs.player].towers
        except (AttributeError, IndexError, KeyError):
            return list(cands)
        for t in towers.values():
            if getattr(t, "kind", "tower") == "tower":
                prev = lot.spend.get(int(t.id))
                lot.spend[int(t.id)] = (t.type_name, max(float(t.total_spent), prev[1] if prev else 0.0))
        total = sum(v for _t, v in lot.spend.values())
        mine = sum(v for typ, v in lot.spend.values() if typ == lot.tower)
        copies = sum(1 for t in towers.values() if getattr(t, "kind", "tower") == "tower" and t.type_name == lot.tower)
        cap = lot.copies if self._lottery_main_done() else 1
        line_open = self._lottery_line_open()
        keep: list[Any] = []
        for c in cands:
            why, spend = lottery_check(c.actions, towers, gd, lot.tower, allowed=lot.allowed, copies=copies,
                                       copies_max=cap, stages=lot.stages)
            if why == "copies":
                rule_note(self, obs, "lottery.copies", f"{c.label} dropped: {copies} {lot.tower} standing, at most "
                          f"{cap} {'(the main defence is at its line tier)' if cap > 1 else 'until the main defence stands at its line tier'}",
                          per_round=True)
            elif why == "path":
                rule_note(self, obs, "lottery.path", f"{c.label} dropped: off the pro path "
                          f"{' then '.join(f'{a}-{b}' for a, b in lot.stages)} of {lot.tower}", per_round=True)
            elif not why and spend > 0 and line_open and lot.share > 0:
                after = total + max(float(c.cost), spend)
                share = (mine + spend) / max(1.0, after)
                if share > lot.share:
                    # the cap binds a second copy only (its placement or its tiers): the first copy, the fixes' pick,
                    # and its tiers along the pro path are the winning pattern (one upgraded copy, median tier 6)
                    second = self._lottery_second_copy(c.actions, towers, lot.tower, copies)
                    if second:
                        why = "budget"
                        rule_note(self, obs, "lottery.budget", f"{c.label} dropped (second copy): {lot.tower} spend "
                                  f"${mine:.0f} + ${spend:.0f} = {share:.0%} of ${after:.0f} tower spend > "
                                  f"{lot.share:.0%} while the line is open", per_round=True)
                    else:
                        rule_note(self, obs, "lottery.budget", f"{c.label} allowed (first copy or its pro-path "
                                  f"tiers, exempt): {lot.tower} spend ${mine:.0f} + ${spend:.0f} = {share:.0%} of "
                                  f"${after:.0f} tower spend", per_round=True)
            if why:
                continue
            keep.append(c)
        return keep

    def _defence_candidates(self, obs: "Observation", belief: Any, *, cap: float | None = None,
                            limit: int | None = None) -> list["DefenceCandidate"]:
        """The fix table's candidates (the line's next defence steps, one upgrade of a defence tower, a new tower).
        ``cap``: the dearest candidate (default the cash plus ``fix_cash_payouts`` payouts); ``limit``: how many are
        kept (default ``fix_candidates``). [dec-defence] The field survival scan passes the cash it may spend now and
        its own, larger limit (its table must reach the dear upgrade that holds: E10 match 4, the Ace's 2/3 at $3,300
        was the eighth cheapest of the table)."""
        from bloonsim.analysis.eco import step_cost
        from bloonsim.decision.reactions import upgrades_native
        from bloonsim.decision.search import DefenceCandidate

        gd = self._gd_()
        me = obs.player
        cfg = self.scfg
        econ = set(self.cfg.defence.economy_towers)
        cash = float(obs.me.cash or 0.0)
        if cap is None:
            cap = cash + cfg.fix_cash_payouts * float(obs.me.income or 0.0)
        out: list[DefenceCandidate] = []
        seen: set[tuple] = set()

        def add(actions: tuple, label: str, kind: str = "extra", steps: tuple = ()) -> None:
            key = tuple(repr(a) for a in actions)
            if not actions or key in seen:
                return
            try:
                cost = step_cost(belief, me, actions, gd)
            except Exception:  # noqa: BLE001 - e.g. a tower that no longer exists
                return
            if cost > cap:
                return
            if not upgrades_native(belief, gd, me, actions):
                return  # [dec-native-guard] an upgrade into a tier the C++ engine refuses: no fork could run it
            seen.add(key)
            out.append(DefenceCandidate(actions=actions, cost=cost, label=label, kind=kind, steps=steps))

        # [dec-reactions] the enactor's results (live only): no unplaceable tower, no tower to substitute, no blocked
        # upgrade, no failed spot (empty memory: everything as before)
        m = self.enact if self.enact.active else None
        # 1. the base plan's next defence steps (prefixes)
        acts: list = []
        steps: list[int] = []
        placed_here: set[str] = set()
        for i, s in enumerate(self.cfg.build):
            if len(steps) >= cfg.fix_max_plan_steps:
                break
            if self._step_skipped[i] or self._step_done[i] or self._step_is_done(i, obs):
                continue
            if s.kind == "place":
                if s.tower in econ:
                    continue
                if m is not None and (m.place_blocked(s.tower) or self._enact_deferred(s.tower)):
                    break
                spot = self._choose_spot(obs, s)
                if spot is None:
                    break
                acts.append(PlaceTower(s.tower, spot[0], spot[1]))
                placed_here.add(s.ref)
            elif s.kind == "upgrade":
                if self._ref_tower_type(s.ref) in econ:
                    continue
                if s.ref in placed_here:
                    break
                tv = self._tower_view(obs, s.ref)
                if tv is None:
                    break
                if m is not None and m.is_blocked(("UpgradeTower", (int(tv.id), int(s.path)))):
                    break
                acts.append(UpgradeTower(tv.id, s.path))
            else:
                continue
            steps.append(i)
            add(tuple(acts), "plan:" + "+".join(str(j) for j in steps), "plan", tuple(steps))
        # 2. one upgrade of an existing defence tower
        for t in self._my_towers(obs):
            if t.kind != "tower" or t.type_name in econ:
                continue
            tdef = gd.towers.get(t.type_name)
            if tdef is None or not tdef.legal_combos:
                continue
            for path in (0, 1):
                tiers = [t.p1, t.p2]
                tiers[path] += 1
                if tiers[path] > len(tdef.upgrade_prices[path]) or (tiers[0], tiers[1]) not in tdef.legal_combos:
                    continue
                if m is not None and m.is_blocked(("UpgradeTower", (int(t.id), path))):
                    continue
                add((UpgradeTower(t.id, path),), f"up:{t.type_name[:6]}#{t.id}.{path}->{tiers[0]}{tiers[1]}")
        # 3. a new defence tower at the best coverage spot
        if self.planner is not None and self.knowledge is not None:
            occupied = self._occupied(obs)
            for tower in self._new_tower_types():
                if tower in econ:
                    continue
                if m is not None and (m.place_blocked(tower) or self._enact_deferred(tower)):
                    continue  # the fix table's next tower takes its place
                spot = self._enact_spot(obs, tower, occupied)
                if spot is not None:
                    add((PlaceTower(tower, spot[0], spot[1]),), f"new:{tower[:8]}")
        out = self._lottery_filter(obs, belief, out)  # [lottery] one copy, its pro path, its budget, the type gate
        out = self.behaviour.hooks.fix_rank(out)  # default: (cost, label)
        plan = [c for c in out if c.kind == "plan"]
        extra = [c for c in out if c.kind != "plan"]
        keep = plan[: cfg.fix_max_plan_steps] + extra
        return keep[: max(1, cfg.fix_candidates if limit is None else int(limit))]

    # ------------------------------------------------------------------ checkpoints (B2, flag checkpoint_reserve)
    def _checkpoint_plan(self, obs: "Observation", belief: Any) -> Any:
        """The base plan's next defence steps (one action each, in plan order) for the checkpoint evaluation."""
        from bloonsim.analysis.eco import step_cost
        from bloonsim.decision.checkpoints import BotPlan, PlanStep

        gd = self._gd_()
        econ = set(self.cfg.defence.economy_towers)
        out: list[Any] = []
        acts: list[Any] = []
        placed: set[str] = set()
        prev = 0.0
        for i, s in enumerate(self.cfg.build):
            if len(out) >= self.scfg.checkpoint_plan_steps:
                break
            if self._step_skipped[i] or self._step_done[i] or self._step_is_done(i, obs):
                continue
            if s.kind == "place" and s.tower not in econ:
                spot = self._choose_spot(obs, s)
                if spot is None:
                    break
                a: Any = PlaceTower(s.tower, spot[0], spot[1])
                placed.add(s.ref)
            elif s.kind == "upgrade" and self._ref_tower_type(s.ref) not in econ:
                tv = None if s.ref in placed else self._tower_view(obs, s.ref)
                if tv is None:
                    break  # upgrades of a tower placed in this plan have no id in the fork
                a = UpgradeTower(tv.id, s.path)
            else:
                continue
            acts.append(a)
            try:
                cost = step_cost(belief, obs.player, tuple(acts), gd)
            except Exception:  # noqa: BLE001
                break
            out.append(PlanStep(label=f"plan:{i}", cost=cost - prev, actions=(a,), steps=(i,)))
            prev = cost
        return BotPlan(cash=float(obs.me.cash or 0.0), income=float(obs.me.income or 0.0), steps=tuple(out),
                       lives=int(obs.me.lives or 0))

    def _checkpoint_think(self, obs: "Observation") -> None:
        """Every ``checkpoint_period_s``: the checkpoint schedule on the belief state (forks). A checkpoint our
        board does not hold turns its plan steps into a fix need with the checkpoint's deadline (R(t) keeps that
        cash from eco until then)."""
        from bloonsim.decision.search import DefenceCandidate

        cfg = self.scfg
        if obs.tick >= self._next_cp and obs.round >= cfg.threat_from_round:
            self._next_cp = obs.tick + int(round(cfg.checkpoint_period_s / self._dt()))
            belief = self._belief()
            self._cp_plan = self._checkpoint_plan(obs, belief)
            judge = None
            if cfg.vuln_finder and self.reactions is not None and self.searching:
                # B9: the finder's verdict with the full reaction set (only when the policy reacts live):
                # ``vulnfinder.checkpoint_judge`` built inside the CHECKPOINT query on the finders' executor
                from bloonsim.decision.bounds import boost_mode, vuln_tolerance

                judge = dict(belief=self.model,
                             max_forks=max(1, int(round(cfg.checkpoint_vuln_forks * self._offset_budget()))),
                             tolerance_frac=cfg.vuln_tolerance_frac,
                             sim_s=cfg.threat_sim_s, period=max(1, int(self._dec_period)),
                             spacing_options=cfg.vuln_spacings,
                             default_armed=tuple(k for k in cfg.react_default.split(",") if k),
                             tolerance_fn=lambda rnd, lives: vuln_tolerance(cfg, rnd, lives),
                             boost=boost_mode(cfg), start_offsets=cfg.threat_start_offsets)
            self._checkpoints = self._query("CHECKPOINT", belief, dict(
                me=obs.player, policy=self.reactions, model=self.model, plan=self._cp_plan, judge=judge,
                cp_executor=self._executor, horizon_rounds=cfg.checkpoint_horizon_rounds,
                next_round_in=obs.next_round_in, evaluate=True, max_checkpoints=cfg.checkpoint_max,
                tolerance_frac=cfg.threat_tolerance_frac, sim_s=cfg.threat_sim_s, cash_model=self._cash_model()),
                tick=obs.tick, applies_at=obs.tick).answer
            for cp in self._checkpoints:
                if cp.held is False:
                    self.orders.append(f"t{obs.tick} r{obs.round} checkpoint r{cp.round} "
                                       f"{cp.rush.key if cp.rush else '-'} opp${cp.opp_cash_hi:.0f} needs {cp.needs} "
                                       f"reserve ${cp.reserve:.0f}")
        if self._need is not None or self._cp_plan is None:
            return
        for k, cp in enumerate(self._checkpoints):
            if cp.held is not False or not cp.needs or cp.reserve <= 0:
                continue
            steps = tuple(j for s in self._cp_plan.steps[:cp.needs] for j in s.steps)
            if not steps:
                continue
            cand = DefenceCandidate(actions=(), cost=cp.reserve, label=f"checkpoint:r{cp.round}", kind="plan",
                                    steps=steps)
            # the latest safe moment: the checkpoint's deadline (the scripted base buys it at once, the rule before)
            by = int(obs.tick) if self.need_at_once or cp.buy_by_tick is None else int(cp.buy_by_tick)
            self._set_need(obs, cand, by, "checkpoint", (cp.rush.key,) if cp.rush else ())
            self._checkpoints[k] = replace(cp, reserve=0.0)  # the need reserves its own cost
            break

    def _checkpoint_reserve(self, obs: "Observation") -> float:
        from bloonsim.decision.checkpoints import reserve_at

        if not self._checkpoints:
            return 0.0
        return reserve_at(self._checkpoints, obs.tick, float(obs.me.income or 0.0),
                          getattr(self.model, "payouts", ()), cash_model=self._cash_model())

    def _cash_model(self) -> Any:
        """The opponent cash model of ``SearchConfig.cash_bound`` for the checkpoint schedule (None = the upper
        bound: "worst_case", or the old ledger model without an interval)."""
        from bloonsim.decision.belief import OpponentBelief
        from bloonsim.decision.bounds import model_for

        if self.scfg.cash_bound == "worst_case" or not isinstance(self.model, OpponentBelief):
            return None
        view = getattr(self.model, "type_view", None)
        if view is not None:  # [train-optype-hooks] optype.bounds: the checkpoints' projection ahead is typed
            from bloonsim.decision.bounds import TypedCashModel

            return TypedCashModel(model_for(self.scfg.cash_bound), view)
        return model_for(self.scfg.cash_bound)

    # ------------------------------------------------------------------ the opponent-type posterior
    def _optype_update(self, obs: "Observation") -> dict[str, Any]:
        """[train-optype-hooks] One posterior update (``optype.type_features`` of the belief and ``obs`` with the
        tracker; plan §3.5), once per threat think from :meth:`_prep_threat`; with ``optype.bounds`` the belief's
        ``type_view`` (what ``bounds.live_estimate`` and :meth:`_cash_model` read). Returns the threat LATTICE
        query's extra parameters: ``{"prior": <typed PlanPrior>}`` with ``optype.order``, else {} (today's
        query). Off (no posterior): {} and nothing changes."""
        post = self.optype
        if post is None or self.model is None:
            return {}
        from bloonsim.decision.optype import type_features

        post.update(type_features(self.model, obs, obs.player, gd=self._gd_(), tracker=self._optype_tracker))
        hooks = self.behaviour.hooks
        view = hooks.optype_view(post)
        if view is not None:
            self.model.type_view = view
        tp = hooks.typed_prior(post)
        return {"prior": tp} if tp is not None else {}

    def _optype_compute(self) -> tuple[str | None, dict[str, float]]:
        """[train-optype-hooks] ``(type, overrides)`` of ``optype.compute`` for the current posterior: the top
        type's entry when it holds ``>= optype.act_floor`` (``optype_hooks.compute_overrides``), else (None, {})."""
        post = self.optype
        if post is None:
            return None, {}
        table = self.behaviour.hooks.optype_compute_table()
        if not table:
            return None, {}
        from bloonsim.decision.optype_hooks import compute_overrides

        return compute_overrides(table, post.p, float(self.behaviour.get("optype.act_floor", 0.6)))

    def _kill_period_s(self) -> float:
        """``kill_period_s``, times ``optype.compute``'s ``kill_period_s_mult`` above the act floor (more often)."""
        if self._kill_scan_on():  # [dec-rush] the always-on scan: due on every decision while none is in flight
            return 0.0
        _, over = self._optype_compute()
        m = over.get("kill_period_s_mult")
        return float(self.scfg.kill_period_s) * float(m) if m else self.scfg.kill_period_s

    def _optype_record(self) -> dict[str, Any] | None:
        """The decision record's ``optype`` group (``DecisionRecord.optype``; None when off): the posterior row
        (``p``, ``type``, ``updates``, ``alpha``, ``model_hash``), the plausible types under ``optype.floor``, the
        consumers on, the compute overrides above ``optype.act_floor``, the latest typed kill grant and, with
        ``optype.bounds``, the live estimate typed vs untyped (the stop rule's "changes no decision" check)."""
        post = self.optype
        if post is None:
            return None
        from bloonsim.decision.optype_hooks import view_of

        hooks = self.behaviour.hooks
        row = dict(post.row())
        row["floor_types"] = list(view_of(post, hooks.optype_floor()).plausible())
        row["consumers"] = {k: hooks.optype_on(k) for k in ("bounds", "order", "features")}
        ctype, over = self._optype_compute()
        row["overrides"] = {"type": ctype, **over} if over else {}
        row["kill_grant"] = dict(self._optype_grant) if self._optype_grant is not None else None
        cash = None
        m = self.model
        if row["consumers"]["bounds"] and m is not None and getattr(m, "type_view", None) is not None:
            from bloonsim.decision.bounds import live_estimate, model_for

            e = live_estimate(m, self.scfg)
            if e is not None:
                u = model_for(self.scfg.cash_bound).estimate(m)
                cash = {"typed": round(float(e.cash), 2), "untyped": round(float(u.cash), 2), "type": e.type,
                        "regime": e.regime}
        row["cash"] = cash
        return row

    # ------------------------------------------------------------------ reporting
    def report(self) -> dict[str, Any]:
        th = self.thinks
        by: dict[str, Any] = {}
        for kind in ("threat", "kill", "curve"):
            xs = [t for t in th if t.kind == kind]
            if not xs:
                continue
            by[kind] = {"n": len(xs), "forks": sum(t.forks for t in xs),
                        "mean_forks": round(sum(t.forks for t in xs) / len(xs), 2),
                        "mean_ticks": round(sum(t.ticks for t in xs) / len(xs), 1),
                        "max_fork_ticks": max(t.max_fork_ticks for t in xs),
                        "wall_mean_s": round(sum(t.wall_s for t in xs) / len(xs), 3),
                        "wall_max_s": round(max(t.wall_s for t in xs), 3),
                        "cash_regimes": dict(sorted(Counter(
                            ":".join(x for x in t.cash_regime.split(":") if not x.isdigit()) or "-"
                            for t in xs).items()))}
        aw = sorted(self.act_wall)
        if aw:
            by["act"] = {"n": len(aw), "p50_s": round(aw[len(aw) // 2], 4),
                         "p95_s": round(aw[int(len(aw) * 0.95)], 4), "max_s": round(aw[-1], 3)}
        if self.queries:  # wall per query kind (decision/queries.py; reporting only)
            qs: dict[str, list[float]] = {}
            for q in self.queries:
                qs.setdefault(q["kind"], []).append(float(q["wall_ms"]))
            by["queries"] = {k: {"n": len(v), "p50_ms": round(sorted(v)[len(v) // 2], 2),
                                 "p95_ms": round(sorted(v)[int(len(v) * 0.95)], 2),
                                 "forks": sum(x["forks"] for x in self.queries if x["kind"] == k),
                                 "incomplete": sum(1 for x in self.queries if x["kind"] == k and not x["complete"]),
                                 "deadline": sum(1 for x in self.queries if x["kind"] == k
                                                 and x["stopped_by_deadline"])}
                             for k, v in sorted(qs.items())}
        if self.think_unsupported or self.think_soft_errors:
            # [dec-native-guard] thinks refused natively before any fork / lost to a fork's refused spec, by kind
            by["unsupported"] = {"n": sum(self.think_unsupported.values()),
                                 "by_kind": dict(sorted(self.think_unsupported.items())),
                                 "soft_errors": sum(self.think_soft_errors.values()),
                                 "soft_by_kind": dict(sorted(self.think_soft_errors.items())),
                                 "reasons": sorted({r for _w, r in self._native_logged})[:20]}
        if self.rush_events:
            by["rush"] = {"events": len(self.rush_events),
                          "reacted": sum(1 for r in self.rush_events if r.get("reaction_tick") is not None),
                          "counter_rushes": sum(1 for r in self.rush_events if r.get("counter_tick") is not None)}
        out = {"thinks": by, "orders": self.orders[:60], "n_orders": len(self.orders),
               # the opponent cash model's regime per think (tick, kind, regime) for the diagnosis tooling
               "cash_regimes": [(t.tick, t.kind, t.cash_regime) for t in th if t.cash_regime][:400],
               "model": self.model.error_summary() if self.model is not None else {},
               "rejects": dict(self.stats.get("rejects", {})),
               # early defence rule / counter-rush race / spend decision counts (holds, fixes, kill curve)
               "spend": dict(self.spend_stats),
               "kill_curve": [c for c in self.kill_curve if c.get("kill")][:40]}
        if self.line_planner is not None:
            out["plan"] = self.line_planner.changes[:60]
        if self.line_rushes:  # [proline] the line's scheduled rushes (absent for every other player)
            out["line_rushes"] = {"rushes": len(self._rushes), "sends": int(self.line_rush_sends),
                                  "fired": sum(1 for st in self._rush_state if st.fired_at is not None),
                                  "missed": sum(1 for st in self._rush_state
                                                if st.phase == "done" and st.fired_at is None)}
            eco = [i for i, r in enumerate(self._rushes) if r.name.startswith(LINE_ECO_PREFIX)]
            if eco:  # [proline-eco] the scheduled eco sends among them (absent for a line without any)
                sts = [self._rush_state[i] for i in eco]
                out["line_rushes"]["eco"] = {
                    "entries": len(eco), "scheduled": sum(sum(s.count for s in self._rushes[i].sends) for i in eco),
                    "sent": sum(sum(s.count for s in self._rushes[i].sends) - sum(max(0, n) for n in st.remaining)
                                for i, st in zip(eco, sts)),
                    "missed": sum(1 for st in sts if st.phase == "done" and st.fired_at is None),
                    "skipped": sum(1 for st in sts if st.fired_at is not None and any(n > 0 for n in st.remaining))}
        return out


class ScriptedBasePlayer(SearchPlayer):
    """A :class:`SearchPlayer` whose purchases follow its base script's order: the scripted power reflexes (unless a
    bound vulnerability finder's reaction policy replaces them), the reactive-defence alert, a fix need bought at
    once, a kill order in progress, the build order, eco (``ScriptedPlayer._eco``: paused by the alert) above R(t)
    and a pending kill's reserve. The players whose defence *is* the base script keep exactly their behaviour
    before the spend decision: the best-response rusher (``eval.players.BestResponsePlayer``) and the planner's
    line under evaluation (``planner.line_player``). Not the decision player (no fix deadline, no kill curve hold)."""

    name = "scripted-base"
    need_at_once = True
    rung_spend = True  # opponent script only: its own spend path below, never the planner

    def _spend(self, obs: "Observation", react: Sequence[Any], react_costs: Sequence[float]) -> list[_Pending]:
        budget = _Budget(float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending))
        out: list[_Pending] = []
        self._decision_out = out
        if self.line_rushes and self._rushes:  # [proline] the line's scheduled rushes (the script's own)
            self._line_rush(obs, budget, out, react_costs)
        act = Actuation(self, budget, out)
        self._update_alert(obs)
        responding = False
        if self.reactions is not None and self.searching:
            ra = ReactionAction.of(react, react_costs)
            if ra is not None:
                act.emit(obs, ra)
            responding = self.reactions.responding_at(obs.tick)
        else:
            self._powers(obs, out)
        defending = self._buy_need(obs, act) or responding  # survival first
        holding = self._kill_orders(obs, act)
        if not holding:
            if not defending:
                self._build(obs, budget, out)
            if not defending and obs.tick > self._danger_until:
                if self.scfg.checkpoint_reserve:
                    budget.reserve += self._checkpoint_reserve(obs)
                budget.reserve += self._kill_pending_reserve(obs)
                self._eco(obs, budget, out)
        self._bananas(obs, out)
        return out
