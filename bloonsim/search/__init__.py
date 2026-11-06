"""The search (PLAN §3C-E, docs/SPEC.md §2.3-§2.5): candidates -> evaluate -> root, one decision per call.

Modules: ``candidates`` (generators, BOSS economy schedules, pruning), ``evaluate`` (branches, forks, verdicts),
``calibration`` (fork -> real-leak lookup), ``value`` (V), ``root`` (P1 / P3 / P2 choice, invariants), ``record``
(the ``search/1`` log row), ``forker`` (the fork drivers), ``opponent_api`` (the W3 package or its stubs).
"""
