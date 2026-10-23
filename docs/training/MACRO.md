# Margin options, the gate, thinks-off self-play (branch `train-macro`)

G4 plan §3.7 (contracts §4.3-4.5). Default play is byte-equal: `default.json` has `arbiter.kind = "priority"` and no
`arbiter.margin_mode`; the margin arbiter only runs for a behaviour that sets `arbiter.kind = "margin"`.

## What is where

| Piece | File | Notes |
|---|---|---|
| Option rows, mask, payout clock, `MarginState`, `MarginPolicy`, `PriorityPolicy` | `bloonsim/decision/options.py` | `MAX_OPTIONS` 10, slots: `line_eco`, `save`, `line`, 3 x `eco:*`, builds (3, 2 with `save`), `bank:1`, `bank:3` |
| Arbiter split, `MarginArbiter`, `BuildAction`, `EcoOneAction`, `Exact` | `bloonsim/decision/actions.py` | `PriorityArbiter.run = _margin(_exact(...))` |
| `GATE` query | `bloonsim/decision/queries.py` (`_run_gate`, `GateAnswer`) | a `VulnForker` with the option's actions at the fork point, no cash bonus |
| Gate check, build options, the report kept | `bloonsim/decision/player.py` (`_gate_check`, `_margin_builds`, `_last_vuln_report`, `_save_for_kill(apply=False)` + `_hold_for_kill`) | |
| `threat_schedule`, `checkpoint_rounds`, `gate_forks`, `gate_plans`, preset `selfplay` | `bloonsim/decision/config.py` | |
| `s1` / `o1` features | `bloonsim/decision/features.py` | F = 206, G = 24; names pinned (sha16 `fe3c3c87e7f2eb9d`) |
| `margin` record group | `bloonsim/decision/declog.py` (`DecisionRecord.margin`, absent when None) | |
| Shards | `bloonsim/train/traj.py` | reproducible zip bytes (fixed timestamps) |
| Self-play jobs, learner factory, `SampledPolicy`, `run` | `bloonsim/train/selfplay.py` | |
| `MacroEnv.play` / `branch` | `bloonsim/train/env.py` | |
| CLI | `tools/selfplay.py bench | replay --check N | show` | games / s measured here |

## Modes

* `arbiter.kind = "margin"`, `arbiter.margin_mode` absent or `"shadow"`: boundaries are scored and logged
  (`spend_records[].margin`, `DecisionRecord.margin`), the priority walk is emitted.
* `"act"`: the running option emits. `line_eco` and `save` are the priority walk without / with the hold, so `act`
  with `PriorityPolicy` is the priority path (tested digest-equal on the five `tests/decision` matches).
* `MarginArbiter.set_policy(p)` replaces the policy (self-play's `SampledPolicy`); without it the behaviour's
  `hooks.margin_policy()` is used when `train-value` adds it, else `PriorityPolicy`.

## Departures from §3.7 (and why)

1. `BuildAction` / `EcoOneAction` are not in `actions.ACTIONS` (`test_actions.test_registry_and_protocol` pins the
   seven priority kinds; the margin-only kinds would break it). `ARBITERS` has `margin`.
2. `o1` keeps G = 24 with one reserved zero (§4.3 lists 23 named features plus two reserved zeros = 25).
3. `GATE` does not vote over `rng_samples` (one reference fork per plan); a refused gate stops at the first plan
   that does not hold. Its forks are not charged to the decision cycle's budget (the spend decision runs after the
   thinks). Inline think mode only: a deferred player refuses every gate (no fork on the decider thread).
4. Margin holds (`line`, `bank`, `build`) use `HoldAction.reason = "margin"` and `eco_held = "margin:<kind>"`; they
   do not increment `spend_stats["eco_held_*"]`.
5. The `eco:*` licence accepts "no report yet" when the defence is off or `threat_schedule = "checkpoints"`.
6. `build:*` options are enumerated in shadow mode too (`_defence_candidates` on this decision's belief); the long
   digest tests show it changes no emitted action.
7. A forced choice (`MarginArbiter.force_next`, `MacroEnv.branch`) is neither gated nor sampled.
8. The planted gate test uses the B3 `rhs` board with an option that sells our defence (the post-option state cannot
   hold the plan) rather than an armed `buy` reaction made unaffordable: the same code path, a simpler planting.
9. `arbiter.margin_mode` is not a key of `default.json`, so `preset("...,b:arbiter.margin_mode=act")` raises
   (`behaviour_for` refuses unknown keys); variants are built with `Behaviour.with_params` (tests,
   `selfplay.margin_behaviour`) or by `train-value`'s `s3_base.json`.

## Measured (unit tests, not an evaluation)

The `selfplay` preset, one decision player vs `meta` on park to round 8 (`test_selfplay_preset_...`): threat thinks
12 (2 periodic at rounds 4 and 8, the rest rush-event re-checks), kill thinks 31, curve 0; forks by query kind THREAT
23, THREAT_EVENT 87, FIX 10, KILL 248; mean simulated ticks per think: threat 25 234, kill 26 568. One self-play game
(both sides learners, sampling T = 1, epsilon 0.05) to round 9 on park, inline: 47 s wall, 82 boundaries (38 / 44
transitions per side), 9 gate refusals, GATE 16 forks.

## Open for `train-value` and the stage-3 run

* `CheapPrior.margin_policy()` / `NetPolicy` (§4.5) and `s3_base.json` (the arbiter's `get_policy` already calls the
  hook when it exists).
* Self-play throughput (§5.3 step 1: `tools/selfplay.py bench`); the per-game cost above is dominated by rush-event
  threat re-checks and kill thinks, which a sampling learner triggers often.
* In a fresh worktree, build the extension (`tools/build_core.py --only full`) before any test: without it the
  `cpp_full` matches fall back to the Python engine and the long fixture digests differ.
