# Decision layer (`bloonsim/decision/`)

Status: first version, 2026-10-14; horizon/unresolved/visibility fixes 2026-10-17 (strategic review 2 §2.1, §2.3).
Scope: BTD Battles 1, Assault, Boosts Only, the simulator as world model.

## Design of record (2026-10-18)

This section is the design the decision layer is being rebuilt to; sections 1-6 below describe the current
`SearchPlayer` (the `meta` script steered by threat and kill forks) and are kept until the branches named here land.
Plan and "done when" criteria: `docs/ROADMAP.md` Phase B (items B2-B5, B7-B11).

**Goal (user, 2026-10-18).** Better than any human. No scripted play: the bot constantly takes the enemy board and
the resources available to it and determines whether any rush (with powers) would knock them out, and checks its own
vulnerabilities, as an always-on instant-win condition next to optimal play. Consequences:

* The kill check and the vulnerability check run on every decision tick (0.1 s), within a fork budget, not on a
  period (today: threat every 4 s, kill every 3 s, §1).
* The `meta` script (`bloonsim/players/strategies/meta.json`, `players/scripted.py`) is only the planner's initial
  line and a smoke-test opponent; it takes no decision.
* Strength is measured against best-response and exploiter opponents and real human play, not scripted mirrors
  (the §5 tables are deterministic single outcomes, not evidence).
* Forks run on the exact C++ engine: a clone is 12 µs, a 30 s fork 6-40 ms per core depending on the round
  (`docs/simulator/PERFORMANCE.md` §10.9, branch `cpp-perf`). Reacting in time is a perception and actuation latency
  problem (ROADMAP Phase E), not a search-speed one.

**One decision tick, in priority order:**

```
Observation (+ bloons appearing on our track)
  -> belief            cash interval, eco, banks, powers + cooldowns, queued sends, view latency
  -> kill finder       enumerate_sends(our cash, our powers)      forked vs their board, their reactions
  -> vuln finder       enumerate_sends(their cash bound, powers)  forked vs our board, our reactions
  -> reserve schedule  R(t) per checkpoint
  -> planner           next step of the searched line, no unheld hole now or at a checkpoint
  => robust kill: send it now  |  hole: close it (reaction, buy, or drop the line step)  |  else: line step
```

**Module map and contracts** (all under `bloonsim/decision/` unless noted):

| Module | Contract | Status |
|---|---|---|
| `rushes.py` `enumerate_sends` | Every send plan a sender can afford from a cash amount or interval at its unlock round: bloon type x count, camo / regrow, mixed waves, spacing, Bloon Boost, the loadout's offensive powers; prices from the send quote; cheapest first, deterministic order. Shared by the kill and the vulnerability finder. Replaces `analysis/sends.py` `affordable_rushes` (homogeneous rushes only). | in flight on branch `dec-kill` (B7) |
| `killfinder.py` | Forks each plan on the exact engine against the opponent's board from the belief; verdict kill / not kill / unresolved. A kill must hold against the opponent's reactions (the reactions policy on their side, with buys and sells up to the belief's cash upper bound). Unresolved escalates to a longer fork and is never a kill. Runs every decision tick within a forks-per-decision budget (cheapest first, stop at the first robust kill, cache by board signature); forks/s and time per decision are measured. | in flight on branch `dec-kill` (B8) |
| reactions policy | ONE policy object that both the fork's defender and the live player call: Tower Boost, Red Hot Spikes, the other loadout powers, farm sells plus emergency buys, targeting changes, abilities. Same state in, same reactions out, in the fork and in the match (today the fork fires Tower Boost at first spawn and the scripted layer may withhold it, §6). | in flight on branch `dec-vuln` (B3) |
| `vulnfinder.py` | The opponent's affordable rushes (from `enumerate_sends` over the belief's cash upper bound and their powers) forked against our board with our reactions; verdict held / not held, and for held the reaction that holds. Replaces the 30 % lives tolerance (`config.py` `threat_tolerance_frac`): a leak is acceptable only if the planner's line still holds against best response. Shares the fork budget with the kill finder. | in flight on branch `dec-vuln` (B9) |
| `belief.py` | Opponent cash as an interval from the exact income model (payouts, eco, farms, banks and interest, discounts), tightened by observed spending and inferred sends; eco; banks; powers and cooldowns from activations; queued sends kept and paid; the opponent field seen with a view latency. Invariant, tested: the interval contains the true cash at every income tick. | in flight on branch `dec-belief` (B4b) |
| `checkpoints.py` `reserve_schedule` | R(t) per checkpoint: what we must hold (cash or defence) at t so that the rush the opponent can afford by banking until calendar round r is held; built on `analysis/eco.py` `max_cash_at` / `latest_safe_buy`. Consumed by the vulnerability finder and the planner. | in flight on branch `dec-belief` (B2) |
| `lines.py`, `planner.py` | A line = the eco/build sequence (eco sends, buys, upgrades, sells, power uses, with timing) as a searched object; the `meta` script is its initial point. Hard constraint: no hole against a best-response opponent now or at any checkpoint; objective: income and board strength against the opponent's best line. Re-planned in the match when the belief or the board changes. | in flight on branch `dec-plan` (B10, B11) |
| `bloonsim/eval/`, `tools/evaluate.py` | Opponents: best-response searchers and exploiters; scripted pool only as a smoke test. Randomisation (map, side, seed, jitter, reaction delay, belief noise); Wilson / Elo CIs, SPRT, an exploitability summary. Replaces the §5 tables. | in flight on branch `dec-eval` (B5) |

Inputs from outside the decision layer: opening books, send-timing distributions, human reaction delays and opponent
priors from the replay dataset (branch `data-replays`, ROADMAP D5; priors order the search, they never license a
leak); observation and actuation latency distributions from the live-play work (branch `live-e`, ROADMAP E6), used
as the belief's view latency and the player's modelled latency.

**Rules kept from the current design:** the player decides on the Observation and the belief only (§3); work
budgets are counted in forks and simulated ticks and results apply after a modelled latency, so a match does not
depend on wall time (§4); an unresolved fork is never "held" and never "lethal" (§1).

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
| `player.py` | `SearchPlayer(ScriptedPlayer)`: thinks, virtual latency, orders, defence candidate generation, reports |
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
* The economy layer is the meta plan's eco; no eco/defence deferral search yet (`analysis.eco.latest_safe_buy`
  is the tool for it).
* Opening: the base plan's opening; a per-map opening book chosen by self-play tournaments is the next step.
* Self-play / training: tune `SearchConfig` (margins, horizons, periods) by tournaments; learn a value surrogate
  for the hold/kill forks (strategic review §3.11) to cut think cost 10-100x; learn opponent type priors.
