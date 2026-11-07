"""The former decision layer: empty since 2026-11-07 (prune B5b); the coordinator deletes the package.

Every module moved to the package that owns it (pure moves, the same bytes for every data file):

* ``bounds.py`` + ``bounds.json`` -> :mod:`bloonsim.opponent.cash_model` + ``opponent/bounds.json``;
* ``belief.py`` -> :mod:`bloonsim.opponent.interval_belief` (``OpponentBelief``, ``build_belief``, the B4a gateways);
* ``noise.py`` -> :mod:`bloonsim.opponent.belief_noise`;
* ``sendinfer.py`` -> :mod:`bloonsim.opponent.sendinfer`;
* ``humanreact.py`` + ``human_reactions.json`` + ``human_responses.json`` -> :mod:`bloonsim.opponent.humanreact` + json;
* ``counters.py`` + ``counters/`` -> :mod:`bloonsim.opponent.counters` + ``opponent/counters/``;
* ``features.py`` -> :mod:`bloonsim.fork.features`;
* ``profiles.py`` -> :mod:`bloonsim.rush.profiles` (the table stays ``rush/rush_profile.json``);
* ``positions.py`` -> :mod:`bloonsim.trace.position_records`;
* ``prolines.py`` -> :mod:`bloonsim.loadout.prolines`;
* ``search.py`` (``DefenceCandidate``, ``FixReport``, the fix-search penalties) -> :mod:`bloonsim.search.moves`;
* ``reactions.py`` (a re-export shim) -> removed: :mod:`bloonsim.opponent.instant`, :mod:`bloonsim.maps_ai.placement`,
  :mod:`bloonsim.economy.sells`.

Earlier waves (2026-11-07): the fork engine to :mod:`bloonsim.fork`; ``rushes`` / ``burst`` / ``power_use`` to
:mod:`bloonsim.rush`; ``econ`` / ``income_curve`` / ``checkpoints`` / ``opponent`` to :mod:`bloonsim.economy`;
``reactions`` to :mod:`bloonsim.opponent.instant`; ``loadouts`` / ``lines`` / ``targeting`` / ``plans`` to
:mod:`bloonsim.loadout`; ``behaviour`` / ``behaviours`` / ``config`` / ``nets`` / ``forkprior`` / ``options`` /
``optype`` / ``optype_hooks`` to :mod:`bloonsim.behaviour`; ``declog`` to :mod:`bloonsim.live.declog`; the arena and the
line planner to ``archive/eval_harness/``.
"""
