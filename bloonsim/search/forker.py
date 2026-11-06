"""The fork drivers of the search (docs/SPEC.md §2.9): ``KillFinder`` / ``VulnForker`` wrapped, not duplicated.

The drivers stay in ``decision/killfinder.py`` / ``decision/vulnfinder.py`` (importable as before) until W10 moves
their fork methods here and deletes the searches around them; the search imports them only through this module, so
W10's move is a change of this file alone. What is added here: the forker factory the batch pattern of
``plan/forks.fork_all`` uses (one forker per side, the real lives put back on the attacker, his loadout on his
defender model), a RushPlan shifted in time (a P1 fork started at a schedule checkpoint), and the plan -> actions
expansion of an attack candidate.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Sequence

from bloonsim.decision.forkpool import ForkPoolError  # noqa: F401  (re-exported)
from bloonsim.decision.killfinder import KillFinder  # noqa: F401  (re-exported)
from bloonsim.decision.plan.forks import PlanOutcome, read_side  # noqa: F401  (re-exported)
from bloonsim.decision.plan.types import SideRead  # noqa: F401  (re-exported)
from bloonsim.decision.vulnfinder import VulnForker


def make_forker(state: Any, side: int, gd: Any, *, sim_s: float, executor: Any = None,
                his_loadout: Sequence[str] = (), me: int | None = None) -> VulnForker:
    """A ``VulnForker`` on ``side``'s field (``side`` = the defender of the plan it forks) with the real lives of
    both players as ``plan_lives`` (``run_plan`` restores them after the kill finder's keep_alive) and, on his
    field, his loadout for the defender model."""
    fk = VulnForker(state, int(side), gd, sim_s=float(sim_s), executor=executor)
    fk.plan_lives = tuple(int(p.lives) for p in state.players)
    if me is not None and int(side) != int(me) and his_loadout:
        fk.defender_towers = tuple(his_loadout)
    return fk


def shift_plan(plan: Any, d: int) -> Any:
    """``plan`` (a RushPlan) with every tick moved by ``d`` (``plan/forks.plan_at``'s shift)."""
    d = int(d)
    if plan is None or d == 0:
        return plan

    def sh(xs: Sequence[int]) -> tuple[int, ...]:
        return tuple(int(x) + d for x in xs)

    return replace(plan, purchase_ticks=sh(plan.purchase_ticks), wave_starts=sh(plan.wave_starts),
                   wave_pops=sh(plan.wave_pops), first_spawn_tick=int(plan.first_spawn_tick) + d,
                   boost_tick=None if plan.boost_tick is None else int(plan.boost_tick) + d,
                   tick0=int(plan.tick0) + d)


def plan_at_offset(plan: Any, tick: int, offset: int) -> Any:
    """``plan`` shifted so that its first purchase lands at ``tick + offset``."""
    pts = tuple(getattr(plan, "purchase_ticks", ()) or ())
    if not pts:
        return plan
    return shift_plan(plan, int(tick) + int(offset) - int(pts[0]))


def plan_actions(plan: Any, state: Any, me: int, gd: Any, tick: int) -> list[tuple[int, Any]]:
    """(offset from ``tick``, action) of ``plan``'s sends and boost (``plan/forks._plan_actions``)."""
    from bloonsim.decision.plan.forks import _plan_actions

    return [(int(t) - int(tick), a) for t, a in _plan_actions(plan, state, me, gd)]


__all__ = ["ForkPoolError", "KillFinder", "PlanOutcome", "SideRead", "VulnForker", "make_forker", "plan_actions",
           "plan_at_offset", "read_side", "shift_plan"]
