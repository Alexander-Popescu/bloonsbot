# Decision design: one rule, one evaluation (replaces the R0-R10 ladder of `RuleCoreV2`)

**Coordinator's note, 2026-11-13, after the owner's later ruling** ("you can store moves and behaviors. conditions
are 1 you are always playing optimally and 2 the bot can react to anything in realtime, there are no surprises
where it has no recourse"; plan §5.A items 7-8): this design stands, with these changes. (a) Stored moves, spots and
behaviours (the search's and drills' best lines, ZOMG pros' lines and spots) are allowed as extra OPTIONS in line 1
of the method, forked and valued like every generated option; they get no preference in the choice. (b) Step M7 no
longer removes the stored tables from the decision; it makes each one a source of candidate options beside the
generated ones and rebuilds it from ZOMG records and search results. (c) Owner questions 1 and 5 are answered by
that ruling (stored numbers and stored spots are fine); defaults taken for 2-4: win probability replaces the hard
death floor, the floor kept as a named switch (off); any tower may be sold if the forks say so; attacks from round 1.

Status: design, 2026-11-13, by a Fable design agent. Docs only; no code changed; nothing run (the owner stopped all
simulations: only files, greps and git reads were used); not committed.
Read for it: `PLAN_2026-11-12_LEAGUE.md` §1, §5.A, §5.4, §5.5, §5.7; `ROUND1_READING.md`;
`LOSS_READING_2026-11-13_TAKEOVER.md` §7-§8; `OPEN_ISSUES.md` 75-82; `SEARCH_V2.md` §1-§10; `PLAN.md` §2; and on
`wt/r1-open`: `decision_core/rules.py` (whole), `opening_fork.py` (whole), `runner.py` / `player.py` (docstrings,
cadence), `lab/defence.py` (docstring, `threat_candidates`, `refresh`, the opening rows, `_build`, `_on_result`),
`lab/answers.py`, `lab/offence.py`, `lab/scheduler.py` (docstrings), `economy/moves.py` (docstring),
`fork/forker.py`, `search/value.py::SideRead`.
Marks: **[M]** read in a file, **[E]** estimate, **[A]** assumption (each is in §8 with what tests it).

---

## 0. The method in short

1. At every decision the bot lists its **options** from the real position: wait, every purchase it can pay now,
   every purchase it could pay by a sale, every purchase it could pay inside the look-ahead by waiting ("save
   for X"), every send, power, ability and targeting change.
2. Each option is a **line**: "do this (as soon as the cash allows), then play on by the continuation policy".
   A line is forked on the real position to the end of the next round, once per **scenario**: the natural rounds
   with his current send stream going on, and each rush he can pay for, weighted by how often pros in his
   position send it.
3. Every fork's end state gets **one number**: the probability of winning from it, computed from both sides'
   forward wealth and lives. A line's value is the weighted mean over the scenarios.
4. The bot does the first step of the best line. "Wait" is a line like any other. Next decision, everything is
   chosen again from the new position.
5. There is no opening, emergency, economy or attack mode, no death floor, no reserve, no "first round to
   attack". What is fitted per round is a short list of prices (§4), never a move.

This is a one-step look-ahead over a rollout policy (the continuation). It is a restructuring of what
`RuleCoreV2.decide` chooses with; the forks, labs, scheduler, player and runner stay.

What already exists and is reused [M]: `opening_fork.generate` (options from the position),
`OpeningLinePolicy` (a line: first purchase when the cash covers it, then a greedy continuation; runs in the
fork through `VulnForker.plan_job(..., policy=)`), `DefenceLab._submit_openings / _opening_row` (one fork per
line, the end state `SideRead` read back: cash, uncollected, bank, sell, def_value, income, farm_rate, lives,
dead), `RuleCoreV2._opening_value` (a value of an end state), `threat_candidates` (his affordable rushes with
masses), the self policy (`evaluate.our_policy`, a `ReactionPolicy` that answers a rush inside a fork), the
offence lab's branches on his field, `CoreContext.inflight`. The design generalises the opening rows to every
round and every kind of move, and replaces the value.

---

## 1. The one decision rule

### 1.1 Words

- **Option** `o`: one thing the bot can start now (§1.2). Key = kind + tower spot + path + tier, never an engine id.
- **Line** of `o`: `o`'s actions, each issued at the first tick the cash covers it (enact latency and human gaps
  as `answers._offsets` today), then the continuation policy `pi` (§1.4) to the horizon.
- **Scenario** `s` with weight `w_s` (§1.3). `sum w_s = 1`.
- **Row** `(o, s)`: one fork; holds both sides' end states (`SideRead`) and the purchases the fork made.
- **Value** `V(o) = sum_s w_s x P(end state of row (o, s))`, `P` from §2.

### 1.2 Options: what is generated, from the position alone

One generator, `decision_core/options.py::generate(state, me, gd, loadout, ...)` (grown from
`opening_fork.generate`; `lab.answers.enumerate_answers`, `economy.moves.enumerate_economy_moves` and
`rush.enumerate.enumerate_rushes` become its sources of priced actions and stop being three menus read by three
rules):

| kind | what | funding forms |
|---|---|---|
| `wait` | nothing now; `pi` plays | - |
| `place` | each loadout type (manual-aim towers excluded: CLAUDE.md) at each coverage-distinct spot class of the map side (§4.3) | now / sale / save |
| `up` | the next tier of each standing tower on each legal path, farms and banks included | now / sale / save |
| `target` | a board the bot does not have: a standing or new tower taken to tier t of a path (t up to the top legal tier), bought step by step as the cash comes; this is today's `chain`, `place_chain` and deep rows as one kind, with no depth constant | now / sale / save |
| `sell` | each standing tower sold for its own sake (the cash) | - |
| `eco` | each unlocked bloon send whose income change is above 0 and that is not dominated on (income per dollar, income per second of queue): as a stream "on until the horizon" and as one group | now |
| `rush` | the sends of `enumerate_rushes` at him (sizes, spacing, boost, bait) | now / sale / bank |
| `power` | each power with a use left, at each spot candidate (the route fractions of every lane the scenario's bloons use; no stored point) | - |
| `ability`, `targeting`, `withdraw` | each ready ability; each other targeting mode of each tower; each bank withdrawal | - |

Funding forms. **now**: the cash (less spend in flight, plus proceeds in flight) pays it. **sale**: the cash does
not; one option per sale set from two orders: eco towers first (farms by latest payback, banks last) and defence
towers by lowest sell value; any tower may be sold, a defence tower included (the fork prices what its absence
costs). **save**: the price is above the cash and at most `cash + income x the payouts before the horizon +
bananas the standing farms pay before the horizon`; the line holds the cash until the purchase lands, then `pi`
plays. This is how the $1,200 tower is seen from $1,150 (§2.6).

Pruning, none of it a rule about play:
1. an action the engine refuses on a clone (`answers.apply_answer`) is no option;
2. two options with the same post-apply board signature, power and abilities are one (`answers.board_signature`);
3. spot classes, not pixels (§4.3; instruction 6: small offsets are ignored);
4. an option whose **upper bound** (§3.2) is below the best value already read on this root is not forked. It
   stays in the list; it is forked later if the best falls.
5. No cap by kind, by round or by cost. The only cap is the fork budget, and what it leaves unread is carried
   (§3.4).

### 1.3 Scenarios: what can happen

Built by `lab.defence.threat_candidates` as today [M], with three changes.

1. **Base scenario `nat`**: the natural rounds to the horizon **with his send stream going on**: the sends he
   made in the last `stream_window_ticks` repeated at his rate as far as his cash and income pay (`def-stream`'s
   replay, OPEN_ISSUES 77-78: built, 2x fork cost at a 10-tick retry). His stream is what he is doing, not a
   hypothesis. Weight `w_nat = 1 - sum of the rush weights`.
2. **Rush scenarios**: per horizon (`now`, `+1`, `+2` payouts of his) the rushes his cash interval (and his eco
   sales for the dump rows) can pay, one per family and size class, with the send model's mass for his round,
   income, cash and our lives (`opponent.sends.family_probs`, `size_cdf`, `partition`). A rush he cannot pay is
   not a scenario. The fixed "template rounds" (`PRO_RUSH_ROUNDS` 8 / 13 / 18 / 20 / 23) go: a template rush is a
   rush like any other, with the mass the model gives it in that round.
3. **One mass, spread over the timings.** Today P(death) takes the worst of the three horizons. Here a family's
   mass is split over the horizons by `threat_timing` (fitted, §4; start: equal thirds; the value `"worst"` keeps
   today's reading for comparison). Rows left out by `max_threats` give their mass to the worst kept row of the
   same horizon (as `p_drop` today).

His reactions to our sends are the offence lab's branches on his field (belief types x latency draws + the instant
responder), unchanged; their weights are the scenario weights of a `rush` or `eco` option's his-side rows.

### 1.4 The continuation policy `pi` inside a fork

`decision_core/line_policy.py::LinePolicy` (grown from `OpeningLinePolicy`; plain data, pickled to the workers):

1. **the option's own steps**, each at the first tick the cash covers it; cash is held for them;
2. **reaction**: when sent bloons are on our field or lives fall in the fork, the existing self policy
   (`ReactionPolicy` with the monotone catalogue, powers, abilities, and eco-tower sales while the rush is on the
   field) answers at the bot's real enact latency. It is armed on the fork's board at that tick, not on the root
   board (the limit noted in `lab/defence.py` "the self policy ... may spend the cash the answer already spent"
   must be closed in M3);
3. **economy**: with the cash left, the eco step with the best closed-form gain per dollar by the same forward
   wealth as §2.2 (farm tier, new farm, eco stream), only when that gain is above the price it loses, as
   `_best_eco` does today.

`pi` has no parameter of its own except the measured enact latency and the reaction's trigger (`pi_react_rbe`,
today `emergency_sale_rush_rbe` 60). It is deliberately simple: the decision is the argmax over options **given**
`pi`, so the bot is never worse than `pi` on the model, and every purchase `pi` would make is also an option at
the root, where it is compared by forks. Where the offline search shows the root choice wrong because `pi` plays
the rest badly, `pi` is what is fixed (§4.1 item 6).

Why this removes the "farm sold on a hypothetical rush" defect without a rule: in the rush scenario of `wait`,
`pi` sells the farm when the rush is on the field and holds; in the base scenario it keeps the farm. So `wait`
is at least as good as "sell now" in both, unless reacting is too late to hold, and then selling now is right.
`emergency_sale_needs_rush_on_field` becomes a result, not a switch.

### 1.5 The choice

```
rows of this root -> V(o) for every option with all its stage-1 rows read (§3.3)
best = argmax V(o)                       ties (|dV| < 1e-4): the larger dollar margin D (§2.1), then the key
if best is wait, or V(best) - V(wait) < act_margin(r):  hold        (reason names the best line and its value)
else: enact the first step of best that the cash pays now
      (a `save` line whose step is not payable: hold, reason "saving for X, payable at tick T")
```

One step is enacted, then the position is new and everything is chosen again; the rest of the line is only what
made the step worth it. A `target` or sale-funded line whose first action went out is a transaction: its
remaining actions are pending actions of the position (§5.2).

### 1.6 What replaces each rule

| today | replaced by |
|---|---|
| **R0** opening (stored line, then B1's opening rows, own value, eco-only continuation, spikes by a separate pick, the wait and its spend cap) | lines in every round from tick 0. The spikes are a `power` option. Nothing is "the opening". |
| **R1** which rows may sell what | every tower is sellable in an option; the sale's cost is in the fork (20 % of the price and what the tower did) |
| **R2** survival: the death floor, cash answer, power last, bank withdrawal, farm-sale emergency, "lethal", leak-priced net, B5-B8 filters | the same options valued by `V`. A line in which we die in a scenario scores 0 there; a line that only delays the death scores by §2.5. No floor, no order of funding kinds. |
| **R3** pre-emptive defence (leak trigger, defence-curve share, reserve) | a defence option wins when the lives it keeps over the scenarios are worth more than the wealth it costs |
| **R4** farms (`eco_value` at "end", forced-sale value, re-buy wait) | farm options; a farm that the scenarios force `pi` to sell is worth what the fork's end state says |
| **R5** eco sends (reserve, `early_eco_keep`, not while a rush is out) | `eco` options, valued on both fields like any send |
| **R6 / R7** attacks (round gate, kill fraction, template rounds, forced-spend multiples, boost twin test, one farm-sale rush a round, `rush_until`) | `rush` options valued by his side of `P` (§2.4); our rush in flight is a pending action |
| **R8** powers only when nothing else passes, power gap | `power` options with the fitted worth of a use left (§2.2); the engine's global lock is a legality fact |
| **R9** churn label ban, one targeting change a round, hold-back for rows that predate our action | pending actions in the root (§5.2), sale loss in the value, `act_margin` |
| **R10** no inherited hold readings when the hold fails | staged scenarios (§3.3): what is not forked is bounded, never assumed |

---

## 2. The evaluation

### 2.1 The target and its form

The target is the probability of winning. For an end state `x` of a fork (both sides read at the horizon tick):

```
W_side(x)  = FW_side(x) + LV(lives_side, r)                           dollars
D(x)       = W_me(x) - W_him(x)                                       the dollar margin (logged, printed)
P(x)       = 0                         if we are dead in the fork
           = 1                         if he is dead and we are not
           = 1 / (1 + exp(-D(x) / s_r))  otherwise                    s_r: dollars per logit at round r, fitted
V(o)       = sum_s w_s x P(x of row (o, s))
```

`W` is the ladder verdict's `W = FW + LIFE_PRICE x lives` (PLAN §5.A.2) with the life term made concave, so the
bot is judged by the measure it plays by. `P` adds the two things the dollar form cannot say: death is the loss
of everything, a kill is the win, and a dollar matters less the further ahead or behind we are.

### 2.2 Forward wealth (all real quantities, all in `SideRead`)

```
FW(x) = cash + bananas on the ground + bank balances
      + sell value of the eco towers + sell_modifier x invested dollars of the other towers
      + (income per payout x multiplier x payouts per round + farm_rate x COLLECT_RATE) x N_r
      + sum over powers of uses left x use_worth_r(power)
```

- The first two lines are what the position liquidates to (the engine's sell rule, 0.8 today [M]).
- The third is income to a horizon of `N_r` rounds past the fork's end: `fw_tail_rounds_by_round` (fitted, §4;
  start 5, the ladder's near horizon and `opening_value_rounds` today). Payouts per round from the fork's own
  round clock (ticks of the rounds the fork played / 360), which replaces the constant `opening_round_ticks`.
- The fourth replaces `power_price` (the pros' cash on hand when they used a power, a proxy): a use left is worth
  what a use saves later, fitted from the defence drills (§4).

### 2.3 Lives

```
LV(L, r) = life_price_r x 150 x ln(1 + L)          L = lives at the fork's end
```

The price of one more life at `L` lives is `life_price_r x 150 / (1 + L)`: the core's `life_price x 150 / lives`
of today [M], now integrated, so losing 100 lives costs more than 100 times the first one and the price rises
as lives fall. `life_price_by_round` is the one table the ladder and the core share (PLAN §5.A.5). Lives lost
short of death are never invisible: every life lost in any scenario lowers `V` (the 13 lives of round 1 at
P(death) 0.000 would have cost `13 x life_price` against the price of moving the spikes: nothing).

### 2.4 His side

`W_him` is the same formula on his end state. Three sources:
1. for options that send nothing: his end state of the same fork (his field runs natively in a fork on our
   field); it is nearly equal across such options and matters only through `s_r`;
2. for `eco` and `rush` options: his-field forks (the offence lab's branches). The option's value is
   `sum over branches b of w_b x P(W_me from our-field rows with the send's cash spent and its income added,
   W_him from branch b)`. His lives lost enter by `LV`; his forced spend enters as his `FW` falling (20 % of
   what he had to buy, the farms he sold, the income he did not buy); his death is `P = 1`;
3. [A-SEP] the two fields are forked separately (a forker is on one field [M]), so our-field leaks and his-field
   damage are combined by adding the wealth terms, not by one joint fork.

An eco send and a rush are thus the same kind of thing: cash out, income up or down, his wealth and lives down.
Whether a round is "too early to attack" is whatever the forks say.

### 2.5 Death and kills

- We die in row `(o, s)`: `P = 0`. To order lines that all die in `s`: `P = death_delay_eps x (death tick - root
  tick) / (horizon - root tick)`, `death_delay_eps` 0.01. A later death is worth a little because it is time
  for the next decision and for his own death; this is the one term that is an ordering, not a price, and it is
  named (it is B5's `uncapped_leak` in another form).
- With `P = 0` at death and about 0.5 at an even position, a scenario of weight 0.02 in which we die costs 0.01
  of `V`, which is `0.04 x s_r` dollars. The fixed floor `p_floor` 0.02 is gone: how much risk an economy gain
  is worth is set by `s_r`, fitted from who won (§4).
- Raw fork lives are used. The pro-fitted calibration table (a certain simulated death read as 2-15 %, PLAN
  §5.4.4) is not read. A fitted fork-to-real map (`leak_calibration`, the recalibrator of §5.4) may be put
  between the fork's lives and `LV` later; off = raw.

### 2.6 Defence before lives are lost; cash; waiting

- **Defence already bought** is worth: (a) its sell value in `FW`; (b) the lives it keeps in every scenario,
  each at its weight: a board that holds the pink stream scores higher in that scenario's row before any life is
  lost in the real game; (c) the cash `pi` does not have to spend, and the farms it does not have to sell, in the
  rush scenarios. No dollar floor of defence by round is read (`defence_curve.json` leaves the decision).
- **Cash** is $1 in `FW` and earns nothing. Its extra worth is what `pi` buys with it in the fork: in the base
  scenario an eco step, in a rush scenario the answer. So "how much to hold back" (work list A9) is the outcome
  of comparing "spend now" lines with `wait` over the scenarios; `reserve_by_round` goes. Farms as the reserve
  (A8) are the same computation with the sale loss charged.
- **Waiting for a better purchase.** With $1,150 and a $1,200 tower: the `save` option "tower X when payable" is
  generated because `1,200 <= 1,150 + income x payouts before the horizon`. Its fork holds the cash (leaking what
  the natural round leaks meanwhile), buys X at the payout, then `pi`. Beside it are "two Glue Gunners now, then
  `pi`" and `wait`. All three are scored by `V` on the same horizon. If saving wins, the bot holds with the
  reason "saving for X". Nothing limits how far ahead a `save` may look except the fork horizon.
- **The horizon** of every fork of a root in round k: the tick round k+2 starts in that fork (the fork stops on
  `StopWhen(round_reached=k+2)`, cap `line_horizon_cap_ticks`), the window of the offline search (SEARCH_V2 §9)
  and of the verdict. `line_horizon_rounds` = 2 is a named parameter. What lies past it is in `FW`'s tail for
  income and is **not** valued for defence, except by §3.3 item 4 (the finalists are forked one round further).

### 2.7 Derived, fitted

| quantity | status |
|---|---|
| cash, bananas, banks, sell values, income, farm rate, lives, his the same, the round clock, sale loss | read from the fork; engine facts |
| payouts per round, the save window, the death ordering's span | derived from the fork |
| `life_price_by_round`, `fw_tail_rounds_by_round`, `s_r` (`win_scale_by_round`), `use_worth_by_round`, `threat_timing`, the send model's masses, `act_margin_by_round`, `pi_react_rbe`, `death_delay_eps`, `leak_calibration` | fitted, §4 |

---

## 3. Real time

### 3.1 Budget

Today [M]: a decision every 60 ticks (`PERIOD_TICKS`; 120 from round 25), the labs get `lab_budget_s` 1 s per
decision headless or their own thread live, about 40 forks a decision on the fast tier, an ANSWER row costs 13
forks (12 threats + natural), a re-base at least every 300 ticks. A line fork to the start of round k+2 is
2,000-3,000 ticks: about 10 ms in round 1 [M: 3.3 µs a tick], more later [E].

The budget stays counted in forks (so a fast game replays exactly from its seed): `fork_budget` per decision by
tier (40 fast; the full tier's number unchanged).

### 3.2 Order: by the evaluation's own upper bound

For option `o` on a root where `wait`'s rows are read:

```
UB(o) = sum_s w_s x P( D_wait,s + dFW_max(o) + lives_back_s(o) )
dFW_max(o)     = closed form: the most forward wealth o can add by the horizon with no leak
                 (eco: income or farm rate it adds x the payouts / rounds left + tail, less its price, plus its
                 sell value; defence: -(1 - sell modifier) x price; a sale: -(what the tower pays to the tail))
lives_back_s(o) = LV(lives at the root) - LV(lives of wait's row s) for an option that adds defence or a power
                 (it cannot save more lives than wait lost), else 0
```

for sends, plus the closed-form most it can take from him (his whole `LV` at the lives the rush's RBE could
take). `UB` is the same `P` on an optimistic end state, so the order needs no stored list of moves and no
priority by kind. It is admissible for options that add (monotone, [A-MONO] as SEARCH_V2 A-D2); for options that
sell defence it is an estimate and they are never pruned by it, only ordered.

Order of forking on a root: `wait` first (its rows are also the hold the log prints); then the options by
`UB` descending; an option whose `UB` is below the best `V` read is skipped (§1.2 item 4).

### 3.3 Depth by widening

1. **Stage 1** per option: the base scenario and the one rush scenario with the largest `w_s x (P of wait's base
   row - P of wait's row s)` (where `wait` loses most): 2 forks. Unread scenarios count at their bound (the
   `UB` term of that scenario) for ordering and at **wait's row plus the option's closed-form `dFW`** for the
   choice [A-STAGE]; an option is choosable after stage 1.
2. **Stage 2**: the best three by stage-1 value get their remaining scenarios, largest weight x loss first.
3. An option that adds defence only, in a scenario where `wait` loses no life and `pi` buys nothing: its row is
   wait's row with the price moved from cash to board (no fork). This is today's inheritance, kept, counted in
   the log (`inherited`).
4. **Stage 3**, only when forks are left: the best two are forked to the start of round k+3 in the base scenario
   (the end board's hold of the next round, measured, not assumed). This is where a purchase that pays after the
   horizon is seen.
5. With 40 forks: `wait` 1 + up to 4 scenarios = 5; stage 1 for 12 options = 24; stage 2 for 3 options x up to
   3 scenarios = 9; 2 left. A root usually lives 300 ticks = 5 decisions = 200 forks [E].

### 3.4 Reuse, and the end of the budget

- **Same root** (the DefenceLab generation: same round, board, lives step, his board; cash within its step
  [M: `_defence_sigs`]): rows are kept; the next decision continues the queue where it stopped.
- **New root**: rows of the old root are never compared with rows of the new one (B8 stays, as a fact about
  data). They are used for **order only**: the previous root's best options and its unread options go to the
  head of the new queue, then the rest by `UB`. A new root no longer restarts cheapest-first.
- **Budget ends before the options do**: the choice of §1.5 is made among the options read on this root. The
  unread ones stay queued and are logged as `unread: n, best unread UB: v`. If the best unread `UB` is above the
  best read `V` and the best read option would spend cash, the log flags `acted_before_read` (a scanner class,
  so the cost of a short budget is counted, not guessed).
- **No row of this root yet** (only `wait` is back, or not even that): hold. It is the same as today's
  `rows_pending`, without a spend cap.
- Finished rows are published as they land (as today); a decision never waits for a fork.

---

## 4. What is learned per round, without a table of moves

### 4.1 The fitted parameters (file: the version's parameter file, `params["value"]`)

| name | meaning | fitted from | held-out test |
|---|---|---|---|
| `life_price_by_round` | dollars per life at 150 lives, by round | (1) the search's Pareto set of final lines (SEARCH_V2 §6.1): for each seat the range of prices at which `argmax FW + LV` is the line that is ahead N rounds later; the median per round. (2) the defence drills: dollars of the cheapest holding defence per life saved. (3) records as a cross-check (ROUND1_READING §4a) | the bot's choice equals the search's on the held-out fifth of matches (X2, X5) |
| `fw_tail_rounds_by_round` | rounds of income counted past the fork | the search with `LOOK_ROUNDS` 2 against 3: the N at which the 2-round choice equals the 3-round choice most often | same |
| `win_scale_by_round` (`s_r`) | dollars of margin per logit of winning | logistic fit of the winner on `D` at the start of each round over the ZOMG records (31 matches: one number per round band, smoothed); later refitted on league games | predicted against real winners on held-out matches; the league report's forecast-honesty line |
| `threat masses` | his rush families and sizes by his round, income, cash and our lives | the send model, refitted on the ZOMG pool only (it exists; PLAN §5.3 item 5 lists it for ZOMG refit) | log-likelihood of the held-out matches' real sends |
| `threat_timing` | split of a family's mass over `now / +1 / +2` | the same recordings: when in his payout cycle rushes start | same |
| `use_worth_by_round[power]` | dollars a power use left is worth | defence drills: the mean over later rounds' drills of the wealth and lives the power saved against the next-best answer | drill scores with the power priced on held-out rushes |
| `act_margin_by_round` | the least gain in `V` that moves the bot | the spread of `V(o) - V(wait)` between two adjacent roots with no event between them, from stored decision logs (it is the noise of the measurement) | scanner: "row chosen twice", "sale without purchase" counts |
| `pi_react_rbe`, enact latency | when `pi` reacts in a fork, how fast | the latency is measured from the live player; the trigger from the defence drills' `react` timing | drills: "late" count |
| `leak_calibration` (optional) | fork lives lost -> real lives lost | ladder and drill games (truth known) | held-out fold (PLAN §5.4.4) |

How the three kinds of defect of PLAN §5.A.7 map: the live choice differs from the unlimited search and the
search's move **was read and valued lower**: the evaluation's parameters above are refitted (or `pi` is fixed if
the fork played the rest wrong); it **was never generated**: `options.generate` is fixed; it was generated and
**not read in the budget**: `UB` or the staging is fixed. A pro's move is never added as a candidate.

### 4.2 What the bot will not have

No file of moves, spots, openings, answers, sends or timings that the decision reads. Stored tables read by the
decision code today, and what takes their place:

| file (as found by grep on `wt/r1-open`; contents not all read) | used by | fate | the same information comes from |
|---|---|---|---|
| `loadout/plans/pro/<map>/<key>.json` (one stored pro line per map and loadout) | `opening.opening_plan`, `loadout/prolines.py` | removed as a source; archived | lines from `options.generate`, chosen by fork |
| `decision_core/opening_lines.json`, `tools/build_opening_lines.py` | check only since B1 | kept as a check: "does the generator cover what pros played" | - |
| `decision_core/spike_points.json` | spike spots | removed as a source; kept as a check | route fractions of every lane the scenario's bloons use, each a `power` option; the fork picks |
| `maps_ai/book_pro.json` (`placement.pro_spot`) | place rows, `opening_fork.place_spot("pro")` | removed as a source; kept as a check | coverage-distinct spot classes computed from the route (§4.3) |
| `search/defence_curve.json` (pros' p50 defence value by round) | R3's trigger | leaves the decision; stays in the scorecard | the scenarios' leaks |
| `economy/income_curve.json` (`eco_send`: the round's modal eco send) | `eco.chain` | leaves the decision; scorecard only | every unlocked send, by income per dollar and queue time |
| `economy/farm_curve.json`, `tower_count_curve.json` | curves / priors | scorecard only | - |
| `rush/powers.py` tables (`purchase_threshold`, `schedule_round`: pros' cash and rounds of power use) | `answers.power_price` | removed | `use_worth_by_round`, fitted from drills |
| `answers.TARGETING_PRIORS` | targeting rows | removed | every targeting mode is an option; free, forked |
| `opponent/sends.PRO_RUSH_ROUNDS` + `template_rushes` | THREAT rows and R6's template rounds | removed as rounds; the plans stay as rush shapes in the enumeration | the send model's masses by round |
| `rules.reserve_by_round` (pro winners' median lowest cash) | R3-R6 | removed | §2.6 |
| the send model's cells, the reacting seat's fit, the belief's defender types | scenarios and his reactions | **kept**: these are models of the opponent fitted from recordings, not our moves | - |
| `lab/calibration_tables.json`, `search/calibration.json` | P(death), P(kill) | not read by the new value; archived when M4 / M5 are promoted | raw fork outcomes, `leak_calibration` |

### 4.3 Spots from the map

SEARCH_V2 §5 without the pro book as a source: per (map side, tower type) the planner's valid grid points, each
with its coverage signature (which route samples are in range; for aircraft the pattern's samples); classes by
Jaccard similarity `SPOT_JACCARD` 0.80; kept classes by covered length, at most `N_SPOTS` 4, plus one class per
lane end (early / late on the track). Eco towers: the farm spot next to the last farm. Computed once per map side
at match start (no file needed; a cache under `game_data/` is allowed since it is a pure function of the map).
The pros' recorded spots are used by a check tool only: every pro spot must fall in a kept class, else the class
rule is fixed.

---

## 5. Reactivity and thrash

### 5.1 When the decision is re-made

1. Every decision period (60 ticks), as today.
2. At once on an event (the player's `act(obs, urgent=True)` path exists): a send of his appears in our queue or
   on our field (B7); a life is lost; one of our actions lands or is refused; a round starts; his board changes.
3. An event also re-bases the lab at once when it changes what the forks would play (his send, our landed action,
   a refused action); the 300-tick re-base stays only as the upper bound for a quiet board. The rule "no re-base
   while the hold row has not landed" stays (it is about finishing one read) with the exception widened from
   "lives fall" to "his send appeared".

### 5.2 Pending actions are part of the position

`CoreContext.inflight` (enact-fix) already carries the in-flight rows' pending spend, proceeds, (tower, path)
pairs and sales [M]. Change: the lab's root for every fork is **the state plus the pending actions**, submitted
in each fork at their due ticks (`plan_job(ours=pending + option actions, ...)`), and the options are generated
on the board as it will be (cash less pending spend plus pending proceeds; a tower being sold is gone; a tier
being bought is there). Consequences, with no lock:

- the purchase in flight is already in `wait`'s rows, so choosing it again adds nothing (its option is a second
  copy, which the engine refuses or which is worth less): "the same row chosen twice" cannot score;
- a sale whose purchase is still due is followed by that purchase in every fork, so the labs do not read "sale
  without purchase, death again" (the DUEKEUL three-farm defect);
- our rush in flight is on his field in the his-side forks, so a second rush is valued on top of it.

The transaction itself stays: once the first action of a multi-action step went out, the player completes it
(`inflight_guard`'s completion, not its row filters).

### 5.3 Thrash without locks

- **Selling then re-buying** costs 20 % of the price each way; it is in `FW`. A sell-and-rebuy that wins anyway
  (A6: an ability reset, an upgrade path change) is allowed, because it is then right.
- **Flip-flopping between near-equal options**: `act_margin_by_round` (fitted as the measurement's noise, §4.1).
  It is a named parameter because it is a rule (hysteresis), with 0 = off.
- **A `save` line abandoned and resumed**: nothing is lost by it; cash was only held.
- **One step per decision** and a decision per event: two answers in a row are two decisions 1-60 ticks apart.
- The scanner's classes (`row chosen twice`, `sale without purchase`, `sell and re-buy`) stay as the measure.

---

## 6. Migration

Each step is one Opus brief in one worktree from `r1-open`, is submitted as a challenger with one switch
(`params["core"]["method"]` plus the step's own switch), leaves a working bot with the switch on or off, and
after the league promotes it the old branch of the code moves to `archive/rule_core_v2/` (archived, not deleted).
The smoke check (`tools/smoke.py`) plays a game, so under the owner's stop it is run by the coordinator when the
stop is lifted, not by the agent. "Offline check" = no game is played.

### M1. Lines in every round with one value: the opening is no longer a mode

- **Build.** New `decision_core/value.py`: `ValueParams` (the parameters of §4.1 with today's values:
  `life_price_by_round ((1, 20.0),)`, `fw_tail_rounds_by_round ((1, 5),)`, `win_scale_by_round` unset = dollar
  margin only), `forward_wealth(read, gd, rounds_played_ticks, p)`, `lives_value(L, rnd, p)`,
  `side_wealth`, `margin(ours, his, ...)`. `opening_fork.py` -> `decision_core/options.py` + `line_policy.py`
  (`git mv` + edits): `generate` gains the `save` form (limit = cash + income x payouts to the horizon + farm
  bananas), the `target` kind (tiers of a new or standing tower as steps of one line), farms' and defence
  towers' tiers alike, every loadout type; `LinePolicy` = `OpeningLinePolicy` with a list of first steps.
  `lab/defence.py`: `_submit_openings / _opening_job / _opening_row` -> `_submit_lines / _line_job / _line_row`,
  on every root in every round, horizon = `StopWhen(round_reached = rnd + 2)` with a tick cap, the row keeps
  both sides' `SideRead` and the fork's round ticks. `rules.py`: the R0 block (l.1184-1264), R3 (l.1280-1332)
  and R4 (l.1334-1383) are replaced by one block "L: the best line by `value.margin`" (hold while saving; hold
  when `wait` is best); `_opening_by_fork`, `_opening_next`, `_opening_value`, `_spike_row`, `_forced_sale_value`,
  `_opening_spend_cap`, `opening_limit`, `opening_open` go. Spikes: the `power` rows of the answers enter the
  line list as options (one per route fraction per lane).
- **Still rules after M1**: R2 above the block (unchanged), R5 and R6 / R7 below it.
- **Parameters removed**: `opening_rounds`, `opening_by_fork`, `opening_candidates_max`, `opening_wait_ticks`,
  `opening_value_rounds`, `opening_fork_ticks`, `opening_round_ticks`, `opening_delay_max_ticks`,
  `opening_rebuys_sold`, `spikes_by_fork`, `spike_rows_max`, `farm_value_to_forced_sale`,
  `no_farm_rebuy_after_emergency_sale`, `defence_floor_share`, `defence_floor_share_v1`, `r3_leak_trigger`,
  `eco_horizon`, `seed`'s spike draws (`spike_draws`), and on other branches `opening_waits_for_tiers`,
  `opening_tiers_wait_ticks`. **Remain**: `spike_jitter_px` (human shape), `line_rows_max` (a budget, to go in
  M2), `line_horizon_rounds`, `line_horizon_cap_ticks`.
- **Fixes the two-Glue opening**: the $1,200 Heli is a `save` option at $650 (it is payable inside the horizon);
  the fork runs through round 2, where a board that pops nothing loses the natural round's lives at `LV`.
- **Offline check.** (a) Review: no `rnd <=` test and no reference to `opening` left in `decide`. (b)
  `value.margin` on the stored end-of-round numbers of `game_data/league/ladder/enact-fix-f76536a-44136fa3/own/r1/`
  (`verdict_r1.json`, the `.ladder.json` snapshots: lives, cash, liquid, farm rate, defence value, for the bot and
  P) must order bot against P as the table's `W` does at `ln`'s local slope; a tool `tools/value_check.py` reads
  them (needs the snapshot fields to be the `SideRead` ones: to confirm when reading the files; not confirmed
  here). (c) The stored opening rows in the round-1 decision logs (`*.jsonl.gz`, rows of kind `opening`) re-valued
  by `value.margin`: for each logged decision print the old choice and the new one; the Glue-Glue games must
  flip wherever a popping tower's row is in the log. **Needs games**: ladder round 1 and 2 on all seats.

### M2. The search control: bound order, staging, carry-over, pending actions in the root, end states logged

- **Build.** `value.upper_bound(option, wait_rows, ...)`. `DefenceLab`: line jobs queued by `UB` (replaces
  cost-descending and `line_rows_max`), the stage counter per option, the carry of the previous generation's best
  and unread keys to the head of the new queue (extends `_urgent_seen`), the skip of options whose `UB` is below
  the best read. `player.py` / `runner.py`: the pending actions of `_inflight_view` are handed to
  `DefenceLab.refresh(pending=...)`; `_line_job` and `_build` put them in every fork; `options.generate` runs on
  the board they leave; re-base at once on his send / our landed or refused action. Decision log: every line row
  with both `SideRead`s, its scenario key, weight, stage, `UB`, and `unread` counts.
- **Parameters removed**: `line_rows_max`, `churn_ticks` and `max_holdback_ticks` for the line block (still read
  by R2 / R5 / R6 until those go), `inflight_no_new_sales`, `inflight_hold_cancels`. **Added**:
  `act_margin_by_round` (0), `fork_budget` per tier.
- **Offline check.** Review of the bound against §3.2 by hand on three stored rows; a replay tool
  (`tools/value_replay.py`) that takes a stored decision log, re-orders its rows by `UB` and prints at which fork
  count the logged best row would have been read (must be within the budget in the logs of the six takeover
  deaths, where cheapest-first never reached it). **Needs games**: the scanner's `row chosen twice`, `sale
  without purchase`, `acted_before_read` on ladder games.

### M3. Scenarios in the line forks; the continuation reacts

- **Build.** `_line_job` makes one fork per (option, scenario) by the staging of §3.3: the base scenario with his
  stream (`def-stream`'s code merged), the rush scenarios of `threat_candidates` with `threat_timing`;
  `LinePolicy` gains the reaction (the self policy armed on the fork's board at the tick it fires) and the eco
  stream; `value.line_value` = the weighted mean; `P` with `win_scale_by_round` once fitted (until then the
  weighted dollar margin with death = minus the root's `W`, named `death_as_dollars`, so the step does not wait
  for the fit).
- **Parameters removed**: `inherit_on_fail` (R10), `PRO_RUSH_ROUNDS` in the THREAT rows. **Added**:
  `threat_timing`, `stream_window_ticks`, `pi_react_rbe`, `death_delay_eps`.
- **Offline check.** Review; the stored ANSWER rows of the takeover and league logs (each holds `per_threat`
  lives and the masses [M: `expected_leak` reads them]) re-valued as lines without the wealth part: for the nine
  read deaths (LOSS_READING §7-§8) the tool prints which row the lives part of `V` prefers at each logged
  decision; expected: the pro's answer where it was on the table (DUEKDAF's Heli swap, DUDOLLS's Dart step).
  **Needs games**: everything about `pi`'s reaction inside forks (never run in an option's fork with the
  option's spend taken into account).

### M4. R2 is removed: answers are options

- **Build.** `enumerate_answers`' rows (upgrade, chain, place, place_chain, deep, targeting, ability, power,
  sell_fund with farm and defence sales, compound) become sources of `options.generate`; the ANSWER table keeps
  only `wait` (logged as `hold` for the tools) and the line rows; `decide` loses l.928-1182. The P(death)
  calibration is no longer read by the core (`p_death_of` stays for the report's forecast-honesty line).
- **Parameters removed**: `p_floor`, `min_answer_forks`, `falling_window_ticks`, `prefer_window`,
  `power_gap_ticks`, `leak_priced_defence`, `life_price` (flat), `lethal_p_band`, `min_leak_drop`,
  `keep_passing_rows`, `same_root_rows_only` (now a fact of the row store), `uncapped_leak`, `delay_net_min`,
  `swap_defence_sells`, `swap_min_x`, `emergency_sells_recent_farms`, `emergency_sale_needs_rush_on_field`,
  `emergency_sale_rush_rbe` (lives on as `pi_react_rbe`), `inflight_guard`'s row filters, `reserve_by_round`
  for defence, `CATEGORY_NAMES` preference; and on other branches `eco_leak_gate`, `lethal_idle_ticks`,
  `lethal_save_ticks`; in the lab `urgent_order`, `URGENT_FREE_ROWS`, `ANSWER_FORKS_MIN`, `ANSWER_CASH_TRIGGER`,
  `DEEP_MAX_TIERS`, `DEEP_MAX_ROWS`, `DEEP_SECOND_PATH`, `DEEP_MAX_SWAP_ROWS`, `MAX_ANSWERS`.
- **Offline check.** Review that no branch of `decide` reads a P(death); the M3 replay tool on all 70 logged
  ans-order games: count of decisions where the hold failed, cash was at least $500 and the new choice is `wait`
  (the "cash idle to the death" class; must be explained case by case or be 0). **Needs games**: the ladder's
  defence drills (L6) and the takeover set.

### M5. Sends are options: R5, R6, R7 are removed

- **Build.** `eco` and `rush` options from `economy.moves` (every unlocked send, not the round's modal one) and
  the offence lab's rows; `value` reads his side from the branches (`W_him`, his death); the two fields combined
  by §2.4; our rush in flight is a pending action in his-side forks. `_attack`, the R5 loop, `rush_actions`'
  gates go; the offence lab keeps its enumeration and branches and takes its fork order from `UB`.
- **Parameters removed**: `min_attack_round`, `kill_frac`, `template_frac`, `template_forced_x`,
  `boost_forced_x`, `boost_forced_min`, `farm_sale_rush_per_round`, `rush_field_ticks`, `early_eco_round`,
  `early_eco_keep`, `min_rush_forks`, `reserve_by_round`, `churn_ticks`, `max_holdback_ticks`, the
  `_V2Memory` fields `attack_round`, `rush_until`, `farm_sale_rush`, `acted`, `touched`, `targeted`.
- **Offline check.** Review; stored RUSH rows (branches with his lives lost, forced spend, death [M]) re-valued:
  the list of logged decisions where a send's `V` beats the logged choice, by round (shows at once whether
  rounds 1-5 produce attacks and on what evidence). **Needs games**: attack drills (L7) under the reacting seat
  in trusted bands only (rounds 1-5 today, OPEN_ISSUES 75).

### M6. The fit: parameters from the search and the drills, tested held out

- **Build.** `tools/fit_value.py`: reads the search outputs (the Pareto sets `F`, S4 of SEARCH_V2), the drill
  results and the stored decision logs with end states (from M2); fits §4.1's table; writes the version's
  parameter file; prints fitted against held-out agreement with the search per round. `ladder.py` reads the same
  `life_price_by_round` and prints `P` beside `W`.
- **Offline check.** The fit on stored files is itself offline once search outputs exist. **Needs** the search
  (S1-S7) and drills (S9) to have run.

### M7. The stored tables leave the decision; spots from the route

- **Build.** §4.2 and §4.3: `maps_ai/placement` gains `spot_classes(env, type)`; `pro_spot` and `plans/pro` are
  no longer imported by `decision_core`, `lab` or `economy.moves`; a check tool `tools/generator_check.py` reports
  every pro placement, opening and spike point of the pool that no generated option covers; the files move to
  `archive/stored_lines/` or stay as inputs of that tool only.
- **Offline check.** The check tool's report (no game): coverage of the pool's recorded placements by the spot
  classes, per map. A grep that no decision module opens the listed files. **Needs games**: ladder diff (rounds
  passed must not move).

Order and why: M1 first (the opening mode and its value go; smallest change that uses what `r1-open` built); M2
before M3 because scenarios multiply the forks and need the order and the pending-action root first; M3 before M4
because R2 may only go when lines see rushes; M5 last of the rules because kills are trusted in rounds 1-5 only;
M6 runs beside M3-M5 as soon as S-briefs deliver; M7 can run beside M2.

---

## 7. What in the owner's instructions is interpreted or not met

1. **"Optimal".** Not provable for a real-time bot. Interpreted as: on the modelled moves, at the live budget,
   the bot's choice equals the unlimited search's on drilled and held-out positions (exit numbers X2, X5), and
   every difference is traced to generation, evaluation or order.
2. **"Better than every ZOMG recording of a pro in the same seat."** The design aims the value at the verdict's
   own measure; it cannot guarantee the result. Where the loadouts differ the comparison is partly loadout
   (ROUND1_READING §4 point 5).
3. **"Never a table."** Fitted numbers by round remain (`life_price_by_round` and the others of §4.1), and the
   send model is a table of what opponents do. I read the owner's rule as "no table of the bot's moves"; prices
   and the opponent model are what "learned strategies per round" are stored as. To confirm (Q1).
4. **"Baked into the decision core" (instruction 2) against "pros' moves first in the queue" (PLAN §2: "first-in
   -queue candidates").** PLAN §5.A.8 forbids feeding a pro's move as a candidate; this design follows §5.A.8:
   order comes only from the bound.
5. **CLAUDE.md "no new decision architecture".** Read as: same table stack, labs, forks, player; the core's
   choice is rebuilt in steps, each a challenger. New files are `value.py`, `options.py`, `line_policy.py` (two
   of them renamed from `opening_fork.py`).
6. **CLAUDE.md "every constant stays a named parameter with an off value".** Kept during each step; after
   promotion the old branch is archived, otherwise the ladder of rules never goes.
7. **PLAN.md §2 P1 "safety is a constraint, not a value term".** Not kept: death is `P = 0` inside an
   expectation. Reason: the floor made lives short of death invisible and "nothing passes" idle. To confirm (Q2).
8. **Some lives for more farm upgrades**: met by `LV` and the fitted price; no veto on lives.

## 8. Assumptions, risks, never-run paths

| id | assumption or risk | effect if wrong | test |
|---|---|---|---|
| A-PI | the choice is only as good as `pi` plays the rest; `pi`'s reaction inside an option's fork has never run with the option's spend applied | lines mis-valued, e.g. `wait` over-valued because `pi` reacts better in the fork than the bot does live | M3 games; scanner class "lives lost while `wait` was chosen"; drill "late" |
| A-SEP | our field and his field are valued by separate forks and added | a send that changes what he sends back is mis-valued | attack drills under the reacting seat |
| A-MONO | more defence never leaks more (bound, inheritance) | a good option pruned | `MONO_CHECK` of SEARCH_V2 on the live rows: 5 % of pruned options forked anyway offline |
| A-STAGE | an unread scenario is taken at `wait`'s row plus the closed-form wealth change | an option chosen after stage 1 that fails in a rush scenario | log `stage` of the chosen row; scanner class "chosen at stage 1, lives lost to an unread scenario" |
| A-HOR | two rounds of fork plus an income tail is enough | defence that pays in round k+3 never bought; farms over-bought | stage 3; the fit of `fw_tail_rounds`; SEARCH_V2 §9 "longer play" flags |
| A-W | his rushes follow the pros' send model in his cell; masses from 31 matches | wrong reserve: too much defence or too little | held-out likelihood; the reacting seats' real sends in ladder games |
| A-S | `s_r` from 31 pro-against-pro matches is a usable scale for the bot's games | risk appetite wrong (too many or too few lives traded) | refit on league games; forecast honesty |
| R-COST | forks per decision: a root with 40 options x 2 stage-1 forks is 80 forks before any stage 2; later rounds' forks are slower | choices made on few rows | `unread` counts in the log; the profile tool |
| R-NOISE | values of adjacent roots differ by fork noise; `act_margin` unfitted at first | flip-flops, or needed actions held back | scanner counts; the fit of §4.1 |
| R-DEAD | when every line dies in a scenario the order is by death tick only | cash idle to the death could return in that scenario | M4's offline count of "`wait` chosen with cash >= $500 and the hold failing" |
| R-FIT | `life_price` and `fw_tail` are fitted against a search that is itself not built (SEARCH_V2 is a design) | parameters stay at today's guesses | the table prints every count beside the price at which it flips (as now) |
| R-LOG | the offline checks assume stored logs hold what §6 names (opening rows with end states, `per_threat` lives, branches) | a check cannot be made offline | first action of each brief: read one log and confirm, else say so |
| R-SMOKE | the smoke check plays a game; under the stop no step can be smoke-checked by its builder | a step merged unrun | the coordinator runs smoke when the stop is lifted; nothing is promoted before |

Not read for this design (so not verified): `lab/defence.py` `_answer_row`, `_strong_order`, `_promote`;
`answers.enumerate_answers` body; `offence.py` body; `player._decide` and `_enact` bodies; `opening.py`;
`fork/vulnfinder.run_plan` beyond its signature; the JSON files of §4.2; the ladder's stored file formats; the
branches `leak-gate`, `ans-all` (their fields are named from OPEN_ISSUES 79-81). Line numbers are `wt/r1-open`.

## 9. Questions for the owner

1. Are fitted **prices by round** (a life's price, the income horizon, the win scale) and the **opponent send
   model** allowed to stay as stored numbers, with "no table" meaning no stored moves, spots or openings of ours?
2. May the fixed 2 % death floor go, so that death risk is weighed against economy inside one win probability
   (§2.5), or must a hard floor stay on top as a named parameter?
3. May any tower be sold in an option (a defence tower too), with only the fork deciding, or are defence sales
   to stay forbidden outside a named switch?
4. Attacks from round 1 when the forks value them: allowed, given that kills are trusted by the simulator only
   in rounds 1-5 today?
5. Should the pros' spots stay as extra spot candidates (SEARCH_V2 §5 has them first) or only as a check (§4.3)?

## 10. M8: the chosen line is followed (coordinator's decision, 2026-11-13, after M1-M7 ran)

What the build showed (OPEN_ISSUES 97, 103): every root re-read every option from nothing; rows could rarely be
carried to the next root because the fork's continuation acted where the live bot did not; the fork and the live
bot diverged (lives predicted against lives lost, both directions); free options (targeting, rushes) were
re-chosen at consecutive roots. One cause: the bot values a line whose continuation is one policy and then plays
another, deciding afresh a few ticks later.

Rule. The decision is a **line** (the option's steps plus the continuation's actions in the fork that valued it,
with their ticks and what each waits for: cash, a round start, a bloon class in range). The bot **follows the
chosen line**: its next due step is enacted when its condition holds, with no new decision. The live position is
compared with the line's fork at every tick (lives, cash within a tolerance, his sends on our field and in
flight, our towers, the round).

A new decision is made only on a **trigger**:
1. his send, power or build that the line's scenarios did not contain (any growth of his send counter outside the
   forked stream; a power on our field);
2. the live position leaves the fork: a life lost that the fork did not lose, cash off by more than the tolerance,
   a refused or late action of ours;
3. the line ends (its horizon), or a step's condition cannot be met;
4. a round start (new information: his board, the eco state);
5. the background reader finds a line whose value beats the followed line's remaining value by the act margin.

Between triggers the fork budget goes to the **background reader**: it keeps reading the alternatives from the
current followed position in order of expected value (rows stay valid because the live bot is on the fork they
were read against), so reading completes over quiet time, and item 5 lets a better line replace the plan.
At a trigger the bot is never without recourse: the reaction policy acts at once on the real position (as now),
and the new root reads with the deadline rule (`read_hold_pdeath`).

Consequences: parity holds by construction on quiet boards (the live bot plays the fork's actions); the
`read_hold_roots` cap, the carry key and the re-choice of free options fall away (kept dormant behind switches);
stored lines from the search and the drills are followed the same way, as lines, beside the generated ones.
Switch: `follow_line` (default on once it has run; off = M7 behaviour). Named parameters: the cash tolerance, the
act margin of item 5, the tick tolerance of a step.

## 11. M9: his side acts in our line forks (coordinator's decision, 2026-11-13)

Found (OPEN_ISSUES 110): in a line fork his board is static: he buys nothing and reacts to nothing while his
income piles up, so our sends kill him in the forecast (dead at t11635 with $5,300 unspent) where the live
opponent spent the money and held 142 lives. Every send's value and every kill read from such a fork is wrong.

Rule. In every line fork his field is played by a policy, with his real cash, loadout and board:
1. his fitted defender type (`OpponentPolicy`, the pro-fitted types) where it triggers;
2. otherwise the **mirror**: the same reaction policy the bot uses for itself, triggered by leaks on his field
   (eco waves included) at the same threshold, buying from his loadout with his cash;
3. between reactions his cash follows his recorded-type economy line (farms / eco as his type does), so he does
   not sit on unspent income.
The mirror is the conservative reading: an opponent who defends as well as we would. A kill is credited only
when it survives the mirror (the owner's doctrine: guaranteed kills only); a send's take is what gets through
the mirror plus the cash the mirror made him spend.
Switch `line_his_policy`: "static" (today), "typed", "mirror", "typed+mirror" (default once it has run).
The drills and the fit (M6) measure how far the mirror is from the recorded opponents; until then it is a named
assumption [A-HIS].

## Appendix A. Named parameters added since M1 (round 6)

Every named parameter the migration added (``RuleCoreV2`` fields unless named otherwise), its default, what it does,
and whether its value is fitted or a placeholder. None is fitted yet (M6 has not run): every number below is a
starting value; a switch is a behaviour kept on or off by its default.

| Parameter | Default | What it does | Status |
|---|---|---|---|
| `lines_decide` | True | L: every root forks a line per generated option and the wait line; the best line decides (M1) | switch |
| `line_rows_max` | 16 | M1's cap of option rows per root (unused once `lines_bound_order` is on) | placeholder |
| `line_horizon_rounds` | 2 | a line fork ends at the start of round `rnd + this` | placeholder |
| `line_horizon_cap_ticks` | 6000 | a line fork's tick cap | placeholder |
| `life_price_by_round` | ((1, 20.0),) | dollars per life at 150 lives, by round (`value.lives_value`) | placeholder |
| `fw_tail_rounds_by_round` | ((1, 5.0),) | rounds of income counted past a fork's end | placeholder |
| `win_scale_by_round` | () | dollars per logit of winning; () = values stay in dollars | placeholder (unset) |
| `use_worth_by_round` | () | a power use's worth; () = the cheapest non-eco tower's price (`use_worth_cheapest_tower`) | placeholder |
| `use_worth_cheapest_tower` | True | a power use is worth the cheapest non-eco tower of the loadout while `use_worth_by_round` is unset | switch |
| `death_delay_eps` | 0.01 | the ordering of dying rows: a later death worth this x the share lived | placeholder |
| `death_floor` | None | the hard death floor as a switch (None = off) | switch |
| `rebase_on_send_min_ticks` | 0 | a new send of his re-bases the DefenceLab at most this often | placeholder |
| `no_pregame_power` | True | no power in round 0 unless wait leaks before our first payout | switch |
| `lines_bound_order` | True | M2: the root reads by the bound / expected value and prunes by the bound | switch |
| `act_margin_by_round` | ((1, 0.0),) | the least gain over wait that moves the bot (V units: dollars while the win scale is unset) | placeholder |
| `lines_scenarios` | True | M3: the line forks play his rushes as scenarios beside the natural rounds | switch |
| `lines_scenarios_from_round` | 3 | the line scenarios (M3), the answers as options (M4) and the live reaction apply from this round on; before it the core behaves as with `lines_scenarios` False, and (with `lines_decide` and `lines_scenarios` on) the hold forecast's P(death), the same scenario reading, is off as well: R2 does not act (flag `r2_off_before_scen_round`), the reserve is the schedule alone (`reserve_by_round`) and the hold's P(death) is no reading deadline in L (`read_hold_pdeath`); L decides (0 or 1: from the start) | fitted on round 1 (ladder), placeholder for later rounds |
| `threat_timing` | "equal" | how a scenario family's mass is split over the horizons (`value.scenario_weights`) | switch |
| `stream_window_ticks` | 600 | his last sends of this window replayed in the line forks | placeholder |
| `pi_react_rbe` | 60.0 | the RBE on our field that triggers the reaction in the line forks (and the mirror's on his field, M9) | placeholder |
| `line_pro_templates` | False | the pros' rush templates as scenarios (C6) | switch |
| `answers_as_options` | True | M4: the ANSWER enumeration's rows are options | switch |
| `line_answer_rows_max` | None | a cap on the answer rows per root (None: all) | placeholder |
| `sends_as_options` / `sends_as_lines` | True / True | M5: eco sends and the offence lab's rushes are options / lines | switch |
| `rush_in_flight_blocks` | True | no new rush while ours is in flight | switch |
| `eco_sends_all` | True | every unlocked eco send is an option | switch |
| `offence_bound_order` | True | the offence lab forks its rushes in the order of their bound | switch |
| `read_before_act` | True | a root does not act while an unread option's bound is above the best value read | switch |
| `read_deadline_ticks` | 300 | a leak of wait's within this many ticks is a deadline (act on what is read) | placeholder |
| `read_hold_roots` | 2 | reading holds in a row before acting (dormant under `follow_line`) | placeholder |
| `read_hold_pdeath` | 0.05 | the hold row's P(death) above this is a deadline | placeholder |
| `line_carry` / `line_carry_cash_tol` | True / 500.0 | rows carried to a later root while their inputs hold; our cash within this of its projection | switch / placeholder |
| `line_est_save_share` | 0.5 | the reading order's estimate lifts a defence option toward its bound by this share of wait's death weight | placeholder |
| `bound_saves` | False | the bound's "saves" term (not admissible, off) | switch |
| `bound_eco_back` | True | the bound counts the eco towers' sell-rule loss of wait's line | switch |
| `react_targeting` | False | the reaction also changes targeting | switch |
| `line_inherit` | True | a defence-only option inherits wait's row of a scenario where wait loses nothing and buys nothing | switch |
| `lines_same_depth` | True | a row is compared with wait only at the deepest depth both were read to: adv = V3(row) - V3(wait) for every row with its own stage-3 read when wait has one (no top-two condition), V12(row) - V12(wait) (stage-1/2 values) for every other row; the root takes the allowed row of the largest adv above the act margin; the read-before-act test compares the unread bound (stage-1/2 scale) with V12(wait) + the largest adv; logged per row `adv`, `s3`, the chosen pair `depth`; in the typed mix a row whose top-type fork equals wait's (end tick, lives, both sides' end states, cash and uncollected bananas as one quantity) takes wait's second-type shift (`t2_how` "wait_equal"); flag `lines_stage3_partial` when wait has no stage-3 read while some row has one. False = stage-3 values of the three mixed with the stage-1/2 values of the rest (before 2026-11-14: a row without a stage-3 read beat wait's lower stage-3 value by 900 to 22,000) | switch |
| `line_rearm` | True | the reaction re-armed on each fork's board when it may fire | switch |
| `live_react` | True | the live reaction acts on the real position at once | switch |
| `live_react_priced` | True | the live reaction is priced: what the policy would issue (decided on a copy) goes out only when the core's latest line table of the round values its row `line:react:<key>` above every other line (wait included) by the act margin; else the policy waits unconsumed for the next period (counters `pi_priced_out`, `pi_unpriced`; an unpriced one asks once for a new decision, trigger `danger`). Live from round 1 (`lines_scenarios_from_round` no longer gates it). False: issued at once from `lines_scenarios_from_round` | switch |
| `pending_in_root` | True | our pending actions are part of the root | switch |
| `stored_as_options` | True | M7: the stored sources (pro line, opening lines, spike points, search lines) are options | switch |
| `route_spots` | 3 | placement spots from the map's route per type | placeholder |
| `follow_line` | True | M8: the chosen line is followed; a new decision only on a trigger | switch |
| `follow_cash_tol` | 500.0 | the cash trigger: live cash off the fork's at the same tick by more than this | placeholder |
| `follow_tick_tol` | 120 | a step later than this past its tick is late; no cash check this near a step | placeholder |
| `follow_act_margin` | 250.0 | the switch margin while `act_margin_by_round` is 0 (dollars while the win scale is unset) | placeholder |
| `line_his_policy` | "typed+mirror" | M9: his side in our line forks: "static", "typed", "mirror", "typed+mirror" | switch |
| `line_his_quiet_ticks` | 60 | M9 round 7: his side in a line fork decides on an event (a wave of ours arriving on his field after its transit, a leak there, a result of his actions) or when a part asks (typed burst / reburst, mirror responding), else every this many ticks; 0 = every decision period | placeholder |
| `line_cont_hold_rush` | True | round 8: a line fork's continuation buys no eco while a send of his is queued / in flight toward us or alive on our field (its reaction then sold the farms back at the sell rule's loss: a 7,400 swing between roots 18 ticks apart) | switch |
| `value_round_clock` (`ValueParams.round_clock`) | "ledger" | round 8: the round length a row's income per round is counted on: the game data's (one clock for every row of a root) or the fork's own measured round ("fork", before) | switch |
| `ValueParams.dead_his_at_root` | True | round 8: a dying row's W_him is his wealth at the root (dying rows ordered by the time we live), not at our death (a later death read lower) | switch |
| `line_his_type2_min` | 0.25 | round 9 (typed mix): the belief's second type's weight from which a root's rows are read under it too; V = w1 V(top) + w2 V(second), the pair's weights normalised; above 1 = off | placeholder |
| `line_his_types_top_rows` | 3 | round 9: besides wait and every send, the best this many rows of a root get their own second-type fork; a row that reads his side off wait's (a send, an option that sends nothing) is not forked again: its second view is its own read with his side off wait's second read (his type plays only his field); a row with neither moves by wait's w2 (V2 - V1) | placeholder |
| `line_his_mirror_cash_rounds` | 2.0 | round 9: his mirror's catalogue is built on his cash plus this many rounds of his income (the mirror's own cash gate decides inside the fork), with the cash-only upgrades also when he has no eco to sell; None = his cash at the root (a broke root had no mirror) | placeholder |
| `line_his_typed_eco_catalogue` | True | round 10 (A): in our line forks a wave of ours is an eco send for his side when the send catalogue gives it eco > 0 (the test our eco-send options use), whatever its Group / Spaced set; False = the belief's Group-set rule | switch |
| `line_his_typed_rbe` | None (= `pi_react_rbe`, 60) | round 10 (A): his typed part's burst (cash and farm sales) fires only once the non-eco waves of ours on his field reach this RBE within the reaction window (480 ticks); 0 = the first non-eco wave | placeholder |
| `line_his_mirror_eco_filter` | True | round 10 (A): his mirror reads the same threat waves (our eco sends never count toward its RBE gate; a leak they cause still triggers it); False = every wave of ours (rounds 7 to 9) | switch |
| `line_recourse` | True | round 10 (B, no root without recourse): every root's options include every sale of ours not in flight (`line:sell:<type>#<k>`) and every reaction of the live reaction's catalogue (`line:react:<key>`), outside the save limit; only an action already in flight is left out. `inflight_no_new_sales` now holds new sales only while the hold's P(death) <= `read_hold_pdeath`. Counter `roots_without_options` (tables_log) must be 0 | switch |
| `fw_end_round` / `fw_tail_min_rounds` (`ValueParams`, `RuleCoreV2`) | 20 / 5 | round 10 (C): the income tail past a fork runs to the expected end of the match, tail(r) = max(`fw_tail_min_rounds`, `fw_end_round` - r) (`value.tail_rounds`), r the root's round; used by the value, the bounds, the rush value, the offence lab's bound order and the continuation's farm test (`value_rounds`). `fw_tail_rounds_by_round` stays the near horizon: each row's `V_near` is logged beside V. None = the near tail (before). Placeholder: the tuner sets it from the pool's game ends | placeholder |
| `react_danger` / `react_progress` / `react_progress_rbe` / `react_check_ticks` | True / 0.6 / None (= `pi_react_rbe`) / 30 | round 11: one trigger for every reaction (ours live and in the forks, his typed burst and his mirror in the forks; `opponent.danger`): a leak on that field, or live sent bloons past `react_progress` of their route with at least `react_progress_rbe` RBE (the type's RBE); no wave is classed eco or rush. The forks read the depth every `react_check_ticks` while sends are alive on the field; live, every observation. `line_his_typed_eco_catalogue` / `line_his_mirror_eco_filter` are dormant (False). Placeholders: the drills fit the two numbers | placeholder |
| `typed_mix_wait` | True | round 9: the core holds a root's choice until wait's second-type read is in (unless falling) | switch |
| `lives_sigma_by_round` (`ValueParams`) | ((1, 5.0),) | round 9 (death continuity): P_s = Phi((L_min - 0.5) / sigma), V = P_s V_alive + (1 - P_s) V_dead (V_alive: a dying row at its death with 0 lives; V_dead: the dead value, `death_delay_eps` inside it, `death_floor` off); () = the hard death. The fit sets it from the parity data (fork lives against live lives at the horizon) | placeholder |
| `line_collect_ticks` | 60 | the line forks collect bananas (both sides under M9) every this many ticks, as the live player does; 0 = never | placeholder |
| `ValueParams.send_his_plan` | 1.0 | the share of his forward wealth an eco send's bound counts as cut by his reaction (1 = admissible) | placeholder |
| `options.FARM_RANK_N` / `FARM_RANK_SPREAD_PX` / `FARM_RANK_MIN_CLEAR_PX` | 3 / 80 / 24 | farm spots by track clearance, their spread and least clearance | placeholder |
| `options.FARM_EDGE_N` / `FARM_EDGE_PX` | 3 / 32 | farm spots in the map's border band | placeholder |
| `options.SEARCH_LINE_SPOT_PX` / `SEARCH_LINE_STEPS_MAX` | 4.0 / 4 | a search line's step matches a tower within this; at most this many steps per option | placeholder |
| `TablesPlayer.follow_out_max_ticks` | 240 | a followed step's action not yet answered is not re-issued by a decision within this | placeholder |
