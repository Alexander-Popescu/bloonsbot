# Kill facts of the 35 pool records (2026-11-25)

Records: `pool.json` `records` (35 read from `real_matches_v20`). Written by `tools/kill_facts.py --out`. Ticks are record ticks (60 a second). T = the tick the loser's lives reach 0 (the record's `lives` timeline). W = [T-1200, T]. t1 = the winner's first `SendBloons` in W. Cash and income: a send's `cash_before` / `income_before`, else the record's `series` sample at or before the tick. Tower values: game-data prices (`reference.tower_value`), sale = value x `SellPriceModifier`. RBE: `danger.bloon_rbe` x the send's count. Income is the amount of one payout.

## 1. How each match ended

burst: the lives at T-600 are more than half the lives at T-3600 (most of the last minute's loss in its final 600 ticks).

| match | map | round | T | ticks into round | lives T-3600 | T-600 | T-300 | T-120 | end |
|---|---|---|---|---|---|---|---|---|---|
| DUAATBU | frozen_river | 35 | 51944 | 2020 | 7 | 7 | 7 | 7 | burst |
| DUAFLPX | frozen_river | 20 | 23722 | 1549 | 52 | 52 | 52 | 52 | burst |
| DUAGFDM | battle_sands | 21 | 24790 | 7 | 27 | 31 | 33 | 33 | burst |
| DUDOBHC | shapes | 34 | 51534 | 864 | 140 | 140 | 140 | 140 | burst |
| DUDOBVS | wattle_resorts | 14 | 15427 | 1725 | 131 | 74 | 74 | 58 | burst |
| DUDODGR | the_rift | 20 | 23357 | 1646 | 19 | 19 | 19 | 19 | burst |
| DUDODGU | riverside | 14 | 15992 | 883 | 111 | 108 | 108 | 108 | burst |
| DUDOFVR | baggage_claim | 14 | 14421 | 448 | 100 | 100 | 100 | 100 | burst |
| DUDOHXT | yellow_brick | 36 | 52181 | 135 | 126 | 126 | 126 | 115 | burst |
| DUDOKEW | snowy_castle | 25 | 34962 | 2283 | 150 | 44 | 44 | 44 | bleed |
| DUDOKRY | farmyard | 50 | 76565 | 690 | 103 | 103 | 103 | 103 | burst |
| DUDOLAO | shapes | 23 | 31115 | 3201 | 8 | 8 | 8 | 8 | burst |
| DUDOPGU | water_hazard | 16 | 18579 | 907 | 61 | 61 | 61 | 39 | burst |
| DUDOPKK | ying_yang | 23 | 27514 | 1328 | 78 | 30 | 30 | 30 | bleed |
| DUDOTXX | wattle_resorts | 14 | 15633 | 635 | 150 | 150 | 142 | 58 | burst |
| DUDOVLS | temple | 29 | 43596 | 47 | 40 | 40 | 40 | 40 | burst |
| DUDOXOR | supermonkey | 17 | 18865 | 564 | 32 | 23 | 17 | 10 | burst |
| DUEFLUO | riverside | 22 | 26537 | 609 | 146 | 146 | 146 | 135 | burst |
| DUEFRCU | snowy_castle | 42 | 66003 | 1514 | 150 | 150 | 150 | 150 | burst |
| DUEKAPK | snowy_castle | 12 | 12521 | 676 | 141 | 60 | 57 | 19 | bleed |
| DUEKBFO | temple | 13 | 16880 | 1068 | 61 | 61 | 61 | 61 | burst |
| DUEKCRA | shapes | no death: Disconnected disconnect, lives [88, 134], round 14 | | | | | | | |
| DUEKFFT | interchange | 19 | 21244 | 124 | 22 | 11 | 11 | 11 | bleed |
| DUEKFRG | offside | 8 | 10608 | 1039 | 84 | 83 | 83 | 74 | burst |
| DUEKGRF | temple | no death: OpponentSurrendered surrender, lives [100, 132], round 29 | | | | | | | |
| DUEKHAP | industrial_zone | no death: OpponentSurrendered surrender, lives [72, 117], round 33 | | | | | | | |
| DUEKHHY | hydro_dam | 18 | 20675 | 875 | 125 | 32 | 32 | 32 | bleed |
| DUEKHUC | farmyard | no death: OpponentSurrendered surrender, lives [119, 109], round 14 | | | | | | | |
| DUEKKVK | shallow_river | 11 | 12233 | 396 | 61 | 35 | 35 | 35 | burst |
| DUEKUCB | snowy_castle | 19 | 20976 | 3 | 7 | 7 | 7 | 7 | burst |
| DUEKWXS | sprinkler | 39 | 58801 | 1484 | 98 | 98 | 98 | 98 | burst |
| DVVBELU | mountain_pass | 15 | 16476 | 541 | 97 | 97 | 97 | 52 | burst |
| DVVHYXB | hydro_dam | 14 | 13763 | 133 | 137 | 137 | 137 | 133 | burst |
| DVVSOSF | offside | 25 | 34229 | 1237 | 75 | 75 | 75 | 75 | burst |
| DVVUYFX | mountain_pass | 19 | 21043 | 6 | 88 | 88 | 62 | 11 | burst |

31 of 35 records end with lives 0; burst 26, bleed 5. Death round median 19 (8-50); lives at T-600 61 (7-150), T-300 61 (7-150), T-120 52 (7-150).

## 2. The winner's sends in W

| match | round | sends | sets | RBE | cost | t1-T | t1 into round | with round's bloons (<300) | winner cash / income before t1 | winner towers' sale | winner powers in W (tick-T) | winner sales in W |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| DUAATBU | 35 | 3 | 2x BFBGroup1, 1x MOABGroup1 | 6,944 | 6,500 | -88 | 1932 | no | 7,451 / 0 | 149,725 | - | 1 |
| DUAFLPX | 20 | 8 | 8x MOABGroup1 | 4,928 | 12,000 | -893 | 656 | no | 8,041 / 397 | 18,841 | - | 1 |
| DUAGFDM | 20 | 22 | 12x WhiteGroup1, 7x ZebraGroup1, 3x LeadGroup1 | 1,155 | 3,640 | -814 | 1213 | no | 4,347 / 953 | 26,165 | - | 0 |
| DUDOBHC | 34 | 0 | none in W; last send at T-3525: 9x ZOMGGroup1 (with the 1200 ticks before it) | | | | | | | | | |
| DUDOBVS | 14 | 13 | 10x ZebraGroup1, 3x YellowGroup1 | 750 | 2,425 | -760 | 965 | no | 1,819 / 428 | 16,321 | - | 0 |
| DUDODGR | 20 | 12 | 12x LeadGroup1 | 1,104 | 2,400 | -1125 | 521 | no | 1,507 / 437 | 31,517 | - | 0 |
| DUDODGU | 14 | 18 | 16x RainbowGroup1 regrow, 2x ZebraGroup1 regrow | 2,394 | 16,632 | -839 | 44 | yes | 3,492 / 347 | 12,841 | [(-853, 'SabotagePower_SellFreeze'), (-554, 'TrackPower_LightningBolts'), (-155, 'TrackPower_LightningBolts')] | 5 |
| DUDOFVR | 13 | 20 | 16x RainbowGroup1, 4x PinkGroup1 | 2,316 | 9,160 | -557 | 783 | no | 1,733 / 567 | 6,344 | - | 4 |
| DUDOHXT | 35 | 10 | 10x ZOMGGroup1 | 166,560 | 100,000 | -1090 | 1547 | no | 302,658 / 0 | 331,323 | - | 0 |
| DUDOKEW | 25 | 4 | 4x LeadGroup1 camo regrow | 368 | 3,168 | -456 | 1827 | no | 918 / 57 | 7,822 | [(-1055, 'TrackPower_LightningBolts'), (-87, 'TrackPower_LightningBolts')] | 1 |
| DUDOKRY | 49 | 5 | 5x ZOMGGroup1 | 83,280 | 50,000 | -812 | 2393 | no | 893,597 / 11,150 | 757,122 | - | 16 |
| DUDOLAO | 23 | 0 | none in W; last send at T-1656: 3x LeadGroup1, 2x BFBGroup1 (with the 1200 ticks before it) | | | | | | | | | |
| DUDOPGU | 15 | 33 | 15x PinkGroup1, 11x LeadGroup1 regrow, 4x YellowGroup1, 1x LeadGroup1 camo regrow, 1x LeadGroup1, 1x ZebraGroup1 | 1,570 | 6,822 | -1102 | 760 | no | 4,164 / 1,094 | 6,320 | - | 0 |
| DUDOPKK | 23 | 0 | none in W; last send at T-9992: 3x RainbowGroup1 regrow (with the 1200 ticks before it) | | | | | | | | | |
| DUDOTXX | 14 | 0 | none in W; last send at T-7484: 42x GreenGroup1, 1x PinkSpaced1 (with the 1200 ticks before it) | | | | | | | | | |
| DUDOVLS | 29 | 0 | none in W; last send at T-1389: 1x ZOMGGroup1 (with the 1200 ticks before it) | | | | | | | | | |
| DUDOXOR | 16 | 19 | 16x LeadGroup1, 3x RainbowGroup1 regrow | 1,895 | 6,170 | -1185 | 477 | no | 2,766 / 441 | 19,878 | - | 0 |
| DUEFLUO | 21 | 8 | 8x MOABGroup1 | 4,928 | 12,000 | -703 | 2027 | no | 12,224 / 776 | 6,728 | [(-721, 'BloonPower_ImprovedBoost'), (-446, 'TowerPower_ImprovedBoost')] | 1 |
| DUEFRCU | 42 | 0 | none in W; last send at T-5289: 34x PinkGroup1, 1x RedGroup1 (with the 1200 ticks before it) | | | | | | | | | |
| DUEKAPK | 11 | 28 | 17x PinkGroup1, 9x WhiteGroup1, 2x ZebraSpaced1 regrow | 690 | 3,105 | -1057 | 385 | no | 1,564 / 638 | 9,200 | [(-1141, 'SabotagePower_EcoChoke')] | 0 |
| DUEKBFO | 13 | 17 | 7x ZebraGroup1, 7x WhiteGroup1, 2x PinkGroup1, 1x LeadSpaced1 camo regrow | 790 | 2,951 | -697 | 371 | no | 927 / 507 | 14,405 | [(-204, 'SabotagePower_KnockOut')] | 0 |
| DUEKFFT | 18 | 75 | 75x PinkGroup1 | 1,125 | 6,750 | -1196 | 329 | no | 4,241 / 1,226 | 7,881 | - | 0 |
| DUEKFRG | 8 | 39 | 32x YellowGroup1 regrow, 7x BlueGroup1 | 724 | 4,614 | -1019 | 20 | yes | 1,433 / 318 | 4,676 | [(-1068, 'EconomyPower_BudgetBloons'), (-788, 'BloonPower_JamPacked'), (-526, 'SabotagePower_PowerLock')] | 0 |
| DUEKHHY | 18 | 6 | 6x MOABGroup1 | 3,696 | 9,000 | -589 | 286 | yes | 4,714 / 610 | 14,820 | - | 10 |
| DUEKKVK | 10 | 29 | 18x PinkGroup1, 10x YellowGroup1, 1x LeadSpaced1 regrow | 516 | 2,532 | -1065 | 351 | no | 664 / 415 | 10,077 | - | 0 |
| DUEKUCB | 18 | 26 | 14x PinkGroup1, 12x RainbowGroup1 regrow | 1,902 | 13,140 | -1128 | 210 | yes | 4,968 / 1,226 | 18,082 | - | 0 |
| DUEKWXS | 39 | 10 | 10x ZOMGGroup1 | 166,560 | 100,000 | -1135 | 349 | no | 54,311 / 0 | 343,591 | - | 2 |
| DVVBELU | 14 | 27 | 18x RainbowGroup1, 9x ZebraGroup1 | 3,159 | 11,880 | -730 | 1650 | no | 3,007 / 383 | 11,521 | [(-745, 'SabotagePower_SellFreeze'), (-503, 'BloonPower_SuperBoost')] | 4 |
| DVVHYXB | 13 | 12 | 11x RainbowGroup1 regrow, 1x ZebraGroup1 regrow | 1,620 | 11,286 | -577 | 516 | no | 6,292 / 463 | 5,525 | [(-678, 'SabotagePower_SellFreeze')] | 4 |
| DVVSOSF | 25 | 9 | 8x RainbowGroup1, 1x ZebraGroup1 | 1,197 | 4,620 | -597 | 640 | no | 2,986 / 1,201 | 72,842 | - | 2 |
| DVVUYFX | 18 | 3 | 3x LeadGroup1 | 276 | 600 | -843 | 568 | no | 643 / 759 | 22,041 | [(-670, 'TowerPower_DamageBoost')] | 0 |

25 of 31 kills have winner sends in W. Cost 6,750 (600-100,000); RBE 1,620 (276-166,560); sets per kill 2 (1-4); one set only 10; t1-T -839 (-1,196--88); started in the first 300 ticks of a round 4; Bloon Boost in W 2; any power in W 9; cost / (cash + one payout) at t1 142 (6-433) %.

## 3. The loser at t1, and his answer in [t1, T]

all-in money: his cash + his income over KILL_LAG + RUSH_TICKS ticks + his farms' sale (what `react._all_in` gives him). Defence value at T: his board after his actions to T.

| match | lives | cash | income | towers and farms (type p1/p2) | defence value | farms | farm sale | all-in money | defence value at T | his actions t1..T (tick-T, kind, tower, path) |
|---|---|---|---|---|---|---|---|---|---|---|
| DUAATBU | 7 | 4,096 | 271 | Farmer0/0 Spike2/4 Spike2/4 Spike2/4 Spike2/4 Spike0/0 Glue4/2 Glue4/2 Spike2/4 Spike2/4 Spike2/4 Spike2/4 Spike2/4 Spike2/4 Spike2/4 Spike2/4 Spike2/4 Spike2/4 ... | 464,711 | - | 0 | 7,147 | 464,711 | nothing |
| DUAFLPX | 52 | 458 | 380 | Farmer0/0 App2/3 App2/2 Cobra2/0 Cobra2/0 Cobra2/0 Cobra2/0 Cobra2/0 Cobra2/0 Cobra2/0 Cobra2/0 Cobra2/0 | 21,176 | - | 0 | 4,737 | 14,501 | -766 Sell Cobra; -749 Sell Cobra; -733 Sell Cobra; -710 Sell Cobra; -679 Upgrade App p1; -623 Sell Cobra; -603 Sell Cobra; -589 Sell Cobra; -572 Sell Cobra; -557 Sell Cobra; -537 Upgrade App p1 |
| DUAGFDM | 31 | 1,914 | 672 | App2/3 Farmer0/0 Farm0/4 App1/2 Cobra2/0 Cobra2/4 Cobra2/0 Farm1/0 | 15,751 | Farm0/4 Farm1/0 | 11,880 | 21,354 | 29,651 | -463 Upgrade App p0; -357 Upgrade App p1; -199 Sell Farm; -156 Place App; -139 Upgrade App p0; -133 Upgrade App p0; -124 Upgrade App p0; -118 Upgrade App p0; -104 Upgrade App p1; -98 Upgrade App p1; -42 Place App; -26 Upgrade App p1 (+1) |
| DUDOBVS | 74 | 1,456 | 350 | Heli3/2 Farmer0/0 Farm2/0 Farm2/0 Farmer0/0 Farm2/0 Glue2/2 Farm2/0 Farm1/0 | 5,897 | Farm2/0 Farm2/0 Farm2/0 Farm2/0 Farm1/0 | 10,800 | 16,196 | 8,097 | -504 Sell Farm; -411 Upgrade Glue p1; -349 Power TrackPower_LightningBolts |
| DUDODGR | 19 | 2,266 | 670 | Farmer0/0 Ace3/2 Farm2/4 Ace3/2 Chip2/3 Chip0/0 | 12,601 | Farm2/4 | 12,200 | 22,005 | 23,701 | -1047 Sell Chip; -1018 Upgrade Chip p0; -1010 Upgrade Chip p0; -1001 Upgrade Chip p0; -975 Upgrade Chip p1; -968 Upgrade Chip p1; -352 Sell Farm; -318 Place Chip; -297 Upgrade Chip p1; -289 Upgrade Chip p1; -283 Upgrade Chip p1; -260 Upgrade Chip p0 (+7) |
| DUDODGU | 108 | 1,288 | 607 | Farmer0/0 Ace2/0 Chip2/0 Farm1/4 | 3,101 | Farm1/4 | 11,000 | 19,117 | 7,651 | -723 Upgrade Ace p0; -655 Power TowerPower_DamageBoost; -471 Place Ace; -435 Upgrade Ace p0; -426 Upgrade Ace p0; -153 Place Chip; -87 Sell Farm; -9 Upgrade Chip p1 |
| DUDOFVR | 100 | 3,656 | 598 | Eng3/0 | 1,850 | - | 0 | 10,382 | 5,375 | -390 Sell Eng; -322 Place Boom; -319 Upgrade Boom p1; -316 Upgrade Boom p1; -307 Upgrade Boom p1; -298 Upgrade Boom p1; -281 Upgrade Boom p0; -273 Upgrade Boom p0 |
| DUDOHXT | 126 | 1,499 | 4,325 | Tack4/2 Vill2/4 Tack3/0 Tack3/0 Tack3/0 Tack3/0 Tack3/2 Tack3/2 Tack3/2 Tack3/2 Tack4/2 Tack3/2 Tack0/0 Tack3/2 Tack3/2 Tack3/2 Vill2/4 Tack3/2 Tack3/2 Tack3/2  ... | 209,325 | - | 0 | 50,160 | 209,325 | nothing |
| DUDOKEW | 44 | 4,017 | 2,103 | Super2/3 Super1/2 Super1/2 Super1/2 Super1/2 Super1/2 Ninja2/3 Ninja4/2 Ninja2/3 Glue2/3 | 63,445 | - | 0 | 27,671 | 69,045 | -221 Place Super; -199 Upgrade Super p0; -188 Upgrade Super p1; -180 Upgrade Super p1 |
| DUDOKRY | 103 | 20,702 | 0 | App2/4 App2/4 App2/4 App2/4 App2/4 App2/4 App2/4 Sniper4/2 Sniper4/2 Sniper4/2 Sniper4/2 Sniper4/2 Sniper4/2 Sniper4/2 Sniper4/2 Sniper4/2 Sniper4/2 Sniper4/2 S ... | 849,900 | - | 0 | 20,702 | 849,900 | nothing |
| DUDOPGU | 61 | 137 | 982 | Bucc1/1 Farmer0/0 Bucc1/3 Farm1/4 Bucc0/1 Ace3/1 | 9,251 | Farm1/4 | 11,000 | 22,189 | 9,251 | -1069 Sell Bucc; -1014 Upgrade Bucc p1; -931 Upgrade Bucc p1; -525 Power TrackPower_LightningBolts |
| DUDOXOR | 32 | 523 | 411 | Farmer0/0 Ace3/2 Farm2/4 | 4,201 | Farm2/4 | 12,200 | 17,347 | 8,651 | -1007 Place Chip; -937 Power TrackPower_LightningBolts; -752 Upgrade Chip p0; -735 Upgrade Chip p0; -578 Upgrade Chip p1; -572 Upgrade Chip p1; -552 Upgrade Chip p1; -448 Power TowerPower_DamageBoost; -359 Place Ace |
| DUEFLUO | 146 | 2,466 | 570 | Sniper2/4 Sniper0/4 Sniper0/4 Sniper0/4 Sniper0/3 Sniper0/0 Sniper0/0 Sniper0/0 | 47,750 | - | 0 | 8,874 | 42,070 | -646 Place Sniper; -484 Place Tack; -463 Upgrade Tack p1; -454 Upgrade Tack p1; -444 Upgrade Tack p1; -320 Sell Sniper; -293 Upgrade Tack p1; -199 Sell Tack; -176 Place Tack; -158 Upgrade Tack p1; -151 Upgrade Tack p1; -143 Upgrade Tack p1 (+2) |
| DUEKAPK | 74 | 728 | 562 | Sub4/0 Sub0/1 | 5,350 | - | 0 | 7,046 | 6,350 | -971 Power EconomyPower_SuperEcoBoost; -603 Place Chip; -228 Sell Chip; -215 Upgrade Sub p1; -119 Power TrackPower_MonkeyAcid |
| DUEKBFO | 61 | 2,177 | 616 | Farmer0/0 Dart0/3 Dart0/3 Farm1/3 Dart4/0 Dart0/3 Dart0/0 | 6,006 | Farm1/3 | 6,440 | 15,552 | 6,506 | -327 Upgrade Dart p0; -317 Upgrade Dart p0; -196 Upgrade Dart p0; -185 Upgrade Dart p0; -78 Power TowerPower_DamageBoost |
| DUEKFFT | 11 | 9 | 1,101 | Vill0/2 Super2/2 Eng0/0 Super0/1 | 13,900 | - | 0 | 12,400 | 17,100 | -714 Upgrade Super p1; -348 Upgrade Super p0 |
| DUEKFRG | 83 | 347 | 328 | Farm2/0 Farmer0/0 App2/0 Chip0/0 Farm2/0 Farm0/0 | 2,501 | Farm2/0 Farm2/0 Farm0/0 | 5,680 | 9,718 | 6,601 | -809 Place App; -716 Upgrade App p1; -377 Place App; -294 Sell Farm; -273 Upgrade App p0; -266 Upgrade App p0; -196 Place App; -165 Upgrade App p1; -135 Upgrade App p0; -27 Place App |
| DUEKHHY | 32 | 1,450 | 650 | Bucc3/2 Sniper1/4 Sniper1/2 Bucc3/1 | 18,710 | - | 0 | 8,765 | 15,220 | -558 Upgrade Bucc p1; -339 Place Bucc; -286 Sell Sniper; -253 Upgrade Bucc p1; -221 Upgrade Bucc p0; -218 Upgrade Bucc p0; -189 Upgrade Bucc p0; -172 Upgrade Bucc p1; -93 Place Bucc; -60 Upgrade Bucc p0; -52 Upgrade Bucc p0; -45 Upgrade Bucc p0 (+2) |
| DUEKKVK | 35 | 1,113 | 415 | Farm2/0 Ace1/0 Chip0/0 Farmer0/0 Chip0/0 Farm2/0 Farm1/0 Chip0/0 | 3,151 | Farm2/0 Farm2/0 Farm1/0 | 6,000 | 11,786 | 4,901 | -722 Upgrade Chip p0; -715 Upgrade Chip p0; -654 Upgrade Ace p0; -427 Power TowerPower_DamageBoost; -161 Upgrade Farm p0; -119 Place Chip |
| DUEKUCB | 7 | 3,398 | 898 | Bucc3/2 Farmer0/0 Farmer0/0 Farmer0/0 Chip2/3 Farm0/4 Bucc3/1 Bucc0/0 Farm0/3 | 10,763 | Farm0/4 Farm0/3 | 16,800 | 30,299 | 22,163 | -1090 Place Chip; -1028 Upgrade Chip p0; -1006 Upgrade Chip p0; -981 Upgrade Chip p1; -963 Upgrade Chip p1; -650 Sell Chip; -627 Upgrade Chip p0; -538 Place Chip; -471 Power TowerPower_DamageBoost; -375 Upgrade Chip p1; -358 Upgrade Chip p1; -330 Upgrade Chip p0 (+3) |
| DUEKWXS | 98 | 21,058 | 10,683 | Vill2/4 Eng4/0 Eng3/0 Eng3/0 Eng3/0 Eng0/0 Super1/2 Vill4/2 Eng3/0 Eng3/0 Eng3/0 Eng3/0 Eng3/0 Eng3/0 Eng3/0 Eng3/0 Super3/2 Vill0/0 Super4/2 Eng2/4 Eng2/4 Eng2 ... | 476,450 | - | 0 | 141,247 | 476,450 | -746 Sell Super; -665 Place Super; -658 Upgrade Super p1; -656 Upgrade Super p1; -653 Upgrade Super p1; -651 Upgrade Super p1; -461 Sell Super; -451 Place Super; -438 Upgrade Super p1; -437 Upgrade Super p1; -435 Upgrade Super p1; -432 Upgrade Super p1 |
| DVVBELU | 97 | 608 | 801 | Farmer0/0 Farm3/0 Farm3/0 Spike2/2 Eng4/0 Eng0/0 | 8,851 | Farm3/0 Farm3/0 | 9,920 | 19,538 | 10,251 | -702 Upgrade Eng p0; -634 Power TrackPower_LightningBolts; -599 Upgrade Eng p0; -596 Upgrade Eng p0; -394 Power TrackPower_LightningBolts |
| DVVHYXB | 137 | 249 | 427 | Bucc2/2 Farmer0/0 Farm2/0 Bucc2/2 Bucc2/2 Farm2/0 Farmer0/0 App2/2 Farm1/0 Bucc2/2 Bucc0/1 | 11,222 | Farm2/0 Farm2/0 Farm1/0 | 6,000 | 11,051 | 11,802 | -528 Upgrade Bucc p0; -446 Power TrackPower_LightningBolts; -174 Power TrackPower_LightningBolts; -51 Upgrade Bucc p0 |
| DVVSOSF | 75 | 4,174 | 1,119 | Farmer0/0 Dart4/0 Dart4/0 Farm1/4 Dart3/0 Dart2/3 Dart2/3 Dart2/3 Dart2/3 Dart0/0 Dart2/3 Farm2/4 Dart2/3 Dart4/0 Farm3/0 | 17,111 | Farm1/4 Farm2/4 Farm3/0 | 28,160 | 44,922 | 21,506 | -365 Place Dart; -330 Upgrade Dart p0; -320 Upgrade Dart p0; -310 Upgrade Dart p0; -302 Upgrade Dart p0; -243 Upgrade Dart p1; -232 Upgrade Dart p1; -225 Upgrade Dart p1; -209 Upgrade Dart p0; -203 Upgrade Dart p0; -170 Power TrackPower_LightningBolts; -48 Place Dart (+2) |
| DVVUYFX | 88 | 2,411 | 397 | Boom2/3 Farmer0/0 Chip2/1 Boom4/0 Farm0/4 | 9,901 | Farm0/4 | 10,680 | 17,553 | 14,351 | -433 Upgrade Chip p0; -401 Upgrade Chip p1; -310 Power TowerPower_DamageBoost |

Loser at t1: lives 74 (7-146); cash 1,499 (9-21,058); income 607 (0-10,683); defence value 11,222 (1,850-849,900); farm sale 6,000 (0-28,160); all-in money 17,347 (4,737-141,247) (income counted for 11.2 payouts); defence value added t1..T 1,750 (-6,675-13,900); all-in money / winner's package cost 211 (39-2,925) %; actions t1..T 6 (0-19); with no action 3; with a sale 13; with a power 12.

## 4. The winner's own safety

| match | winner lives at t1 | at T | lost in W | loser's sends in W | their cost | their RBE | sets |
|---|---|---|---|---|---|---|---|
| DUAATBU | 113 | 113 | 0 | 0 | 0 | 0 | - |
| DUAFLPX | 146 | 146 | 0 | 3 | 4,500 | 1,848 | 3x MOABGroup1 |
| DUAGFDM | 109 | 107 | 2 | 0 | 0 | 0 | - |
| DUDOBVS | 150 | 150 | 0 | 0 | 0 | 0 | - |
| DUDODGR | 133 | 133 | 0 | 0 | 0 | 0 | - |
| DUDODGU | 65 | 51 | 14 | 0 | 0 | 0 | - |
| DUDOFVR | 149 | 123 | 26 | 1 | 198 | 15 | 1x PinkGroup1 camo |
| DUDOHXT | 86 | 86 | 0 | 0 | 0 | 0 | - |
| DUDOKEW | 150 | 150 | 0 | 0 | 0 | 0 | - |
| DUDOKRY | 82 | 82 | 0 | 4 | 40,000 | 66,624 | 4x ZOMGGroup1 |
| DUDOPGU | 55 | 55 | 0 | 0 | 0 | 0 | - |
| DUDOXOR | 67 | 67 | 0 | 0 | 0 | 0 | - |
| DUEFLUO | 150 | 150 | 0 | 0 | 0 | 0 | - |
| DUEKAPK | 150 | 150 | 0 | 0 | 0 | 0 | - |
| DUEKBFO | 56 | 56 | 0 | 0 | 0 | 0 | - |
| DUEKFFT | 53 | 53 | 0 | 0 | 0 | 0 | - |
| DUEKFRG | 148 | 148 | 0 | 0 | 0 | 0 | - |
| DUEKHHY | 135 | 135 | 5 | 0 | 0 | 0 | - |
| DUEKKVK | 127 | 127 | 0 | 0 | 0 | 0 | - |
| DUEKUCB | 121 | 121 | 0 | 0 | 0 | 0 | - |
| DUEKWXS | 31 | 31 | 0 | 0 | 0 | 0 | - |
| DVVBELU | 55 | 55 | 0 | 0 | 0 | 0 | - |
| DVVHYXB | 150 | 150 | 0 | 0 | 0 | 0 | - |
| DVVSOSF | 57 | 57 | 7 | 0 | 0 | 0 | - |
| DVVUYFX | 150 | 150 | 0 | 0 | 0 | 0 | - |

Winner lives at T 121 (31-150); lost in W 0 (0-26); loser sent in W in 3 of 25; cost 4,500 (198-40,000).

## 5. Send bursts over a third of the sender's cash + one payout

A burst: one player's sends less than 180 ticks apart. Failed: the receiver is not dead within 1200 ticks of its first send. Lives: the receiver's lives at the first send minus his lowest in the next 1200 ticks (the round's own bloons included). Income rank: 1 when the sender's income is at least the receiver's, at the first send and 1200 ticks later.

| band | bursts | failed | killed | failed: cost | failed: cost / (cash+payout) % | failed: lives taken | failed: took 0 lives | failed: rank 1->1 / 1->2 / 2->1 / 2->2 | killed: cost |
|---|---|---|---|---|---|---|---|---|---|
| 1-6 | 103 | 103 | 0 | 450 (92-6,801) | 71 (quartiles 47-125) | 0 (0-76) | 55 | 66 / 4 / 11 / 22 | - |
| 7-12 | 125 | 122 | 3 | 968 (180-5,783) | 96 (quartiles 50-131) | 0 (0-67) | 78 | 62 / 5 / 20 / 35 | 3,105 (2,532-4,320) |
| 13+ | 269 | 244 | 25 | 2,605 (375-200,000) | 72 (quartiles 50-103) | 0 (0-124) | 213 | 107 / 12 / 21 / 104 | 4,620 (600-30,000) |

## 6. By round band: the cheapest package that killed

| band | kills | package cost | cheapest: match, cost, sets, RBE | loser defence value then | loser lives then |
|---|---|---|---|---|---|
| 1-6 | 0 | - | - | - | - |
| 7-12 | 3 | 3,105 (2,532-4,614) | DUEKKVK, 2,532, 18x PinkGroup1, 10x YellowGroup1, 1x LeadSpaced1 regrow, 516 | 3,151 (band 3,151 (2,501-5,350)) | 35 |
| 13+ | 22 | 7,911 (600-100,000) | DVVUYFX, 600, 3x LeadGroup1, 276 | 9,901 (band 13,250 (1,850-849,900)) | 88 |

## 7. The conditions of `react.kill`, at t1 of each recorded kill (the winner in the bot's chair)

| condition (code) | constant | records: met at t1 | how counted |
|---|---|---|---|
| checked only when the think's defence fork holds as is: the fork of the next HOLD_TICKS loses lost lives with lost x DEFEND_MARGIN <= plan.spare(lives) = (lives-75)//3, 0 at or below 75 (player.py:486, react.py:408-431, plan.py:83) | HOLD_TICKS 1200, DEFEND_MARGIN 1.25, HALF_LIVES 75, BUFFER_RUSHES 3 | 23 of 25 | the winner's recorded lives lost in [t1, t1+1200] x 1.25 <= spare(his lives at t1) |
| checked every think, THINK_TICKS apart, no kill stream under way (player.py:38, 486, 494) | THINK_TICKS 60 | - | not a property of the record |
| a candidate exists: one bloon set x n (plain/camo/regrow) + Bloon Boost whose RBE >= his lives x KILL_MARGIN, paid by our cash + every tower's sale, n capped by the queue within RUSH_TICKS (react.py:575-582, 505-537, 540-552) | KILL_MARGIN 1.25, RUSH_TICKS 3600, RUSH_N 3 | 25 of 25 | the plain one-set stream of the send table that the winner's cash + all tower sales at t1 buy (queue cap) has RBE >= 1.25 x the loser's lives at t1 |
| (same bound, the recorded package) RBE sent >= his lives x KILL_MARGIN | KILL_MARGIN 1.25 | 25 of 25 | the RBE of the winner's sends in W >= 1.25 x the loser's lives at t1 |
| one bloon set per kill (rushes: each candidate is one set repeated) (react.py:521-532) | - | 10 of 25 | the winner's sends in W are of one bloonset |
| our money: the first forks sell every tower (funds()[-1], react.py:717-720); a kill with less sold (nothing, then the farms) is taken first, with the same bloon set as many as cash + that level's sales pay and RBE >= need (react.py:747-754) | - | 25 (cash) / 25 (cash + farms) | the plain one-set stream the winner's cash at t1 (then cash + his farms' sale) buys has RBE >= 1.25 x the loser's lives |
| (the recorded package) paid without selling defence | - | 6 (cash + one payout) / 16 (cash + farm sale) | the package cost <= the winner's cash + one payout at t1, or <= his cash + his farms' sale value |
| the first send lands KILL_LAG + DELAY_TICKS after the decision; start now or at the next round's start (react.py:44, 155, 672-673) | KILL_LAG 450, DELAY_TICKS 9 | 23 of 25 | T - t1 >= 459 (the recorded package ran at least that long before the death) |
| fork damage on his board as it stands >= his lives x KILL_MARGIN, his defensive powers used when sent bloons are on his track (react.py:720, 734-736, 213-218) | KILL_MARGIN 1.25 | - | records show damage only up to his lives (1.0x); the 0.25 above is not in a record |
| damage still >= need after his all-in: his cash + income of KILL_LAG+RUSH_TICKS ticks + farm sales spent on his answer list (react.py:700-702, 777-806) | 4050 ticks | 6 of 25 | proxy only: the loser's all-in money at t1 < the winner's package cost (the fork itself is not run); his all-in money counts 11.2 payouts of income, the recorded T - t1 is 839 (88-1,196) ticks; the defence value he really added t1..T 1,750 (-6,675-13,900) against all-in money 17,347 (4,737-141,247) |
| his counter-rush: the one-set stream his cash buys with RBE x DEFEND_MARGIN >= our lives that takes most lives from our board after the kill's sales is sent at us from decision + DELAY_TICKS, ours lands from decision + KILL_LAG + DELAY_TICKS; with everything sold our board is empty (react.py:614-622, 155-157, 710-711) | DEFEND_MARGIN 1.25, head start 450 ticks | 24 of 25 had such a counter in cash | the plain one-set stream the loser's cash at t1 buys has RBE x 1.25 >= the winner's lives at t1 (then the race is forked) |
| race: he has lost need before we have lost our lives / DEFEND_MARGIN, we buy nothing (react.py:707-715, 220) | DEFEND_MARGIN 1.25 | 25 of 25 | recorded: the winner's lives lost in W x 1.25 < his lives at t1; the loser sent anything in W in 3 of 25 |
| a candidate is forked only when its inputs moved (_open), at most KILL_N a think (react.py:592-611, 662) | KILL_N 3, KILL_AHEAD 2.0 | - | not a property of the record |
| the kill goes on only while stands(): the rest of the stream, forked with nothing bought, still kills (react.py:566-572, player.py:470) | KILL_MARGIN 1.25 | - | not a property of the record |

Per kill (1 = met): hold / candidate (all sold) / candidate (cash) / candidate (cash + farms) / package RBE / one set / package paid by cash + farms / lag / all-in proxy / counter in his cash / race; the bot's best stream at t1 (all sold); his counter stream at t1; the round's own RBE.

| match | lives W/L at t1 | hold | cand all | cand cash | cand farms | RBE | one set | paid c+f | lag | all-in | counter | race | bot stream (RBE) | his counter (RBE) | round RBE |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| DUAATBU | 113/7 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 0 | 0 | 1 | 1 | 15x ZOMGGroup1 (249,840) | 1x BFBSpaced1 (3,164) | 8,660 |
| DUAFLPX | 146/52 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 10x BFBSpaced1 (31,640) | 7x BlackSpaced1 (231) | 1,986 |
| DUAGFDM | 109/31 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 0 | 1 | 1 | 12x BFBSpaced1 (37,968) | 15x ZebraSpaced1 (1,035) | 1,986 |
| DUDOBVS | 150/74 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 0 | 1 | 1 | 82x ZebraGroup1 (5,658) | 24x BlackSpaced1 (792) | 545 |
| DUDODGR | 133/19 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 13x BFBSpaced1 (41,132) | 18x ZebraSpaced1 (1,242) | 1,986 |
| DUDODGU | 65/108 | 0 | 1 | 1 | 1 | 1 | 0 | 0 | 1 | 0 | 1 | 1 | 74x ZebraGroup1 (5,106) | 21x BlackSpaced1 (693) | 545 |
| DUDOFVR | 149/100 | 0 | 1 | 1 | 1 | 1 | 0 | 0 | 1 | 0 | 1 | 1 | 37x ZebraSpaced1 (2,553) | 29x ZebraSpaced1 (2,001) | 124 |
| DUDOHXT | 86/126 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 60x ZOMGGroup1 (999,360) | 24x BlackSpaced1 (792) | 8,660 |
| DUDOKEW | 150/44 | 1 | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 0 | 1 | 1 | 3x BFBSpaced1 (9,492) | 1x BFBSpaced1 (3,164) | 4,771 |
| DUDOKRY | 82/103 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 60x ZOMGGroup1 (999,360) | 2x ZOMGSpaced1 (33,312) | 16,656 |
| DUDOPGU | 55/61 | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 1 | 0 | 1 | 1 | 52x LeadGroup1 (4,784) | 1x ZebraSpaced1 (69) | 160 |
| DUDOXOR | 67/32 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 0 | 1 | 1 | 102x ZebraGroup1 (7,038) | 4x ZebraSpaced1 (276) | 460 |
| DUEFLUO | 150/146 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 7x BFBSpaced1 (22,148) | 19x ZebraSpaced1 (1,311) | 2,040 |
| DUEKAPK | 150/74 | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 1 | 0 | 1 | 1 | 143x YellowGroup1 (2,860) | 12x BlackSpaced1 (396) | 130 |
| DUEKBFO | 56/61 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 0 | 1 | 1 | 69x ZebraGroup1 (4,761) | 17x ZebraSpaced1 (1,173) | 124 |
| DUEKFFT | 53/11 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 1 | 60x LeadGroup1 (5,520) | - | 685 |
| DUEKFRG | 148/83 | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 1 | 0 | 1 | 1 | 81x YellowGroup1 (1,620) | 5x BlackSpaced1 (165) | 91 |
| DUEKHHY | 135/32 | 1 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 1 | 1 | 12x MOABSpaced1 (7,392) | 24x BlackSpaced1 (792) | 685 |
| DUEKKVK | 127/35 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 0 | 1 | 1 | 143x YellowGroup1 (2,860) | 18x BlackSpaced1 (594) | 101 |
| DUEKUCB | 121/7 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 0 | 1 | 1 | 12x MOABSpaced1 (7,392) | 27x ZebraSpaced1 (1,863) | 685 |
| DUEKWXS | 31/98 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 39x ZOMGGroup1 (649,584) | 2x ZOMGSpaced1 (33,312) | 24,444 |
| DVVBELU | 55/97 | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 1 | 0 | 1 | 1 | 66x ZebraGroup1 (4,554) | 10x BlackSpaced1 (330) | 545 |
| DVVHYXB | 150/137 | 1 | 1 | 1 | 1 | 1 | 0 | 0 | 1 | 1 | 1 | 1 | 53x ZebraGroup1 (3,657) | 4x BlackSpaced1 (132) | 124 |
| DVVSOSF | 57/75 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 0 | 1 | 1 | 8x ZOMGSpaced1 (133,248) | 1x BFBSpaced1 (3,164) | 4,771 |
| DVVUYFX | 150/88 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 12x MOABSpaced1 (7,392) | 19x ZebraSpaced1 (1,311) | 685 |

Met together (hold, candidate, lag, recorded race): 21 of 25. Also with a cash-only candidate: 21; with the package paid by cash + farm sale: 15; with one set: 9; with the all-in proxy: 6; with one set and the all-in proxy: 5.

## What the records do not show

- The damage a package would do beyond the loser's lives (the 1.25 margin), and the damage on the board `react._all_in` would give him: no fork is run here.
- Which lives were taken by the sends and which by the round's own bloons: the record's `lives` timeline has no source per life lost.
- Sends issued before W that were still on the track at T (6 kills have no winner send in W; their last sends are listed in table 2).
- The 4 records without a death (one disconnect, three surrenders).
- What a counter-rush would have done: the losers sent in W in 3 of 25 kills; the race column is the recorded one, not the bot's fork (his counter from decision + 9 ticks, our sends from decision + 459, everything sold in the first fork).
- Powers: the records' loadouts hold powers the bot does not have (Sell Freeze, Knock Out, Eco Choke, Lightning Bolts, Damage Boost, Improved/Super Boost and others); the plain `BloonPower_Boost` was used in no W.
- Tower values are game-data prices (no placement discounts or Village price changes); farm sale values omit bank balances.
