# The plan search (replaces search v1 / v2; their design is `archive/search_v2/SEARCH_V2_design.md`)

Code: `tools/ladder_lib/search.py` (one file). Commands: `tools/ladder.py search | search-one | search-show | rounds`.

## The score and the futures (method D)

1. The game searched: the map, the bot's loadout, nobody on the other side (round bloons only). Moves: place,
   upgrade, eco sends, Red Hot Spikes (free). Never a sale or a boost. Rounds k to k+2 searched, plan kept to k+1.
2. Economy (`plan.economy`): the money at the end of round `END_ROUND` (19) when nothing more is done = cash + every
   tower's sale + income x the payouts left + farm bananas a round x `FARM_COLLECT` x the rounds left (at least
   `MIN_ROUNDS_LEFT`, 4).
3. The order (`plan.score`): dead below everything (later death better); alive, every life below `HALF_LIVES`
   (75) before any economy; at or above half, economy only. No price of a life, a boost or a tower.
4. A line's value: the mean of that score at the ends of rounds k, k+1, k+2. Inside a round: the score of the line
   when nothing more is done and only the round bloons come (`Game.playout`).
5. The futures (`Game.futures`): a line valued at a round m's end is worth the mean score of three futures of
   round m, each forked from the line's board at the round's start with the bot playing as live (`react.run` with
   the loadout: the line its plan, its round-m steps played by the live rules, the answers of `react.defend` on
   every think, farm sales as live, every use of every power of ours set as spent: powers stay the live bot's
   margin) and played to the start
   of round m+1. His eco stream of round m (`Game.stream`): the unlocked send of the round's menu with an income
   change above 0 and the shortest payback (cost over income change), one each tick the queue takes it, for the
   round's length, as long as his income of the round (income times the payouts in it) pays for them; round 1:
   none (sends locked). The same for every line, paid on top of his budget (his cash at the round's start plus that
   income stays the rush budget). One queue, so he ecos or he rushes: (a) the round's own bloons and the eco stream
   for the whole round; (b) the peer's rush issued from the round's start, the sends the queue takes inside the
   round, no eco stream; (c) the eco stream until half the round's length, then the same rush. Each future prints
   the sends of his the queue took, by set. The lives the sent bloons
   still on the track or queued at the round's end take from the towers alone until they are gone (`react.run`)
   are taken from the lives that future scores. The live hold bar: the lives by which
   `DEFEND_MARGIN` x (lost in the fork + carried) pass `plan.spare` of the lives at the round's start are scored
   as lives below half (fewer past the bar first, then economy). Every step is valued against a rush in its
   own round. The rush: of `react.rushes` for the peer budget of round m the row that takes most lives from the
   towers standing at the round's start alone (round 1: sends are locked, (a) only).
   Each future's end is scored by `plan.score` there (`Game.value`: `plan.economy`, the figure the ladder compares
   with the pros). A rescue (a farm sold, a tower bought) is worth what it cost; nothing done
   in a future is a step of the line. The log's round line gives the best line's futures (lives lost, farms sold,
   spikes used by the reaction, score); the counts give the futures, their forks and seconds.
6. The peer budget (`Game.peer`), one number a round, computed before the search: the peer is the stored plan's
   board at the start of the searched rounds playing round k by the stored plan's round k (round 1: the empty
   board), then each later round by `Game.invest`; the budget of a round is his cash at its start plus his income
   x the income payouts (`give_cash_timer`) in it.
7a. His field (`Game.arm`): the stored plan's defence towers at the start of the searched rounds (the first search:
   one Apprentice 0/0) stand on his side from tick 0, so a round ends when his round bloons clear.
7. The beam (`Search.select`): inside a round the lines are kept in groups by the set of defence purchases
   (non-farm towers placed and upgraded) they made in the round and their Red Hot Spikes steps, every group's best
   before any group's second, up to `WIDTH` (24). At a valued round's end (`Search.end`) the best `END_N` (2) of
   each group, up to `WIDTH` lines, are valued by their futures and go on in the order of that value.
   Red Hot Spikes are offered only to a line whose playout loses lives by the next valued round end.
8. A step's offset is `plan.clock`'s: the layers of a round count from the round's start.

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
