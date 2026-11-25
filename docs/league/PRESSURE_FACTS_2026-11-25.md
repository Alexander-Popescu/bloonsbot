# Pressure facts: what pros send in rounds 2-8 (2026-11-25)

Records: every record of `real_matches_v20/matches.jsonl` (109), both seats as sender; 100 read, left out ['DUDEDAG', 'DUDOBOP', 'DUDODLF', 'DUDOEDC', 'DUDSKFH', 'DUEFYEU', 'DUEKCVV', 'DUEKDED', 'DUEKKKD'] (`sends_attributed` false: sends are credited to both seats). Written by `tools/pressure_facts.py --out`; record fields only, no engine.

Cutoffs and definitions:

- Ticks are record ticks (60 a second). A send belongs to its `r` (the sender's round); `dt` = ticks into that round. A sender-round is counted when the sender's `round_state` holds round r and r+1; it runs from the r tick to the r+1 tick.
- Cost: the send's `cost` (game-data set price) x `CamoCostMod` / `RegenCostMod` when camo / regrow on a non-MOAB set. RBE: `danger.bloon_rbe` x the set's count.
- Cash at the round's start: `round_state` cash; income: `round_state` income (one payout); income paid in the round: the `series` income integrated over the round / `GiveCashTimer` (the payout period), so a mid-round eco change is counted from its next series sample.
- Burst: one sender's sends at most 180 ticks apart (as `kill_facts.py`), cut where the send's `r` changes (each sender-round is split on its own; `kill_facts.py` does not cut, and an unbroken stream there runs over several rounds). Rush: a burst costing more than (cash + income) / 3 at its first send (`cash_before`, `income_before`). Eco: every other send of the round.
- Densest stretch: the most sends in any 300-tick window starting at a send; rate = that / 3 per 100 ticks.
- Rush effect: the receiver's lives lost in (t0, t0+1200] (W, t0 = the rush's first send; the round's own bloons included; W may run into the next round) against his lives lost in the rest of his round (his round start to t0, and W's end to his next round start). Defence: game-data value (`reference.tower_value`) of his towers other than Banana Farm, Monkey Bank and Monkey Farmer at t0; bought: that value at t0+1200 minus at t0.
- Powers with a rush: the sender's `ActivatePower` from t0-180 to the last send+180; the receiver's in W.

## 1. Sends per sender-round

Over sender-rounds with at least one send: median (quartiles, max). share = cost / (cash at the round's start + income paid in the round).

| round | sender-rounds | with sends | sends | sets used (sends) | cost | RBE | share % | first send dt | last send dt | densest: sends / 300 ticks | rate / 100 ticks |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 | 196 | 137 | 12 (6-20, max 28) | RedGroup1 1371, BlueSpaced1 332 | 300 (150-488, max 700) | 104 (60-160, max 224) | 22 (11-35, max 67) | 33 (8-81, max 1,171) | 720 (334-1,040, max 1,268) | 8 (5-10, max 10) | 2.7 (1.7-3.3, max 3.3) |
| 3 | 196 | 90 | 10 (5-19, max 24) | RedGroup1 919, BlueSpaced1 122 | 250 (125-475, max 600) | 96 (48-152, max 192) | 21 (10-34, max 58) | 89 (24-244, max 1,113) | 844 (603-1,053, max 1,413) | 6 (4-8, max 10) | 2.0 (1.3-2.7, max 3.3) |
| 4 | 192 | 122 | 11 (7-23, max 47) | BlueGroup1 1223, PinkSpaced1 616, RedGroup1 36, BlueSpaced1 3 | 462 (284-898, max 1,957) | 150 (99-264, max 560) | 28 (15-54, max 93) | 49 (12-125, max 1,492) | 1,138 (538-1,459, max 1,872) | 6 (4-9, max 11) | 2.0 (1.3-3.0, max 3.7) |
| 5 | 190 | 81 | 8 (5-24, max 29) | BlueGroup1 803, PinkSpaced1 228, RedGroup1 18, BlueSpaced1 1 | 336 (196-1,008, max 1,201) | 120 (62-288, max 344) | 26 (13-57, max 93) | 67 (22-202, max 1,035) | 938 (567-1,065, max 1,321) | 6 (4-9, max 11) | 2.0 (1.3-3.0, max 3.7) |
| 6 | 190 | 107 | 11 (6-25, max 57) | GreenGroup1 1201, BlackSpaced1 422, BlueGroup1 59, PinkSpaced1 23, RedGroup1 10 | 660 (360-1,404, max 3,420) | 297 (198-396, max 855) | 44 (23-81, max 228) | 53 (18-168, max 1,263) | 899 (652-1,046, max 1,522) | 7 (5-11, max 21) | 2.3 (1.7-3.7, max 7.0) |
| 7 | 188 | 91 | 10 (5-26, max 54) | GreenGroup1 1012, BlackSpaced1 358, PinkSpaced1 35, RedGroup1 12, BlueGroup1 12 | 600 (300-1,507, max 3,240) | 297 (132-441, max 810) | 28 (11-58, max 104) | 148 (22-332, max 1,759) | 1,203 (646-1,436, max 1,849) | 5 (4-11, max 15) | 1.7 (1.3-3.7, max 5.0) |
| 8 | 180 | 100 | 22 (14-37, max 67) | YellowGroup1 2278, GreenGroup1 97, BlackSpaced1 40, WhiteSpaced1 33, RedGroup1 9, BlueGroup1 7 | 1,725 (1,123-2,774, max 8,061) | 440 (285-724, max 1,335) | 75 (44-93, max 549) | 132 (46-358, max 1,268) | 990 (594-1,254, max 1,493) | 15 (9-18, max 28) | 5.0 (3.0-6.0, max 9.3) |

## 2. Eco and rushes per round

| round | sender-rounds with eco | eco sends | eco cost | rushes | rush sets (top) | rush sends | rush cost | rush RBE | rush share of cash+payout % | start dt | ticks first-last | over 600 ticks long | receiver lost in W | receiver lost in rest of round | rest ticks | W with 0 lost | killed in W | receiver defence at t0 | defence bought in W |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 | 94 | 6 (4-10, max 19) | 150 (100-250, max 475) | 69 | RedGroup1 66, BlueSpaced1 3 | 14 (10-22, max 28) | 350 (250-538, max 700) | 128 (80-176, max 224) | 54 (42-70, max 157) | 48 (8-186, max 1,178) | 574 (280-934, max 1,265) | 33 | 0 (0-6, max 48) | 0 (0-0, max 9) | 0 (0-67, max 73) | 44 | 0 | 750 (270-1,050, max 1,600) | 750 (205-850, max 1,600) |
| 3 | 64 | 5 (3-8, max 22) | 125 (75-200, max 550) | 37 | RedGroup1 37 | 17 (15-20, max 24) | 425 (375-500, max 600) | 136 (120-160, max 192) | 62 (40-92, max 322) | 57 (22-179, max 834) | 829 (592-1,010, max 1,268) | 28 | 0 (0-2, max 31) | 0 (0-0, max 9) | 0 (0-55, max 225) | 26 | 0 | 1,200 (750-1,600, max 2,275) | 600 (0-850, max 1,275) |
| 4 | 79 | 4 (3-7, max 14) | 168 (126-294, max 588) | 100 | BlueGroup1 64, PinkSpaced1 35, BlueSpaced1 1 | 10 (6-20, max 47) | 420 (252-830, max 1,957) | 128 (77-240, max 560) | 64 (42-108, max 229) | 80 (16-716, max 1,543) | 348 (138-769, max 1,865) | 35 | 0 (0-14, max 91) | 0 (0-2, max 35) | 320 (210-444, max 680) | 52 | 0 | 1,450 (1,200-1,838, max 3,550) | 345 (0-844, max 1,600) |
| 5 | 52 | 4 (2-7, max 17) | 168 (84-294, max 714) | 48 | BlueGroup1 41, PinkSpaced1 7 | 19 (8-24, max 27) | 798 (336-1,008, max 1,134) | 228 (96-288, max 324) | 84 (49-104, max 250) | 60 (21-246, max 930) | 694 (188-976, max 1,303) | 26 | 0 (0-2, max 46) | 0 (0-0, max 9) | 0 (0-0, max 220) | 36 | 0 | 1,900 (1,600-2,362, max 3,925) | 512 (0-899, max 1,975) |
| 6 | 56 | 4 (2-5, max 11) | 240 (120-300, max 660) | 98 | GreenGroup1 68, BlackSpaced1 28, BlueGroup1 2 | 10 (6-22, max 57) | 600 (360-1,280, max 3,420) | 196 (132-340, max 855) | 69 (48-115, max 386) | 106 (18-419, max 1,179) | 302 (112-706, max 1,506) | 27 | 0 (0-8, max 109) | 0 (0-0, max 24) | 0 (0-53, max 354) | 56 | 0 | 2,010 (1,690-2,556, max 5,525) | 500 (0-966, max 2,375) |
| 7 | 60 | 4 (2-6, max 12) | 240 (120-360, max 702) | 82 | GreenGroup1 63, BlackSpaced1 19 | 10 (7-19, max 54) | 600 (405-1,090, max 3,240) | 178 (132-308, max 810) | 72 (47-102, max 196) | 330 (76-754, max 1,547) | 294 (89-565, max 1,600) | 17 | 0 (0-11, max 116) | 0 (0-4, max 34) | 436 (308-538, max 748) | 42 | 1 | 2,445 (1,850-3,338, max 7,175) | 500 (0-1,000, max 2,250) |
| 8 | 27 | 3 (2-6, max 14) | 240 (180-480, max 1,050) | 122 | YellowGroup1 108, WhiteSpaced1 regrow 4, YellowGroup1 regrow 4 | 18 (9-26, max 67) | 1,350 (675-2,025, max 8,061) | 360 (180-525, max 1,335) | 101 (50-131, max 467) | 338 (71-801, max 1,391) | 330 (131-528, max 1,300) | 20 | 2 (0-28, max 136) | 0 (0-0, max 76) | 136 (90-210, max 1,646) | 55 | 6 | 2,850 (2,174-3,956, max 7,975) | 750 (0-1,556, max 3,370) |

Every rush in rounds 2-8:

| match | map | sender | round | dt | sets | cost | RBE | share % | ticks first-last | receiver lives | lost in W | lost rest | defence at t0 | bought in W (buys) | receiver board at t0 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| DVVBELU | mountain_pass | 1 | 2 | 8 | 9x RedGroup1, 2x BlueSpaced1 | 275 | 96 | 61 | 392 | 150 | 48 | 0 | 450 | 500 (2) | Farmer0/0 Eng0/0 |
| DUEKMGY | yellow_brick | 0 | 2 | 10 | 4x RedGroup1, 2x BlueSpaced1 | 150 | 56 | 38 | 204 | 139 | 35 | 1 | 0 | 750 (1) | Farmer0/0 Farm1/0 Farmer0/0 |
| DUDOVLS | temple | 0 | 2 | 134 | 4x BlueSpaced1, 2x RedGroup1 | 150 | 64 | 45 | 69 | 139 | 30 | 4 | 0 | 1,400 (3) | Farmer0/0 Farm1/0 |
| DUEKBFO | temple | 1 | 2 | 75 | 5x RedGroup1, 2x BlueSpaced1 | 175 | 64 | 50 | 128 | 149 | 29 | 0 | 340 | 645 (3) | Farmer0/0 Farm0/0 Dart0/1 |
| DUDODKE | the_rift | 1 | 2 | 48 | 20x RedGroup1 | 500 | 160 | 34 | 825 | 136 | 24 | 2 | 0 | 850 (1) | Farmer0/0 Farm1/0 |
| DVVDMDM | temple | 0 | 2 | 46 | 20x RedGroup1 | 500 | 160 | 56 | 835 | 150 | 23 | 0 | 0 | 0 (0) | Farm0/0 |
| DUEKBFO | temple | 0 | 2 | 9 | 9x RedGroup1 | 225 | 72 | 39 | 246 | 143 | 22 | 9 | 200 | 785 (3) | Farm0/0 Dart0/0 |
| DUDOCEM | swamp | 0 | 2 | 6 | 10x RedGroup1, 4x BlueSpaced1 | 350 | 128 | 38 | 497 | 150 | 20 | 2 | 0 | 750 (1) | Farmer0/0 Farm1/0 |
| DUDLYPA | offside | 1 | 2 | 10 | 23x RedGroup1 | 575 | 184 | 54 | 983 | 142 | 17 | 1 | 0 | 750 (1) | Farmer0/0 Farm1/0 |
| DUEFLSX | interchange | 0 | 2 | 2 | 7x RedGroup1, 7x BlueSpaced1 | 350 | 140 | 39 | 672 | 150 | 13 | 0 | 0 | 850 (1) | Farmer0/0 Farm0/0 |
| DUEFPWG | supermonkey | 1 | 2 | 270 | 5x RedGroup1, 1x BlueSpaced1 | 150 | 52 | 35 | 126 | 132 | 11 | 8 | 0 | 850 (2) | Farmer0/0 Farm0/0 |
| DUEKUHP | offside | 0 | 2 | 10 | 22x RedGroup1 | 550 | 176 | 53 | 939 | 141 | 11 | 0 | 0 | 750 (1) | Farmer0/0 Farm1/0 |
| DUEKWXS | sprinkler | 1 | 2 | 12 | 25x RedGroup1 | 625 | 200 | 104 | 1101 | 141 | 11 | 1 | 0 | 1,200 (2) | Farm0/0 Farmer0/0 |
| DUDOHXT | yellow_brick | 0 | 2 | 20 | 5x RedGroup1, 2x BlueSpaced1 | 175 | 64 | 40 | 137 | 139 | 9 | 0 | 0 | 1,200 (2) | Farm0/0 |
| DUDOVLS | temple | 1 | 2 | 55 | 8x RedGroup1 | 200 | 64 | 35 | 166 | 142 | 8 | 2 | 340 | 645 (2) | Farm0/0 Dart0/1 |
| DUEFRCU | snowy_castle | 0 | 2 | 1011 | 9x RedGroup1 | 225 | 72 | 38 | 231 | 150 | 8 | 0 | 850 | 1,000 (1) | Sub0/1 |
| DVVWOUX | wattle_resorts | 1 | 2 | 3 | 28x RedGroup1 | 700 | 224 | 147 | 1265 | 141 | 6 | 0 | 0 | 1,050 (3) | Farmer0/0 Farm1/0 |
| DUDOASB | yellow_brick | 0 | 2 | 82 | 12x RedGroup1, 4x BlueSpaced1 | 400 | 144 | 57 | 617 | 150 | 5 | 0 | 1,225 | 175 (1) | Boom0/0 Cobra1/0 |
| DUAFLPX | frozen_river | 0 | 2 | 237 | 9x RedGroup1, 4x BlueSpaced1 | 325 | 120 | 59 | 459 | 150 | 3 | 0 | 450 | 0 (0) | Eng0/0 Farmer0/0 Farm0/0 |
| DUEKCRA | shapes | 1 | 2 | 0 | 12x RedGroup1, 3x BlueSpaced1 | 375 | 132 | 74 | 574 | 150 | 3 | 1 | 0 | 750 (2) | Farmer0/0 Farm1/0 |
| DUDOABA | sprinkler | 0 | 2 | 752 | 12x RedGroup1 | 300 | 96 | 48 | 509 | 150 | 2 | 0 | 1,575 | 850 (1) | DartlingGun0/0 Cobra1/0 |
| DUEFRCU | snowy_castle | 0 | 2 | 3 | 7x RedGroup1 | 175 | 56 | 39 | 114 | 150 | 2 | 5 | 850 | 1,000 (1) | Sub0/1 |
| DUDOBHC | shapes | 1 | 2 | 6 | 8x RedGroup1, 7x BlueSpaced1 | 375 | 148 | 83 | 724 | 150 | 1 | 0 | 500 | 200 (2) | Farmer0/0 App0/0 |
| DUEKFFT | interchange | 1 | 2 | 133 | 13x RedGroup1, 1x BlueSpaced1 | 350 | 116 | 58 | 587 | 148 | 1 | 2 | 500 | 250 (2) | Farmer0/0 Farm0/0 App0/0 |
| DUEKHUC | farmyard | 0 | 2 | 327 | 6x BlueSpaced1 | 150 | 72 | 45 | 158 | 147 | 1 | 3 | 340 | 645 (2) | Farmer0/0 Farm1/0 Dart0/1 |
| DUAXCUA | interchange | 1 | 2 | 9 | 20x RedGroup1 | 500 | 160 | 56 | 831 | 150 | 0 | 0 | 750 | 850 (1) | DartlingGun0/0 |
| DUDDXBF | water_hazard | 0 | 2 | 45 | 26x RedGroup1 | 650 | 208 | 76 | 1163 | 150 | 0 | 0 | 1,200 | 825 (2) | Heli0/0 |
| DUDDXBF | water_hazard | 1 | 2 | 55 | 15x RedGroup1 | 375 | 120 | 54 | 555 | 150 | 0 | 0 | 1,050 | 0 (0) | Bucc0/1 |
| DUDOABA | sprinkler | 0 | 2 | 67 | 14x RedGroup1 | 350 | 112 | 78 | 498 | 150 | 0 | 0 | 750 | 825 (2) | DartlingGun0/0 |
| DUDOBKE | sprinkler | 1 | 2 | 14 | 13x RedGroup1 | 325 | 104 | 36 | 443 | 150 | 0 | 0 | 750 | 850 (1) | Farmer0/0 DartlingGun0/0 |
| DUDOEHT | ying_yang | 0 | 2 | 3 | 13x RedGroup1, 2x BlueSpaced1 | 375 | 128 | 71 | 674 | 150 | 0 | 0 | 750 | 850 (1) | DartlingGun0/0 |
| DUDOEHT | ying_yang | 1 | 2 | 2 | 10x RedGroup1 | 250 | 80 | 38 | 277 | 150 | 0 | 0 | 875 | 400 (1) | Bucc0/0 Cobra0/0 |
| DUDOEVY | the_rift | 0 | 2 | 54 | 13x RedGroup1 | 325 | 104 | 36 | 522 | 150 | 0 | 0 | 750 | 0 (0) | Farmer0/0 DartlingGun0/0 |
| DUDOFVR | baggage_claim | 0 | 2 | 4 | 25x RedGroup1 | 625 | 200 | 48 | 1105 | 150 | 0 | 0 | 1,275 | 500 (1) | Eng0/0 Cobra1/0 |
| DUDOGPK | swan_lake | 0 | 2 | 21 | 10x RedGroup1 | 250 | 80 | 53 | 284 | 150 | 0 | 0 | 450 | 600 (3) | Bucc0/0 Farm0/0 |
| DUDOHXT | yellow_brick | 0 | 2 | 901 | 6x RedGroup1 | 150 | 48 | 35 | 63 | 130 | 0 | 9 | 1,200 | 0 (1) | Farm1/0 Heli0/0 |
| DUDOKEW | snowy_castle | 0 | 2 | 6 | 26x RedGroup1 | 650 | 208 | 57 | 1155 | 150 | 0 | 0 | 600 | 1,400 (1) | Farmer0/0 Farmer0/0 Farmer0/0 Boom0/2 |
| DUDOOBH | swan_lake | 1 | 2 | 522 | 12x RedGroup1 | 300 | 96 | 67 | 389 | 150 | 0 | 0 | 750 | 850 (1) | DartlingGun0/0 |
| DUDOOTD | shallow_river | 0 | 2 | 52 | 20x RedGroup1 | 500 | 160 | 56 | 904 | 150 | 0 | 0 | 450 | 600 (1) | Bucc0/0 |
| DUDOOTD | shallow_river | 1 | 2 | 56 | 22x RedGroup1 | 550 | 176 | 58 | 939 | 150 | 0 | 0 | 750 | 850 (1) | DartlingGun0/0 |
| DUDOPYX | mountain_pass | 1 | 2 | 534 | 4x BlueSpaced1 | 100 | 48 | 48 | 42 | 150 | 0 | 0 | 1,175 | 0 (1) | Farmer0/0 Boom1/0 Chip0/0 |
| DUDORAC | interchange | 1 | 2 | 12 | 13x RedGroup1 | 325 | 104 | 50 | 488 | 150 | 0 | 0 | 0 | 1,200 (1) | - |
| DUDOSKS | moon_landing | 0 | 2 | 408 | 18x RedGroup1 | 450 | 144 | 38 | 817 | 150 | 0 | 0 | 700 | 0 (0) | App1/0 |
| DUDOSRH | zen_garden | 1 | 2 | 75 | 19x RedGroup1 | 475 | 152 | 41 | 769 | 150 | 0 | 0 | 1,600 | 0 (1) | DartlingGun0/1 |
| DUDOTXX | wattle_resorts | 1 | 2 | 35 | 17x RedGroup1 | 425 | 136 | 71 | 685 | 150 | 0 | 0 | 450 | 600 (1) | Bucc0/0 Farmer0/0 Farm0/0 |
| DUDOUGM | park | 0 | 2 | 726 | 8x RedGroup1 | 200 | 64 | 73 | 171 | 150 | 0 | 0 | 750 | 850 (1) | DartlingGun0/0 |
| DUDOVMX | park | 0 | 2 | 81 | 23x RedGroup1 | 575 | 184 | 96 | 988 | 150 | 0 | 0 | 750 | 0 (1) | Farmer0/0 DartlingGun0/0 |
| DUEFLUO | riverside | 0 | 2 | 8 | 22x RedGroup1 | 550 | 176 | 157 | 943 | 150 | 0 | 0 | 1,050 | 0 (0) | Bucc0/1 |
| DUEFLUO | riverside | 1 | 2 | 14 | 22x RedGroup1 | 550 | 176 | 92 | 933 | 150 | 0 | 0 | 1,050 | 0 (0) | Bucc0/1 |
| DUEFRCA | indoor_pools | 1 | 2 | 8 | 23x RedGroup1 | 575 | 184 | 88 | 1041 | 150 | 0 | 0 | 750 | 850 (1) | DartlingGun0/0 Farmer0/0 |
| DUEFRCU | snowy_castle | 1 | 2 | 8 | 22x RedGroup1 | 550 | 176 | 69 | 936 | 150 | 0 | 0 | 1,275 | 450 (1) | Bucc0/0 Cobra1/0 |
| DUEFYPH | industrial_zone | 0 | 2 | 8 | 13x RedGroup1 | 325 | 104 | 68 | 507 | 150 | 0 | 0 | 750 | 850 (1) | DartlingGun0/0 |
| DUEKAPK | snowy_castle | 0 | 2 | 60 | 20x RedGroup1 | 500 | 160 | 62 | 827 | 150 | 0 | 0 | 1,275 | 1,000 (2) | Bucc0/0 Cobra1/0 |
| DUEKGRF | temple | 0 | 2 | 52 | 24x RedGroup1 | 600 | 192 | 46 | 1043 | 148 | 0 | 0 | 1,200 | 0 (1) | Heli0/0 |
| DUEKHAP | industrial_zone | 0 | 2 | 39 | 23x RedGroup1 | 575 | 184 | 55 | 994 | 145 | 0 | 0 | 1,200 | 0 (0) | Heli0/0 |
| DUEKHHY | hydro_dam | 1 | 2 | 4 | 24x RedGroup1 | 600 | 192 | 71 | 1053 | 150 | 0 | 0 | 1,275 | 600 (1) | Cobra1/0 Bucc0/0 |
| DUEKKBG | volcano | 1 | 2 | 552 | 8x RedGroup1 | 200 | 64 | 44 | 171 | 150 | 0 | 0 | 750 | 850 (3) | DartlingGun0/0 |
| DUEKMPE | supermonkey | 0 | 2 | 818 | 12x RedGroup1 | 300 | 96 | 108 | 387 | 149 | 0 | 1 | 1,210 | 210 (1) | Tack0/3 |
| DUEKMPE | supermonkey | 1 | 2 | 10 | 18x RedGroup1 | 450 | 144 | 43 | 760 | 150 | 0 | 0 | 750 | 850 (1) | Farmer0/0 DartlingGun0/0 |
| DUEKMPE | supermonkey | 1 | 2 | 1178 | 6x RedGroup1 | 150 | 48 | 54 | 57 | 150 | 0 | 0 | 1,600 | 0 (0) | Farmer0/0 DartlingGun0/1 |
| DUEKUTG | snowfall | 1 | 2 | 351 | 11x RedGroup1, 3x BlueSpaced1 | 350 | 124 | 66 | 515 | 150 | 0 | 0 | 0 | 1,600 (2) | Farmer0/0 Farm0/0 |
| DUEKVLF | pinball_wizard | 1 | 2 | 380 | 9x RedGroup1, 1x BlueSpaced1 | 250 | 84 | 43 | 446 | 150 | 0 | 0 | 750 | 850 (2) | DartlingGun0/0 Farmer0/0 |
| DUEKVWU | cards | 0 | 2 | 73 | 26x RedGroup1 | 650 | 208 | 70 | 1161 | 139 | 0 | 2 | 600 | 850 (1) | Farm0/0 Farmer0/0 Chip0/0 |
| DUEKWLF | sprinkler | 1 | 2 | 41 | 6x RedGroup1 | 150 | 48 | 37 | 61 | 150 | 0 | 0 | 750 | 0 (1) | Farmer0/0 DartlingGun0/0 |
| DUEKWLF | sprinkler | 1 | 2 | 376 | 18x RedGroup1 | 450 | 144 | 87 | 713 | 150 | 0 | 0 | 750 | 850 (2) | Farmer0/0 DartlingGun0/0 |
| DUEMSTO | indoor_pools | 0 | 2 | 630 | 12x RedGroup1 | 300 | 96 | 58 | 386 | 150 | 0 | 0 | 1,600 | 425 (1) | DartlingGun0/1 |
| DVVBDSR | concrete_alley | 1 | 2 | 68 | 10x RedGroup1 | 250 | 80 | 53 | 336 | 150 | 0 | 0 | 875 | 850 (2) | Eng0/0 Cobra0/0 |
| DVVHKPT | offside | 1 | 2 | 52 | 18x RedGroup1 | 450 | 144 | 50 | 715 | 150 | 0 | 0 | 0 | 1,200 (1) | Farmer0/0 Farm1/0 |
| DVVHYXB | hydro_dam | 0 | 2 | 1 | 15x RedGroup1, 6x BlueSpaced1 | 525 | 192 | 150 | 969 | 150 | 0 | 0 | 450 | 1,000 (2) | Bucc0/0 Farmer0/0 |
| DUEFPKC | shallow_river | 1 | 3 | 139 | 16x RedGroup1 | 400 | 128 | 45 | 694 | 149 | 31 | 1 | 750 | 0 (1) | Farmer0/0 DartlingGun0/0 Farm0/0 |
| DVVWOUX | wattle_resorts | 1 | 3 | 55 | 19x RedGroup1 | 475 | 152 | 55 | 989 | 135 | 16 | 0 | 1,050 | 750 (1) | Farmer0/0 Farm1/0 Ninja2/0 |
| DUDOVMX | park | 0 | 3 | 18 | 20x RedGroup1 | 500 | 160 | 61 | 1046 | 150 | 12 | 0 | 750 | 850 (1) | Farmer0/0 DartlingGun0/0 Farm0/0 |
| DUDOFVR | baggage_claim | 0 | 3 | 49 | 21x RedGroup1 | 525 | 168 | 120 | 1087 | 150 | 10 | 0 | 1,775 | 775 (2) | Eng1/0 Cobra1/0 |
| DUDOSRH | zen_garden | 0 | 3 | 363 | 15x RedGroup1 | 375 | 120 | 36 | 555 | 150 | 4 | 0 | 1,575 | 850 (1) | DartlingGun0/0 Cobra1/0 |
| DUEFPWG | supermonkey | 1 | 3 | 187 | 16x RedGroup1 | 400 | 128 | 123 | 624 | 121 | 4 | 7 | 850 | 600 (1) | Farmer0/0 Farm1/0 Ace0/0 |
| DUEKBFO | temple | 0 | 3 | 133 | 21x RedGroup1 | 525 | 168 | 131 | 1185 | 103 | 3 | 9 | 985 | 340 (3) | Farm0/0 Dart0/3 |
| DVVDMDM | temple | 0 | 3 | 2 | 17x RedGroup1 | 425 | 136 | 35 | 931 | 130 | 3 | 0 | 0 | 750 (1) | Farm0/0 |
| DUEKHAP | industrial_zone | 0 | 3 | 19 | 24x RedGroup1 | 600 | 192 | 53 | 1268 | 145 | 2 | 0 | 1,200 | 0 (3) | Heli0/0 |
| DUDOABA | sprinkler | 0 | 3 | 310 | 17x RedGroup1 | 425 | 136 | 78 | 790 | 149 | 1 | 1 | 1,575 | 850 (1) | DartlingGun0/0 Cobra1/0 |
| DVVBXGX | cards | 0 | 3 | 342 | 15x RedGroup1 | 375 | 120 | 112 | 550 | 150 | 1 | 0 | 750 | 850 (2) | DartlingGun0/0 Farm0/0 Farmer0/0 |
| DUDDXBF | water_hazard | 0 | 3 | 171 | 20x RedGroup1 | 500 | 160 | 39 | 920 | 150 | 0 | 0 | 2,025 | 825 (2) | Heli0/0 Cobra1/0 |
| DUDOASB | yellow_brick | 1 | 3 | 834 | 6x RedGroup1 | 150 | 48 | 38 | 102 | 149 | 0 | 0 | 1,200 | 0 (2) | Heli0/0 Farmer0/0 |
| DUDOHXT | yellow_brick | 0 | 3 | 32 | 13x RedGroup1 | 325 | 104 | 75 | 688 | 130 | 0 | 0 | 1,200 | 0 (1) | Farm1/0 Heli0/0 |
| DUDOKEW | snowy_castle | 0 | 3 | 68 | 18x RedGroup1 | 450 | 144 | 57 | 817 | 150 | 0 | 0 | 2,000 | 175 (1) | Farmer0/0 Farmer0/0 Farmer0/0 Boom0/3 |
| DUDOOTD | shallow_river | 0 | 3 | 53 | 21x RedGroup1 | 525 | 168 | 148 | 974 | 150 | 0 | 0 | 1,050 | 400 (1) | Bucc0/1 |
| DUDORAC | interchange | 0 | 3 | 9 | 19x RedGroup1 | 475 | 152 | 68 | 771 | 150 | 0 | 0 | 750 | 850 (1) | DartlingGun0/0 |
| DUDOSKS | moon_landing | 0 | 3 | 21 | 17x RedGroup1 | 425 | 136 | 48 | 856 | 150 | 0 | 0 | 700 | 1,200 (1) | App1/0 |
| DUDOUGM | park | 0 | 3 | 80 | 10x RedGroup1 | 250 | 80 | 73 | 456 | 150 | 0 | 0 | 1,600 | 0 (0) | DartlingGun0/1 |
| DUDOYHT | the_rift | 1 | 3 | 35 | 12x RedGroup1 | 300 | 96 | 59 | 561 | 150 | 0 | 0 | 1,575 | 850 (1) | DartlingGun0/0 Cobra1/0 |
| DUEFLUO | riverside | 0 | 3 | 18 | 16x RedGroup1 | 400 | 128 | 118 | 821 | 150 | 0 | 0 | 1,050 | 450 (1) | Bucc0/1 |
| DUEFLUO | riverside | 1 | 3 | 547 | 12x RedGroup1 | 300 | 96 | 38 | 463 | 150 | 0 | 0 | 1,050 | 450 (1) | Bucc0/1 |
| DUEFRCA | indoor_pools | 1 | 3 | 24 | 16x RedGroup1 | 400 | 128 | 74 | 829 | 150 | 0 | 0 | 1,600 | 0 (1) | DartlingGun0/1 Farmer0/0 |
| DUEFRCU | snowy_castle | 0 | 3 | 23 | 23x RedGroup1 | 575 | 184 | 80 | 1212 | 142 | 0 | 1 | 1,850 | 0 (0) | Sub0/2 |
| DUEFRCU | snowy_castle | 1 | 3 | 210 | 21x RedGroup1 | 525 | 168 | 95 | 883 | 150 | 0 | 0 | 1,725 | 600 (1) | Bucc0/0 Cobra1/0 Bucc0/0 |
| DUEFYPH | industrial_zone | 1 | 3 | 339 | 18x RedGroup1 | 450 | 144 | 89 | 720 | 150 | 0 | 0 | 1,575 | 850 (1) | DartlingGun0/0 Cobra1/0 |
| DUEKAPK | snowy_castle | 0 | 3 | 65 | 19x RedGroup1 | 475 | 152 | 43 | 874 | 150 | 0 | 0 | 2,275 | 825 (2) | Bucc1/1 Cobra1/0 |
| DUEKDHC | offside | 1 | 3 | 92 | 16x RedGroup1 | 400 | 128 | 40 | 713 | 148 | 0 | 0 | 985 | 510 (5) | Farmer0/0 Dart0/3 |
| DUEKGRF | temple | 0 | 3 | 2 | 22x RedGroup1 | 550 | 176 | 41 | 1180 | 148 | 0 | 0 | 1,200 | 0 (1) | Heli0/0 Farmer0/0 |
| DUEKHHY | hydro_dam | 1 | 3 | 31 | 23x RedGroup1 | 575 | 184 | 62 | 1032 | 150 | 0 | 0 | 1,875 | 1,275 (3) | Cobra1/0 Bucc0/1 |
| DUEKKBG | volcano | 1 | 3 | 96 | 7x RedGroup1 | 175 | 56 | 34 | 108 | 150 | 0 | 0 | 750 | 850 (1) | DartlingGun0/0 Farm0/0 Farmer0/0 |
| DUEKMPE | supermonkey | 1 | 3 | 57 | 17x RedGroup1 | 425 | 136 | 322 | 876 | 150 | 0 | 0 | 1,600 | 0 (0) | Farmer0/0 DartlingGun0/1 |
| DUEKVLF | pinball_wizard | 1 | 3 | 19 | 7x RedGroup1, 2x BlueSpaced1 | 225 | 80 | 34 | 440 | 150 | 0 | 0 | 750 | 850 (1) | DartlingGun0/0 Farmer0/0 Farm0/0 |
| DUEKVWU | cards | 1 | 3 | 197 | 9x RedGroup1 | 225 | 72 | 38 | 244 | 150 | 0 | 0 | 750 | 850 (1) | DartlingGun0/0 |
| DUEKWLF | sprinkler | 1 | 3 | 103 | 18x RedGroup1 | 450 | 144 | 70 | 884 | 150 | 0 | 0 | 750 | 850 (2) | Farmer0/0 DartlingGun0/0 Farm0/0 |
| DUEKWXS | sprinkler | 1 | 3 | 3 | 20x RedGroup1 | 500 | 160 | 64 | 1048 | 130 | 0 | 0 | 1,200 | 0 (1) | Farm0/0 Farmer0/0 Heli0/0 |
| DUEMSTO | indoor_pools | 0 | 3 | 41 | 20x RedGroup1 | 500 | 160 | 101 | 1044 | 150 | 0 | 0 | 1,600 | 425 (1) | DartlingGun0/1 |
| DVVDMDM | temple | 0 | 4 | 49 | 29x BlueGroup1 | 1,218 | 348 | 222 | 1201 | 127 | 91 | 0 | 750 | 0 (1) | Farm0/0 DartlingGun0/0 |
| DUDODGR | the_rift | 1 | 4 | 454 | 4x PinkSpaced1 | 168 | 60 | 42 | 301 | 146 | 59 | 0 | 850 | 1,200 (2) | Farmer0/0 Ace0/0 Farm0/0 |
| DUAXCUA | interchange | 0 | 4 | 57 | 5x PinkSpaced1 | 210 | 75 | 37 | 473 | 130 | 46 | 3 | 700 | 1,200 (1) | Farmer0/0 Farmer0/0 App1/0 |
| DUDOBHC | shapes | 1 | 4 | 798 | 5x PinkSpaced1 | 210 | 75 | 58 | 264 | 97 | 44 | 23 | 1,300 | 250 (1) | App1/0 Farm0/0 Chip0/0 |
| DUDOGPK | swan_lake | 0 | 4 | 821 | 5x PinkSpaced1 | 210 | 75 | 40 | 55 | 133 | 43 | 17 | 1,050 | 450 (2) | Bucc0/1 Farm1/0 Farmer0/0 |
| DUEFPKC | shallow_river | 0 | 4 | 564 | 5x PinkSpaced1 | 210 | 75 | 34 | 41 | 150 | 41 | 0 | 1,050 | 0 (0) | Farmer0/0 Bucc0/1 Farm0/0 |
| DVVBELU | mountain_pass | 0 | 4 | 26 | 4x BlueGroup1, 3x PinkSpaced1 | 294 | 93 | 37 | 142 | 150 | 39 | 0 | 950 | 350 (1) | Eng1/0 Farm0/0 |
| DUDOGPK | swan_lake | 0 | 4 | 121 | 5x PinkSpaced1 | 210 | 75 | 41 | 52 | 150 | 36 | 7 | 1,050 | 450 (2) | Bucc0/1 Farm1/0 Farmer0/0 |
| DUDOABA | sprinkler | 1 | 4 | 5 | 10x PinkSpaced1 | 420 | 150 | 41 | 607 | 150 | 31 | 0 | 950 | 800 (2) | Eng1/0 |
| DUDOOTD | shallow_river | 1 | 4 | 576 | 6x PinkSpaced1 | 252 | 90 | 43 | 442 | 150 | 31 | 0 | 1,600 | 0 (2) | DartlingGun0/1 |
| DUDOKRY | farmyard | 1 | 4 | 38 | 3x PinkSpaced1 | 126 | 45 | 37 | 18 | 130 | 27 | 0 | 750 | 200 (1) | Farmer0/0 Farm2/0 App0/1 |
| DUEKFRG | offside | 1 | 4 | 851 | 5x PinkSpaced1 | 210 | 75 | 36 | 33 | 129 | 27 | 2 | 1,300 | 600 (1) | Farm2/0 Farmer0/0 App1/0 Chip0/0 |
| DUDOASB | yellow_brick | 1 | 4 | 759 | 9x BlueGroup1, 4x PinkSpaced1 | 546 | 168 | 99 | 485 | 149 | 26 | 0 | 1,200 | 0 (0) | Heli0/0 Farmer0/0 Farm1/0 |
| DUEFRCA | indoor_pools | 0 | 4 | 55 | 7x PinkSpaced1 | 294 | 105 | 87 | 342 | 133 | 23 | 0 | 1,575 | 0 (0) | Boom2/2 Chip0/0 |
| DUEFPWG | supermonkey | 1 | 4 | 49 | 6x BlueGroup1, 6x PinkSpaced1 | 504 | 162 | 60 | 564 | 118 | 22 | 7 | 1,450 | 0 (0) | Farmer0/0 Farm1/0 Ace0/0 Chip0/0 |
| DVVBXGX | cards | 1 | 4 | 517 | 5x PinkSpaced1 | 210 | 75 | 34 | 323 | 131 | 21 | 0 | 985 | 340 (2) | Farm1/0 Dart0/3 |
| DUDOPAW | interchange | 0 | 4 | 44 | 10x BlueGroup1 | 420 | 120 | 97 | 217 | 128 | 20 | 0 | 0 | 1,200 (1) | Farm1/0 |
| DUDOKRY | farmyard | 0 | 4 | 12 | 4x PinkSpaced1 | 168 | 60 | 49 | 68 | 120 | 19 | 3 | 850 | 600 (1) | Farm2/0 Farmer0/0 Ace0/0 |
| DUEKKVK | shallow_river | 1 | 4 | 1205 | 2x BlueSpaced1, 1x PinkSpaced1 | 92 | 39 | 80 | 101 | 95 | 18 | 15 | 1,450 | 0 (1) | Farm1/0 Ace0/0 Chip0/0 Farmer0/0 |
| DUDOKRY | farmyard | 1 | 4 | 669 | 3x PinkSpaced1 | 126 | 45 | 37 | 125 | 120 | 17 | 10 | 750 | 1,400 (2) | Farmer0/0 Farm2/0 App0/1 |
| DUDOPAW | interchange | 0 | 4 | 489 | 6x BlueGroup1 | 252 | 72 | 45 | 101 | 125 | 17 | 3 | 1,200 | 0 (0) | Farm1/0 Heli0/0 |
| DVVUOAF | yellow_brick | 0 | 4 | 1212 | 8x BlueGroup1 | 336 | 96 | 52 | 133 | 150 | 17 | 0 | 1,200 | 900 (1) | Farmer0/0 Heli0/0 Farm1/0 |
| DUDOSRH | zen_garden | 1 | 4 | 1060 | 12x BlueGroup1 | 504 | 144 | 61 | 311 | 150 | 16 | 0 | 1,600 | 250 (2) | DartlingGun0/1 Farmer0/0 Farm0/0 |
| DUEKTMC | the_rift | 0 | 4 | 287 | 10x PinkSpaced1 | 420 | 150 | 34 | 1171 | 98 | 16 | 7 | 775 | 600 (2) | Farm0/0 Boom2/0 |
| DUDOPYX | mountain_pass | 1 | 4 | 51 | 5x PinkSpaced1 | 210 | 75 | 48 | 353 | 142 | 15 | 9 | 1,375 | 600 (2) | Farmer0/0 Boom2/0 Chip0/0 Farm0/0 |
| DUDOHXT | yellow_brick | 0 | 4 | 745 | 21x BlueGroup1, 3x PinkSpaced1 | 1,008 | 297 | 141 | 1050 | 130 | 13 | 0 | 1,200 | 900 (1) | Farm2/0 Heli0/0 Farmer0/0 |
| DUEMLLS | bottomless_pit | 1 | 4 | 616 | 8x PinkSpaced1 | 336 | 120 | 62 | 369 | 112 | 12 | 8 | 750 | 850 (3) | Farm1/0 DartlingGun0/0 |
| DUEKDHC | offside | 1 | 4 | 140 | 12x BlueGroup1, 3x PinkSpaced1 | 630 | 189 | 72 | 547 | 148 | 10 | 0 | 1,495 | 475 (1) | Farmer0/0 Dart0/3 Farm1/0 Dart0/2 |
| DUEKFFT | interchange | 1 | 4 | 3 | 38x BlueGroup1 | 1,596 | 456 | 94 | 1554 | 133 | 10 | 5 | 750 | 1,400 (2) | Farmer0/0 Farm1/0 App0/1 |
| DVVHYXB | hydro_dam | 0 | 4 | 14 | 11x BlueGroup1, 6x PinkSpaced1 | 714 | 222 | 78 | 597 | 150 | 9 | 4 | 1,450 | 450 (2) | Bucc1/1 Farmer0/0 Farm0/0 |
| DUDOHXT | yellow_brick | 0 | 4 | 389 | 7x BlueGroup1 | 294 | 84 | 45 | 107 | 130 | 8 | 5 | 1,200 | 900 (1) | Farm2/0 Heli0/0 Farmer0/0 |
| DUEKHAP | industrial_zone | 0 | 4 | 11 | 8x BlueGroup1 | 336 | 96 | 48 | 327 | 143 | 6 | 0 | 1,200 | 900 (1) | Heli0/0 Farm1/0 Farmer0/0 |
| DUEKHAP | industrial_zone | 0 | 4 | 653 | 7x PinkSpaced1 | 294 | 105 | 40 | 248 | 143 | 6 | 0 | 2,100 | 0 (0) | Heli1/0 Farm1/0 Farmer0/0 |
| DUDDXBF | water_hazard | 1 | 4 | 151 | 4x PinkSpaced1 | 168 | 60 | 38 | 110 | 150 | 5 | 12 | 1,050 | 400 (1) | Bucc0/1 |
| DUDOLAO | shapes | 0 | 4 | 957 | 6x PinkSpaced1 | 252 | 90 | 77 | 166 | 103 | 5 | 15 | 850 | 600 (3) | Farmer0/0 Farm2/0 Ace0/0 |
| DUDOOTD | shallow_river | 1 | 4 | 53 | 5x PinkSpaced1 | 210 | 75 | 37 | 43 | 150 | 5 | 24 | 1,600 | -1,600 (0) | DartlingGun0/1 |
| DUEKCRA | shapes | 1 | 4 | 907 | 5x PinkSpaced1 | 210 | 75 | 35 | 33 | 93 | 5 | 35 | 1,550 | 0 (1) | Farmer0/0 Farm2/0 App1/1 Chip0/0 |
| DUEKVWU | cards | 0 | 4 | 5 | 28x BlueGroup1 | 1,176 | 336 | 138 | 1180 | 139 | 5 | 4 | 1,450 | 1,000 (2) | Farm1/0 Farmer0/0 Chip0/0 Ace0/0 |
| DUAGFDM | battle_sands | 0 | 4 | 763 | 8x PinkSpaced1, 7x BlueGroup1 | 630 | 204 | 150 | 660 | 149 | 4 | 0 | 1,185 | 1,295 (6) | Farmer0/0 Farm1/0 Dart0/3 Dart0/0 |
| DUEKMPE | supermonkey | 0 | 4 | 78 | 28x BlueGroup1, 4x PinkSpaced1 | 1,344 | 396 | 132 | 1662 | 149 | 4 | 0 | 1,420 | 300 (1) | Tack1/3 |
| DUEFLUO | riverside | 0 | 4 | 1318 | 5x PinkSpaced1 | 210 | 75 | 34 | 44 | 150 | 3 | 0 | 1,500 | 0 (0) | Bucc0/1 Bucc0/0 |
| DUAFLPX | frozen_river | 1 | 4 | 4 | 5x PinkSpaced1 | 210 | 75 | 39 | 49 | 85 | 2 | 0 | 700 | 0 (0) | Farm1/0 App1/0 |
| DUDODKE | the_rift | 1 | 4 | 51 | 20x BlueGroup1 | 840 | 240 | 46 | 651 | 96 | 2 | 0 | 1,950 | 0 (0) | Farmer0/0 Farm1/0 Ace1/0 Chip0/0 |
| DUDOEHT | ying_yang | 1 | 4 | 99 | 6x PinkSpaced1 | 252 | 90 | 42 | 158 | 150 | 2 | 0 | 1,875 | 825 (2) | Bucc0/1 Cobra1/0 |
| DVVBDSR | concrete_alley | 0 | 4 | 703 | 7x PinkSpaced1 | 294 | 105 | 42 | 248 | 148 | 2 | 0 | 3,050 | 1,300 (4) | Cobra1/0 Cobra2/0 MortarTower0/0 |
| DUDOLAP | offside | 0 | 4 | 3 | 5x PinkSpaced1 | 210 | 75 | 34 | 40 | 150 | 1 | 0 | 2,400 | 825 (2) | DartlingGun0/0 Cobra1/0 Cobra1/0 |
| DUEFLSX | interchange | 0 | 4 | 16 | 10x BlueGroup1, 1x RedGroup1, 1x PinkSpaced1 | 487 | 143 | 57 | 612 | 113 | 1 | 0 | 1,450 | 500 (1) | Farmer0/0 Farm1/0 Ace0/0 Chip0/0 |
| DUEKDHC | offside | 1 | 4 | 1099 | 7x BlueGroup1, 2x PinkSpaced1 | 378 | 114 | 43 | 246 | 139 | 1 | 9 | 1,970 | 0 (1) | Farmer0/0 Dart0/3 Farm1/0 Dart0/3 |
| DUAFLPX | frozen_river | 0 | 4 | 95 | 6x PinkSpaced1 | 252 | 90 | 64 | 141 | 147 | 0 | 0 | 1,750 | 0 (1) | Eng0/0 Farmer0/0 Farm0/0 Eng2/0 |
| DUDDXBF | water_hazard | 0 | 4 | 17 | 36x BlueGroup1, 1x RedGroup1 | 1,537 | 440 | 92 | 1602 | 150 | 0 | 0 | 2,450 | 400 (1) | Heli0/0 Cobra1/0 Cobra0/0 |
| DUDLYPA | offside | 1 | 4 | 8 | 39x BlueGroup1 | 1,638 | 468 | 159 | 1561 | 125 | 0 | 0 | 1,600 | 0 (1) | Farmer0/0 Farm1/0 DartlingGun0/1 |
| DUDOASB | yellow_brick | 0 | 4 | 658 | 4x PinkSpaced1 | 168 | 60 | 36 | 30 | 119 | 0 | 0 | 2,000 | 0 (0) | Boom1/0 Cobra1/0 Chip0/0 |
| DUDOASB | yellow_brick | 1 | 4 | 41 | 7x BlueGroup1, 1x RedGroup1 | 319 | 92 | 54 | 311 | 149 | 0 | 0 | 1,200 | 0 (1) | Heli0/0 Farmer0/0 Farm0/0 |
| DUDOBVS | wattle_resorts | 1 | 4 | 3 | 17x BlueGroup1, 3x PinkSpaced1 | 840 | 249 | 96 | 710 | 141 | 0 | 0 | 1,200 | 0 (2) | Heli0/0 |
| DUDOCEM | swamp | 0 | 4 | 6 | 5x PinkSpaced1 | 210 | 75 | 36 | 45 | 55 | 0 | 0 | 1,600 | 0 (1) | Farmer0/0 Farm1/0 DartlingGun0/1 |
| DUDODKT | battle_sands | 1 | 4 | 7 | 22x BlueGroup1 | 924 | 264 | 144 | 731 | 150 | 0 | 0 | 0 | 1,200 (1) | Farm1/0 |
| DUDOFVR | baggage_claim | 0 | 4 | 270 | 14x BlueGroup1 | 588 | 168 | 111 | 402 | 140 | 0 | 0 | 2,550 | 825 (2) | Eng2/0 Cobra1/0 Cobra0/0 |
| DUDOFVR | baggage_claim | 0 | 4 | 877 | 10x BlueGroup1, 1x RedGroup1 | 445 | 128 | 88 | 316 | 140 | 0 | 0 | 3,375 | 0 (0) | Eng2/0 Cobra1/0 Cobra0/0 Cobra1/0 |
| DUDOFVR | baggage_claim | 1 | 4 | 974 | 14x BlueGroup1, 1x PinkSpaced1 | 630 | 183 | 109 | 513 | 149 | 0 | 0 | 2,020 | 300 (1) | Tack1/3 Chip0/0 |
| DUDOHXT | yellow_brick | 0 | 4 | 22 | 9x BlueGroup1 | 378 | 108 | 98 | 176 | 130 | 0 | 13 | 1,200 | 900 (2) | Farm1/0 Heli0/0 Farmer0/0 |
| DUDOKEW | snowy_castle | 0 | 4 | 32 | 42x BlueGroup1 | 1,764 | 504 | 123 | 1610 | 150 | 0 | 0 | 2,175 | 200 (3) | Farmer0/0 Farmer0/0 Farmer0/0 Boom1/3 |
| DUDOOBH | swan_lake | 0 | 4 | 11 | 16x PinkSpaced1 | 672 | 240 | 94 | 1330 | 145 | 0 | 3 | 1,875 | 580 (2) | Bucc0/1 Cobra1/0 |
| DUDOOTD | shallow_river | 0 | 4 | 100 | 15x BlueGroup1 | 630 | 180 | 91 | 592 | 150 | 0 | 0 | 1,450 | 0 (0) | Bucc1/1 |
| DUDOPKK | ying_yang | 1 | 4 | 0 | 26x BlueGroup1, 6x PinkSpaced1 | 1,344 | 402 | 145 | 1326 | 150 | 0 | 1 | 2,925 | 1,000 (2) | Bucc0/0 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUDORAC | interchange | 0 | 4 | 2 | 11x BlueGroup1, 2x PinkSpaced1 | 546 | 162 | 66 | 466 | 150 | 0 | 0 | 1,600 | 575 (2) | DartlingGun0/1 |
| DUDORAC | interchange | 0 | 4 | 654 | 21x BlueGroup1, 1x PinkSpaced1 | 924 | 267 | 155 | 885 | 150 | 0 | 0 | 1,600 | 1,000 (3) | DartlingGun0/1 |
| DUDOSKS | moon_landing | 0 | 4 | 975 | 10x BlueGroup1, 1x RedGroup1 | 445 | 128 | 99 | 264 | 150 | 0 | 0 | 1,900 | 0 (1) | App2/0 Farm0/0 |
| DUDOTXX | wattle_resorts | 1 | 4 | 62 | 11x BlueGroup1 | 462 | 132 | 40 | 424 | 150 | 0 | 0 | 1,450 | 0 (1) | Bucc1/1 Farmer0/0 Farm1/0 |
| DUDOTXX | wattle_resorts | 1 | 4 | 977 | 19x BlueGroup1 | 798 | 228 | 59 | 637 | 150 | 0 | 0 | 1,450 | 0 (1) | Bucc1/1 Farmer0/0 Farm1/0 |
| DUDOUGM | park | 0 | 4 | 21 | 33x BlueGroup1 | 1,386 | 396 | 169 | 1273 | 150 | 0 | 0 | 1,600 | 1,000 (2) | DartlingGun0/1 |
| DUDOVMX | park | 0 | 4 | 20 | 10x BlueGroup1, 1x RedGroup1 | 445 | 128 | 57 | 491 | 138 | 0 | 0 | 1,600 | 0 (0) | Farmer0/0 DartlingGun0/1 Farm0/0 |
| DUDOVMX | park | 0 | 4 | 934 | 8x BlueGroup1 | 336 | 96 | 93 | 245 | 138 | 0 | 0 | 1,600 | 250 (3) | Farmer0/0 DartlingGun0/1 Farm0/0 |
| DUDOVMX | park | 0 | 4 | 1449 | 8x BlueGroup1 | 336 | 96 | 50 | 131 | 138 | 0 | 0 | 1,600 | 250 (3) | Farmer0/0 DartlingGun0/1 Farm0/0 |
| DUDOYHG | cards | 0 | 4 | 9 | 6x PinkSpaced1 | 252 | 90 | 41 | 126 | 150 | 0 | 0 | 1,375 | 600 (1) | Farmer0/0 Boom2/0 Farm0/0 Chip0/0 |
| DUDOYHG | cards | 0 | 4 | 941 | 4x PinkSpaced1 | 168 | 60 | 52 | 282 | 150 | 0 | 0 | 1,975 | 0 (1) | Farmer0/0 Boom2/0 Farm0/0 Chip0/0 Chip0/0 |
| DUDOYHT | the_rift | 0 | 4 | 88 | 16x BlueGroup1, 3x PinkSpaced1 | 798 | 237 | 105 | 609 | 146 | 0 | 0 | 1,200 | 900 (1) | Heli0/0 |
| DUDOYHT | the_rift | 1 | 4 | 720 | 13x BlueGroup1, 2x PinkSpaced1, 2x RedGroup1 | 680 | 202 | 173 | 703 | 150 | 0 | 0 | 2,425 | 825 (2) | DartlingGun0/1 Cobra1/0 |
| DUEFLUO | riverside | 1 | 4 | 14 | 32x BlueGroup1 | 1,344 | 384 | 169 | 1380 | 150 | 0 | 0 | 1,050 | 1,050 (2) | Bucc0/1 |
| DUEFRCA | indoor_pools | 1 | 4 | 36 | 40x BlueGroup1 | 1,680 | 480 | 170 | 1532 | 150 | 0 | 19 | 1,600 | 0 (1) | DartlingGun0/1 Farmer0/0 Farm0/0 |
| DUEFRCU | snowy_castle | 0 | 4 | 6 | 46x BlueGroup1 | 1,932 | 552 | 229 | 1826 | 142 | 0 | 0 | 1,850 | 0 (0) | Sub0/2 |
| DUEFRCU | snowy_castle | 1 | 4 | 7 | 46x BlueGroup1, 1x RedGroup1 | 1,957 | 560 | 225 | 1865 | 150 | 0 | 0 | 2,325 | 0 (0) | Bucc0/1 Cobra1/0 Bucc0/0 |
| DUEFYPH | industrial_zone | 0 | 4 | 2 | 12x BlueGroup1 | 504 | 144 | 81 | 333 | 150 | 0 | 0 | 1,600 | 825 (2) | DartlingGun0/1 |
| DUEKAPK | snowy_castle | 0 | 4 | 15 | 32x BlueGroup1, 1x RedGroup1 | 1,369 | 392 | 114 | 1513 | 150 | 0 | 0 | 2,700 | 825 (2) | Bucc1/1 Cobra1/0 Cobra0/0 |
| DUEKDTO | riverside | 0 | 4 | 52 | 38x BlueGroup1 | 1,596 | 456 | 121 | 1486 | 81 | 0 | 0 | 1,600 | 1,600 (2) | Farmer0/0 Farm1/0 DartlingGun0/1 |
| DUEKGRF | temple | 0 | 4 | 81 | 17x BlueGroup1, 1x PinkSpaced1 | 756 | 219 | 139 | 782 | 148 | 0 | 0 | 1,200 | 0 (1) | Heli0/0 Farmer0/0 Farm0/0 |
| DUEKGSV | snowy_castle | 1 | 4 | 50 | 6x BlueGroup1, 5x PinkSpaced1 | 462 | 147 | 97 | 425 | 127 | 0 | 0 | 1,300 | 0 (1) | Farm1/0 Farmer0/0 App1/0 Chip0/0 |
| DUEKHHY | hydro_dam | 1 | 4 | 10 | 19x BlueGroup1 | 798 | 228 | 64 | 724 | 150 | 0 | 0 | 3,150 | 400 (1) | Cobra1/0 Bucc0/1 Cobra1/0 Bucc0/0 |
| DUEKHHY | hydro_dam | 1 | 4 | 977 | 13x BlueGroup1 | 546 | 156 | 65 | 344 | 150 | 0 | 0 | 3,550 | 0 (0) | Cobra1/0 Bucc1/1 Cobra1/0 Bucc0/0 |
| DUEKHHY | hydro_dam | 1 | 4 | 1543 | 6x BlueGroup1 | 252 | 72 | 38 | 76 | 150 | 0 | 0 | 3,550 | 825 (2) | Cobra1/0 Bucc1/1 Cobra1/0 Bucc0/0 |
| DUEKKBG | volcano | 0 | 4 | 61 | 6x BlueGroup1, 3x PinkSpaced1 | 378 | 117 | 97 | 251 | 150 | 0 | 0 | 1,450 | 0 (2) | Bucc1/1 |
| DUEKMPE | supermonkey | 1 | 4 | 409 | 7x BlueGroup1 | 294 | 84 | 47 | 92 | 150 | 0 | 0 | 1,600 | 0 (0) | Farmer0/0 DartlingGun0/1 |
| DUEKMPE | supermonkey | 1 | 4 | 1122 | 7x BlueGroup1, 1x RedGroup1 | 319 | 92 | 49 | 137 | 150 | 0 | 0 | 1,600 | 0 (0) | Farmer0/0 DartlingGun0/1 |
| DUEKMPE | supermonkey | 1 | 4 | 1487 | 8x BlueGroup1 | 336 | 96 | 49 | 126 | 150 | 0 | 0 | 1,600 | 0 (0) | Farmer0/0 DartlingGun0/1 |
| DUEKWLF | sprinkler | 1 | 4 | 21 | 25x BlueGroup1, 8x RedGroup1, 1x PinkSpaced1 | 1,292 | 379 | 162 | 1442 | 150 | 0 | 0 | 1,600 | 0 (0) | Farmer0/0 DartlingGun0/1 Farm1/0 |
| DUEKWXS | sprinkler | 1 | 4 | 136 | 32x BlueGroup1 | 1,344 | 384 | 96 | 1290 | 130 | 0 | 0 | 1,200 | 0 (1) | Farm1/0 Farmer0/0 Heli0/0 |
| DUEMSTO | indoor_pools | 0 | 4 | 237 | 34x BlueGroup1 | 1,428 | 408 | 125 | 1267 | 150 | 0 | 1 | 2,025 | 1,225 (3) | DartlingGun0/1 Cobra0/0 |
| DVVBDSR | concrete_alley | 0 | 4 | 7 | 4x BlueGroup1, 3x RedGroup1 | 243 | 72 | 54 | 243 | 148 | 0 | 0 | 2,400 | 1,150 (2) | Cobra1/0 Cobra1/0 MortarTower0/0 |
| DVVHKPT | offside | 1 | 4 | 39 | 6x PinkSpaced1, 3x BlueGroup1 | 378 | 126 | 63 | 331 | 150 | 0 | 0 | 1,200 | 900 (1) | Farmer0/0 Farm1/0 Heli0/0 |
| DVVUOAF | yellow_brick | 0 | 4 | 51 | 27x BlueGroup1 | 1,134 | 324 | 133 | 943 | 150 | 0 | 0 | 1,200 | 900 (2) | Farmer0/0 Heli0/0 Farm0/0 |
| DVVWOUX | wattle_resorts | 1 | 4 | 1 | 43x BlueGroup1, 1x RedGroup1 | 1,831 | 524 | 179 | 1743 | 119 | 0 | 0 | 1,800 | 0 (1) | Farmer0/0 Farm1/0 Ninja2/0 MortarTower0/0 |
| DUEFRCA | indoor_pools | 1 | 5 | 31 | 19x BlueGroup1 | 798 | 228 | 65 | 821 | 131 | 46 | 0 | 1,600 | 400 (1) | DartlingGun0/1 Farmer0/0 Farm1/0 |
| DUDOBHC | shapes | 1 | 5 | 25 | 6x PinkSpaced1 | 252 | 90 | 59 | 269 | 72 | 36 | 4 | 1,550 | 1,200 (1) | App1/0 Farm0/0 Chip1/0 |
| DUEKKOK | bottomless_pit | 1 | 5 | 195 | 5x PinkSpaced1 | 210 | 75 | 41 | 36 | 119 | 32 | 0 | 750 | 850 (2) | Farm2/0 Farmer0/0 DartlingGun0/0 Farm0/0 |
| DUDOSRH | zen_garden | 1 | 5 | 20 | 5x BlueGroup1, 3x PinkSpaced1 | 336 | 105 | 33 | 224 | 150 | 27 | 0 | 1,850 | 750 (1) | DartlingGun1/1 Farmer0/0 Farm1/0 |
| DVVWYEW | baggage_claim | 1 | 5 | 390 | 6x BlueGroup1 | 252 | 72 | 93 | 51 | 150 | 24 | 0 | 750 | 850 (2) | DartlingGun0/0 Farm1/0 Farmer0/0 |
| DUEKKVK | shallow_river | 1 | 5 | 199 | 4x PinkSpaced1 | 168 | 60 | 54 | 136 | 93 | 16 | 2 | 1,450 | 600 (2) | Farm1/0 Ace0/0 Chip0/0 Farmer0/0 |
| DUDOVMX | park | 0 | 5 | 930 | 9x BlueGroup1 | 378 | 108 | 50 | 173 | 138 | 10 | 0 | 1,850 | 0 (1) | Farmer0/0 DartlingGun1/1 Farm2/0 |
| DVVUYFX | mountain_pass | 1 | 5 | 69 | 3x PinkSpaced1, 1x BlueSpaced1 | 151 | 57 | 33 | 211 | 102 | 8 | 2 | 1,775 | 575 (4) | Boom2/0 Boom0/0 Farm1/0 Chip0/0 |
| DUDOHXT | yellow_brick | 0 | 5 | 18 | 23x BlueGroup1, 3x PinkSpaced1 | 1,092 | 321 | 129 | 1303 | 117 | 5 | 9 | 2,100 | 0 (2) | Farm2/0 Heli1/0 Farmer0/0 |
| DUDOPAW | interchange | 0 | 5 | 225 | 24x BlueGroup1 | 1,008 | 288 | 92 | 818 | 108 | 4 | 0 | 1,200 | 900 (2) | Farm1/0 Heli0/0 |
| DUDOVMX | park | 0 | 5 | 572 | 8x BlueGroup1 | 336 | 96 | 47 | 132 | 138 | 3 | 0 | 1,850 | 0 (1) | Farmer0/0 DartlingGun1/1 Farm2/0 |
| DUEMSTO | indoor_pools | 0 | 5 | 13 | 25x BlueGroup1 | 1,050 | 300 | 141 | 1026 | 149 | 2 | 0 | 3,250 | 825 (4) | DartlingGun0/1 Cobra1/0 Cobra1/0 |
| DUDDXBF | water_hazard | 0 | 5 | 5 | 21x BlueGroup1 | 882 | 252 | 81 | 861 | 150 | 0 | 0 | 2,850 | 1,975 (4) | Heli0/0 Cobra1/0 Cobra1/0 |
| DUDLYPA | offside | 1 | 5 | 29 | 27x BlueGroup1 | 1,134 | 324 | 110 | 1120 | 125 | 0 | 0 | 1,600 | 1,600 (3) | Farmer0/0 Farm2/0 DartlingGun0/1 Farm0/0 |
| DUDOABA | sprinkler | 0 | 5 | 109 | 27x BlueGroup1 | 1,134 | 324 | 115 | 947 | 148 | 0 | 0 | 3,900 | 825 (2) | DartlingGun0/1 Cobra2/0 Cobra1/0 |
| DUDOEHT | ying_yang | 1 | 5 | 318 | 4x PinkSpaced1 | 168 | 60 | 34 | 26 | 148 | 0 | 0 | 2,700 | 1,450 (3) | Bucc0/1 Cobra1/0 Cobra1/0 |
| DUDOFVR | baggage_claim | 0 | 5 | 298 | 18x BlueGroup1, 2x RedGroup1 | 806 | 232 | 101 | 664 | 140 | 0 | 0 | 3,375 | 0 (0) | Eng2/0 Cobra1/0 Cobra0/0 Cobra1/0 |
| DUDOFVR | baggage_claim | 1 | 5 | 39 | 16x BlueGroup1, 2x PinkSpaced1 | 756 | 222 | 107 | 799 | 149 | 0 | 0 | 2,320 | 0 (0) | Tack2/3 Chip0/0 |
| DUDOGPK | swan_lake | 1 | 5 | 22 | 6x PinkSpaced1 | 252 | 90 | 38 | 566 | 103 | 0 | 0 | 1,050 | 1,000 (2) | Farm2/0 Farmer0/0 Bucc0/1 |
| DUDOKEW | snowy_castle | 0 | 5 | 5 | 21x BlueGroup1 | 882 | 252 | 80 | 865 | 150 | 0 | 0 | 2,375 | 0 (1) | Farmer0/0 Farmer0/0 Farmer0/0 Boom2/3 Farm1/0 |
| DUDOOTD | shallow_river | 0 | 5 | 22 | 24x BlueGroup1 | 1,008 | 288 | 92 | 1000 | 150 | 0 | 0 | 1,875 | 1,450 (3) | Bucc1/1 Cobra0/0 |
| DUDORAC | interchange | 0 | 5 | 15 | 23x BlueGroup1 | 966 | 276 | 139 | 947 | 150 | 0 | 0 | 2,175 | 1,250 (3) | DartlingGun0/1 Boom1/0 |
| DUDOSKS | moon_landing | 0 | 5 | 35 | 7x BlueGroup1 | 294 | 84 | 44 | 157 | 150 | 0 | 0 | 1,900 | 0 (1) | App2/0 Farm0/0 |
| DUDOSKS | moon_landing | 0 | 5 | 394 | 16x BlueGroup1 | 672 | 192 | 86 | 485 | 150 | 0 | 0 | 1,900 | 0 (0) | App2/0 Farm1/0 |
| DUDOTXX | wattle_resorts | 1 | 5 | 65 | 27x BlueGroup1 | 1,134 | 324 | 88 | 1159 | 150 | 0 | 0 | 1,450 | 450 (2) | Bucc1/1 Farmer0/0 Farm2/0 |
| DUDOVMX | park | 0 | 5 | 211 | 8x BlueGroup1 | 336 | 96 | 49 | 129 | 138 | 0 | 0 | 1,600 | 250 (2) | Farmer0/0 DartlingGun0/1 Farm1/0 |
| DUDOYHT | the_rift | 0 | 5 | 57 | 12x BlueGroup1 | 504 | 144 | 83 | 303 | 146 | 0 | 0 | 2,100 | 0 (0) | Heli1/0 |
| DUDOYHT | the_rift | 1 | 5 | 164 | 7x BlueGroup1, 1x RedGroup1 | 319 | 92 | 97 | 137 | 150 | 0 | 0 | 3,250 | 425 (1) | DartlingGun0/1 Cobra1/0 Cobra1/0 |
| DUDOYHT | the_rift | 1 | 5 | 535 | 8x BlueGroup1 | 336 | 96 | 49 | 124 | 150 | 0 | 0 | 3,250 | 425 (1) | DartlingGun0/1 Cobra1/0 Cobra1/0 |
| DUEFLUO | riverside | 1 | 5 | 21 | 25x BlueGroup1 | 1,050 | 300 | 135 | 1035 | 150 | 0 | 0 | 2,100 | 0 (0) | Bucc0/1 Bucc0/1 |
| DUEFRCU | snowy_castle | 0 | 5 | 1 | 26x BlueGroup1 | 1,092 | 312 | 149 | 1077 | 142 | 0 | 0 | 1,850 | 0 (0) | Sub0/2 |
| DUEFRCU | snowy_castle | 1 | 5 | 31 | 25x BlueGroup1 | 1,050 | 300 | 127 | 1029 | 150 | 0 | 0 | 2,325 | 1,000 (2) | Bucc0/1 Cobra1/0 Bucc0/0 |
| DUEKAPK | snowy_castle | 0 | 5 | 5 | 19x BlueGroup1 | 798 | 228 | 174 | 728 | 150 | 0 | 0 | 3,925 | 1,400 (4) | Bucc1/1 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUEKDHC | offside | 1 | 5 | 63 | 18x BlueGroup1 | 756 | 216 | 63 | 559 | 138 | 0 | 0 | 1,970 | 0 (1) | Farmer0/0 Dart0/3 Farm1/0 Dart0/3 |
| DUEKDHC | offside | 1 | 5 | 903 | 8x BlueGroup1 | 336 | 96 | 41 | 169 | 138 | 0 | 0 | 1,970 | 985 (4) | Farmer0/0 Dart0/3 Farm2/0 Dart0/3 |
| DUEKDTO | riverside | 0 | 5 | 36 | 23x BlueGroup1 | 966 | 276 | 68 | 991 | 81 | 0 | 0 | 3,200 | 0 (0) | Farmer0/0 Farm1/0 DartlingGun0/1 DartlingGun0/1 |
| DUEKFFT | interchange | 1 | 5 | 5 | 25x BlueGroup1 | 1,050 | 300 | 72 | 1009 | 118 | 0 | 0 | 2,150 | 0 (1) | Farmer0/0 Farm1/0 App2/1 |
| DUEKGAM | offside | 0 | 5 | 542 | 17x BlueGroup1 | 714 | 204 | 104 | 518 | 87 | 0 | 0 | 1,495 | 600 (1) | Farmer0/0 Farm2/0 Chip0/0 Glue2/1 |
| DUEKGRF | temple | 0 | 5 | 67 | 21x BlueGroup1, 2x PinkSpaced1 | 966 | 282 | 84 | 883 | 148 | 0 | 0 | 1,200 | 900 (2) | Heli0/0 Farmer0/0 Farm1/0 |
| DUEKHHY | hydro_dam | 1 | 5 | 471 | 21x BlueGroup1 | 882 | 252 | 90 | 709 | 150 | 0 | 0 | 3,550 | 825 (2) | Cobra1/0 Bucc1/1 Cobra1/0 Bucc0/0 |
| DUEKMPE | supermonkey | 1 | 5 | 87 | 9x BlueGroup1 | 378 | 108 | 49 | 180 | 150 | 0 | 0 | 1,600 | 0 (1) | Farmer0/0 DartlingGun0/1 |
| DUEKMPE | supermonkey | 1 | 5 | 449 | 19x BlueGroup1, 1x RedGroup1 | 823 | 236 | 101 | 679 | 150 | 0 | 0 | 1,600 | 0 (2) | Farmer0/0 DartlingGun0/1 |
| DUEKVWU | cards | 0 | 5 | 8 | 14x BlueGroup1 | 588 | 168 | 55 | 547 | 130 | 0 | 0 | 2,450 | 600 (1) | Farm1/0 Farmer0/0 Chip0/0 Ace2/0 |
| DUEKWLF | sprinkler | 1 | 5 | 20 | 26x BlueGroup1 | 1,092 | 312 | 250 | 1152 | 150 | 0 | 0 | 1,600 | 250 (2) | Farmer0/0 DartlingGun0/1 Farm1/0 |
| DUEKWXS | sprinkler | 1 | 5 | 143 | 24x BlueGroup1 | 1,008 | 288 | 67 | 883 | 130 | 0 | 0 | 2,100 | 895 (4) | Farm2/0 Farmer0/0 Heli1/0 |
| DVVDMDM | temple | 0 | 5 | 33 | 5x PinkSpaced1, 1x BlueGroup1 | 252 | 87 | 37 | 220 | 36 | 0 | 0 | 750 | 850 (2) | Farm0/1 DartlingGun0/0 |
| DVVUOAF | yellow_brick | 1 | 5 | 253 | 24x BlueGroup1 | 1,008 | 288 | 99 | 822 | 150 | 0 | 0 | 1,600 | 0 (0) | DartlingGun0/1 Farmer0/0 |
| DVVWOUX | wattle_resorts | 1 | 5 | 35 | 24x BlueGroup1 | 1,008 | 288 | 102 | 986 | 119 | 0 | 0 | 2,050 | 250 (3) | Farmer0/0 Farm2/0 Ninja2/0 MortarTower0/1 |
| DUEMSTO | indoor_pools | 1 | 6 | 333 | 5x GreenGroup1, 2x BlackSpaced1 | 420 | 141 | 37 | 65 | 146 | 109 | 0 | 1,750 | 0 (0) | App0/0 App0/0 DartlingGun0/0 |
| DVVHKPT | offside | 1 | 6 | 42 | 57x GreenGroup1 | 3,420 | 855 | 386 | 1004 | 150 | 77 | 0 | 2,100 | 1,200 (1) | Farmer0/0 Farm2/0 Heli1/0 Farm0/0 |
| DUDOXOR | supermonkey | 0 | 6 | 114 | 5x BlackSpaced1 | 300 | 165 | 54 | 47 | 115 | 76 | 5 | 1,450 | 500 (2) | Farmer0/0 Farm2/0 Ace0/0 Chip0/0 Farm0/0 |
| DUDOVMX | park | 0 | 6 | 459 | 7x GreenGroup1 | 420 | 105 | 48 | 61 | 138 | 59 | 0 | 1,850 | 0 (1) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm0/0 |
| DUDOVMX | park | 0 | 6 | 821 | 7x GreenGroup1 | 420 | 105 | 46 | 61 | 130 | 54 | 8 | 1,850 | 0 (2) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm0/0 |
| DVVBXGX | cards | 0 | 6 | 390 | 16x GreenGroup1, 3x BlackSpaced1 | 1,140 | 339 | 108 | 461 | 149 | 54 | 0 | 1,600 | 775 (3) | DartlingGun0/1 Farm2/0 Farmer0/0 |
| DUDOVMX | park | 0 | 6 | 1179 | 6x GreenGroup1 | 360 | 90 | 37 | 29 | 114 | 38 | 24 | 1,850 | 0 (1) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm1/0 |
| DUEFYPH | industrial_zone | 0 | 6 | 11 | 10x GreenGroup1, 3x BlackSpaced1 | 780 | 249 | 82 | 296 | 150 | 38 | 0 | 3,250 | 1,025 (4) | DartlingGun0/1 Cobra1/0 Cobra1/0 |
| DUDOVMX | park | 0 | 6 | 98 | 5x BlueGroup1, 3x GreenGroup1 | 390 | 105 | 50 | 158 | 138 | 32 | 0 | 1,850 | 0 (2) | Farmer0/0 DartlingGun1/1 Farm2/0 |
| DUDOASB | yellow_brick | 0 | 6 | 168 | 7x GreenGroup1, 6x BlackSpaced1 | 780 | 303 | 52 | 379 | 119 | 30 | 0 | 2,825 | 200 (1) | Boom1/0 Cobra1/0 Chip0/0 Cobra1/0 |
| DUDOOBH | swan_lake | 0 | 6 | 435 | 3x BlackSpaced1 | 180 | 99 | 44 | 18 | 132 | 30 | 0 | 3,305 | 1,575 (4) | Bucc2/1 Cobra1/0 Cobra0/0 Cobra0/0 |
| DUDOSKS | moon_landing | 0 | 6 | 728 | 7x GreenGroup1 | 420 | 105 | 48 | 108 | 150 | 30 | 0 | 1,900 | 0 (2) | App2/0 Farm1/0 |
| DUDOSKS | moon_landing | 0 | 6 | 10 | 11x GreenGroup1, 2x BlackSpaced1, 1x BlueGroup1, 1x RedGroup1 | 847 | 251 | 101 | 519 | 150 | 27 | 0 | 1,900 | 0 (1) | App2/0 Farm1/0 |
| DUDLYPA | offside | 0 | 6 | 1032 | 7x GreenGroup1 | 420 | 105 | 48 | 59 | 150 | 25 | 0 | 2,390 | 0 (0) | Glue2/2 Glue2/1 |
| DUDOXOR | supermonkey | 1 | 6 | 53 | 4x BlackSpaced1 | 240 | 132 | 47 | 25 | 130 | 24 | 20 | 1,200 | 0 (0) | Farm2/0 Farmer0/0 Heli0/0 Farm1/0 |
| DUDOLAO | shapes | 0 | 6 | 16 | 3x BlackSpaced1, 2x PinkSpaced1 | 264 | 129 | 47 | 114 | 97 | 22 | 0 | 1,950 | 600 (1) | Farmer0/0 Farm2/0 Ace1/0 Chip0/0 Farm1/0 |
| DUEKMPE | supermonkey | 0 | 6 | 93 | 5x GreenGroup1, 5x BlackSpaced1, 3x PinkSpaced1, 2x BlueGroup1 | 810 | 309 | 129 | 643 | 141 | 22 | 0 | 1,720 | 1,470 (4) | Tack2/3 |
| DUDOLAO | shapes | 1 | 6 | 144 | 3x BlackSpaced1 | 180 | 99 | 39 | 11 | 134 | 20 | 0 | 1,200 | 0 (1) | Farm2/0 Farmer0/0 Heli0/0 Farm0/0 |
| DUEKHUC | farmyard | 1 | 6 | 321 | 5x BlackSpaced1 | 300 | 165 | 82 | 247 | 140 | 15 | 0 | 1,900 | 0 (2) | Farm2/0 Farmer0/0 App2/0 |
| DUEKKVK | shallow_river | 1 | 6 | 332 | 5x BlackSpaced1 | 300 | 165 | 58 | 415 | 77 | 15 | 0 | 1,450 | 600 (2) | Farm2/0 Ace0/0 Chip0/0 Farmer0/0 |
| DUEKBFO | temple | 1 | 6 | 151 | 24x GreenGroup1, 3x BlackSpaced1 | 1,620 | 459 | 152 | 730 | 82 | 12 | 9 | 1,970 | 950 (5) | Farmer0/0 Farm2/0 Dart0/3 Dart0/3 |
| DUAGFDM | battle_sands | 1 | 6 | 349 | 4x BlackSpaced1 | 240 | 132 | 69 | 253 | 48 | 9 | 0 | 1,900 | 950 (3) | Farm2/0 App2/0 Farmer0/0 |
| DUDOLAP | offside | 1 | 6 | 33 | 11x BlackSpaced1 | 660 | 363 | 64 | 872 | 150 | 9 | 0 | 4,620 | 400 (7) | Cobra1/0 Tack2/3 Cobra1/0 Cobra1/0 Cobra0/0 |
| DUDOHXT | yellow_brick | 0 | 6 | 11 | 38x GreenGroup1, 2x BlueGroup1, 2x BlackSpaced1 | 2,484 | 660 | 243 | 1506 | 102 | 8 | 1 | 2,100 | 0 (2) | Farm2/0 Heli1/0 Farm1/0 |
| DVVBDSR | concrete_alley | 1 | 6 | 329 | 13x GreenGroup1, 1x BlackSpaced1 | 840 | 228 | 96 | 390 | 141 | 8 | 3 | 2,950 | -425 (4) | Eng2/0 Cobra1/0 Cobra1/0 |
| DUDOEHT | ying_yang | 1 | 6 | 3 | 9x BlackSpaced1 | 540 | 297 | 57 | 583 | 148 | 6 | 0 | 3,100 | 1,050 (2) | Bucc1/1 Cobra1/0 Cobra1/0 |
| DUDOPAW | interchange | 0 | 6 | 29 | 4x BlackSpaced1, 3x GreenGroup1, 1x BlueGroup1 | 462 | 189 | 55 | 278 | 108 | 6 | 0 | 2,100 | 0 (1) | Farm1/0 Heli1/0 Farmer0/0 |
| DUEMLLS | bottomless_pit | 0 | 6 | 377 | 5x BlackSpaced1 | 300 | 165 | 66 | 299 | 111 | 6 | 2 | 1,600 | 0 (1) | Farmer0/0 DartlingGun0/1 Farm2/0 Farm1/0 |
| DVVUOAF | yellow_brick | 1 | 6 | 552 | 11x GreenGroup1, 3x BlackSpaced1 | 840 | 264 | 105 | 428 | 150 | 6 | 0 | 1,600 | 775 (5) | DartlingGun0/1 Farmer0/0 |
| DUDOBEA | offside | 0 | 6 | 14 | 12x GreenGroup1, 4x BlackSpaced1, 1x BlueGroup1 | 1,002 | 324 | 63 | 374 | 80 | 5 | 0 | 1,600 | 750 (2) | Farm2/0 DartlingGun0/1 |
| DUDOCEM | swamp | 0 | 6 | 770 | 10x GreenGroup1 | 600 | 150 | 56 | 197 | 55 | 5 | 0 | 1,850 | 0 (0) | Farmer0/0 Farm2/0 DartlingGun1/1 Farm1/0 Farmer0/0 |
| DUEKTMC | the_rift | 0 | 6 | 138 | 18x GreenGroup1, 3x PinkSpaced1, 1x RedGroup1, 1x BlueGroup1 | 1,273 | 335 | 135 | 769 | 60 | 5 | 0 | 1,375 | 1,200 (3) | Farm1/0 Boom2/0 Chip0/0 Farmer0/0 |
| DVVUOAF | yellow_brick | 1 | 6 | 19 | 10x GreenGroup1, 1x BlueGroup1 | 642 | 162 | 113 | 351 | 150 | 5 | 0 | 1,600 | 775 (4) | DartlingGun0/1 Farmer0/0 |
| DUDOCEM | swamp | 0 | 6 | 92 | 5x BlackSpaced1 | 300 | 165 | 59 | 122 | 55 | 4 | 0 | 1,600 | 250 (1) | Farmer0/0 Farm2/0 DartlingGun0/1 Farm1/0 Farmer0/0 |
| DUEKHHY | hydro_dam | 1 | 6 | 3 | 3x BlackSpaced1, 2x GreenGroup1, 1x BlueGroup1 | 342 | 141 | 37 | 232 | 150 | 3 | 0 | 4,375 | 0 (0) | Cobra1/0 Bucc1/1 Cobra1/0 Bucc0/0 Cobra1/0 |
| DUEMSTO | indoor_pools | 0 | 6 | 114 | 14x GreenGroup1 | 840 | 210 | 101 | 357 | 147 | 3 | 0 | 4,075 | 0 (0) | DartlingGun0/1 Cobra1/0 Cobra1/0 Boom2/1 |
| DUEMSTO | indoor_pools | 0 | 6 | 670 | 7x GreenGroup1 | 420 | 105 | 50 | 70 | 147 | 3 | 0 | 4,075 | 1,550 (2) | DartlingGun0/1 Cobra1/0 Cobra1/0 Boom2/1 |
| DUEFRCA | indoor_pools | 1 | 6 | 338 | 8x GreenGroup1 | 480 | 120 | 48 | 92 | 85 | 2 | 0 | 2,375 | 1,600 (3) | DartlingGun0/1 Farmer0/0 Farm1/0 Boom2/0 |
| DUEFRCA | indoor_pools | 1 | 6 | 695 | 9x GreenGroup1 | 540 | 135 | 51 | 125 | 85 | 2 | 0 | 2,375 | 1,600 (3) | DartlingGun0/1 Farmer0/0 Farm1/0 Boom2/0 |
| DUEKHHY | hydro_dam | 0 | 6 | 139 | 21x GreenGroup1, 6x BlackSpaced1 | 1,620 | 513 | 128 | 760 | 150 | 2 | 0 | 2,050 | 1,450 (3) | Bucc1/1 Chip0/0 |
| DUDOEVY | the_rift | 0 | 6 | 18 | 22x GreenGroup1, 2x PinkSpaced1, 1x RedGroup1, 1x BlueGroup1 | 1,471 | 380 | 138 | 724 | 146 | 1 | 0 | 1,600 | 0 (0) | Farmer0/0 DartlingGun0/1 Farm1/0 |
| DVVDMDM | temple | 0 | 6 | 8 | 6x GreenGroup1, 4x BlackSpaced1, 2x BlueGroup1 | 684 | 246 | 81 | 314 | 36 | 1 | 0 | 1,600 | 0 (2) | Farm1/1 DartlingGun0/1 |
| DUAFLPX | frozen_river | 1 | 6 | 51 | 6x BlackSpaced1 | 360 | 198 | 49 | 374 | 81 | 0 | 0 | 1,900 | 500 (1) | Farm1/0 App2/0 Farmer0/0 |
| DUDDXBF | water_hazard | 0 | 6 | 5 | 21x GreenGroup1, 1x BlueGroup1 | 1,302 | 327 | 100 | 523 | 150 | 0 | 0 | 4,825 | 825 (2) | Heli2/0 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUDDXBF | water_hazard | 0 | 6 | 911 | 12x GreenGroup1 | 720 | 180 | 73 | 253 | 150 | 0 | 0 | 5,250 | 1,225 (3) | Heli2/0 Cobra1/0 Cobra1/0 Cobra1/0 Cobra0/0 |
| DUDLYPA | offside | 1 | 6 | 49 | 38x GreenGroup1 | 2,280 | 570 | 122 | 1071 | 125 | 0 | 0 | 3,200 | 0 (1) | Farmer0/0 Farm2/0 DartlingGun0/1 Farm1/0 DartlingGun0/1 |
| DUDOABA | sprinkler | 0 | 6 | 601 | 10x GreenGroup1 | 600 | 150 | 100 | 222 | 148 | 0 | 0 | 4,725 | 0 (0) | DartlingGun0/1 Cobra2/0 Cobra1/0 Cobra1/0 |
| DUDOABA | sprinkler | 1 | 6 | 3 | 10x GreenGroup1 | 600 | 150 | 60 | 147 | 119 | 0 | 0 | 1,750 | 750 (2) | Eng2/1 |
| DUDOABA | sprinkler | 1 | 6 | 360 | 7x GreenGroup1 | 420 | 105 | 51 | 62 | 119 | 0 | 0 | 1,950 | 550 (1) | Eng2/2 |
| DUDOABA | sprinkler | 1 | 6 | 716 | 7x GreenGroup1 | 420 | 105 | 99 | 61 | 119 | 0 | 0 | 2,500 | 0 (0) | Eng2/3 |
| DUDOABA | sprinkler | 1 | 6 | 1075 | 6x GreenGroup1 | 360 | 90 | 82 | 38 | 119 | 0 | 0 | 2,500 | 0 (0) | Eng2/3 |
| DUDOASB | yellow_brick | 1 | 6 | 328 | 4x BlackSpaced1 | 240 | 132 | 42 | 38 | 100 | 0 | 2 | 2,100 | 0 (0) | Heli1/0 Farmer0/0 Farm1/0 |
| DUDOBKE | sprinkler | 1 | 6 | 252 | 24x GreenGroup1, 1x RedGroup1, 1x BlueGroup1 | 1,507 | 380 | 156 | 720 | 150 | 0 | 0 | 1,600 | 0 (1) | Farmer0/0 DartlingGun0/1 Farm1/0 |
| DUDOEHT | ying_yang | 0 | 6 | 848 | 4x GreenGroup1, 2x BlackSpaced1 | 360 | 126 | 39 | 148 | 148 | 0 | 0 | 2,450 | 2,375 (5) | DartlingGun0/1 Cobra0/0 Cobra0/0 |
| DUDOFVR | baggage_claim | 1 | 6 | 3 | 10x GreenGroup1, 3x BlueGroup1, 1x BlackSpaced1 | 786 | 219 | 72 | 437 | 149 | 0 | 0 | 2,320 | 960 (2) | Tack2/3 Chip0/0 |
| DUDOFVR | baggage_claim | 1 | 6 | 737 | 11x GreenGroup1 | 660 | 165 | 63 | 182 | 149 | 0 | 0 | 2,920 | 360 (1) | Tack2/3 Chip0/0 Chip0/0 |
| DUDOKEW | snowy_castle | 0 | 6 | 39 | 15x GreenGroup1 | 900 | 225 | 101 | 313 | 150 | 0 | 0 | 2,375 | 0 (0) | Farmer0/0 Farmer0/0 Farmer0/0 Boom2/3 Farm2/0 |
| DUDOKEW | snowy_castle | 1 | 6 | 15 | 5x BlackSpaced1, 1x PinkSpaced1 | 342 | 180 | 91 | 228 | 150 | 0 | 0 | 1,950 | 775 (3) | Ninja3/1 |
| DUDOLAP | offside | 0 | 6 | 350 | 4x BlackSpaced1 | 240 | 132 | 42 | 32 | 149 | 0 | 0 | 4,900 | 825 (2) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUDOOTD | shallow_river | 0 | 6 | 34 | 26x GreenGroup1, 1x BlueGroup1 | 1,602 | 402 | 195 | 861 | 150 | 0 | 0 | 2,725 | 1,425 (3) | Bucc1/1 Cobra1/0 Bucc0/0 |
| DUDOOTD | shallow_river | 1 | 6 | 830 | 6x BlackSpaced1 | 360 | 198 | 41 | 150 | 119 | 0 | 0 | 1,600 | 775 (3) | DartlingGun0/1 |
| DUDOOYY | the_rift | 1 | 6 | 61 | 53x GreenGroup1 | 3,180 | 795 | 278 | 920 | 92 | 0 | 0 | 1,600 | 0 (2) | Farmer0/0 Farm2/0 DartlingGun0/1 |
| DUDOPGU | water_hazard | 1 | 6 | 47 | 39x GreenGroup1 | 2,340 | 585 | 64 | 1104 | 94 | 0 | 0 | 2,500 | 1,450 (3) | Bucc1/1 Farm2/0 Farmer0/0 Bucc0/1 |
| DUDORAC | interchange | 0 | 6 | 18 | 4x GreenGroup1, 2x BlueGroup1, 2x BlackSpaced1 | 444 | 150 | 44 | 305 | 150 | 0 | 0 | 3,425 | 400 (1) | DartlingGun0/1 Boom1/0 Cobra1/0 Cobra0/0 |
| DUDOSGL | temple | 1 | 6 | 7 | 13x GreenGroup1 | 780 | 195 | 101 | 235 | 102 | 0 | 0 | 1,200 | 0 (2) | Heli0/0 Farm1/0 Farmer0/0 |
| DUDOTXX | wattle_resorts | 1 | 6 | 12 | 44x GreenGroup1, 1x BlueGroup1 | 2,682 | 672 | 199 | 1266 | 150 | 0 | 0 | 1,900 | 1,000 (3) | Bucc1/1 Farmer0/0 Farm2/0 Bucc0/0 Farm0/0 |
| DUDOVLS | temple | 0 | 6 | 138 | 5x BlackSpaced1 | 300 | 165 | 43 | 49 | 109 | 0 | 0 | 1,750 | 750 (2) | Farmer0/0 Farm2/0 Eng2/1 Farm1/0 |
| DUDOVLS | temple | 0 | 6 | 820 | 3x BlackSpaced1 | 180 | 99 | 35 | 24 | 109 | 0 | 0 | 2,500 | 0 (1) | Farmer0/0 Farm2/0 Eng2/3 Farm1/0 |
| DUDOVLS | temple | 1 | 6 | 49 | 29x GreenGroup1 | 1,740 | 435 | 106 | 704 | 126 | 0 | 0 | 1,970 | 0 (4) | Farm2/0 Dart0/3 Farmer0/0 Dart0/3 |
| DUDOYHT | the_rift | 0 | 6 | 5 | 10x GreenGroup1, 5x BlackSpaced1 | 900 | 315 | 102 | 287 | 146 | 0 | 0 | 2,100 | 1,120 (5) | Heli1/0 |
| DUEFLUO | riverside | 0 | 6 | 55 | 5x BlackSpaced1, 1x BlueGroup1 | 342 | 177 | 36 | 351 | 147 | 0 | 0 | 1,900 | 0 (0) | Bucc1/1 Bucc0/0 |
| DUEFLUO | riverside | 1 | 6 | 8 | 13x BlueGroup1, 7x GreenGroup1, 6x BlackSpaced1 | 1,326 | 459 | 221 | 1071 | 150 | 0 | 0 | 2,100 | 400 (1) | Bucc0/1 Bucc0/1 |
| DUEFPKC | shallow_river | 0 | 6 | 10 | 5x BlackSpaced1 | 300 | 165 | 42 | 42 | 109 | 0 | 0 | 1,450 | 1,050 (2) | Farmer0/0 Bucc1/1 Farm2/0 |
| DUEFPWG | supermonkey | 1 | 6 | 985 | 7x GreenGroup1 | 420 | 105 | 52 | 61 | 89 | 0 | 0 | 2,050 | 500 (2) | Farmer0/0 Farm2/0 Ace0/0 Chip0/0 Farm1/0 Chip0/0 |
| DUEFRCU | snowy_castle | 0 | 6 | 500 | 8x BlackSpaced1 | 480 | 264 | 50 | 440 | 142 | 0 | 0 | 2,250 | 0 (0) | Sub0/2 Sub0/0 |
| DUEFRCU | snowy_castle | 1 | 6 | 23 | 29x GreenGroup1, 2x BlueGroup1, 2x BlackSpaced1 | 1,944 | 525 | 162 | 1234 | 150 | 0 | 0 | 2,725 | 600 (1) | Bucc1/1 Cobra1/0 Bucc0/0 |
| DUEKAPK | snowy_castle | 0 | 6 | 18 | 12x GreenGroup1, 2x BlueGroup1 | 804 | 204 | 185 | 337 | 150 | 0 | 0 | 4,750 | 2,025 (6) | Bucc1/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUEKAPK | snowy_castle | 0 | 6 | 653 | 7x GreenGroup1, 1x RedGroup1 | 445 | 113 | 96 | 157 | 150 | 0 | 0 | 5,525 | 1,650 (4) | Bucc1/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Boom2/0 |
| DUEKDHC | offside | 1 | 6 | 34 | 20x GreenGroup1, 1x PinkSpaced1 | 1,242 | 315 | 143 | 711 | 138 | 0 | 0 | 1,970 | 985 (4) | Farmer0/0 Dart0/3 Farm2/0 Dart0/3 |
| DUEKDTO | riverside | 0 | 6 | 1 | 31x GreenGroup1, 1x BlueGroup1 | 1,902 | 477 | 154 | 965 | 81 | 0 | 0 | 3,200 | 0 (1) | Farmer0/0 Farm1/0 DartlingGun0/1 DartlingGun0/1 |
| DUEKFFT | interchange | 0 | 6 | 414 | 15x GreenGroup1, 1x BlueGroup1 | 942 | 237 | 68 | 333 | 150 | 0 | 0 | 1,300 | 1,200 (3) | Eng2/0 |
| DUEKFFT | interchange | 1 | 6 | 26 | 14x GreenGroup1, 1x BlueGroup1 | 882 | 222 | 53 | 577 | 118 | 0 | 0 | 2,150 | 0 (0) | Farmer0/0 Farm2/0 App2/1 |
| DUEKFFT | interchange | 1 | 6 | 799 | 8x GreenGroup1 | 480 | 120 | 50 | 96 | 118 | 0 | 0 | 2,150 | 0 (2) | Farmer0/0 Farm2/0 App2/1 |
| DUEKGAM | offside | 0 | 6 | 35 | 15x GreenGroup1, 1x BlueGroup1 | 942 | 237 | 108 | 502 | 87 | 0 | 0 | 2,095 | 0 (0) | Farmer0/0 Farm2/0 Chip0/0 Glue2/2 |
| DUEKGAM | offside | 1 | 6 | 142 | 30x GreenGroup1, 1x BlueGroup1 | 1,842 | 462 | 166 | 881 | 150 | 0 | 0 | 1,600 | 775 (6) | DartlingGun0/1 Farm2/0 Farmer0/0 |
| DUEKGRF | temple | 0 | 6 | 164 | 35x GreenGroup1, 1x RedGroup1 | 2,125 | 533 | 122 | 940 | 148 | 0 | 0 | 2,100 | 1,495 (5) | Heli1/0 Farmer0/0 Farm2/0 |
| DUEKKBG | volcano | 0 | 6 | 24 | 4x BlackSpaced1 | 240 | 132 | 42 | 200 | 150 | 0 | 0 | 1,900 | 0 (1) | Bucc1/1 Farm1/0 Farmer0/0 Bucc0/0 |
| DUEKUCB | snowy_castle | 0 | 6 | 14 | 4x BlackSpaced1 | 240 | 132 | 42 | 26 | 150 | 0 | 0 | 1,450 | 450 (2) | Bucc1/1 Farmer0/0 Farm2/0 Farm1/0 Farmer0/0 |
| DUEKUTG | snowfall | 1 | 6 | 28 | 29x GreenGroup1 | 1,740 | 435 | 153 | 765 | 147 | 0 | 0 | 1,600 | 750 (3) | DartlingGun0/1 Farm2/0 Farmer0/0 |
| DUEKVLF | pinball_wizard | 1 | 6 | 40 | 19x GreenGroup1, 4x PinkSpaced1 | 1,308 | 345 | 112 | 816 | 150 | 0 | 0 | 1,600 | 250 (2) | DartlingGun0/1 Farmer0/0 Farm2/0 Farmer0/0 |
| DUEKVWU | cards | 0 | 6 | 410 | 28x GreenGroup1 | 1,680 | 420 | 147 | 675 | 130 | 0 | 0 | 2,450 | 600 (1) | Farm2/0 Farmer0/0 Chip0/0 Ace2/0 |
| DUEKWLF | sprinkler | 1 | 6 | 7 | 20x GreenGroup1, 2x PinkSpaced1, 2x BlackSpaced1 | 1,404 | 396 | 216 | 1073 | 150 | 0 | 0 | 1,850 | 0 (2) | Farmer0/0 DartlingGun1/1 Farm2/0 |
| DUEKWXS | sprinkler | 0 | 6 | 470 | 5x BlackSpaced1 | 300 | 165 | 47 | 59 | 150 | 0 | 0 | 1,300 | 650 (2) | Eng2/0 |
| DUEKWXS | sprinkler | 1 | 6 | 10 | 33x GreenGroup1, 1x BlueGroup1, 1x BlackSpaced1, 1x RedGroup1 | 2,107 | 548 | 158 | 1233 | 130 | 0 | 0 | 2,995 | 600 (1) | Farm2/0 Farmer0/0 Heli1/0 Glue2/1 |
| DUEMSTO | indoor_pools | 0 | 6 | 931 | 6x GreenGroup1, 1x BlackSpaced1 | 420 | 123 | 48 | 223 | 144 | 0 | 3 | 4,075 | 1,550 (2) | DartlingGun0/1 Cobra1/0 Cobra1/0 Boom2/1 |
| DVVBDSR | concrete_alley | 0 | 6 | 26 | 5x BlackSpaced1, 4x GreenGroup1 | 540 | 225 | 64 | 213 | 145 | 0 | 0 | 5,000 | 0 (0) | Cobra2/0 Cobra2/0 MortarTower0/0 Ninja2/1 |
| DVVBELU | mountain_pass | 0 | 6 | 153 | 6x GreenGroup1, 2x BlueGroup1, 2x PinkSpaced1, 1x RedGroup1 | 553 | 152 | 89 | 251 | 111 | 0 | 0 | 1,750 | 750 (3) | Eng2/1 Farm1/0 |
| DVVWOUX | wattle_resorts | 1 | 6 | 17 | 39x GreenGroup1, 4x BlackSpaced1, 1x BlueGroup1 | 2,622 | 729 | 247 | 1505 | 119 | 0 | 16 | 2,300 | 1,300 (2) | Farmer0/0 Farm2/0 Ninja2/1 MortarTower0/1 Farm1/0 |
| DVVHKPT | offside | 1 | 7 | 18 | 11x GreenGroup1 | 660 | 165 | 64 | 303 | 116 | 116 | 5 | 3,300 | 900 (1) | Farmer0/0 Farm2/0 Heli1/0 Heli0/0 |
| DUDOEHT | ying_yang | 0 | 7 | 1196 | 7x GreenGroup1 | 420 | 105 | 47 | 75 | 147 | 91 | 1 | 4,825 | 450 (3) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 DartlingGun0/0 |
| DUDOEVY | the_rift | 0 | 7 | 340 | 20x GreenGroup1, 2x PinkSpaced1 | 1,284 | 330 | 77 | 517 | 145 | 64 | 4 | 1,600 | 750 (1) | Farmer0/0 DartlingGun0/1 Farm2/0 |
| DUDOPYX | mountain_pass | 1 | 7 | 164 | 4x BlackSpaced1 | 240 | 132 | 42 | 30 | 118 | 62 | 0 | 1,975 | 1,500 (3) | Farmer0/0 Boom2/0 Chip0/0 Farm2/0 Chip0/0 |
| DUDOSRH | zen_garden | 1 | 7 | 182 | 16x GreenGroup1, 3x BlackSpaced1 | 1,140 | 339 | 64 | 411 | 123 | 53 | 2 | 2,600 | 775 (3) | DartlingGun1/1 Farmer0/0 Farm2/0 DartlingGun0/0 |
| DUEKMPE | supermonkey | 1 | 7 | 406 | 26x GreenGroup1, 3x PinkSpaced1, 1x RedGroup1, 1x BlueGroup1 | 1,753 | 455 | 145 | 932 | 150 | 45 | 34 | 1,600 | 1,600 (3) | Farmer0/0 DartlingGun0/1 Farm1/0 |
| DUDOYHT | the_rift | 1 | 7 | 636 | 22x GreenGroup1, 5x BlackSpaced1 | 1,620 | 495 | 125 | 679 | 150 | 38 | 0 | 4,900 | 750 (1) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUDOXAK | pinball_wizard | 0 | 7 | 871 | 6x BlackSpaced1 | 360 | 198 | 59 | 301 | 129 | 35 | 0 | 1,850 | 400 (2) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm1/0 |
| DUDOFVR | baggage_claim | 0 | 7 | 809 | 8x GreenGroup1, 1x BlueGroup1 | 522 | 132 | 50 | 232 | 140 | 33 | 0 | 4,275 | -125 (3) | Eng2/0 Cobra1/0 Cobra0/0 Cobra1/0 Eng0/1 |
| DUAATBU | frozen_river | 1 | 7 | 625 | 5x BlackSpaced1 | 300 | 165 | 49 | 489 | 88 | 28 | 0 | 2,390 | 0 (1) | Farm2/0 Glue2/2 Glue2/1 Farmer0/0 Farm1/0 |
| DUDLYPA | offside | 0 | 7 | 19 | 7x GreenGroup1 | 420 | 105 | 41 | 140 | 150 | 26 | 0 | 2,390 | 0 (0) | Glue2/2 Glue2/1 |
| DUEKWLF | sprinkler | 1 | 7 | 763 | 28x GreenGroup1, 1x BlueGroup1, 1x PinkSpaced1 | 1,764 | 447 | 150 | 905 | 150 | 23 | 0 | 2,600 | 850 (1) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm1/0 DartlingGun0/0 |
| DUDOEHT | ying_yang | 0 | 7 | 148 | 26x GreenGroup1 | 1,560 | 390 | 137 | 749 | 148 | 22 | 11 | 4,075 | 750 (1) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUDOSKS | moon_landing | 0 | 7 | 163 | 24x GreenGroup1, 1x RedGroup1, 1x PinkSpaced1 | 1,507 | 383 | 155 | 770 | 135 | 20 | 15 | 1,900 | 0 (2) | App2/0 Farm2/0 |
| DUDOFVR | baggage_claim | 0 | 7 | 14 | 17x GreenGroup1, 1x RedGroup1 | 1,045 | 263 | 185 | 521 | 140 | 18 | 15 | 3,375 | 900 (2) | Eng2/0 Cobra1/0 Cobra0/0 Cobra1/0 |
| DVVDMDM | temple | 0 | 7 | 438 | 28x GreenGroup1, 3x BlackSpaced1 | 1,860 | 519 | 150 | 826 | 35 | 18 | 0 | 1,600 | 1,495 (5) | Farm2/1 DartlingGun0/1 Farmer0/0 |
| DUDOASB | yellow_brick | 1 | 7 | 27 | 15x GreenGroup1, 3x PinkSpaced1, 1x BlackSpaced1 | 1,086 | 303 | 82 | 711 | 100 | 17 | 0 | 2,100 | 775 (4) | Heli1/0 Farmer0/0 Farm1/0 |
| DVVSOSF | offside | 0 | 7 | 17 | 12x GreenGroup1, 3x BlackSpaced1 | 900 | 279 | 139 | 552 | 149 | 17 | 0 | 1,450 | 1,000 (2) | Ace0/0 Farm2/0 Chip0/0 Farmer0/0 Farm2/0 |
| DUEKBFO | temple | 0 | 7 | 308 | 17x GreenGroup1, 2x RedGroup1, 2x BlueGroup1, 2x PinkSpaced1 | 1,238 | 325 | 133 | 691 | 78 | 16 | 6 | 1,970 | 950 (6) | Farm2/0 Dart0/3 Dart0/3 Farmer0/0 |
| DUDOVMX | park | 0 | 7 | 1032 | 8x GreenGroup1 | 480 | 120 | 45 | 85 | 76 | 11 | 34 | 1,850 | 1,000 (1) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm2/0 |
| DUDOVMX | park | 0 | 7 | 1392 | 9x GreenGroup1 | 540 | 135 | 47 | 114 | 76 | 11 | 34 | 1,850 | 1,000 (1) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm2/0 |
| DUDODGR | the_rift | 1 | 7 | 1048 | 5x BlackSpaced1 | 300 | 165 | 66 | 44 | 58 | 9 | 0 | 3,050 | 0 (1) | Farmer0/0 Ace2/0 Farm1/0 Chip0/0 Chip0/0 |
| DUDOLAO | shapes | 0 | 7 | 196 | 12x GreenGroup1, 5x BlackSpaced1 | 1,020 | 345 | 68 | 567 | 75 | 9 | 2 | 2,550 | 1,100 (3) | Farmer0/0 Farm2/0 Ace1/0 Chip0/0 Farm1/0 Chip0/0 |
| DUDOVMX | park | 0 | 7 | 311 | 8x GreenGroup1 | 480 | 120 | 48 | 88 | 85 | 9 | 25 | 1,850 | 1,000 (2) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm1/0 |
| DVVWOUX | wattle_resorts | 1 | 7 | 243 | 13x GreenGroup1 | 780 | 195 | 96 | 304 | 103 | 7 | 0 | 3,600 | 850 (4) | Farmer0/0 Farm2/0 Ninja2/1 MortarTower0/3 Farm2/0 |
| DUDOBHC | shapes | 0 | 7 | 226 | 34x GreenGroup1, 2x PinkSpaced1 | 2,124 | 540 | 176 | 1137 | 150 | 6 | 1 | 950 | 1,700 (4) | Eng1/0 Farmer0/0 Farm2/0 |
| DUEKFFT | interchange | 1 | 7 | 108 | 7x GreenGroup1, 1x BlackSpaced1 | 480 | 138 | 49 | 124 | 118 | 6 | 0 | 2,150 | 0 (2) | Farmer0/0 Farm2/0 App2/1 |
| DUEKFFT | interchange | 1 | 7 | 424 | 18x GreenGroup1, 2x RedGroup1 | 1,130 | 286 | 102 | 578 | 118 | 6 | 0 | 2,150 | 0 (1) | Farmer0/0 Farm2/0 App2/1 Farm0/0 |
| DUDODGR | the_rift | 1 | 7 | 94 | 3x BlackSpaced1 | 180 | 99 | 35 | 16 | 58 | 5 | 4 | 2,050 | 1,000 (2) | Farmer0/0 Ace0/0 Farm1/0 Chip0/0 Chip0/0 |
| DUDOHXT | yellow_brick | 0 | 7 | 6 | 18x GreenGroup1 | 1,080 | 270 | 90 | 493 | 94 | 5 | 0 | 2,100 | 1,750 (2) | Farm2/0 Heli1/0 Farm2/0 Farmer0/0 |
| DUDOLAO | shapes | 1 | 7 | 416 | 3x BlackSpaced1 | 180 | 99 | 38 | 20 | 114 | 5 | 0 | 1,200 | 0 (1) | Farm2/0 Farmer0/0 Heli0/0 Farm1/0 |
| DUEKVLF | pinball_wizard | 1 | 7 | 517 | 12x GreenGroup1, 6x BlackSpaced1 | 1,080 | 378 | 100 | 858 | 150 | 5 | 7 | 1,850 | 1,000 (2) | DartlingGun1/1 Farmer0/0 Farm2/0 Farmer0/0 Farm1/0 |
| DUDOEVY | the_rift | 1 | 7 | 324 | 5x BlackSpaced1 | 300 | 165 | 45 | 386 | 69 | 4 | 7 | 1,600 | 0 (2) | DartlingGun0/1 Farmer0/0 Farm2/0 |
| DUEKWLF | sprinkler | 1 | 7 | 8 | 15x GreenGroup1, 2x BlueGroup1, 2x BlackSpaced1 | 1,104 | 315 | 196 | 568 | 150 | 4 | 19 | 1,850 | 1,600 (2) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm1/0 |
| DUDOCEM | swamp | 0 | 7 | 3 | 11x GreenGroup1, 5x PinkSpaced1, 2x BlackSpaced1 | 990 | 306 | 107 | 673 | 53 | 3 | 0 | 1,850 | 0 (1) | Farmer0/0 Farm2/0 DartlingGun1/1 Farm1/0 Farmer0/0 |
| DUDOLAO | shapes | 1 | 7 | 1507 | 11x GreenGroup1, 4x BlackSpaced1 | 900 | 297 | 90 | 301 | 109 | 3 | 5 | 1,200 | 0 (0) | Farm2/0 Farmer0/0 Heli0/0 Farm2/0 |
| DUDOSGL | temple | 1 | 7 | 217 | 11x GreenGroup1, 2x PinkSpaced1 | 744 | 195 | 64 | 240 | 102 | 3 | 0 | 1,200 | 0 (1) | Heli0/0 Farm2/0 Farmer0/0 Farm0/0 |
| DUEKFFT | interchange | 1 | 7 | 1186 | 9x GreenGroup1, 1x BlueGroup1 | 582 | 147 | 49 | 160 | 113 | 3 | 5 | 2,150 | 0 (0) | Farmer0/0 Farm2/0 App2/1 Farm1/0 |
| DUEKSMO | bottomless_pit | 1 | 7 | 307 | 5x BlackSpaced1, 1x PinkSpaced1 | 342 | 180 | 62 | 160 | 68 | 3 | 0 | 1,600 | 0 (2) | Farm2/0 DartlingGun0/1 Farm1/0 Farmer0/0 |
| DUEKFFT | interchange | 1 | 7 | 1547 | 7x GreenGroup1 | 420 | 105 | 34 | 60 | 112 | 2 | 6 | 2,150 | 0 (0) | Farmer0/0 Farm2/0 App2/1 Farm1/0 |
| DUDDXBF | water_hazard | 0 | 7 | 6 | 13x GreenGroup1, 3x BlackSpaced1 | 960 | 294 | 102 | 440 | 150 | 0 | 6 | 6,075 | 400 (1) | Heli2/0 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Cobra0/0 |
| DUDLYPA | offside | 1 | 7 | 12 | 39x GreenGroup1, 5x BlackSpaced1 | 2,640 | 750 | 196 | 1256 | 125 | 0 | 0 | 3,200 | 0 (2) | Farmer0/0 Farm2/0 DartlingGun0/1 Farm2/0 DartlingGun0/1 |
| DUDOABA | sprinkler | 0 | 7 | 14 | 6x GreenGroup1 | 360 | 90 | 44 | 30 | 148 | 0 | 0 | 4,725 | 0 (0) | DartlingGun0/1 Cobra2/0 Cobra1/0 Cobra1/0 |
| DUDOABA | sprinkler | 0 | 7 | 568 | 18x GreenGroup1, 1x RedGroup1 | 1,105 | 278 | 114 | 508 | 148 | 0 | 0 | 4,725 | 0 (0) | DartlingGun0/1 Cobra2/0 Cobra1/0 Cobra1/0 |
| DUDOABA | sprinkler | 1 | 7 | 21 | 5x GreenGroup1 | 300 | 75 | 39 | 114 | 119 | 0 | 0 | 2,500 | 0 (0) | Eng2/3 |
| DUDOABA | sprinkler | 1 | 7 | 327 | 7x GreenGroup1 | 420 | 105 | 45 | 64 | 119 | 0 | 0 | 2,500 | 450 (1) | Eng2/3 |
| DUDOABA | sprinkler | 1 | 7 | 684 | 8x GreenGroup1 | 480 | 120 | 47 | 89 | 119 | 0 | 0 | 2,500 | 450 (1) | Eng2/3 |
| DUDOABA | sprinkler | 1 | 7 | 1043 | 7x BlackSpaced1 | 420 | 231 | 40 | 288 | 119 | 0 | 0 | 2,500 | 450 (1) | Eng2/3 |
| DUDOBVS | wattle_resorts | 0 | 7 | 410 | 5x BlackSpaced1 | 300 | 165 | 34 | 46 | 150 | 0 | 0 | 1,300 | 900 (3) | Eng2/0 Farmer0/0 Farm2/0 Farm1/0 |
| DUDOKEW | snowy_castle | 0 | 7 | 180 | 11x GreenGroup1, 1x RedGroup1 | 685 | 173 | 101 | 284 | 150 | 0 | 0 | 2,375 | 0 (2) | Farmer0/0 Farmer0/0 Farmer0/0 Boom2/3 Farm2/0 |
| DUDOKEW | snowy_castle | 0 | 7 | 657 | 9x GreenGroup1 | 540 | 135 | 50 | 122 | 150 | 0 | 0 | 2,375 | 0 (2) | Farmer0/0 Farmer0/0 Farmer0/0 Boom2/3 Farm2/0 Farm0/0 |
| DUDOLAP | offside | 0 | 7 | 143 | 5x BlackSpaced1 | 300 | 165 | 34 | 40 | 149 | 0 | 0 | 4,900 | 2,250 (6) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUDOOTD | shallow_river | 1 | 7 | 87 | 9x BlackSpaced1 | 540 | 297 | 78 | 1159 | 119 | 0 | 0 | 1,600 | 775 (3) | DartlingGun0/1 |
| DUDOPGU | water_hazard | 1 | 7 | 38 | 54x GreenGroup1 | 3,240 | 810 | 98 | 1600 | 94 | 0 | 0 | 3,950 | 0 (3) | Bucc1/1 Farm2/0 Farmer0/0 Bucc1/1 Bucc0/1 |
| DUDOTXX | wattle_resorts | 0 | 7 | 208 | 3x BlackSpaced1 | 180 | 99 | 41 | 19 | 150 | 0 | 0 | 1,300 | 1,200 (3) | Eng2/0 |
| DUDOVMX | park | 0 | 7 | 673 | 9x GreenGroup1 | 540 | 135 | 51 | 114 | 76 | 0 | 34 | 1,850 | 1,000 (2) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm1/0 |
| DUDOXOR | supermonkey | 0 | 7 | 332 | 4x BlackSpaced1 | 240 | 132 | 43 | 33 | 35 | 0 | 0 | 1,950 | 1,100 (2) | Farmer0/0 Farm2/0 Ace1/0 Chip0/0 Farm1/0 |
| DUEFLSX | interchange | 1 | 7 | 179 | 2x BlackSpaced1, 1x PinkSpaced1 | 162 | 81 | 38 | 94 | 150 | 0 | 0 | 1,600 | 775 (3) | DartlingGun0/1 Farmer0/0 Farm2/0 |
| DUEFPKC | shallow_river | 1 | 7 | 1026 | 5x BlackSpaced1 | 300 | 165 | 41 | 31 | 67 | 0 | 0 | 2,850 | 0 (0) | Farmer0/0 DartlingGun2/1 Farm2/0 Farm1/0 |
| DUEFPWG | supermonkey | 1 | 7 | 41 | 20x GreenGroup1, 1x BlueGroup1 | 1,242 | 312 | 143 | 564 | 89 | 0 | 0 | 2,050 | 500 (2) | Farmer0/0 Farm2/0 Ace0/0 Chip0/0 Farm1/0 Chip0/0 |
| DUEFPWG | supermonkey | 1 | 7 | 1014 | 10x GreenGroup1 | 600 | 150 | 67 | 232 | 89 | 0 | 0 | 2,550 | 500 (4) | Farmer0/0 Farm2/0 Ace1/0 Chip0/0 Farm2/0 Chip0/0 |
| DUEFRCA | indoor_pools | 1 | 7 | 370 | 24x GreenGroup1 | 1,440 | 360 | 90 | 553 | 83 | 0 | 0 | 3,975 | 0 (1) | DartlingGun0/1 Farmer0/0 Farm1/0 Boom2/3 |
| DUEFRCU | snowy_castle | 0 | 7 | 37 | 47x GreenGroup1 | 2,820 | 705 | 183 | 1553 | 142 | 0 | 0 | 2,250 | 450 (1) | Sub0/2 Sub0/0 |
| DUEFRCU | snowy_castle | 1 | 7 | 2 | 17x GreenGroup1 | 1,020 | 255 | 104 | 478 | 150 | 0 | 0 | 3,325 | 0 (0) | Bucc1/1 Cobra1/0 Bucc0/1 |
| DUEKAPK | snowy_castle | 0 | 7 | 34 | 7x GreenGroup1, 1x BlueGroup1 | 462 | 117 | 98 | 156 | 150 | 0 | 0 | 6,350 | 1,650 (4) | Bucc1/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Boom2/0 Cobra1/0 |
| DUEKAPK | snowy_castle | 0 | 7 | 394 | 8x GreenGroup1 | 480 | 120 | 99 | 86 | 150 | 0 | 0 | 7,175 | 825 (2) | Bucc1/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Boom2/0 Cobra1/0 Cobra1/0 |
| DUEKAPK | snowy_castle | 0 | 7 | 752 | 8x GreenGroup1 | 480 | 120 | 96 | 89 | 150 | 0 | 0 | 7,175 | 825 (2) | Bucc1/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Boom2/0 Cobra1/0 Cobra1/0 |
| DUEKDHC | offside | 1 | 7 | 40 | 13x GreenGroup1, 2x BlackSpaced1 | 900 | 261 | 99 | 531 | 138 | 0 | 0 | 2,955 | 0 (2) | Farmer0/0 Dart0/3 Farm2/0 Dart0/3 Dart0/3 |
| DUEKDHC | offside | 1 | 7 | 758 | 14x GreenGroup1, 2x PinkSpaced1 | 924 | 240 | 96 | 522 | 138 | 0 | 0 | 2,955 | 200 (1) | Farmer0/0 Dart0/3 Farm2/0 Dart0/3 Dart0/3 Farm1/0 |
| DUEKDTO | riverside | 0 | 7 | 4 | 11x GreenGroup1, 1x BlackSpaced1 | 720 | 198 | 107 | 335 | 81 | 0 | 0 | 3,200 | 0 (2) | Farmer0/0 Farm2/0 DartlingGun0/1 DartlingGun0/1 |
| DUEKDTO | riverside | 0 | 7 | 534 | 8x GreenGroup1, 1x BlackSpaced1 | 540 | 153 | 50 | 218 | 81 | 0 | 0 | 3,200 | 1,250 (3) | Farmer0/0 Farm2/0 DartlingGun0/1 DartlingGun0/1 Farm0/0 |
| DUEKDTO | riverside | 0 | 7 | 1406 | 6x GreenGroup1 | 360 | 90 | 35 | 31 | 81 | 0 | 0 | 4,450 | 0 (2) | Farmer0/0 Farm2/0 DartlingGun0/1 DartlingGun2/1 Farm1/0 |
| DUEKGAM | offside | 0 | 7 | 697 | 26x GreenGroup1 | 1,560 | 390 | 112 | 611 | 87 | 0 | 0 | 2,095 | 1,495 (7) | Farmer0/0 Farm2/0 Chip0/0 Glue2/2 |
| DUEKGRF | temple | 0 | 7 | 175 | 39x GreenGroup1 | 2,340 | 585 | 152 | 986 | 148 | 0 | 0 | 4,070 | 1,020 (3) | Heli1/0 Farmer0/0 Farm2/0 Glue2/2 Glue1/0 |
| DUEKKVK | shallow_river | 1 | 7 | 892 | 5x BlackSpaced1 | 300 | 165 | 94 | 45 | 61 | 0 | 14 | 2,050 | 500 (1) | Farm2/0 Ace0/0 Chip0/0 Farmer0/0 Chip0/0 Farm1/0 |
| DUEKVWU | cards | 0 | 7 | 10 | 10x GreenGroup1 | 600 | 150 | 95 | 264 | 130 | 0 | 0 | 3,050 | 600 (1) | Farm2/0 Farmer0/0 Chip0/0 Ace2/0 Chip0/0 |
| DUEKVWU | cards | 0 | 7 | 499 | 10x GreenGroup1 | 600 | 150 | 51 | 147 | 130 | 0 | 0 | 3,050 | 600 (3) | Farm2/0 Farmer0/0 Chip0/0 Ace2/0 Chip0/0 |
| DUEKWXS | sprinkler | 0 | 7 | 1038 | 3x BlackSpaced1 | 180 | 99 | 35 | 30 | 135 | 0 | 15 | 2,500 | 900 (2) | Eng2/3 |
| DUEKWXS | sprinkler | 1 | 7 | 430 | 14x GreenGroup1, 1x BlackSpaced1 | 900 | 243 | 92 | 404 | 130 | 0 | 0 | 3,595 | 0 (2) | Farm2/0 Farmer0/0 Heli1/0 Glue2/2 |
| DUEKWXS | sprinkler | 1 | 7 | 1317 | 11x GreenGroup1, 1x BlueGroup1 | 702 | 177 | 98 | 274 | 130 | 0 | 0 | 3,595 | 0 (0) | Farm2/0 Farmer0/0 Heli1/0 Glue2/2 Farm1/0 |
| DVVBELU | mountain_pass | 0 | 7 | 982 | 5x BlackSpaced1 | 300 | 165 | 35 | 24 | 111 | 0 | 0 | 2,500 | 1,800 (5) | Eng2/3 Farm1/0 Farmer0/0 |
| DVVWOUX | wattle_resorts | 1 | 7 | 1284 | 16x GreenGroup1 | 960 | 240 | 56 | 377 | 96 | 0 | 7 | 4,450 | 400 (2) | Farmer0/0 Farm2/0 Ninja3/1 MortarTower1/3 Farm2/0 Farm0/0 |
| DUDOSRH | zen_garden | 0 | 8 | 349 | 52x YellowGroup1 | 3,900 | 1,040 | 284 | 786 | 146 | 136 | 0 | 6,500 | 750 (3) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Boom2/0 |
| DVVUOAF | yellow_brick | 0 | 8 | 50 | 21x YellowGroup1 | 1,575 | 420 | 77 | 358 | 133 | 133 | 0 | 2,100 | 500 (2) | Farmer0/0 Heli1/0 Farm2/0 |
| DVVUOAF | yellow_brick | 0 | 8 | 615 | 22x YellowGroup1 | 1,650 | 440 | 111 | 374 | 133 | 133 | 0 | 2,600 | 0 (0) | Farmer0/0 Heli2/1 Farm2/0 |
| DUDOBKE | sprinkler | 1 | 8 | 737 | 18x YellowGroup1 | 1,350 | 360 | 53 | 290 | 121 | 121 | 29 | 1,850 | 0 (0) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm1/0 |
| DUDOBKE | sprinkler | 1 | 8 | 1231 | 8x YellowGroup1 | 600 | 160 | 89 | 126 | 121 | 121 | 29 | 1,850 | 0 (0) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm1/0 |
| DUDOSKS | moon_landing | 0 | 8 | 123 | 29x YellowGroup1 | 2,175 | 580 | 139 | 596 | 115 | 86 | 0 | 1,900 | 500 (1) | App2/0 Farm2/0 Farm1/0 |
| DUDOYHT | the_rift | 1 | 8 | 1230 | 8x YellowGroup1 | 600 | 160 | 41 | 68 | 112 | 86 | 28 | 5,650 | 1,650 (3) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 DartlingGun0/0 |
| DUEKFRG | offside | 1 | 8 | 453 | 32x YellowGroup1 regrow | 7,776 | 640 | 400 | 439 | 83 | 83 | 0 | 3,250 | 3,350 (7) | Farm2/0 Farmer0/0 App2/0 Chip0/0 Farm2/0 Farm0/0 App0/1 |
| DUEKVLF | pinball_wizard | 1 | 8 | 88 | 26x YellowGroup1 | 1,950 | 520 | 104 | 491 | 136 | 83 | 2 | 2,850 | 1,850 (4) | DartlingGun2/1 Farmer0/0 Farm2/0 Farmer0/0 Farm2/0 |
| DUDOEHT | ying_yang | 0 | 8 | 9 | 26x YellowGroup1 | 1,950 | 520 | 303 | 476 | 115 | 81 | 0 | 4,825 | 450 (3) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 DartlingGun0/0 |
| DVVBDSR | concrete_alley | 1 | 8 | 54 | 21x YellowGroup1 | 1,575 | 420 | 100 | 381 | 119 | 81 | 3 | 3,600 | 975 (4) | Eng2/1 Eng3/0 |
| DUDOUGM | park | 0 | 8 | 8 | 43x YellowGroup1 | 3,225 | 860 | 141 | 922 | 150 | 79 | 11 | 2,600 | 0 (0) | DartlingGun0/1 DartlingGun1/0 Farm2/0 Farmer0/0 |
| DUDOSGL | temple | 1 | 8 | 1310 | 2x WhiteSpaced1 regrow | 583 | 88 | 57 | 7 | 99 | 77 | 0 | 2,100 | 0 (1) | Heli1/0 Farm2/0 Farmer0/0 Farm1/0 |
| DVVWOUX | wattle_resorts | 0 | 8 | 11 | 18x YellowGroup1 | 1,350 | 360 | 116 | 291 | 150 | 76 | 0 | 1,925 | 0 (0) | Spike1/0 Ice2/0 |
| DUDOOBH | swan_lake | 0 | 8 | 85 | 27x YellowGroup1, 1x WhiteSpaced1 regrow | 2,317 | 584 | 137 | 651 | 102 | 70 | 0 | 4,880 | 1,450 (3) | Bucc2/1 Cobra1/0 Cobra0/0 Cobra0/0 Cobra0/1 Cobra1/0 |
| DUDOBKE | sprinkler | 0 | 8 | 854 | 18x YellowGroup1 | 1,350 | 360 | 128 | 284 | 116 | 69 | 0 | 1,600 | 1,250 (2) | Farmer0/0 DartlingGun0/1 Farm2/0 |
| DUDOOBH | swan_lake | 1 | 8 | 1247 | 7x YellowGroup1 | 525 | 140 | 40 | 88 | 150 | 67 | 0 | 4,825 | 1,250 (2) | DartlingGun0/1 DartlingGun0/0 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUDODKT | battle_sands | 0 | 8 | 83 | 18x YellowGroup1 | 1,350 | 360 | 107 | 316 | 150 | 57 | 0 | 4,050 | 1,150 (4) | DartlingGun0/0 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUDOSGL | temple | 0 | 8 | 209 | 13x YellowGroup1 | 975 | 260 | 45 | 177 | 150 | 54 | 0 | 4,900 | 1,550 (6) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUDOTXX | wattle_resorts | 0 | 8 | 2 | 66x YellowGroup1 | 4,950 | 1,320 | 285 | 996 | 150 | 52 | 0 | 2,500 | 2,700 (6) | Eng2/3 |
| DUEFRCU | snowy_castle | 0 | 8 | 17 | 24x YellowGroup1, 2x GreenGroup1 | 1,920 | 510 | 152 | 617 | 142 | 52 | 0 | 3,700 | 0 (0) | Sub0/2 Sub0/2 |
| DUEKMPE | supermonkey | 1 | 8 | 590 | 35x YellowGroup1 | 2,625 | 700 | 130 | 667 | 71 | 51 | 0 | 3,200 | 250 (3) | Farmer0/0 DartlingGun0/1 Farm2/0 DartlingGun0/1 Farm0/0 |
| DUDOSGL | temple | 0 | 8 | 707 | 18x YellowGroup1 | 1,350 | 360 | 128 | 379 | 146 | 50 | 4 | 5,675 | 775 (3) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Boom2/0 |
| DUEKGRF | temple | 1 | 8 | 1 | 40x YellowGroup1, 1x GreenGroup1 | 3,060 | 815 | 200 | 918 | 150 | 50 | 0 | 2,175 | 200 (1) | Boom1/3 |
| DUEKAPK | snowy_castle | 1 | 8 | 2 | 22x YellowGroup1 | 1,650 | 440 | 143 | 381 | 150 | 48 | 0 | 1,850 | 850 (2) | Sub0/2 |
| DUEKVVV | water_hazard | 1 | 8 | 3 | 32x YellowGroup1, 11x GreenGroup1, 1x RedGroup1, 1x BlueGroup1 | 3,127 | 825 | 249 | 1220 | 150 | 37 | 0 | 2,350 | 2,100 (3) | DartlingGun0/1 Farmer0/0 Farm2/0 DartlingGun0/0 |
| DUDOSKS | moon_landing | 0 | 8 | 1004 | 9x YellowGroup1 | 675 | 180 | 50 | 98 | 63 | 34 | 52 | 2,400 | 200 (2) | App2/0 Farm2/0 Farm1/0 App0/0 |
| DVVBELU | mountain_pass | 0 | 8 | 1 | 28x YellowGroup1 | 2,100 | 560 | 108 | 607 | 111 | 33 | 0 | 2,500 | 1,800 (5) | Eng2/3 Farm1/0 Farmer0/0 Farm0/0 |
| DUEKHAP | industrial_zone | 1 | 8 | 229 | 4x YellowGroup1, 1x WhiteSpaced1 regrow | 592 | 124 | 39 | 119 | 146 | 32 | 0 | 2,650 | 450 (4) | App2/1 Farmer0/0 Farm2/0 App0/0 |
| DUDOOBH | swan_lake | 0 | 8 | 1046 | 9x YellowGroup1 | 675 | 180 | 49 | 90 | 54 | 29 | 48 | 6,330 | 0 (0) | Bucc2/1 Cobra1/0 Cobra0/0 Cobra0/0 Cobra0/1 Cobra1/0 MortarTower0/1 Bucc0/0 |
| DUAXCUA | interchange | 0 | 8 | 100 | 6x WhiteSpaced1 regrow | 1,750 | 264 | 118 | 553 | 84 | 28 | 0 | 2,400 | 1,400 (2) | Farmer0/0 Farmer0/0 App2/0 Farm2/0 App0/0 |
| DUDOPGU | water_hazard | 0 | 8 | 43 | 24x YellowGroup1, 1x BlueGroup1, 1x GreenGroup1 | 1,902 | 507 | 190 | 555 | 126 | 27 | 0 | 1,150 | 1,850 (3) | Sub1/1 |
| DUEKXXK | water_hazard | 1 | 8 | 72 | 18x YellowGroup1 | 1,350 | 360 | 117 | 332 | 112 | 27 | 0 | 1,975 | 720 (8) | Farmer0/0 Farm2/0 Heli0/0 Farm2/0 Glue2/0 Farm1/0 |
| DUEKTMC | the_rift | 1 | 8 | 33 | 30x YellowGroup1 | 2,250 | 600 | 135 | 565 | 111 | 26 | 0 | 1,850 | 2,495 (6) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm1/0 |
| DUDOBKE | sprinkler | 1 | 8 | 47 | 11x YellowGroup1 | 825 | 220 | 39 | 145 | 146 | 25 | 25 | 1,850 | 0 (2) | Farmer0/0 DartlingGun1/1 Farm2/0 |
| DUEKFFT | interchange | 0 | 8 | 30 | 37x YellowGroup1, 6x GreenGroup1, 1x BlueGroup1 | 3,177 | 842 | 176 | 1082 | 150 | 23 | 13 | 2,500 | 1,800 (4) | Eng2/3 |
| DUDOYHT | the_rift | 1 | 8 | 21 | 7x YellowGroup1 | 525 | 140 | 48 | 299 | 134 | 22 | 6 | 5,650 | 0 (0) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 DartlingGun0/0 |
| DUDOGPK | swan_lake | 0 | 8 | 79 | 24x YellowGroup1 | 1,800 | 480 | 95 | 416 | 69 | 21 | 0 | 2,500 | 1,575 (6) | Bucc1/1 Farm2/0 Farmer0/0 Bucc0/1 Farm2/0 Farm1/0 |
| DUEKDHC | offside | 0 | 8 | 41 | 16x YellowGroup1 | 1,200 | 320 | 80 | 239 | 150 | 19 | 0 | 2,350 | 575 (6) | DartlingGun0/1 DartlingGun0/0 |
| DUDOCEM | swamp | 1 | 8 | 205 | 19x YellowGroup1 | 1,425 | 380 | 133 | 324 | 119 | 18 | 0 | 1,200 | 0 (0) | Farm2/0 Farmer0/0 Farmer0/0 Heli0/0 Farm1/0 |
| DVVDMDM | temple | 0 | 8 | 466 | 30x YellowGroup1 | 2,250 | 600 | 134 | 550 | 15 | 15 | 7 | 3,095 | 2,850 (4) | Farm2/1 DartlingGun0/1 Farmer0/0 Glue2/2 |
| DUDOVMX | park | 0 | 8 | 103 | 10x GreenGroup1 | 600 | 150 | 50 | 148 | 76 | 14 | 0 | 2,850 | 0 (0) | Farmer0/0 DartlingGun2/1 Farm2/0 Farm2/0 |
| DUEKSMO | bottomless_pit | 1 | 8 | 199 | 14x YellowGroup1, 1x BlackSpaced1 | 1,110 | 313 | 164 | 394 | 61 | 14 | 4 | 1,600 | 750 (3) | Farm2/0 DartlingGun0/1 Farm2/0 Farmer0/0 Farm0/0 |
| DVVWOUX | wattle_resorts | 0 | 8 | 909 | 31x YellowGroup1 | 2,325 | 620 | 115 | 584 | 74 | 14 | 76 | 1,925 | 1,975 (6) | Spike1/0 Ice2/0 |
| DUDOKRY | farmyard | 0 | 8 | 886 | 23x YellowGroup1 | 1,725 | 460 | 127 | 398 | 93 | 9 | 0 | 1,950 | 500 (3) | Farm2/0 Farmer0/0 Ace1/0 Chip0/0 Farm2/0 Farm2/0 Farm1/0 |
| DUEKWXS | sprinkler | 1 | 8 | 742 | 29x YellowGroup1 | 2,175 | 580 | 130 | 569 | 130 | 9 | 0 | 3,595 | 895 (5) | Farm2/0 Farmer0/0 Heli1/0 Glue2/2 Farm1/0 |
| DUDLYPA | offside | 1 | 8 | 1085 | 14x YellowGroup1 | 1,050 | 280 | 42 | 202 | 125 | 8 | 0 | 4,695 | 0 (3) | Farmer0/0 Farm2/0 DartlingGun0/1 Farm2/0 DartlingGun0/1 Farm1/0 Glue2/2 |
| DUDOASB | yellow_brick | 0 | 8 | 57 | 46x YellowGroup1 | 3,450 | 920 | 343 | 903 | 57 | 7 | 0 | 3,625 | 1,825 (4) | Boom2/0 Cobra1/0 Chip0/0 Cobra1/0 Chip0/0 |
| DUDOPYX | mountain_pass | 1 | 8 | 1249 | 4x WhiteSpaced1 | 360 | 176 | 46 | 29 | 56 | 6 | 0 | 1,900 | 1,375 (6) | Farmer0/0 Chip0/0 Farm2/0 Chip0/1 Farm1/0 Boom0/0 |
| DUEKXXK | water_hazard | 1 | 8 | 1369 | 6x YellowGroup1 | 450 | 120 | 46 | 22 | 85 | 6 | 27 | 2,695 | 2,395 (7) | Farmer0/0 Farm2/0 Heli0/0 Farm2/0 Glue2/2 Farm2/0 |
| DUDOLAO | shapes | 1 | 8 | 961 | 11x YellowGroup1, 1x GreenGroup1 | 885 | 235 | 88 | 326 | 106 | 5 | 3 | 1,200 | 900 (3) | Farm2/0 Farmer0/0 Heli0/0 Farm2/0 |
| DUDOVLS | temple | 1 | 8 | 84 | 22x YellowGroup1 | 1,650 | 440 | 103 | 373 | 126 | 4 | 0 | 2,510 | 660 (2) | Farm2/0 Dart0/3 Farmer0/0 Dart2/3 Farm2/0 Dart1/0 |
| DUEKHUC | farmyard | 0 | 8 | 16 | 8x YellowGroup1 | 600 | 160 | 42 | 73 | 113 | 4 | 0 | 2,060 | 450 (9) | Dart1/3 Dart0/3 Farm3/0 Farmer0/0 |
| DUEKHUC | farmyard | 0 | 8 | 426 | 7x YellowGroup1 | 525 | 140 | 37 | 53 | 113 | 4 | 0 | 2,060 | 450 (5) | Dart1/3 Dart0/3 Farm3/0 Farmer0/0 |
| DUEKKVK | shallow_river | 1 | 8 | 252 | 5x BlackSpaced1 | 300 | 165 | 50 | 45 | 61 | 4 | 0 | 2,550 | 0 (1) | Farm2/0 Ace1/0 Chip0/0 Farmer0/0 Chip0/0 Farm1/0 |
| DUEKWVA | interchange | 0 | 8 | 618 | 11x YellowGroup1 | 825 | 220 | 81 | 132 | 89 | 4 | 0 | 1,600 | 0 (3) | Farm2/0 Farmer0/0 DartlingGun0/1 Farm2/0 Farm1/0 |
| DUDOBHC | shapes | 1 | 8 | 935 | 19x YellowGroup1 | 1,425 | 380 | 99 | 317 | 36 | 3 | 0 | 2,750 | 700 (2) | App2/0 Farm2/0 Chip1/0 Farmer0/0 |
| DUDOOYY | the_rift | 1 | 8 | 629 | 16x YellowGroup1 | 1,200 | 320 | 62 | 292 | 92 | 3 | 0 | 1,600 | 2,025 (6) | Farmer0/0 Farm2/0 DartlingGun0/1 Farm2/0 Farm1/0 |
| DUDOSKS | moon_landing | 1 | 8 | 61 | 3x WhiteSpaced1 regrow, 2x BlackSpaced1 regrow | 1,264 | 198 | 159 | 302 | 132 | 3 | 5 | 2,375 | 0 (0) | Boom2/3 |
| DUDOVMX | park | 0 | 8 | 464 | 12x GreenGroup1, 8x YellowGroup1 | 1,320 | 340 | 101 | 516 | 65 | 3 | 11 | 2,850 | 750 (3) | Farmer0/0 DartlingGun2/1 Farm2/0 Farm2/0 |
| DUDOXAK | pinball_wizard | 1 | 8 | 859 | 4x WhiteSpaced1 regrow | 1,166 | 176 | 74 | 232 | 48 | 3 | 0 | 2,750 | 2,150 (4) | Farmer0/0 Farmer0/0 Farm2/0 App2/1 Chip0/0 Farm2/0 Farm1/0 |
| DUDOABA | sprinkler | 1 | 8 | 965 | 7x YellowGroup1 | 525 | 140 | 45 | 53 | 119 | 2 | 0 | 4,650 | 2,450 (5) | Eng2/3 Eng0/1 Vill0/0 |
| DUDODKT | battle_sands | 1 | 8 | 481 | 7x YellowGroup1 | 525 | 140 | 93 | 74 | 148 | 2 | 0 | 3,300 | 0 (1) | Farm2/0 Heli1/0 Farmer0/0 Heli0/0 |
| DUEKKBG | volcano | 1 | 8 | 360 | 41x YellowGroup1 | 3,075 | 820 | 201 | 501 | 150 | 2 | 0 | 2,650 | 1,400 (4) | DartlingGun0/1 Farm2/0 Farmer0/0 Farm2/0 Bomb2/0 |
| DVVBXGX | cards | 1 | 8 | 132 | 14x YellowGroup1 | 1,050 | 280 | 69 | 248 | 86 | 2 | 0 | 2,170 | 750 (5) | Farm2/0 Dart0/3 Dart0/3 Farmer0/0 Farm1/0 Dart0/0 |
| DUDOEVY | the_rift | 0 | 8 | 964 | 15x YellowGroup1, 1x GreenGroup1 | 1,185 | 315 | 119 | 278 | 78 | 1 | 0 | 2,350 | 0 (2) | Farmer0/0 DartlingGun0/1 Farm2/0 DartlingGun0/0 Farm0/0 |
| DUEMSTO | indoor_pools | 1 | 8 | 756 | 9x YellowGroup1 | 675 | 180 | 61 | 97 | 29 | 1 | 0 | 3,350 | 1,700 (3) | App0/0 App0/0 DartlingGun0/0 DartlingGun0/1 |
| DUDDXBF | water_hazard | 0 | 8 | 701 | 8x YellowGroup1 | 600 | 160 | 50 | 68 | 144 | 0 | 0 | 6,475 | 1,500 (1) | Heli2/0 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUDDXBF | water_hazard | 1 | 8 | 147 | 42x YellowGroup1 | 3,150 | 840 | 119 | 817 | 120 | 0 | 0 | 2,900 | 1,450 (3) | Bucc1/1 Bucc1/1 |
| DUDLYPA | offside | 0 | 8 | 134 | 21x YellowGroup1 | 1,575 | 420 | 105 | 357 | 124 | 0 | 0 | 2,390 | 1,305 (1) | Glue2/2 Glue2/1 |
| DUDLYPA | offside | 0 | 8 | 905 | 9x YellowGroup1, 3x WhiteSpaced1 regrow, 1x RedGroup1 | 1,575 | 320 | 80 | 312 | 124 | 0 | 0 | 2,390 | 1,305 (1) | Glue2/2 Glue2/1 |
| DUDOABA | sprinkler | 1 | 8 | 261 | 21x YellowGroup1 | 1,575 | 420 | 102 | 412 | 119 | 0 | 0 | 2,950 | 2,300 (3) | Eng2/3 Eng0/0 |
| DUDOCEM | swamp | 0 | 8 | 52 | 34x YellowGroup1 | 2,550 | 680 | 144 | 728 | 50 | 0 | 0 | 2,850 | 0 (0) | Farmer0/0 Farm2/0 DartlingGun2/1 Farm2/0 Farmer0/0 |
| DUDOEVY | the_rift | 1 | 8 | 264 | 17x YellowGroup1 | 1,275 | 340 | 72 | 328 | 58 | 0 | 0 | 1,850 | 1,750 (2) | DartlingGun1/1 Farmer0/0 Farm2/0 Farm1/0 |
| DUDOFVR | baggage_claim | 1 | 8 | 45 | 27x YellowGroup1 | 2,025 | 540 | 126 | 539 | 149 | 0 | 0 | 3,280 | 1,790 (8) | Tack2/3 Chip0/0 Chip0/0 Tack0/0 |
| DUDOFVR | baggage_claim | 1 | 8 | 901 | 5x YellowGroup1 | 375 | 100 | 38 | 49 | 149 | 0 | 0 | 4,470 | 600 (1) | Tack4/0 Chip0/0 |
| DUDOKEW | snowy_castle | 0 | 8 | 116 | 13x YellowGroup1 | 975 | 260 | 101 | 199 | 150 | 0 | 0 | 2,375 | 600 (1) | Farmer0/0 Farmer0/0 Farmer0/0 Boom2/3 Farm2/0 Farm2/0 |
| DUDOKEW | snowy_castle | 0 | 8 | 616 | 8x YellowGroup1 | 600 | 160 | 50 | 64 | 150 | 0 | 0 | 2,375 | 600 (3) | Farmer0/0 Farmer0/0 Farmer0/0 Boom2/3 Farm2/0 Farm2/0 |
| DUDOKEW | snowy_castle | 0 | 8 | 976 | 8x YellowGroup1, 1x RedGroup1 | 625 | 168 | 50 | 137 | 150 | 0 | 0 | 2,975 | 0 (2) | Farmer0/0 Farmer0/0 Farmer0/0 Boom2/3 Farm2/0 Farm2/0 Chip0/0 |
| DUDOKEW | snowy_castle | 0 | 8 | 1334 | 8x YellowGroup1, 1x BlueGroup1 | 642 | 172 | 49 | 122 | 150 | 0 | 0 | 2,975 | 0 (2) | Farmer0/0 Farmer0/0 Farmer0/0 Boom2/3 Farm2/0 Farm2/0 Chip0/0 |
| DUDOKRY | farmyard | 0 | 8 | 69 | 22x YellowGroup1 | 1,650 | 440 | 123 | 375 | 93 | 0 | 0 | 1,450 | 1,000 (4) | Farm2/0 Farmer0/0 Ace0/0 Chip0/0 Farm2/0 Farm2/0 |
| DUDOLAO | shapes | 0 | 8 | 343 | 16x YellowGroup1 | 1,200 | 320 | 70 | 435 | 64 | 0 | 0 | 3,650 | 0 (2) | Farmer0/0 Farm2/0 Ace2/0 Chip0/0 Farm2/0 Chip0/0 Chip0/0 |
| DUDOLAP | offside | 0 | 8 | 542 | 12x YellowGroup1, 1x PinkSpaced1 | 942 | 255 | 101 | 339 | 149 | 0 | 0 | 7,975 | 2,475 (6) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra2/0 Cobra1/0 Boom2/0 Cobra1/0 |
| DUDOOTD | shallow_river | 0 | 8 | 79 | 21x YellowGroup1, 1x GreenGroup1 | 1,635 | 435 | 103 | 396 | 150 | 0 | 0 | 4,150 | 1,650 (8) | Bucc1/1 Cobra1/0 Bucc0/1 Cobra1/0 |
| DUDOPGU | water_hazard | 1 | 8 | 870 | 20x YellowGroup1 | 1,500 | 400 | 108 | 396 | 94 | 0 | 0 | 3,950 | 1,050 (2) | Bucc1/1 Farm2/0 Farmer0/0 Bucc1/1 Bucc0/1 Farm1/0 Farm1/0 |
| DUDOPKK | ying_yang | 1 | 8 | 620 | 19x YellowGroup1 | 1,425 | 380 | 113 | 312 | 149 | 0 | 0 | 7,225 | 3,000 (8) | Bucc1/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 |
| DUDORAC | interchange | 1 | 8 | 42 | 45x YellowGroup1 | 3,375 | 900 | 207 | 910 | 150 | 0 | 0 | 3,650 | 1,500 (2) | Heli0/0 Vill0/0 Heli0/0 |
| DUDOUGM | park | 1 | 8 | 643 | 19x YellowGroup1 | 1,425 | 380 | 115 | 315 | 150 | 0 | 0 | 3,650 | 750 (5) | DartlingGun0/1 Cobra1/0 Boom0/0 Cobra1/0 |
| DUDOVMX | park | 0 | 8 | 1183 | 9x YellowGroup1 | 675 | 180 | 48 | 89 | 62 | 0 | 14 | 2,850 | 1,600 (4) | Farmer0/0 DartlingGun2/1 Farm2/0 Farm2/0 |
| DUDOYHT | the_rift | 0 | 8 | 254 | 24x YellowGroup1 | 1,800 | 480 | 130 | 449 | 146 | 0 | 0 | 3,220 | 600 (1) | Heli1/0 Tack2/2 |
| DUEFLUO | riverside | 0 | 8 | 6 | 20x YellowGroup1 | 1,500 | 400 | 99 | 409 | 146 | 0 | 0 | 3,080 | 2,600 (4) | Bucc1/1 Bucc2/1 |
| DUEFPKC | shallow_river | 0 | 8 | 157 | 20x YellowGroup1 | 1,500 | 400 | 102 | 405 | 109 | 0 | 0 | 2,500 | 1,000 (3) | Farmer0/0 Bucc1/1 Farm2/0 Bucc0/1 Farm1/0 |
| DUEFPKC | shallow_river | 0 | 8 | 1003 | 11x YellowGroup1 | 825 | 220 | 44 | 128 | 109 | 0 | 0 | 2,500 | 1,000 (2) | Farmer0/0 Bucc1/1 Farm2/0 Bucc0/1 Farm2/0 |
| DUEFRCA | indoor_pools | 0 | 8 | 495 | 45x YellowGroup1 | 3,375 | 900 | 268 | 879 | 98 | 0 | 0 | 3,975 | 575 (4) | Boom2/3 Chip0/0 Chip0/0 Boom0/0 |
| DUEFRCA | indoor_pools | 1 | 8 | 794 | 29x YellowGroup1 | 2,175 | 580 | 101 | 533 | 79 | 0 | 4 | 3,975 | 0 (0) | DartlingGun0/1 Farmer0/0 Farm2/0 Boom2/3 |
| DUEFRCU | snowy_castle | 0 | 8 | 861 | 8x YellowGroup1 | 600 | 160 | 41 | 120 | 90 | 0 | 52 | 3,700 | 325 (1) | Sub0/2 Sub0/2 |
| DUEFRCU | snowy_castle | 1 | 8 | 168 | 16x YellowGroup1 | 1,200 | 320 | 91 | 410 | 150 | 0 | 0 | 3,325 | 580 (2) | Bucc1/1 Cobra1/0 Bucc0/1 |
| DUEFRCU | snowy_castle | 1 | 8 | 821 | 11x YellowGroup1 | 825 | 220 | 98 | 155 | 150 | 0 | 0 | 3,325 | 1,405 (6) | Bucc1/1 Cobra1/0 Bucc0/1 |
| DUEFYPH | industrial_zone | 1 | 8 | 353 | 14x YellowGroup1 regrow | 3,402 | 280 | 166 | 206 | 150 | 0 | 0 | 6,600 | 1,200 (5) | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/2 Boom2/2 Cobra1/0 |
| DUEKCRA | shapes | 1 | 8 | 332 | 24x YellowGroup1 regrow, 14x YellowGroup1 | 6,882 | 760 | 373 | 528 | 88 | 0 | 0 | 2,750 | 0 (5) | Farmer0/0 Farm2/0 App2/1 Chip0/0 Farm2/0 Farm1/0 |
| DUEKDTO | riverside | 0 | 8 | 10 | 7x YellowGroup1, 2x GreenGroup1, 1x BlueGroup1 | 687 | 182 | 101 | 324 | 81 | 0 | 0 | 4,450 | 0 (2) | Farmer0/0 Farm2/0 DartlingGun0/1 DartlingGun2/1 Farm1/0 |
| DUEKDTO | riverside | 0 | 8 | 568 | 8x YellowGroup1 | 600 | 160 | 50 | 64 | 81 | 0 | 0 | 4,450 | 0 (2) | Farmer0/0 Farm2/0 DartlingGun0/1 DartlingGun2/1 Farm1/0 |
| DUEKDTO | riverside | 0 | 8 | 928 | 8x YellowGroup1, 1x RedGroup1 | 625 | 168 | 50 | 127 | 81 | 0 | 0 | 4,450 | 0 (1) | Farmer0/0 Farm2/0 DartlingGun0/1 DartlingGun2/1 Farm2/0 |
| DUEKGAM | offside | 0 | 8 | 459 | 26x YellowGroup1 | 1,950 | 520 | 98 | 468 | 87 | 0 | 0 | 3,590 | 895 (5) | Farmer0/0 Farm2/0 Chip0/0 Glue2/2 Farm1/0 Glue2/2 |
| DUEKGRF | temple | 0 | 8 | 21 | 36x YellowGroup1, 1x BlueGroup1, 1x GreenGroup1 | 2,802 | 747 | 126 | 758 | 148 | 0 | 0 | 5,090 | 0 (0) | Heli1/0 Farmer0/0 Farm2/0 Glue2/2 Glue2/2 |
| DUEKGRF | temple | 0 | 8 | 1016 | 10x YellowGroup1 | 750 | 200 | 47 | 117 | 148 | 0 | 0 | 5,090 | 0 (0) | Heli1/0 Farmer0/0 Farm2/0 Glue2/2 Glue2/2 |
| DUEKGRF | temple | 0 | 8 | 1391 | 9x YellowGroup1 | 675 | 180 | 40 | 93 | 148 | 0 | 0 | 5,090 | 0 (0) | Heli1/0 Farmer0/0 Farm2/0 Glue2/2 Glue2/2 |
| DUEKHHY | hydro_dam | 0 | 8 | 278 | 12x YellowGroup1, 1x WhiteSpaced1 | 990 | 284 | 97 | 399 | 125 | 0 | 0 | 3,500 | 1,780 (2) | Bucc1/1 Chip0/0 Bucc1/1 |
| DUEKKBG | volcano | 1 | 8 | 1083 | 6x YellowGroup1 | 450 | 120 | 53 | 43 | 148 | 0 | 2 | 4,050 | 0 (2) | DartlingGun0/1 Farm2/0 Farmer0/0 Farm2/0 Bomb3/2 |
| DUEKKOK | bottomless_pit | 0 | 8 | 36 | 65x YellowGroup1 | 4,875 | 1,300 | 361 | 1139 | 149 | 0 | 0 | 1,600 | 1,250 (2) | Farmer0/0 DartlingGun0/1 Farm2/0 Farm2/0 Farm1/0 |
| DUEKMGY | yellow_brick | 0 | 8 | 531 | 27x YellowGroup1 regrow, 20x YellowGroup1 | 8,061 | 940 | 467 | 633 | 57 | 0 | 0 | 1,925 | 3,370 (5) | Farmer0/0 Farm2/0 Farmer0/0 DartlingGun0/1 Farm2/0 Farmer0/0 Farm1/0 Glue0/0 |
| DUEKPMG | snowy_castle | 1 | 8 | 238 | 12x YellowGroup1 | 900 | 240 | 36 | 166 | 139 | 0 | 0 | 1,750 | 750 (2) | Eng2/1 Farm2/0 Farmer0/0 |
| DUEKUTG | snowfall | 1 | 8 | 125 | 8x YellowGroup1 | 600 | 160 | 38 | 109 | 147 | 0 | 0 | 4,695 | 0 (1) | DartlingGun0/1 Farm2/0 Farmer0/0 Farm1/0 DartlingGun0/1 Glue2/2 |
| DUEKWLF | sprinkler | 1 | 8 | 132 | 38x GreenGroup1, 6x YellowGroup1, 1x PinkSpaced1 | 2,772 | 705 | 204 | 1300 | 127 | 0 | 0 | 3,450 | 0 (1) | Farmer0/0 DartlingGun1/1 Farm2/0 Farm1/0 DartlingGun0/1 |
| DUEKWXS | sprinkler | 0 | 8 | 11 | 20x YellowGroup1 | 1,500 | 400 | 116 | 448 | 135 | 0 | 0 | 2,500 | 0 (2) | Eng2/3 |
| DUEMLLS | bottomless_pit | 1 | 8 | 150 | 27x YellowGroup1 | 2,025 | 540 | 180 | 530 | 100 | 0 | 0 | 1,600 | 1,495 (6) | Farm2/0 DartlingGun0/1 Farmer0/0 Farm2/0 Farm0/0 |
| DUEMSTO | indoor_pools | 0 | 8 | 743 | 9x YellowGroup1 | 675 | 180 | 36 | 84 | 144 | 0 | 0 | 7,200 | 825 (2) | DartlingGun0/1 Cobra1/0 Cobra1/0 Boom2/3 Cobra1/0 DartlingGun0/0 |
| DVVHYXB | hydro_dam | 0 | 8 | 496 | 18x YellowGroup1 | 1,350 | 360 | 124 | 475 | 137 | 0 | 0 | 2,950 | 2,100 (5) | Bucc1/1 Farmer0/0 Farm2/0 Bucc0/1 Bucc0/0 Farm2/0 Farmer0/0 |
| DVVHYXB | hydro_dam | 1 | 8 | 155 | 8x YellowGroup1 | 600 | 160 | 65 | 132 | 150 | 0 | 0 | 2,680 | 1,600 (1) | Farmer0/0 Bucc2/1 Bucc0/1 Farm2/0 |
| DVVSOSF | offside | 0 | 8 | 626 | 12x YellowGroup1 | 900 | 240 | 86 | 152 | 132 | 0 | 0 | 3,050 | 600 (2) | Ace2/0 Farm2/0 Chip0/0 Farmer0/0 Farm2/0 Chip0/0 Farm1/0 |
| DVVUYFX | mountain_pass | 0 | 8 | 412 | 4x BlackSpaced1 | 240 | 132 | 35 | 31 | 150 | 0 | 0 | 1,750 | 850 (3) | Eng2/0 Farm2/0 Farmer0/0 Farm2/0 Eng0/0 |
| DVVWOUX | wattle_resorts | 1 | 8 | 10 | 66x YellowGroup1, 1x GreenGroup1 | 5,010 | 1,335 | 360 | 1017 | 96 | 0 | 21 | 4,450 | 400 (1) | Farmer0/0 Farm2/0 Ninja3/1 MortarTower1/3 Farm2/0 Farm1/0 |

## 3. The strongest rush per round

| round | by | match | sender | sets | cost | RBE | dt | receiver lives | lost in W | lost rest | defence at t0 | bought in W | receiver board at t0 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 | lives lost | DVVBELU | 1 | 9x RedGroup1, 2x BlueSpaced1 | 275 | 96 | 8 | 150 | 48 | 0 | 450 | 500 | Farmer0/0 Eng0/0 |
| 2 | cost | DVVWOUX | 1 | 28x RedGroup1 | 700 | 224 | 3 | 141 | 6 | 0 | 0 | 1,050 | Farmer0/0 Farm1/0 |
| 3 | lives lost | DUEFPKC | 1 | 16x RedGroup1 | 400 | 128 | 139 | 149 | 31 | 1 | 750 | 0 | Farmer0/0 DartlingGun0/0 Farm0/0 |
| 3 | cost | DUEKHAP | 0 | 24x RedGroup1 | 600 | 192 | 19 | 145 | 2 | 0 | 1,200 | 0 | Heli0/0 |
| 4 | lives lost | DVVDMDM | 0 | 29x BlueGroup1 | 1,218 | 348 | 49 | 127 | 91 | 0 | 750 | 0 | Farm0/0 DartlingGun0/0 |
| 4 | cost | DUEFRCU | 1 | 46x BlueGroup1, 1x RedGroup1 | 1,957 | 560 | 7 | 150 | 0 | 0 | 2,325 | 0 | Bucc0/1 Cobra1/0 Bucc0/0 |
| 5 | lives lost | DUEFRCA | 1 | 19x BlueGroup1 | 798 | 228 | 31 | 131 | 46 | 0 | 1,600 | 400 | DartlingGun0/1 Farmer0/0 Farm1/0 |
| 5 | cost | DUDLYPA | 1 | 27x BlueGroup1 | 1,134 | 324 | 29 | 125 | 0 | 0 | 1,600 | 1,600 | Farmer0/0 Farm2/0 DartlingGun0/1 Farm0/0 |
| 6 | lives lost | DUEMSTO | 1 | 5x GreenGroup1, 2x BlackSpaced1 | 420 | 141 | 333 | 146 | 109 | 0 | 1,750 | 0 | App0/0 App0/0 DartlingGun0/0 |
| 6 | cost | DVVHKPT | 1 | 57x GreenGroup1 | 3,420 | 855 | 42 | 150 | 77 | 0 | 2,100 | 1,200 | Farmer0/0 Farm2/0 Heli1/0 Farm0/0 |
| 7 | lives lost | DVVHKPT | 1 | 11x GreenGroup1 | 660 | 165 | 18 | 116 | 116 | 5 | 3,300 | 900 | Farmer0/0 Farm2/0 Heli1/0 Heli0/0 |
| 7 | cost | DUDOPGU | 1 | 54x GreenGroup1 | 3,240 | 810 | 38 | 94 | 0 | 0 | 3,950 | 0 | Bucc1/1 Farm2/0 Farmer0/0 Bucc1/1 Bucc0/1 |
| 8 | lives lost | DUDOSRH | 0 | 52x YellowGroup1 | 3,900 | 1,040 | 349 | 146 | 136 | 0 | 6,500 | 750 | DartlingGun0/1 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Cobra1/0 Boom2/0 |
| 8 | cost | DUEKMGY | 0 | 27x YellowGroup1 regrow, 20x YellowGroup1 | 8,061 | 940 | 531 | 57 | 0 | 0 | 1,925 | 3,370 | Farmer0/0 Farm2/0 Farmer0/0 DartlingGun0/1 Farm2/0 Farmer0/0 Farm1/0 Glue0/0 |

## 4. Unspent cash and income at a round's start (the budget a rush could have)

Over every sender-round. budget = cash at the start + income paid in the round. Saving: of the rushes in round r, how many came from a sender with no eco send in r-1; base: of all sender-rounds r, how many had no eco send in r-1.

| round | sender-rounds | cash median | cash p90 | income median | income p90 | budget median | budget p90 | rushes after no eco in r-1 | base: no eco in r-1 |
|---|---|---|---|---|---|---|---|---|---|
| 3 | 196 | 429 | 954 | 258 | 274 | 1,287 | 1,766 | 24 of 37 | 102 of 196 |
| 4 | 192 | 570 | 1,252 | 265 | 302 | 1,755 | 2,419 | 57 of 100 | 130 of 192 |
| 5 | 190 | 563 | 1,207 | 281 | 365 | 1,526 | 2,187 | 33 of 48 | 112 of 190 |
| 6 | 190 | 550 | 1,227 | 301 | 417 | 1,577 | 2,374 | 75 of 98 | 138 of 190 |

## 5. Queue facts: the most of one set a sender got out in one round

most: the largest count of the set in one sender-round (match, seat). gap: the smallest tick gap between consecutive sends of the set in any sender-round; dense gap: the median gap inside the densest 300-tick stretch of that set in the sender-round with the most.

| round | set | sender-rounds using it | most (match/seat) | smallest gap | dense gap |
|---|---|---|---|---|---|
| 2 | RedGroup1 | 108 | 28 (DVVWOUX/1) | 1 | 13 |
| 2 | BlueSpaced1 | 80 | 12 (DUDOOYY/1) | 1 | 10.5 |
| 3 | RedGroup1 | 67 | 24 (DUEKHAP/0) | 1 | 56 |
| 3 | BlueSpaced1 | 29 | 9 (DUEKTMC/0) | 6 | 71.0 |
| 4 | BlueGroup1 | 58 | 46 (DUEFRCU/0) | 1 | 29 |
| 4 | PinkSpaced1 | 93 | 16 (DUDOOBH/0) | 3 | 9.5 |
| 4 | RedGroup1 | 17 | 8 (DUEKWLF/1) | 3 | 10 |
| 4 | BlueSpaced1 | 2 | 2 (DUEKKVK/1) | 49 | 49 |
| 5 | BlueGroup1 | 44 | 28 (DUEKMPE/1) | 0 | 41 |
| 5 | PinkSpaced1 | 46 | 10 (DUEKFRG/1) | 3 | 9.5 |
| 5 | RedGroup1 | 7 | 8 (DUEKMGY/1) | 3 | 6 |
| 5 | BlueSpaced1 | 1 | 1 (DVVUYFX/1) | - | - |
| 6 | GreenGroup1 | 61 | 57 (DVVHKPT/1) | 1 | 9.0 |
| 6 | BlueGroup1 | 33 | 13 (DUEFLUO/1) | 3 | 39.5 |
| 6 | BlackSpaced1 | 75 | 12 (DUDOLAP/1) | 3 | 11 |
| 6 | PinkSpaced1 | 11 | 4 (DUEKVLF/1) | 6 | 107 |
| 6 | RedGroup1 | 10 | 1 (DUDOBKE/1) | - | - |
| 7 | GreenGroup1 | 49 | 54 (DUDOPGU/1) | 1 | 28.0 |
| 7 | BlackSpaced1 | 64 | 13 (DUDOEVY/1) | 1 | 99 |
| 7 | PinkSpaced1 | 16 | 7 (DUDOASB/1) | 3 | 78.0 |
| 7 | BlueGroup1 | 9 | 3 (DUEKWLF/1) | 12 | 52 |
| 7 | RedGroup1 | 9 | 2 (DUEKBFO/0) | 9 | 9 |
| 8 | YellowGroup1 | 90 | 66 (DUDOTXX/0) | 1 | 10 |
| 8 | GreenGroup1 | 16 | 38 (DUEKWLF/1) | 1 | 12 |
| 8 | BlackSpaced1 | 10 | 8 (DUDOPAW/0) | 7 | 11 |
| 8 | WhiteSpaced1 | 12 | 7 (DUAXCUA/0) | 3 | 126.5 |
| 8 | RedGroup1 | 5 | 5 (DUEKGRF/1) | 9 | 10.5 |
| 8 | PinkSpaced1 | 3 | 2 (DUEKMPE/1) | 88 | 88 |
| 8 | BlueGroup1 | 7 | 1 (DUDOKEW/0) | - | - |

## 6. Powers used with a rush (rounds 2-8)

Rushes: 556; with a sender power 199; with a receiver power in W 260.

| side | power | uses |
|---|---|---|
| sender | EconomyPower_SuperEcoBoost | 84 |
| sender | SabotagePower_EcoChoke | 37 |
| sender | EconomyPower_SaltedWounds | 30 |
| sender | BloonPower_UpgradeBloons | 9 |
| sender | TrackPower_LightningBolts | 9 |
| sender | EconomyPower_BudgetBloons | 8 |
| sender | EconomyPower_DualEcoBoost | 7 |
| sender | BloonPower_JamPacked | 7 |
| sender | SabotagePower_KnockOut | 6 |
| sender | EconomyPower_CopyEco | 5 |
| sender | BloonPower_QuickShot | 5 |
| sender | TowerPower_DamageBoost | 4 |
| sender | SabotagePower_PowerLock | 4 |
| sender | SabotagePower_TeamTowerStun | 3 |
| sender | BloonPower_CamoRegrowEfficiency | 3 |
| sender | SabotagePower_Cripple | 3 |
| sender | BloonPower_SuperBoost | 3 |
| sender | SabotagePower_PriceGouge | 2 |
| sender | TrackPower_MonkeyAcid | 2 |
| sender | TrackPower_GlueStorm | 2 |
| sender | TrackPower_EvenBetterBundles | 1 |
| sender | BloonPower_ImprovedBoost | 1 |
| sender | TowerPower_Empowered | 1 |
| sender | TrackPower_Juggerlanche | 1 |
| receiver | TrackPower_LightningBolts | 85 |
| receiver | EconomyPower_SuperEcoBoost | 66 |
| receiver | SabotagePower_EcoChoke | 38 |
| receiver | TowerPower_DamageBoost | 21 |
| receiver | EconomyPower_CopyEco | 18 |
| receiver | EconomyPower_SaltedWounds | 18 |
| receiver | EconomyPower_DualEcoBoost | 17 |
| receiver | BloonPower_UpgradeBloons | 6 |
| receiver | TrackPower_MonkeyAcid | 6 |
| receiver | TowerPower_PopBoost | 5 |
| receiver | SabotagePower_KnockOut | 5 |
| receiver | BloonPower_QuickShot | 4 |
| receiver | BloonPower_ImprovedBoost | 2 |
| receiver | TrackPower_EvenBetterBundles | 1 |
| receiver | TowerPower_Empowered | 1 |
| receiver | TrackPower_Juggerlanche | 1 |
| receiver | SabotagePower_TeamTowerStun | 1 |
| receiver | TowerPower_RangeBoost | 1 |
| receiver | BloonPower_SuperBoost | 1 |
| receiver | EconomyPower_BudgetBloons | 1 |
| receiver | BloonPower_JamPacked | 1 |

## What the records do not show

- Which lives were taken by the sends and which by the round's own bloons: the `lives` timeline has no source per life lost; lost in W counts both.
- Whether a burst was meant as eco or as a rush: in these rounds every set also raises income, so the split is the cost rule above, not the sender's intent.
- The queue's limit itself: table 5 is what got out, not what was refused (refused clicks are not in `actions`).
- Defence value is game-data prices of the recorded tiers: no placement discounts, no Village price changes, no damage done; bank balances and farm output are not in it.
- Powers: the recorded loadouts hold powers outside the bot's (`BOT_POWERS`); the counts are what was pressed, not what each did.
- Income paid in a round is integrated from `series` samples, not from the payout events.
