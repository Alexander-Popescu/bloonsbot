# tools/

One tool per job. Every Python tool runs with `PYTHONHASHSEED=0` (do not pass `-I`, which ignores `PYTHONHASHSEED`):

    PYTHONHASHSEED=0 python3 "<main checkout>/tools/venv_run.py" "<worktree root>" tools/<script>.py <args>

Below, `run X` stands for that line. **[game]** marks a tool that opens or attaches to the real game: it needs the
owner's go every time.

## Daily

| file | job | entry |
|---|---|---|
| `fast_eval.py` | fast parallel offline benchmark (36-game triage or 277-game full suite) computing `survival_win_score`, `push_deaths_vis`, `r15_total_money_6s`, and `p95_slowest_think_s` | `PYTHONHASHSEED=0 python tools/fast_eval.py --mode triage\|full --workers N` |
| `tune_params.py` | GP-UCB Bayesian optimizer over continuous `plan.Params` defaults | `PYTHONHASHSEED=0 python tools/tune_params.py --mode screen --trials 8 --confirm-top 2 --workers 36` |
| `venv_run.py` | runs a module or script with the main checkout's `.venv`, the worktree first on `sys.path` | see above |
| `build_core.py` | builds the C++ extensions `_ccore` and `_cfull` (`docs/BUILD.md`); once per new worktree | `run build_core.py` |
| `smoke.py` | the smoke check: import, map plans, one round-1 ladder seat, and live replay | `PYTHONHASHSEED=0 python tools/smoke.py` |
| `bg.py` | a run past 180 s: another tool started detached with a limit (at most 14 min), log in `game_data/bg/` | `run bg.py start NAME [--minutes M] -- <tool>.py <args>`; `wait NAME`; `stop NAME`; `list` |
| `plan_log.py` | a game's decision log in words: what the bot issued, the plan's next steps, what it weighed | `run plan_log.py <log.jsonl.gz> [--acts]` |
| `sim_late_probe.py` | the simulator against the pool records, both seats replayed: survive agreement per round band, lives lost per seat and round, leaks beside the record's lives steps, the field's bloons and weapons tick by tick | `run sim_late_probe.py --base <out.json>`; `--seats <out.json>`; `--match <id> [--events SLOT R0 R1 [Q] \| --watch SLOT T0 T1 STEP \| --acts T0 T1]` |
| `ladder.py` + `ladder_lib/` | the round ladder: games against the pro in the same seat, the table with the verdict, and plan search | `run ladder.py run --version worktree --round K --loadout own --procs 3`; `run ladder.py table\|same\|diff\|search\|...` (`--help`) |
| `watch.py` | a window that shows the bot playing one recorded pro seat as the ladder does (its field, round, cash, income, lives, the plan's next steps and what it weighs); space pauses, up/down speed, escape quits | `run watch.py --map <map> [--seat <match/side>] [--speed N]` |
| `scan.py` | every decision of a ladder folder or a version's league games that breaks a named check, with the lives it cost. It reads the archived table core's `tables/1` records: on the plan bot's logs it finds nothing until it is rewritten for `plan/1` records | `run scan.py --logs <ladder>/<version>/<loadout>/r<K>` |
| `league.py` | the league (the gate after a block of rounds; the coordinator runs it) | `run league.py ...` |
| `unused.py` | Python files no entry point imports | `run unused.py` |

## Data builders (from the recorded matches to the files the bot reads)

`build_dataset.py`, `build_positions.py`, `build_defence_curve.py`, `build_timing_tables.py`, `timing_tables.py`, `build_withdrawals.py`, `build_book_sim.py`,
`farm_timing_stats.py`, `live_rush_rows.py`, `extract_jet.py`, `extract_assets.py`, `decode_mask.py`,
`replay/crosscheck.py`. Each prints its usage with `--help`.

## Engine

| file | job |
|---|---|
| `diff_engines.py`, `diff_streams.py`, `sweep_towers.py` | the Python reference against the C++ full-tick engine |
| `conformance_report.py` | task types and UNKNOWN fallbacks the simulator reaches per tower |
| `bench_sim.py` + `bench/` | simulator benchmark (ticks/s, fork time) |

## Live

| file | job |
|---|---|
| `enact_bench.py` **[game]**, `transaction_bench.py` | the enactor on the real client; offline benches over recorded sessions |
| `record_frames.py` **[game]** | records the game window |
| `live_session_report.py`, `match_reading.py` | timing report of live sessions; one real match read and classified |
| `trace/` | the recorder dylib injected into the game: `build.py`, `gen_layout.py`, `launch_traced.py` **[game]**, `lldb_checks.py` **[game]**, `scan_strong_ties.py`, `recorder.cpp` |
