# Spot and round facts (2026-11-25)

Written from `tools/spot_facts.py` (`spots --maps ...`, `rounds --search ...`). No plan search was run.

## A. Tower spots

### Method

For each map side, the tool builds the search's own root and spot table (`search.Game(map, side, 1, LadderParams())`,
`AtomSource.spots`, in table order, at most 20 per type). For each spot it places one tower alone on our field
(`match.scenario`, the root's config, lives 100000), with four configs: Apprentice 0/0, Apprentice 1/1 (path 1 bought
first, then path 0), Chipper 0/0 and Chipper 1/0. Six separate runs go past it on the C++ engine:

- r2, r3, r4: that round's natural waves, from the round start until the next round starts;
- Red20, Blue15, Pink10: 20 x RedGroup1, 15 x BlueSpaced1 and 10 x PinkSpaced1 sent by the other player, with no
  natural waves, in round 8, until the field is empty. Every send was taken; none stayed unsent.

Each run gives lives lost and pops. The rank is by total lives lost over the six runs, ties broken by more pops.
Two static measures come with each spot:

- path in range: the route length within the tower's range, over the planner's route samples of all routes (the
  same measure as `map_audit.py`'s covA);
- centre fraction: the mean position of the in-range points along the longest route, as a fraction of its length.

All correlations are Spearman's rho. The sign is set so that + means "agrees": table order with measured rank, a
longer path in range with fewer lives lost, an earlier centre with fewer lives lost.

Maps: snowy_castle (both sides), shapes left and battle_sands left as the brief asked. The other three, picked from
`maps_ai/arena_maps.json` for their different track shapes, are interchange left (several crossing routes), park
left and sprinkler left.

### Summary (full per-spot tables: `tools/spot_facts.py spots --maps <map>:<side>`)

| map | side | config | spots | rho table~rank | rho path-in-range | rho centre | measured best: table # (xy) | table #1 (xy) | lost best / #1 |
|---|---|---|---|---|---|---|---|---|---|
| snowy_castle | left | A0/0 | 10 | +0.39 | +0.86 | -0.52 | 1 (161,171) | (161,171) | 270 / 270 |
| snowy_castle | left | A1/1 | 10 | +0.36 | +0.41 | -0.07 | 3 (164,142) | (161,171) | 103 / 114 |
| snowy_castle | left | C0/0 | 4 | -0.80 | -0.80 | +0.20 | 3 (180,148) | (156,180) | 135 / 154 |
| snowy_castle | left | C1/0 | 4 | -0.80 | -0.74 | -0.11 | 3 (180,148) | (156,180) | 54 / 71 |
| snowy_castle | right | A0/0 | 8 | +0.24 | +0.36 | -0.07 | 2 (78,180) | (55,157) | 269 / 274 |
| snowy_castle | right | A1/1 | 8 | -0.17 | -0.79 | +0.66 | 3 (40,148) | (55,157) | 96 / 112 |
| snowy_castle | right | C0/0 | 4 | +0.60 | +0.60 | +0.20 | 2 (12,148) | (36,148) | 133 / 137 |
| snowy_castle | right | C1/0 | 4 | +1.00 | +1.00 | -0.20 | 1 (36,148) | (36,148) | 59 / 59 |
| shapes | left | A0/0 | 11 | +0.54 | -0.44 | -0.20 | 1 (158,206) | (158,206) | 266 / 266 |
| shapes | left | A1/1 | 11 | +0.13 | +0.10 | -0.40 | 10 (140,156) | (158,206) | 114 / 123 |
| shapes | left | C0/0 | 8 | +0.33 | +0.14 | -0.07 | 1 (158,182) | (158,182) | 152 / 152 |
| shapes | left | C1/0 | 8 | +0.26 | +0.26 | -0.05 | 1 (158,182) | (158,182) | 83 / 83 |
| battle_sands | left | A0/0 | 10 | +0.42 | -0.24 | -0.32 | 5 (96,172) | (114,140) | 325 / 332 |
| battle_sands | left | A1/1 | 10 | +0.13 | -0.77 | +0.53 | 10 (116,116) | (114,140) | 117 / 132 |
| battle_sands | left | C0/0 | 8 | +0.19 | -0.54 | -0.00 | 4 (146,140) | (130,140) | 183 / 191 |
| battle_sands | left | C1/0 | 8 | -0.10 | -0.65 | +0.67 | 3 (138,126) | (130,140) | 116 / 122 |
| interchange | left | A0/0 | 11 | +0.58 | +0.78 | -0.42 | 3 (96,130) | (113,182) | 251 / 264 |
| interchange | left | A1/1 | 11 | +0.20 | +0.36 | -0.41 | 3 (96,130) | (113,182) | 87 / 105 |
| interchange | left | C0/0 | 8 | +0.14 | +0.95 | +0.05 | 6 (116,188) | (110,180) | 147 / 150 |
| interchange | left | C1/0 | 8 | -0.21 | -0.23 | -0.85 | 8 (124,284) | (110,180) | 66 / 83 |
| park | left | A0/0 | 10 | +0.07 | -0.50 | -0.48 | 2 (128,264) | (160,240) | 277 / 282 |
| park | left | A1/1 | 10 | +0.31 | +0.28 | -0.22 | 4 (140,102) | (160,240) | 115 / 118 |
| park | left | C0/0 | 8 | -0.05 | +0.46 | -0.97 | 7 (124,252) | (120,248) | 149 / 152 |
| park | left | C1/0 | 8 | -0.19 | +0.24 | -0.90 | 7 (124,252) | (120,248) | 70 / 74 |
| sprinkler | left | A0/0 | 10 | -0.24 | +0.43 | +0.31 | 6 (124,138) | (160,196) | 308 / 322 |
| sprinkler | left | A1/1 | 10 | +0.55 | -0.24 | -0.88 | 2 (160,212) | (160,196) | 85 / 103 |
| sprinkler | left | C0/0 | 8 | +0.38 | -0.22 | +0.88 | 2 (142,156) | (158,170) | 172 / 179 |
| sprinkler | left | C1/0 | 8 | +0.48 | +0.12 | +0.43 | 1 (158,170) | (158,170) | 102 / 102 |

Over the 28 tables:

- Table order against measured rank: mean rho +0.17 (from -0.80 to +1.00). The measured best is the table's first
  spot in 6 of 28 tables.
- Path in range against lives lost: mean rho +0.04 (from -0.80 to +1.00). Centre fraction against lives lost: mean
  rho -0.11 (from -0.97 to +0.88). Neither static measure keeps one sign across maps or configs.
- How far the best spot is from the table's first, in total lives lost: 0 to 24 % fewer. The largest gaps are
  snowy_castle left C1/0 (71 to 54), interchange left C1/0 (83 to 66), sprinkler left A1/1 (103 to 85), interchange
  left A1/1 (105 to 87) and snowy_castle left C0/0 (154 to 135).
- snowy_castle left, Apprentice: the table's #1 (161,171) against #4 (182,148), the spot the brief names. A0/0 loses
  270 against 306 (ranks 1 and 9 of 10). A1/1 loses 114 against 116 (ranks 4 and 5).
- Where the lives are lost: r2 loses 0 lives at every spot. In r3 and r4, Apprentice 0/0 loses 0 to 34 and every
  other config 0 to 2. Pink10 loses 40 to 141 at every spot and is the largest
  part of most totals. Apprentice 1/1 loses nothing to Red20 at any spot.

Choices for the coordinator (the table's order was not changed):

1. Keep the order. The measured differences between spots are mostly a few percent of the total.
2. Order each type's spots by the measured total from this tool, per map side and tower config. The tool runs a
   side in under 2 minutes. The order would differ between 0/0 and upgraded configs: on 10 of 14 map-side and type
   pairs the best spot for 0/0 is not the best for the upgraded tier.
3. Use a static measure. On these numbers neither one predicts the rank.

## B. Round lengths

Round r's length is start(r+1) - start(r), taken from the records' `rounds` start (seat 0's, or seat 1's when
seat 0's is missing), over 109 records of `paths.PRO_RECORDS_DATASET`. "Clean" means neither seat's `lives` dropped
during [start(r), start(r+1)). The fail-safe is `(spawn_window(r) + FAILSAFE_EXTRA_S + r) * 60`
(`match.rounds.start_round`). All values are in ticks.

### All maps (109 records)

| round | all: median (min-max, n) | clean | fail-safe |
|---|---|---|---|
| 1 | 1077 (869-1381, n 107) | 1030 (869-1362, n 71) | 1360 |
| 2 | 1060 (788-1274, n 107) | 1030 (807-1272, n 49) | 1268 |
| 3 | 1069 (907-1446, n 107) | 1041 (930-1439, n 41) | 1442 |
| 4 | 1467 (1260-1916, n 105) | 1520 (1342-1880, n 36) | 1912 |
| 5 | 1072 (938-1436, n 104) | 1070 (954-1378, n 55) | 1658 |
| 6 | 1057 (884-1554, n 104) | 1049 (884-1450, n 55) | 1688 |
| 7 | 1563 (1372-1948, n 101) | 1560 (1438-1892, n 44) | 2253 |
| 8 | 1316 (1167-1525, n 97) | 1315 (1167-1471, n 49) | 2114 |

### Maps with 4+ records (median, all / clean; rounds 1-8)

| map | n | r1 | r2 | r3 | r4 | r5 | r6 | r7 | r8 |
|---|---|---|---|---|---|---|---|---|---|
| interchange | 6 | 991/991 | 858/846 | 987/1038 | 1488/1565 | 1082/1082 | 1053/1093 | 1544/1544 | 1314/1315 |
| offside | 9 | 1307/1032 | 1033/1258 | 1191/1075 | 1584/1567 | 1073/1073 | 1053/1049 | 1594/1550 | 1372/1375 |
| snowy_castle | 6 | 1038/1030 | 1204/1068 | 1350/1127 | 1489/1677 | 1022/1022 | 1021/1021 | 1489/1489 | 1237/1331 |
| sprinkler | 4 | 1031/995 | 1134/1106 | 1103/1060 | 1392/1459 | 1062/1062 | 1108/1108 | 1714/1722 | 1384/1329 |
| temple | 5 | 1359/1022 | 1151/1151 | 1069/1097 | 1447/1488 | 1149/1189 | 1440/1440 | 1597/1720 | 1440/1459 |
| the_rift | 6 | 1027/1082 | 1076/1272 | 1097/1094 | 1409/1484 | 1039/1090 | 1002/1002 | 1726/1559 | 1313/1366 |
| water_hazard | 4 | 1218/1083 | 1134/1054 | 1151/1078 | 1606/1630 | 1213/1132 | 1276/1152 | 1692/1780 | 1364/1385 |
| yellow_brick | 5 | 1355/1009 | 1257/822 | 976/1126 | 1774/1568 | 1103/1059 | 1258/1016 | 1506/- | 1310/1350 |

The clean counts per map are 1 to 6 (full min/max/n: `tools/spot_facts.py rounds`). shapes and battle_sands have 3
records each and get no per-map row.

### The search's value games against the records

These are every `"rounds"` list in the search JSONs (ticks of rounds 1, 2, ... in each value game):

| search file | games | r1 | r2 | r3 | r4 | r5 |
|---|---|---|---|---|---|---|
| os11/own/r1/search/snowy_castle_left.json | 6 | 953 | 1269 | 1405 (1374-1443) | - | - |
| m1/own/r1/search/shapes_left.json | 3 | 1083 | 1224 | 1443 | - | - |
| m1/own/r2/search/shapes_left.json | 3 | 1361 | 1269 | 1443 | 1913 | - |
| m1/own/r3/search/shapes_left.json | 3 | 1083 | 1224 | 1443 | 1913 | 1659 (1619-1659) |
| m2/own/r1/search/battle_sands_left.json | 3 | 1257 | 1268 | 1356 (1356-1443) | - | - |
| recorded median, all maps | | 1077 | 1060 | 1069 | 1467 | 1072 |
| recorded median, snowy_castle | | 1038 | 1204 | 1350 | 1489 | 1022 |
| fail-safe | | 1360 | 1268 | 1442 | 1912 | 1658 |

In the search's value games, rounds 2, 3 and 4 mostly last the fail-safe plus 0 to 1 tick (1268-1269, 1442-1443,
1913). That is 200 to 450 ticks longer than the recorded all-maps medians. Round 5 (shapes r3) is the fail-safe or
40 ticks under it. snowy_castle round 1 (953) is shorter than every recorded round 1 there (962 at the least).

## What these numbers do not show

- The spot study puts one tower alone on the field. It does not measure a plan's board of several towers, how the
  spots interact, or farm space.
- The total weights every run equally in lives, and Pink10 carries most of it. Another set of runs or another
  weighting gives another rank.
- Every run is one seed. The size of seed noise in lives was not measured, so gaps of a few lives may be noise.
- The sends run in round 8 with no natural waves. Path in range counts the planner's samples over all routes, so a
  stretch shared by two routes counts twice. The centre fraction uses only the longest route.
- Why the search's rounds end at the fail-safe was not looked into. A round ends 4 to 4.5 s after the first field
  completes, so a round at the fail-safe means neither field in the value game cleared its natural bloons before it.
