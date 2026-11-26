# Repository map

`PLAN.md` holds the goals and doctrine (§2); `PLAN_2026-11-12_LEAGUE.md` is the one work plan; `/CLAUDE.md` holds
the rules of work; `league/OPEN_ISSUES.md` is the one issues list; `REFACTOR_2026-11-14.md` is the refactor to "one
way for each thing" and its state. Everything else under `docs/` is a fact sheet derived from the game binary, the
game data or recorded play. Finished plans, reports and notes are under `archive/docs/`.

Tests: `tools/smoke.py` (5 s; it prints the overlay's two lists from the live replay), and when an engine file
changed `tests/conformance` and `tests/fast` (`tests/verify`, `tests/helpers`, `tests/fixtures` serve them). Every
other suite named in the table below is under `archive/tests_2026-11-14/`. The decision core is `decision_core/`
(the bot plays its map's plan and leaves it only on a trigger: `league/DECISION_DESIGN_2026-11-13.md`); it is
measured on the round ladder (`tools/ladder.py run`, `table`). The archived line-table core is `archive/table_core/`.

The bot's loadout is Banana Farm, Bloon Chipper, Monkey Apprentice on every map (`league.game.BOT_TOWERS`); it
holds no tower aimed or positioned by hand (Dartling Gun, Mortar, HeliPilot).

The league loop (`tools/league.py loop init | step | table | plan`, code `tools/league_lib/loop.py`) mutates the
bot's parameters (`tools/league_lib/params.json`) and plays the children against scripts
(`tools/league_lib/seed_league.json`) in the arena (`tools/league_lib/arena.py`); its runs are under
`game_data/league_loop/`.

Kept as archive, not deleted, moved or pruned: the old worktrees under `wt/`, the old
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
| `decision_core/` | The bot: the plan's format and loader, the plans (one file per map), the player that follows a plan and leaves it on a trigger, the forks of answers and kills | `plan.py`, `plans/<map>.json`, `player.py` (`PlanPlayer`), `react.py` | `tools/smoke.py` |
| `lab/` | The engine's price of purchases, the placement environment, the power button's check | `answers.py` | - |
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
| `ui/` | UI catalog, overlays (the live overlay itself is `live/overlay.py`: the plan's next steps and what the bot is weighing) | `catalog.py`, `overlay.py` | `tests/ui` |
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
| Live bot | `run -m bloonsim.live.run practice\|arena\|live` (the plan bot; every real match needs the owner's go) |
| Headless match | `run -m bloonsim --map park --p0 scripted --p1 idle --seed 1` (`--p0 tables` for the plan bot) |
| Replay harvest | `run -m bloonsim.btv harvest` |
| Build | `run tools/build_core.py` (C++ core), `run tools/trace/build.py` (recorder dylib) |
| Smoke check | `run tools/smoke.py` |
| Ladder | `run tools/ladder.py run --version worktree --round 1 --loadout own --procs 3`, then `run tools/ladder.py table ...` |
| A game's plan log | `run tools/plan_log.py <log.jsonl.gz> [--acts]` (what the bot issued, its queue, what it weighed) |
| Unused files | `run tools/unused.py` |
| Binary readings | `run tools/ida_run.py [--db NAME] init\|status\|find\|decomp\|xrefs\|vtable` (idat in batch mode on the game executable; `--db NAME` a private copy of the database and output folder) |
| Fork against a live trace | `run tools/dense_hits.py` (a live trace's towers and bloons, real frames against the sim forked from one frame with the same inflow: fires, pierce, pops, field per tick; `--farms`, `--placements`, `--exits`, `--paths`, `--towers`, `--scan`) |
| Replay validity per seat | `run tools/validity_seats.py` (base validity games per pool record: engine refusals, record-cash syncs, lives against the record exact in time, death mismatches; `--rush`, `--first`, `--top`, `--tower`, `--trace-bloons`) |
| Fixed plans valued | `run tools/line_probe.py` (fixed plans and search candidates valued by the search's value games, per map side, with their games printed) |
| Reaction cases | `run tools/react_cases.py` (the map's plan to the start of given rounds, then one fork per case of his sends: every think, the answer taken, lives lost) |
| Live loop offline | `run tools/live_sim.py` (the real live loop against a fake game with input delay and faults, by scenario; `--traces` replays recorded live traces) |
| Think times | `run tools/think_profile.py list\|run\|batch\|table` (recorded live traces through `run_trace`, every act, think and fork timed; `--detail T`) |
| Tower use in the pool | `run tools/tower_use.py` (per tower type the seats that place it and the final tiers) |

Long runs: a command that runs past 180 s goes to the harness's background, where its output is not read. A run of
minutes (a search, a ladder round) is started with `run tools/bg.py start NAME [--minutes M] -- <script under tools/>
<args>` (detached, output in `game_data/bg/NAME.log` of that worktree), waited on with `run tools/bg.py wait NAME`
(at most 165 s per call; prints running or ended, the elapsed time and the log's last 30 lines; repeat until ended),
ended early with `run tools/bg.py stop NAME`; `run tools/bg.py list` shows the runs. A run is ended at M minutes
(default and maximum 14); a NAME that is still running cannot be started again.

## Docs

| Path | What it is |
|---|---|
| [PLAN.md](PLAN.md) | Goals, research findings, the three properties of "cannot lose", target architecture, proofs, open questions |
| [PLAN_2026-11-12_LEAGUE.md](PLAN_2026-11-12_LEAGUE.md) | The work plan: the round ladder (the bot compared round by round with the ZOMG pro in the same seat; the league as the gate of each block of rounds); parts of it describe mechanisms that no longer exist (see its top) |
| [REFACTOR_2026-11-14.md](REFACTOR_2026-11-14.md) | The refactor to one way for each thing: steps, done / next, seat counts, leftovers |
| [league/OPEN_ISSUES.md](league/OPEN_ISSUES.md) | The one issues list |
| [league/DECISION_DESIGN_2026-11-13.md](league/DECISION_DESIGN_2026-11-13.md) | The decision method on one page: the plan, the triggers, the reactions, the two lists; done / next |
| [league/ROUND_LADDER.md](league/ROUND_LADDER.md), [league/SEARCH_V2.md](league/SEARCH_V2.md) | Design of the ladder (games, verdict, table) and of its search |
| [league/R1_REFERENCE_11.md](league/R1_REFERENCE_11.md) | Round 1: the failing seats classified |
| [RESULTS.md](RESULTS.md) | Every live match |
| [SPEC.md](SPEC.md) | APIs and data contracts of the layers, with file / line references |
| [BUILD.md](BUILD.md) | C++ build (also in a worktree), exactness / FMA rules, toolchain pin; performance history archived at `archive/docs/simulator/PERFORMANCE.md` |
| [simulator/engine_semantics.md](simulator/engine_semantics.md) | The engine spec read from the 6.24 binary, with addresses; UNKNOWN list |
| [simulator/ida/README.md](simulator/ida/README.md) | The engine checks in four chunks that end inside 180 s (`-n 6`) |
| [simulator/ida/frame.md](simulator/ida/frame.md) | Binary readings: one tick's order, where inputs and network messages land, the weapon loop, spotting, target getters, the DUDOPGU Sub window |
| [simulator/ida/projectiles.md](simulator/ida/projectiles.md) | Binary readings: projectile collision, hit memory, Target movement, Terminate / MultiFire / AoE / ChainTasks task lists, damage |
| [simulator/ida/bloons.md](simulator/ida/bloons.md) | Binary readings: Bloonchipper store, shred, spit-out, pops, movement, leak, GetBloonSpeed |
| [simulator/ida/apprentice.md](simulator/ida/apprentice.md) | Binary readings: Monkey Apprentice weapons (ChainLightning, Fireball, Dragon's Breath, Whirlwind), the range search's order |
| [simulator/ida/aircraft.md](simulator/ida/aircraft.md) | Binary readings: Monkey Ace and Heli Pilot creation, upgrades, per-tick flight |
| [simulator/ida/rounds.md](simulator/ida/rounds.md) | Binary readings: round manager, sends, income, powers, Banana Farm |
| [simulator/ida/towers.md](simulator/ida/towers.md) | Tower use over the pool (`tools/tower_use.py`), RandomFire on path locations, the towers not read yet |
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
