# Trace survey: tower shots and pops, sim against the real frames

Made by `tools/dense_hits.py LIVE_SESSIONS 0 --survey OUT --part K/4` (four parts) and
`--survey-table OUT0+OUT1+OUT2+OUT3 --table-out docs/simulator/ida/trace_survey.md` (rewrites the tables below this
text). Input: every `game_data/live_sessions/*/traces/validation/*.btrace`, both slots.

Method (`survey_trace`): one import pass per trace; from 60 ticks after the first tower appears, every 600 ticks the
live importer's state is forked (`live.state.fork_base`, `core="cpp"`) and run 300 ticks with no input. The sim's
own spawns are cleared each tick; every bloon entering the real track (`_entries`: first seen at distance < 5 and
not within 15 px track distance of a bloon that left the same tick, which would make it that bloon's child) is added
after the sim's step of the tick it appears in, at the real distance and position. A fork in which either slot uses
a power is left out.
Per real tower and fork: shots = ticks the tower spawned projectiles; pops = bloons gone that tick within (bloon
radius + 10 px) of a projectile's path, each to the nearest projectile; a bloon gone while it has a Bloonchipper
status (BloonChipperSuck / ShredBloon) is a pop of the nearest Bloonchipper. Banana Farm: bananas = new pickups owned
by the farm (real: the importer's `CCollectableTask` pickups, sim: new collectables); cash = their expected value
(`value * money_multiplier`; the real value is the importer's expected value, not the random roll). An aircraft row
is keyed by its tower's type and tiers. A tower placed, upgraded or sold inside the 300 ticks is left out of that
fork (the sim has no input).

Columns: forks = tower-forks (two towers of one type and tiers in one fork are two); forks >= 5 = the row has at
least 5 tower-forks; rel. error = |sim - real| / max(real, 1) of the pop totals; forks off = tower-forks whose pops
differ by more than 10 % and at least 5; field layers = the slot's field RBE at +300, sim - real, mean over the
row's forks. (3): over the tower-forks with real or sim pops >= 5, `agrees` when at least 90 % are within 10 %.

Counting limits: pops are attributed by distance, so a bloon popped near two towers' projectiles goes to the
nearest one in both fields; once a fork's field differs (a bloon popped a tick earlier, a child spawned elsewhere)
later pops move between towers, so one fork's per-tower pops can differ while the field agrees; a field that
diverges in bloons (column field layers) drags every tower's pops in that fork. Banana Farm x/3 and x/4 rows show
0 / 0 bananas (no pickups in either field) and real shots with 0 sim shots: their output is not compared here.
`btdb_20261105_015114_yellow_brick_Arena_m1` is not in the survey (no map recorded and none could be fitted).

Cores: on main after bc4667c9, `--core py` and `--core cpp` give identical survey rows on
`btdb_20261106_220220_game_Arena_m1` (213 rows) and `btdb_20261124_163103_park_Arena_m1` (119 rows), and identical
single-fork output (every fire tick and projectile) on the park trace s1 t9865. The earlier difference (Sentry [1, 2]
11 sim shots, then 139) was not the core: at be8b6a31, game s0 t15273 gives the same output on `py` and `cpp`
(sentries 10656 / 10659 / 10663 no sim shots) while `bloonsim._cfull` is not built, and 6 / 6 / 0 sim shots once it
is built; `Importer._drop_unforkable` removes a sub-tower from the fork when `fast.bridge._tower_reason` gives a
reason or raises (which of the two happens without `_cfull` is not read).

## (2) The bot's towers

| type tiers | forks | forks >= 5 | real / sim shots | real / sim pops (farm: bananas) | sim / real | rel. error | forks off | worst three (trace, slot, fork tick, real/sim) | field layers sim - real |
|---|---|---|---|---|---|---|---|---|---|
| Bloonchipper [4, 2] | 6 | yes | 42 / 46 | 100 / 63 | 0.630 | 0.370 | 3 | 20261105_132955_swamp_Arena_m1 s1 t38898 37/22; 20261105_132955_swamp_Arena_m1 s1 t38298 23/10; 20261105_132955_swamp_Arena_m1 s1 t38298 15/3 | +630.0 |
| MonkeyApprentice [1, 3] | 27 | yes | 1029 / 991 | 1041 / 813 | 0.781 | 0.219 | 14 | 20261106_190700_volcano_Arena_m1 s1 t44692 153/65; 20261106_190700_volcano_Arena_m1 s1 t48292 303/224; 20261106_190700_volcano_Arena_m1 s1 t43492 34/78 | +115.2 |
| MonkeyApprentice [0, 2] | 27 | yes | 146 / 140 | 239 / 288 | 1.205 | 0.205 | 7 | 20261106_190700_volcano_Arena_m1 s1 t38692 5/20; 20261106_190700_volcano_Arena_m1 s1 t27892 13/25; 20261106_190700_volcano_Arena_m1 s1 t41692 8/20 | +8.7 |
| MonkeyApprentice [3, 0] | 4 | no | 12 / 15 | 51 / 42 | 0.824 | 0.176 | 2 | 20261105_203241_supermonkey_Arena_m1 s0 t17070 23/18; 20261105_203241_supermonkey_Arena_m1 s0 t23670 15/10; 20261105_203241_supermonkey_Arena_m1 s0 t19470 6/9 | +28.8 |
| Bloonchipper [4, 1] | 9 | yes | 109 / 114 | 165 / 142 | 0.861 | 0.139 | 1 | 20261105_155657_battle_sands_Arena_m1 s0 t40458 34/14; 20261105_155657_battle_sands_Arena_m1 s0 t42258 16/20; 20261105_155657_battle_sands_Arena_m1 s0 t43458 38/34 | +6.8 |
| MonkeyApprentice [1, 0] | 44 | yes | 152 / 150 | 432 / 486 | 1.125 | 0.125 | 5 | 20261106_190700_volcano_Arena_m1 s0 t6892 11/35; 20261105_203241_supermonkey_Arena_m1 s0 t24870 0/12; 20261106_190700_volcano_Arena_m1 s1 t13492 1/10 | -2.8 |
| MonkeyApprentice [3, 2] | 113 | yes | 781 / 742 | 1594 / 1418 | 0.890 | 0.110 | 49 | 20261106_190700_volcano_Arena_m1 s1 t38692 62/16; 20261106_190700_volcano_Arena_m1 s1 t44092 4/44; 20261106_190700_volcano_Arena_m1 s0 t44092 58/27 | +101.9 |
| Bloonchipper [2, 4] | 28 | yes | 1017 / 1047 | 1923 / 1746 | 0.908 | 0.092 | 11 | 20261105_132955_swamp_Arena_m1 s1 t38898 285/146; 20261105_132955_swamp_Arena_m1 s1 t38898 101/38; 20261105_132955_swamp_Arena_m1 s1 t38298 155/187 | +88.0 |
| Bloonchipper [2, 0] | 37 | yes | 553 / 572 | 840 / 772 | 0.919 | 0.081 | 11 | 20261105_132955_swamp_Arena_m1 s0 t38898 5/28; 20261105_132955_swamp_Arena_m1 s0 t38898 15/36; 20261106_204846_sprinkler_Arena_m1 s0 t24250 41/26 | +28.0 |
| MonkeyApprentice [0, 3] | 24 | yes | 835 / 875 | 1307 / 1411 | 1.080 | 0.080 | 12 | 20261106_190700_volcano_Arena_m1 s1 t28492 6/85; 20261105_203241_supermonkey_Arena_m1 s0 t24270 102/67; 20261105_203241_supermonkey_Arena_m1 s0 t20070 61/88 | -12.0 |
| Bloonchipper [1, 2] | 31 | yes | 532 / 531 | 683 / 639 | 0.936 | 0.064 | 4 | 20261106_211338_frozen_river_Arena_m1 s0 t19081 89/36; 20261106_211338_frozen_river_Arena_m1 s0 t18481 39/48; 20261106_211338_frozen_river_Arena_m1 s0 t19681 38/31 | +2.4 |
| MonkeyApprentice [3, 1] | 22 | yes | 187 / 178 | 387 / 411 | 1.062 | 0.062 | 2 | 20261106_190700_volcano_Arena_m1 s1 t47692 3/10; 20261106_190700_volcano_Arena_m1 s1 t48292 15/22; 20261107_120936_park_Arena_m1 s0 t12826 12/8 | +12.0 |
| MonkeyApprentice [2, 3] | 416 | yes | 14348 / 14453 | 21858 / 22978 | 1.051 | 0.051 | 187 | 20261105_132955_swamp_Arena_m1 s1 t38898 26/261; 20261105_132955_swamp_Arena_m1 s1 t38898 365/162; 20261105_132955_swamp_Arena_m1 s1 t38298 4/126 | +88.5 |
| Bloonchipper [3, 2] | 16 | yes | 243 / 245 | 536 / 509 | 0.950 | 0.050 | 7 | 20261104_220549_ying_yang_Arena_m1 s1 t22084 71/57; 20261104_220549_ying_yang_Arena_m1 s1 t24484 63/51; 20261105_203241_supermonkey_Arena_m1 s1 t24870 34/28 | +20.6 |
| MonkeyApprentice [0, 0] | 90 | yes | 358 / 349 | 702 / 737 | 1.050 | 0.050 | 9 | 20261106_190700_volcano_Arena_m1 s1 t39292 5/21; 20261106_190700_volcano_Arena_m1 s1 t26092 11/24; 20261106_190700_volcano_Arena_m1 s1 t34492 3/11 | +16.7 |
| MonkeyApprentice [2, 1] | 153 | yes | 841 / 825 | 2021 / 2114 | 1.046 | 0.046 | 26 | 20261105_184417_wattle_resorts_Arena_m1 s1 t15133 13/30; 20261105_203241_supermonkey_Arena_m1 s1 t22470 29/15; 20261105_203241_supermonkey_Arena_m1 s1 t26070 9/23 | +9.1 |
| Bloonchipper [3, 1] | 4 | no | 55 / 56 | 66 / 69 | 1.045 | 0.045 | 1 | 20261105_131921_battle_sands_Arena_m1 s0 t17852 23/28; 20261105_111911_mine_Arena_m1 s1 t17521 22/20; 20261105_111911_mine_Arena_m1 s1 t18721 19/19 | -5.8 |
| MonkeyApprentice [2, 2] | 320 | yes | 1735 / 1684 | 5318 / 5513 | 1.037 | 0.037 | 92 | 20261106_190700_volcano_Arena_m1 s0 t27892 39/68; 20261105_132955_swamp_Arena_m1 s1 t22098 22/51; 20261105_155657_battle_sands_Arena_m1 s1 t24258 73/45 | +66.7 |
| Bloonchipper [0, 1] | 26 | yes | 310 / 310 | 358 / 371 | 1.036 | 0.036 | 1 | 20261105_155657_battle_sands_Arena_m1 s0 t26658 18/23; 20261105_155657_battle_sands_Arena_m1 s0 t23058 19/23; 20261105_155657_battle_sands_Arena_m1 s0 t33858 14/10 | +19.2 |
| MonkeyApprentice [0, 1] | 17 | yes | 88 / 91 | 145 / 150 | 1.034 | 0.034 | 0 | 20261106_190700_volcano_Arena_m1 s1 t26692 7/11; 20261106_211338_frozen_river_Arena_m1 s0 t8281 10/8; 20261106_190700_volcano_Arena_m1 s1 t29092 0/2 | +0.1 |
| MonkeyApprentice [1, 1] | 146 | yes | 776 / 754 | 1951 / 1894 | 0.971 | 0.029 | 14 | 20261106_190700_volcano_Arena_m1 s1 t15292 31/15; 20261106_190700_volcano_Arena_m1 s1 t16492 13/3; 20261105_203241_supermonkey_Arena_m1 s1 t21270 7/15 | +3.8 |
| MonkeyApprentice [2, 4] | 46 | yes | 1628 / 1646 | 1605 / 1648 | 1.027 | 0.027 | 22 | 20261105_002320_ying_yang_Arena_m1 s1 t20464 27/92; 20261106_190700_volcano_Arena_m1 s1 t41692 88/45; 20261106_190700_volcano_Arena_m1 s1 t44692 77/45 | +98.5 |
| MonkeyApprentice [4, 2] | 71 | yes | 598 / 576 | 1664 / 1621 | 0.974 | 0.026 | 33 | 20261106_190700_volcano_Arena_m1 s1 t42292 38/8; 20261106_190700_volcano_Arena_m1 s1 t42892 14/41; 20261105_155657_battle_sands_Arena_m1 s1 t39858 40/15 | +49.3 |
| Bloonchipper [2, 3] | 264 | yes | 8619 / 8857 | 20280 / 20798 | 1.026 | 0.026 | 124 | 20261105_005539_park_Arena_m1 s0 t44498 62/297; 20261105_005539_park_Arena_m1 s0 t43898 94/285; 20261105_005539_park_Arena_m1 s0 t43298 364/184 | +79.9 |
| BananaFarm [2, 1] | 101 | yes | 1 / 0 | 161 / 157 (cash 9660 / 9420) | 0.975 | 0.025 | 0 | 20261105_111911_mine_Arena_m1 s0 t10921 2/3; 20261106_190700_volcano_Arena_m1 s0 t17692 4/3; 20261106_190700_volcano_Arena_m1 s0 t18292 2/1 | +24.0 |
| BananaFarm [1, 0] | 299 | yes | 0 / 0 | 347 / 339 (cash 20820 / 20340) | 0.977 | 0.023 | 0 | 20261106_211338_frozen_river_Arena_m1 s0 t15481 2/1; 20261105_203241_supermonkey_Arena_m1 s1 t18270 1/0; 20261105_155657_battle_sands_Arena_m1 s1 t6858 0/1 | +4.8 |
| BananaFarm [2, 0] | 1254 | yes | 11 / 0 | 2357 / 2305 (cash 141420 / 138300) | 0.978 | 0.022 | 0 | 20261105_233254_farmyard_Arena_m1 s0 t9902 0/2; 20261105_132955_swamp_Arena_m1 s0 t13098 3/1; 20261105_132955_swamp_Arena_m1 s0 t13098 3/1 | +17.5 |
| MonkeyApprentice [2, 0] | 89 | yes | 330 / 309 | 963 / 983 | 1.021 | 0.021 | 9 | 20261104_163025_supermonkey_Arena_m1 s1 t2259 0/18; 20261106_211338_frozen_river_Arena_m1 s0 t23881 27/11; 20261105_203241_supermonkey_Arena_m1 s0 t10470 17/7 | +2.8 |
| Bloonchipper [0, 2] | 4 | no | 56 / 55 | 58 / 57 | 0.983 | 0.017 | 0 | 20261106_220220_game_Arena_m1 s1 t14073 7/6; 20261106_220220_game_Arena_m1 s1 t14673 16/16; 20261105_172851_riverside_Arena_m1 s0 t15498 16/16 | -2.2 |
| Bloonchipper [1, 4] | 1 | no | 50 / 51 | 68 / 69 | 1.015 | 0.015 | 0 | 20261105_155657_battle_sands_Arena_m1 s0 t33858 68/69 | +6.0 |
| BananaFarm [0, 0] | 70 | yes | 0 / 0 | 71 / 70 (cash 4260 / 4200) | 0.986 | 0.014 | 0 | 20261106_211338_frozen_river_Arena_m1 s0 t17281 1/0; 20261105_111911_mine_Arena_m1 s1 t12721 1/0; 20261106_190700_volcano_Arena_m1 s1 t892 0/1 | +8.3 |
| Bloonchipper [0, 0] | 476 | yes | 5682 / 5737 | 6525 / 6442 | 0.987 | 0.013 | 32 | 20261106_211338_frozen_river_Arena_m1 s0 t19081 58/27; 20261104_163025_supermonkey_Arena_m1 s0 t23259 43/21; 20261105_132955_swamp_Arena_m1 s0 t32898 54/32 | +8.9 |
| BananaFarm [4, 2] | 73 | yes | 0 / 0 | 88 / 89 (cash 79200 / 80100) | 1.011 | 0.011 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t41058 0/1; 20261105_155657_battle_sands_Arena_m1 s1 t29658 1/1; 20261105_155657_battle_sands_Arena_m1 s1 t30258 1/1 | +3.5 |
| BananaFarm [3, 0] | 441 | yes | 0 / 0 | 1212 / 1199 (cash 72720 / 71940) | 0.989 | 0.011 | 0 | 20261106_190700_volcano_Arena_m1 s1 t17692 10/7; 20261107_120936_park_Arena_m1 s1 t15826 7/4; 20261105_203241_supermonkey_Arena_m1 s0 t24870 2/4 | +48.2 |
| Bloonchipper [0, 3] | 33 | yes | 1011 / 1009 | 1585 / 1570 | 0.991 | 0.009 | 11 | 20261105_155657_battle_sands_Arena_m1 s0 t40458 57/103; 20261105_155657_battle_sands_Arena_m1 s0 t43458 108/89; 20261105_155657_battle_sands_Arena_m1 s0 t35058 23/7 | +15.6 |
| BananaFarm [3, 2] | 43 | yes | 0 / 0 | 112 / 111 (cash 10080 / 9990) | 0.991 | 0.009 | 0 | 20261106_190700_volcano_Arena_m1 s0 t45892 2/1; 20261105_155657_battle_sands_Arena_m1 s1 t35658 2/2; 20261105_155657_battle_sands_Arena_m1 s1 t36258 5/5 | +41.8 |
| Bloonchipper [1, 1] | 138 | yes | 2283 / 2302 | 2654 / 2633 | 0.992 | 0.008 | 10 | 20261106_211338_frozen_river_Arena_m1 s0 t20281 28/42; 20261105_002320_ying_yang_Arena_m1 s0 t19864 31/40; 20261105_002320_ying_yang_Arena_m1 s0 t15064 29/21 | +7.9 |
| Bloonchipper [1, 3] | 24 | yes | 751 / 756 | 1308 / 1313 | 1.004 | 0.004 | 6 | 20261106_211338_frozen_river_Arena_m1 s0 t23281 87/105; 20261106_211338_frozen_river_Arena_m1 s0 t23281 172/156; 20261106_211338_frozen_river_Arena_m1 s0 t25681 53/43 | +25.1 |
| MonkeyApprentice [1, 2] | 29 | yes | 152 / 148 | 341 / 342 | 1.003 | 0.003 | 5 | 20261106_190700_volcano_Arena_m1 s1 t42292 12/20; 20261106_190700_volcano_Arena_m1 s0 t14092 33/26; 20261106_190700_volcano_Arena_m1 s1 t42892 4/10 | +25.4 |
| Bloonchipper [2, 1] | 132 | yes | 2052 / 2091 | 2486 / 2479 | 0.997 | 0.003 | 13 | 20261107_003502_frozen_river_Arena_m1 s0 t21594 71/32; 20261105_203241_supermonkey_Arena_m1 s1 t23670 24/50; 20261105_155657_battle_sands_Arena_m1 s0 t35058 20/9 | +8.7 |
| Bloonchipper [1, 0] | 94 | yes | 1353 / 1378 | 1480 / 1477 | 0.998 | 0.002 | 4 | 20261104_163025_supermonkey_Arena_m1 s0 t23859 12/20; 20261106_211338_frozen_river_Arena_m1 s0 t15481 45/38; 20261105_185204_cards_Arena_m1 s1 t8820 26/31 | +3.3 |
| Bloonchipper [2, 2] | 212 | yes | 3420 / 3466 | 5238 / 5247 | 1.002 | 0.002 | 48 | 20261106_190700_volcano_Arena_m1 s1 t21892 62/28; 20261106_190700_volcano_Arena_m1 s1 t28492 61/92; 20261105_203241_supermonkey_Arena_m1 s1 t27270 25/52 | +12.7 |
| BananaFarm [1, 1] | 15 | yes | 0 / 0 | 16 / 16 (cash 960 / 960) | 1.000 | 0.000 | 0 | 20261105_111911_mine_Arena_m1 s0 t9121 0/1; 20261106_190700_volcano_Arena_m1 s0 t17092 2/1; 20261105_111911_mine_Arena_m1 s0 t8521 1/1 | +10.7 |
| BananaFarm [0, 1] | 3 | no | 0 / 0 | 3 / 3 (cash 180 / 180) | 1.000 | 0.000 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t9858 1/1; 20261103_153445_frozen_river_Arena_m1 s0 t11034 1/1; 20261103_153445_frozen_river_Arena_m1 s0 t11634 1/1 | -0.7 |
| BananaFarm [3, 1] | 49 | yes | 0 / 0 | 120 / 120 (cash 7200 / 7200) | 1.000 | 0.000 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t24258 2/2; 20261105_155657_battle_sands_Arena_m1 s1 t24858 2/2; 20261105_155657_battle_sands_Arena_m1 s1 t25458 1/1 | +24.6 |
| BananaFarm [4, 0] | 17 | yes | 0 / 0 | 22 / 22 (cash 13200 / 13200) | 1.000 | 0.000 | 0 | 20261105_155657_battle_sands_Arena_m1 s0 t30858 1/1; 20261105_155657_battle_sands_Arena_m1 s0 t31458 1/1; 20261105_155657_battle_sands_Arena_m1 s0 t32058 1/1 | +4.3 |
| BananaFarm [4, 1] | 9 | yes | 0 / 0 | 13 / 13 (cash 7800 / 7800) | 1.000 | 0.000 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t32658 2/2; 20261105_155657_battle_sands_Arena_m1 s1 t36258 2/2; 20261105_155657_battle_sands_Arena_m1 s1 t37458 1/1 | -20.3 |
| BananaFarm [0, 2] | 7 | yes | 0 / 0 | 7 / 7 (cash 630 / 630) | 1.000 | 0.000 | 0 | 20261103_153445_frozen_river_Arena_m1 s0 t12834 1/1; 20261103_153445_frozen_river_Arena_m1 s0 t14034 1/1; 20261103_153445_frozen_river_Arena_m1 s0 t14634 1/1 | -0.9 |
| BananaFarm [2, 3] | 4 | no | 4 / 0 | 0 / 0 (cash 0 / 0) | inf | 0.000 | 0 | 20261105_132955_swamp_Arena_m1 s1 t12498 0/0; 20261105_132955_swamp_Arena_m1 s1 t13098 0/0; 20261105_132955_swamp_Arena_m1 s1 t13698 0/0 | +0.0 |
| BananaFarm [2, 4] | 66 | yes | 66 / 0 | 0 / 0 (cash 0 / 0) | inf | 0.000 | 0 | 20261105_132955_swamp_Arena_m1 s1 t15498 0/0; 20261105_132955_swamp_Arena_m1 s1 t16098 0/0; 20261105_132955_swamp_Arena_m1 s1 t16698 0/0 | +299.3 |
| BananaFarm [2, 2] | 3 | no | 0 / 0 | 3 / 3 (cash 270 / 270) | 1.000 | 0.000 | 0 | 20261105_132955_swamp_Arena_m1 s1 t24498 1/1; 20261105_132955_swamp_Arena_m1 s1 t25098 1/1; 20261105_132955_swamp_Arena_m1 s1 t28098 1/1 | +634.0 |

## (1) Every tower type and tier pair

| type tiers | forks | forks >= 5 | real / sim shots | real / sim pops (farm: bananas) | sim / real | rel. error | forks off | worst three (trace, slot, fork tick, real/sim) | field layers sim - real |
|---|---|---|---|---|---|---|---|---|---|
| GlueGunner [2, 3] | 23 | yes | 184 / 195 | 2 / 8 | 4.000 | 3.000 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t38058 0/3; 20261105_155657_battle_sands_Arena_m1 s1 t38658 0/3; 20261105_155657_battle_sands_Arena_m1 s1 t29058 0/0 | -10.0 |
| GlueGunner [2, 0] | 3 | no | 12 / 12 | 1 / 2 | 2.000 | 1.000 | 0 | 20261102_231815_patch_Arena_m1 s1 t3212 0/1; 20261102_231815_patch_Arena_m1 s1 t3812 1/1; 20261105_192425_farmyard_Arena_m1 s0 t4417 0/0 | -0.3 |
| MonkeyEngineer [1, 0] | 1 | no | 8 / 0 | 19 / 0 | 0.000 | 1.000 | 1 | 20261103_153445_frozen_river_Arena_m1 s0 t4434 19/0 | -18.0 |
| DartlingGun [1, 1] | 24 | yes | 574 / 571 | 478 / 902 | 1.887 | 0.887 | 20 | 20261103_153445_frozen_river_Arena_m1 s0 t7434 0/61; 20261103_153445_frozen_river_Arena_m1 s0 t15834 23/66; 20261103_153445_frozen_river_Arena_m1 s0 t4434 0/37 | -7.7 |
| DartlingGun [0, 0] | 7 | yes | 166 / 166 | 65 / 118 | 1.815 | 0.815 | 4 | 20261103_153445_frozen_river_Arena_m1 s0 t2634 0/20; 20261105_005539_park_Arena_m1 s1 t3098 3/16; 20261105_005539_park_Arena_m1 s1 t3698 16/23 | -4.4 |
| MonkeyEngineerSentry [2, 0] | 6 | yes | 28 / 9 | 44 / 13 | 0.295 | 0.705 | 3 | 20261103_153445_frozen_river_Arena_m1 s0 t6234 14/4; 20261103_153445_frozen_river_Arena_m1 s0 t5034 10/3; 20261103_153445_frozen_river_Arena_m1 s0 t5634 6/1 | -5.2 |
| DartlingGun [3, 2] | 8 | yes | 333 / 332 | 933 / 1441 | 1.544 | 0.544 | 8 | 20261107_120936_park_Arena_m1 s1 t21226 126/329; 20261107_120936_park_Arena_m1 s1 t23626 287/399; 20261107_120936_park_Arena_m1 s1 t23026 216/289 | +0.8 |
| DartlingGun [2, 2] | 17 | yes | 670 / 670 | 688 / 1020 | 1.483 | 0.483 | 13 | 20261107_120936_park_Arena_m1 s1 t19426 21/66; 20261107_120936_park_Arena_m1 s1 t22426 42/80; 20261107_120936_park_Arena_m1 s1 t23626 54/88 | +6.1 |
| MonkeySub [3, 2] | 2 | no | 25 / 40 | 46 / 68 | 1.478 | 0.478 | 1 | 20261104_220549_ying_yang_Arena_m1 s0 t9484 6/26; 20261104_220549_ying_yang_Arena_m1 s0 t8884 40/42 | -9.5 |
| MonkeyEngineer [3, 0] | 20 | yes | 161 / 119 | 91 / 48 | 0.527 | 0.473 | 4 | 20261103_153445_frozen_river_Arena_m1 s0 t11634 15/7; 20261103_153445_frozen_river_Arena_m1 s0 t6234 7/0; 20261103_153445_frozen_river_Arena_m1 s0 t7434 7/0 | -6.7 |
| MonkeyEngineer [2, 0] | 1 | no | 8 / 5 | 13 / 7 | 0.538 | 0.462 | 1 | 20261103_153445_frozen_river_Arena_m1 s0 t5034 13/7 | -13.0 |
| BoomerangThrower [0, 0] | 1 | no | 4 / 4 | 7 / 10 | 1.429 | 0.429 | 0 | 20261106_204846_sprinkler_Arena_m1 s0 t1450 7/10 | -3.0 |
| Bloonchipper [4, 2] | 6 | yes | 42 / 46 | 100 / 63 | 0.630 | 0.370 | 3 | 20261105_132955_swamp_Arena_m1 s1 t38898 37/22; 20261105_132955_swamp_Arena_m1 s1 t38298 23/10; 20261105_132955_swamp_Arena_m1 s1 t38298 15/3 | +630.0 |
| DartlingGun [2, 1] | 17 | yes | 699 / 698 | 1088 / 1460 | 1.342 | 0.342 | 14 | 20261107_120936_park_Arena_m1 s1 t6226 36/111; 20261107_120936_park_Arena_m1 s1 t14026 1/55; 20261107_120936_park_Arena_m1 s1 t14626 98/134 | -18.3 |
| MonkeyAce aircraft [0, 3] | 1 | no | 4 / 4 | 51 / 35 | 0.686 | 0.314 | 1 | 20261105_192425_farmyard_Arena_m1 s1 t17617 51/35 | +26.0 |
| MonkeyEngineerSentry [3, 0] | 54 | yes | 216 / 167 | 245 / 175 | 0.714 | 0.286 | 6 | 20261103_153445_frozen_river_Arena_m1 s0 t7434 10/0; 20261103_153445_frozen_river_Arena_m1 s0 t6834 8/0; 20261103_153445_frozen_river_Arena_m1 s0 t12234 8/0 | -7.5 |
| MonkeyBuccaneer [2, 3] | 4 | no | 43 / 42 | 62 / 79 | 1.274 | 0.274 | 1 | 20261107_003502_frozen_river_Arena_m1 s1 t19794 39/55; 20261107_003502_frozen_river_Arena_m1 s1 t23994 15/16; 20261107_003502_frozen_river_Arena_m1 s1 t22794 7/7 | +4.2 |
| GlueGunner [0, 1] | 13 | yes | 38 / 41 | 9 / 7 | 0.778 | 0.222 | 0 | 20261105_203241_supermonkey_Arena_m1 s0 t20070 2/0; 20261105_203241_supermonkey_Arena_m1 s0 t19470 1/0; 20261105_203241_supermonkey_Arena_m1 s0 t20670 0/1 | +8.4 |
| MonkeyApprentice [1, 3] | 27 | yes | 1029 / 991 | 1041 / 813 | 0.781 | 0.219 | 14 | 20261106_190700_volcano_Arena_m1 s1 t44692 153/65; 20261106_190700_volcano_Arena_m1 s1 t48292 303/224; 20261106_190700_volcano_Arena_m1 s1 t43492 34/78 | +115.2 |
| SuperMonkey [0, 0] | 12 | yes | 274 / 233 | 171 / 134 | 0.784 | 0.216 | 4 | 20261105_005539_park_Arena_m1 s1 t12098 13/0; 20261105_005539_park_Arena_m1 s1 t13298 7/0; 20261105_005539_park_Arena_m1 s1 t15698 6/0 | +1.0 |
| MonkeySub [0, 2] | 1 | no | 13 / 14 | 14 / 11 | 0.786 | 0.214 | 0 | 20261105_003843_battle_river_Arena_m1 s0 t3095 14/11 | +0.0 |
| MonkeyApprentice [0, 2] | 27 | yes | 146 / 140 | 239 / 288 | 1.205 | 0.205 | 7 | 20261106_190700_volcano_Arena_m1 s1 t38692 5/20; 20261106_190700_volcano_Arena_m1 s1 t27892 13/25; 20261106_190700_volcano_Arena_m1 s1 t41692 8/20 | +8.7 |
| MonkeyBuccaneer [0, 2] | 1 | no | 6 / 6 | 15 / 12 | 0.800 | 0.200 | 0 | 20261104_163025_supermonkey_Arena_m1 s1 t6459 15/12 | -1.0 |
| DartlingGun [0, 2] | 33 | yes | 793 / 791 | 1284 / 1530 | 1.192 | 0.192 | 23 | 20261105_005539_park_Arena_m1 s1 t28898 15/68; 20261105_005539_park_Arena_m1 s1 t28298 14/66; 20261105_005539_park_Arena_m1 s1 t31898 47/89 | +28.8 |
| SpikeFactory [1, 2] | 27 | yes | 179 / 153 | 477 / 389 | 0.816 | 0.184 | 9 | 20261105_131921_battle_sands_Arena_m1 s1 t8252 52/29; 20261105_131921_battle_sands_Arena_m1 s1 t15452 47/28; 20261105_131921_battle_sands_Arena_m1 s1 t8852 44/33 | +34.1 |
| BombTower [1, 0] | 12 | yes | 40 / 40 | 76 / 62 | 0.816 | 0.184 | 2 | 20261105_180624_cards_Arena_m1 s0 t9873 10/1; 20261105_180624_cards_Arena_m1 s0 t6873 11/5; 20261105_180624_cards_Arena_m1 s0 t11673 3/5 | +4.3 |
| MonkeyApprentice [3, 0] | 4 | no | 12 / 15 | 51 / 42 | 0.824 | 0.176 | 2 | 20261105_203241_supermonkey_Arena_m1 s0 t17070 23/18; 20261105_203241_supermonkey_Arena_m1 s0 t23670 15/10; 20261105_203241_supermonkey_Arena_m1 s0 t19470 6/9 | +28.8 |
| MonkeyAce aircraft [3, 1] | 4 | no | 20 / 20 | 555 / 652 | 1.175 | 0.175 | 1 | 20261105_132955_swamp_Arena_m1 s0 t33498 213/286; 20261105_132955_swamp_Arena_m1 s0 t32898 143/158; 20261105_132955_swamp_Arena_m1 s0 t34098 183/192 | -19.2 |
| MonkeySub [2, 2] | 34 | yes | 643 / 676 | 915 / 1055 | 1.153 | 0.153 | 23 | 20261106_190700_volcano_Arena_m1 s0 t27892 47/96; 20261106_190700_volcano_Arena_m1 s0 t33292 83/42; 20261106_190700_volcano_Arena_m1 s0 t32692 24/57 | +35.4 |
| NinjaMonkey [0, 1] | 19 | yes | 115 / 114 | 160 / 183 | 1.144 | 0.144 | 0 | 20261104_163025_supermonkey_Arena_m1 s0 t14859 9/13; 20261104_163025_supermonkey_Arena_m1 s0 t31659 12/16; 20261104_163025_supermonkey_Arena_m1 s0 t32259 11/15 | +2.6 |
| BoomerangThrower [2, 0] | 3 | no | 14 / 12 | 71 / 81 | 1.141 | 0.141 | 3 | 20261106_204846_sprinkler_Arena_m1 s0 t3250 19/28; 20261106_204846_sprinkler_Arena_m1 s0 t17050 13/20; 20261106_204846_sprinkler_Arena_m1 s0 t16450 39/33 | +3.7 |
| Bloonchipper [4, 1] | 9 | yes | 109 / 114 | 165 / 142 | 0.861 | 0.139 | 1 | 20261105_155657_battle_sands_Arena_m1 s0 t40458 34/14; 20261105_155657_battle_sands_Arena_m1 s0 t42258 16/20; 20261105_155657_battle_sands_Arena_m1 s0 t43458 38/34 | +6.8 |
| SpikeFactory [0, 0] | 11 | yes | 33 / 22 | 29 / 25 | 0.862 | 0.138 | 0 | 20261105_131921_battle_sands_Arena_m1 s1 t1652 4/0; 20261105_131921_battle_sands_Arena_m1 s1 t20252 5/9; 20261105_131921_battle_sands_Arena_m1 s1 t5252 8/5 | +4.5 |
| DartlingGun [0, 1] | 42 | yes | 1003 / 999 | 1582 / 1794 | 1.134 | 0.134 | 29 | 20261105_005539_park_Arena_m1 s1 t5498 19/51; 20261105_005539_park_Arena_m1 s1 t4898 32/60; 20261105_005539_park_Arena_m1 s1 t10298 39/64 | +2.6 |
| MonkeyApprentice [1, 0] | 44 | yes | 152 / 150 | 432 / 486 | 1.125 | 0.125 | 5 | 20261106_190700_volcano_Arena_m1 s0 t6892 11/35; 20261105_203241_supermonkey_Arena_m1 s0 t24870 0/12; 20261106_190700_volcano_Arena_m1 s1 t13492 1/10 | -2.8 |
| MonkeyEngineer [2, 2] | 1 | no | 8 / 8 | 16 / 18 | 1.125 | 0.125 | 0 | 20261104_224338_glacier_Arena_m1 s1 t13195 16/18 | +1.0 |
| MonkeyBuccaneer [2, 1] | 21 | yes | 205 / 203 | 402 / 452 | 1.124 | 0.124 | 4 | 20261104_163025_supermonkey_Arena_m1 s1 t23259 20/48; 20261104_163025_supermonkey_Arena_m1 s1 t19059 0/16; 20261107_003502_frozen_river_Arena_m1 s1 t19794 33/40 | +5.6 |
| NinjaMonkey [1, 0] | 3 | no | 26 / 24 | 26 / 29 | 1.115 | 0.115 | 0 | 20261104_163025_supermonkey_Arena_m1 s0 t32259 8/11; 20261104_163025_supermonkey_Arena_m1 s0 t14259 3/2; 20261104_163025_supermonkey_Arena_m1 s0 t31659 15/16 | +12.7 |
| NinjaMonkey [4, 1] | 5 | yes | 45 / 44 | 255 / 284 | 1.114 | 0.114 | 1 | 20261105_180624_cards_Arena_m1 s1 t21873 50/64; 20261105_180624_cards_Arena_m1 s1 t20073 87/95; 20261105_180624_cards_Arena_m1 s1 t19473 67/70 | -14.0 |
| MonkeyApprentice [3, 2] | 113 | yes | 781 / 742 | 1594 / 1418 | 0.890 | 0.110 | 49 | 20261106_190700_volcano_Arena_m1 s1 t38692 62/16; 20261106_190700_volcano_Arena_m1 s1 t44092 4/44; 20261106_190700_volcano_Arena_m1 s0 t44092 58/27 | +101.9 |
| BombTower [3, 2] | 134 | yes | 867 / 882 | 3516 / 3900 | 1.109 | 0.109 | 72 | 20261105_005539_park_Arena_m1 s0 t43898 52/198; 20261105_005539_park_Arena_m1 s0 t43298 249/198; 20261105_005539_park_Arena_m1 s0 t34298 41/91 | +29.5 |
| MonkeyEngineer [0, 1] | 6 | yes | 22 / 24 | 81 / 89 | 1.099 | 0.099 | 0 | 20261105_184417_wattle_resorts_Arena_m1 s0 t7333 54/57; 20261105_184417_wattle_resorts_Arena_m1 s0 t13933 5/7; 20261105_184417_wattle_resorts_Arena_m1 s0 t14533 0/2 | -1.3 |
| Bloonchipper [2, 4] | 28 | yes | 1017 / 1047 | 1923 / 1746 | 0.908 | 0.092 | 11 | 20261105_132955_swamp_Arena_m1 s1 t38898 285/146; 20261105_132955_swamp_Arena_m1 s1 t38898 101/38; 20261105_132955_swamp_Arena_m1 s1 t38298 155/187 | +88.0 |
| MonkeySub [0, 1] | 2 | no | 8 / 7 | 11 / 12 | 1.091 | 0.091 | 0 | 20261105_003843_battle_river_Arena_m1 s0 t695 11/12; 20261105_003843_battle_river_Arena_m1 s0 t1295 0/0 | +0.0 |
| MonkeyAce aircraft [1, 3] | 17 | yes | 140 / 136 | 2672 / 2431 | 0.910 | 0.090 | 4 | 20261105_155657_battle_sands_Arena_m1 s0 t23058 210/50; 20261105_155657_battle_sands_Arena_m1 s0 t27258 448/418; 20261105_155657_battle_sands_Arena_m1 s0 t32658 338/310 | +28.4 |
| MonkeyAce aircraft [3, 0] | 37 | yes | 186 / 184 | 3873 / 4221 | 1.090 | 0.090 | 14 | 20261105_132955_swamp_Arena_m1 s0 t26898 76/160; 20261105_132955_swamp_Arena_m1 s0 t35298 295/215; 20261105_132955_swamp_Arena_m1 s0 t25098 127/190 | +57.6 |
| BombTower [4, 2] | 19 | yes | 126 / 130 | 1641 / 1496 | 0.912 | 0.088 | 7 | 20261105_005539_park_Arena_m1 s0 t44498 356/200; 20261105_005539_park_Arena_m1 s0 t47498 89/34; 20261105_005539_park_Arena_m1 s0 t44498 188/146 | +265.5 |
| MonkeySub [1, 1] | 6 | yes | 38 / 37 | 137 / 125 | 0.912 | 0.088 | 1 | 20261106_190700_volcano_Arena_m1 s0 t3292 51/38; 20261106_190700_volcano_Arena_m1 s0 t2692 16/17; 20261106_190700_volcano_Arena_m1 s0 t1492 4/4 | +2.0 |
| SuperMonkey [1, 1] | 12 | yes | 412 / 424 | 844 / 917 | 1.086 | 0.086 | 7 | 20261105_015603_yellow_brick_Arena_m1 s1 t24499 97/111; 20261105_015603_yellow_brick_Arena_m1 s1 t22099 98/111; 20261105_015603_yellow_brick_Arena_m1 s1 t21499 39/51 | +10.2 |
| NinjaMonkey [1, 1] | 3 | no | 8 / 10 | 12 / 13 | 1.083 | 0.083 | 0 | 20261104_163025_supermonkey_Arena_m1 s0 t9459 4/5; 20261106_211338_frozen_river_Arena_m1 s1 t1081 2/2; 20261104_163025_supermonkey_Arena_m1 s0 t8859 6/6 | -0.7 |
| Bloonchipper [2, 0] | 37 | yes | 553 / 572 | 840 / 772 | 0.919 | 0.081 | 11 | 20261105_132955_swamp_Arena_m1 s0 t38898 5/28; 20261105_132955_swamp_Arena_m1 s0 t38898 15/36; 20261106_204846_sprinkler_Arena_m1 s0 t24250 41/26 | +28.0 |
| MonkeyApprentice [0, 3] | 24 | yes | 835 / 875 | 1307 / 1411 | 1.080 | 0.080 | 12 | 20261106_190700_volcano_Arena_m1 s1 t28492 6/85; 20261105_203241_supermonkey_Arena_m1 s0 t24270 102/67; 20261105_203241_supermonkey_Arena_m1 s0 t20070 61/88 | -12.0 |
| NinjaMonkey [2, 3] | 43 | yes | 415 / 399 | 1380 / 1278 | 0.926 | 0.074 | 24 | 20261104_163025_supermonkey_Arena_m1 s1 t25059 57/39; 20261104_163025_supermonkey_Arena_m1 s0 t20859 41/28; 20261104_163025_supermonkey_Arena_m1 s0 t32259 40/27 | +23.3 |
| NinjaMonkey [4, 2] | 8 | yes | 98 / 95 | 567 / 530 | 0.935 | 0.065 | 5 | 20261105_180624_cards_Arena_m1 s1 t23673 89/65; 20261105_180624_cards_Arena_m1 s1 t26673 118/139; 20261105_180624_cards_Arena_m1 s1 t25473 68/52 | +244.0 |
| Bloonchipper [1, 2] | 31 | yes | 532 / 531 | 683 / 639 | 0.936 | 0.064 | 4 | 20261106_211338_frozen_river_Arena_m1 s0 t19081 89/36; 20261106_211338_frozen_river_Arena_m1 s0 t18481 39/48; 20261106_211338_frozen_river_Arena_m1 s0 t19681 38/31 | +2.4 |
| MonkeyEngineerSentry [2, 3] | 35 | yes | 248 / 244 | 266 / 249 | 0.936 | 0.064 | 2 | 20261104_224338_glacier_Arena_m1 s1 t17395 14/6; 20261104_224338_glacier_Arena_m1 s1 t19795 16/11; 20261104_224338_glacier_Arena_m1 s1 t16195 6/9 | +4.7 |
| MonkeyApprentice [3, 1] | 22 | yes | 187 / 178 | 387 / 411 | 1.062 | 0.062 | 2 | 20261106_190700_volcano_Arena_m1 s1 t47692 3/10; 20261106_190700_volcano_Arena_m1 s1 t48292 15/22; 20261107_120936_park_Arena_m1 s0 t12826 12/8 | +12.0 |
| MonkeyEngineer [0, 2] | 2 | no | 19 / 17 | 33 / 31 | 0.939 | 0.061 | 0 | 20261105_184417_wattle_resorts_Arena_m1 s0 t8533 25/23; 20261104_224338_glacier_Arena_m1 s1 t12595 8/8 | +2.0 |
| GlueGunner [2, 1] | 29 | yes | 90 / 92 | 35 / 37 | 1.057 | 0.057 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t22458 1/5; 20261105_155657_battle_sands_Arena_m1 s1 t26658 0/3; 20261105_155657_battle_sands_Arena_m1 s1 t18258 2/0 | +5.0 |
| BombTower [2, 0] | 8 | yes | 50 / 49 | 161 / 152 | 0.944 | 0.056 | 1 | 20261105_180624_cards_Arena_m1 s0 t6873 37/30; 20261105_180624_cards_Arena_m1 s0 t6273 21/20; 20261105_180624_cards_Arena_m1 s0 t7473 12/13 | +5.5 |
| MonkeyEngineer [2, 3] | 8 | yes | 66 / 65 | 221 / 209 | 0.946 | 0.054 | 2 | 20261104_224338_glacier_Arena_m1 s1 t17395 40/24; 20261104_224338_glacier_Arena_m1 s1 t20395 23/28; 20261104_224338_glacier_Arena_m1 s1 t16195 18/22 | +3.8 |
| SuperMonkey [0, 1] | 22 | yes | 533 / 539 | 341 / 359 | 1.053 | 0.053 | 4 | 20261105_015603_yellow_brick_Arena_m1 s1 t15499 12/28; 20261105_015603_yellow_brick_Arena_m1 s1 t20899 22/15; 20261105_015603_yellow_brick_Arena_m1 s1 t12499 28/23 | +3.2 |
| MonkeyAce aircraft [3, 2] | 378 | yes | 1928 / 1922 | 36549 / 38468 | 1.053 | 0.053 | 199 | 20261106_190700_volcano_Arena_m1 s0 t27892 160/321; 20261105_180624_cards_Arena_m1 s1 t26673 240/332; 20261105_005539_park_Arena_m1 s0 t37898 177/87 | +44.0 |
| NinjaMonkey [3, 0] | 11 | yes | 90 / 87 | 231 / 243 | 1.052 | 0.052 | 1 | 20261105_192425_farmyard_Arena_m1 s1 t17017 14/21; 20261105_192425_farmyard_Arena_m1 s1 t17617 46/51; 20261105_180624_cards_Arena_m1 s1 t5673 20/20 | +1.7 |
| MonkeyBuccaneer [0, 0] | 10 | yes | 44 / 42 | 156 / 148 | 0.949 | 0.051 | 0 | 20261107_003502_frozen_river_Arena_m1 s1 t14394 10/6; 20261107_160921_ying_yang_Arena_m1 s1 t1668 22/19; 20261107_003502_frozen_river_Arena_m1 s1 t2394 15/14 | +1.4 |
| MonkeyApprentice [2, 3] | 416 | yes | 14348 / 14453 | 21858 / 22978 | 1.051 | 0.051 | 187 | 20261105_132955_swamp_Arena_m1 s1 t38898 26/261; 20261105_132955_swamp_Arena_m1 s1 t38898 365/162; 20261105_132955_swamp_Arena_m1 s1 t38298 4/126 | +88.5 |
| Bloonchipper [3, 2] | 16 | yes | 243 / 245 | 536 / 509 | 0.950 | 0.050 | 7 | 20261104_220549_ying_yang_Arena_m1 s1 t22084 71/57; 20261104_220549_ying_yang_Arena_m1 s1 t24484 63/51; 20261105_203241_supermonkey_Arena_m1 s1 t24870 34/28 | +20.6 |
| DartMonkey [0, 0] | 5 | yes | 23 / 24 | 20 / 19 | 0.950 | 0.050 | 0 | 20261104_224338_glacier_Arena_m1 s0 t2995 6/5; 20261104_224338_glacier_Arena_m1 s0 t595 5/5; 20261104_224338_glacier_Arena_m1 s0 t19795 4/4 | -44.0 |
| MonkeyApprentice [0, 0] | 90 | yes | 358 / 349 | 702 / 737 | 1.050 | 0.050 | 9 | 20261106_190700_volcano_Arena_m1 s1 t39292 5/21; 20261106_190700_volcano_Arena_m1 s1 t26092 11/24; 20261106_190700_volcano_Arena_m1 s1 t34492 3/11 | +16.7 |
| MonkeyBuccaneer [3, 2] | 11 | yes | 384 / 382 | 1282 / 1344 | 1.048 | 0.048 | 4 | 20261105_172851_riverside_Arena_m1 s1 t24498 221/251; 20261105_172851_riverside_Arena_m1 s1 t24498 353/366; 20261104_163025_supermonkey_Arena_m1 s1 t32259 182/192 | +30.4 |
| MonkeyAce aircraft [2, 1] | 51 | yes | 228 / 228 | 1185 / 1128 | 0.952 | 0.048 | 9 | 20261105_180624_cards_Arena_m1 s0 t9873 99/69; 20261105_185204_cards_Arena_m1 s1 t8820 98/116; 20261105_172851_riverside_Arena_m1 s0 t16098 51/37 | +1.2 |
| NinjaMonkey [3, 1] | 32 | yes | 217 / 205 | 895 / 852 | 0.952 | 0.048 | 13 | 20261105_180624_cards_Arena_m1 s1 t23673 40/15; 20261105_180624_cards_Arena_m1 s1 t15273 43/57; 20261105_180624_cards_Arena_m1 s1 t24273 43/29 | +4.8 |
| MonkeySub [0, 0] | 4 | no | 26 / 24 | 43 / 41 | 0.953 | 0.047 | 0 | 20261105_003843_battle_river_Arena_m1 s1 t1895 13/11; 20261104_220549_ying_yang_Arena_m1 s0 t1084 9/9; 20261104_220549_ying_yang_Arena_m1 s0 t1684 12/12 | +0.5 |
| BombTower [2, 1] | 27 | yes | 172 / 168 | 280 / 293 | 1.046 | 0.046 | 7 | 20261105_180624_cards_Arena_m1 s0 t9873 5/13; 20261105_180624_cards_Arena_m1 s0 t12273 16/8; 20261105_005539_park_Arena_m1 s0 t10898 23/30 | +0.4 |
| MonkeyApprentice [2, 1] | 153 | yes | 841 / 825 | 2021 / 2114 | 1.046 | 0.046 | 26 | 20261105_184417_wattle_resorts_Arena_m1 s1 t15133 13/30; 20261105_203241_supermonkey_Arena_m1 s1 t22470 29/15; 20261105_203241_supermonkey_Arena_m1 s1 t26070 9/23 | +9.1 |
| MonkeyEngineer [1, 2] | 18 | yes | 81 / 73 | 175 / 183 | 1.046 | 0.046 | 0 | 20261106_220220_game_Arena_m1 s0 t10473 6/8; 20261106_220220_game_Arena_m1 s0 t11673 5/7; 20261106_220220_game_Arena_m1 s0 t14073 6/8 | +0.1 |
| Bloonchipper [3, 1] | 4 | no | 55 / 56 | 66 / 69 | 1.045 | 0.045 | 1 | 20261105_131921_battle_sands_Arena_m1 s0 t17852 23/28; 20261105_111911_mine_Arena_m1 s1 t17521 22/20; 20261105_111911_mine_Arena_m1 s1 t18721 19/19 | -5.8 |
| SuperMonkey [2, 2] | 32 | yes | 1979 / 1969 | 5047 / 4831 | 0.957 | 0.043 | 19 | 20261105_005539_park_Arena_m1 s1 t28898 131/72; 20261105_005539_park_Arena_m1 s1 t33698 73/132; 20261105_005539_park_Arena_m1 s1 t29498 126/74 | -2.0 |
| MonkeyEngineerSentry [1, 2] | 32 | yes | 129 / 127 | 171 / 178 | 1.041 | 0.041 | 0 | 20261106_220220_game_Arena_m1 s0 t15873 0/4; 20261106_220220_game_Arena_m1 s0 t11073 2/4; 20261104_224338_glacier_Arena_m1 s1 t13195 7/8 | +0.1 |
| MonkeyAce aircraft [0, 1] | 55 | yes | 175 / 175 | 670 / 697 | 1.040 | 0.040 | 4 | 20261105_185204_cards_Arena_m1 s1 t8820 74/63; 20261105_131921_battle_sands_Arena_m1 s1 t13652 11/21; 20261105_005539_park_Arena_m1 s0 t13898 28/35 | +4.0 |
| SuperMonkey [2, 3] | 47 | yes | 4638 / 4999 | 14759 / 15320 | 1.038 | 0.038 | 29 | 20261105_005539_park_Arena_m1 s1 t44498 619/822; 20261105_005539_park_Arena_m1 s1 t40298 567/373; 20261105_005539_park_Arena_m1 s1 t43898 1097/931 | -28.0 |
| BoomerangThrower [4, 2] | 12 | yes | 147 / 80 | 1580 / 1521 | 0.963 | 0.037 | 9 | 20261106_204846_sprinkler_Arena_m1 s0 t18250 300/188; 20261106_204846_sprinkler_Arena_m1 s0 t24850 386/430; 20261106_204846_sprinkler_Arena_m1 s0 t22450 114/144 | +60.1 |
| MonkeyApprentice [2, 2] | 320 | yes | 1735 / 1684 | 5318 / 5513 | 1.037 | 0.037 | 92 | 20261106_190700_volcano_Arena_m1 s0 t27892 39/68; 20261105_132955_swamp_Arena_m1 s1 t22098 22/51; 20261105_155657_battle_sands_Arena_m1 s1 t24258 73/45 | +66.7 |
| BoomerangThrower [2, 3] | 34 | yes | 442 / 423 | 2339 / 2424 | 1.036 | 0.036 | 9 | 20261105_015603_yellow_brick_Arena_m1 s1 t22099 139/191; 20261105_015603_yellow_brick_Arena_m1 s1 t23899 130/152; 20261105_015603_yellow_brick_Arena_m1 s1 t25099 183/163 | +7.1 |
| Bloonchipper [0, 1] | 26 | yes | 310 / 310 | 358 / 371 | 1.036 | 0.036 | 1 | 20261105_155657_battle_sands_Arena_m1 s0 t26658 18/23; 20261105_155657_battle_sands_Arena_m1 s0 t23058 19/23; 20261105_155657_battle_sands_Arena_m1 s0 t33858 14/10 | +19.2 |
| SuperMonkey [2, 1] | 5 | yes | 286 / 282 | 538 / 557 | 1.035 | 0.035 | 2 | 20261105_005539_park_Arena_m1 s1 t24698 185/212; 20261105_005539_park_Arena_m1 s1 t27098 118/107; 20261105_005539_park_Arena_m1 s1 t25298 119/109 | +35.8 |
| NinjaMonkey [0, 0] | 19 | yes | 147 / 143 | 173 / 167 | 0.965 | 0.035 | 2 | 20261104_163025_supermonkey_Arena_m1 s0 t28659 8/2; 20261104_163025_supermonkey_Arena_m1 s0 t30459 16/11; 20261104_163025_supermonkey_Arena_m1 s0 t25059 16/13 | +7.6 |
| MonkeyApprentice [0, 1] | 17 | yes | 88 / 91 | 145 / 150 | 1.034 | 0.034 | 0 | 20261106_190700_volcano_Arena_m1 s1 t26692 7/11; 20261106_211338_frozen_river_Arena_m1 s0 t8281 10/8; 20261106_190700_volcano_Arena_m1 s1 t29092 0/2 | +0.1 |
| MonkeyEngineer [0, 3] | 6 | yes | 58 / 54 | 128 / 124 | 0.969 | 0.031 | 0 | 20261105_184417_wattle_resorts_Arena_m1 s0 t9733 87/83; 20261105_184417_wattle_resorts_Arena_m1 s0 t10333 16/17; 20261105_184417_wattle_resorts_Arena_m1 s0 t12733 7/6 | +6.5 |
| NinjaMonkey [2, 2] | 13 | yes | 113 / 105 | 339 / 349 | 1.029 | 0.029 | 2 | 20261104_163025_supermonkey_Arena_m1 s1 t16659 37/46; 20261104_163025_supermonkey_Arena_m1 s1 t13059 38/30; 20261104_163025_supermonkey_Arena_m1 s1 t17859 18/22 | +1.4 |
| MonkeyApprentice [1, 1] | 146 | yes | 776 / 754 | 1951 / 1894 | 0.971 | 0.029 | 14 | 20261106_190700_volcano_Arena_m1 s1 t15292 31/15; 20261106_190700_volcano_Arena_m1 s1 t16492 13/3; 20261105_203241_supermonkey_Arena_m1 s1 t21270 7/15 | +3.8 |
| SuperMonkey [0, 2] | 5 | yes | 252 / 252 | 396 / 385 | 0.972 | 0.028 | 0 | 20261104_163025_supermonkey_Arena_m1 s1 t28659 81/73; 20261104_163025_supermonkey_Arena_m1 s1 t26859 91/85; 20261104_163025_supermonkey_Arena_m1 s1 t28059 81/84 | +21.6 |
| MonkeyApprentice [2, 4] | 46 | yes | 1628 / 1646 | 1605 / 1648 | 1.027 | 0.027 | 22 | 20261105_002320_ying_yang_Arena_m1 s1 t20464 27/92; 20261106_190700_volcano_Arena_m1 s1 t41692 88/45; 20261106_190700_volcano_Arena_m1 s1 t44692 77/45 | +98.5 |
| MonkeyApprentice [4, 2] | 71 | yes | 598 / 576 | 1664 / 1621 | 0.974 | 0.026 | 33 | 20261106_190700_volcano_Arena_m1 s1 t42292 38/8; 20261106_190700_volcano_Arena_m1 s1 t42892 14/41; 20261105_155657_battle_sands_Arena_m1 s1 t39858 40/15 | +49.3 |
| Bloonchipper [2, 3] | 264 | yes | 8619 / 8857 | 20280 / 20798 | 1.026 | 0.026 | 124 | 20261105_005539_park_Arena_m1 s0 t44498 62/297; 20261105_005539_park_Arena_m1 s0 t43898 94/285; 20261105_005539_park_Arena_m1 s0 t43298 364/184 | +79.9 |
| BananaFarm [2, 1] | 101 | yes | 1 / 0 | 161 / 157 (cash 9660 / 9420) | 0.975 | 0.025 | 0 | 20261105_111911_mine_Arena_m1 s0 t10921 2/3; 20261106_190700_volcano_Arena_m1 s0 t17692 4/3; 20261106_190700_volcano_Arena_m1 s0 t18292 2/1 | +24.0 |
| MonkeyAce aircraft [1, 2] | 77 | yes | 338 / 336 | 1335 / 1302 | 0.975 | 0.025 | 14 | 20261105_155657_battle_sands_Arena_m1 s0 t18258 75/45; 20261105_145045_battle_sands_Arena_m1 s1 t18842 31/22; 20261104_163025_supermonkey_Arena_m1 s0 t2859 18/9 | +4.0 |
| BoomerangThrower [2, 4] | 6 | yes | 126 / 120 | 1144 / 1116 | 0.976 | 0.024 | 0 | 20261106_204846_sprinkler_Arena_m1 s0 t17050 167/153; 20261106_204846_sprinkler_Arena_m1 s0 t14650 211/198; 20261106_204846_sprinkler_Arena_m1 s0 t16450 218/212 | +2.5 |
| BananaFarm [1, 0] | 299 | yes | 0 / 0 | 347 / 339 (cash 20820 / 20340) | 0.977 | 0.023 | 0 | 20261106_211338_frozen_river_Arena_m1 s0 t15481 2/1; 20261105_203241_supermonkey_Arena_m1 s1 t18270 1/0; 20261105_155657_battle_sands_Arena_m1 s1 t6858 0/1 | +4.8 |
| BananaFarm [2, 0] | 1254 | yes | 11 / 0 | 2357 / 2305 (cash 141420 / 138300) | 0.978 | 0.022 | 0 | 20261105_233254_farmyard_Arena_m1 s0 t9902 0/2; 20261105_132955_swamp_Arena_m1 s0 t13098 3/1; 20261105_132955_swamp_Arena_m1 s0 t13098 3/1 | +17.5 |
| MonkeyAce aircraft [1, 0] | 101 | yes | 448 / 440 | 1723 / 1685 | 0.978 | 0.022 | 9 | 20261105_132955_swamp_Arena_m1 s0 t16098 32/16; 20261105_185204_cards_Arena_m1 s1 t3420 44/29; 20261105_131921_battle_sands_Arena_m1 s0 t7052 40/32 | +3.1 |
| MonkeyAce aircraft [0, 2] | 11 | yes | 35 / 35 | 240 / 235 | 0.979 | 0.021 | 0 | 20261105_015603_yellow_brick_Arena_m1 s0 t17299 6/2; 20261105_015603_yellow_brick_Arena_m1 s0 t17899 16/13; 20261105_015603_yellow_brick_Arena_m1 s0 t18499 41/39 | -0.5 |
| MonkeyApprentice [2, 0] | 89 | yes | 330 / 309 | 963 / 983 | 1.021 | 0.021 | 9 | 20261104_163025_supermonkey_Arena_m1 s1 t2259 0/18; 20261106_211338_frozen_river_Arena_m1 s0 t23881 27/11; 20261105_203241_supermonkey_Arena_m1 s0 t10470 17/7 | +2.8 |
| SuperMonkey [2, 0] | 4 | no | 231 / 235 | 530 / 519 | 0.979 | 0.021 | 2 | 20261105_005539_park_Arena_m1 s1 t21098 22/46; 20261105_005539_park_Arena_m1 s1 t22298 159/135; 20261105_005539_park_Arena_m1 s1 t21698 170/157 | +60.8 |
| MonkeyBuccaneer [1, 1] | 58 | yes | 663 / 645 | 1790 / 1753 | 0.979 | 0.021 | 10 | 20261105_172851_riverside_Arena_m1 s1 t22698 17/4; 20261105_172851_riverside_Arena_m1 s1 t15498 64/52; 20261107_160921_ying_yang_Arena_m1 s1 t8268 52/42 | +4.2 |
| MonkeyAce aircraft [2, 3] | 17 | yes | 149 / 149 | 3298 / 3360 | 1.019 | 0.019 | 6 | 20261105_155657_battle_sands_Arena_m1 s0 t40458 305/409; 20261105_180624_cards_Arena_m1 s1 t26673 383/301; 20261105_155657_battle_sands_Arena_m1 s0 t39858 248/299 | +5.1 |
| MonkeySub [3, 1] | 8 | yes | 93 / 89 | 268 / 273 | 1.019 | 0.019 | 1 | 20261104_220549_ying_yang_Arena_m1 s0 t4684 26/33; 20261104_220549_ying_yang_Arena_m1 s0 t5884 37/34; 20261104_220549_ying_yang_Arena_m1 s0 t4084 42/44 | +0.4 |
| MonkeyAce aircraft [2, 2] | 136 | yes | 607 / 602 | 5695 / 5800 | 1.018 | 0.018 | 38 | 20261104_163025_supermonkey_Arena_m1 s0 t32259 58/94; 20261105_015603_yellow_brick_Arena_m1 s0 t23899 103/123; 20261105_015603_yellow_brick_Arena_m1 s0 t21499 70/85 | +10.8 |
| MonkeySub [2, 3] | 47 | yes | 1042 / 1114 | 1862 / 1896 | 1.018 | 0.018 | 27 | 20261106_190700_volcano_Arena_m1 s0 t44692 192/117; 20261106_190700_volcano_Arena_m1 s0 t44092 186/143; 20261106_190700_volcano_Arena_m1 s0 t40492 39/76 | +32.1 |
| Bloonchipper [0, 2] | 4 | no | 56 / 55 | 58 / 57 | 0.983 | 0.017 | 0 | 20261106_220220_game_Arena_m1 s1 t14073 7/6; 20261106_220220_game_Arena_m1 s1 t14673 16/16; 20261105_172851_riverside_Arena_m1 s0 t15498 16/16 | -2.2 |
| MonkeySub [2, 1] | 21 | yes | 240 / 231 | 658 / 647 | 0.983 | 0.017 | 6 | 20261106_190700_volcano_Arena_m1 s0 t15892 39/30; 20261106_190700_volcano_Arena_m1 s0 t14692 8/16; 20261106_190700_volcano_Arena_m1 s0 t12292 40/47 | +9.0 |
| Bloonchipper [1, 4] | 1 | no | 50 / 51 | 68 / 69 | 1.015 | 0.015 | 0 | 20261105_155657_battle_sands_Arena_m1 s0 t33858 68/69 | +6.0 |
| BananaFarm [0, 0] | 70 | yes | 0 / 0 | 71 / 70 (cash 4260 / 4200) | 0.986 | 0.014 | 0 | 20261106_211338_frozen_river_Arena_m1 s0 t17281 1/0; 20261105_111911_mine_Arena_m1 s1 t12721 1/0; 20261106_190700_volcano_Arena_m1 s1 t892 0/1 | +8.3 |
| SuperMonkey [1, 0] | 12 | yes | 241 / 237 | 508 / 501 | 0.986 | 0.014 | 7 | 20261105_005539_park_Arena_m1 s1 t16298 51/88; 20261105_005539_park_Arena_m1 s1 t18098 76/45; 20261105_005539_park_Arena_m1 s1 t20498 72/46 | +3.7 |
| MonkeyEngineer [0, 0] | 26 | yes | 170 / 166 | 368 / 373 | 1.014 | 0.014 | 1 | 20261105_184417_wattle_resorts_Arena_m1 s0 t8533 8/19; 20261105_184417_wattle_resorts_Arena_m1 s0 t2533 23/19; 20261105_184417_wattle_resorts_Arena_m1 s0 t4933 22/19 | +7.5 |
| NinjaMonkey [2, 1] | 4 | no | 25 / 24 | 76 / 75 | 0.987 | 0.013 | 0 | 20261104_163025_supermonkey_Arena_m1 s0 t10059 18/16; 20261104_163025_supermonkey_Arena_m1 s1 t9459 39/40; 20261104_163025_supermonkey_Arena_m1 s0 t10659 11/11 | -1.0 |
| DartMonkey [3, 2] | 35 | yes | 108 / 95 | 305 / 309 | 1.013 | 0.013 | 2 | 20261104_224338_glacier_Arena_m1 s0 t14995 10/17; 20261104_224338_glacier_Arena_m1 s0 t17395 32/25; 20261104_224338_glacier_Arena_m1 s0 t2995 4/8 | +1.5 |
| Bloonchipper [0, 0] | 476 | yes | 5682 / 5737 | 6525 / 6442 | 0.987 | 0.013 | 32 | 20261106_211338_frozen_river_Arena_m1 s0 t19081 58/27; 20261104_163025_supermonkey_Arena_m1 s0 t23259 43/21; 20261105_132955_swamp_Arena_m1 s0 t32898 54/32 | +8.9 |
| BananaFarm [4, 2] | 73 | yes | 0 / 0 | 88 / 89 (cash 79200 / 80100) | 1.011 | 0.011 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t41058 0/1; 20261105_155657_battle_sands_Arena_m1 s1 t29658 1/1; 20261105_155657_battle_sands_Arena_m1 s1 t30258 1/1 | +3.5 |
| BananaFarm [3, 0] | 441 | yes | 0 / 0 | 1212 / 1199 (cash 72720 / 71940) | 0.989 | 0.011 | 0 | 20261106_190700_volcano_Arena_m1 s1 t17692 10/7; 20261107_120936_park_Arena_m1 s1 t15826 7/4; 20261105_203241_supermonkey_Arena_m1 s0 t24870 2/4 | +48.2 |
| MonkeyAce aircraft [0, 0] | 125 | yes | 389 / 388 | 1346 / 1360 | 1.010 | 0.010 | 8 | 20261105_132955_swamp_Arena_m1 s0 t18498 3/15; 20261106_220220_game_Arena_m1 s1 t5073 16/10; 20261105_132955_swamp_Arena_m1 s0 t17898 28/34 | +5.6 |
| Bloonchipper [0, 3] | 33 | yes | 1011 / 1009 | 1585 / 1570 | 0.991 | 0.009 | 11 | 20261105_155657_battle_sands_Arena_m1 s0 t40458 57/103; 20261105_155657_battle_sands_Arena_m1 s0 t43458 108/89; 20261105_155657_battle_sands_Arena_m1 s0 t35058 23/7 | +15.6 |
| BananaFarm [3, 2] | 43 | yes | 0 / 0 | 112 / 111 (cash 10080 / 9990) | 0.991 | 0.009 | 0 | 20261106_190700_volcano_Arena_m1 s0 t45892 2/1; 20261105_155657_battle_sands_Arena_m1 s1 t35658 2/2; 20261105_155657_battle_sands_Arena_m1 s1 t36258 5/5 | +41.8 |
| DartMonkey [2, 3] | 21 | yes | 94 / 89 | 229 / 227 | 0.991 | 0.009 | 3 | 20261104_224338_glacier_Arena_m1 s0 t11395 15/8; 20261104_224338_glacier_Arena_m1 s0 t16795 10/15; 20261104_224338_glacier_Arena_m1 s0 t17395 32/37 | +1.5 |
| BombTower [2, 2] | 20 | yes | 155 / 155 | 355 / 352 | 0.992 | 0.008 | 4 | 20261105_180624_cards_Arena_m1 s0 t16473 42/37; 20261105_180624_cards_Arena_m1 s0 t19473 26/31; 20261105_180624_cards_Arena_m1 s0 t20073 15/20 | +4.9 |
| MonkeyAce aircraft [4, 1] | 5 | yes | 306 / 291 | 1075 / 1066 | 0.992 | 0.008 | 3 | 20261105_132955_swamp_Arena_m1 s0 t35298 431/238; 20261105_132955_swamp_Arena_m1 s0 t38898 271/411; 20261105_132955_swamp_Arena_m1 s0 t38298 287/323 | +186.4 |
| MonkeyBuccaneer [0, 3] | 6 | yes | 30 / 29 | 125 / 124 | 0.992 | 0.008 | 2 | 20261104_163025_supermonkey_Arena_m1 s1 t9459 7/0; 20261104_163025_supermonkey_Arena_m1 s1 t23259 0/7; 20261104_163025_supermonkey_Arena_m1 s1 t30459 8/6 | +16.3 |
| Bloonchipper [1, 1] | 138 | yes | 2283 / 2302 | 2654 / 2633 | 0.992 | 0.008 | 10 | 20261106_211338_frozen_river_Arena_m1 s0 t20281 28/42; 20261105_002320_ying_yang_Arena_m1 s0 t19864 31/40; 20261105_002320_ying_yang_Arena_m1 s0 t15064 29/21 | +7.9 |
| BombTower [0, 0] | 36 | yes | 105 / 104 | 264 / 266 | 1.008 | 0.008 | 1 | 20261105_180624_cards_Arena_m1 s0 t3873 18/9; 20261105_005539_park_Arena_m1 s0 t16898 2/5; 20261105_180624_cards_Arena_m1 s0 t3873 14/16 | +5.2 |
| SuperMonkey [1, 2] | 3 | no | 91 / 88 | 267 / 269 | 1.007 | 0.007 | 1 | 20261104_163025_supermonkey_Arena_m1 s1 t30459 155/169; 20261104_163025_supermonkey_Arena_m1 s1 t29859 71/60; 20261104_163025_supermonkey_Arena_m1 s1 t31059 41/40 | +14.0 |
| NinjaMonkey [3, 2] | 85 | yes | 681 / 682 | 2943 / 2921 | 0.993 | 0.007 | 32 | 20261104_163025_supermonkey_Arena_m1 s0 t32259 76/44; 20261104_163025_supermonkey_Arena_m1 s0 t27459 31/48; 20261106_211338_frozen_river_Arena_m1 s1 t5281 39/55 | +11.2 |
| MonkeyAce aircraft [2, 0] | 11 | yes | 48 / 46 | 232 / 231 | 0.996 | 0.004 | 0 | 20261106_220220_game_Arena_m1 s1 t11073 13/17; 20261105_155657_battle_sands_Arena_m1 s0 t18858 19/15; 20261106_190700_volcano_Arena_m1 s0 t14092 46/43 | +1.4 |
| NinjaMonkey [2, 0] | 29 | yes | 214 / 203 | 508 / 506 | 0.996 | 0.004 | 1 | 20261105_192425_farmyard_Arena_m1 s1 t10417 27/19; 20261105_192425_farmyard_Arena_m1 s1 t8617 10/14; 20261105_192425_farmyard_Arena_m1 s1 t5617 25/26 | +0.4 |
| Bloonchipper [1, 3] | 24 | yes | 751 / 756 | 1308 / 1313 | 1.004 | 0.004 | 6 | 20261106_211338_frozen_river_Arena_m1 s0 t23281 87/105; 20261106_211338_frozen_river_Arena_m1 s0 t23281 172/156; 20261106_211338_frozen_river_Arena_m1 s0 t25681 53/43 | +25.1 |
| MonkeyAce aircraft [1, 1] | 33 | yes | 148 / 145 | 526 / 528 | 1.004 | 0.004 | 2 | 20261105_005539_park_Arena_m1 s0 t19298 22/12; 20261105_145045_battle_sands_Arena_m1 s1 t9242 64/71; 20261105_015603_yellow_brick_Arena_m1 s0 t5899 8/13 | +0.8 |
| MonkeyApprentice [1, 2] | 29 | yes | 152 / 148 | 341 / 342 | 1.003 | 0.003 | 5 | 20261106_190700_volcano_Arena_m1 s1 t42292 12/20; 20261106_190700_volcano_Arena_m1 s0 t14092 33/26; 20261106_190700_volcano_Arena_m1 s1 t42892 4/10 | +25.4 |
| Bloonchipper [2, 1] | 132 | yes | 2052 / 2091 | 2486 / 2479 | 0.997 | 0.003 | 13 | 20261107_003502_frozen_river_Arena_m1 s0 t21594 71/32; 20261105_203241_supermonkey_Arena_m1 s1 t23670 24/50; 20261105_155657_battle_sands_Arena_m1 s0 t35058 20/9 | +8.7 |
| Bloonchipper [1, 0] | 94 | yes | 1353 / 1378 | 1480 / 1477 | 0.998 | 0.002 | 4 | 20261104_163025_supermonkey_Arena_m1 s0 t23859 12/20; 20261106_211338_frozen_river_Arena_m1 s0 t15481 45/38; 20261105_185204_cards_Arena_m1 s1 t8820 26/31 | +3.3 |
| Bloonchipper [2, 2] | 212 | yes | 3420 / 3466 | 5238 / 5247 | 1.002 | 0.002 | 48 | 20261106_190700_volcano_Arena_m1 s1 t21892 62/28; 20261106_190700_volcano_Arena_m1 s1 t28492 61/92; 20261105_203241_supermonkey_Arena_m1 s1 t27270 25/52 | +12.7 |
| MonkeyBuccaneer [0, 1] | 7 | yes | 80 / 78 | 300 / 300 | 1.000 | 0.000 | 0 | 20261107_160921_ying_yang_Arena_m1 s1 t3468 53/53; 20261107_160921_ying_yang_Arena_m1 s1 t4068 49/49; 20261107_160921_ying_yang_Arena_m1 s1 t5268 44/44 | +0.0 |
| BoomerangThrower [2, 2] | 4 | no | 13 / 12 | 67 / 67 | 1.000 | 0.000 | 0 | 20261105_015603_yellow_brick_Arena_m1 s1 t12499 20/17; 20261105_015603_yellow_brick_Arena_m1 s1 t13099 17/20; 20261105_015603_yellow_brick_Arena_m1 s1 t13699 30/30 | -0.5 |
| BombTower [3, 1] | 1 | no | 1 / 1 | 0 / 0 | inf | 0.000 | 0 | 20261105_015603_yellow_brick_Arena_m1 s1 t17899 0/0 | +27.0 |
| MonkeyEngineerSentry [1, 0] | 3 | no | 8 / 8 | 13 / 13 | 1.000 | 0.000 | 0 | 20261105_184417_wattle_resorts_Arena_m1 s0 t12133 0/0; 20261106_220220_game_Arena_m1 s0 t3273 10/10; 20261106_220220_game_Arena_m1 s0 t3873 3/3 | +1.7 |
| GlueGunner [0, 2] | 13 | yes | 42 / 45 | 2 / 2 | 1.000 | 0.000 | 0 | 20261105_203241_supermonkey_Arena_m1 s0 t26070 0/2; 20261105_203241_supermonkey_Arena_m1 s0 t24270 1/0; 20261105_203241_supermonkey_Arena_m1 s0 t27270 1/0 | -4.3 |
| DartMonkey [1, 2] | 1 | no | 3 / 3 | 1 / 1 | 1.000 | 0.000 | 0 | 20261104_224338_glacier_Arena_m1 s0 t4195 1/1 | +0.0 |
| DartMonkey [1, 3] | 4 | no | 11 / 11 | 24 / 24 | 1.000 | 0.000 | 0 | 20261104_224338_glacier_Arena_m1 s0 t5395 13/13; 20261104_224338_glacier_Arena_m1 s0 t5995 8/8; 20261104_224338_glacier_Arena_m1 s0 t6595 1/1 | +0.0 |
| MonkeyEngineerSentry [2, 2] | 2 | no | 11 / 11 | 6 / 6 | 1.000 | 0.000 | 0 | 20261104_224338_glacier_Arena_m1 s1 t13795 3/3; 20261104_224338_glacier_Arena_m1 s1 t14395 3/3 | +0.0 |
| DartMonkey [1, 0] | 2 | no | 6 / 6 | 3 / 3 | 1.000 | 0.000 | 0 | 20261104_224338_glacier_Arena_m1 s0 t14395 2/2; 20261104_224338_glacier_Arena_m1 s0 t14995 1/1 | -2.0 |
| GlueGunner [0, 0] | 1 | no | 5 / 5 | 0 / 0 | inf | 0.000 | 0 | 20261124_162717_wattle_resorts_Training_m1 s0 t6541 0/0 | +0.0 |
| MonkeyEngineerSentry [1, 1] | 2 | no | 10 / 9 | 16 / 16 | 1.000 | 0.000 | 0 | 20261106_220220_game_Arena_m1 s0 t3873 5/5; 20261106_220220_game_Arena_m1 s0 t4473 11/11 | +0.0 |
| BananaFarm [1, 1] | 15 | yes | 0 / 0 | 16 / 16 (cash 960 / 960) | 1.000 | 0.000 | 0 | 20261105_111911_mine_Arena_m1 s0 t9121 0/1; 20261106_190700_volcano_Arena_m1 s0 t17092 2/1; 20261105_111911_mine_Arena_m1 s0 t8521 1/1 | +10.7 |
| BananaFarm [0, 1] | 3 | no | 0 / 0 | 3 / 3 (cash 180 / 180) | 1.000 | 0.000 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t9858 1/1; 20261103_153445_frozen_river_Arena_m1 s0 t11034 1/1; 20261103_153445_frozen_river_Arena_m1 s0 t11634 1/1 | -0.7 |
| BananaFarm [3, 1] | 49 | yes | 0 / 0 | 120 / 120 (cash 7200 / 7200) | 1.000 | 0.000 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t24258 2/2; 20261105_155657_battle_sands_Arena_m1 s1 t24858 2/2; 20261105_155657_battle_sands_Arena_m1 s1 t25458 1/1 | +24.6 |
| GlueGunner [2, 2] | 27 | yes | 120 / 122 | 0 / 0 | inf | 0.000 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t24858 0/0; 20261105_155657_battle_sands_Arena_m1 s1 t25458 0/0; 20261105_155657_battle_sands_Arena_m1 s1 t26058 0/0 | +3.8 |
| BananaFarm [4, 0] | 17 | yes | 0 / 0 | 22 / 22 (cash 13200 / 13200) | 1.000 | 0.000 | 0 | 20261105_155657_battle_sands_Arena_m1 s0 t30858 1/1; 20261105_155657_battle_sands_Arena_m1 s0 t31458 1/1; 20261105_155657_battle_sands_Arena_m1 s0 t32058 1/1 | +4.3 |
| BananaFarm [4, 1] | 9 | yes | 0 / 0 | 13 / 13 (cash 7800 / 7800) | 1.000 | 0.000 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t32658 2/2; 20261105_155657_battle_sands_Arena_m1 s1 t36258 2/2; 20261105_155657_battle_sands_Arena_m1 s1 t37458 1/1 | -20.3 |
| GlueGunner [4, 2] | 4 | no | 10 / 9 | 2 / 2 | 1.000 | 0.000 | 0 | 20261105_155657_battle_sands_Arena_m1 s1 t38658 0/0; 20261105_155657_battle_sands_Arena_m1 s1 t39258 0/0; 20261105_155657_battle_sands_Arena_m1 s1 t40458 1/1 | -9.8 |
| MonkeyBuccaneer [1, 0] | 1 | no | 12 / 12 | 14 / 14 | 1.000 | 0.000 | 0 | 20261107_003502_frozen_river_Arena_m1 s1 t6594 14/14 | +3.0 |
| MonkeyBuccaneer [2, 2] | 16 | yes | 217 / 203 | 560 / 560 | 1.000 | 0.000 | 2 | 20261107_003502_frozen_river_Arena_m1 s1 t16194 25/30; 20261107_003502_frozen_river_Arena_m1 s1 t17394 33/38; 20261107_003502_frozen_river_Arena_m1 s1 t16194 41/37 | +1.8 |
| MonkeyBuccaneer [0, 4] | 1 | no | 7 / 7 | 16 / 16 | 1.000 | 0.000 | 0 | 20261107_003502_frozen_river_Arena_m1 s1 t25794 16/16 | +29.0 |
| BananaFarm [0, 2] | 7 | yes | 0 / 0 | 7 / 7 (cash 630 / 630) | 1.000 | 0.000 | 0 | 20261103_153445_frozen_river_Arena_m1 s0 t12834 1/1; 20261103_153445_frozen_river_Arena_m1 s0 t14034 1/1; 20261103_153445_frozen_river_Arena_m1 s0 t14634 1/1 | -0.9 |
| MonkeySub [1, 0] | 1 | no | 6 / 6 | 24 / 24 | 1.000 | 0.000 | 0 | 20261105_003843_battle_river_Arena_m1 s1 t3095 24/24 | +0.0 |
| BananaFarm [2, 3] | 4 | no | 4 / 0 | 0 / 0 (cash 0 / 0) | inf | 0.000 | 0 | 20261105_132955_swamp_Arena_m1 s1 t12498 0/0; 20261105_132955_swamp_Arena_m1 s1 t13098 0/0; 20261105_132955_swamp_Arena_m1 s1 t13698 0/0 | +0.0 |
| BananaFarm [2, 4] | 66 | yes | 66 / 0 | 0 / 0 (cash 0 / 0) | inf | 0.000 | 0 | 20261105_132955_swamp_Arena_m1 s1 t15498 0/0; 20261105_132955_swamp_Arena_m1 s1 t16098 0/0; 20261105_132955_swamp_Arena_m1 s1 t16698 0/0 | +299.3 |
| BananaFarm [2, 2] | 3 | no | 0 / 0 | 3 / 3 (cash 270 / 270) | 1.000 | 0.000 | 0 | 20261105_132955_swamp_Arena_m1 s1 t24498 1/1; 20261105_132955_swamp_Arena_m1 s1 t25098 1/1; 20261105_132955_swamp_Arena_m1 s1 t28098 1/1 | +634.0 |

## (3) Per tower type

- BananaFarm: differs: sim pops fewer (447 sim / 461 real over 80 forks, 67 within 10 %)
- Bloonchipper: differs: sim pops more (46146 sim / 46107 real over 1390 forks, 925 within 10 %)
- BombTower: differs: sim pops more (6426 sim / 6202 real over 216 forks, 89 within 10 %)
- BoomerangThrower: differs: sim pops more (5219 sim / 5208 real over 57 forks, 32 within 10 %)
- DartMonkey: differs: sim pops fewer (539 sim / 543 real over 41 forks, 30 within 10 %)
- DartlingGun: differs: sim pops more (8265 sim / 6118 real over 148 forks, 24 within 10 %)
- GlueGunner: differs: sim pops more (5 sim / 1 real over 1 forks, 0 within 10 %)
- MonkeyAce aircraft: differs: sim pops more (62988 sim / 60825 real over 941 forks, 491 within 10 %)
- MonkeyApprentice: differs: sim pops more (42494 sim / 41256 real over 1375 forks, 617 within 10 %)
- MonkeyBuccaneer: differs: sim pops more (4798 sim / 4718 real over 128 forks, 87 within 10 %)
- MonkeyEngineer: differs: sim pops fewer (1063 sim / 1121 real over 67 forks, 42 within 10 %)
- MonkeyEngineerSentry: differs: sim pops fewer (556 sim / 660 real over 80 forks, 38 within 10 %)
- MonkeySub: differs: sim pops more (4129 sim / 3960 real over 110 forks, 39 within 10 %)
- NinjaMonkey: differs: sim pops fewer (7381 sim / 7518 real over 255 forks, 132 within 10 %)
- SpikeFactory: differs: sim pops fewer (396 sim / 489 real over 25 forks, 7 within 10 %)
- SuperMonkey: differs: sim pops more (23777 sim / 23387 real over 141 forks, 54 within 10 %)
