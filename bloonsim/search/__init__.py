"""The search package: candidates -> evaluate -> root, one decision per call (used by live transaction/decision types).

Modules: ``candidates`` (generators, BOSS economy schedules, pruning), ``moves`` (the board helpers: spots, prices,
units, compounds, the position signature), ``horizon`` (H, the timing knobs), ``evaluate`` (branches, forks,
verdicts), ``calibration`` (fork -> real-leak lookup), ``value`` (V, the side reads), ``root`` (P1 / P3 / P2 choice,
invariants, the plan tokens of the enactor guard), ``record`` (the ``search/1`` log row), ``forker`` (the fork
drivers), ``opponent_api`` (the W3 opponent package), ``player`` (the live loop's / harness's player).
"""
