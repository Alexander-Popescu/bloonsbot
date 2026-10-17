# 09 Validation and milestones

## Metrics

| Metric | Target | Measured by |
|---|---|---|
| Simulator fidelity | Pops, leaks and lives within calibrated error bands on recorded real games | Calibration replays (`08` §5) |
| Coverage violations | 0 not-held scenarios in the scenario library | Scenario library (`08` §4) |
| Knockout detection | Knockouts in the library found within one sweep | Planted weak opponent boards |
| Sweep latency | Threat and opportunity sweep finish well inside one 6 s income tick | Live timing logs |
| Executor accuracy | 100% of placements accepted on the first try; actions verified by perception | Live logs |
| Win rate | Per map, per opponent type: scripted meta → self-play league → humans | League runs, live private matches |

## Milestones (proposed build order)

1. **M0 Data layer.** Load towers, upgrades, bloons, sends, rounds, maps and masks from `game_data` into typed structures. Regenerate on data change.
2. **M1 One-sided simulator (L0/L1).** One map side: natural rounds plus arbitrary sends against a fixed board. Validate against the research tables (RBE, round timings) and a first set of Sandbox recordings.
3. **M2 Threat analyzer.** Rush enumeration with dominance pruning and the queue limit. Produces held/not-held, reserve requirement, failing point.
4. **M3 Two-sided match simulator + scripted opponents.** Full Assault rules with Boosts Only; headless matches.
5. **M4 Playbook generator.** Spot scoring from masks, build-order search, first playbooks for a few representative maps (short, long, multi-route, water).
6. **M5 Planner + opportunity analyzer.** Whole bot plays itself in the simulator; scenario library and regression suite running.
7. **M6 Perception + executor.** Screen calibration, board reading, input. First live games in Sandbox and Training, then private matches.
8. **M7 Calibration loop and training at scale.** L2 simulator where needed, surrogate model, self-play league across all 66 maps.

Each milestone ends with its metric in the table above passing on its test set.

## Revision 2026-10-17

Corrections from `docs/review/strategic_review_2.md` §1 and §3 (plan: `docs/ROADMAP.md` B5).

- **The milestone list above is superseded** by `docs/ROADMAP.md` (phases A-E). The metrics stay, with the changes
  below.
- **Deterministic 10-game tables are not evidence.** A scripted match in the simulator is deterministic: 10 games =
  5 maps x 2 sides, with zero variance, so a result like "6-4" cannot rank two configurations
  (`docs/decision/DESIGN.md` §5). Win-rate claims need stochastic matches (decision jitter, reaction delay, model
  noise; map and side stratified).
- **Win rate is measured with sequential tests.** Use SPRT for "is A better than B" (stop as soon as the evidence is
  enough, both ways), and report Elo with a 95 % confidence interval per map and per opponent type. A change ships
  only if its interval excludes a loss.
- **Simulator fidelity** is measured with the trace diff: first divergent tick per recorded real match, per match
  type (`docs/ground_truth/RUNBOOK.md` Phase A checklist), not with "error bands" on pops and lives.
- **Knockout detection and coverage** results count only when the analyzers return a resolved verdict; the share of
  "unresolved" forks is itself a metric (`04` revision).
- **Perception and executor** metrics count only on real client frames, not synthetic ones (ROADMAP E1).
