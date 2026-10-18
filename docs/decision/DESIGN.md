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

## 7. Real-match data (2026-10-18, ROADMAP D5)

The search plays the exact line against a worst-case opponent; against humans it also needs what strong players
actually do. That comes from recorded real matches: recorder traces of Battles TV matches (and private matches),
never the game's replay dump format. Recording procedure: `docs/ground_truth/RUNBOOK.md` §10.

**Pipeline.** `bloonsim/trace/dataset.py` turns one trace into one match record (one pass over the frames feeds
`trace.inputs.derive_actions` in spectator mode and a state scan); `bloonsim/trace/dataset_tables.py` derives the
tables and priors; `tools/build_dataset.py` builds, ingests (`--ingest`), reports coverage (`--check`) and
validates (`--validate`). Output in `game_data/datasets/real_matches/` (git-ignored): `manifest.json` (source trace,
sha256, recorder format version, game build, extractor version, record and inputs fingerprints), `matches.jsonl`,
`inputs/<match_id>.json` (every derived input, mirror inputs included, for simulator replays), `tables.json`,
`priors.json`. Standard library + numpy.

**Match record** (schema `bloonsim-real-match` v1): map, sides, mode, ruleset and rules, loadouts, round start ticks
per field, lives at every change, (cash, income, lives) every second, the board (spent, towers, farms) at each round
start, the players' decisions in trace ticks with round and ticks since the round start (placements with position,
upgrades with path / tier / upgrade name, sells (Temple sacrifices flagged), targeting, abilities, sends with
bloonset / bloon / count / cost / eco, powers with category), every sent wave from the receiver's queue (sender
stamp, arrival, head-of-queue tick = first spawn, end, the sender's cash and income before it), per-round counts of
collections / aim points / cursor inputs, and the result (final lives, winner when a player's lives reached 0).
Cash on a mirror is the network copy (RUNBOOK §4): within a few ticks of the owner's ledger, not exact.

**Tables** (per `mode/ruleset` group; Speed_Bananza is never pooled with the default economy) and their consumers:

| Table | Content | Consumer |
|---|---|---|
| `send_timing[map][round]` | sends per sender-round, ticks after the round start (all sends, first send), spacing, bloonsets, camo / regrow / Bloon-Boost-covered fractions, cost per sender-round | scripted base plan's send schedule; opponent model (expected send timing) |
| `rushes` | rush events: a cluster of one player's sends (gaps <= 3 s) costing at least max($250, 1 x the sender's income); composition, family (coarse class of the costliest bloon), boost, the defender's lives before / after (until 30 s after the last wave spawned), held / died, the defender's response | threat check (which rush families humans send when), B6 priced insurance (cost of a rush, how often it is held) |
| `reaction` | delay from a rush's first spawn on the defender's track to the defender's first defensive action (place / upgrade / sell / targeting / ability / Tower or Track power), the power-only delay, and the baseline gap between defensive actions outside rushes | fork rollouts (opponent reaction inside a fork, today only Tower Boost at first spawn), B5 reaction-delay noise |
| `openings[map]` | the first 5 placements per player (tower, field-local position, tick, round), their upgrades before round 6, counts of opening keys (first three tower types), farms by round | per-map opening book (D2), opponent model (expected board early) |
| `powers` | uses per power with round and ticks after the round start, uses per loadout, first-use round | `OpponentModel.power_state` priors, boost policy |
| `eco[map][round]` | income, cash, board value, lives, farms at the round start; sends, eco gained, send cost per round | opponent cash / income bounds; eco-vs-defence balance |
| `farms` | per player farms, tiers, banks, Monkey Farmers, farm sells, collections per round | bank / farm terms in the opponent cash bound (B4b) |

**Priors** (`priors.json`, read with `dataset_tables.OpponentPriors`): `p_rush(round, income, cash)` = P(none / a
rush of each family starts in this round | the sender's income and cash at the round start), one outcome per
sender-round, additive smoothing, back-off from (round bucket x income bucket x cash bucket) to coarser cells when a
cell has fewer than 4 sender-rounds; `rush_size` (rush cost over the sender's income and over its cash);
`reaction_delay` (empirical quantiles, samples and a log-normal fit; `sample_reaction_delay(rng)`);
`opening_clusters` (smoothed opening-key frequencies per map). The B6 rule prices insurance as P(rush) x cost(rush)
from `p_rush` and `rush_size`, replacing the hand-set 30 % lives tolerance; nothing in `bloonsim/decision/` reads
the priors yet (wiring is B6).

**Validation.** Per match: the stored inputs hash to the record's fingerprint; a fresh extraction gives the same
fingerprints; the deriver's sends equal the sent waves seen in the receivers' queues (bloonset, camo, regrow, tick,
for every send); and the stored inputs replayed through the simulator in spectator mode reach the same first
divergence as freshly derived ones. `--validate` on the three traces (2026-10-18): all checks pass; stored and fresh
inputs replay identically, with no rejected action, up to the known sim gaps: park clean through trace tick 16157
(first divergence 16158, a Dartling projectile's y by 4e-4 px), mine through 12636 (12637, projectile count), swamp
through 2972 (2973, a Heli aircraft dart's x; v3 trace, Heli cursor solved from fire samples).

**Numbers from the first three traces** (Battles TV, Arena; mine and park default rules, swamp Speed Bananza):
mine 245 decisions / 180 sends / 15 rush events, park 402 / 292 / 13, swamp 1302 / 163 / 10. Default rules (28 rush
events over 78 sender-rounds): the round-13 rush is park player 0's 11 Zebra groups ($2420, held at 46 lives; the
defender placed a Glue Gunner 310 ticks after the first Zebra spawned); the largest swing is mine round 18, player
0's Ceramic + regrow MOAB rush with a Bloon Boost ($3150; 125 -> 47 lives). Reaction delay: median 297 ticks
(4.9 s), p10 72, p90 905 ticks, but the baseline gap between defensive actions outside rushes has a median of 335
ticks: with 28 samples a "reaction" cannot yet be told apart from the player's normal build cadence. 13 of 28
rushes were held with no life lost; none killed. Rush size: median 2.4 x the sender's income. These are two matches:
the tables are plumbing until more matches are recorded (RUNBOOK §10); no Assault / Boosts Only match is recorded
yet.
