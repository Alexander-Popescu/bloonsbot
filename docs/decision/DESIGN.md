# Decision layer (`bloonsim/decision/`)

Status: first version, 2026-10-14; horizon/unresolved/visibility fixes 2026-10-17 (strategic review 2 §2.1, §2.3);
kill finder 2026-10-18 (§1 "Kill finder": replaces the kill check below when `kill_finder` is on, the default).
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
| reactions policy | ONE policy object that both the fork's defender and the live player call: Tower Boost, Red Hot Spikes, the other loadout powers, farm sells plus emergency buys, targeting changes, abilities. Same state in, same reactions out, in the fork and in the match (today the fork fires Tower Boost at first spawn and the scripted layer may withhold it, §6). | `reactions.py` `ReactionPolicy` on branch `dec-vuln` (B3; §1 "Vulnerability finder and reactions"); the kill finder shares its helpers, its opponent reactions are still its own timing rules |
| `vulnfinder.py` | The opponent's affordable rushes (from `enumerate_sends` over the belief's cash upper bound and their powers) forked against our board with our reactions; verdict held / not held, and for held the reaction that holds. Replaces the 30 % lives tolerance (`config.py` `threat_tolerance_frac`): a leak is acceptable only if the planner's line still holds against best response. Shares the fork budget with the kill finder. | `vulnfinder.py` on branch `dec-vuln` (B3; also judges checkpoints, B9); tolerance `vuln_tolerance_frac` 10 % + the no-rush baseline's leaks until the planner exists |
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

### Kill finder (2026-10-18)

The vision: the bot passively evaluates, at decision cadence and on the exact simulator, whether **any** rush it can
afford right now knocks the opponent out, and takes it. `decision/rushes.py` enumerates the rushes,
`decision/killfinder.py` judges them; `SearchConfig.kill_finder` (default on) makes them the kill check of
`SearchPlayer`, `kill_finder=False` (preset `legacy_kill`) keeps the old `search.kill_check` for comparison.

**Candidate rushes** (`rushes.enumerate_sends(round, cash, eco_state, unlocked, powers, spacing_options,
max_plans)`, or `enumerate_for_state` / `lattice_for_state` from a state; the same API serves the opponent's side
with the belief's cash):

| Axis | Lattice |
|---|---|
| variants | catalogue at the calendar round (engine quote: price, eco, unlock round, camo/regrow), Pareto front reduced to 8 |
| compositions | homogeneous; pairs with complementary threat tags (8 pairs), cash split 1/2, 3/4, 1/4 |
| counts | cash fractions 1, 3/4, 1/2, 1/3, 1/5 of cash now + payouts within `kill_horizon_s`; at most 40 sends |
| spacing | `allout` (queue- and cash-paced), `spaced:G` (G s between purchases), `delay:D` (start D s later) |
| Bloon Boost | none / with the first purchase / with the middle purchase, only if ready by then |

Purchase ticks are exact (`rushes.dispatch` = `analysis.sends.plan_dispatch` plus gap and delay; a test checks
equality on all-out plans). Unlike the legacy check (all sends bought within 2 s, so at most ~5-7 sends), a plan
may be paced by the 5-slot queue for a minute: it only has to be paid from the cash we have now plus the payouts
inside the horizon. Bound before truncation: 8 x 5 x 2 x 3 homogeneous + 8 x 3 x 5 x 2 x 3 pair plans (960),
`kill_finder_plans` = 256 kept. Order (`order_plans`): level (full cash first), then round-robin over threat tag
sets and compositions (a camo plan comes early even with a poor RBE per $), then RBE per $ x speed x sqrt(RBE).
`Lattice.siblings` gives finer counts of a plan's family on demand (refinement).

**Forks** (`KillFinder.run`): a clone (~20 us) of one strict `bloonsim.fast.rollout.Rollout` of the belief per
decision (attacker kept alive, attacker's real cash, no fork cash bonus). Sends are submitted at their purchase
ticks (a `queue_full` refusal is retried next tick), Bloon Boost at its tick, reactions at theirs; the fork steps
natively between events with the C++ stop conditions (first leak, then death) and checks "rush gone" every 30
ticks. Verdict: **kill** (death), **held** (rush gone), **unresolved** (B1 horizon reached with rush bloons
alive), **error** (`NativeRequired`: the fork needed the Python engine; never seen on the test boards).

**Reactions** of the defender (B3 for the kill side), from the belief's power trackers (derived from the
activations seen; `kill_finder_assume_ready` forces them ready): Tower Boost at the first rush spawn (or when ready),
Red Hot Spikes at 85 % of their sent route timed to meet the first leak, and sell-and-upgrade (sell eco towers,
spend that plus the cash upper bound on the cheapest legal upgrades of their attack towers). A kill of the
no-reaction fork is re-forked with all reactions together; surviving that, it is **robust** (single reactions are
then not run: reactions are assumed jointly at least as strong as each alone). Otherwise it is **fragile** and the
single reactions are run once per composition (trace data: which reaction saves them). The legacy lives margin is
off by default (`kill_finder_margin` = 0): reactions are modelled instead.

**Search and pruning** (`find_kill(state, side, plans, budget)`): one baseline fork (the opponent dies anyway:
"already"), then plans in prior order; the first robust kill is refined downwards (binary search over cheaper
siblings, `kill_finder_refine` forks) and the search stops. What is sound:

* cost pruning, once a robust kill of cost C is known, skips every plan costing >= C. Sound for the objective
  (cheapest kill); nothing is inferred about the skipped plan;
* subset pruning skips a plan of the same family (same variants and order, same spacing, counts <= and no boost
  where the failure had none) as a failure that took less than 75 % of the defender's lives (no-reaction fork, or the
  reaction fork of a fragile kill). **A heuristic**: damage is not monotone in the exact simulator (pierce absorbed
  by other bloons, targeting, round timing moved by sends on the field, RNG streams); the margin gate keeps it to
  plans that failed by far. On the test boards the pruned finder agreed with exhaustive runs;
* a superset of a kill is never assumed lethal (extra sends move round timing and targeting); it is simply never
  needed.

**Budget policy** (measured 2026-10-18, this machine with other jobs running, so ranges):

| | park r13 | park r22 | offside r13 | offside r22 |
|---|---|---|---|---|
| raw fork, 30 s, no rush | 22-37 ms | 50-75 ms | 37-40 ms | 100-113 ms |
| raw fork, 60 s, no rush | 46-68 ms | 91-94 ms | 92 ms | 132-175 ms |
| finder forks/s (rush forks, mean 44-66 s simulated) | 10.6-13.8 | 7.5-8.9 | 6.2-6.9 | 6.0-6.9 |

Raw speed is 48-84 k ticks/s at round 13-14 and 16-40 k ticks/s at round 22; rush forks are slower per tick (more
bloons): the finder runs at 23-66 k ticks/s, 4-19 plans/s. **So a 0.1 s decision holds 1-3 forks of a 30-60 s
rush at round 13 and about one at round 22, i.e. 0.5-2 plans** on one core. The kill think is therefore not a 0.1 s
decision: it runs every `kill_period_s` (3 s) and applies its result `latency_ticks` later (virtual latency in the
simulator), with a deterministic budget of `kill_finder_forks` = 24 forks and `kill_finder_ticks` = 60000 simulated
ticks (1000 s of forks, ~1-2.5 s of one core at these speeds); the signature skip (cash, their board, lives,
boosts, their activations, their cash bound) avoids re-running an unchanged question. For a strict 0.1 s budget
use `kill_finder_forks=2,kill_finder_ticks=6000`. The forks run inline; spreading them over the persistent worker
pool (15 workers, x10-15) or an anytime search that continues across decision ticks are the open speed levers.

**Trace**: `SearchPlayer.kill_trace` holds one record per evaluated plan (think tick, round, cash, opponent lives,
plan key, cost, RBE, level, verdict, lives taken, leak and death ticks, sends bought, refusals, reaction verdicts,
robustness, pruning note): training data for a learned prior / value surrogate (Phase D).

**Legacy vs finder on the test boards** (meta vs meta, attacker's real cash and 3000 $): the finder finds kills
the legacy check cannot see (park r8 and offside r8 with 3000 $: 23 whites / 24 blacks + 15 whites paced by the
queue; legacy: none, its rushes stop at the sends buyable within 2 s), agrees on the BFB kill at park r22, finds the
camo zebra kill at offside r13 (6 x Zebra+c+r, legacy 5 x), and reports as **fragile** what legacy calls lethal
or misses (park r13 real cash: 2 x Zebra+c+r kill a passive board, sell-and-upgrade holds it; offside r22: one BFB
kills a passive board, the reactions hold it). Legacy found a cheaper camo-lead kill at park r13 with 3000 $
(4 x Lead+c+r, $1426, against a 15 % lives margin and Tower Boost only) where the finder stopped at its first robust
kill (14 x Zebra, $1750): the early exit trades cheapness for budget.

### Belief and checkpoints (2026-10-18, roadmap B4b / B2)

**What the finders get** (`belief.py` `OpponentBelief`, updated from every Observation):

| API | Meaning |
|---|---|
| `cash()` -> `Bound(lo, hi)` | their cash now; a true interval in the simulator |
| `wealth()` | cash + withdrawable bank money (= `cash().hi` when cash is hidden: the bound already counts every bank dollar) |
| `income()` | income per payout, sends not seen yet included |
| `bank_hi()`, `liquidation_hi()` | bank money produced (upper bound); refund of selling every visible tower |
| `powers(tick)` -> `PowerBelief` | loadout (Boosts Only: forced powers; else seen + unknown), uses left, `ready_in_lo/hi`, `active` |
| `per_round_hi(r)` | visible farms' bananas, IncomeChange and banks per round (inflows for projections) |
| `sends.waves` | the inferred sends (`sendinfer.InferredWave`: candidates, price / eco range, purchase window) |
| `staleness_s()` | view latency (`latency_s`, 0 in the sim today) |
| `cash_hi(margin, abs)`, `income_hi()`, `lives`, `activations`, `power_state` | the old `OpponentModel` names (search, kill finder, `build_belief` use them unchanged) |

**What tightens the bound.** Payouts on the shared timer (exact ticks), the visible board (prices to multiples of
5; with `n` villages the price range goes down to `x 0.9^n`; sells refund `trunc(f32(spent x 0.8))`), and the sends
inferred from our own track. Send inference (`sendinfer.py`): with one observation per tick every sent bloon is
seen at distance 0 in its spawn tick; the natural schedule is replayed exactly from the visible `round_started`
tick and removed first (bloons on another entrance consume it before the send entrance is looked at); since only
the queue head spawns, waves never interleave and a back-to-back boundary is a gap of `1 + first delay` (about two
steps), so the wave's step and count identify its bloonset (a one-bloon wave keeps both sets of its type unless the
gap rules one out; candidates give the price range). The purchase window comes from the queue rule: bought before
it became head (and before the previous wave ended when back to back), and only after the wave five places
earlier left the queue. Each seen wave then debits its price range and credits its eco for every payout since the
earliest (hi) / latest (lo) possible purchase. Sends not seen yet (at most 5, minus the spawning head) add
`max(0, eco x k - cost)` to hi (0 unless hidden for ~25 payouts) and their largest price to lo.

**What widens it.** Farms: hi assumes every banana collected, from the round start (or the purchase), lo none.
Banks: deposits, interest and withdrawals are invisible, so per bank `X_hi` bounds all money it ever produced
(deposits uncapped, interest `min(balance, MaxMoney) x (mult - 1)` per round start) and hi = ledger + sum `X_hi`
(lo never counts the bank). The hidden-send price makes lo reach 0 often from mid-game (one ZOMG is 9-10 k$).
Uncertain spawns (freeplay rounds, an opponent Cobra adjusting natural bloons) count for lo only. Collectables with
no per-round cap (Cobra, Engineer trap, Supply Drop) use a heuristic rate and are listed in `unmodelled_towers`.

**Bound test** (`tests/decision/test_belief.py`, one observation per tick, every income tick and every 30 ticks;
true cash always inside):

| opponent (observer) | map, rounds | samples | width median / max | hi - true median / max |
|---|---|---|---|---|
| `bank_farmer` (meta): Monkey Bank withdrawn on 15 and 18 | park, 19 | 771 | 468 / 6981 | 273 / 2751 |
| `pool:greedy_farm` (easy): six farms | offside, 12 | 360 | 855 / 2404 | 420 / 1380 |
| `meta` (meta): pure send eco | the_rift, 16 | 597 | 245 / 2066 | 199 / 715 |

Over a whole meta-vs-meta match on park (27 rounds) hi - true averages 583 $ (5200 max width); a bank user's
hi - true grows to 6-9 k$ by round 22 (interest on money that may have been withdrawn). In a meta-vs-meta match to
round 14 every inferred wave is the true purchase (FIFO), its price in range and its purchase tick in the window;
the power windows contain the true trackers. With observations every 6 ticks (arena default) the spawn tick is
estimated from distance / speed and the upper bound still held in the runs made; the lower bound is then soft (a
bloon popped between two observations is missed).

**Checkpoints** (`checkpoints.py`). `reserve_schedule(belief, bot_plan, state=..., evaluate=...)` lists the rounds
within the horizon where a send unlocks (bloonset, camo, regrow: `unlock_events`, from the catalogue; it reproduces
the calendar 4 / 8 / 10 / 12 / 15 / 18 / 20 / 22) or the opponent's bound first affords a different top rush
family. Per checkpoint: the latest start tick (fail-safe timers) at which the opponent's spending power is bounded
by `analysis/eco.py` `max_cash_bound` (the eco problem relaxed to divisible sends at the best eco per dollar with no
queue limit: greedy is exact there, so it bounds every real eco plan; visible farms and banks as inflows), the
strongest affordable homogeneous rushes (largest RBE, then camo / lead / regrow / MOAB-class), whether their Bloon
Boost can be ready, and with `evaluate` the smallest prefix of `bot_plan.steps` that holds them (forks: the rush
sent now with the checkpoint's unlocks against the board plus the steps), its cost (`reserve`) and the deadline
(earliest start of the round). `reserve_at(checkpoints, tick, income)` = R(t): the largest reserve minus our own
income until its deadline. The kill finder's lattice (`rushes.enumerate_sends`) could replace the homogeneous
families; not wired yet.

**Hook** (`SearchConfig.checkpoint_reserve`, off by default): every `checkpoint_period_s` the SearchPlayer evaluates
the next `checkpoint_max` checkpoints with the base plan's next defence steps; eco only spends above R(t), and a
checkpoint not held turns its steps into a defence order (bought as soon as cash allows). Banking-opponent test
(`checkpoint_banker`: meta opening, eco until 9, banks for a boosted regrow-zebra all-out on 13 and a ZOMG push on
22): on shipwreck the base plan (`search:off`) dies on round 14; with the reserve it holds round 13 with 150 lives
and played on to the round-25 limit in a longer run. The schedule is pessimistic (the opponent's bound at a
checkpoint 3-6 rounds ahead is several times their real cash), so the reserve costs eco against a non-banking
opponent: not measured yet (B5).

**Needs real-game data.** View latency and its distribution (A5 / E6: today a parameter, the observation is not
delayed); whether a player sees sent bloons on every frame and can tell them from natural ones (the inference
assumes per-tick observations); bank withdrawals and the opponent's cash being hidden (`VisibilityConfig`); spawn
timing under latency.

### Vulnerability finder and reactions (2026-10-18, roadmap B3)

**Question.** Can the opponent, with the cash and Bloon Boost the belief allows them, break our board now, and does
the reaction we will really execute hold it? `vulnfinder.find_vulnerabilities` answers it on strict native forks;
`reactions.ReactionPolicy` is the reaction, the same object in the forks and in the live player.

**Reaction catalogue** (`reactions.reaction_catalogue`, built from the belief state at think time; what we can
execute at that moment):

| kind | reactions | price (preference) |
|---|---|---|
| `target` | `target:Strong`, `target:First`: every attack tower whose allowed modes have it and that is not on it | 1 |
| `ability` | `abilities`: UseAbility on every ability slot of our attack towers | 2 |
| `power` | every Tower and Track power with a use left, ready within `ready_slack_s` (5 s), allowed by the keep-last rule: Tower Boost and its variants (InstantUse), Red Hot Spikes / glue / acid / bundles / pineapples / lightning piles placed on our sent route at `track_fraction` (85 %, the leak path near the exit, `track_point`), Glue Storm, Spike Storm, Shield, Juggerlanche. Bloon / Economy / Sabotage powers act on the opponent or the economy: not reactions | 10 (Tower Boost), 11 (RHS), 12 |
| `buy` | `buy:<label>`: the player's defence candidates (base-plan prefixes, single upgrades, a new tower), funded by cash and, when short, by selling eco towers cheapest first | 20 + cost / 100 + 10 per sell |
| `sell_buy` | sell every eco tower (Banana Farm, Monkey Bank), then the cheapest legal upgrades the cash buys, repeatedly (the kill finder's sell-and-upgrade, shared) | 50 + sells |

The actions are fixed when the catalogue is built (tower ids, spots), so the fork and the player issue the same
actions. **Keep-last rule** (`power_allowed`, from the base strategy's `tower_boost` / `red_hot_spikes` policies,
`ReactionConfig.from_script`): a power's last use is not offered before `keep_one_until_round` unless lives <=
`emergency_lives` (meta: Tower Boost 14 / 40, Red Hot Spikes 12 / 30). This is the one boost policy of B3: the
scripted reflexes (`ScriptedPlayer._powers`) are off when the finder is on.

**The policy** (`ReactionPolicy.decide(ReactionView)`, called at the player's decision ticks, live and in forks):

* *trigger*: each opponent send that started spawning on our field adds its RBE to a window of `react_window_s`
  (8 s); the policy triggers at the first decision where the window reaches the arming's gate, or our lives dropped
  since the previous decision (`react_on_leak`). The gate is `max(react_min_rbe, react_gate_frac x RBE of the
  smallest judged rush)` (60 RBE floor, half the smallest rush), set per arming, so eco sends do not fire reactions;
* *delay*: actions go out `react_delay_s` (0.25 s) after the trigger, at the decision cadence, stamped like the
  runner stamps any player action (`react_stamp_ticks`, the runner's reaction delay, 0 by default);
* *actions*: every armed reaction's actions once, in order; an action refused as not possible yet
  (`power_not_ready`, `power_locked`, `insufficient_cash`, `ability_not_ready`) is re-issued at the next decision,
  up to `retries` (30) times;
* *arming*: the think's armed set applies at the first decision after `latency_ticks`; a fork copy
  (`fork_copy(set, from_tick, gate)`) carries the live memory (window, last lives, pending retries) and keeps the
  currently armed set until that tick, exactly as the live player does.

While the policy responds (triggered within the window, or actions pending) the SearchPlayer pauses eco, builds and
scheduled rushes: the forks assume we spend on nothing else during the rush.

**Fork** (`VulnForker`, a `KillFinder` on our field: the opponent kept alive and paying with the belief's cash
bound at the plan's exact purchase ticks, a `queue_full` refusal retried on the next tick, Bloon Boost at its tick,
the B1 horizon). At every decision tick the forker builds the policy's view natively: our lives, and the waves that
started on our field since the previous decision, from the FIFO queue arithmetic (`started = arrived - (queue
length - 1)`, `arrived` = waves present at the fork point + accepted sends - sends in flight) with each wave's RBE.
Verdict: `dead`, `broken` (more than `tolerance + allowance` lives lost: the fork stops there), `held` (rush gone with
at most that), `unresolved`, `error` (a tick needed Python). `allowance` is the no-rush baseline fork's natural leaks
over the longest plan horizon (`VulnReport.baseline_lost`; a baseline death is `already`). Tolerance in the player:
`vuln_tolerance_frac` (10 %) of our lives, capped by `threat_tolerance_max`.

**Search per think** (`find_vulnerabilities`, plans in the lattice's prior order, strongest first): no-reaction fork;
if broken, every *monotone* reaction together (`all` = powers, abilities, sell-and-upgrade: assumed never to hurt);
if that holds, singles cheapest first then up to `vuln_reaction_pairs` pairs until one holds (`held_by`); if it does
not, the *rescue* sets (each targeting change and each buy alone, targeting with `all`). Targeting is not monotone:
on the round-10 Park board with Tower Boost used up, `6 x White+r` all-out breaks with no reaction (5 lives), breaks
with Strong targeting (5), breaks with Strong targeting + Red Hot Spikes (4) and is held by Red Hot Spikes alone (0).
The armed set is the set credited with the most needing plans (a direct hold, or containing the plan's `held_by`),
cheapest on ties; needing plans not forked with it are forked with it (`verify_armed`); with a targeting change in
the armed set, the plans held without reactions are re-forked too. Plans of a family dominated by a hold (counts
<=) are inferred held, by a hopeless plan (counts >=) inferred not held. `react_default` (empty by default) arms
monotone insurance reactions when no plan needs one: an insurance Tower Boost fired on eco sends twice by round 4 on
Park vs meta.

**Player hook** (`SearchConfig.vuln_finder`, default on; preset `legacy_threat` keeps the old threat check and the
scripted power reflexes). Every `threat_period_s` (skipped while its inputs are unchanged, as before): the opponent's
lattice (`vulnfinder.opponent_plans` = `rushes.enumerate_for_state` for their side, cash `belief.cash_hi`, Bloon Boost
window from `OpponentBelief.powers(tick)`, `vuln_plans` 12 plans, all-out spacing), the finder with the defence
candidates as `buy` reactions, and on a failing report `fix_with_reactions` (each candidate bought at the fork point
with its price as extra cash, the worst `fix_threats` plans forked with the armed set). The result applies after
`latency_ticks`: the policy is armed with the report's set and gate; a failing report becomes a defence order (or
danger: eco paused) as before. Every fork goes to `SearchPlayer.vuln_trace` (plan, reaction set, verdict, lives,
leak tick, the reactions issued with their ticks). **Checkpoints** (B9): with `checkpoint_reserve` on, the checkpoint
evaluation's "held" comes from `vulnfinder.checkpoint_judge`: the opponent's lattice at the checkpoint's cash bound
and round, forked against the board plus the plan prefix, with the full reaction set (`checkpoint_vuln_forks` forks
per prefix).

**Budget** (counted in forks and ticks, never wall time): `vuln_forks` 24 and `vuln_ticks` 60 000 per think (the
kill finder's numbers), `vuln_fix_forks` 14 for the purchase search. Measured (one busy core, inline): park r10 with
12 plans and an exhaustive budget, 25 forks / 68 779 ticks in 1.7 s, 1.5 rush x reaction forks per 0.1 s, ~41 k
ticks/s; a SearchPlayer vs meta match on Park to round 14: 56 threat thinks, mean 13 forks and 0.55 s, max 1.7 s.
At the design-of-record cadence (every 0.1 s) one core covers ~1.5 forks per tick: the finder must run on the pool
and reuse verdicts across ticks (open).

**B3 acceptance** (`tests/decision/test_vulnfinder.py`): the fork's verdict, lives lost, first leak tick and the
ticks of every reaction action equal the played match's when a `PolicyPlayer` defender (the same policy, live, every
6 ticks) faces a `PlanSender` attacker playing the same plan, for a Tower Boost-dependent rush (park r10, 16 pink
groups boosted: broken without, held with Tower Boost, both identical), the Red Hot Spikes rush and the
sell-and-upgrade rush.

**Limits.** The live trigger reads `SEND_STARTED` on our own field from the match (the fact of bloons appearing on
our track, as the legacy opponent model did); the Observation-only source is the belief's inferred waves
(`sendinfer`), which appear at the first spawn, a few ticks after the head start the fork sees: switching needs the
forker to time waves by their first spawn. The fork assumes the base plan spends nothing between the think and the
rush. Reaction actions are fixed at think time (a tower sold or upgraded since makes an action fail, never a different
one). The armed set is one per think; two rushes needing different reactions get the one covering more of them.

## 2. Modules

| Module | Role |
|---|---|
| `config.py` | `SearchConfig`: work budgets (forks, horizons), margins, periods; presets and `"name,key=value"` overrides |
| `opponent.py` | `OpponentModel` (legacy, `SearchConfig.belief="ledger"`): point estimate from observable facts plus `SEND_STARTED` events read from the match |
| `belief.py` | `OpponentBelief` (default): cash / income intervals, banks, farms, powers with a ready window, view latency, from the Observation only (§"Belief and checkpoints"); `build_belief`: clone of the true state with every hidden item replaced (opponent cash/income -> upper bounds, bank balances zeroed, lives -> last observed value, power trackers -> from the activations seen; of the sends against us only the visible spawning wave is kept) |
| `sendinfer.py` | `SendInference`: the sends the opponent bought, inferred from the bloons appearing on our track (natural schedule removed): candidates, price / eco range, purchase window |
| `checkpoints.py` | `reserve_schedule(belief, bot_plan)` -> `Checkpoint`s (round, opponent bound, strongest rushes, held / steps needed / reserve / deadline), `reserve_at` = R(t); `judge=` takes the vulnerability finder's verdict |
| `reactions.py` | The reaction catalogue (what we can execute now) and `ReactionPolicy`, the one reaction policy of the forks and the live player; shared helpers of the kill finder (`rhs_point`, `sell_buy_actions`) (§1 "Vulnerability finder and reactions") |
| `vulnfinder.py` | `find_vulnerabilities`: the opponent's lattice against our board on strict native forks with our policy; `fix_with_reactions`; `checkpoint_judge`; `PlanSender` / `PolicyPlayer` for played-match checks |
| `executor.py` | `Rollout` (ForkJob + cash for a candidate purchase + lives multiplier), `InlineExecutor`, persistent fork-start `PoolExecutor` |
| `search.py` | `threat_check`, `fix_search`, `kill_check` (pure functions of a belief state) on top of `analysis.sends.affordable_rushes` and `analysis.coverage.rush_job` |
| `rushes.py` | the rush lattice: `enumerate_sends` / `Lattice` (affordable plans with exact purchase ticks, spacing, Bloon Boost timing), for both sides |
| `killfinder.py` | `find_kill`: the plans against a board on strict native forks, defender reactions, pruning, fork/tick budget (§1 "Kill finder") |
| `player.py` | `SearchPlayer(LineMixin, ScriptedPlayer)`: thinks, virtual latency, orders, defence candidate generation, reports; with `SearchConfig.planner` the plan is a searched line (§8) |
| `lines.py` | `Line`: the parametrised eco/build line (eco windows, build steps with round/cash triggers and book slots, boost policy), the scripted-strategy converter, JSON, `LinePlayer` / `LineMixin` (§8) |
| `planner.py` | line evaluation against the opponent's best response, line search per map, regression gate, in-match `Planner` (§8) |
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

Since 2026-10-18 the opponent belief (`OpponentBelief`) reads only the `Observation`: the sends come from the
bloons appearing on our track (`sendinfer.py`), not from `SEND_STARTED` events (the legacy `OpponentModel` still
does, `SearchConfig.belief="ledger"`). Simplifications kept: opponent tower targeting and bloon health are not
scrubbed; the opponent's board is read from its authoritative field, not a lagging mirror
(`UnknownsConfig.network_latency_s` = 0; the belief's `latency_s` hook widens its bound when it is not).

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

* Legacy kill check and threat forks: the opponent's only reaction is Tower Boost; purchases during our rush are
  covered by the lives margin. The kill finder (2026-10-18) models Tower Boost, Red Hot Spikes and
  sell-and-upgrade (cheapest upgrades first, a fixed policy, not a learned one); targeting changes and new towers
  mid-rush are not modelled. Next: a small opponent policy prior (from replays / the pool) in the rollouts.
* Threats are homogeneous rushes (one variant x n, optional boost); mixed rushes and multi-wave pressure are not
  searched.
* The economy layer was the meta plan's eco; the planner (§8) replaces it by a line searched against the
  opponent's best response (flag `SearchConfig.planner`).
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

## 8. Planner (2026-10-18, branch `dec-plan`)

No scripted play between threats. The bot checks (a) whether an affordable rush kills the opponent now (kill
finder), (b) whether the opponent can break the board now or at a checkpoint and what holds it (vulnerability
finder, checkpoint reserve), and (c) otherwise plays the **eco/build line found by search** against the opponent's
best response. The planner is (c). Code: `decision/lines.py` (format, converter, execution), `decision/planner.py`
(evaluation, search, gate, in-match `Planner`); stored lines: `decision/plans/<map>.json`; tests:
`tests/decision/test_planner.py`.

### 8.1 Line format (`lines.Line`)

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

### 8.2 Evaluation: worst case against the best response (`planner.evaluate_lines`)

Three trajectories per (line, map), whole matches to round 30 on the strict C++ engine (`fast.Rollout(...,
require_native=True)`, forks inside `strict_native()` / `KillFinder(require_native=True)`; any Python tick is a
`PlanError`), the line as player 0:

| Trajectory | Opponent | What it measures |
|---|---|---|
| `adversary` | `meta` with its scheduled rushes; at each checkpoint of the docs/strategy/02 calendar (4, 8, 10, 12, 13, 15, 18, 20, 22) the opponent's **best response** is searched | survival (hard constraint), eco advantage, win |
| `mirror` | the same line (plain `LinePlayer`) | win (side asymmetry) |
| `eco` | `eco_greedy_line()`: meta without rushes, eco from round 2 to the end (never banks) | eco advantage, win |

**Checkpoint best response** (`checkpoint_check`):

* *Cash* (`EvalConfig.cash_source`): `"belief"` (default) = our `decision.belief.OpponentBelief`, fed with our own
  Observations during the trajectory, projected to the checkpoint with `decision.checkpoints.opponent_bound_at`
  (`analysis.eco.max_cash_bound`: the belief's cash and income upper bounds, eco at the best eco per dollar, visible
  farms and banks, latest round start). With `bank_rounds` = k > 0 the projection starts k rounds before the
  checkpoint ("they bank from round r - k"); with 0 it is the belief's bound at the checkpoint. `"true"` = exact
  `analysis.eco.max_cash_at` on the true state from the bank round (diagnostic).
* *Verdict*: the vulnerability finder (agent dec-vuln; `decision.vulnfinder.find_vulnerabilities`, the same call
  the live player's threat think makes). Candidates: `vulnfinder.opponent_plans` (the rush lattice of
  `decision.rushes` for the opponent: complementary pairs, camo / regrow, `allout` / `spaced:2`, Bloon Boost at its
  exact tick inside the belief's boost window), 16 plans in the lattice's prior order. Forks: strict native
  (`VulnForker`, the kill finder's machinery on our field, the opponent paying with the bound, the B1 horizon); the
  line reacts through its `decision.reactions.ReactionPolicy` (`ReactionConfig.from_script` of the line: Tower
  Boost, Red Hot Spikes with the line's keep-last rules, sell-and-upgrade, targeting, abilities), plus the line's
  own next open steps offered as emergency buys (`reaction_buys`: prefixes of the next build steps the cash it holds
  pays for; that is how cash kept in reserve counts). Budget 32 forks per checkpoint. Held = the finder's report is
  safe: every plan held by the armed reaction set with at most 10 % of our lives lost (`SearchConfig.vuln_tolerance_frac`)
  plus the no-rush baseline's natural leaks. A Python tick is a `PlanError`. A checkpoint not reached because the
  line died is broken.

**R(t)** (`EvalConfig.respect_reserve`, default on): the line under evaluation is played by a `SearchPlayer` with
its threat / kill thinks off and `checkpoint_reserve` on (`planner.line_player`): eco keeps
`checkpoints.reserve_at` of the schedule `reserve_schedule` computes every 10 s, and a checkpoint the board does not
hold makes its plan steps a defence order. With the thinks off the schedule judges checkpoints with its legacy
homogeneous forks (`reserve_schedule(judge=...)` with `vulnfinder.checkpoint_judge` needs the live reaction policy,
which only runs with the thinks on: preset `planner` in the match). Off: the plain `LinePlayer`.

Score (`LineEval.key`, lexicographic): broken checkpoints; their violation (lives lost beyond the tolerance, at
least 1 per broken checkpoint, a death = lives + 1; the finder stops a fork at the break, so a break short of death
counts its overshoot only); eco advantage (`cash + 20 x income` of the line minus the opponent's at rounds 13/22/30,
mean over the adversary and eco trajectories); win rate over the three trajectories (a lives lead at the round limit
counts as a win).

**How hard is the constraint?** The meta line (without its rushes), plain, 9 checkpoints, vulnerability-finder
verdicts (lives lost / tolerance incl. natural leaks; "dead" = 150):

| Adversary cash | park | the_rift |
|---|---|---|
| real cash (`cash_source=true, bank_rounds=0`) | 2 broken: r13 3xZebra+c+r 18/15, r18 40xLead 24/23 | 3 broken: r13 36/33, r18 23/21, r20 1xBFB 57/15 |
| belief bound at the checkpoint (`bank_rounds=0`) | 9 broken, all by 1-10 lives (r4 16/15 ... r12 41/31) | 7 broken (r22 1xZOMG dead, the rest by 1-10) |
| belief bound, two-round bank (default) | 9 broken (r22 1xZOMG+39xLead dead) | 8 broken (r22 dead) |

Belief bound vs real cash at the checkpoint (park): r4 512 / 411, r8 1090 / 12, r13 3314 / 1171, r18 7385 / 3953,
r22 4114 / 285; with the two-round projection r12 7044 (exact `max_cash_at` bank from the true state: 2573), r20
19105. With the reaction policy most breaks are narrow (a few lives over 10 %); the round-22 ZOMG of the projected
bound kills. The search runs on the belief's bound at the checkpoint (`--bank-rounds 0`); the two-round projection
is reported, not searched (infeasible near meta).

**Eco cost of respecting R(t)** (meta line, belief bound, against the non-banking eco-greedy opponent): the
schedule's reserve stops eco from about round 8: income at round 13 / 22 is 399 / 399 on park (plain line: 557 /
716) and 457 / 461 on the_rift (577 / 723); the eco advantage in the eco trajectory falls from -497 to -6489
(park) and from +37 to -3921 (the_rift). It buys survival only against the weaker threat: against the belief bound
at the checkpoint broken checkpoints fall 9 -> 6 (park; 4, 8, 10 now held) and 7 -> 6 (the_rift); against the
two-round bank 9 -> 8 / 9 -> 7. That is over-defence: R(t) pays for defence against a bound several times the real
cash. Where to tighten it (measured on these trajectories):

1. *Projection*: from the same start, `opponent_bound_at` / `max_cash_bound` reaches 2.7x what the exact
   `max_cash_at` plan reaches over two rounds (r12: 7044 vs 2573). `max_cash_at` replays the queue and pays eco back
   only when it returns by the checkpoint; the ratio bound compounds eco at the best ratio and counts the latest
   (fail-safe) round start. Use the exact plan, or the expected round start, for R(t).
2. *Belief now*: at the checkpoint itself (no projection) the bound is 1.3-3x the real cash (r13 3314 vs 1171,
   r18 7385 vs 3953); opponent eco sends seen as bloons on our track should lower the bound.
3. *R(t) when nothing holds*: when not even the whole plan holds the checkpoint (`needs = len(plan) + 1`) the
   reserve is the cost of the whole plan, so eco stops for good. A reserve that cannot buy a hold should not stop
   eco (or should be capped at what changes the verdict).

Cost: an evaluation is 3 matches to round 30 plus up to 216 checkpoint forks. Measured on 8 workers with the
machine at load 40-50 of 16 cores (other agents running): 6.6 lines per minute with the plain line (98 lines in
886 s), about 1.2 per minute with R(t) (its reserve schedule forks every 10 s in all three trajectories: ~140 s
per trajectory). Idle-machine numbers: one plain evaluation is ~25-35 CPU-s.

### 8.3 Search (`planner.search_lines`)

(1 + 8) local search per map, all maps' mutants in one pool batch per generation, deterministic for a seed
(`random.Random`). Mutation operators (`mutate`): eco reserve of a window starting at a calendar round, eco start
round, eco on/off for a window, round triggers (`min_round` +-1, deadline +-1) and `min_cash` of a step, swapping
the book slots of two place steps of a type, and (wide search) block shifts: a run of 2-16 consecutive steps one
round earlier or later (steps are bought strictly in order, so moving one late step alone rarely changes the
board). A mutant replaces the incumbent only when its key is strictly smaller. The result per map is saved with its
evaluation and the evaluation config in `decision/plans/<map>.json`.

`python -m bloonsim.decision.planner search park,the_rift [--wide] [--generations N --pop N --workers 8]`,
`... eval park,the_rift` (meta line and stored line), `... gate park,the_rift [--strict]`.

**Step 1, small search: eco cadence + the first three build steps** (2026-10-18, park and the_rift, belief bound at
the checkpoint, plain line: `search park,the_rift --generations 6 --pop 8 --n-steps 3 --bank-rounds 0
--no-reserve`; 98 line evaluations in 886 s on 8 workers). Worst plan per checkpoint, lives lost (tolerance 45):

| Checkpoint | park, meta line | park, searched | the_rift, meta line | the_rift, searched |
|---|---|---|---|---|
| 4 | 19xPink spaced boost, 48 **broken** | 22xPink, 26 | 26xPink boost, 64 **broken** | 40xBlue, 0 |
| 8 | 12xBlack+4xWhite+r boost, dead **broken** | 6xBlack+12xWhite boost, 140 **broken** | 12xBlack+4xWhite+r boost, 17 | 12xBlack+8xWhite boost, 20 |
| 10 | 19xBlack+7xWhite+r boost, 112 **broken** | 4xLead+14xWhite boost, 37 | 40xPink boost, 0 | 40xPink boost, 0 |
| 12 | 21xZebra boost, dead **broken** | 28xZebra boost, dead **broken** | 4xZebra+19xLead boost, dead **broken** | 4xZebra+c+r boost, 124 **broken** |
| 13 | 7xZebra+c+r boost, dead **broken** | 20xZebra boost, dead **broken** | 32xZebra boost, dead **broken** | 7xZebra+c+r boost, dead **broken** |
| 15 | 36xLead boost, 148 **broken** | 2xCeramic+c+r, unresolved **broken** | 36xLead boost, 133 **broken** | 3xCeramic+c+r, 106 **broken** |
| 18 | 22xLead+4xMOAB boost, dead **broken** | 5xCeramic+c+r boost, dead **broken** | 6xCeramic+c+r boost, dead **broken** | = |
| 20 | 1xBFB boost, dead **broken** | 2xBFB boost, dead **broken** | 3xBFB boost, dead **broken** | = |
| 22 | 1xBFBGroup boost, dead **broken** | 2xBFBGroup boost, dead **broken** | 1xZOMG boost, dead **broken** | = |
| broken / violation | 9 / 1079 | **7 / 851** | 7 / 862 | **6 / 744** |
| eco advantage | 579 | 2007 | 2118 | -1931 |

park: Chipper on book slot 3 and the first Wizard on slot 2, eco from round 4: rounds 4 and 10 now hold and the
eco advantage is higher. the_rift: first Wizard on round 0, the Wizard's first upgrade waits for $150, eco from
round 4 and paused in rounds 10-11 and 13-14: round 4 holds, round 12 and 15 break less, at an eco cost. From round 12
on no line near meta holds the belief's bound: the board the opening affords is not the board a 2-7k rush needs.

(An earlier run on 2026-10-18, before the kill finder and the belief landed, used homogeneous
`affordable_rushes` and the exact two-round bank: there the meta line broke 5 / 6 checkpoints by 2-100 lives and
the wide search brought park's violation from 265 to 18 without fixing a checkpoint. Superseded by the lattice
adversary.)

WIDE_PLACEHOLDER

### 8.4 In-match use (`Planner`, `SearchConfig.planner`, preset `planner`)

`SearchPlayer` is `LineMixin + ScriptedPlayer`. With `SearchConfig.planner` (default off: the scripted base plan,
the old path) `Planner.attach` gives it the map's stored line (else the base strategy as a line) before the step
state is built; preset `planner` also drops the scripted rushes (the kill finder kills) and turns
`checkpoint_reserve` on, so the line's eco keeps R(t) (`budget.reserve += reserve_at(...)`, the B2 path of the
belief agent). Between threat checks the next action comes from the line (eco windows, triggers, book slots). When a
threat check fails, `Planner.on_unsafe` re-plans instead of following the script: a fix made of the line's next
open steps (the fix search's plan prefixes, one pool batch of `fix_candidates x fix_threats` forks at decision
cadence) becomes a line change, those steps due now (their cost is reserved and eco stops until they are bought);
no fix: the current eco window keeps the next two steps' cost in reserve until the next checkpoint round (instead
of the blanket eco pause). Extra purchases (an upgrade off the line, a new tower) stay defence orders. Every change
is logged in the decision trace (`orders`, `report()["plan"]`). Arena specs: `search:planner` (thinks on, line
between threats), `search:off,planner=1` (the stored line alone), `search:default` (unchanged scripted path).
`Planner.reserve_fn` / `LineMixin.line_reserve_fn` remain as a per-window reserve hook (unused by the presets).

### 8.5 Limits and open questions

* The default hard constraint (belief bound, two-round bank, rush lattice) is infeasible for any line near meta
  (8.2). Either the bound is tightened (the three points in 8.2) or the constraint is restated (e.g. "no hole
  against the real-cash threat now and the exact bank at the next checkpoint"): a user / coordinator decision.
* Stored lines (`decision/plans/park.json`, `the_rift.json`) come from the search on the belief's bound at the
  checkpoint with the plain line; the gate re-checks them under that recorded config. They are not feasible
  (`gate --strict` fails), so D2/B10's "done when" is not met.
* The line's fork reactions are its powers and its next steps; no sells or targeting (the reactions policy, agent
  dec-vuln). The line does not see the adversary bank (it reacts at the checkpoint only).
* Banked cash with `cash_source=true`: farm and bank inflows during the bank window are not counted.
* One seed, player 0 only; deterministic matches, so per-line scores have no variance estimate (B5).
* The ROADMAP gate on tuning applies: the economy (A2-A10) is unverified, so stored lines are provisional and must
  be searched again after A2-A10.
