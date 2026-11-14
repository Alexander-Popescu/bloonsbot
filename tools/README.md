# tools/

Every Python tool runs through the venv runner from any checkout or worktree:

    python3 -I "<main checkout>/tools/venv_run.py" "<worktree root>" tools/<script>.py <args>

Below, `run X <args>` stands for that line. **[game]** marks a tool that opens or attaches to the real game: it
needs the owner's go every time. Retired tools are under `archive/` (see `archive/README.md`).

## tools/

| file | what it does | entry |
|---|---|---|
| `venv_run.py` | Runs a module or script with the main checkout's `.venv` packages, the worktree first on `sys.path` and as cwd | `python3 -I tools/venv_run.py <worktree> -m pytest -q tests/...` / `... <worktree> tools/X.py` |
| `build_core.py` | Builds the C++ extensions `_ccore` and `_cfull` (toolchain pin, FMA scan, ABI check; `docs/BUILD.md`) | `run build_core.py [--only ccore\|full] [--debug] [--check-only]` |
| `analysis_table.py` | Renders the board-analysis table from a decision log (one row per DecisionRecord, no simulation) | `run analysis_table.py LOG [--format md\|text\|json] [--last N]` |
| `bench_sim.py` | Simulator benchmark: ticks/s per round, phase timers, clone / fork time, cProfile; `suite` / `training` use `tools/bench/` | `run bench_sim.py match\|dense\|suite\|training [--map M] [--core py\|cpp]` |
| `build_dataset.py` | Builds, grows, checks and validates the real-match dataset from recorded traces | `run build_dataset.py [--ingest X.btrace] [--check] [--v6]` |
| `build_defence_curve.py` | Builds `bloonsim/search/defence_curve.json` (the pro winners' standing defence per round) from positions_v6 | `run build_defence_curve.py [--positions DIR] [--out PATH]` |
| `build_positions.py` | Builds the state-keyed positions dataset v6 (pro replays), optional calibration fit and test fixtures | `run build_positions.py [--dataset DIR] [--workers 8] [--fixture PATH]` |
| `ci_local.py` | Local CI: the fast test gate with an all-skip guard, golden gate, or the engine-diff streams | `run ci_local.py [--golden-gate auto] [--streams fast\|slow] [-- pytest args]` |
| `conformance_report.py` | Per tower x purchase sequence: unimplemented task types and UNKNOWN fallbacks the simulator reaches | `run conformance_report.py [--dynamic] [--towers A,B]` |
| `d9_positions.py` | Human positions test set from recorded traces, labelled by the batch forker, with an agreement report | `run d9_positions.py run [--traces ...]` |
| `decode_mask.py` | Decodes the game's map `.mask` files and reproduces the tower-placement mask test (stdlib only) | `python3 -I tools/decode_mask.py export\|info <map> <side>\|check <map> <side> <tower> <x> <y>` |
| `diff_engines.py` | Python reference vs C++ full-tick engine on the same inputs; prints the first divergent tick / entity / field | `run diff_engines.py --zoo NAME [--ticks N] [--strict]` |
| `diff_streams.py` | Bot-shaped action streams recorded on Python, replayed on C++; digests must match on every sampled tick | `run diff_streams.py --preset fast\|slow` |
| `enact_bench.py` | **[game]** Enactment bench: one scripted action per kind on the real client, each verified by memory; offline `tx\|replay\|belief` modes delegate to `transaction_bench.py` | `python3 -I tools/venv_run.py <worktree> -m tools.enact_bench --armed --session-dir DIR` |
| `extract_assets.py` | Extracts the game's art into PNGs plus a manifest (`docs/simulator/assets.md`) | `run extract_assets.py [extract\|debug <maps>\|jpng <in> <out>]` |
| `extract_jet.py` | Decrypts the ZipCrypto `data.jet` archive with the runtime password into a directory | `python3 -I tools/extract_jet.py <data.jet> <password> <outdir> [prefix ...]` |
| `farm_timing_stats.py` | Pro farm timing per round (farms, tier sums, purchase timing) behind `economy/farm_curve.json` | `run farm_timing_stats.py [--dataset DIR] [--out FILE]` |
| `ladder.py` | The round ladder's command line, a dispatcher to `ladder_lib/` (`docs/league/ROUND_LADDER.md`): round-capped survival games, the reference run with both seats as recorded, the round table with the whole-position verdict, openings table and fail files, `diff` between tables, the per-round search | `run ladder.py one\|run\|ref\|table\|diff\|search [args]` (`--help` after a subcommand) |
| `ladder.py psource` (`ladder_lib/precord.py`) | P from the record (`P_SOURCE "record"`; cash rules `bloonsim/replay/ledger.py`): both P sources over stored games or the pool's seats; one seat's cash move event by event; the audit of every seat-round's move against the next sample; the inferred bank withdrawals against the bank rule; Salted Wounds' leak lags; records for a fallback path | `run ladder.py psource --round K [--version V] [--pool [--seats M/s ...]] [--detail M/s] [--audit [--brief]] [--banks] [--which all\|league\|p-only] [--leaks] [--find bank\|ended\|modified\|aimed]` |
| `live_rush_rows.py` | Rush rows of the live arena sessions in the `opponent.fit.rush_rows` shape -> `opponent/live_rush_rows.json` | `run live_rush_rows.py [--sessions DIR ...] [--out PATH] \| --replay` |
| `live_session_report.py` | Timing report of live sessions (account-safety timing, what to log for a flag) | `run live_session_report.py <summary.json\|log dir> [--md out.md]` |
| `match_reading.py` | Reads one real match: the loss replayed in the sim and classified perception / actuation / verdict / strategy | `run match_reading.py --session DIR [--trace F] [--md out.md]` |
| `placement_loadout_audit.py` | Audit of the simulator's tower-type check on placement against the recorded pro placements (placements outside the seat's listed towers, the Monkey / Robo Farmer facts, how many the check refuses) | `run placement_loadout_audit.py [--dataset real_matches_v8] [--list N]` |
| `pro_holdout.py` | Held-out validation of the pro defaults (checks 1 and 3 of `docs/data/PRO_DATA_TO_DEFAULTS.md` §6) | `run pro_holdout.py [--dataset DIR] [--pro-rooms W]` |
| `pro_positions.py` | Pro positions yardstick over real pro matches (`bloonsim.trace.propos`) | `run pro_positions.py build\|... [--dataset DIR]` |
| `profile_game.py` | Where the wall time of one league game of the table core goes: the game in process under cProfile, wall split into buckets, repeated-fork counts (nothing in the bot, labs or engine changed) | `run profile_game.py --fixture DUEKMRR/1~s [--max-ticks N] [--max-wall-s S] [--out DIR] [--tier fast]` |
| `proof.py` | The W9 proof reports over positions_v6 (calibration, win curve, ...; markdown + json under `<dataset>/reports/`) | `run proof.py <report> [--workers 8] [--limit N]` |
| `prune_gate.py` | The prune's behaviour gate: re-decides the recorded live sessions' search ticks at a fixed fork budget; `compare` diffs two labels (exit 1 on any difference) | `run prune_gate.py run --label L` / `run prune_gate.py compare A B` |
| `record_frames.py` | **[game]** Records the game window to disk with timestamps; read-only, sends no input | `run record_frames.py ...` |
| `replay_session.py` | Re-decides a live session's positions with the current root and diffs against the recorded choice (the pruning behaviour gate) | `run replay_session.py <session dir> <tick> [...] [--forks N] [--out X.jsonl]` |
| `scan.py` | The scanner (plan §5.0 item 1): every decision of a version's league games, or of a ladder folder, that breaks a named check (`bloonsim/league/scan.py`), with the lives it cost; ranked and per-game tables | `run scan.py --version V [--fixture M/S] [--compare V2] [--around TICK]` / `run scan.py --logs <ladder>/<version>/<loadout>/r<K> [--max-round K]` |
| `sweep_towers.py` | All-tower exactness sweep of `_cfull` vs the Python reference (compile verdict, diff per upgrade sequence) | `run sweep_towers.py ...` |
| `timing_tables.py` | Pro timing tables for the human-timing layer -> `rush/human_timing.json` | `run timing_tables.py [--dataset DIR] [--out FILE]` |
| `track_power_audit.py` | Audit of the track-power placement rule against the recorded pro placements (PATH pixels per map side; each recorded placed power accepted by the rule before / after the path-line fix) | `run track_power_audit.py [--dataset real_matches_v8] [--verbose] [--match ID]` |
| `transaction_bench.py` | Offline W2 / W8 benches over recorded live sessions: recorded enactor, the Runner's scheduler, belief vs trace | `run transaction_bench.py acts\|replay\|belief [--sessions ...]` |

## tools/bench/ (imported by `bench_sim.py`)

| file | what it does | entry |
|---|---|---|
| `__init__.py` | Package doc of the training-shaped benchmark suite | import |
| `snapshots.py` | Cached meta-vs-meta snapshot states under `scratch/bench_cache/` | import |
| `training.py` | The measurements (ticks/s per engine and phase, clone, fork rollouts, rushes, dense / zoo / idle fields) | import |
| `report.py` | Benchmark rows -> markdown tables | import |

## tools/replay/

| file | what it does | entry |
|---|---|---|
| `crosscheck.py` | Cross-checks captured Battles TV replay files against the dataset records of the same matches | `run replay/crosscheck.py [DUMP ...] [--dumps-dir DIR] [--dataset DIR]` |

## tools/trace/ (the trace recorder dylib injected into the game)

| file | what it does | entry |
|---|---|---|
| `build.py` | Builds the x86_64 recorder dylib (Rosetta game process); `--regen` re-runs `gen_layout.py` first | `run trace/build.py [--regen] [--trace-dir DIR]` |
| `gen_layout.py` | Statically verifies every hook address / field offset against the 6.24 binary and writes `btdb_layout.h` / `.json` | `run trace/gen_layout.py [--check-only]` |
| `launch_traced.py` | **[game]** Launches the game with the recorder injected (`DYLD_INSERT_LIBRARIES`); never modifies the app | `python3 tools/trace/launch_traced.py [--every N] [--dir DIR] [--ring NAME\|off]` |
| `lldb_checks.py` | **[game]** Dynamic engine checks with the lldb Python API (read-only breakpoints) | `python3 tools/trace/lldb_checks.py --wait\|--pid P [--checks ...] \| --list` |
| `scan_strong_ties.py` | Strong-mode target scan over real traces (read-only audit) | `run trace/scan_strong_ties.py [TRACE ...]` |
| `recorder.cpp` | The recorder dylib source: per-tick engine state to binary traces, the `/btdb_*` shared-memory segments, the input ring | built by `trace/build.py` |
| `ui_walk.h` | Header-only UI widget-tree walker and `/btdb_ui` segment writer shared by the recorder and its bench | included by `recorder.cpp` |
| `btdb_layout.h` | GENERATED offsets / hook slots for `recorder.cpp` (do not edit) | written by `gen_layout.py` |
| `btdb_layout.json` | GENERATED layout for the Python readers (binary UUID, calls, offsets) | written by `gen_layout.py` |
| `tests/ui_walk_bench.cpp` | Offline bench / layout test of `ui_walk.h` | built by its test |
