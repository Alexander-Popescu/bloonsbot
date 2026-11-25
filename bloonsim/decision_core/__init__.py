"""The decision core (``docs/league/DECISION_DESIGN_2026-11-13.md``): the bot plays its map's plan and leaves it
only on a trigger.

* :mod:`~bloonsim.decision_core.plan`: the plan's format, loader and the step functions (done, action, cost, words);
  the plans are ``plans/<map>.json``, written by the optimiser.
* :mod:`~bloonsim.decision_core.react`: forks of the real position, the answers, the cheapest that holds, the sends
  a player can pay, the guaranteed kill.
* :mod:`~bloonsim.decision_core.player`: :class:`~.player.PlanPlayer` (headless and live) and its two lists for the
  overlay; the plan tokens of the live loop's guard.
* :mod:`~bloonsim.decision_core.danger`: the danger trigger and a bloon's RBE.

Named ``decision_core`` because ``bloonsim/core.py`` is the engine's core selection.
"""
