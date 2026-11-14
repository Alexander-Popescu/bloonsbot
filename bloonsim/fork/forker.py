"""The fork drivers of the search (docs/SPEC.md §2.9): ``KillFinder`` / ``VulnForker`` wrapped, not duplicated.

The drivers (``KillFinder.run / _drive / session / fork``, ``VulnForker.run_vuln / run_plan / run_econ``) stay in
``fork/killfinder.py`` / ``fork/vulnfinder.py`` (their searches are deleted, W10); the search imports them only
through this module. Here: the record of one ``"plan"`` fork (:class:`PlanOutcome`, read by ``VulnForker.run_plan``
with :func:`read_side`), the forker factory (one forker per side, the real lives put back on the attacker, his
loadout on his defender model), a RushPlan shifted in time (a P1 fork started at a schedule checkpoint), and the
plan -> actions expansion of an attack candidate.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Sequence

from bloonsim.fork.pool import ForkPoolError  # noqa: F401  (re-exported)
from bloonsim.fork.killfinder import KillFinder  # noqa: F401  (re-exported)
from bloonsim.fork.vulnfinder import VulnForker
from bloonsim.search.value import SideRead, features_at


@dataclass
class PlanOutcome:
    """The record of one ``"plan"`` fork (``VulnForker.run_plan``). ``verdict`` "error" (with ``error``): the fork
    failed (a strict pool raises ``ForkPoolError`` on it)."""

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
    choice_ticks: tuple = ()  # round 3: the tick of each of ``choices`` (a line fork's policy actions)
    acted: tuple = ()  # M8: the policy's accepted actions, (tick, action, cash at the decision)
    track: tuple = ()  # M8 round 5: (tick, cash, lives, income) of our side at the policy's decision ticks
    leak_tick: int | None = None  # the first leak on OUR field (a forker on our field only; else None)
    #: ``run_plan(unbounded=True)``: the defender's leak - his lives at the fork start (negative: survived by it),
    #: and (death tick - the plan's first spawn) / (H - first spawn) when he died
    excess: int | None = None
    death_frac: float | None = None
    #: ``run_plan(tick_cap=...)``: the cap cut the fork before H / T_clear; the RBE still on / toward the field then
    truncated: bool = False
    rem_rbe: float = 0.0
    last_leak_tick: int | None = None  # the last life lost on OUR field (a forker on our field only)
    react_acts: int | None = None  # a line fork: the actions its reaction issued (``LinePolicy.react_acts``)


def read_side(ms: Any, side: int, gd: Any, *, start: int, death_tick: int | None = None) -> SideRead:
    """``value.features_at`` of ``side`` at the fork's end state ``ms``, with the bananas that expired since the fork
    point ``start`` (the fork's events)."""
    from bloonsim.match.events import EventKind

    exp = 0.0
    for e in ms.events.events:
        if e.tick >= start and e.player == side and e.kind is EventKind.COLLECTABLE_EXPIRED:
            exp += float(e.data.get("value", 0.0))
    return features_at(ms, int(side), gd, expired=exp, death_tick=death_tick)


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
    """``plan`` (a RushPlan) with every tick moved by ``d``."""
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
    """(offset from ``tick``, action) of ``plan``'s sends and its Bloon Boost, by offset."""
    from bloonsim.analysis._core import BLOON_BOOST
    from bloonsim.rush.lattice import bloon_boost_power
    from bloonsim.match.actions import ActivatePower, SendBloons

    out = [(int(t) - int(tick), SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow))
           for so, t in zip(plan.sends, plan.purchase_ticks)]
    if plan.boost_tick is not None:
        out.append((int(plan.boost_tick) - int(tick), ActivatePower(bloon_boost_power(state, me, gd) or BLOON_BOOST)))
    return sorted(out, key=lambda x: x[0])


__all__ = ["ForkPoolError", "KillFinder", "PlanOutcome", "SideRead", "VulnForker", "make_forker", "plan_actions",
           "plan_at_offset", "read_side", "shift_plan"]
