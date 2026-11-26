# tools/

One tool per job. Every Python tool runs through the venv runner from any checkout or worktree:

    python3 -I "<main checkout>/tools/venv_run.py" "<worktree root>" tools/<script>.py <args>

Below, `run X` stands for that line. **[game]** marks a tool that opens or attaches to the real game: it needs the
owner's go every time. One-off probes, checks, audits, proofs and log printers are in `archive/tools_2026-11-14/`.

## Daily

| file | job | entry |
|---|---|---|
| `venv_run.py` | runs a module or script with the main checkout's `.venv`, the worktree first on `sys.path` | see above |
| `build_core.py` | builds the C++ extensions `_ccore` and `_cfull` (`docs/BUILD.md`); once per new worktree | `run build_core.py` |
| `smoke.py` | the smoke check: import, one round-1 ladder seat, the live loop's replay with the overlay's two lists printed (5 s; a decision error in the replay fails it) | `run smoke.py [--full]` |
| `bg.py` | a run past 180 s: another tool started detached with a limit (at most 14 min), log in `game_data/bg/` (`docs/README.md`, Long runs) | `run bg.py start NAME [--minutes M] -- <tool>.py <args>`; `wait NAME`; `stop NAME`; `list` |
| `plan_log.py` | a game's decision log in words: what the bot issued, the plan's next steps, what it weighed | `run plan_log.py <log.jsonl.gz> [--acts]` |
| `sim_late_probe.py` | the simulator against the pool records, both seats replayed: survive agreement per round band, lives lost per seat and round, leaks beside the record's lives steps, the field's bloons and weapons tick by tick | `run sim_late_probe.py --base <out.json>`; `--seats <out.json>`; `--match <id> [--events SLOT R0 R1 [Q] \| --watch SLOT T0 T1 STEP \| --acts T0 T1]` |
| `ladder.py` + `ladder_lib/` | the round ladder: games against the pro in the same seat, the table with the verdict, the search (`docs/league/ROUND_LADDER.md`, `SEARCH_V2.md`) | `run ladder.py run --version worktree --round K --loadout own --procs 3`; `run ladder.py table\|same\|diff\|search\|...` (`--help`) |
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
