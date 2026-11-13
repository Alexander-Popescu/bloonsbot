# Open issues: nothing moves on while one of these is open for the step it blocks

Owner's rule, 2026-11-12: bugs are corrected as they come up; work does not move to the next step unless
everything is in its expected state of correctness. This file is the single list. An issue is closed only when the
fix has actually run and its result was read; "built, never run" is open. Each line: what, where found, what it
blocks, state.

States: **open** / **fixing** (who) / **closed** (how it was shown) / **accepted** (a known limit, with the reason
and where it is measured).

## Blocking the first league verdict (M0)

| # | issue | found | state |
|---|---|---|---|
| 1 | An open-loop pro seat dies to sends its real opponent never made; a win against it means nothing. | first league game, DUDOWXK/0#0 | fixing: reacting seat (R-A), scoring and confirm game (R-C, built), validity run (R-B, not started) |
| 2 | `game.py` parses fixture ids with `rpartition("#")`; wrong for survival ids `<seat>~s`. | R-C hand-back | fixing: sent to the R-A builder |
| 3 | R-C code never run: `verdict.paired`, `survival_gate`, `baseline_choice`; the runner's challenger, baseline and champion-extension steps; confirm jobs; `_drop_unpinned`; `pin` / `ensure_pinned`; the new `submit`; scoring of `league-game/2` rows; report sections 2 (reacting / survival), 12, 13. | R-C hand-back | open: an end-to-end run after R-A and R-C are merged must exercise every one of these and its output must be read |
| 4 | A version plays with its own copy of the league code; a branch cut before a league change cannot play the new fixtures (`eco-a1`, `farm-spot` were cut before the league existed). | R-C hand-back | open: rule = the champion is `main`; a challenger merges current `main` before `submit`; `submit` refuses a commit that does not contain the league's current code; a league code change re-pins the champion and replays its rows |
| 5 | The stale queue entry `tables-v2-c80da55-44136fa3` and its rows under `game_data/league/` from build checks. | M0-C hand-back | open: dropped by `run` (code never run, see 3); confirm after the end-to-end run |
| 6 | Report paths only ever seen in their "missing" form: promotions, Elo against champion 0, throughput header, `p_kill` table. | M0-D hand-back | open: read them after real rows exist |
| 7 | Search core: exact replay not tested (one game played once). | M0-B hand-back | open: play one search game twice, compare digests |
| 8 | `PYTHONHASHSEED` is not pinned for game processes. | M0-B hand-back | open: pin it in the runner's subprocess environment and in `game.main` |
| 9 | Throughput "games per hour" is the batch wall of 4 games, not a steady rate. | M0-C hand-back | open: re-measure on a 16-game batch after the opponent changes (reacting seats cost extra forks) |
| 10 | The winners' reference: judgement calls made by the builder (which direction is "better" per line, withdrawals as counts, payback grouping). The dataset records no bank withdrawals at all. | M0-A and A-1 hand-backs | open: review each "better" direction before the scorecard gate is used (M1); the withdrawals line is dropped from the scorecard |
| 11 | Pool fidelity threshold 0.4 is a guess (216 records; 246 at 0.25; 121 at 0.6). | M0-A hand-back | accepted for M0; revisit with the validity table, which shows per-seat reproduction directly |

| 28 | Capped validity run (12 records): the reacting seat under-defends (survive agreement 0.83 / 0.78 / 0.88 in bands 1-5 / 6-10 / 11-15 against a pass level of 0.90; seats die early). Causes in the rules: unbounded reaction delay (30-36 s), withheld purchases never returning, inputs on a withheld tower dropped. | R-B hand-back | fixing: validity builder in `wt/league-score` (design §3.1), then the full 648-game run |
| 28a | Full validity run (648 games, 205 s): reacting seat survive agreement 0.96 / 0.82 / 0.71 / 0.51 in bands 1-5 / 6-10 / 11-15 / 16-20; only 1-5 trusted. The simulator alone (both seats as recorded) gives 1.00 / 0.95 / 0.86 / 0.72, so from round 11 the pass level (0.90) is out of reach whatever the model does. Fitted reaction delays are slow (p90 above 900 ticks in 163 of 210 cells), so the +p90 release came after the seat died. | validity builder | fixing: release at +p50 capped at 600 ticks, `no_reaction` seats not withheld, one re-run (second and last round for that builder); wins stay untrusted beyond round 5 until 30 is solved |
| 29 | League games are launched with `python3 -I`, which ignores `PYTHONHASHSEED`: string hashing was random in every league game (replay matched anyway in the checks so far). | R-B hand-back | fixing: integration builder |
| 30 | The simulator's own ceiling: with both seats replayed as recorded, survive agreement is 1.00 / 0.95 / 1.00 through round 15 and 0.50 from round 16 (one seat dies in round 19 where the real player lived to 37). Late-game league results cannot be trusted until this is understood. | R-B hand-back, base run | open, now the main blocker of trusted wins: full run confirms it (base survive 0.95 at 6-10, 0.86 at 11-15, 0.72 at 16-20). Next: re-measure the base run after the bank-sale fix (23), then diagnose the first diverging round on the worst records by cause (engine rule, missing seed, input dropped by the replay player's cash rule) and fix by cause |
| 31 | The live executor cannot place under the three power buttons although pros do (two recorded farm spots on park right are there). | farm-spot hand-back | accepted for the league (the bot's spot choice skips the zones, shown on 8 map sides); listed for the live block: another input path would be needed to use those spots |
| 27 | closed: HUD zones built from the screen layout and 33 recorded sessions (`bloonsim/maps_ai/hud_zones.json`): all 73 refused placements fall inside a zone, none of 267 accepted ones; spot choice for farms and defence towers skips them. | farm-spot 9858ef88 | closed (remaining limit: widgets the bot never met, other window sizes) |

### League integration run (2026-11-12, about 80 games; league merged to main)

| # | State after the run |
|---|---|
| 2, 5, 7, 8, 29 | closed: survival ids parse; the stale entry is dropped and its rows shown "not counted"; the search core replays (three plays, one digest); game processes run `python3 -P -s` with `PYTHONHASHSEED=0` and `game.main` refuses a random hash seed (crash row seen). |
| 3 | closed except two paths: seen running were pinning, baseline step with survival scores, scoring hand-checked on 4 rows, confirm games (2 of 4 kills confirmed), the challenger wait, the paired SPRT (0-8-0, undecided), stop and restart without duplicate rows. **Never run: `repin`, the survival gate** (it runs only after an SPRT pass). Open until both have run. |
| 4 | closed: `submit` refuses other league code (seen), `run` marks versions with other league code stale (seen). |
| 6 | open in part: every report section read with real rows except the `p_kill` table (the table core never attacked) and promotions (none yet). |
| 9 | closed: fast 135-161 games/h on 8 cores (89.5 s a game against reacting seats), full 22-26 games/h. |
| 42 | open: the league code changed after the baselines were pinned (and main has newer engine and core fixes): `tables-v2`, `search` and `never-attack` at e57782f go stale at the next `run`. Baselines are submitted again from main once the withdrawal sidecar (37) and core-fix2 (33, 34) are merged, so they are pinned once. |
| 43 | open: a survival opponent's lives go below zero in the row (80 / -128); unclamped, `opp_dead_tick` is set. Clamp in `row.py` with the next league change. |
| 44 | open, the main finding: `tables-v2` lost all 16 games (dead in rounds 3-10, never attacked, 0 % held back, no refusals for cash); `search` had 5 kills (untrusted), 3 limit wins and died in 2 survival games. Champion 0 will be named on survival scores; the table core's early deaths are the first loss reading (M1). |

### Core fixes round 2 (core-fix2, merged to main 2026-11-12)

| # | State |
|---|---|
| 33 | closed: reproduced on the old code at 20 opponent lives (140 of 151 decisions chose a rush, 139 cancels, $7,470 unspent); after: 1 rush sent 22 of 22, 0 cancels, economy decisions enacted after it. No new rush while one is being sent or on his field; a kill never cancels a running rush; `farm_sale_rush_per_round = 1` (named parameter). |
| 34 | closed for the hold row: reproduced (39 of 859 decisions held for a stale hold row, up to 4,877 ticks old); after: 0 of 895, at most 289 ticks old. Not run with the league's counted-fork stepping: read `held_stale_hold` and `abandoned_generations` from the first league rows of the new baselines. |
| 38 | closed: no `random` import in `rules.py`; the spike draw comes from a hash of the seed; the conformance check passes. |
| 45 | open: the opening spikes' place decides a game. Seed 1 on park with the new draw (tick 437, fraction 0.9025) dies at round 5 (farm sold for defence at tick 2521, leaks from round 3); the same code with the old draw (128, 0.8597) reaches round 11 with 41 lives. One game. To the loss reading: is it the spot, the tick, or a defence that only held by luck. |
| 46 | open: with the in-process lab at 0.2 s the answers starve (1-2 of 66-73 answer rows done per generation, about 465 jobs queued, mostly offence rows), so a lethal decision reads "nothing passes" with $2-7k in cash. Present before the fix. Check whether the league's fork budgets show the same (answer rows done per generation in the decision logs) before changing job priorities. |
| 47 | open: a rush with a long sending span (8,229 ticks for 64 spaced blues) blocks any new rush for that span plus 600 ticks, and the headless player holds non-urgent decisions behind it (74 in one game). The live Runner does the same by design; headless the hold should end with the last send. |

### Economy branch round 3 (eco-a1 60f86ef8, main merged 2026-11-12)

| # | State |
|---|---|
| 40 | closed: a save target is kept until bought or dropped once with the gate and figure written; the old code switched silently dozens of times (the second farm's save broken about 50 times by $42 eco sends), the new 12- and 16-round park games show no silent switch (bank bought at the first decision with $6,846). Never run: `drop(token)` restoring a target; the late-plan branch; the drop for "out of reach". |
| 36 | closed: the engine's cost of a withdrawal equals the bank plan's figure to the dollar for 3 rounds and within $44 for about 8 (three logged withdrawals forked into "withdrawn" and "kept"); no change. |
| 48 | open: R3's bank-funded defence withdrawal does not price the interest given up ($558 withdrawn to pay a $175 upgrade). Goes with the defence challenger (the same net-value choice). |
| 49 | open, small: a rebuy save target is dropped the moment its offer condition lapses ("no life lost for 300 ticks"); a target and a rival with close returns can swap (margin `eco_min_return` = 0), each with a written reason; plans are optimistic (tier planned by tick 1346, bought at 2101). Left to the tuner as named parameters unless the league rows show the swap. |
| 50 | open: the smoke game (roadblock, DUDOWXK/0#0) dies in round 3 on every branch that has core-fix2 (round 9 before): see 45. |

### Defence bugs and the first defence challenger (core-fix3 merged to main; def-leak is a challenger, 2026-11-12)

| # | State |
|---|---|
| B11-B13 bugs | merged, each shown by `tools/probe_core.py fix3`: a dead fork reads 1.0 (`dead_fork_is_death`), the emergency sells a fresh farm, no power inside the global power lock (the 5 refusals were our own second power 12-72 ticks after the first, Default ruleset, 4 s lock), an R3 answer pre-empts an eco chain, decisions queue alongside a spaced rush (47 closed headless; live Runner unchanged, for the live block), no farm bought in the round of an emergency farm sale (named switch). Never run: the sabotage Power Lock branch; the eco pre-empt through the real live loop. |
| 45, 50 | cause read: with the spikes at tick 780 the smoke game's core answers a failing hold with glue rows, sells the farm for a Glue Gunner chain, then holds with $935-1,685 while every row reads P(death) 1.000 (the tie goes to the hold) and dies in round 3. Not the spike draw itself: the cheapest-passing rule and the hold tie. Main keeps that rule as the baseline; `def-leak` removes it (its smoke game wins in round 4, 87-0, untrusted). Closes when the league has judged `def-leak`. |
| 51 | open, for the league and the tuner: on the real round-10 state `def-leak` at `life_price` 20 and 150 lives still takes the $300 glue compound (60 lives saved, P(death) 0.162) over the Heli (91 saved, 0.159); at 40 lives the Heli. `life_price` is the first parameter for the tuner (M2). |
| 52 | open, small, on `def-leak`: the power branch (R8) still takes the cheapest power under the switch; the `fix3` probe items are valid on main only (synthetic rows lack leak fields); `p_drop` was 0 in the real state, so the dropped-mass term has run with no effect. |

### M1 (2026-11-12)

| # | State |
|---|---|
| 43 | closed: lives clamped at 0 in the row (m1-scorecard, merged). |
| 53 | scorecard and loss reader merged to main, seen on old rows and on 5 new-format rows (labels eco_leak 3, rushed 2; Heli pops counted after the fix: 696 and 789). Open: `verdict.scorecard_ok` with the real module has not run with a challenger; the trap-laying-child branch of the pops count never fired; old rows label "other" (not read), they are replaced when the baselines are replayed; thresholds `ECO_AHEAD_MULT` 2.0 and `TARGETING_CASH` $750 were matched by hand to 16 games; the search core's rows have no forecasts, so `drained` and `forecast_wrong` are never evaluated for it; the scorecard's play line waits for takeover. |
| 54 | seat takeover built (`m1-takeover`, not merged): 94 positions from 20 records, start states equal the record; first 5 positions, table core: none as good as the pro. In its second round: fixed set from rounds 1-15 only, manual-aim loadouts excluded, 120 s cap per position, the full build, `position_stage` with games (never run). |
| 37 | fixing, second builder: inferred withdrawals halve the cash error (mean 260 to 113 per sample) and double the bank sales replayed right (7 to 14 of 60), but about 21 sales undershoot by more than 2,000 (a jump matched to a bank its owner had not emptied). Decided by the validity base run with the sidecar off and on. |

| 54 | takeover merged to main: 974 positions from 206 records, 0 start mismatches, 563 usable (manual-aim loadouts and positions the pro's own inputs fail are left out), fixed 60 from rounds 1-15; the table core is as good as the pro in 33 of 60 by wealth (6 by the first measure, which did not price income) and died in 5 where the pro lived. Open: never run since the last edit: the stage's run-A-only path, wealth written into new rows, the stage called from the runner, children stopped on SIGTERM; a bank's balance is not in the wealth figure; the fixed set shifts when positions are rebuilt (3 of 60 have no row); the stage costs about 9 minutes a version. All but the bank balance close on the first league run with a challenger. |

| 55 | report sections 3, 4, 7, 8, 9 and the ledger merged (30 live sessions: search 7 wins 14 losses, tables 0-2, six with the core not read; loss labels actuation 11, perception 7, strategy 1). Open: the champion paths of those sections have never run (no champion yet); the scorecard's `first_farm_tick` reads 753 for three different versions (suspect: the bot's tick is not offset as the reference's is), to check on the first new rows; `e10_match10` and `e10_match10b` may be one match counted twice; five session folders have no reading and are not in the ledger; the ledger carries a core, not a league version, so "league better, live worse" cannot be checked until a live block names its version. |

| 57 | 2026-11-13: validity installed from main 2ce07f75 (withdrawals on): trusted bands 1-5 only, wins not trusted, 0 crashes. Reacting seats agree with the record less than the recorded seats in every band from 6 (6-10: survive 0.927 vs base 0.952, death 0.60 vs 0.867; 11-15: survive 0.781 vs 0.872, death 0.674 vs 0.756; 16-20: survive 0.67 vs 0.802). Open: the reacting model both over-defends (6 and 11 seats survived what killed them) and under-defends; with 56 this is the ceiling work (30). |
| 58 | 2026-11-13: baselines `tables-v2-2ce07f7`, `search-2ce07f7` and challengers `def-leak-9a2099b`, `eco-a1-d62c850`, `farm-spot-24d3445` submitted (league code c762a6b1e978); first run of 200 games started. In the eco-a1 merge the builder added two things outside the conflict hunks, accepted as part of the challenger: the no-farm-rebuy-after-emergency-sale guard inside the economy step (flag `e_farm_sold_this_round`, same switch), and R3 pre-emption recognising the economy step's `eco` send chains. Never seen firing: both additions; a NEW_TOWER decision queued alongside a rush; in the live loop a pre-empted eco chain leaves an already-made bank withdrawal unspent (with 48). The old `e57782f` versions are stale and still in the queue listing. |

## Blocking the economy challenger (M3, list A)

| # | issue | found | state |
|---|---|---|---|
| 12 | The winners' economy table was built on the Default ruleset only; the bot's arena ruleset (Boosts Only) was left out. | A-1 hand-back | fixing: A-2 builder, part 1 |
| 13 | New economy rows flooded the background simulations (extra answers and about 10 probe rollouts per state). | A-1 hand-back | fixing: A-2 builder, part 1 |
| 12a | Fixed in code (per-ruleset table, at most 6 economy rows to the lab, cached probes) but only seen in a game with no farm in the loadout. | A-2 hand-back | fixing: A-2 builder, farm-loadout runs |
| 20 | The economy step's farm, tier, bank, withdraw, save, cycle and rebuy paths have never run (the check game's loadout had no Banana Farm; all 52 economy decisions were Red eco chains). | A-2 hand-back | fixing: A-2 builder runs a farm loadout for 16 rounds on two maps and shows each path with its tick and reason |
| 21 | Cycle and rebuy rows tier the rebuilt farm by a tower id taken from a probe clone; the real id can differ, the tiers are dropped and the farm stays 0-0. | A-2 hand-back | fixing: A-2 builder binds the upgrade to the tower the placement creates |
| 22 | Outside the league's counted-fork mode, two runs of the same headless game ended identically but ran different numbers of lab forks (39,574 against 40,003): the timed lab budget. | A-2 hand-back | accepted: `python -m bloonsim --p0 tables` is timed by design; league games count forks and replay exactly (shown twice) |
| 20, 21 | closed 2026-11-12: every economy path shown in a farm-loadout game with tick and reason (first farm, tier, bank, withdraw at the cap, withdraw to fund, save then buy, a better eco bloon than Red, reserve per round, rebuy after a sale); the rebuilt farm's tiers bind to the placed tower headless and live. Sell-and-rebuy never clears its margin naturally (the in-place tier returns 1.73-1.89 against 1.28-1.43): shown only when forced. Also fixed: bank pricing gave negative "interest given up". | eco-a1 417f47cc | closed |
| 33 | **Kill-rush loop** (core, on main too): R6 chose a kill rush at every decision, each cancelling the running rush and selling farms again; every other decision was held behind it; $14,561 unspent, death at round 16. | eco-a1 farm-loadout game, park | fixing: `wt/core-fix2` |
| 34 | **Lab livelock** (core, on main too): after each action every decision forced a re-base costing more than the lab budget and discarded the unfinished hold computation; no hold row ever finished ("hold row 3,572 ticks old"), $6,689 unspent, death at round 16. | same | fixing: `wt/core-fix2` |
| 35 | First farm at tick 1441 (swamp) and 2167 (park) against the winners' median 810: the reserve and other spending delay it. | same | fixing: eco builder (first farm before anything else, reserve not applied to it), with the merge of main into eco-a1 |
| 35 | closed: the cause was pre-emptive defence (R3), eco sends and the reserve all spending or holding cash before the farm; with the economy step the first farm is the first purchase (only a failing hold and the free spikes come first): placed at tick 721 with $1,150 on swamp and park, the first decision with enough cash (winners' median 810). main merged into eco-a1 (00c9c8dd), probes still SHOWN. | eco-a1 | closed |
| 40 | Saving that switches: on park the step held cash up to $6,516 for a $6,550 bank over rounds 6-8 and then bought a farm tier instead; the wait was wasted. | eco-a1 12-round game | open: a fresh builder after core-fix2 is merged (a save target is kept until bought unless it stops passing its gates; a purchase that makes it unreachable is not taken while it is reachable), together with 36 |
| 41 | In the probe game against the scripted opponent eco-a1 died at round 8 where main survived to round 11: holding everything for the first farm leaves the early rounds undefended there. One game; not a verdict. | same | open: the league's survival games judge it; if they agree, the first-farm rule gets a priced exception (list B work), not a patch |
| 36 | The economy step withdraws $60-$255 from a bank when its plan says so (worth $42-$80 over the game); whether the engine's interest timing really makes that right is unverified. | same | open: check against the engine's bank interest rule after the bank-sale fix (23) is merged |
| 14 | Sell-and-rebuy rests on an engine rule the docs mark as inferred. | economy design §8.2 | open: check one recorded pro sell-and-rebuy cycle in the engine against the record before the economy challenger is judged; before any live block in any case |
| 15 | A sold tower is removed a tick later, so a same-tick re-placement did not land; the cycle places 2 ticks after the sale. | A-1 hand-back | open: confirm against the same recorded cycle as 14 |
| 16 | The farm-spot fix has not been seen working (the smoke game's output does not show the spot). | A-3 hand-back | open: read the first farm's spot from a league game row of that branch, on three maps |

## Engine (found 2026-11-12 by replaying recorded pro sell-and-rebuy cycles; blocks every verdict that involves banks)

| # | issue | found | state |
|---|---|---|---|
| 23 | **Selling a bank farm: the real game pays the sell value plus the bank's balance; the simulator pays only the sell value.** In isolated recorded bank sales the simulated cash is below the record by exactly the balance (1,164 / 2,176 / 2,531 / 7,902 / 16,863 / 225). 42 of 118 recorded cycles sell a 2/4 bank and rebuild 4/2; across 60 bank sales the balance averages $15,595. Every bank value the bot computes and every pro seat that sells a bank is wrong until fixed. This is also why the dataset has no withdrawals: pros empty banks by selling them. | `tools/probe_cycle.py`, `wt/probe-cycle` | fixing: engine builder (Python reference and C++ engine identically, proceeds reported to the bot from one function, probe re-run, engine checks) |
| 23 | closed 2026-11-12 (merged to main 7c72c8f1): both engines pay sell value + balance, identical state every tick through a bank sale; the isolated sales' drift is 0 (was minus the balance); proceeds reach the bot through `engine.towers.sale_proceeds`; conformance 1193 passed, fast 415 passed. Also fixed: a Temple's sacrificed towers were credited as sales on a replay (the +92,000 case, item 25). | probe-cycle | closed |
| 37 | **The replay records carry none of the owners' bank withdrawals.** A replayed pro's bank fills to its cap while the real owner withdrew; his cash runs low, then the sale over-credits (7 of 60 recorded bank sales within ±120 after the fix; replay fidelity at the sale slightly worse, 52-54 of 118 cycles). Every pro seat that banks (about a third of winners, from round 12) is wrong from then on: a cause of the simulator ceiling (30). | engine builder | fixing: withdrawals inferred from the cash samples into a sidecar the replay players use (fallback: withdraw at the cap) |
| 37 | merged to main 2026-11-13 (probe-cycle 129b495e), partly fixed. Withdrawals are inferred into sidecars (148 records, 204 banking seats, 1438 withdrawals); jumps that are taken back within 4 samples, sit next to a bank sale, or are whole crate pickups are left alone; `PRO_WITHDRAWALS` in `league/paths.py` switches them for every league pro seat. Validity base survive agreement off / on: 1.00 / 1.00, 0.95 / 0.95, 0.86 / 0.87, 0.72 / 0.80, rounds 21-25 0.62 / 0.76. Of 60 recorded bank sales: 10 within ±120, 17 under by > 2,000, 10 over (no withdrawals: 7 / 2 / 44). Open: the large sale errors that remain (bank balance drift: DUDOSAR p1 +29,131, DUDLYPA p0 -19,655); mixed crate amounts (900 + 600) not covered; the switch has run only in validity's base mode, not in reacting seats or `league.py run`; sidecars are shared data, not pinned to a league version (a rebuild changes every version's pro seats at once); the resync fallback is a judgement call (`RESYNC_MIN`). |
| 56 | open, part of the ceiling (30): the simulator's crate income seems to lag the record for long stretches with no bank standing (DUEKFTC p1, DUEKHAP p1); seen only in the positive jumps, so it is not known whether it evens out. Seats that die earliest against the record with no banks at all: DUACGGB p0 (sim r3, record survived to r25), DUEKWXS p0 (r14 / r39), DUEKDSV p0 (r15 / r50); with 2-4 withdrawals: DUEKGGK p1 (r8 / r34), DUAATBU p0 (r10 / r35). These five are the next ceiling diagnosis. |
| 38 | `tests/conformance::test_no_nondeterministic_imports` fails because `decision_core/rules.py` imports `random` (the seeded spikes draw). | engine builder | fixing: core-fix2 builder derives the draw from a hash of the seed, no import |
| 39 | Recorded $900 crate pickups land at different sample times in the replay (drift swinging ±900 with no sale); suspected cause of the 4/2 farm sale misses of item 25; unverified. | engine builder | open: part of the ceiling diagnosis (30) |
| 24 | Sell-and-rebuy timing: no recorded same-spot rebuild is faster than 35 ticks after the sale (p10 90, median 258); the economy step places 2 ticks after. Legal in the engine, not human. | same | open: the cycle's gap becomes a named parameter with the records' p10 (90 ticks) as default; to the economy builder after its current hand-back |
| 14 | closed in part: a plain farm's sell-and-rebuy is reproduced (cash drift over the cycle round 0 ±120 in 9 of 12 best-fidelity cycles, no direction), and the records favour "the rebuilt farm starts a fresh banana cycle" (12 exact matches with, 2 without, 18 nearer with, 5 nearer without). Not testable for rebuilt farms that become banks. | same | closed for plain farms; banks under 23 |
| 15 | closed: the 2-tick removal is engine behaviour; the records cannot show same-tick acceptance; superseded by 24. | same | closed |
| 25 | Unexplained in the same probe: some 4/2 farm sales miss by -2,400 to -6,900 and one record (DUEKVMD) by about +92,000; each shares a sample interval with other sales. | same | open: looked at again by the engine builder after 23 is fixed |
| 26 | Farm spots: four defects found when the earlier fix was finally run (computed spots counted as pro spots, so the refused corner (20, 20) on `game` was still chosen first; corner tie with no anchor; farms scattered; no spot on a map with placeable cells). | `wt/farm-spot`, probe on 8 map sides | fixed and shown (e6a07b0d: refusals never return a spot, six farms cluster, first farm at tick 721 on park in a real game); closes 16 |
| 27 | No HUD dead zones: spots the simulator accepts and the real client refuses (the powers bar) are found only by a refused action each. | same | fixing: farm-spot builder derives the regions from the screen layout or from every refused / accepted placement in the recorded live sessions |

## From M0 core fixes (merged to main after one smoke game)

| # | issue | found | state |
|---|---|---|---|
| 17 | The six core fixes were shown only by one short game against the script (165 decisions, none held back). None was observed doing its job: acting while lives fall, the reserve, the affordability filter, spikes still placed when round 1 ends early, the live `not_enacted` path. | m0-core hand-back | open: read these from league game rows and decision logs (flags `rows_predate_last_action`, `p1.reserve`, refused-for-cash count 0, the spikes action present in every game); the live path can only be shown on a recorded-session replay or a live match |
| 18 | Later cancels inside the live transaction runner are not hooked to `not_enacted` (a newer decision exists by then). | m0-core hand-back | accepted for now: live only; listed for the live block (M5) |
| 19 | The M0 reserve floor ($1,000 from round 7) is above the winners' 75th percentile of cash held; it came from the strategy survey. | A-1 table | fixed on main 43800aab (winners' median lowest cash: 150 from round 4, 300 from 10, 500 from 15, 350 from 20); closes when item 17's run shows `p1.reserve_floor` following it |

Working now (2026-11-12, after the owner's second instruction to correct skipped bugs before new work): 17 and 18 in
`wt/m0-verify` (each fix shown by a probe run and fixed where wrong; `not_enacted` by decision token so later
cancels are covered: 18 is no longer accepted, it is being fixed); 14 and 15 in `wt/probe-cycle` (recorded pro
sell-and-rebuy cycles replayed against the recorded cash); 16 in `wt/farm-spot` (the spot shown on four maps, both
sides, with refusals); 20 and 21 in `wt/eco-a1`; 1 and 2 in `wt/league`. Decision on 10: `farm_rebuys` becomes
"none" (winners sell and rebuild on purpose) and the withdrawals line leaves the scorecard; applied in the league
integration task with 3-9. No new feature work starts until these are closed.

**2026-11-12, closed by `tools/probe_core.py` runs (merged to main):** 17 (each of the six fixes shown; three more
defects found and fixed: the opening spikes fired at tick 0 in every game ignoring the draw; the hold-back lasted
180 ticks, not 120; a farm move refused by the reserve left no trace), 18 (decisions are tracked by token: the live
Runner reports every transaction that ends unsent or partly sent, the headless queue reports dropped steps, the
core undoes exactly that decision's memory; one pending urgent transaction live so a P1 answer starts on the frame
the in-flight step ends), 19 (the reserve floor follows the winners' numbers in every record of four games).

| # | issue | found | state |
|---|---|---|---|
| 32 | Live: a step that fails verification after it was submitted counts as sent, so the core is not told. 8-11 % of live sends failed verification (`send_queued`) in the three latest sessions, and two failures block that bloon for the round; whether those sends really went out and were paid for was never checked. | report §4 item 12; m0-verify hand-back | fixing: facts from the recorded sessions first (did cash fall and the send appear on his field after a failed verification), then the fix that follows |

| 32a | Facts (9 arena sessions, 858 sends): of 98 failed verifications 27 sends really went out and 71 did not, all 71 clicked into a full send queue (5 of 5); the old check also passed 28 sends that never went out (it let a send claim the next send's wave). Fixed in `live/` (each wave goes to the send whose click started last before the snapshot that shows it; a send with no wave 0.5 s after its click did not go out and is reported not run; a full-queue failure is no strike): offline replay 857 of 858 correct (old 803), none that failed to go out counted as sent. | m0-verify 5bd8fbce | fixing the remainder: never click into a full queue (wait for room); run the new path through the real loop on a recorded session. Not possible before a live match: the gate's true click times in a real client |

| 32 | closed as far as it can be offline (merged to main): no send is clicked into a full queue (replay of 9 sessions: 858 clicked, 0 into a full queue, the 98 recorded full-queue clicks become waits of 16 ticks at the median); the real loop ran a recorded session for 26,000 ticks with the gate, the snapshot log and the ledger live and no error. | m0-verify 261fbe7d, 8ae0398a | accepted remainder, for the live block (M5): the verdict reaching an actuation row with verification on at real speed needs a real client or a replay option that re-issues recorded actions (not built) |

## Known limits carried from the report (worked under plan §5.5, listed so they are not forgotten)

Send verification failing on 8-11 % of live sends (E7, unchecked); the loss-reading tool cannot read table-core
logs (E8, replay tool fixed, `match_reading.py` not); the corrupt late send-model cells (E6); the self-model in
forecasts (B1); the calibration key (E5).
