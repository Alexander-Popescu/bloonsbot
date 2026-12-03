"""The real-time decision loop: the decision player against the memory feed, with wall-clock deadlines.  [IO]

docs/io/LIVE_MEMORY.md section 10 ("Real-time loop") is the design; this docstring is the summary.

**The two contracts** (branch ``live-enact-interface``). The loop is the decision side's runtime: what it hands the
player is one ``live.state.GameState`` per decision (the Observation and the fork base, built by
``state.state_from_importer``; the simulator builds the same type: ``state.state_from_sim``), and what leaves it is
Actions handed to a ``live.enact.Enactor`` (``submit`` / ``observe`` / ``poll`` / ``pending`` / ``capabilities``;
``LiveLoop`` class docstring: the reaction to each result status). The loop never imports the enactment modules
(``live.actuate``, ``screen.actuator``, ``screen.layout``, the input backends) and never sees a coordinate, a click
or a verification predicate (``tests/live/test_enact.py`` checks the imports; :func:`replay_feed` uses the
perception side's ``screen.live.FreshnessLog`` only).

Threads (one process, plus the fork pool's worker processes):

* **loop thread** (the caller of :meth:`LiveLoop.run`): pulls frames from the feed (``MemoryFeed`` / ``ReplayFeed``:
  every new snapshot is imported, the newest one's Observation built: ``bloonsim.live.memobs``), publishes each
  stamped frame to the enactor (verification) and polls its results, detects new opponent sends on our track
  (``own_field_sends`` entries flagged new) and dispatches decisions. It is the only thread that touches the importer: a decision gets
  its own Observation (built with ``since_tick`` = the previous decision's tick, so the player sees every event and
  wave once) and its own fork base (:func:`fork_base`: ``Importer.fork()`` as a plain match, the client-only
  config fields cleared), both taken on the loop thread at dispatch.
* **decider thread**: runs ``player.act(observation)`` for one :class:`DecisionRequest` at a time. The player's fork
  executor is wrapped in :class:`DeadlineForks`: a periodic decision must return by the next decision frame's
  expected arrival (``period_ticks`` later), a send-triggered decision by ``event_deadline_s``; at the deadline the
  running finder stops at its next fork boundary and returns its partial verdict (the finders' own exhausted-budget
  result: the plans judged so far, the rest unjudged), and the remaining thinks of the decision cycle are deferred
  (the cycle budget is closed). The reaction policy's actions leave through ``SearchPlayer.early_submit`` before any
  think runs; the other actions when ``act`` returns. Both go to the enactor from the decider thread
  (``Enactor.submit`` never blocks).
* **fork workers**: ``forkpool.ForkPool`` spawn processes (the decider thread waits on their pipes with the GIL
  released, so the loop thread keeps importing frames). ``InProcessExecutor`` also works (forks then run on the
  decider thread and hold the GIL while a C++ fork runs: the loop thread stalls for each fork).

**Pre-emption.** A new opponent send seen while the decider runs a periodic decision cancels its deadline (the
think stops at the next fork boundary) and the next decision is dispatched on the newest frame as an "event"
decision, with the player's decision cadence forced (``LivePlayer`` sets ``_next_think``: the hook the player lacks).
A send seen during an event decision waits for it (the player's rush detector clusters the waves).

**Determinism.** Verdicts are a function of (frames, budgets) as long as no deadline fires: forks are counted on
consumption whatever the executor (forkpool docstring). The "as fast as possible" mode (``realtime=False``) runs the
replay on the trace's own tick clock (:class:`TickClock`): one tick per step, the loop waits for every decision
(lockstep), no wall-clock deadline: the same trace gives the same decisions and actions on every run. In real time,
which frame a decision sees and where a deadline cuts a think depend on wall time, by design.

**Latency log** (:class:`LatencyLog`, JSON lines, one row per decision; fields :data:`LATENCY_FIELDS`) and a summary
(``LiveLoop.summary``): frame age at decision, think wall time, action issue delay, send-to-decision and
send-to-action times. Each row's ``decision_id`` is the ``DecisionRecord`` id of that act in the player's decision log
(``live/declog.py``; ``run_trace(decision_log=)``).

**The plan bot decides**: :func:`make_search_player` builds ``decision_core.player.PlanPlayer`` behind the
:class:`LivePlayer` hooks; the actions of one call go to the loop's ``transaction.Runner`` as one transaction
(``LiveLoop._act``); the enactor's results go back to the player (``enact_results``).

    python -m bloonsim.live.loop replay TRACE [--workers 2] [--speed 1 | --fast] [--log out.jsonl]
                                       [--decision-log decisions.jsonl]
"""

from __future__ import annotations

import json
import math
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from bloonsim.live.enact import (ActionResult, DryRunEnactor, Enactor, IssuedAction, ScreenProbeEnactor,  # noqa: F401
                                 action_key, as_enactor, default_screen_probe)
from bloonsim.live.state import (CLIENT_ONLY_FIELDS, GameState, fork_base, fork_overrides,  # noqa: F401
                                 state_from_importer)

TICKS_PER_SECOND = 60
#: a refused action's (kind, target) is not submitted again for this many decisions (``LiveLoop.refuse_decisions``)
REFUSE_DECISIONS = 10
#: added to a finder's fork count when the deadline stops its think (its budget check fails from then on); taken
#: off the player's records again after the act (:meth:`LivePlayer.decide`). Real fork counts stay far below it.
DEADLINE_MARK = 1_000_000
#: the action kinds :meth:`LiveLoop._issue` submits only with a valid plan token of the planner
#: (``search.root.token_of`` / ``verify``): every cash outlay or board change the planner priced
GUARDED_KINDS: frozenset[str] = frozenset({"PlaceTower", "UpgradeTower", "SellTower", "SendBloons", "ActivatePower"})

#: the deferred-think kinds of the periodic decisions (the deleted think pipeline's; kept for old latency logs)
PERIODIC_KINDS = frozenset({"threat", "kill", "curve", "loop", "econ"})

#: the latency log's fields (one JSON row per decision); times in ms on the loop's clock
LATENCY_FIELDS: dict[str, str] = {
    "seq": "decision number (1, 2, ...)",
    "decision_id": "the DecisionRecord id of this act in the player's decision log (declog.py: 't<tick>'): the join "
                   "key between this row and the record; the same id the harness writes for the same frame",
    "decision_logged": "a DecisionRecord was written for this act (the player thought, held, bought, changed an "
                       "option or saw a rush event); null when the player has no log sink",
    "kind": "'periodic' (every period_ticks) or 'event' (a new opponent send on our track)",
    "tick": "engine tick of the decision's Observation",
    "since": "the Observation's since_tick (the previous decision's tick)",
    "frame_age_ms": "act start - the client time of the decision's frame (how old the newest information is when "
                    "the think starts)",
    "frame_age_ticks": "frame_age_ms in ticks (floor)",
    "dispatch_ms": "the loop thread's Observation build + Importer.fork for the decision",
    "queue_ms": "dispatch -> act start (the decider thread picking the request up)",
    "think_ms": "act wall time (reflex + thinks; deadline included)",
    "deadline_ms": "act start -> deadline (null: no deadline, the 'as fast as possible' mode)",
    "deadline_hit": "the deadline stopped at least one think (partial verdict)",
    "overrun_ms": "act end - deadline when positive (the fork in flight, a kill's robust re-check, a fix grid)",
    "preempted": "a new opponent send cancelled this decision's deadline",
    "actions": "actions handed to the actuator by this decision",
    "early": "of which before the thinks (SearchPlayer.early_submit: the reaction policy)",
    "aims": "of which hand aim (SetAimPoint of live.aim.AimPolicy; only on a decision without a player action)",
    "issue_delay_ms": "act start -> first action handed to the actuator (null: no action)",
    "issue_age_ms": "first action handed to the actuator - the client time of the decision's frame",
    "thinks": "the thinks of this act: [kind, forks, ticks, wall_ms, deadline-stopped, outcome]",
    "rush_event": "the player opened a rush-event record in this act (its RushDetector fired)",
    "send_tick": "event: engine tick of the first frame that showed the new send(s)",
    "send_waves": "event: the new waves [first spawn tick, bloonset]",
    "send_to_decision_ms": "event: client time of the send frame -> act end (the event decision complete)",
    "send_to_action_ms": "event: client time of the send frame -> first action handed to the actuator",
    "send_seen_to_decision_ms": "event: send frame built by the loop -> act end (the loop's own share)",
    "send_seen_to_action_ms": "event: send frame built by the loop -> first action",
    "error": "an exception out of act (the decision is lost; the loop goes on)",
    "think_mode": "'inline' (the act runs its thinks, DeadlineForks deadlines) or 'deferred' (the act preps and "
                  "submits them to the think thread; their results apply at their ready tick)",
    "round": "the decision Observation's round",
    "send_t_source": "event: the send frame's source time on the loop clock",
    "thinks_launched": "deferred: the thinks this act submitted, [query_id, kind, launch_tick, ready_tick]",
    "thinks_finished": "deferred: the thinks this act finished or cancelled, [query_id, kind, launch_tick, "
                       "ready_tick, finish_tick, late_ticks, run_ms, wait_ms, forks, ticks, stopped, cancelled]",
    "pool": "deferred: the fork executor's PoolStats delta of the thinks this act finished (base_sends, ...)",
    # branch live-enact-interface (live.enact)
    "enact": "the enactor's results polled since the previous row: [ticket, kind, status, submit_to_input_ms, "
             "submit_to_effect_ms, reason] (status ok / failed / refused / dropped)",
    "held": "actions of this decision not submitted: their (kind, target) was refused in the last "
            "refuse_decisions decisions",
    # branch dec-reactions
    "stopped": "why this decision's actions were not submitted at all (null: they were): the match is over, our "
               "lives are 0, the opponent's lives are 0, the enactor is disarmed, or the stop hook "
               "(``LiveLoop.stop_fn``: e.g. the opponent-disconnected dialog) holds",
    # branch live-urgency
    "urgent": "how many of this decision's submitted orders carried an urgent mark (a fix need / reaction on the "
              "pros' reaction timing from its trigger; routine orders keep the pair gaps)",
    "guard_refused": "actions of this decision the enactor guard refused (a PlaceTower / UpgradeTower / SellTower / "
                     "SendBloons / ActivatePower without a valid plan token; never submitted)",
    "guard_farm": "PlaceTower / UpgradeTower of an eco type (reactions.ECO_TOWERS) submitted without a plan token "
                  "(farms first: exempt)",
    "guard": "the guard's notes of this decision ('t<tick> d<seq> guard: refused <Action>(<target>) (no plan "
             "token)', one per action kind); empty when none",
    # [W8] the transactional enactor (live.transaction)
    "tx": "the transaction this decision started on the Runner (its id; null: none)",
    "tx_held": "the transaction this decision built but did not start (one was running: never superseded)",
}


# ------------------------------------------------------------------------------------------------------------------
# clocks, actuators
# ------------------------------------------------------------------------------------------------------------------
class TickClock:
    """The trace's tick clock as the loop's clock ("as fast as possible"): only the loop moves it
    (:meth:`advance_to`, to the next snapshot's due time), so no wall time enters a decision."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def advance_to(self, t: float) -> None:
        if t > self.t:
            self.t = t


#: the enactment contract (``live.enact``): the loop talks to the enactment side only through ``Enactor``;
#: ``DryRunActuator`` (the replays' and tests' dry run) is ``enact.DryRunEnactor``
Actuator = Enactor
DryRunActuator = DryRunEnactor


# ------------------------------------------------------------------------------------------------------------------
# the deadline on the forks
# ------------------------------------------------------------------------------------------------------------------
class _DeadlineSession:
    """One finder's session (``forkpool`` API) with the owner's deadline checked after every record."""

    def __init__(self, owner: "DeadlineForks", inner: Any, forker: Any) -> None:
        self.owner = owner
        self.inner = inner
        self.forker = forker
        self.stopped = False

    @property
    def lookahead(self) -> int:
        return 0 if self.stopped else int(getattr(self.inner, "lookahead", 0))

    def _check(self) -> None:
        if not self.stopped and self.owner.expired():
            self.stop()

    def stop(self) -> None:
        """The deadline passed: the finder's budget check fails from its next fork on (partial verdict)."""
        if self.stopped:
            return
        self.stopped = True
        self.forker.forks = int(getattr(self.forker, "forks", 0)) + DEADLINE_MARK
        self.owner._stopped(self)

    def prefetch(self, jobs: Any) -> None:
        self._check()
        if not self.stopped:
            self.inner.prefetch(jobs)

    def prefetch_all(self, jobs: Any) -> None:
        self._check()
        fn = getattr(self.inner, "prefetch_all", None)
        if fn is not None and not self.stopped:
            fn(jobs)

    def result(self, job: Any) -> Any:
        rec = self.inner.result(job)
        self._check()
        return rec

    def results(self, jobs: Sequence[Any]) -> list[Any]:
        self.prefetch_all(jobs)
        return [self.result(j) for j in jobs]

    def close(self) -> None:
        self.inner.close()


class DeadlineForks:
    """The finders' fork executor (``ForkPool`` / ``InProcessExecutor``) with a wall-clock deadline.

    ``arm(deadline)`` before an act, ``disarm()`` after it; ``cancel(token)`` (the loop thread, on a new opponent
    send) moves the deadline to now. Once it passed, every session stops after its current record: the finder's fork
    count gets :data:`DEADLINE_MARK` (so its own budget check ends the search with the verdict it has: the forks
    already consumed decide, nothing is invented) and ``on_expire`` closes the decision cycle's budget (the player's
    remaining thinks run at the next act). The executor's records and their order are untouched: without a deadline
    this wrapper changes nothing."""

    def __init__(self, inner: Any, clock: Callable[[], float] = time.monotonic) -> None:
        self.inner = inner
        self.clock = clock
        self.deadline: float | None = None
        self.on_expire: Callable[[], None] | None = None
        self.stops = 0  # sessions stopped in the current act
        self._token = 0
        self._lock = threading.Lock()

    # the executor API the finders use
    @property
    def workers(self) -> int:
        return int(getattr(self.inner, "workers", 0))

    @property
    def stats(self) -> Any:
        return self.inner.stats

    @property
    def strict(self) -> bool:
        return bool(getattr(self.inner, "strict", False))

    def open(self, forker: Any) -> _DeadlineSession:
        s = _DeadlineSession(self, self.inner.open(forker), forker)
        if self.expired():
            s.stop()
        return s

    def close(self) -> None:
        self.inner.close()

    # the deadline
    def arm(self, deadline: float | None) -> int:
        with self._lock:
            self._token += 1
            self.deadline = deadline
            self.stops = 0
            return self._token

    def disarm(self) -> None:
        with self._lock:
            self.deadline = None

    def cancel(self, token: int) -> bool:
        """Deadline = now for the act armed with ``token`` (no effect once another act is armed)."""
        with self._lock:
            if token != self._token or self.deadline is None:
                return False
            self.deadline = -math.inf
            return True

    def expired(self) -> bool:
        d = self.deadline
        return d is not None and self.clock() >= d

    def _stopped(self, s: _DeadlineSession) -> None:
        self.stops += 1
        if self.on_expire is not None:
            self.on_expire()


# ------------------------------------------------------------------------------------------------------------------
# the player side
# ------------------------------------------------------------------------------------------------------------------
class _MatchView:
    """What ``SearchPlayer.bind_match`` needs from a match: ``state`` = the importer fork taken with the decision's
    Observation (read only through ``belief.belief_from_match`` / ``audit_from_match``, rule B4a)."""

    __slots__ = ("state",)

    def __init__(self) -> None:
        self.state: Any = None


@dataclass
class DecisionRequest:
    """One decision handed to the decider thread (built on the loop thread)."""

    seq: int
    kind: str  # periodic | event
    obs: Any
    fork: Any
    since: int
    deadline: float | None
    t_frame_source: float  # client time of the frame the Observation was built from
    t_frame_built: float  # when the loop had the frame's Observation
    t_dispatch: float
    dispatch_ms: float
    send: dict[str, Any] | None = None  # event: the send frame (tick, waves, t_source, t_built)
    token: int = 0
    preempted: bool = False
    issued: list[float] = field(default_factory=list)  # issue times of this decision's actions
    early: int = 0
    held: int = 0  # actions not submitted: their (kind, target) refused lately
    stopped: str | None = None  # [dec-reactions] actions not submitted at all: why (LiveLoop._stop_reason)
    stopped_n: int = 0
    urgent_n: int = 0  # [live-urgency] urgent actions submitted (their reaction timing from the trigger)
    guard_refused: int = 0  # actions the enactor guard refused (no valid plan token)
    guard_farm: int = 0  # eco placements / tiers submitted without a token (exempt)
    guard_notes: list[str] = field(default_factory=list)  # the guard's notes of this decision
    tx: str | None = None  # [W8] the transaction this decision started (live.transaction)
    tx_held: str | None = None  # [W8] the transaction not started: one was running (never superseded)

    @property
    def state(self) -> GameState:
        """What the player gets (``live.state``): the Observation and the fork base, nothing else of the request
        (the times are the loop's)."""
        return GameState(self.obs, self.fork)


class LivePlayer:
    """The decision player as the loop runs it: a ``SearchPlayer`` (or any player with ``reset`` / ``act``) bound to
    a match view whose ``state`` is the decision's importer fork, its ``early_submit`` routed to the actuator, its
    fork executor wrapped in :class:`DeadlineForks` (pass the wrapper as the player's ``fork_executor``).

    ``SearchPlayer`` hooks used (dec-inside-out): ``should_stop`` = the deadline's ``expired`` (checked at every
    fork boundary of the finders' budget tests) and ``act(obs, urgent=True)`` on an event decision. Still done here
    from outside (the fork-count mark is kept so the stopped thinks are tagged; it can go once the player tags them):

    * an event decision of a player without ``act(urgent=)`` forces its cadence (``_next_think``);
    * at the deadline the current ``CycleBudget`` (``_cycle``) is closed (``max_forks`` = 0);
    * the records of a stopped think (``thinks``, ``cycle_log``, ``rush_events``) get the true fork count back
      (:data:`DEADLINE_MARK` removed) and ``[deadline]`` on the outcome."""

    def __init__(self, player: Any, index: int, forks: DeadlineForks | None = None) -> None:
        self.player = player
        self.index = int(index)
        self.forks = forks
        self.view = _MatchView()
        self.decider: Any = getattr(player, "decider", None)  # the Decider that built the player (decider.py)
        self.issue: Callable[[Sequence[Any]], None] | None = None  # set by the loop: early actions
        #: the ``MatchInfo`` of the last reset and where the player's lines are printed (None = nowhere)
        self.info: Any = None
        self.echo: Callable[[str], None] | None = None
        self._acted = False
        #: [dec-reactions] the enactor's results not handed to the player yet (:meth:`note_results`, loop thread)
        self._results: list[Any] = []
        self._results_lock = threading.Lock()
        self._enact_echoed = 0
        bind = getattr(player, "bind_match", None)
        if bind is not None:
            bind(self.view, self.index)
        if hasattr(player, "early_submit"):
            player.early_submit = self._early
        if forks is not None:
            forks.on_expire = self._close_cycle
            if hasattr(player, "should_stop"):  # SearchPlayer's deadline hook, checked at every fork boundary
                player.should_stop = forks.expired

    def reset(self, info: Any) -> None:
        self.info = info
        self._acted = False
        self.player.reset(info)

    def warm_up(self, obs: Any, fork: Any) -> bool:
        """The player's ``warm_up`` on ``obs`` with ``fork`` as the match view's state (the importer's state before
        the loop's clock starts: tables only, no fork, no decision; :meth:`LiveLoop.run` calls it before
        ``t_start``). False when the player has no ``warm_up``."""
        w = getattr(self.player, "warm_up", None)
        if w is None:
            return False
        self.view.state = fork
        try:
            w(obs)
        finally:
            self.view.state = None
        return True

    def _early(self, actions: Sequence[Any]) -> None:
        if self.issue is not None:
            self.issue(list(actions))

    def _close_cycle(self) -> None:
        c = getattr(self.player, "_cycle", None)
        if c is not None:
            c.max_forks = 0

    def note_results(self, results: Sequence[Any]) -> None:
        """[dec-reactions] The enactor's results (``live.enact.ActionResult``, every status), from the loop thread
        (``LiveLoop.on_results``); handed to the player at its next act (:meth:`decide`)."""
        with self._results_lock:
            self._results.extend(results)

    def _hand_results(self) -> None:
        """Before an act: the results noted since the last one to ``SearchPlayer.enact_results`` (the player's
        failure memory, ``decision.player.EnactMemory``); a player without it ignores them."""
        hand = getattr(self.player, "enact_results", None)
        with self._results_lock:
            res, self._results = self._results, []
        if hand is not None:
            hand(res)

    def _echo_reactions(self) -> None:
        """The memory's new rule lines on ``echo`` (one printed line per rule that fired)."""
        log = getattr(getattr(self.player, "enact", None), "log", None)
        if not isinstance(log, list):
            return
        if self.echo is not None:
            for line in log[self._enact_echoed:]:
                self.echo(line)
        self._enact_echoed = len(log)

    def decide(self, req: DecisionRequest) -> tuple[Sequence[Any], dict[str, Any]]:
        """One act on the request's :class:`~bloonsim.live.state.GameState` (``req.state``: the Observation, and the
        fork base as the bound match's state); ``req.kind`` only picks ``act(urgent=True)`` for an event. The
        enactor's results since the last act go to the player first ([dec-reactions]: :meth:`_hand_results`)."""
        st = req.state
        obs = st.obs
        if not self._acted:
            self._enact_echoed = 0  # the reset of the first act made a new memory
        self._acted = True
        self._hand_results()
        p = self.player
        self.view.state = st.base
        urgent = req.kind == "event" and hasattr(p, "warm_up")  # SearchPlayer.act(obs, urgent=True)
        if req.kind == "event" and not urgent and hasattr(p, "_next_think"):
            p._next_think = min(int(p._next_think), int(obs.tick))
        thinks = getattr(p, "thinks", None)
        n_th = len(thinks) if thinks is not None else 0
        n_cy = len(getattr(p, "cycle_log", ()) or ())
        n_ev = len(getattr(p, "rush_events", ()) or ())
        log = getattr(p, "log", None)
        n_log = int(getattr(log, "n_decisions", 0)) if log is not None else None
        try:
            out = p.act(obs, urgent=True) if urgent else p.act(obs)
        finally:
            self.view.state = None
            self._echo_reactions()
        info: dict[str, Any] = {"thinks": [], "rush_event": len(getattr(p, "rush_events", ()) or ()) > n_ev,
                                "decision_id": f"t{int(obs.tick)}",
                                "decision_logged": None if n_log is None else int(log.n_decisions) > n_log}
        # [W10] the root's decision as one transaction (search.player.RootPlayer.transaction; live.transaction):
        # the loop's Runner starts it, or holds it behind a running one; ``tx_cancel`` = a P1 / P3 flip
        tx = getattr(p, "transaction", None)
        if tx is not None:
            info["transaction"] = tx
        if getattr(p, "tx_cancel", None):  # the plan player's reaction answer (decision_core.player.PlanPlayer.act)
            info["tx_cancel"] = str(p.tx_cancel)
        burst = getattr(p, "burst_out", None)  # [live-caps-pro] this act's kill-burst schedule (dec-powers)
        if burst is None:
            burst = getattr(getattr(p, "player", None), "burst_out", None)
        if isinstance(burst, list) and burst:
            info["burst"] = [tuple(x) for x in burst]
        for t in (thinks[n_th:] if thinks is not None else ()):
            stopped = t.forks >= DEADLINE_MARK
            if stopped:
                n = t.forks % DEADLINE_MARK
                t.outcome = t.outcome.replace(f"({t.forks} forks", f"({n} forks") + " [deadline]"
                t.forks = n
            info["thinks"].append([t.kind, int(t.forks), int(t.ticks), round(t.wall_s * 1000.0, 1), stopped,
                                   t.outcome[:120]])
        cl = getattr(p, "cycle_log", None)
        if cl is not None:
            for i in range(n_cy, len(cl)):
                tick, spent = cl[i]
                cl[i] = (tick, tuple((k, int(f) % DEADLINE_MARK, int(tk)) for k, f, tk in spent))
        for rec in (getattr(p, "rush_events", ()) or ())[max(0, n_ev - 2):]:
            if isinstance(rec.get("kill_forks"), int):
                rec["kill_forks"] %= DEADLINE_MARK
            for v in rec.get("vuln", ()) or ():
                if isinstance(v.get("forks"), int):
                    v["forks"] %= DEADLINE_MARK
        # think_mode="deferred" (branch live-async): this act's submitted and finished / cancelled thinks
        info["thinks_launched"] = [[t.query_id, t.kind, int(t.launch_tick), int(t.ready_tick)]
                                   for t in (getattr(p, "act_launched", ()) or ())]
        fin: list[list[Any]] = []
        pool: dict[str, Any] = {}
        for t, tm, d in getattr(p, "act_finished", ()) or ():
            fin.append([t.query_id, t.kind, int(t.launch_tick), int(t.ready_tick), tm.finish_tick, tm.late_ticks,
                        tm.run_ms, tm.wait_ms, d.get("forks"), d.get("ticks"), bool(tm.stopped), bool(tm.cancelled)])
            for k, v in (d.get("pool") or {}).items():
                pool[k] = round(pool.get(k, 0) + v, 4) if isinstance(v, float) else pool.get(k, 0) + v
        info["thinks_finished"] = fin
        info["pool"] = pool or None
        # [live-urgency] the decision side's urgency tag of each action (``SearchPlayer.urgency_of``; None: untagged)
        info["urgency"] = [self.urgency_of(a) for a in out]
        return out, info

    def urgency_of(self, action: Any) -> dict[str, Any] | None:
        """[live-urgency] The player's urgency tag of ``action`` (``SearchPlayer.urgency_of``: ``urgency`` routine /
        urgent, ``why``, ``trigger_tick``, ``rush_class``), None for a player without tags."""
        f = getattr(self.player, "urgency_of", None)
        return f(action) if callable(f) else None


def _urgency_mark(tag: Mapping[str, Any] | None, obs_tick: int, ticks_per_s: float, frame_age_s: float
                  ) -> dict[str, Any] | None:
    """[live-urgency] The executor's mark of one action from the decision side's tag (``trigger_tick`` in game
    ticks): its trigger's age now, in s (the ticks from the trigger to the decision's frame at the game's speed, plus
    the frame's age on the loop clock; ``screen.actuator.Urgency.coerce``). None: no tag."""
    if not tag:
        return None
    out = {"urgency": str(tag.get("urgency") or "routine"), "why": str(tag.get("why") or "")}
    if tag.get("rush_class"):
        out["rush_class"] = str(tag["rush_class"])
    trig = tag.get("trigger_tick")
    if out["urgency"] == "urgent" and trig is not None:
        out["trigger_age_s"] = round(max(0, int(obs_tick) - int(trig)) / float(ticks_per_s)
                                     + max(0.0, float(frame_age_s)), 6)
    # [live-deadline] a fix need's needed_by, a reaction's scan forecast first leak: s from now (negative: past)
    dl = tag.get("deadline_tick")
    if out["urgency"] == "urgent" and dl is not None:
        out["deadline_in_s"] = round((int(dl) - int(obs_tick)) / float(ticks_per_s) - max(0.0, float(frame_age_s)), 6)
    return out


def _takes_gap(enactor: Any) -> bool:
    """Whether ``enactor.submit`` takes the decision's gap (``gap_s``: the kill burst's schedule)."""
    import inspect

    try:
        return "gap_s" in inspect.signature(enactor.submit).parameters
    except (TypeError, ValueError, AttributeError):
        return False


def _tower_type(obs: Any, tower_id: Any) -> str | None:
    """The type of our tower ``tower_id`` on the decision's Observation (None: not on our board / hidden)."""
    for t in (getattr(getattr(obs, "my_board", None), "towers", None) or ()):
        if getattr(t, "id", None) == tower_id:
            return str(getattr(t, "type_name", "")) or None
    return None


def _guard_verdict(action: Any, obs: Any) -> str:
    """The enactor guard on one action:

    * ``"free"``: not a guarded kind (:data:`GUARDED_KINDS`): CollectAt, SetTargeting, TowerCommand, UseAbility (no
      cash outlay, no board change the planner prices), the hand aim, and the rest;
    * ``"farm"``: a PlaceTower / UpgradeTower of an eco type (``reactions.ECO_TOWERS``) without a valid token: submitted (exempt), counted as ``guard_farm``;
    * ``"ok"``: a guarded action with a valid plan token (``decision_core.player.token_of`` / ``verify``);
    * ``"refused"``: a guarded action without one (or the invariants module missing: the guard is absolute)."""
    kind = type(action).__name__
    if kind not in GUARDED_KINDS:
        return "free"
    from bloonsim.decision_core.player import token_of, verify

    tok = token_of(action)
    if tok is not None and verify(action, tok):
        return "ok"
    towers = {int(t.id): t for t in (getattr(getattr(obs, "my_board", None), "towers", None) or ())
              if getattr(t, "id", None) is not None}
    if is_farm_action(action, None, towers=towers):
        return "farm"
    return "refused"


def is_farm_action(a: Any, gd: Any = None, towers: Mapping[int, Any] | None = None) -> bool:
    """A PlaceTower / UpgradeTower of an ``ECO_TOWERS`` type (an UpgradeTower needs ``towers``: id -> tower)."""
    from bloonsim.economy.sells import ECO_TOWERS

    k = type(a).__name__
    if k == "PlaceTower":
        return str(a.tower) in ECO_TOWERS
    if k == "UpgradeTower" and towers is not None:
        t = towers.get(int(a.tower_id))
        return t is not None and str(getattr(t, "type_name", "")) in ECO_TOWERS
    return False


def _guard_target(action: Any, obs: Any) -> str:
    """The note's ``<tower / bloonset / power>`` of a refused action (a tower action: ``#id`` and its type)."""
    for attr in ("tower", "bloonset", "power"):
        v = getattr(action, attr, None)
        if v is not None:
            return str(v)
    tid = getattr(action, "tower_id", None)
    if tid is None:
        return ""
    typ = _tower_type(obs, tid)
    return f"#{tid}" + (f" {typ}" if typ else "")


def _spot_margin(lp: Any) -> float:
    """[live-log-gaps] The scored-spot margin the loop's player places with (``LivePlayer.player.spot_margin``, or
    the player's own; 0.0 for a player without one, e.g. the probe)."""
    v = getattr(getattr(lp, "player", None), "spot_margin", None)
    if v is None:
        v = getattr(lp, "spot_margin", None)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def make_search_player(gd: Any, index: int, info: Any, *, preset_name: str = "default", workers: int = 2,
                       clock: Callable[[], float] = time.monotonic, overrides: dict[str, Any] | None = None,
                       decider: Any = None, log_sink: Any = None, match_id: str | None = None,
                       seed: int | None = None, think_mode: str | None = None,
                       echo: Callable[[str], None] | None = print, spot_margin: float = 0.0,
                       net: str | None = None) -> LivePlayer:
    """The loop's player: ``decision_core.player.make_plan_player`` (the plan bot; it forks in the decider's
    thread; ``net``: the network's player on that weights file instead), ``log_sink`` getting its ``plan/1`` records,
    reset with ``info`` (``match.match.match_info`` of the importer's state). ``preset_name`` / ``workers`` /
    ``clock`` / ``overrides`` / ``decider`` / ``think_mode`` / ``spot_margin`` are ignored (kept so ``live.run`` and
    the trace replays call it unchanged)."""
    from bloonsim.decision_core.player import make_plan_player

    return make_plan_player(gd, index, info, log_sink=log_sink, match_id=match_id, seed=seed, echo=echo, net=net)


# ------------------------------------------------------------------------------------------------------------------
# the latency log
# ------------------------------------------------------------------------------------------------------------------
def _q(xs: Sequence[float], p: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    k = (len(s) - 1) * p
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 2)


def dist(xs: Sequence[float]) -> dict[str, Any]:
    xs = [float(x) for x in xs if x is not None]
    return {"n": len(xs), "p50": _q(xs, 0.5), "p95": _q(xs, 0.95), "max": round(max(xs), 2) if xs else None}


class LatencyLog:
    """One JSON row per decision (:data:`LATENCY_FIELDS`), kept in memory for the summary and appended to ``path``
    (JSON lines) when given. ``session``: when set, every row's ``session`` field (``live.run``'s session id)."""

    def __init__(self, path: str | None = None) -> None:
        self.path = path
        self.rows: list[dict[str, Any]] = []
        self._fh: Any = open(path, "w", encoding="utf-8") if path else None
        self._lock = threading.Lock()
        self.session: str | None = None

    def write(self, row: dict[str, Any]) -> None:
        if self.session is not None:
            row = {"session": self.session, **row}
        with self._lock:
            self.rows.append(row)
            if self._fh is not None:
                self._fh.write(json.dumps(row, default=str) + "\n")
                self._fh.flush()

    def close(self) -> None:
        with self._lock:
            if self._fh is not None:
                self._fh.close()
                self._fh = None

    def summary(self) -> dict[str, Any]:
        rows = list(self.rows)
        ev = [r for r in rows if r["kind"] == "event"]
        rush = [r for r in ev if r.get("rush_event")]
        fin = [e for r in rows for e in (r.get("thinks_finished") or ())]
        done = [e for e in fin if not e[11]]
        pool: dict[str, Any] = {}
        for r in rows:
            for k, v in (r.get("pool") or {}).items():
                pool[k] = round(pool.get(k, 0) + v, 4) if isinstance(v, float) else pool.get(k, 0) + v
        deferred = {
            "think_run_ms": dist([e[6] for e in done if e[6] is not None]),
            "think_wait_ms": dist([e[7] for e in done if e[7] is not None]),
            "late_ticks_periodic": dist([e[5] for e in done if e[1] in PERIODIC_KINDS and e[5] is not None]),
            "late_ticks_event": dist([e[5] for e in done if e[1] not in PERIODIC_KINDS and e[5] is not None]),
            "thinks_late": sum(1 for e in done if e[5]), "thinks_cancelled": sum(1 for e in fin if e[11]),
            # the runner's time stop (ready + late_stop_ticks | late_stop_event_ticks): a partial verdict; the
            # inline "thinks_stopped" below counts only the inline deadline. By kind: a rush event supersedes the
            # periodic thinks in flight and an earlier event think not yet applied (by design, as inline drops _due)
            "thinks_time_stopped": sum(1 for e in done if e[10]),
            "thinks_by_kind": {k: {"finished": sum(1 for e in done if e[1] == k),
                                   "time_stopped": sum(1 for e in done if e[1] == k and e[10]),
                                   "cancelled": sum(1 for e in fin if e[1] == k and e[11])}
                               for k in sorted({e[1] for e in fin})},
            "pool": pool or None}
        return {
            "decisions": len(rows), "periodic": len(rows) - len(ev), "event": len(ev), "rush_events": len(rush),
            "frame_age_ms": dist([r["frame_age_ms"] for r in rows]),
            "think_ms": dist([r["think_ms"] for r in rows]),
            "think_ms_periodic": dist([r["think_ms"] for r in rows if r["kind"] == "periodic"]),
            "think_ms_event": dist([r["think_ms"] for r in ev]),
            "dispatch_ms": dist([r["dispatch_ms"] for r in rows]),
            "queue_ms": dist([r["queue_ms"] for r in rows]),
            "issue_delay_ms": dist([r["issue_delay_ms"] for r in rows if r.get("issue_delay_ms") is not None]),
            "send_to_decision_ms": dist([r["send_to_decision_ms"] for r in ev]),
            "send_to_decision_ms_rush": dist([r["send_to_decision_ms"] for r in rush]),
            "send_to_action_ms": dist([r["send_to_action_ms"] for r in ev if r.get("send_to_action_ms") is not None]),
            "send_seen_to_decision_ms": dist([r["send_seen_to_decision_ms"] for r in ev]),
            "deadline_hits": sum(1 for r in rows if r.get("deadline_hit")),
            "deadline_hits_event": sum(1 for r in ev if r.get("deadline_hit")),
            "overrun_ms": dist([r["overrun_ms"] for r in rows if r.get("overrun_ms")]),
            "preempted": sum(1 for r in rows if r.get("preempted")),
            "thinks": sum(len(r.get("thinks") or ()) for r in rows),
            "thinks_stopped": sum(1 for r in rows for t in (r.get("thinks") or ()) if t[4]),
            "actions": sum(r["actions"] for r in rows), "errors": sum(1 for r in rows if r.get("error")),
            # the enactor guard (LiveLoop._issue)
            "guard_refused": sum(int(r.get("guard_refused") or 0) for r in rows),
            "guard_farm": sum(int(r.get("guard_farm") or 0) for r in rows),
            **deferred,
        }


# ------------------------------------------------------------------------------------------------------------------
# the loop
# ------------------------------------------------------------------------------------------------------------------
# ``CLIENT_ONLY_FIELDS`` / ``fork_overrides`` / ``fork_base`` live in ``live.state`` (the state contract) and are
# imported above under their old names


class LiveLoop:
    """The real-time loop (module docstring). ``feed``: a ``MemoryFeed`` / ``ReplayFeed`` (``step``, ``importer``,
    ``player``); ``player``: a :class:`LivePlayer` (or anything with ``decide(req) -> (actions, info)``; it reads
    ``req.state``, the ``live.state.GameState``); ``actuator``: the enactment side, an ``live.enact.Enactor``
    (anything else goes through ``enact.as_enactor``: None = :class:`DryRunActuator`, a ``ScreenActuator`` = a
    ``MemoryEnactor``, an older actuator = ``ActuatorEnactor``), kept as ``enactor``; ``clock``: the feed's clock
    (wall time live; a :class:`TickClock` with ``realtime=False``).

    The loop talks to the enactment side only through the protocol: ``submit`` (decider thread), ``observe`` +
    ``poll`` on every frame (loop thread), ``pending`` (an aim waits for an idle queue), ``capabilities`` (whether a
    Mortar can be aimed). Each polled result goes into the next latency row's ``enact`` and the summary's ``enact``
    block, and by status: ``ok`` nothing; ``failed`` the reason is logged (the next Observation shows the board);
    ``refused`` the action's (kind, target) (``enact.action_key``) is held back for ``refuse_decisions`` decisions
    (a game-rule refusal, ``detail["rejected"]``, is not: the player sees it in ``action_results``); ``dropped``
    logged.

    [dec-reactions] Every result (every status) is also handed to the player (``LivePlayer.note_results`` -> before
    its next act ``SearchPlayer.enact_results``): the decision side's failure memory
    (``decision.player.EnactMemory``) picks the alternative (another spot, another tower, another set, no placement
    for a while, never an unsupported kind again, a game-rule refusal only once the State shows its precondition), so
    a failed action is never repeated blindly. And the loop stops submitting (every action of the decision dropped,
    the row's ``stopped``, one note per cause) once the match is over, our lives or the opponent's are 0, the enactor
    is disarmed (its ``disarmed`` or a ``dropped: disarmed`` result) or ``stop_fn()`` returns a reason (e.g. the
    opponent-disconnected dialog seen on the UI tree).

    ``period_ticks``: the dispatch cadence (None: ``league.game.BOT_PERIOD_TICKS``, the ladder game's); a periodic decision's deadline is the next decision
    frame's expected arrival (its frame's build time + ``period_ticks`` / 60 s / speed, or ``deadline_s`` after
    dispatch when given). ``event_deadline_s``: a send-triggered decision's deadline after the send frame was built.
    ``preempt``: a new send cancels a running periodic decision."""

    def __init__(self, feed: Any, player: Any, actuator: Any = None, clock: Callable[[], float] | None = None, *,
                 period_ticks: int | None = None, realtime: bool = True, deadline_s: float | None = None,
                 event_deadline_s: float = 0.4, preempt: bool = True, log_path: str | None = None,
                 step_timeout: float = 5.0, fork_config: dict[str, Any] | None = None,
                 warm_up: bool = True, think_mode: str | None = None, aim: Any = None,
                 screen_probe: Any = None, refuse_decisions: int = REFUSE_DECISIONS,
                 stop_fn: Callable[[], str | None] | None = None, transactions: bool | None = None) -> None:
        self.feed = feed
        self.player = player
        #: [dec-reactions] ``fn() -> reason | None``: while it returns a reason nothing is submitted (the
        #: opponent-disconnected dialog, a navigator that knows the match is left); None = no such hook
        self.stop_fn = stop_fn
        self._disarmed: str | None = None
        self.stop_notes: list[str] = []
        self.stopped_actions = 0
        #: [live-aim-act] the hand aim (``live.aim.AimPolicy``, :meth:`_aims`) issued after the player's decide:
        #: None = built at the first decision when our loadout has a Dartling / Mortar (the feed importer's map),
        #: False = off
        self.aim = aim
        self.clock = clock or getattr(feed, "clock", time.monotonic)
        self.enactor: Any = as_enactor(actuator, self.clock)
        #: [live-loadout-line] read once right after the match's first PlaceTower is submitted (``fn() -> dict``):
        #: the summary's
        #: ``screen_at_first_place`` (the session summary's ``loop`` block), done on the enactment side
        #: (``enact.ScreenProbeEnactor`` around the enactor). None = ``enact.default_screen_probe()`` (the dylib's
        #: screen segment, read-only) when ``realtime``, else off; False = off
        if screen_probe is None and realtime:
            screen_probe = default_screen_probe()
        self.screen_probe = screen_probe or None
        self._probe: ScreenProbeEnactor | None = None
        if self.screen_probe is not None:
            self._probe = ScreenProbeEnactor(self.enactor, self.screen_probe)
            self.enactor = self._probe
        self.actuator = self.enactor  # the old name
        #: [W8] the transactional enactor (``live.transaction.Runner``): every decision's paced actions go out as one
        #: transaction, never re-issued or superseded by the next decision (:meth:`_act`). ``transactions`` None:
        #: on when the enactor takes the decision's gap (``MemoryEnactor`` live), off for the test doubles (the old
        #: per-action ``_issue`` path, kept importable)
        self._tx_lock = threading.Lock()
        self.tx_runner: Any = None
        use_tx = _takes_gap(self.enactor) if transactions is None else bool(transactions)
        if use_tx:
            from bloonsim.live.transaction import Runner

            self.tx_runner = Runner(self.enactor, self.clock,
                                    ticks_per_s=TICKS_PER_SECOND * float(getattr(feed, "speed", 1.0) or 1.0),
                                    log=self._tx_note, on_unsent=self._tx_unsent, on_partial=self._tx_partial)
        self.tx_started = 0
        self.tx_held = 0
        #: transactions the Runner ended with no step sent, not yet handed to the player (decider thread:
        #: :meth:`_flush_unsent`): (token, why)
        self._unsent: list[tuple[str, str, Any]] = []
        #: every decision the player was told never ran: {"token", "why", "undone"}
        self.not_enacted: list[dict[str, Any]] = []
        self.tx_steps: list[Any] = []  # every final StepResult
        #: refused (kind, target) -> the last decision seq it is held back for (:meth:`on_results`)
        self.refuse_decisions = max(0, int(refuse_decisions))
        self._refused: dict[tuple[str, Any], int] = {}
        self._res_lock = threading.Lock()
        self._res_rows: list[list[Any]] = []  # polled results not yet in a latency row
        self.results: list[ActionResult] = []  # every polled result, in poll order
        self.result_notes: list[str] = []  # failed / refused / dropped, one line each
        if period_ticks is None:  # the ladder game's observation period: the player schedules its own thinks
            from bloonsim.league.game import BOT_PERIOD_TICKS as period_ticks
        self.period_ticks = max(1, int(period_ticks))
        self.realtime = bool(realtime)
        self.deadline_s = deadline_s
        self.event_deadline_s = float(event_deadline_s)
        self.preempt = bool(preempt)
        self.step_timeout = float(step_timeout)
        #: ``run`` calls the player's ``warm_up`` (``LivePlayer.warm_up``: exact caches, no think) on the importer's
        #: state before the loop's clock starts; ``warm_up_ms`` / ``warm_up_error`` in the summary
        self.warm_up = bool(warm_up)
        self.warm_up_ms: float | None = None
        self.warm_up_error: str | None = None
        self.warm_player_ms: float | None = None  # live-warm: the player's part, then the fork pool's
        self.warm_pool_ms: float | None = None
        self.warm_pool_workers_ms: list[float] | None = None
        #: extra ``MatchConfig`` fields replaced on every fork base, after :func:`fork_overrides` (which always clears
        #: ``spectator`` / ``sandbox`` / ``local_slot``: :func:`fork_base`); usually empty
        self.fork_config = dict(fork_config or {})
        self.log = LatencyLog(log_path)
        self.speed = float(getattr(feed, "speed", 1.0) or 1.0)
        self.forks: DeadlineForks | None = getattr(player, "forks", None)
        if hasattr(player, "issue"):
            player.issue = self._issue_early
        # think_mode (branch live-async): None = the player's SearchConfig.think_mode, else "deferred"; deferred, no
        # deadline is armed (the act never forks) and the player's ThreadRunner gets the lockstep flag and the clock
        sp = getattr(player, "player", None)
        mode_p = getattr(getattr(sp, "scfg", None), "think_mode", None)
        if think_mode is None:
            think_mode = mode_p or "deferred"
        elif mode_p is not None and think_mode != mode_p:
            raise ValueError(f"LiveLoop(think_mode={think_mode!r}) but the player's think_mode is {mode_p!r} "
                             f"(make_search_player(think_mode=...))")
        if think_mode not in ("inline", "deferred"):
            raise ValueError(f"think_mode must be 'inline' or 'deferred', got {think_mode!r}")
        self.think_mode = think_mode
        self._anchor: tuple[int, float] | None = None  # (tick, source time) of the newest frame: tick_time
        self.runner: Any = getattr(sp, "think_runner", None)
        if think_mode == "deferred" and self.runner is not None and hasattr(self.runner, "lockstep"):
            self.runner.lockstep = not self.realtime
            self.runner.clock = self.clock
            if getattr(self.runner, "tick_time", None) is None:
                self.runner.tick_time = self._tick_time
        self._q: queue.Queue = queue.Queue()
        self._idle = threading.Event()
        self._idle.set()
        self._running: DecisionRequest | None = None
        self._thread: threading.Thread | None = None
        self._seq = 0
        self._last_tick: int | None = None
        self._next_tick: int | None = None
        self._pending_send: dict[str, Any] | None = None
        self.frames = 0
        self.frame_ms: list[float] = []  # loop thread: feed step (import + build) + detection + dispatch, per frame
        self.sends_seen = 0
        self._heads: Any = None  # reactions.IntervalHeads (M6: waves of unknown first tick), made at the first frame
        self.errors: list[str] = []
        self._fails = 0  # the decider's failed calls in a row
        self.t_start: float | None = None
        self.t_end: float | None = None
        self.first_tick: int | None = None
        self.last_tick: int | None = None
        #: [live-log-gaps] the loop clock when :meth:`run` handed the first / the newest frame to :meth:`on_frame`:
        #: the real-time comparison of :meth:`summary` runs over this span, not to ``t_end`` (which includes the
        #: feed's idle wait after the last frame)
        self.t_first_frame: float | None = None
        self.t_last_frame: float | None = None

    def _tick_time(self, tick: int) -> float:
        """An engine tick on the loop clock, from the newest stamped frame (the think runner's time stop)."""
        a = self._anchor
        if a is None:
            return math.inf
        return a[1] + (int(tick) - a[0]) / (TICKS_PER_SECOND * self.speed)

    # ---- decider thread ----
    def _start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._decider, name="LiveLoop-decider", daemon=True)
            self._thread.start()

    def _decider(self) -> None:
        while True:
            req = self._q.get()
            if req is None:
                return
            try:
                self._decide(req)
                self._fails = 0
            except BaseException as e:  # noqa: BLE001 - the loop must survive a bad decision
                err = f"{type(e).__name__}: {e}"
                self.errors.append(err)
                self._fails += 1
                echo = getattr(self.player, "echo", None) or print
                echo(f"decision d{req.seq} failed: {err}")
                if self._fails >= 3:
                    echo(f"the decider fails every call ({self._fails} in a row)")
            finally:
                self._running = None
                self._idle.set()

    @property
    def screen_at_first_place(self) -> dict[str, Any] | None:
        """The screen at the match's first PlaceTower (``enact.ScreenProbeEnactor.record``; None: not yet / off)."""
        return self._probe.record if self._probe is not None else None

    def _held_back(self, action: Any, seq: int) -> bool:
        """``action``'s (kind, target) was refused within the last ``refuse_decisions`` decisions."""
        with self._res_lock:
            until = self._refused.get(action_key(action))
        return until is not None and seq <= until

    def _stop_reason(self, obs: Any) -> str | None:
        """[dec-reactions] Why nothing may be submitted now (None: submit)."""
        if self._disarmed is None:
            try:
                d = getattr(self.enactor, "disarmed", None)
            except Exception:  # noqa: BLE001 - a wrapper's pass-through without the attribute
                d = None
            if callable(d):
                d = d()
            if isinstance(d, str) and d:
                self._disarmed = f"the enactor is disarmed: {d}"
        if self._disarmed is not None:
            return self._disarmed
        if bool(getattr(obs, "match_over", False)):
            return "the match is over"
        lives = getattr(getattr(obs, "me", None), "lives", None)
        if isinstance(lives, (int, float)) and lives <= 0:
            return "our lives are 0"
        opp = getattr(getattr(obs, "opponent", None), "lives", None)
        if isinstance(opp, (int, float)) and opp <= 0:
            return "the opponent's lives are 0"
        if self.stop_fn is not None:
            try:
                why = self.stop_fn()
            except Exception as e:  # noqa: BLE001 - a broken hook stops the input, never the loop
                why = f"stop hook error {type(e).__name__}: {e}"
            if why:
                return f"stop hook: {why}"
        return None

    def _issue(self, actions: Sequence[Any], req: DecisionRequest, early: bool,
               burst: Sequence[Sequence[Any]] | None = None,
               tags: Sequence[Mapping[str, Any] | None] | None = None) -> None:
        """Hand ``actions`` to the enactor (``Enactor.submit`` never blocks), except those held back by a recent
        refusal (counted in the row's ``held``); none at all while :meth:`_stop_reason` gives a reason (the row's
        ``stopped``; one note per reason). ``burst``: the decision's kill-burst schedule (``SearchPlayer.burst_out``,
        [live-caps-pro]): its actions go with their scheduled gaps (``live.actuate.burst_gaps``, the enactor's
        ``gap_s``), every other action's gap is sampled by the executor.

        ``tags`` ([live-urgency]): the decision side's urgency tag per action (``info["urgency"]``; None: asked of the
        player, ``LivePlayer.urgency_of``). Before its submit each action's tag goes to the enactor's ``tag`` (the
        executor's mark: ``screen.actuator.Urgency``), its trigger tick turned into the trigger's age now: an urgent
        order goes on the pros' reaction timing from its trigger, a routine one on the pair gaps (a burst's later
        inputs keep their scheduled ``gap_s``). ``urgent_n``: the urgent actions submitted (the row's ``urgent``).

        **The enactor guard** (no knob):
        a PlaceTower / UpgradeTower / SellTower / SendBloons / ActivatePower is submitted only with a valid plan token
        of the root's decision (``search.root.token_of`` / ``verify``: the root stamps its
        ``Decision.first_step``). Exempt, submitted without one: CollectAt, SetTargeting, TowerCommand, UseAbility
        (free: no cash outlay, nothing the planner prices) and every other unguarded kind (the hand aim), and a
        PlaceTower / UpgradeTower of an eco type (``reactions.ECO_TOWERS``;
        counted in ``guard_farm``). A refused action is never submitted: ``req.guard_refused`` (the row's
        ``guard_refused``, the summary's total) and one note per (decision, action kind) in ``result_notes`` and the
        row's ``guard``: ``t<tick> d<seq> guard: refused <Action>(<target>) (no plan token)``. The early path
        (:meth:`_issue_early`) and the kill burst (``burst``: the refused action's gap is skipped with it, the
        others keep theirs) go through the same check."""
        tick = int(req.obs.tick)
        if actions:
            why = self._stop_reason(req.obs)
            if why is not None:
                req.stopped = why
                req.stopped_n += len(actions)
                with self._res_lock:
                    self.stopped_actions += len(actions)
                    if why not in self.stop_notes:
                        self.stop_notes.append(why)
                        self.result_notes.append(f"t{tick} d{req.seq} stopped submitting: {why}")
                return
        gaps: list[Any] = [None] * len(actions)
        if burst:
            from bloonsim.live.enact import burst_gaps

            gaps = burst_gaps(list(actions), burst, ticks_per_s=TICKS_PER_SECOND * float(self.speed or 1.0))
        tag_fn = getattr(self.enactor, "tag", None)
        if not callable(tag_fn):
            tag_fn = None
        if tags is None or len(tags) != len(actions):
            src = getattr(getattr(self, "player", None), "urgency_of", None)
            tags = [src(a) for a in actions] if callable(src) else [None] * len(actions)
        tps = TICKS_PER_SECOND * float(getattr(self, "speed", 1.0) or 1.0)
        t_src = getattr(req, "t_frame_source", None)
        frame_age = 0.0 if t_src is None else max(0.0, self.clock() - float(t_src))
        for a, gap, tag in zip(actions, gaps, tags):
            verdict = _guard_verdict(a, req.obs)
            if verdict == "refused":
                self._guard_refuse(a, req, tick)
                continue
            if verdict == "farm":
                req.guard_farm = int(getattr(req, "guard_farm", 0) or 0) + 1
            if self._held_back(a, req.seq):
                req.held += 1
                continue
            mark = _urgency_mark(tag, int(req.obs.tick), tps, frame_age)
            if tag_fn is not None and mark is not None:
                tag_fn(a, mark)
            if mark is not None and mark["urgency"] == "urgent":
                req.urgent_n = int(getattr(req, "urgent_n", 0) or 0) + 1
            if gap is not None and _takes_gap(self.enactor):
                self.enactor.submit(a, tick=tick, obs=req.obs, decision=req.seq, early=early, gap_s=gap)
            else:  # no schedule, or an enactor without the decision's gap: sampled
                self.enactor.submit(a, tick=tick, obs=req.obs, decision=req.seq, early=early)
            req.issued.append(self.clock())
            req.early += 1 if early else 0

    def _guard_refuse(self, action: Any, req: Any, tick: int) -> None:
        """One guard refusal (:meth:`_issue`): counted on the request, one note per (decision, action kind)."""
        req.guard_refused = int(getattr(req, "guard_refused", 0) or 0) + 1
        kind = type(action).__name__
        seen = getattr(req, "guard_notes", None)
        if seen is None:
            seen = []
            req.guard_notes = seen
        if any(f" guard: refused {kind}(" in n for n in seen):
            return
        note = f"t{tick} d{req.seq} guard: refused {kind}({_guard_target(action, req.obs)}) (no plan token)"
        seen.append(note)
        lock = getattr(self, "_res_lock", None)
        notes = getattr(self, "result_notes", None)
        if notes is None:
            return
        if lock is None:
            notes.append(note)
        else:
            with lock:
                notes.append(note)

    def _issue_early(self, actions: Sequence[Any]) -> None:
        req = self._running
        if req is not None:
            if self.tx_runner is not None:  # [W8] an early order is a transaction too (never superseded)
                req.early += len(actions)
                self._act(actions, req, {})
            else:
                self._issue(actions, req, True)

    def _tx_note(self, line: str) -> None:
        with self._res_lock:
            self.result_notes.append(line)

    def _not_enacted(self, token: str | None, why: str = "") -> None:
        """The decision whose token is ``token`` never ran (its transaction held behind a running one, dropped
        before any step, or ended in the Runner with no step sent): the player (or the player a ``LivePlayer``
        wraps) forgets that decision (``decision_core.player.TablesPlayer.not_enacted(token)``; other players lack
        it). No token (actions no decision stamped): nothing. Decider thread only. A failure is noted, never
        raised."""
        if not token:
            return
        p = getattr(self, "player", None)
        fn = getattr(p, "not_enacted", None)
        if fn is None:
            fn = getattr(getattr(p, "player", None), "not_enacted", None)
        if not callable(fn):
            return
        try:
            undone = fn(str(token))
        except Exception as e:  # noqa: BLE001 - the match goes on
            self._tx_note(f"not_enacted: {type(e).__name__}: {e}")
            return
        self.not_enacted.append({"token": str(token), "why": str(why), "undone": bool(undone)})
        self._tx_note(f"not_enacted {token}: {why} (core memory undone: {bool(undone)})")

    def _tx_unsent(self, tx: Any, why: str) -> None:
        """``Runner.on_unsent`` (loop or decider thread, under ``_tx_lock``): queued for the decider thread."""
        with self._res_lock:
            self._unsent.append((str(getattr(tx, "token", "") or ""), f"tx {tx.id} ended with no step sent: {why}",
                                 None))

    def _tx_partial(self, tx: Any, why: str, idx: Sequence[int]) -> None:
        """``Runner.on_partial``: the steps ``idx`` of ``tx`` never went out (the rest did): queued likewise."""
        acts = tuple(tx.steps[i].action for i in idx)
        with self._res_lock:
            self._unsent.append((str(getattr(tx, "token", "") or ""),
                                 f"tx {tx.id} steps {list(idx)} never went out: {why}", acts))

    def _flush_unsent(self) -> None:
        """Decider thread: a transaction the Runner ended with no step sent goes to :meth:`_not_enacted`; one that
        sent only part, its steps that never went out to the player's ``not_run`` (the core undoes the memory
        only those steps carried)."""
        with self._res_lock:
            todo, self._unsent = self._unsent, []
        for token, why, acts in todo:
            if acts is None:
                self._not_enacted(token, why)
            else:
                self._not_run(token, acts, why)

    def _not_run(self, token: str | None, actions: Sequence[Any], why: str) -> None:
        if not token:
            return
        p = getattr(self, "player", None)
        fn = getattr(p, "not_run", None)
        if fn is None:
            fn = getattr(getattr(p, "player", None), "not_run", None)
        if not callable(fn):
            return
        try:
            keys = fn(str(token), list(actions))
        except Exception as e:  # noqa: BLE001 - the match goes on
            self._tx_note(f"not_run: {type(e).__name__}: {e}")
            return
        self.not_enacted.append({"token": str(token), "why": str(why), "undone": list(keys or ()), "partial": True})
        self._tx_note(f"not_run {token}: {why} (core memory undone: {list(keys or ())})")

    def _act(self, actions: Sequence[Any], req: DecisionRequest, info: Mapping[str, Any]) -> None:
        """[W8] A decision's actions: collects and the hand aim (``transaction.UNPACED_KINDS``) through
        :meth:`_issue`; every other action, after the stop rule, the enactor guard and the refusal hold-back of
        :meth:`_issue`, as ONE transaction (``info["transaction"]`` when the decision built it, else
        ``transaction.transaction_of`` with the kill burst's gaps, ``info["burst"]``) started on :attr:`tx_runner`
        only while it is idle: a running transaction is never re-issued or superseded (the decision's
        transaction is held, ``req.tx_held``, one ``tx: held`` note); ``info["tx_cancel"]`` (a reason: the root's P1 /
        P3 verdict flipped) cancels the running one first. Without a runner: :meth:`_issue` for everything."""
        info = info if isinstance(info, Mapping) else {}
        if self.tx_runner is None:
            self._issue(actions, req, False, burst=info.get("burst"), tags=info.get("urgency"))
            return
        from bloonsim.live.transaction import UNPACED_KINDS, Transaction, transaction_of

        tags = info.get("urgency")
        if tags is None or len(tags) != len(actions):
            src = getattr(getattr(self, "player", None), "urgency_of", None)
            tags = [src(a) for a in actions] if callable(src) else [None] * len(actions)
        loose = [(a, t) for a, t in zip(actions, tags) if type(a).__name__ in UNPACED_KINDS]
        paced = [(a, t) for a, t in zip(actions, tags) if type(a).__name__ not in UNPACED_KINDS]
        if loose:
            self._issue([a for a, _t in loose], req, False, tags=[t for _a, t in loose])
        tx = info.get("transaction")
        if not isinstance(tx, Transaction) and not paced:
            return
        tick = int(req.obs.tick)
        token = getattr(tx, "token", None)  # the decision's stamp (TablesPlayer: Decision.token)
        if token is None and paced:  # the actions' own stamp (PlanPlayer: ``search.root.stamp``)
            from bloonsim.search.root import token_of

            token = token_of(paced[0][0])
        why = self._stop_reason(req.obs)
        if why is not None:
            self._issue([a for a, _t in paced] or [s.action for s in tx.steps], req, False)  # counts the stop
            self._not_enacted(token, f"stopped: {why}")
            return
        tps = TICKS_PER_SECOND * float(getattr(self, "speed", 1.0) or 1.0)
        if not isinstance(tx, Transaction):
            gaps: list[Any] = [None] * len(paced)
            if info.get("burst"):
                from bloonsim.live.enact import burst_gaps

                gaps = burst_gaps([a for a, _t in paced], info["burst"], ticks_per_s=tps)
            keep, kgaps, ktags = [], [], []
            for (a, tag), g in zip(paced, gaps):
                verdict = _guard_verdict(a, req.obs)
                if verdict == "refused":
                    self._guard_refuse(a, req, tick)
                    continue
                if verdict == "farm":
                    req.guard_farm = int(getattr(req, "guard_farm", 0) or 0) + 1
                if self._held_back(a, req.seq):
                    req.held += 1
                    continue
                keep.append(a)
                kgaps.append(g)
                ktags.append(tag)
            if not keep:
                self._not_enacted(token, "every action refused by the guard or held back")
                return
            skipped = [a for a, _t in paced if not any(a is k for k in keep)]
            if skipped:  # never submitted: the player is told (it has no result to wait for)
                self._not_run(token, skipped, "refused by the guard or held back")
            tx = transaction_of(keep, tick, req.seq, gaps=kgaps, ticks_per_s=tps, token=token or "")
        else:
            ktags = [None] * len(tx.steps)
        with self._tx_lock:
            run = self.tx_runner.active()
            cancel = info.get("tx_cancel")
            urgent_next = False
            has_power = any(type(s.action).__name__ == "ActivatePower" for s in tx.steps)
            if run is not None and cancel:
                # Never cancel an already-running urgent reaction bundle (e.g. sell farm + upgrade 2/3 DB)
                # unless the new reaction activates an immediate defensive power (Tower Boost / Spikes).
                if run.id == getattr(self, "_tx_urgent_id", None) and not has_power:
                    cancel = None
                else:
                    self.tx_runner.cancel(run.id, str(cancel))
                    run = self.tx_runner.active()
                    # its steps in flight still finish: this urgent transaction runs right after them (Runner's one
                    # pending urgent slot; a newer urgent decision replaces it, the replaced one is reported unsent)
                    urgent_next = self.tx_runner.busy() and callable(getattr(self.tx_runner, "start_urgent", None))
            if self.tx_runner.busy() and not urgent_next:
                req.tx_held = tx.id
                self.tx_held += 1
                if run is not None and getattr(self, "_tx_held_note", None) != run.id:
                    self._tx_held_note = run.id
                    self._tx_note(f"t{tick} d{req.seq} tx: held {tx.id} behind running {run.id}")
                # the decision never ran: the player's core forgets it
                self._not_enacted(tx.token, f"held {tx.id} behind running {getattr(run, 'id', '?')}")
                return
            tag_fn = getattr(self.enactor, "tag", None)
            t_src = getattr(req, "t_frame_source", None)
            frame_age = 0.0 if t_src is None else max(0.0, self.clock() - float(t_src))
            is_urgent_tx = False
            for st, tag in zip(tx.steps, ktags):
                mark = _urgency_mark(tag, tick, tps, frame_age)
                if callable(tag_fn) and mark is not None:
                    tag_fn(st.action, mark)
                if mark is not None and mark["urgency"] == "urgent":
                    req.urgent_n = int(getattr(req, "urgent_n", 0) or 0) + 1
                    is_urgent_tx = True
            self._tx_urgent_id = tx.id if is_urgent_tx else None
            if urgent_next:
                self.tx_runner.start_urgent(tx, req.obs, decision=req.seq)
                self._tx_note(f"t{tick} d{req.seq} tx: urgent {tx.id} ({cancel}) next after the in-flight steps of "
                              f"{getattr(run, 'id', '?')}")
            else:
                self.tx_runner.start(tx, req.obs, decision=req.seq)  # the actuation rows join this latency row
            self.tx_started += 1
        req.tx = tx.id
        req.issued.append(self.clock())

    def _actuator_idle(self) -> bool:
        return int(self.enactor.pending()) == 0

    def on_results(self, results: Sequence[ActionResult]) -> None:
        """The loop's reaction to the enactor's results (class docstring): ``refused`` holds the (kind, target) back
        until ``refuse_decisions`` decisions after the newest dispatched one; ``failed`` / ``dropped`` are logged."""
        if not results:
            return
        with self._res_lock:
            for r in results:
                self.results.append(r)
                self._res_rows.append(r.row())
                if r.status == "ok":
                    continue
                self.result_notes.append(f"t{r.ticket.tick} d{r.ticket.decision} {r.status} {r.action!r}: "
                                         f"{r.reason}")
                # a CollectAt refusal is per pickup (the actuator's hover cap): its key ("CollectAt", None) would
                # hold back every collect for refuse_decisions
                if r.status == "refused" and not r.detail.get("rejected") and self.refuse_decisions \
                        and type(r.action).__name__ != "CollectAt":
                    self._refused[action_key(r.action)] = self._seq + self.refuse_decisions
                if r.status == "dropped" and str(r.reason).startswith("disarmed") and self._disarmed is None:
                    self._disarmed = f"the enactor is disarmed: {r.reason}"
        note = getattr(self.player, "note_results", None)  # [dec-reactions] the decision side's failure memory
        if note is not None:
            note(list(results))

    def _take_result_rows(self) -> list[list[Any]]:
        with self._res_lock:
            out, self._res_rows = self._res_rows, []
        return out

    def _aims(self, obs: Any) -> list[Any]:
        """[live-aim-act] ``AimPolicy(obs)`` (one per match: ``LiveLoop`` is built per match; the map from the feed
        importer's match config) when our loadout has a manual-mode tower; else nothing. ``_decide`` asks only on a
        decision that issued nothing (early actions included) while the actuator is idle, so an aim (a pointer move
        and its verification, up to the verify timeout) never delays one of the player's actions in the queue; the
        next decision recomputes the point anyway."""
        if self.aim is False:
            return []
        if self.aim is None:
            from bloonsim.live.aim import AimPolicy, loadout_aims

            imp = getattr(self.feed, "importer", None)
            gd = getattr(imp, "gd", None)
            cfg = getattr(getattr(imp, "ctx", None), "config", None)
            if gd is None or cfg is None or not loadout_aims(gd, tuple(obs.me.loadout_towers or ())):
                self.aim = False
                return []
            from bloonsim.live.enact import AIM_MORTAR

            self.aim = AimPolicy(gd, cfg.map_name, mortars=AIM_MORTAR in self.enactor.capabilities())
        return list(self.aim(obs))

    def _decide(self, req: DecisionRequest) -> None:
        c = self.clock
        armed = self.forks is not None and self.think_mode == "inline"  # deferred: the act never forks
        if armed:
            req.token = self.forks.arm(req.deadline)
            if req.preempted:  # a send arrived between dispatch and arming
                self.forks.cancel(req.token)
        self._running = req
        t0 = c()
        err = None
        info: dict[str, Any] = {}
        acts: Sequence[Any] = ()
        aims: list[Any] = []
        try:
            self._flush_unsent()  # transactions that ended with no step sent: the player forgets their decisions
            acts, info = self.player.decide(req)
            if not acts and not req.issued and self._actuator_idle():  # aims never queue ahead of a real action
                aims = self._aims(req.obs)
                if aims:
                    acts = list(aims)
        except Exception as e:  # noqa: BLE001 - reported in the row
            err = f"{type(e).__name__}: {e}"
        finally:
            stops = self.forks.stops if armed else 0
            if armed:
                self.forks.disarm()
        t1 = c()
        if acts or (isinstance(info, dict) and info.get("transaction") is not None):
            self._act(acts, req, info if isinstance(info, dict) else {})
            self._flush_unsent()  # a running transaction this decision cancelled before any of its steps went out
        ms = 1000.0
        row: dict[str, Any] = {
            "seq": req.seq, "decision_id": info.get("decision_id", f"t{int(req.obs.tick)}"),
            "decision_logged": info.get("decision_logged"),
            "kind": req.kind, "tick": int(req.obs.tick), "since": int(req.since),
            "frame_age_ms": round(ms * (t0 - req.t_frame_source), 2),
            "frame_age_ticks": int(math.floor((t0 - req.t_frame_source) * TICKS_PER_SECOND * self.speed + 1e-9)),
            "dispatch_ms": round(req.dispatch_ms, 2), "queue_ms": round(ms * (t0 - req.t_dispatch), 2),
            "think_ms": round(ms * (t1 - t0), 2),
            "deadline_ms": None if req.deadline is None else round(ms * (req.deadline - t0), 2),
            "deadline_hit": bool(stops), "overrun_ms": None if req.deadline is None or req.deadline == -math.inf
            else round(max(0.0, ms * (t1 - req.deadline)), 2),
            "preempted": req.preempted, "actions": len(req.issued), "early": req.early, "aims": len(aims),
            "issue_delay_ms": round(ms * (req.issued[0] - t0), 2) if req.issued else None,
            "issue_age_ms": round(ms * (req.issued[0] - req.t_frame_source), 2) if req.issued else None,
            "thinks": info.get("thinks", []), "rush_event": bool(info.get("rush_event")),
            "think_mode": self.think_mode, "round": int(getattr(req.obs, "round", 0) or 0),
            "thinks_launched": info.get("thinks_launched", []), "thinks_finished": info.get("thinks_finished", []),
            "pool": info.get("pool"), "enact": self._take_result_rows(), "held": req.held,
            "stopped": req.stopped, "urgent": req.urgent_n,
            "guard_refused": req.guard_refused, "guard_farm": req.guard_farm, "guard": list(req.guard_notes),
            "tx": req.tx, "tx_held": req.tx_held,
        }
        if req.preempted:
            row["overrun_ms"] = None  # the deadline was moved to the send: no budget to overrun
        if req.send is not None:
            s = req.send
            row.update(send_tick=s["tick"], send_waves=s["waves"], send_t_source=round(float(s["t_source"]), 6),
                       send_to_decision_ms=round(ms * (t1 - s["t_source"]), 2),
                       send_to_action_ms=round(ms * (req.issued[0] - s["t_source"]), 2) if req.issued else None,
                       send_seen_to_decision_ms=round(ms * (t1 - s["t_built"]), 2),
                       send_seen_to_action_ms=round(ms * (req.issued[0] - s["t_built"]), 2) if req.issued else None)
        if err is not None:
            row["error"] = err
            self.errors.append(err)
        self.log.write(row)

    # ---- loop thread ----
    def _dispatch(self, st: Any, kind: str) -> None:
        c = self.clock
        imp = self.feed.importer
        tick = int(st.observation.tick)
        since = self._last_tick if self._last_tick is not None else max(0, tick - 1)
        t0 = c()
        gs = state_from_importer(imp, int(self.feed.player), int(since), fork_config=self.fork_config)
        obs, fork = gs.obs, gs.base
        t1 = c()
        send = None
        if kind == "event":
            send, self._pending_send = self._pending_send, None
            deadline = None if not self.realtime else send["t_built"] + self.event_deadline_s
        if self.think_mode == "deferred":
            deadline = None  # the act never forks: nothing to cut (the think runner has its own late stop)
        elif kind == "event":
            pass
        elif not self.realtime:
            deadline = None
        elif self.deadline_s is not None:
            deadline = t1 + float(self.deadline_s)
        else:
            deadline = st.t_built + self.period_ticks / (TICKS_PER_SECOND * self.speed)
        self._seq += 1
        req = DecisionRequest(seq=self._seq, kind=kind, obs=obs, fork=fork, since=int(since), deadline=deadline,
                              t_frame_source=st.t_capture_start, t_frame_built=st.t_built, t_dispatch=t1,
                              dispatch_ms=1000.0 * (t1 - t0), send=send)
        self._last_tick = int(obs.tick)
        self._next_tick = int(obs.tick) + self.period_ticks
        self._idle.clear()
        self._running = req
        self._q.put(req)

    def on_frame(self, st: Any) -> None:
        """One stamped frame from the feed (loop thread)."""
        obs = st.observation
        self.frames += 1
        tick = int(obs.tick)
        if self.first_tick is None:
            self.first_tick = tick
        self.last_tick = tick
        self._anchor = (tick, float(st.t_capture_start))
        self.enactor.observe(st)
        polled = self.enactor.poll()
        self.on_results(polled)
        if self.tx_runner is not None:  # [W8] verify / deadline / pace the running transaction on this frame
            with self._tx_lock:
                self.tx_steps.extend(self.tx_runner.on_frame(obs, polled))
                self.tx_steps.extend(self.tx_runner.poll())
        if self._heads is None:  # a head of unknown first tick (an interval spawn modifier, M6) is new once
            from bloonsim.opponent.instant import IntervalHeads

            self._heads = IntervalHeads(self.feed.importer.gd)
        new = [(int(e[0]), str(e[1])) for e in self._heads.entries(obs) if e[5]]
        if new:
            self.sends_seen += len(new)
            if self._pending_send is None:
                self._pending_send = {"tick": tick, "waves": new, "t_source": st.t_capture_start,
                                      "t_built": st.t_built}
            else:
                self._pending_send["waves"] = self._pending_send["waves"] + new
            run = self._running
            if (self.preempt and run is not None and run.kind == "periodic" and not run.preempted
                    and self.forks is not None and run.deadline is not None):
                # not armed yet (token 0): the decider cancels right after arming (_decide); armed meanwhile: cancel
                if run.token == 0:
                    run.preempted = True
                    if run.token != 0:
                        self.forks.cancel(run.token)
                else:
                    run.preempted = self.forks.cancel(run.token)
        if not self._idle.is_set():
            return
        if self._pending_send is not None:
            self._dispatch(st, "event")
        elif self._next_tick is None or tick >= self._next_tick:
            self._dispatch(st, "periodic")

    def _warm_up(self) -> None:
        """Before the clock: the player's ``warm_up`` on the importer's current state (an Observation built as a
        decision's would be, a fork with ``fork_config`` applied). Nothing a decision reads changes (the player's
        contract); a failure is kept in ``warm_up_error`` and the loop goes on.

        Then (branch ``live-warm``, G3 plan §3.8) the fork executor's workers: ``ForkPool.warm(fork, ticks=60)`` on
        the resolved executor behind :class:`DeadlineForks` when it has ``warm`` (each worker builds a strict
        ``Rollout`` of the fork and steps it: the map's static tables are compiled in every worker before the clock,
        not in the first think's first fork). ``warm_player_ms`` / ``warm_pool_ms`` (None: not run) and
        ``warm_pool_workers_ms`` (each worker's answer, in worker order); ``warm_up_ms`` is their sum."""
        imp = getattr(self.feed, "importer", None)
        w = getattr(self.player, "warm_up", None)
        if imp is None or w is None:
            return
        t0 = time.perf_counter()
        fork = None
        try:
            gs = state_from_importer(imp, int(self.feed.player), max(0, int(imp.ms.tick) - 1),
                                     fork_config=self.fork_config)
            fork = gs.base
            w(gs.obs, fork)
        except Exception as e:  # noqa: BLE001 - a cache warm-up never stops the loop
            self.warm_up_error = f"{type(e).__name__}: {e}"
        t1 = time.perf_counter()
        self.warm_player_ms = round(1000.0 * (t1 - t0), 2)
        inner = getattr(self.forks, "inner", None)
        warm = getattr(inner, "warm", None)
        if fork is not None and callable(warm):
            try:
                self.warm_pool_workers_ms = [round(float(x), 2) for x in warm(fork, ticks=60)]
            except Exception as e:  # noqa: BLE001 - a cold pool is slower, not wrong
                if self.warm_up_error is None:
                    self.warm_up_error = f"pool: {type(e).__name__}: {e}"
            self.warm_pool_ms = round(1000.0 * (time.perf_counter() - t1), 2)
        self.warm_up_ms = round(self.warm_player_ms + (self.warm_pool_ms or 0.0), 2)

    def run(self, *, max_ticks: int | None = None, seconds: float | None = None) -> dict[str, Any]:
        """Run until the feed ends (``ReplayFeed.done``), ``max_ticks`` engine ticks after the first frame or
        ``seconds`` on the loop's clock; returns :meth:`summary`. The in-flight decision is waited for. With
        ``warm_up`` the player's caches are warmed before ``t_start`` (:meth:`_warm_up`)."""
        if self.warm_up:
            self._warm_up()
            # [dec-spot-margin-3] the run feed's "no frame for idle_s" clock (live.run.RunFeed.t_last, set when the
            # feed was built) counts from the end of the warm-up: a warm-up longer than idle_s (about 1 s on park,
            # the test's --idle-s 1) ended the live command before its first frame
            if "t_last" in getattr(self.feed, "__dict__", {}):
                self.feed.t_last = self.feed.clock()
        self._start()
        c = self.clock
        feed = self.feed
        self.t_start = c()
        try:
            while True:
                if seconds is not None and c() - self.t_start >= seconds:
                    break
                if (max_ticks is not None and self.first_tick is not None and self.last_tick is not None
                        and self.last_tick - self.first_tick >= max_ticks):
                    break
                if not self.realtime:
                    due = feed.next_due()
                    if due is None:
                        break
                    c.advance_to(due)  # type: ignore[attr-defined]
                elif getattr(feed, "done", False):
                    break
                try:
                    st = feed.step(timeout=self.step_timeout)
                except TimeoutError:
                    if getattr(feed, "done", False) or not self.realtime:
                        break
                    continue
                f0 = time.perf_counter()
                t_frame = c()
                if self.t_first_frame is None:
                    self.t_first_frame = t_frame
                self.t_last_frame = t_frame
                self.on_frame(st)
                self.frame_ms.append(1000.0 * (time.perf_counter() - f0))
                if not self.realtime:
                    self._idle.wait()  # lockstep: every decision sees exactly its frame
        finally:
            self._idle.wait(timeout=60.0)
            self.t_end = c()
            self._q.put(None)
            if self._thread is not None:
                self._thread.join(timeout=10.0)
                self._thread = None
            self.on_results(self.enactor.poll())  # the enactor's lifecycle is the caller's (close: live.run)
            if self.think_mode == "deferred" and self.runner is not None and hasattr(self.runner, "lockstep"):
                self.runner.close()  # the think thread (thinks in flight are cancelled: nothing applies them)
            self.log.close()
        return self.summary()

    def enact_summary(self) -> dict[str, Any]:
        """The enactor's results as the loop saw them: counts by status, by kind and status, the first reasons, the
        submit -> first input and submit -> effect times, the actions held back after a refusal."""
        with self._res_lock:
            res = list(self.results)
            notes = list(self.result_notes)
        by_kind: dict[str, dict[str, int]] = {}
        for r in res:
            k = by_kind.setdefault(type(r.action).__name__, {})
            k[r.status] = k.get(r.status, 0) + 1
        from bloonsim.live.enact import STATUSES

        return {**{s: sum(1 for r in res if r.status == s) for s in STATUSES}, "by_kind": by_kind,
                "held": sum(int(r.get("held") or 0) for r in self.log.rows),
                "stopped": list(self.stop_notes), "stopped_actions": int(self.stopped_actions),
                "submit_to_input_ms": dist([r.submit_to_input_ms for r in res if r.submit_to_input_ms is not None]),
                "submit_to_effect_ms": dist([r.submit_to_effect_ms for r in res
                                             if r.submit_to_effect_ms is not None]),
                "first_notes": notes[:8]}

    def summary(self) -> dict[str, Any]:
        wall = (self.t_end or self.clock()) - (self.t_start or 0.0)
        ticks = (self.last_tick - self.first_tick) if self.first_tick is not None and self.last_tick is not None \
            else 0
        trace_s = ticks / (TICKS_PER_SECOND * self.speed)
        # [live-log-gaps] real time is judged from the first to the last frame received (the game-over frame when
        # the feed ends on one), not to t_end: ``wall_s`` also counts the warm-up gap and the idle wait after the
        # last frame (``idle_tail_s``); the old comparison stays as ``behind_real_time_wall``
        play = (self.t_last_frame - self.t_first_frame) \
            if self.t_first_frame is not None and self.t_last_frame is not None else None
        tail = (self.t_end - self.t_last_frame) if self.t_end is not None and self.t_last_frame is not None else None
        out = {"frames": self.frames, "ticks": ticks, "wall_s": round(wall, 2), "trace_s": round(trace_s, 2),
               "play_wall_s": None if play is None else round(play, 2),
               "idle_tail_s": None if tail is None else round(tail, 2),
               "behind_real_time": bool(self.realtime and (wall if play is None else play) > trace_s + 2.0),
               "behind_real_time_wall": bool(self.realtime and wall > trace_s + 2.0),
               "spot_margin": _spot_margin(self.player),
               "sends_seen": self.sends_seen, "loop_frame_ms": dist(self.frame_ms),
               "transactions": None if self.tx_runner is None else {
                   "started": self.tx_started, "held": self.tx_held,
                   "unsent": len(getattr(self.tx_runner, "unsent", ()) or ()),
                   "partly_sent": len(getattr(self.tx_runner, "partial", ()) or ()),
                   "urgent_after_wait": len(getattr(self.tx_runner, "urgent_started", ()) or ()),
                   "not_enacted": len(self.not_enacted),
                   "steps": {k: sum(1 for r in self.tx_steps if r.status == k) for k in ("ok", "failed", "cancelled")},
                   "submit_to_input_ms": dist([1000.0 * (r.t_input - r.t_submit) for r in self.tx_steps
                                               if r.t_input is not None])},
               "warm_up_ms": self.warm_up_ms, "warm_up_error": self.warm_up_error,
               "warm_player_ms": self.warm_player_ms, "warm_pool_ms": self.warm_pool_ms,
               "warm_pool_workers_ms": self.warm_pool_workers_ms, **self.log.summary()}
        dec = getattr(self.player, "decider", None)
        if dec is not None:
            out["decider"] = dec.describe()
        if self.screen_at_first_place is not None:
            out["screen_at_first_place"] = self.screen_at_first_place
        out["enact"] = self.enact_summary()
        mem = getattr(getattr(self.player, "player", None), "enact", None)
        if mem is not None and hasattr(mem, "summary"):  # [dec-reactions] the decision side's failure memory
            out["reactions"] = mem.summary()
        fr = getattr(self.feed, "freshness", None)
        if fr is not None and fr.rows:
            sm = fr.summary()
            out["feed_ms"] = {k: {"p50": v.get("p50"), "p95": v.get("p95"), "max": v.get("max")}
                              for k, v in sm.items() if k in ("capture", "wait", "perceive", "build", "total")}
        if self.errors:
            out["first_errors"] = self.errors[:5]
        return out


# ------------------------------------------------------------------------------------------------------------------
# replays
# ------------------------------------------------------------------------------------------------------------------
def replay_feed(path: str, *, player: int | None = None, speed: float = 1.0, fast: bool = False,
                skip_ticks: int = 0) -> tuple[Any, Any, int]:
    """(``ReplayFeed``, its clock, our slot) for a recorded trace: real time at ``speed`` on the wall clock, or the
    trace's tick clock (:class:`TickClock`) with ``fast``. ``skip_ticks``: imported before the feed starts."""
    from bloonsim.live.feed import ReplayFeed, local_slot
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.screen.live import FreshnessLog
    from bloonsim.trace import dataset as DS

    tc = DS.open_context(path)
    ctx = LiveContext.from_trace_context(tc)
    imp = Importer(ctx)
    slot = int(player) if player is not None else local_slot(ctx)
    snaps = iter(snapshots_of(tc.trace.frames()))
    if skip_ticks > 0:
        for s in snaps:
            imp.update(s)
            if s.tick >= skip_ticks:
                break
    clock: Any = TickClock() if fast else time.monotonic
    feed = ReplayFeed(snaps, imp, slot, speed=speed, clock=clock, freshness=FreshnessLog(every=0, window=100000))
    return feed, clock, slot


def run_trace(path: str, *, workers: int = 2, speed: float = 1.0, fast: bool = False, preset_name: str = "default",
              overrides: dict[str, Any] | None = None, log_path: str | None = None, max_ticks: int | None = None,
              skip_ticks: int = 0, period_ticks: int | None = None, event_deadline_s: float = 0.4,
              decision_log: str | None = None, decider: Any = None,
              think_mode: str | None = "deferred", spot_margin: float | None = None,
              from_log: str | None = None, net: str | None = None) -> dict[str, Any]:
    """One pass of the loop over a recorded trace with a dry-run actuator: the summary (latencies, counts) plus the
    trace's identity and the machine's load. ``decision_log``: the player's ``plan/1`` records (``declog.FileSink``,
    ``.jsonl`` or ``.jsonl.gz``); ``net``: the network's player (:func:`make_search_player`). ``preset_name`` / ``overrides`` /
    ``decider`` / ``think_mode`` / ``spot_margin`` / ``from_log`` are accepted and ignored."""
    import os

    from bloonsim.match.match import match_info

    margin = float(spot_margin) if spot_margin is not None else 0.0
    feed, clock, slot = replay_feed(path, speed=speed, fast=fast, skip_ticks=skip_ticks)
    gd = feed.importer.gd
    feed_kw = feed.decision_kwargs()
    ov = {"react_stamp_ticks": int(feed_kw["react_stamp_ticks"]), **(overrides or {})}
    sink = None
    if decision_log:
        from bloonsim.live.declog import FileSink

        sink = FileSink(decision_log)
    lp = make_search_player(gd, slot, match_info(feed.importer.ms, gd, slot), preset_name=preset_name,
                            workers=workers, clock=clock, overrides=ov, decider=decider, log_sink=sink,
                            match_id=os.path.basename(str(path)), think_mode=think_mode, spot_margin=margin, net=net)
    load0 = os.getloadavg()
    # the fork base of a Battles TV (both fields mirrors), Sandbox or guest (local_slot) trace runs as a plain match
    # (LiveLoop does it: fork_base); reported
    fork_cfg = fork_overrides(feed.importer.ctx.config)
    try:
        loop = LiveLoop(feed, lp, DryRunActuator(clock), clock, period_ticks=period_ticks, realtime=not fast,
                        event_deadline_s=event_deadline_s, log_path=log_path)
        out = loop.run(max_ticks=max_ticks)
    finally:
        if lp.forks is not None:
            lp.forks.close()
        if getattr(lp.player, "log", None) is not None:
            lp.player.log.close()  # the summary record, then the sink
    cfg = feed.importer.ctx.config
    out.update(trace=str(path), map=cfg.map_name, mode=str(cfg.mode), player=slot, workers=workers, speed=speed,
               fast=fast, preset=preset_name, fork_config=fork_cfg, decision_log=decision_log, from_log=from_log,
               load_avg_before=[round(x, 2) for x in load0], load_avg_after=[round(x, 2) for x in os.getloadavg()],
               player_report=lp.player.report())
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="the real-time decision loop over a recorded trace (dry run)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("replay")
    r.add_argument("trace")
    r.add_argument("--workers", type=int, default=2)
    r.add_argument("--speed", type=float, default=1.0)
    r.add_argument("--fast", action="store_true", help="the trace's tick clock, lockstep, no deadline")
    r.add_argument("--preset", default="default")
    r.add_argument("--log", default=None, help="latency log (JSON lines)")
    r.add_argument("--decision-log", default=None, help="the player's decision / fork log (.jsonl[.gz], declog.py)")
    r.add_argument("--summary", default=None, help="write the summary JSON here")
    r.add_argument("--max-ticks", type=int, default=None)
    r.add_argument("--skip-ticks", type=int, default=0)
    r.add_argument("--period", type=int, default=None, help="dispatch period, ticks (default league.game.BOT_PERIOD_TICKS)")
    r.add_argument("--event-deadline", type=float, default=0.4, help="inline only")
    r.add_argument("--think-mode", choices=("deferred", "inline"), default="deferred",
                   help="deferred (default): thinks on the think thread, results at their ready tick; inline: thinks "
                        "inside the act under the deadlines")
    r.add_argument("--from-log", default=None,
                   help="a recorded decision log (a live session's dec.jsonl.gz): build the player with its header's "
                        "spot_margin (0 when absent)")
    r.add_argument("--spot-margin", type=float, default=None, help="the player's scored-spot margin (px; wins over "
                                                                    "--from-log; default 0)")
    a = ap.parse_args(argv)
    out = run_trace(a.trace, workers=a.workers, speed=a.speed, fast=a.fast, preset_name=a.preset, log_path=a.log,
                    max_ticks=a.max_ticks, skip_ticks=a.skip_ticks, period_ticks=a.period,
                    event_deadline_s=a.event_deadline, decision_log=a.decision_log, think_mode=a.think_mode,
                    spot_margin=a.spot_margin, from_log=a.from_log)
    txt = json.dumps(out, indent=1, default=str)
    if a.summary:
        with open(a.summary, "w", encoding="utf-8") as fh:
            fh.write(txt + "\n")
    print(txt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
