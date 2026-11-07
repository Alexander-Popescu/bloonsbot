"""The decision core over the status tables (``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.6, T7). Named
``decision_core`` because ``bloonsim/core.py`` is the engine's core selection (Python / C++), which a
``bloonsim/core/`` package would shadow.

* :mod:`~bloonsim.decision_core.interface`: :class:`~.interface.Decision` (the row keys chosen per table, kind, rule,
  actions, cost, sells, reason, P1 / P3 / P2 readings, flags, the table versions read; ``transaction(obs)`` =
  ``live.transaction.build``), :class:`~.interface.CoreContext` and the :class:`~.interface.DecisionCore` protocol
  ``decide(tables, *, eco, belief, obs, state, me, tick, ctx) -> Decision | None``.
* :mod:`~bloonsim.decision_core.rules`: :class:`~.rules.RuleCore`, today's root rules ported onto the tables (P1 by the
  hold row and the ANSWER table, P3 by the RUSH table with the boosted forced-spend rule, P2 by the economy moves'
  ``eco_value``), its approximations listed in the module docstring.
* :mod:`~bloonsim.decision_core.runner`: :class:`~.runner.LabRunner`, the store, scheduler, both labs and the economy
  enumeration behind one ``on_state`` / ``run_until_idle`` / ``stats``.
* :mod:`~bloonsim.decision_core.record`: the ``tables/1`` decision record (the decision with the top rows of every
  table it read), through the decision log's sinks.

Nothing in the live bot calls it yet (T9 swaps the live loop); ``tools/replay_session.py --core tables`` runs it on a
recorded session.
"""
