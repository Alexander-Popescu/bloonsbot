"""The decision core over the status tables (``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.6, T7; the player, T9).
Named ``decision_core`` because ``bloonsim/core.py`` is the engine's core selection (Python / C++), which a
``bloonsim/core/`` package would shadow.

* :mod:`~bloonsim.decision_core.interface`: :class:`~.interface.Decision` (the row keys chosen per table, kind, rule,
  actions, cost, sells, reason, P1 / P3 / P2 readings, flags, the table versions read; ``transaction(obs)`` =
  ``live.transaction.build``), :class:`~.interface.CoreContext` and the :class:`~.interface.DecisionCore` protocol
  ``decide(tables, *, eco, belief, obs, state, me, tick, ctx) -> Decision | None``.
* :mod:`~bloonsim.decision_core.rules`: :class:`~.rules.RuleCoreV2` (``LIVE_CORE``, the player's core: the owner's
  rules R0-R10, opening / survival / no sells outside the emergency / guaranteed kills / boost only under R7 /
  anti-churn) and :class:`~.rules.RuleCoreV1` (alias ``RuleCore``, kept for comparison), today's root rules ported
  onto the tables (P1 by the hold row and the ANSWER table, P3 by the RUSH table with the boosted forced-spend rule, P2 by the economy
  moves' ``eco_value``), its approximations listed in the module docstring.
* :mod:`~bloonsim.decision_core.value` (the evaluation: forward wealth, lives, the margin, the win probability),
  :mod:`~bloonsim.decision_core.options` (the options generated from the position) and
  :mod:`~bloonsim.decision_core.line_policy` (the continuation in a line's fork): M1 of the decision design, RuleCoreV2's
  line block L.
* :mod:`~bloonsim.decision_core.opening`: the spike spots, and the pre-M1 opening (R0): Red Hot Spikes near the end of
  the track at a random round-1 tick, then the pro line's first purchases for the map and loadout.
* :mod:`~bloonsim.decision_core.runner`: :class:`~.runner.LabRunner`, the store, scheduler, both labs and the economy
  enumeration behind one ``on_state`` / ``stats``. Offline (``incremental=False``) every state re-bases both labs and
  ``run_until_idle`` waits for them; in incremental mode (the player) ``on_state`` publishes the ECO pair and the
  economy moves and only queues a lab's re-base when its inputs changed, which the labs' thread (``start``) or
  ``step(budget_s)`` applies.
* :mod:`~bloonsim.decision_core.player`: :class:`~.player.TablesPlayer`, the ``RootPlayer`` protocol (a subclass:
  belief, bananas, decision period / events, refused spots, ability block and the harness issue inherited) deciding
  with RuleCoreV2 over a LabRunner; a decision is held back while the hold row is missing, older than 600 ticks (unless
  our lives are falling) or older than our last action; every decision writes a ``tables/1`` record.
* :mod:`~bloonsim.decision_core.record`: the ``tables/1`` decision record (the decision with the top rows of every
  table it read), through the decision log's sinks; ``tools/tables_log.py`` summarises a log.

**The two modes** (the search stack stays: the live bot's default is the table core, ``--core search`` the search
core; headless ``--p0`` stays ``scripted``):

* *headless*: ``python -m bloonsim --p0 tables [--workers N] [--lab-budget-s 1.0] [--record-tables PATH]``: the labs
  run inside each decision for at most the budget (in process with ``--workers 0``, else on an N-worker pool), so the
  tables advance with the match clock and a game finishes;
* *live*: ``python -m bloonsim.live.run live|practice|arena`` (the default ``--core tables``; ``replay`` for a
  trace): ``live.loop.make_search_player(core="tables")`` builds the player with a lab pool on every core (``workers="all"``,
  owner answer Q4, no core reserve) and the labs' background thread; the decision reads whatever rows are current and
  hands its transaction to the loop's Runner.

``tools/replay_session.py`` (default ``--core tables``) runs :data:`LIVE_CORE` offline on a recorded session.
"""

from bloonsim.decision_core.rules import LIVE_CORE

__all__ = ["LIVE_CORE"]
