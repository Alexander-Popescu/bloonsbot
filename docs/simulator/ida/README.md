# IDA audit: running the engine checks

The harness moves a Bash command to the background after 180 s, so every chunk must end well inside that. The
four chunks below use pytest-xdist (`-n 6`, at most 6 processes) and each takes about 45-65 s. Prefix every line with
`PYTHONHASHSEED=0 python3 "/Users/alex/Documents/Programming Projects/bloonsBot/tools/venv_run.py" "<abs worktree>" -m pytest -q`
and put the chunk's files (relative to the worktree) and `-x -n 6` after it.

| chunk | files |
|---|---|
| A | tests/fast/test_status_native.py tests/fast/test_tasks_native.py tests/fast/test_core_diff.py tests/fast/test_diff_engines.py |
| B | tests/fast/test_actions_native.py tests/fast/test_aircraft_launched.py tests/fast/test_aircraft_native.py tests/fast/test_collect_native.py tests/fast/test_full_tick.py tests/fast/test_grid_incremental.py tests/fast/test_ice_native.py tests/fast/test_lazy_compaction.py |
| C | tests/fast/test_modifiers_native.py tests/fast/test_move_native.py tests/fast/test_native_gating.py tests/fast/test_observation_native.py tests/fast/test_pool.py tests/fast/test_powers_native.py tests/fast/test_round_timer_list_native.py tests/fast/test_scan_cache.py tests/fast/test_limited_native.py |
| D | tests/fast/test_shadow_fork.py tests/fast/test_speculate_live.py tests/fast/test_subtowers_native.py tests/fast/test_toolchain.py tests/fast/test_sweep_native.py tests/conformance |

Together they are every file of `tests/fast` and `tests/conformance`. A new test file goes into the chunk with the
shortest time.
