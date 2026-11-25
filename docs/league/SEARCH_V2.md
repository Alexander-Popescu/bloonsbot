# The plan, the reaction and the plan search

From the code: `bloonsim/decision_core/` and `tools/mismatch.py` at 41bf7904 (`rush-cost`); the search,
`tools/ladder_lib/search.py`, at branch `order-search` commit 2f2af6a0 (2026-11-25 14:03). Older designs (search
v1 / v2, the line search with its futures, method D): this file's git history and `archive/search_v2/`.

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
  the next tier of each standing defence tower, cheapest first; (4) a new tower of each defence type at the map's
  spot; then Red Hot Spikes (2) and Tower Boost (3); then the purchases the cash does not cover, paid by farm sales
  (the farm with least in it first) or `short` (only waited for). A camo-only tier is offered only with camo present.
- `defend`: the base fork (`HOLD_TICKS`, plan defence followed, no economy, pending actions in it) holds when
  `past(lost, lives)` is 0: no answer. Else the group-0 answers from cash in order, the first that holds taken;
  else the other answers in order, up to `HOLD_N` that hold in the first holder's resort. Before the first power or
  beyond-cash answer, the waiting forks (each purchase the cash does not pay, bought by `late`; the first that
  holds). Powers, then sale-paid answers, only when the base ends below `HALF_LIVES` after the margin and no cash
  answer and no wait holds. Several holding: each forked on with the plan to the checkpoint (next `GOAL_N` open
  economy steps, at least to the next round's end): alive, fewest past the bar, back on the plan soonest, most
  checkpoint steps, most cash. None holding: the best `score` end of doing nothing, each forked answer, the waiting
  fork, the next economy step bought now. An answer the engine refuses in its fork is a row, not weighed.
- `rushes(ms, sender, gd, budget)`: the one candidate list of sends (test rush, kill, his counter): per bloon set as
  many as the budget buys and the queue lets out in `RUSH_TICKS`, plain / camo / regrow / both, of the `RUSH_N`
  sets with most RBE and the largest of each damage immunity, Bloon Boost appended when ready. `funds`: nothing
  sold, the farms sold, every tower sold.
- `kill`: candidates are `rushes` for our cash plus every tower's sale with RBE at least his lives x `KILL_MARGIN`,
  forked only when `_open` finds their inputs moved, at most `KILL_N` a think; each from the `funds` levels cheapest
  up, first send after `KILL_LAG`, his powers used. A level that does the damage is forked again with his all-in
  (`_answer`: from our first send's landing he buys, after each chunk, the first answer his cash and farm sales
  pay), Bloon Boost placed by two more forks, then against `_counter` (his strongest rush his cash pays, RBE x
  `DEFEND_MARGIN` at least our lives); the first level where he loses the damage before we lose our lives (with the
  margin) is the kill. No damage at any level: one fork with `KILL_AHEAD` x our money. Else the best candidate is
  forked from the next round's start; when it kills there, that wait is returned.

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

## 4. The search (`search.py` at 2f2af6a0)

- `Game(map, side, K, params, prefix)`: the map side, both loadouts `BOT_TOWERS` + the bot's powers, seed 1, the
  rules of the pool's first ladder seat (`arena()`), his lives raised. `arm`: every non-farm tower standing on the
  prefix's board at round K's start is placed on his side from tick 0 (round 1: one Apprentice 0/0), so a round
  ends when his round bloons clear. The value root: his cash 1e9, every power of ours set as spent.
- Fixed: the prefix's (round K-1 result's) items done by round K's start in a value game, first in their lists.
  Roots: the prefix (bought items first) and its bought items alone; the empty plan is valued too.
- The peer (`peer`): our seat from round K's start, round K by the prefix, rounds K+1 and K+2 by `invest` (each
  60 ticks the economy purchase with the shortest payback including the wait for cash). Per round its length and
  his eco stream (`stream`: the unlocked send with income change > 0 and the shortest cost / income change, as
  many as the round's income x payouts pays, at the ticks `queue` takes them). The saver: the peer from round K
  with no plan and no eco, its reaction holding the eco stream sent at it, to round K+2's start (cash, income).
- `value(plan)`: one game from the match start, the plan run by `react.run` with the reaction (`towers`). In rounds
  K and K+1 the peer's eco stream is sent at us. At round K+2's start it parts into three games: (1) the eco
  stream; (2) a rush at the round's start, budget the saver's cash; (3) a rush at half the peer's round length,
  budget the saver's cash plus its income paid by then. No eco in the rush games. The rush is the `rushes` row
  that takes most lives from the towers standing at round K+2's start alone. Games with the same schedule are
  played once. Each runs to round K+3's start and on until his sent bloons are gone. Value: dead in one game:
  `score(0, 0, earliest death tick)`; else `score(mean economy of the three, fewest lives left)`.
- `children`: one change after the fixed items. Economy: the next farm at the first free farm spot, each open
  farm tier (tiers at most 4, one path at most 2), an eco item of the round's eco set at `ECO_STEP` more income
  (merged into a free eco item it follows), each at every place. Defence: each defence type at its first free spot
  and each open tier of a listed tower, each with no round, round K, round K+1. Removal of one free item (an eco
  item, or a tower's last item). Two plans with the same lists are one node.
- Beam: every new child of the beam is valued (by `WORKERS` processes); the beam is the best `WIDTH` plus the best
  of each defence timing (the round of the first defence item with one). Stop: no new child; or two layers in a row
  where no child beats its parent; a plan of `MAX_ITEMS` items gets no children. The result is the best plan valued.
- Saved: `game_data/league/ladder/<version>/own/r<K>/search/<map>_<side>.json` (`plan-search/3`: value, the three
  games (lives at each round end, round ticks, our purchases, his sends, economy terms), the empty and previous
  plans' values, fixed counts, nodes, `steps` per side, `early` (the best plan with a defence item by round 1 or 2),
  spots, wall seconds, commit / dirty / argv), reused only at the same commit and uncommitted changes; `search`
  writes each side to `decision_core/plans/<map>.json`. A mirrored map is searched on `left` only; `right` gets the
  mirrored spots (`other_side`, `equivalent_spot`; an item without a legal spot is left out).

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

- M1: a run of "does not hold" records with no send received in the last 600 ticks; M1 search: a search game with
  `past` > 0 (counted in the stream game); the games of 2f2af6a0 carry no `past` field. M2: an answer taken that is
  a new tower or Tower Boost, with no rush in the last 600 ticks. M3: a sale.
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
| `WIDTH`, `MAX_ITEMS`, `WORKERS`, `ECO_STEP`, `CHUNK`, `N_COVER` | 3, 16, 12, 10.0, 60, 4 | `search.py` (2f2af6a0) |
