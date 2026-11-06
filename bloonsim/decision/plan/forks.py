"""The v2 planner's forks: every (candidate, branch) pair of one decision as one batch on the fork pool
(docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §1-§4; the orchestrator's INTERFACES §2 "forks.py").

One fork = ``VulnForker.run_plan`` (``bloonsim/decision/vulnfinder.py``; forkpool job kind ``"plan"``): the base
cloned, our candidate's actions stamped at their ticks, the attacker's sends played with the kill finder's
machinery and, when a reaction set is given, his side driven by the kill finder's defender model; to the static
horizon H, then on to T_clear (no sent bloon alive, nothing queued or in flight, on either field) up to the fork point
+ ``econ.horizon_max_ticks``; both sides read with ``plan.value.features_at``.

Which forker a pair runs on (the forker's ``side`` is the side whose reaction set drives it):

* our candidate sends (``Candidate.plan``) and the branch has a ``reaction_set``: the forker is on HIS field
  (``VulnForker(state, him)``: the attacker is us, our plan at the candidate's send ticks, his reactions drive him);
  our other actions stamped on our side;
* otherwise: the forker is on OUR field (``VulnForker(state, me)``): the attacker is him, playing the branch's
  ``his_plan`` (the ``rush`` branch) or nothing; our candidate's actions (sends included) stamped on our side.

``PlanOutcome.ours`` / ``his`` are mapped back to the planner's ``me`` by the job's ``me``, whichever forker ran it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Any, Callable, Sequence

from bloonsim.decision.plan.types import KINDS, Branch, BranchOutcome, Candidate, PlanContext, SideRead


@dataclass
class PlanOutcome:
    """The record of one ``"plan"`` fork (``VulnForker.run_plan``). ``verdict`` "error" (with ``error``): the fork
    failed (a strict pool raises ``ForkPoolError`` on it; ``fork_all`` maps either to ``BranchOutcome.error``)."""

    ours: SideRead | None
    his: SideRead | None
    end_tick: int
    ticks: int
    error: str = ""
    verdict: str = "plan"
    round: int = 0
    subforks: int = 0  # the defender model's lookahead sub-forks inside this fork
    sub_ticks: int = 0
    set_key: str = ""
    note: str = ""
    choices: tuple = ()  # the defender model's choices (KillFinder _KillRun.choices)
    leak_tick: int | None = None  # the first leak on OUR field (a forker on our field only; else None)


def read_side(ms: Any, side: int, gd: Any, *, start: int, death_tick: int | None = None) -> SideRead:
    """``value.features_at`` of ``side`` at the fork's end state ``ms``, with the bananas that expired since the fork
    point ``start`` (the fork's events, as ``VulnForker.run_econ`` reads them)."""
    from bloonsim.decision.plan.value import features_at
    from bloonsim.match.events import EventKind

    exp = 0.0
    for e in ms.events.events:
        if e.tick >= start and e.player == side and e.kind is EventKind.COLLECTABLE_EXPIRED:
            exp += float(e.data.get("value", 0.0))
    return features_at(ms, int(side), gd, expired=exp, death_tick=death_tick)


_EMPTY = SideRead(lives=0, cash=0.0, income=0.0, dead=True)


def _is_send(a: Any) -> bool:
    return type(a).__name__ == "SendBloons"


def _is_boost(a: Any) -> bool:
    return type(a).__name__ == "ActivatePower" and "boost" in str(getattr(a, "power", "")).lower() and \
        "bloon" in str(getattr(a, "power", "")).lower()


def plan_at(plan: Any, tick: int, cand: Candidate) -> Any:
    """``plan`` shifted so that its first purchase lands on the candidate's first send (``tick`` + its offset): the
    kill scan planned it a few ticks ago; the candidate's offsets are what the enactor will issue."""
    pts = tuple(getattr(plan, "purchase_ticks", ()) or ())
    if not pts:
        return plan
    offs = [int(o) for o, a in cand.actions if _is_send(a)]
    want = int(tick) + (min(offs) if offs else 0)
    d = want - int(pts[0])
    if d == 0:
        return plan

    def sh(xs: Sequence[int]) -> tuple[int, ...]:
        return tuple(int(x) + d for x in xs)

    return replace(plan, purchase_ticks=sh(pts), wave_starts=sh(plan.wave_starts), wave_pops=sh(plan.wave_pops),
                   first_spawn_tick=int(plan.first_spawn_tick) + d,
                   boost_tick=None if plan.boost_tick is None else int(plan.boost_tick) + d,
                   tick0=int(plan.tick0) + d)


def _plan_actions(plan: Any, state: Any, me: int, gd: Any) -> list[tuple[int, Any]]:
    """(absolute tick, action) of ``plan``'s sends and boost (an attack candidate without explicit actions)."""
    from bloonsim.analysis._core import BLOON_BOOST
    from bloonsim.decision.rushes import bloon_boost_power
    from bloonsim.match.actions import ActivatePower, SendBloons

    out = [(int(t), SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow))
           for so, t in zip(plan.sends, plan.purchase_ticks)]
    if plan.boost_tick is not None:
        out.append((int(plan.boost_tick), ActivatePower(bloon_boost_power(state, me, gd) or BLOON_BOOST)))
    return sorted(out, key=lambda x: x[0])


def our_policy(ctx: PlanContext) -> tuple[Any, str]:
    """(our ReactionPolicy for the ``rush`` branch, how it was made) or (None, why). The player's
    ``ctx.reaction_policy`` with its armed set when it has one; otherwise (unarmed, or None: the replay tool / tests,
    a default ``ReactionPolicy(gd, me, ReactionConfig())``) armed now with the monotone catalogue
    (``vulnfinder.MONOTONE_KINDS``: powers, abilities, sell-and-upgrade, upgrades: the vulnerability finder's
    ``all`` set). run_plan runs a fork copy per job."""
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy, reaction_catalogue
    from bloonsim.decision.vulnfinder import MONOTONE_KINDS

    me = int(ctx.me)
    pol = ctx.reaction_policy
    if pol is not None and getattr(pol, "armed", ()):
        return pol, f"the player's armed set ({len(pol.armed)} reactions)"
    try:
        base = pol if pol is not None else ReactionPolicy(ctx.gd, me, ReactionConfig())
        cat = reaction_catalogue(ctx.state, ctx.gd, me, base.cfg)
        joint = tuple(r for r in cat if r.kind in MONOTONE_KINDS)
        if not joint:
            return None, "no monotone reaction in our catalogue"
        p = base.fork_copy()
        p.arm(joint, from_tick=int(ctx.tick))
    except Exception as e:  # noqa: BLE001 -- no policy: the branch is skipped and the line says so
        return None, f"no policy ({type(e).__name__}: {e})"
    src = "the player's policy" if pol is not None else "a default ReactionPolicy"
    return p, f"{src} armed with the monotone catalogue ({len(joint)}: {'+'.join(sorted({r.kind for r in joint}))})"


def n_jobs(c: Candidate, bs: Sequence[Branch]) -> int:
    """The distinct forks of ``c`` under ``bs`` (a reaction set drives his side only when ``c`` sends: on our field
    the branches differ by his plan alone)."""
    eff = set()
    for b in bs:
        if c.plan is not None and b.reaction_set:
            eff.add(("his", tuple(b.reaction_set), int(b.delay)))
        else:
            p = b.his_plan
            eff.add(("ours", None if p is None else (p.key, tuple(p.purchase_ticks), p.boost_tick)))
    return len(eff)


def _budget(rows: list[tuple[Candidate, list[Branch]]], budget: int) -> tuple[list[tuple[Candidate, list[Branch]]],
                                                                               list[str]]:
    """Drop whole candidates, lowest :data:`KINDS` priority last-first, until the jobs fit ``budget`` (hold stays)."""
    pri = {k: i for i, k in enumerate(KINDS)}
    order = sorted(range(len(rows)), key=lambda i: (pri.get(rows[i][0].kind, len(KINDS)), i))
    keep = set(order)
    cost = [n_jobs(c, bs) for c, bs in rows]
    total = sum(cost)
    dropped: list[str] = []
    for i in reversed(order):
        if total <= int(budget):
            break
        c = rows[i][0]
        if c.kind == "hold" or c.label == "hold":
            continue
        keep.discard(i)
        total -= cost[i]
        dropped.append(c.label)
    return [rows[i] for i in range(len(rows)) if i in keep], dropped


def fork_all(ctx: PlanContext, cands: Sequence[Candidate], branches_of: Callable[[Candidate], list[Branch]],
             H: int, *, info: dict[str, Any] | None = None) -> dict[str, list[BranchOutcome]]:
    """Every candidate under its branches, one fork per pair, as one batch per forker (``prefetch_batches`` on the
    pool; in-process forks one by one without an executor), within ``ctx.budget_forks`` jobs (whole candidates
    dropped by KINDS priority from the end). A failed fork -> ``BranchOutcome.error``. ``info`` (optional) receives
    ``forks`` (jobs + the defender model's sub-forks), ``jobs``, ``ticks``, ``round_h`` (the latest end round),
    ``dropped`` (labels over the budget), ``wall_s``."""
    from bloonsim.decision.forkpool import ForkPoolError
    from bloonsim.decision.vulnfinder import VulnForker

    w0 = time.perf_counter()
    me, him, gd = int(ctx.me), 1 - int(ctx.me), ctx.gd
    tick = int(ctx.tick)
    rows = [(c, list(branches_of(c)) or [Branch("none", 1.0)]) for c in cands]
    rows, dropped = _budget(rows, int(ctx.budget_forks))
    lives = tuple(int(p.lives) for p in ctx.state.players)
    sim_s = max(1, int(H) - tick) / 60.0
    forkers: dict[int, Any] = {}

    def forker(side: int) -> Any:
        fk = forkers.get(side)
        if fk is None:
            fk = VulnForker(ctx.state, side, gd, sim_s=sim_s, executor=ctx.executor)
            fk.plan_lives = lives  # run_plan puts the kill finder's keep_alive lives back
            if side == him and ctx.his_loadout:
                fk.defender_towers = tuple(ctx.his_loadout)
            forkers[side] = fk
        return fk

    jobs: list[tuple[str, Branch, Any, Any]] = []  # (label, branch, forker, job)
    pol_box: tuple[Any, str] | None = None
    skipped: list[str] = []  # rush branches without a policy of ours (not forked)
    for c, bs in rows:
        for b in bs:
            if c.plan is not None and b.reaction_set:
                fk = forker(him)
                if any(str(r).startswith("pro:") for r in b.reaction_set) and not fk.pro_responses:
                    # the rows the branch table named (opponent_branches: his cash banks excluded, his loadout)
                    from bloonsim.decision.plan.opponent_branches import pro_responses

                    fk.pro_responses = {str(k): tuple(tuple(tuple(e) for e in s) for s in v)
                                        for k, v in pro_responses(ctx).items()}
                plan = plan_at(c.plan, tick, c)
                ours = [(tick + int(o), a) for o, a in c.actions if not (_is_send(a) or _is_boost(a))]
                job = fk.plan_job(ours, plan, tuple(b.reaction_set), int(H), f"{c.label}|{b.key}",
                                  int(b.delay), me=me)
            else:
                pol = None
                if b.his_plan is not None:  # the rush branch: our reaction policy answers it (a threat is a reserve)
                    if pol_box is None:
                        pol_box = our_policy(ctx)
                    pol = pol_box[0]
                    if pol is None:
                        skipped.append(f"{c.label}|{b.key}")
                        continue
                fk = forker(me)
                ours = [(tick + int(o), a) for o, a in c.actions]
                if c.plan is not None and not any(_is_send(a) for _, a in ours):
                    ours += _plan_actions(plan_at(c.plan, tick, c), ctx.state, me, gd)
                job = fk.plan_job(ours, b.his_plan, (), int(H), f"{c.label}|{b.key}", int(b.delay), me=me,
                                  policy=pol)
            jobs.append((c.label, b, fk, job))
    # a branch whose fork is another branch's of the same candidate (on our field a reaction set drives nothing:
    # "joint" without a send of ours is "none") runs once; the record is shared (``BranchOutcome.forks`` 0 on the copy)
    first: dict[tuple, int] = {}
    same: dict[int, int] = {}
    for i, (label, b, fk, job) in enumerate(jobs):
        pk = None if job.plan is None else (job.plan.key, job.plan.purchase_ticks, job.plan.boost_tick)
        eff = (label, id(fk), pk, tuple((t, repr(a)) for t, a in job.ours), job.his_reactions,
               job.his_delay if job.his_reactions else 0)
        if eff in first:
            same[i] = first[eff]
        else:
            first[eff] = i
    for fk in forkers.values():  # one batched submission per forker base (nothing waited for)
        mine = [j for i, (_, _, f, j) in enumerate(jobs) if f is fk and i not in same]
        s = fk.session()
        if getattr(ctx.executor, "workers", 0) and hasattr(s, "prefetch_batches"):
            s.prefetch_batches(mine)
    out: dict[str, list[BranchOutcome]] = {c.label: [] for c, _ in rows}
    n_forks = n_ticks = 0
    round_h = int(ctx.round)
    recs: dict[int, tuple[Any, str]] = {}
    try:
        for i, (label, b, fk, job) in enumerate(jobs):
            shared = i in same
            if shared:
                rec, err = recs[same[i]]
            else:
                try:
                    rec = fk.fork(job)
                    err = (rec.error or rec.note or "fork error") if rec.verdict == "error" else ""
                except ForkPoolError as e:
                    rec, err = None, f"{e.kind}: {e.message}"
                except Exception as e:  # noqa: BLE001 -- one failed fork drops its candidate, not the decision
                    rec, err = None, f"{type(e).__name__}: {e}"
                recs[i] = (rec, err)
            if rec is None or err:
                out[label].append(BranchOutcome(branch=b, ours=_EMPTY, his=_EMPTY, end_tick=tick, ticks=0,
                                                forks=0 if shared else 1, error=err or "fork error"))
                n_forks += 0 if shared else 1
                continue
            n = 0 if shared else 1 + int(rec.subforks)
            n_forks += n
            n_ticks += 0 if shared else int(rec.ticks) + int(rec.sub_ticks)
            round_h = max(round_h, int(rec.round))
            if isinstance(ctx.cache, dict) and fk.side == me:  # the planner's fidelity flag reads our first leak
                ctx.cache.setdefault("plan.leaks", {})[(label, b.key, tick)] = (
                    rec.leak_tick if rec.leak_tick is not None else 10 ** 9)
            out[label].append(BranchOutcome(branch=b, ours=rec.ours, his=rec.his, end_tick=int(rec.end_tick),
                                            ticks=int(rec.ticks), forks=n))
    finally:
        for fk in forkers.values():
            fk.close()
    if info is not None:
        info.update(rush_policy=None if pol_box is None else pol_box[1], rush_skipped=tuple(skipped))
        info.update(forks=n_forks, jobs=len(jobs) - len(same), shared=len(same), ticks=n_ticks, round_h=round_h, dropped=tuple(dropped),
                    wall_s=time.perf_counter() - w0)
    return out
