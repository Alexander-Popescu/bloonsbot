# Docs index

Start with [`ROADMAP.md`](ROADMAP.md): the authoritative plan (the 2026-10-18 goal, phases A-E, hygiene, decisions
log), then the design of record at the top of [`decision/DESIGN.md`](decision/DESIGN.md). Docs are local markdown
files only. **(historical)** = kept for reference; do not plan from it. **(superseded in part)** = still accurate on
facts, but its plan or framing gives way to the ROADMAP.

## docs/

| File | What it is |
|---|---|
| [ROADMAP.md](ROADMAP.md) | Authoritative plan: the 2026-10-18 goal (always-on kill and vulnerability checks, no scripted play), phases A (ground truth for the Battles layer), B (decision layer), C (exact and fast C++ engine), D (learning), E (live play), hygiene, decisions log |
| [REVIEW_FRESH_2026-11-01.md](REVIEW_FRESH_2026-11-01.md) | Independent read-only review of the whole project against the ladder goal (2026-11-01): verdict, methodology critique, what is good / bad / wasted / missing, twelve plan changes (applied to the plan docs the same day), eight owner questions (ROADMAP "Pending owner decisions") |
| [strategy/LADDER_2026-11.md](strategy/LADDER_2026-11.md) | Stub: the Battle Arena ladder as numbers (arenas, medallions, matchmaking, opponent distribution, matches per day, the target behind "rank 1"); review §7.12, not filled yet |
| [README.md](README.md) | This index |
| [AGENT_RULES.md](AGENT_RULES.md) | **Read before doing any work as an agent.** Compute budget (unit tests only; no per-fix match evaluations; the coordinator runs one evaluation per wave), what a report must contain, command and repo rules |
| [backlog/FEATURE_QUEUE.md](backlog/FEATURE_QUEUE.md) | User feature requests (live cursor overlay, opponent visibility, analysis table); read at session start |
| [decision/DESIGN.md](decision/DESIGN.md) | Decision layer `bloonsim/decision/`: "Design of record (2026-10-18)" at the top (rushes, kill finder, reactions policy, vulnerability finder, belief, checkpoints, lines / planner, eval: contracts and owner branches); §1-6 describe the current `SearchPlayer` |
| [ground_truth/RUNBOOK.md](ground_truth/RUNBOOK.md) | How to record the real game (trace recorder, lldb checks, replay capture), diff it with the sim, and the Phase A checklist |
| [ground_truth/REPLAY_FORMAT.md](ground_truth/REPLAY_FORMAT.md) | Battles TV replay format from static RE; no real dump parsed yet |
| [ground_truth/TOWER_AGENT_BRIEF.md](ground_truth/TOWER_AGENT_BRIEF.md) | Brief for the per-tower trace verification agents (round 2) |
| [io/README.md](io/README.md) | Screen I/O layer `bloonsim/screen/`: perception, estimators, actuation; accuracy on synthetic frames |
| [io/LIVE_CALIBRATION.md](io/LIVE_CALIBRATION.md) | Runbook for the first steps against the real client (read-only, then offline input) |
| [live/DETECTOR_STATIC_2026-11-01.md](live/DETECTOR_STATIC_2026-11-01.md) | Static read of the 6.24 binary (no launch): what gesture aims the Dartling / Mortar and steers the Heli (a mouse move alone), the client's six hack-detector triggers and the flag's path (save, matchmaking request, analytics, auto-surrender), the data.jet hash and where it goes, the 139 analytics events (no input telemetry); addresses pinned in `tools/trace/gen_layout.py` |
| [live/ACCOUNT_SAFETY_2026-11-01.md](live/ACCOUNT_SAFETY_2026-11-01.md) | Scouting report before the first online match: how input and the dylib reach the game today, what is public about Ninja Kiwi's cheat detection and flags, threat model per channel, recommended integration (in-process input, human-shaped timing, volume limits, account), checklist, owner questions |
| [review/strategic_review.md](review/strategic_review.md) | **(historical)** Review 1 (2026-10-11): option analysis for test environments and paths to the goal still valid; its roadmap is superseded |
| [review/strategic_review_2.md](review/strategic_review_2.md) | Review 2 (2026-10-17): fidelity claims, decision-layer horizon bug, C++ plan; source of the 2026-10-17 roadmap (its Phase B / D plan is superseded by the 2026-10-18 rewrite) |
| [review/python_reference_audit_2026-10-18.md](review/python_reference_audit_2026-10-18.md) | Audit of the Python reference oddities flagged by the C++ porters and the open trace items: verdicts, recordings R1-R8 and trace tests that would settle them (ROADMAP A14) |
| [simulator/ARCHITECTURE.md](simulator/ARCHITECTURE.md) | `bloonsim` architecture: state, tick phases, registries, determinism rules (written at wave 1) |
| [simulator/engine_semantics.md](simulator/engine_semantics.md) | The engine spec read from the 6.24 binary, with addresses; "Verified against real trace 2026-10-17" section; UNKNOWN list |
| [simulator/CONFORMANCE.md](simulator/CONFORMANCE.md) | Conformance suite: traceability of tests to the spec, pending dynamic checks, open gaps |
| [simulator/PERFORMANCE.md](simulator/PERFORMANCE.md) | C++ engine: build, exactness rules, Phase C package status (§9.1-9.13), tower sweep, benchmarks, hot-loop work (§10.9 on `cpp-perf`), process pool (§10.10), CI streams and toolchain (§12) |
| [simulator/cpp_resync.md](simulator/cpp_resync.md) | C++ full-tick resync spec (Phase C wave 2): vocabulary, tick order, precision, digest; parts [A](simulator/cpp_resync_a.md) (bloons, sends, rounds, economy, powers) and [B](simulator/cpp_resync_b.md) (towers, weapons, tasks, projectiles, aircraft) |
| [simulator/powers/](simulator/powers/) | Per-category evidence for the 65 usable powers (bloon, economy, sabotage, tower, track) |
| [simulator/assets.md](simulator/assets.md) | Game art formats, sprite assembly and map coordinates |
| [simulator/upgrade_diff_report.md](simulator/upgrade_diff_report.md) | Generated report: upgrade resolution, incremental vs rebuild (do not edit by hand) |
| [simulator/WORK_BREAKDOWN.md](simulator/WORK_BREAKDOWN.md) | **(historical)** Wave-2 workstream plan (WS1-WS8), finished |
| [strategy/README.md](strategy/README.md) | Bot strategy and architecture plan (brainstorm draft 1, 2026-10-09); index of `01`-`10` |
| [strategy/01_architecture.md](strategy/01_architecture.md) | Bot architecture: one simulator for threats, opportunities and planning |
| [strategy/02_base_behavior.md](strategy/02_base_behavior.md) | **(superseded in part)** Baseline farm-economy bot with a meta loadout, from top-level play; since 2026-10-18 a scripted plan is only the planner's initial line (ROADMAP B10) |
| [strategy/03_map_playbooks.md](strategy/03_map_playbooks.md) | Per-map playbooks: placements, build order, timings |
| [strategy/04_threat_analysis_self.md](strategy/04_threat_analysis_self.md) | Threat analysis on our field (coverage invariant); revision 2026-10-17 |
| [strategy/05_opportunity_analysis_opponent.md](strategy/05_opportunity_analysis_opponent.md) | Knockout search on the opponent's field; revision 2026-10-17 |
| [strategy/06_decision_layer.md](strategy/06_decision_layer.md) | **(superseded in part)** Planner priorities, phases, boost management; revision 2026-10-17; the design of record is now `decision/DESIGN.md` (2026-10-18) |
| [strategy/07_micro_optimizations.md](strategy/07_micro_optimizations.md) | Small timing and placement wins |
| [strategy/08_self_training.md](strategy/08_self_training.md) | **(superseded in part)** Practice environment, what gets trained, league, scenario library; revision 2026-10-17; the training plan is now ROADMAP Phase D (2026-10-18) |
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
