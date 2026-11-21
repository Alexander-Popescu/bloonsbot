# The decision method: play the plan, leave it only on a trigger

Approved by the owner 2026-11-14; it replaces the line-table core (archived with its design text under
`archive/table_core/`). Code: `bloonsim/decision_core/` `plan.py` (194 lines), `react.py` (306), `player.py` (274).

## The method

1. **The plan.** Offline, the optimiser writes one plan per map for the bot's fixed loadout (Banana Farm, Bloon
   Chipper, Monkey Apprentice; Tower Boost, Bloon Boost, Red Hot Spikes): `decision_core/plans/<map>.json`,
   `{"map", "left": [steps], "right": [steps], "lives": {side: n}}`. A step is `{kind, round, offset}` (ticks into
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
     collected; lives lost in the fork is the trigger, past the ones the plan itself gives away (the file's
     `lives`: what the plan's line keeps through its searched rounds on its worst seat; the search prices a life
     and may let some go, and that is no attack). The danger trigger (`opponent/danger.py`: a leak, or sent
     bloons deep on our side) brings the next think forward to 15 ticks after the last one;
   - *a sell to rush* (`_he_sold`): a tower of his is gone, or his cash rose between two looks by more than his
     income plus `CASH_JUMP` (500). Each of the three largest sends his cash pays is forked on our side;
   - *an opening to kill* (every 300 ticks, `react.kill`);
   - *the plan no longer fits*: needs no code of its own. Lives lost is the attack trigger; a board or cash that
     is not the plan's simply makes another step the first unsatisfied one (the queue marks a step past its round
     "behind").
4. **The reactions.**
   - To an attack or a coming rush (`react.defend`): the answers are the next tier of each standing defence
     tower, a new tower of each defence type (at the plan's spot for it, else the map's), Tower Boost, Red Hot
     Spikes; a purchase the cash does not cover is funded by selling farms (the one with the least in it first).
     They are forked cheapest first, a power priced at `POWER_USE_PRICE` (500), every sale-funded answer after
     every other; the first that loses no life is taken, else the one that loses fewest (never worse than nothing).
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

Named numbers, all of them: `react.HOLD_TICKS` 1200, `RUSH_TICKS` 3600, `RUSH_N` 3, `POWER_USE_PRICE` 500,
`KILL_MARGIN` 1.25; `player.PERIOD_TICKS` 60, `KILL_PERIOD_TICKS` 300, `CASH_JUMP` 500, `RETRY_TICKS` 120.

## Done / next

- done (2026-11-20, branch `all-rounds`): lives have one price, `plan.lives_worth` (`LIFE_PRICE` 20 a life down
  to `HALF_LIVES` 75; below, `20 * 75 * (1 + ln(lives / 75))`, so the next life costs `1500 / lives`; dead is below
  every live position), read by the ladder's verdict, the plan search and `react.defend`. `defend` no longer takes
  the first answer that holds: it takes the answer that leaves us worth most (the worth of the lives it keeps less
  its cost; a power use costs `POWER_USE_PRICE`), and none when no answer is worth its cost.
- done: rush anticipation. On the sell or cash-jump trigger alone (`defend` with a `stream`) the answers are base
  towers placed from cash: no upgrade, no power, no farm sale. The full list (upgrades, placements, Tower Boost,
  Red Hot Spikes, farm sales last) is for what is on our side and seen (the hold fork of the real position).
- done: powers. The plan holds no Tower Boost or Bloon Boost (they stay in `defend` and `kill`); it may hold Red
  Hot Spikes, each planned use charged `POWER_USE_PRICE` in the search's value. One plan per map: the file's two
  sides are one line, the spots mirrored (`tools/ladder_lib/search.py`).

- done: the format and loader; the player; the three triggers; the answers and the kill by forks; the two lists,
  the overlay panels and the smoke check printing them from the live replay; the table core, the labs, the answer
  enumeration, `economy/moves.py`, `ui/table.py` and the two opening builders archived (`archive/table_core/`).
  `decision_core` + `lab`: 13,294 lines before, 936 after.
- done: stand-in plans (`tools/plan_from_ladder.py --version nh-wiz`): per map side the best ladder game of the
  table core, its actions up to its first sale or Tower Boost. They are not optimal plans; the optimiser's replace
  them (same files).
- measured: round 1, 87 seats: 70 pass, 45 of the 48 without a power flag (`pb-87b`, the final code; `pb-87a` before the kill model gave the same); the same loadout on the
  table core: 61 and 36 (`nh-wiz`). Every seat has 150 lives at the end of round 1 and all 17 failing seats have
  150 in the table; all 17 failures are economy. A game
  takes 1.5 s (the table core: 20 s), the 87 seats 74 s. One whole league game against the reacting pro
  (`smoke.py --full`): 150 lives to the limit at round 20, 36 s.
- next: the optimiser's plans in `decision_core/plans/` (branch `search-fix`); then the 87 seats again.
- next: the quick search for a new plan after a reaction, called from `PlanPlayer._step`.
- open: `bloonsim/league/scan.py` and `tools/ladder_lib/fail.py` read the table core's `tables/1` records, which
  no game writes any more: the scan has nothing to read until it is rewritten for `plan/1` records.
- open: a kill found "guaranteed" has run once in a league game before his repeated answers were added (fork 191
  damage, real 34); with them the same send reads 37 and is not sent. No kill has been sent since: the sending
  path ran, a real kill has not been seen.
- open: live the forks run on the decider's thread and their wall time per think is not measured.
- open: sends with camo or regrow are not candidates; his reaction in a kill fork lands at once (9 ticks).
