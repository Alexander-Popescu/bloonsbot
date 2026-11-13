"""The enactment contract: decided Actions in, verified outcomes out.  [contract]

Three layers, two contracts (``bloonsim.live.state`` has the first one):

    perception --GameState--> decision (bloonsim.search, bloonsim.live.loop) --Action--> enactment (this contract)

Owner, 2026-11-03: "keep everything separate. well define the interfaces between the bot decision logic and the
enactment logic on the game. These things can be perfected individually".

**The two sides.**

* The decision side (``bloonsim/search`` and the packages it forks through, ``bloonsim.live.loop``) turns a ``GameState`` into
  ``bloonsim.match.actions`` Actions and hands each to :meth:`Enactor.submit`. It never imports the enactment
  modules (``live.actuate``, ``screen.actuator``, ``screen.layout``, the input backends; this module imports them
  only inside :class:`MemoryEnactor` / :func:`default_screen_probe`), never sees a window or layout coordinate, a
  click, a calibration, the input ring or a verification predicate; all
  it learns back is an :class:`ActionResult` per action (and, as before, the next GameState: the board is the
  truth).
* The enactment side (``bloonsim.live.actuate``, ``bloonsim.screen.actuator``, ``bloonsim.screen.layout``, the
  dylib's input ring) turns one Action into input and checks in memory that the game took it. It never decides:
  no re-planning, no other tower / spot / bloon set / upgrade path / target than the Action names, no retry of an
  action whose effect may have happened, no reordering beyond its queue. It may only refuse an Action, with a
  reason, before any input (unsupported kind, a layout button not measured, a game rule it can check, disarmed).

**The protocol** (:class:`Enactor`)::

    submit(action, *, tick, obs=None, decision=0, early=False) -> Ticket   # never blocks; returns at once
    observe(frame) -> None          # every stamped frame, loop thread (verification reads them); no results here
    poll() -> list[ActionResult]    # the results finished since the last poll, in finishing order, each once
    pending() -> int                # submitted, result not yet returned by poll (0 = idle)
    cancel(ticket) -> bool          # best effort: True = it will be reported "dropped" with no input sent
    capabilities() -> frozenset[str]  # the Action kinds it can enact now (+ "SetAimPoint.mortar")
    close() -> None                 # stop; afterwards poll() returns every outstanding ticket's result

``tick`` / ``obs``: the decision's engine tick and Observation (the enactor may plan from ``obs`` or from its own
newer frames); ``decision`` / ``early``: the loop's bookkeeping tags (the latency row's ``seq``, issued before the
thinks), carried into the result and the act.jsonl row, never read to decide.

**Statuses** (:data:`STATUSES`; one result per ticket, exactly once):

* ``ok``: input sent and the effect verified in memory (``t_effect`` set), or a dry run that planned it
  (``detail["dry_run"]``, no input reached the game).
* ``failed``: input was sent (or may have been) and memory did not show the effect in time, or the effect differs
  (a modifier mismatch), or an error happened mid-gesture. The decision side does not retry it from the result: the
  next GameState shows whether the tower / send exists; the loop logs the reason.
* ``refused``: nothing was sent, by the enactor's own rule, before any input: ``unsupported: <kind>``, a pending
  layout button (``pending: ...``), a plan error (``plan: ...``), a game rule the enactor checked
  (``refused by the game rule: ...``, ``detail["rejected"]`` = the engine's ``RejectReason`` value). The loop does
  not submit that kind / target again for ``refuse_decisions`` decisions, except a game-rule refusal: the decision
  side sees those as ``Observation.action_results`` exactly as in a headless match and its own rules retry them (a
  power still cooling down).
* ``dropped``: never attempted, not by a rule about the action: the enactor was disarmed (stop file, rate cap,
  Ctrl-C, run over), closed, its queue was full, it had no frame to plan from, or the ticket was cancelled.
  Logged.

**Times** (``t_submit``, ``t_input`` = the first input event out, ``t_effect`` = the verifying frame was ready) are
all on the enactor's clock, which is the loop's clock. **Latency contract:** with the queue idle (``pending() == 0``)
the first input of a submitted action leaves within 100 ms of ``submit`` (:data:`SUBMIT_TO_INPUT_MS`); the loop's
latency rows carry ``submit_to_input_ms`` per result (``enact``) so it is measured on every run.

**Action kinds** (every class of ``bloonsim.match.actions.ACTION_TYPES``, the only thing the decision side's macro
actions, ``decision.actions``, emit). :data:`LIVE_KINDS` have a live implementation (``MemoryActionPlanner``);
:data:`UNSUPPORTED` are refused ``unsupported: <kind>`` at submit, never silently dropped:

* live: PlaceTower, UpgradeTower, SellTower, SetTargeting, SendBloons, ActivatePower, UseAbility, WithdrawBank,
  CollectAt, SetAimPoint (a Dartling's aim is a pointer move; a Mortar's needs the layout's ``aim`` button:
  capability ``SetAimPoint.mortar``, else the planner refuses it). A live kind can still be refused per layout (the
  arena HUD's send panel, the ability and withdraw buttons are pending until measured).
* unsupported live: TowerCommand (the client's input for it is unknown), HoverCollect and SetCursor (cursor-held
  mouse modes: no gesture planned), SandboxSpawn and SandboxStartRound (Sandbox lobbies only), HostStartRound,
  HostRoundScheduled, SetLives, SetCash, RemoveBloon (the engine's spectator / mirror inputs, never a player's).

Implementations here: :class:`MemoryEnactor` (the live actuator ``live.actuate.ScreenActuator`` and its
``AsyncExecutor`` behind the protocol, internals unchanged), :class:`DryRunEnactor` (logs, touches nothing),
:class:`FakeEnactor` (tests: scripted results on a worker thread), :class:`RecordingEnactor` (writes act.jsonl rows
for an enactor that keeps none), :class:`ScreenProbeEnactor` (reads the game's screen state once at the match's first
PlaceTower) and :func:`as_enactor` (wraps an older ``loop.Actuator``).
"""

from __future__ import annotations

import collections
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

#: the result statuses
STATUSES: tuple[str, ...] = ("ok", "failed", "refused", "dropped")
#: the latency contract: submit -> first input with the queue idle
SUBMIT_TO_INPUT_MS = 100.0
#: Action kinds with a live implementation (``live.actuate.MemoryActionPlanner``)
LIVE_KINDS: frozenset[str] = frozenset({"PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "SendBloons",
                                        "ActivatePower", "UseAbility", "WithdrawBank", "CollectAt", "SetAimPoint"})
#: Action kinds refused live, with the cause
UNSUPPORTED: dict[str, str] = {
    "TowerCommand": "the client's input for it is unknown",
    "HoverCollect": "cursor-held collection: no gesture planned",
    "SetCursor": "the mouse cursor mode: no gesture planned",
    "SandboxSpawn": "Sandbox lobbies only",
    "SandboxStartRound": "Sandbox lobbies only",
    "HostStartRound": "a spectator / mirror engine input, never a player's",
    "HostRoundScheduled": "a spectator / mirror engine input, never a player's",
    "SetLives": "a spectator / mirror engine input, never a player's",
    "SetCash": "a spectator / mirror engine input, never a player's",
    "RemoveBloon": "a spectator / mirror engine input, never a player's",
    "OpponentRoundComplete": "a host client's recorded network input, never a player's",
}
#: the sub-capability of a Mortar's aim (the layout's target button)
AIM_MORTAR = "SetAimPoint.mortar"


def kind_of(action: Any) -> str:
    return type(action).__name__


def is_bloon_boost(power: Any) -> bool:
    """[enact-burst-prepage] A Bloon Boost power (``BloonPower_Boost`` / ``BloonPower_ImprovedBoost``: the speed boost a
    kill burst fires ``boost_lead`` ticks before its first MOAB-class send, ``rush.burst``); not the Eco Boost."""
    p = str(power or "")
    return p.startswith("BloonPower_") and p.endswith("Boost")


def burst_gaps(actions: Sequence[Any], burst: Sequence[Sequence[Any]] | None, *,
               ticks_per_s: float = 60.0) -> list[float | None]:
    """[live-caps-pro] The decision's gap (``Enactor.submit(gap_s=...)``) of each of ``actions`` from the kill burst's
    schedule ``burst`` (``SearchPlayer.burst_out``: (intended tick, "power" | "send", name) in issue order; a send's
    name is the bloonset with ``+c`` / ``+r`` for camo / regrow): the burst's inputs are matched to the actions in
    order (an ActivatePower of that power, a SendBloons of that set); each matched action after the burst's first one
    gets the tick difference to the previous one in seconds (0 for the same tick: one input tick apart, the
    executor's floor), every other action None (its gap sampled from the pro tables). The executor lands each such
    order's commit on its gap (``screen.actuator.InputPacer.fit``)."""
    out: list[float | None] = [None] * len(actions)
    if not burst:
        return out
    j = 0
    prev: int | None = None
    for entry in burst:
        tick, kind, name = int(entry[0]), str(entry[1]), str(entry[2])
        for i in range(j, len(actions)):
            a = actions[i]
            if kind == "power":
                hit = kind_of(a) == "ActivatePower" and str(getattr(a, "power", "")) == name
            else:
                base = name.split("+", 1)[0]
                hit = (kind_of(a) == "SendBloons" and getattr(a, "bloonset", None) == base
                       and bool(getattr(a, "camo", False)) == ("+c" in name)
                       and bool(getattr(a, "regrow", False)) == ("+r" in name))
            if hit:
                if prev is not None:
                    out[i] = max(0.0, (tick - prev) / float(ticks_per_s))
                prev, j = tick, i + 1
                break
    return out


def unsupported_reason(action: Any) -> str | None:
    """``"unsupported: <kind> (<cause>)"`` for a kind with no live implementation (:data:`UNSUPPORTED`, or not an
    Action class at all), else None."""
    k = kind_of(action)
    if k in LIVE_KINDS:
        return None
    return f"unsupported: {k} ({UNSUPPORTED.get(k, 'not an action kind')})"


def action_key(action: Any) -> tuple[str, Any]:
    """(kind, target) the loop's refusal memory keys on: the tower type of a placement, the tower id of a tower
    action, the bloon set of a send, the power of an activation."""
    k = kind_of(action)
    for attr in ("tower", "tower_id", "bloonset", "power"):
        v = getattr(action, attr, None)
        if v is not None:
            return k, v
    return k, None


# ------------------------------------------------------------------------------------------------------------------
# the protocol
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Ticket:
    """One submitted action (``id``: 1, 2, ... per enactor)."""

    id: int
    action: Any
    tick: int
    t_submit: float
    decision: int = 0
    early: bool = False


@dataclass(frozen=True, slots=True)
class ActionResult:
    """The outcome of one ticket (module docstring: statuses, times)."""

    ticket: Ticket
    action: Any
    status: str
    reason: str
    t_submit: float
    t_input: float | None = None
    t_effect: float | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def submit_to_input_ms(self) -> float | None:
        return None if self.t_input is None else round(1000.0 * (self.t_input - self.t_submit), 2)

    @property
    def submit_to_effect_ms(self) -> float | None:
        return None if self.t_effect is None else round(1000.0 * (self.t_effect - self.t_submit), 2)

    def row(self) -> list[Any]:
        """The latency row's ``enact`` entry: [ticket, kind, status, submit_to_input_ms, submit_to_effect_ms,
        reason]."""
        return [self.ticket.id, kind_of(self.action), self.status, self.submit_to_input_ms,
                self.submit_to_effect_ms, self.reason[:120]]


class Enactor(Protocol):
    """Where decided actions go (module docstring)."""

    def submit(self, action: Any, *, tick: int, obs: Any = None, decision: int = 0,
               early: bool = False) -> Ticket: ...

    def observe(self, frame: Any) -> None: ...

    def poll(self) -> list[ActionResult]: ...

    def pending(self) -> int: ...

    def cancel(self, ticket: Ticket) -> bool: ...

    def capabilities(self) -> frozenset[str]: ...

    def close(self) -> None: ...


class _Base:
    """Ticket numbering and the finished-results buffer shared by the implementations."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self._lock = threading.RLock()
        self._next = 0
        self._done: list[ActionResult] = []
        self._open: dict[int, Ticket] = {}

    def _ticket(self, action: Any, tick: int, decision: int, early: bool) -> Ticket:
        with self._lock:
            self._next += 1
            t = Ticket(self._next, action, int(tick), float(self.clock()), int(decision), bool(early))
            self._open[t.id] = t
            return t

    def _finish(self, t: Ticket, status: str, reason: str = "", t_input: float | None = None,
                t_effect: float | None = None, detail: dict[str, Any] | None = None) -> ActionResult:
        assert status in STATUSES, status
        r = ActionResult(t, t.action, status, reason, t.t_submit, t_input, t_effect, dict(detail or {}))
        with self._lock:
            if self._open.pop(t.id, None) is not None:
                self._done.append(r)
        return r

    def poll(self) -> list[ActionResult]:
        with self._lock:
            out, self._done = self._done, []
        return out

    def pending(self) -> int:
        with self._lock:
            return len(self._open)

    def observe(self, frame: Any) -> None:
        return None

    def cancel(self, ticket: Ticket) -> bool:
        return False

    def capabilities(self) -> frozenset[str]:
        return LIVE_KINDS | {AIM_MORTAR}


# ------------------------------------------------------------------------------------------------------------------
# dry run, fake
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class IssuedAction:
    decision: int
    tick: int
    action: Any
    early: bool
    t_issue: float


class DryRunEnactor(_Base):
    """Logs every action, touches nothing: each ticket ``ok`` at once (an :data:`UNSUPPORTED` kind ``refused``) with
    ``detail["dry_run"]`` and no input times
    (``issued``: :class:`IssuedAction` in submit order; ``echo``: one line per action). The loop's replays
    (``loop.run_trace``) run on it; ``loop.DryRunActuator`` is this class."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, echo: Callable[[str], None] | None = None) -> None:
        super().__init__(clock)
        self.echo = echo
        self.issued: list[IssuedAction] = []

    def submit(self, action: Any, *, tick: int, obs: Any = None, decision: int = 0, early: bool = False) -> Ticket:
        t = self._ticket(action, tick, decision, early)
        with self._lock:
            self.issued.append(IssuedAction(int(decision), int(tick), action, bool(early), t.t_submit))
        if self.echo is not None:
            self.echo(f"t{tick} d{decision}{' early' if early else ''} {action!r}")
        why = unsupported_reason(action)
        if why is not None:
            self._finish(t, "refused", why, detail={"dry_run": True})
        else:
            self._finish(t, "ok", "", detail={"dry_run": True})
        return t

    def close(self) -> None:
        return None

    def sequence(self) -> list[tuple[int, int, bool, str]]:
        """(decision, tick, early, repr(action)) of every action: what the determinism test compares."""
        with self._lock:
            return [(a.decision, a.tick, a.early, repr(a.action)) for a in self.issued]


Script = Callable[[Any], "tuple[str, str] | str"]


class FakeEnactor(_Base):
    """Tests: every submit is recorded (``submitted``) and returns at once; a worker thread takes the tickets in
    order, waits ``input_s`` (then ``t_input``), waits ``work_s`` (then the result: ``t_effect`` when ok) and
    finishes it with ``script(action)`` -> ``status``, ``(status, reason)`` or ``(status, reason, detail)`` (default
    ``"ok"``; a mapping kind -> one of those also works). A refused / dropped script result sends no input (``t_input`` None).
    Unsupported kinds (:func:`unsupported_reason`) are refused at submit, as every enactor must.
    ``threaded=False``: each ticket is finished inside ``submit`` (no sleeps)."""

    def __init__(self, script: Script | Mapping[str, Any] | None = None, *, clock: Callable[[], float] = time.monotonic,
                 input_s: float = 0.0, work_s: float = 0.0, threaded: bool = True,
                 capabilities: Iterable[str] | None = None) -> None:
        super().__init__(clock)
        if isinstance(script, Mapping):
            table = dict(script)
            script = lambda a: table.get(kind_of(a), "ok")  # noqa: E731
        self.script: Script = script or (lambda a: "ok")
        self.input_s = float(input_s)
        self.work_s = float(work_s)
        self.caps = frozenset(capabilities) if capabilities is not None else LIVE_KINDS | {AIM_MORTAR}
        self.submitted: list[Ticket] = []
        self.frames = 0
        self.closed = False
        self._q: collections.deque[Ticket] = collections.deque()
        self._cv = threading.Condition(self._lock)
        self._busy = False
        self._thread: threading.Thread | None = None
        if threaded:
            self._thread = threading.Thread(target=self._worker, name="FakeEnactor", daemon=True)
            self._thread.start()

    def capabilities(self) -> frozenset[str]:
        return self.caps

    def submit(self, action: Any, *, tick: int, obs: Any = None, decision: int = 0, early: bool = False) -> Ticket:
        t = self._ticket(action, tick, decision, early)
        with self._lock:
            self.submitted.append(t)
        why = unsupported_reason(action)
        if why is not None:
            self._finish(t, "refused", why)
        elif self.closed:
            self._finish(t, "dropped", "closed")
        elif self._thread is None:
            self._run(t, sleep=False)
        else:
            with self._cv:
                self._q.append(t)
                self._cv.notify_all()
        return t

    def observe(self, frame: Any) -> None:
        self.frames += 1

    def cancel(self, ticket: Ticket) -> bool:
        with self._cv:
            if ticket in self._q:
                self._q.remove(ticket)
                self._finish(ticket, "dropped", "cancelled")
                return True
        return False

    def _outcome(self, action: Any) -> tuple[str, str, dict[str, Any]]:
        out = self.script(action)
        if isinstance(out, tuple):
            return str(out[0]), str(out[1]) if len(out) > 1 else "", dict(out[2]) if len(out) > 2 else {}
        return str(out), "", {}

    def _run(self, t: Ticket, *, sleep: bool = True) -> None:
        status, reason, detail = self._outcome(t.action)
        if status in ("refused", "dropped"):
            self._finish(t, status, reason, detail=detail)
            return
        if sleep and self.input_s > 0:
            time.sleep(self.input_s)
        t_in = self.clock()
        if sleep and self.work_s > 0:
            time.sleep(self.work_s)
        self._finish(t, status, reason, t_input=t_in, t_effect=self.clock() if status == "ok" else None,
                     detail=detail)

    def _worker(self) -> None:
        while True:
            with self._cv:
                while not self._q and not self.closed:
                    self._cv.wait(0.05)
                if not self._q:
                    return
                t = self._q.popleft()
                self._busy = True
            try:
                self._run(t)
            except Exception as e:  # noqa: BLE001 - a scripted error is a failed action
                self._finish(t, "failed", f"error: {type(e).__name__}: {e}")
            finally:
                with self._cv:
                    self._busy = False
                    self._cv.notify_all()

    def close(self) -> None:
        """Stop: the ticket in work finishes, the queued ones are dropped ("closed"); afterwards :meth:`poll`
        returns every outstanding result."""
        with self._cv:
            self.closed = True
            rest = list(self._q)
            self._q.clear()
            self._cv.notify_all()
        for t in rest:
            self._finish(t, "dropped", "closed")
        if self._thread is not None:
            self._thread.join(timeout=5.0)


# ------------------------------------------------------------------------------------------------------------------
# act.jsonl rows
# ------------------------------------------------------------------------------------------------------------------
def act_row(r: ActionResult, *, session: str | None = None) -> dict[str, Any]:
    """The act.jsonl row of a result, in ``live.actuate.ACTUATION_FIELDS`` order (plus ``status``; the extras of
    ``ACTUATION_EXTRA`` from ``detail`` when the enactor gave them), so ``live.budgets`` and the tools read it."""
    d = r.detail
    t = r.ticket
    fsrc = d.get("t_frame_source")
    row = {
        "seq": t.id, "decision": t.decision, "decision_id": f"t{t.tick}", "tick": t.tick, "early": t.early,
        "kind": kind_of(r.action), "action": repr(r.action), "t_submit": _r(r.t_submit),
        "t_first_input": _r(r.t_input), "t_last_input": _r(d.get("t_last_input", r.t_input)),
        "t_verified": _r(r.t_effect), "verify_tick": d.get("verify_tick"),
        "verify_source_t": _r(d.get("verify_source_t")), "ok": r.status == "ok", "reason": r.reason,
        "attempts": int(d.get("attempts", 1 if r.t_input is not None else 0)), "dry_run": bool(d.get("dry_run", False)),
        "t_frame_source": _r(fsrc),
        "frame_to_input_ms": None if fsrc is None or r.t_input is None else round(1000.0 * (r.t_input - fsrc), 2),
        "frame_to_verified_ms": d.get("frame_to_verified_ms"),
        "plan_error": bool(d.get("plan_error", False)), "rejected": d.get("rejected"), "effect": d.get("effect"),
        "status": r.status,
    }
    if session is not None:
        row = {"session": session, **row}
    return row


def _r(v: Any) -> float | None:
    return None if v is None else round(float(v), 6)


def _submit_inner(inner: Any, action: Any, *, tick: int, obs: Any, decision: int, early: bool,
                  gap_s: float | None) -> Ticket:
    """A wrapper's submit to its inner enactor, the decision's gap passed on when there is one and the inner takes it
    ([live-urgency]: the live loop wraps its enactor in :class:`ScreenProbeEnactor`, whose submit had no ``gap_s``:
    a kill burst's schedule never reached the executor live; ``LiveLoop._issue`` checks the outer signature)."""
    if gap_s is not None:
        import inspect

        try:
            takes = "gap_s" in inspect.signature(inner.submit).parameters
        except (TypeError, ValueError, AttributeError):
            takes = False
        if takes:
            return inner.submit(action, tick=tick, obs=obs, decision=decision, early=early, gap_s=float(gap_s))
    return inner.submit(action, tick=tick, obs=obs, decision=decision, early=early)


class RecordingEnactor:
    """Any enactor plus an act.jsonl log (:func:`act_row` per result, written as :meth:`poll` returns it; ``close``
    flushes the rest). For an enactor that keeps no log of its own (:class:`MemoryEnactor` has the actuator's)."""

    def __init__(self, inner: Any, path: str | Path, *, session: str | None = None) -> None:
        self.inner = inner
        self.path = Path(path)
        self.session = session
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh: Any = open(self.path, "w", encoding="utf-8")
        self._lock = threading.Lock()
        self.rows: list[dict[str, Any]] = []
        self._held: list[ActionResult] = []  # written at close, returned by the next poll

    def submit(self, action: Any, *, tick: int, obs: Any = None, decision: int = 0, early: bool = False,
               gap_s: float | None = None) -> Ticket:
        return _submit_inner(self.inner, action, tick=tick, obs=obs, decision=decision, early=early, gap_s=gap_s)

    def observe(self, frame: Any) -> None:
        self.inner.observe(frame)

    def _write(self, results: Sequence[ActionResult]) -> None:
        with self._lock:
            for r in results:
                row = act_row(r, session=self.session)
                self.rows.append(row)
                if self._fh is not None:
                    self._fh.write(json.dumps(row, default=str) + "\n")
            if self._fh is not None:
                self._fh.flush()

    def poll(self) -> list[ActionResult]:
        out = self.inner.poll()
        self._write(out)
        with self._lock:
            held, self._held = self._held, []
        return held + out

    def pending(self) -> int:
        return self.inner.pending()

    def cancel(self, ticket: Ticket) -> bool:
        return self.inner.cancel(ticket)

    def capabilities(self) -> frozenset[str]:
        return self.inner.capabilities()

    def close(self) -> None:
        """Close the inner enactor and write its outstanding results; poll() still returns them once."""
        self.inner.close()
        rest = self.inner.poll()
        self._write(rest)
        with self._lock:
            self._held += rest
            if self._fh is not None:
                self._fh.close()
                self._fh = None

    def __getattr__(self, name: str) -> Any:
        if name in ("inner", "_held"):
            raise AttributeError(name)
        return getattr(self.inner, name)


# ------------------------------------------------------------------------------------------------------------------
# the live actuator behind the protocol
# ------------------------------------------------------------------------------------------------------------------
#: actuation-row reasons that mean "never attempted, not a rule about the action" (``dropped: stale ...`` /
#: ``dropped: superseded ...``: the executor's queue rules, branch live-actuator-queue)
_DROPPED = ("disarmed:", "no observation to plan from", "executor closed", "queue full", "dropped:")


def status_of_row(row: Mapping[str, Any]) -> tuple[str, str]:
    """(status, reason) of a ``ScreenActuator`` actuation row (``live.actuate.ACTUATION_FIELDS``): ``refused: ...``
    (the send strike rule) and ``pending: ...`` (a layout button) are refusals, as a game-rule rejection and a plan
    error; ``dropped`` rows and the disarmed / closed reasons are drops; any other failure is ``failed``."""
    reason = str(row.get("reason") or "")
    kind = str(row.get("kind") or "")
    if row.get("ok"):
        return "ok", reason
    if row.get("dropped"):
        return "dropped", reason
    if reason.startswith(("pending:", "refused:")) or row.get("rejected"):
        return "refused", reason
    if row.get("plan_error"):
        if "unsupported action" in reason or "input for it is UNKNOWN" in reason:
            return "refused", f"unsupported: {kind} ({reason})"
        return "refused", reason
    if reason.startswith(_DROPPED):
        return "dropped", reason
    return "failed", reason


class MemoryEnactor(_Base):
    """``live.actuate.ScreenActuator`` (the memory-verified screen actuator over its ``AsyncExecutor``) behind the
    protocol, the actuator's internals untouched: :meth:`submit` refuses :data:`UNSUPPORTED` kinds itself (an
    actuation row is written for them, reason ``unsupported: <kind> ...``) and hands the rest to
    ``ScreenActuator.submit``; :meth:`observe` is ``ScreenActuator.observe``; :meth:`poll` turns the actuator's new
    actuation rows into results (:func:`status_of_row`; the row is ``detail``). The actuator keeps writing its own
    act.jsonl. ``cancel`` is not supported by the executor's queue (always False). ``disarm`` / ``summary`` /
    ``idle`` / ``disarmed`` pass through for the run wiring (``live.run``)."""

    def __init__(self, actuator: Any) -> None:
        super().__init__(getattr(actuator, "clock", None) or time.monotonic)
        self.actuator = actuator
        self._by_seq: dict[int, Ticket] = {}
        self._orphans: dict[int, dict[str, Any]] = {}
        self._cursor = 0
        self.unsupported: dict[str, int] = {}

    # pass-through for the run wiring
    def disarm(self, reason: str) -> None:
        self.actuator.disarm(reason)

    @property
    def disarmed(self) -> str | None:
        return self.actuator.disarmed

    @property
    def dry_run(self) -> bool:
        return bool(self.actuator.dry_run)

    def idle(self) -> bool:
        return bool(self.actuator.idle())

    def summary(self) -> dict[str, Any]:
        s = dict(self.actuator.summary())
        s["unsupported"] = dict(self.unsupported)
        return s

    def capabilities(self) -> frozenset[str]:
        can = getattr(getattr(self.actuator, "planner", None), "can_aim_mortar", None)
        return LIVE_KINDS | ({AIM_MORTAR} if (can() if callable(can) else False) else frozenset())

    def _result_of(self, t: Ticket, row: Mapping[str, Any]) -> None:
        status, reason = status_of_row(row)
        self._finish(t, status, reason, t_input=row.get("t_first_input"), t_effect=row.get("t_verified"),
                     detail=dict(row))

    def _row_unsupported(self, t: Ticket, reason: str, obs: Any) -> dict[str, Any]:
        return {"seq": None, "decision": t.decision, "decision_id": f"t{t.tick}", "tick": t.tick, "early": t.early,
                "kind": kind_of(t.action), "action": repr(t.action), "t_submit": _r(t.t_submit),
                "t_first_input": None, "t_last_input": None, "t_verified": None, "verify_tick": None,
                "verify_source_t": None, "ok": False, "reason": reason, "attempts": 0,
                "dry_run": bool(getattr(self.actuator, "dry_run", True)), "t_frame_source": None,
                "frame_to_input_ms": None, "frame_to_verified_ms": None, "plan_error": False, "rejected": None,
                "effect": None}

    def tag(self, action: Any, urgency: Any) -> bool:
        """[live-urgency] The decision side's urgency tag of ``action``'s next submit (``screen.actuator.Urgency`` or
        the loop's mapping: ``urgency``, ``why``, ``trigger_age_s``, ``rush_class``), handed to the executor
        (``AsyncExecutor.mark``) so that the order's ticket carries it whatever ``submit`` signature the enactor has
        (``live.enact_ui.UIEnactor`` included). False: the executor takes no tags (the pair gaps apply)."""
        mark = getattr(getattr(self.actuator, "executor", None), "mark", None)
        if not callable(mark):
            return False
        mark(action, urgency)
        return True

    def submit(self, action: Any, *, tick: int, obs: Any = None, decision: int = 0, early: bool = False,
               gap_s: float | None = None) -> Ticket:
        """``gap_s``: the decision's gap before this order (the kill burst's schedule; None: sampled)."""
        with self._lock:
            t = self._ticket(action, tick, decision, early)
            why = unsupported_reason(action)
            if why is not None:
                k = kind_of(action)
                self.unsupported[k] = self.unsupported.get(k, 0) + 1
                write = getattr(self.actuator, "_write", None)
                if callable(write):
                    write(self._row_unsupported(t, why, obs))  # seq None: poll skips it
                self._finish(t, "refused", why)
                return t
            rows = self.actuator.rows
            n0 = len(rows)
            if gap_s is None:
                et = self.actuator.submit(action, decision=int(decision), tick=int(tick), early=bool(early))
            else:
                et = self.actuator.submit(action, decision=int(decision), tick=int(tick), early=bool(early),
                                          gap_s=float(gap_s))
            if et is None:  # refused / dropped at submit: its row was written by this call
                row = next((r for r in reversed(rows[n0:]) if r.get("seq") is None
                            and r.get("action") == repr(action)), None)
                if row is None:
                    self._finish(t, "dropped", "the actuator took no ticket")
                else:
                    self._result_of(t, row)
                return t
            self._by_seq[int(et.seq)] = t
            orphan = self._orphans.pop(int(et.seq), None)
            if orphan is not None:
                self._result_of(t, orphan)
        return t

    def observe(self, frame: Any) -> None:
        self.actuator.observe(frame)

    def _scan(self) -> None:
        """The actuator's rows written since the last scan -> results (kept for :meth:`poll`)."""
        with self._lock:
            rows = self.actuator.rows
            new = rows[self._cursor:]
            self._cursor += len(new)
            for row in new:
                seq = row.get("seq")
                if seq is None:
                    continue  # a submit-time row: its result was made in submit
                t = self._by_seq.pop(int(seq), None)
                if t is None:
                    self._orphans[int(seq)] = dict(row)  # its submit has not returned yet
                else:
                    self._result_of(t, row)

    def poll(self) -> list[ActionResult]:
        self._scan()
        return super().poll()

    def close(self) -> None:
        """``ScreenActuator.close`` (disarm "closed", the executor stopped, its finished tickets drained), then every
        ticket without a row is dropped; the next :meth:`poll` returns them all."""
        self.actuator.close()
        self._scan()
        with self._lock:
            for t in list(self._open.values()):
                self._finish(t, "dropped", "closed: no actuation row")


# ------------------------------------------------------------------------------------------------------------------
# older actuators, the screen probe
# ------------------------------------------------------------------------------------------------------------------
class ActuatorEnactor(_Base):
    """An older ``loop.Actuator`` (``submit(action, *, decision, tick, early)``, ``observe``, ``close``, optional
    ``idle`` / ``planner.can_aim_mortar``) behind the protocol. It reports no results (``poll`` is empty);
    ``pending`` is 0 when its ``idle()`` says so (no ``idle``: always 0)."""

    def __init__(self, actuator: Any, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(getattr(actuator, "clock", None) or clock)
        self.actuator = actuator

    def submit(self, action: Any, *, tick: int, obs: Any = None, decision: int = 0, early: bool = False) -> Ticket:
        with self._lock:
            self._next += 1
            t = Ticket(self._next, action, int(tick), float(self.clock()), int(decision), bool(early))
        self.actuator.submit(action, decision=int(decision), tick=int(tick), early=bool(early))
        return t

    def observe(self, frame: Any) -> None:
        fn = getattr(self.actuator, "observe", None)
        if callable(fn):
            fn(frame)

    def pending(self) -> int:
        idle = getattr(self.actuator, "idle", None)
        return 0 if not callable(idle) or idle() else 1

    def capabilities(self) -> frozenset[str]:
        can = getattr(getattr(self.actuator, "planner", None), "can_aim_mortar", None)
        return LIVE_KINDS | ({AIM_MORTAR} if (not callable(can) or can()) else frozenset())

    def close(self) -> None:
        fn = getattr(self.actuator, "close", None)
        if callable(fn):
            fn()


def is_enactor(x: Any) -> bool:
    return all(callable(getattr(x, m, None)) for m in ("submit", "poll", "pending", "capabilities", "close"))


def as_enactor(x: Any, clock: Callable[[], float] = time.monotonic) -> Any:
    """``x`` as an :class:`Enactor`: None -> :class:`DryRunEnactor`; an Enactor as is; a ``ScreenActuator`` (has
    ``executor`` and ``rows``) -> :class:`MemoryEnactor`; any other actuator -> :class:`ActuatorEnactor`."""
    if x is None:
        return DryRunEnactor(clock)
    if is_enactor(x):
        return x
    if hasattr(x, "executor") and isinstance(getattr(x, "rows", None), list):
        return MemoryEnactor(x)
    return ActuatorEnactor(x, clock)


def default_screen_probe() -> Callable[[], dict[str, Any]]:
    """The dylib's screen segment, read-only (``live.practice.screen_once``)."""
    from bloonsim.live.practice import screen_once

    return screen_once


class ScreenProbeEnactor:
    """An enactor that, right after the match's first PlaceTower is submitted, reads ``probe()`` once (the game's
    screen state: E10 match 1 started under CRuleSetPopup and its placements never landed) into ``record``
    (``tick``, ``decision``, ``tower`` added; a failed read is ``{"error": ...}``). Everything else is ``inner``'s."""

    def __init__(self, inner: Any, probe: Callable[[], Mapping[str, Any]]) -> None:
        self.inner = inner
        self.probe = probe
        self.record: dict[str, Any] | None = None

    def submit(self, action: Any, *, tick: int, obs: Any = None, decision: int = 0, early: bool = False,
               gap_s: float | None = None) -> Ticket:
        t = _submit_inner(self.inner, action, tick=tick, obs=obs, decision=decision, early=early, gap_s=gap_s)
        if self.record is None and kind_of(action) == "PlaceTower":
            try:
                rec = dict(self.probe())
            except Exception as e:  # noqa: BLE001 - a diagnostic read never stops the loop
                rec = {"error": f"{type(e).__name__}: {e}"}
            rec.update(tick=int(tick), decision=int(decision), tower=str(getattr(action, "tower", "")))
            self.record = rec
        return t

    def observe(self, frame: Any) -> None:
        self.inner.observe(frame)

    def poll(self) -> list[ActionResult]:
        return self.inner.poll()

    def pending(self) -> int:
        return self.inner.pending()

    def cancel(self, ticket: Ticket) -> bool:
        return self.inner.cancel(ticket)

    def capabilities(self) -> frozenset[str]:
        return self.inner.capabilities()

    def close(self) -> None:
        self.inner.close()

    def __getattr__(self, name: str) -> Any:
        if name == "inner":
            raise AttributeError(name)
        return getattr(self.inner, name)


__all__ = ["AIM_MORTAR", "ActionResult", "ActuatorEnactor", "DryRunEnactor", "Enactor", "FakeEnactor",
           "IssuedAction", "LIVE_KINDS", "MemoryEnactor", "RecordingEnactor", "STATUSES", "SUBMIT_TO_INPUT_MS",
           "ScreenProbeEnactor", "Ticket", "UNSUPPORTED", "act_row", "action_key", "as_enactor",
           "default_screen_probe", "is_enactor", "kind_of", "status_of_row", "unsupported_reason"]
