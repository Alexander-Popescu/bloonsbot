# archive/

Retired features, moved here with `git mv` at their original relative paths (`archive/<feature>/<path>`), never
deleted. Nothing here is imported, packaged (`pyproject.toml` `packages.find.exclude`) or collected by pytest
(`norecursedirs`). One line per feature: what it was, the last commit it ran in, what would revive it.

- `dead_tables/`: `tools/fit_value.py` -> `bloonsim/decision/value_fit.json` (logistic value fit over pro positions;
  its reader `decision/plan/value.py` was deleted 2026-11-06) and `tools/eco_stream_stats.py` ->
  `bloonsim/decision/eco_stream.json` with its pin `tests/decision/test_eco_stream_stats.py` (the pro eco-stream
  window RBE stats behind `pro.json` `power_policy.eco_stream_max_rbe` = 620; the knob stays, only comments cite
  the table); last ran in bbeff39a; revive by moving the files back and pointing a live reader at the table.
