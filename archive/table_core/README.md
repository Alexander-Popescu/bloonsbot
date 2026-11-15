# The table core (archived 2026-11-14)

The decision method before the plan bot: at every decision a table of every possible line was forked and valued, and
the best line's first step was played. Its design is `DECISION_DESIGN_2026-11-13_TABLES.md` here.

Replaced by `bloonsim/decision_core/` `plan.py`, `player.py`, `react.py` (`docs/league/DECISION_DESIGN_2026-11-13.md`).

From `bloonsim/decision_core/`: `rules.py` (RuleCoreV2), `player.py` (TablesPlayer, here `tables_player.py`),
`value.py`, `options.py`, `line_policy.py`, `his_policy.py`, `his_sends.py`, `opening.py`, `interface.py`,
`record.py`, `runner.py`, `opening_lines.json`, `spike_points.json`.
From `bloonsim/lab/`: `defence.py`, `offence.py`, `scheduler.py`, `store.py`, `common.py`, `calibration_tables.py`,
and `answers.py` as it was (the answer enumeration; what the plan bot and the ladder tools still use of it stays in
`bloonsim/lab/answers.py`).
From `bloonsim/economy/`: `moves.py`. From `bloonsim/ui/`: `table.py` (the analysis table the overlay showed).
From `tools/`: `build_opening_lines.py`, `build_spike_points.py`.

Not collected, not imported, frozen.
