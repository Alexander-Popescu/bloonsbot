# The plan, the reaction and the plan search

From the code: §1-3 (`bloonsim/decision_core/plan.py`, `react.py`, `player.py`), §7 and the farm chain (§4,
Spots) at 07e7a3c3 (`rush-cost`; file:line below are of that commit); the rest of the search (§4, §5's search
commands, §7's `search.py` rows), `tools/ladder_lib/search.py`, at 55da7db4 (`order-search`; its `search.py:`
references are of that commit); the other spot facts at d652748f (`spot-facts`); `tools/mismatch.py`
at 41bf7904. Older designs (search v1 / v2, the line search, method D): this file's git history and
`archive/search_v2/`.

## 1. The plan (`plan.py`)

- File `decision_core/plans/<map>.json`: `{"map", "left": {"economy": [step], "defence": [step]}, "right": ...}`.
  `Plan(economy, defence)` is two ordered tuples of `Step`; `Plan.all` is economy then defence (a step's index).
- `Step(kind, tower, spot, path, tier, what, income, round)`: `buy` (tower, spot), `upgrade` (tower, spot, path,
  tier), `eco` (`what` the bloon set, `income` the target). Only defence steps carry `round`. Done is read from the
  board (`done`): a tower of the type within `SPOT_PX` of the spot; its path tier count; our income at the target.
- `next` (`plan.py:339`), the one executor (live player and every fork): the first open defence step with a round
  r that is due (from round r-1's start) when the cash covers it, and while a due one is not covered, nothing; else
  the first open economy step when the cash covers it (an eco step: while the send queue takes a send), and while
  it is not covered, nothing. An eco step whose send the game does not allow yet is passed over; a tower step with
  no price (its tower does not stand, the engine refuses it) goes to `dropped`. A defence step without a round is
  never played by `next`: only a reaction answer buys it (`react.answers` group 0 lists every open defence step,
  with or without a round).
- An eco step's actions (`actions`, `:294`): the sends of `eco_set` (`:270`) its target income still needs, at
  most the queue's room, at least 1; the step's `what` is not read. `eco_set`: of the bloon sets unlocked for us
  now (plain) with income change above 0 whose dollars per +1 income is no higher than the cheapest such rate of
  the sets unlocked in round 2, the one with the most income per tick its wave holds our queue slot (income per
  send / (count x interval)); ties: the cheaper send. Kept per round of our side.
- `fit` (`:243`): each open buy step whose spot is not legal on the board (mask, a standing tower) moves to the
  nearest legal spot, its tower's later steps with it (`respot`). `claim` (`:229`): a placement plays the open buy
  step of its type at its spot, else the first open defence buy step of its type, moved to the placement's spot.
- `economy` (`:50`): cash + every tower's sale + income x the payouts left to the end of round `END_ROUND` + farm
  bananas a round x `FARM_COLLECT` x the rounds left (at least `MIN_ROUNDS_LEFT`).
- `spare(lives)` (`:83`): (lives - `HALF_LIVES`) // `BUFFER_RUSHES`, 0 at or below half. `past(lost, lives)`
  (`:93`), the hold bar: ceil(`DEFEND_MARGIN` x lost) - spare(lives), at least 0; 0 is "holds".
- `score(eco, lives, start, ticks)` (`:72`), one number per end, `start` the lives the comparison starts from:
  - dead (lives <= 0): `_DEAD` + `_LEAK_RANK` x lives + ticks, below every alive end; the fewer lives leaked past
    zero the higher, then the later death;
  - alive: eco - `_LIFE_RANK` x max(0, start - spare(start) - lives). An end that lost at most spare(start) ranks
    by the economy alone; past that line each life lost ranks below any economy, so an end past the spare ranks
    below every end within it, by its lives, then the economy. Below `HALF_LIVES` there is no term of its own: such
    an end is further past the line (start - spare(start) is at least `HALF_LIVES` when start is), so it ranks
    below every end at or above half.
  - Who passes `start`: `react.defend` the think's lives (`react.py:486`, `:491`); the search's value games our
    lives at the match's start (`search.py:433`, `:464`, `:506-507`).

## 2. The reaction (`react.py`)

- `run` (`react.py:109`) is one fork on the engine in chunks of `CHUNK_TICKS`: our plan by `next` (buy spots by
  `fit`), bananas collected; `ours` / `his` actions, `late` (ours, issued at the first chunk the cash covers them),
  a `stream` by one side (as the queue takes it) and a `counter`, `foe` (the stream's target uses his defensive
  powers on sent bloons), `need` (a kill's race), `issued` (ours on their way, at their landing tick; no plan step
  before the last lands), `money` False (no economy step), `answer` (called after each chunk), `towers` (the fork
  defends as live: a `defend` think every `THINK_TICKS`, before any economy step), `hush` (below). Returns (lives
  we lost, lives he lost, ticks, rollout, goal tick).
- How long a fork runs: `ticks` (a `defend` fork: `HOLD_TICKS`). With `sent` (every `defend` fork) it runs on past
  `ticks` while a bloon he sent is on our track, in our queue or on its way to us (`_gone`, `:248`), to
  max(`ticks`, `RUSH_TICKS`) at most (`:188`, `:227-229`); our lives are raised by `_EXTRA_LIVES` so it runs on past
  our death and the lives lost count the whole leak; the ticks returned are those to our death (`:153-154`,
  `:240-242`). With a stream it ends when the streams are out and their bloons gone (`whole`: it runs its
  `ticks`); with `need` also once he has lost `need` or we have lost our lives counting `DEFEND_MARGIN`.
- `delay(a)` (`:57`): place / upgrade / sell / power land `PANEL_DELAY_TICKS` after the decision, a send
  `DELAY_TICKS`. `owed` (`:98`): the cash our actions on their way still take; plan steps and late purchases take
  only the rest. `held` (`:82`): the think's first row is "holds".
- The economy gate, `money_step` (`:87`), the one rule for the live player and every fork: a plan economy step is
  played only on a call whose think bought nothing and found the position holding; while the last think found it
  not holding, or in the round of our last farm sale (`hush`), no economy step. Live, `hush` is set to the current
  round when a pending sale's tower is seen gone from the board (`player.py:295-296`); a fork sets it at its start
  when `ours` or `issued` carries a sale, and when a think in it answers with a sale (`react.py:160`, `:182`).
  `defend` offers no economy answer in that round and passes `hush` to its continuation forks (`:594`, `:620`).
- `answers` (`:317`), sorted at `:407`, in the order tried:
  1. from cash, no power: (0) the plan's open defence steps (with or without a round) in list order, one, then it
     and the next, as far as the cash covers them, cut at a step not playable now; (1) the next tier of each
     standing defence tower, cheapest first (a tier that only adds camo targeting is offered alone only while a camo
     bloon is on the track or in a wave to come, else with the next tier of its path); (4) a new tower of each
     defence type at each of the first `NEW_SPOTS` spots of `measured_spots` that `can_place` and overlap no open
     plan buy step's spot (`_spots`, `:289`; none: `nearest_legal` of the first measured spot with those spots kept
     clear), each its own answer, cheapest first;
  2. the powers (`powers`, `:410`): Red Hot Spikes (2) at `track_point`, then Tower Boost (3), the latter only
     while a defence tower stands;
  3. the purchases of (0), (1), (4) the cash does not cover, paid by farm sales (the farm with least in it first),
     in the same order; one that the cash and every farm sale together do not pay is `short` (only waited for).
- `defend` (`:441`), what a think does, in order:
  1. The base fork (`:518`): the position as it is, the plan's defence followed, no economy step, our pending
     actions as issued, `sent`. It holds when `past(lost, lives)` is 0: no answer (None). Every fork is a row.
  2. The group-0 answers from cash in plan order (`:536`), each forked as the base fork with it bought now; the
     first that holds is taken at once.
  3. The other answers in their order (`:546`), each forked: of each resort (`_resort`, `:434`: from cash or by
     sales; plan step / upgrade, new tower, Red Hot Spikes, Tower Boost) at most `HOLD_N` holders; once one holds,
     no power and no answer the cash does not pay is tried.
  4. Before the first power or beyond-cash answer, the waiting forks (`:552-571`): each beyond-cash purchase
     (sales and `short` alike) bought by `late` as soon as the cash covers it, nothing sold, in order, until one
     holds (the purchase a later think buys); none: the one that loses fewest. A waiting fork that ranks better
     than the best so far becomes the best (nothing bought now).
  5. The gate (`:564`, `:572-577`): powers and farm-sale answers are forked only when no cash answer and no wait
     holds and the best line without them (fewest lost of the base fork, the cash answers and the waiting forks)
     ends below `HALF_LIVES` after `DEFEND_MARGIN`; powers come first; a farm-sale answer only while every power's
     fork also ends below half (`least` takes the powers' forks), and only with `sales`. A `short` answer is not
     forked.
  6. The economy answer (`:594-600`): with no holder and outside the hush round, the plan's next economy step
     when the cash nothing on its way takes pays it, forked as bought now (group 5); it becomes the best when it
     ranks better.
  7. A power that does not hold replaces the best only when the best ends below half after the margin and the
     power's fork ends at or above half or loses fewer lives (`:603`).
  8. The pick (`:605-629`): one holder, it. Several: each forked on with the plan (`goal` the next `GOAL_N` open
     economy steps; at least to `far` = max(`HOLD_TICKS`, the rest of this round + the next round), at most `far` +
     the round after; `sent`; `hush`): alive above dead; alive by fewest lives past the bar (`past`), checkpoint
     reached, reached sooner, more checkpoint steps done, more cash; dead by fewest lost, then the longest
     survival; the earlier in the order on a tie. With no open economy step: `score` at `far`.
  9. When nothing holds: the best by rank among doing nothing (the base fork), each forked answer, the waiting
     fork and the economy answer; doing nothing or the waiting fork returns None.
  A fork end's rank (`:491`): `score`(its economy, lives - ceil(`DEFEND_MARGIN` x lost) (dead: the lives past zero
  of the whole leak), the think's lives, ticks). An answer the engine refuses in its fork is a row and is not
  weighed. An answer whose actions are all on their way is not an answer (`:535`); a pending action is not in a
  fork twice.
- `rushes(ms, sender, gd, budget)` (`:636`): the one candidate list of sends (test rush, kill, his counter): per
  bloon set, as many as the budget buys and the queue lets out in `RUSH_TICKS`, plain / camo / regrow / both, of
  the `RUSH_N` sets with most RBE and the largest of each immunity, Bloon Boost when ready. `funds` (`:671`): what
  we can add to our cash for a send: nothing sold, the farms sold, every tower sold.
- `kill` (`:756`): candidates (`_top`, `:706`) are the `rushes` rows our cash plus every tower's sale pays whose
  RBE is at least his lives x `KILL_MARGIN` (his lives less the harness offset, `_his`, `:691`), forked only when
  `_open` (`:723`) finds their inputs moved, at most `KILL_N` a think. None when over half his defence's sale value
  is in `pool.REPORTED_TOWERS` (`:799`), or when the fork of his board without our sends (once a call; `KILL_LAG` +
  `RUSH_TICKS`, his all-in `_answer` from now) fails `plan.past` for his loss and lives (`:816-820`). Funding: each
  candidate is forked at the `funds` levels from the cheapest up: our cash only, then the farms sold, then every
  tower sold (`:867`), as many of the set as the level pays; sales first, first send after `KILL_LAG`, his powers
  used. A level that does the damage is forked again with his all-in (`_answer`, `:915`: from our first send's
  landing, after each chunk, the first answer his cash and farm sales pay), Bloon Boost placed by two more forks,
  then against `_counter` (`:745`: his strongest rush his cash pays, RBE x `DEFEND_MARGIN` at least our lives);
  the first level where he loses the damage before we lose our lives (with the margin) is the kill: its sales,
  then its stream. No damage at any level: one fork with `KILL_AHEAD` x our money. Else the candidate with most
  damage is forked from the next round's start; when it kills there, that wait is returned.
- The call-off (`player.py:576-579`, `stands` `react.py:697`): at every think while a kill stream is under way,
  the sends still to make are forked on the real position with nothing bought; when he has not lost his lives x
  `KILL_MARGIN` before we have lost ours (counting `DEFEND_MARGIN`), the stream is dropped and the defence takes
  its cash. The plan steps of a tower sold for the kill are open again (done is read from the board), so `next`
  plays them when their turn and the cash come (outside the hush round).

## 3. The live player (`player.py`, `PlanPlayer.act`)

Every call (`act`, `player.py:275`), in order:

1. Bananas collected; the plan loaded at the first call of a match.
2. Results read (`enact_results`, `:345`): an accepted / ok placement, upgrade, sale or power stays pending until
   its effect is on the board (`_landed`, `:421`) or `RETRY_TICKS` after that result; a `failed` result (live: the
   effect not seen in the verification bound) leaves the list and the action is decided again at the next decision
   (`:374-375`); an action with no result stays pending. A refused placement is issued next at the legal spot
   nearest its planned spot clear of the refused one, dropped from the plan at the second refusal; a
   `REFUSED_FOR_GOOD` refusal drops the step; any other refusal is issued again, after the second at most once per
   `RETRY_TICKS`.
3. `_follow` (a tower placed off its issued spot within `MOVED_PX`: the plan follows it); `_fit` (`plan.fit`, a
   step whose placement is on its way left as it is).
4. Landed pending actions leave the list; a landed sale sets `hush` to the current round (`:295-296`).
5. A leak, deep sent bloons or the loop's `urgent` bring the next think to `URGENT_TICKS` after the last.
6. `nx` = `plan.next`. A think runs when its time has come and `nx` is not a due defence step, or when an action
   is pending (`:309`): a due defence step the cash covers is played before any think. Under `PERIOD_TICKS` since
   the last think with nothing it depends on changed (`_key`, `:328`), the last think's verdict and rows stand.
7. The think (`_think`, `:564`): a kill stream under way is checked first (the call-off, §2); the defence's cash is
   the cash less what the stream's sends still take; `defend` with the pending actions (each landing at its issue
   tick + `delay`) and `hush`; `_short` = the position does not hold. The answer's actions not equal to a pending
   one are issued (a placement through `plan.claim`: the plan step it plays follows it); one refused twice within
   `RETRY_TICKS` is held back. The answer is urgent live (`tx_cancel`: it cancels a running plan transaction)
   unless it is the plan's economy step (group 5, `:598`). The kill check runs only when the base fork held (one
   row), no kill stream runs and nothing is pending (`:601`); a kill's sales are issued, then its stream. The next
   think: the answer's longest `delay` + 6 ticks after it, else `PERIOD_TICKS`.
8. With nothing pending (`:314-315`): the think's actions, else the kill stream's next sends (as many as his queue
   takes; no plan step while the stream runs), else the plan step of `nx` (`_step`, `:440`): a placement by `_place`
   (up to `JITTER_PX` offset where it keeps the other planned spots legal); an economy step through `money_step`
   (no think this call: one runs now, and its answer is played instead when it has one).

## 4. The search (`search.py` at 55da7db4)

- The command (`main_search_one`, `search.py:888-940`): `search-one --version V --round K --map M [--side left|right]
  [--seed FILE]` (`--side` default `left`). K > 1: the prefix is this version's round K-1 result of the map side
  (its `steps[side]`; no file: exit 2); K = 1: the empty plan (`:904-910`). `Game(M, side, K, LadderParams(),
  prefix)`, `setup`, a pool of `WORKERS` spawned processes, each building and setting up the same game (`pool`,
  `:766-771`; `_init`, `:535`), `search`, then the result file written with `done` true and printed (`show_lines`).
  `--seed FILE`: another map side's result file (this round's), put on this side by `seeded` and then `after_base`
  (`:936`); the first stage values it in place of the enumeration. `--seconds N`: past N seconds from the command's
  start the stage in progress takes the results already finished (at least one; `Capped`), the best so far is
  saved with `done` false and `capped` (the stage, its plans valued), exit 0.
- `Game(map, side, K, lp, prefix)` (`:124-156`): the game data, mode and ruleset of the pool's first ladder seat
  (`arena`, `:111`), both loadouts `BOT_TOWERS` + `bot_powers_for` (his gives a rush its Bloon Boost), seed 1, map
  sides (side, the other), visibility `memory`, core `cpp_full`, `rc_transit`; his lives raised (`raise_lives`). Two
  `AtomSource` tables, `N_COVER` coverage spots, no targeting atoms: `src` ours (Spots, below), `his_spots` his
  side's. `income0`: our income at the start.
- `setup` (`:158-185`): the peer (below); `start`, the root with every power of ours set as spent. K > 1: `lead0` =
  `lead(prefix, K)` and `saver0` = `saver(prefix, K)`, the value games' common start and the saver's game, each
  played once with the prefix to round K's start; every valuation goes on from copies of them (`:173-174`). K = 1:
  both None, and the prefix (empty from `search-one`) is played to round 1's start (`:175`). Fixed: the prefix's
  items done (`plan.done`) on that round-K-start board, each list's done items in their order (`frozen`: their
  counts); `base` = them alone (the enumeration's start), `prev` = them first, then the prefix's other items in
  order (a candidate). `pref` (per defence type, the spot pass's spot) starts empty.
- The peer (`peer`, `:287-308`), played once in `setup`: in our seat from the match's start with the game's
  starting cash, no plan, the reaction on every think holding only when its fork loses no lives (`react.run`'s
  `zero`), buying from the bot's loadout; the other seat has cash 1e9 and is made after every chunk the field of
  ours (`board`, `:188`: each of our non-farm towers at his spot of the same rank in his side's spot table; `sync`,
  `:201`: a missing tower placed, else its next tier, one action a tower). In each round m of 1 to K+2 its plan is
  `eco_step` of our seat at the round's start. Kept: each round's length in ticks (`peers[m]["ticks"]`), used for
  `lead`'s round estimates, the rush's queue window and the late rush's tick; printed: per round cash, income,
  ticks, eco target, and the lives lost.
- `eco_step(r, who)` (`:214-228`), the test opponent's eco target for a round, set at the round's start: the set
  `plan.eco_set` gives for `who` (None: no step); one `eco` step to income + floor(income x payouts / the set's plain
  cost) x its income change, income now, payouts the fires of `give_cash_timer` in the round's length
  (`ledger.round_ticks`) from his income timer now (`payouts`, `:280`).
- A game (`play`, `go`, `fwd`, `:230-259`): `react.run` with our plan (`steps`), our reaction (`towers`), the
  game's `line` (dropped steps and hush, carried from call to call as live), `until_round`; to an estimated tick at
  once, then `CHUNK` ticks a call, each call ending at the first chunk in the target round. He is `rival`, from his
  own cash and income: with `eco` his plan each round's `eco_step` (computed at the round's start) and `zero`
  thinks, the eco peer; without `eco` no plan and the bot's own lives rule (`react.defend`), the saver.
- `lead(plan, upto, frm)` (`:382-398`): `plan` from the match's start, or from a copy of `frm`, to round `upto`'s
  start, he the eco peer; each round played at once to its start tick + the peer's length - `CHUNK`: (rollout, each
  round's start tick, our lives at each round's end, line). `saver(plan, upto, frm)` (`:400-412`): he with his real
  lives (`LIVES_OFFSET` taken off), no eco, against `plan`, from the match's start or a copy of `frm`, to round
  `upto`'s start. From a copy the line is `carried` (`:414-423`): the prefix line's hush; each dropped prefix step
  dropped in `plan` (its first equal step of the same list not already dropped; none: nothing).
- The value (`value`, `:425-507`), `lives0` our lives at the match's start:
  1. `lead(plan, K+2, lead0)`: the common start `base`, at round K+2's start (`:435`).
  2. `saver(plan, K+2, saver0)`: his cash, income, income timer, lives, purchases; the sample is some ticks into
     round K+2, so the payouts in those ticks are taken back (cash less income x their count, the timer moved
     back): his cash and timer at the round's true start (`:437-448`).
  3. Three games from copies of `base` (`:466`): `stream` at tick 0 of the round, `rush` at 0, `rush late` at half
     the peer's round K+2 length. In `stream` he plays the eco peer on (his plan: `eco_step` on the game's board
     at the round's start); in the two rushes his plan is empty (no eco), his thinks `zero`. A rush game is played
     to the rush tick; budget = the saver's cash + his income x the payouts from his timer in the ticks to the rush
     tick (`:475`); there the candidates (`rush`, below), each on a copy funded with the budget (added to his own
     cash) and its schedule submitted (`send`, `:336`: at its ticks into the round, one past: now).
  4. Each runs (`finish`) to the estimate of round K+3's start at once, then `CHUNK` ticks a call, until it is in
     round K+3, no bloon he sent is on our track, in our queue or on its way, and tick T is passed. T (`Game.T`,
     set once in `setup`, the same for every plan and variant at round K): the tick round K+2 ends at by the rounds
     table, `plan.table_start(K+3)` (round 1 at tick 0) plus the match tick round 1 starts at (`t1`, read in the
     peer's game; printed by `setup` as `T ...`). A game whose bloons are gone before T is played on to T (nothing
     new is sent at us after the rush; our plan and reaction keep playing). A (rush tick, schedule) is played once
     in a value (`done`).
  5. A game's economy: `plan.economy` (`eco`: cash + the towers' sale + bananas on the ground + income x the
     payouts to the horizon + farm output) plus the credit (`credit`) for the plan's first open economy item, both
     read at T: no call crosses T, and the position at T is a copy of the game at its last chunk at or before T
     stepped on to T with no action (`finish`). A game whose rush is not over by T runs on for its lives; its
     economy is the reading at T. A rush game whose rush tick is after T is read at its rush tick. Its end (`end`): `lost`, lives left (`scored`) and `dead` (over or no lives) of
     the game's end, `tick`, `eco` (0 dead), the terms of the position at T, each side's purchases, his sends.
  6. Of a rush game's candidates the one whose game ranks lower counts (`:463-464`, `:496`): dead, `score(0, 0,
     lives0, tick)`; alive, `score(eco, lives left, lives0)`; the game keeps every candidate and the counted tag.
  7. The value (`:505-507`): dead in any game, `score(0, 0, lives0, the earliest death tick)`; else `score(the
     mean economy of the three, the fewest lives left of the three, lives0)`: ranked by the worst game's lives level
     (`plan.score`: past `spare(lives0)` each life lost below any economy), then by the mean economy.
- The rush (`rush`, `:344-380`), per rush game on its own board at the rush tick: per row of `react.rushes(board,
  him, budget)` (one set a row, plain / camo / regrow / both, of the `RUSH_N` sets with most RBE and the largest of
  each immunity) budget // its cost sends of the row's set, then the row's Bloon Boost; scheduled by `queue`
  (`:318-334`: on a copy, his cash raised, each action submitted every tick from its time until the engine takes
  it, to the peer's round K+2 length into the round); forked on the towers standing then alone (`react.run`, `by`
  him, `whole`, the round length + `RUSH_TICKS` ticks, no plan, no reaction). Candidate A: the row taking most
  lives there (ties: most sends taken); candidate B: the row whose taken sends cost most (ties: most RBE taken),
  only when it is not A's row. No row: one candidate with no send.
- The candidates (`candidates`, `:590-623`): from `base`, every sequence of `N_MOVES` moves of F (the next farm at
  its first free spot, `free`, `:571`), T (the next path-0 tier of the first farm of the list whose path 0 is under
  4 and whose lower path is at most 2 after it), E (`eco_item`, `:582-587`: an eco item at the list's end of
  `ECO_STEPS[0]` more income than the highest eco target before it, else `income0`; merged into a free eco item
  right before it: the summed target); a sequence with an impossible move is left out. Each with every defence
  opening: none, or one tower of each non-farm type at its first free spot with round K+1 or K+2. Equal plans are
  one.
- `seeded` (`:784-801`): another side's plan (its file's `steps[side]`) on this side: the n-th tower of a type (in
  its order, economy then defence) at index n of this side's spot table of the type (a farm: the farm chain), its
  upgrades with it; a tower past the table dropped with its upgrades (printed); eco items copied. `after_base`
  (`:804-825`): the seed after `base`: the seed's n-th tower of a type is the base's n-th of that type when the
  base has one; then each seed item in its order but one the base holds (a buy or upgrade equal in kind, tower,
  spot, path and tier; an eco item of no more income than the base's highest).
- `children(plan)` (`:626-677`), every change after the fixed items of each list:
  - one free item removed (`cut`): an eco item, or a tower's last item in its list;
  - economy, inserted at every place after the fixed items (a tier: after its tower's items, `into`): the next
    farm at its first free spot; each open tier of each tower of the economy list (no round; a path's next tier
    when after it the higher path is at most 4 and the lower at most 2); an eco item at every place after the
    fixed items at each of `ECO_STEPS` more income (`eco_item`);
  - defence, inserted the same way: each non-farm type at its first free spot, and each open tier of each tower of
    the defence list, each without a round, with round K+1 and with round K+2;
  - an economy child with an eco item whose target is at or below the highest eco target before it in its list
    (the fixed items counted) is dropped at creation (`live`, `:672-675`).
- The stages (`search`, `:695-763`):
  1. Valued: the candidates (with `--seed`: the seed alone) and `prev` (`:731-732`).
  2. The spot pass on the best (`spot_pass`, `:711-722`): each free defence buy item in turn, by its place in the
     list, valued at each of the first `N_SPOTS` of `spots` (`:563`: the type's `pref` first, then the spot
     table's order, none overlapping another tower of the plan); the best of its spot and these kept and that spot
     made the type's `pref`. Farms are not in the pass. The plan it returns is not used at this stage; its plans
     are among the valued.
  3. The best `N_TOP` of stage 1 valued again with each free defence tower at its type's `pref` where no other
     tower overlaps (`relocate`, `:724-729`); the best of all valued saved, `done` false (`:743`).
  4. The first beam (`:744`): the best `WIDTH` of all valued plans + the best of each defence opening (the
     (tower, round) of every free defence item) not among them.
  5. A layer (`:745-759`): the children of the beam's plans with fewer than `MAX_ITEMS` items, not yet valued,
     valued by the pool; none: stop. A child that appends an economy item to a beam plan whose three games all
     ended with an economy item not done (the game's `open`: per list the items not done at its end) is not
     valued: it gets that plan's value, printed `behind:`, and is in no beam. Then the best of all valued saved, `done` false. Stop when the layer's best
     beats the best valued before the layer by less than `MIN_GAIN`. Else the next beam: the layer's best `WIDTH`
     + the layer's best of each defence timing (the round of the first free defence item with a round; none) not
     among them.
  6. The spot pass on the best of all valued (`:760-761`).
  7. The last stage (`nudges`): the best `N_NOISE` (5) valued plans of the run (not the skipped children), each
     also valued with its first free defence tower (none: its first free farm) moved by each of `NUDGES` (+2 and
     -2 px in x and in y), its upgrades with it; the result is the plan with the best mean of `plan.score` over its
     own value and its variants', saved with `done` true by `search-one`, with `noise` (per plan: words, own value,
     variants, mean, range).
- The result file (`save`, `:915-934`): `game_data/league/ladder/<version>/own/r<K>/search/<map>_<side>.json`:
  `schema` (`plan-search/3`), `map`, `side`, `k`, `towers`, `val`, `games` (the three games' ends), `prev` (`prev`'s
  value; null when not valued), `done`, `capped` (null, or the stage the time cap stopped), `fixed` (the fixed counts), `nodes` (plans valued), `width`, `steps` (per side), `early` (the best
  valued plan with a defence item with round 1 or 2: value, words, games), `spots` (`spot_table()`), `notes`,
  `wall_s`, and `code()` (`:863`): `commit`, `dirty`, `argv`, `date`, `worktree`.
- A mirrored map (`mirrored`, `:103`: a stored side transform) is searched on `left` only (`:965-966`); `save`
  writes each other side by `other_side` (`:828-851`): each buy item's spot mirrored (`mirror`, `:91`) and moved to
  `placement.equivalent_spot` on that side's empty board, its tower's later items with it; no mirror or no legal
  spot: the tower's items left out; the moves printed (`show_moves`). `plan-repair` writes the other side again
  from the stored `left` plan (`:1046-1061`).

### Spots (`tools/ladder_lib/atoms.py`, `bloonsim/maps_ai/placement.py`, `bloonsim/maps_ai/spot_strength.json`)

- The spot table (`AtomSource.build`, once per `Game` on the root board; `spot_table()` is saved with the search
  result). Per placeable loadout tower, candidates kept when `can_place` on the root and 4 px from every kept one:
  - Apprentice, Chipper: `placement.pro_spots` without the recording-derived ones, then the planner's coverage
    spots (`_coverage`: grid points every `COVER_GRID_PX` by descending `SpotPlanner.score("coverage")`, mask-valid,
    free, `COVER_SEP_PX` apart), at most `N_COVER` of them (`search.py` sets `N_COVER`, overriding
    `LadderParams.N_COVER`). The list is then ordered as `placement.measured_spots` (`_by_strength`); a spot the
    measured list does not hold goes after, in table order.
  - Banana Farm: the farm chain only (`_farm_chain`, `atoms.py:163`): the planner's "farm" spot
    (`SpotPlanner.choose`, anchored on the last chain spot), free of the root board, of the chain's held spots and
    of the first spots of `measured_spots` a keep-clear level names, until `FARM_SPOTS` (8) farms fit without
    overlap or none is free (a note names the level and why it stopped). The levels (`FARM_KEEP_CLEAR`):
    Apprentice 3 + Chipper 2, then 2 + 1, then 1 + 1, then none; the chain is rebuilt at the next level while it
    holds fewer than `FARM_MIN` (3) farms, and a side that holds fewer at the last level keeps what fits. At
    07e7a3c3: every side ends on the first level but snowy_castle left (level 1: 20,20 116,148 220,292) and
    mountain_pass left and right (2 farms at every level, ending on the last); `tools/spot_facts.py farms` prints
    farms, level and spots per side. No recorded or pro-book spot.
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

- `search-one --version V --round K --map M [--side] [--seed FILE]`: one map side (§4; K > 1 needs this version's
  round K-1 result). `search --version V --round K [--maps] [--procs N] [--rerun]` (`search.py:943-988`):
  `search-one` per map side (a mirrored map: `left` only; default maps the "search" list of
  `maps_ai/arena_maps.json`), `--procs` (default 1) child processes, 7200 s each; a result on disk made at the same
  commit and uncommitted changes is reused unless `--rerun` (`made_here`, `:875`); then each result's `steps` per
  side to `decision_core/plans/<map>.json`. `search-show [--map]` prints results; `plan-repair --maps` (§4).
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
| `_LIFE_RANK`, `_DEAD`, `_LEAK_RANK` (the levels of `score`) | 1e9, -1e15, 1e5 | `plan.py` |
| `HOLD_TICKS`, `THINK_TICKS`, `CHUNK_TICKS`, `HOLD_N`, `GOAL_N` | 1200, 60, 30, 3, 3 | `react.py` |
| `RUSH_TICKS`, `RUSH_N`, `DELAY_TICKS`, `PANEL_DELAY_TICKS`, `KILL_MARGIN`, `KILL_AHEAD`, `KILL_N`, `KILL_LAG` | 3600, 3, 9, 50, 1.25, 2.0, 3, 450 | `react.py` |
| `NEW_SPOTS`, `_EXTRA_LIVES` | 3, 1,000,000 | `react.py` |
| `PERIOD_TICKS`, `URGENT_TICKS`, `RETRY_TICKS`, `JITTER_PX`, `MOVED_PX` | 60 (`THINK_TICKS`), 15 (`DELAY_TICKS` + 6), 240, 7.0 px, 12.0 px | `player.py` |
| `SCHEMA` | `plan-search/3` | `search.py:70` |
| `WIDTH`, `MAX_ITEMS`, `WORKERS` | 3, 16, 12 | `search.py:72` |
| `ECO_STEPS`, `N_MOVES`, `N_SPOTS`, `N_TOP` | (10.0, 30.0, 60.0), 4, 5, 10 | `search.py:75` |
| `MIN_GAIN` (`plan.score` units) | 100.0 | `search.py:77` |
| `N_NOISE`, `NUDGES` | 5, (+2, 0) (-2, 0) (0, +2) (0, -2) px | `search.py:79` |
| `CHUNK` (ticks a game call) | 60 | `search.py:79` |
| `N_COVER` (overrides `LadderParams.N_COVER`) | 12 | `search.py:81`, `:151` |
| a `search-one` child's time limit | 7200 s | `search.py:976` |
| `FARM_SPOTS`, `FARM_MIN` | 8, 3 | `tools/ladder_lib/atoms.py` |
| `FARM_KEEP_CLEAR` (levels) | Apprentice 3 + Chipper 2; 2 + 1; 1 + 1; none | `tools/ladder_lib/atoms.py` |
| `COVER_SEP_PX`, `COVER_GRID_PX` | 24.0 px, 8.0 px | `tools/ladder_lib/params.py` |
| `STRENGTH` | Apprentice A0/0, Chipper C0/0 | `bloonsim/maps_ai/placement.py` |
