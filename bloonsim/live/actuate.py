"""Input on the memory feed: the offline guard, memory-exact verification, the toggle tracker, the screen actuator.  [IO]

docs/io/LIVE_CALIBRATION.md §7b has the user's steps. ``bloonsim.live.run`` is the only module that builds an armed input backend, and only after
:meth:`OfflineGuard.check` passed; nothing here posts an event by itself.

* :class:`OfflineGuard`: ``check(header, setups, ...) -> GuardResult``. A match is accepted only when the trace header
  says ``match.live_online`` false and ``match.spectating`` false, the ``match`` record (when given) agrees
  (``spectating`` 0, ``local_slot`` 0 / 1, not ``online_flag`` without ``skip_connection``) and every setup record's
  ``game_mode_name`` is in ``allow_modes`` (default Training). ``allow_private`` additionally
  accepts a live online match whose recorder note says ``live online private match`` and whose setups carry
  ``Modes/Private.mode``; never anything else. ``Modes/Private.mode`` alone is not a refusal: the offline Training
  practice lobby carries it too (``btdb_20261017_163257_park_Training``; ``trace.setup``: a lobby-only rule).
  ``allow_online`` (``live.run --online``; ``docs/live/ACCOUNT_SAFETY_2026-11-01.md`` §4.7 item 2)
  accepts a live online **Arena** match only when the dylib's mode file (:data:`DEFAULT_MODE_FILE`) says
  ``matchmaking`` and the typed line :data:`ONLINE_CONFIRM` was given; any other online match is refused as before.
* :class:`MemoryActionPlanner`: ``screen.actuator.ActionPlanner``'s click steps with every ``verify`` replaced by a
  memory-exact predicate (:class:`MemCheck`) over the importer's synthesised events of the frames after the plan
  (each event seen once: :class:`EventLog`): PlaceTower -> ``tower_placed`` of that type within ``place_tol`` units
  on our side; UpgradeTower -> ``tower_upgraded`` to the wanted tier; SellTower -> ``tower_sold``; SetTargeting ->
  ``targeting_changed`` to the mode; SendBloons -> ``send_queued`` of the bloonset by us on the opponent's field
  (the mirror queue holds our sends from purchase; its camo / regrow flags verify the toggles); ActivatePower ->
  ``power_activated``; UseAbility -> the tower's ability timer rising (the importer synthesises no
  ``ability_used``); SetAimPoint -> the tower's manual aim point (the frame's tower record ``manual_x/y``,
  CBaseTower+0x264, trace format v3+) within ``aim_tol`` (8) units of the target; CollectAt (a hover, no click) ->
  a hovered pickup gone from the Observation before its expiry with the cash up; WithdrawBank -> none.
  A PlaceTower point whose footprint is legal only to within the click error (~0.35 units) of an edge is moved to
  the nearest point with ``place_margin`` units of room (a big footprint: :data:`PLACE_MARGIN_BIG` in every
  direction) on the importer's side state before the clicks, searching up to ``place_move_max`` (6) units
  (:meth:`MemoryActionPlanner.place_point`; bench_1 row 1, the BananaFarm on the side rect's corner; bench_3 row 7,
  the BananaFarm in park's top-left corner, where no point with room lay within the old 3 units).
  SetAimPoint's gesture (static analysis of the 6.24 binary, ``live.aim``): a Dartling Gun (ManualPassive) is a plain
  pointer move to the field point (the client's hover point, applied to every Dartling); a Mortar (ManualActive) is
  select, the panel's target button (layout key ``aim``: refused with a PlanError until the layout has it), one
  press-and-release on the field point, deselect. The point is clamped to the map rect. The select step's "upgrade
  panel open" check becomes a fixed wait (memory cannot see the panel) unless a screen estimator is given. No predicate reads cash: the events are
  exact, so the E2 one-payout cash slack is gone (the event's cost is logged).
* :class:`ToggleTracker`: the send menu's camo / regrow toggle state (assumed off at match start, §7 Q6), flipped by
  our own clicks on the toggle buttons (seen by the input gate, on the executor thread) and corrected from the flags
  of our wave in the mirror queue (an XOR correction, so later clicks keep it). A toggle still locked on the plan's
  Observation (round below ``CamoUnlockRound`` 12 / ``RegenUnlockRound`` 8: ``ActionPlanner.locked_toggles``) is
  never clicked (the client ignores the click, the gate would flip the tracker) and the send's believed state keeps
  it as it was; a send that wants a locked toggle on is a :class:`GameRefusal` (``modifier_locked``).
* :class:`MemEstimateShim`: what ``ActionPlanner.plan`` and the verify predicates read: ``.observation``, ``.hud``
  (``toggles`` from the tracker, ``powers`` from the Observation's power readiness, ``upgrade`` None) and
  ``.events`` (the event log).
* :func:`power_refusal`: the engine's activation checks (``match.powers.activate_power``) on our Observation. An
  ``ActivatePower`` the engine would refuse is not clicked: :class:`MemoryActionPlanner` raises :class:`GameRefusal`
  and the actuation row is a *rejection* (``rejected`` = the engine's ``RejectReason`` value, not a plan error),
  noted to the feed when armed as the harness would note it (``ActionResult(accepted=False, reason=...)``), so the
  reaction policy's retry of a power still cooling down (``ReactionConfig.ready_slack_s`` / ``retries``,
  ``RETRY_REASONS``) works live exactly as in a headless match.
* :class:`ScreenActuator`: ``loop.Actuator`` over a ``screen.actuator.AsyncExecutor``. ``submit`` -> the executor
  (or, ``synchronous``, planned and run on the caller's thread: the lockstep replay); ``observe(stamped)`` -> the
  event log, the shim to the executor, finished tickets -> actuation rows (§4.4) and, armed, ``feed.note_results``
  (``Observation.action_results``). Every input event passes the gate (:class:`InputGate`): once the actuator is
  disarmed (the stop file, the rate caps, a calibration mismatch, Ctrl-C, ``close``) no event reaches the backend.
  The executor's queue rules (``screen.actuator`` module docstring; E10 match 2: failing send verifications held
  every later order 3-11 s): verification detached from the clicks (``verify_bounds``: sends
  :data:`SEND_VERIFY_BOUND_S`, placements 3 s),
  orders on one tower serialised, stale (more than ``max_order_age_s`` behind their paced time; a sampled pro gap is
  pacing, not age) or superseded orders dropped with their reason, an order whose decision's frame is older than
  ``max_frame_age_s`` re-planned on the newest frame as it goes out. [send-verify] A send's wave is the one
  :class:`SendLedger` anchors to its own cell click (``tools/probe_send_verify.py``: in the recorded arena sessions
  every landed send showed in the first snapshot after its click, and every send that did not land met his queue of
  our sends full); a send that did not land is a failed row ``verify failed: ... (not sent: ...)``. A send
  whose verification fails is not retried blindly (:meth:`ScreenActuator.send_refusal`): after a failure of its set
  (bloonset + modifiers) one re-plan is let through within ``send_retry_decisions`` decisions; a second failure in
  the round refuses the set until the round changes (round unknown: for ``send_retry_decisions`` decisions), each
  refusal a row ``"refused: ..."``; a send refused by the game because his queue of our sends was full
  (:data:`SEND_QUEUE_FULL`) is no strike. ``close`` writes a row for every submitted order.
"""

from __future__ import annotations

import json
import math
import re
import threading
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from bloonsim.match.actions import (ActionResult, ActivatePower, CollectAt, PlaceTower, RejectReason, SellTower,
                                    SendBloons, SetAimPoint, SetTargeting, UpgradeTower, UseAbility, WithdrawBank)
from bloonsim.screen.actuator import (CLOSED_PREFIX, DEFAULT_VERIFY_BOUNDS, DROPPED_PREFIX, ActionPlanner, ActionTicket,
                                      DryRunBackend, ExecResult, HumanGaps, PlanError, Step, order_key)

#: the guard's defaults (§3.9)
DEFAULT_ALLOW_MODES: tuple[str, ...] = ("Training",)
#: the typed confirmation of ``live.run --armed --online`` (a live online Arena match)
ONLINE_CONFIRM = "I accept the ban risk"
#: the dylib's mode file and the word that allows ``--online`` (written by the matchmaking build of recorder.cpp,
#: ACCOUNT_SAFETY §4.7 item 1; absent today: every online match is refused)
DEFAULT_MODE_FILE = Path(__file__).resolve().parents[2] / "tools" / "trace" / "build" / "btdb_recorder.mode"
MATCHMAKING_MODE = "matchmaking"
#: the layout key of the tower panel's target button (Mortar: opens CManualTargetScreen)
AIM_BUTTON = "aim"
#: PlaceTower (``MemoryActionPlanner.place_point``): a footprint at least this many units across (a rect's larger
#: side, a circle's diameter) is big (the BananaFarm's 39.9 x 39.9 rect; not the BombTower's radius-10 circle)
PLACE_BIG_FOOTPRINT = 30.0
#: the room a big footprint's click point keeps from every rect / mask edge, in any direction (8 points on the circle
#: of this radius): the measured click errors are at most ~0.35 units (bench_1 +0.09 / +0.35, bench_3 -0.06 / +0.15,
#: +0.02 / +0.23), and the sim's mask is pixel-quantised (1 unit), so 2 units cover both
PLACE_MARGIN_BIG = 2.0
#: PlaceTower jitter (a placement does not repeat at the identical point each game): draws of the offset around the
#: decision's spot before the unjittered point is taken (``MemoryActionPlanner.place_point``)
PLACE_JITTER_TRIES = 8
#: the tower-panel guard (``MemoryActionPlanner.before_click``): the screen classes of a selected tower's panel (the
#: in-match tree is CGameScreen + CGameHudScreen_Tablet + CTowerSelectionScreen_Tablet (the shop, always there) +
#: CBloonSpawningScreen_Tablet (arena); a selected tower adds CTowerUpgradeScreen_Tablet: e10_match2 nav.jsonl, the
#: end screen with the BananaFarm still selected; the Mortar's aim adds CManualTargetScreen)
TOWER_PANEL_CLASSES = r"^CTowerUpgradeScreen|^CManualTargetScreen$"
#: layout keys the panel must not cover (Escape first) / keys of the panel itself (refused when it is not up)
GUARD_FREE_PREFIXES = ("send:", "send_page_", "toggle:", "shop:", "power:", "income_boost:")
GUARD_PANEL_KEYS = ("up:0", "up:1", "sell", "target", "aim", "tower_help")
#: [live-caps-pro] the rate caps (``ScreenActuator``): a cap is the pro p99 (``rush/human_timing.json`` key
#: ``rate_caps``, ``tools/timing_tables.py``) times this margin, rounded up
RATE_CAP_MARGIN = 1.25
#: the per-second cap is never under the pro burst peak: 9 sends in 1.33 s (``send_bursts.nine_sends_s`` p50) -> 8/s
PRO_BURST_PER_S = 8
#: the figures used when the tables have no ``rate_caps`` key (the 2026-11-04 tables, 285 pro matches, 570
#: player-matches): most inputs in any 1 s window p99 12.31 (max 25), in any 5 s window p99 32 (max 51), inputs per
#: match p99 2715.78 (max 5123)
RATE_CAP_FALLBACK: dict[str, dict[str, float]] = {
    "actions_in_1s": {"p99": 12.31, "max": 25.0, "n": 570}, "actions_in_5s": {"p99": 32.0, "max": 51.0, "n": 570},
    "actions_per_match": {"p99": 2715.78, "max": 5123.0, "n": 570}}


@dataclass(frozen=True)
class RateCap:
    """One sliding-window cap: more than ``max_n`` counted orders going out within ``window_s`` disarms; ``why`` is
    its derivation (logged with every cap hit)."""

    window_s: float
    max_n: int
    why: str


def pro_rate_caps(path: str | Path | None = None, *, margin: float = RATE_CAP_MARGIN
                  ) -> tuple[tuple[RateCap, ...], int, str]:
    """The pro-derived caps: the 1 s and 5 s windows (the pro p99 of the most inputs of one player-match in that
    window x ``margin``, the 1 s one at least :data:`PRO_BURST_PER_S`) and the inputs per match (the pro p99,
    ``max_actions``) with its derivation. From ``human_timing.json`` (``rate_caps``), else :data:`RATE_CAP_FALLBACK`."""
    from bloonsim.screen.actuator import HUMAN_TIMING_FILE

    p = Path(path) if path is not None else HUMAN_TIMING_FILE
    src = f"{p.name} rate_caps"
    try:
        rc = json.loads(p.read_text(encoding="utf-8")).get("rate_caps") or {}
    except (OSError, ValueError):
        rc = {}
    if not all(k in rc and rc[k] for k in RATE_CAP_FALLBACK):
        rc, src = RATE_CAP_FALLBACK, "the 2026-11-04 pro tables (RATE_CAP_FALLBACK)"
    caps = []
    for w, key in ((1.0, "actions_in_1s"), (5.0, "actions_in_5s")):
        r = rc[key]
        n = int(math.ceil(float(r["p99"]) * margin - 1e-9))
        floor = ""
        if w == 1.0 and n < PRO_BURST_PER_S:
            n, floor = PRO_BURST_PER_S, f", raised to the pro burst peak {PRO_BURST_PER_S}/s (9 sends in 1.33 s)"
        caps.append(RateCap(w, n, f"pro p99 {r['p99']:g} of the most inputs of one player-match in any {w:g} s "
                                  f"window (max {r['max']:g}, n {int(r['n'])}; {src}.{key}) x {margin:g}{floor}"))
    r = rc["actions_per_match"]
    m = int(math.ceil(float(r["p99"]) - 1e-9))
    return tuple(caps), m, (f"pro p99 {r['p99']:g} of the inputs of one player-match (max {r['max']:g}, "
                            f"n {int(r['n'])}; {src}.actions_per_match)")


def cap_arg(s: str) -> float | str:
    """A ``--max-rate`` / ``--max-actions`` value: ``pro`` (the pro-derived caps, :func:`pro_rate_caps`) or a number
    (0: off)."""
    return "pro" if str(s).strip().lower() == "pro" else float(s)


from bloonsim.live.enact import burst_gaps  # noqa: E402,F401 - the kill burst's gaps (the contract module's)


def is_kill_order(t: Any) -> bool:
    """[t4-burst-exec] A ticket of a kill order: the decision side tagged it ``kill...`` (``SearchPlayer.urgency_of``:
    a kill order's sends and its Bloon Boost, from every decision that issues them)."""
    u = getattr(t, "urgency", None)
    return u is not None and str(getattr(u, "why", "") or "").startswith("kill")


class KillBurstGuard:
    """[t4-burst-exec] The executor's queue rules for a kill order (overhaul plan 2026-11-05 §3 "send execution = the
    plan"; E10 match 6: the r9 order lost 7 Black + 2 White sends as ``superseded``, the r14 order 4 of 6 zebras as
    ``stale``). Installed by :class:`ScreenActuator` as ``AsyncExecutor.burst_guard``; its :meth:`drop_reason`
    replaces the executor's for kill tickets (:func:`is_kill_order`); every other order keeps the stale and
    superseded rules (eco sends, line steps, fixes: only those are superseded).

    * A kill order is never superseded and never dropped as stale on its own.
    * Its tickets form one *burst*: the same ``why`` and the same trigger (``Urgency.t_trigger`` within
      ``trigger_tol_s``: the kill think's verdict tick, whose executor-clock time wanders with the game's pace; with
      no trigger, the previous kill ticket at most ``quiet_s`` before). A cancelled burst stays cancelled for every
      later ticket of the same order (the decision side re-issuing its sends one decision at a time). The
      burst's schedule: its first input at its paced time (``InputPacer.due``), each later input the previous one's
      scheduled time + the decision's gap (``gap_s``: the fitted burst) or, for a send a later decision added (no
      ``gap_s``), the pros' median in-rush gap (``rush.burst.human_gap_s``, same set / another set).
    * Slip = (the input's projected time: now, or its paced time when later) - its scheduled time. A slip over
      ``slip_s`` (``rush.burst.SLIP_CANCEL_S``, 3 s) cancels the order whole: that ticket and every later
      ticket of the burst are dropped ``"dropped: burst cancelled: ..."`` with no input (a cooldown drip, a jammed
      queue). The sends already out stay out."""

    def __init__(self, slip_s: float | None = None, *, trigger_tol_s: float = 10.0, quiet_s: float = 10.0,
                 ticks_per_s: float = 60.0) -> None:
        # [W8] the 3 s slip rule is removed (PLAN §3F: a transaction is committed whole, only an explicit cancel with
        # a reason ends it): by default no slip cancels a burst; an explicit ``slip_s`` keeps the old rule
        from bloonsim.rush import burst as B

        self.slip_s = math.inf if slip_s is None else float(slip_s)
        #: the slip allowed per input issued (the live enactor's pace, E10 match 7: frame to input ~0.67 s)
        self.per_input_s = 0.7
        self.trigger_tol_s = float(trigger_tol_s)
        self.quiet_s = float(quiet_s)
        self.ticks_per_s = float(ticks_per_s)
        self._gap = B.human_gap_s
        self.cur: dict[str, Any] | None = None
        #: ticket seq -> (its burst, its scheduled input time)
        self._of: dict[int, dict[str, Any]] = {}
        self._sched: dict[int, float] = {}
        self.bursts = 0
        #: bursts cancelled, kill tickets dropped by a cancellation, the cancellations' notes
        self.cancelled = 0
        self.cancelled_orders = 0
        self.notes: list[str] = []
        self.max_slip_s = 0.0

    def _burst_of(self, t: Any, now: float) -> dict[str, Any]:
        b = self._of.get(t.seq)
        if b is not None:
            return b
        u = t.urgency
        c = self.cur
        trig = getattr(u, "t_trigger", None)
        if c is None or c["why"] != u.why:
            same = False
        elif trig is None or c["t_trigger"] is None:
            same = now - c["last"] <= self.quiet_s
        else:  # one kill verdict: its tick on the executor's clock wanders with the game's pace (E10 m6: 7 s)
            same = abs(float(trig) - c["t_trigger"]) <= self.trigger_tol_s
        if not same:
            self.bursts += 1
            c = self.cur = {"id": self.bursts, "why": u.why, "t_trigger": None if trig is None else float(trig),
                            "last": now, "sched": None, "prev_key": None, "n": 0, "cancelled": None}
        elif c["t_trigger"] is None and trig is not None:
            c["t_trigger"] = float(trig)
        c["last"] = now
        self._of[t.seq] = c
        return c

    def drop_reason(self, ex: Any, t: Any, *, paced: bool = False) -> Any:
        """``ex.drop_reason``'s verdict for ``t`` (None: post it; a reason: drop it); ``NotImplemented`` for an order
        that is not a kill order (the executor's own rules apply)."""
        if not is_kill_order(t):
            return NotImplemented
        now = float(ex.clock())
        b = self._burst_of(t, now)
        if b["cancelled"] is not None:
            self.cancelled_orders += 1
            return f"burst cancelled: {b['cancelled']}"
        if not paced:
            return None
        due = getattr(ex.pacer, "due", None)
        at = now if due is None else max(now, float(due))
        if t.seq not in self._sched:
            key = order_key(t.action)
            if b["sched"] is None:
                s = at if due is None else float(due)  # the burst's first input: its paced time
            elif t.gap_s is not None:
                s = b["sched"] + float(t.gap_s)
            else:
                s = b["sched"] + self._gap(key is not None and key == b["prev_key"], self.ticks_per_s)
            self._sched[t.seq] = s
            b["sched"], b["prev_key"] = s, key
            b["n"] += 1
        slip = at - self._sched[t.seq]
        self.max_slip_s = max(self.max_slip_s, slip)
        # [E10 match 7] the live enactor needs about 0.7 s per input (page turn, click clearance, verification), far
        # over the pros' 0.18 s send gaps: both of match 7's kill bursts were cancelled at input 3-6 (slip 3.0 / 5.1 s)
        # with 4 of 8 and 1 of 15 sends out. The allowance grows with the inputs issued: slip_s or per_input_s x n
        allow = max(self.slip_s, self.per_input_s * float(b["n"]))
        # [E10 match 9b, analysis fix 7] 2 of 5 kill bursts were cancelled after their first send (4xCeramic+c 3.02 s
        # behind, 1 of 4 out; 1xBFB 4.55 s): a burst whose first input went out is never cancelled (the later inputs
        # go at the enactor's measured pace); only the FIRST input more than slip_s late cancels the order
        if int(b["n"]) > 1:
            return None
        if slip > allow:
            b["cancelled"] = (f"input {b['n']} of kill order {b['id']} ({b['why']}) {slip:.2f} s behind its schedule "
                              f"(> {allow:g} s): the order is cancelled whole")
            self.cancelled += 1
            self.cancelled_orders += 1
            self.notes.append(b["cancelled"])
            return f"burst cancelled: {b['cancelled']}"
        return None

    def summary(self) -> dict[str, Any]:
        return {"bursts": self.bursts, "cancelled": self.cancelled, "cancelled_orders": self.cancelled_orders,
                "slip_s": None if math.isinf(self.slip_s) else self.slip_s, "max_slip_s": round(self.max_slip_s, 3),
                "notes": list(self.notes[-5:])}


#: the recorder's note for a live online private match (tools/trace/recorder.cpp ``begin_match``)
PRIVATE_NOTE = "live online private match"
#: the setup rule of a private lobby (offline Training / Sandbox lobbies carry it too)
PRIVATE_RULE = "Modes/Private.mode"
#: ``setup.game_mode`` names (``trace.format.GAME_MODES``)
KNOWN_MODES = ("Assault", "Defense", "Arena", "CardBattle", "Training", "Sandbox")
#: actuation row fields (``live.budgets`` reads them)
ACTUATION_FIELDS: dict[str, str] = {
    "seq": "action number (the executor ticket's seq, 1, 2, ...)",
    "decision": "the latency row's seq of the decision that issued it",
    "decision_id": "the DecisionRecord id of that decision ('t<tick>')",
    "tick": "the decision's engine tick",
    "early": "issued before the thinks (the reaction policy, SearchPlayer.early_submit)",
    "kind": "the action class (PlaceTower, SendBloons, ...)",
    "action": "repr of the action",
    "t_submit": "loop clock s: handed to the actuator",
    "t_first_input": "loop clock s: the first input event posted for it (null: none)",
    "t_last_input": "loop clock s: the last input event posted for it (null: none)",
    "t_verified": "loop clock s: the verifying frame's Observation was ready (null: not verified)",
    "verify_tick": "engine tick of the verifying frame (null: not verified)",
    "verify_source_t": "loop clock s: the verifying frame's source time (the client produced the tick)",
    "ok": "planned, run and (armed) verified by memory",
    "reason": "why not ok: 'plan: ...', 'verify failed: ...', 'disarmed: ...', 'error: ...', a modifier mismatch",
    "attempts": "input attempts (1: no retry; the live actuator never retries an unverified action)",
    "dry_run": "no input reached the game (DryRunBackend; the verifier is not judged)",
}
#: extra fields (not read by ``live.budgets``)
ACTUATION_EXTRA: dict[str, str] = {
    "t_frame_source": "loop clock s: source time of the decision's frame (E1 / E6: frame -> input -> verified)",
    "frame_to_input_ms": "t_first_input - t_frame_source",
    "frame_to_verified_ms": "verify_source_t - t_frame_source",
    "plan_error": "the planner could not plan the action (PlanError; not a game rule refusal)",
    "rejected": "the engine's RejectReason value when the game would refuse the action on the plan's Observation "
                "(power_refusal: nothing clicked; null otherwise)",
    "effect": "what memory saw: the event kind and its data (tower id, cost, modifiers), or the ability timer",
    "dropped": "the executor dropped the order before planning it (reason 'dropped: stale ...' / 'dropped: "
               "superseded ...'); nothing clicked",
    "t_inputs_done": "loop clock s: the order's input steps were done (the executor took the next order)",
    "t_done": "loop clock s: the order's result was known (verified, failed, dropped, closed)",
    "gaps": "the gaps its inputs waited (screen.actuator.InputPacer: 'between' = commit to commit from the previous "
            "order, kind / table / total_s / first_s / lead / src; then per input: gap kind, planned_s, waited_s, "
            "step) and a placement's place_jitter record (base, offset, r, tries, point)",
}


# ------------------------------------------------------------------------------------------------------------------
# the offline guard
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class GuardResult:
    ok: bool
    reason: str
    mode: str | None = None
    private: bool = False
    #: what the guard read (printed and written to the summary)
    facts: Mapping[str, Any] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.ok

    def line(self) -> str:
        return f"offline guard: {'OK' if self.ok else 'REFUSED'}: {self.reason}"


class OfflineGuard:
    """The input tools' safety check of one match (module docstring). Stateless; every new match header is checked
    again (``live.run`` checks each match it opens, and stops when the header changes)."""

    @staticmethod
    def check(header: Mapping[str, Any] | None, setups: Sequence[Mapping[str, Any]] | None, *,
              allow_modes: Sequence[str] = DEFAULT_ALLOW_MODES, allow_private: bool = False,
              match: Mapping[str, Any] | None = None, notes: Sequence[str] = (), allow_online: bool = False,
              online_line: str | None = None, mode_file: str | Path | None = None) -> GuardResult:
        """``header``: the trace header JSON (file or ring); ``setups``: the setup records (``trace.reader``
        dicts, any slot); ``match``: the ``match`` record when read; ``notes``: the recorder's notes.
        ``allow_online`` / ``online_line`` (the line the user typed) / ``mode_file`` (default
        :data:`DEFAULT_MODE_FILE`): the ``--online`` acceptance of a live online Arena match (module docstring)."""
        hm = (header or {}).get("match") if isinstance(header, Mapping) else None
        modes = sorted({str(s.get("game_mode_name")) for s in (setups or ())})
        rules = [list(s.get("rules") or ()) for s in (setups or ())]
        facts: dict[str, Any] = {"header_match": dict(hm) if isinstance(hm, Mapping) else None,
                                 "match_record": None if match is None else {
                                     k: match.get(k) for k in ("local_slot", "spectating", "online_flag",
                                                               "skip_connection")},
                                 "modes": modes, "private_rule": bool(rules) and all(PRIVATE_RULE in r for r in rules),
                                 "notes": [str(n) for n in notes][:4], "allow_modes": list(allow_modes),
                                 "allow_private": bool(allow_private), "allow_online": bool(allow_online)}

        def refuse(why: str, **kw: Any) -> GuardResult:
            return GuardResult(False, why, facts=facts, **kw)

        if not isinstance(hm, Mapping):
            return refuse("the trace header has no match block (not a recorder trace of a match)")
        if hm.get("spectating") is not False:
            return refuse(f"spectating (header match.spectating = {hm.get('spectating')!r}): no input when watching")
        slot = hm.get("local_slot")
        if match is not None:
            if int(match.get("spectating") or 0) != 0:
                return refuse("spectating (match record)")
            slot = match.get("local_slot", slot)
        if slot not in (0, 1):
            return refuse(f"local slot {slot!r}: not a player of this match")
        if "live_online" not in hm and match is None:
            return refuse("online state unknown (no match.live_online in the header, no match record)")
        online = bool(hm.get("live_online"))
        if match is not None and int(match.get("online_flag") or 0) and not int(match.get("skip_connection") or 0):
            online = True  # the recorder's own classification (begin_match): online flag without skip-connection
        private = arena = False
        if online:
            noted = any(PRIVATE_NOTE in str(n) for n in notes)
            if allow_private and noted and facts["private_rule"]:
                private = True
            elif allow_online:
                mf = read_mode_file(mode_file)
                facts["mode_file"] = {"path": str(mode_file or DEFAULT_MODE_FILE), "mode": mf}
                if mf != MATCHMAKING_MODE:
                    return refuse(f"--online: the dylib mode file {mode_file or DEFAULT_MODE_FILE} says {mf!r}, not "
                                  f"'{MATCHMAKING_MODE}' (the matchmaking build is not running)")
                if str(online_line or "").strip() != ONLINE_CONFIRM:
                    return refuse(f"--online: the typed line '{ONLINE_CONFIRM}' was not given")
                arena = True
            elif not allow_private:
                return refuse("live online match: input automation is offline only")
            elif not noted:
                return refuse(f"live online match whose recorder note does not say '{PRIVATE_NOTE}'")
            else:
                return refuse(f"live online match without {PRIVATE_RULE} in every setup")
        if not setups:
            return refuse("no setup record: the game mode is unknown")
        if len(modes) != 1 or modes[0] not in KNOWN_MODES:
            return refuse(f"game mode unknown or inconsistent: {modes}")
        mode = modes[0]
        if arena:
            if mode != "Arena":
                return refuse(f"--online accepts a live online Arena match only, not {mode}", mode=mode)
        elif mode not in tuple(allow_modes):
            return refuse(f"game mode {mode} not in {list(allow_modes)}", mode=mode, private=private)
        what = ("live online private match (allow_private)" if private else
                "live online Arena match (allow_online: mode file matchmaking, typed line)" if arena else
                "offline match")
        return GuardResult(True, f"{what}, mode {mode}, local slot {slot}", mode=mode, private=private, facts=facts)

    @classmethod
    def check_trace(cls, path: str | Path, *, header: Mapping[str, Any] | None = None,
                    allow_modes: Sequence[str] = DEFAULT_ALLOW_MODES, allow_private: bool = False,
                    **online: Any) -> GuardResult:
        """:meth:`check` on a trace file's records (``header``: e.g. the ring's; default the file's; ``online``:
        :meth:`check`'s ``allow_online`` / ``online_line`` / ``mode_file``)."""
        from bloonsim.trace.reader import Trace

        try:
            tr = Trace.open(path)
            setups = [s for ss in tr.setups.values() for s in ss]
            return cls.check(header if header is not None else tr.header, setups, allow_modes=allow_modes,
                             allow_private=allow_private, match=tr.match, notes=tr.notes, **online)
        except Exception as e:  # noqa: BLE001 - an unreadable trace is refused, never accepted
            return GuardResult(False, f"cannot read the match records of {path}: {type(e).__name__}: {e}")


def read_mode_file(path: str | Path | None = None) -> str | None:
    """The dylib's mode word (the file's first line, stripped, lower case; None when the file is absent)."""
    try:
        text = Path(path or DEFAULT_MODE_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    lines = text.strip().splitlines()
    return lines[0].strip().lower() if lines else ""


# ------------------------------------------------------------------------------------------------------------------
# events, toggles, the estimate shim
# ------------------------------------------------------------------------------------------------------------------
class EventLog:
    """The importer's events in arrival order, each once (``ScreenActuator.observe`` appends the events every new
    frame produced); the verify predicates scan it and *claim* the event that verified an action, so two equal
    actions in a row need two events."""

    def __init__(self, keep: int = 8192) -> None:
        self._lock = threading.Lock()
        self._items: deque[tuple[int, Any]] = deque(maxlen=keep)
        self._claimed: set[int] = set()
        self._n = 0

    def extend(self, events: Iterable[Any]) -> int:
        with self._lock:
            k = 0
            for e in events:
                self._items.append((self._n, e))
                self._n += 1
                k += 1
            return k

    def after(self, tick: int) -> list[tuple[int, Any]]:
        """(key, event) of the events with ``tick >= tick`` (arrival order)."""
        with self._lock:
            return [(k, e) for k, e in self._items if int(e.tick) >= tick]

    def claim(self, key: int) -> bool:
        with self._lock:
            if key in self._claimed:
                return False
            self._claimed.add(key)
            return True

    def claimed_event(self, ev: Any) -> bool:
        """Whether ``ev`` (this very event object) was claimed by a verification."""
        with self._lock:
            return any(e is ev and k in self._claimed for k, e in self._items)

    def __len__(self) -> int:
        return self._n


_TOGGLE_KEYS = ("camo", "regrow")


class ToggleTracker:
    """The send menu's camo / regrow toggles as the bot believes them. ``initial``: "off" (default, §7 Q6), "on",
    "unknown" (None: the planner then clicks a toggle only to turn it on) or a dict. Thread-safe; flipped by
    :meth:`clicked` (the input gate saw a click on the toggle's button) and corrected by :meth:`correct` (our wave's
    flags in the mirror queue: the error found is XORed into the state, so clicks made since stay counted)."""

    def __init__(self, initial: str | Mapping[str, bool | None] = "off") -> None:
        if isinstance(initial, str):
            v = {"off": False, "on": True, "unknown": None}[initial]
            initial = {k: v for k in _TOGGLE_KEYS}
        self.initial = {k: initial.get(k) for k in _TOGGLE_KEYS}
        self._state: dict[str, bool | None] = dict(self.initial)
        self._lock = threading.Lock()
        self.clicks = 0
        self.corrections: list[dict[str, Any]] = []

    def toggles(self) -> dict[str, bool | None]:
        with self._lock:
            return dict(self._state)

    def clicked(self, key: str) -> None:
        with self._lock:
            v = self._state.get(key)
            self._state[key] = None if v is None else (not v)
            self.clicks += 1

    @staticmethod
    def believed_after(have: Mapping[str, bool | None], camo: bool, regrow: bool) -> dict[str, bool | None]:
        """The state the send's plan leaves (``ActionPlanner.plan``: a toggle is clicked when its state is known and
        differs, or unknown and wanted on)."""
        out: dict[str, bool | None] = {}
        for k, want in (("camo", camo), ("regrow", regrow)):
            out[k] = None if (have.get(k) is None and not want) else bool(want)
        return out

    def correct(self, believed: Mapping[str, bool | None], actual: Mapping[str, bool]) -> bool:
        """Our wave showed ``actual`` flags where the bot believed ``believed``: fix the state. True if it changed."""
        changed = False
        with self._lock:
            for k in _TOGGLE_KEYS:
                b, a = believed.get(k), actual.get(k)
                if a is None:
                    continue
                cur = self._state.get(k)
                if b is None:
                    new = bool(a) if cur is None else cur
                elif bool(a) != bool(b):
                    new = (not cur) if cur is not None else bool(a)
                else:
                    continue
                if new != cur:
                    self._state[k] = new
                    changed = True
            if changed:
                self.corrections.append({"believed": dict(believed), "actual": dict(actual), "now": dict(self._state)})
        return changed

    def reset(self) -> None:
        with self._lock:
            self._state = dict(self.initial)


#: the prefix of a :class:`GameRefusal`'s message (the executor's reason is ``"plan: " + message``)
REFUSED_PREFIX = "refused by the game rule: "


class GameRefusal(PlanError):
    """The game would refuse the action on the plan's Observation (``reject``: the engine's :class:`RejectReason`):
    nothing is clicked and the row is a rejection, not a plan error."""

    def __init__(self, reject: RejectReason, detail: str) -> None:
        super().__init__(f"{REFUSED_PREFIX}{reject.value}: {detail}")
        self.reject = reject


def power_refusal(obs: Any, power: str) -> RejectReason | None:
    """What the engine's ``activate_power`` would refuse ``ActivatePower(power)`` with when submitted on ``obs`` (our
    Observation), in its order: not one of our trackers -> ``NOT_IN_LOADOUT``; ``uses >= Count`` -> ``POWER_NO_USES``;
    ``elapsed < cooldown`` -> ``POWER_NOT_READY``. None: accepted. The use is applied in the step after ``obs``,
    before that step's tracker update (ES §9.1; ``tests/trace_real/test_boost_ready_tick_mine.py``), so the tracker
    the engine checks is the one ``obs`` shows: ``PowerView.ready_in = max(0, cooldown - elapsed)`` (both float32)
    is > 0 exactly when ``elapsed < cooldown``, and ``uses_left = max(0, Count - uses)``.

    Not checked (the Observation carries neither): the global power lock (``PowerGlobalCooldown``, 0 in Boosts Only:
    the lock is never set; trace ``global_cd`` 0.0) and the Power Lock sabotage (no Sabotage power in Boosts Only)."""
    pv = next((p for p in (obs.me.powers or ()) if p.power == power), None)
    if pv is None:
        return RejectReason.NOT_IN_LOADOUT
    if int(pv.uses_left) <= 0:
        return RejectReason.POWER_NO_USES
    if float(pv.ready_in) > 0.0:
        return RejectReason.POWER_NOT_READY
    return None


@dataclass(frozen=True, slots=True)
class PowerReadiness:
    """``screen.readers.hud.PowerRead``'s fields from the Observation (memory: exact)."""

    index: int
    enabled: bool | None
    cooldown_frac: float | None
    uses_left: int | None
    power: str = ""


class _ShimHud:
    __slots__ = ("_shim",)

    def __init__(self, shim: "MemEstimateShim") -> None:
        self._shim = shim

    @property
    def toggles(self) -> dict[str, bool | None]:
        t = self._shim.tracker
        return t.toggles() if t is not None else {}

    @property
    def powers(self) -> tuple[PowerReadiness, ...]:
        return self._shim.power_readiness()

    @property
    def upgrade(self) -> Any:
        f = self._shim.screen_hud
        if f is None:
            return None
        hud = f()
        return getattr(hud, "upgrade", None) if hud is not None else None

    numbers: dict = {}
    sends: tuple = ()


class MemEstimateShim:
    """The memory estimate as ``ActionPlanner.plan`` / the verify predicates read it (module docstring)."""

    def __init__(self, stamped: Any, tracker: ToggleTracker | None, events: EventLog | None = None, *,
                 gd: Any = None, screen_hud: Callable[[], Any] | None = None) -> None:
        self.stamped = stamped
        self.estimate = getattr(stamped, "estimate", stamped)
        self.observation = getattr(self.estimate, "observation", None) or stamped.observation
        self.tracker = tracker
        self.events = events
        self.gd = gd
        self.screen_hud = screen_hud
        self.hud = _ShimHud(self)

    def power_readiness(self) -> tuple[PowerReadiness, ...]:
        out = []
        for i, pv in enumerate(self.observation.me.powers or ()):
            cd = None
            if self.gd is not None:
                pd = self.gd.powers.get(pv.power) if hasattr(self.gd.powers, "get") else None
                mc = float(getattr(pd, "max_cooldown", 0.0) or 0.0) if pd is not None else 0.0
                cd = min(1.0, max(0.0, float(pv.ready_in) / mc)) if mc > 0 else (0.0 if pv.ready_in <= 0 else 1.0)
            out.append(PowerReadiness(i, power_refusal(self.observation, pv.power) is None, cd, int(pv.uses_left),
                                      pv.power))
        return tuple(out)

    def __getattr__(self, name: str) -> Any:
        if name in ("estimate", "stamped"):
            raise AttributeError(name)
        return getattr(self.estimate, name)


# ------------------------------------------------------------------------------------------------------------------
# memory-exact verification
# ------------------------------------------------------------------------------------------------------------------
def _ev_kind(e: Any) -> str:
    k = getattr(e, "kind", "")
    return str(getattr(k, "value", k))


class MemCheck:
    """One ``verify`` step's predicate (``Step.check``) on a :class:`MemEstimateShim`: the effect of one action in
    the frames after its plan's frame (``since_tick``: events with ``tick >= since_tick``, i.e. produced by a later
    step). Either an event ``match`` (the first unclaimed matching event is claimed), a ``state`` predicate on
    the Observation or a ``frame`` predicate on the estimate (its ``snapshot``: the raw records). Once true it stays
    true; ``event`` / ``frame_tick`` / ``info`` / ``mismatch`` say what memory saw (the actuation row's ``effect``)."""

    def __init__(self, kind: str, note: str, since_tick: int, *, match: Callable[[Any], bool] | None = None,
                 state: Callable[[Any], bool] | None = None,
                 after: Callable[["MemCheck", Any], None] | None = None,
                 frame: Callable[[Any], bool] | None = None, ledger: "SendLedger | None" = None,
                 key: int | None = None) -> None:
        self.kind = kind
        self.note = note
        self.since_tick = int(since_tick)
        self._match = match
        self._state = state
        self._frame = frame
        self._after = after
        #: [send-verify] a send: its wave is the one :class:`SendLedger` assigns to order ``key`` (``match`` then
        #: only gathers ``seen_meanwhile``, it claims nothing)
        self.ledger = ledger
        self.key = key
        self.event: Any = None
        self.frame_tick: int | None = None
        self.info: dict[str, Any] = {}
        self.mismatch: str | None = None
        self.checks = 0
        #: (event, description) of the own effects a send's predicate saw in its window (``seen_meanwhile``)
        self.meanwhile: deque[tuple[Any, str]] = deque(maxlen=16)

    @property
    def passed(self) -> bool:
        return self.frame_tick is not None

    def __call__(self, est: Any) -> bool:
        if self.frame_tick is not None:
            return True
        self.checks += 1
        obs = est.observation
        if self.ledger is not None and self.key is not None:
            log = getattr(est, "events", None)
            if self._match is not None and log is not None:
                for _k, ev in log.after(self.since_tick):
                    self._match(ev)  # the own effects meanwhile (diagnostics); nothing is claimed
            got = self.ledger.verdict(self.key)
            if got is None or got[0] != "sent":
                return False
            ev = got[1]
            self.event = ev
            self.frame_tick = int(obs.tick)
            self.info = {"event": _ev_kind(ev), "event_tick": int(ev.tick), **dict(getattr(ev, "data", {}) or {})}
            if self._after is not None:
                self._after(self, ev)
            return True
        if self._match is not None:
            log = getattr(est, "events", None)
            if log is not None:
                entries = log.after(self.since_tick)
            else:
                entries = [(None, e) for e in (obs.events or ()) if int(e.tick) >= self.since_tick]
            for key, ev in entries:
                if not self._match(ev):
                    continue
                if key is not None and not log.claim(key):
                    continue
                self.event = ev
                self.frame_tick = int(obs.tick)
                self.info = {"event": _ev_kind(ev), "event_tick": int(ev.tick), **dict(getattr(ev, "data", {}) or {})}
                if self._after is not None:
                    self._after(self, ev)
                return True
            return False
        if self._state is not None and self._state(obs):
            self.frame_tick = int(obs.tick)
            return True
        if self._frame is not None and int(obs.tick) > self.since_tick and self._frame(est):
            self.frame_tick = int(obs.tick)
            return True
        return False

    def effect(self) -> dict[str, Any] | None:
        if not self.passed:
            return None
        out = {k: v for k, v in self.info.items() if isinstance(v, (int, float, str, bool)) or v is None}
        if self.mismatch:
            out["mismatch"] = self.mismatch
        return out


#: [send-verify] a send order whose last input is this long before the newest snapshot, with no wave of its set
#: assigned, did not go out; until then it is open (its order is on its way, never decided again). In the recorded
#: arena sessions a landed send's wave was in the first snapshot after its send-cell click (tools/
#: probe_send_verify.py: 0 ticks); the live frame-to-effect delay of orders is p90 2-3 s, rare 4-9 s, so a wave up to
#: 9 s after the click is still its click's
SEND_LAND_S = 9.0
#: the loop clock (input times) against the snapshots' source time (``feed.snap_log``): at most this apart (s)
SEND_CLOCK_TOL_S = 0.005
#: the verification bound of a send (``verify_bounds["SendBloons"]``, capture time from the click): the ledger's
#: window plus a frame (the file channel publishes about once a second), so a send is never failed while its ledger
#: verdict is open; the ledger decides which wave is the send's, so a long window does not let a send take another
#: send's wave
SEND_VERIFY_BOUND_S = SEND_LAND_S + 1.0
#: the game's queue of our sends on his field (``constants.SEND_QUEUE_SIZE``: ``IsBloonSendQueueFull``): a click
#: while it is full buys nothing
SEND_QUEUE_FULL = "send queue full"


@dataclass
class _SendOrder:
    key: int
    bloonset: str
    anchor: float  # when its newest input started (the send cell's click is an order's last input)
    t_last: float  # when its newest input was done
    event: Any = None
    capture: float | None = None
    queued: int | None = None  # our sends queued on his field in the last snapshot before its newest input


class SendLedger:
    """[send-verify] Which send order a wave of ours on his field belongs to: the anchored rule.

    The old send predicate claimed the first unclaimed ``send_queued`` of the set in a 2 s window from the plan's
    frame: a send that did not go out (his queue of our sends full: ``SEND_QUEUE_SIZE``) took the wave of the next
    send of the set, which then failed in turn (arena_20261107T053406Z seq 13-18: 13 verified on 14's wave ... 16
    on 18's; 17 failed and did not go out, 18 failed and had gone out). Here every own wave goes to the send order of
    its bloonset whose newest input (the cell click) started last before the snapshot that first shows it (an input
    acts at its mouse-down: the wave can show 50 ms before the click call returns, so the start counts), within
    :data:`SEND_LAND_S` after that input was done; an order with no wave once a snapshot captured
    :data:`SEND_LAND_S` after its last input has been seen did not go out (``queued``: the queue it met).

    ``input(key, bloonset, t0, t1)``: an input of send order ``key`` started at ``t0`` and was done at ``t1`` (the
    loop clock; the input gate, executor thread). ``snapshot(capture, events, queued)``: one imported snapshot in
    order, its source time, our ``send_queued`` events it first shows and our sends queued on his field (loop
    thread). ``verdict(key)``: ("sent", event, capture) / ("not sent", queued, None) / None (open). Thread-safe."""

    def __init__(self, land_s: float = SEND_LAND_S, tol_s: float = SEND_CLOCK_TOL_S, keep_s: float = 120.0) -> None:
        self.land_s = float(land_s)
        self.tol_s = float(tol_s)
        self.keep_s = float(keep_s)
        self._lock = threading.Lock()
        self._orders: dict[int, _SendOrder] = {}
        self._loose: list[tuple[float, Any]] = []  # (capture, event) no order took (yet)
        self._queue: deque[tuple[float, int | None]] = deque(maxlen=4096)  # (capture, queued) per snapshot
        self.newest: float = -math.inf
        self.unexplained: int = 0  # own waves no order took

    def input(self, key: int, bloonset: str, t0: float, t1: float | None = None) -> None:
        t0 = float(t0)
        t1 = t0 if t1 is None else max(t0, float(t1))
        with self._lock:
            o = self._orders.get(int(key))
            if o is None:
                o = _SendOrder(int(key), str(bloonset), t0, t1)
                self._orders[int(key)] = o
            elif o.event is None:
                o.anchor, o.t_last = max(o.anchor, t0), max(o.t_last, t1)
            # the queue the click met: the last snapshot captured before it (now, when a later one is in already;
            # else when the first later one comes in: :meth:`snapshot`)
            o.queued = None
            if self._queue and self._queue[-1][0] > o.anchor + self.tol_s:
                o.queued = next((n for c, n in reversed(self._queue) if c <= o.anchor + self.tol_s), None)
            loose, self._loose = self._loose, []
            for c, e in loose:  # a wave seen before its input was noted (thread race)
                if not self._assign(c, e):
                    self._loose.append((c, e))

    def _assign(self, capture: float, e: Any) -> bool:
        bs = (getattr(e, "data", None) or {}).get("bloonset")
        cands = [o for o in self._orders.values() if o.event is None and o.bloonset == bs
                 and o.anchor <= capture + self.tol_s and capture <= o.t_last + self.land_s + self.tol_s]
        if not cands:
            return False
        o = max(cands, key=lambda x: x.anchor)
        o.event, o.capture = e, float(capture)
        return True

    def snapshot(self, capture: float, events: Iterable[Any] = (), queued: int | None = None) -> None:
        c = float(capture)
        with self._lock:
            if self._queue:
                pc, pq = self._queue[-1]
                for o in self._orders.values():  # the first snapshot after a click: the one before is what it met
                    if o.queued is None and pc <= o.anchor + self.tol_s < c:
                        o.queued = pq
            for e in events:
                if not self._assign(c, e):
                    self._loose.append((c, e))
            self._queue.append((c, None if queued is None else int(queued)))
            self.newest = max(self.newest, c)
            keep = []
            for lc, e in self._loose:
                if lc >= self.newest - self.land_s:
                    keep.append((lc, e))
                else:
                    self.unexplained += 1
            self._loose = keep
            old = [k for k, o in self._orders.items() if o.t_last < self.newest - self.keep_s]
            for k in old:
                del self._orders[k]

    def verdict(self, key: int) -> tuple[str, Any, float | None] | None:
        with self._lock:
            o = self._orders.get(int(key))
            if o is None:
                return None
            if o.event is not None:
                return "sent", o.event, o.capture
            if self.newest >= o.t_last + self.land_s:
                return "not sent", o.queued, None
            return None

    def order(self, key: int) -> _SendOrder | None:
        with self._lock:
            return self._orders.get(int(key))


def _ability_left(tv: Any, slot: int | None) -> float | None:
    rows = tuple(getattr(tv, "ability_ready", None) or ())
    if not rows:
        return None
    for s, left in rows:
        if slot is None or int(s) == int(slot):
            return float(left)
    return None


def manual_aim(est: Any, importer: Any, slot: int, tower_id: int) -> tuple[float, float] | None:
    """Our tower ``tower_id``'s manual aim point (side-local) in the estimate's newest frame: the tower record's
    ``manual_x/y`` (CBaseTower+0x264/+0x268, trace format v3+), found through the importer's game id -> tower id
    map. None: no snapshot, no record or no aim field (NaN: a v2 trace)."""
    snap = getattr(est, "snapshot", None)
    frame = getattr(snap, "frame", None)
    fr = frame(int(slot)) if callable(frame) else None
    ids = getattr(importer, "tower_ids", None)
    if fr is None or ids is None:
        return None
    gid = next((g for g, s in ids[int(slot)].items() if s == tower_id), None)
    if gid is None:
        return None
    for rec in getattr(fr, "towers", ()) or ():
        if int(rec["id"]) != gid:
            continue
        mx, my = rec.get("manual_x"), rec.get("manual_y")
        if mx is None or my is None or math.isnan(float(mx)) or math.isnan(float(my)):
            return None
        return tuple(float(v) for v in importer.ctx.xy(int(slot), float(mx), float(my)))  # type: ignore[return-value]
    return None


@dataclass
class MemoryActionPlanner(ActionPlanner):
    """``ActionPlanner`` with memory-exact verification (module docstring). ``tracker`` / ``events``: set by
    :class:`ScreenActuator` when None. ``screen_estimator``: a screen estimate source; when given, the "upgrade
    panel open" check of the select step is kept (the shim's ``hud.upgrade`` reads it), else it becomes a fixed
    ``panel_wait_s`` wait."""

    tracker: ToggleTracker | None = None
    events: EventLog | None = None
    #: [send-verify] the anchored send rule (:class:`SendLedger`) and the order being planned (a callable -> its
    #: ticket); set by :class:`ScreenActuator`. None: the old claim-in-a-window send predicate
    send_ledger: Any = None
    current_ticket: Any = None
    screen_estimator: Any = None
    panel_wait_s: float = 0.15
    #: [e10_match11] hovers per own pickup id, counted as the CollectAt's hover steps are planned (go time);
    #: shared with :class:`ScreenActuator` (its ``_hovers``), None: created at the first collect
    collect_hovers: dict[int, int] | None = None
    verify_timeout_s: float = 1.0
    place_tol: float = 2.0
    #: UseAbility: the ability timer must rise by this many seconds over its value at plan time
    ability_rise_s: float = 0.5
    #: SetAimPoint: the importer (``tower_ids``, ``ctx.xy``) the frame's tower record is read through
    importer: Any = None
    #: SetAimPoint: the manual aim point must come within this many units of the target
    aim_tol: float = 8.0
    #: the tower-panel guard's screen source (:meth:`before_click`): a callable -> the demangled classes of the top
    #: screen's subtree (None: unreadable), "auto" = the dylib's ``/btdb_screen`` segment (attached lazily, only
    #: behind a real backend), None = no guard
    screen_classes: Any = "auto"
    #: the guard's re-read: poll every ``panel_poll_s`` for at most ``panel_wait_s`` (the tree updates at each DrawView)
    panel_poll_s: float = 0.05
    panel_wait_s: float = 0.5
    #: PlaceTower (:meth:`place_point`): a click lands up to about 0.35 units off the asked point (bench_1: (220, 300)
    #: -> (220.09, 300.35); arena match 2: (22, 204) -> (21.94, 204.28)), so a point whose footprint is legal only
    #: to within that of the side rect / mask edge is refused by the client. Such a point is moved to the nearest
    #: one (``place_step`` grid, at most ``place_move_max`` units away) whose footprint stays legal ``place_margin``
    #: units around it (a big footprint: ``place_margin_big``), on the importer's side state (no importer, or no
    #: such point: the point as asked). bench_3 row 7: park's farm spot (22, 20) sits in the corner of the top rect
    #: edge and a 45-degree mask edge, the nearest point with room was 3.16 units away, beyond the old 3
    place_margin: float = 1.0
    place_margin_big: float = PLACE_MARGIN_BIG
    place_step: float = 0.5
    place_move_max: float = 6.0
    #: the pro gap tables and this session's RNG (``screen.actuator.HumanGaps``; every input gap is drawn from them,
    #: and the placement jitter); None: the ``timing`` constants and no jitter
    human: Any = field(default_factory=HumanGaps.load)
    #: PlaceTower jitter (:meth:`place_point`): a Gaussian offset of the measured pro spot scatter (``human.jitter``,
    #: per footprint size class), drawn again beyond its p95 or where the footprint loses its room, at most
    #: ``place_jitter_tries`` times (then the unjittered point)
    place_jitter: bool = True
    place_jitter_tries: int = PLACE_JITTER_TRIES
    #: the newest placement's jitter record (also noted on the executor's pacer: the actuation row's ``gaps``)
    last_jitter: Any = field(default=None, init=False, repr=False)
    _roles: Any = field(default=None, init=False, repr=False)
    _mem: Any = field(default=None, init=False, repr=False)
    _mem_retry: float = field(default=0.0, init=False, repr=False)

    _DESELECTED = (UpgradeTower, SetTargeting, UseAbility, WithdrawBank)

    # ---- the tower-panel guard ----------------------------------------------------------------------------------
    def click_role(self, x: float, y: float) -> tuple[str, str] | None:
        """``(layout key, "free" | "panel")`` of the button whose centre is the window point ``(x, y)``: "free" =
        a HUD button a selected tower's panel covers or must not be open for (:data:`GUARD_FREE_PREFIXES`), "panel"
        = a button of that panel (:data:`GUARD_PANEL_KEYS`); None for any other point (the field, Escape)."""
        if self._roles is None:
            roles = []
            for key in self.calib.layout.buttons:
                kind = ("free" if key.startswith(GUARD_FREE_PREFIXES) else
                        "panel" if key in GUARD_PANEL_KEYS else None)
                if kind is None:
                    continue
                try:
                    roles.append((self.button_pt(key), key, kind))
                except (PlanError, KeyError, AttributeError, TypeError):
                    continue
            self._roles = roles
        for (px, py), key, kind in self._roles:
            if abs(px - x) < 1e-6 and abs(py - y) < 1e-6:
                return key, kind
        return None

    def _screen_source(self, io: Any) -> Callable[[], Sequence[str] | None] | None:
        src = self.screen_classes
        if src is None:
            return None
        if isinstance(src, str):  # "auto": the real game's segment, never behind a dry-run backend
            return None if isinstance(getattr(io, "inner", io), DryRunBackend) else self._segment_classes
        return src

    def _segment_classes(self) -> tuple[str, ...] | None:
        import time

        from bloonsim.btv import memscreen as M

        if self._mem is None:
            now = time.monotonic()
            if now < self._mem_retry:
                return None
            try:
                self._mem = M.ScreenReader.attach(M.DEFAULT_NAME)
            except OSError:
                self._mem_retry = now + 5.0
                return None
        snap = self._mem.read()
        if snap is None or snap.dormant or snap.age_s() > 2.0:
            return None
        return tuple(e.class_name for e in snap.top_subtree())

    @staticmethod
    def panel_in(classes: Sequence[str]) -> str | None:
        """The selected tower's panel class among ``classes`` (:data:`TOWER_PANEL_CLASSES`), None when none is up."""
        return next((c for c in classes if re.search(TOWER_PANEL_CLASSES, c)), None)

    def _await_panel(self, read: Callable[[], Sequence[str] | None], io: Any, up: bool) -> bool:
        """Re-read until the panel is ``up`` (True) / gone (False) or ``panel_wait_s`` passed; whether it is."""
        waited = 0.0
        while True:
            classes = read()
            if classes is not None and (self.panel_in(classes) is not None) == up:
                return True
            if waited >= self.panel_wait_s:
                return False
            io.sleep(self.panel_poll_s)
            waited += self.panel_poll_s

    def before_click(self, x: float, y: float, io: Any) -> dict[str, Any] | None:
        """The guard, run by :class:`InputGate` right before every click (``io``: the gate). A "free" button while a
        tower panel is up (arena match 2: a placed tower stays selected and its panel covers the send panel, so
        send clicks bought its upgrades and a shop click hit Sell): Escape, re-read until the panel is gone (else
        :class:`PanelGuardError`, nothing clicked); returns what it did. A "panel" button (up:0 / up:1 / sell /
        target / aim) with no panel up after the re-read: :class:`PanelGuardError` (a click there would land on the
        send panel or the shop). The segment names screen classes only, not the selected tower: the select click
        before it is what makes the panel the intended tower's. Unreadable segment / no source: no guard (None)."""
        role = self.click_role(x, y)
        read = self._screen_source(io) if role is not None else None
        classes = read() if read is not None else None
        if classes is None:
            return None
        key, kind = role
        panel = self.panel_in(classes)
        if kind == "free":
            if panel is None:
                return None
            io.key("escape")
            if not self._await_panel(read, io, up=False):
                raise PanelGuardError(f"panel guard: {panel} still up after Escape before {key}: not clicked")
            return {"key": key, "panel": panel, "did": "escape"}
        if panel is not None or self._await_panel(read, io, up=True):
            return None
        raise PanelGuardError(f"panel guard: no tower panel (CTowerUpgradeScreen_Tablet) up before {key}: "
                              f"not clicked (it would land on the HUD under it)")

    # ---- the placement point ------------------------------------------------------------------------------------
    def _placeable(self, tower: str, est: Any) -> Callable[[float, float], bool] | None:
        """``(x, y) -> the sim's can_place`` for ``tower`` on our side of the importer's state (None: no importer /
        game data / side)."""
        imp = self.importer
        if imp is None or self.gd is None:
            return None
        try:
            from bloonsim.engine.placement import can_place

            side = imp.ms.sides[int(est.observation.player)]
            map_name = imp.ctx.config.map_name
        except (AttributeError, ImportError, IndexError, KeyError, TypeError, ValueError):
            return None
        gd = self.gd
        return lambda x, y: can_place(side, gd, map_name, tower, float(x), float(y)).ok

    def _big_footprint(self, tower: str) -> bool:
        """Whether ``tower``'s footprint is at least :data:`PLACE_BIG_FOOTPRINT` units across (no data: False)."""
        try:
            from bloonsim.engine.placement import footprint_of

            fp = footprint_of(self.gd, tower)
            size = 2.0 * float(fp.radius) if fp.use_radius else max(float(fp.w), float(fp.h))
        except (AttributeError, ImportError, KeyError, TypeError, ValueError):
            return False
        return size >= PLACE_BIG_FOOTPRINT

    def place_rings(self, tower: str) -> list[list[tuple[float, float]]]:
        """The room tests :meth:`place_point` tries, strictest first: each a list of offsets at which the footprint
        must be legal too. A small footprint: the 8 points of the square ``place_margin`` units around (as before).
        A big one: first the 8 points of the circle of radius ``place_margin_big`` (a click error up to that in any
        direction), then the small test."""
        m = float(self.place_margin)
        rings = []
        if m > 0.0:
            rings.append([(m * dx, m * dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy])
        mb = float(self.place_margin_big)
        if mb > 0.0 and self._big_footprint(tower):
            d = mb / math.sqrt(2.0)
            rings.insert(0, [(mb, 0.0), (-mb, 0.0), (0.0, mb), (0.0, -mb), (d, d), (d, -d), (-d, d), (-d, -d)])
        return rings

    def place_point(self, action: PlaceTower, est: Any) -> tuple[float, float]:
        """Where to click for ``action``: the nearest point (``place_step`` grid, at most ``place_move_max`` units
        from the asked one; the asked point itself first) whose footprint is legal at every offset of the first
        room test of :meth:`place_rings` that has such a point, else the asked point. Bench_1 row 1: the book's
        BananaFarm spot (220, 300) on bloon_circles leaves 0.05 units to the side rect's right and bottom edges
        (40 x 40 footprint); the click landed at (220.09, 300.35), out of the rect, and the client placed nothing
        (the BombTower's radius-10 circle at the same point fits). Bench_3 row 7: park's farm spot (22, 20) leaves
        0.05 units to the top rect edge and sits on the mask's 45-degree edge of the top-left corner; no point with
        the 1-unit room lay within the then 3 units (the nearest, (25, 21), is 3.16 away), so the point went as
        asked, the click landed at (21.94, 20.15), across the mask edge, and the client placed nothing (a pro's farm
        at (23.94, 20.96) and the BombTower at (21.94, 20.15) landed).

        Then the jitter (:meth:`jitter_point`): the click goes to a random point around that one, never the same point
        twice."""
        x, y, legal, ring = self._place_base(action, est)
        return self.jitter_point(action, (x, y), legal, ring)

    def _place_base(self, action: PlaceTower, est: Any
                    ) -> tuple[float, float, Callable[[float, float], bool] | None, list | None]:
        """(x, y, the cached can_place, the room test the point passed (None: none did / no importer))."""
        x0, y0 = float(action.x), float(action.y)
        ok = self._placeable(action.tower, est)
        rings = self.place_rings(action.tower) if ok is not None else []
        if not rings:
            return x0, y0, None, None
        seen: dict[tuple[float, float], bool] = {}

        def legal(x: float, y: float) -> bool:
            k = (round(x, 6), round(y, 6))
            if k not in seen:
                seen[k] = bool(ok(x, y))
            return seen[k]

        step, top = float(self.place_step), float(self.place_move_max)
        n = int(top / step + 1e-9)
        offs = [(0.0, 0.0)] + sorted(((i * step, j * step) for i in range(-n, n + 1) for j in range(-n, n + 1)
                                      if (i or j) and math.hypot(i, j) * step <= top + 1e-9),
                                     key=lambda d: (math.hypot(*d), d))
        try:
            for ring in rings:
                for dx, dy in offs:
                    x, y = x0 + dx, y0 + dy
                    if legal(x, y) and all(legal(x + rx, y + ry) for rx, ry in ring):
                        return x, y, legal, ring
        except Exception:  # noqa: BLE001 - the importer's state changed under the check: the point as asked
            return x0, y0, None, None
        return x0, y0, legal, None

    def jitter_point(self, action: PlaceTower, base: tuple[float, float],
                     legal: Callable[[float, float], bool] | None, ring: list | None) -> tuple[float, float]:
        """``base`` plus a random offset: each coordinate Gaussian with the measured pro spot scatter of the tower's
        size class (``human.jitter``: ``tools/timing_tables.py`` ``placement_scatter``, sigma 1.68 units small /
        1.46 big), drawn again when it lies beyond the scatter's radial p95 or when the footprint is not legal there
        with the room ``base`` kept (``ring``; the loosest test when ``base`` passed none), at most
        ``place_jitter_tries`` draws, then ``base``. No ``human`` / no can_place (no importer): ``base`` (the client's
        ghost and the memory predicate stay the checks). The record goes to :attr:`last_jitter` and the pacer's log."""
        h = self.human
        bx, by = float(base[0]), float(base[1])
        rec: dict[str, Any] = {"tower": action.tower, "base": [round(bx, 3), round(by, 3)]}
        out = (bx, by)
        if h is None or not self.place_jitter:
            rec["why"] = "no jitter (no tables / off)"
        elif legal is None:
            rec["why"] = "no can_place (no importer side state): not jittered"
        else:
            big = self._big_footprint(action.tower)
            sigma, bound = h.place_sigma(big), h.place_bound(big)
            room = ring if ring is not None else (self.place_rings(action.tower) or [[]])[-1]
            # the room test twice as dense (the ring and itself turned by 22.5 degrees): a jittered point must not
            # keep less room than the edge move gave between the ring's own points
            c, s = math.cos(math.pi / 8.0), math.sin(math.pi / 8.0)
            room = list(room) + [(rx * c - ry * s, rx * s + ry * c) for rx, ry in room]
            rec.update(size="big" if big else "small", sigma=sigma, bound=bound)
            if not sigma or not bound:
                rec["why"] = "no measured scatter"
            else:
                tries = 0
                for tries in range(1, max(1, int(self.place_jitter_tries)) + 1):
                    dx, dy = h.rng.gauss(0.0, sigma), h.rng.gauss(0.0, sigma)
                    if math.hypot(dx, dy) > bound:
                        continue
                    # the draw, then its mirror (a spot moved off an edge has room on one side only)
                    for sx, sy in ((dx, dy), (-dx, -dy)):
                        x, y = bx + sx, by + sy
                        try:
                            good = legal(x, y) and all(legal(x + rx, y + ry) for rx, ry in room)
                        except Exception:  # noqa: BLE001 - the importer's state changed under the check: base
                            good = False
                        if good:
                            out = (x, y)
                            rec.update(offset=[round(sx, 3), round(sy, 3)], r=round(math.hypot(sx, sy), 3))
                            break
                    if out != (bx, by):
                        break
                rec["tries"] = tries
                if out == (bx, by):
                    rec["why"] = f"no legal draw in {tries}: the unjittered point"
        rec["point"] = [round(out[0], 3), round(out[1], 3)]
        self.last_jitter = rec
        p = getattr(self, "pacer", None)
        if p is not None:
            p.note(place_jitter=rec)
        return out

    def can_aim_mortar(self) -> bool:
        """Whether the layout places the Mortar's target button (``aim``, not in ``pending_buttons``)."""
        return (AIM_BUTTON not in tuple(self.opt.get("pending_buttons") or ())
                and self.calib.resolved.button_centre(AIM_BUTTON) is not None)

    def pending_reason(self, action: Any) -> str | None:
        """The pending layout button (``pending_buttons``) ``action`` needs, as the reason text; None when it needs
        none. Such an action can only end in a PlanError before any input (the arena's send panel, toggles, ability,
        withdraw: E10), so :class:`ScreenActuator` refuses it at submit without counting it towards the caps."""
        from bloonsim.screen.layout import is_pending

        keys: list[str] = []
        if isinstance(action, SendBloons):
            if not self.opt.get("send_panel_always_open"):
                keys.append("send_panel")
            keys.append(f"send:{action.bloonset}")
        elif isinstance(action, UseAbility):
            keys.append("ability")
        elif isinstance(action, WithdrawBank):
            keys.append("withdraw")
        for k in keys:
            if is_pending(self.calib.layout, k):
                return f"layout {self.calib.layout.name!r}: button {k!r} is pending (not measured yet)"
        return None

    def _aim_steps(self, action: SetAimPoint, est: Any) -> list[Step]:
        """SetAimPoint's gesture (module docstring); the ``verify`` placeholder marks where the memory predicate
        goes (``plan``)."""
        from bloonsim.live.aim import ACTIVE, PASSIVE, clamp_to_map

        tv = self._tower(est, action.tower_id)
        x, y = clamp_to_map(action.x, action.y)
        pt = self.field_pt(x, y)
        mark = Step("verify", note="aim")
        if tv.targeting == PASSIVE:  # the hover point: every Dartling takes it, no click
            return [Step("move", pt, note=f"aim the Dartlings at {x:.1f},{y:.1f}"), mark]
        if tv.targeting == ACTIVE:
            if not self.can_aim_mortar():
                raise PlanError(f"Mortar aim: layout {self.calib.layout.name!r} has no '{AIM_BUTTON}' button (the "
                                f"tower panel's target button: needs the owner's screenshot, LIVE_CALIBRATION §7b)")
            return (self._select(est, action.tower_id)
                    + [Step("click", self.button_pt(AIM_BUTTON), note="target button", gap="hud_field"),
                       Step("click", pt, note=f"target {x:.1f},{y:.1f}", gap="hud_field"), mark]
                    + self._deselect())
        raise PlanError(f"SetAimPoint on tower {action.tower_id} in mode {tv.targeting!r} (not a manual mode)")

    def plan(self, action: Any, est: Any) -> list[Step]:
        if isinstance(action, ActivatePower):  # the engine's own checks first: a refused power is not clicked
            why = power_refusal(est.observation, action.power)
            if why is not None:
                pv = next((p for p in (est.observation.me.powers or ()) if p.power == action.power), None)
                detail = action.power if pv is None else \
                    f"{action.power} uses left {int(pv.uses_left)}, ready in {float(pv.ready_in):.3f} s"
                raise GameRefusal(why, f"{detail} at tick {int(est.observation.tick)}")
        if isinstance(action, SendBloons):  # camo / regrow wanted before its toggle unlocks: the engine refuses it
            locked = self.locked_toggles(est.observation)
            for key, want in (("camo", action.camo), ("regrow", action.regrow)):
                if want and key in locked:
                    raise GameRefusal(RejectReason.MODIFIER_LOCKED, f"{action.bloonset} with {key}: the {key} "
                                      f"toggle is {locked[key]}, at tick {int(est.observation.tick)}")
        asked = None
        if isinstance(action, PlaceTower):  # an edge spot is moved inward before the clicks (place_point)
            x, y = self.place_point(action, est)
            if (x, y) != (float(action.x), float(action.y)):
                asked = (float(action.x), float(action.y))
                action = replace(action, x=x, y=y)
        if isinstance(action, SetAimPoint):
            steps = self._aim_steps(action, est)
        elif isinstance(action, CollectAt):
            # [live-collect] the client is in mouse input mode: CGameHudScreen::CollectableInput samples the cursor
            # every tick and a cursor pull (CCollectCollectableTask) claims the first own pickup within 20 of it,
            # pulls it to the cursor at 600/s and collects it (engine.collectables.hover_collect; match 2 tick 1177:
            # the bot's cursor resting on the farm collected its first banana, cash 300 -> 360). No click: the
            # click path is the touch branch, and a click on a tower under a banana would open its panel. The
            # pointer rests on each own pickup within 40 of the point (the decision's cluster, BananaPolicy
            # click_radius), nearest first, at its position in the plan's Observation
            from bloonsim.engine.collectables import HOVER_CLAIM_RANGE

            ax, ay = float(action.x), float(action.y)
            near = sorted((math.hypot(c.x - ax, c.y - ay), c.id, c) for c in
                          (est.observation.my_board.collectables or ())
                          if math.hypot(c.x - ax, c.y - ay) <= 2.0 * HOVER_CLAIM_RANGE)
            steps = []
            # [e10_match11] the hovers are counted here, as they go out (ScreenActuator.collect_refusal's cap): the
            # count at submit took every re-issued collect of a pickup still queued as a hover, 9 "not taken after
            # 3 hovers" refusals of pickups the first collect then took
            hv = self.collect_hovers
            if hv is None:
                hv = self.collect_hovers = {}
            for _d, _i, c in near[:4]:
                hv[int(c.id)] = hv.get(int(c.id), 0) + 1
            for _d, _i, c in near[:4]:  # the 0.1 s rest is the client's: its cursor pull claims the pickup
                steps += [Step("move", self.field_pt(c.x, c.y), note=f"hover pickup {c.id} at {c.x:.1f},{c.y:.1f}",
                               gap="hover"),
                          Step("wait", seconds=0.1)]
            # [live-collect-now] park: the pointer rests on our nearest BananaFarm after the sweep (owner, match 2:
            # "keep the mouse near the edge for collection"): its next pickups land within the client's 20-unit pull
            farms = [(math.hypot(float(t.x) - ax, float(t.y) - ay), float(t.x), float(t.y))
                     for t in (est.observation.my_board.towers or ())
                     if str(getattr(t, "type_name", "")) == "BananaFarm"]
            if steps and farms:
                _d, fx, fy = min(farms)
                steps.append(Step("move", self.field_pt(fx, fy), note=f"park at farm {fx:.1f},{fy:.1f}",
                                  gap="hover"))
        else:
            steps = list(super().plan(action, est))
        check = self.memory_check(action, est, asked=asked)
        out: list[Step] = []
        at: int | None = None
        for s in steps:
            if s.kind != "verify":
                out.append(s)
                continue
            if s.note == "upgrade panel open":
                if self.screen_estimator is not None:
                    out.append(s)
                else:
                    out.append(Step("wait", seconds=self.panel_wait_s, note="panel open (fixed wait: memory cannot "
                                                                             "see the panel)"))
                continue
            if at is None:
                at = len(out)  # the screen predicate's place: replaced by the memory predicate
        if check is not None:
            if at is None:
                tail = len(self._deselect()) if isinstance(action, self._DESELECTED) else 0
                at = len(out) - tail
            out.insert(at, Step("verify", note=check.note, timeout=self.verify_timeout_s, check=check))
        return out

    def memory_check(self, action: Any, est: Any, *, asked: tuple[float, float] | None = None) -> MemCheck | None:
        """The memory predicate of ``action`` planned on ``est`` (None: nothing in memory shows its effect).
        ``asked``: a PlaceTower's point before :meth:`place_point` moved it (the note and the effect name it)."""
        obs = est.observation
        me = int(obs.player)
        opp = 1 - me
        t0 = int(obs.tick)
        if isinstance(action, PlaceTower):
            ax, ay, tol, tower = float(action.x), float(action.y), float(self.place_tol), action.tower

            def m_place(e: Any) -> bool:
                d = e.data or {}
                return (_ev_kind(e) == "tower_placed" and e.player == me and e.side == me and d.get("type") == tower
                        and d.get("x") is not None and math.hypot(float(d["x"]) - ax, float(d["y"]) - ay) <= tol)

            note = f"tower_placed {tower} at {ax:.1f},{ay:.1f}"
            after = None
            if asked is not None:
                note += f" (moved from the asked spot {asked[0]:.1f},{asked[1]:.1f}: room and jitter)"

                def after(chk: MemCheck, e: Any, a: tuple[float, float] = asked) -> None:
                    chk.info.update(asked_x=a[0], asked_y=a[1])

            return MemCheck("place", note, t0, match=m_place, after=after)
        if isinstance(action, UpgradeTower):
            tv = self._tower(est, action.tower_id)
            tier = (tv.p1, tv.p2)[action.path] + 1
            tid, path = int(action.tower_id), int(action.path)

            def m_up(e: Any) -> bool:
                d = e.data or {}
                return (_ev_kind(e) == "tower_upgraded" and e.player == me and int(d.get("tower_id", -1)) == tid
                        and int(d.get("path", -1)) == path and int(d.get("tier", -1)) == tier)

            return MemCheck("upgrade", f"tower_upgraded {tid} path {path + 1} tier {tier}", t0, match=m_up)
        if isinstance(action, SellTower):
            tid = int(action.tower_id)
            self._tower(est, tid)

            def m_sell(e: Any) -> bool:
                return _ev_kind(e) == "tower_sold" and e.player == me and int((e.data or {}).get("tower_id", -1)) == tid

            return MemCheck("sell", f"tower_sold {tid}", t0, match=m_sell)
        if isinstance(action, SetTargeting):
            tv = self._tower(est, action.tower_id)
            tid, mode = int(action.tower_id), action.mode
            if tv.targeting == mode:
                return MemCheck("target", f"targeting already {mode}", t0, state=lambda o: True)

            def m_target(e: Any) -> bool:
                d = e.data or {}
                return (_ev_kind(e) == "targeting_changed" and e.player == me and int(d.get("tower_id", -1)) == tid
                        and d.get("mode") == mode)

            return MemCheck("target", f"targeting_changed {tid} -> {mode}", t0, match=m_target)
        if isinstance(action, SendBloons):
            bs = action.bloonset
            want = {"camo": bool(action.camo), "regrow": bool(action.regrow)}
            have = est.hud.toggles if getattr(est, "hud", None) is not None else {}
            believed = ToggleTracker.believed_after(have, want["camo"], want["regrow"])
            locked = self.locked_toggles(obs) if hasattr(self, "locked_toggles") else {}
            for k in locked:  # the plan does not click a locked toggle: the state stays as it was
                believed[k] = have.get(k)
            tracker = self.tracker
            moab = self._moab_class(bs)
            opt = next((o for o in (getattr(obs, "send_menu", None) or ()) if o.bloonset == bs), None)
            cash0 = getattr(getattr(obs, "me", None), "cash", None)
            # the game's signal (e10_match2 trace, 15 of 15 landed sends): our cash drops by the set's price and the
            # wave enters the opponent's field (our mirror of it: SendBloons charges and calls SendBloonWave in one
            # call) on the click's tick or the next one; the importer turns the wave into ``send_queued`` (tick T-1
            # of the frame it first shows in), so the event alone is the landed send and the 1 s verify window covers
            # the observed 0-1 tick delay with the feed's frame period. The other own effects seen in the window are
            # kept (``seen_meanwhile``): a click that landed on a tower panel (match 2: upgrades bought, a sale) or on
            # another cell shows there instead of a bare "verify failed".
            meanwhile: deque[str] = deque(maxlen=4)

            def m_send(e: Any) -> bool:
                k, d = _ev_kind(e), (e.data or {})
                if k == "send_queued" and e.player == me and e.side == opp and d.get("bloonset") == bs:
                    return True
                if e.player == me and k in ("send_queued", "tower_upgraded", "tower_sold", "tower_placed"):
                    parts = [f"t{int(e.tick)}", k]
                    if k == "send_queued":
                        parts.append(str(d.get("bloonset")))
                    else:
                        parts += [str(x) for x in (d.get("type"), d.get("tower_id")) if x is not None]
                        if k == "tower_upgraded":
                            parts.append(f"path {d.get('path')} tier {d.get('tier')}")
                        money = d.get("cost", d.get("value"))
                        if money is not None:
                            parts.append(f"${float(money):g}")
                    what = " ".join(parts)
                    if what not in meanwhile:
                        meanwhile.append(what)
                        chk_box[0].info["seen_meanwhile"] = list(meanwhile)
                        # the event too: with detached verification the next orders' effects fall inside this
                        # window; the row leaves out the ones another order's verification claimed (``_row``)
                        chk_box[0].meanwhile.append((e, what))
                return False

            def after_send(chk: MemCheck, e: Any) -> None:
                d = e.data or {}
                actual = {"camo": bool(d.get("camo")), "regrow": bool(d.get("regrow"))}
                if opt is not None:
                    chk.info["price"] = float(opt.cost)
                if cash0 is not None:
                    chk.info["cash_at_plan"] = float(cash0)
                chk.info["believed"] = dict(believed)
                if moab:  # a MOAB-class send accepts the toggles but carries no modifier: nothing to compare
                    return
                if actual != want:
                    chk.mismatch = f"modifiers camo={actual['camo']} regrow={actual['regrow']}, wanted " \
                                   f"camo={want['camo']} regrow={want['regrow']}"
                if tracker is not None:
                    tracker.correct(believed, actual)

            # [send-verify] the anchored rule when the actuator keeps a ledger: this order's own wave, never a later
            # send's (the order is the executor's current ticket: plan runs on its worker inside the order)
            tk = self.current_ticket() if callable(self.current_ticket) else None
            key = getattr(tk, "seq", None) if tk is not None and getattr(tk, "action", None) is action else None
            ledger = self.send_ledger if key is not None else None
            chk_box = [MemCheck("send", f"send_queued {bs} on the opponent's field", t0, match=m_send,
                                after=after_send, ledger=ledger, key=key)]
            return chk_box[0]
        if isinstance(action, ActivatePower):
            pw = action.power

            def m_power(e: Any) -> bool:
                return _ev_kind(e) == "power_activated" and e.player == me and (e.data or {}).get("power") == pw

            return MemCheck("power", f"power_activated {pw}", t0, match=m_power)
        if isinstance(action, UseAbility):
            tv = self._tower(est, action.tower_id)
            tid, slot = int(action.tower_id), action.slot
            left0 = _ability_left(tv, slot) or 0.0
            rise = float(self.ability_rise_s)

            def s_ability(o: Any) -> bool:
                t = next((x for x in (o.my_board.towers or ()) if x.id == tid), None)
                left = _ability_left(t, slot) if t is not None else None
                return left is not None and left > left0 + rise

            return MemCheck("ability", f"ability timer of {tid} rises above {left0 + rise:.1f} s", t0, state=s_ability)
        if isinstance(action, SetAimPoint):
            from bloonsim.live.aim import clamp_to_map

            tid = int(action.tower_id)
            self._tower(est, tid)
            ax, ay = clamp_to_map(action.x, action.y)
            tol, imp = float(self.aim_tol), self.importer
            if imp is None:
                return None
            chk = MemCheck("aim", f"manual aim of {tid} within {tol:g} of {ax:.1f},{ay:.1f}", t0)

            def f_aim(e: Any) -> bool:
                p = manual_aim(e, imp, me, tid)
                if p is None or math.hypot(p[0] - ax, p[1] - ay) > tol:
                    return False
                chk.info = {"tower_id": tid, "manual_x": round(p[0], 3), "manual_y": round(p[1], 3)}
                return True

            chk._frame = f_aim
            return chk
        if isinstance(action, CollectAt):
            # [live-collect] the hovered pickups (plan: own pickups within 40 of the point): one of them leaves the
            # Observation before its expiry (its last expires_in above 0.25 s; a pickup that never expires shows 0
            # from the start): collected (only our cursor pull takes an own pickup before it expires).
            # [e10_match11] the cash is evidence, not the verdict: the verification is detached, so the next
            # orders (eco sends, purchases) spend in the same frames, and the payout can land a frame apart from
            # the pickup leaving the list; 5 collects whose pickup was gone before expiry failed on "cash up" and
            # two in a row blocked the spot. ``info``: ``paid`` = the cash rose in the frame it left or the frame
            # before, with the cash before / after
            from bloonsim.engine.collectables import HOVER_CLAIM_RANGE

            ax, ay = float(action.x), float(action.y)
            want = {c.id: c for c in (obs.my_board.collectables or ())
                    if math.hypot(c.x - ax, c.y - ay) <= 2.0 * HOVER_CLAIM_RANGE}
            if not want:
                chk = MemCheck("collect", f"no own pickup within {2.0 * HOVER_CLAIM_RANGE:g} of {ax:.1f},{ay:.1f}",
                               t0, state=lambda o: True)
                chk.mismatch = (f"nothing to collect at tick {t0}: no own pickup within "
                                f"{2.0 * HOVER_CLAIM_RANGE:g} of {ax:.1f},{ay:.1f} (collected or expired since)")
                return chk
            seen = dict(want)
            cash = [obs.me.cash]  # the cash of the frames seen (the plan frame first), newest last
            chk = MemCheck("collect", f"pickup {'/'.join(str(i) for i in want)} gone before expiry", t0)

            def _up(a: Any, b: Any) -> bool:
                return a is not None and b is not None and float(b) > float(a)

            def s_collect(o: Any) -> bool:
                if int(o.tick) <= t0:
                    return False
                now = {c.id: c for c in (o.my_board.collectables or ())}
                gone = [i for i in seen if i not in now]
                for i in seen:
                    if i in now:
                        seen[i] = now[i]
                cash.append(o.me.cash)
                del cash[:-3]
                got = [i for i in gone if float(seen[i].expires_in) > 0.25 or float(want[i].expires_in) <= 0.0]
                if not got:
                    for i in gone:  # expired: not ours to take any more
                        del seen[i]
                    return False
                p = seen[got[0]]
                c0, c1 = cash[-2] if len(cash) > 1 else None, cash[-1]
                paid = any(_up(a, b) for a, b in zip(cash, cash[1:]))
                chk.info = {"pickup_id": int(got[0]), "x": round(float(p.x), 2), "y": round(float(p.y), 2),
                            "expires_in": round(float(p.expires_in), 3), "cash_before": c0, "cash_after": c1,
                            "paid": bool(paid), "collected": len(got), "pickups": len(want)}
                return True

            chk._state = s_collect
            return chk
        if isinstance(action, WithdrawBank):
            return None
        return None

    def _moab_class(self, bloonset: str) -> bool:
        try:
            from bloonsim.match.sends import is_moab_class

            return bool(is_moab_class(self.gd, self.gd.send(bloonset).bloon))
        except Exception:  # noqa: BLE001 - unknown send: compared as a normal one
            return False


# ------------------------------------------------------------------------------------------------------------------
# the input gate and the actuator
# ------------------------------------------------------------------------------------------------------------------
class Disarmed(RuntimeError):
    """An input event after the actuator was disarmed (never reaches the backend)."""


class PanelGuardError(RuntimeError):
    """The tower-panel guard refused a click (``MemoryActionPlanner.before_click``; the click never reaches the
    backend, the action ends with ``error: PanelGuardError(...)``)."""


class InputGate:
    """The executor's backend: every event is refused once the actuator is disarmed (checked before each event,
    the stop file included), clicks on the toggle buttons flip the :class:`ToggleTracker`, and the time of every
    posted event is kept (the actuation rows' ``t_first_input``)."""

    def __init__(self, inner: Any, owner: "ScreenActuator") -> None:
        self.inner = inner
        self.owner = owner
        self.toggle_pts: dict[str, tuple[float, float]] = {}
        self.posted: list[float] = []
        self._lock = threading.Lock()

    def _gate(self) -> None:
        why = self.owner.disarm_reason()
        if why is None:
            why = self.owner.note_order_input()  # the caps count an order at its first input
        if why is not None:
            raise Disarmed(why)

    def _stamp(self, t0: float | None = None) -> None:
        """An input was posted (``t0``: when its posting started; the in-process click returns after its 50 ms hold
        and the game's acknowledgement, and acts at its mouse-down)."""
        now = self.owner.clock()
        with self._lock:
            self.posted.append(now)
        note = getattr(self.owner, "note_send_input", None)
        if note is not None:
            note(now if t0 is None else t0, now)

    def first_input(self, t0: float | None, t1: float | None) -> float | None:
        if t0 is None:
            return None
        with self._lock:
            for t in self.posted:
                if t >= t0 and (t1 is None or t <= t1 + 1e-9):
                    return t
        return None

    def move(self, x: float, y: float) -> None:
        self._gate()
        t0 = self.owner.clock()
        self.inner.move(x, y)
        self._stamp(t0)  # a Dartling's aim is a move only

    def _panel_guard(self, x: float, y: float) -> None:
        """The planner's tower-panel guard before a click (``MemoryActionPlanner.before_click``); a row when it
        fires (Escape pressed, or the click refused)."""
        guard = getattr(self.owner.planner, "before_click", None)
        if guard is None:
            return
        try:
            did = guard(x, y, self)
        except PanelGuardError as e:
            self.owner.guard_row(str(e), ok=False)
            raise
        if did:
            self.owner.guard_row(f"panel guard: {did['panel']} up before {did['key']}: Escape pressed, panel gone",
                                 ok=True)

    def click(self, x: float, y: float, button: str = "left") -> None:
        self._gate()
        self._panel_guard(x, y)
        t0 = self.owner.clock()
        self.inner.click(x, y, button)
        self._stamp(t0)
        for key, (px, py) in self.toggle_pts.items():
            if abs(px - x) < 1e-6 and abs(py - y) < 1e-6:
                self.owner.tracker.clicked(key)

    def down(self, x: float, y: float) -> None:
        self._gate()
        t0 = self.owner.clock()
        self.inner.down(x, y)
        self._stamp(t0)

    def up(self, x: float, y: float) -> None:
        self._gate()
        t0 = self.owner.clock()
        self.inner.up(x, y)
        self._stamp(t0)

    def key(self, name: str) -> None:
        self._gate()
        t0 = self.owner.clock()
        self.inner.key(name)
        self._stamp(t0)

    def sleep(self, seconds: float) -> None:
        self.inner.sleep(seconds)


@dataclass
class _Meta:
    decision: int
    tick: int
    early: bool
    t_frame_source: float | None


class ScreenActuator:
    """``loop.Actuator`` on the screen, verified by memory (module docstring).

    ``feed``: the live feed (``note_results``, ``importer``); ``executor``: an ``AsyncExecutor`` whose planner is a
    :class:`MemoryActionPlanner` (its backend is wrapped in :class:`InputGate` here). ``dry_run``: the backend must
    be a ``DryRunBackend`` (checked) and no result is noted to the feed (the actions did not happen); armed
    (``dry_run=False``) needs ``guard`` = an :class:`OfflineGuard` result that passed (else ``ValueError``).
    Caps (pros send 9 in 1.33 s, 20 % of pro player-matches exceed 20 sends in some 5 s window): an order is counted when its
    first input goes out (:class:`InputGate`; dropped / refused / pending orders never are, hovers and aims never
    count), and more than a cap's count within its window, or more than ``max_actions`` orders in all, disarm the
    actuator; the input that would exceed is refused. ``max_rate_s="pro"`` (default): :func:`pro_rate_caps`, the
    1 s and 5 s windows at the pro p99 of the most inputs of one player-match in that window x
    :data:`RATE_CAP_MARGIN` (the 1 s one at least :data:`PRO_BURST_PER_S`); a number: one window ``rate_window_s``
    of ``max_rate_s`` x ``rate_window_s`` orders (the caller's); 0 / None: none. ``max_actions="pro"`` (default): the
    pro p99 of the inputs per player-match; a number: that; 0 / None: none. A cap hit's reason names the pro figures
    it came from. ``stop_file`` appearing disarms too.
    ``synchronous``: plan and run each action on the caller's thread at submit (the lockstep replay; the executor
    is then not started and must have ``verify=False``).

    Queue rules (module docstring): ``detach_verify`` (the executor's ``async_verify``), ``verify_bounds`` (merged
    over ``screen.actuator.DEFAULT_VERIFY_BOUNDS``), ``max_order_age_s`` (None: no age drop), ``send_retry_decisions``
    (the send re-plan window, in decisions)."""

    def __init__(self, feed: Any, executor: Any, *, log_path: str | Path | None = None,
                 max_rate_s: float | str | None = "pro", max_actions: int | str | None = "pro",
                 stop_file: str | Path | None = None, dry_run: bool = True,
                 guard: GuardResult | None = None, tracker: ToggleTracker | None = None,
                 clock: Callable[[], float] | None = None, synchronous: bool = False, rate_window_s: float = 5.0,
                 echo: Callable[[str], None] | None = None, screen_hud: Callable[[], Any] | None = None,
                 detach_verify: bool = True, verify_bounds: Mapping[str, float] | None = None,
                 max_order_age_s: float | None = 3.0, send_retry_decisions: int = 10,
                 max_frame_age_s: float | None | str = "default", kill_burst: bool = True) -> None:
        inner = executor.backend
        if dry_run and not isinstance(inner, DryRunBackend):
            raise ValueError("ScreenActuator(dry_run=True) needs a DryRunBackend")
        if not dry_run and (guard is None or not guard.ok):
            raise ValueError(f"ScreenActuator: refusing to arm: {guard.reason if guard is not None else 'no guard'}")
        if synchronous and getattr(executor, "verify", False):
            raise ValueError("ScreenActuator(synchronous=True) needs an executor with verify=False (a verification "
                             "would wait for frames on the caller's own thread)")
        self.feed = feed
        self.executor = executor
        self.planner = executor.planner
        if synchronous and getattr(self.planner, "human", None) is not None:
            # the lockstep replay runs on the trace's clock and must replay identically: no sampled gaps, no jitter
            self.planner.human = None
        self.dry_run = bool(dry_run)
        self.guard = guard
        self.clock = clock or executor.clock
        if tracker is None:
            tracker = getattr(self.planner, "tracker", None)
        self.tracker = tracker if tracker is not None else ToggleTracker()
        self.events = EventLog()  # the actuator is the log's only writer (observe): each event once
        #: [send-verify] the anchored send rule: inputs noted by the gate, snapshots by :meth:`observe`
        self.send_ledger = SendLedger()
        self._ledger_tick: int | None = None
        if isinstance(self.planner, MemoryActionPlanner):
            self.planner.tracker = self.tracker
            self.planner.events = self.events
            self.planner.send_ledger = self.send_ledger
            self.planner.current_ticket = lambda: getattr(executor, "_current", None)
        self.gate = InputGate(inner, self)
        for key in _TOGGLE_KEYS:
            try:
                self.gate.toggle_pts[key] = self.planner.button_pt(f"toggle:{key}")
            except (PlanError, KeyError, AttributeError):
                pass
        executor.backend = self.gate
        if hasattr(executor, "async_verify"):  # the queue rules (screen.actuator.AsyncExecutor)
            executor.async_verify = bool(detach_verify) and not synchronous
            executor.verify_bounds = {**DEFAULT_VERIFY_BOUNDS, "SendBloons": SEND_VERIFY_BOUND_S,
                                      **dict(verify_bounds or {})}
            # lockstep: an order runs at its submit, nothing waits in a queue to go stale
            executor.max_age_s = None if synchronous else max_order_age_s
            if max_frame_age_s != "default":
                executor.max_frame_age_s = None if synchronous else max_frame_age_s
            elif synchronous:
                executor.max_frame_age_s = None
            # [t4-burst-exec] a kill order is never superseded / stale-dropped ([W8]: no slip cancels it any more)
            executor.burst_guard = KillBurstGuard() if kill_burst and not synchronous else None
        self.send_retry_decisions = int(send_retry_decisions)
        #: send set (bloonset, camo, regrow) -> {"round", "fails", "decisions", "last", "retry"} (send_refusal)
        self._send_strikes: dict[tuple, dict[str, Any]] = {}
        #: sends refused by the strike rule, by bloonset
        self.send_refused: dict[str, int] = {}
        #: orders not planned, by kind of reason: "disarmed", "send_strikes", "collect_cap", "dropped" (``refused`` = their sum)
        self.refused_reasons: dict[str, int] = {}
        self.rate_window_s = float(rate_window_s)
        pro_caps: tuple[tuple[RateCap, ...], int, str] | None = None
        if max_rate_s == "pro" or max_actions == "pro":
            pro_caps = pro_rate_caps()
        if max_rate_s == "pro":
            self.rate_caps: tuple[RateCap, ...] = pro_caps[0]
        elif max_rate_s:
            n = int(math.floor(float(max_rate_s) * self.rate_window_s + 1e-9))
            self.rate_caps = (RateCap(self.rate_window_s, n, f"{float(max_rate_s):g}/s over {self.rate_window_s:g} s "
                                                             "(set by the caller)"),)
        else:
            self.rate_caps = ()
        self.max_rate_s = max_rate_s
        if max_actions == "pro":
            self.max_actions: int | None = pro_caps[1]
            self.max_actions_why = pro_caps[2]
        else:
            self.max_actions = int(max_actions) if max_actions else None
            self.max_actions_why = "set by the caller"
        #: the first-input times of the counted orders (the caps' windows) and the seq of the last counted order
        self._order_inputs: deque[float] = deque()
        self._counted_seq: int | None = None
        self.stop_file = Path(stop_file) if stop_file else None
        self.synchronous = bool(synchronous)
        self.echo = echo
        self.screen_hud = screen_hud
        #: ``live.run``'s session id, the ``session`` field of every row when set (ACCOUNT_SAFETY §4.6)
        self.session: str | None = None
        self.disarmed: str | None = None
        self.rows: list[dict[str, Any]] = []
        self._fh: Any = None
        if log_path:
            Path(log_path).parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(log_path, "w", encoding="utf-8")
        self._lock = threading.Lock()
        self._meta: dict[int, _Meta] = {}
        self._tickets: list[ActionTicket] = []
        self._written: set[int] = set()  # the ticket seqs whose row is written
        self._src: dict[int, float] = {}
        self._last: Any = None
        self._first = True
        self._ev_cursor = 0
        self.submitted = 0
        self._counted = 0  # the orders the caps counted at their first input (``_counts``, ``note_order_input``)
        self.refused = 0
        #: actions refused at submit because the layout has a button they need pending, by kind (not capped)
        self.pending: dict[str, int] = {}
        self.notes: list[str] = []
        self.plan_errors: dict[str, int] = {}
        self.plan_error_reasons: dict[str, int] = {}
        #: game rule refusals (:class:`GameRefusal`) by RejectReason value
        self.rejected: dict[str, int] = {}
        #: CollectAt orders let through (not counted towards the caps; bounded by ``max_collect_hovers`` per pickup)
        self.collect_attempts = 0
        #: hovers per own pickup id; a CollectAt whose every pickup in reach is at the cap is refused
        self.max_collect_hovers = 3
        self._hovers: dict[int, int] = {}
        if hasattr(self.planner, "collect_hovers"):  # [e10_match11] counted by the planner as the hovers go out
            if self.planner.collect_hovers is None:
                self.planner.collect_hovers = {}
            self._hovers = self.planner.collect_hovers
        #: [e10_match11] CollectAt orders not queued because an in-flight collect covers their pickups
        #: (``AsyncExecutor.collect_cover``): no row, no result but "dropped"
        self.collect_deduped = 0

    # ---- arming ----
    def disarm(self, reason: str) -> None:
        with self._lock:
            if self.disarmed is None:
                self.disarmed = reason
                self.notes.append(f"disarmed: {reason}")
        if self.echo is not None:
            self.echo(f"actuator disarmed: {reason}")

    def disarm_reason(self) -> str | None:
        if self.disarmed is None and self.stop_file is not None and self.stop_file.exists():
            self.disarm(f"stop file {self.stop_file}")
        return self.disarmed

    def note_order_input(self) -> str | None:
        """An input is about to go out (the gate, on the executor's thread): the first input of a counted order
        (:meth:`_counts`) counts it towards the caps. A cap exceeded disarms (the reason names the cap's pro
        derivation, also on ``echo``) and is returned: that input is refused. None: go on."""
        t = getattr(self.executor, "_current", None)
        if t is None or not self._counts(t.action):
            return None
        with self._lock:
            if self._counted_seq == t.seq:
                return None
            self._counted_seq = t.seq
            self._counted += 1
            now = self.clock()
            q = self._order_inputs
            q.append(now)
            longest = max((c.window_s for c in self.rate_caps), default=0.0)
            while q and now - q[0] > longest:
                q.popleft()
            why = None
            for c in self.rate_caps:
                n = sum(1 for x in q if now - x <= c.window_s)
                if n > c.max_n:
                    why = (f"rate cap: {n} orders in {c.window_s:g} s (cap {c.max_n}: {c.why}); order {t.seq} "
                           f"{type(t.action).__name__} refused")
                    break
            if why is None and self.max_actions and self._counted > self.max_actions:
                why = (f"action cap: order {self._counted} of the match (cap {self.max_actions}: "
                       f"{self.max_actions_why})")
        if why is not None:
            self.disarm(why)
        return why

    def note_send_input(self, t0: float, t1: float) -> None:
        """[send-verify] An input started at ``t0`` and was done at ``t1`` (the gate, executor thread): while the
        current order is a send whose inputs are not done, it is that order's (:class:`SendLedger`; its last one is
        the cell's click)."""
        tk = getattr(self.executor, "_current", None)
        if tk is None or not isinstance(tk.action, SendBloons) or getattr(tk, "t_inputs_done", None) is not None:
            return
        self.send_ledger.input(int(tk.seq), str(tk.action.bloonset), float(t0), float(t1))

    def _feed_ledger(self, stamped: Any, new: Sequence[Any]) -> None:
        """[send-verify] The snapshots imported since the last frame, in order, to the ledger: each one's source time
        and our sends queued on his field (``feed.snap_log``: every imported snapshot), with our ``send_queued``
        events it first shows (an event's snapshot is its tick + 1). Without a snapshot log (a test double's feed):
        the frame itself, and an event's snapshot time extrapolated from the frame at 60 ticks/s."""
        obs = stamped.observation
        me = int(getattr(obs, "player", 0) or 0)
        tf, cf = int(obs.tick), float(stamped.t_capture_start)
        tps = 60.0 * float(getattr(self.feed, "speed", 1.0) or 1.0)
        by_tick: dict[int, list[Any]] = {}
        for e in new:
            if _ev_kind(e) == "send_queued" and e.player == me and e.side == 1 - me:
                by_tick.setdefault(int(e.tick) + 1, []).append(e)
        last = self._ledger_tick
        log = getattr(self.feed, "snap_log", None)
        snaps = [s for s in list(log or ()) if last is None or int(s[0]) > last]
        if not snaps:
            snaps = [(tf, cf, None)]
        known = {int(s[0]) for s in snaps}
        snaps += [(t, cf + (t - tf) / tps, None) for t in by_tick if t not in known]
        snaps.sort(key=lambda s: int(s[0]))
        for t, c, q in snaps:
            self.send_ledger.snapshot(float(c), by_tick.get(int(t), ()), q)
        self._ledger_tick = max(int(snaps[-1][0]), tf if last is None else max(last, tf))

    @staticmethod
    def _counts(action: Any) -> bool:
        """Whether ``action`` counts towards the caps: not a hand aim (``live.aim``: up to one per decision by
        design, and ``LiveLoop`` issues one only while the actuator is idle, so aims cannot burst; a Mortar aim the
        planner refuses clicks nothing and would otherwise trip the rate cap within a second) and not a collect
        (a pointer-only hover, no click; the sim's collect policy re-issues one for an uncollected pickup every 30
        ticks, so a hover that fails live would disarm the actuator within a few rounds: ``collect_refusal`` bounds
        it per pickup instead)."""
        return not isinstance(action, (SetAimPoint, CollectAt))

    def collect_refusal(self, action: CollectAt) -> str | None:
        """Why a CollectAt is refused (None: let through). The pickups in reach are the own pickups the plan hovers
        (within 40 of the point, nearest four) in the newest frame; a pickup id gone from that frame's
        ``my_board.collectables`` forgets its hovers. Refused when every pickup in reach has had
        ``max_collect_hovers`` hovers already: per pickup id, so a new pickup at the same spot (a new id) is let
        through at once. [e10_match11] The hovers are counted by the planner as they go out
        (``MemoryActionPlanner.collect_hovers``), not here at submit: a collect still queued is not a hover."""
        from bloonsim.engine.collectables import HOVER_CLAIM_RANGE

        obs = getattr(self._last, "observation", None)
        board = getattr(obs, "my_board", None)
        pickups = list(getattr(board, "collectables", None) or ()) if board is not None else []
        if obs is not None:
            alive = {int(c.id) for c in pickups}
            for pid in [p for p in list(self._hovers) if p not in alive]:
                self._hovers.pop(pid, None)
        ax, ay = float(action.x), float(action.y)
        near = sorted((math.hypot(c.x - ax, c.y - ay), int(c.id)) for c in pickups
                      if math.hypot(c.x - ax, c.y - ay) <= 2.0 * HOVER_CLAIM_RANGE)[:4]
        cap = int(self.max_collect_hovers)
        if near and cap > 0 and all(self._hovers.get(pid, 0) >= cap for _d, pid in near):
            return f"collect: pickup {near[0][1]} not taken after {cap} hovers"
        if not hasattr(self.planner, "collect_hovers"):  # a planner that does not count its hovers
            for _d, pid in near:
                self._hovers[pid] = self._hovers.get(pid, 0) + 1
        self.collect_attempts += 1
        return None

    # ---- loop.Actuator ----
    def submit(self, action: Any, *, decision: int, tick: int, early: bool,
               gap_s: float | None = None) -> ActionTicket | None:
        """``gap_s``: the decision's gap before this order (commit to commit; ``screen.actuator`` module docstring),
        else the action's ``gap_s`` attribute, else sampled from the pro tables."""
        now = self.clock()
        meta = _Meta(int(decision), int(tick), bool(early), self._src.get(int(tick)))
        self.submitted += 1
        why = self.disarm_reason()
        pending = getattr(self.planner, "pending_reason", None)
        pend = pending(action) if why is None and callable(pending) else None
        if pend is not None:  # nothing could be clicked: not counted towards the caps (E10: the arena's send panel)
            kind = type(action).__name__
            self.pending[kind] = self.pending.get(kind, 0) + 1
            self._write(self._row_refused(action, meta, now, f"pending: {pend}"))
            return None
        strike = self.send_refusal(action, meta.decision) if why is None and isinstance(action, SendBloons) else None
        if strike is not None:  # a broken cell does not eat the match: nothing clicked, not counted to the caps
            self._refuse("send_strikes")
            self.send_refused[action.bloonset] = self.send_refused.get(action.bloonset, 0) + 1
            self._write(self._row_refused(action, meta, now, f"refused: {strike}"))
            return None
        cover = getattr(self.executor, "collect_cover", None)
        if why is None and isinstance(action, CollectAt) and not self.synchronous and callable(cover) \
                and cover(action, self._last) is not None:
            # [e10_match11] an in-flight collect takes these pickups: a no-op (counted, nothing queued, no row)
            self.collect_deduped += 1
            return None
        hover = self.collect_refusal(action) if why is None and isinstance(action, CollectAt) else None
        if hover is not None:  # a hover that does not take: nothing moved, not counted to the caps
            self._refuse("collect_cap")
            self._write(self._row_refused(action, meta, now, f"refused: {hover}"))
            return None
        if why is not None:
            self._refuse("disarmed")
            self._write(self._row_refused(action, meta, now, f"disarmed: {why}"))
            return None
        ex = self.executor
        t_dec = meta.t_frame_source if meta.t_frame_source is not None else now
        if self.synchronous:
            if self._last is None:  # nothing to plan from (the executor would wait for a frame on the caller's clock)
                self._refuse("no_observation")
                self._write(self._row_refused(action, meta, now, "no observation to plan from"))
                return None
            t = self._new_ticket(action, meta, t_dec, gap_s)
            self._meta[t.seq] = meta
            self._tickets.append(t)
            self._note_retry(action, t)
            try:
                ex._run_ticket(t)
            except Disarmed as e:  # a cap hit (or the stop file) at an input of this order: the rest not posted
                ex._finish(t, ExecResult(action, False, f"disarmed: {e}"))
            if self._last is not None:
                self._drain(ex.observe(self._last))
            return t
        try:
            t = ex.submit(action, decision=meta.decision, t_decision=t_dec, gap_s=gap_s)
        except TypeError:  # an executor without the queue rules / the decision's gap
            t = ex.submit(action)
        with self._lock:
            self._meta[t.seq] = meta
            self._tickets.append(t)
        self._note_retry(action, t)
        return t

    def _new_ticket(self, action: Any, meta: _Meta, t_dec: float, gap_s: float | None = None) -> ActionTicket:
        ex = self.executor
        if hasattr(ex, "new_ticket"):
            try:
                return ex.new_ticket(action, decision=meta.decision, t_decision=t_dec, gap_s=gap_s)
            except TypeError:  # an executor without the decision's gap
                return ex.new_ticket(action, decision=meta.decision, t_decision=t_dec)
        ex._seq += 1
        return ActionTicket(action, ex._seq, self.clock())

    def _refuse(self, why: str) -> None:
        self.refused += 1
        self.refused_reasons[why] = self.refused_reasons.get(why, 0) + 1

    # ---- the send strike rule ----
    @staticmethod
    def _send_set(action: SendBloons) -> tuple:
        return (action.bloonset, bool(action.camo), bool(action.regrow))

    def _round(self) -> int | None:
        r = getattr(getattr(self._last, "observation", None), "round", None)
        try:
            return None if r is None else int(r)
        except (TypeError, ValueError):
            return None

    def _strike_expired(self, st: Mapping[str, Any], decision: int, rnd: int | None) -> bool:
        n = self.send_retry_decisions
        if rnd is not None and st["round"] is not None:
            if rnd != st["round"]:
                return True
            return st["fails"] < 2 and decision - st["last"] > n
        return decision - st["last"] > n

    def send_refusal(self, action: SendBloons, decision: int) -> str | None:
        """Why the send ``action`` of ``decision`` is not clicked (None: it is). Its set failed verification once:
        one re-plan within ``send_retry_decisions`` decisions, refused while that re-plan is open; failed twice in
        the round: refused until the round changes."""
        key = self._send_set(action)
        st = self._send_strikes.get(key)
        if st is None:
            return None
        rnd = self._round()
        if self._strike_expired(st, int(decision), rnd):
            del self._send_strikes[key]
            return None
        what = f"send {action.bloonset}" + (" camo" if action.camo else "") + (" regrow" if action.regrow else "")
        decs = ", ".join(str(d) for d in st["decisions"])
        retry = st.get("retry")
        if st["fails"] >= 2 or (retry is not None and retry.done.is_set() and not retry.ok):
            until = f"round {st['round'] + 1}" if st["round"] is not None else \
                f"decision {st['last'] + self.send_retry_decisions + 1}"
            return f"{what}: verification failed {max(2, st['fails'])} times (decisions {decs}), refused until {until}"
        if retry is not None and not retry.done.is_set():
            return f"{what}: its re-plan (action {retry.seq}) after the failure at decision {st['last']} is still open"
        return None

    def _note_retry(self, action: Any, t: ActionTicket) -> None:
        if isinstance(action, SendBloons):
            st = self._send_strikes.get(self._send_set(action))
            if st is not None and st.get("retry") is None:
                st["retry"] = t

    def _strike(self, t: ActionTicket, row: Mapping[str, Any]) -> None:
        """A finished send's row updates its set's strikes: a verified send clears them, a failed verification adds
        one (a new round or an expired window starts over)."""
        if not isinstance(t.action, SendBloons) or self.dry_run:
            return
        key = self._send_set(t.action)
        reason = str(row.get("reason") or "")
        if row.get("ok") or (row.get("verify_tick") is not None and not reason.startswith("verify failed")):
            self._send_strikes.pop(key, None)  # the cell works (a modifier mismatch is not a broken cell)
            return
        if not reason.startswith("verify failed"):
            return
        if SEND_QUEUE_FULL in reason:
            return  # [send-verify] the game refused it (his queue of our sends full): the cell works
        d, rnd = int(row.get("decision", -1)), self._round()
        st = self._send_strikes.get(key)
        if st is not None and self._strike_expired(st, d, rnd):
            st = None
        if st is None:
            st = {"round": rnd, "fails": 0, "decisions": [], "last": d, "retry": None}
            self._send_strikes[key] = st
        st["fails"] += 1
        st["decisions"].append(d)
        st["last"] = max(st["last"], d)
        if st.get("retry") is t:
            st["retry"] = None if st["fails"] < 2 else t

    def observe(self, stamped: Any) -> list[ActionTicket]:
        obs = stamped.observation
        tick = int(obs.tick)
        self._src[tick] = float(stamped.t_capture_start)
        if len(self._src) > 4096:
            for k in sorted(self._src)[:1024]:
                del self._src[k]
        new = self._new_events(obs)
        self.events.extend(new)
        self._feed_ledger(stamped, new)
        if self._first:
            self._first = False
            self._check_calibration(obs)
        self.disarm_reason()
        shim = MemEstimateShim(stamped, self.tracker, self.events, gd=getattr(self.planner, "gd", None),
                               screen_hud=self.screen_hud)
        try:
            st = replace(stamped, estimate=shim)
        except TypeError:
            st = _Stamped(stamped, shim)
        self._last = st
        fin = self.executor.observe(st)
        self._drain(fin)
        return fin

    def close(self) -> None:
        self.disarm("closed")
        if not self.synchronous:
            self.executor.close()
        if self._last is not None:
            self._drain(self.executor.observe(self._last))
        # every submitted order has its row: a ticket the executor never finished (its worker still busy at the
        # join timeout) is written as closed (E10 match 2: 131 submitted, 130 rows)
        left = [t for t in list(self._tickets) if t.seq in self._meta]
        for t in left:
            if t.result is None:
                t.result = ExecResult(t.action, False, f"{CLOSED_PREFIX} (unfinished at close)")
        if left:
            self._drain(left)
        with self._lock:
            if self._fh is not None:
                self._fh.close()
                self._fh = None

    def idle(self) -> bool:
        return self.synchronous or self.executor.idle()

    def poll(self) -> list[ActionTicket]:
        """No new frame: the executor is handed the newest frame it already has (each detached verification checks a
        frame once, so nothing is judged twice) and fails the verifications whose window passed on the clock; the
        finished tickets are booked and returned. For a caller that waits for one ticket's verdict while the feed is
        quiet (``tools/enact_bench.py``); the frames path (``observe``) is unchanged."""
        if self.synchronous or self._last is None:
            return []
        fin = self.executor.observe(self._last)
        self._drain(fin)
        return fin

    # ---- internals ----
    def _new_events(self, obs: Any) -> list[Any]:
        """The importer's events since the last frame (its own append-only log: exact and each once); without an
        importer, the Observation's events (built with ``since`` = the previous frame)."""
        ms = getattr(getattr(self.feed, "importer", None), "ms", None)
        evs = getattr(getattr(ms, "events", None), "events", None)
        if isinstance(evs, list):
            if self._ev_cursor > len(evs):
                self._ev_cursor = 0
            out = evs[self._ev_cursor:]
            self._ev_cursor = len(evs)
            return list(out)
        return list(obs.events or ())

    def _check_calibration(self, obs: Any) -> None:
        calib = getattr(self.planner, "calib", None)
        side = getattr(getattr(obs, "my_board", None), "map_side", None)
        if calib is None or side is None or calib.my_map_side == side:
            return
        msg = f"calibration side {calib.my_map_side!r} != our field's map side {side!r}"
        self.notes.append(msg)
        if not self.dry_run:
            self.disarm(msg)

    def _drain(self, finished: Sequence[ActionTicket]) -> None:
        results = []
        for t in finished:
            if t.seq in self._written:
                continue  # its row is written (close's sweep)
            self._written.add(t.seq)
            row = self._row(t)
            self._write(row)
            self._strike(t, row)
            if not self.dry_run and not row["plan_error"] and not row["dropped"]:
                results.append(self._result(t, row))
        if results:
            note = getattr(self.feed, "note_results", None)
            if note is not None:
                note(results)

    def _result(self, t: ActionTicket, row: dict[str, Any]) -> ActionResult:
        obs = getattr(self._last, "observation", None)
        tick = row["verify_tick"] if row["verify_tick"] is not None else int(getattr(obs, "tick", row["tick"]))
        info: dict[str, Any] = {"live": row["reason"] or "verified"}
        eff = row.get("effect") or {}
        for k in ("tower_id", "cost", "value"):
            if k in eff:
                info[k] = eff[k]
        rej = row.get("rejected")
        return ActionResult(tick=int(tick), player=int(getattr(obs, "player", 0)), seq=int(t.seq), action=t.action,
                            accepted=bool(row["ok"]), reason=RejectReason(rej) if rej else None, info=info)

    @staticmethod
    def _check_of(t: ActionTicket) -> MemCheck | None:
        res = t.result
        for s in (res.steps if res is not None else ()):
            if s.kind == "verify" and isinstance(s.check, MemCheck):
                return s.check
        return None

    def _row(self, t: ActionTicket) -> dict[str, Any]:
        meta = self._meta.pop(t.seq, None) or _Meta(-1, -1, False, None)
        res = t.result
        reason = res.reason if res is not None else "no result"
        if reason.startswith("error: PanelGuardError('panel guard: no tower panel"):
            reason = DROPPED_PREFIX + reason  # the order's own click was never sent: nothing can land later
        ok = bool(res is not None and res.ok)
        chk = self._check_of(t)
        verified = (not self.dry_run) and chk is not None and chk.passed and t.t_verified is not None
        if ok and chk is not None and chk.mismatch:
            ok, reason = False, chk.mismatch
        if not ok and chk is not None and reason.startswith("verify failed") and chk.info.get("seen_meanwhile"):
            # an effect another order's verification claimed is that order's (detached verification: the next
            # orders run inside this window), not where this click went
            seen = ([w for e, w in chk.meanwhile if not self.events.claimed_event(e)][-4:] if chk.meanwhile
                    else list(chk.info["seen_meanwhile"]))
            chk.info["seen_meanwhile"] = seen
            if seen:
                reason += f" (memory saw meanwhile: {'; '.join(seen)})"
        send_verdict = None
        if chk is not None and chk.ledger is not None and chk.key is not None:
            v = chk.ledger.verdict(chk.key)
            send_verdict = "open" if v is None else v[0]
            if not ok and reason.startswith("verify failed") and v is not None and v[0] == "not sent":
                from bloonsim.constants import SEND_QUEUE_SIZE

                q = v[1]
                reason += (f" (not sent: no wave of the set within {chk.ledger.land_s:g} s of the click; our sends "
                           f"queued on his field at the click: {'?' if q is None else q} of {SEND_QUEUE_SIZE}"
                           + (f": {SEND_QUEUE_FULL})" if q is not None and q >= SEND_QUEUE_SIZE else ")"))
        rejected = None
        if reason.startswith("plan: " + REFUSED_PREFIX):  # GameRefusal: the engine's rejection, nothing clicked
            reason = reason[len("plan: "):]
            rejected = reason[len(REFUSED_PREFIX):].split(":", 1)[0]
        plan_error = reason.startswith("plan:")
        dropped = reason.startswith(DROPPED_PREFIX)
        if dropped:
            self._refuse("dropped")
        kind = type(t.action).__name__
        if rejected is not None:
            self.rejected[rejected] = self.rejected.get(rejected, 0) + 1
        if plan_error:
            self.plan_errors[kind] = self.plan_errors.get(kind, 0) + 1
            self.plan_error_reasons[reason] = self.plan_error_reasons.get(reason, 0) + 1
        if ok and not self.dry_run and chk is None:
            reason = "no memory predicate (not verified)"
        first = self.gate.first_input(t.t_start, t.t_last_input)
        fsrc = meta.t_frame_source
        vsrc = t.t_effect_capture if verified else None
        row = {
            "seq": int(t.seq), "decision": meta.decision, "decision_id": f"t{meta.tick}", "tick": meta.tick,
            "early": meta.early, "kind": kind, "action": repr(t.action), "t_submit": _r(t.t_submit),
            "t_first_input": _r(first), "t_last_input": _r(t.t_last_input),
            "t_verified": _r(t.t_verified) if verified else None,
            "verify_tick": chk.frame_tick if verified else None, "verify_source_t": _r(vsrc),
            "ok": ok, "reason": reason, "attempts": int(res.attempts) if res is not None else 0,
            "dry_run": self.dry_run,
            "t_frame_source": _r(fsrc),
            "frame_to_input_ms": None if fsrc is None or first is None else round(1000.0 * (first - fsrc), 2),
            "frame_to_verified_ms": None if fsrc is None or vsrc is None else round(1000.0 * (vsrc - fsrc), 2),
            "plan_error": plan_error, "rejected": rejected,
            "effect": chk.effect() if (chk is not None and verified) else None,
            "dropped": dropped, "t_inputs_done": _r(getattr(t, "t_inputs_done", None)),
            "t_done": _r(getattr(t, "t_done", None)),
            "gaps": list(getattr(t, "gaps", None) or []),
        }
        if send_verdict is not None:
            row["send_verdict"] = send_verdict
        if self.echo is not None:
            self.echo(f"action {row['seq']} d{row['decision']} t{row['tick']} {row['action']}: "
                      f"{'ok' if ok else 'FAILED'}{(' (' + reason + ')') if reason else ''}")
        return row

    def _row_refused(self, action: Any, meta: _Meta, now: float, reason: str) -> dict[str, Any]:
        return {"seq": None, "decision": meta.decision, "decision_id": f"t{meta.tick}", "tick": meta.tick,
                "early": meta.early, "kind": type(action).__name__, "action": repr(action), "t_submit": _r(now),
                "t_first_input": None, "t_last_input": None, "t_verified": None, "verify_tick": None,
                "verify_source_t": None, "ok": False, "reason": reason, "attempts": 0, "dry_run": self.dry_run,
                "t_frame_source": _r(meta.t_frame_source), "frame_to_input_ms": None, "frame_to_verified_ms": None,
                "plan_error": False, "rejected": None, "effect": None, "dropped": False, "t_inputs_done": None,
                "t_done": _r(now), "gaps": []}

    def guard_row(self, reason: str, *, ok: bool) -> None:
        """A ``PanelGuard`` row (the tower-panel guard fired: Escape pressed before a HUD click, or a click
        refused), written by the input gate on the executor thread; ``tick`` = the newest frame's."""
        obs = getattr(self._last, "observation", None)
        tick = int(getattr(obs, "tick", -1)) if obs is not None else -1
        row = self._row_refused(None, _Meta(-1, tick, False, None), self.clock(), reason)
        row.update({"kind": "PanelGuard", "action": "PanelGuard()", "ok": bool(ok)})
        self._write(row)
        if self.echo is not None:
            self.echo(reason)

    def _write(self, row: dict[str, Any]) -> None:
        if self.session is not None:
            row = {"session": self.session, **row}
        with self._lock:
            self.rows.append(row)
            if self._fh is not None:
                self._fh.write(json.dumps(row, default=str) + "\n")
                self._fh.flush()

    # ---- reporting ----
    def summary(self) -> dict[str, Any]:
        rows = list(self.rows)

        def dist(xs: list[float]) -> dict[str, Any]:
            from bloonsim.live.loop import dist as _dist

            return _dist(xs)

        ver = [r for r in rows if r["verify_source_t"] is not None]
        return {
            "dry_run": self.dry_run, "submitted": self.submitted, "rows": len(rows),
            "ok": sum(1 for r in rows if r["ok"]), "failed": sum(1 for r in rows if not r["ok"]),
            "refused": self.refused, "refused_reasons": dict(self.refused_reasons),
            "send_refused": dict(self.send_refused),
            "collect_attempts": self.collect_attempts, "collect_deduped": self.collect_deduped,
            "dropped": sum(1 for r in rows if r.get("dropped")),
            "dropped_by": dict(getattr(self.executor, "dropped", {}) or {}),
            "queue": {"detached_verify": bool(getattr(self.executor, "async_verify", False)),
                      "verify_bounds": dict(getattr(self.executor, "verify_bounds", {}) or {}),
                      "max_order_age_s": getattr(self.executor, "max_age_s", None),
                      "send_retry_decisions": self.send_retry_decisions,
                      "conflict_wait_s": round(float(getattr(self.executor, "conflict_wait_s", 0.0)), 3)},
            "caps": {"windows": [{"window_s": c.window_s, "max": c.max_n, "why": c.why} for c in self.rate_caps],
                     "max_actions": self.max_actions, "max_actions_why": self.max_actions_why,
                     "counted": self._counted},
            "replanned": int(getattr(self.executor, "replanned", 0) or 0),
            "kill_burst": (None if getattr(self.executor, "burst_guard", None) is None
                           else self.executor.burst_guard.summary()),
            "pending": dict(self.pending), "plan_errors": dict(self.plan_errors),
            "plan_error_total": sum(self.plan_errors.values()), "plan_error_reasons": dict(self.plan_error_reasons),
            "rejected": dict(self.rejected), "rejected_total": sum(self.rejected.values()),
            "by_kind": _count(r["kind"] for r in rows),
            "verify_failed": sum(1 for r in rows if str(r["reason"]).startswith("verify failed")),
            "frame_to_input_ms": dist([r["frame_to_input_ms"] for r in rows if r["frame_to_input_ms"] is not None]),
            "frame_to_verified_ms": dist([r["frame_to_verified_ms"] for r in ver
                                          if r["frame_to_verified_ms"] is not None]),
            "input_to_verified_ms": dist([1000.0 * (r["verify_source_t"] - r["t_last_input"]) for r in ver
                                          if r["t_last_input"] is not None]),
            "toggles": self.tracker.toggles(), "toggle_clicks": self.tracker.clicks,
            "toggle_corrections": list(self.tracker.corrections), "disarmed": self.disarmed, "notes": list(self.notes),
            "guard": None if self.guard is None else {"ok": self.guard.ok, "reason": self.guard.reason},
        }


class _Stamped:
    """A stamped observation with another estimate (when ``dataclasses.replace`` does not apply)."""

    def __init__(self, base: Any, estimate: Any) -> None:
        self._base = base
        self.estimate = estimate

    @property
    def observation(self) -> Any:
        return self.estimate.observation

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)


def _r(v: float | None) -> float | None:
    return None if v is None else round(float(v), 6)


def _count(xs: Iterable[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


def read_actuation(path: str | Path) -> list[dict[str, Any]]:
    """The rows of an actuation log (JSON lines)."""
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


__all__ = ["ACTUATION_EXTRA", "ACTUATION_FIELDS", "AIM_BUTTON", "DEFAULT_ALLOW_MODES", "DEFAULT_MODE_FILE",
           "Disarmed", "EventLog", "GameRefusal", "GuardResult", "InputGate", "MATCHMAKING_MODE", "MemCheck",
           "MemEstimateShim", "MemoryActionPlanner", "ONLINE_CONFIRM", "OfflineGuard", "PRIVATE_NOTE", "PRIVATE_RULE",
           "PRO_BURST_PER_S", "PowerReadiness", "RATE_CAP_FALLBACK", "RATE_CAP_MARGIN", "REFUSED_PREFIX", "RateCap",
           "SEND_LAND_S", "SEND_QUEUE_FULL", "SEND_VERIFY_BOUND_S", "ScreenActuator", "SendLedger", "ToggleTracker",
           "burst_gaps", "manual_aim", "power_refusal", "pro_rate_caps", "read_actuation", "read_mode_file"]
