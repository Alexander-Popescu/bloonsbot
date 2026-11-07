# Archive

Unused features, moved here with their tests (relative paths kept), never deleted. Nothing under `archive/` is
imported, collected by pytest (`norecursedirs` in `pyproject.toml`) or packaged (`packages.find` includes `bloonsim*`
only). To revive a feature, `git mv` its files back to the path after `archive/<feature>/` and follow its line.

## orphans (archived from bbeff39a: unreachable from `bloonsim/live/run.py`, `bloonsim/__main__.py`, `tools/proof.py`, `tools/replay_session.py`, `tools/build_*.py`)

- `bloonsim/decision/actions.py` + `tests/decision/test_actions.py`, the actions half of `tests/decision/test_boost_exit.py`, the fix-need stub of `tests/decision/test_react_cash.py`: the old player's action objects (`SendPlanAction`, `KillOrder`, `FixNeed`, `Actuation`) of the deleted `SearchPlayer`; last ran at bbeff39a; revive only with a player that issues multi-step orders through them.
- `bloonsim/decision/champions.py` + `champions.json` + the registry half of `tests/decision/test_optype_hooks.py`: the champion registry (behaviour hashes per registered champion id); nothing stamps it any more; last ran at bbeff39a; revive when evaluation registers champions again.
- `bloonsim/live/gate.py` + the gate tests split out of `tests/live/test_memobs_trace.py`, `test_hooks.py`, `test_netcash.py`, `test_gate_fixes.py`, `test_state.py`: the equality gate (importer state vs the spectator replay of a recorded trace, `run_gate`, `compare_observations`); last ran at bbeff39a; revive to re-check the importer against recorded traces after an importer change.
- `bloonsim/live/lobby.py` + `tests/live/test_lobby.py` + `tests/live/fixtures/lobby_happy|lobby_disconnect|lobby_table.json`, `tools/take_lobby_shots.py` + `tests/tools/test_take_lobby_shots.py`: the screenshot-click-map lobby state machine and its reference-shot tool; the live run navigates with `bloonsim/live/practice.py` (extracted from `take_lobby_shots.py`) instead; last ran at bbeff39a; revive only if the lobby must be driven from screenshots again.
- `bloonsim/analysis/selective_pop.py` + `tests/analysis/test_analysis_selective_pop.py` (from `test_analysis_weakness.py`): normal targeting vs leaving a bloon type alone, scored by who dies first; last ran at bbeff39a; revive (and re-export from `bloonsim/analysis/__init__.py`) for a selective-popping decision.
- `tools/kill_truth.py` + `tests/decision/test_kill_truth.py`: the per-session kill-order re-fork report, superseded by `tools/proof.py kill-truth`; its `plan_from_dict` / `best_plan_at` live on in `tests/decision/_kill_plans.py`; last ran at bbeff39a; revive for a single-session kill-order replay with the defender's recorded inputs.
