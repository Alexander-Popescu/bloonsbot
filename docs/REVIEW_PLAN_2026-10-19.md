# Plan review 2026-10-19: the critical path to a bot better than any human

Scope: main at `e698001` (+ `0bb6fa2` results). Read-only review of `docs/ROADMAP.md`, `docs/decision/DESIGN.md`
(design of record, §3-5, §7-9, rush events, fork executor), `docs/simulator/PERFORMANCE.md` §10.10-10.13,
`docs/io/README.md`, `docs/io/LIVE_CALIBRATION.md`, `docs/ground_truth/RUNBOOK.md` §8-10, `docs/backlog/FEATURE_QUEUE.md`,
`docs/decision/results/*.md`, `bloonsim/trace/dataset_tables.py`. Nothing here was re-run; numbers are quoted from those
files. Proposed ROADMAP edits are listed at the end and not applied.

## Executive summary

1. The only strength number that is not a mirror says the current player **loses to its own best-response rusher**:
   12-0-28, Elo -147 [-263, -32] on 40 clean games (`319989b`), deaths at rounds 19-23 to boosted MOAB/BFB and spaced
   Zebras; `br` predicted a lethal rush in 96 % of games. Turning the vulnerability finder *off* was better (+137 pair
   Elo, interval above zero). Nothing has been measured since the rush-event and lenient-bound merges.
2. So the critical path is not more machinery: it is (a) the paired evaluation of the new defaults against the old
   on the same seeds vs `br`, (b) a per-game diagnosis of why the bot dies at rounds 19-23 when the planner's judge says
   the_rift is "feasible", (c) B11: make the searched line and event-driven thinks the actual player (today eco and
   builds between thinks are still the meta script, `SearchConfig.planner` is off by default).
3. "Better than any human" is only testable in live online matches against ranked humans, which the project's own
   rules currently forbid. Until the user decides otherwise the claim must be operationalised as three proxies:
   exploitability against a class of best-response opponents, agreement with human replay positions (D9), and private
   matches. State this explicitly; the current harness establishes none of the three yet.
4. The highest-value recording is one private match vs the second account, recorded three ways at once (trace on both
   clients, HUD stills and clips, `live --latency-log`): it serves A1/A2/A3/A5/A6/A10, the send-arrival latency, E1
   and E6 in one 30-minute session. Battles TV volume (D5, D9, perception clips) is second; Sandbox A12 third.
5. The human dataset for the target ruleset has no source: Battles TV is Arena + FreePowerups, private matches are the
   user vs the user. `bounds.json` "tuned through real matches against strong players" cannot happen under the current
   recording rules. This is the first question for the user.
6. Three sim-to-real assumptions can invalidate most of the decision work: the unverified economy (belief interval,
   cash model, stored lines), opponent upgrade tiers not being readable from sprites (the kill finder's "their board"),
   and the real game's RNG being unobservable (an "exact" fork is one sample). The third can be measured today in the
   sim with no recording: verdict flip rate across seeds at fixed positions.
7. The live loop design (10 Hz, async actuator, `early_submit`) is adequate against human reaction times (recorded
   median 4.9 s, p10 1.2 s, vs an estimated 0.3-0.7 s for the bot). What is missing is input, not speed: perception does
   not produce `own_field_sends` (so no rush event fires live), there is no tick clock from the HUD, no core budget
   between the fork pool and the detectors, no scoring tool for real frames, and no kill-stop.
8. Defer: C8/C9 engine speed, D1, D3 as a full league, D4, H8/H9, the 0.1 s cadence goal (replace it with event
   triggers on the kill side), the audit recordings R2-R8, FEATURE_QUEUE §1.
9. ROADMAP bookkeeping: B7, B8 and B5 meet their criteria but are unticked; C4 is merged; E2 is ticked on synthetic
   numbers; B9's "tolerance gone" and B10's "beats meta" criteria contradict the user's decisions; E4 is over-constrained
   by E7; D5 still depends on the dropped replay-dump parser.
10. Evaluation cost is not the bottleneck: at 0.05 games/s, 200 paired games per arm (±50 Elo) is 2-3 hours.

## 1. The goal, operationally

**Claim to test:** on Steam BTD Battles 1 v6.24, Assault, Boosts Only, competitive map rotation, both sides, the bot's
win probability against the strongest human players exceeds 50 % with a 95 % interval above 50 %.

**Direct test (the only one that proves it):** live matchmaking at the top of the ladder, ≥ 100 games against
opponents of top-100 rank (Wilson interval; 100 games at 65 % gives [55, 74]). Requires online play with input from
the bot and reading opponents' ranks, both outside the current rules (decisions log 2026-10-13, Phase E "never send
input to an online match"). If the user keeps those rules, the claim is unprovable and the plan should say so.

**Proxies, in order of evidence (all testable without online play):**

| Proxy | Statistic | Sample | What it shows / does not show |
|---|---|---|---|
| P1 exploitability | max over an exploiter class of its win rate vs the bot, Wilson CI; plus "kill regret" and "hole regret" (below) | 200 games per exploiter, 5 maps x 2 sides | the bot has no hole a searcher finds; says nothing about human play styles |
| P2 human positions (D9) | agreement of kill / vulnerability verdicts with recorded outcomes; share of recorded lethal rushes the bot would have held when taking over the victim's side at the rush's first send; share of positions where a robust kill existed that the human did not take | every rush event in the dataset (today 28, Arena rules) | the finders see what happened to humans; opponent does not react |
| P3 private matches | win rate vs the user (known rank), trace-diffed against the bot's own predictions | 10-20 matches | the loop works end to end; the user is not "any human" |
| P4 live ranked | as the claim | ≥ 100 | the claim |

Rulesets: the target is Assault / Boosts Only. P2 data will be Arena + FreePowerups (Battles TV) unless a source for
Boosts Only matches exists (question 2); report P2 per ruleset and never pool them.

**What the current harness establishes:** Elo vs one fixed `br` configuration, vs the scripted pool and vs one
banker, with per-map/side Wilson and pair intervals, SPRT, and `br`'s realised kill rate. **What it cannot establish:**
anything about the planned player (the `search` default still plays the meta eco/build script between thinks),
exploitability over a class (one `br` config), robustness to belief noise and observation latency (not randomised),
anything about the economy being right (A2-A10 unverified), anything about humans (P2 wiring exists, D9 does not).

**Two statistics to add now (cheap, computed from logged games with the privileged oracle):**
- *kill regret*: ticks between the first decision at which an oracle finder on the true state finds a robust kill and
  the bot's own kill order (or the game's end if none). This is the user's "instant win condition" measured directly.
- *hole regret*: decisions at which the oracle finds the bot's board breakable with the opponent's **true** cash while
  the bot's finder said safe or accepted the leak, and whether that hole was the one that killed it.

## 2. Critical path (numbered, with dependencies and rough sizes)

Sizes are agent-days of engineering (e) or user minutes (u). Items marked **user** need the user at the client.

**(a) Only the user can do**

1. **Private match session (user, 30-45 u).** One full match vs the second account, Assault, Boosts Only if the
   lobby offers it (else note the rules), to 0 lives. Record three ways at once: the trace recorder on both clients
   (both if both run on this Mac), `tools/record_frames.py` stills s1-s5 plus one 20 s clip, and `live --latency-log`
   for 60 s. Inside the match follow a checklist: a farm and a bank before round 8, ≥ 10 distinct send types incl.
   camo and regrow, every boost at least twice, a MOAB before round 30, one boosted rush, a tower sold. Note which
   account hosted. Yields A1 (private), A2, A3, A5, A6, A7 (if Boosts Only), A10, the send-arrival latency, E1 stills,
   E6 real latency, and the first Assault record for D5. Unblocks the most.
2. **Battles TV batch (user, 10 x 7 u).** 10 default-rules matches, park / the_rift / hydro_dam, watched to the end,
   with the frame recorder running during three of them (c1-c4 clips). Yields D5 volume, D9 positions, real perception
   frames, A3/A8 evidence. Depends on nothing.
3. **Sandbox A12 (user, 15 u).** Farm-first vs eco-first for 15 rounds on one map. Settles the prior the planner's
   initial line depends on. Then, only if time: R1-R8 audit recordings (low value for strength).

**(b) Engineering on the path**

4. **Paired evaluation of new vs old defaults (1 e + 3 h machine).** Same commit, same seeds, `--ablate
   "cash_bound=worst_case;rush_trigger=off;leak_tolerance_lives="` against `br`, 200 games per arm, SPRT on pairs
   (details §3). Depends on: nothing. Output: the first number for the last two merges.
5. **Diagnose the round 19-23 deaths (1-2 e).** Replay the lost `br` games with the oracle: at each decision, did the
   bot's vulnerability finder see the rush that killed it, what did it arm or buy, what was the opponent's true cash
   vs the lenient estimate, and was the hole at a calendar checkpoint (18 / 20 / 22) or between them (19, 21, 23)?
   Depends on: 4 (the games). Output: which of {bound too lenient, checkpoints missing, fixes unaffordable, reactions
   too late} it is. Likely fix lands in B10/B11.
6. **B11, the player (2-3 e).** Planner line as the default between thinks; kill think also triggered by opponent
   events (a sell, a power use, a board change, their send seen) instead of the 3 s timer alone; drop the scripted
   base between thinks; every decision logs which of kill / hole / line fired. Depends on: 5. Then rerun 4 against
   `br`, `meta`, `checkpoint_banker`: the first full-player number.
7. **Exploiter class (2 e).** `br` variants (bank-until-round r in {13, 15, 18, 20, 22}, with / without Bloon Boost,
   finder budget x2), plus exploiter lines found by the planner's mutation operators with objective "bot dies"
   (D3-light). Report the worst case over the class (P1). Depends on: 6. Becomes the primary internal metric.
8. **RNG-robust verdicts (1 e measure, 1-2 e change).** At 20 fixed positions fork each plan under 8 RNG seeds;
   report verdict flip rates for kill and held. If > 5 %, judge with k seeds within the budget and treat a split as
   "fragile". Depends on: nothing. Needed before any live kill is trusted.
9. **Live input gaps (3-5 e, parallel, no recordings needed).** `own_field_sends` from the `BloonTracker` (wave
   segmentation: first-spawn tick, bloonset from type and spacing, count); a tick clock from the HUD round timer and
   income timer; a core budget (fork workers vs two detector processes); a labelling / scoring tool for real frames;
   a kill-stop and a "perception confidence low: hold" rule. Depends on: nothing.
10. **After item 1 (2-4 e).** A0 (round-start timers in `canonical`), then A2 / A3 / A5 / A6 / A10 diffs; engine fixes
    with trace tests; re-search the stored lines; refit `bounds.json` (FEATURE_QUEUE §4, ruleset caveat); rerun 4.
11. **After item 2 (2-3 e).** Build the dataset, D9 position set (P2), reaction-delay model into `br`'s defender,
    priors into the exploiter class.
12. **Live steps.** E1 calibration offline on the frames of 1-2 (1 e) -> E7 dry run on recorded frames with the trace
    of the same match as truth (1-2 e; depends on 6, 9) -> E4 first offline inputs (**user**, 20 u; depends on E1 and
    E2 only) -> E5 private match with the bot playing (**user**; depends on E7, E4, item 1's tooling).

**(c) Off the path, defer**

C8 refusals and C9 round-30 speed (forks at round 22 already fit the budgets; evaluation cost is not the limit); D1
surrogate; D3 as a generational league (keep only item 7); D4 policy network; H8, H9; the 0.1 s cadence as a goal
(item 6 replaces it with events); audit recordings R2-R8; FEATURE_QUEUE §1 cursor overlay (§3 table is useful for E5
debugging and small: do it with E7); park line feasibility as an end in itself (B11 re-plans in match); anything on
replay-dump parsing (dropped).

## 3. Evaluation methodology

**Primary metric.** Elo against one `br` is a progress number, not the metric: `br` is one finder configuration on
a scripted eco line, and the bot is deterministic given seeds, so a single opponent measures one hole. For a search
player (no learned policy to best-respond to analytically) exploitability is empirical: the worst case over an
opponent class the project can enumerate. Proposed class: the `br` sweep of item 7, exploiter lines from the planner's
operators, an *oracle* `br` that reads the bot's true board and cash (privileged, diagnostic) as an upper bound.
Report per generation of the bot: worst-case win rate with CI, `br`'s first predicted kill round, kill regret and
hole regret (§1). Keep the scripted pool and `meta` as smoke tests only, as the ROADMAP already says.

**Consistency check that is overdue.** The planner's judge says the_rift's stored line is feasible (0 broken
checkpoints), while `br` beat the bot 7-3 on the_rift. Either the judge's adversary (lenient estimate, calendar
checkpoints) is weaker than `br`, or the live player does not play the line it was judged on (it does not: `planner`
is off by default). Item 5 settles which.

**Human replays enter three ways,** each labelled: (1) positions (D9, P2) for verdict agreement and the takeover
test; (2) priors (rush size, reaction delay) for the exploiter class's defender model; (3) recorded action streams as
non-reacting "opponents" only for the takeover test (a committed rush does not change when the defender changes).
Humans as reacting opponents exist only live (P3, P4).

**Minimum experiment for the new defaults.** Hold the opponent code fixed (same commit; the kill finder improvements
also strengthen `br`, so cross-commit numbers are not comparable). Bot A = `search` defaults (`lenient`, rush events,
leak table); bot B = the same code with `cash_bound=worst_case;rush_trigger=off;leak_tolerance_lives=""` (the closest
reproduction of `319989b` behaviour; note in the report that it is an approximation). Opponent `br`, 5 maps x 2 sides,
seed 1, `--no-sprt-stop` below 100 games then SPRT (elo0 0, elo1 50) on the pairs. Secondary: death-round distribution,
`br`'s realised kill rate, income at rounds 13 / 22, hole regret. Sample size: the 40-game baseline gave pair
intervals of about ±100 Elo; ±50 needs ~200 pairs (score SE 0.5/√n mapped to Elo); at 0.02-0.06 games/s with both
sides forking that is 2-5 hours for 400 games. Outcomes are tick-deterministic given the fork budgets, so machine load
changes wall time only; run it loaded if needed.

## 4. Sim-to-real risk

| # | Assumption in the plan | If wrong, invalidates | Cheapest experiment once recordings exist |
|---|---|---|---|
| 1 | Economy exact: income carry (A2), send price / eco (A3), farm and bank payouts (A10), unlock offsets (A8) | the belief's true-bound invariant, the cash model, every stored line, every B5 number (code survives) | item 1's trace: diff `player.cash` / `income` tick-exact over 10 rounds (the diff already compares them outside Sandbox); if the existing Training trace has eco sends and a farm, A2 / A3 / A10 can be checked today (question 4) |
| 2 | Opponent board readable: towers, positions, **upgrade tiers**, targeting | the kill finder's "their board" and every live kill; `towers.py` gives only the set of combinations sharing a sprite | stills of own towers at known tiers from item 1 (both accounts are the user); if tiers are ambiguous, the finder must take the worst case over the consistent set or a tier belief from observed spending |
| 3 | The real RNG is unobservable; a fork is one sample | the "exact" semantics of kill / held verdicts live | item 8, in the sim today |
| 4 | Two-client timing: round-start rule and host slot (A5), send arrival latency, mirror lag of the opponent's field | rush-event timing, kill-fork spawn ticks, the belief's purchase windows, `B4b`'s latency parameter | item 1 with both clients traced: click tick vs arrival tick vs first spawn on the other client |
| 5 | Visibility: opponent lives EXACT, activations visible, cash / income / pending sends hidden | belief and kill-skip signature if lives are not shown; the finders if sends are visible earlier than first spawn | item 1 stills (FEATURE_QUEUE §2) |
| 6 | Boosts Only exists as a private lobby | A6 / A7 verification, the target-ruleset dataset | question 2 |
| 7 | Perception holds 10 Hz on late boards (70-120 ms CPU per side) and recall at the path start is as on synthetic frames | rush events live (a wave missed is an event missed), observation latency model | c3 / c4 clips of item 2: run the detector and `live` on them |
| 8 | Actuation: queue cap of 5, click spacing, hotkeys, verification slack | a kill plan of 5-40 sends paced over a minute | E4 offline inputs: measure sends per second and refusals |

Most work invalidated: #1 (all decision numbers), #2 (all live kill play), #3 (verdict semantics). #4-#8 are
corrections of a model, not of a design.

## 5. Live play

**Budget, estimated from the measured parts (ticks at 60 /s):** event detection after the first spawn 1-6 (sim)
+ observation latency 9-12 (synthetic p90; capture 21-30 ms, wait 40-48, perceive 41-59) + decision 0-1 for an armed
reaction or 3-10 for an event re-check on 8 workers (p50 44-169 ms; modelled 12) + click-to-screen 3 (43 ms mean, 109
p95). About 15-25 ticks for an armed reaction, 30-45 for a re-check-driven buy: 0.3-0.7 s. The recorded human reaction
delay is median 297 ticks, p10 72 (28 samples, confounded with build cadence). The loop is fast enough by a factor of
2-4 at the p90 even if the real client doubles the synthetic latency. Decision cadence is not the live bottleneck.

**Sufficient:** 10 Hz estimator, asynchronous actuator verified by later frames, `early_submit`, timestamped
observations with the `reaction_delay_ticks` hook, tick-counted budgets.

**Missing before E5 (in order):**
1. `Observation.own_field_sends` from perception (DESIGN §3: "does not fill the field yet"): without it no rush event,
   no trigger, no send inference, so the belief's cash bound never tightens live. Item 9.
2. A tick clock: live results "apply after `latency_ticks`" needs the sim tick of each frame; read the round timer
   and income timer (E1) and fit the 60 Hz clock to capture times.
3. A core budget and a measurement of think latency with the detectors running (16 fork workers + 2 detector
   processes + capture on 16 cores).
4. Fork state from perception: tower ids, spots (0.74 units error), tiers (#2 above), bloon positions and the queue
   head; a robustness pass (k seeds, item 8) before a kill order is sent.
5. The scoring tool for real frames (E1 says missing), then the real recall / precision and latency numbers.
6. Actuation facts from E4: hotkeys, deselect, click spacing, send throughput against the queue cap; fix the
   verification slack (a refused send passes today).
7. Safety: kill-stop, pause on low perception confidence or window loss, never arm `QuartzBackend` outside E4 / E5.
8. E7 dry run on recorded frames with the simultaneous trace as truth (the reason item 1 records both).

## 6. Roadmap corrections (proposed edits, not applied)

Status fixes (done but unticked, or ticked but not really):
- `- [ ] **B7 Rush enumeration**` -> `- [x] **B7 Rush enumeration** (merged from dec-kill, see B1 status). Criterion
  changed: the lattice is bounded by design (Pareto front of 8 variants, 960 plans cut to 256); "none missing" means
  none missing from the documented lattice, and the time per call is measured.`
- `- [ ] **B8 Kill finder**` -> `- [x] **B8 Kill finder** (dec-kill, dec-forkpool, dec-bound)`; add one line stating
  whether the blimp-kill and Bloon-Boost-kill tests exist (if not, keep `[~]` and name the missing test).
- `- [ ] **B5 Evaluation against best response**` -> `- [~] **B5** harness criteria met 2026-10-18 (one command,
  Elo ± CI per map and side, exploitability summary, SPRT, §5 replaced); open: belief noise, observation latency,
  the exploiter class (item 7 of the review), the full player (B11).`
- `- [~] **C4 Runtime layout and hot loops** (branch cpp-perf, ... about to merge)` -> `- [x] **C4** (cpp-perf,
  cpp-perf2 merged at 319989b; round-20 meta boards 124k-142k ticks/s on a quiet machine). Criterion restated: the
  r20 target; zoo 86.9k and dense 83.8k move to C9.` Also fix the Phase C status line "main 6e34d7f".
- `- [x] **E2 Asynchronous actuation with measured latency**` -> `- [~] **E2** synthetic numbers only (43 / 171 ms);
  done when the real click-to-screen and click-to-verified are measured in E4.`
- B3: delete "Status 2026-10-18 (dec-vuln): done, pending merge" or change to "merged".
- A4: keep `[x]` but append "confirmed on mirrors only; A5's private match confirms the authoritative receiver".

Criteria that contradict decisions or the goal:
- B9 "Done when: the tolerance is gone from `SearchConfig`" -> "Done when: the only tolerance is the per-round table
  of `decision/bounds.json` (user decision 2026-10-19), a blimp-hole test exists, two consecutive leaks cannot both
  pass, and B8 and B9 share one measured fork budget."
- B10 "B5 shows the planned player beating the meta script player with a CI that excludes zero" -> "B5 shows the
  planned player not worse than the scripted path against `br` and the exploiter class (pair CI), and the stored lines
  judged feasible are not broken by `br` in match (the_rift today: feasible by the judge, 3-7 vs `br`)."
- B11 "Every decision tick runs belief, kill finder, vulnerability finder and the planner step" -> "Every decision
  tick runs the belief and the cheap checks; the finders run on events (opponent send seen, opponent sell / power /
  board change, our cash crossing a kill threshold) and on timers, within tick-counted budgets; the scripted base plan
  leaves the decision path (`planner` becomes the default)."
- D5 "Depends on: A1 traces; a parsed replay dump for volume" -> "Depends on: A1 traces; Battles TV batches
  (RUNBOOK §10); the replay-dump path is dropped (RUNBOOK §8)."
- D9: move from Phase D to Phase B (it is the human yardstick of B5, not learning); "Depends on: D5 data, B8, B9".
- E4 "Depends on: E2, E7" -> "Depends on: E1, E2 (a fixed action list is enough; E7 is not needed to click)".
- E5 "Depends on: E3, E4, B4a" -> "Depends on: E3, E4, E7, A1 (private-match recorder on both clients)".
- FEATURE_QUEUE §4: add "the dataset's Assault group does not exist and Battles TV is Arena rules: a fit from Arena
  rushes is a prior for Boosts Only, flagged in `fit.source`, until question 2 is answered".

Missing items (new ids):
- A15 **Send arrival latency and mirror lag** from the private match with both clients traced (feeds B4b `latency_s`,
  the rush-event timing, the kill fork's spawn tick). Depends on: A1 (private).
- E8 **`own_field_sends` from perception** (wave segmentation on the `BloonTracker`). Depends on: E0; feeds E3, E7.
- E9 **Tick clock from the HUD timers and a core budget for pool + detectors**. Depends on: E1.
- B12 **Oracle diagnostics: kill regret and hole regret** in `bloonsim/eval/` (privileged, diagnostic only, B4a
  gateway `audit_from_match`). Depends on: B5 harness.
- B13 **Verdict robustness to RNG** (item 8). Depends on: B8, B9.

Ordering: the Phase B status should name item 4 (paired eval) and item 5 (diagnosis) as the next two things, before
any further planner or bound work; "Why this order" should say that evaluation against `br` currently shows a loss.

## 7. Questions for the user (only those that change the plan)

1. **Online play.** Will the bot ever play online ranked matches with its own input? If not, the goal is redefined
   as the three proxies of §1 and the ROADMAP goal line should say so; if yes, under what conditions (rank floor,
   match count, kill-stop), because every live item then leads there and E5 is a rehearsal, not an end.
2. **Target-ruleset human data.** Does any lobby or Battles TV queue show Assault + Boosts Only matches? If not, is
   the read-only recorder allowed during the user's own ranked Assault matches (today excluded by the 2026-10-13
   decision)? Without one of these, `bounds.json` cannot be "tuned through real matches against strong players".
3. **Two clients on this Mac.** Can both accounts run and be traced on the same machine in one session? Decides whether
   A5 and the send-arrival latency come from item 1 or need a second session with one side only.
4. **The Training trace.** Does it contain eco sends and a farm? If yes, A2 / A3 / A10 can start before any new
   recording.
5. **Priority between strength and live.** If a private match with the bot playing (E5) is wanted within weeks, items
   9 and 12 move ahead of item 7; otherwise item 7 first.
