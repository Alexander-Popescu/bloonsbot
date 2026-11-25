# Opening facts of the recorded pro matches, rounds 1-6 (2026-11-25)

Records: every record of `real_matches_v20` (109 matches, all room ZOMG, rulesets Default 100, PlayWithFire 9; 216 seats used). Written by `tools/opening_facts.py --out`. Record fields only (`actions`, `series`, `rounds`, `players`, `result`, `modified_client`); no engine. Ticks are record ticks (60 a second).

Cutoffs:

- Seats left out: a seat with a `modified_client` entry, or whose `series` cash exceeds 10,000 before its round 2 start: 2 (DUDEDAG/0 (PlayWithFire: cash 59,850 before round 2); DUEKSOE/0 (Default: modified client: tick 93: MonkeyApprentice path 0 tier 5 (the game has 4); tick 93: MonkeyApprentice path 1 tier 5 (the game has 4))). Their opponents are kept.
- Opponent powers: a seat's data stops at the tick its opponent first activates a `SabotagePower_*` or `BloonPower_*` power. 128 of 216 seats have such a tick; in 84 of them it falls before the end of round 6 (those seats have no round-end data from that round on; their purchases before the tick are kept). Cut powers: SabotagePower_EcoChoke 65, BloonPower_JamPacked 13, SabotagePower_KnockOut 12, BloonPower_QuickShot 9, SabotagePower_SellFreeze 7, BloonPower_CamoRegrowEfficiency 5, SabotagePower_TeamTowerStun 4, SabotagePower_PriceGouge 3, SabotagePower_DeactivatedAbilities 3, BloonPower_SuperBoost 3, BloonPower_ImprovedBoost 1, BloonPower_UpgradeBloons 1, SabotagePower_Cripple 1, SabotagePower_PowerLock 1.
- A round's end: the tick before the seat's next round start (`rounds[].start[seat]`); cash, income and lives: the last `series` sample at or before it. Income is one eco payout (bananas not included). A round with no next round start has no end data.
- A purchase's round: the action's `r`; actions before round 1 (`r` 0) count as round 1 with negative ticks into it. Ticks into the round: the action tick minus that round's start.
- Prices: game-data prices of the record's ruleset (`reference.tower_value`): a placement is the base cost, an upgrade the tier's price; a sale is shown with minus its sale value (value x SellPriceModifier).
- Farm: `BananaFarm` or `MonkeyBank` (`reference.ECO_TOWERS`). `MonkeyFarmer` (the banana collector) counts as neither a farm nor defence. Defence cost: the game-data value of every other tower on the board. Farm sale value: farm values x SellPriceModifier. Farm tier: the higher of its two paths; 'farm tiers (sum)': both paths summed over all farms.
- Opening group (first purchase): the seat's first `PlaceTower` other than the Farmer, or its first send with eco > 0, whichever comes first: farm / defence / eco. 'none': neither before the cut or round 7.
- Sends: every `SendBloons` of the seat (all sends carry eco in these rulesets), count and `cost`.
- Medians are shown as median (min-max) over the seats with data.

## 1. Per seat, rounds 1-6

Purchases: `round+ticks into round type price`; upgrades as `type p1/p2` after the upgrade. Sends: per round `count/cost`. Ends: per round `cash/income/lives`.

| match | seat | map | loadout | won | cut (tick, power) | purchases | sends r1..r6 | ends r1..r6 |
|---|---|---|---|---|---|---|---|---|
| DUAATBU | 0 | frozen_river | Farm Spike Glue | L | (697, 'SabotagePower_EcoChoke') | 1-68 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUAATBU | 1 | frozen_river | Eng Farm Heli | W | - | 1-247 Farmer 1; 1+134 Eng 450; 2+156 Farm 1,100; 2+590 Farm1/0 400; 3+258 Eng1/0 500; 3+616 Eng2/0 350; 4+1086 Farm2/0 1,500; 5+730 Farm 1,100; 5+794 Farm1/0 400; 6+800 Farm2/0 1,500; | 0/0 8/200 5/125 8/336 0/0 0/0 | 950/250/150 471/354/150 660/363/150 107/377/150 156/387/150 476/387/150 |
| DUAFLPX | 0 | frozen_river | App Farm Cobra | L | (615, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUAFLPX | 1 | frozen_river | Farm Eng Heli | W | (1763, 'SabotagePower_PriceGouge') | 1-35 Eng 450; 1+662 Farmer 1; 2+113 Farm 1,100; | 0/0 4/100 0/0 0/0 0/0 0/0 | 950/250/150 - - - - - |
| DUAGFDM | 0 | battle_sands | App Farm Cobra | L | (606, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUAGFDM | 1 | battle_sands | Dart Farm Super | W | (4870, 'SabotagePower_PriceGouge') | 1-296 Farmer 1; 1+438 Farm 1,100; 1+799 Dart 200; 1+852 Dart0/1 140; 2+90 Farm1/0 400; 2+447 Dart0/2 170; 3+518 Dart0/3 475; 3+794 Dart 200; | 0/0 15/375 2/50 4/168 0/0 0/0 | 330/250/149 627/264/149 857/267/149 - - - |
| DUAXCUA | 0 | interchange | Dartling Cobra Boom | L | - | 1+60 Dartling 750; 2+456 Dartling0/1 850; 3+569 Cobra 425; 4+626 Cobra1/0 400; 4+1308 Cobra 425; 5+121 Cobra1/0 400; 5+976 Cobra 425; 5+981 Cobra1/0 400; 6+862 Cobra 425; 6+966 Cobra1/0 400; | 0/0 12/300 3/75 5/210 0/0 0/0 | 650/250/150 8/262/150 298/265/150 775/274/150 21/274/150 371/274/150 |
| DUAXCUA | 1 | interchange | Farm App Super | W | (606, 'SabotagePower_EcoChoke') | 1-254 Farmer 1; 1-196 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDDXBF | 0 | water_hazard | Sniper Bucc Ace | L | (22709, 'SabotagePower_SellFreeze') | 1+1182 Bucc 450; 1+1291 Bucc0/1 600; 4+618 Bucc1/1 400; 5+1077 Bucc 450; | 0/0 26/650 20/500 37/1,537 24/1,008 40/2,382 | 600/250/150 1,031/275/150 1,394/295/150 769/356/138 959/426/130 720/512/123 |
| DUDDXBF | 1 | water_hazard | Cobra Dartling Heli | W | - | 1+985 Heli 1,200; 2+766 Cobra 425; 2+846 Cobra1/0 400; 3+488 Cobra 425; 4+68 Cobra1/0 400; 5+56 Heli1/0 900; 5+549 Heli2/0 250; 5+902 Cobra 425; 5+1127 Cobra1/0 400; 6+668 Cobra 425; 6+1000 Cobra1/0 400; 6+1375 Cobra 425; | 0/0 18/450 8/200 11/462 0/0 5/300 | 450/250/150 6/266/150 212/276/150 846/295/150 200/295/150 319/343/150 |
| DUDEDAG | 1 | volcano | App Farm Chip | W | - | 1+17 App 500; 1+639 Farmer 1; 2+169 Farm 1,100; 2+421 App1/0 200; 2+952 Farm1/0 400; 3+301 App1/1 250; 4+452 App2/1 1,200; 5+592 Farm2/0 1,500; 6+1005 Farm 1,100; 6+1044 Farm1/0 400; | 0/0 0/0 0/0 0/0 0/0 0/0 | 1,150/250/150 320/250/150 1,000/250/133 980/250/127 545/275/126 290/275/126 |
| DUDLYPA | 0 | offside | Dartling Farm Glue | W | - | 1+366 Farmer 1; 1+433 Farm 1,100; 1+1108 Farm1/0 400; 2+642 Dartling 750; 3+558 Dartling0/1 850; 4+492 Farm2/0 1,500; 4+1504 Farm 1,100; 5+135 Farm1/0 400; 5+644 Dartling 750; 6+8 Dartling0/1 850; 6+746 Farm2/0 1,500; | 0/0 0/0 0/0 0/0 0/0 7/420 | 210/250/146 670/360/130 1,080/360/125 280/360/125 1,170/360/125 586/559/125 |
| DUDLYPA | 1 | offside | Glue Super Vill | L | - | 1+208 Glue 325; 1+234 Glue1/0 150; 1+245 Glue2/0 300; 1+445 Glue2/1 120; 2+103 Glue2/2 600; 3+674 Glue 325; 3+710 Glue1/0 150; 3+718 Glue2/0 300; 4+566 Glue2/1 120; | 0/0 23/575 16/400 39/1,638 27/1,134 38/2,280 | 755/280/150 694/372/150 665/388/150 576/455/150 1,363/501/150 875/588/150 |
| DUDOABA | 0 | sprinkler | Eng Vill Heli | L | (622, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOABA | 1 | sprinkler | Boom Dartling Cobra | W | - | 1+134 Dartling 750; 2+331 Cobra 425; 2+531 Cobra1/0 400; 3+323 Dartling0/1 850; 4+519 Cobra2/0 650; 4+1177 Cobra 425; 5+44 Cobra1/0 400; 5+453 Cobra 425; 5+734 Cobra1/0 400; | 0/0 5/125 0/0 14/588 0/0 30/1,800 | 650/250/150 719/255/150 707/255/148 408/379/148 394/379/148 4/436/148 |
| DUDOASB | 0 | yellow_brick | Farm Boom Heli | L | (13844, 'BloonPower_CamoRegrowEfficiency') | 1+929 Heli 1,200; 3+524 Farmer 1; 3+841 Farm 1,100; 4+399 Farm1/0 400; 5+508 Heli1/0 900; | 0/0 16/400 0/0 8/336 0/0 16/960 | 200/250/150 310/266/149 8/266/149 811/280/149 930/280/102 1,366/318/100 |
| DUDOASB | 1 | yellow_brick | Boom Chip Cobra | W | (671, 'SabotagePower_EcoChoke') | 1-137 Boom 400; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOBEA | 0 | offside | Farm Dartling Glue | L | - | 1-240 Farmer 1; 1+642 Dartling 750; 2+523 Farm 1,100; 2+923 Farm1/0 400; 4+788 Farm2/0 1,500; 5+35 Dartling0/1 850; 6+830 Farm 1,100; | 0/0 8/200 0/0 4/168 3/126 17/1,002 | 900/250/150 432/258/150 1,040/276/150 736/283/150 1,357/286/130 715/364/130 |
| DUDOBEA | 1 | offside | Farm Dartling Boom | W | (894, 'SabotagePower_EcoChoke') | 1-190 Farmer 1; 1+447 Farm 1,100; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOBHC | 0 | shapes | App Farm Chip | W | (609, 'SabotagePower_EcoChoke') | 1+234 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOBHC | 1 | shapes | Spike Farm Eng | L | (623, 'SabotagePower_EcoChoke') | 1-210 Eng 450; 1-95 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOBKE | 0 | sprinkler | Dartling Farm Glue | L | (605, 'SabotagePower_EcoChoke') | 1-165 Farmer 1; 1-24 sell Farmer0/0 -1; 1+189 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOBKE | 1 | sprinkler | Glue Dartling Farm | W | - | 1-35 Farmer 1; 1+132 Dartling 750; 3+366 Farm 1,100; 3+632 Farm1/0 400; 4+827 Dartling0/1 850; 5+835 Farm2/0 1,500; | 0/0 17/425 1/25 0/0 0/0 26/1,507 | 650/250/150 792/265/150 114/286/150 648/286/116 276/316/116 402/369/116 |
| DUDOBOP | 0 | indoor_pools | Bucc Mortar Bomb | L | (688, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOBOP | 1 | indoor_pools | Boom Dartling Cobra | W | (12656, 'BloonPower_QuickShot') | 1+88 Dartling 750; 2+22 Dartling0/1 850; 3+128 Dartling1/1 250; 4+359 Cobra 425; 4+433 Cobra1/0 400; 4+826 Cobra 425; 4+1139 Cobra1/0 400; 5+59 Cobra 425; 5+410 Cobra1/0 400; 5+770 Cobra 425; 5+1080 Cobra1/0 400; 6+811 Cobra 425; 6+857 Cobra1/0 400; 6+1081 Cobra 425; | 0/0 18/450 17/425 8/336 5/210 9/540 | 650/270/150 210/317/150 531/364/150 137/439/150 199/447/150 687/569/150 |
| DUDOBVS | 0 | wattle_resorts | Glue Farm Heli | L | (603, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOBVS | 1 | wattle_resorts | Eng Farm Spike | W | - | 1-265 Farmer 1; 1-170 Farmer 1; 1-85 Eng 450; 1+54 Farmer 1; 1+107 Farmer 1; 1+160 Farmer 1; 1+395 Farmer 1; 1+462 Farmer 1; 1+496 Farmer 1; 1+580 Farmer 1; 1+613 Farmer 1; 1+749 Farmer 1; 1+811 Farmer 1; 1+892 Farmer 1; 2+356 Farmer 1; 2+517 Farm 1,100; 2+773 Farm1/0 400; 3+231 Farmer 1; 3+634 Eng1/0 500; 4+981 Farmer 1; 5+412 Farm2/0 1,500; 5+479 sell Farmer0/0 -1; 5+509 sell Farmer0/0 -1; 5+589 sell Farmer0/0 -1; 5+615 sell Farmer0/0 -1; 5+630 sell Farmer0/0 -1; 5+660 sell Farmer0/0 -1; 5+675 sell Farmer0/0 -1; 5+693 sell Farmer0/0 -1; 5+711 sell Farmer0/0 -1; 5+860 Eng2/0 350; 5+913 sell Farmer0/0 -1; 5+948 sell Farmer0/0 -1; 6+94 sell Farmer0/0 -1; 6+107 sell Farmer0/0 -1; 6+173 sell Farmer0/0 -1; 6+232 sell Farmer0/0 -1; 6+897 Farm 1,100; 6+947 Farm1/0 400; | 0/0 8/200 0/0 20/840 0/0 5/300 | 950/250/150 21/258/150 607/267/150 880/301/150 383/301/150 76/331/150 |
| DUDOCEM | 0 | swamp | Glue Farm Heli | W | - | 1+373 Farm 1,100; 1+738 Farmer 1; 1+866 Farmer 1; 2+855 Heli 1,200; 3+609 Farm1/0 400; 5+138 Farm2/0 1,500; 5+913 Farm 1,100; 6+427 Farm1/0 400; | 0/0 20/500 6/150 8/336 0/0 15/900 | 670/250/150 22/264/130 302/285/130 1,374/299/130 194/299/130 402/345/130 |
| DUDOCEM | 1 | swamp | Dartling Farm Glue | L | - | 1+463 Farmer 1; 1+631 Farm 1,100; 1+1138 Farm1/0 400; 2+584 Dartling 750; 3+346 Dartling0/1 850; 4+1193 Farm2/0 1,500; 5+668 Farm 1,100; 5+951 Farmer 1; 6+50 Farm1/0 400; 6+335 Dartling1/1 250; | 0/0 1/25 0/0 0/0 0/0 4/240 | 210/250/150 678/251/130 564/260/55 329/260/55 534/260/55 1,232/288/53 |
| DUDOCSF | 0 | in_ruins | Cobra Dartling Boom | W | - | 1+431 Dartling 750; 2+610 Cobra 425; 2+636 Cobra1/0 400; 3+321 Cobra 425; 3+531 Cobra1/0 400; 4+24 Cobra 425; 4+50 Cobra1/0 400; | 0/0 8/200 5/125 0/0 0/0 0/0 | 900/250/150 491/358/150 703/363/150 - - - |
| DUDOCSF | 1 | in_ruins | Vill Farm Heli | L | (964, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDODGR | 0 | the_rift | Farm Ace Chip | L | (603, 'SabotagePower_EcoChoke') | 1-144 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDODGR | 1 | the_rift | Glue Farm Heli | W | - | 1+761 Heli 1,200; 3+313 Farm 1,100; 3+408 Farmer 1; 4+40 Farm1/0 400; 5+880 Farm2/0 1,500; 6+697 Farm 1,100; 6+957 Farm1/0 400; | 0/0 4/100 0/0 10/420 3/126 0/0 | 200/250/150 858/254/150 326/254/150 856/281/150 275/288/150 276/288/150 |
| DUDODGU | 0 | riverside | Bucc App Farm | W | (652, 'SabotagePower_EcoChoke') | 1+2 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDODGU | 1 | riverside | Farm Ace Chip | L | (15139, 'SabotagePower_SellFreeze') | 1-65 Farmer 1; 1+444 Farm 1,100; 1+1088 Farm1/0 400; 2+871 Ace 850; 4+320 Chip 600; 4+1276 Farm2/0 1,500; 5+927 Farm 1,100; 6+171 Farm1/0 400; 6+1052 Farm2/0 1,500; | 0/0 14/350 2/50 2/84 0/0 0/0 | 270/250/149 280/264/130 1,206/266/127 280/269/124 498/299/124 96/299/124 |
| DUDODKE | 0 | the_rift | Farm Chip Ace | W | - | 1+308 Farmer 1; 1+387 Farm 1,100; 1+1111 Farm1/0 400; 2+529 Ace 850; 3+83 Ace1/0 500; 3+797 Chip 600; | 0/0 0/0 0/0 0/0 0/0 0/0 | 270/250/139 350/250/112 430/250/96 - - - |
| DUDODKE | 1 | the_rift | Eng Vill Heli | L | - | 1+684 Eng 450; 2+204 Eng1/0 500; | 0/0 24/600 20/500 24/1,008 0/0 0/0 | 1,200/250/150 885/274/150 1,518/294/150 - - - |
| DUDODKT | 0 | battle_sands | Ice Farm Heli | W | (611, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDODKT | 1 | battle_sands | Dartling Cobra Boom | L | - | 1+95 Dartling 750; 2+695 Cobra 425; 2+716 Cobra1/0 400; 3+300 Cobra 425; 3+680 Cobra1/0 400; 6+167 Cobra 425; 6+191 Cobra1/0 400; 6+861 Cobra 425; 6+922 Cobra1/0 400; | 0/0 4/100 0/0 24/1,008 9/378 5/300 | 650/250/150 228/254/150 238/254/150 587/291/150 1,183/310/150 337/322/150 |
| DUDODLF | 0 | game | Dartling Cobra Boom | L | - | 1+56 Dartling 750; 1+963 Cobra 425; 2+157 Cobra1/0 400; 3+91 Cobra 425; 3+305 Cobra1/0 400; 4+144 Cobra 425; 4+465 Cobra1/0 400; 4+1188 Cobra 425; 5+10 Cobra1/0 400; 5+639 Cobra 425; 6+12 Cobra1/0 400; | 0/0 0/0 0/0 0/0 0/0 8/480 | 650/250/150 325/250/150 323/250/150 221/250/150 371/250/150 631/267/150 |
| DUDODLF | 1 | game | Vill Farm Heli | W | (635, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOEDC | 0 | yellow_brick | Farm App Chip | W | (690, 'SabotagePower_EcoChoke') | 1+0 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOEDC | 1 | yellow_brick | Farm Chip Ace | L | (15145, 'SabotagePower_SellFreeze') | 1-17 Farmer 1; 1+802 Ace 850; 2+786 Farm 1,100; 2+1058 Farm1/0 400; 4+67 Farm2/0 1,500; 4+1177 Farm 1,100; 4+1832 Farm1/0 400; 5+597 Farm2/0 1,500; 5+947 Chip 600; 6+167 Farm 1,100; 6+342 Farm1/0 400; 6+958 sell Farm2/0 -2,400; 6+963 sell Farm2/0 -2,400; 6+981 Farm1/1 250; 6+990 Farm1/2 3,500; 6+998 Farm1/3 2,800; | 0/0 5/125 9/225 18/756 0/0 10/600 | 800/250/149 378/295/149 1,635/314/147 566/545/136 1,304/545/130 137/569/130 |
| DUDOEHT | 0 | ying_yang | Bucc Cobra Mortar | L | (684, 'SabotagePower_EcoChoke') | 1-164 Bucc 450; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOEHT | 1 | ying_yang | Dartling Boom Cobra | W | (607, 'SabotagePower_EcoChoke') | 1+236 Dartling 750; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOEVY | 0 | the_rift | Glue Dartling Farm | W | - | 1+107 Dartling 750; 1+916 Farmer 1; 3+39 Farm 1,100; 3+604 Farm1/0 400; 4+1030 Farm2/0 1,500; 5+365 Dartling0/1 850; | 0/0 22/550 0/0 0/0 0/0 26/1,471 | 650/250/150 1,148/272/150 638/290/149 538/290/131 748/320/69 760/379/69 |
| DUDOEVY | 1 | the_rift | Farm Dartling Glue | L | (615, 'SabotagePower_EcoChoke') | 1-248 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOFVR | 0 | baggage_claim | Tack Vill Chip | W | (3640, 'BloonPower_QuickShot') | 1+461 Tack 360; 2+331 Tack0/1 75; 2+340 Tack0/2 175; 2+345 Tack0/3 600; 2+545 Tack1/3 210; | 0/0 25/625 21/525 1/25 0/0 0/0 | 1,040/250/150 145/275/149 574/312/149 - - - |
| DUDOFVR | 1 | baggage_claim | Boom Eng Cobra | L | - | 1-172 Eng 450; 1+132 Cobra 425; 1+736 Cobra1/0 400; 2+507 Eng1/0 500; 3+198 Cobra 425; 3+674 Eng2/0 350; 4+394 Cobra 425; 4+446 Cobra1/0 400; | 0/0 4/100 1/25 19/798 18/756 25/1,446 | 125/250/150 357/264/150 424/265/140 300/296/140 605/328/140 22/386/140 |
| DUDOGPK | 0 | swan_lake | Bucc Farm Chip | W | (7155, 'SabotagePower_KnockOut') | 1+402 Farm 1,100; 1+885 Farmer 1; 1+1159 Bucc 450; 2+453 Farm1/0 400; 3+1051 Farm2/0 1,500; 4+586 Bucc0/1 600; 5+51 Chip 600; 5+721 Bucc1/1 400; 6+222 Bucc 450; | 0/0 10/250 0/0 12/504 7/294 5/300 | 220/250/143 725/260/143 239/278/143 721/298/103 796/309/103 - |
| DUDOGPK | 1 | swan_lake | Farm Bucc Boom | L | (20285, 'SabotagePower_DeactivatedAbilities') | 1+548 Bucc 450; 1+1183 Farm 1,100; 2+130 Farmer 1; 2+619 Bucc0/1 600; 2+1174 Farm1/0 400; 4+822 Farm2/0 1,500; 4+1195 Bucc 450; 5+541 Bucc0/1 600; 6+617 Farm 1,100; 6+967 Bucc1/1 400; | 0/0 0/0 0/0 9/378 8/336 9/540 | 100/250/150 370/250/150 1,150/250/150 298/365/107 896/379/86 839/500/78 |
| DUDOHXT | 0 | yellow_brick | Tack Glue Vill | L | (604, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOHXT | 1 | yellow_brick | Vill Farm Heli | W | - | 1+103 Farmer 1; 1+332 sell Farmer0/0 -1; 1+414 Farm 1,100; 2+499 Heli 1,200; 2+806 Farm1/0 400; 3+277 Farmer 1; 4+41 Farm2/0 1,500; 4+946 Heli1/0 900; 5+181 sell Farmer0/0 -1; 5+516 Farm 1,100; 5+771 Farm1/0 400; 6+545 Farm2/0 1,500; 6+668 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | 550/250/141 18/256/130 1,267/256/130 672/256/119 496/256/112 1,292/274/94 |
| DUDOKEW | 0 | snowy_castle | Ninja Glue Super | L | (28644, 'SabotagePower_DeactivatedAbilities') | 1+679 Ninja 500; 2+457 Ninja1/0 300; 2+474 Ninja1/1 250; 2+498 Ninja2/1 250; 5+387 Ninja3/1 650; 6+672 Glue 325; 6+930 Glue1/0 150; 6+973 Glue2/0 300; | 0/0 26/650 21/525 42/1,764 21/882 15/900 | 900/250/150 507/276/150 894/295/150 816/365/150 453/434/150 619/470/150 |
| DUDOKEW | 1 | snowy_castle | Farm Boom Chip | W | - | 1-212 Farmer 1; 1-53 Farmer 1; 1+35 Farmer 1; 1+187 Boom 400; 1+387 Boom0/1 50; 1+396 Boom0/2 150; 2+766 Boom0/3 1,400; 3+918 Boom1/3 175; 4+120 Farm 1,100; 4+814 Farm1/0 400; 4+1086 Boom2/3 200; 5+857 Farm2/0 1,500; | 0/0 2/50 0/0 0/0 7/294 8/462 | 800/250/150 352/252/150 987/270/150 757/270/150 65/312/150 785/326/150 |
| DUDOKRY | 0 | farmyard | Farm Sniper App | L | - | 1+81 Farmer 1; 1+383 Farm 1,100; 1+1090 Farm1/0 400; 2+622 App 500; 2+672 App0/1 250; 3+969 Farm2/0 1,500; 4+684 App1/1 200; 5+152 App2/1 1,200; 5+923 Farm 1,100; 6+103 Farm1/0 400; | 0/0 4/100 2/50 8/336 0/0 0/0 | 270/250/150 362/254/130 80/265/130 1,168/279/103 229/279/103 1,436/297/103 |
| DUDOKRY | 1 | farmyard | Chip Farm Ace | W | - | 1+452 Farm 1,100; 1+793 Farmer 1; 1+1081 Farm1/0 400; 2+479 Ace 850; 3+989 Farm2/0 1,500; 4+594 Chip 600; 5+642 Farm 1,100; 5+645 Farm1/0 400; 6+564 Farm2/0 1,500; | 0/0 1/25 0/0 10/420 0/0 0/0 | 270/250/150 579/251/124 84/260/120 660/277/101 591/277/93 801/295/93 |
| DUDOLAO | 0 | shapes | Glue Farm Heli | W | - | 1+407 Farm 1,100; 1+555 Farmer 1; 2+936 Heli 1,200; 3+58 Farm1/0 400; 4+910 Farm2/0 1,500; 5+918 Farm 1,100; 6+401 Farm1/0 400; | 0/0 7/175 0/0 11/462 6/252 12/684 | 670/250/150 182/257/134 796/266/134 230/285/134 273/295/134 826/340/114 |
| DUDOLAO | 1 | shapes | Farm Chip Ace | L | - | 1+103 Farmer 1; 1+458 Farm 1,100; 1+1089 Farm1/0 400; 2+560 Ace 850; 4+29 Farm2/0 1,500; 4+985 Chip 600; 5+462 Farm 1,100; 5+612 Farm1/0 400; 5+864 Ace1/0 500; 6+623 Chip 600; | 0/0 0/0 0/0 0/0 0/0 3/180 | 270/250/150 600/250/125 1,280/250/118 741/262/103 127/262/97 1,249/269/75 |
| DUDOLAP | 0 | offside | Cobra Tack App | W | (7257, 'BloonPower_QuickShot') | 1-103 Cobra 425; 1+24 Cobra1/0 400; 1+892 Cobra 425; 2+10 Cobra1/0 400; 2+422 sell Cobra1/0 -660; 2+512 Tack 360; 2+567 Tack1/0 210; 2+574 Tack2/0 300; 2+871 Tack2/1 75; 2+879 Tack2/2 175; 3+554 Tack2/3 600; 4+578 Cobra 425; 4+806 Cobra1/0 400; 4+1596 Cobra 425; 5+231 Cobra1/0 400; 5+684 Cobra 425; 6+67 Cobra1/0 400; | 0/0 8/200 6/150 8/336 0/0 6/360 | 150/250/150 197/257/150 278/264/150 147/278/150 305/278/150 - |
| DUDOLAP | 1 | offside | Cobra Dartling Boom | L | (13255, 'BloonPower_JamPacked') | 1+227 Dartling 750; 2+750 Cobra 425; 2+811 Cobra1/0 400; 3+324 Cobra 425; 3+569 Cobra1/0 400; 4+145 Cobra 425; 4+222 Cobra1/0 400; 4+1543 Dartling0/1 850; 5+655 Cobra 425; 5+708 Cobra1/0 400; | 0/0 15/375 5/125 0/0 0/0 12/720 | 650/250/150 491/265/150 424/270/150 247/270/149 187/270/149 976/296/149 |
| DUDOOBH | 0 | swan_lake | Boom Cobra Dartling | L | (649, 'SabotagePower_EcoChoke') | 1+279 Dartling 750; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOOBH | 1 | swan_lake | Bucc Mortar Cobra | W | (1322, 'SabotagePower_EcoChoke') | 1-15 Bucc 450; 1+152 Cobra 425; 1+902 Cobra1/0 400; | 0/0 0/0 0/0 0/0 0/0 0/0 | 525/250/150 - - - - - |
| DUDOOTD | 0 | shallow_river | Dartling Cobra Boom | L | (4440, 'SabotagePower_KnockOut') | 1+140 Dartling 750; 2+888 Dartling0/1 850; | 0/0 20/500 21/525 15/630 0/0 0/0 | 650/250/150 110/269/150 428/290/150 - - - |
| DUDOOTD | 1 | shallow_river | Boom Bucc Cobra | W | (652, 'SabotagePower_EcoChoke') | 1+95 Bucc 450; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOOYY | 0 | the_rift | Farm Glue Dartling | L | (6500, 'BloonPower_JamPacked') | 1+368 Farmer 1; 1+403 Farm 1,100; 2+533 Dartling 750; 2+1209 Farm1/0 400; 3+633 Dartling0/1 850; 5+279 Farm2/0 1,500; | 0/0 5/125 0/0 4/168 0/0 0/0 | 360/250/149 225/255/111 320/255/92 1,379/262/92 1,025/262/92 - |
| DUDOOYY | 1 | the_rift | Boom Dartling Farm | W | - | 1+104 Dartling 750; 2+838 Farm 1,100; 2+1096 Farmer 1; 3+271 Farm1/0 400; 4+414 Dartling0/1 850; 5+335 Farm2/0 1,500; | 0/0 12/300 3/75 0/0 0/0 53/3,180 | 650/250/150 336/262/150 833/265/149 958/265/147 613/265/147 526/378/147 |
| DUDOPAW | 0 | interchange | Cobra Dartling Boom | W | - | 1+65 Dartling 750; 2+445 Dartling0/1 850; 3+554 Cobra 425; 3+876 Cobra1/0 400; | 0/0 6/150 0/0 20/840 24/1,008 10/582 | 650/250/150 160/256/150 103/256/150 446/290/150 518/327/150 971/354/150 |
| DUDOPAW | 1 | interchange | Vill Farm Heli | L | (926, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOPGU | 0 | water_hazard | Farm Ace Bucc | L | (908, 'SabotagePower_EcoChoke') | 1+143 Bucc 450; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOPGU | 1 | water_hazard | Sub Ninja Glue | W | - | 1+428 Sub 400; 2+653 Sub0/1 450; 3+205 Sub1/1 300; | 0/0 12/300 11/275 10/420 17/714 39/2,340 | 1,000/250/150 1,018/262/150 1,299/373/126 2,817/388/126 3,302/417/126 2,524/503/126 |
| DUDOPKK | 0 | ying_yang | Bucc Boom Cobra | W | - | 1-126 Bucc 450; 2+713 Cobra 425; 2+902 Cobra1/0 400; 3+207 Cobra 425; 3+258 Cobra1/0 400; 3+907 Cobra 425; 3+955 Cobra1/0 400; 4+611 Bucc0/1 600; 4+972 Bucc1/1 400; 5+925 Cobra 425; 5+976 Cobra1/0 400; 6+463 Cobra 425; 6+540 Cobra1/0 400; | 0/0 0/0 4/100 8/336 7/294 6/360 | 950/250/150 905/290/150 226/344/150 648/352/149 891/470/149 949/484/149 |
| DUDOPKK | 1 | ying_yang | Farm Bucc Boom | L | (2163, 'SabotagePower_KnockOut') | 1-157 Farmer 1; 1-109 Farmer 1; 1-11 Farmer 1; 1+29 Farmer 1; 1+452 Farm 1,100; 2+114 Farm1/0 400; 2+500 Bucc 450; | 0/0 0/0 0/0 0/0 0/0 0/0 | 360/250/150 - - - - - |
| DUDOPYX | 0 | mountain_pass | Farm Chip Boom | L | - | 1-179 Farmer 1; 1+442 Boom 400; 2+193 Boom1/0 175; 2+307 Chip 600; 3+835 Farm 1,100; 4+23 Boom2/0 200; 4+145 Farm1/0 400; 4+1226 Chip 600; 5+828 sell Chip0/0 -480; 5+843 Farm2/0 1,500; 6+466 Chip 600; | 0/0 0/0 0/0 2/84 0/0 0/0 | 1,000/250/150 975/250/150 375/250/147 274/253/124 195/253/122 775/253/118 |
| DUDOPYX | 1 | mountain_pass | Boom Dartling Cobra | W | (1409, 'SabotagePower_EcoChoke') | 1+55 Dartling 750; | 0/0 5/125 0/0 0/0 0/0 0/0 | 650/250/150 - - - - - |
| DUDORAC | 0 | interchange | Glue Vill Heli | L | (607, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDORAC | 1 | interchange | Dartling Cobra Boom | W | (611, 'SabotagePower_EcoChoke') | 1+181 Dartling 750; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOSGL | 0 | temple | Vill Farm Heli | L | (605, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOSGL | 1 | temple | Dartling Cobra Boom | W | - | 1+53 Dartling 750; 2+653 Cobra 425; 2+756 Cobra1/0 400; 3+626 Dartling0/1 850; 4+848 Cobra 425; 5+103 Cobra1/0 400; 5+690 Cobra 425; 5+833 Cobra1/0 400; | 0/0 12/300 0/0 7/294 0/0 15/864 | 650/250/150 304/262/150 51/262/150 481/274/150 243/304/150 599/338/150 |
| DUDOSKS | 0 | moon_landing | Boom Spike Glue | W | (1441, 'SabotagePower_EcoChoke') | 1+370 Boom 400; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOSKS | 1 | moon_landing | Farm App Ace | L | (829, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOSRH | 0 | zen_garden | Boom Dartling Farm | L | (5040, 'BloonPower_CamoRegrowEfficiency') | 1+123 Dartling 750; 2+61 Dartling0/1 850; 2+662 Farmer 1; 4+532 Farm 1,100; 4+1083 Farm1/0 400; 4+1246 Dartling1/1 250; | 0/0 0/0 15/375 0/0 0/0 0/0 | 650/250/150 550/250/150 709/264/150 54/265/150 - - |
| DUDOSRH | 1 | zen_garden | Boom Dartling Cobra | W | (8603, 'BloonPower_JamPacked') | 1+126 Dartling 750; 3+249 Cobra 425; 3+284 Cobra1/0 400; 4+374 Dartling0/1 850; 5+594 Cobra 425; 5+693 Cobra1/0 400; 6+245 Cobra 425; 6+373 Cobra1/0 400; | 0/0 19/475 8/200 12/504 10/420 0/0 | 650/250/150 956/271/150 484/279/150 628/300/146 564/417/146 724/417/146 |
| DUDOTXX | 0 | wattle_resorts | Boom Bucc Farm | L | - | 1-131 Bucc 450; 1+946 Farmer 1; 1+1142 Farm 1,100; 2+664 Bucc0/1 600; 3+180 Farm1/0 400; 3+571 Bucc1/1 400; 4+1202 Farm2/0 1,500; 5+552 Bucc 450; 5+1138 Farm 1,100; 6+484 Bucc0/1 600; 6+839 Farm1/0 400; 6+1210 Bucc1/1 400; | 0/0 0/0 0/0 0/0 0/0 0/0 | 1,200/250/150 370/250/150 500/250/150 180/250/150 50/250/150 190/250/150 |
| DUDOTXX | 1 | wattle_resorts | Eng Vill Heli | W | (9539, 'BloonPower_JamPacked') | 1+425 Eng 450; 1+530 Eng1/0 500; 1+923 Eng2/0 350; | 0/0 24/600 22/550 37/1,554 27/1,134 45/2,682 | 100/250/150 544/274/150 849/296/150 926/359/150 988/403/150 298/546/150 |
| DUDOUGM | 0 | park | Boom Cobra Dartling | L | - | 1+181 Dartling 750; 2+471 Dartling0/1 850; 5+7 Cobra 425; 5+647 Cobra1/0 400; 6+31 Boom 400; 6+1021 Cobra 425; 6+1053 Cobra1/0 400; | 0/0 20/500 15/375 33/1,386 0/0 0/0 | 650/250/150 98/269/150 249/285/150 86/341/150 285/341/150 984/341/150 |
| DUDOUGM | 1 | park | Farm Dartling Glue | W | (920, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOVLS | 0 | temple | Dart Farm Super | L | (990, 'SabotagePower_EcoChoke') | 1+412 Farm 1,100; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOVLS | 1 | temple | Farm Eng Spike | W | (22048, 'SabotagePower_PriceGouge') | 1-177 Farmer 1; 1+432 Farm 1,100; 1+1098 Farm1/0 400; 2+485 Eng 450; 2+833 Eng0/1 450; 3+56 Eng1/1 500; 3+275 Eng2/1 350; 4+635 Farm2/0 1,500; 5+269 Farm 1,100; 5+316 Farm1/0 400; 6+368 Eng2/2 200; 6+371 Eng2/3 550; | 0/0 8/200 0/0 7/294 0/0 29/1,740 | 270/270/144 289/318/109 1,011/358/109 1,055/370/109 1,205/370/109 1,061/440/109 |
| DUDOVMX | 0 | park | Chip Mortar Bomb | L | - | 1+18 Bomb 550; 1+146 Bomb1/0 200; 1+805 Bomb2/0 300; 3+519 Bomb3/0 700; 4+723 Chip 600; | 0/0 23/575 20/500 27/1,117 25/1,050 28/1,590 | 350/250/150 551/273/150 214/292/150 99/335/148 20/381/148 52/466/148 |
| DUDOVMX | 1 | park | Farm Dartling Glue | W | - | 1-241 Farmer 1; 1+439 Dartling 750; 2+479 Farm 1,100; 3+423 Dartling0/1 850; 4+1562 Farm1/0 400; 5+221 Farm2/0 1,500; 5+516 Dartling1/1 250; 6+249 Farm 1,100; 6+973 Farm1/0 400; | 0/0 0/0 0/0 5/210 0/0 0/0 | 650/250/150 610/250/150 747/259/138 1,748/268/138 926/268/138 1,036/268/119 |
| DUDOXAK | 0 | pinball_wizard | App Farm Chip | L | (15027, 'BloonPower_QuickShot') | 1-153 Farmer 1; 1+172 Farmer 1; 1+511 Farm 1,100; 1+1088 Farm1/0 400; 2+519 App 500; 2+589 App0/1 250; 3+1166 Farm2/0 1,500; 4+473 Chip 600; 5+353 Farm 1,100; 5+642 Farm1/0 400; 5+953 App1/1 200; 6+381 App2/1 1,200; | 0/0 0/0 0/0 7/243 0/0 0/0 | 270/250/147 450/250/130 130/250/91 717/260/69 596/260/69 835/260/48 |
| DUDOXAK | 1 | pinball_wizard | Farm Dartling Boom | W | - | 1+31 Farmer 1; 1+862 Dartling 750; 1+879 Dartling1/0 250; 3+139 Farm 1,100; 3+989 Farm1/0 400; 4+1178 Farm2/0 1,500; 5+691 Dartling1/1 850; 6+553 Farm 1,100; 6+776 Farm1/0 400; | 0/0 15/375 9/225 3/126 8/336 3/180 | 650/250/150 1,074/264/150 543/273/150 462/279/150 551/293/129 243/300/129 |
| DUDOXOR | 0 | supermonkey | Glue Farm Heli | W | - | 1+421 Farm 1,100; 1+511 Farmer 1; 2+738 Heli 1,200; 3+18 Farm1/0 400; 4+770 Farm2/0 1,500; 5+589 Farm 1,100; 5+915 Farm1/0 400; | 0/0 3/75 0/0 0/0 0/0 10/600 | 670/250/139 274/253/130 813/253/130 565/253/130 244/253/130 1,381/277/95 |
| DUDOXOR | 1 | supermonkey | Farm Chip Ace | L | - | 1-208 Farmer 1; 1+661 Farm 1,100; 2+332 Ace 850; 2+809 Farm1/0 400; 3+655 Chip 600; 4+1122 Farm2/0 1,500; 5+1018 Farm 1,100; 6+414 Farm1/0 400; 6+922 Ace1/0 500; | 0/0 4/100 0/0 0/0 0/0 7/420 | 610/250/139 390/254/120 478/254/117 174/254/117 1,356/254/116 545/271/35 |
| DUDOYHG | 0 | cards | Cobra Dartling Boom | W | (1407, 'SabotagePower_EcoChoke') | 1+318 Dartling 750; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDOYHG | 1 | cards | Farm Chip Boom | L | (14033, 'BloonPower_QuickShot') | 1-65 Farmer 1; 1+362 Boom 400; 2+119 Farm 1,100; 2+300 Boom1/0 175; 2+361 Boom2/0 200; 2+1049 Chip 600; 4+131 Chip 600; 4+1475 Farm1/0 400; 5+625 Farm2/0 1,500; 6+856 Farm 1,100; 6+957 Farm1/0 400; | 0/0 0/0 0/0 0/0 0/0 0/0 | 1,250/250/150 645/250/150 915/250/150 1,435/250/150 525/250/150 365/420/123 |
| DUDOYHT | 0 | the_rift | Boom Cobra Dartling | L | - | 1+229 Dartling 750; 2+405 Cobra 425; 2+447 Cobra1/0 400; 3+595 Dartling0/1 850; 4+1019 Cobra 425; 4+1307 Cobra1/0 400; 5+579 Cobra 425; | 0/0 12/300 3/75 19/798 12/504 19/1,140 | 650/250/150 385/291/150 393/295/150 128/327/150 382/348/150 533/393/150 |
| DUDOYHT | 1 | the_rift | Tack Vill Heli | W | (679, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUDSKFH | 0 | swan_lake | Dartling Cobra Boom | W | - | 1+71 Dartling 750; 2+85 Cobra 425; 2+151 Cobra1/0 400; 3+476 Cobra 425; 3+706 Cobra1/0 400; 5+27 Cobra 425; 5+41 Cobra1/0 400; 5+99 Cobra 425; 5+163 Cobra1/0 400; 5+788 Dartling0/1 850; 6+221 Cobra 425; 6+271 Cobra1/0 400; 6+829 Boom 400; 6+844 Boom1/0 175; | 0/0 8/200 0/0 12/504 0/0 6/360 | 650/250/150 181/256/150 301/348/150 1,458/377/150 502/478/150 502/493/150 |
| DUDSKFH | 1 | swan_lake | Bucc Farm Mortar | L | (697, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEFLSX | 0 | interchange | Farm Boom Dartling | L | - | 1+138 Dartling 750; 3+173 Dartling0/1 850; 4+1063 Farmer 1; 5+22 Farm 1,100; 5+530 Farm1/0 400; 6+999 Farm2/0 1,500; | 0/0 14/350 7/175 12/487 0/0 0/0 | 650/250/150 818/264/150 588/271/150 1,240/291/150 732/291/150 284/291/150 |
| DUEFLSX | 1 | interchange | Ace Farm Chip | W | (11304, 'BloonPower_CamoRegrowEfficiency') | 1+350 Farmer 1; 1+561 Farm 1,100; 2+580 Ace 850; 3+555 Chip 600; 3+924 Farm1/0 400; 4+597 Ace1/0 500; 5+968 Farm2/0 1,500; 6+999 Farm 1,100; | 0/0 0/0 0/0 0/0 0/0 0/0 | 300/250/150 380/250/138 400/250/113 680/250/112 110/250/112 1,280/250/112 |
| DUEFLUO | 0 | riverside | Tack App Bucc | W | (603, 'SabotagePower_EcoChoke') | 1+149 Bucc 450; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEFLUO | 1 | riverside | Tack Bucc Sniper | L | (4854, 'BloonPower_ImprovedBoost') | 1+41 Bucc 450; 1+425 Bucc0/1 600; 3+492 Bucc 450; | 0/0 22/550 19/475 32/1,344 1/42 0/0 | 350/250/150 610/271/150 502/291/150 560/340/150 - - |
| DUEFPKC | 0 | shallow_river | Dartling Farm Bomb | L | - | 1-107 Farmer 1; 1+70 Dartling 750; 3+107 Farm 1,100; 3+749 Farm1/0 400; 4+344 Dartling0/1 850; 5+861 Farm2/0 1,500; 6+961 Farm 1,100; | 0/0 12/300 0/0 9/378 6/252 10/600 | 650/250/150 1,125/262/150 567/280/127 956/295/67 386/336/67 158/360/67 |
| DUEFPKC | 1 | shallow_river | Bucc Farm Mortar | W | (610, 'SabotagePower_EcoChoke') | 1+29 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEFPWG | 0 | supermonkey | Ace Farm Chip | W | (19810, 'BloonPower_QuickShot') | 1+356 Farmer 1; 1+485 Farm 1,100; 2+283 Ace 850; 2+822 Farm1/0 400; 3+904 Chip 600; 4+1260 Farm2/0 1,500; 5+566 Farm 1,100; 5+826 Farm1/0 400; 6+449 Chip 600; | 0/0 0/0 0/0 0/0 2/84 0/0 | 610/250/143 540/250/128 620/250/118 550/250/89 203/253/89 1,179/361/89 |
| DUEFPWG | 1 | supermonkey | Boom Dartling Cobra | L | - | 1+280 Boom 400; 1+626 Cobra 425; 1+768 Cobra1/0 400; 2+164 Boom0/1 50; 2+173 Boom1/1 175; 2+226 Boom2/1 200; 2+1013 Cobra 425; 3+64 Cobra1/0 400; 4+1671 Cobra 425; 4+1707 Cobra1/0 400; 5+487 Cobra 425; 5+534 Cobra1/0 400; 5+735 Boom2/2 150; 6+58 Cobra 425; 6+109 Cobra1/0 400; 6+768 Cobra 425; 6+818 Cobra1/0 400; | 0/0 12/300 19/475 12/504 0/0 7/420 | 425/250/150 389/262/150 201/278/150 919/325/150 745/325/147 28/378/147 |
| DUEFRCA | 0 | indoor_pools | Dartling Farm Boom | L | - | 1+163 Dartling 750; 1+892 Farmer 1; 2+316 Dartling0/1 850; 3+1100 Farm 1,100; 4+896 Farm1/0 400; 5+104 Boom 400; 6+100 Boom1/0 175; 6+109 Boom2/0 200; 6+832 Boom2/1 50; 6+839 Boom2/2 150; 6+874 Boom2/3 1,400; | 0/0 19/475 0/0 11/462 0/0 0/0 | 900/250/150 387/268/150 1,169/269/150 447/288/131 1,378/288/85 446/288/83 |
| DUEFRCA | 1 | indoor_pools | Boom Farm Chip | W | (14277, 'BloonPower_CamoRegrowEfficiency') | 1+193 Boom 400; 1+552 Chip 600; 1+761 Boom1/0 175; 1+775 Boom1/1 50; 2+111 Boom2/1 200; 2+642 Boom2/2 150; 5+1129 Boom2/3 1,400; | 1/25 23/575 17/425 40/1,680 19/798 17/1,020 | 425/250/150 294/273/150 721/290/133 395/456/110 25/491/98 539/532/98 |
| DUEFRCU | 0 | snowy_castle | Bucc Boom Cobra | L | - | 1-108 Bucc 450; 1+700 Cobra 425; 1+780 Cobra1/0 400; 2+834 Bucc 450; 3+868 Bucc0/1 600; 5+707 Bucc1/1 400; 6+140 Bucc0/1 600; | 0/0 16/400 23/575 46/1,932 26/1,092 11/624 | 125/250/150 402/265/150 463/307/150 431/382/150 363/454/150 982/484/150 |
| DUEFRCU | 1 | snowy_castle | Sub Glue Super | W | (10489, 'SabotagePower_TeamTowerStun') | 1+889 Sub 400; 1+921 Sub0/1 450; 2+1131 Sub0/2 1,000; 6+257 Sub 400; | 0/0 24/600 23/575 47/1,957 25/1,050 33/1,944 | 550/250/150 4/274/147 574/297/142 513/397/142 812/469/142 495/548/142 |
| DUEFYEU | 0 | game | Farm Chip Ace | L | (3884, 'BloonPower_UpgradeBloons') | 1+500 Farm 1,100; 1+688 Farmer 1; 1+1158 Farm1/0 400; 2+720 Ace 850; 3+355 Chip 600; 3+854 Ace1/0 500; | 0/0 3/75 0/0 0/0 0/0 0/0 | 270/250/148 283/253/148 194/262/148 - - - |
| DUEFYEU | 1 | game | Cobra Tack App | W | - | 1+246 App 500; 1+666 Cobra 425; 1+755 Cobra1/0 400; 2+697 App0/1 250; 2+715 App1/1 200; 3+44 Cobra 425; 3+150 Cobra1/0 400; 4+1311 Cobra1/1 325; 5+3 Cobra1/2 400; 5+33 Cobra1/3 400; | 0/0 3/75 11/275 7/294 0/0 10/600 | 325/270/150 688/273/150 491/284/150 1,555/316/150 1,212/316/150 1,803/338/150 |
| DUEFYPH | 0 | industrial_zone | Boom Cobra Dartling | W | (8895, 'BloonPower_CamoRegrowEfficiency') | 1+61 Dartling 750; 1+776 Cobra 425; 2+588 Cobra1/0 400; 3+1021 Dartling0/1 850; 4+523 Cobra 425; 4+1149 Cobra1/0 400; 5+263 Cobra 425; 5+477 Cobra1/0 400; | 0/0 13/325 4/100 12/504 4/168 16/960 | 225/250/150 284/263/150 262/285/150 218/305/150 466/339/150 765/381/150 |
| DUEFYPH | 1 | industrial_zone | Dartling Cobra Boom | L | (604, 'SabotagePower_EcoChoke') | 1+61 Dartling 750; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKAPK | 0 | snowy_castle | Vill Sub Chip | L | (8536, 'SabotagePower_EcoChoke') | 1+615 Sub 400; 1+658 Sub0/1 450; 4+1469 Sub0/2 1,000; | 0/0 20/500 19/475 33/1,369 19/798 22/1,249 | 550/250/150 835/270/150 942/288/150 199/341/150 28/377/150 17/457/150 |
| DUEKAPK | 1 | snowy_castle | Bucc Boom Cobra | W | - | 1-109 Bucc 450; 1+112 Cobra 425; 1+743 Cobra1/0 400; 2+484 Bucc0/1 600; 3+34 Bucc1/1 400; 3+718 Cobra 425; 4+37 Cobra1/0 400; 4+825 Cobra 425; 4+1413 Cobra1/0 400; 5+523 Cobra 425; 5+612 Cobra1/0 400; 6+115 Boom 400; 6+165 Boom1/0 175; 6+304 Boom2/0 200; 6+801 Cobra 425; | 0/0 0/0 0/0 0/0 0/0 0/0 | 125/250/150 347/250/150 95/250/150 194/250/150 94/377/150 328/377/150 |
| DUEKBFO | 0 | temple | Dart Farm Super | L | (13651, 'SabotagePower_KnockOut') | 1+151 Farmer 1; 1+449 Farm 1,100; 1+921 Dart 200; 1+998 Dart0/1 140; 2+377 Farm1/0 400; 2+583 Dart0/2 170; 2+1165 Dart0/3 475; 4+416 Dart 200; 4+433 Dart0/1 140; 4+442 Dart0/2 170; 4+887 Dart0/3 475; 5+390 Farm2/0 1,500; 6+255 Farm 1,100; 6+533 Dart 200; 6+602 Dart1/0 90; 6+611 Dart2/0 160; 6+932 Dart3/0 500; | 0/0 12/300 21/525 10/386 0/0 0/0 | 330/250/149 139/262/129 891/283/120 894/299/82 949/299/82 633/299/70 |
| DUEKBFO | 1 | temple | Dart Farm Super | W | (624, 'SabotagePower_EcoChoke') | 1+39 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKCRA | 0 | shapes | App Farm Chip | W | (9470, 'BloonPower_JamPacked') | 1-52 Farmer 1; 1+518 Farm 1,100; 1+1091 Farm1/0 400; 2+209 App 500; 2+451 App0/1 250; 3+216 App1/1 200; 3+984 Farm2/0 1,500; 4+595 Chip 600; 5+374 Farm 1,100; 5+641 Farm1/0 400; 6+367 App2/1 1,200; | 0/0 0/0 0/0 0/0 0/0 0/0 | 270/250/150 769/256/149 62/256/128 1,011/256/90 819/256/88 1,191/274/88 |
| DUEKCRA | 1 | shapes | Cobra Tack Boom | L | (14481, 'SabotagePower_SellFreeze') | 1-156 Cobra 425; 1+25 Cobra1/0 400; 1+893 Tack 360; 1+1234 Tack1/0 210; 2+745 Cobra 425; 2+1174 Cobra1/0 400; 3+440 Cobra 425; 3+624 Cobra1/0 400; 4+448 Tack2/0 300; 4+650 Cobra 425; 5+27 Cobra1/0 400; 5+825 Cobra 425; 6+228 Cobra1/0 400; 6+912 Cobra 425; | 0/0 15/375 0/0 15/630 7/294 8/480 | 255/250/150 575/265/150 291/265/150 266/290/150 307/301/150 327/317/150 |
| DUEKCVV | 0 | zen_garden | Farm Dartling Boom | L | (7059, 'SabotagePower_KnockOut') | 1+434 Dartling 750; 1+830 Farmer 1; 2+369 Farmer 1; 2+522 Dartling0/1 850; 4+81 Farm 1,100; 4+914 Farm1/0 400; 5+1066 Farm2/0 1,500; 6+431 Dartling 750; | 0/0 7/175 1/25 0/0 0/0 0/0 | 650/250/150 381/257/150 1,130/258/150 782/258/142 1,736/258/130 899/496/70 |
| DUEKCVV | 1 | zen_garden | Dartling Boom Chip | W | - | 1+159 Dartling 750; 3+134 Dartling0/1 850; 5+892 Dartling 750; | 0/0 16/400 15/375 34/1,411 19/798 28/1,662 | 650/250/150 1,022/266/150 339/281/150 301/415/150 41/447/150 34/610/150 |
| DUEKDED | 0 | hydro_dam | Bucc App Cobra | L | (3652, 'SabotagePower_KnockOut') | 1+171 Cobra 425; 1+416 Cobra 425; 1+741 Cobra1/0 400; 1+1099 Cobra1/0 400; 2+710 Bucc 450; 3+210 Cobra 425; 3+332 Cobra1/0 400; | 0/0 5/125 0/0 0/0 0/0 0/0 | 0/250/150 334/255/138 - - - - |
| DUEKDED | 1 | hydro_dam | Farm Boom Bucc | W | - | 1+167 Farmer 1; 1+577 Farm 1,100; 1+1202 Farm1/0 400; 2+520 Bucc 450; 3+140 Bucc0/1 600; 4+775 Farm2/0 1,500; 5+332 Farm 1,100; 5+530 Farm1/0 400; 5+803 Bucc1/1 400; 6+390 Farm2/0 1,500; 6+607 Farmer 1; 6+1034 Farm 1,100; | 0/0 11/275 19/475 0/0 0/0 0/0 | 210/250/142 797/259/104 742/317/97 927/380/97 707/380/86 87/380/81 |
| DUEKDHC | 0 | offside | Dart Ace Farm | W | (5431, 'SabotagePower_KnockOut') | 1+17 Farmer 1; 1+583 Dart 200; 2+285 Dart0/1 140; 2+294 Dart0/2 170; 2+617 Dart0/3 475; 3+121 Farm 1,100; 3+592 Farm1/0 400; 3+862 Dart 200; 3+1013 Dart0/1 140; 3+1020 Dart0/2 170; 4+974 Dart0/3 475; | 0/0 10/250 0/0 0/0 0/0 0/0 | 1,200/250/150 1,193/260/148 83/260/148 - - - |
| DUEKDHC | 1 | offside | Dartling Boom Chip | L | - | 1+241 Dartling 750; 2+805 Chip 600; 3+1078 Dartling 750; 5+777 sell Chip0/0 -480; 5+862 Dartling0/1 850; | 0/0 13/325 20/500 24/1,008 26/1,092 21/1,242 | 650/250/150 746/263/150 340/282/150 527/334/150 156/376/150 58/428/150 |
| DUEKDTO | 0 | riverside | Eng Glue Super | L | - | 1+356 Eng 450; 1+571 Eng1/0 500; 3+346 Eng2/0 350; | 0/0 19/475 18/450 38/1,596 23/966 32/1,902 | 700/250/150 1,027/268/150 1,037/287/150 708/352/150 967/386/150 447/457/150 |
| DUEKDTO | 1 | riverside | Dartling Farm Glue | W | - | 1+203 Farmer 1; 1+593 Farm 1,100; 1+1169 Farm1/0 400; 2+622 Dartling 750; 3+554 Dartling0/1 850; 4+690 Dartling 750; 4+1247 Dartling0/1 850; 6+546 Farm2/0 1,500; | 0/0 0/0 0/0 0/0 0/0 0/0 | 210/250/150 450/250/130 530/250/81 110/250/81 1,040/379/81 916/379/81 |
| DUEKFFT | 0 | interchange | Farm Chip App | W | - | 1-37 Farmer 1; 1+438 Farm 1,100; 1+1138 App 500; 2+279 App0/1 250; 2+856 Farm1/0 400; 4+703 App1/1 200; 4+713 App2/1 1,200; 5+411 Farm2/0 1,500; | 0/0 0/0 0/0 0/0 0/0 16/942 | 110/250/150 390/250/147 1,320/250/133 1,100/250/118 710/250/118 980/288/118 |
| DUEKFFT | 1 | interchange | Eng Vill Super | L | (9693, 'SabotagePower_KnockOut') | 1+414 Eng 450; 1+475 Eng1/0 500; 1+727 Eng2/0 350; 6+522 Eng2/1 450; 6+530 Eng2/2 200; 6+540 Eng2/3 550; | 0/0 14/350 8/200 38/1,596 25/1,050 23/1,362 | 350/250/150 781/264/150 1,465/288/150 1,150/353/150 1,361/422/150 22/482/150 |
| DUEKFRG | 0 | offside | App Farm Chip | L | (9820, 'BloonPower_JamPacked') | 1+409 Farm 1,100; 1+841 Farmer 1; 1+1226 App 500; 2+167 Farm1/0 400; 2+866 App1/0 200; 3+590 Chip 600; 4+502 Farm2/0 1,500; 4+1209 Chip 600; 5+883 App2/0 1,200; 6+318 sell Chip0/0 -480; 6+374 Farm 1,100; 6+574 Farm1/0 400; | 0/0 1/25 0/0 0/0 3/126 0/0 | 170/250/142 728/251/141 1,061/251/131 576/251/104 518/286/92 896/286/83 |
| DUEKFRG | 1 | offside | Tack Cobra App | W | (1648, 'SabotagePower_EcoChoke') | 1+28 Cobra 425; 1+50 Cobra1/0 400; 1+820 Cobra 425; 1+1087 Cobra1/0 400; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKGAM | 0 | offside | Boom Farm Dartling | W | - | 1-88 Farmer 1; 1+58 Dartling 750; 2+419 sell Farmer0/0 -1; 2+515 Farm 1,100; 3+148 Farm1/0 400; 3+221 Farmer 1; 4+785 Dartling0/1 850; 5+199 Farm2/0 1,500; 6+846 Boom 400; 6+849 Boom1/0 175; 6+850 Boom2/0 200; 6+901 Boom2/1 50; 6+922 Boom2/2 150; 6+957 sell Dartling0/1 -1,280; 6+978 Boom2/3 1,400; | 0/0 5/125 8/200 0/0 17/714 16/942 | 650/250/150 300/250/150 681/272/150 1,416/272/150 652/298/150 98/357/150 |
| DUEKGAM | 1 | offside | Farm Chip Glue | L | (14471, 'BloonPower_JamPacked') | 1-1 Farmer 1; 1+452 Farm 1,100; 2+132 Chip 600; 2+763 Farm1/0 400; 3+329 Glue 325; 3+358 Glue1/0 150; 3+519 Glue2/0 300; 3+763 Glue2/1 120; 4+1441 Farm2/0 1,500; 5+569 Glue2/2 600; | 0/0 0/0 0/0 8/336 0/0 31/1,842 | 360/250/150 230/250/143 319/268/136 44/282/87 799/312/87 496/383/87 |
| DUEKGRF | 0 | temple | Boom Glue Spike | L | - | 1-37 Boom 400; 1-11 Boom0/1 50; 1+3 Boom0/2 150; 2+628 Boom1/2 175; 3+978 Boom1/3 1,400; | 0/0 24/600 22/550 20/823 23/966 36/2,125 | 1,050/250/150 1,109/272/150 246/296/150 820/352/150 1,349/392/150 1,018/477/150 |
| DUEKGRF | 1 | temple | Glue Farm Heli | W | (611, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKGSV | 0 | snowy_castle | App Farm Chip | W | - | 1+392 Farm 1,100; 1+1091 Farm1/0 400; 2+6 Farmer 1; 2+181 App 500; 2+895 Chip 600; 3+355 App1/0 200; 4+649 Farm2/0 1,500; 5+279 Farm 1,100; 5+402 Farm1/0 400; | 0/0 3/75 2/50 1/42 0/0 0/0 | 210/250/144 304/252/137 1,229/255/127 1,014/257/127 - - |
| DUEKGSV | 1 | snowy_castle | Farm Super App | L | (681, 'SabotagePower_EcoChoke') | 1+34 Farmer 1; 1+243 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKHAP | 0 | industrial_zone | Spike App Farm | L | (604, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKHAP | 1 | industrial_zone | Farm Vill Heli | W | (4825, 'SabotagePower_Cripple') | 1+429 Farm 1,100; 1+949 sell Farm0/0 -880; 1+982 Heli 1,200; 3+317 Farm 1,100; 3+567 Farm1/0 400; 3+1052 Farmer 1; 4+406 Heli1/0 900; | 0/0 0/0 0/0 0/0 0/0 0/0 | 290/250/145 1,040/250/145 533/259/143 - - - |
| DUEKHHY | 0 | hydro_dam | Cobra Bucc Boom | W | - | 1+17 Cobra 425; 1+55 Cobra1/0 400; 1+810 Bucc 450; 2+451 Bucc0/1 600; 3+62 Cobra 425; 3+286 Cobra1/0 400; 3+1172 Bucc 450; 4+188 Bucc1/1 400; 5+535 Cobra 425; 5+568 Cobra1/0 400; | 0/0 8/200 0/0 13/546 5/210 29/1,740 | 375/250/150 676/258/150 698/258/150 632/275/150 748/289/150 690/353/147 |
| DUEKHHY | 1 | hydro_dam | Bucc Sniper Chip | L | (5458, 'SabotagePower_KnockOut') | 1+686 Bucc 450; 1+761 Bucc0/1 600; 2+866 Bucc1/1 400; 4+869 Chip 600; | 0/0 24/600 23/575 30/1,260 0/0 0/0 | 600/250/150 659/274/150 950/297/150 - - - |
| DUEKHUC | 0 | farmyard | Farm App Ace | W | - | 1+503 Farm 1,100; 1+1011 Farmer 1; 1+1158 App 500; 2+139 Farm1/0 400; 2+631 App1/0 200; 4+228 App2/0 1,200; 5+537 Farm2/0 1,500; 6+672 Farm 1,100; 6+689 Farm1/0 400; | 0/0 9/225 1/25 14/588 3/126 3/180 | 110/250/150 543/259/150 1,477/260/140 1,050/296/140 621/301/140 465/308/132 |
| DUEKHUC | 1 | farmyard | Farm Dart Ace | L | - | 1+308 Farmer 1; 1+388 Farm 1,100; 1+1089 Farm1/0 400; 1+1160 Dart 200; 2+205 Dart0/1 140; 2+639 Dart0/2 170; 2+1191 Dart0/3 475; 4+461 Farm2/0 1,500; 4+573 Dart 200; 4+664 Dart0/1 140; 4+830 Dart0/2 170; 4+965 Dart1/3 90; 5+269 Dart0/3 475; 6+140 Farm 1,100; 6+260 Farm1/0 400; | 0/0 5/125 0/0 2/84 0/0 5/300 | 70/250/150 575/255/147 1,300/255/146 510/258/120 1,230/258/115 909/313/113 |
| DUEKKBG | 0 | volcano | Bomb Farm Dartling | L | (9067, 'BloonPower_JamPacked') | 1+169 Dartling 750; 2+714 Farm 1,100; 2+778 Farmer 1; 3+822 Dartling0/1 850; 4+858 Farm1/0 400; 5+937 Farm2/0 1,500; 6+852 Farm 1,100; 6+1157 Farm1/0 400; | 0/0 12/300 0/0 9/378 0/0 5/300 | 900/250/150 19/262/150 111/280/150 622/295/150 248/325/150 268/337/150 |
| DUEKKBG | 1 | volcano | Bucc Boom Farm | W | (633, 'SabotagePower_EcoChoke') | 1-50 Bucc 450; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKKKD | 0 | ink_blot | Cobra Farm Dartling | L | (6134, 'BloonPower_SuperBoost') | 1-244 Farmer 1; 1+410 Farm 1,100; 2+117 Farm1/0 400; 3+294 Dartling 750; 3+882 Dartling0/1 850; 5+526 Farm2/0 1,500; | 0/0 10/250 0/0 5/210 1/42 0/0 | 360/250/150 656/260/95 16/260/66 1,033/268/59 801/370/59 - |
| DUEKKKD | 1 | ink_blot | Farm Bucc Boom | W | (4638, 'SabotagePower_KnockOut') | 1+118 Bucc 450; 1+317 Farmer 1; 2+585 Bucc0/1 600; 4+102 Farm 1,100; | 0/0 14/350 13/325 6/252 0/0 0/0 | 950/250/150 873/260/150 1,261/277/150 - - - |
| DUEKKOK | 0 | bottomless_pit | Dartling Farm Glue | L | - | 1+459 Farm 1,100; 1+564 Farmer 1; 2+383 Dartling 750; 3+30 Farm1/0 400; 4+416 Farm2/0 1,500; 5+104 Farm 1,100; 5+772 Dartling0/1 850; 6+17 Farm1/0 400; 6+1096 Farm2/0 1,500; | 0/0 5/125 6/150 0/0 0/0 0/0 | 360/250/150 357/255/136 1,023/261/119 927/261/119 300/261/90 44/261/87 |
| DUEKKOK | 1 | bottomless_pit | Farm Dartling Glue | W | (9644, 'BloonPower_JamPacked') | 1+112 Farmer 1; 1+549 Dartling 750; 2+792 Farm 1,100; 3+178 Farm1/0 400; 3+1117 Dartling0/1 850; 5+135 Farm2/0 1,500; 6+125 Farm 1,100; 6+932 Farm1/0 400; | 0/0 6/150 0/0 0/0 7/294 0/0 | 650/250/150 159/256/150 113/256/149 1,398/268/149 953/280/149 1,248/280/149 |
| DUEKKVK | 0 | shallow_river | Farm Chip Ace | L | (949, 'SabotagePower_EcoChoke') | 1+341 Farmer 1; 1+516 Farm 1,100; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKKVK | 1 | shallow_river | Glue Farm Heli | W | - | 1+440 Farm 1,100; 1+546 Farmer 1; 2+824 Heli 1,200; 2+1194 Farm1/0 400; 4+1151 Farm2/0 1,500; 6+83 Farm 1,100; 6+518 Farm1/0 400; | 0/0 3/75 6/150 14/554 4/168 7/420 | 670/250/138 274/253/127 736/268/127 65/289/127 893/297/127 667/332/127 |
| DUEKMGY | 0 | yellow_brick | Cobra Dartling Boom | L | - | 1-152 Cobra 425; 1+15 Cobra1/0 400; 1+830 Cobra 425; 1+1085 Cobra1/0 400; 2+845 Cobra 425; 2+1166 Cobra1/0 400; 3+514 Cobra 425; 3+641 Cobra1/0 400; 4+653 Cobra 425; 4+745 Cobra1/0 400; 5+270 Cobra 425; 5+303 Cobra1/0 400; 6+50 Dartling 750; 6+738 Cobra 425; 6+795 Cobra1/0 400; | 0/0 7/175 0/0 7/294 0/0 0/0 | 0/250/150 311/257/150 76/257/149 310/269/149 667/269/149 354/269/149 |
| DUEKMGY | 1 | yellow_brick | Farm Glue Dartling | W | (9297, 'BloonPower_JamPacked') | 1+291 Farmer 1; 1+393 Farm 1,100; 1+959 Farmer 1; 1+1084 Farm1/0 400; 2+554 Dartling 750; 4+1 Farm2/0 1,500; 4+890 Dartling0/1 850; 5+956 Farm 1,100; 6+85 Farm1/0 400; | 0/0 1/25 2/50 0/0 8/200 0/0 | 270/250/141 426/251/115 1,309/253/98 391/253/67 286/261/67 1,269/261/67 |
| DUEKMPE | 0 | supermonkey | Glue Dartling Farm | W | - | 1-277 Farmer 1; 1+51 Dartling 750; 2+489 Dartling0/1 850; 5+1268 Farm 1,100; 6+39 Farm1/0 400; | 0/0 24/600 18/450 32/1,344 15/630 15/810 | 650/250/150 275/273/150 498/306/150 758/363/150 608/420/150 904/452/150 |
| DUEKMPE | 1 | supermonkey | Tack Vill Chip | L | (613, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKPMG | 0 | snowy_castle | Spike Farm Eng | W | (1020, 'SabotagePower_EcoChoke') | 1+71 Eng 450; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKPMG | 1 | snowy_castle | Sub Ninja Super | L | (608, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKSMO | 0 | bottomless_pit | Dartling Farm Glue | L | (11221, 'BloonPower_JamPacked') | 1+418 Farm 1,100; 2+154 Farmer 1; 2+817 Dartling 750; 3+153 Farm1/0 400; 4+697 Farm2/0 1,500; 5+158 sell Farmer0/0 -1; 5+504 Farm 1,100; 6+40 Farmer 1; 6+166 Dartling0/1 850; 6+930 Farm1/0 400; | 0/0 0/0 0/0 3/126 0/0 2/120 | 360/250/150 980/250/142 808/250/104 533/255/76 343/255/68 1,080/260/68 |
| DUEKSMO | 1 | bottomless_pit | Boom Farm Dartling | W | - | 1+303 Dartling 750; 2+185 Farmer 1; 2+454 Farm 1,100; 3+267 Farm1/0 400; 4+333 Dartling0/1 850; 5+363 sell Farmer0/0 -1; 5+752 Farm2/0 1,500; 6+222 Farmer 1; 6+880 Farm 1,100; | 0/0 2/50 0/0 4/168 7/294 5/300 | 650/250/150 4/258/150 678/258/150 937/265/150 11/277/150 265/307/150 |
| DUEKSOE | 1 | volcano | Glue Eng Super | L | - |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKTMC | 0 | the_rift | Dartling Glue Farm | L | - | 1-84 Farmer 1; 1+88 Dartling 750; 3+279 Farm 1,100; 4+401 Farm1/0 400; 4+1544 Farm2/0 1,500; 5+565 Dartling0/1 850; | 0/0 14/350 9/225 12/504 0/0 23/1,273 | 650/250/150 1,095/263/150 724/291/150 8/311/150 602/341/111 870/392/111 |
| DUEKTMC | 1 | the_rift | Boom Farm Chip | W | (618, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKUCB | 0 | snowy_castle | Farm App Chip | W | - | 1+208 Farmer 1; 1+614 App 500; 2+431 Farm 1,100; 2+872 Farm1/0 400; 3+817 App1/0 200; 4+354 Farm2/0 1,500; 5+43 Farm 1,100; 5+313 Farm1/0 400; 5+1028 App2/0 1,200; | 0/0 9/225 0/0 0/0 0/0 11/660 | 900/250/150 321/259/150 1,346/268/150 1,443/268/128 297/268/128 1,288/312/128 |
| DUEKUCB | 1 | snowy_castle | Chip Farm Bucc | L | - | 1+158 Bucc 450; 1+325 Farmer 1; 2+190 Farm 1,100; 2+639 Farm1/0 400; 3+354 Bucc0/1 600; 4+714 Farm2/0 1,500; 5+434 Farm 1,100; 5+637 Farmer 1; 5+679 Farm1/0 400; 5+810 Bucc1/1 400; 6+722 Farm2/0 1,500; 6+995 Bucc 450; | 0/0 0/0 0/0 5/210 2/84 0/0 | 950/250/150 320/250/150 900/250/150 623/270/150 550/274/150 750/292/150 |
| DUEKUHP | 0 | offside | App Tack Chip | L | - | 1+734 App 500; 1+756 App1/0 200; 1+763 App1/1 250; 3+50 App2/1 1,200; | 0/0 22/550 13/325 10/420 0/0 0/0 | 700/320/149 1,261/371/149 466/385/149 1,628/402/149 2,834/402/149 4,040/402/149 |
| DUEKUHP | 1 | offside | Farm Glue Dartling | W | (2404, 'SabotagePower_KnockOut') | 1+390 Farmer 1; 1+476 Farm 1,100; 1+1098 Farm1/0 400; 2+596 Dartling 750; | 0/0 0/0 0/0 0/0 0/0 0/0 | 270/250/143 - - - - - |
| DUEKUTG | 0 | snowfall | Dartling Farm Glue | W | - | 1-129 Farmer 1; 1+390 Farm 1,100; 2+413 Dartling 750; 3+7 sell Farm0/0 -880; 3+36 Dartling0/1 850; 3+704 Farm 1,100; 4+208 Farm1/0 400; 5+406 Farm2/0 1,500; 5+617 sell Farmer0/0 -1; 5+656 Farmer 1; 6+191 Farm 1,100; 6+407 Farm1/0 400; 6+861 Dartling 750; | 0/0 0/0 5/125 0/0 0/0 0/0 | 610/250/150 730/250/150 295/255/147 1,209/255/147 942/255/147 492/255/147 |
| DUEKUTG | 1 | snowfall | Cobra Bomb Mortar | L | (13006, 'SabotagePower_KnockOut') | 1+636 Cobra 425; 1+739 Cobra 425; 1+771 Cobra1/0 400; 1+1090 Cobra1/0 400; 3+446 Mortar 750; 3+1038 Cobra 425; 4+211 Cobra1/0 400; 4+723 Cobra 425; 4+1291 Cobra1/0 400; 5+316 Cobra 425; 5+420 Cobra1/0 400; | 0/0 20/500 1/25 0/0 0/0 29/1,740 | 400/250/150 433/270/150 615/271/150 197/271/150 485/271/150 379/341/150 |
| DUEKVDD | 0 | industrial_zone | Cobra Chip App | L | - | 1+102 Cobra 425; 1+430 Cobra 425; 1+739 Cobra1/0 400; 1+1091 Cobra1/0 400; 2+709 Cobra 425; 3+32 Cobra1/0 400; 3+611 Cobra 425; 3+896 Cobra1/0 400; 4+234 Cobra 425; 4+443 Cobra1/0 400; 4+1582 Cobra 425; 5+40 Cobra1/0 400; 5+430 Cobra 425; 5+592 Cobra1/0 400; 6+27 Cobra2/0 650; 6+865 Cobra 425; 6+982 Cobra1/0 400; | 0/0 5/125 0/0 0/0 0/0 0/0 | 0/250/150 359/255/150 45/255/150 366/255/149 26/255/149 248/255/149 |
| DUEKVDD | 1 | industrial_zone | Farm Chip Boom | W | - | 1+448 Farm 1,100; 1+684 Farmer 1; 1+1135 Farm1/0 400; 2+376 Boom 400; 2+471 Boom1/0 175; 2+666 Boom2/0 200; 4+432 Farm2/0 1,500; 5+24 Farm 1,100; 5+579 Chip 600; 5+683 Farm1/0 400; 6+786 Farm2/0 1,500; | 0/0 0/0 5/125 2/84 0/0 0/0 | 210/250/140 425/250/119 1,237/255/116 1,298/258/109 513/258/96 389/258/93 |
| DUEKVLF | 0 | pinball_wizard | Dartling Glue Farm | L | (13710, 'BloonPower_QuickShot') | 1+332 Dartling 750; 2+25 Farmer 1; 2+583 Farm 1,100; 3+478 Dartling0/1 850; 4+175 Farm1/0 400; 5+302 Farm2/0 1,500; 5+903 Farmer 1; 6+106 Farm 1,100; 6+379 Dartling1/1 250; | 0/0 0/0 0/0 0/0 0/0 0/0 | 900/250/150 300/250/150 570/250/150 1,443/262/150 767/262/150 1,028/262/150 |
| DUEKVLF | 1 | pinball_wizard | Cobra Dartling Boom | W | - | 1+42 Cobra 425; 1+79 Cobra1/0 400; 1+1142 Dartling 750; 3+1046 Cobra 425; 3+1089 Cobra1/0 400; 4+245 Cobra 425; 4+292 Cobra1/0 400; 4+1346 Cobra 425; 4+1388 Cobra1/0 400; 5+696 Cobra 425; | 0/0 13/325 9/225 0/0 4/134 23/1,308 | 75/250/150 333/263/148 436/272/148 847/272/148 441/272/148 211/330/148 |
| DUEKVVV | 0 | water_hazard | Glue Farm Dartling | L | (609, 'SabotagePower_EcoChoke') | 1+67 Dartling 750; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKVVV | 1 | water_hazard | Bucc Farm Ace | W | (22623, 'SabotagePower_DeactivatedAbilities') | 1+121 Bucc 450; 2+228 Farm 1,100; 2+282 Farmer 1; 2+810 Bucc0/1 600; 3+500 Farm1/0 400; 4+1454 Farm2/0 1,500; 5+827 Farm 1,100; 6+93 Farm1/0 400; 6+966 Farm2/0 1,500; | 0/0 0/0 0/0 3/126 0/0 0/0 | 950/250/150 660/250/150 590/250/150 1,664/255/150 420/312/150 1,556/312/148 |
| DUEKVWU | 0 | cards | Dartling Boom Cobra | W | (659, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKVWU | 1 | cards | Farm Ace Chip | L | (13885, 'BloonPower_QuickShot') | 1+452 Farm 1,100; 1+499 Farmer 1; 2+1 Chip 600; 2+916 Ace 850; 3+779 Farm1/0 400; 4+420 Ace1/0 500; 4+987 Ace2/0 500; 5+463 Chip 600; 6+245 sell Chip0/0 -480; 6+277 Farm2/0 1,500; 6+647 Chip 600; | 0/0 0/0 19/475 3/126 0/0 0/0 | 610/250/144 340/250/139 368/269/139 518/274/130 921/274/130 483/274/130 |
| DUEKWGM | 0 | battle_sands | Sub Chip Ninja | L | - |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKWGM | 1 | battle_sands | Eng Vill Super | W | - |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEKWLF | 0 | sprinkler | Dartling Farm Glue | L | - | 1-206 Farmer 1; 1-145 sell Farmer0/0 -1; 1-53 Farmer 1; 1+460 Dartling 750; 2+466 Farm 1,100; 3+359 Dartling0/1 850; 3+767 Farm1/0 400; 5+322 Farm2/0 1,500; 5+680 Dartling1/1 250; 6+379 Farm 1,100; 6+862 Farm1/0 400; | 0/0 0/0 0/0 0/0 0/0 2/120 | 650/250/150 610/250/150 290/250/150 1,470/250/150 890/280/150 600/285/150 |
| DUEKWLF | 1 | sprinkler | Ninja Chip Glue | W | - | 1+14 Glue 325; 1+43 Glue1/0 150; 1+49 Glue2/0 300; 1+363 Glue2/1 120; 2+23 Glue2/2 600; 3+1205 Glue 325; 4+58 Glue1/0 150; 4+219 Glue2/0 300; 6+551 Glue2/1 120; | 0/0 24/600 18/450 34/1,292 26/1,092 24/1,404 | 505/250/150 351/274/150 814/310/150 116/360/150 255/435/150 190/488/150 |
| DUEKWVA | 0 | interchange | Farm App Chip | W | - | 1-130 App 500; 1+4 Farmer 1; 2+157 Farm 1,100; 2+788 Farm1/0 400; 3+1371 App1/0 200; 4+197 Chip 600; 4+1042 App1/1 250; 4+1531 Farm2/0 1,500; 5+943 Farm 1,100; 6+37 Farm1/0 400; 6+845 Farm2/0 1,500; | 0/0 2/50 0/0 6/252 0/0 0/0 | 900/250/150 226/252/150 1,414/252/150 84/262/144 341/277/144 300/277/144 |
| DUEKWVA | 1 | interchange | Farm Glue Dartling | L | (14266, 'SabotagePower_SellFreeze') | 1+435 Farm 1,100; 1+531 Farmer 1; 2+485 Dartling 750; 3+13 Farm1/0 400; 4+450 Farm2/0 1,500; 4+1125 Dartling0/1 850; 5+1137 Farm 1,100; 5+1173 Farm1/0 400; | 0/0 0/0 0/0 5/210 0/0 0/0 | 360/250/150 480/250/140 1,260/250/136 347/258/89 1,543/258/89 1,677/258/89 |
| DUEKWXS | 0 | sprinkler | Glue Farm Heli | W | - | 1+404 Farm 1,100; 1+538 Farmer 1; 2+495 Heli 1,200; 3+26 Farm1/0 400; 4+756 Farm2/0 1,500; 5+49 Heli1/0 900; 5+500 Glue 325; 5+594 Glue1/0 150; 5+617 Glue1/1 120; 5+882 Glue2/1 300; 6+379 Glue2/2 600; | 0/0 0/0 0/0 0/0 0/0 9/540 | 670/250/143 340/250/130 870/250/130 706/262/130 222/262/130 689/284/130 |
| DUEKWXS | 1 | sprinkler | Eng Vill Super | L | - | 1+543 Eng 450; 1+652 Eng1/0 500; 1+989 Eng2/0 350; 6+759 Eng2/1 450; | 0/0 25/625 20/500 32/1,344 24/1,008 36/2,107 | 350/250/150 558/273/150 905/293/150 897/344/150 999/417/150 253/502/150 |
| DUEKXXK | 0 | water_hazard | Farm Glue Heli | W | - | 1+368 Farmer 1; 1+453 Farm 1,100; 1+1088 Farm1/0 400; 2+1216 Heli 1,200; 4+320 Farm2/0 1,500; 4+1528 Farm 1,100; 5+27 Farm1/0 400; 6+436 Farm2/0 1,500; 6+794 Glue 325; 6+824 Glue1/0 150; 6+927 Glue2/0 300; | 0/0 4/100 0/0 0/0 7/294 5/300 | 270/250/149 1,108/254/130 1,358/254/120 194/254/120 1,138/266/120 721/278/112 |
| DUEKXXK | 1 | water_hazard | Farm Ace Chip | L | (611, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEMLLS | 0 | bottomless_pit | Dartling Farm Glue | L | (1082, 'SabotagePower_EcoChoke') | 1+431 Farm 1,100; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DUEMLLS | 1 | bottomless_pit | Farm App Dartling | W | - | 1-11 Farmer 1; 1+419 Dartling 750; 2+669 Farm 1,100; 2+1121 Farm1/0 400; 4+441 Farm2/0 1,500; 5+482 Farm 1,100; 5+1003 Dartling0/1 850; 6+21 Farm1/0 400; 6+1059 Farm2/0 1,500; | 0/0 4/100 8/200 8/336 0/0 0/0 | 900/250/150 376/254/150 1,200/262/150 798/276/125 550/306/116 532/306/107 |
| DUEMSTO | 0 | indoor_pools | App Dartling Chip | L | (14417, 'SabotagePower_TeamTowerStun') | 1+163 App 500; 1+544 App 500; 2+364 Dartling 750; | 0/0 18/450 20/500 34/1,428 25/1,050 28/1,680 | 650/250/150 12/266/150 566/288/150 481/342/150 530/385/147 84/453/37 |
| DUEMSTO | 1 | indoor_pools | Boom Dartling Cobra | W | (659, 'SabotagePower_EcoChoke') | 1+279 Dartling 750; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DVVBDSR | 0 | concrete_alley | Boom Eng Cobra | W | (618, 'SabotagePower_EcoChoke') | 1-151 Eng 450; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DVVBDSR | 1 | concrete_alley | Cobra Ninja Mortar | L | (4947, 'BloonPower_QuickShot') | 1+501 Cobra 425; 1+602 Cobra 425; 1+772 Cobra1/0 400; 3+102 Mortar 750; 3+761 Cobra1/0 400; 4+553 Cobra2/0 650; 4+1180 Ninja 500; 5+66 Ninja1/0 300; 5+74 Ninja2/0 250; | 0/0 10/250 7/175 0/0 0/0 0/0 | 150/250/150 745/260/150 57/285/148 480/285/148 - - |
| DVVBELU | 0 | mountain_pass | Spike Farm Eng | L | (15731, 'SabotagePower_SellFreeze') | 1+14 Farmer 1; 1+176 Eng 450; 2+147 Farm 1,100; 2+1027 Eng1/0 500; 3+451 Farm1/0 400; 4+1257 Farm2/0 1,500; 5+563 Farm 1,100; 5+902 Farm1/0 400; 6+599 Eng2/0 350; | 0/0 4/100 3/75 8/336 0/0 15/793 | 950/250/150 132/254/121 589/255/97 162/371/97 194/371/97 479/402/97 |
| DVVBELU | 1 | mountain_pass | Eng Farm Spike | W | (675, 'SabotagePower_EcoChoke') | 1-19 Eng 450; 1+304 Farmer 1; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DVVBXGX | 0 | cards | Dart Ace Farm | W | (13471, 'SabotagePower_PowerLock') | 1+419 Farm 1,100; 2+110 Farm1/0 400; 2+520 Dart 200; 2+545 Dart0/1 140; 2+752 Dart0/2 170; 3+9 Dart0/3 475; 4+698 Dart 200; 4+720 Dart0/1 140; 5+389 Farm2/0 1,500; 5+420 Dart0/2 170; 5+497 Farmer 1; 5+766 Dart0/3 475; | 0/0 5/125 16/400 3/126 0/0 22/1,320 | 360/250/150 265/255/131 350/271/131 1,167/276/122 486/276/86 510/329/86 |
| DVVBXGX | 1 | cards | Farm Dartling Boom | L | (15549, 'SabotagePower_TeamTowerStun') | 1+93 Dartling 750; 2+922 Farm 1,100; 2+1053 Farmer 1; 3+371 Farm1/0 400; 4+63 Dartling0/1 850; 5+1145 Farm2/0 1,500; 6+800 Boom 400; 6+823 Boom1/0 175; 6+832 Boom2/0 200; | 0/0 12/300 0/0 9/378 8/336 0/0 | 650/250/150 29/262/150 571/280/150 702/294/149 1,716/309/149 788/309/143 |
| DVVDMDM | 0 | temple | Dartling Boom Cobra | W | - | 1+114 Dartling 750; 3+232 Dartling0/1 850; 5+529 Cobra 425; 5+598 Cobra1/0 400; 6+846 Cobra 425; 6+874 Cobra1/0 400; | 0/0 20/500 17/425 29/1,218 8/302 12/684 | 650/250/150 953/269/150 268/304/150 448/349/150 370/396/150 192/424/150 |
| DVVDMDM | 1 | temple | Farm Dartling Glue | L | (608, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DVVHKPT | 0 | offside | Farm Glue Heli | L | (5775, 'BloonPower_JamPacked') | 1-171 Farmer 1; 1+419 Farm 1,100; 1+726 Farm1/0 400; 3+45 Heli 1,200; 4+212 Heli1/0 900; 5+236 Farm2/0 1,500; 6+25 Farm 1,100; 6+292 sell Farm0/0 -880; | 0/0 0/0 0/0 0/0 0/0 0/0 | 210/250/150 950/250/150 930/250/150 1,210/250/150 1,070/250/150 - |
| DVVHKPT | 1 | offside | Dartling Cobra Boom | W | - | 1+49 Dartling 750; 3+227 Dartling0/1 850; 4+820 Cobra 425; 4+1226 Cobra1/0 400; 5+311 Cobra 425; 5+598 Cobra1/0 400; 6+736 sell Cobra1/0 -660; | 0/0 18/450 15/375 9/378 0/0 57/3,420 | 650/250/150 767/266/150 338/282/150 291/298/150 436/298/150 610/452/150 |
| DVVHYXB | 0 | hydro_dam | Farm Bucc Boom | W | (684, 'SabotagePower_EcoChoke') | 1-174 Farmer 1; 1+227 Bucc 450; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DVVHYXB | 1 | hydro_dam | Bucc App Farm | L | (13085, 'SabotagePower_SellFreeze') | 1-212 Bucc 450; 1+276 Farmer 1; 2+319 Bucc0/1 600; 2+544 Bucc1/1 400; 3+980 Farm 1,100; 4+143 Farm1/0 400; 4+904 Bucc 450; 4+1319 sell Bucc0/0 -360; 4+1429 Bucc 450; 5+781 Farm2/0 1,500; 6+342 Bucc0/1 600; 6+608 Bucc 450; | 0/0 6/150 0/0 0/0 0/0 0/0 | 950/250/150 562/256/150 1,330/256/150 944/256/141 383/403/137 961/403/137 |
| DVVSOSF | 0 | offside | Dart Ace Farm | L | - | 1+411 Farm 1,100; 1+1094 Farm1/0 400; 1+1177 Dart 200; 2+83 Dart0/1 140; 2+95 Dart0/2 170; 2+816 Dart0/3 475; 4+211 Farm2/0 1,500; 4+276 Farmer 1; 4+1338 Farm 1,100; 5+88 Farm1/0 400; 6+316 Farm2/0 1,500; 6+472 Dart 200; 6+489 Dart0/1 140; 6+525 Dart0/2 170; 6+776 Dart0/3 475; | 0/0 0/0 0/0 0/0 0/0 2/67 | 70/250/142 215/250/139 1,395/250/139 215/250/139 1,165/250/139 460/250/125 |
| DVVSOSF | 1 | offside | Chip Farm Ace | W | (16931, 'SabotagePower_TeamTowerStun') | 1+467 Ace 850; 2+472 Farm 1,100; 2+841 Farm1/0 400; 3+437 Chip 600; 4+935 Farm2/0 1,500; 5+87 Farmer 1; 5+465 Farm 1,100; 5+810 Farm1/0 400; 6+765 Farm2/0 1,500; | 0/0 5/125 0/0 0/0 0/0 5/300 | 800/250/150 60/255/150 660/255/149 300/255/149 360/270/149 501/282/149 |
| DVVUOAF | 0 | yellow_brick | Dartling Farm Boom | W | (619, 'SabotagePower_EcoChoke') | 1+144 Dartling 750; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DVVUOAF | 1 | yellow_brick | Glue Farm Heli | L | (8789, 'BloonPower_SuperBoost') | 1+184 Farmer 1; 1+857 Heli 1,200; 3+915 Farm 1,100; 4+222 Farm1/0 400; 4+1213 Heli1/0 900; | 0/0 9/225 0/0 0/0 24/1,008 25/1,482 | 200/250/150 481/259/150 1,258/259/150 170/283/150 287/322/133 102/419/133 |
| DVVUYFX | 0 | mountain_pass | Boom Farm Chip | L | (639, 'SabotagePower_EcoChoke') |  | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DVVUYFX | 1 | mountain_pass | Eng Farm Spike | W | - | 1+376 Eng 450; 2+387 Farm 1,100; 2+536 Farmer 1; 2+614 Farm1/0 400; 3+252 Eng1/0 500; 4+1305 Farm2/0 1,500; 6+34 Farm 1,100; 6+155 Farm1/0 400; | 0/0 10/250 5/125 13/546 4/151 4/240 | 1,200/250/150 340/260/150 797/283/150 116/305/150 1,405/341/150 1,663/351/150 |
| DVVWOUX | 0 | wattle_resorts | Ninja Farm Mortar | W | (11018, 'BloonPower_JamPacked') | 1+114 Farmer 1; 1+413 Farm 1,100; 1+1084 Farm1/0 400; 2+124 Ninja 500; 2+634 Ninja1/0 300; 2+817 Ninja2/0 250; 3+616 Mortar 750; 4+1059 Farm2/0 1,500; 4+1250 Mortar0/1 250; 5+796 Farm 1,100; 5+937 Ninja2/1 250; 5+1086 Farm1/0 400; 6+424 Mortar0/2 750; 6+439 Mortar0/3 550; 6+1513 Farm2/0 1,500; | 0/0 0/0 0/0 0/0 0/0 0/0 | 270/250/142 400/250/135 830/250/119 320/250/119 202/402/119 1,170/402/105 |
| DVVWOUX | 1 | wattle_resorts | Sniper Spike Ice | L | - | 1-18 Spike 500; 1+691 Ice 300; 1+704 Ice1/0 225; 1+1082 Ice2/0 400; 3+1126 Spike1/0 500; | 0/0 28/700 21/525 44/1,831 28/1,176 44/2,622 | 225/250/150 636/276/150 725/299/150 326/370/150 640/421/150 3/521/150 |
| DVVWYEW | 0 | baggage_claim | Dartling Boom Farm | W | (608, 'SabotagePower_EcoChoke') | 1+107 Dartling 750; | 0/0 0/0 0/0 0/0 0/0 0/0 | - - - - - - |
| DVVWYEW | 1 | baggage_claim | Farm App Chip | L | (17065, 'BloonPower_SuperBoost') | 1-119 App 500; 1+14 App1/0 200; 2+639 Farm 1,100; 3+150 Farm1/0 400; 3+839 App1/1 250; 4+196 Chip 600; 5+74 Farm2/0 1,500; 6+326 Farm 1,100; 6+770 Chip 600; | 0/0 0/0 0/0 0/0 9/378 0/0 | 700/250/150 350/250/150 690/250/147 1,270/250/143 663/265/143 418/265/101 |

## 2. Seats by opening shape

| group | seats | won | first farm round | first defence round | farms r3 | farm tiers (sum) r3 | income r3 | defence r3 | cash r3 | lives r3 | farms r6 | farm tiers (sum) r6 | income r6 | defence r6 | cash r6 | lives r6 | seats with r6 data |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| first: farm | 52 | 29 | 1 (1-1) | 2 (1-3) | 1 (1-1) | 1 (0-2) | 256 (250-360) | 1,200 (450-1,950) | 802 (16-1,477) | 127 (55-150) | 2 (1-3) | 3 (2-4) | 288 (250-559) | 1,975 (1,200-3,600) | 826 (44-1,677) | 94 (35-147) | 37 |
| first: defence | 125 | 65 | 2 (1-5) | 1 (1-1) | 0 (0-1) | 0 (0-1) | 276 (250-388) | 1,600 (700-3,300) | 574 (8-1,635) | 150 (97-150) | 0 (0-2) | 0 (0-4) | 373 (250-610) | 2,300 (950-7,250) | 498 (3-4,040) | 150 (37-150) | 88 |
| first: eco | 0 | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| first: none | 39 | 14 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| first farm in round 1 | 54 | 29 | 1 (1-1) | 2 (1-3) | 1 (1-1) | 1 (0-2) | 255 (250-360) | 1,200 (450-1,950) | 802 (16-1,477) | 128 (55-150) | 2 (1-3) | 3 (2-4) | 288 (250-559) | 2,050 (1,200-3,600) | 826 (44-1,677) | 94 (35-150) | 39 |
| first farm in round 2 | 25 | 15 | 2 (2-2) | 1 (1-1) | 1 (1-1) | 1 (0-1) | 258 (250-363) | 950 (700-1,600) | 686 (111-1,635) | 150 (97-150) | 2 (1-2) | 3 (2-4) | 310 (262-569) | 1,600 (950-2,375) | 514 (76-1,663) | 148 (97-150) | 24 |
| first farm in round 3 | 12 | 5 | 3 (3-3) | 1 (1-1) | 1 (1-1) | 0 (0-1) | 268 (250-291) | 1,188 (750-1,600) | 555 (8-1,330) | 150 (127-150) | 1 (1-2) | 2 (1-3) | 360 (253-419) | 1,850 (1,200-3,975) | 446 (102-1,366) | 116 (67-150) | 11 |
| first farm in round 4 | 4 | 2 | 4 (4-4) | 1 (1-1) | 0 (0-0) | 0 (0-0) | 267 (258-277) | 1,600 (1,050-2,175) | 1,058 (709-1,261) | 150 (150-150) | 1 (1-1) | 2 (2-2) | 411 (326-496) | 2,362 (2,350-2,375) | 842 (785-899) | 110 (70-150) | 2 |
| first farm in round 5 | 2 | 1 | 5 (5-5) | 1 (1-1) | 0 (0-0) | 0 (0-0) | 288 (271-306) | 1,600 (1,600-1,600) | 543 (498-588) | 150 (150-150) | 1 (1-1) | 2 (1-2) | 372 (291-452) | 1,600 (1,600-1,600) | 594 (284-904) | 150 (150-150) | 2 |
| first farm in round 6 | 0 | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| no farm by round 6 | 119 | 56 | - | 1 (1-1) | 0 (0-0) | 0 (0-0) | 288 (250-388) | 2,150 (850-3,300) | 436 (45-1,518) | 150 (126-150) | 0 (0-0) | 0 (0-0) | 428 (255-610) | 3,375 (1,150-7,250) | 447 (3-4,040) | 150 (37-150) | 47 |
| first defence in round 1 | 134 | 70 | 2 (1-5) | 1 (1-1) | 0 (0-1) | 0 (0-2) | 272 (250-388) | 1,538 (450-3,300) | 588 (8-1,635) | 150 (97-150) | 0 (0-2) | 0 (0-4) | 358 (250-610) | 2,212 (950-7,250) | 502 (3-4,040) | 149 (37-150) | 94 |
| first defence in round 2 | 37 | 23 | 1 (1-1) | 2 (2-2) | 1 (1-1) | 1 (0-2) | 255 (250-360) | 1,200 (750-1,950) | 736 (62-1,358) | 120 (55-148) | 2 (1-3) | 3 (2-4) | 284 (250-559) | 1,970 (1,200-3,600) | 826 (44-1,677) | 93 (35-147) | 31 |
| first defence in round 3 | 2 | 0 | 1 (1-1) | 3 (3-3) | 1 (1-1) | 1 (1-1) | 255 (250-260) | 1,400 (1,200-1,600) | 473 (16-930) | 108 (66-150) | - | - | - | - | - | - | 0 |
| first defence in round 4 | 0 | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| first defence in round 5 | 0 | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| first defence in round 6 | 0 | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| farms at r3 = 0 | 61 | 27 | 4 (4-5) | 1 (1-1) | 0 (0-0) | 0 (0-0) | 285 (250-388) | 2,025 (850-3,300) | 484 (45-1,518) | 150 (126-150) | 0 (0-1) | 0 (0-2) | 428 (255-610) | 3,250 (1,150-7,250) | 495 (3-4,040) | 150 (37-150) | 51 |
| farms at r3 = 1 | 84 | 46 | 1 (1-3) | 1 (1-3) | 1 (1-1) | 1 (0-2) | 258 (250-363) | 1,180 (450-1,950) | 707 (8-1,635) | 140 (55-150) | 2 (1-3) | 3 (1-4) | 300 (250-569) | 1,900 (950-3,975) | 678 (44-1,677) | 117 (35-150) | 74 |
| farms at r3 = 2 | 0 | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| farms at r3 = 3 | 0 | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| farms at r3 >= 4 | 0 | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| farms at r6 = 0 | 47 | 21 | - | 1 (1-1) | 0 (0-0) | 0 (0-0) | 285 (250-388) | 2,175 (850-3,300) | 424 (45-1,465) | 150 (126-150) | 0 (0-0) | 0 (0-0) | 428 (255-610) | 3,375 (1,150-7,250) | 447 (3-4,040) | 150 (37-150) | 47 |
| farms at r6 = 1 | 22 | 10 | 3 (1-5) | 1 (1-2) | 1 (0-1) | 1 (0-1) | 269 (250-314) | 1,200 (750-2,175) | 660 (8-1,635) | 150 (81-150) | 1 (1-1) | 2 (1-4) | 363 (253-569) | 2,100 (1,450-3,975) | 724 (98-1,366) | 124 (69-150) | 22 |
| farms at r6 = 2 | 55 | 31 | 1 (1-3) | 1 (1-2) | 1 (1-1) | 1 (0-2) | 255 (250-363) | 1,050 (700-1,800) | 796 (62-1,477) | 134 (55-150) | 2 (2-2) | 3 (2-4) | 292 (250-559) | 1,850 (950-3,600) | 715 (44-1,677) | 114 (35-150) | 55 |
| farms at r6 = 3 | 1 | 1 | 1 (1-1) | 2 (2-2) | 1 (1-1) | 1 (1-1) | 317 (317-317) | 1,050 (1,050-1,050) | 742 (742-742) | 97 (97-97) | 3 (3-3) | 4 (4-4) | 380 (380-380) | 1,450 (1,450-1,450) | 87 (87-87) | 81 (81-81) | 1 |
| farms at r6 >= 4 | 0 | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| all seats | 216 | 108 | 1 (1-5) | 1 (1-3) | 1 (0-1) | 0 (0-2) | 266 (250-388) | 1,450 (450-3,300) | 590 (8-1,635) | 150 (55-150) | 1 (0-3) | 2 (0-4) | 340 (250-610) | 2,150 (950-7,250) | 586 (3-4,040) | 142 (35-150) | 125 |

## 3. Seats whose loadout holds a Banana Farm

135 seats. Bot loadout (App, Chip, Farm) exactly: 11 seats.

| group | seats | won | first farm round | first defence round | farms r3 | farm tiers (sum) r3 | income r3 | defence r3 | cash r3 | lives r3 | farms r6 | farm tiers (sum) r6 | income r6 | defence r6 | cash r6 | lives r6 | seats with r6 data |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| first: farm | 52 | 29 | 1 (1-1) | 2 (1-3) | 1 (1-1) | 1 (0-2) | 256 (250-360) | 1,200 (450-1,950) | 802 (16-1,477) | 127 (55-150) | 2 (1-3) | 3 (2-4) | 288 (250-559) | 1,975 (1,200-3,600) | 826 (44-1,677) | 94 (35-147) | 37 |
| first: defence | 55 | 30 | 2 (1-5) | 1 (1-1) | 1 (0-1) | 1 (0-1) | 264 (250-363) | 1,050 (700-2,175) | 681 (8-1,635) | 150 (97-150) | 2 (0-2) | 2 (0-4) | 322 (250-569) | 1,725 (950-3,975) | 529 (76-1,663) | 135 (67-150) | 42 |
| first: eco | 0 | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| first: none | 28 | 11 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| first farm in round 1 | 54 | 29 | 1 (1-1) | 2 (1-3) | 1 (1-1) | 1 (0-2) | 255 (250-360) | 1,200 (450-1,950) | 802 (16-1,477) | 128 (55-150) | 2 (1-3) | 3 (2-4) | 288 (250-559) | 2,050 (1,200-3,600) | 826 (44-1,677) | 94 (35-150) | 39 |
| first farm in round 2 | 25 | 15 | 2 (2-2) | 1 (1-1) | 1 (1-1) | 1 (0-1) | 258 (250-363) | 950 (700-1,600) | 686 (111-1,635) | 150 (97-150) | 2 (1-2) | 3 (2-4) | 310 (262-569) | 1,600 (950-2,375) | 514 (76-1,663) | 148 (97-150) | 24 |
| first farm in round 3 | 12 | 5 | 3 (3-3) | 1 (1-1) | 1 (1-1) | 0 (0-1) | 268 (250-291) | 1,188 (750-1,600) | 555 (8-1,330) | 150 (127-150) | 1 (1-2) | 2 (1-3) | 360 (253-419) | 1,850 (1,200-3,975) | 446 (102-1,366) | 116 (67-150) | 11 |
| first farm in round 4 | 4 | 2 | 4 (4-4) | 1 (1-1) | 0 (0-0) | 0 (0-0) | 267 (258-277) | 1,600 (1,050-2,175) | 1,058 (709-1,261) | 150 (150-150) | 1 (1-1) | 2 (2-2) | 411 (326-496) | 2,362 (2,350-2,375) | 842 (785-899) | 110 (70-150) | 2 |
| first farm in round 5 | 2 | 1 | 5 (5-5) | 1 (1-1) | 0 (0-0) | 0 (0-0) | 288 (271-306) | 1,600 (1,600-1,600) | 543 (498-588) | 150 (150-150) | 1 (1-1) | 2 (1-2) | 372 (291-452) | 1,600 (1,600-1,600) | 594 (284-904) | 150 (150-150) | 2 |
| first farm in round 6 | 0 | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - | 0 |
| no farm by round 6 | 38 | 18 | - | 1 (1-1) | 0 (0-0) | 0 (0-0) | 290 (290-290) | 1,575 (1,575-1,575) | 721 (721-721) | 133 (133-133) | 0 (0-0) | 0 (0-0) | 532 (532-532) | 2,975 (2,975-2,975) | 539 (539-539) | 98 (98-98) | 1 |
| all Banana Farm seats | 135 | 70 | 1 (1-5) | 1 (1-3) | 1 (0-1) | 1 (0-2) | 259 (250-363) | 1,200 (450-2,175) | 721 (8-1,635) | 143 (55-150) | 2 (0-3) | 3 (0-4) | 306 (250-569) | 1,900 (950-3,975) | 689 (44-1,677) | 118 (35-150) | 79 |
| seats without a Banana Farm | 81 | 38 | - | 1 (1-1) | 0 (0-0) | 0 (0-0) | 288 (250-388) | 2,162 (850-3,300) | 432 (45-1,518) | 150 (126-150) | 0 (0-0) | 0 (0-0) | 426 (255-610) | 3,512 (1,150-7,250) | 413 (3-4,040) | 150 (37-150) | 46 |

Seats with a Monkey Apprentice or a Bloon Chipper in the loadout: the first tower placed, and the first App / Chip placed with its upgrades in rounds 1-6 (`round+ticks`).

| match | seat | loadout | won | first placed | first App/Chip | its upgrades r1-6 |
|---|---|---|---|---|---|---|
| DUAFLPX | 0 | App Farm Cobra | L | - | - | - |
| DUAGFDM | 0 | App Farm Cobra | L | - | - | - |
| DUAXCUA | 1 | Farm App Super | W | - | - | - |
| DUDEDAG | 1 | App Farm Chip | W | App 1+17 | App 1+17 | 2+421 App1/0 3+301 App1/1 4+452 App2/1 |
| DUDOASB | 1 | Boom Chip Cobra | W | Boom 1-137 | - | - |
| DUDOBHC | 0 | App Farm Chip | W | - | - | - |
| DUDODGR | 0 | Farm Ace Chip | L | - | - | - |
| DUDODGU | 0 | Bucc App Farm | W | - | - | - |
| DUDODGU | 1 | Farm Ace Chip | L | Farm 1+444 | Chip 4+320 | - |
| DUDODKE | 0 | Farm Chip Ace | W | Farm 1+387 | Chip 3+797 | - |
| DUDOEDC | 0 | Farm App Chip | W | - | - | - |
| DUDOEDC | 1 | Farm Chip Ace | L | Ace 1+802 | Chip 5+947 | - |
| DUDOFVR | 0 | Tack Vill Chip | W | Tack 1+461 | - | - |
| DUDOGPK | 0 | Bucc Farm Chip | W | Farm 1+402 | Chip 5+51 | - |
| DUDOKEW | 1 | Farm Boom Chip | W | Boom 1+187 | - | - |
| DUDOKRY | 0 | Farm Sniper App | L | Farm 1+383 | App 2+622 | 2+672 App0/1 4+684 App1/1 5+152 App2/1 |
| DUDOKRY | 1 | Chip Farm Ace | W | Farm 1+452 | Chip 4+594 | - |
| DUDOLAO | 1 | Farm Chip Ace | L | Farm 1+458 | Chip 4+985 | - |
| DUDOLAP | 0 | Cobra Tack App | W | Cobra 1-103 | - | - |
| DUDOPYX | 0 | Farm Chip Boom | L | Boom 1+442 | Chip 2+307 | - |
| DUDOSKS | 1 | Farm App Ace | L | - | - | - |
| DUDOVMX | 0 | Chip Mortar Bomb | L | Bomb 1+18 | Chip 4+723 | - |
| DUDOXAK | 0 | App Farm Chip | L | Farm 1+511 | App 2+519 | 2+589 App0/1 5+953 App1/1 6+381 App2/1 |
| DUDOXOR | 1 | Farm Chip Ace | L | Farm 1+661 | Chip 3+655 | - |
| DUDOYHG | 1 | Farm Chip Boom | L | Boom 1+362 | Chip 2+1049 | - |
| DUEFLSX | 1 | Ace Farm Chip | W | Farm 1+561 | Chip 3+555 | - |
| DUEFLUO | 0 | Tack App Bucc | W | Bucc 1+149 | - | - |
| DUEFPWG | 0 | Ace Farm Chip | W | Farm 1+485 | Chip 3+904 | - |
| DUEFRCA | 1 | Boom Farm Chip | W | Boom 1+193 | Chip 1+552 | - |
| DUEFYEU | 0 | Farm Chip Ace | L | Farm 1+500 | Chip 3+355 | - |
| DUEFYEU | 1 | Cobra Tack App | W | App 1+246 | App 1+246 | 2+697 App0/1 2+715 App1/1 |
| DUEKAPK | 0 | Vill Sub Chip | L | Sub 1+615 | - | - |
| DUEKCRA | 0 | App Farm Chip | W | Farm 1+518 | App 2+209 | 2+451 App0/1 3+216 App1/1 6+367 App2/1 |
| DUEKCVV | 1 | Dartling Boom Chip | W | Dartling 1+159 | - | - |
| DUEKDED | 0 | Bucc App Cobra | L | Cobra 1+171 | - | - |
| DUEKDHC | 1 | Dartling Boom Chip | L | Dartling 1+241 | Chip 2+805 | - |
| DUEKFFT | 0 | Farm Chip App | W | Farm 1+438 | App 1+1138 | 2+279 App0/1 4+703 App1/1 4+713 App2/1 |
| DUEKFRG | 0 | App Farm Chip | L | Farm 1+409 | App 1+1226 | 2+866 App1/0 5+883 App2/0 |
| DUEKFRG | 1 | Tack Cobra App | W | Cobra 1+28 | - | - |
| DUEKGAM | 1 | Farm Chip Glue | L | Farm 1+452 | Chip 2+132 | - |
| DUEKGSV | 0 | App Farm Chip | W | Farm 1+392 | App 2+181 | 3+355 App1/0 |
| DUEKGSV | 1 | Farm Super App | L | - | - | - |
| DUEKHAP | 0 | Spike App Farm | L | - | - | - |
| DUEKHHY | 1 | Bucc Sniper Chip | L | Bucc 1+686 | Chip 4+869 | - |
| DUEKHUC | 0 | Farm App Ace | W | Farm 1+503 | App 1+1158 | 2+631 App1/0 4+228 App2/0 |
| DUEKKVK | 0 | Farm Chip Ace | L | Farm 1+516 | - | - |
| DUEKMPE | 1 | Tack Vill Chip | L | - | - | - |
| DUEKTMC | 1 | Boom Farm Chip | W | - | - | - |
| DUEKUCB | 0 | Farm App Chip | W | App 1+614 | App 1+614 | 3+817 App1/0 5+1028 App2/0 |
| DUEKUCB | 1 | Chip Farm Bucc | L | Bucc 1+158 | - | - |
| DUEKUHP | 0 | App Tack Chip | L | App 1+734 | App 1+734 | 1+756 App1/0 1+763 App1/1 3+50 App2/1 |
| DUEKVDD | 0 | Cobra Chip App | L | Cobra 1+102 | - | - |
| DUEKVDD | 1 | Farm Chip Boom | W | Farm 1+448 | Chip 5+579 | - |
| DUEKVWU | 1 | Farm Ace Chip | L | Farm 1+452 | Chip 2+1 | - |
| DUEKWGM | 0 | Sub Chip Ninja | L | - | - | - |
| DUEKWLF | 1 | Ninja Chip Glue | W | Glue 1+14 | - | - |
| DUEKWVA | 0 | Farm App Chip | W | App 1-130 | App 1-130 | 3+1371 App1/0 4+1042 App1/1 |
| DUEKXXK | 1 | Farm Ace Chip | L | - | - | - |
| DUEMLLS | 1 | Farm App Dartling | W | Dartling 1+419 | - | - |
| DUEMSTO | 0 | App Dartling Chip | L | App 1+163 | App 1+163 | - |
| DVVHYXB | 1 | Bucc App Farm | L | Bucc 1-212 | - | - |
| DVVSOSF | 1 | Chip Farm Ace | W | Ace 1+467 | Chip 3+437 | - |
| DVVUYFX | 0 | Boom Farm Chip | L | - | - | - |
| DVVWYEW | 1 | Farm App Chip | L | App 1-119 | App 1-119 | 1+14 App1/0 3+839 App1/1 |

64 seats. First placed: Farm 20, - 15, App 7, Boom 5, Cobra 4, Bucc 4, Dartling 3, Ace 2, Tack 1, Bomb 1, Sub 1, Glue 1.

## 4. First-farm timing

| first farm round | seats | ticks into the round | cash before it | farm before any defence | won |
|---|---|---|---|---|---|
| 1 | 54 | 438 (373-1,183) | 1,150 (900-1,200) | 52 | 29 |
| 2 | 25 | 472 (113-922) | 1,200 (1,102-1,330) | 0 | 15 |
| 3 | 12 | 340 (39-1,100) | 1,263 (858-1,475) | 0 | 5 |
| 4 | 4 | 111 (81-532) | 1,196 (1,130-1,257) | 0 | 2 |
| 5 | 2 | 645 (22-1,268) | 1,474 (1,240-1,708) | 0 | 1 |

| | seats | won | lives lost by end r2 | by end r3 | seats losing any by r3 | income r3 | farms r3 |
|---|---|---|---|---|---|---|---|
| farm before any defence | 52 | 29 | 20 (0-55) | 23 (0-95) | 45 | 256 (250-360) | 1 (1-1) |
| defence first (or no farm) | 164 | 79 | 0 (0-29) | 0 (0-53) | 23 | 276 (250-388) | 0 (0-1) |

Starting lives: [(150, 215), (None, 1)].

## 5. Farm shape at the end of round 6

one high: exactly one farm, at tier 2+; one low: one farm at tier 0-1; several low: 2+ farms, all at tier 0-1; several with a high: 2+ farms, one or more at tier 2+; none: no farm.

| shape | seats | won | income r6 | farm sale value r6 | farms | defence r6 | cash r6 | lives r6 |
|---|---|---|---|---|---|---|---|---|
| one high | 18 | 9 | 363 (253-569) | 2,400 (2,400-6,440) | 1 (1-1) | 2,122 (1,450-3,595) | 724 (98-980) | 124 (69-150) |
| one low | 4 | 1 | 369 (288-452) | 1,200 (1,200-1,200) | 1 (1-1) | 2,100 (1,600-3,975) | 675 (102-1,366) | 116 (83-150) |
| several low | 0 | 0 | - | - | - | - | - | - |
| several with a high | 56 | 32 | 293 (250-559) | 3,600 (3,280-5,680) | 2 (2-3) | 1,850 (950-3,600) | 691 (44-1,677) | 114 (35-150) |
| none | 47 | 21 | 428 (255-610) | 0 (0-0) | 0 (0-0) | 3,375 (1,150-7,250) | 447 (3-4,040) | 150 (37-150) |

125 of 216 seats have round-6 data.

## 6. Per map (maps with 4+ seats)

| map | seats | first purchase (counts) | first farm round | farms r6 | farm tiers (sum) r6 | income r6 | defence r6 | lives r6 | first tower placed (most common) |
|---|---|---|---|---|---|---|---|---|---|
| offside | 18 | defence 11, farm 7 | 1 (1-3) | 1 (0-2) | 2 (0-4) | 373 (250-588) | 2,362 (1,450-4,900) | 149 (83-150) | Farm 7, Dartling 5, Cobra 2 |
| interchange | 12 | defence 6, none 3, farm 3 | 1 (1-5) | 1 (0-2) | 2 (0-4) | 282 (250-482) | 2,050 (1,550-4,900) | 147 (89-150) | Dartling 4, - 3, Farm 3 |
| the_rift | 12 | defence 6, none 4, farm 2 | 2 (1-3) | 1 (0-2) | 2 (0-3) | 379 (288-393) | 1,600 (1,200-3,675) | 147 (69-150) | - 4, Dartling 4, Farm 2 |
| snowy_castle | 12 | defence 9, none 2, farm 1 | 2 (1-4) | 0 (0-2) | 0 (0-4) | 417 (292-548) | 2,312 (1,850-5,950) | 150 (128-150) | Bucc 3, Sub 2, - 2 |
| yellow_brick | 10 | defence 6, none 2, farm 2 | 2 (1-3) | 1 (0-2) | 2 (0-4) | 296 (261-569) | 2,100 (1,450-6,525) | 115 (67-149) | Heli 2, - 2, Farm 2 |
| temple | 10 | none 4, defence 3, farm 3 | 1 (1-1) | 0 (0-2) | 0 (0-3) | 424 (299-477) | 2,920 (2,175-4,075) | 150 (70-150) | - 4, Farm 3, Dartling 2 |
| water_hazard | 8 | defence 6, farm 1, none 1 | 2 (1-2) | 0 (0-2) | 0 (0-4) | 343 (278-512) | 1,900 (1,050-6,075) | 126 (112-150) | Bucc 3, Heli 1, Sub 1 |
| sprinkler | 8 | defence 5, none 2, farm 1 | 2 (1-3) | 0 (0-2) | 1 (0-3) | 403 (284-502) | 2,120 (1,600-4,725) | 149 (116-150) | Dartling 3, - 2, Glue 1 |
| battle_sands | 6 | none 4, farm 1, defence 1 | 1 (1-1) | 0 (0-0) | 0 (0-0) | 322 (322-322) | 4,050 (4,050-4,050) | 150 (150-150) | - 4, Farm 1, Dartling 1 |
| shapes | 6 | farm 3, defence 2, none 1 | 1 (1-1) | 2 (0-2) | 3 (0-3) | 295 (269-340) | 2,650 (1,200-5,420) | 101 (75-150) | Farm 3, - 1, Eng 1 |
| indoor_pools | 6 | defence 5, none 1 | 3 (3-3) | 0 (0-1) | 0 (0-1) | 493 (288-569) | 3,475 (1,750-6,400) | 90 (37-150) | Dartling 3, - 1, Boom 1 |
| wattle_resorts | 6 | defence 4, none 1, farm 1 | 1 (1-2) | 2 (0-2) | 3 (0-4) | 402 (250-546) | 1,925 (1,300-3,600) | 150 (105-150) | Eng 2, - 1, Bucc 1 |
| riverside | 6 | defence 3, farm 2, none 1 | 1 (1-1) | 1 (0-2) | 2 (0-4) | 379 (299-457) | 1,450 (1,300-3,200) | 124 (81-150) | Farm 2, Bucc 2, - 1 |
| swan_lake | 6 | defence 4, farm 1, none 1 | 1 (1-1) | 1 (0-2) | 1 (0-2) | 497 (493-500) | 4,400 (2,500-6,300) | 114 (78-150) | Bucc 2, Dartling 2, Farm 1 |
| shallow_river | 6 | defence 3, farm 2, none 1 | 1 (1-3) | 2 (2-2) | 2 (2-3) | 346 (332-360) | 1,400 (1,200-1,600) | 97 (67-127) | Dartling 2, Farm 2, Bucc 1 |
| mountain_pass | 6 | defence 5, none 1 | 2 (2-3) | 2 (1-2) | 3 (2-3) | 351 (253-402) | 1,300 (950-1,975) | 118 (97-150) | Eng 3, Boom 1, Dartling 1 |
| supermonkey | 6 | farm 3, defence 2, none 1 | 1 (1-5) | 2 (0-2) | 3 (0-3) | 361 (271-452) | 1,950 (1,200-5,925) | 95 (35-150) | Farm 3, Boom 1, Dartling 1 |
| cards | 6 | defence 3, farm 2, none 1 | 2 (1-2) | 1 (1-2) | 2 (2-3) | 319 (274-420) | 2,175 (1,970-3,050) | 126 (86-143) | Dartling 2, Farm 2, Boom 1 |
| industrial_zone | 6 | defence 3, farm 2, none 1 | 1 (1-1) | 0 (0-2) | 0 (0-4) | 258 (255-381) | 4,075 (1,375-7,250) | 149 (93-150) | Dartling 2, Farm 2, - 1 |
| hydro_dam | 6 | defence 5, farm 1 | 2 (1-3) | 1 (0-3) | 2 (0-4) | 380 (353-403) | 2,950 (1,450-4,375) | 137 (81-147) | Bucc 3, Cobra 2, Farm 1 |
| bottomless_pit | 6 | farm 3, defence 3 | 2 (1-2) | 2 (2-2) | 3 (2-4) | 280 (260-307) | 1,600 (1,600-1,600) | 107 (68-150) | Farm 3, Dartling 3 |
| frozen_river | 4 | none 2, defence 2 | 2 (2-2) | 2 (2-2) | 4 (4-4) | 387 (387-387) | 1,300 (1,300-1,300) | 150 (150-150) | - 2, Eng 2 |
| volcano | 4 | defence 3, none 1 | 2 (2-2) | 2 (2-2) | 3 (3-3) | 306 (275-337) | 1,875 (1,600-2,150) | 138 (126-150) | App 1, Dartling 1, Bucc 1 |
| game | 4 | defence 2, none 1, farm 1 | 1 (1-1) | 0 (0-0) | 0 (0-0) | 302 (267-338) | 4,300 (3,725-4,875) | 150 (150-150) | Dartling 1, - 1, Farm 1 |
| ying_yang | 4 | defence 3, farm 1 | 1 (1-1) | 0 (0-0) | 0 (0-0) | 484 (484-484) | 5,575 (5,575-5,575) | 149 (149-149) | Bucc 2, Dartling 1, Farm 1 |
| baggage_claim | 4 | defence 4 | 2 (2-2) | 1 (0-2) | 1 (0-2) | 326 (265-386) | 2,762 (2,150-3,375) | 120 (101-140) | Tack 1, Eng 1, Dartling 1 |
| farmyard | 4 | farm 4 | 1 (1-1) | 2 (2-2) | 3 (3-4) | 302 (295-313) | 1,980 (1,450-2,150) | 108 (93-132) | Farm 4 |
| zen_garden | 4 | defence 4 | 4 (4-4) | 0 (0-1) | 0 (0-2) | 496 (417-610) | 2,350 (2,350-4,075) | 146 (70-150) | Dartling 4 |
| park | 4 | defence 3, none 1 | 2 (2-2) | 0 (0-2) | 0 (0-3) | 341 (268-466) | 2,350 (1,850-3,650) | 148 (119-150) | Dartling 2, - 1, Bomb 1 |
| pinball_wizard | 4 | defence 3, farm 1 | 2 (1-3) | 2 (0-2) | 2 (0-3) | 281 (260-330) | 2,300 (1,850-4,475) | 138 (48-150) | Dartling 2, Farm 1, Cobra 1 |

## What the records do not show

- Banana output: `series` income is the eco payout only; what the farms paid (bananas collected) is not in these tables.
- Prices paid: game-data prices, not the price the seat paid (no Village or power discounts); farm sale values omit bank balances.
- Which lives were lost to the round's bloons and which to sends: the record has no source per life.
- The seat's own economy powers (Eco Boost and others) raise its income in these rounds; they are not removed.
- Seats cut by an opponent power: their later rounds are missing, so the round-3 and round-6 columns hold only the seats whose opponent used no Sabotage / Bloon power by then (125 of 216 seats at round 6).
- Why a pro bought what he did: only the order and timing are recorded.
