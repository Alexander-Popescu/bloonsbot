# Repository map

`PLAN.md` holds the goals and doctrine (§2); `PLAN_2026-11-12_LEAGUE.md` is the one work plan; `/CLAUDE.md` holds
the rules of work; `league/OPEN_ISSUES.md` is the one issues list; `REFACTOR_2026-11-14.md` is the refactor to "one
way for each thing" and its state. Everything else under `docs/` is a fact sheet derived from the game binary, the
game data or recorded play. Finished plans, reports and notes are under `archive/docs/`.

Tests: `tools/smoke.py` (20 s), and when an engine file changed `tests/conformance` and `tests/fast` (`tests/verify`,
`tests/helpers`, `tests/fixtures` serve them). Every other suite named in the table below is under
`archive/tests_2026-11-14/`. The decision core is `decision_core/` + `lab/`; it is measured on the round ladder
(`tools/ladder.py run`, `table`).

Kept as archive, never deleted, moved or pruned (the owner, 2026-11-14): the old worktrees under `wt/`, the old
branches, and the ladder result folders under `game_data/league/ladder/`.

## `bloonsim/` packages

| Package | Purpose | Main modules / entry point | Tests |
|---|---|---|---|
| `engine/` | One map side's world (bloons, towers, projectiles, effects) and the per-tick phases (Python reference) | `state.py`, `phases.py`, `towers.py`, `weapons.py` | `tests/units`, `tests/ws1`-`ws9`, `tests/re_*`, `tests/powers` |
| `match/` | Two players, two sides: economy, sends, powers, the Match API, observations, snapshots, runners | `match.py`, `runner.py`, `observation.py`, `scenario.py`, `forks.py` | `tests/match` |
| `data/` | Read-only game data from `game_data/Assets/JSON` | `gamedata.py` | `tests/ws1`, `tests/units` |
| `cpp/` | C++ sources of `_ccore` (hot loops) and `_cfull` (full-tick engine) | `ccore.cpp`, `full/`; built by `tools/build_core.py` | `tests/fast`, `tests/conformance` |
| `fast/` | Python side of the `_cfull` engine: state packing, drive, rollouts | `bridge.py`, `drive.py`, `rollout.py` | `tests/fast` |
| `fork/` | The fork engine: every "what happens if" the bot asks of the simulator | `pool.py` (ForkPool), `vulnfinder.py`, `killfinder.py`, `forker.py`, `inline.py` | `tests/fork` |
| `search/` | The decision: candidates -> evaluate -> root, one decision per call | `root.py` (`decide`), `candidates.py`, `evaluate.py`, `moves.py`, `player.py` | `tests/search` |
| `lab/` | Status-table decision core (Job 2): answer enumeration, table store, scheduler | `answers.py` | `tests/lab` |
| `opponent/` | Opponent model: defender types, online belief, the interval cash belief, send model, instant reaction policy | `types.py`, `belief.py`, `interval_belief.py`, `cash_model.py`, `instant.py`, `sends.py` | `tests/opponent` |
| `economy/` | Ledger concepts the decisions price: farm rates, banks, curves, sell values, the ECO table | `ledger.py`, `eco_table.py`, `curves.py`, `sells.py`, `opponent_ledger.py` | `tests/economy` |
| `rush/` | Rush specification and enumeration, send bursts, power use | `lattice.py`, `enumerate.py`, `burst.py`, `powers.py`, `profiles.py` | `tests/rush` |
| `loadout/` | Which towers the bot takes and the lines it plays with them; stored pro lines | `loadouts.py`, `lines.py`, `prolines.py`, `targeting.py`, `plans/` | `tests/loadout` |
| `behaviour/` | The decision player's versioned parameter vector, score functions, config block | `spec.py`, `config.py`, `optype.py`, `behaviours/*.json` | `tests/behaviour` |
| `maps_ai/` | Placement grids, coverage scores, the pro / sim spot books, placement candidates | `book.py`, `placement.py`, `probook.py`, `spots.py` | `tests/maps_ai` |
| `players/` | The Player protocol and the scripted / pro-replay / idle players; opponent scripts | `base.py`, `scripted.py`, `pro.py`, `opponents/` | `tests/players` |
| `analysis/` | Questions answered by forking the simulator (coverage, sends, eco timing) | `_core.py`, `coverage.py`, `sends.py`, `eco.py` | `tests/analysis` |
| `live/` | The live bot: memory feed -> MatchState -> Observation, the loop, the transactional enactor, the decision log | `run.py` (entry), `loop.py`, `importer.py`, `state.py`, `transaction.py`, `enact.py`, `declog.py` | `tests/live` |
| `screen/` | Window geometry, calibration, HUD layouts, actuation | `actuator.py`, `calibrate.py`, `layout.py`; `python -m bloonsim.screen calibrate\|doctor\|capture` | `tests/screen` |
| `ui/` | UI catalog, overlays, the analysis table the live bot shows | `catalog.py`, `overlay.py`, `table.py` | `tests/ui` |
| `trace/` | Ground-truth traces of the real game, the dataset, positions and their comparison with the sim | `dataset.py`, `position.py`, `propos.py`, `humanpos.py`, `position_records.py` | `tests/trace`, `tests/trace_real` |
| `replay/` | Battles TV replay dumps: wire format, parser, mapping to sim actions, records | `format.py`, `parser.py`, `record.py` | `tests/replay` |
| `btv/` | The headless Battles TV harvester and its process / in-process helpers | `harvest.py`, `__main__.py` | `tests/btv` |
| (top level) | Headless match CLI, RNG streams, constants | `__main__.py`, `rng.py`, `constants.py`, `core.py` | `tests/test_smoke.py` |

`bloonsim/decision/` no longer exists (dissolved 2026-11-07 into `fork/`, `economy/`, `rush/`, `opponent/`,
`loadout/`, `behaviour/`, `maps_ai/placement`, `live/declog`, `trace/position_records`; log in the prune plan §3b).

## Top-level directories

| Directory | What it holds |
|---|---|
| `archive/` | Archived features with their tests, never collected (`archive/README.md`) |
| `tools/` | Build, proof, gate, trace and dev scripts, one line each in `tools/README.md` |
| `tests/` | pytest suites by package (table above); shared helpers in `tests/helpers/`, decision fixtures in `tests/fixtures/decision/` |
| `game_data/` | Git-ignored, in the main checkout: decrypted game assets, datasets, traces, live sessions |
| `research/` | Game tables from data and binary: bloons, sends, rounds, economy, towers, maps, powers (`research/README.md`) |
| `docs/` | This map, the plans, the fact sheets below |

## Entry points

`run X` = `python3 -I "<main checkout>/tools/venv_run.py" "<worktree>" X`.

| What | Command |
|---|---|
| Live bot | `run -m bloonsim.live.run practice\|arena\|live` (the table core by default, labs on every core; `--core search` for the search core; every real match needs the owner's go) |
| Headless match | `run -m bloonsim --map park --p0 scripted --p1 idle --seed 1` (`--p0 tables --workers 4` for the table core) |
| Replay harvest | `run -m bloonsim.btv harvest` |
| Build | `run tools/build_core.py` (C++ core), `run tools/trace/build.py` (recorder dylib) |
| Smoke check | `run tools/smoke.py` |
| Ladder | `run tools/ladder.py run --version worktree --round 1 --loadout own --procs 3`, then `run tools/ladder.py table ...` |
| Unused files | `run tools/unused.py` |
| Behaviour gate (pure file moves) | `run tools/prune_gate.py run --label L`, `run tools/prune_gate.py compare A B` |
| Re-decide a live session | `run tools/replay_session.py <session dir> <tick> ...` |

## Docs

| Path | What it is |
|---|---|
| [PLAN.md](PLAN.md) | Goals, research findings, the three properties of "cannot lose", target architecture, proofs, open questions |
| [PLAN_2026-11-12_LEAGUE.md](PLAN_2026-11-12_LEAGUE.md) | **The current plan:** the round ladder (the bot made perfect one round at a time against the ZOMG pro in the same seat: position, search, defence and attack drills, baking; the league as the last gate of each block of rounds), minimal testing, steps R1, R2-5, gates after 5 / 10 / 15 / 20, live block |
| [REFACTOR_2026-11-14.md](REFACTOR_2026-11-14.md) | The refactor to one way for each thing: steps, done / next, seat counts, leftovers |
| [league/OPEN_ISSUES.md](league/OPEN_ISSUES.md) | The one issues list |
| [league/DECISION_DESIGN_2026-11-13.md](league/DECISION_DESIGN_2026-11-13.md) | Design of the decision core (the line table); Appendix A: its parameters |
| [league/ROUND_LADDER.md](league/ROUND_LADDER.md), [league/SEARCH_V2.md](league/SEARCH_V2.md) | Design of the ladder (games, verdict, table) and of its search |
| [league/R1_REFERENCE_11.md](league/R1_REFERENCE_11.md) | Round 1: the failing seats classified |
| [RESULTS.md](RESULTS.md) | Every live match |
| [SPEC.md](SPEC.md) | APIs and data contracts of the layers, with file / line references |
| [BUILD.md](BUILD.md) | C++ build (also in a worktree), exactness / FMA rules, toolchain pin; performance history archived at `archive/docs/simulator/PERFORMANCE.md` |
| [simulator/engine_semantics.md](simulator/engine_semantics.md) | The engine spec read from the 6.24 binary, with addresses; UNKNOWN list |
| [simulator/ARCHITECTURE.md](simulator/ARCHITECTURE.md) | `bloonsim` state, tick phases, registries, determinism rules |
| [simulator/cpp_resync.md](simulator/cpp_resync.md) (+ `_a`, `_b`) | Rule-by-rule spec the C++ full-tick engine mirrors; precision and digest rules |
| [simulator/CONFORMANCE.md](simulator/CONFORMANCE.md) | Test-to-spec traceability, golden regeneration policy, open gaps |
| [simulator/NATIVE_GAPS_2026-10-22.md](simulator/NATIVE_GAPS_2026-10-22.md) | Tower tiers the native full-tick engine refuses |
| [simulator/assets.md](simulator/assets.md) | Art formats, sprite assembly, map coordinates |
| [simulator/powers/](simulator/powers/) | Per-category binary evidence for the 65 usable powers |
| [ground_truth/RUNBOOK.md](ground_truth/RUNBOOK.md) | Recording the real game: trace recorder dylib, lldb checks, replay capture, diffing with the sim |
| [ground_truth/REPLAY_FORMAT.md](ground_truth/REPLAY_FORMAT.md) | Battles TV replay wire format |
| [io/LIVE_MEMORY.md](io/LIVE_MEMORY.md) | The memory feed: snapshot fields, ring, cadences, recorder gaps (the live bot's input) |
| [io/README.md](io/README.md), [io/LIVE_CALIBRATION.md](io/LIVE_CALIBRATION.md) | Screen layer: calibration JSON, layouts, actuation facts |
| [live/DETECTOR_STATIC_2026-11-01.md](live/DETECTOR_STATIC_2026-11-01.md) | Binary facts: aim gesture, hack-detector triggers, flag path, analytics events |
| [live/ACCOUNT_SAFETY_2026-11-01.md](live/ACCOUNT_SAFETY_2026-11-01.md) | Human-timing and volume rules the live bot enforces |
| [live/BTV_HEADLESS_2026-10-29.md](live/BTV_HEADLESS_2026-10-29.md) | Headless Battles TV harvest protocol and shared-memory layout |
| [live/REPLAY_DUMP_2026-10-29.md](live/REPLAY_DUMP_2026-10-29.md) | How the dylib dumps a replay file; cash accuracy validation |
| [data/DATASET.md](data/DATASET.md) | The real-match dataset schema (`game_data/datasets/real_matches/`) |
| [data/PRO_DATA_TO_DEFAULTS.md](data/PRO_DATA_TO_DEFAULTS.md) | How the pro book, loadouts, lines and priors are derived from the dataset |
| [../research/](../research/README.md) | Game tables from data and binary, web-sourced human meta |
