"""Queries: the fork questions of the decision player behind one interface (branch ``act-queries``;
``docs/ACTION_SPACE_SCOPING_2026-10-19.md`` §2.1-§2.3, DESIGN.md "Queries").

    q = Query.run(state, QuerySpec(kind, params, Budget(forks, ticks), rng_samples=1), executor=ex, should_stop=fn)
    q.answer      # today's object: KillResult, VulnReport, FixReport, Lattice, Checkpoint list, ...
    q.complete    # False when the budget or the live deadline cut the question short (never safe, never a kill)
    q.forks, q.ticks, q.wall_s, q.applies_at, q.stopped_by_deadline
    q.fork_records  # one ForkRecord per fork the question consumed (schema §2.5, ``rng_sample`` per sample)

**Kinds** (one thin wrapper per entry of the scoping doc's §1.2 table, over today's functions, in today's argument
order, so a query's answer is the direct function's answer; the think group of :class:`~.player.SearchPlayer` calls
these and nothing else forks):

| kind | wraps | answer |
|---|---|---|
| ``LATTICE`` | ``rushes.lattice_for_state`` / ``vulnfinder.opponent_plans`` (pure) | :class:`LatticeAnswer` |
| ``CASH_PROJECTION`` | ``bounds.live_cash`` / ``live_estimate`` / ``live_regime`` (pure) | :class:`CashAnswer` |
| ``KILL`` / ``KILL_CURVE`` | ``killfinder.find_kill`` | ``KillResult`` |
| ``THREAT`` / ``THREAT_EVENT`` / ``SURVIVE`` | ``vulnfinder.find_vulnerabilities`` (event: its own forker and allowance; survive: ``live_armed``) | ``VulnReport`` |
| ``FIX`` | ``vulnfinder.fix_with_reactions`` | ``FixReport`` |
| ``RACE`` | the counter-rush race's re-forks (``player._race_deaths``) | :class:`RaceAnswer` |
| ``CHECKPOINT`` | ``checkpoints.reserve_schedule`` with ``vulnfinder.checkpoint_judge`` | ``list[Checkpoint]`` |
| ``ANYTIME`` | ``verdicts.VerdictCache.run_tasks`` (one tick of the anytime loop; ``anytime`` is always True) | ``(forks, ticks)`` |
| ``SPOT_SCORE`` | ``maps_ai.simscore.run_probe`` per probe job (offline) | ``list[ProbeResult]`` |
| ``LINE_EVAL`` | ``planner.evaluate_lines`` / ``planner.checkpoint_check`` (offline) | ``list[LineEval]`` / ``CheckpointResult`` |

(``ANYTIME`` is the "verdict cache / anytime loop" row of §1.2; §2.1's list folds it into the anytime flag of KILL
and THREAT, but one tick's tasks mix both kinds under one budget and must be consumed in one order, so it is a kind
of its own. The kill gate's lattices are LATTICE queries.)

**Budgets.** ``QuerySpec.budget`` is what the caller granted from ``forkpool.CycleBudget`` (forks; ticks, None =
no tick cap), exactly the numbers the player passed to ``KillBudget`` / ``VulnBudget`` before; the finders still
count their budgets on consumption only (:mod:`.forkpool`), so a query's answer, forks and ticks are identical on 0
or N workers. The caller spends ``q.forks`` / ``q.ticks`` from its cycle as before.

**Deadline.** ``should_stop`` is passed through to the finders as today (checked at every fork boundary of their
budget tests); the query records whether it fired (``stopped_by_deadline``), and such a result is incomplete.

**rng_samples** (DESIGN.md "Verdict flip rate across seeds and start offsets", coordinator decision 2026-10-19):
with ``K = rng_samples > 1`` a *gate verdict* (``GATE_KINDS``: KILL, THREAT, THREAT_EVENT, SURVIVE, FIX) is a vote
over the reference fork plus ``K - 1`` forks of the same question on copies of the state whose engine randomness is
re-drawn (:func:`perturb_rng`, seeds 1 .. K-1), run as parallel jobs like the start offsets and counted in the
budget on consumption (they are added to the answer's ``forks`` / ``ticks``; like the robust re-check of a kill, a
vote may overshoot the granted forks):

* KILL / KILL_CURVE: the robust kill the search found (``KillResult.best``) is re-asked per sample (the no-rush
  baseline for the frozen-defender cap when the search ran one, the no-reaction fork, every robustness set); it stays
  *robust* only if it kills in all K samples, else it is *fragile* (``verdict`` "fragile", ``best`` None, the plan
  in ``fragile`` with ``robust=False`` and the vote in its note, so the kill gate's memory keeps it as a failure);
* THREAT / THREAT_EVENT / SURVIVE: every plan the report holds (its final fork under its final reaction set, at the
  offset of its outcome, as the finder built the job) is re-forked per sample with that sample's own no-rush
  baseline allowance (M1) when the report ran a baseline; the plan stays *held* only if it is within the tolerance
  in at least K-1 of the K samples and dies in none, else its verdict is *unresolved* (never a hold: the report is
  not safe, the counter-rush is not cleared, the fix search runs as for any unresolved plan). A plan held by
  inference from a plan that flipped flips with it;
* FIX: the chosen candidate's threat forks are re-asked per sample under the same rule; a candidate that fails the
  vote is re-ranked as not held with its worst sample's loss, and the next choice is voted in turn until the choice is
  a voted one (or None).

Verdicts that only order or prune (the lattice, the anytime loop's re-validations, the kill finder's own pruning)
keep the single reference fork. ``rng_samples=1`` is today's behaviour exactly: no extra fork, no changed verdict.
Every sample's forks are in ``fork_records`` with ``question.rng_sample`` (0 = the reference) and the vote is in
``QueryResult.vote``. The B3 acceptance (fork == played match) holds because the played match is the reference
sample.

**Known inconsistencies of today's tooling** (scoping doc §1.3; reproduced, not changed; pinned by
``tests/decision/test_queries.py``):

(a) ``find_kill`` called directly defaults to ``killfinder.REACTIONS`` without ``income`` and ``reaction_delay=0``;
the player passes ``SearchConfig.kill_finder_reactions`` (with ``income``) and the dataset's p10 delay (72 ticks
hand-set). A KILL query takes whatever ``params`` say: the player's query passes the player's values, a bare query
gets the direct defaults.
(b) ``ReactionConfig()`` defaults (power gate off, scarcity 0, eco forks off) differ from the live values applied
only through ``ReactionConfig.from_script(live_policy=True)`` (``bounds.json`` ``power_policy``).
(c) start-offset defaults differ: ``find_vulnerabilities`` defaults to ``(0,)``, ``checkpoint_judge`` to
``DEFAULT_START_OFFSETS``; the player passes ``SearchConfig.threat_start_offsets`` to both.
(d) ``decision/latency.py`` passed a ``decision.executor.PoolExecutor`` as ``SearchPlayer(executor=)`` (the
checkpoint schedule's batch executor, which has no ``open``), so its thinks ran on ``SearchConfig.fork_workers``
(0: in-process) whatever ``workers`` said. Verified and fixed on this branch: ``latency.make_player`` builds the
finders' executor with ``forkpool.executor_for(workers, gd)`` and passes it as ``fork_executor=``.
"""

from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

KINDS: tuple[str, ...] = ("LATTICE", "KILL", "KILL_CURVE", "THREAT", "THREAT_EVENT", "SURVIVE", "RACE", "FIX",
                          "CHECKPOINT", "CASH_PROJECTION", "SPOT_SCORE", "LINE_EVAL", "ANYTIME", "GATE")
#: kinds whose answer is a gate verdict (a kill that is sent, a hold that is accepted, a fix bought because it
#: holds): the ``rng_samples`` vote applies to these only
GATE_KINDS: frozenset[str] = frozenset({"KILL", "KILL_CURVE", "THREAT", "THREAT_EVENT", "SURVIVE", "FIX"})
#: the fork role recorded per kind (``ForkRecord.ids.role``)
ROLES: dict[str, str] = {"KILL": "kill", "KILL_CURVE": "curve", "THREAT": "threat", "THREAT_EVENT": "event",
                         "SURVIVE": "survive", "RACE": "race", "FIX": "fix", "CHECKPOINT": "checkpoint",
                         "ANYTIME": "loop", "SPOT_SCORE": "spot", "LINE_EVAL": "line", "LATTICE": "lattice",
                         "CASH_PROJECTION": "cash", "GATE": "gate"}
HELD = "held"


# ------------------------------------------------------------------------------------------------------------------
# spec and result
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Budget:
    """Forks (None = the wrapped function's default) and simulated ticks (None = no tick cap) a query may consume;
    never wall time."""

    forks: int | None = None
    ticks: int | None = None


@dataclass(frozen=True, slots=True)
class QuerySpec:
    """One question. ``params``: the wrapped function's keyword arguments (module docstring per kind; treated as
    read-only). ``rng_samples``: the vote size for gate verdicts (1 = the reference fork only). ``anytime``: the
    question may return with what it has (``complete`` False); ``ANYTIME`` queries always do. ``query_id``: the
    caller's label (``"<kind>@<tick>"`` in the player), copied into every fork record."""

    kind: str
    params: Mapping[str, Any] = field(default_factory=dict)
    budget: Budget = Budget()
    rng_samples: int = 1
    anytime: bool = False
    query_id: str = ""

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown query kind {self.kind!r}; one of {KINDS}")
        if int(self.rng_samples) < 1:
            raise ValueError("rng_samples must be >= 1")


@dataclass(slots=True)
class ForkRecord:
    """One fork of a query (scoping doc §2.5; a thin local form of ``declog.ForkRecord`` until branch ``act-log``
    lands, then the same groups). ``ids``: fork_id, query_id, role, rng_sample; ``question``: side, plan, reaction
    set, start offset, attacker cash, tolerance, allowance, defender model, end tick, escalation; ``answer``: the
    fork record's fields (verdict, lives, leak / death ticks, ticks, bought, rejected, reactions fired, note) plus
    ``resolved`` / ``pruned`` / ``source``; ``order``: the plan's prior rank and score; ``versions``: base tick,
    behaviour hash."""

    ids: dict[str, Any]
    question: dict[str, Any]
    answer: dict[str, Any]
    order: dict[str, Any] = field(default_factory=dict)
    versions: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"ids": dict(self.ids), "question": dict(self.question), "answer": dict(self.answer),
                "order": dict(self.order), "versions": dict(self.versions)}


@dataclass(slots=True)
class QueryResult:
    kind: str
    answer: Any
    complete: bool
    forks: int
    ticks: int
    wall_s: float
    applies_at: int | None
    fork_records: list[ForkRecord]
    stopped_by_deadline: bool
    summary: str = ""
    #: ``rng_samples > 1``: {"samples": K, "plans": {plan key: {"ref": verdict, "samples": [...], "verdict": ...}},
    #: "changed": [plan keys whose verdict the vote changed]}; None without a vote
    vote: dict[str, Any] | None = None
    query_id: str = ""

    def note(self) -> dict[str, Any]:
        """The light per-think record (``DecisionRecord.thinks`` of §2.5): no fork records."""
        return {"kind": self.kind, "query_id": self.query_id, "forks": int(self.forks), "ticks": int(self.ticks),
                "wall_ms": round(self.wall_s * 1000.0, 2), "complete": bool(self.complete),
                "stopped_by_deadline": bool(self.stopped_by_deadline), "applies_at": self.applies_at,
                "answer": self.summary, "vote": None if self.vote is None else
                {"samples": self.vote.get("samples"), "changed": list(self.vote.get("changed", ()))}}


@dataclass(slots=True)
class LatticeAnswer:
    """``LATTICE``: the lattice (None for the opponent's plan list of ``opponent_plans``) and its plans."""

    lattice: Any
    plans: list[Any]


@dataclass(slots=True)
class CashAnswer:
    """``CASH_PROJECTION``: the opponent cash the live finders plan with, its regime and estimate
    (``bounds.live_cash`` / ``live_regime`` / ``live_estimate``), and the belief's income upper bound."""

    cash: float
    regime: str
    estimate: Any
    income_hi: float | None = None


@dataclass(slots=True)
class RaceAnswer:
    """``RACE``: (plan, ForkOutcome) of every re-fork run, in order (the loop stops at the first death or error, as
    the player's race did), with the forker's consumption."""

    outcomes: list[tuple[Any, Any]]
    forks: int
    ticks: int


# ------------------------------------------------------------------------------------------------------------------
# the RNG knob (the seed axis of tools/bench_flips.py; the canonical implementation lives here)
# ------------------------------------------------------------------------------------------------------------------

def perturb_rng(state: Any, seed: int) -> Any:
    """A copy of ``state`` with the engine's randomness re-drawn from ``seed`` and every input identical (DESIGN.md
    "Verdict flip rate across seeds and start offsets", knob "redraw"): each tower object's ``rng_state`` (both
    fields, in (field, id) order), ``MatchState.rng`` (``RngStreams(seed)``) and the held round seed. The seed
    derivation keeps ``bench_flips``'s salt, so sample ``s`` here is sample ``s`` of the stored flip results."""
    from bloonsim.match.snapshot import clone_state
    from bloonsim.rng import RngStreams, Stream, fnv1a64, splitmix64

    st = clone_state(state, drop_events=True)
    g = Stream(state=splitmix64((int(seed) * 0x9E3779B97F4A7C15 ^ fnv1a64("bench_flips")) & ((1 << 64) - 1)))
    for side in st.sides:
        for tid in sorted(side.towers):
            side.towers[tid].rng_state = g.minstd_seed()
    st.rng = RngStreams(seed=int(g.next_u64() & 0x7FFFFFFFFFFFFFFF))
    if st.round.round_seed:
        st.round.round_seed = st.rng.get("host.round_seed").minstd_seed()
    from bloonsim.decision.forkpool import note_derived

    note_derived(st, state, ("perturb_rng", int(seed)))  # a forker built on ``st`` ships as (state, this op)
    return st


# ------------------------------------------------------------------------------------------------------------------
# the logging executor: every fork a question consumes, as the finder consumed it
# ------------------------------------------------------------------------------------------------------------------

class _Deadline:
    """``should_stop`` with a memory of whether it fired (``stopped_by_deadline``)."""

    __slots__ = ("fn", "fired")

    def __init__(self, fn: Callable[[], bool]) -> None:
        self.fn = fn
        self.fired = False

    def __call__(self) -> bool:
        r = bool(self.fn())
        if r:
            self.fired = True
        return r


class _LogSession:
    """A session of the inner executor that records every record the finder consumed (jobs are not changed)."""

    __slots__ = ("ex", "inner", "forker")

    def __init__(self, ex: "_LogExecutor", inner: Any, forker: Any) -> None:
        self.ex = ex
        self.inner = inner
        self.forker = forker

    @property
    def lookahead(self) -> int:
        return int(getattr(self.inner, "lookahead", 0))

    def prefetch(self, jobs: Iterable[Any]) -> None:
        self.inner.prefetch(jobs)

    def prefetch_all(self, jobs: Iterable[Any]) -> None:
        f = getattr(self.inner, "prefetch_all", None)
        if f is not None:
            f(jobs)

    def result(self, job: Any) -> Any:
        rec = self.inner.result(job)
        self.ex.log.append((self.forker, job, rec, self.ex.sample))
        return rec

    def results(self, jobs: Sequence[Any]) -> list[Any]:
        recs = self.inner.results(jobs)
        self.ex.log.extend((self.forker, j, r, self.ex.sample) for j, r in zip(jobs, recs))
        return recs

    def close(self) -> None:
        self.inner.close()


class _LogExecutor:
    """Wraps the caller's executor (``forkpool.resolve_executor``) for one query: same sessions, same records, plus
    the log of (forker, job, record, rng sample) in consumption order. Never closes the inner executor."""

    def __init__(self, inner: Any) -> None:
        from bloonsim.decision.forkpool import resolve_executor

        self.inner = resolve_executor(inner)
        self.log: list[tuple[Any, Any, Any, int]] = []
        self.sample = 0

    @property
    def workers(self) -> int:
        return int(getattr(self.inner, "workers", 0))

    @property
    def lookahead(self) -> int:
        return int(getattr(self.inner, "lookahead", 0))

    def open(self, forker: Any) -> _LogSession:
        return _LogSession(self, self.inner.open(forker), forker)

    def close(self) -> None:
        return None


def _plain(v: Any) -> Any:
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, frozenset):
        return sorted(str(x) for x in v)
    if dataclasses.is_dataclass(v) and not isinstance(v, type):  # [C10-1b] fields marked record=False stay out
        return {f.name: _plain(getattr(v, f.name)) for f in dataclasses.fields(v) if f.metadata.get("record", True)}
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    return repr(v)


def plan_dict(p: Any) -> dict[str, Any] | None:
    """A ``RushPlan`` as the record's ``question.plan`` (key and the fields of §2.5)."""
    if p is None:
        return None
    return {"key": str(p.key), "composition": [[str(k), int(n)] for k, n in getattr(p, "composition", ())],
            "cost": round(float(p.cost), 2), "rbe": int(getattr(p, "rbe", 0)), "spacing": getattr(p, "spacing", ""),
            "boost": getattr(p, "boost", ""), "level": getattr(p, "level", 0),
            "fraction": getattr(p, "fraction", 1.0), "purchase_ticks": [int(t) for t in p.purchase_ticks],
            "first_spawn_tick": getattr(p, "first_spawn_tick", None), "boost_tick": getattr(p, "boost_tick", None),
            "tick0": getattr(p, "tick0", None), "n_sends": len(getattr(p, "sends", ()))}


def _records(logex: _LogExecutor, kind: str, query_id: str, *, plans: Sequence[Any] = (), source: str = "think",
             versions: Mapping[str, Any] | None = None, start: int = 0) -> list[ForkRecord]:
    """The fork records of the log entries from index ``start`` on."""
    role = ROLES.get(kind, kind.lower())
    rank = {p.key: i for i, p in enumerate(plans)} if plans else {}
    first: dict[str, int] = {}
    for _, job, _, _ in logex.log[start:]:
        p = job.plan
        if p is not None and p.purchase_ticks:
            t = int(p.purchase_ticks[0])
            if p.key not in first or t < first[p.key]:
                first[p.key] = t
    out: list[ForkRecord] = []
    for i, (forker, job, rec, sample) in enumerate(logex.log[start:], start):
        p = job.plan
        offset = 0
        if p is not None and p.purchase_ticks and p.key in first:
            offset = int(p.purchase_ticks[0]) - first[p.key]
        a = getattr(forker, "attacker", None)
        ms = getattr(forker, "_ms", None)
        question: dict[str, Any] = {
            "kind": job.kind, "side": getattr(forker, "side", None), "plan": plan_dict(p),
            "reaction_set": ("+".join(job.reactions) or "none") if job.kind == "kill" else job.set_key,
            "set_key": job.set_key, "leak_hint": job.leak_hint, "start_offset": offset,
            "attacker_cash": (round(float(ms.players[a].cash), 2) if ms is not None and a is not None else None),
            "tolerance": getattr(forker, "tolerance", None),
            "allowance": int(job.allowance) if job.kind == "vuln" else None,
            "defender_model": ({"delay": int(getattr(forker, "reaction_delay", 0)),
                                "places": bool(getattr(forker, "places", False)),
                                "forks": int(getattr(forker, "defender_forks", 0))} if job.kind == "kill" else None),
            "end_tick": job.end_tick, "escalated": int(job.escalation), "rng_sample": int(sample)}
        ans = _plain(rec) if dataclasses.is_dataclass(rec) else {"verdict": getattr(rec, "verdict", None)}
        if not isinstance(ans, dict):
            ans = {"verdict": getattr(rec, "verdict", None)}
        v = str(ans.get("verdict", ""))
        ans.update(resolved=v not in ("unresolved", "error", ""), pruned=False, source=source, wall_ms=None,
                   worker=None)
        order = {"prior_rank": rank.get(p.key) if p is not None else None,
                 "prior_score": float(getattr(p, "prior", 0.0)) if p is not None else None, "model_hash": None}
        out.append(ForkRecord(ids={"fork_id": i, "query_id": query_id, "role": role, "rng_sample": int(sample)},
                              question=question, answer=ans, order=order,
                              versions={"base_tick": getattr(forker, "tick0", None), **dict(versions or {})}))
    return out


def _pick(params: Mapping[str, Any], names: Iterable[str]) -> dict[str, Any]:
    """The keyword arguments of ``names`` present in ``params`` (absent ones keep the function's defaults)."""
    return {k: params[k] for k in names if k in params}


# ------------------------------------------------------------------------------------------------------------------
# the query
# ------------------------------------------------------------------------------------------------------------------

_KILL_KW = ("sim_s", "lives_margin", "reactions", "assume_ready", "strip_attacker", "require_native", "attacker_cash",
            "expand", "finder", "escalate", "reaction_delay", "places", "defender_forks", "defender_towers",
            "defender_fixes", "shadow", "robust_mode", "variants", "variant_top", "near_frac", "boost_twin",
            "observed_profile", "cache", "sig", "now")  # [speculate] cache / sig / now: the robust stage reads first
_VULN_KW = ("opp_cash", "tolerance", "sim_s", "armed_from", "next_decision", "period", "stamp_delay", "candidates",
            "strip_attacker", "require_native", "default_armed", "gate_frac", "escalate", "trigger",
            "trigger_classes", "trigger_exclude", "trigger_price", "baseline_leaks", "start_offsets", "shadow")
_FIX_KW = ("opp_cash", "threats", "sim_s", "armed_from", "next_decision", "period", "stamp_delay", "plan_discount",
           "strip_attacker", "past_break_ticks")
_JUDGE_KW = ("belief", "max_forks", "max_plans", "tolerance_frac", "sim_s", "period", "spacing_options",
             "default_armed", "tolerance_fn", "boost", "start_offsets")
_SCHED_KW = ("horizon_rounds", "next_round_in", "evaluate", "max_checkpoints", "rushes_per_checkpoint",
             "tolerance_frac", "sim_s", "cash_model")
_LATTICE_KW = ("cash", "income", "powers", "spacing_options", "max_variants", "max_pairs", "horizon_s", "prior",
               "exclude", "order", "board_camo", "boost_variants")
_OPP_KW = ("cash", "income", "belief", "spacing_options", "max_plans", "max_variants", "max_pairs", "horizon_s",
           "boost", "minimal", "cheap", "prior", "boost_variants")


class Query:
    """``Query.run(state, spec, *, executor=None, should_stop=None, behaviour=None, gd=None)`` (module docstring).
    ``executor``: the finders' fork executor (``forkpool``; None = the default in-process one); ``behaviour``: the
    versioned behaviour of branch ``act-behaviour`` (only its ``hash`` is stamped into the records here)."""

    @staticmethod
    def run(state: "MatchState | None", spec: QuerySpec, *, executor: Any = None, should_stop: Any = None,
            behaviour: Any = None, gd: "GameData | None" = None) -> QueryResult:
        from bloonsim.analysis._core import get_gd

        t0 = time.perf_counter()
        p = spec.params
        gd = get_gd(gd if gd is not None else p.get("gd"))
        dl = _Deadline(should_stop) if should_stop is not None else None
        logex = _LogExecutor(executor)
        versions = {"behaviour_hash": getattr(behaviour, "hash", None), "query_kind": spec.kind}
        fn = _RUNNERS[spec.kind]
        answer, complete, forks, ticks, summary, vote = fn(state, spec, gd, logex, dl)
        stopped = dl is not None and dl.fired
        recs = _records(logex, spec.kind, spec.query_id, plans=p.get("plans", ()) or (),
                        source="loop" if spec.kind == "ANYTIME" else "think", versions=versions)
        return QueryResult(kind=spec.kind, answer=answer, complete=bool(complete) and not stopped, forks=int(forks),
                           ticks=int(ticks), wall_s=time.perf_counter() - t0, applies_at=p.get("applies_at"),
                           fork_records=recs, stopped_by_deadline=stopped, summary=summary, vote=vote,
                           query_id=spec.query_id)


# ---- pure kinds ----

def _run_lattice(state: Any, spec: QuerySpec, gd: Any, logex: _LogExecutor, dl: Any) -> tuple:
    p = spec.params
    prior = p.get("prior")
    if prior is not None and getattr(prior, "mode", "formula") != "formula" and state is not None:
        # [train-prior] a learned / shadow plan prior is bound to the defender's board before the lattice is built
        # (the opponent for our kill lattice, ``me`` for the threat lattice): ``forkprior.context_features``
        from bloonsim.decision.forkprior import context_features

        defender = int(p["me"]) if p.get("opponent") else 1 - int(p["sender"])
        p = {**p, "prior": prior.bind(context_features(state, defender, gd))}
    if p.get("opponent"):
        from bloonsim.decision.vulnfinder import opponent_plans

        plans = opponent_plans(state, int(p["me"]), gd, **_pick(p, _OPP_KW))
        return LatticeAnswer(None, list(plans)), True, 0, 0, f"{len(plans)} opponent plans", None
    from bloonsim.decision.rushes import lattice_for_state

    base = p.get("derive_from")
    if base is not None and _derivable(base, p):
        # act-fast §3: the kill gate's second horizon and the kill curve's levels derive from the first lattice
        # (same view, catalogue, round, powers, spacings, prior: only the cash / horizon differ: ``Lattice.derive``)
        lat = base.derive(cash=p.get("cash"), horizon_s=p.get("horizon_s"))
    else:
        lat = lattice_for_state(state, int(p["sender"]), gd, **_pick(p, _LATTICE_KW))
    n = p.get("max_plans")
    plans = list(lat.plans(int(n))) if n is not None else []
    return LatticeAnswer(lat, plans), True, 0, 0, f"{len(plans)} plans" if n is not None else "lattice", None


def _derivable(base: Any, p: Mapping[str, Any]) -> bool:
    """The LATTICE query's options other than cash / horizon equal the base lattice's (spacings, pairs, variants,
    the plan prior, the income): then ``base.derive`` is the fresh build; else the query builds fresh."""
    from bloonsim.decision.rushes import DEFAULT_SPACINGS, parse_spacings

    _, _, max_variants, max_pairs, _ = base._args
    if parse_spacings(p.get("spacing_options", DEFAULT_SPACINGS)) != base.spacings:
        return False
    if "max_pairs" in p and int(p["max_pairs"]) != int(max_pairs):
        return False
    if "max_variants" in p and p["max_variants"] != max_variants:
        return False
    if "income" in p and p["income"] is not None and float(p["income"]) != float(base.view.income):
        return False
    if frozenset(p.get("exclude") or ()) != frozenset(getattr(base, "excluded", ()) or ()):
        return False  # [dec-rush] another set of sets the game refused
    if (str(p.get("order", "lattice")) != str(getattr(base, "order", "lattice"))
            or bool(p.get("board_camo", False)) != bool(getattr(base, "board_camo", False))
            or bool(p.get("boost_variants", False)) != bool(getattr(base, "boost_variants", False))):
        return False  # [dec-powers] another pair order / camo pruning / boost power
    prior = p.get("prior")
    return prior is None or prior == base.prior


def _run_cash(state: Any, spec: QuerySpec, gd: Any, logex: _LogExecutor, dl: Any) -> tuple:
    from bloonsim.decision.bounds import live_cash, live_estimate, live_regime

    p = spec.params
    model, cfg = p["model"], p["cfg"]
    cash = float(live_cash(model, cfg))
    regime = live_regime(model, cfg)
    inc = None
    if state is not None and model is not None and callable(getattr(model, "income_hi", None)):
        inc = float(model.income_hi(state))
    return CashAnswer(cash, regime, live_estimate(model, cfg), inc), True, 0, 0, f"${cash:.0f} {regime}", None


# ---- kill ----

def _kill_budget(spec: QuerySpec) -> Any:
    from bloonsim.decision.killfinder import KillBudget

    p = spec.params
    if p.get("kill_budget") is not None:
        return p["kill_budget"]
    kw: dict[str, Any] = {"max_ticks": spec.budget.ticks}
    if spec.budget.forks is not None:
        kw["max_forks"] = int(spec.budget.forks)
    for k in ("refine_forks", "robust", "report_reactions", "stop_at_first_robust", "baseline", "prune_margin",
              "cost_prune"):
        if k in p:
            kw[k] = p[k]
    return KillBudget(**kw)


def _run_kill(state: Any, spec: QuerySpec, gd: Any, logex: _LogExecutor, dl: Any) -> tuple:
    from bloonsim.decision import killfinder  # module lookup at call time: tests plant ``killfinder.find_kill``

    p = spec.params
    bud = _kill_budget(spec)
    kw = _pick(p, _KILL_KW)
    res = killfinder.find_kill(state, int(p["side"]), p["plans"], bud, gd=gd, executor=logex, should_stop=dl, **kw)
    vote = None
    if int(spec.rng_samples) > 1:
        vote = _vote_kill(res, spec, state, gd, logex, bud, kw)
    best = res.best
    summary = (f"kill {best.plan.key} ${best.plan.cost:.0f}" if best is not None else
               f"{res.verdict}" + (f" (fragile {res.fragile.plan.key})" if res.fragile is not None else ""))
    return res, not res.exhausted, res.forks, res.ticks, summary, vote


def _vote_kill(res: Any, spec: QuerySpec, state: Any, gd: Any, logex: _LogExecutor, bud: Any,
               kw: Mapping[str, Any]) -> dict[str, Any] | None:
    """The kill side of the vote (module docstring ``rng_samples``)."""
    from bloonsim.decision.killfinder import KillFinder

    K = int(spec.rng_samples)
    vote: dict[str, Any] = {"samples": K, "plans": {}, "changed": []}
    v = res.best
    if v is None or K <= 1:
        return vote
    plan = v.plan
    side = int(spec.params["side"])
    fkw = {k: kw[k] for k in ("sim_s", "lives_margin", "reactions", "assume_ready", "strip_attacker", "require_native",
                              "attacker_cash", "escalate", "reaction_delay", "places", "defender_forks",
                              "defender_towers", "defender_fixes", "robust_mode", "observed_profile") if k in kw}
    finders: list[tuple[int, Any]] = []
    for s in range(1, K):
        kf = KillFinder(perturb_rng(state, s), side, gd, executor=logex, **fkw)

        def follow(job: Any, rec: Any, kf: Any = kf) -> list[Any]:  # the robust sets of an arriving kill
            if job.plan is not None and not job.reactions and rec.verdict == "kill" and kf.reactions:
                return [kf.kill_job(job.plan, rs, leak_hint=rec.leak_tick) for rs in kf.robust_sets()]
            return []

        kf.followups = follow
        finders.append((s, kf))
    baseline = bool(bud.baseline)
    jobs: dict[int, list[Any]] = {}
    for s, kf in finders:
        hz = max(kf.horizon_end(plan), kf.horizon_end(None))
        js = ([kf.kill_job(None, end_tick=hz)] if baseline else []) + [kf.kill_job(plan)]
        jobs[s] = js
        if kf.lookahead:
            kf.session().prefetch_all(js)
    samples: list[dict[str, Any]] = [{"sample": 0, "verdict": "kill", "robust": True, "lives_taken": v.lives_taken}]
    forks = ticks = 0
    try:
        for s, kf in finders:
            logex.sample = s
            natural = None
            verdict = None
            js = list(jobs[s])
            if baseline:
                b = kf.fork(js.pop(0))
                if b.verdict == "kill" and b.death_tick is not None and b.death_tick < kf.horizon_end(None):
                    verdict = "already"
                else:
                    natural = b.leak_tick

            def capped(f: Any) -> str:
                if f.verdict == "kill" and natural is not None and f.death_tick is not None and f.death_tick >= natural:
                    return "unresolved"
                return str(f.verdict)

            lives = 0
            if verdict is None:
                f = kf.fork(js.pop(0))
                verdict = capped(f)
                lives = int(f.lives_taken)
                if verdict == "kill":
                    for rs in kf.robust_sets():
                        r = kf.fork(kf.kill_job(plan, rs, leak_hint=f.leak_tick))
                        lives = int(r.lives_taken)
                        if capped(r) != "kill":
                            verdict = "fragile"
                            break
            samples.append({"sample": s, "verdict": verdict, "robust": verdict == "kill", "lives_taken": lives})
    finally:
        for _, kf in finders:
            forks += kf.forks
            ticks += kf.ticks
            kf.close()
        logex.sample = 0
    res.forks += forks
    res.ticks += ticks
    k = sum(1 for x in samples if x["verdict"] == "kill")
    vote["plans"][plan.key] = {"ref": "kill", "samples": samples, "verdict": "kill" if k == K else "fragile"}
    if k < K:
        v.robust = False
        v.reactions["rng_vote"] = f"{k}/{K}"
        v.note = (v.note + "; " if v.note else "") + f"rng vote: kill in {k} of {K} samples (fragile)"
        if res.fragile is None or v.plan.cost < res.fragile.plan.cost:
            res.fragile = v
        res.best = None
        res.verdict = "fragile"
        vote["changed"].append(plan.key)
    return vote


# ---- threat / event / survive ----

def _vuln_budget(spec: QuerySpec) -> Any:
    from bloonsim.decision.vulnfinder import VulnBudget

    p = spec.params
    if p.get("vuln_budget") is not None:
        return p["vuln_budget"]
    kw: dict[str, Any] = {"max_ticks": spec.budget.ticks}
    if spec.budget.forks is not None:
        kw["max_forks"] = int(spec.budget.forks)
    for k in ("max_pairs", "verify_armed", "prune", "baseline"):
        if k in p:
            kw[k] = p[k]
    return VulnBudget(**kw)


def _run_threat(state: Any, spec: QuerySpec, gd: Any, logex: _LogExecutor, dl: Any) -> tuple:
    from bloonsim.decision import vulnfinder

    p = spec.params
    me = int(p["me"])
    plans, policy = p["plans"], p["policy"]
    bud = _vuln_budget(spec)
    kw = _pick(p, _VULN_KW)
    live_armed = bool(p.get("live_armed", spec.kind == "SURVIVE"))
    forker = p.get("forker")
    own = False
    if forker is None and spec.kind in ("THREAT_EVENT", "SURVIVE"):
        # the event re-check's forker (player._vuln_think): no baseline fork, the given allowance
        forker = vulnfinder.VulnForker(state, me, gd, sim_s=kw.get("sim_s", 15.0), attacker_cash=kw.get("opp_cash"),
                                       tolerance=int(kw.get("tolerance", 0)), next_decision=kw.get("next_decision"),
                                       period=int(kw.get("period", 6)), stamp_delay=int(kw.get("stamp_delay", 0)),
                                       strip_attacker=bool(kw.get("strip_attacker", False)), executor=logex,
                                       escalate=float(kw.get("escalate", 0.0)))
        forker.allowance = int(p.get("allowance", 0))
        own = True
    try:
        rep = vulnfinder.find_vulnerabilities(state, me, plans, policy, bud, gd=gd, executor=logex, forker=forker,
                                              live_armed=live_armed, should_stop=dl, **kw)
    finally:
        if own:
            forker.close()
    vote = None
    if int(spec.rng_samples) > 1:
        vote = _vote_threat(rep, spec, state, me, gd, logex, policy, kw)
    worst = rep.failing[0] if rep.failing else None
    summary = f"armed {rep.armed_key}; {rep.status}" + (f" worst {worst.plan.key}:{worst.verdict}" if worst else "")
    return rep, rep.complete, rep.forks, rep.ticks, summary, vote


def _allow_from(leaks: Sequence[tuple[int, int]], forker: Any, plan: Any) -> int:
    """M1: the baseline's lives lost before ``plan``'s horizon ends (``find_vulnerabilities.allow_for``)."""
    cut = forker.horizon_end(plan) - int(forker.tick0)
    return max((int(n) for t, n in leaks if int(t) < cut), default=0)


def _vote_threat(rep: Any, spec: QuerySpec, state: Any, me: int, gd: Any, logex: _LogExecutor, policy: Any,
                 kw: Mapping[str, Any]) -> dict[str, Any]:
    """The hold side of the vote (module docstring ``rng_samples``)."""
    from bloonsim.decision.vulnfinder import VulnForker, shift_plan

    K = int(spec.rng_samples)
    #: [dec-threat-classes] "strict" (above) or "majority": held / not held by more than half of the K samples, the
    #: failing plans (broken / dead under their final set) re-forked too (behaviour key ``threat.vote``)
    rule = str(spec.params.get("vote_rule", "strict") or "strict")
    vote: dict[str, Any] = {"samples": K, "plans": {}, "changed": []}
    if rule != "strict":
        vote["rule"] = rule
    entries = list(logex.log)
    if K <= 1 or not entries:
        return vote
    ref_vf = entries[-1][0]
    base_job = next((j for f, j, r, _ in entries if j.plan is None and j.set_key == "baseline"), None)
    cands: list[tuple[Any, Any, Any]] = []
    for v in rep.vulns:
        if rule == "majority" and v.verdict in ("broken", "dead"):
            # a failing plan's ``inferred`` is mostly a note on its own fork ("nothing holds it", "armed ... not
            # forked"): only a pruning inference (no fork of its own) is left out
            if v.inferred.startswith(("broken:", "held:")):
                continue
        elif v.inferred or v.verdict != HELD:
            continue
        o = v.outcome or v.base
        if o is None:
            continue
        want = tuple(shift_plan(v.plan, int(o.offset)).purchase_ticks) if v.plan.sends else tuple(v.plan.purchase_ticks)
        job = next((j for f, j, r, _ in reversed(entries)
                    if j.plan is not None and j.plan.key == v.plan.key and j.set_key == o.set_key
                    and tuple(j.plan.purchase_ticks) == want and j.escalation == 0), None)
        if job is not None:
            cands.append((v, o, job))
    if not cands:
        return vote
    forkers: list[tuple[int, Any]] = []
    for s in range(1, K):
        vf = VulnForker(perturb_rng(state, s), me, gd, sim_s=float(ref_vf.sim_s), attacker_cash=kw.get("opp_cash"),
                        tolerance=int(ref_vf.tolerance), next_decision=int(ref_vf.next_decision),
                        period=int(ref_vf.period), stamp_delay=int(ref_vf.stamp_delay),
                        strip_attacker=bool(kw.get("strip_attacker", False)), executor=logex,
                        escalate=float(ref_vf.escalate))
        vf.set_eco_stream(getattr(ref_vf, "_eco", ()))
        vf.lethal_check = bool(getattr(ref_vf, "lethal_check", False))
        vf.allowance = int(ref_vf.allowance)
        forkers.append((s, vf))
    bjobs: dict[int, Any] = {}
    if base_job is not None:
        for s, vf in forkers:
            hz = max(vf.horizon_end(j.plan) for _, _, j in cands)
            bjobs[s] = replace(base_job, end_tick=max(int(base_job.end_tick or 0), hz))
            if vf.lookahead:
                vf.session().prefetch_all([bjobs[s]])
    results: dict[int, list[Any]] = {}
    forks = ticks = 0
    try:
        plan_jobs: dict[int, list[Any]] = {}
        for s, vf in forkers:
            logex.sample = s
            leaks: Sequence[tuple[int, int]] | None = None
            if s in bjobs:
                b = vf.fork(bjobs[s])
                leaks = tuple(b.leaks)
                rep.trace.append({"plan": "baseline", "cost": 0.0, "rbe": 0, **b.as_dict(), "rng_sample": s})
            js = []
            for v, o, job in cands:
                al = job.allowance if leaks is None else _allow_from(leaks, vf, job.plan)
                js.append(replace(job, allowance=int(al), end_tick=None, escalation=0))
            plan_jobs[s] = js
            if vf.lookahead:
                vf.session().prefetch_all(js)
        for s, vf in forkers:
            logex.sample = s
            out = []
            for (v, o, job), j in zip(cands, plan_jobs[s]):
                r = vf.fork(j)
                r.offset = int(o.offset)
                rep.trace.append({"plan": v.plan.key, "cost": round(v.plan.cost, 2), "rbe": v.plan.rbe,
                                  **r.as_dict(), "rng_sample": s})
                out.append(r)
            results[s] = out
    finally:
        for _, vf in forkers:
            forks += vf.forks
            ticks += vf.ticks
            vf.close()
        logex.sample = 0
    rep.forks += forks
    rep.ticks += ticks
    changed: list[str] = []
    for i, (v, o, job) in enumerate(cands):
        recs = [results[s][i] for s, _ in forkers if s in results and len(results[s]) > i]
        ref_held = v.verdict == HELD
        held_n = int(ref_held) + sum(1 for r in recs if r.verdict == HELD)
        dead = any(r.verdict == "dead" for r in recs)
        samples = [{"sample": 0, "verdict": v.verdict, "lives_lost": int(o.lives_lost)}]
        samples += [{"sample": s, "verdict": r.verdict, "lives_lost": int(r.lives_lost)}
                    for (s, _), r in zip(forkers, recs)]
        if rule == "majority":
            n = 1 + len(recs)
            dead_n = int(v.verdict == "dead") + sum(1 for r in recs if r.verdict == "dead")
            held = 2 * held_n > n and len(recs) == K - 1
            verdict = HELD if held else ("dead" if 2 * dead_n > n else "broken")
            vote["plans"][v.plan.key] = {"ref": v.verdict, "set": o.set_key, "samples": samples, "verdict": verdict}
            if verdict == v.verdict:
                continue
            note = f"rng vote (majority): held in {held_n} of {n} samples"
            if held:  # the held sample with the most lives lost is the plan's outcome
                hs = [r for r in recs if r.verdict == HELD]
                w = max(hs, key=lambda r: r.lives_lost)
                v.outcome = replace(w, set_key=o.set_key, offset=int(o.offset),
                                    note=(w.note + "; " if w.note else "") + note)
            else:
                v.outcome = replace(o, verdict=verdict, note=(o.note + "; " if o.note else "") + note)
            v.verdict = verdict
            v.tried[o.set_key] = verdict
            changed.append(v.plan.key)
            continue
        ok = held_n >= K - 1 and not dead and len(recs) == K - 1
        vote["plans"][v.plan.key] = {"ref": HELD, "set": o.set_key, "samples": samples,
                                     "verdict": HELD if ok else "unresolved"}
        if ok:
            continue
        note = f"rng vote: held in {held_n} of {K} samples" + (", dead in a sample" if dead else "")
        v.outcome = replace(o, verdict="unresolved", note=(o.note + "; " if o.note else "") + note)
        v.verdict = "unresolved"
        v.tried[o.set_key] = "unresolved"
        changed.append(v.plan.key)
    if changed:
        for v in rep.vulns:  # a hold inferred from a flipped plan flips with it
            src = v.inferred[len("held:subset of "):] if v.inferred.startswith("held:subset of ") else None
            if src is not None and src in changed and v.verdict == HELD:
                v.verdict = "unresolved"
                v.inferred += "; rng vote: its source is unresolved"
                vote["plans"][v.plan.key] = {"ref": HELD, "set": "inferred", "samples": [],
                                             "verdict": "unresolved", "source": src}
                changed.append(v.plan.key)
        rep.vulns.sort(key=lambda x: x.severity())
    vote["changed"] = changed
    return vote


# ---- fix ----

def _run_fix(state: Any, spec: QuerySpec, gd: Any, logex: _LogExecutor, dl: Any) -> tuple:
    from bloonsim.decision import vulnfinder

    p = spec.params
    me = int(p["me"])
    kw = _pick(p, _FIX_KW)
    mf = spec.budget.forks
    fix = vulnfinder.fix_with_reactions(state, me, p["report"], p["policy"], p["candidates"], gd=gd, executor=logex,
                                        should_stop=dl, **({"max_forks": int(mf)} if mf is not None else {}), **kw)
    vote = None
    if int(spec.rng_samples) > 1:
        fix, vote = _vote_fix(fix, spec, state, me, gd, logex, kw)
    forks = len(logex.log)
    c = fix.choice
    summary = f"fix {c.label} ${c.cost:.0f} held={fix.held_all}" if c is not None else "no fix"
    return fix, True, forks, 0, summary, vote


def _vote_fix(fix: Any, spec: QuerySpec, state: Any, me: int, gd: Any, logex: _LogExecutor,
              kw: Mapping[str, Any]) -> tuple[Any, dict[str, Any]]:
    """The fix side of the vote (module docstring ``rng_samples``): the chosen candidate's threat forks, then the
    next choice until the choice is a voted candidate (or None)."""
    from bloonsim.decision.search import DEATH_PENALTY, UNRESOLVED_PENALTY
    from bloonsim.decision.vulnfinder import VulnForker

    K = int(spec.rng_samples)
    p = spec.params
    report, candidates = p["report"], list(p["candidates"])
    vote: dict[str, Any] = {"samples": K, "plans": {}, "changed": []}
    if K <= 1 or fix.choice is None or not fix.table:
        return fix, vote
    by_label = {c.label: c for c in candidates}
    table = [tuple(row) for row in fix.table]
    discount = float(kw.get("plan_discount", 0.5))
    voted: set[str] = set()
    entries = list(logex.log)

    def loss(o: Any) -> int:
        return int(o.lives_lost) + (DEATH_PENALTY if o.verdict == "dead" else 0) + (
            UNRESOLVED_PENALTY if o.verdict == "unresolved" else 0)

    def choose() -> Any:
        best = None
        for i, (label, cost, held, lost) in enumerate(table):
            c = by_label.get(label)
            rank_cost = cost * (discount if getattr(c, "kind", "") == "plan" else 1.0)
            key = (0 if held else 1, rank_cost if held else lost, rank_cost if not held else 0.0, i)
            if best is None or key < best[0]:
                best = (key, c, held, lost)
        if best is None:
            return replace(fix, choice=None, held_all=False, lives_lost=fix.baseline_lost, table=list(table))
        _, c, held, lost = best
        if not held and lost >= fix.baseline_lost:
            return replace(fix, choice=None, held_all=False, lives_lost=fix.baseline_lost, table=list(table))
        return replace(fix, choice=c, held_all=held, lives_lost=lost, table=list(table))

    cur = fix
    while cur.choice is not None and cur.choice.label not in voted:
        c = cur.choice
        voted.add(c.label)
        key = report.armed_key + "|" + c.label
        ref = [(f, j, r) for f, j, r, _ in entries if j.set_key == key]
        if not ref:
            break
        ref_vf = ref[0][0]
        forkers: list[tuple[int, Any]] = []
        for s in range(1, K):
            vf = VulnForker(perturb_rng(state, s), me, gd, sim_s=float(ref_vf.sim_s), attacker_cash=kw.get("opp_cash"),
                            tolerance=int(report.tolerance), next_decision=int(ref_vf.next_decision),
                            period=int(ref_vf.period), stamp_delay=int(ref_vf.stamp_delay),
                            strip_attacker=bool(kw.get("strip_attacker", False)),
                            defender_cash_bonus=float(c.cost), executor=logex)
            vf.set_eco_stream(getattr(ref_vf, "_eco", ()))
            vf.allowance = int(report.baseline_lost)
            for a in c.actions:
                vf.submit_base(me, a)
            js = [replace(j, end_tick=None, escalation=0) for _, j, _ in ref]
            if vf.lookahead:
                vf.session().prefetch_all(js)
            forkers.append((s, vf))
        per: list[list[Any]] = [[r] for _, _, r in ref]  # per threat fork: the reference record, then the samples
        try:
            for s, vf in forkers:
                logex.sample = s
                for i, (_, j, _) in enumerate(ref):
                    per[i].append(vf.fork(replace(j, end_tick=None, escalation=0)))
        finally:
            logex.sample = 0
            for _, vf in forkers:
                vf.close()
        idx = next(i for i, row in enumerate(table) if row[0] == c.label)
        label, cost, held0, lost0 = table[idx]
        held_all = bool(held0)  # the vote confirms or withdraws a reference hold, never creates one
        worst = 0
        rows = []
        for i, recs in enumerate(per):
            held_n = sum(1 for r in recs if r.verdict == HELD)
            dead = any(r.verdict == "dead" for r in recs)
            ok = held_n >= K - 1 and not dead and len(recs) == K
            held_all = held_all and ok
            rows.append({"threat": i, "samples": [{"sample": s, "verdict": r.verdict, "lives_lost": int(r.lives_lost)}
                                                  for s, r in enumerate(recs)], "held": ok})
        for s in range(K):
            worst = max(worst, sum(loss(recs[s]) for recs in per if len(recs) > s))
        vote["plans"][c.label] = {"ref_held": held0, "threats": rows, "held": held_all, "lives_lost": worst}
        if held_all == held0:
            break  # the vote confirms the reference: the choice stands
        table[idx] = (label, cost, False, max(int(lost0), int(worst)))
        vote["changed"].append(c.label)
        cur = choose()
    return cur, vote


# ---- race ----

def _run_race(state: Any, spec: QuerySpec, gd: Any, logex: _LogExecutor, dl: Any) -> tuple:
    from bloonsim.decision.vulnfinder import VulnForker

    p = spec.params
    me = int(p["me"])
    policy = p["policy"]
    cut = int(p["cut"])
    vf = VulnForker(state, me, gd, sim_s=float(p.get("sim_s", 15.0)), attacker_cash=p.get("attacker_cash"),
                    tolerance=1 << 30, next_decision=p.get("next_decision"), period=int(p.get("period", 6)),
                    stamp_delay=int(p.get("stamp_delay", 0)), strip_attacker=bool(p.get("strip_attacker", False)),
                    executor=logex)
    vf.allowance = 0
    out: list[tuple[Any, Any]] = []
    try:
        for plan in p["plans"]:
            o = vf.fork(vf.vuln_job(plan, policy.fork_copy(), set_key="race", end_tick=cut, allowance=0))
            out.append((plan, o))
            if o.verdict == "error" or (o.verdict == "dead" and o.death_tick is not None):
                break
    finally:
        forks, ticks = vf.forks, vf.ticks
        vf.close()
    ans = RaceAnswer(out, forks, ticks)
    last = out[-1][1].verdict if out else "none"
    return ans, True, forks, ticks, f"{len(out)} re-forks, last {last}", None


# ---- checkpoints ----

def _run_checkpoint(state: Any, spec: QuerySpec, gd: Any, logex: _LogExecutor, dl: Any) -> tuple:
    from bloonsim.decision.checkpoints import reserve_schedule

    p = spec.params
    judge = None
    jk = p.get("judge")
    if jk is not None:
        from bloonsim.decision.vulnfinder import checkpoint_judge

        judge = checkpoint_judge(gd, int(p["me"]), p["policy"], executor=logex, **_pick(jk, _JUDGE_KW))
    cps = reserve_schedule(p["model"], p["plan"], state=state, executor=p.get("cp_executor"), judge=judge,
                           **_pick(p, _SCHED_KW))
    forks = len(logex.log)
    ticks = sum(int(getattr(r, "ticks", 0)) for _, _, r, _ in logex.log)
    held = sum(1 for cp in cps if cp.held is False)
    return list(cps), True, forks, ticks, f"{len(cps)} checkpoints, {held} not held", None


# ---- the anytime loop's tick ----

def _run_anytime(state: Any, spec: QuerySpec, gd: Any, logex: _LogExecutor, dl: Any) -> tuple:
    p = spec.params
    vc = p["cache"]
    tasks = p["tasks"]
    mf = spec.budget.forks
    forks, ticks = vc.run_tasks(tasks, state=state, params=p["fork_params"], sigs=p["sigs"],
                                max_forks=int(mf if mf is not None else 1), max_ticks=spec.budget.ticks,
                                executor=logex)
    return (forks, ticks), False, forks, ticks, f"{len(tasks)} tasks", None


# ---- offline kinds ----

def _run_spot(state: Any, spec: QuerySpec, gd: Any, logex: _LogExecutor, dl: Any) -> tuple:
    from bloonsim.maps_ai.simscore import run_probe

    jobs = list(spec.params["jobs"])
    out = []
    for j in jobs:
        if dl is not None and dl():
            break
        out.append(run_probe(gd, j))
    ticks = sum(int(r.ticks) for r in out)
    return out, len(out) == len(jobs), len(out), ticks, f"{len(out)} probes", None


def _run_line(state: Any, spec: QuerySpec, gd: Any, logex: _LogExecutor, dl: Any) -> tuple:
    from bloonsim.decision import planner

    p = spec.params
    if p.get("fn") == "checkpoint_check":
        kw = _pick(p, ("bound", "reaction", "policy", "belief"))
        res = planner.checkpoint_check(state, int(p["me"]), gd, p["ecfg"], rnd=int(p["rnd"]), **kw)
        return res, bool(getattr(res, "complete", True)), int(getattr(res, "forks", 0)), 0, "checkpoint", None
    kw = {"workers": p["workers"]} if "workers" in p else {}
    evals = planner.evaluate_lines(p["items"], p.get("ecfg"), gd=gd, **kw)
    return list(evals), True, 0, 0, f"{len(evals)} lines", None


# ---- the margin option gate (train-macro) ----

@dataclass(slots=True)
class GateAnswer:
    """``GATE``: ``ok`` iff every gate plan held (within the report's tolerance plus its natural-leak allowance)
    with the option's actions bought at the fork point; ``rows`` = (plan key, verdict, lives lost) per fork in
    order (the first failure ends the query); ``reason`` says why not ok."""

    ok: bool
    reason: str
    rows: list[tuple[str, str, int]]
    forks: int
    ticks: int


def _run_gate(state: Any, spec: QuerySpec, gd: Any, logex: _LogExecutor, dl: Any) -> tuple:
    """A margin ``build:*`` option's gate (G4 plan §3.7 "Mask and gate"): a ``VulnForker`` on the belief state with
    the option's ``actions`` submitted at the fork point (``submit_base``; no cash bonus: the post-option state, so
    an armed ``buy`` reaction the option's spend makes unaffordable is unaffordable in the fork), the report's eco
    stream, tolerance and natural-leak allowance (M1 per plan), the report's armed reaction set from
    ``armed_from``; ``plans`` (the caller's: the report's failing plans and its tightest held ones, already at
    their outcome's start offset) shifted by the ticks since the report so that each starts at the same offset from
    the fork point; at most ``budget.forks`` forks (a cut is incomplete: never ok)."""
    from bloonsim.decision.vulnfinder import VulnForker, eco_stream, shift_plan

    p = spec.params
    me = int(p["me"])
    rep = p["report"]
    policy = p["policy"]
    vf = VulnForker(state, me, gd, sim_s=float(p.get("sim_s", 15.0)), attacker_cash=p.get("opp_cash"),
                    tolerance=int(rep.tolerance), next_decision=p.get("next_decision"),
                    period=int(p.get("period", 6)), stamp_delay=int(p.get("stamp_delay", 0)),
                    strip_attacker=bool(p.get("strip_attacker", False)), executor=logex)
    vf.set_eco_stream(eco_stream(policy, state, me, gd))
    vf.allowance = int(rep.baseline_lost)
    for a in p.get("actions", ()):
        vf.submit_base(me, a)
    shift = max(0, int(state.tick) - int(rep.tick))
    plans = [shift_plan(x, shift) if shift else x for x in p["plans"]]
    cap = int(spec.budget.forks) if spec.budget.forks is not None else len(plans)
    at = int(p.get("armed_from", state.tick))
    trig = rep.trigger if rep.trigger is not None else rep.gate_rbe
    rows: list[tuple[str, str, int]] = []
    ok, reason = True, "held"
    try:
        for plan in plans:
            if len(rows) >= cap or (dl is not None and dl()):
                ok, reason = False, f"budget: {len(rows)} of {len(plans)} plans forked"
                break
            allow = None
            if rep.baseline_leaks:
                allow = _allow_from(rep.baseline_leaks, vf, plan)
            o = vf.fork(vf.vuln_job(plan, policy.fork_copy(rep.armed, at, trig), set_key=rep.armed_key + "|gate",
                                    allowance=allow))
            rows.append((str(plan.key), str(o.verdict), int(o.lives_lost)))
            if o.verdict != HELD:
                ok, reason = False, f"{plan.key}: {o.verdict} ({o.lives_lost} lives)"
                break
    finally:
        forks, ticks = vf.forks, vf.ticks
        vf.close()
    ans = GateAnswer(ok=ok, reason=reason if rows or not ok else "no plans", rows=rows, forks=forks, ticks=ticks)
    complete = ok or not reason.startswith("budget")
    return ans, complete, forks, ticks, f"gate {'ok' if ok else 'refused'}: {ans.reason}", None


_RUNNERS: dict[str, Callable[..., tuple]] = {
    "LATTICE": _run_lattice, "CASH_PROJECTION": _run_cash, "KILL": _run_kill, "KILL_CURVE": _run_kill,
    "THREAT": _run_threat, "THREAT_EVENT": _run_threat, "SURVIVE": _run_threat, "FIX": _run_fix, "RACE": _run_race,
    "CHECKPOINT": _run_checkpoint, "ANYTIME": _run_anytime, "SPOT_SCORE": _run_spot, "LINE_EVAL": _run_line,
    "GATE": _run_gate}


__all__ = ["Budget", "CashAnswer", "ForkRecord", "GATE_KINDS", "GateAnswer", "KINDS", "LatticeAnswer", "Query",
           "QueryResult", "QuerySpec", "RaceAnswer", "ROLES", "perturb_rng", "plan_dict"]
