"""The labs of the status-table decision core (docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md §2).

The labs fork in the background against the root state and publish tables the core reads; this package holds their
row builders, plain data with no forking of their own:

* :mod:`bloonsim.lab.answers` (T3): the ANSWER table's rows, every priced defensive move we could make now
  (:class:`~bloonsim.lab.answers.AnswerSpec`, :func:`~bloonsim.lab.answers.enumerate_answers`), the helper that applies
  one at enact latency on a clone for the DefenceLab's forks (:func:`~bloonsim.lab.answers.apply_answer`), the board
  signature that lets answers with the same post-apply board share forks, and the first cut of the pro targeting priors
  (:data:`~bloonsim.lab.answers.TARGETING_PRIORS`).

Nothing here is called by the live bot yet (T6 DefenceLab, T7 core adapter).
"""
