"""The fork engine: every "what happens if" the bot asks of the simulator runs here.

A fork is a copy of a position (the belief, or a replayed match state) stepped forward natively with a scripted
plan on one side and a reaction model on the other; its record is a pure function of (position, job), so the
executor only changes the wall time.

* :mod:`~bloonsim.fork.pool`: the executors. :class:`ForkPool` (persistent spawn workers, resident beliefs and
  forker recipes, two lanes: core jobs before lab jobs, ``reserve_core_workers``), :class:`InProcessExecutor`, :func:`executor_for` / :func:`shared_pool` /
  :func:`resolve_executor`, the job types :class:`ForkJob` / :class:`ForkBatch`, :func:`run_job`,
  :class:`PoolStats`, :class:`ForkPoolError`.
* :mod:`~bloonsim.fork.killfinder`: :class:`KillFinder`, the forker on the opponent's field (does our rush kill him,
  whatever he does).
* :mod:`~bloonsim.fork.vulnfinder`: :class:`VulnForker`, the forker on our field (does his rush kill us, and does
  our reaction hold it); ``run_plan`` / ``plan_job`` (the search's ``"plan"`` fork), the field scan, the ability
  sell-rebuy cycle.
* :mod:`~bloonsim.fork.forker`: the search's view of the forkers: the outcome type :class:`PlanOutcome` with
  :func:`read_side`, :func:`make_forker`, :func:`shift_plan` / :func:`plan_at_offset`, :func:`plan_actions`.
* :mod:`~bloonsim.fork.inline`: :class:`InlineExecutor`, the rollout executor of ``decision.checkpoints``.

The names below resolve lazily (``bloonsim.fork.KillFinder`` imports ``fork.killfinder`` on first use), so importing
the package costs nothing and never changes when the finders' imports run.
"""

from __future__ import annotations

import importlib
from typing import Any

_NAMES = {
    "ForkBatch": "pool", "ForkJob": "pool", "ForkPool": "pool", "ForkPoolError": "pool",
    "InProcessExecutor": "pool", "PoolStats": "pool", "executor_for": "pool", "resolve_executor": "pool",
    "run_job": "pool", "shared_pool": "pool",
    "KillFinder": "killfinder",
    "VulnForker": "vulnfinder",
    "PlanOutcome": "forker", "make_forker": "forker", "plan_actions": "forker", "plan_at_offset": "forker",
    "read_side": "forker", "shift_plan": "forker",
    "InlineExecutor": "inline",
}

__all__ = sorted(_NAMES)


def __getattr__(name: str) -> Any:
    mod = _NAMES.get(name)
    if mod is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(f"{__name__}.{mod}"), name)
