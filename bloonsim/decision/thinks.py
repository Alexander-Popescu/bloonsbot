"""Asynchronous thinks: one semantics for the harness and the live player (branch ``live-async``;
``docs/live/G3_PLAN_2026-10-21.md`` §3.1; docs/decision/DESIGN.md "Asynchronous thinks").

A think of :class:`~bloonsim.decision.player.SearchPlayer` (kind ``threat`` | ``event`` | ``survive`` | ``kill`` |
``counter`` | ``curve`` | ``loop``) is split in three stages:

* ``SearchPlayer._prep_X(obs, ...)`` (the decider, inside ``act``): reads anything (player state, the Observation, the
  belief, the LATTICE / CASH_PROJECTION queries, the defence candidates, the cycle's grants, the trigger arguments,
  the tolerance, the ready tick) and freezes what the run reads into a :class:`ThinkInput`; never forks;
* ``run_X(inp, stop, ctx)`` (this module; the think thread in ``deferred`` mode, inline otherwise): reads only ``inp``
  and ``ctx`` (game data, behaviour, the fork executor) and returns a :class:`ThinkOutput`; it never reads or writes
  the player (``tests/decision/test_thinks.py`` replaces the player's mutable attributes with objects that raise);
* ``SearchPlayer._finish_X(obs, inp, out)`` (the decider, inside ``act``): every side effect of the think (traces,
  kill-gate records, verdict-cache seeds, ``_threat_safe``, ``_last_baseline``, ``_kill_hot``, statistics, the
  ``ThinkRecord``, the ``_Due``), in today's order.

``SearchConfig.think_mode``: ``"inline"`` (default) runs the three stages back to back in the launching act (the code
path before this branch, byte-equal); ``"deferred"`` submits the run to a :class:`ThinkRunner` and finishes the think
at the first act with ``tick >= ready_tick`` at which its result is available (the harness: always at that act; live:
``max(ready_tick, first act after arrival)``, the difference logged as ``late_ticks``).

The runner protocol is clock-free (this module is under ``test_no_nondeterministic_imports``): :class:`InlineRunner`
(the harness, both modes) runs ``fn(stop)`` at submit; the live ``bloonsim.live.thinker.ThreadRunner`` runs it on a
think thread.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Mapping, Protocol, Sequence

__all__ = ["EVENT_KINDS", "InlineRunner", "KINDS", "NO_LATE_STOP_KINDS", "PERIODIC_KINDS", "PRIORITY", "ROLE",
           "YIELD_PRIORITY", "SOFT_NATIVE_PREFIXES",
           "THINK_MODES", "ThinkContext", "ThinkInput", "ThinkOutput", "ThinkRunner", "ThinkTicket", "ThinkTiming",
           "early_defence", "pool_delta", "pool_snapshot", "prefer_plan_step", "race_deaths", "race_kill_tick",
           "run_curve", "run_econ", "run_kill", "run_loop", "run_query", "run_scan", "run_threat", "soft_native_error", "ticket"]

THINK_MODES = ("inline", "deferred")
#: think kinds (a ticket's ``kind``)
KINDS = ("threat", "event", "survive", "kill", "counter", "curve", "loop", "scan", "econ")
#: the declog role of a kind (``ThinkTicket.query_id`` = "<role>@<launch tick>", the decision log's query id)
ROLE = {"threat": "threat", "event": "event", "survive": "survive", "kill": "kill", "counter": "kill",
        "curve": "curve", "loop": "loop", "scan": "scan", "econ": "econ"}
#: the runner's order (lowest first, then submit order; E10 match 10b r23: the field survival scan waited 1,491 ms
#: behind a threat think and was late-stopped with 0 forks): 0 the field survival scan (the bloons on our track
#: now), 1 the kill scan (kill / counter: the rush that wins now), 2 threat / event / survive / curve (his possible
#: rushes), 3 the anytime loop, 4 speculation (``speculate.SPEC_PRIORITY``)
PRIORITY = {"scan": 0, "kill": 2, "counter": 2, "event": 2, "survive": 2, "threat": 2, "curve": 2, "loop": 3,
            "econ": 2}  # econ: the economy planner (docs/decision/ECONOMY_PLANNER_2026-11-05.md §1.1)
#: [e10_match12 t16789-t20878] a rush EVENT's kill / counter ticket (``ticket(event=True)``): 1, above the survive
#: check; the PERIODIC kill scan is 2 like the survive / threat thinks (submit order): at priority 1 the always-on
#: kill scan made every survive check yield ("[yielded for kill]", "16 of 17 plans unjudged"), so the counter-rush
#: race stayed unresolved 32+ times and no kill went out with the opponent at 3 lives
EVENT_KILL_PRIORITY = 1
#: a running think of a lower priority yields (its stop fires, partial verdict) to a waiting ticket of priority
#: <= YIELD_PRIORITY (the scan and the kill scan); ``ThinkTiming.yielded_for`` names the waiting kind
YIELD_PRIORITY = 1
#: kinds never stopped by the late stop (a scan think runs only on a failing forecast: it always delivers)
NO_LATE_STOP_KINDS = frozenset({"scan"})
#: the kinds a rush event supersedes (``SearchPlayer._think``: queued, running or finished-not-applied tickets)
PERIODIC_KINDS = frozenset({"threat", "kill", "curve", "loop", "econ"})
EVENT_KINDS = frozenset({"event", "survive", "counter"})


# ------------------------------------------------------------------------------------------------------------------
# tickets, timings, runners
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class ThinkTicket:
    query_id: str  # "<role>@<launch tick>", the declog query id (role: threat/event/survive/kill/curve/loop)
    kind: str  # threat | event | survive | kill | counter | curve | loop
    launch_tick: int
    ready_tick: int  # launch + latency_ticks | rush_latency_ticks | tick_latency_ticks
    priority: int  # PRIORITY: 0 scan, 1 kill / counter, 2 threat / event / survive / curve, 3 loop, 4 spec
    event: bool = False  # a rush event's think (the event late stop, ThreadRunner.late_stop_event_ticks)
    #: [kill.no_yield] a kill think whose previous verdict holds an affordable robust kill: never yields to a
    #: waiting scan (e10_match15 r29: kill@40377 "[yielded for scan]", late 642 ticks)
    hold: bool = False


def ticket(kind: str, launch_tick: int, ready_tick: int, *, priority: int | None = None,
           event: bool = False, hold: bool = False) -> ThinkTicket:
    if priority is None:
        priority = EVENT_KILL_PRIORITY if (event and kind in ("kill", "counter")) else PRIORITY[kind]
    return ThinkTicket(query_id=f"{ROLE[kind]}@{int(launch_tick)}", kind=kind, launch_tick=int(launch_tick),
                       ready_tick=int(ready_tick), priority=int(priority), event=bool(event), hold=bool(hold))


@dataclass(slots=True)
class ThinkTiming:  # volatile (declog.VOLATILE) except the tick fields
    finish_tick: int | None = None
    late_ticks: int = 0
    cancelled: bool = False
    stopped: bool = False  # its stop function fired (partial verdict, true fork counts)
    run_ms: float | None = None  # wall time on the think thread
    wait_ms: float | None = None  # submit -> start
    error: str | None = None
    yielded_for: str | None = None  # the waiting kind (scan / kill / counter) it stopped early for


class ThinkRunner(Protocol):
    def submit(self, ticket: ThinkTicket, fn: Callable[[Callable[[], bool] | None], Any]) -> None: ...

    def ready(self, now_tick: int) -> list[tuple[ThinkTicket, Any, ThinkTiming]]: ...  # submit order

    def cancel(self, kinds: set[str]) -> list[ThinkTicket]: ...  # queued, running or finished-not-applied

    def busy(self, kinds: set[str] | None = None) -> bool: ...

    def close(self) -> None: ...


class InlineRunner:
    """The harness runner, both modes: ``fn(stop)`` runs at submit (``stop`` None: the player's own ``should_stop``,
    None in the simulator); ``ready(now)`` returns the results whose ``ready_tick <= now`` in submit order
    (``deferred=False``: every result at once, whatever its ready tick). Deferred, an exception of ``fn`` is kept
    and returned as an ``error`` timing (as the live runner does); inline it propagates (as before this branch)."""

    def __init__(self, deferred: bool) -> None:
        self.deferred = bool(deferred)
        self._done: list[tuple[ThinkTicket, Any, ThinkTiming]] = []

    def submit(self, ticket: ThinkTicket, fn: Callable[[Callable[[], bool] | None], Any]) -> None:
        if not self.deferred:
            self._done.append((ticket, fn(None), ThinkTiming()))
            return
        try:
            out, tm = fn(None), ThinkTiming()
        except Exception as e:  # noqa: BLE001 - returned to the player at collection (a ForkPoolError re-raised)
            out, tm = e, ThinkTiming(error=f"{type(e).__name__}: {e}")
        self._done.append((ticket, out, tm))

    def ready(self, now_tick: int) -> list[tuple[ThinkTicket, Any, ThinkTiming]]:
        if not self.deferred:
            out, self._done = self._done, []
            return out
        out = [d for d in self._done if d[0].ready_tick <= int(now_tick)]
        if out:
            self._done = [d for d in self._done if d[0].ready_tick > int(now_tick)]
        return out

    def cancel(self, kinds: set[str]) -> list[ThinkTicket]:
        gone = [d[0] for d in self._done if d[0].kind in kinds]
        if gone:
            self._done = [d for d in self._done if d[0].kind not in kinds]
        return gone

    def busy(self, kinds: set[str] | None = None) -> bool:
        return False  # nothing is ever queued or running

    def close(self) -> None:
        self._done = []


# ------------------------------------------------------------------------------------------------------------------
# inputs, outputs, the query wrapper
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class ThinkContext:
    """What a run may use besides its input: game data, the behaviour (hash stamps, the plan prior), the finders'
    fork executor, the gate vote size."""

    gd: Any
    behaviour: Any
    forks: Any
    rng_samples: int = 1


@dataclass(frozen=True, slots=True)
class ThinkInput:
    """Everything a run stage reads, frozen at prep. ``params``: the main query's keyword arguments; ``budget``: the
    granted ``queries.Budget``; ``extra``: the kind's other inputs (the FIX / RACE arguments, the early-defence
    inputs, the inline cycle snapshot, ...). ``fin``: what the finish stage needs from prep (the event record, the
    counter-rush object, the gate, the head fields); never read by the run."""

    kind: str
    tick: int
    round: int
    state: Any
    qkind: str
    params: Mapping[str, Any]
    budget: Any
    applies_at: int | None
    extra: Mapping[str, Any] = field(default_factory=dict)
    fin: Mapping[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ThinkOutput:
    """A run's result: the main answer, the light query notes (appended to ``SearchPlayer.queries`` at finish), the
    cycle spends ``(think, forks, ticks)`` in consumption order, the kind's other results, the executor stats
    delta of the run (``pool``, live reporting)."""

    answer: Any = None
    notes: list[dict[str, Any]] = field(default_factory=list)
    spends: list[tuple[str, int, int]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)
    pool: dict[str, Any] | None = None

    @property
    def forks(self) -> int:
        return sum(int(s[1]) for s in self.spends)

    @property
    def ticks(self) -> int:
        return sum(int(s[2]) for s in self.spends)


#: [dec-threat-classes] the query kinds whose vote the behaviour's ``threat.rng_samples`` / ``threat.vote`` set
THREAT_VOTE_KINDS = frozenset({"THREAT", "THREAT_EVENT", "SURVIVE"})


def threat_vote(behaviour: Any, default: int) -> tuple[int, str]:
    """(vote size, rule) of the threat queries (ROADMAP B9 (d)): the behaviour key ``threat.rng_samples`` (absent
    or 0: ``default``, the compute preset's ``rng_samples``) and ``threat.vote`` (``"strict"``: a hold must hold in
    K - 1 of K samples and die in none, ``queries._vote_threat``; ``"majority"``: held / not held by the majority of
    the K samples, the failing plans re-forked too)."""
    get = getattr(behaviour, "get", None)
    if get is None:
        return int(default), "strict"
    k = int(get("threat.rng_samples", 0) or 0)
    return (k if k > 0 else int(default)), str(get("threat.vote", "strict") or "strict")


def run_query(ctx: ThinkContext, kind: str, state: Any, params: Mapping[str, Any], budget: Any = None, *, tick: int,
              applies_at: int | None = None, anytime: bool = False, stop: Any = None,
              notes: list[dict[str, Any]] | None = None) -> Any:
    """One query of a think (``SearchPlayer._query`` without the player): ``params`` as the think passes them; the
    LATTICE kind gets the behaviour's plan prior; the gate kinds take ``ctx.rng_samples``; ``stop`` is the finders'
    ``should_stop``; the light note goes to ``notes`` (the caller appends it to the player's ``queries``)."""
    from bloonsim.decision.queries import GATE_KINDS, Budget, Query, QuerySpec

    if kind == "LATTICE" and "prior" not in params:
        params = {**params, "prior": ctx.behaviour.plan_prior}  # the plan_prior hook orders every lattice
    k = int(ctx.rng_samples) if kind in GATE_KINDS else 1
    if kind in THREAT_VOTE_KINDS:
        k, rule = threat_vote(ctx.behaviour, k)
        if rule != "strict":  # [dec-threat-classes] threat.vote: only then in the params (champion 0's unchanged)
            params = {**params, "vote_rule": rule}
    spec = QuerySpec(kind, {**params, "applies_at": applies_at}, budget or Budget(), rng_samples=k, anytime=anytime,
                     query_id=f"{kind}@{int(tick)}")
    q = Query.run(state, spec, executor=ctx.forks, should_stop=stop, gd=ctx.gd, behaviour=ctx.behaviour)
    if notes is not None:
        notes.append({"tick": int(tick), **q.note()})
    return q


#: [dec-native-guard] the NativeRequired reasons of a fork that only a refused tower spec or a refused upgrade caused
#: (docs/simulator/NATIVE_GAPS_2026-10-22.md §5 (B) / §6b): the think is lost, not the act
SOFT_NATIVE_PREFIXES = ("spec:", "action: UpgradeTower")


def soft_native_error(exc: Any) -> str | None:
    """[dec-native-guard] The reason label (``"spec: ..."`` / ``"action: UpgradeTower ..."``) when ``exc`` is a
    ``ForkPoolError`` of kind ``native`` raised by a refused spec or a refused UpgradeTower (a soft think error: the
    think has no verdict, the act goes on); None for every other error (``crash``, ``extension``, ``recipe``,
    ``error``, a ``tower_state`` / ``task`` / ... native reason: hard, re-raised). The fork's note is
    ``"NativeRequired: native C++ engine required at tick T, but <kind>: <detail>"``."""
    if getattr(exc, "kind", None) != "native" or not hasattr(exc, "message"):
        return None
    msg = str(exc.message or "")
    i = msg.find(", but ")
    label = msg[i + 6:] if i >= 0 else msg
    if label.startswith("NativeRequired: "):
        label = label[len("NativeRequired: "):]
    return label if label.startswith(SOFT_NATIVE_PREFIXES) else None


def pool_snapshot(executor: Any) -> dict[str, Any] | None:
    """The executor's ``PoolStats`` as a dict (None without stats)."""
    st = getattr(executor, "stats", None)
    if st is None:
        return None
    fn = getattr(st, "as_dict", None)
    try:
        return dict(fn()) if callable(fn) else None
    except Exception:  # noqa: BLE001 - reporting only
        return None


def pool_delta(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, Any] | None:
    """``b - a`` per numeric field (the work of one run; live reporting, never read by a decision)."""
    if a is None or b is None:
        return None
    out: dict[str, Any] = {}
    for k, v in b.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and isinstance(a.get(k), (int, float)):
            d = v - a[k]
            out[k] = round(d, 4) if isinstance(d, float) else d
    return out


# ------------------------------------------------------------------------------------------------------------------
# the pure parts of the threat think (formerly SearchPlayer methods; the player keeps thin wrappers)
# ------------------------------------------------------------------------------------------------------------------

def payouts_between(pays: Sequence[int], a: int, b: int) -> int:
    """``belief.OpponentBelief._payouts_between`` on a snapshot of its payout schedule: payouts at ticks in [a, b)."""
    if b <= a:
        return 0
    return bisect.bisect_left(pays, b) - bisect.bisect_left(pays, a)


def early_defence(rep: Any, *, round_limit: int, round_: int, cash: float, income: float, now: int,
                  payouts: Sequence[int] | None) -> dict[str, Any] | None:
    """The early defence rule (DIAG_BR fix 5; DESIGN.md "Early defence rule"; ``SearchPlayer._early_defence``) on
    inputs frozen at prep: ``round_limit`` = the spend policy's ``early_defence_round``, (``cash``, ``income``) = the
    opponent cash model's estimate, ``payouts`` = a snapshot of the belief's payout schedule (None: the ledger model,
    no schedule)."""
    from bloonsim.decision.vulnfinder import NOT_HELD

    if round_limit <= 0 or int(round_) >= round_limit:
        return None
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
        n = min(1, int(payouts_between(payouts, now, last)) if payouts is not None and last > now else 0)
        budget = cash + income * n
        if float(p.cost) > budget + 1e-6:
            skipped.append((p.key, f"${p.cost:.0f} > the opponent's estimate ${cash:.0f} + {n} payout of "
                                   f"${income:.0f}"))
            continue
        keep.append(v)
    if not skipped:
        return {"rep": rep, "skipped": []}
    kept = {id(v) for v in keep}
    sub = replace(rep, vulns=[v for v in rep.vulns if v.verdict not in NOT_HELD or id(v) in kept]) if keep else None
    return {"rep": sub, "skipped": skipped}


def prefer_plan_step(fix: Any, cands: Sequence[Any]) -> tuple[Any, bool]:
    """The early rule's preference: the cheapest base-plan prefix that held every tested plan instead of a
    catalogue purchase (``fix_with_reactions`` only discounts plan steps). Returns (fix, switched)."""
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


def race_kill_tick(race: Mapping[str, Any], send_tick: int) -> int:
    """The opponent's death tick in the kill's fork, shifted by the delay from the kill think to ``send_tick``."""
    return int(race["K"]) + max(0, int(send_tick) - int(race["res_tick"]))


def race_deaths(ctx: ThinkContext, rep: Any, *, counter_res: Any, belief: Any, me: int, tick: int, round_: int,
                sim_s: float, opp_cash: float, period: int, latency_ticks: int, margin: int, race_forks: int,
                policy: Any, stamp_delay: int, strip_attacker: bool, stop: Any = None,
                notes: list[dict[str, Any]] | None = None) -> tuple[dict[str, Any], list[tuple[dict[str, Any], Any]]]:
    """The counter-rush race's two ticks (DIAG_BR fix 6; ``SearchPlayer._race_deaths``) on inputs frozen at prep:
    ``counter_res`` = the pending counter-rush's kill result, ``margin`` = the spend policy's race margin. Returns
    (the race dict, the race re-forks' trace records ``(record, plan)`` for the finish stage, in fork order)."""
    res = counter_res
    k = getattr(res.best, "death_tick", None)
    out: dict[str, Any] = {"K": k, "res_tick": int(res.tick), "D": None, "exact": True, "resolved": False,
                           "why": "", "forks": 0, "ticks": 0}
    trace: list[tuple[dict[str, Any], Any]] = []
    if k is None:
        out["why"] = "the kill's fork has no death tick"
        return out, trace
    if not rep.complete:
        out["why"] = f"survive check incomplete ({len(rep.unjudged)} of {rep.plans_total} plans unjudged)"
        return out, trace
    cut = race_kill_tick(out, tick + latency_ticks + period) + margin  # K at the earliest send
    deaths: list[tuple[int, bool]] = []
    refine: list[tuple[int, Any]] = []
    for v in rep.failing:
        o = v.outcome or v.base
        if v.verdict == "dead" and o is not None and o.death_tick is not None:
            deaths.append((int(o.death_tick), True))
        elif v.verdict == "broken" and o is not None and int(o.end_tick) >= cut:
            deaths.append((int(o.end_tick), False))
        elif v.verdict in ("dead", "broken"):
            refine.append((int(o.end_tick) if o is not None else int(tick), v))
        else:
            out["why"] = f"{v.plan.key} {v.verdict}"
            return out, trace
    if deaths and min(deaths)[0] < cut:  # a fork already died before K + margin: lost without re-forks
        refine = []
    if len(refine) > max(0, int(race_forks)):
        out["why"] = f"{len(refine)} plans to re-fork (cap {race_forks})"
        return out, trace
    if refine:
        # the re-forks: one RACE query (the live policy as armed, no tolerance, the horizon cut at K + margin),
        # earliest break first; it stops at the first death or error, as the loop here did
        ans = run_query(ctx, "RACE", belief, dict(
            me=me, plans=[v.plan for _, v in sorted(refine, key=lambda x: (x[0], x[1].plan.key))],
            policy=policy, cut=cut, sim_s=sim_s, attacker_cash=opp_cash, next_decision=tick + period,
            period=period, stamp_delay=stamp_delay, strip_attacker=strip_attacker), tick=tick,
            applies_at=tick + latency_ticks, stop=stop, notes=notes).answer
        out["forks"], out["ticks"] = ans.forks, ans.ticks
        for plan, o in ans.outcomes:
            trace.append(({"tick": tick, "round": round_, "mode": "race", "plan": plan.key,
                           "cost": round(plan.cost, 2), **o.as_dict()}, plan))
            if o.verdict == "error":
                out["why"] = f"{plan.key} race fork error"
                break
            if o.verdict == "dead" and o.death_tick is not None:
                deaths.append((int(o.death_tick), True))
                break  # dies before K + margin: the race is lost
            deaths.append((max(int(o.end_tick), cut), False))  # alive at the cut: D >= K + margin
        if out["why"]:
            return out, trace
    out["resolved"] = True
    if deaths:
        out["D"], out["exact"] = min(deaths)
    return out, trace


def _cycle_after(snap: tuple[Any, Any, int, int] | None, spends: Sequence[tuple[str, int, int]]) -> Any:
    """The decision cycle's budget as it stood at prep (``snap`` = max forks, max ticks, forks, ticks) after
    ``spends``: the inline threat think grants its FIX search from it, exactly as the cycle did before this
    branch (the spends themselves are applied to the player's cycle at finish)."""
    from bloonsim.decision.forkpool import CycleBudget

    mf, mt, f, t = snap if snap is not None else (None, None, 0, 0)
    cb = CycleBudget(max_forks=mf, max_ticks=mt, forks=int(f), ticks=int(t))
    for s in spends:
        cb.spend(*s)
    return cb


# ------------------------------------------------------------------------------------------------------------------
# run stages
# ------------------------------------------------------------------------------------------------------------------

def lethal_fewest(fix: Any, cands: Sequence[Any], dead: bool = False) -> Any:
    """[E10 match 9b fix 8] behaviour key ``threat.lethal_fewest``: a lethal forecast (``baseline_lost`` carries the
    death penalty) whose FIX search answered "no fix" (every candidate died too: r33-34, six threat thinks
    ``dead -> no fix`` with $3,801-7,691 in hand, 0 defensive buys, 129 lives lost to one MOAB) buys the candidate
    that loses the fewest lives, never worse than no purchase; on a tie of deaths the dearer purchase (more defence
    on the field when the forecast is wrong). A fix already chosen, or a non-lethal forecast, is returned as is."""
    from bloonsim.decision.search import DEATH_PENALTY, FixReport

    # [E10 match 10b] ``dead``: the failing plans' verdict says the board dies (an event / hold think's FIX baseline
    # is the last periodic allowance, never the death penalty: t24442 'dead -> no fix' with the knob on), or a table
    # row / the no-purchase column carries a death
    lethal = (int(fix.baseline_lost) >= int(DEATH_PENALTY) or bool(dead) if fix is not None else False)
    if fix is not None and not lethal:
        lethal = "-" in dict(getattr(fix, "deaths", None) or {}) or any(int(r[3]) >= int(DEATH_PENALTY)
                                                                        for r in (fix.table or ()))
    if fix is None or fix.choice is not None or not fix.table or not lethal:
        return fix
    by_label = {str(c.label): c for c in cands}
    deaths = dict(getattr(fix, "deaths", None) or {})

    def key(label: str, lost: int) -> tuple:  # alive before dead, a later death before an earlier, fewer lives
        return (1, -int(deaths[label]), 0) if label in deaths else (0, int(lost), 0)

    base = key("-", int(fix.baseline_lost)) if "-" in deaths else (1, float("inf"), 0)  # lethal: dead at worst
    rows = [r for r in fix.table if str(r[0]) in by_label and key(str(r[0]), int(r[3])) <= base]
    if not rows:
        return fix
    label, cost, held, lost = min(rows, key=lambda r: (key(str(r[0]), int(r[3])), int(r[3]), -float(r[1])))
    return FixReport(choice=by_label[str(label)], held_all=bool(held), lives_lost=int(lost),
                     baseline_lost=fix.baseline_lost, table=list(fix.table))


def no_purchase_forks(q: Any) -> int:
    """[dec-fork-horizon] The forks a FIX query spent on the no-purchase column (``vulnfinder.fix_with_reactions``
    with ``past_break_ticks``: set key ``<armed>|-``, outside ``max_forks``, forked only when no candidate held): its
    fork records (0 without records)."""
    from bloonsim.decision.vulnfinder import NO_FIX_LABEL

    tail = "|" + NO_FIX_LABEL
    return sum(1 for r in (getattr(q, "fork_records", None) or ())
               if str((getattr(r, "question", None) or {}).get("reaction_set") or "").endswith(tail))


def run_scan(inp: ThinkInput, stop: Any, ctx: ThinkContext) -> ThinkOutput:
    """[dec-defence] The field survival scan's purchase search (``vulnfinder.scan_fix`` on ``inp.params``, the
    no-purchase fork the decider ran passed as ``base``; the forks on ``ctx.forks``)."""
    from bloonsim.decision.vulnfinder import scan_fix

    out = ThinkOutput()
    p = dict(inp.params)
    n0 = int(p["base"].forks) if p.get("base") is not None else 0
    t0 = int(p["base"].ticks) if p.get("base") is not None else 0
    me = int(p.pop("me"))
    cands = p.pop("candidates")
    res = scan_fix(inp.state, me, ctx.gd, cands, executor=ctx.forks, should_stop=stop, **p)
    out.spends.append(("scan", int(res.forks) - n0, int(res.ticks) - t0))
    out.answer = res
    return out


def run_threat(inp: ThinkInput, stop: Any, ctx: ThinkContext) -> ThinkOutput:
    """The threat think's run (``threat`` periodic, ``event`` the re-check against the wave on the field,
    ``survive`` the counter-rush survive re-check): the THREAT / THREAT_EVENT / SURVIVE query, the early defence
    rule, the FIX search and the counter-rush race, on ``inp`` only."""
    from bloonsim.decision.queries import Budget

    x = inp.extra
    out = ThinkOutput()
    notes = out.notes
    survive = bool(x["survive"])
    rep = run_query(ctx, inp.qkind, inp.state, inp.params, inp.budget, tick=inp.tick, applies_at=inp.applies_at,
                    stop=stop, notes=notes).answer
    if x["event"] and not survive:
        rep.baseline_lost = int(x["allowance"])  # the last periodic baseline's allowance (the FIX search reads it)
    out.spends.append(("threat", int(rep.forks), int(rep.ticks)))
    fix = None
    early = None
    switched = False
    if rep.failing and not survive:
        early = early_defence(rep, **x["early"])
    fix_rep = rep if early is None else early["rep"]  # the early rule: only the plans a fix may be bought for
    classes = None
    if x.get("classes") is not None and not survive and fix_rep is not None and fix_rep.failing:
        # [dec-threat-classes] behaviour key threat.classes (decision/threats.py): watch / must (pre-empt or react) /
        # hold_by; the fix search runs for the plans to act on, a react-only fix waits for the send
        from bloonsim.decision.threats import classify, decide, restrict

        classes = decide(classify(fix_rep.failing, x["classes"], ctx.gd))
        keys = list(classes.targets)
        if x.get("lethal_fewest"):
            # [E10 match 10b r21-23] the absolute lethal rule: a plan the forecast says DIES is always a fix target,
            # whatever its class (watch / react / hold_by): a dead forecast never ends "no fix" unsearched
            keys += [v.plan.key for v in fix_rep.failing if v.verdict == "dead" and v.plan.key not in keys]
        fix_rep = restrict(fix_rep, keys) if keys else None
    cands = x["cands"]
    lethal_pick = None
    dead_now = bool(fix_rep is not None and any(v.verdict == "dead" for v in fix_rep.failing))
    if fix_rep is not None and fix_rep.failing and cands and not survive:
        fix_forks = x["fix_forks"]
        if fix_forks is None:  # inline: granted after the threat spend, as before (the cycle as it stood at prep)
            fix_forks, _ = _cycle_after(x["cycle"], out.spends).grant(int(x["vuln_fix_forks"]), None)
        if x.get("lethal_fewest") and dead_now:
            # [E10 match 10b] a dead forecast's FIX search forks every candidate at least once whatever the cycle has
            # left (a starved cycle grant left the table empty: "dead -> no fix" with cash in hand)
            fix_forks = max(int(fix_forks or 0), len(cands))
        # [dec-fork-horizon] threat.fork_past_break_ticks, frozen at prep (absent: the FIX default, the rule before)
        past = {"past_break_ticks": int(x["past_break_ticks"])} if x.get("past_break_ticks") else {}
        fq = run_query(ctx, "FIX", inp.state, dict(me=x["me"], report=fix_rep, policy=x["policy"], candidates=cands,
                                                  threats=x["fix_threats"], plan_discount=x["plan_discount"],
                                                  **x["common"], **past),
                       Budget(fix_forks, None), tick=inp.tick, applies_at=inp.applies_at, stop=stop, notes=notes)
        fix = fq.answer
        if x.get("lethal_fewest"):
            before = fix.choice if fix is not None else None
            # a time-stopped FIX keeps its partial table (vulnfinder returns the rows forked so far): read as is
            fix = lethal_fewest(fix, cands, dead=dead_now)
            if fix is not None and before is None and fix.choice is not None:
                lethal_pick = (str(fix.choice.label), float(fix.choice.cost), int(fix.lives_lost))
        n_worst = min(max(1, int(x["fix_threats"])), sum(1 for v in fix_rep.failing if v.verdict != "error"))
        spent = len(fix.table) * n_worst
        if past:  # [dec-fork-horizon] + the no-purchase column (``<armed>|-``), forked outside ``max_forks``
            spent += no_purchase_forks(fq)
        out.spends.append(("fix", spent, 0))
        if early is not None:
            fix, switched = prefer_plan_step(fix, cands)
    reserve = None
    if x.get("reserve") is not None and not survive:
        # [T6 wiring] behaviour key threat.reserve: the FIX search against the profile's next-round plan alone
        # (threats.reserve_target), its table read by threats.reserve_from_fix at finish
        from bloonsim.decision.threats import reserve_target, restrict

        rkey, rfail = reserve_target(rep, x["reserve"]["plan"])
        reserve = {"plan": rkey, "failing": rfail, "table": None}
        if rkey is not None and rfail and cands:
            rforks = x["reserve"].get("forks")
            if rforks is None:
                rforks, _ = _cycle_after(x["cycle"], out.spends).grant(int(x["vuln_fix_forks"]), None)
            past = {"past_break_ticks": int(x["past_break_ticks"])} if x.get("past_break_ticks") else {}
            rq = run_query(ctx, "FIX", inp.state, dict(me=x["me"], report=restrict(rep, [rkey]), policy=x["policy"],
                                                      candidates=cands, threats=1, plan_discount=x["plan_discount"],
                                                      **x["common"], **past),
                           Budget(rforks, None), tick=inp.tick, applies_at=inp.applies_at, stop=stop, notes=notes)
            reserve["table"] = list(rq.answer.table)
            out.spends.append(("fix", len(reserve["table"]) + (no_purchase_forks(rq) if past else 0), 0))
    race = None
    race_trace: list[tuple[dict[str, Any], Any]] = []
    if x["race_ok"] and not rep.safe:
        race, race_trace = race_deaths(ctx, rep, stop=stop, notes=notes, **x["race"])
        out.spends.append(("threat", int(race["forks"]), int(race["ticks"])))
    out.answer = rep
    out.extra = {"fix": fix, "early": early, "fix_rep": fix_rep, "switched": switched, "race": race,
                 "race_trace": race_trace}
    if lethal_pick is not None:
        out.extra["lethal_fewest"] = lethal_pick
    if reserve is not None:
        out.extra["reserve"] = reserve
    if classes is not None:
        # nothing to act on now: no plan to pre-empt and no fix found (or nothing targeted at all): no danger pause
        preempt = any(r.action == "preempt" and r.plan in classes.targets for r in classes.rows)
        out.extra["classes"] = classes
        out.extra["class_accept"] = bool(classes.accept or (not preempt and (fix is None or fix.choice is None)))
    return out


def wide_kill_spec(behaviour: Any) -> dict[str, Any] | None:
    """[T3] Behaviour key ``kill.wide`` (absent / false: None, the kill think as before): ``true`` or a mapping with
    ``forks`` (the kill search's fork budget, default ``rushes.WIDE_FORKS`` = 80), ``max_plans`` (default 256),
    ``max_sends`` (the send cap of a plan, default the lattice's), ``variant_top`` (default 4)."""
    from bloonsim.decision.rushes import WIDE_FORKS

    get = getattr(behaviour, "get", None)
    raw = get("kill.wide", None) if get is not None else None
    if not raw:
        return None
    spec: dict[str, Any] = {"forks": WIDE_FORKS, "max_plans": 256, "max_sends": None, "variant_top": 4}
    if isinstance(raw, Mapping):
        spec.update({k: raw[k] for k in spec if k in raw})
    return spec


def widen_kill(inp: ThinkInput, spec: Mapping[str, Any]) -> ThinkInput:
    """[T3 lattice width] The kill think's input with the wide lattice (``docs/decision/OVERHAUL_PLAN_2026-11-05.md``
    T3): the lattice prep enumerated (``params["expand"]``'s owner) rebuilt with the regrow zebra / rainbow / ceramic,
    camo lead and MOAB + regrow families (``rushes.Lattice.widened``), its plans and prep's in the big-first order
    (``rushes.big_first``: the dearest plan of every composition first), the near-kill step unconditional
    (``near_frac`` 0: the ``variant_top`` closest plans get their boost / regrow / camo variants whatever they took),
    and the fork budget raised to ``spec["forks"]`` (the ticks cap scaled with it). An input without a lattice (no
    ``expand`` owner) is returned unchanged."""
    from bloonsim.decision.queries import Budget
    from bloonsim.decision.rushes import Lattice, big_first

    p = dict(inp.params)
    lat = getattr(p.get("expand"), "__self__", None)
    if not isinstance(lat, Lattice):
        return inp
    wl = lat.widened(max_sends=spec.get("max_sends"))
    p["plans"] = big_first(list(wl.plans(int(spec.get("max_plans") or 256))) + list(p.get("plans") or ()))
    p["expand"] = wl.siblings
    p["variants"] = wl.variant_plans
    p["variant_top"] = max(int(p.get("variant_top", 0) or 0), int(spec.get("variant_top") or 0))
    p["near_frac"] = 0.0
    b = inp.budget if inp.budget is not None else Budget()
    f0 = int(b.forks or 0)
    want = max(f0, int(spec.get("forks") or 0))
    ticks = b.ticks if b.ticks is None or f0 <= 0 else int(round(int(b.ticks) * want / f0))
    return replace(inp, params=p, budget=Budget(want, ticks))


def reaction_log(res: Any) -> list[str]:
    """[T3] One line per forked plan of a ``KillResult``: ``<key> $<cost> <tags> | none=<verdict> <lives taken>/<lives>
    | <reaction>=<verdict> ... | -> robust|fragile|held|...`` (reactions in fork order; ``kill*`` = inferred from the
    combined fork). Pruned plans are left out."""
    out = []
    for v in getattr(res, "evaluated", ()) or ():
        if v.verdict == "pruned":
            continue
        rx = " ".join(f"{k}={x}" for k, x in (v.reactions or {}).items())
        end = ("robust" if v.robust else "fragile") if v.kill and v.robust is not None else v.verdict
        tags = ",".join(sorted(v.plan.tags)) or "-"
        out.append(f"{v.plan.key} ${v.plan.cost:.0f} [{tags}] | none={v.verdict} {v.lives_taken}/{v.lives_before}"
                   + (f" | {rx}" if rx else "") + f" | -> {end}" + (f" ({v.note})" if v.note else ""))
    return out


def run_kill(inp: ThinkInput, stop: Any, ctx: ThinkContext) -> ThinkOutput:
    """The kill think's run (``kill`` periodic or a rush event's, ``counter``): the KILL query. [T3] Behaviour
    ``kill.wide`` (:func:`wide_kill_spec`): the input widened first (:func:`widen_kill`) and every forked plan's
    per-reaction verdicts in the notes (``KILL_REACTIONS``, :func:`reaction_log`) and ``out.extra["reactions"]``."""
    out = ThinkOutput()
    spec = wide_kill_spec(ctx.behaviour)
    if spec is not None:
        inp = widen_kill(inp, spec)
    res = run_query(ctx, "KILL", inp.state, inp.params, inp.budget, tick=inp.tick, applies_at=inp.applies_at,
                    stop=stop, notes=out.notes).answer
    out.spends.append(("kill", int(res.forks), int(res.ticks)))
    out.answer = res
    if spec is not None:
        rows = reaction_log(res)
        out.extra["reactions"] = rows
        out.notes.append({"tick": int(inp.tick), "kind": "KILL_REACTIONS", "plans": len(inp.params.get("plans") or ()),
                          "forks": int(res.forks), "verdict": res.verdict, "rows": rows})
    return out


def run_curve(inp: ThinkInput, stop: Any, ctx: ThinkContext) -> ThinkOutput:
    """The kill curve's run: the KILL_CURVE query on the plans prep selected."""
    out = ThinkOutput()
    res = run_query(ctx, "KILL_CURVE", inp.state, inp.params, inp.budget, tick=inp.tick, applies_at=inp.applies_at,
                    stop=stop, notes=out.notes).answer
    out.spends.append(("curve", int(res.forks), int(res.ticks)))
    out.answer = res
    return out


def run_econ(inp: ThinkInput, stop: Any, ctx: ThinkContext) -> ThinkOutput:
    """The economy planner's run (``econ.plan`` on the frozen :class:`~.econ.EconInput` in ``inp.params["inp"]``:
    the baseline probe, then the hold / farm / wait forks at once on ``ctx.forks``; the moves' values)."""
    from bloonsim.decision.econ import plan

    out = ThinkOutput()
    p = inp.params
    v = plan(inp.state, ctx.gd, p["inp"], executor=ctx.forks, strip_attacker=bool(p.get("strip_attacker", False)))
    out.spends.append(("econ", int(v.forks), int(v.ticks)))
    out.answer = v
    return out


def run_loop(inp: ThinkInput, stop: Any, ctx: ThinkContext) -> ThinkOutput:
    """One tick of the anytime loop: the ANYTIME query (its ``cache`` is the player's ``VerdictCache`` inline, a
    ``verdicts.StagingCache`` deferred, whose writes the finish applies)."""
    out = ThinkOutput()
    forks, ticks = run_query(ctx, "ANYTIME", inp.state, inp.params, inp.budget, tick=inp.tick,
                             applies_at=inp.applies_at, anytime=True, stop=stop, notes=out.notes).answer
    out.spends.append(("verdicts", int(forks), int(ticks)))
    out.answer = (forks, ticks)
    return out
