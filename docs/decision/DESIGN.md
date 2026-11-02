# Decision layer (`bloonsim/decision/`)

Status: first version, 2026-10-14; horizon/unresolved/visibility fixes 2026-10-17 (strategic review 2 §2.1, §2.3);
kill finder 2026-10-18 (§1 "Kill finder": replaces the kill check below when `kill_finder` is on, the default);
rush events 2026-10-19 (§1 "Rush events and reaction cadence": a rush on our track starts the thinks at once);
reaction triggers per arming and the kill gate 2026-10-19 (§1 "Reaction triggers and the kill gate");
verdict cache and the anytime loop 2026-10-19 (§1 "Verdict cache and the anytime loop", `verdict_cache`, preset
`anytime`).
Scope: BTD Battles 1, Assault, Boosts Only, the simulator as world model.

## Design of record (2026-10-18)

This section is the design the decision layer is being rebuilt to; sections 1-6 below describe how `SearchPlayer`
grew (the `meta` script steered by threat and kill forks) and are history where they contradict "The spend
decision" below (2026-10-19), which is how the player decides now.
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
* **Review 2026-11-01** (`docs/REVIEW_FRESH_2026-11-01.md` §7.3, §7.7): the champion gate moves from `br` to the D9 pro-position score and
  the `proline` scorecard, then the live record (`docs/AGENT_RULES.md` §4; owner question 8 pending);
  `rng_samples = 5` becomes the default compute preset and every harness summary stamps the sample count and
  the latency model (`latency_ticks` / `rush_latency_ticks`); **B8's recorded human reaction delays in the robust
  kill test is the one open finder item** before any further eco key (on pro positions the robust kill is refuted
  by human reactions 22 of 23 times, `docs/decision/PRO_YARDSTICK_2026-10-30.md` §9); the finders' tolerance and
  lattice prior are to read the pro profiles (`PRO_DATA_TO_DEFAULTS` §3b: lives lost and rush rate by round)
  instead of the hand `leak_tolerance` table and the `lenient` 4x bound alone. The checkpoint reserve (B2) and
  the searched lines (B10) are retired; their sections below are history.
* Forks run on the exact C++ engine: a clone is 12 µs, a 30 s fork 6-40 ms per core depending on the round
  (`docs/simulator/PERFORMANCE.md` §10.9, branch `cpp-perf`). Reacting in time is a perception and actuation latency
  problem (ROADMAP Phase E), not a search-speed one.

**One decision tick, in priority order:**

```
Observation (incl. own_field_sends: the opponent's waves on our track)
  -> belief            cash interval, eco, banks, powers + cooldowns, queued sends, view latency
  -> kill finder       enumerate_sends(our cash, our powers)      forked vs their board, their reactions
  -> vuln finder       enumerate_sends(their cash estimate, powers) forked vs our board, our reactions (§9)
  -> reserve schedule  R(t) per checkpoint
  -> planner           next step of the searched line, no unheld hole now or at a checkpoint
  => robust kill: send it now  |  hole: close it (reaction, buy, or drop the line step)  |  else: line step
```

### The spend decision (2026-10-19, branch `dec-inside-out`; design of record, implemented)

`SearchPlayer` is no longer the `meta` script with finders bolted on. The finders report; **one spend decision**
(`SearchPlayer._spend`) makes every purchase; `ScriptedPlayer` is actuation only for it (orders, book spots, send
costs, queue capacity, step bookkeeping). The base strategy's scheduled rushes, power reflexes, reactive-defence alert
and eco gate never run for the search player (`base_rushes` is gone). Data flow of one decision:

```
Observation ──> belief (OpponentBelief), reaction policy memory, rush detector, verdict cache      (B4a: obs only)
     │
     ├─ thinks (forks on the belief state; result applies latency_ticks / rush_latency_ticks later)
     │    vuln report ──> armed reaction set; status safe | unsafe | unresolved | accept
     │                    unsafe + fix  ──> FixNeed(fix, cost, needed_by = failing plan's first purchase)
     │                    unsafe, no fix ─> danger (eco held until the next think)
     │    kill report ──> robust kill now ──> kill order / kill pending / counter-rush (race, survive)
     │                    nothing new affordable ──> kill curve K(C): plans affordable only after 1..N payouts,
     │                                               cheapest first, forked with cash C_N ──> save-for-kill hold
     │    checkpoints ──> R(t); an unheld checkpoint ──> FixNeed(needed_by = checkpoint deadline)
     │
     └─ _spend (priority order, one budget)
          1 reaction actions (powers, emergency buys, sells, targeting)          [policy decided on this obs]
          2 FixNeed: now < needed_by - fix_lead_ticks ? hold (cost - income until due) : buy
          3 kill order in progress (sends, Bloon Boost; rest of the rush reserved)
          4 save-for-kill hold (curve kill within kill_save_payouts payouts) only while the vuln report is
            safe / accept, no FixNeed, no danger, no rush response; cash there -> kill think now, held plan first
          5 line step (LineMixin._line_step: base strategy or planner line, a prior)  [not during 3, a response,
            or a fix being bought; never from held cash]
          6 eco (LineMixin._line_eco) only if no hold applies (fix, kill, danger, response, order) and above
            R(t) + a pending kill's reserve
          7 bananas
        ──> spend_trace (tick, cash, bought, held + reason, need, threat status), spend_stats
```

Rung 6 (2026-10-31, branch `dec-eco-above-holds`, `docs/strategy/results/pro_paired_2026-10-31.md` "Reading"): with
the behaviour key `eco.above_fix_hold` a FixNeed in its hold state no longer blocks eco (eco spends only the free cash
above the fix `HoldAction`; a fix being bought still blocks) and with `eco.in_danger` the no-fix danger pause no
longer blocks it, both default False (champion 0 unchanged; `eco_held` still names the hold, `spend_stats`
`eco_above_fix` / `eco_above_danger` count those decisions).

Eco floor (2026-11-01, branch `dec-eco-floor`, `docs/strategy/results/pro_eco_floor_2026-10-31.md`; behaviour key
`eco.floor`, default False, True in `pro.json` / `pro_book.json`): right after rung 1, before every hold of the walk
(the fix in its hold and buy states, the rush response, save-for-kill, the danger pause, an urgent line step), the eco
window's sends up to its quota (`EcoPolicy.sends_per_round`, `_eco_quota_left`) go out from the cash the reactions
leave, above the window's `eco_reserve` (choice gate `eco/floor/quota`). It stands down while sends are on our field
(`SearchPlayer._field_danger`: a danger pause or a fix need set by a rush event's re-check, not by the periodic threat
think) and while a kill order is out; a window without a quota has no floor. Above the quota the rungs are unchanged.
`spend_stats` `eco_floor_<why>` (the hold it went above; `none`) and `eco_floor_off_field` / `eco_floor_off_order`.
Income target (2026-11-01, branch `dec-eco-target`, `docs/decision/ECO_INCOME_TARGET_2026-11-01.md`; behaviour key
`eco.target` = `"p25"` / `"p50"` / `"p75"`, absent by default, the key alone turns the floor on): the floor's licence is
`max(quota left, deficit)`, the deficit = the eco sends (`ceil((target - income) / gain)`, the income counting our sends
not yet acknowledged) that bring `income` to that quantile of the pro income curve (`decision/income_curve.json`,
built by `python -m bloonsim.decision.prolines income_curve`) at the next round's start, flat from the file's
`flat_from_round`. The quota's sends go first (the window's candidate, gate `eco/floor/quota`), the rest as an
`EcoOneAction` (gate `eco/floor/target`) on the window's first option, or, with the window off or none of its options
passing, on the round's pro `eco_send` from the curve file when it is unlocked and passes `min_eco_per_dollar`, else the
best `income_change / cost`; both within `eco_sends_limit`, counted in the quota's send count, with the same
stand-downs; `spend_stats` `eco_floor_target` counts the target's sends.

Rules: a FixNeed whose next report holds without it is dropped (the money was held, not spent: `fix dropped`);
the same fix keeps the earlier deadline across reports (no deferral loop: a plan the opponent affords now is due
now); the hold reserves the fix's cost less our income until the due tick. The save-for-kill hold ends with the kill
think it releases (a robust kill goes out through `_start_kill`, else the hold is dropped and the plan joins the kill
gate's failure memory). `kill_save_payouts` (2), `kill_curve_forks` (4), `kill_curve_plans` (6), `fix_lead_ticks`
(12). Every rule of the day stays: B1 (an unresolved report neither clears nor buys), I1-I4, power gate / scarcity /
reserve, early defence, counter-rush race, start offsets, defender model, B4a; determinism (everything in ticks).
`ScriptedBasePlayer` keeps the old base-script order (power reflexes, alert, a need bought at once, build, eco) for
the players whose defence *is* the script: the best-response rusher `br` (also `kill_save_payouts=0`: the yardstick
is unchanged) and the planner's line under evaluation. Removed with it (legacy third, review rec 5):
`search.threat_check` / `fix_search` / `kill_check`, the `vuln_finder=False` / `kill_finder=False` legacy branches
(now: no threat / kill thinks), `br:legacy`, presets `legacy_kill` / `legacy_threat`, `DefenceOrder`,
`Planner.on_unsafe`, and the fields `base_rushes`, `planner_replan`, `kill_save_horizon_s`, `kill_variants`,
`kill_boosted`, `kill_lives_margin`, `kill_refine`, `threat_variants`, `threat_boosted`. **The `vuln_finder=0`
ablation changed meaning:** before this branch it was the legacy threat check plus the base script's power reflexes
(the rows "`vuln_finder=0`" in the ablation tables below and in `DIAG_BR_2026-10-19.md`); now it is no threat thinks,
no reaction policy (the policy is built only with the vulnerability finder) and no powers at all (the spend decision
has no scripted reflexes; only `ScriptedBasePlayer` keeps them). Old and new `vuln_finder=0` numbers are not
comparable. Tests:
`tests/decision/test_spend.py` (planted round-18 BFB: the fix money held to `needed_by - 12`, then bought; dropped
by a later safe report; planted curve: one-payout kill held, released, dropped without a survival verdict) and
`test_search_player_without_match_is_the_base_strategy` (unbound: exactly the line, i.e. meta with rushes, power
reflexes and alert off). Not measured in matches (AGENT_RULES): the coordinator's wave evaluation decides.

**As of `act-actions` (2026-10-21): the rungs are the default arbiter over a candidate list.** `_spend` reads
*candidates -> arbiter -> emit* (`decision/actions.py`, `docs/ACTION_SPACE_SCOPING_2026-10-19.md` §2.1): every
decision builds a `Candidates` list of typed, costed, gated `MacroAction`s (`ReactionAction` = the policy's actions,
`FixAction` over the `FixNeed`, `SendPlanAction` over the `KillOrder`, the save-for-kill `HoldAction`, `LineStepAction`
= the line's next step, the eco-rung reserves R(t) / pending kill as `HoldAction`s, `EcoSendAction` = the window's
ranked sends, `CollectAction`); `PriorityArbiter` walks the seven rungs above with the same conditions and emits each
choice through the existing `ScriptedPlayer` helpers (an `Actuation` holding the decision's budget and pending list);
every hold of cash is a `HoldAction(amount, until, reason, source)` with reasons `fix` / `kill` / `reserve` /
`pending` / `order` / `step` / `need`. **Order and conditions are unchanged** (the arbiter emits as it walks because
rung k's condition reads rung k-1's outcome: an order that expires on a decision frees the line step) and the
`spend_trace` content is unchanged; the headless matches of `tests/decision` are digest-equal to main `80455c9`
(`tests/decision/test_actions.py`, fixture `tests/decision/fixtures/actions_digests.json`). Gates (`GateRef(kind,
query_id, verdict)`): a `SendPlanAction` carries the kill think's robust verdict (`kill@t<tick>`; a counter-rush its
held / survives / race mode; a pending kill its think's), a `FixAction` the report whose fix search held
(`threat@t` / `event@t`, or the unheld checkpoint), a `ReactionAction` the policy's, a `LineStepAction` the line
(prior, no verdict), an `EcoSendAction` "no hold applies". Every emitted choice and hold goes to
`SearchPlayer.spend_records` (the `DecisionRecord.candidates` / `choices` / `holds` rows of §2.5; since
`act-candidates` also into the persisted `DecisionRecord` of every decision, "Decision and fork logs") and every option
(kill order, fix need, pending kill, save-for-kill hold) writes a start row with its gate and an end row with the
outcome to `SearchPlayer.option_log` (ALPHAGO §2b; the same rows are the record's `options`). `KillOrder` and
`FixNeed` moved to `decision/actions.py` (the
progress records of the two extended options; re-exported by `player.py`). A later arbiter may reorder only within
what the gates allow (§2.4); the rungs are no longer the only possible arbiter.

**Module map and contracts** (all under `bloonsim/decision/` unless noted):

| Module | Contract | Status |
|---|---|---|
| `rushes.py` `enumerate_sends` | Every send plan a sender can afford from a cash amount or interval at its unlock round: bloon type x count, camo / regrow, mixed waves, spacing, Bloon Boost, the loadout's offensive powers; prices from the send quote; cheapest first, deterministic order. Shared by the kill and the vulnerability finder. Replaces `analysis/sends.py` `affordable_rushes` (homogeneous rushes only). | in flight on branch `dec-kill` (B7) |
| `killfinder.py` | Forks each plan on the exact engine against the opponent's board from the belief; verdict kill / not kill / unresolved. A kill must hold against the opponent's reactions (the reactions policy on their side, with buys and sells up to the belief's cash upper bound). Unresolved escalates to a longer fork and is never a kill. Runs every decision tick within a forks-per-decision budget (cheapest first, stop at the first robust kill, cache by board signature); forks/s and time per decision are measured. | in flight on branch `dec-kill` (B8) |
| reactions policy | ONE policy object that both the fork's defender and the live player call: Tower Boost, Red Hot Spikes, the other loadout powers, farm sells plus emergency buys, targeting changes, abilities. Same state in, same reactions out, in the fork and in the match (today the fork fires Tower Boost at first spawn and the scripted layer may withhold it, §6). | `reactions.py` `ReactionPolicy` on branch `dec-vuln` (B3; §1 "Vulnerability finder and reactions"); the kill finder shares its helpers, its opponent reactions are still its own timing rules |
| `vulnfinder.py` | The opponent's affordable rushes (from `enumerate_sends` over the belief's cash upper bound and their powers) forked against our board with our reactions; verdict held / not held, and for held the reaction that holds. Replaces the 30 % lives tolerance (`config.py` `threat_tolerance_frac`): a leak is acceptable only if the planner's line still holds against best response. Shares the fork budget with the kill finder. | `vulnfinder.py` on branch `dec-vuln` (B3; also judges checkpoints, B9); tolerance `vuln_tolerance_frac` 10 % + the no-rush baseline's leaks until the planner exists |
| `belief.py` | Opponent cash as an interval from the exact income model (payouts, eco, farms, banks and interest, discounts), tightened by observed spending and inferred sends; eco; banks; powers and cooldowns from activations; queued sends kept and paid; the opponent field seen with a view latency. Invariant, tested: the interval contains the true cash at every income tick. | in flight on branch `dec-belief` (B4b) |
| `checkpoints.py` `reserve_schedule` | R(t) per checkpoint: what we must hold (cash or defence) at t so that the rush the opponent can afford by banking until calendar round r is held; built on `analysis/eco.py` `max_cash_at` / `latest_safe_buy`. Consumed by the vulnerability finder and the planner. | in flight on branch `dec-belief` (B2) |
| `bounds.py`, `bounds.json` | The opponent cash model (user decision 2026-10-19: a reasonable estimate with named, tunable slack instead of the worst case, because the bot reacts in real time) and the per-round leak tolerance; one JSON for every tunable, fitted from the real-match dataset. Consumed by the planner's judge, the checkpoint schedule, both finders. | branch `dec-bound` (§9) |
| `lines.py`, `planner.py` | A line = the eco/build sequence (eco sends, buys, upgrades, sells, power uses, with timing) as a searched object; the `meta` script is its initial point. Hard constraint: no hole against a best-response opponent now or at any checkpoint; objective: income and board strength against the opponent's best line. Re-planned in the match when the belief or the board changes. | in flight on branch `dec-plan` (B10, B11) |
| `bloonsim/eval/`, `tools/evaluate.py` | Opponents: best-response searchers and exploiters; scripted pool only as a smoke test. Randomisation (map, side, seed, jitter, reaction delay, belief noise); Wilson / Elo CIs, SPRT, an exploitability summary. Replaces the §5 tables. | harness on branch `dec-eval` (B5): `br` (kill finder aimed at the bot), exploiter pool, jitter, Wilson / Elo / SPRT, exploitability summary, ablation mode; no belief noise yet (§5) |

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
             Observation (own_field_sends: the waves on our own track)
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
                      | results apply latency_ticks (1.4 s, the live p95) later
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
use `kill_finder_forks=2,kill_finder_ticks=6000`. The forks run inline by default; `fork_workers=N` spreads them
over a spawn worker pool with identical results ("Fork executor and budgets" below: 6-9x the forks per 0.1 s on 16
workers); an anytime search that continues across decision ticks is the open lever.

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

**Frozen defender (2026-10-19, branch `dec-fixes`).** In the park search-vs-meta match (seed 1, to round 22,
`tools/bench_trigger.py match`) the player sent robust kills at rounds 13, 20 and 21 (every send issued and
accepted, at the order tick) and meta finished on 150 lives. Diagnosis per sent kill (the plan re-forked on the true
state at the think tick, the no-rush fork to the plan's horizon, our sends, the opponent's actions): not I3 (no
partial or delayed send), not I4 (the true-state refork with meta's real, lower cash also says kill), but the fork's
defender model. (1) A lone boosted BFB ($2500) is a 150-life robust kill on the true state; in play meta upgraded and
placed a tower with the income of the ~33 s the BFB needs to cross and leaked nothing: in the fork the defender buys
nothing (sell-and-upgrade spends only the cash at the first spawn). (2) A `1xZebraSpaced1` ($125) thought 180 ticks
later was a 150-life kill because our own BFB was queued toward them: the 30 s no-rush baseline ended before it
arrived. Fixes: (a) the no-rush baseline runs to the longest plan horizon (a death within `sim_s` is still
`already`) and its first leak caps every fork: a kill dying at or after it is `unresolved`
(`KillResult.natural_leak`; on the park r13 meta board the frozen board leaks 60 lives to the natural rounds before
40 x Pink "kills"); (b) the `income` reaction (`SearchConfig.kill_finder_reactions` default; opt-in for
`find_kill`): from the first spawn on, every second, the defender spends its cash (income and pops included) on its
cheapest legal upgrades (`reactions.sell_buy_actions(sell=False)`; exported state only when the cash reaches the
cheapest upgrade). After the fixes no kill is sent in that match (`test_sent_kills_match_the_played_outcome`, slow:
every sent robust kill must kill in the play when the match lasts past the fork's death tick). The income model
now also places towers and buys the dearest upgrades, chosen by lookahead, after the dataset's p10 reaction delay
("Verdicts robust to what the opponent controls", branch `dec-robust`); the kill finder's verdicts against a
building opponent still need the replay check of D6.

**Defender cash (I4).** The kill finder's defender is funded with the opponent's cash upper bound
(`build_belief(consumer="kill")`: `model.cash_hi(opp_cash_margin, opp_cash_abs)` under every preset and regime);
the lenient estimate is the optimistic side for a kill (park r13, exhaustive: plans robust against a defender with
$0 are fragile against $3000).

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

**Late start** (2026-10-21, branch `train-belief-start`, G4_PLAN §3.1, FEATURE_QUEUE §6). The ledger above starts at
`initial_cash` at tick 0; a belief whose first Observation comes mid-match (a screen-fallback attach, a planted
position that binds a `SearchPlayer`, a stage-3 branch rollout) used to credit every payout since tick 0 at the
initial income, see none of the eco bought before, subtract the whole visible board and so read a wrong interval
(`hi = 0` on a big board; meta vs meta on Park at round 8: [1706, 3265] with the true cash 12). Now the first
`update` at or after the first payout tick (before it no fact the ledger needs can have been missed) calls
`_start_late`: `late_start = True`, `history_from_tick` = that tick, no retroactive payouts, cash `[0, hi]` and income
`[min_give_cash_amount, hi]` from the pure `late_start_bounds(gd, tick, round, payouts, monkey_town=, max_income=)`.
Its cash is `analysis.eco.max_cash_bound` from tick 0 at the best eco per dollar unlocked by that round with no
inflows (the most any eco line holds at that tick having bought nothing; every tower and seen send then comes off
it, which keeps it a bound since a dollar spent loses at least its face value in the relaxation). Its income is
**not** that plan's income (the cash plan stops investing ~1 / ratio payouts before the tick, so its income is below a
line that kept investing: 365 at round 10 against a meta line's ~500, the initial 250 at round 6) but the
always-invest bound: every dollar into eco at that ratio the moment it arrives, clamped at `max_give_cash_amount`
(542 / 984 / 1406 / 2263 / 5207 at the first ticks of rounds 6 / 10 / 14 / 18 / 22; cash 4900 / 9119 / 13033 /
20981 / 48274 before the board comes off). Monkey Town counts when its upgrade is on
the first visible board (or when the board is hidden). The first `_board` subtracts the board as for any belief and
credits, per farm / bank seen, `banana_round_hi x round` to `ledger_hi`, `x_hi` from the bank's `MaxMoney` and its
IncomeChange `x round` to the income upper bound (this round's values: they only grow); after that first update
`ledger_lo = max(ledger_lo, 0)`. The banking regime of the cash model (`OpponentCashModel.regime`) counts, before
any eco send, the payouts the belief watched (`payouts_observed()`, from `history_from_tick`) rather than since tick 0:
a late start has not watched them bank. `error_summary()` carries `late_start` and `history_from_tick`. Every belief
first updated before the first payout tick (every harness game: the period jitter is 4-8 ticks and the phase is below
the period) is byte-equal: `tests/decision/test_belief_late.py` pins sha256 digests of `(cash lo, hi, income lo, hi)`
at every tick of eight matches recorded on main `9b3696c` before the change. Planted late starts (one observation per
tick; meta, `eco_greedy_line()`, `pool:greedy_farm` and `bank_farmer` against meta on Park, the last two kept alive by
the test to reach round 25; attached at rounds 6 / 10 / 14 / 18 / 22, checked for three rounds at every income tick):
true cash always in `[lo, hi]`, `hi > 0`, the lenient estimate > 0; the first `hi` is 2150 / 3934 / 5159 / 11890 /
28848 for meta (true 2 / 70 / 144 / 3795 / 921). Not covered: a `match.scenario` position starts at tick 0 whatever
its round, so a belief bound to one is not detected as late.

The B3 boards bind the player at round 10 with the opponent's cash hidden, so their three decision fixtures were
re-recorded (`tools/replay_decisions.py --record b3:base`, `b3:rhs:default:6.0`, `b3:farms:default:6.0`). The first
cash estimate moves from 4041 (interval [2990, 4041], regime `banking:15`: 32 payouts since tick 0 without an eco
send) to 2312 (interval [0, 4510], regime `eco`, income estimate 503 instead of 261); the first differing record of
every board is fork 1 of the first threat think (`question.attacker_cash`, `context.cash_regime`), every later diff
downstream of it:

| board | decisions | forks | threat broken / held | event broken / held | kill held / pruned | fixes bought (orders) |
|---|---|---|---|---|---|---|
| base | 79 -> 116 | 318 -> 332 | 27 / 90 -> 38 / 88 | 21 / 54 -> 24 / 60 | 125 / 1 -> 120 / 2 | 3 (Bloonchipper 2.1->21, plan:0, Bloonchipper 1->01) -> 2 (plan:0, plan:1) |
| rhs | 56 -> 101 | 260 -> 248 | 26 / 90 -> 34 / 88 | 7 / 35 -> 6 / 28 | 99 / 3 -> 91 / 1 | 3 (2.1->21, plan:0, plan:1) -> 2 (plan:0, 2.1->21 on an event) |
| farms | 114 -> 113 | 282 -> 289 | 39 / 115 -> 55 / 105 | 12 / 29 -> 12 / 29 | 78 / 9 -> 79 / 9 | 3 (Apprentice 1->12, 2.1->21, plan:0) -> 3 (plan:0, 2.1->21, Apprentice 0->22 $1200) |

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
and played on to the round-25 limit in a longer run. Since `dec-inside-out` (bf0ade2) `search:off` is no longer the
base plan: the decision player has no scripted power reflexes and, with preset `off`, no reaction policy, so the
boosted all-out kills it on round 14 with or without R(t) (bisected 2026-10-21, `dec-b2-fix`; adding the scripted
reflexes back alone makes it survive). The test now plays the base plan as `ScriptedBasePlayer` (preset `off`, the
planner's `line_player`): 45 lives left without R(t), 150 with it (checkpoint fix needs bought from round 3).
The schedule is pessimistic (the opponent's bound at a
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

**Hand-aimed towers** (2026-11-01, branch `dec-aim`). A Dartling Gun (ManualPassive) fires toward the pointer and a
Mortar (ManualActive) at a ground target; the pros aim them all game (D9 lists "Dartling aim" among the human
execution kinds), but no decision player sends `SetAimPoint`, and an un-aimed tower keeps its placement default
((x + 1, y): the darts fly due right). Measured on park (0-0 Dartling at the book spot (174, 14), three RedGroup1, 24
Reds): nobody aims 14 popped / 10 leaked; one fixed aim at the nearest track point 24 / 0; re-aimed every 6 ticks at
the first bloon in reach 24 / 0 (`tests/decision/test_dartling_aim.py`). The aim is therefore an execution kind
handled below the decision layer, as the **bot's aim policy, not real-game behaviour**: with `MatchConfig.hand_aim`
"auto" (the default) the engine re-aims, before each shot, every placed manual-mode tower that no `SetAimPoint` has
aimed (`flags["hand_aimed"]`) at the first bloon within the firing weapon's `TargetRange` (625 for the Dartling: the
whole field; the dart's CutOffDistance 781.25 is not used), else at the reachable track vertex furthest along the
track (`engine.weapons.auto_aim_point`; `fs_weapons.cpp` the same, digest-equal). With it the same board pops 24 / 0,
as fast as the 6-tick hand tracking. Every fork, every opponent model and the rusher get the same aim, so verdicts
assume an aimed Dartling; an explicit `SetAimPoint` (the pro replayer's recorded aims) switches the stand-in off for
that tower; real-trace replays and verification run `hand_aim` "off" (Python only). Live, `bloonsim.live.aim.AimPolicy`
computes the same point from the Observation and emits a `SetAimPoint` when it moved more than 8 px (once per
decision); since 2026-11-01 (`live-aim-act`) the live actuator presses it (`docs/live/G3_PLAN_2026-10-21.md` §0).
**Known gap (accepted, the simulator is not changed):** the engine stand-in aims each Dartling separately, but the
client has **one shared point**: a pointer move over the map is a hover point that `CTowerManager::Input` applies
every frame to every ManualPassive tower whose own footprint does not contain it (static analysis of the 6.24 binary,
`docs/live/DETECTOR_STATIC_2026-11-01.md`, CBaseTower+0x264). Live, all Dartlings therefore get one point (the first
bloon in reach of any of them, else the first Dartling's furthest reachable track point, clamped to the map), so with
two or more Dartlings far apart the forks assume a better aim than the client delivers. Mortars are aimed one by one
(their own target screen), as in the engine. Also live only: no aim while a Heli Pilot follows the pointer (the same
hover point steers it).

**The policy** (`ReactionPolicy.decide(ReactionView)`, called at the player's decision ticks, live and in forks):

* *trigger*: each opponent send whose first bloon appeared on our track (`Observation.own_field_sends` entries
  flagged `new`, read from every observation by `ReactionPolicy.observe`; §3 "Observation") adds its RBE to a window
  of `react_window_s` (8 s); the policy triggers at the first decision where the window reaches the arming's gate, or our lives dropped
  since the previous decision (`react_on_leak`). The gate is `max(react_min_rbe, react_gate_frac x RBE of the
  smallest judged rush)` (60 RBE floor, half the smallest rush), set per arming, so eco sends do not fire reactions;
* *delay*: actions go out `react_delay_s` after the trigger (0 since 2026-10-19: on the decision that sees the
  wave; it was 0.25 s), at the decision cadence, stamped like the runner stamps any player action
  (`react_stamp_ticks`, the runner's reaction delay, 0 by default);
* *actions*: every armed reaction's actions once, in order; an action refused as not possible yet
  (`power_not_ready`, `power_locked`, `insufficient_cash`, `ability_not_ready`) is re-issued at the next decision,
  up to `retries` (30) times;
* *arming*: the think's armed set applies at the first decision after `latency_ticks`; a fork copy
  (`fork_copy(set, from_tick, gate)`) carries the live memory (window, last lives, pending retries) and keeps the
  currently armed set until that tick, exactly as the live player does. An arming during a response (the previous
  set triggered within the window: a think on the rush itself) keeps the trigger, so the new set's reactions go out
  at the next decision, and never re-issues a reaction already fired in that response (before 2026-10-19 a
  re-arming reset the trigger and re-fired every action of the new set: a second Tower Boost, an upgrade bought
  twice).

While the policy responds (triggered within the window, or actions pending) the SearchPlayer pauses eco, builds and
scheduled rushes: the forks assume we spend on nothing else during the rush.

**Fork** (`VulnForker`, a `KillFinder` on our field: the opponent kept alive and paying with the belief's cash
bound at the plan's exact purchase ticks, a `queue_full` refusal retried on the next tick, Bloon Boost at its tick,
the B1 horizon). At every decision tick the forker builds the policy's view: our lives, and the waves whose first
bloon appeared on our track before that tick, exactly what the live player's `own_field_sends` lists at the same
tick: the waves that left the queue (`popped = arrived - queue length`, `arrived` = waves present at the fork point
+ accepted sends - sends in flight; waves never interleave, so they are counted in arrival order) plus the head once
it has spawned (its `remaining_count` read from the exported state, ~0.12 ms; while it has not, its first spawn tick
is predicted with the float32 recurrence and the state is read again only at the first decision after it, so about
one export per wave; with an interval spawn modifier, not in Boosts Only, every decision reads it). A wave at the fork
point counts as already seen when its first bloon is out (`_first_spawned`), as the belief keeps it.
Verdict: `dead`, `broken` (more than `tolerance + allowance` lives lost: the fork stops there), `held` (rush gone with
at most that), `unresolved`, `error` (a tick needed Python). `allowance` is the no-rush baseline fork's natural leaks
over the longest plan horizon (`VulnReport.baseline_lost`; a baseline death is `already`). Tolerance in the player:
`leak_tolerance_lives` by round bucket since 2026-10-19 ("Rush events and reaction cadence"; before:
`vuln_tolerance_frac`, 10 % of our lives, still used when the table is empty), capped by `threat_tolerance_max`.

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

**Trigger timing (2026-10-18, B4a).** Until then the live trigger read `SEND_STARTED` (the wave becoming queue
head) from the match; it now reads the Observation (`own_field_sends`), so a wave counts at the first decision after
its first bloon, later than before by the send's first-spawn delay (`2 x step`: 5 ticks for PinkGroup1, 59 for
WhiteSpaced1, 71 for BlackSpaced1, up to 719 for ZOMGSpaced1), rounded to the 6-tick cadence. Fork and live player
both register a wave at the same decision tick (the forker models the same cadence), so the acceptance test's
reaction ticks stay identical between fork and play. Measured consequence on the `rhs` board: Red Hot Spikes at the
default 0.85 of the route now comes too late for `6 x White+r` (2 lives lost instead of 0); at 0.7 it holds it (the
test uses 0.7). The default spot (`red_hot_spikes.path_fraction` of the strategy) is worth re-tuning for the later
trigger.

**Limits.** The fork assumes the base plan spends nothing between the think and the
rush. Reaction actions are fixed at think time (a tower sold or upgraded since makes an action fail, never a different
one). The armed set is one per think; two rushes needing different reactions get the one covering more of them.

**Verdict semantics after the correctness review (2026-10-19, branch `dec-fixes`;
`docs/decision/REVIEW_CORRECTNESS_2026-10-19.md`).**

* *Complete reports (B1).* `find_vulnerabilities` first forks every plan without reactions (or infers it by subset
  pruning), then spends forks on reaction sets plan by plan; an escalation may not spend the no-reaction forks owed
  to later plans. Plans the budget still leaves without a verdict, and plans held without reactions while a risky
  armed set (a targeting change) was not forked on them, are listed in `VulnReport.unjudged`. `complete` = none
  unjudged; `safe` = no failing plan **and** complete; `status` = safe / unsafe / unresolved. Consumers: the live
  player treats "unresolved" as neither a hold nor a break (the danger pause is not cleared, `_threat_safe` stays
  off so `_skip_threat` does not repeat it, no fix search, no re-plan, the field verdict is not held, no counter-rush
  is cleared); `checkpoint_judge` and `planner.checkpoint_check` report it not held (`CheckpointResult.complete`,
  `evaluated` / `plans_total`, `exhausted`). Superset pruning ("broken: superset of a hopeless plan") now applies in
  the reaction phase, after the plan's own no-reaction fork.
* *Event-tick forks (I2).* The reaction policy decides before the thinks and, in the simulator, its actions reach the
  match after `act`; the player stamps them into every belief state of the decision at `obs.tick +
  react_stamp_ticks` (`build_belief(own_pending=)`), unless `early_submit` already put them in the match, and the
  forker delivers the results of our actions pending at the fork point to the fork's policy at its next decision. The
  simulator and the live early path now give identical forks and orders (test).
* *Survive rule (I1).* The counter-rush survive re-check (`find_vulnerabilities(live_armed=True)`) forks every plan
  once with the live policy exactly as armed (`fork_copy()`: its set and trigger, no catalogue, no candidate sets,
  no re-arming). The verdict only clears a counter-rush and never arms anything, so "survives" means the reactions
  the live player will execute leave >= `counter_rush_min_lives`. (The alternative, arming the survive search's set
  when its due applies, would let a survive check change the live reactions.)
* *Allowance (M1).* The baseline records every natural leak (`ForkOutcome.leaks`, `VulnReport.baseline_leaks`); a
  plan's allowance is the baseline's loss before the plan's horizon ends (also in `fix_with_reactions`); the event
  re-check takes the last periodic baseline's leaks from the event tick on.
* *Rejected sends (M2).* A send refused for a reason other than a full queue makes a weaker rush than the plan: the
  fork is `unresolved` (never `held`), with the refusal in its note.
* *Kill gating order (M3).* Kill dues apply after the rush-event detection; on an event decision the event's kill think
  supersedes them (they go through the counter-rush gate).
* *Head with first tick -1 (M6).* `ReactionPolicy.observe` asserted that no `own_field_sends` entry has an unknown first
  tick (interval spawn modifiers: not in Boosts Only). **2026-10-31 (`dec-interval-heads`):** the target is the Battle
  Arena ladder (Arena rules, 2026-10-28), whose Bloon powers Crowded Bloons (IntervalMult 0.66667) and Jam Packed (0.5)
  are interval spawn modifiers: the observation then lists the spawning head with first tick -1 and `new` False
  (`match.observation.own_field_sends`: its `(remaining, timer)` is off the fresh-wave recurrence), and the pro
  yardstick hit the assertion twice (`(-1, 'LeadGroup1', 'Lead', 2, 4, False)`, `(-1, 'YellowGroup1', 'Yellow', 1, 5,
  False)`). The assertion is gone; `reactions.IntervalHeads` resolves such a head for `ReactionPolicy.observe`,
  `RushDetector.observe` (the player's and the belief's, which now reads every observation) and `VerdictCache.observe`:
  new once, at the first observation that lists it (it is the previous observation's head when the bloonset is the
  same and `spawned` did not drop; a known first tick of that head is kept), first tick estimated as `obs.tick - 1`
  (the latest it can be; late by at most the observation gap), and the finished-wave entry the observation lists later
  for a short wave (its first spawn recomputed without the modifier can come after the wave finished) is not new a
  second time. Entries with a known first tick pass unchanged (the observation's own tuple), so Boosts Only play is
  unchanged. Not changed: the observation builder (Python and `fs_obs.cpp` still list -1, by design). **2026-10-31
  (`dec-interval-readers`):** the remaining readers now read through an `IntervalHeads` of their own too: the
  `opponent.py` ledger belief (`OpponentModel.update`), the `live/loop.py` new-send log (`LiveLoop.on_frame`), the
  `declog.py` recency filter (`DecisionLogger`, every act) and the player (`SearchPlayer.field_sends`, every act),
  whose entries feed the `_pre_wave` snapshot and the margin arbiter's `features.state_features(sends=...)` recency
  filter (a pure function: it owns none; `train/econ.py`'s single planted snapshots still pass the observation's
  own entries). Tests: `tests/decision/test_interval_heads.py`.
* *Verdict cache (`dec-reuse`, `decision/verdicts.py`).* A think seeds only forked plans (an unjudged plan of an
  exhausted report has no entry); `VerdictCache.threat_status(plans, ...)` answers "safe" only when every plan has a
  valid held verdict under the armed set, "unresolved" when one has none (a held `threat_head` alone is not "safe");
  the anytime loop's belief funds the kill forks' defender with the cash upper bound (I4; its threat forks set the
  attacker cash explicitly); a "verdict-kill" goes through `_start_kill` / the counter-rush gate, so the
  affordability rule applies to it (with no funding record: free cash now). Open: the loop's kill forks do not run
  the kill finder's no-rush baseline, so the frozen-defender cap does not apply to them (`verdict_cache` is off by
  default).

**Affordability rule (I3).** A kill or counter-rush result becomes an order only if it can still be sent as planned:
the think's funding (`KillResult.funding`: cash + the horizon's payouts + the sells) less the purchases issued since
the think (`SearchPlayer._spend_log`, 30 s; the think's own decision's reaction purchases are already out of its
cash) pays the plan, and a boosted plan still has its Bloon Boost; otherwise the result is dropped (`kill dropped
...; re-think`, `kill_gate_stats["dropped_unaffordable"]`) and the next decision thinks again. The kill think's cash
leaves out this decision's reaction purchases (their Place / Upgrade prices, carried on the react `_Pending` and
spent from the act's budget first).

### Fork executor and budgets (2026-10-18, roadmap B8/B9)

**Why processes.** A fork is a strict `Rollout` on the C++ engine; the engine keeps the GIL on any board with towers
and serialises Sims process-wide (PERFORMANCE.md §10.10), so the two finders' forks can only run in parallel in
separate processes. `decision/forkpool.py` is the one executor of both finders:

* `InProcessExecutor` (`SearchConfig.fork_workers = 0`, the default): the forks run in the deciding process, one
  after another, exactly as before;
* `ForkPool(gd, workers)` / `shared_pool(workers, gd)` (`fork_workers = N`): N persistent **spawn** workers, each
  loading the GameData once (pickled once by the parent, fingerprint checked) and checking the extension
  (`fast.require_extension`: missing, stale ABI or sources newer than the build). Per think the parent pickles the
  finder's base once (its scalar attributes and `Rollout.state`, the GameData replaced by a persistent id) and sends
  it to a worker with that worker's first job of the think; workers keep the last 6 bases. A job (`ForkJob`) is the
  plan (send schedule, Bloon Boost tick), the reaction set (kill: reaction names and the leak hint; vulnerability:
  the fork copy of our `ReactionPolicy`, its set key, the baseline allowance), an optional horizon and the
  escalation level; its record (`killfinder._Fork` / `vulnfinder.ForkOutcome`) comes back pickled. Workers never
  export a fork's state: the verdict is read from the native accessors.

API: `s = executor.open(finder)`, `s.prefetch(jobs)` (speculative), `s.result(job)` (blocking), `s.close()`;
`KillFinder` / `VulnForker` take `executor=` (None: `forkpool.resolve_executor`, in-process unless `set_default`
installed a pool) and wrap it as `finder.fork(job)`; `find_kill`, `find_vulnerabilities`, `fix_with_reactions` and
`checkpoint_judge` pass it through. Their verdict logic is unchanged; only `kf.run(...)` became `kf.fork(job)`.

**Speculation and determinism.** The searches stay sequential and adaptive (pruning, robust re-checks, binary
refinement, reaction sets until one holds). On the pool each search announces what it will probably ask next and
idle workers start it: the no-reaction forks of the next plans that are not pruned / inferred at that moment
(`lookahead` = one per worker by default, `fork_lookahead`), the robust re-check of an arriving kill, the single
reactions of a fragile kill, a failing plan's joint and holding / rescue sets, the armed-set verification forks
(all at once), the escalated re-run of an arriving unresolved fork, the vulnerability baseline together with the
first plans (guessing no natural leak, allowance 0), and the whole candidate x threat grid of the fix search. The
search consumes records in its own order and **counts its budget on consumption only**, so verdicts, budgets and
traces are identical on 0, 1 or 16 workers and independent of completion order (tested); forks never consumed cost
CPU, not budget (`PoolStats.speculative_wasted`).

**Hard failure** (`ForkPoolError.kind`): `extension` (checked in the parent before any worker starts and in every
worker), `init`, `crash` (a worker died: the pool is unusable), `error` (a job raised; worker traceback), `native`
(a fork needed the Python engine: verdict `error` with `NativeRequired`; the pool is strict by default, the
in-process executor keeps the old `error` verdict unless `strict=True`). A failure of a speculative job is raised
only if the search consumes it. `SearchPlayer` re-raises `ForkPoolError` instead of falling back to its base plan,
with the one exception below.

**Refused native specs** (2026-10-22, branch `dec-native-guard`; `docs/simulator/NATIVE_GAPS_2026-10-22.md` §5 / §6).
The C++ engine refuses two tower families today (Heli Pilot x/4: its Support Chinook aircraft; Cobra 2/x and x/2:
player-level tasks), so a strict fork on a board holding one dies at its first step. There is no Python fallback in
the pool (a Python fork is 180-250x slower: minutes per think). Three Python-only guards instead: (1) **candidate
filter**: `bridge.upgrade_native(gd, type, seq, path)` (= not `_upgrade_refused`, memoised) keeps every upgrade *we*
generate out of a refused tier: `reactions.sell_buy_actions` (also the kill finder's defender `income` reaction),
the catalogue's `buy:` reactions (`reactions.upgrades_native` over the candidate's actions), `counters.fix_candidates`
`up` / `up2`, `resolve_fix`, `_sell_up`, and `SearchPlayer._defence_candidates`; on boards without those towers
nothing is filtered (byte-equal). (2) **`unsupported` think**: before any prep, grant or fork, `_native_refusal`
runs one `bridge.check_supported` on the think's belief (memoised per belief within the act) plus a walk of its
pending UpgradeTowers; a `spec` reason (or a refused pending upgrade, kind `action`) makes the threat / event /
survive / kill / counter think (and the anytime loop's tick) `unsupported`: no fork, no budget, no `_Due`, the
previous verdict stands, the think's timer advances as if it had run, and one order line is written per distinct
reason per match (`think_unsupported` per kind; `report()["thinks"]["unsupported"]`). Every other reason kind is
left to the forks. (3) **soft think error**: in `_collect` (deferred) and the inline `act` handler, a
`ForkPoolError` of kind `native` whose reason is `spec: ...` or `action: UpgradeTower ...` (`thinks.soft_native_error`)
is counted (`think_soft_errors`), logged once per reason and dropped (the think's busy flag reset as for any think
error); the act goes on. Every other kind (`crash`, `extension`, `recipe`, `error`, a `tower_state` / `task` native
reason) stays hard. Left: the kill finder's defender "big" upgrade (`killfinder._upgrades_dearest_first`, owned by
`c10-forks`) can still fork an opponent Heli into x/4; that case is a soft error. The ports (`sim-lives-native`,
`sim-heli-chinook`, `sim-cobra`) remove the refusals; the guards then filter nothing.

**Escalation** (`SearchConfig.fork_escalate`, default 2.0; 0 = off; `KillFinder.fork`): an `unresolved` record is
re-run once with the horizon x 2 from the fork point when the think's budget has room for the whole re-run (one more
fork, and its full horizon in ticks); both runs are counted, and the record says so (`PlanVerdict.escalated`,
`ForkOutcome.escalated`, in `kill_trace` / `vuln_trace`: "unresolved at T (L lives) -> held at T2 (horizon x2)", or
"unresolved; not escalated (budget)"). The fix search's forks are a fixed grid and do not escalate (an unresolved
fork keeps its penalty). Direct callers of `find_kill` / `find_vulnerabilities` get `escalate=0.0` unless they ask.

**One budget per decision cycle** (`CycleBudget`): the thinks launched in one `act` share `fork_cycle_forks` /
`fork_cycle_ticks` (0 = no shared cap, the default: each think keeps its own 24 forks / 60 000 ticks, the fix search
its 14 forks); a think gets its own budget capped by what the cycle has left, and spends what it consumed
(`SearchPlayer.cycle_log`). A think may overshoot by its last ungated fork (the robust re-check of a kill).
**Priority rule** (`fork_priority`, `forkpool.think_order`): `"kill"` or `"vuln"` fixed; `"auto"` (default) runs the
kill think first when the last kill think found a robust or a fragile kill (a kill exists without the opponent's
reactions), else the threat think first (whether or not the board is at risk: survival first, the order before the
shared budget). A think whose turn comes with the cycle exhausted waits for the next act.

**Measured** (2026-10-18, this machine: 16 cores; `tools/bench_forkpool.py boards`, results in
`docs/decision/results/forkpool_boards.json`; meta-vs-meta boards, attacker player 0 with at least 2000 $, the
player's think budgets 24 forks / 60 000 ticks, escalation on). "Batch": 48 independent no-reaction kill forks at
once (mean 4200-5500 simulated ticks each), the executor's throughput at full load. "Kill" / "threat": wall seconds
of one `find_kill` / `find_vulnerabilities` think (11-16 / 16-24 forks consumed, identical on every worker count).

| board | | 0 (in-process) | 1 | 4 | 8 | 16 |
|---|---|---|---|---|---|---|
| park r13 | batch forks / 0.1 s | 1.26 | 1.00 | 3.46 | 5.94 | 7.47 |
| | kill / threat think s | 0.53 / 1.16 | 0.67 / 1.58 | 0.31 / 0.59 | 0.36 / 0.57 | 0.46 / 0.43 |
| park r22 | batch forks / 0.1 s | 0.84 | 0.77 | 2.80 | 4.72 | 7.48 |
| | kill / threat think s | 1.69 / 1.11 | 1.74 / 1.39 | 0.53 / 0.49 | 0.35 / 0.37 | 0.19 / 0.36 |
| offside r13 | batch forks / 0.1 s | 0.98 | 0.96 | 3.36 | 5.81 | 9.19 |
| | kill / threat think s | 1.16 / 1.28 | 1.39 / 1.36 | 0.39 / 0.47 | 0.27 / 0.32 | 0.23 / 0.23 |
| offside r22 | batch forks / 0.1 s | 0.75 | 0.71 | 2.68 | 4.03 | 5.96 |
| | kill / threat think s | 1.96 / 1.90 | 2.04 / 2.06 | 0.61 / 0.97 | 0.45 / 0.52 | 0.19 / 0.43 |

**Re-measured** (2026-10-18 22:11, main `4ef0dc6` = code `e698001`, after the native Observation path and C4b;
`tools/bench_forkpool.py boards 0,4,8`, `docs/decision/results/forkpool_boards.json` now holds this run, the first one
is in git history; load average 16-35 during the run, mean ~23, other agents' pools running). Same boards, same forks:
mean fork ticks, forks consumed, verdicts and budgets are identical to the first run and across worker counts.

| board | | 0 (in-process) | 4 | 8 | batch × vs first run (0 / 4 / 8) |
|---|---|---|---|---|---|
| park r13 | batch forks / 0.1 s | 3.49 | 10.56 | 12.89 | 2.8 / 3.1 / 2.2 |
| | kill / threat think s | 0.19 / 0.54 | 0.17 / 0.37 | 0.25 / 0.33 | |
| park r22 | batch forks / 0.1 s | 2.56 | 7.28 | 12.34 | 3.0 / 2.6 / 2.6 |
| | kill / threat think s | 0.51 / 0.39 | 0.23 / 0.19 | 0.14 / 0.10 | |
| offside r13 | batch forks / 0.1 s | 3.12 | 9.15 | 17.18 | 3.2 / 2.7 / 3.0 |
| | kill / threat think s | 0.39 / 0.39 | 0.19 / 0.19 | 0.16 / 0.17 | |
| offside r22 | batch forks / 0.1 s | 2.31 | 7.44 | 11.86 | 3.1 / 2.8 / 2.9 |
| | kill / threat think s | 0.58 / 0.63 | 0.24 / 0.44 | 0.19 / 0.25 | |

The executor's throughput rose 2.2-3.2× on every board and worker count (a fork is ~3× cheaper on the engine: C4b
and the native paths since the first run), in-process thinks take 0.19-0.63 s instead of 0.53-1.96 s, and 8 workers
now give 12-17 forks per 0.1 s (more than 16 workers did before) with thinks of 0.10-0.33 s. Scaling over in-process:
2.8-3.2× on 4 workers, 3.7-5.5× on 8 (load ~23). Transfer unchanged (40-53 KB, 1.5-2.1 ms pickle, 1.4-1.8 ms
unpickle + Rollout); speculation wasted 37 / 104 of 369 / 436 jobs on 4 / 8 workers (10 / 24 %). The bullets below
describe the first run.

* **Transfer**: the base is 40-53 KB pickled; 1.6-2.1 ms to pickle in the parent (up to 6 ms with all cores busy),
  1.4-1.9 ms to unpickle and build the strict base Rollout in a worker (up to 5 ms busy): about the cost of 1/40 of
  one fork, once per worker per think. A job is a few KB. Pool start-up (16 spawn workers, GameData pickled once):
  0.15-0.3 s, once per process (`shared_pool`).
* **Throughput** scales 2.7-3.4x on 4 workers, 4.0-6.1x on 8, 6-9.4x on 16 (the cores do not all run at the same
  speed, memory traffic; PERFORMANCE.md §10.10 saw the same flattening for whole matches). One worker is 5-25 %
  slower than in-process (its speculative fork can delay the needed one; use >= 4 workers).
* **Think latency** falls 3-10x at 16 workers, to 0.19-0.46 s; it is bounded by the searches' dependency chains
  (no-reaction fork -> robust re-check -> refinement; baseline -> plan -> joint set -> single sets -> armed set), not
  by throughput. The speculation costs CPU: over the 8 thinks, 36 / 96 / 162 forks run and never consumed on 4 / 8 /
  16 workers (10 / 22 / 33 % of the jobs).
* **Results are identical** on 0, 1, 4, 8, 16 workers on every board (verdicts, budgets, traces; checked by the
  benchmark and `tests/decision/test_forkpool.py`).

**End-to-end, pool on vs off** (`tools/bench_forkpool.py match 15 20 park`, results in
`docs/decision/results/forkpool_match_park_r20.json`): the default SearchPlayer against `meta` on Park to round 20,
seed 1, once with `fork_workers=0` and once with 15 workers. **Identical** orders, kill trace (522 records), vulnerability
trace (1090), think outcomes, forks (1465), simulated ticks (4.44 M), 13 escalations, end tick and result. Think
latency as the player sees it (belief build + forks + result handling, `ThinkRecord.wall_s`):

| | kill thinks (21) mean / p50 / p95 / max | threat thinks (85) mean / p50 / p95 / max | match wall |
|---|---|---|---|
| in-process | 0.60 / 0.59 / 0.94 / 1.09 s | 0.62 / 0.31 / 2.58 / 2.81 s | 80 s |
| 15 workers | 0.26 / 0.19 / 0.63 / 1.32 s | 0.25 / 0.13 / 0.78 / 1.63 s | 44 s |

The max on the pool is a worker's first think (it compiles the C++ static tables for the map once); the rest of the
match wall is the player's Python side (observation, belief, the scripted base plan). A first run of this comparison
found a difference at round 18: the in-process escalated re-run of a vulnerability fork reused the policy copy the
first run had mutated (armed, fired, window), so it replayed the first run's verdict, while the pool re-ran a fresh
copy. Fixed (`forkpool.run_job` runs a copy of the job's policy; regression test); the in-process path was the wrong
one. **What the pool buys:** at the current budgets (24 + 24 forks per think every 3-4 s) a think finishes in
0.13-0.26 s typical instead of 0.3-0.6 s, and 6-9 forks per 0.1 s are available instead of ~1; the design-of-record
cadence (both finders every 0.1 s) is still out of reach for full thinks (11-24 dependent forks), so the next levers are
raising the per-think budgets at the same latency, or an anytime search that reuses verdicts across decision ticks.

### Rush events and reaction cadence (2026-10-19, branch `dec-react`)

**Why.** User, 2026-10-19: "The bot should react in real time to a rush and upgrade / build towers / counter rush
faster", "make sure the bot can react in real time in case a rush does occur", "it's ok to leak some bloons early
game to set up better later". Before, a rush was answered by whatever reaction set the last periodic threat think
(every 4 s) had armed, 0.25 s after the trigger, and the next threat / kill thinks waited for their timers.

**Rush event** (`reactions.RushDetector`, `SearchConfig.rush_trigger`). From `Observation.own_field_sends` (entries
flagged `new`, every observation): a wave joins the current cluster when its first spawn is at most
`rush_gap_ticks` (180) after the previous wave's last spawn (first spawn + (count - 1) x step: back-to-back waves
are queued); a cluster is a rush once its plain price (the catalogue price at the round; camo / regrow cost more, so
a lower bound) reaches `max(rush_min_cost, rush_income_mult x the belief's income lower bound)` = max(250, income):
the replay dataset's definition (`trace/dataset_tables.py` `RUSH_*`, a test keeps them equal). The event fires at
the decision that sees the crossing wave, and again each time the cluster adds the threshold's worth (a stream of
eco sends is one long cluster: it fires about once per payout). A decision where the reaction policy triggered
(its RBE gate or a leak) before the cluster reached the price is an event too (once per cluster). `"any"`: every
decision with a new wave; `"off"`: the timers only.

**Order of operations** (`SearchPlayer._act`; decision tick t = the first decision after the wave's first spawn,
at most one decision period, 6 ticks, later):

1. every observation: the belief (`OpponentBelief.update`: send inference sees the wave; its price comes off the cash
   bound at once through the open wave), the policy's wave memory and the detector read it;
2. results due at t apply (an earlier event's arming, defence order, counter-rush);
3. **the reaction**: `ReactionPolicy.live` decides; the armed set fires on t when the window reaches the arming's
   gate (`react_delay_s` = 0 now; the forks model the same value). With `SearchPlayer.early_submit` set (a live
   runner's hook) these actions leave here, before any think spends wall time; in the simulator the match waits for
   `act`, so they apply at t either way. No think is waited for;
4. **the event** (`_rush_event`): its record opens in `SearchPlayer.rush_events`; pending results of the same finders
   are dropped (the event's supersede them) and both timers restart from t;
5. **the vulnerability re-check** (`_vuln_think(obs, event)`, first in the cycle: `forkpool.think_order(...,
   rush_event=True)`): the first plan is the field itself (no further send; the waves seen are in the belief state,
   the head once its first bloon is out; horizon = the seen waves' crossing tail + the head's spawn span), then the
   opponent's lattice on the cash after the wave (`bounds.live_cash`, §9); no baseline fork (it would count the rush as natural leaks: the last
   periodic baseline's allowance is kept); the reaction catalogue's `buy` (with eco sells) and `sell_buy` reactions
   plus defence candidates the cash we hold now pays (pulled-forward plan steps, single upgrades, a new tower); a
   failing report runs `fix_with_reactions` on those. Result (arming, defence order or line change, the field
   verdict) after `rush_latency_ticks` = 60 ticks (1.0 s, the live p95 since 2026-10-22; 12 before);
6. **the kill think** on the same decision with the opponent's cash after the send (`build_belief` takes
   `bounds.live_cash`: the lenient estimate by default since the `dec-bound` merge, `cash_hi` with
   `cash_bound="worst_case"`; the record keeps the upper bound before the wave, after it, and the cash the plans were
   enumerated against); result after 12 ticks;
7. counter-rush step, then the base plan's orders (defence order first, eco and builds paused while the policy
   responds).

**Re-arming during a response** (`ReactionPolicy.arm`): the event's armed set applies while the rush is on the
field; the trigger is kept, its new reactions go out on the decision it applies, and a reaction already fired in
that response is not issued again (fork copies follow the same rule).

**Counter-rush** (`counter_rush`, default on). A kill found by an event's kill think (robust: `KillResult.kill`;
fragile kills within `dec-bound`'s slack when it lands) is held until a verdict for that event says we
**survive**: either the event's re-check is held (`VulnReport.safe`: the field plan and the opponent's remaining
lattice, within the leak tolerance), or a **survival re-check** (coordinator, 2026-10-19: leaking is acceptable when
it sets up a win) is: the same forks with the tolerance at our lives - `counter_rush_min_lives` (20) and no
natural-leak allowance, so every judged plan must leave at least 20 lives; a death or an unresolved fork (a leak
past the horizon) still fails it. It runs at once when the kill arrives without a held verdict, then at most every
`latency_ticks`, and neither arms nor buys anything. The kill is sent on the next decision after that verdict
applied, never before, and logged `kill <plan> counter-rush after opponent send at tick T (defence held|survives,
worst case L lives left, margin 20)` (T = the cluster's first spawn; L = the fewest lives any judged fork leaves). It
is dropped after `counter_rush_wait_s` (3 s). A kill found by a periodic think while the last event's verdict is not
held (within `react_window_s`) waits the same way.

**Leak tolerance** (`leak_tolerance_lives`, "from_round:lives"; since the `dec-bound` merge the default None reads
`decision/bounds.json`, §9.3: 35 lives before round 10, 15 from 10, 5 from 13, 0 from 22; this section's
measurements used the earlier local default 25 / 10 / 4 / 0), plus the no-rush baseline's natural leaks, capped by
lives - 1. The vulnerability finder arms the
cheapest set that keeps the loss within it, so a fix is bought only for a loss beyond it; a plan held with a loss is
logged once per round and plan (`accept-leak <plan> -L lives within tolerance T+B: no defence bought for it`).
`dec-bound`'s `bounds.json` table replaces this local default when it lands.

**Measured** (`tools/bench_rush.py boards match --workers 0 8 --max-round 23`, results in
`docs/decision/results/rush_latency.json`; 8 workers instead of the `pool` preset's 15: another sweep was running on
the machine). Ticks are simulated (1/60 s) and identical on 0 and 8 workers (same events, verdicts, orders);
wall ms are the deciding process's. "Detect" = event decision - first spawn of the wave that made it an event;
verdicts are given as the tick they apply, from the same first spawn ("trigger" events: from the event decision).

| scenario | events | detect ticks | first reaction | re-check / kill verdict applies | re-check think ms, in-process / 8 workers | event `act` ms, in-process / 8 workers |
|---|---|---|---|---|---|---|
| board `base` (16 x PinkGroup1 boosted) | 2 rush | 6, 6 | Tower Boost 12 ticks after the event (18 after the first spawn): 3 pink waves stay under the pre-armed set's gate, the re-check's arming fires as it applies | 18 / 18 | 856-867 / 375-475 | 1192-1347 / 473-533 |
| board `rhs` (6 x WhiteSpaced1+r) | 1 rush | 6 | none needed (the field held with no reaction, 0 lives lost) | 18 / 18 | 828 / 497 | 1168 / 606 |
| board `farms` (18 x BlackSpaced1 boosted) | 1 rush | 6 | sell-and-upgrade + targeting 12 ticks after the event (18 after the first spawn) | 18 / - (cash under `kill_min_cash`) | 647 / 215 | 647 / 215 |
| match, rush events | 16 | 1 / 5 / 6 / 6 | 11 none needed (held within the tolerance), 3 already reacting before the event, 2 later (12 ticks: the re-check's arming; 270: a later leak) | 13 / 17 / 18 / 18; kill 18 (n = 1) | 43 / 159 / 577 / 758 vs 24 / 44 / 225 / 361 | 44 / 159 / 581 / 788 vs 24 / 44 / 230 / 387 |
| match, trigger events | 4 | - | 3 on the event decision, 1 before it | 12 after the event | 300 / 555 / 683 / 683 vs 70 / 169 / 252 / 252 | 300 / 683 / 823 / 823 vs 70 / 169 / 305 / 305 |

(min / p50 / p90 / max where four numbers.) The reaction is decided 0-7 ms after `act` starts on every event, before
either think (that is what `early_submit` hands a live runner). The match (`search:default` vs `meta`, Park, seed 1,
to the round-24 limit, lives 129-150): the round-13 zebra rush (4 x ZebraGroup1+r boosted) reaches our track in
round 14: the policy's gate fires on the second wave (a trigger event 29 ticks after the first zebra) and Tower Boost
goes out on that decision, nothing leaks; the round-18 MOAB: event 6 ticks after its first spawn, field verdict
broken (12 lives > tolerance 4), a fix bought (an upgrade), no reaction available; the round-22 BFB + 2 x MOAB push
(round 23): event 5 ticks after its first spawn, the field held (0 lives). Kill thinks ran on only 2 of 20 events
(the meta base plan spends its cash: under `kill_min_cash` 300 at the others) and found no kill, so the match has no
counter-rush; the counter-rush path is covered by `test_rush_reactions.py` (round-6 boards: the kill goes out one
decision after the held or survival verdict applies, including a field over a zero leak tolerance that leaves
far more than 20 lives; with 8 lives and no defence it is never sent; these numbers predate the survival rule,
which changes no tick of the match above since it ran no counter-rush). Modelled event latency 12 ticks = 200 ms:
above the 8-worker p50 of the event's thinks (44-169 ms), below their p90 (225-305 ms) and below in-process (p50
159-683 ms).

**Still timer-driven:** the threat and kill thinks between events (4 s / 3 s, skip signatures), the checkpoint
evaluation (10 s), the arming between events. The reaction trigger was the arming's RBE gate (half the
smallest judged rush, at least 60 RBE), not the rush's price: a rush below the gate fired nothing until the event
think's arming applied (12 ticks later), which then triggered at once on the window. **Done** on branch
`dec-trigger`: the trigger is chosen per arming by the finder (next section "Reaction triggers and the kill gate").

**Limits.** The modelled event latency (12 ticks = 0.2 s) is below the in-process wall time of an event's two
thinks on later boards (see the table): in-process play is optimistic there, the pool is not. The survival
re-check judges the opponent's remaining lattice too, so on an undefended board it fails even when the field wave
alone leaves enough lives. An eco stream fires an event about once per payout.

### Reaction triggers and the kill gate (2026-10-19, branch `dec-trigger`)

**Reaction triggers.** The armed set fires on the arming's `reactions.Trigger`, which the vulnerability finder
chooses per think (`SearchConfig.react_trigger`, default `class`) and records in `VulnReport.trigger`; the live
player arms the think's result with it (`ReactionPolicy.arm(set, tick, trigger)`). Every kind keeps the RBE gate
(`max(react_min_rbe, react_gate_frac x the smallest judged rush's RBE)`) and the leak trigger; the kind adds:

| kind | fires when (at a decision, on the policy's 8 s window of waves first seen on our track) | where it is recorded |
|---|---|---|
| `rbe` | the window's RBE reaches the gate (the only rule before this branch) | `VulnReport.gate_rbe` = `Trigger.rbe`, all kinds |
| `class` (default) | a window wave's bloon type (`own_field_sends` `bloon`) is in the trigger's classes: the first spawn of a wave of a judged plan's class. Per fork of plan P: the classes of the waves already in the window or queued toward us at the fork point (and of a rush event's field waves) plus P's send classes. Live: the same base plus the classes of every plan the think forked with a non-empty reaction set (counted on consumption, so the pool's speculation cannot change it). Both minus the classes the opponent sent within `react_eco_lookback_s` (120 s; for an event think: before the event's first wave), its eco stream. No class left: the RBE gate only | `VulnReport.trigger` (`classes`), `ReactionPolicy.trigger`, the arming's log line (`trigger class:...`) |
| `price` | the window's plain price (the send catalogue at the think's round: a lower bound) reaches the rush detector's threshold `max(rush_min_cost, rush_income_mult x income)` | `VulnReport.trigger` (`price`, `prices`) |

Fork = live by construction: for a plan judged with a reaction set, every wave its fork can see is either at the
fork point (its class is in the base of both triggers) or the plan's own (its class is in both), so the live arming
fires exactly when the fork does; `ReactionView.names` carries the waves' bloonsets next to their RBE (the forker
reads them from the queue, the network and the accepted sends). A class seen only in plans held without reactions
does not enter the live trigger, so it never fires the set. Measured on the B3 boards and the cheap-rush board
(`tools/bench_trigger.py forks`, `docs/decision/results/trigger_gate_boards.json`: the board's reaction set armed
from the fork point, gate = half the plan's RBE as one judged plan gives it; price threshold = half the plan's
cost; fork == play on every row):

| board / rush (reaction) | `rbe`: first reaction after first spawn, verdict | `class` | `price` |
|---|---|---|---|
| `base` 16 x PinkGroup1 boosted (Tower Boost) | 89 ticks, held | 5 ticks, held | 89, held |
| `rhs` 6 x WhiteSpaced1+r (Red Hot Spikes at 0.7) | 305 ticks, broken (4 lives) | 5 ticks, held | 305, broken |
| `farms` 18 x BlackSpaced1 boosted (sell-and-upgrade) | never (297 RBE gate), broken (4) | 5 ticks, held | never, broken |
| `cheap` 6 x PinkSpaced1 at round 6, one of three attack towers sold (Tower Boost) | never (90 RBE < 120), broken (4) | 3 ticks, held | 243 ticks, held |

(The B3 acceptance tests keep `gate_frac` 0, a 20-60 RBE gate: there the RBE trigger fires on the first wave too
and the reaction ticks are unchanged.)

**Kill gate** (`SearchConfig.kill_gate`, default `cheapest`; `killfinder.KillGate`, `SearchPlayer._kill_gate_check`).
A due kill think (period 3 s, or a rush event) runs when the rush lattice our cash affords holds a plan not already
known to fail against this opponent; `kill_min_cash` and the skip signature apply only with `kill_gate="cash"`.

* *Bound*: the lattice for our cash plus the payouts up to and including the next one (`kill_pending_reserve`;
  else within `kill_horizon_s`); when that has nothing new, the lattice for that plus the sell value of our eco
  towers (Banana Farms, Monkey Banks: a sell-funded kill; its forks give us that cash). A lattice holds only
  affordable plans, so "the bound reaches the cheapest plan not known to fail" = "the lattice has such a plan".
* *Known to fail*: a plan a previous think forked without a robust kill (held, unresolved, a fragile kill, pruned),
  or one of the same family with every count <= such a plan that took less than `1 - kill_finder_prune` of their
  lives (the finder's own subset rule). The plans known to fail are removed before the think, so its budget goes to
  new plans. Dropped when the round, the opponent's board or lives, the powers they used or their cash bound (25 %
  steps) change.
* *Funding* of a robust kill (`SearchPlayer._start_kill`): paid by cash and the payouts within `kill_horizon_s`:
  sent now (as before); needs the next payout: a `kill_pending` (logged `kill_pending <plan> $C short $S until the
  payout at tT: eco keeps $R`): eco keeps the cash through the checkpoint reserve rule (`checkpoints.reserve_at`,
  capped by the cash model's `reserve_cap_frac` / `reserve_cap_rounds` of `bounds.json`), the kill goes out as soon
  as the cash is there, dropped (logged) when the opponent board changes, another kill order is out, or after the
  payout + `kill_order_s`; needs eco sells: the order sells those towers (cheapest first) and sends from the next
  decision. A counter-rush (event kill) is sent as before.
* *Counts* per match: `SearchPlayer.kill_gate_stats` (due, ran, ran on events, ran sell-funded, skipped by reason
  `no_plan` / `known_fail` / `pending` (or `cash` / `signature` with the old gate), found, sent, pending, pending sent
  / dropped, orders fully issued / expired).

**Measured in play** (`tools/bench_trigger.py boards match`, in-process; results in
`docs/decision/results/trigger_gate_*.json`; "before" = `react_trigger=rbe,kill_gate=cash,kill_pending_reserve=0`,
the rules before this branch on the same code; "after" = the defaults):

| | before | after |
|---|---|---|
| Park, `search:default` vs `meta`, seed 1, to the round-23 limit: kill thinks run / due | 56 / 143 (skipped: 70 `cash`, 17 `signature`) | 139 / 144 (skipped: 3 `known_fail`, 2 `pending`) |
| kill thinks on rush events | 2 of 15 events | 18 of 20 |
| kill forks, wall time in the deciding process | 869, 22.9 s | 2349, 46.3 s |
| robust kills found / sent | 4 / 4 (round 20-21; 3 orders fully issued, the last cut by the round limit) | 3 / 3 (2 fully issued; one `kill_pending` 40 x LeadSpaced1 boosted, $334 short, eco kept $751, sent at the payout 384 ticks later) |
| reaction triggers (rbe / class) | 6 / - | 7 / 3 (class: a Blue wave at round 4 and a Green one at round 6, first appearances of new eco classes, and the round-13 zebra rush at round 14) |
| lives at the end (bot, meta) | 150, 150 | 150, 150 |
| SearchPlayer on the B3 / cheap boards, first reaction after the rush's first spawn | base 41, rhs none, farms 593, cheap none (0 lives lost on every board) | base 41, rhs none, farms 593, cheap 617 (0 lives lost) |

In play the trigger's effect depends on the armed set: on the planted boards the SearchPlayer's periodic think had
armed nothing for a pink / white / black plan before the rush (the rush event's re-check armed it, and its RBE gate
fired on the window), so the class trigger changed no reaction tick there; the fork table above isolates the
trigger. The policy's "issue" decisions (retries included) went from 9 to 64 in the match. A first version gave the
live arming the classes of every judged plan: class triggers on 5 classes, and a 15-RBE Pink eco wave at round 18
spent the armed set seconds before the round-18 MOAB, which then cost 47 lives; restricting the live classes to the plans judged with a reaction set and a 120 s eco memory removed
it (150 lives). The kills found in both runs were sent and fully issued and the meta opponent lost no life: the
kill finder's verdict and the real outcome disagree at rounds 20-21 (belief board / reactions; not investigated on
this branch).

**Limits.** The first wave of a rush is indistinguishable from an eco send of the same bloon type: a class trigger
fires the armed set on the first appearance of a new eco class that a judged plan shares (the forks only see the
plan, so they cannot price that); the eco memory only removes classes already seen. The kill gate runs a think per
due period whenever the cash grew (new plan keys), about 2.5 x the kill forks of the cash gate.

### Spending rules: early defence and the counter-rush race (2026-10-19, branch `dec-spend`)

From the loss diagnosis against the best-response rusher (`docs/decision/DIAG_BR_2026-10-19.md` §3 and §5 fixes 5,
6). Both are our policy, not the opponent model: `decision/bounds.json` `spend_policy` holds the defaults
(`early_defence_round` 15, `counter_rush_race_margin_ticks` 60), `SearchConfig` fields of the same names override
them (None = the file); every decision goes to `SearchPlayer.orders` and the counts to `SearchPlayer.spend_stats`
(`report()["spend"]`).

**Early defence rule** (`SearchPlayer._early_defence`, `_prefer_plan_step`; user, 2026-10-19: "more eco is
preferable", early leaks within tolerance are fine). The diagnosis found the bot over-defending in rounds 10-14
(+$2274 of towers, -$686 of eco sends against `vuln_finder=0`) and arriving at rounds 18-21 without the cash the fixes
needed. Before round `early_defence_round` a failing threat think (periodic or a rush event's re-check) buys a fix
only for the failing plans that are

* beyond the leak tolerance: verdict `dead` or `broken` (an `unresolved` / `error` fork shows no loss beyond it), and
* affordable to the opponent's **cash estimate** (`bounds.live_estimate`, the lenient preset when the player plans
  with `worst_case`), never the worst-case bound: plan cost <= estimate + its income x min(1, payouts before the
  plan's last purchase), i.e. never more than what they hold now plus one payout.

The rush already on our field (the event re-check's `seen` plan) is paid for and real: it always qualifies. The fix
search (`fix_with_reactions`) runs on the report restricted to the qualifying plans; when a base-plan prefix held
every tested plan it is chosen over a cheaper catalogue purchase (logged `early-defence prefer plan:...`). A report
whose every failing plan was skipped buys nothing **and pauses no eco** (the "no fix -> danger" pause is for a hole we
cannot close, not for one we choose to leave open); the outcome reads `early-defence accept`. Each skipped plan is
logged once per round: `early-defence skip <plan>: <reason>: no fix bought for it`. From the round on, or with
`early_defence_round=0`, everything is as before (the 40-game baseline below runs that way).

**Counter-rush race** (`SearchPlayer._race_deaths`, `_race_verdict`, `_counter_step`). Before, a counter-rush waited
for a held or survive verdict; when the survive re-check said we die, waiting could not help (diagnosis games 10,
17, 37: 11 / 16 / 8 kills found, none sent). Now, when the survive re-check fails, the race compares two ticks: K =
the opponent's death tick in the kill's fork (`KillResult.best.death_tick`) shifted by the delay from the kill think
to the send, and D = our earliest death among the failing survive plans. A survive fork stops when we drop under
`counter_rush_min_lives`, before any death; its break tick is a lower bound of D_p and settles the plan when it is
already >= K + margin; otherwise the plan is re-forked with the live policy as armed, no tolerance and the horizon cut
at K + margin, earliest break first (`counter_rush_race_forks` 16 at most; a death there loses the race and stops the
search, no death means D_p >= K + margin). If K < D - `counter_rush_race_margin_ticks` the kill is verified (mode
`race`) and goes out on the next decision, logged `kill <plan> $C counter-rush after opponent send at tick T
(counter-rush race: they die at K, we die at D[ at the earliest], margin 60)`; at the send K is recomputed from the
real send tick and a slipped race is dropped (`counter-rush race lost`). K >= D - margin is logged `counter-rush
race lost ...: not sent`; an incomplete survive report, an unresolved / error fork, no kill death tick or too many
re-forks are `counter-rush race unresolved ...: not sent` (the old rule). A resolved race runs once per pending
counter-rush; the affordability rule (I3) still applies at the send. Planted board (`test_rush_reactions.py`
`test_counter_rush_race_sends_when_the_kill_lands_first`): 150 undefended lives vs 15 x BlackSpaced1 every 10 s,
opponent at 2 lives: the first kill (5 x BlackSpaced1 boosted) loses its race (K 1734 vs D 1787, margin 60), the
second (10 x BlackSpaced1 boosted) wins it (K 1931 vs D >= 2009) and is sent; with 8 or 40 lives the race is lost
(D 1154-1259 < K) and nothing is sent.

### Verdict cache and the anytime loop (2026-10-19, branch `dec-reuse`, roadmap B11)

**Why.** The design of record wants the kill and the vulnerability check on every decision tick (0.1 s); a full
think is up to 24 dependent forks (0.25 s on 8-16 workers, 0.6 s in-process) and runs every 3-4 s. Most of what a
think answers does not change between two ticks, so `decision/verdicts.py` keeps every fork's answer (a *verdict*:
one kill plan's class, or one opponent plan's verdict under our armed reaction set) across decision ticks, says
exactly what it depends on, and spends a small per-tick fork budget on re-validating the answers the player reads
and on filling the missing ones. `SearchConfig.verdict_cache` (off by default; preset `anytime`), `tick_forks` (2),
`tick_ticks` (12 000 simulated ticks), `tick_latency_ticks` (6: one decision), bucket sizes
`verdict_own_cash_step` / `verdict_opp_cash_step` / `verdict_opp_income_step` (1.25: 25 % bands),
`verdict_ready_slack_s` (5 s), `verdict_wave_min_rbe` (0: every opponent wave is a hard change).

**Dependency signature** (`kill_signature`, `threat_signature`): explicit tuples of named fields from the
Observation and the belief only (B4a; no `hash()` of Python objects). The engine's `state_hash` is not used: it
covers the whole state, natural bloons, RNG and every timer, so it changes on every tick and no verdict would live
past its tick. A *hard* field that changes drops the verdict; a *soft* one (recorded with it) only makes it due for
re-validation, which the loop's round-robin does anyway; a verdict also names the hard fields it does not depend on
(`free_fields`).

| field | kill verdict (our plan vs their board) | threat verdict (their plan vs our board, armed set) |
|---|---|---|
| round, round phase (`ROUND` / `BETWEEN`) | hard | hard |
| their board (type, upgrades, position, targeting, placed track items) | hard | - |
| our board (same) | - | hard |
| their lives (HUD, else the belief's last) | hard | - |
| our lives | - | hard |
| their power activations seen | hard | hard |
| their powers' readiness (belief, earliest / latest: ready now, within 5 s) | hard (all: their reactions) | hard (Bloon Boost) |
| our powers (uses left of each; readiness now / within 5 s) | hard (readiness of Bloon Boost only) | hard (all) |
| the cash model's regime (`eco` / `banking`, no payout count; `bounds.live_regime`) | hard | hard |
| their cash estimate (`bounds.live_cash`) | hard, 25 % band, only for a verdict that is a kill (their sell-and-upgrade reaction) | soft (their plan's schedule is re-derived) |
| their income | - | soft |
| our cash | soft: "still affordable" (`fits` on every loop tick, `replan` on re-validation) | under a set that spends cash (`buy` / `sell_buy`): hard, "the set's need is still covered" (`cash_need`) and below it 5 % bands; else not read |
| sends queued / in flight toward them (ours) | hard | - |
| opponent waves seen on our track (`own_field_sends` new entries), the queue toward us when visible | - | hard |
| reaction policy: responding, triggered, reactions fired, actions pending, the waves inside the trigger window, the arming's trigger | - | hard |
| leak tolerance, the no-rush baseline's allowance | - | hard |
| tick, natural bloons, exact cash values | soft | soft |

The reaction set and its trigger gate are part of a threat verdict's key, not of the signature: re-arming selects
other verdicts. Under a monotone armed set a hold without reactions counts as a hold (the vulnerability finder's
rule). A plan is identified by its key (composition, counts, spacing, boost); `replan` rebuilds it from the
current lattice with exact purchase ticks from now, and a plan that no longer fits is dropped (`fits` /
`replan`: a variant, spacing or boost mode gone, the cost above the lattice's spendable cash).

**Invalidation rules** (tested in `tests/decision/test_verdicts.py`): a board change drops that board's kind (ours:
threats, theirs: kills); cash inside its band keeps every verdict; a new opponent wave drops threats, not kills; a
send of ours drops kills; any power use (ours or theirs) drops both; a regime switch drops both; the defender's cash
only drops kill verdicts that are kills; our cash only drops threat verdicts under a cash-spending set, when its
need is no longer covered.

**The anytime loop** (`VerdictCache.select_tasks` / `run_tasks`; `SearchPlayer._verdict_step`), every decision after
the thinks: (a) invalidate from this decision's signatures; (b) on a rush event, no loop forks (the event thinks
own the decision, as before); (c) otherwise, in priority order while `tick_forks` / `tick_ticks` last: the threat
*head* (the freshest verdict of the worst class under the armed set; after a hard change dropped it, its plan again);
one kill task while the kill question is open (`kill_min_cash`, no kill order or pending kill): a robust kill
(re-validated each tick until it is sent), else the first uncached plan among the kill lattice's first
`kill_finder_forks` plans in the finder's prior order that the kill gate's known-failure memory does not name, else
the stalest kill verdict; unverified opponent plans (by the dataset's `OpponentPriors.p_rush` of their bloon family
when `SearchPlayer.priors` is set, else by cost); under a hole, the failing class's other plans; the stalest verdict
of either kind. With `tick_forks` 2 the head and the kill task take both forks while the kill question is open: the
other opponent plans are covered on the decisions without one (most of them: the meta base plan spends its cash) or
with a third fork. A started task completes its
verdict (the robust re-check of a kill, one escalation): a tick may overshoot by those forks. A re-validation keeps
the previous verdict readable until the new one is usable (`tick_latency_ticks`). The kill gate's known-failure
memory (`killfinder.KillGate`, branch `dec-trigger`) is the one failure memory: the loop skips what it names and
records its own non-kills there. Deterministic on any worker count: jobs go through `forkpool` sessions, are
prefetched together and consumed in task order (budgets counted on consumption).

**Hooks.** A robust kill the loop found goes out through `_start_kill` on the decision it is usable, held as a
counter-rush while a rush on our field is not verified held (the gating of the thinks' kills); a pending
counter-rush whose kill a later re-validation no longer finds robust is dropped; a threat verdict that fails under
the armed set while the last threat report was safe pulls the threat think to the next decision (the full think
re-arms and buys). The periodic thinks stay as the fallback: their verdicts seed the cache when they apply, and the
cache counts what a periodic think found that it had not (`think_kill_new`, `think_hole_new`).

**Cached vs fresh: the timing floor.** The check (`tools/bench_verdicts.py --check-every N`) compares every verdict
the player reads at a sampled decision with a full fork of the same plan from that decision's belief state. Kill
verdicts: 1 of 811 differs on the boards (`farms`, a fragile kill 30 ticks old, fresh: held) once `fits` was swept
on every loop tick (before, verdicts of plans our cash no longer paid were read: 77 of 129 checks on `base`). Threat
verdicts: 14 / 176, 33 / 262, 8 / 135 differ on `base`, `rhs`, `farms` (mostly verdicts not re-validated for 18-190
ticks, a few at age 6; the loop's own re-validations at age 6 flip 1 / 226, 13 / 229, 5 / 221), and the mismatches
left are not missing signature fields (the ones found were added: the opponent's Bloon Boost and power readiness,
the trigger window's waves, the armed set's cash need, a plan our cash no longer pays): with every hard
and soft field equal (same cash, same opponent cash, same schedule relative to the tick), the same plan forked 24
ticks later from the same world gave `held` (5 lives) at the cached tick and `broken` (33) at the later one; forking
the later plan *on the earlier state with its start delayed by 24 ticks* reproduces the later verdict exactly (33
lives, leak tick 13109), and delays of 6-36 ticks on the earlier state all give `broken` (33-36 lives) while 0 gives
`held` (board `base`, round 10, `35xBlackSpaced1+4xLeadSpaced1+r|allout|boost:mid`). A verdict is a function of the
state *and the rush's start tick*; a cached verdict re-read one decision later answers the rush six ticks earlier
than the fresh fork asks about. Measured from one state per B3 board (`sensitivity`, 12 opponent plans, start
delays 6-36 ticks, no reaction, tolerance 15; `docs/decision/results/verdict_sensitivity.json`): 10 / 72, 10 / 72 and
24 / 72 (plan, delay) verdicts differ from the delay-0 verdict on `base`, `rhs`, `farms`; at a 6-tick delay 0, 0 and
4 of 12 plans. No signature short of the tick itself removes this; the loop bounds it by re-validating the verdicts
the player reads every decision. The rule this suggests, judging a threat over a few start offsets (the opponent
chooses the tick) so that "held" means held at every nearby start, is implemented in branch `dec-robust` ("Start
offsets" below: the threat mismatch rate on the boards falls from 10-27 % to 0-11 %).

**Measured** (`tools/bench_verdicts.py`, preset `anytime`; results in `docs/decision/results/verdict_cache_boards.json`
and `verdict_cache_match.json`). Age = ticks from the state a verdict was computed or re-validated on to the decision
reading it (6 = the previous decision, the floor with `tick_latency_ticks` 6); "within 6" = share of the decisions
after warm-up where the kind applies (threats: from `threat_from_round`; kills: cash >= `kill_min_cash`, no kill
order or pending kill, a non-empty lattice) whose head verdict is valid and at most 6 ticks old. Misses by cause: a
hard change at that decision (every verdict of the old state is dropped and none of the new one can be usable before
the latency), a rush event (the event thinks own the decision), other. Identical per-tick records and orders on 0 and
8 workers in every scenario.

| scenario | kill: within 6 / misses (hard, event, other) | threat: within 6 / misses (hard, event, other) | loop forks / decision (sim ticks) | check: verdicts / mismatches | re-validations at age 6: flips |
|---|---|---|---|---|---|
| board `base` (r10, 16 x Pink boosted) | 93.5 % of 153 / 4, 1, 5 | 90.4 % of 240 / 18, 2, 3 | 1.98 (6 493) | 453 / 14 (all threat) | 1 / 226 |
| board `rhs` (6 x White+r) | 95.3 % of 127 / 3, 0, 3 | 88.8 % of 250 / 23, 1, 4 | 1.99 (7 521) | 495 / 33 (all threat) | 13 / 229 |
| board `farms` (18 x Black boosted) | 88.1 % of 168 / 8, 0, 12 | 85.6 % of 250 / 33, 2, 1 | 1.99 (9 204) | 436 / 9 (8 threat, 1 kill) | 5 / 221 |
| match `park` vs `meta` to r22 (seed 1, check every 20th decision) | 88.3 % of 1 690 / 81, 2, 114 | 88.6 % of 4 399 / 433, 21, 47 | 2.00 (6 036) | 1 921 / 68 (64 threat, of them 12 heads all at age 6; 4 kill, held vs fragile, age 42-372, none robust) | 250 / 4 001 threat, 1 / 48 kill |

In the match the kill misses "other" (114) are decisions where the kill lattice changed under a still-valid
signature (a new cheapest plan the loop had not forked yet: kill coverage 13 % of the top 24) and no cached plan of
the head's class was usable; the drops by field were the opponent's queue and board, the phase and the round
(kill), the policy state and the waves (threat), with the regime switch 176 / 82 times. The 12 head mismatches
at age 6 are the timing floor (a plan judged one decision earlier); no robust kill was ever read from the cache that
a fresh fork judged otherwise. The fallback thinks found 0 robust kills the cache lacked and 34 holes it had not
seen (the loop itself found 31 holes and 2 kills first).

Reading the table: the heads are re-validated every decision (threat age p50 / p90 / p99 6 / 6 / 6-12 on the
boards); the misses are almost all hard changes (the rush's waves, our purchases, the policy's response, round and
phase changes, the regime switch): a verdict of the new state exists one decision later, so the target of 95 % within
6 ticks is reachable only where hard changes touch fewer than 5 % of the decisions. Coverage of the other plans is
what the leftover forks buy: 3-29 % of the kill lattice's first 24 plans and 20-37 % of the opponent's 12 plans
have a usable verdict at a decision on the boards (a rush in progress drops the threat verdicts every few
decisions). The fallback think found no robust kill the cache did not have; it found 3-5 holes per board the cache
had not seen (the cache's verdicts were held or missing at those thinks: a new wave had just dropped them). Wall
time of an `act` (reporting only): p50 51-85 ms, p90 220-405 ms on the boards, about the same on 8 workers (the
per-decision overhead, belief clone, lattices and the periodic thinks, dominates two forks).

### Power scarcity, eco stream in forks, lattice coverage (2026-10-19, branch `dec-powers`)

The top fixes of the loss diagnosis against the best-response rusher (`docs/decision/DIAG_BR_2026-10-19.md` §3 and
§5, fixes 1, 2 and 8). Parameters: `decision/bounds.json` `power_policy` (our policy, opponent-independent: never
fitted), read by `reactions.power_policy` into `ReactionConfig` through `ReactionConfig.from_script(...,
live_policy=True)`, i.e. for the live SearchPlayer only; the planner's checkpoint judge and a bare `ReactionConfig()`
keep the rules before this branch (its stored lines were searched without them).

**Power scarcity** (fix 1). Tower Boost and Red Hot Spikes have 3 uses per match; the policy fired them on the
opponent's eco send streams in rounds 2-14 (the armed set fired on the first wave over its RBE gate or of a judged
class) and none were left for the round 18-23 MOAB-class rushes. Three rules:

* *Power gate* (`power_gate`; `reactions.Trigger.power_price` / `power_classes`). The finder gives every fork's
  trigger, and the live arming's, a condition for the set's **power** reactions: a wave in the policy's window of
  one of the judged plan's *rush classes* (`reactions.rush_classes`: its MOAB-class bloons, else the type carrying
  most of its RBE; minus the opponent's eco classes, `react_eco_lookback_s`), or the window's plain price (the
  opponent's send catalogue, `vulnfinder.plain_prices`) reaching `max(power_min_price, power_price_frac x the plan's
  cost)` = max($250, half the plan). The live arming takes the lowest price and the union of the classes of the
  plans forked with a power in their set (as the class trigger takes the union of classes: it fires no later than
  any of those forks). When the set's trigger fires without the power condition, the other reactions go out and
  the powers wait (`ReactionPolicy.power_wait`, carried by fork copies, kept until the next arming); the power
  condition alone also triggers. Waiting powers keep the policy deciding (not `idle`) but do not keep the response
  open (`responding_at`: the eco pause), since the rush may never come. Game 3 of the diagnosis: both powers fired on
  the $125 Zebra leading `1xZebra+1xMOAB boost`; the plan's rush class is MOAB, so they now wait for the MOAB.
* *Scarcity price* (`power_scarcity_price` 35): added to a power reaction's preference price (Tower Boost 10 + 35,
  Red Hot Spikes 11 + 35; targeting 1, abilities 2, buys 20 + cost / 100, `sell_buy` 50 + sells), and
  `vulnfinder.reaction_sets(power_last=True)` tries every set without a power use (singles, then pairs) before any
  set with one, so the armed set spends a power use only when no set without one holds the plan within the
  tolerance. Selling the eco (`sell_buy`) stays behind the power, the last resort as before (a deviation from the
  diagnosis's wording: a power use is cheaper than the farms).
* *Reserve* (`power_reserve_round` 17, `power_reserve_uses` 2). Before round 17 the last 2 uses of each power are
  `Reaction.reserved` in the catalogue (`VulnReport.catalogue` marks them `[reserved]`): `find_vulnerabilities`
  offers them only to a plan whose no-reaction fork dies (`dead`), never to one merely over the tolerance. To tell
  the two apart the no-reaction forks run past "broken" to death or the horizon when reserved uses exist
  (`VulnForker.lethal_check`; the note says `lethal check: survives` when they do not die); a plan judged with the
  reserved family is the only one that can make it into the armed set. A hopeless verdict (superset pruning) counts
  only when the plan was judged with every reaction. The keep-last rule (`keep_one_until_round`) still applies.

**Eco stream in forks** (fix 2; `eco_forks`, `eco_window_s` 12). A fork used to judge a rush on a field without
the opponent's concurrent eco sends, so the armed set's trigger fired on the rush in the fork and on an eco wave
live (a modelling gap, not a fork bug: §3 of the diagnosis). `vulnfinder.eco_stream` reads the live policy's
Observation memory (`ReactionPolicy.stream`: first spawn tick and bloonset of every opponent wave seen on our track,
`own_field_sends`) and replays the eco waves of the last `eco_window_s` (two payouts) at that period through the
fork horizon, as purchase ticks (expected first spawn - network latency - the send's first-spawn delay, i.e. into an
empty queue; only purchases at or after the fork point: earlier ones are in flight or queued, in the belief state
when the queue is visible, `build_belief`). An eco wave is a plain bloonset buying at least the cash model's
`eco_send_min_ratio` (0.035) income per dollar; a window whose eco waves cost more than the opponent's income over it
is a rush paid from the bank (Zebra / Lead spaced sends pass the ratio), and the window before it is used (up to
three back). `VulnForker.set_eco_stream` buys them in every fork (`find_vulnerabilities`, `fix_with_reactions`) next
to the plan until the plan's last purchase (the no-rush baseline: to its horizon), a `queue_full` refusal retried on
the next tick, the attacker given their price as extra cash (eco is paid from income, not from the cash the plans
were built for); they count as waves toward us in arrival order (the policy's view) and not as plan sends (a fork is
held once the plan's sends and every wave are gone). `ForkOutcome.eco` counts them. The visible queue was already
in the belief state, so nothing else is added for it. Test (`tests/decision/test_eco_forks.py`, the B3 boost board
with a scripted GreenGroup1 every 3 s and 16 x PinkGroup1 boosted 5 s after the fork point): the replayed purchase
ticks are the scripted ones exactly; with the old rules the fork fires Tower Boost on the rush and the match on the
next eco wave; with this branch fork == match (lives, first leak, every reaction tick) and the boost goes out on the
rush. The B3 acceptance cases are unchanged (a fresh policy has no stream: no eco in the fork, same reaction ticks).
The fork's horizon (`VulnForker.horizon_end`) adds the queue occupancy of the eco waves bought up to the plan's last
purchase: they take the queue ahead of or between the plan's waves, and without it the shifted plans of the start
offsets came out `unresolved` behind a Red-group stream (found by `test_search_player_without_match_is_the_base_strategy`
after the `dec-robust` merge: a round-3 rush-event report read "unresolved, 3 failing" and paused eco).
With `dec-robust`'s start offsets the plan is shifted, the eco stream is not (it keeps its own cadence: a later rush
meets a different phase of the stream, which is what the offsets probe).

**Lattice coverage** (fix 8). The 12-plan lattice is scaled to the opponent's cash estimate, so the cheap boosted
single MOAB / BFB that killed games 4 and 18 of the diagnosis was never judged (`13-17xZebra+1xMOAB` was).
`vulnfinder.opponent_plans(minimal=True)` (the live player; off for the planner) always adds
`rushes.Lattice.minimal_plans`: one send of each MOAB-class bloon (MOAB, BFB, ZOMG: the cheapest plain unlocked
variant, so from the round it unlocks: 18 / 20 / 22; on a price tie the one with the shortest queue occupancy,
MOABGroup1 from round 20 and BFBGroup1 from 22, whose bloon spawns about 1 s after the purchase instead of 10 s, so a
Bloon Boost fired with the purchase covers it), with and without Bloon Boost (`first`, when it is ready by then), when the cash estimate plus the payouts in the horizon pays it, whatever `max_plans` cuts: added to the
lattice's plans (not replacing them) after its first third, so phase 1 forks them early. A larger plan of the same
family held without reactions infers them held (subset pruning), so they cost a fork only when it matters.

### Verdicts robust to what the opponent controls (2026-10-19, branch `dec-robust`, roadmap B8 / B9)

Two choices that belong to the opponent were fixed in the forks: when a rush starts (threat side: the verdict was a
function of the start tick, "Cached vs fresh: the timing floor" above) and how the defender builds while our rush
crosses (kill side: the frozen defender, and 40 of 52 bot kill orders in DIAG_BR_2026-10-19 cost br no life).

**Plan change 2026-11-01** (`docs/REVIEW_FRESH_2026-11-01.md` §7.7): the 5-sample RNG vote decided in `PLAN_2026-10-19` G1(c) is only in the
`pool` preset today (1 sample by default) while planted holds flip 75-83 % and kills 25-31 % on a redraw; the
default compute preset is to carry `rng_samples = 5`, and the harness summary is to stamp the sample count and
the latency model. Not implemented yet; recorded here as the design of record.

**Start offsets** (`vulnfinder.find_vulnerabilities(start_offsets=)`, `SearchConfig.threat_start_offsets` = "0,6,18,36":
the decision cadence and the measured sensitivity range). A fork that holds is re-forked with the plan started each
offset later (`vulnfinder.shift_plan`: every absolute tick of the schedule moved, same key and cost; same reaction set,
same policy copy, the allowance of the shifted horizon); the plan holds under that set only if every offset holds,
and the worst run (a failing offset, else the hold losing the most lives) is its outcome (`ForkOutcome.offset`,
`.offsets` = (offset, verdict, lives) per run). Budget rule: no offset fork after a break at offset 0, and the first
failing offset ends the plan's offsets; each offset is one job (escalated on its own; on the pool the offsets of a
hold are prefetched when its offset-0 record arrives). Phase 1 still gives every plan its offset-0 fork first: a
plan's offsets run in phase 1 only when the forks and the mean fork's ticks owed to the later plans' offset-0 forks
remain, else in phase 1b. Offsets the budget leaves unforked make the plan unjudged (`key [offsets]` in
`VulnReport.unjudged`, `tried[...] = "held?"`), so the report is incomplete (status "unresolved", never safe); such
an outcome is not seeded into the verdict cache. The fix search forks each failing plan at its worst offset. The
event think's field plan (no sends: the waves are on the field) has no offsets. The verdict cache judges a threat
task over the same offsets (`ForkParams.offsets`, a started task completes every offset) and the threat signature
carries the offsets (hard field). `find_vulnerabilities` itself defaults to one start tick (`(0,)`): the planner's
`checkpoint_check` calls it directly and its stored lines were searched with one tick (`test_bounds`'
regression gate breaks at checkpoints 4 / 8 of Park with offsets); the SearchPlayer and `checkpoint_judge` pass the
config. B3 is unchanged: the played match plays the plan at its own schedule, so the acceptance test compares the
offset-0 fork, and the offset-18 fork equals a match whose sender starts 18 ticks later (`test_robust`).

Budget cost (`tools/bench_robust.py boards`, one threat think, the attacker's 12-plan lattice at 1500 $, tolerance
15; `docs/decision/results/robust_offsets.json`):

| board | 24 forks / 60 000 ticks: one tick vs offsets | exhaustive: forks one tick vs offsets | verdicts changed (exhaustive) |
|---|---|---|---|
| base (r10) | safe (19 forks) vs unsafe, 9 unjudged (16 forks, ticks spent) | 19 vs 138 (86 offset forks) | 8 plans held -> broken |
| rhs | unsafe (1 failing) vs unsafe, 9 unjudged | 19 vs 90 (50) | 2 held -> broken |
| farms | unsafe (1) vs unresolved, 9 unjudged | 31 vs 92 (56) | 3 held -> broken |

Holds at one start tick are often luck: on `base` 8 of the 12 plans held at offset 0 break at a later start (the
`rhs` board's Red Hot Spikes hold of `6 x White+r`: held at 0, broken at 6-24, held at 36). An exhaustive offset think
costs 3-7x the forks. At the old 24 forks most plans stay unjudged, and the counter-rush survive check never
completed (`test_rush_reactions` counter tests), so the threat think's budgets are multiplied by
`threat_offset_budget` (2.5: 60 forks / 150 000 ticks, and `checkpoint_vuln_forks` 8 -> 20) when offsets are on.

Match (`tools/bench_robust.py match --workers 8`: search vs meta, Park, seed 1, to round 22; same file):

| preset | result | threat thinks | forks / think mean (max) | think latency p50 / p95 / max | kill thinks: fragile / none, sent |
|---|---|---|---|---|---|
| one start tick, defender model off | **dead at round 19** | 100 | 13.9 (24) | 0.16 / 0.81 / 1.16 s | 8 / 116, 0 |
| one start tick, defender model on | **dead at round 19** | 100 | 13.9 (24) | 0.12 / 0.55 / 0.73 s | 8 / 116, 0 |
| default (offsets + defender model) | **150 lives at round 22** | 121 | 41.5 (60) | 0.65 / 2.05 / 2.46 s | 13 / 139, 0 |

One match, so no win-rate claim; but with one start tick meta's round-19 rush kills a board the finder had judged
held, and with the offsets the same seed reaches round 22 untouched. The cost is 3x the forks per threat think and
4x its latency on 8 workers (p95 2 s): an offset think is no longer a 0.1 s decision; the anytime loop (and a larger
pool) carries the per-tick reads. (The think latency of event thinks was mis-reported before this branch: a reused
local `t0` made their `wall_s` a tick count; fixed in `player._vuln_think`.)

Cache mismatch rate (`tools/bench_verdicts.py boards`, preset `anytime` vs `anytime,threat_start_offsets=0`, same
code, in-process; `docs/decision/results/robust_verdict_cache.json`): threat verdicts that differ from a fresh fork
13 / 122, 4 / 61, 0 / 35 on `base`, `rhs`, `farms` (11 %, 7 %, 0 %) against 19 / 88, 24 / 89, 7 / 71 with one start
tick (22 %, 27 %, 10 %); all checked verdicts 9.8 / 3.1 / 0 % against 13.3 / 16.6 / 9.5 %. Re-validations at age 6
flip 2 / 223, 5 / 235, 0 / 229 (one tick: 3 / 267, 10 / 236, 5 / 235). The loop's forks per decision rise from 2.0
to 2.4-3.1 (max 5: a started task completes its offsets / robustness forks).

**Defender model** (kill side; `killfinder.KillFinder(reaction_delay=, places=, defender_forks=,
defender_towers=)`, `SearchConfig.kill_defender_places` / `kill_defender_forks` / `kill_defender_delay_q`):

* *Income with placements.* From the defender's first reaction on, every second (`INCOME_TICKS`) its options are
  "up" (the affordable upgrades, cheapest first: the rule before), "big" (the same cash on the dearest affordable
  upgrades first: one big upgrade instead of many cheap tiers, DIAG_BR fix 4) and "place" (the cheapest useful tower
  of its loadout, i.e. not eco and with a targeting range, at the first free book spot of that type, else the free
  spot of best path coverage: `reactions.placement_candidates`, the "new tower at the best coverage spot" defence
  candidate built from a state for either side; the rest of the cash on cheap upgrades). With two or more options the
  defender chooses by a lookahead of one sub-fork per option (a clone of the fork, the option bought, the rest played
  with the cheaper rule and no further lookahead): the option it survives with the fewest lives lost wins (ties: up,
  big, place). The sub-forks are capped by `kill_defender_forks` (3 = one three-way choice) per reaction fork and
  counted in the think's budget (`_Fork.subforks` / `sub_ticks`); later choices take the cheaper of an upgrade and a
  placement. (The cap is per fork, not per think: forks run on parallel workers, a shared counter would depend on
  completion order; a think runs one or two reaction forks per kill candidate.) A refused placement ends placements
  in that fork.
* *Robust* = the kill survives every robustness set (`KillFinder.robust_sets`): every available reaction together
  (Tower Boost, Red Hot Spikes, sell-and-upgrade funded with the cash upper bound, the income model) **and** the income
  model without the eco sell (the defender keeps its farms and builds from cash and income; the joint set's
  sell-and-upgrade spends the cash on cheap tiers at the first reaction, so it does not dominate building). The
  verdict cache's kill task runs the same sets.
* *Fastest reaction delay.* The defender's reactions start `reaction_delay` ticks after the first rush spawn: the
  replay dataset's `OpponentPriors.reaction_delay(kill_defender_delay_q)` (q = 0.1, the fastest plausible human),
  else the hand-set quantiles of §7 (p10 72 ticks = 1.2 s, median 297, p90 905): `killfinder.defender_delay`. The
  delay used is in every verdict record (`PlanVerdict.reaction_delay`, `kill_trace`), with the defender's placements
  and lookahead choices (`PlanVerdict.defender`). Our own rush timing is ours: no offsets on the kill side. A direct
  `find_kill` reacts at the first spawn (delay 0, stricter) unless told otherwise.
* The defender's loadout comes from the Observation (its loadout when visible, else the tower types seen on its
  board: `SearchPlayer._defender_model`). The model off (`kill_defender_places=0, kill_defender_forks=0,
  kill_defender_delay_q=-1`) is exactly the rule before (one joint robustness set).

Planted board (`test_robust`: Park r22 meta board, the defender with $3000 and a Super Monkey as its cheapest useful
tower, a lone boosted BFB): robust with the model before and with placements but no lookahead (the cheaper rule never
places a $1700 tower); **fragile** with the default model: the joint set still dies, the income set holds (lookahead
`up` dies, `big` holds with 113 lives lost, `place` holds with 96 -> the Super Monkey is placed). Sent kills against
the real defender (DIAG_BR fix 4; `tools/bench_robust.py`-style replays of the diag games on the current code with
the model off, each robust kill think re-judged with the model on the same belief): games 0, 3, 5, 9, 12, 14, 25,
32, 35 to round ~22-24 hold 7 robust kill thinks and 3 sent kills (games 3 and 12; br lost 0 lives within 60 s after
each); the model calls all 7 thinks and all 3 sent kills **fragile** (the joint set itself now holds them: the
reaction delay plus placements of the loadout's cheapest tower). The diag's game-3 tick-19075 state is not reached
on the current code (the dec-fixes income reaction changed the bot's earlier play; the same plan is held there
without reactions), so `test_diag_br_repro` is inverted on the replay's first sent robust kill instead. Park search
vs meta to r22 (`test_sent_kills_match_the_played_outcome`): no kill sent, as before.

**Threat classes (2026-11-01, branch `dec-threat-classes`, ROADMAP B9 forward plan; `decision/threats.py`,
`decision/profiles.py`; behaviour keys in `behaviour.py`'s plain-key table, all off in champion 0).** The opponent
also controls *whether* it rushes, and pros mostly do not send what they could afford: the robust verdict says
whether a plan breaks us, the class says what we do about it. With `threat.classes` the threat think's failing plans
(after the early rule) are classed: *watch* when the plan's composition family or its size (cost over the opponent's
income) is reached by fewer than `threat.profile_pct` (10) % of the pro rushes of that round in
`decision/rush_profile.json` (`python -m bloonsim.decision.profiles build`: 165 normal-rules Arena pro-room matches
of the 320, no boss arenas, per round rush rate, size quantiles, families and lives lost, with n and the dataset
manifest sha; a round with fewer than 20 rushes is pooled with its neighbours, never enough = never watch): no hold,
re-judged at every think, and the rush event's re-check judges it if it is sent; *must* when the opponent's cash now
(exact under memory visibility, the belief's upper bound when hidden) pays it; *hold_by* otherwise: the fix's
`needed_by` moves to the first payout at which their cash + k x income reaches the plan's cost (plus the plan's own
lead and failing offset), so the hold is the fix cost less our income until then. With `threat.react` a *must* plan
is *react* when its reaction window, the no-reaction fork's first spawn to first leak minus `latency_ticks` +
`threat.react_margin_ticks` (60), is at least 0: its fix need waits in the `react` state (no hold, no buy) until a
rush event makes it due (the purchase lands on that decision); otherwise *pre-empt* (bought by its due tick, as
before). The fix search runs for the pre-empted and the later plans (the react ones only when nothing else needs a
fix); nothing to pre-empt and no fix = no danger pause. Each failing plan's class, action and window is a `mode:
class` row of the vulnerability trace. `leak_tolerance.source = profile` takes the tolerance table from the profile
(the per-round p75 of the lives pros lost, 0 from round 22): stricter than the hand table (0 to 12 lives where the
hand table allows 35 before round 10), because pros lose nothing in most rounds. `threat.rng_samples` /
`threat.vote = majority` vote the threat verdicts over 5 RNG samples, held / not held by the majority (the failing
plans re-forked too; `strict` is the earlier hold-only rule). Measured (ROADMAP B9 status 2026-11-01): D9 vulnerability
precision / recall 0.866 / 0.439 -> 0.855 / 0.447 with `pro` (0.789 / 0.413 at the profile tolerance); a planted
pro-opening log holds eco for a threat at 38 % of rounds 3-14 decisions instead of 100 %.

### Verdict flip rate across seeds and start offsets (2026-10-19, branch `sim-flips`)

PLAN_2026-10-19 G1 (c), REVIEW_PLAN_2026-10-19 item 8. A fork is one sample of the engine's randomness: the game's
tower RNG at the fork point is not what the fork assumes (cosmetic and unseen draws advance it), so the same question
can get another verdict. Measured with `tools/bench_flips.py` (unit test `tests/decision/test_flips.py`); results
`docs/decision/results/flips_c0bfc21.{md,json}` (knob redraw) and `flips_b97c442_advance.{md,json}` (knob advance).
No finder rule changed in this branch.

**Method.** Per board, the finder runs once on the unperturbed state (exhaustive budget, no pruning, offset 0 only)
and the plan's final question is taken from it unchanged: hold side, the plan's last fork job as the finder built it
(captured from its own executor session: the plan, the reaction set of its final verdict, the policy fork copy with
the think's trigger), with the allowance recomputed from each sample's own no-rush baseline; kill side, the
no-reaction fork, then every robustness set (`KillFinder.robust_sets`, Red Hot Spikes timed from the sample's own
leak) for a kill, and the frozen-defender cap from the sample's own baseline. That question is then forked again on two axes:

* **seeds**: the reference state plus N = 8 perturbed copies. Knob `perturb_rng(state, seed)` (default, "redraw"):
  every tower object of both fields gets a fresh MINSTD `rng_state` drawn from a SplitMix64 stream of the seed;
  `MatchState.rng` (the non-game streams: `side<i>.clock_seed` of a tower placed mid-round, `side<i>.libc_rand`,
  `host.round_seed`, `player<i>.mega_boost_seed`) is replaced by `RngStreams(seed)`, and the held round seed is
  redrawn. Every input (towers, bloons, cash, queue, timers, plan, policy) stays the same. `MatchConfig.seed` alone is not the
  knob: at a fork point it only feeds those streams, and every round start reseeds the towers from the fixed Lehmer
  sequence (`rng.tower_reseed_states`), so the tower RNG inside a fork never depended on it. Knob "advance"
  (`advance_rng`, `--knob advance`): each tower's state advanced N MINSTD steps (seed N = 1..8), streams unchanged,
  i.e. the smallest perturbation (N draws the fork does not know of);
* **offsets**: the reference state with the plan shifted 0 / 6 / 18 / 36 ticks (`vulnfinder.shift_plan`);
* **both**: 9 states x 4 offsets = 36 samples.

Boards: hold side the B3 boards (Park r10, defender player 1, the attacker's 12-plan lattice at 1500 $, tolerance 15,
the `bench_robust` settings); kill side the `test_killfinder` Park boards r8 (900 $), r13 and r22 (4000 $), the
16-plan lattice, the player's defender model (all four reactions, placements, 3 lookahead sub-forks, delay 72 ticks).
The reference sample reproduced the finder's verdict on every plan of every board (`ref_mismatch` 0). Wall: 40 s for
all six boards on 8 workers (the slowest board, park_r13, 15 s), boards built outside the timing.

**Flip rate** (share of plans whose verdict is not unanimous; redraw / advance knob for the seed column):

| side | board | plans (reference verdicts) | seeds: redraw / advance | offsets | both (redraw) |
|---|---|---|---|---|---|
| hold | base | 12 (held 12) | 83 % / 42 % | 67 % | 83 % |
| hold | rhs | 12 (held 11, broken 1) | 83 % / 42 % | 67 % | 83 % |
| hold | farms | 12 (held 8, broken 4) | 75 % / 92 % | 42 % | 92 % |
| kill | park_r8 | 16 (held 15, fragile 1) | 25 % / 25 % | 6 % | 25 % |
| kill | park_r13 | 16 (fragile 12, unresolved 3, held 1) | 31 % / 31 % | 25 % | 31 % |
| kill | park_r22 | 16 (kill 4, held 12) | 25 % / 25 % | 12 % | 25 % |

* The seed side is as large as the timing side or larger, and the smallest perturbation (one to eight unseen draws
  per tower) flips almost as much as a full redraw: the fork is chaotic in the tower RNG, so a single fork's verdict
  near the boundary is a coin flip, not a property of the board.
* Hold side: on `base` 10 of the 12 reference holds break in at least one of the 36 samples; holds that lost 3 lives
  in the reference fork lose up to 19-22 lives in another sample (median 7-10). The flipped plans are mostly
  "held in 28-34 of 36, broken in 2-8". On `farms` three of the four reference breaks are held in 2-23 of 36 samples
  (`16xPinkGroup1|boost:first`: held 23 / broken 13 although the reference broke it).
* Kill side: all four robust kills on r22 (the lone BFB) turn fragile in 1-3 of 9 seed samples (the unboosted
  ones fragile in 12 and held in 1 of 36 with offsets); on r8, plans the reference held are fragile kills in up to 10 of 36 samples;
  on r13 the long Pink rushes flip between held and unresolved (frozen-defender cap) and one reference "fragile"
  (`10xZebra+30xPink`) is unresolved in 2-3 samples.
* First-leak spread (leak tick relative to the plan's first spawn, axis both): 200-700 ticks on the Pink / White
  rushes and up to ~2000 ticks on the Black / Lead mixes of the hold boards (the first leak can be a natural bloon,
  which does not shift with the offset).

**Margins** (`margins` in the JSON). *Lives margin* ("a hold counts only if the reference fork lost at most
`tolerance - m` lives"): no `m` works on the hold side; the smallest `m` without a flip is 11-16, more than the
tolerance itself. That would keep 0 holds on all three boards, because reference holds with 0-3 lives lost break
elsewhere. Kill side ("a non-kill counts only if the reference left the defender `m` lives"): `m` = 50 on r8 (keeps 12 of 15 non-kills),
53 on r13 (keeps 0 of 4), 0 on r22; and a reference kill would need to survive 141 extra lives (79 with the advance
knob) to cover its non-kill samples, i.e. a lives margin cannot certify a kill either. *Agreement share* (axis both,
36 samples): every plan's majority verdict has at least 58-78 % of the samples (min share: base 0.78, rhs 0.78,
farms 0.61, r8 0.64, r13 0.58, r22 0.64); unanimous plans: base 2 / 12, rhs 2 / 12, farms 1 / 12, r8 12 / 16, r13
11 / 16, r22 12 / 16; at a 75 % share: base 12, rhs 12, farms 7, r8 14, r13 13, r22 14.

So the margin that makes the majority verdict unanimous is not a lives margin. It is a sample count: a verdict is a
vote over several perturbed forks of the same question. The rule itself is the coordinator's decision, from these
numbers.

Open questions:

* The rule and its cost: K perturbed forks per question (seed samples are independent jobs, so they parallelise like
  offsets) and the vote (all K agree for a hold / a robust kill, or a share). From the numbers above, "all of K hold"
  with K = 4-8 would turn most of today's B3 holds into "not established"; whether that is right or too
  conservative needs the wave's evaluation, not this bench.
* Whether the live player can read the true tower RNG (the memory observer, `project_memory_read_decision`): with
  exact RNG states a fork is no longer a sample of the unknown part, but the chaos means any draw the model misses
  (a cosmetic draw not modelled, a tick of latency) has the same effect; the fork-vs-game trace checks would tell.
* Not perturbed: the Lehmer state of RandomFire tasks already running (`WeaponState.private`) and in-flight
  projectile state; the effect of the perturbation lasts until the next round start (tower reseed), but the board
  has diverged by then.
* Only planted Park boards (r8-r22); other maps and the late game (r25+) are not measured. 12-16 plans per board,
  8 seeds: the flip rates have wide intervals (one plan = 6-8 points).

**Coordinator decision (2026-10-19, goal G1 (c) of `docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md`).** The rule that
follows from these numbers:

1. A **gate verdict** (a robust kill that is sent, a hold that is accepted, a fix that is bought because it holds) is
   a vote over K = 5 forks of the same question: the reference fork plus 4 RNG redraws (`perturb_rng`), run as
   parallel jobs like the start offsets and counted in the budget on consumption. *Robust kill* = kill in 5 of 5 (a
   kill that fails in any sample is fragile). *Held* = within the tolerance in at least 4 of 5 and no death in any.
   Anything else is *unresolved* and escalates as today. Verdicts that only order or prune (lattice order, the verdict
   cache's soft re-validation, the planner's mutation screening) keep the single reference fork.
2. The vote costs K - 1 extra forks only for candidates that passed the reference fork, so the kill side pays it on
   the few kills found and the hold side on the armed set. It is implemented in the G2 action layer as a `Query`
   parameter (`rng_samples`, default 1 until the wave's one evaluation measures the latency; the pool preset sets 5),
   not in the G1 wave; the B3 acceptance (fork == played match) keeps holding because the played match is the reference
   sample.
3. **Live play reads the true RNG.** The memory observer is to export each tower's `rng_state` and the match-level
   `MatchState.rng` fields from the client (the recorder layout knows the tower objects), so the live fork starts from
   the game's own draws; with that, the seed side of the vote covers only the draws the model misses (opponent
   actions, latency ticks). Added to the E8 recorder gaps (goal G3). Until then, the live player runs the vote.
4. `tools/bench_flips.py` is the regression metric for this rule: its two result files are the baseline; a finder
   change that moves the majority share on the B3 boards is reported with its numbers (`docs/AGENT_RULES.md` §2).

### Per-decision overhead (2026-10-19, branch `dec-overhead`)

Where a decision's wall goes (`tools/bench_verdicts.py` boards, preset `anytime`, in-process; (a) Python outside
the forks, (b) fork set-up and marshalling, (c) the forks: engine ticks plus the fork-side Python). Measured with
exclusive timers per category (scratch profiler, one decision = one `act`):

| board | (a) no-think decisions p50 / mean, before -> after | (a) think decisions p50, before -> after | (b) mean | (c) p50 |
|---|---|---|---|---|
| base | 2.9 / 3.5 -> 1.6 / 1.8 ms | 18 -> 12 ms | 0.9 ms | 62 ms |
| rhs | 3.6 / 4.0 -> 1.9 / 2.2 ms | 22 -> 13 ms | 1.3 ms | 52 ms |
| farms | 3.6 / 4.6 -> 1.7 / 2.0 ms | 19 -> 16 ms | 1.1 ms | 137 ms |

On 8 workers (b) is ~2.5 ms per decision (job pickling 1.1-1.4, the forkers' state clone 0.7-1.0, the native
attach 0.3-0.4) and (c) becomes the wait for the workers. The first threat think of a match pays ~210 ms once (the
scripted spot planner's coverage tables in `_defence_candidates`): a live runner should warm them at match start.
`rushes.warm_caches(state, gd)` fills the exact caches (both sides' catalogues, fronts, payout trajectories, the
horizon tables, the decision imports) before the match clock starts; it is not wired into `bloonsim/live/loop.py`
yet (the spot planner's tables need the player's own planner and are not covered).
A threat think with start offsets (60 forks / 150 000 ticks) is 97 % engine: in-process 710-750 ms for 42-44 forks
(16-18 ms per fork; parent Python 2-3 ms, fork-side Python 13-23 ms); on 8 workers 210-280 ms, of which the parent's
Python is 2 ms and job pickling 6-7 ms. The 0.65 s p50 of the match is therefore ticks: fewer or shorter forks, or
more workers, are what shorten it.

What changed (every item exact; `analysis._core.FAST_PATHS` = False, or `BLOONSIM_REFERENCE_PATHS=1`, runs the
reference computations, and the bench tools' JSON is identical both ways):

* `rushes.lattice_for_state` memoises lattices by their exact inputs (the sender view: tick, cash, income, timer, the
  receiver's queue; the catalogue key; round; powers; spacings; options): the kill gate, the kill think and the
  anytime loop of one decision share one lattice. The send catalogue is cached per `catalogue_key` (round counter,
  unlock reducers, the quote's unknowns, Monkey Town ownership, the sender field's spawn-modifier parameters: the
  loadout's pricing), the Pareto front and compositions per (catalogue, round, variants, pairs). A cache per cash
  *band* was not built: a plan's counts and purchase ticks are exact functions of the cash, so a band would change
  verdicts; the 5 % bands remain only in the anytime loop's plan order (`_vc_lists`).
* `Lattice.plans`: per-lattice memo; the level early stop (the order is level first and a level's ranks depend only
  on its own plans: once the levels below fraction f fill `max_plans`, the finer fractions are cut anyway); `_build`
  computes the spacing- and mode-independent fields once and skips keys already taken; `dispatch` finds the waves
  still spawning by bisection (the pop ticks are non-decreasing); `order_plans` reads each key once. Kill lattice
  (256 plans) 14.8 -> 4.0 ms, threat lattice (12 plans) 5.1 -> 0.8 ms on the B3 boards.
* The payout timer (`analysis.eco._payout_offsets`) and the power trackers (`belief._elapsed`) are float32
  recurrences: their trajectories are stored once and read by index instead of re-run tick by tick every decision.
* `bounds.live_estimate`: one estimate per belief update (`OpponentBelief._version`; 6-7 reads per decision).
* `KillFinder.horizon_end`: the tail per (bloonsets, boost) per forker (3 000 calls per board run).
* The anytime loop's kill candidates stop scanning the kill gate's memory after `kill_top` fresh plans.
* Fork scheduling (vulnerability finder, pool only; no verdict or budget changes: speculation is never counted):
  no follow-up jobs of a job whose allowance is a guess (the plans prefetched during the baseline fork guess
  allowance 0; their reaction-set and offset follow-ups carried the same wrong allowance) and no speculation beyond
  what the tick budget can still consume. Unconsumed jobs of an offset think on 8 workers 15-23 -> 12-21. The offset
  rule itself was already right: a plan broken at offset 0 gets no offset forks and the first failing offset ends
  the plan, in `find_vulnerabilities` and in the anytime loop's `threat_job_class`.

Not done (open): the belief clone (0.55 ms) and the forkers' second clone (`prepare_fork`, 0.7-0.9 ms per decision)
remain; a forker adopting the belief would save one of them but the kill and the threat forker of a decision mutate
opposite sides of it and the offline check reuses it. Think decisions keep 12-16 ms of Python (the finders' own logic,
the kill gate's lattices at two horizons, the reaction catalogue). Tests: `tests/decision/test_overhead.py`.

#### As of `act-fast` (2026-10-21, wave 4 of `docs/ACTION_SPACE_SCOPING_2026-10-19.md` §3 / §4)

The four items of scoping §3, each an exact cache (keyed on everything the computation reads; a hit returns what
the computation would return): the refactor changes no decision. Proof: `tests/decision/test_fast.py` compares every
cached answer with a fresh computation (the derived lattice at every cash and horizon incl. 1 % bucket boundaries and
on the reference paths; the plan cache at every decision of moving matches on `base` and Park r22; the catalogue
after a placement, an upgrade, a sell, a power use, a round, cash, lives and candidate change; the four signatures
against the per-call code of main `2843d47`; one belief per cycle with identical traces and match digest), the
replay fixtures of `act-log` are byte-equal on 0 and 8 workers (`test_declog.py`), and the five headless matches of
`actions_digests.json` (incl. `br` and `planner`) replay digest-, order- and stats-equal.

| Item (scoping §3) | What was built | Measured (per think decision, in-process medians; `tools/bench_decision.py`) |
|---|---|---|
| Lattice | `Lattice.derive`: the kill gate's second horizon and the kill curve's levels reuse the first lattice's sender view, catalogue, static part and payout ticks (only `cash_available` differs; filed in the memo under the fresh call's key). The cross-decision plan cache `rushes._PLANS`: the previous enumeration shifted by the tick delta when the count grid (per level and composition), spacings, boost modes, send cap, delivery latency, the plan prior and the receiver's queue pops that can still shape a schedule (pop >= tick + latency) are equal and the guards hold (every dispatch complete inside the window; the dearest attempted plan paid from the cash on hand, so no payout tick entered a schedule; the Bloon Boost readiness on the same side of every boosted plan). The static part shared instead of copied; `first_spawn_ticks` memoised. | One enumeration costs what it did (kill lattice 4.5 ms on `base`, 1.3 ms at Park r22; threat lattice 0.85 / 0.19 ms: `_build` 3.5 ms of which `dispatch` 1.7, `order_plans` 0.5). `derive` saves the second `lattice_for_state` (sender view, memo key, static-part lookup: 0.1-0.3 ms per gate check and per curve level). The plan cache hits when the inputs survive between two enumerations: on the moving-match test 20-50 hits per 12 s board; in the bench matches 0 hits for our kill lattice (the player ecoes every decision: the count grid and our waves in the opponent's queue change between two kill thinks 3 s apart) and 21-51 per run for the opponent's threat lattice and the loop's 5 % re-enumerations. The 5-10 ms the scoping expected did not materialise: a sending player changes exactly the inputs a schedule depends on. A kill think still enumerates once (3-4.6 ms on the B3 boards, 1.1 ms at r22). |
| Reaction catalogue | `reactions.reaction_catalogue_cached` per exact key (round, lives, cash, the power trackers, the towers incl. total spent and boost reducers, the candidates, the config and game data by identity); the vulnerability finder reads it. | 12-20 hits of 15-23 builds per 10 s run; the build itself is 0.03-0.11 ms on these boards (2-5 towers), so the saving is bounded by that. |
| Signatures | `verdicts.ObsKeys` (the Observation fields of both signatures) and `SearchPlayer._obs_keys` (board tuples, lives, cash bound and its buckets, activations, regime, power readiness, tolerance), computed once per (Observation, belief version) and shared by `_kill_gate_sig`, `_skip_threat`, `_kill_signature`, `_verdict_sigs`; the per-call parts (own cash, policy state, allowance) stay per call. | With the verdict cache (5-6 signature calls per think decision) 0.36-0.44 -> 0.18-0.22 ms; without it 0.04-0.08 ms either way. |
| Belief / base | One belief per consumer per `act` (`_belief_memo`: `vuln` for the threat think and the checkpoints, `kill` for the kill think, the curve and the anytime loop); outside `act` every call builds its own as before. | Builds per think decision 2.09 -> 1.73 (`anytime`), unchanged with `default` (the two thinks use different consumers); 0.3-0.4 ms per think decision with the loop. `PoolStats.base_sends` do not fall (16-19 per think decision on 8 workers): every forker ships its own base (the belief clone after its own edits: keep-alive, attacker cash, a candidate's purchase, the fix candidates' sells), so one base per cycle needs a worker-side recipe (ship the belief once, rebuild each forker from (recipe, belief) on the worker: `forkpool` protocol, `KillFinder.__init__` as a pure function of the recipe). Not done here (`forkpool.py` is `act-batch`'s protocol work). |

Measurement notes. `tools/bench_decision.py` plays each board as a short live match (the B3 rushes 4 s after the
snapshot; a MOAB-class plan at r22; both players' cash >= 2000) and classifies every `act` from the player's records:
`plain` (no query), `loop` (the ANYTIME query only), `think` (a finder think); the think overhead is the act wall minus
the forks (in-process `run_job`; on the pool the parent's blocked `wait_s`) minus the forkers' construction. The
baseline run on `2843d47` attributed no lattice enumeration to the `default` preset's think decisions (0 per decision)
while attributing 1.3-1.6 to the `anytime` preset's; an A/B on the final code with the act-fast lattice paths disabled
(the LATTICE runner without `derive_from`, the plan cache off, the belief memo off) gives the same think overhead as
with them (15.5-15.9 vs 15.8 ms p50 on `base`/`default`, 6 s, same process), so the comparable before/after for the
lattice item is that A/B, and the per-think overhead of 12-16 ms measured by `dec-overhead` on these boards stands:
the finders' own Python (5-6 ms: `find_kill` / `find_vulnerabilities` / `fix_with_reactions` outside their forks), the
kill lattice's enumeration (3-4.6 ms), the forkers' construction (1.5-5.7 ms: one `prepare_fork` clone per forker,
the fix search's per candidate), the defence candidates (1 ms), the belief (1 ms). On 8 workers the parent adds the
job pickling and the base sends (16-19 x 40-53 KB per think decision: 5-8 ms), which is where the next real gain is
(the recipe above, and a C++ `enumerate_sends` for the kill lattice: scoping §3 named it the step after the cache,
and the cache's miss rate in play makes it the step).

Final numbers against the scoping §2.2 targets (`tools/bench_decision.py`, best of 3, 10 s of game per run; before =
main `2843d47` at load 7-8, after = `72e7a5b` (act-fast on main `1e92495`); the in-process rows from
`docs/decision/results/bench_decision.md`, the 8-worker rows from `bench_decision_8w_quiet.md` (rerun at load 2.4-5.5
because the first run started at load 9.9); p50 / p95 wall ms; `plain` = a decision without a think, `think` = a
think decision's Python outside the forks, `step` = the anytime loop's decision with the `anytime` preset):

| board | plain 0 w, before -> after | think 0 w | think 8 w | step 8 w | targets met (plain <= 5 / 10, think <= 8 p50, step <= 100 p50 at 8 w) |
|---|---|---|---|---|---|
| `base` | 0.12 / 0.29 -> 0.13 / 0.31 | 10.9 -> 15.7 | 18.8 -> 21.5 | 97.1 / 108.5 -> 97.2 / 106.3 | plain yes; think no; step yes (at the edge) |
| `rhs` | 0.12 / 0.21 -> 0.13 / 0.21 | 8.6 -> 9.9 | 13.5 -> 14.1 | 95.7 / 109.4 -> 94.3 / 108.5 | plain yes; think no; step yes |
| `farms` | 0.13 / 0.22 -> 0.14 / 0.21 | 15.7 -> 19.5 | 23.9 -> 27.2 | 104.6 / 156.7 -> 103.3 / 156.2 | plain yes; think no; step no (3 % over) |
| Park r22 | 0.19 / 0.32 -> 0.17 / 0.27 | 5.3 -> 6.2 | 8.2 -> 9.3 | 33.1 / 41.7 -> 32.4 / 40.9 | plain yes; think yes in-process, no on 8 workers; step yes |

The think p95 (215-250 ms before and after on a quiet machine) is the first think of a match (imports, the first
lattice of a board, the pool's first base). The think p50 differences are within the run-to-run spread of these 9-11
think samples per run and of the load (the same code measured 15.7 in one run and 15.5-15.9 vs 15.8 ms in the
in-process A/B); the honest reading is "unchanged": the four items remove 0.5-1 ms of Python from a think decision
(the second lattice build, the catalogue, half the signature work, a belief build with the loop) out of 10-20 ms, and
the pool rows are dominated by the base sends the fourth item could not remove without the worker-side recipe. The
per-query numbers (`tools/bench_queries.py --workers 0 8 --reps 3`, `docs/decision/results/bench_queries_act_fast.md`
vs `bench_queries.md`) are equal within noise, every kind being engine ticks (KILL 63.4 -> 63.8 ms, THREAT 316.7 ->
317.5, THREAT_EVENT 228.8 -> 227.6, anytime step 42.6 -> 43.1, no-think act 0.1 / 0.2 on 8 workers). §2.2 status:
the no-think decision is 30x inside its target (0.12-0.18 ms p50, 0.2-0.3 ms p95, a moving match); the anytime step
is inside its 0.1 s on three boards and 3 % over on `farms` (as before); the think decision's 8 ms p50 is met only at
Park r22 in-process; on the B3 boards it needs the finders' own Python (5-6 ms, `act-queries` territory) and the
kill lattice's enumeration (3-4.6 ms, C++ `enumerate_sends`) to move, and on 8 workers the base sends (5-8 ms, the
recipe), none of which is an exact cache around today's functions.

#### Resident beliefs and recipes (2026-10-21, branch `live-resident`; `docs/live/G3_PLAN_2026-10-21.md` §3.2)

**Why.** Before this branch `_PoolSession.blob` pickled every forker's whole base (`forker_spec`: scalar attributes +
`Rollout.state`, 40-57 KB, 1.5-2 ms) and sent it to every worker that ran one of its jobs: 16-19 sends per think
decision on 8 workers, 5-8 ms of parent time. The forkers of one think (kill finder, vulnerability forker, fix
candidates, RNG samples) are all built from the same belief state with small, known edits.

**Contract** (`decision/forkpool.py`):

* A forker's base is a pure function of its recipe `Recipe(root, derive, cls, ctor_kwargs, post_ops)`, recorded by
  the constructors: `KillFinder.__init__` (root and derive from `forkpool.root_of(state)`, its keyword arguments;
  `reactions` is turned into a tuple first, the only body change) and `VulnForker.__init__` (its own `cls` and
  arguments; the `defender_cash_bonus` edit stays inside the constructor, so the worker runs it too). `post_ops`:
  `("eco_stream", rows)` (`VulnForker.set_eco_stream`) and `("submit", player, action)` (`KillFinder.submit_base`,
  which replaces the three direct `vf.base.submit` sites: the fix search, the checkpoint judge, the FIX vote).
  `seal_recipe` closes a constructor; `recipe_op` (a context manager around each recorded edit) appends the op.
* **Fallback detection.** `KillFinder._recipe_ok` plus a fingerprint of the native base taken after the constructor
  and after every recorded op: the C++ `Sim` object (`invalidate` replaces it) and its `action_seq` (`submit` advances
  it). Any other edit of `base` (a direct `base.submit`, an `_ms` edit followed by `invalidate`) changes the fingerprint,
  clears `_recipe_ok` for good, and the forker ships its full base as before (`PoolStats.recipe_fallbacks`). An edit of
  `_ms` alone, without `invalidate`, reaches no native fork and is not detected (as before: such an edit never reached
  the C++ base either). `tests/decision/test_forkpool.py` / `test_batch_forks.py` plant a Python-only action with a
  direct `base.submit`: those forkers take the fallback and fail `native` exactly as before.
* **Derived roots.** `queries.perturb_rng(state, seed)` records `(result, state, ("perturb_rng", seed))` in
  `forkpool._DERIVED` (an LRU of 16 with strong references). Departure from §3.2's `_derived_from` attribute:
  `MatchState` is a slotted dataclass without `__weakref__`, so neither an attribute nor a weak map is possible; the
  strong references keep the ids unique while an entry lives.
* **Messages.** `("belief", bkey, blob)` once per worker per root, lazily before the first recipe that needs it;
  workers keep `BELIEFS_KEPT = 4` roots, LRU, and the parent mirrors each worker's set (`_Worker.beliefs`). The parent
  registers roots by identity (`ForkPool._roots`, 4, LRU, strong references) with a cheap guard fingerprint (tick,
  action counter, pending actions, both players' cash / lives / income): a root edited in place after it was shipped is
  registered again under a new key (the player never does it: every forker clones its belief). The root is pickled
  once per registration (`belief_pickles`), without its event log (every recipe consumer clones it with
  `drop_events=True` first). `("recipe", skey, rblob)` replaces `("base", skey, blob)`: rblob = (class module /
  qualname, the scalar attributes as `forker_spec` sends them, bkey, derive, ctor_kwargs, post_ops, base hash or None).
  `forker_from_recipe(rblob, beliefs, gd)` applies `derive` to the root, calls the real constructor (`executor=None`),
  forces `require_native` (as `forker_from_spec`), applies `post_ops` in order, then `vars(f).update(attrs)`. Batches
  (`ForkBatch`) use the same per-session path, so `match/forks.py` is unchanged.
* **Verification.** `ForkPool(..., verify_recipes=False)`; when True the recipe carries the parent base's native
  `state_hash()` and the worker compares the rebuilt one; a mismatch fails the job with the new `ForkPoolError` kind
  `"recipe"`. On in every test of `test_resident.py`, off in play. `ForkPool(recipes=False)` keeps the old full-base
  path (A/B and `test_fast.py`'s pinned prediction).
* **Worker LRUs.** A worker now moves a forker to the end of its LRU when a job uses it, as the parent's mirror always
  did (before, the worker evicted by insertion order: a latent mirror mismatch that needed more than 6 live forkers
  per worker to show).
* `PoolStats`: `belief_pickles`, `belief_sends`, `belief_bytes`, `belief_pickle_s`, `recipe_sends`, `recipe_bytes`,
  `recipe_fallbacks`; `bases` / `base_sends` keep their meaning (full bases) and are 0 on the recipe path.
* `ForkPool.warm(state, ticks=60) -> list[float]`: drains, then every worker builds a strict `Rollout` of `state`,
  steps `ticks`, drops it and answers with its ms (the map's static tables compiled before the clock). No record, no
  stat. `live-warm` calls it. `ForkPool.worker_keys()` (tests) asks every worker for its LRU keys.
* **Optional derive (kill belief from the vuln root): holds, not built.** `belief.build_belief(consumer="kill")`
  differs from `"vuln"` only by the opponent's cash (`cash_hi(opp_cash_margin, opp_cash_abs)` instead of `live_cash`;
  `test_kill_belief_is_the_vuln_belief_with_the_cash_bound`, digest-equal after that one field on `base` and
  `farms`). Building it needs `SearchPlayer._belief` (branch `live-async`'s file) or `belief.py` to hand the vuln
  root to the kill consumer, outside this branch's files; a decision with both thinks therefore pickles two roots.

**Tests** (`tests/decision/test_resident.py`, every pool `verify_recipes=True`): the three B3 decision fixtures replay
byte-equal on 8 workers with `base_sends == 0` and no fallback (0 workers: `test_declog.py`); every forker kind (kill,
its robust sets, vulnerability with an eco stream, a fix candidate with a cash bonus, an eco stream and a `submit`
op, kill and vulnerability RNG samples) rebuilt from its recipe has the parent's hash, the same attributes and the
same records, in process and on a 2-worker pool, on the B3 `base` board and on Park r22 (one belief pickle for all
of them); a tampered recipe fails with kind `recipe`; a planted match on `base` (the default preset, 2 workers) gives
the in-process traces and digest, `base_sends == 0`, `belief_pickles` = the roots the act used (2 on every act with a
kill and a threat think), `recipe_sends` = (forker, worker) pairs; an unrecorded edit (a silenced `recipe_op`, a
direct `_ms` edit + `invalidate`, a direct `base.submit`) falls back and forks the in-process records; five roots evict
the first on both sides and a forker on it re-ships it; `ForkPool.warm` changes no record and no stat.
`tests/decision/test_fast.py::test_pool_base_sends_as_predicted` keeps its prediction on `recipes=False` and checks the
recipe path ships no base with the same traces.

**Measured** (`tools/bench_decision.py --workers 0 8 --reps 1`, the four boards, both presets, 12 s of game per run,
commit `1aae7b4`, one run as §3.2 allows; load average 7.0 / 7.9 -> 7.7 / 7.6: other agents were running, so the
wall-time columns are noisy; before = the act-fast 8-worker rows of `results/bench_decision_8w_quiet.md`, best of 3 at
load 2.4-5.5). Per think decision on 8 workers:

| board | preset | full bases shipped, before -> after | belief pickles (per think) / max per decision | belief sends | recipes | think overhead p50 ms, before -> after (0 w after) | anytime step p50 ms, before -> after |
|---|---|---|---|---|---|---|---|
| `base` | default | 16 -> 0 | 1.46 (1.0) / 2 | 11.4 | 15.9 | 21.5 -> 28.9 (13.2) | - |
| `base` | anytime | 18.3 -> 0 | 1.69 (1.16) / 2 | 12.2 | 18.3 | 23.2 -> 30.3 (16.4) | 97.2 -> 97.8 |
| `rhs` | default | 16 -> 0 | 1.27 (1.0) / 2 | 10.2 | 15.3 | 14.1 -> 18.5 (13.4) | - |
| `rhs` | anytime | 19.2 -> 0 | 1.55 (1.21) / 2 | 11.2 | 18.2 | 17.7 -> 23.0 (16.9) | 94.3 -> 91.6 |
| `farms` | default | 15.3 -> 0 | 1.18 (1.0) / 2 | 9.2 | 14.9 | 27.2 -> 15.2 (13.8) | - |
| `farms` | anytime | 19.2 -> 0 | 1.55 (1.31) / 2 | 10.7 | 18.7 | 26.9 -> 25.1 (19.1) | 103.3 -> 108.6 |
| Park r22 | default | 11.7 -> 0 | 1.27 (1.0) / 2 | 9.7 | 11.9 | 9.3 -> 12.4 (7.2) | - |
| Park r22 | anytime | 15.8 -> 0 | 1.55 (1.21) / 2 | 11.0 | 16.2 | 12.0 -> 11.9 (7.7) | 32.4 -> 36.4 |

No forker fell back (`recipe_fallbacks` 0 on every board). With the default preset every think pickles exactly one
root (kill belief or vuln belief); with `anytime` the loop's ANYTIME query adds its own (the `kill` belief of a
decision without a think, 1.16-1.31 per think). The parent's pickling on the first board of the run (`base`,
default; the pool counters are cumulative across boards): 19 root pickles, 28 KB each, 10.9 ms in all (0.84 ms per
think decision) against 80 base pickles and 79.6 ms on the same board in the run stored in `results/bench_decision.json` (commit
`de11a72`, load 9.9 at its start; 7.2 ms per think decision); bytes over the pipes 4.2 MB (148 roots, 207 recipes of 155 bytes) against 9.7 MB (355
bases). So the transfer the recipe was built to remove is gone (about 6 ms of parent pickling per think decision).
The think overhead p50 on 8 workers did not fall measurably in this run: it moved by -12 to +7 ms per board against a
quieter machine's best of 3, with 11-13 think samples per board and the finders' own Python on the pool (non-wait
parent time: dispatch, record unpickling) at 7-17 ms against 2.5-5.8 ms in process; the `farms` anytime step is
108.6 ms p50 (target 100, 102.5 before). The coordinator's W1 bench (`--reps 3`, quiet machine, G3 §6.1) is the
comparable number; the in-process rows are unchanged (13.2-13.8 ms think overhead on the B3 boards, 7.2 at Park r22;
the constructors' recipe recording is inside the 1.3-2.1 ms set-up column, as before).

#### Native lattice build (2026-10-21, branch `live-cpp-lattice`; `docs/live/G3_PLAN_2026-10-21.md` §3.11)

**What.** `rushes.Lattice._build` (the plans of one composition and count vector: dispatch per spacing, the boost
modes, the plan objects, the plan cache's guards) runs in C++: `_cfull.build_plans(lat, comp, counts, shares, frac,
level, spacings, modes, skip)` in `bloonsim/cpp/full/fs_lattice.cpp` (part of the `_cfull` unity build; registered
once per process by `rushes._native_build` through `_cfull.lattice_register`: the `RushPlan` / `SendOrder` slots
dataclasses and their fields, `PlanPrior`, `frozenset().union`, `DT`, the dispatch window, the queue size). `_build`
calls it when `analysis._core.FAST_PATHS` and `rushes.NATIVE_LATTICE` (default on; `BLOONSIM_NATIVE_LATTICE=0` at
import or the flag at run time keeps the Python fast path) and the extension has it; `FAST_PATHS = False` still
selects `_build_ref`. Every caller of `_build` (`plans`, `minimal_plans`, `cheap_plans`, `siblings`, the verdict
cache's `replan`) gets it. The `_cfull` ABI stays 17: only module functions were added (no pack format change); an
older build without `build_plans` is detected by `hasattr` and the Python code runs.

**Exactness.** The same plans in the same order, every field of the same type, and the same writes of `_max_cost`,
`_incomplete`, `_boost_excl`, `_boost_incl`: `dispatch` (bisection on non-decreasing pops, else `_dispatch_linear`'s
linear count) on doubles where Python uses floats (`cash += income * mult`, the clamp with Python's `max` / `min` tie
rules), `first_spawn_ticks` / `runtime_ticks` in float32 with a double -> float rounding after every operation,
`secs_to_ticks` with round-half-even, `PlanPrior.score` in its operation order, and every `sum()` of floats as
CPython 3.12+ computes it (0 + x0, then Neumaier compensation added at the end when non-zero: equal to the naive sum
for the one- and two-variant compositions of the lattice, not in general). The plan objects are the dataclasses
themselves, allocated with `tp_alloc` and their slots written in place (the `fs_obs.cpp` pattern), and they share the
objects the Python fast path shares (one `sends` / `composition` / cost / prior / tags per call, one tick tuple per
spacing, `boost_tick` the purchase tuple's own int, a plain variant's key = its `bloonset` string, as `str + "" + ""`
is in CPython), so even the pickles are byte-equal. Inputs it does not reproduce exactly return None and the Python
code runs, with no side effect: a prior with a score function (`PlanPrior.fn`) or not a `PlanPrior`, a count that is
not an exact int (numpy), an empty send list (the reference raises `IndexError` for a boost mode), a fraction of a
float subclass, a non-float cost / eco / speed, any attribute missing. `_cfull.lattice_stats()` counts calls,
fallbacks and plans (tests).

**Tests** (`tests/decision/test_lattice_native.py`): native == Python fast == reference (`plans`, `minimal_plans`,
`cheap_plans`, `siblings`, every field and type, `repr` incl. the tags' order; guards and pickles native == Python) on
the B3 boards and Park r22, both senders, the kill / threat / delay options, four Bloon Boost readiness states, three
cash levels (192 lattices, 0 fallbacks); `_build` call by call as `plans` makes them, with and without `skip`, the
guards after every call; 200 seeded random lattices (catalogue round 1-30 with / without Monkey Town, a random
subset, perturbed prices, the sender view incl. unsorted queue pops, payout timer, multipliers, latency, readiness incl.
an int, 1-3 spacings, any boost-mode subset, horizon, variants, pairs, send cap, fractions, the plan prior) with a
derived lattice and six direct `_build` calls each (1-3 variants, zero counts, duplicate and unknown modes, a `skip`
dict); the fallbacks; the short `actions_digests.json` match digest-equal with the native build in use. The decision
fixtures (`test_declog.py`) and the digests replay unchanged; no golden changes.

**Measured** (the test's printout, in process, p50 of 30 fresh enumerations at the bench boards' cash >= 2000; the
kill think's `plans(kill_finder_plans)` with the memo and the plan cache missing, as in play):

| board | kill lattice (plans) Python -> native ms | threat lattice (12 plans) Python -> native ms |
|---|---|---|
| `base` | 4.55 -> 1.63 (256) | 0.86 -> 0.28 |
| `rhs` | 4.56 -> 1.64 (256) | 0.86 -> 0.28 |
| `farms` | 4.49 -> 1.63 (256) | 0.86 -> 0.27 |
| Park r22 | 1.28 -> 0.49 (135) | 0.20 -> 0.09 |

About 2.9 ms per kill think on the B3 boards (0.8 ms at r22) and 0.6 ms per threat think. What is left of the 1.6 ms is
Python around `_build` in `Lattice.plans` (two `RushPlan.key` property reads per built plan for the de-duplication,
the count grid) and `order_plans` (one key per plan and four sorts, about 0.4 ms): the next lever, if it is one, is a
native `order_plans` or the key carried by the plan (outside this branch's files).

### Decision and fork logs (2026-10-21, branch `act-log`; `docs/ACTION_SPACE_SCOPING_2026-10-19.md` §2.5, G2 wave 1)

Every decision and every fork of the decision player is persisted as versioned JSONL training data
(`bloonsim/decision/declog.py`), one file per game per player (`.gz` optional), without changing a decision: the
in-memory traces (`kill_trace`, `vuln_trace`, `spend_trace`, `thinks`, `kill_curve`, `rush_events`, `orders`) stay as
they were and the log is built from them. The file is `header`, then `decision` / `fork` records in the order they
were produced, then `summary` (the complete rush-event records, `spend_stats`, `kill_gate_stats`, the orders).

| Record | Groups (fields) |
|---|---|
| `DecisionRecord` (one per decision that thought, held, bought, changed an option or saw a rush event; cheap decisions sampled with `sample_every`) | `ids` (match_id, decision_id `t<tick>`, tick, player, side, map, seed); `versions`; `state` (tick, round, phase, next_round_in, next_income_in; `me`: cash, pending_cost, income, lives, powers [name, uses, ready_in], board [type, p1, p2, x, y, targeting], queue_len; `them`: cash, income, lives, `cash_est` (cash, lo, hi, income, regime, source, preset), powers, board, queue_len; `own_field_sends` of the last 8 s; `waves_recent_classes`); `thinks` (kind, role, query_id `<role>@<tick>`, forks, ticks, max_fork_ticks, wall_ms, complete, stopped_by_deadline, applies_at, answer = the think's outcome line, cash_regime; the curve think's levels); `candidates` (since `act-candidates`: the arbiter's rows, `actions.Candidates.rows`: kind, key, cost, source, gate {kind, query_id, verdict}, score = -rung, rank, open; a hold candidate's amount / until / reason); `choices` (`emitted` = `actions.Choice.as_dict`: kind, key, cost, actions, gate; `holds` = the `HoldAction`s applied: amount, until, reason fix / kill / reserve / pending / order / step / need, source, gate; eco_held, held); `options` (below); `status` (threat_status, threat_safe, kill_hot, responding, armed, danger_until, need, kill_hold, kill_pending, counter, kill_order, next_threat, next_kill); `latency` (act_wall_ms; the live rows come with `act-live`); `spend` (the `spend_trace` record, verbatim); `events` (rush events opened on this decision); `orders` (the order lines of this decision) |
| `ForkRecord` (one per fork of every finder think: kill finder, kill curve, periodic / event / survive threat thinks, race re-forks) | `ids` (fork_id, query_id, decision_id, position_id, role in kill / curve / threat / event / survive / race / fix / checkpoint / loop / batch / spot / line, match_id); `versions` + `base_state_hash` (`Sim.state_hash` of the belief state the think forked); `question` (side, `plan` {key, cost, rbe, level, sends, composition, spacing, boost, fraction, purchase_ticks, first_spawn_tick, boost_tick, eco, prior, tick0}, reaction_set, start_offset, attacker_cash, tolerance, escalated, `defender_model` {delay}, `rng_sample` 0 / `rng_knob` "reference": the RNG perturbation of the fork, so the K-sample vote of "Verdict flip rate" (the `rng_samples` `Query` parameter) is logged per sample); `answer` (verdict, lives_before, lives_taken / lives_lost, leak_tick, death_tick, ticks, bought, rejected, reactions fired, robust, note, defender, eco, offsets, unjudged_offsets, source think / loop / batch, wall_ms, worker); `order` (prior_rank = position within its think, prior_score = the plan's prior, model_hash); `context` (tick, round, think verdict, opp_lives, plans_total, cash_regime; armed, safe, baseline_lost, mode, rush_event). `KILL_MAP` / `VULN_MAP` map every key of today's `kill_trace` / `vuln_trace` records to one field and `to_trace()` rebuilds them exactly; an unmapped key lands in `extra` (none today; `test_declog.py` pins the key sets) |
| `PositionRecord` (the batch forker's input, the replay tool's position) | kind (`b3`, `spend`, `match`), map, side, params, config, source, tick, spec_hash (the `forker_spec` blob), behaviour_hash |

**Option rows** (`docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md` §2b): `DecisionRecord.options` has one row per macro
action start and end. Since `act-candidates` the rows are the player's own (`SearchPlayer._option_row`, written at the
exact start / end of a fix need `fix:<label>`, a kill order `send:<label>`, a save-for-kill hold `hold:kill:<plan>`,
a pending kill `pending:<plan>`; before, the log derived them from the option state between two decisions): `event`,
`kind` (fix / send_plan / hold / pending), `key`, `tick`, `round`, `gate` = the option's `GateRef` (kind, query_id
such as `threat@t1200` / `kill@t1234` / `curve@t900`, verdict held / unheld / robust / ..., plus `source` and, for a
fix, the failing `plans`), `params` (the option's parameters from the logger's state snapshot: cost, deadlines,
created tick, sends / level / payout tick), `outcome` (the player's text: fix `bought` / `dropped: why` / `replaced
by X`; kill order `issued: all n sends` / `expired: i of n sends issued`; hold `dropped: why`; pending `sent: cash
there` / `dropped: why`), `cost`, and the order lines of that decision naming the option. A counter-rush that fires
is a `send_plan` option with source `counter` (its gate kind `counter`); the counter-rush record itself is in
`status.counter`.

**Candidates and choices** (`act-candidates`, 2026-10-21): `SearchPlayer._record_decision` keeps the row it builds
for `spend_records` (candidates = `Candidates.rows`, choices / holds = `Arbitration.rows`) in `_arb_rec` for every
decision when a log is attached (uncapped; `spend_records` stays the capped in-memory list the tests and
`replay_decisions` read), `_option_row` appends every option row to `_option_pending`, and `DecisionLogger._decision`
fills `candidates`, `choices.emitted` (one row per emitted `MacroAction`, with its gate; the collection click is not
listed), `choices.holds` and `options` from them, draining the option rows into the record. The log derives nothing
from state transitions any more; a player with its own spend path (`ScriptedBasePlayer`, the `br` opponent) keeps the
legacy derivation (one emitted row per match action, gate None; holds from the option state). The five fixtures were
re-recorded: the only paths that moved are `candidates`, `choices.emitted`, `choices.holds` and `options` (record
counts unchanged: 79 / 318, 56 / 260, 114 / 282, 3, 2).

**Version stamps** in every record: `behaviour_hash` (since `act-behaviour` the player's `Behaviour.hash`, DESIGN
"Behaviour"; for a bare `SearchConfig` with no behaviour object the placeholder stays: sha256 of the `SearchConfig`
behaviour fields, `declog.BEHAVIOUR_FIELDS`, plus the `spend_policy` / `power_policy` / `lattice_policy` /
`leak_tolerance` blocks `bounds.load_bounds` serves from the default behaviour), `compute_hash` (the whole
`SearchConfig`), `opponent_model_hash`
(`bounds.json` presets + fit + the `OpponentPriors` data when set), `engine` (`fast.build_info()` + the `semantics-v1`
commit), `code_commit` (HEAD), `schema` 1. A compute-only override changes `compute_hash` only; a behaviour field
changes both.

**Determinism rule** (§2.3): a record depends on (Observation, belief, behaviour hash, ComputeConfig, seed) only. Wall
times and worker ids are *volatile* (`declog.VOLATILE`: wall_ms, wall_s, worker, act_wall_ms, react_wall_ms,
kill_wall_ms, capture_to_issue_ms); `strip_volatile` nulls them, the fixtures are written in that form and without
per-record `versions` (`code_commit` / `engine` move with every commit and build), and `diff_records` compares two logs
field by field outside them. Nothing in the decision path reads the clock or `random`; `base_state_hash` is the native
hash of the belief state (the same on any worker count and in any process).

**Wiring.** `SearchPlayer(log_sink=...)` (or `player.log_sink = sink` before `reset`) makes `reset` build a
`declog.DecisionLogger` in `player.log`; the four trace-append sites (`_kill_finder_think`, `_kill_curve_step`,
`_vuln_think`, `_race_deaths`) go through `SearchPlayer._trace_append(which, rec, plan)` (the capped in-memory list
plus the uncapped sink); `act` calls `log.decision(...)` after `_act`; `_belief` stamps the base hash; `_trace_spend`
keeps the decision's record in `_spend_rec`. `eval.players.Recorder` opens a `FileSink` at
`<log_dir>/<game>.decisions.jsonl` when the player spec carries `log_dir` / `log_game` / `log_seed`
(`EvalConfig.log_dir`: `build_jobs` names the games `g<i>_<map>_bot<side>[_v<k>]`, the opponent's file `..._opp`;
`BestResponsePlayer` logs too) and closes it with the summary when the pool collects `eval_report()`.
`tools/replay_decisions.py` replays a log's position through `act` and diffs the records (`--record POSITION --out`,
`--compare A B`, `--workers N`).

**Fixtures** (`tests/decision/fixtures/`, the replay oracle of every later `act-*` branch): `decisions_b3_base.jsonl.gz`
(the B3 base board of `test_vulnfinder.py` with the bench rush, 8 s after the first spawn: 79 decisions, 318 forks,
34 KB), `decisions_b3_rhs.jsonl.gz` (6 s: 56 / 260, 27 KB), `decisions_b3_farms.jsonl.gz` (6 s: 114 / 282, 34 KB),
`decisions_spend_fixhold.jsonl` and `decisions_spend_dropped.jsonl` (the `test_spend.py` boards through `act`: 3 and 2
decisions, 10 and 9 KB). `tests/decision/test_declog.py`: schema round trip and stamps; every legacy trace key present
and `to_trace()` equal to the in-memory traces; every fixture replays byte-equal (lines after the header); the same
records on 0 and 8 fork workers and in a second process; logging changes no decision (orders, traces, stats equal with
and without a sink); the harness writes the four files of a 2-game `search:off` vs `br:greedy` run with equal outcomes.
Measured overhead on `b3:base` (in process, file sink, volatile fields kept): 33 ms of 13.3 s = 0.24 % for 79 decisions
and 318 forks (825 KB uncompressed), of which the belief-state hash is one native import per belief.

Open (for the later branches): the fix search's forks (`fix_with_reactions`, today only `fix.table`), the checkpoint
judge's and the anytime loop's forks have no trace site and are not logged (they come through
`QueryResult.fork_records` in `act-queries`, which also fills `stopped_by_deadline` / `applies_at`); `rng_sample` is
always 0 until `rng_samples` exists; the live `LatencyLog` fields come with `act-live`; the `ScriptedBasePlayer` log
has no candidates and no gates on its emitted rows (its spend path has no candidate list); an option row written on
an act that produced no decision record waits for the next record (its own `tick` says when it happened). Done:
`candidates`, the gates of `choices.emitted`, the arbiter's `holds` and the player's own option rows
(`act-candidates`).

### Queries (2026-10-21, branch `act-queries`)

`docs/ACTION_SPACE_SCOPING_2026-10-19.md` §2.1-§2.3, wave 2. Every fork question of the decision player is one
interface, `decision/queries.py`: `Query.run(state, QuerySpec(kind, params, Budget(forks, ticks), rng_samples=1,
anytime=False), executor=, should_stop=, behaviour=) -> QueryResult(answer, complete, forks, ticks, wall_s,
applies_at, fork_records, stopped_by_deadline, summary, vote)`. The wrappers call today's functions with today's
arguments (the module lookup is at call time, so a planted `killfinder.find_kill` is still planted), and the think
group of `SearchPlayer` (`_kill_gate_check`, `_kill_finder_think`, `_kill_curve_step`, `_vuln_think`, `_race_deaths`,
`_checkpoint_think`, `_verdict_step`) forks through them and nowhere else. **The refactor changes no decision**: with
`rng_samples=1` every verdict, budget, trace (`kill_trace`, `vuln_trace`, `thinks`, `cycle_log`, orders) is what it
was (the module tests `test_spend`, `test_vulnfinder`, `test_killfinder`, `test_trigger`, `test_verdicts`,
`test_rush_reactions`, `test_forkpool` run unchanged; `test_queries.py` checks each wrapper's answer against the direct
function on the planted boards). The replay fixtures of branch `act-log` are the equality oracle once that branch is
merged (not available at this commit).

| kind | wraps | called from |
|---|---|---|
| `LATTICE` | `rushes.lattice_for_state`, `vulnfinder.opponent_plans` (pure, 0 forks) | the kill gate (both horizons), the kill think's fallback lattice, the kill curve's levels, the threat think's opponent plans |
| `CASH_PROJECTION` | `bounds.live_cash` / `live_regime` / `live_estimate`, the belief's `income_hi` | the threat think |
| `KILL` / `KILL_CURVE` | `killfinder.find_kill` | `_kill_finder_think` / `_kill_curve_step` |
| `THREAT` / `THREAT_EVENT` / `SURVIVE` | `vulnfinder.find_vulnerabilities` (event: the re-check's own forker and allowance, no baseline; survive: `live_armed`) | `_vuln_think` |
| `FIX` | `vulnfinder.fix_with_reactions` | `_vuln_think` |
| `RACE` | the counter-rush race's re-forks (live policy, no tolerance, horizon cut at K + margin) | `_race_deaths` |
| `CHECKPOINT` | `checkpoints.reserve_schedule` with `vulnfinder.checkpoint_judge` on the finders' executor | `_checkpoint_think` |
| `ANYTIME` | `verdicts.VerdictCache.run_tasks` (one tick of the anytime loop; `complete` is always False) | `_verdict_step` |
| `SPOT_SCORE`, `LINE_EVAL` | `maps_ai.simscore.run_probe`, `planner.evaluate_lines` / `checkpoint_check` (offline) | tools only |

(`ANYTIME` is §1.2's "verdict cache / anytime loop" row: one tick's tasks mix kill and threat questions under one
budget and one consumption order, so folding them into the KILL / THREAT anytime flag would split the budget; the kill
gate's two lattices are LATTICE queries.) Budgets are granted from `forkpool.CycleBudget` in the player as before and
passed as `Budget`; the finders count on consumption, so answers are identical on any worker count. `complete` is
`not exhausted` (KILL), `VulnReport.complete` (THREAT: an incomplete report is never safe), and False whenever the
live deadline fired (`stopped_by_deadline`: `should_stop` is wrapped, passed through unchanged, and remembered).
Every fork a question consumed is one `ForkRecord` (`ids`: fork id, query id, role, rng sample; `question`: side,
plan fields, reaction set, start offset, attacker cash, tolerance, allowance, defender model, end tick, escalation;
`answer`: the fork record's fields plus `resolved` / `pruned` / `source`; `order`: prior rank and score; `versions`),
captured by a logging wrapper of the executor's sessions (the finders see the same sessions and the same records;
nothing about speculation or consumption changes). `SearchPlayer.queries` keeps a light note per query (kind, forks,
ticks, wall ms, complete, deadline, applies_at, answer summary, vote) and `report()["thinks"]["queries"]` the wall
p50 / p95 per kind; `latency.measure` reports them. `declog.ForkRecord` (branch `act-log`) replaces the local
dataclass when it lands (same groups).

**`rng_samples`** (the coordinator decision of "Verdict flip rate across seeds and start offsets", implemented as the
query parameter; `SearchPlayer.rng_samples`, default 1 = today). With K > 1 a gate verdict is a vote over the
reference fork plus K - 1 forks of the same question on `queries.perturb_rng(state, s)` copies (the `bench_flips`
seed knob, now defined here and re-exported by the tool, same seeds), run as parallel jobs like the start offsets
(each sample's jobs are prefetched together on the pool) and counted in the budget on consumption (added to the
answer's forks / ticks; a vote may overshoot the granted forks like the robust re-check does). Rules: *robust kill* =
the kill the search found kills in all K samples (each sample: the no-rush baseline for the frozen-defender cap when
the search ran one, the no-reaction fork, every robustness set), else the result is `fragile` (the plan in
`KillResult.fragile` with `robust=False` and the vote in its note: the kill gate's memory keeps it as a failure);
*held* = the plan's final fork (its final set, the offset of its outcome, as the finder built the job) is within the
tolerance in >= K - 1 of K samples and dies in none, each sample with its own baseline allowance (M1) when the report
ran a baseline, else the plan is `unresolved` (the report is not safe, no counter-rush is cleared, the fix search runs
as for any unresolved plan; a hold inferred from a flipped plan flips with it); *fix* = the chosen candidate's threat
forks under the same rule, a failing candidate re-ranked as not held with its worst sample's loss and the next choice
voted in turn. Verdicts that only order or prune keep the reference fork. Deterministic on any worker count (tested
in-process vs 8 workers on the `base` board at K = 5 and on the Park r22 kill board). Not wired to a preset: a
`SearchConfig.rng_samples` field is branch `act-behaviour`'s config split (the coordinator's "pool preset sets 5").
Open: the vote's latency cost in play is the wave's one evaluation, not this branch's.

**Inconsistencies of §1.3** (pinned by `test_queries.py`, behaviour unchanged): (a) `find_kill`'s direct defaults
(`REACTIONS` without `income`, delay 0) vs the player's (`income`, p10 = 72 ticks); (b) `ReactionConfig()` (power
gate off, scarcity 0, eco forks off) vs `from_script(live_policy=True)`; (c) `find_vulnerabilities` defaults to one
start tick, `checkpoint_judge` to the four offsets; (d) `latency.measure` passed `decision.executor.PoolExecutor` as
`SearchPlayer(executor=)`, the checkpoint schedule's batch executor (no `open`), so its thinks ran in-process whatever
`workers` said: **verified and fixed** (`latency.make_player` builds `forkpool.executor_for(workers, gd)` and passes
`fork_executor=`; the earlier latency numbers of this file that cite `decision.latency` were in-process).

**Measured** (`tools/bench_queries.py --workers 0 8 --reps 3`; the default player bound to the B3 boards `base`,
`rhs`, `farms` and the Park r22 board with both players' cash >= 2000, its think group run as the player runs it
with a planted rush event for the event and survive re-checks; wall ms p50 / p95 over boards x reps; forks per kind
identical across worker counts; the §2.2 targets in the last column; no optimisation here: that is branch
`act-fast`):

| Query | 0 workers p50 / p95 ms (n) | 8 workers p50 / p95 ms (n) | target 8 workers (§2.2) |
|---|---|---|---|
| LATTICE | 0.1 / 2.7 (60) | 0.1 / 0.2 (60) | <= 1 / 3 |
| CASH_PROJECTION | 0.0 / 0.1 (36) | 0.0 / 0.1 (36) | <= 0.1 |
| KILL (24 forks / 60 000 ticks) | 292.8 / 428.8 (12) | 63.4 / 91.5 (12) | 150 / 400 |
| KILL_CURVE | - | - | - |
| THREAT (60 forks / 150 000 ticks, 4 offsets) | 742.0 / 774.1 (12) | 316.7 / 341.4 (12) | 300 / 1000 |
| THREAT_EVENT (same budget, planted event) | 734.0 / 805.9 (12) | 228.8 / 283.0 (12) | 40 / 150 |
| SURVIVE | 770.3 / 781.0 (12) | 213.8 / 221.1 (12) | - |
| FIX (14 forks) | 212.7 / 343.1 (18) | 62.2 / 82.9 (18) | - |
| CHECKPOINT (1 checkpoint, 20 forks per prefix) | 1443.2 / 1499.4 (12) | 653.0 / 882.9 (12) | - |
| ANYTIME (2 forks) | 49.1 / 73.2 (12) | 41.6 / 42.8 (12) | - |
| act: anytime step | 51.4 / 81.3 (36) | 42.6 / 46.2 (36) | <= 50 / 100 |
| act: no think | 0.1 / 0.2 (36) | 0.1 / 0.2 (36) | <= 5 / 10 |

Per board (p50 ms, 0 / 8 workers): `base` KILL 274 / 55, THREAT 735 / 319, THREAT_EVENT 731 / 217, SURVIVE 770 / 214,
FIX 209 / 58, CHECKPOINT 1380 / 471; `rhs` 275 / 55, 742 / 280, 734 / 229, 772 / 214, 210 / 44, 1360 / 510; `farms`
296 / 59, 774 / 336, 795 / 271, 778 / 221, 337 / 68, 1490 / 654; `park_r22` KILL 426 / 91, THREAT 83 / 74, THREAT_EVENT
66 / 47, SURVIVE 64 / 51, no FIX (the r22 board holds), CHECKPOINT 1445 / 877. Total wall 84 s, commit `80455c9`
plus this branch (`docs/decision/results/bench_queries.{json,md}`).

Reading: the lattice and the cash projection are already within their targets (the lattice memo of `dec-overhead`
makes the repeat calls 0.1 ms; the first call of a board 2-3 ms). KILL on 8 workers (63 / 92 ms) is inside its target.
THREAT (317 / 341 ms) sits at its p50 target with a p95 far under 1 s; it is 97 % engine ticks (60 forks with the four
start offsets), so the levers are `act-fast`'s and the pool size, not Python. THREAT_EVENT here is the full re-check
question (the planted event plus the opponent's lattice at the same 60-fork budget), 229 ms on 8 workers against the
§2.2 target of 40 / 150 ms that was set from the match's small re-checks (44 / 225 ms): the target applies to the
match's events, whose lattices are mostly known failures; an event re-check that must judge 12 plans at four offsets
cannot fit 150 ms at 8 workers. CHECKPOINT (0.65-0.9 s on 8 workers, every 10 s with `checkpoint_reserve`) is the
dearest query and is off by default. The anytime step (42 ms with 2 forks) fits the 0.1 s decision. "act: no think"
is measured on a repeated observation with every cache warm, so it is the floor of the per-decision Python (the
`dec-overhead` numbers, 1.6-1.9 ms, include the observation / belief work of a moving match). KILL_CURVE did not run
on these boards (with both players' cash raised to 2000 the kill gate always found a plan not known to fail); its
cost is a KILL with `kill_curve_forks` 4 forks.

### Batch forker and positions (2026-10-21, branch `act-batch`)

`docs/ACTION_SPACE_SCOPING_2026-10-19.md` §3 "Batch forker" / §4 `act-batch` / §5 fifth goal;
`docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md` §2 data rates, §4 "Position dataset" and "Pool-level batch forker"
(training stage 0). Stored positions are labelled at pool scale with the same forks, the same `declog.ForkRecord`
schema and the same verdict semantics as play. Three modules:

**Protocol** (`decision/forkpool.py`, `ForkBatch`): a session gains `prefetch_batches(jobs, batch=48, front=False)`
and `results_batched(jobs, batch=48)`. Up to `batch` jobs of one base go to a worker in one `("batch", seq, key,
blob)` message; the worker runs each through `run_job` (the one code path of every fork) and answers `("batch", seq,
[("ok", record, fork_s) | ("fail", kind, message, detail), ...])`; the parent files every record under its job's key,
so `result(job)` reads it exactly as a single job's record (a failing job inside a batch raises `ForkPoolError` when
that job is consumed; the other jobs of the batch answer). Batches are never speculative, never followed up and
queue at the back (or the front, for a unit's later phase); the per-job path of the finders' thinks is untouched
(same messages, same consumption counting, same determinism on any worker count; `tests/decision/test_forkpool.py`
unchanged). What the batch amortises: the base transfer (40-53 KB, 1.5-2 ms each way) and the pipe round trip, once
per 48 forks instead of once per fork; what it does not change: a record is a pure function of (base, job).

**Positions** (`decision/positions.py`): a position is a `PositionRecord(kind="match")` = a recorded match (the
`MatchJob` config and the action stream `pool.run_matches` records with `record_actions=True`) plus a tick; the
records are JSONL (`<set>.positions.jsonl`), the streams a pickle next to them (`<set>.streams.pkl`; the `Action`
dataclasses as they are). `record_streams(jobs, workers)` plays the matches on the match pool; `sample_positions`
(the sampler by round bucket) replays each stream once per `ROUND_STEP` 30 ticks to find every round's first tick,
then draws `per_bucket` decision ticks (multiples of 6) per (stream, round) from a `random.Random(seed, match,
round, k)` draw inside `[start_r, start_{r+1} - step)`, one record per requested side: deterministic for (streams,
buckets, seed), independent of workers; the round a match ended in has positions only when it lasted at least one
step. `replay_to_tick` rebuilds the state: a strict `Rollout` over `new_state(config)`, the stream's actions stamped
*before* the tick submitted (an action stamped at the tick is a decision taken at it: the position is the state
before anyone acts at it), stepped to the tick, exported once (`clone_state(drop_events=True)`); a stream that ended
earlier gives None (the position is skipped and counted). `replay_positions` does it on a spawn pool (the match
pool's worker initialiser), one job per match exporting every wanted tick of it, a window of matches ahead of the
consumer; the pooled states hash-equal the inline ones (tested).

**Forker** (`match/forks.py`, `run_forks(positions, specs, workers=16, batch=48, streams= | states=, out= | sink=)`):
every (position, spec, cash level) is a *unit* that builds the in-match finder's forker and jobs and runs them in
phases on the executor. `KillSpec` (the position's side attacks): per level (`"cash"` = the attacker's cash in the
position, or fixed cash such as 1 000 / 2 000 / 4 000) the lattice's first `max_plans` plans at that cash and a
`KillFinder` on the opponent's field with `attacker_cash` at the level (`find_kill`'s direct defender model:
`REACTIONS` without `income`, delay 0); phase 1 = the no-rush baseline plus every no-reaction fork; phase 2 = the
reaction sets `joint` (every `robust_sets` entry: "all", then the income model without the eco sell when it applies),
`single` (the first available reaction) or `singles` (each), each with the no-reaction fork's leak tick as the Red
Hot Spikes hint, for the plans phase 1 judged a kill (`sets_when="kill"`, the finder's rule) or for all
(`"always"`); the frozen-defender cap applies (a kill whose death comes at or after the baseline's first natural leak
is recorded `unresolved`, `answer.raw_verdict` keeps the fork's verdict). `VulnSpec` (the opponent attacks the side):
`opponent_plans` at the level (their cash in the position or fixed), a `VulnForker` with the opponent's eco stream
and the finder's trigger (RBE gate = `max(min_rbe, gate_frac x smallest plan RBE)`, the power gate when the policy
has it), the catalogue's sets `none` / `joint` (the monotone reactions together) / `single` / `singles`; phase 1 the
no-rush baseline, phase 2 every (plan, set) job with the baseline's M1 allowance (natural leaks before the plan's
horizon ends), as `find_vulnerabilities` builds them, at start offset 0 (`sets_when="broken"` forks the sets only
where the no-reaction fork does not hold). Units are consumed in order; `window` units (default 2 x workers) are
opened ahead, their phase-1 batches at the back of the queue, a later phase at the front, so the workers stay busy
while the consumer waits on the head unit. Output: a `header` (versions: `behaviour_hash` = the `Behaviour.hash`
the in-match finders stamp, `run_forks(behaviour=)`, None = the default behaviour file, whose `plan_prior` also
orders the kill and opponent lattices as the player's does; `compute_hash` = the specs' hash;
`opponent_model_hash`, engine, commit; `behaviour.describe()`; the specs), one `ForkRecord` per fork (`ids.role` "batch", `position_id`
`match:<i>:<round>:p<side>:t<tick>`, `query_id` `batch:<kind>:<level>@<position_id>`; `question` with the plan
fields, `reaction_set` / `set_name`, `level`, `leak_hint` / `allowance`, `end_tick`, the defender model; `answer` with
the fork's fields, `raw_verdict`, `source` "batch"; `KILL_MAP` / `VULN_MAP` complete, so `to_trace()` gives the
finder's legacy row; `versions.base_state_hash` = the position's native hash), then a `summary` (`BatchStats`).
`tools/batch_forks.py record | sample | label | bench` drives it (`--exhaustive`: the kill lattice at the attacker's
cash plus 1 000 / 2 000 / 4 000 with every set for every plan, and the vulnerability lattice with none / joint /
singles).

**Equality** (`tests/decision/test_batch_forks.py`): two positions (meta-vs-meta Park streams recorded inline to
round 14, round bucket 13, player 1) x 4 plans x 2 reaction sets (none, joint) for both lattices: the records
inline == on 3 workers in batches of 5 (36 forks, field by field outside the volatile ones) == the in-match
finders' verdicts on the same positions (`find_kill` with an exhaustive budget: every evaluated plan's no-reaction
verdict, lives taken, leak / death tick and ticks, every reaction-set verdict it forked, its `natural_leak`;
`find_vulnerabilities` with `prune=False`: every trace row at offset 0, the baseline's `lives_lost`); every record
round-trips through `declog.ForkRecord`, its legacy key set equals `KILL_MAP` / `VULN_MAP`, the version stamps are
present. Also: `results_batched` on the pool == in-process `results` (three messages of 3 / 3 / 2 jobs), a
re-prefetch sends nothing, a planted Python tick fails hard inside a batch; the sampler covers every round of two
recorded streams, is deterministic per seed, replays to the tick and the round, round-trips its files, and the
pooled replay hash-equals the inline one.

**Measured** (this machine, 16 cores; the one throughput run of the branch, AGENT_RULES §1; `tools/batch_forks.py
label --positions meta256 --workers 16 --batch 48 --plans 8 --sets none,joint,single --kinds kill,vuln`, summary in
`docs/decision/results/batch_forks_meta256.{json,md}`, commit of this section's branch): 1 000 positions of the
`meta256` set below, 2 000 units, **32 902 forks in 455.8 s = 72.2 forks/s**, load average 9.9 before (other
agents' work) and 5.0 after, 0 positions skipped, verdicts held 27 853 / broken 3 386 / unresolved 748 / kill 711 /
dead 204, 114 MB of bases over 3 000 base sends (57 KB each), first record after 1.6 s. **That run did not meet the
>= 150 forks/s target, and not because of the forks**: the workers were busy 9 % of the time (689 worker-seconds of
fork work in 456 s x 16) and the parent spent 437 s blocked, because the first scheduler advanced only the head unit:
its phase-2 batch (up to 24 jobs on one worker, 0.2-1.2 s) started only when the unit reached the head, so the phase
2s of 2 000 units ran one after another. The per-fork cost inside the workers (`answer.wall_ms`, mean over the run):

| round | forks | mean ms (kill / vuln) | mean ticks | 16-worker capacity at 100 % (forks/s) |
|---|---|---|---|---|
| 5-9 | 6 358 | 7.7-8.5 (7.1-8.7 / 7.7-8.6) | 1 700-2 000 | 1 880-2 090 |
| 10-11 | 2 498 | 9.0-9.5 | 1 840-2 010 | 1 680-1 780 |
| 12-15 | 5 244 | 12.4-15.4 (14.1-16.8 / 11.8-15.0) | 2 170-2 560 | 1 040-1 300 |
| 13 | 1 310 | 14.6 (14.4 / 14.7) | 2 373 | 1 097 |
| 16-23 | 10 968 | 18.9-35.0 (23.9-36.2 / 16.6-34.5) | 2 420-4 320 | 460-850 |
| 24-30 | 7 834 | 30.6-42.4 (42.4-60.3 / 23.4-35.4) | 1 550-2 960 | 380-520 |
| all | 32 902 | 21.0 (29.1 / 18.2) | 2 416 | 763 |

The scheduler was then changed to the event loop described above (phases of many units overlap; `wait_s` of the
pool fell to 0 on the smoke below) and re-validated by the equality tests (36 forks on 3 workers: 0.28 s instead of
0.45 s) and a seconds-long end-to-end smoke of the tool, not by a second 1 000-position run (one such run per
branch): `bench --n 16 --workers 8` (16 Park r13 positions, both lattices, 550 forks) ran **332.7 forks/s on 8
workers** (8.3 worker-seconds of forks in 1.7 s wall including the 0.5 s replay lead-in, i.e. 61 % busy) against
72.2 before the change; the earlier smoke of the first scheduler on 4 workers and 8 positions gave 160 forks/s. The
1 000-position re-measurement on 16 workers (expected 3-5 minutes at the per-round capacities above, the parent's
Python per unit, ~50 ms for 16 forks, being the next bound at ~300 forks/s) is the coordinator's, batched with the
wave's evaluation. **Coordinator rerun on the merged main (2026-10-21, `results/batch_forks_meta256.md` second
section): 33 084 forks on 1 000 regenerated positions in 62.0 s = 533.6 forks/s on 16 workers, workers 92 % busy,
1.30 M simulated ticks/s; the >= 150 forks/s target is met 3.6x and the per-fork cost is now the bound.** Scaling note for the counter-table budget (ALPHAGO §2c): at 21 ms per fork, 16 workers give at
most 2.7 M forks per hour of saturation; the vulnerability lattice's forks are 2/3 of the work at these specs
(24 of 33 forks per position: 8 plans x 3 sets after the baseline, against 1 + 8 + 2 x kills for the kill lattice).

### Position set `meta256` (2026-10-21)

`docs/decision/results/positions/meta256.positions.jsonl` + `meta256.streams.pkl` (not committed: 5.0 MB + 4.6 MB;
regenerated by `tools/batch_forks.py record --set docs/decision/results/positions/meta256 --matches 256 --maps
park,mine,hydro_dam,interchange --rounds 30 --workers 16 --seed 1 --buckets 5-30 --per-bucket 1 --sides 0,1 --n
1000`, deterministic): 256 `meta`-vs-`meta` matches (64 per map, seeds 1-256, `tower_powers` on), recorded on the
match pool in 15.6 s (16.4 matches/s, 158 889 actions; end round min / median / max 14 / 31 / 31), sampled in 7.5 s
to 1 000 positions: 30-44 per round bucket 5-30, both sides, one decision tick per (match, round) drawn by the
seeded sampler, spread evenly over the (match, round, side) list. Every position replayed to its tick (0 skipped) in
the run above; the fork file `meta256.forks.jsonl.gz` (32 902 records, 2.6 MB) is the first stage-0 label set
(ALPHAGO §3 stage 0; its `header.versions` carry the specs' hash, the opponent-model hash, the engine stamp and the
commit).

### Behaviour (2026-10-21, branch `act-behaviour`)

`docs/ACTION_SPACE_SCOPING_2026-10-19.md` §1.3, §2.1, §2.3, §2.4, wave 3; `ALPHAGO_METHODS_SCOPING` §2b (a behaviour
is the option policy's parameter vector). The behaviour of the decision player is **one versioned data object per
match**, `decision/behaviour.py` `Behaviour(name, version, params, fns, lines, hash)`, loaded from
`decision/behaviours/<name>.json` (+ `<name>.npz` weights when present; `hash` = sha256 of the canonical JSON with
`doc` / `note` keys dropped + the float32 weight bytes; `lines` = map -> hash of `decision/plans/<map>.json`, stamped
but not in the hash). `params` is the file's blocks flattened to dotted keys (`plan_prior.speed_w`); `fns` are numpy
float32 `ScoreFn`s per hook (`LinearScoreFn` from `<hook>.w` / `<hook>.b`, each with a `model_hash`). **The default
behaviour `default.json` is today's decisions exactly** (hash `d67d84f9a3677718eea0cbe8299d9dcdb61f5db0be40f42047767eeae0555989`,
pinned by `tests/decision/test_behaviour.py`): every existing test, the `actions_digests.json` headless matches and the
`act-log` replay fixtures are unchanged under it. Set `SearchConfig.behaviour` (`search:default,behaviour=test_alt`)
to play another file; `SearchPlayer.behaviour` is the object, `behaviour.hooks` (`CheapPrior`) the nine hooks.

**Where today's sources went.** The behaviour-class fields of `SearchConfig` (`kill_save_payouts`,
`kill_curve_plans`, `kill_pending_reserve`, `kill_order_s`, `fix_candidates` / `fix_plan_discount` /
`fix_max_plan_steps` / `fix_cash_payouts` / `fix_lead_ticks`, `defence_order_s`, `counter_rush*`,
`early_defence_round`, `kill_defender_delay_q`, `react_gate_frac` / `react_min_rbe` / `react_window_s` /
`react_on_leak` / `react_kinds` / `react_default` / `react_trigger` / `react_eco_lookback_s`, `leak_tolerance_lives`) are
**pass-through aliases** (`behaviour.ALIASES`): `behaviour_for(scfg)` loads the file and overlays every alias field
whose value differs from the dataclass default plus the `b:<param>=<value>` overrides of `preset()`, so
`preset("default,kill_save_payouts=0")`, `--ablate kill_save_payouts=0` and `preset("default,b:plan_prior.speed_w=0.5")`
all produce a derived behaviour (new hash, name `default+spend.kill_save_payouts=0`); `apply_behaviour` writes the
values back into the fields, so every `cfg.<field>` read in the player sees the behaviour (the three fields whose
default is None, `early_defence_round` / `counter_rush_race_margin_ticks` / `leak_tolerance_lives`, stay None and are
resolved from the behaviour where they are read, `_spend_policy` / `_tolerance`, so a default player's `scfg` equals
its preset and the compute hash is untouched). `config.py`'s docstring now
splits compute (budgets, periods, caps, executor, `rng_samples`) from behaviour. The four policy blocks of
`bounds.json` (`leak_tolerance`, `spend_policy`, `power_policy`, `lattice_policy`) moved into the behaviour file;
`bounds.json` (version 3) keeps the opponent model only (`presets`, `fit`, `default_preset`) and `bounds.load_bounds()`
still serves the four keys from the default behaviour (`tolerance_table`, the planner's judge, `power_policy()` with no
argument, `test_lattice_coverage` read as before). The literals of §1.3 became params with their current values:
`plan_prior.speed_w` 0.25 / `boost_mult` 1.15 (`rushes._score`), the reaction prices `reaction_price.power` 10 + rank
(`power_rank` 0 / 1 / 2) + `power_policy.power_scarcity_price` 35, `target` 1, `ability` 2, `sell_buy` 50 + 1 x sells,
`buy` 20 + cost / 100 + 10 x sells, `target_modes` "Strong,First" (now `ReactionConfig.price_*` fields, the dataclass
defaults = main, a behaviour's through `power_policy(behaviour)` -> `from_script(live_policy=True, behaviour=)`),
`lattice_policy.cheap_kills` 4, `hold_value.*` (the rung order as numbers), `fix_rank.kind` "cost", `eco_choice.*`
(null = the line's `EcoPolicy`: meta's throughput / 0.035 / 5), `spot_rank.book` "book", `line_proposal.ops`
(`OPS_SMALL`), `arbiter.kind` "priority". Also landed here: `SearchConfig.rng_samples` (compute; the `pool` preset
sets 5, the coordinator's decision under "Verdict flip rate"), `SearchPlayer.rng_samples` is set from it.

**Hooks** (default = today's rule, so the default changes no decision):

| Hook | Read by | Default (`CheapPrior`) | A behaviour changes it through |
|---|---|---|---|
| `plan_prior` | `rushes.Lattice(prior=)`: every lattice of the player (`_query("LATTICE")` injects `behaviour.plan_prior`; the kill gate's two horizons, kill / curve thinks, the threat think's `opponent_plans(prior=)`, the anytime loop's lists, `warm_up`); the lattice memo keys on it | `PlanPrior(0.25, 1.15)` = `_score` of main | `plan_prior.speed_w` / `boost_mult`, or `plan_prior.w` / `.b` weights over `plan_features` (RBE/$, speed, sqrt RBE, boosted, cost/1000, sends, camo, regrow); `order_plans`' coverage floor (level, tag sets, compositions) stays above it |
| `threat_prior` | `player._vc_threat_lattice` (anytime loop) | `verdicts.order_threats` (p_rush, then cost) | `threat_prior.kind` "cheapest", or `threat_prior.w` over `threat_features` |
| `reaction_price` | `reactions.reaction_catalogue` through `ReactionConfig.price_*` | the literals of main | `reaction_price.*`; `target_modes` |
| `fix_rank` | `player._defence_candidates` (before the `fix_candidates` cut and the fix search) | (cost, label) | `fix_rank.kind` "plan_first" |
| `eco_choice` | `scripted._eco_sends` and `actions.eco_options` (`behaviour.rank_eco_options`, `eco_sends_limit`) | the line's `EcoPolicy` (throughput / list) | `eco_choice.choice` "cheapest" / "income" / "list" / "throughput", `min_eco_per_dollar`, `max_sends_per_decision`, or `eco_choice.w` over `eco_features` |
| `hold_value` | declared; `PriorityArbiter` *is* this order and reads nothing else (a later arbiter reads it) | the rung numbers | `hold_value.*` |
| `power_value` | `reactions.power_price` (the catalogue's power price) | `price_power` + rank + scarcity | the same params; keep-last / reserve stay gates |
| `spot_rank` | `scripted._choose_spot`: the legal candidates (explicit position, book spot) in today's order, then the hook; `spot_rank.book` chooses the book file (`book.json` / `book_sim.json`), `spot_rank.targeting` sets the pick's targeting mode once the tower stands (`_book_targeting_pending`, one `SetTargeting`, no cash; `maps_ai.book.assign_targeting`) | the first candidate; the packaged book; no targeting | `spot_rank.book` "simscore", `spot_rank.targeting` true: `book_sim.json`'s placements and targeting modes reach play (FEATURE_QUEUE §5, plan G2 / D10) |
| `line_proposal` | nobody yet (offline: `planner.mutate`'s ops) | `OPS_SMALL` | `line_proposal.ops` (the planner search is not wired on this branch) |
| `arbitrate` | `SearchPlayer.arbiter = behaviour.arbiter()` | `actions.ARBITERS["priority"]` | `arbiter.kind` (no other arbiter exists yet) |

**Stamps.** `Query.run(..., behaviour=)` writes `Behaviour.hash` into every `ForkRecord.versions.behaviour_hash`;
`declog.versions(scfg, priors, behaviour)` / `DecisionLogger(behaviour=)` stamp it in the decision log header and every
record (the placeholder hash of the `SearchConfig` fields stays for a bare config with no behaviour). The replay
fixtures compare per-record versions dropped and the header on match + position only, so the stamp change leaves them
byte-equal (`test_declog.py` unchanged).

**Determinism (§2.3).** The file is read once per path, no `random` / `time` / `hash()` in `behaviour.py`
(`test_no_nondeterministic_imports` asserts it is scanned), float32 numpy only; the hash, the prices, the eco ranking
and the prior scores are equal in a second process (`test_same_hash_and_hooks_in_a_second_process`).

**Exact / learnable (§2.4).** A behaviour reorders what a finder tries, reprices what the arbiter prefers, chooses eco
and placement; it cannot create an ungated action, skip a think, lower a budget or touch a verdict rule; the lattice
stays complete up to `max_plans` under any prior. `load_behaviour` refuses a file whose leak tolerance from round 22
is not 0 (the one hard cap of §2.4 inside the behaviour's own file). **Tested with a second behaviour**
(`behaviours/test_alt.json` + `.npz`: a linear plan prior, cheapest-first threats, other prices, cheapest eco, plan
prefixes first, `book_sim.json` spots with targeting): on the Park r22 kill board the plan list and the fork order
change and the kill verdict does not; on the B3 `base` board with a complete threat report every plan's verdict and
the safe flag are equal under both orders; the reaction catalogue has the same keys with other prices; the planted
round-18 BFB threat of `test_spend.py` holds the same fix money and buys the same fix at the same tick; the chipper's
spot moves from the book's to the simulated pick and its targeting mode is set once the tower stands. Not measured in
matches (AGENT_RULES §1). `Decider.behaviour` (branch `act-live`, below) is this object: `Decider(...)` resolves None
to `behaviour_for(compute)` and a name to that file, builds the player with it, and its `hashes["behaviour_hash"]`
is `Behaviour.hash`.

### One Decider for harness and live (2026-10-21, branch `act-live`; `docs/ACTION_SPACE_SCOPING_2026-10-19.md` §4 row `act-live`, §5 goal 6)

The decision player had two construction paths: `eval.players.build_inner` (`SearchPlayer(preset(...), gd=gd)`, the
executor from `SearchConfig.fork_workers` at `reset`) and `live.loop.make_search_player` (its own `ForkPool` behind
`DeadlineForks`), with nothing that said the two played the same player or stamped the same ids. `decision/decider.py`
is now the one description of a decision player, immutable for a match, and the only way either path builds one:

```
Decider(behaviour, compute, opponent_model, executor, log_sink)
  behaviour       what decides: act-behaviour's versioned object (opaque here: anything with .hash, None allowed)
  compute         SearchConfig (preset string + overrides: Decider.from_preset("default,kill_finder_forks=8"))
  opponent_model  OpponentModel(cash_bound = a bounds.json preset name | None = compute's, priors = OpponentPriors)
  executor        Executor(workers=None | 0 | N, pool=object, shared=True, lookahead): the player's default at reset
                  (harness), in process, the shared pool, an owned ForkPool (live) or an executor object as is
  log_sink        declog.LogSink (None = no log)
  .hashes         behaviour_hash (the behaviour's .hash, else declog.behaviour_hash), compute_hash,
                  opponent_model_hash (as declog.versions computes them), decider_hash (sha over the three)
  .build(gd, fork_executor=, log_sink=, match_id=, seed=, position=, sample_every=) -> SearchPlayer
```

`build` sets `player.decider`, `player.priors`, `player.behaviour` (when given) and `player.log_versions` = the
hashes; `SearchPlayer.reset` merges `log_versions` into the `DecisionLogger`'s versions before the header, so every
record of the log (header, decisions, forks) carries `decider_hash` and the real behaviour hash once `act-behaviour`
lands (today it equals the placeholder). The two call sites:

* **harness**: `build_inner(kind="search")` = `Decider.from_preset(preset).build(gd)`: the executor stays the player's
  own (`SearchConfig.fork_workers` resolved at `reset`, so a player built in a match worker creates no pool before it
  plays), the `Recorder` still opens the per-game `FileSink` at `reset` (`EvalConfig.log_dir`);
* **live**: `make_search_player(gd, index, info, preset_name, workers, clock, overrides, pool, decider=, log_sink=,
  match_id=, seed=)` = `Decider.from_preset(..., workers=workers, pool=pool, shared=False)` (an owned `ForkPool` or
  `InProcessExecutor`, closed by `run_trace` with the wrapper), `executor.resolve(..., lazy=False)` behind
  `DeadlineForks(clock)`, `decider.build(gd, fork_executor=forks, ...)`, then `LivePlayer`. `run_trace(...,
  decision_log=PATH)` (`--decision-log`) gives the live player a `FileSink`; `LiveLoop.summary()["decider"]` is
  `Decider.describe()` (preset, cash preset, executor, hashes).

**The live log joins the latency log.** Every `LatencyLog` row carries `decision_id` = `t<tick>` of the decision's
Observation (the `DecisionRecord.ids.decision_id` the player writes for that act, the same id the harness writes for
the same frame) and `decision_logged` (a record was written for this act; null without a sink). The record's own
`latency` group stays `act_wall_ms` only: the live times (frame age, issue delay, send-to-action) live in the latency
row, keyed by the id, so the record is the same object on both paths.

**`warm_up` before the clock.** `LiveLoop.run(warm_up=True)` calls `LivePlayer.warm_up(obs, fork)` before `t_start`
and before the first frame: an Observation of the importer's current state and a fork base (`loop.fork_base`:
`Importer.fork()` as a plain match, spectator / sandbox / local_slot cleared) as the match view's state, then `SearchPlayer.warm_up` (exact caches only: spot planner
coverage, the first build steps' spots, `rushes.warm_caches`, our lattice; no think, no fork, no order). `warm_up_ms`
/ `warm_up_error` are in the summary; a failure never stops the loop. This closes the "warm-up think before the
match clock starts" item of `docs/io/LIVE_MEMORY.md` §10.1.

**Two fixes on the way** (both in `player.py`, constructor path only): (1) `ScriptedPlayer._note` appends to
`self.log`, which `act-log` rebound to the decision log (or None) on `SearchPlayer`, so every `_note` of the decision
player (the `search failed` / `checkpoints failed` / `warm_up` handlers) raised `TypeError` since that merge;
`SearchPlayer._note` now appends to `player.notes`. (2) `act` logged the tuple `_act` returned, which on the live path
leaves out the reactions already handed over through `early_submit`: a live decision whose only actions were
reactions wrote no `DecisionRecord` (the harness wrote one) and `choices.emitted` lacked them; `act` now logs every
action of the decision (`_act_out`). The harness path is unchanged by both (the fixtures replay byte-equal).

**Test** (`tests/live/test_decider.py`): the synthetic trace of `test_loop.py` (park, round 8, 540 ticks, two
opponent sends) is played through the loop in the "as fast as possible" mode (in-process forks, `MemorySink`) and
through the harness path (`eval.players.player` -> `Recorder(build_inner(spec))` with a `log_dir`, bound to a view
whose state is the importer's fork, `act` at the loop's own decision ticks with the loop's `since`, `urgent` on its
event decisions). Result: 93 loop decisions replayed, 92 decision records and 21 fork records, `diff_records` empty
and every record equal after `strip_volatile`; every latency row's `decision_id` is `t<tick>`, the rows flagged
`decision_logged` are exactly the records' ids; `warm_up` ran once, before `t_start`, before any frame, on a bound
fork; both players' `decider.hashes` equal, `decider_hash` in the header and in every record of both logs; the
harness player resolves its executor at `reset` as before, the live one has `InProcessExecutor` behind
`DeadlineForks`. `tests/live/test_loop.py` (determinism of `DryRunActuator.sequence`, in-process vs 2 workers) is
unchanged and passes with the warm-up in the loop. Open: the harness driver of the test replays the loop's decision
schedule (periodic and event ticks) rather than the match runner's fixed cadence, because the runner has no event
dispatch; a `ReplayFeed`-driven headless match does not exist yet. `act-eval` adds the behaviour to the bot spec and
the hashes to the summaries (next section).

### Asynchronous thinks (2026-10-21, branch `live-async`; `docs/live/G3_PLAN_2026-10-21.md` §3.1)

**Why.** Inline, a think runs inside `act` on the decider thread: while it runs (60-340 ms on 8 workers, seconds late
in a match) no decision happens, and the live loop's 100 ms deadline cuts almost every periodic think on 2 workers
(`docs/io/LIVE_MEMORY.md` §10.3). The harness already models think latency (a think launched at tick t on the belief
of tick t applies at `t + latency_ticks`, an event think at `t + rush_latency_ticks`, an anytime re-validation at
`t + tick_latency_ticks`: `_Due.ready`, `_apply_due`); the deferred mode makes the player run that model literally.

**The mode.** `SearchConfig.think_mode` (a compute field: it enters `compute_hash`, not `declog.BEHAVIOUR_FIELDS`):

* `"inline"` (default; harness, tests, training until G3 plan §7 Q4 is decided): every think's three stages run back
  to back in the launching act, so every append happens in the order it did before this branch. Byte-equal to main:
  the decision fixtures replay byte-equal, `actions_digests.json` and every decision / conformance digest unchanged;
* `"deferred"`: a think is prepped in the launching act, its run stage goes to the player's `think_runner`, and
  **all** of its side effects happen at the first act with `tick >= ready_tick` at which its result is available. In
  the harness (`thinks.InlineRunner(deferred=True)`, the run at submit) that is exactly the ready act; live
  (`live.thinker.ThreadRunner`, a `LiveLoop-think` thread) it is the first act after the result arrived; in the
  lockstep replay (`--fast`) the runner blocks until every think due by the act's tick has finished, so the harness and
  the live loop give the same records (`tests/live/test_decider.py::test_deferred_loop_equals_deferred_harness`).

The departure from inline is exactly "a think's side effects move from its launch act to its ready act". It is a
compute change; the coordinator measures it once (G3 plan §6.2 step 5, §7 Q4), it is never silently the default.

**Stages** (`decision/thinks.py`; X = threat | event | survive | kill | counter | curve | loop):

| Stage | Thread | Reads | Must not |
|---|---|---|---|
| `SearchPlayer._prep_X` (`_prep_threat`, `_prep_kill`, `_prep_curve`, `_prep_loop`) -> `(ThinkTicket, ThinkInput)` | decider, inside `act` | anything: player state, the Observation, the belief, the LATTICE / CASH_PROJECTION queries, the defence candidates, the cycle's grants, `_trigger_args`, the tolerance, the ready tick | fork |
| `thinks.run_X(inp, stop, ctx) -> ThinkOutput` (`run_threat`, `run_kill`, `run_curve`, `run_loop`) | think thread (deferred) / inline | only `inp` and `ctx` (`ThinkContext`: game data, behaviour, fork executor, `rng_samples`) | read or write the player |
| `SearchPlayer._finish_X(obs, inp, out, timing)` | decider, inside `act` | anything | fork |

`ThinkInput` (frozen) holds the run's inputs (`params` of the main query, the granted `Budget`, `extra`: the FIX /
RACE / early-defence inputs) and `fin` (what only the finish needs: the event record, the counter-rush object, the gate,
the base state hash). `ThinkOutput` holds the answer, the light query notes (appended to `SearchPlayer.queries` at
finish), the cycle spends in consumption order and the executor stats delta of the run (`pool`, live reporting). The
light-note sink of `_query` is the run's (`_query(..., stop=, note_sink=)`; the run stages call
`thinks.run_query`, the same wrapper without the player).

**Reads moved to prep** (the audit of `_vuln_think`, `_kill_step`, `_kill_finder_think`, `_kill_curve_step`,
`_race_deaths`, `_verdict_step`; every one now read on the decider before the run):

* the early defence rule (`_early_defence`, now `thinks.early_defence`): `self.model` -> the opponent estimate
  `_opp_estimate` (cash, income) and a tuple snapshot of the belief's payout schedule (`OpponentBelief.payouts`; the
  run counts `payouts_between` with the same bisect as `_payouts_between`), `_spend_policy("early_defence_round")`;
* the THREAT / THREAT_EVENT / SURVIVE / FIX / RACE queries' `policy=self.reactions` -> a *think copy* of the policy
  taken at prep: `ReactionPolicy.fork_copy()` plus copies of the live policy's `stream` and `seen` (a bare fork copy
  empties both, and `vulnfinder.eco_stream` reads the eco stream from the policy the finder is given: without them the
  eco forks would be dropped). The finders fork further copies of it (`fork_copy` of the think copy), which fork
  identically: the decision fixtures replay byte-equal with the copy in inline mode;
* the event re-check's allowance `self._last_baseline_lost` (the run writes it into the event report's
  `baseline_lost` right after the THREAT_EVENT query, before the FIX search reads the report, as before);
* the counter-rush race (`_race_deaths`, now `thinks.race_deaths`): `self._counter["res"]` (the pending kill),
  `_spend_policy("counter_rush_race_margin_ticks")`, the race condition (`counter_rush_race`, the counter-rush belongs
  to this event, not `race_done`); `_race_kill_tick` is a module function (`thinks.race_kill_tick`);
* `_vuln_think`: the event record the finish appends to (`_event_rec`, else the counter-rush's `rec`), our lives (the
  `lives_left` default), the counter-rush object (`race_done` is written on it at finish), the cash regime;
* `_kill_finder_think`: `self._event_rec` (prep reads whether this is the event's think and the opponent's cash in
  the belief; finish writes `opp_cash_kill`, `kill_think_tick`, `kill_wall_ms`, ...), `_defender_model(obs)`,
  `live_regime(self.model)` (the defender's cash regime of the records);
* `_kill_curve_step`: `live_regime(self.model)`, the first lattice's payout ticks (`first.pays`, the hold's ready
  tick), the hold signature `_kill_pending_sig(obs)`, `_defender_model(obs)`;
* `_verdict_step`: invalidation, `LoopState`, the two lattices, `select_tasks`, `_fork_params` (a fork copy of the
  policy) and the signatures. `VerdictCache.run_tasks` reads from the cache only `gd`, `latency` and, inside `put`,
  the entry a new verdict replaces; so the deferred run takes `verdicts.StagingCache(vc)` (no entries: the snapshot is
  empty), which buffers every `put` and counts its own statistics, and the finish replays the puts on the cache as it
  stands then (`VerdictCache.apply_staged`). The anytime loop therefore runs deferred (no `ValueError` needed);
* the decision cycle's grants (below) and the decision log's `base_state_hash` (taken at prep, written with the fork
  rows at finish).

**Writes moved to finish**, in the order they had: the light query notes; `_last_baseline_lost` / `_last_baseline`;
the cycle spends (inline); the verdict-cache seeds; the early-rule log (`spend_stats`, `orders`); the plan-step
preference; the race re-forks' trace rows, `race_done`, the race statistics; the trace rows (`_trace_append`: the
in-memory traces and the fork records); `_threat_safe`; the `ThinkRecord`; the event record's `vuln` row / `kill_*`
fields; the `_Due`; the kill gate's record, `kill_gate_stats["found"]`, `_kill_hot`, `_kill_regime`, `_kill_sig`;
the kill curve's statistics, levels, trace rows, `ThinkRecord`, save-for-kill hold and `kill_curve` row; the anytime
loop's staged verdicts, its kill-gate record of `last_kills`, `vc.last`. The launch counters of the kill gate
(`due`, `ran`, `ran_event`, `skipped`, `ran_sell`) stay where the launch decision is taken (prep: they count launches).

**Player wiring.** `SearchPlayer.think_runner` (None -> `InlineRunner(deferred=think_mode == "deferred")` at
`reset`; `Decider.build(..., think_runner=)` sets it; the live loop installs a `ThreadRunner`). In deferred mode:

* `_think` preps and submits (`_launch`); `_threat_busy` / `_kill_busy` are set at submit and cleared at apply or
  cancel, as before;
* every searching act starts with `_collect(obs)`, before `_apply_due(obs, skip="kill")`: each `(ticket, out,
  timing)` of `think_runner.ready(obs.tick)` goes to its finish (which appends the `_Due` with `ready =
  ticket.ready_tick`), so `_apply_due` applies it in the same act;
* a rush event cancels the queued / running / finished-not-applied tickets of the superseded finders before its own
  thinks are submitted (priority 0): `threat` and `event` (defence), `kill`, `counter`, `curve` (attack), `loop`
  (the plan's `{"threat", "kill", "curve", "loop"}` plus the earlier event thinks of the same finder, which the inline
  event branch drops from `_due` too). A cancelled think applies nothing (inline it had already recorded its traces
  at launch: documented departure);
* `late_ticks` = the finish act's tick - the first act at or after `ready_tick` (0 when the result was there at that
  act; in the harness always 0, also when an event decision moved the 6-tick grid so that `ready_tick` itself is not
  an act tick);
* a run that raised: a `ForkPoolError` is re-raised at collection (as inline); any other error is noted (`search
  failed`, `search_error` order) and the think's busy flag cleared;
* `checkpoint_reserve=True` with `deferred` raises `ValueError` at construction (the CHECKPOINT query would fork on
  the decider thread; the `planner` preset is not the live preset; follow-up item, not G3);
* `CycleBudget` (documented departure for capped configs): deferred, a think's grant (and the threat think's FIX grant)
  is computed at prep in `think_order` and *reserved* on the cycle there (the cycle's spent list holds the grants, not
  the consumption); with the default `fork_cycle_forks = 0` this changes nothing. Inline, the FIX grant is taken from
  the cycle as it stood at prep plus the threat spend (`thinks._cycle_after`), i.e. exactly as before;
* the verdict-cache seeds of a deferred think (`_seed_kill` / `_seed_threat` at finish) carry the launch tick and the
  apply act's signatures (the invalidation runs against the current signature first, as inline);
* debug guard: `SearchPlayer._decider_forks_forbidden` (tests) makes any fork opened on the thread inside `act`
  raise (`player._ForkGuard` around the executor of every query).

**Records.** Inline records are unchanged. Deferred: `DecisionRecord.thinks[i]` (a finished think, in the record of
its finish act; `tick` = its launch tick) gains `query_id` (the ticket's), `launch_tick`, `ready_tick`, `finish_tick`,
`late_ticks`, `cancelled` (False), `run_ms`, `wait_ms`, `applies_at` (= the ready tick); a cancelled think appears once,
in the record of the cancelling act, as `{kind, role, query_id, tick, launch_tick, ready_tick, finish_tick: null,
cancelled: true}`; the act that launched thinks carries `thinks_launched: [query_id, ...]` (and is logged for it);
`ForkRecord.ids.decision_id` is the launch decision's id (`t<launch tick>`: the fork rows still join the decision that
asked). `declog.VOLATILE` gains `run_ms`, `wait_ms`.

**Tests.** `tests/decision/test_thinks.py`: the deferred harness is deterministic (the B3 `base` board on 0 and 2
workers, a park round-8 headless match twice on 0 and once on 2 workers: equal records); every applied `_Due` of a
deferred harness run applies at its ready tick and every think finishes on time; the run stages touch no player state
(after prep every mutable player attribute is replaced by an object that raises; no input references one; the same
output); the config validation and the runner protocol. `tests/live/test_async.py` and
`tests/live/test_decider.py::test_deferred_loop_equals_deferred_harness`: see `docs/io/LIVE_MEMORY.md` §10.4.

### Harness, registry and analysis table (2026-10-21, branch `act-eval`; `docs/ACTION_SPACE_SCOPING_2026-10-19.md` §4 row `act-eval`, §5 goal 6; `docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md` §4 "Champion registry"; `docs/backlog/FEATURE_QUEUE.md` §3)

The behaviour of `act-behaviour` was selectable only through `preset("default,behaviour=<name>")`; the harness
summaries carried the commit and nothing that said which behaviour, compute config or opponent model played; nothing
named a champion; and the FEATURE_QUEUE §3 analysis table had no data source. Four additions, no decision changed
(the `tests/decision` suites, `fixtures/actions_digests.json` and the declog replay fixtures are unchanged):

**Bot spec.** `search[:<preset>][@<behaviour>]`: the text after the last `@` is the behaviour file
(`decision/behaviours/<name>.json` or a path); `parse_spec` rewrites it into the preset string
(`search:anytime@test_alt` -> preset `anytime,behaviour=test_alt`, so `build_inner` and the `Decider` are untouched)
and refuses an unknown name at parse time, not in a match worker. Overrides go before the `@`
(`search:default,kill_finder_forks=8@test_alt`). `EvalConfig.behaviour` / `tools/evaluate.py --behaviour`,
`diagnose_game.py --behaviour`, `diagnose_batch.py --behaviour` set it for a bot spec without its own `@`
(`EvalConfig.bot_spec` is what is played; a spec with a different `@` and `--behaviour` together is an error).
`tools/evaluate.py --log-dir` exposes `EvalConfig.log_dir`.

**Ablation of a behaviour parameter.** `--ablate "b:spend.kill_save_payouts=0"` goes through `variant_spec` like a
`SearchConfig` field: the variant spec is `search:<preset>,b:<param>=<v>[@behaviour]`, every game is played by the
bot and the variant on identical draws and the SPRT decides on the pairs, exactly as before. An alias field name
after `b:` (`b:kill_save_payouts=0`) resolves to its dotted parameter (`behaviour.ALIASES`); unknown parameters and
unknown behaviours are refused before the first game. The `b:` form and the alias form (`kill_save_payouts=0`) give
the same behaviour hash (both overlay the same parameter on the default behaviour; `test_evaluate.py`).

**Version stamps.** `harness.versions_of(cfg)` is the summary's `versions` block: `bot` = `stamp_spec(bot_spec)`
(`spec`, `preset`, `behaviour` name and version, `behaviour_hash`, `compute_hash`, `opponent_model_hash`,
`decider_hash`, `champion_id`: `Decider.from_preset(...).hashes`), `opponent` (the same for a `search` opponent;
`{spec, kind}` for any other single spec; null for `exploiters`), `engine` (`declog.engine_stamp()`: the C++ build
stamp + the `semantics-v1` commit), `engine_hash` (sha16 of it) and `code_commit`. Every game record carries
`versions` = the five hashes of the bot *as it played that game*: the jittered reaction delay is written into the
preset (`react_stamp_ticks`) and is a compute field, so the record's `compute_hash` equals the one in that game's
decision log while `behaviour_hash` / `champion_id` are the summary's; `decision_log` names the log file when
`log_dir` is set. The markdown summary prints one `Versions:` line (behaviour, champion, compute, opponent model,
decider, engine, commit); ablation variants have their own block (`default+spend.kill_save_payouts=0`, champion
null).

**Champion registry** (`decision/champions.py`, `decision/champions.json`). One entry per behaviour the bot has
played as a champion: `id`, `date`, `commit`, `note`, `behaviour` (name, version, hash), `weights` (hook -> model
hash; `{}` without a weights file), `compute_preset`, `bounds` (`default_preset`, sha16 per preset of `bounds.json`,
sha16 of `fit`: the opponent cash model), `plans` (map -> sha16 of `decision/plans/<map>.json`), `counter_table`
(null until one exists). Champion 0 = the default behaviour of main `e3d526a` (hash `d67d84f9…5989`, the decisions of
main `bf0ade2` before the `act-*` refactor; bounds presets `worst_case` / `lenient` / `exact_now`, plans `park` /
`the_rift`). API: `register(path, behaviour=, note=, commit=)` (next id; a registration equal in behaviour hash +
bounds + plans + counter table to an existing entry is refused), `lookup(id | hash prefix)`, `current()` (the entry
whose data is exactly what this checkout plays with the default behaviour: None when the behaviour file, a bounds
preset or a plan changed since the last registration), `champion_of(behaviour)` (hash + line hashes -> id or None).
`Decider.hashes` gained `champion_id` = `champion_of(behaviour)`, so every decision / fork record and every summary
says which champion played (null for an overlaid, ablated or unregistered behaviour). CLI:
`python -m bloonsim.decision.champions show | current | stamp | register --note ... [--behaviour B] [--commit C]`.

**Analysis table** (`tools/analysis_table.py`; FEATURE_QUEUE §3). Reads a `DecisionRecord` JSONL (a harness log of
`--log-dir` or a live log of `run_trace --decision-log`) and renders one row per decision from what the bot computed,
no simulation: `t` (s), `r` (round), **kill head** (the kill order / pending kill / counter-rush, the latest kill
think's answer with the tick it came from and its age), **threat head** (threat status, armed set, responding,
danger window, the latest threat / event / survive think with its age), **cash estimate** (the opponent's cash
interval, income, regime and source from the belief, or the visible cash; our cash, income, lives, pending cost),
**line step** (what was bought: line steps, fixes, eco sends, reactions; time to the next round), **powers** (uses
left per power with the cooldown: `TB3(15s) BB3 RHS3`), **decision and why** (bought, eco held and for what, the
holds with amounts and deadlines, the threat status), **kill curve** (the save-for-kill hold; per payout level the
plans judged and the first robust kill, from the curve think), **fix need** (the fix, its cost, deadline, held /
buying, the failing plans). Formats `md` (default), `text`, `json`; `--from-tick / --to-tick / --last / --every /
--width / --out`. The heads carry the latest think of their role forward, stamped with its tick, so stale analysis
is visible (the §3 "timestamps" requirement). Rendered over every fixture log in `test_evaluate.py`. The live
overlay / simulator UI that would show it refreshed is still open (§3's display part); the data source is this.

**Behaviour comparison without matches** (`tools/replay_decisions.py --compare-behaviours A B --positions ...`).
Every position (`b3:<board>[:preset[:seconds]]`, `spend:<case>`) is played with behaviour A and with B (the player
is built with `SearchConfig.behaviour = <name>`; the position record names the behaviour and its hash) and the two
plays are compared per decision: the arbiter's **candidate list** (kind, key, rank, open; from
`SearchPlayer.spend_records`, since `DecisionRecord.candidates` is still empty in the log, see open items), the
**choices** (emitted actions, holds, eco held), the status (threat status, armed set, need, kill hold / order /
pending, counter), the think answers and the orders; per query the **fork order** (the plans judged, in order) and
the **verdicts** of the plans both behaviours judged. The verdicts before the plays diverge (`diverged_at`: the
first decision whose emitted actions or holds differ) must not move: a behaviour reorders and reprices, it does not
change a verdict; after the divergence the plays are on different boards and their verdict diffs are listed apart
(`verdicts_after_divergence`); a plan pruned (inferred) by one order and forked by the other is an order effect,
not a verdict diff. `--record POSITION --behaviour B` records one play. Measured with `test_alt` against `default`:
`spend:fixhold` + `spend:dropped` -> 5 candidate diffs (the eco candidate: `eco:RedGroup1` for test_alt's
cheapest-first eco choice vs `eco:PinkGroup1`), 1 choice diff (since `act-candidates` the emitted row names the
`MacroAction`: on `spend:dropped`'s last decision, t270, the fix is dropped and the eco send goes out, Pink vs Red;
before, both rows read `SendBloons` and the diff was invisible), 0 status / verdict diffs, 0.4 s; `default` vs `default` -> 0 diffs everywhere; `b3:base` (8 s of play after the bench rush's
first spawn, in process) -> 79 vs 104 decisions, diverged at t11550 (test_alt's `fix_rank` plan-first order buys the
line prefix `fix:plan:0+1` where default buys `up:Bloonc#2.1->21`), 114 candidate diffs, 10 choice diffs, 11
fork-order diffs, **0 verdict diffs before the divergence**, 3 after it (different boards), 30 s.
`tests/decision/test_evaluate.py` pins the spend positions (the B3 play is the report's number, not a test).

**Tests** (`tests/decision/test_evaluate.py`, 4 new + 1 extended): spec parsing and `b:` variant specs (incl. the
alias form = the `b:` form hash); stamps and the registry round trip in a scratch file; the analysis table renders
every fixture decision (row count = decision count, the §3 cells on the fixhold and B3 logs, the CLI); the behaviour
comparison counts above; the planted 2-game ablation (`search:off` vs `easy`, rounds 6) now with a `b:` variant
pairing identically, the summary and every record stamped, `search:off@test_alt` and `--behaviour test_alt` giving
the same games and stamps.

**Open.** ~~`DecisionRecord.candidates` is `[]` in the log~~ (done in `act-candidates`: the record carries the
arbiter's candidates, gated choices and holds; `--compare-behaviours` reads the candidate list from the records and
falls back to `spend_records` only for a log recorded before that; the five fixtures re-recorded, see "Decision and
fork logs"). Opponents other than `search`
specs are stamped by spec only (a `br` opponent's own `SearchConfig` is built inside the player). The §3 table is a
file renderer; the corner overlay and the live refresh are the live-UI owner's.

## 2. Modules

| Module | Role |
|---|---|
| `config.py` | `SearchConfig`: work budgets (forks, horizons), margins, periods; presets and `"name,key=value"` overrides |
| `opponent.py` | `OpponentModel` (legacy, `SearchConfig.belief="ledger"`): point estimate from observable facts; sends from `Observation.own_field_sends` (plain price) |
| `belief.py` | `OpponentBelief` (default): cash / income intervals, banks, farms, powers with a ready window, view latency, from the Observation only (§"Belief and checkpoints"); `build_belief`: clone of the true state with every hidden item replaced (opponent cash/income -> upper bounds, bank balances zeroed, lives -> last observed value, power trackers -> from the activations seen; of the sends against us only the visible spawning wave is kept) |
| `sendinfer.py` | `SendInference`: the sends the opponent bought, inferred from the bloons appearing on our track (natural schedule removed): candidates, price / eco range, purchase window |
| `checkpoints.py` | `reserve_schedule(belief, bot_plan)` -> `Checkpoint`s (round, opponent bound, strongest rushes, held / steps needed / reserve / deadline), `reserve_at` = R(t); `judge=` takes the vulnerability finder's verdict |
| `reactions.py` | The reaction catalogue (what we can execute now) and `ReactionPolicy`, the one reaction policy of the forks and the live player; shared helpers of the kill finder (`rhs_point`, `sell_buy_actions`) (§1 "Vulnerability finder and reactions") |
| `vulnfinder.py` | `find_vulnerabilities`: the opponent's lattice against our board on strict native forks with our policy; `fix_with_reactions`; `checkpoint_judge`; `PlanSender` / `PolicyPlayer` for played-match checks |
| `executor.py` | `Rollout` (ForkJob + cash for a candidate purchase + lives multiplier), `InlineExecutor`, persistent fork-start `PoolExecutor` |
| `search.py` | `threat_check`, `fix_search`, `kill_check` (pure functions of a belief state) on top of `analysis.sends.affordable_rushes` and `analysis.coverage.rush_job` |
| `rushes.py` | the rush lattice: `enumerate_sends` / `Lattice` (affordable plans with exact purchase ticks, spacing, Bloon Boost timing), for both sides |
| `killfinder.py` | `find_kill`: the plans against a board on strict native forks, defender reactions, pruning, fork/tick budget (§1 "Kill finder") |
| `forkpool.py` | the finders' fork executor: `InProcessExecutor` / `ForkPool` (spawn workers, base sent once per think, speculative prefetch, hard failures), `ForkJob`, escalation of unresolved forks, `CycleBudget` and `think_order` (§1 "Fork executor and budgets") |
| `verdicts.py` | `VerdictCache`: kill / threat verdicts kept across decision ticks with a dependency signature (Observation and belief only), re-validation, the anytime loop's task order and per-tick fork budget, the offline cached-vs-fresh check (`fresh_verdict`) (§1 "Verdict cache and the anytime loop") |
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
bloons appearing on our track (`sendinfer.py`), not from `SEND_STARTED` events; the legacy `OpponentModel`
(`SearchConfig.belief="ledger"`) and the reaction policy read `own_field_sends` (below). Simplifications kept: opponent tower targeting and bloon health are not
scrubbed; the opponent's board is read from its authoritative field, not a lagging mirror
(`UnknownsConfig.network_latency_s` = 0; the belief's `latency_s` hook widens its bound when it is not).

**Live visibility (2026-10-19, `VisibilityConfig.memory()`).** The live bot reads the client's memory
(`bloonsim/live/`, docs/io/LIVE_MEMORY.md); its Observation is `build_observation` on the state imported from memory,
under the `memory` preset: our field exact; the opponent's field as the client's mirror holds it (towers, targeting,
bloons with health, power trackers, loadout: exact up to the network latency of the opponent's commands); the
opponent's sends queued on our field (our own queue: visible from their arrival, not only from their first bloon);
opponent cash and income `NET_SYNCED` (the last 2 s net tick; their age in ticks comes beside the Observation,
`live.memobs.ages`). It becomes the harness default once the decision layer is tuned for it; the belief's
`latency_s` is then the measured mirror lag and `react_stamp_ticks` the actuation delay (E2: 171 ms = 11 ticks).
Nothing in `bloonsim/decision/` reads memory: the memory feed builds the Observation (rule B4a unchanged).

**B4a rule (enforced 2026-10-18).** Nothing under `bloonsim/decision/` reads the match or its state except the two
gateways of `belief.py` (`belief.PRIVILEGED_READERS`): `belief_from_match` (the scrubbed fork state of
`build_belief`: forks need a whole state; every hidden item is replaced there by an Observation-only estimate) and
`audit_from_match` (the model's diagnostics against the true values, reported, never read by a decision).
`SearchPlayer.bind_match` stores the handle only to pass it to those two. Enforced by
`tests/decision/test_decision.py`: a static audit (no `x._match.<attr>`, no `.events.since`, `match.state` only in
the gateways) and a headless match (SearchPlayer with the vulnerability finder against meta's rushes, default and
ledger belief) whose bound match is a guard that records every attribute read from a decision frame outside the
gateways (the player swallows search exceptions, so the guard records, then the test asserts none). The previous
B4a tests (`test_decision_horizon.py` (d)) only called `_kill_signature` with a stub match and `build_belief` on a
state, never a whole player: they could not see the reaction policy's `self._match.state` read in `_react` (added
by B3) nor the ledger's `ms.events.since` (documented as an allowed exception at the time).

**Observation fields the decision layer adds (2026-10-18).** `Observation.own_field_sends` (`match/observation.py`
`own_field_sends`; native: `fs_obs.cpp` `own_field_sends`, equal field by field in
`tests/fast/test_observation_native.py` and `tests/decision/test_own_field_sends.py`): the opponent's sends a player
sees on its own track, visible under every `VisibilityConfig` (own field). A flat tuple of small tuples, one per wave:

| index | name | type | meaning |
|---|---|---|---|
| 0 | `first_tick` | int | tick of the wave's first bloon on our track (`-1` when not derivable: an interval spawn modifier, not in Boosts Only) |
| 1 | `bloonset` | str | the send (identified from its bloon type and spacing; the menu is common knowledge) |
| 2 | `bloon` | str | its bloon type (`gd.send(bloonset).bloon`) |
| 3 | `spawned` | int | bloons spawned so far (`quantity` once it finished) |
| 4 | `quantity` | int | the send's bloon count (count and spacing follow from the bloonset) |
| 5 | `new` | bool | its first bloon appeared since the previous observation: `since_tick <= first_tick < tick` |

Entries, in this order: every wave that finished spawning and whose first spawn is in `[since_tick, tick)` (`new`,
`spawned = quantity`; a single-bloon send starts and leaves the queue between two observations), then the wave
spawning now (the queue head, once `spawned >= 1`; `new` only in the first observation after its first spawn). So
each wave is listed `new` exactly once, at the first observation after its first bloon. Sources: the queue head
(`remaining_count`, `interval`, `timer`: its first tick is `tick - n + first_delay(interval)`, `n` = ticks it has been
head, looked up from `(remaining_count, timer)` on the fresh-wave float32 recurrence) and the opponent's
`SEND_STARTED` events on our field from `since_tick - OWN_SEND_LOOKBACK_TICKS` (1800 ticks, >= the longest first
delay 719 + 1, checked by a test) without the head's own event (the latest one): `first_tick = starts_tick +
first_delay(step)`, `step = f32(f32(q x f32(Interval)) / q)`, `first_delay` = ticks from `timer = -step` until `timer
>= step` (`sent_first_delay`). Native path: `Sim.observation` takes an optional sixth argument, the mirror log's
`(starts_tick, bloonset)` part (`fast/obs.py` `mirror_sends`); the Sim's new events follow it. Camo / regrow are not
in the entry (a popped wave's flags are only in its SEND_QUEUED event, possibly long before); they are visible on
the bloons themselves (`my_board.bloons`). The screen perception fills the same field from the bloons it tracks on
our track (`bloonsim/screen/sends.py`, branch `live-sends`; method, accuracy and limits in docs/io/README.md "Send
inference"); its `first_tick` is in the live loop's tick frame, and a wave is listed `new` later than the engine
lists it (the entrance is off-field on most maps, so the first bloon is seen 0.5-2 s after its spawn).

## 4. Determinism and latency

Work budgets are counted in forks and simulated ticks. A think launched at tick t runs on the belief of tick t and
its result applies at `t + latency_ticks` (default 30 = 0.5 s); the base plan acts every 6 ticks in between, so the
bot acts at least every 0.1 s. Results do not depend on wall time: tournaments run thinks inline, many matches in
parallel; `latency.py` measures the same thinks on the persistent pool.

## 5. Results (evaluation harness, ROADMAP B5)

The deterministic 10-game tables that stood here (2026-10-16: 5 maps x 2 sides, one outcome per cell, zero
variance, measured before the horizon fix) are replaced by the output of `tools/evaluate.py` (`bloonsim/eval/`):
every game has its own seed and per-player jitter draws (decision period U{4..8} ticks with a random phase,
reaction delay U{0..12} ticks), games come in complete blocks of the 5 competitive maps (park, the_rift, offside,
shipwreck, hydro_dam) x 2 sides, the strict C++ pool runs them (native observations, a Python tick fails the run),
and the statistics are Wilson 95 % intervals on the score, Elo with the interval mapped from Wilson, and a Wald SPRT
(H0 Elo <= 0, H1 Elo >= 50, alpha = beta = 0.05) at batch boundaries. Assumptions in `bloonsim/eval/stats.py`;
draws count half; Elo with `*` is clamped (all wins or all losses), its open end is printed as +-inf.

**Caveats for every number below.** 20 games per arm (2 blocks): intervals are +-150 Elo wide, and no SPRT
decided. Run 2026-10-18 on a machine shared with three other agents (16 match workers, wall times inflated); the
thinks run inline in the match process (`fork_workers = 0`: no nested fork pools inside the `run_matches`
workers; the harness refuses `fork_workers > 0` there). They measure, they do not rank: rerun with more games on a
quiet machine before acting on a difference.

**Baselines for the bounds / reaction changes (2026-10-18, 8 match workers, seed 1, `--no-sprt-stop`).** The
reference numbers for `dec-react` (3c6e668) and `dec-bound` (e698001), each labelled with the commit whose decision
code actually ran. Command: `tools/evaluate.py --bot search --opponent <opp> --ablate "vuln_finder=0;kill_finder=0"
--max-games 50 --batch 10 --workers 8 --seed 1 --no-sprt-stop`; per-game JSON and full tables in
`docs/decision/results/baseline_<commit>_vs_<opp>.md` / `.json`.

| Code | Opponent | games | W-D-L | score [95% CI] | Elo [95% CI] | bot deaths | load avg | wall |
|---|---|---|---|---|---|---|---|---|
| `319989b` (before `dec-react`) | `br` | 40 (games 0-39) | 12-0-28 | 30% [18, 45] | -147 [-263, -32] | 28/40 | 10-40 (mean ~20) | 2425 s |
| `e698001` (`dec-react` + `dec-bound`) | `meta` | 50 | 22-0-28 | 44% [31, 58] | -42 [-138, +54] | 28/50 | 6-19 (mean ~10) | 1861 s |
| `e698001` (no ablation) | `br` | 50 | 20-0-30 | 40% [28, 54] | -70 [-167, +27] | 30/50 | 6-114 | 1260 s |
| `e698001`, games 0-39 only | `br` | 40 | 13-0-27 | 32% [20, 48] | -127 [-240, -14] | 27/40 | | |

| Code | Opponent | variant | variant W-D-L | pairs (better / equal / worse) | pair Elo [95% CI] | mean score diff [95% CI] |
|---|---|---|---|---|---|---|
| `319989b` | `br` | `vuln_finder=0` | 27-0-13 | 17 / 21 / 2 | +137 [+23, +251] | +0.375 [+0.194, +0.556] |
| `319989b` | `br` | `kill_finder=0` | 17-0-23 | 8 / 29 / 3 | +44 [-63, +150] | +0.125 [-0.035, +0.285] |
| `e698001` | `meta` | `vuln_finder=0` | 29-0-21 | 11 / 35 / 4 | +49 [-47, +145] | +0.140 [-0.008, +0.288] |
| `e698001` | `meta` | `kill_finder=0` | 22-0-28 | 7 / 36 / 7 | -0 [-95, +95] | +0.000 [-0.148, +0.148] |

The `br` run was started on `319989b`, and main moved under it: `run_matches` spawns new workers per batch, so its
fifth batch (games 40-49) ran the `3c6e668` decision code with `319989b` configs and is left out above (the
harness's own 50-game summary in `baseline_319989b_vs_br.md`, also stamped with the wrong end commit `e698001`:
16-0-34, Elo -131 [-233, -29], SPRT H0; games 40-49 alone 4-0-6). Exploitability over the 50 games: `br` found a
lethal rush in 96 % of games (first predicted kill round q10/50/90 18 / 19 / 26) and killed the bot within 60 s of
an attempt in 60 %; deaths cluster at rounds 19-23 (MOAB / BFB rushes with Bloon Boost, ZebraSpaced);
shipwreck 0-10, offside 8-2. **Finding: against `br` both legacy variants beat the defaults; with the
vulnerability finder off the bot wins 27 of 40 instead of 12 (17 pairs better, 2 worse; the pair interval excludes
zero).** Wall 2980 s for 50 x 3 games (0.050 games/s), load average 10-40 from other agents' runs.

Against `meta` on `e698001` (started after both merges, main unchanged during the run; the harness stamps `0bb6fa2`,
which is `e698001` plus a docs commit): 22-0-28, Elo -42 [-138, +54], SPRT undecided (LLR -1.38). Deaths cluster at
round 19 (11) and round 32 (9); by cell park side 0 0-5, hydro_dam 1-9, shipwreck 2-8, offside 9-1, the_rift 7-3.
Neither legacy variant is worse: `vuln_finder=0` again leans better (29-0-21, pairs 11 / 4, interval just covers
zero), `kill_finder=0` is neutral (7 / 7). Compared with the 20-game `b104f9a` run below (10-0-10) the bot is not
measurably different against `meta`. Wall 1861 s for 50 x 3 games (0.081 games/s).

Before / after `dec-react` + `dec-bound` against `br` (same seed, so game i has the same map, side, seed and jitter
draws in both runs): on games 0-39, `319989b` 12-0-28 and `e698001` 13-0-27; paired, `e698001` is better on 6, equal
on 29, worse on 5 games, i.e. **no measurable change** against the best response. Over all 50 `e698001` games:
20-0-30, Elo -70 [-167, +27], SPRT undecided; `br` predicted a lethal rush in 98 % of games (first predicted kill
round q10/50/90 17 / 18 / 23 against 18 / 19 / 26 on `319989b`), killed within 60 s of an attempt in 60 %, 3.9
attempts per game (2.7 before), deaths at rounds 19-23 in 26 of 30; shipwreck 0-10 again. The `vuln_finder=0`
result above (legacy threat check much better against `br`) was measured on `319989b` and not re-run on `e698001`.

**Current decision player (commit `aa65031` = main `b104f9a` + harness; `search` = `SearchConfig()` defaults:
kill finder, vulnerability finder with the reaction policy, belief "interval"), 20 games per opponent, seed 1**

Command: `tools/evaluate.py --bot search --opponent <opp> --ablate "vuln_finder=0;kill_finder=0" --max-games 20
--batch 10 --workers 16 --seed 1 --no-sprt-stop` (full output with per-map tables and every game record:
`docs/decision/results/ablation_vs_<opp>.md` / `.json`).

| Opponent | W-D-L | score [95% CI] | Elo [95% CI] | bot deaths (rounds) |
|---|---|---|---|---|
| `meta` | 10-0-10 | 50% [30, 70] | +0 [-148, +148] | 10/20 (19: 5, 20: 2, 32: 3) |
| `checkpoint_banker` | 19-0-1 | 95% [76, 99] | +512 [+204, +819] | 1/20 (14) |

Against `meta` the bot loses half its games, mostly at rounds 19-20 (meta's round-18 MOAB and the round-19/20
follow-up) and at 32; by map and side the outcomes split (shipwreck 0-4, park side 0 0-2, offside 4-0).

**Ablation (same 20 games per opponent, one flag flipped; pairs = variant better / equal / worse on the same game)**

| Opponent | variant | variant W-D-L | pairs | pair Elo [95% CI] | mean score diff [95% CI] |
|---|---|---|---|---|---|
| `meta` | `vuln_finder=0` (legacy threat check + scripted reflexes) | 9-0-11 | 1 / 17 / 2 | -17 [-165, +131] | -0.05 [-0.22, +0.12] |
| `meta` | `kill_finder=0` (legacy kill check) | 8-0-12 | 1 / 16 / 3 | -35 [-183, +114] | -0.10 [-0.30, +0.10] |
| `checkpoint_banker` | `vuln_finder=0` | 18-0-2 | 0 / 19 / 1 | -17 [-165, +131] | -0.05 [-0.15, +0.05] |
| `checkpoint_banker` | `kill_finder=0` | 19-0-1 | 0 / 20 / 0 | +0 [-148, +148] | 0.00 |

Reading: neither finder changes the result of more than 4 of 20 games against these opponents; the point
estimates lean towards the new finders (the legacy variants lose 1-2 more games), with intervals that cover zero.
Outcomes are dominated by map and side: most pairs have the same result although at most 3 of 20 pairs ended in
the same final state (the flags do change the games; with the kill finder off the bot kills `checkpoint_banker`
1-5 rounds earlier or later).

**Best-response opponent (`br`: the meta eco line without its scripted rushes, the kill finder aimed at the
bot's board every 3 s, scripted power reflexes).** The ablation against `br` on the defaults ran on `319989b`
(40 clean games, "Baselines" above). Earlier runs, for the record:

| Bot (commit) | Opponent | games | W-D-L | Elo [95% CI] | SPRT |
|---|---|---|---|---|---|
| decision player before the kill finder (`f11615d`) | `br:greedy` (fallback stub, no simulation) | 100 | 66-0-34 | +115 [+44, +187] | H1 |
| decision player before the kill finder (`f11615d`) | `meta` | 100 | 49-0-51 | -7 [-75, +61] | undecided |
| decision player with kill finder, before belief (`9504b45`) | `br` | 20 (stopped) | 14-0-6 | +147 [-13, +308] | undecided |
| `meta` (scripted) | `br` | 8 | 5-0-3 | +89 [-142, +320] | - |
| meta build cut after round 5 (planted weakness) | `br` | 8 | 0-0-8 | -492* [-inf, -127] | - |

Exploitability against the planted weakness (`tests/decision/test_evaluate.py`): the kill finder predicted a robust
kill in 62 % of the games (first predicted kill round 8-14) and the bot died to one of its rushes in 62 %; against
the full meta build the first predicted kill comes at round 17+ and only 38 % of games end in a kill. Against the
pre-kill-finder decision player (`br:greedy`, 100 games) the stub won 34, 23 % of games ended within 60 s of one
of its rushes (RainbowGroup 12, CeramicSpaced 5, CeramicGroup 4, ZebraGroup 2).

Throughput (2026-10-18, loaded machine, 16 workers): decision player vs scripted 0.04-0.07 games/s (5-15 min of
one core per game; base and two variants counted); decision player vs `br` 0.02-0.06 games/s (both sides fork);
scripted vs scripted full games 1.25 games/s (meta vs meta, 48 games). Native observations make scripted matches
much faster; decision-player games are dominated by the inline thinks.

Not randomised yet: belief / model noise (no hook in `decision/belief.py`); per-action reaction delay and
within-match decision-period changes (the pool stamps all of a player's actions with one delay, the period is a
per-match draw); observation latency (the sim reads the opponent's authoritative field: no lagging mirror;
`--latency` samples `UnknownsConfig.network_latency_s`, the command delivery latency, off in the runs above).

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

### Human positions (D9) (2026-10-21, branch `train-human`; ALPHAGO §2f, §3 stage 6, §4 "D9 builder")

Human matches are a **test set** for the finders, never policy training data. `bloonsim/trace/humanpos.py` builds,
from every recorded human trace, a position just before each D5 rush event and before each leak episode (lives drops
less than 10 s apart that do not start inside a rush's lives window; the position 5 s before the first lost life),
with the recorded plan (the attacker's `SendBloons` at their stamps, the receiver's queue head / end ticks, a Bloon
Boost fired inside it), the recorded outcome over the D5 window (lives before / after / lost, died, leak and death
ticks, the lives timeline) and the defender's recorded reaction and its delay. Every tick of a position is an engine
tick (trace frame - `tick_offset`). `tools/d9_positions.py run` builds, labels and reports; `report` re-reports from
the stored files.

- **Re-sync rule.** The positions are replayed from the trace's derived actions alongside the trace with the diff's
  comparison and the D5 validation's ignores (`replay_snapshots`, the loop of `trace.diff.run_diff` with a state
  clone at each position tick). A divergence at or before a position's last frame makes it *not reproducible*
  (recorded: frame, slot, field, real / sim); a divergence inside its outcome window is recorded and becomes the
  cause of any disagreement there. The fork base is the replayed state with a participant's configuration
  (`spectator` / `local_slot` / `sandbox` cleared, as the live loop's `fork_config`); a base the native engine
  refuses is recorded and not labelled.
- **Labels** come from the batch forker (`run_forks`): `HumanKillSpec` (baseline, no reaction, the joint robustness
  sets, the first reaction alone) from the attacker's side and `HumanVulnSpec` (baseline, no reaction, joint, single)
  from the defender's, with the recorded plan in place of the lattice (two unit subclasses installed for the call:
  `forks.py` has no plan hook; a `plans=` field on `KillSpec` / `VulnSpec` would remove the shim). The records are
  `ForkRecord`s with `role = "batch"` and equal a direct `find_kill` / `find_vulnerabilities` call
  (`tests/decision/test_d9_humanpos.py`, on a planted headless match exported with `sim_export`).
- **Judgement.** Kill: lethal iff the no-reaction fork kills and every joint set still kills, vs the defender dying in
  the window. Vuln: held iff some set held (`held_by`), vs the recorded loss against the fork's tolerance + allowance.
  Leak (leak positions): the no-reaction or baseline fork loses a life. Unresolved deciding forks are unjudged. A
  disagreement's cause is the first of `unreproducible` (divergence in the window), `plan` (a refused send, a sender
  power the plan cannot express, other attacker sends in the window), `horizon` (inside the fork's own window the
  recorded lives agree), `reaction` (the human's response differs from the finder's sets), `belief` (reserved: the
  labels are on the exact state a spectator sees), `other`; the rest that apply are listed in `also`.
- **Files.** `tests/decision/fixtures/d9_human_positions.jsonl` (header with the traces' sha256 and the rebuild
  command, then `PositionRecord` lines of kind `human` with their `human` group; positions + outcomes only, the
  traces stay git-ignored), `tests/decision/fixtures/d9_human_forks.jsonl.gz` (the fork records),
  `docs/decision/results/d9_agreement.{json,md}`.

**First run (2026-10-21, the four human traces, 4 minutes).** 50 positions (41 rushes, 9 leaks): mine 15 (9
reproducible; first divergence frame 12637), park 15 (8; 16158), swamp Speed Bananza 12 (2; 2973), session P wattle
8 (8; the game-over frame 17973). 27 labelled positions, none refused by the native engine. No recorded human rush
was lethal; the kill finder agrees on every judged one (the no-reaction fork "kills" twice -- park round 6, swamp round
2 -- but the joint reactions hold: fragile, and the human survived by reacting). The vulnerability finder disagrees
mostly where it holds with reactions the human did not use (Tower Boost, selling farms) or where the sim diverged
inside the window; see the report for the list and causes. Recorded reaction delays (41 rushes, 5 without a
response): median 290 ticks (4.8 s), p10 71, p90 912; default rules alone 296 / 72 / 905 (the D5 numbers), Speed
Bananza 202 / 66 / 446: the B8 opponent reaction-delay input (`killfinder.defender_delay` reads the same quantity from
`OpponentPriors`). Four matches: the agreement rates are plumbing until the user records more (RUNBOOK §10).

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

* *Cash* (`EvalConfig.cash_source`): `"model"` (default since 2026-10-19, §9) = the opponent cash model
  `decision.bounds.OpponentCashModel` of `EvalConfig.cash_preset` (default `lenient`: a reasonable estimate with
  named slack, judged at the checkpoint itself; `worst_case` = exactly `"belief"` with `bank_rounds` 2; `exact_now`
  = exactly `"belief"` with `bank_rounds` 0). `"belief"` = our `decision.belief.OpponentBelief`, fed with our own
  Observations during the trajectory, projected to the checkpoint with `decision.checkpoints.opponent_bound_at`
  (`analysis.eco.max_cash_bound`: the belief's cash and income upper bounds, eco at the best eco per dollar, visible
  farms and banks, latest round start). With `bank_rounds` = k > 0 the projection starts k rounds before the
  checkpoint ("they bank from round r - k"); with 0 it is the belief's bound at the checkpoint. `"true"` = exact
  `analysis.eco.max_cash_at` on the true state from the bank round (diagnostic). Harness fix (2026-10-19): the
  line's Observation of the checkpoint tick now feeds the belief before the checkpoint is judged; before, the belief
  was one decision stale (still in the previous round), so "the bound at the checkpoint" was a projection across
  the round gap to the latest round start (park r8: 1090 instead of the belief's 177; real cash 12). All numbers
  below that predate it carry that inflation.
* *Tolerance* (`EvalConfig.leak_tolerance`): `"table"` (default since 2026-10-19) = the per-round lives table of
  `decision/bounds.json` (§9), `"frac"` = `tolerance_frac` x lives (10 %).
* *Verdict*: the vulnerability finder (agent dec-vuln; `decision.vulnfinder.find_vulnerabilities`, the same call
  the live player's threat think makes). Candidates: `vulnfinder.opponent_plans` (the rush lattice of
  `decision.rushes` for the opponent: complementary pairs, camo / regrow, `allout` / `spaced:2`, Bloon Boost at its
  exact tick inside the belief's boost window), 16 plans in the lattice's prior order. Forks: strict native
  (`VulnForker`, the kill finder's machinery on our field, the opponent paying with the bound, the B1 horizon); the
  line reacts through its `decision.reactions.ReactionPolicy` (`ReactionConfig.from_script` of the line: Tower
  Boost, Red Hot Spikes with the line's keep-last rules, sell-and-upgrade, targeting, abilities), plus the line's
  own next open steps offered as emergency buys (`reaction_buys`: prefixes of the next build steps the cash it holds
  pays for; that is how cash kept in reserve counts). Budget `EvalConfig.vuln_forks` = 128 forks per checkpoint
  (32 until 2026-10-19: too small for a complete report, §9.5). Held = the finder's report is safe and complete:
  every enumerated plan judged, and every plan held by the armed reaction set within the round's leak tolerance
  (§9.3; 10 % of our lives before 2026-10-19) plus the no-rush baseline's natural leaks. A Python tick is a
  `PlanError`. A checkpoint not reached because the line died is broken. The stored-lines gates
  (`tests/decision/test_planner.py`) require a complete report at every *held* checkpoint; a checkpoint the finder
  broke before its budget ran out may stay incomplete, since the unjudged start offsets could only add breaks
  (2026-11-01: one pool line's round 18 under the floor build exhausted 128 forks with all 16 plans judged and the
  checkpoint already broken).

**R(t)** (`EvalConfig.respect_reserve`, default on): the line under evaluation is played by a `SearchPlayer` with
its threat / kill thinks off and `checkpoint_reserve` on (`planner.line_player`): eco keeps
`checkpoints.reserve_at` of the schedule `reserve_schedule` computes every 10 s, and a checkpoint the board does not
hold makes its plan steps a defence order. With the thinks off the schedule judges checkpoints with its legacy
homogeneous forks (`reserve_schedule(judge=...)` with `vulnfinder.checkpoint_judge` needs the live reaction policy,
which only runs with the thinks on: preset `planner` in the match). Off: the plain `LinePlayer`.

Score (`LineEval.key`, lexicographic): broken checkpoints; their violation (lives lost beyond the tolerance, at
least 1 per broken checkpoint, a death = lives + 1; the finder stops a fork at the break, so a break short of death
counts its overshoot only); eco advantage (`cash + 20 x income` of the line minus the opponent's at rounds 13/22/30,
mean over the adversary and eco trajectories); since 2026-10-19 the lives lost within the tolerance (sum over the
held checkpoints of the worst plan's loss, `LineEval.lives_within`: "more eco is generally preferable, it's ok to
leak some bloons early game to set up better later", so eco ranks above them); win rate over the three trajectories
(a lives lead at the round limit counts as a win).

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
(park) and from +37 to -3921 (the_rift). It buys survival only against the weaker threat: with the
vulnerability-finder verdict against the belief bound at the checkpoint, broken checkpoints fall 9 -> 5 (park; 4,
8, 10 and 18 now held; eco advantage over both trajectories -4076) and 7 -> 6 (the_rift; violation 163, eco
advantage -3619); against the two-round bank (earlier kill-finder verdict) 9 -> 8 / 9 -> 7. That is over-defence:
R(t) pays for defence against a bound several times the real cash. Where to tighten it (measured on these
trajectories):

1. *Projection*: from the same start, `opponent_bound_at` / `max_cash_bound` reaches 2.7x what the exact
   `max_cash_at` plan reaches over two rounds (r12: 7044 vs 2573). `max_cash_at` replays the queue and pays eco back
   only when it returns by the checkpoint; the ratio bound compounds eco at the best ratio and counts the latest
   (fail-safe) round start. Use the exact plan, or the expected round start, for R(t).
2. *Belief now*: at the checkpoint itself (no projection) the bound is 1.3-3x the real cash (r13 3314 vs 1171,
   r18 7385 vs 3953); opponent eco sends seen as bloons on our track should lower the bound.
3. *R(t) when nothing holds*: when not even the whole plan holds the checkpoint (`needs = len(plan) + 1`) the
   reserve is the cost of the whole plan, so eco stops for good. A reserve that cannot buy a hold should not stop
   eco (or should be capped at what changes the verdict).

**Resolved 2026-10-19 (branch `dec-bound`, §9).** The user's decision: the cash can be more lenient, because the bot
reacts in real time to a rush (upgrade, build towers, counter rush); reasonable bounds, tuned through real matches.
(1) The judge and the schedule use the opponent cash model's estimate (`lenient`: at most 4 payouts of the estimated
income ahead or now, x 1.15) instead of the projected upper bound; (2) eco sends seen on our track cap the estimate
(an opponent still sending eco is not banking), the stale-belief artifact is fixed; (3) the reserve is capped at
half the plan's cost and one round of our income, and a checkpoint that not even the whole plan holds keeps no
reserve (`Checkpoint.unheld`). The worst case stays selectable (`cash_preset` / `SearchConfig.cash_bound`
`"worst_case"`). The tables above are the pre-2026-10-19 rules; the new numbers are in §9.

Cost: an evaluation is 3 matches to round 30 plus up to 216 checkpoint forks. Measured on 8 workers with the
machine at load 40-50 of 16 cores (other agents running): 6.6 lines per minute with the plain line (98 lines in
886 s; after the b104f9a merge 8.1 and 9.4 per minute in the two searches of 8.3), about 1.2 per minute with R(t) (its reserve schedule forks every 10 s in all three trajectories: ~140 s
per trajectory). Idle-machine numbers: one plain evaluation is ~25-35 CPU-s. With the complete judge (`vuln_forks`
128, 2026-10-19, machine at load ~20 of 16 cores): a checkpoint takes 11-79 forks, an evaluation 180-390 forks; one
evaluation is 22-33 worker-seconds with the plain line and 97-148 with R(t); the searches ran at 15 (plain) and 3.4-4.1
(R(t)) lines per minute on 8 workers (§9.5).

### 8.3 Search (`planner.search_lines`)

(1 + 8) local search per map, all maps' mutants in one pool batch per generation, deterministic for a seed
(`SearchRng`, numpy PCG64; the `random` module is barred from the package). Mutation operators (`mutate`): eco reserve of a window starting at a calendar round, eco start
round, eco on/off for a window, round triggers (`min_round` +-1, deadline +-1) and `min_cash` of a step, swapping
the book slots of two place steps of a type, and (wide search) block shifts: a run of 2-16 consecutive steps one
round earlier or later (steps are bought strictly in order, so moving one late step alone rarely changes the
board). A mutant replaces the incumbent only when its key is strictly smaller. The result per map is saved with its
evaluation and the evaluation config in `decision/plans/<map>.json`.

`python -m bloonsim.decision.planner search park,the_rift [--wide] [--generations N --pop N --workers 8]`,
`... eval park,the_rift` (meta line and stored line), `... gate park,the_rift [--strict]`.

**Step 1, small search: eco cadence + the first three build steps** (park and the_rift, vulnerability-finder
verdict with main b104f9a: `own_field_sends` timing in the forks and one escalation of unresolved forks; belief
bound at the checkpoint, plain line: `search park,the_rift --generations 6 --pop 8 --n-steps 3 --bank-rounds 0
--no-reserve`; 98 line evaluations in 727 s on 8 workers, machine shared with other agents: 8.1 lines/min). Worst
plan per checkpoint, lives lost (B = broken; tolerance 15 + natural leaks; a broken checkpoint whose listed plan
lost few lives is broken by another plan the finder could not resolve):

| Checkpoint | park, meta line | park, searched | the_rift, meta line | the_rift, searched |
|---|---|---|---|---|
| 4 | 19xPink boost, 16 B | 19xPink, 5 | 26xPink, 14 | 26xPink, 14 |
| 8 | 19xBlack+9xPink boost, 21 B | 9xWhite+r boost, 19 B | 9xWhite+r, 7 | 9xWhite+r, 7 |
| 10 | 26xWhite boost, 24 B | 14xLead+r boost, 17 | 18xBlack+r boost, 16 | 23xWhite boost, 8 |
| 12 | 5xZebra+c+r boost, 32 B | 7xZebra+c+r boost, 38 B | 13xZebra+6xWhite boost, 35 B | 5xZebra+c+r boost, 35 B |
| 13 | 7xZebra+c+r boost, 24 B | 7xZebra+c+r boost, 33 B | 8xZebra+c+r boost, 39 B | 7xZebra+c+r boost, 20 B |
| 15 | 16xLeadGroup, 33 B | 21xLeadGroup, 35 B | 2xCeramic+c+r, 0 B | 12xLead+c+r, 17 B |
| 18 | 6xCeramic+c+r boost, 24 B | 4xCeramic+c+r boost, 6 | 6xCeramic+c+r boost, 22 B | 8xCeramic+c+r boost, 4 B |
| 20 | 1xBFB+11xLead boost, 37 B | 1xBFB+1xCeramic+c+r boost, 39 B | 2xBFB+1xCeramic+c+r boost, 37 B | 2xBFB+4xCeramic+c+r boost, 34 B |
| 22 | 40xLead boost, 34 B | 3xBFBGroup boost, 35 B | 1xZOMG boost, dead B | 1xZOMG+39xPink boost, dead B |
| broken / violation | 9 / 24 | **6 / 21** | 6 / 165 | **6 / 158** |
| eco advantage | 579 | **1242** | 2118 | -2269 |

park (`meta+park+g6`): Chipper on book slot 3; eco keeps $50 from round 8, $200 from 10, $500 from 12, nothing
from 15: rounds 4, 10 and 18 now hold and the eco advantage doubled (the kept cash buys the next steps when a rush
comes: emergency buys). the_rift (`meta+the_rift+g5`): eco keeps $300 from round 8, off in rounds 13-14, $800 from
15, $500 from 22: no checkpoint more held (round 10 by a wider margin), violation 165 -> 158, at an eco cost of
4400 (the key ranks the violation before the eco advantage).

**Step 2, wide search from step 1** (all build steps and block shifts: `search park,the_rift --wide --generations 8
--pop 8 --start-from <step-1 plans> --bank-rounds 0 --no-reserve`; 130 evaluations in 833 s: 9.4 lines/min):

| Checkpoint | park, step 1 | park, wide (stored) | the_rift, step 1 | the_rift, wide (stored) |
|---|---|---|---|---|
| 4 | 19xPink, 5 | 19xPink, 5 | 26xPink, 14 | 26xPink, 14 |
| 8 | 9xWhite+r boost, 19 B | 9xWhite+r boost, 19 B | 9xWhite+r, 7 | 9xWhite+r, 7 |
| 10 | 14xLead+r boost, 17 | 14xLead+r boost, 17 | 23xWhite boost, 8 | 23xWhite boost, 8 |
| 12 | 7xZebra+c+r boost, 38 B | 7xZebra+c+r boost, 25 B | 5xZebra+c+r boost, 35 B | same |
| 13 | 7xZebra+c+r boost, 33 B | 7xZebra+c+r boost, 16 B | 7xZebra+c+r boost, 20 B | same |
| 15 | 21xLeadGroup, 35 B | 3xCeramic+c+r, 16 B | 12xLead+c+r, 17 B | same |
| 18 | 4xCeramic+c+r boost, 6 | 40xLead boost, 3 | 8xCeramic+c+r boost, 4 B | same |
| 20 | 1xBFB+1xCeramic+c+r boost, 39 B | 2xBFB boost, 32 B | 2xBFB+4xCeramic+c+r boost, 34 B | same |
| 22 | 3xBFBGroup boost, 35 B | 2xBFBGroup boost, 16 B | 1xZOMG+39xPink boost, dead B | same |
| broken / violation | 6 / 21 | **6 / 15** | 6 / 158 | 6 / 158 |
| eco advantage | 1242 | -334 | -2269 | **-1587** |

park (`meta+park+g5`): eco off in rounds 15-17 on top of step 1: every broken checkpoint from 12 on breaks by less
(violation 21 -> 15), paid with 1576 of eco advantage. the_rift (`meta+the_rift+g8`): eco keeps nothing from round 18 (was $800)
and $200 from 22 (was $500): same checkpoints, eco advantage +682. Neither search reaches a feasible line:
the breaks from round 12 on need more defence than any eco cadence near meta buys against the bound (8.5). These
two lines are the stored `decision/plans/park.json` / `the_rift.json`.

(Earlier runs on 2026-10-18, before the kill finder and the vulnerability finder landed or before the b104f9a
merge, are superseded. Steps 1 and 2 are the 2026-10-18 rules and budget; the stored lines now come from the
re-search of §9.5: lenient cash model, leak table, complete judge with `vuln_forks` 128, R(t) on.)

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

* The old hard constraint (belief bound, two-round bank, rush lattice) was infeasible for any line near meta
  (8.2). Decided 2026-10-19 (user): the bound is a lenient, tunable estimate and the tolerance a per-round table
  (§9). The stored lines are now searched under that default (§9.5).
* Stored lines (`decision/plans/park.json`, `the_rift.json`, 2026-10-19 `dec-plansearch`) come from the search with
  R(t) on (`respect_reserve`, better key than the plain search on both maps; §9.5), `vuln_forks` 128, one start
  tick; the gate re-checks them under the recorded config (`gate --cash-preset worst_case` / `--vuln-forks N`
  re-judge them as a report). Every replaced line's evaluation is kept in `meta.previous` (nested). offside,
  shipwreck and hydro_dam have no stored line (the planner falls back to meta there).
* Stored-line evaluation vs the live player: the planner judges a checkpoint at one start tick, the live player over
  the offsets "0,6,18,36" (`dec-robust`); adopting the offsets in `EvalConfig` needs a new budget measurement and
  a re-search (§9.5 "Start offsets"). The live player runs with the planner off by default; the stored lines reach a
  match through preset `planner` (and B11).
* The line's fork reactions are its `ReactionPolicy` (powers, Red Hot Spikes, sell-and-upgrade, targeting) and its
  next steps as emergency buys. The line does not see the adversary bank (it reacts at the checkpoint only).
* Information (B4a): the in-match `Planner` reads only the Observation and the threat report; the offline
  evaluation harness (`play_trajectory`) is a match driver like `arena` / `latency`: it binds a `_MatchView` of its
  `fast.Rollout` for the `SearchPlayer`'s belief gateway (`belief.belief_from_match`) and judges each checkpoint
  from the true state of its own rollout (the opponent paying with the belief bound, not its cash). Its forks go
  through `find_vulnerabilities` with the default in-process executor: the pool parallelises whole evaluations
  (one line x map per worker), so a shared `ForkPool` would only add IPC.
* Banked cash with `cash_source=true`: farm and bank inflows during the bank window are not counted.
* One seed, player 0 only; deterministic matches, so per-line scores have no variance estimate (B5).
* The ROADMAP gate on tuning applies: the economy (A2-A10) is unverified, so stored lines are provisional and must
  be searched again after A2-A10.
* **Complete checkpoint judgements (2026-10-19, `dec-fixes`, B1).** A checkpoint is held only when the
  vulnerability finder judged every enumerated plan (`CheckpointResult.complete`, `evaluated` / `plans_total`,
  `exhausted`); `vuln_forks` 32 left checkpoints incomplete (a risky armed set not forked), 64 still leaves
  the_rift r10 exhausted, 128 finishes every checkpoint (192 gives the same verdicts): 128 is the default since
  `dec-plansearch`, the lines were re-searched with it (§9.5), and the gate also fails on any incomplete checkpoint
  under the recorded config.

## 9. Opponent cash model (2026-10-19, branch `dec-bound`)

**Decision (user, 2026-10-19, authoritative).** "The cash thing can be more lenient, because the bot reacts in real
time to a rush (upgrade / build towers / counter rush). Reasonable bounds that can be tuned through real matches
against players." And: "more eco is generally preferable", "it's ok to leak some bloons early game to set up better
later". So the planner, the checkpoint schedule and both finders stop judging against the opponent's worst case
(the belief's upper bound projected two rounds ahead, 8.2) and use a reasonable estimate with explicit, named slack;
a checkpoint breaks only on a death or a loss beyond a per-round lives table; and the planner's score ranks eco
above lives lost within that table. Code: `decision/bounds.py`, parameters `decision/bounds.json` (loaded once, no
`hash()`), tests `tests/decision/test_bounds.py`.

### 9.0 Visible cash: the design of record (2026-10-19, branch `dec-bank`)

**Decision (user, 2026-10-19).** The live bot reads the opponent's cash, income and the sends queued on our field
from the client's memory (`VisibilityConfig.memory()`, `docs/io/LIVE_MEMORY.md`: cash and income as of the last
`CGameNetTickMessage`, every 2 s). So the **visible path is the design of record** and the hidden-cash machinery
below (the interval estimate, the eco rule, the banking regime, `slack_frac`, `rush_income_mult`) is **legacy**: kept
for the screen fallback and the old comparisons, not developed further. The banking-regime rework planned for the
hidden path (the estimate was 1.3-25x br's true cash at the last threat think in 24 of 24 spend_main losses, DIAG_BR
fix 3 status) was dropped: under the memory view that error does not exist.

* **Harness.** Every evaluation match runs with both players under `VisibilityConfig.memory()`:
  `match.config.visibility_preset` / `HARNESS_VISIBILITY = "memory"`, used by `eval.harness.EvalConfig.visibility`
  (`tools/evaluate.py --visibility`), `decision.arena.MatchJob.visibility`, `tools/diagnose_game.py` /
  `diagnose_batch.py --visibility`. `--visibility hidden` gives the screen view of every result before 2026-10-19;
  the visibility is stamped in every summary (`config.visibility`, each game record, the diagnose summaries; files
  without the stamp are hidden-view runs). The planner's trajectories (`planner.play_trajectory`, the stored-lines
  gate) still play hidden: changing them re-judges the stored lines, a planner-owner decision.
* **Cash now.** The shown value, no slack, no cap, no regime (`CashEstimate.regime == "exact"`, `source ==
  "measured"`). Its age runs from the observation that first showed it (an unchanged value) and is capped at one
  net-tick period (`belief.NET_SYNC_TICKS`, 120 ticks: a sync re-sends an unchanged cash) plus the view latency
  (`belief.latency_s`); a payout inside that age is added (`belief.measured_cash`: hi = value + income x payouts,
  lo = value when no payout can have arrived, else 0). Under the memory view that is at most one payout. The cash the
  model plans with is `belief.wealth()`: the value plus what their visible banks can hold (withdrawable).
* **Ahead (the fork horizon, a checkpoint).** `estimate(belief, end_tick, starts)` = cash now + income x payouts until
  then + the visible farms' bananas at a round start in between (`parts["projected"]`): what they hold if they spend
  nothing. No `bank_frac`, no `rush_income_mult` cap, no banking ramp. Selling is not added: the forks' existing
  rules for the attacker apply unchanged.
* **Consumers.** Every finder reads it through `bounds.live_cash` (the vulnerability finder's plans and forks, the
  threat lattice's scaling, the verdict cache's `opp_cash` band); `belief.cash_hi(margin, abs)` (the kill finder's
  defender, the kill gate's signature) drops `opp_cash_margin` / `opp_cash_abs` when the cash is shown. The regime key
  of the kill gate, the threat skip and the verdict signatures is the constant `measured:exact`.
* **Queue.** With `opponent_send_queue` shown the belief sets `queue_visible` from the Observation itself
  (`my_board.incoming_sends` not None), so `build_belief` keeps the whole queue on our field in the forks.
* **Tests** (`tests/decision/test_visible_cash.py`): the harness default and the stamp; a headless meta vs meta match
  to round 10 under the memory view: at every decision the planned cash (`live_cash`, default preset) is the synced
  value, at most one payout above it, and equal to the opponent's true cash at every decision with a fresh sync and no
  payout in the last 2 s; the projection over two payouts.

**Lattice: cheap single-class kills (same branch).** `opponent_plans(minimal=True)` (the live vulnerability finder)
also keeps the `cheap` cheapest single-class plans (`rushes.Lattice.cheap_plans`; `bounds.json`
`lattice_policy.cheap_kills` 4): 1, 2, 3 ... sends of each Pareto-front variant that carries a threat tag and that no
other front variant dominates (no dearer, no less RBE, every tag of it), cheapest first, first spacing, no boost, added
with the minimal MOAB-class plans after the lattice's first third. On the round-12 Park board at $6000 the lattice
scaled to the cash has 40-send plans only; the cheap plans are 1x LeadSpaced1 $90, 1x ZebraSpaced1 $125, 2x
LeadSpaced1 $180, 2x ZebraSpaced1 $250 (WhiteGroup1 is dominated by ZebraSpaced1, PinkSpaced1 carries no tag):
the $125 / $250 Zebra kills of spend_main games 6, 11, 24, 27 and 33 (`test_cheap_single_class_kills_survive_a_large_
cash`). Round 20, same board: 1x / 2x / 3x ZebraSpaced1, 1x LeadSpaced1+c+r. **Known gap:** the classes come from
the lattice's 6-variant front (`vuln_variants`); on the same board at round 24 it holds the MOAB-class and ceramic
variants and no ZebraSpaced1, so the cheap plans are LeadSpaced1+c+r x1-3 and CeramicSpaced1+c+r and the $125 Zebra
kill (game 24 died to it at round 28) is not offered. A wider pool (the uncut Pareto front) was tried and rejected:
with 4 plans it puts WhiteSpaced1 $90 and LeadSpaced1+r $162 ahead of 2x ZebraSpaced1. Settling it needs either a
larger `cheap_kills` or a class choice from the board (which immunities it cannot pop). Cost: up to 4 more plans per
vulnerability think. Not yet on the verdict cache's threat list
(`player._vc_threat_lattice` builds `lat.plans(vuln_plans)` directly; hook: append `lat.minimal_plans()` and
`lat.cheap_plans(n)` there, `player.py` is owned by another branch).

### 9.1 The model (`bounds.OpponentCashModel`)

`estimate(belief, end_tick=None, starts=None)` -> `CashEstimate(cash, income, lo, hi, preset, tick, parts, regime,
source)`: the cash the opponent is assumed to spend on a rush at `end_tick` (default: now), `lo` = the belief's lower
bound now, `hi` = the worst case at `end_tick`, the preset that produced it (recorded in every
`Checkpoint.cash_model` and `CheckpointResult.cash_preset`), the behaviour **regime** (`eco` / `banking:<payouts>`;
`bound` / `now` for those modes) and the **source** of "now" (`measured` / `interval`).

**Measurement side and behaviour prior (2026-10-19, branch `dec-cashfix`; review REVIEW_ARCHITECTURE 0.4, 4.1-4.3,
user decision: the live bot reads the opponent's cash and income from the client's memory).** The model has two
parts:

* *Measurement* ("what they hold now"). When the Observation carries the opponent's cash (`VisibilityConfig
  .opponent_cash` EXACT: the memory reader, the primary live path), "now" is that value plus at most the income of
  the payouts that can have arrived since its age (`belief.measured_cash`: age = ticks since the observation that
  carried it + `belief.latency_s`, the mirror lag; age 0 in the simulator = exact; older: `lo` 0, spending since is
  not visible; since `dec-bank` the age of an unchanged value, capped at one net tick, 9.0). No rush cap, no eco cap,
  no slack. With the cash hidden (the headless harness default until `dec-bank`, the screen
  fallback) "now" is the interval estimate below (`income_pos`, `rush_income_mult` cap, the eco rule, `slack_frac`).
* *Behaviour prior* ("what they will hold"), applied to the interval estimate (since `dec-bank` the measured value
  is projected with the full income and no prior, 9.0):
  `bank_frac` and the `rush_income_mult` cap ahead of a checkpoint, `horizon_rounds`, `powers`, and the banking
  regime (`banking`, `bank_k`, `bank_k_full`, `bank_min_round`; the eco rule's `eco_send_min_ratio` feeds its
  statistic).
* Ours, not theirs: `reserve_cap_frac`, `reserve_cap_rounds`. The split is in `bounds.py` (`MEASUREMENT_PARAMS`
  (empty), `INTERVAL_PARAMS`, `BEHAVIOUR_PARAMS`, `POLICY_PARAMS`) and in `bounds.json` `params`.

**Eco rule (hidden cash; replaces "any wave with positive eco caps the cash").** `sends_seen_lower` caps "now" at
`i x (payouts since the anchor's earliest purchase + 1)` where the anchor is the latest *eco send* that does not spend
a bank (`belief.eco_rule`): an eco send is a certain wave whose every candidate buys >= `eco_send_min_ratio` (0.035)
income per dollar (plain Red..Rainbow sets 0.04; not WhiteSpaced 0.033, Zebra / Lead groups 0.027-0.03, any camo or
regrow set 0.015-0.023, Ceramic, MOAB-class); after `bank_k` payouts without an anchor (from round `bank_min_round`),
the eco send that ends the gap and every later wave of the same RushDetector cluster (`reactions.RushDetector`, the
replay dataset's gap rule, fed from the belief's own `update`) spend the bank, at most `min(i x payouts of the gap,
their cash upper bound then)`, and are not anchors. A rush never moves the anchor; its price comes off the interval's
upper bound (the belief subtracts every seen wave's cost). Before the fix a ZebraGroup1 rush (+6 eco) capped their
cash at one payout mid-rush, exactly when the vulnerability re-check and the kill finder's defender read it. A first
version split clusters by "spent faster than income + 2 payouts" on spawn ticks; it missed queue-paced rushes (24
GreenGroup1 spawn at about 1.6 payouts per payout, like meta's eco bursts of up to 1.5) and was replaced by the
bank-spend rule. Measured (`test_rush_mid_eco_is_not_an_eco_send`, a planted 24 x GreenGroup1 rush banked from round 8
in meta's eco, hidden cash): mid-rush the estimate is 1642 (true 1148, interval hi 1642), the old rule gave 549 (eco
cap 476 = one payout).

**Banking regime (hidden cash only since `dec-bank`, 9.0; legacy).** `p` = payouts since the anchor's earliest purchase (before any eco send: since the
match start), at most `cash_hi / i` (an opponent that spends on visible towers instead of eco is not banking; with
the measured cash this is the exact cash trend). From round `bank_min_round` (6; humans do not eco-send earlier) and
`p >= bank_k` (2) the regime is `banking:<p>` and the estimate (now and ahead) moves linearly from the lenient value to
the worst case, reaching it at `bank_k_full` (6). The regime is in every `CashEstimate`, in the vulnerability and kill
traces (`cash_regime`), in `ThinkRecord.cash_regime` and in `SearchPlayer.report()` (`cash_regimes`, and per think
kind); it keys the kill gate's "not a kill" memory and the threat skip (a switch to `banking` drops the verdicts and
makes the vulnerability check due at once). Measured on park, the probe playing meta and reading hidden cash:
checkpoint_banker's round-22 bank-up (stops eco at round 9): at true cash 4498 the estimate is 5512 (`banking:18`,
= the interval's upper bound) while the lenient model alone says 1366; every tick with true cash >= 3000 from round
19 is in `banking` with the estimate in [true, hi]. meta to round 16: `eco` on 94.3 % of the decision ticks (meta
without its rushes 94.4 %); the rest are real banks (meta holds 2-3.5 payouts at rounds 12-13 and 16 even without its
all-outs, saving for upgrades): flagged ticks with less than `bank_k` payouts of true cash are 0.3 % / 0.1 % of all
ticks (`test_meta_stays_in_the_eco_regime`).

Presets in `bounds.json`:

| Preset | Mode | What it returns | Used by |
|---|---|---|---|
| `worst_case` | `bound` | the belief's cash upper bound now; ahead: `checkpoints.opponent_bound_at` (`max_cash_bound`, eco at the best ratio, latest round start); live: x (1 + `opp_cash_margin`) + `opp_cash_abs` | the behaviour before 2026-10-19; presets `worst_case`, `legacy_kill`, `legacy_threat` |
| `lenient` | `estimate` | see below | the default everywhere |
| `exact_now` | `now` | the belief's cash upper bound now, never projected, no margin | what the 2026-10-18 lines were searched against (`bank_rounds` 0) |

`lenient` (parameters and defaults; every one is a field of the preset):

| Parameter | Default | Meaning | Why this default |
|---|---|---|---|
| `income_pos` | 0.5 | income estimate `i = income_lo + income_pos x (income_hi - income_lo)` | the income interval drifts both ways late (lo -> 0 from natural bloons seen as eco, hi 2x the truth on the_rift r25+); the midpoint is within 2x of the truth on every sampled board |
| `rush_income_mult` | 4.0 | a banking opponent holds at most this many payouts of `i` (now and at any horizon) | the real-match prior (two Arena matches, 28 rushes): rush cost median 2.4x the sender's income; meta banks 2.0x for its r13 rush and 6.2x for r18; 4.0 is between the median and meta's largest bank until the user's recordings give a p75 (`from_priors`) |
| `sends_seen_lower` | on | hidden cash: the eco anchor (eco rule above) caps the cash now at `i x (payouts since its earliest purchase + 1)` | an opponent still sending eco spends its income (park rounds 5-12: real cash 1-70 while the bound is 100-334) |
| `eco_send_min_ratio` | 0.035 | an eco send: every candidate buys at least this income per dollar | the scripts' `min_eco_per_dollar`; separates the plain sets (0.04) from Zebra / Lead groups, camo, regrow, Ceramic, MOAB-class |
| `bank_frac` | 0.6 | ahead of a checkpoint: plus `bank_frac x (i x payouts + visible bananas)` until then (the total again <= `max(now, rush_income_mult x i)`) | the user's default until the dataset's `bank_rate` gives a median (9.4) |
| `slack_frac` | 0.15 | hidden cash only: x (1 + slack) on the estimate, then clipped to [cash_lo, worst case] | margin for a bank larger than the cap; never above the old bound; never on a measured value |
| `banking` / `bank_k` / `bank_k_full` / `bank_min_round` | on / 2 / 6 / 6 | the banking regime above | the user's guidance (exploit on the eco margin, never on survival); `bank_k` fitted from the dataset (9.4) |
| `horizon_rounds` | 0 | the planner's adversary is judged at the checkpoint from the belief there (no bank window) | the bot sees a bank build up and reacts (the user's argument); 2 = the old default |
| `powers` | `certain` | Bloon Boost counts from the latest ready time (surely off cooldown, uses left) instead of the earliest | the opponent's tracker is only known to a window; the bot sees the boost and reacts |
| `reserve_cap_frac` | 0.5 | R(t) per checkpoint <= half the whole plan's cost | a reserve is for buying the next steps, not a bank |
| `reserve_cap_rounds` | 1.0 | R(t) per checkpoint <= one round of our income (the round before the checkpoint, in payouts) | R(t) rises by one income per payout inside the window, so eco freezes for at most about one round |

With a capped model the checkpoint schedule (`reserve_schedule(cash_model=)`) also keeps **no reserve for a checkpoint
that not even the whole plan holds** (`Checkpoint.unheld`, status "unheld"; the player logs it and buys nothing for
it): a reserve that cannot buy the hold only stops eco. Without a model (`cash_model=None`, `reserve_at` without
one) everything is as before.

Estimates on a played board (park, the stored line vs meta, `test_lenient_inside_the_interval_and_below_the_worst_case`
prints them; meta vs meta in brackets from the diagnostic run): the estimate equals the belief's upper bound while
that bound is small (r4 512, true 411) and cuts it when it is not (r18 vs meta: 3051 vs the bound 4628, true 3953 --
meta's r18 bank is above the cap, the bot meets it with its reactions; the_rift r25, meta vs meta, from the
interval: 4 x 676 x 1.15 = 3110 vs the bound 15819, true 330).
Two rounds ahead the worst case reaches 3460 / 6431 / 12066 / 18444 at r4 / 8 / 13 / 18, the lenient model 1345 /
2174 / 2937 / 3329.

### 9.2 Where it is wired

| Consumer | Before | Now |
|---|---|---|
| planner judge (`planner.checkpoint_check`, `play_trajectory`) | `cash_source="belief"`, `bank_rounds` 2 | `cash_source="model"`, `cash_preset="lenient"` (the bound of `estimate_at_round`; `worst_case` reproduces the old cash exactly, test); opponent plans with the preset's Bloon Boost rule |
| checkpoint schedule (`checkpoints.reserve_schedule`, `reserve_at`) | `opponent_bound_at`, uncapped reserve, a plan that cannot hold reserves its whole cost | `cash_model=` the player's `SearchConfig.cash_bound` model: estimate, capped reserve, unheld checkpoints keep none |
| vulnerability finder, live (`player._vuln_think`, `vulnfinder.opponent_plans`, `checkpoint_judge`) | `cash_hi(margin, abs)`, Bloon Boost at the earliest ready time, 10 % lives | `bounds.live_cash(model, cfg)` (the preset's estimate now), `boost=` the preset's rule, tolerance from the lives table (`bounds.vuln_tolerance`: the planner and the live player agree) |
| kill finder's defender (`belief.build_belief`: the opponent's cash in the belief state, which sell-and-upgrade spends) | `cash_hi(margin, abs)` | **`cash_hi(margin, abs)` again since 2026-10-19 (`dec-fixes`, I4: per-consumer cash, `build_belief(consumer="kill")`)**: for a kill the lower cash is the optimistic direction (a kill robust against the estimate was fragile against the bound on the park r13 board); the vulnerability finder keeps the estimate. (dec-bound briefly gave the defender `live_cash`.) |
| `SearchConfig` | -- | `cash_bound` (preset name, default `lenient`; `worst_case` / `legacy_*` presets keep the bound); `leak_tolerance_lives` (dec-react's field: None = the bounds.json table, a string overrides it, `""` = the 10 % rule of the legacy presets) |

A preset name may carry overrides for tuning runs: `lenient:slack_frac=0.3:reserve_cap_rounds=none` (in
`SearchConfig.cash_bound`, `EvalConfig.cash_preset`, `planner ... --cash-preset`). The decision code still reads only
the Observation and the belief (the B4a audits pass); no engine change, goldens unchanged.

### 9.3 Leak tolerance and the score

`bounds.json` `leak_tolerance.lives` = `"0:35,10:15,13:5,22:0"` (the `"from_round:lives,..."` format of
`SearchConfig.leak_tolerance_lives`, branch `dec-react`): lives a rush may take at a checkpoint of that round (the last
entry with from-round <= round; never `lives - 1`), the no-rush baseline's natural leaks on top. Generous before
round 10 (an early leak that buys eco is fine), a few lives from round 13, nothing from round 22 (a leak there is
MOAB-class). **One table, one parser:** `bounds.json` is the single source; `config.leak_tolerance(table, round)` is
the only parser (None = the bounds.json table); the planner's judge (`EvalConfig.leak_tolerance="table"`,
`bounds.leak_tolerance`), the live vulnerability finder and the rush-event re-check (`SearchPlayer._tolerance` ->
`bounds.vuln_tolerance`) and the checkpoint judge all go through it. `SearchConfig.leak_tolerance_lives` None = the
table, a string overrides it (tuning, tests), `""` = the old 10 % of lives (legacy presets); `EvalConfig.leak_tolerance
="frac"` does the same for the planner. (dec-react's local default before the merge was 25 / 10 / 4 / 0; the
planner searches of §9.5 used 35 / 15 / 5 / 0.)

Score order (`LineEval.key`): broken checkpoints (a death or a loss beyond the table), their violation, **eco
advantage at r13 / r22 / r30, then lives lost within the tolerance** (`lives_within`), then win rate. The
coordinator's note asked for the generous early tolerance only "if the eco payoff is positive". A post-hoc re-check
against a stricter tolerance is not exact: the vulnerability finder's armed reaction set depends on the tolerance
(measured on park r4: with 35 lives it arms Tower Boost alone and loses 35, with 15 it arms Boost + Red Hot Spikes
and loses 12), so the condition is carried by the score instead: a leak only pays when it buys eco, because eco
ranks above `lives_within` and a line that leaks without an eco gain loses to one that does not.

A side effect worth knowing: with a generous tolerance the live player arms fewer reactions (it accepts the leak and
keeps the power for later).

### 9.4 Fitting from real matches

The model is tuned from the real-match dataset (section 7), not from the simulator's meta script:

1. Record Assault / Boosts Only matches (`docs/ground_truth/RUNBOOK.md` §10), build the dataset
   (`python tools/build_dataset.py`; output `game_data/datasets/real_matches/priors.json`).
2. `python -m bloonsim.decision.bounds fit [--dataset DIR] [--group G]` prints the fit, `--write` stores it
   (`bounds.FITTED` only): table `priors.json` -> group (default: the first `Assault/*` group) -> `rush_size`
   (`dataset_tables.build_priors` over the `rushes` table of `tables.json`):
   * `rush_income_mult` = p75 of `cash_over_income` = `cash_before / income_before` of each rush (the cash the sender
     HAD at the rush's first send, not what it spent: `cost / income` is truncated below 1 by the rush definition,
     `RUSH_INCOME_MULT`, and is no longer used);
   * `bank_k` = median of `bank_payouts` = the rush's `payouts_since_eco_send`: whole payout periods
     (`PAYOUT_TICKS` 360) between the sender's last eco send (`ECO_SEND_MIN_RATIO` 0.035, = `eco_send_min_ratio`)
     before the rush and the rush's first send, at least 1 (`bank_k_full` keeps its distance to `bank_k`);
   * `bank_frac` = median of `bank_rate` = (`cash_before` at the rush minus the cash left after that eco send) /
     (`income_before` x those payouts), clipped to [0.1, 1].
   The two bank-up columns are extracted from the existing match records (`matches.jsonl` `sends`: `tick`, `cost`,
   `eco`, `cash_before`, `income_before`) by `dataset_tables._bank_up` in `rush_events`; payout ticks are not in the
   record, so the count is `(t_rush - t_eco) // 360`. A `priors.json` built before these columns fits nothing (the
   base stays). `OpponentCashModel.from_priors(priors)` is the same in code; `fit.source` records the dataset.

   **Not identifiable from the planned data (never "tune" these from matches and call it a fit):** `income_pos` (a
   property of our interval, not of humans), `slack_frac` (manual by design, step 3), `horizon_rounds`, `powers`,
   `reserve_cap_frac` / `reserve_cap_rounds` (bot policy), `eco_send_min_ratio` (a definition on the bloonset
   table), `bank_k_full` (the ramp shape: the data give the onset, not how fast to trust it), `bank_min_round` (read
   off `send_timing` by eye, not fitted), and the measurement side has no parameter (its age is the measured mirror
   lag, `belief.latency_s`).
3. `slack_frac` (manual until the dataset has enough rushes): the fraction of recorded rushes whose cost exceeds
   `rush_income_mult x income_before x (1 + slack_frac)` (the `rushes` table has `cost`, `income_before`,
   `cash_before`); aim for about 10 %.
4. The lives table: the `rushes` table's lives before / after for rushes the defender survived (`held`) by round
   bucket; the table should not be tighter than what strong humans accept.
5. After a refit: re-run the planner search (8.3, same seeds) and B5.

No dataset is built in this checkout yet (the three Arena traces are not Assault), so the defaults stand
(`fit.source` says so); `test_from_priors_sets_the_parameters` runs on the dataset when present (with the bank-up
columns), else on a synthetic priors group of the documented shape, and checks that only `FITTED` parameters move;
`test_bank_up_extraction_from_match_records` checks the extraction on a hand-built record.

### 9.5 Planner results with the lenient default and the complete judge

**Procedure (2026-10-19, branch `dec-plansearch` from main fc65b45).** Default evaluation config: `cash_source="model"`,
`cash_preset="lenient"`, `leak_tolerance="table"` (bounds.json), harness fix of 8.2, the complete judge (B1) with
`vuln_forks` 128, **one start tick** (`checkpoint_check` calls `find_vulnerabilities` with its default
`start_offsets=(0,)`; the live player's "0,6,18,36" of `dec-robust` is not applied, see the decision below). Seed 1,
8 workers on a shared machine (load about 20 of 16 cores), the schedule of the earlier stored lines: narrow
`search park,the_rift --generations 6 --pop 8 --n-steps 3`, then `--wide --generations 8 --pop 8 --start-from
<narrow>`; once with the plain line (`--no-reserve`, as the earlier lines) and once with R(t) (`respect_reserve`, the
default). Every checkpoint of every evaluation reported here is complete (16 / 16 plans judged, not exhausted).

**Budget.** The previous stored lines (`meta+park+g8`, `meta+the_rift+g6`), adversary trajectory, recorded config
(plain line), main fc65b45; lives lost / tolerance (tolerance = table + the no-rush baseline's natural leaks):

| `vuln_forks` | park | the_rift |
|---|---|---|
| 64 | complete everywhere; 3 broken: r13 8/5, r18 8/5, r20 8/14 | r10 exhausted (1 risky armed set unjudged); 4 broken |
| **128** | complete everywhere; the same 3 | complete everywhere; 4 broken: r10 19/18, r18 0/5 (unresolved), r20 14/13, r22 15/8 |
| 192 | identical to 128 | identical to 128 |

A checkpoint uses 11-79 forks (the_rift r10: 79), the adversary trajectory 223 (park) / 385 (the_rift) forks in 12 /
15 s. 128 is the smallest of the three budgets complete on both maps and is now `EvalConfig.vuln_forks`. Cost of one
evaluation (three trajectories, summed worker seconds): 22-33 s with the plain line, 97-148 s with R(t) (its reserve
schedule forks every 10 s); the searches below ran at 15 (plain) and 3.4-4.1 (R(t)) lines per minute.

**Searches** (eco advantage = mean over the r13 / r22 / r30 probes of `cash + 20 x income`, line minus opponent;
"vs meta" = the adversary trajectory, "vs greedy" = the eco-greedy trajectory, the key's eco term is their mean; wall
time = both maps in one pool):

| Map | R(t) | Stage | Broken / violation | Eco adv. (vs meta / vs greedy) | Lives within | Wall |
|---|---|---|---|---|---|---|
| park | off | meta (start) | 4 / 8 | +579 (+1655 / -497) | 49 | |
| park | off | narrow `meta+park+g3` | 2 / 5 | +883 (+855 / +911) | 79 | 402 s |
| park | off | wide `meta+park+g7` | 2 / 4 | -1361 (-655 / -2067) | 58 | 508 s |
| park | on | meta (start) | 5 / 9 | -1473 (+244 / -3190) | 40 | |
| park | on | narrow `meta+park+g5` | 2 / 2 | -2802 (-793 / -4811) | 60 | 1452 s |
| park | on | **wide `meta+park+g4` (stored)** | **2 / 2** | -1210 (-278 / -2142) | 40 | 2325 s |
| the_rift | off | meta (start) | 6 / 16 | +2118 (+4198 / +37) | 48 | |
| the_rift | off | narrow `meta+the_rift+g5` | 4 / 305 (r18, r22 dead) | +681 (+2011 / -649) | 48 | 402 s |
| the_rift | off | wide `meta+the_rift+g8` | 4 / 9 | +278 (+2287 / -1731) | 79 | 508 s |
| the_rift | on | meta (start) | 5 / 155 (r22 dead) | -1168 (+54 / -2389) | 34 | |
| the_rift | on | narrow `meta+the_rift+g4` | 4 / 4 | +955 (+2978 / -1067) | 33 | 1452 s |
| the_rift | on | **wide `meta+the_rift+g6` (stored)** | **2 / 2** | -673 (+1021 / -2368) | 33 | 2325 s |

Per checkpoint, lives lost by the worst plan / tolerance (B = not held):

| Line | 4 | 8 | 10 | 12 | 13 | 15 | 18 | 20 | 22 |
|---|---|---|---|---|---|---|---|---|---|
| park, plain search, wide | 17/35 | 28/35 | 4/15 | 0/15 | 0/5 | 0/5 | 0/5 | 8/5B | 5/4B |
| **park stored (R(t))** | 21/35 | 4/35 | 1/15 | 18/32B | 6/14B | 0/5 | 0/5 | 0/5 | 0/0 |
| the_rift, plain search, wide | 1/35 | 23/35 | 6/18 | 17/15B | 9/13 | 0/5 | 7/5B | 7/5B | 5/2B |
| **the_rift stored (R(t))** | 13/35 | 0/35 | 3/18 | 0/15 | 0/5 | 0/5 | 0/13 | 10/20B | 4/4B |

Breaking plans of the stored lines: park r12 `8xZebraSpaced1+8xPinkSpaced1|allout|boost:first` (armed Boost + Red
Hot Spikes), r13 `3xZebraSpaced1+c+r|allout|boost:first` (armed Boost + Red Hot Spikes + target Strong); the_rift r20
`1xBFBSpaced1+1xCeramicSpaced1+c+r|allout|boost:first`, r22 `3xBFBGroup1|allout|boost:first`. All four fail below
the printed tolerance: the printed number adds the whole baseline's natural leaks, while the finder allows a plan only
the leaks before its horizon ends (M1), or the fork is unresolved (M2); each counts 1 in the violation. Wall times
include R(t)'s reserve forks; R(t) searches cost about 4x the plain ones.

The stored lines (the better key per map; the plain search's best is in `meta.compared.plain`): park `meta+park+g4`
(eco from round 0, keep $200 from round 22; Bloonchipper on book slot 1, Apprentice slot 2 at round 1); the_rift
`meta+the_rift+g6` (eco keeps $50 from round 12, off in 13-14, back from 15; Apprentice on slot 3). With R(t) on, both
maps reach 2 broken / violation 2, against 2 / 4 (park) and 4 / 9 (the_rift) for the plain search: the reserve buys the
mid-game holds, and the eco cost is on the eco-greedy side (-2142 / -2368). Neither line is feasible; the late
breaks (park r12-13, the_rift r20-22) are where the next search should push (more generations: both wide searches
were still improving at generation 6-7). Income at r13 / r22 of the stored lines with and without R(t) was not
measured (the evaluation runs were stopped by the coordinator under docs/AGENT_RULES.md); the meta line's numbers
are the table "Eco cost of R(t) with the cap" below. `meta.previous` keeps every replaced line (nested, oldest
innermost) and, for the lines replaced here, their complete re-judgement per budget (`previous.rejudged`).

**Other competitive maps (offside, shipwreck, hydro_dam): not searched.** A narrow R(t) search was started and
stopped after 4 generations on the user's instruction (one map at a time, docs/AGENT_RULES.md); nothing is stored.
Its start evaluations (meta line, R(t), complete judge): offside 7 broken / violation 164 (r4 already breaks), eco
-5406; shipwreck 6 / 17, eco -3984; hydro_dam 6 / 9, eco -5493. The planner falls back to the meta line there.

**Start offsets (decision, 2026-10-19).** The stored lines are judged at one start tick. The live player
(`SearchConfig.threat_start_offsets` "0,6,18,36") and `checkpoint_judge` judge a hold over four start ticks, so the
planner searches against a weaker adversary than the live check uses. Recommendation: give `EvalConfig` the same
offsets and re-search in the next planner wave, after measuring the complete budget with offsets (exhaustive offset
forks cost 3.0-7.3x the one-tick forks on the `bench_robust` boards, so 128 will not finish; expect several hundred
forks per checkpoint and R(t) evaluations of several minutes); not done here (no evaluations in this wave).

**History (one paragraph).** The 2026-10-18 lines (belief bound, 10 % tolerance, `vuln_forks` 32) broke 6 checkpoints
on both maps (8.3). Re-searched on 2026-10-19 under the lenient model and the leak table (plain line, 32 forks), park
recorded 2 broken / violation 4 and the_rift 0 broken ("feasible"); the correctness review (B1) showed three of those
holds were exhausted reports read as held: with complete reports (128 forks) and every `dec-fixes` / `dec-trigger` /
`dec-cashfix` change, park broke 3 (r13, r18, r20) and the_rift 4 (r10 19/18, r18, r20, r22), the table "Budget"
above. Those lines and their recorded evaluations are in `meta.previous` of the stored files.

**Eco cost of R(t) with the cap** (meta line played with the checkpoint reserve, `EvalConfig(respect_reserve=True)`,
against the eco-greedy opponent; the line's income at rounds 13 / 22; `lenient uncapped` =
`cash_preset="lenient:reserve_cap_frac=none:reserve_cap_rounds=none"`):

| R(t) | park income r13 / r22 | the_rift income r13 / r22 |
|---|---|---|
| none (plain line) | 557 / 716 | 577 / 723 |
| **lenient, capped (default)** | **500 / 627** | **530 / 546** |
| lenient, uncapped | 466 / 567 | 475 / 602 |
| worst case (before) | 399 / 399 | 457 / 461 |

The worst-case row reproduces 8.2 exactly (eco frozen from round 8). With the lenient model and the cap, R(t) costs
57-89 income on park and 47-177 on the_rift instead of 160-317 / 120-262; the cap itself is worth 34-60 income on
park and 55 at the_rift's round 13 (the_rift r22 is lower with the cap than without: one seed, not analysed). The
freeze test (meta vs eco-greedy, park, to round
16) sees no eco freeze at all with the default and 3636 ticks (more than a round) with the worst case.

### 9.6 Typed estimate: the opponent-type prior (2026-10-23, branch `train-optype-hooks`)

(The plan, `docs/training/G4_STAGES45_PLAN_2026-10-23.md` §3.5 (a) / §4.6, calls this "§9.5"; 9.5 was already the
planner results, so it is 9.6.) The worst-case threat model buys defence that a constantly ecoing opponent never
tests (§6, the latency evaluation). With a behaviour's `optype.enabled` + `optype.bounds`, the cash model's estimate
takes the opponent-type posterior (`decision/optype.py`, `docs/training/OPTYPE.md`): `OpponentCashModel.estimate(...,
type_posterior=)` computes the estimate once per **plausible** type (`p_t >= optype.floor`, 0.15; the top type when
none; plus `eco_rusher`, today's preset, when the plausible types hold less than `1 - floor`) under `bounds.json`
`by_type.lenient[t]` (version 4: `rush_income_mult`, `bank_frac`, `bank_k`, `bank_k_full`) and returns the
**maximum**: the most cash any plausible opponent holds.

* **Visible cash (§9.0, the design of record) is kept.** Measured "now" is the shown value for every type (the live
  finders' cash never moves); ahead of a checkpoint a type's projection is its `bank_frac` x every payout until then,
  at most every payout (today's measured projection), so the prior can only lower the projection ahead, and only when
  every plausible type banks less than all of it.
* **Hidden cash** (the interval side): the whole estimate under the type's overrides (rush cap, banked share,
  banking regime); a rusher type may raise it, never above the worst case.
* **Invariants** (`tests/decision/test_optype_hooks.py`): never below the belief's `lo` nor the measured cash, never
  above the worst case; a uniform posterior or `floor = 0` on the measured path, and any posterior when every
  `by_type` entry is today's, give today's estimate exactly (today's object is returned whenever the maximum equals
  it; else `CashEstimate.type` names the type, `parts` gains `type_floor`; `regime` is untouched, so the signatures
  that parse it are unchanged).
* **Wiring**: the player updates the posterior once per threat think and sets `belief.type_view`; `live_estimate`
  (memo key + the view) serves every live consumer the same typed number; the checkpoint schedule gets a
  `bounds.TypedCashModel`. `by_type` lives beside `presets`, so the preset hashes (champion 0, the decision log's
  `opponent_model_hash`) are those of version 3; a typed run is identified by its behaviour hash (the `optype.*`
  params) and the decision record's `optype` group (typed vs untyped cash per record).
* **Gate**: held-deaths of the typed candidate `t1` = 0 against `br` (plan §5.2 step 6); the alternative arm without
  `optype.bounds` (order and compute only) answers the plan's §8 Q3 if the user prefers it.
