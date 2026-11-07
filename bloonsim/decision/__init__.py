"""The decision layer: a search player on top of the exact simulator.

See ``docs/decision/DESIGN.md`` for the architecture. Modules:

* :mod:`~bloonsim.decision.config`: tunables and presets (work budgets, margins, horizons);
* :mod:`~bloonsim.decision.opponent`: the opponent model (cash/income interval from observable facts);
* :mod:`~bloonsim.decision.belief`: the belief state: our view of the match as a simulatable ``MatchState``;
* :mod:`~bloonsim.decision.executor`: inline / persistent fork-pool execution of rollout jobs;
* :mod:`~bloonsim.decision.search`: candidate generation and fork-rollout evaluation (threats, fixes, kills);
* :mod:`~bloonsim.decision.player`: :class:`SearchPlayer`, the scripted plan plus the search overlays;

(The head-to-head arena and the line planner are archived: ``archive/eval_harness/``, 2026-11-07.)
(``rushes`` / ``burst`` / ``power_use`` moved to :mod:`bloonsim.rush` as ``lattice`` / ``burst`` / ``powers``, 2026-11-07.)
"""
