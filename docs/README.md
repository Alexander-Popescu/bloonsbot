# Docs index

Start with [`ROADMAP.md`](ROADMAP.md): the authoritative plan (phases A-E, hygiene, decisions log). Docs are local
markdown files only. **(historical)** = kept for reference; do not plan from it.

## docs/

| File | What it is |
|---|---|
| [ROADMAP.md](ROADMAP.md) | Authoritative plan: phases A (ground truth for the Battles layer) to E (live play), hygiene, decisions log |
| [README.md](README.md) | This index |
| [backlog/FEATURE_QUEUE.md](backlog/FEATURE_QUEUE.md) | User feature requests (live cursor overlay, opponent visibility, analysis table); read at session start |
| [decision/DESIGN.md](decision/DESIGN.md) | Design of the decision layer `bloonsim/decision/` (threat and kill forks, belief, search player) |
| [ground_truth/RUNBOOK.md](ground_truth/RUNBOOK.md) | How to record the real game (trace recorder, lldb checks, replay capture), diff it with the sim, and the Phase A checklist |
| [ground_truth/REPLAY_FORMAT.md](ground_truth/REPLAY_FORMAT.md) | Battles TV replay format from static RE; no real dump parsed yet |
| [io/README.md](io/README.md) | Screen I/O layer `bloonsim/screen/`: perception, estimators, actuation; accuracy on synthetic frames |
| [io/LIVE_CALIBRATION.md](io/LIVE_CALIBRATION.md) | Runbook for the first steps against the real client (read-only, then offline input) |
| [review/strategic_review.md](review/strategic_review.md) | **(historical)** Review 1 (2026-10-11): option analysis for test environments and paths to the goal still valid; its roadmap is superseded |
| [review/strategic_review_2.md](review/strategic_review_2.md) | Review 2 (2026-10-17): fidelity claims, decision-layer horizon bug, C++ plan; source of the roadmap |
| [simulator/ARCHITECTURE.md](simulator/ARCHITECTURE.md) | `bloonsim` architecture: state, tick phases, registries, determinism rules (written at wave 1) |
| [simulator/engine_semantics.md](simulator/engine_semantics.md) | The engine spec read from the 6.24 binary, with addresses; "Verified against real trace 2026-10-17" section; UNKNOWN list |
| [simulator/CONFORMANCE.md](simulator/CONFORMANCE.md) | Conformance suite: traceability of tests to the spec, pending dynamic checks, open gaps |
| [simulator/PERFORMANCE.md](simulator/PERFORMANCE.md) | Speed: C++ hot loops and full-tick engine, measurements, exactness rules, Phase C plan |
| [simulator/assets.md](simulator/assets.md) | Game art formats, sprite assembly and map coordinates |
| [simulator/upgrade_diff_report.md](simulator/upgrade_diff_report.md) | Generated report: upgrade resolution, incremental vs rebuild (do not edit by hand) |
| [simulator/WORK_BREAKDOWN.md](simulator/WORK_BREAKDOWN.md) | **(historical)** Wave-2 workstream plan (WS1-WS8), finished |
| [strategy/README.md](strategy/README.md) | Bot strategy and architecture plan (brainstorm draft 1, 2026-10-09); index of `01`-`10` |
| [strategy/01_architecture.md](strategy/01_architecture.md) | Bot architecture: one simulator for threats, opportunities and planning |
| [strategy/02_base_behavior.md](strategy/02_base_behavior.md) | Baseline farm-economy bot with a meta loadout, from top-level play |
| [strategy/03_map_playbooks.md](strategy/03_map_playbooks.md) | Per-map playbooks: placements, build order, timings |
| [strategy/04_threat_analysis_self.md](strategy/04_threat_analysis_self.md) | Threat analysis on our field (coverage invariant); revision 2026-10-17 |
| [strategy/05_opportunity_analysis_opponent.md](strategy/05_opportunity_analysis_opponent.md) | Knockout search on the opponent's field; revision 2026-10-17 |
| [strategy/06_decision_layer.md](strategy/06_decision_layer.md) | Planner priorities, phases, boost management; revision 2026-10-17 |
| [strategy/07_micro_optimizations.md](strategy/07_micro_optimizations.md) | Small timing and placement wins |
| [strategy/08_self_training.md](strategy/08_self_training.md) | Practice environment, what gets trained, league, scenario library; revision 2026-10-17 |
| [strategy/09_validation_and_milestones.md](strategy/09_validation_and_milestones.md) | Metrics (revised 2026-10-17); its milestone list is superseded by `ROADMAP.md` |
| [strategy/10_open_questions.md](strategy/10_open_questions.md) | Open questions that shape the design, with how to resolve them |

## research/ (top level)

| Path | What it is |
|---|---|
| [../research/README.md](../research/README.md) | Research index: scope, core constants, rule loading order, in-game verification list |
| [../research/bloons.md](../research/bloons.md) | Bloon stats, children, speeds, immunities, from game data and binary |
| [../research/bloon_sends.md](../research/bloon_sends.md) | Bloon sends: costs, eco, unlocks, queue rules |
| [../research/economy_and_rules.md](../research/economy_and_rules.md) | Economy and match rules: merged mode files, income, rounds timing |
| [../research/powers.md](../research/powers.md) | Battle powers; Boosts Only powers in scope, others for reference |
| [../research/rounds.md](../research/rounds.md) | Natural rounds: composition, timing, speed rules |
| [../research/maps/](../research/maps/) | One file per map (paths, placement), `_index.md` (lengths, pool), `_schema.md` |
| [../research/towers/](../research/towers/) | One file per tower (stats, upgrades), data schemas |
| [../research/powers/](../research/powers/) | Powers by category (tower, bloon, track, economy, sabotage) |
| [../research/strategy/](../research/strategy/) | Human meta: loadouts, build orders, rushes, counters, powers meta, patch history, sources |
| [../research/_gen/](../research/_gen/) | Generator scripts for the research tables |
