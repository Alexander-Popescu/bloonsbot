# archive/

Retired features, moved here with `git mv` at their original relative paths (`archive/<feature>/<path>`), never
deleted. Nothing here is imported, packaged (`pyproject.toml` `packages.find.exclude`) or collected by pytest
(`norecursedirs`). One line per feature: what it was, the last commit it ran in, what would revive it.

- `dead_tables/`: `tools/fit_value.py` -> `bloonsim/decision/value_fit.json` (logistic value fit over pro positions;
  its reader `decision/plan/value.py` was deleted 2026-11-06) and `tools/eco_stream_stats.py` ->
  `bloonsim/decision/eco_stream.json` with its pin `tests/decision/test_eco_stream_stats.py` (the pro eco-stream
  window RBE stats behind `pro.json` `power_policy.eco_stream_max_rbe` = 620; the knob stays, only comments cite
  the table); last ran in bbeff39a; revive by moving the files back and pointing a live reader at the table.
- `learned_value/`: `bloonsim/search/value_model.{py,json,pkl}`, `tools/build_value_rows.py`, `tools/train_value.py`:
  GBM value V=P(win) on positions_v6 + live sessions, AUC 0.69; rc-build 33fa5588 (never merged: the paired test
  went 2-2 against main's 4-0); revive by restoring search/value.py from that branch.
- `docs/simulator/PERFORMANCE.md`: the 292 KB C++ port and benchmark log (2026-10-13..10-23: what is native, every
  wave's numbers, bridge, CI diffs, toolchain pin); last current in bbeff39a; its build / exactness / pin / fork-cost
  essentials live on in `docs/BUILD.md`; code comments citing "PERFORMANCE.md §N" refer to this file; revive by moving
  it back when a new engine performance wave needs its history.
