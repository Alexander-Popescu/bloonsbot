"""W8: the transactional enactor (PLAN §3F, SPEC §2.6).

A decision's actions become one :class:`Transaction`: ordered :class:`Step` s, each with its input, the gap before
it (commit to commit: the burst's schedule for sends, ``RushPlan.burst()``; the pro executor table's median of the
pair otherwise, ``rush/human_timing.json`` key ``executor``), a deadline (ticks from the decision tick: the
step's offset + the p95 of its gap kind + 60; a step submitted after its offset: that window from its submit; a
step other than a send has none before its submit, it waits for the step before it) and a verify predicate on the
memory feed (:func:`verify_predicate`).

:class:`Runner` holds one active transaction (a new one queues behind it) and

* submits its steps in order through the enactor, **always with** ``gap_s`` (a decision-paced order: the executor
  never supersedes it, never re-plans it and never drops it as stale, ``screen/actuator.py`` module docstring), at
  most ``window`` steps in flight (submitted, not final), a step not before its offset tick; only sends go out
  together: any other step waits until the steps before it are final, and a send waits behind any other step;
* verifies each step from the feed (:meth:`Runner.on_frame`: the predicate against the Observation the step was
  submitted on) or from the enactor's own ``ok`` result, whichever comes first; a ``failed`` / ``refused`` /
  ``dropped`` result or a missed deadline makes the step ``failed``. [send-verify] A send is verified by the enactor
  only (its wave anchored to its own click, ``live.actuate.SendLedger``; a rise of the set's count on his queue may
  be another send's wave), and a send in flight waits for that verdict past its deadline (up to
  :data:`SEND_RESULT_GRACE_TICKS`). Every step ends gone out (``StepResult.sent``: ok, or a non-send whose input was
  sent) or not run: never submitted, refused / dropped by the enactor, or a send the enactor did not verify (it
  bought nothing: ``tools/probe_send_verify.py``) -- the not-run ones are reported (below);
* [send-queue] never clicks a send into a full queue: a send step whose newest frame shows his queue of our sends
  (plus our sends in flight) at :data:`SEND_QUEUE_LIMIT` waits for room, re-checked on every frame; no room by its
  deadline + :data:`SEND_RESULT_GRACE_TICKS`: failed ``send queue full``, not run (reported, no click, no strike);
  unknown queue (no ``incoming_sends``): clicked as before;
* never re-issues a step and never reorders: after a failed step that is not a send the rest of the transaction is
  cancelled (its later steps were planned on that step's effect); a failed send does not stop the other sends;
* :meth:`Runner.cancel` (``tx: cancel <id> <reason>`` in :attr:`Runner.notes`): the steps in flight finish, the
  unsubmitted ones never go out (``cancelled``);
* a transaction that ends with no step sent (cancelled, failed before submit, refused, sends not verified) is
  reported with its token (``Runner.on_unsent``, ``tx: unsent ...``): the live loop makes the player forget that
  decision; one that ran only part, its steps that did not run (``Runner.on_partial``: the player's ``not_run``).

The live loop (``live/loop.py`` ``LiveLoop._decide``) hands every decision's paced actions to its Runner; it starts a
decision's transaction only while the Runner is idle (a running transaction is never re-issued or superseded by the
next decision; only an explicit cancel with a reason ends it early), and keeps ``_issue`` for collects and aims.
"""

from __future__ import annotations

import collections
import inspect
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Sequence

if TYPE_CHECKING:
    from bloonsim.search.candidates import Candidate
    from bloonsim.search.root import Decision

VERIFY_KINDS = ("tower_placed", "tier", "sold", "targeting", "send_queued", "power_used", "ability_used",
                "withdrawn", "none")
#: action class -> verify kind
VERIFY_OF: dict[str, str] = {"PlaceTower": "tower_placed", "UpgradeTower": "tier", "SellTower": "sold",
                             "SetTargeting": "targeting", "SendBloons": "send_queued", "ActivatePower": "power_used",
                             "UseAbility": "ability_used", "WithdrawBank": "withdrawn"}
#: kinds the loop never puts in a transaction (``LiveLoop._issue`` keeps them: collects, the hand aim)
UNPACED_KINDS = frozenset({"CollectAt", "AimAt", "SetAimPoint", "AimMortar"})
#: SPEC §2.6: a step's deadline = offset + the p95 of its gap kind + this many ticks
DEADLINE_SLACK_TICKS = 60
#: the place-verify radius (px, side-local)
PLACE_RADIUS = 3.0
#: final step statuses
FINAL = ("ok", "failed", "cancelled")
#: [send-verify] a send in flight past its deadline waits this many more ticks for the enactor's verdict (its
#: anchored wave check: ``live.actuate.SendLedger``, bound ``SEND_VERIFY_BOUND_S`` + the feed's publish slack)
#: before it is called unverified (not run): a send is never counted as sent, nor reported not run, on a guess
#: (``SEND_VERIFY_BOUND_S`` 10 s + 2 s publish slack, at 60 ticks a second)
SEND_RESULT_GRACE_TICKS = 720
#: [send-queue] his queue of our sends holds at most this many waves (``constants.SEND_QUEUE_SIZE``, CGameRules+0x3a4,
#: ``IsBloonSendQueueFull``): a click into a full queue buys nothing (tools/probe_send_verify.py: 71 of the 98 live
#: send verification failures). A send step waits for room; none by its deadline + the grace: not run, this reason
SEND_QUEUE_LIMIT = 5
SEND_QUEUE_FULL_REASON = "send queue full"


@dataclass(frozen=True)
class Step:
    action: Any
    offset_ticks: int
    deadline_ticks: int
    verify: str
    gap_s: float | None = None  # the gap from the previous step's commit (RushPlan.burst for sends; executor tables)
    tower_key: tuple[str, float, float] | int | None = None  # what the verify predicate looks for

    @property
    def kind(self) -> str:
        return type(self.action).__name__


@dataclass(frozen=True)
class Transaction:
    id: str
    token: str
    decision_tick: int
    steps: tuple[Step, ...]
    source: str  # candidate.id
    cancel_on: tuple[str, ...] = ("p1_flip", "p3_flip")


@dataclass(frozen=True)
class StepResult:
    tx: str
    index: int
    status: str  # ok | failed | cancelled
    t_submit: float
    t_input: float | None
    t_effect: float | None
    reason: str
    kind: str = ""
    via: str = ""  # "feed" | "enactor" | "" (how an ok step was verified)
    #: [send-verify] the step counts as gone out (its decision ran it): an ok step, or a step other than a send
    #: whose input was sent and whose effect was not verified. A step never submitted, refused / dropped by the
    #: enactor, or a send whose wave was not verified did not: it is reported not run (``on_partial`` /
    #: ``on_unsent``)
    sent: bool = False


# ------------------------------------------------------------------------------------------------------------------
# timing (rush/human_timing.json, key "executor")
# ------------------------------------------------------------------------------------------------------------------
class Timing:
    """The pro executor gap tables as medians / p95s: ``gap(prev, action)`` -> (p50 s, p95 s) of the pair's table
    (``screen.actuator.HumanGaps.between``: ``send_repeat`` / ``send_switch`` / ``placement`` / ``pair:A->B`` ...,
    falling back to the pooled ``distinct``). Deterministic (no sampling)."""

    def __init__(self, tables: Mapping[str, Any] | None = None) -> None:
        import random

        from bloonsim.screen.actuator import HumanGaps, load_executor_tables

        self.gaps = HumanGaps(tables if tables is not None else load_executor_tables(), rng=random.Random(0))

    def kind(self, prev: Any, action: Any) -> str:
        from bloonsim.screen.actuator import HumanGaps

        return "first" if prev is None else HumanGaps.between(prev, action)

    def gap(self, prev: Any, action: Any) -> tuple[float, float]:
        k = self.kind(prev, action)
        try:
            t = self.gaps.table("distinct" if k == "first" else k)
        except Exception:  # noqa: BLE001 - an unknown kind: the pooled table
            t = self.gaps.table("distinct")
        return float(t.quantile(0.5)), float(t.quantile(0.95))


_TIMING: Timing | None = None


def default_timing() -> Timing:
    global _TIMING
    if _TIMING is None:
        _TIMING = Timing()
    return _TIMING


# ------------------------------------------------------------------------------------------------------------------
# building
# ------------------------------------------------------------------------------------------------------------------
def verify_kind(action: Any) -> str:
    return VERIFY_OF.get(type(action).__name__, "none")


def _tower_key(action: Any) -> tuple[str, float, float] | int | None:
    k = type(action).__name__
    if k == "PlaceTower":
        return (str(action.tower), float(action.x), float(action.y))
    tid = getattr(action, "tower_id", None)
    return None if tid is None else int(tid)


def transaction_of(actions: Sequence[Any], tick: int, seq: int, *, gaps: Sequence[float | None] | None = None,
                   timing: Timing | None = None, token: str = "", source: str = "",
                   ticks_per_s: float = 60.0) -> Transaction:
    """One decision's paced actions as a transaction (id ``t<tick>d<seq>``). ``gaps``: the decision's own schedule per
    action (``live.enact.burst_gaps`` of its kill burst; None entries and no ``gaps``: the pros' median in-rush
    send gap between consecutive sends, ``rush.burst.human_gap_s``, else the executor table's median of the
    pair). The offsets accumulate the gaps; each deadline is the offset + the p95 of the step's gap kind + 60."""
    from bloonsim.rush.burst import human_gap_s

    tm = timing or default_timing()
    steps: list[Step] = []
    off = 0.0
    prev = None
    for i, a in enumerate(actions):
        p50, p95 = tm.gap(prev, a)
        g = gaps[i] if gaps is not None and i < len(gaps) else None
        if g is None:
            if prev is not None and type(prev).__name__ == type(a).__name__ == "SendBloons":
                same = (prev.bloonset, bool(prev.camo), bool(prev.regrow)) == (a.bloonset, bool(a.camo),
                                                                               bool(a.regrow))
                g = float(human_gap_s(same, ticks_per_s))
            else:
                g = p50 if prev is not None else 0.0
        g = max(0.0, float(g))
        off += g
        o = int(round(off * ticks_per_s))
        steps.append(Step(action=a, offset_ticks=o,
                          deadline_ticks=o + int(math.ceil(max(p95, g) * ticks_per_s)) + DEADLINE_SLACK_TICKS,
                          verify=verify_kind(a), gap_s=g, tower_key=_tower_key(a)))
        prev = a
    return Transaction(id=f"t{int(tick)}d{int(seq)}", token=str(token), decision_tick=int(tick), steps=tuple(steps),
                       source=str(source))


def build(candidate: "Candidate", decision: "Decision", obs: Any, timing: Timing | None = None, *,
          ticks_per_s: float = 60.0) -> Transaction:
    """SPEC §2.6 ``build``: the search candidate's ``(offset ticks, action)`` rows as the root decision's
    transaction (id ``t<decision.tick>d<seq>``, ``decision.token``, source ``candidate.id``). A row whose offset is
    later than the previous row's carries that gap (``(offset - previous offset) / ticks_per_s``: the plan's send
    schedule, a purchase keyed to a payout, a compound's buys after its sells); rows at the same offset take the
    pros' executor gap (``transaction_of``'s rule); the first row at offset 0 goes at once."""
    rows = sorted(((int(o), a) for o, a in candidate.actions), key=lambda x: x[0])
    gaps: list[float | None] = []
    prev = 0
    for i, (off, _a) in enumerate(rows):
        d = off - prev
        gaps.append(d / float(ticks_per_s) if d > 0 else (0.0 if i == 0 else None))
        prev = off
    seq = int((decision.record or {}).get("seq", 0) or 0)
    tick = int(decision.tick if decision.tick is not None else obs.tick)
    return transaction_of([a for _o, a in rows], tick, seq, gaps=gaps, timing=timing, token=str(decision.token or ""),
                          source=str(candidate.id), ticks_per_s=float(ticks_per_s))


# ------------------------------------------------------------------------------------------------------------------
# verify predicates (all on Observation)
# ------------------------------------------------------------------------------------------------------------------
def _own(obs: Any) -> tuple[Any, ...]:
    return tuple(getattr(getattr(obs, "my_board", None), "towers", None) or ())


def _tower(obs: Any, tid: int) -> Any:
    return next((t for t in _own(obs) if int(t.id) == int(tid)), None)


def _send_count(obs: Any, a: Any) -> int:
    sends = getattr(getattr(obs, "opponent_board", None), "incoming_sends", None) or ()
    key = (str(a.bloonset), bool(a.camo), bool(a.regrow))
    return sum(1 for s in sends if (str(s.bloonset), bool(s.camo), bool(s.regrow)) == key)


def _power(obs: Any, name: str) -> Any:
    return next((p for p in (getattr(getattr(obs, "me", None), "powers", None) or ()) if p.power == name), None)


def verify_predicate(step: Step, before: Any, now: Any) -> bool:
    """SPEC §2.6: ``tower_placed`` = an own tower of the type within 3 px of (x, y) not in ``before``; ``tier`` =
    that id's p1 / p2 at the wanted tier (``before``'s + 1); ``sold`` = id gone; ``targeting`` = the mode;
    ``send_queued`` = one more ``SendView(bloonset, camo, regrow)`` on ``opponent_board.incoming_sends`` than in
    ``before``; ``power_used`` = ``uses_left`` down by 1; ``ability_used`` = the slot's ``ready_in`` rose;
    ``withdrawn`` = ``me.cash`` up by >= 1; ``none``: never (the enactor's result decides)."""
    if now is None or before is None:
        return False
    a, v = step.action, step.verify
    if v == "tower_placed":
        old = {int(t.id) for t in _own(before)}
        typ, x, y = str(a.tower), float(a.x), float(a.y)
        return any(int(t.id) not in old and t.type_name == typ and math.hypot(float(t.x) - x, float(t.y) - y)
                   <= PLACE_RADIUS for t in _own(now))
    if v == "tier":
        b, t = _tower(before, a.tower_id), _tower(now, a.tower_id)
        if b is None or t is None:
            return False
        want = (int(b.p1) + 1, int(b.p2)) if int(a.path) == 0 else (int(b.p1), int(b.p2) + 1)
        return (int(t.p1), int(t.p2)) == want
    if v == "sold":
        return _tower(before, a.tower_id) is not None and _tower(now, a.tower_id) is None
    if v == "targeting":
        t = _tower(now, a.tower_id)
        return t is not None and str(t.targeting) == str(a.mode)
    if v == "send_queued":
        return _send_count(now, a) > _send_count(before, a)
    if v == "power_used":
        b, p = _power(before, a.power), _power(now, a.power)
        return b is not None and p is not None and int(p.uses_left) == int(b.uses_left) - 1
    if v == "ability_used":
        b, t = _tower(before, a.tower_id), _tower(now, a.tower_id)
        if b is None or t is None:
            return False
        rb, rn = dict(b.ability_ready or ()), dict(t.ability_ready or ())
        slots = [a.slot] if getattr(a, "slot", None) is not None else list(rn)
        return any(s in rn and float(rn[s]) > float(rb.get(s, 0.0)) for s in slots)
    if v == "withdrawn":
        return float(now.me.cash) >= float(before.me.cash) + 1.0
    return False


# ------------------------------------------------------------------------------------------------------------------
# the runner
# ------------------------------------------------------------------------------------------------------------------
def takes_gap(enactor: Any) -> bool:
    try:
        return "gap_s" in inspect.signature(enactor.submit).parameters
    except (TypeError, ValueError, AttributeError):
        return False


@dataclass
class _Live:
    tx: Transaction
    seq: int
    next: int = 0
    #: index -> [ticket, before obs, t_submit, t_input, the tick it was submitted at]
    inflight: dict[int, list[Any]] = field(default_factory=dict)
    results: dict[int, StepResult] = field(default_factory=dict)
    cancelled: str | None = None
    t0: float | None = None  # the clock when it became active (the steps' offsets count from it)
    #: the loop decision (latency row ``seq``) that started it: the actuation rows' ``decision`` join key
    decision: int | None = None
    #: the tick its step deadlines count from (an urgent transaction that waited: when it became active)
    base_tick: int | None = None
    sent: int = 0  # steps the enactor accepted (a submit that raised is not sent)
    sent_idx: set = field(default_factory=set)  # their indices
    ended: bool = False  # every step final (reported once)
    waiting: set = field(default_factory=set)  # send steps that waited for room in his queue of our sends


class Runner:
    """One active transaction at a time (module docstring). ``timing``: unused by the runner itself (the steps carry
    their gaps; kept for the SPEC signature); ``window``: the most steps in flight; ``log``: a callable for the
    ``tx: ...`` lines (also kept in :attr:`notes`); ``on_unsent``: ``fn(tx, why)`` called once for every
    transaction that ends (every step final) with no step sent (cancelled, failed before submit, a submit that
    raised), whenever that happens (``tx: unsent <id> token <token>: <why>``; also kept in :attr:`unsent`): the
    decision behind it never ran (``live.loop`` hands its token to the player's ``not_enacted``)."""

    def __init__(self, enactor: Any, clock: Callable[[], float], *, timing: Mapping[str, Any] | None = None,
                 ticks_per_s: float = 60.0, window: int = 2, log: Callable[[str], None] | None = None,
                 on_unsent: Callable[[Transaction, str], None] | None = None,
                 on_partial: Callable[[Transaction, str, tuple[int, ...]], None] | None = None) -> None:
        self.enactor = enactor
        self.clock = clock
        self.timing = timing
        self.ticks_per_s = float(ticks_per_s)
        self.window = max(1, int(window))
        self.log = log
        self.on_unsent = on_unsent
        self.on_partial = on_partial
        #: (tx id, token, why) of every transaction that ended with no step sent
        self.unsent: list[tuple[str, str, str]] = []
        #: (tx id, token, why, step indices never sent) of every transaction that ended with only part sent
        self.partial: list[tuple[str, str, str, tuple[int, ...]]] = []
        self.notes: list[str] = []
        self._gap = takes_gap(enactor)
        self._active: _Live | None = None
        #: one urgent transaction waiting only for the active one's steps in flight (:meth:`start_urgent`)
        self._urgent: _Live | None = None
        self._queue: collections.deque[_Live] = collections.deque()
        #: (tx id, decision tick, tick it became active) of every urgent transaction started after a wait
        self.urgent_started: list[tuple[str, int, int | None]] = []
        self._by_ticket: dict[int, tuple[_Live, int]] = {}
        self._out: list[StepResult] = []
        self._history: dict[str, list[StepResult]] = {}
        self._obs: Any = None
        self._tick: int | None = None
        self._seq = 0
        self.submitted = 0

    # ---- api ----
    def active(self) -> Transaction | None:
        return self._active.tx if self._active is not None else None

    def busy(self) -> bool:
        return self._active is not None or self._urgent is not None or bool(self._queue)

    def pending_urgent(self) -> Transaction | None:
        return self._urgent.tx if self._urgent is not None else None

    def start_urgent(self, tx: Transaction, obs: Any, *, decision: int | None = None) -> str | None:
        """An urgent transaction (a P1 / P3 flip that cancelled the active one, whose steps in flight still
        finish): it becomes active the moment the active one ends, before anything queued; started at once when
        nothing is active. One pending at most: a newer one replaces it and the replaced one is cancelled (its
        steps never went out: reported unsent with its token). Returns the replaced transaction's id."""
        if self._active is None and self._urgent is None:
            self.start(tx, obs, decision=decision)
            return None
        if obs is not None:
            self._see(obs)
        self._seq += 1
        live = _Live(tx=tx, seq=self._seq, decision=None if decision is None else int(decision))
        self._history.setdefault(tx.id, [])
        old, self._urgent = self._urgent, live
        replaced = None
        if old is not None:
            replaced = old.tx.id
            old.cancelled = f"replaced by urgent {tx.id}"
            self._note(f"tx: cancel {old.tx.id} {old.cancelled}")
            self._cancel_rest(old, f"cancelled: {old.cancelled}")
        act = self._active.tx.id if self._active is not None else "-"
        self._note(f"tx: urgent {tx.id} pending behind the steps in flight of {act}")
        self._pump()
        return replaced

    def history(self) -> dict[str, list[StepResult]]:
        return {k: list(v) for k, v in self._history.items()}

    def start(self, tx: Transaction, obs: Any, *, decision: int | None = None) -> None:
        """Queue ``tx`` (it starts at once when nothing is active); ``obs``: the decision's Observation (the first
        steps' ``before``); ``decision``: the loop's decision seq that started it (each step's ``decision``; None: the
        ``d<seq>`` of the transaction id)."""
        self._seq += 1
        live = _Live(tx=tx, seq=self._seq, decision=None if decision is None else int(decision))
        self._history.setdefault(tx.id, [])
        if obs is not None:
            self._see(obs)
        self._queue.append(live)
        self._note(f"tx: start {tx.id} ({len(tx.steps)} steps{', queued' if self._active is not None else ''})")
        self._pump()

    def cancel(self, tx_id: str, reason: str) -> bool:
        """Cancel transaction ``tx_id`` (active or queued): the steps in flight finish, the rest never go out."""
        live = self._active if self._active is not None and self._active.tx.id == tx_id else None
        if live is None and self._urgent is not None and self._urgent.tx.id == tx_id:
            live, self._urgent = self._urgent, None
        if live is None:
            live = next((x for x in self._queue if x.tx.id == tx_id), None)
        if live is None or live.cancelled is not None:
            return False
        live.cancelled = str(reason)
        self._note(f"tx: cancel {tx_id} {reason}")
        self._cancel_rest(live, f"cancelled: {reason}")
        self._advance()
        return True

    def on_frame(self, obs: Any, results: Iterable[Any] | None = None) -> list[StepResult]:
        """One feed frame: the enactor's results (``results``: what the caller polled; None: polled here), the
        verify predicates on ``obs``, the deadlines, then the next steps. Returns the steps that became final."""
        if obs is not None:
            self._see(obs)
        rs = list(self.enactor.poll() if results is None else results)
        mark = len(self._out)
        for r in rs:
            self._on_result(r)
        self._verify()
        self._deadlines()
        self._advance()
        self._pump()
        new = self._out[mark:]
        del self._out[mark:]
        return new

    def poll(self) -> list[StepResult]:
        """The steps that became final outside :meth:`on_frame` (a cancel, a submit that raised) since the last
        poll; :meth:`on_frame` returns its own."""
        out, self._out = self._out, []
        return out

    # ---- internals ----
    def _note(self, line: str) -> None:
        self.notes.append(line)
        if self.log is not None:
            try:
                self.log(line)
            except Exception:  # noqa: BLE001 - a log sink never stops the runner
                pass

    def _see(self, obs: Any) -> None:
        self._obs = obs
        tk = getattr(obs, "tick", None)
        if tk is not None:
            self._tick = int(tk)

    def _now_tick(self) -> int | None:
        return self._tick

    def send_queue(self, live: _Live | None = None) -> int | None:
        """[send-queue] Our sends on his field as the newest frame shows them (``opponent_board.incoming_sends``:
        his queue of our waves) plus the sends of ``live`` in flight (submitted, no verdict yet: a frame older than
        their click cannot show them). The queue only shrinks by itself (he cannot add to it), so this is an upper
        bound of the queue at the click. None: unknown (no frame, no ``incoming_sends``)."""
        sends = getattr(getattr(self._obs, "opponent_board", None), "incoming_sends", None)
        if sends is None:
            return None
        flying = 0 if live is None else sum(1 for j in live.inflight if live.tx.steps[j].verify == "send_queued")
        return len(tuple(sends)) + flying

    def _final(self, live: _Live, i: int, status: str, reason: str, *, t_submit: float | None = None,
               t_input: float | None = None, t_effect: float | None = None, via: str = "",
               gone: bool = True) -> None:
        """Step ``i`` is final. ``gone`` False: a submitted step that did not go out after all (refused / dropped by
        the enactor, a send whose wave was not verified): it leaves the sent steps and is reported not run."""
        if i in live.results:
            return
        ent = live.inflight.pop(i, None)
        if ent is not None:
            t_submit = ent[2] if t_submit is None else t_submit
            t_input = ent[3] if t_input is None else t_input
            self._by_ticket.pop(id(ent[0]), None)
        if not gone and i in live.sent_idx:
            live.sent_idx.discard(i)
            live.sent -= 1
        r = StepResult(tx=live.tx.id, index=i, status=status, t_submit=float(t_submit if t_submit is not None
                                                                              else self.clock()),
                       t_input=t_input, t_effect=t_effect, reason=reason, kind=live.tx.steps[i].kind, via=via,
                       sent=i in live.sent_idx)
        live.results[i] = r
        self._out.append(r)
        self._history.setdefault(live.tx.id, []).append(r)
        if status == "failed" and live.tx.steps[i].kind != "SendBloons" and live.cancelled is None:
            live.cancelled = f"step {i} failed ({reason})"
            self._note(f"tx: cancel {live.tx.id} step {i} {live.tx.steps[i].kind} failed: {reason}")
            self._cancel_rest(live, f"cancelled: {live.cancelled}")
        if len(live.results) == len(live.tx.steps):
            self._ended(live, reason)

    def _ended(self, live: _Live, reason: str) -> None:
        """Every step of ``live`` is final: a transaction that sent no step is reported (``on_unsent``), once."""
        if live.ended:
            return
        live.ended = True
        why = live.cancelled or reason
        tx = live.tx
        if live.sent > 0:
            idx = tuple(i for i in range(len(tx.steps)) if i not in live.sent_idx)
            if idx:  # the remainder that never went out (cancelled, failed before submit)
                self.partial.append((tx.id, tx.token, why, idx))
                self._note(f"tx: partly sent {tx.id} token {tx.token or '-'}: steps {list(idx)} never went out: "
                           f"{why}")
                if self.on_partial is not None:
                    try:
                        self.on_partial(tx, why, idx)
                    except Exception as e:  # noqa: BLE001 - a hook never stops the runner
                        self._note(f"tx: on_partial {tx.id}: {type(e).__name__}: {e}")
            return
        self.unsent.append((tx.id, tx.token, why))
        self._note(f"tx: unsent {tx.id} token {tx.token or '-'}: {why}")
        if self.on_unsent is not None:
            try:
                self.on_unsent(tx, why)
            except Exception as e:  # noqa: BLE001 - a hook never stops the runner
                self._note(f"tx: on_unsent {tx.id}: {type(e).__name__}: {e}")

    def _cancel_rest(self, live: _Live, reason: str) -> None:
        for j in range(live.next, len(live.tx.steps)):
            if j not in live.results and j not in live.inflight:
                self._final(live, j, "cancelled", reason)
        live.next = len(live.tx.steps)

    def _on_result(self, r: Any) -> None:
        t = getattr(r, "ticket", None)
        got = self._by_ticket.get(id(t)) if t is not None else None
        if got is None:
            return
        live, i = got
        ent = live.inflight.get(i)
        if ent is not None and getattr(r, "t_input", None) is not None:
            ent[3] = float(r.t_input)
        if r.status == "ok":
            self._final(live, i, "ok", str(getattr(r, "reason", "") or ""), t_input=getattr(r, "t_input", None),
                        t_effect=getattr(r, "t_effect", None) or self.clock(), via="enactor")
        else:
            # [send-verify] refused / dropped: nothing went out; a send that failed: its wave was not verified
            # (the enactor's anchored check: a send that does not land buys nothing) -> not run
            gone = r.status == "failed" and live.tx.steps[i].verify != "send_queued"
            self._final(live, i, "failed", f"{r.status}: {getattr(r, 'reason', '')}",
                        t_input=getattr(r, "t_input", None), gone=gone)

    def _verify(self) -> None:
        live, now = self._active, self._obs
        if live is None or now is None:
            return
        for i, ent in list(live.inflight.items()):
            st = live.tx.steps[i]
            # [send-verify] a send is verified by the enactor only (its wave anchored to its own click): a rise of
            # the set's count on his queue since the step's ``before`` frame may be an earlier send's wave
            if st.verify not in ("none", "send_queued") and verify_predicate(st, ent[1], now):
                self._final(live, i, "ok", "verified from the feed", t_effect=self.clock(), via="feed")

    def _deadlines(self) -> None:
        live, tk = self._active, self._now_tick()
        if live is None or tk is None:
            return
        start = live.tx.decision_tick if live.base_tick is None else live.base_tick
        for i, st in enumerate(live.tx.steps):
            if i in live.results:
                continue
            ent = live.inflight.get(i)
            if ent is None and st.verify != "send_queued":
                continue  # it waits for the step before it: its deadline counts from its own submit
            # a step submitted after its offset (the steps before it took longer) keeps its whole window
            base = start if ent is None or ent[4] is None else max(start, int(ent[4]) - st.offset_ticks)
            if tk > base + st.deadline_ticks:
                inflight = i in live.inflight
                if not inflight and st.verify == "send_queued" and i >= live.next:
                    q = self.send_queue(live)
                    full = q is not None and q >= SEND_QUEUE_LIMIT
                    if full or live.waiting:
                        # [send-queue] a send waiting for room in his queue of our sends (or held in order behind
                        # one that waited): up to the grace, then not run
                        if tk <= base + st.deadline_ticks + SEND_RESULT_GRACE_TICKS:
                            continue
                        why = (f"{SEND_QUEUE_FULL_REASON}: still {q} of {SEND_QUEUE_LIMIT}" if full else
                               f"deadline after waiting for room ({SEND_QUEUE_FULL_REASON} earlier)")
                        self._final(live, i, "failed", f"{why} at tick {tk} (deadline {base} + {st.deadline_ticks} "
                                                       f"+ {SEND_RESULT_GRACE_TICKS})", gone=False)
                        continue
                if inflight and st.verify == "send_queued":
                    # [send-verify] a send in flight: the enactor's verdict decides (sent or not run), up to a grace
                    if tk <= base + st.deadline_ticks + SEND_RESULT_GRACE_TICKS:
                        continue
                    self._final(live, i, "failed", f"unverified: no enactor verdict by tick {tk} (deadline "
                                                   f"{base} + {st.deadline_ticks} + {SEND_RESULT_GRACE_TICKS})",
                                gone=False)
                    continue
                where = "in flight" if inflight else "before submit"
                self._final(live, i, "failed", f"deadline: tick {tk} > {base} + "
                                               f"{st.deadline_ticks} ({where})")

    def _advance(self) -> None:
        live = self._active
        if live is not None and len(live.results) == len(live.tx.steps):
            ok = sum(1 for r in live.results.values() if r.status == "ok")
            self._note(f"tx: done {live.tx.id} {ok}/{len(live.tx.steps)} ok")
            self._active = None
        if live is not None and self._active is live and self._urgent is not None and live.cancelled is not None \
                and all(live.tx.steps[j].verify == "send_queued" for j in live.inflight):
            # only sends of the cancelled one in flight: they share no UI element with the urgent answer and finish
            # verifying in the background (the enactor's verdict, :meth:`_on_result`, :meth:`_ended`)
            self._active = None
        if self._active is None and self._urgent is not None:
            nxt, self._urgent = self._urgent, None
            self._active = nxt
            nxt.t0 = self.clock()
            nxt.base_tick = max(int(nxt.tx.decision_tick), int(self._tick if self._tick is not None else 0))
            self.urgent_started.append((nxt.tx.id, int(nxt.tx.decision_tick), self._tick))
            lag = None if self._tick is None else int(self._tick) - int(nxt.tx.decision_tick)
            self._note(f"tx: urgent {nxt.tx.id} active at t{self._tick} ({lag} ticks after its decision)")
        if self._active is None:
            while self._queue:
                nxt = self._queue.popleft()
                if nxt.cancelled is not None and len(nxt.results) == len(nxt.tx.steps):
                    continue
                self._active = nxt
                nxt.t0 = self.clock()
                break

    def _pump(self) -> None:
        """Submit the active transaction's next steps: in order, at most ``window`` in flight, each not before its
        offset from the transaction's start (the Runner holds the cadence: the step goes with ``gap_s`` = what is
        left of its gap, normally 0, so the executor posts it at once behind the previous input and never
        supersedes / drops it)."""
        self._advance()
        live = self._active
        if live is None or live.cancelled is not None:
            return
        tk = self._now_tick()
        now = self.clock()
        if live.t0 is None:
            live.t0 = now
        while live.next < len(live.tx.steps) and len(live.inflight) < self.window:
            i = live.next
            st = live.tx.steps[i]
            if i in live.results:  # final before it went out (its deadline, a full queue): never submitted
                live.next += 1
                continue
            due = live.t0 + st.offset_ticks / self.ticks_per_s
            if now < due - 1e-9:
                break  # not before its offset
            if live.inflight and (st.verify != "send_queued"
                                  or any(live.tx.steps[j].verify != "send_queued" for j in live.inflight)):
                break  # a step after a placement / upgrade / sale waits for its result (it is planned on its effect)
            if st.verify == "send_queued":
                q = self.send_queue(live)
                if q is not None and q >= SEND_QUEUE_LIMIT:
                    # [send-queue] the game buys nothing into a full queue (IsBloonSendQueueFull): the send waits for
                    # room, re-checked on every frame (``on_frame`` -> here); its deadline + the grace end the wait
                    if i not in live.waiting:
                        live.waiting.add(i)
                        self._note(f"tx: wait {live.tx.id} step {i} {SEND_QUEUE_FULL_REASON} ({q} of "
                                   f"{SEND_QUEUE_LIMIT}) at t{tk}")
                    break
            live.next += 1
            t0 = now
            gap = 0.0
            if live.decision is not None:
                dec = live.decision
            else:
                dec = int(live.tx.id.split("d")[-1]) if "d" in live.tx.id else live.seq
            try:
                if self._gap:
                    ticket = self.enactor.submit(st.action, tick=int(tk if tk is not None else live.tx.decision_tick),
                                                 obs=self._obs, decision=dec, early=False, gap_s=gap)
                else:
                    ticket = self.enactor.submit(st.action, tick=int(tk if tk is not None else live.tx.decision_tick),
                                                 obs=self._obs, decision=dec, early=False)
            except Exception as e:  # noqa: BLE001 - a submit that raises is a failed step, never re-issued
                live.inflight[i] = [None, self._obs, t0, None, tk]
                self._final(live, i, "failed", f"submit raised {type(e).__name__}: {e}")
                continue
            self.submitted += 1
            live.sent += 1
            live.sent_idx.add(i)
            live.inflight[i] = [ticket, self._obs, t0, None, tk]
            self._by_ticket[id(ticket)] = (live, i)
            # an enactor that finished the ticket inside submit (FakeEnactor threaded=False) reports it on its next
            # poll: nothing to do here
        self._advance()


# ------------------------------------------------------------------------------------------------------------------
# a virtual-clock enactor for the offline bench (tools/transaction_bench.py replay)
# ------------------------------------------------------------------------------------------------------------------
class VirtualEnactor:
    """The executor's pacing on a virtual clock: tickets in submit order, each one's first input at ``max(submit,
    previous commit + gap_s)`` + ``input_s``, its effect ``work_s`` later; :meth:`advance` finishes the tickets whose
    effect time has come (results for :meth:`poll`)."""

    def __init__(self, clock: Callable[[], float], *, input_s: float = 0.05, work_s: float = 0.1) -> None:
        from bloonsim.live.enact import Ticket

        self._Ticket = Ticket
        self.clock = clock
        self.input_s = float(input_s)
        self.work_s = float(work_s)
        self._q: list[tuple[Any, float, float]] = []  # (ticket, t_input, t_effect)
        self._last = -math.inf
        self._done: list[Any] = []
        self._n = 0
        self.gaps: list[float | None] = []

    def submit(self, action: Any, *, tick: int, obs: Any = None, decision: int = 0, early: bool = False,
               gap_s: float | None = None) -> Any:
        now = float(self.clock())
        self._n += 1
        t = self._Ticket(id=self._n, action=action, tick=int(tick), t_submit=now, decision=int(decision),
                         early=bool(early))
        self.gaps.append(gap_s)
        start = max(now, self._last + float(gap_s or 0.0))
        t_in = start + self.input_s
        t_eff = t_in + self.work_s
        self._last = t_in
        self._q.append((t, t_in, t_eff))
        return t

    def advance(self, now: float) -> None:
        from bloonsim.live.enact import ActionResult

        keep = []
        for t, t_in, t_eff in self._q:
            if t_eff <= now:
                self._done.append(ActionResult(ticket=t, action=t.action, status="ok", reason="", t_submit=t.t_submit,
                                               t_input=t_in, t_effect=t_eff))
            else:
                keep.append((t, t_in, t_eff))
        self._q = keep

    def poll(self) -> list[Any]:
        out, self._done = self._done, []
        return out

    def pending(self) -> int:
        return len(self._q)


__all__ = ["DEADLINE_SLACK_TICKS", "FINAL", "Runner", "SEND_QUEUE_FULL_REASON", "SEND_QUEUE_LIMIT",
           "SEND_RESULT_GRACE_TICKS", "Step", "StepResult", "Timing",
           "Transaction",
           "UNPACED_KINDS", "VERIFY_KINDS", "VirtualEnactor", "build", "default_timing", "takes_gap",
           "transaction_of", "verify_kind", "verify_predicate"]
