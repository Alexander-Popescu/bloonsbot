# Live results

Every live match, one line per session folder under `game_data/live_sessions/` that holds a `reading.md`, newest first. Written by `tools/league.py ledger` (`bloonsim/league/ledger.py`) from the readings alone: a field a reading does not carry is "not read". Core: `tables` when the reading says the decision log holds `tables/1` rows, `search` when it shows `search/1` decision rows at a moment, else not read. Loss label: the reading's classification (`tools/match_reading.py` section 6), for a loss only. The positions of the newest losses are kept in `game_data/league/live_positions.jsonl` for reproducing a loss; they are never counted.

39 session(s) with a reading.

## Totals by core

| core | sessions | wins | losses | other result | mean round reached | loss labels |
|---|---|---|---|---|---|---|
| search | 22 | 7 | 14 | 1 | 17.5 | actuation 9, perception 4, strategy 1 |
| not read | 15 | 7 | 7 | 1 | 20.4 | perception 4, actuation 3 |
| tables | 2 | 0 | 2 | 0 | 14.5 | perception 1, actuation 1 |

## Sessions

<!-- ledger:begin -->
| session | date | core | map | result | round | loss label |
|---|---|---|---|---|---|---|
| `arena_20261129_p5m17` | 2026-11-29 | plan bot, main be8ee27f (goldenPlan Phase 5 match 16; Yellow Stadium) | snowfall | win (lives 143 to 0; orders 146, 146 ok; one kill order at round 11, 21 regrow White groups for $4,725, predicted 146 and took 146; a farm sold in round 5 for an Apprentice 2/1 against a fork loss of 87; our lives timeline reproduced in the replay) | 12 | - (no fault read) |
| `arena_20261129_p5m16` | 2026-11-29 | plan bot, main 780761fa (goldenPlan Phase 5 match 15; Yellow Stadium) | yellow_brick | win (lives 131 to 0; orders 121, 121 ok; one kill order at round 9, 20 regrow Yellow groups for $2,700 with two farms sold, predicted 150 and took 150; our lives timeline reproduced in the replay) | 10 | - (no fault read; 19 lives lost by round 9) |
| `arena_20261129_p5m15` | 2026-11-29 | plan bot, main bf698c63 (goldenPlan Phase 5 match 14; Yellow Stadium) | water_hazard | win (lives 135 to 0; orders 189, 189 ok; two kill orders: round 13, 16 Rainbow groups for $8,800 with four farms sold, and round 14, 19 spaced Zebras of which 7 landed; both predicted 150 and his lives went to 0; lives timeline reproduced in the replay) | 14 | - (earliest fault: sim-mismatch, our cash in the replay $60 above the game's from t12806, the banana-claim fault whose fix is staged in `wt/p5_simfix2`) |
| `arena_20261129_p5m14` | 2026-11-29 | plan bot, main fc8e039c (goldenPlan Phase 5 match 13; Yellow Stadium) | wattle_resorts | win (lives 139 to 0; orders 165, 164 ok; one kill order at round 13, 24 Zebra groups for $5,280 with three farms sold, predicted 150 and took 150; our lives timeline reproduced in the replay) | 14 | - (earliest fault: navigation, the end screen did not show for 60 s after game over at tick 14386 and the runner left through the HUD's Quit button) |
| `arena_20261129_p5m13` | 2026-11-29 | plan bot, main d06db296 (goldenPlan Phase 5 match 12; Yellow Stadium) | shipwreck | win (lives 125 to 0; orders 390, 390 ok; three kill orders: round 13, 14 Zebra groups for $3,080 predicted 134 and took 54; round 16, 3 camo spaced Ceramics for $1,980 predicted 80 and took 31; round 18, 2 MOABs for $3,000 predicted 49 and took 49; our lives timeline reproduced in the replay) | 19 | - (earliest fault: strategy, two false kill verdicts, 134 predicted against 54 and 80 against 31) |
| `arena_20261129_p5m12` | 2026-11-29 | plan bot, main 50f33d1a (goldenPlan Phase 5 match 11; Yellow Stadium) | in_ruins | win (lives 124 to 0; orders 163, 163 ok; one kill order at round 12, 26 regrow White groups for $5,850 with two farms sold, predicted 150 and took 150; our lives timeline reproduced in the replay) | 13 | - (earliest fault: strategy, 20 lives lost in round 6 to 10 Green groups; one farm at tier 2 by round 10) |
| `arena_20261129_p5m11` | 2026-11-29 | plan bot, main b025cb99 (goldenPlan Phase 5 match 10; Yellow Stadium) | battle_river | win (lives 124 to 0; orders 144, 144 ok; one kill order at round 11, 23 regrow White groups for $5,175 with two farms sold, predicted 150 and took 150; our lives timeline reproduced in the replay) | 12 | - (earliest fault: strategy, 20 lives lost in round 3 to 7 spaced Blues and 3 spaced Pinks; one farm at tier 2 by round 10) |
| `arena_20261129_p5m10` | 2026-11-29 | plan bot, main 10b6cf2c (goldenPlan Phase 5 match 9; Yellow Stadium) | concrete_alley | win (lives 150 to 0; orders 221, 220 ok; one kill order at round 13, 45 Zebra groups for $9,900 with three farms sold, predicted 133 and took 133; our lives timeline reproduced in the replay) | 14 | - (no fault read; the sent-mark and regrow import were not put under a regrow rush) |
| `arena_20261129_p5m9` | 2026-11-29 | plan bot, main 0699b3f9 (goldenPlan Phase 5 match 8; Yellow Stadium) | riverside | loss (died at tick 14743; orders 195, 192 ok; at the last think every answer lost about 500 lives in its fork) | 14 | strategy by the automatic reading: the defence against a Rainbow rush from round 13 (analysis `docs/league/LIVE_LOSS_P5M9.md`) |
| `arena_20261129_p5m8` | 2026-11-29 | plan bot, main 0699b3f9 (goldenPlan Phase 5 match 7; Yellow Stadium) | dungeon | win (lives 123 to 0; orders 181, 180 ok; one kill order at round 14, 12 camo Zebra groups for $5,808 with four farms sold, predicted 150 and took 150; the replay reproduces both lives timelines) | 15 | - (earliest fault: strategy, 27 lives lost to rounds 3-13 leaks and small sends; one farm at tier 2 by round 10) |
| `arena_20261129_p5m7` | 2026-11-29 | plan bot, main f2849fc0 (no match played) | - | no match (an alert closed the room after Ready; the runner hung in the lobby and was stopped after 5 minutes) | - | navigation (fixed in `p5_lobby` 0699b3f9: a lobby with no change for 45 s is left by its quit exit) |
| `arena_20261128_p5m6` | 2026-11-28 | plan bot, main after `p5_c5` and `p5_simfix` (goldenPlan Phase 5 match 6) | concrete_alley | win (lives 146 to 0; orders 138, 138 ok; a round-8 "guaranteed kill" of 25 regrow Yellow groups with the farm sold took 121 of his 150 lives; 16 Zebra groups in round 13 took the last 29) | 14 | - (earliest fault: strategy, the first kill verdict predicted 236 damage, real 121) |
| `arena_20261128_p5m5` | 2026-11-28 | plan bot, main 742f6856 (goldenPlan Phase 5 match 5) | dungeon | win (lives 150 to 0; orders 219, 219 ok; 21 Rainbow groups from round 14 with four farms sold; he sent nothing all match; no farm sold for defence) | 14 | - (earliest fault: sim-mismatch, our cash in the replay below the game's from t5999) |
| `arena_20261128_p5m4` | 2026-11-28 | plan bot, main c43d9600 (goldenPlan Phase 5 match 4) | bottomless_pit | win (lives 144 to 0; orders 239, 239 ok; 35 Zebra groups from round 14 with two farms sold; first farm in round 2, four farms by round 11; 6 lives lost in rounds 5-6 with the reserve at 0 and the cash in eco sends) | 14 | - (earliest fault: strategy, reserve 0 while an affordable rush beats the board) |
| `arena_20261128_p5m3` | 2026-11-28 | plan bot, main 5f9e4ac6 (goldenPlan Phase 5 match 3) | frozen_river | win (lives 150 to 0; orders 123, 123 ok; 19 Zebra groups from round 13 with both farms sold, Bloon Boost after the sends; he sent nothing all match; first farm in round 8) | 14 | - (earliest fault: strategy, the reserve and defence against round bloons delay the first farm) |
| `arena_20261128_p5m2` | 2026-11-28 | plan bot, main 6c36af97 (goldenPlan Phase 5 match 2) | shapes | win (lives 150 to 0; orders 193, 193 ok; 30 regrow White sends from round 11 with two farms sold, Bloon Boost after the sends; the bot bought an IceTower from the lobby's fourth slot) | 13 | - (fault: a tower outside the fixed loadout was bought) |
| `arena_20261128_p5m1` | 2026-11-28 | plan bot, main 1cd7392b (goldenPlan Phase 5 match 1) | game | win (lives 2 to 0; orders 137, 134 ok; his Cobras drained our lives 150 to 2 over the game; he leaked 126 in round 22; about 20 defence purchases changed nothing; a desperation BFB sold our farm and was refused $130 short) | 23 | strategy (buys and reserves against loss no purchase reduces) |
| `arena_20261128_p4m2` | 2026-11-28 | plan bot, main 9ebf873d (goldenPlan Phase 4 live check 2) | treasure_hunt | win (lives 104 to 0; orders 161, 160 ok; 11 camo Zebra sends from round 12 with both farms sold killed him; the kill was called off 216 ticks before he died; 46 lives lost in rounds 4 and 7 with the cash in eco sends) | 13 | - (earliest fault: strategy, eco spends the cash an answer needs) |
| `arena_20261128_p4m1` | 2026-11-28 | plan bot, main with `p4_kill` merged (goldenPlan Phase 4 live check 1) | park | win (lives 10 to 0; orders 239, 239 ok; he died to his own round-22 bloons; two "guaranteed kill" orders failed: 22 regrow Leads for 3 of his lives, 9 Rainbow groups with both farms sold and 136 of our lives lost to his counter-rush) | 22 | strategy (kill verdict) |
| `arena_20261128_p3m1` | 2026-11-28 | plan bot, main with `p3_def2` merged (goldenPlan Phase 3 live check) | supermonkey | win (lives 150 to 0; orders 182, 181 ok; 15 camo Zebra groups + Bloon Boost from round 14, three farms sold for it) | 16 | - |
| `arena_20261127_p2m1` | 2026-11-27 | plan bot, main with `p2_eco_v2` merged (goldenPlan Phase 2 live check) | temple | win (lives 130 to 0; orders 188, 188 ok) | 17 | - |
| `arena_20261127_p1m2` | 2026-11-27 | plan bot, main after `p1_hotfix` (goldenPlan Phase 1 match 2) | mine | win (lives 150 to 0; orders 133, 132 ok; Bloon Boost + 58 regrow Pink groups from round 10, three farms and two Apprentices sold for it) | 12 | - (earliest fault: strategy, income 271 at round 10) |
| `arena_20261127_p1m1` | 2026-11-27 | plan bot, main 26656d1f (goldenPlan Phase 1 match 1) | shipwreck | win (lives 150 to 0; orders 167, 167 ok; Bloon Boost + 1 BFB at round 22; no farm placed: `map_spots` gave no farm spot on this side) | 23 | - (earliest fault: strategy, empty plan) |
| `arena_20261127_net8` | 2026-11-27 | net corrR_6 (kill check, defence answer, no own farm sale, both kill fixes) | leaky_pipes | loss (lives 0 to 89; orders 379, 373 ok) | 28 | actuation |
| `arena_20261127_net7` | 2026-11-27 | net corrR_6 (kill check, defence answer, no own farm sale, both kill fixes) | temple | win (lives 116 to 0; orders 116, 116 ok) | 14 | - |
| `arena_20261127_net6` | 2026-11-27 | net corrR_6 (kill check, defence answer, no own farm sale, both kill fixes) | marsh | win (lives 128 to 0; orders 107, 106 ok) | 13 | - |
| `arena_20261127_net5` | 2026-11-27 | net corrR_5 (kill check, defence answer, no own farm sale, kill when no answer holds) | shapes | loss (lives 0 to 150; orders 558, 526 ok) | 35 | actuation |
| `arena_20261127_net4` | 2026-11-27 | net corrR_5 (kill check, defence answer, no own farm sale) | moon_landing | loss (lives 0 to 150; orders 258, 254 ok) | 21 | perception |
| `arena_20261127_net3` | 2026-11-27 | net corrR_4 (kill check, defence answer, no own farm sale) | supermonkey | loss (lives 0 to 33; orders 286, 276 ok) | 26 | actuation |
| `arena_20261127_net2` | 2026-11-27 | net corrR_3 (kill check, defence answer, no own farm sale) | baggage_claim | win (lives 140 to 0; orders 130, 130 ok) | 18 | - |
| `arena_20261127_net1` | 2026-11-27 | net corrR_2 (kill check, defence answer) | sprinkler | win (lives 150 to 0; orders 286, 282 ok) | 25 | - |
| `arena_20261126h` | 2026-11-26 | not read | battle_sands | win | 9 | - |
| `arena_20261126g` | 2026-11-26 | not read | shallow_river | win | 15 | - |
| `arena_20261126f` | 2026-11-26 | not read | sprinkler | win | 21 | - |
| `arena_20261126e` | 2026-11-26 | not read | mine | loss | 26 | actuation |
| `arena_20261126d` | 2026-11-26 | not read | swan_lake | loss | 35 | actuation |
| `arena_20261126c` | 2026-11-26 | not read | in_ruins | win | 38 | - |
| `arena_20261126b` | 2026-11-26 | not read | bottomless_pit | win | 12 | - |
| `arena_20261126a` | 2026-11-26 | not read | glacier | loss | 7 | perception |
| `arena_20261124_plan` | 2026-11-24 | not read | park | loss | 10 | perception |
| `arena_20261107T210808Z` | 2026-11-07 | tables | ying_yang | loss | 8 | perception |
| `arena_20261107T170852Z` | 2026-11-07 | tables | park | loss | 21 | actuation |
| `arena_20261107T053406Z` | 2026-11-07 | not read | frozen_river | loss | 21 | perception |
| `arena_20261107T030143Z` | 2026-11-07 | not read | game | loss | 14 | perception |
| `arena_20261107T021257Z` | 2026-11-07 | not read | frozen_river | win | 22 | - |
| `arena_20261107T014730Z` | 2026-11-07 | not read | sprinkler | win | 21 | - |
| `arena_20261107T000608Z` | 2026-11-07 | not read | volcano | loss | 34 | actuation |
| `arena_20261106T043203Z` | 2026-11-06 | search | farmyard | loss | 10 | actuation |
| `arena_20261106T040549Z` | 2026-11-06 | search | ink_blot | loss | 4 | perception |
| `e10_match21_ceramic` | 2026-11-06 | search | supermonkey | loss | 23 | actuation |
| `e10_match20_ceramic` | 2026-11-06 | search | farmyard | loss | 16 | actuation |
| `e10_match19_moab` | 2026-11-05 | search | cards | loss | 12 | actuation |
| `e10_match18_ceramic` | 2026-11-05 | search | wattle_resorts | win | 16 | - |
| `e10_match17_ceramic` | 2026-11-05 | search | cards | win | 21 | - |
| `e10_match16_ceramic` | 2026-11-05 | search | riverside | unknown | 20 | - |
| `e10_match15_ceramic` | 2026-11-05 | search | battle_sands | loss | 30 | strategy |
| `e10_match14_ceramic` | 2026-11-05 | search | battle_sands | loss | 25 | actuation |
| `e10_match13_ceramic` | 2026-11-05 | search | swamp | win | 28 | - |
| `e10_match12` | 2026-11-05 | search | battle_sands | win | 19 | - |
| `e10_match11` | 2026-11-05 | search | mine | win | 17 | - |
| `e10_match10b` | 2026-11-05 | search | yellow_brick | loss | 23 | actuation |
| `e10_match10` | 2026-11-05 | not read | yellow_brick (trace name) | not read (reading failed) | not read | not read |
| `e10_match9b` | 2026-11-05 | search | park | loss | 34 | perception |
| `e10_match8` | 2026-11-05 | search | battle_river | loss | 5 | perception |
| `e10_match7c` | 2026-11-05 | search | ying_yang | win | 19 | - |
| `e10_match6` | 2026-11-05 | search | glacier | loss | 18 | perception |
| `e10_match5` | 2026-11-05 | search | ying_yang | win | 21 | - |
| `e10_match3` | 2026-11-04 | search | concrete_alley | loss | 4 | actuation |
| `e10_match2` | 2026-11-03 | search | frozen_river | loss | 16 | actuation |
| `e10_match1` | 2026-11-03 | search | patch | loss | 3 | actuation |
<!-- ledger:end -->

Readings that failed (their fields are not read):

- `e10_match10`: FileNotFoundError: /Users/alex/Documents/Programming Projects/bloonsBot/game_data/live_sessions/e10_match10: no session summary or logs

Session folders without a `reading.md` (not in the ledger; some are not matches): `_prune_gate`, `e10_match22_ceramic`, `e10_match4`, `e10_match7`, `e10_match7b`, `e10_match9`, `e4_armed1`, `e4_armed2`, `e4_armed3`, `e4_armed4`, `e4_dry1`, `observe_1`, `observe_rooms_1`, `observe_rooms_2`, `observe_rooms_3`, `powers_20261126`, `powers_20261126b`, `powers_20261126c`, `powers_20261126d`, `practice_20261124_plan`, `practice_20261126a`, `practice_20261126b`, `ui_walk_fix_main_menu`.
