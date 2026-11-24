# The plan search (replaces search v1 / v2; their design is `archive/search_v2/SEARCH_V2_design.md`)

Code: `tools/ladder_lib/search.py` (one file). Commands: `tools/ladder.py search | search-one | search-show | rounds`.

Defence in the search (branch `search-defend`, 2026-11-24): a test is forked with no Tower Boost first and, if that dies,
with the uses the line has left (3 a match, counted by use); a round whose kept lines all die is searched again with each
line tested as it is kept (`Search.round` strict); the test's plan is the whole line (`react.money_step`, live's rule).

Round-end economy (branch `search-open`, 2026-11-24): the kept lines are played 4 rounds on by one rule (`Game.forward`:
the farm, farm upgrade or eco send earned back soonest counting the wait for its cash; defence only when a round ends
below half lives), `plan.economy` read there (`END_ROUND` 19, ZOMG pool).

Test rush timing (branch `rush-when`, 2026-11-24; replaces "at the round end" in 4 and 5): for the lines kept at a
round end, right after each purchase of the line in that round (none bought: at the round end), budget = the most
cash + sales of the tested boards up to that tick; dead when a test kills it.

## The score now (branch `one-score`, 2026-11-21): one order, no prices; the same in the search and live

1. The game searched: the map, the bot's loadout, nobody on the other side (round bloons only). Moves: place,
   upgrade, eco sends, Red Hot Spikes (free). Never a sale or a boost. Rounds k to k+2 searched, plan kept to k+1.
2. Economy (`plan.economy`): the money at the end of round `END_ROUND` (16) when nothing more is done = cash + every
   tower's sale + income x the payouts left + farm bananas a round x `FARM_COLLECT` x the rounds left (at least
   `MIN_ROUNDS_LEFT`, 5). Eco income and farm output are one rate; there is no near horizon.
3. The order (`plan.score`): dead below everything (later death better); alive, every life below `HALF_LIVES`
   (75) before any economy; at or above half, economy only. No price of a life, a boost or a tower anywhere.
4. A line's value: the mean of that score at the ends of rounds k, k+1, k+2 with the round bloons only; a round end
   whose board dies to the test rush (`Game.test`) counts as dead there, one that lives keeps its score.
5. The test rush: budget = cash + every sale of the richest line (`react.funds`); candidates `react.rushes` (the 3
   largest sets, each plain, camo, regrow, camo regrow where sold: at most 12 forks); the one that takes most lives
   is forked once with the bot defending as live. At most 32 tests a round end, 3 round ends a search.
6. Live (`react.defend`): a fork holds when it ends with at least half the lives (below half: no life lost). Else
   the answers are forked in order (cash purchases and Red Hot Spikes cheapest first, then Tower Boost, then farm
   sales) to the first that holds; the one whose fork ends best by the same score is taken, at the last think.
7. Anticipation (`player._think`): when he sold a tower and every `KILL_PERIOD_TICKS`, each rush his cash pays (same
   list) is forked; the answer is base towers from cash. The kill uses the same list.
8. The verdict (`table.judge_whole`): economy and lives side by side (V1 economy behind beyond `FW_FRAC`; V2 behind
   on lives and economy). Everything below this section is the older design.

## Older design

Not kept on this page: it described a search valued against recorded seats with a priced life and a priced power
use, and its results of 2026-11-14 / 20. The text is in this file's git history; search v1 / v2 are in
`archive/search_v2/`.

## Commands and output

- `tools/ladder.py rounds --from A --to B --procs 6 [--version rounds] [--rerun]`: per round the search, the plans,
  the ladder games to that round, the table, one line (also `ladder/<version>/own/r<K>/ROUND.txt`; a round with
  that file is skipped; everything else it prints is in `rounds.log` beside it). A stopped command can leave its
  search processes running until their map is done.
- Plans: `bloonsim/decision_core/plans/<map>.json` (format: `bloonsim/decision_core/plan.py`).
- Results: `game_data/league/ladder/<version>/own/r<K>/search/`; `search-show --version V --round K` prints them.
