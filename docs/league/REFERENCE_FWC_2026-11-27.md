# FWC reference (Farm + Apprentice + Chipper), recorded ZOMG-arena seats

Made by `tools/reference_fwc.py` (per-seat numbers: `game_data/reference/fwc.json`).

Source and definitions:
- Every number is read from the record (no simulator replay): `round_state` per seat at each round start (cash,
  income, lives; the record's own values), the board rebuilt from the seat's PlaceTower / UpgradeTower / SellTower
  actions up to the round-start tick, `sends` rows of the seat, ActivatePower actions.
- Tier `a/b` = path 1 / path 2 tier; "top tier" = the highest tier of either path. Defence value =
  `reference.board_value` (non-eco towers), farm value = `reference.tower_value` summed over farms.
- A seat counts as FWC when its loadout holds all three towers; the dataset has no FWC seat with a fourth tower.
  MonkeyFarmer (the banana collector) is listed under other towers.
- Won = `result.winner` is the seat; a seat that won by disconnect or surrender is a winner here.
- Kill = the winner's sends in the final round and the round before, when the match ended by lives.
- MOAB-class = the opponent's first send whose bloon is a MOAB / BFB / ZOMG; buys = the seat's Place / Upgrade /
  Sell actions in the next 1200 ticks (20 s at 60 ticks/s), dt in ticks.

Not read:
- natural (round) MOAB-class bloons: only sent ones are found.
- DUEKSOE/0 (volcano) ended by disconnect in round 1; its record shows Apprentice 5/2 at tick 93 (no round-start
  rows at round 3+); it is in the winners' seat list and missing from every round table.
- the bot's own matches (`game_data/live_sessions/*/traces/*.btrace`): humans.json lists 4 FWC opponents of the
  bot there (`live:*` below, ruleset FreePowerups_BoostsOnly, 3 of them with a fourth tower); their .btrace files
  are not read by this script.
- Few seats reach round 15+ (winners: 3 at round 15, 1 from round 20): rows past round 15 are single games.

## Counts

- records in the records dataset 109, ZOMG-room 109 (218 seats); `tools/league_lib/humans.json` seats 136
- FWC seats in the dataset 12: exactly three towers 12, with a fourth 0; won 9
- humans.json FWC seats not in the records dataset (not read): live:e10_match11 mine SuperMonkey+Farm+App+Chip won False r17, live:e10_match13_ceramic swamp App+Chip+Farm+MortarTower won False r28, live:e10_match18_ceramic wattle_resorts App+Farm+Chip+IceTower won False r16, live:e10_match19_moab cards App+Farm+Chip won True r12

## Seats

| seat | map | player | towers | 4th placed | won | ended | final round | in humans.json |
|---|---|---|---|---|---|---|---|---|
| DUDEDAG/1 | volcano | Muzang | App+Farm+Chip | - | True | lives | 13 | False |
| DUDOBHC/0 | shapes | BOSS | App+Farm+Chip | - | True | lives | 34 | True |
| DUDOEDC/0 | yellow_brick | Apex. | Farm+App+Chip | - | True | lives | 13 | False |
| DUDOXAK/0 | pinball_wizard | YT:Bryguy BTD | App+Farm+Chip | - | False | lives | 14 | True |
| DUEKCRA/0 | shapes | Apex. | App+Farm+Chip | - | True | disconnect | 14 | True |
| DUEKFFT/0 | interchange | ImJ3wish | Farm+Chip+App | - | True | lives | 19 | True |
| DUEKFRG/0 | offside | BOSS | App+Farm+Chip | - | False | lives | 8 | True |
| DUEKGSV/0 | snowy_castle | BOSS | App+Farm+Chip | - | True | surrender | 5 | False |
| DUEKSOE/0 | volcano | NOTBADJUSTHIGH | App+Farm+Chip | - | True | disconnect | 1 | False |
| DUEKUCB/0 | snowy_castle | KiLlZbRaDz | Farm+App+Chip | - | True | lives | 19 | True |
| DUEKWVA/0 | interchange | Jeremy.PHA | Farm+App+Chip | - | True | lives | 13 | True |
| DVVWYEW/1 | baggage_claim | iBad but beatu | Farm+App+Chip | - | False | lives | 16 | True |

## Near loadouts (Farm + Apprentice or Chipper + one other)

| seat | map | towers | won | final round |
|---|---|---|---|---|
| DUAFLPX/0 | frozen_river | Farm+CobraMonkey+App | False | 20 |
| DUAGFDM/0 | battle_sands | Farm+CobraMonkey+App | False | 21 |
| DUAXCUA/1 | interchange | Farm+App+SuperMonkey | True | 17 |
| DUDODGR/0 | the_rift | Farm+Chip+MonkeyAce | False | 20 |
| DUDODGU/0 | riverside | Farm+App+MonkeyBuccaneer | True | 14 |
| DUDODGU/1 | riverside | Farm+Chip+MonkeyAce | False | 14 |
| DUDODKE/0 | the_rift | Farm+Chip+MonkeyAce | True | 4 |
| DUDOEDC/1 | yellow_brick | Farm+Chip+MonkeyAce | False | 13 |
| DUDOGPK/0 | swan_lake | Farm+Chip+MonkeyBuccaneer | True | 19 |
| DUDOKEW/1 | snowy_castle | Farm+Chip+BoomerangThrower | True | 25 |
| DUDOKRY/0 | farmyard | Farm+App+SniperMonkey | False | 50 |
| DUDOKRY/1 | farmyard | Farm+Chip+MonkeyAce | True | 50 |
| DUDOLAO/1 | shapes | Farm+Chip+MonkeyAce | False | 23 |
| DUDOPYX/0 | mountain_pass | Farm+Chip+BoomerangThrower | False | 19 |
| DUDOSKS/1 | moon_landing | Farm+MonkeyAce+App | False | 27 |
| DUDOXOR/1 | supermonkey | Farm+Chip+MonkeyAce | False | 17 |
| DUDOYHG/1 | cards | Farm+Chip+BoomerangThrower | False | 13 |
| DUEFLSX/1 | interchange | Farm+Chip+MonkeyAce | True | 17 |
| DUEFPWG/0 | supermonkey | Farm+Chip+MonkeyAce | True | 22 |
| DUEFRCA/1 | indoor_pools | Farm+Chip+BoomerangThrower | True | 20 |
| DUEFYEU/0 | game | Farm+Chip+MonkeyAce | False | 7 |
| DUEKGAM/1 | offside | Farm+Chip+GlueGunner | False | 17 |
| DUEKGSV/1 | snowy_castle | Farm+App+SuperMonkey | False | 5 |
| DUEKHAP/0 | industrial_zone | Farm+App+SpikeFactory | False | 33 |
| DUEKHUC/0 | farmyard | Farm+MonkeyAce+App | True | 14 |
| DUEKKVK/0 | shallow_river | Farm+Chip+MonkeyAce | False | 11 |
| DUEKTMC/1 | the_rift | Farm+Chip+BoomerangThrower | True | 19 |
| DUEKUCB/1 | snowy_castle | Farm+Chip+MonkeyBuccaneer | False | 19 |
| DUEKVDD/1 | industrial_zone | Farm+Chip+BoomerangThrower | True | 25 |
| DUEKVWU/1 | cards | Farm+Chip+MonkeyAce | False | 17 |
| DUEKXXK/1 | water_hazard | Farm+Chip+MonkeyAce | False | 29 |
| DUEMLLS/1 | bottomless_pit | Farm+DartlingGun+App | True | 15 |
| DVVHYXB/1 | hydro_dam | Farm+App+MonkeyBuccaneer | False | 14 |
| DVVSOSF/1 | offside | Farm+Chip+MonkeyAce | True | 25 |
| DVVUYFX/0 | mountain_pass | Farm+Chip+BoomerangThrower | False | 19 |

## By round start, winners (9 seats): mean (min-max)

| round | n | farms | top farm tier | farm value | income | cash | Apprentices | top App tier | Chippers | top Chip tier | defence value | lives | opp lives |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 3 | 8 | 1.0 (1-1) | 0.9 (0-1) | 1450 (1100-1500) | 253 (250-259) | 323 (50-769) | 1.0 (1-1) | 0.5 (0-1) | 0.1 (0-1) | 0.0 (0-0) | 695 (500-1101) | 146 (136-150) | 148 (139-150) |
| 5 | 8 | 1.0 (1-1) | 1.5 (0-2) | 2388 (1100-3000) | 275 (250-386) | 860 (84-1443) | 1.0 (1-1) | 1.2 (1-2) | 0.6 (0-1) | 0.2 (0-1) | 1563 (701-2151) | 112 (76-144) | 138 (89-150) |
| 8 | 7 | 2.6 (1-4) | 1.9 (1-2) | 6429 (1500-10500) | 345 (274-545) | 716 (90-1518) | 1.0 (1-1) | 1.9 (1-2) | 0.7 (0-1) | 0.2 (0-1) | 2372 (1551-2751) | 99 (36-144) | 135 (89-150) |
| 10 | 7 | 3.1 (1-6) | 2.0 (2-2) | 8857 (3000-18000) | 405 (301-545) | 1092 (300-2504) | 1.6 (1-3) | 1.9 (1-2) | 0.6 (0-1) | 0.2 (0-1) | 2908 (1551-4301) | 92 (33-144) | 126 (81-150) |
| 12 | 7 | 2.6 (0-6) | 2.5 (2-3) | 9186 (0-21200) | 468 (301-766) | 1688 (509-2474) | 2.1 (1-4) | 2.3 (2-3) | 0.3 (0-1) | 0.5 (0-1) | 5494 (2152-16201) | 88 (33-137) | 117 (47-150) |
| 15 | 3 | 1.0 (1-1) | 3.0 (2-4) | 8267 (3000-13750) | 842 (592-1032) | 1914 (838-3546) | 1.3 (1-2) | 2.7 (2-3) | 0.3 (0-1) | 1.0 (1-1) | 3968 (2652-5401) | 68 (30-121) | 56 (7-140) |
| 18 | 3 | 1.7 (1-2) | 3.3 (2-4) | 12667 (6000-16750) | 1047 (732-1239) | 3949 (1989-5182) | 1.3 (1-2) | 3.0 (3-3) | 0.7 (0-1) | 0.5 (0-1) | 6151 (3851-8751) | 68 (30-121) | 53 (7-140) |
| 20 | 1 | 2.0 (2-2) | 4.0 (4-4) | 21450 (21450-21450) | 892 (892-892) | 4401 (4401-4401) | 2.0 (2-2) | 3.0 (3-3) | 1.0 (1-1) | 1.0 (1-1) | 8751 (8751-8751) | 30 (30-30) | 140 (140-140) |
| 22 | 1 | 3.0 (3-3) | 4.0 (4-4) | 24450 (24450-24450) | 1052 (1052-1052) | 2820 (2820-2820) | 3.0 (3-3) | 3.0 (3-3) | 1.0 (1-1) | 3.0 (3-3) | 17951 (17951-17951) | 30 (30-30) | 140 (140-140) |
| 25 | 1 | 5.0 (5-5) | 4.0 (4-4) | 83700 (83700-83700) | 1292 (1292-1292) | 4445 (4445-4445) | 3.0 (3-3) | 3.0 (3-3) | 1.0 (1-1) | 3.0 (3-3) | 17951 (17951-17951) | 30 (30-30) | 140 (140-140) |
| 28 | 1 | 8.0 (8-8) | 4.0 (4-4) | 163350 (163350-163350) | 1532 (1532-1532) | 10501 (10501-10501) | 7.0 (7-7) | 3.0 (3-3) | 3.0 (3-3) | 4.0 (4-4) | 51352 (51352-51352) | 30 (30-30) | 140 (140-140) |
| 30 | 1 | 11.0 (11-11) | 4.0 (4-4) | 230700 (230700-230700) | 1532 (1532-1532) | 19060 (19060-19060) | 8.0 (8-8) | 3.0 (3-3) | 3.0 (3-3) | 4.0 (4-4) | 65203 (65203-65203) | 30 (30-30) | 140 (140-140) |

## By round start, losers (3 seats): mean (min-max)

| round | n | farms | top farm tier | farm value | income | cash | Apprentices | top App tier | Chippers | top Chip tier | defence value | lives | opp lives |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 3 | 3 | 1.0 (1-1) | 0.7 (0-1) | 1367 (1100-1500) | 250 (250-251) | 509 (350-728) | 1.0 (1-1) | 1.0 (1-1) | 0.0 (0-0) | - | 718 (700-752) | 140 (130-150) | 150 (150-150) |
| 5 | 3 | 1.0 (1-1) | 1.7 (1-2) | 2500 (1500-3000) | 254 (250-260) | 854 (576-1270) | 1.0 (1-1) | 1.0 (1-1) | 1.3 (1-2) | 0.0 (0-0) | 1601 (1352-1901) | 105 (69-143) | 149 (148-150) |
| 8 | 3 | 2.3 (2-3) | 2.0 (2-2) | 5867 (4500-7100) | 303 (265-328) | 464 (347-627) | 1.0 (1-1) | 2.0 (2-2) | 1.3 (1-2) | 0.0 (0-0) | 2868 (2501-3350) | 67 (48-83) | 134 (126-148) |
| 10 | 2 | 3.0 (3-3) | 2.0 (2-2) | 7500 (7500-7500) | 300 (265-335) | 501 (452-551) | 1.5 (1-2) | 2.0 (2-2) | 1.5 (1-2) | 0.0 (0-0) | 4126 (3350-4902) | 58 (45-71) | 88 (51-126) |
| 12 | 2 | 2.0 (1-3) | 2.5 (2-3) | 9275 (9000-9550) | 313 (265-360) | 1380 (583-2178) | 1.5 (1-2) | 2.0 (2-2) | 1.5 (1-2) | 0.0 (0-0) | 4376 (3850-4902) | 58 (45-71) | 85 (44-126) |
| 15 | 1 | 2.0 (2-2) | 2.0 (2-2) | 6000 (6000-6000) | 311 (311-311) | 338 (338-338) | 2.0 (2-2) | 3.0 (3-3) | 2.0 (2-2) | 1.0 (1-1) | 9700 (9700-9700) | 71 (71-71) | 126 (126-126) |

## Per seat boards (round: farms tiers | App tiers | Chip tiers | other | income | cash)

- DUDEDAG/1 volcano won True:
  - r10: farms ['2/0', '2/0', '1/1'] | App ['2/1', '2/1'] | Chip [] | ['MonkeyFarmer 0/0'] | inc 355.0 | cash 300.0
- DUDOBHC/0 shapes won True:
  - r10: farms ['2/0'] | App ['2/0', '1/0'] | Chip ['1/0'] | ['MonkeyFarmer 0/0'] | inc 401.0 | cash 1292.2
  - r15: farms ['1/3'] | App ['0/3', '1/0'] | Chip ['1/0'] | ['MonkeyFarmer 0/0'] | inc 592.4 | cash 3546.2
  - r20: farms ['2/4', '3/0'] | App ['0/3', '1/3'] | Chip ['1/0'] | ['MonkeyFarmer 0/0'] | inc 892.4 | cash 4400.8
  - r25: farms ['2/4', '4/2', '4/2', '4/2', '0/0'] | App ['0/3', '2/3', '2/3'] | Chip ['2/3'] | ['MonkeyFarmer 0/0'] | inc 1292.4 | cash 4444.6
  - r30: farms ['4/2', '4/2', '4/2', '4/2', '4/2', '4/2', '4/2', '4/2', '4/2', '4/2', '3/0'] | App ['0/3', '0/3', '0/3', '0/3', '0/3', '0/3', '2/3', '2/3'] | Chip ['2/4', '4/2', '3/2'] | ['MonkeyFarmer 0/0', 'MonkeyFarmer 0/0', 'MonkeyFarmer 0/0'] | inc 1532.4 | cash 19060.2
- DUDOEDC/0 yellow_brick won True:
  - r10: farms ['2/0', '2/0', '2/0', '2/0', '2/0', '2/0'] | App ['2/1'] | Chip ['0/0'] | ['MonkeyFarmer 0/0'] | inc 544.6 | cash 316.1
- DUDOXAK/0 pinball_wizard won False:
  - r10: farms ['2/0', '2/0', '1/0'] | App ['2/1', '2/1'] | Chip ['0/0'] | ['MonkeyFarmer 0/0', 'MonkeyFarmer 0/0'] | inc 334.7 | cash 551.1
- DUEKCRA/0 shapes won True:
  - r10: farms ['2/0', '2/0', '2/0'] | App ['2/1'] | Chip ['0/0'] | ['MonkeyFarmer 0/0'] | inc 301.0 | cash 2504.0
- DUEKFFT/0 interchange won True:
  - r10: farms ['2/0', '1/0'] | App ['2/1', '0/1', '0/1'] | Chip [] | ['MonkeyFarmer 0/0'] | inc 514.8 | cash 666.9
  - r15: farms ['2/0'] | App ['0/3'] | Chip [] | ['MonkeyFarmer 0/0'] | inc 1032.0 | cash 1357.3
- DUEKFRG/0 offside won False:
- DUEKGSV/0 snowy_castle won True:
- DUEKSOE/0 volcano won True:
- DUEKUCB/0 snowy_castle won True:
  - r10: farms ['2/0', '2/0', '1/1'] | App ['2/0'] | Chip [] | [] | inc 385.0 | cash 1563.6
  - r15: farms ['1/4'] | App ['2/2'] | Chip [] | ['MonkeyFarmer 0/0', 'MonkeyFarmer 0/0'] | inc 901.4 | cash 838.2
- DUEKWVA/0 interchange won True:
  - r10: farms ['2/0', '2/0', '2/0', '2/0'] | App ['1/1'] | Chip ['0/0'] | ['MonkeyFarmer 0/0'] | inc 334.2 | cash 998.7
- DVVWYEW/1 baggage_claim won False:
  - r10: farms ['2/0', '2/0', '1/0'] | App ['2/1'] | Chip ['0/0', '0/0'] | [] | inc 265.3 | cash 451.5
  - r15: farms ['2/0', '2/0'] | App ['2/3', '2/2'] | Chip ['0/1', '0/1'] | [] | inc 310.9 | cash 337.5

## Sends (per round: bloonset x sends; cost), kill, powers

- DUDEDAG/1 won True: r10: LeadSpaced1+regen x1, LeadSpaced1 x1 ($252); r11: LeadSpaced1 x4 ($360); r13: ZebraGroup1+regen x7, BlackGroup1+regen x1, ZebraGroup1 x2, BlackGroup1 x1 ($3632)
  - kill: {'round': 13, 'sends': {13: {'ZebraGroup1+regen': 7, 'BlackGroup1+regen': 1, 'ZebraGroup1': 2, 'BlackGroup1': 1}}, 'cost': 3632}; powers: [(5, 5231, 'EconomyPower_ImprovedEcoBoost'), (7, 7522, 'EconomyPower_ImprovedEcoBoost'), (9, 10344, 'EconomyPower_ImprovedEcoBoost'), (13, 13563, 'SabotagePower_KnockOut')]
- DUDOBHC/0 won True: r7: GreenGroup1 x34, PinkSpaced1 x2 ($2124); r9: YellowGroup1 x1 ($75); r10: LeadSpaced1 x2, YellowGroup1 x11 ($1005); r12: WhiteGroup1 x9, YellowGroup1 x2, PinkGroup1 x7 ($1905); r32: ZOMGGroup1 x3 ($30000); r33: ZOMGGroup1 x6 ($60000)
  - kill: {'round': 34, 'sends': {33: {'ZOMGGroup1': 6}}, 'cost': 60000}; powers: [(1, 623, 'SabotagePower_EcoChoke'), (2, 1992, 'SabotagePower_EcoChoke'), (4, 4381, 'EconomyPower_SuperEcoBoost'), (6, 6365, 'SabotagePower_EcoChoke'), (7, 6638, 'EconomyPower_SuperEcoBoost'), (9, 9736, 'TowerPower_DamageBoost'), (12, 12066, 'EconomyPower_SuperEcoBoost'), (33, 50592, 'TowerPower_DamageBoost')]
- DUDOEDC/0 won True: r2: RedGroup1 x3 ($75); r13: RainbowGroup1+regen x27 ($26730)
  - kill: {'round': 13, 'sends': {13: {'RainbowGroup1+regen': 27}}, 'cost': 26730}; powers: [(4, 4930, 'EconomyPower_CopyEco'), (5, 6732, 'EconomyPower_CopyEco'), (13, 15145, 'SabotagePower_SellFreeze'), (13, 15450, 'TrackPower_LightningBolts')]
- DUDOXAK/0 won False: r4: RedGroup1 x3, BlueGroup1 x3, PinkSpaced1 x1 ($243); r7: BlackSpaced1 x10 ($600); r8: YellowGroup1 x6 ($450); r10: LeadSpaced1+regen x1, PinkGroup1 x6 ($702)
  - kill: None; powers: [(4, 4520, 'TrackPower_LightningBolts'), (7, 8530, 'EconomyPower_CopyEco'), (9, 11371, 'TrackPower_LightningBolts'), (13, 14870, 'TrackPower_LightningBolts'), (14, 15450, 'TowerPower_DamageBoost')]
- DUEKCRA/0 won True: r12: PinkGroup1+camo x22 ($4356); r13: ZebraGroup1+camo x1 ($484); r14: PinkGroup1 x10 ($900)
  - kill: None; powers: [(2, 1754, 'EconomyPower_DualEcoBoost'), (5, 6179, 'TrackPower_LightningBolts'), (6, 6706, 'EconomyPower_DualEcoBoost'), (8, 9682, 'TrackPower_LightningBolts'), (9, 10640, 'EconomyPower_DualEcoBoost'), (12, 12952, 'TrackPower_LightningBolts'), (13, 14481, 'SabotagePower_SellFreeze')]
- DUEKFFT/0 won True: r6: BlueGroup1 x1, GreenGroup1 x15 ($942); r8: BlueGroup1 x1, GreenGroup1 x6, YellowGroup1 x37 ($3177); r10: LeadSpaced1 x2, PinkGroup1 x15 ($1530); r11: PinkGroup1 x24, LeadSpaced1 x2 ($2340); r13: YellowGroup1+camo x35 ($5775); r14: LeadSpaced1 x2, ZebraGroup1 x8, PinkGroup1 x27, ZebraSpaced1 x1 ($4495); r16: WhiteGroup1 x39, BlackGroup1 x1 ($5025); r17: BlackGroup1 x1 ($150); r18: MOABSpaced1 x1, PinkGroup1 x68 ($7620); r19: PinkGroup1 x12 ($1080)
  - kill: {'round': 19, 'sends': {18: {'MOABSpaced1': 1, 'PinkGroup1': 68}, 19: {'PinkGroup1': 12}}, 'cost': 8700}; powers: [(8, 9693, 'SabotagePower_KnockOut'), (8, 9943, 'EconomyPower_SaltedWounds'), (10, 12194, 'SabotagePower_KnockOut'), (11, 12434, 'EconomyPower_SaltedWounds'), (13, 14516, 'SabotagePower_KnockOut'), (13, 14787, 'EconomyPower_SaltedWounds')]
- DUEKFRG/0 won False: r2: RedGroup1 x1 ($25); r5: BlueGroup1 x2, PinkSpaced1 x1 ($126)
  - kill: None; powers: [(1, 1648, 'SabotagePower_EcoChoke'), (5, 6035, 'EconomyPower_SuperEcoBoost'), (7, 8002, 'SabotagePower_EcoChoke'), (7, 8591, 'EconomyPower_SuperEcoBoost')]
- DUEKGSV/0 won True: r2: BlueSpaced1 x3 ($75); r3: BlueSpaced1 x2 ($50); r4: PinkSpaced1 x1 ($42)
  - kill: None; powers: [(1, 681, 'SabotagePower_EcoChoke'), (2, 2474, 'SabotagePower_EcoChoke'), (4, 4837, 'SabotagePower_EcoChoke'), (5, 5865, 'EconomyPower_SuperEcoBoost')]
- DUEKSOE/0 won True: no sends
  - kill: None; powers: none
- DUEKUCB/0 won True: r2: RedGroup1 x2, BlueSpaced1 x7 ($225); r6: BlackSpaced1 x11 ($660); r7: BlackSpaced1 x4 ($240); r9: YellowGroup1 x21 ($1575); r13: RainbowSpaced1+regen x2, ZebraGroup1 x10, PinkGroup1 x3 ($3010); r14: ZebraGroup1 x28, RainbowSpaced1+regen x1, ZebraGroup1+regen x1, PinkGroup1 x8 ($7546); r15: PinkGroup1 x1 ($90); r18: MOABSpaced1 x1, RainbowGroup1+regen x12, PinkGroup1 x14 ($14640); r19: PinkGroup1 x3 ($270)
  - kill: {'round': 19, 'sends': {18: {'MOABSpaced1': 1, 'RainbowGroup1+regen': 12, 'PinkGroup1': 14}, 19: {'PinkGroup1': 3}}, 'cost': 14910}; powers: [(3, 3706, 'EconomyPower_DualEcoBoost'), (4, 4535, 'TrackPower_LightningBolts'), (6, 6813, 'EconomyPower_DualEcoBoost'), (10, 11425, 'EconomyPower_DualEcoBoost'), (16, 17474, 'TrackPower_LightningBolts'), (16, 17790, 'TrackPower_LightningBolts')]
- DUEKWVA/0 won True: r2: BlueSpaced1 x2 ($50); r4: PinkSpaced1 x6 ($252); r8: YellowGroup1 x11 ($825); r10: LeadSpaced1 x1 ($90); r13: RainbowGroup1+regen x17 ($16830)
  - kill: {'round': 13, 'sends': {13: {'RainbowGroup1+regen': 17}}, 'cost': 16830}; powers: [(5, 5651, 'EconomyPower_DualEcoBoost'), (8, 9722, 'EconomyPower_DualEcoBoost'), (11, 12706, 'EconomyPower_DualEcoBoost'), (13, 14266, 'SabotagePower_SellFreeze')]
- DVVWYEW/1 won False: r5: BlueGroup1 x9 ($378); r14: LeadSpaced1+camo+regen x1, RainbowGroup1+regen x14 ($14216); r15: RainbowGroup1+regen x1 ($990)
  - kill: None; powers: [(1, 608, 'SabotagePower_EcoChoke'), (2, 2052, 'SabotagePower_EcoChoke'), (4, 3875, 'SabotagePower_EcoChoke'), (14, 15537, 'EconomyPower_BudgetBloons'), (14, 15797, 'BloonPower_CamoRegrowEfficiency')]

## First MOAB-class send against the seat: board, buys in the next 20 s (dt ticks, type, tower, path)

- DUDEDAG/1: no MOAB-class send against it
- DUDOBHC/0: r20 t23928 BFBSpaced1 | board ['App 0/3', 'App 1/3', 'Chip 1/0', 'Farm 2/4', 'Farm 3/0', 'MonkeyFarmer 0/0'] | buys [(607, 'UpgradeTower', 'Bloonchipper', 0), (616, 'UpgradeTower', 'Bloonchipper', 0), (651, 'UpgradeTower', 'Bloonchipper', 1), (660, 'UpgradeTower', 'Bloonchipper', 1), (872, 'PlaceTower', 'Bloonchipper', None), (901, 'UpgradeTower', 'Bloonchipper', 0), (909, 'UpgradeTower', 'Bloonchipper', 0), (935, 'UpgradeTower', 'Bloonchipper', 1), (942, 'UpgradeTower', 'Bloonchipper', 1), (946, 'UpgradeTower', 'Bloonchipper', 1)]
- DUDOEDC/0: no MOAB-class send against it
- DUDOXAK/0: no MOAB-class send against it
- DUEKCRA/0: no MOAB-class send against it
- DUEKFFT/0: no MOAB-class send against it
- DUEKFRG/0: no MOAB-class send against it
- DUEKGSV/0: no MOAB-class send against it
- DUEKSOE/0: no MOAB-class send against it
- DUEKUCB/0: no MOAB-class send against it
- DUEKWVA/0: no MOAB-class send against it
- DVVWYEW/1: no MOAB-class send against it

## Opening: first 8 buys (tower tier r round t tick (x,y))

- DUDEDAG/1 volcano: App 0/0 r1 t377 (106.0,152.8), MonkeyFarmer 0/0 r1 t999 (182.3,173.2), Farm 0/0 r2 t1720 (167.8,230.4), App 1/0 r2 t1972 (106.0,152.8), Farm 1/0 r2 t2503 (167.8,230.4), App 1/1 r3 t2905 (106.0,152.8), App 2/1 r4 t4274 (106.0,152.8), Farm 2/0 r5 t5773 (167.8,230.4)
- DUDOBHC/0 shapes: MonkeyFarmer 0/0 r1 t592 (145.5,97.2), App 0/0 r1 t896 (157.7,206.4), Farm 0/0 r2 t1833 (98.7,73.3), App 1/0 r3 t2529 (157.7,206.4), Chip 0/0 r4 t3276 (157.6,182.1), Chip 1/0 r4 t4192 (157.6,182.1), App 2/0 r5 t5412 (157.7,206.4), Farm 1/0 r6 t5770 (98.7,73.3)
- DUDOEDC/0 yellow_brick: MonkeyFarmer 0/0 r1 t360 (75.5,96.8), Farm 0/0 r1 t827 (86.9,138.0), App 0/0 r1 t1521 (58.8,152.5), App 0/1 r2 t2497 (58.8,152.5), Farm 1/0 r2 t2895 (86.9,138.0), App 1/1 r3 t3503 (58.8,152.5), Chip 0/0 r4 t4529 (47.9,134.3), Farm 2/0 r4 t5882 (86.9,138.0)
- DUDOXAK/0 pinball_wizard: MonkeyFarmer 0/0 r0 t207 (101.0,272.0), MonkeyFarmer 0/0 r1 t532 (147.0,60.0), Farm 0/0 r1 t871 (128.0,230.0), Farm 1/0 r1 t1448 (128.0,230.0), App 0/0 r2 t2238 (135.0,147.0), App 0/1 r2 t2308 (135.0,147.0), Farm 2/0 r3 t4018 (128.0,230.0), Chip 0/0 r4 t4768 (171.0,190.0)
- DUEKCRA/0 shapes: MonkeyFarmer 0/0 r0 t303 (99.7,23.6), Farm 0/0 r1 t873 (96.4,61.1), Farm 1/0 r1 t1446 (96.4,61.1), App 0/0 r2 t1926 (141.5,184.0), App 0/1 r2 t2168 (141.5,184.0), App 1/1 r3 t3203 (141.5,184.0), Farm 2/0 r3 t3971 (96.4,61.1), Chip 0/0 r4 t4730 (136.7,166.4)
- DUEKFFT/0 interchange: MonkeyFarmer 0/0 r0 t323 (183.9,85.3), Farm 0/0 r1 t798 (140.9,22.0), App 0/0 r1 t1498 (113.1,182.5), App 0/1 r2 t1872 (113.1,182.5), Farm 1/0 r2 t2449 (140.9,22.0), App 1/1 r4 t4501 (113.1,182.5), App 2/1 r4 t4511 (113.1,182.5), Farm 2/0 r5 t5773 (140.9,22.0)
- DUEKFRG/0 offside: Farm 0/0 r1 t767 (24.6,22.3), MonkeyFarmer 0/0 r1 t1199 (69.4,66.8), App 0/0 r1 t1584 (113.0,165.4), Farm 1/0 r2 t1886 (24.6,22.3), App 1/0 r2 t2585 (113.0,165.4), Chip 0/0 r3 t3580 (153.8,147.8), Farm 2/0 r4 t4693 (24.6,22.3), Chip 0/0 r4 t5400 (183.5,130.8)
- DUEKGSV/0 snowy_castle: Farm 0/0 r1 t752 (21.4,30.9), Farm 1/0 r1 t1451 (21.4,30.9), MonkeyFarmer 0/0 r2 t1726 (56.8,90.5), App 0/0 r2 t1901 (155.8,147.7), Chip 0/0 r2 t2615 (173.6,155.2), App 1/0 r3 t3336 (155.8,147.7), Farm 2/0 r4 t5076 (21.4,30.9), Farm 0/0 r5 t6085 (116.3,151.0)
- DUEKSOE/0 volcano: App 0/0 r0 t93 (53.0,186.0), App 1/0 r0 t93 (53.0,186.0), App 2/0 r0 t93 (53.0,186.0), App 3/0 r0 t93 (53.0,186.0), App 4/0 r0 t93 (53.0,186.0), App 5/0 r0 t93 (53.0,186.0), App 5/1 r0 t93 (53.0,186.0), App 5/2 r0 t93 (53.0,186.0)
- DUEKUCB/0 snowy_castle: MonkeyFarmer 0/0 r1 t568 (75.1,104.9), App 0/0 r1 t974 (161.1,170.9), Farm 0/0 r2 t1821 (32.0,23.9), Farm 1/0 r2 t2262 (32.0,23.9), App 1/0 r3 t3353 (161.1,170.9), Farm 2/0 r4 t4329 (32.0,23.9), Farm 0/0 r5 t5462 (120.1,153.1), Farm 1/0 r5 t5732 (120.1,153.1)
- DUEKWVA/0 interchange: App 0/0 r0 t229 (80.7,114.0), MonkeyFarmer 0/0 r1 t363 (176.2,64.4), Farm 0/0 r2 t1540 (212.2,20.4), Farm 1/0 r2 t2171 (212.2,20.4), App 1/0 r3 t3867 (80.7,114.0), Chip 0/0 r4 t4132 (126.3,197.8), App 1/1 r4 t4977 (80.7,114.0), Farm 2/0 r4 t5466 (212.2,20.4)
- DVVWYEW/1 baggage_claim: App 0/0 r0 t241 (107.4,181.5), App 1/0 r1 t374 (107.4,181.5), Farm 0/0 r2 t2002 (161.8,22.5), Farm 1/0 r3 t2498 (161.8,22.5), App 1/1 r3 t3187 (107.4,181.5), Chip 0/0 r4 t3735 (137.3,186.3), Farm 2/0 r5 t5080 (161.8,22.5), Farm 0/0 r6 t6752 (120.2,20.9)
