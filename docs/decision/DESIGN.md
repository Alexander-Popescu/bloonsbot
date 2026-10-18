# Decision layer (`bloonsim/decision/`)

Status: first version, 2026-10-14; horizon/unresolved/visibility fixes 2026-10-17 (strategic review 2 §2.1, §2.3).
Scope: BTD Battles 1, Assault, Boosts Only, the simulator as world model.

## 1. Idea

Winning is decided by three things (strategic review §4.6): never dying to a rush the opponent can afford, killing
the opponent as soon as they cannot hold a rush we can afford, and out-ecoing them in between. The first two are
exact questions for the simulator; the third is what the tuned scripted plan already does. So the search player is
the `meta` `ScriptedPlayer` plan (reflex layer and fallback) steered by fork-rollout searches:

```
             Observation (+ SEND_STARTED on our own track)
                      |
        OpponentModel (cash/income ledger)          belief = scrubbed clone of the match
                      |                                      |
   +------------------+------------------+-------------------+
   | threat check (every 4 s)            | kill check (every 3 s, when we have cash)
   |  opponent's affordable rushes       |  our affordable rushes vs their board,
   |  (6 s horizon, cash upper bound)    |  their lives x (1 + margin), their Tower Boost
   |  vs our board, our Tower Boost      |  reacting -> cheapest lethal (refined)
   |  -> breaks?  -> fix search:         |
   |   plan prefixes, single upgrades,   |
   |   new towers vs worst 2 rushes      |
   +------------------+------------------+
                      | results apply latency_ticks (0.5 s) later
              orders: defence order (buy ASAP, eco paused)
                      kill order (send rush + Bloon Boost, hold cash)
                      danger (no fix: eco paused until the next check)
                      |
        base plan (meta): build order, eco, scheduled rushes, powers, bananas
```

### Fork horizon and the unresolved verdict (2026-10-17)

Each rush fork (`analysis.coverage.rush_job`) runs until its stop condition (first leak beyond the tolerance, a
death, or "cleared": every send bought and spawned and no rush bloon or child left) or until its horizon:

```
horizon = rush start + spawn span (queue back to back) + max(sim_s, cross x 1.1 + 2 s)
cross   = max over the rush's bloon types and all their descendants of
          (defender's sent route length) / (engine speed at the defender field's round)
          (Bloon Boost: x1.2 for 12 s from the spawn, base speed after)
```

`sim_s` is `threat_sim_s` (15 s) or `kill_sim_s` (30 s) and is only a floor now. Engine speeds are
`BaseSpeed x 9/14 x (SpeedMultiplier + 0.05)`: a red moves 47.25 px/s, not 70, so even a red needs 22 s for Park's
1046 px sent route; a BFB (13.5 px/s) 77 s, a ZOMG (10.35 px/s) 101 s. On Park the tail after the last spawn is
26 s for reds/pinks/ceramics (their slowest descendant is the red), 87 s for a BFB, 113 s for a ZOMG. Before the
fix the tail was 15 s (threats) / 30 s (kills), so BFB and ZOMG threats ended with the blimp still on the track,
were judged held, and blimp kills were never found by the search.

A fork that still ends at its horizon with rush bloons alive, queued, in flight or unsent is **unresolved**
(`ForkResult.resolved` False). The search treats it conservatively:

* threat check: an unresolved fork **fails** (`Evaluated.unresolved`, counted in `ThreatReport.unresolved`);
  failing threats rank deaths first, then real leaks, then unresolved forks; `fix_search` applies the same rule (a
  candidate that leaves a threat unresolved does not hold it) and one score for baseline and candidates (lives lost
  + 10000 if dead + 1000 if unresolved);
* kill check: an unresolved fork is **not lethal** (unchanged) and counted in `KillReport.unresolved`. The "already
  dying" baseline (no rush) keeps the `kill_sim_s` horizon, so natural rounds far ahead do not cancel a kill.

With the crossing-time horizon an unresolved fork needs bloons slower than their free-path speed (slows, glue,
blockers); the next step is to escalate it (a longer fork or a surrogate) rather than fail it (ROADMAP Phase B/D).

## 2. Modules

| Module | Role |
|---|---|
| `config.py` | `SearchConfig`: work budgets (forks, horizons), margins, periods; presets and `"name,key=value"` overrides |
| `opponent.py` | `OpponentModel`: replays the economy on observable facts (payout ticks, visible towers/upgrades/sells, sends that start on our track, farm bananas per round) -> `cash_est`, `income_est`, bounds |
| `belief.py` | `build_belief`: clone of the true state with every hidden item replaced (opponent cash/income -> model bounds; opponent lives -> last observed value; opponent power trackers -> derived from the activations seen; unseen queued/in-flight sends, Bloon Boost in flight and opponent pending actions removed) |
| `executor.py` | `Rollout` (ForkJob + cash for a candidate purchase + lives multiplier), `InlineExecutor`, persistent fork-start `PoolExecutor` |
| `search.py` | `threat_check`, `fix_search`, `kill_check` (pure functions of a belief state) on top of `analysis.sends.affordable_rushes` and `analysis.coverage.rush_job` |
| `player.py` | `SearchPlayer(LineMixin, ScriptedPlayer)`: thinks, virtual latency, orders, defence candidate generation, reports; with `SearchConfig.planner` the plan is a searched line (§7) |
| `lines.py` | `Line`: the parametrised eco/build line (eco windows, build steps with round/cash triggers and book slots, boost policy), the scripted-strategy converter, JSON, `LinePlayer` / `LineMixin` (§7) |
| `planner.py` | line evaluation against the opponent's best response, line search per map, regression gate, in-match `Planner` (§7) |
| `arena.py` | player specs, parallel tournaments, summaries |
| `latency.py` | wall-clock latency of thinks / act() with the worker pool |

## 3. Information rules

The player decides on the `Observation` plus the belief state. The belief keeps only what a player can see or
derive: both boards, round timers, our own state. Opponent values a player sees only through the HUD come from
the `Observation`, through the opponent model, never from the true state (2026-10-17):

* **Opponent lives**: `VisibilityConfig.opponent_lives` is now `EXACT` by default (the client HUD shows both
  players' lives bars; verify in-game). `OpponentModel.lives` keeps the last observed value; the belief and the
  kill check's skip signature (`SearchPlayer._kill_signature`) use it. If a configuration hides the lives, the
  belief falls back to the starting lives (an upper bound: kills look harder, never easier).
* **Opponent powers**: activations are visible (banners, `opponent_power_activations` EXACT, `power_activated`
  events), cooldowns are not (`opponent_power_state` stays HIDDEN). `OpponentModel` records each activation;
  `OpponentModel.power_state` replays the tracker rules (initial MaxCooldown x 0.5, float32 `elapsed += dt` until
  the cooldown, reducers from the visible board, reset on use) and the belief's opponent trackers are set from it
  (identical to the true trackers in a meta-vs-meta check, 27 samples to round 14).

The opponent model reads one fact beyond the `Observation`: `SEND_STARTED` events on our own field (bloons
physically appearing on our track; a live bot gets the same from perception and the known natural round
schedule). Simplifications kept: opponent tower targeting and bloon health are not scrubbed; the opponent's board
is read from its authoritative field, not a lagging mirror (`UnknownsConfig.network_latency_s` = 0).

Measured model error (meta opponent): cash mean abs error ~30-60 $, income ~1-3 $/payout; the estimate is an
upper bound except for the timing of sends still in the queue (covered by the 10% + 100 $ margin).

## 4. Determinism and latency

Work budgets are counted in forks and simulated ticks. A think launched at tick t runs on the belief of tick t and
its result applies at `t + latency_ticks` (default 30 = 0.5 s); the base plan acts every 6 ticks in between, so the
bot acts at least every 0.1 s. Results do not depend on wall time: tournaments run thinks inline, many matches in
parallel; `latency.py` measures the same thinks on the persistent pool.

## 5. Results (2026-10-16, seed 1, both sides = as player 0/host/left and as player 1)

**These tables are not evidence.** Scripted matches are deterministic: seeds 1 and 2 gave identical results, so
each row is one deterministic outcome per (map, side) with zero variance, and the 10 games per row are 5 maps x 2
sides, not samples. A 6-4 vs 5-5 difference cannot rank configurations. They were also measured before the
horizon fix of §1 (blimp threats were judged held, blimp kills never found) and before lives/powers came from the
Observation. Stochastic evaluation (decision jitter, reaction delay, model noise, map and side stratification)
with sequential tests (SPRT / Elo with confidence intervals) is Phase B item 5 of `docs/ROADMAP.md`; until then the
rows below are a record of what was run, not a ranking.

**vs `meta`, 5 competitive maps (park, the_rift, offside, shipwreck, hydro_dam), 10 games per row**

| SearchPlayer config | W-L | Note |
|---|---|---|
| baseline: meta vs meta | 50% by symmetry (player 0 wins 38%) | 10 maps x 2 seeds |
| v1: break tolerance 3% of lives, kill margin 0.35 | 3-7 | over-defends: 20-33 defence orders, ends 100-250 income behind |
| v2: tolerance 30%, plan-step discount, kill baseline, margin 0.35 | 5-5 | |
| v2 + save-for-kill (20 s) | 4-6 | |
| **v2 + kill margin 0.15 (= default)** | **6-4** | park 2-0, the other four maps 1-1 each |

Default on swamp (not in the five): 0-1. Meta on the other four maps was not run (time cap; one game takes
10-30 min with inline thinks).

**vs the rest of the pool, default config, 10 maps x 2 sides (`docs/decision/results/res_final.jsonl`)**

| Opponent | SearchPlayer | meta (baseline) |
|---|---|---|
| easy | 20-0 | 20-0 (2 seeds: 40-0) |
| pool:meta_v0 | 20-0 | 40-0 |
| pool:early_rush | 20-0 | 40-0 |
| pool:greedy_farm | 20-0 | 40-0 |
| pool:eco_rush | **16-4 (80%)** | 29-11 (72%) |

Losses: cards 2, swamp 2 (all vs eco_rush). The first five-map run of v1 had 9-0-1 vs eco_rush.

**Latency** (`python -m bloonsim.decision.latency park meta 12 15`, 15-worker pool, park vs meta to round 13):

| | p50 | p95 | max |
|---|---|---|---|
| act() (reflex layer, every 0.1 s) | < 0.1 ms | < 0.1 ms | (= the think it launches) |
| think (threat check or kill check) | 0.44 s | 1.29 s | 1.33 s |
| threat think mean / kill think mean | 0.59 s / 0.41 s | | |

19 of 55 thinks exceeded 0.5 s: a failed threat check runs a second pool batch (the fix search, 7 candidates x
2 threats). Tournaments apply results after 30 ticks (0.5 s), so they are slightly optimistic for fix searches
(real latency up to ~1.3 s). Inline (tournament) thinks cost 1-10 s CPU each; a search-vs-meta match takes
10-30 min in one process. `SearchConfig.strip_other` (preset `fast`) makes forks 2.4x cheaper but its win rate
was not measured.

Opponent model error (hidden cash/income, vs the true values; diagnostics only): cash mean abs error 20-90 $
(mean +10 to +60 $: an upper bound as designed), income 1-3 $/payout.

## 6. Limits and next steps

What comes next is planned in `docs/ROADMAP.md`: Phase B (decision fixes without engine work: checkpoint threats,
more reactions and a boost policy consistent between fork and reflex layer, the rest of the information fixes,
stochastic evaluation) and Phase D (training: hold-table surrogate, league, RL). Source:
`docs/review/strategic_review_2.md` §2.1-2.3 and §3.

* Done 2026-10-17 (Phase B items 1 and part of 4): horizon from the slowest bloon's crossing time, the unresolved
  verdict (failing threat, non-lethal kill, both counted), the "rush gone" stop (`stop="death"`/`"first_leak"`
  already end on "cleared"), opponent lives (HUD, `EXACT` default) and power trackers (activations + cooldown
  rules) from the Observation.
* Unresolved forks fail instead of escalating: on boards that slow blimps (glue, ice) the crossing-time horizon
  can still be too short and the threat check over-defends. Next: escalate (longer fork, or the Phase D
  surrogate). Longer horizons also make blimp forks 3-6x longer (a BFB fork on Park: ~95 s simulated).
* Still privileged or optimistic (Phase B item 4): no lagging mirror of the opponent's field and no latency
  distribution; sends queued against us are removed from the belief and unpaid in the ledger; banks and village
  discounts are unmodelled.
* One ply (review §2.2): no checkpoint threats ("they bank until round r"), no reaction but Tower Boost in the fork,
  which fires it at first spawn while the scripted layer may withhold it; tolerance is 30% of *current* lives, so
  consecutive acceptable leaks compound.
* The threat model is worst case (the opponent spends its whole cash bound on the best rush). Against the scripted
  meta, which ecos constantly, this still buys defence that is never tested; tolerance 30% of lives is the
  current compromise. An opponent-type prior (how much of its cash an opponent actually puts into rushes) is the
  biggest lever left.
* Defence candidates include fresh 0/0 towers, which are poor value; restricting extras to upgrades is untested.

* The opponent's reactions inside a fork are only Tower Boost; purchases during our rush are covered by the lives
  margin, not modelled. Next: a small opponent policy prior (from replays / the pool) in the rollouts.
* Threats are homogeneous rushes (one variant x n, optional boost); mixed rushes and multi-wave pressure are not
  searched.
* The economy layer was the meta plan's eco; the planner (§7) replaces it by a line searched against the
  opponent's best response (flag `SearchConfig.planner`).
* Opening: the base plan's opening; a per-map opening book chosen by self-play tournaments is the next step.
* Self-play / training: tune `SearchConfig` (margins, horizons, periods) by tournaments; learn a value surrogate
  for the hold/kill forks (strategic review §3.11) to cut think cost 10-100x; learn opponent type priors.

## 7. Planner (2026-10-18, branch `dec-plan`)

No scripted play between threats. The bot checks (a) whether an affordable rush kills the opponent now (kill
finder), (b) whether the opponent can break the board now or at a checkpoint and what holds it (vulnerability
finder, checkpoint reserve), and (c) otherwise plays the **eco/build line found by search** against the opponent's
best response. The planner is (c). Code: `decision/lines.py` (format, converter, execution), `decision/planner.py`
(evaluation, search, gate, in-match `Planner`); stored lines: `decision/plans/<map>.json`; tests:
`tests/decision/test_planner.py`.

### 7.1 Line format (`lines.Line`)

| Part | Fields | Executed by |
|---|---|---|
| eco windows `EcoWindow(from_round, policy, reserve)` | window i applies for `from_round_i <= round < from_round_{i+1}` (the first from 0); `policy` = `EcoPolicy` (send choice, `start_round`/`stop_round`, `min_eco_per_dollar`, `max_income`, `enabled`); `reserve` = cash eco leaves untouched | `LineMixin._eco` swaps `cfg.eco` / `cfg.eco_reserve` per window |
| build steps `LineStep` | the `BuildStep` fields (kind, tower, ref, path, `min_round`, `by_round` = urgent from then on, spot policy, explicit position) plus `min_cash` (a non-urgent step waits for that much free cash) and `book_slot` (the k-th opening-book spot of its tower type on the player's side: positions come from the map's placement candidates, side-independent) | `LineMixin._build`, `LineMixin.reset` |
| boost policy | `base.tower_boost`, `base.red_hot_spikes` (`PowerPolicy`) | `ScriptedPlayer._powers` |
| the rest | `base`: reactive defence, bananas, queue limits, scheduled rushes (the planner's lines carry none: kills are the kill finder's) | `ScriptedPlayer` |

`line_from_config(cfg)` turns any scripted strategy into a line (one window, its steps); `line.to_config() == cfg`
for `meta` and `easy`, and the converted meta line played by `LinePlayer` issues exactly the scripted player's
action stream in a headless C++ match (test). So `meta` is the search's initial point, not the policy. Lines are
frozen data compared by equality (never hashed) and round-trip through JSON (`line_to_dict` / `line_from_dict`).

### 7.2 Evaluation: worst case against the best response (`planner.evaluate_lines`)

Three trajectories per (line, map), whole matches to round 30 on the strict C++ engine (`fast.Rollout(...,
require_native=True)`; forks inside `strict_native()`; any Python tick is a `PlanError`), the line as player 0:

| Trajectory | Opponent | What it measures |
|---|---|---|
| `adversary` | `meta` with its scheduled rushes; at each checkpoint of the docs/strategy/02 calendar (4, 8, 10, 12, 13, 15, 18, 20, 22) the opponent's **best response** is searched | survival (hard constraint), eco advantage, win |
| `mirror` | the same line | win (side asymmetry) |
| `eco` | `eco_greedy_line()`: meta without rushes, eco from round 2 to the end | eco advantage, win |

Checkpoint best response (`checkpoint_check`): the adversary's cash bound is what it could hold at the checkpoint
had it banked since `bank_rounds` (2) rounds earlier: `analysis.eco.max_cash_at` from the state of that round (eco
sends allowed when they pay back by the checkpoint; farm/bank inflows not counted, see limits), never less than its
real cash. Every affordable rush (`adversary_rushes`: today `analysis.sends.affordable_rushes`, 6 dominant variants,
the 2 largest also boosted, 6 s horizon) is forked against the line's board (`analysis.coverage.rush_job`, horizon
from the slowest bloon, Tower Boost reacting) and the line reacts with **purchases**: `reaction_buys` submits its
next open build steps (economy towers skipped, in order, at most 4) that its cash pays for, 1 s after the rush
starts. That is what the line player's reactive defence does on a leak, and it is how cash kept in reserve counts.
A checkpoint is broken when the worst rush kills the line, costs more than 30 % of its lives, or is unresolved at
the horizon (the `decision.search` rules). A checkpoint not reached because the line died is broken.

Score (`LineEval.key`, lexicographic): broken checkpoints, their violation (lives lost beyond the tolerance, at
least 1 per broken checkpoint, a death = lives + 1: the gradient toward feasibility), eco advantage (`cash + 20 x income`
of the line minus the opponent's at rounds 13/22/30, mean over the adversary and eco trajectories), win rate over
the three trajectories (a lives lead at the round limit counts as a win).

Cost (park, meta line, one process, machine idle): adversary trajectory 8.3 s (match 6.2 s + 67 forks, 102k fork
ticks), mirror and eco 6.2 s each: about 21 CPU-s per line evaluation.

### 7.3 Search (`planner.search_lines`)

(1 + 8) local search per map, all maps' mutants in one pool batch per generation, deterministic for a seed
(`random.Random`). Mutation operators (`mutate`): eco reserve of a window starting at a calendar round, eco start
round, eco on/off for a window, round triggers (`min_round` +-1, deadline +-1) and `min_cash` of a step, swapping
the book slots of two place steps of a type, and (wide search) block shifts: a run of 2-16 consecutive steps one
round earlier or later (steps are bought strictly in order, so moving one late step alone rarely changes the
board). A mutant replaces the incumbent only when its key is strictly smaller. The result per map is saved with its
evaluation and the evaluation config in `decision/plans/<map>.json`.

`python -m bloonsim.decision.planner search park,the_rift [--wide] [--generations N --pop N --workers 8]`,
`... eval park,the_rift` (meta line and stored line), `... gate park,the_rift [--strict]`.

**Step 1, small search (2026-10-18): eco cadence + the first three build steps**, park and the_rift, 6
generations x 8 mutants per map (98 line evaluations in 481 s on 8 workers with the machine at load ~45 of 16
cores: 12 lines/min). Worst rush per checkpoint and lives lost (tolerance 45 of 150):

| Checkpoint | park, meta line | park, searched | the_rift, meta line | the_rift, searched |
|---|---|---|---|---|
| 4 | 6xBlue, 0 | 6xBlue, 0 | 6xBlue, 0 | = |
| 8 | 7xWhite+r, 43 | 7xWhite+r, 43 | 8xPink, 0 | = |
| 10 | 7xWhite+r+boost, 18 | 8xPink, 0 | 8xPink, 0 | = |
| 12 | 6xLead+c+r, 47 **broken** | 6xLead+c+r, 48 **broken** | 6xLead+c+r, 49 **broken** | = |
| 13 | 5xZebra+c+r, 49 **broken** | 6xLead+c+r, 48 **broken** | 6xZebra+c+r, 58 **broken** | = |
| 15 | 4xCeramic+c+r, 111 **broken** | 6xLead+c+r, 48 **broken** | 4xCeramic+c+r, 108 **broken** | = |
| 18 | 3xMOAB, 7 | 4xCeramic+c+r, 38 | 3xCeramic+c+r, unresolved **broken** | = |
| 20 | 4xBFB, 146 **broken** | 2xBFB, 53 **broken** | 6xMOABGroup, 53 **broken** | = |
| 22 | 3xBFBGroup+boost, 137 **broken** | 3xBFBGroup, 50 **broken** | 1xZOMG, dead **broken** | = |
| eco advantage | 579 | 1747 | 2118 | 2118 |

The meta line (without rushes) is broken at 5 (park) / 6 (the_rift) of 9 checkpoints by a two-round bank; the
eco cadence and the opening alone do not fix that. On park the search kept the breaks but made them much smaller
(worst 146 -> 53 lives) and tripled the eco advantage (eco window from round 8 keeping $50, back to no reserve from
round 15, the original opening); on the_rift no mutant beat the meta line in 6 generations. (This run's key did not
yet have the violation term, so "smaller breaks" was a side effect, not the objective.)

WIDE_PLACEHOLDER

### 7.4 In-match use (`Planner`, `SearchConfig.planner`, preset `planner`)

`SearchPlayer` is `LineMixin + ScriptedPlayer`. With `SearchConfig.planner` (default off: the scripted base plan,
the old path) `Planner.attach` gives it the map's stored line (else the base strategy as a line; preset `planner`
drops the scripted rushes) before the step state is built. Between threat checks the next action comes from the
line (eco windows, triggers, book slots). When a threat check fails, `Planner.on_unsafe` re-plans instead of
following the script: a fix made of the line's next open steps (the fix search's plan prefixes, one pool batch of
`fix_candidates x fix_threats` forks at decision cadence) becomes a line change, those steps due now (their cost is
reserved and eco stops until they are bought); no fix: the current eco window keeps the next two steps' cost in
reserve until the next checkpoint round (replacing the blanket eco pause). Extra purchases (an upgrade off the
line, a new tower) stay defence orders. Every change is logged in the decision trace (`orders`, `report()["plan"]`).
Arena specs: `search:planner` (searches on, line between threats), `search:off,planner=1` (the stored line alone,
no thinks), `search:default` (unchanged scripted path).
`Planner.reserve_fn(obs)` / `LineMixin.line_reserve_fn` is the hook for the checkpoint reserve schedule
(`decision.checkpoints.reserve_schedule`, agent dec-belief): an extra reserve applied to every window.

### 7.5 Coordination and limits

* `adversary_rushes` is a stub until `decision.rushes.enumerate_sends` (agent dec-kill) lands: it calls it when
  importable (`enumerate_sends(state, sender, gd, cash=, income=, horizon_s=, max_variants=, boosted_top=)`), else
  homogeneous rushes per dominant variant. Mixed rushes are therefore not in the adversary yet.
* The line's reaction in the fork is Tower Boost (at first spawn) plus buying its next steps; no Red Hot Spikes,
  sells or targeting (B3, agent dec-vuln). The adversary banks visibly but the line does not react to the bank.
* Banked cash bound: farm and bank inflows during the bank window are not counted (`max_cash_at(inflows=None)`:
  `engine_inflows` runs on the Python engine); the meta opponent has no farm before round 17.
* One seed, player 0 only; deterministic matches, so per-line scores have no variance estimate (B5).
* The ROADMAP gate on tuning applies: the economy (A2-A10) is unverified, so stored lines are provisional and must
  be searched again after A2-A10.
