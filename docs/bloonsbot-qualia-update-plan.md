---
qualia: writeup
---

# bloonsBot Repository Audit, Training Retrospective, and Qualia-Integrated Update Plan

## Summary

`bloonsBot` is a deterministic game simulator, live memory-reading harness, and real-time bot for Steam *Bloons TD Battles 1* (v6.24, Assault and Boosts Only ruleset). Across 3,388 commits from 2026-10-09 through 2026-11-29, the project built a reverse-engineered Python and C++ simulator whose own-field replay matches live game lives with 0.000 mean error across 182 rounds [[claim:C-e9c2a863f921]], tested eight distinct bot-building and training paradigms, and converged on a general fork-based decision engine playing a fixed tower loadout (Banana Farm, Bloonchipper, Monkey Apprentice) with three fixed powers (Tower Boost, Bloon Boost, Red Hot Spikes).

On verified benchmarks, the fork-based decision engine outperforms every learned baseline attempted so far, including an eight-round DAgger imitation network and multiple Proximal Policy Optimization (PPO) self-play runs [[claim:C-8511014e20ec]]. The active `main` branch stands at 110 wins, 0 losses, and 39 draws on the 149-game main offline benchmark, 25 deaths out of 64 games on the push defense stress test, and 21 wins with 1 loss across 22 Phase 5 live matches [[claim:C-e5af00e242d8]].

Three verified gaps block reliable high-arena play:

1. **Unvalidated arena difficulty**: All 22 Phase 5 live matches ran in Yellow Stadium, an entry-level arena, rather than ZOMG Superdome rooms, leaving late-game scaling and high-rank counter-rushing untested in live play [[claim:C-b0db259a6cf6]].
2. **Misaligned offline benchmark gates**: The offline economy target measures eco income only while omitting Banana Farm output, the push stress test injects rush cash 12 to 48 ticks before sending with no advance visibility, and the 3,600-tick defense fork cap hides intact ZOMGs [[claim:C-13b0a2a7eec4]].
3. **Four concrete decision-model defects**: Optimistic 50-tick action pacing in forks versus 67 to 117 ticks live, farm-netted defense reserves letting unsellable eco sends drain liquid cash to zero, costliest-first opponent upgrades instead of camo detection inside kill forks, and Tower Boost spent prematurely on non-holding ZOMG lines [[claim:C-a20f4ff8d004]].

This report separates verified repository evidence from proposed future work and lays out a staged, offline-first update plan that integrates Qualia runtime tables, constrained metric definitions, the parallel Idea Graph, live W&B metric tracking, Knowledge Graph provenance, and repeatable post-match Routines and Dashboards.

---

## 1. Repository Architecture and Current State (Verified)

The active bot and supporting tooling live under two top-level packages, `bloonsim/` and `tools/`, with archived experiments preserved under `archive/` and over 300 historical git worktrees retained under `wt/`.

- **Deterministic Simulator (**`bloonsim/engine/`**, **`match/`**, **`cpp/`**, **`fast/`**)**: A Python reference engine paired with compiled C++ hot loops (`_ccore`) and a full-tick native engine (`_cfull`, accessed through `Rollout`). Binary reverse engineering via IDA Pro verified 1,273 gameplay functions. An audit of the bot's late-game towers (Bloonchipper 3/x, 4/x, x/4; Monkey Apprentice 2/2, 2/3, 2/4) found zero confirmed simulator-versus-live constant errors, and own-field replays of ten live sessions reproduced the lives timeline with 0.000 mean lives difference across 182 rounds [[claim:C-e9c2a863f921]]. A minor replay cash mismatch (+$60 from banana claim timing) has staged, uncommitted fixes in `wt/p5_simfix2` (`bloonsim/trace/inputs.py`, `round_seed.py`, `tools/exact_own_field.py`).
- **Active Decision Engine (**`bloonsim/decision_core/`**)**:

  - [[file:bloonsim/decision_core/map_spots.py]]: Computes legal Banana Farm packing coordinates and track-coverage defense coordinates dynamically from any map's placement mask at match start, eliminating missing-map crashes on arenas such as `marsh`, `leaky_pipes`, `temple`, and `interchange`.
  - [[file:bloonsim/decision_core/plan.py]]: Defines `Params`, the single frozen dataclass holding all decision constants (life floor, reserve parameters, margin multipliers, retention weights, and fork limits).
  - [[file:bloonsim/decision_core/player.py]] (`PlanPlayer`): Coordinates periodic thinks (every 60 ticks, or 15 ticks under danger), payback-time economy allocation (`_choose_eco_action`), threat-readiness reserve (`_defense_reserve`), and an asynchronous background `KillJob` thread for lethal rush verification.
  - [[file:bloonsim/decision_core/react.py]]: Runs forward-model simulator forks (`run`, `defend`, `reserve`, `kill`, `_answer`) to evaluate defense answers scored by tower retention value, multi-action emergency sell-and-buy bundles, desperation counter-races, and boost-bait or guaranteed kill sends.
- **Live Memory Feed and Actuation (**`bloonsim/live/`**)**: An injected dynamic library reads exact game state from memory and submits clicks through an in-process `/btdb_input` ring. A transactional enactor verifies UI panels and board state before advancing steps.
- **Evaluation and Training Tooling (**`tools/`**)**:

  - [[file:tools/net.py]] `test`: Runs a fixed offline benchmark composed of group `a` (77 games spanning held-out human seats, seed scripts, and real-loadout scripts), group `c` (16 long passive games to round 30), group `d` (56 training human seats), and group `e` (64 push stress tests: 8 scripted rushes P1 through P8 across 8 maps against an unkillable dummy). Groups `a,c,d` form the 149-game "main" suite; group `e` forms the 64-game "push" suite.
  - [[file:tools/net_lib/]]: Pure-NumPy neural imitation and PPO self-play stack (currently frozen/inactive).
  - [[file:tools/league_lib/loop.py]]: Evolutionary parameter optimizer mutating a subset of `Params` via log-normal perturbations with paired Sequential Probability Ratio Tests (SPRT) and holdout verification [[claim:C-07102e952242]].
  - [[file:tools/ladder_lib/search.py]]: Older per-map build-order plan search (now largely bypassed after Phase 2 removed stored economy steps).
  - Live diagnostic scripts: `tools/exact_own_field.py` (simulator fidelity), `tools/react_probe.py` (fork reproduction on saved think states), and `tools/match_reading.py` (automatic match summary generator).

---

## 2. Repository History and Evolution (Verified)

Across 52 days (2026-10-09 to 2026-11-29), development passed through eight distinct phases, each documented in git history, `archive/`, and `docs/`.

| Era                                 | Dates            | Core Mechanism                                                                                                                                                                     | Measured Outcome                                                                                                                                                                                                                 |
| ----------------------------------- | ---------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1. Simulator & Replay Pipeline      | Oct 9 to Oct 18  | Python and C++ `_ccore`/`_cfull` simulator, 310 Battles TV replays, dylib recorder and memory feed                                                                                 | Deterministic simulation matching Sandbox traces to 0.01 px and reaching ~50k ticks/s on late boards.                                                                                                                            |
| 2. SearchPlayer & GBM Value         | Oct 16 to Nov 7  | Online candidate-fork search (`bloonsim/search/`) with ~328 knobs, then v2 rewrite and a 223k-row GBM value model (AUC 0.69)                                                       | Live record 7 wins, 14 losses, 1 other on `search` core, dominated by actuation (9) and perception (4) failures [[claim:C-976ee286b65f]]. GBM value went 2-2 against main's 4-0 and was archived under `archive/learned_value/`. |
| 3. Table Core & Round Ladder        | Nov 7 to Nov 14  | Pruned `decision/`, moved to `TableCore` (`archive/table_core/`), fixed loadout to Farm/Chipper/Apprentice, and built round-by-round ZOMG ladder                                   | 0 wins, 2 losses live on `tables` core [[claim:C-976ee286b65f]]. Refactored codebase toward "one way for each thing."                                                                                                            |
| 4. Plan Search V2                   | Nov 14 to Nov 25 | Offline build-order search (`tools/ladder_lib/search.py`) producing per-map `plans/<map>.json` paired with live `react.py`                                                         | Only completed `snowy_castle` left round 1; static 2-farm plans starved economy and failed on unmapped arena maps.                                                                                                               |
| 5. Evolutionary League Loop         | Nov 25 to Nov 26 | Log-normal mutations of `plan.Params` evaluated with paired SPRT (`elo0=0`, `elo1=70.4`, `alpha=beta=0.05`) and holdout maps (`tools/league_lib/loop.py`) [[claim:C-07102e952242]] | Explored only 7 knobs (`tools/league_lib/params.json`) against weak seed scripts before neural training took priority.                                                                                                           |
| 6. Neural Imitation & PPO Self-Play | Nov 26 to Nov 27 | Pure-NumPy 2x256 MLP [[claim:C-a0fc63786038]] over 205 observations and 48 moves (`tools/net_lib/`), trained via 8 DAgger rounds (`corrR_6`, 1,037,854 rows) and PPO self-play     | All PPO runs failed to beat the rule bot [[claim:C-aa56c7911d95]]. `corrR_6` went 4-4 live [[claim:C-ed5e61e41a91]] and lost 4-11-1 to the improved rule bot [[claim:C-ccf963cd65f7]].                                           |
| 7. Hardcoded Trial Loop             | Nov 27           | Fast fixed-benchmark trials (`docs/league/TRIALS.md`) introducing `FARMS_AT_2`, `ECO_BY_ROUND`, `ECO_HOLD=1.0`, `LATE_SET`, and `RACE_AFTER_OURS`                                  | Lifted main benchmark from 34/0/43 to 80/0/69 and cut 4-map push deaths to 5/32, at the cost of rigid round schedules and $1,000-$3,000 idle cash.                                                                               |
| 8. `goldenPlan.md` Phases 0 to 5    | Nov 27 to Nov 29 | Replaced round tables with general rules (`map_spots`, payback economy, retention-value defense, atomic bundles, reactive kill forks) plus daily live calibration                  | Main benchmark reached 110/0/39, push deaths at 25/64, live record 21-1 across 22 Yellow Stadium matches [[claim:C-e5af00e242d8]].                                                                                               |

---

## 3. Retrospective on Training Methods and Current Methodology (Verified)

### 3.1 Why Prior ML and RL Methods Underperformed

The repository's empirical record explains why deterministic forward-model search currently outperforms end-to-end neural policies on this problem [[claim:C-8511014e20ec]].

1. **Behavior cloning and DAgger (**`corrR_6`**) inherited a weak teacher and still needed fork wrappers**: `corrR_6` was trained on 400 base bot games plus 8 correction rounds (`copyA`, `corr1`, `corr2`, `corrR_1..corrR_6`, totaling 1,037,854 decision rows) [[claim:C-ed5e61e41a91]]. Even wrapped in `NetLivePlayer` (which overrides the network with `react.defend` and `react.kill` whenever survival or lethal openings trigger), `corrR_6` went 4 wins and 4 losses live [[claim:C-ed5e61e41a91]], scored 82 wins and 8 losses on the 149-game suite, and lost 4 wins, 11 losses, and 1 draw head-to-head against the rule bot [[claim:C-ccf963cd65f7]].
2. **PPO self-play collapsed across three initialization regimes**: Pure-NumPy PPO (`CLIP=0.2`, `LAM=0.95`, `GAMMA=1.0`, `ENT=0.02`, `LR=1e-4`, `MINIBATCH=4096`) trained a two-layer 256-unit ReLU MLP [[claim:C-a0fc63786038]] against a 7-pool opponent mix (`passive` 30%, `human` 20%, `real` 17%, `self` 15%, `past` 10%, `script` 5%, `bot` 3%) [[claim:C-25ba4258e807]]. Three random-start runs (~34,000 games) recorded 0 wins in ~1,500 games against the rule bot; self-play from the imitation copy went 0 wins in 185 games; and fine-tuning `corrR_6` (`fromR6`, 3,008 games) regressed across held-out humans (8/9 to 5/11), scripts (6/1 to 4/3), and real-league opponents (10/0 to 6/2) while entropy dropped from 0.34 to 0.14 [[claim:C-aa56c7911d95]]. Four structural factors drove this failure:

   - Undiscounted (`GAMMA=1.0`) sparse win/loss credit assignment across 1,000+ decision steps up to round 45.
   - No KL divergence penalty anchoring the policy to the imitation prior during `fromR6`.
   - Fixed 205-feature vector and 48-move action space that cannot express exact spatial placements or multi-step atomic sell-and-upgrade liquidation bundles.
   - Heavy passive-opponent weight (30%) relative to strong adaptive defenders (3% rule bot).
3. **Evolutionary parameter search (**`league_lib/loop.py`**) was under-scoped**: The paired SPRT + holdout-map design is statistically sound [[claim:C-07102e952242]], but `tools/league_lib/params.json` only exposed 7 parameters and tested only against weak seed scripts, missing the Phase 2 to 4 economy, retention, and kill-response parameters.

### 3.2 Structural Flaws in the Current Phase 5 Workflow

Analysis of the Phase 5 logs and root-cause documents reveals three methodological bottlenecks that slow iteration and distort engineering decisions:

1. **Benchmark-to-reality misalignment** [[claim:C-13b0a2a7eec4]]:

   - *Eco-only income metric*: `tools/net.py:1232` records only eco income per 6 s and ignores Banana Farm output [[claim:C-dd5dc112d3e7]]. When trial `p5_c13` altered farm ranking to meet the Phase 2 income gate (reaching 577 at round 10 and 792 at round 15 versus `main`'s 408 and 527), it shrank farm count from 3.92 to 2.66 at round 15 (and from 8.0 to 2.5 at round 22) and increased push deaths from 25 to 31 [[claim:C-d383a7b89f6b]].
   - *Unannounced push cash grant*: In group `e` (`push_league.json`), the dummy opponent receives the rush cash on tick 0 of the push round and sends 12 to 48 ticks later [[claim:C-f40a7def6d28]]. Any general rule that prices threats from observable opponent wealth cannot see the push before it is already queued, forcing an artificial choice between blind over-defense and 25+ push deaths.
   - *3,600-tick ZOMG blind window*: Because `react.run` caps `sent` forks at `RUSH_TICKS = 3600` ticks and an intact ZOMG takes longer than 3,600 ticks to exit, `defend` evaluates intact ZOMGs as 0 lives lost ("holds") until a 4/2 Chipper pops the outer layer into faster children [[claim:C-b3f4079a13cc]].
2. **Four open decision-model faults driving live errors** [[claim:C-a20f4ff8d004]]:

   - *Action-pace mismatch and transaction deadline cuts (*`p5m9`* loss)*: `react.py` models panel actions at `PANEL_DELAY_TICKS = 50` ticks [[claim:C-0055b955aa51]], whereas live panel chains land 67 to 117 ticks apart (mean 80). Combined with readiness netting farm sales against one spaced rush, the bot entered round 13 without a Dragon's Breath and its 9-action emergency liquidation had its last 4 upgrades cancelled by transaction deadlines [[claim:C-915b4acf979d]].
   - *Farm-netted reserve drains cash into eco*: Subtracting farm sale value from `react.reserve` before calculating eco surplus allows unsellable eco sends to drain cash to $0 as soon as one farm stands, causing early defense waits and avoidable farm sales [[claim:C-b46bb6e521e4]].
   - *Costliest-first opponent answer in kill forks (*`p5m13`* false kill #2)*: While `p5m13` false kill #1 (unflagged Mortar `hand_aimed`) is already fixed on `main`, false kill #2 remains open because `react._answer` spends opponent cash on the costliest tier ($2,000 on an Apprentice that already sees camo) instead of cheap camo detection [[claim:C-291152dea16f]].
   - *Premature Tower Boost spending on non-holding lines*: When ZOMG visibility is fixed (`p5_c11`), `defend` burns Tower Boost and Phoenix on an intact ZOMG inside a fork that still loses thousands of lives, leaving no boost when the BFB/Ceramic children arrive [[claim:C-5ac550c360ee]].
3. **Manual tracking and serial bottlenecks**:

   - Experiment state is spread across `game_data/coord/STATE.md`, `docs/league/TRIALS.md`, `docs/league/OPEN_ISSUES.md`, `docs/RESULTS.md`, and untracked markdown notes.
   - `tools/match_reading.py` currently fails to join `dec.jsonl.gz` decision rows (printing "0 decision rows") and prices regrow rushes at plain bloon cost.
   - Live matches have stayed in Yellow Stadium (21-1 record) [[claim:C-b0db259a6cf6]], providing weak signal on ZOMG-arena opponents.

---

## 4. High-Efficiency Qualia-Integrated Update Plan (Active Execution)

This plan removes legacy `CLAUDE.md` friction (such as serial single-branch cycles, pure-NumPy-only restrictions, 8-core caps, and manual markdown tracking) and directly targets the bot's real-game underperformance using Qualia's compute, parallel Idea Graph, shared runtime tables, and modern ML tooling.

### 4.1 Compute & Iteration Efficiency Architecture

1. **Two-Tier Evaluation Funnel (**`tools/fast_eval.py`**)**:

   - **Tier 1 Triage (~60 to 120 s on 14 M3 Max cores, or ~2 to 3 min per agent at 4 workers across 4 concurrent Idea agents)**: 36 highest-signal games combining the 12 hardest recorded human seats (including every historically failing seat such as `DUDODGU/0`, `DUEKWVA/0`, `DUDOFVR/0`, `DVVHYXB/0`), 8 real-loadout opponents, and 16 visible-wealth push stress tests (`push_visible`: rush cash granted 2 rounds before `push_round` across P2, P3, P6, P7 on 4 diverse maps). Bad ideas fail in 2 minutes instead of 33 minutes.
   - **Tier 2 Full Validation (~6 to 8 min on 14 local cores, or offloaded to a Qualia cloud CPU node)**: Full 149-game main suite + 64 `push_visible` + 64 `push_legacy` games as the merge gate for winning candidates.
2. **Qualia Parallel Idea Graph (**`add_tasks(kind="idea")`**) + Rolling Frontier (**`optimize`** skill)**:

   - Run 4 independent Idea agents concurrently in isolated git worktrees (`wt/q_<slug>`), each using 4 workers (4 x 4 = 16 cores, clean saturation with zero thrashing).
   - Every Idea writes its own computed row directly to `qualia.table("bot-eval")` (`row_ids=[task_id]`) and binds its required metrics. `define_table_metric` ranks every candidate and colors the Idea Graph automatically; `create_live_figure` renders real-time scatter and best-so-far progress curves.
3. **Qualia Cloud Compute Offloading (CPU & GPU)**:

   - Provision dedicated Qualia cloud CPU nodes (`compute={"new": {"offer": "cpu-..."}}`) for high-throughput Optuna/CMA-ES parameter optimization and full-suite sweeps so local laptop cores stay free.
   - Provision a Qualia managed GPU node (`l4` or `a10g`) with PyTorch / LightGBM / Optuna / W&B for training narrow, high-ROI learned models (opponent-response predictor and fast fork surrogate) rather than pure-NumPy MLPs on CPU.
4. **Aligned Multi-Objective Metrics in **`qualia.table("bot-eval")`:

   - Primary metric: `survival_win_score = main_wins - 5.0 * main_losses - 1.5 * push_deaths_vis` (maximize).
   - Tracked secondary metrics: `main_wins`, `main_losses`, `push_deaths_vis`, `r15_total_money_6s` (eco + Banana Farm output per 6 s, fixing the eco-only distortion [[claim:C-dd5dc112d3e7]]), and `p95_slowest_think_s` (enforcing real-time live safety).

### 4.2 Direct Fixes to Bot Underperformance (Staged Execution)

#### Wave 0: Fast Eval Harness & Baseline (In Progress)

- Build [[file:tools/fast_eval.py]] with `push_visible`, `r15_total_money_6s`, `p95_slowest_think_s`, and direct `qualia.table("bot-eval")` capture.
- Run Layer 0 baseline on clean `main`, register versioned metrics (`define_table_metric`), and attach automatic live progress figures (`create_live_figure`).

#### Wave 1: Parallel Structural Fixes via 4 Qualia Idea Agents

Launch four concurrent `kind="idea"` agents in isolated worktrees targeting the verified root causes of underperformance:

1. **Camo-first opponent answer + tighter kill verification (**`react._answer`**)**: Prioritize cheapest camo detection when `_camo(sd)` is true and standing opponent towers lack camo sight, fixing false camo kills (`p5m13` t17297) [[claim:C-291152dea16f]].
2. **Two-surplus reserve netting (**`react._ready`** + **`PlanPlayer._choose_eco_action`**)**: Keep un-netted reserve for unsellable eco sends while still netting farm sale value for sellable farm purchases, stopping eco from draining liquid cash to zero before early rushes [[claim:C-b46bb6e521e4]].
3. **Interleaved sell-buy bundles + delayed Tower Boost + worst-damage readiness (**`react._paid`**, **`react._merge`**, **`react.reserve`**)**: Interleave minimal farm sales immediately before each upgrade instead of liquidating all farms up front, move Tower Boost after initial upgrades in `_merge` (so boost does not expire before Dragon's Breath lands), calibrate bundle action pacing toward measured live cadence, and test the worst-damage affordable rush (catching grouped R13 Rainbows, not just spaced Zebras) [[claim:C-915b4acf979d]], [[claim:C-0055b955aa51]].
4. **Bounded ZOMG residual-RBE visibility + on-track effective power gating (**`react.run`**, **`react.defend`**)**: Count alive sent bloons at the 3,600-tick fork cap as leaked RBE [[claim:C-b3f4079a13cc]], while restricting Tower Boost and Phoenix activations to ticks where sent bloons are on the track and the power turns a loss into a hold or prevents imminent death [[claim:C-5ac550c360ee]].

#### Wave 2: Merge Winners + Sample-Efficient Continuous Parameter Optimization

- Combine all Wave 1 winners that improve `survival_win_score` with `main_losses == 0` into a unified branch and verify on `--mode full`.
- Replace random log-normal mutations in [[file:tools/league_lib/loop.py]] with **Bayesian / CMA-ES / Optuna optimization** over the full 10+ continuous `plan.Params` vector (`LIFE_FLOOR`, `LIFE_SHARE`, `BUFFER_RUSHES`, `DEFEND_MARGIN`, `KILL_MARGIN`, `KILL_FARM_SHARE`, `BAIT_SHARE`, `RETAIN_CORE`, `RETAIN_SPARE`, `WEALTH_STEP`), streamed live via W&B + `create_live_data` + `create_live_figure`.

#### Wave 3: High-ROI ML Acceleration on Qualia GPU/CPU (Replacing Pure-NumPy MLP)

Do **not** revive end-to-end pure-NumPy PPO policy replacement [[claim:C-8511014e20ec]]. Instead, deploy modern ML (LightGBM / PyTorch on a Qualia GPU node) strictly where exact simulator forks are either slow or blind:

1. **Learned Opponent-Response Model for **`react._answer`** & **`react.kill`: Train a LightGBM / GBDT model on the 310 ZOMG replays (already in `game_data/`) to predict opponent response latency, farm-sell fraction, camo upgrade priority, and Tower Boost threshold by board state and arena tier. This directly converts draws into reliable mid-game kills and eliminates false kills.
2. **Fast Board-Survival Fork Surrogate**: Generate a large dataset of `(board_features, incoming_rush, candidate_answer) -> (lives_lost, holds)` from parallel simulator rollouts and train a fast GPU-accelerated PyTorch/LightGBM pre-ranker for `react.defend` and `react.reserve`. Screening out 70% of dominated forks cuts live think latency by 3 to 5x, enables deeper multi-step emergency bundles, and speeds up every offline evaluation run by 3 to 5x.

#### Wave 4: Live Arena Escalation via Qualia Routine & Dashboard (Requires Owner's Go)

- Register a repeatable `live-match-postmortem` Qualia Routine (`create_agent_context_item`, `item_type="pipeline"`) running `exact_own_field.py`, repaired `match_reading.py`, and `react_probe.py` into `qualia.table("live-matches")`.
- Build a live HTML Dashboard (`dashboards` skill) tracking arena graduation out of Yellow Stadium (`--arena-room`) through Rainbow Ruins, Ceramic Crucible, MOAB Pit, BFB Colosseum, and ZOMG Superdome (5 consecutive clean wins per tier) [[claim:C-b0db259a6cf6]].

---

## 5. Key Validation Gates and Remaining Uncertainties

### Hard Validation Gates

- **Code & Engine**: `tools/smoke.py` on every branch; `tests/conformance` and `tests/fast` whenever any file under `engine/`, `cpp/`, `fast/`, or `match/` changes.
- **Offline Strategy**: `bot-eval` constrained objective (`main_losses == 0`, `p95_think_ms <= 850`, non-regressing `push_deaths_visible`, `main_wins` improving).
- **Live Safety**: Owner approval before launching the game; every match trace read via the postmortem Routine before starting the next match; stop live runs immediately on any recurring actuation or perception fault.

### Open Uncertainties and Owner Decisions Required

1. **Arena Room Selection**: Live testing remains pinned to Yellow Stadium (`--arena-room`) until the owner authorizes moving to higher rooms; ZOMG win rate is therefore completely unmeasured [[claim:C-b0db259a6cf6]].
2. **Total Economy vs. Eco-Only Gate**: Replacing the Phase 2 eco-only round-15 gate (650 income) with `r15_total_money_6s` resolves the `p5_c13` farm-destruction paradox [[claim:C-d383a7b89f6b]], [[claim:C-dd5dc112d3e7]], but requires confirming that total money per 6 s is the accepted economy target.
3. **Unobservable Opponent Wealth**: On `push_league.json` (and against opponents with hidden bank/cash lag), deciding whether the bot should ever pre-buy defense against rushes the opponent cannot visibly afford remains an open trade-off between main-suite economy and surprise-rush survival [[claim:C-f40a7def6d28]].
4. **Unverified High-Tier Mechanics**: While binary reads match the simulator for Chipper and Apprentice late-game tiers, actual live game traces with a 4/x Chipper shredding a ZOMG and Monkey Farmer loadout comparisons (`OPEN_ISSUES` rows 179 and 196) have not yet been observed in live sessions [[claim:C-e9c2a863f921]].
