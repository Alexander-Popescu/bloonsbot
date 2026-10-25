"""Pool-level batch forker (branch ``act-batch``; ``docs/ACTION_SPACE_SCOPING_2026-10-19.md`` §3 "Batch forker", §4
``act-batch``, §5 fifth goal; ``docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md`` §2 data generation, §4 "Pool-level batch
forker"; DESIGN "Batch forker and positions"): label stored positions with the same forks, the same records and the
same verdict semantics as play, at pool scale.

    stats = run_forks(positions, [KillSpec(), VulnSpec()], workers=16, batch=48, streams=streams, out="forks.jsonl.gz")

Every position (:class:`~bloonsim.decision.declog.PositionRecord` + its state, replayed from its stream by
:mod:`bloonsim.decision.positions`) becomes one *unit* per (spec, cash level); a unit builds the finder's forker and
the fork jobs exactly as the in-match finder does, runs them in phases on the executor as :class:`~.forkpool.ForkBatch`
messages of up to ``batch`` jobs, and writes one ``declog.ForkRecord`` per fork (``ids.role = "batch"``,
``answer.source = "batch"``, ``KILL_MAP`` / ``VULN_MAP`` complete). The one code path rule holds: a fork is
``forkpool.run_job(forker, job)`` in a worker or in-process, so a record is a pure function of (position, spec), the
same inline and on any worker count, and equal to the in-match finder's record of the same (plan, reaction set)
(``tests/decision/test_batch_forks.py``).

**Kill lattice** (:class:`KillSpec`; the position's player ``side`` attacks the opponent): per cash level (``"cash"``
= the attacker's cash in the position, or fixed levels such as 1 000 / 2 000 / 4 000) the lattice's first
``max_plans`` plans at that cash, a ``KillFinder`` on the opponent's field with ``attacker_cash`` at the level, and
per plan the reaction sets ``none`` (the no-reaction fork), ``joint`` (every robustness set of
``KillFinder.robust_sets``: "all", then the income model without the eco sell when it applies), ``single`` (the first
available reaction alone) or ``singles`` (each alone), each with the no-reaction fork's leak tick as the Red Hot
Spikes hint, as ``find_kill`` builds them. Phase 1 is the no-rush baseline (``KillBudget.baseline``) plus every
no-reaction fork; phase 2 the reaction sets of the plans phase 1 judged a kill (``sets_when="kill"``, ``find_kill``'s
rule) or of every plan (``"always"``). The frozen-defender cap of ``find_kill`` applies: a kill whose death comes at
or after the baseline's first natural leak is recorded ``unresolved`` (``answer.raw_verdict`` keeps the fork's).

**Vulnerability lattice** (:class:`VulnSpec`; the opponent attacks ``side``): ``opponent_plans`` at the level (the
opponent's cash in the position or a fixed one), a ``VulnForker`` with the opponent's eco stream and the finder's
trigger, the reaction catalogue's sets ``none`` / ``joint`` (the monotone reactions together) / ``single`` /
``singles``; phase 1 the no-rush baseline, phase 2 every (plan, set) job with the baseline's M1 allowance (the
natural leaks before the plan's horizon ends), as ``find_vulnerabilities`` builds them, at start offset 0.

**Scheduling.** An event loop keeps ``window`` units (default 2 x workers) with work in flight: a unit's first phase
is queued at the back of the pool's queue when it is opened, any unit whose phase has arrived is advanced at once
and its next phase queued at the front (so the later phases of older units run ahead of the first phases of younger
ones, and the phases of many units overlap on the workers), records are emitted in unit order from the head, and
the loop blocks only when nothing can move. (A first version advanced only the head unit and reached 9 % worker
utilisation: one phase-2 batch at a time on one worker; DESIGN "Batch forker and positions".) Every batch carries
one base; workers keep the last 6 bases.
"""

from __future__ import annotations

import dataclasses
import os
import time
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Iterator, Sequence

from bloonsim.decision.declog import (SCHEMA, ForkRecord, JsonlWriter, MemorySink, PositionRecord, engine_stamp,
                                      git_ref, opponent_model_hash, sha)
from bloonsim.decision.forkpool import BATCH_MAX

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

SET_NAMES = ("none", "joint", "single", "singles")
LEVEL_CASH = "cash"


# ------------------------------------------------------------------------------------------------------------------
# specs
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class KillSpec:
    """The kill lattice of a position (module docstring). ``levels``: ``"cash"`` and / or fixed attacker cash;
    ``reactions`` / ``reaction_delay`` / ``places`` / ``defender_forks``: the ``KillFinder`` defender model
    (defaults = ``find_kill``'s direct defaults: ``killfinder.REACTIONS``, delay 0); ``lattice``: extra
    ``rushes.lattice_for_state`` arguments (``spacing_options``, ``max_variants``, ``max_pairs``, ``horizon_s``)."""

    levels: tuple[Any, ...] = (LEVEL_CASH,)
    max_plans: int = 8
    sets: tuple[str, ...] = ("none", "joint", "single")
    sets_when: str = "kill"  # "kill": reaction sets for the plans whose no-reaction fork killed; "always": all
    baseline: bool = True
    sim_s: float = 30.0
    reactions: tuple[str, ...] | None = None  # None = killfinder.REACTIONS
    reaction_delay: int = 0
    places: bool = True
    defender_forks: int | None = None  # None = killfinder.DEFENDER_FORKS
    lattice: dict[str, Any] = field(default_factory=dict)

    kind = "kill"

    def __post_init__(self) -> None:
        _check_sets(self.sets)
        if self.sets_when not in ("kill", "always"):
            raise ValueError("sets_when must be 'kill' or 'always'")


@dataclass(frozen=True)
class VulnSpec:
    """The vulnerability lattice of a position (module docstring). ``levels``: the opponent's cash the plans are
    built for (``"cash"`` = their cash in the position); ``tolerance`` (lives) or ``tolerance_frac`` of the
    defender's lives; ``reaction_config``: the policy's ``ReactionConfig`` (None = defaults); ``opponent``: extra
    ``vulnfinder.opponent_plans`` arguments."""

    levels: tuple[Any, ...] = (LEVEL_CASH,)
    max_plans: int = 8
    sets: tuple[str, ...] = ("none", "joint", "single")
    sets_when: str = "always"  # "always" | "broken": reaction sets only for plans not held without reactions
    baseline: bool = True
    sim_s: float = 15.0
    tolerance: int | None = None
    tolerance_frac: float = 0.10
    period: int = 6
    stamp_delay: int = 0
    gate_frac: float = 0.5
    trigger: str = "rbe"
    max_pairs: int = 3
    reaction_config: Any = None
    opponent: dict[str, Any] = field(default_factory=dict)

    kind = "vuln"

    def __post_init__(self) -> None:
        _check_sets(self.sets)
        if self.sets_when not in ("always", "broken"):
            raise ValueError("sets_when must be 'always' or 'broken'")


@dataclass(frozen=True)
class FixSpec(VulnSpec):
    """The fix lattice of a position (G4 plan §3.6, ``docs/training/COUNTERS.md``; the counter table's labels): phase
    1 = :class:`VulnSpec`'s no-rush baseline and every (plan, joint) fork (``sets`` must hold ``"joint"``); phase 2 =
    for every plan not held under the joint set (``dead`` / ``broken`` / ``unresolved``; ``error`` forks are left
    out, as ``vulnfinder.fix_with_reactions`` leaves them out), every candidate of
    ``counters.fix_candidates(max_n=candidates)``: a ``VulnForker`` with ``defender_cash_bonus = cost``, the
    candidate's actions stamped with ``submit_base`` and the plan forked with the joint set and the arming's trigger
    (the phase-1 trigger after every joint fork was noted, ``find_vulnerabilities``' live trigger), exactly as
    ``fix_with_reactions`` builds a candidate's job (the one code path). Records: ``query_id``
    ``batch:fix:<level>@<position id>``; every record carries ``question.board_family`` / ``plan_family`` /
    ``round`` / ``round_bucket``; a phase-2 record ``set_name = "fix"``, ``reaction_set = <joint key>|<label>`` and
    ``question.fix = {label, kind, cost, actions}`` (actions as ``[class, field values...]``)."""

    max_plans: int = 12
    sets: tuple[str, ...] = ("joint",)
    candidates: int = 10

    kind = "fix"

    def __post_init__(self) -> None:
        super().__post_init__()
        if "joint" not in self.sets:
            raise ValueError("FixSpec sets must include 'joint' (the fixes are judged under the joint set)")
        if self.sets_when != "always":
            raise ValueError("FixSpec sets_when must be 'always'")


def _check_sets(sets: Sequence[str]) -> None:
    bad = [s for s in sets if s not in SET_NAMES]
    if bad:
        raise ValueError(f"unknown reaction set names {bad}; one of {SET_NAMES}")


def spec_dict(spec: Any) -> dict[str, Any]:
    d = dataclasses.asdict(spec)
    d["kind"] = spec.kind
    rc = d.get("reaction_config")
    if rc is not None and not isinstance(rc, dict):
        d["reaction_config"] = dataclasses.asdict(rc) if dataclasses.is_dataclass(rc) else repr(rc)
    return d


# ------------------------------------------------------------------------------------------------------------------
# units: one (position, spec, level)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class _Item:
    """One fork of a unit: the plan, the reaction set name, the set key, the job and (later) its record."""

    plan: Any
    set_name: str
    set_key: str
    job: Any
    rec: Any = None
    verdict: str = ""  # the recorded verdict (after the kill lattice's frozen-defender cap)
    note: str = ""
    wall_ms: float | None = None  # the fork's wall inside the worker (volatile; None in-process)


class _Unit:
    kind = ""

    def __init__(self, pos: PositionRecord, ms: "MatchState", spec: Any, level: Any, gd: "GameData",
                 executor: Any, behaviour: Any) -> None:
        self.pos = pos
        self.ms = ms
        self.spec = spec
        self.level = level
        self.gd = gd
        self.executor = executor
        self.behaviour = behaviour  # the Behaviour whose plan_prior orders the lattices and whose hash is stamped
        self.me = int(pos.side)
        self.items: list[_Item] = []
        self.pending: list[_Item] = []  # the items whose records the next ``step`` receives, in job order
        self.phase = ""
        self.jobs: list[Any] = []
        self.sess: Any = None
        self.forker: Any = None
        self.plans: list[Any] = []
        self.cash = 0.0
        self.baseline: _Item | None = None
        #: [C10-1b] the forks after the baseline run with the attacker's field shadowed while valid (``run_forks``)
        self.shadow = False

    # ---- phases ----
    def start(self) -> list[Any]:
        raise NotImplementedError

    def step(self, recs: Sequence[Any]) -> list[Any]:
        raise NotImplementedError

    def close(self) -> None:
        if self.forker is not None:
            self.forker.close()

    def records(self, fork_id0: int, versions: dict[str, Any]) -> list[ForkRecord]:
        raise NotImplementedError

    # ---- helpers ----
    @property
    def level_key(self) -> str:
        return LEVEL_CASH if self.level == LEVEL_CASH else f"{float(self.level):g}"

    @property
    def query_id(self) -> str:
        from bloonsim.decision.positions import position_id

        return f"batch:{self.kind}:{self.level_key}@{position_id(self.pos)}"

    def _attach(self, items: Sequence[_Item], recs: Sequence[Any]) -> None:
        walls = getattr(self.sess, "walls", None) or {}
        for it, r in zip(items, recs):
            it.rec = r
            it.verdict = str(r.verdict)
            w = walls.get(it.job.key)
            it.wall_ms = None if w is None else round(float(w) * 1000.0, 3)

    def _ids(self, fork_id: int) -> dict[str, Any]:
        from bloonsim.decision.positions import position_id

        return {"fork_id": fork_id, "query_id": self.query_id, "decision_id": None,
                "position_id": position_id(self.pos), "role": "batch",
                "match_id": self.pos.source.get("tag") if self.pos.source else None}


def _plan_or_none_key(p: Any) -> str:
    return str(p.key) if p is not None else "baseline"


class _KillUnit(_Unit):
    kind = "kill"

    def start(self) -> list[Any]:
        from bloonsim.decision import killfinder
        from bloonsim.decision.killfinder import KillFinder
        from bloonsim.decision.rushes import lattice_for_state

        ms, me, spec = self.ms, self.me, self.spec
        self.cash = float(ms.players[me].cash) if self.level == LEVEL_CASH else float(self.level)
        reactions = killfinder.REACTIONS if spec.reactions is None else tuple(spec.reactions)
        dforks = killfinder.DEFENDER_FORKS if spec.defender_forks is None else int(spec.defender_forks)
        kf = KillFinder(ms, 1 - me, self.gd, sim_s=float(spec.sim_s), reactions=reactions, attacker_cash=self.cash,
                        executor=self.executor, reaction_delay=int(spec.reaction_delay), places=bool(spec.places),
                        defender_forks=dforks)
        kf.shadow = bool(self.shadow)
        self.forker = kf
        lat = lattice_for_state(ms, me, self.gd, cash=self.cash, prior=self.behaviour.plan_prior,
                                **dict(spec.lattice))
        self.plans = list(lat.plans(int(spec.max_plans)))
        new: list[_Item] = []
        if spec.baseline:
            hz = max((kf.horizon_end(p) for p in self.plans), default=kf.horizon_end(None))
            bjob = kf.kill_job(None, end_tick=max(hz, kf.horizon_end(None)))
            self.baseline = _Item(None, "baseline", "baseline", bjob)
            new.append(self.baseline)
            if kf.shadow:  # [C10-1b] the baseline first, alone: its reference goes to every later job
                self.phase = "baseline"
                return self._queue(new)
        new.extend(_Item(p, "none", "none", kf.kill_job(p)) for p in self.plans)
        self.phase = "none"
        return self._queue(new)

    def _queue(self, new: list[_Item]) -> list[Any]:
        self.items.extend(new)
        self.pending = new
        return [it.job for it in new]

    def _sets(self) -> list[tuple[str, tuple[str, ...], str]]:
        """(set name, reaction names, record key) per reaction set of the spec, deduplicated by key."""
        kf = self.forker
        out: list[tuple[str, tuple[str, ...], str]] = []
        seen: set[str] = set()
        for name in self.spec.sets:
            cands: list[tuple[tuple[str, ...], str]] = []
            if name == "joint":
                for i, rs in enumerate(kf.robust_sets()):
                    cands.append((tuple(rs), "all" if i == 0 else "+".join(rs)))
            elif name == "single" and kf.reactions:
                cands.append(((kf.reactions[0],), kf.reactions[0]))
            elif name == "singles":
                cands.extend(((r,), r) for r in kf.reactions)
            for rs, key in cands:
                if rs and key not in seen:
                    seen.add(key)
                    out.append((name, rs, key))
        return out

    def step(self, recs: Sequence[Any]) -> list[Any]:
        self._attach(self.pending, recs)
        if self.phase == "baseline":  # [C10-1b] the reference, then the plans' no-reaction forks
            kf = self.forker
            kf.shadow_ref = getattr(self.baseline.rec, "shadow_ref", None)  # type: ignore[union-attr]
            self.phase = "none"
            return self._queue([_Item(p, "none", "none", kf.kill_job(p)) for p in self.plans])
        natural = self.baseline.rec.leak_tick if self.baseline is not None else None
        for it in self.pending:
            if it is not self.baseline:
                it.verdict, it.note = _capped(it.rec, natural)
        if self.phase == "none":  # the reaction sets of the plans phase 1 judged a kill (or of every plan)
            kf = self.forker
            sets = self._sets()
            new = [_Item(it.plan, name, key, kf.kill_job(it.plan, rs, leak_hint=it.rec.leak_tick))
                   for it in self.pending if it.plan is not None
                   and (self.spec.sets_when == "always" or it.verdict == "kill")
                   for name, rs, key in sets]
            self.phase = "sets"
            return self._queue(new)
        self.phase = "done"
        self.pending = []
        return []

    def records(self, fork_id0: int, versions: dict[str, Any]) -> list[ForkRecord]:
        kf = self.forker
        ms = self.ms
        rnd = int(ms.round.current)
        opp_lives = int(ms.players[1 - self.me].lives)
        out: list[ForkRecord] = []
        first_by_plan = {str(it.plan.key): it for it in self.items if it.set_name == "none"}
        for n, it in enumerate(self.items):
            r = it.rec
            p = it.plan
            legacy = {
                "tick": int(ms.tick), "round": rnd, "think": "batch", "opp_lives": opp_lives,
                "plans_total": len(self.plans), "cash_regime": f"batch:{self.level_key}",
                "cash": round(self.cash, 2), "plan": _plan_or_none_key(p),
                "cost": round(float(p.cost), 2) if p is not None else 0.0,
                "rbe": int(p.rbe) if p is not None else 0, "level": int(p.level) if p is not None else 0,
                "sends": len(p.sends) if p is not None else 0, "escalated": str(getattr(r, "escalated", "") or ""),
                "reaction_delay": int(getattr(r, "delay", kf.reaction_delay)), "verdict": it.verdict,
                "lives_before": int(r.lives_before), "lives_taken": int(r.lives_taken), "leak_tick": r.leak_tick,
                "death_tick": r.death_tick, "ticks": int(r.ticks), "bought": int(r.bought),
                "rejected": list(r.rejected), "reactions": {it.set_key: it.verdict} if it.set_key != "none" else {},
                "robust": None, "note": _join(r.note, it.note),
                "defender": [list(x) for x in getattr(r, "choices", ())],
            }
            fr = ForkRecord.from_trace("kill", legacy, ids=self._ids(fork_id0 + n), versions=dict(versions), plan=p,
                                       order={"prior_rank": self.plans.index(p) if p is not None else None,
                                              "prior_score": float(getattr(p, "prior", 0.0)) if p is not None
                                              else None, "model_hash": None})
            q = fr.question
            q["side"] = self.me
            q["reaction_set"] = it.set_key
            q["set_name"] = it.set_name
            q["leak_hint"] = it.job.leak_hint
            q["start_offset"] = 0
            q["tolerance"] = None
            q["allowance"] = None
            q["end_tick"] = it.job.end_tick
            q["level"] = self.level_key
            q["defender_model"] = {"delay": int(kf.reaction_delay), "places": bool(kf.places),
                                   "forks": int(kf.defender_forks), "reactions": list(kf.reactions)}
            a = fr.answer
            a["raw_verdict"] = str(r.verdict)
            a["end_tick"] = int(r.end_tick)
            a["subforks"] = int(getattr(r, "subforks", 0))
            a["sub_ticks"] = int(getattr(r, "sub_ticks", 0))
            a["resolved"] = it.verdict not in ("unresolved", "error", "")
            a["pruned"] = False
            a["source"] = "batch"
            a["wall_ms"] = it.wall_ms
            a["worker"] = None
            if p is not None and it.set_key != "none":
                a["no_reaction_verdict"] = first_by_plan[str(p.key)].verdict
            fr.context["baseline_leak"] = self.baseline.rec.leak_tick if self.baseline is not None else None
            fr.context["already"] = bool(self.baseline is not None and self.baseline.rec.verdict == "kill"
                                         and self.baseline.rec.death_tick is not None
                                         and self.baseline.rec.death_tick < kf.horizon_end(None))
            out.append(fr)
        return out


def _capped(rec: Any, natural: int | None) -> tuple[str, str]:
    """``find_kill``'s frozen-defender cap: (verdict, note)."""
    if rec.verdict == "kill" and natural is not None and rec.death_tick is not None and rec.death_tick >= natural:
        return "unresolved", (f"death at {rec.death_tick} after the no-rush fork's first natural leak at {natural} "
                              f"(frozen defender)")
    return str(rec.verdict), ""


def _join(a: str, b: str) -> str:
    return (a + "; " + b) if a and b else (a or b)


class _VulnUnit(_Unit):
    kind = "vuln"

    def start(self) -> list[Any]:
        from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy, reaction_catalogue
        from bloonsim.decision.vulnfinder import (VulnForker, _Triggers, eco_stream, opponent_plans, plain_prices,
                                                  reaction_sets)

        ms, me, spec, gd = self.ms, self.me, self.spec, self.gd
        self.cash = float(ms.players[1 - me].cash) if self.level == LEVEL_CASH else float(self.level)
        pol = ReactionPolicy(gd, me, spec.reaction_config if spec.reaction_config is not None else ReactionConfig())
        self.policy = pol
        tol = int(spec.tolerance) if spec.tolerance is not None else int(int(ms.players[me].lives)
                                                                         * float(spec.tolerance_frac))
        vf = VulnForker(ms, me, gd, sim_s=float(spec.sim_s), attacker_cash=self.cash, tolerance=tol,
                        period=int(spec.period), stamp_delay=int(spec.stamp_delay), executor=self.executor)
        vf.set_eco_stream(eco_stream(pol, ms, me, gd))
        vf.shadow = bool(self.shadow)  # [C10-1b] the baseline records the reference (its phase comes first)
        self.forker = vf
        self.plans = list(opponent_plans(ms, me, gd, cash=self.cash, max_plans=int(spec.max_plans),
                                         prior=self.behaviour.plan_prior, **dict(spec.opponent)))
        cat_all = reaction_catalogue(vf._ms, gd, me, pol.cfg)
        self.catalogue = [r for r in cat_all if not r.reserved]
        vf.lethal_check = len(self.catalogue) < len(cat_all)
        _, self.joint, _ = reaction_sets(self.catalogue, int(spec.max_pairs),
                                         power_last=float(pol.cfg.power_scarcity) > 0.0)
        # the finder's trigger for every fork (find_vulnerabilities): the RBE gate from the smallest plan
        rbe_gate = max(float(pol.cfg.min_rbe), float(spec.gate_frac) * min((p.rbe for p in self.plans), default=0))
        trig = _Triggers(gd, None, kind=str(spec.trigger), rbe=rbe_gate)
        if spec.trigger == "class":
            base = {pol.bloon_of(w[2]) for w in pol.window if len(w) > 2 and w[2]}
            base |= {pol.bloon_of(n) for _, n in vf._pre if n}
            trig.base = frozenset(b for b in base if b)
        if pol.cfg.power_gate:
            trig.gate_powers(plain_prices(ms, 1 - me, gd), float(pol.cfg.power_min_price),
                             float(pol.cfg.power_price_frac), min((p.cost for p in self.plans), default=0.0))
        self.trig = trig
        self.at = int(ms.tick)
        self.leaks: tuple[tuple[int, int], ...] | None = None
        if spec.baseline and self.plans:
            hz = max(vf.horizon_end(p) for p in self.plans)
            bjob = vf.vuln_job(None, pol.fork_copy((), self.at, trig.for_plan(None)), set_key="baseline",
                               end_tick=hz, allowance=0)
            self.baseline = _Item(None, "baseline", "baseline", bjob)
            self.phase = "baseline"
            return self._queue([self.baseline])
        return self._after_baseline()

    def _queue(self, new: list[_Item]) -> list[Any]:
        self.items.extend(new)
        self.pending = new
        return [it.job for it in new]

    def _sets(self) -> list[tuple[str, tuple[Any, ...], str]]:
        from bloonsim.decision.reactions import reaction_set_key

        cat, joint = self.catalogue, self.joint
        out: list[tuple[str, tuple[Any, ...], str]] = []
        seen: set[str] = set()
        for name in self.spec.sets:
            cands: list[tuple[Any, ...]] = []
            if name == "none":
                cands.append(())
            elif name == "joint" and joint:
                cands.append(tuple(joint))
            elif name == "single" and cat:
                cands.append((cat[0],))
            elif name == "singles":
                cands.extend((r,) for r in cat)
            for rs in cands:
                key = reaction_set_key(rs)
                if key not in seen:
                    seen.add(key)
                    out.append((name, rs, key))
        return out

    def _allowance(self, plan: Any) -> int:
        """M1: the baseline's lives lost before the plan's horizon ends (``find_vulnerabilities.allow_for``)."""
        if self.leaks is None:
            return 0
        cut = self.forker.horizon_end(plan) - int(self.forker.tick0)
        return max((int(n) for t, n in self.leaks if int(t) < cut), default=0)

    def _item(self, p: Any, name: str, rs: tuple[Any, ...], key: str) -> _Item:
        pol = self.policy.fork_copy(rs, self.at, self.trig.for_plan(p))
        return _Item(p, name, key, self.forker.vuln_job(p, pol, set_key=key, allowance=self._allowance(p)))

    def _after_baseline(self) -> list[Any]:
        """The plan x set jobs (``sets_when="always"``), or the no-reaction forks first (``"broken"``)."""
        sets = self._sets()
        if self.spec.sets_when == "broken" and any(key != "none" for _, _, key in sets):
            self.phase = "none"
            return self._queue([self._item(p, "none", (), "none") for p in self.plans])
        self.phase = "sets"
        return self._queue([self._item(p, name, rs, key) for p in self.plans for name, rs, key in sets])

    def step(self, recs: Sequence[Any]) -> list[Any]:
        from bloonsim.decision.vulnfinder import HELD

        self._attach(self.pending, recs)
        if self.phase == "baseline":
            self.leaks = tuple(self.baseline.rec.leaks)  # type: ignore[union-attr]
            if self.forker.shadow:  # [C10-1b] every later job carries the baseline's reference
                self.forker.shadow_ref = getattr(self.baseline.rec, "shadow_ref", None)  # type: ignore[union-attr]
            return self._after_baseline()
        if self.phase == "none":  # "broken": the reaction sets only where the no-reaction fork did not hold
            broken = {str(it.plan.key) for it in self.pending if it.rec.verdict != HELD}
            self.phase = "sets"
            return self._queue([self._item(p, name, rs, key) for p in self.plans if str(p.key) in broken
                                for name, rs, key in self._sets() if key != "none"])
        self.phase = "done"
        self.pending = []
        return []

    def records(self, fork_id0: int, versions: dict[str, Any]) -> list[ForkRecord]:
        vf = self.forker
        ms = self.ms
        rnd = int(ms.round.current)
        base_lost = int(self.baseline.rec.lives_lost) if self.baseline is not None else 0
        out: list[ForkRecord] = []
        for n, it in enumerate(self.items):
            r = it.rec
            p = it.plan
            legacy = {
                "tick": int(ms.tick), "round": rnd, "armed": it.set_key, "safe": None, "baseline_lost": base_lost,
                "cash_regime": f"batch:{self.level_key}", "mode": "batch", "rush_event": None,
                "opp_cash": round(self.cash, 2), "tolerance": int(vf.tolerance), "plan": _plan_or_none_key(p),
                "cost": round(float(p.cost), 2) if p is not None else 0.0, "rbe": int(p.rbe) if p is not None else 0,
                "set": it.set_key, "offset": int(getattr(r, "offset", 0)),
                "escalated": str(getattr(r, "escalated", "") or ""), "verdict": str(r.verdict),
                "lives_lost": int(r.lives_lost), "leak_tick": r.leak_tick, "death_tick": r.death_tick,
                "ticks": int(r.ticks), "bought": int(r.bought), "rejected": list(r.rejected),
                "reactions": [list(x) for x in r.reactions], "note": str(r.note), "eco": int(r.eco),
                "offsets": [list(x) for x in r.offsets], "unjudged_offsets": list(r.unjudged_offsets),
            }
            fr = ForkRecord.from_trace("vuln", legacy, ids=self._ids(fork_id0 + n), versions=dict(versions), plan=p,
                                       order={"prior_rank": self.plans.index(p) if p is not None else None,
                                              "prior_score": float(getattr(p, "prior", 0.0)) if p is not None
                                              else None, "model_hash": None})
            q = fr.question
            q["side"] = self.me
            q["reaction_set"] = it.set_key
            q["set_name"] = it.set_name
            q["start_offset"] = 0
            q["allowance"] = int(it.job.allowance)
            q["end_tick"] = it.job.end_tick
            q["level"] = self.level_key
            q["defender_model"] = None
            a = fr.answer
            a["raw_verdict"] = str(r.verdict)
            a["end_tick"] = int(r.end_tick)
            a["lives_before"] = int(r.lives_before)
            a["leaks"] = [list(x) for x in r.leaks]
            a["resolved"] = str(r.verdict) not in ("unresolved", "error", "")
            a["pruned"] = False
            a["source"] = "batch"
            a["wall_ms"] = it.wall_ms
            a["worker"] = None
            fr.context["catalogue"] = [x.key for x in self.catalogue]
            out.append(fr)
        return out


class _FixUnit(_VulnUnit):
    """:class:`FixSpec`'s unit: the vulnerability unit's phases (baseline, the joint forks), then the fix phase
    (one ``VulnForker`` per candidate; their sessions behind :class:`_FixUnit.Sessions`)."""

    kind = "fix"

    class Sessions:
        """The fix phase's executor sessions (one base per candidate) behind the one-session interface of
        :func:`iter_forks` (``prefetch_batches`` / ``result`` / ``done`` / ``walls``); jobs are routed by key (the
        set key carries the candidate's label, so keys are unique across the candidates)."""

        def __init__(self, pairs: Sequence[tuple[Any, Any]]) -> None:
            self.of = {j.key: s for j, s in pairs}
            self.sessions: list[Any] = []
            for _, s in pairs:
                if not any(s is x for x in self.sessions):
                    self.sessions.append(s)

        @property
        def done(self) -> Any:
            if any(getattr(s, "done", None) is None for s in self.sessions):
                return None  # an in-process session computes on demand
            return {k for s in self.sessions for k in s.done}

        @property
        def walls(self) -> dict[tuple, float]:
            out: dict[tuple, float] = {}
            for s in self.sessions:
                out.update(getattr(s, "walls", None) or {})
            return out

        def prefetch_batches(self, jobs: Sequence[Any], batch: int = BATCH_MAX, *, front: bool = False) -> None:
            groups: list[tuple[Any, list[Any]]] = []
            for j in jobs:
                s = self.of[j.key]
                g = next((g for g in groups if g[0] is s), None)
                if g is None:
                    groups.append((s, [j]))
                else:
                    g[1].append(j)
            for s, js in groups:
                s.prefetch_batches(js, batch, front=front)

        def result(self, job: Any) -> Any:
            return self.of[job.key].result(job)

    def start(self) -> list[Any]:
        from bloonsim.decision.counters import board_family, fix_candidates, towers_of_state

        jobs = super().start()
        self.family = board_family(towers_of_state(self.ms, self.me), self.gd)
        self.cands = fix_candidates(self.ms, self.me, self.gd, max_n=int(self.spec.candidates))
        self.fix_forkers: list[Any] = []
        self.fix_meta: list[tuple[_Item, Any]] = []  # (phase-2 item, its DefenceCandidate)
        self.fix_trigger: Any = None
        return jobs

    def step(self, recs: Sequence[Any]) -> list[Any]:
        if self.phase == "fix":
            self._attach(self.pending, recs)
            self.phase = "done"
            self.pending = []
            return []
        jobs = super().step(recs)
        if jobs or self.phase != "done":
            return jobs
        return self._fix_phase()

    def failing(self) -> list[_Item]:
        """The phase-1 joint items whose plan the joint set did not hold (``fix_with_reactions``' worst plans:
        ``VulnReport.failing`` without the error forks), in plan order."""
        return [it for it in self.items if it.set_name == "joint" and it.plan is not None
                and it.verdict in ("dead", "broken", "unresolved")]

    def _fix_phase(self) -> list[Any]:
        from bloonsim.decision.reactions import reaction_set_key
        from bloonsim.decision.vulnfinder import VulnForker, eco_stream, shift_plan

        ms, me, gd, spec = self.ms, self.me, self.gd, self.spec
        joint = tuple(self.joint)
        for it in self.items:  # the arming's trigger after this think's joint forks (find_vulnerabilities' note)
            if it.set_name == "joint" and it.plan is not None:
                self.trig.note(it.plan, joint)
        self.fix_trigger = trig = self.trig.live()
        worst = self.failing()
        if not worst or not self.cands or not joint:
            self.phase = "done"
            self.pending = []
            return []
        akey = reaction_set_key(joint)
        eco_rows = eco_stream(self.policy, ms, me, gd)  # the same eco stream as the report's forks
        base_lost = int(self.baseline.rec.lives_lost) if self.baseline is not None else 0
        leaks = tuple(self.leaks or ())
        new: list[_Item] = []
        pairs: list[tuple[Any, Any]] = []
        for c in self.cands:  # fix_with_reactions' candidate job, line for line
            vf = VulnForker(ms, me, gd, sim_s=float(spec.sim_s), attacker_cash=self.cash,
                            tolerance=int(self.forker.tolerance), period=int(spec.period),
                            stamp_delay=int(spec.stamp_delay), defender_cash_bonus=float(c.cost),
                            executor=self.executor)
            vf.set_eco_stream(eco_rows)
            vf.allowance = base_lost
            for a in c.actions:
                vf.submit_base(me, a)
            self.fix_forkers.append(vf)
            sess = vf.session()
            for it in worst:
                o = it.rec
                p = shift_plan(it.plan, o.offset if o is not None else 0)
                allow = None
                if leaks:
                    cut = vf.horizon_end(p) - int(ms.tick)
                    allow = max((int(n) for t, n in leaks if int(t) < cut), default=0)
                job = vf.vuln_job(p, self.policy.fork_copy(joint, self.at, trig), set_key=akey + "|" + c.label,
                                  allowance=allow)
                fi = _Item(p, "fix", akey + "|" + c.label, job)
                new.append(fi)
                self.fix_meta.append((fi, c))
                pairs.append((job, sess))
        self.sess = _FixUnit.Sessions(pairs)
        self.phase = "fix"
        return self._queue(new)

    def close(self) -> None:
        super().close()
        for vf in self.fix_forkers:
            vf.close()

    def records(self, fork_id0: int, versions: dict[str, Any]) -> list[ForkRecord]:
        from bloonsim.decision.counters import action_row, fix_kind, plan_family, round_bucket

        out = super().records(fork_id0, versions)
        meta = {id(it): c for it, c in self.fix_meta}
        rnd = int(self.ms.round.current)
        pf_of: dict[str, str] = {}
        for it, fr in zip(self.items, out):
            q = fr.question
            q["board_family"] = self.family
            if it.plan is not None:
                k = str(it.plan.key)
                if k not in pf_of:
                    pf_of[k] = plan_family(it.plan)
                q["plan_family"] = pf_of[k]
            else:
                q["plan_family"] = None
            q["round"] = rnd
            q["round_bucket"] = round_bucket(rnd)
            c = meta.get(id(it))
            if c is not None:
                q["fix"] = {"label": c.label, "kind": fix_kind(c.label), "cost": round(float(c.cost), 2),
                            "actions": [action_row(a) for a in c.actions]}
        return out


def _units(pairs: Iterable[tuple[PositionRecord, Any]], specs: Sequence[Any], gd: "GameData",
           executor: Any, behaviour: Any) -> Iterator[_Unit]:
    for pos, ms in pairs:
        if ms is None:
            continue
        for spec in specs:
            cls = _KillUnit if spec.kind == "kill" else _FixUnit if spec.kind == "fix" else _VulnUnit
            for level in spec.levels:
                yield cls(pos, ms, spec, level, gd, executor, behaviour)


def _shadowed(units: Iterable[_Unit], shadow: bool) -> Iterator[_Unit]:
    """[C10-1b] ``units`` with their ``shadow`` setting (``_units`` keeps its signature: ``trace/humanpos.py``
    replaces it)."""
    for u in units:
        u.shadow = bool(shadow)
        yield u


# ------------------------------------------------------------------------------------------------------------------
# the run
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class BatchStats:
    positions: int = 0
    skipped: int = 0  # positions whose stream ended before their tick
    units: int = 0
    forks: int = 0
    ticks: int = 0
    records: int = 0
    wall_s: float = 0.0
    first_fork_s: float = 0.0  # wall until the first record arrived (replay lead-in)
    workers: int = 0
    batch: int = 0
    loadavg_before: tuple[float, float, float] = (0.0, 0.0, 0.0)
    loadavg_after: tuple[float, float, float] = (0.0, 0.0, 0.0)
    pool: dict[str, Any] = field(default_factory=dict)
    by_verdict: dict[str, int] = field(default_factory=dict)
    by_round: dict[str, int] = field(default_factory=dict)

    @property
    def forks_per_s(self) -> float:
        return self.forks / self.wall_s if self.wall_s > 0 else 0.0

    def as_dict(self) -> dict[str, Any]:
        d = {k: getattr(self, k) for k in self.__slots__}  # type: ignore[attr-defined]
        d["forks_per_s"] = round(self.forks_per_s, 2)
        d["wall_s"] = round(self.wall_s, 3)
        d["first_fork_s"] = round(self.first_fork_s, 3)
        return d


def _behaviour(behaviour: Any) -> Any:
    """The ``Behaviour`` the run labels with: None = the default file, a name / path, or the object (as the in-match
    player resolves its own; ``decision.behaviour.behaviour_source``)."""
    from bloonsim.decision.behaviour import behaviour_source

    return behaviour_source(behaviour)


def _versions(specs: Sequence[Any], behaviour: Any) -> dict[str, Any]:
    """The version group of every record: the behaviour's hash as the in-match finders stamp it
    (``declog.versions(behaviour=)``), the specs' hash as ``compute_hash``, the opponent model, engine, commit."""
    return {"behaviour_hash": str(behaviour.hash), "behaviour": str(behaviour.name),
            "compute_hash": sha([spec_dict(s) for s in specs]), "opponent_model_hash": opponent_model_hash(),
            "engine": engine_stamp(), "code_commit": git_ref("HEAD", short=True), "schema": SCHEMA}


def _loadavg() -> tuple[float, float, float]:
    try:
        return tuple(round(x, 2) for x in os.getloadavg())  # type: ignore[return-value]
    except (OSError, AttributeError):
        return (0.0, 0.0, 0.0)


def iter_forks(pairs: Iterable[tuple[PositionRecord, Any]], specs: Sequence[Any], *, executor: Any, gd: "GameData",
               batch: int = BATCH_MAX, window: int | None = None, stats: BatchStats | None = None,
               behaviour: Any = None, shadow: bool = False) -> Iterator[tuple[_Unit, list[ForkRecord]]]:
    """The units of ``pairs`` x ``specs`` labelled on ``executor`` (module docstring "Scheduling"), yielding each
    unit with its records as it completes, in order. ``behaviour``: None = the default behaviour (its ``plan_prior``
    orders the lattices, its ``hash`` is stamped), a name / path or a ``Behaviour``. ``shadow`` [C10-1b]: each unit's
    no-rush baseline runs first and alone and records the attacker's round flow; the unit's later forks run with
    the attacker's field shadowed while valid and on both fields otherwise (the same records; the kill unit gains
    one phase)."""
    st = stats if stats is not None else BatchStats()
    workers = int(getattr(executor, "workers", 0) or 0)
    win = max(1, int(window if window is not None else max(1, 2 * workers)))
    b = _behaviour(behaviour)
    versions = _versions(specs, b)
    try:
        from bloonsim.fast import state_hash
    except Exception:  # noqa: BLE001
        state_hash = None  # type: ignore[assignment]
    hashes: dict[int, int | None] = {}
    inflight: deque[_Unit] = deque()
    fork_id = [0]
    t0 = time.perf_counter()

    def submit(u: _Unit, front: bool) -> None:
        if u.jobs:
            u.sess.prefetch_batches(u.jobs, batch, front=front)

    def open_unit(u: _Unit) -> None:
        u.jobs = u.start()
        u.sess = u.forker.session()
        submit(u, front=False)

    def ready(u: _Unit) -> bool:
        """Every job of the unit's current phase has a record (an in-process session computes on demand)."""
        done = getattr(u.sess, "done", None)
        return done is None or all(j.key in done for j in u.jobs)

    def advance(u: _Unit) -> None:
        """Consume the phase's records and queue the next phase (ahead of the younger units' first phases)."""
        recs = [u.sess.result(j) for j in u.jobs]
        st.forks += len(recs)
        st.ticks += sum(int(r.ticks) + int(getattr(r, "sub_ticks", 0)) for r in recs)
        u.jobs = u.step(recs)
        if u.jobs:
            submit(u, front=True)

    def wait() -> None:
        pump = getattr(executor, "_pump", None)
        if pump is not None:
            pump(block=True)

    def finish(u: _Unit) -> tuple[_Unit, list[ForkRecord]]:
        while u.jobs:  # (an in-process unit: synchronous)
            advance(u)
        if state_hash is not None:
            k = id(u.ms)
            if k not in hashes:
                try:
                    hashes[k] = int(state_hash(u.ms, gd))
                except Exception:  # noqa: BLE001
                    hashes[k] = None
            ver = {**versions, "base_state_hash": hashes[k]}
        else:
            ver = {**versions, "base_state_hash": None}
        recs_out = u.records(fork_id[0] + 1, ver)
        fork_id[0] += len(recs_out)
        u.close()
        st.units += 1
        st.records += len(recs_out)
        if st.first_fork_s == 0.0:
            st.first_fork_s = time.perf_counter() - t0
        for fr in recs_out:
            v = str(fr.answer.get("verdict"))
            st.by_verdict[v] = st.by_verdict.get(v, 0) + 1
            r = str(fr.context.get("round"))
            st.by_round[r] = st.by_round.get(r, 0) + 1
        return u, recs_out

    # the event loop: keep ``win`` units with work in flight, advance any unit whose phase has arrived (so the phases
    # of different units overlap on the workers), emit in order from the head; block only when nothing can move
    units = _shadowed(_units(_count(pairs, st), specs, gd, executor, b), shadow)
    exhausted = False
    while True:
        while not exhausted and sum(1 for u in inflight if u.jobs) < win and len(inflight) < 4 * win:
            u = next(units, None)
            if u is None:
                exhausted = True
                break
            open_unit(u)
            inflight.append(u)
        if not inflight:
            break
        moved = False
        for u in list(inflight):
            if u.jobs and ready(u):
                advance(u)
                moved = True
        while inflight and not inflight[0].jobs:
            yield finish(inflight.popleft())
            moved = True
        if not moved:
            wait()
    st.wall_s = time.perf_counter() - t0


def _count(pairs: Iterable[tuple[PositionRecord, Any]], st: BatchStats) -> Iterator[tuple]:
    for pos, ms in pairs:
        st.positions += 1
        if ms is None:
            st.skipped += 1
        yield pos, ms


def run_forks(positions: Sequence[PositionRecord], specs: Sequence[Any], workers: int = 16, batch: int = BATCH_MAX, *,
              gd: "GameData | None" = None, streams: Sequence[Any] | None = None,
              states: Iterable[tuple[PositionRecord, Any]] | None = None, out: str | Path | None = None,
              sink: Any = None, executor: Any = None, window: int | None = None, replay_workers: int | None = None,
              behaviour: Any = None, progress: Any = None, shadow: bool = True) -> BatchStats:
    """Label ``positions`` with ``specs`` on ``workers`` fork workers (0 = in-process) in batches of ``batch`` jobs,
    writing ``ForkRecord`` JSONL to ``out`` (``.gz`` compressed) or to ``sink`` (a ``declog`` sink; e.g.
    ``MemorySink``). The states come from ``states`` (``(position, MatchState)`` pairs, e.g. planted boards) or are
    replayed from ``streams`` (:func:`bloonsim.decision.positions.replay_positions`, on ``replay_workers`` processes,
    default = ``workers``). ``executor``: a ready executor (else a ``ForkPool`` / ``InProcessExecutor`` is made and
    closed here). The file starts with a ``header`` (versions, specs, counts) and ends with a ``summary`` (the
    :class:`BatchStats`). ``behaviour``: the ``Behaviour`` (None = the default file; a name / path; the object) whose
    ``plan_prior`` orders every lattice and whose ``hash`` every record carries, as the in-match finders'
    records do. ``progress``: ``fn(stats)`` after every unit. ``shadow`` [C10-1b, default on]: :func:`iter_forks`
    (the records are the two-field records either way; ``BatchStats.pool`` counts the shadow forks, fallbacks by
    reason and shadowed ticks)."""
    from bloonsim.analysis._core import get_gd
    from bloonsim.decision.forkpool import ForkPool, InProcessExecutor
    from bloonsim.decision.positions import replay_positions

    gd = get_gd(gd)
    specs = list(specs)
    if not specs:
        raise ValueError("no specs")
    st = BatchStats(workers=int(workers), batch=int(batch), loadavg_before=_loadavg())
    own = executor is None
    ex = executor if executor is not None else (InProcessExecutor(strict=True) if int(workers) <= 0
                                                 else ForkPool(gd, int(workers)))
    if states is None:
        if streams is None:
            raise ValueError("run_forks needs states or streams")
        pairs: Iterable[tuple[PositionRecord, Any]] = replay_positions(
            positions, streams, workers=int(replay_workers if replay_workers is not None else workers), gd=gd)
    else:
        pairs = states
    if sink is None:
        sink = JsonlWriter(out) if out is not None else MemorySink()
    b = _behaviour(behaviour)
    versions = _versions(specs, b)
    sink.write({"type": "header", "schema": SCHEMA, "versions": versions, "volatile": True,
                "behaviour": b.describe(),
                "batch": {"specs": [spec_dict(s) for s in specs], "workers": int(workers), "batch": int(batch),
                          "positions": len(positions)}})
    t0 = time.perf_counter()
    try:
        for _u, recs in iter_forks(pairs, specs, executor=ex, gd=gd, batch=batch, window=window, stats=st,
                                   behaviour=b, shadow=shadow):
            for fr in recs:
                sink.write(fr.to_dict())
            if progress is not None:
                progress(st)
    finally:
        st.wall_s = time.perf_counter() - t0
        st.loadavg_after = _loadavg()
        pst = getattr(ex, "stats", None)
        st.pool = pst.as_dict() if pst is not None else {}
        if own:
            ex.close()
        sink.write({"type": "summary", "batch": st.as_dict()})
        sink.close()
    return st


# ------------------------------------------------------------------------------------------------------------------
# resuming an interrupted label run (tools/batch_forks.py label --resume, tools/counter_table.py label --resume)
# ------------------------------------------------------------------------------------------------------------------

def _good_lines(path: str | Path) -> Iterator[str]:
    """The complete lines of a JSONL(.gz) file, in order, stopping silently at a truncated gzip member (a killed
    writer) or a cut last line; concatenated gzip members are read through."""
    import gzip
    import zlib

    p = Path(path)
    opener: Any = gzip.open if p.suffix == ".gz" else open
    try:
        with opener(p, "rt", encoding="utf-8") as fh:
            for line in fh:
                if not line.endswith("\n"):
                    return
                yield line
    except (EOFError, OSError, zlib.error, UnicodeDecodeError):
        return


def scan_fork_file(path: str | Path) -> dict[str, Any]:
    """One tolerant pass over a fork-record file: ``records`` (fork rows), ``positions`` (distinct
    ``ids.position_id``), ``ids`` (that set), ``last`` (the position of the last fork row) and the line plan of a
    resume: ``cut`` (the line where the last position's rows start) and ``drop`` (header lines after the first,
    summary lines and unparseable lines)."""
    import json

    ids: set[str] = set()
    records = before_cut = 0
    last: str | None = None
    cut = 0
    drop: set[int] = set()
    seen_header = False
    for i, line in enumerate(_good_lines(path)):
        try:
            r = json.loads(line)
        except ValueError:
            drop.add(i)
            continue
        t = r.get("type")
        if t == "fork":
            records += 1
            pid = (r.get("ids") or {}).get("position_id")
            if pid is None:  # no stable key: kept, never counted as labelled
                continue
            if pid != last:
                last, cut, before_cut = str(pid), i, records - 1
            ids.add(str(pid))
        elif t == "header" and not seen_header:
            seen_header = True
        else:
            drop.add(i)
    return {"records": records, "positions": len(ids), "ids": ids, "last": last, "cut": cut,
            "before_cut": before_cut, "drop": drop}


def resume_fork_file(path: str | Path) -> tuple[set[str], JsonlWriter | None, dict[str, Any]]:
    """Prepare ``path`` (an interrupted ``run_forks`` output) for a resumed run. The rows of a position are
    contiguous (units are emitted in position order), so every position but the last one seen is complete; the last
    one is relabelled (it may have been cut mid-unit). The file is rewritten in place (atomically, via a temporary
    file) to its first header plus the complete positions' rows, and an append writer on it is returned with the
    set of labelled position ids and ``{"records", "positions"}`` of what was kept. A file without fork rows gives
    ``(set(), None, ...)``: the caller labels from scratch (overwriting)."""
    import gzip

    p = Path(path)
    sc = scan_fork_file(p)
    done = set(sc["ids"]) - ({sc["last"]} if sc["last"] is not None else set())
    if not done:
        return set(), None, {"records": 0, "positions": 0}
    tmp = p.with_name(p.name + ".resume.tmp")
    fh: Any = gzip.open(tmp, "wt", encoding="utf-8") if p.suffix == ".gz" else open(tmp, "w", encoding="utf-8")
    with fh:
        for i, line in enumerate(_good_lines(p)):
            if i >= sc["cut"]:
                break
            if i not in sc["drop"]:
                fh.write(line)
    os.replace(tmp, p)
    return done, JsonlWriter(p, append=True), {"records": sc["before_cut"], "positions": len(done)}


def resume_positions(positions: Sequence[PositionRecord], out: str | Path) -> tuple[list[PositionRecord], Any,
                                                                                      dict[str, Any] | None]:
    """The label tools' ``--resume``: with an existing ``out``, the positions not yet labelled in it, the append sink
    for :func:`run_forks` and what was kept (:func:`resume_fork_file`); else ``(positions, None, None)``."""
    from bloonsim.decision.positions import position_id

    if not Path(out).exists():
        return list(positions), None, None
    done, sink, kept = resume_fork_file(out)
    if sink is None:
        return list(positions), None, None
    return [p for p in positions if position_id(p) not in done], sink, kept


def resume_summary(out: str | Path, kept: dict[str, Any] | None) -> dict[str, Any]:
    """The ``file`` block of a resumed run's summary: the fork rows and labelled positions of the whole ``out`` file
    (``kept`` = what the resume found already there)."""
    sc = scan_fork_file(out)
    return {"path": str(out), "records": sc["records"], "positions": sc["positions"],
            "resumed": kept or {"records": 0, "positions": 0}}


__all__ = ["BatchStats", "FixSpec", "KillSpec", "LEVEL_CASH", "SET_NAMES", "VulnSpec", "iter_forks",
           "resume_fork_file", "resume_positions", "resume_summary", "run_forks", "scan_fork_file", "spec_dict"]
