# Decision layer (`bloonsim/decision/`)

Status: first version, 2026-10-14. Scope: BTD Battles 1, Assault, Boosts Only, the simulator as world model.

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

## 2. Modules

| Module | Role |
|---|---|
| `config.py` | `SearchConfig`: work budgets (forks, horizons), margins, periods; presets and `"name,key=value"` overrides |
| `opponent.py` | `OpponentModel`: replays the economy on observable facts (payout ticks, visible towers/upgrades/sells, sends that start on our track, farm bananas per round) -> `cash_est`, `income_est`, bounds |
| `belief.py` | `build_belief`: clone of the true state with every hidden item replaced (opponent cash/income -> model bounds; unseen queued/in-flight sends, Bloon Boost in flight and opponent pending actions removed) |
| `executor.py` | `Rollout` (ForkJob + cash for a candidate purchase + lives multiplier), `InlineExecutor`, persistent fork-start `PoolExecutor` |
| `search.py` | `threat_check`, `fix_search`, `kill_check` (pure functions of a belief state) on top of `analysis.sends.affordable_rushes` and `analysis.coverage.rush_job` |
| `player.py` | `SearchPlayer(ScriptedPlayer)`: thinks, virtual latency, orders, defence candidate generation, reports |
| `arena.py` | player specs, parallel tournaments, summaries |
| `latency.py` | wall-clock latency of thinks / act() with the worker pool |

## 3. Information rules

The player decides on the `Observation` plus the belief state. The belief keeps only what a player can see or
derive: both boards, both lives (HUD), opponent power uses (activation banners + known cooldowns), round timers,
our own state. The opponent model reads one fact beyond the `Observation`: `SEND_STARTED` events on our own field
(bloons physically appearing on our track; a live bot gets the same from perception and the known natural round
schedule). Simplifications kept: opponent tower targeting and bloon health are not scrubbed.

Measured model error (meta opponent): cash mean abs error ~30-60 $, income ~1-3 $/payout; the estimate is an
upper bound except for the timing of sends still in the queue (covered by the 10% + 100 $ margin).

## 4. Determinism and latency

Work budgets are counted in forks and simulated ticks. A think launched at tick t runs on the belief of tick t and
its result applies at `t + latency_ticks` (default 30 = 0.5 s); the base plan acts every 6 ticks in between, so the
bot acts at least every 0.1 s. Results do not depend on wall time: tournaments run thinks inline, many matches in
parallel; `latency.py` measures the same thinks on the persistent pool.

## 5. Results (2026-10-16, seed 1, both sides = as player 0/host/left and as player 1)

Seeds 1 and 2 gave identical results in the baseline run (the scripted matches are deterministic), so the
variation comes only from maps and sides. Samples are small: treat the meta rows as indications, not proofs.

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

**vs the rest of the pool, default config, 10 maps x 2 sides (`scratch/res_final.jsonl`)**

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

* The threat model is worst case (the opponent spends its whole cash bound on the best rush). Against the scripted
  meta, which ecos constantly, this still buys defence that is never tested; tolerance 30% of lives is the
  current compromise. An opponent-type prior (how much of its cash an opponent actually puts into rushes) is the
  biggest lever left.
* Defence candidates include fresh 0/0 towers, which are poor value; restricting extras to upgrades is untested.

* The opponent's reactions inside a fork are only Tower Boost; purchases during our rush are covered by the lives
  margin, not modelled. Next: a small opponent policy prior (from replays / the pool) in the rollouts.
* Threats are homogeneous rushes (one variant x n, optional boost); mixed rushes and multi-wave pressure are not
  searched.
* The economy layer is the meta plan's eco; no eco/defence deferral search yet (`analysis.eco.latest_safe_buy`
  is the tool for it).
* Opening: the base plan's opening; a per-map opening book chosen by self-play tournaments is the next step.
* Self-play / training: tune `SearchConfig` (margins, horizons, periods) by tournaments; learn a value surrogate
  for the hold/kill forks (strategic review §3.11) to cut think cost 10-100x; learn opponent type priors.
