# The plan search (replaces search v1 / v2; their design is `archive/search_v2/SEARCH_V2_design.md`)

Code: `tools/ladder_lib/search.py` (one file). Commands: `tools/ladder.py search | search-one | search-show | rounds`.

Test rush timing (branch `rush-when`, 2026-11-24; replaces "at the round end" in 4 and 5): for the lines kept at a
round end, right after each purchase of the line in that round (none bought: at the round end), budget = the most
cash + sales of the tested boards up to that tick; dead when a test kills it or a 4th test needs Tower Boost.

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

## State (updated as work lands; branch `search-fix`, worktree `wt/search-fix`)

Done (2026-11-14):
- v1, v2, their helpers and the drills moved to `archive/search_v2/` (git mv); `spots`, `frontier-one`,
  `search-covers`, `search-table`, `loadouts`, `drill-defence` are no longer commands.
- The new search is written and runs: one seat in 45 to 170 s, no hang, no Python-engine ticks; the pro's line
  replayed in it gives the record's own W to the dollar (DUDOBHC/1: 9277 = P), and the search's own value equals
  `judge_whole`'s W on the best line.
- Output is one plan per map side in the format of `bloonsim/decision_core/plan.py` (branch `plan-bot`), written to
  `bloonsim/decision_core/plans/<map>.json`.

- All 45 map sides searched once (`search --version nh-wiz --round 1 --procs 6`, 1,217 s wall); main (the plan
  bot) merged; the 25 plan files written over its stand-ins; the 87 ladder games played with them
  (`run --version worktree --round 1 --out-version plan-search-1`, 39 s) and judged. Numbers below.

- Search and ladder are one game (branch `plan-exact`, 2026-11-14). The 72 against 79 had three causes, traced on
  DUDOBHC/1: the ladder ran on the simulator's round clock and the search on the record's; the bot played a free
  step at an absolute tick of another seat's game (the sell never came), where the search clamped a step past a
  short round to the tick before the verdict (three steps in three ticks, which no bot can play); the hold check
  reacted to any life lost in its fork, where the search prices a life. Now: the ladder game runs on the record's
  clock (`ladder_lib/clock.py`); one timing rule, `plan.due` (ticks into the round, at once when the round is
  over, cash covers it), read by the bot, its forks and `Seat.apply`, which plays a step on the bot's decision
  ticks with its action delay; the plan is the line's steps of rounds up to K+1 with `round` and `offset`; the
  plan file stores `lives` (what the plan alone keeps to T(K+3) on its worst seat) and the hold check reacts only
  below it, and buys an answer only when it would do worse one think later.
- Searched again (`search --version plan-exact-0`, 6,949 s of search, no bot seeds: that folder held no ladder
  games) and played (`plan-exact-2`): the plan passes 78 of 87 in the search and 78 on the ladder, the same nine
  seats failing (46 of the 48 without a power flag); eight of the nine have the search's W near to the dollar.
  The one difference: DUDOCSF/1 (fails in both), where the pro's cash jump fires the sell-to-rush trigger and the
  bot sells its farm for a Chipper against a rush that the record does not hold.

- All rounds, one plan per map (branch `all-rounds`, 2026-11-20):
  - Lives: `W = FW + plan.lives_worth(lives)` in the verdict and the search (flat 20 a life down to 75, then
    `1500 * (1 + ln(lives / 75))`, dead below every live position); `LIFE_PRICE_BY_ROUND` is deleted.
  - Powers: `PLAN_POWERS` is Red Hot Spikes only; a planned use is charged `react.POWER_USE_PRICE` (500) in a
    line's value (the search's `W_search` is the verdict's W less that charge). Boosts are never plan moves.
  - Round k: the stored plan's steps of rounds before k are played and kept, rounds k, k+1 and k+2 are searched
    (the beam's layers), the value is the mean W at T(k+1), T(k+2), T(k+3), and the line's rounds up to k+1 are
    written back to the same plan file. The stored plan's later steps are a seed (`plan`); round 1 starts afresh.
    A seat whose record ends before T(k+2) is left out of round k.
  - One plan per map: all recorded seats of both sides are valued together; a step's spot is in the first seat's
    side and is mirrored on the other by `maps_ai.placement._mirror` (route fraction and offset; the sides' files
    are x-flipped drawings 1 to 2 px apart, not exact copies), and the plan file's two lists are that one line. A
    map whose routes are not congruent within `MIRROR_TOL_PX` (8) keeps a plan per side: cards, snowy_castle,
    swamp, yellow_brick, ying_yang.
  - `tools/ladder.py rounds --from A --to B --procs 6 [--version rounds] [--rerun]`: per round the search, the
    plans, the 87 ladder games to that round, the table, one line (also `ladder/<version>/own/r<K>/ROUND.txt`; a
    round with that file is skipped; a stopped round goes on from the results and games it has; everything else
    it prints is in `rounds.log` beside it). Rerunning an early round cuts the plans back to that round.
  - Time is bounded by layers (60 ticks apart over three rounds, 66 to 74) x `WIDTH` 32 lines x moves per line x
    the map's seats; the window is three rounds at every k, so the cost per round grows only with the round's
    length, the towers on the board (two upgrades and a sale each, every layer) and the bloons simulated. A round's
    wall time is its largest map's: offside (7 seats) took 2,200 s in round 2, battle_sands (3 seats) 460 s.
  - Measured (`rounds --from 1 --to 3 --procs 6`, folder `ladder/rounds`): round 1: 28 plans, search 77 of 87
    seats pass, ladder 76 of 87 (47 of the 48 without a power flag), 1,759 s; round 2: search 75, ladder 73 (33
    of 34 without a flag), 4,365 s (a second copy ran beside it for some minutes). Every failing seat but one
    in each round is a pro with a power the bot cannot have. DUDOCSF/1: the same W in the search and on the
    ladder (10,231), no farm sale.
  - Round 3 was stopped in its search with 13 of 28 plans on disk (no plan file written: the files hold the
    round-2 plans); the long run goes on from them.
  - The long run: `python3 -I tools/venv_run.py <root> tools/ladder.py rounds --from 3 --to 10 --procs 6` (rounds
    1 and 2 are on disk in `ladder/rounds` and are skipped). About an hour a round from round 2 on. A stop of the
    command can leave its six search processes running until their map is done; wait for them before starting it
    again, or two copies search the same maps.
  - Eco sends are in the move set (every layer, one send and as many as the cash and queue take) and lose on
    value in rounds 1-2: the near horizon is `NEAR_ROUNDS` 5 rounds, about 16 payouts, so a 42-dollar send (+1.7
    income, 0.0405 a dollar) returns about 0.65 dollars a dollar when bought last and about 1.0 with the window's
    9 payouts added, against 1.0 for cash held and about 1.3 for a farm dollar (its resale counts as liquid). Only
    the search's value is near-only; the verdict also reads the end horizon, where income wins.

Next (open):
1. Bananas: the search collects every 60 ticks, the bot as they settle; no seat's verdict moved on it, the cash
   can differ by a banana for some ticks.
2. A price for a power use, so powers can be plan steps (`PLAN_POWERS`).
3. A tighter bound (the gap is 7,300 to 10,200 on every map side: it proves nothing).

## The choice, and why (ten lines)

1. Method: a beam search over purchases in game time, every node a complete playable line, valued by simulating
   it to the end of the window and scoring it with the ladder's own formula (`table._fw`, `LadderParams`); the
   final lines are judged by `table.judge_whole` itself.
2. A node's value is exact for the line "these moves, then nothing more", so ordering is by the verdict, the best
   line found is always real, and no bound is needed to prune.
3. Saving is a move: a purchase that is not affordable now is tried at the first grid tick it is (one walk forward
   per node), so "wait for the farm" competes by its true value instead of dying in the beam.
4. A purchase is offered to a node once (now, or at the first tick the cash allows): idle cash earns nothing, so
   later is never better; sells and eco sends, whose timing matters, are offered at every grid tick.
5. Duplicates merge on the engine's state hash; the beam keeps every board's best line (tower types and tiers)
   before any board's second, so one board's timing variants cannot fill it.
6. Seeds (each seat's pro where playable with the loadout, the bot's ladder game) are lines in the same space:
   their prefixes enter every layer, so the result is never below a seed and deviations from them are searched.
7. One plan per map side: a line is a list of steps keyed by (round, ticks into the round, tower type, spot),
   played on every recorded seat of that side at once; its value is the mean verdict value over those seats.
8. The search plays one round past the plan (to T(K+3)); a line's value is the mean of its W at every verdict
   tick of the window (T(3) .. T(K+3)); the plan is the line's rounds 1..K+1. So the plan's last round is not the
   search's last: it cannot win at T(K+2) by selling the defence, nor at T(K+3) by giving up T(K+2).
9. Time is bounded by construction: layers x beam width x moves per node simulations; no wall cap. Status:
   `exhausted` only if the beam never cut; else `gap` = a true upper bound minus the best (the bound is loose).
10. Rejected: fixing v2 (3,800 lines; depth-first under a time cap with a bound twice the reachable value explores
    one path; its sleeping sets and frontier carry are where the unsound pruning sat).

## Causes of the old search's defects

1. Little added, cap always hit, useless bound: depth-first branch-and-bound needs a tight bound; v2's root bound
   counted powers the bot does not have and two farm terms (about twice any reachable value), so nothing was cut and
   the 720 s were spent near one path. The lines that passed came from the seed neighbourhoods.
2. Monotonicity violations: v2 pruned on "more defence is never worse" and "earlier is never worse" as proofs. The
   new search proves nothing with them; "a purchase is offered once" only saves work, and every kept line's value
   is simulated.
3. Hang with Apprentice + Farm + Chipper: not in the simulator (the same seats run here with no Python-engine tick
   and no stall); it sat in v2's own stages after the fixture line (the bot's game replayed in process with that
   loadout, then the frontier and finals with no output). Not traced further: that code is archived.
4. "Dead in the next round" wrong, churn at the window's end: the value was read at T with a continuation that did
   not defend. Here the next round is searched like the others (item 8).
5. Best chosen by lives first: `_best_line`. Here there is one value, W.
6. Found on the way: with powers in the move set the search spends all three Red Hot Spikes in round 1 (they hold
   rounds 1 to 3 alone), because the verdict puts no price on a power use. Powers are out of the plan's moves
   (`PLAN_POWERS = ()`); they stay with the live reactions.

## Output

`bloonsim/decision_core/plans/<map>.json`: `{"map", "left": [step...], "right": [step...]}`; a step has `kind` (buy /
upgrade / sell / target / eco), `tower`, `spot`, `path`, `tier`, `what`, `income`, `round`, `tick` (on the first
seat's clock) and `offset` (ticks into the round, the search's own clock). Results per map side (the plan against
the pro and the bot's ladder game on every seat, the seeds, counts, time): `game_data/league/ladder/<version>/own/
r<K>/search/<map>_<side>.json`; `search-show --version V --round K` prints the table of all, with `--map` one side.

## Result, round 1, all seats (2026-11-14; bot games of `nh-wiz`, the loadout Farm + Chipper + Apprentice)

In the search (each plan replayed on its seats on the record's clock, judged by `judge_whole` at T(3)):
- the plan passes the verdict on 79 of 87 seats; the bot's ladder games of `nh-wiz` on 61;
- the plan is above the bot's game (W near) on 73 of 87; every plan's value is above its best seed (by 325 to
  2,970 mean W), all 45 found by the search, none a seed;
- the 8 that fail: 5 where the pro used Copy Eco or other powers the bot cannot have (DUAATBU/0 and /1, DUDLYPA/1,
  DUEKUHP/0, DUDOVLS/0, 1,200 to 2,200 behind), DUDOCSF/1 (-762), DUDODGU/1 (-302), DUDOTXX/1 (-428);
- no map side exhausted; gap to the bound 7,271 to 10,186; no hang, no Python-engine fallback;
- time: 43 to 436 s a map side (1 to 4 seats), 7,138 s summed, 1,217 s wall at 6 processes.

On the ladder (the plan bot playing the plans, `plan-search-1`): 72 of 87 pass (the stand-in plans: 70); of the
48 seats without a power flag 44 pass (the stand-ins: 45). See "Next" item 1.

The table of every seat: `tools/ladder.py search-show --version nh-wiz --round 1`.
