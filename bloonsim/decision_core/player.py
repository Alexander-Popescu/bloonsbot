"""The table core as a player (``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.8 T9): :class:`TablesPlayer`, the
``RootPlayer`` protocol (``reset`` / ``act(obs, urgent=)`` / ``bind_match`` / ``warm_up`` / ``log`` / ``transaction``
/ ``tx_cancel`` / ``rush_events`` / ``report``) deciding with :class:`~.rules.RuleCoreV2` over the status tables a
:class:`~.runner.LabRunner` keeps current, instead of ``search.root.decide``.

**What it inherits from RootPlayer** (a subclass: the code is imported, not copied): the belief over the defender
types and its update from every Observation (``RootPlayer._events``: his acts against our rush window, his rushes on
our field, the field-rush / stream caches, ``rush_events``, the decision events), banana collection, the decision
period (60 ticks, 120 from round 25) and the event trigger (``act``), the refused-placement memory
(``_placements_seen`` -> ``_bad_spots``: handed to the runner, so the ANSWER enumeration and the economy farm spot
skip them), the ability block (``_abilities_seen``), and in the harness (``own_schedule``) the scheduled issue of a
decision's rows with the in-flight cash, the send-queue and the unknown-id holds and the stall drop (``_due``).

**One decision** (:meth:`_decide`, every period or on an event): the fork base is cloned
(``match.snapshot.clone_state``: the labs keep it past this tick), the runner gets it (``LabRunner.on_state`` in
incremental mode: the ECO pair and the economy moves every time, a lab re-based only when its inputs changed;
never a wait for the forks), then

* ``background`` (live): the scheduler's thread runs continuously on the pool's lab lane (``workers="all"``,
  started with the first state); the decision reads whatever rows are current;
* not ``background`` (headless, any ``workers``): the scheduler is stepped inside the decision for at most
  ``lab_budget_s`` (default 1 s; ``LabRunner.step``), so a headless game finishes and its tables advance with the
  match clock.

The core decides from the latest ``TableSet``. A decision is **held back** (no action, the record says why) when the
ANSWER table's hold row is missing or older than ``max_staleness_ticks`` (600) — unless our lives fell within
``falling_window_ticks`` (300), then the freshest rows decide (the core's staleness limit lifted, flag
``stale_rows_lives_falling``). It is also held back while the hold row is not newer than our last enacted decision
(plus, live, the enact latency ``lab.answers.ENACT_TICKS``): rows computed before an action do not know it and would
choose it again (an upgrade bought twice); after every action both labs are re-based on the next state
(``LabRunner.invalidate``, once per action; the DefenceLab's current hold job runs to its end first, and the headless
``LabRunner.step`` finishes it past its budget, taking the overrun from the next decisions' budgets; ``report``:
``held_stale_hold``, ``abandoned_generations``). That hold-back never applies while our lives fall and lasts at most
``max_holdback_ticks`` (120) after the action; then the core decides on the rows it has (flag
``rows_predate_last_action``; the core's 600-tick label ban keeps it from choosing the same row). Live, a decision
whose transaction the loop held behind a running one, dropped before any step, or that ended in the loop's Runner
with no step sent (cancelled, failed before submit) is forgotten by its token (:meth:`TablesPlayer.not_enacted`,
called by the loop): that decision's memory only. A chosen row's actions are stamped with the decision's
token (``search.root.stamp``: the live enactor guard) and become ``Decision.transaction`` (live: :attr:`transaction`,
the loop's Runner; a P1 answer sets ``tx_cancel`` ``p1_flip``, a kill ``p3_flip`` unless our last rush is still being
sent, an R3 answer ``eco_preempt`` while the newest transaction handed to the loop is an eco-send chain in its sending
window) or, in the harness, the queue ``_due`` issues. A running queue is pre-empted by a P1 answer (``how`` ``p1`` /
``lethal``) or a kill (``p3``) — a kill never pre-empts a running rush (it is not enacted and forgotten); a queue of
eco sends only (R5) is also pre-empted by an R3 answer (F8, loss reading 2026-11-12). Harness only (issue 47): an
economy or defence decision taken while the running queue holds only a rush's sends is queued alongside them (by
tick; its due rows are issued before the rush's due sends); any other choice waits behind the running queue.
**In-flight defence rows** (enact-fix, the core's ``inflight_guard``): a defence row (kind ``answer``) whose first
action went out is a transaction: a later p1 / lethal / r3 / kill choice cancels only the other decisions' rows and is
queued behind it (``_queue_behind``: its first cash row one human gap after the in-flight row's last remaining cash
row); with the core's ``inflight_hold_cancels`` (off by default) a passing hold (``how`` ``hold``, rows that know
our last action) cancels its remaining rows; a row whose tower is gone is dropped by ``_due`` as before. Each
decision's ``CoreContext.inflight`` carries the in-flight rows' pending spend / proceeds (``_plan_cash`` at enact,
less what ran) and the (tower, path) pairs and sales they still make (``_inflight_view``). When such a row's last
action lands (``_settle``, harness) its landing tick becomes our last action: the hold-back waits for rows newer than
it. Live: the Runner's defence transaction is not flipped (the new one waits behind it).

Every decision writes one ``tables/1`` row (``decision_core.record``) to ``log_sink`` (after a ``header`` row of
schema ``tables/1``), with the extra fields ``held_back`` (None or the reason), ``hold_age_ticks``, ``lives_falling``
and ``timings`` (``on_state_s``, ``step_s``, ``decide_wall_s``, the runner's split); ``echo`` gets its line.

**Not ported from RootPlayer / root**: the root's committed-rows cut (the whole row is enacted; the next decision
re-decides), the threat pre-emption by "a rush of his on our field" (here only a failing hold, P1, pre-empts), the
unread-hold retry (a missing hold row holds back instead), the regret mixing and the root invariants (``rules``
docstring), the search budget (``Budget``: the labs' budget is ``lab_budget_s`` or the background thread). The ability
block reaches only the harness issue (``_due`` drops a blocked ability); the ANSWER enumeration does not read it.
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any, Callable, Mapping, Sequence

from bloonsim.search.player import LATE_PERIOD_TICKS, LATE_ROUND, PERIOD_TICKS, RootPlayer, _SinkLog

#: a decision is held back when the hold row is older than this (ticks), unless lives are falling
MAX_STALENESS_TICKS = 600
#: lives lost within this many ticks = lives falling (the freshest rows decide whatever their age)
FALLING_WINDOW_TICKS = 300
#: rows older than our last action hold the decision back at most this many ticks after it (never while lives fall)
MAX_HOLDBACK_TICKS = 120
#: the flag of a decision taken on rows older than our last action
PREDATE_FLAG = "rows_predate_last_action"
#: harness: an enacted decision whose actions' fate is still unknown after this many ticks is no longer tracked
RUN_KEEP_TICKS = 1800
#: the headless scheduler budget per decision (s)
LAB_BUDGET_S = 1.0
#: the decision record's top rows per table
RECORD_TOP_N = 20
#: harness: an in-flight row due at tick t is stamped on the fork base at t + this (the league harness's reaction
#: delay, ``league.game.REACTION_DELAY_TICKS``: a row issued at t is applied then)
INFLIGHT_LAG_TICKS = 9


#: item 6: the live reaction decides this often (``VulnForker``'s decision period in the line forks)
PI_PERIOD_TICKS = 6


def _is_send(a: Any) -> bool:
    """A rush's spaced step: a send, or its Bloon Boost (a Bloon-category power)."""
    n = type(a).__name__
    return n == "SendBloons" or (n == "ActivatePower" and str(getattr(a, "power", "")).startswith("BloonPower"))


class TablesPlayer(RootPlayer):
    """The table-core player (module docstring). ``workers``: the lab pool (0 = in process, N, or ``"all"``);
    ``background``: the scheduler's thread (live) instead of a stepped budget (headless); ``lab_budget_s``: that
    budget; ``max_holdback_ticks``: how long rows older than our last action hold back (not while lives fall);
    ``core``: the decision core (default ``rules.LIVE_CORE(max_staleness_ticks=, max_holdback_ticks=, seed=)``, the
    player's own seed, reset with the match; its ``inherit_on_fail`` False reaches the DefenceLab, rule R10);
    ``runner_kw``: extra ``LabRunner`` arguments (``offence_kw``, ``defence_kw``, ``rebase_ticks``, ...);
    ``executor``: a fork executor the runner uses instead of its own pool (not closed by :meth:`close`)."""

    name = "tables"

    def __init__(self, gd: Any = None, *, workers: int | str = 0, log_sink: Any = None, seed: int = 1,
                 echo: Callable[[str], None] | None = None, period_ticks: int = PERIOD_TICKS,
                 towers: Sequence[str] = (), own_schedule: bool = True, background: bool = False,
                 lab_budget_s: float = LAB_BUDGET_S, max_staleness_ticks: int = MAX_STALENESS_TICKS,
                 falling_window_ticks: int = FALLING_WINDOW_TICKS, core: Any = None,
                 runner_kw: Mapping[str, Any] | None = None, executor: Any = None,
                 record_top_n: int = RECORD_TOP_N, max_holdback_ticks: int = MAX_HOLDBACK_TICKS) -> None:
        super().__init__(gd, workers=0, log_sink=log_sink, seed=seed, echo=echo, period_ticks=period_ticks,
                         towers=towers, own_schedule=own_schedule)
        self.lab_workers: int | str = workers
        self.background = bool(background)
        self.lab_budget_s = max(0.0, float(lab_budget_s))
        self.max_staleness_ticks = int(max_staleness_ticks)
        self.falling_window_ticks = int(falling_window_ticks)
        self.max_holdback_ticks = int(max_holdback_ticks)
        if core is None:
            from bloonsim.decision_core.rules import LIVE_CORE

            core = LIVE_CORE(max_staleness_ticks=self.max_staleness_ticks, max_holdback_ticks=self.max_holdback_ticks,
                             seed=1 if seed is None else int(seed))
        self.core = core
        self.runner_kw = dict(runner_kw or {})
        self.executor = executor
        self.record_top_n = int(record_top_n)
        self.runner: Any = None
        self.final_stats: dict[str, Any] | None = None  # the runner's stats when it was closed
        self._t_reset()

    def _t_reset(self) -> None:
        self.held_back = 0
        #: decisions held for a stale (older than ``max_staleness_ticks``) or missing hold row
        self.held_stale_hold = 0
        self.records: list[dict[str, Any]] = []  # the last decisions' summaries (report)
        self.decide_wall_s: list[float] = []
        self.hold_ages: list[int] = []
        self._lives_seen: list[tuple[int, int]] = []
        self.last_record: dict[str, Any] | None = None
        #: the enacted decisions the tables do not know yet: token -> its tick (``not_enacted`` removes one)
        self._acted: dict[str, int] = {}
        #: the tick of our last enacted decision: the next decision waits for a hold row newer than it
        self._acted_tick: int | None = None
        #: the decisions forgotten because they never ran: (token, undone in the core, acted tick cleared)
        self.forgotten: list[tuple[str, bool, bool]] = []
        #: harness (own_schedule): per enacted decision's token, what became of its actions (``_settle``)
        self._runs: dict[str, dict[str, Any]] = {}
        #: harness and live: decisions part of which never ran: (token, the memory keys the core undid)
        self.partly_run: list[tuple[str, list[str]]] = []
        #: live: the actions of the last decisions handed to the loop, by token (``not_run``)
        self._live_acts: dict[str, list[Any]] = {}
        #: live: (token, the tick its last step is due, plus the enact latency) of the last rush handed to the loop: a
        #: kill before then is no flip (the Runner holds it behind the rush)
        self._live_rush: tuple[str, int] | None = None
        #: live: the transactions handed to the loop and not reported unsent, oldest first: (token, kind, how, the
        #: tick its last step is due plus the enact latency); the newest one still in its window is taken as the one
        #: the Runner runs (F8: a defence answer cancels an eco-send transaction)
        self._live_txs: list[tuple[str, str, str, int]] = []
        #: harness: decision token -> (kind, how) of the enacted decisions (what the queue's rows belong to)
        self._tx_kind: dict[str, tuple[str, str]] = {}
        #: harness, inside ``_due`` only: rows of other decisions kept when a rush send stalls
        self._stall_keep: list[Any] | None = None
        #: live (enact-fix): per answer token handed to the loop, its actions' (due tick, spend, proceeds, action)
        self._live_plan: dict[str, list[tuple[int, float, float, Any]]] = {}
        #: follow-up item 6 (reaction parity): the reaction the line forks assume (the DefenceLab's self policy, the
        #: trigger ``pi_react_rbe``) run on the real match (``_live_react``): the policy, the DefenceLab generation it
        #: was last armed from, its next decision tick, the actions it issued (tick, action)
        self._pi: Any = None
        self._pi_gen: int | None = None
        self._pi_next = 0
        self.pi_actions: list[tuple[int, str]] = []
        self._pi_logged = 0
        #: round 11 fix: the live reaction's refused actions (tick, action type, reject reason), for the log
        self.pi_refused: list[tuple[int, str, str]] = []
        self._pi_refused_logged = 0
        #: ``RuleCoreV2.live_react_priced``: the reaction decisions issued, the periods held back because the line
        #: table did not value the reaction best (``pi_priced_out``) or had no row / no table of the round for it
        #: (``pi_unpriced``); the last state noted ((state, keys); None: nothing pending) and whether this episode's
        #: unpriced reaction asked for a new decision already; ``live_react_unpriced_ticks``: the tick the unpriced
        #: episode began (None: none open) and the reactions issued unpriced after it (``pi_unpriced_issued``)
        self.pi_issued = 0
        self.pi_priced_out = 0
        self.pi_unpriced = 0
        self.pi_unpriced_issued = 0
        self._pi_state: tuple[str, tuple[str, ...]] | None = None
        self._pi_danger = False
        self._pi_unpriced_since: int | None = None
        self.pi_log: list[str] = []  # the state-change notes, for the decision log
        self._pi_log_logged = 0
        #: M8 (design §10, ``RuleCoreV2.follow_line``): the line being followed (``_start_line``), the trigger of the
        #: last decision, and the counters the log carries (``follow`` in each record)
        self._line: dict[str, Any] | None = None
        self._last_line: dict[str, Any] | None = None
        self._better_cand: tuple[str, float] | None = None  # (root|key, V) of the last "better" trigger
        #: round 6 item 3: the followed line's issued actions whose result has not come back (id -> (tick, action
        #: dict)); a decision does not issue them again; forgotten after ``follow_out_max_ticks``
        self._line_out: dict[int, tuple[int, Any]] = {}
        self._line_refused: list[Any] = []  # round 7: refusals of the followed line's actions, read every call
        self.follow_out_max_ticks = 240
        self._trigger: str | None = None
        self.follow_stats: dict[str, Any] = {"lines": 0, "steps": 0, "refused": 0, "follow_ticks": 0,
                                             "triggers": {}, "parity": [], "unread": {}}

    # ---- lifecycle ----
    def reset(self, info: Any) -> None:
        sink = self.log_sink
        self.log_sink = None  # RootPlayer.reset writes a search/1 header: ours is tables/1
        try:
            super().reset(info)
        finally:
            self.log_sink = sink
        self._t_reset()
        core_reset = getattr(self.core, "reset", None)
        if callable(core_reset):
            core_reset()  # the core's per-match state (RuleCoreV2: opening, anti-churn, power and attack memory)
        self.log = _SinkLog(sink) if sink is not None else None
        if sink is not None:
            from bloonsim.decision_core.record import SCHEMA

            try:
                sink.write({"type": "header", "schema": SCHEMA, "player": self.name,
                            "match": {"match_id": self.log_match_id, "side": getattr(info, "player", None),
                                      "map": getattr(info, "map_name", None), "seed": self.seed},
                            "labs": {"workers": self.lab_workers, "background": self.background,
                                     "lab_budget_s": self.lab_budget_s,
                                     "max_staleness_ticks": self.max_staleness_ticks}})
            except Exception as e:  # noqa: BLE001 - a log failure never stops the match
                self._note(f"log header: {type(e).__name__}: {e}")
        self._new_runner()

    def _new_runner(self) -> None:
        from bloonsim.decision_core.runner import LabRunner

        self._close_runner()
        kw: dict[str, Any] = {"incremental": True, "loadout": tuple(self.cfg.towers),
                              "p_floor": float(getattr(self.core, "p_floor", 0.02)),
                              "max_staleness_ticks": self.max_staleness_ticks}
        if self.executor is not None:
            kw["executor"] = self.executor
        else:
            kw["workers"] = self.lab_workers or None
            kw["reserve_core_workers"] = 0  # the rule core forks nothing: every worker is the labs'
        if hasattr(self.core, "rebase_on_send_min_ticks"):
            # review item 6: a core parameter like the others (the version's params["core"]); runner_kw overrides it
            kw["rebase_on_send_min_ticks"] = int(self.core.rebase_on_send_min_ticks)
        kw.update(self.runner_kw)
        if getattr(self.core, "inherit_on_fail", True) is False:
            # R10: a failing hold's readings are not inherited by the answers (the lethal picks read their own forks)
            dk = dict(kw.get("defence_kw") or {})
            dk.setdefault("inherit_on_fail", False)
            kw["defence_kw"] = dk
        rf = getattr(self.core, "_reserve_floor", None)
        if callable(rf):
            # B2: the DefenceLab's cash trigger reads the core's reserve (the floor by round; the lab raises it to the
            # cheapest passing paid answer as the core does)
            dk = dict(kw.get("defence_kw") or {})
            dk.setdefault("reserve_fn", rf)
            kw["defence_kw"] = dk
        # T2 (loss reading 2026-11-13): the DefenceLab's forks replay his observed stream (the core's fields)
        for f in ("his_stream_window_ticks", "his_stream_retry_ticks"):
            v = getattr(self.core, f, None)
            if v is not None:
                dk = dict(kw.get("defence_kw") or {})
                dk.setdefault(f, v)
                kw["defence_kw"] = dk
        self.runner = LabRunner(self.gd, **kw)
        if getattr(self.core, "swap_defence_sells", False):
            # B6: the DefenceLab makes the swap rows the core may then take (read by ``DefenceLab.refresh``)
            self.runner.defence.swap_defence_sells = True
            self.runner.defence.swap_min_x = float(getattr(self.core, "swap_min_x", 2.0))
        dl = self.runner.defence
        if getattr(self.core, "spikes_by_fork", False) and int(getattr(self.core, "spike_rows_max", 0)) > 0:
            # B3: the DefenceLab makes one Red Hot Spikes row per candidate spot (read by ``DefenceLab.refresh``)
            dl.spike_rows_max = int(self.core.spike_rows_max)
        # the spike spots' seeded jitter (B3's ANSWER rows and M1's power options)
        dl.spike_jitter_px = float(getattr(self.core, "spike_jitter_px", 0.0))
        dl.spike_seed = int(getattr(self.core, "seed", 1))
        if getattr(self.core, "lines_decide", False):
            # M1 (decision design 2026-11-13): the DefenceLab forks the line of every generated option on every root
            dl.lines_on = True
            dl.line_rows_max = int(self.core.line_rows_max)
            dl.line_horizon_rounds = int(self.core.line_horizon_rounds)
            dl.line_horizon_cap_ticks = int(self.core.line_horizon_cap_ticks)
            # the value the lab reads (its bound, pruning, the continuation's income tail) is the core's
            dl.line_value_params = self.core.value_params(self.gd, tuple(self.cfg.towers))
            dl.lines_bound_order = bool(getattr(self.core, "lines_bound_order", False))
            # M3: scenarios in the line forks (his rushes by the send model, his stream, our reaction inside)
            dl.line_scenarios = bool(getattr(self.core, "lines_scenarios", False)) and dl.lines_bound_order
            # ... from this round on (``DefenceLab.line_flags``: before it a root runs as with the scenarios off)
            dl.line_scenarios_from_round = int(getattr(self.core, "lines_scenarios_from_round", 0) or 0)
            # ... but our reaction inside the line forks from round 1 (``RuleCoreV2.line_react_before_scen``)
            dl.line_react_before_scen = bool(getattr(self.core, "line_react_before_scen", False))
            dl.threat_timing = str(getattr(self.core, "threat_timing", "equal"))
            dl.line_stream_window_ticks = int(getattr(self.core, "stream_window_ticks", 0))
            pi = getattr(self.core, "pi_react_rbe", None)
            dl.pi_react_rbe = None if pi is None else float(pi)
            dl.line_pro_templates = bool(getattr(self.core, "line_pro_templates", False))
            # M4: the ANSWER enumeration's rows are line options (no ANSWER forks of their own; R2 is off)
            dl.line_answers = bool(getattr(self.core, "answers_as_options", False)) and dl.line_scenarios
            # M5: the economy moves (eco sends, farm moves, withdrawals) are line options too
            dl.line_sends = bool(getattr(self.core, "sends_as_options", False)) and dl.line_answers
            # follow-up item 4: the offence lab's RUSH rows are line options of the root ([A-SEP])
            dl.line_rush = bool(getattr(self.core, "sends_as_lines", False)) and dl.line_sends
            dl.line_rush_staleness_ticks = int(getattr(self.core, "max_staleness_ticks", 600))
            dl.line_bound_eco_back = bool(getattr(self.core, "bound_eco_back", True))
            dl.line_inherit = bool(getattr(self.core, "line_inherit", True))
            dl.line_stage3_on = bool(getattr(self.core, "line_stage3", True))
            # the stage-3 reads on demand: the budget of rows other than wait per root, and the core's table rule
            dl.line_stage3_max = int(getattr(self.core, "line_stage3_max", 6))
            dl.line_same_depth = bool(getattr(self.core, "lines_same_depth", True))
            dl.line_rearm = bool(getattr(self.core, "line_rearm", True))
            # round 3 items 1 and 3: the rows carried across roots, the cash tolerance of their key, the bound alive
            # only for an option that adds defence where wait dies
            dl.line_carry_on = bool(getattr(self.core, "line_carry", True))
            dl.line_carry_cash_tol = float(getattr(self.core, "line_carry_cash_tol", 500.0))
            dl.line_est_save_share = float(getattr(self.core, "line_est_save_share", 0.5))
            dl.line_bound_saves = bool(getattr(self.core, "bound_saves", False))
            # round 3 item 5: the reaction (live pi and the line forks' pi) changes targeting too
            dl.line_react_target = bool(getattr(self.core, "react_targeting", False))
            # M9 (design §11): his side's policy in our line forks
            dl.line_his_policy = str(getattr(self.core, "line_his_policy", "static") or "static")
            dl.line_collect_ticks = int(getattr(self.core, "line_collect_ticks", 0) or 0)
            dl.line_his_quiet_ticks = int(getattr(self.core, "line_his_quiet_ticks", 0) or 0)
            dl.line_cont_hold_rush = bool(getattr(self.core, "line_cont_hold_rush", False))
            dl.line_his_types_top_rows = int(getattr(self.core, "line_his_types_top_rows", 0) or 0)  # round 9 item 1
            dl.line_his_type2_min = float(getattr(self.core, "line_his_type2_min", 2.0))
            # round 10 decision A: his typed part's eco test and RBE gate
            dl.line_his_typed_eco_catalogue = bool(getattr(self.core, "line_his_typed_eco_catalogue", False))
            tr = getattr(self.core, "line_his_typed_rbe", None)
            if tr is None:
                tr = getattr(self.core, "pi_react_rbe", None)
            dl.line_his_typed_rbe = None if tr is None or float(tr) <= 0.0 else float(tr)
            dl.line_his_mirror_eco_filter = bool(getattr(self.core, "line_his_mirror_eco_filter", False))
            dl.line_recourse = bool(getattr(self.core, "line_recourse", False))  # round 10 decision B
            # round 11: the one danger trigger (``opponent.danger``) for every reaction
            drbe = getattr(self.core, "react_progress_rbe", None)
            if drbe is None:
                drbe = getattr(self.core, "pi_react_rbe", None)
            dl.react_danger = ({"rbe": 60.0 if drbe is None else float(drbe),
                                "progress": float(getattr(self.core, "react_progress", 0.6)),
                                "check_ticks": int(getattr(self.core, "react_check_ticks", 30))}
                               if bool(getattr(self.core, "react_danger", False)) else None)
            mcr = getattr(self.core, "line_his_mirror_cash_rounds", None)  # round 9 item 3
            dl.line_his_mirror_cash_rounds = None if mcr is None else float(mcr)
            dl.line_eco_sends = bool(getattr(self.core, "eco_sends_all", True))
            # M7: the stored sources as options beside the generated ones; spots from the map's route per type
            dl.line_stored = bool(getattr(self.core, "stored_as_options", True))
            dl.line_route_spots = int(getattr(self.core, "route_spots", 0))
            # item 10: the offence lab forks its rush specs in the order of their bound (inside a priority tier)
            ol = self.runner.offence
            ol.bound_order = bool(getattr(self.core, "offence_bound_order", True))
            ol.value_params = dl.line_value_params
            mx = getattr(self.core, "line_answer_rows_max", None)
            dl.line_answer_rows_max = None if mx is None else int(mx)
        elif getattr(self.core, "opening_by_fork", False) and int(getattr(self.core, "opening_candidates_max", 0)) > 0:
            # B1 (pre-M1): the DefenceLab forks the opening's candidate lines on every root while R0's opening is on
            dl.opening_rows_max = int(self.core.opening_candidates_max)
            dl.opening_fork_ticks = int(getattr(self.core, "opening_fork_ticks", 2400))
            dl.opening_rounds = int(getattr(self.core, "opening_rounds", 2))
            dl.opening_open_fn = getattr(self.core, "opening_open", None)
            dl.opening_skip_fn = getattr(self.core, "_opening_skip_types", None)
            dl.opening_limit_fn = getattr(self.core, "opening_limit", None)
            dl.opening_value_rounds = float(getattr(self.core, "opening_value_rounds", 5))

    def _close_runner(self) -> None:
        r, self.runner = self.runner, None
        if r is not None:
            try:
                self.final_stats = r.stats()
                r.close()
            except Exception as e:  # noqa: BLE001 - best effort
                self._note(f"runner close: {type(e).__name__}: {e}")

    def close(self) -> None:
        """Stop the labs (the scheduler thread, the own pool) and close the log (its ``summary`` row)."""
        self._close_runner()
        if self.log is not None:
            self.log.close()

    def warm_up(self, obs: Any) -> None:
        """Before the live clock: the tables loaded and the lab pool's workers warmed on the fork base."""
        super().warm_up(obs)
        st = self._fork_state()
        if self.runner is not None and st is not None:
            self.runner.warm(st)

    # ---- the decision ----
    def _lives_falling(self, tick: int, lives: int) -> bool:
        self._lives_seen = [(t, v) for t, v in self._lives_seen if tick - t <= self.falling_window_ticks]
        falling = any(int(v) > int(lives) for _t, v in self._lives_seen)
        self._lives_seen.append((int(tick), int(lives)))
        return falling

    def _decide(self, obs: Any, *, busy: bool) -> list[Any]:
        from bloonsim.decision_core.record import line, record
        from bloonsim.match.snapshot import clone_state

        t0 = time.perf_counter()
        tick = int(obs.tick)
        if self._line_out:
            # the results themselves are read at every call (``_line_results``, round 7)
            for k in [k for k, v in self._line_out.items() if tick - int(v[0]) > self.follow_out_max_ticks]:
                self._line_out.pop(k, None)
        if self._follow_on() and self._line is not None:
            fo = self._follow(obs)  # M8: following the chosen line; None = a trigger: decide now
            if fo is not None:
                return fo
        late = int(getattr(obs, "round", 0) or 0) >= LATE_ROUND
        self._next = tick + (max(self.period_ticks, LATE_PERIOD_TICKS) if late else self.period_ticks)
        base = self._fork_state()
        if base is None:
            self._note(f"t{tick} tables: no fork base (unbound player): hold")
            return []
        if self.runner is None:
            self._new_runner()
        runner = self.runner
        me = int(getattr(obs, "player", self.index or 0))
        try:
            st = clone_state(base)
        except Exception:  # noqa: BLE001 - a stand-in state: forked as is
            st = base
        # item 7: the harness's queued rows are pending actions of the root (live, the loop's are not stamped: the
        # hold-back on rows that predate our action stays)
        pending = self._pending_on() and self.own_schedule
        if st is not base and self.own_schedule and (self._guard_on() or pending):
            self._stamp_inflight(st)  # bugs-core 3: the fork base carries the in-flight rows' purchases
        if st is not base and not self.own_schedule and self._pending_on():
            self._stamp_live_pending(st, tick)  # round 3 item 8: live, the loop's rows still due
        runner.bad_spots = tuple(sorted(self._bad_spots))
        # his waves seen on our track (RootPlayer._events: Observation.own_field_sends): the DefenceLab's stream (T2)
        runner.his_sends = tuple(self._his_sends)
        timings: dict[str, Any] = {}
        lives = int(getattr(obs.me, "lives", st.players[me].lives) or 0)
        falling = self._lives_falling(tick, lives)
        after = self._fresh_after()
        if after is not None:
            h0 = runner.latest().row("answer", "hold")
            if h0 is None or int(h0["base_tick"]) <= after:
                # rows that know our last action: both labs re-based on a state after it, once per action (a
                # re-base requested on every decision discarded the unfinished hold each time, park 2026-11-12)
                runner.invalidate(acted=int(self._acted_tick))
        try:
            runner.on_state(st, me, tick, self.belief, lives_falling=falling)
            timings["on_state_s"] = round(time.perf_counter() - t0, 4)
            if self.background:
                if not runner.running:
                    runner.start()
            elif self.lab_budget_s > 0:
                rem = self.lab_budget_s - (time.perf_counter() - t0)
                timings["step"] = runner.step(max(0.0, rem))
        except Exception as e:  # noqa: BLE001 - a failed lab step holds (logged); the match goes on
            self._note(f"t{tick} tables: labs error {type(e).__name__}: {e}")
            return []
        t1 = time.perf_counter()
        snap = runner.latest()
        hold = snap.row("answer", "hold")
        age = None if hold is None else max(0, tick - int(hold["base_tick"]))
        held: str | None = None
        d = None
        ctx = runner.context(seq=self.decisions + 1)
        ctx.bad_spots = tuple(runner.bad_spots)  # the opening's spots skip the placements the game refused
        if self._guard_on():
            ctx.inflight = self._inflight_view(tick)  # enact-fix: the in-flight defence rows' pending cash
        predate = hold is not None and after is not None and int(hold["base_tick"]) <= after
        quiet = bool(getattr(runner, "follow_quiet", False)) and self._follow_on()
        try:
            if hold is None:
                held = "no hold row"
            elif predate and not falling and not pending \
                    and tick - int(self._acted_tick or 0) < self.max_holdback_ticks:
                # strictly less: with the 60-tick cadence "<=" held the decision at +120 too and the first decision
                # after an action came at +180 (probe_core game, 2026-11-12); and the next decision is due when the
                # hold-back ends, not a whole period later (+152 seen)
                held = f"tables predate our last action (t{self._acted_tick}; hold row t{int(hold['base_tick'])})"
                self._next = min(int(self._next), int(self._acted_tick or 0) + self.max_holdback_ticks)
            elif age is not None and age > self.max_staleness_ticks and not falling and not quiet:
                held = f"hold row {age} ticks old (> {self.max_staleness_ticks})"
            else:
                core = self.core
                if age is not None and age > self.max_staleness_ticks:
                    # round 5 item 3: a quiet trigger (a round start, a better candidate) decides on the root the
                    # followed line still matches: its age is not staleness
                    core = replace(core, max_staleness_ticks=10 ** 9)
                mem = getattr(core, "mem", None)
                if mem is not None and hasattr(mem, "follow_trigger"):
                    mem.follow_trigger = self._trigger if self._follow_on() else None  # M8: "better" acts at once
                d = core.decide(snap, eco=snap.eco, belief=self.belief, obs=obs, state=st, me=me, tick=tick, ctx=ctx)
                if d is not None and core is not self.core:
                    d = replace(d, flags=tuple(d.flags) + ("stale_rows_lives_falling" if falling
                                                           else "follow_quiet_root",))
                if d is not None and predate and PREDATE_FLAG not in d.flags:
                    d = replace(d, flags=tuple(d.flags) + (PREDATE_FLAG,))
                if d is None:
                    held = "the core had nothing to decide on (no hold row it reads)"
        except Exception as e:  # noqa: BLE001 - a failed decision holds (logged); the match goes on
            self._note(f"t{tick} tables: core error {type(e).__name__}: {e}")
            d, held = None, f"core error {type(e).__name__}"
        t2 = time.perf_counter()
        timings.update(lab=dict(runner.timings), core_s=round(t2 - t1, 4), decide_wall_s=round(t2 - t0, 4))
        self.decide_wall_s.append(t2 - t0)
        if age is not None:
            self.hold_ages.append(int(age))
        if d is not None:
            self.decisions += 1
            self.last_decision = d
        else:
            self.held_back += 1
            if held is not None and (held.startswith(("no hold row", "the core had nothing")) or "ticks old" in held):
                self.held_stale_hold += 1  # held for a stale or missing hold row
        self._log(d, snap, st, me, tick, ctx, timings, held=held, age=age, falling=falling, record_fn=record,
                  line_fn=line)
        if hold is not None and after is not None and int(hold["base_tick"]) > after:
            self._acted.clear()  # the tables know the last action (and every earlier one) now
            self._acted_tick = None
        if d is not None and d.kind == "hold" and d.how == "hold" and self.own_schedule and self._guard_on() \
                and bool(getattr(self.core, "inflight_hold_cancels", False)) \
                and bool((d.p1 or {}).get("hold_passes")) and PREDATE_FLAG not in tuple(d.flags or ()):
            # enact-fix: a passing hold is the one later choice that cancels an in-flight defence row's remaining rows
            prot = self._protected_tokens()
            if prot:
                from bloonsim.search.root import token_of

                gone = [a for _t, a in self._queue if str(token_of(a)) in prot]
                self._queue = [(t, a) for t, a in self._queue if str(token_of(a)) not in prot]
                if not self._queue:
                    self._running = None
                self._note(f"t{tick} tx: the hold passes: in-flight {sorted(prot)} cancelled ({len(gone)} rows)")
                self._dropped(gone, "the hold passes: in-flight row cancelled")
        if self._follow_on() and d is not None:
            try:
                self._start_line(d, snap, tick, st, me, int(getattr(obs, "round", 0) or 0))  # M8: followed from here
            except Exception as e:  # noqa: BLE001 - no line: the next decision comes at the period (noted)
                self._line = None
                self._note(f"t{tick} follow start: {type(e).__name__}: {e}")
            self._better_cand = None
            if self.runner is not None:
                self.runner.follow_quiet = self._line is not None  # round 5 item 3: no re-base while it matches
        if d is None or d.kind == "hold" or not d.actions:
            return []
        if self._follow_on() and self._line_out:
            # round 6 item 3: an action the followed line issued whose result has not come back is not issued again
            # by the decision a trigger made (a resumed line keeps its step index; this is the decision's side)
            from bloonsim.lab.answers import action_to_dict

            out_d = [x[1] for x in self._line_out.values() if tick - int(x[0]) <= self.follow_out_max_ticks]
            keep, drop = [], []
            for oa in d.actions:
                try:
                    ad = action_to_dict(oa[1])
                except Exception:  # noqa: BLE001 - not plain data: kept
                    ad = None
                if ad is not None and ad in out_d:
                    out_d.remove(ad)
                    drop.append(oa[1])
                else:
                    keep.append(oa)
            if drop:
                self.follow_stats["not_twice"] = int(self.follow_stats.get("not_twice", 0)) + len(drop)
                self._note(f"t{tick} follow: {len(drop)} action(s) of the decision already issued by the line, "
                           f"not issued again")
                if not keep:
                    return []
                d = replace(d, actions=tuple(keep))
        out = self._enact(d, obs, snap, tick, busy=busy)
        if self.transaction is not None:  # enacted (queued or handed to the loop): the next rows must know it
            self._acted[str(d.token)] = tick
            self._acted_tick = tick
            runner.invalidate(acted=tick)
        return out

    # ---- M8 (design §10): the chosen line is followed ----
    def _follow_on(self) -> bool:
        """``RuleCoreV2.follow_line`` with the line block on (``lines_decide``)."""
        return bool(getattr(self.core, "follow_line", False)) and bool(getattr(self.core, "lines_decide", False))

    def _start_line(self, d: Any, snap: Any, tick: int, st: Any, me: int, rnd: int = 0) -> None:
        """M8: the line the decision ``d`` chose (``p1.lines.chosen``: an option, wait, a send, a saved-for line) is
        followed from here: the fork row's accepted policy actions (``row["follow"]``, tick order) less the ones the
        decision enacts now, with the fork's lives (first leak, lives lost), its end tick, his sends known at the
        start, the round, our towers (a fork-placed tower's id is bound to the live one in placement order). No line
        when the decision chose none (a reading hold, a rule's decision)."""
        from bloonsim.decision_core.his_sends import his_sends
        from bloonsim.lab.answers import action_from_dict, action_to_dict

        self._line = None
        ln = (getattr(d, "p1", None) or {}).get("lines") or {}
        key, root = ln.get("chosen"), ln.get("root")
        rd = ln.get("reading") or {}
        if key is None and rd and rd.get("deadline") is None:
            # a reading hold (the root not read, no deadline) follows wait's line while the background reader reads
            # the rest (design §10 item 4); the reader's "better" is the trigger that acts on it
            from bloonsim.decision_core.options import WAIT_KEY

            key = WAIT_KEY
        if key is None or root is None:
            return
        row = next((r for r in getattr(snap, "answer", ()) or () if r.get("kind") == "line" and r.get("key") == key
                    and int(r.get("base_tick", -1)) == int(root)), None)
        if row is None or row.get("refused"):
            return
        last = self._last_line
        if last is not None and last["key"] == str(key) and int(last["root"]) == int(root) and not d.actions:
            # round 5 item 3: the same line of the same root chosen again (a round start or a candidate below the
            # margin): it goes on from where it was, its steps not issued twice
            last.update(last_tick=int(tick), round=int(rnd), next_read=int(tick))
            if self._better_cand is not None:
                # round 6: the core did not take the reader's candidate: it is not a trigger again on this root
                # unless its value moves by the margin (else a "better" every period on a stale root, r6a r11)
                last.setdefault("declined", {})[self._better_cand[0]] = float(self._better_cand[1])
            self._line = last
            self.follow_stats["resumed"] = int(self.follow_stats.get("resumed", 0)) + 1
            return
        steps = []
        fol = row.get("follow")
        if fol is None and row.get("first_action") is not None:
            fol = [[int(root), row["first_action"], float(row.get("cash_root") or 0.0)]]  # an inherited row
        done = [action_to_dict(a) for _o, a in (getattr(d, "actions", ()) or ())]
        for t, ad, cash in fol or ():
            if ad in done:
                done.remove(ad)  # the decision enacts it now
                continue
            try:
                steps.append({"tick": int(t), "action": action_from_dict(ad), "cash": float(cash), "tries": 0})
            except Exception:  # noqa: BLE001 - an action the core cannot rebuild: the line ends before it
                break
        try:
            hs = his_sends(st, me, self.gd)
        except Exception:  # noqa: BLE001 - a stand-in state
            hs = None
        lives0 = int(st.players[me].lives)
        self._line = {"key": str(key), "root": int(root), "start": int(tick), "last_tick": int(tick), "steps": steps,
                      "i": 0, "lives0": lives0, "lives_root": int(row.get("lives_root") or lives0),
                      "leak_tick": row.get("leak_tick"), "fork_lost": int(row.get("lives_lost") or 0),
                      "end_tick": int(row.get("end_tick") or tick), "round": int(rnd),
                      "his_sends": hs, "root_tids": {int(i) for i in st.sides[me].towers},
                      "fork_new": [], "V": row.get("V"), "token": f"line:{key}@{int(tick)}", "next_read": int(tick),
                      # round 5 items 4-5: the fork's own track (tick, cash, lives, income), his powers and board
                      "track": [tuple(x) for x in (row.get("track") or ())],
                      "rush": bool(row.get("send")) or any(type(s["action"]).__name__ == "SendBloons" for s in steps),
                      "his": self._his_sig(st, me)}
        self.follow_stats["lines"] += 1

    def _end_line(self, why: str, tick: int, lives: int) -> None:
        """M8: the followed line stops on a trigger: its kind counted, and the stretch's parity (the lives the fork
        lost by the trigger against the lives lost live) kept for the log."""
        L = self._line
        self._line = None
        self._last_line = L
        self._trigger = why
        tr = self.follow_stats["triggers"]
        tr[why] = tr.get(why, 0) + 1
        rn = self.runner
        if rn is not None:
            # round 5 item 3: a round start or a better candidate keeps the reading (no re-base); any other trigger
            # means the live position left the fork (or the line ended): the labs re-base on the next state
            quiet = why in ("round", "better")
            rn.follow_quiet = quiet
            if not quiet:
                rn.invalidate(("defence",))
        if L is None:
            return
        lt = L.get("leak_tick")
        pred = 0 if lt is None or int(tick) < int(lt) else int(L["fork_lost"])
        par = self.follow_stats["parity"]
        par.append([int(L["start"]), int(tick), why, pred, max(0, int(L["lives0"]) - int(lives))])
        del par[:-300]
        self._parity_point(L, why, tick)
        try:  # round 5 item 3: the reader's unread count on its root when the trigger fired
            meta = dict((getattr(rn.latest(), "meta", None) or {}).get("lines") or {}) if rn is not None else {}
            ut = self.follow_stats.setdefault("unread_at_trigger", [])
            ut.append([why, int(meta.get("unread") or 0), int(meta.get("options") or 0)])
            del ut[:-400]
        except Exception:  # noqa: BLE001 - for the log only
            pass

    def _track_at(self, L: Mapping[str, Any], tick: int) -> tuple | None:
        """Round 5: the followed fork's cash / lives / income at ``tick``: its track's last change point at or before
        it (the track is a step function), None before its first point or past the fork's end."""
        tr = L.get("track") or ()
        if not tr or int(tick) < int(tr[0][0]) or int(tick) > int(L.get("end_tick") or tick):
            return None
        best = None
        for p in tr:
            if int(p[0]) > int(tick):
                break
            best = p
        return best

    def _parity_point(self, L: Mapping[str, Any], why: str, tick: int) -> None:
        """Round 5 item 5: at a trigger or the line's end, the fork's cash / lives / income at the last track point
        at or before ``tick`` against the live position now (the gap in ticks kept)."""
        st = self._fork_state()
        if st is None:
            return
        me = int(self.index or 0)
        pts = [p for p in L.get("track") or () if int(p[0]) <= int(tick)]
        if not pts:
            return
        p = pts[-1]
        pl = st.players[me]
        pp = self.follow_stats.setdefault("parity_pts", [])
        # round 6 item 2: the last field counts our line's purchases in flight at the point (issued, not landed) or
        # due (a remaining step at or before this tick): the fork paid them at their tick, the live game not yet
        inflight = sum(1 for v in self._line_out.values() if int(tick) - int(v[0]) <= self.follow_out_max_ticks) \
            + sum(1 for s in L.get("steps") or () if int(s.get("tick", tick + 1)) <= int(tick))
        inf = self._inflight_view(int(tick))  # a decision's defence rows in flight: their net pending spend
        net = float(inf["spend"]) - float(inf["proceeds"]) if inf else 0.0
        inflight += len(inf["tokens"]) if inf else 0
        pp.append([why, int(tick) - int(p[0]), round(float(p[1]), 1), round(float(pl.cash), 1), int(p[2]),
                   int(pl.lives), round(float(p[3]), 2), round(float(pl.income), 2), int(inflight), round(net, 1)])
        del pp[:-400]

    def _his_sig(self, st: Any, me: int) -> dict[str, Any] | None:
        """Round 5 item 4: his side as the follow triggers read it: his defence (non-eco towers: type, tiers, spot),
        his eco tower count, his power uses."""
        try:
            from bloonsim.economy.sells import ECO_TOWERS
            from bloonsim.lab.answers import board_signature

            him = 1 - int(me)
            rows = board_signature(st, him)
            dfc = tuple(sorted(repr(r[:5]) for r in rows if str(r[0]) not in ECO_TOWERS))
            farms = sum(1 for r in rows if str(r[0]) in ECO_TOWERS)
            uses = sum(int(getattr(t, "uses", 0) or 0) for t in (getattr(st.players[him], "powers", None) or ()))
            return {"def": dfc, "farms": farms, "uses": uses}
        except Exception:  # noqa: BLE001 - a stand-in state: no his-side trigger
            return None

    def _map_ids(self, a: Any, st: Any, me: int) -> Any:
        """M8: a fork action naming a tower the fork placed (an id not on our board when the line started) names the
        live tower of the same placement order instead; None while that tower is not on the live board yet."""
        tid = getattr(a, "tower_id", None)
        L = self._line
        if tid is None or L is None or int(tid) in L["root_tids"]:
            return a
        fn = L["fork_new"]
        if int(tid) not in fn:
            fn.append(int(tid))
            fn.sort()
        live_new = sorted(int(i) for i in st.sides[me].towers if int(i) not in L["root_tids"])
        k = fn.index(int(tid))
        if k >= len(live_new):
            return None
        return replace(a, tower_id=int(live_new[k]))

    def _follow(self, obs: Any) -> list[Any] | None:
        """M8: one call while a line is followed: the triggers (design §10 items 1-5; None = a trigger fired, logged
        by kind: decide now), else the line's due steps (no decision, no forks for them) and, every period, the
        background reader (a counted lab step on the same root, the unread count kept per root; a line read better
        than the followed one by the act margin is a trigger)."""
        from bloonsim.decision_core import value as VAL
        from bloonsim.decision_core.his_sends import his_sends
        from bloonsim.lab.defence import _sends_hold
        from bloonsim.search.root import stamp, token_of

        L = self._line
        tick = int(obs.tick)
        me = int(getattr(obs, "player", self.index or 0))
        st = self._fork_state()
        lives = int(getattr(obs.me, "lives", 0) or 0)
        self.follow_stats["follow_ticks"] += max(0, tick - int(L["last_tick"]))
        L["last_tick"] = tick
        c = self.core
        tol_t = int(getattr(c, "follow_tick_tol", 120))
        # our step refused (results of the line's own actions, gathered at every call by ``_line_results``)
        refused, self._line_refused = list(self._line_refused), []
        for res in refused:
            a = getattr(res, "action", None)
            if a is None or token_of(a) != L["token"] or bool(getattr(res, "accepted", True)):
                continue
            why = str(getattr(getattr(res, "reason", None), "value", getattr(res, "reason", "")))
            self.follow_stats["refused"] += 1
            # round 7 item 4: the step this action came from (not the last one issued: several go out on one call),
            # and whether this was its first issue (counted by reason)
            s = (L.get("issued") or {}).pop(id(a), None) or L.get("last_step")
            first = s is not None and not s.get("retry")
            fk = "refused_first" if first else "refused_retry"
            self.follow_stats.setdefault(fk, {})[why] = int(self.follow_stats.get(fk, {}).get(why, 0)) + 1
            rl = self.follow_stats.setdefault("refused_log", [])
            if len(rl) < 60:
                rl.append([int(tick), type(a).__name__, why, bool(first)])
            if why in ("insufficient_cash", "power_not_ready", "power_locked", "ability_not_ready") and s is not None:
                if tick <= int(s["tick"]) + tol_t:
                    L["steps"].insert(L["i"], dict(s, retry=True))  # the same step again at the next call
                    continue
                self._end_line("late", tick, lives)
                return None
            self._end_line("refused", tick, lives)
            return None
        lt = L.get("leak_tick")
        allowed = 0 if lt is None or tick < int(lt) else int(L["fork_lost"])
        tp = self._track_at(L, tick)
        if tp is not None:
            allowed = max(0, int(L["lives0"]) - int(tp[2]))  # round 5: the fork's own lives at this tick
        if int(L["lives0"]) - lives > allowed:
            self._end_line("life", tick, lives)
            return None
        # round 5 item 4: our cash against the fork's at the same tick, along the whole line
        # (not within follow_tick_tol of a step's tick: the fork pays at its tick, the live game when it applies)
        near_step = tick < int(L["start"]) + tol_t or any(int(s["tick"]) - 6 <= tick < int(s["tick"]) + tol_t
                                                          for s in L["steps"])
        # round 6 item 2: nor while a step the line issued has not landed (the fork paid at its tick, the live game
        # pays when the action applies: the gap is our own purchase in flight, not a forecast error)
        near_step = near_step or any(tick - int(v[0]) <= tol_t for v in self._line_out.values())
        # round 6 item 2: nor while a decision's defence rows are in flight (the fork base stamps them at their due
        # tick, the live game pays when each lands; subtracting their pending spend over-corrects before the due tick)
        near_step = near_step or self._inflight_view(tick) is not None
        if tp is not None and not near_step:
            self.follow_stats["cash_checks"] = int(self.follow_stats.get("cash_checks", 0)) + 1
            if abs(float(getattr(obs.me, "cash", 0.0) or 0.0) - float(tp[1])) > float(
                    getattr(self.core, "follow_cash_tol", 500.0)):
                self._end_line("cash", tick, lives)
                return None
        # round 5 item 4: his power used, his defence changed under our followed send, his farm count changed
        hs0, hs1 = L.get("his"), self._his_sig(st, me)
        if hs0 is not None and hs1 is not None:
            if hs1["uses"] != hs0["uses"]:
                self._end_line("his_power", tick, lives)
                return None
            if hs1["farms"] != hs0["farms"] or (L.get("rush") and hs1["def"] != hs0["def"]):
                self._end_line("his_build", tick, lives)
                return None
        try:
            hs = his_sends(st, me, self.gd)
            if L["his_sends"] is not None and hs is not None and not _sends_hold(L["his_sends"], hs):
                self._end_line("his_send", tick, lives)
                return None
        except Exception:  # noqa: BLE001 - a stand-in state: no send check
            pass
        if int(getattr(obs, "round", 0) or 0) != int(L["round"]):
            self._end_line("round", tick, lives)
            return None
        if tick >= int(L["end_tick"]):
            self._end_line("end", tick, lives)
            return None
        # the background reader: the lab keeps reading the same root (no re-base) every period
        if tick >= int(L["next_read"]) and self.runner is not None:
            L["next_read"] = tick + int(self.period_ticks)
            try:
                # the followed position: the labs see the state as the line moves it (incremental: a re-base only
                # when its inputs changed, the rows that still hold carried), so the root a trigger decides on is
                # read already (without it the hold row aged past max_staleness while following: 24 decisions held
                # back for a stale hold row in the first follow-wait smoke)
                from bloonsim.match.snapshot import clone_state

                try:
                    st2 = clone_state(st)
                except Exception:  # noqa: BLE001 - a stand-in state: as is
                    st2 = st
                if st2 is not st and self.own_schedule and (self._guard_on() or self._pending_on()):
                    self._stamp_inflight(st2)
                self.runner.on_state(st2, me, tick, self.belief, lives_falling=self._lives_falling(tick, lives))
                if not self.background:  # live: the labs' own thread reads (``LabRunner.start``)
                    self.runner.step(max(0.0, float(self.lab_budget_s)))
                snap = self.runner.latest()
                meta = dict((getattr(snap, "meta", None) or {}).get("lines") or {})
                root = int(meta.get("base_tick", L["root"]))
                un = self.follow_stats["unread"]
                un.setdefault(str(root), []).append(int(meta.get("unread") or 0))
                if len(un) > 400:
                    un.pop(next(iter(un)))
                rows = [r for r in getattr(snap, "answer", ()) or () if r.get("kind") == "line"
                        and int(r.get("base_tick", -1)) == root and r.get("V") is not None
                        and not r.get("refused")]
                from bloonsim.decision_core.options import WAIT_KEY
                from bloonsim.lab.answers import action_to_dict

                cur, key_now = None, None
                if root == int(L["root"]):
                    key_now = L["key"]
                    cur = next((float(r["V"]) for r in rows if r.get("key") == key_now), None)
                else:
                    # round 5 item 2 (like with like): on a later root the followed line is that root's wait only
                    # when wait's fork plays the line's remaining steps (its first ones, the same actions)
                    w = next((r for r in rows if r.get("key") == WAIT_KEY), None)
                    rest = [action_to_dict(s["action"]) for s in L["steps"][L["i"]:L["i"] + 3]]
                    wf = [x[1] for x in (w or {}).get("follow") or ()][:len(rest)] if w is not None else None
                    if w is not None and wf == rest and (rest or not (w.get("follow") or ())):
                        key_now, cur = WAIT_KEY, float(w["V"])
                best = max(rows, key=lambda r: float(r["V"]), default=None)
                rnd = int(getattr(obs, "round", 0) or 1)
                margin = float(VAL.by_round(getattr(c, "act_margin_by_round", ((1, 0.0),)), rnd, 0.0) or 0.0)
                if margin <= 0.0:
                    margin = float(getattr(c, "follow_act_margin", 0.0))
                cand = None if best is None else f"{root}|{best.get('key')}"
                dec_v = (L.get("declined") or {}).get(cand)
                if dec_v is not None and best is not None and float(best["V"]) <= float(dec_v) + margin:
                    best = None  # declined by the core on this root, its value not moved by the margin since
                if cur is not None and best is not None and best.get("key") != key_now \
                        and float(best["V"]) > cur + margin + 1e-9:
                    # round 5 item 2: a switch waits for the reader to finish the root unless a real deadline is on
                    # (a leak of wait's before the read deadline, his rush on our field, our lives falling, the hold
                    # row's P(death) above read_hold_pdeath; that last one, like the core's, not before the scenario
                    # round: off while lines_decide and lines_scenarios are on and the round is below
                    # lines_scenarios_from_round)
                    n_un = int(meta.get("unread") or 0)
                    dl = None
                    if n_un > 0:
                        w = next((r for r in rows if r.get("key") == WAIT_KEY), None) or {}
                        try:
                            dl = c._read_deadline(w, st, me, self.gd, tick, self._lives_falling(tick, lives))
                        except Exception:  # noqa: BLE001 - no deadline read
                            dl = None
                        hold = snap.row("answer", "hold")
                        hpd = float((hold or {}).get("p_death_expected") or 0.0)
                        thr = getattr(c, "read_hold_pdeath", None)
                        scen_round_off = bool(getattr(c, "lines_decide", False)
                                              and getattr(c, "lines_scenarios", False)) \
                            and rnd < int(getattr(c, "lines_scenarios_from_round", 0) or 0)
                        if dl is None and thr is not None and not scen_round_off and hpd > float(thr) + 1e-12:
                            dl = f"hold_p_death{hpd:.3f}"
                    if n_un == 0 or dl is not None:
                        self.follow_stats.setdefault("better_at", []).append([int(tick), n_un, dl])
                        self._better_cand = (str(cand), float(best["V"]))
                        self._end_line("better", tick, lives)
                        return None
                    self.follow_stats["better_waits"] = int(self.follow_stats.get("better_waits", 0)) + 1
            except Exception as e:  # noqa: BLE001 - a failed read never stops following (noted)
                self._note(f"t{tick} follow read: {type(e).__name__}: {e}")
        # the due steps
        out: list[Any] = []
        cash = float(getattr(obs.me, "cash", 0.0) or 0.0)
        tol_c = float(getattr(c, "follow_cash_tol", 500.0))
        # round 7 item 4: a purchase goes out only when the cash covers it (less the line's purchases in flight and
        # the ones this call issues before it): the fork paid each at its own tick, the live cash may sit below the
        # fork's (within the tolerance); an unaffordable step waits (no first issue refused for cash) and is late
        # past ``follow_tick_tol``. A sale in this call frees cash only when it lands: the steps after it go out
        # (the engine applies them in order on the same tick)
        avail = cash
        for v in list(self._line_out.values()):
            if len(v) > 2 and tick - int(v[0]) <= self.follow_out_max_ticks:
                try:
                    avail -= float(self._step_cost(v[2]))
                except Exception:  # noqa: BLE001 - not priced: not counted
                    pass
        sold_here = False
        while L["i"] < len(L["steps"]) and int(L["steps"][L["i"]]["tick"]) <= tick:
            s = L["steps"][L["i"]]
            if abs(cash - float(s["cash"])) > tol_c and not out:
                self._end_line("cash", tick, lives)
                return None
            a = self._map_ids(s["action"], st, me)
            if a is None:  # its tower (placed by this line) is not on the board yet
                if tick > int(s["tick"]) + tol_t:
                    self._end_line("late", tick, lives)
                    return None
                break
            nm = type(a).__name__
            if nm == "ActivatePower" and self._power_waits(st, me, a):
                # round 7 item 4: a power under the global power lock (another power just used: our live reaction's)
                # or its cooldown waits (no first issue refused "power_locked" / "power_not_ready")
                self.follow_stats["power_waits"] = int(self.follow_stats.get("power_waits", 0)) + 1
                if tick > int(s["tick"]) + tol_t:
                    self._end_line("late", tick, lives)
                    return None
                break
            if nm == "SellTower":
                sold_here = True
            elif not sold_here:
                try:
                    cost = float(self._step_cost(a, tuple(out)))
                except Exception:  # noqa: BLE001 - not priced: issued as before
                    cost = 0.0
                if cost > avail + 1e-6:
                    self.follow_stats["cash_waits"] = int(self.follow_stats.get("cash_waits", 0)) + 1
                    if tick > int(s["tick"]) + tol_t:
                        self._end_line("late", tick, lives)
                        return None
                    break  # waits for the cash (the next call tries again)
                avail -= cost
            a = replace(a)  # a fresh object per issue (the token is by identity)
            stamp([a], L["token"])
            out.append(a)
            try:
                from bloonsim.lab.answers import action_to_dict

                self._line_out[id(a)] = (int(tick), action_to_dict(a), a)  # round 6 item 3: until its result
            except Exception:  # noqa: BLE001 - not plain data: not tracked
                pass
            L.setdefault("issued", {})[id(a)] = s  # round 7 item 4: a refusal finds its own step
            L["last_step"] = s
            L["i"] += 1
            self.follow_stats["steps"] += 1
        nxt = [int(L["steps"][L["i"]]["tick"])] if L["i"] < len(L["steps"]) else []
        self._next = min([int(tick) + int(self.period_ticks), int(L["end_tick"])] + nxt)
        return out

    def _fresh_after(self) -> int | None:
        """The tick a hold row must be newer than to be read (our last action plus, live, the enact latency the
        game takes to show it); None: no action waits to be seen."""
        if self._acted_tick is None:
            return None
        lag = 0
        if not self.own_schedule:
            from bloonsim.lab.answers import ENACT_TICKS

            lag = int(ENACT_TICKS)
        return int(self._acted_tick) + lag

    def not_enacted(self, token: str | None) -> bool:
        """Live (``live.loop.LiveLoop``): the decision whose token is ``token`` (``Decision.token``, the stamp on its
        actions and its transaction's ``token``) never ran: its transaction was held behind a running one, dropped
        before any step, or ended in the loop's Runner with no step sent (cancelled, failed before submit). The core
        forgets that decision only (``core.drop(token)``: its anti-churn label, touched / targeted towers, power /
        attack ticks, its last-action tick), and the next decision does not wait for rows that know it (the other
        enacted decisions still wait). None or an unknown token: nothing. True when the core undid a record."""
        if not token:
            return False
        tok = str(token)
        if self._live_rush is not None and self._live_rush[0] == tok:
            self._live_rush = None  # that rush never ran
        self._live_txs = [x for x in self._live_txs if x[0] != tok]
        drop = getattr(self.core, "drop", None)
        undone = bool(drop(tok)) if callable(drop) else False
        cleared = self._acted.pop(tok, None) is not None
        if cleared:
            self._acted_tick = max(self._acted.values(), default=None)
        self.forgotten.append((tok, undone, cleared))
        del self.forgotten[:-1000]
        return undone

    def not_run(self, token: str | None, actions: Sequence[Any]) -> list[str]:
        """Live (``live.loop.LiveLoop``): decision ``token``'s transaction ended with only part sent; ``actions``
        never went out. The core undoes the memory only those steps carried (``core.not_run``: the label ban, the
        touched / targeted marks of towers no sent step touched, the power tick); the last-action tick stays.
        Returns the memory keys undone."""
        if not token:
            return []
        if self._live_rush is not None and self._live_rush[0] == str(token):
            self._live_rush = None  # that rush stopped part way: nothing of it is still being sent
        self._live_txs = [x for x in self._live_txs if x[0] != str(token)]  # it ended
        fn = getattr(self.core, "not_run", None)
        if not callable(fn):
            return []
        keys = list(fn(str(token), list(actions), list(self._live_acts.get(str(token), ()))))
        self.partly_run.append((str(token), keys))
        del self.partly_run[:-1000]
        return keys

    def _enact(self, d: Any, obs: Any, snap: Any, tick: int, *, busy: bool) -> list[Any]:
        from bloonsim.search.root import stamp

        acts = tuple(d.actions)
        stamp([a for _o, a in acts], d.token)
        urgent = d.how in ("p1", "lethal")
        kill = str(d.how).startswith("p3") and d.kind == "rush" and bool((d.p3 or {}).get("kills"))
        # F8: a defence answer of any rule (R2 / its emergency: p1 / lethal; R3: r3) pre-empts a running queue of eco
        # sends (an R3 row chosen 4 times over 72 ticks landed 110 ticks late behind an eco chain, loss reading
        # 2026-11-12); it never pre-empts a running rush or defence transaction (p1 / lethal keep their own flip)
        # coordinator 2026-11-13 (11): a line's defence step (L, how "line") pre-empts a running eco queue as p1 does
        defence = d.kind == "answer" and d.how in ("p1", "lethal", "r3", "line")
        if not self.own_schedule:  # live: the loop's Runner holds it behind a running one, or cancels on a flip
            from bloonsim.lab.answers import ENACT_TICKS

            if d.kind == "rush":
                self._rush_tick = self._rush_first_spawn(d, snap, tick)
            self.transaction = d.transaction(obs)
            self._live_acts[str(d.token)] = [a for _o, a in acts]  # for a partly sent transaction (not_run)
            while len(self._live_acts) > 256:
                self._live_acts.pop(next(iter(self._live_acts)))
            live_rush = self._live_rush is not None and int(tick) <= int(self._live_rush[1])
            last = max((int(o) for o, _a in acts), default=0)
            if d.kind == "answer" or self._pending_on():
                # round 3 item 8: with pending_in_root every kind's rows are kept (the live fork base stamps the ones
                # still due, ``_stamp_live_pending``)
                plan = self._plan_cash(d, acts)
                self._live_plan[str(d.token)] = [(int(tick) + int(o), s, p, a)
                                                 for (o, a), (s, p) in zip(acts, plan)]
                while len(self._live_plan) > 64:
                    self._live_plan.pop(next(iter(self._live_plan)))
            if self._guard_on() and self._live_answer_running(int(tick)) and (urgent or kill or defence):
                # enact-fix: the defence transaction the Runner runs is not flipped: this one waits behind it (the
                # Runner holds it and reports it not enacted when it never runs)
                self._note(f"t{tick} tx: {d.id} behind the in-flight defence transaction (no flip)")
            elif urgent:
                self.tx_cancel = "p1_flip"
            elif kill and not live_rush:
                self.tx_cancel = "p3_flip"
            elif defence and self._live_eco_running(int(tick)):
                self.tx_cancel = "eco_preempt"  # the Runner cancels the eco sends; this answer runs next
            # a kill while our rush is being sent is not a flip: the Runner holds it behind the rush and reports it
            # not enacted (the core forgets it)
            if d.kind == "rush" and (self.tx_cancel or not live_rush):
                self._live_rush = (str(d.token), int(tick) + last + int(ENACT_TICKS))
            self._live_txs.append((str(d.token), str(d.kind), str(d.how), int(tick) + last + int(ENACT_TICKS)))
            del self._live_txs[:-64]
            return [a for _o, a in acts]
        if busy:
            prev = getattr(self._running, "id", "?")
            parts = self._queue_parts()
            if any(k != "?" for k, _h, _a in parts):
                rush_running = any(k == "rush" for k, _h, _a in parts)
            else:  # rows of no known decision: the running one's kind
                rush_running = getattr(self._running, "kind", None) == "rush"
            eco_only = bool(parts) and all(k == "economy" and h == "r5" for k, h, _a in parts)
            sends_only_rush = bool(parts) and all(k == "rush" and _is_send(a) for k, _h, a in parts)
            if kill and not urgent and rush_running:
                # a kill never cancels a running rush (each kill cancelled the last and sold farms again, park
                # 2026-11-12 t15123): the running rush is sent to its end, this one is not enacted and forgotten
                self._note(f"t{tick} tx: held {d.id} behind running rush {prev} (no p3_flip of a rush)")
                drop = getattr(self.core, "drop", None)
                if callable(drop):
                    drop(d.token)
                return []
            prot = self._protected_tokens() if self._guard_on() else set()
            if prot and (urgent or kill or defence):
                # enact-fix: an in-flight defence row (its first action went out) is not cancelled or replaced: the
                # other decisions' queued rows are cancelled as before, this decision's rows are queued behind it
                from bloonsim.search.root import token_of

                other = [a for _t, a in self._queue if str(token_of(a)) not in prot]
                if other:
                    self._dropped(other, f"cancelled (in-flight defence kept) for {d.id}")
                self._queue = [(t, a) for t, a in self._queue if str(token_of(a)) in prot]
                self._queue_behind(d, obs, snap, acts, tick, prot)
                return []
            if urgent or kill or (defence and eco_only):
                self.tx_cancel = "p1_flip" if urgent else ("p3_flip" if kill else "eco_preempt")
                self._note(f"t{tick} tx: cancel {prev} {self.tx_cancel} for {d.id}")
                # the cancelled decision's rows not issued never run: the core is told (all of it, or the part)
                self._dropped([a for _t, a in self._queue], f"cancelled ({self.tx_cancel}) for {d.id}")
                self._queue = []
            elif d.kind in ("economy", "answer") and (sends_only_rush or (
                    eco_only and not (d.kind == "economy" and d.how == "r5"))):
                # issue 47: a rush whose remaining rows are only its spaced sends does not hold an economy or defence
                # decision: its rows are queued alongside (the queue is ordered by tick; ``_due`` issues a due row
                # of another decision before a due rush send). Nor does a running eco-send chain (R5) hold another
                # economy row (a farm tier, R4): held and dropped, it was chosen again each decision and never
                # submitted while the chains ran (DUEKGRF/0 t4362, t4416); a new eco chain still waits behind it
                self.transaction = d.transaction(obs)
                self._queue = sorted(list(self._queue) + [(tick + int(o), a) for o, a in acts], key=lambda x: x[0])
                self._register_run(d, acts, tick)
                self._note(f"t{tick} tx: {d.id} queued alongside running {'rush' if sends_only_rush else 'eco chain'} "
                           f"{prev} (only its sends left)")
                return []
            else:
                self._note(f"t{tick} tx: held {d.id} behind running {prev}")
                drop = getattr(self.core, "drop", None)
                if callable(drop):
                    drop(d.token)  # not enacted: the core's memory of this decision (anti-churn, last action) undone
                return []
        if d.kind == "rush":
            self._rush_tick = self._rush_first_spawn(d, snap, tick)
        self.transaction = d.transaction(obs)
        self._running = d
        self._queue = sorted(((tick + int(o), a) for o, a in acts), key=lambda x: x[0])
        self._register_run(d, acts, tick)
        return []

    def _register_run(self, d: Any, acts: Sequence[tuple[int, Any]], tick: int) -> None:
        """Harness: an enacted decision's actions tracked (``_runs``) and its kind noted (``_tx_kind``)."""
        self._runs[str(d.token)] = {"actions": [a for _o, a in acts], "issued": set(), "ran": set(), "notrun": [],
                                    "tick": int(tick), "why": [],
                                    "plan": self._plan_cash(d, acts) if (
                                        str(d.kind) == "answer" or self._pending_on())
                                    else []}
        self._tx_kind[str(d.token)] = (str(d.kind), str(d.how))
        while len(self._tx_kind) > 512:
            self._tx_kind.pop(next(iter(self._tx_kind)))
        for k in [k for k, r in self._runs.items() if int(tick) - int(r["tick"]) > RUN_KEEP_TICKS]:
            del self._runs[k]  # results that never came back (a match that ended): forgotten

    def _queue_parts(self) -> list[tuple[str, str, Any]]:
        """Harness: (kind, how, action) of every queued row, by the decision token stamped on it (unknown: "?")."""
        from bloonsim.search.root import token_of

        out = []
        for _t, a in self._queue:
            k, h = self._tx_kind.get(str(token_of(a)), ("?", "?"))
            out.append((k, h, a))
        return out

    def _live_eco_running(self, tick: int) -> bool:
        """Live: the newest transaction handed to the loop (not reported unsent) is an eco-send chain (R5) still in
        its sending window: the Runner is taken to be running it."""
        if not self._live_txs:
            return False
        _tok, kind, how, end = self._live_txs[-1]
        return kind == "economy" and how == "r5" and int(tick) <= int(end)

    # ---- enact-fix: the in-flight defence row ----
    def _guard_on(self) -> bool:
        """The core's ``inflight_guard`` (``RuleCoreV2``; a core without the field: off)."""
        return bool(getattr(self.core, "inflight_guard", False))

    def _pending_on(self) -> bool:
        """Item 7: the core's ``pending_in_root`` with its line block on (``lines_decide``)."""
        return bool(getattr(self.core, "pending_in_root", False)) and bool(getattr(self.core, "lines_decide", False))

    def _live_answer_running(self, tick: int) -> bool:
        """Live: the newest transaction handed to the loop (not reported unsent) is a defence row still in its
        window: the Runner is taken to be running it."""
        if not self._live_txs:
            return False
        _tok, kind, _how, end = self._live_txs[-1]
        return kind == "answer" and int(tick) <= int(end)

    def _protected_tokens(self) -> set[str]:
        """Harness: the defence rows (kind ``answer``) with rows still queued whose first action went out (issued
        or ran): transactions no later choice cancels or replaces (a passing hold aside)."""
        from bloonsim.search.root import token_of

        queued = {str(token_of(a)) for _t, a in self._queue}
        return {tok for tok, run in self._runs.items() if tok in queued
                and self._tx_kind.get(tok, ("?", "?"))[0] == "answer" and (run["issued"] or run["ran"])}

    def _plan_cash(self, d: Any, acts: Sequence[tuple[int, Any]]) -> list[tuple[float, float]]:
        """Per action of a chosen row, the (spend, proceeds) it is planned to move, priced on the board now: a place
        / upgrade at the engine's price after the row's earlier ones (``RootPlayer._step_cost``), a sale at its
        proceeds (``economy.sells.sell_values``), a send at its price, a power at the row's cost less its purchases
        (split over its powers); anything else 0."""
        st = self._fork_state()
        me = int(self.index or 0)
        sv: dict[int, float] = {}
        sold = [int(a.tower_id) for _o, a in acts if type(a).__name__ == "SellTower"]
        if sold and st is not None:
            try:
                from bloonsim.economy.sells import sell_values

                towers = st.sides[me].towers
                types = {towers[t].type_name for t in sold if t in towers}
                sv = {int(t): float(v) for t, v in sell_values(st, self.gd, me, types)}
            except Exception:  # noqa: BLE001 - no sell prices: the sale's proceeds read 0
                sv = {}
        out: list[tuple[float, float]] = []
        prior: list[Any] = []
        powers: list[int] = []
        for i, (_o, a) in enumerate(acts):
            n = type(a).__name__
            if n in ("PlaceTower", "UpgradeTower"):
                out.append((max(0.0, self._step_cost(a, prior)), 0.0))
                prior.append(a)
            elif n == "SendBloons":
                out.append((max(0.0, self._step_cost(a)), 0.0))
            elif n == "SellTower":
                out.append((0.0, sv.get(int(a.tower_id), 0.0)))
            else:
                if n == "ActivatePower":
                    powers.append(i)
                out.append((0.0, 0.0))
        if powers:
            rest = max(0.0, float(getattr(d, "cost", 0.0) or 0.0) - sum(s for s, _p in out)) / len(powers)
            for i in powers:
                out[i] = (rest, 0.0)
        return out

    def _inflight_view(self, tick: int) -> dict[str, Any] | None:
        """The defence rows in flight (first action out, an action still due): their pending spend and proceeds,
        the (tower, path) pairs they still upgrade and the towers they still sell (``CoreContext.inflight``); None:
        nothing in flight. Harness: by the actions' results (``_runs``); live: an action is taken as landed once its
        due tick plus the enact latency has passed."""
        spend = proceeds = 0.0
        paths: set[tuple[int, int]] = set()
        selling: set[int] = set()
        toks: list[str] = []

        def add(a: Any, s: float, p: float) -> None:
            nonlocal spend, proceeds
            spend += float(s)
            proceeds += float(p)
            n = type(a).__name__
            if n == "UpgradeTower":
                paths.add((int(a.tower_id), int(a.path)))
            elif n == "SellTower":
                selling.add(int(a.tower_id))

        pending = self._pending_on()
        if self.own_schedule:
            for tok, run in self._runs.items():
                if pending:
                    pass  # item 7: every queued decision's rows still to run are pending, issued or not, any kind
                elif self._tx_kind.get(tok, ("?", "?"))[0] != "answer" or not (run["issued"] or run["ran"]):
                    continue
                gone = {id(x) for x in run["notrun"]}
                plan = run.get("plan") or []
                pend = [(i, x) for i, x in enumerate(run["actions"]) if id(x) not in run["ran"] and id(x) not in gone]
                for i, x in pend:
                    s, p = plan[i] if i < len(plan) else (0.0, 0.0)
                    add(x, s, p)
                if pend:
                    toks.append(tok)
        else:
            from bloonsim.lab.answers import ENACT_TICKS

            live = {x[0] for x in self._live_txs}
            for tok, plan in self._live_plan.items():
                if tok not in live:
                    continue
                pend = [(s, p, a) for due, s, p, a in plan if int(due) + int(ENACT_TICKS) >= int(tick)]
                for s, p, a in pend:
                    add(a, s, p)
                if pend:
                    toks.append(tok)
        if not toks:
            return None
        return {"tokens": toks, "spend": round(spend, 2), "proceeds": round(proceeds, 2), "paths": sorted(paths),
                "selling": sorted(selling)}

    def _stamp_inflight(self, st: Any) -> int:
        """Harness (bugs-core 3): the queued rows not yet issued of the defence rows in flight (``_inflight_view``'s
        set: an answer run whose first action went out) stamped on the fork base ``st`` (a clone) at their due tick
        plus :data:`INFLIGHT_LAG_TICKS` (the rows issued and not applied are on it already). The labs' forks then
        play the in-flight purchase (a hold read on a base without it read death and the next rows sold again, issue
        79), and ``lab.answers.pending_cash`` takes its spend from the rows' cash, as the core's ``inflight`` does.
        Returns the rows stamped."""
        from bloonsim.match.actions import StampedAction
        from bloonsim.search.root import token_of

        if self._pending_on():
            # follow-up item 7 (design §5.2): every queued row of ours is a pending action of the root, whatever its
            # kind (an answer, a rush's sends still to go, an economy move) and whether or not its first row went out;
            # both labs fork this base, so his-side forks carry our rush in flight too
            toks = {str(token_of(a)) for _t, a in self._queue}
        else:
            toks = {tok for tok, run in self._runs.items()
                    if self._tx_kind.get(tok, ("?", "?"))[0] == "answer" and (run["issued"] or run["ran"])}
        rows = [(int(t), a) for t, a in self._queue if str(token_of(a)) in toks] if toks else []
        if not rows:
            return 0
        try:
            from bisect import insort

            from bloonsim.search.player import _ID_ROWS

            # a row naming a tower not on the board (the new tower of a placement still in flight) is left out: the
            # native pool refuses an unknown id, and aborts on one in a tick with a placement (``RootPlayer._due``)
            have = {int(i) for i in st.sides[int(self.index or 0)].towers}
            rows = [(t, a) for t, a in rows
                    if type(a).__name__ not in _ID_ROWS or int(getattr(a, "tower_id", -1)) in have]
            t0 = int(st.tick)
            for t, a in rows:
                sa = StampedAction(tick=max(t0, t + INFLIGHT_LAG_TICKS), player=int(self.index or 0),
                                   seq=int(st.action_seq), action=replace(a))
                st.action_seq += 1
                insort(st.pending_actions, sa, key=lambda x: (x.tick, x.player, x.seq))
        except Exception as e:  # noqa: BLE001 - a stand-in state: the base without them (noted)
            self._note(f"tx: in-flight rows not stamped on the fork base: {type(e).__name__}: {e}")
            return 0
        return len(rows)

    def _stamp_live_pending(self, st: Any, tick: int) -> int:
        """Round 3 item 8 (design §5.2, the live loop): the rows of the transactions handed to the loop (not reported
        unsent or ended, ``_live_txs``) that are still due after ``tick`` (their due tick = the decision tick + the
        row's offset) stamped on the fork base ``st`` (a clone) at their due tick: the labs fork the root with our
        pending actions, and their spend leaves the root's cash (``options.cash_after_pending``). A row due at or
        before ``tick`` is not stamped: the loop may have issued it and the game may show it already (stamping it
        could apply it twice); the hold-back on rows that predate our action covers those. A row naming a tower not
        on the board yet is left out. Never run: the live loop needs the game. Returns the rows stamped."""
        from bisect import insort

        from bloonsim.match.actions import StampedAction
        from bloonsim.search.player import _ID_ROWS

        live = {x[0] for x in self._live_txs}
        rows = [(int(due), a) for tok, plan in self._live_plan.items() if tok in live
                for due, _s, _p, a in plan if int(due) > int(tick)]
        if not rows:
            return 0
        try:
            me = int(self.index or 0)
            have = {int(i) for i in st.sides[me].towers}
            rows = [(t, a) for t, a in rows
                    if type(a).__name__ not in _ID_ROWS or int(getattr(a, "tower_id", -1)) in have]
            for t, a in sorted(rows, key=lambda x: x[0]):
                sa = StampedAction(tick=max(int(st.tick), t), player=me, seq=int(st.action_seq), action=replace(a))
                st.action_seq += 1
                insort(st.pending_actions, sa, key=lambda x: (x.tick, x.player, x.seq))
        except Exception as e:  # noqa: BLE001 - a stand-in state: the base without them (noted)
            self._note(f"t{tick} tx: live pending rows not stamped on the fork base: {type(e).__name__}: {e}")
            return 0
        return len(rows)

    def _queue_behind(self, d: Any, obs: Any, snap: Any, acts: Sequence[tuple[int, Any]], tick: int,
                      prot: set[str]) -> None:
        """Harness: decision ``d``'s rows queued behind the in-flight defence rows ``prot``: when ``d`` moves cash,
        its first row one human gap (``lab.answers`` change gap) after their last remaining cash row (a free row,
        targeting or an ability, keeps its own tick)."""
        from bloonsim.lab.answers import _gaps
        from bloonsim.search.root import token_of

        cash_rows = ("PlaceTower", "UpgradeTower", "SellTower", "ActivatePower", "SendBloons", "WithdrawBank")
        last = max((int(t) for t, a in self._queue if str(token_of(a)) in prot and type(a).__name__ in cash_rows),
                   default=None)
        shift = 0
        if last is not None and acts and any(type(a).__name__ in cash_rows for _o, a in acts):
            first = min(int(tick) + int(o) for o, _a in acts)
            shift = max(0, int(last) + int(_gaps()[1]) - first)
        if d.kind == "rush":
            self._rush_tick = int(self._rush_first_spawn(d, snap, tick)) + shift
        self.transaction = d.transaction(obs)
        self._queue = sorted(list(self._queue) + [(int(tick) + int(o) + shift, a) for o, a in acts],
                             key=lambda x: x[0])
        self._register_run(d, acts, tick)
        self._note(f"t{tick} tx: {d.id} queued behind in-flight {sorted(prot)} (+{shift} ticks)")

    # ---- harness: what became of an enacted decision's actions ----
    def act(self, obs: Any, urgent: bool = False) -> Any:
        if self.own_schedule and self._runs:
            self._results_seen(obs)
        self._line_results(obs)
        out = super().act(obs, urgent=urgent)
        pi = self._live_react(obs)
        if pi:
            out = list(out) + pi
        return out

    def _power_waits(self, st: Any, me: int, a: Any) -> bool:
        """Round 7 item 4: whether the power ``a`` would be refused now for the global power lock or its cooldown
        (``match.powers``' checks on the followed position; unknown: False)."""
        try:
            from bloonsim.match.powers import cooldown_of, tracker

            pl = st.players[int(me)]
            if float(getattr(pl, "global_power_lock", 0.0) or 0.0) > 0.0:
                return True
            t = tracker(st, int(me), a.power)
            return t is not None and float(t.elapsed) < float(cooldown_of(st, self.gd, int(me), a.power))
        except Exception:  # noqa: BLE001 - not known on this position: issued as before
            return False

    def _line_results(self, obs: Any) -> None:
        """Round 7: the results of the followed line's actions, read at every call (an observation carries the
        results since the previous call only; read at the decision calls alone, a result landing between them was
        lost: its action stayed "outstanding" and the double-issue guard dropped a later decision's same action for
        ``follow_out_max_ticks``). A landed one is our last action; a refused one of the followed line's waits for
        :meth:`_follow` (``_line_refused``)."""
        res_all = getattr(obs, "action_results", None) or ()
        if not res_all or not (self._line_out or self._line is not None):
            return
        from bloonsim.search.root import token_of

        tick = int(obs.tick)
        tok = None if self._line is None else self._line.get("token")
        for res in res_all:
            a = getattr(res, "action", None)
            got = self._line_out.pop(id(a), None)
            ok = bool(getattr(res, "accepted", False))
            if got is not None and ok:
                # round 6 item 3: a landed line step is our last action: rows that predate it are not decided on
                self._acted_tick = int(tick)
                self._acted[f"line@{int(got[0])}"] = int(tick)
            if not ok and a is not None and tok is not None and token_of(a) == tok:
                self._line_refused.append(res)

    def _live_react(self, obs: Any) -> list[Any]:
        """Item 6 (reaction parity, design §1.4 item 2): live, the reaction every line fork runs answers the match as
        it answers in the forks: the DefenceLab's self policy (the monotone catalogue, powers, abilities, eco sales
        while his rush is on our field) armed on each new root's board with the trigger ``pi_react_rbe`` (not while it
        is answering), fed every observation (``ReactionPolicy.observe``), deciding every
        :data:`PI_PERIOD_TICKS` ticks on our cash. ``RuleCoreV2.live_react`` False, no
        line scenarios, or no root yet: nothing."""
        c = self.core
        if not (getattr(c, "live_react", False) and getattr(c, "lines_scenarios", False)) or self.runner is None:
            return []
        priced = bool(getattr(c, "live_react_priced", False))
        if not priced and int(getattr(obs, "round", 0) or 0) < int(getattr(c, "lines_scenarios_from_round", 0) or 0):
            return []  # unpriced, the scenarios (and with them the live reaction) apply from this round on
        if bool(getattr(obs, "match_over", False)):
            return []
        tick = int(obs.tick)
        if self.pi_actions:  # round 11 fix: the refusals of the live reaction's own actions, by reason (the log)
            me = int(getattr(obs, "player", self.index or 0))
            mine = {s for _, s in self.pi_actions[-40:]}
            for r in getattr(obs, "action_results", None) or ():
                if int(getattr(r, "player", me)) != me or bool(getattr(r, "accepted", True)):
                    continue
                a = getattr(r, "action", None)
                if repr(a) in mine:
                    why = getattr(getattr(r, "reason", None), "value", None)
                    self.pi_refused.append((tick, type(a).__name__, str(why)))
        dl = getattr(self.runner, "defence", None)
        g = getattr(dl, "_g", None)
        pol = getattr(g, "policy", None) if g is not None else None
        gate = getattr(c, "pi_react_rbe", None)
        try:
            if self._pi is None:
                if pol is None:
                    return []
                self._pi = pol.fork_copy()
            ta = getattr(self._pi, "triggered_at", None)
            span = int(round(float(getattr(getattr(self._pi, "cfg", None), "window_s", 8.0)) * 60.0))
            # round 11: a response is over once its trigger is older than the reaction window; before, the live
            # reaction was armed only while never triggered, so after its first response (baggage_claim t1254) it
            # never fired again (r11a_bag r8-r10: 69 lives lost, no live reaction)
            if g is not None and pol is not None and getattr(g, "gen", None) != self._pi_gen \
                    and (ta is None or tick - int(ta) > span):
                self._pi.arm(tuple(getattr(pol, "armed", ()) or ()), from_tick=tick,
                             gate_rbe=None if gate is None else float(gate))
                self._pi_gen = getattr(g, "gen", None)
            self._pi.observe(obs)
            if tick < self._pi_next:
                return []
            self._pi_next = tick + PI_PERIOD_TICKS
            # ``live_react_priced``: what the policy would issue, on a copy; issued only when the line table prices it
            if priced and not self._pi_priced(obs, tick):
                return []
            # the cash on hand, as the fork's reaction reads it (``VulnForker.run_vuln``: ``r.cash``)
            acts = list(self._pi.live(obs, cash=float(obs.me.cash or 0.0)) or ())
        except Exception as e:  # noqa: BLE001 - the reaction never stops the player (noted)
            self._note(f"t{tick} pi: {type(e).__name__}: {e}")
            return []
        for a in acts:
            self.pi_actions.append((tick, repr(a)))
        if acts:
            self.pi_issued += 1
            self._note(f"t{tick} pi: {len(acts)} reaction actions ({', '.join(type(a).__name__ for a in acts)})")
        return acts

    def _pi_priced(self, obs: Any, tick: int) -> bool:
        """``RuleCoreV2.live_react_priced``: whether the live reaction's decision of this period goes out. The policy
        decides on a copy (``ReactionPolicy.peek_copy``): nothing to issue, the real one decides too (the same empty
        answer; its state moves on as before). Else the reaction keys of the actions (``line:react:<key>`` rows) are
        priced on the core's latest line table of this round (``_V2Memory.line_table``, the V the choice used): they
        go out only when the best of their rows beats every other line of the table (wait included) by the act margin.
        Otherwise the real policy is left unconsumed (the test is made again next period): ``pi_priced_out`` (the rows
        read, not best) or ``pi_unpriced`` (no table of this round, or a key without a row: the first one of an
        episode asks for a new decision, trigger ``danger``)."""
        peek = self._pi.peek_copy()
        pacts = list(peek.live(obs, cash=float(obs.me.cash or 0.0)) or ())
        if not pacts:
            self._pi_state, self._pi_danger, self._pi_unpriced_since = None, False, None
            return True
        keys = tuple(sorted({str(i.key) for i in peek.waiting[-len(pacts):]}))
        rows = {k: f"line:react:{k}" for k in keys}
        rnd = int(getattr(obs, "round", 0) or 0)
        tab = getattr(getattr(self.core, "mem", None), "line_table", None)
        if tab is not None and int(tab.get("round", -1)) != rnd:
            tab = None
        vals = dict((tab or {}).get("values") or {})
        barred = set((tab or {}).get("barred") or ())
        what = ""
        if tab is None or any(r not in vals and r not in barred for r in rows.values()):
            state = "unpriced"
            what = ("no line table of round %d" % rnd if tab is None else
                    "no row for " + ",".join(r for r in rows.values() if r not in vals and r not in barred)
                    + f" in root t{tab.get('root')}")
        else:
            got = [r for r in rows.values() if r in vals]
            kb = max(got, key=lambda r: vals[r]) if got else None
            other = [(v, k) for k, v in vals.items() if k != kb]
            ob = max(other, default=(float("-inf"), "-"))
            margin = float(tab.get("margin") or 0.0)
            if kb is not None and vals[kb] > ob[0] + max(1e-9, margin):
                state = "issued"
                what = f"{kb} {vals[kb]:,.0f} > {ob[1]} {ob[0]:,.0f} (root t{tab.get('root')})"
            else:
                state = "priced_out"
                what = ((f"{kb} {vals[kb]:,.0f}" if kb is not None else "rows not allowed: " + ",".join(rows.values()))
                        + f" vs best {ob[1]} {ob[0]:,.0f} (root t{tab.get('root')}, margin {margin:,.0f})")
        if state == "unpriced":
            # ``live_react_unpriced_ticks``: the recourse when no price comes (no table, no row) for this long
            if self._pi_unpriced_since is None:
                self._pi_unpriced_since = tick
            lim = getattr(self.core, "live_react_unpriced_ticks", None)
            waited = tick - int(self._pi_unpriced_since)
            if lim is not None and waited >= int(lim):
                self.pi_unpriced_issued += 1
                msg = (f"t{tick} pi unpriced_issued: {','.join(keys)} after {waited} ticks "
                       f"({len(pacts)} actions: {', '.join(type(a).__name__ for a in pacts)}): {what}")
                self._note(msg)
                if len(self.pi_log) < 2000:
                    self.pi_log.append(msg)
                self._pi_state, self._pi_danger, self._pi_unpriced_since = None, False, None
                return True
        if state == "priced_out":
            self._pi_unpriced_since = None  # rows were read: the unpriced episode ends (the next one waits anew)
            self.pi_priced_out += 1
        elif state == "unpriced":
            self.pi_unpriced += 1
        if (state, keys) != self._pi_state:
            self._pi_state = (state, keys)
            msg = (f"t{tick} pi {state}: {','.join(keys)} ({len(pacts)} actions: "
                   f"{', '.join(type(a).__name__ for a in pacts)}): {what}")
            self._note(msg)
            if len(self.pi_log) < 2000:
                self.pi_log.append(msg)  # the decision log carries them (``pi_priced``)
        if state == "unpriced" and not self._pi_danger:
            # item (e): the root that prices the reaction is read: a new decision now (the followed line ends)
            self._pi_danger = True
            if self._follow_on() and self._line is not None:
                self._end_line("danger", tick, int(getattr(obs.me, "lives", 0) or 0))
            self._next = min(int(self._next), tick + 1)
        if state == "issued":
            self._pi_state, self._pi_danger, self._pi_unpriced_since = None, False, None
        return state == "issued"

    def _due(self, obs: Any) -> list[Any]:
        if self._queue and self._tx_kind:
            # a decision queued alongside a running rush (issue 47) or eco chain: its due rows go before the rush's /
            # chain's due sends, so a send waiting for room in his queue (or for cash) does not hold them
            tick = int(obs.tick)
            parts = self._queue_parts()
            rush_send = [(k == "rush" or (k == "economy" and h == "r5")) and _is_send(a) for k, h, a in parts]
            if any(rush_send) and not all(rush_send):
                rows = list(self._queue)
                due = [i for i, r in enumerate(rows) if int(r[0]) <= tick]
                first = [rows[i] for i in due if not rush_send[i]]
                if first:
                    self._queue = (first + [rows[i] for i in due if rush_send[i]]
                                   + [r for r in rows if int(r[0]) > tick])
        # a rush send stalled past STALL_TICKS drops the rest of the queue (``RootPlayer._due``): only the rush's
        # rows go; a decision queued alongside keeps its rows (``_dropped`` collects them, re-queued below)
        ticks = {id(a): int(t) for t, a in self._queue}
        self._stall_keep = []
        try:
            out = super()._due(obs)
        finally:
            keep, self._stall_keep = self._stall_keep or [], None
        if keep:
            kept = [(ticks.get(id(a), int(obs.tick)), a) for a in keep]  # id() is a lookup key only, never an order
            self._queue = sorted(list(self._queue) + kept, key=lambda x: x[0])
            self._note(f"t{int(obs.tick)} tx: kept {len(keep)} rows of a decision queued alongside the stalled rush")
        for a in out:
            run = self._run_of(a)
            if run is not None:
                run[1]["issued"].add(id(a))
        return out

    def _run_of(self, a: Any, *, issued: bool = False) -> tuple[str, dict[str, Any]] | None:
        """The enacted decision ``a`` belongs to: by its stamp (``search.root.token_of``), else (a copied action)
        the oldest decision with an equal action not resolved yet (``issued``: among those issued)."""
        from bloonsim.search.root import token_of

        tok = token_of(a)
        if tok is not None and tok in self._runs:
            return tok, self._runs[tok]
        for t, r in self._runs.items():
            done = r["ran"] | {id(x) for x in r["notrun"]}
            for x in r["actions"]:
                if id(x) not in done and x == a and (not issued or id(x) in r["issued"]):
                    return t, r
        return None

    def _results_seen(self, obs: Any) -> None:
        """The match's results of our issued actions: accepted = ran, refused (a bad spot, no cash) = did not run."""
        me = int(getattr(obs, "player", self.index or 0))
        touched = set()
        for r in getattr(obs, "action_results", None) or ():
            if int(getattr(r, "player", me)) != me:
                continue
            a = getattr(r, "action", None)
            got = self._run_of(a, issued=True)
            if got is None:
                continue
            tok, run = got
            gone = {id(y) for y in run["notrun"]}
            x = next((x for x in run["actions"] if x is a), None) or next(
                (x for x in run["actions"] if x == a and id(x) in run["issued"]
                 and id(x) not in run["ran"] and id(x) not in gone), None)
            if x is None:
                continue
            if bool(getattr(r, "accepted", False)):
                run["ran"].add(id(x))
                lt = getattr(r, "tick", None)
                if lt is not None:
                    run["landed"] = max(int(lt), int(run.get("landed") or 0))
            else:
                run["notrun"].append(x)
                run["why"].append(f"{type(x).__name__} refused: {getattr(getattr(r, 'reason', None), 'value', '')}")
            touched.add(tok)
        for tok in touched:
            self._settle(tok)

    def _dropped(self, actions: Sequence[Any], why: str) -> None:
        """``RootPlayer._due`` (or a cancel) dropped queued rows of an enacted decision: they never run. A stall of a
        rush send (the first row dropped is the rush's) keeps the rows of other decisions (``_due`` re-queues them)."""
        keep = getattr(self, "_stall_keep", None)
        if keep is not None and str(why).startswith("stalled") and actions:
            from bloonsim.search.root import token_of

            kind = {id(a): self._tx_kind.get(str(token_of(a)), ("?", "?"))[0] for a in actions}
            how0 = self._tx_kind.get(str(token_of(actions[0])), ("?", "?"))[1]
            if kind[id(actions[0])] == "rush":
                mine = [a for a in actions if kind[id(a)] not in ("rush", "?")]
            elif kind[id(actions[0])] == "economy" and how0 == "r5":  # a stalled eco chain: the rows queued alongside
                tok0 = str(token_of(actions[0]))
                mine = [a for a in actions if kind[id(a)] != "?" and str(token_of(a)) != tok0]
            else:
                mine = []
            if mine:
                keep.extend(mine)
                gone = {id(a) for a in mine}
                actions = [a for a in actions if id(a) not in gone]
        touched = set()
        for a in actions:
            got = self._run_of(a)
            if got is None:
                continue
            tok, run = got
            if not any(x is a for x in run["notrun"]):
                run["notrun"].append(a)
                run["why"].append(f"{type(a).__name__} dropped: {why}")
            touched.add(tok)
        for tok in touched:
            self._settle(tok)

    def _settle(self, tok: str) -> None:
        """Once every action of decision ``tok`` ran or did not: none ran -> :meth:`not_enacted` (the core forgets
        the whole decision); some did not -> ``core.not_run`` (only the memory those steps carried: the label ban,
        the touched / targeted marks of towers no step that ran touched, the power tick); all ran -> nothing."""
        run = self._runs.get(tok)
        if run is None:
            return
        gone = {id(x) for x in run["notrun"]}
        if any(id(x) not in run["ran"] and id(x) not in gone for x in run["actions"]):
            return  # a step still in flight or queued
        del self._runs[tok]
        if run["ran"] and run.get("landed") is not None and self._guard_on() \
                and self._tx_kind.get(tok, ("?", "?"))[0] == "answer":
            # enact-fix: a defence row's transaction ends when its last action lands: the next decision reads rows
            # that know it (the hold-back keys on that landing tick, not the decision tick; DUDOLCK/0@12374 t13610
            # sold a farm on a hold row from t13556 that predated the ability fired at t13601)
            landed = int(run["landed"])
            if self._acted_tick is None or landed > int(self._acted_tick):
                self._acted[tok] = landed
                self._acted_tick = landed
                if self.runner is not None:
                    self.runner.invalidate(acted=landed)
        if not gone:
            return
        if not run["ran"]:
            self.not_enacted(tok)
            self._note(f"tx: {tok} never ran ({'; '.join(run['why'])[:160]}): forgotten")
            return
        fn = getattr(self.core, "not_run", None)
        keys = list(fn(tok, list(run["notrun"]), list(run["actions"]))) if callable(fn) else []
        self.partly_run.append((tok, keys))
        del self.partly_run[:-1000]
        self._note(f"tx: {tok} partly ran ({'; '.join(run['why'])[:160]}): core undid {keys}")

    @staticmethod
    def _rush_first_spawn(d: Any, snap: Any, tick: int) -> int:
        """Our rush's first spawn on his field (the belief's reaction window), from its RUSH row's plan."""
        try:
            from bloonsim.lab.store import thaw
            from bloonsim.rush.enumerate import _plan_from_dict

            row = snap.row("rush", d.keys.get("rush"))
            plan = _plan_from_dict(thaw(row["spec"])["plan"])
            return int(tick) + max(0, int(plan.first_spawn_tick) - int(row["base_tick"]))
        except Exception:  # noqa: BLE001 - no plan: the rush starts now
            return int(tick)

    # ---- logs ----
    def _log(self, d: Any, snap: Any, st: Any, me: int, tick: int, ctx: Any, timings: Mapping[str, Any], *,
             held: str | None, age: int | None, falling: bool, record_fn: Any, line_fn: Any) -> None:
        runner = self.runner
        try:
            rec = record_fn(d, snap, state=st, me=me, tick=tick, belief=self.belief,
                            economy_moves=runner.economy_moves, eco_row=snap.eco[0] if snap.eco else None,
                            timings=timings, lab_stats=runner.stats(), seq=self.decisions + self.held_back,
                            top_n=self.record_top_n)
            rec.update(player=self.name, held_back=held, hold_age_ticks=age, lives_falling=bool(falling),
                       notes=list(ctx.notes)[:20])
            if self._follow_on():
                # M8: the trigger of this decision and the follow counters so far
                fs = self.follow_stats
                rec["trigger"] = self._trigger
                rec["follow"] = {"lines": fs["lines"], "steps": fs["steps"], "refused": fs["refused"],
                                 "follow_ticks": fs["follow_ticks"], "triggers": dict(fs["triggers"]),
                                 "parity": fs["parity"][-1:] if fs["parity"] else [],
                                 "unread": dict(list(fs["unread"].items())[-1:]),
                                 # round 5: the parity point and the switch of this trigger, the counters
                                 "parity_pt": (fs.get("parity_pts") or [None])[-1] if self._trigger else None,
                                 "better_at": (fs.get("better_at") or [None])[-1] if self._trigger == "better"
                                 else None,
                                 "resumed": fs.get("resumed", 0), "better_waits": fs.get("better_waits", 0),
                                 "cash_checks": fs.get("cash_checks", 0),
                                 # round 7 item 4: line actions refused on their first issue / on a retry, by reason
                                 "refused_first": dict(fs.get("refused_first") or {}),
                                 "refused_retry": dict(fs.get("refused_retry") or {}),
                                 "refused_log": list(fs.get("refused_log") or [])[-10:],
                                 "not_twice": fs.get("not_twice", 0), "cash_waits": fs.get("cash_waits", 0),
                                 "power_waits": fs.get("power_waits", 0)}
                self._trigger = None
            # item 6: the live reaction's actions since the previous record
            n0 = int(getattr(self, "_pi_logged", 0))
            if len(self.pi_actions) > n0:
                rec["pi"] = [[int(t), str(a)[:120]] for t, a in self.pi_actions[n0:][:20]]
            self._pi_logged = len(self.pi_actions)
            m0 = int(getattr(self, "_pi_refused_logged", 0))
            if len(self.pi_refused) > m0:  # round 11 fix: the live reaction's refusals since the previous record
                rec["pi_refused"] = [list(x) for x in self.pi_refused[m0:][:40]]
            self._pi_refused_logged = len(self.pi_refused)
            if bool(getattr(self.core, "live_react_priced", False)):  # the priced reaction's counters so far
                rec["pi_priced"] = {"issued": int(self.pi_issued), "priced_out": int(self.pi_priced_out),
                                    "unpriced": int(self.pi_unpriced),
                                    "unpriced_issued": int(self.pi_unpriced_issued),
                                    "notes": list(self.pi_log[self._pi_log_logged:])[:40]}
                self._pi_log_logged = len(self.pi_log)
        except Exception as e:  # noqa: BLE001 - a record failure never stops the match
            self._note(f"t{tick} tables record: {type(e).__name__}: {e}")
            return
        self.last_record = rec
        lab = rec.get("lab") or {}
        self.records.append({"tick": tick, "round": rec.get("round"), "id": (rec.get("decision") or {}).get("id"),
                             "held_back": held, "hold_age_ticks": age,
                             "decide_wall_s": timings.get("decide_wall_s"),
                             "forks_run": (lab.get("scheduler") or {}).get("forks_run")})
        del self.records[:-5000]
        if self.log_sink is not None:
            try:
                self.log_sink.write(rec)
                if self.log is not None:
                    self.log.n_decisions += 1
            except Exception as e:  # noqa: BLE001 - a log failure never stops the match
                self._note(f"log: {type(e).__name__}: {e}")
        if self.echo is not None:
            self.echo(line_fn(rec) + (f" [held back: {held}]" if held else ""))

    def report(self) -> dict[str, Any]:
        d = self.last_decision
        walls = sorted(self.decide_wall_s)
        p95 = walls[max(0, int(0.95 * len(walls) + 0.999) - 1)] if walls else None
        sch = (self.runner.scheduler.stats() if self.runner is not None
               else (getattr(self, "final_stats", None) or {}).get("scheduler") or {})
        rn = self.runner
        fin = getattr(self, "final_stats", None) or {}
        lab = {k: (getattr(rn, a, None) if rn is not None else fin.get(k))
               for k, a in (("abandoned_generations", "abandoned"), ("abandoned_falling", "abandoned_falling"),
                            ("defence_rebase_deferred", "deferred"))}
        by: dict[str, int] = {}
        for r in self.records:
            k = str(r.get("id") or "held")
            k = k.split(":", 1)[0] if k != "hold" else k
            by[k] = by.get(k, 0) + 1
        return {"decisions": int(self.decisions), "held_back": int(self.held_back),
                "held_stale_hold": int(self.held_stale_hold), **lab, "by_kind": by,
                "last": None if d is None else d.id,
                "decide_wall_s": {"n": len(walls), "mean": round(sum(walls) / len(walls), 4) if walls else None,
                                  "p95": None if p95 is None else round(p95, 4)},
                "hold_age_ticks_mean": round(sum(self.hold_ages) / len(self.hold_ages), 1) if self.hold_ages
                else None, "forks_run": sch.get("forks_run"), "pi_actions": len(self.pi_actions),
                "pi_refused": len(self.pi_refused), "pi_issued": int(self.pi_issued),
                "pi_priced_out": int(self.pi_priced_out), "pi_unpriced": int(self.pi_unpriced),
                "pi_unpriced_issued": int(self.pi_unpriced_issued), "notes": list(self.notes[-20:]),
                # M8: the follow counters (the live replay reports them: lines, steps, triggers by kind)
                "follow": {k: self.follow_stats.get(k) for k in ("lines", "steps", "refused", "follow_ticks",
                                                                 "triggers", "resumed", "better_waits",
                                                                 "refused_first", "refused_retry", "refused_log")}
                if self._follow_on() else None}

    def eval_report(self) -> dict[str, Any]:
        return {"tables": self.report()}


# ------------------------------------------------------------------------------------------------------------------
# the live loop's player
# ------------------------------------------------------------------------------------------------------------------

class _LabForks:
    """What ``live.loop.LivePlayer`` / ``LiveLoop`` / ``live.run._close_player`` read from a player's ``forks``: the
    table player forks nothing on the decider thread (no deadline to arm), and ``close`` stops its labs."""

    def __init__(self, player: TablesPlayer) -> None:
        self.player = player
        self.on_expire: Callable[[], None] | None = None
        self.stops = 0

    @property
    def workers(self) -> int:
        r = self.player.runner
        return int(getattr(getattr(r, "executor", None), "workers", 0) or 0) if r is not None else 0

    def arm(self, deadline: float | None) -> int:
        return 0

    def disarm(self) -> None:
        pass

    def cancel(self, token: int) -> bool:
        return False

    def expired(self) -> bool:
        return False

    def close(self) -> None:
        self.player._close_runner()


def make_tables_player(gd: Any, index: int, info: Any, *, workers: int | str = "all", log_sink: Any = None,
                       match_id: str | None = None, seed: int | None = None,
                       echo: Callable[[str], None] | None = print, background: bool = True,
                       runner_kw: Mapping[str, Any] | None = None, executor: Any = None) -> Any:
    """The live loop's table player (``live.loop.make_search_player(core="tables")``): a :class:`TablesPlayer` on a
    lab pool of ``workers`` (default ``"all"``: ``os.cpu_count()``, owner answer Q4) with the scheduler's background
    thread, its transaction handed to the loop's Runner (``own_schedule`` off), wrapped in a ``live.loop.LivePlayer``
    bound to the loop's match view and reset with ``info``. The pool is opened by the reset (the match start)."""
    from bloonsim.live.loop import LivePlayer

    p = TablesPlayer(gd, workers=workers, log_sink=log_sink, seed=int(seed or 1), echo=echo, own_schedule=False,
                     background=background, runner_kw=runner_kw, executor=executor)
    p.log_match_id = match_id
    lp = LivePlayer(p, index, _LabForks(p))
    lp.echo = echo
    lp.reset(info)
    return lp


__all__ = ["FALLING_WINDOW_TICKS", "LAB_BUDGET_S", "MAX_HOLDBACK_TICKS", "MAX_STALENESS_TICKS", "PREDATE_FLAG",
           "TablesPlayer", "make_tables_player"]
