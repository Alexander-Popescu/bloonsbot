# IDA audit: running the engine checks

The harness moves a Bash command to the background after 180 s, so every chunk must end well inside that. The
chunks below use pytest-xdist (`-n 6`, at most 6 processes) and each takes under 90 s. Prefix every line with
`python3 -I "/Users/alex/Documents/Programming Projects/bloonsBot/tools/venv_run.py" "<abs worktree>" -m pytest -q`
and put the chunk's files (relative to the worktree) and `-x -n 6` after it.

| chunk | files | tests | time (2026-11-25) |
|---|---|---|---|
| F1 | tests/fast/test_status_native.py | 28 | 84 s (serial) |
| F2 | tests/fast/test_tasks_native.py | 81 | 39 s |
| F3 | tests/fast/test_actions_native.py tests/fast/test_aircraft_launched.py tests/fast/test_aircraft_native.py tests/fast/test_collect_native.py | 76 | 48 s |
| F4 | tests/fast/test_core_diff.py tests/fast/test_diff_engines.py | 93 | 17 s |
| F5 | tests/fast/test_full_tick.py tests/fast/test_grid_incremental.py tests/fast/test_ice_native.py tests/fast/test_lazy_compaction.py | 71 | 17 s |
| F6 | tests/fast/test_modifiers_native.py tests/fast/test_move_native.py tests/fast/test_native_gating.py tests/fast/test_observation_native.py | 139 | 35 s |
| F7 | tests/fast/test_pool.py tests/fast/test_powers_native.py tests/fast/test_round_timer_list_native.py tests/fast/test_scan_cache.py | 80 | 39 s |
| F8 | tests/fast/test_shadow_fork.py tests/fast/test_speculate_live.py tests/fast/test_subtowers_native.py tests/fast/test_toolchain.py | 48 | 35 s |
| F9 | tests/fast/test_sweep_native.py | 25 | 1 s |
| C1 | tests/conformance/test_data_json_bloons.py tests/conformance/test_data_maps.py tests/conformance/test_data_powers.py tests/conformance/test_data_sends_rounds.py tests/conformance/test_data_towers.py tests/conformance/test_gamedata_meta.py tests/conformance/test_registries.py tests/conformance/test_rules.py | 789 | 4 s |
| C2 | tests/conformance/test_engine_bloons.py tests/conformance/test_engine_powers.py tests/conformance/test_engine_spawning.py tests/conformance/test_engine_special.py tests/conformance/test_engine_towers.py | 248 | 1 s |
| C3 | tests/conformance/test_match_economy.py tests/conformance/test_model_ticks.py tests/conformance/test_round_flow.py tests/conformance/test_scenario.py | 163 | 1 s |
| C4 | tests/conformance/test_determinism.py | 19 | 5 s |

Two tests fail on `rush-cost` as well (not engine behaviour): `tests/fast/test_loadout_by_map.py` (both tests:
`bloonsim.loadout.loadouts` has no `best_for_map`; left out of F5) and
`tests/conformance/test_registries.py::test_no_nondeterministic_imports` (`decision_core/player.py: import random`;
pass `--deselect tests/conformance/test_registries.py::test_no_nondeterministic_imports` to C1).
