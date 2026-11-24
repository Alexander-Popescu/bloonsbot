# The decision method: play the plan, leave it only on a trigger

Code: `bloonsim/decision_core/` `plan.py`, `react.py`, `player.py`; their docstrings are the reference where this
page differs.

## The method

1. **The plan.** Offline, the optimiser writes one plan per map for the bot's fixed loadout (Banana Farm, Bloon
   Chipper, Monkey Apprentice; Tower Boost, Bloon Boost, Red Hot Spikes): `decision_core/plans/<map>.json`,
   `{"map", "left": [steps], "right": [steps], "lives": {side: n}}` (`lives` is not read). A step is `{kind, round, offset}` (ticks into
   the round; round 0 is before round 1 starts) plus what its kind needs:
   `buy` (tower, spot), `upgrade` (tower, spot, path, tier), `sell` (tower, spot), `target` (tower, spot, what),
   `eco` (what = the bloon set, income = send until our income is at least this), `power` (what, spot or none).
   The format, the loader and `save` are in `plan.py`, with the table of when a step counts as done.
2. **Following it** (`PlanPlayer._step`). The next step is the first one the board does not satisfy. It is played
   by one rule, `plan.due`, read by the player, its forks and the plan search (`Seat.apply`): at its ticks into
   its round (at once when that round is over), and not before the cash covers it; an eco step sends at once
   every send its income needs. The ladder game runs on the record's round clock, as the search does, so a plan
   scores on the ladder what it scored in the search. Nothing is weighed. A step the engine refuses for good, or that cannot be played at all, is dropped and the plan goes on.
3. **The triggers**, read at a think (every 60 ticks; `PlanPlayer._think`):
   - *an attack*: the real position is forked 1,200 ticks ahead with the plan followed inside the fork and bananas
     collected; a fork that ends below half the starting lives (`plan.HALF_LIVES`; below half already: with a
     life lost) is the trigger. The danger trigger (`opponent/danger.py`: a leak, or sent bloons deep on our
     side) brings the next think forward;
   - *his rush, anticipated* (when a tower of his is gone, `_he_sold`, and every `KILL_PERIOD_TICKS`): each rush
     his cash pays (`react.rushes`) that could take us below half our lives is forked on our side;
   - *an opening to kill* (every 300 ticks, `react.kill`);
   - *the plan no longer fits*: needs no code of its own. Lives lost is the attack trigger; a board or cash that
     is not the plan's simply makes another step the first unsatisfied one (the queue marks a step past its round
     "behind").
4. **The reactions.**
   - To an attack or a coming rush (`react.defend`): the answers are the next tier of each standing defence
     tower, a new tower of each defence type (at the plan's spot for it, else the map's), Tower Boost, Red Hot
     Spikes; a purchase the cash does not cover is funded by selling farms (the one with the least in it first).
     They are forked in their order up to the first that holds (the fork ends with at least half the starting
     lives); the one whose fork ends best by `plan.score` is taken, none when nothing ends better than doing
     nothing or the answer does as well bought one think later. Against an anticipated rush (not on the track)
     the answers are base towers placed from cash only.
   - To an opening (`react.kill`): the money counted is our cash, then cash plus the farms' sales, then plus every
     tower's. For each budget the three largest sends (as many of one unlocked bloon set as it buys, Bloon Boost
     after them) are candidates. One is forked on his field only if its RBE could reach his lives x `KILL_MARGIN`
     (1.25). It is a guaranteed kill when the fork's damage (his lives raised so damage past death counts) is at
     least his lives x 1.25 against his board, and still is after he has added, one at a time, the answer of his
     own list that saves him most. Then the sales go out and the sends follow as his queue takes them.
   - Back to the plan: after any reaction the next step is again the first one the board does not satisfy (a sold
     farm is bought again when the cash allows). When the optimiser has a quick search from a position, it is
     called here instead (`PlanPlayer._step`); it does not exist yet.
5. **What the bot shows** (`PlanPlayer.queue`, `.weighing`; the decision log's `plan/1` records; the overlay's two
   panels; `tools/plan_log.py <log>` prints a game's): the plan's next six steps in words with the round each is
   due by, and every fork of the last think: whether the board holds, each answer with its cost and what it sells,
   each rush of his tested, each kill candidate with what is sold, the damage against his lives, the margin, his
   answers, and its state.

Named numbers: `react.HOLD_TICKS` 1200, `RUSH_TICKS` 3600, `RUSH_N` 3, `KILL_MARGIN` 1.25; `player.PERIOD_TICKS`
60, `KILL_PERIOD_TICKS` 300, `RETRY_TICKS` 120; `plan.HALF_LIVES` 75, `END_ROUND` 16.

## Open

- open: `bloonsim/league/scan.py` and `tools/ladder_lib/fail.py` read the table core's `tables/1` records, which
  no game writes any more: the scan has nothing to read until it is rewritten for `plan/1` records.
- open: a kill found "guaranteed" has run once in a league game before his repeated answers were added (fork 191
  damage, real 34); with them the same send reads 37 and is not sent. No kill has been sent since: the sending
  path ran, a real kill has not been seen.
- open: live the forks run on the decider's thread and their wall time per think is not measured.
- open: sends with camo or regrow are not candidates; his reaction in a kill fork lands at once (9 ticks).
