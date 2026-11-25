# The plan, the reaction and the plan search

From the code: `bloonsim/decision_core/` and `tools/mismatch.py` at 41bf7904 (`rush-cost`); `react.defend`,
`react.kill` and the search, `tools/ladder_lib/search.py`, at fbe37023 (`rush-cost`, `order-search` merged); the spots (§4, Spots) and `react.answers` (4) at d652748f
(`spot-facts`). Older
designs (search v1 / v2, the line search, method D): this file's git history and `archive/search_v2/`.

## 1. The plan (`plan.py`)

- File `decision_core/plans/<map>.json`: `{"map", "left": {"economy": [step], "defence": [step]}, "right": ...}`.
  `Plan(economy, defence)` is two ordered tuples of `Step`; `Plan.all` is economy then defence (a step's index).
- `Step(kind, tower, spot, path, tier, what, income, round)`: `buy` (tower, spot), `upgrade` (tower, spot, path,
  tier), `eco` (`what` the bloon set, `income` the target). Only defence steps carry `round`. Done is read from the
  board (`done`): a tower of the type within `SPOT_PX` of the spot; its path tier count; our income at the target.
- `next`, the one executor (live player and every fork): the first open defence step with a round r, due from
  round r-1's start, when the cash covers it (nothing while it is not covered); else the first open economy step
  when the cash covers it (an eco step: room in the send queue too). An eco step the game does not allow yet is
  passed over; an unplayable tower step goes to `dropped`. A defence step without a round is the reaction's.
- `fit`: each open buy step whose spot is not legal on the board (mask, a standing tower) moves to the nearest
  legal spot, its tower's later steps with it (`respot`). `claim`: a placement plays the open buy step of its type
  at its spot, else the first open defence buy step of its type, moved to the placement's spot.
- `economy`: cash + every tower's sale + income x the payouts left to the end of round `END_ROUND` + farm bananas
  a round x `FARM_COLLECT` x the rounds left (at least `MIN_ROUNDS_LEFT`). `score(eco, lives, ticks)`: dead below
  everything (a later death higher); alive, each life below `HALF_LIVES` ranks above any economy; at or above half
  the economy alone. `spare(lives)`: (lives above half) // `BUFFER_RUSHES`. `past(lost, lives)`: ceil(`DEFEND_MARGIN`
  x lost) - spare(lives), at least 0; 0 is "holds".

## 2. The reaction (`react.py`)

- `run` is one fork on the engine in chunks of `CHUNK_TICKS`: our plan by `next` (buy spots by `fit`), bananas
  collected; `ours` / `his` actions, `late` (ours, issued once the cash covers them), a `stream` by one side (as the
  queue takes it) and a `counter`, `foe` (the target uses his defensive powers on sent bloons), `need` (a kill's
  race), `issued` (ours on their way, at their landing tick; no plan step before the last lands), `money` False (no
  economy step), `answer` (after each chunk), `towers` (the fork defends as live: a `defend` think every
  `THINK_TICKS`, before any economy step). Returns (lives we lost, he lost, ticks, rollout, goal tick). With a
  stream it ends when the streams are out and their bloons gone (`whole`: it runs its ticks).
- `delay(a)`: place / upgrade / sell / power land `PANEL_DELAY_TICKS` after the decision, a send `DELAY_TICKS`.
  `owed`: the cash our actions on their way still take; plan steps and late purchases take only the rest. `held`:
  the think's first row is "holds". `money_step`: an economy step only after a think that bought nothing and held.
- `answers` order: (0) the plan's open defence steps, one, then it and the next, as far as the cash covers; (1)
  the next tier of each standing defence tower, cheapest first; (4) a new tower of each defence type at each of
  its `_spots` (§4, Spots), each its own answer; then Red Hot Spikes (2) and Tower Boost (3); then the purchases the cash does not cover, paid by farm sales
  (the farm with least in it first) or `short` (only waited for). A camo-only tier is offered only with camo present.
- `defend`: the base fork (`HOLD_TICKS`, plan defence followed, no economy step, pending actions as issued) holds
  when `past(lost, lives)` is 0: no answer. Else (1) the group-0 answers from cash, the first that holds taken.
  (2) The other answers in order (upgrades, new towers, cheapest first; Red Hot Spikes; Tower Boost; then those
  paid by farm sales), each forked, at most `HOLD_N` holders of each resort (`_resort`); once one holds, no power
  and no purchase the cash does not pay is tried. (3) Before the first power or beyond-cash answer, the waiting
  forks (each such purchase bought by `late` once the cash covers it, until one holds). Gate: powers, then sale
  answers, only when no cash answer and no wait holds and the best line without them (fewest lost of the base,
  cash answers and waiting forks) ends below `HALF_LIVES` after `DEFEND_MARGIN`. (4) The holders of all resorts
  reached, forked on with the plan to the checkpoint (next `GOAL_N` open steps, from the next round's end to the
  round after's): alive, fewest past the bar, back on the plan, soonest, most checkpoint steps, most cash, earlier
  on a tie (no open step: `score` at the next round's end). (5) None holds: the best `score` end of nothing, each
  forked answer, the waiting fork, the next economy step if the cash nothing on its way takes pays it. A refused
  answer is a row, not weighed. Economy only after a think that held (`money_step`; `_short`, the fork's `short`).
- `rushes(ms, sender, gd, budget)`: the one candidate list of sends (test rush, kill, his counter): per bloon set,
  as many as the budget buys and the queue lets out in `RUSH_TICKS`, plain / camo / regrow / both, of the `RUSH_N`
  sets with most RBE and the largest of each immunity, Bloon Boost when ready. `funds`: none / farms / all sold.
- `kill`: candidates are `rushes` for our cash plus every tower's sale with RBE at least his lives x `KILL_MARGIN`,
  forked only when `_open` finds their inputs moved, at most `KILL_N` a think. None when over half his defence's
  sale value is in `pool.REPORTED_TOWERS` (steered by flight / pointer inputs the forks do not make), or when the
  fork of his board without our sends (once a call; `KILL_LAG` + `RUSH_TICKS`, his all-in `_answer` from now)
  fails `plan.past` for his loss and lives. Each from the `funds` levels cheapest up, first send after `KILL_LAG`,
  his powers used. A level that does the damage is forked again with his all-in (`_answer`: from our first send's
  landing, after each chunk, the first answer his cash and farm sales pay), Bloon Boost placed by two more forks,
  then against `_counter` (his strongest rush his cash pays, RBE x `DEFEND_MARGIN` at least our lives); the first
  level where he loses the damage before we lose our lives (with the margin) is the kill. No damage at any level:
  one fork with `KILL_AHEAD` x our money. Else the best candidate is forked from the next round's start; when it
  kills there, that wait is returned.

## 3. The live player (`player.py`, `PlanPlayer.act`)

Every call: bananas collected; the plan loaded once a match; results read (`enact_results`: an invalid placement
is issued again at its planned spot without offset, dropped at the second; a `REFUSED_FOR_GOOD` refusal drops the
step); `_follow` (a tower placed off its issued spot within `MOVED_PX`); `_fit`; a pending action leaves the list
on its result, after `RETRY_TICKS`, or when its effect is on the board (`_landed`). A leak or deep sent bloons
bring the next think to `URGENT_TICKS` after the last. A think runs every `PERIOD_TICKS` unless `next` has a due defence step and nothing is pending; it
runs whether actions are pending or not: `defend` with the pending actions in every fork (an answer action equal
to a pending one is not issued again), on the cash less what a kill stream still takes. The kill check runs only
when the base fork held, no kill stream is running and nothing is pending. With nothing pending: the think's
answer, else the kill stream's next sends, else (no stream) the plan step of `next` (an economy step through
`money_step`; a placement by `_place`: up to `JITTER_PX` offset where it keeps the other planned spots legal).

## 4. The search (`search.py` at fbe37023)

- `Game(map, side, K, params, prefix)`: both loadouts `BOT_TOWERS` + the bot's powers, seed 1, the rules of the
  pool's first ladder seat (`arena()`), core `cpp_full`, his lives raised. `setup`: `arm` (every non-farm tower on
  the prefix's board at round K's start placed on his side from tick 0, round 1: one Apprentice 0/0, so a round
  ends when his round bloons clear), the peer, the value root (his cash 1e9, our powers set as spent). Fixed: the
  prefix's (round K-1 result's) items done by round K's start in a value game, first in their lists; `prev` the
  prefix with them first, `base` them alone.
- The peer (`peer`): our seat from round K's start, round K by the prefix, K+1 and K+2 by `invest` (each `CHUNK`
  ticks the economy purchase with the shortest payback, the wait for cash included). Per round its length and his
  eco stream (`stream`: the unlocked send with income change > 0 and least cost / income change, as many as the
  round's starting income x its payouts pays, at the ticks `queue` takes them). The saver: from round K's start,
  no plan, no eco, its reaction holding the peer's K and K+1 eco streams; at round K+2's start cash, income, timer.
- `value(plan)`: one game from the match start, the plan by `react.run` with the reaction (`towers`), the peer's
  eco stream sent at us from the start of rounds K and K+1. At round K+2's start three games: (1) the peer's round
  K+2 stream; (2) a rush at the round's start; (3) a rush at half the peer's round K+2 length; no eco in (2), (3).
  Rush budget: the saver's cash + its income x the payouts by the rush tick. `rush`, per plan and game on its own
  board at the rush tick: per set of `react.rushes`' rows (single sets only, no mix), as many as the budget pays,
  its Bloon Boost after, scheduled by `queue` to the round's end, forked on the towers standing then alone
  (`react.run`, no reaction, `whole`); the set taking most lives (ties: most sends taken). A game runs to round
  K+3's start, then until his sent bloons are gone; one (rush tick, schedule) is played once.
- A game's end (`end`): lives, purchases, his sends, and `eco` (`plan.economy` from the ticks into the round) +
  `credit`: min(1, spendable cash (cash less `react.owed`) / price) x the gain of the plan's first open economy
  item (after `plan.fit`: `eco` with it bought now and its price added less `eco` as is, both played the ticks it
  takes to land); 0 with no open priced item or no positive gain. Value: dead in a game, `score(0, 0, earliest
  death tick)`; else `score(mean economy of the three, fewest lives left)`.
- Enumeration (`candidates`): from `base`, every sequence of `N_MOVES` moves F (next farm at its first free spot),
  T (next path-0 tier of the first farm under tier 4, other path at most 2), E (an eco item of the round's eco set
  at `ECO_STEP` more income, merged into a free eco item it follows); a sequence with an impossible move is left
  out. Each with every defence opening: none, or one tower of each defence type at its first free spot by round K+1
  or K+2. These and `prev` are valued.
- Spot pass (`spot_pass`, on the enumeration's best): each free defence buy item in turn at each of its first
  `N_SPOTS` free spots (`spots`: the type's pass winner first, then the spot table's order, none overlapping the
  plan's towers), the best kept and made its type's first spot (`pref`); the best `N_TOP` are valued again with
  their towers there (`relocate`). Farms are not in the pass. Where the spots come from: Spots, below.
- Refine: the beam starts as the best `WIDTH` valued plus the best of each defence opening. A layer values (by
  `WORKERS` processes) every new child of the beam's plans under `MAX_ITEMS` items: one item inserted after the
  fixed items (a tier after its tower's items) or one free item removed (an eco item, a tower's last item);
  economy: next farm, each open farm tier (at most 4, other path at most 2), an eco item at every place; defence:
  each defence type at its first free spot, each open tier of a listed tower, each without a round, by K+1, by
  K+2. Stop: no new child, or the layer's best does not beat the best valued before it. Next beam: the layer's best
  `WIDTH` plus the best of each defence timing (round of the first defence item with one); same lists, one node.
  Then the spot pass on the best valued plan; its plan is returned.
- Saved: `game_data/league/ladder/<version>/own/r<K>/search/<map>_<side>.json` (`plan-search/3`: value, the three
  games, `prev`'s value, fixed counts, nodes, width, `steps` per side, `early` (the best plan with a defence item by
  round 1 or 2), the spot table and notes, wall seconds, commit / dirty / argv); reused only at the same commit and
  uncommitted changes; `search` writes each side to `decision_core/plans/<map>.json`. A mirrored map is searched on
  `left`; the other side gets mirrored spots (`other_side`, `equivalent_spot`; no legal spot: the item left out).

### Spots (`tools/ladder_lib/atoms.py`, `bloonsim/maps_ai/placement.py`, `bloonsim/maps_ai/spot_strength.json`)

- The spot table (`AtomSource.build`, once per `Game` on the root board; `spot_table()` is saved with the search
  result). Per placeable loadout tower, candidates kept when `can_place` on the root and 4 px from every kept one:
  - Apprentice, Chipper: `placement.pro_spots` without the recording-derived ones, then the planner's coverage
    spots (`_coverage`: grid points every `COVER_GRID_PX` by descending `SpotPlanner.score("coverage")`, mask-valid,
    free, `COVER_SEP_PX` apart), at most `N_COVER` of them (`search.py` sets `N_COVER`, overriding
    `LadderParams.N_COVER`). The list is then ordered as `placement.measured_spots` (`_by_strength`); a spot the
    measured list does not hold goes after, in table order.
  - Banana Farm: the farm chain only (`_farm_chain`): the planner's "farm" spot (`SpotPlanner.choose`, anchored on
    the last chain spot), free of the root board, of the chain's held spots and of the first
    `FARM_KEEP_CLEAR` spots of `measured_spots` (Apprentice 3, Chipper 2), until `FARM_SPOTS` (8) farms fit without
    overlap or none is free (a note says which). No recorded or pro-book spot.
- Recording-derived (`placement.recorded` of `placement.pro_provenance`): provenance "data", "mirror", "data-weak"
  (a simscore / book cluster with recorded rows), "pro_line" (the recorded pro line's place steps) and "transfer*".
  The base books' spots (`book_sim.json`, `book.json`, "book") and clusters without recorded rows are kept.
- `measured_spots(gd, map, side, tower)`: the `spot_strength.json` rows of the type's early config (`STRENGTH`:
  Apprentice A0/0, Chipper C0/0) on the map side, sorted by `rank` + `late.rank_late`, ties by `rank`, the
  recording-derived ones removed; [] for another type; a side the file does not hold raises. Cached per process.
- `spot_strength.json` (header: tests, configs, seeds, ranks, `added`, `late`). Per map, side and config
  (A0/0, A1/1 bought path 1 then path 0, C0/0, C1/0) one row per spot: `x`, `y`, `from`, `table_index` (its place in
  the table it was measured from; null for an added row), per test `lives` and `lives_per_seed`, `pops`, `total`,
  `rank`, `rank_natural`, `rank_sends`; the A0/0 and C0/0 rows also `late`.
  - Early tests: the one tower alone on our field (`match.scenario`, the root's config, cash 0, lives 100000; C++
    engine): round 2's, 3's and 4's natural waves, and 20 x RedGroup1, 15 x BlueSpaced1, 10 x PinkSpaced1 sent in
    round 8 with no natural waves. `total` the lives lost over the six; `rank` 1.. by `total`, ties more pops.
    Rows with a `table_index`: the spot table of `search.Game(map, side, 1)` when measured, up to 20 a type, seed 1.
    Added rows: the coverage spots a table with `N_COVER` 12 adds (`spot_facts.py more`), seed 1; `add` recomputes
    every rank over all rows.
  - Late tests (`late`): A0/0 rows as Apprentice 2/3 (path order 0, 0, 1, 1, 1), C0/0 rows as Chipper 2/1 (0, 0,
    1), alone, against 1 and 3 x RainbowGroup1 regrow, 6 x CeramicGroup1 and 1 x MOABSpaced1, each sent in round 18
    with no natural waves; the MOAB test at Apprentice 2/4 and Chipper 3/1. `lives` the RBE leaked (lives 100000),
    the mean over seeds 1, 2, 3; `total` their sum; `rank_late` 1.. by `total`, ties by `rank`.
- Who takes what: the search's enumeration and refine take a type's first free spot (`free`); the spot pass tries
  its first `N_SPOTS` (5) free spots, the pass winner (`pref`) first. The reaction (`react._spots`) offers a new
  Apprentice or Chipper at the first `NEW_SPOTS` (3) spots of `measured_spots` that `can_place` on the board and
  overlap no open plan buy step's spot, each its own answer; none: `nearest_legal` of the first measured spot with
  the plan's spots kept clear. The live player places plan steps at their plan spots (`plan.fit`, `_place`).
- Rebuilding the data file (`tools/spot_facts.py`, scripts by `tools/venv_run.py`):
  1. `spots --maps M ... --quiet --out F` per batch, then `merge F ...` (writes the file anew: early rows only);
     batches of 8-24 sides took 3-9 minutes a process.
  2. `more --maps M ... --n-cover 12 --out G`, then `add G ...`: only coverage spots beyond the search's own table
     (`search.N_COVER`) are added, so with the table at 12 this step adds none; batches of 20 sides ran within 12
     minutes a process.
  3. `late --maps M ... --seeds 1 2 3 --out H`, then `late-add H ...`; batches of 14 sides ran within 12 minutes a
     process.
  Reports: `summary`, `sources`, `farms`, `noise`, `late-summary`, `late-noise`, `late-combined --maps M:side`.

## 5. Commands (`tools/ladder.py`)

- `search-one --version V --round K --map M [--side]`: one map side (K > 1 needs this version's round K-1 result).
  `search --version V --round K [--maps] [--procs N] [--rerun]`: `search-one` per map (default the "search" list of
  `maps_ai/arena_maps.json`), child processes, 7200 s each, then the plan files. `search-show`, `plan-repair`.
- `rounds --from A --to B --version V [--procs 6] [--maps] [--rerun]`: per round the search, the recorded seats'
  ladder games (`run --version worktree --out-version V`), the table, `ROUND.txt` + `MANIFEST.json` (a round on disk
  at the same code is skipped), output in `rounds.log`.

## 6. The checker (`tools/mismatch.py --version V --round K [--to K2] [--map M]`)

Plays nothing. Sends of the last 600 ticks are a rush when one finds the send queue (6 sets, one taken per 40
ticks, empty at the window's start) full. A seat where the pro used a power on the bot counts nowhere; a pro's
own `EconomyPower_*` leaves the seat out of M5 only.

- M1: a run of "does not hold" records with no send received in the last 600 ticks; M1 search: a search game
  that ends dead or below `HALF_LIVES` (counted in the stream game). M2: an answer taken that is a new tower or
  Tower Boost, with no rush in the last 600 ticks. M3: a sale.
- M4: dead; lives under 75; under 100 before round 7; more than 5 under the pro's at T(K+1) / T(K+2) with the
  economy not above his. M5: economy under 0.97 of the pro's (two such seats or more); the median under the pros'.
- M6: cash over $700 for more than 600 ticks, unless saving for the next plan step. M7: from round 2, cash $100 or
  more, the position holding, no eco send for 600 ticks, while the next plan step is eco.
- M8: a plan item not done at the game's end (a defence item with round r: at round r's start) in half the side's
  seats or more (the reaction's items and items behind an economy item being saved for: printed only); an economy
  item bought out of order; a tower type placed more often than the plan's items and new-tower answers. M9: Red Hot
  Spikes three times or more before round 3. M10: a plan item that is a sale, boost or power. M11: a search > 180 s.

## 7. Constants

| name | value | where |
|---|---|---|
| `END_ROUND`, `MIN_ROUNDS_LEFT`, `HALF_LIVES`, `BUFFER_RUSHES` | 19, 4, 75, 3 | `plan.py` |
| `DEFEND_MARGIN`, `FARM_COLLECT`, `SPOT_PX` | 1.25, 0.98, 4.0 px | `plan.py` (`react.py` imports the margin) |
| `HOLD_TICKS`, `THINK_TICKS`, `CHUNK_TICKS`, `HOLD_N`, `GOAL_N` | 1200, 60, 30, 3, 3 | `react.py` |
| `RUSH_TICKS`, `RUSH_N`, `DELAY_TICKS`, `PANEL_DELAY_TICKS`, `KILL_MARGIN`, `KILL_AHEAD`, `KILL_N`, `KILL_LAG` | 3600, 3, 9, 50, 1.25, 2.0, 3, 450 | `react.py` |
| `PERIOD_TICKS`, `URGENT_TICKS`, `RETRY_TICKS`, `JITTER_PX`, `MOVED_PX` | 60, 15, 240, 7.0 px, 12.0 px | `player.py` |
| `WIDTH`, `MAX_ITEMS`, `WORKERS`, `ECO_STEP`, `N_MOVES`, `N_SPOTS`, `N_TOP`, `CHUNK`, `N_COVER` | 3, 16, 12, 10.0, 4, 5, 10, 60, 12 | `search.py` |
| `NEW_SPOTS` | 3 | `react.py` |
| `FARM_SPOTS`, `FARM_KEEP_CLEAR` | 8, Apprentice 3 / Chipper 2 | `tools/ladder_lib/atoms.py` |
| `COVER_SEP_PX`, `COVER_GRID_PX` | 24.0 px, 8.0 px | `tools/ladder_lib/params.py` |
| `STRENGTH` | Apprentice A0/0, Chipper C0/0 | `bloonsim/maps_ai/placement.py` |
