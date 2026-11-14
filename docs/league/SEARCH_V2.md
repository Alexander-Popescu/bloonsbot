# Search v2: the per-round search as an event-driven, bounded search (design and briefs S1..S9)

Status: design, 2026-11-13. Not built. Replaces the time-sliced beam of brief L4 (`tools/ladder_lib/search.py`,
`ROUND_LADDER.md` §2.3) as the reference search of `PLAN_2026-11-12_LEAGUE.md` §5.A.3, and gives L6 / L7 their
search core. Marks: [M] measured or read in a file, [E] estimate, [A] assumption (each has a test in §11).

The bar it serves (the owner): at the end of round k, judged after the bot has played round k+1, the bot is in a
better winning position than every ZOMG recording of a pro in the same seat receiving the same sends, unless the
recording shows a longer play that explains the difference. Lives may be traded for economy. Any loadout. Small
placement offsets are ignored.

---

## 1. What was read (facts the design stands on)

1. **v1 is a 60-tick beam** (`search.py:358-462`). Every slice, every node, every affordable atom and every
   combination of up to 3 purchases; free moves (targeting, ability, power) are atoms too. Merge key: board with
   targeting, queues, cash to $5, income, lives. Beam 2,000.
2. **v1 on DUDOLCK/0~s round 1** [M] (`.../enact-fix-f76536a-44136fa3/own/r1/search/_proc/DUDOLCK_0_s_r1.log` and
   the `.json`): 1,578,037 children, 96.2 million ticks stepped, 507 s, 0.199 ms a child; beam full from slice
   420; 1,147,814 beam cuts; 383,957 merges; 39,678 dominance prunes; `exhaustive: false`. Its "best at start
   lives" line is three Glue Gunners plus 20 targeting flips First / Last, one per slice: the free moves are what
   filled the beam. Time split: children 314 s, observe 103 s, atoms 6 s.
3. **The stored DUAATBU/0~s file is a beam-30 run** [M] (its log: `live 30` every slice, 17,792 children, 37 s).
   It is not a full v1 baseline. S1's check re-runs v1 at the default beam on that seat first (one command).
4. **Cash in round 1** [M]: start $650, income $250 every 360 ticks (`match/economy.py:175-188`,
   `gd.rules.give_cash_timer`; `takeover.payout_ticks`), round 1 starts at tick 360 (`rounds.py:5-6`), T(2) = 1720
   on both seats. A line that buys nothing ends with $1,650 (the forced pro line of both files). So the cash of
   round 1 is a step function with four steps: 650, 900 (tick 360), 1,150 (720), 1,400 (1,080), 1,650 (1,440),
   plus bananas when a farm stands. Cash has **no other source** (`add_cash` callers: income, collectables, sells,
   bank, power bonus) and **no interest**: idle cash earns nothing.
5. **Prices on DUDOLCK** [M] (from the stored lines): Glue Gunner $325, its first tiers $150 and $120, Banana Farm
   $1,000, farm 1-0 $500, Heli Pilot $1,200. Sell value 0.8 of spend.
6. **A fork** is `Rollout.clone()` (a C++ copy, `fast/rollout.py:306`), `submit(player, action, at_tick)`,
   `step(n, stop=StopWhen(...))` (`:376`; stops on lives, round reached, queue empty), `observe()` (native, about
   65 µs [M: 103 s / 1.58 M]), `state_hash()` (native, about 30 µs, equal across clones, `:650`). Stepping costs
   about 3.3 µs a tick in round 1 [M: 0.199 ms per 60 ticks]. A step of 360 ticks costs the same as six 60-tick
   children; the cost of a search is ticks stepped, not nodes.
7. **Round end** (`rounds.py:16-27`): a field completes when every natural wave has spawned and no natural bloon
   is alive; **sent bloons never hold a round open**; `start(r+1) = min(host done + 4.5 s, guest message + 4.0 s,
   host done + 2.0 s if the guest was done, fail-safe)`. So our own eco sends never move the round clock, and a
   stronger defence can only end the round sooner.
8. **Spots** (`atoms.py:84-160`, `maps_ai/placement.py`): `SpotPlanner` holds the route samples
   (`sp.samples`, every `ROUTE_SAMPLE_STEP_PX`), the candidate grid (`sp.cand`), `valid(t)`, `is_free`,
   `score("coverage", range, None, t)`, `pattern_coverage` for aircraft. v1 takes the pro book spots, the pro in
   the seat's spots and the top 8 coverage spots 24 px apart: 8 Glue spots and 8 Heli spots on DUDOLCK, all 8 of a
   type on one stretch of track.
9. **The measure** on main is H1-H3 with the frozen hold (`table.judge_fixture`, `search.score_line`). The
   whole-position verdict of PLAN §5.A.2 (`W = FW + LIFE_PRICE x lives`, read at T(k+2) after the bot plays k+1) is
   in build in `wt/ladder`, not on main. v2 searches on (lives, FW near, FW end) and never needs a life price to
   prune (§6); W is printed afterwards for any price.

---

## 2. The design in one page

1. A **line** is a set of purchases, each with the tick it landed. The search generates every such set once.
2. **Decisions happen only at decision points** (§3): the first tick a node's offer set gains a purchase it has
   not yet been offered (a cash crossing, or a new tier after a purchase landed), round starts, and the tick the
   field is clear (sells). Between them the node waits in one step.
3. **Earlier is never worse** [A-M1]: a purchase that was affordable and declined is put to **sleep** and is not
   offered again until buying it back then would have blocked something bought since (§3.3). This removes every
   "same purchase, later tick" duplicate, which is what the 60-tick grid multiplied.
4. **Same-tick purchases are a set**, submitted in one canonical order (§4). Order-equivalent sequences cannot be
   generated twice; a transposition table on the engine's own state hash, and on a canonical key behind a switch,
   catches what is left.
5. **Spots** are reduced to coverage-distinct classes per tower type and map side, pros' spots first (§5).
6. **Free moves are policy, not branches** (§7): targeting fixed at placement, abilities by rule, bananas always
   collected, powers off; each has a switch that turns it into a branch for a seat that hinges on it.
7. **Bound** (§6): an admissible upper bound on end-of-window forward wealth (all cash at the best achievable
   return, no further leaks, plus the cheapest defence that still has to be bought, from the defence frontier of
   §8). Depth-first branch-and-bound against the Pareto set of finished lines on (lives, FW near, FW end), seeded
   with the bot's line, the pro's line and a greedy line. No life price is needed to prune.
8. **Defence frontier first** (§8): the cheapest purchase set that leaks at most L in rounds k and k+1 at ideal
   timing, by a monotone search. It is a bound and an ordering for the joint search, and it is the whole of a
   defence drill. It is not the answer by itself (§8.3).
9. **Window**: rounds k and k+1 searched exactly, result read at T(k+2); round k+2 by bound; a recording whose
   deficit at T(k+2) is repaid by T(k+3) / T(k+4) is flagged as a longer play from its own reference run (§9).
10. **Loadout**: the same search per candidate loadout, each on its own chain of best lines (§10).
11. **Output** (§12): best line, frontier, the bot's and each recording's line on the same measure, and a proof
    status: `proved` (on the modelled move set, assumptions listed with their check counts) or `bound_gap = X`.
12. Estimated cost (§13): round 1 about 10^4 to 2x10^5 nodes, under 5 minutes, proved; round 3 about 10^5 to 10^6,
    5 to 45 minutes, proved on some seats; round 5 not provable in general, a gap is reported.

---

## 3. Decision points (owner's item 1)

### 3.1 Why every 60 ticks is wrong

A purchase can change the outcome only through (a) the bloons it pops from the tick it lands, (b) the cash it
takes from other purchases, (c) the income or bananas it starts. Cash only moves at payouts, banana pickups, sells
and purchases (fact 1.4). So between two cash movements a node that waits has exactly the options it had at the
start of the interval, and under A-M1 taking one of them later is never better than taking it at the start.

### 3.2 The rule

For a node at tick t with offer history `seen` (item keys it has been offered) and sleep set `asleep`:

    offer(t')  = { items affordable at t' on the node's board } minus asleep
    D(node)    = the first tick t' > t where one of:
                 (c) offer(t') contains a key not in seen            (cash crossing, or a new tier / new tower's
                                                                     upgrades after a purchase landed)
                 (r) a round starts on the fork (round j+1, j+2)     (StopWhen(round_reached))
                 (s) SELLS is on and the field has just become clear of bloons after not being clear
                 (w) WAVE_POINTS is on and t' is a wave tick (§3.4)
                 (e) the window ends (T(j+1) in S1, T(j+2) from S6), or the bot is dead

"Wait" is the empty purchase set followed by a step to D(node). There is no other wait.

How it is found without stepping tick by tick: the node is stepped in chunks. Chunk length = the ticks to the
next income payout (`obs.next_income_in`), capped at `POLL_TICKS` (30) when the node has a farm, an eco stream on,
a collectable on the field, or SELLS / WAVE_POINTS need the field; after each chunk the node is observed, bananas
are collected (§7), and (c)-(e) are tested. Consequence [A-Q1]: a decision lands at most `POLL_TICKS - 1` ticks
after the cash crossing that allowed it when a farm stands, and exactly on the payout tick otherwise.

After a purchase lands (`LAND_TICKS` = 2 ticks later) rule (c) fires at once when the purchase created new keys
(the upgrades of a tower just placed, the next tier of a tier just bought), so "tower and its first tier at the
same payout" is two nodes 2 ticks apart, not a 60-tick wait.

### 3.3 Sleep (the timing duplicates)

At a decision point with cash c the node picks a set C (possibly empty) with leftover `c' = c - cost(C)`:

- every offered item x not in C with `price(x) <= c'` goes to sleep with `sleep[x] = price(x)`: it could have
  been bought now as well, so buying it later is dominated (A-M1);
- an offered item with `price(x) > c'` stays awake (C crowded it out); it is offered again when affordable;
- at every later purchase event of the line with leftover `c''`: every sleeping x with `sleep[x] > c''` wakes
  (had x been bought when declined, this purchase would not have been affordable at this tick: the late x is a
  real alternative, not a dominated one);
- a sleeping item whose key disappears (spot blocked, tower sold) is dropped; a sell wakes everything.

Why it is exact under A-M1: take a line where x is bought at t2 after being declined at t1 < t2 and every leftover
in between was at least price(x). The line with x at t1 and everything else unchanged has cash never below zero,
the same other purchases at the same ticks, and x standing longer. Under A-M1 it is at least as good on lives,
income, bananas and cash. So the late line can be cut.

This is the sleep-set idea of partial-order reduction applied to cash: it is the main reduction of v2.

### 3.4 Wave ticks (off by default)

Under A-M1 a purchase is never usefully delayed to "just before the wave", so wave ticks are not decision points
for purchases. They matter for three things, each behind a switch:

- **sells** (`SELLS`, from `SELL_FROM_ROUND`): a tower is sold when the field is clear (rule (s)) or to fund a
  purchase at a decision point (a sell is an item of negative cost in the offer set; it is never put to sleep);
- **powers and abilities** when branched (§7): offered only at wave ticks;
- **the test of A-M1** (`WAVE_POINTS` on): wave ticks become decision points and sleep is disabled; the result
  must equal the default run (§11).

Wave ticks of a node = the round start, the tick each logged opponent send is due on our field, and `LEAK_LEAD`
(120) ticks before the first leak of the node's own wait line (found by stepping a clone to the first
`lives` change with `StopWhen(lives_below=...)`; one extra clone per node, only with the switch on).

---

## 4. Canonical sets and transposition (owner's item 2)

1. **Items.** One purchasable thing: `place:<type>@<spot id>`, `up:<type>@<spot id>-><p1><p2>`,
   `sell:<type>@<spot id>`, `eco:<mode>` (§4.4), `power:<name>` (when branched). Keys name a tower by its **spot**,
   never by its engine id, so the same board reached in another order has the same keys. Canonical index = (kind
   order place, up, eco, sell, power; then key).
2. **A decision is a subset** of the offer set, total cost within cash, compatible (no two places overlapping, one
   action per tower, one eco mode). All of a subset's actions are submitted at the decision tick in canonical
   index order. Subsets are enumerated in canonical order; none is enumerated twice. `MAX_SET` (4) caps the size;
   a cap hit is counted (`set_cut`) and breaks the proof status.
3. **Transposition table**, two levels:
   - exact: `Rollout.state_hash()` at a decision point. Equal hash = the same engine state: the later arrival is
     dropped (`merged_exact`). No assumption.
   - canonical (`TT_CANONICAL`, default on): key = (tick, board as sorted (type, p1, p2, spot id, targeting),
     cash in cents, income, lives, powers left, both send queues and in-flight sends, the bloon field hash, the
     collectables count, eco mode, the sleep set). Bloon field hash = hash of the sorted
     `(type_name, camo, regrow, route, round(distance, 1), health)` of `obs.my_board.bloons`. Catches the same
     position reached with different tower ids. [A-TT]: tower-internal state (cooldown phase, id order) is not in
     the key; tested by `TT_CHECK` (§11). With the switch off only exact merges happen.
   The sleep set is part of the key because two equal positions with different sleep sets have different futures
   in the search (not in the game); on a hit, the arrival whose sleep set is a subset of the stored one replaces
   it, otherwise both are kept.
4. **Eco sends are a stream, not items.** A send is repeatable and tiny, so as items it would add a chain of
   nodes per dollar. The value of one send is `income_change x (payouts left to the horizon) - cost`: it falls
   with time and does not depend on how many were sent, so for a given stretch of time the best count is all or
   none, except where cash is being kept for a purchase. So a node has an **eco mode**, changed only at decision
   points: `off`, or `(bloonset, protect)`: while on, the policy submits the send whenever the queue has room
   (`SEND_QUEUE_LIMIT`) and `cash - cost >= reserve`, checked every `POLL_TICKS`; `protect` is `none` (reserve 0)
   or one awake unaffordable item y, in which case a send is made only if `cash - cost + income x (payouts before
   y's crossing tick, fixed when the mode is set) >= price(y)` (y is not delayed). Bloonsets offered: the unlocked
   sends with income change above 0 that are not dominated on (income change / cost, income change per second of
   queue time); at most `ECO_SETS` (2). Protect options: none and the `ECO_PROTECT` (2) cheapest awake
   unaffordable items. So at most 1 + 2 x 3 = 7 modes. Sleep applies: `off -> on` declined at a decision point
   sleeps with price = one send's cost. [A-E1]: stream granularity (no "exactly n sends" line); `ECO_COUNTS` on
   adds the items `send x1`, `send x2`, `send x4` for a seat that hinges on it.

---

## 5. Spots (owner's item 3)

Computed once per (map, map side, tower type), stored in `game_data/league/ladder/_spots/<map>_<side>.json`,
from the route alone.

1. **Candidates**: the pro book spots of the type (`placement.pro_spots`), ordered by how many ZOMG winner seats
   on that map used them (pros first); then the planner grid points (`sp.cand` with `sp.valid(type)`), by
   descending `sp.score("coverage", range, None, type)`.
2. **Coverage signature** of a spot: the boolean vector over the route samples (`sp.samples`) within the tower's
   base range of the spot; for an aircraft the samples reached by its best pattern (`sp.pattern_coverage` /
   `best_path`). Two extra numbers: covered length, and the mean route fraction of the covered samples (early or
   late on the track).
3. **Classes**: walk the candidates in order; a candidate joins the first kept spot whose signature has Jaccard
   similarity at least `SPOT_JACCARD` (0.80) with its own; otherwise it is kept as a new class if its covered
   length is at least `SPOT_MIN_COVER` (0.5) of the best spot's. A class is represented by its first member, so a
   pro spot represents its class whenever a pro used one.
4. **Kept per type**: the classes in order, at most `N_SPOTS` (4): so normally the pros' two most used spots and
   the two best coverage classes they did not use. The pro in the seat's own recorded spots of the type are added
   per search (as today) when they fall in no kept class.
5. **Types where the spot does not matter**: eco towers (one spot: `farm_spot`; a second one only so a second
   farm fits), towers with global reach (range at least the field diagonal: one spot), Heli Pilot in pursuit
   (one spot, the first candidate). Listed in `SPOT_SINGLE_TYPES`, a parameter.
6. **A second tower of the same type**: the spot set is a set; `{s1, s2}` and `{s2, s1}` are one board (the board
   key is sorted, the item keys carry the spot id).
7. Free spots per node: a kept spot whose footprint overlaps a standing tower is not offered (as today); when a
   class's representative is blocked, the next free member of the class takes its place (the class list is kept
   in the file).

[A-SP]: a spot of the same class gives the same result within the measure's tolerance; a spot outside the kept
classes is never the best. Test in §11 (the class members and v1's 8 spots as extra candidates on sample seats).

Node effect on DUDOLCK: Glue 8 -> at most 4, Heli 8 -> 1, Farm 5 -> 1 (2 when a second farm is affordable).

---

## 6. Dominance and the bound (owner's item 4)

### 6.1 The objective, without a life price

A finished line has the vector `v = (lives, FW_near, FW_end)` at the end of the window (clock-corrected to P's
boundary tick, `CLOCK_ADJUST`, as `table.py` does). The search keeps the **Pareto set F** of finished lines on v.
Every question of the verdict is answered from F for any life price: `max over F of FW_h + price x lives`.

### 6.2 Dominance between nodes

- **D0, exact**: equal state hash (§4.3).
- **D1, same board at the same decision tick with the same bloon field hash, queues, powers, eco mode**: keep
  the nodes not dominated on (lives, cash, income); the sleep set of the kept node is intersected with the
  dropped one's. Exact up to A-TT. (v1 applied this without the bloon field; that was unsound mid-round.)
- **D2, superset** (`DOM_SUPERSET`, default on): node A dominates node B at the same decision tick when every
  purchase of B is in A with a landing tick no later, A's eco income is no less, and A has no less cash, lives
  and powers. Under [A-D2] (more defence, earlier, never leaks more; A-M1's sibling) A's future is at least B's.
  It fires when an economy purchase has paid for itself inside the window or when two lines differ only by a
  purchase that cost nothing net; it is cheap (a subset test on two sorted lists) and is counted separately
  (`pruned_superset`). Checked by `DOM_CHECK` (§11).

### 6.3 The upper bound of a node

For a node at tick t with lives L, cash c, income i, standing board B, and for each horizon h:

    UB_lives = L                                     (no further leak)
    UB_FW_h  = relax(c, i, farms of B, t, T_end, h) + sell(B)

`T_end` = P's T(j+2) (the clock the measure corrects to). `relax` is the best the cash can do with no defence
need, no queue limit, fractional purchases and no leak: a loop over the remaining payouts of the window; at each
cash movement all cash on hand is put, fractionally, into the eco item with the best value per dollar at that
tick if that value exceeds 1, else kept:

    value per dollar of a send at tick u  = income_change x (payouts in (u, T_end] + payouts(h)) / cost
    value per dollar of a farm tier at u  = (0.8 x cost + bananas it pays in (u, T_end] + farm_rate gain x
                                             rounds(h) x FARM_COLLECT) / cost

(`payouts(h)`, `rounds(h)` from `table.Context.near` / `.end`; the banana schedule of a tier from
`economy.ledger.farm_rate` spread evenly over the round.) Defence spend only lowers FW (0.8 back), so the bound
buys none. Admissible because every real line is a feasible point of the relaxation with leaks added.

**Tightening with the defence frontier (§8).** Let `Dmin(l)` = the cheapest defence spend (from the root board,
at ideal timing) with which the whole window leaks at most l, s = the node's defence spend so far, and L0 = the
lives at the root. A completion of the node that ends the window with `L0 - l` lives has a defence set whose
cost is at least `Dmin(l)` (its real timing is no better than the ideal one), so it still spends at least
`max(0, Dmin(l) - s)` on defence, of which 0.2 is lost to FW. So the bound is a small set of triples, one per
step l of the staircase with `L0 - l <= L` (lives cannot come back):

    UB(node) = { (L0 - l, UB_FW_near(c - 0.2 x max(0, Dmin(l) - s)), UB_FW_end(same)) }

A node is cut when **every** triple is dominated by some member of F (lives >= and FW_near >= and FW_end >=;
different triples may be dominated by different members). Admissible under A-M1 / A-D2 (the frontier is at
ideal timing, so it under-states cost).

### 6.4 The search order

Depth-first, so memory is one path and incumbents appear early. Children of a node in this order: the forced
lines' next step when the node is on one; then subsets by descending `UB_FW_near`; the empty set last. F is
seeded before the search with: the bot's logged line, the pro in the seat's line, the greedy-defence line
(cheapest frontier set for leak 0 bought as soon as affordable, then eco on), and the greedy line with no
defence. The forced lines are also walked as ordinary nodes (their prefixes are expanded), as in v1.

### 6.5 What can be proved

- `proved`: the search ended with no cap hit (`set_cut`, wall cap, `MAX_NODES`). Then, on the modelled move set
  and under the listed assumptions, F is the exact Pareto set: for any life price the best line is in F, and "no
  line beats X" is true exactly when X is not dominated-or-beaten by F at that price.
- `bound_gap`: a cap was hit. Open nodes are kept with their bounds; reported `gap_h = max over open nodes of
  UB_FW_h - best finished FW_h at no fewer lives`. "No line beats X" is then proved only if every open node's
  bound is below X; otherwise the answer is "not beaten by anything found; gap X".
- Against P: `proves_P_unbeatable` = the root's bound itself is below P's vector (then the difference is the
  loadout, the model, or a longer play: §9, §10).

---

## 7. Free moves as policy (owner's item 5)

| move | policy inside a node | approximation | switch to branch |
|---|---|---|---|
| targeting | set once, at placement, to `TARGET_DEFAULT[type]` (default First; a per-type table in the parameters); never changed after | A-F1: a later change or another mode is not better | `TARGET_BRANCH = (types)`: the place item of those types is offered once per mode of `TARGET_SET` (First, Last, Strong, Close); still never changed after placement |
| tower abilities | fired the first poll at which the ability is ready and a bloon of the tower's field is in its range (`ABILITY_RULE = "in_range"`) | A-F2 | `ABILITY_BRANCH`: `ability:<tower>` is an item of cost 0 offered at wave ticks only |
| bananas | every pickup collected at every poll (`CollectAt`, as v1) | none known: an uncollected banana only expires | none |
| powers | never used | A-F3: a use is a real cost (a limited stock), reported as a frontier dimension when used | `POWER_BRANCH`: each defensive power with a use left is an item of cost 0 offered at wave ticks (round start, `LEAK_LEAD` before the first leak); `powers_used` becomes a fourth dimension of F |
| sells | off before `SELL_FROM_ROUND`; after: sell items at decision points and at field-clear | A-F4: no sale before that round is useful | `SELL_FROM_ROUND = 1` |
| eco count | stream modes (§4.4) | A-E1 | `ECO_COUNTS` |

Every result file lists the policies in force and the switches that were on. A seat is re-run with a switch when
the bot's or a recording's line uses the move and beats F (the forced lines are replayed with their own free
moves, so the comparison shows it: `forced_beats_F: [names]`).

Round 1 note: ROUND1_READING D-H1 (58 seats lost lives with a free power in hand) is exactly a POWER_BRANCH
case. The round-1 runs are made twice, powers off and on; the second gives the fourth dimension.

---

## 8. Defence sufficiency as a sub-problem (owner's item 6)

### 8.1 The problem

`Dmin(l)`: the least cash for which some purchase set S of defence items (places at kept spots, upgrades;
towers of the loadout that are not eco) leaks at most l lives over the window (rounds k and k+1, the opponent's
logged sends replayed), **when all of S is bought at the root tick** with the cash granted (the "ideal timing"
run: the root clone's cash is raised by cost(S), the device of `fork/vulnfinder._granted`).

### 8.2 The monotone search

[A-D2]: `leak(S)` is monotone: S subset of S' implies leak(S') <= leak(S).

Best-first over sets by cost, from the empty set, successor = add one item (canonical index above the set's
largest, so each set is generated once; an upgrade needs its tower in the set):

- run `leak(S)` (one fork of the window; about 3,000 ticks in round 1, about 10 ms);
- if `leak(S) = 0`: S is a zero-leak set; no superset of S is generated (it costs more and cannot leak less);
- if `leak(S) >= leak(parent) - 0` for the added item x on this parent, x is recorded as "no effect here"
  (statistics only; not pruned: an item can matter in combination);
- stop a branch when cost(S) exceeds `B_max` = every dollar the window can bring (root cash + income x payouts
  of the window + the relax bound's eco gain).

Output: the staircase `[(cost, leak, S)]` of sets not dominated on (cost, leak), and per leak level the list of
all sets within `FRONTIER_SLACK` (1.25) of the cheapest. `MONO_CHECK` (5 %) of the pruned supersets are run; a
superset that leaks more is a counterexample of A-D2: it is listed and pruning by superset is switched off for
that search (the result then costs more forks and is still right).

Size [E]: round 1 with $1,650..2,900 and prices $120..1,200: a few hundred to a few thousand sets, 5 to 60 s.

### 8.3 Is "defence first, economy fills the rest" exact? No, and where not

It is exact when the defence purchases can be bought at the root tick and economy cannot change that. It is not
exact in three ways, which is why the joint search of §3-§6 gives the answer and the frontier only bounds and
orders it:

1. **Timing**: a set cannot be bought at the root tick when the cash is not there; bought later it leaks more.
   `Dmin` is a lower bound on cost, never the real cost.
2. **Economy first**: a farm or eco bought before a defence item delays it; the joint search decides the order.
3. **The lives / economy trade is not one number**: the right l depends on the price of a life; the joint search
   returns the whole frontier F instead of fixing l.

What the frontier is used for: the bound of §6.3; the order of children (§6.4: sets on the staircase first);
the greedy seed lines; `needed_defence[l]` in the output, which is the number baking wants ("how much defence a
position needed before eco was safe", PLAN §5.A.7); and, alone, the defence drill (§8.4).

### 8.4 The same core for drills (owner's item 9)

One function, `mono.min_cost(items, test, budget, order)`: best-first by cost over sets with monotone pruning,
where `test(S)` returns a number that is monotone in S.

- **Defence drill** (L6): root = the position at T(k+1) with the transplanted rush as the opponent's rows;
  `test(S)` = lives lost beyond the no-rush baseline; target 0. Two timings are two `test` functions: `pre` (S
  submitted at T(k+1), bought from the position's real cash: a set dearer than the cash is infeasible, a sell-
  funded set carries its sell items) and `react` (S submitted `answers.ENACT_TICKS` after the rush's first send
  is queued, actions a human gap apart, as `answers._offsets`). Result: every cheapest holding set, or "cannot be
  defended". This replaces "sequences up to DRILL_DEPTH = 3 in cost order" of ROUND_LADDER §2.4 item 3: no depth
  cap, same answer where depth 3 sufficed.
- **Attack drill** (L7): items = send groups (bloonset, modifiers, spacing, boost, start offset, count as a
  chain of items: count n needs n-1), plus powers; `test(S)` = the opponent's lives left under the strongest
  reacting seat (monotone in count: the assumption ROUND_LADDER §2.5 already makes; its 5 % check is
  `MONO_CHECK`); target 0. Cheapest kill = the first zero by cost. A kill is then confirmed under the reacting
  seat. The bisection over count of §2.5 is the same search restricted to one chain.

---

## 9. How far the search looks (owner's item 7)

1. **Rounds k and k+1 exactly.** The window of the search of round k is [T(k), T(k+2)]: the bot's decisions of
   round k+1 are searched too, because the verdict is read after the bot has played k+1. The opponent's logged
   submissions of round k are replayed at their ticks; those of round k+1 are moved by the fork's T(k+1) minus
   the main run's (`HOLD_RETIME`, as v1's frozen hold). `LOOK_MODE = "exact"`.
   Cheaper mode `LOOK_MODE = "policy"`: round k is searched; from each end-of-round-k node round k+1 is played by
   the greedy completion (cheapest remaining frontier set as soon as affordable, eco on with what is left). Its
   result is a lower bound and is marked so; used when "exact" hits the cap (rounds 4+).
   The frozen hold of v1 stays as a reported column of the final lines (PLAN §5.A.2).
2. **Round k+2 by bound.** For every member of F the bound of §6.3 is evaluated from its end state over round
   k+2 (`relax` to P's T(k+3), with `Dmin` of round k+2 computed from that end board by one §8 run at
   `FRONTIER_K2` = the 5 best members only). Reported as `ub_k2`. It answers one question: can this line still
   be ahead of P at T(k+3).
3. **A recording's longer play.** The reference run of the match (`ref.run_ref`, both seats as recorded) is made
   to k+4 and gives P's own vector at T(k+2), T(k+3), T(k+4). For a recording P and a line X (the bot's, and the
   search's best at P's lives):
   - `ahead_now` = X beats P at T(k+2) (the verdict's test);
   - `P_repaid(m)` for m = 1, 2: P's realised vector at T(k+2+m) is not dominated by X's bound `ub` at T(k+2+m)
     (for the bot's line: by the bot's own main run played to T(k+2+m), `ladder.py one --round k+1+m`).
   - **Longer play** = `ahead_now` and `P_repaid(1)` or `P_repaid(2)`: the recording's deficit at k+1 was an
     investment that came back. The seat-round is marked `longer_play`, with the evidence: P's purchases of
     rounds <= k+1 that were not needed for his own hold of k and k+1 (each removed in turn from his forced line;
     the leak of the window unchanged = "bought for later") and what they did in rounds k+2 / k+3 (lives he did
     not lose, income he had). Such a seat is **not** counted as "bot better" at round k; it is carried to round
     k+m and judged there, and the search of round k is re-run for it with `LOOK_ROUNDS = 3` if the wall allows.
   - The other direction, P ahead at T(k+2) and behind by T(k+3) / T(k+4) on his own run (he paid later: lives
     lost in k+2 / k+3, or a sale): marked `pro_paid_later`; the bot's deficit at k+1 is explained, listed with
     the lives P lost and when.
   - Neither: the plain verdict stands.
4. `LOOK_ROUNDS` (2) is a parameter; 3 is allowed and multiplies the cost by the branching of one more round.

---

## 10. Loadout (owner's item 8)

1. **Candidates per map**: the `N_LOADOUTS` (5) most used three-tower loadouts of the ZOMG records on that map,
   winners' seats weighted 2 (the pool's weights); plus the bot's current loadout; plus, per seat, the loadout of
   the pro in the seat. Manual-aim towers and towers not native in the engine are excluded (CLAUDE.md: no
   manual-aim towers live); a candidate holding one is dropped and listed.
2. **A chain per loadout.** Round 1's root is the same for every loadout (tick 0, empty board; only the config's
   loadout differs: `ladder_lib.loadout.apply_loadout`). For k > 1 the root of loadout Q is the end state at T(k)
   of Q's own chosen line of the round k-1 search (the F member best at the current life price; stored with
   `fork.pool.dumps`). The bot's current loadout has two roots: the bot's own state (the decision-defect search,
   as today) and its chain state.
3. **The score of a loadout** on a map at round k: over the map's counted seats, (a) the number of seats where
   its best line beats P at T(k+2) by the verdict, (b) the median of `W_best(Q) - W_P` at both horizons, (c) the
   number of seats with `proved`. Ranked by (a), then (b). Printed per round as a table, one row per loadout,
   beside the bot's current one.
4. **What it does not decide.** An early-round lead of a loadout says nothing about rounds it has not reached; the
   choice of loadout for play is taken from this table only for the rounds the ladder has passed, and is itself a
   challenger the league judges (CLAUDE.md: every change is a challenger). [A-L1] is listed with each table.

Cost: (5 + 1 + 1) loadouts x the per-seat search; round 1 is 7 searches a seat instead of 1.

---

## 11. Assumptions that could make the result wrong, and the run that tests each

Every check is a count in the result file: `checks: {name: {tried, violated, worst}}`. A violation is listed with
the two lines; the stated fallback is automatic.

| id | assumption | where used | test (a run, its output read) | on violation |
|---|---|---|---|---|
| A-M1 | holding the other purchases' ticks fixed, buying an item earlier is never worse on (lives, FW near, FW end) | sleep (§3.3), no wave points (§3.4) | (1) `M1_CHECK` (2 %) of the items cut by sleep are run as late buys to the window end and compared with the sibling that bought at the decline tick; (2) one full run per sample seat with `WAVE_POINTS` on and sleep off must give the same F | the item's kind is exempt from sleep for that search; counted |
| A-D2 | a superset of defence, no later, never leaks more | D2, the frontier's pruning, the bound's tightening | `MONO_CHECK` (5 %) of pruned supersets run; `DOM_CHECK` (2 %) of D2-pruned nodes run to the end against their dominator | superset pruning off for that search; the bound falls back to the untightened form |
| A-TT | equal canonical key = equal future (tower cooldown phase and id order do not matter) | canonical merges, D1 | `TT_CHECK` (2 %) of canonical merges: both nodes stepped to the window end with no further purchase; (lives, cash) must be equal | `TT_CANONICAL` off for that search |
| A-Q1 | a decision up to `POLL_TICKS - 1` ticks after its cash crossing changes nothing | chunked stepping with a farm / eco | one run per sample seat with `POLL_TICKS = 6`: same F | lower the default |
| A-SP | spots of one coverage class are interchangeable; no spot outside the kept classes is best | §5 | per sample seat: the best line re-run with each class member swapped in (same class: same vector within `SPOT_TOL` = 1 life and $25); one S1 run with v1's 8 spots a type added as extra items: F must not improve | `SPOT_JACCARD` up / `N_SPOTS` up for that map and type; the class is split |
| A-F1 | targeting fixed at placement to the type's default | §7 | the forced lines (bot, pro) replay their own targeting: `forced_beats_F`; one run per sample seat with `TARGET_BRANCH` = all types | the type goes into `TARGET_BRANCH` |
| A-F2 | abilities by rule | §7 | as A-F1 with `ABILITY_BRANCH` (no ability exists in rounds 1-3 on the read boards; first test when one does) | branch |
| A-F3 | powers off | §7 | every round-1 search is run with `POWER_BRANCH` too | the powers-on result is the reported one |
| A-F4 | no useful sale before `SELL_FROM_ROUND` | §7 | one run per sample seat with `SELL_FROM_ROUND = 1` | lower it |
| A-E1 | eco as stream modes | §4.4 | one run per sample seat with `ECO_COUNTS`; the forced lines carry their real sends | `ECO_COUNTS` on |
| A-B1 | the bound is admissible (relaxation + frontier) | §6.3 | `BOUND_CHECK`: on every finished line, for every node on its path, the node's bound must not be dominated by the line's own final vector (free: computed as lines finish); and S4's check runs with and without the bound and compares F | the search stops with an error naming the node: a bound bug is a defect, not a setting |
| A-L1 | a loadout's score at round k says something about the loadout | §10 | none inside the search; the league | the table is information only |
| A-R1 | the opponent's sends of k+1 moved by the fork's clock (`HOLD_RETIME`) are what he would have sent | window k+1 | none new: the same assumption as the ladder's hold (ROUND_LADDER §1.1.3) | - |
| A-S1 | the simulator is right for the seat | everything | the seat's `sim_off` flag from the reference run; `sim_off` seats are not counted (PLAN §5.A.2) | - |

Never-run paths at the time of writing: all of it. Nothing here has been run.

---

## 12. Output and proof status (owner's item 10)

`<ladder>/<version>/<loadout>/r<k>/search2/<fid>_r<k>.json`, schema `ladder-search/2`:

- `window`: rounds, root tick, T ticks of the main run, `LOOK_MODE`, `LOOK_ROUNDS`;
- `frontier`: F, each member `{line: [[tick, [item keys]]], lives, cash, income, farm_rate, liquid,
  liquid_clock, fw_near, fw_end, towers, defspend, powers_used, hold1 (frozen hold, reported), ub_k2}`;
- `best`: for the life price in force (`LIFE_PRICE_BY_ROUND`, marked `unfitted` until fitted): the member of
  most W at each horizon; and `flip_prices`: the prices at which the best member changes;
- `bot`, `pro_forced`, `P` (reference run), and `recordings: [...]`: every ZOMG recording of a pro in this seat
  with the same sends that has a reference run (one today: the pro in the seat; the list is the place for more),
  each scored on the same vector at T(k+2), with `beats`, `beaten_by` (F members), `longer_play`,
  `pro_paid_later` and the evidence of §9.3;
- `defence_frontier`: the staircase of §8, `needed_defence`;
- `status`: `"proved"` or `"bound_gap"`; `gap: {near, end}`; `open_nodes`; `proves_P_unbeatable`;
- `approximations`: the policies of §7 in force, the switches on, the spot classes used (`N_SPOTS`,
  `SPOT_JACCARD`), `POLL_TICKS`, `MAX_SET`, `TT_CANONICAL`, `DOM_SUPERSET`, `LOOK_MODE`;
- `checks`: the table of §11 with counts;
- `counts`: nodes, ticks stepped, clones, decision points per line (mean, max), offers per decision (mean, max),
  `asleep_cut`, `merged_exact`, `merged_canonical`, `pruned_d1`, `pruned_superset`, `pruned_bound`, `set_cut`,
  wall seconds by part (step, observe, items, bound, frontier, finals);
- `forced_beats_F`: names of forced lines not dominated-or-equalled by F (must be empty; non-empty = a move
  outside the model matters: the seat is re-run with the matching switch).

`ladder.py search2-show` prints it: the status line, the named lines with their actions, F, the frontier of §8,
the checks with violations first.

---

## 13. Node counts and wall time [E]

A node = one decision-point segment (one clone, one step of on average 150 to 400 ticks). Cost = ticks stepped x
the tick cost (round 1: 3.3 µs [M]; round 3 about 7 µs, round 5 about 12 µs [E]: more bloons) + about 0.15 ms a
node for observe, items and keys [E from v1's 103 s / 1.58 M observes].

Cash of the window (rounds k, k+1), from the stored files and the round lengths:

| round k | cash at root | income | payouts in the window | cash the window brings | standing towers | item chains on offer |
|---|---|---|---|---|---|---|
| 1 | $650 [M] | $250 [M] | 4 + about 3 | about $2,400 (to T(3)); $1,650 to T(2) [M] | 0 | 3 types x up to 4 spots, their first tiers |
| 3 | $200..800 [E] | $300..450 [E] | about 8 | about $3,000..4,000 [E] | 2..4 | 15..25 |
| 5 | $300..1,500 [E] | $500..800 [E] | about 8 | about $5,000..8,000 [E] | 4..7 | 25..35 |

| case | purchase sets in budget | lines (sets x real timings) | nodes | ticks stepped | wall, one core | status expected |
|---|---|---|---|---|---|---|
| v1, DUDOLCK r1 [M] | not counted | - | 1,578,037 | 96 M | 507 s | not exhaustive |
| S1 alone, r1, one round, v1's 8 spots | about 10^4 | about 3x10^4 | about 10^5 | about 2x10^7 | 60..120 s | exhaustive on the 60-tick-free model |
| + S2 spots, r1, one round | about 300 | about 1,500 | about 5,000 | about 10^6 | under 10 s | proved |
| + S6 window (rounds 1 and 2), no bound | about 2x10^4 | about 10^5 | about 3x10^5 | about 6x10^7 | 4..8 min | proved |
| + S4 / S5 bound, r1 window | - | - | 10^4..10^5 | 3x10^6..3x10^7 | 0.3..3 min | proved |
| r1 window with eco streams on (x 5..20 [E]) and powers branched (x 2..4) | - | - | 10^5..10^6 | - | 3..30 min | proved or small gap |
| r3 window, bound on | 10^5..10^6 | - | 10^5..10^6 | 4x10^7..4x10^8 | 5..45 min | proved on the cheaper seats, gap on the rest |
| r5 window, exact | 10^7 and more | - | 10^6..10^7 at the cap | - | cap (30..60 min) | bound gap |
| r5, `LOOK_MODE = policy` | 10^5..10^6 for round 5 alone | - | 10^5..10^6 | - | 10..60 min | lower bound for k+1, proved for round k alone |

How the round-1 figure is reached (DUDOLCK loadout, 4 Glue spots, 1 Heli, 1 Farm; prices of fact 1.5): Glue-only
sets within $1,650: 1 Glue (4 spots x about 5 tier states), 2 (6 pairs x about 25), 3 (4 triples x about 60
within budget), 4 (1 x a few): about 430; with a farm ($1,000 + at most $650): about 25; with a Heli ($1,200 + at
most $450): about 10. Each set has few real timings because cash arrives in four steps: an item is bought at the
payout that pays for it or is displaced by one payout by a dearer item, about 3 to 5 orderings a set. That gives
the 1,500..2,500 lines; shared prefixes make it about 3 new segments a line.

The estimates for rounds 3 and 5 are extrapolations with no measurement behind them; S4's check on round 3 is
the first real number. If round 3 does not close, the next lever is the bound (a tighter leak term from the
frontier per board), not the cap.

---

## 14. Briefs for Opus, in build order

Common to all: worktree `wt/search2` (branch `search2`) from main. New code goes in **new files** under
`tools/ladder_lib/` (another agent is editing `search.py`, `table.py` and others in `wt/ladder`: do not edit
those files; import from them). The only edits to existing files: one line per new command in
`tools/ladder.py` `SUBCOMMANDS`. Parameters: a new frozen dataclass `SearchV2Params` in
`tools/ladder_lib/params2.py` holding every capital-letter name of this document with the default given here;
`to_dict()` goes into every result file. No tests are added. The check each brief runs is the smoke check
(`-m pytest -q tests/test_smoke.py -x`) plus the one command named in the brief, whose output is read and
reported. No engine file changes. Commands in the shapes of CLAUDE.md only. Report: files changed, the smoke
result, the check's numbers, every doubt and never-run path. If a brief needs a design decision, stop and say so.

### S1. Event-driven core: decision points, canonical sets, sleep, transposition, D1

**Files**: `tools/ladder_lib/search2.py` (new), `tools/ladder_lib/items.py` (new), `tools/ladder_lib/params2.py`
(new), `tools/ladder.py` (+ `search2-one`, `search2-show`).

**Build**:
1. `items.ItemSource`: wraps `atoms.AtomSource` (spots and prices as v1: unchanged in S1). `items_for(obs,
   rollout) -> list[Item]` with spot-keyed keys (§4.1): `place:<type>@<x>,<y>`, `up:<type>@<x>,<y>-><p1><p2>`
   (the tower id is looked up from the observation by spot at submit time), `sell:...` from `SELL_FROM_ROUND`.
   No targeting, ability, power or send items in S1 (policies of §7; eco arrives in S3). `Item(key, kind, cost,
   actions(obs) -> tuple[Action], defence: bool, index)`.
2. `search2.Node`: `r, obs, line, seen: set[str], sleep: dict[str, float], spend, defspend, done, dead, T`.
3. `search2.advance(node, window_end_round)`: the chunked step of §3.2 (bananas collected each poll with v1's
   `_collect` logic; opponent rows already submitted on the root as v1 does), returning at the first of (c),
   (r), (e). (s) and (w) are parameters present and off.
4. `search2.subsets(offer, cash)`: canonical subsets within cash, compatible (v1's `_compatible` rules), at most
   `MAX_SET`; counts `set_cut`.
5. Sleep exactly as §3.3. `SLEEP` switch (default on).
6. Transposition: dict keyed by `state_hash()`; then, with `TT_CANONICAL`, by the canonical key of §4.3; D1 of
   §6.2 inside one canonical group. `TT_CHECK` and `M1_CHECK` as §11 (the sampled alternative is stepped to the
   window end with no further purchase, compared on (lives, cash, income)).
7. Depth-first; children order: subsets by descending cost, the empty set last (the bound comes in S4).
   Window: round j only (ends at the fork's T(j+1)), so the result is comparable with v1.
8. Forced lines `bot` and `pro` from `search.replay_main` / `search.pro_line` (imported), replayed with all their
   own actions and scored; their prefixes are **not** expanded in S1.
9. Finals: every finished node not dominated on v1's `PREHOLD_DIMS`, scored with `search.score_line` (frozen
   hold + `judge_fixture`), so the columns are v1's. Result file `search2/<fid>_r<j>.json` with `counts`,
   `checks`, `approximations`, v1's named lines (`best_at_start_lives`, `best_economy`, `frontier`), and
   `exhaustive` = no `set_cut`, no wall cap.

**Command**: `tools/ladder.py search2-one --fid F --version V --round J [--loadout own|pro] [--cap-s N]`.

**Check** (read and report the numbers): on `DUAATBU/0~s` and `DUDOLCK/0~s`, round 1, version
`enact-fix-f76536a-44136fa3`, own loadout. First re-run v1 on DUAATBU at the default beam
(`ladder.py search-one --fid DUAATBU/0~s ...`; the stored file is a beam-30 run). Then `search2-one` on both.
Pass when, for each seat: (a) `exhaustive: true`; (b) `best_at_start_lives.fw_near` and `best_economy.fw_near`
are at least v1's, and v2's frontier is not dominated anywhere by a v1 frontier line that uses no targeting
flip (a v1 line that wins only by targeting flips is listed, not a failure: A-F1); (c) nodes at most one tenth
of v1's children and ticks stepped at most one fifth (DUDOLCK: at most 157,000 nodes, 19 M ticks); (d)
`M1_CHECK` and `TT_CHECK` violations reported (any violation: list it, apply the fallback, re-run, report both).

### S2. Coverage-distinct spots

**Files**: `tools/ladder_lib/spots2.py` (new); `items.py` (use it when `SPOTS_V2`, default on after this
brief); `tools/ladder.py` (+ `spots`).

**Build**: `spots2.classes(gd, map_name, map_side, tower_type, params) -> list[SpotClass(rep, members,
cover_len, mean_frac, source)]` exactly as §5 (signatures from `SpotPlanner.samples` / `cand` / `valid` /
`score`; aircraft through `pattern_coverage`; pro spots ordered by ZOMG winner use, counted from the pool
records' placements through `placement.pro_spots`' source); the file cache of §5; `SPOT_SINGLE_TYPES`;
replacement of a blocked representative by the next free member. `ladder.py spots --map M --side S` prints the
classes per type of a loadout.

**Check**: `ladder.py spots` for the map of DUDOLCK and of DUAATBU: the classes are printed and read (each kept
spot with its cover length; no two kept spots of one type above the Jaccard threshold). Then `search2-one` on
both seats: `exhaustive: true`, nodes reported (expected under 10,000), and the A-SP test of §11: a second run
with `SPOT_EXTRA = v1` (v1's spot list added as extra items) must not improve F beyond `SPOT_TOL`; report both
F's.

### S3. Free-move policies with their switches, and eco streams

**Files**: `tools/ladder_lib/policy.py` (new), `items.py`, `search2.py`.

**Build**: the table of §7 as code: `TARGET_DEFAULT`, `TARGET_BRANCH`, `TARGET_SET`; `ABILITY_RULE`,
`ABILITY_BRANCH`; `POWER_BRANCH` (items at wave ticks; needs rule (w) of §3.2 and the wave ticks of §3.4 built
now, with `LEAK_LEAD`); `SELL_FROM_ROUND` and rule (s); eco modes of §4.4 (`ECO_SETS`, `ECO_PROTECT`,
`SEND_QUEUE_LIMIT`, `ECO_COUNTS`); `forced_beats_F` in the result; `powers_used` as a frontier dimension when
`POWER_BRANCH`. `WAVE_POINTS` (wave ticks as decision points for purchases, sleep off) for the A-M1 test.

**Check**: on the two seats, round 1: (1) default run; (2) `POWER_BRANCH` on: the frontier has a line with 150
lives and one power used where the default lost lives, or the output says why not (the power refused: reason
counted); (3) `WAVE_POINTS` on with sleep off: F equal to (1) (the A-M1 full test; report nodes of both); (4)
`TARGET_BRANCH` = all types: F against (1), the difference listed. If round 1 has no unlocked send with income
change above 0 on these seats, say so and run the eco check on round 2 of one seat instead (window round 2
only).

### S4. The bound, branch-and-bound, proof status

**Files**: `tools/ladder_lib/bound.py` (new), `search2.py`.

**Build**: the vector objective and Pareto set F of §6.1 (replace S1's `PREHOLD_DIMS` pruning of finals; v1's
named lines stay in the output); `bound.relax` and the node bound of §6.3 in its untightened form (the
tightening is S5); seeding of F (§6.4: bot, pro, greedy-defence, greedy-eco; the two greedy lines need only S1's
machinery: the cheapest zero-leak set is taken from S5 when present, else "the forced pro line's towers"); child
order by bound; `status`, `gap`, `open_nodes`, `proves_P_unbeatable` (§6.5); `MAX_NODES`, the wall cap;
`BOUND_CHECK` (§11, A-B1); D2 with `DOM_CHECK`.

**Check**: on the two seats, round 1, with the bound off and on: F identical; nodes with the bound on reported
(expected at most half). Then one seat, round 3, window round 3 only, cap 20 minutes: report status, nodes,
ticks, gap. This is the first measurement of round 3; report it whatever it is.

### S5. The defence frontier (monotone core) and the tightened bound

**Files**: `tools/ladder_lib/mono.py` (new), `bound.py`, `search2.py`, `tools/ladder.py` (+ `frontier-one`).

**Build**: `mono.min_cost(items, test, budget, params) -> Staircase` (§8.2, §8.4: best-first by cost, canonical
successor, zero-leak superset pruning, `MONO_CHECK`, `FRONTIER_SLACK`); `mono.defence_frontier(root, window,
items, ...)` with the granted-cash ideal-timing run; the tightened bound of §6.3; frontier sets first in the
child order; `defence_frontier` and `needed_defence` in the result. `ladder.py frontier-one --fid --version
--round` prints the staircase alone.

**Check**: `frontier-one` on the two seats, round 1: the staircase printed and read (the cheapest zero-leak set
and its cost; `MONO_CHECK` violations). `search2-one` with the tightened bound: F identical to S4's, nodes
reported.

### S6. The two-round window and the longer play

**Files**: `search2.py`, `tools/ladder_lib/longer.py` (new).

**Build**: `LOOK_ROUNDS` (2) and `LOOK_MODE` (§9.1): the window to the fork's T(j+2) with the opponent's
round-(j+1) rows moved by the fork's clock (v1's `HOLD_RETIME` arithmetic); the measure at T(j+2) on the same
vector, clock-corrected to P's T(j+2) from the reference run; the frozen hold kept as a column of the finals;
`ub_k2` (§9.2); `longer.classify(P_ref, X, ...)` (§9.3) reading the reference run made to k+4
(`ladder.py ref` with the larger round; no change to `ref.py`), with the removal test of P's purchases;
`recordings[...]` in the result. When the whole-position verdict of PLAN §5.A.2 is on main, W and V1-V3 are
printed from it per F member (import, no copy); until then W is computed in `search2.py` from the vector and
`LIFE_PRICE_BY_ROUND`.

**Check**: the two seats, round 1, window rounds 1-2: status, nodes, wall; the bot's, the forced pro's and P's
vectors at T(3) printed beside F; `longer_play` / `pro_paid_later` flags with their evidence for both seats.

### S7. All seats, the cache, the table column (replaces L5)

**Files**: `search2.py` (+ `main_search2`: child processes through `takeover.run_procs` as v1's `main_search`),
`tools/ladder_lib/table2.py` (new: reads the search2 files of a version and round and writes
`search2_r<k>.md`: per seat the status, the bot against the best at the life price in force, against P, the
flags; counts over the seats).

**Build**: the cache key of ROUND_LADDER §2.3 (root `state_hash`, sha of the opponent's rows, loadout,
`SearchV2Params.to_dict()`); `--procs N` (at most 6 while agents build: 8 cores max).

**Check**: round 1 on the 62 ZOMG seats, 6 processes: wall, counts by status, the seats with `forced_beats_F`
non-empty, the checks' violations summed.

### S8. Loadout chains and the loadout table

**Files**: `tools/ladder_lib/loadouts2.py` (new), `search2.py` (root from a stored chain state).

**Build**: §10: candidates per map from the ZOMG records (winner weight 2), the chain state per (seat, loadout,
round) stored with `fork.pool.dumps` under `search2/_chain/`, the table `loadouts_r<k>.md`.

**Check**: round 1, the seats of one map, all its candidates: the table printed and read.

### S9. Drills on the monotone core (the search part of L6 and L7)

**Files**: `tools/ladder_lib/drill_core.py` (new). L6 / L7 keep their own briefs for the rush library, the
transplant, the opponents and the scoring of the live bot; this brief gives them the two solvers.

**Build**: `drill_core.cheapest_defence(root, rush_rows, items, timing in {"pre", "react"}, params)` and
`drill_core.cheapest_kill(root, send_groups, opponent_factory, params)` on `mono.min_cost` (§8.4), each
returning every cheapest set, the staircase, the forks run and the `MONO_CHECK` counts.

**Check**: `cheapest_defence` on one stored T(2) position of a round-1 ladder game against that match's recorded
round-2 sends (both timings): result printed. `cheapest_kill` is checked when L7's mid-game reacting seat
exists; until then it is listed as never run.

### Order and what each unlocks

S1 (the proof that event-driven beats the grid) -> S2 (round 1 small enough to be exact) -> S3 (the moves v1
branched on, as policy; powers for round 1) -> S4 (proof status; first round-3 number) -> S5 (the frontier:
bound, baking number, drill core) -> S6 (the verdict's window) -> S7 (all seats: X2 of PLAN §5.A.9) -> S8 -> S9.
S2 and S3 can be built in parallel after S1; S5's `mono.py` can be built in parallel with S4.

---

## 15. Open doubts

1. **A-M1 is the load-bearing assumption.** It is plausible (no interest on cash, sent bloons do not hold the
   round, towers do not get worse by standing) but one known coupling exists: a stronger defence ends the round
   sooner, so fewer payouts fall inside it; the measure's clock correction is meant to cancel that, and
   `M1_CHECK` compares after the correction. If violations are common the sleep rule goes and the node counts of
   §13 do not hold.
2. **Rounds 3 and 5 are estimates only.** Nothing was measured beyond round 1. The bound without a good leak
   term may prune little; S4's round-3 run decides whether "proved" is reachable there.
3. **Eco in round 1**: the stored round-1 frontiers contain no send; whether any send is unlocked with a
   positive income change in round 1 was not read. S3 says what it finds.
4. **The window's second round uses the opponent's recorded sends moved by the fork's clock** (A-R1): the
   opponent does not react to the searched line. That is the ladder's standing assumption, not new, but the
   search now optimises against it over two rounds, so it can find lines that are best only because he does not
   react. The defence drills (L6) are the guard.
5. **The whole-position verdict is not on main** (`table.py` has H1-H3 only). S1-S5 do not need it; S6 does, or
   computes W itself until it lands. If `wt/ladder` changes `score_line` / `judge_fixture` signatures, S1's
   imports move with it.
6. **"Every ZOMG recording of a pro in the same seat receiving the same sends"** is one recording per seat today
   (the pro in the seat). The result has a list so that pros in other matches with the same map and an
   equivalent incoming send stream can be added; how "the same sends" is decided across matches is not designed
   here.
7. **`state_hash` and logs**: the exact transposition assumes `state_hash(logs=False)` covers everything that
   decides the future, including pending stamped actions. Not read in the C++; S1 reports `merged_exact` and
   `TT_CHECK` samples exact merges too.
8. **The granted-cash device** for the ideal-timing run (`vulnfinder._granted`) was named in ROUND_LADDER, not
   read here; if it cannot raise cash on a native Rollout without a Python fallback, S5 says so and uses
   "purchases submitted at the root tick with the opponent-free cash set on the exported state".
9. **Spot classes for towers whose upgrades change range** use the base range; a tier that widens the range can
   make two classes one or split one. A-SP's test covers the first three tiers only as far as the sample seats
   buy them.
10. **Depth-first with a sleep set in the transposition key** can keep several copies of one position; if
    `merged_canonical` is low and nodes high, the fix is to store the intersection (already specified for D1)
    and re-expand only when the new sleep set is strictly smaller.

---

## 16. The result summary and the `search_lines` source (round 4 item 7)

Every `search2` result file carries `summary` (`search2.ladder_summary`), and its best line is written to
`game_data/league/ladder/<version>/search_lines.json` (`search2.write_search_line`; one entry per key, a later run of
the same key replaces it). The decision core does not read this file yet: `stored_as_options`
(`decision_core/rules.py`) is a switch over the sources `options.generate` knows by file name
(`opening_lines.json`, `spike_points.json`, the pro plans); a reader of `search_lines.json` is a new source function
there, not built here (decision_core was not to be edited).

`summary` fields: `seat`, `match`, `map`, `side`, `slot` (the bot's), `round`, `loadout`, `version`, `tag`,
`window` (from / to round, the start), `claim`, `status`, `gap` (FW near / end of the open bounds over F),
`P_record` (the judge's P from the record, `precord` via `table.Context.p_record`: `T` the record's T(j+1),
`vector` = (lives, FW near, FW end) at T as `table.p_wealth` gives them (the judge's), `vector_at_Tc` the record's row
on the search's own measure (`Search2._fw_vec`: its liquid moved to the common tick Tc by its income payouts, the
near / end horizons from Tc, `FARM_COLLECT`; the comparisons use this one), `missing` the quantities
the record lacks, `towers`), `P_sim` (the search's replay of the pro's line, the seed `pro_items`'s covers vector),
`P_record_minus_P_sim`, `best` (`v`, `seed` when the best is a seed line, `line`, `steps`), `best_vs_P_record` /
`best_vs_P_sim` (`diff` per component, `dominates`, `equal`, `dominated`), `F_above_P_record` / `F_above_P_sim` (the
F members above P), `longer` (S6: `longer_play`, `pro_paid_later`, `ahead_now`, `P_repaid`, when `LONGER` ran),
`pro_lottery_dropped` (P's towers outside the loadout and their placements: for loadout `pro` the lottery tower; never
in the search's items).

`search_lines.json`: `{"schema": "search_lines/1", "lines": {"<map>/<side>/<seat>/r<round>/<loadout>": entry}}`.
An entry: `map`, `side`, `seat`, `slot`, `round`, `loadout`, `tag`, `window`, `claim`, `gap`, `v` (the line's vector
on the search's measure), `seed`, `P_record` (`vector_at_Tc`), `P_sim`, `vs_P_record`, `vs_P_sim`, `longer`,
`pro_lottery_dropped`, and `steps`: the line's moves in order, each
`[kind, tower, nth, path, tier, x, y, tick, extra]`:

- `kind`: `place`, `upgrade`, `sell`, `target`, `eco`, `power` (and the item kind for any other key);
- `tower`, `nth`: the tower type and its placement number of that type on the line (as `opening_lines.json`'s
  `[kind, tower, nth, path, tier]`, so a reader can bind it to the n-th tower of the type on the board);
- `path`, `tier`: for an upgrade the path (0 / 1) and the tier reached on it; 0, 0 for a place; null otherwise;
- `x`, `y`: the spot (the item's spot id, whole pixels); null for eco / power;
- `tick`: the decision tick of the line (the window's own clock: the round-1 start for a window from round 1);
- `extra`: the targeting mode (a place with a targeting variant, a `target` change), the eco mode key
  (`<bloonset>/<protected item or none>`, `off`), the power key; else null.

The stored line is a candidate, never a schedule (CLAUDE.md, the owner 2026-11-13): a reader offers its next step as
an option where the position still matches (the line's earlier steps done on the board), beside the generated ones,
valued alike.

## 17. Status: the engine pin and the record's P (round 6 item 8, for the coordinator's gate)

The ladder's own paths (`ladder.py run`, `one`, the v1 search, search2, covers, drills) run on the checkout they are
started from by default (`--engine here`; `--engine pinned` keeps a version's pinned worktree). `P_record` (the
record's P, `ladder_lib.precord`) needs main's code (the `modified_client` reading of the current datasets); a pinned
old worktree lacks it.

The league is not changed. Every league game runs inside the version's pinned worktree (`runner.py`:
`V.game_cmd(v["worktree"], ...)`), engine, bot and judging code together, and `queue.py` refuses a pin whose league
code hash (`league_code_hash`) differs from the runner's. Two ways to give the league's verdicts the record's P:

1. **Re-pin the champion at a commit merged with main** (`tools/league.py repin --worktree <clean worktree with the
   champion's code merged with main>`): the pin then carries precord and the dataset code; nothing in the runner
   changes. Cost: one re-pin per champion, and every challenger must be submitted from a commit that has main's
   judging code (its league code hash must equal the runner's anyway).
2. **The runner judges from main's code**: the game process in the pin plays and writes its rows (positions,
   snapshots, round ticks); the verdict (`scoring`, the judge with `P_SOURCE` "record") is computed by the runner
   from main's checkout. Cost: splitting `scoring` out of the game process (`league/game.py` → runner), and a
   version's verdict then depends on main's judging code at the time it is read (re-judging old rows is possible).

The choice is the coordinator's at the gate.

## 18. Round 6: powers in the loadout, tower seeds, the incumbent's rotation (code status)

- **Powers** (decision 1): `pro_p` = P's towers and P's powers; `q_<A>+<B>+<C>@<P1>+<P2>+<P3>` any three towers with
  powers from `POWERS_AVAILABLE` (`params2`; empty = every power in the pool's ladder seats); `loadouts2` adds the
  `N_POWER_SETS` most used power sets of the map to each tower set, and `pro_p` per seat.
- **Seeds** (decision 2): `ladder_lib/seeds.py`. Seed-dependent types (`tools/probe_seed_towers.py`, read from the
  data: aircraft, the Engineer's sentry and its RandomFire weapons, RandomFire / SpreadAngle / RandomDelay /
  HasRandomOrientation weapons): BananaFarm (banana drops), DartlingGun, HeliPilot, MonkeyAce, MonkeyApprentice
  (Dragonbreath), MonkeyBuccaneer (Aircraft Carrier), MonkeyEngineer, MortarTower, NinjaMonkey (Shadow Double),
  SpikeFactory, and the powers' spikes / bundles. A searched placement of such a type takes `SEED_LIST[0]`; a line
  entering F is replayed with `SEED_LIST[1..SEED_SAMPLES-1]` (its own inputs at their ticks, bananas collected at
  every poll, tower ids re-mapped by placement) and judged on the worst lives and the mean FW; seed lines too (a
  recorded seed replaced). Approximation: a line whose seed-0 vector is already dominated is not re-evaluated.
- **Incumbent rotation and seed neighbourhoods** (item 2): the incumbent pass keeps one DFS stack per lives band
  (lost in the stage 0, 1-5, 6-20, more) and expands from each in turn; before it, each seed plan of the stage is
  replayed with one step moved (`SEED_NBR_SHIFT`) or one item replaced by another of its kind (`SEED_NBR_SUBS`),
  each a finished line with `found_by` `nbr:<seed>:<variant>`.

## 19. Round 7: the bot's line in the search, one clock, exact passes (code status)

- **The bot's line** (`TRACE_BOT`): at each stage the bot's rows as items (`bot_items`, the covers' search-mode
  translation) are a seed with its neighbourhood, and are traced: `res["trace"][round]` holds the line, its holes, the
  rows' own replay vector, the first node per purchase the DFS made along it (`hits`, `deepest`) and a static walk
  (`trace_static`) through the search's own decisions (offer, sleep, subsets, order, bound vs F) before and after the
  stage, with the first cut. A purchase whose tick is not a decision point is matched at the first decision at or after
  it (`shifts`); two purchases between two decision points cut the walk.
- **One clock** (items 1-2): with the record clock the bot's rows keep their round and their ticks into it
  (`BOT_ROWS_CLOCK` "round_offset", `_rows_to_clock`); the rows at their own (ladder game) ticks stay a forced line
  `bot_raw`. Every scored line (searched, seed, forced bot, forced pro) is continued through round j+1 by the greedy
  continuation on the clocked root: the bot's own main run's T(j+1) snapshot (the ladder game's clock) is no longer used.
- **Powers** (item 3): an economy / sabotage power item is offered only when the engine would accept it
  (`Policy.power_usable`: not within `power_global_cooldown` of the line's last power use, not inside his recorded
  Power Lock windows); a power counts as refused only on an engine power refusal (not a co-item's).
- **Exact passes** (item 4): farm items (eco place / up) do not sleep in the exact pass (`SLEEP_ECO_EXACT` False); nor
  do eco send modes (`SLEEP_SENDS_EXACT` False: the bot's own eco set was asleep at its purchase in the trace walk,
  DUAATBU r2 tick 1440). The trace walk follows the exact pass's sleep rules, and an eco mode key equal to the mode
  already set on the traced line is not a purchase (the search does not offer the standing mode again).
- **Bound** (item 5): every economy power has a data maximum (`bound.ECO_POWER_MAX`): farm multipliers (Fertile Soil,
  Better Soil, Dual Eco Boost) raise the window's banana rounds by +m on at most (R+1) x uses rounds; Genetically
  Enhanced Crops adds 2 rounds per use; Budget Bloons adds the saving on the eco sends the queue accepts in 15 s; Rubber
  to Gold min(50000, 3 x a pop bound) per use (the pop bound: every bloon on the field, queued against us, in his
  recorded sends from 30 s back to Tc and in the natural rounds to j+1, each with all its children; a regrowing one x
  (1 + its tree x the window / the regrow interval); none when his loadout has a bloon power that adds or ranks up
  bloons). `inc_round` / `cash_round` use round j+1 (the window ends in it).
- **Seeds** (item 6): a seed-0-dominated line is judged over the seeds when, its FW near / end raised by (S-1)/S of the
  seed spread (the robust wealth is a mean of S runs, seed 0's among them; the spread is the largest measured, at least
  `SEED_SPREAD_NEAR` / `SEED_SPREAD_END` = 274), no F member dominates it; a
  carry-band line is judged over the seeds before it is carried and dropped when its seed-judged vector leaves the band.
  The carried state is still the seed-0 run's (one state per start; the judgment is over the seeds).
- **Kill drill** (item 7): `min_cost` expands equal-cost sets by net cash (an eco send at cost 0 is ordered by its
  price); a set has at most the queue's free places of sends (`kill_queue_cap`: SEND_QUEUE_SIZE + 1 less our waves
  queued against him: the sends are submitted at the root tick); `exhaustive` / `not_exhaustive` in the result (min_cost
  capped, or a send's copies cut by `KILL_MAX_COPIES` below the budget's and the queue's limit).
- **Loadouts** (item 8): `loadouts2 --shortlist N` (every candidate at `--short-cap-s`, tag `<tag>_short`, then the
  best N by the same table ranking plus `--keep` at `--cap-s`); `--map all` runs every map's (candidate, seat) searches
  as one pool, `--procs` at a time. The search cache key holds the cap (a short-cap result is never served for a
  full-cap run).
- Command conveniences for the run plan: `--fids all` / `map:<name>` (search2, search2-covers), `search2-covers
  --procs`, `drill-defence --fid all|map:<name>|a,b --procs`.

## 19b. Round 8: discrete sends, the bot's line in items, drills from a searched line (code status)

- **Discrete sends** (the coordinator's decision): `ECO_COUNTS` (OFF by default at the round-8 stop: the queue count
  still over-offers, 277k queue_full refusals on DUAATBU r3; on pro_p r3 the searched lines left F); when on, every unlocked send of the menu is also an item
  `send:<set>x<n>`, n from 1 to the queue's free places (`Policy.queue_free`: SEND_QUEUE_SIZE less the larger of
  `queued_against` and the receiver's queue plus our waves in flight) and to the cash; one count item per bloonset in
  a set (several sets in one step), one stream-mode change a set. The covers translation joins the sends of one set
  taken at one decision into one count item.
- **The translation** (covers, "search" mode): a second action on one tower in one step goes to the next step (two
  upgrades taken at once were both read as the first tier); a later targeting row of a tower supersedes a deferred
  earlier one (taking the deferred one later reversed the rows' order: DUAATBU r2, 14 lives); a power use maps to the
  loadout's power item (`ECO_POWER_ITEMS`).
- **The check** (the rows replayed against the line translated into items, DUAATBU/0 round 3 window): the bot's line
  r1 [150, 5861.32, 21629.16] = rows, r2 [150, 6877.0, 21825.93] = rows, r3 [150, 8245.82, 24409.5] against the rows'
  [150, 8120.82, 24284.5] (round 7: 136 / 100 lives). P's line (loadout `pro_p`, ten seats, round 3): equal on
  DUAATBU/0; lives equal or higher with the items on DUDOFVR/0 (143 / 142), DUAGFDM/0 (150 / 149), DUDOYHG/1,
  DUDOKRY/0 (122 / 120), DUDOCSF/1, DUEKHAP/0 (150 / 145; 73 TowerCommand rows excluded), DUDOPAW/1; wealth within
  ~170 FW end except where noted; DUDLYPA/1 (a P-only seat: Dartling dropped) 62 / 93; DUEKHHY/0 timed out at 900 s.
  The remaining differences are the decision points: a purchase is made at the search's decision at or before it.
- **The trace walk**: a purchase over a decision's cash waits for the next decision (a payout lands just after it);
  the bound order of the subsets only up to `TRACE_ORDER_MAX`.
- **Seeds** (item 2): a seed-0-dominated line is judged over the seeds only when, for every member dominating it, it is
  not behind on lives and within the measured spread ((S-1)/S of it) on each wealth measure where it is behind.
- **Drills** (item 3): `drill-defence --from-line best --line-tag <tag>`: the stored result's `best_line` (F and the
  forced lines, by lives then FW near; its accepted inputs and placement keys) replayed on the search's own root (the
  record clock, his recorded rows) to T(K+1); the old start (the ladder game's position) stays the default. The
  drills' forks (`RushTest`, `KillTest`) are new native rollouts of the state: they run on the engine's own clock from
  T(K+1), not the record's.

## 20. The run plan for round 1 (round 7 item 9; the coordinator runs from this, nothing here was run)

Every command below is one allowed command (CLAUDE.md), from the main repo, on the worktree that holds the merged
search; `V` is the version whose ladder games the round reads (today `enact-fix-f76536a-44136fa3`). Prefix of every
line: `python3 -I "/Users/alex/Documents/Programming Projects/bloonsBot/tools/venv_run.py" "<worktree>"`. One run at a
time, 6 processes. The 87 seats are `pool.ladder_seats` (league and P-only), 25 maps.

Measured rates (this worktree, round 6-7 runs): a round-1 search at cap 400 s takes about 160 s wall (setup ~20 s,
search, finals); the r3 window from round 1 at cap 900 s takes 662-664 s (1.13 M nodes, ~1,840 nodes/s in rounds 2-3,
~300 nodes/s in round 1, whose steps are longer); covers ~20-40 s per seat; a drill 2-8 min per seat. A search keeps
240 s of its cap for its finals and searches at least 60 s, and the parent stops a child at its cap: no cap below about
330 s.

1. **The engine** (only if `engine/`, `cpp/` or `fast/` changed since the last build): `tools/build_core.py`.
2. **Covers, every seat** (is the pro's line in the simulator and in the search space; P_sim):
   `tools/ladder.py search2-covers --version V --round 1 --fids all --procs 6 --no-moves`
   Expected: 87 x ~30 s / 6 = ~8 min. Feeds: the block's opening condition (CLAUDE.md: the simulator replays the
   records with no gameplay-affecting difference): per seat `record_vector` (P_sim) against the record's P
   (`P_record_minus_P_sim`) and the holes; any lives difference is a simulator bug fixed before the round's verdict.
3. **The loadout search, every seat and map in one pool** (it holds `own`, `pro`, `pro_p` and the map's tower sets
   with and without the map's power sets: 9 to 18 candidates a map, ~1,236 (candidate, seat) searches):
   `tools/ladder.py loadouts2 --version V --round 1 --map all --shortlist 3 --keep own --short-cap-s 400 --cap-s 900
   --procs 6 --tag r1`
   Expected: short pass ~1,236 x ~160 s / 6 = ~9.2 h (worst, every search at its cap: ~23 h); full pass at most 4
   loadouts a seat (the best 3 and own): ~348 x ~800 s / 6 = ~12.9 h. Total ~22 h (one command; it can be split by
   map with `--map <name>` and `--table-only` re-reads the files). Feeds: per map `loadouts_r1_<map>.md` (the loadout
   choice: a challenger for the league, A-L1), per (seat, loadout) `<V>/<loadout>/r1/search2/<seat>_r1.r1.json`.
4. **The search table**: `tools/ladder.py table2 --version V --round 1 --tag r1`
   Expected: seconds. Feeds: the round's verdict (`<V>/search2_r1.md`): per seat and loadout the claim, the best line
   against the record's P (`best_vs_P_record.dominates`, the whole verdict `beats_P_whole`), the gap, the flags
   (forced_beats_F, check violations, bound errors, P's towers outside the loadout).
5. **Drills at the bot's position after the round** (the bot's ladder game at T(2): `replay_main` at round 2, the
   recorded rush of round 2 moved onto it, both timings, and the kill test against his defence, his seat's
   OpponentPolicy reacting):
   `tools/ladder.py drill-defence --version V --fid all --round 1 --kill --procs 6 --cap-s 240`
   Expected: 87 x ~5-13 min / 6 = ~1.2-3.2 h. Feeds: `<V>/own/r1/search2/<seat>_drill_r2.json` (cheapest defence per
   lives level for the recorded rush; cheapest kill with `exhaustive` / `not_exhaustive`): the drill scores of the
   round (CLAUDE.md: drills train and score the bot; the league gate uses pro seats only).

**The one-night first pass (round 8 item 4; about 7-7.7 h on 6 processes).** No loadout sweep: the bot's own loadout
and P's towers with P's powers (`pro_p`) on every seat, then the drills from the own loadout's best line:

1. `tools/ladder.py search2-covers --version V --round 1 --fids all --procs 6 --no-moves` (~8 min).
2. `tools/ladder.py search2 --version V --round 1 --fids all --loadout own --cap-s 720 --procs 6 --tag r1`
   (87 x ~700 s / 6 = ~2.8 h; a round-1 search keeps 240 s for its finals and searches ~450 s).
3. `tools/ladder.py search2 --version V --round 1 --fids all --loadout pro_p --cap-s 720 --procs 6 --tag r1`
   (~2.8 h).
4. `tools/ladder.py drill-defence --version V --fid all --round 1 --kill --from-line best --line-tag r1 --procs 6
   --cap-s 240` (the own loadout's stored best line replayed to T(2) on the record clock, the recorded round-2 rush
   at both timings and the kill test; 87 x ~5-8 min / 6 = ~1.2-1.9 h).
5. `tools/ladder.py table2 --version V --round 1 --tag r1` (seconds).

**The second pass (the loadout sweep), only on the maps where the own loadout does not beat P** (table2: no seat of
the map with `beats_record`): per such map
`tools/ladder.py loadouts2 --version V --round 1 --map <map> --shortlist 3 --keep own --short-cap-s 400 --cap-s 720
--procs 6 --tag r1lo`. Time per map ~ ceil(seats / 6) x (candidates x ~160 s + 4 x ~700 s) (candidates 9-18 a map:
3 + tower sets x (1 + power sets); a 7-seat map with 18 candidates ~2.4 h, a 2-seat map with 9 ~1.2 h). The own
loadout's full-cap search is served from the cache when its parameters and cap are those of the first pass.

**Placeholders.** 23 files `game_data/league/ladder/<V>/loadouts_r1_<map>.md` (every candidate "missing") were written
by a table-only check in round 7; they are untracked data and are left as they are: the real run overwrites them.

What the outputs feed, by field:

- **The round's verdict** (plan §5.A): `summary.best_vs_P_record` (dominates, diff per component), `summary.best.
  beats_P_whole` and `whole` (the whole verdict through round j+1, one clock), `claim`, `gap`, `forced_beats_F`, the
  checks (`checks.*.violated`), `bound_error`; P-only seats: `P_record` only.
- **`search_lines.json`** (the decision core's stored options, §16; its reader is not built): one entry per
  `map/side/seat/r1/loadout` with `steps` `[kind, tower, nth, path, tier, x, y, tick, extra]`, `v`, `seed`, `claim`,
  `gap`, `vs_P_record`, `whole`. A stored line is used only where it is still the search's best for that position
  (CLAUDE.md, the owner 2026-11-13) and is held out of its own tests.
- **The fit's inputs** (the evaluation and option generation the round's work fits): per result file `F` (each line's
  `v` = (lives, FW near, FW end) on the record clock, `v_seeds`, `line` as items with ticks, `whole`, `found_by`,
  `towers`, `powers_used`), `stages[*]` (per stage F vectors, `F_found_by`, passes and nodes, `trace`), `root_bound`
  and `bound root` (the relaxation's terms), `summary.P_record` (`vector_at_Tc`, `towers`) and `P_sim`, `covers`
  (P's line as items, its holes), `seed_stats` (seed spreads), `defence_frontier` (needed defence per lives level), the
  drills' staircases.
