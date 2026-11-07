# Docs

`PLAN.md` is the single plan of the project. Everything else here is a fact sheet derived from the game binary,
the game data or recorded play; nothing else is a plan.

| Path | What it is |
|---|---|
| [PLAN.md](PLAN.md) | The plan: state of the project, research findings, the three properties of "cannot lose", the target architecture, proofs, workstreams, open questions |
| [HISTORY_2026-11-08.md](HISTORY_2026-11-08.md) | What was tried 11-06..11-08 and its measured effect; the live matches; the `rc-build` branch state and its first task; process lessons |
| [simulator/engine_semantics.md](simulator/engine_semantics.md) | The engine spec read from the 6.24 binary, with addresses; UNKNOWN list |
| [simulator/ARCHITECTURE.md](simulator/ARCHITECTURE.md) | `bloonsim` state, tick phases, registries, determinism rules |
| [simulator/cpp_resync.md](simulator/cpp_resync.md) (+ `_a`, `_b`) | Rule-by-rule spec the C++ full-tick engine mirrors; precision and digest rules |
| [simulator/CONFORMANCE.md](simulator/CONFORMANCE.md) | Test-to-spec traceability, golden regeneration policy, open gaps |
| [BUILD.md](BUILD.md) | C++ build (also in a worktree), exactness / FMA rules, toolchain pin, measured fork costs; the full performance history is archived at `archive/docs/simulator/PERFORMANCE.md` |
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
| [../research/](../research/README.md) | Game tables from data and binary: bloons, sends, rounds, economy, towers, maps, powers, web-sourced human meta |

Entry points: `python -m bloonsim.live.run practice|arena|live` (live bot), `python -m bloonsim --map park --p0
scripted --p1 idle --seed 1` (headless match), `python -m bloonsim.btv harvest` (replay harvest),
`python tools/build_core.py` and `python tools/trace/build.py` (C++ core, dylib), `python tools/ci_local.py` (CI).
