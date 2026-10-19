"""SearchPlayer: a scripted plan steered by fork-rollout searches.

Layers (each act, every ``think_every_ticks`` of the base strategy):

1. **Reflex (always, cheap):** the base ``ScriptedPlayer`` plan (build order, eco, scheduled rushes, Tower Boost /
   Red Hot Spikes reactions, bananas). This is also the fallback: without a bound match, with the searches off, or
   while a search result is not ready, the player is exactly its base strategy.
2. **Thinks (asynchronous, fork rollouts on a belief state, see** :mod:`.search` **):**

   * *threat check* every ``threat_period_s``: can the opponent (cash/income from :mod:`.opponent`) buy a rush that
     breaks our board? If so, *fix search*: the cheapest defence purchase that holds the worst rushes. With
     ``vuln_finder`` (default) the opponent's rush lattice is judged by the vulnerability finder
     (:mod:`.vulnfinder`) with our reaction policy (:mod:`.reactions`: the same object reacts live, replacing the
     scripted power reflexes), the armed reaction set applies with the result, and every fork is logged in
     :attr:`vuln_trace`;
   * *kill check* every ``kill_period_s`` while we have cash: is there a rush we can afford now that kills the
     opponent? With ``kill_finder`` (default) every plan of the rush lattice (:mod:`.rushes`) is judged by the
     exact kill finder (:mod:`.killfinder`: native forks, their Tower Boost / Red Hot Spikes / sell-and-upgrade
     reactions) and each evaluated plan is logged in :attr:`kill_trace`; otherwise the legacy
     ``search.kill_check`` (homogeneous rushes, Tower Boost only, a lives margin).

   A think launched at tick t is computed on the belief state of tick t and its result takes effect at
   ``t + latency_ticks`` (the async search's latency budget); the base plan keeps acting in between.
3. **Orders (from thinks):** a *kill order* sends its rush (Bloon Boost with the first send) and holds eco and
   builds until it is out; a *defence order* buys its purchases as soon as cash allows (eco paused meanwhile); a
   failed threat check with no fix pauses eco until the next check.

The base strategy's steps keep their bookkeeping: a defence order made of upcoming build steps is bought through
the base player's own step machinery, so the plan does not buy them twice.
"""

from __future__ import annotations

import math
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.decision.config import SearchConfig
from bloonsim.decision.lines import LineMixin
from bloonsim.match.actions import ActivatePower, PlaceTower, SendBloons, UpgradeTower
from bloonsim.players.scripted import ScriptedPlayer, _Budget, _Pending

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.decision.search import DefenceCandidate, FixReport, KillReport, ThreatReport
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo


@dataclass(slots=True)
class KillOrder:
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


@dataclass(slots=True)
class DefenceOrder:
    cand: "DefenceCandidate"
    created: int
    expires: int
    done: int = 0  # actions (or plan steps) issued so far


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


@dataclass(slots=True)
class _Due:
    ready: int
    kind: str
    payload: Any


class SearchPlayer(LineMixin, ScriptedPlayer):
    """See the module docstring. ``SearchPlayer(SearchConfig(), gd=gd)``; call :meth:`bind_match` before the match
    starts to enable the searches (``bloonsim.decision.arena.play`` does).

    ``SearchConfig.planner``: the plan between threats is the map's searched line (``decision.planner.Planner``,
    played through ``lines.LineMixin``) and a failed threat check re-plans the line's next steps; off, the base
    strategy's script is the plan (the old path; ``LineMixin`` is then inert)."""

    name = "search"

    def __init__(self, scfg: SearchConfig | None = None, *, gd: "GameData | None" = None, executor: Any = None,
                 name: str | None = None, fork_executor: Any = None) -> None:
        from bloonsim.decision.arena import strategy_config

        self.scfg = scfg or SearchConfig()
        base = strategy_config(self.scfg.base)
        if not self.scfg.base_rushes:
            base = replace(base, rushes=(), rush_schedule=())
        super().__init__(base, gd=gd, name=name or f"search:{self.scfg.name}")
        self._executor = executor
        #: the kill / vulnerability finders' fork executor (None: from ``scfg.fork_workers`` at reset)
        self._forks: Any = fork_executor
        self._match: Any = None
        self._me: int | None = None
        #: a live runner's hook: called with the reaction actions of a decision as soon as the policy decided them,
        #: before the thinks run (those actions are then not returned by ``act``); None in the simulator
        self.early_submit: Any = None
        self._act_t0 = 0.0
        #: the replay dataset's opponent priors (``trace.dataset_tables.OpponentPriors``) or None: the anytime loop
        #: orders the opponent's plans by ``p_rush`` when set (decision/verdicts.py)
        self.priors: Any = None
        self.line_planner: Any = None
        if self.scfg.planner:
            from bloonsim.decision.planner import Planner

            self.line_planner = Planner(fallback=self.scfg.base, replan=self.scfg.planner_replan)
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
        self._defence: DefenceOrder | None = None
        self._danger_until = -1
        self._next_threat = 0
        self._next_kill = 0
        self._threat_busy = False
        self._kill_busy = False
        self._kill_sig: tuple | None = None
        self._threat_sig: tuple | None = None
        self._threat_safe = False
        self._threat_skips = 0
        self._kill_hot = False  # the last kill think found a robust or fragile kill (fork_priority "auto")
        self._cycle: Any = None  # forkpool.CycleBudget of the current decision cycle
        #: (tick, ((think, forks, ticks), ...)) per decision cycle that ran a finder think, in spending order
        self.cycle_log: list[tuple[int, tuple[tuple[str, int, int], ...]]] = []
        self.thinks: list[ThinkRecord] = []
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
        self.kill_gate_stats: dict[str, Any] = {"due": 0, "ran": 0, "ran_event": 0, "ran_sell": 0, "skipped": {},
                                                "found": 0, "sent": 0, "sent_sell": 0, "pending": 0,
                                                "pending_sent": 0, "pending_dropped": 0}
        #: the spending rules of DIAG_BR fixes 5 / 6 (DESIGN.md "Early defence rule", "Counter-rush race"): threat
        #: thinks under the early rule, failing plans it skipped, thinks whose every failing plan it skipped (no fix,
        #: no eco pause), fixes switched to a held base-plan step; race checks run, races won (verified), lost,
        #: unresolved, race kills sent, race re-forks
        self.spend_stats: dict[str, int] = {"early_thinks": 0, "early_skipped_plans": 0, "early_no_fix": 0,
                                            "early_plan_step": 0, "race_checks": 0, "race_won": 0, "race_lost": 0,
                                            "race_unresolved": 0, "race_sent": 0, "race_forks": 0}
        self._early_logged: set[tuple[int, str]] = set()  # (round, plan key): an early skip logged once per round

    def bind_match(self, match: Any, index: int) -> None:
        """Privileged handle (B4a): passed only to :func:`.belief.belief_from_match` (the scrubbed fork state) and
        :func:`.belief.audit_from_match` (diagnostics); no other code under ``bloonsim/decision/`` reads it
        (tests/decision/test_decision.py runs a headless match with a guarded handle). Everything a decision reads
        comes from the Observation (lives, powers, the waves on our track: ``own_field_sends``)."""
        self._match = match
        self._me = index

    def reset(self, info: "MatchInfo") -> None:
        if self.line_planner is not None:  # the line decides the build order: attach it before the step state
            self.line_planner.attach(self, info.map_name, rushes=self.scfg.base_rushes)
        super().reset(info)
        from bloonsim.decision.executor import InlineExecutor
        from bloonsim.decision.opponent import OpponentModel

        self._init_search_state()
        if self._executor is None:
            self._executor = InlineExecutor()
        gd = self._gd_()
        if self._forks is None:  # the finders' fork executor (decision/forkpool.py): in-process or the shared pool
            from bloonsim.decision.forkpool import executor_for

            self._forks = executor_for(self.scfg.fork_workers, gd, lookahead=self.scfg.fork_lookahead or None)
        if self.scfg.belief == "interval":
            from bloonsim.decision.belief import OpponentBelief

            self.model = OpponentBelief(gd, info.player, map_name=info.map_name, map_side=info.my_map_side)
        else:
            self.model = OpponentModel(gd, info.player)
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

    @property
    def searching(self) -> bool:
        return self._match is not None and (self.scfg.defence or self.scfg.attack)

    # ------------------------------------------------------------------ main entry
    def act(self, obs: "Observation") -> Sequence["Action"]:
        t0 = self._act_t0 = time.perf_counter()
        out = self._act(obs)
        dt = time.perf_counter() - t0
        if dt > 0.0 or out:
            self.act_wall.append(dt)
        rec = self._event_rec
        if rec is not None and rec["tick"] == obs.tick:
            rec["act_wall_ms"] = round(dt * 1000.0, 2)  # reporting only
        return out

    def _act(self, obs: "Observation") -> Sequence["Action"]:
        if self.info is None:
            raise RuntimeError("SearchPlayer.act called before reset")
        self._ingest(obs)
        if (self.rush is not None and self.model is not None and self._pre_wave is None
                and any(e[5] for e in obs.own_field_sends)):
            # the opponent's cash bound before the belief sees the new wave (rush-event record: reporting and tests)
            pay = getattr(self.model, "_payouts_between", None)
            self._pre_wave = (int(obs.tick), self._opp_cash_hi(),
                              int(pay(int(self.model.last_tick), int(obs.tick))) if pay is not None else -1)
        if self.model is not None:
            self.model.update(obs)
        if self.reactions is not None:
            self.reactions.observe(obs)  # every observation: the waves seen on our track (own_field_sends)
        if self.rush is not None:
            self.rush.observe(obs, self._opp_income())
        if self.verdicts is not None:
            self.verdicts.observe(obs)  # every observation: the opponent waves seen on our track (threat signature)
        if obs.match_over or obs.tick < self._next_think:
            return ()
        self._next_think = obs.tick + max(1, self.cfg.think_every_ticks)
        react: list[Any] = []
        early = False
        self._react_now = ()
        self._react_spend = 0.0
        react_costs: list[float] = []
        if self.searching:
            try:
                self._apply_due(obs, skip="kill")  # M3: kill dues after the event detection (they may be gated)
                # order on a rush event (DESIGN.md "Rush events and reaction cadence"): 1. the armed reactions fire
                # on this decision (the policy saw the wave: no think is waited for); 2. the vulnerability re-check
                # against the wave on the field; 3. the kill think on the opponent's lowered cash
                react = self._react(obs)  # before the think: the forks copy the policy's memory as of now
                if react:  # what the reaction's purchases cost (I3: out of this decision's kill think and budget)
                    towers = {t.id: t for t in self._my_towers(obs)}
                    react_costs = [float(self._action_cost(obs, a, towers) or 0.0) for a in react]
                    self._react_spend = sum(react_costs)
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
                    self._event_rec["react_wall_ms"] = round((time.perf_counter() - self._act_t0) * 1000.0, 2)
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
                self._counter_step(obs)
                self._kill_pending_step(obs)
            except Exception as e:  # noqa: BLE001 - robustness: the plan goes on without the search
                from bloonsim.decision.forkpool import ForkPoolError

                if isinstance(e, ForkPoolError):
                    raise  # hard failure: a fork needed the Python engine, a worker died, a stale build
                self._note(f"tick {obs.tick}: search failed: {type(e).__name__}: {e}")
                self.orders.append(f"t{obs.tick} search_error {type(e).__name__}")
        if self.scfg.checkpoint_reserve and self._match is not None:
            try:
                self._checkpoint_think(obs)
            except Exception as e:  # noqa: BLE001 - robustness: no reserve rather than no player
                self._note(f"tick {obs.tick}: checkpoints failed: {type(e).__name__}: {e}")
        budget = _Budget(float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending))
        out: list[_Pending] = []
        self._update_alert(obs)
        responding = False
        if self.reactions is not None and self.searching:
            # the reaction policy replaces the scripted power reflexes (one policy for forks and play, B3); while
            # it responds to a rush, eco and builds pause (the forks assume no other spending)
            costs = react_costs if len(react_costs) == len(react) else [0.0] * len(react)
            out.extend(_Pending(a, obs.tick, "react", cost=c) for a, c in zip(react, costs))
            budget.spend(sum(costs))  # the reaction's purchases go first (they are stamped first)
            responding = self.reactions.responding_at(obs.tick)
        else:
            self._powers(obs, out)
        defending = self._defence_orders(obs, budget, out) or responding  # survival first
        holding = self._kill_orders(obs, budget, out)
        if not holding:
            if not responding:
                self._rush(obs, budget, out)
            if not defending:
                self._build(obs, budget, out)
            if not defending and obs.tick > self._danger_until:
                if self.scfg.checkpoint_reserve:
                    budget.reserve += self._checkpoint_reserve(obs)  # R(t): eco only above it (B2)
                budget.reserve += self._kill_pending_reserve(obs)  # a kill waiting for one payout (capped)
                self._eco(obs, budget, out)
        self._bananas(obs, out)
        self._pending.extend(out)
        log = self._spend_log
        log.extend((obs.tick, float(p.cost), p.kind) for p in out if p.cost > 0)
        if log and log[0][0] < obs.tick - 1800:
            self._spend_log = [x for x in log if x[0] >= obs.tick - 1800]
        self.stats["issued"] += len(out)
        for p in out:
            self.stats["by_kind"][p.kind] = self.stats["by_kind"].get(p.kind, 0) + 1
        if early:  # already handed to the runner (early_submit)
            return tuple(p.action for p in out if p.kind != "react")
        return tuple(p.action for p in out)

    # ------------------------------------------------------------------ thinks
    def _belief(self, consumer: str = "vuln") -> Any:
        """The belief state of this decision; ``consumer`` "kill" funds the opponent (the kill finder's defender)
        with the cash upper bound (I4, :func:`.belief.build_belief`)."""
        from bloonsim.decision.belief import belief_from_match

        return belief_from_match(self._match, self._gd_(), self._me, self.model, self.scfg,
                                 own_pending=self._react_now, consumer=consumer)

    def _audit(self) -> None:
        from bloonsim.decision.belief import audit_from_match

        audit_from_match(self.model, self._match)

    def _record(self, kind: str, obs: "Observation", n0: int, outcome: str, t0: float) -> None:
        st = self._executor.stats
        hist = st.history[n0:]
        self.thinks.append(ThinkRecord(kind=kind, tick=obs.tick, round=obs.round, forks=sum(b.jobs for b in hist),
                                       ticks=sum(b.ticks for b in hist),
                                       max_fork_ticks=max((b.max_ticks for b in hist), default=0),
                                       wall_s=time.perf_counter() - t0, outcome=outcome))

    def _think(self, obs: "Observation", event: Any = None) -> None:
        """The thinks due in this decision cycle, in the order of ``forkpool.think_order`` (``fork_priority``),
        sharing one fork / tick budget (``fork_cycle_forks`` / ``fork_cycle_ticks``; DESIGN.md "Fork executor and
        budgets"). ``event``: a rush event at this decision (:meth:`_rush_event`): both thinks run now, whatever
        their timers, signatures and pending results say (an event think supersedes a pending periodic result), the
        vulnerability re-check first."""
        from bloonsim.decision.forkpool import CycleBudget, think_order

        cfg = self.scfg
        self._cycle = CycleBudget(max_forks=cfg.fork_cycle_forks or None, max_ticks=cfg.fork_cycle_ticks or None)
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
        c = self._counter
        if (event is None and c is not None and not c["verified"] and not c.get("checking")
                and cfg.defence and cfg.vuln_finder
                and (c.get("checked_at") is None or obs.tick - c["checked_at"] >= cfg.latency_ticks)):
            # a counter-rush waits for a verdict that we survive: the survival re-check of the field, first in the
            # cycle (at once, then at most every latency_ticks)
            c["checking"], c["checked_at"] = True, obs.tick
            self._vuln_think(obs, c["event"], survive=True)
        for kind in think_order(cfg.fork_priority, kill_hot=self._kill_hot, at_risk=at_risk,
                                rush_event=event is not None):
            if kind == "threat":
                self._threat_step(obs, event)
            else:
                self._kill_step(obs, event)
        # the cycle's spending goes to cycle_log in _act, after the anytime loop (decision/verdicts.py) spent too

    def _threat_step(self, obs: "Observation", event: Any = None) -> None:
        cfg = self.scfg
        gd = self._gd_()
        me = obs.player
        dt = self._dt()
        kind = self._regime_kind()
        if kind != getattr(self, "_regime_seen", None):
            # the cash model switched regime (DESIGN 9.1): into "banking" the vulnerability check is due now (its skip
            # signature and the kill gate's carry the regime, so neither reuses a verdict from the other regime)
            if getattr(self, "_regime_seen", None) is not None and kind.endswith("banking"):
                self._next_threat = min(self._next_threat, obs.tick)
            self._regime_seen = kind
        if cfg.vuln_finder and self._cycle.exhausted:
            return  # the cycle's budget went to the kill think: the threat think runs at the next act
        if event is not None and cfg.defence and cfg.vuln_finder and not self._threat_busy:
            self._vuln_think(obs, event)  # the re-check against the wave on the field, now
            self._threat_busy = True
            self._next_threat = obs.tick + int(round(cfg.threat_period_s / dt))
            return
        if (cfg.defence and cfg.vuln_finder and not self._threat_busy and obs.round >= cfg.threat_from_round
                and obs.tick >= self._next_threat and not self._skip_threat(obs)):
            self._vuln_think(obs)
            self._threat_busy = True
            self._next_threat = obs.tick + int(round(cfg.threat_period_s / dt))
        elif (cfg.defence and not cfg.vuln_finder and not self._threat_busy and obs.round >= cfg.threat_from_round
                and obs.tick >= self._next_threat and not self._skip_threat(obs)):
            from bloonsim.decision.search import fix_search, threat_check

            t0 = time.perf_counter()
            n0 = len(self._executor.stats.history)
            belief = self._belief()
            self._audit()
            opp_cash = self.model.cash_hi(cfg.opp_cash_margin, cfg.opp_cash_abs)
            rep = threat_check(belief, gd, me, cfg, self._executor, opp_cash=opp_cash,
                               opp_income=self.model.income_hi(belief))
            fix = None
            outcome = "safe " + ",".join(f"{e.result.reason}:{e.result.ticks_run}" for e in rep.evaluated)
            self._threat_safe = rep.safe
            if not rep.safe:
                cands = self._defence_candidates(obs, belief)
                fix = fix_search(belief, gd, me, cfg, self._executor, rep, cands)
                outcome = (f"break:{rep.failing[0].option.key}:lost{rep.failing[0].lost(me)}"
                           + (":unresolved" if rep.failing[0].unresolved else "")
                           + (f" ({rep.unresolved} unresolved)" if rep.unresolved else "") + " -> "
                           + (f"fix {fix.choice.label} ${fix.choice.cost:.0f} held={fix.held_all}"
                              if fix.choice else "no fix"))
            self._record("threat", obs, n0, outcome, t0)
            self._due.append(_Due(obs.tick + cfg.latency_ticks, "threat", (rep, fix)))
            self._threat_busy = True
            self._next_threat = obs.tick + int(round(cfg.threat_period_s / dt))

    def _kill_step(self, obs: "Observation", event: Any = None) -> None:
        cfg = self.scfg
        gd = self._gd_()
        me = obs.player
        dt = self._dt()
        if cfg.kill_finder and self._cycle.exhausted:
            return  # the cycle's budget went to the threat think: the kill think runs at the next act
        ev = event is not None and cfg.kill_finder  # a rush event: the opponent just spent, think now
        if (cfg.attack and (ev or not self._kill_busy) and self._kill is None and obs.round >= cfg.kill_from_round
                and (ev or obs.tick >= self._next_kill)):
            # our cash: pending purchases and this decision's reaction purchases left out (I3: a buy reaction issued in
            # this act is not pending yet)
            cash = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending) - self._react_spend
            sig = self._kill_signature(obs, cash)
            gate = None
            st = self.kill_gate_stats
            st["due"] += 1
            if cfg.kill_finder and cfg.kill_gate == "cheapest":  # DESIGN.md "Kill gate"
                belief = self._belief("kill")
                gate = self._kill_gate_check(obs, belief, cash)
                run = gate.run
            else:
                belief = None
                run = cash >= cfg.kill_min_cash and (ev or sig != self._kill_sig)
                if not run:
                    gate_skip = "cash" if cash < cfg.kill_min_cash else "signature"
                    st["skipped"][gate_skip] = st["skipped"].get(gate_skip, 0) + 1
            if run:
                st["ran"] += 1
                st["ran_event"] += 1 if ev else 0
                t0 = time.perf_counter()
                belief = belief if belief is not None else self._belief("kill")
                if cfg.kill_finder:
                    res = self._kill_finder_think(obs, belief, cash, gate)
                    lethal = res.kill
                    if self.verdicts is not None:  # the think's verdicts seed the cache (they apply with its result)
                        self._seed_kill(obs, res, obs.tick + (cfg.rush_latency_ticks if ev else cfg.latency_ticks),
                                        periodic=not ev)
                    outcome = (f"lethal {res.best.plan.key} ${res.best.cost:.0f}" if res.best is not None
                               else "already dying" if res.verdict == "already"
                               else f"{res.verdict} ({res.forks} forks, {res.pruned} pruned, {res.unresolved} "
                                    f"unresolved{', exhausted' if res.exhausted else ''})")
                    wall = time.perf_counter() - t0
                    self.thinks.append(ThinkRecord(kind="kill", tick=obs.tick, round=obs.round, forks=res.forks,
                                                   ticks=res.ticks,
                                                   max_fork_ticks=max((v.ticks for v in res.evaluated), default=0),
                                                   wall_s=wall, outcome=outcome,
                                                   cash_regime=getattr(self, "_kill_regime", "")))
                    if ev:
                        rec = self._event_rec
                        if rec is not None:
                            rec.update(kill_think_tick=obs.tick, kill_wall_ms=round(wall * 1000.0, 2),
                                       kill_verdict=res.verdict, kill_forks=res.forks,
                                       kill_ready=obs.tick + cfg.rush_latency_ticks)
                        kind = "counter" if cfg.counter_rush else "kill"
                        self._due.append(_Due(obs.tick + cfg.rush_latency_ticks, kind, (res, event)
                                              if kind == "counter" else res))
                    else:
                        self._due.append(_Due(obs.tick + cfg.latency_ticks, "kill", res))
                else:
                    from bloonsim.decision.search import kill_check

                    n0 = len(self._executor.stats.history)
                    rep = kill_check(belief, gd, me, cfg, self._executor, cash=cash,
                                     income=float(obs.me.income or 0.0))
                    lethal = rep.lethal
                    outcome = (f"lethal {rep.option.key} ${rep.option.cost:.0f}" if rep.lethal
                               else "already dying" if rep.already
                               else f"no kill (max dmg {rep.max_damage}, {rep.unresolved} unresolved)")
                    self._record("kill", obs, n0, outcome, t0)
                    self._due.append(_Due(obs.tick + cfg.latency_ticks, "kill", rep))
                self._kill_busy = True
                self._kill_sig = None if lethal else sig
            self._next_kill = obs.tick + int(round(cfg.kill_period_s / dt))

    def _kill_gate_sig(self, obs: "Observation") -> tuple:
        """What invalidates the kill gate's "not a kill" verdicts: the round, the opponent's board and lives, the
        powers they used (visible banners), their cash bound (25 % steps: their sell-and-upgrade reaction) and the
        cash model's regime (``eco`` / ``banking``: the defender's cash in the forks)."""
        towers = tuple(sorted((t.type_name, t.p1, t.p2) for t in (obs.opponent_board.towers or ())))
        lives = obs.opponent.lives
        if lives is None and self.model is not None:
            lives = self.model.lives
        sig: tuple = (obs.round, towers, lives)
        if self.model is not None:
            ocash = self.model.cash_hi(self.scfg.opp_cash_margin, self.scfg.opp_cash_abs)
            sig += (len(getattr(self.model, "activations", ())), int(math.log(max(ocash, 1.0)) / math.log(1.25)),
                    self._regime_kind())  # eco -> banking: the defender may hold the worst case, re-fork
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
        from bloonsim.decision.rushes import cash_available, lattice_for_state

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
        first = lattice_for_state(belief, me, gd, cash=cash, income=income, horizon_s=cfg.kill_horizon_s, **kw)
        h_now = secs_to_ticks(cfg.kill_horizon_s)
        tick = int(first.view.tick)
        nxt = next((p for p in first.pays if p >= tick + h_now), None)
        horizon = cfg.kill_horizon_s
        if cfg.kill_pending_reserve and nxt is not None:
            horizon = max(horizon, (nxt + 2 - tick) / 60.0)  # the next payout is spendable from its tick + 1

        def lattice_for(c: float) -> Any:
            if c == cash and horizon == cfg.kill_horizon_s:
                return first
            return lattice_for_state(belief, me, gd, cash=c, income=income, horizon_s=horizon, **kw)

        eco = tuple(self.cfg.defence.economy_towers) + ("MonkeyBank",)
        sells = sell_values(belief, gd, me, eco) if cfg.kill_gate == "cheapest" else []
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
        if res_gate.reason == "run_sell":
            st["ran_sell"] += 1
        return res_gate

    def _offset_budget(self) -> float:
        """The threat budgets' multiplier: ``threat_offset_budget`` when the start offsets go beyond 0, else 1."""
        from bloonsim.decision.vulnfinder import parse_offsets

        cfg = self.scfg
        return float(cfg.threat_offset_budget) if len(parse_offsets(cfg.threat_start_offsets)) > 1 else 1.0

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
        return dict(reaction_delay=int(delay), places=bool(cfg.kill_defender_places),
                    defender_forks=int(cfg.kill_defender_forks), defender_towers=tuple(towers))

    def _kill_finder_think(self, obs: "Observation", belief: Any, cash: float, gate: Any = None) -> Any:
        """The kill check on the rush lattice and the exact kill finder (``SearchConfig.kill_finder``): every
        affordable plan at our round against the opponent's board in the belief, their reactions modelled from
        the belief's power trackers (derived from the activations seen). Logs every evaluated plan. ``gate``: the
        kill gate's check (its plans, lattice and attacker cash; the verdicts are recorded in the gate)."""
        from bloonsim.decision.killfinder import KillBudget, find_kill
        from bloonsim.decision.rushes import lattice_for_state

        cfg = self.scfg
        gd = self._gd_()
        me = obs.player
        rec = self._event_rec
        if rec is not None and rec.get("tick") == obs.tick:
            # the opponent's cash in the forks (their reactions: sell-and-upgrade) as the plans are enumerated: the
            # belief's bound after it saw the wave (reporting / tests)
            rec["opp_cash_kill"] = round(float(belief.players[1 - me].cash), 2)
        if gate is not None:
            lat, plans = gate.lattice, gate.plans
        else:
            lat = lattice_for_state(belief, me, gd, cash=cash, income=float(obs.me.income or 0.0),
                                    spacing_options=cfg.kill_finder_spacings, horizon_s=cfg.kill_horizon_s,
                                    max_pairs=cfg.kill_finder_pairs)
            plans = lat.plans(cfg.kill_finder_plans)
        forks, ticks = self._cycle.grant(max(1, cfg.kill_finder_forks),
                                         cfg.kill_finder_ticks if cfg.kill_finder_ticks > 0 else None)
        bud = KillBudget(max_forks=forks, max_ticks=ticks,
                         refine_forks=cfg.kill_finder_refine, robust=cfg.kill_finder_robust,
                         prune_margin=cfg.kill_finder_prune if cfg.kill_finder_prune >= 0 else None)
        reactions = tuple(r.strip() for r in cfg.kill_finder_reactions.split(",") if r.strip())
        res = find_kill(belief, 1 - me, plans, bud, gd=gd, sim_s=cfg.kill_sim_s, lives_margin=cfg.kill_finder_margin,
                        reactions=reactions, assume_ready=cfg.kill_finder_assume_ready,
                        strip_attacker=cfg.strip_other, expand=lat.siblings, executor=self._forks,
                        escalate=cfg.fork_escalate, **self._defender_model(obs),
                        attacker_cash=gate.attacker_cash if gate is not None else None)  # our true cash: own pending
        # purchases are in the belief and pay in the fork; the lattice plans with what is left of the cash (plus
        # the eco towers' sell value for a gate's sell-funded plans)
        if gate is not None:
            res.funding = dict(gate.funding)
            self._kill_gate.record(res)
        if res.kill:
            self.kill_gate_stats["found"] += 1
        self._cycle.spend("kill", res.forks, res.ticks)
        self._kill_hot = res.verdict in ("kill", "fragile")  # fork_priority "auto": a kill is within reach
        from bloonsim.decision.bounds import live_regime

        self._kill_regime = live_regime(self.model, cfg)  # the defender's cash in the forks (reports only)
        head = {"tick": obs.tick, "round": obs.round, "cash": round(cash, 2), "think": res.verdict,
                "opp_lives": res.lives, "plans_total": res.plans_total, "cash_regime": self._kill_regime}
        for v in res.evaluated:
            if len(self.kill_trace) >= cfg.kill_trace_max:
                break
            self.kill_trace.append({**head, **v.as_dict()})
        return res

    # ------------------------------------------------------------------ vulnerability finder and reactions (B3)
    def _make_reaction_policy(self, me: int) -> Any:
        from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy

        cfg = self.scfg
        kinds = {k.strip() for k in cfg.react_kinds.split(",") if k.strip()}
        rc = ReactionConfig.from_script(
            self.cfg, live_policy=True,  # bounds.json power_policy: power scarcity, eco stream in the forks
            delay_ticks=int(round(cfg.react_delay_s / self._dt())), min_rbe=float(cfg.react_min_rbe),
            window_s=float(cfg.react_window_s), on_leak=bool(cfg.react_on_leak), powers="powers" in kinds,
            sell_buy="sell_buy" in kinds, buys="buys" in kinds, targeting="targeting" in kinds,
            abilities="abilities" in kinds, eco_types=tuple(self.cfg.defence.economy_towers) + ("MonkeyBank",))
        return ReactionPolicy(self._gd_(), me, rc)

    def _react(self, obs: "Observation") -> list[Any]:
        """One live decision of the reaction policy (the same ``decide`` the forks run)."""
        if self._dec_last is not None and obs.tick > self._dec_last:
            self._dec_period = obs.tick - self._dec_last
        self._dec_last = obs.tick
        if self.reactions is None:
            return []
        before = len(self.reactions.log)
        acts = self.reactions.live(obs)
        for entry in self.reactions.log[before:]:
            if not entry.what.startswith("arm"):
                self.orders.append(f"t{entry.tick} r{obs.round} react {entry.what}")
        if acts:
            span = int(round(self.scfg.react_window_s / self._dt()))
            for rec in self.rush_events[-4:]:
                if rec.get("reaction_tick") is None and rec["first_tick"] <= obs.tick <= rec["tick"] + span:
                    rec["reaction_tick"] = obs.tick
                    rec["reaction"] = ",".join(type(a).__name__ for a in acts)
        return acts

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

    def _hold_kill(self, obs: "Observation", res: Any, event: Any) -> None:
        """A kill found while (or right after) the opponent rushed us: a counter-rush, sent once the defence
        verdict on the field for ``event`` says held (:meth:`_counter_step`)."""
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
            self._kill = self._order_from_plan(res.best.plan, obs.tick)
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
        """A spending-policy value: the ``SearchConfig`` field, None = ``decision/bounds.json`` ``spend_policy``."""
        v = getattr(self.scfg, key)
        if v is None or v == "":
            from bloonsim.decision.bounds import load_bounds

            v = load_bounds().get("spend_policy", {}).get(key, 0)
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
        always qualifies."""
        from dataclasses import replace

        from bloonsim.decision.vulnfinder import NOT_HELD

        rnd = self._spend_policy("early_defence_round")
        if rnd <= 0 or int(obs.round) >= rnd:
            return None
        cash, income = self._opp_estimate(opp_cash)
        now = int(obs.tick)
        pay = getattr(self.model, "_payouts_between", None)
        keep: list[Any] = []
        skipped: list[tuple[str, str]] = []
        for v in rep.failing:
            p = v.plan
            if p.spacing == "seen":
                keep.append(v)
                continue
            if v.verdict not in ("dead", "broken"):
                skipped.append((p.key, f"{v.verdict}: no loss beyond the leak tolerance shown"))
                continue
            last = max((int(t) for t in p.purchase_ticks), default=now)
            n = min(1, int(pay(now, last)) if pay is not None and last > now else 0)
            budget = cash + income * n
            if float(p.cost) > budget + 1e-6:
                skipped.append((p.key, f"${p.cost:.0f} > the opponent's estimate ${cash:.0f} + {n} payout of "
                                       f"${income:.0f}"))
                continue
            keep.append(v)
        if not skipped:
            return {"rep": rep, "skipped": []}
        kept = {id(v) for v in keep}
        sub = replace(rep, vulns=[v for v in rep.vulns if v.verdict not in NOT_HELD or id(v) in kept]) if keep \
            else None
        return {"rep": sub, "skipped": skipped}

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
        catalogue purchase (``fix_with_reactions`` only discounts plan steps). Returns (fix, switched)."""
        from dataclasses import replace

        if fix is None:
            return fix, False
        by_label = {c.label: c for c in cands}
        held = sorted((cost, label, lost) for label, cost, ok, lost in fix.table
                      if ok and getattr(by_label.get(label), "kind", "") == "plan")
        if not held:
            return fix, False
        cost, label, lost = held[0]
        if fix.choice is not None and fix.choice.label == label:
            return fix, False
        return replace(fix, choice=by_label[label], held_all=True, lives_lost=lost), True

    def _race_kill_tick(self, race: dict[str, Any], send_tick: int) -> int:
        """The opponent's death tick in the kill's fork, shifted by the delay from the kill think to ``send_tick``."""
        return int(race["K"]) + max(0, int(send_tick) - int(race["res_tick"]))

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
        lower bound."""
        from bloonsim.decision.vulnfinder import VulnForker

        cfg = self.scfg
        res = self._counter["res"]
        k = getattr(res.best, "death_tick", None)
        out: dict[str, Any] = {"K": k, "res_tick": int(res.tick), "D": None, "exact": True, "resolved": False,
                               "why": "", "forks": 0, "ticks": 0}
        if k is None:
            out["why"] = "the kill's fork has no death tick"
            return out
        if not rep.complete:
            out["why"] = f"survive check incomplete ({len(rep.unjudged)} of {rep.plans_total} plans unjudged)"
            return out
        margin = self._spend_policy("counter_rush_race_margin_ticks")
        cut = self._race_kill_tick(out, obs.tick + cfg.latency_ticks + period) + margin  # K at the earliest send
        deaths: list[tuple[int, bool]] = []
        refine: list[tuple[int, Any]] = []
        for v in rep.failing:
            o = v.outcome or v.base
            if v.verdict == "dead" and o is not None and o.death_tick is not None:
                deaths.append((int(o.death_tick), True))
            elif v.verdict == "broken" and o is not None and int(o.end_tick) >= cut:
                deaths.append((int(o.end_tick), False))
            elif v.verdict in ("dead", "broken"):
                refine.append((int(o.end_tick) if o is not None else int(obs.tick), v))
            else:
                out["why"] = f"{v.plan.key} {v.verdict}"
                return out
        if deaths and min(deaths)[0] < cut:  # a fork already died before K + margin: lost without re-forks
            refine = []
        if len(refine) > max(0, int(cfg.counter_rush_race_forks)):
            out["why"] = f"{len(refine)} plans to re-fork (cap {cfg.counter_rush_race_forks})"
            return out
        if refine:
            vf = VulnForker(belief, me, self._gd_(), sim_s=sim_s, attacker_cash=opp_cash, tolerance=1 << 30,
                            next_decision=obs.tick + period, period=period, stamp_delay=cfg.react_stamp_ticks,
                            strip_attacker=cfg.strip_other, executor=self._forks)
            vf.allowance = 0
            try:
                for _, v in sorted(refine, key=lambda x: (x[0], x[1].plan.key)):
                    o = vf.fork(vf.vuln_job(v.plan, self.reactions.fork_copy(), set_key="race", end_tick=cut,
                                            allowance=0))
                    if len(self.vuln_trace) < cfg.vuln_trace_max:
                        self.vuln_trace.append({"tick": obs.tick, "round": obs.round, "mode": "race",
                                                "plan": v.plan.key, "cost": round(v.plan.cost, 2), **o.as_dict()})
                    if o.verdict == "error":
                        out["why"] = f"{v.plan.key} race fork error"
                        break
                    if o.verdict == "dead" and o.death_tick is not None:
                        deaths.append((int(o.death_tick), True))
                        break  # dies before K + margin: the race is lost
                    deaths.append((max(int(o.end_tick), cut), False))  # alive at the cut: D >= K + margin
            finally:
                out["forks"], out["ticks"] = vf.forks, vf.ticks
                vf.close()
            if out["why"]:
                return out
        out["resolved"] = True
        if deaths:
            out["D"], out["exact"] = min(deaths)
        return out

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

        return vuln_tolerance(self.scfg, int(obs.round), int(obs.me.lives or 0))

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
        nor buys anything: it only clears the counter-rush."""
        from bloonsim.decision.vulnfinder import (VulnBudget, VulnForker, find_vulnerabilities, fix_with_reactions,
                                                  opponent_plans)

        cfg = self.scfg
        gd = self._gd_()
        me = obs.player
        t0 = time.perf_counter()
        belief = self._belief()
        self._audit()
        from bloonsim.decision.bounds import boost_mode, live_cash, live_regime

        opp_cash = live_cash(self.model, cfg)  # SearchConfig.cash_bound (decision/bounds.py)
        regime = live_regime(self.model, cfg)  # reports only: eco / banking:<payouts> (measured: prefix)
        plans = opponent_plans(belief, me, gd, cash=opp_cash, income=self.model.income_hi(belief), belief=self.model,
                               spacing_options=cfg.vuln_spacings, max_plans=cfg.vuln_plans,
                               max_variants=cfg.vuln_variants, max_pairs=cfg.vuln_pairs,
                               horizon_s=cfg.threat_horizon_s, boost=boost_mode(cfg),
                               minimal=True)  # the single MOAB / BFB / ZOMG plans always (DIAG_BR fix 8)
        cands = self._defence_candidates(obs, belief)
        tol = self._tolerance(obs)  # the leak table (bounds.json unless SearchConfig.leak_tolerance_lives is set)
        if survive:
            tol = max(0, int(obs.me.lives or 0) - int(cfg.counter_rush_min_lives))
        period = max(1, int(self._dec_period))
        latency = cfg.rush_latency_ticks if event is not None else cfg.latency_ticks
        sim_s = cfg.threat_sim_s
        forker = None
        if event is not None:
            field, sim_s = self._field_plan(belief, me, event)
            plans = [field, *plans]
            cash_now = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)
            cands = [c for c in cands if c.cost <= cash_now]
        common = dict(gd=gd, opp_cash=opp_cash, sim_s=sim_s, armed_from=obs.tick + latency,
                      next_decision=obs.tick + period, period=period, stamp_delay=cfg.react_stamp_ticks,
                      strip_attacker=cfg.strip_other)
        mult = self._offset_budget()
        forks, ticks = self._cycle.grant(max(1, int(round(cfg.vuln_forks * mult))),
                                         int(round(cfg.vuln_ticks * mult)) if cfg.vuln_ticks > 0 else None)
        bud = VulnBudget(max_forks=forks, max_ticks=ticks, max_pairs=cfg.vuln_reaction_pairs,
                         baseline=event is None)
        if event is not None:
            forker = VulnForker(belief, me, gd, sim_s=sim_s, attacker_cash=opp_cash, tolerance=tol,
                                next_decision=obs.tick + period, period=period, stamp_delay=cfg.react_stamp_ticks,
                                strip_attacker=cfg.strip_other, executor=self._forks, escalate=cfg.fork_escalate)
            forker.allowance = 0 if survive else self._last_baseline_lost
        default =tuple(k.strip() for k in cfg.react_default.split(",") if k.strip())
        leaks = None
        if event is not None and not survive and self._last_baseline is not None:
            # M1: the last periodic baseline's natural leaks from now on, relative to this think (each plan is
            # allowed those before its horizon ends; the flat allowance stays the fallback)
            # (b0, not t0: t0 is the think's wall-clock start; reusing it made the event thinks' wall_s a tick count)
            b0, lk = self._last_baseline
            before = max((n for t, n in lk if b0 + t < obs.tick), default=0)
            leaks = tuple((b0 + t - obs.tick, n - before) for t, n in lk if b0 + t >= obs.tick)
        try:
            rep = find_vulnerabilities(belief, me, plans, self.reactions, bud, tolerance=tol, candidates=cands,
                                       default_armed=default, gate_frac=cfg.react_gate_frac, executor=self._forks,
                                       escalate=cfg.fork_escalate, forker=forker, live_armed=survive,
                                       baseline_leaks=leaks, start_offsets=cfg.threat_start_offsets,
                                       **self._trigger_args(obs, event, plans), **common)
        finally:
            if forker is not None:
                forker.close()
        if event is None:
            self._last_baseline_lost = rep.baseline_lost
            self._last_baseline = (int(obs.tick), tuple(rep.baseline_leaks))
        elif not survive:
            rep.baseline_lost = self._last_baseline_lost
        self._cycle.spend("threat", rep.forks, rep.ticks)
        if self.verdicts is not None and not survive:  # the think's forked verdicts seed the cache
            self._seed_threat(obs, rep, obs.tick + latency, periodic=event is None)
        fix = None
        early = self._early_defence(obs, rep, opp_cash) if rep.failing and not survive else None
        fix_rep = rep if early is None else early["rep"]  # the early rule: only the plans a fix may be bought for
        if early is not None:
            self._log_early(obs, early)
        if fix_rep is not None and fix_rep.failing and cands and not survive:
            fix_forks, _ = self._cycle.grant(cfg.vuln_fix_forks, None)
            fix = fix_with_reactions(belief, me, fix_rep, self.reactions, cands, threats=cfg.fix_threats,
                                     plan_discount=cfg.fix_plan_discount, max_forks=fix_forks,
                                     executor=self._forks, **common)
            n_worst = min(max(1, cfg.fix_threats), sum(1 for v in fix_rep.failing if v.verdict != "error"))
            self._cycle.spend("fix", len(fix.table) * n_worst, 0)
            if early is not None:
                fix, switched = self._prefer_plan_step(fix, cands)
                if switched:
                    self.spend_stats["early_plan_step"] += 1
                    self.orders.append(f"t{obs.tick} r{obs.round} early-defence prefer {fix.choice.label} "
                                       f"${fix.choice.cost:.0f} (a held base-plan step over a catalogue purchase)")
        early_accept = early is not None and early["rep"] is None  # every failing plan skipped: no fix, no pause
        race = None
        if (survive and not rep.safe and cfg.counter_rush_race and self.reactions is not None
                and self._counter is not None and self._counter["event"].tick == event.tick
                and not self._counter.get("race_done")):
            race = self._race_deaths(obs, belief, me, rep, sim_s=sim_s, opp_cash=opp_cash, period=period)
            self._counter["race_done"] = race["resolved"]  # a resolved race is run once per counter-rush
            self.spend_stats["race_checks"] += 1
            self.spend_stats["race_forks"] += race["forks"]
            self._cycle.spend("threat", race["forks"], race["ticks"])
        head = {"tick": obs.tick, "round": obs.round, "opp_cash": round(opp_cash, 2), "armed": rep.armed_key,
                "safe": rep.safe, "baseline_lost": rep.baseline_lost, "tolerance": tol, "cash_regime": regime,
                "mode": "survive" if survive else "hold" if event is not None else "periodic"}
        if event is not None:
            head["rush_event"] = event.tick
        for rec in rep.trace:
            if len(self.vuln_trace) >= cfg.vuln_trace_max:
                break
            self.vuln_trace.append({**head, **rec})
        if not survive:
            self._threat_safe = rep.safe
        worst = rep.failing[0] if rep.failing else None
        lives_left = min(((v.outcome or v.base).lives_before - (v.outcome or v.base).lives_lost
                          for v in rep.vulns if (v.outcome or v.base) is not None), default=int(obs.me.lives or 0))
        outcome = (f"armed {rep.armed_key}; " + ("safe" if rep.safe else
                   f"unresolved ({len(rep.unjudged)} of {rep.plans_total} plans unjudged: budget)"
                   if worst is None else
                   f"break:{worst.plan.key}:{worst.verdict} ({len(rep.failing)} failing) -> "
                   + (f"fix {fix.choice.label} ${fix.choice.cost:.0f} held={fix.held_all}"
                      if fix is not None and fix.choice is not None else
                      "early-defence accept: no plan beyond tolerance and affordable" if early_accept else "no fix"))
                   + (f" [early-defence: {len(early['skipped'])} of {len(rep.failing)} failing skipped]"
                      if early is not None and early["skipped"] and not early_accept else "")
                   + (f" [rush event t{event.tick}]" if event is not None else "")
                   + (f" [survive check: >= {lives_left} lives left]" if survive else "")
                   + ((f" [race: K {race['K']} D {race['D']}{'' if race['exact'] else '+'}]" if race["resolved"]
                       else f" [race unresolved: {race['why']}]") if race is not None else ""))
        wall = time.perf_counter() - t0
        self.thinks.append(ThinkRecord(kind="threat", tick=obs.tick, round=obs.round, forks=rep.forks, ticks=rep.ticks,
                                       max_fork_ticks=max((t.get("ticks", 0) for t in rep.trace), default=0),
                                       wall_s=wall, outcome=outcome, cash_regime=regime))
        if event is not None:
            fv = next((v for v in rep.vulns if v.plan.spacing == "seen"), None)
            rec = self._event_rec if self._event_rec is not None and self._event_rec.get("tick") == obs.tick else None
            if rec is None and self._counter is not None and self._counter.get("rec") is not None:
                rec = self._counter["rec"]  # a counter-rush re-check: the event's record
            if rec is not None:
                rec.setdefault("vuln", []).append({
                    "tick": obs.tick, "wall_ms": round(wall * 1000.0, 2), "forks": rep.forks,
                    "field": fv.verdict if fv is not None else None,
                    "field_lost": (fv.outcome or fv.base).lives_lost if fv is not None and (fv.outcome or fv.base)
                    else None, "safe": rep.safe, "armed": rep.armed_key, "tolerance": tol,
                    "fix": fix.choice.label if fix is not None and fix.choice is not None else None,
                    "ready": obs.tick + latency, "mode": "survive" if survive else "hold",
                    "lives_left": lives_left})
        if survive:
            self._due.append(_Due(obs.tick + latency, "survive", (rep, event, lives_left, race)))
            return
        self._due.append(_Due(obs.tick + latency, "vuln", (rep, fix, event, tol, early_accept)))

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
        tb = next((p for p in (obs.me.powers or ()) if p.power == self.cfg.power_names.tower_boost), None)
        cash = self.model.cash_hi(cfg.opp_cash_margin, cfg.opp_cash_abs)
        sig = (obs.round, tuple(sorted((t.type_name, t.p1, t.p2) for t in self._my_towers(obs))),
               int(obs.me.lives or 0) // 10, bool(tb and tb.uses_left > 0 and tb.ready_in <= 0),
               int(math.log(max(cash, 1.0)) / math.log(1.10)), self._regime_kind())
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
        bb = next((p for p in (obs.me.powers or ()) if p.power == self.cfg.power_names.bloon_boost), None)
        towers = tuple(sorted((t.type_name, t.p1, t.p2) for t in (obs.opponent_board.towers or ())))
        # the HUD value (VisibilityConfig.opponent_lives, EXACT by default); hidden: the last value seen
        lives = obs.opponent.lives
        if lives is None and self.model is not None:
            lives = self.model.lives
        sig = (obs.round, int(math.log(max(cash, 1.0)) / math.log(1.15)), towers, lives,
               bool(bb and bb.uses_left > 0 and bb.ready_in <= 0))
        if self.scfg.kill_finder and self.model is not None:
            # the finder also models the opponent's reactions: a power they used (visible banner) or their cash
            # bound (what a sell-and-upgrade reaction can buy, 25% steps) changes the answer
            ocash = self.model.cash_hi(self.scfg.opp_cash_margin, self.scfg.opp_cash_abs)
            sig += (len(self.model.activations), int(math.log(max(ocash, 1.0)) / math.log(1.25)))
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
                if res.kill and res.best is not None and self._kill is None:
                    self._hold_kill(obs, res, event)
                continue
            if d.kind == "vuln":
                rep, fix, event, tol, early_accept = (*d.payload, False)[:5]
                if self.reactions is not None:
                    self.reactions.arm(rep.armed, obs.tick, rep.trigger if rep.trigger is not None else rep.gate_rbe)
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
                d = _Due(d.ready, "threat", (rep, fix, early_accept))
            if d.kind == "threat":
                self._threat_busy = False
                rep, fix, early_accept = (*d.payload, False)[:3]
                if rep.safe or early_accept:
                    # early_accept: before early_defence_round every failing plan is unaffordable to the opponent's
                    # estimate within a payout or not shown beyond the leak tolerance: no fix, no eco pause
                    self._danger_until = -1
                    continue
                if getattr(rep, "status", None) == "unresolved":
                    # no plan failed but the budget left some unjudged (B1): neither a hold (the danger pause is
                    # not cleared) nor a break (no fix, no re-plan); _threat_safe is off: the next periodic think is
                    # not skipped (_skip_threat) and the cycle counts as at risk
                    continue
                if self.line_planner is not None and self.line_planner.on_unsafe(self, obs, rep, fix):
                    continue  # handled by a line change (logged in self.orders)
                if fix is not None and fix.choice is not None:
                    if self._defence is None or self._defence.cand.label != fix.choice.label:
                        self._defence = DefenceOrder(cand=fix.choice, created=obs.tick,
                                                     expires=obs.tick + int(round(self.scfg.defence_order_s / dt)))
                        self.orders.append(f"t{obs.tick} r{obs.round} defend {fix.choice.label} ${fix.choice.cost:.0f}")
                else:
                    self._danger_until = obs.tick + int(round(self.scfg.threat_period_s / dt))
            elif d.kind == "kill":
                self._kill_busy = False
                rep = d.payload
                if hasattr(rep, "best"):  # the kill finder's KillResult
                    unheld = self._unheld_event(obs)
                    if rep.kill and rep.best is not None and self._kill is None and unheld is not None:
                        self._hold_kill(obs, rep, unheld)  # a rush on our field not verified held: wait (counter)
                    elif rep.kill and rep.best is not None and self._kill is None:
                        self._start_kill(obs, rep)
                    continue
                if rep.lethal and rep.option is not None and self._kill is None:
                    o = rep.option
                    self._kill = KillOrder(sends=[(s.bloonset, s.camo, s.regrow) for s in o.rush.sends],
                                           boost=o.rush.boost, created=obs.tick,
                                           expires=obs.tick + int(round((o.rush.start_s + self.scfg.kill_order_s)
                                                                        / dt)),
                                           label=o.key, cost=o.cost)
                    self.orders.append(f"t{obs.tick} r{obs.round} kill {o.key} ${o.cost:.0f}")

    # ------------------------------------------------------------------ verdict cache and the anytime loop
    def _own_cash(self, obs: "Observation") -> float:
        return float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)

    def _verdict_sigs(self, obs: "Observation") -> dict[str, Any]:
        """The kill and threat dependency signatures of this decision (decision/verdicts.py): Observation and belief
        only (B4a)."""
        from bloonsim.decision.bounds import live_cash
        from bloonsim.decision.verdicts import (KILL, THREAT, cash_need, kill_signature, opp_boost_key,
                                                opp_powers_key, policy_key, threat_signature)

        cfg = self.scfg
        m = self.model
        ocash = live_cash(m, cfg) if m is not None else 0.0
        oinc = float(getattr(m, "income_est", 0.0) or 0.0) if m is not None else 0.0
        acts = tuple(getattr(m, "activations", ())) if m is not None else ()
        lives = obs.opponent.lives
        if lives is None and m is not None:
            lives = m.lives
        cash = self._own_cash(obs)
        b = self.verdicts.buckets
        # the opponent cash model's regime without its payout count (eco / banking): a switch drops both kinds, as it
        # drops the kill gate's known failures and the threat skip
        regime = self._regime_kind() if m is not None else ""
        return {KILL: kill_signature(obs, opp_lives=lives, opp_activations=acts, opp_cash=ocash, own_cash=cash,
                                     bloon_boost=self.cfg.power_names.bloon_boost, buckets=b,
                                     opp_ready=opp_powers_key(m, obs.tick, b.ready_slack_s), regime=regime),
                THREAT: threat_signature(obs, opp_activations=acts, opp_cash=ocash, opp_income=oinc, own_cash=cash,
                                         waves_seen=self.verdicts.waves_seen,
                                         policy_state=policy_key(self.reactions, obs.tick),
                                         tolerance=self._tolerance(obs), allowance=self._last_baseline_lost,
                                         buckets=b, need=cash_need(self.reactions, obs),
                                         opp_boost=opp_boost_key(m, obs.tick, self.cfg.power_names.bloon_boost,
                                                                 b.ready_slack_s), regime=regime,
                                         offsets=cfg.threat_start_offsets)}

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
                      reactions=tuple(r.strip() for r in cfg.kill_finder_reactions.split(",") if r.strip()),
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
        lat = lattice_for_state(belief, obs.player, self._gd_(), cash=cash, income=float(obs.me.income or 0.0),
                                spacing_options=cfg.kill_finder_spacings, horizon_s=cfg.kill_horizon_s,
                                max_pairs=cfg.kill_finder_pairs)
        bb = self.cfg.power_names.bloon_boost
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
        from bloonsim.decision.verdicts import log_bucket, order_threats
        from bloonsim.decision.vulnfinder import power_avail_from_belief

        cfg = self.scfg
        gd = self._gd_()
        me = obs.player
        ocash = live_cash(self.model, cfg)
        oinc = self.model.income_hi(belief)
        pw = power_avail_from_belief(self.model, int(belief.tick), boost_mode(cfg))
        lat = lattice_for_state(belief, 1 - me, gd, cash=ocash, income=oinc, powers=pw,
                                spacing_options=cfg.vuln_spacings, max_variants=cfg.vuln_variants,
                                max_pairs=cfg.vuln_pairs, horizon_s=cfg.threat_horizon_s)
        ready = None if pw is None or pw.bloon_boost_ready_in is None else pw.bloon_boost_ready_in <= 0.0
        key = (int(obs.round), log_bucket(ocash, 1.05), log_bucket(oinc, 1.05), ready)
        cur = self._vc_lists.get("threat")
        if cur is None or cur[0] != key:
            p_rush = None
            if self.priors is not None:
                p_rush = self.priors.p_rush(int(obs.round), income=oinc, cash=ocash)
            cur = (key, order_threats(lat.plans(cfg.vuln_plans), gd, p_rush))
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
        the heads' ages."""
        from bloonsim.decision.reactions import reaction_set_key
        from bloonsim.decision.verdicts import LoopState, TickRecord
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
        forks = ticks = 0
        if event is None and (st.kill_ok or st.threat_ok) and not self._cycle.exhausted:
            # I4: the opponent (the kill forks' defender) on the cash upper bound; the threat forks and the threat
            # lattice set the opponent's (attacker's) cash explicitly to the estimate
            belief = self._belief("kill")
            if st.kill_ok:
                st.kill_lat, st.kill_plans = self._vc_kill_lattice(obs, belief, cash)
                st.kill_ok = bool(st.kill_plans)  # nothing affordable: no kill question
            if st.threat_ok:
                st.threat_lat, st.threat_plans = self._vc_threat_lattice(obs, belief)
            tasks = vc.select_tasks(st)
            if tasks:
                params = self._fork_params(obs)
                f, t = self._cycle.grant(max(1, cfg.tick_forks), cfg.tick_ticks if cfg.tick_ticks > 0 else None)
                forks, ticks = vc.run_tasks(tasks, state=belief, params=params, sigs=sigs, max_forks=f, max_ticks=t,
                                            executor=self._forks)
                self._cycle.spend("verdicts", forks, ticks)
                if vc.last_kills:  # the loop's non-kills go to the kill gate's known-failure memory (one memory)
                    from bloonsim.decision.killfinder import KillResult, PlanVerdict

                    ev = [PlanVerdict(plan=p, verdict="kill" if c in ("robust", "fragile", "kill") else c,
                                      lives_taken=lv, robust=None if c == "kill" else c == "robust")
                          for p, c, lv in vc.last_kills]
                    self._vc_gate(obs).record(KillResult(verdict="none", best=None, evaluated=ev, tick=now,
                                                         side=1 - obs.player, lives=st.opp_lives))
                vc.last = {"tick": now, "state": belief, "params": params, "kill_lat": st.kill_lat,
                           "threat_lat": st.threat_lat, "set_key": st.set_key, "gate": st.gate,
                           "monotone": st.monotone}
        self._verdict_act(obs, st)
        kh = vc.kill_head(now) if st.kill_ok else None
        th = vc.threat_head(st.set_key, st.gate, st.monotone, now) if st.threat_ok else None
        kc, tc = vc.coverage(st)
        vc.records.append(TickRecord(tick=now, round=int(obs.round),
                                     kill_age=(kh.age(now) if kh is not None else None) if st.kill_ok else -1,
                                     threat_age=(th.age(now) if th is not None else None) if st.threat_ok else -1,
                                     forks=forks, ticks=ticks, kill_cov=round(kc, 4), threat_cov=round(tc, 4),
                                     event=event is not None, drops=dropped))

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

    def _seed_kill(self, obs: "Observation", res: Any, ready: int, *, periodic: bool) -> None:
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
        vc.seed_kill(res, sig=sigs["kill"], tick=obs.tick, ready=ready)

    def _seed_threat(self, obs: "Observation", rep: Any, ready: int, *, periodic: bool) -> None:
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
        vc.seed_threat(rep, sig=sigs["threat"], tick=obs.tick, ready=ready)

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
        if avail_now is None or cost <= float(avail_now) + 1e-9:
            self._kill = self._order_from_plan(plan, obs.tick)
            st["sent"] += 1
            self.orders.append(f"t{obs.tick} r{obs.round} kill {plan.key} ${cost:.0f}")
            return
        short = cost - float(avail_now)
        if (self.scfg.kill_pending_reserve and f.get("payout_tick") is not None
                and cost <= float(f.get("avail_payout", 0.0)) - spent + 1e-9 and not f.get("sells")):
            pay = int(f["payout_tick"])
            self._kill_pending = {"plan": plan, "cost": cost, "shortfall": short, "created": obs.tick,
                                  "payout_tick": pay, "sig": self._kill_pending_sig(obs),
                                  "expires": pay + int(round(self.scfg.kill_order_s / self._dt()))}
            st["pending"] += 1
            self.orders.append(f"t{obs.tick} r{obs.round} kill_pending {plan.key} ${cost:.0f} short ${short:.0f} "
                               f"until the payout at t{pay}: eco keeps ${self._kill_pending_reserve(obs):.0f}")
            return
        sold, ids = 0.0, []
        for tid, v in f.get("sells") or ():
            if float(avail_now) + sold >= cost:
                break
            ids.append(int(tid))
            sold += float(v)
        self._kill = self._order_from_plan(plan, obs.tick)
        self._kill.sells = ids
        st["sent"] += 1
        st["sent_sell"] += 1 if ids else 0
        self.orders.append(f"t{obs.tick} r{obs.round} kill {plan.key} ${cost:.0f} selling {len(ids)} eco towers "
                           f"(${sold:.0f}, short ${short:.0f})")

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
            pv = self._power_views(obs).get(self.cfg.power_names.bloon_boost)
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
        free = float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending)
        if cost > free + 1e-6:
            return f"free cash ${free:.0f}"
        return ""

    def _drop_kill(self, obs: "Observation", key: str, why: str) -> None:
        """An unaffordable kill result: dropped, and the next decision thinks again (I3)."""
        self.kill_gate_stats["dropped_unaffordable"] = self.kill_gate_stats.get("dropped_unaffordable", 0) + 1
        self.orders.append(f"t{obs.tick} r{obs.round} kill dropped {key}: {why}; re-think")
        self._kill_sig = None
        self._next_kill = obs.tick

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
            self._kill = self._order_from_plan(kp["plan"], obs.tick)
            self.kill_gate_stats["pending_sent"] += 1
            self.kill_gate_stats["sent"] += 1
            self.orders.append(f"t{obs.tick} r{obs.round} kill {kp['plan'].key} ${kp['cost']:.0f} (kill_pending "
                               f"from t{kp['created']}: cash there)")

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
    def _order_from_plan(self, plan: Any, tick: int) -> KillOrder:
        """A kill order for a kill finder plan applied at ``tick``: its sends in order, its spacing as not-before
        offsets (none for all-out plans: the queue and the cash pace them), its boost with the planned send."""
        offs = list(plan.offsets()) if plan.spacing != "allout" else []
        if offs and plan.purchase_ticks:  # a delayed start keeps its delay from the decision tick
            lead = max(0, plan.purchase_ticks[0] - plan.tick0)
            offs = [o + lead for o in offs]
        bi = plan.boost_index()
        span = offs[-1] if offs else (plan.purchase_ticks[-1] - plan.purchase_ticks[0] if plan.purchase_ticks else 0)
        return KillOrder(sends=[(s.bloonset, s.camo, s.regrow) for s in plan.sends], boost=bi is not None,
                         created=tick, expires=tick + span + int(round(self.scfg.kill_order_s / self._dt())),
                         label=plan.key, cost=plan.cost, offsets=offs, boost_at=bi or 0)

    def _kill_orders(self, obs: "Observation", budget: _Budget, out: list[_Pending]) -> bool:
        k = self._kill
        if k is None:
            return False
        if obs.tick > k.expires or not k.sends:
            if k.sends:  # what became of a kill order (kill_gate_stats "issued_all" / "expired")
                self.kill_gate_stats["expired"] = self.kill_gate_stats.get("expired", 0) + 1
                self.orders.append(f"t{obs.tick} r{obs.round} kill expired {k.label}: {k.issued} of "
                                   f"{k.issued + len(k.sends)} sends issued")
            self._kill = None
            return False
        if k.sells:  # sell-funded kill: the eco sells first, the sends from the next decision on (their cash)
            from bloonsim.match.actions import SellTower

            mine = {t.id for t in self._my_towers(obs)}
            for tid in k.sells:
                if tid in mine:
                    out.append(_Pending(SellTower(tid), obs.tick, "sell"))
            k.sells = []
            return True

        def boost() -> None:
            name = self.cfg.power_names.bloon_boost
            pv = self._power_views(obs).get(name)
            if pv is not None and pv.uses_left > 0 and pv.ready_in <= 0 and not self._pending_kind("power"):
                out.append(_Pending(ActivatePower(name), obs.tick, "power"))
            k.boosted = True

        if k.boost and not k.boosted and k.issued >= k.boost_at:
            boost()
        menu = {o.bloonset: o for o in obs.send_menu}
        cap = self._queue_capacity(obs)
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
            cost, camo, regrow = self._send_cost(opt, camo, regrow)
            if cost is None or cost > budget.free:
                break
            if k.boost and not k.boosted and k.issued >= k.boost_at:
                boost()
            self._issue_send(obs, opt, camo, regrow, cost, out)
            budget.spend(cost)
            k.sends.pop(0)
            if k.offsets:
                k.offsets.pop(0)
            k.issued += 1
            cap -= 1
        # reserve the rest of the rush
        rest = 0.0
        for name, camo, regrow in k.sends:
            opt = menu.get(name)
            if opt is not None:
                c, _, _ = self._send_cost(opt, camo, regrow)
                rest += c or 0.0
        budget.reserve += rest
        if not k.sends:
            self.kill_gate_stats["issued_all"] = self.kill_gate_stats.get("issued_all", 0) + 1
            self.orders.append(f"t{obs.tick} r{obs.round} kill issued {k.label}: all {k.issued} sends")
            self._kill = None
            return False
        return True

    def _defence_orders(self, obs: "Observation", budget: _Budget, out: list[_Pending]) -> bool:
        o = self._defence
        if o is None:
            return False
        if obs.tick > o.expires:
            self._defence = None
            return False
        c = o.cand
        if any(p.kind in ("place", "upgrade") for p in self._pending):
            return True  # wait for the previous purchase's result
        if c.kind == "plan":
            while o.done < len(c.steps):
                i = c.steps[o.done]
                if self._step_skipped[i] or self._step_is_done(i, obs):
                    o.done += 1
                    continue
                n_before = len(out)
                self._buy_step(obs, i, True, budget, out)
                if len(out) > n_before:
                    o.done += 1
                break
        else:
            towers = {t.id: t for t in self._my_towers(obs)}
            while o.done < len(c.actions):
                a = c.actions[o.done]
                cost = self._action_cost(obs, a, towers)
                if cost is None:  # tower gone / unknown: drop this action
                    o.done += 1
                    continue
                if cost > budget.free:
                    budget.reserve += cost
                    break
                kind = "place" if isinstance(a, PlaceTower) else "upgrade"
                out.append(_Pending(a, obs.tick, kind, cost=cost))
                budget.spend(cost)
                o.done += 1
                break
        n = len(c.steps) if c.kind == "plan" else len(c.actions)
        if o.done >= n:
            self._defence = None
        return True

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

    # ------------------------------------------------------------------ defence candidates
    def _defence_candidates(self, obs: "Observation", belief: Any) -> list["DefenceCandidate"]:
        from bloonsim.analysis.eco import step_cost
        from bloonsim.decision.search import DefenceCandidate

        gd = self._gd_()
        me = obs.player
        cfg = self.scfg
        econ = set(self.cfg.defence.economy_towers)
        cash = float(obs.me.cash or 0.0)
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
            seen.add(key)
            out.append(DefenceCandidate(actions=actions, cost=cost, label=label, kind=kind, steps=steps))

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
                add((UpgradeTower(t.id, path),), f"up:{t.type_name[:6]}#{t.id}.{path}->{tiers[0]}{tiers[1]}")
        # 3. a new defence tower at the best coverage spot
        if self.planner is not None and self.knowledge is not None:
            occupied = self._occupied(obs)
            for tower in self.info.my_towers if self.info is not None else ():
                if tower in econ:
                    continue
                rng = self.knowledge.tower_range.get(tower, 0.0)
                spot = self.planner.choose(tower, "coverage", rng, occupied, self._blacklist.get(tower, []))
                if spot is not None:
                    add((PlaceTower(tower, spot[0], spot[1]),), f"new:{tower[:8]}")
        out.sort(key=lambda c: (c.cost, c.label))
        plan = [c for c in out if c.kind == "plan"]
        extra = [c for c in out if c.kind != "plan"]
        keep = plan[: cfg.fix_max_plan_steps] + extra
        return keep[: max(1, cfg.fix_candidates)]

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
        board does not hold turns its plan steps into a defence order, bought as soon as cash allows (the reserve
        keeps that cash from eco until then)."""
        from bloonsim.decision.checkpoints import reserve_schedule
        from bloonsim.decision.search import DefenceCandidate

        cfg = self.scfg
        if obs.tick >= self._next_cp and obs.round >= cfg.threat_from_round:
            self._next_cp = obs.tick + int(round(cfg.checkpoint_period_s / self._dt()))
            belief = self._belief()
            self._cp_plan = self._checkpoint_plan(obs, belief)
            judge = None
            if cfg.vuln_finder and self.reactions is not None and self.searching:
                # B9: the finder's verdict with the full reaction set (only when the policy reacts live)
                from bloonsim.decision.bounds import boost_mode, vuln_tolerance
                from bloonsim.decision.vulnfinder import checkpoint_judge

                judge = checkpoint_judge(self._gd_(), obs.player, self.reactions, belief=self.model,
                                         max_forks=max(1, int(round(cfg.checkpoint_vuln_forks * self._offset_budget()))),
                                         tolerance_frac=cfg.vuln_tolerance_frac,
                                         sim_s=cfg.threat_sim_s, period=max(1, int(self._dec_period)),
                                         spacing_options=cfg.vuln_spacings,
                                         default_armed=tuple(k for k in cfg.react_default.split(",") if k),
                                         executor=self._forks,
                                         tolerance_fn=lambda rnd, lives: vuln_tolerance(cfg, rnd, lives),
                                         boost=boost_mode(cfg), start_offsets=cfg.threat_start_offsets)
            self._checkpoints = reserve_schedule(
                self.model, self._cp_plan, state=belief, horizon_rounds=cfg.checkpoint_horizon_rounds,
                next_round_in=obs.next_round_in, evaluate=True, executor=self._executor,
                max_checkpoints=cfg.checkpoint_max, tolerance_frac=cfg.threat_tolerance_frac, sim_s=cfg.threat_sim_s,
                judge=judge, cash_model=self._cash_model())
            for cp in self._checkpoints:
                if cp.held is False:
                    self.orders.append(f"t{obs.tick} r{obs.round} checkpoint r{cp.round} "
                                       f"{cp.rush.key if cp.rush else '-'} opp${cp.opp_cash_hi:.0f} needs {cp.needs} "
                                       f"reserve ${cp.reserve:.0f}")
        if self._defence is not None or self._cp_plan is None:
            return
        for k, cp in enumerate(self._checkpoints):
            if cp.held is not False or not cp.needs or cp.reserve <= 0:
                continue
            steps = tuple(j for s in self._cp_plan.steps[:cp.needs] for j in s.steps)
            if not steps:
                continue
            cand = DefenceCandidate(actions=(), cost=cp.reserve, label=f"checkpoint:r{cp.round}", kind="plan",
                                    steps=steps)
            self._defence = DefenceOrder(cand=cand, created=obs.tick,
                                         expires=obs.tick + int(round(cfg.defence_order_s / self._dt())))
            self.orders.append(f"t{obs.tick} r{obs.round} defend checkpoint r{cp.round} ${cp.reserve:.0f}")
            self._checkpoints[k] = replace(cp, reserve=0.0)  # the order reserves its own cost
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
        return model_for(self.scfg.cash_bound)

    # ------------------------------------------------------------------ reporting
    def report(self) -> dict[str, Any]:
        th = self.thinks
        by: dict[str, Any] = {}
        for kind in ("threat", "kill"):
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
        if self.rush_events:
            by["rush"] = {"events": len(self.rush_events),
                          "reacted": sum(1 for r in self.rush_events if r.get("reaction_tick") is not None),
                          "counter_rushes": sum(1 for r in self.rush_events if r.get("counter_tick") is not None)}
        out = {"thinks": by, "orders": self.orders[:60], "n_orders": len(self.orders),
               # the opponent cash model's regime per think (tick, kind, regime) for the diagnosis tooling
               "cash_regimes": [(t.tick, t.kind, t.cash_regime) for t in th if t.cash_regime][:400],
               "model": self.model.error_summary() if self.model is not None else {},
               "rejects": dict(self.stats.get("rejects", {})),
               "spend": dict(self.spend_stats)}  # early defence rule / counter-rush race counts
        if self.line_planner is not None:
            out["plan"] = self.line_planner.changes[:60]
        return out
