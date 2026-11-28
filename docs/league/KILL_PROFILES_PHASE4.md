# Kill profiles and build notes for Phase 4 (goldenPlan Task 4.1 -> 4.2)

2026-11-27. Read-only: `REFERENCE_FWC_2026-11-27.md`, `KILL_FACTS_2026-11-25.md`, `PRESSURE_FACTS_2026-11-25.md`,
`P2_MAIN_LOSSES.md`, the game data, and `react.py` / `player.py` / `plan.py` / `map_spots.py` on `main` at
`40b93e14`. No fork and no game was run. "Verified" = read in the code or the data; "unverified" = not run, or not
read in a record.

## A. Rush profiles

### A.1 Send table (game data)

Files: `game_data/Assets/JSON/BloonSetDefinitions/<name>.bloonset`, keys `Cost`, `Quantity`, `Interval`,
`UnlockRound` (loaded by `bloonsim/data/sends.py:45-64`, priced by `bloonsim/match/sends.py:107` `quote`).
Rules: `game_data/Assets/JSON/GameModeDefinitions/Default/Default.mode:37-42`: `BloonUnlockRoundOffset` 2,
`BloonUnlockRoundMultiplier` 1.0, `CamoUnlockRound` 12, `RegenUnlockRound` 8, `CamoCostMod` 2.2, `RegenCostMod` 1.8.
Sendable from round = `UnlockRound + 2` (`match/sends.py:78-85`); camo from round 12, regrow from round 8, with no
offset (`match/sends.py:88-92`). MOAB-class sets take no camo / regrow price or status (`match/sends.py:70`).
RBE per bloon: `decision_core/danger.py:22-26`. "n/60 s" = the count cap of one stream in `react.rushes`
(`react.py:1010`: 60 s / (Quantity x Interval)). The round column agrees with every send round in the two fact docs.

| set | bloons | cost | regrow x1.8 | camo x2.2 | camo regrow x3.96 | file UnlockRound | sendable from round | RBE of one send | n/60 s |
|---|---|---|---|---|---|---|---|---|---|
| YellowGroup1 | 5 | 75 | 135 | 165 | 297 | 6 | 8 | 20 | 200 |
| PinkGroup1 | 3 | 90 | 162 | 198 | 356.4 | 8 | 10 | 15 | 400 |
| LeadSpaced1 | 2 | 90 | 162 | 198 | 356.4 | 8 | 10 | 46 | 22 |
| WhiteGroup1 | 3 | 125 | 225 | 275 | 495 | 9 | 11 | 33 | 200 |
| ZebraSpaced1 | 3 | 125 | 225 | 275 | 495 | 9 | 11 | 69 | 37 |
| BlackGroup1 | 3 | 150 | 270 | 330 | 594 | 10 | 12 | 33 | 200 |
| RainbowSpaced1 | 1 | 150 | 270 | 330 | 594 | 10 | 12 | 47 | 60 |
| ZebraGroup1 | 3 | 220 | 396 | 484 | 871.2 | 11 | 13 | 69 | 200 |
| RainbowGroup1 | 3 | 550 | 990 | 1,210 | 2,178 | 11 | 13 | 141 | 166 |
| LeadGroup1 | 4 | 200 | 360 | 440 | 792 | 13 | 15 | 92 | 75 |
| CeramicSpaced1 | 1 | 300 | 540 | 660 | 1,188 | 13 | 15 | 104 | 60 |
| CeramicGroup1 | 1 | 450 | 810 | 990 | 1,782 | 16 | 18 | 104 | 300 |
| MOABSpaced1 | 1 | 1,500 | - | - | - | 16 | 18 | 616 | 12 |
| MOABGroup1 | 1 | 1,500 | - | - | - | 18 | 20 | 616 | 120 |
| BFBSpaced1 | 1 | 2,500 | - | - | - | 18 | 20 | 3,164 | 15 |
| BFBGroup1 | 1 | 2,500 | - | - | - | 20 | 22 | 3,164 | 100 |
| ZOMGSpaced1 | 1 | 9,000 | - | - | - | 20 | 22 | 16,656 | 10 |
| ZOMGGroup1 | 1 | 10,000 | - | - | - | 22 | 24 | 16,656 | 60 |

Powers (`game_data/Assets/JSON/PowerDefinitions/`): `TowerPower_Boost.power`: `Count` 3, `MaxCooldown` 30,
`MinCooldown` 15, +80 % attack speed for 12 s (its `Description`). `BloonPower_Boost.power`: `MaxCooldown` 30,
`MinCooldown` 10. Which of the two cooldowns `match.powers.cooldown_of` applies was not read.

### A.2 Profiles in the records

Source rows: `REFERENCE_FWC` "Sends" (FWC seats; sends of the whole round) and `KILL_FACTS` table 2 (the winner's
sends in the last 1200 ticks, any loadout) and table 3 (the loser's board and answer). Costs are the record's.
No record's rules are the bot's (powers such as Sell Freeze, Knock Out, Lightning Bolts, Damage Boost are in them;
plain `BloonPower_Boost` was used in no kill window, `KILL_FACTS` last section).

| kind | profile (composition x sends) | round | cost | record | the receiver then (lives; defence; answer) |
|---|---|---|---|---|---|
| bait | LeadSpaced1 x1-4 (one regrow) | 10-11 | 90-360 | DUDEDAG/1 r10 $252, r11 $360; DUEKWVA/0 r10 $90 | before a round-13 kill by the same seat; receiver's power use not read |
| bait | LeadSpaced1 x2 + PinkGroup1 x15-24 | 10-11 | 1,530-2,340 | DUEKFFT/0 r10, r11 | not read |
| bait | LeadSpaced1 x2 + YellowGroup1 x11 | 10 | 1,005 | DUDOBHC/0 | not read |
| bait | WhiteGroup1 x9 + PinkGroup1 x7 + YellowGroup1 x2 | 12 | 1,905 | DUDOBHC/0 | not read |
| bait | PinkGroup1 camo x22 | 12 (camo unlock) | 4,356 | DUEKCRA/0 | not read |
| bait | YellowGroup1 camo x35 | 13 | 5,775 | DUEKFFT/0 | not read |
| bait | WhiteGroup1 x39 + BlackGroup1 x1 | 16 | 5,025 | DUEKFFT/0 (two rounds before its MOAB kill) | not read |
| bait / kill | PinkGroup1 x18 + YellowGroup1 x10 + LeadSpaced1 regrow x1 | 10 | 2,532 | DUEKKVK (kill) | 35 lives; defence 3,151, three farms; he used Damage Boost at T-427 and bought 4 times |
| kill | PinkGroup1 x17 + WhiteGroup1 x9 + ZebraSpaced1 regrow x2 | 11 | 3,105 | DUEKAPK | 74; 5,350, no farm |
| kill | YellowGroup1 regrow x32 + BlueGroup1 x7 | 8 | 4,614 | DUEKFRG | 83; 2,501, three farms; he sold one farm, placed 4 Apprentices |
| kill | RainbowGroup1 regrow x27 | 13 | 26,730 | DUDOEDC/0 | Sell Freeze + Lightning by the sender |
| kill | RainbowGroup1 regrow x17 | 13 | 16,830 | DUEKWVA/0 | Sell Freeze by the sender |
| kill | RainbowGroup1 regrow x11 + ZebraGroup1 regrow x1 | 13 | 11,286 | DVVHYXB (also the bot's loss, `P2_MAIN_LOSSES.md`) | 137; 11,222; paid from 4,973 cash + 4 towers sold |
| kill | RainbowGroup1 regrow x16 + ZebraGroup1 regrow x2 | 14 (first 44 ticks) | 16,632 | DUDODGU | 108; 3,101; he used Damage Boost, sold his farm at T-87 |
| kill | RainbowGroup1 x16 + PinkGroup1 x4 (plain) | 13 | 9,160 | DUDOFVR | 100; 1,850 (one Engineer 3/0) |
| kill | RainbowGroup1 x18 + ZebraGroup1 x9 (plain) | 14 | 11,880 | DVVBELU | 97; 8,851; Sell Freeze + Super Boost by the sender |
| kill | ZebraGroup1 regrow x7 + ZebraGroup1 x2 + BlackGroup1 x2 (one regrow) | 13 | 3,632 | DUDEDAG/1 | Knock Out by the sender |
| kill | ZebraGroup1 x10 + YellowGroup1 x3 | 14 | 2,425 | DUDOBVS | 74; 5,897, five farms; one farm sold |
| kill | ZebraGroup1 x7 + WhiteGroup1 x7 + PinkGroup1 x2 + LeadSpaced1 camo regrow x1 | 13 | 2,951 | DUEKBFO | 61; 6,006 (Darts); Damage Boost at T-78 |
| kill | LeadGroup1 regrow x11 + PinkGroup1 x15 + YellowGroup1 x4 + LeadGroup1 camo regrow x1 + LeadGroup1 x1 + ZebraGroup1 x1 | 15 | 6,822 | DUDOPGU | 61; 9,251 |
| kill | LeadGroup1 x16 + RainbowGroup1 regrow x3 | 16 | 6,170 | DUDOXOR | 32; 4,201 (Ace 3/2); Damage Boost at T-448 |
| kill | LeadGroup1 x12 | 20 | 2,400 | DUDODGR | 19; 12,601 |
| kill | LeadGroup1 camo regrow x4 | 25 | 3,168 | DUDOKEW | 44; 63,445 (Supers, Ninjas) |
| kill, layered | MOABSpaced1 x1 + PinkGroup1 x68, then PinkGroup1 x12 | 18-19 | 8,700 | DUEKFFT/0 | 11; 13,900 (Supers 2/2 0/1); no farm |
| kill, layered | MOABSpaced1 x1 + RainbowGroup1 regrow x12 + PinkGroup1 x14 | 18 | 14,640 | DUEKUCB/0 | 7; 10,763; Damage Boost at T-471 |
| kill, MOAB | MOABSpaced1/Group1 x6 | 18 (first 286 ticks) | 9,000 | DUEKHHY | 32; 18,710 |
| kill, MOAB | MOABGroup1 x8 | 20-21 | 12,000 | DUAFLPX, DUEFLUO (with Improved Bloon Boost) | 52 / 146; 21,176 / 47,750 |
| kill, MOAB | WhiteGroup1 x12 + ZebraGroup1 x7 + LeadGroup1 x3 | 20 | 3,640 | DUAGFDM | 31; 15,751 |
| kill, MOAB | BFBGroup1 x2 + MOABGroup1 x1; LeadGroup1 x3 + BFBGroup1 x2 | 35; 23 | 6,500; 5,600 | DUAATBU; DUDOLAO | 7; 8 |
| kill, ZOMG | ZOMGGroup1 x5 / x9-10 | 34-49 | 50,000-100,000 | DUDOKRY, DUDOBHC/0, DUDOHXT, DUEKWXS | 98-140 |

Counts (`KILL_FACTS` section 2-4): 25 kills with sends in the window; cost median 6,750; one set only in 10 of 25;
the kill began in the first 300 ticks of a round in 4; the loser sent anything back in 3 of 25; the loser used a
power in 12, sold something in 13; the value he added to his defence between the first send and his death: median
1,750 (his cash + farm sale + income there: median 17,347).

Not read (gaps): which bait sends drew a Tower Boost from the receiver (the receiver's power ticks per send are in
neither doc; the recordings were not opened in the time box); the receiver's camo detection and lead popping per
send (table 3 lists his towers by type and tier only).

### A.3 Candidates the build adds (rows of `react.rushes`)

One-set rows exist today for every set above in plain / camo / regrow / camo regrow (B.1). Layered rows to add, each
a stream in send order, counts filled from the budget, each part only when `quote` says unlocked:

| name | stream | from round | budget split |
|---|---|---|---|
| lead + ceramic | LeadGroup1 regrow, then CeramicGroup1 (CeramicSpaced1 before round 18) | 15 | half / half |
| MOAB + rainbow | MOABSpaced1 x1 (MOABGroup1 from round 20), then RainbowGroup1 regrow | 18 | one MOAB, the rest Rainbows |
| MOAB + pink | MOABSpaced1 x1, then PinkGroup1 | 18 | one MOAB, the rest Pinks |
| BFB + MOAB | BFBSpaced1 (BFBGroup1 from round 22), then MOABGroup1 | 20 | half / half |

## B. Build notes (files on `main`)

Constants: `bloonsim/decision_core/plan.py:57-91` (`DEFEND_MARGIN` 1.25, `RUSH_TICKS` 3600, `RUSH_N` 3,
`KILL_MARGIN` 1.25, `KILL_AHEAD` 2.0, `KILL_FORKS` 12, `KILL_LAG` 450, `RACE_AFTER_OURS` True (already),
`ANSWER_PACE_TICKS` 51, `KILL_FARM_SHARE` 0.7, `CHUNK_TICKS` 30). `SEND_QUEUE_SIZE` 5 (`bloonsim/constants.py:171`).

### B.1 The candidate set today

- `react.rushes` (`react.py:984-1019`): for each of `gd.sends`, as many of that one set as the budget buys, capped
  at 60 s of queue (`:1010`), in plain, camo, regrow, camo regrow where `quote` allows (`:1005-1014`; none for the
  MOAB class), Bloon Boost appended when ready (`:1002`). Kept: the 4 rows of each of the `RUSH_N` = 3 sets with
  most RBE of the plain row, and of the set with most RBE of each other `DamageImmunity` (`:1016-1019`).
- `react._top` (`react.py:1050-1058`): budget = our cash + every tower's sale (`funds()[-1]`); rows with
  RBE >= his lives x 1.25. `kill` forks the rows `_open` lets through (`react.py:1068-1087`, `:1387-1388`), most
  damage found before first, within `KILL_FORKS`.
- When it runs: `player.py:919-921`, only on a think whose defence check has one row and holds, no stream under
  way, nothing pending, no call-off this round. Desperation race: `player.py:910-917`.
- Omitted:
  1. Camo and regrow rows exist, but a set gets rows only by plain RBE rank. Arithmetic, unverified by a run: RBE
     per dollar is LeadGroup1 0.46, ZebraGroup1 0.31, YellowGroup1 0.267, RainbowGroup1 0.256; from round 15, with
     under about 15,000 (Yellow's 200-send cap), the three kept sets are Lead, Zebra, Yellow and RainbowGroup1 has no
     row unless its immunity class differs from Yellow's (`gd.bloons[...].damage_immunity`, not read).
  2. No layered stream: one set per row (`:1012-1014`).
  3. No choice by his camo detection or lead popping; the fork alone ranks (rows are not filtered by his board).
  4. Nothing below `need`: a send with RBE under his lives x 1.25 is never a row (`:1058`), so no bait.
- Build: in `rushes`, rank sets by the regrow row's RBE when regrow is sold (or keep the Rainbow and Ceramic sets as
  their own class in `first`), and append the A.3 layered rows. A layered row needs a name `_name` can parse
  (`react.py:1037-1039`: text after the first `"x "`) and the same name at every budget, because `kill` rebuilds a
  row per funding level by name (`react.py:1451-1452`) and `seen` is keyed by it.
  `rushes` is also `_threats`' list (`react.py:1161`): each new row can add one `_counter` fork a think (`:1136`).

### B.2 His reaction in the forks today

- `_answer` (`react.py:1528-1593`): starts at the first chunk at or after `at` in which a bloon of ours is on his
  track (`:1557`), first order one median latency later (`:1559`), then one order per 51 ticks (`:1572`). First
  order: farms sold, least first, while the sum stays within 0.7 of all farm sales (`:1573-1582`). Each order: the
  costliest answer of `answers()` on his board that his cash pays (`:1583-1584`); income as the fork pays it.
- His powers: `run(..., foe=True)` presses every defensive power he holds that the engine takes, each chunk in
  which a sent bloon is on his track (`react.py:311-315`, `powers` `:657-678`; Tower Boost only while a defence
  tower stands, `:671`).
- `kill` uses it: pre-check of his board without our sends (`:1398-1403`); per level a fork on his board as it
  stands, then, when that reaches `need`, a fork with `_answer` (`check`, `:1421-1435`); Bloon Boost order
  (`:1471-1476`); `_race` (`first`, `:1437-1446`).
- Missing for goldenPlan's rule:
  1. He never saves: every 51 ticks the costliest thing his cash pays is bought, so cash arriving by income goes to
     small upgrades and a later large buy (DUEKFFT/1: a second Super Monkey at tick 18,028) is not in the fork.
     Unverified that this is why that fork said kill (rows of that think not read). Build: when no answer is
     affordable at an order but one will be from his income before the fork's end, wait for the costliest such
     answer (one branch in `buy`, `:1583-1586`).
  2. He sells farms only, never defence towers, in `_answer` and `_counter` (`:1135`, `:1575`); DVVHYXB paid a rush
     with four defence towers sold.
  3. The race (`_race`, `react.py:1096-1118`) has no `answer`: he sends his counter and buys nothing, and the fork
     stops when he has lost `need` (`run` `:322`). Our side is judged only up to that tick (B.4).
  4. Branch (b), "liquidation": nothing compares the two economies after the rush. Available: `economy_of`
     (`react.py:332-347`) on the answered fork's end state (`fork(...)[3].state`, the rollout, `:324`). Build: a
     send that fails `dmg >= need` after his answer still starts when it is paid from cash only (level 0, no sale),
     the survival fork of B.4 holds, and at the answered fork's end `economy_of(end, me) > economy_of(end, him)`
     with his farm sale value lower than at the start. Row state "LIQUIDATION". The comparison used here
     (ours greater than his) is the one decision in this note not taken from existing code; confirm or replace it.

### B.3 Boost-bait

- His Tower Boost state: `lab.answers.power_refused_now(state, gd, him, name)` (`bloonsim/lab/answers.py:122-144`):
  `power_no_uses` (`t.uses >= t.max_uses`), `power_not_ready` (`t.elapsed < cooldown_of`), None = ready. The
  tracker is `match.powers.tracker(state, him, name)`; his held powers `state.players[him].powers`. `powers()`
  (`react.py:657`) lists his ready defensive powers. Whether the live reader fills his tracker (uses, elapsed) from
  the game was not read: unverified, check before relying on it live.
- In the fork: with `foe=True` he boosts as soon as our bloons are on his track; there is no fork argument to keep
  him from it, and no return value that says he used it.
- Needed (in `kill`, before the candidates, when his Tower-category power is ready and no stream is under way):
  1. Bait rows: `rushes(state, me, gd, 0.15 * (cash + funds(state, me, gd)[-1][1]), pr)`, paid from cash only
     (cost <= our cash; no sale), no Bloon Boost in the stream.
  2. Fork A: `run(state, me, gd, stream=c[3], by=me, lag=0, foe=False, ticks=pr.KILL_LAG + pr.RUSH_TICKS)`
     with `answer=_answer(...)`: he buys, no power. "Leaks heavily" = `P.past(hurt, lives, opening) > 0`, the bar
     `kill` already applies to him at `react.py:1402`.
  3. Fork B: the same with `foe=True`; "burns Tower Boost" = an accepted `ActivatePower` of his Tower-category
     power in `f[3].state.action_results` (read as `_issued` reads sends, `react.py:1090-1093`).
  4. Bait = fork A past the bar. Returned as `((), stream, 0)`; `player.py:922-927` starts it as any stream.
     Cheapest such row first. At most 2 forks per row, inside `KILL_FORKS`.
  5. Survival: the bait sells nothing, so B.4's fork is not needed for it.
- Re-evaluation once his boost is used: the forks already drop the boost when the tracker refuses it (`powers`,
  `:670`). What blocks the re-fork is `_open` (`react.py:1068-1087`): its reasons are a tower of his gone, lives /
  money / round RBE, less cash. Add his ready defensive powers to what `seen` keeps (`note`, `:1410-1413`; the
  tuple read at `:1079`) and a reason "a power of his is used" when fewer are ready than at the last fork.
  `PlanPlayer._kill_seen` (`player.py:318`) carries it between thinks; the bait's own stream must be out first
  (`player.py:919`: no stream under way).

### B.4 The fault of DUEKFFT/1: defence sold for a kill that failed

- Where the sales are chosen: `funds` (`react.py:1022-1034`) gives three levels: nothing; every farm; every farm
  and every defence tower. `kill` tries them in that order (`:1448-1478`) and returns `sold(level)` of the first
  whose forks pass (`:1478`). `PlanPlayer._think` stores them (`player.py:924`) and `_send` issues one sale per
  call when the cash does not pay the next send (`player.py:1004-1006`).
- Why our survival is not checked:
  1. The damage forks (`fork`, `:1406-1408`; `check`) return our lost lives in `f[0]`; no caller reads it.
  2. `_race` (`:1096-1118`) is the only fork that reads our losses. It passes `need`, so `run` breaks at the first
     chunk in which he has lost `need` (`:322`), on a board where he buys nothing (no `answer`). `first` then asks
     only `hurt >= need and lost x 1.25 < our lives` (`:1444`): our losses up to his death in a fork in which he
     does not defend. What the sold board does against the rest of the round and the next round when he lives is
     never forked. `kill_holds` (`:1506-1525`) repeats the same two tests.
  3. `RACE_AFTER_OURS` (True, `plan.py:83`) only sets when his counter starts (`:1109-1110`): our first send plus
     his latency. It adds no survival test.
  4. The call-off (`player.py:889-895`) fires when a think's defence fork loses all our lives; at tick 18,120 the
     towers were already sold.
- The fix (one change, in `_race`, used by both `first` and `kill_holds`; the desperation race keeps today's fork):
  1. For the guaranteed kill, run the race fork without `need` and with `whole=True`, to
     `ticks = max(lag + pr.RUSH_TICKS, next_end(state, gd, pr))` (`next_end`, `react.py:102-109`: to the end of
     the next round, the horizon `defend` uses at `player.py:884`). In `run` a fork with `by=me` gives him
     1,000,000 extra lives (`:226-227`), so he does not die: the fork is "the kill failed", our board after
     `sales`, the round's own bloons of this and the next round, his strongest counter-rush (`_counter`), we buy
     nothing.
  2. Pass = `lost * pr.DEFEND_MARGIN < our lives` on that fork. `hurt >= need` is taken from the answered damage
     fork `check` already ran (`dmg`), not from this one.
  3. A level whose sales fail it is skipped (`continue` in the level loop, `:1462-1478`); the "every tower" level
     then passes only on a board that holds with nothing on it. No new level and no new constant.
  4. Fork count unchanged (the same one race fork per level); it runs longer (no early stop).
  5. `_top`'s budget (`:1057`) still counts every tower's sale; rows that only that money pays fail at step 3.
- Path length: `decision_core/map_spots.py` offers `spots(gd, sd) -> Spots(farms, defence)` only (`:42-50`). It
  uses `SpotField.path_distance()` (`maps_ai/spots.py:612`: each grid point's distance to the track) for farm
  scores (`map_spots.py:87`). It has no path length. The route length exists in the engine
  (`engine/paths.py:320` `route_length_lut`; a bloon's `route_length`, used in `danger.py:43`). The race is a fork
  on the real map, so travel time is the engine's; no path-length term is needed for the fix above.

### B.5 Kill forecasts that fall as the send grows (67 Yellow groups 103 damage, 93 groups 0)

Unverified (the rows of that think were not found in the docs; no fork run). Candidates in the code:

1. Most likely: `check` (`react.py:1429-1434`) writes two different quantities into the row's `damage`. Below
   `need`: the damage on his board as it stands (no answer forked). At or above `need`: the damage after his
   all-in answer (`:1431-1432`). 67 groups below `need` report 103; 93 groups reach `need`, are forked again with
   `_answer`, and report that fork's 0. Fits when his lives were above 82. Build: put both in the row
   (`stood` and `damage`), and print both in `row_words` (`:1631`).
2. A different funding level: the larger send needs sales; sales land 50 ticks apart (`landing`, `:41-50`) and each
   send waits for its cash (`run` `:302-303`), so it starts later inside the same fixed end
   (`ticks = start + KILL_LAG + RUSH_TICKS`, `:1408`).
3. Queue: 5 sends at a time (`run` `:300`), one chunk of 30 ticks per refill; Yellow's 60 s cap is 200 sends, so 93
   fit. Not a likely cause.

### B.6 Fork cost and the live deadline

- Per call of `kill`: at most `KILL_FORKS` = 12 forks after the first candidate's (`:1458`), each up to
  `KILL_LAG + RUSH_TICKS` = 4,050 ticks (`:1408`). One candidate: 1 pre-check (`:1399`) + per level 2 (stood,
  answered) + 2 with Bloon Boost + 1 race + his rushes not yet forked this think (`_counter`, cached per level,
  `:1130-1137`); the count `kill` reserves is `:1455-1457`. Most thinks fork nothing (`_open`).
- Wall time per fork: not measured here. `PlanPlayer.report()["kill_think_s"]` (`player.py:936`, `:1050`) holds the
  slowest think with and without a kill fork.
- Live: `make_plan_player` sets `p.kill_job, p.defend_s = KillJob(), 1.0` (`player.py:1074`). The search and the
  re-check (`kill_holds`) run on the `PlanPlayer-kill` thread (`KillJob`, `player.py:145-187`; started at
  `player.py:971` and `:981` from `_kill_live`, `:958-982`) on a copy of the state. The engine runs one fork at a
  time (`KillJob` docstring: `g_engine_mx`); the job starts a fork only while `free` is set (`react.run`
  `:217-219`), so a decision waits at most for the job's one fork in flight. A kill starts two job results after
  the think that began the search (search, then `kill_holds`), when our lives are not below the re-check copy's
  (`player.py:978`).
- Inline live (inside the 1.0 s `defend_s`): the desperation race only (`player.py:912-916`), up to 1 +
  `KILL_FORKS` race forks.
- This build's additions: bait 2 forks a row (B.3), inside `KILL_FORKS`, on the job's thread; the survival fork
  replaces the race fork (B.4) and runs to the next round's end instead of stopping at his death; layered rows add
  candidates and `_counter` forks (B.1). `kill_holds` must use the same `_race`, or a kill passes the search and
  fails the re-check for a reason the search did not test.

## Open, unverified

- No fork was run: B.5's cause, B.2 point 1 (he never saves) as the cause of the DUEKFFT/1 verdict, and every wall
  time.
- Bait rows of A.2: whether the receiver used a boost was not read from the recordings.
- Rainbow's `damage_immunity` and so whether RainbowGroup1 loses its rows from round 15 (B.1 point 1).
- Whether the live state carries his power uses and cooldown (B.3).
- B.2 point 4's economy comparison is a new criterion; it needs the coordinator's yes.
- Unlock rounds use `Default.mode`; that the ZOMG arena room applies no other offset is taken from the records'
  send rounds agreeing with it, not from a mode file of that room.
