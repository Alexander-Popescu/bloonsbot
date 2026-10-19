# Architecture review of the decision layer (2026-10-19, main e698001)

Scope: `bloonsim/decision/`, `bloonsim/eval/`, the Observation and the fork executor, read against the product
vision (an always-on kill / vulnerability check as the primary driver, scripted play only as a prior, lenient and
tunable opponent bounds, real-time reaction, more eco preferred, early leaks acceptable) and, per the user's decision
during this review, with **live play against real players as the primary deployment**: perception -> Observation ->
finders -> actuator with real latency; the headless player is its test harness. Measurements are taken as recorded in
`docs/decision/DESIGN.md` and `docs/simulator/PERFORMANCE.md`; nothing was run. Severity: **blocker** = the vision
cannot be reached with this in place; **important** = measurable strength or correctness at stake; **nice** = hygiene.
## Executive summary

1. The player is still the `meta` script with two searches bolted on: `SearchPlayer(LineMixin, ScriptedPlayer)`
   runs the scripted rushes, build order, eco and reactive-defence alert on every decision; the finders only veto or
   insert orders (`player.py:95`, `:299-310`). "No scripted play" is not met; the kill finder is gated by
   `kill_min_cash` and ran on 2 of 20 rush events in the reference match (`DESIGN.md:606-607`).
2. Between rush events everything is timer-driven (threat 4 s, kill 3 s, checkpoints 10 s) with skip signatures;
   the event path is the only "constant" check and it costs a full think (11-24 dependent forks, 0.25 s on the pool).
3. The measured result matches the structure: against the best-response opponent the defaults lose 12-28 and turning
   the vulnerability finder off is +137 Elo (`DESIGN.md:745-760`); vs meta it is +49 (ce65c68). The finders as wired
   are a net cost, mostly through eco pauses and fix purchases, not a net gain.
4. The fork machinery (strict native forks, pool, consumption-counted budgets, identical results on any worker count)
   is sound and is the right foundation; what is missing is a resumable search with a verdict cache, not more speed.
5. The lenient cash model is a reasonable point estimate but `sends_seen_lower` treats the opponent's own rush as an
   eco send (ZebraGroup1 carries +6 eco), which lowers their cash exactly when they rush; the fit from priors uses a
   truncated distribution and a dimensionally arbitrary `bank_frac`; half the parameters are not identifiable.
6. The planner searches a re-timed `meta` build (steps cannot change) and re-plans in match with two operators; it is a
   tuner of the prior, not a planner over the finders' verdicts.
7. B4a holds (static audit + guarded match), determinism holds (tested on 0/1/3 workers); the leaks are of authority:
   a swallowed exception silently drops the bot to the script, and four separate paths buy defence.
8. Roughly a third of the package is legacy with a live switch (`search.py`, `executor.py`, `opponent.py`, three
   presets, a second tolerance rule, a second kill-order format) and should go.
9. **The whole fork path is headless-only.** Every think builds its fork base from `match.state`
   (`belief.py:700-703`); the searches are off without a bound match (`player.py:223-224`); `own_field_sends`, the
   input of the reaction policy, the rush detector and the send inference, is filled from engine events and is `()`
   from perception (`DESIGN.md:710-711`). Live, this player is the `meta` script. Section 0 lists what only works
   headless; the fix is one state constructor from the Observation that the headless harness uses too.
10. Recommended order: (0) the Observation-to-state constructor and the live-latency model, (1) anytime finders with a
    signature cache and a confirm fork, (2) turn the player inside out (finders decide spend, line is a prior), (3)
    kill curve "cheapest kill at cash C", (4) fix the cash model's eco cap and fit, (5) delete legacy, (6) re-run B5
    vs `br` after each step, now also on perceived Observations. Questions for the user are at the end.

## 0. Live play as the primary deployment: what only works headless

The live loop (ROADMAP Phase E) is perception at 10 Hz (`screen/live.py`, end-to-end 108-144 ms, `ROADMAP.md:544-547`)
-> `Observation` -> `SearchPlayer.act` -> `actuator.AsyncExecutor` (click-to-verified 171 ms mean, `ROADMAP.md:539-543`).
Nothing under `bloonsim/decision/` has run on a perceived Observation (E7 is open, `ROADMAP.md:552-554`). Against that
deployment:

**0.1 (blocker) The fork base is the match's true state.** `_belief()` -> `belief_from_match(match, ...)` ->
`build_belief(match.state, ...)` (`player.py:320-323`, `belief.py:644-703`): a scrubbed clone of the authoritative
state, with the opponent's hidden items replaced by estimates but *everything else exact*: tower positions, tiers,
targeting, cooldowns, statuses, projectiles, bloon positions and health on both tracks, both send queues, round timers.
There is no constructor `MatchState <- Observation`. Live there is no match object, so there is no fork base, so
there is no finder. The B4a audit permits exactly this dependency (the gateway is privileged, `test_decision.py:199-201`).
The only correct structure is: `state_from_observation(obs, belief, gd) -> MatchState` (towers from the perceived
board with default targeting and fresh cooldowns, bloons from the perceived tracks with full health unless damage is
visible, queues from our own sends and `own_field_sends`, timers from the HUD round clock), used by **both** the
headless player and the live one; `match.state` stays only in `audit_from_match`. The headless harness then measures
the modelling error of that constructor (fork verdict from the reconstructed state vs from the true state, per
position) instead of hiding it. This is the single largest live-readiness item and it is also what D9 / E7 need.

**0.2 (blocker) `own_field_sends` is engine-fed.** It is derived from the queue head and `SEND_STARTED` events
(`observation.py:289-353`) and the screen perception leaves it empty (`DESIGN.md:710-711`). It is the sole input of
the reaction trigger (`reactions.py:512-524`), the rush detector (`reactions.py:621-644`) and the send inference
(`DESIGN.md:231-240`). Live, nothing fires and the cash bound never tightens. The perception side has a bloon detector
(recall 0.956, type 0.993, `ROADMAP.md:527-531`); the decision side must accept a per-frame list of (bloon type, route
distance, camo/regrow) on our track and derive waves from it with missed detections tolerated. The current inference
assumes one observation per tick and exact spawn ticks (`DESIGN.md:231-233`, "with observations every 6 ticks ... the
lower bound is then soft"); at 10 Hz with 4 % misses it needs a tolerant matcher (the `certain` flag exists,
`sendinfer.py:140`, but the natural-schedule subtraction is exact-tick).

**0.3 (blocker) `searching` requires a bound match** (`player.py:223-224`): without one the player is "exactly its base
strategy" (`player.py:5-7`, `test_decision.py:149`). The live runner cannot bind a match. The flag must become "a
fork base can be built".

**0.4 (important) Zero view latency everywhere.** The belief's `latency_s` is 0 (`belief.py:247`), the opponent's
field is read authoritatively (`DESIGN.md:667-669`), the harness has no lagging mirror (`DESIGN.md:815-818`), and the
modelled latencies are the think's alone (`latency_ticks` 30, `rush_latency_ticks` 12, `config.py:22,180`). Live the
loop is perception (~130 ms) + think + actuation (~170 ms) ~ 20 ticks before a reaction lands, and the opponent's
field is a network mirror a few ticks old (`DESIGN.md:896`). The forks must stamp our reactions with the real
perception + actuation delay (`react_stamp_ticks`, 0 today, `config.py:148`) or the B3 identity "fork == play" is
false live, and the belief's `latency_s` must be the measured E6 value so purchase windows and stale sells widen.

**0.5 (important) Exact opponent state leaks into the forks beyond cash.** Opponent tower targeting and bloon health
are not scrubbed (`DESIGN.md:667-668`); opponent power trackers are replayed exactly from activation banners
(`DESIGN.md:659-663`), which is fine only if banners are perceived; opponent lives are `EXACT` from the HUD
(`DESIGN.md:655-658`, "verify in-game"); the bot's own send queue capacity reads `opponent_board.incoming_sends`
(`scripted.py:1050-1055`), a field perception may not have. The kill finder's robust/fragile verdict rests on their
sell-and-upgrade from the cash estimate (`belief.py:655`): one wrong tier in a perceived tower changes it. None of this
is tested with noise: "belief / model noise: no hook" (`DESIGN.md:815`).

**0.6 (important) The evaluation harness is headless by construction.** `bloonsim/eval` runs `MatchJob`s with native
observations and exact state (`DESIGN.md:723-727`); the planner's `play_trajectory` binds a `_MatchView` of its own
rollout (`DESIGN.md:1159-1164`). Every strength number so far is for a player that cannot exist live. After 0.1 the
harness should run the bot through `state_from_observation` on Observations degraded by the measured perception
error (misses, type confusion, position noise, latency) as the default, and the exact path only as the oracle.

**0.7 (nice) Pool start-up and first-think costs** are paid once per process (0.15-0.3 s, first think 1.3 s compiling
the map's tables, `DESIGN.md:483-484`, `:505-506`); live, prewarm at match start. The modelled fork rate of section 2
must be the live machine's, measured with perception running on the same cores (`ROADMAP.md:530-531`: 70-120 ms
detection CPU per side).

## 1. Does the structure serve the vision?

**Finding 1.1 (blocker). The scripted layer decides most of the game; the finders are overlays.**
`_act` runs the belief, the reaction policy, the event, the thinks, then the base plan in scripted order: defence
orders, kill orders, scripted rushes `_rush` (`player.py:303`), scripted build `_build` (`:305`), scripted eco `_eco`
(`:309`), bananas (`:310`). The scripted reactive-defence alert still runs (`player.py:290` -> `scripted.py:989-1015`)
and pauses eco on its own leak/danger rule (`scripted.py:1093`), a third reaction system next to `ReactionPolicy` and
`_defence_orders`. `SearchConfig.base_rushes` defaults to True (`config.py:20`), so the default bot sends `meta.json`'s
scheduled rushes; only the `planner` preset drops them (`config.py:215`). The docstring says it: "a scripted plan
steered by fork-rollout searches" (`player.py:1`).

**Finding 1.2 (blocker). The kill check is gated, periodic and cash-gated, not constant.**
`_kill_step` runs when `obs.tick >= _next_kill` (3 s) and `cash >= kill_min_cash` (300) and the signature changed
(`player.py:428-432`, `config.py:63,70`); the threat think every 4 s with up to 3 skips (`player.py:388-392`,
`:822-837`). A rush event forces both (`player.py:383-387`, `:427`). Between events nothing watches the opponent's
board for a kill that opens when they sell or when our cash crosses a threshold inside the 3 s window; the signature
buckets cash in 15 % steps (`player.py:848`), so a kill that needs 5 % more cash is seen one period late. The meta
base plan spends the cash first, hence 2 of 20 events had a kill think (`DESIGN.md:606-607`).

**Finding 1.3 (important). Where scripted behaviour decides outcomes today.** (a) scheduled rushes (`base_rushes`);
(b) eco cadence, `eco_reserve`, `min_eco_per_dollar` from `meta.json` through `ScriptedPlayer._eco`
(`scripted.py:1085-1124`), only displaced by `Planner` reserves; (c) the build order and its round triggers: the
finders may pull steps forward (`planner.py:1079-1087`) but never choose a different tower; (d) the reaction catalogue
is built from the base script's power policies (`keep_one_until_round`, `emergency_lives`,
`ReactionConfig.from_script`, `player.py:520`); (e) `kill_min_cash`, `threat_from_round`, `kill_from_round`; (f) the
defence candidate generator is "next plan steps, one upgrade, one new tower at the best coverage spot"
(`player.py:1086-1143`), a scripted menu.

**Finding 1.4 (important). The measured effect is negative.** `DESIGN.md:745-760`: vs `br` the defaults 12-0-28, Elo
-147; `vuln_finder=0` 27-0-13, pair Elo +137 [+23, +251]; vs meta (ce65c68) `vuln_finder=0` +49 [-47, +145]. The
vulnerability finder's armed sets, eco pauses while "responding" (8 s window, `reactions.py:456-460`,
`player.py:294-309`) and fix purchases cost more than they save against a kill-finder opponent. This is the central
fact the next design must answer: a defence verdict is only worth acting on when the action is cheaper than the leak.

**What has to change for the finders to be the primary driver.** The decision per tick must be a spend decision
owned by the decision layer: `kill now | buy the hold | save toward a kill | eco | line step`, each justified by a
finder verdict and the line's window as the prior for the last two. Concretely: `SearchPlayer` stops inheriting the
decision from `ScriptedPlayer` (keep its actuation helpers: spots, send costs, queue capacity, step bookkeeping);
`_rush`, `_powers`, `_update_alert`/`_alerted` leave the decision path; `base_rushes` defaults to False; the kill
finder gets a cash curve (section 5) so the bot can decide to bank for a kill; the vulnerability finder's "needs a
fix" becomes "the cheapest hold costs X, the leak costs Y lives at tolerance T" and the planner chooses.

## 2. Think cadence and verdict reuse

Numbers: a 30 s fork 22-37 ms (r13) / 50-113 ms (r22) per core; 6-9 forks per 0.1 s on 16 workers
(`DESIGN.md:470-479`); a think is 11-24 dependent forks, 0.19-0.46 s on the pool, 0.6 s in-process; the event
re-check 44-169 ms p50 on 8 workers (`DESIGN.md:592-598`); the modelled event latency 12 ticks is below the measured
p90 (`DESIGN.md:622-623`), so in-process evaluation is optimistic about reaction speed.

**Judgement of the options.**
* *Incremental re-verification* (reuse a verdict while the relevant state is unchanged): necessary. Today the only
  reuse is whole-think skipping by signature (`player.py:822-855`); a single changed tower throws away 24 verdicts.
  Alone it is not enough because the search still has to advance between ticks.
* *Anytime search with a running best*: the right frame (`DESIGN.md:198`, `:514` already name it). Its risk is
  determinism: "what has arrived by this tick" depends on wall time. The device that solved the same problem for
  latency applies: a modelled rate.
* *Coarser-then-finer plans*: already present (level ordering, binary refinement, `killfinder.py:603-622`). A
  short-horizon pre-screen would not help: the expensive forks are the unresolved ones, which need more horizon.
* *Worker-side persistent sessions*: an implementation detail of the first two (the base is 40-53 KB, 2 ms; already
  sent once per think). Keeping a session open across ticks is required, but buys nothing by itself.

**Recommendation: persistent anytime finders with a signature-scoped verdict cache and a confirm fork.**
1. One long-lived search object per finder per match (`KillSearch`, `VulnSearch`) holding: the lattice (re-enumerated
   when its inputs change), a verdict cache keyed by `(plan.key, reaction_set_key, sig)`, a running best (cheapest
   robust kill; worst unheld plan + cheapest holding set), and an open pool session whose base is rebuilt only when
   `sig` changes.
2. **Invalidation rule.** `sig_kill` = (both rounds, opponent towers as a sorted tuple of (type, p1, p2, targeting),
   opponent lives // 10, opponent cash estimate in log-1.25 buckets, opponent power readiness per power (uses left,
   ready / not), our Bloon Boost readiness, round phase = ticks since the opponent's round start // 120). `sig_vuln`
   is the mirror plus the waves on our track (`own_field_sends` not yet finished) and the opponent's boost window.
   Our own cash is not in the verdict key (it selects plans, it does not change a plan's verdict); it keys the lattice.
   Any component change empties that finder's cache except the dominance inferences, which stay heuristics as today.
   Because the exact simulator's verdict also depends on things not in the key (natural bloons' positions, RNG
   streams), every verdict acted on (a kill order; an arming that drops a reaction) is **re-forked once on the
   current base before the action goes out** (one fork, 20-110 ms). This is what makes the cache safe to be a
   heuristic; the kill order today applies `latency_ticks` later with no re-check (`player.py:918-925`).
3. **Scheduling.** Each decision tick: refresh the sigs from the Observation (microseconds; the current signature
   code already does it), consume arrived records, top the in-flight set up to the worker count in prior order (kill:
   next unpruned plan or the robust re-check of an arrived kill; vuln: next plan, or the next reaction set of the worst
   unheld plan, or the verification of the current armed set), publish the running best. Budget = forks per tick;
   there is no 24-fork think. On an event the new wave changes `sig_vuln`, the field plan goes to the front, the
   in-flight kill jobs are cancelled (section 3).
4. **Determinism.** In the simulator the search consumes exactly `fork_rate_per_tick` records per decision (blocking
   until they exist), the modelled throughput; live play consumes what has arrived. Same contract as `latency_ticks`
   (`DESIGN.md:713-718`); evaluation stays wall-time independent, and `fork_rate_per_tick` is a measured number
   (6-9 at 16 workers) rather than a guess.
5. **Data from the engine.** Nothing new is strictly needed: every component of the sigs is in the Observation
   (`observation.py:114-135`). `Rollout.state_hash` (`rollout.py:500-508`) is a whole-state hash that changes every
   tick and cannot serve. Two cheap natives would help: `Sim.side_signature(side)` = 64-bit hash of (towers, tiers,
   targets, positions, power trackers, send queue) and `Sim.round_phase(side)` = (natural bloons alive, their RBE);
   together they make the sig a few microseconds and give the "phase" component something better than a time bucket.

Expected effect: after a sig change the first 24 kill plans are covered in about 0.3 s on 16 workers and from then on
only the delta is re-forked; both finders have a current verdict on every tick; the event path becomes "cache
invalidated by the wave, field plan first" instead of a 0.25-0.8 s think.

## 3. Budget and executor design

**3.1 (nice) `CycleBudget` is off by default and the priority rule has a dead input.** `fork_cycle_forks/ticks` are 0
(`config.py:165-166`), so `CycleBudget` never caps anything in the default; `think_order` takes `at_risk` and deletes
it (`forkpool.py:783`); three modes (`auto|kill|vuln`) for a two-element order. With anytime finders the cycle budget
becomes the per-tick rate and the order becomes a job priority, so this code can go rather than be fixed.

**3.2 (important) The "kill first when the last kill think was robust or fragile" rule is wrong for the vision.**
`_kill_hot` is set on `fragile` too (`player.py:505`), but a fragile kill is never sent (`killfinder.py:593-601`): it
pre-empts the survival check for a plan that cannot be acted on. On an event the order is vuln then kill
(`forkpool.py:779-780`), which is right. Replace with: field plan (if a wave is on our track) > confirm fork of a
pending action > kill lattice when a robust kill is cached or our cash crossed a plan's cost > vuln lattice > kill
lattice. Priority by what can change an action this tick, not by what the last think found.

**3.3 (important) No cancellation of obsolete forks.** `_close_session` drops queued jobs but a running speculative
fork runs to completion (`forkpool.py:609-619`, counted at `:578-581`); 33 % of jobs were never consumed at 16 workers
(`DESIGN.md:489-491`). An event cannot pre-empt a 100 ms kill fork on each worker. The worker loop already steps in
chunks bounded by the next event (`killfinder.py:363-371`, `vulnfinder.py:363-371`); a cancel flag polled between
chunks (a pipe message `("cancel", seq)`) is cheap and lets the event path start immediately.

**3.4 (important) No per-fork upper bound.** A BFB/ZOMG fork on Park is 87-113 s simulated (`DESIGN.md:106-107`) at
16-49 k ticks/s late, i.e. 2-6 s of one core, and escalation doubles it (`killfinder.py:331-342`). `room()` gates by
the think's budget but one fork can consume it. Cap each fork's `end_tick` at a per-plan maximum (the plan's spawn
span plus a fixed tail), mark the rest unresolved, and escalate only plans that matter (the current best candidate).

**3.5 (nice) Over-engineering.** Two executors live in the player: the legacy `InlineExecutor` (`player.py:195-196`)
for `reserve_schedule` and legacy checks, and `_forks` (`:198-201`) for the finders. `fix_with_reactions` builds a
fixed candidates x threats grid (`vulnfinder.py:744-759`) that duplicates what `buy:` reactions in the catalogue
already express (`DESIGN.md:306`). Speculation `followups` are per-finder closures recreated per think
(`killfinder.py:511-521`, `vulnfinder.py:525-539`); with a persistent search they become the search's own queue.

## 4. Belief and bounds

**4.1 (important) `sends_seen_lower` counts the opponent's rush as an eco send.** `_eco_cap` takes the latest certain
wave with `eco_hi > 0` and caps their cash at `income x (payouts since its earliest purchase + 1)`
(`bounds.py:235-246`). Rush sends carry positive eco (`ZebraGroup1.bloonset`: IncomeChange 6; only MOAB-class is
negative, `MOABGroup1.bloonset`: -56). So the first zebra wave of a rush caps the estimate of what they still hold to
about one payout of income. Two consequences: the vulnerability re-check on an event enumerates their remaining
lattice from a cash near zero (`player.py:730-734`), and the kill finder's defender gets that cash for sell-and-upgrade
(`belief.py:655`), so "fragile" (a reaction saves them with the estimate plus slack, `DESIGN.md:1228`) turns into
"robust" precisely when they are mid-rush. The cap should apply to waves with `eco / cost` above an eco-send threshold
(the lattice's `min_eco_per_dollar` idea), and never to a wave inside a detected rush cluster.

**4.2 (important) Fit from `OpponentPriors` is not identified for most parameters.** `from_priors` sets
`rush_income_mult = p75(cost / income_before)` and `bank_frac = p50 / 7` (`bounds.py:135-151`). The dataset's rush
definition keeps only clusters costing >= max(250, 1 x income) (`dataset_tables.py:156-157`), so `cost / income` is
truncated below 1 and its p75 is biased up; `bank_frac = median rush / 7 payouts` assumes every rush was banked
within one round, a unit conversion, not a fit. The table has `cash_before` (`dataset_tables.py:184`, `cost_over_cash`
at `:469`): `cash_before / income_before` at the rush is the quantity `rush_income_mult` actually models and is
available; use it. Not identifiable from the planned data at all: `income_pos` (a property of our interval, not of
humans), `slack_frac` (manual by design, `DESIGN.md:1272-1274`), `horizon_rounds`, `powers`, both `reserve_cap_*`
(bot-side policy). State that in `bounds.json` so nobody "tunes" them from matches. `p_rush(round, income, cash)` is the
one prior that would make the estimate conditional on opponent type (a banker's cash grows while they stop eco) and
nothing reads it (`DESIGN.md:916-917`).

**4.3 (important) One preset for every opponent.** A lenient point estimate is right for the common case; the vision's
"check your own vulnerabilities" against a banking opponent needs the worst case at the checkpoints the opponent is
visibly banking for (no eco sends seen for k payouts, cash lower bound rising). The ingredients exist (`cash().lo`,
`sends.waves`, `p_rush`); the model should switch to the bound when the evidence says "banking", instead of one
preset per match.

**4.4 (nice) `wealth()` equals `cash()` when cash is hidden** (`belief.py:489-495`), so the `estimate` mode's "spending
power" distinction is inert in the simulator's default visibility; fine, but the docstring promises more.

## 5. Planner and lines

**5.1 (important) The searched object is a re-timed script.** `replace_line` requires the same steps
(`lines.py:293-302`); the mutation operators move triggers, reserves, windows and book slots (`DESIGN.md:1070-1074`);
the build order of `meta` is never questioned. The in-match `Planner.on_unsafe` has two operators: pull steps forward,
hold eco (`planner.py:1064-1109`). This is a tuner of the prior. It is a reasonable prior generator (opening and eco
cadence per map) and should stay as that.

**5.2 (blocker) No "save for a kill" decision exists.** The kill finder answers "kill now with cash now + one payout"
(`kill_horizon_s` 2 s, `config.py:64`); the legacy `kill_save_horizon_s` is 0 (`config.py:75`). The vision's constant
"would any rush knock them out" needs the curve K(C) = cheapest robust kill at cash C for C above our cash, so the
planner can compare "eco now" with "bank N payouts and kill" (and the vulnerability side can see the same curve for
the opponent). The lattice already enumerates from any cash (`rushes.py:330`); forking the cheapest plan at each of 2-3
cash levels above ours is 2-3 forks per sig change.

**5.3 (important) Planner as a re-planning loop over the finders' verdicts.** Yes, with the line as prior: per tick
`kill if cash >= K(cash) | buy the hold if cash < R_now and the leak exceeds tolerance | save if K(C) - cash <= N x
income and their best buy within N payouts does not close it | else eco or the line's next step per the window`.
`R_now` is the cheapest `buy` reaction that holds (the vuln finder already computes `held_by`), R(t) is the capped
checkpoint reserve (`checkpoints.py:298-320`). This removes `DefenceOrder`, the fix grid and `on_unsafe` as separate
mechanisms.

**5.4 (nice) Score order.** `(broken, violation, -eco_adv, lives_within, -win_rate)` (`planner.py:263-267`) follows
the user's words (eco above tolerated leaks). Two caveats: `eco_adv` is `cash + 20 x income` at three rounds against
two scripted opponents on one seed (`DESIGN.md:1010-1013`), a single exchange rate with no variance; and `violation`
sums lives without a round weight (a 5-life break at r22 and at r8 count the same although the tolerance table says
they are not the same). Acceptable for a constraint solver over a prior; not a strength measure.

## 6. Separation and testability

**6.1 (good, keep; one gap) B4a is enforced** by an AST audit and a guarded match handle (`test_decision.py:175-262`);
the gateways are two functions (`belief.py:697-709`). Determinism on 0/1/3 workers and on rush events is tested
(`test_forkpool.py:100`, `test_rush_reactions.py:395`); budgets are counted on consumption (`forkpool.py:381-400`).
The gap: B4a guards *information* (nothing hidden is read) but not *structure* (the forks still need the match
object, section 0.1). After `state_from_observation` the audit should forbid `match.state` everywhere but the audit.

**6.2 (important) Silent fallback to the script.** `_act` catches every exception but `ForkPoolError` and continues
with the base plan (`player.py:276-282`). A bug in a finder turns the bot into `meta` with one line in `orders`. For an
always-on player this must be a hard failure in evaluation and a loud degraded mode live.

**6.3 (important) Four paths buy defence, two send kills.** `DefenceOrder` from a fix (`player.py:908-912`), checkpoint
defence orders (`:1229-1233`), `Planner.on_unsafe` line edits (`planner.py:1079-1087`), `buy:` reactions in the
policy (`DESIGN.md:306`), plus the scripted alert's `_alert_step` (`scripted.py:1017-1037`). Kill orders come as finder
plans or legacy `KillReport`s and `_apply_due` branches on `hasattr(rep, "best")` (`player.py:918`). Every extra path
is a place where two of them buy the same tower or pause eco twice.

**6.4 (nice) Hidden couplings.** The forks model the decision period as the last observed tick gap
(`player.py:529-531`, `_dec_period`), so under the harness's period jitter the fork's reaction ticks and the live ones
diverge (the B3 identity is proven at a fixed period only). `early_submit` hands reactions to a live runner before
the think (`player.py:266-270`) while the fork copy stamps them with `react_stamp_ticks` = 0 (`config.py:148`): live,
the fork's defender reacts earlier than the real one will; feed the measured actuation delay (E6) into
`react_stamp_ticks` before any live run. `_field_plan` reads `self.model.activations` through `getattr`
(`player.py:686`): fine, but it is the belief's private list.

**6.5 (nice) Wall time.** Only recorded (`ThinkRecord.wall_s`, `rush_events`), never read by a decision; the pool's
`timeout` raises a hard error (`forkpool.py:565-567`), never a different decision. Correct.

## 7. Simplification

Delete or fold, in this order (each is a mechanical change with tests to drop):

* `decision/search.py` (`threat_check`, `fix_search`, `kill_check`), `decision/executor.py` (`InlineExecutor`,
  `PoolExecutor`, its `Rollout`) and the legacy branches they feed (`player.py:393-418`, `:459-469`, `:926-933`,
  `checkpoints.py:365-374`); presets `legacy_kill`, `legacy_threat`, `fast` (unmeasured), `br:legacy`,
  `GreedyKillFinder` (`eval/killfinder.py:82`). Keep `worst_case` only as a `bounds.json` preset.
* `decision/opponent.py` `OpponentModel` and `SearchConfig.belief="ledger"` (`config.py:99`): the interval belief
  is a tested drop-in (`belief.py:232-236`).
* The second tolerance rule: `vuln_tolerance_frac`, `threat_tolerance_frac`, `leak_tolerance_lives=""`
  (`bounds.py:317-324`, `config.py:40,122`); one table, one parser, one `tolerance(round, lives)`.
* `SearchConfig` fields that only the deleted paths read: `threat_horizon_s`, `threat_variants/boosted`,
  `kill_variants/boosted`, `kill_lives_margin`, `kill_refine`, `kill_save_horizon_s`, `opp_cash_margin/abs`,
  `kill_finder_margin`, `kill_finder_assume_ready`, `fork_cycle_*`, `fork_priority`, `react_default`, `strip_other`.
  Today 90 fields; the anytime design needs about 35.
* Two reaction systems and the scripted alert: `ScriptedPlayer._powers`, `_update_alert`, `_alerted`, `_alert_step`
  leave `SearchPlayer`'s path (they stay for scripted opponents).
* Four defence-buying paths -> one purchase proposal verified by the vulnerability finder (5.3); two kill-order
  shapes -> `KillOrder` from a finder plan only.
* `fix_with_reactions` -> `buy:` reactions in the catalogue with the finder's budget.
* The rush-event record bookkeeping in `player.py` (`_pre_wave`, `_event_rec`, `_record_of`, ~120 lines) -> a trace
  module fed by events, out of the decision path.
* `CycleBudget`, `think_order`, `cycle_log` -> replaced by the per-tick fork rate and a job priority (section 2).

## Prioritised recommendations

0. **`state_from_observation` and the live-latency model** (section 0). The one fork-base constructor, used by the
   headless player too; `searching` = "a base can be built"; `own_field_sends` from a per-frame bloon list with a
   tolerant wave matcher; `react_stamp_ticks` and `belief.latency_s` from the E6 measurements; a degraded-Observation
   mode in the harness (misses, type confusion, position noise, lag) as the default evaluation. Effect: the finders
   exist live, and every number from then on is about the deployable bot. Size: large (the constructor touches every
   field a fork needs); the matcher and the latency fields are small. Everything below is built on it, so it goes
   first, in parallel with (1).
1. **Anytime finders with a signature cache and a confirm fork** (section 2). Effect: both verdicts current on every
   0.1 s tick on the pool; the event path drops from a 0.25-0.8 s think to one field fork; verdicts acted on are
   never stale. Size: a new `search` object per finder (reusing `find_kill` / `_find_vulnerabilities` bodies as the
   job order), session kept open, `fork_rate_per_tick`, cancel message in `forkpool.py`, per-fork tick cap. Large
   (the biggest item here), but it replaces `CycleBudget`, `think_order`, the think timers and the skip signatures.
2. **Turn the player inside out** (sections 1, 5.3, 6.3): the decision layer owns the spend decision; `ScriptedPlayer`
   provides actuation only; `base_rushes` off; one purchase path; one kill path; no silent fallback. Effect: this is
   the step that makes "no scripted play" true and makes the B5 numbers mean something. Size: medium-large; mostly
   deletion plus one `decide_spend` function.
3. **Kill curve K(C) and the save-for-kill decision** (5.2). Effect: the always-on win condition includes "bank two
   payouts and win", the single largest strength lever the vision names. Size: small on the finder (2-3 extra forks per
   sig change), small on the planner once (2) exists.
4. **Cash model fixes** (4.1-4.3): eco cap only for eco-ratio sends outside a rush cluster; fit `rush_income_mult`
   from `cash_before / income_before`; mark the non-identifiable parameters; a banking switch driven by `cash().lo`
   and "no eco sends for k payouts". Effect: no more inflated "robust" kills mid-rush; the planner's constraint is
   worst-case exactly when the opponent is visibly banking. Size: small.
5. **Delete the legacy third** (section 7). Effect: fewer switches to reason about, 2 executors -> 1, 90 config
   fields -> ~35. Size: medium, mechanical, test deletions included. Do it right after (2), not before (the ablation
   presets are still the only comparison until then).
6. **Re-run B5 vs `br` and an exploiter after each of (0)-(4)** with the same 40-game seeds (`DESIGN.md:737-741`),
   on degraded Observations once (0) lands. The current baseline says the finders are a net cost; every step above
   must move that number, or it is reverted.
7. **Before the first E-phase dry run (E7)**: the fork's decision period from the live cadence, not the last gap;
   `rush_latency_ticks` from the pool's measured p90 on the live machine with perception running; a per-position
   comparison of fork verdicts from the reconstructed state vs the true state on recorded traces (D9). Size: small
   once (0) exists.

## Questions for the user (architecture-changing only)

1. **Determinism device.** Is a modelled fork throughput (`fork_rate_per_tick`, consumed blocking in the simulator,
   non-blocking live) acceptable as the way an anytime search stays wall-time independent, as `latency_ticks` is for
   latency? Without it the search must stay "think-shaped" and the 0.1 s cadence is not reachable.
2. **Leak tolerance: hard constraint or penalty?** Today it is hard at checkpoints (`planner.py:263`) and hard for the
   live arming. A penalty ("a leak of L lives at round r costs X eco") would let the planner trade leaks against eco
   continuously, which your words suggest; it changes the planner key and the counter-rush rule.
3. **Scripted rushes now or later?** `base_rushes=True` is the default and part of the measured strength. Turning it
   off before the save-for-kill decision exists will cost Elo vs meta for a while. Accept that, or keep it until (3)?
4. **Confirm fork.** One extra fork (20-110 ms) before every kill order and every arming change that removes a
   reaction, to make cached verdicts safe. Accept that latency on the kill path?
5. **Opponent-type belief.** Should the cash model carry an explicit "banking vs eco" hypothesis (switching to the
   worst case when banking is evident) rather than one preset per match? It changes `bounds.py` and how the
   dataset's `p_rush` is used.
6. **Which opponent fields does the real client show?** The forks need the opponent's tower positions and tiers
   exactly, their send queue, targeting and power banners; the HUD shows lives. If the client shows the opponent's
   field only as a small mirror (FEATURE_QUEUE §2, `ROADMAP.md:535-536`), `state_from_observation` must carry a
   position/tier uncertainty and the kill finder must judge robustness over it: a different finder design from the
   exact one reviewed here. This answer decides the shape of (0).
