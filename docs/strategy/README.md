# bloonsBot strategy and architecture plan

Status: brainstorm, draft 1 (2026-10-09). Facts cite `research/`; everything else is a design proposal to be validated in simulation.

## Goal

A bot for **Bloons TD Battles 1 (Steam v6.24), Assault mode, Boosts Only arena rules, on all maps**. It:
- starts from top-level human play;
- reads both boards in real time;
- predicts every rush it could face;
- finds rushes that would knock out the opponent;
- tunes itself in a simulated practice environment.

## Ruleset in scope: Boosts Only

| Rule | Value | Source |
|---|---|---|
| Powers | Forced: Tower Boost, Bloon Boost, Red Hot Spikes; 3 slots | `Modes/BoostsOnly.mode` (`ForcedPowers`, `MaximumPowers` 3) |
| Uses | 3 of each | `RuleSets/FreePowerups_BoostsOnly.ruleset` UI, `research/powers.md` §6 |
| Energy cost | none ("Powers do not cost energy") | `FreePowerups_BoostsOnly.ruleset` |
| Global power cooldown | 0 s | `BoostsOnly.mode` (`PowerGlobalCooldown` 0) |
| Tower Boost | own towers attack ×1.8 for 12 s; cooldown 30 s raw | `research/powers.md` §6 |
| Bloon Boost | sent bloons +20% speed for 12 s; cooldown 30 s raw | `research/powers.md` §6 |
| Red Hot Spikes | 20-pierce spike pile on the path, lasts until used | `research/powers.md` §6 |
| Extras shown on the ruleset card | 1 map skip, 2 random rolls (unless `DisableLotteryTower`) | `FreePowerups_BoostsOnly.ruleset` |

Unchanged from the research phase:
- $650 start, 150 lives, 250 income every 6 s;
- send queue of 5;
- 80% sell refund;
- unlock round = file value + 2;
- a MOAB-class leak exceeds 150 lives, so it loses the game.

See `research/README.md`.

## Hard guarantees the design is built around

1. **No MOAB-class leak, ever.** One MOAB costs 616 lives against 150 starting lives (`research/bloons.md`).
2. **Coverage invariant.** At every moment, every rush the opponent can afford must be held: either by the current board, or by a reaction the bot can complete before the rush arrives (see `04`).
3. **Never miss a kill window.** When the opponent's board can be broken by a rush we can afford, the bot finds it within one analysis cycle (see `05`).

## Files

| File | Topic |
|---|---|
| [01_architecture.md](01_architecture.md) | Components, data flow, real-time loop, simulator fidelity levels |
| [02_base_behavior.md](02_base_behavior.md) | Baseline strategy distilled from top-level play |
| [03_map_playbooks.md](03_map_playbooks.md) | Per-map base strategies: placements, timings, micro, and how they are generated |
| [04_threat_analysis_self.md](04_threat_analysis_self.md) | Continuous "what could kill me" analysis of our own field |
| [05_opportunity_analysis_opponent.md](05_opportunity_analysis_opponent.md) | Continuous "what kills them right now" analysis of the opponent's field |
| [06_decision_layer.md](06_decision_layer.md) | Dynamic policy: priorities, reactions to opponent decisions, boost management |
| [07_micro_optimizations.md](07_micro_optimizations.md) | Farm timing and collection, eco-send timing, selective popping, sell/rebuy |
| [08_self_training.md](08_self_training.md) | Simulation practice environment, self-play, tuning, calibration |
| [09_validation_and_milestones.md](09_validation_and_milestones.md) | Metrics and build order of the project |
| [10_open_questions.md](10_open_questions.md) | Unknowns that block or shape the design |
| [PLACEMENT_SIMSCORE_2026-10-19.md](PLACEMENT_SIMSCORE_2026-10-19.md) | Simulated-damage spot scorer v1 vs the opening book (ROADMAP D10) |
