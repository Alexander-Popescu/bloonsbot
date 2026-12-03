# BloonsBot Architecture & Validated Decisions

This document records the current validated architecture on `main` and the experimental conclusions that shaped it. Older exploratory plans and abandoned approaches have been removed.

## Core Design (`bloonsim/decision_core/`)

The bot plays a per-map opening plan (`plans/<map>.json`) with `PlanPlayer` (`player.py`) and reacts dynamically via exact C++ simulator rollouts (`react.py`, backed by `_ccore` and `_cfull`):

1. **Camo-First Opponent Answering & Fork Pruning (`react.py`)**
   - In `react._answer`, when incoming bloons contain camo and standing opponent towers lack camo detection, cheapest camo detection is prioritized first, eliminating false camo kill calls (`p5m13`).
   - Redundant fork evaluations are pruned via deterministic state/candidate caching.
2. **Interleaved Sell-Buy Emergency Bundles & Delayed Tower Boost (`react._paid`, `react._merge`)**
   - Emergency defense bundles interleave minimal farm sales immediately before each upgrade instead of liquidating all farms upfront.
   - Tower Boost is placed after initial upgrades in `_merge` so boost duration covers high-DPS towers (e.g., Dragon's Breath) rather than expiring before they land.
3. **2-Round-Ahead Worst-Damage Threat Readiness (`react.reserve`, `player.py`)**
   - Readiness prices the worst-damage affordable rush `max(2, AHEAD_ROUNDS)` rounds ahead (catching grouped R13 Rainbows rather than only spaced Zebras) with bounded reserve fork horizons (`core_n=2`) and 2-payout step-down readiness promotes.
4. **Bounded ZOMG Residual-RBE Visibility & On-Track Power Gating (`react.run`, `react.defend`)**
   - Alive sent bloons remaining at the 3,600-tick fork cap count as leaked residual RBE so slow ZOMG pushes are not misread as zero-leak holds.
   - Tower Boost and Phoenix activations are gated to ticks where sent bloons are on track and the power turns a loss into a hold or prevents imminent death.
5. **Cached & Early-Exited Kill Baseline Hold (`react.kill`)**
   - The 4,050-tick opponent baseline-hold sanity fork in `react.kill` is cached in `seen["_base_hold"]` on `(his_board, round, cash_bucket, lives, opening, ready)` whenever no sent bloons are on the opponent's track, with an exact early-exit `need` bound.
6. **GP-UCB Tuned Parameters (`plan.py`, `tools/league_lib/params.json`)**
   - Continuous `plan.Params` defaults were optimized via GP-UCB (`tools/tune_params.py`) over the composite objective `survival_win_score = main_wins - 5.0 * main_losses - 1.5 * push_deaths_vis` with a strict `main_losses == 0` constraint.
7. **Anti-Spam Upgrades, Regrow Safety, All-Power Support & Urgent Bundle Lock (`react.py`, `player.py`, `live/loop.py`)**
   - `react.answers` caps standing low-tier (`<= 1/1`) defense towers per type at `CLUTTER_FREE` (2) when upgrades exist, and `react.retained` retains `0.92` of completed `CORE_TIERS` (`2/3` DB, `2/4` Phoenix, `3/2` & `4/2` Chipper) so `defend` upgrades instead of spamming `$500` `0-0` towers.
   - `react.answers` excludes `MonkeyApprentice` path-0 tier 3+ (`Whirlwind`/`Tempest Tornado`) when regrow bloons are on track/queued, preventing regrow farms and `2/3` DB lockout.
   - `bloonsim/live/loop.py` protects in-flight urgent reaction transactions from non-power periodic cancellations (only `ActivatePower` preempts).
   - `react.bloon_boost` supports all offensive `category == "Bloon"` powers (including `BloonPower_QuickShot`, preferring `*Boost` in Boosts-Only), `player.py` widens R11+ readiness promote to 3 payouts vs `>= $3,000` cash or non-standard Bloon power, and `react.run` activates opponent defensive powers proactively on sent MOAB-class bloons.

## Validated Benchmark Progression (`main`)

| Stage | Commit | 36-Game Triage Score | Triage W/L | Triage `push_vis` | 277-Game Full Score | Full Main W/L/D | Full `push_vis` | Full Cuts | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Baseline `main` | `1b22aeba` | 0.5 | 8W / 0L | 5 | — | — | — | — | — |
| Wave 1–2 structural merge | `4b350c9e` | 10.0 | 16W / 0L | 4 | — | — | — | — | — |
| Layer 3 GP-UCB tuned | `720bb9d6` | 10.5 | 18W / 0L | 5 | 69.0 | 87W / 0L / 62D | 12 / 64 | 57 | 0 |
| Layer 4 ZOMG RBE + power gate | `4f378c72` | 12.0 | 18W / 0L | 4 | 70.0 | 88W / 0L / 61D | 12 / 64 | 53 | 0 |
| Layer 5 `kill` `base_hold` cache | `95306259` | 12.0 | 18W / 0L | 4 | 71.0 | 89W / 0L / 60D | 12 / 64 | 49 | 0 |
| **Layer 6 anti-spam + powers + tx lock** | **`feb20298`** | **13.5** | **18W / 0L** | **3** | **80.0** | **98W / 0L / 51D** | **12 / 64** | **39** | **0** |

Live-session subset inside the 277-game full suite (`main@feb20298`): **28W / 0L / 8D** across all 36 live seats (`r15_total_money_6s = 1247.75`, `p95_slowest_think_s = 7.20 s`). Full `tools/smoke.py` passes 4/4 (`import`, `maps`, `game`, `live replay`).

## Evaluated & Rejected Approaches (Do Not Re-Introduce)

- **Pure-NumPy PPO policy replacement (`tools/net_lib/ppo.py`)**: End-to-end neural policy replacement underperforms exact forward-model planning; keep `tools/net_lib/` only as a benchmark harness dependency (`fast_eval.py` uses `net_lib.ppo.checks` and `net_lib.data.PASSIVE`).
- **GPU-trained MLP fork surrogate (`q/cloud_ml`)**: Regressed triage to `-21.5` (`4` main losses, `5` `push_vis` deaths). Exact deterministic forward-model pruning beats learned fork pre-ranking.
- **Un-netted farm reserve (`q/surplus_zomg` reserve netting)**: Lowered push deaths to `1–2` but cut main wins from `16` to `10` and slowed R15 economy from `1237` to `1070 $/6s`. Keep only its ZOMG RBE visibility and on-track power gating.
- **3-payout readiness promote + coarse `_defense_reserve` cache**: Regressed triage from `12.0` to `3.5` (`1` main loss on `DUEKKBG/1`, `5` `push_vis` deaths). Keep 2-payout promote.
- **Lossless `_readiness_threats` cache**: Verified exact fork-count equivalence on equal-work P7 runs (`4528` and `3777` forks) but delivered only `3.2%` wall-time reduction (`622.0 s` vs `601.8 s`); discarded as not worth the state complexity.

## Remaining Offline & Live Targets

1. **Wave 4 Live Arena Escalation**: See `wave4.md` for macOS build, smoke, arena escalation (`Yellow` -> `ZOMG`), and post-match reading (`tools/match_reading.py`, repaired for `plan/1` joins and camo/regrow send pricing).
2. **Remaining 12/64 `push_vis` deaths**: Concentrated in R13 P2 (`5`), R13 P3 (`3`), R23 P6 (`3`), and R13 P1 (`1`).
3. **Remaining 49/277 wall-clock cuts**: Primarily late-round `react.reserve`/`defend` and `react.kill` rollouts (`P7` holds to R28 cap in `300–321 s` when given `600 s`).
