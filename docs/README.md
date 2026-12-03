# Repository Map

- `wave4.md` — Step-by-step macOS runbook for Wave 4 live arena play and syncing results back.
- `docs/ARCHITECTURE.md` — Validated decision-core architecture, benchmark progression, and rejected approaches.
- `CLAUDE.md` — Concise working rules, validation commands, and offline/live boundaries.
- `docs/RESULTS.md` — Live match ledger written by `tools/league.py ledger`.
- `docs/BUILD.md` — C++ extension build (`_ccore`, `_cfull`) and toolchain details.
- `docs/SPEC.md` — Package APIs and data contracts.
- `docs/simulator/` — Binary-verified engine semantics, conformance, and native C++ simulator notes.
- `docs/io/`, `docs/ground_truth/`, `docs/data/`, `docs/live/` — Live memory/actuation calibration, replay format, dataset schema, and live fault logs.
- `research/` — Game data tables (bloons, sends, economy, towers, maps, powers).

## Core Packages (`bloonsim/`)

| Package | Purpose |
|---|---|
| `decision_core/` | `PlanPlayer` (`player.py`), `Params` (`plan.py`), map plans (`plans/*.json`), and rollout reactions (`react.py`) |
| `engine/`, `cpp/`, `fast/` | Python reference engine and compiled C++ hot-loop (`_ccore`) / full-tick (`_cfull`) engines |
| `match/`, `fork/`, `lab/` | Two-player match loop, snapshots, fork rollouts, and purchase/power legality checks |
| `economy/`, `rush/`, `opponent/`, `maps_ai/`, `loadout/` | Economy ledger, rush enumeration, opponent tracking, placement books, and fixed loadout (`BananaFarm`, `Bloonchipper`, `MonkeyApprentice`) |
| `live/`, `screen/`, `ui/` | macOS live memory reader, transactional actuator, navigator, and click-through overlay |
| `trace/`, `replay/`, `btv/` | Ground-truth `.btrace` traces, Battles TV replay parser, and dataset loader |
| `league/`, `players/` | Seat/script opponents, match runners, and live ledger builder |
