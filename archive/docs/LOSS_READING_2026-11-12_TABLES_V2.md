# Loss reading: `tables-v2-e57782f-44136fa3`, 16 games, 16 deaths (2026-11-12)

Answer first: the table core dies early because it never buys anything that pops bloons. In 13 of 16 games its
loadout is Banana Farm / Glue Gunner / Heli Pilot and its "defence" is Glue Gunners (up to six, $6,000); the
opponents sent only small sends. It spends about as many dollars on defence as the winners do, on the wrong tower.
Three things in the code produce that, none of them fixed on main:

1. The lab's P(death) is far too low: a simulated future in which the bot dies is read as P(death) 0.152, so
   doing nothing "passes" with nothing on the board.
2. Every rule that buys defence takes the **cheapest** row that "passes"; when everything passes, that is the
   cheapest tower (Glue Gunner, $325) and its cheapest upgrades, then free targeting changes.
3. Lives lost below death cost nothing anywhere in the decision.

Marks: **[V]** = read from a row, a log line or a code line (path given); **[I]** = inferred.

Sources: rows `game_data/league/games/tables-v2-e57782f-44136fa3/fast.jsonl` (line n = row n below; `rounds`,
`actions`, `fc`, `opp_react`), logs `game_data/league/logs/tables-v2-e57782f-44136fa3/*.jsonl.gz` read with
`tools/tables_log.py` (`--kind answer`, `--rows`), code in `wt/v-tables-v2-e57782f-44136fa3/bloonsim/` (line
numbers are that worktree's), search rows `game_data/league/games/search-e57782f-44136fa3/fast.jsonl`, reference
`game_data/league/reference.json` (`splits.all.lines`).

Limits of this reading, up front:

- The decision's `reason` text could not be read: no allowed tool prints it (`tables_log.py` prints the decision id
  and the rule tag `how`; the logs are gzip). Reasons below are the rule tag (`r0` opening, `r3` pre-emptive,
  `r4` farm, `r5` eco, `p1` = R2 with a passing answer, `lethal` = R2 with nothing passing) plus the rule's code.
- The rows do not say **which bloons** the opponent sent, only dollars per round (`o_sent`), and every dollar is
  booked as eco (`o_sent == o_eco_sent` in all 16 rows, even $2,977 in one round). "What killed it" is therefore
  dollars sent in the death rounds plus the natural rounds, not a named send.

## 1. Per game

All [V] from the row's `rounds` / `actions` and the log. "Lost" = `b_lost` per round. "Sent" = the opponent's
`o_sent` in that round. Defence = what stood at death (types from `actions`, value `b_def_value`).

| # | fixture, map, opponent (kind) | death | lives lost by round / opponent sent | defence and cash at death | last defence decisions (tick, id, rule) |
|---|---|---|---|---|---|
| 1 | DUDOHBO/1~s snowfall, Apprentice/Tack/Chipper (recorded) | r4 t3975 | r3 135, r4 15 / r2 $575, r3 $500 | 2 Glue (2-1, 0-0) $1,220; cash $546 | t3504 up glue 0→2 (lethal); t3672 place 2nd Glue (lethal); t3834, t3888 targeting (lethal) |
| 2 | DUEKMRR/1#0 temple, Dart/Farm/Super (reacting) | r7 t9700 | r4 61, r5 46, r6 34, r7 11 / r4 $630, r6 $480 | 3 Darts $2,195; cash $728 | t6162-6246 up dart (r3, chosen 4 times); t6696 place Dart (p1); t7968-8388 dart ups (lethal); t9564 place Dart (lethal) |
| 3 | DUDOBUD/0~s ink_blot, Farm/Buccaneer/Apprentice (recorded) | r4 t4031 | r2 16, r3 65, r4 73 / r2 $250, r4 $168 | 2 Glue $1,490; cash $694 | t2904 up glue 0→2 (lethal); t2922 place 2nd Glue (lethal); t3522, t3528 targeting (lethal); t3948 up glue (lethal) |
| 4 | DUDOSGL/1#1 temple, Dartling/Cobra/Boomerang (reacting) | r7 t7678 | r3 47, r4 76, r7 29 / r4 $294, r6 $804, r7 $744 | 4 Darts $3,045; cash $662 | t6858, t6888 dart ups (lethal); t7170 place Dart (lethal); t7212-7626 ups and targeting (lethal) |
| 5 | DUDOWXK/0#0 roadblock, Dart/Farm/Super (reacting) | r9 t12225 | r3 42, r7 20, r9 76 / r6 $2,047, r8 $2,977, r9 $1,650 | 6 Glue $6,000; cash $1,591 | t11238-11526 glue ups (lethal); t11724 place 6th Glue (lethal); t11742-11790 four targeting changes (lethal); t11988 targeting (lethal) |
| 6 | DUDOLAP/1#0 offside, Cobra/Dartling/Boomerang (reacting) | r3 t3912 | r2 29, r3 121 / r2 $375, r3 $125 | nothing until t2967, then 1 Glue $595; cash $1,076 | t2178-2370 hold (lethal) five times; t2424 spikes, t2436 Boost refused; t2958 place Glue 1-0 (lethal); t3270, t3810 glue ups (lethal) |
| 7 | DUDOWTM/0#1 baggage_claim, Boomerang/Farm/Dartling (reacting) | r4 t3910 | r2 40, r3 96, r4 14 / r2 $325, r3 $50 | 2 Glue $1,340; cash $407 | t3168 up glue 0→2 (lethal); t3450 place 2nd Glue (lethal); t3708-3888 targeting and one up (lethal) |
| 8 | DUDOPBC/1~s snowfall, Farm/Super/Ninja (recorded) | r8 t10184 | r7 123, r8 23 / r7 $1,740 | 3 Glue $3,315; cash $1,240 | t9264-9336 Boost, 3rd Glue, glue ups (lethal); t9474, t9558, t9906, t9930 targeting |
| 9 | DUEKVHW/0#0 supermonkey, Cobra/Boomerang/Heli (reacting) | r4 t4235 | r3 73, r4 78 / r2 $400, r3 $450, r4 $319 | Glue 1-1 + Heli 0-0 $1,795; cash $1,465 | t2676 place Heli (r0, the opening line); t3336 sell farm for a glue upgrade (lethal); t3396 targeting; t3678, t4158 glue ups (lethal) with $1,475-1,585 in hand |
| 10 | DUEKWHY/0~s supermonkey, Apprentice/Farm/Chipper (recorded) | r8 t11235 | r1-r7 0, r8 150 / r8 $1,374 | Glue + Heli, $1,525 flat from r2 to r7; cash $695 | t10794 targeting (lethal); t10878 hold (lethal); t10968 up Heli 0→1; t10992 up glue; 92 lives gone by t11154 |
| 11 | DUEKDLA/0#1 baggage_claim, Boomerang/Farm/SpikeFactory (reacting) | r7 t8362 | r2 25, r4 30, r7 68 / r4 $798, r6 $420, r7 $420 | 3 Glue $2,715; cash $1,717 | t7350 place 3rd Glue (lethal); t7494, t7518, t7578 targeting (lethal) |
| 12 | DUDLYPA/0#0 offside, Dartling/Farm/Glue (reacting) | r7 t8207 | r3 27, r4 21, r6 84 / r6 $840 | 4 Glue $4,180; cash $605 | t7020-7218 four targeting changes (lethal) with $1,167-1,520; t7518-7710 glue ups (lethal) |
| 13 | DUDODUO/0~s supermonkey, Engineer/Farm/SpikeFactory (recorded) | r10 t11027 | r4 67, r5-r8 76 / r7 $720, r9 $486 | 6 Glue + Heli 0-1 (placed t6819, 104 lives already lost) $5,625; cash $2,097 | t9198 targeting; t9672 up glue; t10128-10536 five targeting changes (lethal) with $1,455-1,776 |
| 14 | DUEMSTO/0~s indoor_pools, Apprentice/Dartling/Chipper (recorded) | r3 t3479 | r1 19, r2 24, r3 107 / r2 $425, r3 $400 | nothing until t2295, then 2 Glue $1,490; cash $930 | t2286 place Glue 1-0 (lethal); t2562 place 2nd Glue; t3060 sell farm for glue ups (lethal); t3390 up glue (lethal) |
| 15 | DUDORPM/1~s the_rift, Farm/Dartling/Glue (recorded); bot Farm/Engineer/SpikeFactory | r7 t8001 | r6 61, r7 89 / r5 $168, r6 $420, r7 $180 | 1 Engineer 1-0, $950 flat from r1 to r6, then $2,200; cash $676 | no defence decision between t774 and t7326; t7326 up Engineer (p1); t7890 place 2nd Engineer (lethal); t7950 up (lethal) |
| 16 | DUDOKRY/0~s farmyard, Farm/Sniper/Apprentice (recorded) | r8 t10063 | r3 29, r4 40, r5 34, r6 18, r8 29 / r4 $336, r8 $1,650 | 5 Glue $3,010; cash $1,398 | t7260, t7320 glue ups (p1); t9798 place 5th Glue (lethal) with $1,603; t9822-9864 three targeting changes (lethal) |

Facts across the table:

1. No opponent rushed. The largest single round of sends was $2,977 (game 5, round 8); 11 games died with the
   opponent never above $800 in a round. [V]
2. Ten of the 13 default-loadout games never placed a Heli Pilot (games 1, 3, 5, 6, 7, 8, 11, 12, 14, 16); game 13
   placed one in round 6; games 9 and 10 got one from the map's opening line (R0), not from a defence rule. [V]
   `actions` of each row.
3. Cash at death was above $1,000 in 7 games (5, 6, 8, 9, 11, 13, 16) and above the Heli's $1,200 in 5. [V]
4. The bot's loadout is not from the fixture: `bloonsim/league/game.py:133` `bot_towers_for` gives the same
   per-map best loadout to both cores (Farm/Glue/Heli on 13 fixtures). [V]

## 2. Causes

Each game has one main cause here; causes A-C act in all 16.

### A. Glue-only defence: the cheapest "passing" row is bought, not one that works. 9 games (1, 3, 5, 7, 9, 11, 12, 13, 16)

- Evidence: 26 Glue Gunner placements and about 70 glue upgrades across these games against 3 Heli placements [V]
  rows' `actions`. Game 5 at t2958-3012: the row `sell:24|place:HeliPilot` ($1,200, P(death) 0.000) was on the
  table; the core took `sell:24|cmp:place:GlueGunner&up:54.1->22` ($925, P(death) 0.002) [V] log, `--rows`.
- Code [V] `decision_core/rules.py`: R3 l.747-758 "the cheapest passing upgrade (else new tower)"; R2 l.649-653
  with `_prefer` l.824-829 (cheapest, then upgrade > targeting > new tower); emergency farm sale l.681-688
  `min(cost)`; "lethal" l.690-693 lowest P(death) among rows the cash pays. No line compares what a row does to
  bloons.
- Why "passing" does not separate rows: cause B. With the hold at 0.016-0.022, every row "passes" or sits within
  noise of the hold.
- Search core on the same fixtures [V] its rows' `actions`: in 7 of its 9 default-loadout games it sold the farm
  (and the Glue) at t1455-1899 and placed a Heli by t1509-1947 (games 1, 3, 5, 6, 8, 9, 10); in 7 and 11 the Heli
  came at t5037-5103. Results: 1 died r10, 3 survived to the limit r9, 5 time win r12, 7 kill r7, 9 kill r7,
  11 alive at the limit r11; games 12, 13, 16 have no search row.

### B. The lab said "holds" and was wrong: a dead fork reads P(death) 0.152. Main cause in 5 games (2, 4, 8, 10, 15); enabling in all 16

- Evidence: `worst threat ... pd 0.152` is the standing value in every log from round 2 (for example game 6
  t1428: `40xBlueSpaced1 p 0.087 pd 0.152`, hold P(death) 0.016, board empty) [V]. 0.152 is what the calibration
  returns for a fork in which we lose all 150 lives: `lab/defence.py` docstring l.55-64 states "a dead fork (F =
  150) reads 0.152 on the pooled row" [V]; that the rounds 2-9 cells also top out there is [I] from the constant.
- So hold P(death) = about 0.1 (chance he sends it) x 0.152 = 0.016, under the floor 0.02, with no tower. [V]
  arithmetic on the log lines; formula `defence.py` l.42-43.
- Report §5 says the same in aggregate: forecasts of 0-2 % came true 12.9 % of the time, 2-10 % came true 29.9 %
  [V] `game_data/league/REPORT.md` l.115-120.
- Game 10: hold P(death) 0.001-0.05 through round 8 at 150 lives; 150 lives lost between t10992 and t11235 to
  $1,374 of sends; meanwhile $2,250 went to eco sends in that round. Game 15: one Engineer for six rounds, no
  defence decision t774-t7326, eco $966 and $1,344 in rounds 5-6. Game 8: 150 lives to round 6, then 123 lost in
  round 7. Games 2 and 4 (Darts): defence $985-1,275 in rounds 3-4 while 47-76 lives a round leaked and the hold
  read 0.02-0.03. [V] rows and logs.
- Search core: survived 2, 4 (time win, kill r25), 8 (r15); died in 10 as well (r11); 15 not played.

### C. Nothing on the board in rounds 1-3. 2 games (6, 14)

- Evidence: game 6 lost 29 lives in round 2 and 121 in round 3 to $500 of sends plus the natural rounds with no
  tower until t2967; game 14 lost 19 lives in round 1 itself [V] rows. The farm ($1,100) was the first purchase
  (R0), then a farm tier (R4) and Red eco sends (R5).
- Game 6, t2256-t3810: the only row that passed was `sell:41|place:HeliPilot` (P(death) 0.002); the core held
  (`hold (lethal)`) [V] log `--rows`. The farm sale was not allowed: `rules.py` l.601 `recent` (touched in this
  round or the last), l.609-610 `sells_ok`, used at l.681 and l.690; the farm was placed in round 1 and tiered in
  round 2 (t1497), so it could not be sold until round 4; the bot died in round 3. [V] code; that this was the
  blocking test is [I] by elimination (the row was payable: $486 + the farm's sale).
- This is open issue 41 seen in the league: holding everything for the first farm leaves rounds 1-3 undefended
  when the cheap tower does not pop.
- Search core: game 6 time win at round 13 (farm and Glue sold at t1695, Heli at t1743); game 14 not played.

### D. Cash to eco sends and farm tiers ahead of defence. Contributing in 8 games (2, 5, 6, 8, 10, 13, 15, 16)

- Evidence in section 3: eco spend 2 to 4 times the winners' p75 in rounds 3-5. R5 keeps only the "reserve" =
  the cheapest passing paid row (`rules.py` l.619-623, often a $120 glue upgrade) [V].

### E. Decisions spent on free targeting changes while lives fall and cash sits. Contributing in 7 games (5, 8, 11, 12, 13, 16, 9)

- Evidence: game 5 t10344-t11238, 7 targeting changes in a row with $1,296-2,411 in hand; game 13 t10128-t10536,
  five with $1,455-1,776 [V] logs. One rule acts per decision and a free row is always the cheapest. The rows'
  P(death) differ only by fork noise (game 5 t3546: `tgt:449->Close` 0.021 against hold 0.021) [V].

### Not a cause

- Opponent seats: nothing in the rows shows a seat behaving unlike a pro; sends were small. No game is put down
  to the league. [V] `rounds`, `opp_stats` (no refused, 0-3 dropped actions per game).
- Never attacked: R6 starts at round 6 (`min_attack_round`) and sits after R2; from round 6 the hold was failing
  or the best kill read 0.000-0.001 (game 10) [V]. Correct given the state.
- Spikes at tick 9: wasted (used before round 1) but not fatal. Fixed on main.

## 3. Defence spend and cash against the winners

Bot = median of the games still alive at that round's end ([V] from `rounds`, medians computed by hand); winners =
`reference.json` `splits.all.lines` p50 (p75 in brackets where it matters).

| round | games | bot defence value | winners' defence p50 | bot cash | winners' cash p50 | bot eco spend | winners' eco p50 (p75) |
|---|---|---|---|---|---|---|---|
| 1 | 16 | $163 (8 games at $0) | $450 | $345 | $610 | $0 | $0 (0) |
| 2 | 16 | $835 | $851 | $400 | $500 | $250 | $175 (275) |
| 3 | 14 | $1,340 | $1,201 | $355 | $680 | $313 | $0 (125) |
| 4 | 10 | $1,658 | $1,601 | $473 | $753 | $643 | $336 (546) |
| 5 | 10 | $1,840 | $1,851 | $717 | $656 | $756 | $0 (294) |
| 6 | 10 | $2,328 | $2,151 | $508 | $608 | $474 | $300 (660) |
| 7 | 5 | $3,315 | $2,551 | - | $848 | - | $0 (600) |

1. From round 2 the bot's defence dollars equal the winners' median. The dollars are in Glue Gunners. The
   reference line "defence value" cannot see this; a "defence below half the pros'" rule (R3's second trigger)
   cannot either.
2. Round 1: half the games have nothing; the winners' median is $450.
3. Cash is 20-50 % under the winners' through round 4; eco spend is above their p75 in rounds 3-5.
4. Whether the reference's `cash_unspent` is sampled at the same moment as the row's `b_cash` (round end) was not
   checked.

## 4. Changes

None of these is on main: `git diff e57782f HEAD` touches no file under `bloonsim/lab/` except `scheduler.py`,
and in `rules.py` only the memory / undo, the rush guard, the reserve numbers and the spike wait [V].

Already fixed on main (not causes of these deaths): spikes wait for round 1; `reserve_by_round` lowered from
$1,000 at round 7 to $150-500; decisions undone by token; kill-rush loop guard (33).

| # | cause | kind | brief |
|---|---|---|---|
| F1 | B | bug (the forecast is wrong by the report's own §5 table) | `bloonsim/lab/defence.py`, `p_death_of` (l.162): a fork reading whose raw lives lost is at or above `need` (we are dead in the fork) reads P(death) 1.0, not the calibrated value. Named field on `DefenceLab` `dead_fork_is_death: bool = True` so the league can switch it off. Nothing else in the calibration changes. Then the recalibrator (plan §4) refits the survive table on the bot's own league rows (`fc` against the outcome), which is the lasting fix. |
| F2 | A, C, E | behaviour (plan §5.5 B2 and B4; challenger) | `bloonsim/decision_core/rules.py`, `RuleCoreV2.decide`. Add `expected_leak(row)` = the row's `natural_lives_lost` x `p_none` + the sum over `per_threat` of p x raw `lives_lost` at the worst horizon (raw fork leaks, not calibrated). Replace "cheapest passing" in R2 (l.649-653), R3 (l.747-758), the farm-sale emergency (l.681-688) and "lethal" (l.690-693) by: among rows the cash (or cash plus allowed sells) pays, the largest `(expected_leak(hold) - expected_leak(row)) x life_price / priced_cost`, with the death floor kept as the hard filter first. `life_price` is a named field (dollars per life, multiplied by `150 / lives`), start $20, tuner range $5-100: there is no trusted price yet, so it is a parameter, not a constant. If `lab/defence.py` does not publish `p_none` per horizon on the row, add it to the row (it is computed at l.42). |
| F3 | A, E | bug (an answer that changes nothing is not an answer) | Same function, where `defensive` is built (l.612): drop any row whose `expected_leak` is not at least 1 life below the hold's. Removes glue rows that pop nothing and targeting rows that differ by noise. Free rows that do lower the leak are taken together with the paid row of the same decision, not instead of it (compound the best free row into the chosen row's actions). |
| F4 | C | bug (the anti-churn guard blocks the only surviving answer) | `rules.py` l.609-610 `sells_ok` and its uses at l.681 and l.690: in the R2 emergency a farm or bank may be sold even if placed or tiered in the last two rounds. Named field `emergency_sells_recent_farms: bool = True`. Defence towers stay unsellable. |
| F5 | C, D | behaviour (issue 41's priced exception; challenger; needs F2) | `rules.py` R0 farm step (l.702-720), R4 (l.765-800) and R5 (l.802-819): an economy spend is taken only when its `eco_value` exceeds `life_price` x (expected leak with the spend - expected leak of the best defence row the same cash buys). R4 already has the move's own ANSWER row (`by_key`, l.785); R5's reserve (l.619-623) becomes the cost of the row F2 would buy next while the hold's expected leak is above 0. No "defence first" rule: the farm still comes first whenever the leak it causes is cheaper than what it earns. |
| F6 | A | behaviour (replaces a proxy) | `rules.py` l.739-746: R3's trigger "defence value below `defence_floor_share` x the pros' p50" is a dollar proxy that Glue Gunners satisfy. With F2 the trigger is "the hold's expected leak over the horizons is above 0"; set `defence_floor_share` default to 0 (kept as a field). |
| F7 | minor | bug | `bloonsim/lab/answers.py`: a power row is offered while the engine refuses the power as locked (5 `power_locked` refusals: Tower Boost at t2445 and t3045 in game 6, t1641 in game 14; Red Hot Spikes at t2253 in game 14 and t2349 in game 3 [V] `actions`). Do not enumerate a power the engine's own check refuses at the base tick. Why it was locked was not determined. |
| F8 | minor | bug | `decision_core/player.py`: an R3 answer waits behind a running eco chain (only `p1` / `lethal` / kill pre-empt, l.41-42 on main): the same R3 row was chosen 4 times over 72 ticks and landed 110 ticks after the first choice (game 1 t2910 to t3021; game 2 t6162-6246) [V] `fc` and `actions`. A defence answer of any rule pre-empts a queue of eco sends. |

Order: F1 and F4 are small and stand alone; F2 + F3 + F6 are one challenger; F5 a second challenger on top. F1
alone will make the hold fail early, and without F2 the core will still answer with Glue Gunners (cause A), so F1
should not be judged by itself.

Plan §5.5: B2 and B4 already cover F2 / F3 / F5. To add as new lines: F1 (a dead fork is a death), F4 (the
emergency may sell a fresh farm), F7, F8.

## 5. Not determined, and doubts about the league

1. Which bloons killed the bot in each game. Needed: the opponent's sends per round by bloon type in the row
   (today dollars only), or a reader for the seat's side of the log.
2. Whether the glue rows really read "no pops" in the forks. The rows carry raw `lives_lost` per threat; printing
   the hold's and the glue row's raw leak side by side for one decision (game 5 t3012) settles F3's size. No
   allowed tool prints those fields.
3. Whether the Heli row at $1,200 was on the table in the late rounds of games 5, 11, 13, 16 (cash was there).
   `tables_log.py --rows` shows the top three rows only.
4. The exact calibration cells read in rounds 2-9 (the 0.152 ceiling is taken from the docstring and the logs).
5. League: every opponent dollar is booked as eco (`o_sent == o_eco_sent`), so the row cannot tell a rush from
   eco; the scorecard's rush lines will be empty for the opponent.
6. League: survival fixtures give the recorded seat 100,000 extra lives (the logs show `150/100150`) and the row
   then shows negative lives (-256, -128): issue 43, seen again.
7. League: 17 table-core logs, 16 rows. `tables-v2-e57782f-44136fa3__DUEKAYD_1_1__fast.jsonl.gz` has no row in
   `fast.jsonl` (the search core has that fixture). Either a game was cut at a stop or a row was lost.
8. League: both cores are given the per-map "best" loadout, 13 of 16 times Farm/Glue/Heli. The league so far
   measures the bot on one loadout whose cheap tower does not pop; fine for a verdict between versions, narrow as
   a strength number.
9. Search rows exist for 11 of these 16 fixtures (not 12, 13, 14, 15, 16), so "search survived the same fixture"
   is known for 11 games only.
