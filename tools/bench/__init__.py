"""Training-shaped benchmark suite for the simulator (tools/bench_sim.py ``suite`` / ``training``).  [perf]

* :mod:`tools.bench.snapshots`: meta-vs-meta snapshot states (state + both scripted players) cached as pickles under
  ``scratch/bench_cache/``, keyed by GameData fingerprint, strategy (+ opening book) hash, map, seed and round.
* :mod:`tools.bench.training`: the measurements (ticks/s per engine and phase, clone, fork rollouts, rushes, the
  dense / zoo / idle fields), returned as plain dict rows.
* :mod:`tools.bench.report`: rows -> markdown tables.

See archive/docs/simulator/PERFORMANCE.md section 10.
"""
