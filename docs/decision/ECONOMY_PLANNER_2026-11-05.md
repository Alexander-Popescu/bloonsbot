# Economy planner: farm investment futures (design of record, 2026-11-05)

Status 2026-11-05: steps 1-6 on main (34e75d2 / 674cb69; sell-back in V 538b4ab; think + per-side economy rate c859598; rung 3e1ccad; pro.json `econ` block with `econ.on` true, match_reading economy columns in the step-5 commit); open: the speculate pre-fork item (`speculate.kinds` "econ"), the 10-minute headless smoke (step 7, skipped by the owner), test (b) on the real m6 / m10b positions (stub tests only), m11:t4080 xfail.

Owner, after E10 matches 12 / 13 (two wins with a losing economy): "he had a disgusting edge on money throughout
the whole games through his farms. you also dont invest in farms even with tons of money, are you not simulating
futures with banana farm investments?"; earlier "why eco when you can farm early", "you dont upgrade farms enough
at all or get them down early enough", "you literally have a simulator".

Evidence (session readings, `game_data/live_sessions/*/reading.md`): match 13 (swamp, win r28): three farms at 2-0
from r10 to r18, cash $3,438 (r13), $5,015 (r16), $9,884 (r19), $32,525 (r26) unspent on economy; first 3-0 at r19,
never a 4-0; his farms 2-4 x7 by r25, his income 3,930 vs our 1,287 at r27. Match 12 (battle_sands, win r19): three
2-0 farms from r11, cash $2,415 / $3,818 at r13 / r14, 3-0 only at r19. Match 11 (mine, win r17): farm #1 at 1-0 from
r2 to r7 while rung-6 eco spent $7,500 above the threat reserve (reserve_eco_tier_note). Today every farm decision is
a fixed rule (`actions.farm_first` / `farm_tier_step` / `policy_farm` / `_idle_farm_step`, knobs `farm.*`): it stops
at `farm.first_tier` 2, the next tiers wait for `eco.idle_cash` (idle `eco.idle_rounds` rounds above $1,000, farms
after `farm.idle_first_round` 20 behind defence tiers), and no rule ever compares a farm with an eco send or a hold
in dollars. The simulator forks are used for defence (`vulnfinder.scan_fix`), his threats and our kills only.

## 1. The question the planner answers, every decision

Among the economy moves affordable now or within one round, which one leaves us the most money at a horizon, given
that the board survives the field and the reserves stand? Formally, for each candidate move m:

    V(m) = cash_H + uncollected_H x collect_rate + bank_H + income_H x P_rem + farm_rate_H x R_rem x collect_rate

read at the horizon tick H from a fork of the real engine on the decision's belief (`SearchPlayer._belief()`, the
scan's state), with the move's purchase applied in the fork. `income_H x P_rem` values the eco income for the rest
of the match (P_rem = income payouts from H to the pro p50 game length, `analysis.eco.payout_ticks` over the rounds
table); `farm_rate_H x R_rem` values the standing farms' bananas per round for the same rest (R_rem = rounds from H to
the p50 game length; `farm_rate` from the game data: MaxShots x MoneyRange x MoneyMultiplier per farm, never a
literal). The fork covers the part the engine knows best and the rules never saw: a farm or tier bought mid-round
yields nothing before the next round start, the bananas spawn 1-3 s apart and spoil after 15 s, our collection
lands ~0.75 s after the order, a tier bought one tick before the round start pays a full round at once.

Candidates (`econ.moves`), all from the decision's budget `free` (cash minus pending costs) above the reserves:
1. `hold`: no economy spend. V = F(none) (the baseline fork) + 0.
2. `eco`: the eco rung's chain, n = min(the window quota / target licence, `floor((free - reserves) / cost)`) sends
   of the current eco send (the floor's candidate, else `_eco_target_send`). V = F(none) + E(n), where E is
   analytic and exact (the engine's income rule is a timer, `analysis.eco.payout_ticks`): E(n) = n x
   (income_change x (P(t_send -> H) + P_rem) - cost). No fork: an eco send changes the economy, not the field.
3. `farm:place` (farm #k, k < `econ.max_farms`; the spot from `_enact_spot`), `farm:up:<id>:<path>`: the next tier
   on each farm's main path (`_next_tier`: 1-0, 2-0, 3-0, 4-0) and, with `econ.bank` on, the bank path 2-3 / 2-4 of a
   2-x farm. V = F(m) + E(n_left) with n_left the eco chain the leftover pays (the farm first, eco from the rest: the
   rung order stays).
4. `wait:<farm move>`: a farm move not affordable now whose cost the baseline's cash reaches within
   `econ.wait_rounds` (1) round (the baseline fork's cash trajectory, read back at every payout tick). V = F(m at
   t_afford) + 0 (eco held until then). This is the candidate that beats today's `farm.reserve_eco` guess: it is
   worth holding only when the fork says so.

Subject to survival, as constraints, never as a value (owner 2026-11-05: threat thinks reserve, never buy): (a) the
latest scan does not fail (`FieldScan.failing` false) and no fix need / reaction / kill order is live (the fix rung,
`_field_danger`, `_kill`); (b) the move's leftover `free - cost >= threat_reserve.amount + kill_due_reserve(p)`;
(c) the fork's own `lives_lost <= scan.max_loss` and not dead (a farm changes no defence, so this equals the scan's
verdict; it is read anyway: the fork crosses a round start the scan's 60 s horizon may not). The defence move the
scan or a threat think wants therefore pre-empts the planner (the fix rung buys, the reserve is subtracted); the
planner never competes with it on dollars.

### 1.1 The forks

- State: the belief of the decision (`_belief()`), as the scan's `scan_field`. Forker: `vulnfinder._scan_forker(belief,
  me, gd, H_ticks, actions=())` (`VulnForker`, `tolerance=SCAN_NO_BREAK`, `strip_attacker=scfg.strip_other`).
- Purchase: a new `VulnForker.econ_job(buys: Sequence[tuple[int, Action]], end_tick: int, set_key: str)`, the
  no-rush `vuln_job(None, None)` with a buy schedule (the plan forks already apply purchases at absolute ticks:
  vulnfinder.py:92) and an `EconOutcome` read-back instead of a `ForkOutcome`. The buy tick is `t + latency` with
  latency = `scfg.latency_ticks` + the enactment's measured submit-to-effect (`econ.enact_ticks`, 48: summary.json
  `enact.submit_to_effect_ms` p50 791 / 731 ms in matches 12 / 13) so the fork does not pay a round of bananas the
  real purchase misses. `wait` moves buy at the first payout tick the baseline cash reaches the cost.
- Horizon: `H = the second round start after t + latency` (the rounds table; a tier bought mid-round needs one
  full round of bananas to show), capped at `econ.horizon_max_ticks` (4,800). Early rounds are ~20 s: 2,400-3,600
  ticks per fork, like a depth-stage scan fork (`scan.horizon_s` 60 x 2).
- Read-back (`EconOutcome`, `vulnfinder.py`): `cash`, `income`, `uncollected` (alive collectables of ours: value x
  money_multiplier), `expired` (COLLECTABLE_EXPIRED value of ours; a fidelity counter, see §6), `bank` (the banks'
  balances), `lives_lost`, `dead`, `death_tick`, `payouts` (ticks paid), `round_starts` (ticks), `cash_at_payouts`
  (the trajectory the `wait` moves read), `ticks`, `forks` = 1. Collection in the fork: the collectable task's
  `collect_at` with the latency above (step 1 verifies whether a fork collects at all; if not, the job collects every
  own pickup `econ.collect_ticks` (48) after it spawns).
- Count: 1 baseline + at most `econ.max_moves` (4) farm moves + at most 1 `wait` = 6 forks per think, all submitted
  at once (`ctx.forks`, the pool), ~15 k fork-ticks: 1.5 % of the pool's measured load (match 13: 91.8 M fork-ticks
  over 40 k game ticks). Priority 2 like `curve`, `PERIODIC_KINDS`, yields to scan / kill (`YIELD_PRIORITY`).
- Cadence and cache: one `econ` think at most every `econ.period_ticks` (600) and only when the position changed:
  key `("econ", round, board_hash(my towers), scan sig, field hash)`; the verdict carries `speculate.signature`
  and is reused while `same_position("eco", ...)` holds (our board, his board, affordability of the chosen move).
  Speculation (`_spec_items`, kind "econ" in `speculate.kinds`): the next farm move's fork is pre-computed on idle
  workers when the cash is within one payout of its cost (`closeness` = cash / cost); the think reads
  `spec.get(key, now, sig=sig)` first and forks only the misses. `econ_key(move) = ("econ", move_key)`.

## 2. Decision rule: the verdict in `_spend`

New rung in `actions.PriorityArbiter._margin`, in the farm rung's place (after the fix rung and the reaction,
before the line's other steps, policy farms, idle cash and every eco rung):

    ff = econ_rung(p, obs, c, act) if econ_live(p, obs) else farm_first(p, obs, c, act)

`econ_live`: `econ.on`, a verdict exists, `now - verdict.tick <= econ.max_age_ticks` (900 = one eco send cooldown
window; later: today's rules), `same_position("eco", verdict.sig, sig_now, cost)`, no `ex.responding`, `ex.fix !=
"buy"`, not `ex.holding`, `scan_freezes_eco(p)` false (a failing scan: the fix rung owns the cash; the planner's
verdict is dropped with one line "econ: yields to the fix"). `econ_rung` applies the best move:
- `farm:*`: emits the `_Pending` (place / upgrade, `act.budget.spend`) when `free - cost >= reserves` now, else
  holds its price as `HoldAction(reason="econ", amount=cost, until=verdict.tick + max_age, text=...)` and bumps
  `act.budget.reserve` for the decision (like `threat_reserve_held`), so every eco rung spends only above it.
- `wait:*`: the hold only (the same `HoldAction`, source "wait"), re-evaluated next decision.
- `eco` / `hold`: nothing emitted; the eco rungs run as today (`hold` adds `HoldAction(reason="econ", amount=free)`
  only when V(hold) > V(eco) by more than `econ.margin` (50): the fork says eco now loses money, e.g. his rush due).
Returns "line" / "place" / "upgrade" / "" exactly as `farm_first` so the line-step gate (`ff != "line"`) is unchanged;
the line's own open farm step is emitted here when it is the chosen placement (the pro openings put it first).
`farm_step_reserve` returns 0 while `econ_live` (the planner's hold replaces the rule's guess); `policy_farm` and
`_idle_farm_step` are skipped while `econ_live` (the idle-cash rung still buys defence tiers). Fallback: no verdict
(match start, before the first think's `latency_ticks`), the planner off, an error, or a stale verdict: today's
rules, unchanged. The threat reserve and `kill_due_reserve` are subtracted inside the planner (§1) AND still applied
by `eco_spend_held` for the leftover: a farm never eats a reserve.

## 3. Pro grounding (every number has a source; nothing hand-tuned)

- Farm economics: the game data via `gd` (`BananaFarm.tower` / `.upgrades` / `.weapon`: $1,100 base x the mode's
  price modifier via `knowledge.place_cost`, tiers $400 / $1,500 / $3,200 / $12,500, bananas 2 / 3 / 7 / 15 / 6 x
  $60 / $600, Duration 15 s, bank 45-118 deposits x $15, MaxMoney, InterestMultiplier; `research/towers/banana_farm.md`).
  `farm_rate` is computed from the tower's resolved weapon, never from a table in the code.
- Game length for P_rem / R_rem: the pro replay dataset (285 pro-room matches, `farm.note` in pro.json: p50 19
  rounds, p25 13; the last farm placement p50 r13). `econ.game_len_round` 19 with that note; `econ.min_rem_rounds`
  3 so a late-match farm is never valued at zero (a match past r19 continues).
- Horizon: two round starts, from the payback table of the research note (a 2-0 pays back in 7.1 rounds; the value
  is in the rate, not in the window) and the fork budget; not a fitted number.
- Reference curves for logging and the tests: `income_curve.json` (p50 income per round, 320 matches / 639 slots)
  and a new `bloonsim/decision/farm_curve.json` written by `tools/farm_timing_stats.py` (the `eco_stream_stats.py`
  pattern over `propos.select_records(rooms="pro")`): per round the p25 / p50 / p75 number of farms held and their
  tier sum, the tick-within-round of farm purchases (before / after the round start), and the share of 2-3 / 2-4
  banks. The planner compares its projected income and farm tiers with these in its line; `econ.max_farms` = the
  pro p90 of farms held (the note cites the value); `econ.bank` stays false until §6 (c) is measured.
- Enactment latency and collection: `econ.enact_ticks` 48 and `econ.collect_rate` 0.98 (CollectAt ok 124 / 127 and
  299 / 302, matches 12 / 13 `summary.json` `actuator`), re-derived by `tools/live_session_report.py` per session.

## 4. Logging

- One `rule_note(p, obs, "econ", ...)` line per decision the rung acts or holds, e.g.
  `econ: farm 2-0 $1,500 now: +$2,340 at r9 vs eco x6 +$1,810, hold +$900; scan holds (3 lives); pro p50 income r9
  $380, ours $314 -> $402`, and `econ: wait BananaFarm#7 3-0 $3,200 (afford t14460): +$4,120 vs eco +$2,980; eco
  held $3,200`, `econ: yields to the fix (scan loses 88 of 148)`, `econ: stale verdict t13860 (age 1,240): farm rules`.
- `ThinkRecord(kind="econ", forks, ticks, wall_s, outcome="econ best farm:up:7:0 $3,200 +4120 (6 forks)")` and the
  decision log's `thinks` row (`declog`): `{"kind": "econ", "tick", "round", "forks", "answer": "<best> <V> | <move
  V>...", "verdict": "best:<move>", "cash", "income", "horizon_tick", "moves": [{"move", "cost", "value", "cash_H",
  "income_H", "uncollected", "expired", "bank", "lives_lost", "afford_tick", "cached"}]}`. `tools/match_reading.py`
  `think_line` gets a branch for `role == "econ"` (verdict "econ", the best move and its margin over eco / hold), and
  the session reading's strategy block lists per round the planner's choice vs the pro farm curve.
- `spend_stats`: `econ_thinks`, `econ_forks`, `econ_cache_hits`, `econ_buys`, `econ_waits`, `econ_holds`,
  `econ_yield_fix`, `econ_stale`.

## 5. Tests (`tests/decision/test_econ_planner.py`; each under one minute, no evaluation runs)

(a) Real positions (`tests/decision/_live_positions.py`: add `SESSION_FILES` m11 / m12 / m13 with the traces
`btdb_20261105_111911_mine_Arena_m1.btrace`, `btdb_20261105_131921_battle_sands_Arena_m1.btrace`,
`btdb_20261105_132955_swamp_Arena_m1.btrace`, and `POSITIONS` rows at the decision-log tick nearest the round
start; sessions git-ignored, `requires()` skips). The planner (inline runner, 8 forks) must emit:
- `m13:t13860` (r13, $3,438, three 2-0 farms, no sends on the field): `farm:up` 3-0 $3,200 now.
- `m13:t17700` (r16, $5,015): 3-0 now; `m13:t26000` (r19, $9,884, one 3-0): the next 3-0 or `wait` 4-0, never hold.
- `m12:t14100` (r13, $2,415, three 2-0 farms): `wait` 3-0 with an econ hold of $3,200 (eco held).
- `m11:t4080` (r4, farm 1-0, cash ~$950, threat reserve $600-850): `wait` 2-0 with the hold; `m11:t7740` (r7, $812,
  income 423): the same, and V(wait 2-0) > V(eco) (the fork, not the rule, keeps the eco from the farm).
(b) `m6:t19209` (his MOAB queued, the scan forecasts death) and `m10b:t21021` (scan wants Ace 3-x): `econ_live` false,
`econ_rung` returns "" with the "yields to the fix" line, the fix rung's `_Pending` unchanged (digest-equal to the
run without the planner). Plus a synthetic position with 20xPinkGroup1 on our field and a failing scan.
(c) Determinism: the same belief forked twice (two `econ_job`s, fresh forkers) gives identical `EconOutcome`s; the
analytic E(n) equals the engine's income over the same ticks within $1 on a synthetic eco-only fork.
(d) Budget: forks per think <= 6, every fork's `ticks <= horizon_max_ticks`, cache hit on an unchanged position
(0 forks), think `run_ms` under 1,000 ms with 8 pool workers on `m13:t13860` (measured by the test, cap 2,000 ms;
match 13 scan thinks of 32 forks ran p95 1,869 ms).
(e) Rung order: `test_farms_first` / `test_empty_board` / `test_trigger` / `test_sell_gate` pass with `econ.on`
false (unchanged) and with `econ.on` true and no verdict (fallback path identical).

## 6. Risks and open points

(a) Engine fidelity of bananas in forks: whether the forker's collectable tasks spawn, drift and expire exactly as
the client's (engine/collectables.py is traced against real matches: WS4 / WS9 notes) and whether a fork collects
at all (step 1). The `expired` read-back is the guard: a fork expiring more than `econ.expired_warn` (10 %) of its
bananas logs "econ: fidelity: $X expired in the fork" and the move's value uses `uncollected + expired` x
collect_rate (the real collector gets them). Measured next match: fork `uncollected + expired` per round vs the
trace's collected bananas.
(b) Horizon vs. his rush timing: the fork sends nothing of his; a farm bought before his rush is a liability only
through the reserve. The threat reserve and `kill_due_reserve` are the whole protection; `farm.sell_last` /
`sell_before_payback` keep a fresh farm from being sold back at 80 %. Open: should the planner read the threat
think's p50 plan cost of the coming round as an extra reserve when `threat_reserve` is None (no think yet)? First
match: log the cases where a rush landed within 2 rounds of an econ buy and what the reserve was.
(c) Banks (2-3 / 2-4): `deposit_to_bank` exists in the engine, the interest timing and the sale behaviour are
UNKNOWN in the research note; the opponent of match 13 ran 2-4 x7. `econ.bank` off until a trace with a bank is
replayed (`tools/diff_engines.py`) and the interest matches; then the bank path enters the candidates with
`bank_H` x (1 + interest)^R_rem capped by MaxMoney in V.
(d) Interaction with `eco.target` / the eco floor: the floor sends before the farm rung; with the planner's hold the
floor stands down as `farm_step_waits` did (the hold is in the budget's reserve before the floor runs). Verify in
the tests of (e) that the floor's `eco_floor_off_farm` count moves to `eco_floor_off_econ`.
(e) Values dominated by P_rem early (an eco send returns ~2-3x over 18 rounds, a 2-0 farm ~2.4x): the eco chain
is capped by the real send rate (the quota / licence per decision), so farms compete for the cash the rate leaves;
if the first match shows the planner never choosing `wait` for a tier because small eco sends always score, the
`eco` candidate's n must be the sends the cooldown allows until H, not the licence (log both).
(f) The `wait` move's cash trajectory assumes no other spend; a fix bought in between invalidates the verdict
(the `same_position` affordability check catches it: a new think).
(g) Measured next real match: farms / tiers per round vs `farm_curve.json` p50, income vs `income_curve.json` p50,
the planner's choices per round, cash idle above $1,500 for more than one round (should be 0 outside reserves), and
the lives lost within 2 rounds after each econ buy.

## 7. Implementation order (one Opus agent, branch `dec-econ-planner`; `docs/AGENT_RULES.md` applies)

1. `vulnfinder.EconOutcome` + `VulnForker.econ_job(buys, end_tick, set_key)` (worker recipe like `vuln_job`; the
   collection check and the `collect_ticks` fallback; `cash_at_payouts`, `round_starts`). Test (c) determinism and
   a unit test on a synthetic board: a 0-0 farm placed one tick before a round start yields 2 x $60 at H.
2. `bloonsim/decision/econ.py`: `EconMove`, `EconVerdict`, `candidates(p, obs, belief, free, reserves)`,
   `eco_value(n, ...)` (analytic E), `terminal_value(outcome, gd, rounds, ...)`, `value(...)`, `choose(...)`,
   `econ_key`, `fork_plan(move, belief, latency)`. Pure functions over the outcomes; tests with stub outcomes
   (hold vs farm vs eco ordering, the reserve constraint, `wait` affordability).
3. `thinks.py`: kind `"econ"` in `KINDS` / `PERIODIC_KINDS`, `PRIORITY["econ"] = 2`, `run_econ(inp, stop, ctx)`
   (the cache reads, the forks at once, the values). `player.py`: `_prep_econ(obs, belief, cash)` /
   `_finish_econ(obs, inp, out, tm)` on the `_prep_curve` / `_finish_curve` pattern (`ticket("econ", ...)`, ready at
   `latency_ticks`, `_reserve`, `ThinkRecord`, the `thinks` row, `self._econ` verdict, `_econ_step(obs)` called in
   `_act` after `_scan_step` with the cadence / position gate). Test (d) budget and cache.
4. `actions.py`: `econ_live`, `econ_rung`, the `_margin` wiring, `farm_step_reserve` / `policy_farm` /
   `_idle_farm_step` deferring while live, `HoldAction(reason="econ")`, the rule lines, `spend_stats` keys.
   Tests (b) and (e).
5. `pro.json` `econ` block: `on` true, `moves` ["hold","eco","farm","wait"], `max_moves` 4, `max_farms` (farm curve
   p90, note), `bank` false, `wait_rounds` 1, `horizon_max_ticks` 4800, `period_ticks` 600, `max_age_ticks` 900,
   `margin` 50, `enact_ticks` 48, `collect_ticks` 48, `collect_rate` 0.98, `expired_warn` 0.1, `game_len_round` 19,
   `min_rem_rounds` 3, each with a `*_note` citing §3's source. `speculate.kinds` += "econ"; `_spec_items` econ item.
6. `tools/farm_timing_stats.py` -> `bloonsim/decision/farm_curve.json`; `match_reading.py` `think_line` econ branch
   and the strategy block lines. `_live_positions.py` rows; tests (a). ROADMAP: one line in the matches table only.
