# The plan search (replaces search v1 / v2; their design is `archive/search_v2/SEARCH_V2_design.md`)

Code: `tools/ladder_lib/search.py` (one file). Commands: `tools/ladder.py search | search-one | search-show | rounds`.

## The score and the tests

1. The game searched: the map, the bot's loadout, nobody on the other side (round bloons only). Moves: place,
   upgrade, eco sends, Red Hot Spikes (free). Never a sale or a boost. Rounds k to k+2 searched, plan kept to k+1.
2. Economy (`plan.economy`): the money at the end of round `END_ROUND` (19) when nothing more is done = cash + every
   tower's sale + income x the payouts left + farm bananas a round x `FARM_COLLECT` x the rounds left (at least
   `MIN_ROUNDS_LEFT`, 4).
3. The order (`plan.score`): dead below everything (later death better); alive, every life below `HALF_LIVES`
   (75) before any economy; at or above half, economy only. No price of a life, a boost or a tower.
4. A line's value: the mean of that score at the ends of rounds k, k+1, k+2. For the lines kept at a round end the
   economy is read `FORWARD_ROUNDS` (4) rounds later, played on by one reinvestment rule (`Game.forward`).
5. The rush tests of those lines (`Search.test`, `Search.judge`, `Game.test`). A test's rush: of `react.rushes`
   for its budget (3 largest sets x plain, camo, regrow, camo regrow) the one that takes most lives. It is forked
   with the bot defending as live, the whole line its plan: first with no Tower Boost; if it dies, with the uses the
   line has left (3 a match). Dead in a test = dead at that round end (scored by the tick of the death). Nothing
   done in a test is a step of the line. Two tests:
   - Test B, right after each purchase of the line in the round (none bought: at the round end). Budget: the
     board's income x the income payouts of the round (`ledger.round_ticks` / `give_cash_timer`), what a peer
     banks in the round without selling. No Tower Boost use is recorded on the line. A line that lives: the fork
     (with the defender's sales, purchases, power uses and lives lost in it) is played on to the round end, round
     bloons only, no plan step, and valued by `Game.forward` as the line's round end is; the line's score at that
     round end is the lower of the two (the lowest over its tests B in the round). Later round ends keep their
     values.
   - Test A, once at the round end. Budget: the most cash + sales (`react.funds`) of the boards tested so far in
     the round. Live or die only. The Tower Boost uses it needs are the line's from then on.
6. A round whose kept lines all die is searched again (`Search.round` strict): a line is tested (test A) when it
   is first kept after a purchase and passed over when it dies, lines that bought defence in the round rank first;
   the lines that come out get the tests of 5 with their whole line.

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
