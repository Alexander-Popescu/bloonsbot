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
5. The rush test A of those lines (`Search.test`, `Search.judge`, `Game.test`), once on each line's board at the
   round end. Budget: the most cash + sales (`react.funds`) of the boards tested so far in the round. The rush: of
   `react.rushes` for the budget (3 largest sets x plain, camo, regrow, camo regrow) the one that takes most lives.
   It is forked with the bot defending as live, the whole line its plan: first with no Tower Boost; if it dies,
   with the uses the line has left (3 a match; the uses it needs are the line's from then on). Dead in the test =
   dead at that round end (scored by the tick of the death); a line that lives keeps its score. Nothing done in the
   test is a step of the line.
6. A round whose kept lines all die is searched again (`Search.round` strict): a line is tested (test A) when it
   is first kept after a purchase and passed over when it dies, lines that bought defence in the round rank first;
   the lines that come out get the test of 5 with their whole line.
7. The defence requirement of round k (`Game.requirement`, `Game.holds`), computed before the search. The peer is
   the stored plan played through its round k (the round k of the line the last search kept as its best; round 1:
   the empty board): the peer budget is his income at the start of round k+1 x the income payouts
   (`give_cash_timer`) in his round k+1 with nothing more done, one number a round. A board holds round k+1 by
   the live hold bar (`react.defend`: `DEFEND_MARGIN` x the lives a fork loses are at most `plan.spare` of the
   board's lives, the lives above `HALF_LIVES` over `BUFFER_RUSHES`) in two forks, its cash 0 at the start and none
   of our powers left (their uses set as spent) in both:
   - the round's own bloons, for the length of the peer's round k+1, the towers standing alone (no think);
   - the peer's rush: of `react.rushes` for that budget (the 3 largest sets and the largest of each other damage
     immunity) the row that takes most lives from the towers standing alone, forked again with the bot defending
     as live but placing no new tower (the line its plan, the income the engine pays, no sale: its answers are
     the upgrades of the standing towers), until the rush is out and its bloons are gone (at most `RUSH_TICKS`).
   The requirement line of the log gives the peer's numbers and the forks made (`react.FORKS`); a test A line the
   forks and seconds of the test. The board of the stored plan's rounds before k, played to the start of round k+1 with
   nothing bought and its cash set to 0, gets purchases until it holds round k+1: each time, of every next upgrade
   of a standing non-farm tower and every new non-farm tower at the search's spots for it (the cost not taken from
   the cash), the one with the most lives saved per dollar (an upgrade before a new tower within 10%); it stops
   when nothing saves a life. Every line has these steps by the end of round k:
   - in round k the next missing step is offered at every layer when the cash pays it;
   - a line valued at round k's end (`Game.playout`) buys the steps it is missing there; when its cash does not
     pay, its score there is that of one life below half with the dollars missing as its economy;
   - a line kept at round k's end (`Search.require`) that misses steps and whose own board does not hold round
     k+1 (`Game.holds` as for the requirement: its cash 0, the requirement's peer budget) buys them there the same
     way, in order up to the first it cannot buy; the lines with the fewest steps left unbought are kept (none
     left when any line has or pays them all), the others dropped.
   A requirement step is stored as a step of round k at offset `AT_END` (100000, past every round's length):
   `plan.due` plays it at once when round k is over. The next round's search starts from the stored steps of the
   rounds before it, so it keeps these steps and searches round k+1 afresh.
8. A step's offset is `plan.clock`'s: the layers of a round count from the round's start, also on a line that
   bought requirement steps in the round's first ticks.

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
