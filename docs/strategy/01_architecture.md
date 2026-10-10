# 01 Architecture

The bot is a real-time loop around one shared **game simulator**. The same simulator does three jobs:
- predicts our own threats;
- searches for opponent weaknesses;
- trains the bot offline.

Each analysis is just "fast-forward a copy of the world under a hypothesis".

## Components

```
                ┌──────────────────────────── live match ────────────────────────────┐
 screen ──► [1 Perception] ──► [2 World Model] ──┬──► [4a Threat Analyzer (own side)] ──┐
                                   ▲             ├──► [4b Opportunity Analyzer (opp)] ──┼─► [5 Planner] ─► [6 Executor] ─► mouse/keys
                                   │             └──► [4c Economy Projector]  ──────────┘        │
                                   │                         │  all use                          │
                                   │                  [3 Simulator + Data Layer]                  │
                                   └──────────── action confirmations / mismatches ◄──────────────┘
                └────────────────────────────────────────────────────────────────────┘
 offline:  [7 Training Harness] ── self-play, scenario sweeps, parameter search ──► playbooks + policy params
           [8 Calibration]      ── recorded real games vs simulator predictions ──► simulator corrections
```

| # | Component | Responsibility | Built from |
|---|---|---|---|
| 1 | Perception | Screen capture → structured observations: both boards' towers and upgrades, bloons on track, our cash/income/lives, round number, boost buttons, opponent's visible info | Screen-to-mask calibration (`research/maps/placement.md` open question 1), sprite templates from `game_data` |
| 2 | World Model | Single source of truth: both boards, both economies (ours exact, theirs estimated with bounds), send queues, round clock, boost uses/cooldowns, history of opponent actions | Perception + action log |
| 3 | Simulator + Data Layer | Deterministic fast-forward of one side of the map: bloon movement on paths, tower attacks, pops, children, leaks, boosts | All of `research/` (towers, bloons, sends, rounds, maps, placement) |
| 4a | Threat Analyzer | Enumerates rushes the opponent can afford; checks each against our board plus our possible reactions; outputs threat margins and required reserve | Simulator, opponent economy bounds |
| 4b | Opportunity Analyzer | Enumerates rushes we can afford; checks each against the opponent's board plus their possible reactions; outputs knockout candidates | Simulator, our exact economy |
| 4c | Economy Projector | Forecasts cash and income for both players under candidate plans (eco sends, farms, bank) | Sends/income rules, farm tables |
| 5 | Planner | Picks the next actions: base playbook step, defensive fix, eco step, or attack; respects the hard guarantees | Playbook (`03`), policy (`06`), analyzer outputs |
| 6 | Executor | Turns actions into precise input; verifies via perception that each happened (placement accepted, cash dropped, send queued); retries or re-plans | Placement checker (`tools/decode_mask.py`), hotkeys |
| 7 | Training Harness | Runs thousands of simulated matches and scenarios; tunes playbooks and policy parameters | Simulator, both bot sides |
| 8 | Calibration | Compares simulator predictions with recordings of real games; finds and fixes model errors | Recorded matches (Sandbox, Training, private) |

## The real-time loop

Rough cadence (to be tuned):

| Loop | Rate | Work |
|---|---|---|
| Perception | ~10 Hz | Read cash, lives, round, bloons on track; detect new sends, tower placements/sells/upgrades, boost activations on either side |
| Executor | event-driven | Execute queued actions with frame-accurate timing (eco sends, farm upgrades just before round start, banana clicks) |
| Threat + Opportunity sweep | every 6 s income tick, and immediately on any board-changing event (opponent sell/place/upgrade, send detected, boost used) | Re-run the analyzers on the updated World Model |
| Planner | after each sweep, and on executor completion | Choose next actions |

Analyzers run in a **worker pool** (one process per core). They share an immutable snapshot of the World Model, so a stale result can be dropped when a newer snapshot exists.

## Simulator fidelity levels

Exhaustive search is only affordable if most hypotheses are rejected cheaply.

| Level | What it models | Cost | Use |
|---|---|---|---|
| L0 Analytic | Per path segment: tower damage/s that reaches it (range overlap × attack rate × damage, filtered by damage-type immunity), versus the RBE/s a rush pushes through, with travel time per segment | microseconds | Prune: discard rushes that are trivially held or trivially lethal |
| L1 Event sim | Bloons as points moving on path polylines; towers fire on cooldown at the best target; pierce and children approximated; no projectile flight | milliseconds | Main analysis level |
| L2 Full sim | Projectiles, AoE geometry, pierce per projectile, targeting modes, status effects, abilities | tens of ms | Confirm a near-margin threat, or a knockout before committing cash |

A result counts only if it is confirmed at the level its margin requires. A kill or threat inside the error band of L1 escalates to L2. The error bands come from Calibration (`08`).

## Core data types (sketch)

- `BoardState`
  - towers: type, position, upgrade path, targeting, ability cooldowns
  - lives, bloons on track
  - active power effects
- `EconState`
  - cash, income, next tick time
  - farm and bank state
  - boosts left and their cooldowns
- `OpponentEconEstimate`
  - cash as [low, high] bounds
  - income as [low, high] bounds
  - evidence log
- `Rush`: an ordered set of sends with times and modifiers (camo, regrow, Bloon Boost timing), plus total cost and eco impact.
- `Action` types:
  - Place, Upgrade, Sell, SetTargeting, UseAbility
  - Send, UseTowerBoost, UseBloonBoost, PlaceRedHotSpikes
  - CollectBanana, Wait
- `Verdict`: `held(margin)`, `leak(lives_lost)` or `lethal(time)`, plus which tower/segment failed.

## Design principles

- **One simulator, many questions.** No separate hand-written "rush rules"; every judgement is a simulation.
- **Bounds, not guesses, for the opponent.** Everything unknown about the opponent (cash, income) is an interval. Threat checks use the worst case, opportunity checks the best case for them.
- **Data-driven from `game_data`.** Tower and bloon stats are loaded from the extracted JSON through the generators in `research/`. A game update means re-extract and regenerate, not rewrite.
- **Determinism.** Natural rounds are fixed, and rounds 44+ come from a seed shared by both players (`research/rounds.md`). The simulator reproduces them exactly, so there is no randomness to plan around except opponent choices.
