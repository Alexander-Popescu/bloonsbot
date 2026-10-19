# Architecture review of the decision layer (2026-10-19, main e698001)

Scope: `bloonsim/decision/`, `bloonsim/eval/`, the Observation and the fork executor, read against the product vision
(always-on kill / vulnerability check as the primary driver, scripted play only as a prior, lenient tunable bounds,
real-time reaction, more eco, early leaks acceptable) and, per the user's decisions during this review, with **live
play against real players as the primary deployment** (memory reader -> Observation -> finders -> actuator, real
latency; the headless player is its test harness). Measurements as recorded in `DESIGN.md` / `PERFORMANCE.md`; nothing
was run. Severity: **blocker** = the vision cannot be reached with this; **important** = strength or correctness at
stake; **nice** = hygiene.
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
   (`belief.py:700-703`) and the searches are off without a bound match (`player.py:223-224`): live, this player is
   the `meta` script. With the memory reader the right structure is one importer `frame -> MatchState` feeding the
   existing `build_observation` and the fork base alike; the decision layer then changes little, but its screen-era
   assumptions (interval cash, inferred sends, a tick clock from 0, scrubbing that discards exact data) must become
   conditional on visibility.
10. Recommended order: (0) the frame importer, one builder, one visibility config shared by live and headless, (1)
    anytime finders with a signature cache and a confirm fork, (2) turn the player inside out (finders decide spend,
    line is a prior), (3) kill curve "cheapest kill at cash C", (4) split the cash model into measurement and
    behaviour prior and fix its eco cap, (5) delete legacy, (6) re-run B5 vs `br` under the live visibility after each
    step. Questions for the user are at the end.

## 0. Live play as the primary deployment: what only works headless

The live Observation source is a **memory / state reader** (the ground-truth dylib + recorder path,
`docs/ground_truth/RUNBOOK.md`); screen perception is the fallback and cross-check. The recorder's frame already holds,
per tick, both players' cash / income / lives / timers / power trackers, the sent queues, every bloon (type, position,
health, statuses), every tower (type, position, tiers, target mode, RNG, weapon timers, targets), aircraft and
projectiles (`trace/view.py:7-16`): nearly a `MatchState`. Nothing under `decision/` has run on anything but `match.state`.

**0.1 (blocker) The fork base is `match.state` and there is no importer.** `_belief()` -> `belief_from_match` ->
`build_belief(match.state, ...)` (`player.py:320-323`, `belief.py:644-703`); `searching` is False without a bound match
(`player.py:223-224`), so the live player would be the base script (`player.py:5-7`). The sim has the inverse of what is
needed: `trace/sim_export.py` writes a `MatchState` as a recorder frame, `trace/diff.py` replays *inputs* and copies
tower RNG from the game when a tower appears (`diff.py:22-24`); no `frame -> MatchState` exists. **Design:** one
importer `state_from_frame(frame, gd) -> MatchState` (ids remapped by container order, which is confirmed identical,
`view.py:3-5`; engine-internal fields the frame lacks filled by the engine's own defaults), and then **the existing
`build_observation(ms, gd, player, visibility, since_tick)`** (`observation.py:138`) on that state. That gives the one
builder contract for free: memory frame and headless state go through the same code, the equality gate is "Observation
from the imported frame == Observation from the sim replaying the same inputs at the aligned tick" (the alignment and
the per-tick replay exist in `diff.py:19-24`; `tests/fast/test_observation_native.py` is the template), and the fork
base is the same imported state, exact, scrubbed only by visibility. `SEND_STARTED` events, which `own_field_sends`
derives waves from (`observation.py:289-353`), do not exist in a frame: the importer must synthesise them from queue
changes between frames, or `own_field_sends` must be built from the queue directly. The screen path then becomes a
second producer of the same frame schema (with NaN for what it cannot see, as `sim_export.py:5` already does), not a
second Observation builder.

**0.2 (blocker) B4a is the right boundary, kept as is, with one addition.** The decision layer imports only
`bloonsim.match`, `analysis`, `data`, `players` (checked); it must never import the reader, `bloonsim.trace` or
`bloonsim.screen`. Add that to the static audit (`test_decision.py:175-202`) and change the privileged gateway from
`match.state` to "the state the runner hands over" (headless: the match; live: the imported frame). `audit_from_match`
becomes the memory-vs-screen cross-check and lives outside `decision/`.

**0.3 (important) One `VisibilityConfig` for live and headless.** The memory reader sees what the defaults hide:
`opponent_cash`, `opponent_income`, `opponent_tower_targeting`, `opponent_send_queue`, `opponent_power_state`,
`bloon_health` are HIDDEN by default (`match/config.py:40-55`; `all_exact()` exists at `:64`). The Observation carries no
record of the config it was built under, and `OpponentBelief` is constructed with defaults (`player.py:205`:
`queue_visible` is a constructor flag, `belief.py:249`, never set from the Observation). Every B5 number so far is for
the hidden-cash information set; the live bot plays another one. The live config must be the harness default and the
Observation (or the player's `reset`) must carry it, so the belief and the scrubber branch on it, not on hard-coded
hiddenness.

**0.4 (important) Screen-era assumptions in the decision layer that discard exact data.**
* *Interval cash.* `cash_seen` / `income_seen` already collapse the interval when `obs.opponent.cash` is present
  (`belief.py:320-323`, `:479-480`), good. But `build_belief` still zeroes their bank balances (`belief.py:670-675`),
  replaces their power trackers with the banner replay (`:662-663`), drops their queued and in-flight sends unless
  `queue_visible` (`:680-689`) and sets their cash to the *model's estimate* (`:655`); with exact values each of these
  must be a no-op. The lenient model's motivation ("the bound is 1.3-3x the real cash", `bounds.py:4-9`) disappears;
  what remains is a **behaviour prior** (what they will hold at a checkpoint: `bank_frac`, `rush_income_mult`,
  `horizon_rounds`) and `slack_frac` on an exact value is wrong (`bounds.py:208`: it inflates a known number by 15 %).
  Split `bounds.py` into the measurement model (now trivial) and the behaviour prior, fit the latter from the dataset's
  `cash_before` at rushes (section 4), and make `sends_seen_lower` an eco-type rule, not a cash cap.
* *Inferred sends.* `sendinfer.py` reconstructs the opponent's purchases from bloons on our track with exact-tick
  spawn logic (`DESIGN.md:231-240`) and the reaction policy / rush detector price waves at the plain price because
  camo / regrow are not in `own_field_sends` (`DESIGN.md:709-710`, `reactions.py:546-547`). With
  `opponent_send_queue` EXACT the queue (`SendView`: bloonset, camo, regrow, queued_tick, `observation.py:74-78`) is
  the source: exact price, exact eco, seen at purchase rather than at first spawn (up to 719 ticks earlier for a
  ZOMG, `DESIGN.md:396-397`). The trigger and the detector should read it and keep `own_field_sends` for the fallback.
* *Tick clock from zero.* The belief's payout schedule is `payout_ticks(0.0, 0, ...)` from tick 0 (`belief.py:251`)
  and every window is in engine ticks; a frame's tick has an offset to the sim's (`diff.py:19-20`). The importer must
  renumber ticks (as `diff` does) and the belief should take the income timer from the Observation
  (`next_income_in`, `observation.py:121`) rather than assume a tick-0 start.
* *Latency.* The opponent's half of a frame is the network mirror, a few ticks old (`DESIGN.md:896`); our half is
  exact. `belief.latency_s` (0, `belief.py:247`) and the fork's reaction stamp (`react_stamp_ticks` 0, `config.py:148`)
  must be the measured mirror lag and actuation delay (E2: click-to-verified 171 ms, `ROADMAP.md:541-542`), or the B3
  identity "fork == play" is false live. The modelled think latencies (`latency_ticks` 30, `rush_latency_ticks` 12)
  stay the simulator's device for determinism.

**0.5 (nice) Exact-state fork, residual error.** A fork from the imported frame has no reconstruction error, but the
sim diverges from the game on its own (first divergences at trace ticks 2972-16158, `DESIGN.md:923-925`); D9 (fork
verdict vs recorded outcome per position) measures that and needs the importer first. Prewarm the pool and the map
tables at match start (0.15-0.3 s and 1.3 s, `DESIGN.md:483-484`, `:505-506`).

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

**3.5 (nice) Over-engineering.** Two executors live in the player (`InlineExecutor`, `player.py:195-196`; `_forks`,
`:198-201`); `fix_with_reactions` is a fixed candidates x threats grid (`vulnfinder.py:744-759`) duplicating the
catalogue's `buy:` reactions (`DESIGN.md:306`); speculation `followups` are closures rebuilt per think
(`killfinder.py:511-521`, `vulnfinder.py:525-539`) that a persistent search owns as its queue.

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
the user's words. Caveats: `eco_adv` is `cash + 20 x income` at three rounds vs two scripted opponents on one seed
(`DESIGN.md:1010-1013`), one exchange rate and no variance; `violation` sums lives with no round weight. Acceptable
for a constraint solver over a prior; not a strength measure.

## 6. Separation and testability

**6.1 (good, keep; one gap) B4a is enforced** by an AST audit and a guarded match handle (`test_decision.py:175-262`);
two gateways (`belief.py:697-709`). Determinism on 0/1/3 workers and on rush events is tested (`test_forkpool.py:100`,
`test_rush_reactions.py:395`); budgets are counted on consumption (`forkpool.py:381-400`). The gap: B4a guards
*information*, not *structure* (the forks need the match object, 0.1); after the importer the gateway takes the
runner's state and the audit also forbids imports of the reader, `bloonsim.trace` and `bloonsim.screen`.

**6.2 (important) Silent fallback to the script.** `_act` catches every exception but `ForkPoolError` and plays on
with the base plan (`player.py:276-282`): a finder bug turns the bot into `meta` with one line in `orders`. Must be a
hard failure in evaluation and a loud degraded mode live.

**6.3 (important) Four paths buy defence, two send kills.** `DefenceOrder` from a fix (`player.py:908-912`), checkpoint
defence orders (`:1229-1233`), `Planner.on_unsafe` line edits (`planner.py:1079-1087`), `buy:` reactions
(`DESIGN.md:306`), plus the scripted alert's `_alert_step` (`scripted.py:1017-1037`); kill orders as finder plans or
legacy `KillReport`s (`_apply_due` branches on `hasattr(rep, "best")`, `player.py:918`). Each extra path is a place
where two of them buy the same tower or pause eco twice.

**6.4 (nice) Hidden couplings.** The forks model the decision period as the last observed tick gap
(`player.py:529-531`), so under period jitter fork and live reaction ticks diverge (the B3 identity is proven at a
fixed period only). `early_submit` (`player.py:266-270`) hands reactions out before the think while the fork stamps
them at `react_stamp_ticks` = 0 (`config.py:148`): see 0.4. `_field_plan` reads the belief's private
`activations` list (`player.py:686`).

## 7. Simplification (delete or fold, in this order; each is mechanical, with tests to drop)

* `decision/search.py` (`threat_check`, `fix_search`, `kill_check`), `decision/executor.py` (`InlineExecutor`,
  `PoolExecutor`, its `Rollout`) and the legacy branches they feed (`player.py:393-418`, `:459-469`, `:926-933`,
  `checkpoints.py:365-374`); presets `legacy_kill`, `legacy_threat`, `fast` (unmeasured), `br:legacy`,
  `GreedyKillFinder` (`eval/killfinder.py:82`). Keep `worst_case` only as a `bounds.json` preset.
* `decision/opponent.py` `OpponentModel` and `SearchConfig.belief="ledger"` (`config.py:99`): the interval belief
  is a tested drop-in (`belief.py:232-236`).
* The second tolerance rule: `vuln_tolerance_frac`, `threat_tolerance_frac`, `leak_tolerance_lives=""`
  (`bounds.py:317-324`, `config.py:40,122`); one table, one parser, one `tolerance(round, lives)`.
* `SearchConfig` fields only the deleted paths read: `threat_horizon_s`, `threat/kill_variants`, `*_boosted`,
  `kill_lives_margin`, `kill_refine`, `kill_save_horizon_s`, `opp_cash_margin/abs`, `kill_finder_margin`,
  `kill_finder_assume_ready`, `fork_cycle_*`, `fork_priority`, `react_default`, `strip_other` (90 fields -> ~35).
* Two reaction systems and the scripted alert: `ScriptedPlayer._powers`, `_update_alert`, `_alerted`, `_alert_step`
  leave `SearchPlayer`'s path (they stay for scripted opponents).
* Four defence-buying paths -> one purchase proposal verified by the vulnerability finder (5.3); two kill-order
  shapes -> `KillOrder` from a finder plan only.
* `fix_with_reactions` -> `buy:` reactions in the catalogue with the finder's budget.
* Rush-event record bookkeeping in `player.py` (`_pre_wave`, `_event_rec`, `_record_of`, ~120 lines) -> a trace
  module; `CycleBudget`, `think_order`, `cycle_log` -> the per-tick fork rate and a job priority (section 2).

## Prioritised recommendations

0. **Frame importer, one builder, one visibility** (section 0). `state_from_frame(frame, gd) -> MatchState` with the
   existing `build_observation` on top and the fork base from the same state; the equality gate "imported frame vs
   replayed sim at the aligned tick"; the gateway takes the runner's state instead of `match.state`; the live
   `VisibilityConfig` as the harness default, carried to the belief and the scrubber; `latency_s` and
   `react_stamp_ticks` from the measured mirror lag and actuation delay; the audit forbids reader imports. Effect:
   the finders exist live on the exact state and every number from then on is about the deployable bot. Size: the
   importer is medium (the frame schema is the sim's own export, `sim_export.py`); the rest is small. First, in
   parallel with (1).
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
4. **Cash model: measurement vs behaviour prior** (0.4, 4.1-4.3): with exact cash the measurement side is a
   point and `slack_frac` goes; keep `bank_frac` / `rush_income_mult` / `horizon_rounds` as the behaviour prior for
   checkpoints, fit from `cash_before / income_before` at rushes; the eco cap only for eco-type sends outside a rush
   cluster; a banking switch from the exact cash trend and "no eco sends for k payouts". Effect: no inflated "robust"
   kills mid-rush; worst case exactly when the opponent is visibly banking. Size: small.
5. **Delete the legacy third** (section 7). Effect: fewer switches to reason about, 2 executors -> 1, 90 config
   fields -> ~35. Size: medium, mechanical, test deletions included. Do it right after (2), not before (the ablation
   presets are still the only comparison until then).
6. **Re-run B5 vs `br` and an exploiter after each of (0)-(4)** with the same 40-game seeds (`DESIGN.md:737-741`)
   under the live `VisibilityConfig`. The current baseline says the finders are a net cost; every step above must
   move that number, or it is reverted.
7. **Before the first E-phase dry run (E7)**: the fork's decision period from the live cadence, not the last gap;
   `rush_latency_ticks` from the pool's p90 on the live machine with the reader running; D9 on recorded traces (fork
   verdict from the imported frame vs the recorded outcome). Size: small once (0) exists.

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
6. **Information set of the live bot.** With the memory reader the Observation is near-complete (opponent cash,
   income, queue, targeting, trackers). Should the headless harness and the planner evaluate under that same
   `VisibilityConfig` from now on (one config), accepting that the hidden-cash numbers in DESIGN §5 are retired? And
   is the screen fallback meant to run the same decision layer at reduced visibility (then 0.4's conditional scrubbing
   is required), or only to cross-check the reader (then the belief's interval machinery can shrink)?
