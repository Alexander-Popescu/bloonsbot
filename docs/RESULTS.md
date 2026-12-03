# Live results

Every live match, one line per session folder under `game_data/live_sessions/` that holds a `reading.md`, newest first. Written by `tools/league.py ledger` (`bloonsim/league/ledger.py`) from the readings alone: a field a reading does not carry is "not read". Core: `tables` when the reading says the decision log holds `tables/1` rows, `search` when it shows `search/1` decision rows at a moment, else not read. Loss label: the reading's classification (`tools/match_reading.py` section 6), for a loss only. The positions of the newest losses are kept in `game_data/league/live_positions.jsonl` for reproducing a loss; they are never counted.

76 session(s) with a reading.

## Totals by core

| core | sessions | wins | losses | other result | mean round reached | loss labels |
|---|---|---|---|---|---|---|
| not read | 48 | 33 | 12 | 3 | 17.9 | actuation 6, perception 5, strategy 1 |
| search | 26 | 8 | 17 | 1 | 17.4 | actuation 10, perception 4, strategy 3 |
| tables | 2 | 0 | 2 | 0 | 14.5 | perception 1, actuation 1 |

## Sessions

<!-- ledger:begin -->
| session | date | core | map | result | round | loss label |
|---|---|---|---|---|---|---|
| `arena_20261203T230233Z_Lead` | 2026-12-03 | search | the_rift | loss | 19 | strategy |
| `arena_20261203T225406Z_Lead` | 2026-12-03 | not read | marsh | unknown | 14 | - |
| `arena_20261203T224434Z_Lead` | 2026-12-03 | search | bottomless_pit | win | 14 | - |
| `arena_20261203T212548Z` | 2026-12-03 | search | sprinkler | loss | 13 | actuation |
| `arena_20261203T211401Z` | 2026-12-03 | search | yellow_brick | loss | 23 | strategy |
| `arena_20261203T201327Z` | 2026-12-03 | not read | bottomless_pit | win | 13 | - |
| `arena_20261203T195905Z` | 2026-12-03 | not read | dungeon (trace name) | not read (reading failed) | not read | not read |
| `arena_20261129_p5m17` | 2026-11-29 | not read | snowfall | win | 12 | - |
| `arena_20261129_p5m16` | 2026-11-29 | not read | yellow_brick | win | 10 | - |
| `arena_20261129_p5m15` | 2026-11-29 | not read | water_hazard | win | 14 | - |
| `arena_20261129_p5m14` | 2026-11-29 | not read | wattle_resorts | win | 14 | - |
| `arena_20261129_p5m13` | 2026-11-29 | not read | shipwreck | win | 19 | - |
| `arena_20261129_p5m12` | 2026-11-29 | not read | in_ruins | win | 13 | - |
| `arena_20261129_p5m11` | 2026-11-29 | not read | battle_river | win | 12 | - |
| `arena_20261129_p5m10` | 2026-11-29 | not read | concrete_alley | win | 14 | - |
| `arena_20261129_p5m9` | 2026-11-29 | not read | riverside | loss | 14 | strategy |
| `arena_20261129_p5m8` | 2026-11-29 | not read | dungeon | win | 15 | - |
| `arena_20261128_p5m6` | 2026-11-28 | not read | concrete_alley | win | 14 | - |
| `arena_20261128_p5m5` | 2026-11-28 | not read | dungeon | win | 14 | - |
| `arena_20261128_p5m4` | 2026-11-28 | not read | bottomless_pit | win | 14 | - |
| `arena_20261128_p5m3` | 2026-11-28 | not read | frozen_river | win | 14 | - |
| `arena_20261128_p5m2` | 2026-11-28 | not read | shapes | win | 13 | - |
| `arena_20261128_p5m1` | 2026-11-28 | not read | game | win | 23 | - |
| `arena_20261128_p4m2` | 2026-11-28 | not read | treasure_hunt | win | 13 | - |
| `arena_20261128_p4m1` | 2026-11-28 | not read | park | win | 22 | - |
| `arena_20261128_p3m1` | 2026-11-28 | not read | supermonkey | win | 16 | - |
| `arena_20261127_p2m1` | 2026-11-28 | not read | temple | win | 17 | - |
| `arena_20261127_p1m2` | 2026-11-27 | not read | mine | win | 12 | - |
| `arena_20261127_p1m1` | 2026-11-27 | not read | shipwreck | win | 23 | - |
| `arena_20261127_net8` | 2026-11-27 | not read | leaky_pipes | loss | 28 | actuation |
| `arena_20261127_net7` | 2026-11-27 | not read | temple | win | 14 | - |
| `arena_20261127_net6` | 2026-11-27 | not read | marsh | win | 14 | - |
| `arena_20261127_net5` | 2026-11-27 | not read | shapes | loss | 35 | actuation |
| `arena_20261127_net4` | 2026-11-27 | not read | moon_landing | loss | 21 | perception |
| `arena_20261127_net3` | 2026-11-27 | not read | supermonkey | loss | 26 | actuation |
| `arena_20261127_net2` | 2026-11-27 | not read | baggage_claim | win | 18 | - |
| `arena_20261127_net1` | 2026-11-27 | not read | sprinkler | win | 25 | - |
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

- `arena_20261203T195905Z`: FileNotFoundError: /Users/alex/Documents/Programming Projects/bloonsBot/game_data/live_sessions/arena_20261203T195905Z: no session summary or logs
- `e10_match10`: FileNotFoundError: /Users/alex/Documents/Programming Projects/bloonsBot/game_data/live_sessions/e10_match10: no session summary or logs

Session folders without a `reading.md` (not in the ledger; some are not matches): `_prune_gate`, `arena_20261129_p5m7`, `arena_20261203T211234Z`, `e10_match22_ceramic`, `e10_match4`, `e10_match7`, `e10_match7b`, `e10_match9`, `e4_armed1`, `e4_armed2`, `e4_armed3`, `e4_armed4`, `e4_dry1`, `observe_1`, `observe_rooms_1`, `observe_rooms_2`, `observe_rooms_3`, `powers_20261126`, `powers_20261126b`, `powers_20261126c`, `powers_20261126d`, `practice_20261124_plan`, `practice_20261126a`, `practice_20261126b`, `practice_net1`, `practice_net2`, `ui_walk_fix_main_menu`.
