# Refused reactions in the proline smoke game (branch dec-react-cash, 2026-10-31)

Setup: `tests/eval/test_proline.py::test_one_short_harness_game_against_the_proline` (bot `meta` vs `proline`,
park, seed 3, 3 rounds, Arena / Default rules, the proline seat = `search:defence_only` on the pro line), replayed in
one process with every refused result of the proline seat logged with the decision that issued it.

## What was refused (before)

| game | tick | action | issued by | cash seen | price assumed | engine price | why issued again |
|---|---|---|---|---|---|---|---|
| PLA/0 | 1556 | PlaceTower Boomerang (122,190) | reaction `buy:new:BoomerangThrower` (armed at a think that saw >= 400; the line step at t1521 spent 400 of 610 since) | 210 | 400 | 400 (`info.cost`) | -- |
| PLA/0 | 1563 .. 1612 (x8) | the same | retry of the refused action (`RETRY_REASONS` has `insufficient_cash`, 30 retries, one per decision) | 210 | 400 | 400 | re-issued unchanged every decision, no cash check; at t1619 the next think armed `none`, the retry stayed queued and went out at t1899 with the next set (bought 400 after the re-judging dropped it) |
| PLA/0 | 1906 | PlaceTower NinjaMonkey (142,98) | fix rung `fix:new:NinjaMonkey` | 832 | 500 | -- | `invalid_placement` (overlap): the same think armed `buy:new:NinjaMonkey` and set the fix need of that label; the reaction placed it at t1899, the fix rung placed it again |
| PLB/1 | 1659 | ActivatePower RedHotSpikes | reaction `Boost+RedHotSpikes`, both powers in one batch | 160 | 0 | -- | `power_locked`: Arena's global power cooldown after the Boost; the result came in an observation between two decisions and was never read |

Prices: the reaction's 400 / 500 are the engine's (Arena and Assault price tables agree), so cause (a) (a price
modifier) is ruled out. The farm the PLA/0 seat sold at t1899 was the `buy:new:NinjaMonkey` reaction's designed eco
sale (cash 472, Ninja 500); it still sells after the fix (cash 72 then: the fix rung bought a Boomerang at t1885), so
it is not case (c).

## Causes

1. **(b) no cash gate.** A `buy` / `sell_buy` fired at its trigger whatever the cash, and a refusal for cash was
   re-queued and re-issued unchanged at each decision. Retries also survived a re-arming that dropped their reaction.
2. **Lost results.** `ReactionPolicy.live_view` read only the decision's own observation. The pool calls the seat
   every 4 ticks and the player thinks every 6 ticks, so results came in between decisions and were lost: in PLB/1
   all 11 reaction actions stayed `waiting` to the end (no retry, `responding_at` busy while armed).
3. **(a, rules) the global power cooldown.** Two powers in one batch under Arena rules: the second is refused.
4. **Duplicate with the fix need.** A think armed `buy:<label>` and set the need `<label>`, and both bought it.

## Fix

- `ReactionView.cash` (the live player passes cash less its pending purchases; the vulnerability forks pass
  `r.cash(d)`, so fork == live). A reaction whose new `Reaction.cash_need` (buy: price less its eco sells; sell_buy:
  its first upgrade less the sell values, so a sale always buys something) the cash does not cover waits whole,
  sells included, for at most `retries` decisions. A
  refusal for cash is re-issued only once the cash covers the engine's `info.cost`. A re-arming drops what waits
  unless its reaction stays armed during the response. `None` (the PolicyPlayer of the B3 test) keeps the old rule.
- `observe` keeps the results of every observation for the next decision.
- One power per `rules.power_global_cooldown` (0 in Boosts Only: unchanged there).
- `SearchPlayer._react`: drops the fix need its reaction bought (`issued_keys`), and `ReactionPolicy.forget`s the
  buy of a need already being bought.

## Before / after (same games)

| game | refused before | refused after |
|---|---|---|
| PLB/1 | 1 (power_locked) | 0 |
| PLA/0 | 10 (9 insufficient_cash, 1 invalid_placement) | 0 |

The smoke test now asserts `rejected == 0`. Unit tests: `tests/decision/test_react_cash.py`. The pinned harness
records (`test_noise.py::test_empty_specs_byte_equal_harness_run`, `search:off`) are unchanged.

One pin changes and has **not** been re-recorded: the slow `test_actions.py::test_headless_match_digests_equal_to_main
[search:default-meta]` (Assault). The match digest, end tick and purchase stats are equal to main, and both sides have
0 refused actions. Only `orders_sha` differs, on one line: the t10584 accept-leak fork judges 6 lives lost instead of
4. With the fork cash gate off (the live gates kept) the sha is main's again, so it is the forks now holding a reaction
the cash does not cover, as the live player does. Re-record it or not: the coordinator's call. Not measured: the
effect on any evaluation. The lost-results fix changes every searching player whose think cadence differs from its
seat's decision period, Assault included, so the next paired run measures it.
