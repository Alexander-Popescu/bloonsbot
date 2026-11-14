# Design of list A, economy and farms (2026-11-12)

Specification: `docs/PLAN_2026-11-12_LEAGUE.md` §5.5 lines A1-A10 and §5.1; league interfaces from
`docs/league/DESIGN.md` §3, §5, §7. Scope: changes to the table core (`RuleCoreV2`) and the economy rows it reads.
No new decision architecture. Everything here was read in the code on `main` (04373af4); nothing was run.
Marks: **[read]** seen in the code, **[unverified]** could not be settled by reading (see §8).

## 1. What happens today

| # | today, corrected | where |
|---|---|---|
| A1 | **Partly.** R0 buys the opening's steps in the pro line's order, each when affordable; without a line: spikes, then the first farm. While the next step is unaffordable, or issued and not yet landed (up to `churn_ticks` 600), R0 returns a hold, so attacks, R3, farms and eco sends do not run. If the line's first purchase is a defence tower, the farm waits behind it. Only the spikes' wait lets the other rules act. | `rules.py:702-720`; `opening.py:89-127` |
| A2 | **Partly.** R4 takes the farm move with the largest `eco_value` at "end" = added rate x R_rem x 0.98 + 0.8 x price - price. R_rem is one number per round: max(3, 19 - r, the p50 remaining rounds of pro matches that reached r), both players, lives ignored. Resale counts in full, so a move is positive whenever added rate x R_rem x 0.98 > 0.2 x price. No payback test: `FarmRow.next_tier_payback_ticks` exists and the core never reads it. | `rules.py:765-800`; `moves.py:154-157, 206-215`; `value.py:141-150`; `ledger.py:173-178`; `eco_table.py:530-545` |
| A3 | **No.** Fixed order: R4, then R5 only when no farm move passes. "Keep the cash" is not an option. | `rules.py:765-821` |
| A4 | **Partly.** One chain only: the round's commonest bloon over all pro sends of that round (rushes and losers included), else the best income per dollar. Size = min(5, cash / price); the send queue's free room is not read (only the search core reads `queue_free`); the reserve is tested after sizing, so a chain that breaks it is refused whole and no smaller one is tried. No value test; it stops only at the reserve, `early_eco_keep`, or while our rush is on his field. | `rules.py:802-819`; `moves.py:379-407`; `candidates.py:468-488, 803, 837`; `curves.py:88-104` |
| A5 | **No.** Bank, bank chain and the top tier are enumerated and valued with deposits as income, no cap and no interest, on the written assumption "a bank is withdrawn when full". Withdraw rows exist but are read only in the R2 emergency, so a bank fills to its cap and stops earning. | `moves.py:27-29, 333-361`; `rules.py:663` |
| A6 | **No.** Rows with sells are skipped by R4 and none is enumerated for the table core. The search core has it (`plantation_cycle`). In the engine an upgrade during a round rescales the shots already fired, while a new tower starts at zero: that is the arithmetic of the trick. | `rules.py:774`; `candidates.py:431-465`; `engine/weapons.py:922-940` |
| A7 | **Yes in the simulator, not measured.** `RootPlayer._bananas` runs first in every `act` (the table player inherits it): a banana is clicked at the first observation at which it has moved at most 1.5 px since the previous one, or within 2 s of expiry; re-click after 30 ticks. So the delay is one observation after it comes to rest. Clicks within 12 px are merged although the engine's click collects within 50 px (extra clicks, not lost money). Live collection goes through the actuator's hover cap and is not covered here. | `search/player.py:37-41, 284-305, 473-479`; `engine/collectables.py:427` |
| A8 | **Partly.** In the emergency, rows funded by farm sells are taken cheapest first with non-bank sells sorted ahead, but a bank (the top tier included) can still be sold, also in the last-resort pool. Nothing remembers what was sold; the farm comes back only through ordinary R4, one tier per decision, at the planner's spot. | `rules.py:681-699` |
| A9 | **Partly** (M0, b31ea77b). Reserve = the larger of `reserve_by_round` ((1, $0), (7, $1,000), (18, $1,500)) and the cheapest paid passing answer. The three numbers are the strategy survey's ("keep ~$1,000 from r7, $1-2k from r18"), not the winners' data. R2 ignores the reserve. | `rules.py:491, 541-547, 619-623`; `PLAN.md:116` |
| A10 | **Partly, with two defects.** `farm_spot` scores cells by min(path distance, 40 px) - 0.05 x distance to our last farm: clustered, clear of the path. (a) With no farm standing every cell 40 px off the path ties and the first grid cell wins, a field corner; the recorded live case is the farm at (20, 20) under the HUD, refused 71 times. (b) `choose` is called with an empty blacklist and the refused-spot test runs afterwards, so after one refusal the same spot is chosen again, fails, and `farm.place` disappears for the rest of the match. No edge margin (the planner's margin is 0), no HUD knowledge. The opening's recorded pro position avoids this only when a line exists. | `placement.py:344-352, 389-409, 505-544`; `moves.py:300-320`; `opening.py:186-200` |

## 2. One return figure

### 2.1 Game length

`n` = whole rounds the game lasts after the current one. The core reads a distribution `P_r(n | bucket)`, not one
number. Source: every pro record that ended by lives or reached round 10 (`trace.propos.select_records(..., "pro")`,
`dataset_tables._last_round`), for each round `r` it reached: `n = final_round - r`, bucketed by the lower of the two
sides' lives at that round's start (`round_state[slot][r].lives`): `high` >= 100, `mid` 40-99, `low` < 40. A cell
with fewer than 30 matches uses the pooled bucket; rounds past the last filled one use the last. This is how low
lives on either side shorten the horizon. Today only four quantiles exist, unbucketed
(`economy/farm_curve.json` `rounds[r].rem_rounds`); brief A-1 builds the full table.

Derived, exact arithmetic for a given `n`: `rounds(n)` = the share of this round still to run + n
(`ledger.round_ticks`); `payouts(n)` = the payouts left this round (`EcoRow.ticks_to_payout`, 360-tick period) +
`ledger.rem_payouts(gd, r + 1, n)`.

### 2.2 The figure

For every option `x`:

    ret(x) = E_n[ cashback_n(x) ] / C(x) - 1

`C(x)` = the cash it takes now, less its own sale proceeds. `cashback_n` = the cash it returns if the game lasts
`n` more rounds. `E_n` = the sum over the distribution. **Keep the cash has ret = 0.** `payback(x)` = the smallest
number of rounds at which the cashback without salvage reaches `C(x)`.

| option | cashback_n | C | functions |
|---|---|---|---|
| new farm, farm tier (no bank) | (rate after - rate before) x `eco_collect_share` x rounds(n) + `eco_salvage` x sell modifier x price | price | `ledger.farm_rate`, `lab.answers.price_actions`, `gd.rules.sell_price_modifier` |
| bank tier (x-3, x-4, the chain) | B(after) - B(before) + the IncomeChange stream + salvage as above; B(level) = `ledger.bank_growth(balance, dep, mult, cap, rounds(n), withdraw=True)` for a bank, else rate x collect share x rounds(n) | price | `ledger.bank_params`, `bank_interest`, `bank_growth`; the stream as `moves.level_gain` (ic x payouts(n) x max(0, rounds(n) - 1) / 2) |
| eco chain of bloon v, k sends | k x v.eco x income multiplier x payouts(n) | k x v.cost | `analysis.sends.catalogue` (unlocked, not blimp, eco > 0, no camo / regrow), `queue_free` |
| sell-and-rebuy at a tier | the tier's cashback + the extra bananas the rebuilt farm drops this round x collect share | rebuild price - the old farm's sell value | extra bananas read from a two-tick probe clone with `eco_table._tower_model`; no formula assumed |
| rebuy after a defence sale | as new farm + its tiers, in one row | their price | as above |
| option funded by a withdrawal | unchanged | C + E_n[`bank_growth(balance)` - `bank_growth(0)`] (interest given up) | `ledger.bank_growth` |
| keep | 0 | - | - |

Chain size: k = min(`queue_free`, `eco_burst`, floor((cash - reserve) / v.cost)). Per bloon one chain; the chains are
reduced to one row, the one with the largest k x v.cost x ret (when cash is short this is the best income per
dollar; when the queue is the limit it is the dearer bloon). Eco sending stops by itself: payouts(n) shrinks as
the game ages or lives fall, and the reserve rises.

**Withdrawal at the cap** is not ranked, it is exact: withdraw when `ledger.bank_round(balance, dep, mult, cap) >=
cap`, that is when one more full round would reach the cap. This is the policy `bank_growth(withdraw=True)` assumes,
so the value of a bank and the behaviour agree.

**Saving.** Let x* be the unaffordable option with the highest ret that passes the gates and that our cash inflow
(income x payouts per round + farm rate) reaches within `save_max_rounds`. Spending c on something else delays x*
by c / inflow rounds and loses x*'s cash per round for that long, so per dollar spent the cost is

    h = (cashback per round of x*) / (inflow per round)

An affordable option that leaves less than C(x*) in hand is ranked by `ret - h`. If nothing affordable has
`ret - h > eco_min_return`, the decision is "save for x*".

### 2.3 Gates and safety

1. `ret(x) > eco_min_return`.
2. Payback: P(n >= payback(x)) >= `eco_payback_conf` (the plan's "pays back before the game is likely to end").
3. Reserve: cash after the spend >= reserve (§3.5). A withdrawal and the cap rule are exempt (they add cash).
4. The option's own ANSWER row, when the DefenceLab has one (every affordable economy move is passed as an extra
   answer, `runner.py:188-210`): its P(death) at +1 (at "now" while lives fall) <= `p_floor`. This is R4's test
   today, extended to eco chains and cycles. Note: purchases that only add inherit the hold's reading today
   (report §3 item 4); list B makes that reading real without changing this design.
5. Existing: churn ban per label, no eco send while our rush is on his field, never a defence sale.

### 2.4 Exact against tuned

Exact: prices, sell value, farm rates, bank deposits / interest / cap, income per send, payout timing, queue room,
`h`, the cap rule. Tuned (defaults and sources in §5): the length distribution and its shift, salvage, collect
share, the payback confidence, the minimum return, the burst, the saving window, the reserve.

### 2.5 The winners' table (built in A-1)

`bloonsim/economy/winners_econ.json`, from the dataset, winner seats (`result.winner == slot`) unless said:

| key | content | used as |
|---|---|---|
| `game_len[bucket][r]` | list p(n), n = 0..25, all pro records | the distribution |
| `cash_floor[r]` | n, p25, p50, p75 of the winner's lowest cash inside round r (`series[slot]` rows `[tick, cash, income, lives]`) | reserve by round |
| `farm_salvage` | winners' farm sales / farm placements (`dataset_tables.farm_usage`: `farm_sells`, `farms`) | `eco_salvage` |
| `eco_stop_round`, `first_farm_tick`, `first_bank_round`, `first_top_bank_round`, `withdrawals_per_bank_round` | quantiles (`_is_eco_send`, `actions`) | reference and tuner ranges only; no rule reads them |

## 3. The decision change in RuleCoreV2

Order after the change: R9 hold-back, R2 survival, R0 opening (defence steps only), R6 / R7 attacks, R3, **E the
economy step**, hold. R4 and R5 are removed (kept behind `eco_step = False` for one promotion, then deleted).

### 3.1 The economy step (replaces `rules.py:765-819`)

1. Withdraw at the cap (§2.2) if any bank meets it: act, `how = "eco:withdraw"`.
2. Options = `ctx.economy_moves` (each now carries `fig`, §7 A-1) plus, from the core's memory, the rebuy rows
   (§3.6). Drop: churned labels, eco chains while our rush is on his field, cycles when not allowed (§3.4).
3. For an option whose `net_cash` exceeds cash - reserve but not cash - reserve + the banks' withdrawable balance,
   and `withdraw_to_fund`: add the interest given up to C, recompute ret, prefix the withdrawals to its actions.
4. Apply the gates of §2.3. Find x* and `h`.
5. Choose the highest `ret - h` (ties: lower payback, then the key). None: hold, `how = "eco:save"` with x* in the
   record, or the plain hold.
6. Record in `p2`: the top eight options (key, ret, payback, C, the gate that stopped it), the choice, x*, h, the
   reserve, the mean of the length distribution.

### 3.2 The opening no longer blocks (A1)

- The opening's farm step leaves R0's sequence when `first_farm_first` is true: R0 skips place steps of an eco
  tower; the farm is bought by the economy step at the pro spot (§4), where in round 1 its ret is the highest of
  the game. It is bought at the first decision at which cash covers it.
- When R0's next step is unaffordable or issued and not landed, R0 no longer returns: the later rules run. With
  `open_step_reserved` true, the pending step's cost is added to the reserve the economy step sees, so the opening
  still completes; the first farm is exempt from that addition.
- `open_blocks_eco = True` restores today's behaviour.

### 3.3 Banks (A5)

When to go bank and when to go to the top tier follow from the figure: the bank rows are valued with the cap, the
interest and the withdrawal policy, so they win when the expected remaining rounds make them win. Withdrawals happen
in three places: at the cap (step 1), to fund a chosen economy option (step 3), and, with `withdraw_to_fund`, in R3
when the cheapest passing row is unaffordable in cash but affordable with the balance (the emergency's
`withdraw|<row>` form, reused at `rules.py:762`). The emergency branch is unchanged.

### 3.4 Sell-and-rebuy without the churn (A6)

The report's sell churn came from sales as a general funding source. Here a sale exists only inside one atomic row
`farm.cycle` (SellTower, PlaceTower at the same spot, the tiers to the upgraded level), and only when all hold:
`sell_rebuy` is true; the hold passes at now, +1 and +2; cash after the row >= reserve without counting that farm's
sell value; the farm was not placed or upgraded in the last two rounds (the existing R1 rule, which the rebuilt
farm then inherits, so one farm cycles at most once in two rounds); fewer than `cycles_per_round` this round; and
ret(cycle) >= ret(the same tier bought in place) + `cycle_margin`. A bank is never cycled.

### 3.5 The reserve (A9)

`reserve = max(reserve_scale x floor(r), cheapest paid passing answer)`, where floor(r) is `reserve_by_round`, whose
default becomes the winners' p50 `cash_floor` at rounds 1, 4, 7, ... 28 (written into the dataclass default by A-2
from the built table; until the table exists the current three entries stay). With `reserve_counts_bank`, the banks'
withdrawable balance counts toward the floor part. R2 and the emergency still ignore the reserve; R3 and R6 keep
reading it as they do.

### 3.6 Farm sale to defend, then rebuy (A8)

- Emergency filter: with `never_sell_top_bank`, a row that sells an x-4 farm is removed from the farm-sell branch
  and from the last-resort pool.
- When a chosen row sells eco towers, the core stores (type, x, y, tiers, round) of each in `mem.sold` (position
  from `state.sides[me].towers`), included in the memory snapshot so `drop` undoes it.
- While `mem.sold` is not empty and `rebuy_after_sale` is true, the economy step adds one `farm.rebuy` row per
  entry (`moves.rebuy_move`: the placement at the same spot plus its tiers, priced by `price_actions`), valued like
  any option. It is offered only when the hold passes at now, +1 and +2 and no lives were lost for
  `rebuy_quiet_ticks`. An entry leaves the memory when a farm stands within 12 px of its spot or the spot is
  refused. No priority: the rebuy competes on ret, so there is no schedule.

Every existing safety check stays: R2 first, R9, the churn ban, affordability, no defence sale, the two-round
no-sale rule, the P(death) floor on a move's own row.

## 4. A7 and A10

**A7.** No change to the collection rule. Two additions: the measure of §6 (delay and share), and
`eco_collect_share` in the figure, which the tuner may set from the bot's measured share. The 12 px merge radius
stays (§8.6).

**A10**, in `maps_ai/placement.py`:

1. `SpotPlanner.choose` gets a keyword `reject: Callable[[Point], bool] | None = None`; a candidate for which it
   returns true is skipped like a blacklisted one.
2. `farm_spot(env, tower)` becomes: (a) the first entry of `pro_spots(env, tower)` that passes `can_place` (recorded
   placements: accepted by the game, clear of the HUD, where the winners cluster); (b) else `choose(..., "farm",
   anchor=...)` with `reject = lambda p: bad_spot(env.ctx, p[0], p[1]) or not sp.margin_ok(tower, p,
   SPOT_MARGIN_PX)`; the anchor is our last farm, else the first pro spot, else none; (c) else the same without the
   margin test; (d) else None. A spot the game refused is therefore never returned and the next best is.
3. No HUD rectangle is invented (§8.5).

## 5. Parameters

Version file form (`DESIGN.md` §5), the defaults of the new or changed fields:

```json
{"core": {"eco_step": true, "eco_min_return": 0.0, "eco_payback_conf": 0.5, "eco_salvage": 0.5,
          "eco_collect_share": 0.98, "eco_burst": 5, "eco_len_shift": 0.0, "save_max_rounds": 2.0,
          "open_blocks_eco": false, "first_farm_first": true, "open_step_reserved": true,
          "withdraw_at_cap": true, "withdraw_to_fund": true, "sell_rebuy": true, "cycle_margin": 0.1,
          "cycles_per_round": 1, "rebuy_after_sale": true, "rebuy_quiet_ticks": 300,
          "never_sell_top_bank": true, "reserve_scale": 1.0, "reserve_counts_bank": true,
          "reserve_by_round": [[1, 0.0], [7, 1000.0], [18, 1500.0]], "early_eco_keep": 0.0}}
```

| field | type | default | tuner range | source of the default |
|---|---|---|---|---|
| `eco_step` | bool | true | fixed | switch to the old R4 / R5 |
| `eco_min_return` | float | 0.0 | 0 - 0.5 | math: keeping the cash returns 0 |
| `eco_payback_conf` | float | 0.5 | 0 (off) - 0.75 | plan A2 "likely": the median of `game_len` |
| `eco_salvage` | float | `winners_econ.farm_salvage`, 0.5 before it is built | 0 - 1 | winners' farm sales per farm |
| `eco_collect_share` | float | 0.98 | 0.90 - 1.0 | `search.value.COLLECT_RATE`; then the bot's measured share |
| `eco_burst` | int | 5 | 1 - 8 | p90 run of same-set pro sends (`rush/human_timing.json`) |
| `eco_len_shift` | float, rounds | 0.0 | -3 - +3 | shifts `game_len`; 0 = the data |
| `save_max_rounds` | float | 2.0 | 0 (off) - 4 | none in the data; the league sets it |
| `open_blocks_eco` | bool | false | both | A1 |
| `first_farm_first` | bool | true | both | winners: first farm p50 round 1-2 (`farm_usage.first_farm_round`) |
| `open_step_reserved` | bool | true | both | keeps the winners' opening line whole |
| `withdraw_at_cap`, `withdraw_to_fund` | bool | true | both | math |
| `sell_rebuy` | bool | true | both | math; see §8.2 |
| `cycle_margin` | float | 0.1 | 0 - 0.5 | none; covers the enact delay of three actions |
| `cycles_per_round` | int | 1 | 0 - 3 | none |
| `rebuy_after_sale` | bool | true | both | doctrine, plan A8 |
| `rebuy_quiet_ticks` | int | 300 | 0 - 1,800 | equals `falling_window_ticks` |
| `never_sell_top_bank` | bool | true | both | plan A8 |
| `reserve_scale` | float | 1.0 | 0.5 - 2.0 | multiplies the floor |
| `reserve_counts_bank` | bool | true | both | a withdrawal is one action |
| `reserve_by_round` (changed) | list of [round, dollars] | winners' p50 `cash_floor`; the current three entries until built | each entry p25 - p75 of `cash_floor` | `winners_econ.cash_floor` |
| `early_eco_keep` (changed) | float | 0.0 (was 0.25) | 0 - 0.5 | replaced by the reserve; kept as a switch |

`eco_horizon` and `early_eco_round` stay as fields and are unread when `eco_step` is true.

## 6. Measures

| # | holds when (scorecard / game row, `DESIGN.md` §7) | row field to add |
|---|---|---|
| A1 | scalar "first farm tick" inside or below the winners' range; no `how = "r0"` hold in `fc` while cash >= the farm's price | - |
| A2 | "payback rounds" of each purchase inside or below the winners' range; no farm purchase in the last 2 rounds of a lost game | `eco`: list `[tick, round, key, ret, payback, C, how]` per economy decision, from the record's `p2`; `b_farm_rate` (M1-B) |
| A3 | action health: `eco:save` share reported; loss label "idle" not among the three commonest; "income" and "cash unspent" lines inside the range | `eco` (above) |
| A4 | "eco spend, income bought" (income per dollar at or above the winners'); "round eco stops" inside the range; refused `SendBloons` per game near 0 | `counts.refused_by` already splits by type |
| A5 | "banks, withdrawals" inside the range; rounds a bank sat at its cap = 0 | per round `b_bank_balance`, `b_bank_cap` |
| A6 | "farm sales, re-buys": cycles per game reported; sells per game not above the champion's by more than the cycles | `counts.cycles` (a farm sold and a farm placed within 30 px in the same decision) |
| A7 | "bananas collected share" >= 0.98; delay line (bot only, the replays have no spawn times) | `counts.banana_delay_p50`, `banana_delay_p90` (ticks, `COLLECTABLE_SPAWNED` to `COLLECTED`) |
| A8 | after a defence farm sale, share re-bought within 3 rounds when the bot survived; top-bank sales = 0 | `counts.defence_farm_sales`, `counts.rebuys_after_sale`, `counts.top_bank_sales` |
| A9 | "cash unspent" per round inside the winners' range; loss label "rushed" with `b_cash` below the round's `cash_floor` p25 counted | - |
| A10 | refused farm placements per game = 0; farm count line not below the range for lack of a spot | `counts.farm_place_refused`, `counts.farm_spread` (mean distance between farms, px) |

## 7. Build briefs

All: no tests, no games beyond the smoke command, no edits outside the listed files, the command shapes of
`CLAUDE.md`, stop and hand back at any design question. Smoke:
`python3 -I "/Users/alex/Documents/Programming Projects/bloonsBot/tools/venv_run.py" "<abs worktree root>" tools/smoke.py`.

**A-1, winners' table, figure and rows** (first; not a challenger by itself: R4 / R5 must behave as before).
Files: `bloonsim/economy/winners.py` (new), `bloonsim/economy/winners_econ.json` (generated),
`tools/build_winners_econ.py` (new), `bloonsim/economy/returns.py` (new), `bloonsim/economy/moves.py`.

- `winners.build(dataset: Path | None = None) -> dict` (§2.1, §2.5); `winners.load() -> dict` (cached, `{}` when
  absent); `winners.game_len_pmf(rnd: int, lives_low: int, shift: float = 0.0, fallback_n: int | None = None) ->
  tuple[tuple[int, float], ...]` (when the file is absent: all mass on `fallback_n`, which the caller sets to
  `search.value.remaining(rnd, gd)[0]`); `winners.cash_floor(rnd: int, q: str = "p50") -> float | None`. The tool writes the json:
  `... tools/build_winners_econ.py`.
- `returns.Horizon` (frozen: `pmf`, `share0`, `gd`, `rnd`, `ticks_to_payout`, `imult`) with `rounds(n)`,
  `payouts(n)`, `expect(fn)`, `p_at_least(rounds)`; `returns.horizon(state, me, gd, eco_row, rnd, *, shift=0.0) ->
  Horizon`; `returns.level_cashback(gd, hz, before, after, price, balance, *, collect, salvage) -> Callable[[int],
  float]`; `returns.chain_cashback(hz, d_income) -> Callable`; `returns.figure(cashback, cost, hz) -> dict` with keys
  `ret, payback, ev, cost, per_round`; `returns.forgone_interest(gd, hz, level, balance) -> float`.
- `moves.py`: `EconomyMove` gains `fig: Mapping[str, float]` (default empty, added to `to_dict`).
  `enumerate_economy_moves(..., collect: float = 0.98, salvage: float = 0.5, len_shift: float = 0.0, burst: int = 5,
  reserve: float = 0.0)` fills `fig` on every row and appends, after the existing rows and without changing their
  keys or order: one `eco.send` row per unlocked plain eco bloon other than the existing chain's (k of §2.2, sends
  at `_gap()`), and `farm.cycle` rows (`cycle_move(state, me, gd, hz, tid, path) -> EconomyMove | None`, sells
  filled, built on a probe clone as `candidates.plantation_cycle` does). New public `rebuy_move(state, me, gd, hz,
  typ, x, y, tiers) -> EconomyMove | None`. `PRIOR_ORDER` gains the new names after the old ones.
- Not to touch: `rules.py`, `runner.py`, `eco_table.py`, `ledger.py`, `search/`.

**A-2, the economy step** (after A-1; submitted as the challenger "eco-step"). Files:
`bloonsim/decision_core/rules.py`, `bloonsim/decision_core/opening.py`, `bloonsim/decision_core/runner.py`.

- `rules.py`: the fields of §5; `_V2Memory.sold: list`, `.cycles: dict`, both in `snapshot` / `restore`;
  `RuleCoreV2._economy(self, *, answers, ours, cash, reserve, falling, hold_h, state, me, fin) -> Decision | None`
  implementing §3.1, called where R4 / R5 stand (old code under `if not self.eco_step`); R0 per §3.2; the
  emergency filter and the sale memory of §3.6; the R3 withdrawal of §3.3; the reserve of §3.5 (`reserve_by_round`
  default read from `winners.cash_floor` at import, falling back to the current tuple).
- `opening.py`: `opening_steps(..., skip_eco: bool = False)` leaves out place steps of an eco tower.
- `runner.py`: pass `collect`, `salvage`, `len_shift`, `burst` to `enumerate_economy_moves` from four attributes
  set by the player from the core's fields (`getattr(core, name, default)` where the runner is given the core;
  if the runner has no handle on the core, add the four as `LabRunner` keyword arguments and stop there).
- Not to touch: R2's cash branch, R6 / R7, `_attack`, the labs, `search/`, `economy/`.

**A-3, farm spots** (independent; its own challenger "farm-spot"). File: `bloonsim/maps_ai/placement.py`. Build §4
A10 exactly. Not to touch: `best_spot`, `pro_spot`, the coverage policies, any caller.

**A-4, measures** (after league M1-B is on `main`; not a challenger). Files: `bloonsim/league/row.py`,
`bloonsim/league/scorecard.py`. Add the row fields of §6 (events `COLLECTABLE_SPAWNED`, `COLLECTED`, `TOWER_SOLD`,
`ACTION_REJECTED`; `p2` of each `tables/1` record) and their scorecard lines; a missing input gives null, not an
error. Bump `row.SCHEMA` to `league-game/2`; readers accept both.

## 8. Open points, with the default that keeps building unblocked

1. **Salvage.** Sales per placement is a rough stand-in for "share of farm money recovered". Default 0.5 until
   A-1's table gives the number; the tuner owns it after that.
2. **Sell-and-rebuy in the real client.** The engine's shot rule is marked inferred in `engine/weapons.py`. Default:
   on in the simulator, judged by the league; before the first live block, check one recorded pro sell-and-rebuy
   (a farm `SellTower` followed by a `PlaceTower` at the same spot) against the record's `bananas` table. If it
   does not show a fresh batch, set `sell_rebuy = false`.
3. **Lives buckets** (100 / 40) are the builder's constants, chosen for cell size. Default as written; A-1 prints
   the count per cell.
4. **A bank's balance across an upgrade to the top tier** is assumed kept [unverified]. Default: assume kept; the
   probe in A-1 can read it from a clone and the implementer reports the result.
5. **HUD.** No HUD geometry exists in the code. Default: pro spots first, the 8 px margin, in-match refusals. A
   later item, if refusals persist in A10's measure: a keep-out list built from the refusals recorded in the live
   sessions.
6. **Banana click merge radius** (12 px against the engine's 50 px). Default: unchanged, because the live client's
   radius is not confirmed; revisit if live shows refused collect clicks.
7. **`farm_rate` and the per-round banana increase.** `ledger.farm_rate` is flat; `eco_table` models
   `MoneyRangeIncreasePerRound`. Default: the flat rate (as today's `level_gain`); if the game data carries a
   non-zero increase for farms, A-1's implementer reports it and it becomes a follow-up.
8. **First farm ahead of the line's first tower** may leak early rounds on some maps. Default `first_farm_first =
   true` with R3 as the backstop; the tuner can flip it, and list B (lives priced, natural rounds) is the real cover.
9. **Tools that read `how = "r4" / "r5"`** (`tools/tables_log.py` and the like) will show the new labels as
   unknown. Default: leave; they are study tools, not the league.
