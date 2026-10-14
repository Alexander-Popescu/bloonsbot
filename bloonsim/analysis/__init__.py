"""The bot's analysis layer: questions answered by forking the exact simulator.

Modules:

* :mod:`bloonsim.analysis.sends`: send catalogue (cost, unlock, RBE, camo/regrow, eco, queue occupancy), dominant
  variants, exact purchase planning (cash, income ticks, 5-slot queue, latency) and affordable rushes.
* :mod:`bloonsim.analysis.coverage`: ``holds(state, side, rush) -> (held, lives_lost, first_leak_tick)`` on a
  whole-match fork; ``coverage_table`` over the affordable rushes on a fork pool, worst first.
* :mod:`bloonsim.analysis.weakness`: the same search against the opponent's board: cheapest lethal (or
  max-damage) rush within our cash/income horizon, with "send now" / "bank until t".
* :mod:`bloonsim.analysis.selective_pop`: normal targeting vs. leaving bloon type X alone, scored by who dies first.
* :mod:`bloonsim.analysis.eco`: exact cash/income projection (float32 payout ticks, send eco, farm/bank flows from
  a fork), ``max_cash_at`` under a reserve, and ``latest_safe_buy`` for a defence step.

Fork conventions (``bloonsim.analysis._core``): the whole ``MatchState`` is cloned (round start depends on both
fields); the attacker is kept alive and given cash; sends enter as real ``SendBloons`` through the queue and the
network delay; a private driver loop stops as soon as the answer is decided. Results are memoised by state digest
and batches run on a fork-start process pool (``match.parallel.run_what_ifs`` with ``mp_context="fork"``;
``BLOONSIM_ANALYSIS_WORKERS`` overrides the worker count). The engine, data and match packages are only read, never
modified or patched; the analysis uses their hooks: ``SideState.target_exclude_types``/``damage_exclude_types``
(selective popping), ``match.sends.quote(round=)``, ``snapshot.clone_state(drop_events=)`` /
``match.apply_fork_options``, ``snapshot.state_digest(events=False)`` (memo key) and
``engine.spawning.wave_remaining_ticks`` (boosted queue timing).
"""

from bloonsim.analysis._core import BatchStats, ForkJob, ForkResult, SendOrder, clear_caches, run_fork, run_jobs
from bloonsim.analysis.coverage import CoverageTable, HoldReport, coverage_table, holds
from bloonsim.analysis.eco import (EcoAction, EcoPlan, Inflow, Projection, SafeBuyReport, engine_inflows,
                                   latest_safe_buy, max_cash_at, payout_ticks, project, project_state)
from bloonsim.analysis.selective_pop import SelectivePopReport, should_avoid_popping
from bloonsim.analysis.sends import (Rush, RushOption, SendVariant, affordable_rushes, catalogue,
                                     catalogue_for_round, dominant_variants, plan_dispatch, queue_free,
                                     rush_option, sender_view)
from bloonsim.analysis.weakness import WeaknessReport, find_weakness, search_cheapest

__all__ = [
    "BatchStats", "ForkJob", "ForkResult", "SendOrder", "clear_caches", "run_fork", "run_jobs",
    "CoverageTable", "HoldReport", "coverage_table", "holds",
    "EcoAction", "EcoPlan", "Inflow", "Projection", "SafeBuyReport", "engine_inflows", "latest_safe_buy",
    "max_cash_at", "payout_ticks", "project", "project_state",
    "SelectivePopReport", "should_avoid_popping",
    "Rush", "RushOption", "SendVariant", "affordable_rushes", "catalogue", "catalogue_for_round",
    "dominant_variants", "plan_dispatch", "queue_free", "rush_option", "sender_view",
    "WeaknessReport", "find_weakness", "search_cheapest",
]
